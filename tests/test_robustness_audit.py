"""Unit tests for tools/strategy_robustness_audit.py."""

from __future__ import annotations

import math
import random
import sys
import unittest
from decimal import Decimal
from pathlib import Path

from catos_lite.ledger import DAY_MS
from catos_lite.strategies import DailyBar, compute_donchian_ensemble_9

REPO = Path(__file__).resolve().parents[1]
TOOLS = REPO / "tools"
for _p in (str(REPO), str(TOOLS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import strategy_robustness_audit as audit


def _make_synthetic_dataset(n_days: int = 520, *, seed: int = 7) -> audit.AuditDataset:
    rng = random.Random(seed)
    t0 = 1_700_000_000_000 - (1_700_000_000_000 % DAY_MS)
    common_days = [t0 + i * DAY_MS for i in range(n_days)]
    dates = [f"2024-{i:04d}" for i in range(n_days)]
    swaps = ("BTC-USDT-SWAP", "ETH-USDT-SWAP")
    d_open: dict[str, list[float]] = {}
    d_high: dict[str, list[float]] = {}
    d_low: dict[str, list[float]] = {}
    d_close: dict[str, list[float]] = {}
    d_fund: dict[str, list[float]] = {}
    bar4h: dict[str, dict[int, float]] = {}

    for s_idx, sym in enumerate(swaps):
        px = 100.0 * (s_idx + 1)
        opens, highs, lows, closes, funds = [], [], [], [], []
        m4: dict[int, float] = {}
        for i in range(n_days):
            # Mild persistent drift regimes so breakout channels fire repeatedly
            regime = 0.004 if (i // 45) % 2 == 0 else -0.003
            r = regime + rng.gauss(0.0, 0.015)
            o = px
            c = max(1.0, o * (1.0 + r))
            h = max(o, c) * (1.0 + abs(rng.gauss(0.0, 0.006)))
            lo = min(o, c) * max(0.5, 1.0 - abs(rng.gauss(0.0, 0.006)))
            opens.append(o)
            highs.append(h)
            lows.append(lo)
            closes.append(c)
            funds.append(0.0001)
            day_close_ms = common_days[i] + DAY_MS
            for k in range(1, 6):
                frac = k / 6.0
                m4[day_close_ms + k * audit.FOUR_H_MS] = o * (1.0 - frac) + c * frac
            px = c
        d_open[sym] = opens
        d_high[sym] = highs
        d_low[sym] = lows
        d_close[sym] = closes
        d_fund[sym] = funds
        bar4h[sym] = m4

    return audit.AuditDataset(
        common_days=common_days,
        dates=dates,
        swaps=swaps,
        daily_open=d_open,
        daily_high=d_high,
        daily_low=d_low,
        daily_close=d_close,
        daily_funding=d_fund,
        bar4h_close_by_sym=bar4h,
    )


class RobustnessAuditTests(unittest.TestCase):
    def test_incremental_donchian_matches_catos_lite_stateless_ensemble(self):
        ds = _make_synthetic_dataset(n_days=320, seed=11)
        eval_start = 265
        eval_end = 315
        weights = audit.build_donchian_weights(
            ds,
            coins=ds.swaps,
            start_idx=eval_start,
            end_idx=eval_end,
            stateless_window=260,
        )
        # Compare several days against the exact Decimal stateless implementation in catos_lite.strategies
        for offset in (0, 10, 25, 49):
            idx = eval_start + offset
            coin_bars = {
                sym: [
                    DailyBar(
                        open_time_ms=ds.common_days[j],
                        open=Decimal(str(round(ds.daily_open[sym][j], 6))),
                        high=Decimal(str(round(ds.daily_high[sym][j], 6))),
                        low=Decimal(str(round(ds.daily_low[sym][j], 6))),
                        close=Decimal(str(round(ds.daily_close[sym][j], 6))),
                    )
                    for j in range(idx + 1)
                ]
                for sym in ds.swaps
            }
            allocs = compute_donchian_ensemble_9(coin_bars, equity_usdt=Decimal(10000), coins=ds.swaps)
            for a in allocs:
                expected_w = float(a.target_notional_usdt / Decimal(10000))
                actual_w = weights[offset].get(a.inst_id, 0.0)
                self.assertAlmostEqual(actual_w, expected_w, delta=1e-3, msg=f"mismatch at idx={idx}, sym={a.inst_id}")

    def test_mcpt_reproducible_and_separates_oracle_from_noise(self):
        ds = _make_synthetic_dataset(n_days=300, seed=21)
        start_idx = 50
        end_idx = 295
        n = end_idx - start_idx

        # Oracle weights (intentionally knows sign of next-day return) must yield p < 0.05
        oracle_w = []
        for step in range(n):
            idx = start_idx + step
            p0 = ds.daily_close["BTC-USDT-SWAP"][idx]
            p1 = ds.daily_close["BTC-USDT-SWAP"][idx + 1]
            oracle_w.append({"BTC-USDT-SWAP": 0.5 if p1 > p0 else -0.5})

        r1 = audit.run_mcpt(ds, oracle_w, start_idx=start_idx, fee_bps=5.0, n_perms=100, seed=42)
        r2 = audit.run_mcpt(ds, oracle_w, start_idx=start_idx, fee_bps=5.0, n_perms=100, seed=42)
        self.assertEqual(r1, r2)
        self.assertLess(r1["circular_shift"]["p_value_sharpe"], 0.05)
        self.assertLess(r1["block_permutation"]["p_value_sharpe"], 0.05)

        # Pure random alternating noise should NOT pass 1% significance
        rng = random.Random(99)
        noise_w = [{"BTC-USDT-SWAP": 0.5 if rng.random() > 0.5 else -0.5} for _ in range(n)]
        r_noise = audit.run_mcpt(ds, noise_w, start_idx=start_idx, fee_bps=5.0, n_perms=100, seed=42)
        self.assertGreater(r_noise["circular_shift"]["p_value_sharpe"], 0.05)

    def test_dsr_monotonically_decreases_with_trial_count(self):
        rng = random.Random(3)
        rets = [0.001 + rng.gauss(0.0, 0.01) for _ in range(400)]
        family = [0.02, 0.04, 0.06, 0.08, 0.10]
        rep = audit.compute_dsr_report(rets, empirical_trial_sharpes=family, n_grid=(10, 30, 100))
        d10 = rep["dsr_empirical_variance"]["N=10"]["dsr"]
        d30 = rep["dsr_empirical_variance"]["N=30"]["dsr"]
        d100 = rep["dsr_empirical_variance"]["N=100"]["dsr"]
        self.assertIsNotNone(d10)
        self.assertIsNotNone(d30)
        self.assertIsNotNone(d100)
        self.assertGreaterEqual(d10, d30)
        self.assertGreaterEqual(d30, d100)
        self.assertGreater(
            rep["dsr_empirical_variance"]["N=100"]["expected_max_sharpe_ann"],
            rep["dsr_empirical_variance"]["N=10"]["expected_max_sharpe_ann"],
        )

    def test_lag_stress_and_donchian_2d_plateau_structure(self):
        ds = _make_synthetic_dataset(n_days=480, seed=13)
        start_idx = 60
        end_idx = 475
        w = audit.build_donchian_weights(ds, channels=((20, 10),), coins=ds.swaps, start_idx=start_idx, end_idx=end_idx)
        lag = audit.run_lag_stress_test(ds, w, start_idx=start_idx, fee_bps=7.0)
        self.assertEqual(set(lag["intraday_4h_delay"].keys()), {"0h", "4h", "8h", "12h", "24h"})
        self.assertEqual(set(lag["daily_bar_delay"].keys()), {"0d", "1d", "2d", "3d"})
        self.assertEqual(lag["intraday_4h_delay"]["0h"]["sharpe_retention_pct"], 100.0)
        self.assertTrue(math.isfinite(lag["intraday_4h_delay"]["8h"]["sharpe"]))

        plateau = audit.run_donchian_2d_plateau(
            ds,
            start_idx=start_idx,
            end_idx=end_idx,
            entries=(10, 20, 40),
            exits=(5, 10, 20),
            fee_bps=7.0,
        )
        # Valid (entry, exit) pairs with exit < entry: (10,5), (20,5), (20,10), (40,5), (40,10), (40,20) => 6 cells
        self.assertEqual(plateau["total_valid_cells"], 6)
        self.assertEqual(len(plateau["cells"]), 6)
        for cell in plateau["cells"]:
            self.assertLess(cell["exit"], cell["entry"])
        self.assertIsNotNone(plateau["cscv_pbo"])
        self.assertEqual(plateau["cscv_pbo"]["splits"], 70)


if __name__ == "__main__":
    unittest.main()
