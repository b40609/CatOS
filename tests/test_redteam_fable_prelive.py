"""實盤前紅隊（Fable 5.2，2026-12-08）：會失敗的重現測試。

審查基底：0984ec96（R2 修復之後；分支 redteam/fable-prelive-20261208 已併入）。行號以這個基底為準。
三項在 26b7784d 與 0984ec96 上都是紅燈，R2 修復沒有涵蓋。
報告：omnikit-status/CatOS/reports/2026-12-08-實盤前紅隊-fable.md

規則：
- 每支測試都走正式程式路徑（rebalance_instances、preflight、refresh_market_snapshot_from_okx …），
  替身只放在交易所與網路邊界（HttpSender）。沒有 mock.patch 任何被測邏輯。
- 全部離線，只寫 tempfile 暫存目錄，不碰正式資料根、8770、排程或金鑰。
- 這些測試在審查基底上是紅燈；docstring 寫明對應缺陷、實盤觸發方式、後果與修好後的變綠判準。
"""

from __future__ import annotations

import itertools
import json
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qsl

from catos_lite.config import LitePortfolioConfig
from catos_lite.demo_instances import (
    build_instance_targets,
    load_instances,
    rebalance_instances,
    save_instances,
)
from catos_lite.ledger import DAY_MS, MarketSeriesStore
from catos_lite.okx_demo_broker import (
    DemoBrokerError,
    DemoExecutionStore,
    OkxDemoBroker,
    check_market_signal_freshness,
    refresh_market_snapshot_from_okx,
)
from catos_lite.strategies import ALL_10_SWAPS
from tests.test_catos_lite_phase_a import _creds, _instances, _MakerSender, _xs_market

D = Decimal
ZERO = D("0")


class _ProcessKilled(BaseException):
    """模擬行程被硬殺（TerminateProcess／斷電）：不是 Exception，正式程式的 except 都接不到，
    等同「這一行之後的程式再也沒有執行」。"""


class _RestingOkx(_MakerSender):
    """交易所替身：post-only 掛單會留在簿上（沿用 Phase A 的 _MakerSender），並補上三個真實行為：

    1. /trade/orders-pending 會列出仍在簿上的掛單（真實 OKX 如此；原替身回固定清單）。
    2. 查不存在的委託回 51603「Order does not exist」而不是空陣列
       （repo 自己的紀錄：tests/test_catos_lite_cut2.py:521「Real OKX answers the order query with 51603」）。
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
          「尚有未確認終態之委託」阻擋項（okx_demo_broker.py:2569-2571、:2640-2643），整輪調倉拋錯。
          排程 15 分鐘試 4 次後當天放棄（demo_instances.py:1844、:1961-1965），隔天同樣被擋，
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

        實盤怎麼觸發：register_order_intent 先落盤 SUBMITTING（okx_demo_broker.py:1073、:1161），再送
        POST。這時行程被硬殺（Windows 工作排程「結束」是 TerminateProcess、Windows Update 重開機、斷電、
        看門狗 --daemon-autostart 重拉），而這張單沒有到達 OKX。Phase B 交付文件自己列了這條沒驗：
        「daemon 在送單途中被硬殺…Phase B 沒有新增測試」。

        為什麼卡死：重啟後 reconcile_unresolved_demo_orders 查這張單。程式設計的出口是
        「查無此單 -> CANCELED intent_never_landed」（:2563-2568），但它只認「回空陣列」。真實 OKX 對
        不存在的委託回的是錯誤碼 51603（repo 自己的紀錄在 tests/test_catos_lite_cut2.py:521），走的是
        except OkxDemoApiError 分支（:2535-2545）；那裡只有 UNKNOWN 才會用成交紀錄補查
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


# ---------------------------------------------------------------- RT-3：行情歸檔過期後的日線缺口

ARCHIVE_LAST_DAY = datetime(2026, 11, 30, tzinfo=UTC)  # 正式歸檔最後一根完整日線（bundle_summary.json end_utc 2026-12-01T16:00Z）
_SYMS = [*ALL_10_SWAPS, "BTC-USDT", "DOGE-USDT", "LINK-USDT"]


def _day_ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000) // DAY_MS * DAY_MS


def _px(inst: str, day_ms: int) -> Decimal:
    """確定性的價格路徑：11-30 以前持平，12-15 漲到 1.30 倍，之後回落到 1.15 倍；每天正負 1% 來回。"""
    base = D(100 + 10 * _SYMS.index(inst))
    last = _day_ms(ARCHIVE_LAST_DAY)
    peak = _day_ms(datetime(2026, 12, 15, tzinfo=UTC))
    end = _day_ms(datetime(2027, 1, 14, tzinfo=UTC))
    if day_ms <= last:
        shape = D("1.00")
    elif day_ms <= peak:
        shape = D("1.00") + D("0.30") * D(day_ms - last) / D(peak - last)
    elif day_ms <= end:
        shape = D("1.30") - D("0.15") * D(day_ms - peak) / D(end - peak)
    else:
        shape = D("1.15")
    wobble = D("1.01") if (day_ms // DAY_MS) % 2 == 0 else D("0.99")
    return round(base * shape * wobble, 6)


def _write_archive(root: Path, last_day: datetime, n_days: int = 420) -> None:
    """完整本機歸檔，含 4H K 線與永續資金費，讓測試能走到日線回補與缺口檢查。"""
    last = _day_ms(last_day)
    for inst in _SYMS:
        folder = root / inst
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / "candles_4h.csv").open("w", encoding="utf-8", newline="") as f:
            f.write("open_time_ms,open,high,low,close\n")
            for d in range(n_days - 1, -1, -1):
                day = last - d * DAY_MS
                p = _px(inst, day)
                for h in range(6):
                    f.write(f"{day + h * 4 * 3_600_000},{p},{p},{p},{p}\n")
        if inst.endswith("-SWAP"):
            with (folder / "funding_full.csv").open("w", encoding="utf-8", newline="") as f:
                f.write("funding_time_ms,funding_rate,source\n")
                for ts in range(last - (n_days - 1) * DAY_MS, last + DAY_MS, DAY_MS // 3):
                    f.write(f"{ts},0.0001,fixture\n")


class _CandleOkx:
    """OKX 公開行情替身：/market/candles（1Dutc，新到舊，最後一欄 confirm，支援 limit／after／before）
    與 /public/funding-rate-history。``today`` 是交易所現在的 UTC 日（當天那根尚未收盤）。"""

    def __init__(self, today: datetime):
        self.today_ms = _day_ms(today)
        self.requests: list[str] = []

    def send(self, method, target, headers, body):
        self.requests.append(target)
        path, _, qs = target.partition("?")
        params = dict(parse_qsl(qs))
        if path in ("/api/v5/market/candles", "/api/v5/market/history-candles"):
            limit = max(1, min(300, int(params.get("limit", "100"))))
            newest = self.today_ms
            if params.get("after"):
                newest = min(newest, (int(params["after"]) - 1) // DAY_MS * DAY_MS)
            oldest = int(params["before"]) if params.get("before") else None
            rows = []
            for k in range(limit):
                day = newest - k * DAY_MS
                if oldest is not None and day <= oldest:
                    break
                p = str(_px(params["instId"], day))
                rows.append([str(day), p, p, p, p, "1", "1", "1", "0" if day == self.today_ms else "1"])
            return 200, json.dumps({"code": "0", "msg": "", "data": rows}).encode()
        if path == "/api/v5/public/funding-rate-history":
            return 200, json.dumps({"code": "0", "msg": "", "data": []}).encode()
        return 404, b"{}"


def _refreshed_snapshot(archive_last: datetime, today: datetime, td: str) -> dict | None:
    """正式路徑：本機歸檔 -> refresh_market_snapshot_from_okx -> 新鮮度閘門。拒絕交易（拋錯或閘門不過）回 None。"""
    root = Path(td) / f"archive-{archive_last:%Y%m%d}"
    _write_archive(root, archive_last)
    base = MarketSeriesStore(root)
    assert base.source == "okx_local_archive", base.source
    broker = OkxDemoBroker(_creds(), sender=_CandleOkx(today), sleep=lambda _s: None)
    try:
        snap = refresh_market_snapshot_from_okx(broker, base)
    except DemoBrokerError:
        return None
    ok, _why = check_market_signal_freshness(snap, now_utc=today + timedelta(minutes=5))
    return snap if ok else None


def _holes(snap: dict, inst: str = "BTC-USDT-SWAP", window: int = 366) -> list[str]:
    days = [b.open_time_ms for b in snap["daily_bars"][inst]][-window:]
    out = []
    for a, b in itertools.pairwise(days):
        if b - a != DAY_MS:
            fmt = "%Y-%m-%d"
            out.append(
                f"{datetime.fromtimestamp(a / 1000, tz=UTC):{fmt}} -> {datetime.fromtimestamp(b / 1000, tz=UTC):{fmt}}"
                f"（少 {(b - a) // DAY_MS - 1} 天）"
            )
    return out


class StaleArchiveHoleTests(unittest.TestCase):
    """RT-3：本機歸檔超過 30 天沒重抓，日線序列出現缺口，新鮮度閘門照樣放行，訊號被悄悄改掉。"""

    def test_rt3a_daily_series_is_contiguous_or_refused_once_archive_is_older_than_30_days(self):
        """
        缺陷等級：P1（訊號靜默失真，有確定的起始日：2026-12-31）。

        實盤怎麼觸發：不用任何故障。refresh_market_snapshot_from_okx 每次只向 OKX 要最近 30 根 1Dutc
        （okx_demo_broker.py:1344，其中 1 根是當天未收盤），疊在行程啟動時載入的本機歸檔上，也不把補到的
        K 線寫回歸檔。正式歸檔最後一根完整日線是 2026-11-30（C:/dev/CatOS/data/okx/btcdom-research，
        2026-12-02 抓的）。30 根只蓋得到「今天往回 29 天」，所以從 UTC 2026-12-31 那次日調倉起少掉
        12-01，之後每天多少一天。合併時只取各合約交集再排序（:1373-1377），沒有任何連續性檢查；
        check_market_signal_freshness 只看最後一根的日期（:1308-1317），照樣放行。

        後果：TSMOM 的 30／91／365 日回看（strategies.py:112）與 60 日波動率、Donchian 的通道都用
        「往回數幾根」取值，缺口讓它們實際回看的天數變長、而且每天再多一天；缺口那一段的漲跌引擎完全
        看不到。上線第 13 天（12-31）開始，沒有任何告警。

        變綠判準：歸檔比 30 天舊時，合併出來的日線在策略會用到的 366 根內必須連續（補抓到接上），
        或者明確拒絕交易（拋 DemoBrokerError／新鮮度閘門不過）。兩種都算修好。
        """
        with tempfile.TemporaryDirectory() as td:
            for today in (datetime(2026, 12, 31, tzinfo=UTC), datetime(2027, 1, 15, tzinfo=UTC)):
                with self.subTest(run_day_utc=f"{today:%Y-%m-%d}"):
                    snap = _refreshed_snapshot(ARCHIVE_LAST_DAY, today, td)
                    if snap is None:
                        continue  # 拒絕用有洞的行情交易：可接受
                    self.assertEqual(
                        _holes(snap), [],
                        f"{today:%Y-%m-%d} 的日調倉拿到有缺口的日線，來源仍標 {snap['source']}、as_of {snap['as_of_utc']}，"
                        "新鮮度閘門放行",
                    )

    def test_rt3b_same_market_same_moment_targets_do_not_depend_on_archive_age(self):
        """
        缺陷等級：P1（RT-3 的後果量化：同一個市場、同一個時刻，目標部位只因歸檔多久沒重抓而不同）。

        實盤怎麼觸發：同 RT-3a。這裡取 2027-01-15（歸檔 46 天沒重抓，缺 12-01 到 12-16 共 16 天）。
        價格 12-15 漲到 1.30 倍後回落到 1.15 倍：真正的 30 日動能是負的（現在低於 30 天前），
        但有洞的序列把「往回第 30 根」數到 11-29（1.00 倍），算成正的。

        後果：權益 10000 U 時，BTC 日線趨勢策略的目標名目是 2500.00 U，正確值是 1944.17 U（多 28.6%），方向性部位超配，
        而且介面與看門狗都不會顯示任何異常。

        變綠判準：用舊歸檔算出的各策略目標，與用完整歸檔（到前天為止）算出的完全相同；
        或者舊歸檔那一邊明確拒絕交易。
        """
        today = datetime(2027, 1, 15, tzinfo=UTC)
        cfg = LitePortfolioConfig()
        inst = _instances(core_tsmom_1d={"state": "running", "alloc_pct": "100", "multiplier": "1"})
        with tempfile.TemporaryDirectory() as td:
            truth = _refreshed_snapshot(today - timedelta(days=2), today, td)
            self.assertIsNotNone(truth, "對照組（完整歸檔）必須可交易")
            self.assertEqual(_holes(truth), [], "對照組的日線必須連續")
            stale = _refreshed_snapshot(ARCHIVE_LAST_DAY, today, td)
            if stale is None:
                return  # 拒絕用有洞的行情交易：可接受

            def targets(snap: dict) -> dict[str, str]:
                virtual, _, _ = build_instance_targets(cfg, snap, equity_usdt=D("10000"), marks={}, instances=inst)
                return {k: str(v) for k, v in sorted(virtual["core_tsmom_1d"].items())}

            self.assertEqual(
                targets(stale), targets(truth),
                f"權益 10000 U、同一時刻：舊歸檔（缺 {_holes(stale)}）算出的 BTC 趨勢目標與完整歸檔不同",
            )
