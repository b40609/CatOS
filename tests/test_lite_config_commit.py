"""獨立設定檔（lite_config.sqlite3）提交、存檔失敗狀態不變、並發與亂序故障測試。

預期值只來自測試指令，不能從受測帳本讀回當答案。
"""

from __future__ import annotations

import hashlib
import json
import random
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch

from catos_lite.config import CONFIG_SCHEMA_VERSION, DEMO_INSTALL_META_KV, LitePortfolioConfig
from catos_lite.config_store import PortfolioConfigStore
from catos_lite.ledger import LitePaperEngine, MarketSeriesStore
from catos_lite.okx_demo_store import DemoExecutionStore
from tests.test_catos_lite_ab_r1_fixes import FakeOkxDemoSender, _posted, _web

STRICT = (10, 15, 1)
LOOSE = (25, 35, 4)


def limits(cfg: LitePortfolioConfig):
    return cfg.disaster_daily_loss_pct, cfg.hard_daily_loss_pct, cfg.directional_multiplier


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _paper_snapshot(eng: LitePaperEngine) -> dict:
    ov = eng.get_overview()
    with eng._connect() as conn:
        vpos = [dict(r) for r in conn.execute("SELECT * FROM virtual_positions ORDER BY strategy_id, inst_id").fetchall()]
        epos = [dict(r) for r in conn.execute("SELECT * FROM exchange_positions ORDER BY inst_id").fetchall()]
        orders = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        fills = conn.execute("SELECT COUNT(*) FROM fills").fetchone()[0]
        eq_rows = conn.execute("SELECT COUNT(*) FROM equity_curve").fetchone()[0]
        kv = {
            k: eng._kv_get(conn, k)
            for k in (
                "step_count",
                "run_state",
                "usdt_cash_usdt",
                "reserve_cash_usdt",
                "paper_initial_capital_usdt",
                "day_baseline_equity",
                "disaster_latched",
                "killed",
            )
        }
    return {
        "vpos": vpos,
        "epos": epos,
        "orders": orders,
        "fills": fills,
        "eq_rows": eq_rows,
        "kv": kv,
        "account": {
            k: ov["account"][k]
            for k in (
                "total_equity_usdt",
                "initial_capital_usdt",
                "total_pnl_usdt",
                "total_pnl_pct",
                "disaster_latched",
                "killed",
                "pause_new_entries",
            )
        },
        "config": eng.get_config().to_dict(),
    }


def _write_legacy_paper_db(
    work_dir: Path,
    stored_cfg: dict,
    *,
    schema_version: int | None = None,
    config_rev: int | None = None,
) -> Path:
    work_dir.mkdir(parents=True, exist_ok=True)
    db = work_dir / "lite_paper.sqlite3"
    with closing(sqlite3.connect(str(db))) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS kv_state (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
        conn.execute("INSERT OR REPLACE INTO kv_state (k, v) VALUES ('initialized', 'true')")
        conn.execute(
            "INSERT OR REPLACE INTO kv_state (k, v) VALUES ('config', ?)",
            (json.dumps(stored_cfg, ensure_ascii=False),),
        )
        if schema_version is not None:
            conn.execute(
                "INSERT OR REPLACE INTO kv_state (k, v) VALUES ('config_schema_version', ?)",
                (json.dumps(schema_version),),
            )
        if config_rev is not None:
            conn.execute(
                "INSERT OR REPLACE INTO kv_state (k, v) VALUES ('config_rev', ?)",
                (json.dumps(config_rev),),
            )
        conn.commit()
    return db


@contextmanager
def fail_commit(db_path: Path, number: int, *, after: bool = False):
    """只攔截指定暫存帳本確實有寫入的第 N 次提交。after 模擬落盤後程序中斷。"""
    original = sqlite3.connect
    hits = []

    class Interrupted(sqlite3.Connection):
        def commit(self):
            if self.in_transaction and self.total_changes:
                hits.append(len(hits) + 1)
                if len(hits) == number:
                    if after:
                        super().commit()
                    raise sqlite3.OperationalError("injected commit error")
            super().commit()

    def connect(path, *args, **kwargs):
        if str(path) == str(db_path):
            kwargs["factory"] = Interrupted
        return original(path, *args, **kwargs)

    with patch.object(sqlite3, "connect", connect):
        yield hits


@contextmanager
def hold_write_lock(db_path: Path):
    """對指定 SQLite 檔持有真實 BEGIN IMMEDIATE 寫鎖，零 monkeypatch 測試寫鎖逾時。"""
    with closing(sqlite3.connect(str(db_path), isolation_level=None)) as lock_conn:
        lock_conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        finally:
            lock_conn.execute("ROLLBACK")


class ConfigCommitTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.market = MarketSeriesStore(self.root / "empty")

    def engine(self, root: Path) -> LitePaperEngine:
        return LitePaperEngine(work_dir=root, market_store=self.market, external_kill_switch_path=root / "ks.jsonl")

    def backup(self, source: Path, root: Path) -> None:
        root.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(source)) as src, closing(sqlite3.connect(root / source.name)) as dest:
            src.backup(dest)

    def test_refresh_racing_reset_cannot_publish_old_config_or_miss_hard_stop(self):
        """R4 #1：帳戶刷新與重設交錯時，不得發佈舊風控快照，8500 虧損 15% 必觸發硬鎖與總開關。"""
        for hook in ("get_or_update_risk_state", "kv_set_if_rev"):
            with self.subTest(hook=hook):
                root = self.root / hook
                root.mkdir()
                sender = FakeOkxDemoSender(equity_usdt="10000")
                client, rt = _web(root, sender)
                engine, store = rt.ctx()["engine"], rt.demo_store
                self.assertTrue(engine.reset_paper(preset_id="aggressive")["ok"])
                rt.refresh_account()
                sender.equity_usdt = "8500"
                ready, resume = threading.Event(), threading.Event()
                original = getattr(store, hook)

                def pause(*args, **kwargs):
                    ready.set()
                    self.assertTrue(resume.wait(15))
                    return original(*args, **kwargs)

                with ThreadPoolExecutor(1) as pool, patch.object(store, hook, pause):
                    future = pool.submit(rt.refresh_account)
                    try:
                        self.assertTrue(ready.wait(15))
                        reset = client.post("/api/portfolio/paper/reset", json={"preset_id": "demo_first_1x"})
                        self.assertEqual(reset.status_code, 200)
                        rev_after_reset = engine.get_config_rev()
                    finally:
                        resume.set()
                    result = future.result()
                self.assertEqual(engine.get_config_rev(), rev_after_reset)
                self.assertEqual(limits(rt.config()), STRICT)
                self.assertTrue(result["risk"]["hard_latched"])
                self.assertFalse(_posted(sender))
                # 拿掉 Paper 只留 lite_config + lite_demo 還原，仍維持嚴格 10/15 1x
                restored = root / "restore"
                self.backup(engine.config_store.db_path, restored)
                self.backup(store.db_path, restored)
                self.assertEqual(limits(self.engine(restored).get_config()), STRICT)

    def test_failed_save_preserves_positions_locks_cash_and_pnl(self):
        """R5 B1 全部 5 案例：存檔失敗（設定檔真實寫鎖逾時或 Paper 提交失敗）時，倉位、停損鎖、全平鎖、現金、損益、設定全都不變。"""
        for fault_mode in ("config_lock", "paper_commit_fail"):
            with self.subTest(fault_mode=fault_mode):
                # (a) reset_paper(5000, aggressive) 於已持倉時存檔失敗 -> 倉位/委託/成交/現金/損益/設定全不變
                d_a = self.root / f"b1a_{fault_mode}"
                d_a.mkdir()
                c_a, rt_a = _web(d_a, FakeOkxDemoSender(equity_usdt="10000"))
                eng_a = rt_a.ctx()["engine"]
                self.assertTrue(eng_a.step_rebalance(advance_days=3)["ok"])
                before_a = _paper_snapshot(eng_a)
                self.assertGreater(len(before_a["vpos"]), 0)
                self.assertGreater(before_a["orders"], 0)
                self.assertGreater(before_a["fills"], 0)
                if fault_mode == "config_lock":
                    with hold_write_lock(eng_a.config_store.db_path), patch.object(PortfolioConfigStore, "_WRITE_TIMEOUT_S", 0.1):
                        resp_a = c_a.post("/api/portfolio/paper/reset", json={"total_capital_usdt": "5000", "preset_id": "aggressive"})
                else:
                    with fail_commit(eng_a.db_path, 1) as hits_a:
                        resp_a = c_a.post("/api/portfolio/paper/reset", json={"total_capital_usdt": "5000", "preset_id": "aggressive"})
                    self.assertEqual(hits_a, [1])
                self.assertEqual(resp_a.status_code, 503)
                self.assertFalse(resp_a.json()["reset"]["ok"])
                self.assertEqual(_paper_snapshot(eng_a), before_a)

                # (b) apply_config(5000, aggressive) 於 step 0 存檔失敗 -> 現金/基準/本金/損益(0.00)/設定全不變
                d_b = self.root / f"b1b_{fault_mode}"
                d_b.mkdir()
                c_b, rt_b = _web(d_b, FakeOkxDemoSender(equity_usdt="10000"))
                eng_b = rt_b.ctx()["engine"]
                before_b = _paper_snapshot(eng_b)
                if fault_mode == "config_lock":
                    with hold_write_lock(eng_b.config_store.db_path), patch.object(PortfolioConfigStore, "_WRITE_TIMEOUT_S", 0.1):
                        resp_b = c_b.post("/api/portfolio/config/apply", json={"patch": {"total_capital_usdt": "5000", "preset_id": "aggressive"}})
                else:
                    with fail_commit(eng_b.db_path, 1) as hits_b:
                        resp_b = c_b.post("/api/portfolio/config/apply", json={"patch": {"total_capital_usdt": "5000", "preset_id": "aggressive"}})
                    self.assertEqual(hits_b, [1])
                self.assertEqual(resp_b.status_code, 503)
                self.assertFalse(resp_b.json()["applied"])
                self.assertEqual(_paper_snapshot(eng_b), before_b)

                # (c) set_pause_new_entries(False) 於 disaster_latched=True 存檔失敗 -> 日損鎖與暫停態絕不解除
                d_c = self.root / f"b1c_{fault_mode}"
                d_c.mkdir()
                c_c, rt_c = _web(d_c, FakeOkxDemoSender(equity_usdt="10000"))
                eng_c = rt_c.ctx()["engine"]
                self.assertTrue(eng_c.set_pause_new_entries(True)["ok"])
                with eng_c._connect() as conn:
                    eng_c._kv_set(conn, "disaster_latched", True)
                    eng_c._kv_set(conn, "run_state", "paused")
                before_c = _paper_snapshot(eng_c)
                if fault_mode == "config_lock":
                    with hold_write_lock(eng_c.config_store.db_path), patch.object(PortfolioConfigStore, "_WRITE_TIMEOUT_S", 0.1):
                        resp_c = c_c.post("/api/portfolio/actions/pause", json={"paused": False})
                else:
                    with fail_commit(eng_c.db_path, 1) as hits_c:
                        resp_c = c_c.post("/api/portfolio/actions/pause", json={"paused": False})
                    self.assertEqual(hits_c, [1])
                self.assertEqual(resp_c.status_code, 503)
                self.assertFalse(resp_c.json()["action"]["ok"])
                after_c = _paper_snapshot(eng_c)
                self.assertEqual(after_c, before_c)
                self.assertTrue(after_c["kv"]["disaster_latched"])
                self.assertEqual(after_c["kv"]["run_state"], "paused")

                # (d) reset_paper(5000, aggressive) 於 killed=True 存檔失敗 -> 全平鎖絕不解除
                d_d = self.root / f"b1d_kill_{fault_mode}"
                d_d.mkdir()
                c_d, rt_d = _web(d_d, FakeOkxDemoSender(equity_usdt="10000"))
                eng_d = rt_d.ctx()["engine"]
                self.assertTrue(eng_d.step_rebalance(advance_days=2)["ok"])
                self.assertTrue(eng_d.emergency_flatten_all(reason="test_kill")["ok"])
                before_d = _paper_snapshot(eng_d)
                self.assertTrue(before_d["kv"]["killed"])
                if fault_mode == "config_lock":
                    with hold_write_lock(eng_d.config_store.db_path), patch.object(PortfolioConfigStore, "_WRITE_TIMEOUT_S", 0.1):
                        resp_d = c_d.post("/api/portfolio/paper/reset", json={"total_capital_usdt": "5000", "preset_id": "aggressive"})
                else:
                    with fail_commit(eng_d.db_path, 1) as hits_d:
                        resp_d = c_d.post("/api/portfolio/paper/reset", json={"total_capital_usdt": "5000", "preset_id": "aggressive"})
                    self.assertEqual(hits_d, [1])
                self.assertEqual(resp_d.status_code, 503)
                after_d = _paper_snapshot(eng_d)
                self.assertEqual(after_d, before_d)
                self.assertTrue(after_d["kv"]["killed"])
                self.assertEqual(after_d["kv"]["run_state"], "killed")

                # (e) exit_single_strategy("core_tsmom_1d") 存檔失敗 -> 倉位/委託/成交/策略開關全不變
                d_e = self.root / f"b1e_exit_{fault_mode}"
                d_e.mkdir()
                c_e, rt_e = _web(d_e, FakeOkxDemoSender(equity_usdt="10000"))
                eng_e = rt_e.ctx()["engine"]
                self.assertTrue(eng_e.step_rebalance(advance_days=3)["ok"])
                before_e = _paper_snapshot(eng_e)
                if fault_mode == "config_lock":
                    with hold_write_lock(eng_e.config_store.db_path), patch.object(PortfolioConfigStore, "_WRITE_TIMEOUT_S", 0.1):
                        resp_e = c_e.post("/api/portfolio/actions/exit-strategy", json={"strategy_id": "core_tsmom_1d"})
                else:
                    with fail_commit(eng_e.db_path, 1) as hits_e:
                        resp_e = c_e.post("/api/portfolio/actions/exit-strategy", json={"strategy_id": "core_tsmom_1d"})
                    self.assertEqual(hits_e, [1])
                self.assertEqual(resp_e.status_code, 503)
                after_e = _paper_snapshot(eng_e)
                self.assertEqual(after_e, before_e)
                self.assertTrue(eng_e.get_config().strategy_enabled["core_tsmom_1d"])

    def test_concurrent_writers_never_clear_positions_or_corrupt_pnl(self):
        """R5 B1-e：零故障並發寫入者，以及設定檔遭外部搶先推進時，均不得清空倉位或產生假損益。"""
        # 1) 兩個引擎實例並發 reset_paper(5000, aggressive) 與 set_pause_new_entries(True)
        w1 = self.root / "conc_two_engines"
        eng1 = self.engine(w1)
        eng2 = self.engine(w1)
        self.assertTrue(eng1.step_rebalance(advance_days=3)["ok"])
        with ThreadPoolExecutor(2) as pool:
            f1 = pool.submit(eng1.reset_paper, total_capital_usdt=D("5000"), preset_id="aggressive")
            f2 = pool.submit(eng2.set_pause_new_entries, True)
            r1, r2 = f1.result(), f2.result()
        self.assertTrue(r1["ok"] and r2["ok"])
        ov = eng1.get_overview()
        self.assertEqual(ov["account"]["initial_capital_usdt"], "5000.00")
        self.assertEqual(ov["account"]["total_equity_usdt"], "5000.00")
        self.assertEqual(ov["account"]["total_pnl_usdt"], "0.00")
        self.assertEqual(ov["account"]["total_pnl_pct"], "0.00")

        # 2) reset_paper 在 Paper 交易內已呼叫 _reset_conn，但 ConfigStore 遭另一寫入者搶先推進 ->
        #    ConfigStore 拋 StaleConfigError -> Paper 整筆回滾，13 倉與原現金/損益 100% 保留！
        w2 = self.root / "conc_stale_config"
        eng3 = self.engine(w2)
        self.assertTrue(eng3.step_rebalance(advance_days=3)["ok"])
        before = _paper_snapshot(eng3)
        orig_commit = eng3.config_store.commit

        def race_external_commit(new_cfg, *, expected_rev=None, require_valid=True):
            # 另一程序先行把 pause_new_entries=True 落盤使 config_rev +1
            other_cfg = LitePortfolioConfig.apply_patch({"pause_new_entries": True}, base=eng3.config_store.get_config())
            orig_commit(other_cfg, expected_rev=expected_rev, require_valid=False)
            return orig_commit(new_cfg, expected_rev=expected_rev, require_valid=require_valid)

        with patch.object(eng3.config_store, "commit", side_effect=race_external_commit):
            res = eng3.reset_paper(total_capital_usdt=D("5000"), preset_id="aggressive")
        self.assertFalse(res["ok"])
        self.assertEqual(res["reason"], "stale_config")
        after = _paper_snapshot(eng3)
        self.assertEqual(after["vpos"], before["vpos"])
        self.assertEqual(after["orders"], before["orders"])
        self.assertEqual(after["fills"], before["fills"])
        self.assertEqual(after["kv"], before["kv"])
        self.assertEqual(after["account"]["total_pnl_usdt"], before["account"]["total_pnl_usdt"])
        self.assertEqual(limits(eng3.get_config()), STRICT)
        self.assertTrue(eng3.get_config().pause_new_entries)

    def test_replacing_or_deleting_paper_ledger_keeps_demo_risk_limits_pr23(self):
        """PR #23 同源問題：刪掉或換成舊版 lite_paper.sqlite3，Demo 與 Paper 仍維持 lite_config.sqlite3 的日損門檻。"""
        root = self.root / "pr23_replace_paper"
        root.mkdir()
        sender = FakeOkxDemoSender(equity_usdt="10000")
        _c, rt = _web(root, sender)
        rt.refresh_account()
        self.assertEqual(limits(rt.config()), STRICT)

        # (a) 刪除 lite_paper.sqlite3 後重開：維持 10%/15% 1x，絕不退回 20%/30%
        d_deleted = self.root / "pr23_deleted_paper"
        d_deleted.mkdir()
        self.backup(rt.config_store.db_path, d_deleted / "work")
        self.backup(rt.demo_store.db_path, d_deleted / "work")
        _c2, rt2 = _web(d_deleted, sender)
        self.assertEqual(limits(rt2.config()), STRICT)

        # (b) 將 lite_paper.sqlite3 換成舊版 20%/30% 帳本並重開：仍以 lite_config.sqlite3 為主（10%/15%），8500 觸發硬鎖
        d_swapped = self.root / "pr23_swapped_old_paper"
        d_swapped.mkdir()
        self.backup(rt.config_store.db_path, d_swapped / "work")
        self.backup(rt.demo_store.db_path, d_swapped / "work")
        _write_legacy_paper_db(d_swapped / "work", LitePortfolioConfig.legacy_defaults().to_dict())
        sender_swap = FakeOkxDemoSender(equity_usdt="8500")
        _c3, rt3 = _web(d_swapped, sender_swap)
        self.assertEqual(limits(rt3.config()), STRICT)
        view = rt3.refresh_account()
        self.assertTrue(view["risk"]["hard_latched"])
        self.assertTrue(rt3.demo_store.kv_get("hard_latched"))

    def test_legacy_dual_ledger_migration_takes_stricter_and_preserves_original_files(self):
        """首次升級遷移：雙帳都有明確設定且不同時取較嚴、原檔位元組不動；3 位小數舊檔與重選檔位不卡死。"""
        # 1) Paper=aggressive(25/35, 4x, carry 20% on) vs Demo=demo_first_1x(10/15, 1x, carry 0% off) -> 取嚴 10/15, 1x, carry off
        d1 = self.root / "mig_dual_diff"
        p_db = _write_legacy_paper_db(d1, LitePortfolioConfig.from_preset("aggressive").to_dict(), schema_version=1)
        demo = DemoExecutionStore(d1)
        demo.kv_set(
            DEMO_INSTALL_META_KV,
            {"schema_version": CONFIG_SCHEMA_VERSION, "config_rev": 2, "effective_config": LitePortfolioConfig().to_dict()},
        )
        p_hash_before = _sha256(p_db)
        d_hash_before = _sha256(demo.db_path)

        store1 = PortfolioConfigStore(d1)
        self.assertEqual(limits(store1.get_config()), STRICT)
        self.assertFalse(store1.get_config().carry_effective_enabled)
        # 遷移不得改動原本的 lite_paper.sqlite3 與 lite_demo.sqlite3 檔案
        self.assertEqual(_sha256(p_db), p_hash_before)
        self.assertEqual(_sha256(demo.db_path), d_hash_before)
        # 之後切回 aggressive 正常生效不卡死（驗證 R5 B4-c 消除）
        eng1 = self.engine(d1)
        self.assertTrue(eng1.apply_config({"preset_id": "aggressive"})["applied"])
        self.assertEqual(limits(eng1.get_config()), LOOSE)

        # 2) 交叉較嚴：Paper=(12, 30, 2) vs Demo=(20, 25, 1) -> (12, 25, 1)
        d2 = self.root / "mig_cross_stricter"
        p_cfg = {**LitePortfolioConfig().to_dict(), "disaster_daily_loss_pct": "12", "hard_daily_loss_pct": "30", "directional_multiplier": "2"}
        d_cfg = {**LitePortfolioConfig().to_dict(), "disaster_daily_loss_pct": "20", "hard_daily_loss_pct": "25", "directional_multiplier": "1"}
        _write_legacy_paper_db(d2, p_cfg, schema_version=2, config_rev=3)
        DemoExecutionStore(d2).kv_set(
            DEMO_INSTALL_META_KV,
            {"schema_version": CONFIG_SCHEMA_VERSION, "config_rev": 3, "effective_config": d_cfg},
        )
        self.assertEqual(limits(PortfolioConfigStore(d2).get_config()), (D("12"), D("25"), D("1")))

        # 3) 舊版 v1 含 3 位小數本金（1000.125）升級後正常更新不卡死（驗證 R5 B4-b 消除）
        d3 = self.root / "mig_3dp_capital"
        _write_legacy_paper_db(
            d3,
            {**LitePortfolioConfig.legacy_defaults().to_dict(), "total_capital_usdt": "1000.125"},
        )
        eng3 = self.engine(d3)
        self.assertEqual((eng3.get_config().disaster_daily_loss_pct, eng3.get_config().hard_daily_loss_pct), (D("20.0"), D("30.0")))
        self.assertTrue(eng3.apply_config({"rebalance_buffer_pct": "0.15"})["applied"])
        self.assertTrue(eng3.set_pause_new_entries(True)["ok"])

    def test_stale_preview_and_stale_client_cannot_undo_a_newer_reset(self):
        """過期預覽與過期 base_config_rev（HTTP 409）皆被拒絕。"""
        client, rt = _web(self.root / "stale", FakeOkxDemoSender(equity_usdt="10000"))
        eng = rt.ctx()["engine"]
        self.assertTrue(eng.reset_paper(preset_id="aggressive")["ok"])
        preview = eng.preview_config({"rebalance_buffer_pct": "0.2"})
        stage = client.post("/api/portfolio/config/preview", json={"patch": {"preset_id": "aggressive"}}).json()
        self.assertTrue(eng.reset_paper(preset_id="demo_first_1x")["ok"])
        with patch.object(eng, "preview_config", return_value=preview):
            res = eng.apply_config({"rebalance_buffer_pct": "0.2"})
            self.assertFalse(res["applied"])
            self.assertEqual(res["reason"], "stale_config")
        stale = client.post("/api/portfolio/config/apply", json={
            "base_config_rev": stage["base_config_rev"], "patch": {"preset_id": "aggressive"},
        })
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(limits(eng.get_config()), STRICT)

    def test_single_config_update_racing_refresh_account_succeeds(self):
        """驗證 R5 B2：單筆設定更新與帳戶刷新並發時，不再因 2 次重試上限打爆。"""
        root = self.root / "b2_race"
        root.mkdir()
        sender = FakeOkxDemoSender(equity_usdt="10000")
        _c, rt = _web(root, sender)
        eng = rt.ctx()["engine"]
        self.assertTrue(eng.reset_paper(preset_id="aggressive")["ok"])
        rt.refresh_account()
        sender.equity_usdt = "8500"
        with ThreadPoolExecutor(2) as pool:
            f_ref = pool.submit(rt.refresh_account)
            f_rst = pool.submit(eng.reset_paper, preset_id="demo_first_1x")
            view = f_ref.result()
            rst = f_rst.result()
        self.assertTrue(rst["ok"])
        self.assertIn("equity_usdt", view)
        # 最終再刷新一次，以 10/15 必處於硬鎖狀態
        final_view = rt.refresh_account()
        self.assertTrue(final_view["risk"]["hard_latched"])

    def test_shuffled_commit_faults_and_restart_never_widen_or_corrupt(self):
        """亂序加故障注入：雙方向、交叉門檻、config/paper 兩檔提交前後，絕不變寬且失敗不改狀態。"""
        changes = [(STRICT, LOOSE), (LOOSE, STRICT), ((12, 30, 2), (20, 25, 1))]
        cases = [
            (a, b, target, after)
            for a, b in changes
            for target in ("config", "paper")
            for after in (False, True)
        ]
        rng = random.Random(71545)
        rng.shuffle(cases)
        for index, (old, new, target, after) in enumerate(cases):
            with self.subTest(old=old, new=new, target=target, after=after):
                work = self.root / f"shuf_{index}"
                eng = self.engine(work)
                demo = DemoExecutionStore(work)

                def change(values):
                    return eng.apply_config(dict(zip(
                        ("disaster_daily_loss_pct", "hard_daily_loss_pct", "directional_multiplier"),
                        map(str, values), strict=True,
                    )))

                self.assertTrue(change(old)["applied"])
                before_snap = _paper_snapshot(eng)
                fault_db = eng.config_store.db_path if target == "config" else eng.db_path
                with fail_commit(fault_db, 1, after=after) as hits:
                    result = change(new)
                self.assertIn(1, hits)
                # 只有確實持久化完成（after=True）才會回 applied=True；否則回 False 且一切回到 old
                self.assertEqual(result["applied"], after)
                want = new if after else old
                self.assertEqual(limits(eng.get_config()), want)
                if not after:
                    self.assertEqual(_paper_snapshot(eng), before_snap)

                # 無論只留 config、config+paper、config+demo 或全部重開，結果都與 want 一致且不變寬
                for mode in ("config_only", "config_and_demo", "all"):
                    dest = work / mode
                    self.backup(eng.config_store.db_path, dest)
                    if mode != "config_only":
                        self.backup(demo.db_path, dest)
                    if mode == "all":
                        self.backup(eng.db_path, dest)
                    self.assertEqual(limits(self.engine(dest).get_config()), want)

                # 重啟後下一次正常收緊必成功，且收租仍維持關閉
                eng = self.engine(work)
                self.assertTrue(change(STRICT)["applied"])
                self.assertEqual(limits(eng.get_config()), STRICT)
                self.assertEqual(eng.get_config().effective_carry_spot_pct, D("0"))
