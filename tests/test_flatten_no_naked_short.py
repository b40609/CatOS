"""緊急全平不得留下裸空（2026-12-22，開源試用前修正第 1 項）。

不變量：緊急全平結束時，本引擎每一口還開著的永續空單，都要有同幣現貨蓋住；做不到全平要明確回報，
不能寫成「已完成」。期望值看假交易所端的實倉，不看程式自己的帳。零網路、只寫暫存目錄。
"""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from catos_lite import okx_demo_broker as odb
from catos_lite.broker import OrderResult, PaperBroker
from catos_lite.config import LitePortfolioConfig
from catos_lite.demo_instances import PortfolioScheduler, emergency_flatten_instances
from catos_lite.reconciler import ReconcileConfig, RiskState, reconcile_targets
from tests.test_catos_lite_cut2 import FakeOkxDemoSender

D = Decimal
ZERO = D(0)
SPOT, SWAP = "DOGE-USDT", "DOGE-USDT-SWAP"
DOGE_CT = D(1000)  # 假交易所的 DOGE 永續合約面值


# ---------------------------------------------------------------- reconcile_targets（Paper 與調倉中觸發）


class _SwapBuybackBroker(PaperBroker):
    """永續買回只成交 ``ratio`` 比例；其餘照 PaperBroker。"""

    def __init__(self, *, ratio: Decimal, state: str = "REJECTED", **kw):
        super().__init__(**kw)
        self.ratio, self.fail_state = ratio, state

    def place_market(self, *, inst_id, side, qty, cl_ord_id, reduce_only=False):
        if inst_id.endswith("-SWAP") and side == "buy" and self.ratio < 1:
            filled = qty * self.ratio
            if filled > ZERO:
                super().place_market(inst_id=inst_id, side=side, qty=filled, cl_ord_id=cl_ord_id + "f", reduce_only=reduce_only)
            return OrderResult(cl_ord_id, inst_id, side, "market", qty, filled, self.prices[inst_id], ZERO, self.fail_state, reason="51000")
        return super().place_market(inst_id=inst_id, side=side, qty=qty, cl_ord_id=cl_ord_id, reduce_only=reduce_only)


class ReconcilerEmergencyFlattenTests(unittest.TestCase):
    def _run(self, broker, positions: dict[str, str], **cfg):
        broker.positions_qty.update({k: D(v) for k, v in positions.items()})
        return reconcile_targets(
            broker, [], config=ReconcileConfig(run_key="nn", **cfg),
            risk_state=RiskState("2026-12-22", D(10000), hard_latched=True),
        )

    @staticmethod
    def _broker(ratio: str, state: str = "REJECTED") -> _SwapBuybackBroker:
        prices = {SPOT: D(1), SWAP: D(1), "BTC-USDT": D(100), "BTC-USDT-SWAP": D(100)}
        return _SwapBuybackBroker(ratio=D(ratio), state=state, prices=prices, initial_cash_usdt=D(10000))

    def _assert_covered(self, broker, coin: str = "DOGE"):
        spot = broker.positions_qty.get(f"{coin}-USDT", ZERO)
        swap = broker.positions_qty.get(f"{coin}-USDT-SWAP", ZERO)
        self.assertGreaterEqual(spot + swap, ZERO, f"裸空：現貨 {spot}、永續 {swap}")

    def test_missing_or_partial_short_report_keeps_unseen_hedge(self):
        for visible in ("0", "-500"):
            with self.subTest(visible=visible):
                broker = self._broker("1", "FILLED")
                result = self._run(broker, {SPOT: "1000", SWAP: visible},
                                   owned_qty={SPOT: D("1000"), SWAP: D("-1000")})
                self.assertTrue(result.halted)
                self.assertEqual(broker.positions_qty[SPOT], D("1000") + D(visible))

    def test_rejected_buyback_keeps_the_hedge_spot_and_reports_failure(self):
        b = self._broker("0")
        out = self._run(b, {SPOT: "2000", SWAP: "-2000"})
        self._assert_covered(b)
        self.assertEqual(b.positions_qty, {SPOT: D(2000), SWAP: D(-2000)})
        self.assertTrue(out.halted, "沒平掉就要回報停機，不能當成功")
        self.assertIn("flatten_incomplete", out.halt_reason)
        self.assertIn(SWAP, out.halt_reason)
        self.assertTrue(any(a.startswith(f"HEDGE_SPOT_SELL_BLOCKED:{SPOT}") for a in out.alerts), out.alerts)

    def test_partial_buyback_sells_only_the_uncovered_spot(self):
        b = self._broker("0.25", "CANCELED")
        out = self._run(b, {SPOT: "2000", SWAP: "-2000"})
        self._assert_covered(b)
        self.assertEqual(b.positions_qty, {SPOT: D(1500), SWAP: D(-1500)})
        self.assertTrue(out.halted)

    def test_directional_short_larger_than_the_hedge_keeps_all_spot(self):
        """收租空單加方向空單疊在同一口永續：沒買回時現貨一點都不能賣。"""
        b = self._broker("0")
        self._run(b, {SPOT: "2000", SWAP: "-5000"})
        self.assertEqual(b.positions_qty[SPOT], D(2000))

    def test_isolated_swap_short_keeps_its_hedge_spot(self):
        """倉差隔離的永續不送單，所以它的現貨對沖也要留著。"""
        b = self._broker("1")
        out = self._run(b, {SPOT: "2000", SWAP: "-2000"}, excluded_insts=frozenset({SWAP}))
        self._assert_covered(b)
        self.assertTrue(out.halted)

    def test_one_failed_coin_does_not_hold_back_the_others(self):
        b = self._broker("1")
        real = b.place_market

        def place(**k):
            if k["inst_id"] == SWAP and k["side"] == "buy":
                return OrderResult(k["cl_ord_id"], SWAP, "buy", "market", k["qty"], ZERO, ZERO, ZERO, "REJECTED")
            return real(**k)

        b.place_market = place
        self._run(b, {SPOT: "2000", SWAP: "-2000", "BTC-USDT": "3", "BTC-USDT-SWAP": "-3"})
        self.assertEqual(b.positions_qty, {SPOT: D(2000), SWAP: D(-2000)})

    def test_foreign_short_does_not_lock_our_own_spot(self):
        """不歸本引擎的永續空單不是我們的對沖：自己的現貨照樣清掉。"""
        b = self._broker("1")
        out = self._run(b, {SPOT: "2000", SWAP: "-5000"}, owned_qty={SPOT: D(2000)})
        self.assertEqual(b.positions_qty, {SWAP: D(-5000)})
        self.assertFalse(out.halted)

    def test_dry_run_plans_the_full_exit(self):
        b = self._broker("0")
        out = self._run(b, {SPOT: "2000", SWAP: "-2000"}, dry_run=True)
        self.assertEqual([(p.inst_id, p.side, p.qty) for p in out.planned_orders], [(SWAP, "buy", D(2000)), (SPOT, "sell", D(2000))])
        self.assertFalse(out.halted)

    def test_clean_flatten_still_reports_success(self):
        b = self._broker("1")
        out = self._run(b, {SPOT: "2000", SWAP: "-2000"})
        self.assertEqual(b.positions_qty, {})
        self.assertFalse(out.halted)


# ---------------------------------------------------------------- flatten_demo_account（OKX 模擬盤）


class _FaultySender(FakeOkxDemoSender):
    """假 OKX：``swap_buy`` = ok / reject / half；``cancel_dead`` 讓撤單永遠停在 live。"""

    swap_buy = "ok"
    cancel_dead = False
    hide_positions = False

    def send(self, method, target, headers, body):
        path = target.split("?", 1)[0]
        if self.hide_positions and path == "/api/v5/account/positions":
            return 200, b'{"code":"0","data":[]}'
        payload = json.loads(body.decode("utf-8")) if body else {}
        is_buyback = (
            method == "POST" and path == "/api/v5/trade/order"
            and payload.get("instId", "").endswith("-SWAP") and payload.get("side") == "buy"
        )
        if is_buyback and self.swap_buy == "reject":
            self.requests.append({"method": method, "target": target, "headers": dict(headers), "payload": payload})
            return 200, json.dumps({
                "code": "1", "msg": "All operations failed",
                "data": [{"clOrdId": payload["clOrdId"], "sCode": "51008", "sMsg": "Insufficient margin"}],
            }).encode()
        if is_buyback and self.swap_buy == "half":
            half = {**payload, "sz": str(D(payload["sz"]) / 2)}
            res = super().send(method, target, headers, json.dumps(half).encode())
            self.orders_by_cl[payload["clOrdId"]]["state"] = "canceled"
            return res
        if path == "/api/v5/trade/cancel-order" and self.cancel_dead:
            self.requests.append({"method": method, "target": target, "headers": dict(headers), "payload": payload})
            return 200, json.dumps({"code": "0", "data": [{"sCode": "0"}]}).encode()
        return super().send(method, target, headers, body)


class DemoFlattenTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        self.sender = _FaultySender(equity_usdt="10000")
        self.store = odb.DemoExecutionStore(self.root / "store")
        self.broker = odb.OkxDemoBroker(
            odb.DemoCredentials("K", "S", "P"), sender=self.sender, post_only_wait_s=0.0, sleep=lambda _s: None
        )
        self.broker.bind_store(self.store)

    def _open_carry(self, qty: str = "2000"):
        self.broker.place_market(inst_id=SPOT, side="buy", qty=D(qty), cl_ord_id="opsp1")
        self.broker.place_market(inst_id=SWAP, side="sell", qty=D(qty), cl_ord_id="opsw1")

    def _book(self) -> tuple[Decimal, Decimal]:
        return (
            self.sender.spot_balances.get("DOGE", ZERO),
            self.sender.positions_contracts.get(SWAP, ZERO) * DOGE_CT,
        )

    def _assert_covered(self):
        spot, swap = self._book()
        self.assertGreaterEqual(spot + swap, ZERO, f"裸空：現貨 {spot}、永續 {swap}")

    def _last_events(self) -> list[dict]:
        return self.store.get_history(limit=10)["events"]

    def test_empty_positions_cannot_erase_ledger_or_release_spot_hedge(self):
        self._open_carry()
        self.sender.hide_positions = True
        result = odb.flatten_demo_account(self.broker, self.store)
        self.assertFalse(result["ok"], result)
        self.assertEqual(self._book(), (D(2000), D(-2000)))
        self.assertEqual(D(result["remaining_positions"][SWAP]), D(-2000))
        self.assertFalse(any("已完成本組合引擎" in e["title"] for e in self._last_events()))
        self.sender.hide_positions = False
        self.assertTrue(odb.flatten_demo_account(self.broker, self.store)["ok"])
        self.assertEqual(self._book(), (ZERO, ZERO))

    def test_rejected_buyback_keeps_spot_and_reports_failure_then_recovers(self):
        self._open_carry()
        self.sender.swap_buy = "reject"
        res = odb.flatten_demo_account(self.broker, self.store)
        self._assert_covered()
        self.assertEqual(self._book(), (D(2000), D(-2000)))
        self.assertFalse(res["ok"])
        self.assertIn("flatten_incomplete", res["halt_reason"])
        self.assertEqual({k: D(v) for k, v in res["hedge_spot_held"].items()}, {SPOT: D(2000)})
        self.assertEqual({k: D(v) for k, v in res["remaining_positions"].items()}, {SPOT: D(2000), SWAP: D(-2000)})
        failed = [o for o in res["executed_orders"] if o["inst_id"] == SWAP]
        self.assertIn("51008", failed[0]["reason"], "交易所的拒單原因要帶出來")
        titles = [e["title"] for e in self._last_events()]
        self.assertFalse(any("已完成本組合引擎" in t for t in titles), titles)
        self.assertTrue(any("未完成" in t for t in titles), titles)

        # 下一輪買回恢復：兩腿都清掉並回報成功
        self.sender.swap_buy = "ok"
        again = odb.flatten_demo_account(self.broker, self.store)
        self.assertTrue(again["ok"], again)
        self.assertEqual(self._book(), (ZERO, ZERO))
        self.assertEqual(again["hedge_spot_held"], {})

    def test_partial_buyback_sells_only_the_uncovered_spot(self):
        self._open_carry()
        self.sender.swap_buy = "half"
        res = odb.flatten_demo_account(self.broker, self.store)
        self._assert_covered()
        self.assertEqual(self._book(), (D(1000), D(-1000)))
        self.assertFalse(res["ok"])

    def test_unattributed_short_from_an_unresolved_order_keeps_spot(self):
        """開空單送出後狀態不明、帳上沒有它，但交易所真的成交了：看起來像外部部位，其實是我們的對沖。"""
        self.broker.place_market(inst_id=SPOT, side="buy", qty=D(2000), cl_ord_id="opsp1")
        self.store.register_order_intent("opsw1", SWAP, "sell", "market", D(2000))
        self.store.record_order(OrderResult("opsw1", SWAP, "sell", "market", D(2000), ZERO, ZERO, ZERO, "UNKNOWN"))
        self.sender.positions_contracts[SWAP] = D(-2)
        self.sender.order_query_50013 = True
        res = odb.flatten_demo_account(self.broker, self.store)
        self._assert_covered()
        self.assertEqual(self._book(), (D(2000), D(-2000)))
        self.assertFalse(res["ok"])
        self.assertTrue(res["unresolved_orders"], res)

    def test_resting_short_order_that_cannot_be_cancelled_keeps_spot(self):
        """殘留的永續賣單撤不掉：之後還會成交，現貨要先留著。"""
        self.broker.place_market(inst_id=SPOT, side="buy", qty=D(2000), cl_ord_id="opsp1")
        self.store.register_order_intent("rest1", SWAP, "sell", "post_only", D(2000))
        live = {"instId": SWAP, "clOrdId": "rest1", "side": "sell", "state": "live", "accFillSz": "0", "avgPx": "0", "fee": "0", "feeCcy": "USDT"}
        self.sender.orders_by_cl["rest1"] = live
        self.sender.pending_orders = [live]
        self.sender.cancel_dead = True
        res = odb.flatten_demo_account(self.broker, self.store)
        self.sender.positions_contracts[SWAP] = D(-2)  # 掛單事後成交
        self._assert_covered()
        self.assertFalse(res["ok"])
        self.assertEqual(res["canceled_orders"], 0, "沒確認撤掉的不能算已撤單")

    def _locked_scheduler(self, notes: list[tuple[str, str]]) -> PortfolioScheduler:
        ks = self.root / "ks.jsonl"
        ks.write_text(json.dumps({"action": "engage", "reason": "t"}) + "\n", encoding="utf-8")
        return PortfolioScheduler(
            work_dir=self.root,
            get_store=lambda: self.store,
            get_instances=dict,
            run_rebalance=lambda _t: self.fail("鎖定時不得調倉"),
            refresh_account=dict,
            notify=lambda title, body: notes.append((title, body)),
            kill_switch_engaged=lambda: True,
            emergency_flatten=lambda reason, engage: emergency_flatten_instances(
                self.broker, self.store, config=LitePortfolioConfig(), reason=reason, kill_switch_path=ks, engage_kill_switch=engage
            ),
        )

    def test_scheduler_flattens_a_short_the_ledger_does_not_know_yet(self):
        """帳上空白、但有一筆自己的賣單狀態不明而且真的成交了：總開關鎖住時也要去查清楚並平掉。"""
        self.store.register_order_intent("dirsw1", SWAP, "sell", "market", D(2000))
        self.store.record_order(OrderResult("dirsw1", SWAP, "sell", "market", D(2000), ZERO, ZERO, ZERO, "UNKNOWN"))
        self.sender.positions_contracts[SWAP] = D(-2)
        self.sender.orders_by_cl["dirsw1"] = {
            "instId": SWAP, "clOrdId": "dirsw1", "side": "sell", "state": "filled", "accFillSz": "2",
            "avgPx": "0.2", "fee": "0", "feeCcy": "USDT",
        }
        did = self._locked_scheduler([]).tick(datetime(2026, 12, 22, 3, 0, tzinfo=UTC))
        self.assertEqual(self._book()[1], ZERO, "裸空還在")
        self.assertEqual(did, "emergency:kill_switch_engaged:ok")

    def test_scheduler_notification_says_the_spot_is_kept(self):
        self._open_carry()
        self.sender.swap_buy = "reject"
        notes: list[tuple[str, str]] = []
        did = self._locked_scheduler(notes).tick(datetime(2026, 12, 22, 3, 0, tzinfo=UTC))
        self.assertEqual(did, "emergency:kill_switch_engaged:incomplete")
        self._assert_covered()
        self.assertTrue(notes)
        self.assertIn("未完成", notes[-1][0])
        self.assertIn(SPOT, notes[-1][1])


if __name__ == "__main__":
    unittest.main()
