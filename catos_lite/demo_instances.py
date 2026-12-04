"""Independent strategy instances on the OKX Demo portfolio, plus the daily auto-rebalance scheduler.

2026-12-03 user decision: every strategy is its own instance. Pressing "啟用" once keeps it running
(rebalanced automatically on its own daily schedule) until the user presses "停止"; starting,
pausing or stopping one never changes another one's size.

How independence is kept on top of the net-merged single-writer engine:
  - Each instance is sized on its own (``alloc_pct`` of live account equity x its own ``multiplier``),
    never re-normalised against the others, so stopping one does not grow the rest.
  - running        -> fresh targets from the strategy's own signal.
  - paused         -> its last recorded share is frozen (qty kept, no new positions, no rebalancing).
  - stopped/keep   -> same as paused, shown as "部位留著" until the user flattens it.
  - stopped/flatten-> its share is zero, so the merged order book only removes this strategy's part.
  The merged per-strategy targets go through the unchanged stress gate / quantiser / reconciler
  (``execute_demo_rebalance(virtual_targets_builder=...)``); the account-level single-coin cap is
  applied by scaling only the running legs, so a frozen leg is never traded by the cap.

Per-strategy share and PnL are *virtual* (the strategy's target qty and the mark-to-market of that
qty); fees and funding are not split per strategy. The UI says so.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal, localcontext
from pathlib import Path
from typing import Any

from .config import (
    ACCOUNTING_CTX,
    DIRECTIONAL_STRATEGY_IDS,
    STRATEGY_IDS,
    STRATEGY_LABELS,
    LitePortfolioConfig,
)
from .okx_demo_broker import DemoBrokerError
from .risk import compute_virtual_and_net_targets

LOG = logging.getLogger(__name__)

D = Decimal
ZERO = D("0")
ONE = D("1")
HUNDRED = D("100")
TPE = timezone(timedelta(hours=8))

INSTANCE_KV = "strategy_instances_v1"
SCHEDULER_KV = "portfolio_scheduler_v1"
ACCOUNT_KV = "account_view_v1"
EQUITY_CURVE_KV = "account_equity_curve_v1"

STATES = ("running", "paused", "stopped")
STOP_MODES = ("flatten", "keep")
DAILY_RUN_HM = (8, 5)  # 1D UTC candles close 08:00 Taipei; run 5 minutes later
MAX_DAILY_ATTEMPTS = 4
RETRY_MINUTES = 15
MONITOR_SECONDS = 300
CURVE_MAX_POINTS = 2000
CURVE_MIN_GAP_S = 240
MIN_MULTIPLIER = D("0.10")
MAX_MULTIPLIER = D("3.00")

STRATEGY_META: dict[str, dict[str, Any]] = {
    "core_tsmom_1d": {
        "name": "BTC 日線多尺度動能",
        "summary": "只做 BTC，看多個天數的漲跌決定做多或做空",
        "coins": ["BTC"],
        "schedule": "每天 08:05（台北）",
        "kind": "directional",
    },
    "donchian_ens_9": {
        "name": "九幣日線唐奇安集成",
        "summary": "9 檔永續，突破通道就跟、跌回就出",
        "coins": ["BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "LINK", "AVAX", "BNB"],
        "schedule": "每天 08:05（台北）",
        "kind": "directional",
    },
    "xsmom_14d_stagger7": {
        "name": "十幣 14 日跨截面動能",
        "summary": "10 檔永續，買最強、空最弱，分 7 批輪動",
        "coins": ["BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "LINK", "AVAX", "BNB", "TRX"],
        "schedule": "每天 08:05（台北）",
        "kind": "directional",
    },
    "carry_3_spot_swap": {
        "name": "三幣資金費收租",
        "summary": "買現貨＋空等量永續，賺資金費（BTC／DOGE／LINK）",
        "coins": ["BTC", "DOGE", "LINK"],
        "schedule": "每天 08:05（台北）",
        "kind": "carry",
    },
}


def _now_utc() -> datetime:
    return datetime.now(UTC)


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _d(val: Any, default: Decimal = ZERO) -> Decimal:
    try:
        if val is None or val == "":
            return default
        return D(str(val))
    except (ArithmeticError, ValueError, TypeError):
        return default


def taipei_day(now_utc: datetime | None = None) -> str:
    return (now_utc or _now_utc()).astimezone(TPE).strftime("%Y-%m-%d")


def daily_run_at(day: str) -> datetime:
    y, m, d = (int(x) for x in day.split("-"))
    return datetime(y, m, d, DAILY_RUN_HM[0], DAILY_RUN_HM[1], tzinfo=TPE)


def next_daily_run(now_utc: datetime | None = None, *, last_run_day: str | None = None) -> datetime:
    now = (now_utc or _now_utc()).astimezone(TPE)
    today = now.strftime("%Y-%m-%d")
    at = daily_run_at(today)
    if now < at or last_run_day != today:
        return max(now, at)
    return at + timedelta(days=1)


# ---------------------------------------------------------------- instance records


def _default_alloc(config: LitePortfolioConfig, sid: str) -> Decimal:
    if sid == "carry_3_spot_swap":
        return D("10")
    weights = {k: max(ZERO, _d(v)) for k, v in config.directional_weights.items()}
    total = sum((weights.get(s, ZERO) for s in DIRECTIONAL_STRATEGY_IDS), ZERO)
    if total <= ZERO:
        return D("30")
    with localcontext(ACCOUNTING_CTX):
        return round(weights.get(sid, ZERO) / total * (HUNDRED - D("10")), 0)


def _blank_instance(config: LitePortfolioConfig, sid: str) -> dict[str, Any]:
    return {
        "strategy_id": sid,
        "state": "stopped",
        "stop_mode": "flatten",
        "pending_run": False,
        "alloc_pct": str(_default_alloc(config, sid)),
        "multiplier": str(config.directional_multiplier if sid != "carry_3_spot_swap" else ONE),
        "started_at": None,
        "stopped_at": None,
        "updated_at": None,
        "last_qty": {},
        "last_marks": {},
        "pnl_usdt": "0",
        "pnl_curve": [],
        "runs": [],
        "last_run": None,
    }


def default_instances(config: LitePortfolioConfig, owned_positions: dict[str, Decimal]) -> dict[str, dict[str, Any]]:
    """First load: directional strategies the old all-in-one config had enabled count as running when the
    engine already holds positions (the user had started the portfolio); carry stays off (no spot permission)."""
    started = any(v != ZERO for v in owned_positions.values())
    out: dict[str, dict[str, Any]] = {}
    now = _iso(_now_utc())
    for sid in STRATEGY_IDS:
        rec = _blank_instance(config, sid)
        if started and sid in DIRECTIONAL_STRATEGY_IDS and config.strategy_enabled.get(sid, True):
            rec["state"] = "running"
            rec["started_at"] = now
            rec["migrated_from_combined"] = True
        rec["updated_at"] = now
        out[sid] = rec
    return out


def load_instances(store: Any, config: LitePortfolioConfig) -> dict[str, dict[str, Any]]:
    raw = store.kv_get(INSTANCE_KV)
    if not isinstance(raw, dict) or not raw:
        inst = default_instances(config, store.get_owned_positions_qty())
        store.kv_set(INSTANCE_KV, inst)
        return inst
    for sid in STRATEGY_IDS:
        if sid not in raw:
            raw[sid] = _blank_instance(config, sid)
    return raw


def save_instances(store: Any, instances: dict[str, dict[str, Any]]) -> None:
    store.kv_set(INSTANCE_KV, instances)


def is_active(rec: dict[str, Any]) -> bool:
    """Instance still owns (or will own) a share: running, paused or stopped-keep with a share."""
    if rec.get("state") in ("running", "paused"):
        return True
    return rec.get("state") == "stopped" and rec.get("stop_mode") == "keep" and bool(rec.get("last_qty"))


def committed_alloc_pct(instances: dict[str, dict[str, Any]], *, exclude: str | None = None) -> Decimal:
    total = ZERO
    for sid, rec in instances.items():
        if sid == exclude:
            continue
        if rec.get("state") in ("running", "paused"):
            total += _d(rec.get("alloc_pct"))
    return total


def validate_params(
    instances: dict[str, dict[str, Any]], sid: str, alloc_pct: Decimal, multiplier: Decimal
) -> list[str]:
    errors: list[str] = []
    if sid not in STRATEGY_IDS:
        return [f"沒有這個策略：{sid}"]
    if alloc_pct <= ZERO or alloc_pct > HUNDRED:
        errors.append("資金占比要在 1% 到 100% 之間。")
    if sid == "carry_3_spot_swap" and alloc_pct > D("50"):
        errors.append("收租的現貨占比最多 50%（要留 USDT 扛保證金）。")
    if sid != "carry_3_spot_swap" and (multiplier < MIN_MULTIPLIER or multiplier > MAX_MULTIPLIER):
        errors.append(f"倍率要在 {MIN_MULTIPLIER}x 到 {MAX_MULTIPLIER}x 之間。")
    used = committed_alloc_pct(instances, exclude=sid)
    if used + alloc_pct > HUNDRED:
        errors.append(f"其他運行中的策略已用 {used}% 資金，加上這個 {alloc_pct}% 超過 100%。")
    return errors


def spot_permission_missing(store: Any) -> bool:
    """True when the latest spot order was rejected with 50124 and no spot order has filled since."""
    try:
        orders = store.get_history(limit=200).get("orders", [])
    except (OSError, sqlite3.Error, ValueError):
        return False
    for o in orders:  # newest first
        iid = str(o.get("inst_id", ""))
        if iid.endswith("-SWAP"):
            continue
        if str(o.get("state")) == "FILLED":
            return False
        if "50124" in str(o.get("reason", "")):
            return True
    return False


# ---------------------------------------------------------------- targets


def single_strategy_targets(
    config: LitePortfolioConfig,
    market: dict[str, Any],
    *,
    equity_usdt: Decimal,
    sid: str,
    alloc_pct: Decimal,
    multiplier: Decimal,
) -> tuple[dict[str, Decimal], dict[str, str]]:
    """This strategy's own targets, sized only by its own alloc and multiplier (no cross-strategy normalising)."""
    with localcontext(ACCOUNTING_CTX):
        only = {s: (s == sid) for s in STRATEGY_IDS}
        if sid == "carry_3_spot_swap":
            cfg = replace(
                config,
                carry_spot_pct=alloc_pct,
                reserve_pct=ZERO,
                strategy_enabled=only,
                directional_multiplier=ZERO,
            )
            virtual, _, modes, _, _ = compute_virtual_and_net_targets(cfg, market, total_equity_usdt=equity_usdt)
        else:
            sub_eq = equity_usdt * alloc_pct / HUNDRED
            cfg = replace(
                config,
                carry_spot_pct=ZERO,
                reserve_pct=ZERO,
                strategy_enabled=only,
                directional_weights={sid: ONE},
                directional_multiplier=multiplier,
                single_coin_dir_cap_pct=D("100000"),  # account-level cap is applied after merging
            )
            virtual, _, modes, _, _ = compute_virtual_and_net_targets(cfg, market, total_equity_usdt=sub_eq)
        legs = {k: v for k, v in virtual.get(sid, {}).items() if v != ZERO}
        return legs, {k: modes.get(k, "TAKER") for k in legs}


def frozen_targets(rec: dict[str, Any], marks: dict[str, Decimal]) -> tuple[dict[str, Decimal], list[str]]:
    out: dict[str, Decimal] = {}
    missing: list[str] = []
    with localcontext(ACCOUNTING_CTX):
        for inst, qty_s in (rec.get("last_qty") or {}).items():
            qty = _d(qty_s)
            if qty == ZERO:
                continue
            px = marks.get(inst, ZERO)
            if px <= ZERO:
                px = _d((rec.get("last_marks") or {}).get(inst))
            if px <= ZERO:
                missing.append(inst)
                continue
            out[inst] = round(qty * px, 2)
    return out, missing


def build_instance_targets(
    config: LitePortfolioConfig,
    market: dict[str, Any],
    *,
    equity_usdt: Decimal,
    marks: dict[str, Decimal],
    instances: dict[str, dict[str, Any]],
) -> tuple[dict[str, dict[str, Decimal]], dict[str, str], list[str]]:
    """Merged per-strategy virtual targets for the reconciler, honouring each instance's own state."""
    virtual: dict[str, dict[str, Decimal]] = {sid: {} for sid in STRATEGY_IDS}
    running: set[str] = set()
    modes: dict[str, str] = {}
    notes: list[str] = []
    with localcontext(ACCOUNTING_CTX):
        for sid in STRATEGY_IDS:
            rec = instances.get(sid) or {}
            state = rec.get("state", "stopped")
            if state == "running":
                legs, em = single_strategy_targets(
                    config,
                    market,
                    equity_usdt=equity_usdt,
                    sid=sid,
                    alloc_pct=_d(rec.get("alloc_pct")),
                    multiplier=_d(rec.get("multiplier"), ONE),
                )
                virtual[sid] = legs
                running.add(sid)
                for k, m in em.items():
                    prev = modes.get(k)
                    modes[k] = "TAKER" if (prev == "TAKER" or m == "TAKER") else m
            elif is_active(rec):
                legs, missing = frozen_targets(rec, marks)
                virtual[sid] = legs
                for k in legs:
                    modes.setdefault(k, "MAKER_CHASE" if sid in ("carry_3_spot_swap", "xsmom_14d_stagger7") else "TAKER")
                if missing:
                    notes.append(f"{STRATEGY_LABELS.get(sid, sid)} 缺少 {','.join(missing)} 價格，凍結部位暫按 0 計")
            # stopped + flatten (or nothing held): zero share

        # Account-level single-coin directional cap: only scale the running legs, never a frozen one.
        coin_cap = equity_usdt * (config.single_coin_dir_cap_pct / HUNDRED)
        if coin_cap > ZERO:
            syms = sorted({s for sid in DIRECTIONAL_STRATEGY_IDS for s in virtual[sid]})
            for sym in syms:
                run_sum = sum((virtual[sid].get(sym, ZERO) for sid in DIRECTIONAL_STRATEGY_IDS if sid in running), ZERO)
                frozen_sum = sum(
                    (virtual[sid].get(sym, ZERO) for sid in DIRECTIONAL_STRATEGY_IDS if sid not in running), ZERO
                )
                net = run_sum + frozen_sum
                if abs(net) <= coin_cap or run_sum == ZERO:
                    continue
                sign = ONE if net > ZERO else -ONE
                k = (sign * coin_cap - frozen_sum) / run_sum
                k = max(ZERO, min(ONE, k))
                for sid in DIRECTIONAL_STRATEGY_IDS:
                    if sid in running and sym in virtual[sid]:
                        virtual[sid][sym] = round(virtual[sid][sym] * k, 2)
                notes.append(f"{sym.replace('-USDT-SWAP', '')} 單幣上限 {config.single_coin_dir_cap_pct}% 已壓帽")
        virtual = {sid: {k: v for k, v in legs.items() if v != ZERO} for sid, legs in virtual.items()}
    return virtual, modes, notes


# ---------------------------------------------------------------- PnL bookkeeping


def accrue_marks(instances: dict[str, dict[str, Any]], marks: dict[str, Decimal], now_utc: datetime | None = None) -> None:
    """Mark each strategy's virtual share to market since the last marks it saw."""
    now = now_utc or _now_utc()
    ts = _iso(now)
    with localcontext(ACCOUNTING_CTX):
        for rec in instances.values():
            last_qty = rec.get("last_qty") or {}
            last_marks = dict(rec.get("last_marks") or {})
            if not last_qty:
                continue
            inc = ZERO
            for inst, qty_s in last_qty.items():
                px = marks.get(inst, ZERO)
                if px <= ZERO:
                    continue
                prev = _d(last_marks.get(inst))
                if prev > ZERO:
                    inc += _d(qty_s) * (px - prev)
                last_marks[inst] = str(px)
            rec["last_marks"] = last_marks
            pnl = _d(rec.get("pnl_usdt")) + inc
            rec["pnl_usdt"] = str(round(pnl, 4))
            curve = list(rec.get("pnl_curve") or [])
            if curve:
                try:
                    last_ts = datetime.strptime(curve[-1][0], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
                except (ValueError, IndexError, TypeError):
                    last_ts = None
                if last_ts is not None and (now - last_ts).total_seconds() < CURVE_MIN_GAP_S:
                    curve[-1] = [ts, str(round(pnl, 2))]
                else:
                    curve.append([ts, str(round(pnl, 2))])
            else:
                curve.append([ts, str(round(pnl, 2))])
            rec["pnl_curve"] = curve[-CURVE_MAX_POINTS:]


def record_run(
    instances: dict[str, dict[str, Any]],
    result: dict[str, Any],
    marks: dict[str, Decimal],
    *,
    trigger: str,
    now_utc: datetime | None = None,
    owned_qty: dict[str, Decimal] | None = None,
) -> None:
    """After a real (non-dry) run: store each strategy's new share, and clear finished flatten requests.

    Shares must keep summing to what the engine actually holds (``owned_qty``: net base qty from its
    own fills). Rule, per instrument (see ``_shares_after_run``):

    - A frozen share (paused, stopped-keep) never moves: its qty and marks stay exactly as they were.
      Exception: a stress-scaled run (``stress_scaled_factor``) scales every leg, frozen ones included,
      and really trades them, so in that run a frozen strategy is re-targeted like a running one.
    - A running strategy takes its new target, plus a slice of the residual
      ``owned - fixed frozen shares - targets`` (lot rounding, a buffer-skipped trade, a rejected,
      blocked or partly filled order). The residual is split by how far each target moved from the
      previous share, i.e. by the change the run tried to make, so a strategy that asked for nothing
      keeps its share when another one's order is rejected. With no change asked it is split by the
      size of the targets, then of the previous shares; no share moves by more than the residual.
    - An order whose final outcome is still open (UNKNOWN, SUBMITTING, LIVE, PARTIAL) leaves that
      instrument at the targets until the reconciler settles it. Maker-chase rows are folded per
      client order id first, so a LIVE post-only that was cancelled and chased counts as settled.

    Without ``owned_qty`` only instruments with no fill and no open outcome are re-split, against the
    running strategies' previous shares. Found 2026-12-04 by the production pause/resume walk: the old
    rule re-targeted every running share at the new equity although nothing traded, so pausing or
    resuming one strategy drifted the others away from the OKX position.
    """
    now = now_utc or _now_utc()
    ts = _iso(now)
    ok = bool(result.get("ok"))
    vt = result.get("strategy_virtual_targets") or {}
    planned = result.get("planned_orders") or []
    executed = result.get("executed_orders") or []
    with localcontext(ACCOUNTING_CTX):
        if ok:
            new_shares = _shares_after_run(
                instances, vt, marks, executed, owned_qty, stressed=result.get("stress_scaled_factor") is not None
            )
        for sid, rec in instances.items():
            touched = rec.get("state") == "running" or rec.get("pending_run") or is_active(rec)
            if not touched:
                continue
            if ok:
                if sid in new_shares:
                    legs = new_shares[sid]
                    rec["last_qty"] = {inst: str(q) for inst, q in legs.items()}
                    old_marks = rec.get("last_marks") or {}
                    new_marks: dict[str, str] = {}
                    for inst in legs:
                        if marks.get(inst, ZERO) > ZERO:
                            new_marks[inst] = str(marks[inst])
                        elif old_marks.get(inst):
                            new_marks[inst] = old_marks[inst]
                    rec["last_marks"] = new_marks
                if rec.get("pending_run"):
                    rec["pending_run"] = False
            n_planned = sum(1 for p in planned if p.get("strategy_id") in (sid, "directional_3core"))
            rec["last_run"] = {
                "ts": ts,
                "trigger": trigger,
                "ok": ok,
                "halt_reason": result.get("halt_reason"),
                "planned": n_planned,
                "executed": len(executed),
                "rejected": sum(1 for o in executed if o.get("state") in ("REJECTED", "UNKNOWN")),
                "stress_scaled_factor": result.get("stress_scaled_factor"),
                "stress_reduce_only": result.get("stress_reduce_only"),
            }
            runs = list(rec.get("runs") or [])
            runs.append(rec["last_run"])
            rec["runs"] = runs[-60:]


OPEN_ORDER_STATES = ("UNKNOWN", "SUBMITTING", "LIVE", "PARTIAL", "PARTIALLY_FILLED")


def _final_orders(executed: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One row per order: the reconciler appends a maker-chase post-only again after its cancel."""
    last: dict[Any, dict[str, Any]] = {}
    for i, o in enumerate(executed):
        last[o.get("cl_ord_id") or ("#", i)] = o
    return list(last.values())


def _traded_instruments(executed: list[dict[str, Any]]) -> set[str]:
    """Instruments whose position may have changed in this run (any fill, or an outcome not yet known)."""
    out: set[str] = set()
    for o in _final_orders(executed):
        inst = o.get("inst_id")
        if not inst:
            continue
        if _d(o.get("filled_qty")) != ZERO or o.get("state") in OPEN_ORDER_STATES:
            out.add(inst)
    return out


def _split_residual(shares: dict[str, Decimal], weights: dict[str, Decimal], residual: Decimal) -> None:
    """Add ``residual`` to ``shares`` in proportion to ``weights`` (all >= 0, sum > 0); exact sum kept."""
    total = sum(weights.values(), ZERO)
    order = sorted(weights)
    given = ZERO
    for i, sid in enumerate(order):
        part = residual - given if i == len(order) - 1 else round(residual * weights[sid] / total, 10)
        shares[sid] = shares.get(sid, ZERO) + part
        given += part


def _shares_after_run(
    instances: dict[str, dict[str, Any]],
    vt: dict[str, dict[str, Any]],
    marks: dict[str, Decimal],
    executed: list[dict[str, Any]],
    owned_qty: dict[str, Decimal] | None = None,
    *,
    stressed: bool = False,
) -> dict[str, dict[str, Decimal]]:
    """New share (base qty) of every re-targeted or flattening strategy after a successful run.

    Frozen strategies (paused, stopped-keep) are left out, except in a stress-scaled run. See record_run.
    """
    movers: list[str] = []  # strategies whose share follows this run's targets
    stress_frozen: set[str] = set()
    flattening: list[str] = []
    fixed: list[str] = []
    for sid, rec in instances.items():
        if rec.get("state") == "running":
            movers.append(sid)
        elif stressed and is_active(rec):
            movers.append(sid)
            stress_frozen.add(sid)
        elif is_active(rec):
            fixed.append(sid)
        elif rec.get("pending_run"):
            flattening.append(sid)
    targets: dict[str, dict[str, Decimal]] = {}
    for sid in movers:
        legs: dict[str, Decimal] = {}
        for inst, notional_s in (vt.get(sid) or {}).items():
            px = marks.get(inst, ZERO)
            if px <= ZERO:
                continue
            legs[inst] = round(_d(notional_s) / px, 10)
        targets[sid] = legs
    prev = {sid: {k: _d(v) for k, v in ((instances[sid].get("last_qty") or {}).items())} for sid in movers}
    fixed_sum: dict[str, Decimal] = {}
    for sid in fixed:
        for inst, q in (instances[sid].get("last_qty") or {}).items():
            fixed_sum[inst] = fixed_sum.get(inst, ZERO) + _d(q)

    final = _final_orders(executed)
    traded = _traded_instruments(executed)
    open_insts = {o.get("inst_id") for o in final if o.get("state") in OPEN_ORDER_STATES}
    insts = {inst for sid in movers for inst in targets[sid]} | {inst for sid in movers for inst in prev[sid]}
    if owned_qty is not None:
        insts |= {inst for inst, q in owned_qty.items() if _d(q) != ZERO}
    for inst in sorted(insts):
        if marks.get(inst, ZERO) <= ZERO:
            # no price this run: nothing could be re-targeted, every share stays as it was
            for sid in movers:
                if inst in prev[sid]:
                    targets[sid][inst] = prev[sid][inst]
            continue
        if inst in open_insts:
            continue
        # a frozen leg is re-targeted by a stress-scaled run only where that run really traded
        pinned = [sid for sid in stress_frozen if inst not in traded]
        for sid in pinned:
            if inst in prev[sid]:
                targets[sid][inst] = prev[sid][inst]
            else:
                targets[sid].pop(inst, None)
        live = [sid for sid in movers if sid not in pinned]
        pinned_sum = sum((prev[sid].get(inst, ZERO) for sid in pinned), ZERO)
        if owned_qty is not None:
            held = _d(owned_qty.get(inst)) - fixed_sum.get(inst, ZERO) - pinned_sum
        elif inst in traded:
            continue
        else:
            held = sum((prev[sid].get(inst, ZERO) for sid in live), ZERO)
        shares = {sid: targets[sid].get(inst, ZERO) for sid in live}
        residual = held - sum(shares.values(), ZERO)
        if residual == ZERO:
            continue
        weights = {sid: abs(shares[sid] - prev[sid].get(inst, ZERO)) for sid in live}
        weights = {sid: w for sid, w in weights.items() if w != ZERO}
        if not weights:
            weights = {sid: abs(q) for sid, q in shares.items() if q != ZERO}
        if not weights:
            weights = {sid: abs(prev[sid][inst]) for sid in live if prev[sid].get(inst, ZERO) != ZERO}
        if not weights:
            continue  # nobody re-targeted holds or wants it: left for the stop/flatten path and the operator
        _split_residual(shares, weights, residual)
        for sid in live:
            targets[sid][inst] = shares[sid]
    out = {sid: {k: v for k, v in legs.items() if v != ZERO} for sid, legs in targets.items()}
    for sid in flattening:
        out[sid] = {}
    return out


def record_failure(instances: dict[str, dict[str, Any]], message: str, *, trigger: str, now_utc: datetime | None = None) -> None:
    ts = _iso(now_utc or _now_utc())
    for rec in instances.values():
        if rec.get("state") == "running" or rec.get("pending_run"):
            rec["last_run"] = {"ts": ts, "trigger": trigger, "ok": False, "error": message[:300]}
            runs = list(rec.get("runs") or [])
            runs.append(rec["last_run"])
            rec["runs"] = runs[-60:]


# ---------------------------------------------------------------- account view (read-only private GETs)


def fetch_account_view(broker: Any) -> dict[str, Any]:
    """Equity, margin, positions, pending orders, algo orders and marks for the dashboard (GET only)."""
    with localcontext(ACCOUNTING_CTX):
        bal_rows = broker._request("GET", "/api/v5/account/balance")
        top = bal_rows[0] if bal_rows else {}
        usdt = next((d for d in (top.get("details") or []) if d.get("ccy") == "USDT"), {})
        raw_pos = broker.get_raw_positions()
        pending = broker.get_pending_orders()
        try:
            algos = broker.get_pending_algo_orders()
        except (DemoBrokerError, OSError):
            algos = []
        marks: dict[str, Decimal] = {}
        for itype in ("SWAP", "SPOT"):
            try:
                rows = broker._request("GET", "/api/v5/market/tickers", params={"instType": itype})
            except (DemoBrokerError, OSError):
                continue
            for tr in rows:
                px = _d(tr.get("last"))
                if px > ZERO:
                    marks[str(tr.get("instId", ""))] = px
        positions: list[dict[str, Any]] = []
        for p in raw_pos:
            iid = str(p.get("instId", ""))
            pos = _d(p.get("pos"))
            if not iid or pos == ZERO:
                continue
            try:
                ct_val = broker.get_spec(iid).ct_val
            except (DemoBrokerError, OSError):
                ct_val = ONE
            mark = _d(p.get("markPx")) or marks.get(iid, ZERO)
            positions.append(
                {
                    "inst_id": iid,
                    "contracts": str(pos),
                    "qty": str(pos * ct_val),
                    "avg_px": str(_d(p.get("avgPx"))),
                    "mark_px": str(mark),
                    "notional_usdt": str(round(abs(_d(p.get("notionalUsd"))) or abs(pos * ct_val * mark), 2)),
                    "upl_usdt": str(round(_d(p.get("upl")), 4)),
                    "upl_ratio": str(_d(p.get("uplRatio"))),
                    "imr_usdt": str(round(_d(p.get("imr")) or _d(p.get("margin")), 4)),
                    "liq_px": str(_d(p.get("liqPx"))),
                    "lever": str(p.get("lever", "")),
                    "mgn_mode": str(p.get("mgnMode", "")),
                }
            )
        spot: list[dict[str, Any]] = []
        for d in top.get("details") or []:
            ccy = str(d.get("ccy", ""))
            if ccy in ("", "USDT"):
                continue
            eq_usd = _d(d.get("eqUsd"))
            if eq_usd < ONE:
                continue
            spot.append({"ccy": ccy, "qty": str(_d(d.get("cashBal"))), "eq_usd": str(round(eq_usd, 2))})
        orders = [
            {
                "inst_id": str(o.get("instId", "")),
                "side": str(o.get("side", "")),
                "ord_type": str(o.get("ordType", "")),
                "sz": str(o.get("sz", "")),
                "px": str(o.get("px", "")),
                "filled": str(o.get("accFillSz", "")),
                "cl_ord_id": str(o.get("clOrdId", "")),
                "c_time": str(o.get("cTime", "")),
            }
            for o in pending
        ]
        algo_rows = [
            {
                "inst_id": str(a.get("instId", "")),
                "ord_type": str(a.get("ordType", "")),
                "side": str(a.get("side", "")),
                "trigger_px": str(a.get("slTriggerPx") or a.get("triggerPx") or a.get("tpTriggerPx") or ""),
                "sz": str(a.get("sz", "")),
                "close_fraction": str(a.get("closeFraction", "")),
                "algo_cl_ord_id": str(a.get("algoClOrdId", "")),
            }
            for a in algos
        ]
        total_eq = _d(top.get("totalEq"))
        imr = _d(top.get("imr"))
        return {
            "ts": _iso(_now_utc()),
            "equity_usdt": str(round(total_eq, 2)),
            "avail_usdt": str(round(_d(usdt.get("availBal")) or _d(usdt.get("availEq")), 2)),
            "imr_usdt": str(round(imr, 2)),
            "mmr_usdt": str(round(_d(top.get("mmr")), 2)),
            "upl_usdt": str(round(_d(top.get("upl")), 2)),
            "mgn_ratio": str(_d(top.get("mgnRatio"))),
            "margin_usage_pct": str(round(imr / total_eq * HUNDRED, 2)) if total_eq > ZERO else "0",
            "positions": positions,
            "spot": spot,
            "pending_orders": orders,
            "algo_orders": algo_rows,
            "marks": {k: str(v) for k, v in marks.items() if k.endswith("-SWAP") or k.count("-") == 1},
        }


def append_equity_point(store: Any, equity_usdt: str, now_utc: datetime | None = None) -> None:
    now = now_utc or _now_utc()
    curve = list(store.kv_get(EQUITY_CURVE_KV, []) or [])
    point = [_iso(now), equity_usdt]
    if curve:
        try:
            last_ts = datetime.strptime(curve[-1][0], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
            if (now - last_ts).total_seconds() < CURVE_MIN_GAP_S:
                curve[-1] = point
            else:
                curve.append(point)
        except (ValueError, IndexError, TypeError):
            curve.append(point)
    else:
        curve.append(point)
    store.kv_set(EQUITY_CURVE_KV, curve[-CURVE_MAX_POINTS:])


def attribute_positions(
    account: dict[str, Any] | None, instances: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    """Split each account position into the strategies' virtual shares plus whatever is left over."""
    if not account:
        return []
    out: list[dict[str, Any]] = []
    with localcontext(ACCOUNTING_CTX):
        held = {p["inst_id"]: p for p in account.get("positions", [])}
        for sp in account.get("spot", []):
            held.setdefault(f"{sp['ccy']}-USDT", {"inst_id": f"{sp['ccy']}-USDT", "qty": sp["qty"], "spot": True})
        insts = set(held)
        for rec in instances.values():
            insts |= {k for k, v in (rec.get("last_qty") or {}).items() if _d(v) != ZERO}
        for inst in sorted(insts):
            pos = held.get(inst)
            total_qty = _d(pos.get("qty")) if pos else ZERO
            shares = []
            share_sum = ZERO
            for sid, rec in instances.items():
                q = _d((rec.get("last_qty") or {}).get(inst))
                if q != ZERO:
                    shares.append({"strategy_id": sid, "qty": str(q)})
                    share_sum += q
            other = total_qty - share_sum
            out.append(
                {
                    "inst_id": inst,
                    "qty": str(total_qty),
                    "position": pos,
                    "shares": shares,
                    "other_qty": str(round(other, 10)),
                }
            )
    return out


# ---------------------------------------------------------------- scheduler


class PortfolioScheduler:
    """One daemon thread: daily auto-rebalance for running instances + 5-minute read-only account monitor.

    A file lock in the work dir keeps two server processes from both trading the same book.
    """

    def __init__(
        self,
        *,
        work_dir: Path,
        get_store: Callable[[], Any],
        get_instances: Callable[[], dict[str, dict[str, Any]]],
        run_rebalance: Callable[[str], dict[str, Any]],
        refresh_account: Callable[[], dict[str, Any]],
        notify: Callable[[str, str], Any] | None = None,
        tick_seconds: float = 30.0,
    ) -> None:
        self.work_dir = work_dir
        self.get_store = get_store
        self.get_instances = get_instances
        self.run_rebalance = run_rebalance
        self.refresh_account = refresh_account
        self.notify = notify
        self.tick_seconds = tick_seconds
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock_handle: Any = None
        self.owner = False
        self.last_tick_error: str | None = None

    # --- process guard
    def _acquire_lock(self) -> bool:
        self.work_dir.mkdir(parents=True, exist_ok=True)
        path = self.work_dir / "scheduler.lock"
        handle = path.open("a+b")
        try:
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            try:
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except ImportError:  # pragma: no cover - non-Windows
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        self._lock_handle = handle
        return True

    def start(self) -> bool:
        if self._thread is not None:
            return self.owner
        self.owner = self._acquire_lock()
        if not self.owner:
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="catos-portfolio-scheduler", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            if self._thread.is_alive():
                # Still mid-rebalance: keep the file lock so another process cannot start a second writer.
                return
            self._thread = None
        self._release_lock()

    def _release_lock(self) -> None:
        handle, self._lock_handle = self._lock_handle, None
        self.owner = False
        if handle is None:
            return
        try:
            handle.seek(0)
            try:
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            except ImportError:  # pragma: no cover - non-Windows
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            handle.close()

    # --- state
    def state(self) -> dict[str, Any]:
        st = self.get_store().kv_get(SCHEDULER_KV, {}) or {}
        st.setdefault("attempts", 0)
        return st

    def _save(self, st: dict[str, Any]) -> None:
        self.get_store().kv_set(SCHEDULER_KV, st)

    def _notify(self, title: str, body: str) -> None:
        if self.notify is None:
            return
        try:
            self.notify(title, body)
        except Exception:
            LOG.exception("portfolio scheduler notify failed")

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
                self.last_tick_error = None
            except Exception as exc:  # never let the thread die
                self.last_tick_error = f"{type(exc).__name__}: {exc}"
                LOG.exception("portfolio scheduler tick failed")
            self._stop.wait(self.tick_seconds)

    def tick(self, now_utc: datetime | None = None) -> str | None:
        """One scheduler step. Returns what it did (for tests)."""
        now = now_utc or _now_utc()
        instances = self.get_instances()
        st = self.state()
        did: str | None = None

        any_running = any(r.get("state") == "running" for r in instances.values())
        pending_run = any(r.get("pending_run") for r in instances.values())
        any_active = any(is_active(r) for r in instances.values()) or pending_run
        today = taipei_day(now)

        if st.get("attempts_day") != today:
            st["attempts_day"] = today
            st["attempts"] = 0
            st.pop("next_retry_at", None)

        retry_ok = True
        if st.get("next_retry_at"):
            try:
                retry_ok = now >= datetime.strptime(st["next_retry_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
            except ValueError:
                retry_ok = True

        due_daily = any_running and st.get("last_auto_run_day") != today and now >= daily_run_at(today)
        due = (due_daily or pending_run) and retry_ok and int(st.get("attempts", 0)) < MAX_DAILY_ATTEMPTS
        if due:
            trigger = "daily" if due_daily else "pending_retry"
            st["attempts"] = int(st.get("attempts", 0)) + 1
            st["last_attempt_at"] = _iso(now)
            self._save(st)
            try:
                res = self.run_rebalance(trigger)
                ok = bool(res.get("ok"))
                st = self.state()
                st["last_result"] = {
                    "ts": _iso(now),
                    "trigger": trigger,
                    "ok": ok,
                    "planned": len(res.get("planned_orders") or []),
                    "executed": len(res.get("executed_orders") or []),
                    "halt_reason": res.get("halt_reason"),
                }
                if ok:
                    if due_daily:
                        st["last_auto_run_day"] = today
                    st["attempts"] = 0
                    st.pop("next_retry_at", None)
                    st.pop("error", None)
                    rejected = [o for o in (res.get("executed_orders") or []) if o.get("state") in ("REJECTED", "UNKNOWN")]
                    if rejected:
                        self._notify(
                            "CatOS 模擬盤：自動調倉有單被拒",
                            f"{len(rejected)} 筆被拒或結果不明，打開 CatOS 總覽看原因。",
                        )
                else:
                    st["error"] = f"調倉中途停下：{res.get('halt_reason') or '未知'}"
                    st["next_retry_at"] = _iso(now + timedelta(minutes=RETRY_MINUTES))
                    self._notify("CatOS 模擬盤：自動調倉中途停下", st["error"])
                did = f"rebalance:{trigger}:{'ok' if ok else 'halted'}"
            except Exception as exc:
                LOG.warning("portfolio auto rebalance failed", exc_info=True)
                st = self.state()
                msg = str(exc) or type(exc).__name__
                st["error"] = msg[:500]
                st["last_result"] = {"ts": _iso(now), "trigger": trigger, "ok": False, "error": msg[:500]}
                st["next_retry_at"] = _iso(now + timedelta(minutes=RETRY_MINUTES))
                left = MAX_DAILY_ATTEMPTS - int(st.get("attempts", 0))
                self._notify(
                    "CatOS 模擬盤：自動調倉失敗",
                    f"{msg[:300]}（今天還會再試 {max(0, left)} 次）" if left > 0 else f"{msg[:300]}（今天不再重試，等你處理）",
                )
                did = f"rebalance:{trigger}:error"
            self._save(st)
            return did

        last_mon = st.get("last_monitor_at")
        mon_due = True
        if last_mon:
            try:
                mon_due = (now - datetime.strptime(last_mon, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)).total_seconds() >= MONITOR_SECONDS
            except ValueError:
                mon_due = True
        if any_active and mon_due:
            st["last_monitor_at"] = _iso(now)
            self._save(st)
            try:
                self.refresh_account()
                st = self.state()
                st.pop("monitor_error", None)
                did = "monitor:ok"
            except Exception as exc:
                LOG.warning("portfolio account monitor failed", exc_info=True)
                st = self.state()
                st["monitor_error"] = (str(exc) or type(exc).__name__)[:300]
                did = "monitor:error"
            self._save(st)
        return did

    def public_status(self, instances: dict[str, dict[str, Any]], now_utc: datetime | None = None) -> dict[str, Any]:
        now = now_utc or _now_utc()
        st = self.state()
        any_running = any(r.get("state") == "running" for r in instances.values())
        nxt = next_daily_run(now, last_run_day=st.get("last_auto_run_day")) if any_running else None
        if st.get("next_retry_at") and any_running and st.get("last_auto_run_day") != taipei_day(now):
            nxt_s = st["next_retry_at"]
        else:
            nxt_s = _iso(nxt) if nxt else None
        return {
            "enabled": self.owner,
            "thread_alive": bool(self._thread and self._thread.is_alive()),
            "daily_run_time_taipei": f"{DAILY_RUN_HM[0]:02d}:{DAILY_RUN_HM[1]:02d}",
            "next_run_at": nxt_s,
            "last_auto_run_day": st.get("last_auto_run_day"),
            "last_result": st.get("last_result"),
            "error": st.get("error"),
            "attempts_today": st.get("attempts", 0) if st.get("attempts_day") == taipei_day(now) else 0,
            "max_attempts": MAX_DAILY_ATTEMPTS,
            "last_monitor_at": st.get("last_monitor_at"),
            "monitor_error": st.get("monitor_error"),
            "tick_error": self.last_tick_error,
        }


def sleep_ms(ms: int) -> None:  # pragma: no cover - small helper for manual scripts
    time.sleep(ms / 1000)
