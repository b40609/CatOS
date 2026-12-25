"""Round-2 regression tests for PR #23 (58ae7490 -> fix).

Covers:
1. 3-day-old local archive: preview succeeds offline; start & resume verify credentials,
   backfill closed 1Dutc bars via OKX, then pass freshness (and still fail closed with 422
   if live backfill fails).
2. Next-day 2nd strategy after XSMOM live refresh: preview stays enabled; start backfills
   to today and succeeds (and still fails closed with 422 if live refresh remains behind XSMOM).
3. Funding settlement millisecond-jitter duplicates: deterministic single-row selection in
   both MarketSeriesStore and tools/fetch_okx_multi_research.fetch_funding_full; 1 lagging
   spot file blocks portfolio (require_portfolio=True) without dragging down swap-only
   ShadowFollowEngine.
4. Account-config preflight failures (acctLv, posMode, read_only, withdraw) fail with 422
   and leave state=stopped, pending_run=False, no RUN_REQUEST_KV.
5. 0-byte SQLite ledger files never crash LitePaperEngine startup and are preserved intact.
6. docs/selfhost-install.md stays aligned with README on .\\start.bat and archive reload.
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import zipfile
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from catos_lite.api import mount_portfolio_routes
from catos_lite.demo_instances import INSTANCE_KV, RUN_REQUEST_KV, XSMOM_KV
from catos_lite.ledger import DAY_MS, LitePaperEngine, MarketSeriesStore
from catos_lite.shadow_follow import ShadowFollowEngine
from catos_lite.strategies import ALL_10_SWAPS, CARRY_3_COINS
from tests.test_catos_lite_cut2 import FakeOkxDemoSender

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "tools") not in sys.path:
    sys.path.insert(0, str(REPO / "tools"))
import fetch_okx_multi_research as fetch_tool  # noqa: E402

SPOTS = [f"{c}-USDT" for c in CARRY_3_COINS]
ALL_13 = [*SPOTS, *ALL_10_SWAPS]
TODAY = int(datetime.now(UTC).timestamp()) // 86400 * DAY_MS
SID = "donchian_ens_9"


def _write_trending_archive(
    root: Path,
    symbols: list[str] | None = None,
    *,
    days: int = 410,
    end: int = TODAY,
    jitter_dup_mode: str | None = None,
) -> None:
    """Create a realistic trending archive so Donchian and V2 shadow signals produce real values."""
    start = end - days * DAY_MS
    step_4h = DAY_MS // 6
    step_8h = DAY_MS // 3
    for s_idx, sym in enumerate(symbols or ALL_13):
        dest = root / sym
        dest.mkdir(parents=True, exist_ok=True)
        rows = ["open_time_ms,open,high,low,close"]
        px = 100.0 + s_idx * 7.0
        for i in range(days):
            day = start + i * DAY_MS
            daily_mult = 1.003 + (s_idx % 5) * 0.0004 if i > days - 80 else 1.0004 + ((i + s_idx) % 3 - 1) * 0.0003
            per_bar = 1.0 + (daily_mult - 1.0) / 6.0
            for h in range(6):
                o = px
                c = px * per_bar
                hi = (o if o >= c else c) * 1.002
                lo = (o if o <= c else c) * 0.998
                rows.append(f"{day + h * step_4h},{o:.4f},{hi:.4f},{lo:.4f},{c:.4f}")
                px = c
        (dest / "candles_4h.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
        if sym.endswith("-SWAP"):
            fee_rows = ["funding_time_ms,funding_rate,source"]
            target_ts = end - 30 * DAY_MS
            for ts in range(start, end, step_8h):
                if jitter_dup_mode == "zip_then_api" and ts == target_ts:
                    fee_rows.append(f"{ts},0.0001,monthly_zip")
                    fee_rows.append(f"{ts + 15},0.0004,funding_history_api")
                elif jitter_dup_mode == "api_then_zip" and ts == target_ts:
                    fee_rows.append(f"{ts + 15},0.0004,funding_history_api")
                    fee_rows.append(f"{ts},0.0001,monthly_zip")
                else:
                    fee_rows.append(f"{ts},0.0001,monthly_zip")
            (dest / "funding_full.csv").write_text("\n".join(fee_rows) + "\n", encoding="utf-8")


class BackfillFakeSender(FakeOkxDemoSender):
    """FakeOkxDemoSender that also serves closed 1Dutc candles & recent funding for online backfill."""

    def __init__(self, *, candle_end: int = TODAY, fail_candles: bool = False, **kw):
        super().__init__(**kw)
        self.candle_end = candle_end
        self.fail_candles = fail_candles

    def send(self, method: str, target: str, headers: dict[str, str], body: bytes) -> tuple[int, bytes]:
        path = target.split("?", 1)[0]
        if path == "/api/v5/market/candles":
            self.requests.append({"method": method, "target": target, "headers": dict(headers), "payload": {}})
            if self.fail_candles:
                return 503, b'{"code":"50013","msg":"mock candles unavailable","data":[]}'
            rows = []
            px = Decimal("150")
            for i, d in enumerate(range(self.candle_end - 20 * DAY_MS, self.candle_end, DAY_MS)):
                c = round(px * (Decimal("1.003") ** i), 4)
                rows.append([str(d), str(c), str(round(c * Decimal("1.005"), 4)), str(round(c * Decimal("0.995"), 4)), str(c), "10", "1000", "1000", "1"])
            rows.reverse()
            return 200, json.dumps({"code": "0", "msg": "", "data": rows}).encode()
        if path == "/api/v5/public/funding-rate-history":
            self.requests.append({"method": method, "target": target, "headers": dict(headers), "payload": {}})
            rows = [
                {"fundingTime": str(ts), "realizedRate": "0.0001"}
                for ts in range(self.candle_end - 20 * DAY_MS, self.candle_end, DAY_MS // 3)
            ]
            rows.reverse()
            return 200, json.dumps({"code": "0", "msg": "", "data": rows}).encode()
        return super().send(method, target, headers, body)


class PortfolioActivationR2Tests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root / "archive"
        self.work = self.root / "work"
        self.cred = self.root / "cred.json"
        self.cred.write_text(
            json.dumps({"api_key": "K1", "secret": "S1", "passphrase": "P1"}),
            encoding="utf-8",
        )

    def _client(self, sender, *, data: Path | None = None, work: Path | None = None, mode: str = "off") -> TestClient:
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
            demo_sender=sender,
            lazy=True,
            scheduler_mode=mode,
        )
        return TestClient(app, base_url="http://127.0.0.1:18976")

    def test_3day_old_archive_preview_start_and_resume_succeed_via_live_backfill(self):
        _write_trending_archive(self.data, end=TODAY - 3 * DAY_MS)
        sender = BackfillFakeSender(equity_usdt="10000", candle_end=TODAY)
        client = self._client(sender, mode="off")

        prev = client.post(f"/api/portfolio/instances/{SID}/preview", json={"alloc_pct": "30", "multiplier": "1"}).json()
        self.assertTrue(prev["can_enable"], prev)
        self.assertEqual(prev["errors"], [])
        self.assertTrue(prev["legs"])
        self.assertEqual(len(sender.requests), 0, "preview must never call OKX")

        start = client.post(f"/api/portfolio/instances/{SID}/start", json={"alloc_pct": "30", "multiplier": "1"})
        self.assertEqual(start.status_code, 200, start.text)
        self.assertTrue(start.json()["ok"], start.text)
        rec = client.app.state.portfolio_runtime.peek_instances()[SID]
        self.assertEqual(rec["state"], "running")
        self.assertFalse(rec["pending_run"])
        self.assertTrue(rec["last_qty"])

        # Pause and resume with the same 3-day-old local archive
        self.assertEqual(client.post(f"/api/portfolio/instances/{SID}/pause").status_code, 200)
        res = client.post(f"/api/portfolio/instances/{SID}/resume")
        self.assertEqual(res.status_code, 200, res.text)
        self.assertTrue(res.json()["ok"], res.text)
        self.assertEqual(client.app.state.portfolio_runtime.peek_instances()[SID]["state"], "running")

        # External daemon cold recovery with 3-day-old archive also succeeds via live backfill
        ext_work = self.root / "work_ext_3d"
        ext_client = self._client(BackfillFakeSender(equity_usdt="10000", candle_end=TODAY), work=ext_work, mode="external")
        q = ext_client.post(f"/api/portfolio/instances/{SID}/start", json={"alloc_pct": "30", "multiplier": "1"})
        self.assertEqual(q.status_code, 200, q.text)
        self.assertTrue(q.json()["queued_for_daemon"], q.text)
        ext_daemon = self._client(BackfillFakeSender(equity_usdt="10000", candle_end=TODAY), work=ext_work, mode="external")
        reb = ext_daemon.app.state.portfolio_runtime.instances_rebalance("start")
        self.assertTrue(reb["ok"], reb)
        rec_ext = ext_daemon.app.state.portfolio_runtime.peek_instances()[SID]
        self.assertEqual((rec_ext["state"], rec_ext["pending_run"]), ("running", False))
        self.assertTrue(rec_ext["last_qty"])

    def test_3day_old_archive_still_blocks_with_422_when_live_backfill_fails(self):
        _write_trending_archive(self.data, end=TODAY - 3 * DAY_MS)
        sender = BackfillFakeSender(equity_usdt="10000", fail_candles=True)
        client = self._client(sender, mode="off")

        start = client.post(f"/api/portfolio/instances/{SID}/start", json={"alloc_pct": "30", "multiplier": "1"})
        self.assertEqual(start.status_code, 422, start.text)
        rt = client.app.state.portfolio_runtime
        rec = rt.peek_instances()[SID]
        self.assertEqual((rec["state"], rec["pending_run"]), ("stopped", False))
        self.assertIsNone(rt.demo_store.kv_get(RUN_REQUEST_KV))

    def test_next_day_second_strategy_after_xsmom_live_refresh_succeeds(self):
        # Local CSV ends yesterday (last closed day_ms = TODAY - 2*DAY_MS); XSMOM already ran today
        # via live refresh (signal_day_ms = TODAY - DAY_MS).
        _write_trending_archive(self.data, end=TODAY - 1 * DAY_MS)
        sender = BackfillFakeSender(equity_usdt="10000", candle_end=TODAY)
        client = self._client(sender, mode="off")
        client.app.state.portfolio_runtime.demo_store.kv_set(
            XSMOM_KV,
            {
                "signal_day_ms": TODAY - DAY_MS,
                "signal_as_of_utc": datetime.fromtimestamp(TODAY / 1000, tz=UTC).strftime("%Y-%m-%d"),
                "day_slot": int((TODAY - DAY_MS) // DAY_MS) % 7,
                "tranches": [{} for _ in range(7)],
            },
        )

        prev = client.post(f"/api/portfolio/instances/{SID}/preview", json={"alloc_pct": "30", "multiplier": "1"}).json()
        self.assertTrue(prev["can_enable"], prev)
        self.assertEqual(prev["errors"], [])
        self.assertTrue(prev["stale_market_snapshot"])
        self.assertEqual(len(sender.requests), 0)

        start = client.post(f"/api/portfolio/instances/{SID}/start", json={"alloc_pct": "30", "multiplier": "1"})
        self.assertEqual(start.status_code, 200, start.text)
        self.assertTrue(start.json()["ok"], start.text)
        rec = client.app.state.portfolio_runtime.peek_instances()[SID]
        self.assertEqual((rec["state"], rec["pending_run"]), ("running", False))

        # If live refresh still lags behind XSMOM_KV, start must fail closed with 422.
        client_behind = self._client(
            BackfillFakeSender(equity_usdt="10000", candle_end=TODAY - DAY_MS),
            work=self.root / "work_behind",
            mode="off",
        )
        client_behind.app.state.portfolio_runtime.demo_store.kv_set(
            XSMOM_KV,
            {
                "signal_day_ms": TODAY,
                "signal_as_of_utc": datetime.fromtimestamp((TODAY + DAY_MS) / 1000, tz=UTC).strftime("%Y-%m-%d"),
                "day_slot": int(TODAY // DAY_MS) % 7,
                "tranches": [{} for _ in range(7)],
            },
        )
        blocked = client_behind.post(f"/api/portfolio/instances/{SID}/start", json={"alloc_pct": "30", "multiplier": "1"})
        self.assertEqual(blocked.status_code, 422, blocked.text)
        rec_b = client_behind.app.state.portfolio_runtime.peek_instances()[SID]
        self.assertEqual((rec_b["state"], rec_b["pending_run"]), ("stopped", False))

    def test_funding_jitter_duplicate_selects_deterministically_regardless_of_row_order(self):
        day_of_dup = (TODAY - 30 * DAY_MS) // DAY_MS * DAY_MS
        rates_seen = {}
        for order in ("zip_then_api", "api_then_zip"):
            d = self.root / f"jit_{order}"
            _write_trending_archive(d, jitter_dup_mode=order)
            store = MarketSeriesStore(d, require_portfolio=True)
            self.assertEqual(store.source, "okx_local_archive", order)
            rates_seen[order] = store.daily_funding_by_coin["BTC"][day_of_dup]
        # Deterministic: funding_history_api (0.0004) + two other 8H slots (0.0001 + 0.0001) = 0.0006
        self.assertEqual(rates_seen["zip_then_api"], Decimal("0.0006"))
        self.assertEqual(rates_seen["api_then_zip"], Decimal("0.0006"))

    def test_fetch_funding_full_deduplicates_jittered_zip_and_api_rows(self):
        t0 = TODAY - 16 * 3_600_000
        t1 = TODAY - 8 * 3_600_000
        zip_buf = io.BytesIO()
        with zipfile.ZipFile(zip_buf, "w") as zf:
            csv_text = (
                "instrument_name,funding_rate,funding_time\n"
                f"BTC-USDT-SWAP,0.0001,{t0 + 15}\n"
                f"BTC-USDT-SWAP,0.0002,{t1 - 20}\n"
            )
            zf.writestr("BTC-funding.csv", csv_text)
        zip_bytes = zip_buf.getvalue()

        class FakeFetchClient:
            def get_api(self, path, params):
                if path == fetch_tool.MDH_PATH:
                    return [{"details": [{"instFamily": "BTC-USDT", "groupDetails": [{"filename": "f1.zip", "url": "https://mock/f1.zip"}]}]}]
                if path == fetch_tool.FUNDING_PATH:
                    after = int(params["after"])
                    if after > t1:
                        return [
                            {"fundingTime": str(t1), "realizedRate": "0.0005"},
                            {"fundingTime": str(t0), "realizedRate": "0.0003"},
                        ]
                    return []
                return []

            def get_static_zip(self, url):
                return zip_bytes

        rows = fetch_tool.fetch_funding_full(FakeFetchClient(), "BTC-USDT-SWAP", t0 - 3_600_000, TODAY)
        self.assertEqual(len(rows), 2, f"expected 2 deduplicated settlements, got {rows}")
        self.assertEqual([(r[1], r[2]) for r in rows], [("0.0003", "funding_history_api"), ("0.0005", "funding_history_api")])

    def test_lagging_spot_blocks_portfolio_without_blocking_swap_only_shadow_follow(self):
        # V2 4-core requires >= 586 daily bars (220 signal days + 366 lookback).
        _write_trending_archive(self.data, days=600, end=TODAY)
        _write_trending_archive(self.data, ["DOGE-USDT"], days=600, end=TODAY - DAY_MS)

        # Portfolio (require_portfolio=True) MUST reject incomplete spot archive
        self.assertEqual(MarketSeriesStore(self.data, require_portfolio=True).source, "synthetic_fallback")
        client = self._client(FakeOkxDemoSender(equity_usdt="10000"), mode="off")
        self.assertEqual(client.post(f"/api/portfolio/instances/{SID}/start", json={}).status_code, 422)

        # Swap-only ShadowFollowEngine MUST NOT be dragged down by 1 lagging spot
        se = ShadowFollowEngine(project_root=REPO, data_dir=self.data, work_dir=self.root / "shadow_work")
        se.bootstrap_default_roster()
        r_crowd = se.tick_slot("crowding_short_only", source="local_archive", now_ms=TODAY + 3_600_000)
        r_v2 = se.tick_slot("v2_4core_carver_idm", source="local_archive", now_ms=TODAY + 3_600_000)
        self.assertEqual(r_crowd["status"], "ok", r_crowd)
        self.assertEqual(r_v2["status"], "ok", r_v2)

    def test_account_config_preflight_failures_return_422_and_stay_stopped(self):
        _write_trending_archive(self.data, end=TODAY)
        for label, sender_kw, mode in [
            ("wrong_acctLv", {"acct_lv": "1"}, "off"),
            ("wrong_posMode", {"pos_mode": "long_short_mode"}, "off"),
            ("readonly_perm", {"perm": "read_only"}, "off"),
            ("withdraw_perm", {"perm": "read_only,trade,withdraw"}, "external"),
        ]:
            with self.subTest(label=label, mode=mode):
                work = self.root / f"w_{label}"
                sender = FakeOkxDemoSender(equity_usdt="10000", **sender_kw)
                client = self._client(sender, work=work, mode=mode)
                resp = client.post(f"/api/portfolio/instances/{SID}/start", json={"alloc_pct": "30", "multiplier": "1"})
                self.assertEqual(resp.status_code, 422, resp.text)
                rt = client.app.state.portfolio_runtime
                raw = (rt.demo_store.kv_get(INSTANCE_KV) or {}).get(SID, {})
                self.assertEqual((raw.get("state"), raw.get("pending_run")), ("stopped", False))
                self.assertIsNone(rt.demo_store.kv_get(RUN_REQUEST_KV))

                # Cold restart with repaired account still stays stopped
                client2 = self._client(FakeOkxDemoSender(equity_usdt="10000"), work=work, mode=mode)
                rec2 = client2.app.state.portfolio_runtime.peek_instances()[SID]
                self.assertEqual((rec2["state"], rec2["pending_run"]), ("stopped", False))

    def test_zero_byte_paper_sqlite_files_do_not_crash_startup_and_are_preserved(self):
        _write_trending_archive(self.data, end=TODAY)
        w = self.root / "zero_work"
        w.mkdir()
        empty_target = w / "lite_paper_okx_local_archive.sqlite3"
        empty_legacy = w / "lite_paper.sqlite3"
        empty_target.write_bytes(b"")
        empty_legacy.write_bytes(b"")

        eng = LitePaperEngine(work_dir=w, market_store=MarketSeriesStore(self.data, require_portfolio=True))
        self.assertNotEqual(eng.db_path, empty_target)
        self.assertEqual(empty_target.read_bytes(), b"")
        self.assertEqual(empty_legacy.read_bytes(), b"")
        self.assertEqual(eng.get_overview()["account"]["total_equity_usdt"], "1000.00")

        # Also verify a valid previous book's config is still readable when a newer 0-byte file exists
        w2 = self.root / "zero_work_inherit"
        w2.mkdir()
        synth_eng = LitePaperEngine(work_dir=w2, market_store=MarketSeriesStore(self.root / "no-data", require_portfolio=True))
        synth_eng.apply_config({"total_capital_usdt": "2500"})
        synth_orig = synth_eng.db_path.read_bytes()
        zero_newer = w2 / "lite_paper_okx_local_archive.sqlite3"
        zero_newer.write_bytes(b"")
        eng2 = LitePaperEngine(work_dir=w2, market_store=MarketSeriesStore(self.data, require_portfolio=True))
        self.assertNotEqual(eng2.db_path, zero_newer)
        self.assertEqual(zero_newer.read_bytes(), b"")
        self.assertEqual(synth_eng.db_path.read_bytes(), synth_orig)
        self.assertEqual(eng2.get_overview()["account"]["total_equity_usdt"], "2500.00")

    def test_selfhost_install_synced_with_powershell_start_bat_and_reload(self):
        text = (REPO / "docs" / "selfhost-install.md").read_text(encoding="utf-8")
        self.assertFalse(any(line.strip() == "start.bat" for line in text.splitlines()))
        self.assertIn(r".\start.bat", text)
        self.assertIn("重新載入行情", text)


if __name__ == "__main__":
    unittest.main()
