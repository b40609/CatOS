"""Portfolio Demo REST rehearsal. Only the ephemeral test listener may receive connections."""

from __future__ import annotations

import base64
from concurrent.futures import ProcessPoolExecutor
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
import hmac
import json
import multiprocessing
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch

from catos_lite.config import LitePortfolioConfig
from catos_lite.okx_demo_broker import (
    DemoExecutionStore,
    OkxDemoApiError,
    connect_okx_demo,
    execute_demo_rebalance,
    preflight_demo_account,
    reconcile_unresolved_demo_orders,
)
from catos_lite.reconciler import is_kill_switch_engaged
from tests.portfolio_phase_b_launcher import LoopbackSender
from tests.test_catos_lite_cut2 import FakeOkxDemoSender
from tests.test_catos_lite_phase_a import _xs_market
from tests.test_catos_lite_phase_b import _creds_file, _FakeOkxHttp

BTC = "BTC-USDT-SWAP"
ORDER = "/api/v5/trade/order"


def reply(status, code, msg, data=()):
    return status, json.dumps({"code": code, "msg": msg, "data": data}).encode()


class ScriptedOkx(FakeOkxDemoSender):
    """Only the fields consumed by these tests. See docs/okx-loopback.md for assumptions."""

    def __init__(self):
        super().__init__(equity_usdt="10000")
        self.calls = []
        self.posts = []
        self.clock_offset = timedelta()
        self.limit_status = None
        self.next_order = None
        self.dropped = 0

    def send(self, method, target, headers, body):
        path = target.partition("?")[0]
        self.calls.append((headers["Host"], headers.get("x-simulated-trading"), method, target))
        if not path.startswith(("/api/v5/public/", "/api/v5/market/")):
            # Verify the exact wire bytes independently of the application's signer.
            stamp = headers["OK-ACCESS-TIMESTAMP"]
            prehash = (stamp + method + target).encode() + body
            expected = base64.b64encode(hmac.digest(b"S1", prehash, "sha256")).decode()
            if headers["OK-ACCESS-KEY"] != "K1":
                return reply(401, "50111", "Invalid OK-ACCESS-KEY.")
            if headers["OK-ACCESS-PASSPHRASE"] != "P1":
                return reply(401, "50105", "Request header OK-ACCESS-PASSPHRASE incorrect.")
            if not hmac.compare_digest(headers["OK-ACCESS-SIGN"], expected):
                return reply(401, "50113", "Invalid signature.")
            now = datetime.now(UTC) + self.clock_offset
            if abs(now - datetime.fromisoformat(stamp)) > timedelta(seconds=30):
                return reply(401, "50102", "Timestamp request expired.")
        if self.limit_status is not None and path == "/api/v5/account/config":
            status, self.limit_status = self.limit_status, None
            return reply(status, "50011", "Too Many Requests" if status == 429 else "Rate limit reached.")

        if method == "POST" and path == ORDER:
            order = json.loads(body)
            self.posts.append(order)
            cid = order["clOrdId"]
            action, self.next_order = self.next_order, None
            if action == "reject":
                return reply(
                    200,
                    "1",
                    "",
                    [
                        {
                            "clOrdId": cid,
                            "ordId": "",
                            "sCode": "51008",
                            "sMsg": "Order failed. Insufficient USDT balance in account",
                        }
                    ],
                )
            oid = str(100 + len(self.posts))
            if action == "partial":
                # A two-contract maker order rests with one contract executed.
                row = {
                    **order,
                    "ordId": oid,
                    "state": "partially_filled",
                    "accFillSz": "1",
                    "avgPx": order["px"],
                    "fee": "-0.05",
                    "feeCcy": "USDT",
                }
                self.orders_by_cl[cid] = row
                self.pending_orders.append(row)
                self.positions_contracts[BTC] = D("1")
            else:
                super().send(method, target, headers, body)
                self.orders_by_cl[cid]["ordId"] = oid
                if action == "drop":
                    self.dropped += 1
                    raise ConnectionAbortedError
            return reply(200, "0", "", [{"clOrdId": cid, "ordId": oid, "sCode": "0", "sMsg": ""}])
        if method == "POST" and path == "/api/v5/trade/cancel-order":
            cid = json.loads(body)["clOrdId"]
            row = self.orders_by_cl[cid]
            self.pending_orders.remove(row)
            row["state"] = "canceled"
            return reply(200, "0", "", [{"clOrdId": cid, "ordId": row["ordId"], "sCode": "0", "sMsg": ""}])

        status, raw = super().send(method, target, headers, body)
        payload = json.loads(raw)
        payload.setdefault("msg", "")
        return status, json.dumps(payload).encode()


@contextmanager
def local_only(address):
    """Block before DNS/connect and record actual TCP peers even if the caller swallows errors."""
    with ExitStack() as stack:
        connections = []
        blocked = []
        resolve, connect = socket.getaddrinfo, socket.socket.connect

        def check(addr):
            if addr != address:
                blocked.append(addr)
                raise AssertionError("Destination outside the test listener")

        def lookup(host, port, *args, **kwargs):
            check((host, port))
            return resolve(host, port, *args, **kwargs)

        def dial(sock, addr):
            check(addr)
            connect(sock, addr)
            connections.append(sock.getpeername())

        stack.enter_context(patch("socket.getaddrinfo", lookup))
        stack.enter_context(patch("socket.socket.connect", dial))

        def reject(*args, **kwargs):
            blocked.append("unexpected network API")
            raise AssertionError("unexpected network API")

        for name in ("socket.connect_ex", "socket.sendto", "gethostbyname", "gethostbyname_ex", "gethostbyaddr"):
            stack.enter_context(patch("socket." + name, reject))
        stack.enter_context(patch("catos_lite.okx_demo_client.MIN_INTERVAL_S", 0))
        try:
            yield connections
        finally:
            if blocked or set(connections) != {address}:
                raise AssertionError(f"Unexpected peers: {set(connections)}, blocked: {blocked}")


def recover(root, address):
    """A fresh interpreter knows only the temporary directory and the test listener."""
    with local_only(address) as peers:
        store = DemoExecutionStore(root / "store")
        broker, _ = connect_okx_demo(path=root / "creds.json", sender=LoopbackSender(address[1]))
        unresolved = reconcile_unresolved_demo_orders(broker, store)
        return peers, unresolved, store.get_owned_positions_qty()


class DestinationGuardTests(unittest.TestCase):
    def test_wrong_host_and_wrong_port_are_blocked_before_network_io(self):
        # Mock the OS calls as well so a broken guard cannot reach DNS or another service.
        with patch("socket.getaddrinfo") as dns, patch("socket.socket.connect") as dial, socket.socket() as sock:
            with self.assertRaisesRegex(AssertionError, "blocked: .*offsite.invalid.*127.0.0.1"):
                with local_only(("127.0.0.1", 49152)):
                    with self.assertRaises(AssertionError):
                        socket.getaddrinfo("offsite.invalid", 443)
                    with self.assertRaises(AssertionError):
                        sock.connect(("127.0.0.1", 0))
            dns.assert_not_called()
            dial.assert_not_called()


class LoopbackTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=Path(__file__).parent)))
        self.creds = _creds_file(self.root)
        stack.enter_context(patch("socket.getfqdn", return_value="localhost"))
        self.fake = ScriptedOkx()
        self.http = _FakeOkxHttp(self.fake)
        stack.callback(self.http.close)
        self.config = LitePortfolioConfig(carry_spot_pct=D("0"))
        self.ks = self.root / "kill.jsonl"
        self.address = ("127.0.0.1", self.http.port)
        self.assertEqual(self.http.server.socket.getsockname(), self.address)
        self.connections = stack.enter_context(local_only(self.address))
        self.reopen()

    def reopen(self):
        self.store = DemoExecutionStore(self.root / "store")
        self.broker, self.info = connect_okx_demo(
            path=self.creds,
            sender=LoopbackSender(self.http.port),
            post_only_wait_s=0,
        )
        self.broker.bind_store(self.store)

    def tearDown(self):
        self.assertEqual(len(self.connections), len(self.fake.calls))
        self.assertEqual(sum(call[2:] == ("POST", ORDER) for call in self.fake.calls), len(self.fake.posts))
        for host, demo, _, target in self.fake.calls:
            self.assertEqual(host, f"127.0.0.1:{self.http.port}")
            self.assertEqual(demo, "1")
            self.assertTrue(target.startswith("/api/v5/"))
        for order in self.fake.posts:
            self.assertEqual(order["tag"], "41cb53c54d6dABDE")
            self.assertEqual(order["tdMode"], "cross")
        if __name__ == "__main__":
            print(
                f"{self._testMethodName}  127.0.0.1:{self.http.port}  requests={len(self.connections)}  "
                f"order_posts={len(self.fake.posts)}  dropped={self.fake.dropped}"
            )

    def preflight(self):
        return preflight_demo_account(
            self.broker,
            self.config,
            store=self.store,
            main_bot_accounts_dir=self.root / "no-main",
        )

    def buy(self, cid):
        return self.broker.place_market(inst_id=BTC, side="buy", qty=D("0.02"), cl_ord_id=cid)

    def test_setup_signature_and_permissions(self):
        self.assertEqual(self.info["selected_set"], 1)
        self.assertEqual(self.info["credentials_file"], self.creds.name)
        wrong = self.root / "bad.json"
        for field, code in [("api_key", "50111"), ("secret", "50113"), ("passphrase", "50105")]:
            with self.subTest(field=field):
                bad = {"api_key": "K1", "secret": "S1", "passphrase": "P1"}
                bad[field] = "wrong"
                wrong.write_text(json.dumps(bad), encoding="utf8")
                with self.assertRaises(OkxDemoApiError) as error:
                    connect_okx_demo(path=wrong, sender=LoopbackSender(self.http.port))
                self.assertEqual((error.exception.http_status, error.exception.code), (401, code))
        for perm, blocker in [("read_only", "trade"), ("read_only,trade,withdraw", "withdraw")]:
            with self.subTest(perm=perm):
                self.fake.perm = perm
                result = self.preflight()
                self.assertFalse(result["ready_to_trade"])
                self.assertIn(blocker, " ".join(result["blockers"]))
        self.fake.perm = "read_only,trade"
        self.assertTrue(self.preflight()["ready_to_trade"])
        self.assertTrue(all(method == "GET" for _, _, method, _ in self.fake.calls))

    def test_expired_timestamp_then_corrected_clock(self):
        self.fake.clock_offset = timedelta(seconds=60)
        with self.assertRaises(OkxDemoApiError) as error:
            self.broker.get_account_config()
        self.assertEqual((error.exception.http_status, error.exception.code), (401, "50102"))
        self.fake.clock_offset = timedelta()
        self.assertEqual(self.broker.get_account_config()["posMode"], "net_mode")
        self.assertEqual(self.fake.posts, [])

    def test_rate_limit_is_surfaced_without_blind_retry(self):
        for status in (200, 429):
            with self.subTest(status=status):
                self.fake.limit_status = status
                before = len(self.fake.calls)
                with self.assertRaises(OkxDemoApiError) as error:
                    self.broker.get_account_config()
                self.assertEqual((error.exception.http_status, error.exception.code), (status, "50011"))
                self.assertEqual(len(self.fake.calls), before + 1)
                self.assertEqual(self.broker.get_account_config()["acctLv"], "2")
        self.assertEqual(self.fake.posts, [])

    def test_busy_order_lookup_uses_http_429(self):
        self.fake.order_query_50013 = True
        with self.assertRaises(OkxDemoApiError) as error:
            self.broker.get_order(inst_id=BTC, cl_ord_id="busy1")
        self.assertEqual((error.exception.http_status, error.exception.code), (429, "50013"))

    def test_open_matches_fake_ticker_and_position(self):
        result = self.buy("open1")
        self.assertEqual(result.state, "FILLED")
        self.assertEqual(self.http.position_qty(), {BTC: D("2")})
        self.assertEqual(self.store.get_owned_positions_qty(), {BTC: D("0.02")})
        (position,) = self.broker.get_raw_positions()
        self.assertEqual(D(position["markPx"]), self.broker.get_bbo(BTC).mid)

    def test_partial_repeated_snapshots_then_cancel_only_the_remainder(self):
        self.fake.next_order = "partial"
        result = self.broker.place_post_only(
            inst_id=BTC,
            side="buy",
            qty=D("0.02"),
            price=D("59999"),
            cl_ord_id="maker1",
        )
        self.assertEqual((result.state, result.filled_qty), ("PARTIAL", D("0.01")))
        self.assertEqual(self.fake.posts[0]["sz"], "2")
        for _ in range(2):
            self.assertTrue(reconcile_unresolved_demo_orders(self.broker, self.store))
            self.assertEqual(self.store.get_owned_positions_qty(), {BTC: D("0.01")})
        self.reopen()
        self.assertEqual(reconcile_unresolved_demo_orders(self.broker, self.store, cancel_resting=True), [])
        (row,) = self.store.get_orders_since("")
        self.assertEqual((row["state"], D(row["filled_qty"]), D(row["fee_usdt"])), ("CANCELED", D("0.01"), D("0.05")))
        self.assertEqual(self.http.position_qty(), {BTC: D("1")})
        self.assertEqual(self.broker.get_pending_orders(), [])
        self.assertEqual(len(self.fake.posts), 1)

    def test_insufficient_balance_rejected_once(self):
        self.fake.next_order = "reject"
        result = self.buy("reject1")
        self.assertEqual(result.state, "REJECTED")
        self.assertIn("51008", result.reason)
        self.assertEqual(self.store.get_unresolved_orders(), [])
        self.assertEqual(self.store.get_owned_positions_qty(), {})
        self.assertEqual(self.http.position_qty(), {})
        self.assertEqual(len(self.fake.posts), 1)

    def test_lost_ack_reconnect_queries_original_id(self):
        self.fake.next_order = "drop"
        result = self.buy("lost1")
        self.assertEqual(self.fake.dropped, 1)
        self.assertEqual((result.state, result.filled_qty), ("FILLED", D("0.02")))
        self.assertEqual(self.fake.calls[-2][2:], ("GET", ORDER + "?instId=BTC-USDT-SWAP&clOrdId=lost1"))
        self.assertEqual(self.http.position_qty(), {BTC: D("2")})
        self.assertEqual(len(self.fake.posts), 1)

    def test_lost_ack_and_busy_lookup_reconcile_on_reopen_without_resubmit(self):
        self.fake.next_order = "drop"
        self.fake.order_query_50013 = True
        self.fake.fills = []  # Fill feed also lags until restart.
        result = self.buy("lost2")
        self.assertEqual(result.state, "UNKNOWN")
        self.assertEqual(self.http.position_qty(), {BTC: D("2")})
        self.assertEqual(self.store.get_owned_positions_qty(), {})
        self.assertFalse(self.preflight()["ready_to_trade"])
        (unresolved,) = self.store.get_unresolved_orders()
        self.assertEqual((unresolved["cl_ord_id"], unresolved["state"]), ("lost2", "UNKNOWN"))
        # Order lookups remain busy after recovery. Only the fill feed comes back,
        # replaying both one-contract executions twice in a different order.
        first = dict(
            instId=BTC,
            clOrdId="lost2",
            ordId="101",
            side="buy",
            tradeId="501",
            billId="601",
            fillSz="1",
            fillPx="60000",
            fee="-0.025",
            feeCcy="USDT",
            ts="1797600000000",
        )
        second = dict(first, tradeId="502", billId="602")
        self.fake.fills = [second, first, first, second]
        with ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn")) as pool:
            peers, remaining, owned = pool.submit(recover, self.root, self.address).result(timeout=60)
        self.connections.extend(peers)
        self.assertEqual(remaining, [])
        self.assertEqual(owned, {BTC: D("0.02")})
        self.reopen()
        self.fake.order_query_50013 = False
        self.assertTrue(self.preflight()["ready_to_trade"])
        self.assertEqual(D(self.store.get_history()["total_fees_usdt"]), D("0.05"))
        self.assertEqual(self.store.get_unresolved_orders(), [])
        self.assertEqual(self.store.get_owned_positions_qty(), {BTC: D("0.02")})
        self.assertEqual(len(self.fake.posts), 1)

    def seed_loss(self):
        now = datetime.now(UTC)
        self.store.get_or_update_risk_state(
            D("10000"),
            disaster_daily_loss_pct=self.config.disaster_daily_loss_pct,
            hard_daily_loss_pct=self.config.hard_daily_loss_pct,
            now_utc=now,
        )
        self.assertEqual(self.buy("beforeLoss").state, "FILLED")
        self.fake.equity_usdt = "8500"
        return now

    def rebalance(self, now):
        return execute_demo_rebalance(
            self.broker,
            self.store,
            config=self.config,
            market_snap=_xs_market(0, flip=False),
            now_utc=now,
            kill_switch_path=self.ks,
            main_bot_accounts_dir=self.root / "no-main",
        )

    def test_hard_loss_flattens_and_reopen_stays_locked(self):
        now = self.seed_loss()
        halted = self.rebalance(now)
        self.assertTrue(halted["hard_latched"])
        self.assertTrue(halted["emergency_flatten"]["ok"])
        self.assertTrue(is_kill_switch_engaged(self.ks))
        _, close = self.fake.posts
        self.assertEqual(
            (close["side"], close["ordType"], close["sz"], close["reduceOnly"]), ("sell", "market", "2", True)
        )
        self.assertEqual(self.http.position_qty(), {})
        self.fake.equity_usdt = "10000"
        self.reopen()
        self.assertTrue(self.store.kv_get("hard_latched"))
        self.assertEqual(self.store.get_owned_positions_qty(), {})
        self.assertTrue(self.rebalance(now)["kill_switch_engaged"])
        self.assertEqual(len(self.fake.posts), 2)

    def test_failed_hard_close_keeps_position_and_lock_until_retry(self):
        now = self.seed_loss()
        self.fake.next_order = "reject"
        halted = self.rebalance(now)
        self.assertFalse(halted["emergency_flatten"]["ok"])
        self.assertTrue(is_kill_switch_engaged(self.ks))
        self.assertEqual(self.http.position_qty(), {BTC: D("2")})
        self.reopen()
        self.assertEqual(self.store.get_owned_positions_qty(), {BTC: D("0.02")})
        self.assertTrue(self.rebalance(now)["emergency_flatten"]["ok"])
        self.assertTrue(is_kill_switch_engaged(self.ks))
        self.assertEqual(self.http.position_qty(), {})
        self.assertEqual(self.store.get_owned_positions_qty(), {})
        _, failed, retry = self.fake.posts
        for close in (failed, retry):
            self.assertEqual((close["side"], close["reduceOnly"], close["sz"]), ("sell", True, "2"))

    def confirm_pair(self, duplicate):
        fill = {
            "instId": BTC,
            "clOrdId": "dupe1",
            "ordId": "101",
            "tradeId": "8001",
            "billId": "9001",
            "side": "buy",
            "fillSz": "1",
            "fillPx": "60000",
            "fee": "-0.05",
            "feeCcy": "USDT",
        }
        second = dict(fill) if duplicate else dict(fill, tradeId="8002", billId="9002")
        self.fake.fills = [fill, second]
        return self.broker.confirm_order_from_fills(
            inst_id=BTC,
            cl_ord_id="dupe1",
            side="buy",
            order_type="market",
            requested_qty=D("0.02"),
            age_s=0,
        )

    def test_two_distinct_fills_confirm_full_execution(self):
        result = self.confirm_pair(duplicate=False)
        self.assertEqual((result.state, result.filled_qty, result.fee_usdt), ("FILLED", D("0.02"), D("0.10")))

    def test_duplicate_fill_with_same_trade_id_cannot_prove_full_execution(self):
        result = self.confirm_pair(duplicate=True)
        self.assertEqual((result.state, result.filled_qty, result.fee_usdt), ("PARTIAL", D(".01"), D(".05")))


if __name__ == "__main__":
    unittest.main()
