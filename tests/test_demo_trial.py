"""Offline proof for the combined beta."""
import json
import random
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs

from fastapi.testclient import TestClient

from catos import workspace_api
from catos.demo_sync import DAY, FILLS, ORDER, DemoWire, SyncClient
from catos.demo_trial import IDS, Blocked, Supervisor, difference, lots, own_positions, targets
from catos.okx_demo import TAG, Credentials
from catos.trial import Trial
from catos_lite.strategies import ALL_10_SWAPS


class NetTests(unittest.TestCase):
    def test_offset_and_round_once(self):
        self.assertEqual(lots(["3", "-3"], ["1", "1", "1"]), (0, 0))
        self.assertEqual(lots(["-.06", "-.06"], [".1", "1", "1"]), (D("-1.2"), -1))

    def test_reversal_and_soft_lock(self):
        self.assertEqual(difference(-3, 2, 1), -2)
        self.assertEqual(difference(-3, 0, 1, True), 0)
        self.assertEqual(difference(0, -1, 2, True), 1)


class Exchange:
    """Independent REST double. Positions change on submission even when the response is lost."""
    def __init__(self):
        self.now = DAY * 20000 + 12345
        self.uid = "12"
        self.isolated = set()
        self.eq = "10000"
        self.mark = "100"
        self.orders, self.fills, self.pos = {}, [], {}
        self.fault = ""
        self.step, self.minimum = "1", "1"
        self.cancels = []
        self.client = SyncClient(Credentials("dummy", "offline", "fake"), self, sleep=lambda _: None)

    def send(self, method, target, headers, body):
        assert headers["x-simulated-trading"] == "1"
        path, _, query = target.partition("?")
        params = {k: v[0] for k, v in parse_qs(query).items()}
        if method == "POST" and self.fault == "not_received":
            raise TimeoutError
        if self.fault == "offline":
            raise TimeoutError
        if self.fault == "live":
            return 401, b'{"code":"50101","data":[]}'
        if self.fault == "delay" and path == ORDER and method == "GET":
            return 200, b'{"code":"51603","data":[]}'
        if method == "POST" and self.fault in ("50102", "50011"):
            return (401 if self.fault == "50102" else 429), json.dumps(dict(code=self.fault, data=[])).encode()
        if method == "POST" and (self.fault.isdecimal() or self.fault == "wrong_reject"):
            cid = json.loads(body)["clOrdId"] if self.fault != "wrong_reject" else "wrong"
            row = dict(clOrdId=cid, ordId="", tag=TAG, sCode=self.fault if self.fault.isdecimal() else "51008")
            return 200, json.dumps(dict(code="1", data=[row])).encode()
        data = self.route(path, params, json.loads(body) if body else None)
        return 200, json.dumps(dict(code="0", data=data)).encode()

    def route(self, path, params, p):
        sym = params.get("instId")
        if path.endswith("/time"):
            return [dict(ts=str(self.now))]
        if path.endswith("/config"):
            return [dict(uid=self.uid, mainUid="1", perm="read,trade", posMode="net_mode", acctLv="2")]
        if path.endswith("/balance"):
            return [dict(uTime=str(self.now), details=[dict(ccy="USDT", eq=self.eq, mgnRatio="12")])]
        if path.endswith("/cancel-order"):
            order = next(o for o in self.orders.values() if o["ordId"] == p["ordId"])
            assert order["instId"] == p["instId"]
            self.cancels.append(p)
            if self.fault != "cancel_lag":
                order["state"] = "canceled"
            return [dict(order, sCode="0")]
        if path.endswith("orders-pending") and self.fault != "pending":
            return [o for o in self.orders.values() if o["state"] in ("live", "partially_filled")]
        if path.endswith("orders-pending") or path.endswith("algo-pending"):
            return [{}] if self.fault == "pending" else []
        if path.endswith("/positions"):
            return [dict(instId=s, pos=str(q), posSide="net", mgnMode="isolated" if s in self.isolated else "cross") for s, q in self.pos.items() if q]
        if path.endswith("/instruments"):
            return [dict(instId=sym, state="live", ctType="linear", settleCcy="USDT", ctValCcy=sym.split("-")[0],
                         ctVal="0.01", ctMult="1", minSz=self.minimum, lotSz=self.step)]
        if path.endswith("/mark-price"):
            return [dict(instId=s, ts=str(self.now), markPx=self.mark) for s in ALL_10_SWAPS]
        if path.endswith("/candles"):
            end = int(params.get("after", (self.now // DAY) * DAY))
            i = ALL_10_SWAPS.index(sym)
            out = []
            for j in range(1, 301):
                ts = end - DAY * j
                px = 4000 + (ts // DAY - 20000) * (i - 4) + (j % 5)
                out.append([str(ts), str(px), str(px + 1), str(px - 1), str(px), "1", "1", "1", "1"])
            if self.fault == "gap":
                out[55][0] = str(end - DAY * 5000)
            return out
        if path == FILLS:
            rows = [f for f in self.fills if not params.get("ordId") or f["ordId"] == params["ordId"]]
            rows = sorted((f for f in rows if int(f["ts"]) >= int(params.get("begin", 0)) and
                           int(f["billId"]) < int(params.get("after", 10**30))),
                          key=lambda f: -int(f["billId"]))[:100]
            if self.fault == "missing":
                return []
            return rows + rows[:1] if self.fault == "duplicate" else rows
        assert path == ORDER
        if p is None:
            return [next(o for o in self.orders.values() if all(o[k] == v for k, v in params.items()))]
        assert p["tag"] == TAG and p["clOrdId"] not in self.orders and p["tdMode"] == ("isolated" if p["instId"] in self.isolated else "cross")
        oid, s = str(len(self.orders) + 1), p["instId"]
        size = D(p["sz"])
        assert size > 0
        if self.fault in ("shrink", "partial") and size >= 2:
            size = size // 2
        delta = size if p["side"] == "buy" else -size
        old = self.pos.get(s, 0)
        assert not p["reduceOnly"] or (old * delta < 0 and abs(delta) <= abs(old))
        self.pos[s] = old + delta
        order = dict(p, ordId=oid, sCode="0", uTime=str(self.now), accFillSz=str(size), state="filled")
        if self.fault == "partial":
            order["state"] = "partially_filled"
        else:
            order["sz"] = str(size)
        self.orders[p["clOrdId"]] = order
        self.fills.append(dict(order, tradeId=oid, billId=str(len(self.fills)+1), ts=str(self.now), fillTime=str(self.now), fillSz=str(size), fillPx="101",
                               feeCcy="USDT", fee="-0.01"))
        if self.fault == "lost":
            raise TimeoutError
        return [order]


class DemoTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.ex = Exchange()
        self.restart()

    def restart(self):
        self.s = Supervisor(Trial(self.root / "demo").engine)
        self.s.command("connect", {"confirm": "專用模擬帳戶"}, self.ex.client)

    def cmd(self, action="start", confirm="啟動模擬盤", **kwargs):
        self.s.command(action, dict(self.s.view(), confirm=confirm, **kwargs))

    def start(self):
        self.cmd()
        self.assertEqual(len(self.ex.orders), 1, self.s.error)
        self.assertEqual(len(self.s.view()["strategies"]), 3)

    def settle(self):
        for _ in range(20):
            if not self.s.b["pending"]:
                return
            self.s.run_once()
        self.fail(self.s.error)

    def test_dedicated_consent_empty_account_main_uid_and_live_refusal(self):
        s = Supervisor(StressTests.memory())
        self.ex.uid = "1"
        with self.assertRaisesRegex(Blocked, "專用"):
            s.command("connect", {}, self.ex.client)
        consent = dict(confirm="專用模擬帳戶")
        self.ex.pos["BTC-USDT-SWAP"] = 1
        with patch.object(self.ex.client, "open_orders", return_value=[dict(instId="ADA-USDT-SWAP")]):
            with self.assertRaisesRegex(Blocked, "BTC.*ADA"):
                s.command("connect", consent, self.ex.client)
        self.assertFalse(s.view()["connected"])
        self.ex.pos.clear()
        self.ex.fault = "live"
        with self.assertRaisesRegex(Blocked, "50101"):
            s.command("connect", consent, self.ex.client)
        self.assertFalse(s.view()["connected"])
        self.ex.fault = ""
        s.command("connect", consent, self.ex.client)
        self.assertTrue(s.view()["connected"])
        self.assertFalse(self.ex.orders)

    def test_dedicated_legacy_book_unchanged(self):
        db = self.s.engine
        self.s.b["dedicated"] = False
        self.s.save()
        before = json.dumps(self.s.b, sort_keys=True)
        old = Supervisor(db)
        with self.assertRaisesRegex(Blocked, "舊帳本"):
            old.command("connect", dict(confirm="專用模擬帳戶"), self.ex.client)
        with self.assertRaisesRegex(Blocked, "舊帳本"):
            old.command("stop", {})
        with db._connect() as conn:
            self.assertEqual(json.dumps(db._kv_get(conn, "demo"), sort_keys=True), before)

    def test_dedicated_stale_open_list_five_paths(self):
        base = self.root
        for case in ("probe", "start", "reduce", "reject-probe", "reject-start"):
            with self.subTest(case=case):
                self.root = base / case
                self.root.mkdir()
                self.ex = Exchange()
                self.restart()
                if case.startswith("reject"):
                    self.ex.route(ORDER, {}, self.capture_failure("51121", case.endswith("probe")))
                elif case == "probe":
                    self.cmd("preview", "")
                    self.cmd("probe", "只試最小一筆")
                else:
                    self.start()
                    if case == "reduce":
                        self.settle()
                        self.ex.now += DAY
                        self.ex.mark = "101"
                        self.s.run_once()
                last = list(self.ex.orders.values())[-1]
                with patch.object(self.ex.client, "open_orders", return_value=[dict(last, state="live")]):
                    self.s.run_once()
                    self.assertFalse(self.s.view().get("complete"))
                self.restart()
                self.cmd("flatten", "全平模擬盤")
                self.settle()
                self.assertFalse(any(self.ex.pos.values()), self.s.error)
                self.assertTrue(self.s.view()["complete"])

    def test_dedicated_fourth_day_unknown_adjustment_cannot_block_seven_exits(self):
        self.start()
        self.settle()
        self.ex.now += DAY
        self.ex.mark = "101"
        self.ex.fault = "51121"
        self.s.run_once()
        first = self.s.b["pending"]["payload"]
        self.assertEqual((first["instId"], first["sz"]), ("ADA-USDT-SWAP", "2"))
        self.ex.now += DAY * 4
        self.restart()
        self.ex.fault = ""
        self.cmd("flatten", "全平模擬盤")
        self.settle()
        self.assertEqual(len(self.ex.orders), 14)
        self.assertFalse(any(self.ex.pos.values()))
        self.assertTrue(self.s.view()["pending"])
        self.assertFalse(self.s.view()["complete"])

    def test_dedicated_two_reads_late_position_disconnect_restart(self):
        route = self.ex.route
        counts = [0, 0]

        def late(path, params, body):
            if path.endswith("orders-pending"):
                counts[0] += 1
            if path.endswith("/positions"):
                counts[1] += 1
                if counts[1] == 2:
                    self.ex.pos["XRP-USDT-SWAP"] = -4
            return route(path, params, body)

        with patch.object(self.ex, "route", late):
            self.cmd("flatten", "全平模擬盤")
            self.assertFalse(self.s.view().get("complete"))
            self.assertTrue(all(n >= 2 for n in counts))
        self.ex.fault = "offline"
        self.s.run_once()
        self.assertFalse(self.s.view()["complete"])
        self.ex.fault = ""
        self.restart()
        self.cmd("flatten", "全平模擬盤")
        self.settle()
        self.assertTrue(self.s.view()["complete"])
        self.assertEqual(len(self.ex.orders), 1)
        self.assertEqual(self.ex.pos["XRP-USDT-SWAP"], 0)

    def test_dedicated_late_fill_after_manual_exit_is_not_covered(self):
        first = self.capture_failure("51121", True)
        sym = first["instId"]
        self.ex.pos[sym] = 1
        self.cmd("flatten", "全平模擬盤")
        self.settle()
        self.assertEqual(self.ex.pos[sym], 0)
        self.assertTrue(self.s.view()["pending"])
        self.ex.now += 500
        self.ex.route(ORDER, {}, first)
        with patch.object(self.ex.client, "positions_net", return_value={}):
            self.cmd("flatten", "全平模擬盤")
            self.assertFalse(self.s.view()["complete"])
            self.assertTrue(self.s.view()["pending"])
        self.cmd("flatten", "全平模擬盤")
        self.settle()
        self.assertEqual(self.ex.pos[sym], 0)
        self.assertTrue(self.s.view()["complete"])

    def test_dedicated_unknown_open_allows_exit_but_unknown_exit_never_retries(self):
        first = self.capture_failure("51121", True)
        self.ex.route(ORDER, {}, first)
        self.ex.fault = "delay"
        for _ in range(2):
            self.restart()
            self.cmd("flatten", "全平模擬盤")
            self.settle()
            self.assertEqual(len(self.ex.orders), 2)
            self.assertTrue(self.s.view()["pending"])
            self.assertFalse(self.s.view()["complete"])
        self.ex.fault = ""
        self.cmd("flatten", "全平模擬盤")
        self.settle()
        self.assertTrue(self.s.view()["complete"])

    def test_review_1_http_stop_during_rate_wait(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event

        waiting, release = Event(), Event()
        origin = "http://127.0.0.1:19982"
        client = self.ex.client
        post = client.post

        def throttle(_):
            waiting.set()
            if not release.wait(10):
                raise TimeoutError

        def submit(*args, **kwargs):
            with patch.object(client, "_sleep", throttle), patch.object(client, "_monotonic", return_value=client._last):
                return post(*args, **kwargs)

        supervisor = Supervisor(Trial(self.root / "http").engine)
        with patch.object(workspace_api, "ROOT", self.root), patch(
            "catos.demo_trial.Supervisor", return_value=supervisor
        ), patch("catos.demo_sync.SyncClient", return_value=client), patch.object(
            client, "post", submit
        ), ThreadPoolExecutor(2) as pool:
            http = TestClient(workspace_api.create_app(), base_url=origin, headers={"origin": origin})
            state = http.post("/api/demo/connect", json=dict(key="k", secret="s", passphrase="p", confirm="專用模擬帳戶")).json()
            future = pool.submit(http.post, "/api/demo/start", json=dict(state, confirm="啟動模擬盤"))
            try:
                self.assertTrue(waiting.wait(10))
                stop = pool.submit(http.post, "/api/demo/stop", json={})
                self.assertTrue(supervisor.halt.wait(5))
                self.assertFalse(self.ex.orders)
            finally:
                release.set()
            self.assertEqual(future.result().status_code, 200)
            self.assertEqual(stop.result().json()["status"], "stopped")
            self.assertFalse(self.ex.orders)
            self.assertIsNone(supervisor.b["pending"])

    def test_stop_waiting_for_command_gate_cannot_be_cleared_by_start(self):
        state = self.s.view()
        self.s.halt.set()  # HTTP stop has signaled but does not own the command lock yet.
        self.s.command("start", dict(state, confirm="啟動模擬盤"))
        self.assertFalse(self.ex.orders)
        self.s.command("stop", {})
        self.assertEqual(self.s.b["status"], "stopped")
        self.start()

    def test_low_balance_and_connection_guidance(self):
        from catos.okx_demo import OkxApiError
        self.ex.eq = "99"
        self.restart()
        self.assertIn("100 USDT", self.s.view()["error"])
        self.cmd()
        self.assertFalse(self.ex.orders)
        self.assertIn("100 USDT", self.s.error)
        self.s.command("stop", {})
        for code, hint in (("50102", "時間"), ("50120", "權限"), ("50101", "模擬")):
            with patch.object(self.ex.client, "identity", side_effect=OkxApiError(code, "untrusted")):
                with self.assertRaisesRegex(Blocked, hint) as err:
                    self.s.command("connect", {}, self.ex.client)
                self.assertNotIn("untrusted", str(err.exception))

    def test_review_2_disable_preserves_other_legs(self):
        self.start()
        self.settle()
        before = dict(self.s.b["legs"])
        n = len(self.ex.orders)
        self.ex.mark = "99"
        self.cmd("disable", "停用策略", strategy=IDS[0])
        self.settle()
        changed = [o["instId"] for o in list(self.ex.orders.values())[n:]]
        self.assertEqual(changed, ["BTC-USDT-SWAP"])
        self.assertEqual(self.s.b["legs"], {**before, IDS[0]: {}})
        for sid in IDS[1:]:
            self.cmd("disable", "停用策略", strategy=sid)
            self.settle()
        self.assertEqual(self.s.b["status"], "stopped")
        self.assertFalse(any(self.ex.pos.values()))

    def test_review_3_stopped_loss_survives_recovery_restart(self):
        self.start()
        self.settle()
        self.s.command("stop", {})
        n = len(self.ex.orders)
        self.ex.eq = "8900"
        self.s.command("refresh", {})
        self.assertEqual(self.s.view()["period"], "-1100")
        self.ex.eq = "10000"
        self.restart()
        self.assertTrue(self.s.b["hard"] and self.s.b["soft"])
        with self.assertRaises(Blocked):
            self.cmd()
        self.assertEqual(len(self.ex.orders), n)
        self.cmd("flatten", "全平模擬盤")
        self.settle()
        self.assertFalse(any(self.ex.pos.values()))

    def capture_failure(self, code, probe=False, message=""):
        send, submitted = self.ex.send, []

        def delay(method, target, headers, body):
            if method == "POST" and target == ORDER:
                p = json.loads(body)
                submitted.append(p)
                row = dict(clOrdId=p["clOrdId"], instId=p["instId"], tag=TAG,
                           ordId="", sCode=code, sMsg=message)
                return 200, json.dumps(dict(code="1", data=[row])).encode()
            return send(method, target, headers, body)

        with patch.object(self.ex, "send", delay):
            if probe:
                self.cmd("preview", "")
                self.cmd("probe", "只試最小一筆")
            else:
                self.cmd()
        self.assertEqual(len(submitted), 1)
        return submitted[0]

    def test_refusal_hidden_fill_requires_direct_lookup_before_reopening(self):
        base = self.root
        for code in ("51008", "50102", "50011", "50036", "51121", "51020", "51010"):
            for probe in (True, False):
                with self.subTest(code=code, probe=probe):
                    self.root = base / (code + str(probe))
                    self.root.mkdir()
                    self.ex = Exchange()
                    self.restart()
                    first = self.capture_failure(code, probe)
                    self.assertEqual(self.s.b["pending"]["payload"], first)
                    sym, cid = first["instId"], first["clOrdId"]
                    qty = 1 if probe else 183
                    self.ex.route(ORDER, {}, first)
                    route, queries = self.ex.route, []

                    def lag(path, params, body):
                        if path.endswith("/positions") or (path == FILLS and not params.get("ordId")):
                            return []
                        if path == ORDER and body is None:
                            queries.append(params.get("clOrdId"))
                        return route(path, params, body)

                    with patch.object(self.ex, "route", lag):
                        self.restart()
                        self.cmd("refresh", "")
                        self.cmd("flatten", "全平模擬盤")
                        with self.assertRaises(Blocked):
                            self.cmd("preview", "") if probe else self.cmd()
                        view = self.s.view()
                        self.assertTrue(view["closing"] and view["pending"])
                        self.assertEqual(view["checks"][0]["cid"], cid)
                        self.assertEqual(view["exits"][0]["qty"], "未知")
                        self.assertNotIn("對帳完成", str(view["probe"]))
                        self.assertEqual((self.ex.pos[sym], queries), (qty, [cid]))
                        self.assertEqual(len(self.ex.orders), 1)
                        self.assertEqual(own_positions(self.s.b), {sym: qty})
                        self.assertNotIn("foreign", self.s.b)
                    self.restart()
                    self.cmd("flatten", "全平模擬盤")
                    self.settle()
                    self.assertEqual(self.ex.pos[sym], 0)
                    self.assertEqual([o["reduceOnly"] for o in self.ex.orders.values()], [False, True])

    def test_refusal_missing_fill_details_and_changed_probe_spec(self):
        first = self.capture_failure("51121", probe=True)
        self.cmd("flatten", "全平模擬盤")
        self.ex.route(ORDER, {}, first)
        self.ex.fault = "missing"
        changed = ["0.1", "1", "1"]
        with patch.object(self.ex.client, "positions_net", return_value={}), patch.object(
            self.ex.client, "spec", return_value=changed
        ):
            self.cmd("flatten", "全平模擬盤")
            self.assertTrue(self.s.view()["pending"])
            self.assertIn("逐筆成交未齊", self.s.error)
            self.assertEqual(len(self.ex.orders), 1)
        self.ex.fault = "delay"
        self.restart()
        self.assertTrue(self.s.view()["pending"])
        self.ex.fault = ""
        with patch.object(self.ex.client, "spec", return_value=changed):
            self.cmd("flatten", "全平模擬盤")
            self.assertEqual(self.ex.pos, {"BTC-USDT-SWAP": 0})
            self.assertTrue(list(self.ex.orders.values())[-1]["reduceOnly"])
        self.cmd("flatten", "全平模擬盤")
        self.settle()
        self.assertEqual(self.s.actual, {})

    def test_refusal_missing_original_never_released_by_51603(self):
        first = self.capture_failure("51121")
        self.ex.fault = "delay"
        self.restart()
        with self.assertRaises(Blocked):
            self.cmd()
        self.assertTrue(self.s.view()["pending"])
        self.assertIn("51603", self.s.error)
        self.restart()
        self.s.command("refresh", {})
        with self.assertRaises(Blocked):
            self.cmd()
        self.assertFalse(self.ex.orders)
        self.ex.fault = ""
        self.ex.route(ORDER, {}, first)
        self.s.command("refresh", {})
        self.assertEqual(own_positions(self.s.b), {"ADA-USDT-SWAP": 183})
        self.assertFalse(self.s.view()["pending"])
        self.cmd("flatten", "全平模擬盤")
        self.settle()
        self.assertEqual(self.s.actual, {})

    def test_stale_reduction_never_repeats_either_side(self):
        for side, target in (("sell", 181), ("buy", -1980)):
            self.root = self.root / side
            self.root.mkdir()
            self.ex = Exchange()
            self.restart()
            self.start()
            self.settle()
            self.ex.now += DAY
            self.ex.mark = "101"
            send, held = self.ex.send, []

            def refuse(method, path, headers, body):
                if method == "POST" and path == ORDER:
                    p = json.loads(body)
                    if p["reduceOnly"] and p["side"] == side and 2 * D(p["sz"]) <= abs(self.ex.pos[p["instId"]]):
                        held.append(p)
                        return 200, json.dumps(dict(code="1", data=[dict(p, ordId="", sCode="51121")])).encode()
                return send(method, path, headers, body)

            with patch.object(self.ex, "send", refuse):
                for _ in range(20):
                    self.s.run_once()
                    if held:
                        break
            p, = held
            sym, cid = p["instId"], p["clOrdId"]
            stale = dict(self.ex.pos)
            self.ex.route(ORDER, {}, p)
            count = len(self.ex.orders)
            route = self.ex.route

            def lag(path, params, body):
                rows = route(path, params, body)
                if path == FILLS and not params.get("ordId"):
                    return [f for f in rows if f["clOrdId"] != cid]
                return rows

            with patch.object(self.ex, "route", lag), patch.object(self.ex.client, "positions_net", return_value=stale):
                self.restart()
                self.cmd("refresh", "")
                with self.assertRaises(Blocked):
                    self.cmd()
                self.assertEqual(self.s.view()["checks"][0]["cid"], cid)
            self.restart()
            self.assertEqual((self.ex.pos[sym], own_positions(self.s.b)[sym]), (target, target))
            self.assertEqual(len(self.ex.orders), count)

    def test_refusal_contradictory_fields_remain_pending(self):
        base = self.root
        for i, extra in enumerate([dict(side="sell"), dict(sz="184"), dict(reduceOnly=True),
                                   dict(reduceOnly="true"), dict(sMsg="ALREADY filled"),
                                   dict(sMsg="Pending confirmation"), dict(sMsg="Order has been filled"),
                                   dict(sMsg="Order partially filled"), dict(sMsg="訂單已全部成交"),
                                   dict(sMsg="部分成交"), dict(sMsg="訂單處理中")]):
            with self.subTest(extra=extra):
                self.root = base / str(i)
                self.root.mkdir()
                self.ex = Exchange()
                self.restart()
                send = self.ex.send

                def contradiction(method, target, headers, body):
                    if method == "POST":
                        row = dict(json.loads(body), ordId="", sCode="51121")
                        row.update(extra)
                        return 200, json.dumps(dict(code="1", data=[row])).encode()
                    return send(method, target, headers, body)

                with patch.object(self.ex, "send", contradiction):
                    self.cmd()
                self.ex.fault = "delay"
                self.restart()
                self.assertTrue(self.s.view()["pending"])
                self.assertFalse(self.s.b.get("rejections"))
                self.assertFalse(self.ex.orders)

    def test_missing_position_recovers_without_discarding_real_foreign_evidence(self):
        self.start()
        self.s.command("stop", {})
        self.s.command("refresh", {})
        self.assertEqual(self.s.actual, self.ex.pos)
        with patch.object(self.ex.client, "positions_net", return_value={}):
            self.s.command("refresh", {})
            self.assertIsNone(self.s.actual)
            self.assertIn("ADA-USDT-SWAP", self.s.error)
            self.assertNotIn("foreign", self.s.b)
        self.restart()
        self.assertEqual(self.s.actual, self.ex.pos)
        self.cmd("flatten", "全平模擬盤")
        self.settle()
        self.assertEqual(self.s.actual, {})

    def test_missing_position_at_last_exit_check_requires_fresh_snapshot(self):
        self.start()
        with patch.object(self.ex.client, "positions_net", side_effect=[dict(self.ex.pos), {}]):
            self.cmd("flatten", "全平模擬盤")
        self.assertEqual(self.s.view()["exits"][0]["qty"], "未知")
        self.assertIn("未回報", self.s.error)
        self.assertNotIn("foreign", self.s.b)
        self.assertEqual(len(self.ex.orders), 1)
        self.cmd("flatten", "全平模擬盤")
        self.settle()
        self.assertEqual(self.s.actual, {})

    def test_recheck_unknown_delay_no_second_confirmation(self):
        base = self.root
        for probe, qty in [(True, 1), (False, 183)]:
            with self.subTest(probe=probe):
                self.root = base / str(qty)
                self.root.mkdir()
                self.ex = Exchange()
                self.restart()
                first = self.capture_failure("59998", probe, "Request timed out, outcome unknown")
                sym = first["instId"]
                self.ex.fault = "delay"
                self.restart()
                if probe:
                    self.cmd("flatten", "全平模擬盤")
                try:
                    if probe:
                        self.cmd("preview", "")
                        self.cmd("probe", "只試最小一筆")
                    else:
                        self.cmd()
                except Blocked:
                    pass
                self.ex.fault = ""
                self.ex.route(ORDER, {}, first)
                self.restart()
                self.assertEqual((self.ex.pos[sym], own_positions(self.s.b).get(sym)), (qty, qty))
                self.assertEqual(len(self.ex.orders), 1)
                self.cmd("flatten", "全平模擬盤")
                self.settle()
                self.assertFalse(any(self.ex.pos.values()))

    def test_recheck_known_refusal_later_filled(self):
        first = self.capture_failure("51121")
        self.assertIn("張數", self.s.error)
        self.assertEqual(self.s.b["pending"]["payload"], first)
        self.restart()
        self.ex.route(ORDER, {}, first)
        self.s.command("refresh", {})
        self.assertEqual(own_positions(self.s.b), self.ex.pos)
        self.assertEqual(self.s.b["orders"][0]["payload"], first)
        self.assertNotIn("foreign", self.s.b)
        self.restart()
        self.assertEqual(self.s.actual, self.ex.pos)
        self.assertEqual(len(self.ex.orders), 1)
        self.cmd("flatten", "全平模擬盤")
        self.settle()
        self.assertEqual(self.s.actual, {})
        self.assertEqual(len(self.ex.orders), 2)

    def test_recheck_seven_and_isolated(self):
        self.start()
        self.settle()
        self.assertEqual(len(self.ex.pos), 7)
        self.ex.isolated.add("XRP-USDT-SWAP")
        self.ex.pos["XRP-USDT-SWAP"] = 9
        self.cmd("flatten", "全平模擬盤")
        self.settle()
        self.assertFalse(any(self.ex.pos.values()), self.s.error)
        self.assertEqual(len(self.ex.orders), 15)
        isolated, = [o for o in self.ex.orders.values() if o["tdMode"] == "isolated"]
        self.assertTrue(isolated["reduceOnly"])
        self.assertTrue(self.s.view()["complete"])

    def test_recheck_mixed_modes_retained(self):
        self.start()
        self.s.run_once()
        route = self.ex.route

        def mixed(path, params, p):
            rows = route(path, params, p)
            if path.endswith("/positions"):
                rows.insert(0, dict(instId="ADA-USDT-SWAP", pos="3", posSide="long", mgnMode="isolated"))
            return rows

        with patch.object(self.ex, "route", mixed):
            self.cmd("flatten", "全平模擬盤")
            self.settle()
            self.assertEqual(self.ex.pos, {"ADA-USDT-SWAP": 183, "AVAX-USDT-SWAP": 0})
            self.assertIn("混合", self.s.error)

    def test_recheck_unidentified_position_stops_entire_exit(self):
        self.start()
        self.s.run_once()
        before = dict(self.ex.pos)
        route = self.ex.route

        def unidentified(path, params, p):
            rows = route(path, params, p)
            if path.endswith("/positions"):
                rows.append(dict(pos="1", posSide="net", mgnMode="isolated"))
            return rows

        with patch.object(self.ex, "route", unidentified):
            self.cmd("flatten", "全平模擬盤")
        self.assertEqual(self.ex.pos, before)
        self.assertEqual(len(self.ex.orders), 2)
        self.assertIn("合約識別", self.s.error)
        self.assertTrue(self.s.b["closing"])

    def test_recheck_random_two_windows_restart(self):
        from concurrent.futures import ThreadPoolExecutor
        rng = random.Random(413)
        for i in range(12):
            code = str(rng.randrange(52000, 60000))
            with self.subTest(code=code):
                self.ex = Exchange()
                root = self.root / str(i)
                root.mkdir()
                self.s = Supervisor(Trial(root / "demo").engine)
                send = self.ex.send
                submitted = []

                def delay(method, target, headers, body):
                    if method != "POST":
                        return send(method, target, headers, body)
                    p = json.loads(body)
                    submitted.append(p)
                    row = dict(clOrdId=p["clOrdId"], tag=TAG, sCode=code, ordId="")
                    return 200, json.dumps(dict(code="1", data=[row])).encode()

                origin = "http://127.0.0.1:19982"
                with patch.object(workspace_api, "ROOT", root), patch(
                    "catos.demo_trial.Supervisor", return_value=self.s
                ), patch("catos.demo_sync.SyncClient", return_value=self.ex.client), patch.object(
                    self.ex, "send", delay
                ), ThreadPoolExecutor(2) as pool:
                    http = TestClient(workspace_api.create_app(), base_url=origin, headers={"origin": origin})
                    connected = http.post("/api/demo/connect", json=dict(key="k", secret="s", passphrase="p", confirm="專用模擬帳戶")).json()
                    preview = http.post("/api/demo/preview", json=connected).json()
                    body = dict(preview, confirm="只試最小一筆")
                    replies = list(pool.map(lambda _: http.post("/api/demo/probe", json=body), range(2)))
                    self.assertEqual(sorted(r.status_code for r in replies), [200, 409])
                    self.assertTrue(self.s.view()["pending"])
                    self.assertEqual(len(submitted), 1)
                self.ex.fault = "delay"
                self.s = Supervisor(Trial(root / "demo").engine)
                self.s.command("connect", {}, self.ex.client)
                for _ in range(rng.randint(1, 3)):
                    self.cmd("flatten", "全平模擬盤")
                    with self.assertRaises(Blocked):
                        self.cmd("preview", "")
                self.ex.fault = ""
                self.ex.route(ORDER, {}, submitted[0])
                self.cmd("flatten", "全平模擬盤")
                self.settle()
                self.assertEqual([o["reduceOnly"] for o in self.ex.orders.values()], [False, True])
                self.assertEqual(self.s.actual, {})

    def test_recheck_refusal_message_and_late_evidence(self):
        self.capture_failure("51121", message="Request timed out, outcome unknown")
        self.assertTrue(self.s.view()["pending"])

    def test_recheck_refused_probe_fill_after_flat_snapshot(self):
        first = self.capture_failure("51020", probe=True)
        self.assertIn("最低委託量", self.s.error)
        self.cmd("flatten", "全平模擬盤")
        self.ex.route(ORDER, {}, first)
        self.ex.fault = "delay"
        self.restart()
        self.assertTrue(self.s.view()["pending"])
        self.assertNotIn("foreign", self.s.b)
        self.ex.fault = ""
        self.restart()
        self.assertEqual(own_positions(self.s.b), {"BTC-USDT-SWAP": 1})
        self.cmd("flatten", "全平模擬盤")
        self.settle()
        self.assertEqual(self.s.actual, {})

    def test_recheck_late_fill_closes_actual_lots_after_face_change(self):
        first = self.capture_failure("51121", probe=True)
        self.cmd("flatten", "全平模擬盤")
        self.ex.route(ORDER, {}, first)
        with patch.object(self.ex.client, "spec", return_value=["0.1", "1", "1"]):
            self.cmd("flatten", "全平模擬盤")
        self.settle()
        self.assertEqual(self.ex.pos["BTC-USDT-SWAP"], 0)
        self.assertTrue(self.s.view()["complete"])

    def test_review_4_reject_then_restart_flatten(self):
        for code in ("51008", "50102", "50011", "50036", "51121", "51020", "51010"):
            with self.subTest(code=code):
                self.root = self.root / code
                self.root.mkdir()
                self.ex = Exchange()
                self.restart()
                self.start()
                self.ex.fault = code
                self.s.run_once()
                self.assertEqual(self.s.b["status"], "stopped")
                self.ex.fault = "delay"
                self.restart()
                self.assertTrue(self.s.view()["pending"])
                self.assertIn(code, self.s.b["pending"]["error"])
                self.ex.fault = ""
                self.cmd("flatten", "全平模擬盤")
                self.settle()
                self.assertFalse(any(self.ex.pos.values()))
                self.assertTrue(self.s.view()["closing"] and self.s.view()["pending"])
                self.assertEqual(len(self.ex.orders), 2)

    def test_review_4_unproven_rejections_stay_unknown(self):
        self.start()
        self.ex.fault = "wrong_reject"
        self.s.run_once()
        self.ex.fault = "delay"
        self.restart()
        self.cmd("flatten", "全平模擬盤")
        self.assertTrue(self.s.view()["pending"])
        self.assertEqual(len(self.ex.orders), 2)
        self.assertFalse(any(self.ex.pos.values()))
        self.assertTrue(list(self.ex.orders.values())[-1]["reduceOnly"])

    def test_review_4_ambiguous_post_never_releases_ticket(self):
        for status, doc in (
            *((200, dict(code="1", data=[dict(sCode=code, ordId="")]))
              for code in ("59987", "59998", "50004", "51054", "51149", "51603", "50026", "51016", "0", "")),
            (200, dict(code="51121", data=[])),
            (200, dict(code="51603", data=[])),
            (504, dict(code="50011", data=[])),
            (200, dict(code="1", data=[dict(sCode="51008", ordId="123")])),
            (200, dict(code="1", data=[dict(sCode="51008", ordId="", accFillSz="1")])),
        ):
            with self.subTest(doc=doc):
                self.root = self.root / "next"
                self.root.mkdir()
                self.ex = Exchange()
                self.restart()
                send = self.ex.send

                def reply(method, target, headers, body):
                    if method != "POST":
                        return send(method, target, headers, body)
                    if doc["data"]:
                        doc["data"][0]["clOrdId"] = json.loads(body)["clOrdId"]
                    return status, json.dumps(doc).encode()

                with patch.object(self.ex, "send", reply):
                    self.cmd()
                self.ex.fault = "delay"
                self.restart()
                self.assertIsNotNone(self.s.b["pending"])
                self.assertFalse(self.ex.orders)

    def test_exit_unknown_not_received_isolated_across_restart(self):
        self.start()
        self.ex.fault = "not_received"
        self.s.run_once()
        sym = self.s.b["pending"]["payload"]["instId"]
        self.ex.fault = "delay"
        self.cmd("flatten", "全平模擬盤")
        self.assertFalse(any(self.ex.pos.values()), self.s.error)
        self.ex.fault = ""
        self.restart()
        self.cmd("flatten", "全平模擬盤")
        self.assertTrue(self.s.view()["pending"])
        self.assertIn(sym, self.s.error)
        self.assertEqual(len(self.ex.orders), 2)
        self.assertIsNone(self.s.actual)

    def test_exit_lost_open_and_lost_close_restart(self):
        self.ex.fault = "lost"
        self.start()
        self.cmd("flatten", "全平模擬盤")
        self.ex.fault = "offline"
        self.s.run_once()
        self.ex.fault = ""
        self.restart()
        self.cmd("flatten", "全平模擬盤")
        self.assertEqual(len(self.ex.orders), 2)
        self.assertFalse(self.s.view()["pending"])
        self.assertEqual(self.s.actual, {})

    def test_exit_partial_requires_cancel_terminal(self):
        self.ex.fault = "partial"
        self.start()
        self.ex.fault = "cancel_lag"
        self.cmd("flatten", "全平模擬盤")
        self.assertEqual(len(self.ex.orders), 1)
        self.assertEqual(len(self.ex.cancels), 1)
        self.assertTrue(self.s.view()["pending"])
        self.ex.fault = ""
        self.cmd("flatten", "全平模擬盤")
        self.settle()
        self.assertEqual(len(self.ex.orders), 2)
        self.assertEqual(self.s.actual, {})

    def test_exit_manual_and_changed_lot_leave_only_unsafe_symbol(self):
        for manual in (False, True):
            self.root = self.root / "case"
            self.root.mkdir()
            self.ex = Exchange()
            self.restart()
            self.start()
            self.s.run_once()
            first, second = self.ex.pos
            original = self.ex.pos[first]
            if manual:
                self.ex.pos[first] += 1
            else:
                self.ex.step = "2"
            self.cmd("flatten", "全平模擬盤")
            self.settle()
            if not manual:
                self.assertIn(first, self.s.error)
            self.assertEqual(self.ex.pos[first], 0 if manual else original % 2)
            self.assertLess(abs(self.ex.pos[second]), 2)
            self.assertTrue(all(o["reduceOnly"] for o in list(self.ex.orders.values())[2:]))

    def test_exit_rejected_close_continues(self):
        self.start()
        self.s.run_once()
        first, second = self.ex.pos
        self.ex.fault = "51121"
        self.cmd("flatten", "全平模擬盤")
        self.ex.fault = ""
        self.s.run_once()
        self.settle()
        self.assertIn(first, self.s.error)
        self.assertTrue(self.ex.pos[first])
        self.assertFalse(self.ex.pos[second])
        self.cmd("flatten", "全平模擬盤")
        self.settle()
        self.assertTrue(self.ex.pos[first])
        self.assertTrue(self.s.view()["pending"])
        self.assertEqual(len(self.ex.orders), 3)

    def test_exit_mixed_unknown_rejected_manual_and_normal(self):
        self.start()
        for _ in range(4):
            self.s.run_once()
        self.assertEqual(len(self.ex.pos), 5)
        rejected, manual, *normal, unknown = self.ex.pos
        self.ex.pos[manual] += 1
        initial = dict(self.ex.pos)
        original = self.ex.send
        attempts = []

        def faults(method, target, headers, body):
            if target.startswith(ORDER + "?") and unknown in target:
                return 200, b'{"code":"51603","data":[]}'
            if method == "POST" and target == ORDER:
                p = json.loads(body)
                attempts.append(p)
                if p["instId"] == rejected:
                    row = dict(clOrdId=p["clOrdId"], ordId="", tag=TAG, sCode="51121")
                    return 200, json.dumps(dict(code="1", data=[row])).encode()
            return original(method, target, headers, body)

        with patch.object(self.ex, "send", faults):
            self.cmd("flatten", "全平模擬盤")
            for _ in range(10):
                if self.s.b["status"] == "stopped":
                    break
                self.s.run_once()
            self.assertCountEqual([p["instId"] for p in attempts], [rejected, manual, *normal, unknown])
            self.assertTrue(all(p["reduceOnly"] for p in attempts))
            view = self.s.view()
            self.assertTrue(view["closing"] and view["pending"])
            self.assertEqual(self.ex.pos[rejected], initial[rejected])
            self.assertEqual(self.ex.pos[manual], 0)
            self.assertIn("51121", self.s.error)
            self.assertIn("51603", self.s.error)
            self.restart()
            self.cmd("flatten", "全平模擬盤")
            self.assertEqual(len(attempts), 5)
        self.ex.route(ORDER, {}, attempts[0])
        self.cmd("flatten", "全平模擬盤")
        self.settle()
        self.assertFalse(any(self.ex.pos.values()))
        self.assertTrue(self.s.view()["complete"])

    def test_exit_duplicate_click_lost_close_then_restart(self):
        self.start()
        self.s.run_once()
        body = dict(self.s.view(), confirm="全平模擬盤")
        self.ex.fault = "lost"
        self.s.command("flatten", body)
        with self.assertRaises(Blocked):
            self.s.command("flatten", body)
        self.assertEqual(len(self.ex.orders), 3)
        self.ex.fault = "offline"
        self.s.run_once()
        self.ex.fault = "delay"
        self.restart()
        self.cmd("flatten", "全平模擬盤")
        self.assertEqual(len(self.ex.orders), 4)
        self.s.run_once()
        self.assertTrue(self.s.view()["closing"])
        self.assertTrue(self.s.view()["pending"])
        self.assertIsNone(self.s.actual)
        self.ex.fault = ""
        self.restart()
        self.cmd("flatten", "全平模擬盤")
        self.assertEqual(len(self.ex.orders), 4)
        self.assertFalse(self.s.view()["closing"])
        self.assertEqual(self.s.actual, {})

    def test_exit_manual_outside_strategy_universe(self):
        self.start()
        self.ex.pos["OTHER-USDT-SWAP"] = 7
        self.cmd("flatten", "全平模擬盤")
        self.settle()
        self.assertEqual(self.ex.pos["ADA-USDT-SWAP"], 0)
        self.assertEqual(self.ex.pos["OTHER-USDT-SWAP"], 0)
        self.assertTrue(self.s.view()["complete"])

    def test_exit_manual_reduction_of_pending_leg(self):
        self.start()
        self.s.run_once()
        first, second = self.ex.pos
        self.ex.pos[second] -= 1
        self.cmd("flatten", "全平模擬盤")
        self.settle()
        self.assertEqual(self.ex.pos[first], 0)
        self.assertEqual(self.ex.pos[second], 0)
        self.assertTrue(self.s.view()["complete"])

    def test_exit_position_changes_at_last_read_then_stale(self):
        self.start()
        before = dict(self.ex.pos)
        changed = {s: q+1 for s,q in before.items()}
        with patch.object(self.ex.client, "positions_net", side_effect=[before, changed]):
            self.cmd("flatten", "全平模擬盤")
        self.assertEqual(self.s.view()["exits"][0]["qty"], "未知")
        self.restart()
        self.cmd("flatten", "全平模擬盤")
        self.settle()
        self.assertFalse(any(self.ex.pos.values()))
        self.assertTrue(self.s.view()["complete"])

    def test_exit_refreshes_minimum_before_sending(self):
        self.start()
        self.ex.minimum = "200"
        self.cmd("flatten", "全平模擬盤")
        self.assertEqual(len(self.ex.orders), 1)
        self.assertIn("ADA-USDT-SWAP", self.s.error)
        self.assertIn("200", self.s.error)
        self.s.command("refresh", {})
        self.assertFalse(self.s.view()["complete"])
        self.ex.minimum = "1"
        self.cmd("flatten", "全平模擬盤")
        self.settle()
        self.assertEqual(self.s.actual, {})

    def test_exit_cancel_wire_and_halt(self):
        self.ex.fault = "partial"
        self.start()
        self.s.halt.set()
        self.cmd("flatten", "全平模擬盤")
        self.assertFalse(self.ex.cancels)
        with patch("http.client.HTTPSConnection") as tls:
            for payload in [dict(instId="BTC-USDT", ordId="1"), dict(instId="BTC-USDT-SWAP", ordId="")]:
                with self.assertRaises(Blocked):
                    DemoWire().send("POST", "/api/v5/trade/cancel-order", {}, json.dumps(payload).encode())
            tls.assert_not_called()

    def test_probe_one_minimum_roundtrip_and_strategies_stay_off(self):
        self.ex.step, self.ex.minimum = "2", "3"
        self.cmd("preview", "")
        self.assertFalse(self.ex.orders)
        view = self.s.view()
        self.assertEqual(view["preview"], dict(sym="BTC-USDT-SWAP", qty="4", usdt="4.00"))
        self.cmd("probe", "只試最小一筆")
        self.assertEqual(len(self.ex.orders), 1)
        self.assertTrue(self.s.b["closing"])
        with self.assertRaises(Blocked):
            self.s.command("probe", dict(view, confirm="只試最小一筆"))
        self.settle()
        orders = list(self.ex.orders.values())
        self.assertEqual([(o["side"],o["sz"],o["reduceOnly"]) for o in orders],
                         [("buy","4",False),("sell","4",True)])
        self.assertEqual({o["instId"] for o in orders}, {"BTC-USDT-SWAP"})
        self.assertEqual(self.s.b["status"], "stopped")
        self.assertFalse(any(self.s.b["legs"].values()))
        self.assertIn("對帳完成", self.s.view()["probe"][-1])
        self.restart()
        self.cmd()
        self.assertEqual(len(self.ex.orders), 3, self.s.error)

    def test_probe_needs_preview_current_spec_flat_and_risk(self):
        with self.assertRaises(Blocked):
            self.cmd("probe", "只試最小一筆")
        self.cmd("preview", "")
        self.ex.minimum = "2"
        with self.assertRaises(Blocked):
            self.cmd("probe", "只試最小一筆")
        self.ex.eq = "99"
        with self.assertRaises(Blocked):
            self.cmd("preview", "")
        self.ex.eq = "10000"
        self.ex.pos["ADA-USDT-SWAP"] = 1
        with self.assertRaises(Blocked):
            self.cmd("preview", "")
        self.assertFalse(self.ex.orders)

    def test_probe_lost_result_restart_no_second_open(self):
        self.cmd("preview", "")
        self.ex.fault = "lost"
        self.cmd("probe", "只試最小一筆")
        self.ex.fault = "delay"
        self.restart()
        self.assertTrue(self.s.view()["pending"])
        self.assertEqual(len(self.ex.orders), 1)
        self.ex.fault = ""
        self.cmd("flatten", "全平模擬盤")
        self.settle()
        self.assertEqual(len(self.ex.orders), 2)
        self.assertEqual(self.s.actual, {})

    def test_review_5_both_queries_paginate(self):
        for count in (99, 100, 101):
            with self.subTest(count=count):
                self.root = self.root / str(count)
                self.root.mkdir()
                self.ex = Exchange()
                self.restart()
                self.start()
                f = self.ex.fills.pop()
                size = int(f["fillSz"])
                self.assertGreaterEqual(size, count)
                self.ex.fills.extend(dict(f, tradeId=str(i+101), billId=str(i+1),
                                          fillSz=str(size-count+1 if i == 0 else 1)) for i in range(count))
                self.cmd("flatten", "全平模擬盤")
                self.settle()
                self.assertEqual(len(self.s.b["fills"]), count + 1, self.s.error)
                self.assertFalse(any(self.ex.pos.values()))

    def test_review_5_repeated_page_keeps_ticket(self):
        self.start()
        page = [dict(self.ex.fills[0], tradeId=str(i), billId=str(i), fillSz="1") for i in range(100, 0, -1)]
        get = self.ex.client.get
        with patch.object(self.ex.client, "get", lambda path, **kw: page if path == FILLS else get(path, **kw)):
            self.s.run_once()
        self.assertIn("分頁", self.s.error)
        self.assertIsNotNone(self.s.b["pending"])
        self.assertEqual(len(self.ex.orders), 1)

    def test_review_5_ts_window_uses_record_time(self):
        self.start()
        self.ex.fills[0]["ts"] = str(self.ex.now + 200)
        self.s.command("stop", {})
        self.ex.now += 1000
        self.s.command("refresh", {})
        self.ex.now += 3 * DAY - 60000 - 900
        self.s.command("refresh", {})
        self.assertIsNotNone(self.s.actual, self.s.error)
        self.assertEqual(next(iter(self.s.b["fills"].values()))["ts"], self.ex.fills[0]["ts"])

    def test_review_6_midnight_during_quotes(self):
        self.start()
        self.ex.now = 20001 * DAY - 100
        quotes = self.ex.client.quotes

        def cross(symbols, now):
            self.ex.now += 150
            self.ex.mark = "101"
            return quotes(symbols, now)

        with patch.object(self.ex.client, "quotes", cross):
            self.s.run_once()
        self.assertEqual(len(self.ex.orders), 1)
        self.s.run_once()
        self.assertEqual(self.s.b["day"], 20001)
        self.assertEqual(self.s.b["status"], "running")
        self.settle()
        orders = list(self.ex.orders.values())
        self.assertEqual([(o["instId"], o["side"], o["sz"]) for o in orders[:3]], [
            ("ADA-USDT-SWAP", "buy", "183"),
            ("ADA-USDT-SWAP", "sell", "2"),
            ("AVAX-USDT-SWAP", "buy", "181"),
        ])
        self.assertTrue(orders[1]["reduceOnly"])
        self.assertEqual(self.ex.pos["AVAX-USDT-SWAP"], 181)

    def test_review_6_midnight_during_post_wait(self):
        self.start()
        self.ex.now = 20001 * DAY - 100
        with patch("catos.demo_trial.monotonic_ns", side_effect=[0, 250_000_000]):
            self.s.run_once()
        self.assertEqual(len(self.ex.orders), 1)
        self.assertIsNone(self.s.b["pending"])

    def test_review_6_taipei_boundary_during_post_wait(self):
        self.start()
        self.ex.now = 20001 * DAY - 28_800_000 - 100
        with patch("catos.demo_trial.monotonic_ns", side_effect=[0, 250_000_000]):
            self.s.run_once()
        self.assertEqual(len(self.ex.orders), 1)
        self.assertIsNone(self.s.b["pending"])
        self.ex.now += 200
        self.s.run_once()
        self.assertEqual(self.s.b["basis"]["time"], self.ex.now)
        self.assertEqual(len(self.ex.orders), 2)

    def test_review_3_stopped_soft_next_day(self):
        self.start()
        self.s.command("stop", {})
        self.ex.now += DAY
        self.s.command("refresh", {})
        self.ex.eq = "9500"
        self.s.command("refresh", {})
        self.assertTrue(self.s.b["soft"])
        self.assertFalse(self.s.b["hard"])
        self.assertEqual(len(self.ex.orders), 1)

    def test_delay_no_duplicate_even_after_reconnect(self):
        self.start()
        self.ex.fault = "delay"
        self.s.run_once()
        self.assertTrue(self.s.b["pending"])
        self.assertEqual(self.s.b["status"], "stopped")
        self.ex.fault = ""
        self.restart()
        self.assertEqual(own_positions(self.s.b), self.ex.pos)
        self.cmd()
        self.assertEqual(len([o for o in self.ex.orders.values() if o["instId"] == self.ex.fills[0]["instId"]]), 1)

    def test_manual_round_trip_does_not_block_flatten(self):
        self.start()
        self.ex.fills.append(dict(self.ex.fills[0], tradeId="991", ordId="991", clOrdId="other"))
        self.cmd("flatten", "全平模擬盤")
        self.assertEqual(len(self.ex.orders), 2)
        self.settle()
        self.assertTrue(self.s.view()["complete"])

    def test_changed_uid_blocks_start_and_flatten(self):
        self.ex.uid = "44"
        self.cmd()
        self.assertIn("UID", self.s.error)
        self.cmd("flatten", "全平模擬盤")
        self.assertFalse(self.ex.orders)
        with self.assertRaises(Blocked):
            self.s.command("connect", {}, self.ex.client)

    def test_partial_then_older_zero_cannot_erase_evidence(self):
        self.ex.fault = "partial"
        self.start()
        self.s.run_once()
        seen = self.s.b["pending"]["seen"]
        self.assertTrue(seen)
        self.ex.fault = "missing"
        next(iter(self.ex.orders.values())).update(state="canceled", uTime="1", accFillSz="0")
        self.restart()
        self.assertEqual(self.s.b["pending"]["seen"], seen)
        self.assertIn("倒退", self.s.error)
        self.assertEqual(len(self.ex.orders), 1)

    def test_no_stale_flat_snapshot(self):
        self.assertIsNotNone(self.s.view()["updated"])
        self.ex.pos[ALL_10_SWAPS[0]] = 1
        self.s.command("refresh", {})
        self.assertIsNone(self.s.view()["updated"])
        self.assertIsNone(self.s.view()["equity"])
        self.assertIn("部位", self.s.error)

    def test_gap_pending_and_live_never_trade(self):
        for fault in ("gap", "live", "pending"):
            self.ex.fault = fault
            self.cmd()
            self.assertFalse(self.ex.orders)
            self.assertTrue(self.s.error)
            self.ex.fault = ""
            self.s.command("refresh", {})

    def test_stop_and_hard_lock_persist(self):
        self.start()
        stale = self.s.view()
        self.s.command("stop", {})
        self.restart()
        self.assertEqual(self.s.b["status"], "stopped")
        with self.assertRaises(Blocked):
            self.s.command("start", dict(stale, confirm="啟動模擬盤"))
        self.ex.eq = "9499"
        self.cmd()
        self.assertTrue(self.s.b["soft"])
        self.assertTrue(all(o["reduceOnly"] for o in list(self.ex.orders.values())[1:]))
        self.ex.eq = "8900"
        self.s.run_once()
        self.assertTrue(self.s.b["hard"])
        self.assertTrue(list(self.ex.orders.values())[-1]["reduceOnly"])
        self.s.run_once()
        self.restart()
        with self.assertRaises(Blocked):
            self.cmd()
        self.assertFalse(any(self.ex.pos.values()))

    def test_wrong_id_and_blank_fee_cannot_finalize(self):
        self.start()
        f = self.ex.fills[0]
        order = next(iter(self.ex.orders.values()))
        order["ordId"] = "111"
        self.s.run_once()
        self.assertTrue(self.s.b["pending"])
        order["ordId"] = f["ordId"]
        f["fee"] = ""
        self.restart()
        self.assertTrue(self.s.b["pending"])
        self.assertFalse(self.s.view()["fills"])
        f["fee"] = "0.07"
        self.s.command("refresh", {})
        self.assertEqual(self.s.view()["fills"][0]["fee"], "0.07")
        self.assertEqual(len(self.ex.orders), 1)

    def test_stop_during_final_check_prevents_post(self):
        def stop():
            self.s.halt.set()
            return self.s.b["uid"]
        with patch.object(self.ex.client, "identity", side_effect=stop):
            self.cmd()
        self.assertFalse(self.ex.orders)
        self.assertIsNone(self.s.b["pending"])

    def test_wire_forces_demo_at_tls_boundary(self):
        self.start()
        payload = self.s.b["pending"]["payload"]
        with patch("http.client.HTTPSConnection") as tls:
            tls.return_value.getresponse.return_value.read.return_value = b"{}"
            for wrong in (dict(tag="other"), dict(instId="BTC-USDT"), dict(tdMode="isolated")):
                with self.assertRaises(Blocked):
                    DemoWire().send("POST", ORDER, {}, json.dumps(dict(payload, **wrong)).encode())
            tls.assert_not_called()
            DemoWire().send("POST", ORDER, {"X-Simulated-Trading": "0"}, json.dumps(payload).encode())
            self.assertEqual(tls.call_args.args[:2], ("openapi.okx.com", 443))
            self.assertEqual(tls.return_value.request.call_args.kwargs["headers"], {"x-simulated-trading": "1"})

    def test_http_only_memory_and_same_origin(self):
        origin = "http://127.0.0.1:19982"
        with patch.object(workspace_api, "ROOT", self.root), patch("catos.demo_sync.SyncClient", return_value=self.ex.client):
            c = TestClient(workspace_api.create_app(), base_url=origin)
            data = dict(key="dummy", secret="secret-for-test", passphrase="offline", confirm="專用模擬帳戶")
            self.assertEqual(c.post("/api/demo/connect", json=data).status_code, 403)
            c.headers["origin"] = origin
            self.assertEqual(c.get("/api/workspace/demo-trial").status_code, 404)
            for action in ("check", "snapshot", "enable", "stop", "trial", "flatten"):
                self.assertEqual(c.post("/api/workspace/demo-trial/" + action, json={}).status_code, 404)
            resp = c.post("/api/demo/connect", json=data)
            self.assertTrue(resp.json()["connected"])
            self.assertNotIn("secret-for-test", resp.text)
            c2 = TestClient(workspace_api.create_app(), base_url=origin)
            self.assertFalse(c2.get("/api/demo").json()["connected"])
            self.assertFalse(any(b"secret-for-test" in p.read_bytes() for p in self.root.rglob("*.sqlite3")))

    def test_manual_fill_without_client_id_does_not_block_flatten(self):
        self.start()
        self.ex.fills.append(dict(self.ex.fills[0], clOrdId="", tradeId="98", ordId="98"))
        self.cmd("flatten", "全平模擬盤")
        self.restart()
        self.cmd("flatten", "全平模擬盤")
        self.assertTrue(self.s.view()["complete"])
        self.assertEqual(len(self.ex.orders), 2)

    def test_hard_and_manual_exit_without_quotes(self):
        for hard in (False, True):
            self.root = self.root / "next"
            self.root.mkdir()
            self.ex = Exchange()
            self.restart()
            self.start()
            with patch.object(self.ex.client, "quotes", side_effect=TimeoutError):
                if hard:
                    self.ex.eq = "8100"
                    self.s.run_once()
                else:
                    self.cmd("flatten", "全平模擬盤")
                self.assertEqual(len(self.ex.orders), 2, self.s.error)
                self.assertTrue(list(self.ex.orders.values())[-1]["reduceOnly"])
                self.s.run_once()
                self.assertFalse(any(self.ex.pos.values()))
                self.assertIsNone(self.s.view()["strategies"][0]["pnl"])

    def test_stale_equity_and_missing_basis(self):
        self.start()
        with patch.object(self.ex.client, "account_snapshot",
                          return_value=dict(usdt_eq=D("10000"), u_time=self.ex.now-300000, mgn_ratio=D(10))):
            self.s.run_once()
        self.assertIn("餘額", self.s.error)
        self.s.b["basis"] = None
        self.s.save()
        self.restart()
        self.assertIn("基準", self.s.error)
        self.assertEqual(len(self.ex.orders), 1)

    def test_lag_after_reduction_only_blocks_that_exit(self):
        self.start()
        self.s.run_once()
        self.assertEqual(len(self.ex.orders), 2)
        prior = dict(self.ex.pos)
        self.cmd("flatten", "全平模擬盤")
        with patch.object(self.ex.client, "positions_net", return_value=prior):
            self.s.run_once()
        self.assertTrue(self.s.view()["closing"] and self.s.view()["pending"])
        self.assertNotIn("foreign", self.s.b)
        self.assertEqual(len(self.ex.orders), 4)
        self.assertEqual(len({p["instId"] for p in self.ex.orders.values() if p["reduceOnly"]}), 2)
        self.restart()
        self.cmd("flatten", "全平模擬盤")
        self.s.run_once()
        self.assertEqual(len(self.ex.orders), 4)
        self.assertFalse(any(self.ex.pos.values()))
        self.assertNotIn("foreign", self.s.b)


class StressTests(unittest.TestCase):
    @staticmethod
    def memory():
        from contextlib import nullcontext
        from types import SimpleNamespace

        state = {"demo": '{"status": "new"}'}
        return SimpleNamespace(_connect=nullcontext,
                               _kv_set=lambda _, k, v: state.update({k: json.dumps(v)}),
                               _kv_get=lambda _, k: json.loads(state[k]))

    def test_shuffled_reports_and_lost_responses(self):
        from itertools import permutations

        for seed in range(96):
            rng = random.Random(seed)
            db, ex = self.memory(), Exchange()

            def boot():
                supervisor = Supervisor(db)
                supervisor.command("connect", dict(confirm="專用模擬帳戶"), ex.client)
                return supervisor

            s = boot()
            s.command("preview", s.view())
            ex.fault = "51121"
            s.command("probe", dict(s.view(), confirm="只試最小一筆"))
            p = s.b["pending"]["payload"]
            sym, cid = p["instId"], p["clOrdId"]
            if seed % 2:
                s = boot()
            ex.fault = ""
            ex.route(ORDER, {}, p)
            route, visible = ex.route, set()

            def reports(path, params, body):
                if path == ORDER and body is None and "order" not in visible:
                    raise TimeoutError
                if path == FILLS and "fills" not in visible or path.endswith("/positions") and "pos" not in visible:
                    return []
                return route(path, params, body)

            with patch.object(ex, "route", reports):
                s = boot()
                sequence = list(permutations(("order", "fills", "pos")))[seed // 2 % 6]
                for item in sequence:
                    actions = ["restart", "offline", "refresh", "flatten", "delay"]
                    rng.shuffle(actions)
                    for action in actions:
                        ex.fault = action if action in ("delay", "offline") else ""
                        if action == "restart":
                            s = boot()
                        elif action == "flatten":
                            s.command("flatten", dict(s.view(), confirm="全平模擬盤"))
                            if s.b["status"] == "running":
                                s.command("stop", {})
                        else:
                            s.command("refresh", {})
                        v = s.view()
                        self.assertTrue(v["pending"] and v["closing"], (seed, action, v))
                        self.assertFalse(v["complete"])
                        self.assertIn(cid, [r["cid"] for r in v["checks"]] + [r["payload"]["clOrdId"] for r in s.b["orders"]])
                        self.assertNotIn("foreign", s.b)
                        self.assertFalse(any(r["reason"] == "已核實空倉" for r in v["exits"]))
                        self.assertTrue(all(r["actual"] is None for r in v["rows"]))
                        self.assertIn((len(ex.orders), ex.pos[sym]), ((1, 1), (2, 0)))
                        self.assertTrue(all(o["reduceOnly"] for o in list(ex.orders.values())[1:]))
                    visible.add(item)
            ex.fault = ""
            s = boot()
            s.command("flatten", dict(s.view(), confirm="全平模擬盤"))
            s.run_once()
            self.assertEqual([o["reduceOnly"] for o in ex.orders.values()], [False, True])
            self.assertEqual((ex.pos[sym], s.actual), (0, {}))
            self.assertFalse(boot().view()["pending"])

    def test_random_restarts_and_execution(self):
        source = Exchange()
        markets = {}
        for _ in range(2):
            markets[source.now // DAY] = source.client.market(source.now // DAY)
            source.now += DAY
        faults = ["delay", "duplicate", "lost", "partial", "shrink", "offline", "restart", "missing", ""]
        counts = dict.fromkeys(faults, 0)
        for seed in range(128):
            rng = random.Random(seed)
            engine, ex = self.memory(), Exchange()
            ex.client.market = markets.__getitem__
            s = Supervisor(engine)
            s.command("connect", dict(confirm="專用模擬帳戶"), ex.client)
            s.command("start", dict(s.view(), confirm="啟動模擬盤"))
            self.assertTrue(all(s.b["legs"][sid] for sid in IDS))
            for step in range(24):
                ex.now += 1000
                if step == 12:
                    ex.now += DAY
                    ex.mark = str(rng.randrange(95, 106))
                fault = rng.choice(faults)
                ex.fault = fault
                counts[fault] += 1
                before, pending = len(ex.orders), s.b["pending"]
                if fault == "restart":
                    s = Supervisor(engine)
                    s.command("connect", dict(confirm="專用模擬帳戶"), ex.client)
                    self.assertEqual(s.b["status"], "stopped")
                elif s.b["status"] == "running":
                    s.run_once()
                elif s.actual is None:
                    s.command("refresh", {})
                else:
                    s.command("start", dict(s.view(), confirm="啟動模擬盤"))
                if before != len(ex.orders):
                    self.assertEqual(len(ex.orders), before + 1)
                    self.assertIsNotNone(s.b["pending"])
                    if pending:
                        self.assertTrue(any(o["payload"] == pending["payload"] for o in s.b["orders"]))
                if pending and fault in ("delay", "offline", "missing"):
                    self.assertEqual(before, len(ex.orders))
                    self.assertEqual(s.b["status"], "stopped")
                known = own_positions(s.b)
                for sym, (_, target) in targets(s.b).items():
                    # Fixed fake value=0.01 coin per contract, lot=min=1. Independent truncation oracle.
                    want = int(sum(D(leg.get(sym, "0")) for leg in s.b["legs"].values()) * 100)
                    self.assertEqual(want, target)
                    actual = ex.pos.get(sym, 0)
                    local = known.get(sym, 0)
                    ticket = s.b["pending"]
                    if ticket and ticket["payload"]["instId"] == sym:
                        self.assertIsNone(s.actual)
                        self.assertLessEqual(abs(actual - want), abs(local - want))
                        self.assertEqual(abs(actual - local), D(ex.orders[ticket["payload"]["clOrdId"]]["accFillSz"]))
                    else:
                        self.assertEqual(local, actual)
                        if s.actual is not None:
                            self.assertEqual(s.actual.get(sym, 0), actual)
                for order in ex.orders.values():
                    if order["state"] == "partially_filled":
                        order["state"] = "canceled"
            ex.fault = ""
            for _ in range(20):
                if s.b["status"] == "running":
                    s.run_once()
                elif s.actual is None:
                    s.command("refresh", {})
                else:
                    s.command("start", dict(s.view(), confirm="啟動模擬盤"))
                if s.actual is not None and s.b["status"] == "running":
                    break
            self.assertEqual(s.b["day"], ex.now // DAY)
            self.assertEqual(s.actual, own_positions(s.b), (seed, s.error))
            self.assertEqual(s.actual, {k: v for k, v in ex.pos.items() if v})
            self.assertEqual(s.actual, {k: v for k, (_, v) in targets(s.b).items() if v})
        self.assertTrue(all(counts.values()))
