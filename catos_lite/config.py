"""Single-account, any-capital percentage configuration for CatOS-Lite v3.

Adjudicated by 4.92-year (1,795-day, 2022-01 to 2026-11 incl. 2022 crises & 2023-07-13 XRP +101.7%)
cross-model audit (Codex Astra xhigh + fs_guard):
  - Any capital supported (>= 100 USDT); allocations are strictly percentage-based.
  - Default mode: OKX acctLv=2 single-currency USDT cross-margin (`td_mode="cross"`)
    with Capital Stacking (spot carry + directional 3-core sharing the unified USDT margin pool).
  - Out-of-box default ("demo_first_1x", tightened 2026-12-25 for the public beta trial; the user raises it):
      * directional_multiplier = 1.00x (the 3-core averages ~0.42x gross at 1x)
      * carry_spot_pct = 0% (carry_3_spot_swap disabled by default; full 100% stays in USDT cross pool)
      * reserve_pct = 0% (no idle cash silo; USDT cross pool acts as live cushion)
      * single_coin_dir_cap_pct = 20% (caps single-coin squeeze impact, e.g. XRP +101.7%)
  - The dataclass defaults below equal PRESET_PROFILES["demo_first_1x"] for fresh installations.
    Already-initialized ledgers are decoded via ``from_stored_dict()``, which falls back to
    ``legacy_defaults()`` (20%/30% daily loss, carry 10% enabled) for any missing field/subkey
    so existing installations are never silently tightened or altered on upgrade.
      * disaster_daily_loss_pct = 10% (soft daily loss: alert + pause new entries)
      * hard_daily_loss_pct = 15% (hard daily loss: reduce-only flatten + shared Kill-Switch)
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from decimal import Context, Decimal, FloatOperation, ROUND_HALF_EVEN, localcontext
from typing import Any

D = Decimal
ZERO = D("0")
ONE = D("1")
HUNDRED = D("100")
# Schema version for installation defaults:
#   v1 (pre-2026-12-25, unmarked): 20%/30% daily loss, carry 10% enabled.
#   v2 (2026-12-25+ public beta):  10%/15% daily loss, carry 0% disabled.
CONFIG_SCHEMA_VERSION = 2
DEMO_INSTALL_META_KV = "install_meta_v1"
# Required fields for a complete v2 persisted config / Demo install replica.
REQUIRED_CONFIG_KEYS: frozenset[str] = frozenset(
    {
        "total_capital_usdt",
        "preset_id",
        "carry_spot_pct",
        "reserve_pct",
        "td_mode",
        "contract_leverage",
        "directional_multiplier",
        "single_coin_dir_cap_pct",
        "pause_new_entries",
        "directional_weights",
        "strategy_enabled",
        "disaster_daily_loss_pct",
        "hard_daily_loss_pct",
        "max_total_short_pct",
        "alt_short_single_coin_cap_pct",
        "alt_short_4h_stop_pct",
        "alt_short_neg_funding_alert_pct",
        "health_red_mdd_factor",
    }
)
# Pre-2026-12-25 legacy defaults for existing installations (before new installs were tightened to
# 10%/15% daily loss and carry off). Used when decoding legacy/partial stored ledgers or a directory
# that already has unmarked legacy Demo state without lite_paper.sqlite3, so existing installs never
# silently change.
LEGACY_HARD_DAILY_LOSS_PCT = D("30.0")
LEGACY_DISASTER_DAILY_LOSS_PCT = D("20.0")
LEGACY_CARRY_SPOT_PCT = D("10")
_PRESET_NUMERIC_KEYS: tuple[str, ...] = (
    "td_mode",
    "carry_spot_pct",
    "reserve_pct",
    "directional_multiplier",
    "single_coin_dir_cap_pct",
    "contract_leverage",
    "disaster_daily_loss_pct",
    "hard_daily_loss_pct",
    "max_total_short_pct",
)

ACCOUNTING_CTX = Context(prec=50, rounding=ROUND_HALF_EVEN, Emin=-99, Emax=99)
ACCOUNTING_CTX.traps[FloatOperation] = True

STRATEGY_IDS: tuple[str, ...] = (
    "carry_3_spot_swap",
    "core_tsmom_1d",
    "donchian_ens_9",
    "xsmom_14d_stagger7",
)
DIRECTIONAL_STRATEGY_IDS: tuple[str, ...] = (
    "core_tsmom_1d",
    "donchian_ens_9",
    "xsmom_14d_stagger7",
)

STRATEGY_LABELS: dict[str, str] = {
    "carry_3_spot_swap": "三幣資金費收租 (BTC/DOGE/LINK)",
    "core_tsmom_1d": "BTC 日線多尺度動能 (TSMOM)",
    "donchian_ens_9": "九幣日線唐奇安集成 (Donchian)",
    "xsmom_14d_stagger7": "十幣 14D 七相位跨截面動能",
}

PRESET_PROFILES: dict[str, dict[str, Any]] = {
    # 2026-12-03 使用者「同意建議」：OKX Demo 首輪 48h 先用 1.0x 驗證執行與對帳，穩定後再升 1.5x、2.0x（steady）。
    # 1.0x／1.5x 的 4.92 年組合回測尚未重算，摘要不放未驗證數字。
    "demo_first_1x": {
        "id": "demo_first_1x",
        "label": "預設（1.0x 全倉）",
        "summary": "新安裝的預設 · 收租預設關閉（100% 留 USDT 全倉池）、日損 10% 停新增／15% 全平 · 組合回測數字未重算",
        "td_mode": "cross",
        "carry_spot_pct": "0",
        "reserve_pct": "0",
        "directional_multiplier": "1.00",
        "single_coin_dir_cap_pct": "20",
        "contract_leverage": "3",
        "disaster_daily_loss_pct": "10",
        "hard_daily_loss_pct": "15",
        "max_total_short_pct": "35",
    },
    "demo_step_1_5x": {
        "id": "demo_step_1_5x",
        "label": "模擬盤第二級（1.5x 全倉）",
        "summary": "1.0x 首輪 48h 無異常後升級 · 組合回測數字未重算",
        "td_mode": "cross",
        "carry_spot_pct": "10",
        "reserve_pct": "0",
        "directional_multiplier": "1.50",
        "single_coin_dir_cap_pct": "20",
        "contract_leverage": "3",
        "disaster_daily_loss_pct": "20",
        "hard_daily_loss_pct": "30",
        "max_total_short_pct": "35",
    },
    "steady": {
        "id": "steady",
        "label": "穩健複利（2.0x 全倉）",
        "summary": "4.92 年 CAGR +22.80% · MDD 22.83% · Sharpe 1.06 · 最低壓測保證金率 75.26x",
        "td_mode": "cross",
        "carry_spot_pct": "10",
        "reserve_pct": "0",
        "directional_multiplier": "2.00",
        "single_coin_dir_cap_pct": "20",
        "contract_leverage": "3",
        "disaster_daily_loss_pct": "20",
        "hard_daily_loss_pct": "30",
        "max_total_short_pct": "35",
    },
    "recommended": {
        "id": "recommended",
        "label": "高倍率（3.0x 全倉疊加）",
        "summary": "4.92 年 CAGR +31.80% · MDD 33.66% · Sharpe 1.05 · 最低壓測保證金率 39.03x",
        "td_mode": "cross",
        "carry_spot_pct": "20",
        "reserve_pct": "0",
        "directional_multiplier": "3.00",
        "single_coin_dir_cap_pct": "25",
        "contract_leverage": "3",
        "disaster_daily_loss_pct": "20",
        "hard_daily_loss_pct": "30",
        "max_total_short_pct": "35",
    },
    "aggressive": {
        "id": "aggressive",
        "label": "極限進取（4.0x 全倉紅區）",
        "summary": "4.92 年 CAGR +41.73% · MDD 43.21% · Sharpe 1.04 · 最低壓測保證金率 25.40x",
        "td_mode": "cross",
        "carry_spot_pct": "20",
        "reserve_pct": "0",
        "directional_multiplier": "4.00",
        "single_coin_dir_cap_pct": "35",
        "contract_leverage": "3",
        "disaster_daily_loss_pct": "25",
        "hard_daily_loss_pct": "35",
        "max_total_short_pct": "35",
    },
}


def _d(val: Any) -> Decimal:
    if isinstance(val, Decimal):
        return val
    if isinstance(val, bool):
        raise ValueError("boolean cannot be converted to Decimal")
    return D(str(val))


def _strict_bool(val: Any, field_name: str) -> bool:
    if isinstance(val, bool):
        return val
    raise ValueError(f"{field_name} 須為布林值（true/false），收到：{val!r}")


@dataclass(frozen=True)
class LitePortfolioConfig:
    # Any starting capital (>= 100 USDT); Paper uses this, Demo reads real OKX equity
    total_capital_usdt: Decimal = D("1000")
    preset_id: str = "demo_first_1x"

    # Percentage-based allocation (0..100%) — no hardcoded 1,000 U silos!
    carry_spot_pct: Decimal = D("0")        # % of total equity held as BTC/DOGE/LINK spot (0% default: carry off)
    reserve_pct: Decimal = D("0")           # Optional locked cash reserve % (0% in cross mode so no capital sleeps)
    carry_coins: tuple[str, ...] = ("BTC", "DOGE", "LINK")
    carry_rebalance_drift_pct: Decimal = D("15")  # Rebalance spot <-> USDT when spot drifts > 15% from target
    carry_jump_reduce_pct: Decimal = D("25")      # Isolated fallback paired reduction trigger

    # Margin & separated leverage controls
    acct_lv: int = 2
    td_mode: str = "cross"                  # "cross" (recommended default) | "isolated"
    contract_leverage: Decimal = D("3")     # OKX initial margin leverage setting (separate from strategy multiplier)
    directional_multiplier: Decimal = D("1.00")  # user-adjustable up to max_directional_multiplier
    red_zone_multiplier: Decimal = D("3.50")
    max_directional_multiplier: Decimal = D("5.00")
    single_coin_dir_cap_pct: Decimal = D("20")    # Hard cap on merged directional net notional per coin (% of equity)

    pause_new_entries: bool = False

    directional_weights: dict[str, Decimal] = field(
        default_factory=lambda: {
            "core_tsmom_1d": D("0.34"),
            "donchian_ens_9": D("0.33"),
            "xsmom_14d_stagger7": D("0.33"),
        }
    )
    strategy_enabled: dict[str, bool] = field(
        default_factory=lambda: {
            "carry_3_spot_swap": False,
            "core_tsmom_1d": True,
            "donchian_ens_9": True,
            "xsmom_14d_stagger7": True,
        }
    )

    # Layered daily-loss guard (tightened 2026-12-25 for fresh installs: 10% soft / 15% hard).
    disaster_daily_loss_pct: Decimal = D("10.0")  # Soft daily loss: alert + pause new entries (reductions allowed)
    # 2026-12-07 Phase A (P0-2): layered daily-loss guard. Soft (disaster_daily_loss_pct) stops new risk;
    # Hard flattens this engine's own positions reduce-only, engages the shared Kill-Switch and stays latched
    # across midnight until the user clears it. Always soft <= hard (validated), replacing the old 99% dummy.
    hard_daily_loss_pct: Decimal = D("15.0")  # noqa: RUF009 - same Decimal default style as the fields above
    # 2026-12-07 Phase A (P0-3): merged directional short book cap (sum of |net short| per coin, % of equity).
    # Carry SWAP shorts are excluded (hedged 1:1 by spot). Shorts are scaled pro rata; longs untouched.
    max_total_short_pct: Decimal = D("35.0")  # noqa: RUF009
    # 2026-12-19 B1 (spec 2.2): altcoin-short tail-risk three-layer hard defenses (BTC/ETH & carry excluded).
    alt_short_single_coin_cap_pct: Decimal = D("10.0")  # noqa: RUF009 - locked 8-10% NAV ceiling
    alt_short_4h_stop_pct: Decimal = D("15.0")  # noqa: RUF009 - 4H closed-bar stop-loss for altcoin dir shorts
    alt_short_neg_funding_alert_pct: Decimal = D("-0.30")  # noqa: RUF009 - single-period funding % threshold
    # 2026-12-19 B1 (spec 2.1): three-tier health monitor red-light drawdown factor (> factor * baseline MDD).
    health_red_mdd_factor: Decimal = D("1.5")  # noqa: RUF009
    min_stress_mgn_ratio: Decimal = D("3.0")      # Post-stress (30% market / 40% coin, spot-illiquid) USDT mgnRatio >= 3x
    rebalance_buffer_pct: Decimal = D("0.12")
    min_trade_usdt: Decimal = D("5")

    @property
    def carry_effective_enabled(self) -> bool:
        """True only when carry is both toggled on and allocated > 0%."""
        return bool(self.strategy_enabled.get("carry_3_spot_swap", False)) and self.carry_spot_pct > ZERO

    @property
    def effective_carry_spot_pct(self) -> Decimal:
        """Currently effective carry spot allocation % (0% when carry is disabled)."""
        return self.carry_spot_pct if self.carry_effective_enabled else ZERO

    @property
    def carry_budget_usdt(self) -> Decimal:
        with localcontext(ACCOUNTING_CTX):
            return round(self.total_capital_usdt * (self.effective_carry_spot_pct / HUNDRED), 2)

    @property
    def reserve_budget_usdt(self) -> Decimal:
        with localcontext(ACCOUNTING_CTX):
            return round(self.total_capital_usdt * (self.reserve_pct / HUNDRED), 2)

    @property
    def directional_budget_usdt(self) -> Decimal:
        with localcontext(ACCOUNTING_CTX):
            return round(max(ZERO, self.total_capital_usdt - self.carry_budget_usdt - self.reserve_budget_usdt), 2)

    def normalized_directional_weights(self) -> dict[str, Decimal]:
        with localcontext(ACCOUNTING_CTX):
            active = {
                sid: max(ZERO, _d(self.directional_weights.get(sid, ZERO)))
                for sid in DIRECTIONAL_STRATEGY_IDS
                if self.strategy_enabled.get(sid, True)
            }
            total = sum(active.values(), ZERO)
            if total <= ZERO:
                return {sid: ZERO for sid in DIRECTIONAL_STRATEGY_IDS}
            return {sid: (active.get(sid, ZERO) / total) for sid in DIRECTIONAL_STRATEGY_IDS}

    def validate_daily_loss_thresholds(self) -> list[str]:
        """Validate layered daily-loss guard invariants (used by full validate() and Demo preflight)."""
        errors: list[str] = []
        with localcontext(ACCOUNTING_CTX):
            if self.disaster_daily_loss_pct < D("10") or self.disaster_daily_loss_pct > D("40"):
                errors.append("極端日損停新增防線須介於 10% 至 40%（預設 10%）。")
            if self.hard_daily_loss_pct < D("15") or self.hard_daily_loss_pct > D("50"):
                errors.append("硬日損全平線須介於 15% 至 50%（預設 15%）。")
            if self.hard_daily_loss_pct < self.disaster_daily_loss_pct:
                errors.append(
                    f"硬日損全平線（{self.hard_daily_loss_pct}%）不得低於停新增防線（{self.disaster_daily_loss_pct}%），"
                    "否則會先全平才停新增，分層倒掛。"
                )
        return errors

    def validate(self) -> list[str]:
        errors: list[str] = []
        with localcontext(ACCOUNTING_CTX):
            if self.total_capital_usdt < D("100"):
                errors.append("起始本金不得低於 100 USDT。")
            if self.carry_spot_pct < ZERO or self.carry_spot_pct > D("50"):
                errors.append("套利現貨目標占比須介於 0% 至 50% 之間（須留足夠 USDT 在全倉池扛壓）。")
            if self.reserve_pct < ZERO or self.reserve_pct > D("50"):
                errors.append("獨立備用金占比須介於 0% 至 50% 之間（全倉建議 0%，讓 USDT 成為活防爆池）。")
            if self.carry_spot_pct + self.reserve_pct > D("70"):
                errors.append("套利現貨占比與獨立備用金合計不得超過 70%，須至少保留 30% USDT 作為全倉保證金池。")
            if self.td_mode not in ("cross", "isolated"):
                errors.append("保證金模式僅支援 cross（全倉，推薦）或 isolated（逐倉）。")
            if self.acct_lv != 2:
                errors.append("單帳戶模式須為 OKX acctLv=2（單幣種保證金，支援任意金額零門檻）。")
            if self.contract_leverage < ONE or self.contract_leverage > D("5"):
                errors.append("交易所開倉槓桿須介於 1x 至 5x 之間（全倉推薦 3x，逐倉推薦 2x）。")
            if self.directional_multiplier < ZERO or self.directional_multiplier > self.max_directional_multiplier:
                errors.append(
                    f"策略方向倍率須介於 0.00x 至 {self.max_directional_multiplier}x 之間。"
                )
            if self.single_coin_dir_cap_pct < D("5") or self.single_coin_dir_cap_pct > D("50"):
                errors.append("單幣方向淨名目上限須介於 5% 至 50% 之間（預設 20%，防單幣翻倍軋空）。")
            errors.extend(self.validate_daily_loss_thresholds())
            if self.max_total_short_pct < D("5") or self.max_total_short_pct > D("200"):
                errors.append("全組合總空頭名目上限須介於 5% 至 200%（預設 35%）。")
            if self.alt_short_single_coin_cap_pct < D("1") or self.alt_short_single_coin_cap_pct > D("10"):
                errors.append("山寨單幣空頭硬上限須介於 1% 至 10% NAV（規格 2.2 鎖死 8%–10%，預設 10%）。")
            if self.alt_short_4h_stop_pct < D("3") or self.alt_short_4h_stop_pct > D("50"):
                errors.append("山寨空頭 4H 收盤停損比例須介於 3% 至 50%（預設 15%）。")
            if self.alt_short_neg_funding_alert_pct < D("-5") or self.alt_short_neg_funding_alert_pct > ZERO:
                errors.append("山寨空頭負資金費警戒門檻須介於 -5% 至 0%（預設 -0.30%）。")
            if self.health_red_mdd_factor < D("1.1") or self.health_red_mdd_factor > D("3.0"):
                errors.append("分級監控紅燈回撤倍數須介於 1.1x 至 3.0x（預設 1.5x）。")
        return errors

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_capital_usdt": str(round(self.total_capital_usdt, 2)),
            "preset_id": self.preset_id,
            "carry_spot_pct": str(round(self.carry_spot_pct, 2)),
            "effective_carry_spot_pct": str(round(self.effective_carry_spot_pct, 2)),
            "reserve_pct": str(round(self.reserve_pct, 2)),
            "usdt_pool_pct": str(round(HUNDRED - self.effective_carry_spot_pct - self.reserve_pct, 2)),
            "carry_budget_usdt": str(self.carry_budget_usdt),
            "directional_budget_usdt": str(self.directional_budget_usdt),
            "reserve_budget_usdt": str(self.reserve_budget_usdt),
            "carry_coins": list(self.carry_coins),
            "carry_rebalance_drift_pct": str(self.carry_rebalance_drift_pct),
            "carry_jump_reduce_pct": str(self.carry_jump_reduce_pct),
            "acct_lv": int(self.acct_lv),
            "td_mode": self.td_mode,
            "contract_leverage": str(self.contract_leverage),
            "directional_multiplier": str(self.directional_multiplier),
            "red_zone_multiplier": str(self.red_zone_multiplier),
            "max_directional_multiplier": str(self.max_directional_multiplier),
            "single_coin_dir_cap_pct": str(round(self.single_coin_dir_cap_pct, 2)),
            "pause_new_entries": bool(self.pause_new_entries),
            "directional_weights": {k: str(v) for k, v in self.directional_weights.items()},
            "strategy_enabled": {k: bool(v) for k, v in self.strategy_enabled.items()},
            "disaster_daily_loss_pct": str(self.disaster_daily_loss_pct),
            "hard_daily_loss_pct": str(self.hard_daily_loss_pct),
            "max_total_short_pct": str(self.max_total_short_pct),
            "alt_short_single_coin_cap_pct": str(self.alt_short_single_coin_cap_pct),
            "alt_short_4h_stop_pct": str(self.alt_short_4h_stop_pct),
            "alt_short_neg_funding_alert_pct": str(self.alt_short_neg_funding_alert_pct),
            "health_red_mdd_factor": str(self.health_red_mdd_factor),
            "min_stress_mgn_ratio": str(self.min_stress_mgn_ratio),
            "rebalance_buffer_pct": str(self.rebalance_buffer_pct),
            "min_trade_usdt": str(self.min_trade_usdt),
        }

    @classmethod
    def legacy_defaults(cls) -> LitePortfolioConfig:
        """Pre-2026-12-25 defaults (20%/30% daily loss, carry 10% enabled) for existing installations."""
        return cls(
            preset_id="demo_first_1x",
            carry_spot_pct=LEGACY_CARRY_SPOT_PCT,
            strategy_enabled={sid: True for sid in STRATEGY_IDS},
            disaster_daily_loss_pct=LEGACY_DISASTER_DAILY_LOSS_PCT,
            hard_daily_loss_pct=LEGACY_HARD_DAILY_LOSS_PCT,
        )

    @classmethod
    def _build_from_merged(
        cls,
        merged: dict[str, Any],
        *,
        ref: LitePortfolioConfig,
        dw: dict[str, Decimal],
        se: dict[str, bool],
        soft: Decimal,
        hard: Decimal,
    ) -> LitePortfolioConfig:
        coins = (
            tuple(merged["carry_coins"])
            if isinstance(merged.get("carry_coins"), list) and merged["carry_coins"]
            else ref.carry_coins
        )
        return cls(
            total_capital_usdt=_d(merged.get("total_capital_usdt", ref.total_capital_usdt)),
            preset_id=str(merged.get("preset_id", ref.preset_id)),
            carry_spot_pct=_d(merged.get("carry_spot_pct", ref.carry_spot_pct)),
            reserve_pct=_d(merged.get("reserve_pct", ref.reserve_pct)),
            carry_coins=coins,
            carry_rebalance_drift_pct=_d(merged.get("carry_rebalance_drift_pct", ref.carry_rebalance_drift_pct)),
            carry_jump_reduce_pct=_d(merged.get("carry_jump_reduce_pct", ref.carry_jump_reduce_pct)),
            acct_lv=int(merged.get("acct_lv", ref.acct_lv)),
            td_mode=str(merged.get("td_mode", ref.td_mode)),
            contract_leverage=_d(merged.get("contract_leverage", ref.contract_leverage)),
            directional_multiplier=_d(merged.get("directional_multiplier", ref.directional_multiplier)),
            red_zone_multiplier=ref.red_zone_multiplier,
            max_directional_multiplier=ref.max_directional_multiplier,
            single_coin_dir_cap_pct=_d(merged.get("single_coin_dir_cap_pct", ref.single_coin_dir_cap_pct)),
            pause_new_entries=(
                _strict_bool(merged["pause_new_entries"], "pause_new_entries")
                if "pause_new_entries" in merged
                else ref.pause_new_entries
            ),
            directional_weights=dw,
            strategy_enabled=se,
            disaster_daily_loss_pct=soft,
            hard_daily_loss_pct=hard,
            max_total_short_pct=_d(merged.get("max_total_short_pct", ref.max_total_short_pct)),
            alt_short_single_coin_cap_pct=_d(merged.get("alt_short_single_coin_cap_pct", ref.alt_short_single_coin_cap_pct)),
            alt_short_4h_stop_pct=_d(merged.get("alt_short_4h_stop_pct", ref.alt_short_4h_stop_pct)),
            alt_short_neg_funding_alert_pct=_d(merged.get("alt_short_neg_funding_alert_pct", ref.alt_short_neg_funding_alert_pct)),
            health_red_mdd_factor=_d(merged.get("health_red_mdd_factor", ref.health_red_mdd_factor)),
            min_stress_mgn_ratio=ref.min_stress_mgn_ratio,
            rebalance_buffer_pct=_d(merged.get("rebalance_buffer_pct", ref.rebalance_buffer_pct)),
            min_trade_usdt=_d(merged.get("min_trade_usdt", ref.min_trade_usdt)),
        )

    @classmethod
    def from_stored_dict(cls, raw: dict[str, Any] | None) -> LitePortfolioConfig:
        """Decode a persisted config from an already-initialized ledger.

        New installs always persist every field explicitly via ``to_dict()``, so explicit keys/subkeys
        in ``raw`` always win (preserving 10%/15% and carry off on new ledgers). Any missing key or
        missing ``strategy_enabled`` subkey can only come from an older/partial ledger and therefore
        falls back to the pre-2026-12-25 legacy defaults (20%/30%, carry 10% enabled) and the legacy
        preset table, never silently adopting the tighter new-install defaults or inverting soft > hard.
        """
        data = dict(raw) if isinstance(raw, dict) else {}
        ref = cls.legacy_defaults()
        merged = dict(data)
        pid = merged.get("preset_id")
        if isinstance(pid, str) and pid in PRESET_PROFILES and pid != "demo_first_1x":
            preset_vals = PRESET_PROFILES[pid]
            for k in _PRESET_NUMERIC_KEYS:
                if k in preset_vals:
                    merged.setdefault(k, preset_vals[k])

        dw = dict(ref.directional_weights)
        if isinstance(merged.get("directional_weights"), dict):
            for sid in DIRECTIONAL_STRATEGY_IDS:
                if sid in merged["directional_weights"]:
                    dw[sid] = _d(merged["directional_weights"][sid])
        se = dict(ref.strategy_enabled)
        if isinstance(merged.get("strategy_enabled"), dict):
            for sid in STRATEGY_IDS:
                if sid in merged["strategy_enabled"]:
                    se[sid] = _strict_bool(merged["strategy_enabled"][sid], f"strategy_enabled.{sid}")

        soft = _d(merged.get("disaster_daily_loss_pct", ref.disaster_daily_loss_pct))
        if "hard_daily_loss_pct" in data:
            # Explicit hard line in stored config (even if inverted) is kept verbatim for validate().
            hard = _d(data["hard_daily_loss_pct"])
        else:
            # Missing hard line in a legacy/partial stored config: never drop below saved soft line.
            base_hard = _d(merged.get("hard_daily_loss_pct", ref.hard_daily_loss_pct))
            hard = max(base_hard, soft)
        return cls._build_from_merged(merged, ref=ref, dw=dw, se=se, soft=soft, hard=hard)

    @classmethod
    def from_strict_v2_dict(cls, raw: Any, *, require_valid: bool = True) -> LitePortfolioConfig:
        """Strictly decode a v2 persisted config; never backfills missing keys with legacy or fresh defaults."""
        if not isinstance(raw, dict):
            raise ValueError("v2 設定格式錯誤：必須為物件（dict）。")
        missing = sorted(REQUIRED_CONFIG_KEYS - set(raw.keys()))
        if missing:
            raise ValueError(f"v2 設定缺少必要欄位：{', '.join(missing)}。")
        raw_dw = raw.get("directional_weights")
        if not isinstance(raw_dw, dict) or any(sid not in raw_dw for sid in DIRECTIONAL_STRATEGY_IDS):
            raise ValueError("v2 設定缺少完整的 directional_weights 權重。")
        raw_se = raw.get("strategy_enabled")
        if not isinstance(raw_se, dict) or any(sid not in raw_se for sid in STRATEGY_IDS):
            raise ValueError("v2 設定缺少完整的 strategy_enabled 策略開關。")
        ref = cls()
        dw = {sid: _d(raw_dw[sid]) for sid in DIRECTIONAL_STRATEGY_IDS}
        se = {sid: _strict_bool(raw_se[sid], f"strategy_enabled.{sid}") for sid in STRATEGY_IDS}
        soft = _d(raw["disaster_daily_loss_pct"])
        hard = _d(raw["hard_daily_loss_pct"])
        cfg = cls._build_from_merged(raw, ref=ref, dw=dw, se=se, soft=soft, hard=hard)
        if require_valid:
            errors = cfg.validate()
            if errors:
                raise ValueError("v2 設定驗證未過：" + "；".join(errors))
        return cfg

    @classmethod
    def parse_v2_install_meta(cls, meta: Any) -> tuple[LitePortfolioConfig, int]:
        """Strictly decode Demo ``install_meta_v1``; raises ValueError on version mismatch, truncation or invalid values."""
        if not isinstance(meta, dict):
            raise ValueError("install_meta_v1 格式錯誤：必須為物件（dict）。")
        ver = meta.get("schema_version")
        if type(ver) is not int or ver != CONFIG_SCHEMA_VERSION:
            raise ValueError(f"不支援的 install_meta_v1 版本：{ver!r}（僅支援版本 {CONFIG_SCHEMA_VERSION}）。")
        rev_raw = meta.get("config_rev", 0)
        if type(rev_raw) is not int or rev_raw < 0:
            raise ValueError(f"無效的 install_meta_v1.config_rev：{rev_raw!r}。")
        cfg = cls.from_strict_v2_dict(meta.get("effective_config"), require_valid=True)
        return cfg, rev_raw

    @classmethod
    def from_v2_meta(cls, meta: Any) -> LitePortfolioConfig:
        """Strictly restore effective config from v2 Demo install metadata (never falls back to fresh defaults)."""
        cfg, _ = cls.parse_v2_install_meta(meta)
        return cfg

    @classmethod
    def apply_patch(cls, raw_patch: dict[str, Any], *, base: LitePortfolioConfig) -> LitePortfolioConfig:
        """Apply a partial update or preset switch on top of an existing ``base`` config.

        Switching ``preset_id`` updates the preset's numeric parameters, but NEVER re-enables a carry
        strategy that is currently inactive (either boolean False or ``carry_spot_pct == 0``) unless
        the caller explicitly enables it or supplies ``carry_spot_pct`` in ``raw_patch``.
        """
        ref = base
        merged = dict(raw_patch)
        pid = merged.get("preset_id")
        switched_preset = isinstance(pid, str) and pid in PRESET_PROFILES and pid != ref.preset_id
        preset_vals = PRESET_PROFILES[pid] if switched_preset else None

        dw = dict(ref.directional_weights)
        if isinstance(merged.get("directional_weights"), dict):
            for sid in DIRECTIONAL_STRATEGY_IDS:
                if sid in merged["directional_weights"]:
                    dw[sid] = _d(merged["directional_weights"][sid])

        se = dict(ref.strategy_enabled)
        raw_se = merged.get("strategy_enabled")
        if raw_se is not None and not isinstance(raw_se, dict):
            raise ValueError("strategy_enabled 須為對應表（dict）。")
        explicit_carry_toggle = isinstance(raw_se, dict) and "carry_3_spot_swap" in raw_se
        if isinstance(raw_se, dict):
            for sid in STRATEGY_IDS:
                if sid in raw_se:
                    se[sid] = _strict_bool(raw_se[sid], f"strategy_enabled.{sid}")

        was_carry_active = ref.carry_effective_enabled
        explicit_enable_carry = (
            explicit_carry_toggle
            and se.get("carry_3_spot_swap", False)
            and not bool(ref.strategy_enabled.get("carry_3_spot_swap", False))
        )

        if preset_vals is not None:
            for k in _PRESET_NUMERIC_KEYS:
                if k not in preset_vals:
                    continue
                if k == "carry_spot_pct":
                    # Only apply the new preset's carry_spot_pct when carry was already active (both
                    # toggled on and > 0%) and remains enabled, or when the caller explicitly flipped
                    # carry from False to True in this patch. Inactive carry (False or 0%) stays off/0%.
                    if (was_carry_active and se.get("carry_3_spot_swap", False)) or explicit_enable_carry:
                        merged.setdefault(k, preset_vals[k])
                else:
                    merged.setdefault(k, preset_vals[k])
            # Switching down to a zero-carry preset (e.g. demo_first_1x) turns carry off unless
            # the caller explicitly asked to keep it enabled (never the reverse: never auto-enables).
            if not explicit_carry_toggle and _d(merged.get("carry_spot_pct", ref.carry_spot_pct)) <= ZERO:
                se["carry_3_spot_swap"] = False

        soft = _d(merged.get("disaster_daily_loss_pct", ref.disaster_daily_loss_pct))
        if "hard_daily_loss_pct" in raw_patch:
            hard = _d(raw_patch["hard_daily_loss_pct"])
        elif preset_vals is not None and "hard_daily_loss_pct" in preset_vals:
            hard = _d(preset_vals["hard_daily_loss_pct"])
        else:
            hard = ref.hard_daily_loss_pct
        return cls._build_from_merged(merged, ref=ref, dw=dw, se=se, soft=soft, hard=hard)

    @classmethod
    def from_preset(cls, preset_id: str, overrides: dict[str, Any] | None = None) -> LitePortfolioConfig:
        """Construct a fresh config from a named preset profile plus optional explicit overrides.

        Never injects pre-2026-12-25 legacy 30% hard-loss fallbacks; legacy stored ledgers must go
        through ``from_stored_dict()``.
        """
        raw = dict(overrides) if isinstance(overrides, dict) else {}
        raw.setdefault("preset_id", preset_id)
        ref = cls()
        merged = dict(raw)
        preset_vals = PRESET_PROFILES.get(preset_id)
        if preset_vals is not None:
            for k in _PRESET_NUMERIC_KEYS:
                if k in preset_vals:
                    merged.setdefault(k, preset_vals[k])

        dw = dict(ref.directional_weights)
        if isinstance(merged.get("directional_weights"), dict):
            for sid in DIRECTIONAL_STRATEGY_IDS:
                if sid in merged["directional_weights"]:
                    dw[sid] = _d(merged["directional_weights"][sid])
        se = dict(ref.strategy_enabled)
        raw_se = raw.get("strategy_enabled")
        if raw_se is not None and not isinstance(raw_se, dict):
            raise ValueError("strategy_enabled 須為對應表（dict）。")
        if preset_vals is not None and not (isinstance(raw_se, dict) and "carry_3_spot_swap" in raw_se):
            se["carry_3_spot_swap"] = _d(merged.get("carry_spot_pct", ref.carry_spot_pct)) > ZERO
        if isinstance(raw_se, dict):
            for sid in STRATEGY_IDS:
                if sid in raw_se:
                    se[sid] = _strict_bool(raw_se[sid], f"strategy_enabled.{sid}")

        soft = _d(merged.get("disaster_daily_loss_pct", ref.disaster_daily_loss_pct))
        hard = _d(merged.get("hard_daily_loss_pct", ref.hard_daily_loss_pct))
        return cls._build_from_merged(merged, ref=ref, dw=dw, se=se, soft=soft, hard=hard)

    @classmethod
    def from_dict(cls, raw: dict[str, Any], base: LitePortfolioConfig | None = None) -> LitePortfolioConfig:
        if base is not None:
            return cls.apply_patch(raw, base=base)
        if not raw:
            return cls()
        pid = raw.get("preset_id")
        if isinstance(pid, str) and pid in PRESET_PROFILES:
            # Backward-compatible decoding for pre-Phase-A dicts passed to from_dict() without
            # hard_daily_loss_pct (e.g. legacy soft=20 on demo_first_1x or soft=40 on recommended).
            if "hard_daily_loss_pct" not in raw and "disaster_daily_loss_pct" in raw:
                soft = _d(raw["disaster_daily_loss_pct"])
                preset_hard = _d(PRESET_PROFILES[pid]["hard_daily_loss_pct"])
                if soft > preset_hard:
                    base_hard = max(preset_hard, LEGACY_HARD_DAILY_LOSS_PCT) if pid == "demo_first_1x" else preset_hard
                    return cls.from_preset(pid, {**raw, "hard_daily_loss_pct": str(max(base_hard, soft))})
            return cls.from_preset(pid, raw)
        # Standalone dict without preset_id (e.g. legacy pre-Phase-A snippet with only soft loss):
        # preserve pre-2026-12-07 30% hard fallback when soft is explicitly supplied without hard.
        ref = cls()
        merged = dict(raw)
        dw = dict(ref.directional_weights)
        if isinstance(merged.get("directional_weights"), dict):
            for sid in DIRECTIONAL_STRATEGY_IDS:
                if sid in merged["directional_weights"]:
                    dw[sid] = _d(merged["directional_weights"][sid])
        se = dict(ref.strategy_enabled)
        if isinstance(merged.get("strategy_enabled"), dict):
            for sid in STRATEGY_IDS:
                if sid in merged["strategy_enabled"]:
                    se[sid] = _strict_bool(merged["strategy_enabled"][sid], f"strategy_enabled.{sid}")
        soft = _d(merged.get("disaster_daily_loss_pct", ref.disaster_daily_loss_pct))
        if "hard_daily_loss_pct" in raw:
            hard = _d(raw["hard_daily_loss_pct"])
        elif "disaster_daily_loss_pct" in raw:
            hard = max(LEGACY_HARD_DAILY_LOSS_PCT, soft)
        else:
            hard = max(ref.hard_daily_loss_pct, soft)
        return cls._build_from_merged(merged, ref=ref, dw=dw, se=se, soft=soft, hard=hard)


def pending_limits(old: LitePortfolioConfig, requested: LitePortfolioConfig) -> LitePortfolioConfig:
    """未確認時保留原配置，只納入收緊的限制。兩條日損線各自比較，避免混合更新放寬其中一條。"""
    limits = {
        name: min(getattr(old, name), getattr(requested, name))
        for name in (
            "disaster_daily_loss_pct", "hard_daily_loss_pct", "directional_multiplier",
            "contract_leverage", "single_coin_dir_cap_pct", "max_total_short_pct",
            "alt_short_single_coin_cap_pct", "alt_short_4h_stop_pct", "health_red_mdd_factor",
            "carry_spot_pct",
        )
    }
    return replace(
        old, **limits,
        pause_new_entries=old.pause_new_entries or requested.pause_new_entries,
        strategy_enabled={sid: old.strategy_enabled[sid] and requested.strategy_enabled[sid] for sid in STRATEGY_IDS},
    )


def build_install_meta_payload(config: LitePortfolioConfig, *, config_rev: int = 0) -> dict[str, Any]:
    """Structured v2 installation metadata persisted into lite_demo.sqlite3 (no DB schema change)."""
    return {
        "schema_version": CONFIG_SCHEMA_VERSION,
        "config_rev": int(max(0, config_rev)),
        "effective_config": config.to_dict(),
        "updated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
