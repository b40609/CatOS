"""獨立設定檔（lite_config.sqlite3）規則 A 方向提交、規則 B 遺失降級、真實子程序強殺與升級固定本金測試。

預期值只來自測試指令，不能從受測帳本讀回當答案。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import random
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch

from catos_lite.config import CONFIG_SCHEMA_VERSION, DEMO_INSTALL_META_KV, LitePortfolioConfig
from catos_lite.config_store import CONFIG_DB_NAME, PortfolioConfigStore
from catos_lite.demo_instances import INSTANCE_KV
from catos_lite.ledger import LitePaperEngine, MarketSeriesStore
from catos_lite.okx_demo_store import DemoExecutionStore
from catos_lite.portfolio_runtime import PortfolioRuntime
from tests.test_catos_lite_ab_r1_fixes import FakeOkxDemoSender, _posted, _web

STRICT = (D("10"), D("15"), D("1"))
LOOSE = (D("25"), D("35"), D("4"))
REPO = Path(__file__).resolve().parents[1]


def limits(cfg: LitePortfolioConfig) -> tuple[D, D, D]:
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


def _assert_paper_consistent(tc: unittest.TestCase, eng: LitePaperEngine) -> None:
    """檢查重啟後 Paper 的倉位、現金、原本金、損益與對帳內部一致。"""
    ov = eng.get_overview()
    tc.assertTrue(ov["reconcile"]["reconciled"], ov["reconcile"])
    init_cap = D(ov["account"]["initial_capital_usdt"])
    eq = D(ov["account"]["total_equity_usdt"])
    pnl = D(ov["account"]["total_pnl_usdt"])
    tc.assertEqual(pnl, round(eq - init_cap, 2))
    with eng._connect() as conn:
        stored_init = D(eng._kv_get(conn, "paper_initial_capital_usdt"))
        tc.assertEqual(round(stored_init, 2), init_cap)
        if int(eng._kv_get(conn, "step_count", 0)) == 0:
            tc.assertEqual(conn.execute("SELECT COUNT(*) FROM virtual_positions").fetchone()[0], 0)
            tc.assertEqual(pnl, D("0.00"))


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
    """只攔截指定暫存帳本確實有寫入的第 N 次提交。"""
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


def _run_crash_worker_main(argv: list[str]) -> None:
    """獨立子程序入口：在指定資料庫的第 N 次真實 commit 前／後立即呼叫 os._exit(87) 模擬強殺斷電。"""
    work_dir = Path(argv[0])
    op = argv[1]
    kill_when = argv[2]  # "before" or "after"
    kill_order = int(argv[3])  # 1-indexed across all tracked commits in _paper_and_config_tx

    mstore = MarketSeriesStore(work_dir / "no-market")
    eng = LitePaperEngine(work_dir=work_dir, market_store=mstore, external_kill_switch_path=work_dir / "ks.jsonl")
    tracked = {str(eng.db_path.resolve()), str(eng.config_store.db_path.resolve())}
    orig_connect = sqlite3.connect
    commit_seq = [0]

    class CrashConn(sqlite3.Connection):
        def commit(self):
            if self.in_transaction and self.total_changes:
                commit_seq[0] += 1
                if commit_seq[0] == kill_order and kill_when == "before":
                    os._exit(87)
                super().commit()
                if commit_seq[0] == kill_order and kill_when == "after":
                    os._exit(87)
                return
            super().commit()

    def patched_connect(path, *args, **kwargs):
        try:
            p = str(Path(str(path)).resolve())
        except Exception:
            p = str(path)
        if p in tracked and not str(path).startswith("file:"):
            kwargs["factory"] = CrashConn
        return orig_connect(path, *args, **kwargs)

    with patch.object(sqlite3, "connect", patched_connect):
        if op == "tighten":
            eng.apply_config({"disaster_daily_loss_pct": "10", "hard_daily_loss_pct": "15", "directional_multiplier": "1"})
        elif op == "relax":
            eng.apply_config({"disaster_daily_loss_pct": "25", "hard_daily_loss_pct": "35", "directional_multiplier": "4"})
        elif op == "mixed":
            eng.apply_config({"disaster_daily_loss_pct": "20", "hard_daily_loss_pct": "25", "directional_multiplier": "1"})
        elif op == "reset_relax":
            eng.reset_paper(total_capital_usdt=D("5000"), preset_id="aggressive")
        elif op == "reset_tighten":
            eng.reset_paper(total_capital_usdt=D("1500"), preset_id="demo_first_1x")
        elif op == "exit_tsmom":
            eng.exit_single_strategy("core_tsmom_1d")
        else:
            raise ValueError(f"unknown op: {op}")
    os._exit(0)


class ConfigCommitTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.market = MarketSeriesStore(self.root / "empty")

    def engine(self, root: Path) -> LitePaperEngine:
        return LitePaperEngine(work_dir=root, market_store=self.market, external_kill_switch_path=root / "ks.jsonl")

    def runtime(self, root: Path) -> PortfolioRuntime:
        return PortfolioRuntime(
            project_root=REPO,
            data_dir=self.root / "empty",
            work_dir=root,
            kill_switch_path=root / "ks.jsonl",
            lazy=True,
        )

    @staticmethod
    def monitor_hard_latched(rt: PortfolioRuntime, equity: str) -> bool:
        store = rt.demo_store
        view = {"equity_usdt": equity, "equity_usdt_exact": equity, "marks": {}, "positions": []}
        with rt.exec_section("account_refresh", wait=2.0):
            ok = rt._write_account(store, view, store.account_rev())
        if not ok:
            raise AssertionError("monitor write rejected unexpectedly")
        return bool(view["risk"]["hard_latched"])

    def backup(self, source: Path, root: Path) -> None:
        root.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(source)) as src, closing(sqlite3.connect(root / source.name)) as dest:
            src.backup(dest)

    def _spawn_crash(self, work_dir: Path, op: str, kill_when: str, kill_order: int) -> int:
        env = {
            **os.environ,
            "PYTHONPATH": str(REPO),
            "HOME": str(self.root),
            "USERPROFILE": str(self.root),
            "TEMP": str(self.root),
            "TMP": str(self.root),
        }
        proc = subprocess.run(
            [sys.executable, "-B", str(Path(__file__).resolve()), "--crash-worker", str(work_dir), op, kill_when, str(kill_order)],
            cwd=str(REPO),
            env=env,
            capture_output=True,
            text=True,
            timeout=45,
        )
        self.assertIn(proc.returncode, (0, 87), f"unexpected exit {proc.returncode}: {proc.stderr}")
        return proc.returncode

    def test_real_subprocess_crash_at_every_commit_point_never_widens_and_keeps_ledger_consistent(self):
        """R6 核心：真實子程序 os._exit(87) 於每個提交點強殺並重啟，涵蓋收緊、放寬、混合、重設與單策略平倉。"""
        scenarios = [
            # (op, start_cfg_patch, end_limits, step_days, commit_count)
            ("tighten", {"disaster_daily_loss_pct": "25", "hard_daily_loss_pct": "35", "directional_multiplier": "4"}, STRICT, 3, 2),
            ("relax", {"disaster_daily_loss_pct": "10", "hard_daily_loss_pct": "15", "directional_multiplier": "1"}, LOOSE, 3, 2),
            ("mixed", {"disaster_daily_loss_pct": "12", "hard_daily_loss_pct": "30", "directional_multiplier": "2"}, (D("20"), D("25"), D("1")), 3, 3),
            ("reset_relax", {"disaster_daily_loss_pct": "10", "hard_daily_loss_pct": "15", "directional_multiplier": "1"}, LOOSE, 3, 2),
            ("reset_tighten", {"preset_id": "aggressive"}, STRICT, 3, 2),
            ("exit_tsmom", {"disaster_daily_loss_pct": "10", "hard_daily_loss_pct": "15", "directional_multiplier": "1"}, STRICT, 3, 2),
        ]
        for op, start_patch, end_lim, step_days, n_commits in scenarios:
            if "preset_id" in start_patch:
                p_cfg = LitePortfolioConfig.from_preset(start_patch["preset_id"])
                start_lim = limits(p_cfg)
            else:
                start_lim = (D(start_patch["disaster_daily_loss_pct"]), D(start_patch["hard_daily_loss_pct"]), D(start_patch["directional_multiplier"]))
            strict_bound = tuple(min(a, b) for a, b in zip(start_lim, end_lim, strict=True))
            # 涵蓋每一個提交點（before 1, after 1, ..., after n_commits）
            kill_points = [("before", 1)] + [("after", k) for k in range(1, n_commits + 1)]
            for kill_when, kill_order in kill_points:
                with self.subTest(op=op, kill_when=kill_when, kill_order=kill_order):
                    wdir = self.root / f"crash_{op}_{kill_when}_{kill_order}"
                    rt = self.runtime(wdir)
                    eng = rt.ctx()["engine"]
                    self.assertTrue(eng.apply_config(start_patch)["applied"])
                    self.assertTrue(eng.step_rebalance(advance_days=step_days)["ok"])
                    self.assertFalse(self.monitor_hard_latched(rt, "10000"))

                    rc = self._spawn_crash(wdir, op, kill_when, kill_order)
                    self.assertEqual(rc, 87, f"expected hard kill at {op} {kill_when}#{kill_order}")

                    # 獨立冷重啟檢查
                    rt2 = self.runtime(wdir)
                    eng2 = rt2.ctx()["engine"]
                    got = limits(rt2.config())
                    _assert_paper_consistent(self, eng2)

                    is_final = (kill_when == "after" and kill_order == n_commits)
                    if is_final:
                        self.assertEqual(got, end_lim)
                    elif kill_when == "before" and kill_order == 1:
                        # 尚未提交任何一筆：必須維持起始原值
                        self.assertEqual(got, start_lim)
                    else:
                        # 跨提交點中斷（核心不變量）：絕不寬於中斷前後兩組之中較嚴的那組！
                        for g_val, b_val in zip(got, strict_bound, strict=True):
                            self.assertLessEqual(g_val, b_val, f"{op}@{kill_when}#{kill_order}: {got} widened past {strict_bound}")

                    # 特別檢查 R6 #1：reset_relax / relax 在最終 commit 前中斷時，Demo 8500 (-15%) 必仍觸發硬鎖！
                    if op in ("reset_relax", "relax") and not is_final:
                        self.assertTrue(self.monitor_hard_latched(rt2, "8500"))
                    # 特別檢查單策略退出：未完成最終 commit 前不變寬且帳務一致；完成後策略歸零且停用
                    if op == "exit_tsmom" and is_final:
                        self.assertFalse(eng2.get_config().strategy_enabled["core_tsmom_1d"])
                        with eng2._connect() as conn:
                            rem = conn.execute(
                                "SELECT COUNT(*) FROM virtual_positions WHERE strategy_id='core_tsmom_1d' AND qty != '0'"
                            ).fetchone()[0]
                        self.assertEqual(rem, 0)

    def test_rule_b_restore_matrix_corrupt_zero_missing_and_first_upgrade(self):
        """規則 B 完整矩陣：已搬移後只留 Paper / 只留 Demo / 缺設定 / 0-byte / 損毀均啟用最嚴保護＋警告；首次升級保留原值。"""
        # 1) 全新安裝（已有搬移標記）並重設為 5000 U + Demo 基準 10000
        src = self.root / "rb_fresh"
        rt = self.runtime(src)
        eng = rt.ctx()["engine"]
        self.assertTrue(eng.reset_paper(total_capital_usdt=D("5000"))["ok"])
        self.assertFalse(self.monitor_hard_latched(rt, "10000"))

        for case_name, files, bad_bytes, expect_warn in (
            ("only_paper", ("lite_paper.sqlite3",), None, True),
            ("only_demo", ("lite_demo.sqlite3",), None, True),
            ("only_config", (CONFIG_DB_NAME,), None, False),
            ("missing_config", ("lite_paper.sqlite3", "lite_demo.sqlite3"), None, True),
            ("zero_byte_config", ("lite_paper.sqlite3", "lite_demo.sqlite3"), b"", True),
            ("corrupt_config", ("lite_paper.sqlite3", "lite_demo.sqlite3"), b"not sqlite data" * 30, True),
            ("all_missing_empty_dir", (), None, False),
        ):
            with self.subTest(restore_case=case_name):
                dst = self.root / f"rb_{case_name}"
                dst.mkdir(parents=True, exist_ok=True)
                for name in files:
                    self.backup(src / name, dst)
                if bad_bytes is not None:
                    (dst / CONFIG_DB_NAME).write_bytes(bad_bytes)

                rt_c = self.runtime(dst)
                cfg_c = rt_c.config()
                eng_c = rt_c.ctx()["engine"]
                _assert_paper_consistent(self, eng_c)
                self.assertLessEqual(cfg_c.disaster_daily_loss_pct, D("10.0"))
                self.assertLessEqual(cfg_c.hard_daily_loss_pct, D("15.0"))
                self.assertLessEqual(cfg_c.directional_multiplier, D("1.00"))
                self.assertFalse(cfg_c.carry_effective_enabled)
                self.assertEqual(cfg_c.carry_spot_pct, D("0"))
                self.assertEqual(bool(rt_c.config_store.recovery_warning), expect_warn)
                if expect_warn:
                    self.assertTrue(eng_c.get_overview()["account"]["config_recovery_warning"])
                if bad_bytes and len(bad_bytes) > 0:
                    # 原損毀檔必須完整保留不覆蓋
                    self.assertEqual((dst / CONFIG_DB_NAME).read_bytes(), bad_bytes)
                if "lite_demo.sqlite3" in files:
                    self.assertTrue(self.monitor_hard_latched(rt_c, "8500"))

        # 2) 舊版 22/33 首次升級必須完整保留 22/33；升級收緊後若遺失設定檔，改取 min(舊 22/33, 10/15) = 10/15（絕不復活 22/33！）
        upg = self.root / "rb_upgrade_22_33"
        _write_legacy_paper_db(upg, {**LitePortfolioConfig.legacy_defaults().to_dict(), "disaster_daily_loss_pct": "22", "hard_daily_loss_pct": "33"})
        DemoExecutionStore(upg).kv_set(INSTANCE_KV, {"core_tsmom_1d": {"state": "running", "alloc_pct": "31", "multiplier": "2.0"}})
        rt_u = self.runtime(upg)
        self.assertEqual((rt_u.config().disaster_daily_loss_pct, rt_u.config().hard_daily_loss_pct), (D("22"), D("33")))
        self.assertTrue(rt_u.config().carry_effective_enabled)
        self.assertIsNone(rt_u.config_store.recovery_warning)
        self.assertTrue(
            rt_u.ctx()["engine"].apply_config(
                {"disaster_daily_loss_pct": "10", "hard_daily_loss_pct": "15", "directional_multiplier": "1", "strategy_enabled": {"carry_3_spot_swap": False}}
            )["applied"]
        )
        self.assertFalse(self.monitor_hard_latched(rt_u, "10000"))

        upg_lost = self.root / "rb_upgrade_lost_config"
        self.backup(upg / "lite_paper.sqlite3", upg_lost)
        self.backup(upg / "lite_demo.sqlite3", upg_lost)
        rt_ul = self.runtime(upg_lost)
        self.assertEqual(limits(rt_ul.config()), STRICT)
        self.assertFalse(rt_ul.config().carry_effective_enabled)
        self.assertTrue(rt_ul.config_store.recovery_warning)
        self.assertTrue(self.monitor_hard_latched(rt_ul, "8500"))

        # 3) 舊版比預設更嚴（0.5x, 槓桿 2x）升級後遺失設定檔 -> 取舊值與預設較嚴者（保留 0.5x 與 2x 槓桿！）
        strict_old = self.root / "rb_strict_old"
        _write_legacy_paper_db(
            strict_old,
            {
                **LitePortfolioConfig().to_dict(),
                "disaster_daily_loss_pct": "10",
                "hard_daily_loss_pct": "15",
                "directional_multiplier": "0.50",
                "contract_leverage": "2",
                "carry_spot_pct": "10",
                "strategy_enabled": {
                    "carry_3_spot_swap": True,
                    "core_tsmom_1d": True,
                    "donchian_ens_9": True,
                    "xsmom_14d_stagger7": True,
                },
            },
        )
        rt_so = self.runtime(strict_old)
        rt_so.ctx()
        so_lost = self.root / "rb_strict_old_lost"
        self.backup(strict_old / "lite_paper.sqlite3", so_lost)
        rt_sol = self.runtime(so_lost)
        c_sol = rt_sol.config()
        self.assertEqual((c_sol.disaster_daily_loss_pct, c_sol.hard_daily_loss_pct), (D("10"), D("15")))
        self.assertEqual(c_sol.directional_multiplier, D("0.50"))
        self.assertEqual(c_sol.contract_leverage, D("2"))
        self.assertFalse(c_sol.carry_effective_enabled)
        self.assertTrue(rt_sol.config_store.recovery_warning)

    def test_upgrade_legacy_paper_fixes_initial_capital_against_fake_pnl(self):
        """R6 #3（upgrade6）：舊 Paper 帳本無 paper_initial_capital_usdt，升級後改設定本金為 5000 絕不產生 -4000 假損益。"""
        wdir = self.root / "r6_upgrade_pnl"
        eng = self.engine(wdir)
        self.assertTrue(eng.step_rebalance(advance_days=3)["ok"])
        before_ov = eng.get_overview()["account"]
        # 模擬升級前舊帳本：刪掉 paper_initial_capital_usdt、搬移標記與 lite_config.sqlite3，並補寫舊 kv_state["config"]
        old_cfg = eng.get_config().to_dict()
        with eng._connect() as conn:
            conn.execute("DELETE FROM kv_state WHERE k IN ('paper_initial_capital_usdt', 'config_store_migrated_v1')")
            eng._kv_set(conn, "config", old_cfg)
        for p in wdir.glob("lite_config.sqlite3*"):
            p.unlink()

        # 以新版重新開啟並把設定本金改為 5000
        eng_upg = self.engine(wdir)
        self.assertTrue(eng_upg.apply_config({"total_capital_usdt": "5000"})["applied"])
        after_ov = eng_upg.get_overview()["account"]
        self.assertEqual(after_ov["initial_capital_usdt"], before_ov["initial_capital_usdt"])
        self.assertEqual(after_ov["total_equity_usdt"], before_ov["total_equity_usdt"])
        self.assertEqual(after_ov["total_pnl_usdt"], before_ov["total_pnl_usdt"])
        self.assertEqual(after_ov["total_pnl_pct"], before_ov["total_pnl_pct"])
        # 冷重啟後仍維持原損益
        reopen_ov = self.engine(wdir).get_overview()["account"]
        self.assertEqual(reopen_ov["initial_capital_usdt"], before_ov["initial_capital_usdt"])
        self.assertEqual(reopen_ov["total_pnl_usdt"], before_ov["total_pnl_usdt"])

    def test_paper_commit_pause_autoabort_and_lock_never_widen_or_misreport(self):
        """R6 race6：暫停在 Paper commit 前帳戶刷新必仍硬鎖；autoabort（先 rollback 再拋錯）與鎖逾時均回失敗且不放寬。"""
        for fault in ("fail", "autoabort", "lock"):
            with self.subTest(fault=fault):
                wdir = self.root / f"race6_{fault}"
                rt = self.runtime(wdir)
                eng = rt.ctx()["engine"]
                self.assertTrue(eng.step_rebalance(advance_days=3)["ok"])
                self.assertFalse(self.monitor_hard_latched(rt, "10000"))
                before = _paper_snapshot(eng)

                orig_connect = sqlite3.connect
                ready, resume = threading.Event(), threading.Event()

                class FailPaper(sqlite3.Connection):
                    def commit(self):
                        if self.in_transaction and self.total_changes:
                            ready.set()
                            assert resume.wait(12)
                            if fault == "autoabort":
                                self.rollback()
                            raise sqlite3.OperationalError("injected commit failure")
                        super().commit()

                def inject(path, *a, **kw):
                    if str(path) == str(eng.db_path) and threading.current_thread() != threading.main_thread():
                        kw["factory"] = FailPaper
                    return orig_connect(path, *a, **kw)

                with ThreadPoolExecutor(1) as pool, patch.object(sqlite3, "connect", inject):
                    fut = pool.submit(eng.reset_paper, D("5000"), "aggressive")
                    self.assertTrue(ready.wait(15))
                    try:
                        # 放寬還沒提交到 ConfigStore，暫停期間監控讀到 10%/15%，8500 必須立刻硬鎖！
                        self.assertEqual(limits(rt.config()), STRICT)
                        self.assertTrue(self.monitor_hard_latched(rt, "8500"))
                    finally:
                        resume.set()
                        res = fut.result()

                self.assertFalse(res["ok"])
                self.assertEqual(_paper_snapshot(eng), before)
                self.assertEqual(limits(rt.config()), STRICT)
                self.assertEqual(limits(self.engine(wdir).get_config()), STRICT)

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
                restored = root / "restore"
                self.backup(engine.config_store.db_path, restored)
                self.backup(store.db_path, restored)
                self.assertEqual(limits(self.engine(restored).get_config()), STRICT)

    def test_failed_save_preserves_positions_locks_cash_and_pnl(self):
        """R5 B1 全部 5 案例：存檔失敗時，倉位、停損鎖、全平鎖、現金、損益全不變，且停損絕不變寬。"""
        for fault_mode in ("config_lock", "paper_commit_fail"):
            with self.subTest(fault_mode=fault_mode):
                # (a) reset_paper(5000, aggressive) 於已持倉時存檔失敗
                d_a = self.root / f"b1a_{fault_mode}"
                d_a.mkdir()
                c_a, rt_a = _web(d_a, FakeOkxDemoSender(equity_usdt="10000"))
                eng_a = rt_a.ctx()["engine"]
                self.assertTrue(eng_a.step_rebalance(advance_days=3)["ok"])
                before_a = _paper_snapshot(eng_a)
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

                # (b) apply_config(5000, aggressive) 於 step 0 存檔失敗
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

                # (c) set_pause_new_entries(False) 於 disaster_latched=True 存檔失敗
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
                self.assertEqual(_paper_snapshot(eng_c), before_c)

                # (d) reset_paper(5000, aggressive) 於 killed=True 存檔失敗
                d_d = self.root / f"b1d_kill_{fault_mode}"
                d_d.mkdir()
                c_d, rt_d = _web(d_d, FakeOkxDemoSender(equity_usdt="10000"))
                eng_d = rt_d.ctx()["engine"]
                self.assertTrue(eng_d.step_rebalance(advance_days=2)["ok"])
                self.assertTrue(eng_d.emergency_flatten_all(reason="test_kill")["ok"])
                before_d = _paper_snapshot(eng_d)
                if fault_mode == "config_lock":
                    with hold_write_lock(eng_d.config_store.db_path), patch.object(PortfolioConfigStore, "_WRITE_TIMEOUT_S", 0.1):
                        resp_d = c_d.post("/api/portfolio/paper/reset", json={"total_capital_usdt": "5000", "preset_id": "aggressive"})
                else:
                    with fail_commit(eng_d.db_path, 1) as hits_d:
                        resp_d = c_d.post("/api/portfolio/paper/reset", json={"total_capital_usdt": "5000", "preset_id": "aggressive"})
                    self.assertEqual(hits_d, [1])
                self.assertEqual(resp_d.status_code, 503)
                self.assertEqual(_paper_snapshot(eng_d), before_d)

                # (e) exit_single_strategy("core_tsmom_1d")（純收緊）：
                #     config_lock 失敗時全不變；paper_commit_fail 時 Paper 倉位/委託/成交/現金/損益全不變，設定停在較嚴（該策略停用）。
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
                for key in ("vpos", "epos", "orders", "fills", "eq_rows", "kv", "account"):
                    self.assertEqual(after_e[key], before_e[key])
                if fault_mode == "config_lock":
                    self.assertTrue(eng_e.get_config().strategy_enabled["core_tsmom_1d"])
                else:
                    self.assertFalse(eng_e.get_config().strategy_enabled["core_tsmom_1d"])

    def test_concurrent_writers_never_clear_positions_or_corrupt_pnl(self):
        """R5 B1-e：零故障並發寫入者，以及設定檔遭外部搶先推進時，均不得清空倉位或產生假損益。"""
        w1 = self.root / "conc_two_engines"
        eng1 = self.engine(w1)
        eng2 = self.engine(w1)
        self.assertTrue(eng1.step_rebalance(advance_days=3)["ok"])
        with ThreadPoolExecutor(2) as pool:
            f1 = pool.submit(eng1.reset_paper, total_capital_usdt=D("5000"), preset_id="aggressive")
            f2 = pool.submit(eng2.set_pause_new_entries, True)
            r1, r2 = f1.result(), f2.result()
        self.assertTrue(r1["ok"] and r2["ok"])
        self.assertTrue(eng1.get_config().pause_new_entries)
        ov = eng1.get_overview()
        self.assertEqual(ov["account"]["initial_capital_usdt"], "5000.00")
        self.assertEqual(ov["account"]["total_equity_usdt"], "5000.00")
        self.assertEqual(ov["account"]["total_pnl_usdt"], "0.00")
        self.assertEqual(ov["account"]["total_pnl_pct"], "0.00")

        # 外部搶先推進 config_rev -> reset_paper 失敗回 stale_config 且 Paper 13 倉與現金/損益原封不動
        w2 = self.root / "conc_stale_config"
        eng3 = self.engine(w2)
        self.assertTrue(eng3.step_rebalance(advance_days=3)["ok"])
        before = _paper_snapshot(eng3)
        orig_open = eng3.config_store.open_write_tx

        @contextlib.contextmanager
        def race_external_write(new_cfg, *, expected_rev=None, require_valid=True):
            other = LitePortfolioConfig.apply_patch({"pause_new_entries": True}, base=eng3.config_store.get_config())
            with orig_open(other, expected_rev=expected_rev, require_valid=False) as commit_other:
                commit_other()
            with orig_open(new_cfg, expected_rev=expected_rev, require_valid=require_valid) as commit_me:
                yield commit_me

        with patch.object(eng3.config_store, "open_write_tx", side_effect=race_external_write):
            res = eng3.reset_paper(total_capital_usdt=D("5000"), preset_id="aggressive")
        self.assertFalse(res["ok"])
        self.assertEqual(res["reason"], "stale_config")
        after = _paper_snapshot(eng3)
        for key in ("vpos", "orders", "fills", "kv"):
            self.assertEqual(after[key], before[key])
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

        d_deleted = self.root / "pr23_deleted_paper"
        d_deleted.mkdir()
        self.backup(rt.config_store.db_path, d_deleted / "work")
        self.backup(rt.demo_store.db_path, d_deleted / "work")
        _c2, rt2 = _web(d_deleted, sender)
        self.assertEqual(limits(rt2.config()), STRICT)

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
        self.assertEqual(_sha256(p_db), p_hash_before)
        self.assertEqual(_sha256(demo.db_path), d_hash_before)
        eng1 = self.engine(d1)
        self.assertTrue(eng1.apply_config({"preset_id": "aggressive"})["applied"])
        self.assertEqual(limits(eng1.get_config()), LOOSE)

        d2 = self.root / "mig_cross_stricter"
        p_cfg = {**LitePortfolioConfig().to_dict(), "disaster_daily_loss_pct": "12", "hard_daily_loss_pct": "30", "directional_multiplier": "2"}
        d_cfg = {**LitePortfolioConfig().to_dict(), "disaster_daily_loss_pct": "20", "hard_daily_loss_pct": "25", "directional_multiplier": "1"}
        _write_legacy_paper_db(d2, p_cfg, schema_version=2, config_rev=3)
        DemoExecutionStore(d2).kv_set(
            DEMO_INSTALL_META_KV,
            {"schema_version": CONFIG_SCHEMA_VERSION, "config_rev": 3, "effective_config": d_cfg},
        )
        self.assertEqual(limits(PortfolioConfigStore(d2).get_config()), (D("12"), D("25"), D("1")))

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
        final_view = rt.refresh_account()
        self.assertTrue(final_view["risk"]["hard_latched"])

    def test_shuffled_commit_faults_and_restart_never_widen_or_corrupt(self):
        """亂序加故障注入：雙方向、交叉門檻、兩檔提交失敗，絕不變寬且 Paper 狀態始終一致。"""
        changes = [(STRICT, LOOSE), (LOOSE, STRICT), ((D("12"), D("30"), D("2")), (D("20"), D("25"), D("1")))]
        cases = [(a, b, target) for a, b in changes for target in ("config", "paper")]
        rng = random.Random(71545)
        rng.shuffle(cases)
        for index, (old, new, target) in enumerate(cases):
            with self.subTest(old=old, new=new, target=target):
                work = self.root / f"shuf_{index}"
                rt = self.runtime(work)
                eng = rt.ctx()["engine"]

                def change(values):
                    return eng.apply_config(dict(zip(
                        ("disaster_daily_loss_pct", "hard_daily_loss_pct", "directional_multiplier"),
                        map(str, values), strict=True,
                    )))

                self.assertTrue(change(old)["applied"])
                strict_bound = tuple(min(a, b) for a, b in zip(old, new, strict=True))
                fault_db = eng.config_store.db_path if target == "config" else eng.db_path
                with fail_commit(fault_db, 1, after=False) as hits:
                    result = change(new)
                self.assertIn(1, hits)
                self.assertFalse(result["applied"])
                got = limits(eng.get_config())
                _assert_paper_consistent(self, eng)
                # 任一方向提交失敗，結果只能是原值 old 或更嚴格的 strict_bound，絕不能放寬超過任一項！
                for g_val, o_val, b_val in zip(got, old, strict_bound, strict=True):
                    self.assertLessEqual(g_val, max(o_val, b_val))
                    if o_val <= b_val:
                        self.assertLessEqual(g_val, b_val)

                # 無論保留 config、只留 Paper、只留 Demo 或全部重開，皆不變寬於當下 got 與 10/15
                for mode in ("all", "only_config", "only_paper", "only_demo"):
                    dest = work / mode
                    if mode in ("all", "only_config"):
                        self.backup(eng.config_store.db_path, dest)
                    if mode in ("all", "only_paper"):
                        self.backup(eng.db_path, dest)
                    if mode in ("all", "only_demo"):
                        self.backup(rt.demo_store.db_path, dest)
                    reopened = self.engine(dest)
                    _assert_paper_consistent(self, reopened)
                    r_lim = limits(reopened.get_config())
                    if mode in ("all", "only_config"):
                        self.assertEqual(r_lim, got)
                    else:
                        # 規則 B：遺失設定檔只可能更嚴（<= 10%/15%, 1x）
                        self.assertLessEqual(r_lim[0], D("10"))
                        self.assertLessEqual(r_lim[1], D("15"))
                        self.assertLessEqual(r_lim[2], D("1"))

                eng = self.engine(work)
                self.assertTrue(change(STRICT)["applied"])
                self.assertEqual(limits(eng.get_config()), STRICT)
                self.assertEqual(eng.get_config().effective_carry_spot_pct, D("0"))


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "--crash-worker":
        _run_crash_worker_main(sys.argv[2:])
    else:
        unittest.main()
