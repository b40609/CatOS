"""實盤前紅隊（Fable 5.2，2026-12-08）：會失敗的重現測試。

審查基底：26b7784dfe242521e106ecf16b0a60ea06efe9c7（分支 redteam/fable-prelive-20261208）。
報告：omnikit-status/CatOS/reports/2026-12-08-實盤前紅隊-fable.md

規則：
- 每支測試都走正式程式路徑（rebalance_instances、preflight、refresh_market_snapshot_from_okx …），
  替身只放在交易所與網路邊界（HttpSender）。沒有 mock.patch 任何被測邏輯。
- 全部離線，只寫 tempfile 暫存目錄，不碰正式資料根、8770、排程或金鑰。
- 這些測試在審查基底上是紅燈；docstring 寫明對應缺陷、實盤觸發方式、後果與修好後的變綠判準。
"""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from catos_lite.config import LitePortfolioConfig
from catos_lite.demo_instances import (
    load_instances,
    rebalance_instances,
    save_instances,
)
from catos_lite.okx_demo_broker import (
    DemoBrokerError,
    DemoExecutionStore,
    OkxDemoBroker,
)
from tests.test_catos_lite_phase_a import _creds, _MakerSender, _xs_market

D = Decimal
ZERO = D("0")


class _ProcessKilled(BaseException):
    """模擬行程被硬殺（TerminateProcess／斷電）：不是 Exception，正式程式的 except 都接不到，
    等同「這一行之後的程式再也沒有執行」。"""


class _RestingOkx(_MakerSender):
    """交易所替身：post-only 掛單會留在簿上（沿用 Phase A 的 _MakerSender），並補上三個真實行為：

    1. /trade/orders-pending 會列出仍在簿上的掛單（真實 OKX 如此；原替身回固定清單）。
    2. 查不存在的委託回 51603「Order does not exist」而不是空陣列
       （repo 自己的紀錄：tests/test_catos_lite_cut2.py:512「Real OKX answers the order query with 51603」）。
    3. 可注入一次網路中斷（第 N 次 /market/ticker 連線被重設）或在送單當下硬殺行程。
    """

    def __init__(self, **kw):
        kw.setdefault("bbo_seq", [("100", "100.1")])
        kw.setdefault("post_fills", [])
        super().__init__(**kw)
        self.ticker_calls = 0
        self.fail_ticker_call: int | None = None
        self.kill_on_post = False

    def resting_own_orders(self) -> list[str]:
        return sorted(cl for cl, row in self.live.items() if row["state"] in ("live", "partially_filled"))

    def send(self, method, target, headers, body):
        path = target.split("?", 1)[0]
        if path == "/api/v5/market/ticker":
            self.ticker_calls += 1
            if self.fail_ticker_call is not None and self.ticker_calls == self.fail_ticker_call:
                self.fail_ticker_call = None
                raise ConnectionResetError("simulated one-off network reset")
        if path == "/api/v5/trade/orders-pending":
            rows = [
                {"instId": r["instId"], "clOrdId": cl, "ordId": f"oid-{cl}", "state": r["state"], "side": r["side"]}
                for cl, r in self.live.items()
                if r["state"] in ("live", "partially_filled")
            ]
            return 200, json.dumps({"code": "0", "data": rows}).encode()
        if path == "/api/v5/trade/order" and method == "POST" and self.kill_on_post:
            raise _ProcessKilled("process terminated while the order request was on the wire")
        if path == "/api/v5/trade/order" and method == "GET":
            cl = target.split("clOrdId=")[1].split("&")[0]
            if cl not in self.orders_by_cl:
                return 200, json.dumps({"code": "51603", "msg": "Order does not exist", "data": []}).encode()
        return super().send(method, target, headers, body)


def _xsmom_running(store: DemoExecutionStore, cfg: LitePortfolioConfig) -> None:
    inst = load_instances(store, cfg)
    inst["xsmom_14d_stagger7"].update({"state": "running", "alloc_pct": "60", "multiplier": "1"})
    save_instances(store, inst)


def _backdate_orders(store: DemoExecutionStore, minutes: int) -> None:
    """排程的重試間隔是 15 分鐘（demo_instances.RETRY_MINUTES）；把帳本內委託時間往前推，等同時間已過。"""
    ts = (datetime.now(UTC) - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with store._connect() as conn:
        conn.execute("UPDATE demo_orders SET ts_utc = ?", (ts,))


def _run(broker: OkxDemoBroker, store: DemoExecutionStore, cfg: LitePortfolioConfig, trigger: str) -> dict:
    return rebalance_instances(
        broker, store, config=cfg, market_snap=_xs_market(0, flip=False),
        instances=load_instances(store, cfg), trigger=trigger,
    )


class OrphanedMakerOrderTests(unittest.TestCase):
    """RT-1：分段追價途中斷線，自己的 post-only 掛單變成孤兒，引擎永遠不撤，之後每次調倉都被自己擋下。"""

    def test_rt1_network_blip_during_maker_chase_leaves_orphan_order_and_blocks_every_retry(self):
        """
        缺陷等級：P1（卡死＋交易所端留有無人看管的掛單）。

        實盤怎麼觸發：XSMOM 的每一腿都走 MAKER_CHASE（post-only 掛 15 秒、最多 3 輪）。掛單還在簿上時，
        下一個 GET（讀盤口 reconciler.py:183、查單 :167）只要遇到一次連線重設或逾時，DemoBrokerError 直接
        穿出 _execute_maker_chase（:183 與 :167 沒有任何 try）。日調倉約 100 次以上請求，一週內遇到一次
        網路抖動很平常。process 沒有死，只是這一輪調倉中斷。

        後果：
        - 那張 post-only 還掛在交易所，但整個程式沒有任何地方會撤它（撤單只出現在 reconciler 的正常流程
          與全平 flatten_demo_account）。
        - 之後每一次重試，preflight 的 reconcile_unresolved_demo_orders 查到它是 LIVE，就把它列為
          「尚有未確認終態之委託」阻擋項（okx_demo_broker.py:2428-2429、:2474-2477），整輪調倉拋錯。
          排程 15 分鐘試 4 次後當天放棄（demo_instances.py:1819、:1936-1939），隔天同樣被擋，
          直到那張單自己成交或使用者上 OKX 手動撤單。
        - 中斷當下只做完一部分腿：帳戶停在半套部位，新訊號進不來；孤兒單之後可能在任何時間以舊價成交，
          部位在引擎沒下指令時改變。

        變綠判準：一次性網路錯誤過後，引擎自己處理掉殘留掛單（中斷時撤掉，或下次預檢撤掉並確認終態），
        在排程的 4 次重試額度內調倉能跑完（ok=True），而且交易所端不再有本引擎的殘留掛單。
        """
        cfg = LitePortfolioConfig(single_coin_dir_cap_pct=D("50"), max_total_short_pct=D("200"))
        sender = _RestingOkx(equity_usdt="10000")
        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td))
            _xsmom_running(store, cfg)
            broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0)

            # 第 1 次 ticker 是第一腿掛單前讀盤口；第 2 次是掛單後確認盤口有沒有移動 -> 這一次斷線。
            sender.fail_ticker_call = 2
            with self.assertRaises(DemoBrokerError):
                _run(broker, store, cfg, "daily")

            errors: list[str] = []
            ok = False
            for attempt in range(4):  # demo_instances.MAX_DAILY_ATTEMPTS
                _backdate_orders(store, 20)  # 距上次嘗試已過 15 分鐘以上
                try:
                    ok = bool(_run(broker, store, cfg, "pending_retry").get("ok"))
                except DemoBrokerError as exc:
                    errors.append(f"第 {attempt + 1} 次重試：{str(exc)[:160]}")
                    continue
                if ok:
                    break

            self.assertTrue(
                ok,
                "一次網路抖動後，4 次重試全部被自己的殘留掛單擋下：\n  " + "\n  ".join(errors)
                + f"\n  交易所端仍掛著的本引擎委託：{sender.resting_own_orders()}",
            )
            self.assertEqual(sender.resting_own_orders(), [], "調倉完成後交易所端不該留有本引擎的殘留掛單")


class WriteAheadIntentNeverLandedTests(unittest.TestCase):
    """RT-2：送單當下行程被殺，write-ahead 意圖在真實 OKX（查單回 51603）下永遠無法結案。"""

    def test_rt2_submitting_intent_that_never_reached_okx_blocks_trading_forever(self):
        """
        缺陷等級：P1（永久卡死，沒有任何介面或自動流程能解，要手改 SQLite）。

        實盤怎麼觸發：register_order_intent 先落盤 SUBMITTING（okx_demo_broker.py:1065、:1152），再送
        POST。這時行程被硬殺（Windows 工作排程「結束」是 TerminateProcess、Windows Update 重開機、斷電、
        看門狗 --daemon-autostart 重拉），而這張單沒有到達 OKX。Phase B 交付文件自己列了這條沒驗：
        「daemon 在送單途中被硬殺…Phase B 沒有新增測試」。

        為什麼卡死：重啟後 reconcile_unresolved_demo_orders 查這張單。程式設計的出口是
        「查無此單 -> CANCELED intent_never_landed」（:2421-2426），但它只認「回空陣列」。真實 OKX 對
        不存在的委託回的是錯誤碼 51603（repo 自己的紀錄在 tests/test_catos_lite_cut2.py:512），走的是
        except OkxDemoApiError 分支（:2393-2403）；那裡只有 UNKNOWN 才會用成交紀錄補查
        （_record_from_fills :2359 對 SUBMITTING 直接回 False）。於是這筆永遠是 still_unresolved，
        預檢永遠有阻擋項，日調倉、啟用、停止平倉全部拋錯。不會隨時間自己好。

        後果：帳戶停在被殺當下的部位，策略訊號再也進不來，直到有人直接改 lite_demo.sqlite3。
        （Kill-Switch／硬日損的全平不經這個閘門，仍可平倉。）

        變綠判準：SUBMITTING 的委託在 OKX 明確回「不存在」（51603）且已過安全等待時間後，
        能被判定為沒送達並結案；重啟後的調倉在重試額度內跑完，帳本不再有未決委託。
        """
        cfg = LitePortfolioConfig(single_coin_dir_cap_pct=D("50"), max_total_short_pct=D("200"))
        sender = _RestingOkx(equity_usdt="10000")
        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td))
            _xsmom_running(store, cfg)
            broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0)

            sender.kill_on_post = True
            with self.assertRaises(_ProcessKilled):
                _run(broker, store, cfg, "daily")
            sender.kill_on_post = False
            stuck = [(u["cl_ord_id"], u["state"]) for u in store.get_unresolved_orders()]
            self.assertEqual([s for _, s in stuck], ["SUBMITTING"], "前置條件：被殺時帳本留有一筆 write-ahead 意圖")

            # 行程重啟：全新的 broker 與 store 物件，同一個工作目錄。
            store2 = DemoExecutionStore(Path(td))
            broker2 = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0)
            errors: list[str] = []
            ok = False
            for attempt in range(4):
                _backdate_orders(store2, 20 + 15 * attempt)
                try:
                    ok = bool(_run(broker2, store2, cfg, "pending_retry").get("ok"))
                except DemoBrokerError as exc:
                    errors.append(f"第 {attempt + 1} 次重試：{str(exc)[:160]}")
                    continue
                if ok:
                    break

            self.assertTrue(
                ok,
                "沒送達 OKX 的 write-ahead 意圖（OKX 回 51603）讓重啟後每一次調倉都被擋下：\n  "
                + "\n  ".join(errors)
                + f"\n  帳本未決委託：{[(u['cl_ord_id'], u['state']) for u in store2.get_unresolved_orders()]}",
            )
            self.assertEqual(store2.get_unresolved_orders(), [])


if __name__ == "__main__":
    unittest.main()
