"""Real Demo client/adapter with a local OKX REST double, no user files or network."""
import asyncio
import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs

from catos.demo_trial import FILLS, ORDER, Switch, TrialClient
from catos.okx_demo import DEFAULT_INST, TAG, Credentials, DemoError, HttpsSender
from catos.okx_demo_exchange import OkxDemoExchange
from catos_lite.okx_demo_types import DirectHttpsSender
from tests import test_demo_bot as bots


class Exchange(bots.FakeOkx):
    def __init__(self):
        super().__init__(bots.Clock(bots.BASE + 1000), start_index=3)
        self.requests = []
        self.live = False
        self.reject_row = None
        self.blank_pos = False
        self.hide_fills = False
        self.foreign = []
        self.wrong_order = False
        self.blank_equity = False

    def send(self, method, target, headers, body):
        assert headers["x-simulated-trading"] == "1"
        path, _, query = target.partition("?")
        self.requests.append((method, path))
        if self.live:
            return 401, b'{"code":"50101","data":[]}'
        q = {k: v[0] for k, v in parse_qs(query).items()}

        def ok(rows):
            return 200, json.dumps({"code": "0", "data": rows}).encode()

        if path == ORDER and method == "POST":
            if self.reject_row:
                return 200, json.dumps({"code": "1", "data": [self.reject_row]}).encode()
            self.clock.ms += 1  # distinct close and reopen execution times
            response = super().send(method, target, headers, body)
            p = json.loads(body)
            order = self.orders[p["clOrdId"]]
            order.update(p, reduceOnly=str(p["reduceOnly"]).lower())
            self.fills[order["ordId"]][0].update(instId=p["instId"], clOrdId=p["clOrdId"],
                                                 side=p["side"], feeCcy="USDT", fillTime=str(self.clock.ms))
            return response
        if path == ORDER and self.wrong_order:
            return ok([dict(next(iter(self.orders.values())), ordId="909")])
        if path == FILLS:
            if self.hide_fills:
                return ok([])
            if "ordId" in q:
                return ok(self.fills[q["ordId"]])
            return ok(self.foreign + [f for rows in self.fills.values() for f in rows])
        if path.endswith("orders-pending") and self.foreign:
            return ok(self.foreign)
        if path.endswith("/mark-price"):
            return ok([dict(markPx=str(self.mark()), instId=DEFAULT_INST)])
        if path.endswith("/positions"):
            if self.blank_pos:
                return ok([dict(instId=DEFAULT_INST, pos="")])
            return ok([dict(instId=DEFAULT_INST, pos=str(self.position), posSide="net", mgnMode="cross",
                            avgPx="100")] if self.position else [])
        if path.endswith("/balance") and self.blank_equity:
            return ok([{"details": [{"ccy": "USDT", "eq": ""}]}])
        return super().send(method, target, headers, body)


def make_client(root, exchange):
    return TrialClient(Credentials("test", "only", "fake"), root=root, sender=exchange,
                       clock_ms=exchange.clock, sleep=lambda _: None, monotonic=lambda: 0,
                       kill_path=root / "kill.jsonl")


class TrialTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.exchange = Exchange()
        self.switch = Switch(self.root)
        self.switch.change(False, "initial")
        self.client = make_client(self.root, self.exchange)
        self.payload = dict(instId=DEFAULT_INST, clOrdId="test1", tdMode="cross", side="buy", tag=TAG,
                            posSide="net", ordType="market", sz="1", reduceOnly=False)

    def open(self):
        self.client.account_config()
        self.client.submit_supervisor_payload(self.payload)
        return self.exchange.fills["4000"][0]

    def query(self):
        return self.client.order_by_client_id(DEFAULT_INST, "test1")

    def test_01_delayed_fill_and_not_found_stay_unknown(self):
        self.open()
        self.exchange.hide_fills = True
        for _ in range(2):
            with self.assertRaises(DemoError):
                self.query()
        self.client = make_client(self.root, self.exchange)
        self.client.account_config()
        self.exchange.hide_orders = True
        with self.assertRaises(DemoError):
            self.query()
        self.exchange.hide_fills = self.exchange.hide_orders = False
        self.assertEqual(self.query()["acc_fill_sz"], 1)
        self.assertEqual(len(self.exchange.posts), 1)

    def test_02_no_spot_rebate_inventory_and_signed_fee(self):
        self.client.account_config()
        with self.assertRaises(DemoError):
            self.client.submit_supervisor_payload(dict(self.payload, instId="BTC-USDT"))
        self.assertFalse(self.exchange.posts)
        self.open()["fee"] = "0.0000999"
        self.assertEqual(self.client.snapshot()["fills"][0]["fee"], "0.0000999 USDT")

    def test_03_empty_fee_unknown_never_zero(self):
        fill = self.open()
        self.assertIsNotNone(self.client.snapshot()["fills"][0]["fee"])
        fill["fee"] = ""
        self.assertIsNone(self.client.snapshot()["fills"][0]["fee"])
        with self.assertRaises(DemoError):
            self.query()

    def test_04_old_doubled_fees_ignored(self):
        old = self.root / "lite_demo.sqlite3"
        old.write_bytes(b"old incorrect fees 0.20")
        fill = self.open()
        fill["fee"] = "-0.10"
        for _ in range(2):
            self.assertEqual(self.client.snapshot()["fills"][0]["fee"], "-0.10 USDT")
        self.assertEqual(old.read_bytes(), b"old incorrect fees 0.20")

    def test_05_pin_order_through_retries(self):
        fill = self.open()
        self.exchange.wrong_order = True
        for _ in range(2):
            with self.assertRaises(DemoError):
                self.query()
        self.exchange.wrong_order = False
        fill["ordId"] = "909"
        with self.assertRaises(DemoError):
            self.query()
        self.assertEqual(self.client._ticket()["ordId"], "4000")

    def test_06_reused_client_id_never_cancels_manual_order(self):
        self.open()
        self.query()
        self.exchange.foreign = [dict(instId="DOGE-USDT-SWAP", clOrdId="test1", ordId="88")]
        with self.assertRaises(DemoError):
            self.client.manual(False)
        self.assertEqual([p for m, p in self.exchange.requests if m == "POST"], [ORDER])

    def test_07_spot_shrink_not_a_supported_order(self):
        self.client.account_config()
        for spot in ("BTC-USDT", "DOGE-USDT"):
            with self.assertRaises(DemoError):
                self.client.submit_supervisor_payload(dict(self.payload, instId=spot, sz="0.8"))
        self.assertFalse(self.exchange.posts)
        self.assertEqual(len(self.client.manual(True)), 2)

    def test_08_legacy_canceled_order_does_not_block_new_account(self):
        path = self.root / "lite_demo.sqlite3"
        path.write_bytes(b"zero-fill canceled")
        self.assertEqual(len(self.client.manual(True)), 2)
        self.assertEqual(path.read_bytes(), b"zero-fill canceled")

    def test_09_zero_canceled_with_unidentified_fill_unsettled(self):
        self.open()["clOrdId"] = ""
        self.exchange.orders["test1"].update(state="canceled", accFillSz="0")
        with self.assertRaises(DemoError):
            self.query()
        self.assertTrue(self.client._ticket()["pending"])

    def test_10_malformed_or_foreign_reject_unknown(self):
        self.client.account_config()
        adapter = OkxDemoExchange(self.client, "demo", DEFAULT_INST)
        for cid, code in (("X", "51008"), ("test1", "51abc")):
            self.exchange.reject_row = dict(clOrdId=cid, sCode=code)
            with self.assertRaises(OSError):
                asyncio.run(adapter.submit(self.payload))
            self.assertTrue(self.client._ticket()["pending"])
            with self.assertRaises(OSError):
                asyncio.run(adapter.query("test1"))
            self.exchange.uid = "second"
            self.client = make_client(self.root, self.exchange)
            self.client.account_config()
            adapter = OkxDemoExchange(self.client, "demo", DEFAULT_INST)

    def test_check_only_two_reads_live_key_refused(self):
        self.client.snapshot(check=True)
        self.assertEqual(self.exchange.requests, [("GET", "/api/v5/account/balance"),
                                                  ("GET", "/api/v5/account/positions")])
        self.exchange.live = True
        with self.assertRaisesRegex(DemoError, "50101"):
            self.client.snapshot(check=True)
        with self.assertRaisesRegex(DemoError, "50101"):
            self.client.manual(True)
        self.assertTrue(all(m == "GET" for m, _ in self.exchange.requests))

    def test_unknown_balance_position(self):
        for field in ("blank_pos", "blank_equity"):
            setattr(self.exchange, field, True)
            with self.assertRaises(DemoError):
                self.client.snapshot(check=True)
            setattr(self.exchange, field, False)

    def test_restart_stop_stale_resume_and_old_bot(self):
        first = self.switch.change(True)
        self.assertTrue(make_client(self.root, self.exchange).stopped())
        newer = Switch(self.root).change(True)
        with self.assertRaises(DemoError):
            self.switch.change(False, first["version"])
        self.switch.change(False, newer["version"])
        with self.assertRaises(DemoError):
            self.open()
        self.assertFalse(self.exchange.posts)

    def test_manual_position_never_adopted(self):
        self.exchange.position = Decimal("1")
        for trial in (True, False):
            with self.assertRaises(DemoError):
                self.client.manual(trial)
        self.assertFalse(self.exchange.posts)

    def test_timeout_after_accepted_lookup_only(self):
        original = self.exchange.send
        def send(method, target, headers, body):
            result = original(method, target, headers, body)
            if method == "POST":
                return 400, b'{"code":"50004","data":[]}'
            return result
        with patch.object(self.exchange, "send", send):
            self.assertEqual(self.client.manual(True), ["4000", "4001"])
        self.assertEqual([p["reduceOnly"] for p in self.exchange.posts], [False, True])
        self.assertEqual(self.exchange.position, 0)

    def test_bound_rejection_releases_only_this_order(self):
        self.exchange.reject_row = dict(clOrdId="test1", sCode="51008", tag=TAG, ordId="")
        with self.assertRaises(DemoError):
            self.open()
        self.assertFalse(self.client._ticket()["pending"])
        self.exchange.reject_row = None
        self.assertEqual(len(self.client.manual(True)), 2)

    def test_partial_close_only_remaining_size(self):
        self.open()
        self.exchange.partial_fill = "0.4"
        with self.assertRaises(DemoError):
            self.client.manual(False)
        self.assertEqual(self.exchange.position, Decimal("0.6"))
        self.assertEqual(make_client(self.root, self.exchange).manual(False), ["4002"])
        self.assertEqual(self.exchange.position, 0)
        self.assertEqual(self.exchange.posts[-1]["sz"], "0.6")

    def test_trial_persists_day_basis_and_loss_latch(self):
        self.client.manual(True)
        self.exchange.equity = Decimal("4000")
        with self.assertRaises(DemoError):
            make_client(self.root, self.exchange).manual(True)
        self.assertTrue(self.client.guard.load()["soft_latched"])
        self.assertEqual(len(self.exchange.posts), 2)

    def test_same_timestamp_foreign_fill_blocks_close(self):
        item = self.open()
        self.exchange.fills["900"] = [dict(item, ordId="900", tradeId="foreign")]
        with self.assertRaises(DemoError):
            self.client.manual(False)
        self.assertEqual(len(self.exchange.posts), 1)

    def test_stop_during_final_checks_prevents_submission(self):
        def stopping():
            self.switch.change(True)
            return []
        with patch.object(self.client, "pending_algos", stopping), self.assertRaises(DemoError):
            self.open()
        self.assertEqual(self.exchange.posts, [])

    def test_only_own_stop_removed_after_flat(self):
        self.open()
        self.query()
        payload = dict(instId=DEFAULT_INST, tdMode="cross", posSide="net", tag=TAG, algoClOrdId="mine",
                       requestId="test", closeFraction="1", reduceOnly=True, ordType="conditional",
                       side="sell", slOrdPx="-1", slTriggerPx="80", slTriggerPxType="mark")
        self.client.place_protection(payload)
        algo = self.exchange.algos["mine"]
        original = algo["algoId"]
        algo["algoId"] = "885"
        with self.assertRaises(DemoError):
            self.client.manual(False)
        self.assertEqual(len(self.exchange.algo_posts), 1)
        self.assertEqual(self.exchange.position, 1)
        algo["algoId"] = original
        self.assertEqual(make_client(self.root, self.exchange).manual(False), ["4001"])
        self.assertEqual(algo["state"], "canceled")
        self.assertEqual(self.exchange.position, 0)

    def test_wrong_conditional_order_never_canceled(self):
        self.client.account_config()
        self.exchange.algos["mine"] = dict(instId=DEFAULT_INST, algoClOrdId="manual", tag="", algoId="885",
                                            ordType="conditional", state="live")
        adapter = OkxDemoExchange(self.client, "demo", DEFAULT_INST)
        payload = dict(instId=DEFAULT_INST, tdMode="cross", posSide="net", tag=TAG, algoClOrdId="mine",
                       requestId="test", closeFraction="1", reduceOnly=True)
        with self.assertRaises(OSError):
            asyncio.run(adapter.protection("algo_cancel", payload))
        self.assertEqual(self.exchange.algo_posts, [])

    def test_http_confirmation_consumed_once(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from catos.demo_bot_view import mount_demo_bot
        app = FastAPI()
        mount_demo_bot(app, root=self.root / "runs", accounts_dir=self.root,
                       client_factory=lambda: (make_client(self.root, self.exchange), "test"))
        api = "/api/workspace/demo-trial"
        with TestClient(app, base_url="http://127.0.0.1:19873") as http:
            response = http.get(api)
            headers = {k: response.headers[k] for k in ("X-CatOS-Build", "X-CatOS-Instance")}
            state = response.json()
            body = dict(version=state["version"], permit=state["permit"], confirm="最小單試單")
            self.assertEqual(http.post(api + "/trial", headers=headers, json=body).status_code, 200)
            self.assertEqual(http.post(api + "/trial", headers=headers, json=body).status_code, 409)
            self.assertEqual(len(self.exchange.posts), 2)

    def test_workspace_paper_mount_never_opens_legacy_db(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from catos_lite.api import mount_portfolio_routes
        legacy = self.root / "lite_demo.sqlite3"
        legacy.write_bytes(b"old journal")
        app = FastAPI()
        mount_portfolio_routes(app, work_dir=self.root, project_root=self.root, data_dir=self.root,
                               paper_only=True, demo_credentials_path=self.root / "absent")
        with TestClient(app, base_url="http://127.0.0.1:19875") as http:
            for prefix in ("/api/portfolio", "/api/lite"):
                self.assertEqual(http.get(prefix + "/health").status_code, 200)
                for route in ("demo/flatten", "demo/rebalance", "demo/test-roundtrip", "instances/rebalance",
                              "instances/core_tsmom_1d/start", "account/refresh"):
                    self.assertEqual(http.post(prefix + "/" + route, json={}).status_code, 404)
        self.assertEqual(legacy.read_bytes(), b"old journal")

    def test_legacy_egress_rejected_before_tls(self):
        with patch("http.client.HTTPSConnection") as tls:
            for cls in (HttpsSender, DirectHttpsSender):
                for path in ("order", "cancel-order", "order-algo", "amend-algos", "cancel-algos", "set-leverage"):
                    with self.assertRaisesRegex(Exception, "單策略"):
                        cls().send("POST", "/api/v5/trade/" + path, {}, b"")
            tls.assert_not_called()


class BotFlowTests(unittest.TestCase):
    def test_approved_donchian_enters_reverses_and_flattens(self):
        fixture = bots.DemoBotTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        exchange = Exchange()
        root = fixture.root / "accounts"
        Switch(root).change(False, "initial")
        client = make_client(root, exchange)
        client.kill_path = fixture.root / "kill.jsonl"
        def after_sleep(now):
            if now > exchange.bar_time(6) + 10000 and not client.stopped():
                client.switch.change(True)
        bot = fixture.make_bot(exchange, exchange.clock, on_sleep=after_sleep)
        bot.client = client
        status = fixture.run_bot(bot)
        self.assertEqual(status["stop_reason"], "operator_stop", status)
        self.assertEqual([p["side"] for p in exchange.posts], ["buy", "sell", "sell"])
        self.assertEqual(make_client(root, exchange).manual(False), ["4003"])
        self.assertEqual(exchange.position, 0)
