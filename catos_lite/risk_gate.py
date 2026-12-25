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


def _engage_shared_ks(kill_switch_path: Path | None, reason: str) -> tuple[str, str | None]:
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
        health_check: Callable[[Decimal], bool] | None = None,
        ks_engager: Callable[[Path | None, str], tuple[str, str | None]] | None = None,
    ) -> None:
        self.store = store
        self.config = config
        self.kill_switch_path = kill_switch_path
        self.dry_run = dry_run
        self.now_utc = now_utc
        self.run_key = run_key
        self._extra_reasons: list[str] = [r for r in extra_block_reasons if r]
        self.health_check = health_check
        self._ks_engager = ks_engager or _engage_shared_ks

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
            if saved_day == self.taipei_day and raw_base is not None:
                parsed = parse_optional_decimal(raw_base)
                if parsed is not None:
                    baseline = parsed
                    baseline_known = True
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

    def _persist_breach_or_fallback(
        self,
        *,
        hard_hit: bool,
        soft_hit: bool,
        already_hard: bool,
        already_soft: bool,
        equity_usdt: Decimal,
        dd_pct: Decimal,
        stage: str,
    ) -> None:
        if self.dry_run:
            return
        # 1. Hard breach engages shared Kill-Switch independently BEFORE or regardless of SQLite failure.
        if hard_hit and not self._ks_attempted_for_hard:
            self._ks_attempted_for_hard = True
            note, rid = self._ks_engager(self.kill_switch_path, f"hard_daily_loss:{stage}")
            self.ks_engage_note = note
            self._note_hard_ks_best_effort(note, rid)
        # 2. Persist soft/hard latch into SQLite; on ANY write error, write atomic fallback sidecar.
        try:
            newly = self.store.persist_reconcile_daily_loss(
                hard_triggered=hard_hit,
                soft_triggered=soft_hit,
                already_hard=already_hard,
                already_soft=already_soft,
                taipei_day=self.taipei_day,
                baseline_equity=self.day_baseline_equity,
                snapshot_equity=equity_usdt,
                dd_pct=dd_pct,
                soft_limit_pct=self.config.disaster_daily_loss_pct,
                run_key=self.run_key or stage,
            )
            if newly == "hard":
                self.newly_hard_latched = True
                self.newly_soft_latched = True
            elif newly == "soft":
                self.newly_soft_latched = True
        except (OSError, sqlite3.Error) as exc:
            self.latch_persist_failed = True
            self.store.write_fallback_latch(
                soft_latched=True,
                hard_latched=hard_hit or self.hard_latched,
                persist_failed=True,
                taipei_day=self.taipei_day,
                baseline_equity=self.day_baseline_equity,
                snapshot_equity=equity_usdt,
                dd_pct=dd_pct,
                reason=f"{stage}:{type(exc).__name__}:{exc}",
            )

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
                    self.day_baseline_equity = equity_usdt
                    if not self.dry_run:
                        try:
                            self.store.ensure_day_baseline(
                                equity_usdt,
                                taipei_day=self.taipei_day,
                            )
                        except (OSError, sqlite3.Error) as exc:
                            self.latch_persist_failed = True
                            self.soft_latched = True
                            self.store.write_fallback_latch(
                                soft_latched=True,
                                hard_latched=self.hard_latched,
                                persist_failed=True,
                                taipei_day=self.taipei_day,
                                baseline_equity=equity_usdt,
                                snapshot_equity=equity_usdt,
                                dd_pct=ZERO,
                                reason=f"baseline_{stage}:{type(exc).__name__}:{exc}",
                            )
                # Heal any fallback latch back into SQLite if DB recovered.
                if not self.dry_run and (db_soft or db_hard):
                    self.store.heal_fallback_latch_to_db()

                ev = evaluate_daily_loss_snapshot(
                    equity_usdt,
                    equity_known=True,
                    baseline_equity=self.day_baseline_equity,
                    soft_limit_pct=self.config.disaster_daily_loss_pct,
                    hard_limit_pct=self.config.hard_daily_loss_pct,
                )
                self.last_dd_pct = ev.dd_pct
                if ev.hard_triggered:
                    already_hard = self.hard_latched and db_hard
                    already_soft = self.soft_latched and db_soft
                    self.hard_latched = True
                    self.soft_latched = True
                    self.daily_loss_hard_triggered = True
                    self.daily_loss_soft_triggered = True
                    if self.dry_run and not already_hard:
                        self.newly_hard_latched = True
                        self.newly_soft_latched = True
                    self._persist_breach_or_fallback(
                        hard_hit=True,
                        soft_hit=True,
                        already_hard=already_hard,
                        already_soft=already_soft,
                        equity_usdt=equity_usdt,
                        dd_pct=ev.dd_pct if ev.dd_pct is not None else ZERO,
                        stage=stage,
                    )
                elif ev.soft_triggered:
                    already_soft = self.soft_latched and db_soft
                    self.soft_latched = True
                    self.daily_loss_soft_triggered = True
                    if self.dry_run and not already_soft:
                        self.newly_soft_latched = True
                    self._persist_breach_or_fallback(
                        hard_hit=False,
                        soft_hit=True,
                        already_hard=db_hard,
                        already_soft=already_soft,
                        equity_usdt=equity_usdt,
                        dd_pct=ev.dd_pct if ev.dd_pct is not None else ZERO,
                        stage=stage,
                    )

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
            kv_set(conn, "taipei_day", today_tp)
            baseline = equity_usdt
            kv_set(conn, "day_baseline_equity", _fmt_dec(baseline))
        else:
            baseline = D(str(baseline_raw))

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
