"""Negative controls for the soak oracle. No production services or credentials."""
import json
import unittest
from decimal import Decimal as D
from unittest.mock import patch

from catos.demo_sync import ORDER
from catos.okx_demo import TAG
from tests.demo_soak import audit, reduce_actions
from tests.soak_exchange import HOST, LocalWire, Market, serve


class OracleTests(unittest.TestCase):
    def setUp(self):
        self.ex = Market()
        self.ex.db = None
        self.sym = "BTC-USDT-SWAP"
        self.p = dict(clOrdId="1" * 32, instId=self.sym, tdMode="cross", ordType="market",
                      posSide="net", side="buy", sz="4", tag=TAG, reduceOnly=False)
        self.book = dict(pending=dict(payload=self.p), orders=[], fills={})
        self.enterContext(patch("tests.soak_exchange.read_book", return_value=self.book))
        self.view = dict(checks=[dict(cid=self.p["clOrdId"])], rows=[], exits=[], closing=False)

    def test_pending_gap_is_not_a_booked_loss(self):
        self.ex.submit(self.p)
        result = audit(self.ex, self.book, self.view, False)
        self.assertEqual(result["problems"], [])
        self.assertEqual(result["position_gap"], {self.sym: "-4"})
        self.assertEqual(result["fee_gap"], "0.01")
        self.view.update(checks=[], exits=[dict(sym=self.sym, reason="已核實空倉")])
        self.assertEqual(audit(self.ex, self.book, self.view, True)["problems"],
                         ["false_flat", "false_flat_symbol", "hidden_ticket"])
        self.book.update(orders=[self.book["pending"]], pending=None,
                         fills={self.sym + "/1": dict(self.ex.fills[0], fee="0", fillSz="3")})
        self.assertEqual(audit(self.ex, self.book, self.view, False)["problems"],
                         ["false_flat_symbol", "fee", "fill_evidence", "position"])

    def test_reposting_with_a_new_id_while_frozen(self):
        self.ex.prepare(dict(fault="refused_fill"))
        self.ex.submit(self.p)
        self.ex.submit(dict(self.p, clOrdId="2" * 32))
        for name in ("duplicate_intent", "unsettled_post", "frozen_post"):
            self.assertIn(name, self.ex.violations)
        self.assertEqual(len(self.ex.orders), 1)

    def test_late_fill_stays_hidden_until_evidence_is_released(self):
        self.ex.prepare(dict(fault="refused_late"))
        _, response = self.ex.submit(self.p)
        self.assertEqual(json.loads(response)["data"][0]["sCode"], "51121")
        self.assertFalse(self.ex.fills)
        self.ex.prepare(dict(action="restart"))
        self.assertEqual(self.ex.pos[self.sym], 4)
        self.assertEqual(self.ex.route("/positions", {}, None), [])
        self.ex.prepare(dict(release=True))
        self.assertEqual(self.ex.route("/positions", {}, None)[0]["pos"], "4")
        self.assertEqual(len(self.ex.fills), 1)

    def test_repeated_delta_after_settlement_is_not_a_new_intent(self):
        self.ex.submit(self.p)
        again = dict(self.p, clOrdId="2" * 32)
        self.book.update(orders=[self.book["pending"]], pending=dict(payload=again),
                         legs={"strategy": {self.sym: "0.04"}}, closing=False)
        self.ex.submit(again)
        self.assertEqual(self.ex.violations, ["duplicate_intent"])
        self.assertEqual(self.ex.pos[self.sym], 4)

    def test_wire_timeout_and_late_ack_do_not_duplicate(self):
        endpoint = self.enterContext(serve(self.ex))
        wire = LocalWire(*endpoint)
        self.addCleanup(wire.http.close)
        self.assertEqual(wire.http.host, HOST)
        headers = {"x-simulated-trading": "1"}
        self.ex.prepare(dict(fault="timeout"))
        wire.timeout_post = True
        with self.assertRaises(TimeoutError):
            wire.send("POST", ORDER, headers, json.dumps(self.p).encode())
        status, data = wire.send("GET", ORDER + "?clOrdId=" + self.p["clOrdId"], headers, b"")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)["data"][0]["accFillSz"], "4")
        self.assertEqual(self.ex.pos, {self.sym: D(4)})

    def test_hidden_order_is_contract_specific(self):
        self.ex.prepare(dict(fault="refused"))
        self.ex.submit(self.p)
        other = dict(self.p, instId="ETH-USDT-SWAP", clOrdId="2" * 32)
        self.book.update(pending=dict(payload=other))
        self.ex.submit(other)
        for p, code in ((self.p, "51603"), (other, "0")):
            target = ORDER + "?instId=" + p["instId"] + "&clOrdId=" + p["clOrdId"]
            _, data = self.ex.send("GET", target, {"x-simulated-trading": "1"}, b"")
            self.assertEqual(json.loads(data)["code"], code)

    def test_minimal_replay_keeps_required_steps(self):
        actions = ["connect", "preview", "open", "wait", "restart", "refresh", "flatten"]
        result = reduce_actions(actions, lambda trial: {"open", "restart"} <= set(trial))
        self.assertEqual(result, ["connect", "open", "restart", "flatten"])
