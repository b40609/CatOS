"""Stateless target-position reconciler with Maker-Chase, risk latches, Kill-Switch & legging rollback."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Context, Decimal, FloatOperation, ROUND_HALF_EVEN, localcontext
import logging
from pathlib import Path

from typing import Any

from .broker import AccountSnapshot, BrokerAdapter, OrderResult, assert_mode_authorized, make_cl_ord_id
from .risk_gate import evaluate_daily_loss_snapshot
from .strategies import TargetAllocation

LOG = logging.getLogger(__name__)

D = Decimal
ZERO = D("0")
ONE = D("1")
HUNDRED = D("100")

ACCOUNTING_CTX = Context(prec=50, rounding=ROUND_HALF_EVEN, Emin=-99, Emax=99)
ACCOUNTING_CTX.traps[FloatOperation] = True


@dataclass(frozen=True)
class ReconcileConfig:
    run_key: str
    buffer_pct: Decimal = D("0.15")  # Skip delta < 15% of current notional (RobotWealth / Carver buffer)
    carry_buffer_pct: Decimal = D("0.05")
    min_trade_usdt: Decimal = D("10")
    soft_daily_loss_pct: Decimal = D("5.0")
    hard_daily_loss_pct: Decimal = D("10.0")
    kill_switch_path: Path | None = None
    dry_run: bool = False
    no_buffer_insts: frozenset[str] = frozenset()
    # 2026-12-07 Phase A: when given, an emergency flatten only closes what this engine owns
    # (same sign, at most the owned size) and never touches foreign or excluded instruments.
    owned_qty: dict[str, Decimal] | None = None
    # Instruments isolated for an unexplained position gap: no order of any kind is sent for them.
    excluded_insts: frozenset[str] = frozenset()
    # 2026-12-08 R1 B8: the merged directional short book cannot be brought back under its hard cap (frozen
    # legs, min trade): reductions still run, but no directional order may add short exposure.
    block_short_increase: bool = False
    # 2026-12-19 B1 (spec 2.2): per-instrument directional short block (altcoin short cap / TAIL_RESTRICTED).
    blocked_short_insts: frozenset[str] = frozenset()


@dataclass
class RiskState:
    taipei_day: str
    day_baseline_equity: Decimal
    soft_latched: bool = False
    hard_latched: bool = False


@dataclass(frozen=True)
class PlannedOrder:
    inst_id: str
    side: str
    qty: Decimal
    delta_usdt: Decimal
    exec_mode: str
    is_reduce: bool
    strategy_id: str
    note: str = ""


@dataclass
class ReconcileOutcome:
    halted: bool = False
    halt_reason: str = ""
    kill_switch_active: bool = False
    soft_latched: bool = False
    hard_latched: bool = False
    daily_loss_soft_triggered: bool = False
    daily_loss_hard_triggered: bool = False
    latch_persist_failed: bool = False
    equity_unknown: bool = False
    snapshot_equity_usdt: Decimal | None = None
    snapshot_dd_pct: Decimal | None = None
    planned_orders: list[PlannedOrder] = field(default_factory=list)
    executed_orders: list[OrderResult] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    alerts: list[str] = field(default_factory=list)


def is_kill_switch_engaged(path: Path | None) -> bool:
    """Read CatOS shared append-only kill-switch log (strictly fail-closed via catos.kill_switch)."""
    if path is None:
        return False
    from catos.kill_switch import status as kill_switch_status

    return bool(kill_switch_status(path)["engaged"])


def _ref_kwargs(broker: BrokerAdapter, ref_px: Decimal | None) -> dict[str, Decimal]:
    """Pass the decision-time reference price only to brokers that record it (OkxDemoBroker)."""
    if ref_px is not None and ref_px > ZERO and getattr(broker, "accepts_ref_px", False):
        return {"ref_px": ref_px}
    return {}


def _maker_round_cl(inst_id: str, run_key: str, leg_tag: str, rnd: int) -> str:
    # Round 0 keeps the historic id; later rounds use prefix "mkrr<n>" ('r' is never a hex digit, so a
    # reader can tell a first maker attempt "mkr<hex>" from a re-quote "mkrr<n><hex>").
    if rnd == 0:
        return make_cl_ord_id("mkr", inst_id, run_key, leg_tag)
    return make_cl_ord_id(f"mkrr{rnd}", inst_id, run_key, leg_tag)


def _execute_maker_chase(
    broker: BrokerAdapter,
    *,
    inst_id: str,
    side: str,
    qty: Decimal,
    exec_mode: str,
    reduce_only: bool,
    run_key: str,
    leg_tag: str,
    fallback_ref_px: Decimal | None = None,
    pre_submit_gate: Callable[[str], bool] | None = None,
) -> tuple[list[OrderResult], bool, str]:
    """Execute a single leg as TAKER or MAKER_CHASE; halts immediately on UNKNOWN.

    MAKER_CHASE (2026-12-07 Phase A, P1-1): up to ``broker.post_only_rounds`` rounds. Each round posts a
    post-only at the best quote for the remaining size, waits ``post_only_wait_s`` (inside the broker) and
    reads the order. If it is not done and the best quote has moved away, the order is cancelled and its
    terminal state confirmed (filled size accumulated) before re-posting only the remainder at the new
    quote; if the quote has not moved the same order keeps resting for the next round. Only after the last
    round does the remainder go to a market chase. Any UNKNOWN or unconfirmed cancel halts at once, so the
    same size is never live twice. Brokers without ``post_only_rounds`` keep the historic single round.
    """
    with localcontext(ACCOUNTING_CTX):
        if exec_mode == "TAKER":
            cl = make_cl_ord_id("mkt", inst_id, run_key, leg_tag)
            # TAKER: the broker reads the BBO right before submitting and records its mid as ref_px.
            res = broker.place_market(inst_id=inst_id, side=side, qty=qty, cl_ord_id=cl, reduce_only=reduce_only)
            if res.state == "UNKNOWN":
                return [res], True, f"unknown_market_order:{inst_id}:{cl}"
            return [res], False, ""

        rounds = max(1, int(getattr(broker, "post_only_rounds", 1) or 1))
        bbo = broker.get_bbo(inst_id)
        ref_px = bbo.mid if bbo.mid > ZERO else fallback_ref_px
        orders: list[OrderResult] = []
        filled_done = ZERO  # filled size of maker orders already in a terminal state
        live_cl: str | None = None
        live_px: Decimal | None = None
        live_filled = ZERO
        try:
            for rnd in range(rounds):
                rem = qty - filled_done
                if rem <= ZERO:
                    return orders, False, ""
                if live_cl is None:
                    if rnd > 0 and pre_submit_gate is not None and not pre_submit_gate(f"maker_requote:{inst_id}:{rnd}"):
                        return orders, False, "entry_gate_blocked_requote"
                    limit_px = bbo.bid if side == "buy" else bbo.ask
                    cl_m = _maker_round_cl(inst_id, run_key, leg_tag, rnd)
                    m_res = broker.place_post_only(
                        inst_id=inst_id, side=side, qty=rem, price=limit_px, cl_ord_id=cl_m, reduce_only=reduce_only,
                        **_ref_kwargs(broker, ref_px),
                    )
                    orders.append(m_res)
                    if m_res.state == "UNKNOWN":
                        return orders, True, f"unknown_post_only:{inst_id}:{cl_m}"
                    if m_res.state == "FILLED" or m_res.filled_qty >= rem:
                        return orders, False, ""
                    if m_res.state in ("CANCELED", "REJECTED"):
                        # Post-only crossed or was refused: nothing rests; its partial fill (if any) is final.
                        filled_done += m_res.filled_qty
                        if rnd + 1 < rounds:
                            bbo = broker.get_bbo(inst_id)
                        continue
                    live_cl, live_px, live_filled = cl_m, limit_px, m_res.filled_qty
                else:
                    # Same quote still best: let the resting order work one more period, then read it.
                    waiter = getattr(broker, "wait_post_only", None)
                    if callable(waiter):
                        waiter()
                    q_res = broker.get_order(inst_id=inst_id, cl_ord_id=live_cl)
                    orders.append(q_res)
                    if q_res.state == "UNKNOWN":
                        resting_cl = live_cl
                        live_cl = None
                        c_res = broker.cancel_order(inst_id=inst_id, cl_ord_id=resting_cl)
                        orders.append(c_res)
                        return orders, True, f"unknown_post_only:{inst_id}:{resting_cl}"
                    live_filled = max(live_filled, q_res.filled_qty)
                    if q_res.state == "FILLED" or filled_done + live_filled >= qty:
                        live_cl = None
                        return orders, False, ""
                    if q_res.state in ("CANCELED", "REJECTED"):
                        filled_done += live_filled
                        live_cl, live_px, live_filled = None, None, ZERO
                        if rnd + 1 < rounds:
                            bbo = broker.get_bbo(inst_id)
                        continue

                if rnd + 1 >= rounds:
                    break
                new_bbo = broker.get_bbo(inst_id)
                new_px = new_bbo.bid if side == "buy" else new_bbo.ask
                if new_px == live_px:
                    bbo = new_bbo
                    continue
                # Quote moved away: cancel and confirm terminal before re-posting only the remainder.
                resting_cl = live_cl
                live_cl = None
                c_res = broker.cancel_order(inst_id=inst_id, cl_ord_id=resting_cl)
                orders.append(c_res)
                if c_res.state not in ("FILLED", "CANCELED", "REJECTED"):
                    return orders, True, f"unconfirmed_cancel:{c_res.state}:{inst_id}:{resting_cl}"
                filled_done += max(live_filled, c_res.filled_qty)
                live_px, live_filled = None, ZERO
                bbo = new_bbo

            if live_cl is not None:
                resting_cl = live_cl
                live_cl = None
                c_res = broker.cancel_order(inst_id=inst_id, cl_ord_id=resting_cl)
                orders.append(c_res)
                # P2-2 FIX: Cancel MUST reach confirmed terminal state (FILLED/CANCELED/REJECTED) before chase!
                if c_res.state not in ("FILLED", "CANCELED", "REJECTED"):
                    return orders, True, f"unconfirmed_cancel:{c_res.state}:{inst_id}:{resting_cl}"
                filled_done += max(live_filled, c_res.filled_qty)
        except Exception:
            # RT-1 FIX: Never leave our own resting post-only orphaned on the book if a subsequent GET fails.
            if live_cl is not None:
                orphan_cl = live_cl
                live_cl = None
                try:
                    broker.cancel_order(inst_id=inst_id, cl_ord_id=orphan_cl)
                except Exception:
                    LOG.warning(
                        "best-effort cancel of resting maker order %s:%s failed during unwind",
                        inst_id,
                        orphan_cl,
                        exc_info=True,
                    )
            raise

        rem = qty - filled_done
        if rem <= ZERO:
            return orders, False, ""

        if pre_submit_gate is not None and not pre_submit_gate(f"maker_chase:{inst_id}"):
            return orders, False, "entry_gate_blocked_chase"

        cl_c = make_cl_ord_id("chs", inst_id, run_key, leg_tag)
        ch_res = broker.place_market(
            inst_id=inst_id, side=side, qty=rem, cl_ord_id=cl_c, reduce_only=reduce_only, **_ref_kwargs(broker, ref_px)
        )
        orders.append(ch_res)
        if ch_res.state == "UNKNOWN":
            return orders, True, f"unknown_chase_order:{inst_id}:{cl_c}"
        return orders, False, ""


def net_filled_qty(orders: list[OrderResult]) -> Decimal:
    """Total filled size of one leg (a re-read order counts once, with its largest reported fill)."""
    with localcontext(ACCOUNTING_CTX):
        seen: dict[str, Decimal] = {}
        for o in orders:
            seen[o.cl_ord_id] = max(seen.get(o.cl_ord_id, ZERO), o.filled_qty)
        return sum(seen.values(), ZERO)


def hedge_safe_spot_sell_qty(spot_qty: Decimal, open_short_qty: Decimal) -> Decimal:
    """2026-12-22: spot an emergency flatten may sell while ``open_short_qty`` of that coin's SWAP short is open.

    Selling more would leave a naked short, so the size that covers the open short is always kept."""
    with localcontext(ACCOUNTING_CTX):
        return max(ZERO, spot_qty - max(ZERO, open_short_qty))


def _execute_emergency_flatten(
    broker: BrokerAdapter,
    snap: AccountSnapshot,
    *,
    config: ReconcileConfig,
    outcome: ReconcileOutcome,
    reason: str,
    owned_override: dict[str, Decimal] | None = None,
) -> ReconcileOutcome:
    """Reduce-only emergency flatten (SWAP before SPOT, owned positions only, never leaves naked short)."""
    outcome.alerts.append(f"EMERGENCY_FLATTEN:{reason}")
    eff_owned = config.owned_qty if owned_override is None else owned_override
    flatten_syms = sorted(
        (s for s, q in snap.positions_qty.items() if q != ZERO and s not in config.excluded_insts),
        key=lambda s: (0 if s.endswith("-SWAP") else 1, s),
    )
    open_short: dict[str, Decimal] = {}
    incomplete: list[str] = []
    for s, q in snap.positions_qty.items():
        own = q if eff_owned is None else eff_owned.get(s, ZERO)
        if q * own <= ZERO:
            continue
        if s in config.excluded_insts:
            incomplete.append(s)
        if s.endswith("-SWAP") and q < ZERO:
            open_short[s] = min(-q, -own)
    for sym in flatten_syms:
        cur_q = snap.positions_qty[sym]
        px = snap.mark_prices.get(sym, ZERO)
        side = "sell" if cur_q > ZERO else "buy"
        qty = abs(cur_q)
        if eff_owned is not None:
            own_q = eff_owned.get(sym, ZERO)
            if own_q == ZERO or (own_q > ZERO) != (cur_q > ZERO):
                outcome.skipped.append(f"{sym}:emergency_flatten_not_owned")
                continue
            qty = min(abs(cur_q), abs(own_q))
        if not sym.endswith("-SWAP"):
            safe_qty = hedge_safe_spot_sell_qty(qty, open_short.get(f"{sym}-SWAP", ZERO))
            if safe_qty < qty:
                outcome.alerts.append(f"HEDGE_SPOT_SELL_BLOCKED:{sym}:safe_qty={round(safe_qty, 8)}")
                incomplete.append(sym)
                qty = safe_qty
                if qty <= ZERO:
                    outcome.skipped.append(f"{sym}:hedge_spot_kept_for_open_short")
                    continue
        po = PlannedOrder(sym, side, qty, qty * px, "TAKER", True, "emergency_flatten", reason)
        outcome.planned_orders.append(po)
        if config.dry_run:
            open_short.pop(sym, None)
        else:
            ords, halted, h_reason = _execute_maker_chase(
                broker,
                inst_id=sym,
                side=side,
                qty=qty,
                exec_mode="TAKER",
                reduce_only=sym.endswith("-SWAP"),
                run_key=config.run_key,
                leg_tag="flat",
            )
            outcome.executed_orders.extend(ords)
            if halted:
                outcome.halted = True
                outcome.halt_reason = h_reason
                outcome.alerts.append(f"HALTED:{h_reason}")
                return outcome
            left = max(ZERO, qty - net_filled_qty(ords))
            if sym in open_short:
                open_short[sym] = left
            if left > ZERO and (sym.endswith("-SWAP") or px <= ZERO or left * px >= config.min_trade_usdt):
                incomplete.append(sym)
    if incomplete:
        outcome.halted = True
        outcome.halt_reason = "emergency_flatten_incomplete:" + ",".join(sorted(set(incomplete)))
        outcome.alerts.append(f"HALTED:{outcome.halt_reason}")
    return outcome


def _current_owned_with_fills(
    base_owned: dict[str, Decimal] | None,
    spot_delta: dict[str, Decimal],
    swap_delta: dict[str, Decimal],
) -> dict[str, Decimal] | None:
    if base_owned is None:
        return None
    out = dict(base_owned)
    for m in (spot_delta, swap_delta):
        for k, v in m.items():
            out[k] = out.get(k, ZERO) + v
    return {k: v for k, v in out.items() if abs(v) > D("1e-12")}


def reconcile_targets(
    broker: BrokerAdapter,
    targets: list[TargetAllocation],
    *,
    config: ReconcileConfig,
    risk_state: RiskState,
    health_check: Callable[[Decimal], bool] | None = None,
    entry_gate: Any | None = None,
) -> ReconcileOutcome:
    """Reconcile broker actual positions to target allocations under CatOS safety invariants."""
    assert_mode_authorized(broker.mode)
    outcome = ReconcileOutcome()

    with localcontext(ACCOUNTING_CTX):
        snap = broker.get_snapshot()
        snap_known = bool(getattr(snap, "equity_known", True))
        if not snap_known:
            snap = broker.get_snapshot()
            snap_known = bool(getattr(snap, "equity_known", True))
        outcome.snapshot_equity_usdt = snap.equity_usdt if snap_known else None

        # 1. Check shared Kill-Switch, Taipei daily loss latches, and live cumulative health brake (F05)
        #    When ``entry_gate`` is provided, breaches are persisted BEFORE any order side-effect!
        kill_active = is_kill_switch_engaged(config.kill_switch_path)
        block_increase = bool(risk_state.soft_latched)
        if entry_gate is not None:
            dec = entry_gate.check(
                snap.equity_usdt if snap_known else None,
                equity_known=snap_known,
                stage="reconcile_start",
            )
            kill_active = kill_active or dec.kill_switch_engaged
            outcome.kill_switch_active = kill_active
            outcome.snapshot_dd_pct = dec.dd_pct
            if dec.daily_loss_hard_triggered:
                outcome.daily_loss_hard_triggered = True
                outcome.daily_loss_soft_triggered = True
            elif dec.daily_loss_soft_triggered:
                outcome.daily_loss_soft_triggered = True
            if dec.hard_latched:
                risk_state.hard_latched = True
                risk_state.soft_latched = True
            elif dec.soft_latched:
                risk_state.soft_latched = True
            if dec.latch_persist_failed:
                outcome.latch_persist_failed = True
                outcome.alerts.append("LATCH_PERSIST_FAILED:reconcile_start")
            if dec.equity_unknown:
                outcome.equity_unknown = True
                outcome.alerts.append("EQUITY_UNKNOWN:reconcile_start")
            block_increase = block_increase or (not dec.allow_increase)
        else:
            outcome.kill_switch_active = kill_active
            if not snap_known:
                outcome.equity_unknown = True
                outcome.alerts.append("EQUITY_UNKNOWN:reconcile_start")
                block_increase = True
            else:
                ev_dl = evaluate_daily_loss_snapshot(
                    snap.equity_usdt,
                    equity_known=True,
                    baseline_equity=risk_state.day_baseline_equity,
                    soft_limit_pct=config.soft_daily_loss_pct,
                    hard_limit_pct=config.hard_daily_loss_pct,
                )
                outcome.snapshot_dd_pct = ev_dl.dd_pct
                if ev_dl.hard_triggered:
                    risk_state.hard_latched = True
                    risk_state.soft_latched = True
                    outcome.daily_loss_hard_triggered = True
                    outcome.daily_loss_soft_triggered = True
                elif ev_dl.soft_triggered:
                    risk_state.soft_latched = True
                    outcome.daily_loss_soft_triggered = True
                if health_check is not None and health_check(snap.equity_usdt):
                    risk_state.soft_latched = True
            block_increase = block_increase or kill_active or risk_state.hard_latched or risk_state.soft_latched

        outcome.soft_latched = risk_state.soft_latched
        outcome.hard_latched = risk_state.hard_latched

        must_flatten = kill_active or risk_state.hard_latched
        block_increase = block_increase or must_flatten

        if must_flatten:
            reason = "kill_switch_engaged" if kill_active else "hard_daily_loss_latched"
            _execute_emergency_flatten(broker, snap, config=config, outcome=outcome, reason=reason)
            if outcome.latch_persist_failed and not outcome.halted:
                outcome.halted = True
                outcome.halt_reason = "risk_latch_persist_failed"
            return outcome

        # 2. Aggregate targets per instrument
        target_map: dict[str, TargetAllocation] = {}
        for t in targets:
            if t.inst_id in target_map:
                prev = target_map[t.inst_id]
                # If both TAKER and MAKER_CHASE touch same inst, prefer TAKER for certainty
                em = "TAKER" if ("TAKER" in (prev.exec_mode, t.exec_mode)) else "MAKER_CHASE"
                target_map[t.inst_id] = TargetAllocation(
                    inst_id=t.inst_id,
                    target_notional_usdt=prev.target_notional_usdt + t.target_notional_usdt,
                    exec_mode=em,
                    strategy_id=f"{prev.strategy_id}+{t.strategy_id}",
                    note=f"{prev.note}; {t.note}".strip("; "),
                )
            else:
                target_map[t.inst_id] = t

        # Separate PURE paired spot+swap carry legs (no directional overlap on the swap leg)
        # When a carry coin's SWAP leg ALSO has directional exposure, keep SPOT+SWAP on the
        # single-writer net path so the exact merged net target (carry + directional) is executed!
        carry_coins: set[str] = set()
        for sym, t in target_map.items():
            if not sym.endswith("-SWAP") and f"{sym}-SWAP" in target_map and "carry" in t.strategy_id:
                sw_t = target_map[f"{sym}-SWAP"]
                sp_n = t.target_notional_usdt
                sw_n = sw_t.target_notional_usdt
                pure_hedge = (
                    "+" not in sw_t.strategy_id
                    and sw_n <= ZERO
                    and abs(sp_n + sw_n) <= max(D("10"), abs(sp_n) * D("0.05"))
                )
                if pure_hedge:
                    carry_coins.add(sym.split("-")[0])

        # 3. Build directional/portfolio planned orders (reduce first, then increase)
        reduces: list[PlannedOrder] = []
        increases: list[PlannedOrder] = []
        all_non_carry_syms = sorted(
            (set(target_map) | set(snap.positions_qty))
            - {f"{c}-USDT" for c in carry_coins}
            - {f"{c}-USDT-SWAP" for c in carry_coins}
        )
        for sym in sorted(config.excluded_insts):
            outcome.skipped.append(f"{sym}:isolated_position_gap")
        all_non_carry_syms = [s for s in all_non_carry_syms if s not in config.excluded_insts]
        carry_coins = {
            c for c in carry_coins
            if f"{c}-USDT" not in config.excluded_insts and f"{c}-USDT-SWAP" not in config.excluded_insts
        }

        for sym in all_non_carry_syms:
            px = snap.mark_prices.get(sym)
            if px is None or px <= ZERO:
                outcome.skipped.append(f"{sym}:no_price")
                continue
            cur_qty = snap.positions_qty.get(sym, ZERO)
            cur_notional = cur_qty * px
            alloc = target_map.get(sym)
            tgt_notional = alloc.target_notional_usdt if alloc else ZERO
            exec_mode = alloc.exec_mode if alloc else "TAKER"
            strat_id = alloc.strategy_id if alloc else "cleanup_flat"

            diff_notional = tgt_notional - cur_notional
            if abs(diff_notional) < config.min_trade_usdt:
                outcome.skipped.append(f"{sym}:below_min_trade")
                continue

            # Buffer zone check (skip small drift when staying same direction and non-zero, unless flattening)
            same_dir = (cur_notional > ZERO and tgt_notional > ZERO) or (cur_notional < ZERO and tgt_notional < ZERO)
            if sym not in config.no_buffer_insts and same_dir and abs(diff_notional) < abs(cur_notional) * config.buffer_pct:
                outcome.skipped.append(f"{sym}:within_buffer")
                continue

            # Check reversal or reduction vs increase
            is_reversal = (cur_notional > ZERO and tgt_notional < ZERO) or (cur_notional < ZERO and tgt_notional > ZERO)
            if is_reversal:
                # Split into explicit reduce-only close leg + open reverse leg (per CatOS reversal_close_only rule)
                close_side = "sell" if cur_qty > ZERO else "buy"
                reduces.append(
                    PlannedOrder(sym, close_side, abs(cur_qty), abs(cur_notional), exec_mode, True, strat_id, "reversal_close")
                )
                short_blocked = config.block_short_increase or sym in config.blocked_short_insts
                if short_blocked and tgt_notional < ZERO:
                    outcome.skipped.append(f"{sym}:short_cap_blocked_reversal_open")
                elif not block_increase:
                    open_side = "buy" if tgt_notional > ZERO else "sell"
                    increases.append(
                        PlannedOrder(sym, open_side, abs(tgt_notional) / px, abs(tgt_notional), exec_mode, False, strat_id, "reversal_open")
                    )
                else:
                    outcome.skipped.append(f"{sym}:soft_latched_blocked_reversal_open")
            else:
                is_reduce = abs(tgt_notional) < abs(cur_notional)
                side = "buy" if diff_notional > ZERO else "sell"
                qty = abs(diff_notional) / px
                po = PlannedOrder(sym, side, qty, abs(diff_notional), exec_mode, is_reduce, strat_id, alloc.note if alloc else "")
                if is_reduce:
                    reduces.append(po)
                elif block_increase:
                    outcome.skipped.append(f"{sym}:soft_latched_blocked_increase")
                elif (config.block_short_increase or sym in config.blocked_short_insts) and side == "sell":
                    outcome.skipped.append(f"{sym}:short_cap_blocked_increase")
                else:
                    increases.append(po)

        # Execute non-carry orders: ALWAYS reduces/closes FIRST (SWAP before SPOT so a paired hedge is
        # unwound without exposing a naked directional short), then overlap carry SPOT buys before SWAP increases.
        # For coins where carry overlaps directional exposure (spot leg + swap leg both on the net path),
        # track ACTUAL confirmed spot base qty (held + fills) and derive the maximum hedged carry SWAP short
        # in base units so skipped/under-filled/basis-diverged spot legs never produce a naked short.
        overlap_carry_spots: set[str] = {
            s for s in all_non_carry_syms
            if not s.endswith("-SWAP") and "carry" in (target_map.get(s).strategy_id if s in target_map else "")
            and f"{s}-SWAP" in all_non_carry_syms
            and "carry" in (target_map.get(f"{s}-SWAP").strategy_id if f"{s}-SWAP" in target_map else "")
        }
        carry_sw_target_qty: dict[str, Decimal] = {}
        dir_sw_target_qty: dict[str, Decimal] = {}
        for sp_sym in overlap_carry_spots:
            sw_sym = f"{sp_sym}-SWAP"
            sw_px = snap.mark_prices.get(sw_sym, ZERO)
            if sw_px <= ZERO:
                continue
            c_qty = ZERO
            d_qty = ZERO
            for t in targets:
                if t.inst_id != sw_sym:
                    continue
                if "carry" in t.strategy_id:
                    c_qty += t.target_notional_usdt / sw_px
                else:
                    d_qty += t.target_notional_usdt / sw_px
            carry_sw_target_qty[sp_sym] = c_qty
            dir_sw_target_qty[sp_sym] = d_qty

        ordered_reduces = sorted(
            reduces,
            key=lambda po: (0 if po.inst_id.endswith("-SWAP") else 1, po.inst_id),
        )
        ordered_increases = sorted(
            increases,
            key=lambda po: (0 if po.inst_id in overlap_carry_spots and po.side == "buy" else 1, po.inst_id),
        )
        spot_filled_delta: dict[str, Decimal] = {}
        swap_filled_delta: dict[str, Decimal] = {}
        any_order_sent = False
        mid_must_flatten = False
        mid_flatten_snap: AccountSnapshot | None = None
        mid_flatten_reason = ""

        def _check_before_new_exposure(stage: str, *, force_live_read: bool = False) -> bool:
            """Re-read live equity & locks before ANY new risk (reversal open, next buy, maker requote/chase)."""
            nonlocal block_increase, kill_active, mid_must_flatten, mid_flatten_snap, mid_flatten_reason
            if config.dry_run:
                return not block_increase
            if block_increase or mid_must_flatten:
                return False
            if not (any_order_sent or force_live_read):
                if is_kill_switch_engaged(config.kill_switch_path):
                    kill_active = True
                    outcome.kill_switch_active = True
                    block_increase = True
                    mid_must_flatten = True
                    mid_flatten_reason = "kill_switch_engaged"
                    mid_flatten_snap = broker.get_snapshot()
                    return False
                return True
            if entry_gate is not None:
                live_snap, dec = entry_gate.check_live(broker, stage=stage)
                outcome.snapshot_equity_usdt = live_snap.equity_usdt if getattr(live_snap, "equity_known", True) else None
                if dec.dd_pct is not None:
                    outcome.snapshot_dd_pct = dec.dd_pct
                if dec.kill_switch_engaged:
                    kill_active = True
                    outcome.kill_switch_active = True
                if dec.daily_loss_hard_triggered:
                    outcome.daily_loss_hard_triggered = True
                    outcome.daily_loss_soft_triggered = True
                elif dec.daily_loss_soft_triggered:
                    outcome.daily_loss_soft_triggered = True
                if dec.hard_latched:
                    risk_state.hard_latched = True
                    risk_state.soft_latched = True
                    outcome.hard_latched = True
                    outcome.soft_latched = True
                elif dec.soft_latched:
                    risk_state.soft_latched = True
                    outcome.soft_latched = True
                if dec.latch_persist_failed:
                    outcome.latch_persist_failed = True
                    outcome.alerts.append(f"LATCH_PERSIST_FAILED:{stage}")
                if dec.equity_unknown:
                    outcome.equity_unknown = True
                    outcome.alerts.append(f"EQUITY_UNKNOWN:{stage}")
                if dec.must_flatten:
                    block_increase = True
                    mid_must_flatten = True
                    mid_flatten_snap = live_snap
                    mid_flatten_reason = "kill_switch_engaged" if dec.kill_switch_engaged else "hard_daily_loss_latched"
                    return False
                if not dec.allow_increase:
                    block_increase = True
                    return False
                return True
            live_snap = broker.get_snapshot()
            live_known = bool(getattr(live_snap, "equity_known", True))
            if not live_known:
                live_snap = broker.get_snapshot()
                live_known = bool(getattr(live_snap, "equity_known", True))
            ks_live = is_kill_switch_engaged(config.kill_switch_path)
            if ks_live:
                kill_active = True
                outcome.kill_switch_active = True
                block_increase = True
                mid_must_flatten = True
                mid_flatten_snap = live_snap
                mid_flatten_reason = "kill_switch_engaged"
                return False
            if not live_known:
                outcome.equity_unknown = True
                outcome.alerts.append(f"EQUITY_UNKNOWN:{stage}")
                block_increase = True
                return False
            outcome.snapshot_equity_usdt = live_snap.equity_usdt
            ev_live = evaluate_daily_loss_snapshot(
                live_snap.equity_usdt,
                equity_known=True,
                baseline_equity=risk_state.day_baseline_equity,
                soft_limit_pct=config.soft_daily_loss_pct,
                hard_limit_pct=config.hard_daily_loss_pct,
            )
            outcome.snapshot_dd_pct = ev_live.dd_pct
            if ev_live.hard_triggered:
                risk_state.hard_latched = True
                risk_state.soft_latched = True
                outcome.hard_latched = True
                outcome.soft_latched = True
                outcome.daily_loss_hard_triggered = True
                outcome.daily_loss_soft_triggered = True
                block_increase = True
                mid_must_flatten = True
                mid_flatten_snap = live_snap
                mid_flatten_reason = "hard_daily_loss_latched"
                return False
            if ev_live.soft_triggered:
                risk_state.soft_latched = True
                outcome.soft_latched = True
                outcome.daily_loss_soft_triggered = True
                block_increase = True
                return False
            if health_check is not None and health_check(live_snap.equity_usdt):
                risk_state.soft_latched = True
                outcome.soft_latched = True
                block_increase = True
                return False
            return True

        for po in ordered_reduces + ordered_increases:
            eff_po = po
            if not eff_po.is_reduce and not _check_before_new_exposure(f"pre_inc:{eff_po.inst_id}"):
                if mid_must_flatten and mid_flatten_snap is not None:
                    _execute_emergency_flatten(
                        broker,
                        mid_flatten_snap,
                        config=config,
                        outcome=outcome,
                        reason=mid_flatten_reason,
                        owned_override=_current_owned_with_fills(config.owned_qty, spot_filled_delta, swap_filled_delta),
                    )
                    if outcome.latch_persist_failed and not outcome.halted:
                        outcome.halted = True
                        outcome.halt_reason = "risk_latch_persist_failed"
                    return outcome
                skip_tag = "soft_latched_blocked_reversal_open" if "reversal_open" in eff_po.note else "soft_latched_blocked_increase"
                outcome.skipped.append(f"{eff_po.inst_id}:{skip_tag}")
                continue
            # F01/F03 (B01/B02): selling hedge SPOT may NEVER push directional net short past the
            # permitted short target — whether due to a latch, a skipped/buffered SWAP reduce, or a
            # partial/rejected SWAP buyback — while allowing full normal transfer once SWAP fills.
            if not po.inst_id.endswith("-SWAP") and po.side == "sell":
                sw_sym = f"{po.inst_id}-SWAP"
                if sw_sym in snap.positions_qty or sw_sym in target_map:
                    cur_sp0 = snap.positions_qty.get(po.inst_id, ZERO)
                    cur_sw0 = snap.positions_qty.get(sw_sym, ZERO)
                    eff_sp = cur_sp0 + spot_filled_delta.get(po.inst_id, ZERO)
                    eff_sw = cur_sw0 + swap_filled_delta.get(sw_sym, ZERO)
                    if eff_sw < ZERO:
                        cur_dir_q = cur_sw0 + max(ZERO, cur_sp0)
                        if block_increase or config.block_short_increase or sw_sym in config.blocked_short_insts:
                            allowed_dir_q = min(ZERO, cur_dir_q)
                        elif po.inst_id in dir_sw_target_qty:
                            allowed_dir_q = min(ZERO, cur_dir_q, dir_sw_target_qty[po.inst_id])
                        else:
                            sw_px = snap.mark_prices.get(sw_sym, ZERO)
                            tgt_sw_qty = (
                                target_map[sw_sym].target_notional_usdt / sw_px
                                if (sw_sym in target_map and sw_px > ZERO)
                                else ZERO
                            )
                            allowed_dir_q = min(ZERO, cur_dir_q, tgt_sw_qty)
                        max_safe_sell_sp = max(ZERO, eff_sp + eff_sw - allowed_dir_q)
                        if eff_po.qty > max_safe_sell_sp:
                            sp_px = snap.mark_prices.get(po.inst_id, ZERO)
                            outcome.alerts.append(
                                f"HEDGE_SPOT_SELL_BLOCKED:{po.inst_id}:safe_qty={round(max_safe_sell_sp, 8)}"
                            )
                            if max_safe_sell_sp <= ZERO or (sp_px > ZERO and max_safe_sell_sp * sp_px < config.min_trade_usdt):
                                outcome.skipped.append(f"{po.inst_id}:hedge_spot_sell_blocked_would_add_short")
                                continue
                            eff_po = PlannedOrder(
                                po.inst_id, po.side, max_safe_sell_sp,
                                max_safe_sell_sp * sp_px if sp_px > ZERO else po.delta_usdt,
                                po.exec_mode, po.is_reduce, po.strategy_id,
                                (po.note + "; hedge_spot_capped").strip("; "),
                            )
            # B01: overlap carry SWAP short increase is capped strictly in base qty by confirmed SPOT coverage
            # (held spot + confirmed net spot fills this round), eliminating buffer/basis naked-short leaks.
            if (
                not eff_po.is_reduce
                and eff_po.side == "sell"
                and eff_po.inst_id.endswith("-SWAP")
            ):
                base_spot = eff_po.inst_id[: -len("-SWAP")]
                sw_px = snap.mark_prices.get(eff_po.inst_id, ZERO)
                if base_spot in carry_sw_target_qty and sw_px > ZERO:
                    avail_sp_qty = max(
                        ZERO, snap.positions_qty.get(base_spot, ZERO) + spot_filled_delta.get(base_spot, ZERO)
                    )
                    allowed_carry_sw = min(abs(min(ZERO, carry_sw_target_qty[base_spot])), avail_sp_qty)
                    eff_tgt_sw_qty = dir_sw_target_qty[base_spot] - allowed_carry_sw
                    eff_cur_sw = snap.positions_qty.get(eff_po.inst_id, ZERO) + swap_filled_delta.get(eff_po.inst_id, ZERO)
                    max_sell_qty = max(ZERO, eff_cur_sw - eff_tgt_sw_qty)
                    if eff_po.qty > max_sell_qty:
                        cut_qty = eff_po.qty - max_sell_qty
                        rem_qty = max_sell_qty
                        rem_notional = rem_qty * sw_px
                        outcome.alerts.append(
                            f"CARRY_OVERLAP_SPOT_UNFILLED:{eff_po.inst_id}:cut_usdt={round(cut_qty * sw_px, 2)}"
                        )
                        if rem_qty <= ZERO or rem_notional < config.min_trade_usdt:
                            outcome.skipped.append(f"{eff_po.inst_id}:carry_spot_unfilled_reduced_short")
                            continue
                        eff_po = PlannedOrder(
                            eff_po.inst_id, eff_po.side, rem_qty, rem_notional, eff_po.exec_mode, eff_po.is_reduce,
                            eff_po.strategy_id, (eff_po.note + "; spot_unfilled_hedge_cut").strip("; "),
                        )
            outcome.planned_orders.append(eff_po)
            if config.dry_run:
                signed_dry = eff_po.qty if eff_po.side == "buy" else -eff_po.qty
                if eff_po.inst_id.endswith("-SWAP"):
                    swap_filled_delta[eff_po.inst_id] = swap_filled_delta.get(eff_po.inst_id, ZERO) + signed_dry
                else:
                    spot_filled_delta[eff_po.inst_id] = spot_filled_delta.get(eff_po.inst_id, ZERO) + signed_dry
                continue
            chase_gate = (
                (lambda stg: _check_before_new_exposure(stg, force_live_read=True))
                if (not eff_po.is_reduce and not config.dry_run)
                else None
            )
            ords, halted, h_reason = _execute_maker_chase(
                broker,
                inst_id=eff_po.inst_id,
                side=eff_po.side,
                qty=eff_po.qty,
                exec_mode=eff_po.exec_mode,
                reduce_only=eff_po.is_reduce and eff_po.inst_id.endswith("-SWAP"),
                run_key=config.run_key,
                leg_tag="red" if eff_po.is_reduce else "inc",
                fallback_ref_px=snap.mark_prices.get(eff_po.inst_id),
                pre_submit_gate=chase_gate,
            )
            any_order_sent = any_order_sent or bool(ords)
            outcome.executed_orders.extend(ords)
            seen_fill: dict[str, Decimal] = {}
            for o in ords:
                seen_fill[o.cl_ord_id] = max(seen_fill.get(o.cl_ord_id, ZERO), o.filled_qty)
            net_filled = sum(seen_fill.values(), ZERO)
            signed_filled = net_filled if eff_po.side == "buy" else -net_filled
            if eff_po.inst_id.endswith("-SWAP"):
                swap_filled_delta[eff_po.inst_id] = swap_filled_delta.get(eff_po.inst_id, ZERO) + signed_filled
            else:
                spot_filled_delta[eff_po.inst_id] = spot_filled_delta.get(eff_po.inst_id, ZERO) + signed_filled
            if halted:
                outcome.halted = True
                outcome.halt_reason = h_reason
                outcome.alerts.append(f"HALTED:{h_reason}")
                return outcome
            if h_reason in ("entry_gate_blocked_requote", "entry_gate_blocked_chase"):
                outcome.skipped.append(f"{eff_po.inst_id}:{h_reason}")
                if mid_must_flatten and mid_flatten_snap is not None:
                    _execute_emergency_flatten(
                        broker,
                        mid_flatten_snap,
                        config=config,
                        outcome=outcome,
                        reason=mid_flatten_reason,
                        owned_override=_current_owned_with_fills(config.owned_qty, spot_filled_delta, swap_filled_delta),
                    )
                    if outcome.latch_persist_failed and not outcome.halted:
                        outcome.halted = True
                        outcome.halt_reason = "risk_latch_persist_failed"
                    return outcome

        # 4. Paired Spot+Swap Carry execution with strict leg ordering & rollback protection
        for coin in sorted(carry_coins):
            spot_sym = f"{coin}-USDT"
            swap_sym = f"{coin}-USDT-SWAP"
            sp_px = snap.mark_prices.get(spot_sym)
            sw_px = snap.mark_prices.get(swap_sym)
            if not sp_px or not sw_px or sp_px <= ZERO or sw_px <= ZERO:
                outcome.skipped.append(f"{coin}_carry:missing_price")
                continue

            cur_sp = snap.positions_qty.get(spot_sym, ZERO)
            cur_sw = snap.positions_qty.get(swap_sym, ZERO)
            tgt_sp_notional = target_map[spot_sym].target_notional_usdt
            tgt_sw_notional = target_map[swap_sym].target_notional_usdt

            diff_sp = tgt_sp_notional - (cur_sp * sp_px)
            diff_sw = tgt_sw_notional - (cur_sw * sw_px)
            if abs(diff_sp) < config.min_trade_usdt and abs(diff_sw) < config.min_trade_usdt:
                outcome.skipped.append(f"{coin}_carry:below_min_trade")
                continue

            if (
                spot_sym not in config.no_buffer_insts
                and swap_sym not in config.no_buffer_insts
                and cur_sp > ZERO
                and tgt_sp_notional > ZERO
            ):
                if (
                    abs(diff_sp) < abs(cur_sp * sp_px) * config.carry_buffer_pct
                    and abs(diff_sw) < abs(cur_sw * sw_px) * config.carry_buffer_pct
                ):
                    outcome.skipped.append(f"{coin}_carry:within_buffer")
                    continue

            is_closing = tgt_sp_notional == ZERO or abs(tgt_sp_notional) < abs(cur_sp * sp_px)
            if not is_closing and (block_increase or not _check_before_new_exposure(f"pre_carry:{coin}")):
                if mid_must_flatten and mid_flatten_snap is not None:
                    _execute_emergency_flatten(
                        broker,
                        mid_flatten_snap,
                        config=config,
                        outcome=outcome,
                        reason=mid_flatten_reason,
                        owned_override=_current_owned_with_fills(config.owned_qty, spot_filled_delta, swap_filled_delta),
                    )
                    if outcome.latch_persist_failed and not outcome.halted:
                        outcome.halted = True
                        outcome.halt_reason = "risk_latch_persist_failed"
                    return outcome
                outcome.skipped.append(f"{coin}_carry:soft_latched_blocked_increase")
                continue

            if is_closing:
                # Close SWAP short FIRST, then sell SPOT capped by ACTUAL confirmed SWAP buyback (F02)
                sw_qty = abs(diff_sw) / sw_px
                sp_qty = min(cur_sp, abs(diff_sp) / sp_px)
                p_sw = PlannedOrder(swap_sym, "buy", sw_qty, abs(diff_sw), "MAKER_CHASE", True, "carry_3_spot_swap", "close_swap_first")
                if config.dry_run:
                    p_sp = PlannedOrder(spot_sym, "sell", sp_qty, sp_qty * sp_px, "MAKER_CHASE", True, "carry_3_spot_swap", "close_spot_second")
                    outcome.planned_orders.extend([p_sw, p_sp])
                    continue
                outcome.planned_orders.append(p_sw)
                actual_sw_closed = ZERO
                if sw_qty * sw_px >= config.min_trade_usdt:
                    ords, halted, hr = _execute_maker_chase(
                        broker, inst_id=swap_sym, side="buy", qty=sw_qty, exec_mode="MAKER_CHASE",
                        reduce_only=True, run_key=config.run_key, leg_tag=f"c_{coin}_sw",
                    )
                    outcome.executed_orders.extend(ords)
                    seen_close_sw: dict[str, Decimal] = {}
                    for o in ords:
                        seen_close_sw[o.cl_ord_id] = max(seen_close_sw.get(o.cl_ord_id, ZERO), o.filled_qty)
                    actual_sw_closed = sum(seen_close_sw.values(), ZERO)
                    if halted:
                        outcome.halted, outcome.halt_reason = True, hr
                        outcome.alerts.append(f"HALTED:{hr}")
                        return outcome
                # Never sell spot beyond what keeps directional short exposure non-increasing.
                max_safe_sp = max(ZERO, cur_sp + cur_sw + actual_sw_closed)
                eff_sp_qty = min(sp_qty, max_safe_sp)
                if eff_sp_qty < sp_qty:
                    outcome.alerts.append(
                        f"HEDGE_SPOT_SELL_BLOCKED:{spot_sym}:safe_qty={round(eff_sp_qty, 8)}"
                    )
                if eff_sp_qty <= ZERO or eff_sp_qty * sp_px < config.min_trade_usdt:
                    if sp_qty * sp_px >= config.min_trade_usdt:
                        outcome.skipped.append(f"{spot_sym}:carry_close_swap_unfilled_blocked_spot_sell")
                    continue
                p_sp = PlannedOrder(
                    spot_sym, "sell", eff_sp_qty, eff_sp_qty * sp_px, "MAKER_CHASE", True, "carry_3_spot_swap",
                    "close_spot_second" if eff_sp_qty == sp_qty else "close_spot_second; hedge_spot_capped",
                )
                outcome.planned_orders.append(p_sp)
                ords, halted, hr = _execute_maker_chase(
                    broker, inst_id=spot_sym, side="sell", qty=eff_sp_qty, exec_mode="MAKER_CHASE",
                    reduce_only=False, run_key=config.run_key, leg_tag=f"c_{coin}_sp",
                )
                outcome.executed_orders.extend(ords)
                if halted:
                    outcome.halted, outcome.halt_reason = True, hr
                    outcome.alerts.append(f"HALTED:{hr}")
                    return outcome
            else:
                # Open/increase: buy SPOT first, then short equal filled base qty on SWAP; rollback if SWAP fails!
                sp_qty = abs(diff_sp) / sp_px
                p_sp = PlannedOrder(spot_sym, "buy", sp_qty, abs(diff_sp), "MAKER_CHASE", False, "carry_3_spot_swap", "open_spot_first")
                p_sw = PlannedOrder(swap_sym, "sell", sp_qty, sp_qty * sw_px, "MAKER_CHASE", False, "carry_3_spot_swap", "open_swap_hedge")
                outcome.planned_orders.extend([p_sp, p_sw])
                if config.dry_run:
                    continue
                sp_ords, halted, hr = _execute_maker_chase(
                    broker, inst_id=spot_sym, side="buy", qty=sp_qty, exec_mode="MAKER_CHASE",
                    reduce_only=False, run_key=config.run_key, leg_tag=f"o_{coin}_sp",
                    pre_submit_gate=(lambda stg: _check_before_new_exposure(stg, force_live_read=True)),
                )
                any_order_sent = any_order_sent or bool(sp_ords)
                outcome.executed_orders.extend(sp_ords)
                if halted:
                    outcome.halted, outcome.halt_reason = True, hr
                    outcome.alerts.append(f"HALTED:{hr}")
                    return outcome
                # Match actual filled spot base quantity so net delta stays ~0
                seen_cl: dict[str, Decimal] = {}
                for o in sp_ords:
                    seen_cl[o.cl_ord_id] = max(seen_cl.get(o.cl_ord_id, ZERO), o.filled_qty)
                actual_sp_filled = sum(seen_cl.values(), ZERO)
                spot_filled_delta[spot_sym] = spot_filled_delta.get(spot_sym, ZERO) + actual_sp_filled
                if actual_sp_filled <= ZERO:
                    outcome.skipped.append(f"{coin}_carry:spot_zero_fill")
                    if mid_must_flatten and mid_flatten_snap is not None:
                        _execute_emergency_flatten(
                            broker, mid_flatten_snap, config=config, outcome=outcome, reason=mid_flatten_reason,
                            owned_override=_current_owned_with_fills(config.owned_qty, spot_filled_delta, swap_filled_delta),
                        )
                        return outcome
                    continue

                # Required hedge leg for already-filled spot (never blocked by soft latch to avoid naked exposure)
                sw_ords, sw_halted, sw_hr = _execute_maker_chase(
                    broker, inst_id=swap_sym, side="sell", qty=actual_sp_filled, exec_mode="MAKER_CHASE",
                    reduce_only=False, run_key=config.run_key, leg_tag=f"o_{coin}_sw",
                )
                outcome.executed_orders.extend(sw_ords)
                seen_sw: dict[str, Decimal] = {}
                for o in sw_ords:
                    seen_sw[o.cl_ord_id] = max(seen_sw.get(o.cl_ord_id, ZERO), o.filled_qty)
                actual_sw_filled = sum(seen_sw.values(), ZERO)
                swap_filled_delta[swap_sym] = swap_filled_delta.get(swap_sym, ZERO) - actual_sw_filled

                if sw_halted:
                    outcome.halted, outcome.halt_reason = True, sw_hr
                    outcome.alerts.append(f"LEGGED_UNKNOWN:{sw_hr}")
                    return outcome

                # Legging rollback: if swap under-filled (>5% unhedged), immediately sell excess spot!
                unhedged = actual_sp_filled - actual_sw_filled
                if unhedged > actual_sp_filled * D("0.05"):
                    outcome.alerts.append(f"LEGGED_ROLLBACK:{coin}:unhedged={round(unhedged, 6)}")
                    rb_cl = make_cl_ord_id("rbk", spot_sym, config.run_key, f"rb_{coin}")
                    rb_res = broker.place_market(inst_id=spot_sym, side="sell", qty=unhedged, cl_ord_id=rb_cl)
                    outcome.executed_orders.append(rb_res)
                    if rb_res.state != "FILLED":
                        outcome.halted = True
                        outcome.halt_reason = f"rollback_failed:{coin}"
                        outcome.alerts.append(f"HALTED:{outcome.halt_reason}")
                        return outcome

        if outcome.latch_persist_failed and not outcome.halted:
            outcome.halted = True
            outcome.halt_reason = "risk_latch_persist_failed"
        return outcome
