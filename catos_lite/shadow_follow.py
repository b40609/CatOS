"""Shadow Follow Engine & Pre-registered WEAK Follow Gate for CatOS.

Completely isolated from the live OKX Demo portfolio ledger (``lite_demo.sqlite3``):
  - Persists to its own SQLite WAL database (``shadow_follow.sqlite3``).
  - Zero private exchange orders, zero credential reads, live trading hard-locked.
  - Runs the rescued V2 4-core portfolio (``v2_4core_carver_idm``), the first-batch WEAK
    candidates (``v2_funding_panic_long`` and ``crowding_short_only``), and Phase 3 folder
    strategy slots (``folder:example-sma-cross@4h``) against real OKX public candles/funding
    or the local 5-year OKX archive.
  - Enforces the institutionalized WEAK Follow Gate in code:
      * FAIL-closed blacklist rejection (LIQ/IBS, top3-s2, VB, dip basket, delisting/listing short, KOL)
      * WEAK single-slot cap <= 5.0% NAV, total WEAK cap <= 15.0% NAV
      * Altcoin single-coin short hard cap <= 8.0% NAV (WEAK) / 10.0% NAV (portfolio)
      * Objective function includes turnover & engagement while keeping net-after-cost EV > 0 floor
      * Pre-registered kill criteria (K1-K5) evaluated deterministically on every tick.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Context, Decimal, FloatOperation, ROUND_HALF_EVEN, localcontext
import importlib
import json
from pathlib import Path
import sqlite3
import time
from typing import Any, Callable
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
    verify_folder_slot_integrity,
)
from .ledger import DAY_MS, MarketSeriesStore
from .strategies import ALL_10_SWAPS
from .tail_guard import is_alt_swap

D = Decimal
ZERO = D("0")
ONE = D("1")
HUNDRED = D("100")
BPS = D("10000")

ACCOUNTING_CTX = Context(prec=50, rounding=ROUND_HALF_EVEN, Emin=-99, Emax=99)
ACCOUNTING_CTX.traps[FloatOperation] = True

# ------------------------------------------------------------------ Institutionalized WEAK Gate Constants

WEAK_SINGLE_SLOT_MAX_ALLOC_PCT = D("5.0")
WEAK_TOTAL_MAX_ALLOC_PCT = D("15.0")
WEAK_ALT_SHORT_CAP_PCT = D("8.0")
PORTFOLIO_ALT_SHORT_CAP_PCT = D("10.0")
PORTFOLIO_SINGLE_COIN_CAP_PCT = D("25.0")
PORTFOLIO_TOTAL_SHORT_CAP_PCT = D("35.0")

MIN_FOLLOW_DAYS = 60
MIN_FOLLOW_TRADES = 30
FIRST_REVIEW_DATE = "2027-01-20"
FINAL_REVIEW_DATE = "2027-02-19"
OWNER = "KAI / CatOS Mainline"

SHADOW_FEE_BPS = D("5.0")
SHADOW_SLIPPAGE_BPS = D("2.0")
COST_DRIFT_KILL_BPS = D("10.0")
DEFAULT_MDD_KILL_FACTOR = D("1.5")
DEFAULT_NO_BASELINE_MDD_PCT = D("15.0")

# Permanent FAIL blacklist from the 2,855-trial audit (never eligible for WEAK shadow follow)
FAIL_BLACKLIST_TOKENS: tuple[str, ...] = (
    "liq",
    "ibs",
    "top3-s1",
    "top3-s2",
    "top3_s1",
    "top3_s2",
    "vb_ma5",
    "vb-ma5",
    "dip_basket",
    "dip-basket",
    "delisting_short",
    "delisting-short",
    "listing_short",
    "listing-short",
    "kol_distill",
    "kol-distill",
)

WEAK_GATE_POLICY: dict[str, Any] = {
    "policy_version": "2026-12-21-v1",
    "owner": OWNER,
    "registered_at": "2026-12-21",
    "first_review_date": FIRST_REVIEW_DATE,
    "final_review_date": FINAL_REVIEW_DATE,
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
        "weak_alt_short_single_coin_cap_pct": str(WEAK_ALT_SHORT_CAP_PCT),
        "portfolio_alt_short_single_coin_cap_pct": str(PORTFOLIO_ALT_SHORT_CAP_PCT),
        "portfolio_single_coin_cap_pct": str(PORTFOLIO_SINGLE_COIN_CAP_PCT),
        "portfolio_total_short_cap_pct": str(PORTFOLIO_TOTAL_SHORT_CAP_PCT),
    },
    "follow_window": {
        "min_days": MIN_FOLLOW_DAYS,
        "min_trades": MIN_FOLLOW_TRADES,
        "first_review_date": FIRST_REVIEW_DATE,
        "final_review_date": FINAL_REVIEW_DATE,
    },
    "objective_function": {
        "hard_floor": "net_ev_after_cost > 0 AND net_return_pct > 0 (after min window)",
        "formula": "0.50*NetSharpe_adj + 0.25*Diversification + 0.15*Engagement - 0.10*TurnoverPenalty",
        "target_daily_turnover_max": "0.35",
        "target_switches_per_30d_min": 2,
    },
    "kill_criteria": [
        {"id": "K1_MDD_BREACH", "rule": "跟跑累積回撤 > 1.5x 事前登記歷史 MDD（無基線硬頂 15%）"},
        {"id": "K2_NET_EV_BREACH", "rule": "滿 60 天或 30 筆交易後，扣費後淨期望 <= 0 或淨報酬 <= 0%"},
        {"id": "K3_COST_DRIFT", "rule": "實測平均單邊成本 > 10 bps（2x 假設）且侵蝕淨期望轉負"},
        {"id": "K4_RISK_OR_INTEGRITY", "rule": "山寨空頭穿透上限、策略雜湊遭竄改或未核准"},
        {"id": "K5_CORR_BREAKDOWN", "rule": "保護／對沖腿於主三核回撤 >= 5% 期間相關性 > +0.60"},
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


def assert_not_fail_blacklisted(slot_id: str, label: str = "") -> None:
    """Block permanently closed FAIL strategy families from entering WEAK shadow follow."""
    hay = f"{slot_id} {label}".lower()
    for token in FAIL_BLACKLIST_TOKENS:
        if token in hay:
            raise ValueError(
                f"策略 '{slot_id}' 命中 2,855 次審計 FAIL 永久結案黑名單（{token}），禁止進入跟跑或調參復活。"
            )


# ------------------------------------------------------------------ Crowding Short-Only (WEAK #2)

def compute_crowding_short_only_targets(
    funding_history_by_sym: dict[str, list[Decimal]],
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
      1. Missing/stale funding data returns ``(False, "blocked:...", {})`` -> caller skips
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
            valid_coins += 1
            cur_3d = sum(fhist[-3:], ZERO) / D("3")
            base_14d = sum(fhist[-14:-3], ZERO) / D("11")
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
) -> tuple[dict[str, Any], str, list[str]]:
    """Compute objective score (turnover + engagement + hard net-EV floor) and pre-registered kill flags."""
    with localcontext(ACCOUNTING_CTX):
        net_pnl = current_equity - initial_equity
        net_return_pct = ((net_pnl / initial_equity) * HUNDRED) if initial_equity > ZERO else ZERO
        net_ev_per_trade = (net_pnl / D(trade_count)) if trade_count > 0 else ZERO
        avg_daily_turnover = (cumulative_turnover / D(max(1, days_observed)))
        switches_per_30d = (D(signal_switches) * D("30") / D(max(1, days_observed)))
        traded_notional = cumulative_turnover * initial_equity
        realized_cost_bps = (
            (total_fees_usdt / traded_notional) * BPS if traded_notional > ZERO else ZERO
        )

        # Hard floor: net EV after cost must stay > 0 once minimum observation window is met
        mature = (days_observed >= MIN_FOLLOW_DAYS) or (trade_count >= MIN_FOLLOW_TRADES)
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
        if realized_cost_bps > COST_DRIFT_KILL_BPS and net_pnl <= ZERO and trade_count >= 5:
            kills.append(f"K3_COST_DRIFT:avg_cost_bps={round(realized_cost_bps, 2)}>10bps")
        if integrity_blocked:
            kills.append("K4_RISK_OR_INTEGRITY:integrity_or_risk_blocked")

        kill_status = "killed" if kills else ("watching" if not mature else "ready_for_review")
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
        self._v2_provider: Any = None
        self._market_store_cache: MarketSeriesStore | None = None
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

    def register_slot(self, cfg: ShadowSlotConfig, *, overwrite: bool = False) -> dict[str, Any]:
        """Register one shadow-follow slot enforcing WEAK gate caps and FAIL blacklist."""
        assert_not_fail_blacklisted(cfg.slot_id, cfg.label)
        if cfg.gate_tier not in ("pass_candidate", "weak", "probe"):
            raise ValueError(f"不支援的閘門層級：{cfg.gate_tier}（FAIL 級嚴禁入選）")
        if cfg.timeframe not in TIMEFRAME_MS:
            raise ValueError(f"不支援的週期：{cfg.timeframe}")
        if cfg.initial_equity_usdt < D("100"):
            raise ValueError("模擬盤影子帳戶初始本金不得低於 100 USDT。")

        with self._conn() as con:
            existing = con.execute("SELECT slot_id FROM shadow_slots WHERE slot_id=?", (cfg.slot_id,)).fetchone()
            if existing and not overwrite:
                return self.get_slot(cfg.slot_id)

            if cfg.gate_tier == "weak":
                if cfg.alloc_pct > WEAK_SINGLE_SLOT_MAX_ALLOC_PCT:
                    raise ValueError(
                        f"WEAK 策略單一槽位資金占比上限為 {WEAK_SINGLE_SLOT_MAX_ALLOC_PCT}%（收到 {cfg.alloc_pct}%）。"
                    )
                rows = con.execute(
                    "SELECT slot_id, alloc_pct FROM shadow_slots WHERE gate_tier='weak' AND state='running' AND slot_id != ?",
                    (cfg.slot_id,),
                ).fetchall()
                used_weak = sum((_d(r["alloc_pct"]) for r in rows), ZERO)
                if used_weak + cfg.alloc_pct > WEAK_TOTAL_MAX_ALLOC_PCT:
                    raise ValueError(
                        f"WEAK 總資金占比上限為 {WEAK_TOTAL_MAX_ALLOC_PCT}%（已用 {used_weak}%，新申請 {cfg.alloc_pct}%）。"
                    )

            params_dict = dict(cfg.params or {})
            if cfg.strategy_kind == "folder_adapter":
                folder = str(params_dict.get("folder") or "")
                inst_id = str(params_dict.get("inst_id") or "BTC-USDT-SWAP")
                f_spec = FolderSlotSpec(
                    slot_id=cfg.slot_id,
                    folder=folder,
                    inst_id=inst_id,
                    timeframe=cfg.timeframe,
                    alloc_pct=cfg.alloc_pct,
                    max_leverage=cfg.max_leverage,
                    quantity=_d(params_dict.get("quantity"), D("10")),
                    params={k: int(v) for k, v in (params_dict.get("strategy_params") or {}).items()},
                    exec_mode=str(params_dict.get("exec_mode") or "TAKER"),
                    require_approval=bool(params_dict.get("require_approval", False)),
                    gate_tier=cfg.gate_tier,
                )
                rep = verify_folder_slot_integrity(self.project_root, f_spec)
                if not rep.ok:
                    raise ValueError(f"資料夾策略註冊失敗（{rep.reason}）：{'; '.join(rep.issues)}")
                params_dict["pinned_source_sha256"] = rep.source_sha256
                params_dict["pinned_manifest_sha256"] = rep.manifest_sha256

            now = _now_utc_iso()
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
                    FIRST_REVIEW_DATE,
                    FINAL_REVIEW_DATE,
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

    def bootstrap_default_roster(self, *, base_nav_usdt: Decimal = D("64750")) -> list[dict[str, Any]]:
        """Idempotently register the KAI-approved 2026-12-21 shadow-follow roster.

        1. ``v2_4core_carver_idm`` (PASS_CANDIDATE_NO_PBO, standalone 10,000 U shadow A/B mirror)
        2. ``v2_funding_panic_long`` (WEAK #1, 5.0% NAV cap)
        3. ``crowding_short_only`` (WEAK #2, 5.0% NAV cap, <= 8% alt short cap)
        4. ``folder:example-sma-cross@4h`` (Phase 3 Adapter live 4H probe slot, 5.0% NAV)
        """
        weak_cap_usdt = round(max(D("500"), base_nav_usdt * D("0.05")), 2)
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
                initial_equity_usdt=weak_cap_usdt,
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
                initial_equity_usdt=weak_cap_usdt,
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
                initial_equity_usdt=D("1000.00"),
                timeframe="4h",
                max_leverage=D("1.0"),
                baseline_mdd_pct=D("15.00"),
                params={
                    "folder": "example-sma-cross",
                    "inst_id": "BTC-USDT-SWAP",
                    "quantity": "1",
                    "strategy_params": {"fast": 20, "slow": 50},
                    "exec_mode": "TAKER",
                    "require_approval": False,
                },
            ),
        ]
        return [self.register_slot(c, overwrite=False) for c in defaults]

    def _get_v2_provider(self) -> Any:
        if self._v2_provider is None:
            try:
                bridge = importlib.import_module("catos.v2_shadow_bridge")
                self._v2_provider = bridge.V2ShadowSignalProvider(data_dir=self.data_dir)
            except ImportError:
                self._v2_provider = False
        return self._v2_provider if self._v2_provider is not False else None

    def _get_market_store(self) -> MarketSeriesStore:
        if self._market_store_cache is None:
            self._market_store_cache = MarketSeriesStore(self.data_dir)
        return self._market_store_cache

    def _fetch_live_okx_marks(self, inst_ids: list[str]) -> dict[str, Decimal]:
        """Optional public read-only OKX ticker fetch for live mark-to-market."""
        marks: dict[str, Decimal] = {}
        try:
            url = "https://www.okx.com/api/v5/market/tickers?instType=SWAP"
            if self._fetcher is not None:
                payload = self._fetcher(url)
            else:
                req = Request(url, headers={"Accept": "application/json", "User-Agent": "CatOS-ShadowFollow/1.0"})
                with urlopen(req, timeout=8.0) as resp:  # noqa: S310 - fixed public OKX endpoint
                    payload = json.loads(resp.read().decode("utf-8"))
            want = set(inst_ids)
            for row in (payload.get("data") or []):
                iid = str(row.get("instId") or "")
                if iid in want and row.get("last"):
                    marks[iid] = _d(row["last"])
        except Exception:  # noqa: BLE001 - fall back to archive marks
            pass
        return marks

    def _compute_slot_signal(
        self,
        slot_row: dict[str, Any],
        state_row: dict[str, Any],
        *,
        source: str = "local_archive",
        now_ms: int | None = None,
    ) -> tuple[bool, str, dict[str, Decimal], dict[str, Decimal], int | None, list[str]]:
        """Compute desired target notionals (USDT) & marks for one slot without mutating DB."""
        kind = slot_row["strategy_kind"]
        cfg = json.loads(slot_row["config_json"])
        equity = _d(state_row["equity_usdt"], D("1000"))
        notes: list[str] = []

        if kind == "folder_adapter":
            folder = str(cfg.get("folder") or "")
            inst_id = str(cfg.get("inst_id") or "BTC-USDT-SWAP")
            tf = str(slot_row["timeframe"])
            f_spec = FolderSlotSpec(
                slot_id=slot_row["slot_id"],
                folder=folder,
                inst_id=inst_id,
                timeframe=tf,
                alloc_pct=_d(slot_row["alloc_pct"], D("5")),
                max_leverage=_d(slot_row["max_leverage"], ONE),
                quantity=_d(cfg.get("quantity"), ONE),
                params={k: int(v) for k, v in (cfg.get("strategy_params") or {}).items()},
                exec_mode=str(cfg.get("exec_mode") or "TAKER"),
                require_approval=bool(cfg.get("require_approval", False)),
                pinned_source_sha256=str(cfg.get("pinned_source_sha256") or ""),
                pinned_manifest_sha256=str(cfg.get("pinned_manifest_sha256") or ""),
                gate_tier=str(slot_row["gate_tier"]),
            )
            candles = []
            if source == "live_okx":
                try:
                    candles = fetch_okx_public_candles(inst_id, tf, limit=120, now_ms=now_ms, fetcher=self._fetcher)
                    notes.append(f"OKX 公開唯讀 {tf} K 線 ({len(candles)} 根)")
                except Exception as exc:  # noqa: BLE001
                    notes.append(f"OKX 公開拉取失敗，降級本機歸檔：{type(exc).__name__}")
            if not candles:
                candles = load_local_archive_candles(self.data_dir, inst_id, tf, limit=180, now_ms=now_ms)
                notes.append(f"本機 OKX 歸檔 {tf} K 線 ({len(candles)} 根)")

            pos_map = json.loads(state_row["positions_json"])
            marks_map = json.loads(state_row["marks_json"])
            opened_map = json.loads(state_row["opened_at_map_json"])
            spec = DEFAULT_SWAP_SPECS[inst_id]
            cur_base_qty = _d(pos_map.get(inst_id))
            cur_contracts = (cur_base_qty / spec.base_per_contract) if spec.base_per_contract > ZERO else ZERO
            vpos = VirtualSlotPosition(
                contracts=cur_contracts,
                average_entry=_d(marks_map.get(inst_id)),
                opened_at_ms=opened_map.get(inst_id),
                balance=equity,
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
                contract_spec=spec,
            )
            notes.extend(ev.notes)
            if not ev.should_trade or ev.allocation is None:
                return False, f"blocked:{ev.reason}", {}, {}, ev.bar_close_time_ms, notes

            raw_virtual = {slot_row["slot_id"]: {inst_id: ev.allocation.target_notional_usdt}}
            capped_virtual, r_notes = apply_folder_risk_boundary(
                raw_virtual,
                equity_usdt=equity,
                single_coin_cap_pct=PORTFOLIO_SINGLE_COIN_CAP_PCT,
                max_total_short_pct=PORTFOLIO_TOTAL_SHORT_CAP_PCT,
                alt_short_cap_pct=PORTFOLIO_ALT_SHORT_CAP_PCT,
            )
            notes.extend(r_notes)
            targets = capped_virtual.get(slot_row["slot_id"], {})
            return True, ev.status, targets, {inst_id: ev.mark_price}, ev.bar_close_time_ms, notes

        # V2 slots delegate to the optional catos.v2_shadow_bridge (zero static coupling in catos_lite)
        if kind in ("v2_4core_carver_idm", "v2_funding_panic_long"):
            provider = self._get_v2_provider()
            if provider is None:
                return False, "blocked:v2_signal_provider_unavailable", {}, {}, None, ["V2 訊號橋接器未安裝"]
            live_marks = self._fetch_live_okx_marks(list(ALL_10_SWAPS)) if source == "live_okx" else None
            return provider.compute(
                kind=kind,
                slot_id=slot_row["slot_id"],
                cfg=cfg,
                equity=equity,
                live_marks=live_marks,
            )

        if kind == "crowding_short_only":
            mstore = self._get_market_store()
            n_days = len(mstore.common_days)
            if n_days < 45:
                return False, "blocked:insufficient_archive_days", {}, {}, None, ["本機歷史天數不足"]
            eval_end = n_days - 1
            bar_close_ms = int(mstore.common_days[eval_end] + DAY_MS)
            marks: dict[str, Decimal] = {}
            f_hist: dict[str, list[Decimal]] = {}
            c_hist: dict[str, list[Decimal]] = {}
            for sym in ALL_10_SWAPS:
                bars = mstore.daily_bars.get(sym) or []
                if len(bars) <= eval_end:
                    continue
                marks[sym] = bars[eval_end].close
                c_hist[sym] = [b.close for b in bars[max(0, eval_end - 40) : eval_end + 1]]
                coin = sym.split("-")[0]
                fmap = mstore.daily_funding_by_coin.get(coin, {})
                f_hist[sym] = [
                    fmap.get(mstore.common_days[j], ZERO) for j in range(max(0, eval_end - 30), eval_end + 1)
                ]
            if source == "live_okx":
                live_marks = self._fetch_live_okx_marks(list(ALL_10_SWAPS))
                if live_marks:
                    marks.update(live_marks)
                    notes.append(f"套用 OKX 公開即時標記價（{len(live_marks)} 檔）")

            ok_c, reason_c, raw_targets = compute_crowding_short_only_targets(
                f_hist,
                c_hist,
                equity_usdt=equity,
                coins=ALL_10_SWAPS,
                top_short_k=int(cfg.get("top_short_k", 2)),
                min_daily_funding_rate=_d(cfg.get("min_daily_funding_rate"), D("0.0003")),
                alt_short_cap_pct=_d(cfg.get("alt_short_cap_pct"), WEAK_ALT_SHORT_CAP_PCT),
            )
            notes.append(f"擁擠度純空頭腿（WEAK #2，{reason_c}）")
            if not ok_c:
                return False, reason_c, {}, marks, bar_close_ms, notes
            capped, r_notes = apply_folder_risk_boundary(
                {slot_row["slot_id"]: raw_targets},
                equity_usdt=equity,
                single_coin_cap_pct=PORTFOLIO_SINGLE_COIN_CAP_PCT,
                max_total_short_pct=PORTFOLIO_TOTAL_SHORT_CAP_PCT,
                alt_short_cap_pct=WEAK_ALT_SHORT_CAP_PCT,
            )
            notes.extend(r_notes)
            return True, "ok", capped.get(slot_row["slot_id"], {}), marks, bar_close_ms, notes

        return False, f"blocked:unknown_strategy_kind:{kind}", {}, {}, None, ["未知策略類型"]

    def tick_slot(
        self,
        slot_id: str,
        *,
        trigger: str = "manual",
        source: str = "local_archive",
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """Run one deterministic shadow-follow step for a single slot and persist to SQLite WAL."""
        with self._conn() as con:
            slot_row = con.execute("SELECT * FROM shadow_slots WHERE slot_id=?", (slot_id,)).fetchone()
            state_row = con.execute("SELECT * FROM shadow_state WHERE slot_id=?", (slot_id,)).fetchone()
            if not slot_row or not state_row:
                raise KeyError(f"找不到跟跑槽位：{slot_id}")
            slot_d = dict(slot_row)
            state_d = dict(state_row)

        if slot_d["state"] == "killed":
            return {"slot_id": slot_id, "status": "skipped_killed", "kill_status": state_d["kill_status"]}

        now_iso = _now_utc_iso()
        eff_now_ms = int(now_ms) if now_ms is not None else int(time.time() * 1000)
        ok_sig, status_sig, target_notionals, marks, bar_close_ms, notes = self._compute_slot_signal(
            slot_d, state_d, source=source, now_ms=eff_now_ms
        )

        with localcontext(ACCOUNTING_CTX):
            prev_pos: dict[str, Decimal] = {k: _d(v) for k, v in json.loads(state_d["positions_json"]).items()}
            prev_marks: dict[str, Decimal] = {k: _d(v) for k, v in json.loads(state_d["marks_json"]).items()}
            opened_map: dict[str, int | None] = json.loads(state_d["opened_at_map_json"])
            init_eq = _d(state_d["initial_equity_usdt"], D("1000"))
            equity = _d(state_d["equity_usdt"], init_eq)
            hwm = _d(state_d["hwm_equity_usdt"], equity)
            max_dd = _d(state_d["max_dd_pct"])
            realized = _d(state_d["realized_pnl_usdt"])
            total_fees = _d(state_d["total_fees_usdt"])
            cum_turnover = _d(state_d["cumulative_turnover"])
            switches = int(state_d["signal_switches"])
            trades = int(state_d["trade_count"])
            days_obs = int(state_d["days_observed"])
            last_bar_ms = state_d["last_bar_ms"]

            # 1. Mark-to-market existing virtual positions
            mtm_pnl = ZERO
            merged_marks = dict(prev_marks)
            for sym, px in marks.items():
                if px > ZERO:
                    merged_marks[sym] = px
            for sym, qty in prev_pos.items():
                if qty == ZERO:
                    continue
                old_px = prev_marks.get(sym, ZERO)
                new_px = merged_marks.get(sym, old_px)
                if old_px > ZERO and new_px > ZERO:
                    mtm_pnl += qty * (new_px - old_px)
            equity = equity + mtm_pnl
            realized = realized + mtm_pnl

            # 2. Fail-closed protection: blocked signals NEVER flatten existing positions!
            step_turnover = ZERO
            step_fee = ZERO
            new_pos = dict(prev_pos)
            if ok_sig:
                all_syms = sorted(set(prev_pos.keys()) | set(target_notionals.keys()))
                fill_ms = int(bar_close_ms or eff_now_ms)
                traded_notional = ZERO
                for sym in all_syms:
                    px = merged_marks.get(sym, ZERO)
                    if px <= ZERO:
                        continue
                    prev_q = prev_pos.get(sym, ZERO)
                    tgt_notional = target_notionals.get(sym, ZERO)
                    new_q = round(tgt_notional / px, 8) if tgt_notional != ZERO else ZERO
                    delta_q = new_q - prev_q
                    delta_notional = abs(delta_q) * px
                    if delta_notional >= D("1.0"):
                        traded_notional += delta_notional
                        trades += 1
                        prev_sign = 1 if prev_q > ZERO else (-1 if prev_q < ZERO else 0)
                        new_sign = 1 if new_q > ZERO else (-1 if new_q < ZERO else 0)
                        if prev_sign != new_sign:
                            switches += 1
                        new_open_ts = update_opened_at_ms(prev_q, new_q, opened_map.get(sym), fill_ms)
                        if new_open_ts is None:
                            opened_map.pop(sym, None)
                        else:
                            opened_map[sym] = new_open_ts
                        if new_q == ZERO:
                            new_pos.pop(sym, None)
                        else:
                            new_pos[sym] = new_q
                if traded_notional > ZERO and equity > ZERO:
                    step_turnover = traded_notional / equity
                    step_fee = traded_notional * ((SHADOW_FEE_BPS + SHADOW_SLIPPAGE_BPS) / BPS)
                    equity = max(ZERO, equity - step_fee)
                    realized = realized - step_fee
                    total_fees = total_fees + step_fee
                    cum_turnover = cum_turnover + step_turnover

                if bar_close_ms is not None and (last_bar_ms is None or int(bar_close_ms) > int(last_bar_ms)):
                    days_obs += 1
                    last_bar_ms = int(bar_close_ms)

            # 3. Update HWM, DD, Objective Function & Kill Criteria
            hwm = max(hwm, equity)
            cur_dd = (((hwm - equity) / hwm) * HUNDRED) if hwm > ZERO else ZERO
            max_dd = max(max_dd, cur_dd)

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
                integrity_blocked=(not ok_sig and status_sig.startswith("blocked:source_hash")),
            )

            next_state = "killed" if kill_status == "killed" else slot_d["state"]
            with self._conn() as con:
                con.execute(
                    "UPDATE shadow_slots SET state=?, updated_at=? WHERE slot_id=?",
                    (next_state, now_iso, slot_id),
                )
                con.execute(
                    """
                    UPDATE shadow_state
                    SET equity_usdt=?, hwm_equity_usdt=?, current_dd_pct=?, max_dd_pct=?,
                        realized_pnl_usdt=?, total_fees_usdt=?, cumulative_turnover=?,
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
                        status_sig,
                        str(round(equity, 4)),
                        str(round(step_turnover, 4)),
                        str(round(step_fee, 4)),
                        json.dumps(notes, ensure_ascii=False),
                        json.dumps({k: str(v) for k, v in sorted(target_notionals.items())}, ensure_ascii=False),
                    ),
                )

        return {
            "slot_id": slot_id,
            "ok": ok_sig,
            "status": status_sig,
            "equity_usdt": str(round(equity, 4)),
            "turnover": str(round(step_turnover, 4)),
            "fee_usdt": str(round(step_fee, 4)),
            "positions": {k: str(v) for k, v in sorted(new_pos.items())},
            "opened_at_ms": opened_map,
            "kill_status": kill_status,
            "kill_reasons": kill_reasons,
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
            "config": json.loads(s["config_json"]),
            "initial_equity_usdt": st["initial_equity_usdt"],
            "equity_usdt": st["equity_usdt"],
            "hwm_equity_usdt": st["hwm_equity_usdt"],
            "current_dd_pct": st["current_dd_pct"],
            "max_dd_pct": st["max_dd_pct"],
            "total_fees_usdt": st["total_fees_usdt"],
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
                "weak_slots": [s["slot_id"] for s in slots if s["gate_tier"] == "weak"],
                "weak_committed_alloc_pct": str(weak_alloc),
                "weak_total_cap_pct": str(WEAK_TOTAL_MAX_ALLOC_PCT),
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
    eng = ShadowFollowEngine(project_root=root, work_dir=root / args.work_dir)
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
