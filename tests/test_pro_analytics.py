"""Tests for CatOS Pro read-only analytics & simulation endpoints."""

from __future__ import annotations

import csv
import math
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient

from catos.pro_analytics import (
    BotSimulateRequest,
    PlanScoreRequest,
    build_catalog,
    build_candles_payload,
    build_leverage_lab,
    build_radar_payload,
    build_research_suite,
    build_smc_analysis,
    evaluate_trade_plan,
    simulate_bot,
)
from tests.legacy_workspace import create_app


def _write_synthetic_okx_fixture(root: Path) -> None:
    """Create a minimal synthetic multi-symbol OKX dataset fixture."""
    base_ms = 1700000000000
    step_ms = 4 * 3600 * 1000
    pairs = [
        ("BTC-USDT-SWAP", 60000.0, 0.008),
        ("ETH-USDT-SWAP", 2000.0, 0.011),
        ("SOL-USDT-SWAP", 100.0, 0.015),
    ]
    for sym, start_p, vol in pairs:
        sym_dir = root / "btcdom-research" / sym
        sym_dir.mkdir(parents=True, exist_ok=True)
        with open(sym_dir / "candles_4h.csv", "w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["open_time_ms", "open", "high", "low", "close"])
            p = start_p
            for i in range(420):
                drift = 0.0004 + math.sin(i / 11.0) * vol
                o = p
                c = max(1.0, o * (1.0 + drift))
                # Inject one crash day around i=200 for stress event test
                if i == 200:
                    c = o * 0.89
                h = max(o, c) * (1.0 + vol * 0.6)
                l = min(o, c) * (1.0 - vol * 0.6)
                w.writerow([base_ms + i * step_ms, f"{o:.4f}", f"{h:.4f}", f"{l:.4f}", f"{c:.4f}"])
                p = c
        with open(sym_dir / "funding_full.csv", "w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["funding_time_ms", "funding_rate", "source"])
            for i in range(210):
                rate = 0.00012 if sym != "SOL-USDT-SWAP" else -0.00005
                w.writerow([base_ms + i * 2 * step_ms, f"{rate:.8f}", "fixture"])


class TestProAnalytics(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.data_root = Path(self._tmp.name)
        _write_synthetic_okx_fixture(self.data_root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_catalog_and_candles(self):
        cat = build_catalog(self.data_root)
        self.assertEqual(len(cat["symbols"]), 3)
        self.assertGreaterEqual(len(cat["templates"]), 10)

        payload = build_candles_payload(self.data_root, "BTC-USDT-SWAP", "4H", limit=120)
        self.assertEqual(len(payload["bars"]), 120)
        self.assertIn("ema20", payload["bars"][-1])
        self.assertIn("resistances", payload["key_levels"])

    def test_radar_and_smc_analysis(self):
        radar = build_radar_payload(self.data_root, "all")
        self.assertEqual(radar["universe_count"], 3)
        neg = build_radar_payload(self.data_root, "negativeFunding")
        self.assertEqual([r["symbol"] for r in neg["rows"]], ["SOL-USDT-SWAP"])

        smc = build_smc_analysis(self.data_root, "BTC-USDT-SWAP", "4H")
        self.assertEqual(smc["confluence"]["total"], 6)
        self.assertEqual(len(smc["technicals"]), 8)
        self.assertGreaterEqual(smc["score"], 0)
        self.assertLessEqual(smc["score"], 100)

    def test_plan_score_eight_factors(self):
        candles = build_candles_payload(self.data_root, "BTC-USDT-SWAP", "4H", limit=60)
        entry = candles["summary"]["price"]
        req = PlanScoreRequest(
            symbol="BTC-USDT-SWAP",
            side="long",
            entry=entry,
            stop_loss=round(entry * 0.97, 2),
            take_profits=[round(entry * 1.06, 2)],
            leverage=5.0,
            margin_usdt=500.0,
        )
        res = evaluate_trade_plan(self.data_root, req)
        self.assertEqual(len(res["factors"]), 8)
        self.assertEqual(sum(f["weight"] for f in res["factors"]), 100)
        self.assertEqual(len(res["review_sections"]), 5)
        self.assertGreater(res["metrics"]["net_rr"], 1.0)

    def test_bot_simulations_grid_dca_neutral(self):
        grid = simulate_bot(self.data_root, BotSimulateRequest(bot_type="GRID", symbol="BTC-USDT-SWAP", days=30))
        self.assertEqual(grid["bot_type"], "GRID")
        self.assertGreater(len(grid["preview"]["ladder"]), 5)
        self.assertGreater(len(grid["backtest"]["equity"]), 5)

        dca = simulate_bot(self.data_root, BotSimulateRequest(bot_type="DCA", symbol="ETH-USDT-SWAP", days=30))
        self.assertEqual(dca["bot_type"], "DCA")
        self.assertEqual(len(dca["preview"]["layers"]), 7)

        neutral = simulate_bot(self.data_root, BotSimulateRequest(bot_type="NEUTRAL", symbol="BTC-USDT-SWAP", days=30))
        self.assertEqual(neutral["bot_type"], "NEUTRAL")
        self.assertGreater(neutral["backtest"]["pnl_usdt"], 0)

    def test_leverage_lab_and_research_suite(self):
        lab = build_leverage_lab(self.data_root, "BTC-USDT-SWAP", days=90)
        self.assertGreater(lab["distribution"]["student_t_df"], 4.0)
        self.assertEqual(len(lab["survival"]), 8)

        suite = build_research_suite(
            self.data_root,
            symbols=["BTC-USDT-SWAP", "ETH-USDT-SWAP", "SOL-USDT-SWAP"],
            days=60,
            heatmap_symbol="BTC-USDT-SWAP",
        )
        self.assertGreaterEqual(len(suite["heatmap"]["rows"]), 1)
        self.assertEqual(suite["compare"]["correlation"]["BTC-USDT-SWAP"]["BTC-USDT-SWAP"], 1.0)
        self.assertGreaterEqual(len(suite["stress_events"]), 1)

    def test_workspace_api_mounts_pro_routes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            app = create_app(
                output_dir=root / "research",
                evidence_root=root / "evidence",
                simulation_root=root / "sim",
                ui_dist=root / "dist",
                replay_root=root / "replay",
                demo_bot_root=root / "demo",
            )
            client = TestClient(app, base_url="http://127.0.0.1:8770")
            r = client.get("/api/pro/catalog")
            self.assertEqual(r.status_code, 200)
            body = r.json()
            self.assertEqual(body["source"], "okx_local_authorized_archive")


if __name__ == "__main__":
    unittest.main()
