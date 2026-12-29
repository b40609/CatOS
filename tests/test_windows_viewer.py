"""Exercise the real Windows routes and scheduler against an empty fake exchange."""
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from fastapi.testclient import TestClient

from tools.windows import launch


class TrialTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        host = "127.0.0.1:19492"
        origin = "http://" + host
        self.enterContext(mock.patch("time.sleep", return_value=None))
        self.enterContext(mock.patch("tools.windows.trial_market.public_get", side_effect=AssertionError("network")))
        self.enterContext(mock.patch("catos.okx_shared.DirectHttpsSender.send", side_effect=AssertionError("network")))
        with mock.patch.object(launch, "APP", root):
            (root / "ui").mkdir()
            app = launch.create(root, host, offline=True)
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
