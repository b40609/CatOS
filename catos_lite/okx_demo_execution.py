"""Portfolio Demo rebalance execution, proportional stress scaling, Kill-Switch latch, and emergency flatten."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal, localcontext
from pathlib import Path
from typing import Any

from .broker import AccountSnapshot, assert_mode_authorized
from .config import DIRECTIONAL_STRATEGY_IDS, LitePortfolioConfig
from .health_monitor import DAILY_EQUITY_KV, HEALTH_MONITOR_KV, compute_health_status
from .tail_guard import collect_incomplete_cap_reduces, is_alt_swap, live_check_tail_restrictions
from .okx_demo_client import OkxDemoBroker, check_market_signal_freshness
from .okx_demo_reconcile import preflight_demo_account, reconcile_unresolved_demo_orders, sync_position_adjustments
from .okx_demo_store import DemoExecutionStore
from .okx_demo_types import (
    ACCOUNTING_CTX, HUNDRED, TWO, ZERO, D, DemoBrokerError,
    _dec, _fmt_dec, _next_run_key, align_carry_pair_orders, quantize_single_order,
)
from .reconciler import (
    ReconcileConfig, RiskState, _execute_maker_chase, hedge_safe_spot_sell_qty,
    is_kill_switch_engaged, net_filled_qty, reconcile_targets,
)
from .risk import evaluate_config_and_stress
from .risk_gate import (
    DemoEntryRiskGate, _engage_shared_kill_switch_record, advance_reconcile_seen,
    finalize_flatten_remaining, is_no_position_reduce_reject, load_persisted_flatten_seen,
    query_spot_available_qty, record_seen_positions, reverify_flatten_with_snapshot,
)
from .strategies import ALL_10_SWAPS, CARRY_3_COINS, TargetAllocation


def _find_proportional_stress_scale(
    config: LitePortfolioConfig, market_snap: dict[str, Any], *,
    total_equity_usdt: Decimal, raw_virtual: dict[str, dict[str, Decimal]],
) -> tuple[Decimal | None, Any]:
    """P1-3 anti-idle-capital fix: binary-search max scale in [0.10, 0.98] passing stress & IM."""
    with localcontext(ACCOUNTING_CTX):
        if config.validate():
            return None, None
        lo, hi, best_scale, best_ev = D("0.10"), D("0.98"), None, None
        for _ in range(8):
            mid = round((lo + hi) / TWO, 4)
            scaled = {sid: {inst: round(val * mid, 2) for inst, val in m.items()} for sid, m in raw_virtual.items()}
            ev_try = evaluate_config_and_stress(
                config, market_snap, total_equity_usdt=total_equity_usdt, forced_virtual_targets=scaled,
            )
            if ev_try.approved:
                best_scale = mid
                best_ev = ev_try
                lo = mid
            else:
                hi = mid
        return best_scale, best_ev


def engine_visible_positions(owned: dict[str, Decimal], actual: dict[str, Decimal]) -> dict[str, Decimal]:
    """2026-12-08 R2-B4: this engine's own positions as the exchange shows them.

    Per instrument the owned size, capped by the same-side size OKX reports (a foreign or missing size is
    never counted as ours; an opposite or zero actual size counts as nothing)."""
    out: dict[str, Decimal] = {}
    for iid, own in owned.items():
        act = actual.get(iid, ZERO)
        if own == ZERO or act == ZERO or (own > ZERO) != (act > ZERO):
            continue
        out[iid] = min(own, act, key=abs)
    return out


def directional_short_book(
    qty: dict[str, Decimal], marks: dict[str, Decimal]
) -> tuple[Decimal, dict[str, Decimal]]:
    """2026-12-08 R2-B4: merged directional short notional of HELD positions (same basis as the target cap).

    Per USDT SWAP the held size plus the engine's spot holding of that coin: spot is only ever held by the
    carry book as the 1:1 hedge of its SWAP short, so adding it back removes the hedged carry short from the
    directional book. Returns (sum of |short| USDT over short-net SWAPs, signed directional notional per
    SWAP). An instrument without a mark price cannot be valued and is left out."""
    dir_n: dict[str, Decimal] = {}
    with localcontext(ACCOUNTING_CTX):
        for iid, q in qty.items():
            if not iid.endswith("-USDT-SWAP"):
                continue
            hedge = qty.get(iid[: -len("-SWAP")], ZERO)
            d = q + max(ZERO, hedge)
            px = marks.get(iid, ZERO)
            if d == ZERO or px is None or px <= ZERO:
                continue
            dir_n[iid] = d * px
        total = sum((-n for n in dir_n.values() if n < ZERO), ZERO)
    return total, dir_n


def project_planned_positions(held: dict[str, Decimal], planned: list[Any]) -> dict[str, Decimal]:
    """R2-B4 dry runs: ``held`` after every planned order filled in full (buy adds, sell subtracts)."""
    out = dict(held)
    with localcontext(ACCOUNTING_CTX):
        for p in planned:
            q = abs(p.qty)
            out[p.inst_id] = out.get(p.inst_id, ZERO) + (q if str(p.side).lower() == "buy" else -q)
    return {k: v for k, v in out.items() if v != ZERO}


def execute_demo_rebalance(
    broker: OkxDemoBroker,
    store: DemoExecutionStore,
    *,
    config: LitePortfolioConfig,
    market_snap: dict[str, Any],
    kill_switch_path: Path | None = None,
    main_bot_accounts_dir: Path | None = None,
    dry_run: bool = False,
    now_utc: datetime | None = None,
    max_stale_days: int = 2,
    virtual_targets_builder: Callable[
        [Decimal, dict[str, Decimal]], tuple[dict[str, dict[str, Decimal]], dict[str, str], list[str]]
    ]
    | None = None,
    no_buffer_insts: set[str] | frozenset[str] | None = None,
    adl_preview: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run preflight -> freshness -> Taipei daily loss -> stress/scale -> quantized -> reconciled Demo rebalance.

    2026-12-08 R1 B7: a dry run never records ADL bills (pure read projection); the would-be rows are handed
    to the builder through ``adl_preview["rows"]`` and added to the projected ownership instead. R1 B8: the
    builder may return a 4th element ``{"no_buffer_insts": ..., "short_cap": {...}}``: instruments a hard cap
    shrank skip the ordinary rebalance buffer, and an unavoidable short-cap breach blocks new short risk.

    ``virtual_targets_builder(equity, marks)`` (2026-12-03, independent strategy instances) supplies the
    per-strategy virtual targets instead of the all-in-one config; everything after it (stress gate,
    proportional scaling, quantiser, reconciler, latches) is unchanged.
    """
    assert_mode_authorized(broker.mode)
    broker.bind_store(store)
    if is_kill_switch_engaged(kill_switch_path):
        # 2026-12-07 Phase A (P0-2): the Kill-Switch used to raise here, which made the reconciler's
        # must_flatten dead code and left every position on. Now: reduce-only flatten of what this engine
        # owns (never foreign positions), no new risk, and stay flat until the user clears the switch.
        return _emergency_rebalance_result(
            broker, store, reason="kill_switch_engaged", kill_switch_path=kill_switch_path,
            engage_kill_switch=False, dry_run=dry_run,
        )
    if store.is_hard_latched():
        # 2026-12-08 Obs-R2-2: an already persisted (or fallback) hard latch flattens BEFORE freshness & preflight.
        held = store.peek_risk_state(None, disaster_daily_loss_pct=config.disaster_daily_loss_pct, now_utc=now_utc)
        return _emergency_rebalance_result(
            broker, store, reason="hard_daily_loss_latched", kill_switch_path=kill_switch_path,
            engage_kill_switch=False, dry_run=dry_run,
            extra={
                "taipei_day": held["taipei_day"],
                "day_baseline_equity_usdt": str(round(held["day_baseline_equity"], 2)),
                "hard_latched_before_freshness_gate": True,
            },
        )

    # P1-4 FIX: Refuse synthetic fallback or stale offline signals BEFORE touching Demo!
    fresh_ok, fresh_msg = check_market_signal_freshness(market_snap, now_utc=now_utc, max_stale_days=max_stale_days)
    if not fresh_ok:
        if not dry_run:  # R2-B2: a dry run writes nothing, not even the audit event
            store.log_event("error", "Demo 調倉遭行情來源／新鮮度門禁擋下", {"reason": fresh_msg})
        raise DemoBrokerError(fresh_msg)

    pf = preflight_demo_account(
        broker, config, store=store, main_bot_accounts_dir=main_bot_accounts_dir,
        sync_adjustments=not dry_run, dry_run=dry_run, cancel_resting=not dry_run, now_utc=now_utc,
    )
    order_extra_preview = {k: _dec(v, ZERO) for k, v in (pf.get("projected_owned_delta") or {}).items()} if dry_run else {}
    adl_rows_preview = list((pf.get("position_adjustments") or {}).get("applied_rows") or []) if dry_run else []
    if adl_preview is not None:
        adl_preview["rows"] = adl_rows_preview
    run_key = _next_run_key("dm")
    gate = DemoEntryRiskGate(
        store=store, config=config, kill_switch_path=kill_switch_path,
        dry_run=dry_run, now_utc=now_utc, run_key=run_key, ks_engager=_engage_shared_kill_switch_record,
    )

    def _emergency_from_gate(
        dec: Any, snap_pos: dict[str, Decimal] | None = None,
        pre_snapshot: AccountSnapshot | None = None, pre_seen: dict[str, Decimal] | None = None,
    ) -> dict[str, Any]:
        dry_owned = _project_dry_owned(store, adl_rows_preview, order_extra_preview) if dry_run else None
        em_reason = "kill_switch_engaged" if dec.kill_switch_engaged and not dec.hard_latched else "hard_daily_loss_latched"
        return _emergency_rebalance_result(
            broker, store, reason=em_reason, kill_switch_path=kill_switch_path,
            engage_kill_switch=bool(gate.newly_hard_latched) and not gate.kill_switch_engaged, dry_run=dry_run,
            owned_override=dry_owned, snap_positions=snap_pos if dry_run else None,
            pre_snapshot=pre_snapshot, pre_seen=pre_seen,
            extra={
                "dd_pct": str(round(dec.dd_pct, 4)) if dec.dd_pct is not None else "0",
                "taipei_day": dec.taipei_day,
                "day_baseline_equity_usdt": str(round(dec.day_baseline_equity, 2)),
                "latch_persist_failed": dec.latch_persist_failed,
            },
        )

    run_seen: dict[str, Decimal] = {}
    pf_pos = {str(p["inst_id"]): _dec(p.get("base_qty"), ZERO) for p in (pf.get("open_positions") or ()) if p.get("inst_id")}
    if not dry_run:
        record_seen_positions(run_seen, owned=store.get_owned_positions_qty(), positions=pf_pos)
    pf_known = bool(pf.get("equity_known", True))
    pf_eq = _dec(pf.get("equity_usdt_exact") or pf.get("equity_usdt"), ZERO) if pf_known else None
    pf_dec = gate.check(pf_eq, equity_known=pf_known, stage="preflight")
    if pf_dec.must_flatten:
        return _emergency_from_gate(pf_dec, pre_seen=run_seen)

    isolated: frozenset[str] = frozenset()
    if not pf["ready_to_trade"]:
        if not pf.get("isolatable_position_gap"):
            raise DemoBrokerError("OKX Demo 帳戶預檢未過：" + "；".join(pf["blockers"]))
        isolated = frozenset(pf["foreign_swaps"])
        if not dry_run:
            store.log_event(
                "error",
                f"偵測到無法解釋的永續倉差（{', '.join(sorted(isolated))}），已隔離該合約；其餘合約本次只減倉、不新增",
                {"kind": "position_gap_isolated", "isolated": sorted(isolated), "blockers": pf["blockers"]},
            )

    snap, pre_dec = gate.check_live(broker, stage="pre_reconcile")
    if not dry_run:
        record_seen_positions(run_seen, owned=store.get_owned_positions_qty(), positions=snap)
    bills = pf.get("all_fetched_funding_bills") or broker.get_funding_bills(limit=100, max_pages=3)
    new_bills = store.count_new_funding_bills(bills) if dry_run else store.sync_funding_bills(bills)
    risk_persist = {
        "taipei_day": pre_dec.taipei_day, "day_baseline_equity": pre_dec.day_baseline_equity,
        "dd_pct": pre_dec.dd_pct if pre_dec.dd_pct is not None else ZERO,
        "disaster_latched": pre_dec.soft_latched, "hard_latched": pre_dec.hard_latched,
        "newly_hard_latched": gate.newly_hard_latched,
    }
    if pre_dec.must_flatten:
        return _emergency_from_gate(pre_dec, snap_pos=snap.positions_qty, pre_snapshot=snap, pre_seen=run_seen)

    builder_notes: list[str] = []
    builder_extra: dict[str, Any] = {}
    if virtual_targets_builder is not None:
        built = virtual_targets_builder(snap.equity_usdt, dict(snap.mark_prices))
        forced_v, forced_modes, builder_notes = built[0], built[1], built[2]
        if len(built) > 3 and isinstance(built[3], dict):
            builder_extra = built[3]
        ev = evaluate_config_and_stress(
            config, market_snap, total_equity_usdt=snap.equity_usdt, forced_virtual_targets=forced_v
        )
        ev.exec_modes.update({k: v for k, v in forced_modes.items() if k in ev.exec_modes})
    else:
        ev = evaluate_config_and_stress(config, market_snap, total_equity_usdt=snap.equity_usdt)
    stress_scaled_factor: Decimal | None = None
    stress_reduce_only = False
    stress_reject_reasons: list[str] = []

    if not ev.approved:
        stress_reject_reasons = list(ev.reject_reasons)
        # P1-3 FIX: Try proportional scaling down so capital doesn't sleep 100% AND reductions ALWAYS proceed!
        scale_f, ev_scaled = _find_proportional_stress_scale(
            config,
            market_snap,
            total_equity_usdt=snap.equity_usdt,
            raw_virtual=ev.virtual_targets,
        )
        if scale_f is not None and ev_scaled is not None and not risk_persist["disaster_latched"]:
            stress_scaled_factor = scale_f
            ev = ev_scaled
            if virtual_targets_builder is not None:
                ev.exec_modes.update({k: v for k, v in forced_modes.items() if k in ev.exec_modes})
            if not dry_run:
                store.log_event(
                    "warn",
                    f"Demo 目標已自動等比例縮放至 {round(scale_f * HUNDRED, 1)}% 以符合可用保證金與壓測（同時放行全部減倉）",
                    {"orig_rejects": stress_reject_reasons, "scale": str(scale_f)},
                )
        else:
            # Even if scaling cannot pass, NEVER skip reconcile: proceed in strict reduce-only mode!
            stress_reduce_only = True
            if not dry_run:
                store.log_event(
                    "warn",
                    "Demo 壓測預檢未通過，已切為只減倉模式（放行合法減倉與平倉，攔截全部新增部位）",
                    {"reject_reasons": stress_reject_reasons},
                )

    specs = broker.load_instruments(list(ALL_10_SWAPS) + [f"{c}-USDT" for c in CARRY_3_COINS])
    targets: list[TargetAllocation] = []
    quant_notes: list[str] = []

    # 1. Carry paired legs quantized together with exact_notional_usdt (P2-1 FIX: zero double-flooring drift!)
    carry_v = ev.virtual_targets.get("carry_3_spot_swap", {})
    carry_coins = sorted(
        set(config.carry_coins)
        | {k[:-5] for k in carry_v if k.endswith("-USDT") and not k.endswith("-USDT-SWAP")}
    )
    for coin in carry_coins:
        sp_id = f"{coin}-USDT"
        sw_id = f"{coin}-USDT-SWAP"
        tgt_sp = abs(carry_v.get(sp_id, ZERO))
        if tgt_sp <= ZERO:
            continue
        tgt_sw = abs(carry_v.get(sw_id, ZERO)) if sw_id in carry_v else None
        sp_px = snap.mark_prices.get(sp_id, ZERO)
        sw_px = snap.mark_prices.get(sw_id, ZERO)
        if sp_id in specs and sw_id in specs and sp_px > ZERO and sw_px > ZERO:
            q_sp, q_sw, ok_p, reason = align_carry_pair_orders(
                specs[sp_id],
                specs[sw_id],
                target_notional_usdt=tgt_sp,
                spot_px=sp_px,
                swap_px=sw_px,
                target_swap_notional_usdt=tgt_sw,
            )
            if ok_p:
                targets.append(
                    TargetAllocation(sp_id, q_sp.exact_notional_usdt, "MAKER_CHASE", "carry_3_spot_swap", f"sz={q_sp.okx_sz}")
                )
                targets.append(
                    TargetAllocation(sw_id, -q_sw.exact_notional_usdt, "MAKER_CHASE", "carry_3_spot_swap", f"ct={q_sw.okx_sz}")
                )
            else:
                quant_notes.append(f"{coin} 套利跳過（{reason}）")

    # 2. Directional merged legs quantized down per SWAP instrument using exact_notional_usdt
    dir_net: dict[str, Decimal] = {}
    for sid in ("core_tsmom_1d", "donchian_ens_9", "xsmom_14d_stagger7"):
        for iid, val in ev.virtual_targets.get(sid, {}).items():
            dir_net[iid] = dir_net.get(iid, ZERO) + val
    for iid, net_val in sorted(dir_net.items()):
        if net_val == ZERO:
            continue
        if abs(net_val) < config.min_trade_usdt and snap.positions_qty.get(iid, ZERO) == ZERO:
            continue
        px = snap.mark_prices.get(iid, ZERO)
        if iid not in specs or px <= ZERO:
            continue
        q = quantize_single_order(specs[iid], abs(net_val) / px, px)
        if q.feasible:
            signed_n = q.exact_notional_usdt if net_val > ZERO else -q.exact_notional_usdt
            em = ev.exec_modes.get(iid, "TAKER")
            targets.append(TargetAllocation(iid, signed_n, em, "directional_3core", f"ct={q.okx_sz}"))
        else:
            quant_notes.append(f"{iid} 方向跳過（{q.reason}）")

    # B1 spec 2.1 (B05): evaluate cumulative drawdown against immutable baseline MDD using THIS run's live equity
    # BEFORE planning any new risk (never rely solely on the stale post-trade monitor snapshot).
    prev_health = store.kv_get(HEALTH_MONITOR_KV) or {}
    inst_snapshot = store.kv_get("strategy_instances_v1") or {}
    running_mults = [
        _dec((inst_snapshot.get(sid) or {}).get("multiplier"), D("1"))
        for sid in DIRECTIONAL_STRATEGY_IDS
        if isinstance(inst_snapshot, dict) and isinstance(inst_snapshot.get(sid), dict)
        and inst_snapshot[sid].get("state") == "running"
    ]
    eff_mult = max(running_mults) if running_mults else config.directional_multiplier
    hm_now = compute_health_status(
        store.kv_get("equity_curve_v1") or [],
        current_equity=snap.equity_usdt,
        existing_state=prev_health if isinstance(prev_health, dict) else None,
        multiplier=eff_mult,
        red_mdd_factor=config.health_red_mdd_factor,
        now_utc=now_utc,
        daily_history=store.kv_get(DAILY_EQUITY_KV) or [],
    )
    health_red_latched = bool(hm_now.get("red_latched", False))
    if not dry_run:
        ev_tuple = (
            (
                "error",
                f"調倉前即時檢測觸發分級監控紅燈煞車：{hm_now['reason']}",
                {"kind": "health_red_latched", "dd_pct": hm_now["current_dd_pct"], "red_line_pct": hm_now["red_line_pct"]},
            )
            if hm_now.get("newly_red_latched")
            else None
        )
        store.kv_set_and_bump_rev({HEALTH_MONITOR_KV: hm_now}, event=ev_tuple)
    if health_red_latched:
        gate.add_block_reason("health_red_latched")
    if stress_reduce_only:
        gate.add_block_reason("stress_reduce_only")
    if isolated:
        gate.add_block_reason("isolated_position_gap")
    block_inc = (
        config.pause_new_entries
        or risk_persist["disaster_latched"]
        or health_red_latched
        or stress_reduce_only
        or bool(isolated)
        or pre_dec.latch_persist_failed
        or pre_dec.equity_unknown
    )
    short_cap = dict(builder_extra.get("short_cap") or {})
    alt_short_cap_info = dict(builder_extra.get("alt_short_cap") or {})
    tail_restricted_insts = frozenset(
        str(s) for s in (builder_extra.get("tail_restricted_insts") or ()) if is_alt_swap(str(s))
    )
    cap_insts = frozenset(builder_extra.get("no_buffer_insts") or ())
    owned_for_rec = (
        _project_dry_owned(store, adl_rows_preview, order_extra_preview)
        if dry_run
        else store.get_owned_positions_qty()
    )

    # 2026-12-08 R2-B4: the 35% directional short cap is checked on what the engine HOLDS, not only on
    # today's targets. When price drift already pushed the held directional short book over the cap, every
    # instrument whose target is less short than its held short skips the ordinary rebalance buffer (the
    # legal reduction must trade) and no short may be added this run while the book is over the cap.
    short_cap_usdt = (
        snap.equity_usdt * (config.max_total_short_pct / HUNDRED) if config.max_total_short_pct > ZERO else ZERO
    )
    alt_short_cap_usdt = (
        snap.equity_usdt * (config.alt_short_single_coin_cap_pct / HUNDRED)
        if config.alt_short_single_coin_cap_pct > ZERO
        else ZERO
    )
    held_vis = engine_visible_positions(owned_for_rec, snap.positions_qty)
    held_short, held_dir = directional_short_book(held_vis, snap.mark_prices)
    held_over_cap = short_cap_usdt > ZERO and held_short > short_cap_usdt
    over_cap_insts: set[str] = set()
    alt_over_cap_insts: set[str] = set()
    blocked_short_insts: set[str] = set(tail_restricted_insts) | set(alt_short_cap_info.get("breach_insts") or ())
    tgt_dir: dict[str, Decimal] = {}
    for t in targets:
        if t.strategy_id == "directional_3core":
            tgt_dir[t.inst_id] = tgt_dir.get(t.inst_id, ZERO) + t.target_notional_usdt
    alt_short_candidates = {
        iid for iid, tgt_n in tgt_dir.items()
        if is_alt_swap(iid) and tgt_n < ZERO and tgt_n < held_dir.get(iid, ZERO)
    }
    live_check_tail_restrictions(
        broker,
        store,
        specs=specs,
        alt_short_candidates=alt_short_candidates,
        blocked_short_insts=blocked_short_insts,
        alt_short_cap_info=alt_short_cap_info,
        neg_funding_alert_pct=config.alt_short_neg_funding_alert_pct,
        dry_run=dry_run,
        err_types=(DemoBrokerError, OSError),
    )
    if held_over_cap or (alt_short_cap_usdt > ZERO):
        with localcontext(ACCOUNTING_CTX):
            for iid, cur_n in held_dir.items():
                if held_over_cap and cur_n < ZERO and iid not in isolated and tgt_dir.get(iid, ZERO) > cur_n:
                    over_cap_insts.add(iid)
                if alt_short_cap_usdt > ZERO and is_alt_swap(iid) and cur_n < -alt_short_cap_usdt:
                    blocked_short_insts.add(iid)
                    if iid not in isolated and tgt_dir.get(iid, ZERO) > cur_n:
                        alt_over_cap_insts.add(iid)
                        over_cap_insts.add(iid)
    if alt_over_cap_insts:
        alt_short_cap_info["held_over_cap_insts"] = sorted(alt_over_cap_insts)
        if not dry_run:
            store.log_event(
                "warn",
                f"實倉山寨單幣方向空頭超過上限 {config.alt_short_single_coin_cap_pct}%（{', '.join(sorted(alt_over_cap_insts))}），"
                "本次強制減倉（略過緩衝）並禁止新增空頭",
                {"kind": "alt_short_cap_held_over", "reduce_insts": sorted(alt_over_cap_insts), "run_key": run_key},
            )
    if held_over_cap:
        short_cap.update(
            {
                "cap_usdt": str(round(short_cap_usdt, 2)),
                "held_short_usdt_before": str(round(held_short, 2)),
                "held_over_cap": True,
                "over_cap_reduce_insts": sorted(over_cap_insts),
            }
        )
        if not dry_run:
            store.log_event(
                "warn",
                f"實倉方向性空頭 {round(held_short, 2)} U 已超過上限 {round(short_cap_usdt, 2)} U"
                f"（{config.max_total_short_pct}%），本次強制減倉（略過一般調倉緩衝）並禁止新增空頭",
                {"kind": "short_cap_held_over", "reduce_insts": sorted(over_cap_insts), "run_key": run_key},
            )
    rec_cfg = ReconcileConfig(
        run_key=run_key,
        buffer_pct=config.rebalance_buffer_pct,
        carry_buffer_pct=D("0.10"),
        min_trade_usdt=config.min_trade_usdt,
        soft_daily_loss_pct=config.disaster_daily_loss_pct,
        # 2026-12-07 Phase A (P0-2): the real hard line replaces the old 99% dummy; an emergency flatten
        # inside the reconciler only closes what this engine owns and skips isolated instruments.
        hard_daily_loss_pct=config.hard_daily_loss_pct,
        kill_switch_path=kill_switch_path,
        dry_run=dry_run,
        no_buffer_insts=frozenset(no_buffer_insts or ()) | cap_insts | frozenset(over_cap_insts),
        owned_qty=owned_for_rec,
        excluded_insts=isolated,
        defer_emergency_flatten=True,
        block_short_increase=bool(short_cap.get("breach_unavoidable")) or held_over_cap,
        blocked_short_insts=frozenset(blocked_short_insts),
    )
    rstate = RiskState(
        taipei_day=risk_persist["taipei_day"],
        day_baseline_equity=risk_persist["day_baseline_equity"],
        soft_latched=block_inc,
        hard_latched=False,
    )
    def _live_health_check(live_eq: Decimal) -> bool:
        """F05: re-evaluate cumulative drawdown on the exact snapshot reconcile_targets trades against."""
        nonlocal health_red_latched, hm_now
        hm_live = compute_health_status(
            store.kv_get("equity_curve_v1") or [],
            current_equity=live_eq,
            existing_state=hm_now,
            multiplier=eff_mult,
            red_mdd_factor=config.health_red_mdd_factor,
            now_utc=now_utc,
            daily_history=store.kv_get(DAILY_EQUITY_KV) or [],
        )
        latched = bool(hm_live.get("red_latched", False))
        if latched and not health_red_latched and not dry_run:
            store.kv_set_and_bump_rev(
                {HEALTH_MONITOR_KV: hm_live},
                event=(
                    "error",
                    f"送單前最新快照觸發分級監控紅燈煞車：{hm_live['reason']}",
                    {"kind": "health_red_latched", "dd_pct": hm_live["current_dd_pct"], "red_line_pct": hm_live["red_line_pct"]},
                ),
            )
        hm_now = hm_live
        if latched:
            health_red_latched = True
        return health_red_latched

    gate.health_check = _live_health_check
    outcome = reconcile_targets(
        broker, targets, config=rec_cfg, risk_state=rstate, health_check=_live_health_check, entry_gate=gate
    )
    for o in outcome.executed_orders:
        store.record_order(o)

    post_fl: dict[str, Any] | None = None
    if dry_run:
        snap_after = snap
    else:
        owned_post = store.get_owned_positions_qty()
        run_seen = advance_reconcile_seen(
            run_seen, owned_before=owned_for_rec, observed_snapshots=outcome.observed_snapshots,
            executed_orders=outcome.executed_orders, owned_after=owned_post,
        )
        snap_after, post_dec = gate.check_live(broker, stage="post_trade")
        record_seen_positions(run_seen, owned=owned_post, positions=snap_after)
        if post_dec.equity_unknown:
            outcome.equity_unknown = True
            outcome.alerts.append("EQUITY_UNKNOWN:post_trade")
        if post_dec.latch_persist_failed:
            outcome.latch_persist_failed = True
            outcome.alerts.append("LATCH_PERSIST_FAILED:post_trade")
        if post_dec.must_flatten or outcome.hard_latched or outcome.kill_switch_active:
            # Persisted fills now define ownership. A latch or an accepted order cannot prove flatness.
            reason = "hard_daily_loss_latched" if post_dec.hard_latched else "kill_switch_engaged"
            fl_audit: dict[str, Any] = {}
            post_fl = emergency_flatten_and_lock(
                broker, store, reason=reason, kill_switch_path=kill_switch_path, engage_kill_switch=False,
                excluded_insts=isolated, pre_snapshot=snap_after, pre_seen=run_seen, audit_out=fl_audit,
                extra={"dd_pct": str(round(post_dec.dd_pct, 4)) if post_dec.dd_pct is not None else "0",
                       "taipei_day": post_dec.taipei_day, "run_key": run_key},
            )
            snap_after = broker.get_snapshot()
            reverify_flatten_with_snapshot(post_fl, snap_after=snap_after, store=store, audit=fl_audit)

    eff_hard = bool(gate.hard_latched or outcome.hard_latched or (not dry_run and store.is_hard_latched()))
    eff_soft = bool(gate.soft_latched or eff_hard or (not dry_run and store.is_soft_latched()))
    eff_ks = bool(
        is_kill_switch_engaged(kill_switch_path)
        if not dry_run
        else (gate.kill_switch_engaged or outcome.kill_switch_active)
    )
    latch_pfail = bool(
        gate.latch_persist_failed or outcome.latch_persist_failed or (not dry_run and store.has_persist_failed_latch())
    )
    # R2-B4: verify the result on the positions, not on the plan: a real run measures the engine's positions
    # as OKX shows them after the trades, a dry run the projection of its planned orders; both against this
    # run's cap. Whatever kept the book over it (frozen legs, isolation, min trade, rejects) is reported.
    if dry_run:
        after_vis = project_planned_positions(held_vis, outcome.planned_orders)
        after_marks = dict(snap.mark_prices)
    else:
        after_vis = engine_visible_positions(store.get_owned_positions_qty(), snap_after.positions_qty)
        after_marks = {**snap.mark_prices, **{k: v for k, v in snap_after.mark_prices.items() if v > ZERO}}
    held_short_after, held_dir_after = directional_short_book(after_vis, after_marks)
    over_cap_after = short_cap_usdt > ZERO and held_short_after > short_cap_usdt
    alt_over_cap_after_insts = sorted(
        iid for iid, cur_n in held_dir_after.items()
        if alt_short_cap_usdt > ZERO and is_alt_swap(iid) and cur_n < -alt_short_cap_usdt
    )
    forced = cap_insts | frozenset(over_cap_insts) | frozenset(alt_over_cap_insts)
    failed_reduces = (
        []
        if dry_run
        else collect_incomplete_cap_reduces(
            outcome.planned_orders,
            outcome.executed_orders,
            forced=forced,
            specs=specs,
            after_marks=after_marks,
            fallback_marks=snap.mark_prices,
            quantize_fn=quantize_single_order,
        )
    )
    if alt_over_cap_after_insts:
        alt_short_cap_info["held_over_cap_after_insts"] = alt_over_cap_after_insts
        alt_short_cap_info["alt_short_cap_breach_unavoidable"] = True
        if not dry_run:
            store.log_event(
                "error",
                f"山寨單幣方向空頭上限 {config.alt_short_single_coin_cap_pct}% 交易後仍超限"
                f"（{', '.join(alt_over_cap_after_insts)}），已禁止新增空頭",
                {
                    "kind": "alt_short_cap_breach_unavoidable",
                    "cap_usdt": str(round(alt_short_cap_usdt, 2)),
                    "held_over_cap_after_insts": alt_over_cap_after_insts,
                    "failed_reduces": failed_reduces,
                },
            )
    if short_cap or over_cap_after or alt_over_cap_after_insts or failed_reduces:
        # R1 B8 & B12: never downgrade a real failed reduction or any post-trade breach to info.
        cap_skips = [k for k in outcome.skipped if k.split(":", 1)[0] in forced and not k.endswith(":within_buffer")]
        blocked_new_skips = [
            k for k in cap_skips
            if k.endswith((
                ":short_cap_blocked_increase",
                ":short_cap_blocked_reversal_open",
                ":soft_latched_blocked_increase",
                ":soft_latched_blocked_reversal_open",
            ))
        ]
        short_cap_blocked_only = [
            k for k in blocked_new_skips
            if k.endswith((":short_cap_blocked_increase", ":short_cap_blocked_reversal_open"))
        ]
        real_reduce_skips = [k for k in cap_skips if k not in blocked_new_skips]
        if short_cap_blocked_only:
            short_cap["blocked_new_shorts"] = short_cap_blocked_only
        if real_reduce_skips:
            short_cap["reduce_skipped"] = real_reduce_skips
        if failed_reduces:
            short_cap["failed_reduces"] = failed_reduces
        if alt_over_cap_after_insts:
            short_cap["alt_over_cap_after_insts"] = alt_over_cap_after_insts
        short_cap.setdefault("cap_usdt", str(round(short_cap_usdt, 2)))
        short_cap["held_short_usdt_after"] = str(round(held_short_after, 2))
        short_cap["held_over_cap_after"] = over_cap_after
        if (
            short_cap.get("breach_unavoidable")
            or real_reduce_skips
            or failed_reduces
            or over_cap_after
            or alt_over_cap_after_insts
        ):
            short_cap["short_cap_breach_unavoidable"] = True
            why = list(real_reduce_skips) + list(failed_reduces)
            if short_cap.get("breach_unavoidable"):
                why.append("frozen_legs_exceed_cap")
            if over_cap_after:
                why.append(f"held_short_after={round(held_short_after, 2)}>cap={round(short_cap_usdt, 2)}")
            if alt_over_cap_after_insts:
                why.append(f"alt_over_cap_after={','.join(alt_over_cap_after_insts)}")
            outcome.alerts.append("short_cap_breach_unavoidable:" + ",".join(why))
            if not dry_run:
                store.log_event(
                    "error",
                    f"空頭硬上限本次無法完全壓回（{', '.join(why)}），已禁止新增空頭",
                    {"kind": "short_cap_breach_unavoidable", **{k: v for k, v in short_cap.items() if k != "short_cap_breach_unavoidable"}},
                )
        elif short_cap_blocked_only and not dry_run:
            if short_cap.get("held_over_cap") or held_over_cap:
                msg = (
                    f"總空頭上限 {config.max_total_short_pct}% 已壓回（{round(held_short_after, 2)} U <= {round(short_cap_usdt, 2)} U），"
                    f"並擋下新增空頭（{', '.join(short_cap_blocked_only)}）"
                )
            else:
                msg = f"山寨空頭尾部防線／上限已擋下新增空頭（{', '.join(short_cap_blocked_only)}）"
            store.log_event("info", msg, {"kind": "short_cap_blocked_new", **short_cap})
    exec_rows = [
        {"cl_ord_id": o.cl_ord_id, "inst_id": o.inst_id, "side": o.side, "order_type": o.order_type,
         "filled_qty": str(o.filled_qty), "avg_px": str(o.avg_fill_px), "fee_usdt": str(o.fee_usdt),
         "state": o.state, "reason": o.reason}
        for o in outcome.executed_orders
    ]
    if post_fl is not None:
        exec_rows.extend(post_fl.get("executed_orders") or [])
    if post_fl is not None:
        final_ok, final_halted = False, True
        final_hr = post_fl["reason"]
        if post_fl.get("halt_reason"):
            final_hr += ":" + post_fl["halt_reason"]
    elif outcome.hard_latched or outcome.kill_switch_active:
        final_ok, final_halted = False, True
        final_hr = "hard_daily_loss_latched" if eff_hard else "kill_switch_engaged"
    elif latch_pfail:
        final_ok, final_halted = False, True
        final_hr = outcome.halt_reason or "risk_latch_persist_failed"
    else:
        final_ok, final_halted, final_hr = not outcome.halted, outcome.halted, outcome.halt_reason

    if not dry_run:  # R2-B2: a dry run leaves no event behind
        try:
            store.log_event(
                "error" if final_halted else "info",
                f"OKX Demo 實機調倉完成（規劃 {len(outcome.planned_orders)} 筆、送單 {len(exec_rows)} 筆）",
                {"run_key": run_key, "signal_source": market_snap.get("source"), "signal_as_of_utc": market_snap.get("as_of_utc"),
                 "stress_scaled_factor": str(stress_scaled_factor) if stress_scaled_factor else None,
                 "stress_reduce_only": stress_reduce_only, "disaster_latched": eff_soft, "hard_latched": eff_hard,
                 "kill_switch_engaged": eff_ks, "latch_persist_failed": latch_pfail,
                 "halted": final_halted, "halt_reason": final_hr, "equity_after": str(round(snap_after.equity_usdt, 2))},
            )
        except (OSError, sqlite3.Error):
            latch_pfail = True
            final_ok, final_halted = False, True
    res_out: dict[str, Any] = {
        "ok": final_ok, "dry_run": dry_run, "run_key": run_key,
        "signal_source": market_snap.get("source"), "signal_as_of_utc": market_snap.get("as_of_utc"),
        "taipei_day": risk_persist["taipei_day"], "day_baseline_equity_usdt": str(round(risk_persist["day_baseline_equity"], 2)),
        "disaster_latched": eff_soft, "stress_scaled_factor": str(stress_scaled_factor) if stress_scaled_factor else None,
        "stress_reduce_only": stress_reduce_only, "stress_reject_reasons": stress_reject_reasons,
        "halted": final_halted, "halt_reason": final_hr,
        "planned_orders": [
            {"inst_id": p.inst_id, "side": p.side, "qty": _fmt_dec(round(p.qty, 8)), "delta_usdt": str(round(p.delta_usdt, 2)),
             "exec_mode": p.exec_mode, "is_reduce": p.is_reduce, "strategy_id": p.strategy_id, "note": p.note}
            for p in outcome.planned_orders
        ],
        "executed_orders": exec_rows, "skipped": outcome.skipped, "quant_notes": builder_notes + quant_notes,
        "strategy_virtual_targets": {sid: {i: str(v) for i, v in legs.items() if v != ZERO} for sid, legs in ev.virtual_targets.items()},
        "mark_prices": {k: str(v) for k, v in snap.mark_prices.items()},
        "lot_steps": {i: _fmt_dec(s.lot_sz * s.ct_val if s.inst_type == "SWAP" else s.lot_sz) for i, s in specs.items()},
        "alerts": outcome.alerts, "new_funding_bills": new_bills, "equity_after_usdt": str(round(snap_after.equity_usdt, 2)),
        "hard_latched": eff_hard, "kill_switch_engaged": eff_ks, "latch_persist_failed": latch_pfail,
        "equity_unknown": bool(outcome.equity_unknown),
        "isolated_insts": sorted(isolated), "position_adjustments": pf.get("position_adjustments"),
        "short_cap": short_cap or None, "alt_short_cap": alt_short_cap_info or None,
        "health_red_latched": health_red_latched, "short_cap_breach_unavoidable": bool(short_cap.get("short_cap_breach_unavoidable")),
    }
    if post_fl is not None:
        res_out["emergency_flatten"] = post_fl
    return res_out


def _engage_shared_kill_switch(kill_switch_path: Path | None, reason: str) -> str:
    """Engage the shared CatOS Kill-Switch (user-only clear). Returns a short note; never raises."""
    return _engage_shared_kill_switch_record(kill_switch_path, reason)[0]


HARD_KS_PENDING_KV = "hard_ks_pending"
HARD_KS_RECORD_KV = "hard_ks_record_id"


def _note_hard_ks(store: DemoExecutionStore, note: str, record_id: str | None) -> None:
    if note in ("engaged", "already_engaged"):
        store.kv_set_many({"hard_ks_engaged": True, HARD_KS_PENDING_KV: False, HARD_KS_RECORD_KV: record_id})
    else:
        store.kv_set(HARD_KS_PENDING_KV, True)


def ensure_hard_kill_switch(store: DemoExecutionStore, kill_switch_path: Path | None, reason: str = "hard_daily_loss_latched") -> str:
    """2026-12-08 R1 B9: a persisted hard latch must reach the shared Kill-Switch whatever the engine holds.

    No-op unless ``hard_latched`` is set and the shared engage is not confirmed (``hard_ks_engaged``). A failed
    write leaves ``hard_ks_pending`` so every scheduler tick / account write-back retries. Never raises."""
    try:
        if not store.is_hard_latched() or bool(store.kv_get("hard_ks_engaged", False)):
            return "not_needed"
    except (OSError, sqlite3.Error, ValueError):
        return "store_unreadable"
    note, rid = _engage_shared_kill_switch_record(kill_switch_path, reason)
    _note_hard_ks(store, note, rid)
    try:
        store.log_event(
            "error" if note.startswith("engage_failed") or note == "no_kill_switch_path" else "warn",
            f"硬日損鎖存補寫共用總開關：{note}",
            {"kind": "hard_ks_ensure", "note": note, "record_id": rid},
        )
    except (OSError, sqlite3.Error):
        pass
    return note


def hard_latch_rearm_block(store: DemoExecutionStore, kill_switch_path: Path | None) -> str | None:
    """2026-12-08 R1 B9: why ``/demo/rearm`` must refuse a hard latch (None = allowed).

    The hard latch may only be re-armed after the shared Kill-Switch was really engaged for it and then
    cleared by the user (actor http/cli). A latch whose shared write never landed is written now and the
    re-arm refused; a missing engage record (e.g. a reset switch file) is engaged anew and refused."""
    if not store.is_hard_latched():
        return None
    from catos.kill_switch import CLEAR_ACTORS, KillSwitchError, read_records

    if not bool(store.kv_get("hard_ks_engaged", False)):
        note = ensure_hard_kill_switch(store, kill_switch_path)
        return f"hard_ks_pending:{note}"
    if kill_switch_path is None:
        return "no_kill_switch_path"
    try:
        records = read_records(kill_switch_path)
    except (KillSwitchError, OSError):
        return "kill_switch_unreadable"
    if records and records[-1]["action"] == "engage":
        return "kill_switch_engaged"
    rid = store.kv_get(HARD_KS_RECORD_KV)
    if rid:
        idx = next((i for i, r in enumerate(records) if r.get("record_id") == rid), None)
        cleared = idx is not None and any(
            r["action"] == "clear" and r["actor"] in CLEAR_ACTORS for r in records[idx + 1 :]
        )
    else:  # latched before record ids were kept: the last record must be a user clear
        cleared = bool(records) and records[-1]["action"] == "clear" and records[-1]["actor"] in CLEAR_ACTORS
    if cleared:
        return None
    # No provable engage -> clear sequence for this latch: engage it now; the user clears it, then re-arms.
    store.kv_set("hard_ks_engaged", False)
    note = ensure_hard_kill_switch(store, kill_switch_path)
    return f"hard_ks_unproven:{note}"


def emergency_flatten_and_lock(
    broker: OkxDemoBroker, store: DemoExecutionStore, *, reason: str,
    kill_switch_path: Path | None, engage_kill_switch: bool,
    excluded_insts: frozenset[str] = frozenset(), extra: dict[str, Any] | None = None,
    pre_snapshot: AccountSnapshot | None = None, pre_seen: dict[str, Decimal] | None = None,
    audit_out: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """P0-2 (2026-12-07): reduce-only market flatten of this engine's own positions (+ own open orders).

    Used for the Kill-Switch and the hard daily-loss line, from the daily run and from the 5-minute
    monitor. Foreign positions and orders are never touched (``flatten_demo_account``). With
    ``engage_kill_switch`` the shared switch is engaged first, so every other writer stops too.
    """
    assert_mode_authorized(broker.mode)
    broker.bind_store(store)
    # A hard-line latch engages the shared switch exactly once (also when the breach was first seen by a
    # dry run or a monitor tick); after the user clears the switch it is not re-engaged until re-armed.
    is_hard = reason.startswith("hard")
    try:
        already_ks_engaged = bool(store.kv_get("hard_ks_engaged", False))
    except (OSError, sqlite3.Error):
        already_ks_engaged = False
    if engage_kill_switch or (is_hard and not already_ks_engaged):
        ks_note, ks_rid = _engage_shared_kill_switch_record(kill_switch_path, reason)
        if is_hard:
            try:
                _note_hard_ks(store, ks_note, ks_rid)
            except (OSError, sqlite3.Error):
                pass
    else:
        ks_note = "not_requested"
    try:
        store.log_event(
            "error",
            f"組合引擎緊急只減倉全平啟動（{reason}）：只平本引擎歸屬部位，鎖定禁止新開倉直到使用者解除",
            {"kind": "emergency_flatten", "reason": reason, "kill_switch": ks_note, **(extra or {})},
        )
    except (OSError, sqlite3.Error):
        pass
    res = flatten_demo_account(
        broker, store, reason=reason, excluded_insts=excluded_insts,
        pre_snapshot=pre_snapshot, pre_seen=pre_seen, audit_out=audit_out,
    )
    res["kill_switch"] = ks_note
    res["reason"] = reason
    return res


def _project_dry_owned(
    store: DemoExecutionStore,
    adl_rows_preview: list[dict[str, Any]],
    order_extra_preview: dict[str, Decimal],
) -> dict[str, Decimal]:
    """Read-only ownership projection for dry runs: persisted owned + previewed ADL + resolved order fills."""
    owned = store.get_owned_positions_qty()
    with localcontext(ACCOUNTING_CTX):
        for row in adl_rows_preview:
            q = _dec(row.get("base_qty"), ZERO)
            iid = str(row.get("inst_id") or "")
            if q > ZERO and iid:
                owned[iid] = owned.get(iid, ZERO) + (q if str(row.get("side")) == "buy" else -q)
        for iid, q in order_extra_preview.items():
            owned[iid] = owned.get(iid, ZERO) + q
        return {k: v for k, v in owned.items() if v != ZERO}


def _emergency_rebalance_result(
    broker: OkxDemoBroker, store: DemoExecutionStore, *, reason: str,
    kill_switch_path: Path | None, engage_kill_switch: bool, dry_run: bool,
    owned_override: dict[str, Decimal] | None = None, snap_positions: dict[str, Decimal] | None = None,
    extra: dict[str, Any] | None = None, pre_snapshot: AccountSnapshot | None = None,
    pre_seen: dict[str, Decimal] | None = None,
) -> dict[str, Any]:
    """Rebalance-shaped result for a Kill-Switch / hard-line run (``ok`` False: no target was traded)."""
    owned = owned_override if owned_override is not None else store.get_owned_positions_qty()
    planned: list[dict[str, Any]] = []
    for iid, own_q in sorted(owned.items()):
        if snap_positions is not None:
            cur_q = snap_positions.get(iid, ZERO)
            same_sign = (cur_q > ZERO and own_q > ZERO) or (cur_q < ZERO and own_q < ZERO)
            if cur_q == ZERO or not same_sign:
                continue
            close_qty = min(abs(cur_q), abs(own_q))
            side = "sell" if cur_q > ZERO else "buy"
        else:
            close_qty = abs(own_q)
            side = "sell" if own_q > ZERO else "buy"
        if close_qty <= ZERO:
            continue
        planned.append({
            "inst_id": iid, "side": side, "qty": _fmt_dec(close_qty), "delta_usdt": "0",
            "exec_mode": "TAKER", "is_reduce": True, "strategy_id": "emergency_flatten", "note": reason,
        })
    persisted_hard = store.is_hard_latched()
    persisted_soft = store.is_soft_latched()
    ks_actual = is_kill_switch_engaged(kill_switch_path)
    base: dict[str, Any] = {
        "ok": False, "dry_run": dry_run, "halted": True, "halt_reason": reason,
        "kill_switch_engaged": bool(ks_actual or reason == "kill_switch_engaged"),
        "hard_latched": bool(persisted_hard or reason == "hard_daily_loss_latched"),
        "disaster_latched": bool(persisted_soft or persisted_hard or reason == "hard_daily_loss_latched"),
        "latch_persist_failed": bool(store.has_persist_failed_latch()),
        "planned_orders": planned, "executed_orders": [], "skipped": [],
        "strategy_virtual_targets": {}, "mark_prices": {}, "emergency_flatten": None,
        **(extra or {}),
    }
    if dry_run:
        return base
    fl = emergency_flatten_and_lock(
        broker, store, reason=reason, kill_switch_path=kill_switch_path,
        engage_kill_switch=engage_kill_switch, extra=extra, pre_snapshot=pre_snapshot, pre_seen=pre_seen,
    )
    base["emergency_flatten"] = fl
    base["executed_orders"] = fl.get("executed_orders") or []
    base["kill_switch_engaged"] = bool(is_kill_switch_engaged(kill_switch_path))
    base["hard_latched"] = bool(store.is_hard_latched() or reason == "hard_daily_loss_latched")
    base["disaster_latched"] = bool(store.is_soft_latched() or base["hard_latched"])
    base["latch_persist_failed"] = bool(base.get("latch_persist_failed") or store.has_persist_failed_latch())
    if fl.get("halt_reason"):
        base["halt_reason"] = f"{reason}:{fl['halt_reason']}"
    return base


def flatten_demo_account(
    broker: OkxDemoBroker, store: DemoExecutionStore, *, reason: str = "operator_demo_flatten",
    excluded_insts: frozenset[str] = frozenset(), pre_snapshot: AccountSnapshot | None = None,
    pre_seen: dict[str, Decimal] | None = None, audit_out: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Flatten ONLY positions & pending orders owned by this portfolio engine; NEVER touch foreign positions/orders.

    2026-12-22: never leaves a naked short. SWAP legs close first; spot is sold only beyond what still covers
    this engine's open SWAP short, counting own orders whose outcome is unknown at their full size. Anything
    left open gives ``ok`` False plus ``halt_reason`` ``flatten_incomplete:<insts>`` and ``hedge_spot_held``.
    """
    assert_mode_authorized(broker.mode)
    broker.bind_store(store)
    reconcile_unresolved_demo_orders(broker, store)

    pending = broker.get_pending_orders()
    canceled, unconfirmed_cancels, skipped_foreign_orders = 0, [], []
    for p in pending:
        iid, cid, oid = str(p.get("instId", "")), str(p.get("clOrdId", "")), str(p.get("ordId", ""))
        if iid and cid and store.owns_order(cid):
            c_res = broker.cancel_order(inst_id=iid, cl_ord_id=cid)
            if c_res.state in ("FILLED", "CANCELED", "REJECTED"):
                canceled += 1
            else:
                unconfirmed_cancels.append(f"{iid}:{cid}")
                store.record_order(c_res)
        elif iid:
            skipped_foreign_orders.append(f"{iid}:{cid or oid or 'foreign'}")
    unresolved = store.get_unresolved_orders()
    unresolved_sell_short: dict[str, Decimal] = {}
    with localcontext(ACCOUNTING_CTX):
        for item in (u for u in unresolved if u["side"].lower() == "sell"):
            sw = item["inst_id"].removesuffix("-SWAP") + "-SWAP"
            unresolved_sell_short[sw] = unresolved_sell_short.get(sw, ZERO) + _dec(item["requested_qty"], ZERO)
    open_short: dict[str, Decimal] = dict(unresolved_sell_short)

    snap = broker.get_snapshot()
    owned = store.get_owned_positions_qty()
    if hasattr(broker, "get_position_adjustment_bills") and any(
        iid.endswith("-SWAP") and snap.positions_qty.get(iid, ZERO) != own_q for iid, own_q in owned.items()
    ):
        try:
            sync_position_adjustments(broker, store, snap=snap, specs={}, record=True)
            owned = store.get_owned_positions_qty()
        except (DemoBrokerError, OSError):
            pass
    visible = engine_visible_positions(owned, snap.positions_qty)
    foreign = {s: snap.positions_qty[s] - qty for s, qty in visible.items()}
    persisted_prev = load_persisted_flatten_seen(store, owned)
    visible_before = dict(visible)
    for iid, (prev_q, _np) in persisted_prev.items():
        if abs(prev_q) > abs(visible_before.get(iid, ZERO)):
            visible_before[iid] = prev_q
    seen_this_run: set[str] = set(visible)
    confirmed_delta: dict[str, Decimal] = {}
    no_position_proven: set[str] = set()
    seen_this_run.update(record_seen_positions(visible_before, owned=owned, positions=pre_snapshot))
    seen_this_run.update(record_seen_positions(visible_before, owned=owned, positions=pre_seen))
    run_key, executed, skipped_foreign_positions, hedge_spot_held = _next_run_key("fl"), [], {}, {}
    report: dict[str, Any] = {
        "owned_before": {k: _fmt_dec(v) for k, v in owned.items()},
        "canceled_orders": canceled, "unconfirmed_cancels": unconfirmed_cancels,
        "unresolved_orders": [f"{u['inst_id']}:{u['cl_ord_id']}({u['state']})" for u in unresolved],
        "skipped_foreign_orders": skipped_foreign_orders,
        "skipped_foreign_positions": skipped_foreign_positions, "hedge_spot_held": hedge_spot_held,
    }
    syms = sorted(set(snap.positions_qty) | set(owned) | set(visible_before), key=lambda s: (0 if s.endswith("-SWAP") else 1, s))
    for sym in syms:
        cur_q, own_q, known_q = snap.positions_qty.get(sym, ZERO), owned.get(sym, ZERO), visible_before.get(sym, ZERO)
        if cur_q != ZERO and (own_q == ZERO or (cur_q > ZERO) != (own_q > ZERO)):
            skipped_foreign_positions[sym] = _fmt_dec(cur_q)
            continue
        if own_q == ZERO:
            continue
        if sym in excluded_insts:
            if sym.endswith("-SWAP") and (cur_q < ZERO or known_q < ZERO):
                open_short[sym] = open_short.get(sym, ZERO) + max(abs(visible.get(sym, ZERO)), abs(known_q))
            continue
        if sym.endswith("-SWAP"):
            close_qty = min(max(abs(cur_q), abs(known_q)), abs(own_q))
            side = "sell" if own_q > ZERO else "buy"
        else:
            avail_spot = cur_q
            if known_q > cur_q:
                q_avail = query_spot_available_qty(broker, sym)
                if q_avail > ZERO:
                    seen_this_run.update(record_seen_positions(visible_before, owned=owned, positions={sym: q_avail}))
                    avail_spot = max(cur_q, q_avail)
            close_qty = min(max(ZERO, avail_spot), abs(own_q))
            side = "sell"
        if close_qty <= ZERO:
            continue
        if not sym.endswith("-SWAP"):
            swap = f"{sym}-SWAP"
            if swap not in no_position_proven:
                ledger_short = max(ZERO, -store.get_owned_positions_qty().get(swap, ZERO)) + unresolved_sell_short.get(swap, ZERO)
                still_short = ZERO
                if visible.get(swap, ZERO) < ZERO or visible_before.get(swap, ZERO) < ZERO:
                    live_snap = broker.get_snapshot()
                    seen_this_run.update(
                        record_seen_positions(visible_before, owned=owned, positions=live_snap, confirmed_delta=confirmed_delta, foreign=foreign)
                    )
                    still_short = max(ZERO, foreign.get(swap, ZERO) - live_snap.positions_qty.get(swap, ZERO))
                open_short[swap] = max(open_short.get(swap, ZERO), ledger_short, still_short)
            safe_qty = hedge_safe_spot_sell_qty(close_qty, open_short.get(swap, ZERO))
            if safe_qty < close_qty:
                hedge_spot_held[sym] = _fmt_dec(close_qty - safe_qty)
            close_qty = safe_qty
            if close_qty <= ZERO:
                continue
        ords, halted, hr = _execute_maker_chase(
            broker, inst_id=sym, side=side, qty=close_qty, exec_mode="TAKER",
            reduce_only=sym.endswith("-SWAP"), run_key=run_key, leg_tag="dflat",
        )
        filled = net_filled_qty(ords)
        with localcontext(ACCOUNTING_CTX):
            confirmed_delta[sym] = confirmed_delta.get(sym, ZERO) + (filled if side == "buy" else -filled)
            if sym.endswith("-SWAP") and is_no_position_reduce_reject(ords):
                no_position_proven.add(sym)
                open_short.pop(sym, None)
            elif sym.endswith("-SWAP") and side == "buy":
                open_short[sym] = open_short.get(sym, ZERO) + max(ZERO, close_qty - filled)
        for o in ords:
            store.record_order(o)
            executed.append({
                "cl_ord_id": o.cl_ord_id, "inst_id": o.inst_id, "side": o.side,
                "filled_qty": str(o.filled_qty), "avg_px": str(o.avg_fill_px), "state": o.state, "reason": o.reason,
            })
        if halted:
            store.log_event("error", f"Demo 全平中途遇未知狀態停機：{hr}", {"reason": reason})
            return {"ok": False, "halt_reason": hr, **report, "executed_orders": executed}
    snap_after, rem_owned, stuck, halt_reason, needs_reconcile = finalize_flatten_remaining(
        broker, store, owned_before=owned, visible_before=visible_before, seen_this_run=seen_this_run,
        persisted_prev=persisted_prev, foreign=foreign, confirmed_delta=confirmed_delta,
        snap_after=broker.get_snapshot(), pre_equity_known=bool(getattr(snap, "equity_known", True)),
        hedge_spot_held=hedge_spot_held, unresolved_before=unresolved, no_position_proven=no_position_proven,
    )
    if audit_out is not None:
        audit_out.update(
            owned_before=owned, visible_before=visible_before, foreign=foreign, confirmed_delta=confirmed_delta,
            pre_equity_known=bool(getattr(snap, "equity_known", True)), unresolved_before=unresolved,
        )
    detail = {"reason": reason, "remaining_owned": rem_owned, "needs_reconcile": needs_reconcile, **report}
    if not stuck:
        store.log_event(
            "warn", f"已完成本組合引擎 OKX Demo 平倉（撤單 {canceled}、平倉 {len(executed)}、跳過外部倉位 {len(skipped_foreign_positions)}）", detail,
        )
    else:
        held = "、".join(f"{k} {v}" for k, v in sorted(hedge_spot_held.items()))
        title = (
            f"OKX Demo 平倉轉為待核對（{', '.join(stuck)}）：連續重試仍無法取得清空證據，已停止自動重試並維持鎖定"
            if needs_reconcile
            else f"OKX Demo 平倉未完成（{', '.join(stuck)}）" + (f"：現貨 {held} 保留，用來對沖還沒平掉的永續空單" if held else "")
        )
        store.log_event("error", title, {**detail, "kind": "flatten_needs_reconcile" if needs_reconcile else "flatten_incomplete"})
    return {
        "ok": not stuck, "needs_reconcile": needs_reconcile, "halt_reason": halt_reason, **report,
        "executed_orders": executed, "remaining_positions": rem_owned,
        "equity_after_usdt": str(round(snap_after.equity_usdt, 2)),
    }
