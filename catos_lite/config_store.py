"""Single source of truth for CatOS-Lite portfolio risk & strategy configuration (SQLite WAL).

State table (``lite_config.sqlite3`` is sole authority for Paper and Demo):
  1. Valid row (id=1, schema_version=2, config_rev>=1) -> read directly; never touch Paper/Demo.
  2. Corrupt / non-file / locked / unsupported version / missing required keys -> ``LedgerInitError``.
  3. Absent / 0-byte / empty (first boot or one-time legacy migration; originals stay untouched):
     - Unreadable/locked/corrupt legacy Paper or Demo, or bad ``install_meta_v1`` -> ``LedgerInitError``.
     - Both absent/empty or Demo heartbeat-only -> fresh v2 defaults (10%/15%, carry 0% off).
     - Legacy Paper only (or + unmarked legacy Demo) -> preserve Paper config (missing keys: 20/30).
     - Legacy Demo only (unmarked business rows) -> legacy defaults (20%/30%, carry 10% on).
     - Pre-release v2 Demo (valid ``install_meta_v1``) only -> restore its config & rev.
     - Both Paper and v2 Demo with differing valid configs -> take stricter ``pending_limits``.
     - Corrupted v2 Paper missing required keys -> restore only from matching-rev v2 Demo; else error.
"""

from __future__ import annotations

from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
import json
import logging
from pathlib import Path
import sqlite3
from typing import Any

from .config import CONFIG_SCHEMA_VERSION, DEMO_INSTALL_META_KV, LitePortfolioConfig, pending_limits

CONFIG_DB_NAME = "lite_config.sqlite3"
_TRANSIENT_DEMO_KV_KEYS: frozenset[str] = frozenset({"portfolio_daemon_status_v1"})
_DEMO_TABLES = ("demo_kv", "demo_orders", "demo_funding_bills", "demo_events", "demo_external_adjustments")
_SEL_CFG = "SELECT schema_version, config_rev, config_json FROM portfolio_config WHERE id = 1"
_SCHEMA_SQL = (
    "CREATE TABLE IF NOT EXISTS portfolio_config ("
    "id INTEGER PRIMARY KEY CHECK (id = 1), schema_version INTEGER NOT NULL, "
    "config_rev INTEGER NOT NULL, config_json TEXT NOT NULL, source TEXT NOT NULL, updated_at TEXT NOT NULL);"
)


class LedgerInitError(RuntimeError):
    """Initialization cannot safely determine or decode installation/config state."""


class ConfigSyncError(RuntimeError):
    """Persisting a configuration update failed or had to be rolled back."""


class StaleConfigError(RuntimeError):
    """Configuration write failed optimistic concurrency (config_rev mismatch)."""


def _now_utc_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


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
        raise LedgerInitError(f"設定檔內容損毀或不完整：{exc}；為免誤寫預設已中止啟動。") from exc
    return cfg, rev


class PortfolioConfigStore:
    """Single-file ACID SQLite WAL store for CatOS-Lite portfolio risk & strategy configuration."""

    _PROBE_TIMEOUT_S: float = 5.0
    _WRITE_TIMEOUT_S: float = 2.0

    def __init__(self, work_dir: Path):
        self.work_dir = Path(work_dir)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.work_dir / CONFIG_DB_NAME
        self.ensure_initialized()

    def ensure_initialized(self) -> None:
        if _file_size(self.db_path, "設定檔") > 0:
            try:
                with closing(_open_sqlite(self.db_path, ro=True, timeout_s=self._PROBE_TIMEOUT_S)) as conn:
                    has_tbl = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='portfolio_config'").fetchone()
                    row = conn.execute(_SEL_CFG).fetchone() if has_tbl is not None else None
                    if row is not None:
                        _decode_row(row)
                        return
            except LedgerInitError:
                raise
            except (sqlite3.Error, OSError) as exc:
                raise LedgerInitError(f"無法讀取設定檔（{self.db_path}：{exc}），為免覆蓋原設定已中止啟動。") from exc

        cfg, rev, source = self._resolve_migration(self._probe_legacy_paper(), self._probe_legacy_demo())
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
                    "SELECT k, v FROM kv_state WHERE k IN ('initialized', 'config_schema_version', 'config', 'config_rev')"
                ).fetchall()
                kv = {str(r["k"]): json.loads(r["v"]) for r in rows}
        except (sqlite3.Error, OSError, ValueError, TypeError) as exc:
            raise LedgerInitError(f"無法讀取既有 Paper 帳本（{paper_db}：{exc}），為免覆蓋原設定已中止初始化。") from exc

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
                    row = conn.execute("SELECT v FROM demo_kv WHERE k = ?", (DEMO_INSTALL_META_KV,)).fetchone()
                    if row is not None:
                        try:
                            return "v2_meta", LitePortfolioConfig.parse_v2_install_meta(json.loads(row[0]))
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
    def _resolve_migration(p_state: tuple[str, Any], d_state: tuple[str, Any]) -> tuple[LitePortfolioConfig, int, str]:
        p_kind, p_val = p_state
        d_kind, d_val = d_state
        if p_kind == "v2_paper_corrupt":
            paper_rev, err = p_val
            if d_kind == "v2_meta" and d_val[1] == paper_rev:
                return d_val[0], max(1, d_val[1]), "migrated_v2_demo_recovery"
            raise LedgerInitError(f"新版 Paper 設定殘缺（{err}）且缺少同版次（rev == {paper_rev}）之 Demo 副本。")
        if p_kind == "absent":
            if d_kind == "v2_meta":
                return d_val[0], max(1, d_val[1]), "migrated_v2_demo"
            if d_kind == "legacy_existing":
                return LitePortfolioConfig.legacy_defaults(), 1, "migrated_legacy_demo"
            return LitePortfolioConfig(), 1, "fresh_v2"

        paper_cfg, paper_rev = p_val
        if d_kind != "v2_meta":
            return paper_cfg, max(1, paper_rev), f"migrated_{p_kind}"
        demo_cfg, demo_rev = d_val
        rev = max(1, paper_rev, demo_rev)
        if paper_cfg == demo_cfg:
            return paper_cfg, rev, "migrated_both_equal"
        if paper_cfg.validate() and not demo_cfg.validate():
            return demo_cfg, rev, "migrated_both_demo_valid"
        merged = pending_limits(paper_cfg, demo_cfg)
        if replace(merged, preset_id=demo_cfg.preset_id) == demo_cfg:
            merged = replace(merged, preset_id=demo_cfg.preset_id)
        elif merged != paper_cfg:
            merged = replace(merged, preset_id="custom")
        return merged, rev, "migrated_both_stricter"

    def load(self) -> tuple[LitePortfolioConfig, int]:
        try:
            with closing(_open_sqlite(self.db_path, ro=True, timeout_s=self._PROBE_TIMEOUT_S)) as conn:
                row = conn.execute(_SEL_CFG).fetchone()
        except (sqlite3.Error, OSError) as exc:
            raise LedgerInitError(f"無法讀取設定檔（{self.db_path}：{exc}）。") from exc
        if row is None:
            raise LedgerInitError(f"設定檔（{self.db_path}）缺少設定列，請修復後重試。")
        return _decode_row(row)

    def get_config(self) -> LitePortfolioConfig:
        return self.load()[0]

    def get_rev(self) -> int:
        return self.load()[1]

    def commit(self, new_cfg: LitePortfolioConfig, *, expected_rev: int | None = None, require_valid: bool = True) -> int:
        if require_valid:
            errors = new_cfg.validate()
            if errors:
                raise ValueError("組合設定無效：" + "；".join(errors))
        payload = json.dumps(new_cfg.to_dict(), ensure_ascii=False)
        try:
            with closing(_open_sqlite(self.db_path, ro=False, timeout_s=self._WRITE_TIMEOUT_S)) as conn:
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
                try:
                    conn.commit()
                except sqlite3.Error as exc:
                    if not conn.in_transaction:
                        try:
                            actual_cfg, actual_rev = self.load()
                            if actual_rev == next_rev and actual_cfg.to_dict() == new_cfg.to_dict():
                                return next_rev
                        except LedgerInitError:
                            pass
                    if conn.in_transaction:
                        conn.rollback()
                    raise ConfigSyncError(f"設定檔提交失敗（{exc}），原始設定與帳本未變動，請重試。") from exc
                return next_rev
        except (ConfigSyncError, StaleConfigError):
            raise
        except (sqlite3.Error, OSError) as exc:
            raise ConfigSyncError(f"設定檔無法寫入（{exc}），原始設定與帳本未變動，請重試。") from exc

    def rollback_commit(self, old_cfg: LitePortfolioConfig, *, expected_rev: int) -> None:
        """Compensate a committed config write if the paired Paper commit failed before persisting."""
        payload = json.dumps(old_cfg.to_dict(), ensure_ascii=False)
        try:
            with closing(_open_sqlite(self.db_path, ro=False, timeout_s=self._WRITE_TIMEOUT_S)) as conn:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    "UPDATE portfolio_config SET config_rev = ?, config_json = ?, source = 'rollback', "
                    "updated_at = ? WHERE id = 1 AND config_rev = ?",
                    (int(expected_rev) + 1, payload, _now_utc_iso(), int(expected_rev)),
                )
                conn.commit()
        except (sqlite3.Error, OSError):
            logging.getLogger(__name__).exception("設定檔補償還原失敗（expected_rev=%s）", expected_rev)
