"""Exercise the real Windows routes and scheduler against an empty fake exchange."""
import io
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from fastapi.testclient import TestClient

from catos_lite.demo_instances import attribute_positions, fetch_account_view
from catos_lite.okx_demo_types import DemoBrokerError
from tools.windows import launch


class TrialFixture(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(mock.patch("time.sleep", return_value=None))
        self.enterContext(mock.patch("tools.windows.trial_market.public_get", side_effect=AssertionError("network")))
        self.enterContext(mock.patch("catos.okx_shared.DirectHttpsSender.send", side_effect=AssertionError("network")))
        (self.root / "ui").mkdir()
        self.open_app()

    def open_app(self):
        host = "127.0.0.1:19492"
        origin = "http://" + host
        with mock.patch.object(launch, "APP", self.root):
            app = launch.create(self.root, host, offline=True)
        self.client = self.enterContext(TestClient(app, base_url=origin, headers={"origin": origin}))
        self.runtime = app.state.portfolio_runtime
        self.scheduler = app.state.portfolio_scheduler
        self.sender = self.runtime.demo_sender
        self.start = launch.BOT + "/start"
        self.stop = launch.BOT + "/stop"
        self.params = {"alloc_pct": "10", "multiplier": "1"}

    def connect(self):
        keys = dict(api_key="demo-api-test", secret="demo-secret-test", passphrase="demo-pass-test")
        self.assertEqual(self.client.post(launch.BASE + "/demo/session", json=keys).status_code, 200)
        self.client.headers["x-catos-demo"] = "confirm"


class TrialTests(TrialFixture):
    def test_prepare_failure_reports_only_safe_reason(self):
        self.connect()
        from tools.fetch_okx_multi_research import FetchError
        for error, reason in [
            (FetchError("retries_exhausted: network: PRIVATE_MARKER"), "網路"),
            (FetchError("retries_exhausted: http_429"), "限流"),
            (PermissionError("PRIVATE_MARKER"), "檔案"),
            (OSError(28, "PRIVATE_MARKER"), "空間"),
            (ValueError("Incomplete market history"), "不完整"),
        ]:
            with self.subTest(reason=reason), mock.patch.object(launch, "prepare", side_effect=error), \
                    mock.patch("sys.stderr", new_callable=io.StringIO) as output:
                response = self.client.post(launch.BASE + "/prepare")
                self.assertEqual(response.status_code, 409)
                self.assertIn(reason, output.getvalue())
                self.assertIn("未啟動", response.json()["detail"])
                self.assertNotIn("PRIVATE_MARKER", output.getvalue() + response.text)
        self.assertFalse(any(r["method"] == "POST" for r in self.sender.requests))

    def test_prepare_while_download_in_progress(self):
        self.connect()
        with self.runtime.exec_section("prepare", wait=0):
            response = self.client.post(launch.BASE + "/prepare")
        self.assertEqual(response.status_code, 409)
        self.assertIn("下載", response.json()["detail"])
        self.assertNotIn("調倉", response.json()["detail"])
        self.assertFalse(self.client.get("/viewer").json()["active"])

    def test_interruption_explains_retry_without_starting(self):
        self.connect()
        with mock.patch.object(launch, "prepare", side_effect=OSError("interrupted")):
            response = self.client.post(launch.BASE + "/prepare")
        self.assertEqual(response.status_code, 409)
        self.assertIn("再按「啟動機器人」", response.json()["detail"])
        self.assertFalse(self.client.get("/viewer").json()["active"])
        self.assertFalse(any(r["method"] == "POST" for r in self.sender.requests))

    def test_view_start_and_stop(self):
        c = self.client
        self.assertEqual(c.post(self.stop, json={"mode": "keep"}).status_code, 404)
        self.assertEqual(c.get("/viewer", headers={"host": "other"}).status_code, 403)
        self.assertEqual(c.get("/viewer", headers={"origin": "http://localhost"}).status_code, 403)
        self.connect()
        cfg = self.runtime.config()
        self.assertEqual((cfg.disaster_daily_loss_pct, cfg.hard_daily_loss_pct, cfg.carry_effective_enabled), (10, 15, False))
        self.assertEqual(c.get("/viewer").json()["bots"][0]["state"], "stopped")
        self.assertEqual(c.post(self.start, json=self.params, headers={"x-catos-demo": ""}).status_code, 404)
        self.assertEqual(c.post(self.start, json=self.params).status_code, 422)
        self.assertEqual(c.post(launch.BASE + "/demo/flatten").status_code, 404)
        self.assertEqual(c.post(launch.BASE + "/instances/carry_3_spot_swap/start", json=self.params).status_code, 404)
        self.assertEqual(c.post(self.start, json=dict(self.params, multiplier="2")).status_code, 409)
        self.assertEqual(c.post(launch.BASE + "/prepare").status_code, 200)
        self.assertFalse(any(r["method"] == "POST" for r in self.sender.requests))
        self.assertEqual(c.post(self.start, json=self.params).status_code, 200)
        self.assertEqual(c.post(self.start, json=self.params).status_code, 409)
        before = c.get("/viewer").json()
        self.assertTrue(before["active"] and before["bots"][0]["ok"])
        self.assertEqual(before["positions"][0][:2], ["BTC-USDT-SWAP", "0.75"])
        self.assertEqual(self.runtime.demo_store.get_owned_positions_qty()["BTC-USDT-SWAP"], Decimal("0.0075"))
        self.assertEqual(c.post(self.stop, json={"mode": "flatten"}).status_code, 409)
        self.assertEqual(c.post(self.stop, json={"mode": "keep"}).status_code, 200)
        self.scheduler.tick(datetime.now(UTC) + timedelta(days=1))
        after = c.get("/viewer").json()
        self.assertEqual(after["positions"], before["positions"])
        self.assertEqual(after["bots"][0]["state"], "stopped")
        self.assertTrue(after["bots"][0]["keep"])
        orders = [r["payload"] for r in self.sender.requests
                  if r["method"] == "POST" and r["target"] == "/api/v5/trade/order"]
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]["tag"], "41cb53c54d6dABDE")
        self.assertTrue(all(r["headers"]["x-simulated-trading"] == "1" for r in self.sender.requests))
        with mock.patch.object(self.sender, "send", side_effect=OSError):
            self.assertIsNone(c.get("/viewer").json()["positions"])

    def test_rejections_do_not_schedule_a_retry(self):
        self.connect()
        self.sender.perm = "read_only"
        self.assertEqual(self.client.post(self.start, json=self.params).status_code, 409)
        self.sender.perm = "read_only,trade"
        self.sender.positions_contracts["DOGE-USDT-SWAP"] = Decimal("2")
        self.assertEqual(self.client.post(self.start, json=self.params).status_code, 409)
        self.sender.positions_contracts.clear()
        self.assertEqual(self.client.post(launch.BASE + "/prepare").status_code, 200)
        send = self.sender.send

        def missing_spec(*args):
            code, raw = send(*args)
            return code, raw.replace(b'"ctVal":', b'"missing":')

        with mock.patch.object(self.sender, "send", side_effect=missing_spec):
            self.assertEqual(self.client.post(self.start, json=self.params).status_code, 409)
        self.scheduler.tick(datetime.now(UTC) + timedelta(days=1))
        bot = self.runtime.peek_instances()[launch.SID]
        self.assertEqual(bot["state"], "stopped")
        self.assertFalse(bot["pending_run"])
        self.assertFalse(any(r["method"] == "POST" for r in self.sender.requests))


class SafetyTests(TrialFixture):
    """Each test starts with a new local account. Reopens keep only the ledger and fake exchange."""

    def prepare(self):
        self.connect()
        self.assertEqual(self.client.post(launch.BASE + "/prepare").status_code, 200)

    def open_position(self):
        self.prepare()
        self.assertEqual(self.client.post(self.start, json=self.params).status_code, 200)
        self.assertEqual(self.sender.positions_contracts["BTC-USDT-SWAP"], Decimal("0.75"))

    def reopen(self):
        self.scheduler.stop()
        with mock.patch.object(launch, "offline_sender", return_value=self.sender):
            self.open_app()
        self.assertIsNone(self.scheduler.tick())
        self.connect()

    def orders(self):
        return [r["payload"] for r in self.sender.requests
                if r["method"] == "POST" and r["target"] == "/api/v5/trade/order"]

    def assert_stopped(self):
        view = self.client.get("/viewer").json()
        self.assertFalse(self.runtime.demo_session.trading)
        self.assertFalse(view["active"])
        self.assertEqual(view["bots"][0]["state"], "stopped")
        self.assertFalse(self.runtime.peek_instances()[launch.SID]["pending_run"])

    def assert_hard_stop(self, equity):
        self.sender.equity_usdt = equity
        self.scheduler.tick(datetime.now(UTC) + timedelta(minutes=6))
        self.assertTrue(self.runtime.demo_store.kv_get("hard_latched"))
        self.assertTrue(launch.is_kill_switch_engaged(self.runtime.resolve_ks()))
        self.assertFalse(self.sender.positions_contracts.get("BTC-USDT-SWAP"))
        self.assertEqual(len(self.orders()), 2)
        self.assertIs(self.orders()[-1]["reduceOnly"], True)

    def test_reopen_monitor_without_start(self):
        self.open_position()
        self.reopen()
        self.assertFalse(self.client.get("/viewer").json()["active"])
        self.assertEqual(self.client.post(self.stop, json={"mode": "keep"}).status_code, 200)
        self.assert_stopped()
        self.assert_hard_stop("7500")

    def test_reopen_running_cannot_rebalance(self):
        self.open_position()
        self.reopen()
        self.sender.equity_usdt = "20000"
        self.scheduler.tick(datetime.now(UTC))
        self.assertEqual(len(self.orders()), 1)
        self.assertFalse(self.runtime.demo_session.trading)
        self.assert_hard_stop("8000")

    def test_unknown_first_order_stays_stopped(self):
        self.prepare()
        self.sender.post_only_50004_unrecorded = True
        self.assertEqual(self.client.post(self.start, json=self.params).status_code, 409)
        self.assert_stopped()
        self.scheduler.tick(datetime.now(UTC) + timedelta(days=1))
        self.assertEqual(len(self.orders()), 1)
        self.assertTrue(self.runtime.demo_store.get_unresolved_orders())

    def test_unknown_start_field_never_uses_defaults(self):
        self.prepare()
        self.assertEqual(self.client.post(self.start, json=dict(self.params, multiplxer="1")).status_code, 422)
        self.assert_stopped()
        self.assertFalse(self.orders())

    def test_missing_spec_warning_and_start_denial(self):
        self.open_position()
        self.assertEqual(self.client.post(self.stop, json={"mode": "keep"}).status_code, 200)
        send = self.sender.send

        def offline_spec(method, target, headers, body):
            if target.startswith("/api/v5/public/instruments"):
                raise OSError
            return send(method, target, headers, body)

        with mock.patch.object(self.sender, "send", side_effect=offline_spec):
            view = self.client.get("/viewer").json()
            self.assertIn("未知", view["locked"])
            self.assertTrue(view["fault"])
            self.assertEqual(view["positions"][0][1], "0.75")
            self.assertEqual(self.client.post(self.start, json=self.params).status_code, 409)
        self.assert_stopped()
        self.assertEqual(len(self.orders()), 1)

    def test_swap_spec_and_view_fail_closed(self):
        self.connect()
        symbol = "DOGE-USDT-SWAP"
        self.sender.positions_contracts[symbol] = Decimal("2")
        send = self.sender.send

        def damaged(method, target, headers, body):
            status, raw = send(method, target, headers, body)
            if target.startswith("/api/v5/public/instruments?instType=SWAP"):
                data = json.loads(raw)
                row = next(r for r in data["data"] if r["instId"] == symbol)
                row.update(change)
                raw = json.dumps(data).encode()
            return status, raw

        for trial in (False, True):
            for change in ({"ctVal": ""}, {"ctMult": "10"}, {"ctMult": None}, {"ctType": "inverse"},
                           {"ctValCcy": "USDT"}, {"lotSz": "0"}, {"minSz": "NaN"}, {"tickSz": "-1"}):
                with self.subTest(trial=trial, field=change), mock.patch.object(self.sender, "send", side_effect=damaged):
                    broker = launch.OkxDemoBroker(self.runtime.demo_session.require_credentials(),
                                                  sender=self.sender, trial_swaps=trial, memory_session=trial)
                    view = fetch_account_view(broker)
                    self.assertFalse(view["snapshot_complete"])
                    row = view["positions"][0]
                    self.assertEqual((row["contracts"], row["qty"], row["notional_usdt"]), ("2", None, None))
                    self.assertIsNone(attribute_positions(view, {})[0]["other_qty"])
                    with self.assertRaises(DemoBrokerError):
                        broker.get_spec(symbol)
        broker, _ = self.runtime.connect_demo()
        self.assertEqual(Decimal(fetch_account_view(broker)["positions"][0]["qty"]), Decimal("2000"))

    def test_zero_equity_monitor(self):
        self.open_position()
        self.assertEqual(self.client.post(self.stop, json={"mode": "keep"}).status_code, 200)
        self.assert_hard_stop("0")

    def test_negative_equity_monitor(self):
        self.open_position()
        self.assertEqual(self.client.post(self.stop, json={"mode": "keep"}).status_code, 200)
        self.assert_hard_stop("-5")

    def test_below_minimum_daily_run(self):
        self.open_position()
        with mock.patch("catos_lite.demo_instances.daily_run_at", return_value=datetime.now(UTC) - timedelta(hours=1)):
            self.assert_hard_stop("50")

    def test_below_minimum_still_cannot_start(self):
        self.prepare()
        self.sender.equity_usdt = "50"
        self.assertEqual(self.client.post(self.start, json=self.params).status_code, 409)
        self.assert_stopped()
        self.assertFalse(self.orders())
        self.assertFalse(self.runtime.demo_store.kv_get("hard_latched"))

    def test_reopen_with_read_only_permission_cannot_send(self):
        self.open_position()
        self.sender.perm = "read_only"
        self.reopen()
        self.assertIn("唯讀", self.client.get("/viewer").json()["locked"])
        self.sender.equity_usdt = "7500"
        with self.assertLogs("catos_lite.demo_instances", level="WARNING"):
            self.scheduler.tick()
        self.assertTrue(self.runtime.demo_store.kv_get("hard_latched"))
        self.assertEqual(len(self.orders()), 1)

    def test_unknown_spec_does_not_disable_daily_lock(self):
        self.open_position()
        self.sender.equity_usdt = "0"
        with mock.patch.object(launch.OkxDemoBroker, "get_spec", side_effect=OSError):
            with self.assertRaises(DemoBrokerError):
                self.runtime.refresh_account()
        self.assertTrue(self.runtime.demo_store.kv_get("hard_latched"))
        self.assertEqual(len(self.orders()), 1)
        self.assert_hard_stop("0")

    def test_manual_close_blocks_restart(self):
        self.open_position()
        self.assertEqual(self.client.post(self.stop, json={"mode": "keep"}).status_code, 200)
        self.sender.positions_contracts.clear()
        self.assertEqual(self.client.post(self.start, json=self.params).status_code, 409)
        self.assert_stopped()
        self.assertEqual(len(self.orders()), 1)

    def test_manual_close_while_running_is_visible(self):
        self.open_position()
        self.sender.positions_contracts.clear()
        view = self.client.get("/viewer").json()
        self.assertTrue(view["fault"])
        self.assertIn("帳本不符", view["locked"])
        self.assertEqual(len(self.orders()), 1)

    def test_missing_equity_is_not_zero(self):
        self.open_position()
        self.sender.equity_usdt = ""
        with self.assertRaises(DemoBrokerError):
            self.runtime.refresh_account()
        self.assertFalse(self.runtime.demo_store.kv_get("hard_latched"))
        self.assertEqual(len(self.orders()), 1)

    def test_protection_does_not_allow_opening_or_leverage(self):
        self.open_position()
        self.assertEqual(self.client.post(self.stop, json={"mode": "keep"}).status_code, 200)
        self.assert_stopped()
        broker, _ = self.runtime.connect_demo(protection=True)
        before = len(self.sender.requests)
        for path in ("/api/v5/trade/order", "/api/v5/account/set-leverage"):
            with self.assertRaises(DemoBrokerError):
                broker._request("POST", path, payload=self.orders()[0])
        self.assertEqual(len(self.sender.requests), before)

    def test_reopen_already_stopped_soft_then_hard(self):
        self.open_position()
        self.assertEqual(self.client.post(self.stop, json={"mode": "keep"}).status_code, 200)
        self.reopen()
        self.sender.equity_usdt = "9000"
        self.scheduler.tick()
        self.assertTrue(self.runtime.demo_store.kv_get("disaster_latched"))
        self.assertFalse(self.runtime.demo_store.kv_get("hard_latched"))
        self.assertEqual(len(self.orders()), 1)
        self.assert_hard_stop("8500")

    def test_unknown_arguments_before_storage(self):
        for args in (["--offline"], ["--offline-test", "--extra"], ["--offline-test"] * 2):
            with self.subTest(args=args):
                local = self.root / str(len(args)) / args[-1]
                local.mkdir(parents=True)
                # Stop even a buggy launcher before acquiring a lock, binding a socket or opening a browser.
                probe = ("from unittest.mock import patch; import runpy; "
                         "patch('catos_lite.process_lock.SingleInstanceLock.acquire', return_value=False).start(); "
                         "runpy.run_module('tools.windows.launch', run_name='__main__')")
                p = subprocess.run([sys.executable, "-X", "utf8", "-c", probe, *args],
                                   env=dict(os.environ, LOCALAPPDATA=str(local)), capture_output=True, timeout=20)
                self.assertNotEqual(p.returncode, 0)
                self.assertIn("不支援的啟動參數", p.stderr.decode("utf-8"))
                self.assertFalse((local / "CatOS-v1").exists())
