"""Offline tests for the Yaozi replacement engine: options_lab, intel_radar, intel_sources_ext,
intel_v2_api. Every test injects a fake fetcher; urllib is patched to fail so a stray real request
would raise instead of silently reaching the network."""

from __future__ import annotations

import json
import math
import random
import subprocess
import sys
import tempfile
import unittest
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

from catos import intel_radar as ir
from catos import intel_sources_ext as ext
from catos import options_lab as ol
from catos.intel_v2_api import mount_intel_v2

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 7, 6, 3, tzinfo=UTC)
_NET_GUARD = mock.patch.object(urllib.request, "urlopen", side_effect=AssertionError("real network call in offline test"))


def _client(db_path, fetcher=None):
    """Local import keeps the module import block identical under any ruff first-party detection."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    kwargs = {"db_path": db_path} if fetcher is None else {"db_path": db_path, "fetcher": fetcher}
    return TestClient(mount_intel_v2(FastAPI(), **kwargs))


def setUpModule():
    _NET_GUARD.start()


def tearDownModule():
    _NET_GUARD.stop()


# ----------------------------------------------------------------------------- options lab

def _num(f, x, h):
    return (f(x + h) - f(x - h)) / (2 * h)


class GreeksTests(unittest.TestCase):
    def test_analytic_greeks_match_numerical_derivatives(self):
        for kind in ("C", "P"):
            for (F, K, T, s) in ((100000.0, 95000.0, 0.08, 0.55), (3000.0, 3400.0, 0.4, 0.8), (50.0, 50.0, 0.02, 1.2)):
                self._check(F, K, T, s, kind)

    def _check(self, F, K, T, s, kind):
        g = ol.bs_greeks(F, K, T, s, kind)
        price = ol.bs_price
        d_num = _num(lambda f: price(f, K, T, s, kind), F, F * 1e-4)
        self.assertAlmostEqual(g["delta"], d_num, delta=1e-5)
        gam_num = _num(lambda f: ol.bs_greeks(f, K, T, s, kind)["delta"], F, F * 1e-4)
        self.assertAlmostEqual(g["gamma"] / gam_num, 1.0, delta=1e-4)
        vega_num = _num(lambda v: price(F, K, T, v, kind), s, 1e-5)
        self.assertAlmostEqual(g["vega"] / vega_num, 1.0, delta=1e-5)
        vanna_num = _num(lambda v: ol.bs_greeks(F, K, T, v, kind)["delta"], s, 1e-5)
        self.assertAlmostEqual(g["vanna"], vanna_num, delta=1e-5 * max(1, abs(vanna_num)))
        volga_num = _num(lambda v: ol.bs_greeks(F, K, T, v, kind)["vega"], s, 1e-5)
        self.assertAlmostEqual(g["volga"] / volga_num, 1.0, delta=1e-4)
        charm_num = -_num(lambda t: ol.bs_greeks(F, K, t, s, kind)["delta"], T, 1e-6)
        self.assertAlmostEqual(g["charm"], charm_num, delta=1e-4 * max(1, abs(charm_num)))

    def test_put_call_parity_and_implied_vol_roundtrip(self):
        F, K, T, s = 100.0, 110.0, 0.25, 0.6
        c, p = ol.bs_price(F, K, T, s, "C"), ol.bs_price(F, K, T, s, "P")
        self.assertAlmostEqual(c - p, F - K, places=9)
        self.assertAlmostEqual(ol.implied_vol(c, F, K, T, "C"), s, places=5)
        self.assertIsNone(ol.implied_vol(0.0, F, K, T, "C"))

    def test_degenerate_inputs_return_zero_not_crash(self):
        self.assertEqual(ol.bs_greeks(0, 100, 0.1, 0.5, "C")["gamma"], 0.0)
        self.assertEqual(ol.bs_greeks(100, 100, 0.1, 0.0, "C")["delta"], 0.0)
        self.assertGreater(ol.bs_greeks(100, 100, 0.0, 0.5, "C")["gamma"], 0)  # one-hour floor keeps it finite


def _chain_rows(forward=100000.0, expiries=(("14DEC26", 7), ("26DEC26", 19), ("29JAN27", 53)), skew=0.0, base_iv=50.0):
    rows = []
    for code, _d in expiries:
        for k in range(70000, 130001, 2500):
            m = math.log(k / forward)
            iv = base_iv + skew * m * 100 / 10 + 8 * m * m * 10
            for kind in ("C", "P"):
                rows.append({"instrument_name": f"BTC-{code}-{k}-{kind}", "mark_iv": iv, "underlying_price": forward,
                             "open_interest": 100.0 if kind == "C" else 80.0, "volume_usd": 1000.0})
    return rows


class OptionsLabTests(unittest.TestCase):
    def test_flat_smile_has_zero_rr_and_fly(self):
        rows = _chain_rows()
        for r in rows:
            r["mark_iv"] = 50.0
        chain = ol.parse_chain(rows, NOW)
        pts = [o for o in chain if o["expiry"] == "26DEC26"]
        m = ol.expiry_smile_metrics(pts)
        self.assertAlmostEqual(m["atm_iv"], 50.0, places=3)
        self.assertAlmostEqual(m["rr_25"], 0.0, places=3)
        self.assertAlmostEqual(m["fly_25"], 0.0, places=3)

    def test_put_skew_gives_negative_risk_reversal(self):
        chain = ol.parse_chain(_chain_rows(skew=-1.0), NOW)
        m = ol.expiry_smile_metrics([o for o in chain if o["expiry"] == "26DEC26"])
        self.assertLess(m["rr_25"], 0)
        self.assertGreater(m["fly_25"], 0)

    def test_constant_maturity_total_variance_interpolation(self):
        exps = [{"expiry": "A", "t": 7 / 365, "atm_iv": 40.0, "rr_25": -2.0, "fly_25": 1.0},
                {"expiry": "B", "t": 21 / 365, "atm_iv": 60.0, "rr_25": 0.0, "fly_25": 3.0}]
        cm = {r["tenor"]: r for r in ol.constant_maturity(exps)}
        expected = math.sqrt((0.5 * 0.4 ** 2 * 7 / 365 + 0.5 * 0.6 ** 2 * 21 / 365) / (14 / 365)) * 100
        self.assertAlmostEqual(cm["2W"]["atm_iv"], expected, places=2)
        self.assertAlmostEqual(cm["2W"]["rr_25"], -1.0, places=6)
        self.assertEqual(cm["1W"]["atm_iv"], 40.0)
        self.assertFalse(cm["1W"]["extrapolated"])
        self.assertTrue(cm["1D"]["extrapolated"])
        self.assertTrue(cm["6M"]["extrapolated"])
        self.assertEqual(ol.constant_maturity([])[0]["atm_iv"], None)

    def test_sabr_fit_recovers_parameters(self):
        F, T = 100.0, 0.25
        alpha, beta, rho, nu = 0.6, 1.0, -0.3, 1.1
        ks = [70 + 2.5 * i for i in range(25)]
        ivs = [ol.sabr_vol(F, k, T, alpha, beta, rho, nu) for k in ks]
        fit = ol.fit_sabr(F, T, ks, ivs)
        self.assertTrue(fit["ok"])
        self.assertLess(fit["rmse_vol_pts"], 0.05)
        self.assertAlmostEqual(fit["rho"], rho, delta=0.05)
        self.assertAlmostEqual(fit["nu"], nu, delta=0.1)
        self.assertFalse(ol.fit_sabr(F, T, [100], [0.5])["ok"])

    def test_realized_vol_and_outliers(self):
        rng = random.Random(1)
        closes = [100.0]
        for _ in range(500):
            closes.append(closes[-1] * math.exp(rng.gauss(0, 0.01)))
        rv = ol.realized_vol(closes)
        self.assertAlmostEqual(rv, 0.01 * math.sqrt(24 * 365) * 100, delta=8)
        self.assertIsNone(ol.realized_vol([1, 2]))
        rows = [{"expiry": str(i), "rr_25": 0.0 + (12.0 if i == 5 else 0.1 * i), "fly_25": 1.0, "atm_iv": 50.0} for i in range(8)]
        out = ol.skew_outliers(rows)
        self.assertEqual(out[0]["expiry"], "5")
        self.assertEqual(out[0]["metric"], "rr_25")

    def test_payoff_and_hedge(self):
        legs = ol.parse_legs("C:100:1:5,P:100:1:5,bad,F:0:-0.5:100")
        self.assertEqual(len(legs), 3)
        pay = {p["price"]: p["pnl"] for p in ol.payoff_at_expiry(legs[:2], [80, 100, 120])}
        self.assertEqual(pay[100.0], -10.0)
        self.assertEqual(pay[80.0], 10.0)
        hedge = ol.delta_hedge(legs, 100.0, 30 / 365, 0.5)
        straddle_delta = ol.delta_hedge(legs[:2], 100.0, 30 / 365, 0.5)["net_delta"]
        self.assertAlmostEqual(hedge["net_delta"], straddle_delta - 0.5, places=6)
        self.assertAlmostEqual(hedge["hedge_perp_qty"], -hedge["net_delta"], places=9)

    def test_depth_truncation_and_cvd(self):
        d = ol.depth_within([(99.5, 10), (99.0, 5)], [(100.5, 4), (103.0, 1)], pct=2.0)
        self.assertTrue(d["truncated"])  # bids stop at 99.0 > 98.0
        self.assertAlmostEqual(d["bid_usd"], 99.5 * 10 + 99.0 * 5, places=0)
        self.assertAlmostEqual(d["ask_usd"], 100.5 * 4, places=0)
        self.assertFalse(ol.depth_within([], [], pct=2)["ok"])
        k = [[1, "1", "1", "1", "1", "0", 0, "100", 0, "0", "70", "0"], [2, "1", "1", "1", "2", "0", 0, "50", 0, "0", "10", "0"]]
        cvd = ol.cvd_from_klines(k)
        self.assertEqual([c["cvd_usd"] for c in cvd], [40.0, 10.0])

    def test_compute_options_lab_and_report_are_deterministic(self):
        self.assertEqual(ol.compute_options_lab("BTC", [], now=NOW)["status"], "degraded")
        closes = [100000 * math.exp(0.002 * math.sin(i)) for i in range(200)]
        dvol = [[i, 50, 51, 49, 50 + i * 0.01] for i in range(48)]
        a = ol.compute_options_lab("BTC", _chain_rows(skew=-1.0), perp_closes=closes, dvol_rows=dvol, now=NOW)
        b = ol.compute_options_lab("BTC", _chain_rows(skew=-1.0), perp_closes=closes, dvol_rows=dvol, now=NOW)
        self.assertEqual(a["status"], "ok")
        self.assertEqual(a["report"]["plain"], b["report"]["plain"])
        self.assertEqual(a["report"]["bucket"], "2026-12-07T00")
        self.assertIsNotNone(a["cards"]["iv_minus_rv"])
        self.assertLess(a["cards"]["rr25_1w"], 0)
        self.assertEqual(len(a["constant_maturity"]), 7)
        self.assertTrue(any(s.get("ok") for s in a["sabr"]))
        chain = ol.parse_chain(_chain_rows(), NOW)
        surf = ol.greeks_surface(chain, 100000.0, greek="vanna", iv_shift_pts=2.0)
        self.assertEqual(len(surf["rows"]), 4)
        self.assertEqual(len(surf["rows"][0]["values_m"]), 9)
        gp = ol.gamma_profile(chain, 100000.0)
        self.assertIn("flip", gp)


# ----------------------------------------------------------------------------- radar math

class RadarMathTests(unittest.TestCase):
    def test_regime_five_states(self):
        self.assertEqual(ir.classify_regime(40, 30, 0), "順勢漲")
        self.assertEqual(ir.classify_regime(-40, -30, 0), "順勢跌")
        self.assertEqual(ir.classify_regime(0, 5, 40), "漲勢衰竭")
        self.assertEqual(ir.classify_regime(0, -5, -40), "跌勢衰竭")
        self.assertEqual(ir.classify_regime(40, -30, 0), "分化")
        segs = ir.merge_segments([{"bucket_ms": i * ir.BUCKET_MS, "state": s} for i, s in enumerate(["分化", "分化", "順勢漲"])])
        self.assertEqual([(s["state"], s["buckets"]) for s in segs], [("分化", 2), ("順勢漲", 1)])

    def test_grades_and_smf_bounds(self):
        self.assertEqual([ir.grade_of(v) for v in (80, 50, 20, 0, -20, -49, -50)], ["S", "S", "A", "B", "C", "C", "D"])
        flows = {w: {"net_taker_usd": 1e9, "quote_vol_usd": 1e9, "price_chg_pct": 5, "oi_chg_pct": 50} for w in ("4h", "24h")}
        self.assertLessEqual(ir.smf_score(flows, -500), 100)
        self.assertEqual(ir.smf_score({}, 0.0), 0.0)

    def test_universe_spectrum_and_oi_water(self):
        raw = {
            "binance_premium": [
                {"symbol": "BTCUSDT", "markPrice": "100000", "lastFundingRate": "0.0001"},
                {"symbol": "1000PEPEUSDT", "markPrice": "0.01", "lastFundingRate": "-0.002"},
                {"symbol": "USDCUSDT", "markPrice": "1", "lastFundingRate": "0"},
                {"symbol": "XUSDT", "markPrice": "2", "lastFundingRate": "0.001"},
                {"symbol": "BADUSDT", "markPrice": "0", "lastFundingRate": "0.1"},
            ],
            "binance_ticker": [{"symbol": "BTCUSDT", "priceChangePercent": "1", "quoteVolume": "1e9"}],
            "binance_funding_info": [{"symbol": "XUSDT", "fundingIntervalHours": 4}],
            "bybit_tickers": {"result": {"list": [{"symbol": "BTCUSDT", "openInterestValue": "5e9", "turnover24h": "1e9"},
                                                  {"symbol": "ONLYBYUSDT", "lastPrice": "3", "fundingRate": "0", "openInterestValue": "1e6"}]}},
            "okx_oi": {"data": [{"instId": "BTC-USDT-SWAP", "oiUsd": "3e9"}, {"instId": "BTC-USD-SWAP", "oiUsd": "9e9"}]},
            "coingecko": [[{"symbol": "btc", "market_cap": 2e12}, {"symbol": "btc", "market_cap": 1e6}, {"symbol": "pepe", "market_cap": 4e9}], []],
        }
        uni = ir.build_universe(raw)
        self.assertNotIn("USDC", uni)
        self.assertNotIn("BAD", uni)
        self.assertAlmostEqual(uni["PEPE"]["price"], 0.00001)
        self.assertEqual(uni["X"]["funding_interval_h"], 4)
        self.assertAlmostEqual(uni["X"]["funding_apr"], 0.001 * 6 * 365 * 100)
        self.assertAlmostEqual(uni["BTC"]["oi_usd"], 8e9)
        self.assertAlmostEqual(uni["BTC"]["oi_mcap_pct"], 0.4)
        self.assertIn("ONLYBY", uni)
        spec = ir.funding_spectrum(uni, {"BTC": (12.3, "binance_history")})
        self.assertEqual(spec["count"], len(uni))
        self.assertEqual(spec["positive"] + spec["zero"] + spec["negative"], spec["count"])
        self.assertTrue(any(r["symbol"] == "PEPE" for r in spec["extreme"]))
        self.assertEqual(sum(h["count"] for h in spec["histogram_apr"]), spec["count"])
        water = ir.oi_water(uni, {"BTC": {"price": 100000, "oi_usd": 6e9}})
        btc = next(r for r in water["rows"] if r["symbol"] == "BTC")
        self.assertAlmostEqual(btc["oi_7d_chg_pct"], 33.333, places=2)
        self.assertIn("持倉累積・價格未動", btc["tags"])
        self.assertEqual(ir.oi_water({}, {})["count"], 0)

    def test_key_levels_distances(self):
        start = datetime(2026, 10, 1, tzinfo=UTC)
        bars = [{"t": int((start + timedelta(days=i)).timestamp() * 1000), "o": 100 + i, "h": 102 + i, "l": 99 + i, "c": 101 + i}
                for i in range(67)]
        kl = ir.key_levels(bars, 170.0, NOW)
        self.assertAlmostEqual(kl["today"]["O"]["level"], 166)
        self.assertAlmostEqual(kl["prev_day"]["H"]["level"], 167)
        self.assertAlmostEqual(kl["prev_month"]["H"]["level"], 102 + 60)  # last Nov bar = day index 60
        self.assertIn("nearest", kl)
        self.assertEqual(ir.key_levels(bars[:2], 1.0, NOW), {})


def _walk(n, seed, start=100.0, vol=0.01, drift=0.0):
    rng = random.Random(seed)
    out = [start]
    for _ in range(n - 1):
        out.append(out[-1] * math.exp(drift + rng.gauss(0, vol)))
    return out


class LiqTests(unittest.TestCase):
    def test_warmup_none_and_states(self):
        bars = [{"t": i, "o": c, "h": c * 1.01, "l": c * 0.99, "c": c} for i, c in enumerate(_walk(150, 1))]
        self.assertTrue(all(v is None for v in ir.liq_stretch_series(bars)))
        self.assertEqual(ir.liq_state(None), "na")
        self.assertEqual(ir.liq_state(-2.5), "gold")
        self.assertEqual(ir.liq_state(2.5), "red")
        self.assertEqual(ir.liq_state(0.0), "gray")

    def test_buy_signal_needs_gold_run_and_market_resonance(self):
        bars = [{"t": i, "c": 1.0} for i in range(10)]
        stretch = [0, 0, 0, -2.5, -2.6, -1.0, 0, 0, 0, 0]
        market_up = [None, None, None, -1.0, -1.2, -0.8, 0, 0, 0, 0]
        self.assertEqual(ir.liq_signals(bars, stretch, market_up)["buy"], [5])
        market_down = [None, None, None, -1.0, -0.8, -1.2, 0, 0, 0, 0]
        self.assertEqual(ir.liq_signals(bars, stretch, market_down)["buy"], [])
        one_gold = [0, 0, 0, 0, -2.6, -1.0, 0, 0, 0, 0]
        self.assertEqual(ir.liq_signals(bars, one_gold, market_up)["buy"], [])
        sell = ir.liq_signals(bars, [-v for v in stretch], [None if m is None else -m for m in market_up])
        self.assertEqual(sell["sell"], [5])

    def test_crash_produces_gold_stretch(self):
        closes = _walk(260, 2, vol=0.005) + [_walk(260, 2, vol=0.005)[-1] * (0.97 ** k) for k in range(1, 8)]
        bars = [{"t": i, "o": c, "h": c * 1.003, "l": c * 0.997, "c": c, "qv": 100.0, "tbq": 50.0} for i, c in enumerate(closes)]
        s = ir.liq_stretch_series(bars)
        self.assertEqual(ir.liq_state(s[-1]), "gold")


# ----------------------------------------------------------------------------- cards / postmortem / proof

class CardStateMachineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = ir.RadarStore(Path(self.tmp.name) / "r.sqlite3")
        self.t0 = int(NOW.timestamp() * 1000)

    def tearDown(self):
        self.tmp.cleanup()

    def _deep(self, price, *, open_=False, stage_ok=None, hi=None, lo=None):
        return {"S": {"price": price, "anomaly": {"open": open_, "direction": 1, "z": {}}, "stage_ok": stage_ok or {},
                      "stage_dir": 1, "high_since": hi or price, "low_since": lo or price, "atr_pct": 5.0}}

    def _card(self):
        return ir.list_cards(self.store, state="open") or ir.list_cards(self.store, state="closed")

    def test_open_upgrade_all_stages_then_trailing_exit(self):
        ir.advance_cards(self.store, self._deep(100, open_=True), self.t0, None)
        self.assertEqual(self._card()[0]["stage"], "5m")
        ir.advance_cards(self.store, self._deep(105, stage_ok={"15m": True, "1h": True}), self.t0 + 300000, None)
        self.assertEqual(self._card()[0]["stage"], "15m")  # one stage per scan, no skipping
        ir.advance_cards(self.store, self._deep(110, stage_ok={"1h": True}), self.t0 + 600000, None)
        ir.advance_cards(self.store, self._deep(120, stage_ok={"4h": True}, hi=125), self.t0 + 900000, None)
        c = self._card()[0]
        self.assertEqual(c["stage"], "4h")
        self.assertEqual(c["best_price"], 125)
        # adaptive stop = clamp(2 x 5%, 8, 22) = 10% from best 125 -> exit below 112.5
        ir.advance_cards(self.store, self._deep(113), self.t0 + 1200000, None)
        self.assertIsNone(ir.list_cards(self.store, state="open")[0]["closed_ms"])
        stats = ir.advance_cards(self.store, self._deep(112), self.t0 + 1500000, None)
        self.assertEqual(stats["closed"], 1)
        closed = ir.list_cards(self.store, state="closed")[0]
        self.assertEqual(closed["close_reason"], "adaptive_trailing")
        stats = ir.advance_cards(self.store, self._deep(112, stage_ok={"15m": True}), self.t0 + 1800000, None)
        self.assertEqual(stats["upgraded"], 0)  # closed cards never move again

    def test_hard_floor_tightening_and_timeout(self):
        ir.advance_cards(self.store, self._deep(100, open_=True), self.t0, None)
        ir.advance_cards(self.store, self._deep(79), self.t0 + 300000, None)
        self.assertEqual(ir.list_cards(self.store, state="closed")[0]["close_reason"], "hard_floor_20pct")
        self.assertEqual(ir.adaptive_stop_pct(20, tighten=False), 22.0)
        self.assertEqual(ir.adaptive_stop_pct(1, tighten=True), 6.0)
        card = {"direction": 1, "open_price": 100, "best_price": 100, "opened_ms": 0, "stage_times_json": json.dumps({"5m": 0})}
        self.assertEqual(ir.card_exit_reason(card, 99, 72 * 3600000, None), "timeout_72h")
        self.assertIsNone(ir.card_exit_reason(card, 99, 3600000, None))

    def test_proof_counts_vanished_symbols_no_survivorship(self):
        b0 = self.t0 - self.t0 % ir.BUCKET_MS - 2 * 86400000
        b24 = b0 + 24 * 3600000
        rows = []
        for i in range(40):  # U0-U3 are the high-vol peers (prior 24h 30%), only U0 then rises > 20%
            rows.append((b0, f"U{i}", 10.0, 30.0 if i < 4 else 2.0, 0, 0, 0, 0))
            rows.append((b24, f"U{i}", 13.0 if i in (0, 4, 5, 6, 7) else 10.0, 0, 0, 0, 0, 0))
        rows.append((b0, "DEAD", 10.0, 30.0, 0, 0, 0, 0))  # listed at open, vanished before +24h
        rows.append((b0, "HOT", 10.0, 30.0, 0, 0, 0, 0))
        rows.append((b24, "HOT", 12.5, 0, 0, 0, 0, 0))
        self.store.write(lambda c: c.executemany("INSERT INTO universe_obs VALUES(?,?,?,?,?,?,?,?)", rows))
        for sym in ("DEAD", "HOT"):
            self.store.write(lambda c, s=sym: c.execute(
                "INSERT INTO cards(symbol, direction, stage, opened_ms, open_price, best_price, worst_price, last_price, last_ms,"
                " stage_times_json) VALUES(?,?,?,?,?,?,?,?,?,?)", (s, 1, "5m", b0, 10.0, 10.0, 10.0, 10.0, b0, "{}")))
        self.assertEqual(ir.resolve_proof_samples(self.store, self.t0), 2)
        self.assertEqual(ir.resolve_proof_samples(self.store, self.t0), 0)  # frozen once
        p = ir.compute_proof(self.store, self.t0)
        self.assertEqual(p["pending"], 0)
        self.assertEqual(p["cards_total"], 2)
        self.assertEqual(p["resolved"], 1)
        self.assertEqual(p["unresolved_no_price"], 1)
        self.assertEqual(p["up_rate_pct"], 100.0)
        self.assertAlmostEqual(p["baseline_up_pct"], 25.0, delta=0.01)  # vol-matched cell U0-U3, not raw 5/40
        self.assertAlmostEqual(p["up_multiple"], 4.0, delta=0.01)
        self.store.write(lambda c: c.execute("DELETE FROM universe_obs"))  # retention prune must not change history
        again = ir.compute_proof(self.store, self.t0)
        self.assertEqual((again["resolved"], again["up_multiple"]), (1, 4.0))
        self.assertEqual(ir.compute_proof(self.store, self.t0, move_pct=10.0)["move_pct"], 10.0)
        with self.assertRaises(ValueError):
            ir.compute_proof(self.store, self.t0, move_pct=15.0)
        empty = ir.compute_proof(ir.RadarStore(Path(self.tmp.name) / "e.sqlite3"), self.t0)
        self.assertEqual(empty["resolved"], 0)
        self.assertIsNone(empty["up_multiple"])

    def test_prune_bounds_file_but_keeps_compact_history(self):
        now = self.t0
        for i in range(20):
            self.store.write(lambda c, i=i: c.execute(
                "INSERT INTO scans(ts_ms, universe_n, deep_n, latency_ms, errors_json, payload_json) VALUES(?,?,?,?,?,?)",
                (now - i * 300000, 1, 1, 1, "[]", json.dumps({"i": i}))))
        old_ms = now - 40 * 86400000
        self.store.save_ext("options_BTC", {"x": 1}, ts_ms=old_ms)
        self.store.save_ext("options_report_BTC", {"x": 1}, ts_ms=old_ms, bucket="2026-10-28T00")
        self.store.save_ext("options_BTC", {"x": 2}, ts_ms=now)
        self.store.write(lambda c: c.executemany("INSERT INTO universe_obs VALUES(?,?,?,?,?,?,?,?)",
                                                 [(old_ms, "OLD", 1, 0, 0, 0, 0, 0), (now, "NEW", 1, 0, 0, 0, 0, 0)]))
        self.store.prune(now)
        kept = self.store.read("SELECT COUNT(*) n FROM scans WHERE payload_json IS NOT NULL")[0]["n"]
        self.assertEqual(kept, ir.SCAN_PAYLOADS_KEEP)
        self.assertEqual(self.store.read("SELECT COUNT(*) n FROM scans")[0]["n"], 20)
        self.assertEqual(ir.latest_payload(self.store), {"i": 0})
        self.assertEqual(self.store.latest_ext("options_BTC")["x"], 2)
        self.assertEqual(len(self.store.ext_history("options_BTC", since_ms=0)), 1)
        self.assertEqual(len(self.store.ext_history("options_report_BTC", since_ms=0)), 1)
        self.assertEqual([r["symbol"] for r in self.store.read("SELECT symbol FROM universe_obs")], ["NEW"])

    def test_cli_logs_success_and_failure_lines(self):
        log = Path(self.tmp.name) / "logs" / "scan.log"
        db = str(Path(self.tmp.name) / "cli.sqlite3")
        with mock.patch.object(ir, "run_scan", return_value={"status": "ok", "universe_n": 3, "errors": []}):
            self.assertEqual(ir.main(["scan", "--db", db, "--no-ext", "--log", str(log)]), 0)
        with mock.patch.object(ir, "run_scan", side_effect=RuntimeError("boom")):
            self.assertEqual(ir.main(["scan", "--db", db, "--no-ext", "--log", str(log)]), 1)
        lines = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(lines[0]["status"], "ok")
        self.assertEqual(lines[1]["fatal"], "RuntimeError")

    def test_install_task_command_is_windowless_bounded_and_single_instance(self):
        repo = Path(self.tmp.name) / "CatOS"
        cmd = ir.build_install_task_ps(repo)
        self.assertIn("pythonw.exe", cmd)
        self.assertIn("-m catos.intel_radar scan --log", cmd)
        self.assertIn("-MultipleInstances IgnoreNew", cmd)
        self.assertIn("-ExecutionTimeLimit (New-TimeSpan -Minutes 10)", cmd)
        self.assertIn("-LogonType Interactive", cmd)
        self.assertIn("-Minutes 5)", cmd)
        s4u = ir.build_install_task_ps(repo, logon_type="s4u")
        self.assertIn("-LogonType S4U -RunLevel Limited", s4u)
        self.assertNotIn("Highest", s4u)
        with self.assertRaises(ValueError):
            ir.build_install_task_ps(Path("C:/x"), logon_type="system")

    def test_postmortem_fills_forward_returns(self):
        b0 = self.t0 - self.t0 % ir.BUCKET_MS - 2 * 86400000
        obs = [(b0 + h * 3600000, "S", 100.0 + h, 0, 0, 0, 0, 0) for h in (0, 1, 4, 24)]
        self.store.write(lambda c: c.executemany("INSERT INTO universe_obs VALUES(?,?,?,?,?,?,?,?)", obs))
        self.store.write(lambda c: c.execute(
            "INSERT INTO cards(symbol, direction, stage, opened_ms, open_price, best_price, worst_price, last_price, last_ms,"
            " stage_times_json, closed_ms, close_price, close_reason) VALUES('S',1,'1h',?,100,130,95,110,?, '{}',?,110,'x')",
            (b0, b0, b0 + 86400000)))
        self.assertEqual(ir.update_postmortems(self.store, self.t0), 1)
        c = ir.list_cards(self.store, state="closed")[0]
        self.assertEqual((c["ret_1h"], c["ret_4h"], c["ret_24h"], c["ret_7d"]), (1.0, 4.0, 24.0, None))
        self.assertEqual((c["mfe_pct"], c["mae_pct"], c["exit_ret_pct"], c["outcome"]), (30.0, -5.0, 10.0, "win"))


# ----------------------------------------------------------------------------- end-to-end scan with a fake market

SYMS = ["BTC", "ETH", "SOL", "XRP", "BNB", "DOGE", "AAA", "BBB", "CCC", "DDD", "EEE", "FFF"]


def _klines(sym, interval_ms, n, *, spike=False):
    end = int(NOW.timestamp() * 1000)
    end -= end % interval_ms
    closes = _walk(n, hash(sym) % 1000 + interval_ms % 97, vol=0.004)
    rows = []
    for i, c in enumerate(closes):
        qv, tb = 1e6, 5e5
        if spike and interval_ms == 300000 and i == n - 2:
            c, qv, tb = closes[i - 1] * 1.08, 2e7, 1.9e7
        o = closes[i - 1] if i else c
        rows.append([end - (n - 1 - i) * interval_ms, str(o), str(max(o, c) * 1.001), str(min(o, c) * 0.999), str(c), "1",
                     0, str(qv), 10, "0", str(tb), "0"])
    if spike and interval_ms == 300000:
        rows[-1][4] = rows[-2][4]
    return rows


def fake_fetcher(calls):
    def fetch(url, method="GET", body=None, headers=None, timeout=10.0):
        calls.append(url)
        if "premiumIndex" in url:
            data = [{"symbol": f"{s}USDT", "markPrice": "100", "lastFundingRate": "0.0001" if s != "AAA" else "0.003"} for s in SYMS]
        elif "ticker/24hr" in url:
            data = [{"symbol": f"{s}USDT", "priceChangePercent": "2.5", "quoteVolume": str(1e9 - i * 1e7)} for i, s in enumerate(SYMS)]
        elif "fundingInfo" in url:
            data = []
        elif "bybit" in url:
            data = {"result": {"list": [{"symbol": f"{s}USDT", "openInterestValue": "1e8", "turnover24h": "1e8"} for s in SYMS]}}
        elif "okx.com" in url:
            data = {"data": [{"instId": f"{s}-USDT-SWAP", "oiUsd": "5e7"} for s in SYMS]}
        elif "coingecko" in url:
            data = [{"symbol": s.lower(), "market_cap": 1e10} for s in SYMS] if "page=1" in url else []
        elif "alternative.me" in url:
            data = {"data": [{"value": "44", "value_classification": "Fear", "timestamp": "1796600000"}]}
        elif "klines" in url:
            sym = url.split("symbol=")[1].split("USDT")[0]
            iv = url.split("interval=")[1].split("&")[0]
            n = int(url.split("limit=")[1].split("&")[0])
            ms = {"5m": 300000, "1h": 3600000, "1d": 86400000, "4h": 14400000}[iv]
            data = _klines(sym, ms, n, spike=(sym == "AAA"))
        elif "openInterestHist" in url:
            sym = url.split("symbol=")[1].split("USDT")[0]
            vals = [1e8 * (1 + 0.0005 * math.sin(i)) for i in range(300)]
            if sym == "AAA":
                vals[-1] = vals[-2] * 1.2
            data = [{"sumOpenInterestValue": str(v), "timestamp": i} for i, v in enumerate(vals)]
        elif "fundingRate" in url:
            base = int(NOW.timestamp() * 1000)
            data = [{"fundingTime": base - i * 8 * 3600000, "fundingRate": "0.0001"} for i in range(30)]
        else:
            raise OSError(f"unexpected url {url}")
        return json.dumps(data).encode()
    return fetch


class ScanAndApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = Path(self.tmp.name) / "intel.sqlite3"

    def tearDown(self):
        self.tmp.cleanup()

    def test_full_scan_writes_snapshot_and_api_reads_it(self):
        store = ir.RadarStore(self.db)
        calls: list[str] = []
        payload = ir.run_scan(store, fetcher=fake_fetcher(calls), deep_n=20, now=NOW, max_workers=2)
        self.assertIn(payload["status"], ("ok", "partial"))
        self.assertEqual(payload["universe_n"], len(SYMS))
        self.assertEqual(payload["deep_n"], len(SYMS))
        self.assertEqual(payload["errors"], [])
        self.assertTrue(all("yalgo" not in u for u in calls))
        self.assertIn(payload["regime"]["now"]["state"], ir.STATES)
        self.assertEqual(payload["funding"]["extreme_count"], 1)
        self.assertTrue(payload["liq_4h_updated"])
        aaa = next(r for r in payload["matrix"] if r["symbol"] == "AAA")
        self.assertIn(aaa["grade"], "SABCD")
        self.assertEqual(payload["cards"]["opened"], 1)
        self.assertEqual(ir.list_cards(store)[0]["symbol"], "AAA")
        # second scan in the same 4H bar must not refetch 4H klines (LIQ only once per closed bar)
        calls.clear()
        ir.run_scan(store, fetcher=fake_fetcher(calls), deep_n=20, now=NOW + timedelta(minutes=5), max_workers=2)
        self.assertFalse(any("interval=4h" in u for u in calls))
        self.assertEqual(len(ir.list_cards(store)), 1)  # same symbol never gets a second open card

        client = _client(self.db, fake_fetcher([]))
        st = client.get("/api/intel-v2/status").json()
        self.assertEqual(st["last_scan"]["universe_n"], len(SYMS))
        self.assertEqual(client.get("/api/intel-v2/radar?section=funding").json()["funding"]["count"], len(SYMS))
        self.assertEqual(client.get("/api/intel-v2/radar?section=nope").status_code, 404)
        self.assertEqual(client.get("/api/intel-v2/cards").json()["items"][0]["symbol"], "AAA")
        self.assertEqual(client.get("/api/intel-v2/cards?state=bad").status_code, 422)
        self.assertIn("segments", client.get("/api/intel-v2/regime?hours=48").json())
        self.assertIn("resolved", client.get("/api/intel-v2/proof").json())
        self.assertEqual(client.get("/api/intel-v2/proof?move_pct=15").status_code, 422)
        self.assertEqual(client.get("/api/intel-v2/options/BTC/history").json()["items"], [])
        self.assertIn("rows", client.get("/api/intel-v2/liq").json())
        self.assertEqual(client.get("/api/intel-v2/options/BTC").json()["state"], "no_snapshot")
        self.assertEqual(client.get("/api/intel-v2/options/DOGE").status_code, 422)
        self.assertEqual(client.get("/api/intel-v2/options/BTC/surface").status_code, 409)
        self.assertEqual(client.get("/api/intel-v2/whales").json()["state"], "no_snapshot")
        pay = client.get("/api/intel-v2/options/BTC/payoff?legs=C:100000:1:2000").json()
        self.assertEqual(len(pay["payoff"]), 41)
        self.assertEqual(client.get("/api/intel-v2/options/BTC/payoff?legs=zzz").status_code, 422)
        self.assertEqual(client.get("/api/intel-v2/depth/B%20TC").status_code, 422)

    def test_empty_market_degrades_without_crash(self):
        store = ir.RadarStore(self.db)
        payload = ir.run_scan(store, fetcher=lambda *a, **k: b"[]", deep_n=5, now=NOW)
        self.assertEqual(payload["status"], "degraded")

        def broken(*a, **k):
            raise OSError("down")
        self.assertEqual(ir.run_scan(store, fetcher=broken, deep_n=5, now=NOW)["status"], "degraded")
        client = _client(Path(self.tmp.name) / "fresh.sqlite3")
        self.assertEqual(client.get("/api/intel-v2/radar").json()["state"], "no_snapshot")

    def test_stored_option_chain_feeds_surface_and_stress(self):
        store = ir.RadarStore(self.db)
        far = datetime.now(UTC) + timedelta(days=10)
        code = far.strftime("%d%b%y").upper()
        rows = _chain_rows(expiries=((code, 10),))
        store.kv_set("options_chain_BTC", json.dumps(rows))
        client = _client(self.db)
        s = client.get("/api/intel-v2/options/BTC/surface?greek=charm&iv_shift=1").json()
        self.assertEqual(s["greek"], "charm")
        self.assertEqual(client.get("/api/intel-v2/options/BTC/surface?iv_shift=3").status_code, 422)
        st = client.get("/api/intel-v2/options/BTC/stress").json()
        self.assertEqual([x["iv_shift_pts"] for x in st["shifts"]], [-2.0, -1.0, 0.0, 1.0, 2.0])


# ----------------------------------------------------------------------------- Mountain Capital sources

class ExtSourceTests(unittest.TestCase):
    def test_bgeometrics_contract_guard_and_30d_change(self):
        rows = [{"d": (datetime(2026, 11, 1) + timedelta(days=i)).date().isoformat(), "unixTs": "0",
                 "coinsAddr10Kto1Kbtc": str(4_000_000 + i * 1000)} for i in range(36)]
        out = ext.compute_bg_cohort("whales_1k_10k", rows)
        self.assertEqual(out["status"], "ok")
        self.assertEqual(out["net_30d_btc"], 30000.0)
        self.assertEqual(ext.compute_bg_cohort("x", {"error": "rate"})["status"], "degraded")
        self.assertEqual(ext.compute_bg_cohort("x", [{"d": "2026-01-01", "other": 1}])["error"], "missing_coins_field")
        self.assertEqual(ext.compute_bg_cohort("x", rows[:5])["status"], "partial")

    def test_bgeometrics_uses_cache_within_20h(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            store = ir.RadarStore(Path(tmp) / "x.sqlite3")
            rows = [{"d": (datetime(2026, 11, 1) + timedelta(days=i)).date().isoformat(), "coinsAddr1Kto100btc": "1000"} for i in range(36)]
            calls = []

            def f(url, *a, **k):
                calls.append(url)
                return json.dumps(rows).encode()
            first = ext.fetch_bgeometrics(store, fetcher=f)
            self.assertIn(first["status"], ("ok", "partial"))
            self.assertEqual(len(calls), 3)
            second = ext.fetch_bgeometrics(store, fetcher=f)
            self.assertEqual(len(calls), 3)
            self.assertEqual(second["cache"], "hit")

    def test_farside_parse_parentheses_and_dashes(self):
        page = ("<table class='etf'><tr><th>Date</th><th>IBIT</th><th>GBTC</th><th>Total</th></tr>"
                "<tr><td>01 Dec 2026</td><td>100.5</td><td>(20.0)</td><td>80.5</td></tr>"
                "<tr><td>02 Dec 2026</td><td>-</td><td>(1,200.0)</td><td>(1,200.0)</td></tr>"
                "<tr><td>Total</td><td>1</td><td>2</td><td>3</td></tr></table>")
        res = ext.compute_etf("BTC", ext.parse_farside(page))
        self.assertEqual(res["latest_total"], -1200.0)
        self.assertEqual(res["sum_5d"], -1119.5)
        self.assertEqual(res["latest_by_fund"], {"GBTC": -1200.0})
        self.assertEqual(ext.compute_etf("BTC", ext.parse_farside("<html>blocked</html>"))["status"], "degraded")
        eth = ("<tr><th></th><th>ETHA</th><th>Total</th></tr><tr><td>Fee</td><td>0.25%</td><td></td></tr>"
               "<tr><td>04 Dec 2026</td><td>(63.7)</td><td>(70.0)</td></tr>")
        self.assertEqual(ext.compute_etf("ETH", ext.parse_farside(eth))["latest_total"], -70.0)

    def test_hl_cohorts_assignment_and_aggregation(self):
        def row(addr, acct, pnl_all):
            return {"ethAddress": addr, "accountValue": str(acct),
                    "windowPerformances": [["month", {"pnl": "1"}], ["allTime", {"pnl": str(pnl_all)}]]}
        rows = [row("0xa", 2e7, 5e6), row("0xb", 5e5, 2e5), row("0xc", 5e4, -5e5), row("bad", 1e9, 1e9), row("0xd", 5e3, 1e6)]
        picked = ext.assign_cohorts(rows)
        self.assertEqual(picked["money_printer"], ["0xa"])
        self.assertEqual(picked["rekt"], ["0xc"])
        self.assertEqual(picked["mega_whale"], ["0xa"])
        states = {"0xa": {"assetPositions": [{"position": {"coin": "BTC", "szi": "2", "positionValue": "300"}},
                                             {"position": {"coin": "ETH", "szi": "-1", "positionValue": "100"}}]}}
        out = ext.compute_hl_cohorts(picked, states)
        mp = next(c for c in out["cohorts"] if c["cohort"] == "money_printer")
        self.assertEqual((mp["long_pct"], mp["btc_long_pct"], mp["eth_long_pct"], mp["bias"]), (75.0, 100.0, 0.0, "偏多"))
        sm = next(c for c in out["cohorts"] if c["cohort"] == "smart_money")
        self.assertIsNone(sm["long_pct"])
        self.assertEqual(ext.fetch_hl_cohorts(fetcher=lambda *a, **k: b"{}")["errors"], ["hl_leaderboard:contract_changed"])


class IsolationTests(unittest.TestCase):
    def test_modules_do_not_import_catos_lite_or_yalgo(self):
        code = ("import sys, catos.intel_radar, catos.options_lab, catos.intel_sources_ext, catos.intel_v2_api;"
                "print(any(m == 'catos_lite' or m.startswith('catos_lite.') for m in sys.modules))")
        out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True)
        self.assertEqual(out.stdout.strip(), "False")
        for name in ("intel_radar.py", "options_lab.py", "intel_sources_ext.py", "intel_v2_api.py"):
            src = (ROOT / "catos" / name).read_text(encoding="utf-8")
            self.assertNotIn("yalgo", src)
            self.assertNotIn("threading.RLock(", src)
            self.assertNotIn("catos_lite", src.split('"""', 2)[-1])


if __name__ == "__main__":
    unittest.main()
