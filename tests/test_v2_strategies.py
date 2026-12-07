"""Zero-lookahead causal invariance & mathematical unit tests for `catos.v2_strategies`."""

from __future__ import annotations

import copy
import unittest

from catos.v2_strategies import (
    Bar4H,
    V2Dataset,
    _precompute_coin_ewmac_series,
    apply_spring_confirmation,
    build_carver_ewmac_weights,
    build_funding_reversion_weights,
    build_ibs_4h_eod_weights,
    build_ibs_reversion_weights,
    build_xsmom_fip_weights,
    combine_strategies_carver_idm,
    compute_fip_id,
    simulate_ibs_4h_daily_returns,
)
from tests.test_backtest_os import _make_offline_v2_dataset
from tools.strategy_robustness_audit import AuditDataset


def _corrupt_future_after(v2: V2Dataset, cutoff_day_idx: int) -> V2Dataset:
    """Mutate every price and funding observation strictly after day `cutoff_day_idx` close."""
    ds = v2.audit_ds
    cutoff_close_ms = ds.common_days[cutoff_day_idx] + 86_400_000

    d_open = copy.deepcopy(ds.daily_open)
    d_high = copy.deepcopy(ds.daily_high)
    d_low = copy.deepcopy(ds.daily_low)
    d_close = copy.deepcopy(ds.daily_close)
    d_fund = copy.deepcopy(ds.daily_funding)
    b4_map = copy.deepcopy(ds.bar4h_close_by_sym)
    bars_4h: dict[str, list[Bar4H]] = {}
    fund_ev = copy.deepcopy(v2.funding_events_by_sym)

    for sym in ds.swaps:
        for i in range(cutoff_day_idx + 1, len(ds.common_days)):
            d_open[sym][i] *= 9.5
            d_high[sym][i] *= 12.0
            d_low[sym][i] *= 0.05
            d_close[sym][i] *= 0.10
            d_fund[sym][i] = -0.05

        mut_b4: list[Bar4H] = []
        for b in v2.bars_4h[sym]:
            if b.close_time_ms > cutoff_close_ms:
                nb = Bar4H(
                    open_time_ms=b.open_time_ms,
                    close_time_ms=b.close_time_ms,
                    open=b.open * 8.0,
                    high=b.high * 15.0,
                    low=b.low * 0.02,
                    close=b.close * 0.08,
                )
                mut_b4.append(nb)
                b4_map[sym][b.close_time_ms] = nb.close
            else:
                mut_b4.append(b)
        bars_4h[sym] = mut_b4

        for ts in list(fund_ev[sym].keys()):
            if ts > cutoff_close_ms:
                fund_ev[sym][ts] = 0.09

    mut_ds = AuditDataset(
        common_days=list(ds.common_days),
        dates=list(ds.dates),
        swaps=ds.swaps,
        daily_open=d_open,
        daily_high=d_high,
        daily_low=d_low,
        daily_close=d_close,
        daily_funding=d_fund,
        bar4h_close_by_sym=b4_map,
    )
    return V2Dataset(
        store=v2.store,
        audit_ds=mut_ds,
        bars_4h=bars_4h,
        close_times_4h=v2.close_times_4h,
        funding_events_by_sym=fund_ev,
    )


class V2StrategyCausalInvarianceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.v2_clean = _make_offline_v2_dataset(n_days=340, seed=31)
        cls.cutoff = 280
        cls.v2_mut = _corrupt_future_after(cls.v2_clean, cls.cutoff)

    def test_fip_information_discreteness_formula(self):
        # Smooth upward trend (all positive sub-returns): ID -> -1.0
        self.assertAlmostEqual(compute_fip_id(0.25, [0.02] * 10), -1.0, places=9)
        # Discrete lottery jump (+30% in 1 bar, -1% in 9 bars): %neg=0.9, %pos=0.1 -> ID = +0.8
        self.assertAlmostEqual(compute_fip_id(0.20, [0.30] + [-0.01] * 9), 0.8, places=9)
        # Smooth downward trend (all negative sub-returns, PRET < 0): sign=-1 * (1.0 - 0.0) = -1.0
        self.assertAlmostEqual(compute_fip_id(-0.25, [-0.02] * 10), -1.0, places=9)

    def test_spring_3d_confirmation_blocks_1_and_2_day_whipsaws_but_exits_immediately(self):
        forecasts = [0.0, 8.0, 9.0, -2.0, 7.0, 8.0, 10.0, 12.0, -1.0, 5.0]
        closes = [100.0, 102.0, 103.0, 99.0, 101.0, 103.0, 105.0, 106.0, 98.0, 100.0]
        lows = [c - 1.0 for c in closes]
        highs = [c + 1.0 for c in closes]
        gated = apply_spring_confirmation(forecasts, closes, lows, highs, confirm_days=3, deadband=1.0, long_only=True)
        # Indices 1,2 are a 2-day fakeout -> blocked (0.0)
        self.assertEqual(gated[1], 0.0)
        self.assertEqual(gated[2], 0.0)
        # Indices 4,5 are days 1,2 of new streak -> blocked; index 6 is day 3 -> confirmed!
        self.assertEqual(gated[4], 0.0)
        self.assertEqual(gated[5], 0.0)
        self.assertEqual(gated[6], 10.0)
        self.assertEqual(gated[7], 12.0)
        # Index 8 drops below 0 -> immediate zero-delay exit!
        self.assertEqual(gated[8], 0.0)

    def test_all_v2_strategies_and_idm_combiner_have_strict_zero_lookahead(self):
        start_idx = 210
        end_idx = 320
        check_len = self.cutoff - start_idx + 1  # indices start_idx .. cutoff inclusive

        # 1. XSMOM FIP (both 1D and 4H subbar)
        for sub in ("1d", "4h"):
            wa = build_xsmom_fip_weights(self.v2_clean, start_idx=start_idx, end_idx=end_idx, subbar=sub)
            wb = build_xsmom_fip_weights(self.v2_mut, start_idx=start_idx, end_idx=end_idx, subbar=sub)
            self.assertEqual(wa[:check_len], wb[:check_len], f"look-ahead detected in xsmom_fip ({sub})")

        # 2. Carver EWMAC + IDM + SPRING 3D
        ca = build_carver_ewmac_weights(self.v2_clean.audit_ds, start_idx=start_idx, end_idx=end_idx, spring_confirm_days=3, use_idm=True)
        cb = build_carver_ewmac_weights(self.v2_mut.audit_ds, start_idx=start_idx, end_idx=end_idx, spring_confirm_days=3, use_idm=True)
        self.assertEqual(ca[:check_len], cb[:check_len], "look-ahead detected in carver_ewmac")

        # 3. IBS Uptrend Reversion (1D, 4H EOD causal weights, & 4H intraday returns)
        ia = build_ibs_reversion_weights(self.v2_clean.audit_ds, start_idx=start_idx, end_idx=end_idx)
        ib = build_ibs_reversion_weights(self.v2_mut.audit_ds, start_idx=start_idx, end_idx=end_idx)
        self.assertEqual(ia[:check_len], ib[:check_len], "look-ahead detected in ibs_1d")

        eod4_a = build_ibs_4h_eod_weights(self.v2_clean, start_idx=start_idx, end_idx=end_idx)
        eod4_b = build_ibs_4h_eod_weights(self.v2_mut, start_idx=start_idx, end_idx=end_idx)
        self.assertEqual(eod4_a[:check_len], eod4_b[:check_len], "look-ahead detected in build_ibs_4h_eod_weights")

        # For 4H returns, step `k` accrues PnL over (day_k close -> day_{k+1} close), so up to cutoff - 1 returns must match
        r4a, w4a = simulate_ibs_4h_daily_returns(self.v2_clean, start_idx=start_idx, end_idx=end_idx)
        r4b, w4b = simulate_ibs_4h_daily_returns(self.v2_mut, start_idx=start_idx, end_idx=end_idx)
        self.assertEqual(r4a[: check_len - 1], r4b[: check_len - 1], "look-ahead detected in ibs_4h")
        self.assertEqual(w4a[: check_len - 1], w4b[: check_len - 1])

        # 4. Extreme Funding Reversion
        fa = build_funding_reversion_weights(self.v2_clean.audit_ds, start_idx=start_idx, end_idx=end_idx, mode="symmetric")
        fb = build_funding_reversion_weights(self.v2_mut.audit_ds, start_idx=start_idx, end_idx=end_idx, mode="symmetric")
        self.assertEqual(fa[:check_len], fb[:check_len], "look-ahead detected in funding_reversion")

        # 5. Cross-Strategy Carver IDM Combiner (at step t, must NOT peek at strategy return[t])
        fake_rets_a = {"s1": [0.002 * ((i % 5) - 2) for i in range(end_idx - start_idx)], "s2": [0.001 * ((i % 7) - 3) for i in range(end_idx - start_idx)]}
        fake_rets_b = copy.deepcopy(fake_rets_a)
        # Corrupt realized return from step (check_len - 1) onward (which occurs AFTER decision at check_len - 1!)
        for idx_r in range(check_len - 1, end_idx - start_idx):
            fake_rets_b["s1"][idx_r] = -0.95
            fake_rets_b["s2"][idx_r] = 0.99
        comb_a = combine_strategies_carver_idm({"s1": ca, "s2": fa}, fake_rets_a, {"s1": 0.5, "s2": 0.5}, vol_lookback=30, corr_lookback=40)
        comb_b = combine_strategies_carver_idm({"s1": cb, "s2": fb}, fake_rets_b, {"s1": 0.5, "s2": 0.5}, vol_lookback=30, corr_lookback=40)
        self.assertEqual(comb_a[:check_len], comb_b[:check_len], "look-ahead detected in combine_strategies_carver_idm")

    def test_ewmac_ignores_midstream_zero_padded_days_without_pulling_ema_toward_zero(self):
        clean_closes = [100.0 + i * 0.5 for i in range(120)]
        gapped_closes = list(clean_closes)
        gapped_closes[80] = 0.0  # missing day zero-padded mid-series
        f_clean, _ = _precompute_coin_ewmac_series(clean_closes, ((8, 32),))
        f_gap, _ = _precompute_coin_ewmac_series(gapped_closes, ((8, 32),))
        # On day 81, price is ~140.5; if EMA were pulled to 0 on day 80, forecast would jump to +20 cap with huge distortion
        self.assertGreater(f_gap[81], 0.0)
        self.assertAlmostEqual(f_gap[81], f_clean[80], delta=1.5)


if __name__ == "__main__":
    unittest.main()
