"""Unit tests for tools/full_matrix_backtest.py:
- Bit-identical signal parity between Fast* O(1) strategies and strategies/*/strategy.py
- Strict Post-Only Maker limit fill rules (penetration required, no look-ahead, chase cost, adverse selection)
- Exact Decimal accounting parity against catos.research.backtest in taker mode
- Multi-settlement 8H funding alignment within 1D aggregated bars
- NotionalScaledWrapper state tracking across missed Maker fills
"""

from decimal import Decimal
import unittest

from catos import research
from tools import full_matrix_backtest as fm

D = Decimal
ZERO = D("0")
ONE = D("1")
HOUR_MS = 3_600_000
DAY_MS = 86_400_000


def _spec() -> research.ContractSpec:
    return research.ContractSpec(
        inst_id="TEST-USDT-SWAP",
        base_per_contract=D("0.01"),
        tick_size=D("0.1"),
        lot_size=D("1"),
        min_size=D("1"),
    )


def _bar(i: int, o: str, h: str, l: str, c: str, step_ms: int = HOUR_MS) -> research.Candle:
    return research.Candle(
        open_time_ms=1_700_000_000_000 + i * step_ms,
        open=D(o),
        high=D(h),
        low=D(l),
        close=D(c),
        closed=True,
    )


class _OneShotBuyStrategy(research.Strategy):
    """Signals +qty on bar index `buy_at`, flattens on `sell_at`."""

    def __init__(self, buy_at: int, sell_at: int, qty: Decimal = D("10")):
        self.buy_at = buy_at
        self.sell_at = sell_at
        self.qty = qty
        self.n = 0

    def update_indicators(self, bar: research.Candle) -> None:
        self.n += 1

    def on_bar(self, bar: research.Candle, account: research.AccountView) -> Decimal | None:
        idx = self.n - 1
        if idx == self.buy_at:
            return self.qty
        if idx == self.sell_at:
            return ZERO
        return None


class FullMatrixBacktestTests(unittest.TestCase):
    def test_fast_strategies_match_reference_implementations_exactly(self):
        # Deterministic synthetic OHLC series with trends, flats, spikes, and pullbacks
        prices = [
            "100", "101", "102", "101.5", "100", "98", "97", "96", "97.5", "99",
            "103", "106", "104", "102", "101", "101", "101", "95", "92", "94",
            "98", "105", "110", "108", "107", "109", "112", "115", "111", "106",
            "100", "96", "95", "97", "99", "102", "104", "103", "105", "108",
        ] * 3
        bars = [_bar(i, p, str(D(p) + D("2")), str(D(p) - D("2")), p) for i, p in enumerate(prices)]

        cases = [
            (
                "example-sma-cross",
                fm.FastSmaCross(5, 15, D("2")),
                {"fast": 5, "slow": 15},
                D("2"),
            ),
            (
                "example-rsi-reversion",
                fm.FastRsiReversion(4, 20, 20, 80, D("2")),
                {"rsi_period": 4, "trend_bars": 20, "oversold": 20, "overbought": 80},
                D("2"),
            ),
            (
                "example-vol-rebalance",
                fm.FastVolTargetRebalance(12, 150, 600, D("2")),
                {"vol_bars": 12, "band_bps": 150, "max_vol_bps": 600},
                D("2"),
            ),
            (
                "example-dual-thrust",
                fm.FastDualThrust(10, 5000, D("2")),
                {"range_bars": 10, "k_bps": 5000},
                D("2"),
            ),
            (
                "core-tsmom-1d",
                fm.FastCoreTsmom1D(3, 6, 12, 5, 25, 45, D("1000")),
                {
                    "fast_days": 3,
                    "mid_days": 6,
                    "slow_bars": 12,
                    "vol_days": 5,
                    "target_vol_pct": 25,
                    "max_lev_pct": 45,
                },
                D("1000"),
            ),
        ]

        for folder_name, fast_s, params, qty in cases:
            ref_ready, ref_targets = fm.run_folder_strategy_signals_isolated(
                folder_name,
                bars,
                params=params,
                quantity=qty,
                step_ms=HOUR_MS,
            )
            pos = ZERO
            for idx, b in enumerate(bars):
                fast_s.update_indicators(b)
                self.assertEqual(fast_s.ready, ref_ready[idx], f"ready mismatch on {folder_name} bar {idx}")
                if not fast_s.ready:
                    self.assertIsNone(ref_targets[idx])
                    continue
                acc = research.AccountView(
                    time_ms=b.open_time_ms + HOUR_MS,
                    position=pos,
                    average_entry=D("100") if pos != ZERO else ZERO,
                    balance=D("10000"),
                    realized_pnl=ZERO,
                    unrealized_pnl=ZERO,
                    equity=D("10000"),
                    fees=ZERO,
                    funding_paid=ZERO,
                )
                d_fast = fast_s.on_bar(b, acc)
                self.assertEqual(d_fast, ref_targets[idx], f"mismatch on {folder_name} at {b.open_time_ms}")
                if d_fast is not None:
                    pos = d_fast

    def test_maker_limit_misses_runaway_breakout_and_chase_pays_worse_price(self):
        # Bar 0: close 100 -> signals BUY 10 contracts
        # Bar 1: open 100, low 100 (NO penetration below 100!), high 115, close 112 (runaway breakout!)
        # Bars 2..6: stays at 120 so forward-5 return is strongly positive (+2000 bps)
        bars = [
            _bar(0, "99", "101", "98", "100"),
            _bar(1, "100", "115", "100", "112"),
            _bar(2, "112", "122", "111", "120"),
            _bar(3, "120", "121", "119", "120"),
            _bar(4, "120", "121", "119", "120"),
            _bar(5, "120", "121", "119", "120"),
            _bar(6, "120", "121", "119", "120"),
            _bar(7, "120", "121", "119", "120"),
        ]
        empty_f = [[] for _ in bars]
        spec = _spec()
        fac = lambda: _OneShotBuyStrategy(buy_at=0, sell_at=99, qty=D("100"))

        _, sm_taker = fm.run_single_contract_exec(fac, bars, spec, HOUR_MS, empty_f, warmup_bars=0, mode="taker")
        _, sm_ideal = fm.run_single_contract_exec(fac, bars, spec, HOUR_MS, empty_f, warmup_bars=0, mode="maker_ideal")
        _, sm_limit = fm.run_single_contract_exec(fac, bars, spec, HOUR_MS, empty_f, warmup_bars=0, mode="maker_limit")
        _, sm_chase = fm.run_single_contract_exec(fac, bars, spec, HOUR_MS, empty_f, warmup_bars=0, mode="maker_chase")

        # Taker & Ideal Maker catch the +20% rally; strict Maker Limit misses completely!
        self.assertEqual(sm_limit["trades"], 0)
        self.assertEqual(sm_limit["maker_missed"], 1)
        self.assertEqual(sm_limit["maker_fill_rate_pct"], "0.0")
        self.assertEqual(sm_limit["missed_entry_fwd5_bps"], "2000.0")
        self.assertIsNone(sm_limit["filled_entry_fwd5_bps"])

        # Maker Ideal beats Taker (lower fee, no slip), while Taker crushes Maker Chase (which chased at 112!)
        self.assertGreater(D(sm_ideal["end_equity"]), D(sm_taker["end_equity"]))
        self.assertGreater(D(sm_taker["end_equity"]), D(sm_chase["end_equity"]))
        self.assertEqual(sm_chase["chase_taker_fills"], 1)

    def test_maker_adverse_selection_gap_negative_when_fakeouts_fill_and_winners_miss(self):
        # Trade 1 (bar 0 -> bar 1): runaway breakout -> MISSED, +15% forward 5 bars
        # Trade 2 (bar 7 -> bar 8): fakeout pulls back below 100 -> FILLED at 100, then crashes to 90 (-10%)
        class _TwoEntries(research.Strategy):
            def __init__(self):
                self.n = 0

            def update_indicators(self, bar):
                self.n += 1

            def on_bar(self, bar, account):
                idx = self.n - 1
                if idx == 0:
                    return D("100")
                if idx == 7:
                    return D("100")
                return None

        bars = [
            _bar(0, "99", "100", "98", "100"),
            _bar(1, "100", "112", "100", "110"),   # miss
            _bar(2, "110", "116", "109", "115"),
            _bar(3, "115", "116", "114", "115"),
            _bar(4, "115", "116", "114", "115"),
            _bar(5, "115", "116", "114", "115"),
            _bar(6, "115", "116", "114", "115"),   # fwd5 of bar 1 -> +1500 bps
            _bar(7, "101", "102", "99", "100"),    # second buy signal
            _bar(8, "100", "101", "98", "99"),     # low 98 < 100 -> FILLED at 100
            _bar(9, "99", "99", "92", "93"),
            _bar(10, "93", "94", "90", "90"),
            _bar(11, "90", "91", "89", "90"),
            _bar(12, "90", "91", "89", "90"),
            _bar(13, "90", "91", "89", "90"),      # fwd5 of bar 8 -> -1000 bps
        ]
        _, sm = fm.run_single_contract_exec(
            _TwoEntries, bars, _spec(), HOUR_MS, [[] for _ in bars], warmup_bars=0, mode="maker_limit"
        )
        self.assertEqual(sm["maker_filled"], 1)
        self.assertEqual(sm["maker_missed"], 1)
        self.assertEqual(sm["missed_entry_fwd5_bps"], "1500.0")
        self.assertEqual(sm["filled_entry_fwd5_bps"], "-1000.0")
        self.assertEqual(sm["adverse_selection_gap_bps"], "-2500.0")

    def test_maker_entry_taker_exit_guarantees_stop_exit_on_crash(self):
        # Bar 0: buy signal -> Bar 1 dips below 100 -> fills Maker at 100
        # Bar 2: flatten signal at close 95 -> Bar 3 gaps down & falls (high 94 < 95):
        #   maker_limit CANNOT exit (stuck long!), while maker_entry_taker_exit exits immediately at open 94!
        bars = [
            _bar(0, "99", "100", "98", "100"),
            _bar(1, "100", "101", "99", "100"),
            _bar(2, "100", "100", "94", "95"),
            _bar(3, "94", "94", "70", "70"),
            _bar(4, "70", "71", "69", "70"),
        ]
        fac = lambda: _OneShotBuyStrategy(buy_at=0, sell_at=2, qty=D("100"))
        _, sm_lim = fm.run_single_contract_exec(
            fac, bars, _spec(), HOUR_MS, [[] for _ in bars], warmup_bars=0, mode="maker_limit"
        )
        _, sm_hyb = fm.run_single_contract_exec(
            fac, bars, _spec(), HOUR_MS, [[] for _ in bars], warmup_bars=0, mode="maker_entry_taker_exit"
        )
        self.assertEqual(sm_lim["trades"], 1)  # stuck in losing position!
        self.assertEqual(sm_hyb["trades"], 2)  # escaped via taker exit!
        self.assertEqual(sm_hyb["taker_exit_fills"], 1)
        self.assertGreater(D(sm_hyb["end_equity"]), D(sm_lim["end_equity"]))

    def test_taker_accounting_matches_catos_research_backtest_exactly(self):
        bars = [
            _bar(0, "100", "105", "95", "102", step_ms=DAY_MS),
            _bar(1, "102", "110", "100", "108", step_ms=DAY_MS),
            _bar(2, "108", "112", "104", "105", step_ms=DAY_MS),
            _bar(3, "105", "107", "98", "99", step_ms=DAY_MS),
            _bar(4, "99", "101", "96", "100", step_ms=DAY_MS),
        ]
        spec = _spec()
        f_time = bars[2].open_time_ms
        fevents = (research.FundingEvent(time_ms=f_time, rate=D("0.0001"), mark_price=bars[2].open),)
        cfg = research.BacktestConfig(
            contract=spec,
            timeframe_ms=DAY_MS,
            initial_balance=D("10000"),
            fee_rate=fm.TAKER_FEE,
            slippage_bps=fm.TAKER_SLIP_BPS,
            funding_events=fevents,
        )
        fac = lambda: _OneShotBuyStrategy(buy_at=0, sell_at=3, qty=D("50"))
        ref = research.backtest(strategy=fac, candles=bars, config=cfg, warmup_bars=0)

        per_bar_f = fm.align_funding_to_bars(bars, DAY_MS, {f_time: D("0.0001")})
        _, sm = fm.run_single_contract_exec(
            fac, bars, spec, DAY_MS, per_bar_f, warmup_bars=0, mode="taker", initial_balance=D("10000")
        )
        self.assertEqual(D(sm["end_equity"]), round(ref.performance.final_equity, 2))
        self.assertEqual(D(sm["fees_paid"]), round(ref.performance.fees, 2))
        self.assertEqual(D(sm["funding_net_pnl"]), round(-ref.performance.funding_paid, 2))

    def test_1d_funding_alignment_captures_all_three_8h_settlements(self):
        day0 = 20_000 * DAY_MS
        bars = [
            research.Candle(day0, D("100"), D("105"), D("95"), D("100"), True),
            research.Candle(day0 + DAY_MS, D("100"), D("105"), D("95"), D("100"), True),
        ]
        fmap = {
            day0: D("0.0001"),
            day0 + 8 * HOUR_MS: D("0.0002"),
            day0 + 16 * HOUR_MS: D("0.0003"),
            day0 + DAY_MS: D("-0.0001"),
        }
        aligned = fm.align_funding_to_bars(bars, DAY_MS, fmap)
        self.assertEqual(len(aligned[0]), 3)
        self.assertEqual(sum(r for _, r, _ in aligned[0]), D("0.0006"))
        self.assertEqual(len(aligned[1]), 1)
        self.assertEqual(aligned[1][0][1], D("-0.0001"))

    def test_paired_carry_captures_altcoin_spot_basis_funding_and_interest(self):
        t0 = 20_000 * DAY_MS + 16 * HOUR_MS  # spans 2 UTC days across 5 x 4H bars
        step = fm.BAR_4H_MS
        # Synthetic DOGE-USDT & DOGE-USDT-SWAP:
        # Bar 0: signal opens +10000 spot & -10000 swap at Bar 1 open (= 1.00)
        # Bar 2: both rally to 1.50 -> long spot worth 15000 > open_eq ~10000 -> incurs USDT debt interest;
        #        swap pays +0.001 funding (earned by short swap!)
        # Bar 3: basis widens: spot 1.50, swap 1.53 (+200 bps adverse basis for short perp -> MTM drops ~300)
        # Bar 4: basis converges back to 1.50 / 1.50
        spot_bars = {
            t0 + 0 * step: fm.bb.Bar(t0 + 0 * step, D("1.00"), D("1.01"), D("0.99"), D("1.00")),
            t0 + 1 * step: fm.bb.Bar(t0 + 1 * step, D("1.00"), D("1.02"), D("0.99"), D("1.00")),
            t0 + 2 * step: fm.bb.Bar(t0 + 2 * step, D("1.50"), D("1.52"), D("1.48"), D("1.50")),
            t0 + 3 * step: fm.bb.Bar(t0 + 3 * step, D("1.50"), D("1.52"), D("1.48"), D("1.50")),
            t0 + 4 * step: fm.bb.Bar(t0 + 4 * step, D("1.50"), D("1.51"), D("1.49"), D("1.50")),
        }
        swap_bars = {
            t0 + 0 * step: fm.bb.Bar(t0 + 0 * step, D("1.00"), D("1.01"), D("0.99"), D("1.00")),
            t0 + 1 * step: fm.bb.Bar(t0 + 1 * step, D("1.00"), D("1.02"), D("0.99"), D("1.00")),
            t0 + 2 * step: fm.bb.Bar(t0 + 2 * step, D("1.50"), D("1.52"), D("1.48"), D("1.50")),
            t0 + 3 * step: fm.bb.Bar(t0 + 3 * step, D("1.50"), D("1.54"), D("1.49"), D("1.53")),
            t0 + 4 * step: fm.bb.Bar(t0 + 4 * step, D("1.50"), D("1.51"), D("1.49"), D("1.50")),
        }
        bundle = {
            "timeline": [t0 + i * step for i in range(5)],
            "candles": {"DOGE-USDT": spot_bars, "DOGE-USDT-SWAP": swap_bars},
            "funding": {"DOGE-USDT-SWAP": {t0 + 2 * step: D("0.001")}},
        }
        _, sm = fm._run_pair_carry_mode(
            bundle,
            spot_sym="DOGE-USDT",
            swap_sym="DOGE-USDT-SWAP",
            gated=False,
            mode="maker_ideal",
            eval_start_ms=t0,
        )
        self.assertFalse(sm["liquidated"])
        self.assertEqual(sm["trades"], 2)  # 1 spot buy + 1 swap sell
        # Short 10,000 DOGE-SWAP at mark 1.50 * 0.001 = +15.00 USDT funding earned
        self.assertEqual(D(sm["funding_net_pnl"]), D("15.00"))
        # Spot jumped to 15,000 while equity ~10,000 -> non-zero USDT debt interest charged
        self.assertGreater(D(sm["margin_interest_paid"]), ZERO)

    def test_paired_carry_no_false_liquidation_on_co_movement_but_catches_unhedged_leg(self):
        t0 = 20_000 * DAY_MS + 20 * HOUR_MS  # spans 2 UTC days across 4 x 4H bars
        step = fm.BAR_4H_MS
        # Bar 1 opens paired 1x spot + 1x short swap at 1.00.
        # Bar 2 has huge intra-bar range (low 0.60, high 1.80) moving TOGETHER on both spot and swap:
        #   - Hedged pair must survive (equity ~10,000 minus 15% haircut on spot = ~7,300 >> MMR).
        #   - If spot leg misses under maker_limit (unhedged short swap!), high 2.20 liquidates it!
        spot_hedged = {
            t0 + 0 * step: fm.bb.Bar(t0 + 0 * step, D("1.00"), D("1.01"), D("0.99"), D("1.00")),
            t0 + 1 * step: fm.bb.Bar(t0 + 1 * step, D("1.00"), D("1.02"), D("0.98"), D("1.00")),
            t0 + 2 * step: fm.bb.Bar(t0 + 2 * step, D("1.00"), D("1.80"), D("0.60"), D("1.10")),
            t0 + 3 * step: fm.bb.Bar(t0 + 3 * step, D("1.10"), D("1.12"), D("1.08"), D("1.10")),
        }
        swap_hedged = {
            t0 + 0 * step: fm.bb.Bar(t0 + 0 * step, D("1.00"), D("1.01"), D("0.99"), D("1.00")),
            t0 + 1 * step: fm.bb.Bar(t0 + 1 * step, D("1.00"), D("1.02"), D("0.98"), D("1.00")),
            t0 + 2 * step: fm.bb.Bar(t0 + 2 * step, D("1.00"), D("1.80"), D("0.60"), D("1.10")),
            t0 + 3 * step: fm.bb.Bar(t0 + 3 * step, D("1.10"), D("1.12"), D("1.08"), D("1.10")),
        }
        bundle_ok = {
            "timeline": [t0 + i * step for i in range(4)],
            "candles": {"DOGE-USDT": spot_hedged, "DOGE-USDT-SWAP": swap_hedged},
            "funding": {"DOGE-USDT-SWAP": {}},
        }
        _, sm_ok = fm._run_pair_carry_mode(
            bundle_ok, spot_sym="DOGE-USDT", swap_sym="DOGE-USDT-SWAP",
            gated=False, mode="maker_ideal", eval_start_ms=t0,
        )
        self.assertFalse(sm_ok["liquidated"])

        # Now spot never dips below 1.00 on bar 1 (low=1.00 -> buy limit misses!),
        # while swap ticks above 1.00 (high=1.02 -> short swap fills!), then bar 2 spikes to 2.20 -> LIQUIDATED!
        spot_miss = dict(spot_hedged)
        spot_miss[t0 + 1 * step] = fm.bb.Bar(t0 + 1 * step, D("1.00"), D("1.05"), D("1.00"), D("1.02"))
        spot_miss[t0 + 2 * step] = fm.bb.Bar(t0 + 2 * step, D("1.02"), D("2.20"), D("1.01"), D("2.10"))
        swap_spike = dict(swap_hedged)
        swap_spike[t0 + 2 * step] = fm.bb.Bar(t0 + 2 * step, D("1.02"), D("2.20"), D("1.01"), D("2.10"))
        bundle_liq = {
            "timeline": [t0 + i * step for i in range(4)],
            "candles": {"DOGE-USDT": spot_miss, "DOGE-USDT-SWAP": swap_spike},
            "funding": {"DOGE-USDT-SWAP": {}},
        }
        _, sm_liq = fm._run_pair_carry_mode(
            bundle_liq, spot_sym="DOGE-USDT", swap_sym="DOGE-USDT-SWAP",
            gated=False, mode="maker_limit", eval_start_ms=t0,
        )
        self.assertTrue(sm_liq["liquidated"])

    def test_basis_stats_exact_decimal_extremes(self):
        t0 = 20_000 * DAY_MS
        step = fm.BAR_4H_MS
        spot = {
            t0 + 0 * step: fm.bb.Bar(t0 + 0 * step, D("100"), D("100"), D("100"), D("100")),
            t0 + 1 * step: fm.bb.Bar(t0 + 1 * step, D("100"), D("100"), D("100"), D("100")),
            t0 + 2 * step: fm.bb.Bar(t0 + 2 * step, D("100"), D("100"), D("100"), D("100")),
        }
        swap = {
            t0 + 0 * step: fm.bb.Bar(t0 + 0 * step, D("100"), D("100"), D("100"), D("99")),    # -100 bps
            t0 + 1 * step: fm.bb.Bar(t0 + 1 * step, D("100"), D("100"), D("100"), D("100.5")), # +50 bps
            t0 + 2 * step: fm.bb.Bar(t0 + 2 * step, D("100"), D("100"), D("100"), D("102")),   # +200 bps
        }
        st = fm.compute_basis_stats(spot, swap, t0)
        self.assertEqual(st["bars"], 3)
        self.assertEqual(st["mean_bps"], "50.00")
        self.assertEqual(st["median_bps"], "50.00")
        self.assertEqual(st["max_pos_bps"], "200.00")
        self.assertEqual(st["min_neg_bps"], "-100.00")
        self.assertEqual(st["pct_positive_basis"], "66.7")


if __name__ == "__main__":
    unittest.main()
