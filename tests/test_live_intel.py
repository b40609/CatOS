"""Offline unit & route tests for catos.live_intel (zero real network calls)."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from catos.live_intel import (
    clear_live_cache,
    compute_hyperliquid_payload,
    compute_macro_payload,
    compute_options_gex_payload,
    compute_us_stocks_payload,
    fetch_okx_live_candles,
    fetch_okx_live_market,
    mount_live_intel,
)


class LiveIntelMathTests(unittest.TestCase):
    def setUp(self) -> None:
        clear_live_cache()

    def test_macro_unit_conversion_and_cot(self) -> None:
        # WALCL & WTREGEN in Millions, RRPONTSYD in Billions
        # Expected Net Liquidity ($B) = (6732044 / 1000) - (902038 / 1000) - 0.57 = 5829.436
        dates = [f"2026-{m:02d}-{d:02d}" for m in range(1, 11) for d in (1, 8, 15, 22)]
        walcl = [(dt, 6700000.0 + i * 1000.0) for i, dt in enumerate(dates)]
        walcl.append(("2026-11-25", 6732044.0))
        tga = [(dt, 920000.0 - i * 500.0) for i, dt in enumerate(dates)]
        tga.append(("2026-11-25", 902038.0))
        rrp = [(dt, 2.0) for dt in dates]
        rrp.append(("2026-11-25", 0.570))
        sofr = [(dt, 4.03) for dt in dates] + [("2026-11-30", 4.03)]
        iorb = [(dt, 3.90) for dt in dates] + [("2026-11-30", 3.90)]
        dgs10 = [(f"2026-01-{i+1:02d}", 4.5 + i * 0.002) for i in range(90)]
        dgs30 = [(f"2026-01-{i+1:02d}", 4.9 + i * 0.002) for i in range(90)]

        cot_rows = [
            {
                "report_date_as_yyyy_mm_dd": "2026-11-17T00:00:00.000",
                "open_interest_all": "19000",
                "asset_mgr_positions_long": "3900",
                "asset_mgr_positions_short": "1600",
                "lev_money_positions_long": "6200",
                "lev_money_positions_short": "7400",
            },
            {
                "report_date_as_yyyy_mm_dd": "2026-11-24T00:00:00.000",
                "open_interest_all": "16679",
                "asset_mgr_positions_long": "3467",
                "asset_mgr_positions_short": "2262",
                "lev_money_positions_long": "4787",
                "lev_money_positions_short": "5728",
            },
        ]
        out = compute_macro_payload(
            {
                "WALCL": walcl,
                "WTREGEN": tga,
                "RRPONTSYD": rrp,
                "SOFR": sofr,
                "IORB": iorb,
                "DGS10": dgs10,
                "DGS30": dgs30,
            },
            cot_rows,
        )
        self.assertEqual(out["status"], "ok")
        self.assertAlmostEqual(out["liquidity"]["net_liquidity_b"], 5829.44, places=1)
        self.assertAlmostEqual(out["rates"]["sofr_iorb_spread_bps"], 13.0, places=1)
        self.assertEqual(out["cftc_btc_cot"]["summary"]["open_interest_btc"], 16679 * 5)
        self.assertEqual(out["cftc_btc_cot"]["summary"]["asset_mgr_net"], 3467 - 2262)
        self.assertEqual(out["cftc_btc_cot"]["summary"]["lev_money_net"], 4787 - 5728)
        self.assertGreaterEqual(out["regime"]["score"], 0.0)
        self.assertLessEqual(out["regime"]["score"], 100.0)

    def test_options_gex_and_max_pain(self) -> None:
        now = datetime(2026, 12, 2, 6, 0, tzinfo=timezone.utc)
        rows = [
            {
                "instrument_name": "BTC-11DEC26-58000-P",
                "open_interest": 500.0,
                "mark_iv": 55.0,
                "underlying_price": 60000.0,
                "estimated_delivery_price": 60000.0,
                "volume_usd": 1_000_000.0,
            },
            {
                "instrument_name": "BTC-11DEC26-60000-C",
                "open_interest": 800.0,
                "mark_iv": 52.0,
                "underlying_price": 60000.0,
                "estimated_delivery_price": 60000.0,
                "volume_usd": 2_000_000.0,
            },
            {
                "instrument_name": "BTC-11DEC26-60000-P",
                "open_interest": 700.0,
                "mark_iv": 52.0,
                "underlying_price": 60000.0,
                "estimated_delivery_price": 60000.0,
                "volume_usd": 1_500_000.0,
            },
            {
                "instrument_name": "BTC-11DEC26-62000-C",
                "open_interest": 1000.0,
                "mark_iv": 54.0,
                "underlying_price": 60000.0,
                "estimated_delivery_price": 60000.0,
                "volume_usd": 1_200_000.0,
            },
        ]
        out = compute_options_gex_payload("BTC", rows, okx_oi_coin=60000.0, now_utc=now)
        self.assertEqual(out["status"], "ok")
        self.assertEqual(out["summary"]["nearest_max_pain"], 60000.0)
        self.assertGreater(out["summary"]["net_gex_m"], 0.0)
        self.assertEqual(out["summary"]["regime"], "positive_gamma")
        self.assertEqual(out["summary"]["call_wall"], 62000.0)
        self.assertEqual(out["summary"]["put_wall"], 60000.0)
        self.assertEqual(out["summary"]["okx_reference_oi_coin"], 60000.0)

    def test_hyperliquid_cross_exchange_arb(self) -> None:
        hl_raw = [
            {"universe": [{"name": "BTC", "maxLeverage": 40}, {"name": "ETH", "maxLeverage": 25}]},
            [
                {
                    "funding": "0.000010",  # 1h => 8.76% APR
                    "openInterest": "30000",
                    "prevDayPx": "60000",
                    "dayNtlVlm": "4000000000",
                    "premium": "-0.0002",
                    "oraclePx": "60000",
                    "markPx": "60012",
                },
                {
                    "funding": "-0.000020",  # 1h => -17.52% APR
                    "openInterest": "100000",
                    "prevDayPx": "2000",
                    "dayNtlVlm": "1000000000",
                    "premium": "-0.0003",
                    "oraclePx": "2000",
                    "markPx": "1998",
                },
            ],
        ]
        okx_market = {
            "core_rows": [
                {
                    "symbol": "BTC-USDT-SWAP",
                    "base": "BTC",
                    "last": 60000.0,
                    "funding_apr_pct": 15.0,
                    "oi_usd": 2_000_000_000.0,
                },
                {
                    "symbol": "ETH-USDT-SWAP",
                    "base": "ETH",
                    "last": 2000.0,
                    "funding_apr_pct": 10.0,
                    "oi_usd": 800_000_000.0,
                },
            ]
        }
        out = compute_hyperliquid_payload(hl_raw, okx_market)
        self.assertEqual(out["status"], "ok")
        self.assertEqual(out["cross_exchange_arb"][0]["base"], "ETH")
        self.assertAlmostEqual(out["cross_exchange_arb"][0]["spread_apr_pct"], 27.52, places=2)
        self.assertIn("做空 OKX", out["cross_exchange_arb"][0]["direction"])

    def test_us_stocks_rrg_rotation(self) -> None:
        days = [f"2026-09-{i+1:02d}" for i in range(30)] + [f"2026-10-{i+1:02d}" for i in range(31)] + [f"2026-11-{i+1:02d}" for i in range(20)]
        spy_map = {d: 500.0 for d in days}
        # Accelerating outperformance => RS-Ratio > 100 and RS-Momentum > 100 (leading)
        xlk_map = {d: 100.0 + (i * i) * 0.02 for i, d in enumerate(days)}
        # Accelerating underperformance => RS-Ratio < 100 and RS-Momentum < 100 (lagging)
        xlu_map = {d: 200.0 - (i * i) * 0.015 for i, d in enumerate(days)}
        charts = {
            "^GSPC": {"price": 7400.0, "change_1d_pct": 0.5, "change_5d_pct": 1.2, "change_20d_pct": 2.0, "high_52w": 7800.0, "from_52w_high_pct": -5.13, "closes": [7400.0], "ts_by_day": spy_map},
            "SPY": {"price": 500.0, "change_1d_pct": 0.0, "change_5d_pct": 0.0, "change_20d_pct": 0.0, "high_52w": 520.0, "from_52w_high_pct": -3.85, "closes": [500.0], "ts_by_day": spy_map},
            "XLK": {"price": 140.0, "change_1d_pct": 1.0, "change_5d_pct": 3.0, "change_20d_pct": 8.0, "high_52w": 145.0, "from_52w_high_pct": -3.45, "closes": [140.0], "ts_by_day": xlk_map},
            "XLU": {"price": 76.0, "change_1d_pct": -0.5, "change_5d_pct": -1.5, "change_20d_pct": -4.0, "high_52w": 100.0, "from_52w_high_pct": -24.0, "closes": [76.0], "ts_by_day": xlu_map},
        }
        out = compute_us_stocks_payload(charts)
        self.assertEqual(out["status"], "ok")
        by_sym = {r["symbol"]: r for r in out["sector_rotation"]}
        self.assertEqual(by_sym["XLK"]["quadrant"], "leading")
        self.assertEqual(by_sym["XLU"]["quadrant"], "lagging")

    def test_live_candles_degrades_gracefully_and_routes_mount(self) -> None:
        def failing_fetcher(*_args, **_kwargs) -> bytes:
            raise OSError("offline_test")

        # Should cleanly fall back to local authorized archive without HTTP 500
        res = fetch_okx_live_candles("BTC-USDT-SWAP", "4H", 100, fetcher=failing_fetcher, refresh=True)
        self.assertEqual(res["status"], "degraded")
        self.assertIn(res["mode"], ("local_archive_fallback", "unavailable"))

        # Test route mounting with mocked OKX live fetcher
        def mock_fetcher(url: str, _method: str, _body, _headers, _timeout: float) -> bytes:
            if "market/tickers" in url:
                return json.dumps({
                    "code": "0",
                    "data": [{
                        "instId": "BTC-USDT-SWAP",
                        "last": "60000",
                        "open24h": "59000",
                        "high24h": "61000",
                        "low24h": "58500",
                        "volCcy24h": "10000",
                        "ts": "1796191000000",
                    }],
                }).encode()
            if "public/open-interest?instType=SWAP" in url:
                return json.dumps({
                    "code": "0",
                    "data": [{"instId": "BTC-USDT-SWAP", "oiUsd": "1900000000", "oiCcy": "31666"}],
                }).encode()
            if "public/funding-rate" in url:
                return json.dumps({
                    "code": "0",
                    "data": [{"instId": "BTC-USDT-SWAP", "fundingRate": "0.0001", "fundingTime": "1796227200000"}],
                }).encode()
            raise OSError("unmocked")

        clear_live_cache()
        app = FastAPI()
        mount_live_intel(app, fetcher=mock_fetcher)
        client = TestClient(app)
        resp = client.get("/api/pro/live/okx-market")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["core_rows"][0]["symbol"], "BTC-USDT-SWAP")
        self.assertAlmostEqual(body["core_rows"][0]["funding_apr_pct"], 10.95, places=2)


if __name__ == "__main__":
    unittest.main()
