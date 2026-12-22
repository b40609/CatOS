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
from catos_lite.shadow_data import (
    ArchiveTape,
    SlotMarket,
    archive_signature,
    check_daily_window,
    last_closed_day_index,
)
from catos_lite.strategies import ALL_10_SWAPS, TREND_9_SWAPS
from tools.strategy_robustness_audit import (
    DIRECTIONAL_WEIGHTS,
    build_donchian_weights,
    build_tsmom_weights,
    build_xsmom_weights,
    simulate_weights_returns,
)
from tools.strategy_robustness_audit import _combine_weights as combine_fixed_weights

D = Decimal
PORTFOLIO_SINGLE_COIN_CAP_PCT = D("25.0")
PORTFOLIO_TOTAL_SHORT_CAP_PCT = D("35.0")
PORTFOLIO_ALT_SHORT_CAP_PCT = D("10.0")

# Days of input each signal really reads, counted back from the newest closed day.
SIGNAL_DAYS = {"v2_4core_carver_idm": 220, "v2_funding_panic_long": 90}
FUNDING_LOOKBACK_DAYS = 62  # 60-day z-score window plus 2-day smoothing
LONGEST_PRICE_LOOKBACK_DAYS = 366  # TSMOM 365-day horizon
CORE3_DAYS = 400


class V2ShadowSignalProvider:
    """Computes frozen-parameter V2 4-core & funding-panic-long shadow signals (zero look-ahead)."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self.tape = ArchiveTape(self.data_dir)
        self._v2_ds: V2Dataset | None = None
        self._signature: tuple[tuple[str, int, int], ...] = ()
        self._core3: dict[int, dict[int, Decimal]] = {}

    def _dataset(self) -> V2Dataset:
        signature = archive_signature(self.data_dir)
        if self._v2_ds is None or signature != self._signature:
            # load_v2_dataset falls back to other archives on this machine; a missing archive must stay missing.
            if not (self.data_dir / "BTC-USDT-SWAP" / "candles_4h.csv").is_file():
                raise RuntimeError(f"archive missing: {self.data_dir}")
            self._v2_ds = load_v2_dataset(self.data_dir)
            self._signature = signature
            self._core3 = {}
        return self._v2_ds

    def market(self, *, kind: str, slot_id: str, cfg: dict[str, Any], now_ms: int) -> SlotMarket:
        """Archive closes and a lazy target function for one V2 slot, or the reason why they are unusable."""
        if kind not in SIGNAL_DAYS:
            return SlotMarket(reason=f"unsupported_v2_kind:{kind}")
        try:
            v2 = self._dataset()
        except RuntimeError as exc:
            return SlotMarket(reason="archive_unavailable", notes=(str(exc),))
        ds = v2.audit_ds
        eval_end = last_closed_day_index(ds.common_days, now_ms)
        window = SIGNAL_DAYS[kind] + FUNDING_LOOKBACK_DAYS
        reason = check_daily_window(
            common_days=ds.common_days,
            eval_end=eval_end,
            closes_by_sym=ds.daily_close,
            symbols=ALL_10_SWAPS,
            history_days=SIGNAL_DAYS[kind] + LONGEST_PRICE_LOOKBACK_DAYS,
            candle_days=window,
            funding_days=window,
            tape=self.tape,
            now_ms=now_ms,
        )
        bar_close_ms = int(ds.common_days[eval_end] + DAY_MS) if eval_end >= 0 else None
        if reason is not None:
            return SlotMarket(reason=reason, bar_close_ms=bar_close_ms)
        return SlotMarket(
            bar_close_ms=bar_close_ms,
            marks={sym: D(f"{ds.daily_close[sym][eval_end]:.8f}").normalize() for sym in ALL_10_SWAPS},
            as_of_ms=bar_close_ms,
            targets=lambda equity: self._targets(v2, kind, slot_id, cfg, eval_end, equity),
        )

    def core3_daily_returns(self, now_ms: int) -> dict[int, Decimal]:
        """Daily returns of the three live directional cores at 1x, keyed by UTC day close (K5 reference)."""
        v2 = self._dataset()
        ds = v2.audit_ds
        eval_end = last_closed_day_index(ds.common_days, now_ms)
        start = max(366, eval_end - CORE3_DAYS)
        if eval_end <= start:
            return {}
        if eval_end not in self._core3:
            weights = combine_fixed_weights(
                {
                    "core_tsmom_1d": build_tsmom_weights(v2.store, start_idx=start, end_idx=eval_end),
                    "donchian_ens_9": build_donchian_weights(
                        ds, start_idx=start, end_idx=eval_end, stateless_window=260
                    ),
                    "xsmom_14d_stagger7": build_xsmom_weights(v2.store, start_idx=start, end_idx=eval_end),
                },
                DIRECTIONAL_WEIGHTS,
            )
            rets = simulate_weights_returns(ds, weights, start_idx=start, fee_bps=5.66)
            self._core3[eval_end] = {
                int(ds.common_days[start + 1 + i] + DAY_MS): D(f"{r:.12f}") for i, r in enumerate(rets)
            }
        return self._core3[eval_end]

    def _targets(
        self,
        v2: V2Dataset,
        kind: str,
        slot_id: str,
        cfg: dict[str, Any],
        eval_end: int,
        equity: Decimal,
    ) -> tuple[bool, str, dict[str, Decimal], list[str]]:
        ds = v2.audit_ds
        start_idx = max(366, eval_end - SIGNAL_DAYS[kind])
        if kind == "v2_4core_carver_idm":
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
            raw_targets = _notionals(comb[-1] if comb else {}, equity)
            capped, r_notes = apply_folder_risk_boundary(
                {slot_id: raw_targets},
                equity_usdt=equity,
                single_coin_cap_pct=PORTFOLIO_SINGLE_COIN_CAP_PCT,
                max_total_short_pct=PORTFOLIO_TOTAL_SHORT_CAP_PCT,
                alt_short_cap_pct=PORTFOLIO_ALT_SHORT_CAP_PCT,
            )
            note = f"V2 四核 Carver IDM 訊號（as_of={ds.common_days[eval_end]}，活躍腿 {len(raw_targets)}）"
            return True, "ok", capped.get(slot_id, {}), [note, *r_notes]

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
        raw_targets = _notionals(w_fund[-1] if w_fund else {}, equity)
        return True, "ok", raw_targets, [f"V2 恐慌負費保護腿（WEAK #1，活躍腿 {len(raw_targets)}）"]


def _notionals(weights: dict[str, float], equity: Decimal) -> dict[str, Decimal]:
    return {sym: round(equity * D(f"{w:.6f}"), 2) for sym, w in sorted(weights.items()) if abs(w) > 1e-4}
