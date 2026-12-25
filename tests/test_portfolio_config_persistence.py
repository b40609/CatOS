"""Regression tests for PR #23 R2/R3: single-book config persistence without cross-file splits.

Covers:
1. R2 reproduction: no-archive start -> populate real archive -> tighten to 10%/15%/5000 (and 8% 4h
   stop, 1.5x, carry off) -> open real positions -> temporary incomplete archive keeps the SAME real
   book (no fallback to synthetic, pauses stepping/new entries, preserves config & PnL, shows notice)
   -> restore archive resumes same book -> rolling window opens new book atomically carrying exact
   10%/15%/5000 without old positions/cash/PnL.
2. Content-based book selection (never file mtime): newer mtime on an older/synthetic book never
   overrides a newer generation or customized book.
3. R3 blocking #1: SQLite commit failure rolls back like main and NEVER reports HTTP 200 applied=True.
4. R3 blocking #2 + hard-kill crash matrix: with open positions, force-killing (os._exit(137)) a real
   subprocess before COMMIT on reset_paper / apply_config / step_rebalance and before/after COMMIT
   during atomic new-book creation never creates phantom -4,000 U loss, never leaves half-built books,
   and never loosens 10%/15%/5000.
5. R3 blocking #3: Demo reads risk config directly from the Paper book (no separate config in
   lite_demo.sqlite3), and 16% drawdown properly latches hard_daily_loss_pct=15%.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from catos_lite.api import mount_portfolio_routes
from catos_lite.config import LitePortfolioConfig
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


def _write_legacy_paper_db(path: Path, cfg_dict: dict, *, mtime_offset_s: float = 0.0) -> bytes:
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

    def test_r2_repro_real_book_stays_put_across_incomplete_market_and_rolls_preserving_config(self):
        # 1. Start without archive -> synthetic_fallback book
        client = self._client()
        self.assertEqual(client.get("/api/portfolio/health").json()["data_source"], "synthetic_fallback")
        synth_path = client.app.state.engine.db_path
        self.assertEqual(synth_path.name, "lite_paper_synthetic_fallback.sqlite3")

        # 2. Populate complete archive (at TODAY - 900d so step 6 can roll to a disjoint window)
        _write_archive(self.data, end=TODAY - 900 * DAY_MS)
        self.assertEqual(client.get("/api/portfolio/health").json()["data_source"], "okx_local_archive")
        arch0_path = client.app.state.engine.db_path
        self.assertEqual(arch0_path.name, "lite_paper_okx_local_archive.sqlite3")

        # 3. Tighten risk config to 10%/15%/5000 + open real Paper positions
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

        # 4. Temporary incomplete archive -> MUST keep using the SAME real book (never fall back to synthetic)
        btc_funding = self.data / "BTC-USDT-SWAP" / "funding_full.csv"
        saved_funding = btc_funding.read_text(encoding="utf-8")
        btc_funding.write_text("funding_time_ms,funding_rate,source\n", encoding="utf-8")
        # Deliberately set synthetic file mtime 2h in the future
        future_ts = synth_path.stat().st_mtime + 7200
        os.utime(synth_path, (future_ts, future_ts))

        self.assertEqual(client.get("/api/portfolio/health").json()["data_source"], "synthetic_fallback")
        self.assertEqual(client.app.state.engine.db_path, arch0_path, "must stay on the real book")
        self._assert_strict_settings(client)

        ov_outage = client.get("/api/portfolio/overview").json()
        self.assertTrue(ov_outage["market_incomplete"])
        self.assertIn("fetch_okx_multi_research.py", ov_outage["market_incomplete_notice"])
        self.assertFalse(ov_outage["can_step_forward"])
        self.assertEqual(ov_outage["run_state"], "paused")
        self.assertEqual(ov_outage["account"]["total_equity_usdt"], ov_before_outage["account"]["total_equity_usdt"])
        self.assertEqual(ov_outage["account"]["total_pnl_usdt"], ov_before_outage["account"]["total_pnl_usdt"])
        self.assertEqual(sum(s["open_legs"] for s in ov_outage["strategies"]), open_legs_before)

        # No stepping, resetting, or Demo activation while market is incomplete
        self.assertEqual(client.post("/api/portfolio/paper/step", json={"advance_days": 1}).status_code, 409)
        self.assertEqual(client.post("/api/portfolio/paper/reset", json={"total_capital_usdt": "1000"}).status_code, 409)
        self.assertEqual(client.get("/api/portfolio/strategies").status_code, 200)
        self.assertEqual(client.get("/api/portfolio/trading").status_code, 200)
        self.assertEqual(client.post("/api/portfolio/instances/donchian_ens_9/start", json={}).status_code, 422)

        # 5. Restore archive -> resumes SAME real book with unchanged config & PnL, stepping works again
        btc_funding.write_text(saved_funding, encoding="utf-8")
        self.assertEqual(client.get("/api/portfolio/health").json()["data_source"], "okx_local_archive")
        self.assertEqual(client.app.state.engine.db_path, arch0_path)
        self._assert_strict_settings(client)
        ov_restored = client.get("/api/portfolio/overview").json()
        self.assertFalse(ov_restored["market_incomplete"])
        self.assertTrue(ov_restored["can_step_forward"])
        self.assertEqual(ov_restored["account"]["total_pnl_usdt"], ov_before_outage["account"]["total_pnl_usdt"])
        self.assertEqual(client.post("/api/portfolio/paper/step", json={"advance_days": 1}).status_code, 200)

        # 6. Rolling window opens new generation book -> carries 10%/15%/5000 (no old positions/PnL), ignores mtime
        os.utime(synth_path, (future_ts + 3600, future_ts + 3600))
        _write_archive(self.data, end=TODAY)
        self.assertEqual(client.get("/api/portfolio/health").json()["data_source"], "okx_local_archive")
        arch1_path = client.app.state.engine.db_path
        self.assertEqual(arch1_path.name, "lite_paper_okx_local_archive_1.sqlite3")
        self._assert_strict_settings(client)
        ov_new = client.get("/api/portfolio/overview").json()
        self.assertEqual(ov_new["account"]["total_equity_usdt"], "5000.00")
        self.assertEqual(ov_new["account"]["total_pnl_usdt"], "0.00")
        self.assertEqual(sum(s["open_legs"] for s in ov_new["strategies"]), 0)

        # Cold restart keeps exact settings on the new book
        client2 = self._client()
        self.assertEqual(client2.get("/api/portfolio/health").json()["data_source"], "okx_local_archive")
        self.assertEqual(client2.app.state.engine.db_path, arch1_path)
        self._assert_strict_settings(client2)

    def test_book_selection_uses_content_not_mtime(self):
        self.work.mkdir(parents=True, exist_ok=True)
        _write_archive(self.data, end=TODAY)

        # Legacy unbound lite_paper.sqlite3 with strict custom config (OLDER mtime) vs default synthetic (NEWER mtime)
        legacy_cfg = LitePortfolioConfig(
            total_capital_usdt=D("5000"),
            disaster_daily_loss_pct=D("10.0"),
            hard_daily_loss_pct=D("15.0"),
            alt_short_4h_stop_pct=D("8.0"),
            pause_new_entries=True,
        ).to_dict()
        p_legacy = self.work / "lite_paper.sqlite3"
        orig_legacy = _write_legacy_paper_db(p_legacy, legacy_cfg, mtime_offset_s=-3600.0)

        p_synth = self.work / "lite_paper_synthetic_fallback.sqlite3"
        _write_legacy_paper_db(p_synth, LitePortfolioConfig().to_dict(), mtime_offset_s=7200.0)
        # Bind p_synth as synthetic_fallback book_seq=0
        with closing(sqlite3.connect(str(p_synth))) as conn:
            conn.execute(
                "INSERT INTO kv_state (k, v) VALUES ('paper_market', ?)",
                (json.dumps({"source": "synthetic_fallback", "day_ms": TODAY - 10 * DAY_MS, "book_seq": 0}),),
            )
            conn.commit()
        os.utime(p_synth, (p_synth.stat().st_mtime + 7200.0, p_synth.stat().st_mtime + 7200.0))

        eng = LitePaperEngine(work_dir=self.work, market_store=MarketSeriesStore(self.data, require_portfolio=True))
        cfg = eng.get_config()
        self.assertEqual((cfg.disaster_daily_loss_pct, cfg.hard_daily_loss_pct), (D("10.0"), D("15.0")))
        self.assertEqual(cfg.total_capital_usdt, D("5000"))
        self.assertEqual(cfg.alt_short_4h_stop_pct, D("8.0"))
        self.assertTrue(cfg.pause_new_entries)
        self.assertEqual(p_legacy.read_bytes(), orig_legacy)

    def test_r3_repro_commit_failure_rolls_back_like_main_never_reports_success(self):
        """R3 blocking #1: SQLite refusing write MUST fail the API and leave disk/other process unchanged."""
        _write_archive(self.data, end=TODAY)
        client = self._client()
        client.get("/api/portfolio/health")
        eng = client.app.state.engine
        self.assertTrue(eng.step_rebalance(1)["ok"])
        ov_before = eng.get_overview()
        cfg_before = eng.get_config()

        # Install SQLite trigger rejecting updates to kv_state['config'] (simulates commit/write refusal)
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
            # Both current process and fresh cold restart MUST see original 20%/30%
            self.assertEqual(eng.get_config().to_dict(), cfg_before.to_dict())
            self.assertEqual(self._client().app.state.portfolio_runtime.config().to_dict(), cfg_before.to_dict())

            # Positioned reset_paper commit failure also rolls back completely (zero phantom loss)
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
        """R3 blocking #2 + hard-kill crash tests with real open positions across every commit boundary."""
        _write_archive(self.data, end=TODAY - 900 * DAY_MS)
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
orig_log = eng._log_event
def kill_before_commit(*args, **kwargs):
    os._exit(137)
eng._log_event = kill_before_commit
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

        # (B) Hard kill mid apply_config before COMMIT -> keeps 10%/15% and exact positions/PnL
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

        # (C) Hard kill mid step_rebalance before COMMIT -> rolls back step_count, positions & PnL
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

        # (D) Hard kill BEFORE and AFTER COMMIT during rolling new-book creation (before os.rename)
        self.assertTrue(eng_after_step.apply_config({"total_capital_usdt": "5000"})["applied"])
        data_rolled = self.root / "archive_rolled"
        _write_archive(data_rolled, end=TODAY)
        for kill_stage in ("before_commit", "before_rename"):
            with self.subTest(kill_stage=kill_stage):
                if kill_stage == "before_commit":
                    hook = "LitePaperEngine._reset_conn = lambda *a, **kw: os._exit(137)"
                else:
                    hook = "os.rename = lambda *a, **kw: os._exit(137)"
                script_roll_kill = f"""
import os
from pathlib import Path
from catos_lite.ledger import LitePaperEngine, MarketSeriesStore
{hook}
LitePaperEngine(work_dir=Path({str(work)!r}), market_store=MarketSeriesStore(Path({str(data_rolled)!r}), require_portfolio=True))
"""
                pr = subprocess.run([sys.executable, "-B", "-c", script_roll_kill], cwd=REPO, capture_output=True, text=True)
                self.assertEqual(pr.returncode, 137, pr.stderr)
                # Target file must NOT exist after aborted creation
                self.assertFalse((work / "lite_paper_okx_local_archive_1.sqlite3").exists())

        # Clean retry creates generation 1 atomically with exact 10%/15%/5000 and no old positions
        eng_rolled = LitePaperEngine(work_dir=work, market_store=MarketSeriesStore(data_rolled, require_portfolio=True))
        self.assertEqual(eng_rolled.db_path.name, "lite_paper_okx_local_archive_1.sqlite3")
        cfg_r = eng_rolled.get_config()
        self.assertEqual((cfg_r.disaster_daily_loss_pct, cfg_r.hard_daily_loss_pct, cfg_r.total_capital_usdt), (D("10.0"), D("15.0"), D("5000")))
        ov_r = eng_rolled.get_overview()
        self.assertEqual(ov_r["account"]["total_equity_usdt"], "5000.00")
        self.assertEqual(sum(s["open_legs"] for s in ov_r["strategies"]), 0)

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

        # Refresh at 10,000 then drop 16% to 8,400 -> MUST latch hard_daily_loss_pct=15%
        self.assertEqual(client.post("/api/portfolio/account/refresh").status_code, 200)
        sender.equity_usdt = "8400"
        self.assertEqual(client.post("/api/portfolio/account/refresh").status_code, 200)
        inst = client.get("/api/portfolio/instances").json()
        self.assertEqual(D(inst["hard_daily_loss_pct"]), D("15"))
        self.assertTrue(inst["hard_latched"])


if __name__ == "__main__":
    unittest.main()
