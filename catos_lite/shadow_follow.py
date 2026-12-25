"""Shadow Follow Engine & Pre-registered WEAK Follow Gate for CatOS.

Completely isolated from the live OKX Demo portfolio ledger (``lite_demo.sqlite3``):
  - Persists to its own SQLite WAL database (``shadow_follow.sqlite3``).
  - Zero private exchange orders, zero credential reads, live trading hard-locked.
  - Runs the rescued V2 4-core portfolio (``v2_4core_carver_idm``), the first-batch WEAK
    candidates (``v2_funding_panic_long`` and ``crowding_short_only``), and Phase 3 folder
    strategy slots (``folder:example-sma-cross@4h``) against real OKX public candles/funding
    or the local 5-year OKX archive.
  - Enforces the institutionalized WEAK Follow Gate in code:
      * Registration gate (``shadow_gate``): FAIL blacklist, tier caps, frozen parameters, no revival of a
        killed strategy
      * Altcoin single-coin short hard cap <= 8.0% NAV (WEAK) / 10.0% NAV (portfolio)
      * Objective function includes turnover & engagement while keeping net-after-cost EV > 0 floor
      * Pre-registered criteria: K1, K2 and K4 are evaluated on every tick. K3 needs measured bid/ask cost
        (``live_okx`` fills) and K5 needs enough three-core drawdown days; until then ``objective.kill_checks``
        says ``not_evaluated``. K5 is a review-day flag and never kills by itself.
  - Trades at most once per closed bar, books realized funding from the archive, and never lets a price move
    back in time. Stale, missing or partial data blocks the tick without touching positions (``shadow_data``).
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Context, Decimal, FloatOperation, ROUND_HALF_EVEN, localcontext
import importlib
import json
import os
from pathlib import Path
import sqlite3
import time
from typing import Any, Callable, Sequence
from urllib.request import Request, urlopen

from .folder_adapter import (
    DEFAULT_SWAP_SPECS,
    TIMEFRAME_MS,
    FolderSlotSpec,
    VirtualSlotPosition,
    apply_folder_risk_boundary,
    evaluate_folder_slot,
    fetch_okx_public_candles,
    load_local_archive_candles,
    update_opened_at_ms,
    validate_closed_candles,
    verify_folder_slot_integrity,
)
from .ledger import DAY_MS, MarketSeriesStore
from .shadow_data import (
    ArchiveTape,
    LiveQuote,
    SlotMarket,
    archive_signature,
    check_daily_window,
    last_closed_day_index,
    parse_live_quotes,
    stress_correlation,
    utc_label,
)
from .shadow_gate import (
    DEFAULT_BASE_NAV_USDT,
    FAIL_BLACKLIST_TOKENS,
    MIN_SLOT_EQUITY_USDT,
    PROBE_TOTAL_MAX_ALLOC_PCT,
    WEAK_SINGLE_SLOT_MAX_ALLOC_PCT,
    WEAK_TOTAL_MAX_ALLOC_PCT,
    assert_lineage_not_killed,
    assert_not_fail_blacklisted,
    frozen_params,
    require_base_nav,
    validate_allocation,
)
from .strategies import ALL_10_SWAPS
from .strategy_approval import StrategyApprovalLedger
from .tail_guard import is_alt_swap

D = Decimal
ZERO = D("0")
ONE = D("1")
HUNDRED = D("100")
BPS = D("10000")

ACCOUNTING_CTX = Context(prec=50, rounding=ROUND_HALF_EVEN, Emin=-99, Emax=99)
ACCOUNTING_CTX.traps[FloatOperation] = True

# ------------------------------------------------------------------ Institutionalized WEAK Gate Constants

WEAK_ALT_SHORT_CAP_PCT = D("8.0")
PORTFOLIO_ALT_SHORT_CAP_PCT = D("10.0")
PORTFOLIO_SINGLE_COIN_CAP_PCT = D("25.0")
PORTFOLIO_TOTAL_SHORT_CAP_PCT = D("35.0")

MIN_FOLLOW_DAYS = 60
MIN_FOLLOW_TRADES = 30
# Review days count from the day a slot is registered, so resetting the ledger restarts the 60-day window.
FIRST_REVIEW_AFTER_DAYS = 30
FINAL_REVIEW_AFTER_DAYS = 60
# A slot still short of the minimum window on this day goes to the owner instead of being watched forever.
EXTENDED_REVIEW_AFTER_DAYS = 120
MANUAL_REVIEW = "manual_review"
OWNER = "KAI / CatOS Mainline"

SHADOW_FEE_BPS = D("5.0")
SHADOW_SLIPPAGE_BPS = D("2.0")
MIN_REBALANCE_USDT = D("1.0")
COST_DRIFT_KILL_BPS = D("10.0")
COST_DRIFT_MIN_TRADES = 5
DEFAULT_MDD_KILL_FACTOR = D("1.5")
DEFAULT_NO_BASELINE_MDD_PCT = D("15.0")
STRESS_DRAWDOWN_PCT = D("5.0")
STRESS_CORR_LIMIT = D("0.60")
STRESS_MIN_DAYS = 20

PRICE_SOURCES = ("local_archive", "live_okx")
# Slots written before funding, independent trades and price timestamps were tracked cannot be judged.
ACCOUNTING_VERSION = 2
LAST_RUN_SQL = "SELECT COALESCE(MAX(id), 0) FROM shadow_runs WHERE slot_id=?"
# Any of these after registration means the pinned strategy or its approval is no longer what was registered (K4).
INTEGRITY_KILL_REASONS = frozenset(
    {
        "source_hash_mismatch",
        "manifest_hash_mismatch",
        "source_changed_during_execution",
        "invalid_source_encoding",
        "file_too_large",
        "ast_audit_failed",
        "folder_missing",
        "files_missing",
        "symlink_forbidden",
        "path_escape",
        "invalid_manifest",
        "strategy_id_mismatch",
        "lookback_out_of_range",
        "approval_ledger_missing",
        "approval_chain_corrupt",
        "approval_missing_or_revoked",
        "approval_hash_mismatch",
    }
)

WEAK_GATE_POLICY: dict[str, Any] = {
    "policy_version": "2026-12-22-v2",
    "owner": OWNER,
    "registered_at": "2026-12-21",
    "accounting_version": ACCOUNTING_VERSION,
    "first_review_after_days": FIRST_REVIEW_AFTER_DAYS,
    "final_review_after_days": FINAL_REVIEW_AFTER_DAYS,
    "extended_review_after_days": EXTENDED_REVIEW_AFTER_DAYS,
    "live_locked": True,
    "execution_scope": "shadow_paper_only",
    "tiers": {
        "pass_candidate": "回測與組合閘門通過之救援／主線候選（獨立模擬盤影子對照）",
        "weak": "新增中間級：扣費期望為正、低相關或對沖衛星、過尾部防線與防前視檢查，但單兵未達獨立上線門檻；凍結參數進模擬盤跟跑觀察",
        "fail": "永久結案淘汰（2,855 次審計 16 家族），嚴禁入選跟跑或調參復活",
        "probe": "Phase 3 資料夾策略 Adapter 管線驗證範例槽（非投資建議）",
    },
    "weak_entry_rules": {
        "net_ev_after_cost": "> 0 (hard floor, non-negotiable)",
        "oos_net_sharpe_min": "0.30",
        "max_corr_with_3core": "0.30",
        "parameter_freeze": True,
        "tail_guards_required": ["close_stop", "alt_short_cap_8_to_10pct", "regime_or_crowd_filter"],
        "fail_blacklist_enforced": True,
    },
    "caps": {
        "weak_single_slot_max_alloc_pct": str(WEAK_SINGLE_SLOT_MAX_ALLOC_PCT),
        "weak_total_max_alloc_pct": str(WEAK_TOTAL_MAX_ALLOC_PCT),
        "probe_total_max_alloc_pct": str(PROBE_TOTAL_MAX_ALLOC_PCT),
        "weak_alt_short_single_coin_cap_pct": str(WEAK_ALT_SHORT_CAP_PCT),
        "portfolio_alt_short_single_coin_cap_pct": str(PORTFOLIO_ALT_SHORT_CAP_PCT),
        "portfolio_single_coin_cap_pct": str(PORTFOLIO_SINGLE_COIN_CAP_PCT),
        "portfolio_total_short_cap_pct": str(PORTFOLIO_TOTAL_SHORT_CAP_PCT),
    },
    "follow_window": {
        "min_days": MIN_FOLLOW_DAYS,
        "min_trades": MIN_FOLLOW_TRADES,
        "max_days": EXTENDED_REVIEW_AFTER_DAYS,
        "rule": "60 天且 30 筆，取較晚達成者",
        "extension": "登記日 +120 天仍未同時達到 60 天與 30 筆：停止自動 K2 裁決，交 KAI 人工裁決；K1／K3／K4 照常",
        "day": "首次有效 K 棒之後，有新收盤 K 棒且資料完整的不同 UTC 日數（不是 K 棒數）",
        "trade": "獨立有效交易＝一次完整進出場（平倉或反手），不含同方向調倉",
    },
    "objective_function": {
        "hard_floor": "net_ev_after_cost > 0 AND net_return_pct > 0 (after min window)",
        "formula": "0.50*NetSharpe_adj + 0.25*Diversification + 0.15*Engagement - 0.10*TurnoverPenalty",
        "target_daily_turnover_max": "0.35",
        "target_switches_per_30d_min": 2,
    },
    "kill_criteria": [
        {"id": "K1_MDD_BREACH", "rule": "跟跑累積回撤 > 1.5x 事前登記歷史 MDD（無基線硬頂 15%）"},
        {"id": "K2_NET_EV_BREACH", "rule": "滿 60 天且 30 筆獨立交易後，扣費與資金費後淨期望 <= 0 或淨報酬 <= 0%"},
        {"id": "K3_COST_DRIFT", "rule": "實測平均單邊成本（手續費＋即時買賣價差一半）> 10 bps、>= 5 筆且淨損益 <= 0；無即時報價成交則不評"},
        {"id": "K4_RISK_OR_INTEGRITY", "rule": "調倉後山寨空頭仍穿透上限、策略檔案與登記時不符、核准撤銷或核准紀錄損毀"},
        {"id": "K5_CORR_BREAKDOWN", "rule": "WEAK 保護／對沖腿於主三核回撤 >= 5% 期間相關性 > +0.60：只標記並保留到檢視日由 KAI 裁決，不自動淘汰；重疊不足 20 天不評"},
    ],
    "promotion_criteria": {
        "to_demo_small_slot": "滿 60 天且 >= 30 筆、0 Kill、淨 Sharpe >= 0.50、淨期望 > 0、組合 Sharpe +0.05 或 MDD -1.0%",
        "to_live": "實盤維持程式層硬鎖，須使用者另外逐次明確授權，不得自動升級",
    },
    "first_batch_weak_roster": [
        "v2_funding_panic_long",
        "crowding_short_only",
    ],
    "fail_blacklist_tokens": list(FAIL_BLACKLIST_TOKENS),
}


def _now_utc_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _d(val: Any, default: Decimal = ZERO) -> Decimal:
    try:
        if val is None or val == "":
            return default
        return D(str(val))
    except (ArithmeticError, ValueError, TypeError):
        return default


def _now_ms() -> int:
    return int(time.time() * 1000)


def _extended_review_date(created_at: str) -> date:
    return date.fromisoformat(created_at[:10]) + timedelta(days=EXTENDED_REVIEW_AFTER_DAYS)


def _utc_day(bar_close_ms: int) -> int:
    """UTC day a bar belongs to; a bar closing at 00:00 still belongs to the day before."""
    return (int(bar_close_ms) - 1) // DAY_MS


def _sign(qty: Decimal) -> int:
    return (qty > ZERO) - (qty < ZERO)


def _add(track: dict[str, Any], key: str, amount: Decimal) -> None:
    track[key] = str(round(_d(track.get(key)) + amount, 6))


def _alt_short_cap_pct(gate_tier: str) -> Decimal:
    return WEAK_ALT_SHORT_CAP_PCT if gate_tier == "weak" else PORTFOLIO_ALT_SHORT_CAP_PCT


def _accounting_version(config_json: str) -> int:
    return int(json.loads(config_json).get("accounting_version") or 1)


# ------------------------------------------------------------------ Crowding Short-Only (WEAK #2)

def compute_crowding_short_only_targets(
    funding_history_by_sym: dict[str, list[Decimal | None]],
    closes_by_sym: dict[str, list[Decimal]],
    *,
    equity_usdt: Decimal,
    coins: tuple[str, ...] = ALL_10_SWAPS,
    top_short_k: int = 2,
    min_daily_funding_rate: Decimal = D("0.0003"),  # > 3 bps/day (~11% APR crowded longs)
    alt_short_cap_pct: Decimal = WEAK_ALT_SHORT_CAP_PCT,
    max_gross_short_leverage: Decimal = D("0.30"),
) -> tuple[bool, str, dict[str, Decimal]]:
    """Pure-Decimal crowding short-only hedge leg (12-16 Pkg 1 WEAK satellite).

    Enforces all three redlines from ``strategy-research-synthesis-and-gates.md`` §2.4.2:
      1. A day of funding that is ``None`` returns ``(False, "blocked:...", {})`` -> caller skips
         rebalance rather than sending an empty target dict to flatten positions.
      2. Deterministic tie-breaking via ``(-funding_score, sym)`` (Gate 5).
      3. Altcoin single-coin short hard cap <= 8% NAV (<= 10% NAV ceiling).
    """
    with localcontext(ACCOUNTING_CTX):
        if equity_usdt <= ZERO:
            return False, "blocked:non_positive_equity", {}

        scored: list[tuple[Decimal, str, Decimal]] = []
        valid_coins = 0
        for sym in coins:
            fhist = funding_history_by_sym.get(sym) or []
            chist = closes_by_sym.get(sym) or []
            if len(fhist) < 14 or len(chist) < 31:
                continue
            window = [r for r in fhist[-14:] if r is not None]
            if len(window) < 14:
                return False, f"blocked:missing_funding:{sym}", {}
            valid_coins += 1
            cur_3d = sum(window[-3:], ZERO) / D("3")
            base_14d = sum(window[:-3], ZERO) / D("11")
            # Only fade genuinely positive crowded funding; never go long distressed coins
            if cur_3d < min_daily_funding_rate:
                continue
            # Require crowding elevated above trailing baseline
            excess = cur_3d - base_14d
            if excess <= ZERO:
                continue
            # 30-day realized daily return vol for inverse-vol weighting
            rets = [(chist[i] / chist[i - 1]) - ONE for i in range(len(chist) - 30, len(chist)) if chist[i - 1] > ZERO]
            if len(rets) < 10:
                continue
            mu = sum(rets, ZERO) / D(len(rets))
            var = sum(((r - mu) * (r - mu) for r in rets), ZERO) / D(len(rets) - 1)
            vol = var.sqrt() if var > ZERO else D("0.04")
            scored.append((cur_3d + excess, sym, max(vol, D("0.01"))))

        if valid_coins < 4:
            return False, f"blocked:insufficient_funding_universe({valid_coins})", {}

        if not scored:
            return True, "ok:no_crowded_short_signal", {}

        # Gate 5 deterministic sort: highest crowding score first, tie-break alphabetically by symbol
        scored.sort(key=lambda item: (-item[0], item[1]))
        chosen = scored[:top_short_k]
        inv_sum = sum((ONE / v for _, _, v in chosen), ZERO)
        gross_budget = equity_usdt * max_gross_short_leverage
        alt_cap_usdt = equity_usdt * (alt_short_cap_pct / HUNDRED)

        targets: dict[str, Decimal] = {}
        for _, sym, v in chosen:
            raw_short = gross_budget * ((ONE / v) / inv_sum)
            if is_alt_swap(sym):
                raw_short = min(raw_short, alt_cap_usdt)
            notional = -round(raw_short, 2)
            if notional != ZERO:
                targets[sym] = notional
        return True, f"ok:shorted_{len(targets)}_crowded", targets


# ------------------------------------------------------------------ Objective & Kill Criteria Evaluator

def evaluate_objective_and_kill_criteria(
    *,
    gate_tier: str,
    initial_equity: Decimal,
    current_equity: Decimal,
    max_dd_pct: Decimal,
    baseline_mdd_pct: Decimal,
    cumulative_turnover: Decimal,
    total_fees_usdt: Decimal,
    signal_switches: int,
    trade_count: int,
    days_observed: int,
    integrity_blocked: bool = False,
    integrity_detail: str = "",
    traded_notional_usdt: Decimal | None = None,
    measured_cost_bps: Decimal | None = None,
    funding_settled: bool = True,
    stress_corr: Decimal | None = None,
    stress_days: int = 0,
    extension_expired: bool = False,
    awaiting_owner: bool = False,
    prior_review_flags: Sequence[str] = (),
) -> tuple[dict[str, Any], str, list[str]]:
    """Compute objective score (turnover + engagement + hard net-EV floor) and pre-registered kill flags.

    ``days_observed`` counts UTC days, ``trade_count`` completed round trips; equity is net of fees and funding.
    ``awaiting_owner`` means an earlier tick already handed the net-EV verdict (K2) to the owner.
    """
    with localcontext(ACCOUNTING_CTX):
        net_pnl = current_equity - initial_equity
        net_return_pct = ((net_pnl / initial_equity) * HUNDRED) if initial_equity > ZERO else ZERO
        net_ev_per_trade = (net_pnl / D(trade_count)) if trade_count > 0 else ZERO
        avg_daily_turnover = (cumulative_turnover / D(max(1, days_observed)))
        switches_per_30d = (D(signal_switches) * D("30") / D(max(1, days_observed)))
        traded_notional = cumulative_turnover * initial_equity if traded_notional_usdt is None else traded_notional_usdt
        realized_cost_bps = (
            (total_fees_usdt / traded_notional) * BPS if traded_notional > ZERO else ZERO
        )

        # Hard floor: net EV after cost must stay > 0 once the minimum observation window is met. Both limits
        # must be reached (policy section 2) and funding must be booked before the verdict is final.
        window_met = days_observed >= MIN_FOLLOW_DAYS and trade_count >= MIN_FOLLOW_TRADES
        owner_verdict = awaiting_owner or (extension_expired and not window_met)
        mature = window_met and funding_settled and not owner_verdict
        net_ev_floor_ok = (net_pnl > ZERO) if mature else (net_return_pct > D("-10.0"))

        # Normalized components for composite ranking (informational; never overrides hard floor)
        dd_ref = baseline_mdd_pct if baseline_mdd_pct > ZERO else DEFAULT_NO_BASELINE_MDD_PCT
        dd_limit = dd_ref * DEFAULT_MDD_KILL_FACTOR
        dd_ratio = (max_dd_pct / dd_ref) if dd_ref > ZERO else ZERO

        # Turnover penalty kicks in above 0.35 daily one-way turnover
        turnover_excess = max(ZERO, avg_daily_turnover - D("0.35"))
        turnover_penalty = min(ONE, turnover_excess * D("2"))
        engagement_score = min(ONE, switches_per_30d / D("4"))
        return_proxy = max(D("-1"), min(D("2"), net_return_pct / D("10")))
        diversification_bonus = D("0.8") if gate_tier == "weak" else D("0.5")

        composite = (
            D("0.50") * return_proxy
            + D("0.25") * diversification_bonus
            + D("0.15") * engagement_score
            - D("0.10") * turnover_penalty
        )

        kills: list[str] = []
        if max_dd_pct > dd_limit:
            kills.append(f"K1_MDD_BREACH:max_dd={round(max_dd_pct, 2)}%>limit={round(dd_limit, 2)}%")
        if mature and net_pnl <= ZERO:
            kills.append(f"K2_NET_EV_BREACH:mature_net_pnl={round(net_pnl, 4)}<=0")
        if (
            measured_cost_bps is not None
            and measured_cost_bps > COST_DRIFT_KILL_BPS
            and net_pnl <= ZERO
            and trade_count >= COST_DRIFT_MIN_TRADES
        ):
            kills.append(f"K3_COST_DRIFT:avg_cost_bps={round(measured_cost_bps, 2)}>10bps")
        if integrity_blocked:
            kills.append(f"K4_RISK_OR_INTEGRITY:{integrity_detail or 'integrity_or_risk_blocked'}")
        # K5 never kills. Once raised it stays for the review day, even if the correlation later drops.
        review_flags = list(prior_review_flags)
        stress_known = stress_corr is not None and stress_days >= STRESS_MIN_DAYS
        if gate_tier == "weak" and stress_known and stress_corr > STRESS_CORR_LIMIT:
            review_flags = [f"K5_CORR_BREAKDOWN:corr={round(stress_corr, 3)}>0.60,days={stress_days}"]

        if kills:
            kill_status = "killed"
        elif owner_verdict:
            kill_status = MANUAL_REVIEW
        else:
            kill_status = "ready_for_review" if mature else "watching"
        objective = {
            "net_pnl_usdt": str(round(net_pnl, 4)),
            "net_return_pct": str(round(net_return_pct, 3)),
            "net_ev_per_trade_usdt": str(round(net_ev_per_trade, 4)),
            "net_ev_floor_ok": bool(net_ev_floor_ok),
            "avg_daily_turnover": str(round(avg_daily_turnover, 4)),
            "turnover_penalty": str(round(turnover_penalty, 4)),
            "switches_per_30d": str(round(switches_per_30d, 2)),
            "engagement_score": str(round(engagement_score, 4)),
            "realized_cost_bps": str(round(realized_cost_bps, 2)),
            "max_dd_pct": str(round(max_dd_pct, 3)),
            "dd_kill_limit_pct": str(round(dd_limit, 2)),
            "dd_ratio": str(round(dd_ratio, 3)),
            "mature_window_met": bool(mature),
            "funding_settled": bool(funding_settled),
            "review_flags": review_flags,
            "kill_checks": {
                "K1": "evaluated",
                "K2": (
                    "evaluated"
                    if mature
                    else "not_evaluated:owner_verdict"
                    if owner_verdict
                    else "not_evaluated:window_not_mature"
                ),
                "K3": "evaluated" if measured_cost_bps is not None else "not_evaluated:no_live_quote_fills",
                "K4": "evaluated",
                "K5": (
                    "not_applicable"
                    if gate_tier != "weak"
                    else "evaluated"
                    if stress_known
                    else f"not_evaluated:stress_days={stress_days}<{STRESS_MIN_DAYS}_or_flat"
                ),
            },
            "composite_score": str(round(composite, 4)) if net_ev_floor_ok else "FLOOR_BREACHED",
        }
        return objective, kill_status, kills


# ------------------------------------------------------------------ Shadow Follow Engine (SQLite WAL)

@dataclass(frozen=True)
class ShadowSlotConfig:
    slot_id: str
    strategy_kind: str  # "v2_4core_carver_idm" | "v2_funding_panic_long" | "crowding_short_only" | "folder_adapter"
    gate_tier: str      # "pass_candidate" | "weak" | "probe"
    label: str
    alloc_pct: Decimal
    initial_equity_usdt: Decimal
    timeframe: str = "1d"
    max_leverage: Decimal = D("1.5")
    baseline_mdd_pct: Decimal = D("12.0")
    params: dict[str, Any] | None = None


class ShadowFollowEngine:
    """Isolated SQLite WAL shadow-follow portfolio engine for V2 4-core, WEAK candidates, and Phase 3 folders."""

    def __init__(
        self,
        *,
        project_root: Path,
        work_dir: Path,
        data_dir: Path | None = None,
        db_name: str = "shadow_follow.sqlite3",
        fetcher: Callable[[str], dict[str, Any]] | None = None,
        approval_ledger: StrategyApprovalLedger | None = None,
    ) -> None:
        self.project_root = Path(project_root).resolve()
        self.work_dir = Path(work_dir).resolve()
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.work_dir / db_name
        self.data_dir = (
            Path(data_dir).resolve()
            if data_dir is not None
            else (self.project_root / "data" / "okx" / "btcdom-research")
        )
        self._fetcher = fetcher
        self._approval_ledger = approval_ledger
        self._tape = ArchiveTape(self.data_dir)
        self._v2_provider: Any = None
        self._market_store_cache: MarketSeriesStore | None = None
        self._market_store_signature: tuple[tuple[str, int, int], ...] = ()
        self._init_db()

    @contextmanager
    def _conn(self):
        con = sqlite3.connect(str(self.db_path), timeout=15.0)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
        try:
            yield con
            con.commit()
        finally:
            con.close()

    def _init_db(self) -> None:
        with self._conn() as con:
            con.executescript(
                """
                CREATE TABLE IF NOT EXISTS shadow_slots (
                    slot_id TEXT PRIMARY KEY,
                    strategy_kind TEXT NOT NULL,
                    gate_tier TEXT NOT NULL,
                    label TEXT NOT NULL,
                    alloc_pct TEXT NOT NULL,
                    max_leverage TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    state TEXT NOT NULL,
                    baseline_mdd_pct TEXT NOT NULL,
                    review_date_mid TEXT NOT NULL,
                    review_date_final TEXT NOT NULL,
                    config_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS shadow_state (
                    slot_id TEXT PRIMARY KEY,
                    initial_equity_usdt TEXT NOT NULL,
                    equity_usdt TEXT NOT NULL,
                    hwm_equity_usdt TEXT NOT NULL,
                    current_dd_pct TEXT NOT NULL,
                    max_dd_pct TEXT NOT NULL,
                    realized_pnl_usdt TEXT NOT NULL,
                    unrealized_pnl_usdt TEXT NOT NULL,
                    total_fees_usdt TEXT NOT NULL,
                    total_funding_usdt TEXT NOT NULL,
                    cumulative_turnover TEXT NOT NULL,
                    signal_switches INTEGER NOT NULL,
                    trade_count INTEGER NOT NULL,
                    days_observed INTEGER NOT NULL,
                    last_bar_ms INTEGER,
                    positions_json TEXT NOT NULL,
                    marks_json TEXT NOT NULL,
                    opened_at_map_json TEXT NOT NULL,
                    kill_status TEXT NOT NULL,
                    kill_reasons_json TEXT NOT NULL,
                    objective_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS shadow_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    slot_id TEXT NOT NULL,
                    ts_utc TEXT NOT NULL,
                    bar_close_ms INTEGER,
                    trigger TEXT NOT NULL,
                    status TEXT NOT NULL,
                    equity_after TEXT NOT NULL,
                    turnover TEXT NOT NULL,
                    fee_usdt TEXT NOT NULL,
                    notes_json TEXT NOT NULL,
                    targets_json TEXT NOT NULL
                );
                """
            )

    def register_slot(
        self,
        cfg: ShadowSlotConfig,
        *,
        overwrite: bool = False,
        base_nav_usdt: Decimal = DEFAULT_BASE_NAV_USDT,
    ) -> dict[str, Any]:
        """Register one shadow-follow slot enforcing the tier caps, frozen parameters and FAIL blacklist.

        ``overwrite`` only replaces a slot that has not accepted a bar yet. Track records are erased by
        resetting the whole ledger (with a backup), never slot by slot.
        """
        params_dict = frozen_params(cfg.strategy_kind, dict(cfg.params or {}))
        assert_not_fail_blacklisted(cfg.slot_id, cfg.label, str(params_dict.get("folder") or ""))
        if cfg.timeframe not in TIMEFRAME_MS:
            raise ValueError(f"不支援的週期：{cfg.timeframe}")

        with self._conn() as con:
            existing = con.execute(
                "SELECT s.state, t.last_bar_ms FROM shadow_slots s JOIN shadow_state t USING (slot_id) WHERE slot_id=?",
                (cfg.slot_id,),
            ).fetchone()
            if existing and not overwrite:
                return self.get_slot(cfg.slot_id)
            if existing and (existing["state"] == "killed" or existing["last_bar_ms"] is not None):
                raise ValueError(f"槽位 '{cfg.slot_id}' 已有跟跑紀錄或已淘汰，不得覆寫；要重算請備份後重設整本影子帳本。")

            others = con.execute(
                "SELECT slot_id, strategy_kind, gate_tier, alloc_pct, state, config_json FROM shadow_slots WHERE slot_id != ?",
                (cfg.slot_id,),
            ).fetchall()
            validate_allocation(
                strategy_kind=cfg.strategy_kind,
                gate_tier=cfg.gate_tier,
                alloc_pct=cfg.alloc_pct,
                initial_equity_usdt=cfg.initial_equity_usdt,
                base_nav_usdt=base_nav_usdt,
                other_running=[(r["gate_tier"], _d(r["alloc_pct"])) for r in others if r["state"] == "running"],
            )

            if cfg.strategy_kind == "folder_adapter":
                if params_dict.get("require_approval") is False:
                    raise ValueError("影子跟跑的資料夾策略必須經過使用者核准，不得停用 require_approval。")
                params_dict["require_approval"] = True
                f_spec = self._folder_spec(
                    cfg.slot_id, cfg.gate_tier, cfg.timeframe, cfg.alloc_pct, cfg.max_leverage, params_dict
                )
                rep = verify_folder_slot_integrity(self.project_root, f_spec, approval_ledger=self._approval_ledger)
                if not rep.ok:
                    raise ValueError(f"資料夾策略註冊失敗（{rep.reason}）：{'; '.join(rep.issues)}")
                params_dict["strategy_id"] = rep.strategy_id
                params_dict["pinned_source_sha256"] = rep.source_sha256
                params_dict["pinned_manifest_sha256"] = rep.manifest_sha256
            assert_lineage_not_killed(
                cfg.strategy_kind,
                params_dict,
                [
                    (r["slot_id"], r["strategy_kind"], json.loads(r["config_json"]))
                    for r in others
                    if r["state"] == "killed"
                ],
            )
            params_dict["accounting_version"] = ACCOUNTING_VERSION

            now = _now_utc_iso()
            registered = date.fromisoformat(now[:10])
            con.execute(
                """
                INSERT OR REPLACE INTO shadow_slots
                (slot_id, strategy_kind, gate_tier, label, alloc_pct, max_leverage, timeframe, state,
                 baseline_mdd_pct, review_date_mid, review_date_final, config_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'running', ?, ?, ?, ?, ?, ?)
                """,
                (
                    cfg.slot_id,
                    cfg.strategy_kind,
                    cfg.gate_tier,
                    cfg.label,
                    str(cfg.alloc_pct),
                    str(cfg.max_leverage),
                    cfg.timeframe,
                    str(cfg.baseline_mdd_pct),
                    (registered + timedelta(days=FIRST_REVIEW_AFTER_DAYS)).isoformat(),
                    (registered + timedelta(days=FINAL_REVIEW_AFTER_DAYS)).isoformat(),
                    json.dumps(params_dict, ensure_ascii=False, sort_keys=True),
                    now,
                    now,
                ),
            )
            init_obj, init_ks, init_kr = evaluate_objective_and_kill_criteria(
                gate_tier=cfg.gate_tier,
                initial_equity=cfg.initial_equity_usdt,
                current_equity=cfg.initial_equity_usdt,
                max_dd_pct=ZERO,
                baseline_mdd_pct=cfg.baseline_mdd_pct,
                cumulative_turnover=ZERO,
                total_fees_usdt=ZERO,
                signal_switches=0,
                trade_count=0,
                days_observed=0,
            )
            con.execute(
                """
                INSERT OR REPLACE INTO shadow_state
                (slot_id, initial_equity_usdt, equity_usdt, hwm_equity_usdt, current_dd_pct, max_dd_pct,
                 realized_pnl_usdt, unrealized_pnl_usdt, total_fees_usdt, total_funding_usdt,
                 cumulative_turnover, signal_switches, trade_count, days_observed, last_bar_ms,
                 positions_json, marks_json, opened_at_map_json, kill_status, kill_reasons_json,
                 objective_json, updated_at)
                VALUES (?, ?, ?, ?, '0', '0', '0', '0', '0', '0', '0', 0, 0, 0, NULL, '{}', '{}', '{}', ?, ?, ?, ?)
                """,
                (
                    cfg.slot_id,
                    str(cfg.initial_equity_usdt),
                    str(cfg.initial_equity_usdt),
                    str(cfg.initial_equity_usdt),
                    init_ks,
                    json.dumps(init_kr, ensure_ascii=False),
                    json.dumps(init_obj, ensure_ascii=False),
                    now,
                ),
            )
        return self.get_slot(cfg.slot_id)

    def bootstrap_default_roster(self, *, base_nav_usdt: Decimal = DEFAULT_BASE_NAV_USDT) -> list[dict[str, Any]]:
        """Idempotently register the KAI-approved 2026-12-21 shadow-follow roster.

        1. ``v2_4core_carver_idm`` (PASS_CANDIDATE_NO_PBO, standalone 10,000 U shadow A/B mirror)
        2. ``v2_funding_panic_long`` (WEAK #1, 5.0% NAV cap)
        3. ``crowding_short_only`` (WEAK #2, 5.0% NAV cap, <= 8% alt short cap)
        4. ``folder:example-sma-cross@4h`` (Phase 3 Adapter live 4H probe slot, 5.0% NAV)
        """
        slot_budget_usdt = round(require_base_nav(base_nav_usdt) * WEAK_SINGLE_SLOT_MAX_ALLOC_PCT / HUNDRED, 2)
        if slot_budget_usdt < MIN_SLOT_EQUITY_USDT:
            raise ValueError(f"NAV {base_nav_usdt} U 的 5% 不足 {MIN_SLOT_EQUITY_USDT} U，無法建立 WEAK 槽位。")
        defaults = [
            ShadowSlotConfig(
                slot_id="v2_4core_carver_idm",
                strategy_kind="v2_4core_carver_idm",
                gate_tier="pass_candidate",
                label="V2 四核組合（TSMOM＋Carver EWMAC＋FIP＋恐慌負費保護腿）",
                alloc_pct=D("100.0"),
                initial_equity_usdt=D("10000.00"),
                timeframe="1d",
                max_leverage=D("1.5"),
                baseline_mdd_pct=D("11.61"),
                params={
                    "source_branch": "origin/feat/catos-v2-alpha-and-backtest-os@3136bbc0",
                    "frozen_spec": "portfolio_v2_4core_carver_idm",
                },
            ),
            ShadowSlotConfig(
                slot_id="v2_funding_panic_long",
                strategy_kind="v2_funding_panic_long",
                gate_tier="weak",
                label="WEAK #1：V2 恐慌負費率保護腿（Panic Long Only）",
                alloc_pct=D("5.0"),
                initial_equity_usdt=slot_budget_usdt,
                timeframe="1d",
                max_leverage=D("0.80"),
                baseline_mdd_pct=D("12.54"),
                params={
                    "lookback_days": 60,
                    "z_entry": "1.75",
                    "z_exit": "0.40",
                    "max_hold_days": 7,
                    "mode": "panic_long",
                },
            ),
            ShadowSlotConfig(
                slot_id="crowding_short_only",
                strategy_kind="crowding_short_only",
                gate_tier="weak",
                label="WEAK #2：擁擠度純空頭對沖腿（12-16 補驗 1）",
                alloc_pct=D("5.0"),
                initial_equity_usdt=slot_budget_usdt,
                timeframe="1d",
                max_leverage=D("0.30"),
                baseline_mdd_pct=D("12.00"),
                params={
                    "top_short_k": 2,
                    "min_daily_funding_rate": "0.0003",
                    "alt_short_cap_pct": str(WEAK_ALT_SHORT_CAP_PCT),
                    "reference_audit": "12-16 補驗 1 (59 試, WEAK 對沖衛星)",
                },
            ),
            ShadowSlotConfig(
                slot_id="folder:example-sma-cross@4h",
                strategy_kind="folder_adapter",
                gate_tier="probe",
                label="Phase 3 Adapter 實證槽：example-sma-cross（4H）",
                alloc_pct=D("5.0"),
                initial_equity_usdt=min(D("1000.00"), slot_budget_usdt),
                timeframe="4h",
                max_leverage=D("1.0"),
                baseline_mdd_pct=D("15.00"),
                params={
                    "folder": "example-sma-cross",
                    "inst_id": "BTC-USDT-SWAP",
                    "quantity": "1",
                    "strategy_params": {"fast": 20, "slow": 50},
                    "exec_mode": "TAKER",
                    "require_approval": True,
                },
            ),
        ]
        registered: list[dict[str, Any]] = []
        for item in defaults:
            if item.strategy_kind == "folder_adapter":
                # Unapproved folder strategies must NEVER be mounted or executed by bootstrap.
                # Mount the default probe slot only when already registered or explicitly approved.
                with self._conn() as con:
                    already = con.execute(
                        "SELECT 1 FROM shadow_slots WHERE slot_id=?", (item.slot_id,)
                    ).fetchone()
                if not already:
                    f_spec = self._folder_spec(
                        item.slot_id, item.gate_tier, item.timeframe, item.alloc_pct, item.max_leverage, item.params or {}
                    )
                    rep = verify_folder_slot_integrity(
                        self.project_root, f_spec, approval_ledger=self._approval_ledger
                    )
                    if not rep.ok:
                        continue
            registered.append(self.register_slot(item, base_nav_usdt=base_nav_usdt))
        return registered

    def _get_v2_provider(self) -> Any:
        if self._v2_provider is None:
            try:
                bridge = importlib.import_module("catos.v2_shadow_bridge")
                self._v2_provider = bridge.V2ShadowSignalProvider(data_dir=self.data_dir)
            except ImportError:
                self._v2_provider = False
        return self._v2_provider if self._v2_provider is not False else None

    def _get_market_store(self) -> MarketSeriesStore:
        signature = archive_signature(self.data_dir)
        if self._market_store_cache is None or signature != self._market_store_signature:
            self._market_store_cache = MarketSeriesStore(self.data_dir)
            self._market_store_signature = signature
        return self._market_store_cache

    def _fetch_live_okx_quotes(self, now_ms: int) -> tuple[dict[str, LiveQuote], str | None]:
        """Public read-only OKX tickers. Either every swap has a current price or the whole fetch is unusable."""
        url = "https://www.okx.com/api/v5/market/tickers?instType=SWAP"
        try:
            if self._fetcher is not None:
                payload = self._fetcher(url)
            else:
                req = Request(url, headers={"Accept": "application/json", "User-Agent": "CatOS-ShadowFollow/1.0"})
                with urlopen(req, timeout=8.0) as resp:  # noqa: S310 - fixed public OKX endpoint
                    payload = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001 - any transport or decoding failure means there is no live price
            return {}, f"live_quote_unavailable:{type(exc).__name__}"
        return parse_live_quotes(payload, ALL_10_SWAPS, now_ms)

    def _slot_market(
        self,
        slot_row: dict[str, Any],
        state_row: dict[str, Any],
        *,
        source: str,
        now_ms: int,
    ) -> SlotMarket:
        """Load the prices and signal inputs one tick may trust. Never substitutes one source for another."""
        kind = slot_row["strategy_kind"]
        cfg = json.loads(slot_row["config_json"])
        if kind == "folder_adapter":
            return self._folder_market(slot_row, state_row, cfg, source=source, now_ms=now_ms)
        if kind == "crowding_short_only":
            market = self._crowding_market(slot_row["slot_id"], cfg, now_ms)
        else:
            # V2 slots delegate to the optional catos.v2_shadow_bridge (zero static coupling in catos_lite)
            provider = self._get_v2_provider()
            if provider is None:
                return SlotMarket(reason="v2_signal_provider_unavailable", notes=("V2 訊號橋接器未安裝",))
            market = provider.market(kind=kind, slot_id=slot_row["slot_id"], cfg=cfg, now_ms=now_ms)
        if source != "live_okx":
            return market

        # Archive closes are up to a day older than a ticker, so a failed fetch must not fall back to them.
        quotes, unavailable = self._fetch_live_okx_quotes(now_ms)
        if unavailable is not None:
            return replace(market, reason=market.reason or unavailable, marks={}, as_of_ms=None)
        return replace(
            market,
            marks={sym: q.last for sym, q in quotes.items()},
            as_of_ms=now_ms,
            half_spread_bps={s: q.half_spread_bps for s, q in quotes.items() if q.half_spread_bps is not None},
            notes=(*market.notes, f"套用 OKX 公開即時標記價（{len(quotes)} 檔）"),
        )

    def _folder_spec(self, slot_id: str, gate_tier: str, timeframe: str, alloc_pct: Any, max_leverage: Any, cfg: dict[str, Any]) -> FolderSlotSpec:
        # Shadow-follow folder slots ALWAYS require explicit operator approval (fail-closed even on legacy DB rows).
        return FolderSlotSpec(
            slot_id=slot_id,
            folder=str(cfg.get("folder") or ""),
            inst_id=str(cfg.get("inst_id") or "BTC-USDT-SWAP"),
            timeframe=timeframe,
            alloc_pct=_d(alloc_pct, D("5")),
            max_leverage=_d(max_leverage, ONE),
            quantity=_d(cfg.get("quantity"), ONE),
            params={k: int(v) for k, v in (cfg.get("strategy_params") or {}).items()},
            exec_mode=str(cfg.get("exec_mode") or "TAKER"),
            require_approval=True,
            pinned_source_sha256=str(cfg.get("pinned_source_sha256") or ""),
            pinned_manifest_sha256=str(cfg.get("pinned_manifest_sha256") or ""),
            gate_tier=gate_tier,
        )

    def _folder_market(
        self,
        slot_row: dict[str, Any],
        state_row: dict[str, Any],
        cfg: dict[str, Any],
        *,
        source: str,
        now_ms: int,
    ) -> SlotMarket:
        slot_id, tf = str(slot_row["slot_id"]), str(slot_row["timeframe"])
        f_spec = self._folder_spec(
            slot_id, str(slot_row["gate_tier"]), tf, slot_row["alloc_pct"], slot_row["max_leverage"], cfg
        )
        inst_id = f_spec.inst_id
        # Checked on every tick, not only when a new bar runs the strategy, so K4 sees tampering at once.
        report = verify_folder_slot_integrity(self.project_root, f_spec, approval_ledger=self._approval_ledger)
        if not report.ok:
            return SlotMarket(reason=report.reason, notes=report.issues)
        if source == "live_okx":
            try:
                candles = fetch_okx_public_candles(inst_id, tf, limit=120, now_ms=now_ms, fetcher=self._fetcher)
            except Exception as exc:  # noqa: BLE001 - no live candles means no decision, not an archive decision
                return SlotMarket(reason=f"live_candles_unavailable:{type(exc).__name__}")
            note = f"OKX 公開唯讀 {tf} K 線 ({len(candles)} 根)"
        else:
            candles = load_local_archive_candles(self.data_dir, inst_id, tf, limit=180, now_ms=now_ms)
            note = f"本機 OKX 歸檔 {tf} K 線 ({len(candles)} 根)"
        ok, why, bars = validate_closed_candles(candles, timeframe=tf, lookback=report.lookback, now_ms=now_ms)
        if not ok:
            return SlotMarket(reason=why, notes=(note,))
        mark = bars[-1].close
        bar_close_ms = bars[-1].open_time_ms + TIMEFRAME_MS[tf]

        def targets(equity: Decimal) -> tuple[bool, str, dict[str, Decimal], list[str]]:
            spec = DEFAULT_SWAP_SPECS[inst_id]
            base_qty = _d(json.loads(state_row["positions_json"]).get(inst_id))
            # ``equity`` is already marked to ``mark``; the account view adds the last leg back from ``last_mark``.
            last_mark = _d(json.loads(state_row["marks_json"]).get(inst_id))
            vpos = VirtualSlotPosition(
                contracts=base_qty / spec.base_per_contract,
                average_entry=last_mark,
                opened_at_ms=json.loads(state_row["opened_at_map_json"]).get(inst_id),
                balance=equity - (base_qty * (mark - last_mark) if last_mark > ZERO else ZERO),
                realized_pnl=_d(state_row["realized_pnl_usdt"]),
                equity=equity,
                fees=_d(state_row["total_fees_usdt"]),
                funding_paid=_d(state_row["total_funding_usdt"]),
            )
            ev = evaluate_folder_slot(
                self.project_root,
                f_spec,
                candles=candles,
                position=vpos,
                portfolio_equity_usdt=equity,
                now_ms=now_ms,
                approval_ledger=self._approval_ledger,
                contract_spec=spec,
            )
            if not ev.should_trade or ev.allocation is None:
                return False, f"blocked:{ev.reason}", {}, list(ev.notes)
            capped, r_notes = apply_folder_risk_boundary(
                {slot_id: {inst_id: ev.allocation.target_notional_usdt}},
                equity_usdt=equity,
                single_coin_cap_pct=PORTFOLIO_SINGLE_COIN_CAP_PCT,
                max_total_short_pct=PORTFOLIO_TOTAL_SHORT_CAP_PCT,
                alt_short_cap_pct=_alt_short_cap_pct(f_spec.gate_tier),
            )
            return True, ev.status, capped.get(slot_id, {}), [*ev.notes, *r_notes]

        return SlotMarket(
            bar_close_ms=bar_close_ms, marks={inst_id: mark}, as_of_ms=bar_close_ms, notes=(note,), targets=targets
        )

    def _crowding_market(self, slot_id: str, cfg: dict[str, Any], now_ms: int) -> SlotMarket:
        store = self._get_market_store()
        if store.source != "okx_local_archive":
            return SlotMarket(reason="archive_unavailable", notes=(f"歸檔不存在或天數不足：{self.data_dir}",))
        eval_end = last_closed_day_index(store.common_days, now_ms)
        closes = {sym: [b.close for b in bars] for sym, bars in store.daily_bars.items()}
        reason = check_daily_window(
            common_days=store.common_days,
            eval_end=eval_end,
            closes_by_sym=closes,
            symbols=ALL_10_SWAPS,
            history_days=31,
            candle_days=31,
            funding_days=14,
            tape=self._tape,
            now_ms=now_ms,
        )
        bar_close_ms = int(store.common_days[eval_end] + DAY_MS) if eval_end >= 0 else None
        if reason is not None:
            return SlotMarket(reason=reason, bar_close_ms=bar_close_ms)

        def targets(equity: Decimal) -> tuple[bool, str, dict[str, Decimal], list[str]]:
            window = store.common_days[eval_end - 13 : eval_end + 1]
            ok, why, raw = compute_crowding_short_only_targets(
                {sym: [self._tape.daily_funding(sym, d) for d in window] for sym in ALL_10_SWAPS},
                {sym: closes[sym][: eval_end + 1] for sym in ALL_10_SWAPS},
                equity_usdt=equity,
                coins=ALL_10_SWAPS,
                top_short_k=int(cfg.get("top_short_k", 2)),
                min_daily_funding_rate=_d(cfg.get("min_daily_funding_rate"), D("0.0003")),
                alt_short_cap_pct=_d(cfg.get("alt_short_cap_pct"), WEAK_ALT_SHORT_CAP_PCT),
            )
            notes = [f"擁擠度純空頭腿（WEAK #2，{why}）"]
            if not ok:
                return False, why, {}, notes
            capped, r_notes = apply_folder_risk_boundary(
                {slot_id: raw},
                equity_usdt=equity,
                single_coin_cap_pct=PORTFOLIO_SINGLE_COIN_CAP_PCT,
                max_total_short_pct=PORTFOLIO_TOTAL_SHORT_CAP_PCT,
                alt_short_cap_pct=WEAK_ALT_SHORT_CAP_PCT,
            )
            return True, "ok", capped.get(slot_id, {}), [*notes, *r_notes]

        return SlotMarket(
            bar_close_ms=bar_close_ms,
            marks={sym: closes[sym][eval_end] for sym in ALL_10_SWAPS},
            as_of_ms=bar_close_ms,
            targets=targets,
        )

    def _funding_due(
        self, positions: dict[str, Decimal], after_ms: int, through_ms: int, marks: dict[str, Decimal]
    ) -> tuple[Decimal, str | None]:
        """Net funding paid by constant positions over ``(after_ms, through_ms]``, or why it is not known yet."""
        paid = ZERO
        for sym, qty in sorted(positions.items()):
            events, missing = self._tape.funding_between(sym, after_ms, through_ms)
            if missing is not None:
                return ZERO, f"{sym} 缺 {utc_label(missing)} 的資金費"
            for ts, rate in events:
                paid += qty * (self._tape.close_at(sym, ts) or marks[sym]) * rate
        return paid, None

    def _stress_correlation(self, slot_id: str, bar_close_ms: int, equity: Decimal, now_ms: int) -> tuple[Decimal | None, int]:
        """K5 input: this slot against the three live cores while those sit in a >= 5% drawdown."""
        provider = self._get_v2_provider()
        if provider is None:
            return None, 0
        try:
            core = provider.core3_daily_returns(now_ms)
        except RuntimeError:
            return None, 0
        with self._conn() as con:
            rows = con.execute(
                "SELECT bar_close_ms, equity_after FROM shadow_runs WHERE slot_id=? AND status IN ('ok', 'hold') "
                "AND bar_close_ms % ? = 0 ORDER BY id",
                (slot_id, DAY_MS),
            ).fetchall()
        by_day = {int(r["bar_close_ms"]): _d(r["equity_after"]) for r in rows}
        by_day[bar_close_ms] = equity
        return stress_correlation(by_day, core, drawdown_pct=STRESS_DRAWDOWN_PCT)

    def tick_slot(
        self,
        slot_id: str,
        *,
        trigger: str = "manual",
        source: str = "local_archive",
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """Run one deterministic shadow-follow step for a single slot and persist to SQLite WAL."""
        if source not in PRICE_SOURCES:
            raise ValueError(f"不支援的價格來源：{source}")
        with self._conn() as con:
            slot_row = con.execute("SELECT * FROM shadow_slots WHERE slot_id=?", (slot_id,)).fetchone()
            state_row = con.execute("SELECT * FROM shadow_state WHERE slot_id=?", (slot_id,)).fetchone()
            seen_run = con.execute(LAST_RUN_SQL, (slot_id,)).fetchone()[0]
            if not slot_row or not state_row:
                raise KeyError(f"找不到跟跑槽位：{slot_id}")
            slot_d = dict(slot_row)
            state_d = dict(state_row)

        if slot_d["state"] == "killed":
            return {"slot_id": slot_id, "status": "skipped_killed", "kill_status": state_d["kill_status"]}
        if _accounting_version(slot_d["config_json"]) != ACCOUNTING_VERSION:
            return {
                "slot_id": slot_id,
                "ok": False,
                "status": "blocked:legacy_ledger_requires_reset",
                "kill_status": state_d["kill_status"],
                "notes": ["舊帳本沒有資金費、獨立交易與價格時間，不能續算；請先備份並重設影子帳本。"],
            }

        now_iso = _now_utc_iso()
        eff_now_ms = int(now_ms) if now_ms is not None else _now_ms()
        market = self._slot_market(slot_d, state_d, source=source, now_ms=eff_now_ms)
        notes = list(market.notes)
        block = market.reason

        with localcontext(ACCOUNTING_CTX):
            prev_pos: dict[str, Decimal] = {k: _d(v) for k, v in json.loads(state_d["positions_json"]).items()}
            prev_marks: dict[str, Decimal] = {k: _d(v) for k, v in json.loads(state_d["marks_json"]).items()}
            opened_map: dict[str, int | None] = json.loads(state_d["opened_at_map_json"])
            prev_objective: dict[str, Any] = json.loads(state_d["objective_json"])
            track: dict[str, Any] = prev_objective.get("tracking") or {}
            init_eq = _d(state_d["initial_equity_usdt"], D("1000"))
            equity = _d(state_d["equity_usdt"], init_eq)
            hwm = _d(state_d["hwm_equity_usdt"], equity)
            max_dd = _d(state_d["max_dd_pct"])
            realized = _d(state_d["realized_pnl_usdt"])
            total_fees = _d(state_d["total_fees_usdt"])
            total_funding = _d(state_d["total_funding_usdt"])
            cum_turnover = _d(state_d["cumulative_turnover"])
            switches = int(state_d["signal_switches"])
            trades = int(state_d["trade_count"])
            days_obs = int(state_d["days_observed"])
            last_bar_ms = state_d["last_bar_ms"]
            price_as_of_ms = track.get("price_as_of_ms")
            funding_through_ms = track.get("funding_through_ms")

            # 1. Mark-to-market existing virtual positions; a price never replaces a newer one
            marks = market.marks
            if marks and price_as_of_ms is not None and market.as_of_ms < price_as_of_ms:
                marks = {}
                block = block or f"price_older_than_ledger:{utc_label(market.as_of_ms)}<{utc_label(price_as_of_ms)}"
            merged_marks = {**prev_marks, **marks}
            held = {sym: qty for sym, qty in prev_pos.items() if qty != ZERO}
            step_funding = ZERO
            if marks:
                price_as_of_ms = market.as_of_ms
                mtm_pnl = sum((q * (merged_marks[s] - prev_marks[s]) for s, q in held.items()), ZERO)
                equity += mtm_pnl
                realized += mtm_pnl

                # 2. Book realized funding for positions held since the last booking; never assume a missing rate is 0
                if held and funding_through_ms is not None:
                    step_funding, missing = self._funding_due(held, funding_through_ms, price_as_of_ms, merged_marks)
                    if missing is None:
                        funding_through_ms = price_as_of_ms
                        equity -= step_funding
                        realized -= step_funding
                        total_funding += step_funding
                    else:
                        notes.append(f"資金費待補：{missing}")
                else:
                    funding_through_ms = price_as_of_ms
            funding_settled = funding_through_ms == price_as_of_ms

            # 3. Rebalance once per closed bar. Blocked signals NEVER flatten existing positions!
            step_turnover = ZERO
            step_fee = ZERO
            new_pos = dict(prev_pos)
            target_notionals: dict[str, Decimal] = {}
            status = "mark_only"
            bar_close_ms = market.bar_close_ms
            new_bar = bar_close_ms is not None and (last_bar_ms is None or bar_close_ms > int(last_bar_ms))
            if block is None and new_bar:
                if not funding_settled:
                    block = "funding_unsettled"
                elif equity <= ZERO:
                    block = "non_positive_equity"
                else:
                    ok_targets, status, target_notionals, t_notes = market.targets(equity)
                    notes.extend(t_notes)
                    if not ok_targets:
                        block = status.removeprefix("blocked:")
            alt_breaches: list[str] = []
            if block is not None:
                status = f"blocked:{block}"
            elif new_bar:
                sizing_equity = equity
                traded_notional = ZERO
                for sym in sorted(set(prev_pos) | set(target_notionals)):
                    px = merged_marks.get(sym, ZERO)
                    if px <= ZERO:
                        continue
                    prev_q = prev_pos.get(sym, ZERO)
                    tgt_notional = target_notionals.get(sym, ZERO)
                    new_q = round(tgt_notional / px, 8) if tgt_notional != ZERO else ZERO
                    delta_notional = abs(new_q - prev_q) * px
                    if delta_notional < MIN_REBALANCE_USDT:
                        continue
                    traded_notional += delta_notional
                    half_spread = market.half_spread_bps.get(sym)
                    slippage = SHADOW_SLIPPAGE_BPS if half_spread is None else max(SHADOW_SLIPPAGE_BPS, half_spread)
                    step_fee += delta_notional * (SHADOW_FEE_BPS + slippage) / BPS
                    if half_spread is not None:
                        _add(track, "measured_notional_usdt", delta_notional)
                        _add(track, "measured_cost_usdt", delta_notional * (SHADOW_FEE_BPS + half_spread) / BPS)
                    track["fills"] = int(track.get("fills", 0)) + 1
                    prev_sign, new_sign = _sign(prev_q), _sign(new_q)
                    if prev_sign != new_sign:
                        switches += 1
                        # One independent trade = one completed round trip; resizing a position is not a new trade.
                        if prev_sign != 0:
                            trades += 1
                    new_open_ts = update_opened_at_ms(prev_q, new_q, opened_map.get(sym), int(bar_close_ms))
                    if new_open_ts is None:
                        opened_map.pop(sym, None)
                    else:
                        opened_map[sym] = new_open_ts
                    if new_q == ZERO:
                        new_pos.pop(sym, None)
                    else:
                        new_pos[sym] = new_q
                if traded_notional > ZERO:
                    step_turnover = traded_notional / equity
                    equity = max(ZERO, equity - step_fee)
                    realized -= step_fee
                    total_fees += step_fee
                    cum_turnover += step_turnover
                    _add(track, "traded_notional_usdt", traded_notional)
                # K4 tripwire on what was just sized; later price drift is not a breach (INVARIANTS P3b).
                cap_pct = _alt_short_cap_pct(slot_d["gate_tier"])
                cap_usdt = sizing_equity * cap_pct / HUNDRED + MIN_REBALANCE_USDT
                alt_breaches = [
                    f"alt_short_cap:{s}={round(-q * merged_marks[s], 2)}U>{cap_pct}%"
                    for s, q in sorted(new_pos.items())
                    if q < ZERO and is_alt_swap(s) and -q * merged_marks[s] > cap_usdt
                ]
                # The first bar only opens the book, so N observed days means N later UTC days with complete data.
                if last_bar_ms is not None and _utc_day(bar_close_ms) > _utc_day(int(last_bar_ms)):
                    days_obs += 1
                last_bar_ms = bar_close_ms
                if slot_d["gate_tier"] == "weak" and bar_close_ms % DAY_MS == 0:
                    corr, stress_days = self._stress_correlation(slot_id, bar_close_ms, equity, eff_now_ms)
                    track["stress_corr"] = None if corr is None else str(round(corr, 6))
                    track["stress_days"] = stress_days
            if step_funding != ZERO:
                notes.append(f"資金費 {round(-step_funding, 4)} U")
            track["price_as_of_ms"] = price_as_of_ms
            track["funding_through_ms"] = funding_through_ms

            # 4. Update HWM, DD, Objective Function & Kill Criteria
            hwm = max(hwm, equity)
            cur_dd = (((hwm - equity) / hwm) * HUNDRED) if hwm > ZERO else ZERO
            max_dd = max(max_dd, cur_dd)
            integrity_failed = block in INTEGRITY_KILL_REASONS
            measured_notional = _d(track.get("measured_notional_usdt"))

            objective, kill_status, kill_reasons = evaluate_objective_and_kill_criteria(
                gate_tier=slot_d["gate_tier"],
                initial_equity=init_eq,
                current_equity=equity,
                max_dd_pct=max_dd,
                baseline_mdd_pct=_d(slot_d["baseline_mdd_pct"], DEFAULT_NO_BASELINE_MDD_PCT),
                cumulative_turnover=cum_turnover,
                total_fees_usdt=total_fees,
                signal_switches=switches,
                trade_count=trades,
                days_observed=days_obs,
                integrity_blocked=integrity_failed or bool(alt_breaches),
                integrity_detail=str(block) if integrity_failed else ";".join(alt_breaches),
                traded_notional_usdt=_d(track.get("traded_notional_usdt")),
                measured_cost_bps=(
                    _d(track.get("measured_cost_usdt")) / measured_notional * BPS if measured_notional > ZERO else None
                ),
                funding_settled=funding_settled,
                stress_corr=_d(track["stress_corr"]) if track.get("stress_corr") is not None else None,
                stress_days=int(track.get("stress_days") or 0),
                extension_expired=datetime.fromtimestamp(eff_now_ms / 1000, UTC).date()
                >= _extended_review_date(slot_d["created_at"]),
                awaiting_owner=state_d["kill_status"] == MANUAL_REVIEW,
                prior_review_flags=prev_objective.get("review_flags") or (),
            )
            objective["tracking"] = track

            next_state = "killed" if kill_status == "killed" else slot_d["state"]
            with self._conn() as con:
                # The web service and the scheduled tick are two processes. Every tick adds a run, so a newer run
                # means this one started from an outdated state and could, for example, revive a killed slot.
                con.execute("BEGIN IMMEDIATE")
                if con.execute(LAST_RUN_SQL, (slot_id,)).fetchone()[0] != seen_run:
                    return {
                        "slot_id": slot_id,
                        "ok": False,
                        "status": "skipped_concurrent_tick",
                        "kill_status": state_d["kill_status"],
                        "notes": ["另一個程序同時跑了這個槽位，這次的結果作廢，沒有寫入。"],
                    }
                con.execute(
                    "UPDATE shadow_slots SET state=?, updated_at=? WHERE slot_id=?",
                    (next_state, now_iso, slot_id),
                )
                con.execute(
                    """
                    UPDATE shadow_state
                    SET equity_usdt=?, hwm_equity_usdt=?, current_dd_pct=?, max_dd_pct=?,
                        realized_pnl_usdt=?, total_fees_usdt=?, total_funding_usdt=?, cumulative_turnover=?,
                        signal_switches=?, trade_count=?, days_observed=?, last_bar_ms=?,
                        positions_json=?, marks_json=?, opened_at_map_json=?,
                        kill_status=?, kill_reasons_json=?, objective_json=?, updated_at=?
                    WHERE slot_id=?
                    """,
                    (
                        str(round(equity, 4)),
                        str(round(hwm, 4)),
                        str(round(cur_dd, 3)),
                        str(round(max_dd, 3)),
                        str(round(realized, 4)),
                        str(round(total_fees, 4)),
                        str(round(total_funding, 4)),
                        str(round(cum_turnover, 4)),
                        switches,
                        trades,
                        days_obs,
                        last_bar_ms,
                        json.dumps({k: str(v) for k, v in sorted(new_pos.items())}, ensure_ascii=False),
                        json.dumps({k: str(v) for k, v in sorted(merged_marks.items())}, ensure_ascii=False),
                        json.dumps(opened_map, ensure_ascii=False),
                        kill_status,
                        json.dumps(kill_reasons, ensure_ascii=False),
                        json.dumps(objective, ensure_ascii=False),
                        now_iso,
                        slot_id,
                    ),
                )
                con.execute(
                    """
                    INSERT INTO shadow_runs
                    (slot_id, ts_utc, bar_close_ms, trigger, status, equity_after, turnover, fee_usdt, notes_json, targets_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        slot_id,
                        now_iso,
                        bar_close_ms,
                        trigger,
                        status,
                        str(round(equity, 4)),
                        str(round(step_turnover, 4)),
                        str(round(step_fee, 4)),
                        json.dumps(notes, ensure_ascii=False),
                        json.dumps({k: str(v) for k, v in sorted(target_notionals.items())}, ensure_ascii=False),
                    ),
                )

        return {
            "slot_id": slot_id,
            "ok": block is None,
            "status": status,
            "equity_usdt": str(round(equity, 4)),
            "turnover": str(round(step_turnover, 4)),
            "fee_usdt": str(round(step_fee, 4)),
            "funding_paid_usdt": str(round(step_funding, 4)),
            "positions": {k: str(v) for k, v in sorted(new_pos.items())},
            "opened_at_ms": opened_map,
            "kill_status": kill_status,
            "kill_reasons": kill_reasons,
            "review_flags": objective["review_flags"],
            "notes": notes,
        }

    def tick_all(
        self,
        *,
        trigger: str = "manual",
        source: str = "local_archive",
        now_ms: int | None = None,
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for slot in self.list_slots():
            results.append(self.tick_slot(slot["slot_id"], trigger=trigger, source=source, now_ms=now_ms))
        return results

    def get_slot(self, slot_id: str) -> dict[str, Any]:
        with self._conn() as con:
            s = con.execute("SELECT * FROM shadow_slots WHERE slot_id=?", (slot_id,)).fetchone()
            st = con.execute("SELECT * FROM shadow_state WHERE slot_id=?", (slot_id,)).fetchone()
            if not s or not st:
                raise KeyError(f"找不到跟跑槽位：{slot_id}")
            runs = [
                {
                    "ts_utc": r["ts_utc"],
                    "bar_close_ms": r["bar_close_ms"],
                    "trigger": r["trigger"],
                    "status": r["status"],
                    "equity_after": r["equity_after"],
                    "turnover": r["turnover"],
                    "fee_usdt": r["fee_usdt"],
                    "notes": json.loads(r["notes_json"]),
                    "targets": json.loads(r["targets_json"]),
                }
                for r in con.execute(
                    "SELECT * FROM shadow_runs WHERE slot_id=? ORDER BY id DESC LIMIT 10", (slot_id,)
                ).fetchall()
            ]
        return {
            "slot_id": s["slot_id"],
            "strategy_kind": s["strategy_kind"],
            "gate_tier": s["gate_tier"],
            "label": s["label"],
            "alloc_pct": s["alloc_pct"],
            "max_leverage": s["max_leverage"],
            "timeframe": s["timeframe"],
            "state": s["state"],
            "baseline_mdd_pct": s["baseline_mdd_pct"],
            "review_date_mid": s["review_date_mid"],
            "review_date_final": s["review_date_final"],
            "review_date_extended": _extended_review_date(s["created_at"]).isoformat(),
            "config": json.loads(s["config_json"]),
            "initial_equity_usdt": st["initial_equity_usdt"],
            "equity_usdt": st["equity_usdt"],
            "hwm_equity_usdt": st["hwm_equity_usdt"],
            "current_dd_pct": st["current_dd_pct"],
            "max_dd_pct": st["max_dd_pct"],
            "total_fees_usdt": st["total_fees_usdt"],
            "total_funding_usdt": st["total_funding_usdt"],
            "cumulative_turnover": st["cumulative_turnover"],
            "signal_switches": st["signal_switches"],
            "trade_count": st["trade_count"],
            "days_observed": st["days_observed"],
            "last_bar_ms": st["last_bar_ms"],
            "positions": json.loads(st["positions_json"]),
            "marks": json.loads(st["marks_json"]),
            "opened_at_ms": json.loads(st["opened_at_map_json"]),
            "kill_status": st["kill_status"],
            "kill_reasons": json.loads(st["kill_reasons_json"]),
            "objective": json.loads(st["objective_json"]),
            "recent_runs": runs,
            "updated_at": st["updated_at"],
        }

    def list_slots(self) -> list[dict[str, Any]]:
        with self._conn() as con:
            ids = [r["slot_id"] for r in con.execute("SELECT slot_id FROM shadow_slots ORDER BY created_at, slot_id").fetchall()]
        return [self.get_slot(sid) for sid in ids]

    def public_status(self) -> dict[str, Any]:
        slots = self.list_slots()
        weak_alloc = sum((_d(s["alloc_pct"]) for s in slots if s["gate_tier"] == "weak" and s["state"] == "running"), ZERO)
        return {
            "status": "ok",
            "live_locked": True,
            "mode": "shadow_paper_only",
            "db_path": str(self.db_path),
            "policy": WEAK_GATE_POLICY,
            "summary": {
                "total_slots": len(slots),
                "running_slots": sum(1 for s in slots if s["state"] == "running"),
                "killed_slots": sum(1 for s in slots if s["state"] == "killed"),
                "slots_awaiting_owner_verdict": [s["slot_id"] for s in slots if s["kill_status"] == MANUAL_REVIEW],
                "weak_slots": [s["slot_id"] for s in slots if s["gate_tier"] == "weak"],
                "weak_committed_alloc_pct": str(weak_alloc),
                "weak_total_cap_pct": str(WEAK_TOTAL_MAX_ALLOC_PCT),
                "legacy_slots_requiring_reset": [
                    s["slot_id"] for s in slots if s["config"].get("accounting_version") != ACCOUNTING_VERSION
                ],
                "folder_adapter_slots": [s["slot_id"] for s in slots if s["strategy_kind"] == "folder_adapter"],
            },
            "slots": slots,
        }


def _cli_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CatOS Shadow Follow & WEAK Gate CLI (Paper/Shadow only)")
    parser.add_argument("action", choices=["bootstrap", "tick", "status"])
    parser.add_argument("--work-dir", default="outputs/core-portfolio")
    parser.add_argument("--slot-id", default=None)
    parser.add_argument("--source", choices=["local_archive", "live_okx"], default="local_archive")
    args = parser.parse_args(argv)

    root = Path(__file__).resolve().parents[1]
    work_dir = root / args.work_dir
    approvals = os.environ.get("CATOS_PORTFOLIO_STRATEGY_APPROVALS") or work_dir / "strategy-approvals" / "approvals.jsonl"
    eng = ShadowFollowEngine(
        project_root=root, work_dir=work_dir, approval_ledger=StrategyApprovalLedger(Path(approvals))
    )
    if args.action == "bootstrap":
        eng.bootstrap_default_roster()
        print(json.dumps(eng.public_status(), ensure_ascii=False, indent=2))
    elif args.action == "tick":
        if args.slot_id:
            res = eng.tick_slot(args.slot_id, trigger="cli", source=args.source)
        else:
            res = eng.tick_all(trigger="cli", source=args.source)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(eng.public_status(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli_main())
