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

import json
import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from decimal import ROUND_DOWN, ROUND_HALF_EVEN, Decimal, localcontext
from pathlib import Path
from typing import Any

from .config import (
    ACCOUNTING_CTX,
    DIRECTIONAL_STRATEGY_IDS,
    STRATEGY_IDS,
    STRATEGY_LABELS,
    LitePortfolioConfig,
)
from .ledger import DAY_MS
from .okx_demo_broker import (
    DemoBrokerError,
    emergency_flatten_and_lock,
    execute_demo_rebalance,
)
from .process_lock import SCHEDULER_LOCK_NAME, SingleInstanceLock
from .risk import (
    apply_total_short_cap,
    compute_virtual_and_net_targets,
    directional_short_total,
)
from .tail_guard import (
    apply_alt_short_cap,
    directional_alt_short_qty,
    is_alt_swap,
    latest_closed_4h_boundary_ms,
)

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
# 2026-12-07 Phase A (P0-1): the 7-tranche XSMOM book survives across days (it used to be re-seeded
# from today's rank on every run). Keyed by the signal bar (market ``day_ms``) so same-day retries,
# manual runs and previews never advance a slot twice.
XSMOM_KV = "xsmom_tranches_v1"
# 2026-12-07 Phase B (P1-4): the standalone scheduler process writes its own heartbeat/status here (never
# mixed into strategy_instances_v1), and the web process queues "run now" requests for it here.
DAEMON_STATUS_KV = "portfolio_daemon_status_v1"
RUN_REQUEST_KV = "portfolio_run_request_v1"
XSMOM_TRANCHES = 7
EMERGENCY_RETRY_S = 60
EMERGENCY_RENOTIFY_S = 1800  # an unfinished emergency flatten retries every minute but re-notifies every 30 min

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


def default_instances(
    config: LitePortfolioConfig,
    owned_positions: dict[str, Decimal],
    *,
    stamp_now: bool = True,
) -> dict[str, dict[str, Any]]:
    """First load: directional strategies the old all-in-one config had enabled count as running when the
    engine already holds positions (the user had started the portfolio); carry stays off (no spot permission)."""
    started = any(v != ZERO for v in owned_positions.values())
    out: dict[str, dict[str, Any]] = {}
    now = _iso(_now_utc()) if stamp_now else None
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


def peek_instances(store: Any, config: LitePortfolioConfig) -> dict[str, dict[str, Any]]:
    """Read-only twin of ``load_instances`` (2026-12-07 Phase B): never writes, so lock-free readers
    (``GET /instances``, the scheduler's due check) cannot race a writer's read-modify-write."""
    raw = store.kv_get(INSTANCE_KV)
    if not isinstance(raw, dict) or not raw:
        return default_instances(config, store.get_owned_positions_qty(), stamp_now=False)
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


def is_flattening(rec: dict[str, Any]) -> bool:
    """Stopped with mode='flatten' while still needing a run or still holding a leftover share."""
    return rec.get("state") == "stopped" and rec.get("stop_mode") == "flatten" and (
        bool(rec.get("pending_run")) or bool(rec.get("last_qty"))
    )


def flattening_instruments(instances: dict[str, dict[str, Any]]) -> frozenset[str]:
    """Instruments currently held by any stopped-flatten strategy (bypass rebalance buffer so exits trade)."""
    out: set[str] = set()
    for rec in instances.values():
        if rec.get("state") == "stopped" and rec.get("stop_mode") == "flatten":
            for inst, q in (rec.get("last_qty") or {}).items():
                if _d(q) != ZERO:
                    out.add(inst)
    return frozenset(out)


def clear_flattened_shares(instances: dict[str, dict[str, Any]], owned_qty: dict[str, Decimal]) -> bool:
    """Remove per-strategy shares for instruments that are now flat in the engine ledger (e.g. after /demo/flatten)."""
    return bool(sync_shares_after_flatten(instances, owned_qty=owned_qty)["changed"])


def sync_shares_after_flatten(
    instances: dict[str, dict[str, Any]],
    *,
    owned_qty: dict[str, Decimal],
    executed_orders: list[dict[str, Any]] | None = None,
    lot_steps: dict[str, Decimal] | None = None,
) -> dict[str, Any]:
    """Synchronize EVERY strategy's shares (including paused/stopped-keep) after a full or partial flatten.

    - Instruments whose owned ledger qty is now 0 (and have no open/unknown flatten order) are cleared.
    - Instruments partially flattened reduce matching-side holders pro rata by confirmed filled qty
      (preserving whole lots via largest remainder when applicable, never flipping signs, never assuming
      unconfirmed/UNKNOWN orders filled).
    - Returns ``{"changed": bool, "aligned": bool, "mismatches": {inst: {"share_sum", "owned"}}}``.
    """
    changed = False
    eps = D("1e-12")
    with localcontext(ACCOUNTING_CTX):
        final_ords = _final_orders(executed_orders or [])
        filled_by_inst_side: dict[tuple[str, str], Decimal] = {}
        open_insts: set[str] = set()
        for o in final_ords:
            iid = str(o.get("inst_id") or "")
            side = str(o.get("side") or "").lower()
            if not iid:
                continue
            if str(o.get("state") or "") in OPEN_ORDER_STATES:
                open_insts.add(iid)
            fq = _d(o.get("filled_qty"))
            if fq > ZERO and side in ("buy", "sell"):
                filled_by_inst_side[(iid, side)] = filled_by_inst_side.get((iid, side), ZERO) + fq

        # 1. Clear instruments that are completely flat in owned ledger and have no open/unknown orders
        for rec in instances.values():
            last_qty = dict(rec.get("last_qty") or {})
            last_marks = dict(rec.get("last_marks") or {})
            removed = [inst for inst in last_qty if abs(_d(owned_qty.get(inst))) <= eps and inst not in open_insts]
            if removed:
                for inst in removed:
                    last_qty.pop(inst, None)
                    last_marks.pop(inst, None)
                rec["last_qty"] = last_qty
                rec["last_marks"] = last_marks
                changed = True

        # 2. Pro-rata reduce shares for partial confirmed fills (buy reduces shorts, sell reduces longs)
        for (inst, side), fill_qty in sorted(filled_by_inst_side.items()):
            if fill_qty <= ZERO or (abs(_d(owned_qty.get(inst))) <= eps and inst not in open_insts):
                continue
            holders = {
                sid: _d((rec.get("last_qty") or {}).get(inst))
                for sid, rec in instances.items()
                if (side == "buy" and _d((rec.get("last_qty") or {}).get(inst)) < ZERO)
                or (side == "sell" and _d((rec.get("last_qty") or {}).get(inst)) > ZERO)
            }
            total = sum((abs(v) for v in holders.values()), ZERO)
            take = min(fill_qty, total)
            if take <= ZERO or total <= ZERO:
                continue
            cuts: dict[str, Decimal] = {}
            lot = (lot_steps or {}).get(inst, ZERO)
            whole = lot > ZERO and all((abs(v) / lot) == (abs(v) / lot).to_integral_value() for v in holders.values())
            if whole and (take / lot) == (take / lot).to_integral_value():
                units = int(take / lot)
                ideal = {sid: D(units) * abs(v) / total for sid, v in holders.items()}
                base = {sid: int(x.to_integral_value(rounding=ROUND_DOWN)) for sid, x in ideal.items()}
                left = units - sum(base.values())
                for sid in sorted(holders, key=lambda k: (-(ideal[k] - base[k]), k)):
                    if left <= 0:
                        break
                    if (base[sid] + 1) * lot <= abs(holders[sid]):
                        base[sid] += 1
                        left -= 1
                cuts = {sid: D(n) * lot for sid, n in base.items()}
            else:
                order = sorted(holders)
                given = ZERO
                for i, sid in enumerate(order):
                    part = take - given if i == len(order) - 1 else round(take * abs(holders[sid]) / total, 10)
                    cuts[sid] = min(part, abs(holders[sid]))
                    given += cuts[sid]
            for sid, cut in cuts.items():
                if cut <= ZERO:
                    continue
                rec = instances[sid]
                cur = holders[sid]
                new = cur + cut if cur < ZERO else cur - cut
                last_qty = dict(rec.get("last_qty") or {})
                if abs(new) <= eps:
                    last_qty.pop(inst, None)
                    marks = dict(rec.get("last_marks") or {})
                    marks.pop(inst, None)
                    rec["last_marks"] = marks
                else:
                    last_qty[inst] = str(new)
                rec["last_qty"] = last_qty
                changed = True

        # 3. Update stopped-flatten pending_run only when truly empty and no open orders remain
        for rec in instances.values():
            last_qty = rec.get("last_qty") or {}
            if (
                rec.get("state") == "stopped"
                and rec.get("stop_mode") == "flatten"
                and not last_qty
                and rec.get("pending_run")
                and not open_insts
            ):
                rec["pending_run"] = False
                changed = True

        # 4. Verify sum(shares) == owned_qty across every instrument
        all_insts = set(owned_qty.keys())
        for rec in instances.values():
            all_insts |= set((rec.get("last_qty") or {}).keys())
        mismatches: dict[str, dict[str, str]] = {}
        for inst in sorted(all_insts):
            s_sum = sum((_d((rec.get("last_qty") or {}).get(inst)) for rec in instances.values()), ZERO)
            own = _d(owned_qty.get(inst))
            if abs(s_sum - own) > D("1e-9"):
                mismatches[inst] = {"share_sum": str(s_sum), "owned": str(own)}
        return {"changed": changed, "aligned": len(mismatches) == 0, "mismatches": mismatches}


def persist_flatten_share_sync(
    store: Any,
    instances: dict[str, dict[str, Any]],
    *,
    owned_qty: dict[str, Decimal],
    executed_orders: list[dict[str, Any]] | None = None,
    lot_steps: dict[str, Decimal] | None = None,
    applied_adjustment_ids: list[str] | None = None,
    always_save_instances: bool = False,
    mismatch_title: str = "全平後策略份額與歸屬帳本未完全對齊，保留差異供人工覆核",
    broker: Any = None,
) -> dict[str, Any]:
    """Single shared commit path for post-flatten share sync & ``share_sync_mismatch`` clearing.

    Applies any newly reconciled-but-unsplit ADL adjustments first, then clears ``share_sync_mismatch``
    (to ``{}``) ONLY when ``sync_res["aligned"]`` is True; otherwise persists the non-empty mismatch map
    alongside ``instances`` so new exposure stays blocked.
    """
    all_adj_ids = list(applied_adjustment_ids or ())
    eff_lots = dict(lot_steps or {})
    if hasattr(store, "get_external_adjustments"):
        pending_rows = [
            r for r in store.get_external_adjustments(pending_shares_only=True)
            if str(r.get("bill_id") or "") not in set(all_adj_ids)
        ]
        if pending_rows:
            if broker is not None:
                for inst in {str(a["inst_id"]) for a in pending_rows}:
                    if inst not in eff_lots:
                        try:
                            spec = broker.get_spec(inst)
                            eff_lots[inst] = spec.lot_sz * spec.ct_val if spec.inst_type == "SWAP" else spec.lot_sz
                        except (DemoBrokerError, OSError, AttributeError):
                            continue
            all_adj_ids.extend(apply_position_adjustments(instances, pending_rows, eff_lots or None))
    sync_res = sync_shares_after_flatten(
        instances,
        owned_qty=owned_qty,
        executed_orders=executed_orders,
        lot_steps=eff_lots or None,
    )
    mismatch_val: dict[str, Any] = {} if sync_res["aligned"] else sync_res["mismatches"]
    had_mismatch = bool(store.kv_get("share_sync_mismatch"))
    if all_adj_ids:
        store.kv_set_marking_adjustments(INSTANCE_KV, instances, all_adj_ids)
        if not sync_res["aligned"] or had_mismatch:
            store.kv_set("share_sync_mismatch", mismatch_val)
    elif always_save_instances or sync_res["changed"] or not sync_res["aligned"] or had_mismatch:
        store.kv_set_many({INSTANCE_KV: instances, "share_sync_mismatch": mismatch_val})
    if not sync_res["aligned"]:
        try:
            store.log_event(
                "error",
                mismatch_title,
                {"kind": "share_sync_mismatch", "mismatches": sync_res["mismatches"]},
            )
        except (OSError, sqlite3.Error):
            pass
    return sync_res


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
    xsmom_prev_tranches: list[dict[str, Decimal]] | None = None,
    xsmom_out: dict[str, Any] | None = None,
) -> tuple[dict[str, Decimal], dict[str, str]]:
    """This strategy's own targets, sized only by its own alloc and multiplier (no cross-strategy normalising).

    For ``xsmom_14d_stagger7`` the previous 7 tranches are fed in and the new ones are handed back in
    ``xsmom_out["new_tranches"]`` (nothing is persisted here; see ``build_instance_targets``).
    """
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
                max_total_short_pct=D("100000"),  # account-level short cap too
                alt_short_single_coin_cap_pct=D("100000"),  # account-level alt short cap too
            )
            virtual, _, modes, new_tranches, _ = compute_virtual_and_net_targets(
                cfg,
                market,
                total_equity_usdt=sub_eq,
                prev_xsmom_tranches=xsmom_prev_tranches if sid == "xsmom_14d_stagger7" else None,
            )
            if xsmom_out is not None and sid == "xsmom_14d_stagger7":
                xsmom_out["new_tranches"] = new_tranches
        legs = {k: v for k, v in virtual.get(sid, {}).items() if v != ZERO}
        return legs, {k: modes.get(k, "TAKER") for k in legs}


def _tranches_from_json(raw: Any) -> list[dict[str, Decimal]] | None:
    if not isinstance(raw, list) or len(raw) != XSMOM_TRANCHES:
        return None
    out: list[dict[str, Decimal]] = []
    for tr in raw:
        if not isinstance(tr, dict):
            return None
        out.append({str(k): _d(v) for k, v in tr.items()})
    return out


def _tranches_to_json(tranches: list[dict[str, Decimal]] | None) -> list[dict[str, str]] | None:
    if tranches is None:
        return None
    return [{k: str(v) for k, v in tr.items()} for tr in tranches]


def resolve_xsmom_prev_tranches(state: dict[str, Any] | None, market: dict[str, Any]) -> list[dict[str, Decimal]] | None:
    """Tranches to feed for this market's signal bar (P0-1, 2026-12-07).

    - same signal bar as the saved state -> the tranches from BEFORE that bar's advance, so a retry,
      a manual run or a preview recomputes exactly the same book and never advances a slot twice;
    - a newer signal bar within 7 days -> the saved tranches (one slot is replaced by the new rank);
    - no state, unreadable state, or a gap of 7+ days -> None (cold start: all 7 seeded with today's rank).
    """
    if not isinstance(state, dict):
        return None
    saved = _tranches_from_json(state.get("tranches"))
    if saved is None:
        return None
    day_ms = market.get("day_ms")
    st_day = state.get("signal_day_ms")
    if day_ms is None or st_day is None:
        return saved
    day_ms, st_day = int(day_ms), int(st_day)
    if day_ms == st_day:
        return _tranches_from_json(state.get("base_tranches"))
    if day_ms < st_day:
        return saved  # an older snapshot (e.g. a stale preview) never rewinds the book
    if (day_ms - st_day) // DAY_MS >= XSMOM_TRANCHES:
        return None
    return saved


def _xsmom_state_is_older(new_state: dict[str, Any], saved: Any) -> bool:
    """True when ``new_state`` comes from an older signal bar than the saved book (never rewind it)."""
    if not isinstance(saved, dict):
        return False
    new_day, saved_day = new_state.get("signal_day_ms"), saved.get("signal_day_ms")
    if new_day is None or saved_day is None:
        return False
    return int(new_day) < int(saved_day)


def stale_signal_reason(state: Any, market: dict[str, Any]) -> str | None:
    """2026-12-08 R1 B6: the market snapshot is older than the signal bar the XSMOM book already traded on.

    Trading such a snapshot would re-target today's positions from yesterday's ranks, so every order path
    refuses it (``stale_xsmom_market_snapshot``) and previews flag it; nothing is computed into orders."""
    if not isinstance(state, dict):
        return None
    saved, day_ms = state.get("signal_day_ms"), market.get("day_ms")
    if saved is None or day_ms is None:
        return None
    try:
        return "stale_xsmom_market_snapshot" if int(day_ms) < int(saved) else None
    except (TypeError, ValueError):
        return None


def next_xsmom_state(
    market: dict[str, Any],
    prev_tranches: list[dict[str, Decimal]] | None,
    new_tranches: list[dict[str, Decimal]],
    *,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    now = now_utc or _now_utc()
    return {
        "signal_day_ms": int(market["day_ms"]) if market.get("day_ms") is not None else None,
        "signal_as_of_utc": market.get("as_of_utc"),
        "day_slot": int(market.get("day_slot", 0)),
        "base_tranches": _tranches_to_json(prev_tranches),
        "tranches": _tranches_to_json(new_tranches),
        "taipei_day": taipei_day(now),
        "updated_at": _iso(now),
    }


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
            # Keep full Decimal precision so round-tripping notional/px -> floor_to_step never drops a frozen lot.
            out[inst] = qty * px
    return out, missing


def build_instance_targets(
    config: LitePortfolioConfig,
    market: dict[str, Any],
    *,
    equity_usdt: Decimal,
    marks: dict[str, Decimal],
    instances: dict[str, dict[str, Any]],
    xsmom_state: dict[str, Any] | None = None,
    xsmom_out: dict[str, Any] | None = None,
    cap_out: dict[str, Any] | None = None,
    tail_restricted_insts: frozenset[str] = frozenset(),
) -> tuple[dict[str, dict[str, Decimal]], dict[str, str], list[str]]:
    """Merged per-strategy virtual targets for the reconciler, honouring each instance's own state.

    ``cap_out`` (2026-12-08 R1 B8) receives ``no_buffer_insts`` (every instrument a hard account cap shrank:
    the reduction must really trade, so the ordinary rebalance buffer may not swallow it) and ``short_cap``
    (cap, merged short total after capping, and ``breach_unavoidable`` when frozen legs alone exceed it).

    ``xsmom_state`` is the persisted 7-tranche book (``XSMOM_KV``); when XSMOM runs, the next state is
    put in ``xsmom_out["state"]`` for the caller to persist after a real (non-dry) run. Nothing is
    written here, so dry runs and previews cannot advance the book.
    """
    virtual: dict[str, dict[str, Decimal]] = {sid: {} for sid in STRATEGY_IDS}
    running: set[str] = set()
    modes: dict[str, str] = {}
    notes: list[str] = []
    capped: set[str] = set()
    with localcontext(ACCOUNTING_CTX):
        for sid in STRATEGY_IDS:
            rec = instances.get(sid) or {}
            state = rec.get("state", "stopped")
            if state == "running":
                tranche_io: dict[str, Any] = {}
                prev_tr = resolve_xsmom_prev_tranches(xsmom_state, market) if sid == "xsmom_14d_stagger7" else None
                legs, em = single_strategy_targets(
                    config,
                    market,
                    equity_usdt=equity_usdt,
                    sid=sid,
                    alloc_pct=_d(rec.get("alloc_pct")),
                    multiplier=_d(rec.get("multiplier"), ONE),
                    xsmom_prev_tranches=prev_tr,
                    xsmom_out=tranche_io,
                )
                new_tr = tranche_io.get("new_tranches")
                if xsmom_out is not None and sid == "xsmom_14d_stagger7" and new_tr and len(new_tr) == XSMOM_TRANCHES:
                    xsmom_out["state"] = next_xsmom_state(market, prev_tr, new_tr)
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
                capped.add(sym)
                notes.append(f"{sym.replace('-USDT-SWAP', '')} 單幣上限 {config.single_coin_dir_cap_pct}% 已壓帽")
        # P0-3 (2026-12-07): merged directional short book cap; only running legs are scaled.
        short_cap_usdt = equity_usdt * (config.max_total_short_pct / HUNDRED)
        short_before = directional_short_total(virtual)
        legs_before = {(sid, s): v for sid in DIRECTIONAL_STRATEGY_IDS for s, v in virtual[sid].items()}
        short_scaled = apply_total_short_cap(virtual, short_cap_usdt, scalable=frozenset(running))
        # apply_total_short_cap reports display coins; the reconciler needs the instrument ids it shrank
        scaled_insts = sorted(
            {s for sid in DIRECTIONAL_STRATEGY_IDS for s, v in virtual[sid].items() if legs_before.get((sid, s)) != v}
        )
        if short_scaled:
            capped.update(scaled_insts)
            notes.append(f"全組合總空頭上限 {config.max_total_short_pct}% 已等比壓縮空腿：{', '.join(short_scaled)}")
        short_after = directional_short_total(virtual)
        breach = short_cap_usdt > ZERO and short_after > short_cap_usdt
        if breach:
            notes.append(
                f"全組合總空頭 {round(short_after, 2)} U 仍超過上限 {round(short_cap_usdt, 2)} U（凍結部位），本次禁止新增空頭"
            )
        # B1 spec 2.2: single-coin altcoin directional short hard cap (8-10% NAV) & TAIL_RESTRICTED exits.
        alt_cap_usdt = equity_usdt * (config.alt_short_single_coin_cap_pct / HUNDRED)
        alt_capped, alt_breach = apply_alt_short_cap(virtual, alt_cap_usdt, scalable=frozenset(running))
        if alt_capped:
            capped.update(alt_capped)
            notes.append(
                f"山寨單幣空頭硬上限 {config.alt_short_single_coin_cap_pct}% 已壓帽：{', '.join(alt_capped)}"
            )
        if alt_breach:
            notes.append(
                f"山寨單幣空頭仍超上限 {config.alt_short_single_coin_cap_pct}%（凍結部位）：{', '.join(alt_breach)}"
            )
        tail_cleared: list[str] = []
        for sym in sorted(tail_restricted_insts):
            if not is_alt_swap(sym):
                continue
            for sid in DIRECTIONAL_STRATEGY_IDS:
                if sid in running and virtual[sid].get(sym, ZERO) < ZERO:
                    virtual[sid].pop(sym, None)
                    tail_cleared.append(sym)
                    capped.add(sym)
        if tail_cleared:
            notes.append(f"TAIL_RESTRICTED 山寨空頭強制退出：{', '.join(sorted(set(tail_cleared)))}")
        if cap_out is not None:
            cap_out["no_buffer_insts"] = set(capped)
            cap_out["alt_short_cap"] = {
                "cap_pct": str(config.alt_short_single_coin_cap_pct),
                "cap_usdt": str(round(alt_cap_usdt, 2)),
                "capped_insts": alt_capped,
                "breach_insts": alt_breach,
            }
            cap_out["tail_restricted_insts"] = sorted(tail_restricted_insts)
            cap_out["short_cap"] = {
                "cap_usdt": str(round(short_cap_usdt, 2)),
                "target_short_usdt_before": str(round(short_before, 2)),
                "target_short_usdt": str(round(short_after, 2)),
                "scaled": list(short_scaled),
                "scaled_insts": scaled_insts,
                "breach_unavoidable": bool(breach),
            }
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
    lot_steps: dict[str, Decimal] | None = None,
) -> None:
    """After a real (non-dry) run: store each strategy's new share, and clear finished flatten requests.

    Shares must keep summing to what the engine actually holds (``owned_qty``: net base qty from its
    own fills). Rule, per instrument (see ``_shares_after_run``):

    - A frozen share (paused, stopped-keep) never moves: its qty and marks stay exactly as they were.
      Exception: a stress-scaled run (``stress_scaled_factor``) scales every leg, frozen ones included,
      and really trades them, so in that run a frozen strategy is re-targeted only where that run
      really traded.
    - A running or flattening (stopped-flatten) strategy takes its new target (0 for flattening),
      plus a slice of the residual ``owned - fixed frozen shares - targets`` (lot rounding, a
      buffer-skipped trade, a rejected, blocked or partly filled order). The residual is allocated
      first to strategies whose requested move ``delta = target - prev`` opposes the residual (capped
      at ``|delta|`` so no strategy overshoots its target or rolls back past ``prev``), and any
      leftover falls back to non-flattening strategies so a finished exit never receives reversed dust.
    - When instrument ``lot_steps`` (``lot_sz * ct_val`` for SWAP, ``lot_sz`` for SPOT) are known
      (populated by ``execute_demo_rebalance``) and ``held`` is an integer multiple of ``lot_step``,
      shares are quantized to exact integer lots via largest-remainder rounding so paused strategies
      never carry un-tradeable fractional lots that would be floored away on a peer's exit.
    - A stopped-flatten strategy clears ``pending_run`` only when its ``last_qty`` is empty and none
      of its previously held instruments have an open order; otherwise it keeps its leftover share
      and ``pending_run = True`` so the scheduler retries (with 15m backoff, max 4/day, independent
      of the daily 08:05 rebalance budget).
    - An order whose final outcome is still open (UNKNOWN, SUBMITTING, LIVE, PARTIAL) leaves that
      instrument at the targets for running strategies and at ``prev`` for flattening strategies
      until the reconciler settles it. Maker-chase rows are folded per client order id first, so a
      LIVE post-only that was cancelled and chased counts as settled.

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
    eff_lots: dict[str, Decimal] | None = lot_steps
    if eff_lots is None and isinstance(result.get("lot_steps"), dict):
        eff_lots = {k: _d(v) for k, v in result["lot_steps"].items() if _d(v) > ZERO}
    with localcontext(ACCOUNTING_CTX):
        open_insts = {o.get("inst_id") for o in _final_orders(executed) if o.get("state") in OPEN_ORDER_STATES}
        if ok:
            new_shares = _shares_after_run(
                instances,
                vt,
                marks,
                executed,
                owned_qty,
                stressed=result.get("stress_scaled_factor") is not None,
                lot_steps=eff_lots,
                skipped=result.get("skipped") or [],
            )
        for sid, rec in instances.items():
            touched = rec.get("state") == "running" or rec.get("pending_run") or is_active(rec) or is_flattening(rec)
            if not touched:
                continue
            if ok:
                prev_insts = {k for k, v in (rec.get("last_qty") or {}).items() if _d(v) != ZERO}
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
                if rec.get("state") == "stopped" and rec.get("stop_mode") == "flatten":
                    rec["pending_run"] = bool(rec.get("last_qty")) or bool(prev_insts & open_insts)
                elif rec.get("pending_run"):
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


def _incomplete_instruments(executed: list[dict[str, Any]], skipped: list[str] | None = None) -> set[str]:
    """Instruments whose execution in this run was partial, rejected, canceled (un-chased), open, or skipped.

    ``below_min_trade`` is omitted here because reconciler also emits it when ``diff == 0``;
    genuine below-min-trade shortfalls are caught by ``owned_total != expected_total``.
    """
    out: set[str] = set()
    by_inst: dict[str, list[dict[str, Any]]] = {}
    for o in _final_orders(executed):
        inst = o.get("inst_id")
        if inst:
            by_inst.setdefault(inst, []).append(o)
    for inst, ords in by_inst.items():
        for i, o in enumerate(ords):
            st = str(o.get("state") or "")
            if st == "FILLED":
                continue
            # A canceled/rejected/partial post-only leg immediately followed by a same-side FILLED market chase is complete.
            is_maker = o.get("order_type") == "post_only" or str(o.get("cl_ord_id") or "").startswith("mkr")
            nxt = ords[i + 1] if i + 1 < len(ords) else None
            chased_ok = (
                is_maker
                and st in ("CANCELED", "REJECTED", "PARTIAL_CANCELED")
                and nxt is not None
                and str(nxt.get("state") or "") == "FILLED"
                and (nxt.get("order_type") == "market" or str(nxt.get("cl_ord_id") or "").startswith("chs"))
                and (not o.get("side") or not nxt.get("side") or o.get("side") == nxt.get("side"))
            )
            if not chased_ok:
                out.add(inst)
                break
    for entry in skipped or ():
        head, _, reason = str(entry).partition(":")
        if not head or reason == "below_min_trade":
            continue
        if head.endswith("_carry"):
            coin = head[: -len("_carry")]
            out.add(f"{coin}-USDT")
            out.add(f"{coin}-USDT-SWAP")
        else:
            out.add(head)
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


def _apply_residual(
    shares: dict[str, Decimal],
    prev_inst: dict[str, Decimal],
    residual: Decimal,
    *,
    flattening: set[str] | frozenset[str] = frozenset(),
    lot_step: Decimal = ZERO,
    pure_rounding: bool | None = None,
) -> None:
    """Distribute ``residual`` across ``shares`` keeping exact sum; never overshoot opposing movers or flip flattening.

    First allocate to strategies whose requested move ``delta = target - prev`` opposes the residual
    (i.e. ``delta > 0`` when ``residual < 0`` because buys did not fill; ``delta < 0`` when
    ``residual > 0`` because sells did not fill), capped at each strategy's ``|delta|`` so no strategy
    overshoots its target or rolls back past its previous share. Pure sub-lot rounding dust (when the
    instrument actually hit its rounded net target with no partial/rejected/skipped fill) is routed to
    non-flattening peers when any exist so an opposing book's truncation-toward-zero never traps a
    completed exit in ``pending_run``. Any remaining residual falls back strictly to non-flattening
    strategies so a finished stop-flatten never receives reversed dust.
    """
    if residual == ZERO:
        return
    is_pure = (lot_step > ZERO and abs(residual) < lot_step) if pure_rounding is None else pure_rounding
    skip_flat = is_pure and any(sid not in flattening for sid in shares)
    deltas = {sid: shares[sid] - prev_inst.get(sid, ZERO) for sid in shares}
    if residual < ZERO:
        opposing = {sid: d for sid, d in deltas.items() if d > ZERO and not (skip_flat and sid in flattening)}
    else:
        opposing = {sid: -d for sid, d in deltas.items() if d < ZERO and not (skip_flat and sid in flattening)}
    if opposing:
        cap = sum(opposing.values(), ZERO)
        if abs(residual) <= cap:
            _split_residual(shares, opposing, residual)
            return
        for sid in opposing:
            shares[sid] = prev_inst.get(sid, ZERO)
        residual = residual + cap if residual < ZERO else residual - cap
        if residual == ZERO:
            return

    non_flat = [sid for sid in shares if sid not in flattening]
    weights = {sid: abs(d) for sid, d in deltas.items() if d != ZERO and sid in non_flat}
    if not weights:
        weights = {sid: abs(shares[sid]) for sid in non_flat if shares[sid] != ZERO}
    if not weights:
        weights = {sid: abs(prev_inst.get(sid, ZERO)) for sid in non_flat if prev_inst.get(sid, ZERO) != ZERO}
    if not weights and non_flat:
        weights = {sid: ONE for sid in non_flat}
    if not weights:
        return
    _split_residual(shares, weights, residual)


def _quantize_shares_to_lots(
    shares: dict[str, Decimal],
    prev_inst: dict[str, Decimal],
    lot_step: Decimal,
    held: Decimal,
    *,
    flattening: set[str] | frozenset[str] = frozenset(),
    pure_rounding: bool = True,
) -> None:
    """Snap ``shares`` to exact integer multiples of ``lot_step`` (largest remainder) when ``held`` is whole lots.

    Keeps exact sum ``sum(shares) == held`` and never flips or expands a ``flattening`` strategy.
    When ``pure_rounding`` is True and any non-flattening peer is present, ``flattening`` strategies
    only truncate toward 0 so rounding remainders never round a completed exit back up to 1 lot.
    When ``pure_rounding`` is False (an incomplete/partial/skipped exit), ``flattening`` peers keep
    priority for unfilled lots within ``[0, prev]`` so shortfall is not spilled onto running peers.
    """
    if lot_step <= ZERO or not shares:
        return
    if sum(shares.values(), ZERO) != held:
        return
    total_lots = (held / lot_step).to_integral_value(rounding=ROUND_HALF_EVEN)
    if total_lots * lot_step != held:
        return
    units = {sid: shares[sid] / lot_step for sid in shares}
    if all(u == u.to_integral_value(rounding=ROUND_DOWN) for u in units.values()):
        for sid, u in units.items():
            shares[sid] = u * lot_step
        return
    q = {sid: u.to_integral_value(rounding=ROUND_DOWN) for sid, u in units.items()}
    rem = {sid: units[sid] - q[sid] for sid in shares}
    diff = int(total_lots - sum(q.values(), ZERO))
    if diff != 0:
        step = ONE if diff > 0 else -ONE
        has_non_flat = any(sid not in flattening for sid in shares)

        def _flat_within_prev(sid: str) -> bool:
            prev_q = prev_inst.get(sid, ZERO)
            if prev_q == ZERO:
                return False
            cand = (q[sid] + step) * lot_step
            if prev_q > ZERO:
                return ZERO <= cand <= prev_q
            return prev_q <= cand <= ZERO

        def _allowed(sid: str) -> bool:
            if sid not in flattening:
                return True
            if pure_rounding and has_non_flat:
                return False
            return _flat_within_prev(sid)

        base_sort_key = (
            (lambda sid: (-rem[sid], -abs(units[sid]), sid))
            if diff > 0
            else (lambda sid: (rem[sid], -abs(units[sid]), sid))
        )
        primary_sort_key = (
            base_sort_key
            if pure_rounding
            else (lambda sid: (0 if sid in flattening else 1, *base_sort_key(sid)))
        )
        same_rem = (lambda sid: rem[sid] > ZERO) if diff > 0 else (lambda sid: rem[sid] < ZERO)
        primary = sorted((sid for sid in shares if same_rem(sid) and _allowed(sid)), key=primary_sort_key)
        fallback = sorted((sid for sid in shares if sid not in primary and sid not in flattening), key=base_sort_key)
        need = abs(diff)
        for sid in primary[:need]:
            q[sid] += step
            need -= 1
        if need > 0:
            for sid in fallback[:need]:
                q[sid] += step
                need -= 1
        if need > 0 and pure_rounding and has_non_flat:
            # Prefer genuinely unfinished flattening peers (q != 0) over overloading a single running peer,
            # while never reviving a zero-truncated completed exit back up to 1 lot.
            partial_flat = sorted(
                (sid for sid in shares if sid in flattening and q[sid] != ZERO and same_rem(sid) and _flat_within_prev(sid)),
                key=base_sort_key,
            )
            for sid in partial_flat[:need]:
                q[sid] += step
                need -= 1
        if need > 0:
            non_flat_all = [sid for sid in primary if sid not in flattening] + fallback
            if not non_flat_all:
                return
            for i in range(need):
                q[non_flat_all[i % len(non_flat_all)]] += step
    for sid in shares:
        shares[sid] = q[sid] * lot_step


def _shares_after_run(
    instances: dict[str, dict[str, Any]],
    vt: dict[str, dict[str, Any]],
    marks: dict[str, Decimal],
    executed: list[dict[str, Any]],
    owned_qty: dict[str, Decimal] | None = None,
    *,
    stressed: bool = False,
    lot_steps: dict[str, Decimal] | None = None,
    skipped: list[str] | None = None,
) -> dict[str, dict[str, Decimal]]:
    """New share (base qty) of every re-targeted or flattening strategy after a successful run.

    Frozen strategies (paused, stopped-keep) are left out, except in a stress-scaled run.
    Flattening strategies (stopped-flatten with pending_run or leftover share) participate as movers
    targeting 0 so skipped/blocked/missing-price exits keep their remaining share instead of
    orphaning positions or spilling them into peers. See record_run.
    """
    movers: list[str] = []  # strategies whose share follows this run's targets (including flattening -> 0)
    stress_frozen: set[str] = set()
    flattening: set[str] = set()
    fixed: list[str] = []
    for sid, rec in instances.items():
        if rec.get("state") == "running":
            movers.append(sid)
        elif stressed and is_active(rec):
            movers.append(sid)
            stress_frozen.add(sid)
        elif is_active(rec):
            fixed.append(sid)
        elif is_flattening(rec):
            movers.append(sid)
            flattening.add(sid)
    targets: dict[str, dict[str, Decimal]] = {}
    for sid in movers:
        if sid in flattening:
            targets[sid] = {}
            continue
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
    incomplete = _incomplete_instruments(executed, skipped)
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
            # While an exit order is still open/partial, keep a flattening strategy's previous share
            # instead of prematurely clearing it to zero before settlement is confirmed.
            for sid in flattening:
                if inst in prev[sid]:
                    targets[sid][inst] = prev[sid][inst]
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
        prev_inst = {sid: prev[sid].get(inst, ZERO) for sid in live}
        lot_step = (lot_steps or {}).get(inst, ZERO)
        frozen_total = fixed_sum.get(inst, ZERO) + pinned_sum
        total_target = frozen_total + sum(shares.values(), ZERO)
        owned_total = _d(owned_qty.get(inst)) if owned_qty is not None else (frozen_total + held)
        expected_total = (
            (total_target / lot_step).to_integral_value(rounding=ROUND_DOWN) * lot_step
            if lot_step > ZERO
            else total_target
        )
        pure_rounding = lot_step > ZERO and owned_total == expected_total and inst not in incomplete
        if residual != ZERO:
            _apply_residual(
                shares,
                prev_inst,
                residual,
                flattening=flattening,
                lot_step=lot_step,
                pure_rounding=pure_rounding,
            )
        if lot_step > ZERO:
            _quantize_shares_to_lots(
                shares,
                prev_inst,
                lot_step,
                held,
                flattening=flattening,
                pure_rounding=pure_rounding,
            )
        for sid in live:
            targets[sid][inst] = shares[sid]
    return {sid: {k: v for k, v in legs.items() if v != ZERO} for sid, legs in targets.items()}


def apply_position_adjustments(
    instances: dict[str, dict[str, Any]],
    adjustments: list[dict[str, Any]],
    lot_steps: dict[str, Decimal] | None = None,
) -> list[str]:
    """P1-3 (2026-12-07): take a verified exchange-side reduction (ADL) out of the strategies' shares.

    The reduction is split over the strategies whose share it reduces (opposite sign to the bill's side),
    pro rata to their size, never flipping a share; with a known lot step and whole-lot shares the split
    is in whole lots (largest remainder), otherwise exact. Paused and stopped-keep shares are reduced too:
    the exchange already closed that size, the share must follow so ``sum(shares) == owned_qty``. Returns
    the bill ids handled (the caller marks them applied in the same write as the instances).
    """
    done: list[str] = []
    with localcontext(ACCOUNTING_CTX):
        for adj in adjustments:
            inst = str(adj.get("inst_id") or "")
            qty = _d(adj.get("base_qty"))
            side = str(adj.get("side") or "").lower()
            bid = str(adj.get("bill_id") or "")
            if not inst or qty <= ZERO or side not in ("buy", "sell"):
                if bid:
                    done.append(bid)
                continue
            # a buy shrinks shorts, a sell shrinks longs
            holders = {
                sid: _d((rec.get("last_qty") or {}).get(inst))
                for sid, rec in instances.items()
                if (side == "buy" and _d((rec.get("last_qty") or {}).get(inst)) < ZERO)
                or (side == "sell" and _d((rec.get("last_qty") or {}).get(inst)) > ZERO)
            }
            total = sum((abs(v) for v in holders.values()), ZERO)
            take = min(qty, total)
            if take > ZERO:
                cuts: dict[str, Decimal] = {}
                lot = (lot_steps or {}).get(inst, ZERO)
                whole = lot > ZERO and all((abs(v) / lot) == (abs(v) / lot).to_integral_value() for v in holders.values())
                if whole and (take / lot) == (take / lot).to_integral_value():
                    units = int(take / lot)
                    ideal = {sid: D(units) * abs(v) / total for sid, v in holders.items()}
                    base = {sid: int(x.to_integral_value(rounding=ROUND_DOWN)) for sid, x in ideal.items()}
                    left = units - sum(base.values())
                    for sid in sorted(holders, key=lambda k: (-(ideal[k] - base[k]), k)):
                        if left <= 0:
                            break
                        if (base[sid] + 1) * lot <= abs(holders[sid]):
                            base[sid] += 1
                            left -= 1
                    cuts = {sid: D(n) * lot for sid, n in base.items()}
                else:
                    order = sorted(holders)
                    given = ZERO
                    for i, sid in enumerate(order):
                        part = take - given if i == len(order) - 1 else round(take * abs(holders[sid]) / total, 10)
                        cuts[sid] = min(part, abs(holders[sid]))
                        given += cuts[sid]
                for sid, cut in cuts.items():
                    if cut <= ZERO:
                        continue
                    rec = instances[sid]
                    cur = holders[sid]
                    new = cur + cut if cur < ZERO else cur - cut
                    last_qty = dict(rec.get("last_qty") or {})
                    if new == ZERO:
                        last_qty.pop(inst, None)
                        marks = dict(rec.get("last_marks") or {})
                        marks.pop(inst, None)
                        rec["last_marks"] = marks
                    else:
                        last_qty[inst] = str(new)
                    rec["last_qty"] = last_qty
                    log = list(rec.get("external_adjustments") or [])
                    log.append({"bill_id": bid, "inst_id": inst, "side": side, "qty": str(cut)})
                    rec["external_adjustments"] = log[-20:]
            done.append(bid)
    return done


def record_failure(instances: dict[str, dict[str, Any]], message: str, *, trigger: str, now_utc: datetime | None = None) -> None:
    ts = _iso(now_utc or _now_utc())
    for rec in instances.values():
        if rec.get("state") == "running" or rec.get("pending_run"):
            rec["last_run"] = {"ts": ts, "trigger": trigger, "ok": False, "error": message[:300]}
            runs = list(rec.get("runs") or [])
            runs.append(rec["last_run"])
            rec["runs"] = runs[-60:]


# ---------------------------------------------------------------- one rebalance of the instance book


def _allocate_before_flatten(instances: dict[str, Any], result: dict[str, Any],
                             lot_steps: dict[str, Decimal]) -> None:
    """Allocate confirmed normal fills against ownership just before emergency orders."""
    emergency = result["emergency_flatten"]
    close_ids = {o["cl_ord_id"] for o in emergency.get("executed_orders", [])}
    normal = [o for o in result.get("executed_orders", []) if o["cl_ord_id"] not in close_ids]
    traded = _traded_instruments(normal)
    if not traded or "owned_before" not in emergency:
        return
    marks = {k: _d(v) for k, v in result["mark_prices"].items()}
    before = {k: _d(v) for k, v in emergency["owned_before"].items()}
    with localcontext(ACCOUNTING_CTX):
        shares = _shares_after_run(
            instances, result["strategy_virtual_targets"], marks, normal, before,
            stressed=result.get("stress_scaled_factor") is not None, lot_steps=lot_steps,
            skipped=result.get("skipped"),
        )
        for sid, legs in shares.items():
            rec = instances[sid]
            qty = rec.setdefault("last_qty", {})
            prices = rec.setdefault("last_marks", {})
            for iid in traded:
                if iid not in legs:
                    qty.pop(iid, None)
                    prices.pop(iid, None)
                else:
                    qty[iid] = str(legs[iid])
                    if marks.get(iid, ZERO) > ZERO:
                        prices[iid] = str(marks[iid])


def rebalance_instances(
    broker: Any,
    store: Any,
    *,
    config: LitePortfolioConfig,
    market_snap: dict[str, Any],
    instances: dict[str, dict[str, Any]],
    trigger: str,
    kill_switch_path: Path | None = None,
    main_bot_accounts_dir: Path | None = None,
    dry_run: bool = False,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Rebalance the OKX Demo book from the independent strategy instances (single writer; caller holds the lock).

    2026-12-07 Phase A: moved out of ``api.py`` so a scheduler process (Phase B) can call it without FastAPI.
    Persists, only after a real run: the instances, verified ADL share reductions (atomically with the
    instances) and the advanced XSMOM 7-tranche book. A dry run writes none of them.
    """
    xsmom_state = store.kv_get(XSMOM_KV)
    xsmom_out: dict[str, Any] = {}
    applied_ids: list[str] = []
    adl_preview: dict[str, Any] = {}
    # Bill ids already split into ``instances`` by THIS call: every catch-up below may run more than once
    # (before the run, in the builder, on failure, after a flatten) without ever splitting a bill twice.
    split_ids: set[str] = set()

    def _apply_pending(rows: list[dict[str, Any]], *, track: bool) -> None:
        rows = [r for r in rows if str(r.get("bill_id") or "") not in split_ids]
        if not rows:
            return
        lots: dict[str, Decimal] = {}
        for inst in {str(a["inst_id"]) for a in rows}:
            try:
                spec = broker.get_spec(inst)
                lots[inst] = spec.lot_sz * spec.ct_val if spec.inst_type == "SWAP" else spec.lot_sz
            except (DemoBrokerError, OSError, AttributeError):
                continue
        done = apply_position_adjustments(instances, rows, lots)
        split_ids.update(done)
        if track:
            applied_ids.extend(done)

    def _catch_up_recorded_adl() -> None:
        """2026-12-08 R2-B3: split every recorded-but-unsplit ADL bill into the shares (a real run tracks it so
        ``_save`` marks it ``shares_applied`` in the same write as the instances; a dry run only projects it)."""
        _apply_pending(store.get_external_adjustments(pending_shares_only=True), track=not dry_run)

    def _save() -> None:
        if applied_ids:
            store.kv_set_marking_adjustments(INSTANCE_KV, instances, list(applied_ids))
        else:
            save_instances(store, instances)

    # R2-B3: a recorded ADL that an earlier run left unsplit (any failure path) is split first, so every exit
    # below (stale gate, preflight blocker, success, flatten) saves shares that match the owned ledger.
    _catch_up_recorded_adl()

    # R1 B6 (2026-12-08): never trade a snapshot older than the bar the XSMOM book already traded on. The
    # Kill-Switch / hard-latch flatten paths do not use targets and still run (inside execute_demo_rebalance).
    stale = stale_signal_reason(xsmom_state, market_snap)
    if stale is not None and not _emergency_pending(store, kill_switch_path):
        msg = (
            f"行情快照（day_ms={market_snap.get('day_ms')}）早於 XSMOM 已交易的訊號日（day_ms="
            f"{(xsmom_state or {}).get('signal_day_ms')}），拒絕送單"
        )
        if not dry_run:
            store.log_event("error", "Demo 調倉遭過時行情門禁擋下（XSMOM 訊號倒退）", {"reason": stale, "detail": msg})
            record_failure(instances, f"{stale}：{msg}", trigger=trigger)
            _save()
        return {
            "ok": False, "dry_run": dry_run, "halted": True, "halt_reason": stale, "stale_market_snapshot": True,
            "signal_as_of_utc": market_snap.get("as_of_utc"), "planned_orders": [], "executed_orders": [],
            "skipped": [], "strategy_virtual_targets": {}, "mark_prices": {}, "quant_notes": [msg],
        }

    def _builder(equity: Decimal, marks: dict[str, Decimal]):
        # ADL recorded by this run's preflight (plus any catch-up) not yet split into the shares.
        _catch_up_recorded_adl()
        if dry_run:
            # R1 B7: a dry run projects the would-be ADL rows in memory only (nothing was recorded).
            _apply_pending(list(adl_preview.get("rows") or []), track=False)
        cap_out: dict[str, Any] = {}
        tail_state = store.kv_get("tail_guard_status_v1") or {}
        tail_restricted = frozenset(
            str(s) for s in (tail_state.get("restricted_insts") or []) if is_alt_swap(str(s))
        )
        virtual, modes, notes = build_instance_targets(
            config, market_snap, equity_usdt=equity, marks=marks, instances=instances,
            xsmom_state=xsmom_state, xsmom_out=xsmom_out, cap_out=cap_out,
            tail_restricted_insts=tail_restricted,
        )
        return virtual, modes, notes, cap_out

    try:
        res = execute_demo_rebalance(
            broker,
            store,
            config=config,
            market_snap=market_snap,
            kill_switch_path=kill_switch_path,
            main_bot_accounts_dir=main_bot_accounts_dir,
            dry_run=dry_run,
            now_utc=now_utc,
            virtual_targets_builder=_builder,
            no_buffer_insts=flattening_instruments(instances),
            adl_preview=adl_preview,
        )
    except DemoBrokerError as exc:
        if not dry_run:
            # R2-B3: the preflight may have recorded a verified ADL bill before another blocker raised; split it
            # into the shares in the SAME write that saves this failure, so the ledger never stays half-committed
            # (OKX == owned != sum of shares) while the blocker keeps every retry away from the builder.
            _catch_up_recorded_adl()
            record_failure(instances, str(exc), trigger=trigger)
            _save()
        raise
    except Exception:
        if not dry_run:
            # Any other abort: commit only the ADL split (shares + shares_applied in one write), nothing else.
            _catch_up_recorded_adl()
            if applied_ids:
                _save()
        raise
    if dry_run:
        return res
    if res.get("emergency_flatten") is not None:
        # ADL recorded by this run's preflight is split into the shares in the same write (R1 B7).
        _catch_up_recorded_adl()
        lot_map = {iid: _d(v) for iid, v in (res.get("lot_steps") or {}).items()}
        _allocate_before_flatten(instances, res, lot_map)
        record_failure(instances, f"緊急只減倉全平：{res.get('halt_reason')}", trigger=trigger)
        try:
            res["share_sync"] = persist_flatten_share_sync(
                store,
                instances,
                owned_qty=store.get_owned_positions_qty(),
                executed_orders=res["emergency_flatten"].get("executed_orders"),
                lot_steps=lot_map,
                applied_adjustment_ids=applied_ids or None,
                always_save_instances=True,
                mismatch_title="緊急全平後策略份額加總與歸屬帳本未完全對齊，保留差異供人工覆核",
            )
        except (OSError, sqlite3.Error):
            res["latch_persist_failed"] = True
        return res
    marks = {k: _d(v) for k, v in (res.get("mark_prices") or {}).items()}
    accrue_marks(instances, marks)
    record_run(instances, res, marks, trigger=trigger, owned_qty=store.get_owned_positions_qty())
    new_state = xsmom_out.get("state")
    if new_state is not None and not _xsmom_state_is_older(new_state, store.kv_get(XSMOM_KV)):
        store.kv_set(XSMOM_KV, new_state)
    _save()
    return res


def _hard_latched(store: Any) -> bool:
    """Include pending and fallback latches even before SQLite has been repaired."""
    if hasattr(store, "is_hard_latched"):
        return bool(store.is_hard_latched())
    return bool(store.kv_get("hard_latched", False))


def _emergency_pending(store: Any, kill_switch_path: Path | None) -> bool:
    """Kill-Switch engaged or hard latch set: the run will only flatten (no target is traded)."""
    try:
        from .reconciler import is_kill_switch_engaged

        if is_kill_switch_engaged(kill_switch_path):
            return True
        return _hard_latched(store)
    except Exception:  # unreadable: treat as emergency so the flatten path decides (fail closed)
        LOG.warning("emergency state unreadable; treating as emergency", exc_info=True)
        return True


def emergency_flatten_instances(
    broker: Any,
    store: Any,
    *,
    config: LitePortfolioConfig,
    reason: str,
    kill_switch_path: Path | None,
    engage_kill_switch: bool,
) -> dict[str, Any]:
    """Kill-Switch / hard-line flatten outside the daily run (5-minute monitor). Caller holds the lock."""
    res = emergency_flatten_and_lock(
        broker, store, reason=reason, kill_switch_path=kill_switch_path, engage_kill_switch=engage_kill_switch
    )
    instances = load_instances(store, config)
    res["share_sync"] = persist_flatten_share_sync(
        store,
        instances,
        owned_qty=store.get_owned_positions_qty(),
        executed_orders=list(res.get("executed_orders") or []),
        mismatch_title="監控緊急全平後策略份額與歸屬帳本未完全對齊，保留差異供人工覆核",
        broker=broker,
    )
    return res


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
        from .risk_gate import parse_optional_decimal

        parsed_total_eq = parse_optional_decimal(top.get("totalEq"))
        equity_known = parsed_total_eq is not None
        total_eq = parsed_total_eq if parsed_total_eq is not None else ZERO
        imr = _d(top.get("imr"))
        return {
            "ts": _iso(_now_utc()),
            "equity_usdt": str(round(total_eq, 2)),
            "equity_usdt_exact": str(total_eq) if equity_known else "",
            "equity_known": equity_known,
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


# ---------------------------------------------------------------- queued run requests (external mode)


START_TRIGGERS = ("start", "resume")


def request_entries(request: dict[str, Any] | None, handled_seq: int) -> list[dict[str, Any]]:
    """Unhandled run-request entries (2026-12-08 R1 B3).

    New format: ``request["requests"]`` keeps ONE latest entry per strategy (a pause / stop-keep removes
    that strategy's entry), so a stale request of one strategy never shadows another's. Legacy single
    requests (no ``requests`` map) become one entry."""
    if not isinstance(request, dict):
        return []
    per = request.get("requests")
    if isinstance(per, dict):
        out = [dict(e) for e in per.values() if isinstance(e, dict) and int(e.get("seq") or 0) > handled_seq]
    elif int(request.get("seq") or 0) > handled_seq:
        out = [{k: request.get(k) for k in ("seq", "trigger", "strategy_id", "intent_rev")}]
    else:
        out = []
    return sorted(out, key=lambda e: int(e.get("seq") or 0))


def request_still_valid(entry: dict[str, Any], instances: dict[str, dict[str, Any]]) -> bool:
    """Is this queued request still what its strategy wants right now (checked again under the exec lock)?

    start/resume: the strategy is still running with ``pending_run``; stop_flatten: still stopped-flatten with
    ``pending_run``; any other trigger: the strategy still has ``pending_run``. When both carry an
    ``intent_rev`` they must match (a later start/pause/stop of the same strategy supersedes the request).
    A request without a strategy id (legacy) is valid only while some strategy has ``pending_run``."""
    sid = entry.get("strategy_id")
    if not sid:
        return any(r.get("pending_run") for r in instances.values())
    rec = instances.get(str(sid))
    if not isinstance(rec, dict) or not rec.get("pending_run"):
        return False
    want, have = entry.get("intent_rev"), rec.get("intent_rev")
    if want is not None and have is not None and int(want) != int(have):
        return False
    trigger = str(entry.get("trigger") or "")
    if trigger in START_TRIGGERS:
        return rec.get("state") == "running"
    if trigger == "stop_flatten":
        return rec.get("state") == "stopped" and rec.get("stop_mode") == "flatten"
    return True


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
        kill_switch_engaged: Callable[[], bool] | None = None,
        emergency_flatten: Callable[[str, bool], dict[str, Any]] | None = None,
        get_run_request: Callable[[], dict[str, Any] | None] | None = None,
        mode: str = "embedded",
        run_checked: Callable[[str, list[dict[str, Any]], bool], dict[str, Any]] | None = None,
        ensure_hard_kill_switch: Callable[[], str] | None = None,
        check_tail_guard: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self.work_dir = work_dir
        self.get_store = get_store
        self.get_instances = get_instances
        self.run_rebalance = run_rebalance
        self.refresh_account = refresh_account
        self.notify = notify
        self.tick_seconds = tick_seconds
        # 2026-12-07 Phase A (P0-2): checked every tick; with positions on, a reduce-only flatten runs.
        self.kill_switch_engaged = kill_switch_engaged
        self.emergency_flatten = emergency_flatten
        # 2026-12-07 Phase B: "run now" requests queued by the web process (external mode).
        self.get_run_request = get_run_request
        self.mode = mode
        # 2026-12-08 R1 B3: queued / pending runs re-check, under the exec lock, that a strategy still wants
        # them (``run_checked(trigger, entries, include_pending)``; result ``stale_request`` = nothing traded).
        self.run_checked = run_checked
        # 2026-12-08 R1 B9: a hard latch whose shared Kill-Switch write is not confirmed is retried every tick.
        self.ensure_hard_kill_switch = ensure_hard_kill_switch
        # 2026-12-19 B1 (spec 2.2): 4H closed-bar altcoin-short stop & delist/funding interval check.
        self.check_tail_guard = check_tail_guard
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._instance_lock = SingleInstanceLock(work_dir / SCHEDULER_LOCK_NAME)
        self.owner = False
        self.last_tick_error: str | None = None

    # --- process guard (2026-12-07 Phase B: shared cross-platform implementation in process_lock)
    def _acquire_lock(self) -> bool:
        return self._instance_lock.acquire(purpose=f"portfolio_scheduler:{self.mode}")

    def acquire_ownership(self) -> bool:
        """Take ``scheduler.lock`` without starting the thread (the standalone daemon runs ``tick`` itself)."""
        self.owner = self._acquire_lock()
        return self.owner

    def release_ownership(self) -> None:
        self._release_lock()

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
        self.owner = False
        self._instance_lock.release()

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

    def _owned_positions(self) -> dict[str, Decimal]:
        try:
            return dict(self.get_store().get_owned_positions_qty())
        except (AttributeError, OSError, sqlite3.Error, ValueError):
            return {}

    def _has_unresolved_orders(self) -> bool:
        """Any own order of unknown outcome (sell or reduce-only buyback) still requires emergency reconcile."""
        try:
            return bool(self.get_store().get_unresolved_orders())
        except (AttributeError, OSError, sqlite3.Error, ValueError):
            return False

    def _has_unresolved_sells(self) -> bool:
        """2026-12-22: an own SWAP sell of unknown outcome may be a short the ledger does not show yet."""
        try:
            return any(
                u["inst_id"].endswith("-SWAP") and u["side"].lower() == "sell" for u in self.get_store().get_unresolved_orders()
            )
        except (AttributeError, OSError, sqlite3.Error, ValueError):
            return False

    def _lock_reason(self) -> str | None:
        """Why trading is locked (Kill-Switch first, then the persisted hard daily-loss latch)."""
        if self.kill_switch_engaged is not None:
            try:
                if self.kill_switch_engaged():
                    return "kill_switch_engaged"
            except Exception:  # unreadable switch reads as engaged (fail-closed)
                LOG.warning("kill switch unreadable; treating as engaged", exc_info=True)
                return "kill_switch_engaged"
        try:
            if _hard_latched(self.get_store()):
                return "hard_daily_loss_latched"
        except (AttributeError, OSError, sqlite3.Error, ValueError):
            pass
        return None

    @staticmethod
    def _owned_fingerprint(owned: dict[str, Decimal]) -> str:
        return json.dumps({k: str(v) for k, v in sorted(owned.items())}, sort_keys=True)

    def _emergency_settled(self, st: dict[str, Any], reason: str, owned: dict[str, Decimal]) -> bool:
        """A finished flatten whose leftover ledger ``owned`` has no live OKX position behind it (e.g. the
        user closed it on OKX) must not re-run (and re-notify) every minute: only a new reason or a changed
        owned book triggers another attempt."""
        done = st.get("emergency_settled")
        return isinstance(done, dict) and done.get("reason") == reason and done.get("owned") == self._owned_fingerprint(owned)

    def _needs_reconcile(self) -> dict[str, Any] | None:
        try:
            from .risk_gate import FLATTEN_NEEDS_RECONCILE_KV

            nr = self.get_store().kv_get(FLATTEN_NEEDS_RECONCILE_KV)
            if isinstance(nr, dict) and nr.get("active"):
                return nr
        except (AttributeError, OSError, sqlite3.Error, ValueError):
            pass
        return None

    def _run_emergency(self, st: dict[str, Any], now: datetime, reason: str, *, engage: bool) -> str:
        nxt = st.get("emergency_next_at")
        if nxt:
            try:
                if now < datetime.strptime(nxt, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC):
                    return f"emergency:{reason}:waiting"
            except ValueError:
                pass
        st["trading_locked"] = reason
        st["emergency_next_at"] = _iso(now + timedelta(seconds=EMERGENCY_RETRY_S))
        st["last_emergency_at"] = _iso(now)
        self._save(st)
        try:
            res = self.emergency_flatten(reason, engage) if self.emergency_flatten is not None else {"ok": False}
            ok = bool(res.get("ok"))
            needs_rec = bool(res.get("needs_reconcile"))
            st = self.state()
            prev = st.get("last_emergency") if isinstance(st.get("last_emergency"), dict) else {}
            st["last_emergency"] = {
                "ts": _iso(now), "reason": reason, "ok": ok, "needs_reconcile": needs_rec,
                "halt_reason": res.get("halt_reason"), "remaining_positions": res.get("remaining_positions") or {},
            }
            if ok:
                st["emergency_settled"] = {"reason": reason, "owned": self._owned_fingerprint(self._owned_positions())}
                st.pop("emergency_needs_reconcile", None)
            elif needs_rec:
                st.pop("emergency_settled", None)
                st["emergency_needs_reconcile"] = {
                    "active": True, "ts": _iso(now), "reason": reason,
                    "halt_reason": res.get("halt_reason"),
                    "remaining_positions": res.get("remaining_positions") or {},
                    "message": (self._needs_reconcile() or {}).get("message") or "剩餘部位連續重試未獲清空證據，已轉為待核對。",
                }
            else:
                st.pop("emergency_needs_reconcile", None)
            notify = ok or needs_rec or prev.get("ok") is not False or prev.get("reason") != reason
            last_n = st.get("emergency_notified_at")
            if not notify and last_n:
                try:
                    notify = now >= datetime.strptime(last_n, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC) + timedelta(
                        seconds=EMERGENCY_RENOTIFY_S
                    )
                except ValueError:
                    notify = True
            if notify:
                st["emergency_notified_at"] = _iso(now)
            self._save(st)
            if notify:
                held = "、".join(f"{k} {v}" for k, v in sorted((res.get("hedge_spot_held") or {}).items()))
                rem_s = "、".join(f"{k} {v}" for k, v in sorted((res.get("remaining_positions") or {}).items()))
                if ok:
                    title, body = "CatOS 模擬盤：緊急只減倉全平完成", f"原因：{reason}。本引擎部位已清空，禁止新開倉直到你解除。"
                elif needs_rec:
                    title = "CatOS 模擬盤：緊急全平轉為待核對"
                    body = f"原因：{reason}。剩餘紀錄（{rem_s or '未明'}）達重試上限仍無清空證據，已停止反覆下單並維持鎖定，監控照常；請於 OKX 核對後手動全平或解除。"
                else:
                    left = "仍有部位未平，每分鐘重試（30 分鐘提醒一次）。" + (
                        f"現貨 {held} 先留著，用來對沖還沒買回的永續空單。" if held else ""
                    )
                    title, body = "CatOS 模擬盤：緊急只減倉全平未完成", f"原因：{reason}。{left}"
                self._notify(title, body)
            return f"emergency:{reason}:{'ok' if ok else ('needs_reconcile' if needs_rec else 'incomplete')}"
        except Exception as exc:
            LOG.warning("portfolio emergency flatten failed", exc_info=True)
            st = self.state()
            prev = st.get("last_emergency") if isinstance(st.get("last_emergency"), dict) else {}
            st["last_emergency"] = {"ts": _iso(now), "reason": reason, "ok": False, "error": (str(exc) or type(exc).__name__)[:300]}
            # R1 observation 1 (2026-12-08): same 30-minute re-notify throttle as an unfinished result.
            notify = prev.get("ok") is not False or prev.get("reason") != reason
            last_n = st.get("emergency_notified_at")
            if not notify:
                try:
                    notify = not last_n or now >= datetime.strptime(last_n, "%Y-%m-%dT%H:%M:%SZ").replace(
                        tzinfo=UTC
                    ) + timedelta(seconds=EMERGENCY_RENOTIFY_S)
                except ValueError:
                    notify = True
            if notify:
                st["emergency_notified_at"] = _iso(now)
            self._save(st)
            if notify:
                self._notify(
                    "CatOS 模擬盤：緊急全平失敗",
                    f"原因：{reason}；{(str(exc) or type(exc).__name__)[:200]}（每分鐘重試，30 分鐘提醒一次）",
                )
            return f"emergency:{reason}:error"

    def tick(self, now_utc: datetime | None = None, *, _preempt_retried: bool = False) -> str | None:
        """One scheduler step. Returns what it did (for tests). ``_preempt_retried`` marks the single restart below."""
        now = now_utc or _now_utc()
        instances = self.get_instances()
        st = self.state()
        did: str | None = None

        # R1 B9 (2026-12-08): a hard latch reaches the shared Kill-Switch whatever the engine holds.
        if self.ensure_hard_kill_switch is not None:
            try:
                store0 = self.get_store()
                if _hard_latched(store0) and not bool(store0.kv_get("hard_ks_engaged", False)):
                    self.ensure_hard_kill_switch()
            except Exception:
                LOG.warning("hard latch kill-switch retry failed", exc_info=True)
        # P0-2 (2026-12-07): Kill-Switch / hard latch first, every tick. With engine positions on, flatten
        # them reduce-only (retry every minute); while locked, no daily or pending rebalance is started.
        lock_reason = self._lock_reason()
        owned = self._owned_positions()
        nr_before = self._needs_reconcile()
        last_em = st.get("last_emergency") if isinstance(st.get("last_emergency"), dict) else None
        unfinished_em = bool(st.get("trading_locked")) and last_em is not None and last_em.get("ok") is False
        if (
            lock_reason is not None
            and (owned or self._has_unresolved_orders() or unfinished_em)
            and self.emergency_flatten is not None
            and not self._emergency_settled(st, lock_reason, owned)
            and nr_before is None
        ):
            return self._run_emergency(st, now, lock_reason, engage=False)
        if lock_reason is not None:
            dirty_lock = False
            if st.get("trading_locked") != lock_reason:
                st["trading_locked"] = lock_reason
                dirty_lock = True
            if nr_before is not None and st.get("emergency_needs_reconcile") != nr_before:
                st["emergency_needs_reconcile"] = nr_before
                dirty_lock = True
            elif nr_before is None and st.get("emergency_needs_reconcile"):
                st.pop("emergency_needs_reconcile", None)
                dirty_lock = True
            if dirty_lock:
                self._save(st)
        elif st.get("trading_locked") or st.get("emergency_settled") or st.get("emergency_needs_reconcile"):
            for k in ("trading_locked", "emergency_next_at", "emergency_settled", "emergency_needs_reconcile", "emergency_notified_at"):
                st.pop(k, None)
            self._save(st)

        any_running = any(r.get("state") == "running" for r in instances.values())
        pending_run = any(r.get("pending_run") for r in instances.values())
        any_active = any(is_active(r) for r in instances.values()) or pending_run
        today = taipei_day(now)

        if st.get("attempts_day") != today:
            st["attempts_day"] = today
            st["attempts"] = 0
            st["daily_attempts"] = 0
            st["pending_attempts"] = 0
            st.pop("next_retry_at", None)
            st.pop("daily_next_retry_at", None)
            st.pop("pending_next_retry_at", None)
        elif "daily_attempts" not in st:
            # Migrate legacy single-counter state on upgrade day so pending_retry never overwrites daily_attempts.
            st["daily_attempts"] = int(st.get("attempts", 0))
            st.setdefault("pending_attempts", 0)
            if st.get("next_retry_at") and "daily_next_retry_at" not in st:
                st["daily_next_retry_at"] = st["next_retry_at"]
            st.pop("next_retry_at", None)

        def _retry_ready(stamp: str | None) -> bool:
            if not stamp:
                return True
            try:
                return now >= datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
            except ValueError:
                return True

        daily_attempts = int(st.get("daily_attempts", 0))
        pending_attempts = int(st.get("pending_attempts", 0))
        daily_retry_ok = _retry_ready(st.get("daily_next_retry_at"))
        pending_retry_ok = _retry_ready(st.get("pending_next_retry_at"))

        due_daily = (
            any_running
            and lock_reason is None
            and st.get("last_auto_run_day") != today
            and now >= daily_run_at(today)
            and daily_retry_ok
            and daily_attempts < MAX_DAILY_ATTEMPTS
        )
        due_pending = pending_run and lock_reason is None and pending_retry_ok and pending_attempts < MAX_DAILY_ATTEMPTS
        # 2026-12-07 Phase B: a start/resume/stop queued by the web process (external mode) runs on the next
        # tick, like the synchronous run the embedded endpoint used to do: it ignores the pending retry timer
        # and attempt budget once per request, keeps its trigger label, and still never runs while locked.
        request: dict[str, Any] | None = None
        if self.get_run_request is not None and lock_reason is None:
            try:
                request = self.get_run_request()
            except Exception:  # unreadable request queue: fall back to the ordinary pending retry
                LOG.warning("portfolio run request unreadable", exc_info=True)
                request = None
        handled_seq = int(st.get("handled_request_seq") or 0)
        req_seq = int((request or {}).get("seq") or 0)
        entries = request_entries(request, handled_seq)
        # R1 B3: entries that are already stale on the lock-free view are consumed without a run; the rest
        # are checked again under the exec lock (``run_checked``) before anything is sent.
        live_entries = [e for e in entries if request_still_valid(e, instances)]
        if entries and not live_entries:
            # Guard against cross-process read tear when {INSTANCE_KV, RUN_REQUEST_KV} committed after line 1772.
            instances = self.get_instances()
            any_running = any(r.get("state") == "running" for r in instances.values())
            pending_run = any(r.get("pending_run") for r in instances.values())
            any_active = any(is_active(r) for r in instances.values()) or pending_run
            due_pending = pending_run and lock_reason is None and pending_retry_ok and pending_attempts < MAX_DAILY_ATTEMPTS
            live_entries = [e for e in entries if request_still_valid(e, instances)]
        consumed_seq = max([req_seq] + [int(e.get("seq") or 0) for e in entries]) if request is not None else handled_seq
        due_request = bool(live_entries)
        if request is not None and consumed_seq > handled_seq and not due_request and not (due_daily or due_pending):
            st["handled_request_seq"] = consumed_seq
            st["last_stale_request"] = {"ts": _iso(now), "seq": consumed_seq, "entries": entries[-5:]}
            self._save(st)
        if due_daily or due_request or due_pending:
            if due_daily:
                trigger = "daily"
            elif due_request:
                trigger = str(live_entries[-1].get("trigger") or "pending_retry")[:40]
            else:
                trigger = "pending_retry"
            if request is not None and consumed_seq > handled_seq:
                # Handled once whatever the outcome: a failure leaves pending_run set, so the ordinary
                # pending retry (15 minutes, 4 attempts) takes over exactly as before.
                st["handled_request_seq"] = consumed_seq
            if trigger == "daily":
                daily_attempts += 1
                st["daily_attempts"] = daily_attempts
            elif not due_request:
                pending_attempts += 1
                st["pending_attempts"] = pending_attempts
            st["attempts"] = max(daily_attempts, pending_attempts)
            st["last_attempt_at"] = _iso(now)
            self._save(st)
            try:
                if trigger != "daily" and self.run_checked is not None:
                    res = self.run_checked(trigger, live_entries, bool(due_pending))
                else:
                    res = self.run_rebalance(trigger)
                if res.get("stale_request"):
                    st = self.state()
                    st["last_stale_request"] = {"ts": _iso(now), "trigger": trigger, "entries": live_entries[-5:]}
                    self._save(st)
                    return f"request:{trigger}:stale"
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
                    if trigger == "daily":
                        st["last_auto_run_day"] = today
                        st["daily_attempts"] = 0
                        st.pop("daily_next_retry_at", None)
                        st.pop("error", None)
                    post_instances = self.get_instances()
                    still_pending = any(r.get("pending_run") for r in post_instances.values())
                    if still_pending:
                        # A stop-flatten or pending action still has unsettled shares: back off its own
                        # retry timer without consuming the daily 08:05 rebalance budget.
                        st["pending_next_retry_at"] = _iso(now + timedelta(minutes=RETRY_MINUTES))
                        if trigger == "pending_retry":
                            st.pop("error", None)
                            if int(st.get("pending_attempts", 0)) >= MAX_DAILY_ATTEMPTS:
                                self._notify(
                                    "CatOS 模擬盤：尚有待完成平倉",
                                    "已達今日重試上限，仍有策略部位未完全平掉（可能因缺價、風控鎖定或拒單），請打開 CatOS 檢查。",
                                )
                    else:
                        st["pending_attempts"] = 0
                        st.pop("pending_next_retry_at", None)
                        st.pop("error", None)
                    st["attempts"] = max(int(st.get("daily_attempts", 0)), int(st.get("pending_attempts", 0)))
                    rejected = [o for o in (res.get("executed_orders") or []) if o.get("state") in ("REJECTED", "UNKNOWN")]
                    if rejected:
                        self._notify(
                            "CatOS 模擬盤：自動調倉有單被拒",
                            f"{len(rejected)} 筆被拒或結果不明，打開 CatOS 總覽看原因。",
                        )
                else:
                    st["error"] = f"調倉中途停下：{res.get('halt_reason') or '未知'}"
                    retry_at = _iso(now + timedelta(minutes=RETRY_MINUTES))
                    st["daily_next_retry_at" if trigger == "daily" else "pending_next_retry_at"] = retry_at
                    if trigger == "daily" and pending_run:
                        # Avoid back-to-back retry 30s later when daily and pending were both due on a broken broker.
                        st["pending_next_retry_at"] = retry_at
                    st["attempts"] = max(int(st.get("daily_attempts", 0)), int(st.get("pending_attempts", 0)))
                    self._notify("CatOS 模擬盤：自動調倉中途停下", st["error"])
                did = f"rebalance:{trigger}:{'ok' if ok else 'halted'}"
            except Exception as exc:
                LOG.warning("portfolio auto rebalance failed", exc_info=True)
                st = self.state()
                msg = str(exc) or type(exc).__name__
                st["error"] = msg[:500]
                st["last_result"] = {"ts": _iso(now), "trigger": trigger, "ok": False, "error": msg[:500]}
                retry_at = _iso(now + timedelta(minutes=RETRY_MINUTES))
                st["daily_next_retry_at" if trigger == "daily" else "pending_next_retry_at"] = retry_at
                if trigger == "daily" and pending_run:
                    st["pending_next_retry_at"] = retry_at
                used = int(st.get("daily_attempts" if trigger == "daily" else "pending_attempts", 0))
                st["attempts"] = max(int(st.get("daily_attempts", 0)), int(st.get("pending_attempts", 0)))
                left = MAX_DAILY_ATTEMPTS - used
                self._notify(
                    "CatOS 模擬盤：自動調倉失敗",
                    f"{msg[:300]}（今天還會再試 {max(0, left)} 次）" if left > 0 else f"{msg[:300]}（今天不再重試，等你處理）",
                )
                did = f"rebalance:{trigger}:error"
            self._save(st)
            return did

        # R1 B10 (2026-12-08): the cadence follows the last ATTEMPT, but ``last_monitor_at`` /
        # ``last_monitor_ok_at`` move only after a successful account read (the soak guard checks them).
        last_mon = st.get("last_monitor_attempt_at") or st.get("last_monitor_at")
        mon_due = True
        if last_mon:
            try:
                mon_due = (now - datetime.strptime(last_mon, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)).total_seconds() >= MONITOR_SECONDS
            except ValueError:
                mon_due = True
        if (any_active or owned) and mon_due:
            st["last_monitor_attempt_at"] = _iso(now)
            self._save(st)
            view: dict[str, Any] | None = None
            try:
                view = self.refresh_account()
                st = self.state()
                st.pop("monitor_error", None)
                st["last_monitor_at"] = _iso(now)
                st["last_monitor_ok_at"] = _iso(now)
                did = "monitor:ok"
            except Exception as exc:
                LOG.warning("portfolio account monitor failed", exc_info=True)
                st = self.state()
                st["monitor_error"] = (str(exc) or type(exc).__name__)[:300]
                st["monitor_error_at"] = _iso(now)
                did = "monitor:error"
            self._save(st)
            # P0-2: the monitor read the live equity and updated the Taipei-day risk state; a hard-line
            # breach flattens this engine's positions now (not at the next 08:05) and engages the switch.
            # When in needs_reconcile, keep monitor running; if monitor sees positions again (clearing nr), resume flatten!
            risk = (view or {}).get("risk") if isinstance(view, dict) else None
            nr_after = self._needs_reconcile()
            if nr_before is not None and nr_after is None and lock_reason is not None and self.emergency_flatten is not None and self._owned_positions():
                did = self._run_emergency(self.state(), now, lock_reason, engage=False)
            elif (
                nr_after is None
                and isinstance(risk, dict)
                and risk.get("hard_latched")
                and self.emergency_flatten is not None
                and (self._owned_positions() or risk.get("newly_hard_latched"))
            ):
                did = self._run_emergency(
                    self.state(), now, "hard_daily_loss_latched", engage=bool(risk.get("newly_hard_latched"))
                )
        # The account read above takes seconds: look at the lock again before starting the tail guard scan.
        preempted = False
        if lock_reason is None:
            lock_reason = self._lock_reason()
            preempted = lock_reason is not None and not (did or "").startswith("emergency:")
        # B1 spec 2.2: run 4H closed-bar altcoin-short stop & delisting/funding-interval scan once per 4H close.
        if self.check_tail_guard is not None and lock_reason is None:
            alt_shorts = directional_alt_short_qty(instances, owned) if owned else {}
            prev_tg = self.get_store().kv_get("tail_guard_status_v1") or {}
            has_stale_restricted = bool(prev_tg.get("restricted_insts")) if isinstance(prev_tg, dict) else False
            if alt_shorts or has_stale_restricted:
                boundary_ms = latest_closed_4h_boundary_ms(now)
                last_b = st.get("last_tail_guard_4h_ms")
                if last_b is None or int(last_b) < boundary_ms:
                    try:
                        tg_res = self.check_tail_guard()
                        st = self.state()
                        res_d = tg_res if isinstance(tg_res, dict) else {}
                        preempted = bool(res_d.get("preempted"))
                        if not preempted:
                            ready = bool(res_d.get("all_boundary_ready", True)) and not bool(res_d.get("halted"))
                            if ready:
                                st["last_tail_guard_4h_ms"] = boundary_ms
                                st.pop("tail_guard_error", None)
                            else:
                                st["tail_guard_error"] = (
                                    f"retry_pending: halted={bool(res_d.get('halted'))}"
                                    f" states={res_d.get('inst_states') or {}}"
                                )[:300]
                            st["last_tail_guard_at"] = _iso(now)
                            self._save(st)
                            actions = list(res_d.get("actions") or [])
                            if actions:
                                self._notify(
                                    "CatOS 模擬盤：山寨空頭尾部防線觸發",
                                    f"已處理 {len(actions)} 筆（{', '.join(str(a.get('inst_id')) for a in actions[:4])}）。",
                                )
                            did = did or (f"tail_guard:{len(actions)}" if ready else "tail_guard:retry")
                    except Exception as exc:
                        LOG.warning("portfolio tail guard check failed", exc_info=True)
                        st = self.state()
                        st["tail_guard_error"] = (str(exc) or type(exc).__name__)[:300]
                        self._save(st)
        if preempted:
            # Locked since the tick began: start it over so the flatten runs now, not after another tick interval
            # (30 s embedded, 5 s daemon). Once only, and outside the ``try`` above so its errors reach the caller.
            if not _preempt_retried:
                return self.tick(now_utc, _preempt_retried=True) or did
            LOG.warning("tail guard preempted again after a restart; leaving it to the next tick")
            return did or "tail_guard:preempted"
        return did

    def public_status(self, instances: dict[str, dict[str, Any]], now_utc: datetime | None = None) -> dict[str, Any]:
        out = scheduler_public_status(
            self.state(),
            instances,
            now_utc,
            enabled=self.owner,
            thread_alive=bool(self._thread and self._thread.is_alive()),
            tick_error=self.last_tick_error,
        )
        out["mode"] = self.mode
        return out


def scheduler_public_status(
    st: dict[str, Any],
    instances: dict[str, dict[str, Any]],
    now_utc: datetime | None = None,
    *,
    enabled: bool,
    thread_alive: bool,
    tick_error: str | None,
) -> dict[str, Any]:
    """Scheduler status from its persisted state (``portfolio_scheduler_v1``).

    2026-12-07 Phase B: a module function so the web process can show the standalone daemon's schedule from
    the shared SQLite without owning the scheduler; the embedded thread uses it too (same contract).
    """
    now = now_utc or _now_utc()
    today = taipei_day(now)
    same_day = st.get("attempts_day") == today
    any_running = any(r.get("state") == "running" for r in instances.values())
    any_pending = any(r.get("pending_run") for r in instances.values())
    candidates: list[str] = []
    if any_running:
        daily_retry = st.get("daily_next_retry_at") or (st.get("next_retry_at") if "daily_attempts" not in st else None)
        if same_day and daily_retry and st.get("last_auto_run_day") != today and int(st.get("daily_attempts", st.get("attempts", 0))) < MAX_DAILY_ATTEMPTS:
            candidates.append(daily_retry)
        else:
            candidates.append(_iso(next_daily_run(now, last_run_day=st.get("last_auto_run_day"))))
    if any_pending and same_day and st.get("pending_next_retry_at") and int(st.get("pending_attempts", 0)) < MAX_DAILY_ATTEMPTS:
        candidates.append(st["pending_next_retry_at"])
    nxt_s = min(candidates) if candidates else None
    return {
        "enabled": enabled,
        "thread_alive": thread_alive,
        "daily_run_time_taipei": f"{DAILY_RUN_HM[0]:02d}:{DAILY_RUN_HM[1]:02d}",
        "next_run_at": nxt_s,
        "last_auto_run_day": st.get("last_auto_run_day"),
        "last_result": st.get("last_result"),
        "error": st.get("error"),
        "attempts_today": st.get("attempts", 0) if same_day else 0,
        "max_attempts": MAX_DAILY_ATTEMPTS,
        "last_monitor_at": st.get("last_monitor_at"),
        "last_monitor_ok_at": st.get("last_monitor_ok_at") or st.get("last_monitor_at"),
        "last_monitor_attempt_at": st.get("last_monitor_attempt_at"),
        "monitor_error": st.get("monitor_error"),
        "tick_error": tick_error,
        "last_emergency": st.get("last_emergency"),
        "emergency_needs_reconcile": st.get("emergency_needs_reconcile"),
        "trading_locked": st.get("trading_locked"),
    }


def sleep_ms(ms: int) -> None:  # pragma: no cover - small helper for manual scripts
    time.sleep(ms / 1000)
