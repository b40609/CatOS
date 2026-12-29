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
from tests.test_catos_lite_cut2 import FakeOkxDemoSender
from tests.test_release_newcomer_small import _build_complete_archive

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
        self.assertEqual(c.post(BOT + "/start", json={"alloc_pct": "30", "multiplier": "1"}).status_code, 422)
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
        _build_complete_archive(self.root / "market")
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
            self.assertFalse(response.json()["ok"])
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

    def test_flatten_needs_fresh_account_and_preserves_foreign_residual(self):
        from catos_lite.broker import OrderResult
        c = self.client()
        self.assertEqual(c.post(SESSION, json=self.keys).status_code, 200)
        runtime = c.app.state.portfolio_runtime
        iid = "DOGE-USDT-SWAP"
        self.sender.positions_contracts[iid] = Decimal(3)
        runtime.demo_store.record_order(OrderResult("own_doge", iid, "buy", "market", Decimal(2000),
                                                    Decimal(2000), Decimal("0.1"), Decimal(0), "FILLED"))
        original = self.sender.send
        observations = []

        def missing_once(method, target, headers, body):
            if target.split("?")[0] == "/api/v5/account/positions":
                observations.append(self.sender.positions_contracts[iid])
                if len(observations) == 2:
                    return 200, b'{"code":"0","data":[]}'
            return original(method, target, headers, body)

        def flatten():
            return c.post(BASE + "/demo/flatten", json={"confirm_text": "全平模擬盤"}).json()["flatten"]

        with mock.patch.object(self.sender, "send", side_effect=missing_once):
            result = flatten()
        self.assertEqual(observations[:3], [3, 1, 1])
        self.assertFalse(result["ok"])
        self.assertEqual(Decimal(result["skipped_foreign_positions"][iid]), 1000)
        self.assertEqual(Decimal(result["unverified_positions"][iid]), 1000)
        self.assertEqual(self.sender.positions_contracts[iid], 1)
        self.sender.positions_contracts.clear()
        with mock.patch.object(runtime, "refresh_account", side_effect=OSError):
            result = flatten()
        self.assertFalse(result["ok"])
        self.assertFalse(result["account_verified"])
        view = {"snapshot_complete": True, "positions": [{"inst_id": "ETH-USDT-SWAP", "qty": "1"}],
                "spot": [], "pending_orders": [], "algo_orders": []}
        with mock.patch.object(runtime, "refresh_account", return_value=view):
            result = flatten()
        self.assertFalse(result["ok"])
        self.assertEqual(result["unverified_positions"], {"ETH-USDT-SWAP": "1"})
        for override in ({"snapshot_complete": False}, {"stale_snapshot_discarded": True}):
            with mock.patch.object(runtime, "refresh_account", return_value={**view, "positions": [], **override}):
                result = flatten()
            self.assertFalse(result["ok"])
            self.assertFalse(result["account_verified"])

    def test_fresh_install_stop_keep_then_flatten(self):
        _build_complete_archive(self.root / "market")
        c = self.client()
        result = c.post(SESSION, json=self.keys)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertIsNone(result.json()["market_error"])
        self.assertEqual(c.post(BASE + "/account/refresh").status_code, 200)
        start = c.post(BOT + "/start", json={"alloc_pct": "30", "multiplier": "1"})
        self.assertTrue(start.json().get("ok"), start.text[:600])
        before = dict(self.sender.positions_contracts)
        self.assertTrue(any(before.values()))
        self.assertTrue(c.get(BASE + "/instances").json()["account"]["positions"])
        c = self.client()
        self.assertEqual(c.post(BOT + "/stop", json={"mode": "flatten"}).status_code, 409)
        self.assertTrue(c.post(BOT + "/stop", json={}).json()["ok"])
        self.assertEqual(c.post(SESSION, json=self.keys).status_code, 200)
        self.assertEqual(before, self.sender.positions_contracts)
        self.assertEqual(c.post(BASE + "/demo/flatten", json={"confirm_text": ""}).status_code, 400)
        result = c.post(BASE + "/demo/flatten", json={"confirm_text": "全平模擬盤"})
        self.assertTrue(result.json()["flatten"]["ok"], result.text[:600])
        self.assertFalse(any(self.sender.positions_contracts.values()))
        self.assertFalse(c.get(BASE + "/instances").json()["account"]["positions"])
        self.assertTrue(all(req["headers"]["x-simulated-trading"] == "1" for req in self.sender.requests))
        self.assertNotIn(self.keys["api_key"], json.dumps(c.get(BASE + "/instances").json()))
