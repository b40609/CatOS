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
from catos_lite.okx_demo_broker import (
    DemoBrokerError,
    DemoCredentials,
    DemoExecutionStore,
    OkxDemoBroker,
    reconcile_unresolved_demo_orders,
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
        self.assertIsNone(self.confirm())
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

    def test_not_found_and_busy_recovery_count_one_partial_after_grace(self):
        store = DemoExecutionStore(self.root)
        for i in range(2):
            cid = f"partial{i}"
            self.exchange.order_query_50013 = bool(i)
            self.exchange.pages = {"": [fill(1, cid)] * 2}
            store.record_order(OrderResult(cid, BTC, "buy", "market", D(".02"), D(0), D(0), D(0), "UNKNOWN"))
            with store._connect() as db:
                db.execute("UPDATE demo_orders SET ts_utc=strftime('%Y-%m-%dT%H:%M:%SZ','now','-30 minutes')")
            projected = []
            self.assertEqual(
                reconcile_unresolved_demo_orders(self.broker, store, record=False, projected=projected), []
            )
            self.assertEqual(store.projected_fill_delta(projected), {BTC: D(".01")})
            self.assertEqual(reconcile_unresolved_demo_orders(self.broker, store), [])
        self.assertEqual(store.get_owned_positions_qty(), {BTC: D(".02")})
        for row in store.get_orders_since(""):
            self.assertEqual((row["state"], D(row["fee_usdt"])), ("CANCELED", D(".015")))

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
