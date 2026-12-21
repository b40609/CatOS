"""100% offline unit tests for Stage 3 white-box FutureMap layer (`catos.options_lab` + `/api/intel-v2`).

urllib is patched to raise so zero real network requests can occur.
"""

from __future__ import annotations

import json
import tempfile
import unittest
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

from catos import intel_radar as ir
from catos import options_lab as ol
from catos.intel_v2_api import mount_intel_v2

NOW = datetime(2026, 12, 8, 2, 0, tzinfo=UTC)
_NET_GUARD = mock.patch.object(
    urllib.request,
    "urlopen",
    side_effect=AssertionError("real network call forbidden in offline FutureMap test"),
)


def setUpModule():
    _NET_GUARD.start()


def tearDownModule():
    _NET_GUARD.stop()


def _build_skewed_deribit_rows(
    *,
    forward: float = 100_000.0,
    expiry_code: str = "26DEC26",
    put_wall_strike: int = 92_000,
    call_wall_strike: int = 108_000,
    put_heavy: bool = False,
) -> list[dict]:
    """Construct deterministic synthetic Deribit option summary rows."""
    rows: list[dict] = []
    for k in range(84_000, 116_001, 2_000):
        c_oi = 120.0
        p_oi = 120.0
        if k == call_wall_strike:
            c_oi = 3_500.0 if not put_heavy else 600.0
        if k == put_wall_strike:
            p_oi = 3_200.0 if not put_heavy else 6_000.0
        if put_heavy and k <= 102_000:
            p_oi += 1_800.0
        rows.append(
            {
                "instrument_name": f"BTC-{expiry_code}-{k}-C",
                "mark_iv": 55.0,
                "underlying_price": forward,
                "open_interest": c_oi,
                "volume_usd": 50_000.0,
            }
        )
        rows.append(
            {
                "instrument_name": f"BTC-{expiry_code}-{k}-P",
                "mark_iv": 58.0,
                "underlying_price": forward,
                "open_interest": p_oi,
                "volume_usd": 50_000.0,
            }
        )
    return rows


class FutureMapMathTests(unittest.TestCase):
    def test_walls_extraction_maps_put_wall_to_wb_and_call_wall_to_sq(self):
        rows = _build_skewed_deribit_rows(forward=100_000.0, put_wall_strike=92_000, call_wall_strike=108_000)
        chain = ol.parse_chain(rows, NOW)
        walls = ol.extract_option_walls(chain, 100_000.0)
        self.assertEqual(walls["put_wall"], 92_000.0)
        self.assertEqual(walls["call_wall"], 108_000.0)
        self.assertLess(walls["put_wall_gex_m"], 0.0)
        self.assertGreater(walls["call_wall_gex_m"], 0.0)

        fmap = ol.build_future_map(chain, 100_000.0, price_history=[99_500.0, 100_000.0])
        self.assertEqual(fmap["status"], "ok")
        by_code = {lv["code"]: lv for lv in fmap["spatial_levels"]}
        self.assertIn("WB", by_code)
        self.assertIn("SQ", by_code)
        self.assertIn("ZG", by_code)
        self.assertEqual(by_code["WB"]["price"], 92_000.0)
        self.assertEqual(by_code["SQ"]["price"], 108_000.0)
        self.assertEqual(by_code["WB"]["freshness"], "UNTESTED")
        self.assertEqual(by_code["SQ"]["freshness"], "UNTESTED")

    def test_negative_gamma_zone_flagged_as_kb_kill_box_when_spot_inside(self):
        # Put-heavy chain around 100k pushes net GEX at spot into negative territory -> KB
        rows_neg = _build_skewed_deribit_rows(forward=96_000.0, put_wall_strike=94_000, call_wall_strike=110_000, put_heavy=True)
        chain_neg = ol.parse_chain(rows_neg, NOW)
        fmap_neg = ol.build_future_map(chain_neg, 96_000.0)

        self.assertTrue(len(fmap_neg["kill_box_zones"]) >= 1)
        self.assertTrue(all(z["zone_code"] == "KB" for z in fmap_neg["kill_box_zones"]))
        self.assertTrue(fmap_neg["spot_regime"]["in_kill_box"])
        self.assertEqual(fmap_neg["spot_regime"]["zone_code"], "KB")
        self.assertEqual(fmap_neg["spot_regime"]["risk_posture"], "REDUCE_OR_NO_NEW_ENTRY")
        self.assertEqual(fmap_neg["spot_regime"]["recommended_exposure_cap_mult"], 0.50)

        # Call-heavy spot well above flip -> positive gamma PG regime
        rows_pos = _build_skewed_deribit_rows(forward=106_000.0, put_wall_strike=90_000, call_wall_strike=108_000, put_heavy=False)
        chain_pos = ol.parse_chain(rows_pos, NOW)
        fmap_pos = ol.build_future_map(chain_pos, 106_000.0)
        self.assertFalse(fmap_pos["spot_regime"]["in_kill_box"])
        self.assertEqual(fmap_pos["spot_regime"]["zone_code"], "PG")
        self.assertEqual(fmap_pos["spot_regime"]["recommended_exposure_cap_mult"], 1.00)

    def test_freshness_state_machine_untested_vs_tested_degradation_and_reset(self):
        lvl = 100_000.0
        # 1. Never touched -> UNTESTED (VIRGIN, weight=1.0)
        s0 = ol.evaluate_level_freshness(lvl, [95_000.0, 97_000.0, 98_500.0], touch_tol_pct=0.35)
        self.assertEqual(s0["freshness"], "UNTESTED")
        self.assertEqual(s0["touch_phase"], "VIRGIN")
        self.assertEqual(s0["touch_count"], 0)
        self.assertEqual(s0["strength_weight"], 1.0)

        # 2. First arrival inside +-0.35% band ([99650, 100350]) -> active FIRST_TOUCH, still UNTESTED
        s1 = ol.evaluate_level_freshness(lvl, [98_000.0, 99_800.0, 100_050.0], touch_tol_pct=0.35)
        self.assertEqual(s1["freshness"], "UNTESTED")
        self.assertEqual(s1["touch_phase"], "FIRST_TOUCH")
        self.assertEqual(s1["touch_count"], 1)
        self.assertEqual(s1["completed_touches"], 0)
        self.assertEqual(s1["strength_weight"], 1.0)

        # 3. Pulls away beyond hysteresis (0.35% * 1.5 = 0.525% -> < 99475) -> completed first test => TESTED
        s2 = ol.evaluate_level_freshness(lvl, [98_000.0, 99_900.0, 98_500.0], touch_tol_pct=0.35)
        self.assertEqual(s2["freshness"], "TESTED")
        self.assertEqual(s2["touch_phase"], "TESTED_COOLDOWN")
        self.assertEqual(s2["touch_count"], 1)
        self.assertEqual(s2["completed_touches"], 1)
        self.assertEqual(s2["strength_weight"], 0.5)

        # 4. Second return into band -> RETEST_DEGRADED (TESTED, touch_count=2, weight=0.5)
        s3 = ol.evaluate_level_freshness(lvl, [98_000.0, 99_900.0, 98_500.0, 100_100.0], touch_tol_pct=0.35)
        self.assertEqual(s3["freshness"], "TESTED")
        self.assertEqual(s3["touch_phase"], "RETEST_DEGRADED")
        self.assertEqual(s3["touch_count"], 2)
        self.assertEqual(s3["strength_weight"], 0.5)

        # 5. Third touch via OHLC dict bars -> further degraded weight=0.25
        ohlc_bars = [
            {"low": 97_000, "high": 98_000, "close": 97_500},
            {"low": 97_500, "high": 100_100, "close": 98_000},  # touch 1 + close outside hysteresis
            {"low": 98_000, "high": 100_050, "close": 98_200},  # touch 2 + close outside hysteresis
            {"low": 99_700, "high": 100_200, "close": 100_000}, # touch 3 staying inside band
        ]
        s4 = ol.evaluate_level_freshness(lvl, ohlc_bars, touch_tol_pct=0.35)
        self.assertEqual(s4["freshness"], "TESTED")
        self.assertEqual(s4["touch_count"], 3)
        self.assertEqual(s4["strength_weight"], 0.25)

        # 6. Stateful continuation vs wall migration reset (>= 1.5% shift resets back to UNTESTED)
        cont = ol.evaluate_level_freshness(100_200.0, [98_800.0], prior_state=s2, reset_shift_pct=1.5)
        self.assertEqual(cont["freshness"], "TESTED")
        self.assertFalse(cont["state_reset"])

        migrated = ol.evaluate_level_freshness(104_000.0, [98_800.0], prior_state=s2, reset_shift_pct=1.5)
        self.assertEqual(migrated["freshness"], "UNTESTED")
        self.assertEqual(migrated["touch_count"], 0)
        self.assertTrue(migrated["state_reset"])

        # 7. Timestamped bars deduplication when prior_state is supplied (O8 guard)
        ts_bars = [
            {"t": 1000, "low": 97_000, "high": 98_000, "close": 97_500},
            {"t": 2000, "low": 97_500, "high": 100_050, "close": 98_000},
        ]
        st_first = ol.evaluate_level_freshness(lvl, ts_bars, touch_tol_pct=0.35)
        self.assertEqual(st_first["touch_count"], 1)
        # Re-feeding the exact same timestamped history with prior_state must not double-count touch_count
        st_again = ol.evaluate_level_freshness(lvl, ts_bars, touch_tol_pct=0.35, prior_state=st_first)
        self.assertEqual(st_again["touch_count"], 1)

    def test_no_forbidden_advisory_language_or_latex(self):
        rows = _build_skewed_deribit_rows()
        payload = ol.compute_options_lab("BTC", rows, perp_closes=[99_000.0, 100_000.0], now=NOW)
        text = json.dumps(payload["future_map"], ensure_ascii=False)
        for banned in ("強力買進", "強烈建議買入", "保證獲利", "$$", "\\frac"):
            self.assertNotIn(banned, text)


class FutureMapApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = Path(self.tmp.name) / "fmap.sqlite3"

    def tearDown(self):
        self.tmp.cleanup()

    def _client(self, fetcher=None):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        kw = {"db_path": self.db_path}
        if fetcher is not None:
            kw["fetcher"] = fetcher
        return TestClient(mount_intel_v2(FastAPI(), **kw))

    def test_readonly_future_map_endpoint_stored_and_live(self):
        store = ir.RadarStore(self.db_path)
        client = self._client()

        # Without chain snapshot -> 409
        self.assertEqual(client.get("/api/intel-v2/options/BTC/future-map").status_code, 409)
        # Invalid currency -> 422
        self.assertEqual(client.get("/api/intel-v2/options/SOL/future-map").status_code, 422)

        # Store chain + 960 observations (10 full days > 672 limit); touch WB=92000 at obs #900 (recent 15h, B3 regression guard!)
        far_dt = datetime.now(UTC) + timedelta(days=14)
        exp_code = far_dt.strftime("%d%b%y").upper()
        rows = _build_skewed_deribit_rows(
            forward=100_000.0,
            expiry_code=exp_code,
            put_wall_strike=92_000,
            call_wall_strike=108_000,
        )
        store.kv_set("options_chain_BTC", json.dumps(rows))
        obs = []
        for idx_o in range(960):
            px_o = 97_000.0
            if idx_o == 900:
                px_o = 92_020.0  # recent touch within last 60 buckets (15 hours)
            elif idx_o > 900:
                px_o = 100_000.0  # bounced well away -> completed touch => TESTED (weight 0.5)
            obs.append(((idx_o + 1) * 900_000, "BTC", px_o, 0, 0, 0, 0, 0))
        store.write(lambda c: c.executemany("INSERT INTO universe_obs VALUES(?,?,?,?,?,?,?,?)", obs))

        resp = client.get("/api/intel-v2/options/BTC/future-map?touch_tol_pct=0.40")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["currency"], "BTC")
        self.assertEqual(body["schema"], "catos.future_map.v1")
        levels = {lv["code"]: lv for lv in body["spatial_levels"]}
        self.assertEqual(levels["WB"]["freshness"], "TESTED")
        self.assertEqual(levels["WB"]["strength_weight"], 0.5)
        self.assertEqual(levels["SQ"]["freshness"], "UNTESTED")

        # Live mode with fake fetcher
        def fake_deribit(url, *a, **k):
            if "get_book_summary_by_currency" in url:
                return json.dumps({"result": rows}).encode()
            if "get_volatility_index_data" in url:
                return json.dumps({"result": {"data": [[1, 50, 52, 49, 51.0]]}}).encode()
            if "get_tradingview_chart_data" in url:
                return json.dumps({"result": {"close": [99_000.0, 108_000.0, 102_000.0, 100_000.0]}}).encode()
            raise AssertionError(f"unexpected url {url}")

        live_client = self._client(fetcher=fake_deribit)
        live_res = live_client.get("/api/intel-v2/options/BTC/future-map?live=true")
        self.assertEqual(live_res.status_code, 200)
        live_levels = {lv["code"]: lv for lv in live_res.json()["spatial_levels"]}
        # SQ (108000) was touched and left in fake perp closes -> TESTED; WB (92000) never touched -> UNTESTED
        self.assertEqual(live_levels["SQ"]["freshness"], "TESTED")
        self.assertEqual(live_levels["WB"]["freshness"], "UNTESTED")


if __name__ == "__main__":
    unittest.main()
