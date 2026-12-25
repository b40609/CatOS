"""Single source of truth for CatOS-Lite portfolio risk & strategy configuration (SQLite WAL).

Rule A (direction-safe commit order, zero 2PC / zero compensation):
  - Tighten only: commit ConfigStore first, then Paper.
  - Relax or neutral: stage/lock ConfigStore first, commit Paper first, then commit ConfigStore.
  - Mixed (some fields tighten, some relax): commit per-field stricter guard -> commit Paper -> commit final relax.

Rule B (strictest fallback whenever migrated config is missing, 0-byte, or corrupt):
  - First upgrade (no ``config_store_migrated_v1`` marker in Paper/Demo): preserve user's existing config as-is.
  - Already migrated but ``lite_config.sqlite3`` is missing/0-byte/corrupt: start normally using the stricter of
    (legacy value if readable, 10%/15% default), carry forced OFF, lower leverage/multiplier, and emit a clear warning.
    Corrupt ``lite_config.sqlite3`` files are preserved untouched on disk.
"""

from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
import json
from pathlib import Path
import sqlite3
from typing import Any

from .config import (
    CONFIG_SCHEMA_VERSION,
    DEMO_INSTALL_META_KV,
    STRATEGY_IDS,
    LitePortfolioConfig,
    pending_limits,
)

CONFIG_DB_NAME = "lite_config.sqlite3"
CONFIG_MIGRATED_MARKER = "config_store_migrated_v1"
_TRANSIENT_DEMO_KV_KEYS: frozenset[str] = frozenset({"portfolio_daemon_status_v1", CONFIG_MIGRATED_MARKER})
_DEMO_TABLES = ("demo_kv", "demo_orders", "demo_funding_bills", "demo_events", "demo_external_adjustments")
_SEL_CFG = "SELECT schema_version, config_rev, config_json FROM portfolio_config WHERE id = 1"
_SCHEMA_SQL = (
    "CREATE TABLE IF NOT EXISTS portfolio_config ("
    "id INTEGER PRIMARY KEY CHECK (id = 1), schema_version INTEGER NOT NULL, "
    "config_rev INTEGER NOT NULL, config_json TEXT NOT NULL, source TEXT NOT NULL, updated_at TEXT NOT NULL);"
)
_RISK_LIMIT_FIELDS = (
    "disaster_daily_loss_pct",
    "hard_daily_loss_pct",
    "directional_multiplier",
    "contract_leverage",
    "single_coin_dir_cap_pct",
    "max_total_short_pct",
    "alt_short_single_coin_cap_pct",
    "alt_short_4h_stop_pct",
    "health_red_mdd_factor",
    "carry_spot_pct",
)


class LedgerInitError(RuntimeError):
    """Initialization cannot safely determine or decode installation/config state."""


class ConfigSyncError(RuntimeError):
    """Persisting a configuration update failed."""


class StaleConfigError(RuntimeError):
    """Configuration write failed optimistic concurrency (config_rev mismatch)."""


def _now_utc_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _risk_tuple(cfg: LitePortfolioConfig) -> tuple[Any, ...]:
    return (
        *(getattr(cfg, f) for f in _RISK_LIMIT_FIELDS),
        bool(cfg.pause_new_entries),
        tuple((sid, bool(cfg.strategy_enabled.get(sid, False))) for sid in STRATEGY_IDS),
    )


def classify_config_change(
    old_cfg: LitePortfolioConfig, new_cfg: LitePortfolioConfig
) -> tuple[bool, bool, LitePortfolioConfig]:
    """Return ``(has_tighten, has_relax, stricter_guard)`` comparing risk fields of old vs new."""
    guard = pending_limits(old_cfg, new_cfg)
    if replace(guard, preset_id=new_cfg.preset_id) == new_cfg:
        guard = replace(guard, preset_id=new_cfg.preset_id)
    elif guard != old_cfg:
        guard = replace(guard, preset_id="custom")
    g_key = _risk_tuple(guard)
    return g_key != _risk_tuple(old_cfg), g_key != _risk_tuple(new_cfg), guard


def _strict_recovery_config(candidates: list[LitePortfolioConfig]) -> LitePortfolioConfig:
    """Rule B: strictest of (fresh 10%/15% default, any readable prior configs), carry forced off, lower leverage."""
    cfg = LitePortfolioConfig()
    for cand in candidates:
        if not cand.validate():
            cfg = pending_limits(cfg, cand)
            continue
        # Even if an unrelated field was invalid, still respect any valid tighter loss/leverage/multiplier.
        if not cand.validate_daily_loss_thresholds():
            cfg = replace(
                cfg,
                disaster_daily_loss_pct=min(cfg.disaster_daily_loss_pct, cand.disaster_daily_loss_pct),
                hard_daily_loss_pct=min(cfg.hard_daily_loss_pct, cand.hard_daily_loss_pct),
            )
        if Decimal("1") <= cand.contract_leverage <= Decimal("5"):
            cfg = replace(cfg, contract_leverage=min(cfg.contract_leverage, cand.contract_leverage))
        if Decimal("0") <= cand.directional_multiplier <= cfg.max_directional_multiplier:
            cfg = replace(cfg, directional_multiplier=min(cfg.directional_multiplier, cand.directional_multiplier))
    se = {**cfg.strategy_enabled, "carry_3_spot_swap": False}
    cfg = replace(cfg, carry_spot_pct=Decimal("0"), strategy_enabled=se)
    if cfg != LitePortfolioConfig():
        cfg = replace(cfg, preset_id="custom")
    return cfg


def _is_lock_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "locked" in msg or "busy" in msg


def _file_size(path: Path, label: str) -> int:
    try:
        if not path.exists():
            return 0
        if not path.is_file():
            raise LedgerInitError(f"{label}路徑不是一般檔案（{path}），已中止初始化。")
        return path.stat().st_size
    except LedgerInitError:
        raise
    except OSError as exc:
        raise LedgerInitError(f"無法檢查{label}（{path}）：{exc}。") from exc


def _open_sqlite(path: Path, *, ro: bool, timeout_s: float) -> sqlite3.Connection:
    t = max(0.05, float(timeout_s))
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=t) if ro else sqlite3.connect(str(path), timeout=t)
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout = {int(t * 1000)}")
    if not ro:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
    return conn


def _decode_row(row: sqlite3.Row) -> tuple[LitePortfolioConfig, int]:
    sv, rev = row["schema_version"], row["config_rev"]
    if type(sv) is not int or sv != CONFIG_SCHEMA_VERSION:
        raise LedgerInitError(f"不支援的設定檔版本標記：{sv!r}（僅支援版本 {CONFIG_SCHEMA_VERSION}）。")
    if type(rev) is not int or rev < 1:
        raise LedgerInitError(f"設定檔版次無效：{rev!r}。")
    try:
        cfg = LitePortfolioConfig.from_strict_v2_dict(json.loads(row["config_json"]), require_valid=False)
    except (TypeError, ValueError) as exc:
        raise LedgerInitError(f"設定檔內容損毀或不完整：{exc}。") from exc
    return cfg, rev


class PortfolioConfigStore:
    """Single-file ACID SQLite WAL store for CatOS-Lite portfolio risk & strategy configuration."""

    _PROBE_TIMEOUT_S: float = 5.0
    _WRITE_TIMEOUT_S: float = 2.0

    def __init__(self, work_dir: Path):
        self.work_dir = Path(work_dir)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.work_dir / CONFIG_DB_NAME
        self.recovery_warning: str | None = None
        self._degraded: LitePortfolioConfig | None = None
        self.ensure_initialized()

    def _collect_readable_candidates(self) -> list[LitePortfolioConfig]:
        candidates: list[LitePortfolioConfig] = []
        for probe in (self._probe_legacy_paper, self._probe_legacy_demo):
            try:
                kind, val = probe()
            except LedgerInitError:
                continue
            if kind in ("v1_paper", "v2_paper", "v2_meta") and val is not None:
                candidates.append(val[0])
            elif kind in ("migrated_paper", "migrated_demo") and val is not None:
                candidates.append(val)
        return candidates

    def ensure_initialized(self) -> None:
        self.recovery_warning = None
        self._degraded = None
        size = _file_size(self.db_path, "設定檔")
        if size > 0:
            try:
                with closing(_open_sqlite(self.db_path, ro=True, timeout_s=self._PROBE_TIMEOUT_S)) as conn:
                    has_tbl = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='portfolio_config'").fetchone()
                    row = conn.execute(_SEL_CFG).fetchone() if has_tbl is not None else None
                    if row is not None:
                        _decode_row(row)
                        return
            except (LedgerInitError, sqlite3.Error, OSError) as exc:
                if _is_lock_error(exc):
                    raise LedgerInitError(f"設定檔正被鎖定（{self.db_path}：{exc}），請稍後重試。") from exc
                # Rule B: corrupt lite_config.sqlite3 -> preserve file untouched, boot in strictest fallback + warning.
                self._degraded = _strict_recovery_config(self._collect_readable_candidates())
                self.recovery_warning = (
                    f"設定檔 {CONFIG_DB_NAME} 已損毀或格式無效（{exc}），原檔已保留未覆蓋；"
                    f"已自動啟用最嚴保護設定（日損 {self._degraded.disaster_daily_loss_pct}%／"
                    f"{self._degraded.hard_daily_loss_pct}%、收租關閉、{self._degraded.directional_multiplier}x），"
                    "請還原備份或修復設定檔。"
                )
                return

        p_state = self._probe_legacy_paper()
        d_state = self._probe_legacy_demo()
        cfg, rev, source, warn = self._resolve_migration(p_state, d_state, was_zero_byte=(self.db_path.exists() and size == 0))
        self.recovery_warning = warn
        try:
            with closing(_open_sqlite(self.db_path, ro=False, timeout_s=self._PROBE_TIMEOUT_S)) as conn:
                conn.executescript(_SCHEMA_SQL)
                conn.execute("BEGIN IMMEDIATE")
                existing = conn.execute(_SEL_CFG).fetchone()
                if existing is not None:
                    _decode_row(existing)
                    conn.commit()
                    return
                conn.execute(
                    "INSERT INTO portfolio_config (id, schema_version, config_rev, config_json, source, updated_at) "
                    "VALUES (1, ?, ?, ?, ?, ?)",
                    (CONFIG_SCHEMA_VERSION, max(1, int(rev)), json.dumps(cfg.to_dict(), ensure_ascii=False), source, _now_utc_iso()),
                )
                conn.commit()
        except LedgerInitError:
            raise
        except (sqlite3.Error, OSError) as exc:
            raise LedgerInitError(f"無法建立或初始化設定檔（{self.db_path}：{exc}）。") from exc

    def _probe_legacy_paper(self) -> tuple[str, Any]:
        paper_db = self.work_dir / "lite_paper.sqlite3"
        if _file_size(paper_db, "既有 Paper 帳本") == 0:
            return "absent", None
        try:
            with closing(_open_sqlite(paper_db, ro=True, timeout_s=self._PROBE_TIMEOUT_S)) as conn:
                if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='kv_state'").fetchone() is None:
                    return "absent", None
                rows = conn.execute(
                    "SELECT k, v FROM kv_state WHERE k IN "
                    "('initialized', 'config_schema_version', 'config', 'config_rev', ?)",
                    (CONFIG_MIGRATED_MARKER,),
                ).fetchall()
                kv = {str(r["k"]): json.loads(r["v"]) for r in rows}
        except (sqlite3.Error, OSError, ValueError, TypeError) as exc:
            raise LedgerInitError(f"無法讀取既有 Paper 帳本（{paper_db}：{exc}），為免覆蓋原設定已中止初始化。") from exc

        if kv.get(CONFIG_MIGRATED_MARKER):
            prior: LitePortfolioConfig | None = None
            if isinstance(kv.get("config"), dict) and kv["config"]:
                try:
                    prior = LitePortfolioConfig.from_stored_dict(kv["config"])
                except (TypeError, ValueError):
                    prior = None
            return "migrated_paper", prior

        if not kv.get("initialized"):
            return "absent", None
        rev_raw = kv.get("config_rev", 0)
        if type(rev_raw) is not int or rev_raw < 0:
            raise LedgerInitError(f"既有 Paper 設定版次無效：{rev_raw!r}。")
        sv, raw = kv.get("config_schema_version"), kv.get("config", {})
        if sv is None or (type(sv) is int and sv == 1):
            try:
                return "v1_paper", (LitePortfolioConfig.from_stored_dict(raw), max(1, rev_raw))
            except (TypeError, ValueError) as exc:
                raise LedgerInitError(f"既有舊版 Paper 設定無效：{exc}。") from exc
        if type(sv) is not int or sv != CONFIG_SCHEMA_VERSION:
            raise LedgerInitError(f"不支援的 Paper 設定版本標記：{sv!r}（僅支援版本 {CONFIG_SCHEMA_VERSION}）。")
        try:
            return "v2_paper", (LitePortfolioConfig.from_strict_v2_dict(raw, require_valid=False), max(1, rev_raw))
        except (TypeError, ValueError) as exc:
            return "v2_paper_corrupt", (rev_raw, str(exc))

    def _probe_legacy_demo(self) -> tuple[str, Any]:
        demo_db = self.work_dir / "lite_demo.sqlite3"
        if _file_size(demo_db, "既有 Demo 帳本") == 0:
            return "absent", None
        try:
            with closing(_open_sqlite(demo_db, ro=True, timeout_s=self._PROBE_TIMEOUT_S)) as conn:
                tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                present = [t for t in _DEMO_TABLES if t in tables]
                if "demo_kv" in present:
                    mig_row = conn.execute("SELECT v FROM demo_kv WHERE k = ?", (CONFIG_MIGRATED_MARKER,)).fetchone()
                    meta_row = conn.execute("SELECT v FROM demo_kv WHERE k = ?", (DEMO_INSTALL_META_KV,)).fetchone()
                    if mig_row is not None:
                        prior: LitePortfolioConfig | None = None
                        if meta_row is not None:
                            try:
                                prior = LitePortfolioConfig.parse_v2_install_meta(json.loads(meta_row[0]))[0]
                            except (TypeError, ValueError):
                                prior = None
                        return "migrated_demo", prior
                    if meta_row is not None:
                        try:
                            return "v2_meta", LitePortfolioConfig.parse_v2_install_meta(json.loads(meta_row[0]))
                        except (TypeError, ValueError) as exc:
                            raise LedgerInitError(f"Demo 帳本版本標記（{DEMO_INSTALL_META_KV}）無效或不完整：{exc}。") from exc
                ph = ", ".join("?" for _ in _TRANSIENT_DEMO_KV_KEYS)
                for tbl in present:
                    q = f"SELECT 1 FROM demo_kv WHERE k NOT IN ({ph}) LIMIT 1" if tbl == "demo_kv" else f"SELECT 1 FROM {tbl} LIMIT 1"
                    if conn.execute(q, tuple(_TRANSIENT_DEMO_KV_KEYS) if tbl == "demo_kv" else ()).fetchone() is not None:
                        return "legacy_existing", None
                return "absent", None
        except LedgerInitError:
            raise
        except (sqlite3.Error, OSError) as exc:
            raise LedgerInitError(f"無法讀取既有 Demo 帳本（{demo_db}：{exc}），為避免覆蓋既有設定已中止初始化。") from exc

    @staticmethod
    def _resolve_migration(
        p_state: tuple[str, Any], d_state: tuple[str, Any], *, was_zero_byte: bool = False
    ) -> tuple[LitePortfolioConfig, int, str, str | None]:
        p_kind, p_val = p_state
        d_kind, d_val = d_state

        # Rule B: at least one ledger already bears the migration marker -> config file was lost or zeroed.
        if p_kind == "migrated_paper" or d_kind == "migrated_demo":
            cands: list[LitePortfolioConfig] = []
            for k, v in ((p_kind, p_val), (d_kind, d_val)):
                if k in ("migrated_paper", "migrated_demo") and v is not None:
                    cands.append(v)
                elif k in ("v1_paper", "v2_paper", "v2_meta") and v is not None:
                    cands.append(v[0])
            strict = _strict_recovery_config(cands)
            reason = "為 0-byte 空檔" if was_zero_byte else "遺失"
            warn = (
                f"偵測到帳本已完成遷移，但設定檔 {CONFIG_DB_NAME} {reason}；"
                f"已自動改用最嚴保護設定（日損 {strict.disaster_daily_loss_pct}%／{strict.hard_daily_loss_pct}%、"
                f"收租關閉、{strict.directional_multiplier}x、槓桿 {strict.contract_leverage}x），請核對設定。"
            )
            return strict, 1, "recovered_strict_fallback", warn

        if p_kind == "v2_paper_corrupt":
            paper_rev, err = p_val
            if d_kind == "v2_meta" and d_val[1] == paper_rev:
                return d_val[0], max(1, d_val[1]), "migrated_v2_demo_recovery", None
            raise LedgerInitError(f"新版 Paper 設定殘缺（{err}）且缺少同版次（rev == {paper_rev}）之 Demo 副本。")
        if p_kind == "absent":
            if d_kind == "v2_meta":
                return d_val[0], max(1, d_val[1]), "migrated_v2_demo", None
            if d_kind == "legacy_existing":
                return LitePortfolioConfig.legacy_defaults(), 1, "migrated_legacy_demo", None
            return LitePortfolioConfig(), 1, "fresh_v2", None

        paper_cfg, paper_rev = p_val
        if d_kind != "v2_meta":
            return paper_cfg, max(1, paper_rev), f"migrated_{p_kind}", None
        demo_cfg, demo_rev = d_val
        rev = max(1, paper_rev, demo_rev)
        if paper_cfg == demo_cfg:
            return paper_cfg, rev, "migrated_both_equal", None
        if paper_cfg.validate() and not demo_cfg.validate():
            return demo_cfg, rev, "migrated_both_demo_valid", None
        merged = pending_limits(paper_cfg, demo_cfg)
        if replace(merged, preset_id=demo_cfg.preset_id) == demo_cfg:
            merged = replace(merged, preset_id=demo_cfg.preset_id)
        elif merged != paper_cfg:
            merged = replace(merged, preset_id="custom")
        return merged, rev, "migrated_both_stricter", None

    def load(self, *, wait_writer: bool = False) -> tuple[LitePortfolioConfig, int]:
        if self._degraded is not None:
            return self._degraded, 0
        try:
            timeout_s = self._WRITE_TIMEOUT_S if wait_writer else self._PROBE_TIMEOUT_S
            with closing(_open_sqlite(self.db_path, ro=not wait_writer, timeout_s=timeout_s)) as conn:
                if wait_writer:
                    conn.execute("BEGIN IMMEDIATE")
                try:
                    row = conn.execute(_SEL_CFG).fetchone()
                finally:
                    if wait_writer and conn.in_transaction:
                        conn.rollback()
        except (sqlite3.Error, OSError) as exc:
            if wait_writer:
                raise ConfigSyncError(f"設定檔正被寫入鎖定或無法讀取（{exc}），請重試。") from exc
            raise LedgerInitError(f"無法讀取設定檔（{self.db_path}：{exc}）。") from exc
        if row is None:
            raise LedgerInitError(f"設定檔（{self.db_path}）缺少設定列，請修復後重試。")
        return _decode_row(row)

    def get_config(self) -> LitePortfolioConfig:
        return self.load()[0]

    def get_rev(self) -> int:
        return self.load()[1]

    @contextmanager
    def open_write_tx(
        self, new_cfg: LitePortfolioConfig, *, expected_rev: int | None = None, require_valid: bool = True
    ):
        """Acquire BEGIN IMMEDIATE and stage UPDATE without committing; caller controls commit timing (Rule A)."""
        if self._degraded is not None:
            raise ConfigSyncError(
                f"設定檔 {CONFIG_DB_NAME} 已損毀（原檔已保留），目前為最嚴保護降級模式，請修復或還原後再修改設定。"
            )
        if require_valid:
            errors = new_cfg.validate()
            if errors:
                raise ValueError("組合設定無效：" + "；".join(errors))
        payload = json.dumps(new_cfg.to_dict(), ensure_ascii=False)
        conn: sqlite3.Connection | None = None
        try:
            conn = _open_sqlite(self.db_path, ro=False, timeout_s=self._WRITE_TIMEOUT_S)
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT config_rev FROM portfolio_config WHERE id = 1").fetchone()
            if row is None:
                raise ConfigSyncError("設定檔缺少主列，拒絕寫入。")
            cur_rev = int(row["config_rev"])
            if expected_rev is not None and cur_rev != int(expected_rev):
                raise StaleConfigError("設定已更新，請重新預覽或重試。")
            next_rev = cur_rev + 1
            cur = conn.execute(
                "UPDATE portfolio_config SET schema_version = ?, config_rev = ?, config_json = ?, "
                "source = 'user', updated_at = ? WHERE id = 1 AND config_rev = ?",
                (CONFIG_SCHEMA_VERSION, next_rev, payload, _now_utc_iso(), cur_rev),
            )
            if cur.rowcount != 1:
                raise StaleConfigError("設定已由另一筆更新取代，請重試。")

            def commit_now() -> int:
                assert conn is not None
                conn.commit()
                return next_rev

            yield commit_now
        except (ConfigSyncError, StaleConfigError):
            if conn is not None and conn.in_transaction:
                conn.rollback()
            raise
        except (sqlite3.Error, OSError) as exc:
            if conn is not None and conn.in_transaction:
                conn.rollback()
            raise ConfigSyncError(f"設定檔無法寫入（{exc}），請核對目前設定後重試。") from exc
        finally:
            if conn is not None:
                if conn.in_transaction:
                    conn.rollback()
                conn.close()

    def commit(self, new_cfg: LitePortfolioConfig, *, expected_rev: int | None = None, require_valid: bool = True) -> int:
        with self.open_write_tx(new_cfg, expected_rev=expected_rev, require_valid=require_valid) as commit_now:
            return commit_now()
