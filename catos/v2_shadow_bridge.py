"""Bridge connecting CatOS V2 signals (``catos.v2_strategies``) into ``catos_lite.shadow_follow``.

Keeps strict one-way dependency (``catos`` -> ``catos_lite``) so ``catos_lite`` maintains
zero static coupling to full ``catos.*`` modules.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

from catos.v2_strategies import (
    V2Dataset,
    build_carver_ewmac_weights,
    build_funding_reversion_weights,
    build_xsmom_fip_weights,
    combine_strategies_carver_idm,
    load_v2_dataset,
)
from catos_lite.folder_adapter import apply_folder_risk_boundary
from catos_lite.ledger import DAY_MS
from catos_lite.strategies import ALL_10_SWAPS, TREND_9_SWAPS
from tools.strategy_robustness_audit import build_tsmom_weights, simulate_weights_returns

D = Decimal
PORTFOLIO_SINGLE_COIN_CAP_PCT = D("25.0")
PORTFOLIO_TOTAL_SHORT_CAP_PCT = D("35.0")
PORTFOLIO_ALT_SHORT_CAP_PCT = D("10.0")


class V2ShadowSignalProvider:
    """Computes frozen-parameter V2 4-core & funding-panic-long shadow signals (zero look-ahead)."""

    def __init__(self, data_dir: Path | None = None) -> None:
        self.data_dir = data_dir
        self._v2_ds: V2Dataset | None = None

    def _dataset(self) -> V2Dataset:
        if self._v2_ds is None:
            self._v2_ds = load_v2_dataset(self.data_dir)
        return self._v2_ds

    def compute(
        self,
        *,
        kind: str,
        slot_id: str,
        cfg: dict[str, Any],
        equity: Decimal,
        live_marks: dict[str, Decimal] | None = None,
    ) -> tuple[bool, str, dict[str, Decimal], dict[str, Decimal], int | None, list[str]]:
        v2 = self._dataset()
        ds = v2.audit_ds
        n_days = len(ds.common_days)
        eval_end = n_days - 1
        bar_close_ms = int(ds.common_days[eval_end] + DAY_MS)
        marks: dict[str, Decimal] = {}
        notes: list[str] = []

        for sym in ds.swaps:
            c = ds.daily_close[sym][eval_end]
            if c > 0.0:
                marks[sym] = D(f"{c:.8f}").normalize()
        if live_marks:
            marks.update(live_marks)
            notes.append(f"套用 OKX 公開即時標記價（{len(live_marks)} 檔）")

        if kind == "v2_4core_carver_idm":
            start_idx = max(366, eval_end - 220)
            w_tsmom = build_tsmom_weights(v2.store, start_idx=start_idx, end_idx=eval_end + 1)
            w_ewmac = build_carver_ewmac_weights(
                ds,
                start_idx=start_idx,
                end_idx=eval_end + 1,
                coins=TREND_9_SWAPS,
                speeds=((4, 16), (8, 32), (16, 64), (32, 128)),
                fdm=1.26,
                long_only=True,
                spring_confirm_days=0,
                use_idm=True,
            )
            w_fip = build_xsmom_fip_weights(
                v2,
                start_idx=start_idx,
                end_idx=eval_end + 1,
                coins=ALL_10_SWAPS,
                mom_days=14,
                subbar="1d",
                require_trend_sign=True,
                long_id_cap=0.05,
                short_id_cap=0.00,
                short_crash_vol_ratio_cap=2.2,
            )
            w_fund = build_funding_reversion_weights(
                ds,
                start_idx=start_idx,
                end_idx=eval_end + 1,
                coins=ALL_10_SWAPS,
                lookback_days=60,
                z_entry=1.75,
                z_exit=0.40,
                max_hold_days=7,
                mode="panic_long",
            )
            r_tsmom = simulate_weights_returns(ds, w_tsmom[:-1], start_idx=start_idx, fee_bps=5.0) + [0.0]
            r_ewmac = simulate_weights_returns(ds, w_ewmac[:-1], start_idx=start_idx, fee_bps=5.0) + [0.0]
            r_fip = simulate_weights_returns(ds, w_fip[:-1], start_idx=start_idx, fee_bps=5.0) + [0.0]
            r_fund = simulate_weights_returns(ds, w_fund[:-1], start_idx=start_idx, fee_bps=5.0) + [0.0]
            comb = combine_strategies_carver_idm(
                {"tsmom": w_tsmom, "ewmac": w_ewmac, "fip": w_fip, "fund": w_fund},
                {"tsmom": r_tsmom, "ewmac": r_ewmac, "fip": r_fip, "fund": r_fund},
                {"tsmom": 0.30, "ewmac": 0.25, "fip": 0.25, "fund": 0.20},
                target_portfolio_vol=0.14,
                vol_lookback=90,
                corr_lookback=120,
                max_idm=1.55,
                max_gross_leverage=1.50,
            )
            latest_w = comb[-1] if comb else {}
            raw_targets = {
                sym: round(equity * D(f"{w:.6f}"), 2)
                for sym, w in sorted(latest_w.items())
                if abs(w) > 1e-4 and sym in marks
            }
            capped, r_notes = apply_folder_risk_boundary(
                {slot_id: raw_targets},
                equity_usdt=equity,
                single_coin_cap_pct=PORTFOLIO_SINGLE_COIN_CAP_PCT,
                max_total_short_pct=PORTFOLIO_TOTAL_SHORT_CAP_PCT,
                alt_short_cap_pct=PORTFOLIO_ALT_SHORT_CAP_PCT,
            )
            notes.append(f"V2 四核 Carver IDM 訊號（as_of={ds.common_days[eval_end]}，活躍腿 {len(raw_targets)}）")
            notes.extend(r_notes)
            return True, "ok", capped.get(slot_id, {}), marks, bar_close_ms, notes

        if kind == "v2_funding_panic_long":
            start_idx = max(366, eval_end - 90)
            w_fund = build_funding_reversion_weights(
                ds,
                start_idx=start_idx,
                end_idx=eval_end + 1,
                coins=ALL_10_SWAPS,
                lookback_days=int(cfg.get("lookback_days", 60)),
                z_entry=float(cfg.get("z_entry", 1.75)),
                z_exit=float(cfg.get("z_exit", 0.40)),
                max_hold_days=int(cfg.get("max_hold_days", 7)),
                mode=str(cfg.get("mode", "panic_long")),
            )
            latest_w = w_fund[-1] if w_fund else {}
            raw_targets = {
                sym: round(equity * D(f"{w:.6f}"), 2)
                for sym, w in sorted(latest_w.items())
                if abs(w) > 1e-4 and sym in marks
            }
            notes.append(f"V2 恐慌負費保護腿（WEAK #1，活躍腿 {len(raw_targets)}）")
            return True, "ok", raw_targets, marks, bar_close_ms, notes

        return False, f"blocked:unsupported_v2_kind:{kind}", {}, marks, bar_close_ms, ["不支援的 V2 訊號類型"]
