"""Unified fail-closed entry risk gate shared across all CatOS-Lite order entry paths.

Every order-producing path (Demo rebalance / reconciler / maker-chase requote / Demo min roundtrip,
Paper step rebalance / single-strategy exit) consults the same risk rules:
  1. Distinguish valid non-positive equity (<= 0 -> hard daily loss) from missing/invalid equity
     (equity_known=False -> fail-closed block new risk + alert, never trigger false hard flatten).
  2. Persist soft/hard daily-loss latches BEFORE any trade side-effect; on hard breach, engage the
     shared Kill-Switch independently of SQLite; on SQLite write failure, write an independent atomic
     fallback latch file so restarts after a write error still block new exposure.
  3. Propagate every qualified snapshot breach (including preflight and mid-run post-fill checks)
     monotonically within a run so rebounds never wash out an observed breach; dry runs stay strictly
     read-only and project the same decisions in memory.
  4. Never block legal reductions, closes, required hedge rollbacks, or emergency flattens.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from decimal import Context, Decimal, FloatOperation, InvalidOperation, ROUND_HALF_EVEN, localcontext
import sqlite3
from pathlib import Path
from typing import Any

from .broker import AccountSnapshot, BrokerAdapter
from .config import LitePortfolioConfig

D = Decimal
ZERO = D("0")
HUNDRED = D("100")
TAIPEI_TZ = timezone(timedelta(hours=8))
KILL_SWITCH_ACTOR = "catos-portfolio"
ACCOUNTING_CTX = Context(prec=50, rounding=ROUND_HALF_EVEN, Emin=-99, Emax=99)
ACCOUNTING_CTX.traps[FloatOperation] = True


def _fmt_dec(val: Decimal) -> str:
    with localcontext(ACCOUNTING_CTX):
        s = format(val.normalize(), "f")
        if "." in s:
            s = s.rstrip("0").rstrip(".")
        return s or "0"


def _taipei_today(now_utc: datetime | None = None) -> str:
    dt = now_utc or datetime.now(UTC)
    return dt.astimezone(TAIPEI_TZ).strftime("%Y-%m-%d")


def parse_optional_decimal(val: Any) -> Decimal | None:
    """Parse finite Decimal or return None for missing/blank/invalid/NaN/Inf values.

    Crucially preserves valid ``"0"`` and negative numbers as ``Decimal`` instead of conflating
    missing exchange fields with zero equity.
    """
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, Decimal):
        return val if val.is_finite() else None
    s = str(val).strip()
    if not s:
        return None
    try:
        out = D(s)
    except (InvalidOperation, ValueError):
        return None
    return out if out.is_finite() else None


def would_increase_or_reverse(
    cur_qty: Decimal,
    tgt_qty: Decimal,
    *,
    eps: Decimal = ZERO,
) -> tuple[bool, bool]:
    """Return ``(increases_abs, reverses_sign)`` for a position transition ``cur_qty -> tgt_qty``."""
    with localcontext(ACCOUNTING_CTX):
        reverses = (cur_qty > eps and tgt_qty < -eps) or (cur_qty < -eps and tgt_qty > eps)
        increases = (not reverses) and (abs(tgt_qty) > abs(cur_qty) + eps)
        return increases, reverses


@dataclass(frozen=True)
class DailyLossEval:
    equity_known: bool
    equity_usdt: Decimal | None
    dd_pct: Decimal | None
    soft_triggered: bool
    hard_triggered: bool


def evaluate_daily_loss_snapshot(
    equity_usdt: Decimal | None,
    *,
    equity_known: bool,
    baseline_equity: Decimal | None,
    soft_limit_pct: Decimal,
    hard_limit_pct: Decimal | None = None,
) -> DailyLossEval:
    """Evaluate soft/hard daily-loss thresholds for one snapshot.

    - ``equity_known=False`` or ``equity_usdt is None`` never triggers a false hard flatten.
    - Valid ``equity_usdt <= 0`` with ``baseline_equity > 0`` computes ``dd_pct >= 100%`` and triggers
      both soft and hard lines.
    """
    if not equity_known or equity_usdt is None:
        return DailyLossEval(False, None, None, False, False)
    with localcontext(ACCOUNTING_CTX):
        if baseline_equity is None or baseline_equity <= ZERO:
            return DailyLossEval(True, equity_usdt, ZERO, False, False)
        dd_pct = ((baseline_equity - equity_usdt) / baseline_equity) * HUNDRED
        hard_hit = hard_limit_pct is not None and hard_limit_pct > ZERO and dd_pct >= hard_limit_pct
        soft_hit = hard_hit or (soft_limit_pct > ZERO and dd_pct >= soft_limit_pct)
        return DailyLossEval(True, equity_usdt, dd_pct, soft_hit, hard_hit)


def _check_kill_switch(path: Path | None) -> bool:
    if path is None:
        return False
    from catos.kill_switch import status as kill_switch_status

    return bool(kill_switch_status(path)["engaged"])


def _engage_shared_kill_switch_record(kill_switch_path: Path | None, reason: str) -> tuple[str, str | None]:
    if kill_switch_path is None:
        return "no_kill_switch_path", None
    from catos.kill_switch import KillSwitchError
    from catos.kill_switch import engage as ks_engage

    try:
        rec, appended = ks_engage(
            reason=f"catos-portfolio {reason}"[:200],
            actor=KILL_SWITCH_ACTOR,
            path=kill_switch_path,
        )
        return ("engaged" if appended else "already_engaged"), str(rec.get("record_id") or "") or None
    except (KillSwitchError, OSError, ValueError) as exc:
        return f"engage_failed:{type(exc).__name__}", None


@dataclass(frozen=True)
class EntryGateDecision:
    allow_increase: bool
    must_flatten: bool
    kill_switch_engaged: bool
    soft_latched: bool
    hard_latched: bool
    latch_persist_failed: bool
    equity_unknown: bool
    reasons: tuple[str, ...]
    taipei_day: str
    day_baseline_equity: Decimal
    snapshot_equity_usdt: Decimal | None
    dd_pct: Decimal | None
    daily_loss_soft_triggered: bool
    daily_loss_hard_triggered: bool
    ks_engage_note: str | None = None


class DemoEntryRiskGate:
    """Single-source entry risk gate for all OKX Demo order entry paths.

    Monotonically tracks daily-loss breaches across preflight -> pre-reconcile -> reconcile start ->
    pre-increase / maker-chase requote -> post-trade, persisting latches BEFORE any trade side-effect
    (or projecting read-only in ``dry_run``).
    """

    def __init__(
        self,
        *,
        store: Any,
        config: LitePortfolioConfig,
        kill_switch_path: Path | None = None,
        dry_run: bool = False,
        now_utc: datetime | None = None,
        run_key: str = "",
        extra_block_reasons: tuple[str, ...] = (),
        bump_rev: bool = True,
        health_check: Callable[[Decimal], bool] | None = None,
        ks_engager: Callable[[Path | None, str], tuple[str, str | None]] | None = None,
    ) -> None:
        self.store = store
        self.config = config
        self.kill_switch_path = kill_switch_path
        self.dry_run = dry_run
        self.now_utc = now_utc
        self.run_key = run_key
        self.bump_rev = bump_rev
        self._extra_reasons: list[str] = [r for r in extra_block_reasons if r]
        self.health_check = health_check
        self._ks_engager = ks_engager or _engage_shared_kill_switch_record

        self.taipei_day: str = _taipei_today(now_utc)
        self.day_baseline_equity: Decimal = ZERO
        self.soft_latched: bool = False
        self.hard_latched: bool = False
        self.newly_soft_latched: bool = False
        self.newly_hard_latched: bool = False
        self.daily_loss_soft_triggered: bool = False
        self.daily_loss_hard_triggered: bool = False
        self.latch_persist_failed: bool = False
        self.equity_unknown: bool = False
        self.kill_switch_engaged: bool = False
        self.ks_engage_note: str | None = None
        self.last_equity_usdt: Decimal | None = None
        self.last_dd_pct: Decimal | None = None
        self._ks_attempted_for_hard: bool = False

    def add_block_reason(self, reason: str) -> None:
        if reason and reason not in self._extra_reasons:
            self._extra_reasons.append(reason)

    def _read_store_baseline_and_flags(self) -> tuple[bool, bool, bool, Decimal, bool]:
        """Return ``(soft, hard, persist_failed, baseline, baseline_known)`` fail-closed."""
        try:
            flags = self.store.effective_risk_flags()
            if self.store.kv_get("share_sync_mismatch"):
                self.add_block_reason("share_sync_mismatch")
            nr = self.store.kv_get(FLATTEN_NEEDS_RECONCILE_KV)
            if isinstance(nr, dict) and nr.get("active"):
                self.add_block_reason("flatten_needs_reconcile")
            soft = bool(flags.get("soft_latched", False))
            hard = bool(flags.get("hard_latched", False))
            pfail = bool(flags.get("persist_failed", False))
        except (OSError, sqlite3.Error, ValueError, AttributeError):
            soft, hard, pfail = True, False, True
        baseline = ZERO
        baseline_known = False
        try:
            saved_day = self.store.kv_get("taipei_day")
            raw_base = self.store.kv_get("day_baseline_equity")
            if saved_day == self.taipei_day:
                parsed = parse_optional_decimal(raw_base)
                if parsed is not None and parsed > ZERO:
                    baseline = parsed
                    baseline_known = True
                else:
                    # A damaged same-day baseline cannot be treated as a fresh start.
                    self.add_block_reason("invalid_day_baseline")
        except (OSError, sqlite3.Error, ValueError):
            pfail = True
            soft = True
        return soft, hard, pfail, baseline, baseline_known

    def _note_hard_ks_best_effort(self, note: str, rid: str | None) -> None:
        try:
            if note in ("engaged", "already_engaged"):
                self.store.kv_set_many({"hard_ks_engaged": True, "hard_ks_pending": False, "hard_ks_record_id": rid})
            else:
                self.store.kv_set("hard_ks_pending", True)
        except (OSError, sqlite3.Error):
            self.latch_persist_failed = True

    def _persist_breach_or_fallback(self, ev: DailyLossEval, stage: str) -> None:
        assert ev.equity_usdt is not None and ev.dd_pct is not None
        hard = ev.hard_triggered or self.hard_latched
        self.newly_soft_latched |= not self.soft_latched
        self.newly_hard_latched |= hard and not self.hard_latched
        self.hard_latched |= hard
        self.soft_latched = True
        if self.dry_run:
            return
        if hard and self.newly_hard_latched and not self._ks_attempted_for_hard:
            self._ks_attempted_for_hard = True
            note, rid = self._ks_engager(self.kill_switch_path, f"hard_daily_loss:{stage}")
            self.ks_engage_note = note
            self._note_hard_ks_best_effort(note, rid)
        try:
            self.store.begin_risk_latch(hard=hard)
            self.store.persist_reconcile_daily_loss(
                hard_triggered=hard, taipei_day=self.taipei_day, baseline_equity=self.day_baseline_equity,
                snapshot_equity=ev.equity_usdt, dd_pct=ev.dd_pct, run_key=self.run_key or stage,
                bump_rev=self.bump_rev,
            )
        except (OSError, sqlite3.Error, ValueError) as exc:
            self._fallback(ev.equity_usdt, ev.dd_pct, stage, exc)

    def _fallback(self, equity: Decimal, dd: Decimal, stage: str, exc: Exception) -> None:
        self.latch_persist_failed = self.soft_latched = True
        saved = self.store.write_fallback_latch(
            soft_latched=True, hard_latched=self.hard_latched, persist_failed=True,
            taipei_day=self.taipei_day, baseline_equity=self.day_baseline_equity,
            snapshot_equity=equity, dd_pct=dd, reason=f"{stage}:{type(exc).__name__}:{exc}",
        )
        if not saved:
            self.add_block_reason("latch_fallback_failed")
            # Do not clear the committed intent, even if storage recovers in this run.
            try:
                self.store.begin_risk_latch(hard=self.hard_latched)
            except (OSError, sqlite3.Error, ValueError):
                self.add_block_reason("latch_storage_unavailable")

    def check(
        self,
        equity_usdt: Decimal | None = None,
        *,
        equity_known: bool = True,
        stage: str = "check",
    ) -> EntryGateDecision:
        """Evaluate all locks + optional snapshot observation and persist breaches immediately."""
        ks_now = _check_kill_switch(self.kill_switch_path)
        db_soft, db_hard, db_pfail, db_base, db_base_known = self._read_store_baseline_and_flags()

        if db_soft:
            self.soft_latched = True
        if db_hard:
            self.hard_latched = True
            self.soft_latched = True
        if db_pfail:
            self.latch_persist_failed = True
            self.soft_latched = True
        if db_base_known:
            self.day_baseline_equity = db_base

        ev = DailyLossEval(False, None, None, False, False)
        if equity_usdt is not None or not equity_known:
            if not equity_known or equity_usdt is None:
                self.equity_unknown = True
            else:
                self.last_equity_usdt = equity_usdt
                # Establish Taipei-day baseline if not yet persisted for today.
                if not db_base_known and self.day_baseline_equity <= ZERO:
                    if equity_usdt <= ZERO or db_pfail or "invalid_day_baseline" in self._extra_reasons:
                        self.add_block_reason("baseline_unavailable")
                    elif self.dry_run:
                        self.day_baseline_equity = equity_usdt
                    else:
                        try:
                            self.day_baseline_equity = self.store.ensure_day_baseline(
                                equity_usdt, taipei_day=self.taipei_day,
                            )
                        except (OSError, sqlite3.Error, ValueError) as exc:
                            self._fallback(equity_usdt, ZERO, f"baseline_{stage}", exc)
                if not self.dry_run and (db_soft or db_hard):
                    self.store.heal_fallback_latch_to_db(bump_rev=self.bump_rev)

                ev = evaluate_daily_loss_snapshot(
                    equity_usdt,
                    equity_known=True,
                    baseline_equity=self.day_baseline_equity,
                    soft_limit_pct=self.config.disaster_daily_loss_pct,
                    hard_limit_pct=self.config.hard_daily_loss_pct,
                )
                self.last_dd_pct = ev.dd_pct
                if ev.soft_triggered:
                    self.daily_loss_soft_triggered = True
                    self.daily_loss_hard_triggered |= ev.hard_triggered
                    if not db_soft or (ev.hard_triggered and not db_hard) or db_pfail:
                        self._persist_breach_or_fallback(ev, stage)

                if self.health_check is not None:
                    try:
                        if self.health_check(equity_usdt):
                            self.add_block_reason("health_red_latched")
                    except (OSError, sqlite3.Error):
                        self.latch_persist_failed = True
                        self.add_block_reason("health_check_persist_failed")

        # Re-read actual Kill-Switch state after any hard-breach engage attempt.
        ks_after = _check_kill_switch(self.kill_switch_path)
        self.kill_switch_engaged = ks_now or ks_after

        reasons: list[str] = []
        if self.kill_switch_engaged:
            reasons.append("kill_switch_engaged")
        if self.hard_latched:
            reasons.append("hard_daily_loss_latched")
        if self.soft_latched:
            reasons.append("soft_daily_loss_latched")
        if self.latch_persist_failed:
            reasons.append("latch_persist_failed")
        if self.equity_unknown:
            reasons.append("equity_unknown")
        if self.config.pause_new_entries:
            reasons.append("pause_new_entries")
        for r in self._extra_reasons:
            if r not in reasons:
                reasons.append(r)

        must_flatten = self.kill_switch_engaged or self.hard_latched
        allow_increase = (
            not must_flatten
            and not self.soft_latched
            and not self.latch_persist_failed
            and not self.equity_unknown
            and not self.config.pause_new_entries
            and not self._extra_reasons
        )
        return EntryGateDecision(
            allow_increase=allow_increase,
            must_flatten=must_flatten,
            kill_switch_engaged=self.kill_switch_engaged,
            soft_latched=self.soft_latched,
            hard_latched=self.hard_latched,
            latch_persist_failed=self.latch_persist_failed,
            equity_unknown=self.equity_unknown,
            reasons=tuple(reasons),
            taipei_day=self.taipei_day,
            day_baseline_equity=self.day_baseline_equity,
            snapshot_equity_usdt=self.last_equity_usdt,
            dd_pct=self.last_dd_pct,
            daily_loss_soft_triggered=self.daily_loss_soft_triggered,
            daily_loss_hard_triggered=self.daily_loss_hard_triggered,
            ks_engage_note=self.ks_engage_note,
        )

    def check_live(self, broker: BrokerAdapter, *, stage: str) -> tuple[AccountSnapshot, EntryGateDecision]:
        """Fetch a live snapshot (retrying once on missing equity) and evaluate through the gate."""
        snap = broker.get_snapshot()
        known = bool(getattr(snap, "equity_known", True))
        if not known:
            snap = broker.get_snapshot()
            known = bool(getattr(snap, "equity_known", True))
        decision = self.check(snap.equity_usdt if known else None, equity_known=known, stage=stage)
        return snap, decision


@dataclass(frozen=True)
class PaperGateDecision:
    allow_increase: bool
    block_increase: bool
    disaster_latched: bool
    killed: bool
    external_kill_switch: bool
    taipei_day: str
    day_baseline_equity: Decimal
    dd_pct: Decimal
    reasons: tuple[str, ...]


def evaluate_paper_entry_gate(
    conn: sqlite3.Connection,
    *,
    cfg: LitePortfolioConfig,
    equity_usdt: Decimal,
    external_kill_switch_path: Path | None,
    today_tp: str,
    as_of_utc: str,
    kv_get: Callable[[sqlite3.Connection, str, Any], Any],
    kv_set: Callable[[sqlite3.Connection, str, Any], None],
    log_event: Callable[[sqlite3.Connection, str, str, str, dict[str, Any]], None],
) -> PaperGateDecision:
    """Shared Paper-mode entry risk gate (used by both step_rebalance and exit_single_strategy).

    Kai-approved Paper policy: soft line pauses new exposure only (no hard auto-flatten);
    Taipei-day rollover refreshes baseline with exact Decimal precision without clearing soft latch.
    """
    with localcontext(ACCOUNTING_CTX):
        killed = bool(kv_get(conn, "killed", False))
        ext_ks = _check_kill_switch(external_kill_switch_path)
        saved_day = kv_get(conn, "taipei_day", today_tp)
        baseline_raw = kv_get(conn, "day_baseline_equity", None)
        disaster_latched = bool(kv_get(conn, "disaster_latched", False))

        if saved_day != today_tp or baseline_raw is None:
            baseline = max(equity_usdt, ZERO)
            if baseline > ZERO:
                kv_set(conn, "taipei_day", today_tp)
                kv_set(conn, "day_baseline_equity", _fmt_dec(baseline))
        else:
            baseline = parse_optional_decimal(baseline_raw) or ZERO

        ev = evaluate_daily_loss_snapshot(
            equity_usdt,
            equity_known=True,
            baseline_equity=baseline,
            soft_limit_pct=cfg.disaster_daily_loss_pct,
            hard_limit_pct=None,
        )
        dd_pct = ev.dd_pct if ev.dd_pct is not None else ZERO
        if ev.soft_triggered and not disaster_latched:
            disaster_latched = True
            kv_set(conn, "disaster_latched", True)
            log_event(
                conn,
                "error",
                "risk",
                f"觸發極端日損防線（-{round(dd_pct, 2)}% >= -{cfg.disaster_daily_loss_pct}%），已暫停新增部位並發出告警（不盲目低點市價割肉）",
                {"as_of": as_of_utc},
            )

        reasons: list[str] = []
        if baseline <= ZERO:
            reasons.append("baseline_unavailable")
        if killed:
            reasons.append("killed")
        if ext_ks:
            reasons.append("external_kill_switch_engaged")
        if disaster_latched:
            reasons.append("disaster_latched")
        if cfg.pause_new_entries:
            reasons.append("pause_new_entries")
        block = bool(reasons)
        return PaperGateDecision(
            allow_increase=not block,
            block_increase=block,
            disaster_latched=disaster_latched,
            killed=killed,
            external_kill_switch=ext_ks,
            taipei_day=today_tp,
            day_baseline_equity=baseline,
            dd_pct=dd_pct,
            reasons=tuple(reasons),
        )


FLATTEN_SEEN_KV = "flatten_seen_v1"
FLATTEN_NEEDS_RECONCILE_KV = "flatten_needs_reconcile_v1"
FLATTEN_RECONCILE_RETRY_LIMIT = 3
_NO_POS_REDUCE_CODES = ("51169", "51170")


def is_no_position_reduce_reject(orders: list[Any]) -> bool:
    """True when the exchange explicitly rejected a reduce-only SWAP order because no position exists."""
    if not orders:
        return False
    if any((getattr(o, "filled_qty", ZERO) or ZERO) > ZERO for o in orders):
        return False
    for o in orders:
        if str(getattr(o, "state", "") or "").upper() != "REJECTED":
            continue
        reason = str(getattr(o, "reason", "") or "")
        low = reason.lower()
        if any(code in reason for code in _NO_POS_REDUCE_CODES) or "no position" in low or "any positions" in low:
            return True
    return False


def query_spot_available_qty(broker: Any, inst_id: str) -> Decimal:
    """Query live available spot balance for ``inst_id`` (never exceeds actual balance; 0 if unavailable)."""
    getter = getattr(broker, "get_balance_summary", None)
    if not callable(getter) or inst_id.endswith("-SWAP") or "-" not in inst_id:
        return ZERO
    coin = inst_id.split("-", 1)[0]
    try:
        bal = getter()
    except Exception:
        return ZERO
    det = (bal.get("details") or {}).get(coin) if isinstance(bal, dict) else None
    if not isinstance(det, dict):
        return ZERO
    avail = parse_optional_decimal(det.get("avail_bal")) or ZERO
    cash = parse_optional_decimal(det.get("cash_bal")) or ZERO
    if avail > ZERO and cash > ZERO:
        return min(avail, cash)
    return max(avail, cash, ZERO)


def _extract_positions_map(source: Any) -> dict[str, Decimal]:
    if source is None:
        return {}
    if isinstance(source, dict):
        return {str(k): v if isinstance(v, Decimal) else (parse_optional_decimal(v) or ZERO) for k, v in source.items()}
    pos = getattr(source, "positions_qty", None)
    return dict(pos) if isinstance(pos, dict) else {}


def record_seen_positions(
    max_seen: dict[str, Decimal],
    *,
    owned: dict[str, Decimal],
    positions: Any,
    confirmed_delta: dict[str, Decimal] | None = None,
    foreign: dict[str, Decimal] | None = None,
) -> set[str]:
    """Update per-instrument max pre-delta equivalent qty seen across every snapshot; returns seen symbols."""
    pos_map = _extract_positions_map(positions)
    if not pos_map:
        return set()
    delta = confirmed_delta or {}
    seen_now: set[str] = set()
    with localcontext(ACCOUNTING_CTX):
        for iid, own0 in owned.items():
            if own0 == ZERO:
                continue
            act = pos_map.get(iid, ZERO)
            if act == ZERO:
                continue
            own_cur = own0 + delta.get(iid, ZERO)
            if own_cur == ZERO or (own_cur > ZERO) != (own0 > ZERO):
                continue
            f_q = (foreign or {}).get(iid, ZERO)
            vis_cur = (act - f_q) if (foreign is not None and f_q != ZERO) else act
            if vis_cur == ZERO or (vis_cur > ZERO) != (own0 > ZERO):
                continue
            seen_now.add(iid)
            equiv0 = min(vis_cur, own_cur, key=abs) - delta.get(iid, ZERO)
            if (equiv0 > ZERO) == (own0 > ZERO) and abs(equiv0) > abs(max_seen.get(iid, ZERO)):
                max_seen[iid] = min(equiv0, own0, key=abs)
    return seen_now


def advance_reconcile_seen(
    run_seen: dict[str, Decimal],
    *,
    owned_before: dict[str, Decimal],
    observed_snapshots: list[tuple[AccountSnapshot, dict[str, Decimal]]],
    executed_orders: list[Any],
    owned_after: dict[str, Decimal],
) -> dict[str, Decimal]:
    """Fold mid-reconcile snapshots and deduplicated confirmed fills into post-reconcile seen positions."""
    merged = dict(run_seen)
    for snap_obs, snap_delta in observed_snapshots:
        record_seen_positions(merged, owned=owned_before, positions=snap_obs, confirmed_delta=snap_delta)
    by_cl: dict[str, tuple[str, str, Decimal]] = {}
    with localcontext(ACCOUNTING_CTX):
        for o in executed_orders:
            cid = str(getattr(o, "cl_ord_id", "") or "")
            iid = str(getattr(o, "inst_id", "") or "")
            side = str(getattr(o, "side", "") or "").lower()
            filled = getattr(o, "filled_qty", ZERO)
            if not cid or not iid or filled <= ZERO:
                continue
            prev = by_cl.get(cid)
            if prev is None or filled > prev[2]:
                by_cl[cid] = (iid, side, filled)
        fill_delta: dict[str, Decimal] = {}
        for iid, side, filled in by_cl.values():
            fill_delta[iid] = fill_delta.get(iid, ZERO) + (filled if side == "buy" else -filled)
        out: dict[str, Decimal] = {}
        for iid in set(merged) | set(fill_delta):
            own_q = owned_after.get(iid, ZERO)
            if own_q == ZERO:
                continue
            val = merged.get(iid, ZERO) + fill_delta.get(iid, ZERO)
            if val != ZERO and (val > ZERO) == (own_q > ZERO):
                out[iid] = min(val, own_q, key=abs)
    return out


def load_persisted_flatten_seen(store: Any, owned: dict[str, Decimal]) -> dict[str, tuple[Decimal, int]]:
    """Load persisted cross-round seen positions, automatically clamped to current ledger ownership (post-ADL)."""
    try:
        raw = store.kv_get(FLATTEN_SEEN_KV)
    except (OSError, sqlite3.Error, ValueError, AttributeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    out: dict[str, tuple[Decimal, int]] = {}
    with localcontext(ACCOUNTING_CTX):
        for iid, entry in raw.items():
            own_q = owned.get(str(iid), ZERO)
            if own_q == ZERO or not isinstance(entry, dict):
                continue
            qty = parse_optional_decimal(entry.get("qty"))
            if qty is None or qty == ZERO or (qty > ZERO) != (own_q > ZERO):
                continue
            no_prog = max(0, int(entry.get("no_progress_rounds", entry.get("empty_rounds", 0)) or 0))
            out[str(iid)] = (min(qty, own_q, key=abs), no_prog)
    return out


def merge_account_view_seen(store: Any, view: dict[str, Any], owned: dict[str, Decimal]) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Compute updated ``FLATTEN_SEEN_KV`` (and optional cleared ``FLATTEN_NEEDS_RECONCILE_KV``) from monitor view."""
    persisted = load_persisted_flatten_seen(store, owned)
    pos_map: dict[str, Decimal] = {}
    for row in view.get("positions") or ():
        iid = str(row.get("inst_id") or "")
        q = parse_optional_decimal(row.get("qty"))
        if iid and q is not None and q != ZERO:
            pos_map[iid] = q
    for row in view.get("spot") or ():
        ccy = str(row.get("ccy") or "")
        q = parse_optional_decimal(row.get("qty"))
        if ccy and ccy != "USDT" and q is not None and q > ZERO:
            pos_map[f"{ccy}-USDT"] = q
    seen_map: dict[str, Decimal] = {k: v[0] for k, v in persisted.items()}
    seen_now = record_seen_positions(seen_map, owned=owned, positions=pos_map)
    out: dict[str, Any] = {}
    for iid, own_q in sorted(owned.items()):
        if own_q == ZERO:
            continue
        if iid in seen_now:
            out[iid] = {"qty": _fmt_dec(seen_map[iid]), "no_progress_rounds": 0}
        elif iid in persisted:
            out[iid] = {"qty": _fmt_dec(persisted[iid][0]), "no_progress_rounds": persisted[iid][1]}
    next_nr: dict[str, Any] | None = None
    try:
        cur_nr = store.kv_get(FLATTEN_NEEDS_RECONCILE_KV)
    except (OSError, sqlite3.Error, ValueError, AttributeError):
        cur_nr = None
    if isinstance(cur_nr, dict) and cur_nr.get("active"):
        if seen_now or not out:
            # Monitor saw live positions again (or ledger ownership is now empty): resume flattening / clear hold.
            next_nr = {}
    return out, next_nr


def clear_reconciled_flatten_state(store: Any, *, snap: AccountSnapshot, actor: str = "reconcile") -> bool:
    """Clear ``FLATTEN_SEEN_KV`` / ``FLATTEN_NEEDS_RECONCILE_KV`` entries confirmed flat on a valid snapshot."""
    if not getattr(snap, "equity_known", True):
        return False
    try:
        raw_seen = store.kv_get(FLATTEN_SEEN_KV)
        raw_nr = store.kv_get(FLATTEN_NEEDS_RECONCILE_KV)
    except (OSError, sqlite3.Error, ValueError, AttributeError):
        return False
    seen_dict = dict(raw_seen) if isinstance(raw_seen, dict) else {}
    nr_active = isinstance(raw_nr, dict) and bool(raw_nr.get("active"))
    if not seen_dict and not nr_active:
        return False
    kept: dict[str, Any] = {}
    cleared: list[str] = []
    for iid, entry in seen_dict.items():
        if snap.positions_qty.get(str(iid), ZERO) != ZERO:
            kept[str(iid)] = entry
        else:
            cleared.append(str(iid))
    next_nr: dict[str, Any] = {} if not kept else (dict(raw_nr) if isinstance(raw_nr, dict) else {})
    if next_nr.get("active"):
        next_nr["remaining_positions"] = {k: str(v.get("qty", "0")) for k, v in kept.items() if isinstance(v, dict)}
    try:
        store.kv_set_many({FLATTEN_SEEN_KV: kept, FLATTEN_NEEDS_RECONCILE_KV: next_nr})
        if cleared or (nr_active and not next_nr):
            store.log_event(
                "info",
                f"已核對並解除全平待核對殘留紀錄（{actor}：{', '.join(cleared) or 'all'}）",
                {"kind": "flatten_reconcile_cleared", "actor": actor, "cleared": cleared, "kept": sorted(kept)},
            )
    except (OSError, sqlite3.Error, ValueError, AttributeError):
        return False
    return not next_nr


def _save_flatten_seen_best_effort(store: Any, payload: dict[str, Any], needs_reconcile: dict[str, Any] | None = None) -> None:
    try:
        updates: dict[str, Any] = {}
        if store.kv_get(FLATTEN_SEEN_KV) != payload:
            updates[FLATTEN_SEEN_KV] = payload
        if needs_reconcile is not None and store.kv_get(FLATTEN_NEEDS_RECONCILE_KV) != needs_reconcile:
            updates[FLATTEN_NEEDS_RECONCILE_KV] = needs_reconcile
        if updates:
            store.kv_set_many(updates)
    except (OSError, sqlite3.Error, ValueError, AttributeError):
        pass


def reconcile_flatten_remaining(
    *,
    owned_before: dict[str, Decimal],
    owned_after: dict[str, Decimal],
    visible_before: dict[str, Decimal],
    foreign: dict[str, Decimal],
    confirmed_delta: dict[str, Decimal],
    snap_after: AccountSnapshot,
    pre_equity_known: bool = True,
    hedge_spot_held: dict[str, str] | None = None,
    unresolved: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, str], list[str], str | None]:
    """Single source of truth for post-flatten remaining owned positions and halt status."""
    rem_owned: dict[str, str] = {}
    with localcontext(ACCOUNTING_CTX):
        for iid in sorted(set(owned_before) | set(owned_after)):
            act_after = snap_after.positions_qty.get(iid, ZERO)
            own_after = owned_after.get(iid, ZERO)
            f_q = foreign.get(iid, ZERO)
            actual_rem = (act_after - f_q) if act_after != ZERO else ZERO
            if actual_rem == ZERO and act_after != ZERO and own_after != ZERO and (act_after > ZERO) == (own_after > ZERO):
                actual_rem = min(act_after, own_after, key=abs)
            vis_rem = visible_before.get(iid, ZERO) + confirmed_delta.get(iid, ZERO)
            if actual_rem != ZERO and vis_rem != ZERO and (actual_rem > ZERO) == (vis_rem > ZERO):
                rem_owned[iid] = _fmt_dec(max(actual_rem, vis_rem, key=abs))
            elif actual_rem != ZERO:
                rem_owned[iid] = _fmt_dec(actual_rem)
            elif vis_rem != ZERO:
                rem_owned[iid] = _fmt_dec(vis_rem)
        for sp_sym in hedge_spot_held or ():
            sw_sym = f"{sp_sym}-SWAP"
            if sw_sym not in rem_owned and owned_after.get(sw_sym, ZERO) < ZERO:
                rem_owned[sw_sym] = _fmt_dec(owned_after[sw_sym])
    extra_stuck = set()
    if not pre_equity_known or not getattr(snap_after, "equity_known", True):
        extra_stuck.add("snapshot_incomplete")
    stuck = sorted(set(rem_owned) | {u["inst_id"] for u in (unresolved or ())} | extra_stuck)
    halt_reason = "flatten_incomplete:" + ",".join(stuck) if stuck else None
    return rem_owned, stuck, halt_reason


def finalize_flatten_remaining(
    broker: Any,
    store: Any,
    *,
    owned_before: dict[str, Decimal],
    visible_before: dict[str, Decimal],
    seen_this_run: set[str],
    persisted_prev: dict[str, tuple[Decimal, int]],
    foreign: dict[str, Decimal],
    confirmed_delta: dict[str, Decimal],
    snap_after: AccountSnapshot,
    pre_equity_known: bool,
    hedge_spot_held: dict[str, str],
    unresolved_before: list[dict[str, Any]],
    no_position_proven: set[str] | None = None,
    empty_confirm_reads: int = 2,
) -> tuple[AccountSnapshot, dict[str, str], list[str], str | None, bool]:
    """Evidence-driven remaining position verdict: empty snapshots never erase prior sightings.

    Only confirmed fills, reconciled ADL bills, or an explicit exchange reduce-only no-position reject
    can reduce/clear a seen position. Reaching ``FLATTEN_RECONCILE_RETRY_LIMIT`` without proof enters
    ``needs_reconcile`` (still ``ok=False``, locked, stops blind retries, monitor keeps running).
    """
    proven_flat = set(no_position_proven or ())
    owned_after = store.get_owned_positions_qty()
    for iid in proven_flat:
        visible_before.pop(iid, None)
    cur_snap = snap_after
    for attempt in range(empty_confirm_reads + 1):
        if attempt > 0:
            cur_snap = broker.get_snapshot()
        seen_this_run.update(
            record_seen_positions(
                visible_before, owned=owned_before, positions=cur_snap, confirmed_delta=confirmed_delta, foreign=foreign,
            )
        )
        for iid in proven_flat:
            if cur_snap.positions_qty.get(iid, ZERO) == ZERO:
                visible_before.pop(iid, None)
        rem_owned, stuck, halt_reason = reconcile_flatten_remaining(
            owned_before=owned_before, owned_after=owned_after, visible_before=visible_before, foreign=foreign,
            confirmed_delta=confirmed_delta, snap_after=cur_snap, pre_equity_known=pre_equity_known,
            hedge_spot_held=hedge_spot_held, unresolved=unresolved_before + store.get_unresolved_orders(),
        )
        if stuck or not owned_after:
            break

    next_persisted: dict[str, Any] = {}
    all_stalled_unproven = True
    has_unproven_rem = False
    with localcontext(ACCOUNTING_CTX):
        for iid in sorted(set(owned_before) | set(owned_after)):
            if iid in proven_flat and cur_snap.positions_qty.get(iid, ZERO) == ZERO:
                rem_owned.pop(iid, None)
                continue
            own_after = owned_after.get(iid, ZERO)
            if own_after == ZERO:
                continue
            made_fill = confirmed_delta.get(iid, ZERO) != ZERO
            seen_live_now = iid in seen_this_run
            vis_rem = visible_before.get(iid, ZERO) + confirmed_delta.get(iid, ZERO)
            rem_cand = min(vis_rem, own_after, key=abs) if (vis_rem != ZERO and (vis_rem > ZERO) == (own_after > ZERO)) else ZERO
            if rem_cand != ZERO:
                rem_owned.setdefault(iid, _fmt_dec(rem_cand))
                prev_np = persisted_prev[iid][1] if iid in persisted_prev else 0
                if made_fill or seen_live_now:
                    new_np = 0
                else:
                    new_np = prev_np + 1
                next_persisted[iid] = {"qty": _fmt_dec(rem_cand), "no_progress_rounds": new_np}
                has_unproven_rem = True
                if new_np < FLATTEN_RECONCILE_RETRY_LIMIT:
                    all_stalled_unproven = False
            elif iid in rem_owned:
                rem_d = parse_optional_decimal(rem_owned[iid]) or ZERO
                if rem_d != ZERO and (rem_d > ZERO) == (own_after > ZERO):
                    next_persisted[iid] = {"qty": _fmt_dec(min(rem_d, own_after, key=abs)), "no_progress_rounds": 0}
                    all_stalled_unproven = False

    unresolved_all = unresolved_before + store.get_unresolved_orders()
    extra_stuck = set()
    if not pre_equity_known or not getattr(cur_snap, "equity_known", True):
        extra_stuck.add("snapshot_incomplete")
    stuck = sorted(set(rem_owned) | {u["inst_id"] for u in unresolved_all} | extra_stuck)
    needs_reconcile = bool(stuck and has_unproven_rem and all_stalled_unproven and not unresolved_all and not extra_stuck)
    if needs_reconcile:
        halt_reason = "flatten_needs_reconcile:" + ",".join(stuck)
        nr_payload: dict[str, Any] = {
            "active": True,
            "halt_reason": halt_reason,
            "remaining_positions": dict(rem_owned),
            "message": (
                f"緊急全平連續重試 {FLATTEN_RECONCILE_RETRY_LIMIT} 次仍無法取得剩餘部位（"
                f"{', '.join(f'{k} {v}' for k, v in sorted(rem_owned.items()))}）清空證據，"
                "已轉為待核對並停止反覆下單（維持鎖定、監控照常）；請至 OKX 核對後手動全平或解除鎖定。"
            ),
        }
    else:
        halt_reason = "flatten_incomplete:" + ",".join(stuck) if stuck else None
        nr_payload = {}
    _save_flatten_seen_best_effort(store, next_persisted, nr_payload)
    return cur_snap, rem_owned, stuck, halt_reason, needs_reconcile


def reverify_flatten_with_snapshot(
    fl: dict[str, Any],
    *,
    snap_after: AccountSnapshot,
    store: Any,
    audit: dict[str, Any],
) -> None:
    """Monotonically re-verify a flatten result against a newer snapshot using the shared remaining check."""
    if not audit:
        return
    owned_after = store.get_owned_positions_qty()
    vis_copy = dict(audit["visible_before"])
    seen_now = record_seen_positions(
        vis_copy, owned=audit["owned_before"], positions=snap_after,
        confirmed_delta=audit["confirmed_delta"], foreign=audit["foreign"],
    )
    rem_final, stuck_final, _ = reconcile_flatten_remaining(
        owned_before=audit["owned_before"],
        owned_after=owned_after,
        visible_before=vis_copy,
        foreign=audit["foreign"],
        confirmed_delta=audit["confirmed_delta"],
        snap_after=snap_after,
        pre_equity_known=bool(audit.get("pre_equity_known", True)),
        hedge_spot_held=fl.get("hedge_spot_held"),
        unresolved=list(audit.get("unresolved_before") or ()) + store.get_unresolved_orders(),
    )
    prev_rem = dict(fl.get("remaining_positions") or {})
    merged_rem = {**prev_rem, **rem_final}
    fl["remaining_positions"] = merged_rem
    fl["equity_after_usdt"] = str(round(snap_after.equity_usdt, 2))
    if seen_now or rem_final:
        persisted = load_persisted_flatten_seen(store, owned_after)
        upd: dict[str, Any] = {k: {"qty": _fmt_dec(v[0]), "no_progress_rounds": v[1]} for k, v in persisted.items()}
        for iid in sorted(seen_now | set(rem_final)):
            own_q = owned_after.get(iid, ZERO)
            if own_q == ZERO:
                continue
            rem_d = parse_optional_decimal(rem_final.get(iid)) or ZERO
            q = min(rem_d, own_q, key=abs) if (rem_d != ZERO and (rem_d > ZERO) == (own_q > ZERO)) else own_q
            prev_q = persisted[iid][0] if iid in persisted else ZERO
            if prev_q != ZERO and (prev_q > ZERO) == (own_q > ZERO):
                q = max(q, min(prev_q, own_q, key=abs), key=abs)
            upd[iid] = {"qty": _fmt_dec(q), "no_progress_rounds": 0}
        _save_flatten_seen_best_effort(store, upd, {})
    if not stuck_final:
        return
    was_ok = bool(fl.get("ok"))
    fl["ok"] = False
    prev_hr = str(fl.get("halt_reason") or "")
    if not prev_hr or prev_hr.startswith("flatten_incomplete:"):
        prev_stuck = prev_hr.removeprefix("flatten_incomplete:").split(",") if prev_hr else []
        all_stuck = sorted({s for s in prev_stuck if s} | set(stuck_final))
        fl["halt_reason"] = "flatten_incomplete:" + ",".join(all_stuck)
    if was_ok:
        store.log_event(
            "error",
            f"OKX Demo 平倉複核發現剩餘部位（{', '.join(stuck_final)}）",
            {"kind": "flatten_incomplete", "reason": fl.get("reason"), "remaining_owned": merged_rem},
        )
