"""Isolated SQLite WAL audit ledger for CatOS-Lite OKX Demo executions and Taipei daily risk state."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal, localcontext
from pathlib import Path
from typing import Any, NamedTuple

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


_OWNED_ORDERS = """
    SELECT o.cl_ord_id, o.rowid, o.ts_utc, o.inst_id, o.side, o.filled_qty, k.v AS base_fee
    FROM demo_orders o LEFT JOIN demo_kv k ON k.k = 'spot_base_fee:' || o.cl_ord_id
"""


class _OwnedFill(NamedTuple):
    iid: str
    side: str
    gross: Decimal
    base_fee: Decimal

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> _OwnedFill:
        return cls(row["inst_id"], row["side"].lower(), D(row["filled_qty"]), D(json.loads(row["base_fee"] or '"0"')))

    @property
    def signed(self) -> Decimal:
        return (self.gross if self.side == "buy" else -self.gross) + self.base_fee

    def updated(self, result: OrderResult) -> _OwnedFill:
        if result.filled_qty <= self.gross:
            return self
        return self._replace(gross=result.filled_qty, base_fee=result.base_fee_delta)


class DemoExecutionStore:
    """Isolated SQLite WAL audit ledger for OKX Demo executions, Taipei daily risk state & funding bills."""

    def __init__(self, work_dir: Path):
        self.work_dir = work_dir
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.work_dir / "lite_demo.sqlite3"
        self._init_db()
        with self._connect() as conn:
            self.legacy_warning = (
                "舊帳缺少逐筆成交依據，可能重複計費或漏記成交。請人工核對，已暫停新單。"
                if self._legacy(conn) else ""
            )

    @staticmethod
    def _legacy(conn: sqlite3.Connection) -> bool:
        return (not conn.execute("SELECT 1 FROM demo_kv WHERE k='fill_tracking' AND v='1'").fetchone()
                and bool(conn.execute("SELECT 1 FROM demo_orders LIMIT 1").fetchone()))

    def _begin_order_write(self, conn: sqlite3.Connection) -> None:
        conn.execute("BEGIN IMMEDIATE")
        if self._legacy(conn):
            raise DemoBrokerError(self.legacy_warning or "舊帳需人工核對")
        conn.execute("INSERT OR IGNORE INTO demo_kv VALUES ('fill_tracking','1')")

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
            if "ref_px" not in cols and not self._legacy(conn):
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
            today_tp = _taipei_today(now_utc)
            saved_day = self.kv_get("taipei_day")
            latched = bool(self.kv_get("disaster_latched", False))
            hard_latched = bool(self.kv_get("hard_latched", False))
            baseline_raw = self.kv_get("day_baseline_equity")

            if saved_day != today_tp or baseline_raw is None:
                if current_equity_usdt > ZERO:
                    baseline = current_equity_usdt
                    self.kv_set("taipei_day", today_tp)
                    r6 = round(baseline, 6)
                    self.kv_set("day_baseline_equity", str(r6) if r6 == baseline else str(baseline))
                else:
                    baseline = ZERO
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
                self.kv_set("hard_latched", True)
                self.kv_set("disaster_latched", True)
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
            today_tp = _taipei_today(now_utc)
            saved_day = self.kv_get("taipei_day")
            latched = bool(self.kv_get("disaster_latched", False))
            hard_saved = bool(self.kv_get("hard_latched", False))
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
                }
            if not has_baseline:
                baseline = current_equity_usdt
            else:
                baseline = D(str(baseline_raw))
            dd_pct = ((baseline - current_equity_usdt) / baseline * HUNDRED) if baseline > ZERO else ZERO
            out = {
                "taipei_day": today_tp,
                "day_baseline_equity": baseline,
                # False when today's baseline was never persisted: the value above is then just the
                # current equity, so callers must not present it as a real day baseline.
                "baseline_known": has_baseline,
                "dd_pct": dd_pct,
                "disaster_latched": latched or (dd_pct >= disaster_daily_loss_pct),
                "hard_latched": hard_saved,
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
        disaster_daily_loss_pct: Decimal = D("10.0"),  # noqa: B008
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
                    r6 = round(baseline, 6)
                    self._kv_put(conn, "day_baseline_equity", str(r6) if r6 == baseline else str(baseline))

                self._kv_put(conn, "disaster_latched", False)
                # The hard latch is cleared only here, after the caller has confirmed the shared Kill-Switch is clear.
                self._kv_put(conn, "hard_latched", False)
                for key, value in (("hard_ks_engaged", False), ("hard_ks_pending", False), ("hard_ks_record_id", None)):
                    self._kv_put(conn, key, value)
                self._bump_rev(conn)
                rev = int(json.loads(conn.execute("SELECT v FROM demo_kv WHERE k = ?", (ACCOUNT_REV_KV,)).fetchone()["v"]))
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
            self._begin_order_write(conn)
            inserted = conn.execute(
                """
                INSERT INTO demo_orders
                  (cl_ord_id, ts_utc, inst_id, side, order_type, requested_qty, filled_qty, avg_px, fee_usdt, state, reason, tag,
                   ref_px)
                VALUES (?, ?, ?, ?, ?, ?, '0', '0', '0', 'SUBMITTING', 'write_ahead_intent', ?, ?)
                ON CONFLICT(cl_ord_id) DO NOTHING
                """,
                (cl_ord_id, ts, inst_id, side, order_type, str(requested_qty), CATOS_ORDER_TAG, ref_s),
            )
            if not inserted.rowcount:
                raise DemoBrokerError("clOrdId 不得重複使用")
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
                rows = conn.execute(_OWNED_ORDERS).fetchall()
                adj = conn.execute(
                    "SELECT inst_id, side, base_qty FROM demo_external_adjustments WHERE status = 'applied'"
                ).fetchall()
            net: dict[str, Decimal] = {}
            for r in rows:
                fill = _OwnedFill.from_row(r)
                if fill.gross > ZERO:
                    net[fill.iid] = net.get(fill.iid, ZERO) + fill.signed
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
                order_rows: dict[str, tuple[int, int, _OwnedFill]] = {}
                max_rowid = 0
                for r in conn.execute(_OWNED_ORDERS).fetchall():
                    rid = int(r["rowid"])
                    max_rowid = max(max_rowid, rid)
                    try:
                        ms = int(datetime.strptime(str(r["ts_utc"]), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp() * 1000)
                    except ValueError:
                        ms = 0
                    order_rows[str(r["cl_ord_id"])] = (ms, rid, _OwnedFill.from_row(r))
                if projected_orders:
                    for res in projected_orders:
                        cid = res.cl_ord_id
                        if cid in order_rows:
                            ms, rid, prev = order_rows[cid]
                        else:
                            max_rowid += 1
                            ms, rid, prev = now_ms, max_rowid, _OwnedFill(res.inst_id, res.side.lower(), ZERO, ZERO)
                        order_rows[cid] = (ms, rid, prev.updated(res))
                for ms, rid, fill in order_rows.values():
                    if fill.gross > ZERO:
                        events.append((ms, rid, fill.iid, fill.signed))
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
                "SELECT *, (SELECT v FROM demo_kv WHERE k = 'fills:' || cl_ord_id) AS proof FROM demo_orders"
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
                    "filled_qty": r["filled_qty"],
                    "proof": r["proof"] or "[]",
                }
                for r in rows
            ]

    def projected_fill_delta(self, results: list[OrderResult]) -> dict[str, Decimal]:
        """2026-12-08 R2-B2: owned-quantity change ``record_order`` WOULD make for ``results`` (read only).

        Mirrors ``record_order`` (a known fill never regresses) so a dry run can project resolved orders of
        ours into its ownership view without writing ``demo_orders``."""
        delta: dict[str, Decimal] = {}
        prev_by_id: dict[str, _OwnedFill] = {}
        with localcontext(ACCOUNTING_CTX), self._connect() as conn:
            for res in results:
                if res.cl_ord_id not in prev_by_id:
                    row = conn.execute(
                        _OWNED_ORDERS + " WHERE o.cl_ord_id = ?", (res.cl_ord_id,)
                    ).fetchone()
                    prev_by_id[res.cl_ord_id] = (
                        _OwnedFill.from_row(row)
                        if row is not None
                        else _OwnedFill(res.inst_id, res.side.lower(), ZERO, ZERO)
                    )
                prev = prev_by_id[res.cl_ord_id]
                current = prev.updated(res)
                prev_by_id[res.cl_ord_id] = current
                if current.side in ("buy", "sell") and current.iid:
                    delta[current.iid] = delta.get(current.iid, ZERO) + (current.signed - prev.signed)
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

    @staticmethod
    def validate_result(existing: Any, order: OrderResult) -> None:
        """A terminal reply must cover all confirmed trades, including their exact fees."""
        if (existing["inst_id"] != order.inst_id or existing["side"] != order.side
                or (order.state == "FILLED" and order.filled_qty != D(existing["requested_qty"]))
                or order.filled_qty > D(existing["requested_qty"])):
            raise DemoBrokerError("委託身分或成交量不符")
        if order.state == "UNKNOWN" and not order.filled_qty:
            return
        known = {tuple(row) for row in json.loads(existing["proof"] or "[]")}
        if order.filled_qty < D(existing["filled_qty"]) or not known.issubset(order.fill_proof):
            raise DemoBrokerError("成交明細遺漏或衝突，保留已確認紀錄")

    def record_order(self, order: OrderResult) -> None:
        """Idempotently record order result while NEVER regressing known filled_qty down on ambiguous UNKNOWN updates."""
        ts = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with localcontext(ACCOUNTING_CTX), self._connect() as conn:
            self._begin_order_write(conn)
            existing = conn.execute(
                "SELECT *, (SELECT v FROM demo_kv WHERE k = 'fills:' || cl_ord_id) AS proof "
                "FROM demo_orders WHERE cl_ord_id = ?",
                (order.cl_ord_id,),
            ).fetchone()
            eff_filled = order.filled_qty
            eff_avg_px = order.avg_fill_px
            eff_fee = order.fee_usdt
            if existing is not None:
                prev_filled = D(str(existing["filled_qty"] or "0"))
                # Polls are cumulative. Never pair a larger quantity with a stale price/fee,
                # or let a late live snapshot reopen a terminal order.
                terminal = ("FILLED", "CANCELED", "REJECTED")
                if existing["state"] in terminal and order.state not in terminal and eff_filled <= prev_filled:
                    return
                self.validate_result(existing, order)
                if prev_filled >= eff_filled:
                    eff_filled = prev_filled
                    eff_avg_px = D(str(existing["avg_px"] or "0"))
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
            # One cumulative fee per order in the same transaction as its gross quantity.
            if order.fill_proof:
                self._kv_put(conn, "fills:" + order.cl_ord_id, order.fill_proof)
            if not order.inst_id.endswith("-SWAP") and eff_filled > ZERO and (not existing or eff_filled > prev_filled):
                self._kv_put(conn, "spot_base_fee:" + order.cl_ord_id, str(order.base_fee_delta))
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
                "legacy_warning": self.legacy_warning,
                "external_adjustments": adjustments,
                "funding_bills": bills,
                "total_funding_bills_count": total_bills_count,
                "total_funding_reconciled_usdt": str(round(total_funding, 6)),
                "total_fees_usdt": _fmt_dec(total_fees),
                "total_orders_count": len(all_fees),
                "events": events,
            }
