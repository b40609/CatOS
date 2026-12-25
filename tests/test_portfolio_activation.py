"""Offline activation checks. No OKX transport, real credentials, or pre-existing books."""
from __future__ import annotations

import json
import tempfile
import unittest
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from catos_lite.api import mount_portfolio_routes
from catos_lite.demo_instances import INSTANCE_KV, RUN_REQUEST_KV
from catos_lite.ledger import DAY_MS, LitePaperEngine, MarketSeriesStore
from catos_lite.okx_demo_broker import DemoBrokerError
from catos_lite.strategies import ALL_10_SWAPS, CARRY_3_COINS
from tests.test_catos_lite_cut2 import FakeOkxDemoSender

SID = "donchian_ens_9"
BASE = f"/api/portfolio/instances/{SID}/"
TODAY = int(datetime.now(UTC).timestamp()) // 86400 * DAY_MS
SPOTS = [f"{c}-USDT" for c in CARRY_3_COINS]


def archive(root, symbols=None, *, days=410, end=TODAY):
    start = end - days * DAY_MS
    candles = "open_time_ms,open,high,low,close\n" + "".join(
        f"{ts},100,101,99,100\n" for ts in range(start, end, DAY_MS // 6)
    )
    fees = "funding_time_ms,funding_rate,source\n" + "".join(
        f"{ts},0.0001,test\n" for ts in range(start, end, DAY_MS // 3)
    )
    for sym in symbols or [*SPOTS, *ALL_10_SWAPS]:
        dest = root / sym
        dest.mkdir(exist_ok=True, parents=True)
        (dest / "candles_4h.csv").write_text(candles, encoding="utf-8")
        if sym.endswith("-SWAP"):
            (dest / "funding_full.csv").write_text(fees, encoding="utf-8")


class ConfigOnly(FakeOkxDemoSender):
    reject = False

    def send(self, method, target, headers, body):
        if (method, target) != ("GET", "/api/v5/account/config"):
            raise AssertionError("only the mock account config GET is allowed")
        if self.reject:
            return 401, b'{"code":"50111","msg":"mock rejection","data":[]}'
        return super().send(method, target, headers, body)


class ActivationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root / "archive"
        self.work = self.root / "work"
        self.cred = self.root / "fixture.json"
        self.sender = ConfigOnly()
        trade = patch("catos_lite.portfolio_runtime.rebalance_instances", return_value={"ok": False})
        self.trade = trade.start()
        self.addCleanup(trade.stop)
        self.addCleanup(self.trade.assert_not_called)
        self.fake_keys()

    def fake_keys(self):
        self.cred.write_text(json.dumps(dict(api_key="K1", secret="S1", passphrase="P1")), encoding="utf-8")

    def client(self, mode="off"):
        app = FastAPI()
        mount_portfolio_routes(
            app, project_root=self.root, data_dir=self.data, work_dir=self.work,
            demo_credentials_path=self.cred, external_kill_switch_path=self.root / "ks",
            main_bot_accounts_dir=self.root / "mock-accounts", demo_sender=self.sender,
            lazy=True, scheduler_mode=mode,
        )
        return TestClient(app, base_url="http://127.0.0.1:18974")

    def test_interrupted_download_never_queues(self):
        archive(self.data, [*SPOTS, "BTC-USDT-SWAP"])
        client = self.client("external")
        preview = client.post(BASE + "preview", json={}).json()
        start = client.post(BASE + "start", json={})
        rt = client.app.state.portfolio_runtime
        rec = rt.peek_instances()[SID]
        self.assertEqual(
            (preview["data_source"], bool(preview["errors"]), start.status_code, rec["state"], rec["pending_run"]),
            ("synthetic_fallback", True, 422, "stopped", False),
        )
        self.assertIn("fetch_okx_multi_research.py", start.json()["detail"])
        self.assertIsNone(rt.demo_store.kv_get(RUN_REQUEST_KV))
        self.assertFalse(self.sender.requests)

    def test_no_synthetic_preview_estimates(self):
        body = self.client().post(BASE + "preview", json={}).json()
        self.assertEqual((body["legs"], body["gross_usdt"], body["est_margin_usdt"]), ([], None, None))
        self.assertFalse(body["can_enable"])

    def test_incomplete_archives_fall_back(self):
        for sym, file, index in [
            (SPOTS[0], "candles_4h.csv", -3),
            (ALL_10_SWAPS[-1], "candles_4h.csv", -50),
            (ALL_10_SWAPS[1], "funding_full.csv", -9),
            (ALL_10_SWAPS[2], "funding_full.csv", -1),
            (ALL_10_SWAPS[3], "funding_full.csv", 0),
        ]:
            with self.subTest(sym=sym, file=file):
                archive(self.data)
                path = self.data / sym / file
                rows = path.read_text().splitlines()
                if index:
                    rows.pop(index)
                else:
                    rows = rows[:1]
                path.write_text("\n".join(rows) + "\n")
                self.assertEqual(MarketSeriesStore(self.data, require_portfolio=True).source, "synthetic_fallback")

    def test_hot_reload_and_cold_restart_preserve_paper(self):
        client = self.client()
        client.get("/api/portfolio/health")
        old = client.app.state.engine
        self.assertEqual(old.market_store.source, "synthetic_fallback")
        # Seed a marked spot holding without placing even a Paper order.
        idx = old.market_store.default_paper_start_index()
        price = old.market_store.snapshot_at(idx)["latest_prices"]["BTC-USDT"]
        with old._connect() as db:
            old._kv_set(db, "usdt_cash_usdt", str(Decimal("1000") - price * Decimal("0.003")))
            db.execute("INSERT INTO virtual_positions VALUES (?,?,?,?,?,?,?)",
                       ("carry_3_spot_swap", "BTC-USDT", "0.003", str(price), "0", "0", "0"))
        before = old.get_overview()
        original = old.db_path.read_bytes()
        archive(self.data)
        hot = client.post(BASE + "preview", json={}).json()
        cold = LitePaperEngine(work_dir=self.work, market_store=MarketSeriesStore(self.data))
        after = cold.get_overview()
        self.assertEqual((hot["data_source"], cold.db_path == old.db_path,
                          after["account"]["total_equity_usdt"]),
                         ("okx_local_archive", False, "1000.00"), before["as_of_utc"] + " -> " + after["as_of_utc"])
        self.assertFalse(hot["errors"])
        self.assertEqual(client.app.state.engine.db_path, cold.db_path)
        self.assertEqual(old.db_path.read_bytes(), original)

    def test_rolling_window_reopens_by_date(self):
        archive(self.data)
        first = LitePaperEngine(work_dir=self.work, market_store=MarketSeriesStore(self.data))
        before = first.get_overview()
        archive(self.data, days=409)
        reopened = LitePaperEngine(work_dir=self.work, market_store=MarketSeriesStore(self.data))
        self.assertEqual(first.db_path, reopened.db_path)
        self.assertEqual(before["as_of_utc"], reopened.get_overview()["as_of_utc"])

    def test_auth_failure_never_persists_pending(self):
        archive(self.data)
        for case in ("missing", "bad-json", "50111", "external"):
            with self.subTest(case=case):
                self.work = self.root / case
                self.cred = self.root / (case + ".json")
                if case == "bad-json":
                    self.cred.write_text("{")
                elif case != "missing":
                    self.fake_keys()
                self.sender.reject = True
                client = self.client("external" if case == "external" else "off")
                resp = client.post(BASE + "start", json={})
                self.fake_keys()
                self.sender.reject = False
                rt = self.client().app.state.portfolio_runtime
                rec = rt.peek_instances()[SID]
                self.assertEqual((resp.status_code, rec["state"], rec["pending_run"]), (422, "stopped", False))
                self.assertIn("重新啟用", resp.json()["detail"])
                self.assertIsNone(rt.demo_store.kv_get(RUN_REQUEST_KV))

    def test_recovery_rechecks_auth_before_first_queued_run(self):
        archive(self.data)
        client = self.client("external")
        self.assertTrue(client.post(BASE + "start", json={}).json()["queued_for_daemon"])
        self.sender.reject = True
        rt = self.client().app.state.portfolio_runtime
        with self.assertRaises(DemoBrokerError):
            rt.instances_rebalance("start")
        self.sender.reject = False
        rt = self.client().app.state.portfolio_runtime
        rec = rt.peek_instances()[SID]
        self.assertEqual((rec["state"], rec["pending_run"]), ("stopped", False))
        self.assertNotIn(SID, rt.demo_store.kv_get(RUN_REQUEST_KV)["requests"])

    def test_recovery_rechecks_market_and_keeps_other_exit(self):
        archive(self.data)
        client = self.client("external")
        self.assertTrue(client.post(BASE + "start", json={}).json()["queued_for_daemon"])
        rt = client.app.state.portfolio_runtime
        records = rt.peek_instances()
        other = records["core_tsmom_1d"]
        other.update(state="stopped", pending_run=True, last_qty={"BTC-USDT-SWAP": "2"})
        rt.demo_store.kv_set(INSTANCE_KV, records)
        (self.data / ALL_10_SWAPS[-1] / "funding_full.csv").write_text("invalid")
        rt = self.client().app.state.portfolio_runtime
        with self.assertRaisesRegex(DemoBrokerError, "fetch_okx_multi_research"):
            rt.instances_rebalance("pending_retry")
        restored = rt.peek_instances()
        self.assertEqual(restored[SID]["state"], "stopped")
        self.assertFalse(restored[SID]["pending_run"])
        self.assertEqual(restored["core_tsmom_1d"], other)

    def test_swap_only_archive_cannot_activate_portfolio(self):
        archive(self.data, ALL_10_SWAPS)
        client = self.client("external")
        self.assertEqual(client.get("/api/portfolio/health").json()["data_source"], "synthetic_fallback")
        self.assertEqual(client.post(BASE + "start", json={}).status_code, 422)
        self.assertFalse(self.sender.requests)

    def test_disjoint_dates_get_separate_book_without_changing_original(self):
        archive(self.data, end=TODAY - 900 * DAY_MS)
        first = LitePaperEngine(work_dir=self.work, market_store=MarketSeriesStore(self.data))
        original = first.db_path.read_bytes()
        archive(self.data)
        second = LitePaperEngine(work_dir=self.work, market_store=MarketSeriesStore(self.data))
        self.assertNotEqual(first.db_path, second.db_path)
        self.assertEqual(first.db_path.read_bytes(), original)

    def test_legacy_failed_first_start_does_not_revive_after_key_repair(self):
        archive(self.data)
        rt = self.client().app.state.portfolio_runtime
        records = rt.peek_instances()
        records[SID].update(state="running", pending_run=True,
                            last_run={"trigger": "start", "ok": False, "error": "OKX Demo 50111"})
        rt.demo_store.kv_set(INSTANCE_KV, records)
        rec = self.client().app.state.portfolio_runtime.peek_instances()[SID]
        self.assertEqual((rec["state"], rec["pending_run"]), ("stopped", False))

    def test_powershell_and_reload_instructions(self):
        readme = (Path(__file__).parents[1] / "README.md").read_text(encoding="utf-8")
        self.assertFalse(any(line.strip() == "start.bat" for line in readme.splitlines()))
        self.assertIn(r".\start.bat", readme)
        self.assertIn("重新載入行情", readme)
