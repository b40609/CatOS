"""Regression tests for PR #23 R2 blocking item #1: risk config persistence across Paper ledger switches.

Covers:
1. Full R2 reproduction: start without archive -> populate archive -> tighten daily loss to 10%/15%,
   capital 5000, 4h stop 8%, multiplier 1.5x, carry off, pause_new_entries -> temporary incomplete
   archive (fallback to synthetic with newer mtime) -> restore archive -> roll to new archive book.
   Every step preserves exact strict settings.
2. Divergent legacy Paper ledgers without an authoritative config: merge stricter per field regardless
   of file mtime, preserving legacy bytes untouched.
3. Unreadable existing ledgers (0-byte / corrupt Paper files or corrupt config record): fall back to
   conservative defaults (10%/15%, carry off, pause_new_entries=True) with a clear notice, block
   new entries & activation across restarts, and resume only after explicit user confirmation.
4. Hard process termination (os._exit) before and after config carryover / apply: restarts never
   loosen risk settings.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from catos_lite.api import mount_portfolio_routes
from catos_lite.config import LitePortfolioConfig
from catos_lite.ledger import DAY_MS, LitePaperEngine, MarketSeriesStore
from catos_lite.okx_demo_store import DemoExecutionStore
from catos_lite.strategies import ALL_10_SWAPS, CARRY_3_COINS
from tests.test_catos_lite_cut2 import FakeOkxDemoSender

REPO = Path(__file__).resolve().parents[1]
D = Decimal
TODAY = int(datetime.now(UTC).timestamp()) // 86400 * DAY_MS
SPOTS = [f"{c}-USDT" for c in CARRY_3_COINS]
ALL_13 = [*SPOTS, *ALL_10_SWAPS]


def _write_archive(root: Path, symbols: list[str] | None = None, *, days: int = 410, end: int = TODAY) -> None:
    start = end - days * DAY_MS
    candles = "open_time_ms,open,high,low,close\n" + "".join(
        f"{ts},100,101,99,100\n" for ts in range(start, end, DAY_MS // 6)
    )
    fees = "funding_time_ms,funding_rate,source\n" + "".join(
        f"{ts},0.0001,monthly_zip\n" for ts in range(start, end, DAY_MS // 3)
    )
    for sym in symbols or ALL_13:
        dest = root / sym
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "candles_4h.csv").write_text(candles, encoding="utf-8")
        if sym.endswith("-SWAP"):
            (dest / "funding_full.csv").write_text(fees, encoding="utf-8")


def _write_legacy_paper_db(path: Path, cfg_dict: dict, *, mtime_offset_s: float = 0.0) -> bytes:
    """Create a standalone legacy lite_paper*.sqlite3 without touching lite_demo.sqlite3."""
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("CREATE TABLE kv_state (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
        conn.execute("INSERT INTO kv_state (k, v) VALUES ('initialized', 'true')")
        conn.execute("INSERT INTO kv_state (k, v) VALUES ('config', ?)", (json.dumps(cfg_dict, ensure_ascii=False),))
        conn.commit()
    finally:
        conn.close()
    if mtime_offset_s:
        ts = path.stat().st_mtime + mtime_offset_s
        os.utime(path, (ts, ts))
    return path.read_bytes()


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

    def _client(self, *, data: Path | None = None, work: Path | None = None, sender=None) -> TestClient:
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
            scheduler_mode="off",
        )
        return TestClient(app, base_url="http://127.0.0.1:18977")

    def _assert_strict_settings(self, client: TestClient, *, expect_paused: bool = True) -> None:
        rt = client.app.state.portfolio_runtime
        cfg = rt.config()
        self.assertEqual(cfg.disaster_daily_loss_pct, D("10.0"))
        self.assertEqual(cfg.hard_daily_loss_pct, D("15.0"))
        self.assertEqual(cfg.total_capital_usdt, D("5000"))
        self.assertEqual(cfg.alt_short_4h_stop_pct, D("8.0"))
        self.assertEqual(cfg.directional_multiplier, D("1.50"))
        self.assertEqual(cfg.carry_spot_pct, D("0"))
        self.assertFalse(cfg.strategy_enabled["carry_3_spot_swap"])
        self.assertEqual(cfg.pause_new_entries, expect_paused)

        inst = client.get("/api/portfolio/instances").json()
        self.assertEqual(D(inst["disaster_daily_loss_pct"]), D("10"))
        self.assertEqual(D(inst["hard_daily_loss_pct"]), D("15"))
        self.assertEqual(D(inst["alt_short_4h_stop_pct"]), D("8"))

        ov = client.get("/api/portfolio/overview").json()
        self.assertEqual(D(ov["account"]["disaster_daily_loss_pct"]), D("10"))
        self.assertEqual(D(ov["account"]["initial_capital_usdt"]), D("5000"))
        self.assertEqual(D(ov["account"]["directional_multiplier"]), D("1.5"))
        self.assertEqual(ov["account"]["pause_new_entries"], expect_paused)

    def test_r2_repro_full_lifecycle_preserves_strict_config_across_book_switches(self):
        # 1. First startup with no archive -> creates synthetic_fallback book with defaults
        client = self._client()
        h0 = client.get("/api/portfolio/health").json()
        self.assertEqual(h0["data_source"], "synthetic_fallback")
        synth_path = client.app.state.engine.db_path
        self.assertEqual(synth_path.name, "lite_paper_synthetic_fallback.sqlite3")

        # 2. Populate complete OKX archive (at TODAY - 900d so step 6 can roll cleanly to a disjoint window)
        _write_archive(self.data, end=TODAY - 900 * DAY_MS)
        h1 = client.get("/api/portfolio/health").json()
        self.assertEqual(h1["data_source"], "okx_local_archive")
        arch0_path = client.app.state.engine.db_path
        self.assertEqual(arch0_path.name, "lite_paper_okx_local_archive.sqlite3")

        # 3. Tighten risk config via API: 10%/15% daily loss, 5000 capital, 8% 4h stop, 1.5x, carry off, paused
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
                    "pause_new_entries": True,
                }
            },
        )
        self.assertEqual(apply_res.status_code, 200, apply_res.text)
        self.assertTrue(apply_res.json()["applied"], apply_res.text)
        self._assert_strict_settings(client, expect_paused=True)

        # 4. Temporary incomplete archive -> fallback to synthetic_fallback; bump synthetic file mtime to future
        btc_funding = self.data / "BTC-USDT-SWAP" / "funding_full.csv"
        saved_funding = btc_funding.read_text(encoding="utf-8")
        btc_funding.write_text("funding_time_ms,funding_rate,source\n", encoding="utf-8")
        future_ts = synth_path.stat().st_mtime + 7200
        os.utime(synth_path, (future_ts, future_ts))

        h2 = client.get("/api/portfolio/health").json()
        self.assertEqual(h2["data_source"], "synthetic_fallback")
        self._assert_strict_settings(client, expect_paused=True)

        # 5. Restore original archive -> switch back to okx_local_archive
        btc_funding.write_text(saved_funding, encoding="utf-8")
        h3 = client.get("/api/portfolio/health").json()
        self.assertEqual(h3["data_source"], "okx_local_archive")
        self._assert_strict_settings(client, expect_paused=True)

        # 6. Roll archive to a disjoint date window -> opens new generation lite_paper_okx_local_archive_1.sqlite3
        #    Synthetic file still has a newer mtime than arch0, yet strict settings MUST be carried into the new book.
        os.utime(synth_path, (future_ts + 3600, future_ts + 3600))
        _write_archive(self.data, end=TODAY)
        h4 = client.get("/api/portfolio/health").json()
        self.assertEqual(h4["data_source"], "okx_local_archive")
        arch1_path = client.app.state.engine.db_path
        self.assertEqual(arch1_path.name, "lite_paper_okx_local_archive_1.sqlite3")
        self._assert_strict_settings(client, expect_paused=True)
        self.assertEqual(client.get("/api/portfolio/overview").json()["account"]["total_equity_usdt"], "5000.00")

        # Cold restart also keeps exact settings
        client2 = self._client()
        self._assert_strict_settings(client2, expect_paused=True)

    def test_divergent_legacy_ledgers_merge_stricter_per_field_ignoring_mtime(self):
        self.work.mkdir(parents=True, exist_ok=True)
        _write_archive(self.data, end=TODAY)

        loose_cfg = LitePortfolioConfig(
            total_capital_usdt=D("5000"),
            disaster_daily_loss_pct=D("20.0"),
            hard_daily_loss_pct=D("30.0"),
            alt_short_4h_stop_pct=D("15.0"),
            directional_multiplier=D("2.00"),
            carry_spot_pct=D("10"),
            pause_new_entries=False,
        ).to_dict()
        strict_cfg = LitePortfolioConfig(
            total_capital_usdt=D("1000"),
            disaster_daily_loss_pct=D("10.0"),
            hard_daily_loss_pct=D("15.0"),
            alt_short_4h_stop_pct=D("8.0"),
            directional_multiplier=D("1.00"),
            carry_spot_pct=D("0"),
            strategy_enabled={
                "carry_3_spot_swap": False,
                "core_tsmom_1d": True,
                "donchian_ens_9": True,
                "xsmom_14d_stagger7": True,
            },
            pause_new_entries=True,
        ).to_dict()

        # Deliberately give the LOOSER legacy file a much newer mtime (+7200s) than the stricter one!
        p_loose = self.work / "lite_paper_synthetic_fallback.sqlite3"
        p_strict = self.work / "lite_paper.sqlite3"
        orig_loose = _write_legacy_paper_db(p_loose, loose_cfg, mtime_offset_s=7200.0)
        orig_strict = _write_legacy_paper_db(p_strict, strict_cfg, mtime_offset_s=-3600.0)

        eng = LitePaperEngine(work_dir=self.work, market_store=MarketSeriesStore(self.data, require_portfolio=True))
        cfg = eng.get_config()
        self.assertEqual(cfg.disaster_daily_loss_pct, D("10.0"))
        self.assertEqual(cfg.hard_daily_loss_pct, D("15.0"))
        self.assertEqual(cfg.alt_short_4h_stop_pct, D("8.0"))
        self.assertEqual(cfg.directional_multiplier, D("1.00"))
        self.assertEqual(cfg.total_capital_usdt, D("1000"))
        self.assertEqual(cfg.carry_spot_pct, D("0"))
        self.assertFalse(cfg.strategy_enabled["carry_3_spot_swap"])
        self.assertTrue(cfg.pause_new_entries)
        # Legacy files untouched byte-for-byte
        self.assertEqual(p_loose.read_bytes(), orig_loose)
        self.assertEqual(p_strict.read_bytes(), orig_strict)

    def test_unreadable_existing_ledgers_fallback_to_conservative_and_require_confirmation(self):
        _write_archive(self.data, end=TODAY)
        for case in ("zero_byte_paper_books", "corrupt_demo_config_kv"):
            with self.subTest(case=case):
                w = self.root / f"unreadable_{case}"
                w.mkdir(parents=True, exist_ok=True)
                if case == "zero_byte_paper_books":
                    (w / "lite_paper.sqlite3").write_bytes(b"")
                    (w / "lite_paper_okx_local_archive.sqlite3").write_bytes(b"not-a-sqlite-db")
                else:
                    store = DemoExecutionStore(w)
                    with store._connect() as conn:
                        conn.execute(
                            "INSERT OR REPLACE INTO demo_kv (k, v) VALUES ('portfolio_config_v1', '{broken-json')"
                        )

                client = self._client(work=w)
                cfg = client.app.state.portfolio_runtime.config()
                self.assertEqual(cfg.disaster_daily_loss_pct, D("10.0"))
                self.assertEqual(cfg.hard_daily_loss_pct, D("15.0"))
                self.assertEqual(cfg.carry_spot_pct, D("0"))
                self.assertFalse(cfg.strategy_enabled["carry_3_spot_swap"])
                self.assertTrue(cfg.pause_new_entries)

                ov = client.get("/api/portfolio/overview").json()
                self.assertTrue(ov["config_needs_confirmation"], ov)
                self.assertIn("10%", ov["config_recovery_notice"])
                self.assertIn("15%", ov["config_recovery_notice"])
                self.assertTrue(ov["account"]["pause_new_entries"])

                inst = client.get("/api/portfolio/instances").json()
                self.assertTrue(inst["config_needs_confirmation"])
                self.assertTrue(inst["config_recovery_notice"])

                # Activation blocked with 422 until user confirms
                blocked = client.post(
                    "/api/portfolio/instances/donchian_ens_9/start",
                    json={"alloc_pct": "30", "multiplier": "1"},
                )
                self.assertEqual(blocked.status_code, 422, blocked.text)
                self.assertIn("10%", blocked.json()["detail"])

                # Cold restart still stays locked in conservative mode
                client_restarted = self._client(work=w)
                cfg2 = client_restarted.app.state.portfolio_runtime.config()
                self.assertEqual((cfg2.disaster_daily_loss_pct, cfg2.hard_daily_loss_pct), (D("10.0"), D("15.0")))
                self.assertTrue(cfg2.pause_new_entries)
                self.assertTrue(client_restarted.get("/api/portfolio/overview").json()["config_needs_confirmation"])

                # Applying an unrelated field without unpausing still stays paused & unconfirmed
                client_restarted.post("/api/portfolio/config/apply", json={"patch": {"total_capital_usdt": "3000"}})
                self.assertTrue(client_restarted.app.state.portfolio_runtime.config().pause_new_entries)
                self.assertTrue(client_restarted.get("/api/portfolio/overview").json()["config_needs_confirmation"])

                # Explicit user confirmation (unpause) clears the confirmation lock
                unpause = client_restarted.post("/api/portfolio/actions/pause", json={"paused": False})
                self.assertEqual(unpause.status_code, 200, unpause.text)
                self.assertFalse(client_restarted.app.state.portfolio_runtime.config().pause_new_entries)
                self.assertFalse(client_restarted.get("/api/portfolio/overview").json()["config_needs_confirmation"])

    def test_hard_kill_before_and_after_config_carryover_never_loosens_risk(self):
        """Force-kill subprocesses (os._exit) around config write and book switch; restarts never loosen."""
        _write_archive(self.data, end=TODAY)

        # (A) Hard kill right BEFORE new book creation & right AFTER authoritative write during apply_config
        work_a = self.root / "crash_a"
        eng = LitePaperEngine(work_dir=work_a, market_store=MarketSeriesStore(self.root / "no-data", require_portfolio=True))
        self.assertTrue(
            eng.apply_config(
                {
                    "disaster_daily_loss_pct": "10.0",
                    "hard_daily_loss_pct": "15.0",
                    "total_capital_usdt": "5000",
                    "alt_short_4h_stop_pct": "8.0",
                    "carry_spot_pct": "0",
                    "strategy_enabled": {"carry_3_spot_swap": False},
                    "pause_new_entries": True,
                }
            )["applied"]
        )

        # Subprocess crashes mid-switch right after creating a 0-byte target Paper file (before carryover finishes)
        script_switch_crash = f"""
import os
from pathlib import Path
from catos_lite.ledger import LitePaperEngine, MarketSeriesStore
w = Path({str(work_a)!r})
(w / "lite_paper_okx_local_archive.sqlite3").write_bytes(b"")
orig_reset = LitePaperEngine._reset_conn
def crash_before_reset(self, conn, cfg):
    os._exit(137)
LitePaperEngine._reset_conn = crash_before_reset
LitePaperEngine(work_dir=w, market_store=MarketSeriesStore(Path({str(self.data)!r}), require_portfolio=True))
"""
        proc1 = subprocess.run([sys.executable, "-B", "-c", script_switch_crash], cwd=REPO, capture_output=True, text=True)
        self.assertEqual(proc1.returncode, 137, proc1.stderr)

        # Restart in clean process: strict settings MUST remain intact
        eng_after_a = LitePaperEngine(work_dir=work_a, market_store=MarketSeriesStore(self.data, require_portfolio=True))
        cfg_a = eng_after_a.get_config()
        self.assertEqual((cfg_a.disaster_daily_loss_pct, cfg_a.hard_daily_loss_pct), (D("10.0"), D("15.0")))
        self.assertEqual(cfg_a.total_capital_usdt, D("5000"))
        self.assertEqual(cfg_a.alt_short_4h_stop_pct, D("8.0"))
        self.assertEqual(cfg_a.carry_spot_pct, D("0"))
        self.assertFalse(cfg_a.strategy_enabled["carry_3_spot_swap"])
        self.assertTrue(cfg_a.pause_new_entries)
        self.assertEqual(eng_after_a.get_overview()["account"]["total_equity_usdt"], "5000.00")

        # (B) Hard kill AFTER authoritative save inside apply_config, BEFORE Paper DB cash update
        work_b = self.root / "crash_b"
        LitePaperEngine(work_dir=work_b, market_store=MarketSeriesStore(self.data, require_portfolio=True))
        script_apply_crash = f"""
import os
from pathlib import Path
from catos_lite.ledger import LitePaperEngine, MarketSeriesStore
w = Path({str(work_b)!r})
eng = LitePaperEngine(work_dir=w, market_store=MarketSeriesStore(Path({str(self.data)!r}), require_portfolio=True))
orig_log = eng._log_event
def crash_after_config_save(conn, *args, **kwargs):
    os._exit(137)
eng._log_event = crash_after_config_save
eng.apply_config({{"disaster_daily_loss_pct": "10.0", "hard_daily_loss_pct": "15.0", "total_capital_usdt": "5000"}})
"""
        proc2 = subprocess.run([sys.executable, "-B", "-c", script_apply_crash], cwd=REPO, capture_output=True, text=True)
        self.assertEqual(proc2.returncode, 137, proc2.stderr)

        eng_after_b = LitePaperEngine(work_dir=work_b, market_store=MarketSeriesStore(self.data, require_portfolio=True))
        cfg_b = eng_after_b.get_config()
        self.assertEqual((cfg_b.disaster_daily_loss_pct, cfg_b.hard_daily_loss_pct), (D("10.0"), D("15.0")))
        self.assertEqual(cfg_b.total_capital_usdt, D("5000"))
        self.assertEqual(eng_after_b.get_overview()["account"]["total_equity_usdt"], "5000.00")

        # (C) Hard kill BEFORE and AFTER legacy divergent migration -> restart stays strict
        work_c = self.root / "crash_c"
        work_c.mkdir(parents=True, exist_ok=True)
        _write_legacy_paper_db(
            work_c / "lite_paper_synthetic_fallback.sqlite3",
            LitePortfolioConfig(disaster_daily_loss_pct=D("20.0"), hard_daily_loss_pct=D("30.0")).to_dict(),
            mtime_offset_s=3600.0,
        )
        _write_legacy_paper_db(
            work_c / "lite_paper.sqlite3",
            LitePortfolioConfig(disaster_daily_loss_pct=D("10.0"), hard_daily_loss_pct=D("15.0"), pause_new_entries=True).to_dict(),
            mtime_offset_s=-3600.0,
        )
        script_migrate_crash = f"""
import os
from pathlib import Path
from catos_lite.ledger import LitePaperEngine, MarketSeriesStore
w = Path({str(work_c)!r})
def crash_before_reset(self, conn, cfg):
    os._exit(137)
LitePaperEngine._reset_conn = crash_before_reset
LitePaperEngine(work_dir=w, market_store=MarketSeriesStore(Path({str(self.data)!r}), require_portfolio=True))
"""
        proc3 = subprocess.run([sys.executable, "-B", "-c", script_migrate_crash], cwd=REPO, capture_output=True, text=True)
        self.assertEqual(proc3.returncode, 137, proc3.stderr)

        eng_after_c = LitePaperEngine(work_dir=work_c, market_store=MarketSeriesStore(self.data, require_portfolio=True))
        cfg_c = eng_after_c.get_config()
        self.assertEqual((cfg_c.disaster_daily_loss_pct, cfg_c.hard_daily_loss_pct), (D("10.0"), D("15.0")))
        self.assertTrue(cfg_c.pause_new_entries)


if __name__ == "__main__":
    unittest.main()
