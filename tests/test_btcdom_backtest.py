"""Unit tests for tools/btcdom_backtest.py (offline multi-asset Decimal backtest engine).

All tests use synthetic Decimal fixtures and temporary directories without network access
or touching outputs/ / data/okx/.
"""

import csv
from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import btcdom_backtest as bb  # noqa: E402

D = Decimal
START_MS = 1_700_000_000_000 // bb.BAR_MS * bb.BAR_MS


def _make_bar(ms: int, o: D, h: D, l: D, c: D) -> bb.Bar:
    return bb.Bar(open_time_ms=ms, open=o, high=h, low=l, close=c)


def _const_bars(n: int, price: D = D("100")) -> dict[int, bb.Bar]:
    return {START_MS + i * bb.BAR_MS: _make_bar(START_MS + i * bb.BAR_MS, price, price, price, price) for i in range(n)}


def _build_bundle(
    n: int,
    *,
    btc_bars: dict[int, bb.Bar] | None = None,
    alt_bars_map: dict[str, dict[int, bb.Bar]] | None = None,
    funding_map: dict[str, dict[int, D]] | None = None,
) -> dict:
    timeline = [START_MS + i * bb.BAR_MS for i in range(n)]
    base_btc = btc_bars if btc_bars is not None else _const_bars(n, D("100"))
    candles: dict[str, dict[int, bb.Bar]] = {
        "BTC-USDT": dict(base_btc),
        "BTC-USDT-SWAP": dict(base_btc),
    }
    if alt_bars_map:
        for sym, series in alt_bars_map.items():
            candles[sym] = dict(series)
    return {
        "timeline": timeline,
        "candles": candles,
        "funding": funding_map or {},
        "manifests": {},
    }


class BtcdomBacktestTests(unittest.TestCase):
    def test_01_decimal_only_no_float_traps(self) -> None:
        n = 55
        bundle = _build_bundle(
            n,
            alt_bars_map={"ETH-USDT-SWAP": _const_bars(n), "SOL-USDT-SWAP": _const_bars(n)},
        )
        cfg = bb.StrategyConfig(
            name="t_decimal",
            description="decimal check",
            alt_pool=("ETH-USDT-SWAP", "SOL-USDT-SWAP"),
            weight_mode="beta_neutral",
            single_cap=D("0.50"),
            leverage=D("1"),
            rebalance_mode="weekly",
            rebalance_band=D("0.20"),
            vol_lookback_bars=30,
        )
        res = bb.run_backtest(bundle, cfg, initial_balance=D("10000"), eval_start_idx=35)
        self.assertEqual(res["name"], "t_decimal")
        self.assertFalse(res["overall"]["liquidated"])
        self.assertGreater(res["overall"]["trades"], 0)

    def test_02_non_lookahead_next_bar_open_fill_and_slippage(self) -> None:
        n = 48
        btc = _const_bars(n, D("100"))
        # Jump BTC from 100 to 200 right at idx=36 open; decision only runs at idx=35 close!
        for i in range(36, n):
            ms = START_MS + i * bb.BAR_MS
            btc[ms] = _make_bar(ms, D("200"), D("200"), D("200"), D("200"))
        eth = _const_bars(n, D("100"))
        bundle = _build_bundle(n, btc_bars=btc, alt_bars_map={"ETH-USDT-SWAP": eth})
        cfg = bb.StrategyConfig(
            name="t_non_lookahead",
            description="strict t->t+1 open fill",
            alt_pool=("ETH-USDT-SWAP",),
            weight_mode="equal",
            single_cap=None,
            leverage=D("1"),
            rebalance_mode="band",
            rebalance_band=D("5.0"),  # prevent further rebalances after entry
            fee_rate=D("0.001"),
            slippage_bps=D("100"),  # 1% slippage
        )
        res = bb.run_backtest(bundle, cfg, initial_balance=D("10000"), eval_start_idx=35)
        overall = res["overall"]
        # Entry fills at idx=36 open (BTC@202, ETH@99), NOT idx=35 close (100):
        # BTC long cost: 10000/200 * 202 = 10100 (+100 slip) + fee 10.10
        # ETH short credit: 10000/100 * 99 = 9900 (-100 slip) - fee 9.90
        # Net equity at constant post-36 prices (BTC=200, ETH=100): 10000 - 200 - 20 = 9780.00
        self.assertEqual(overall["trades"], 2)
        self.assertEqual(overall["fees_paid"], "20.00")
        self.assertEqual(overall["end_equity"], "9780.00")

    def test_03_funding_sign_and_bucket_alignment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fpath = Path(tmp) / "funding_full.csv"
            base = START_MS + 10 * bb.BAR_MS
            with fpath.open("w", encoding="utf-8", newline="") as f:
                w = csv.writer(f)
                w.writerow(["funding_time_ms", "funding_rate", "source"])
                w.writerow([str(base), "0.0001", "funding_history_api"])
                # 1H / 2H intra-bar funding timestamps align forward onto base + BAR_MS
                w.writerow([str(base + 3_600_000), "0.0002", "funding_history_api"])
                w.writerow([str(base + 7_200_000), "0.0003", "funding_history_api"])
            loaded = bb.load_funding_csv(fpath)
            self.assertEqual(loaded[base], D("0.0001"))
            self.assertEqual(loaded[base + bb.BAR_MS], D("0.0005"))

        n = 50
        # Short alt receives positive funding
        ms_event = START_MS + 37 * bb.BAR_MS
        bundle_short = _build_bundle(
            n,
            alt_bars_map={"ETH-USDT-SWAP": _const_bars(n)},
            funding_map={"ETH-USDT-SWAP": {ms_event: D("0.01")}},
        )
        cfg_spot = bb.StrategyConfig(
            name="t_fund_short",
            description="short receives positive funding",
            alt_pool=("ETH-USDT-SWAP",),
            weight_mode="equal",
            single_cap=None,
            leverage=D("1"),
            rebalance_mode="band",
            rebalance_band=D("1.0"),
            fee_rate=D("0"),
            slippage_bps=D("0"),
            long_leg_type="spot",
        )
        res_short = bb.run_backtest(bundle_short, cfg_spot, initial_balance=D("10000"), eval_start_idx=35)
        self.assertEqual(res_short["overall"]["funding_net_pnl"], "100.00")
        self.assertEqual(res_short["overall"]["end_equity"], "10100.00")

        # Long swap pays positive funding
        bundle_long = _build_bundle(
            n,
            alt_bars_map={"ETH-USDT-SWAP": _const_bars(n)},
            funding_map={"BTC-USDT-SWAP": {ms_event: D("0.01")}},
        )
        cfg_swap = bb.StrategyConfig(
            name="t_fund_long",
            description="long swap pays positive funding",
            alt_pool=("ETH-USDT-SWAP",),
            weight_mode="equal",
            single_cap=None,
            leverage=D("1"),
            rebalance_mode="band",
            rebalance_band=D("1.0"),
            fee_rate=D("0"),
            slippage_bps=D("0"),
            long_leg_type="swap",
        )
        res_long = bb.run_backtest(bundle_long, cfg_swap, initial_balance=D("10000"), eval_start_idx=35)
        self.assertEqual(res_long["overall"]["funding_net_pnl"], "-100.00")
        self.assertEqual(res_long["overall"]["end_equity"], "9900.00")

    def test_04_normalize_with_cap_water_filling(self) -> None:
        raw = {
            "A": D("70"),
            "B": D("10"),
            "C": D("10"),
            "D": D("5"),
            "E": D("3"),
            "F": D("2"),
        }
        w = bb._normalize_with_cap(raw, D("0.20"))
        self.assertLess(abs(sum(w.values(), D("0")) - D("1")), D("1e-25"))
        for sym, val in w.items():
            self.assertLessEqual(val, D("0.20"), f"{sym} exceeded cap")
        self.assertEqual(w["A"], D("0.20"))
        self.assertEqual(w["B"], D("0.20"))
        self.assertEqual(w["C"], D("0.20"))
        # Remaining 0.40 split proportionally among D(5), E(3), F(2) -> 0.20, 0.12, 0.08
        self.assertEqual(w["D"], D("0.20"))
        self.assertEqual(w["E"], D("0.12"))
        self.assertEqual(w["F"], D("0.08"))

        # Fewer than 5 coins capped at 0.20 each -> sums to 0.60
        small = bb._normalize_with_cap({"A": D("10"), "B": D("1"), "C": D("1")}, D("0.20"))
        self.assertEqual(small, {"A": D("0.20"), "B": D("0.20"), "C": D("0.20")})

    def test_05_blume_shrunk_beta_and_clamping(self) -> None:
        btc_prices = [D("100")]
        alt_2x = [D("100")]
        alt_5x = [D("100")]
        alt_flat = [D("100")]
        rets = [D("0.02") if i % 2 == 0 else D("-0.01") for i in range(40)]
        for r in rets:
            btc_prices.append(btc_prices[-1] * (D("1") + r))
            alt_2x.append(alt_2x[-1] * (D("1") + D("2") * r))
            alt_5x.append(alt_5x[-1] * (D("1") + D("5") * r))
            alt_flat.append(alt_flat[-1] * (D("1") - D("0.5") * r))

        _, beta_2x = bb._estimate_vol_and_beta(btc_prices, alt_2x)
        _, beta_5x = bb._estimate_vol_and_beta(btc_prices, alt_5x)
        _, beta_neg = bb._estimate_vol_and_beta(btc_prices, alt_flat)
        expected_2x = (D("2") / D("3")) * D("2") + (D("1") / D("3")) * D("1.25")
        expected_max = (D("2") / D("3")) * D("3") + (D("1") / D("3")) * D("1.25")
        expected_min = (D("2") / D("3")) * D("0.3") + (D("1") / D("3")) * D("1.25")
        self.assertLess(abs(beta_2x - expected_2x), D("1e-12"))
        self.assertLess(abs(beta_5x - expected_max), D("1e-12"))
        self.assertLess(abs(beta_neg - expected_min), D("1e-12"))

    def test_06_band_rebalance_hysteresis(self) -> None:
        n = 50
        # 5% alt move -> stays inside 20% drift band -> no extra rebalance after entry
        eth_small = _const_bars(n, D("100"))
        for i in range(38, n):
            ms = START_MS + i * bb.BAR_MS
            eth_small[ms] = _make_bar(ms, D("105"), D("105"), D("105"), D("105"))
        cfg = bb.StrategyConfig(
            name="t_band",
            description="band hysteresis",
            alt_pool=("ETH-USDT-SWAP", "SOL-USDT-SWAP"),
            weight_mode="equal",
            single_cap=None,
            leverage=D("1"),
            rebalance_mode="band",
            rebalance_band=D("0.20"),
            fee_rate=D("0"),
            slippage_bps=D("0"),
        )
        res_small = bb.run_backtest(
            _build_bundle(n, alt_bars_map={"ETH-USDT-SWAP": eth_small, "SOL-USDT-SWAP": _const_bars(n)}),
            cfg,
            eval_start_idx=35,
        )
        # Initial entry opens 3 legs (BTC + ETH + SOL), 5% drift does not rebalance
        self.assertEqual(res_small["overall"]["trades"], 3)

        # 60% alt jump -> breaches 20% drift band -> triggers rebalance
        eth_big = _const_bars(n, D("100"))
        for i in range(38, n):
            ms = START_MS + i * bb.BAR_MS
            eth_big[ms] = _make_bar(ms, D("160"), D("160"), D("160"), D("160"))
        res_big = bb.run_backtest(
            _build_bundle(n, alt_bars_map={"ETH-USDT-SWAP": eth_big, "SOL-USDT-SWAP": _const_bars(n)}),
            cfg,
            eval_start_idx=35,
        )
        self.assertGreater(res_big["overall"]["trades"], 3)

    def test_07_regime_switch_hysteresis_buffer(self) -> None:
        n = 80
        eth = _const_bars(n, D("100"))
        # Phase 2 (idx=42..52): ETH jumps to 150 -> ratio > MA*1.03 -> regime turns OFF & flattens ETH short
        for i in range(42, 53):
            ms = START_MS + i * bb.BAR_MS
            eth[ms] = _make_bar(ms, D("150"), D("150"), D("150"), D("150"))
        # Phase 3 (idx=53..62): ETH nudges slightly below MA (~147 when MA ~149, within -3% band) -> MUST stay OFF
        for i in range(53, 63):
            ms = START_MS + i * bb.BAR_MS
            eth[ms] = _make_bar(ms, D("147"), D("147"), D("147"), D("147"))
        # Phase 4 (idx=63..79): ETH drops to 90 -> well below MA*0.97 -> regime turns ON & re-shorts ETH
        for i in range(63, n):
            ms = START_MS + i * bb.BAR_MS
            eth[ms] = _make_bar(ms, D("90"), D("90"), D("90"), D("90"))

        cfg_regime = bb.StrategyConfig(
            name="t_regime",
            description="regime hysteresis",
            alt_pool=("ETH-USDT-SWAP",),
            weight_mode="equal",
            single_cap=None,
            leverage=D("1"),
            rebalance_mode="band",
            rebalance_band=D("5.0"),  # ignore pure price drift; only regime zero-toggle triggers
            regime_switch=True,
            regime_ma_bars=10,
            regime_band=D("0.03"),
            fee_rate=D("0"),
            slippage_bps=D("0"),
        )
        # Just after Phase 2 regime flip (end_idx=53): 2 entry trades + 2 exit/resize trades = 4.
        res_phase2 = bb.run_backtest(
            _build_bundle(n, alt_bars_map={"ETH-USDT-SWAP": eth}),
            cfg_regime,
            eval_start_idx=35,
            eval_end_idx=53,
        )
        self.assertEqual(res_phase2["overall"]["trades"], 4)

        # Through Phase 3 mild dip inside -3% buffer (end_idx=63): MUST stay OFF (zero new trades -> still 4).
        res_mid = bb.run_backtest(
            _build_bundle(n, alt_bars_map={"ETH-USDT-SWAP": eth}),
            cfg_regime,
            eval_start_idx=35,
            eval_end_idx=63,
        )
        self.assertEqual(res_mid["overall"]["trades"], 4)

        # Full run through Phase 4: regime breaks below MA*0.97, turns back ON and opens ETH short again.
        res_full = bb.run_backtest(
            _build_bundle(n, alt_bars_map={"ETH-USDT-SWAP": eth}),
            cfg_regime,
            eval_start_idx=35,
        )
        self.assertGreater(res_full["overall"]["trades"], 4)

    def test_08_spot_margin_interest_vs_all_swap(self) -> None:
        n = 55
        eth = _const_bars(n, D("100"))
        # ETH rises 50% at idx=37 -> creates USDT liability equal to ~5000 on 10k spot-margin account
        for i in range(37, n):
            ms = START_MS + i * bb.BAR_MS
            eth[ms] = _make_bar(ms, D("150"), D("150"), D("150"), D("150"))
        bundle = _build_bundle(n, alt_bars_map={"ETH-USDT-SWAP": eth})

        cfg_spot = bb.StrategyConfig(
            name="t_spot_cost",
            description="spot margin costs",
            alt_pool=("ETH-USDT-SWAP",),
            weight_mode="equal",
            single_cap=None,
            leverage=D("1"),
            rebalance_mode="band",
            rebalance_band=D("5.0"),
            long_leg_type="spot",
            apply_spot_margin_costs=True,
            fee_rate=D("0"),
            slippage_bps=D("0"),
        )
        cfg_swap = bb.StrategyConfig(
            name="t_all_swap",
            description="all swap comparison",
            alt_pool=("ETH-USDT-SWAP",),
            weight_mode="equal",
            single_cap=None,
            leverage=D("1"),
            rebalance_mode="band",
            rebalance_band=D("5.0"),
            long_leg_type="swap",
            apply_spot_margin_costs=False,
            fee_rate=D("0"),
            slippage_bps=D("0"),
        )
        res_spot = bb.run_backtest(bundle, cfg_spot, initial_balance=D("10000"), eval_start_idx=35)
        res_swap = bb.run_backtest(bundle, cfg_swap, initial_balance=D("10000"), eval_start_idx=35)
        self.assertGreater(D(res_spot["overall"]["margin_interest_paid"]), D("0"))
        self.assertEqual(res_swap["overall"]["margin_interest_paid"], "0.00")

    def test_09_leverage_2x_intraday_wick_liquidation(self) -> None:
        n = 50
        eth = _const_bars(n, D("100"))
        # Wicked intra-bar short squeeze spike at idx=38 high=200 (then closes back at 100)
        ms_liq = START_MS + 38 * bb.BAR_MS
        eth[ms_liq] = _make_bar(ms_liq, D("100"), D("200"), D("100"), D("100"))
        cfg = bb.StrategyConfig(
            name="t_liq_2x",
            description="2x stress liquidation",
            alt_pool=("ETH-USDT-SWAP",),
            weight_mode="equal",
            single_cap=None,
            leverage=D("2"),
            rebalance_mode="band",
            rebalance_band=D("5.0"),
            long_leg_type="spot",
            apply_spot_margin_costs=True,
        )
        res = bb.run_backtest(_build_bundle(n, alt_bars_map={"ETH-USDT-SWAP": eth}), cfg, eval_start_idx=35)
        overall = res["overall"]
        self.assertTrue(overall["liquidated"])
        self.assertEqual(overall["end_equity"], "0.00")
        expected_utc = datetime.fromtimestamp(ms_liq / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")
        self.assertEqual(overall["liquidated_utc"], expected_utc)

    def test_10_late_listing_and_load_research_bundle(self) -> None:
        n = 70
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            all_syms = ("BTC-USDT", "BTC-USDT-SWAP", *bb.ALL_9_ALTS)
            for sym in all_syms:
                idir = data_dir / sym
                idir.mkdir(parents=True, exist_ok=True)
                (idir / "manifest.json").write_text(json.dumps({"inst_id": sym}), encoding="utf-8")
                start_i = 50 if sym == "BNB-USDT-SWAP" else 0
                with (idir / "candles_4h.csv").open("w", encoding="utf-8", newline="") as f:
                    w = csv.writer(f)
                    w.writerow(["open_time_ms", "open", "high", "low", "close", "volume", "vol_ccy_quote"])
                    for i in range(start_i, n):
                        ms = START_MS + i * bb.BAR_MS
                        px = "102" if (sym == "BTC-USDT" or sym == "BTC-USDT-SWAP") and i % 2 else "100"
                        w.writerow([str(ms), px, px, px, px, "1", px])
                if sym != "BTC-USDT":
                    with (idir / "funding_full.csv").open("w", encoding="utf-8", newline="") as f:
                        w = csv.writer(f)
                        w.writerow(["funding_time_ms", "funding_rate", "source"])
                        for i in range(start_i, n, 2):
                            w.writerow([str(START_MS + i * bb.BAR_MS), "0.0001", "monthly_zip"])

            bundle = bb.load_research_bundle(data_dir)
            self.assertEqual(len(bundle["timeline"]), n)
            self.assertEqual(len(bundle["candles"]["BNB-USDT-SWAP"]), n - 50)
            cfg = bb.StrategyConfig(
                name="t_late_bnb",
                description="handles late listing smoothly",
                alt_pool=bb.ALL_9_ALTS,
                weight_mode="inv_vol",
                single_cap=D("0.20"),
                leverage=D("1"),
                rebalance_mode="weekly",
                rebalance_band=D("0.20"),
                vol_lookback_bars=30,
            )
            res = bb.run_backtest(bundle, cfg, initial_balance=D("10000"), eval_start_idx=35)
            self.assertFalse(res["overall"]["liquidated"])
            self.assertGreater(res["overall"]["trades"], 0)
            self.assertGreater(D(res["overall"]["funding_net_pnl"]), D("0"))

    def test_11_prefix_stats_matches_direct_vol_beta_and_late_listing(self) -> None:
        from decimal import localcontext

        n = 120
        timeline = [START_MS + i * bb.BAR_MS for i in range(n)]
        btc_bars: dict[int, bb.Bar] = {}
        alt_full: dict[int, bb.Bar] = {}
        alt_late: dict[int, bb.Bar] = {}
        pb = D("100")
        pa = D("50")
        pl = D("25")
        for i, ms in enumerate(timeline):
            rb = D("0.015") if i % 3 == 0 else (D("-0.01") if i % 3 == 1 else D("0.004"))
            ra = D("1.8") * rb + (D("0.005") if i % 2 == 0 else D("-0.004"))
            pb = pb * (D("1") + rb)
            pa = pa * (D("1") + ra)
            btc_bars[ms] = _make_bar(ms, pb, pb, pb, pb)
            alt_full[ms] = _make_bar(ms, pa, pa, pa, pa)
            if i >= 45:
                pl = pl * (D("1") + D("1.4") * rb + (D("0.003") if i % 4 == 0 else D("-0.002")))
                alt_late[ms] = _make_bar(ms, pl, pl, pl, pl)

        with localcontext(bb.ACCOUNTING_CTX):
            pf_full = bb._build_return_prefix_stats(timeline, btc_bars, alt_full)
            pf_late = bb._build_return_prefix_stats(timeline, btc_bars, alt_late)
            self.assertFalse(pf_full.has_internal_gap)
            self.assertFalse(pf_late.has_internal_gap)

            for w_start, idx in ((0, 50), (20, 90), (50, 119)):
                v1, b1 = pf_full.query(w_start, idx)
                btc_c = [btc_bars[timeline[k]].close for k in range(w_start, idx + 1)]
                alt_c = [alt_full[timeline[k]].close for k in range(w_start, idx + 1)]
                v2, b2 = bb._estimate_vol_and_beta(btc_c, alt_c)
                self.assertLess(abs(v1 - v2), D("1e-30"))
                self.assertLess(abs(b1 - b2), D("1e-30"))

            # Late listing: window starting before listing (w_start=20, idx=100) has 56 bars -> 55 returns
            v1, b1 = pf_late.query(20, 100)
            alt_c = [alt_late[timeline[k]].close for k in range(20, 101) if timeline[k] in alt_late]
            btc_c = [btc_bars[timeline[k]].close for k in range(20, 101)][-len(alt_c) :]
            v2, b2 = bb._estimate_vol_and_beta(btc_c, alt_c)
            self.assertLess(abs(v1 - v2), D("1e-30"))
            self.assertLess(abs(b1 - b2), D("1e-30"))


if __name__ == "__main__":
    unittest.main()
