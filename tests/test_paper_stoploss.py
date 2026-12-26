"""Paper-only daily stop. Synthetic quotes and isolated ledgers, no credentials."""
from decimal import Decimal as D
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from catos_lite.api import create_lite_app
from catos_lite.ledger import LitePaperEngine, MarketSeriesStore

SPOT = "BTC-USDT"
SWAP = SPOT + "-SWAP"
CARRY = "carry_3_spot_swap"
CORE = "core_tsmom_1d"
OTHER = "donchian_ens_9"


class PaperStopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.market = MarketSeriesStore(Path("__paper_synthetic_only__"))
        cls.snap = cls.market.snapshot_at(cls.market.default_paper_start_index())

    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.engine = self.reopen()

    def reopen(self):
        return LitePaperEngine(work_dir=self.root, market_store=self.market,
                               external_kill_switch_path=self.root / "ks")

    def seed(self, legs, *, latched=False):
        e = self.engine
        net = {}
        with e._connect() as c:
            for sid, inst, qty in legs:
                px = self.snap["latest_prices"][inst]
                c.execute("INSERT INTO virtual_positions VALUES (?,?,?,?,'0','0','0')",
                          (sid, inst, str(qty), str(px)))
                net[inst] = net.get(inst, D(0)) + D(qty)
            for inst, qty in net.items():
                if qty:
                    c.execute("INSERT INTO exchange_positions VALUES (?,?,?,'0','cross','3')",
                              (inst, str(qty), str(self.snap["latest_prices"][inst])))
            e._kv_set(c, "day_baseline_equity", "1000000")
            e._kv_set(c, "disaster_latched", latched)
        return net

    def positions(self):
        with self.engine._connect() as c:
            return {r["inst_id"]: D(r["qty"]) for r in c.execute("SELECT * FROM exchange_positions")}

    def assert_flat(self):
        self.assertEqual(self.positions(), {})
        with self.engine._connect() as c:
            self.assertFalse(any(D(r[0]) for r in c.execute("SELECT qty FROM virtual_positions")))
            self.assertTrue(self.engine._reconcile_conn(c)["reconciled"])

    def missing(self, inst):
        # Simulate a missing execution quote after successful market verification.
        # A missing valuation quote is rejected earlier (test_paper_market_source).
        apply = LitePaperEngine._apply_single_writer_deltas

        def unavailable(engine, conn, **kwargs):
            kwargs["prices"] = {k: v for k, v in kwargs["prices"].items() if k != inst}
            return apply(engine, conn, **kwargs)

        return patch.object(LitePaperEngine, "_apply_single_writer_deltas", unavailable)

    def test_exact_soft_boundary_stops_batch_and_locks_until_taipei_tomorrow(self):
        e = self.engine
        with e._connect() as c:
            e._kv_set(c, "usdt_cash_usdt", "900")
        result = e.step_rebalance(5)
        self.assertTrue(result["ok"])
        self.assertTrue(e.get_overview()["account"]["soft_latched"])
        self.assertIn("明天", result.get("message", ""))
        self.assert_flat()
        restarted = self.reopen()
        with restarted._connect() as c:
            restarted._kv_set(c, "usdt_cash_usdt", "1100")
        self.assertFalse(restarted.set_pause_new_entries(False)["ok"])
        self.assertFalse(restarted.exit_single_strategy(CORE)["ok"])
        self.assertFalse(restarted.step_rebalance(5)["ok"])
        self.assert_flat()
        with patch("catos_lite.ledger._taipei_today", return_value="2099-02-03"):
            self.assertTrue(restarted.step_rebalance()["ok"])
            self.assertFalse(restarted.get_overview()["account"]["soft_latched"])
            self.assertTrue(self.positions())

    def test_latched_exit_cannot_reverse_net_long_to_short(self):
        initial = self.seed([(CORE, SWAP, ".003"), (OTHER, SWAP, "-.001")], latched=True)
        result = self.engine.exit_single_strategy(CORE)
        self.assertEqual(self.positions(), initial)
        self.assertFalse(result["ok"])

    def test_batch_stops_on_first_breach_and_uses_that_days_quotes(self):
        e = self.engine
        self.assertTrue(e.step_rebalance()["ok"])
        self.assertTrue(self.positions())
        with e._connect() as c:
            e._kv_set(c, "day_baseline_equity", "1000000")
        result = e.step_rebalance(5)
        self.assertTrue(result["ok"])
        self.assert_flat()
        self.assertEqual(e.get_overview()["step_count"], 2)
        quotes = self.market.snapshot_at(self.market.default_paper_start_index() + 1)["latest_prices"]
        self.assertTrue(result["executed_orders"])
        for order in result["executed_orders"]:
            factor = D("1.0002") if order["side"] == "buy" else D("0.9998")
            self.assertEqual(D(order["fill_px"]), round(quotes[order["inst_id"]] * factor, 6))
        self.assertFalse(e.step_rebalance()["ok"])
        self.assertEqual(e.get_overview()["step_count"], 2)

    def test_failed_stop_blocks_exit_and_resume_until_flat(self):
        initial = self.seed([(CORE, SWAP, "0.003"), (OTHER, SWAP, "-0.001")])
        app = create_lite_app(project_root=self.root, data_dir=self.root, work_dir=self.root,
                              demo_credentials_path=self.root / "no-creds")
        with TestClient(app) as client:
            with self.missing(SWAP):
                r = client.post("/api/portfolio/paper/step", json={"advance_days": 5})
                self.assertEqual(r.status_code, 409)
                self.assertIn("BTC-USDT-SWAP 0.002", r.json()["message"])
            for route, payload in [("actions/pause", {"paused": False}), ("actions/exit-strategy", {"strategy_id": CORE}),
                                   ("paper/step", {"advance_days": 1})]:
                r = client.post("/api/portfolio/" + route, json=payload)
                self.assertFalse(r.json()["ok"])
                self.assertEqual(self.positions(), initial)
            self.assertTrue(self.engine.emergency_flatten_all()["ok"])
            self.assert_flat()
            self.assertFalse(self.engine.step_rebalance()["ok"])

    def test_missing_swap_must_not_strip_hedge_or_resume(self):
        initial = self.seed([(CARRY, SPOT, ".003"), (CARRY, SWAP, "-.003")])
        with self.missing(SWAP):
            result = self.engine.step_rebalance()
            self.assertEqual(self.positions(), initial)
            self.assertFalse(result["ok"])
            self.assertIn(SWAP, result["message"])
        with patch("catos_lite.ledger._taipei_today", return_value="2099-02-03"):
            self.assertFalse(self.reopen().step_rebalance()["ok"])
            self.assertTrue(self.engine.emergency_flatten_all()["ok"])
            self.assert_flat()
            self.assertTrue(self.engine.step_rebalance()["ok"])

    def test_day_nine_doge_one_pass(self):
        for _ in range(9):
            self.assertTrue(self.engine.step_rebalance()["ok"])
        self.assertLess(self.positions()["DOGE-USDT-SWAP"], 0)
        self.assertTrue(self.engine.emergency_flatten_all()["ok"])
        self.assert_flat()

    def test_day_nine_doge_overlap_and_dust(self):
        doge = "DOGE-USDT-SWAP"
        self.seed([(CARRY, "DOGE-USDT", "194.44606499"), (CARRY, doge, "-216.35863851"),
                   ("xsmom_14d_stagger7", doge, "-558.69424775"), (CORE, doge, ".00000001"),
                   (OTHER, SWAP, ".00000001")])
        self.assertTrue(self.engine.emergency_flatten_all()["ok"])
        self.assert_flat()
        with self.engine._connect() as c:
            fills = {inst: D(q) for inst, q in c.execute("SELECT inst_id, filled_qty FROM orders")}
        self.assertEqual(fills[doge], D("775.05288625"))
        self.assertEqual(fills[SWAP], D(".00000001"))

    def test_missing_btc_price_is_not_http_success(self):
        self.seed([(CARRY, SPOT, "0.003")])
        app = create_lite_app(project_root=self.root, data_dir=self.root, work_dir=self.root,
                              demo_credentials_path=self.root / "no-creds")
        with self.missing(SPOT), TestClient(app) as client:
            r = client.post("/api/portfolio/actions/flatten-all", json={"confirm_text": "全平清倉"})
            self.assertFalse(r.json()["action"]["ok"])
            self.assertEqual(r.status_code, 409)
            self.assertEqual(r.json()["action"]["remaining_positions"], {SPOT: "0.003"})
            self.assertIn("BTC-USDT 0.003", r.json()["message"])
        self.assertTrue(self.engine.emergency_flatten_all()["ok"])
        self.assertTrue(self.engine.get_overview()["account"]["killed"])
        self.assert_flat()

    def test_costs_cross_line_after_fill(self):
        with self.engine._connect() as c:
            self.engine._kv_set(c, "usdt_cash_usdt", "900.001")
        self.assertTrue(self.engine.step_rebalance()["ok"])
        self.assertTrue(self.engine.get_overview()["account"]["soft_latched"])
        self.assert_flat()

    def test_same_second_partial_restart_reprice_and_retry(self):
        from datetime import datetime, timezone
        self.seed([(CORE, SWAP, "-0.004"), (CARRY, SPOT, "0.004")])
        apply = self.engine._apply_single_writer_deltas

        def partial(conn, **kwargs):
            kwargs["target_virtual"][CORE][SWAP] = D("-0.002")
            return apply(conn, **kwargs)

        with patch("catos_lite.ledger.datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 12, 26, 3, tzinfo=timezone.utc)
            with patch.object(self.engine, "_apply_single_writer_deltas", partial):
                self.assertFalse(self.engine.emergency_flatten_all()["ok"])
            self.assertEqual(self.positions(), {SPOT: D(".004"), SWAP: D("-.002")})
            e = self.reopen()
            with self.missing(SWAP):
                self.assertFalse(e.emergency_flatten_all()["ok"])
            self.assertTrue(e.emergency_flatten_all()["ok"])
            self.assertEqual(e.emergency_flatten_all()["executed_orders"], [])
            self.assert_flat()
            with e._connect() as c:
                rows = [(i, side, D(q)) for i, side, q in c.execute(
                    "SELECT inst_id,side,filled_qty FROM orders ORDER BY rowid")]
                self.assertEqual(rows, [(SWAP, "buy", D(".002"))] * 2 + [(SPOT, "sell", D(".004"))])
                self.assertEqual(c.execute("SELECT COUNT(*) FROM fills").fetchone()[0], 3)

    def test_opposite_closes_same_second_keep_both_fees(self):
        from datetime import datetime, timezone
        e = self.engine
        self.seed([(CORE, SWAP, ".003")])
        with patch("catos_lite.ledger.datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 12, 26, 3, tzinfo=timezone.utc)
            # Keep the seeded loss baseline on the frozen day, even when run after Dec 26.
            with e._connect() as c:
                e._kv_set(c, "taipei_day", "2026-12-26")
            self.assertTrue(e.step_rebalance()["ok"])
            with patch("catos_lite.ledger._taipei_today", return_value="2026-12-27"):
                with e._connect() as c:
                    self.assertIsNone(e._daily_lock(c))
                    e._apply_single_writer_deltas(
                        c, cfg=e._load_config(c), prices=self.snap["latest_prices"],
                        target_virtual={CORE: {SWAP: D("-.003")}}, exec_modes={},
                        run_key="next_day", reason="rebalance", block_increase=False)
                self.assertTrue(e.emergency_flatten_all()["ok"])
        self.assert_flat()
        with e._connect() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM fills").fetchone()[0], 3)
            self.assertEqual(D(e._reconcile_conn(c)["fee_drift_usdt"]), 0)

    def test_manual_kill_blocks_exit_after_reprice(self):
        net = self.seed([(CORE, SWAP, ".003"), (OTHER, SWAP, "-.001")])
        with self.missing(SWAP):
            self.assertFalse(self.engine.emergency_flatten_all()["ok"])
        e = self.reopen()
        self.assertFalse(e.exit_single_strategy(CORE)["ok"])
        self.assertEqual(self.positions(), net)
        self.assertTrue(e.emergency_flatten_all()["ok"])
        self.assert_flat()

    def test_unattributed_residual_requires_reconciliation(self):
        with self.engine._connect() as c:
            c.execute("INSERT INTO exchange_positions VALUES (?, '-0.002','100','0','cross','3')", (SWAP,))
        for e in (self.engine, self.reopen()):
            result = e.emergency_flatten_all()
            self.assertFalse(result["ok"])
            self.assertEqual(result["remaining_positions"], {SWAP: "-0.002"})
            self.assertEqual(result["executed_orders"], [])
            self.assertIn("缺少策略份額", result["message"])
            self.assertIn("對帳", result["message"])
        # Simulate an operator restoring the verified share from a backup.
        with self.engine._connect() as c:
            c.execute("INSERT INTO virtual_positions VALUES (?,?,'-0.002','100','0','0','0')", (CORE, SWAP))
        self.assertTrue(self.reopen().emergency_flatten_all()["ok"])
        self.assert_flat()

    def test_interrupted_flatten_rolls_back_before_retry(self):
        initial = self.seed([(CORE, SWAP, ".003")])
        with patch.object(self.engine, "_flat_status", side_effect=RuntimeError("interrupted")):
            with self.assertRaises(RuntimeError):
                self.engine.emergency_flatten_all()
        e = self.reopen()
        self.assertEqual(self.positions(), initial)
        self.assertTrue(e.emergency_flatten_all()["ok"])
        self.assertEqual(len(e.get_trading_view()["orders"]), 1)
        self.assert_flat()

    def test_random_daily_stop(self):
        # Reuse one real SQLite connection, committing each operation. Restart cases above use fresh connections.
        conn = self.enterContext(self.engine._connect())
        self.enterContext(patch.object(self.engine, "_connect", return_value=conn))
        rng = random.Random(6122607)
        for i in range(1000):
            with self.subTest(i=i):
                self.engine.reset_paper()
                hedge = D(rng.randint(1, 300000)) / 10**8
                offset = D(rng.randint(-100000, 100000) * 2) / 10**8
                net = self.seed([(CARRY, SPOT, hedge), (CARRY, SWAP, -hedge),
                                 (CORE, SWAP, offset), (OTHER, SWAP, -offset / 2)])
                result = self.engine.step_rebalance()
                self.assertTrue(result["ok"])
                self.assert_flat()
                with self.engine._connect() as c:
                    for inst, side, size, reason in c.execute("SELECT inst_id,side,filled_qty,reason FROM orders"):
                        self.assertEqual(reason, "kill_flatten")
                        before = net[inst]
                        net[inst] += D(size) * (1 if side == "buy" else -1)
                        self.assertGreaterEqual(net[inst] * before, 0)
                        self.assertLessEqual(abs(net[inst]), abs(before))
                        if inst == SPOT:
                            self.assertEqual(net[SWAP], 0)
                self.assertFalse(any(net.values()))
                if i % 10 == 0:
                    self.engine.reset_paper()
                    self.seed([(CARRY, SPOT, hedge), (CARRY, SWAP, -hedge)])
                    missing = rng.choice([SPOT, SWAP])
                    with self.missing(missing):
                        failed = self.engine.step_rebalance()
                    self.assertFalse(failed["ok"])
                    self.assertIn(missing, failed["remaining_positions"])
                    self.assertGreaterEqual(sum(self.positions().values()), 0)
