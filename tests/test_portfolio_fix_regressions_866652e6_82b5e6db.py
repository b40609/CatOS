"""錢路徑歷史修正回歸測試：補齊 866652e6 與 82b5e6db 的單元與跨行程鎖驗證。

涵蓋範圍（不修改 catos_lite/ 正式程式碼）：
1. commit 866652e6（catos_lite/okx_demo_broker.py:2839-2860）：
   - GET /api/v5/trade/order 回 HTTP 200 空陣列（order_not_found）時，SUBMITTING 委託維持 0 秒等待期，
     在 orders-pending 與 fills 皆無紀錄且掛單頁未滿 100 筆下，立即結案為 CANCELED (intent_never_landed)，
     並相容 record=False（R2-B2 dry-run 預演投影不寫庫）。
   - 同一空陣列路徑下，UNKNOWN 與 LIVE 委託仍強制要求 FILLS_CONFIRM_MIN_AGE_S（600 秒）等待期。
   - 空陣列路徑下若 orders-pending 滿 100 筆或 fills 已有成交，SUBMITTING 仍受保護不丟帳。
2. commit 82b5e6db（catos_lite/demo_instances.py:1628, 1637-1640；catos_lite/okx_demo_broker.py:1259）：
   - PortfolioScheduler.stop() 等候執行中調倉執行緒逾時（join 5 秒後仍 is_alive）時，絕不釋放 scheduler.lock，
     同行程與跨子行程皆無法啟動第二個寫入者；待調倉結束後再次 stop() 才釋放鎖。
   - PortfolioScheduler.start() 會先清除 _stop 事件，同一實例在乾淨 stop() 後再次 start() 能持續運作而不立即退出。
   - GET /api/v5/trade/order 因 50013 退回 _infer_order_from_fills 時，若 orders-pending 回滿 FILLS_PAGE_LIMIT（100 筆），
     即使前 100 筆不含該 clOrdId 且已逾 10 分鐘無成交，仍拒絕結案並保留 UNKNOWN，降至 99 筆才結案為 CANCELED。
"""

from __future__ import annotations

from tests.legacy_exchange import setUpModule  # noqa: F401
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from decimal import Decimal
from pathlib import Path

from catos_lite.broker import OrderResult
from catos_lite.demo_instances import PortfolioScheduler
from catos_lite.okx_demo_broker import (
    FILLS_PAGE_LIMIT,
    DemoExecutionStore,
    OkxDemoBroker,
    reconcile_unresolved_demo_orders,
)
from tests.test_catos_lite_phase_a import _creds, _instances
from tests.test_redteam_fable_prelive import _backdate_orders
from tests.test_redteam_fable_prelive_fixes import _db_dump, _EdgeOkxSender

D = Decimal
ZERO = D("0")
REPO = Path(__file__).resolve().parents[1]


class _ConfigurablePendingOkxSender(_EdgeOkxSender):
    """在 _EdgeOkxSender 基礎上支援注入任意筆數的陌生 orders-pending 列（用於驗證 100 筆滿頁保護）。"""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.extra_pending_rows: list[dict[str, str]] = []

    def send(self, method, target, headers, body):
        path = target.split("?", 1)[0]
        if path == "/api/v5/trade/orders-pending":
            code, raw = super().send(method, target, headers, body)
            doc = json.loads(raw.decode("utf-8"))
            doc["data"] = list(doc.get("data") or []) + list(self.extra_pending_rows)
            return code, json.dumps(doc).encode("utf-8")
        return super().send(method, target, headers, body)


class SubmittingEmptyListZeroWaitRegressionTests(unittest.TestCase):
    """對應 commit 866652e6：空陣列查無委託下 SUBMITTING 無等待期契約與 UNKNOWN/LIVE 600s 隔離。"""

    def test_empty_list_not_found_closes_fresh_submitting_immediately_in_dry_run_and_live(self):
        with tempfile.TemporaryDirectory() as td:
            sender = _ConfigurablePendingOkxSender(equity_usdt="10000")
            sender.empty_not_found = True
            store = DemoExecutionStore(Path(td))
            broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0, sleep=lambda _s: None)

            store.register_order_intent("mkr8666fresh", "BTC-USDT-SWAP", "buy", "post_only", D("0.02"))
            before = _db_dump(store)

            # 1) R2-B2 dry-run 預演模式（record=False）：0 秒等待即投影結案，且 SQLite 零寫入
            projected: list[OrderResult] = []
            unresolved_dry = reconcile_unresolved_demo_orders(
                broker,
                store,
                record=False,
                projected=projected,
                cancel_resting=False,
            )
            self.assertEqual(unresolved_dry, [])
            self.assertEqual(_db_dump(store), before, "record=False 不得改動帳本")
            self.assertEqual(len(projected), 1)
            self.assertEqual(
                (projected[0].cl_ord_id, projected[0].state, projected[0].reason, projected[0].filled_qty),
                ("mkr8666fresh", "CANCELED", "intent_never_landed", ZERO),
            )

            # 2) 正式對帳（record=True）：無須滿 60 秒即寫入 CANCELED (intent_never_landed)
            unresolved_live = reconcile_unresolved_demo_orders(broker, store)
            self.assertEqual(unresolved_live, [])
            self.assertEqual(store.get_unresolved_orders(), [])
            row = store.get_history(limit=5)["orders"][0]
            self.assertEqual(
                (row["cl_ord_id"], row["state"], row["reason"], D(row["filled_qty"])),
                ("mkr8666fresh", "CANCELED", "intent_never_landed", ZERO),
            )

    def test_empty_list_not_found_still_enforces_10m_grace_on_unknown_and_live(self):
        with tempfile.TemporaryDirectory() as td:
            sender = _ConfigurablePendingOkxSender(equity_usdt="10000")
            sender.empty_not_found = True
            store = DemoExecutionStore(Path(td))
            broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0, sleep=lambda _s: None)

            store.record_order(
                OrderResult("unk8666", "BTC-USDT-SWAP", "buy", "post_only", D("0.02"), ZERO, ZERO, ZERO, "UNKNOWN", reason="net_blip")
            )
            store.record_order(
                OrderResult("liv8666", "ETH-USDT-SWAP", "sell", "post_only", D("0.1"), ZERO, ZERO, ZERO, "LIVE", reason="resting")
            )

            # 剛建立（< 600 秒）：UNKNOWN 與 LIVE 即使收到空陣列也不可提早結案
            unresolved_fresh = reconcile_unresolved_demo_orders(broker, store)
            self.assertEqual(
                sorted(unresolved_fresh),
                ["BTC-USDT-SWAP:unk8666(UNKNOWN)", "ETH-USDT-SWAP:liv8666(LIVE)"],
            )
            states_fresh = {r["cl_ord_id"]: r["state"] for r in store.get_unresolved_orders()}
            self.assertEqual(states_fresh, {"unk8666": "UNKNOWN", "liv8666": "LIVE"})

            # 超過 10 分鐘（11 分鐘 > 600 秒）：兩筆才結案為 CANCELED (not_pending_no_fills)
            _backdate_orders(store, 11)
            self.assertEqual(reconcile_unresolved_demo_orders(broker, store), [])
            by_id = {r["cl_ord_id"]: r for r in store.get_history(limit=10)["orders"]}
            self.assertEqual((by_id["unk8666"]["state"], by_id["unk8666"]["reason"]), ("CANCELED", "not_pending_no_fills"))
            self.assertEqual((by_id["liv8666"]["state"], by_id["liv8666"]["reason"]), ("CANCELED", "not_pending_no_fills"))

    def test_empty_list_submitting_still_protects_full_pending_page_and_existing_fills(self):
        with tempfile.TemporaryDirectory() as td:
            sender = _ConfigurablePendingOkxSender(equity_usdt="10000")
            sender.empty_not_found = True
            store = DemoExecutionStore(Path(td))
            broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0, sleep=lambda _s: None)

            # (a) orders-pending 滿 100 筆時，不可在 0 秒把 SUBMITTING 誤判為未送達
            store.register_order_intent("sub_full_pend", "BTC-USDT-SWAP", "buy", "post_only", D("0.02"))
            sender.extra_pending_rows = [
                {"instId": "BTC-USDT-SWAP", "clOrdId": f"other{i}", "ordId": str(i), "state": "live", "side": "buy"}
                for i in range(FILLS_PAGE_LIMIT)
            ]
            self.assertEqual(reconcile_unresolved_demo_orders(broker, store), ["BTC-USDT-SWAP:sub_full_pend(SUBMITTING)"])

            # (b) 清空滿頁掛單並放入真實成交（2 張 = 0.02 BTC），空陣列查單下仍正確入帳為 FILLED
            sender.extra_pending_rows = []
            sender.fills = [
                {
                    "instId": "BTC-USDT-SWAP",
                    "clOrdId": "sub_full_pend",
                    "side": "buy",
                    "fillSz": "2",
                    "fillPx": "61000",
                    "fee": "-0.244",
                    "feeCcy": "USDT",
                }
            ]
            self.assertEqual(reconcile_unresolved_demo_orders(broker, store), [])
            self.assertEqual(store.get_owned_positions_qty(), {"BTC-USDT-SWAP": D("0.02")})


class SchedulerStopTimeoutAndPendingCapRegressionTests(unittest.TestCase):
    """對應 commit 82b5e6db：排程器停止逾時不放鎖、重啟清除 _stop、以及 fills 對帳掛單頁滿 100 筆保護。"""

    def test_stop_timeout_keeps_file_lock_across_threads_and_processes_until_worker_finishes(self):
        inst = _instances(core_tsmom_1d={"state": "running", "pending_run": True})
        entered = threading.Event()
        allow_exit = threading.Event()
        finished = threading.Event()

        with tempfile.TemporaryDirectory() as td:
            work_dir = Path(td)
            store = DemoExecutionStore(work_dir)

            def slow_rebalance(_trigger: str) -> dict:
                entered.set()
                allow_exit.wait(timeout=15.0)
                finished.set()
                return {"ok": True, "planned_orders": [], "executed_orders": []}

            def make_scheduler() -> PortfolioScheduler:
                return PortfolioScheduler(
                    work_dir=work_dir,
                    get_store=lambda: store,
                    get_instances=lambda: inst,
                    run_rebalance=slow_rebalance,
                    refresh_account=lambda: {"equity_usdt": "10000"},
                    tick_seconds=0.05,
                )

            sched1 = make_scheduler()
            # 將上次執行日設為前一天，使背景執行緒一啟動就觸發耗時動作（用 run_checked / get_run_request 最直接不看當下鐘點）
            req_fired = {"done": False}

            def one_run_request():
                if not req_fired["done"]:
                    req_fired["done"] = True
                    return {"seq": 1, "trigger": "manual", "strategy_id": "core_tsmom_1d"}
                return None

            sched1.get_run_request = one_run_request
            self.assertTrue(sched1.start())
            try:
                self.assertTrue(entered.wait(timeout=3.0), "排程器背景執行緒未如期進入調倉")

                # 調倉仍在進行中時呼叫 stop()：join(timeout=5) 逾時後必須保留檔案鎖與 owner 身分
                sched1.stop()
                self.assertTrue(sched1.owner, "執行緒仍在調倉中時 stop() 不得將 owner 清為 False")
                self.assertIsNotNone(sched1._thread)
                assert sched1._thread is not None
                self.assertTrue(sched1._thread.is_alive())

                # 同行程第二個 PortfolioScheduler 必須拿不到 scheduler.lock
                sched2 = make_scheduler()
                self.assertFalse(sched2.start(), "調倉尚未結束前，同行程第二個排程器不得取得鎖")

                # 跨子行程以真實 Windows 檔案鎖嘗試取得 scheduler.lock 亦必須回傳 False
                probe_code = (
                    "import json, sys; from pathlib import Path; "
                    "from catos_lite.process_lock import SingleInstanceLock; "
                    "lk = SingleInstanceLock(Path(sys.argv[1]) / 'scheduler.lock'); "
                    "ok = lk.acquire(purpose='probe'); "
                    "lk.release() if ok else None; "
                    "print(json.dumps({'acquired': ok}))"
                )
                child = subprocess.run(
                    [sys.executable, "-B", "-c", probe_code, str(work_dir)],
                    cwd=str(REPO),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=20,
                    check=True,
                )
                self.assertFalse(
                    json.loads(child.stdout.strip())["acquired"],
                    "調倉尚未結束前，跨行程不得取得 scheduler.lock",
                )

                # 放行調倉完成後，再次呼叫 stop() 應立即釋放鎖，隨後第二個排程器可順利接手
                allow_exit.set()
                self.assertTrue(finished.wait(timeout=3.0))
                sched1.stop()
                self.assertFalse(sched1.owner)
                self.assertIsNone(sched1._thread)

                self.assertTrue(sched2.start(), "原排程器完全停止並放鎖後，新排程器應可取得鎖")
                sched2.stop()
            finally:
                allow_exit.set()
                sched1.stop()

    def test_same_scheduler_instance_clears_stop_event_on_restart(self):
        inst = _instances()
        tick_calls = 0
        reached_goal = threading.Event()
        goal = {"count": 2}

        with tempfile.TemporaryDirectory() as td:
            work_dir = Path(td)
            store = DemoExecutionStore(work_dir)

            def get_inst() -> dict:
                nonlocal tick_calls
                tick_calls += 1
                if tick_calls >= goal["count"]:
                    reached_goal.set()
                return inst

            sched = PortfolioScheduler(
                work_dir=work_dir,
                get_store=lambda: store,
                get_instances=get_inst,
                run_rebalance=lambda _t: {"ok": True, "planned_orders": [], "executed_orders": []},
                refresh_account=lambda: {"equity_usdt": "10000"},
                tick_seconds=0.03,
            )
            self.assertTrue(sched.start())
            try:
                self.assertTrue(reached_goal.wait(timeout=2.0), "首次啟動排程器未進入 _loop")
                sched.stop()
                self.assertFalse(sched.owner)
                self.assertIsNone(sched._thread)

                # 同一個實例再次 start()：若未在 start() 內執行 self._stop.clear()，while not self._stop.is_set() 將立即結束
                reached_goal.clear()
                goal["count"] = tick_calls + 3
                self.assertTrue(sched.start())
                self.assertTrue(reached_goal.wait(timeout=2.0), "重啟同一排程器實例後未清除 _stop，背景迴圈提前退出")
                self.assertIsNotNone(sched._thread)
                assert sched._thread is not None
                self.assertTrue(sched._thread.is_alive())
            finally:
                sched.stop()

    def test_infer_order_from_fills_holds_unknown_when_orders_pending_reaches_100_page_cap(self):
        with tempfile.TemporaryDirectory() as td:
            sender = _ConfigurablePendingOkxSender(equity_usdt="10000")
            store = DemoExecutionStore(Path(td))
            broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0, sleep=lambda _s: None)

            store.record_order(
                OrderResult("mkr82b5cap", "BTC-USDT-SWAP", "buy", "post_only", D("0.02"), ZERO, ZERO, ZERO, "UNKNOWN", reason="50013")
            )
            _backdate_orders(store, 15)  # 15 分鐘，位於 10 分鐘～2 天確認窗內

            # 第 1 次對帳：/trade/order 回 50013，退回 _infer_order_from_fills；掛單頁滿 100 筆 -> 必須維持未決
            sender.busy_get_order_calls.add(1)
            sender.extra_pending_rows = [
                {"instId": "BTC-USDT-SWAP", "clOrdId": f"p{i}", "ordId": str(i), "state": "live", "side": "buy"}
                for i in range(FILLS_PAGE_LIMIT)
            ]
            unresolved_capped = reconcile_unresolved_demo_orders(broker, store)
            self.assertEqual(unresolved_capped, ["BTC-USDT-SWAP:mkr82b5cap"])
            self.assertEqual(store.get_unresolved_orders()[0]["state"], "UNKNOWN")

            # 第 2 次對帳：/trade/order 仍回 50013，但掛單頁僅 99 筆（未截斷）且無該單、無成交 -> 安全結案為 CANCELED
            sender.busy_get_order_calls.add(2)
            sender.extra_pending_rows = sender.extra_pending_rows[: FILLS_PAGE_LIMIT - 1]
            self.assertEqual(reconcile_unresolved_demo_orders(broker, store), [])
            row = store.get_history(limit=5)["orders"][0]
            self.assertEqual((row["cl_ord_id"], row["state"], row["reason"]), ("mkr82b5cap", "CANCELED", "not_pending_no_fills"))


if __name__ == "__main__":
    unittest.main()
