"""Restart a real Paper ledger against isolated, generated archives. No OKX I/O."""

from decimal import Decimal as D
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from catos_lite.api import create_lite_app
from catos_lite.ledger import LitePaperEngine, MarketSeriesStore, PaperMarketMismatch


def write_archive(root, factor):
    for symbol, bars in MarketSeriesStore().daily_bars.items():
        folder = root / symbol
        folder.mkdir(parents=True)
        with (folder / "candles_4h.csv").open("w", encoding="utf-8") as f:
            f.write("open_time_ms,open,high,low,close\n")
            for bar in bars:
                for slot in range(6):
                    ts = bar.open_time_ms + slot * 14_400_000
                    f.write(f"{ts},{bar.open*factor},{bar.high*factor},{bar.low*factor},{bar.close*factor}\n")


class PaperSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name) / "試裝"
        cls.archive = cls.root.parent / "CatOS/data/okx/btcdom-research"
        write_archive(cls.archive, D(2))
        cls.market = MarketSeriesStore(cls.archive)

    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, CATOS_LITE_DATA_DIR=""))

    def engine(self, market):
        return LitePaperEngine(work_dir=self.work, market_store=market, external_kill_switch_path=self.work / "ks")

    def client(self):
        return TestClient(create_lite_app(project_root=self.root, work_dir=self.work,
                                         external_kill_switch_path=self.work / "ks"))

    def held(self, legacy=True):
        engine = self.engine(self.market)
        self.assertTrue(engine.step_rebalance()["ok"])
        with engine._connect() as conn:
            if legacy:
                conn.execute("DELETE FROM kv_state WHERE k='paper_market'")
            self.assertTrue(conn.execute("SELECT 1 FROM exchange_positions").fetchone())
        return engine

    def state(self, engine):
        with engine._connect() as conn:
            # Restart always refreshes the reconciliation timestamp, even without any trades.
            state = {table: list(map(tuple, conn.execute(f"SELECT * FROM {table}"))) for table in (
                "virtual_positions", "exchange_positions", "orders", "fills", "funding_ledger", "equity_curve"
            )}
            state["kv_state"] = list(map(tuple, conn.execute("SELECT * FROM kv_state WHERE k != 'reconcile_status'")))
            return state

    def test_legacy_archive_never_reprices_or_flattens_on_fallback(self):
        engine = self.held()
        before = self.state(engine)
        with self.client() as client:
            for route in ("overview", "trading", "strategies"):
                with self.subTest(route=route):
                    response = client.get("/api/portfolio/" + route)
                    self.assertEqual(response.status_code, 409)
                    self.assertIn("CATOS_LITE_DATA_DIR", response.text)
            for route, body in (("paper/step", {"advance_days": 5}),
                                ("actions/pause", {"paused": True}),
                                ("actions/cancel-orders", {}),
                                ("config/preview", {"patch": {}}),
                                ("config/apply", {"patch": {}}),
                                ("actions/exit-strategy", {"strategy_id": "core_tsmom_1d"}),
                                ("actions/flatten-all", {"confirm_text": "全平清倉"})):
                with self.subTest(route=route):
                    response = client.post("/api/portfolio/" + route, json=body)
                    self.assertEqual(response.status_code, 409)
                    self.assertIn("CATOS_LITE_DATA_DIR", response.text)
        self.assertEqual(self.state(engine), before)

    def test_point_back_to_legacy_archive_and_continue(self):
        engine = self.held()
        equity = engine.get_overview()["account"]["total_equity_usdt"]
        self.assertFalse(self.engine(MarketSeriesStore()).step_rebalance()["ok"])
        with patch.dict("os.environ", CATOS_LITE_DATA_DIR=str(self.archive)), self.client() as client:
            view = client.get("/api/portfolio/overview").json()
            self.assertEqual(view["account"]["total_equity_usdt"], equity)
            response = client.post("/api/portfolio/paper/step", json={"advance_days": 1})
            self.assertEqual(response.json()["overview"]["step_count"], 2)

    def rollback_step(self):
        engine = self.held(legacy=False)
        with engine._connect() as conn:
            saved = engine._kv_get(conn, "paper_market")
        self.assertGreater(engine.step_rebalance()["executed_orders_count"], 0)
        # ff1028e2 commits the step, but leaves the newer version's record untouched.
        with engine._connect() as conn:
            engine._kv_set(conn, "paper_market", saved)
        return engine

    def test_reupgrade_verifies_both_days_before_resuming(self):
        engine = self.rollback_step()
        before = self.state(engine)
        with patch.dict(os.environ, CATOS_LITE_DATA_DIR=str(self.archive)), self.client() as client:
            view = client.get("/api/portfolio/overview")
            self.assertEqual(view.status_code, 200, view.text)
            self.assertEqual(view.json()["step_count"], 2)
            self.assertEqual(self.state(engine), before)
            step = client.post("/api/portfolio/paper/step", json={"advance_days": 1})
            self.assertEqual(step.status_code, 200, step.text)
            self.assertEqual(step.json()["overview"]["step_count"], 3)
        reopened = LitePaperEngine(work_dir=self.work, market_store=self.market, explicit_market=False)
        self.assertEqual(reopened.get_overview()["step_count"], 3)

    def test_reupgrade_requires_original_archive_and_explicit_selection(self):
        engine = self.rollback_step()
        before = self.state(engine)
        other = self.work / "other"
        write_archive(other, D(2))
        for market, explicit in ((self.market, False), (MarketSeriesStore(other), True),
                                 (MarketSeriesStore(), True)):
            reopened = LitePaperEngine(work_dir=self.work, market_store=market, explicit_market=explicit)
            self.assertEqual(reopened.step_rebalance()["reason"], "paper_market_mismatch")
        self.assertEqual(self.state(engine), before)

    def test_reupgrade_rejects_conflicting_or_missing_evidence(self):
        engine = self.rollback_step()
        for change in (
            "UPDATE kv_state SET v=json_set(v,'$.prices.BTC-USDT-SWAP','1') WHERE k='paper_market'",
            "UPDATE equity_curve SET as_of_date='1999-01-01' WHERE id=(SELECT max(id)-1 FROM equity_curve)",
            "UPDATE equity_curve SET total_equity='1' WHERE id=(SELECT max(id) FROM equity_curve)",
            "UPDATE orders SET avg_px='1' WHERE rowid=(SELECT max(rowid) FROM orders)",
            "UPDATE orders SET avg_px='invalid' WHERE rowid=(SELECT max(rowid) FROM orders)",
            "DELETE FROM orders WHERE rowid=(SELECT max(rowid) FROM orders)",
        ):
            with self.subTest(change=change), engine._connect() as conn:
                conn.execute(change)
                with self.assertRaises(PaperMarketMismatch):
                    engine._paper_snapshot(conn)
                conn.rollback()

    def test_reupgrade_wrong_prices_still_block_overview_and_step_without_writes(self):
        engine = self.rollback_step()
        before = self.state(engine)
        with engine._connect() as conn:
            idx = engine._kv_get(conn, "bar_index")
            inst = conn.execute("SELECT inst_id FROM orders ORDER BY rowid DESC LIMIT 1").fetchone()[0]
        original = MarketSeriesStore.snapshot_at

        def changed_price(store, bar_index):
            snap = original(store, bar_index)
            if bar_index == idx:
                snap["latest_prices"][inst] += D("0.00001")
            return snap

        with patch.dict(os.environ, CATOS_LITE_DATA_DIR=str(self.archive)), self.client() as client, \
                patch.object(MarketSeriesStore, "snapshot_at", changed_price):
            for response in (client.get("/api/portfolio/overview"),
                             client.post("/api/portfolio/paper/step", json={"advance_days": 1})):
                self.assertEqual(response.status_code, 409)
                self.assertEqual(response.json()["reason"], "paper_market_mismatch")
                self.assertIn("勿重設", response.json()["message"])
        self.assertEqual(self.state(engine), before)

    def test_same_source_restart_and_real_stop(self):
        self.held(legacy=False)
        engine = self.engine(MarketSeriesStore(self.archive))
        self.assertTrue(engine.step_rebalance()["ok"])
        with engine._connect() as conn:
            engine._kv_set(conn, "day_baseline_equity", "1200")
        self.assertTrue(engine.step_rebalance(5)["ok"])
        self.assertTrue(engine.get_overview()["account"]["soft_latched"])
        with engine._connect() as conn:
            self.assertTrue(engine._flat_status(conn)["ok"])

    def test_fresh_install_ignores_sibling(self):
        with self.client() as client:
            response = client.post("/api/portfolio/paper/step", json={"advance_days": 1})
            self.assertEqual(response.json()["overview"]["data_source"], "synthetic_fallback")

    def test_legacy_unknown_source_is_blocked(self):
        engine = self.held()
        with engine._connect() as conn:
            conn.execute("UPDATE audit_events SET detail_json='{}' WHERE category='init'")
        self.assertFalse(self.engine(self.market).step_rebalance()["ok"])

    def test_legacy_archive_requires_explicit_selection_and_matching_prices(self):
        engine = self.held()
        before = self.state(engine)
        implicit = LitePaperEngine(work_dir=self.work, market_store=self.market, explicit_market=False)
        self.assertFalse(implicit.step_rebalance()["ok"])
        other = self.work / "other"
        write_archive(other, D(3))
        with patch.dict(os.environ, CATOS_LITE_DATA_DIR=str(other)), self.client() as client:
            self.assertEqual(client.get("/api/portfolio/overview").status_code, 409)
        self.assertEqual(self.state(engine), before)

    def test_sample_to_archive_pauses_until_original_sample_returns(self):
        original = self.engine(MarketSeriesStore())
        self.assertTrue(original.step_rebalance()["ok"])
        self.assertFalse(self.engine(self.market).step_rebalance()["ok"])
        with patch.dict(os.environ, CATOS_LITE_DATA_DIR=str(self.work / "empty")), self.client() as client:
            result = client.post("/api/portfolio/paper/step", json={"advance_days": 1})
            self.assertEqual(result.json()["overview"]["step_count"], 2)

    def test_unchanged_path_with_replaced_prices_is_not_same_market(self):
        self.held(legacy=False)
        replaced = MarketSeriesStore(self.archive)
        snap = replaced.snapshot_at(replaced.default_paper_start_index())
        snap["latest_prices"]["BTC-USDT-SWAP"] *= 2
        with patch.object(replaced, "snapshot_at", return_value=snap):
            self.assertFalse(self.engine(replaced).step_rebalance()["ok"])

    def test_different_archive_even_with_identical_dates_and_prices(self):
        self.held(legacy=False)
        other = self.work / "other"
        write_archive(other, D(2))
        self.assertFalse(self.engine(MarketSeriesStore(other)).step_rebalance()["ok"])

    def test_legacy_same_rounded_equity_but_different_execution_price(self):
        engine = self.held()
        market = MarketSeriesStore(self.archive)
        with engine._connect() as conn:
            rows = conn.execute("SELECT inst_id, avg_entry_px FROM exchange_positions")
            inst = max(rows, key=lambda r: D(r["avg_entry_px"]))["inst_id"]
        snap = market.snapshot_at(market.default_paper_start_index())
        snap["latest_prices"][inst] += D("0.01")
        with patch.object(market, "snapshot_at", return_value=snap):
            self.assertFalse(self.engine(market).step_rebalance()["ok"])

    def test_legacy_exit_does_not_require_stale_equity_to_match(self):
        engine = self.held()
        self.assertTrue(engine.exit_single_strategy("core_tsmom_1d")["ok"])
        with engine._connect() as conn:
            conn.execute("DELETE FROM kv_state WHERE k='paper_market'")
        self.assertTrue(self.engine(self.market).step_rebalance()["ok"])

    def test_legacy_multiday_batch_matches_the_last_filled_day(self):
        engine = self.held()
        self.assertTrue(engine.step_rebalance(5)["ok"])
        with engine._connect() as conn:
            conn.execute("DELETE FROM kv_state WHERE k='paper_market'")
        reopened = self.engine(self.market)
        self.assertEqual(reopened.get_overview()["step_count"], 6)
        self.assertTrue(reopened.step_rebalance()["ok"])

    def test_shorter_sample_before_first_trade_uses_valid_index(self):
        original = self.engine(self.market)
        with original._connect() as conn:
            original._kv_set(conn, "bar_index", 429)
        sample = self.engine(MarketSeriesStore())
        self.assertTrue(sample.step_rebalance()["ok"])
        self.assertEqual(sample.get_overview()["bar_index"], sample.market_store.default_paper_start_index())

    def test_price_scale_only_change_is_accepted(self):
        self.held(legacy=False)
        market = MarketSeriesStore(self.archive)
        snap = market.snapshot_at(market.default_paper_start_index())
        snap["latest_prices"]["BTC-USDT-SWAP"] *= D("1.00")
        with patch.object(market, "snapshot_at", return_value=snap):
            self.assertTrue(self.engine(market).step_rebalance()["ok"])
