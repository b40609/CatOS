"""Offline acceptance boundary. No production user profile, credentials or exchange."""
import asyncio
from decimal import Decimal
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from fastapi.testclient import TestClient

from catos import okx_demo, okx_shared, workspace_api
from catos_lite import okx_demo_client, okx_demo_types


class TrialTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        key = self.home / "fake.json"
        key.write_text('{"api_key":"dummy","secret":"fake","passphrase":"dummy"}')
        self.enterContext(patch.dict(os.environ, {
            "USERPROFILE": str(self.home), "HOME": str(self.home),
            "CATOS_PORTFOLIO_DEMO_CREDENTIALS": str(key), okx_demo.CREDENTIALS_ENV: str(key),
            "CATOS_PORTFOLIO_SCHEDULER": "1", "CATOS_PORTFOLIO_SCHEDULER_MODE": "embedded",
            "CATOS_LITE_DATA_DIR": str(self.home),
        }))
        self.enterContext(patch.object(workspace_api, "ROOT", self.home))
        self.wire = self.enterContext(patch("http.client.HTTPSConnection"))
        self.addCleanup(self.wire.assert_not_called)

    def app(self):
        return TestClient(workspace_api.create_app(), base_url="http://127.0.0.1:19872")

    def test_no_private_transport_even_with_injected_exchange(self):
        fake = Mock()
        fake.send.return_value = (200, b'{"code":"0","data":[]}')
        keys = ("dummy", "fake", "dummy")
        shared = okx_shared.DirectHttpsSender()
        for module, client, error in (
            (okx_demo, okx_demo.DemoClient(okx_demo.Credentials(*keys), sender=fake), okx_demo.DemoError),
            (okx_demo_types, okx_demo_client.OkxDemoBroker(okx_demo_types.DemoCredentials(*keys), sender=fake),
             okx_demo_types.DemoBrokerError),
        ):
            for method, paths in (("GET", module._GET_PATHS), ("POST", module._POST_PATHS)):
                for path in paths:
                    if path.startswith(("/api/v5/public/", "/api/v5/market/")):
                        continue
                    with self.subTest(method=method, path=path):
                        with self.assertRaises(error):
                            client._request(method, path)
                        with self.assertRaises(ValueError):
                            shared.send(method, path, {}, b"")
        with self.assertRaises(ValueError):
            shared.send("GET", "/api/v5/public/time", {"ok-access-key": "dummy"}, b"")
        fake.send.assert_not_called()

    def test_no_credential_discovery_or_fallback_launcher(self):
        from catos_lite import api, portfolio_daemon
        with patch("catos.okx_demo.load_credential_sets") as single, patch(
            "catos_lite.okx_demo_client.load_demo_credential_sets"
        ) as portfolio:
            with self.assertRaises(okx_demo.DemoError):
                okx_demo.connect()
            with self.assertRaises(okx_demo_types.DemoBrokerError):
                okx_demo_client.connect_okx_demo()
            single.assert_not_called()
            portfolio.assert_not_called()
        for entry in (portfolio_daemon.run_daemon, api.create_lite_app):
            with self.assertRaisesRegex(RuntimeError, "paper-only"):
                entry()

    def test_retired_error_and_recovery_paths(self):
        from catos.demo_bot import DemoBot
        from catos_lite import BBO
        from catos_lite.okx_demo_reconcile import reconcile_unresolved_demo_orders
        from catos_lite.portfolio_runtime import PortfolioRuntime
        from catos_lite.reconciler import _execute_maker_chase

        wire = Mock()
        key = self.home / "fake.json"
        rt = PortfolioRuntime(project_root=self.home, work_dir=self.home / "work", data_dir=self.home / "empty",
                              kill_switch_path=self.home / "unused", demo_credentials_path=key, demo_sender=wire)
        for call in (rt.check_tail_guard, rt.refresh_account,
                     lambda: rt.instances_rebalance("daily"), lambda: rt.instances_rebalance("pending"),
                     lambda: rt.emergency_flatten("hard", False), lambda: rt.emergency_flatten("kill", False)):
            with self.subTest(call=call), self.assertRaisesRegex(okx_demo_types.DemoBrokerError, "paper-only"):
                call()

        # Drive both emergency tick paths without starting a thread or writing a shared switch.
        scheduler = rt.build_scheduler(notifier=None, mode="embedded")
        for reason in ("kill_switch", "hard_latched"):
            with patch.object(scheduler, "_lock_reason", return_value=reason), patch.object(
                scheduler, "_owned_positions", return_value={"BTC-USDT-SWAP": "1"}
            ), patch.object(scheduler, "emergency_flatten", wraps=scheduler.emergency_flatten) as emergency:
                with patch.object(scheduler, "state", return_value={}), self.assertLogs("catos_lite.demo_instances", level="WARNING"):
                    scheduler.tick()
                emergency.assert_called_once()

        creds = okx_demo_types.DemoCredentials("fake", "fake", "fake")
        broker = okx_demo_client.OkxDemoBroker(creds, sender=wire)
        coin = "BTC-USDT"
        one = Decimal(1)
        spec = okx_demo_types.InstrumentSpec(coin, "SPOT", one, one, one, one)
        with patch.object(broker, "get_spec", return_value=spec), patch.object(
            broker, "get_bbo", return_value=BBO(coin, Decimal(100), Decimal(101))
        ):
            for mode in ("MAKER_CHASE", "TAKER"):
                orders, halted, _ = _execute_maker_chase(broker, inst_id=coin, side="sell", qty=one,
                                                         exec_mode=mode, reduce_only=False, run_key="test", leg_tag="exit")
                self.assertTrue(halted)
                self.assertIn("paper-only", orders[0].reason)
        store = Mock()
        store.get_unresolved_orders.return_value = [{"inst_id": coin, "cl_ord_id": "retry1", "state": "LIVE"}]
        with patch.object(broker, "cancel_order", wraps=broker.cancel_order) as cancel:
            self.assertTrue(reconcile_unresolved_demo_orders(broker, store, cancel_resting=True))
            cancel.assert_called_once()

        client = okx_demo.DemoClient(okx_demo.Credentials("fake", "fake", "fake"), sender=wire)
        bot = Mock(_killing=False)
        bot.watch.check.return_value = "stop"
        bot.supervisor.manual_kill = AsyncMock()
        bot._flatten = AsyncMock(side_effect=lambda _: client.place_market_order(
            "BTC-USDT-SWAP", "sell", one, reduce_only=True))
        with self.assertRaisesRegex(okx_demo.DemoError, "paper-only"):
            asyncio.run(DemoBot._kill_check(bot))
        wire.send.assert_not_called()

    def test_routes_absent(self):
        c = self.app()
        for prefix in ("/api/portfolio", "/api/lite"):
            for route in ("demo/test-roundtrip", "demo/rebalance", "demo/flatten", "demo/rearm",
                          "demo/health-clear", "instances/rebalance", "account/refresh", "config/apply",
                          "config/preview", "paper/step", "paper/reset", "actions/flatten-all", "actions/pause",
                          "actions/cancel-orders", "actions/exit-strategy", "backtest/run", "backtest/optimize",
                          "strategies/folder/x/verify", "strategies/folder/x/approve", "strategies/folder/x/revoke",
                          "shadow-follow/bootstrap", "shadow-follow/tick",
                          *("instances/donchian_ens_9/" + name for name in
                            ("preview", "start", "pause", "resume", "stop", "params"))):
                self.assertEqual(c.post(prefix + "/" + route, json={}).status_code, 404, route)
            for route in ("demo/status", "demo/history", "instances", "status"):
                self.assertEqual(c.get(prefix + "/" + route).status_code, 404)
        for route in ("approve-and-start", "preflight", "runs/x/stop", "approvals/x/revoke"):
            self.assertEqual(c.post("/api/workspace/demo-bot/" + route, json={}).status_code, 404)

    def test_fresh_process_never_imports_trading_services(self):
        code = """
import sys
from pathlib import Path
from catos import workspace_api
workspace_api.ROOT = Path(sys.argv[1])
app = workspace_api.create_app()
forbidden = {"catos.demo_bot", "catos.demo_bot_view", "catos.okx_demo", "catos_lite.api",
             "catos_lite.demo_instances", "catos_lite.portfolio_runtime",
             "catos_lite.portfolio_daemon", "catos_lite.okx_demo_client"}
loaded = forbidden.intersection(sys.modules)
if loaded:
    raise RuntimeError(sorted(loaded))
"""
        subprocess.run([sys.executable, "-B", "-c", code, str(self.home)], timeout=30, check=True)

    def test_entrypoints(self):
        # Fail even when a CLI catches a network error and exits with the expected message.
        (self.home / "sitecustomize.py").write_text(
            "import socket, pathlib\n"
            "def blocked(*args, **kwargs):\n"
            "    pathlib.Path(__file__).with_suffix('.attempt').touch()\n"
            "    raise AssertionError('unexpected network call')\n"
            "socket.socket.connect = socket.create_connection = blocked\n"
            "pathlib.Path(__file__).with_suffix('.ready').touch()\n"
        )
        env = {**os.environ, "PYTHONPATH": os.pathsep.join((str(self.home), str(Path.cwd())))}

        for args in (["-m", "catos.cli", "demo", "first-order"], ["-m", "catos.cli", "demo", "bot"],
                     ["-m", "catos.cli", "demo", "bot", "--resume", "run"],
                     ["-m", "catos.cli", "demo", "protection-check"], ["-m", "catos.cli", "kill", "clear"],
                     ["-m", "catos_lite", "serve"], ["-m", "catos_lite", "paper-run"],
                     ["-m", "catos_lite.portfolio_daemon", "run", "--once"],
                     ["-m", "catos_lite.portfolio_daemon", "install-task", "--print-only"],
                     ["tools/demo_bot_autostart.py"], ["tools/portfolio_soak_guard.py"],
                     ["tools/catos_e2e_accept.py"], ["-m", "catos_lite", "approve-strategy"],
                     ["reports/flatten-resend-20261118/exptime_probe.py"]):
            with self.subTest(args=args):
                result = subprocess.run([sys.executable, "-B", *args], env=env, capture_output=True, timeout=15)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"paper-only", result.stderr)
                self.assertTrue((self.home / "sitecustomize.ready").exists())
                self.assertFalse((self.home / "sitecustomize.attempt").exists())

    def test_unknown_root_refused_before_sqlite(self):
        root = self.home / "trial-v1"
        root.mkdir()
        (root / "lite_paper.sqlite3").write_bytes(b"old")
        with patch("sqlite3.connect") as connect:
            with self.assertRaises(ValueError):
                self.app()
            connect.assert_not_called()

    def test_replaced_file_rejected_without_opening_it(self):
        c = self.app()
        db = next(self.home.rglob("lite_paper.sqlite3"))
        other = self.home / "other.sqlite3"
        conn = sqlite3.connect(other)
        conn.execute("CREATE TABLE unrelated(x)")
        conn.close()
        other.replace(db)
        original = db.read_bytes()
        with patch("sqlite3.connect") as connect:
            with self.assertRaises(ValueError):
                self.app()
            self.assertEqual(c.get("/api/paper").status_code, 503)
            connect.assert_not_called()
        self.assertEqual(db.read_bytes(), original)

    def test_in_place_overwrite_never_enables_wal(self):
        c = self.app()
        path = next(self.home.rglob("lite_paper.sqlite3"))
        path.write_bytes(b"SQLite format 3\0" + b"\x01" * 100)
        with patch("sqlite3.connect") as sql:
            self.assertEqual(c.get("/api/paper").status_code, 503)
            with self.assertRaises(ValueError):
                self.app()
            sql.assert_not_called()

    def step(self, c):
        current = c.get("/api/paper").json()
        return c.post("/api/paper/step", json={"game": current["game"], "step_count": current["step_count"]})

    def test_stop_persists_and_stale_clear_cannot_unlock(self):
        c = self.app()
        self.assertTrue(self.step(c).json()["fills"])
        first = c.post("/api/paper/stop", json={}).json()
        self.assertEqual(self.app().get("/api/paper").json()["stop"], first["stop"])
        clear = {"stop_id": first["stop"]["stop_id"], "reason": "繼續", "confirm": "解除停止", "request_id": "one"}
        self.assertEqual(c.post("/api/paper/step", json={}).status_code, 409)
        self.assertEqual(c.post("/api/paper/resume", json=clear).status_code, 200)
        second = c.post("/api/paper/stop", json={}).json()
        self.assertNotEqual(second["stop"], first["stop"])
        self.assertEqual(c.post("/api/paper/resume", json=clear).status_code, 409)
        self.assertEqual(c.get("/api/paper").json()["fills"], first["fills"])

    def test_failed_stop_blocks_process(self):
        c = self.app()
        with patch("sqlite3.connect", side_effect=sqlite3.OperationalError("disk full")):
            failure = c.post("/api/paper/stop", json={})
        self.assertEqual(failure.status_code, 503)
        self.assertIn("失敗", failure.json()["detail"])
        self.assertEqual(c.post("/api/paper/step", json={}).status_code, 503)

    def test_missing_stop_or_modified_sample_is_never_reset(self):
        c = self.app()
        db = next(self.home.rglob("lite_paper.sqlite3"))
        conn = sqlite3.connect(db)
        conn.execute("DELETE FROM kv_state WHERE k='stop'")
        conn.commit()
        conn.close()
        self.assertEqual(c.post("/api/paper/step", json={}).status_code, 503)
        with self.assertRaises(ValueError):
            self.app()
        with patch("catos.trial.sample_identity", return_value={"version": "changed"}), patch("sqlite3.connect") as sql:
            with self.assertRaises(ValueError):
                self.app()
            sql.assert_not_called()

    def test_four_strategies_and_manual_flatten(self):
        c = self.app()
        enabled = c.post("/api/paper/carry", json={"enabled": True}).json()
        self.assertTrue(all(s["enabled"] for s in enabled["strategies"]))
        first = self.step(c).json()
        self.assertEqual(len(first["strategies"]), 4)
        self.assertTrue(any(not f["inst_id"].endswith("-SWAP") for f in first["fills"]))
        self.assertEqual(c.post("/api/paper/carry", json={"enabled": False}).status_code, 409)
        flat = c.post("/api/paper/flatten", json={"confirm": "本機全平"}).json()
        self.assertTrue(flat["account"]["killed"])
        self.assertFalse(flat["can_step_forward"])

    def test_restart_mid_game_is_confirmed_and_history_is_read_only(self):
        c = self.app()
        for _ in range(3):
            old = self.step(c).json()
        game = old["game"]
        self.assertEqual(c.post("/api/paper/new", json={"game": game}).status_code, 422)
        self.assertEqual(c.get("/api/paper").json()["game"], game)
        request = {"game": game, "confirm": "重新開始"}
        fresh = c.post("/api/paper/new", json=request).json()
        self.assertNotEqual(fresh["game"], game)
        self.assertEqual(fresh["step_count"], 0)
        self.assertEqual(fresh["account"]["total_equity_usdt"], "1000.00")
        self.assertFalse(fresh["fills"])
        self.assertEqual(c.post("/api/paper/new", json=request).status_code, 409)
        self.assertEqual(c.post("/api/paper/step", json={"game": game}).status_code, 409)
        c = self.app()
        self.assertEqual(c.get("/api/paper").json()["history"][0]["game"], game)
        archived = c.get("/api/paper/history/" + game).json()
        self.assertTrue(archived["archived"])
        self.assertFalse(archived["can_step_forward"])
        for key in ("step_count", "account", "fills", "positions", "strategies", "equity_curve", "fundings"):
            self.assertEqual(archived[key], old[key], key)
        self.assertEqual(c.get("/api/paper/history/" + fresh["game"]).status_code, 404)
        self.assertEqual(c.get("/api/paper/history/sync-v1").status_code, 404)
        self.assertEqual(c.get("/api/paper").json()["game"], fresh["game"])

    def test_unreadable_archive_does_not_disable_current_game(self):
        c = self.app()
        old = c.get("/api/paper").json()["game"]
        new = c.post("/api/paper/new", json={"game": old, "confirm": "重新開始"}).json()
        original = self.home / "trial-v1" / old / "lite_paper.sqlite3"
        before = original.read_bytes()
        with patch("catos.trial.file_id", return_value=[-1, -1]), patch("sqlite3.connect") as connect:
            self.assertEqual(c.get("/api/paper/history/" + old).status_code, 503)
            connect.assert_not_called()
        self.assertEqual(c.post("/api/paper/step", json={"game": new["game"], "step_count": 0}).json()["step_count"], 1)
        self.assertEqual(c.get("/api/paper/history/" + old).json()["step_count"], 0)
        self.assertEqual(original.read_bytes(), before)

    def test_restart_from_stop_keeps_old_stop_and_history(self):
        c = self.app()
        for i in range(2):
            stopped = c.post("/api/paper/stop", json={}).json()
            fresh = c.post("/api/paper/new", json={"game": stopped["game"], "confirm": "重新開始"}).json()
            self.assertFalse(fresh["stop"]["stopped"])
            self.assertEqual(len(fresh["history"]), i + 1)
            old = c.get("/api/paper/history/" + stopped["game"]).json()
            self.assertEqual(old["stop"], stopped["stop"])
        self.assertEqual(len(list(self.home.rglob("lite_paper.sqlite3"))), 3)

    def test_carry_opt_in_resets_each_game_and_reconciles_three_days(self):
        c = self.app()
        for count, equity in ((3, "1010.34"), (4, "1010.30")):
            if count == 4:
                c.post("/api/paper/carry", json={"enabled": True}).raise_for_status()
            for _ in range(3):
                view = self.step(c).json()
            self.assertEqual(sum(row["enabled"] for row in view["strategies"]), count)
            self.assertEqual(view["account"]["total_equity_usdt"], equity)
            pnl = sum(Decimal(row["net_pnl_usdt"]) for row in view["strategies"])
            self.assertEqual(Decimal(equity), 1000 + pnl)
            self.assertEqual(c.post("/api/paper/carry", json={"enabled": True}).status_code, 409)
            fresh = c.post("/api/paper/new", json={"game": view["game"], "confirm": "重新開始"}).json()
            self.assertEqual(sum(row["enabled"] for row in fresh["strategies"]), 3)

    def test_two_windows_cannot_step_the_same_day(self):
        from concurrent.futures import ThreadPoolExecutor
        c = self.app()
        view = c.get("/api/paper").json()
        body = dict(game=view["game"], step_count=0)
        with ThreadPoolExecutor(2) as pool:
            codes = list(pool.map(lambda _: c.post("/api/paper/step", json=body).status_code, range(2)))
        self.assertEqual(sorted(codes), [200, 409])
        self.assertEqual(self.app().get("/api/paper").json()["step_count"], 1)
        self.assertEqual(c.post("/api/paper/step", json={}).status_code, 409)

    def test_fixed_end_and_archive(self):
        with patch("catos_lite.ledger.MarketSeriesStore._load_okx_archive", side_effect=AssertionError):
            c = self.app()
            start = c.get("/api/paper").json()
            self.assertEqual(start["account"]["total_equity_usdt"], "1000.00")
            self.assertEqual(len(start["sample"]["sha256"]), 64)
            for _ in range(31):
                end = self.step(c).json()
            self.assertTrue(end["complete"])
            self.assertEqual(self.step(c).status_code, 409)
            new = c.post("/api/paper/new", json={"game": end["game"], "confirm": "重新開始"}).json()
            self.assertEqual(new["step_count"], 0)
            self.assertNotEqual(new["game"], end["game"])
            self.assertEqual(self.app().get("/api/paper").json()["game"], new["game"])
            self.assertEqual(len(list(self.home.rglob("lite_paper.sqlite3"))), 2)
