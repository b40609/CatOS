"""兩本 WAL 的設定提交。預期值只來自測試指令，不能從受測帳本讀回當答案。"""

from __future__ import annotations

import random
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from catos_lite.config import DEMO_INSTALL_META_KV, LitePortfolioConfig
from catos_lite.ledger import LitePaperEngine, MarketSeriesStore
from catos_lite.okx_demo_store import DemoExecutionStore
from tests.test_catos_lite_ab_r1_fixes import FakeOkxDemoSender, _posted, _web

STRICT = (10, 15, 1)
LOOSE = (25, 35, 4)


def limits(cfg):
    return cfg.disaster_daily_loss_pct, cfg.hard_daily_loss_pct, cfg.directional_multiplier


@contextmanager
def fail_commit(db_path, number, *, after=False):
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


class ConfigCommitTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.market = MarketSeriesStore(self.root / "empty")

    def engine(self, root):
        return LitePaperEngine(work_dir=root, market_store=self.market, external_kill_switch_path=root / "ks.jsonl")

    def backup(self, source, root):
        root.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(source)) as src, closing(sqlite3.connect(root / source.name)) as dest:
            src.backup(dest)

    def test_refresh_racing_reset_cannot_publish_old_config_or_miss_hard_stop(self):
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
                        marker = store.kv_get(DEMO_INSTALL_META_KV)
                    finally:
                        resume.set()
                    result = future.result()
                self.assertEqual(store.kv_get(DEMO_INSTALL_META_KV), marker)
                self.assertEqual(marker["config_rev"], engine.get_config_rev())
                self.assertTrue(result["risk"]["hard_latched"])
                self.assertFalse(_posted(sender))
                restored = root / "restore"
                self.backup(store.db_path, restored)
                self.assertEqual(limits(self.engine(restored).get_config()), STRICT)

    def test_paper_commit_failure_never_publishes_relaxation(self):
        eng = self.engine(self.root)
        demo = DemoExecutionStore(self.root)
        self.assertTrue(eng.reset_paper(preset_id="demo_first_1x")["ok"])
        with fail_commit(eng.db_path, 1) as hits:
            try:
                self.assertFalse(eng.apply_config({"preset_id": "aggressive"})["applied"])
            except sqlite3.OperationalError as exc:
                self.assertIn("injected", str(exc))
        self.assertEqual(hits, [1])
        self.assertEqual(limits(eng.get_config()), STRICT)
        self.backup(demo.db_path, self.root / "restored")
        self.assertEqual(limits(self.engine(self.root / "restored").get_config()), STRICT)

    def test_stale_preview_cannot_undo_a_newer_reset(self):
        eng = self.engine(self.root)
        DemoExecutionStore(self.root)
        self.assertTrue(eng.reset_paper(preset_id="aggressive")["ok"])
        preview = eng.preview_config({"rebalance_buffer_pct": "2"})
        self.assertTrue(eng.reset_paper(preset_id="demo_first_1x")["ok"])
        with patch.object(eng, "preview_config", return_value=preview):
            self.assertFalse(eng.apply_config({"rebalance_buffer_pct": "2"})["applied"])
        self.assertEqual(limits(eng.get_config()), STRICT)

    def test_stale_client_and_older_writer_cannot_publish(self):
        client, rt = _web(self.root, FakeOkxDemoSender(equity_usdt="10000"))
        eng = rt.ctx()["engine"]
        stage = client.post("/api/portfolio/config/preview", json={"patch": {"preset_id": "aggressive"}}).json()
        self.assertTrue(eng.reset_paper(preset_id="demo_first_1x")["ok"])
        stale = client.post("/api/portfolio/config/apply", json={
            "base_config_rev": stage["base_config_rev"], "patch": {"preset_id": "aggressive"},
        })
        self.assertEqual(stale.status_code, 409)
        marker = rt.demo_store.kv_get(DEMO_INSTALL_META_KV)
        rt.demo_store.kv_set(DEMO_INSTALL_META_KV, {**marker, "config_rev": marker["config_rev"] + 1})
        self.assertFalse(eng.reset_paper(preset_id="aggressive")["ok"])
        self.assertEqual(limits(eng.get_config()), STRICT)

    def test_prepared_tightening_survives_restart_and_unrelated_edits(self):
        eng = self.engine(self.root)
        demo = DemoExecutionStore(self.root)
        self.assertTrue(eng.reset_paper(preset_id="aggressive")["ok"])
        with fail_commit(eng.db_path, 1):
            with self.assertRaisesRegex(sqlite3.OperationalError, "injected"):
                eng.reset_paper(preset_id="demo_first_1x")
        eng = self.engine(self.root)
        self.assertEqual(limits(eng.get_config()), STRICT)
        self.assertTrue(eng.set_pause_new_entries(True)["ok"])
        self.assertEqual(limits(eng.get_config()), STRICT)
        self.assertEqual(limits(LitePortfolioConfig.from_v2_meta(demo.kv_get(DEMO_INSTALL_META_KV))), STRICT)

    def test_interleaved_writer_supersedes_unconfirmed_request(self):
        # 真正的兩個 Paper 寫入者。在第一筆收緊已落盤、尚未確認放寬時插入另一筆重設。
        eng = self.engine(self.root)
        other = self.engine(self.root)
        demo = DemoExecutionStore(self.root)
        eng.initialize_replica()
        original = sqlite3.connect
        ready, resume = threading.Event(), threading.Event()

        class Barrier(sqlite3.Connection):
            def commit(self):
                super().commit()
                if self.total_changes and not ready.is_set():
                    ready.set()
                    if not resume.wait(15):
                        raise TimeoutError

        def connect(path, *args, **kwargs):
            if str(path) == str(eng.db_path) and threading.current_thread() is not threading.main_thread():
                kwargs["factory"] = Barrier
            return original(path, *args, **kwargs)

        with ThreadPoolExecutor(1) as pool, patch.object(sqlite3, "connect", connect):
            first = pool.submit(eng.reset_paper, preset_id="aggressive")
            try:
                self.assertTrue(ready.wait(15))
                self.assertEqual(limits(other.get_config()), STRICT)
                self.assertTrue(other.reset_paper(preset_id="demo_first_1x")["ok"])
            finally:
                resume.set()
            self.assertFalse(first.result()["ok"])
        self.assertEqual(limits(eng.get_config()), STRICT)
        self.assertEqual(limits(LitePortfolioConfig.from_v2_meta(demo.kv_get(DEMO_INSTALL_META_KV))), STRICT)

    def test_shuffled_commit_faults_and_single_book_restart(self):
        # 每個種子都要打到兩方向、交叉門檻和所有提交前後，不靠隨機抽中。
        changes = [(STRICT, LOOSE), (LOOSE, STRICT), ((12, 30, 2), (20, 25, 1))]
        cases = [(a, b, book, n, after) for a, b in changes
                 for book, n in (("demo", 1), ("paper", 1), ("demo", 2), ("paper", 2))
                 for after in (False, True)]
        rng = random.Random(71545)
        rng.shuffle(cases)
        for index, (old, new, book, n, after) in enumerate(cases):
            with self.subTest(old=old, new=new, book=book, n=n, after=after):
                work = self.root / str(index)
                eng = self.engine(work)
                demo = DemoExecutionStore(work)

                def change(values):
                    return eng.apply_config(dict(zip(
                        ("disaster_daily_loss_pct", "hard_daily_loss_pct", "directional_multiplier"),
                        map(str, values), strict=True,
                    )))

                self.assertTrue(change(old)["applied"])
                fault = demo.db_path if book == "demo" else eng.db_path
                with fail_commit(fault, n, after=after) as hits:
                    try:
                        result = change(new)
                    except sqlite3.OperationalError as exc:
                        self.assertIn("injected", str(exc))
                        result = {"applied": False}
                self.assertIn(n, hits)
                guard = tuple(min(a, b) for a, b in zip(old, new, strict=True))
                # Demo 確認提交後才可採新值。最後一步只把已確認結果存成可獨立還原的 Paper。
                confirmed = n == 2 and (book == "paper" or after)
                self.assertEqual(result["applied"], confirmed)
                copies = ["paper", "demo", "both"]
                rng.shuffle(copies)
                for mode in copies:
                    dest = work / mode
                    if mode != "demo":
                        self.backup(eng.db_path, dest)
                    if mode != "paper":
                        self.backup(demo.db_path, dest)
                    got = limits(self.engine(dest).get_config())
                    if confirmed:
                        self.assertIn(got, (new, guard) if mode == "paper" else (new,))
                    elif n == 2 or (book == "paper" and after) or (mode != "paper" and (book == "paper" or after)):
                        self.assertEqual(got, guard)
                    else:
                        self.assertEqual(got, old)
                # 重新啟動或下一次明示更新，不得讓殘留的待確認版本搶回控制權。
                eng = self.engine(work)
                self.assertTrue(change(STRICT)["applied"])
                self.assertEqual(limits(eng.get_config()), STRICT)
                self.assertEqual(limits(LitePortfolioConfig.from_v2_meta(demo.kv_get(DEMO_INSTALL_META_KV))), STRICT)
                self.assertEqual(eng.get_config_rev(), demo.kv_get(DEMO_INSTALL_META_KV)["config_rev"])
                self.assertEqual(eng.get_config().effective_carry_spot_pct, Decimal("0"))
