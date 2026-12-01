"""Unit tests for tools/core_engines_eval.py (4 core starter engines offline evaluator).

Pure synthetic Decimal fixtures with zero network calls and zero writes to outputs/.
"""

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from catos import research  # noqa: E402
from tools import btcdom_backtest as bb  # noqa: E402
from tools import core_engines_eval as ce  # noqa: E402

D = Decimal
START_MS = int(datetime(2023, 1, 1, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)


def _bar(ms: int, o: D, h: D, l: D, c: D) -> bb.Bar:
    return bb.Bar(open_time_ms=ms, open=o, high=h, low=l, close=c)


def _const_series(n: int, px: D = D("100")) -> dict[int, bb.Bar]:
    return {START_MS + i * ce.BAR_MS: _bar(START_MS + i * ce.BAR_MS, px, px, px, px) for i in range(n)}


def _make_bundle(
    n: int,
    *,
    spot_bars: dict[int, bb.Bar] | None = None,
    btc_swap_bars: dict[int, bb.Bar] | None = None,
    alt_bars: dict[str, dict[int, bb.Bar]] | None = None,
    funding: dict[str, dict[int, D]] | None = None,
) -> dict:
    timeline = [START_MS + i * ce.BAR_MS for i in range(n)]
    spot = spot_bars if spot_bars is not None else _const_series(n, D("100"))
    btc_s = btc_swap_bars if btc_swap_bars is not None else dict(spot)
    candles: dict[str, dict[int, bb.Bar]] = {"BTC-USDT": spot, "BTC-USDT-SWAP": btc_s}
    for sym in ce.ALL_10_SWAPS:
        if sym not in candles:
            candles[sym] = (alt_bars or {}).get(sym, _const_series(n, D("100")))
    return {"timeline": timeline, "candles": candles, "funding": funding or {}, "manifests": {}}


class CoreEnginesEvalTests(unittest.TestCase):
    def test_01_carry_always_on_earns_funding_and_is_delta_neutral(self) -> None:
        n = 60
        # BTC rallies +50% on both spot and swap while swap pays +0.01% every 2 bars (8h)
        spot = {}
        swap = {}
        fund = {}
        px = D("100")
        for i in range(n):
            ms = START_MS + i * ce.BAR_MS
            px = D("100") + D(i)
            spot[ms] = _bar(ms, px, px, px, px)
            swap[ms] = _bar(ms, px, px, px, px)
            if i >= 12 and i % 2 == 0:
                fund[ms] = D("0.001")  # 0.1% per 8h for clear signal
        bundle = _make_bundle(n, spot_bars=spot, btc_swap_bars=swap, funding={"BTC-USDT-SWAP": fund})
        _, summary = ce.run_engine2_btc_carry(
            bundle,
            gated=False,
            eval_start_ms=START_MS + 10 * ce.BAR_MS,
            fee_rate=D("0"),
            slippage_bps=D("0"),
        )
        # Delta neutral: spot gain cancels swap loss; equity rises purely from funding
        self.assertGreater(D(summary["funding_net_pnl"]), D("200"))
        self.assertGreater(D(summary["total_return_pct"]), D("2.0"))
        self.assertLess(D(summary["max_drawdown_pct"]), D("0.5"))
        self.assertFalse(summary["liquidated"])

    def test_02_carry_gated_exits_on_negative_funding_and_reenters(self) -> None:
        n = 110
        fund = {}
        for i in range(n):
            ms = START_MS + i * ce.BAR_MS
            if i % 2 == 0:
                if i < 24:
                    fund[ms] = D("0.0005")  # positive -> enters active at eval start (i=14)
                elif i < 70:
                    fund[ms] = D("-0.0010")  # negative -> flattens to cash
                else:
                    fund[ms] = D("0.0005")  # positive again -> re-enters
        bundle = _make_bundle(n, funding={"BTC-USDT-SWAP": fund})
        _, gated = ce.run_engine2_btc_carry(
            bundle,
            gated=True,
            eval_start_ms=START_MS + 14 * ce.BAR_MS,
            fee_rate=D("0"),
            slippage_bps=D("0"),
            lookback_events=6,
        )
        _, always_on = ce.run_engine2_btc_carry(
            bundle,
            gated=False,
            eval_start_ms=START_MS + 14 * ce.BAR_MS,
            fee_rate=D("0"),
            slippage_bps=D("0"),
        )
        # Gated enters (+2), exits on negative funding (+2), and re-enters (+2) = 6 trades
        self.assertGreater(D(gated["end_equity"]), D(always_on["end_equity"]))
        self.assertEqual(always_on["trades"], 2)
        self.assertEqual(gated["trades"], 6)

    def test_03_delay_1bar_shifts_fill_to_t_plus_2_open(self) -> None:
        n = 40
        spot = _const_series(n, D("100"))
        # Price jumps to 200 at idx=12 open (t+2), while idx=11 open (t+1) is still 100
        for i in range(12, n):
            ms = START_MS + i * ce.BAR_MS
            spot[ms] = _bar(ms, D("200"), D("200"), D("200"), D("200"))
        bundle = _make_bundle(n, spot_bars=spot, btc_swap_bars=_const_series(n, D("100")))

        def buy_once(idx, ms, close_eq, positions, state):
            if idx == state["eval_start_idx"]:
                return {"BTC-USDT": close_eq}
            return None

        _, s0 = ce._run_multi_asset_engine(
            bundle, eval_start_ms=START_MS + 10 * ce.BAR_MS, initial_balance=D("10000"),
            fee_rate=D("0"), slippage_bps=D("0"), delay_bars=0, apply_spot_margin_costs=False, decide_fn=buy_once,
        )
        _, s1 = ce._run_multi_asset_engine(
            bundle, eval_start_ms=START_MS + 10 * ce.BAR_MS, initial_balance=D("10000"),
            fee_rate=D("0"), slippage_bps=D("0"), delay_bars=1, apply_spot_margin_costs=False, decide_fn=buy_once,
        )
        # delay=0 buys at idx=11 open (100) and doubles to 20000; delay=1 buys at idx=12 open (200) -> stays 10000
        self.assertEqual(s0["end_equity"], "20000.00")
        self.assertEqual(s1["end_equity"], "10000.00")

    def test_04_xsmom_longs_winners_and_shorts_losers_with_1x_gross(self) -> None:
        n = 140
        alt_bars: dict[str, dict[int, bb.Bar]] = {}
        # ETH & SOL trend steadily up (+1%/bar); ADA & AVAX trend down (-0.5%/bar); others flat
        for sym in ce.ALL_10_SWAPS:
            if sym in ("BTC-USDT-SWAP",):
                continue
            series = {}
            px = D("100")
            for i in range(n):
                ms = START_MS + i * ce.BAR_MS
                if sym in ("ETH-USDT-SWAP", "SOL-USDT-SWAP"):
                    px = px * (D("1.006") if i % 2 == 0 else D("1.002"))
                elif sym in ("ADA-USDT-SWAP", "AVAX-USDT-SWAP"):
                    px = px * (D("0.995") if i % 2 == 0 else D("0.998"))
                else:
                    px = px * (D("1.001") if i % 2 == 0 else D("0.999"))
                series[ms] = _bar(ms, px, px, px, px)
            alt_bars[sym] = series
        bundle = _make_bundle(n, alt_bars=alt_bars)
        _, summary = ce.run_engine3_xsmom(
            bundle,
            mom_bars=24,
            vol_bars=36,
            eval_start_ms=START_MS + 40 * ce.BAR_MS,
            fee_rate=D("0"),
            slippage_bps=D("0"),
        )
        # Strong persistent winners/losers -> clean positive return
        self.assertGreater(D(summary["total_return_pct"]), D("10.0"))
        self.assertFalse(summary["liquidated"])

    def test_05_btcdom_o4_refined_flattens_both_legs_on_altseason_and_survives_btc_crash(self) -> None:
        n = 120
        spot = {}
        alt_bars: dict[str, dict[int, bb.Bar]] = {}
        # Bars 0..54: BTC=100, Alts=100
        # Bars 55..69: Alts spike to 130 (alt/btc ratio 1.30 > MA*1.03 -> regime OFF -> flatten BOTH legs to cash)
        # Bars 70..119: BTC crashes 50% to 50 and Alts also drop to 65 (ratio still 1.30 -> stays in cash!)
        for i in range(n):
            ms = START_MS + i * ce.BAR_MS
            bpx = D("100") if i < 70 else D("50")
            spot[ms] = _bar(ms, bpx, bpx, bpx, bpx)
        for sym in ce.ALL_10_SWAPS:
            if sym == "BTC-USDT-SWAP":
                continue
            series = {}
            for i in range(n):
                ms = START_MS + i * ce.BAR_MS
                if i < 55:
                    apx = D("100") + (D("1") if i % 2 else D("0"))
                elif i < 70:
                    apx = D("130")
                else:
                    apx = D("65")
                series[ms] = _bar(ms, apx, apx, apx, apx)
            alt_bars[sym] = series

        bundle = _make_bundle(n, spot_bars=spot, btc_swap_bars=dict(spot), alt_bars=alt_bars)
        _, summary = ce.run_engine4_btcdom_cash_weekly(
            bundle,
            weight_mode="inv_vol",
            eval_start_ms=START_MS + 45 * ce.BAR_MS,
            fee_rate=D("0"),
            slippage_bps=D("0"),
            regime_ma_bars=15,
            vol_lookback_bars=35,
        )
        # During bar 55 spike, engine takes the initial alt spike hit, then flattens BOTH legs at bar 56 open.
        # When BTC crashes -50% at bar 70, equity is 100% USDT cash so it suffers ZERO extra loss from bar 70 crash!
        # Without flattening BTC spot, equity would crash another -50% (down below 3500).
        self.assertGreater(D(summary["end_equity"]), D("6500"))
        self.assertFalse(summary["liquidated"])

    def test_06_independent_bucket_combination_and_correlation_matrix(self) -> None:
        # Two perfectly anti-correlated daily curves -> combined curve has ~0 volatility!
        c1 = {}
        c2 = {}
        e1 = D("10000")
        e2 = D("10000")
        for d in range(30):
            day = 19358 + d
            c1[day] = e1
            c2[day] = e2
            if d % 2 == 0:
                e1 = e1 * D("1.02")
                e2 = e2 * D("0.98")
            else:
                e1 = e1 * D("0.98")
                e2 = e2 * D("1.02")
        comb, summary = ce.combine_independent_buckets(
            {"A": c1, "B": c2},
            {"A": D("0.5"), "B": D("0.5")},
        )
        self.assertEqual(len(comb), 30)
        # Anti-correlated 50/50 bucket cuts single-asset 2% oscillation down to pure ~0.56% variance drag
        self.assertLess(D(summary["max_drawdown_pct"]), D("0.8"))
        corr = ce.compute_correlation_matrix({"A": c1, "B": c2})
        self.assertEqual(corr["A"]["A"], "1.000")
        self.assertEqual(corr["A"]["B"], "-1.000")

    def test_07_engine1_single_coin_tsmom_with_funding_and_delay(self) -> None:
        # 400 complete UTC days on 4H = 2400 bars; evaluate last 25 days with funding + delay
        n_days = 400
        bars = []
        funding = []
        px = D("10000")
        for i in range(n_days * 6):
            ms = START_MS + i * ce.BAR_MS
            # Steady bull trend so TSMOM goes long
            px = px * (D("1.0008") if i % 2 == 0 else D("1.0002"))
            px = px.quantize(D("0.1"))
            bars.append(research.Candle(ms, px, px, px, px, True))
            if i % 2 == 0:
                funding.append(research.FundingEvent(ms, D("0.0001"), px))
        spec = research.ContractSpec("BTC-USDT-SWAP", D("0.01"), D("0.1"), D("0.01"), D("0.01"))
        eval_ms = START_MS + 375 * ce.DAY_MS
        _, s_base = ce.run_engine1_single_coin(
            bars, tuple(funding), spec, "tsmom", eval_start_ms=eval_ms, delay_1bar=False,
        )
        _, s_delay = ce.run_engine1_single_coin(
            bars, tuple(funding), spec, "tsmom", eval_start_ms=eval_ms, delay_1bar=True,
        )
        self.assertFalse(s_base["liquidated"])
        self.assertGreater(s_base["trades"], 0)
        # Long position pays positive funding -> funding_net_pnl is negative
        self.assertLess(D(s_base["funding_net_pnl"]), D("0"))
        self.assertGreater(D(s_base["total_return_pct"]), D("0"))
        self.assertGreater(D(s_delay["total_return_pct"]), D("0"))

    def test_08_load_contract_spec_preserves_finer_historical_tick(self) -> None:
        import json
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            idir = root / "SOL-USDT-SWAP"
            idir.mkdir(parents=True)
            (idir / "instrument.json").write_text(
                json.dumps({"ctVal": "1", "ctMult": "1", "tickSz": "0.01", "lotSz": "0.01", "minSz": "0.01"}),
                encoding="utf-8",
            )
            bars = [
                research.Candle(START_MS, D("12.345"), D("12.400"), D("12.300"), D("12.350"), True),
            ]
            spec = ce.load_contract_spec(root, "SOL-USDT-SWAP", bars)
            self.assertEqual(spec.tick_size, D("0.001"))


if __name__ == "__main__":
    unittest.main()
