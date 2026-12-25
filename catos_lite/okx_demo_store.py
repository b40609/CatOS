"""Isolated SQLite WAL audit ledger for CatOS-Lite OKX Demo executions and Taipei daily risk state."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal, localcontext
from pathlib import Path
from typing import Any

from .broker import CATOS_ORDER_TAG, OrderResult
from .okx_demo_types import (
    ACCOUNT_REV_KV,
    ACCOUNTING_CTX,
    HUNDRED,
    SQLITE_BUSY_TIMEOUT_MS,
    ZERO,
    D,
    DemoBrokerError,
    _fmt_dec,
    _taipei_today,
)


class DemoExecutionStore:
    """Isolated SQLite WAL audit ledger for OKX Demo executions, Taipei daily risk state & funding bills."""

    def __init__(self, work_dir: Path):
        self.work_dir = work_dir
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.work_dir / "lite_demo.sqlite3"
        self.fallback_latch_path = self.work_dir / "demo_risk_latch.fallback.json"
        self._init_db()

    @contextmanager
    def _connect(self):
        # 2026-12-07 Phase B: shared by the web process and the standalone scheduler process. WAL lets
        # readers see the last commit while a writer is busy; every method is one short transaction (no
        # network I/O inside), and busy_timeout bounds a writer-vs-writer wait.
        conn = sqlite3.connect(str(self.db_path), timeout=SQLITE_BUSY_TIMEOUT_MS / 1000)
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout = {SQLITE_BUSY_TIMEOUT_MS}")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS demo_kv (
                    k TEXT PRIMARY KEY,
                    v TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS demo_orders (
                    cl_ord_id TEXT PRIMARY KEY,
                    ts_utc TEXT NOT NULL,
                    inst_id TEXT NOT NULL,
                    side TEXT NOT NULL,
                    order_type TEXT NOT NULL,
                    requested_qty TEXT NOT NULL,
                    filled_qty TEXT NOT NULL,
                    avg_px TEXT NOT NULL,
                    fee_usdt TEXT NOT NULL,
                    state TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    tag TEXT NOT NULL,
                    ref_px TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS demo_funding_bills (
                    bill_id TEXT PRIMARY KEY,
                    ts_ms INTEGER NOT NULL,
                    inst_id TEXT NOT NULL,
                    ccy TEXT NOT NULL,
                    pnl TEXT NOT NULL,
                    bal_chg TEXT NOT NULL,
                    fee TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS demo_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts_utc TEXT NOT NULL,
                    level TEXT NOT NULL,
                    title TEXT NOT NULL,
                    detail_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS demo_external_adjustments (
                    bill_id TEXT PRIMARY KEY,
                    ts_ms INTEGER NOT NULL,
                    bill_type TEXT NOT NULL,
                    sub_type TEXT NOT NULL,
                    inst_id TEXT NOT NULL,
                    side TEXT NOT NULL,
                    base_qty TEXT NOT NULL,
                    px TEXT NOT NULL,
                    status TEXT NOT NULL,
                    shares_applied INTEGER NOT NULL DEFAULT 0,
                    recorded_at TEXT NOT NULL,
                    raw_json TEXT NOT NULL
                );
                """
            )
            # 2026-12-07 Phase A (P1-1): idempotent upgrade of ledgers created before ref_px existed.
            cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(demo_orders)").fetchall()}
            if "ref_px" not in cols:
                conn.execute("ALTER TABLE demo_orders ADD COLUMN ref_px TEXT NOT NULL DEFAULT ''")

    def kv_get(self, key: str, default: Any = None) -> Any:
        with self._connect() as conn:
            row = conn.execute("SELECT v FROM demo_kv WHERE k = ?", (key,)).fetchone()
            return json.loads(row["v"]) if row is not None else default

    def kv_set(self, key: str, value: Any) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO demo_kv (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
                (key, json.dumps(value, ensure_ascii=False)),
            )

    def kv_set_many(self, values: dict[str, Any]) -> None:
        """2026-12-07 Phase B: several kv writes in ONE transaction (readers see all or none of them)."""
        with self._connect() as conn:
            for key, value in values.items():
                conn.execute(
                    "INSERT INTO demo_kv (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
                    (key, json.dumps(value, ensure_ascii=False)),
                )

    # --- 2026-12-08 R1 B1: monotonic account-state revision ------------------------------------------
    # Bumped in the same transaction as every write that changes what this engine holds (order intent,
    # order result, ADL adjustment) and by every account write-back. ``refresh_account`` reads it before its
    # lock-free GETs and writes only when it is unchanged, so an older snapshot can never overwrite the view
    # (and the risk state) committed by a rebalance / flatten that ran in between.
    @staticmethod
    def _bump_rev(conn: sqlite3.Connection) -> None:
        conn.execute(
            "INSERT INTO demo_kv (k, v) VALUES (?, '1') ON CONFLICT(k) DO UPDATE SET"
            " v = CAST(CAST(demo_kv.v AS INTEGER) + 1 AS TEXT)",
            (ACCOUNT_REV_KV,),
        )

    def account_rev(self) -> int:
        try:
            return int(self.kv_get(ACCOUNT_REV_KV, 0) or 0)
        except (TypeError, ValueError):
            return 0

    def bump_account_rev(self) -> int:
        with self._connect() as conn:
            self._bump_rev(conn)
            row = conn.execute("SELECT v FROM demo_kv WHERE k = ?", (ACCOUNT_REV_KV,)).fetchone()
            return int(json.loads(row["v"]))

    def kv_set_and_bump_rev(
        self,
        values: dict[str, Any],
        *,
        event: tuple[str, str, dict[str, Any]] | None = None,
    ) -> int:
        """Write ``values``, optional audit event, and bump account revision in ONE SQLite transaction.

        If any step fails, the entire transaction rolls back so state and revision can never diverge.
        """
        ts = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            for key, value in values.items():
                conn.execute(
                    "INSERT INTO demo_kv (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
                    (key, json.dumps(value, ensure_ascii=False)),
                )
            self._bump_rev(conn)
            if event is not None:
                level, title, detail = event
                conn.execute(
                    "INSERT INTO demo_events (ts_utc, level, title, detail_json) VALUES (?, ?, ?, ?)",
                    (ts, level, title, json.dumps(detail, ensure_ascii=False)),
                )
            row = conn.execute("SELECT v FROM demo_kv WHERE k = ?", (ACCOUNT_REV_KV,)).fetchone()
            return int(json.loads(row["v"]))

    def kv_set_if_rev(self, values: dict[str, Any], expected_rev: int) -> bool:
        """Write ``values`` and bump the revision in ONE transaction, only if the revision is still
        ``expected_rev`` (compare-and-set; False = a newer write landed first, nothing written)."""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT v FROM demo_kv WHERE k = ?", (ACCOUNT_REV_KV,)).fetchone()
            cur = int(json.loads(row["v"])) if row is not None else 0
            if cur != int(expected_rev):
                return False
            for key, value in values.items():
                conn.execute(
                    "INSERT INTO demo_kv (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
                    (key, json.dumps(value, ensure_ascii=False)),
                )
            self._bump_rev(conn)
            return True

    def kv_set_marking_adjustments(self, key: str, value: Any, bill_ids: list[str]) -> None:
        """Write a kv value and mark ADL adjustments as applied to strategy shares in ONE transaction."""
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO demo_kv (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
                (key, json.dumps(value, ensure_ascii=False)),
            )
            for bid in bill_ids:
                conn.execute("UPDATE demo_external_adjustments SET shares_applied = 1 WHERE bill_id = ?", (bid,))

    # --- 2026-12-07 Phase A (P1-3): exchange-side position changes (ADL) reconciled into the ledger
    def known_adjustment_bill_ids(self) -> set[str]:
        with self._connect() as conn:
            return {str(r["bill_id"]) for r in conn.execute("SELECT bill_id FROM demo_external_adjustments").fetchall()}

    def record_external_adjustments(self, rows: list[dict[str, Any]]) -> int:
        """Insert verified adjustment bills keyed by OKX billId (idempotent: a known billId is never re-applied)."""
        ts = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        inserted = 0
        with self._connect() as conn:
            for r in rows:
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO demo_external_adjustments
                      (bill_id, ts_ms, bill_type, sub_type, inst_id, side, base_qty, px, status, shares_applied,
                       recorded_at, raw_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        r["bill_id"],
                        int(r.get("ts_ms") or 0),
                        str(r.get("bill_type", "")),
                        str(r.get("sub_type", "")),
                        r["inst_id"],
                        r["side"],
                        str(r["base_qty"]),
                        str(r.get("px", "0")),
                        r["status"],
                        0 if r["status"] == "applied" else 1,
                        ts,
                        json.dumps(r.get("raw") or {}, ensure_ascii=False),
                    ),
                )
                inserted += max(0, cur.rowcount)
            if inserted:
                self._bump_rev(conn)
        return inserted

    def get_external_adjustments(self, *, pending_shares_only: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM demo_external_adjustments"
        if pending_shares_only:
            sql += " WHERE status = 'applied' AND shares_applied = 0"
        sql += " ORDER BY ts_ms, bill_id"
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(sql).fetchall()]

    def read_fallback_latch(self) -> dict[str, Any]:
        """Read independent fail-closed risk-latch sidecar written when SQLite persistence fails."""
        path = self.fallback_latch_path
        if not path.exists():
            return {"exists": False, "soft_latched": False, "hard_latched": False, "persist_failed": False}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict) or raw.get("schema") != "catos.demo_risk_latch_fallback.v1":
                return {
                    "exists": True, "soft_latched": True, "hard_latched": False,
                    "persist_failed": True, "corrupt": True,
                }
            soft = bool(raw.get("soft_latched", False))
            hard = bool(raw.get("hard_latched", False))
            return {
                "exists": True,
                "soft_latched": soft or hard,
                "hard_latched": hard,
                "persist_failed": bool(raw.get("persist_failed", False)),
                "taipei_day": raw.get("taipei_day"),
                "day_baseline_equity": raw.get("day_baseline_equity"),
                "reason": raw.get("reason", ""),
            }
        except (OSError, ValueError, TypeError):
            # Unreadable or corrupt fallback file fails closed (blocks new exposure).
            return {
                "exists": True, "soft_latched": True, "hard_latched": False,
                "persist_failed": True, "corrupt": True,
            }

    def write_fallback_latch(
        self,
        *,
        soft_latched: bool,
        hard_latched: bool,
        persist_failed: bool,
        taipei_day: str = "",
        baseline_equity: Decimal | None = None,
        snapshot_equity: Decimal | None = None,
        dd_pct: Decimal | None = None,
        reason: str = "",
    ) -> bool:
        """Atomically persist fallback risk latch outside SQLite (fsync + os.replace). Never raises."""
        payload = {
            "schema": "catos.demo_risk_latch_fallback.v1",
            "soft_latched": bool(soft_latched or hard_latched),
            "hard_latched": bool(hard_latched),
            "persist_failed": bool(persist_failed),
            "taipei_day": taipei_day,
            "day_baseline_equity": _fmt_dec(baseline_equity) if baseline_equity is not None else None,
            "snapshot_equity": _fmt_dec(snapshot_equity) if snapshot_equity is not None else None,
            "dd_pct": _fmt_dec(dd_pct) if dd_pct is not None else None,
            "reason": reason[:300],
            "updated_at_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        tmp = self.fallback_latch_path.with_name(self.fallback_latch_path.name + ".tmp")
        try:
            self.work_dir.mkdir(parents=True, exist_ok=True)
            data = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            with tmp.open("wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.fallback_latch_path)
            return True
        except OSError:
            return False

    def effective_risk_flags(self) -> dict[str, bool]:
        """Union of SQLite risk latches and independent fallback latch sidecar (fail-closed)."""
        fb = self.read_fallback_latch()
        db_unreadable = False
        db_soft = False
        db_hard = False
        try:
            db_soft = bool(self.kv_get("disaster_latched", False))
            db_hard = bool(self.kv_get("hard_latched", False))
        except (OSError, sqlite3.Error, ValueError):
            db_unreadable = True
        hard = db_hard or bool(fb.get("hard_latched", False))
        soft = db_soft or bool(fb.get("soft_latched", False)) or hard or db_unreadable
        persist_failed = bool(fb.get("persist_failed", False)) or db_unreadable
        return {
            "soft_latched": soft,
            "hard_latched": hard,
            "persist_failed": persist_failed,
            "db_soft": db_soft,
            "db_hard": db_hard,
            "fallback_soft": bool(fb.get("soft_latched", False)),
            "fallback_hard": bool(fb.get("hard_latched", False)),
        }

    def is_soft_latched(self) -> bool:
        return self.effective_risk_flags()["soft_latched"]

    def is_hard_latched(self) -> bool:
        return self.effective_risk_flags()["hard_latched"]

    def has_persist_failed_latch(self) -> bool:
        return self.effective_risk_flags()["persist_failed"]

    def ensure_day_baseline(self, current_equity_usdt: Decimal, *, taipei_day: str) -> Decimal:
        """Persist Taipei-day baseline if missing or day rolled over; never weakens existing latches."""
        with localcontext(ACCOUNTING_CTX):
            saved_day = self.kv_get("taipei_day")
            baseline_raw = self.kv_get("day_baseline_equity")
            if saved_day != taipei_day or baseline_raw is None:
                self.kv_set_many({"taipei_day": taipei_day, "day_baseline_equity": _fmt_dec(current_equity_usdt)})
                return current_equity_usdt
            return D(str(baseline_raw))

    def heal_fallback_latch_to_db(self, *, bump_rev: bool = True) -> bool:
        """When a prior write failed into fallback sidecar and SQLite is now writable, heal latches into DB."""
        fb = self.read_fallback_latch()
        if not fb.get("exists") or not (fb.get("soft_latched") or fb.get("hard_latched")):
            return False
        updates: dict[str, Any] = {}
        try:
            if fb.get("soft_latched") and not bool(self.kv_get("disaster_latched", False)):
                updates["disaster_latched"] = True
            if fb.get("hard_latched") and not bool(self.kv_get("hard_latched", False)):
                updates["hard_latched"] = True
                updates["disaster_latched"] = True
            if updates:
                ev = (
                    "warn",
                    "已將備援鎖檔中的停損鎖存補寫回主帳本 SQLite",
                    {"healed": sorted(updates), "fallback_reason": fb.get("reason", "")},
                )
                if bump_rev:
                    self.kv_set_and_bump_rev(updates, event=ev)
                else:
                    self.kv_set_many(updates)
                    self.log_event(*ev)
            if fb.get("persist_failed"):
                self.write_fallback_latch(
                    soft_latched=bool(fb.get("soft_latched")),
                    hard_latched=bool(fb.get("hard_latched")),
                    persist_failed=False,
                    taipei_day=str(fb.get("taipei_day") or ""),
                    reason="healed_to_sqlite",
                )
            return True
        except (OSError, sqlite3.Error):
            return False

    def get_or_update_risk_state(
        self,
        current_equity_usdt: Decimal,
        *,
        disaster_daily_loss_pct: Decimal,
        now_utc: datetime | None = None,
        hard_daily_loss_pct: Decimal | None = None,
    ) -> dict[str, Any]:
        """P1-1 FIX: Persist Taipei-day (UTC+8) baseline equity & disaster_latched across runs.

        2026-12-07 Phase A (P0-2): also called by the 5-minute monitor, so the first observation after
        Taipei 00:00 fixes the day baseline (never the 08:05 run). With ``hard_daily_loss_pct`` a breach of
        the hard line persists ``hard_latched`` (and the soft latch); neither is ever reset by a new day.
        """
        with localcontext(ACCOUNTING_CTX):
            self.heal_fallback_latch_to_db(bump_rev=False)
            flags = self.effective_risk_flags()
            today_tp = _taipei_today(now_utc)
            saved_day = self.kv_get("taipei_day")
            latched = bool(flags["soft_latched"])
            hard_latched = bool(flags["hard_latched"])
            baseline_raw = self.kv_get("day_baseline_equity")

            if saved_day != today_tp or baseline_raw is None:
                baseline = current_equity_usdt
                self.kv_set_many({"taipei_day": today_tp, "day_baseline_equity": _fmt_dec(baseline)})
            else:
                baseline = D(str(baseline_raw))

            dd_pct = ((baseline - current_equity_usdt) / baseline * HUNDRED) if baseline > ZERO else ZERO
            newly_latched = False
            if dd_pct >= disaster_daily_loss_pct and not latched:
                latched = True
                newly_latched = True
                self.kv_set("disaster_latched", True)
                self.log_event(
                    "error",
                    f"OKX Demo 觸發極端日損防線（-{round(dd_pct, 2)}% >= -{disaster_daily_loss_pct}%），已落盤鎖定暫停新增部位（合法減倉照常）",
                    {"taipei_day": today_tp, "baseline": str(round(baseline, 2)), "equity": str(round(current_equity_usdt, 2))},
                )
            newly_hard = False
            if hard_daily_loss_pct is not None and dd_pct >= hard_daily_loss_pct and not hard_latched:
                hard_latched = True
                newly_hard = True
                latched = True
                self.kv_set_many({"hard_latched": True, "disaster_latched": True})
                self.log_event(
                    "error",
                    f"OKX Demo 觸發硬日損全平線（-{round(dd_pct, 2)}% >= -{hard_daily_loss_pct}%），"
                    "已鎖定：只減倉全平本引擎部位並拉起共用總開關，跨日不自動解除",
                    {"taipei_day": today_tp, "baseline": str(round(baseline, 2)), "equity": str(round(current_equity_usdt, 2))},
                )
            return {
                "taipei_day": today_tp,
                "day_baseline_equity": baseline,
                "dd_pct": dd_pct,
                "disaster_latched": latched,
                "newly_latched": newly_latched,
                "hard_latched": hard_latched,
                "newly_hard_latched": newly_hard,
            }

    def persist_reconcile_daily_loss(
        self,
        *,
        hard_triggered: bool,
        soft_triggered: bool,
        already_hard: bool,
        already_soft: bool,
        taipei_day: str,
        baseline_equity: Decimal,
        snapshot_equity: Decimal,
        dd_pct: Decimal,
        soft_limit_pct: Decimal,
        run_key: str,
    ) -> str | None:
        """Persist soft/hard daily-loss latch triggered on the final reconcile snapshot.

        Returns ``"hard"``, ``"soft"``, or ``None`` (nothing newly latched). Non-loss blocks
        (pause / stress / isolated / health) never call this with ``soft_triggered=True``.
        """
        if hard_triggered and not already_hard:
            self.kv_set_and_bump_rev({"hard_latched": True, "disaster_latched": True})
            return "hard"
        if soft_triggered and not already_soft:
            self.kv_set_and_bump_rev(
                {"disaster_latched": True},
                event=(
                    "error",
                    f"OKX Demo 調倉中最新快照觸發極端日損防線（-{round(dd_pct, 2)}% >= -{soft_limit_pct}%），"
                    "已落盤鎖定暫停新增部位（合法減倉照常）",
                    {
                        "taipei_day": taipei_day,
                        "baseline": str(round(baseline_equity, 2)),
                        "equity": str(round(snapshot_equity, 2)),
                        "run_key": run_key,
                    },
                ),
            )
            return "soft"
        return None

    def peek_risk_state(
        self,
        current_equity_usdt: Decimal | None,
        *,
        disaster_daily_loss_pct: Decimal,
        now_utc: datetime | None = None,
        hard_daily_loss_pct: Decimal | None = None,
    ) -> dict[str, Any]:
        """Read-only snapshot of Taipei-day baseline & disaster_latched without mutating SQLite.

        2026-12-08 R2-B2: with ``hard_daily_loss_pct`` (dry runs) it is the pure projection of
        ``get_or_update_risk_state``: the same keys (``hard_latched``, ``newly_latched``, ``newly_hard_latched``)
        computed the same way, but nothing is persisted and no event is logged."""
        with localcontext(ACCOUNTING_CTX):
            flags = self.effective_risk_flags()
            today_tp = _taipei_today(now_utc)
            saved_day = self.kv_get("taipei_day")
            latched = bool(flags["soft_latched"])
            hard_saved = bool(flags["hard_latched"])
            pfail = bool(flags["persist_failed"])
            baseline_raw = self.kv_get("day_baseline_equity")
            has_baseline = saved_day == today_tp and baseline_raw is not None
            if current_equity_usdt is None:
                return {
                    "taipei_day": today_tp,
                    "day_baseline_equity": D(str(baseline_raw)) if has_baseline else ZERO,
                    "baseline_known": has_baseline,
                    "dd_pct": None,
                    "disaster_latched": latched,
                    "hard_latched": hard_saved,
                    "persisted_disaster_latched": latched,
                    "persisted_hard_latched": hard_saved,
                    "projected_disaster_latched": latched,
                    "projected_hard_latched": hard_saved,
                    "latch_persist_failed": pfail,
                }
            if not has_baseline:
                baseline = current_equity_usdt
            else:
                baseline = D(str(baseline_raw))
            dd_pct = ((baseline - current_equity_usdt) / baseline * HUNDRED) if baseline > ZERO else ZERO
            proj_soft = latched or (dd_pct >= disaster_daily_loss_pct)
            proj_hard = hard_saved or (hard_daily_loss_pct is not None and dd_pct >= hard_daily_loss_pct)
            out = {
                "taipei_day": today_tp,
                "day_baseline_equity": baseline,
                # False when today's baseline was never persisted: the value above is then just the
                # current equity, so callers must not present it as a real day baseline.
                "baseline_known": has_baseline,
                "dd_pct": dd_pct,
                "disaster_latched": proj_soft,
                "hard_latched": hard_saved,
                "persisted_disaster_latched": latched,
                "persisted_hard_latched": hard_saved,
                "projected_disaster_latched": proj_soft or proj_hard,
                "projected_hard_latched": proj_hard,
                "latch_persist_failed": pfail,
            }
            if hard_daily_loss_pct is not None:
                newly_hard = (not hard_saved) and dd_pct >= hard_daily_loss_pct
                out["newly_latched"] = (not latched) and dd_pct >= disaster_daily_loss_pct
                out["newly_hard_latched"] = newly_hard
                out["hard_latched"] = hard_saved or newly_hard
                out["disaster_latched"] = bool(out["disaster_latched"] or newly_hard)
                out["projected_only"] = True
            return out

    @staticmethod
    def _kv_read(conn: sqlite3.Connection, key: str, default: Any = None) -> Any:
        row = conn.execute("SELECT v FROM demo_kv WHERE k = ?", (key,)).fetchone()
        return json.loads(row["v"]) if row is not None else default

    @staticmethod
    def _kv_put(conn: sqlite3.Connection, key: str, value: Any) -> None:
        conn.execute(
            "INSERT INTO demo_kv (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
            (key, json.dumps(value, ensure_ascii=False)),
        )

    def clear_disaster_latch(
        self,
        current_equity_usdt: Decimal,
        *,
        disaster_daily_loss_pct: Decimal = D("20.0"),  # noqa: B008
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        """Clear disaster latch WITHOUT resetting same-day baseline; refuse if same-day loss still >= threshold.

        2026-12-08 R2-B1: the check, every write (baseline, soft / hard latch, shared-switch flags), the audit
        event and an ``account_state_rev`` bump are ONE transaction. An account snapshot read lock-free before
        this re-arm is then stale by revision: ``refresh_account`` drops it and reads again, so an older low
        equity can never roll the re-arm back, re-latch the hard line or re-engage the shared Kill-Switch."""
        with localcontext(ACCOUNTING_CTX):
            today_tp = _taipei_today(now_utc)
            ts = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                saved_day = self._kv_read(conn, "taipei_day")
                baseline_raw = self._kv_read(conn, "day_baseline_equity")
                if saved_day == today_tp and baseline_raw is not None:
                    baseline = D(str(baseline_raw))
                    dd_pct = ((baseline - current_equity_usdt) / baseline * HUNDRED) if baseline > ZERO else ZERO
                    if dd_pct >= disaster_daily_loss_pct:
                        raise DemoBrokerError(
                            f"今日日損仍達 -{round(dd_pct, 2)}%（未低於 -{disaster_daily_loss_pct}% 門檻，當日基準 {round(baseline, 2)} U），"
                            "依風控底線禁止覆蓋有效風險原因或重設同日虧損額度；請待台北時間 00:00（UTC 16:00）換日或權益回升至門檻內再解除。"
                        )
                else:
                    baseline = current_equity_usdt
                    dd_pct = ZERO
                    self._kv_put(conn, "taipei_day", today_tp)
                    self._kv_put(conn, "day_baseline_equity", _fmt_dec(baseline))

                self._kv_put(conn, "disaster_latched", False)
                # The hard latch is cleared only here, after the caller has confirmed the shared Kill-Switch is clear.
                self._kv_put(conn, "hard_latched", False)
                for key, value in (("hard_ks_engaged", False), ("hard_ks_pending", False), ("hard_ks_record_id", None)):
                    self._kv_put(conn, key, value)
                self._bump_rev(conn)
                rev = int(json.loads(conn.execute("SELECT v FROM demo_kv WHERE k = ?", (ACCOUNT_REV_KV,)).fetchone()["v"]))
                # Sync cached account view in the same transaction so stale pre-rearm low equity
                # never causes GET /instances or GET /status to project a cleared latch back to True.
                acct_cached = self._kv_read(conn, "account_view_v1")
                if isinstance(acct_cached, dict):
                    acct_sync = dict(acct_cached)
                    acct_sync["equity_usdt"] = str(round(current_equity_usdt, 2))
                    acct_sync["equity_usdt_exact"] = _fmt_dec(current_equity_usdt)
                    acct_sync["equity_known"] = True
                    acct_sync["account_rev"] = rev
                    if isinstance(acct_sync.get("risk"), dict):
                        acct_sync["risk"] = {
                            **acct_sync["risk"],
                            "taipei_day": today_tp,
                            "day_baseline_usdt": str(round(baseline, 2)),
                            "dd_pct": str(round(max(ZERO, dd_pct), 4)),
                            "disaster_latched": False,
                            "hard_latched": False,
                            "newly_hard_latched": False,
                        }
                    self._kv_put(conn, "account_view_v1", acct_sync)
                conn.execute(
                    "INSERT INTO demo_events (ts_utc, level, title, detail_json) VALUES (?, ?, ?, ?)",
                    (
                        ts,
                        "warn",
                        "操作者已手動解除 Demo 極端日損停新增鎖定（同日基準維持不變）",
                        json.dumps(
                            {
                                "taipei_day": today_tp,
                                "day_baseline_usdt": str(round(baseline, 2)),
                                "equity_usdt": str(round(current_equity_usdt, 2)),
                                "current_dd_pct": str(round(max(ZERO, dd_pct), 2)),
                                "account_rev": rev,
                            },
                            ensure_ascii=False,
                        ),
                    ),
                )
            if self.fallback_latch_path.exists():
                if not self.write_fallback_latch(
                    soft_latched=False,
                    hard_latched=False,
                    persist_failed=False,
                    taipei_day=today_tp,
                    baseline_equity=baseline,
                    snapshot_equity=current_equity_usdt,
                    dd_pct=max(ZERO, dd_pct),
                    reason="cleared_by_operator",
                ):
                    raise DemoBrokerError("無法清除備援風控鎖檔，解除未完成")
            return {
                "taipei_day": today_tp,
                "day_baseline_usdt": str(round(baseline, 2)),
                "current_dd_pct": str(round(max(ZERO, dd_pct), 2)),
                "disaster_latched": False,
                "account_rev": rev,
            }

    def register_order_intent(
        self,
        cl_ord_id: str,
        inst_id: str,
        side: str,
        order_type: str,
        requested_qty: Decimal,
        *,
        ref_px: Decimal | None = None,
    ) -> None:
        """Write-ahead order ownership intent BEFORE network transmission.

        ``ref_px`` (2026-12-07 Phase A, P1-1) is the decision-time reference price (BBO mid) used by the
        soak guard's implementation shortfall; empty when unknown.
        """
        if not cl_ord_id:
            return
        ts = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        ref_s = _fmt_dec(ref_px) if ref_px is not None and ref_px > ZERO else ""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO demo_orders
                  (cl_ord_id, ts_utc, inst_id, side, order_type, requested_qty, filled_qty, avg_px, fee_usdt, state, reason, tag,
                   ref_px)
                VALUES (?, ?, ?, ?, ?, ?, '0', '0', '0', 'SUBMITTING', 'write_ahead_intent', ?, ?)
                ON CONFLICT(cl_ord_id) DO NOTHING
                """,
                (cl_ord_id, ts, inst_id, side, order_type, str(requested_qty), CATOS_ORDER_TAG, ref_s),
            )
            self._bump_rev(conn)

    def owns_order(self, cl_ord_id: str) -> bool:
        if not cl_ord_id:
            return False
        with self._connect() as conn:
            row = conn.execute("SELECT 1 FROM demo_orders WHERE cl_ord_id = ? LIMIT 1", (cl_ord_id,)).fetchone()
            return row is not None

    def get_owned_positions_qty(self) -> dict[str, Decimal]:
        """Exact net base-asset ownership computed from this engine's own filled orders."""
        with localcontext(ACCOUNTING_CTX):
            with self._connect() as conn:
                rows = conn.execute("SELECT inst_id, side, filled_qty FROM demo_orders").fetchall()
                adj = conn.execute(
                    "SELECT inst_id, side, base_qty FROM demo_external_adjustments WHERE status = 'applied'"
                ).fetchall()
            net: dict[str, Decimal] = {}
            for r in rows:
                fq = D(str(r["filled_qty"] or "0"))
                if fq <= ZERO:
                    continue
                iid = str(r["inst_id"])
                signed = fq if str(r["side"]).lower() == "buy" else -fq
                net[iid] = net.get(iid, ZERO) + signed
            # Verified exchange-side reductions (ADL) without an order of ours.
            for r in adj:
                q = D(str(r["base_qty"] or "0"))
                if q <= ZERO:
                    continue
                iid = str(r["inst_id"])
                net[iid] = net.get(iid, ZERO) + (q if str(r["side"]).lower() == "buy" else -q)
            return {k: v for k, v in net.items() if abs(v) > D("1e-12")}

    def position_starts_ms(self, projected_orders: list[OrderResult] | None = None) -> dict[str, int]:
        """2026-12-08 R1 B5: per instrument, when the CURRENT continuous holding of this engine began (ms).

        Replays our own fills (write-ahead time, always <= the fill) and applied ADL adjustments in time
        order; the start resets whenever the net crosses or touches zero. Instruments held now only.

        ``projected_orders`` (dry runs) overlays would-be ``record_order`` updates in memory (preserving each
        existing row's original ``rowid`` and write-ahead ``ts_utc``, matching ``record_order``'s upsert) so
        dry-run ADL pre-position filtering matches a real run after recording those fills."""
        with localcontext(ACCOUNTING_CTX):
            events: list[tuple[int, int, str, Decimal]] = []
            now_ms = int(datetime.now(UTC).timestamp() * 1000)
            with self._connect() as conn:
                order_rows: dict[str, tuple[int, int, str, str, Decimal]] = {}
                max_rowid = 0
                for r in conn.execute(
                    "SELECT cl_ord_id, rowid, ts_utc, inst_id, side, filled_qty FROM demo_orders"
                ).fetchall():
                    rid = int(r["rowid"])
                    max_rowid = max(max_rowid, rid)
                    try:
                        ms = int(datetime.strptime(str(r["ts_utc"]), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp() * 1000)
                    except ValueError:
                        ms = 0
                    order_rows[str(r["cl_ord_id"])] = (
                        ms,
                        rid,
                        str(r["inst_id"]),
                        str(r["side"]),
                        D(str(r["filled_qty"] or "0")),
                    )
                if projected_orders:
                    for res in projected_orders:
                        cid = res.cl_ord_id
                        if cid in order_rows:
                            ms, rid, iid, side, prev_fq = order_rows[cid]
                            eff_fq = max(prev_fq, res.filled_qty)
                            order_rows[cid] = (ms, rid, iid or res.inst_id, side or res.side, eff_fq)
                        else:
                            max_rowid += 1
                            order_rows[cid] = (now_ms, max_rowid, res.inst_id, res.side, res.filled_qty)
                for ms, rid, iid, side, fq in order_rows.values():
                    if fq <= ZERO:
                        continue
                    events.append((ms, rid, iid, fq if side.lower() == "buy" else -fq))
                for r in conn.execute(
                    "SELECT ts_ms, inst_id, side, base_qty FROM demo_external_adjustments WHERE status = 'applied'"
                ).fetchall():
                    q = D(str(r["base_qty"] or "0"))
                    if q <= ZERO:
                        continue
                    events.append((int(r["ts_ms"] or 0), 1 << 62, str(r["inst_id"]), q if str(r["side"]).lower() == "buy" else -q))
            events.sort(key=lambda e: (e[0], e[1]))
            net: dict[str, Decimal] = {}
            start: dict[str, int] = {}
            eps = D("1e-12")
            for ms, _rid, iid, signed in events:
                before = net.get(iid, ZERO)
                after = before + signed
                net[iid] = after
                if abs(after) <= eps:
                    start.pop(iid, None)
                elif abs(before) <= eps or (before > ZERO) != (after > ZERO):
                    start[iid] = ms  # opened from flat, or flipped through zero
            return {k: v for k, v in start.items() if abs(net.get(k, ZERO)) > eps}

    def has_managed_spot_orders(self, inst_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM demo_orders WHERE inst_id = ? AND state = 'FILLED' LIMIT 1", (inst_id,)
            ).fetchone()
            return row is not None

    def get_unresolved_orders(self) -> list[dict[str, str]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT cl_ord_id, inst_id, state, reason, side, order_type, requested_qty, ts_utc FROM demo_orders"
                " WHERE state IN ('SUBMITTING', 'UNKNOWN', 'LIVE', 'PARTIAL')"
            ).fetchall()
            return [
                {
                    "cl_ord_id": str(r["cl_ord_id"]),
                    "inst_id": str(r["inst_id"]),
                    "state": str(r["state"]),
                    "reason": str(r["reason"] or ""),
                    "side": str(r["side"] or ""),
                    "order_type": str(r["order_type"] or ""),
                    "requested_qty": str(r["requested_qty"] or "0"),
                    "ts_utc": str(r["ts_utc"] or ""),
                }
                for r in rows
            ]

    def projected_fill_delta(self, results: list[OrderResult]) -> dict[str, Decimal]:
        """2026-12-08 R2-B2: owned-quantity change ``record_order`` WOULD make for ``results`` (read only).

        Mirrors ``record_order`` (a known fill never regresses) so a dry run can project resolved orders of
        ours into its ownership view without writing ``demo_orders``."""
        delta: dict[str, Decimal] = {}
        prev_by_id: dict[str, tuple[Decimal, str, str]] = {}
        with localcontext(ACCOUNTING_CTX), self._connect() as conn:
            for res in results:
                if res.cl_ord_id not in prev_by_id:
                    row = conn.execute(
                        "SELECT filled_qty, side, inst_id FROM demo_orders WHERE cl_ord_id = ?", (res.cl_ord_id,)
                    ).fetchone()
                    prev_by_id[res.cl_ord_id] = (
                        (D(str(row["filled_qty"] or "0")), str(row["side"] or ""), str(row["inst_id"] or ""))
                        if row is not None
                        else (ZERO, "", "")
                    )
                prev, side, iid = prev_by_id[res.cl_ord_id]
                eff = max(prev, res.filled_qty)
                inc = eff - prev
                side = (side or res.side or "").lower()
                iid = iid or res.inst_id
                prev_by_id[res.cl_ord_id] = (eff, side, iid)
                if inc <= ZERO or side not in ("buy", "sell") or not iid:
                    continue
                delta[iid] = delta.get(iid, ZERO) + (inc if side == "buy" else -inc)
        return {k: v for k, v in delta.items() if v != ZERO}

    def count_new_funding_bills(self, bills: list[dict[str, Any]]) -> int:
        """R2-B2: how many of ``bills`` ``sync_funding_bills`` would insert (read only, for dry runs)."""
        ids = [str(b["bill_id"]) for b in bills if b.get("bill_id")]
        if not ids:
            return 0
        with self._connect() as conn:
            known = {
                str(r["bill_id"])
                for r in conn.execute("SELECT bill_id FROM demo_funding_bills").fetchall()
            }
        return len(set(ids) - known)

    def get_orders_since(self, ts_utc: str, limit: int = 2000) -> list[dict[str, Any]]:
        """2026-12-08 Obs-R2-1: every order row written at or after ``ts_utc`` (``%Y-%m-%dT%H:%M:%SZ``), newest
        first, capped at ``limit`` so one Taipei day of segmented BBO chases is never cut at a display window."""
        with self._connect() as conn:
            return [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM demo_orders WHERE ts_utc >= ? ORDER BY ts_utc DESC LIMIT ?",
                    (ts_utc, int(limit)),
                ).fetchall()
            ]

    def record_order(self, order: OrderResult) -> None:
        """Idempotently record order result while NEVER regressing known filled_qty down on ambiguous UNKNOWN updates."""
        ts = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with localcontext(ACCOUNTING_CTX), self._connect() as conn:
            existing = conn.execute(
                "SELECT filled_qty, avg_px, fee_usdt, state FROM demo_orders WHERE cl_ord_id = ?",
                (order.cl_ord_id,),
            ).fetchone()
            eff_filled = order.filled_qty
            eff_avg_px = order.avg_fill_px
            eff_fee = order.fee_usdt
            if existing is not None:
                prev_filled = D(str(existing["filled_qty"] or "0"))
                if prev_filled > eff_filled:
                    eff_filled = prev_filled
                    if eff_avg_px <= ZERO:
                        eff_avg_px = D(str(existing["avg_px"] or "0"))
                    if eff_fee <= ZERO:
                        eff_fee = D(str(existing["fee_usdt"] or "0"))
            conn.execute(
                """
                INSERT INTO demo_orders
                  (cl_ord_id, ts_utc, inst_id, side, order_type, requested_qty, filled_qty, avg_px, fee_usdt, state, reason, tag)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(cl_ord_id) DO UPDATE SET
                  filled_qty=excluded.filled_qty, avg_px=excluded.avg_px, fee_usdt=excluded.fee_usdt,
                  state=excluded.state, reason=excluded.reason
                """,
                (
                    order.cl_ord_id,
                    ts,
                    order.inst_id,
                    order.side,
                    order.order_type,
                    str(order.requested_qty),
                    str(eff_filled),
                    str(eff_avg_px),
                    str(eff_fee),
                    order.state,
                    order.reason,
                    order.tag,
                ),
            )
            self._bump_rev(conn)

    def sync_funding_bills(self, bills: list[dict[str, Any]]) -> int:
        inserted = 0
        with self._connect() as conn:
            for b in bills:
                if not b.get("bill_id"):
                    continue
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO demo_funding_bills
                      (bill_id, ts_ms, inst_id, ccy, pnl, bal_chg, fee)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        b["bill_id"],
                        int(b["ts_ms"]),
                        b["inst_id"],
                        b["ccy"],
                        b["pnl"],
                        b["bal_chg"],
                        b["fee"],
                    ),
                )
                if cur.rowcount > 0:
                    inserted += 1
        return inserted

    def log_event(self, level: str, title: str, detail: dict[str, Any] | None = None) -> None:
        ts = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO demo_events (ts_utc, level, title, detail_json) VALUES (?, ?, ?, ?)",
                (ts, level, title, json.dumps(detail or {}, ensure_ascii=False)),
            )

    def get_history(self, limit: int = 30) -> dict[str, Any]:
        with self._connect() as conn:
            orders = [
                dict(r)
                for r in conn.execute("SELECT * FROM demo_orders ORDER BY ts_utc DESC LIMIT ?", (limit,)).fetchall()
            ]
            bills = [
                dict(r)
                for r in conn.execute("SELECT * FROM demo_funding_bills ORDER BY ts_ms DESC LIMIT ?", (limit,)).fetchall()
            ]
            # P2-3 FIX: Exact full-table sum across ALL reconciled bills, not just LIMIT N!
            all_pnls = conn.execute("SELECT pnl FROM demo_funding_bills").fetchall()
            total_funding = sum((D(r["pnl"]) for r in all_pnls), ZERO)
            total_bills_count = len(all_pnls)
            # Exact full-table fee sum over every recorded order (display only, not a risk input).
            all_fees = conn.execute("SELECT fee_usdt FROM demo_orders").fetchall()
            total_fees = sum((D(r["fee_usdt"]) for r in all_fees if r["fee_usdt"] not in (None, "")), ZERO)
            events = [
                {
                    "id": r["id"],
                    "ts_utc": r["ts_utc"],
                    "level": r["level"],
                    "title": r["title"],
                    "detail": json.loads(r["detail_json"]),
                }
                for r in conn.execute("SELECT * FROM demo_events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            ]
            adjustments = [
                dict(r)
                for r in conn.execute(
                    "SELECT bill_id, ts_ms, bill_type, sub_type, inst_id, side, base_qty, px, status, shares_applied,"
                    " recorded_at FROM demo_external_adjustments ORDER BY ts_ms DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            ]
            return {
                "orders": orders,
                "external_adjustments": adjustments,
                "funding_bills": bills,
                "total_funding_bills_count": total_bills_count,
                "total_funding_reconciled_usdt": str(round(total_funding, 6)),
                "total_fees_usdt": str(round(total_fees, 6)),
                "total_orders_count": len(all_fees),
                "events": events,
            }
