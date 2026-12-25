"""Regression tests for PR #23 (R1-R4): single lite_paper.sqlite3, newcomer gate, fail-closed lock, and outage exits.

Covers:
1. Newcomer with no real archive: Paper creates NO lite_paper.sqlite3, refuses stepping, shows no synthetic PnL;
   after populating real archive, single lite_paper.sqlite3 is created and keeps strict 10%/15%/5000 across
   temporary archive outage and recovery without file splitting.
2. Unreadable / corrupt existing lite_paper.sqlite3 fails closed like main (never silently creates a loose 20%/30%
   book or alters the original file).
3. R4 P1-1: Real Windows exclusive file lock on lite_paper.sqlite3 fails closed on cold start like main (never opens
   a blank 30% book); unlocking restores exact 10%/15% and all open positions.
4. R4 P1-2: Two concurrent subprocesses starting in the same empty work_dir share the single lite_paper.sqlite3 with
   zero split `_1` files and preserve the 10%/15%/5000 configuration.
5. R4 P1-3 & P1-4: During market archive outage (broken funding CSV), new exposure is blocked (422 / 400), while
   stop-keep, stop-flatten (clearing exited strategy shares while freezing running peers with zero new exposure),
   hard daily-loss latching (15%), and manual/emergency demo flatten all succeed—even if lite_paper.sqlite3 is
   transiently locked while the service is running.
6. R3 #1/#2/#3: SQLite commit failure rolls back cleanly (never HTTP 200), positioned hard-kills (os._exit(137))
   at reset_paper / apply_config / step_rebalance roll back with zero phantom loss, and Demo reads config directly
   from the single Paper book without a duplicate config key in lite_demo.sqlite3.
"""

from __future__ import annotations

import ctypes
import json
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from catos_lite.api import mount_portfolio_routes
from catos_lite.ledger import DAY_MS, LitePaperEngine, MarketSeriesStore
from catos_lite.strategies import ALL_10_SWAPS, CARRY_3_COINS
from tests.test_catos_lite_cut2 import FakeOkxDemoSender

REPO = Path(__file__).resolve().parents[1]
D = Decimal
TODAY = int(datetime.now(UTC).timestamp()) // 86400 * DAY_MS
SPOTS = [f"{c}-USDT" for c in CARRY_3_COINS]
ALL_13 = [*SPOTS, *ALL_10_SWAPS]


def _write_archive(root: Path, symbols: list[str] | None = None, *, days: int = 410, end: int = TODAY) -> None:
    start = end - days * DAY_MS
    step_4h = DAY_MS // 6
    step_8h = DAY_MS // 3
    for s_idx, sym in enumerate(symbols or ALL_13):
        dest = root / sym
        dest.mkdir(parents=True, exist_ok=True)
        rows = ["open_time_ms,open,high,low,close"]
        px = 100.0 + s_idx * 5.0
        for i in range(days):
            day = start + i * DAY_MS
            daily_mult = 1.003 if i > days - 80 else 1.0005
            per_bar = 1.0 + (daily_mult - 1.0) / 6.0
            for h in range(6):
                o = px
                c = px * per_bar
                rows.append(f"{day + h * step_4h},{o:.4f},{c * 1.002:.4f},{o * 0.998:.4f},{c:.4f}")
                px = c
        (dest / "candles_4h.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
        if sym.endswith("-SWAP"):
            fees = "funding_time_ms,funding_rate,source\n" + "".join(
                f"{ts},0.0001,monthly_zip\n" for ts in range(start, end, step_8h)
            )
            (dest / "funding_full.csv").write_text(fees, encoding="utf-8")


@contextmanager
def _exclusive_file_lock(path: Path):
    """Hold a true OS-level exclusive lock on ``path`` (shareMode=0 on Windows; fcntl on POSIX)."""
    if sys.platform == "win32":
        GENERIC_READ = 0x80000000
        GENERIC_WRITE = 0x40000000
        OPEN_EXISTING = 3
        FILE_ATTRIBUTE_NORMAL = 0x80
        INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateFileW.restype = ctypes.c_void_p
        handle = kernel32.CreateFileW(
            str(path),
            GENERIC_READ | GENERIC_WRITE,
            0,  # dwShareMode=0 -> exclusive lock
            None,
            OPEN_EXISTING,
            FILE_ATTRIBUTE_NORMAL,
            None,
        )
        if not handle or handle == INVALID_HANDLE_VALUE:
            raise OSError(f"CreateFileW exclusive lock failed for {path}")
        try:
            yield
        finally:
            kernel32.CloseHandle(ctypes.c_void_p(handle))
    else:
        import fcntl

        with path.open("r+b") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                yield
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


class PortfolioConfigPersistenceTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root / "archive"
        self.work = self.root / "work"
        self.cred = self.root / "cred.json"
        self.cred.write_text(
            json.dumps({"api_key": "K1", "secret": "S1", "passphrase": "P1"}),
            encoding="utf-8",
        )

    def _client(
        self, *, data: Path | None = None, work: Path | None = None, sender=None, mode: str = "off"
    ) -> TestClient:
        app = FastAPI()
        mount_portfolio_routes(
            app,
            project_root=REPO,
            data_dir=data or self.data,
            work_dir=work or self.work,
            dist_dir=self.root / "no-dist",
            external_kill_switch_path=self.root / "ks.jsonl",
            demo_credentials_path=self.cred,
            main_bot_accounts_dir=self.root / "main-accounts",
            demo_sender=sender or FakeOkxDemoSender(equity_usdt="10000"),
            lazy=True,
            scheduler_mode=mode,
        )
        return TestClient(app, base_url="http://127.0.0.1:18977")

    def _assert_strict_settings(self, client: TestClient) -> None:
        cfg = client.app.state.portfolio_runtime.config()
        self.assertEqual(cfg.disaster_daily_loss_pct, D("10.0"))
        self.assertEqual(cfg.hard_daily_loss_pct, D("15.0"))
        self.assertEqual(cfg.total_capital_usdt, D("5000"))
        self.assertEqual(cfg.alt_short_4h_stop_pct, D("8.0"))
        self.assertEqual(cfg.directional_multiplier, D("1.50"))
        self.assertEqual(cfg.carry_spot_pct, D("0"))
        self.assertFalse(cfg.strategy_enabled["carry_3_spot_swap"])

        inst = client.get("/api/portfolio/instances").json()
        self.assertEqual(D(inst["disaster_daily_loss_pct"]), D("10"))
        self.assertEqual(D(inst["hard_daily_loss_pct"]), D("15"))
        self.assertEqual(D(inst["alt_short_4h_stop_pct"]), D("8"))

        ov = client.get("/api/portfolio/overview").json()
        self.assertEqual(D(ov["account"]["disaster_daily_loss_pct"]), D("10"))
        self.assertEqual(D(ov["account"]["initial_capital_usdt"]), D("5000"))
        self.assertEqual(D(ov["account"]["directional_multiplier"]), D("1.5"))

    def test_newcomer_missing_archive_creates_no_book_then_real_archive_keeps_strict_config_across_outage(self):
        # 1. Newcomer with no archive -> NO lite_paper.sqlite3 created, no synthetic PnL, stepping blocked.
        client = self._client()
        self.assertEqual(client.get("/api/portfolio/health").json()["data_source"], "synthetic_fallback")
        ov_new = client.get("/api/portfolio/overview").json()
        self.assertTrue(ov_new["needs_market_data"])
        self.assertFalse(ov_new["can_step_forward"])
        self.assertEqual(ov_new["equity_curve"], [])
        self.assertIn("fetch_okx_multi_research.py", ov_new["market_incomplete_notice"])
        self.assertFalse(list(self.work.glob("lite_paper*.sqlite3")), "must not create any Paper book without real archive")
        self.assertEqual(client.post("/api/portfolio/paper/step", json={"advance_days": 1}).status_code, 409)
        self.assertEqual(client.post("/api/portfolio/config/apply", json={"patch": {"total_capital_usdt": "5000"}}).status_code, 422)
        self.assertFalse(list(self.work.glob("lite_paper*.sqlite3")))

        # 2. Populate complete archive -> single lite_paper.sqlite3 is created on reload.
        _write_archive(self.data, end=TODAY)
        self.assertEqual(client.get("/api/portfolio/health").json()["data_source"], "okx_local_archive")
        book_path = self.work / "lite_paper.sqlite3"
        self.assertEqual(client.app.state.engine.db_path, book_path)
        self.assertEqual(list(self.work.glob("lite_paper*.sqlite3")), [book_path])

        # 3. Tighten risk config to 10%/15%/5000 + open real Paper positions.
        apply_res = client.post(
            "/api/portfolio/config/apply",
            json={
                "patch": {
                    "disaster_daily_loss_pct": "10.0",
                    "hard_daily_loss_pct": "15.0",
                    "total_capital_usdt": "5000",
                    "alt_short_4h_stop_pct": "8.0",
                    "directional_multiplier": "1.50",
                    "carry_spot_pct": "0",
                    "strategy_enabled": {"carry_3_spot_swap": False},
                }
            },
        )
        self.assertEqual(apply_res.status_code, 200, apply_res.text)
        self.assertTrue(apply_res.json()["applied"], apply_res.text)
        step1 = client.post("/api/portfolio/paper/step", json={"advance_days": 1})
        self.assertEqual(step1.status_code, 200, step1.text)
        ov_before_outage = client.get("/api/portfolio/overview").json()
        open_legs_before = sum(s["open_legs"] for s in ov_before_outage["strategies"])
        self.assertGreater(open_legs_before, 0)
        self._assert_strict_settings(client)

        # 4. Temporary incomplete archive -> stays on SAME single lite_paper.sqlite3, preserves 10%/15%/5000.
        btc_funding = self.data / "BTC-USDT-SWAP" / "funding_full.csv"
        saved_funding = btc_funding.read_text(encoding="utf-8")
        btc_funding.write_text("funding_time_ms,funding_rate,source\n", encoding="utf-8")

        self.assertEqual(client.get("/api/portfolio/health").json()["data_source"], "synthetic_fallback")
        self.assertEqual(client.app.state.engine.db_path, book_path)
        self.assertEqual(list(self.work.glob("lite_paper*.sqlite3")), [book_path])
        self._assert_strict_settings(client)

        ov_outage = client.get("/api/portfolio/overview").json()
        self.assertFalse(ov_outage["needs_market_data"])
        self.assertTrue(ov_outage["market_incomplete"])
        self.assertIn("fetch_okx_multi_research.py", ov_outage["market_incomplete_notice"])
        self.assertFalse(ov_outage["can_step_forward"])
        self.assertEqual(ov_outage["run_state"], "paused")
        self.assertEqual(sum(s["open_legs"] for s in ov_outage["strategies"]), open_legs_before)

        # New exposure / stepping / resetting blocked, while pause/cancel remain allowed.
        self.assertEqual(client.post("/api/portfolio/paper/step", json={"advance_days": 1}).status_code, 409)
        self.assertEqual(client.post("/api/portfolio/paper/reset", json={"total_capital_usdt": "1000"}).status_code, 409)
        self.assertEqual(client.post("/api/portfolio/instances/donchian_ens_9/start", json={}).status_code, 422)
        self.assertEqual(client.post("/api/portfolio/actions/pause", json={"paused": True}).status_code, 200)
        self.assertEqual(client.post("/api/portfolio/actions/pause", json={"paused": False}).status_code, 200)
        self.assertEqual(client.post("/api/portfolio/actions/cancel-orders").status_code, 200)

        # 5. Restore archive -> resumes SAME single book with unchanged config, stepping works again.
        btc_funding.write_text(saved_funding, encoding="utf-8")
        self.assertEqual(client.get("/api/portfolio/health").json()["data_source"], "okx_local_archive")
        self.assertEqual(client.app.state.engine.db_path, book_path)
        self.assertEqual(list(self.work.glob("lite_paper*.sqlite3")), [book_path])
        self._assert_strict_settings(client)
        ov_restored = client.get("/api/portfolio/overview").json()
        self.assertFalse(ov_restored["market_incomplete"])
        self.assertTrue(ov_restored["can_step_forward"])
        self.assertEqual(client.post("/api/portfolio/paper/step", json={"advance_days": 1}).status_code, 200)

        # Cold restart still uses the exact same single book with 10%/15%/5000.
        client2 = self._client()
        self.assertEqual(client2.get("/api/portfolio/health").json()["data_source"], "okx_local_archive")
        self.assertEqual(client2.app.state.engine.db_path, book_path)
        self._assert_strict_settings(client2)

        # Paper emergency flatten still executes cleanly during market outage (only new risk is blocked).
        btc_funding.write_text("funding_time_ms,funding_rate,source\n", encoding="utf-8")
        self.assertEqual(client2.get("/api/portfolio/health").json()["data_source"], "synthetic_fallback")
        fl = client2.post("/api/portfolio/actions/flatten-all", json={"confirm_text": "全平清倉", "reason": "outage_test"})
        self.assertEqual(fl.status_code, 200, fl.text)
        self.assertTrue(fl.json()["action"]["ok"])
        self.assertEqual(fl.json()["trading"]["reconcile_rows"], [])

    def test_unreadable_or_corrupt_paper_book_fails_closed_like_main(self):
        """Restored unreadable-ledger safeguard aligned with main: fail closed, never create a loose default book."""
        _write_archive(self.data, end=TODAY)

        # Case A: non-SQLite corrupt bytes in lite_paper.sqlite3 -> raises DatabaseError, leaves file untouched.
        w_corrupt = self.root / "corrupt_db"
        w_corrupt.mkdir(parents=True, exist_ok=True)
        bad_db = w_corrupt / "lite_paper.sqlite3"
        raw_corrupt = b"not-a-valid-sqlite-database-file"
        bad_db.write_bytes(raw_corrupt)
        with self.assertRaises(sqlite3.DatabaseError):
            LitePaperEngine(work_dir=w_corrupt, market_store=MarketSeriesStore(self.data, require_portfolio=True))
        self.assertEqual(bad_db.read_bytes(), raw_corrupt)
        self.assertEqual(list(w_corrupt.glob("lite_paper*.sqlite3")), [bad_db])

        # Case B: corrupt config JSON inside kv_state -> raises JSONDecodeError on config read, never falls back to 20%/30%.
        w_json = self.root / "corrupt_json"
        eng = LitePaperEngine(work_dir=w_json, market_store=MarketSeriesStore(self.data, require_portfolio=True))
        with closing(sqlite3.connect(str(eng.db_path))) as conn:
            conn.execute("UPDATE kv_state SET v = '{broken-json' WHERE k = 'config'")
            conn.commit()
        with self.assertRaises(json.JSONDecodeError):
            LitePaperEngine(work_dir=w_json, market_store=MarketSeriesStore(self.data, require_portfolio=True)).get_config()
        self.assertEqual(list(w_json.glob("lite_paper*.sqlite3")), [w_json / "lite_paper.sqlite3"])

    def test_r4_repro_windows_exclusive_lock_fails_closed_never_widens_stops(self):
        """R4 P1-1: exclusive lock on lite_paper.sqlite3 fails closed like main and never creates a blank 30% book."""
        _write_archive(self.data, end=TODAY)
        work = self.root / "win_lock"
        eng = LitePaperEngine(work_dir=work, market_store=MarketSeriesStore(self.data, require_portfolio=True))
        self.assertTrue(
            eng.apply_config({"disaster_daily_loss_pct": "10.0", "hard_daily_loss_pct": "15.0", "total_capital_usdt": "5000"})["applied"]
        )
        self.assertTrue(eng.step_rebalance(1)["ok"])
        legs_before = sum(s["open_legs"] for s in eng.get_overview()["strategies"])
        self.assertGreater(legs_before, 0)
        book_path = eng.db_path

        with _exclusive_file_lock(book_path):
            with self.assertRaises((sqlite3.OperationalError, OSError)):
                LitePaperEngine(work_dir=work, market_store=MarketSeriesStore(self.data, require_portfolio=True))
            self.assertEqual(list(work.glob("lite_paper*.sqlite3")), [book_path])
        self.assertEqual(book_path.name, "lite_paper.sqlite3")

        # After lock release, exact 10%/15%/5000 and all open positions remain intact.
        reopened = LitePaperEngine(work_dir=work, market_store=MarketSeriesStore(self.data, require_portfolio=True))
        self.assertEqual(reopened.db_path, book_path)
        self.assertEqual((reopened.get_config().disaster_daily_loss_pct, reopened.get_config().hard_daily_loss_pct), (D("10.0"), D("15.0")))
        self.assertEqual(sum(s["open_legs"] for s in reopened.get_overview()["strategies"]), legs_before)

    def test_r4_repro_concurrent_two_processes_share_single_book_no_split(self):
        """R4 P1-2: two concurrent processes initializing an empty work_dir share one lite_paper.sqlite3 with no _1 split."""
        _write_archive(self.data, end=TODAY)
        work = self.root / "concurrent_init"
        work.mkdir(parents=True, exist_ok=True)
        go_flag = self.root / "go.flag"
        ready_a = self.root / "ready_a.flag"
        ready_b = self.root / "ready_b.flag"

        worker = """
import sys, time
from pathlib import Path
from catos_lite.ledger import LitePaperEngine, MarketSeriesStore
role, work_s, data_s, ready_s, go_s = sys.argv[1:6]
ms = MarketSeriesStore(Path(data_s), require_portfolio=True)
Path(ready_s).write_text("1", encoding="utf-8")
while not Path(go_s).exists():
    time.sleep(0.01)
eng = LitePaperEngine(work_dir=Path(work_s), market_store=ms)
if role == "A":
    res = eng.apply_config({"disaster_daily_loss_pct": "10.0", "hard_daily_loss_pct": "15.0", "total_capital_usdt": "5000"})
    assert res["applied"], res
print(eng.db_path.name)
"""
        pa = subprocess.Popen(
            [sys.executable, "-B", "-c", worker, "A", str(work), str(self.data), str(ready_a), str(go_flag)],
            cwd=REPO, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        pb = subprocess.Popen(
            [sys.executable, "-B", "-c", worker, "B", str(work), str(self.data), str(ready_b), str(go_flag)],
            cwd=REPO, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        deadline = time.monotonic() + 20.0
        while not (ready_a.exists() and ready_b.exists()):
            self.assertLess(time.monotonic(), deadline, "workers did not reach barrier")
            time.sleep(0.02)
        go_flag.write_text("go", encoding="utf-8")
        out_a, err_a = pa.communicate(timeout=30)
        out_b, err_b = pb.communicate(timeout=30)
        self.assertEqual(pa.returncode, 0, err_a)
        self.assertEqual(pb.returncode, 0, err_b)
        self.assertEqual(out_a.strip(), "lite_paper.sqlite3")
        self.assertEqual(out_b.strip(), "lite_paper.sqlite3")

        books = list(work.glob("lite_paper*.sqlite3"))
        self.assertEqual(books, [work / "lite_paper.sqlite3"], f"unexpected split books: {books}")
        cold = LitePaperEngine(work_dir=work, market_store=MarketSeriesStore(self.data, require_portfolio=True))
        cfg = cold.get_config()
        self.assertEqual((cfg.disaster_daily_loss_pct, cfg.hard_daily_loss_pct, cfg.total_capital_usdt), (D("10.0"), D("15.0"), D("5000")))

    def test_r4_repro_stop_flatten_and_emergency_paths_work_during_market_outage(self):
        """R4 P1-3 & P1-4: market outage blocks only new exposure; stop-flatten, hard daily loss & manual flatten all execute."""
        _write_archive(self.data, end=TODAY)
        sender = FakeOkxDemoSender(equity_usdt="10000")
        client = self._client(sender=sender, mode="off")
        self.assertEqual(
            client.post(
                "/api/portfolio/config/apply",
                json={"patch": {"disaster_daily_loss_pct": "10.0", "hard_daily_loss_pct": "15.0"}},
            ).status_code,
            200,
        )

        # Start donchian_ens_9 and core_tsmom_1d under complete archive so FakeOkxDemoSender holds real positions.
        r1 = client.post("/api/portfolio/instances/donchian_ens_9/start", json={"alloc_pct": "30", "multiplier": "1"})
        self.assertEqual(r1.status_code, 200, r1.text)
        self.assertTrue(r1.json()["ok"], r1.text)
        r2 = client.post("/api/portfolio/instances/core_tsmom_1d/start", json={"alloc_pct": "20", "multiplier": "1"})
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertTrue(r2.json()["ok"], r2.text)

        rt = client.app.state.portfolio_runtime
        inst_before = rt.peek_instances()
        don_qty_before = dict(inst_before["donchian_ens_9"]["last_qty"])
        tsmom_qty_before = dict(inst_before["core_tsmom_1d"]["last_qty"])
        self.assertTrue(don_qty_before, "expected open positions for donchian_ens_9")
        self.assertTrue(tsmom_qty_before, "expected open positions for core_tsmom_1d")

        # Break funding archive so MarketSeriesStore falls back to synthetic_fallback.
        btc_funding = self.data / "BTC-USDT-SWAP" / "funding_full.csv"
        btc_funding.write_text("funding_time_ms,funding_rate,source\n", encoding="utf-8")
        self.assertEqual(client.get("/api/portfolio/health").json()["data_source"], "synthetic_fallback")

        # (A) New exposure MUST stay blocked during outage.
        self.assertEqual(
            client.post("/api/portfolio/instances/xsmom_14d_stagger7/start", json={"alloc_pct": "20", "multiplier": "1"}).status_code,
            422,
        )
        self.assertEqual(client.post("/api/portfolio/demo/rebalance", json={"dry_run": True}).status_code, 400)

        # (B) Stop-flatten MUST succeed for donchian_ens_9 while freezing core_tsmom_1d with ZERO new exposure.
        stop_res = client.post("/api/portfolio/instances/donchian_ens_9/stop", json={"mode": "flatten"})
        self.assertEqual(stop_res.status_code, 200, stop_res.text)
        self.assertTrue(stop_res.json()["ok"], stop_res.text)
        inst_after_don = rt.peek_instances()
        self.assertEqual(inst_after_don["donchian_ens_9"]["state"], "stopped")
        self.assertFalse(inst_after_don["donchian_ens_9"]["pending_run"])
        self.assertEqual(inst_after_don["donchian_ens_9"]["last_qty"], {})
        # Frozen running peer keeps its exact original share (never traded from synthetic signals).
        self.assertEqual(inst_after_don["core_tsmom_1d"]["last_qty"], tsmom_qty_before)
        # All non-BTC Donchian legs are now flat on the fake exchange.
        for sym in don_qty_before:
            if sym not in tsmom_qty_before:
                self.assertEqual(sender.positions_contracts.get(sym, D("0")), D("0"), f"{sym} should be flat")

        # (C) Stop-keep on core_tsmom_1d succeeds without flattening, then stop-flatten clears the last position to 0.
        keep_res = client.post("/api/portfolio/instances/core_tsmom_1d/stop", json={"mode": "keep"})
        self.assertEqual(keep_res.status_code, 200, keep_res.text)
        self.assertTrue(rt.peek_instances()["core_tsmom_1d"]["last_qty"])

        # Re-open fresh positions under valid archive to test R4 P1-4 (hard daily loss & manual flatten under lock).
        _write_archive(self.data, end=TODAY)
        self.assertEqual(client.post("/api/portfolio/instances/core_tsmom_1d/stop", json={"mode": "flatten"}).status_code, 200)
        self.assertEqual({k: v for k, v in sender.positions_contracts.items() if v != D("0")}, {})
        self.assertEqual(
            client.post("/api/portfolio/instances/donchian_ens_9/start", json={"alloc_pct": "30", "multiplier": "1"}).status_code,
            200,
        )
        self.assertTrue({k: v for k, v in sender.positions_contracts.items() if v != D("0")})
        self.assertEqual(client.post("/api/portfolio/account/refresh").status_code, 200)

        # Even if lite_paper.sqlite3 is transiently locked by another process AND archive breaks,
        # hard daily-loss (15%) latching and manual/emergency flatten MUST still succeed (never HTTP 500).
        btc_funding.write_text("funding_time_ms,funding_rate,source\n", encoding="utf-8")
        book_path = self.work / "lite_paper.sqlite3"
        sender.equity_usdt = "8400"  # -16% > 15% hard daily loss
        with _exclusive_file_lock(book_path):
            rf = client.post("/api/portfolio/account/refresh")
            self.assertEqual(rf.status_code, 200, rf.text)
            self.assertTrue(rf.json()["account"]["risk"]["hard_latched"])
            fl = client.post("/api/portfolio/demo/flatten", json={"confirm_text": "全平模擬盤", "reason": "r4_p1_4"})
            self.assertEqual(fl.status_code, 200, fl.text)
            self.assertTrue(fl.json()["flatten"]["ok"], fl.text)
        self.assertEqual({k: v for k, v in sender.positions_contracts.items() if v != D("0")}, {})

    def test_r3_repro_commit_failure_rolls_back_like_main_never_reports_success(self):
        """R3 blocking #1: SQLite refusing write MUST fail the API and leave disk/other process unchanged."""
        _write_archive(self.data, end=TODAY)
        client = self._client()
        client.get("/api/portfolio/health")
        eng = client.app.state.engine
        self.assertTrue(eng.step_rebalance(1)["ok"])
        ov_before = eng.get_overview()
        cfg_before = eng.get_config()

        with closing(sqlite3.connect(str(eng.db_path))) as conn:
            conn.execute(
                """
                CREATE TRIGGER block_config_write BEFORE UPDATE ON kv_state
                WHEN NEW.k = 'config'
                BEGIN
                    SELECT RAISE(ABORT, 'simulated_commit_failure');
                END;
                """
            )
            conn.commit()

        try:
            resp = client.post(
                "/api/portfolio/config/apply",
                json={"patch": {"disaster_daily_loss_pct": "10.0", "hard_daily_loss_pct": "15.0"}},
            )
            self.assertNotEqual(resp.status_code, 200, f"commit failure must never report 200: {resp.text}")
            self.assertEqual(eng.get_config().to_dict(), cfg_before.to_dict())
            self.assertEqual(self._client().app.state.portfolio_runtime.config().to_dict(), cfg_before.to_dict())

            with self.assertRaises(sqlite3.Error):
                eng.reset_paper(total_capital_usdt=D("5000"))
            ov_after = eng.get_overview()
            self.assertEqual(ov_after["account"]["total_equity_usdt"], ov_before["account"]["total_equity_usdt"])
            self.assertEqual(ov_after["account"]["total_pnl_usdt"], ov_before["account"]["total_pnl_usdt"])
            self.assertEqual(ov_after["account"]["initial_capital_usdt"], ov_before["account"]["initial_capital_usdt"])
        finally:
            with closing(sqlite3.connect(str(eng.db_path))) as conn:
                conn.execute("DROP TRIGGER IF EXISTS block_config_write")
                conn.commit()

    def test_r3_repro_positioned_hard_kills_at_every_commit_point_keep_config_and_pnl(self):
        """R3 blocking #2: positioned hard-kills (os._exit(137)) before COMMIT keep exact 10%/15% and PnL."""
        _write_archive(self.data, end=TODAY)
        work = self.root / "crash_pos"
        eng = LitePaperEngine(work_dir=work, market_store=MarketSeriesStore(self.data, require_portfolio=True))
        self.assertTrue(
            eng.apply_config({"disaster_daily_loss_pct": "10.0", "hard_daily_loss_pct": "15.0"})["applied"]
        )
        self.assertTrue(eng.step_rebalance(1)["ok"])
        ov0 = eng.get_overview()
        legs0 = sum(s["open_legs"] for s in ov0["strategies"])
        self.assertGreater(legs0, 0)
        self.assertEqual(ov0["account"]["initial_capital_usdt"], "1000.00")

        # (A) Hard kill mid reset_paper(5000) before COMMIT -> restarts with exact 1000 U, open legs, unchanged PnL!
        script_reset_kill = f"""
import os
from decimal import Decimal
from pathlib import Path
from catos_lite.ledger import LitePaperEngine, MarketSeriesStore
eng = LitePaperEngine(work_dir=Path({str(work)!r}), market_store=MarketSeriesStore(Path({str(self.data)!r}), require_portfolio=True))
eng._log_event = lambda *a, **kw: os._exit(137)
eng.reset_paper(total_capital_usdt=Decimal("5000"))
"""
        p1 = subprocess.run([sys.executable, "-B", "-c", script_reset_kill], cwd=REPO, capture_output=True, text=True)
        self.assertEqual(p1.returncode, 137, p1.stderr)

        eng_after_reset = LitePaperEngine(work_dir=work, market_store=MarketSeriesStore(self.data, require_portfolio=True))
        ov1 = eng_after_reset.get_overview()
        self.assertEqual(ov1["account"]["initial_capital_usdt"], "1000.00")
        self.assertEqual(ov1["account"]["total_equity_usdt"], ov0["account"]["total_equity_usdt"])
        self.assertEqual(ov1["account"]["total_pnl_usdt"], ov0["account"]["total_pnl_usdt"])
        self.assertEqual(sum(s["open_legs"] for s in ov1["strategies"]), legs0)
        self.assertEqual((eng_after_reset.get_config().disaster_daily_loss_pct, eng_after_reset.get_config().hard_daily_loss_pct), (D("10.0"), D("15.0")))

        # (B) Hard kill mid apply_config before COMMIT -> keeps 10%/15% and exact positions/PnL.
        script_apply_kill = f"""
import os
from pathlib import Path
from catos_lite.ledger import LitePaperEngine, MarketSeriesStore
eng = LitePaperEngine(work_dir=Path({str(work)!r}), market_store=MarketSeriesStore(Path({str(self.data)!r}), require_portfolio=True))
eng._log_event = lambda *a, **kw: os._exit(137)
eng.apply_config({{"disaster_daily_loss_pct": "20.0", "hard_daily_loss_pct": "30.0"}})
"""
        p2 = subprocess.run([sys.executable, "-B", "-c", script_apply_kill], cwd=REPO, capture_output=True, text=True)
        self.assertEqual(p2.returncode, 137, p2.stderr)

        eng_after_apply = LitePaperEngine(work_dir=work, market_store=MarketSeriesStore(self.data, require_portfolio=True))
        self.assertEqual((eng_after_apply.get_config().disaster_daily_loss_pct, eng_after_apply.get_config().hard_daily_loss_pct), (D("10.0"), D("15.0")))
        self.assertEqual(eng_after_apply.get_overview()["account"]["total_pnl_usdt"], ov0["account"]["total_pnl_usdt"])

        # (C) Hard kill mid step_rebalance before COMMIT -> rolls back step_count, positions & PnL.
        script_step_kill = f"""
import os
from pathlib import Path
from catos_lite.ledger import LitePaperEngine, MarketSeriesStore
eng = LitePaperEngine(work_dir=Path({str(work)!r}), market_store=MarketSeriesStore(Path({str(self.data)!r}), require_portfolio=True))
eng._log_event = lambda *a, **kw: os._exit(137)
eng.step_rebalance(advance_days=1)
"""
        p3 = subprocess.run([sys.executable, "-B", "-c", script_step_kill], cwd=REPO, capture_output=True, text=True)
        self.assertEqual(p3.returncode, 137, p3.stderr)

        eng_after_step = LitePaperEngine(work_dir=work, market_store=MarketSeriesStore(self.data, require_portfolio=True))
        ov3 = eng_after_step.get_overview()
        self.assertEqual(ov3["step_count"], ov0["step_count"])
        self.assertEqual(ov3["account"]["total_pnl_usdt"], ov0["account"]["total_pnl_usdt"])
        self.assertEqual(list(work.glob("lite_paper*.sqlite3")), [work / "lite_paper.sqlite3"])

    def test_r3_repro_demo_uses_paper_book_config_without_separate_demo_config(self):
        """R3 blocking #3: Demo reads risk config from Paper book (no portfolio_config_v1 in lite_demo.sqlite3)."""
        _write_archive(self.data, end=TODAY)
        sender = FakeOkxDemoSender(equity_usdt="10000")
        client = self._client(sender=sender)
        self.assertEqual(
            client.post(
                "/api/portfolio/config/apply",
                json={"patch": {"disaster_daily_loss_pct": "10.0", "hard_daily_loss_pct": "15.0"}},
            ).status_code,
            200,
        )
        store = client.app.state.demo_store
        self.assertIsNone(store.kv_get("portfolio_config_v1"))

        self.assertEqual(client.post("/api/portfolio/account/refresh").status_code, 200)
        sender.equity_usdt = "8400"
        self.assertEqual(client.post("/api/portfolio/account/refresh").status_code, 200)
        inst = client.get("/api/portfolio/instances").json()
        self.assertEqual(D(inst["hard_daily_loss_pct"]), D("15"))
        self.assertTrue(inst["hard_latched"])


if __name__ == "__main__":
    unittest.main()
