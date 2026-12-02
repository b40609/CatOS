"""CatOS Lite: minimal, headless, Decimal-only target-position execution engine."""

from .broker import CATOS_ORDER_TAG, AccountSnapshot, BBO, BrokerAdapter, OrderResult, PaperBroker, assert_mode_authorized
from .reconciler import ReconcileConfig, ReconcileOutcome, RiskState, reconcile_targets
from .strategies import (
    ALL_10_SWAPS,
    CARRY_3_COINS,
    TREND_9_SWAPS,
    DailyBar,
    TargetAllocation,
    compute_core_tsmom_1d,
    compute_donchian_ensemble_9,
    compute_spot_swap_carry_3,
    compute_xsmom_14d_stagger7,
)

__all__ = [
    "ALL_10_SWAPS",
    "AccountSnapshot",
    "BBO",
    "BrokerAdapter",
    "CARRY_3_COINS",
    "CATOS_ORDER_TAG",
    "DailyBar",
    "OrderResult",
    "PaperBroker",
    "ReconcileConfig",
    "ReconcileOutcome",
    "RiskState",
    "TREND_9_SWAPS",
    "TargetAllocation",
    "assert_mode_authorized",
    "compute_core_tsmom_1d",
    "compute_donchian_ensemble_9",
    "compute_spot_swap_carry_3",
    "compute_xsmom_14d_stagger7",
    "reconcile_targets",
]
