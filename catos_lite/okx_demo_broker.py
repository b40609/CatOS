"""Backward-compatible facade for CatOS-Lite OKX Demo Broker & Execution Service.

All implementation now lives in five acyclic, single-responsibility submodules:
  - ``okx_demo_types``: constants, allowlists, types, quantizers, credential path & lock checks
  - ``okx_demo_client``: ``OkxDemoBroker``, 1Dutc candle backfill, signal freshness, ``connect_okx_demo``
  - ``okx_demo_store``: ``DemoExecutionStore`` SQLite WAL execution & risk ledger
  - ``okx_demo_reconcile``: ownership audit, ADL bill reconciliation, order recovery, preflight, roundtrip
  - ``okx_demo_execution``: proportional stress scale, ``execute_demo_rebalance``, Kill-Switch & flatten

Re-exports 100% of historical public and private symbols and propagates ``mock.patch`` / ``monkeypatch``
attribute overrides onto the owning submodules so existing callers and tests require zero changes.
"""

from __future__ import annotations

import sys
import types

from . import (
    okx_demo_client as _okx_demo_client,
)
from . import (
    okx_demo_execution as _okx_demo_execution,
)
from . import (
    okx_demo_reconcile as _okx_demo_reconcile,
)
from . import (
    okx_demo_store as _okx_demo_store,
)
from . import (
    okx_demo_types as _okx_demo_types,
)
from .broker import (
    BBO,
    CATOS_ORDER_TAG,
    AccountSnapshot,
    OrderResult,
    assert_mode_authorized,
    make_cl_ord_id,
)
from .config import STRATEGY_IDS, LitePortfolioConfig
from .ledger import DAY_MS, MarketSeriesStore
from .okx_demo_client import (
    OkxDemoBroker,
    _backfill_closed_daily_bars,
    _fmt_day_ms,
    _trailing_contiguous_days,
    check_market_signal_freshness,
    connect_okx_demo,
    refresh_market_snapshot_from_okx,
)
from .okx_demo_execution import (
    HARD_KS_PENDING_KV,
    HARD_KS_RECORD_KV,
    _emergency_rebalance_result,
    _engage_shared_kill_switch,
    _engage_shared_kill_switch_record,
    _find_proportional_stress_scale,
    _note_hard_ks,
    _project_dry_owned,
    directional_short_book,
    emergency_flatten_and_lock,
    engine_visible_positions,
    ensure_hard_kill_switch,
    execute_demo_rebalance,
    flatten_demo_account,
    hard_latch_rearm_block,
    project_planned_positions,
)
from .okx_demo_reconcile import (
    _is_order_not_found_error,
    _record_from_fills,
    _resolve_not_found_order,
    _sum_qty_maps,
    audit_demo_ownership,
    preflight_demo_account,
    reconcile_unresolved_demo_orders,
    run_demo_min_roundtrip_test,
    sync_position_adjustments,
)
from .okx_demo_store import DemoExecutionStore
from .okx_demo_types import (
    _CL_ORD_RE,
    _CRED_LABELS,
    _CRED_LINE_RE,
    _GET_PATHS,
    _INST_RE,
    _POST_PATHS,
    _PUBLIC_PREFIXES,
    _RUN_KEY_LOCK,
    ACCOUNT_REV_KV,
    ACCOUNTING_CTX,
    ADL_SUBTYPE_SIDE,
    ALGO_ORDER_TYPES,
    CANDLE_FIRST_PAGE_LIMIT,
    CANDLE_NEXT_PAGE_LIMIT,
    CREDENTIALS_ENV,
    DEFAULT_POST_ONLY_ROUNDS,
    DEFAULT_POST_ONLY_WAIT_S,
    DEMO_HOST,
    FILLS_CONFIRM_MAX_AGE_S,
    FILLS_CONFIRM_MIN_AGE_S,
    FILLS_PAGE_LIMIT,
    HUNDRED,
    KILL_SWITCH_ACTOR,
    MAX_BODY,
    MAX_CANDLE_BACKFILL_PAGES,
    MAX_SIGNAL_LOOKBACK_DAYS,
    MIN_CONTIGUOUS_SIGNAL_DAYS,
    MIN_INTERVAL_S,
    ONE,
    ORDER_NOT_FOUND_CODE,
    PERMISSION_REJECT_CODE,
    PORTFOLIO_CREDENTIALS_ENV,
    POSITION_ADJUSTMENT_BILL_TYPES,
    SIMULATED_HEADER,
    SQLITE_BUSY_TIMEOUT_MS,
    SUBMIT_FILLS_CHECKS,
    SUBMIT_FILLS_WAIT_S,
    SUBMITTING_NOT_FOUND_MIN_AGE_S,
    TAIPEI_TZ,
    TIMEOUT_S,
    TWO,
    ZERO,
    BillList,
    D,
    DemoBrokerError,
    DemoCredentials,
    DirectHttpsSender,
    HttpSender,
    InstrumentSpec,
    OkxDemoApiError,
    QuantizedOrder,
    _dec,
    _fmt_dec,
    _iso_stamp,
    _main_bot_lock_held,
    _next_run_key,
    _parse_text_credentials,
    _raise_broker_cred_error,
    _sign_okx,
    _taipei_today,
    align_carry_pair_orders,
    align_price_to_tick,
    floor_to_step,
    load_demo_credential_sets,
    quantize_single_order,
    resolve_credentials_path,
    resolve_main_bot_accounts_dir,
    taipei_day_start_utc,
)
from .reconciler import (
    ReconcileConfig,
    RiskState,
    _execute_maker_chase,
    is_kill_switch_engaged,
    reconcile_targets,
)
from .risk import evaluate_config_and_stress
from .strategies import ALL_10_SWAPS, CARRY_3_COINS, DailyBar, TargetAllocation

__all__ = [
    "ACCOUNTING_CTX",
    "ACCOUNT_REV_KV",
    "ADL_SUBTYPE_SIDE",
    "ALGO_ORDER_TYPES",
    "ALL_10_SWAPS",
    "BBO",
    "CANDLE_FIRST_PAGE_LIMIT",
    "CANDLE_NEXT_PAGE_LIMIT",
    "CARRY_3_COINS",
    "CATOS_ORDER_TAG",
    "CREDENTIALS_ENV",
    "DAY_MS",
    "DEFAULT_POST_ONLY_ROUNDS",
    "DEFAULT_POST_ONLY_WAIT_S",
    "DEMO_HOST",
    "FILLS_CONFIRM_MAX_AGE_S",
    "FILLS_CONFIRM_MIN_AGE_S",
    "FILLS_PAGE_LIMIT",
    "HARD_KS_PENDING_KV",
    "HARD_KS_RECORD_KV",
    "HUNDRED",
    "KILL_SWITCH_ACTOR",
    "MAX_BODY",
    "MAX_CANDLE_BACKFILL_PAGES",
    "MAX_SIGNAL_LOOKBACK_DAYS",
    "MIN_CONTIGUOUS_SIGNAL_DAYS",
    "MIN_INTERVAL_S",
    "ONE",
    "ORDER_NOT_FOUND_CODE",
    "PERMISSION_REJECT_CODE",
    "PORTFOLIO_CREDENTIALS_ENV",
    "POSITION_ADJUSTMENT_BILL_TYPES",
    "SIMULATED_HEADER",
    "SQLITE_BUSY_TIMEOUT_MS",
    "STRATEGY_IDS",
    "SUBMITTING_NOT_FOUND_MIN_AGE_S",
    "SUBMIT_FILLS_CHECKS",
    "SUBMIT_FILLS_WAIT_S",
    "TAIPEI_TZ",
    "TIMEOUT_S",
    "TWO",
    "ZERO",
    "_CL_ORD_RE",
    "_CRED_LABELS",
    "_CRED_LINE_RE",
    "_GET_PATHS",
    "_INST_RE",
    "_POST_PATHS",
    "_PUBLIC_PREFIXES",
    "_RUN_KEY_LOCK",
    "_RUN_KEY_SEQ",  # noqa: F822 - live-delegated via _FacadeModule.__getattr__
    "AccountSnapshot",
    "BillList",
    "D",
    "DailyBar",
    "DemoBrokerError",
    "DemoCredentials",
    "DemoExecutionStore",
    "DirectHttpsSender",
    "HttpSender",
    "InstrumentSpec",
    "LitePortfolioConfig",
    "MarketSeriesStore",
    "OkxDemoApiError",
    "OkxDemoBroker",
    "OrderResult",
    "QuantizedOrder",
    "ReconcileConfig",
    "RiskState",
    "TargetAllocation",
    "_backfill_closed_daily_bars",
    "_dec",
    "_emergency_rebalance_result",
    "_engage_shared_kill_switch",
    "_engage_shared_kill_switch_record",
    "_execute_maker_chase",
    "_find_proportional_stress_scale",
    "_fmt_day_ms",
    "_fmt_dec",
    "_is_order_not_found_error",
    "_iso_stamp",
    "_main_bot_lock_held",
    "_next_run_key",
    "_note_hard_ks",
    "_parse_text_credentials",
    "_project_dry_owned",
    "_raise_broker_cred_error",
    "_record_from_fills",
    "_resolve_not_found_order",
    "_sign_okx",
    "_sum_qty_maps",
    "_taipei_today",
    "_trailing_contiguous_days",
    "align_carry_pair_orders",
    "align_price_to_tick",
    "assert_mode_authorized",
    "audit_demo_ownership",
    "check_market_signal_freshness",
    "connect_okx_demo",
    "directional_short_book",
    "emergency_flatten_and_lock",
    "engine_visible_positions",
    "ensure_hard_kill_switch",
    "evaluate_config_and_stress",
    "execute_demo_rebalance",
    "flatten_demo_account",
    "floor_to_step",
    "hard_latch_rearm_block",
    "is_kill_switch_engaged",
    "load_demo_credential_sets",
    "make_cl_ord_id",
    "preflight_demo_account",
    "project_planned_positions",
    "quantize_single_order",
    "reconcile_targets",
    "reconcile_unresolved_demo_orders",
    "refresh_market_snapshot_from_okx",
    "resolve_credentials_path",
    "resolve_main_bot_accounts_dir",
    "run_demo_min_roundtrip_test",
    "sync_position_adjustments",
    "taipei_day_start_utc",
]

_SUBMODULES = (
    _okx_demo_types,
    _okx_demo_client,
    _okx_demo_store,
    _okx_demo_reconcile,
    _okx_demo_execution,
)
_LIVE_ATTRS: dict[str, types.ModuleType] = {
    "_RUN_KEY_SEQ": _okx_demo_types,
}
_LIVE_RESTORE: dict[str, list[object]] = {}
_SUBMOD_RESTORE: dict[str, list[dict[types.ModuleType, object]]] = {}
_MAX_RESTORE_DEPTH = 32


class _FacadeModule(types.ModuleType):
    """Propagate monkeypatch / mock.patch overrides and restores between facade and owning submodules."""

    def __getattr__(self, name: str) -> object:
        owner = _LIVE_ATTRS.get(name)
        if owner is not None:
            return getattr(owner, name)
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

    def __setattr__(self, name: str, value: object) -> None:
        owner = _LIVE_ATTRS.get(name)
        if owner is not None:
            prev = getattr(owner, name)
            stack = _LIVE_RESTORE.setdefault(name, [])
            stack.append(prev)
            if len(stack) > _MAX_RESTORE_DEPTH:
                del stack[:-_MAX_RESTORE_DEPTH]
            setattr(owner, name, value)
            return

        was_present = name in self.__dict__
        if not was_present and not (name.startswith("__") and name.endswith("__")):
            saved = {submod: submod.__dict__[name] for submod in _SUBMODULES if name in submod.__dict__}
            if saved and any(old is not value for old in saved.values()):
                stack_sub = _SUBMOD_RESTORE.setdefault(name, [])
                stack_sub.append(saved)
                if len(stack_sub) > _MAX_RESTORE_DEPTH:
                    del stack_sub[:-_MAX_RESTORE_DEPTH]
        super().__setattr__(name, value)
        if not (name.startswith("__") and name.endswith("__")):
            for submod in _SUBMODULES:
                if name in submod.__dict__:
                    setattr(submod, name, value)

    def __delattr__(self, name: str) -> None:
        owner = _LIVE_ATTRS.get(name)
        if owner is not None:
            stack = _LIVE_RESTORE.get(name)
            if stack:
                setattr(owner, name, stack.pop())
                if not stack:
                    _LIVE_RESTORE.pop(name, None)
                return
            raise AttributeError(f"module {__name__!r} attribute {name!r} cannot be deleted")

        super().__delattr__(name)
        stack_sub = _SUBMOD_RESTORE.get(name)
        if stack_sub:
            saved = stack_sub.pop()
            if not stack_sub:
                _SUBMOD_RESTORE.pop(name, None)
            for submod, old_value in saved.items():
                setattr(submod, name, old_value)


sys.modules[__name__].__class__ = _FacadeModule
