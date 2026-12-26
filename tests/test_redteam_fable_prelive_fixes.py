"""實盤前紅隊 3 項 P1 修復包（RT-1 / RT-2 / RT-3）邊界條件回歸測試。

涵蓋紅隊原重現測試之外的深水區邊界情境：
- RT-1：當場撤單亦遇持續斷網後由次輪預檢自動撤銷並保留部分成交；行程於掛單上簿瞬間被硬殺（帳本 SUBMITTING、
  交易所 LIVE）；place_post_only 首次查單斷線與第 2 輪查單斷線即時撤單；dry_run 與唯讀預檢零撤單、零寫入。
- RT-2：60 秒在途傳播保護視窗（頂層 code=51603 與內層 sCode=51603 雙格式）；51603 下若 fills 已有全額／部分成交
  或 orders-pending 仍在簿絕不誤判未送達；dry_run 投影與真跑計畫一致且零寫入；超過 2 天停機之 UNKNOWN+51603 結案。
- RT-3：歸檔落後 180 天跨多頁（after 游標）回補後 TSMOM + Donchian 9 目標與完整歸檔逐位相等；交易所無法回補之
  真缺口明確拋出 DemoBrokerError；check_market_signal_freshness 獨立攔截尾端新鮮但中間缺日之快照。
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qsl

from catos_lite.broker import OrderResult
from catos_lite.config import LitePortfolioConfig
from catos_lite.demo_instances import (
    PortfolioScheduler,
    build_instance_targets,
    load_instances,
    rebalance_instances,
)
from catos_lite.ledger import DAY_MS, MarketSeriesStore
from catos_lite.okx_demo_broker import (
    DemoBrokerError,
    DemoExecutionStore,
    OkxDemoBroker,
    check_market_signal_freshness,
    execute_demo_rebalance,
    preflight_demo_account,
    reconcile_unresolved_demo_orders,
    refresh_market_snapshot_from_okx,
)
from catos_lite.reconciler import _execute_maker_chase
from tests.test_catos_lite_phase_a import _creds, _instances, _xs_market
from tests.test_redteam_fable_prelive import (
    ARCHIVE_LAST_DAY,
    _backdate_orders,
    _CandleOkx,
    _holes,
    _ProcessKilled,
    _RestingOkx,
    _write_archive,
    _xsmom_running,
)

D = Decimal
ZERO = D("0")


def _db_dump(store: DemoExecutionStore) -> dict[str, list[tuple[str, ...]]]:
    conn = sqlite3.connect(str(store.db_path))
    try:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        return {t: sorted(tuple(map(str, row)) for row in conn.execute(f'SELECT * FROM "{t}"')) for t in tables}
    finally:
        conn.close()


class _EdgeOkxSender(_RestingOkx):
    """擴充 _RestingOkx 以注入持續斷網、掛單上簿後硬殺、首次／次輪查單斷線與雙格式 51603。"""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.fail_cancel_calls = 0
        self.fail_get_order_calls: set[int] = set()
        self.busy_get_order_calls: set[int] = set()
        self.not_found_get_order_calls: set[int] = set()
        self.get_order_call_count = 0
        self.kill_after_post_landed = False
        self.inner_scode_51603 = False
        self.empty_not_found = False

    def cancel_requests_count(self) -> int:
        return sum(1 for r in self.requests if r["target"].split("?", 1)[0] == "/api/v5/trade/cancel-order")

    def send(self, method, target, headers, body):
        path = target.split("?", 1)[0]
        if path == "/api/v5/trade/cancel-order" and self.fail_cancel_calls > 0:
            self.fail_cancel_calls -= 1
            raise ConnectionResetError("simulated outage during cancel-order")
        if path == "/api/v5/trade/order" and method == "POST" and self.kill_after_post_landed:
            self.kill_after_post_landed = False
            super().send(method, target, headers, body)
            raise _ProcessKilled("process killed right after OKX accepted the resting order")
        if path == "/api/v5/trade/order" and method == "GET":
            self.get_order_call_count += 1
            if self.get_order_call_count in self.fail_get_order_calls:
                self.fail_get_order_calls.discard(self.get_order_call_count)
                raise ConnectionResetError("simulated network error on GET /trade/order")
            if self.get_order_call_count in self.busy_get_order_calls:
                self.busy_get_order_calls.discard(self.get_order_call_count)
                return 200, json.dumps({"code": "50013", "msg": "Systems are busy", "data": []}).encode()
            if self.get_order_call_count in self.not_found_get_order_calls:
                self.not_found_get_order_calls.discard(self.get_order_call_count)
                return 200, json.dumps({"code": "51603", "msg": "Order does not exist", "data": []}).encode()
            cl = target.split("clOrdId=")[1].split("&")[0]
            if cl not in self.orders_by_cl:
                if self.empty_not_found:
                    return 200, json.dumps({"code": "0", "data": []}).encode()
                if self.inner_scode_51603:
                    payload = {"code": "1", "msg": "", "data": [{"sCode": "51603", "sMsg": "Order does not exist"}]}
                    return 200, json.dumps(payload).encode()
        return super().send(method, target, headers, body)


class _CappedHistoryCandleOkx(_CandleOkx):
    """模擬公開 K 線端點僅保留有限歷史根數（用於驗證無法補齊真缺口時的 fail-closed 拒絕）。"""

    def __init__(self, today: datetime, max_history_days: int):
        super().__init__(today)
        self.earliest_ms = self.today_ms - max_history_days * DAY_MS

    def send(self, method, target, headers, body):
        code, raw = super().send(method, target, headers, body)
        path, _, _ = target.partition("?")
        if code == 200 and path in ("/api/v5/market/candles", "/api/v5/market/history-candles"):
            parsed = json.loads(raw.decode("utf-8"))
            parsed["data"] = [r for r in parsed.get("data", []) if int(r[0]) >= self.earliest_ms]
            return 200, json.dumps(parsed).encode()
        return code, raw


class RT1OrphanCleanupEdgeTests(unittest.TestCase):
    """RT-1 邊界條件：持續斷網部分成交收斂、上簿後硬殺、查單斷線撤單與唯讀零副作用。"""

    def test_rt1_edge1_sustained_outage_fails_inline_cancel_then_preflight_cancels_and_preserves_partial_fill(self):
        cfg = LitePortfolioConfig(single_coin_dir_cap_pct=D("50"), max_total_short_pct=D("200"))
        sender = _EdgeOkxSender(equity_usdt="10000", post_fills=[["0.4"]])
        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td))
            _xsmom_running(store, cfg)
            broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0, sleep=lambda _s: None)

            # 掛單後讀 BBO 斷線，且當場 unwind 的撤單也因持續斷網失敗 -> 孤兒掛單留在簿上且部分成交 40%
            sender.fail_ticker_call = 2
            sender.fail_cancel_calls = 1
            with self.assertRaises(DemoBrokerError):
                rebalance_instances(
                    broker,
                    store,
                    config=cfg,
                    market_snap=_xs_market(0, flip=False),
                    instances=load_instances(store, cfg),
                    trigger="daily",
                )
            self.assertEqual(len(sender.resting_own_orders()), 1, "持續斷網下當場撤單失敗，孤兒單暫留簿上")

            # 網路恢復後第 1 次重試：預檢自動撤銷 PARTIAL 孤兒單、保留 40% 成交不報假倉差，並補齊目標部位
            _backdate_orders(store, 20)
            res = rebalance_instances(
                broker,
                store,
                config=cfg,
                market_snap=_xs_market(0, flip=False),
                instances=load_instances(store, cfg),
                trigger="pending_retry",
            )
            self.assertTrue(res["ok"], res.get("halt_reason"))
            self.assertEqual(res["isolated_insts"], [], "撤單前已成交的 40% 必須先入帳，不得誤判為不明倉差隔離")
            self.assertEqual(sender.resting_own_orders(), [])
            self.assertEqual(store.get_unresolved_orders(), [])

            snap = broker.get_snapshot()
            owned = store.get_owned_positions_qty()
            self.assertEqual(owned, {k: v for k, v in snap.positions_qty.items() if v != ZERO})
            loaded = load_instances(store, cfg)
            for iid, own_q in owned.items():
                shares_sum = sum((D(str(rec["last_qty"].get(iid, "0"))) for rec in loaded.values()), ZERO)
                self.assertEqual(shares_sum, own_q, f"{iid} 策略份額總和須與歸屬帳及交易所實倉完全一致")

    def test_rt1_edge2_process_killed_after_post_landed_leaves_submitting_in_db_and_live_on_okx(self):
        cfg = LitePortfolioConfig(single_coin_dir_cap_pct=D("50"), max_total_short_pct=D("200"))
        sender = _EdgeOkxSender(equity_usdt="10000")
        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td))
            _xsmom_running(store, cfg)
            broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0, sleep=lambda _s: None)

            sender.kill_after_post_landed = True
            with self.assertRaises(_ProcessKilled):
                rebalance_instances(
                    broker,
                    store,
                    config=cfg,
                    market_snap=_xs_market(0, flip=False),
                    instances=load_instances(store, cfg),
                    trigger="daily",
                )
            self.assertEqual([u["state"] for u in store.get_unresolved_orders()], ["SUBMITTING"])
            self.assertEqual(len(sender.resting_own_orders()), 1)

            # 重啟後：SUBMITTING 在 OKX 上查為 LIVE，預檢自動撤銷並完成調倉
            store2 = DemoExecutionStore(Path(td))
            broker2 = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0, sleep=lambda _s: None)
            _backdate_orders(store2, 20)
            res = rebalance_instances(
                broker2,
                store2,
                config=cfg,
                market_snap=_xs_market(0, flip=False),
                instances=load_instances(store2, cfg),
                trigger="pending_retry",
            )
            self.assertTrue(res["ok"], res.get("halt_reason"))
            self.assertEqual(sender.resting_own_orders(), [])
            self.assertEqual(store2.get_unresolved_orders(), [])

    def test_rt1_edge3_post_only_initial_query_failure_and_round2_query_failure_both_cancel_immediately(self):
        with tempfile.TemporaryDirectory() as td:
            # (a) place_post_only 送單成功後首次 GET /trade/order 斷線 -> 立即送 cancel-order 收斂
            sender1 = _EdgeOkxSender(equity_usdt="10000")
            sender1.fail_get_order_calls = {1}
            store1 = DemoExecutionStore(Path(td) / "s1")
            broker1 = OkxDemoBroker(_creds(), sender=sender1, post_only_wait_s=0.0, sleep=lambda _s: None)
            broker1.bind_store(store1)
            m_res = broker1.place_post_only(
                inst_id="BTC-USDT-SWAP", side="buy", qty=D("0.05"), price=D("100"), cl_ord_id="mkrinitqfail01"
            )
            self.assertEqual(m_res.state, "CANCELED")
            self.assertEqual(sender1.resting_own_orders(), [])
            self.assertEqual(store1.get_unresolved_orders(), [])

            # (b) 第 1 輪盤口未動續留，第 2 輪 get_order 斷線拋錯 -> unwind 立即撤銷簿上掛單
            sender2 = _EdgeOkxSender(equity_usdt="10000", bbo_seq=[("100", "100.1")])
            sender2.fail_get_order_calls = {2}
            store2 = DemoExecutionStore(Path(td) / "s2")
            broker2 = OkxDemoBroker(
                _creds(), sender=sender2, post_only_wait_s=0.0, post_only_rounds=3, sleep=lambda _s: None
            )
            broker2.bind_store(store2)
            with self.assertRaises(DemoBrokerError):
                _execute_maker_chase(
                    broker2,
                    inst_id="BTC-USDT-SWAP",
                    side="buy",
                    qty=D("0.05"),
                    exec_mode="MAKER_CHASE",
                    reduce_only=False,
                    run_key="rkedge",
                    leg_tag="inc",
                )
            self.assertEqual(sender2.resting_own_orders(), [], "第 2 輪查單斷線時 unwind 必須撤銷簿上掛單")
            self.assertEqual(store2.get_unresolved_orders(), [])

    def test_rt1_edge4_dry_run_and_readonly_status_never_cancel_resting_orders_or_mutate_sqlite(self):
        cfg = LitePortfolioConfig(single_coin_dir_cap_pct=D("50"), max_total_short_pct=D("200"))
        sender = _EdgeOkxSender(equity_usdt="10000")
        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td))
            _xsmom_running(store, cfg)
            broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0, sleep=lambda _s: None)

            # 製造一張留在簿上的 LIVE 孤兒單
            sender.kill_after_post_landed = True
            with self.assertRaises(_ProcessKilled):
                rebalance_instances(
                    broker,
                    store,
                    config=cfg,
                    market_snap=_xs_market(0, flip=False),
                    instances=load_instances(store, cfg),
                    trigger="daily",
                )
            self.assertEqual(len(sender.resting_own_orders()), 1)
            before = _db_dump(store)

            # dry_run=True：不得發送任何 cancel-order，亦不得改動 SQLite 任何一列
            with self.assertRaises(DemoBrokerError):
                rebalance_instances(
                    broker,
                    store,
                    config=cfg,
                    market_snap=_xs_market(0, flip=False),
                    instances=load_instances(store, cfg),
                    trigger="manual",
                    dry_run=True,
                )
            self.assertEqual(_db_dump(store), before, "dry_run=True 嚴禁寫入 SQLite")
            self.assertEqual(sender.cancel_requests_count(), 0, "dry_run=True 嚴禁對交易所發送撤單 POST")
            self.assertEqual(len(sender.resting_own_orders()), 1)

            # 唯讀狀態預檢（cancel_resting=False）：同樣不發送撤單 POST，誠實顯示未決委託阻擋項
            pf_ro = preflight_demo_account(broker, cfg, store=store, sync_adjustments=False, cancel_resting=False)
            self.assertFalse(pf_ro["ready_to_trade"])
            self.assertEqual(sender.cancel_requests_count(), 0)
            self.assertEqual(len(sender.resting_own_orders()), 1)


class RT2Submitting51603EdgeTests(unittest.TestCase):
    """RT-2 邊界條件：60 秒在途保護視窗、雙格式 51603、fills/pending 防丟帳與停機逾 2 日恢復。"""

    def test_rt2_edge1_propagation_grace_protects_fresh_submitting_then_closes_after_min_age_both_51603_shapes(self):
        for inner_shape in (False, True):
            with self.subTest(inner_scode_51603=inner_shape), tempfile.TemporaryDirectory() as td:
                sender = _EdgeOkxSender(equity_usdt="10000")
                sender.inner_scode_51603 = inner_shape
                store = DemoExecutionStore(Path(td))
                broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0, sleep=lambda _s: None)

                store.register_order_intent("mkrfresh51603", "BTC-USDT-SWAP", "buy", "post_only", D("0.02"))
                # 剛寫入（< 60 秒）：保留未決以保護在途封包與查詢同步延遲
                unresolved_fresh = reconcile_unresolved_demo_orders(broker, store)
                self.assertEqual(len(unresolved_fresh), 1)
                self.assertEqual(store.get_unresolved_orders()[0]["state"], "SUBMITTING")

                # 超過 60 秒安全等待視窗後：確定性結案為 CANCELED (intent_never_landed)
                _backdate_orders(store, 2)
                self.assertEqual(reconcile_unresolved_demo_orders(broker, store), [])
                row = store.get_history(limit=5)["orders"][0]
                self.assertEqual((row["state"], row["reason"], D(row["filled_qty"])), ("CANCELED", "intent_never_landed", ZERO))

    def test_rt2_edge2_51603_with_existing_fills_or_pending_never_drops_real_execution(self):
        with tempfile.TemporaryDirectory() as td:
            sender = _EdgeOkxSender(equity_usdt="10000")
            store = DemoExecutionStore(Path(td))
            broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0, sleep=lambda _s: None)

            # (a) /trade/order 回 51603 但 /trade/fills 已有全額成交（0.02 BTC = 2 張）-> 立即記 FILLED
            store.register_order_intent("mkr51603full", "BTC-USDT-SWAP", "buy", "post_only", D("0.02"))
            sender.fills = [
                {
                    "instId": "BTC-USDT-SWAP",
                    "clOrdId": "mkr51603full",
                    "side": "buy",
                    "ordId": "301", "tradeId": "1", "fillSz": "2",
                    "fillPx": "60000",
                    "fee": "-0.24",
                    "feeCcy": "USDT",
                }
            ]
            self.assertEqual(reconcile_unresolved_demo_orders(broker, store), [])
            self.assertEqual(store.get_owned_positions_qty(), {"BTC-USDT-SWAP": D("0.02")})

            # (b) /trade/order 回 51603 且已過 2 分鐘，但 /trade/fills 有部分成交（1 張 = 0.01 BTC）-> 保留 0.01 BTC
            store.register_order_intent("mkr51603part", "BTC-USDT-SWAP", "buy", "post_only", D("0.02"))
            _backdate_orders(store, 2)
            sender.fills = [
                {
                    "instId": "BTC-USDT-SWAP",
                    "clOrdId": "mkr51603part",
                    "side": "buy",
                    "ordId": "301", "tradeId": "2", "fillSz": "1",
                    "fillPx": "60000",
                    "fee": "-0.12",
                    "feeCcy": "USDT",
                }
            ]
            self.assertEqual(reconcile_unresolved_demo_orders(broker, store), [])
            self.assertEqual(store.get_owned_positions_qty(), {"BTC-USDT-SWAP": D("0.03")})

            # (c) /trade/order 回 51603 但該單仍在 orders-pending 清單中 -> 絕不誤判為未送達
            sender.fills = []
            store.register_order_intent("mkr51603pend", "BTC-USDT-SWAP", "buy", "post_only", D("0.02"))
            _backdate_orders(store, 5)
            sender.live["mkr51603pend"] = {
                "instId": "BTC-USDT-SWAP",
                "clOrdId": "mkr51603pend",
                "side": "buy",
                "state": "live",
                "accFillSz": "0",
                "avgPx": "0",
                "px": "60000",
                "sz": "2",
                "fee": "0",
                "feeCcy": "USDT",
                "_script": ["0"],
            }
            self.assertEqual(len(reconcile_unresolved_demo_orders(broker, store, cancel_resting=False)), 1)

    def test_rt2_edge3_dry_run_projects_expired_submitting_51603_with_zero_sqlite_writes_and_over_2d_unknown_recovers(self):
        cfg = LitePortfolioConfig(single_coin_dir_cap_pct=D("50"), max_total_short_pct=D("200"))
        sender = _EdgeOkxSender(equity_usdt="10000")
        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td))
            _xsmom_running(store, cfg)
            broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0, sleep=lambda _s: None)

            # 植入兩筆停機 3 天（4320 分鐘 > 2 天上限）的未送達 SUBMITTING 與 UNKNOWN 委託
            store.register_order_intent("sub3daysold", "BTC-USDT-SWAP", "buy", "post_only", D("0.02"))
            store.register_order_intent("unk3daysold", "ETH-USDT-SWAP", "sell", "post_only", D("0.1"))
            with store._connect() as conn:
                conn.execute("UPDATE demo_orders SET state = 'UNKNOWN', reason = 'ambiguous_submit:50004' WHERE cl_ord_id = 'unk3daysold'")
            _backdate_orders(store, 3 * 24 * 60)
            before = _db_dump(store)

            # dry_run=True：預演能投影結案（不假報預檢阻擋），且對 SQLite 完全零寫入
            dry = rebalance_instances(
                broker,
                store,
                config=cfg,
                market_snap=_xs_market(0, flip=False),
                instances=load_instances(store, cfg),
                trigger="manual",
                dry_run=True,
            )
            self.assertTrue(dry["ok"])
            self.assertEqual(_db_dump(store), before, "dry_run=True 嚴禁寫入 SQLite")
            self.assertEqual(len(store.get_unresolved_orders()), 2)

            # dry_run=False：實際結案兩筆陳舊未決委託並執行與 dry_run 相同的調倉計畫
            real = rebalance_instances(
                broker,
                store,
                config=cfg,
                market_snap=_xs_market(0, flip=False),
                instances=load_instances(store, cfg),
                trigger="manual",
                dry_run=False,
            )
            self.assertTrue(real["ok"], real.get("halt_reason"))
            self.assertEqual(store.get_unresolved_orders(), [])
            dry_plan = [(p["inst_id"], p["side"], p["qty"]) for p in dry["planned_orders"]]
            real_plan = [(p["inst_id"], p["side"], p["qty"]) for p in real["planned_orders"]]
            self.assertEqual(dry_plan, real_plan)


class RT3PaginatedBackfillAndContiguityGateTests(unittest.TestCase):
    """RT-3 邊界條件：跨頁深度回補（180 天）、無法補齊真缺口拋錯與新鮮度閘門獨立攔截缺口。"""

    def test_rt3_edge1_multi_page_backfill_across_180_day_archive_gap_matches_fresh_archive_for_tsmom_and_donchian(self):
        # 2027-05-30 距 ARCHIVE_LAST_DAY (2026-11-30) 達 181 天，超過首頁 100 根，必須透過 after 翻第 2 頁
        today = datetime(2027, 5, 30, tzinfo=UTC)
        cfg = LitePortfolioConfig(single_coin_dir_cap_pct=D("50"), max_total_short_pct=D("200"))
        inst = _instances(
            core_tsmom_1d={"state": "running", "alloc_pct": "50", "multiplier": "1"},
            donchian_ens_9={"state": "running", "alloc_pct": "50", "multiplier": "1"},
        )
        with tempfile.TemporaryDirectory() as td:
            stale_dir = Path(td) / "stale-180d"
            fresh_dir = Path(td) / "fresh-2d"
            _write_archive(stale_dir, ARCHIVE_LAST_DAY, n_days=520)
            _write_archive(fresh_dir, today - timedelta(days=2), n_days=520)

            stale_sender = _CandleOkx(today)
            stale_broker = OkxDemoBroker(_creds(), sender=stale_sender, sleep=lambda _s: None)
            fresh_broker = OkxDemoBroker(_creds(), sender=_CandleOkx(today), sleep=lambda _s: None)

            stale_snap = refresh_market_snapshot_from_okx(stale_broker, MarketSeriesStore(stale_dir))
            fresh_snap = refresh_market_snapshot_from_okx(fresh_broker, MarketSeriesStore(fresh_dir))

            self.assertEqual(check_market_signal_freshness(stale_snap, now_utc=today + timedelta(minutes=5)), (True, "ok"))
            self.assertEqual(_holes(stale_snap, window=500), [])
            # 確認確實觸發了帶 after 參數的第 2 頁請求
            paged_reqs = [r for r in stale_sender.requests if "after=" in dict(parse_qsl(r.partition("?")[2])) or "after=" in r]
            self.assertGreaterEqual(len(paged_reqs), 10, "181 天缺口必須對 10 檔永續合約觸發第 2 頁 after 回補")

            v_stale, _, _ = build_instance_targets(cfg, stale_snap, equity_usdt=D("10000"), marks={}, instances=inst)
            v_fresh, _, _ = build_instance_targets(cfg, fresh_snap, equity_usdt=D("10000"), marks={}, instances=inst)
            self.assertEqual(v_stale["core_tsmom_1d"], v_fresh["core_tsmom_1d"])
            self.assertEqual(v_stale["donchian_ens_9"], v_fresh["donchian_ens_9"])

    def test_rt3_edge2_unfillable_exchange_candle_gap_raises_explicit_error_instead_of_silent_distortion(self):
        today = datetime(2027, 3, 1, tzinfo=UTC)  # 距 11-30 共 91 天
        with tempfile.TemporaryDirectory() as td:
            arch_dir = Path(td) / "arch"
            _write_archive(arch_dir, ARCHIVE_LAST_DAY, n_days=420)
            base = MarketSeriesStore(arch_dir)
            # 交易所僅回最近 40 天 K 線 -> 中間留有約 50 天真缺口無法接上歸檔
            capped_broker = OkxDemoBroker(_creds(), sender=_CappedHistoryCandleOkx(today, max_history_days=40), sleep=lambda _s: None)
            with self.assertRaises(DemoBrokerError) as ctx:
                refresh_market_snapshot_from_okx(capped_broker, base)
            self.assertIn("缺口", str(ctx.exception))

    def test_rt3_edge3_freshness_gate_independently_blocks_gapped_snapshot_even_when_last_bar_is_today(self):
        today = datetime(2026, 12, 10, tzinfo=UTC)
        with tempfile.TemporaryDirectory() as td:
            arch_dir = Path(td) / "arch-fresh"
            _write_archive(arch_dir, today - timedelta(days=1), n_days=420)
            base = MarketSeriesStore(arch_dir)
            snap = base.snapshot_at(len(base.common_days) - 1)
            self.assertEqual(check_market_signal_freshness(snap, now_utc=today + timedelta(hours=1)), (True, "ok"))

            # 人為挖掉 BTC-USDT-SWAP 倒數第 25 根日線（製造 1 天內部缺口，但最後一根仍是最新）
            gapped = dict(snap)
            gapped_bars = dict(snap["daily_bars"])
            btc_bars = list(gapped_bars["BTC-USDT-SWAP"])
            removed = btc_bars.pop(-25)
            gapped_bars["BTC-USDT-SWAP"] = btc_bars
            gapped["daily_bars"] = gapped_bars

            ok, why = check_market_signal_freshness(gapped, now_utc=today + timedelta(hours=1))
            self.assertFalse(ok)
            self.assertIn("缺口", why)
            self.assertIn("BTC-USDT-SWAP", why)
            _ = removed

            # 驗證 execute_demo_rebalance 遇到缺口快照時：dry_run=True 拋錯且零寫入，dry_run=False 拋錯並記錄稽核事件
            store = DemoExecutionStore(Path(td) / "work")
            broker = OkxDemoBroker(_creds(), sender=_EdgeOkxSender(equity_usdt="10000"), post_only_wait_s=0.0)
            before = _db_dump(store)
            with self.assertRaises(DemoBrokerError):
                execute_demo_rebalance(
                    broker, store, config=LitePortfolioConfig(), market_snap=gapped, dry_run=True, now_utc=today + timedelta(hours=1)
                )
            self.assertEqual(_db_dump(store), before)
            with self.assertRaises(DemoBrokerError):
                execute_demo_rebalance(
                    broker, store, config=LitePortfolioConfig(), market_snap=gapped, dry_run=False, now_utc=today + timedelta(hours=1)
                )
            self.assertTrue(any("新鮮度" in e["title"] or "缺口" in json.dumps(e["detail"], ensure_ascii=False) for e in store.get_history(limit=5)["events"]))


class SchedulerQueuedRequestReadTearTests(unittest.TestCase):
    """雙行程佇列讀取撕裂保護：tick 開頭讀到舊 instances 後若佇列剛入列新請求，須重讀 instances 避免誤吞為 stale。"""

    def test_concurrent_queued_request_after_initial_instance_read_is_rechecked_and_executed(self):
        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td))
            old_view = _instances()
            new_view = _instances(donchian_ens_9={"state": "running", "pending_run": True, "intent_rev": 1})
            views = [old_view, new_view, new_view]
            triggers: list[str] = []

            def _get_inst():
                return views.pop(0) if len(views) > 1 else views[0]

            req = {
                "seq": 1,
                "trigger": "start",
                "strategy_id": "donchian_ens_9",
                "requests": {
                    "donchian_ens_9": {
                        "seq": 1,
                        "trigger": "start",
                        "strategy_id": "donchian_ens_9",
                        "intent_rev": 1,
                        "expect_state": "running",
                    }
                },
            }
            sched = PortfolioScheduler(
                work_dir=Path(td),
                get_store=lambda: store,
                get_instances=_get_inst,
                run_rebalance=lambda tr: triggers.append(tr) or {"ok": True},
                refresh_account=dict,
                get_run_request=lambda: req,
                mode="external",
                run_checked=lambda tr, _entries, _inc: triggers.append(tr) or {"ok": True},
            )
            did = sched.tick(now_utc=datetime(2026, 12, 8, 1, 0, tzinfo=UTC))
            self.assertEqual(did, "rebalance:start:ok")
            self.assertEqual(triggers, ["start"])
            self.assertIsNone(sched.state().get("last_stale_request"))


class P21LiveOrder51603AndAuditEventTests(unittest.TestCase):
    """Opus R1 審查 P2-1 / P2-6 補修：帳本 LIVE 遇查單 51603（或空陣列 order_not_found）收斂、4 邊界與孤兒撤單稽核事件。"""

    def test_p21_repro_live_order_purged_with_51603_resolves_within_retries_both_51603_and_empty_query(self):
        cfg = LitePortfolioConfig(single_coin_dir_cap_pct=D("50"), max_total_short_pct=D("200"))
        for empty_shape in (False, True):
            with self.subTest(empty_not_found=empty_shape), tempfile.TemporaryDirectory() as td:
                sender = _EdgeOkxSender(equity_usdt="10000")
                sender.empty_not_found = empty_shape
                store = DemoExecutionStore(Path(td))
                _xsmom_running(store, cfg)
                broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0, sleep=lambda _s: None)

                # 分段追價掛單上簿（帳本記 LIVE）後遇斷線且當場撤單失敗；隨後該 0 成交單已於交易所撤銷並逾保留期遭清出（查單回 51603 或空陣列）
                sender.fail_ticker_call = 2
                sender.fail_cancel_calls = 1
                with self.assertRaises(DemoBrokerError):
                    rebalance_instances(
                        broker,
                        store,
                        config=cfg,
                        market_snap=_xs_market(0, flip=False),
                        instances=load_instances(store, cfg),
                        trigger="daily",
                    )
                unresolved_initial = store.get_unresolved_orders()
                self.assertEqual([u["state"] for u in unresolved_initial], ["LIVE"])
                orphan_cid = unresolved_initial[0]["cl_ord_id"]
                sender.live.pop(orphan_cid, None)
                sender.orders_by_cl.pop(orphan_cid, None)

                errors: list[str] = []
                ok = False
                for attempt in range(4):
                    _backdate_orders(store, 20 + 15 * attempt)
                    try:
                        res = rebalance_instances(
                            broker,
                            store,
                            config=cfg,
                            market_snap=_xs_market(0, flip=False),
                            instances=load_instances(store, cfg),
                            trigger="pending_retry",
                        )
                        ok = bool(res.get("ok"))
                    except DemoBrokerError as exc:
                        errors.append(f"retry {attempt + 1}: {str(exc)[:160]}")
                        continue
                    if ok:
                        break

                self.assertTrue(
                    ok,
                    f"LIVE 孤兒單遭 OKX 清出（empty_not_found={empty_shape}）後重試 4 次仍卡死：\n  "
                    + "\n  ".join(errors)
                    + f"\n  unresolved={[(u['cl_ord_id'], u['state']) for u in store.get_unresolved_orders()]}",
                )
                self.assertEqual(store.get_unresolved_orders(), [])
                with store._connect() as conn:
                    row = conn.execute("SELECT state, reason, filled_qty FROM demo_orders WHERE cl_ord_id = ?", (orphan_cid,)).fetchone()
                self.assertEqual((row["state"], row["reason"], D(row["filled_qty"])), ("CANCELED", "not_pending_no_fills", ZERO))

    def test_p21_edge1_live_under_min_age_stays_unresolved_and_preserves_live_state(self):
        """邊界 ①：LIVE 未滿 FILLS_CONFIRM_MIN_AGE_S（600 秒）不結案，且在空陣列路徑下亦不把 LIVE 降級覆寫為 UNKNOWN。"""
        for empty_shape in (False, True):
            with self.subTest(empty_not_found=empty_shape), tempfile.TemporaryDirectory() as td:
                sender = _EdgeOkxSender(equity_usdt="10000")
                sender.empty_not_found = empty_shape
                store = DemoExecutionStore(Path(td))
                broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0, sleep=lambda _s: None)

                store.record_order(
                    OrderResult("mkrlivefresh1", "BTC-USDT-SWAP", "buy", "post_only", D("0.02"), ZERO, ZERO, ZERO, "LIVE", reason="live")
                )
                # 帳齡僅 5 分鐘（300 秒 < 600 秒）：不得結案，且 state 維持 LIVE
                _backdate_orders(store, 5)
                unresolved = reconcile_unresolved_demo_orders(broker, store, cancel_resting=True)
                self.assertEqual(len(unresolved), 1)
                self.assertEqual(store.get_unresolved_orders()[0]["state"], "LIVE")

                # 帳齡達 11 分鐘（660 秒 >= 600 秒）：安全結案為 CANCELED
                _backdate_orders(store, 11)
                self.assertEqual(reconcile_unresolved_demo_orders(broker, store, cancel_resting=True), [])
                row = store.get_history(limit=5)["orders"][0]
                self.assertEqual((row["state"], row["reason"], D(row["filled_qty"])), ("CANCELED", "not_pending_no_fills", ZERO))

    def test_p21_edge2_live_still_in_orders_pending_cancels_instead_of_directly_marking_canceled(self):
        """邊界 ②：LIVE 查單回 51603／空陣列但仍在 orders-pending 時，走撤單而不直接記 CANCELED。"""
        for empty_shape in (False, True):
            with self.subTest(empty_not_found=empty_shape), tempfile.TemporaryDirectory() as td:
                sender = _EdgeOkxSender(equity_usdt="10000")
                sender.empty_not_found = empty_shape
                store = DemoExecutionStore(Path(td))
                broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0, sleep=lambda _s: None)

                store.record_order(
                    OrderResult("mkrlivepend01", "BTC-USDT-SWAP", "buy", "post_only", D("0.02"), ZERO, ZERO, ZERO, "LIVE", reason="live")
                )
                _backdate_orders(store, 20)
                # 放入 sender.live 使 /trade/orders-pending 列出此單，但不放入 orders_by_cl 使 /trade/order 回 51603 / 空陣列
                sender.live["mkrlivepend01"] = {
                    "instId": "BTC-USDT-SWAP",
                    "clOrdId": "mkrlivepend01",
                    "side": "buy",
                    "state": "live",
                    "accFillSz": "0",
                    "avgPx": "0",
                    "px": "60000",
                    "sz": "2",
                    "fee": "0",
                    "feeCcy": "USDT",
                    "_script": ["0"],
                }

                # (a) cancel_resting=False：絕不直接記 CANCELED，亦不送撤單 POST
                self.assertEqual(len(reconcile_unresolved_demo_orders(broker, store, cancel_resting=False)), 1)
                self.assertEqual(sender.cancel_requests_count(), 0)
                self.assertEqual(store.get_unresolved_orders()[0]["state"], "LIVE")

                # (b) cancel_resting=True：必須送出 POST /api/v5/trade/cancel-order（僅送 1 次）；因撤單後 /trade/order 仍查無此單，
                # 當輪 cancel_order 回 UNKNOWN 不盲記 CANCELED，維持 LIVE 等次輪確認已不在 orders-pending 並核對 fills 後結案
                self.assertEqual(len(reconcile_unresolved_demo_orders(broker, store, cancel_resting=True)), 1)
                self.assertEqual(sender.cancel_requests_count(), 1, "仍在 pending 時須發送撤單 POST 且同輪不重複發送")
                self.assertEqual(store.get_unresolved_orders()[0]["state"], "LIVE")
                self.assertEqual(sender.resting_own_orders(), [])

                # 次輪確認已不在 orders-pending 且無 fills -> 安全結案為 CANCELED
                self.assertEqual(reconcile_unresolved_demo_orders(broker, store, cancel_resting=True), [])
                row = store.get_history(limit=5)["orders"][0]
                self.assertEqual((row["state"], row["reason"]), ("CANCELED", "not_pending_no_fills"))

    def test_p21_edge3_live_with_fills_records_actual_execution_without_dropping_fills(self):
        """邊界 ③：LIVE 查單回 51603／空陣列但在 /trade/fills 有全額或部分成交時，如實記為成交不漏單。"""
        for empty_shape in (False, True):
            with self.subTest(empty_not_found=empty_shape), tempfile.TemporaryDirectory() as td:
                sender = _EdgeOkxSender(equity_usdt="10000")
                sender.empty_not_found = empty_shape
                store = DemoExecutionStore(Path(td))
                broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0, sleep=lambda _s: None)

                # (a) 全額成交（2 張 = 0.02 BTC）：即使剛寫入未滿等待期，亦立即記為 FILLED
                store.record_order(
                    OrderResult("mkrlivefull01", "BTC-USDT-SWAP", "buy", "post_only", D("0.02"), ZERO, ZERO, ZERO, "LIVE", reason="live")
                )
                sender.fills = [
                    {
                        "instId": "BTC-USDT-SWAP",
                        "clOrdId": "mkrlivefull01",
                        "side": "buy",
                        "ordId": "301", "tradeId": "3", "fillSz": "2",
                        "fillPx": "61000",
                        "fee": "-0.244",
                        "feeCcy": "USDT",
                    }
                ]
                self.assertEqual(reconcile_unresolved_demo_orders(broker, store, cancel_resting=True), [])
                self.assertEqual(store.get_owned_positions_qty(), {"BTC-USDT-SWAP": D("0.02")})
                with store._connect() as conn:
                    r_full = conn.execute("SELECT state, reason, filled_qty, avg_px, fee_usdt FROM demo_orders WHERE cl_ord_id = 'mkrlivefull01'").fetchone()
                self.assertEqual(
                    (r_full["state"], r_full["reason"], D(r_full["filled_qty"]), D(r_full["avg_px"]), D(r_full["fee_usdt"])),
                    ("FILLED", "confirmed_by_fills", D("0.02"), D("61000"), D("0.244")),
                )

                # (b) 部分成交（請求 0.02 BTC，成交 1 張 = 0.01 BTC）且已不在 pending、已滿等待期 -> 記 CANCELED 並保留 0.01 BTC 成交
                store.record_order(
                    OrderResult("mkrlivepart01", "BTC-USDT-SWAP", "buy", "post_only", D("0.02"), ZERO, ZERO, ZERO, "LIVE", reason="live")
                )
                _backdate_orders(store, 15)
                sender.fills = [
                    {
                        "instId": "BTC-USDT-SWAP",
                        "clOrdId": "mkrlivepart01",
                        "side": "buy",
                        "ordId": "301", "tradeId": "4", "fillSz": "1",
                        "fillPx": "62000",
                        "fee": "-0.124",
                        "feeCcy": "USDT",
                    }
                ]
                self.assertEqual(reconcile_unresolved_demo_orders(broker, store, cancel_resting=True), [])
                self.assertEqual(store.get_owned_positions_qty(), {"BTC-USDT-SWAP": D("0.03")})
                with store._connect() as conn:
                    r_part = conn.execute("SELECT state, reason, filled_qty, avg_px, fee_usdt FROM demo_orders WHERE cl_ord_id = 'mkrlivepart01'").fetchone()
                self.assertEqual(
                    (r_part["state"], r_part["reason"], D(r_part["filled_qty"]), D(r_part["avg_px"]), D(r_part["fee_usdt"])),
                    ("CANCELED", "confirmed_by_fills_not_pending", D("0.01"), D("62000"), D("0.124")),
                )

    def test_p21_edge4_partial_with_51603_or_empty_query_never_closes_or_downgrades_to_unknown(self):
        """邊界 ④：PARTIAL 遇 51603 或空陣列 order_not_found 時，絕不納入自動結案，亦不得降級為 UNKNOWN 而在次輪被誤清。"""
        for empty_shape in (False, True):
            with self.subTest(empty_not_found=empty_shape), tempfile.TemporaryDirectory() as td:
                sender = _EdgeOkxSender(equity_usdt="10000")
                sender.empty_not_found = empty_shape
                store = DemoExecutionStore(Path(td))
                broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0, sleep=lambda _s: None)

                store.record_order(
                    OrderResult(
                        "mkrpartial001", "ETH-USDT-SWAP", "buy", "post_only", D("0.5"), D("0.2"), D("3000"), D("0.12"), "PARTIAL", reason="partially_filled"
                    )
                )
                _backdate_orders(store, 3 * 24 * 60)

                # 連續執行兩輪（防止第 1 輪偷偷改寫 state 為 UNKNOWN 後第 2 輪誤入 UNKNOWN 結案路徑）
                for round_idx in range(2):
                    unresolved = reconcile_unresolved_demo_orders(broker, store, cancel_resting=True)
                    self.assertEqual(len(unresolved), 1, f"round {round_idx + 1}: PARTIAL 遇查無此單絕不可自動結案")
                    rows = store.get_unresolved_orders()
                    self.assertEqual(len(rows), 1)
                    self.assertEqual(rows[0]["state"], "PARTIAL", "PARTIAL 狀態不得被覆寫為 UNKNOWN")
                self.assertEqual(store.get_owned_positions_qty(), {"ETH-USDT-SWAP": D("0.2")})

    def test_p26_orphan_order_canceled_audit_event_logged_across_all_cancel_resting_paths(self):
        """P2-6：在 _resolve_not_found_order、OkxDemoApiError (50013) 與 DemoBrokerError (網路斷線) 三條撤單路徑皆寫入 orphan_order_canceled 稽核事件。"""
        with tempfile.TemporaryDirectory() as td:
            sender = _EdgeOkxSender(equity_usdt="10000")
            store = DemoExecutionStore(Path(td))
            broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0, sleep=lambda _s: None)

            def _seed_resting(cid: str, filled_contracts: str = "0", st: str = "LIVE") -> None:
                row = {
                    "instId": "BTC-USDT-SWAP",
                    "clOrdId": cid,
                    "side": "buy",
                    "state": "partially_filled" if D(filled_contracts) > ZERO else "live",
                    "accFillSz": filled_contracts,
                    "avgPx": "60000" if D(filled_contracts) > ZERO else "0",
                    "px": "60000",
                    "sz": "2",
                    "fee": "0",
                    "feeCcy": "USDT",
                    "_script": ["0"],
                }
                sender.live[cid] = row
                sender.orders_by_cl[cid] = row
                store.record_order(
                    OrderResult(cid, "BTC-USDT-SWAP", "buy", "post_only", D("0.02"), D(filled_contracts) * D("0.01"), D("60000"), ZERO, st, reason=st.lower())
                )

            # 路徑 1：首次查單暫回 51603，進 _resolve_not_found_order 發現仍在 orders-pending，cancel_order 撤單並確認終態 CANCELED
            _seed_resting("mkraudit51603", "0", "LIVE")
            sender.not_found_get_order_calls = {sender.get_order_call_count + 1}
            self.assertEqual(reconcile_unresolved_demo_orders(broker, store, cancel_resting=True), [])

            # 路徑 2：首次查單回 50013 busy (OkxDemoApiError)，except 分支 cancel_order 撤單並確認終態 CANCELED（含部分成交 0.01 BTC）
            _seed_resting("mkraudit50013", "1", "PARTIAL")
            sender.busy_get_order_calls = {sender.get_order_call_count + 1}
            self.assertEqual(reconcile_unresolved_demo_orders(broker, store, cancel_resting=True), [])

            # 路徑 3：首次查單遇網路斷線 (DemoBrokerError)，except 分支 cancel_order 撤單並確認終態 CANCELED
            _seed_resting("mkrauditnet01", "0", "LIVE")
            sender.fail_get_order_calls = {sender.get_order_call_count + 1}
            self.assertEqual(reconcile_unresolved_demo_orders(broker, store, cancel_resting=True), [])

            orphan_events = {
                e["detail"].get("cl_ord_id"): e["detail"]
                for e in store.get_history(limit=20)["events"]
                if isinstance(e.get("detail"), dict) and e["detail"].get("kind") == "orphan_order_canceled"
            }
            self.assertEqual(set(orphan_events.keys()), {"mkraudit51603", "mkraudit50013", "mkrauditnet01"})
            self.assertEqual(orphan_events["mkraudit51603"]["terminal_state"], "CANCELED")
            self.assertEqual(orphan_events["mkraudit51603"]["filled_qty"], "0")
            self.assertEqual(orphan_events["mkraudit50013"]["terminal_state"], "CANCELED")
            self.assertEqual(orphan_events["mkraudit50013"]["filled_qty"], "0.01")
            self.assertEqual(orphan_events["mkrauditnet01"]["terminal_state"], "CANCELED")


if __name__ == "__main__":
    unittest.main()
