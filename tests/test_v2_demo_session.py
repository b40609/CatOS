"""Offline V2 workspace. Synthetic keys, generated bars and an in-memory OKX double only."""
from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock
from uuid import uuid4

from fastapi.testclient import TestClient

from catos.workspace_api import create_app
from catos_lite.demo_instances import save_instances
from tests.test_catos_lite_cut2 import FakeOkxDemoSender

ORIGIN = "http://127.0.0.1:19473"
BASE = "/api/portfolio"
SESSION = BASE + "/demo/session"
BOT = BASE + "/instances/core_tsmom_1d"


class V2DemoSessionTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.sender = FakeOkxDemoSender(equity_usdt="10000")
        self.keys = {name: uuid4().hex for name in ("api_key", "secret", "passphrase")}
        self.enterContext(mock.patch("time.sleep", return_value=None))
        self.reader = self.enterContext(mock.patch("catos_lite.okx_demo_client.load_demo_credential_sets",
                                                   side_effect=AssertionError("file fallback")))
        self.enterContext(mock.patch("catos_lite.api.resolve_credentials_path", side_effect=AssertionError("lookup")))
        self.enterContext(mock.patch("catos.demo_bot_control.connect", side_effect=AssertionError("single bot fallback")))

    def client(self):
        r = self.root
        app = create_app(
            output_dir=r / uuid4().hex, evidence_root=r / "evidence", simulation_root=r / uuid4().hex,
            replay_root=r / "replay", demo_bot_root=r / "bot", demo_bot_accounts_dir=r / "accounts",
            portfolio_root=r / "work", portfolio_data_dir=r / "market", portfolio_demo_sender=self.sender,
            portfolio_kill_switch_path=r / "kill", ui_dist=r / "empty",
        )
        return self.enterContext(TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}))

    def test_validation_and_sender_errors_are_redacted(self):
        c = self.client()
        for body in [{**self.keys, "extra": "x"}, {**self.keys, "api_key": []}, {"secret": self.keys["secret"]}]:
            response = c.post(SESSION, json=body)
            self.assertEqual(response.status_code, 400)
            self.assertNotIn(self.keys["secret"], response.text)
        self.assertEqual(c.post(SESSION, json=self.keys, headers={"origin": ORIGIN + "1"}).status_code, 403)
        self.assertEqual(c.post(SESSION, content="x" * 4097, headers={"Content-Type": "application/json"}).status_code, 413)
        self.assertFalse(self.sender.requests)
        with mock.patch.object(self.sender, "send", side_effect=RuntimeError(self.keys["secret"])):
            result = c.post(SESSION, json=self.keys)
        self.assertEqual(result.status_code, 400)
        self.assertNotIn(self.keys["secret"], result.text)
        self.assertFalse(c.get(SESSION).json()["connected"])

    def test_credential_and_ledger_isolation(self):
        c = self.client()
        self.assertEqual(c.get(BASE + "/extensions").status_code, 200)
        self.assertEqual(c.post(BASE + "/account/refresh").status_code, 400)
        self.assertEqual(c.post(BOT + "/start", json={"alloc_pct": "30", "multiplier": "1"}).status_code, 409)
        self.assertEqual(c.post(BOT + "/pause").status_code, 409)
        self.assertEqual(c.post(BOT + "/params", json={"alloc_pct": "20", "multiplier": "1"}).status_code, 409)
        self.assertEqual(c.post(BOT + "/stop", json={"mode": "keep"}).status_code, 409)
        self.assertEqual(c.post(BASE + "/demo/rebalance", json={"dry_run": True}).status_code, 409)
        self.assertIsNone(c.app.state.portfolio_runtime.build_scheduler().tick())
        self.assertFalse(self.sender.requests)
        self.sender.perm = "trade,withdraw"
        self.assertEqual(c.post(SESSION, json=self.keys).status_code, 400)
        self.sender.perm = "read_only,trade"
        result = c.post(SESSION, json=self.keys)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertTrue(result.json()["market_error"])
        self.assertEqual(result.json()["uid_suffix"], "1234")
        self.assertEqual(c.post(SESSION, json=self.keys).status_code, 409)
        self.assertEqual(c.post(BASE + "/account/refresh").status_code, 200)
        self.assertEqual(c.post(BOT + "/start", json={"alloc_pct": "30", "multiplier": "1"}).status_code, 409)
        self.assertTrue(all(req["method"] == "GET" for req in self.sender.requests))
        second = self.client()
        self.assertFalse(second.get(SESSION).json()["connected"])
        self.assertEqual(second.post(BASE + "/account/refresh").status_code, 400)
        original = self.sender.send

        def changed_uid(*args):
            status, raw = original(*args)
            return status, raw.replace(b"99991234", b"88881234")

        with mock.patch.object(self.sender, "send", side_effect=changed_uid):
            self.assertEqual(second.post(SESSION, json=self.keys).status_code, 409)
            self.assertEqual(c.post(BASE + "/account/refresh").status_code, 400)
        self.assertEqual(second.post(SESSION, json=self.keys).status_code, 200)
        self.reader.assert_not_called()
        for value in self.keys.values():
            self.assertNotIn(value, result.text)
            for path in (self.root / "work").rglob("*"):
                if path.is_file():
                    self.assertFalse(value.encode() in path.read_bytes(), str(path))

    def test_null_uid_and_credential_echo_do_not_enter_the_ledger(self):
        c = self.client()
        invalid = {"code": "0", "data": [{"uid": None, "acctLv": "2", "posMode": "net_mode", "perm": "trade"}]}
        with mock.patch.object(self.sender, "send", return_value=(200, json.dumps(invalid).encode())):
            self.assertEqual(c.post(SESSION, json=self.keys).status_code, 400)
        self.assertEqual(c.post(SESSION, json=self.keys).status_code, 200)
        for value in self.keys.values():
            bad = {"code": "50001", "msg": value, "data": [{"sCode": "50001", "sMsg": value}]}
            with mock.patch.object(self.sender, "send", return_value=(400, json.dumps(bad).encode())):
                response = c.post(BASE + "/account/refresh")
                self.assertEqual(response.status_code, 400)
                self.assertNotIn(value, response.text)
        with mock.patch.object(self.sender, "send", return_value=(400, json.dumps(bad).encode())):
            response = c.post(BOT + "/start", json={"alloc_pct": "30", "multiplier": "1"})
            self.assertEqual(response.status_code, 409)
            self.assertNotIn(value, response.text)
            self.assertNotIn(value, c.get(BASE + "/instances").text)
        for path in (self.root / "work").rglob("*"):
            if path.is_file():
                self.assertFalse(any(v.encode() in path.read_bytes() for v in self.keys.values()))

    def test_day_basis_alone_blocks_unbound_account(self):
        c = self.client()
        store = c.app.state.portfolio_runtime.demo_store
        store.get_or_update_risk_state(Decimal("10500"), disaster_daily_loss_pct=Decimal("10"),
                                       hard_daily_loss_pct=Decimal("15"))
        self.assertIsNone(store.kv_get("account_view_v1"))
        self.assertEqual(store.get_history()["orders"], [])
        other = self.client()
        self.assertEqual(other.post(SESSION, json=self.keys).status_code, 409)
        self.assertFalse(self.sender.requests)
        self.assertEqual(Decimal(store.kv_get("day_baseline_equity")), Decimal("10500"))
        self.assertIsNone(store.kv_get("v2_demo_uid_digest"))

    def test_read_only_stop_and_block_trade_routes(self):
        self.sender.perm = "read_only"
        self.sender.positions_contracts["DOGE-USDT-SWAP"] = Decimal(3)
        c = self.client()
        self.assertEqual(c.post(SESSION, json=self.keys).status_code, 200)
        runtime = c.app.state.portfolio_runtime
        instances = runtime.peek_instances()
        rec = instances["core_tsmom_1d"]
        rec.update(state="running", last_qty={"DOGE-USDT-SWAP": "2000"}, pending_run=True)
        save_instances(runtime.demo_store, instances)
        self.assertEqual(c.post(BASE + "/account/refresh").status_code, 200)
        before = c.get(BASE + "/instances").json()["account"]["positions"]
        self.assertTrue(before)
        for prefix in (BASE, "/api/lite"):
            for path in ("demo/flatten", "demo/rebalance", "demo/test-roundtrip", "instances/rebalance",
                         "instances/core_tsmom_1d/start", "instances/core_tsmom_1d/resume",
                         "instances/core_tsmom_1d/stop"):
                r = c.post(prefix + "/" + path, json={"mode": "flatten", "confirm_text": "全平模擬盤"})
                self.assertEqual(r.status_code, 409, path)
        stopped = c.post(BOT + "/stop", json={}).json()["instance"]
        self.assertEqual(stopped["stop_mode"], "keep")
        self.assertFalse(stopped["pending_run"])
        self.assertEqual(stopped["last_qty"], rec["last_qty"])
        self.assertEqual(c.post(BASE + "/account/refresh").status_code, 200)
        self.assertEqual(before, c.get(BASE + "/instances").json()["account"]["positions"])
        self.assertTrue(all(r["method"] == "GET" for r in self.sender.requests))
        self.assertIsNone(c.app.state.portfolio_scheduler)

    def test_memory_broker_only_reads_and_accepts_candle_arrays(self):
        from catos_lite.okx_demo_client import OkxDemoBroker
        from catos_lite.okx_demo_types import DemoBrokerError, DemoCredentials

        broker = OkxDemoBroker(DemoCredentials(**self.keys), sender=self.sender, memory_session=True)
        with self.assertRaisesRegex(DemoBrokerError, "僅可讀取"):
            broker._request("POST", "/api/v5/trade/order")
        self.assertFalse(self.sender.requests)
        with mock.patch.object(self.sender, "send", return_value=(200, b'{"code":"0","data":[["123"]]}')):
            self.assertEqual(broker._request("GET", "/api/v5/market/candles"), [["123"]])

    def test_missing_snapshot_invalidates_previous_view(self):
        c = self.client()
        self.assertEqual(c.post(SESSION, json=self.keys).status_code, 200)
        self.sender.positions_contracts["ETH-USDT-SWAP"] = Decimal(2)
        original = self.sender.send
        for path in ("account/positions", "trade/orders-pending", "trade/orders-algo-pending"):
            for response in (b'{"code":"0","data":null}', b'{"code":"0"}', b'{"code":"0","data":{}}'):
                with self.subTest(path=path, response=response):
                    self.assertEqual(c.post(BASE + "/account/refresh").status_code, 200)
                    self.assertTrue(c.get(BASE + "/instances").json()["account"]["positions"])

                    def broken(method, target, headers, body):
                        if target.split("?")[0] == "/api/v5/" + path:
                            return 200, response
                        return original(method, target, headers, body)

                    with mock.patch.object(self.sender, "send", side_effect=broken):
                        self.assertEqual(c.post(BASE + "/account/refresh").status_code, 400)
                        self.assertIsNone(c.get(BASE + "/instances").json()["account"])
