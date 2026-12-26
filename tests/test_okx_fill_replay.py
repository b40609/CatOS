"""Reconcile immutable exchange fills against the portfolio ledger, including replay after a lost page."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal as D
import json
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from catos_lite.broker import OrderResult
from catos_lite.config import LitePortfolioConfig
from catos_lite.okx_demo_broker import (
    DemoBrokerError,
    DemoCredentials,
    DemoExecutionStore,
    OkxDemoBroker,
    reconcile_unresolved_demo_orders,
    flatten_demo_account,
    preflight_demo_account,
)
from tests.test_catos_lite_cut2 import FakeOkxDemoSender

BTC = "BTC-USDT-SWAP"


def fill(n, cid="case", side="buy"):
    return dict(
        instId=BTC,
        ordId="47",
        clOrdId=cid,
        tradeId=str(n),
        billId=str(1000 + n),
        side=side,
        fillSz="1",
        fillPx="60000",
        fee="-0.015",
        feeCcy="USDT",
        ts="1797600000000",
    )


class Pages(FakeOkxDemoSender):
    def __init__(self):
        super().__init__()
        self.pages = {}
        self.after = []
        self.miss = None
        self.omit_once = False
        self.positions = []

    def send(self, method, target, headers, body):
        url = urlsplit(target)
        if url.path == "/api/v5/account/positions":
            rows = self.positions
        elif url.path == "/api/v5/trade/fills":
            cursor = parse_qs(url.query).get("after", [""])[0]
            self.after.append(cursor)
            if cursor == self.miss:
                raise ConnectionResetError("lost page")
            rows = self.pages[cursor]
            if self.omit_once:
                self.omit_once = False
                rows = rows[1:]
        else:
            return super().send(method, target, headers, body)
        return 200, json.dumps(dict(code="0", msg="", data=rows)).encode()


def client(sender):
    return OkxDemoBroker(DemoCredentials("K1", "S1", "P1"), sender=sender, sleep=lambda _: None)


class FillReplayTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.exchange = Pages()
        self.broker = client(self.exchange)

    def confirm(self, qty="0.02", age=800):
        return self.broker.confirm_order_from_fills(
            inst_id=BTC, cl_ord_id="case", side="buy", order_type="market", requested_qty=D(qty), age_s=age
        )

    def spot(self, n=1, **kw):
        return {**dict(fill(n), instId="BTC-USDT", fillSz="1", fee="-.001", feeCcy="BTC"), **kw}

    def test_review_delayed_fill_after_two_short_reads_and_restart(self):
        store = DemoExecutionStore(self.root)
        store.register_order_intent("case", "BTC-USDT", "buy", "market", D(2))
        with store._connect() as db:
            db.execute("UPDATE demo_orders SET ts_utc='2026-01-01T00:00:00Z'")
        self.exchange.pages = {"": [self.spot()]}
        for _ in range(2):
            self.assertTrue(reconcile_unresolved_demo_orders(self.broker, store))
            self.assertEqual(store.get_owned_positions_qty(), {"BTC-USDT": D(".999")})
            self.assertEqual(D(store.get_history()["total_fees_usdt"]), D(60))
        store = DemoExecutionStore(self.root)
        self.exchange.pages[""].append(self.spot(2))
        self.assertFalse(reconcile_unresolved_demo_orders(client(self.exchange), store))
        self.assertEqual(store.get_owned_positions_qty(), {"BTC-USDT": D("1.998")})
        self.assertEqual(D(store.get_history()["total_fees_usdt"]), D(120))

    def test_review_spot_rebate_once(self):
        store = DemoExecutionStore(self.root)
        iid = "BTC-USDT"
        store.record_order(OrderResult("buy", iid, "buy", "market", D(1), D(1), D(60000), D(0), "FILLED"))
        rebate = self.spot(side="sell", fee=".0000999")
        self.exchange.pages = {"": [rebate, rebate]}
        self.exchange.orders_by_cl["case"] = dict(
            rebate, accFillSz="1", avgPx="60000", state="filled", fee="0", feeCcy="USDT",
            rebate=".0000999", rebateCcy="BTC",
        )
        result = self.broker.get_order(inst_id=iid, cl_ord_id="case")
        store.record_order(result)
        self.assertEqual(store.get_owned_positions_qty(), {iid: D(".0000999")})
        self.assertEqual(result.fee_usdt, D("-5.994"))

    def test_review_unknown_residual_blocks_flatten(self):
        self.exchange.spot_balances["BTC"] = D(".0000999")
        self.assertFalse(flatten_demo_account(self.broker, DemoExecutionStore(self.root))["ok"])
        self.assertFalse(any(r["method"] == "POST" for r in self.exchange.requests))

    def test_review_cancel_blank_fee(self):
        store = DemoExecutionStore(self.root)
        iid = "BTC-USDT"
        self.exchange.pages = {"": [self.spot()]}
        row = dict(self.spot(), accFillSz="1", avgPx="60000", state="partially_filled")
        self.exchange.orders_by_cl["case"] = row
        store.record_order(self.broker.get_order(inst_id=iid, cl_ord_id="case"))
        row.update(state="canceled", fee="", feeCcy="")
        store.record_order(self.broker.get_order(inst_id=iid, cl_ord_id="case"))
        self.assertEqual(D(store.get_history()["total_fees_usdt"]), D(60))
        self.assertEqual(store.get_owned_positions_qty(), {iid: D(".999")})

    def test_zero_cancel_cannot_hide_a_visible_trade(self):
        store = DemoExecutionStore(self.root)
        store.register_order_intent("case", BTC, "buy", "post_only", D(".02"))
        self.exchange.orders_by_cl["case"] = dict(fill(1), state="canceled", accFillSz="0")
        self.exchange.pages = {"": [fill(1)]}
        self.assertTrue(reconcile_unresolved_demo_orders(self.broker, store))
        self.assertEqual(store.get_owned_positions_qty(), {BTC: D(".01")})
        self.exchange.orders_by_cl["case"]["accFillSz"] = "1"
        self.assertFalse(reconcile_unresolved_demo_orders(self.broker, store))
        self.assertEqual(D(store.get_history()["total_fees_usdt"]), D(".015"))

    def test_review_foreign_response(self):
        row = dict(fill(1), accFillSz="1", avgPx="60000", state="filled")
        self.exchange.orders_by_cl["case"] = row
        with patch.object(self.broker, "_request", return_value=[row]):
            with self.assertRaisesRegex(DemoBrokerError, "身分"):
                self.broker.get_order(inst_id="BTC-USDT", cl_ord_id="case")

    def test_review_legacy_roundtrip_blocks_even_when_flat(self):
        store = DemoExecutionStore(self.root)
        with store._connect() as db:
            for side in ("buy", "sell"):
                db.execute("INSERT INTO demo_orders VALUES (?, '2026-01-01T00:00:00Z', ?, ?, 'market', "
                           "'1', '1', '60000', '120', 'FILLED', 'confirmed_by_fills', '', '')", (side, BTC, side))
        before = store.get_orders_since("")
        store = DemoExecutionStore(self.root)
        check = preflight_demo_account(self.broker, LitePortfolioConfig(), store=store,
                                       main_bot_accounts_dir=self.root / "isolated")
        self.assertFalse(check["ready_to_trade"])
        self.assertIn("舊帳", str(check["blockers"]))
        self.assertIn("舊帳", store.get_history()["legacy_warning"])
        with self.assertRaises(DemoBrokerError):
            store.register_order_intent("new", BTC, "buy", "market", D(1))
        self.assertEqual(before, store.get_orders_since(""))

    def test_replay_must_include_previous_trade_and_its_fee(self):
        store = DemoExecutionStore(self.root)
        store.register_order_intent("case", BTC, "buy", "market", D(".02"))
        self.exchange.pages = {"": [fill(1)]}
        self.assertTrue(reconcile_unresolved_demo_orders(self.broker, store))
        for bad in ([fill(2), fill(3)], [dict(fill(1), fee="0"), fill(2)]):
            self.exchange.pages = {"": bad}
            store = DemoExecutionStore(self.root)
            self.assertTrue(reconcile_unresolved_demo_orders(self.broker, store))
            self.assertEqual(store.get_owned_positions_qty(), {BTC: D(".01")})
            self.assertEqual(D(store.get_history()["total_fees_usdt"]), D(".015"))
        self.exchange.pages = {"": [fill(1), fill(2)]}
        self.assertFalse(reconcile_unresolved_demo_orders(self.broker, store))

    def test_bound_broker_cannot_open_while_previous_order_is_unknown(self):
        store = DemoExecutionStore(self.root)
        store.register_order_intent("case", BTC, "buy", "market", D(".01"))
        self.broker.bind_store(store)
        with self.assertRaisesRegex(DemoBrokerError, "未確認"):
            self.broker.place_market(inst_id=BTC, side="buy", qty=D(".01"), cl_ord_id="second")
        self.assertFalse(any(r["method"] == "POST" for r in self.exchange.requests))

    def test_partial_market_then_failed_lookup_keeps_confirmed_trade(self):
        store = DemoExecutionStore(self.root)
        self.broker.bind_store(store)
        self.exchange.pages = {"": [fill(1)]}
        partial = self.confirm()
        with patch.object(self.broker, "_query_order_result", side_effect=[partial, DemoBrokerError("offline")]):
            result = self.broker.place_market(inst_id=BTC, side="buy", qty=D(".02"), cl_ord_id="case")
        self.assertEqual((result.state, result.filled_qty, result.fee_usdt), ("UNKNOWN", D(".01"), D(".015")))
        self.assertEqual(store.get_owned_positions_qty(), {BTC: D(".01")})

    def test_duplicate_client_id_rejected_before_second_post(self):
        sender = FakeOkxDemoSender()
        broker = client(sender)
        store = DemoExecutionStore(self.root)
        broker.bind_store(store)
        order = dict(inst_id=BTC, side="buy", qty=D(".01"), cl_ord_id="again")
        self.assertEqual(broker.place_market(**order).state, "FILLED")
        with self.assertRaisesRegex(DemoBrokerError, "clOrdId"):
            broker.place_market(**order)
        self.assertEqual(len([r for r in sender.requests if r["target"] == "/api/v5/trade/order"]), 1)
        self.assertEqual(store.get_owned_positions_qty(), {BTC: D(".01")})

    def test_fake_okx_status_paging_and_client_id_lifetime(self):
        sender = FakeOkxDemoSender()
        order = dict(instId=BTC, side="buy", sz="1", clOrdId="same", ordType="post_only")

        def request(path, payload=None):
            status, data = sender.send("POST" if payload else "GET", "/api/v5/trade/" + path,
                                       {"x-simulated-trading": "1"}, json.dumps(payload).encode() if payload else b"")
            return status, json.loads(data)

        status, missing = request("order?instId=BTC-USDT-SWAP&clOrdId=same")
        self.assertEqual((status, missing["code"]), (200, "51603"))
        sender.post_only_50004_unrecorded = True
        status, timeout = request("order", order)
        self.assertEqual((status, timeout["code"]), (400, "50004"))
        sender.post_only_50004_unrecorded = False
        sender.stuck_live_after_cancel = True
        request("order", order)
        self.assertEqual(request("order", order)[1]["data"][0]["sCode"], "51016")
        sender.orders_by_cl["same"]["state"] = "canceled"
        sender.stuck_live_after_cancel = False
        ids = [request("order", order)[1]["data"][0]["ordId"] for _ in range(2)]
        self.assertNotEqual(*ids)
        self.assertEqual(request("order?instId=BTC-USDT-SWAP&clOrdId=same")[1]["data"][0]["ordId"], ids[-1])
        (recent,) = request("fills?instType=SWAP&limit=1")[1]["data"]
        (old,) = request("fills?instType=SWAP&after=" + recent["billId"])[1]["data"]
        self.assertEqual([old["ordId"], recent["ordId"]], ids)
        self.assertEqual(request("fills?instType=SWAP&before=" + old["billId"])[1]["data"], [recent])

    def test_conflicting_or_unidentifiable_or_excess_fills_stay_unresolved(self):
        for row in (
            dict(fill(1), fee="-1"),
            dict(fill(1), fillPx="60100"),
            dict(fill(1), fillSz="2"),
            dict(fill(2), side="sell"),
            dict(fill(2), ordId="48"),
            dict(fill(2), tradeId=""),
            dict(fill(2), tradeId=None),
            dict(fill(2), fillSz="2"),
            dict(fill(2), fee=""),
        ):
            with self.subTest(row=row):
                self.exchange.pages = {"": [fill(1), row]}
                self.assertIsNone(self.confirm())

    def test_same_price_size_and_millisecond_distinct_trades_and_foreign_rows(self):
        self.exchange.pages = {
            "": [fill(1), fill(2), fill(1), fill(3, "foreign"), dict(fill(4), instId="ETH-USDT-SWAP")]
        }
        r = self.confirm()
        self.assertEqual((r.state, r.filled_qty, r.fee_usdt), ("FILLED", D(".02"), D(".03")))

    def test_missing_cursor_and_stuck_cursor_never_close_partial(self):
        with patch("catos_lite.okx_demo_client.FILLS_PAGE_LIMIT", 3):
            self.exchange.pages = {"": [fill(3)] * 3, "1003": [fill(3)] * 3}
            self.assertIsNone(self.confirm())
            self.exchange.pages = {"": [dict(fill(3), billId="")] * 3}
            self.assertIsNone(self.confirm())

    def test_empty_middle_page_must_not_retire_order(self):
        with patch("catos_lite.okx_demo_client.FILLS_PAGE_LIMIT", 3):
            self.exchange.pages = {"": [fill(3)] * 3, "1003": []}
            self.assertIsNone(self.confirm())

    def test_transient_short_read_cannot_finalize_a_cancel(self):
        self.exchange.pages = {"": [fill(1), fill(2)]}
        self.exchange.omit_once = True
        self.assertEqual(self.confirm().state, "PARTIAL")
        self.assertEqual(self.confirm().state, "FILLED")

    def test_exact_small_fees_and_spot_conversion(self):
        self.exchange.pages = {
            "": [dict(fill(1), instId="BTC-USDT", fillSz=".01", fee="-0.00000000011", feeCcy="BTC")] * 2
        }
        result = self.broker.confirm_order_from_fills(
            inst_id="BTC-USDT", cl_ord_id="case", side="buy", order_type="market", requested_qty=D(".01"), age_s=0
        )
        self.assertEqual((result.filled_qty, result.fee_usdt), (D(".01"), D(".0000066")))
        store = DemoExecutionStore(self.root)
        net = {"BTC-USDT": D(".00999999989")}
        self.assertEqual(store.projected_fill_delta([result, result]), net)
        store.record_order(result)
        store = DemoExecutionStore(self.root)
        self.assertEqual(store.projected_fill_delta([result]), {})
        store.record_order(result)
        self.assertEqual(store.get_owned_positions_qty(), net)
        self.assertEqual(D(store.get_history()["total_fees_usdt"]), result.fee_usdt)
        sale = OrderResult("sale", "BTC-USDT", "sell", "market", net["BTC-USDT"], net["BTC-USDT"],
                           D("60000"), D("0"), "FILLED")
        self.assertEqual(store.position_starts_ms([sale]), {})
        store.record_order(sale)
        self.assertEqual(store.get_owned_positions_qty(), {})
        self.assertEqual(store.position_starts_ms(), {})

    def test_rebate_replay_offsets_cost_once(self):
        self.exchange.pages = {"": [fill(1), dict(fill(2), fee=".005"), dict(fill(2), fee=".005")]}
        self.assertEqual(self.confirm().fee_usdt, D(".01"))

    def test_not_found_and_busy_recovery_keep_partial_open_after_grace(self):
        store = DemoExecutionStore(self.root)
        for i in range(2):
            cid = f"partial{i}"
            self.exchange.order_query_50013 = bool(i)
            self.exchange.pages = {"": [fill(1, cid)] * 2}
            store.record_order(OrderResult(cid, BTC, "buy", "market", D(".02"), D(0), D(0), D(0), "UNKNOWN"))
            with store._connect() as db:
                db.execute("UPDATE demo_orders SET ts_utc=strftime('%Y-%m-%dT%H:%M:%SZ','now','-30 minutes')")
            projected = []
            self.assertEqual(len(reconcile_unresolved_demo_orders(self.broker, store, record=False, projected=projected)), i + 1)
            self.assertEqual(store.projected_fill_delta(projected), {BTC: D(".01")})
            self.assertEqual(len(reconcile_unresolved_demo_orders(self.broker, store)), i + 1)
        self.assertEqual(store.get_owned_positions_qty(), {BTC: D(".02")})
        for row in store.get_orders_since(""):
            self.assertEqual((row["state"], D(row["fee_usdt"])), ("PARTIAL", D(".015")))

    def test_stale_poll_cannot_replace_average_or_fee_of_larger_fill(self):
        store = DemoExecutionStore(self.root)
        last = OrderResult("case", BTC, "buy", "market", D(".02"), D(".02"), D("60100"), D(".03"), "FILLED")
        store.record_order(last)
        store.record_order(
            replace(last, state="PARTIAL", filled_qty=D(".01"), avg_fill_px=D("60000"), fee_usdt=D(".01"))
        )
        (row,) = store.get_orders_since("")
        self.assertEqual((row["state"], D(row["avg_px"]), D(row["fee_usdt"])), ("FILLED", D("60100"), D(".03")))

    def test_position_snapshot_deduplicates_net_and_rejects_conflict(self):
        row = dict(instId=BTC, pos="2", posSide="net", mgnMode="cross", posId="3")
        self.exchange.positions = [row, dict(row)]
        self.assertEqual(self.broker.get_snapshot().positions_qty, {BTC: D(".02")})
        self.exchange.positions.append(dict(row, pos="1"))
        with self.assertRaises(DemoBrokerError):
            self.broker.get_snapshot()

    @patch("catos_lite.okx_demo_broker.FILLS_PAGE_LIMIT", 8)
    def test_500_random_replays_with_overlap_loss_reconnect_and_reopen(self):
        rng = random.Random(20261227)
        store = DemoExecutionStore(self.root)
        expected_position = D(0)
        expected_fees = {}
        for i in range(500):
            cid = f"order{i}"
            side = rng.choice(["buy", "sell"])
            truth = [fill(100 * i + j, cid, side) for j in range(15, 0, -1)]
            for r in truth:
                r.update(
                    ordId=str(i + 100),
                    fillSz=str(rng.randint(1, 4)),
                    fee=str(-D(rng.randint(1, 90)) / 10000),
                    fillPx=str(rng.randint(59990, 60010)),
                )
            qty = sum(D(r["fillSz"]) for r in truth) * D(".01")
            expected_position += qty if side == "buy" else -qty
            expected_fees[cid] = -sum(D(r["fee"]) for r in truth)
            pages = [truth[:6], truth[5:11], truth[10:]]
            for page in pages:
                page.extend(rng.choices(page, k=8 - len(page) if page is not pages[-1] else rng.randrange(3)))
                rng.shuffle(page)
            self.exchange.pages = dict(zip(["", truth[5]["billId"], truth[10]["billId"]], pages, strict=True))
            self.exchange.order_query_50013 = bool(i % 2)
            self.exchange.miss = rng.choice(list(self.exchange.pages)[1:])
            self.exchange.after.clear()
            store.record_order(OrderResult(cid, BTC, side, "market", qty, D(0), D(0), D(0), "UNKNOWN"))
            self.assertTrue(reconcile_unresolved_demo_orders(self.broker, store), i)
            self.assertEqual(self.exchange.after[-1], self.exchange.miss)
            self.exchange.miss = None
            self.exchange.after.clear()
            if i % 10 == 0:
                store = DemoExecutionStore(self.root)
                self.broker = client(self.exchange)
            self.assertEqual(reconcile_unresolved_demo_orders(self.broker, store), [], i)
            self.assertEqual(self.exchange.after, list(self.exchange.pages))
            self.assertEqual(store.get_owned_positions_qty().get(BTC, D(0)), expected_position, i)
            if i % 10 == 0:
                store = DemoExecutionStore(self.root)
                self.broker = client(self.exchange)
            for page in self.exchange.pages.values():
                rng.shuffle(page)
            replay = self.broker.confirm_order_from_fills(
                inst_id=BTC, cl_ord_id=cid, side=side, order_type="market", requested_qty=qty, age_s=0
            )
            self.assertEqual((replay.filled_qty, replay.fee_usdt), (qty, expected_fees[cid]), i)
            store.record_order(replay)
            self.assertEqual(store.get_owned_positions_qty().get(BTC, D(0)), expected_position, i)
        rows = DemoExecutionStore(self.root).get_orders_since("")
        self.assertEqual({r["cl_ord_id"]: D(r["fee_usdt"]) for r in rows}, expected_fees)
        history = store.get_history()
        self.assertEqual(history["total_orders_count"], 500)
        self.assertEqual(D(history["total_fees_usdt"]), sum(expected_fees.values()))
        if __name__ == "__main__":
            print(f"500 orders, 7500 unique fills, position={expected_position} BTC, fees={sum(expected_fees.values())} USDT")


if __name__ == "__main__":
    unittest.main()
