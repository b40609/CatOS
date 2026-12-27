"""Regression & PR #26 parity tests for the small newcomer release slice."""

from __future__ import annotations

from tests.legacy_exchange import setUpModule  # noqa: F401
import csv
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from catos_lite.api import _market_activation_error, create_lite_app, mount_portfolio_routes
from catos_lite.config import PRESET_PROFILES, LitePortfolioConfig
from catos_lite.demo_instances import RUN_REQUEST_KV, load_instances, save_instances
from catos_lite.ledger import DAY_MS, MarketSeriesStore
from catos_lite.okx_demo_broker import DemoExecutionStore
from catos_lite.strategies import ALL_10_SWAPS, CARRY_3_COINS
from tests.test_catos_lite_cut2 import FakeOkxDemoSender

REPO_ROOT = Path(__file__).resolve().parents[1]
PR26_BASE_SHA = "512a10d1fce9a1238d100513e5b6847adc670eb7"
H4_MS = 4 * 3600 * 1000
D = Decimal


def _write_fake_creds(path: Path) -> Path:
    path.write_text(
        json.dumps({"api_key": "fake-demo-key", "secret": "fake-demo-secret", "passphrase": "fake-pass"}),
        encoding="utf-8",
    )
    return path


def _build_complete_archive(
    root: Path,
    *,
    days: int = 390,
    end_day_utc: datetime | None = None,
    funding_ms_jitter: int = 0,
    bnb_funding_skip_head_days: int = 0,
) -> Path:
    """Write a deterministic local OKX archive matching MarketSeriesStore + selfhost_doctor."""
    synth = MarketSeriesStore(data_dir=Path("__nonexistent_synth__"))
    end_dt = end_day_utc or (datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1))
    end_ms = int(end_dt.timestamp() * 1000)
    start_ms = end_ms - (days - 1) * DAY_MS

    def _bars_for(sym: str) -> list:
        src = synth.daily_bars[sym]
        if days <= len(src):
            return src[-days:]
        pad = [src[0]] * (days - len(src))
        return pad + src

    for sym in ALL_10_SWAPS:
        bars = _bars_for(sym)
        coin = sym.split("-")[0]
        fmap = synth.daily_funding_by_coin[coin]
        sdir = root / sym
        sdir.mkdir(parents=True, exist_ok=True)
        with (sdir / "candles_4h.csv").open("w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["open_time_ms", "open", "high", "low", "close", "volume"])
            for i, bar in enumerate(bars):
                day_ms = start_ms + i * DAY_MS
                for slot in range(6):
                    o = bar.open if slot == 0 else bar.close
                    c = bar.close
                    hi = max(bar.high, o, c)
                    lo = min(bar.low, o, c)
                    w.writerow([day_ms + slot * H4_MS, str(o), str(hi), str(lo), str(c), "100"])
        skip_head = bnb_funding_skip_head_days if sym == "BNB-USDT-SWAP" else 0
        with (sdir / "funding_full.csv").open("w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["funding_time_ms", "funding_rate"])
            for i, bar in enumerate(bars):
                if i < skip_head:
                    continue
                day_ms = start_ms + i * DAY_MS
                rate = fmap.get(bar.open_time_ms, D("0.0001"))
                for h_off in (0, 8 * 3_600_000, 16 * 3_600_000):
                    ts = day_ms + h_off + (funding_ms_jitter if h_off == 8 * 3_600_000 else 0)
                    w.writerow([ts, str(rate)])

    for coin in CARRY_3_COINS:
        sp = f"{coin}-USDT"
        bars = _bars_for(f"{coin}-USDT-SWAP")
        sdir = root / sp
        sdir.mkdir(parents=True, exist_ok=True)
        with (sdir / "candles_4h.csv").open("w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["open_time_ms", "open", "high", "low", "close", "volume"])
            for i, bar in enumerate(bars):
                day_ms = start_ms + i * DAY_MS
                for slot in range(6):
                    w.writerow([day_ms + slot * H4_MS, str(bar.open), str(bar.high), str(bar.low), str(bar.close), "100"])
    return root


def _make_app(
    td: Path,
    *,
    data_dir: Path,
    sender: FakeOkxDemoSender,
    work_dir: Path | None = None,
    scheduler_mode: str | None = None,
) -> tuple[FastAPI, TestClient]:
    creds = _write_fake_creds(td / "fake-creds.json")
    resolved_work = work_dir or (td / "work")
    if scheduler_mode is None:
        app = create_lite_app(
            project_root=REPO_ROOT,
            data_dir=data_dir,
            work_dir=resolved_work,
            dist_dir=td / "no-dist",
            external_kill_switch_path=td / "ks.jsonl",
            demo_credentials_path=creds,
            demo_sender=sender,
        )
    else:
        app = FastAPI()
        mount_portfolio_routes(
            app,
            project_root=REPO_ROOT,
            data_dir=data_dir,
            work_dir=resolved_work,
            dist_dir=td / "no-dist",
            external_kill_switch_path=td / "ks.jsonl",
            demo_credentials_path=creds,
            demo_sender=sender,
            scheduler_mode=scheduler_mode,
            notifier=lambda *_a: None,
        )
    return app, TestClient(app, base_url="http://127.0.0.1:8770")


_PARITY_PROBE = r"""
import json, os, sys, time
from pathlib import Path
from fastapi.testclient import TestClient

repo_dir = Path(sys.argv[1]).resolve()
archive_dir = Path(sys.argv[2]).resolve()
work_base = Path(sys.argv[3]).resolve()
sys.path.insert(0, str(repo_dir))

time.sleep = lambda _s: None
from unittest.mock import patch
patch("catos_lite.okx_demo_client.check_public_request", return_value=None, create=True).start()
from catos_lite.api import create_lite_app
from tests.test_catos_lite_cut2 import FakeOkxDemoSender

creds = work_base / "creds.json"
creds.write_text(json.dumps({"api_key": "k", "secret": "s", "passphrase": "p"}), encoding="utf-8")

def norm_orders(sender):
    out = []
    for req in sender.requests:
        if req["method"] == "POST" and req["target"] == "/api/v5/trade/order":
            p = req["payload"]
            out.append({
                "instId": p.get("instId"),
                "tdMode": p.get("tdMode"),
                "side": p.get("side"),
                "ordType": p.get("ordType"),
                "sz": p.get("sz"),
                "px": p.get("px"),
                "reduceOnly": p.get("reduceOnly"),
                "tag": p.get("tag"),
            })
    return out

def mk_client(data_dir, work_dir, sender):
    app = create_lite_app(
        project_root=repo_dir,
        data_dir=data_dir,
        work_dir=work_dir,
        dist_dir=work_base / "no-dist",
        external_kill_switch_path=work_dir / "ks.jsonl",
        demo_credentials_path=creds,
        demo_sender=sender,
    )
    return TestClient(app, base_url="http://127.0.0.1:8770")

# Scenario A: full lifecycle with complete real archive
s_a = FakeOkxDemoSender(equity_usdt="10000")
w_a = work_base / "work_a"
c_a = mk_client(archive_dir, w_a, s_a)
steps_a = []
for name, fn in [
    ("start_1", lambda: c_a.post("/api/portfolio/instances/donchian_ens_9/start", json={"alloc_pct": "30", "multiplier": "1"})),
    ("pause", lambda: c_a.post("/api/portfolio/instances/donchian_ens_9/pause")),
    ("resume", lambda: c_a.post("/api/portfolio/instances/donchian_ens_9/resume")),
    ("stop_keep", lambda: c_a.post("/api/portfolio/instances/donchian_ens_9/stop", json={"mode": "keep"})),
    ("stop_flatten", lambda: c_a.post("/api/portfolio/instances/donchian_ens_9/stop", json={"mode": "flatten"})),
    ("start_2", lambda: c_a.post("/api/portfolio/instances/core_tsmom_1d/start", json={"alloc_pct": "30", "multiplier": "1"})),
    ("demo_flatten", lambda: c_a.post("/api/portfolio/demo/flatten", json={"confirm_text": "全平模擬盤", "reason": "parity"})),
]:
    r = fn()
    inst = c_a.get("/api/portfolio/instances").json()
    steps_a.append({
        "step": name,
        "status": r.status_code,
        "states": {x["strategy_id"]: x["state"] for x in inst["instances"]},
        "owned": c_a.get("/api/portfolio/demo/history").json()["owned_positions"],
    })
orders_a = norm_orders(s_a)

# Scenario B: running strategy experiences market interruption -> stop(keep/flatten) & demo/flatten
s_b = FakeOkxDemoSender(equity_usdt="10000")
w_b = work_base / "work_b"
c_b1 = mk_client(archive_dir, w_b, s_b)
r_start = c_b1.post("/api/portfolio/instances/donchian_ens_9/start", json={"alloc_pct": "30", "multiplier": "1"})
assert r_start.status_code == 200, r_start.text
c_b1.post("/api/portfolio/instances/core_tsmom_1d/start", json={"alloc_pct": "20", "multiplier": "1"})
c_b2 = mk_client(work_base / "missing_archive", w_b, s_b)
steps_b = []
for name, fn in [
    ("stop_keep", lambda: c_b2.post("/api/portfolio/instances/donchian_ens_9/stop", json={"mode": "keep"})),
    ("stop_flatten", lambda: c_b2.post("/api/portfolio/instances/donchian_ens_9/stop", json={"mode": "flatten"})),
    ("demo_flatten", lambda: c_b2.post("/api/portfolio/demo/flatten", json={"confirm_text": "全平模擬盤", "reason": "parity_b"})),
]:
    r = fn()
    inst = c_b2.get("/api/portfolio/instances").json()
    steps_b.append({
        "step": name,
        "status": r.status_code,
        "states": {x["strategy_id"]: x["state"] for x in inst["instances"]},
        "owned": c_b2.get("/api/portfolio/demo/history").json()["owned_positions"],
    })
orders_b = norm_orders(s_b)

# Scenario C: missing archive preview + start
s_c = FakeOkxDemoSender(equity_usdt="10000")
w_c = work_base / "work_c"
c_c = mk_client(work_base / "missing_archive", w_c, s_c)
p_c = c_c.post("/api/portfolio/instances/donchian_ens_9/preview", json={"alloc_pct": "30", "multiplier": "1"})
st_c = c_c.post("/api/portfolio/instances/donchian_ens_9/start", json={"alloc_pct": "30", "multiplier": "1"})
inst_c = c_c.get("/api/portfolio/instances/donchian_ens_9").json()["instance"]
out = {
    "a": {"steps": steps_a, "orders": orders_a},
    "b": {"steps": steps_b, "orders": orders_b},
    "c": {
        "preview_status": p_c.status_code,
        "preview": p_c.json(),
        "start_status": st_c.status_code,
        "state": inst_c["state"],
        "pending_run": inst_c["pending_run"],
        "okx_requests": len(s_c.requests),
    },
}
print(json.dumps(out, ensure_ascii=False))
"""


class ReleaseNewcomerSmallTests(unittest.TestCase):
    def test_missing_archive_blocks_preview_start_resume_with_zero_okx_requests(self):
        for sched_mode in ("embedded", "external"):
            with self.subTest(scheduler_mode=sched_mode), tempfile.TemporaryDirectory() as td_str:
                td = Path(td_str)
                sender = FakeOkxDemoSender(equity_usdt="10000")
                app, client = _make_app(td, data_dir=td / "no-market", sender=sender, scheduler_mode=sched_mode)
                self.assertEqual(app.state.portfolio_scheduler_mode, sched_mode)
                self.assertEqual(client.get("/api/portfolio/instances").json()["scheduler_mode"], sched_mode)

                prev = client.post(
                    "/api/portfolio/instances/donchian_ens_9/preview",
                    json={"alloc_pct": "30", "multiplier": "1"},
                )
                self.assertEqual(prev.status_code, 200, prev.text)
                pj = prev.json()
                self.assertFalse(pj["can_enable"])
                self.assertEqual(pj["legs"], [])
                self.assertIsNone(pj["gross_usdt"])
                self.assertIsNone(pj["est_margin_usdt"])
                self.assertIsNone(pj["signal_as_of_utc"])
                self.assertEqual(pj["data_source"], "synthetic_fallback")
                self.assertTrue(pj["errors"])
                self.assertIn("fetch_okx_multi_research.py", pj["errors"][0])
                self.assertIn("重新啟動 CatOS", pj["errors"][0])
                self.assertEqual(len(sender.requests), 0)

                start = client.post(
                    "/api/portfolio/instances/donchian_ens_9/start",
                    json={"alloc_pct": "30", "multiplier": "1"},
                )
                self.assertEqual(start.status_code, 422, start.text)
                self.assertIn("fetch_okx_multi_research.py", start.json()["detail"])
                self.assertEqual(len(sender.requests), 0)

                detail = client.get("/api/portfolio/instances/donchian_ens_9").json()["instance"]
                self.assertEqual(detail["state"], "stopped")
                self.assertFalse(detail["pending_run"])

                # Put instance into paused state and verify /resume is also blocked with 0 OKX requests
                store = DemoExecutionStore(td / "work")
                cfg = LitePortfolioConfig()
                self.assertIsNone(store.kv_get(RUN_REQUEST_KV))
                instances = load_instances(store, cfg)
                instances["donchian_ens_9"]["state"] = "paused"
                instances["donchian_ens_9"]["pending_run"] = False
                save_instances(store, instances)

                resume = client.post("/api/portfolio/instances/donchian_ens_9/resume")
                self.assertEqual(resume.status_code, 422, resume.text)
                self.assertIn("fetch_okx_multi_research.py", resume.json()["detail"])
                self.assertEqual(len(sender.requests), 0)
                detail2 = client.get("/api/portfolio/instances/donchian_ens_9").json()["instance"]
                self.assertEqual(detail2["state"], "paused")
                self.assertFalse(detail2["pending_run"])
                self.assertIsNone(store.kv_get(RUN_REQUEST_KV))

    def test_partial_download_archive_blocks_activation(self):
        cases = (
            "only_btc_and_3_spots",
            "missing_xrp_funding",
            "missing_doge_spot",
            "link_spot_one_row",
            "link_spot_lag_1d",
            "btc_funding_one_row",
            "eth_swap_lag_15d",
        )
        for case in cases:
            for sched_mode in ("embedded", "external"):
                with self.subTest(case=case, scheduler_mode=sched_mode), tempfile.TemporaryDirectory() as td_str:
                    td = Path(td_str)
                    archive = _build_complete_archive(td / "archive")
                    if case == "only_btc_and_3_spots":
                        for sym in ALL_10_SWAPS:
                            if sym != "BTC-USDT-SWAP":
                                shutil.rmtree(archive / sym)
                    elif case == "missing_xrp_funding":
                        (archive / "XRP-USDT-SWAP" / "funding_full.csv").unlink()
                    elif case == "missing_doge_spot":
                        (archive / "DOGE-USDT" / "candles_4h.csv").unlink()
                    elif case == "link_spot_one_row":
                        p = archive / "LINK-USDT" / "candles_4h.csv"
                        lines = p.read_text(encoding="utf-8").splitlines()
                        p.write_text("\n".join(lines[:2]) + "\n", encoding="utf-8")
                    elif case == "link_spot_lag_1d":
                        p = archive / "LINK-USDT" / "candles_4h.csv"
                        lines = p.read_text(encoding="utf-8").splitlines()
                        p.write_text("\n".join(lines[:-6]) + "\n", encoding="utf-8")
                    elif case == "btc_funding_one_row":
                        p = archive / "BTC-USDT-SWAP" / "funding_full.csv"
                        lines = p.read_text(encoding="utf-8").splitlines()
                        p.write_text("\n".join(lines[:2]) + "\n", encoding="utf-8")
                    elif case == "eth_swap_lag_15d":
                        p = archive / "ETH-USDT-SWAP" / "candles_4h.csv"
                        lines = p.read_text(encoding="utf-8").splitlines()
                        p.write_text("\n".join(lines[: -15 * 6]) + "\n", encoding="utf-8")

                    sender = FakeOkxDemoSender(equity_usdt="10000")
                    app, client = _make_app(td, data_dir=archive, sender=sender, scheduler_mode=sched_mode)
                    self.assertEqual(app.state.portfolio_scheduler_mode, sched_mode)
                    self.assertEqual(client.get("/api/portfolio/instances").json()["scheduler_mode"], sched_mode)
                    sid = "carry_3_spot_swap" if case == "link_spot_lag_1d" else "core_tsmom_1d"

                    prev = client.post(
                        f"/api/portfolio/instances/{sid}/preview",
                        json={"alloc_pct": "20", "multiplier": "1"},
                    )
                    self.assertEqual(prev.status_code, 200, prev.text)
                    pj = prev.json()
                    self.assertFalse(pj["can_enable"], pj)
                    self.assertEqual(pj["legs"], [])
                    self.assertIsNone(pj["gross_usdt"])
                    self.assertIsNone(pj["est_margin_usdt"])
                    self.assertTrue(pj["errors"])
                    self.assertIn("fetch_okx_multi_research.py", pj["errors"][0])

                    start = client.post(
                        f"/api/portfolio/instances/{sid}/start",
                        json={"alloc_pct": "20", "multiplier": "1"},
                    )
                    self.assertEqual(start.status_code, 422, start.text)
                    self.assertEqual(len(sender.requests), 0)
                    detail = client.get(f"/api/portfolio/instances/{sid}").json()["instance"]
                    self.assertEqual(detail["state"], "stopped")
                    self.assertFalse(detail["pending_run"])

                    store = DemoExecutionStore(td / "work")
                    self.assertIsNone(store.kv_get(RUN_REQUEST_KV))
                    instances = load_instances(store, LitePortfolioConfig())
                    instances[sid]["state"] = "paused"
                    instances[sid]["pending_run"] = False
                    save_instances(store, instances)
                    resume = client.post(f"/api/portfolio/instances/{sid}/resume")
                    self.assertEqual(resume.status_code, 422, resume.text)
                    self.assertEqual(len(sender.requests), 0)
                    self.assertIsNone(store.kv_get(RUN_REQUEST_KV))

    def test_bnb_listing_head_funding_gap_allowed_while_real_gaps_blocked(self):
        """Regression for R2 #1: 390d and 506d archives with 7-day listing head funding gap pass,
        while >7d head gap, recent-only funding, mid-series gap, or trailing lag are rejected."""
        for days in (390, 506):
            for sched_mode in ("embedded", "external"):
                with self.subTest(days=days, scheduler_mode=sched_mode), tempfile.TemporaryDirectory() as td_str, mock.patch("time.sleep", return_value=None):
                    td = Path(td_str)
                    archive = _build_complete_archive(td / "archive", days=days, bnb_funding_skip_head_days=7)
                    sender = FakeOkxDemoSender(equity_usdt="10000")
                    app, client = _make_app(td, data_dir=archive, sender=sender, scheduler_mode=sched_mode)
                    self.assertEqual(app.state.portfolio_scheduler_mode, sched_mode)
                    self.assertEqual(client.get("/api/portfolio/instances").json()["scheduler_mode"], sched_mode)

                    prev = client.post("/api/portfolio/instances/core_tsmom_1d/preview", json={"alloc_pct": "20", "multiplier": "1"})
                    self.assertEqual(prev.status_code, 200, prev.text)
                    self.assertTrue(prev.json()["can_enable"], prev.text)

                    st = client.post("/api/portfolio/instances/core_tsmom_1d/start", json={"alloc_pct": "20", "multiplier": "1"})
                    self.assertEqual(st.status_code, 200, st.text)
                    self.assertTrue(st.json()["ok"], st.text)
                    self.assertEqual(client.post("/api/portfolio/instances/core_tsmom_1d/pause").status_code, 200)
                    res = client.post("/api/portfolio/instances/core_tsmom_1d/resume")
                    self.assertEqual(res.status_code, 200, res.text)
                    self.assertTrue(res.json()["ok"], res.text)

        bad_cases = ("head_gap_8d", "recent_10d_only", "mid_gap_1d", "tail_lag_1d")
        for bad in bad_cases:
            with self.subTest(bad=bad), tempfile.TemporaryDirectory() as td_str:
                td = Path(td_str)
                if bad == "head_gap_8d":
                    archive = _build_complete_archive(td / "archive", days=390, bnb_funding_skip_head_days=8)
                else:
                    archive = _build_complete_archive(td / "archive", days=390)
                    fp = archive / "BTC-USDT-SWAP" / "funding_full.csv"
                    lines = fp.read_text(encoding="utf-8").splitlines()
                    hdr, body = lines[0], lines[1:]
                    if bad == "recent_10d_only":
                        fp.write_text("\n".join([hdr, *body[-30:]]) + "\n", encoding="utf-8")
                    elif bad == "mid_gap_1d":
                        fp.write_text("\n".join([hdr, *body[:600], *body[603:]]) + "\n", encoding="utf-8")
                    elif bad == "tail_lag_1d":
                        fp.write_text("\n".join([hdr, *body[:-3]]) + "\n", encoding="utf-8")
                sender = FakeOkxDemoSender(equity_usdt="10000")
                _app, client = _make_app(td, data_dir=archive, sender=sender, scheduler_mode="embedded")
                prev = client.post("/api/portfolio/instances/core_tsmom_1d/preview", json={"alloc_pct": "20", "multiplier": "1"})
                self.assertFalse(prev.json()["can_enable"], prev.text)
                st = client.post("/api/portfolio/instances/core_tsmom_1d/start", json={"alloc_pct": "20", "multiplier": "1"})
                self.assertEqual(st.status_code, 422, st.text)
                self.assertEqual(len(sender.requests), 0)

    def test_live_process_detects_funding_damaged_on_disk_without_reload(self):
        """Regression for R2 #2: once app is running with loaded archive, damaging funding_full.csv on disk
        must block /preview, /start and /resume with 0 OKX requests in both embedded and external modes."""
        for mutation in ("one_row", "deleted"):
            for sched_mode in ("embedded", "external"):
                with self.subTest(mutation=mutation, scheduler_mode=sched_mode), tempfile.TemporaryDirectory() as td_str:
                    td = Path(td_str)
                    archive = _build_complete_archive(td / "archive", days=390)
                    sender = FakeOkxDemoSender(equity_usdt="10000")
                    app, client = _make_app(td, data_dir=archive, sender=sender, scheduler_mode=sched_mode)
                    self.assertEqual(app.state.portfolio_scheduler_mode, sched_mode)
                    self.assertEqual(client.get("/api/portfolio/instances").json()["scheduler_mode"], sched_mode)

                    # Damage BTC funding file AFTER market_store was loaded into memory
                    fp = archive / "BTC-USDT-SWAP" / "funding_full.csv"
                    if mutation == "one_row":
                        lines = fp.read_text(encoding="utf-8").splitlines()
                        fp.write_text("\n".join(lines[:2]) + "\n", encoding="utf-8")
                    else:
                        fp.unlink()

                    prev = client.post("/api/portfolio/instances/core_tsmom_1d/preview", json={"alloc_pct": "20", "multiplier": "1"})
                    self.assertEqual(prev.status_code, 200, prev.text)
                    self.assertFalse(prev.json()["can_enable"], prev.text)
                    self.assertEqual(prev.json()["legs"], [])
                    self.assertIsNone(prev.json()["gross_usdt"])

                    st = client.post("/api/portfolio/instances/core_tsmom_1d/start", json={"alloc_pct": "20", "multiplier": "1"})
                    self.assertEqual(st.status_code, 422, st.text)
                    self.assertEqual(len(sender.requests), 0)
                    detail = client.get("/api/portfolio/instances/core_tsmom_1d").json()["instance"]
                    self.assertEqual(detail["state"], "stopped")
                    self.assertFalse(detail["pending_run"])

                    store = DemoExecutionStore(td / "work")
                    self.assertIsNone(store.kv_get(RUN_REQUEST_KV))
                    instances = load_instances(store, LitePortfolioConfig())
                    instances["core_tsmom_1d"]["state"] = "paused"
                    instances["core_tsmom_1d"]["pending_run"] = False
                    save_instances(store, instances)

                    res = client.post("/api/portfolio/instances/core_tsmom_1d/resume")
                    self.assertEqual(res.status_code, 422, res.text)
                    self.assertEqual(len(sender.requests), 0)
                    self.assertIsNone(store.kv_get(RUN_REQUEST_KV))

    def test_long_archive_over_1000_days_mid_funding_gap_blocked(self):
        """Regression for R3 blocker: >1,000-day archive missing 1 day of funding earlier than the last 500 days
        must be blocked in both embedded and external modes with 0 OKX requests."""
        for sched_mode in ("embedded", "external"):
            with self.subTest(scheduler_mode=sched_mode), tempfile.TemporaryDirectory() as td_str:
                td = Path(td_str)
                archive = _build_complete_archive(td / "archive", days=1100, bnb_funding_skip_head_days=7)
                # Drop 1 full day (3 rows) at day index 350 (~750 days before tail, outside last 500 days)
                fp = archive / "BNB-USDT-SWAP" / "funding_full.csv"
                lines = fp.read_text(encoding="utf-8").splitlines()
                hdr, body = lines[0], lines[1:]
                drop_at = (350 - 7) * 3
                fp.write_text("\n".join([hdr, *body[:drop_at], *body[drop_at + 3:]]) + "\n", encoding="utf-8")

                sender = FakeOkxDemoSender(equity_usdt="10000")
                app, client = _make_app(td, data_dir=archive, sender=sender, scheduler_mode=sched_mode)
                self.assertEqual(app.state.portfolio_scheduler_mode, sched_mode)
                self.assertEqual(client.get("/api/portfolio/instances").json()["scheduler_mode"], sched_mode)

                prev = client.post("/api/portfolio/instances/core_tsmom_1d/preview", json={"alloc_pct": "20", "multiplier": "1"})
                self.assertEqual(prev.status_code, 200, prev.text)
                self.assertFalse(prev.json()["can_enable"], prev.text)
                self.assertEqual(prev.json()["legs"], [])
                self.assertIsNone(prev.json()["gross_usdt"])

                st = client.post("/api/portfolio/instances/core_tsmom_1d/start", json={"alloc_pct": "20", "multiplier": "1"})
                self.assertEqual(st.status_code, 422, st.text)
                self.assertEqual(len(sender.requests), 0)
                detail = client.get("/api/portfolio/instances/core_tsmom_1d").json()["instance"]
                self.assertEqual(detail["state"], "stopped")
                self.assertFalse(detail["pending_run"])

                store = DemoExecutionStore(td / "work")
                self.assertIsNone(store.kv_get(RUN_REQUEST_KV))
                instances = load_instances(store, LitePortfolioConfig())
                instances["core_tsmom_1d"]["state"] = "paused"
                instances["core_tsmom_1d"]["pending_run"] = False
                save_instances(store, instances)

                res = client.post("/api/portfolio/instances/core_tsmom_1d/resume")
                self.assertEqual(res.status_code, 422, res.text)
                self.assertEqual(len(sender.requests), 0)
                self.assertIsNone(store.kv_get(RUN_REQUEST_KV))

    def test_archive_all_lagged_3_days_with_jitter_and_bnb_listing_still_allows_activation(self):
        """When all 13 files lag together by 3 days (plus ms funding jitter & early BNB listing gap),
        activation gate must pass so normal online backfill + freshness rules handle it."""
        with tempfile.TemporaryDirectory() as td_str, mock.patch("time.sleep", return_value=None):
            td = Path(td_str)
            lagged_end = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=4)
            archive = _build_complete_archive(
                td / "archive",
                days=520,
                end_day_utc=lagged_end,
                funding_ms_jitter=17,
                bnb_funding_skip_head_days=7,
            )
            sender = FakeOkxDemoSender(equity_usdt="10000")
            _app, client = _make_app(td, data_dir=archive, sender=sender)

            prev = client.post(
                "/api/portfolio/instances/donchian_ens_9/preview",
                json={"alloc_pct": "30", "multiplier": "1"},
            )
            self.assertEqual(prev.status_code, 200, prev.text)
            pj = prev.json()
            self.assertTrue(pj["can_enable"], pj)
            self.assertEqual(pj["errors"], [])
            self.assertIsNotNone(pj["gross_usdt"])
            self.assertIsNotNone(pj["est_margin_usdt"])

            # /start is NOT blocked with 422 by the newcomer gate; it hands off to normal broker flow.
            start = client.post(
                "/api/portfolio/instances/donchian_ens_9/start",
                json={"alloc_pct": "30", "multiplier": "1"},
            )
            self.assertNotEqual(start.status_code, 422, start.text)
            self.assertGreater(len(sender.requests), 0)

    def test_real_local_okx_archive_allows_activation_readonly(self):
        """Read-only check against the machine's real OKX archive (skipped if absent, e.g. CI)."""
        candidates = [
            REPO_ROOT / "data" / "okx" / "btcdom-research",
            Path(r"C:\dev\CatOS\data\okx\btcdom-research"),
        ]
        real_dir = next((p for p in candidates if (p / "BTC-USDT-SWAP" / "candles_4h.csv").is_file()), None)
        if real_dir is None:
            self.skipTest("local real OKX archive not present on this host")
        store = MarketSeriesStore(data_dir=real_dir)
        self.assertEqual(store.source, "okx_local_archive")
        snap = store.snapshot_at(len(store.common_days) - 1)
        self.assertIsNone(_market_activation_error(store, snap))

        with tempfile.TemporaryDirectory() as td_str, mock.patch("time.sleep", return_value=None):
            td = Path(td_str)
            sender = FakeOkxDemoSender(equity_usdt="10000")
            _app, client = _make_app(td, data_dir=real_dir, sender=sender)
            prev = client.post(
                "/api/portfolio/instances/core_tsmom_1d/preview",
                json={"alloc_pct": "20", "multiplier": "1"},
            )
            self.assertEqual(prev.status_code, 200, prev.text)
            pj = prev.json()
            self.assertTrue(pj["can_enable"], pj)
            self.assertEqual(pj["errors"], [])
            self.assertIsNotNone(pj["gross_usdt"])
            start = client.post(
                "/api/portfolio/instances/core_tsmom_1d/start",
                json={"alloc_pct": "20", "multiplier": "1"},
            )
            self.assertEqual(start.status_code, 200, start.text)
            self.assertGreater(len(sender.requests), 0)
            age_days = (datetime.now(UTC).date() - datetime.strptime(str(snap["as_of_utc"])[:10], "%Y-%m-%d").date()).days
            if age_days <= 2:
                self.assertTrue(start.json()["ok"], start.text)
                self.assertEqual(client.post("/api/portfolio/instances/core_tsmom_1d/pause").status_code, 200)
                resumed = client.post("/api/portfolio/instances/core_tsmom_1d/resume")
                self.assertEqual(resumed.status_code, 200, resumed.text)
                self.assertTrue(resumed.json()["ok"], resumed.text)

    def test_running_strategy_can_still_stop_and_flatten_when_market_interrupted(self):
        with tempfile.TemporaryDirectory() as td_str, mock.patch("time.sleep", return_value=None):
            td = Path(td_str)
            archive = _build_complete_archive(td / "archive")
            work_dir = td / "work"
            sender = FakeOkxDemoSender(equity_usdt="10000")

            _app1, c1 = _make_app(td, data_dir=archive, sender=sender, work_dir=work_dir)
            r1 = c1.post("/api/portfolio/instances/donchian_ens_9/start", json={"alloc_pct": "30", "multiplier": "1"})
            self.assertEqual(r1.status_code, 200, r1.text)
            self.assertTrue(r1.json()["ok"], r1.text)
            r2 = c1.post("/api/portfolio/instances/core_tsmom_1d/start", json={"alloc_pct": "20", "multiplier": "1"})
            self.assertEqual(r2.status_code, 200, r2.text)
            self.assertTrue(r2.json()["ok"], r2.text)
            self.assertTrue(c1.get("/api/portfolio/demo/history").json()["owned_positions"])

            # 1) Archive interrupted mid-update (missing funding/spot): new start blocked, running stop/flatten still works
            (archive / "XRP-USDT-SWAP" / "funding_full.csv").unlink()
            (archive / "DOGE-USDT" / "candles_4h.csv").unlink()
            _app2, c2 = _make_app(td, data_dir=archive, sender=sender, work_dir=work_dir)
            blocked_new = c2.post("/api/portfolio/instances/xsmom_14d_stagger7/start", json={"alloc_pct": "10", "multiplier": "1"})
            self.assertEqual(blocked_new.status_code, 422, blocked_new.text)

            keep = c2.post("/api/portfolio/instances/donchian_ens_9/stop", json={"mode": "keep"})
            self.assertEqual(keep.status_code, 200, keep.text)
            flat = c2.post("/api/portfolio/instances/donchian_ens_9/stop", json={"mode": "flatten"})
            self.assertEqual(flat.status_code, 200, flat.text)
            self.assertTrue(flat.json()["ok"], flat.text)

            # 2) Archive completely missing (synthetic_fallback): stop(keep) & /demo/flatten still flatten remaining positions
            _app3, c3 = _make_app(td, data_dir=td / "missing", sender=sender, work_dir=work_dir)
            keep2 = c3.post("/api/portfolio/instances/core_tsmom_1d/stop", json={"mode": "keep"})
            self.assertEqual(keep2.status_code, 200, keep2.text)
            fl_all = c3.post("/api/portfolio/demo/flatten", json={"confirm_text": "全平模擬盤", "reason": "interrupted"})
            self.assertEqual(fl_all.status_code, 200, fl_all.text)
            self.assertTrue(fl_all.json()["flatten"]["ok"], fl_all.text)
            self.assertEqual(c3.get("/api/portfolio/demo/history").json()["owned_positions"], {})

    def test_exact_order_parity_with_pr26_base(self):
        chk = subprocess.run(
            ["git", "cat-file", "-e", f"{PR26_BASE_SHA}^{{commit}}"],
            cwd=REPO_ROOT,
            capture_output=True,
            check=False,
        )
        if chk.returncode != 0:
            self.skipTest(f"PR #26 base commit {PR26_BASE_SHA} not available in shallow checkout")

        with tempfile.TemporaryDirectory() as td_str:
            td = Path(td_str)
            base_dir = td / "pr26_base"
            base_dir.mkdir()
            tar_path = td / "base.tar"
            subprocess.run(
                ["git", "archive", "--format=tar", "-o", str(tar_path), PR26_BASE_SHA],
                cwd=REPO_ROOT,
                check=True,
            )
            shutil.unpack_archive(str(tar_path), str(base_dir), format="tar")
            archive = _build_complete_archive(td / "archive")

            def _run_probe(code_root: Path, label: str) -> dict:
                w = td / f"probe_{label}"
                w.mkdir()
                env = dict(os.environ)
                env["PYTHONUTF8"] = "1"
                env["CATOS_PORTFOLIO_SCHEDULER_MODE"] = "off"
                res = subprocess.run(
                    [sys.executable, "-B", "-c", _PARITY_PROBE, str(code_root), str(archive), str(w)],
                    cwd=code_root,
                    env=env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    check=False,
                )
                self.assertEqual(res.returncode, 0, f"{label} stderr:\n{res.stderr}\nstdout:\n{res.stdout}")
                return json.loads(res.stdout.strip().splitlines()[-1])

            base_out = _run_probe(base_dir, "pr26")
            curr_out = _run_probe(REPO_ROOT, "curr")

            # 1) Full lifecycle with complete real archive: identical orders & states vs PR #26
            self.assertGreater(len(curr_out["a"]["orders"]), 0)
            self.assertEqual(curr_out["a"]["orders"], base_out["a"]["orders"])
            self.assertEqual(curr_out["a"]["steps"], base_out["a"]["steps"])

            # 2) Market interrupted while running: stop(keep), stop(flatten), demo/flatten identical vs PR #26
            self.assertGreater(len(curr_out["b"]["orders"]), 0)
            self.assertEqual(curr_out["b"]["orders"], base_out["b"]["orders"])
            self.assertEqual(curr_out["b"]["steps"], base_out["b"]["steps"])

            # 3) Missing archive contrast: PR #26 leaked synthetic estimates & sent requests; current blocks with 0
            self.assertEqual(base_out["c"]["preview"]["errors"], [])
            self.assertIsNotNone(base_out["c"]["preview"]["gross_usdt"])
            self.assertGreater(base_out["c"]["okx_requests"], 0)

            self.assertFalse(curr_out["c"]["preview"]["can_enable"])
            self.assertEqual(curr_out["c"]["preview"]["legs"], [])
            self.assertIsNone(curr_out["c"]["preview"]["gross_usdt"])
            self.assertIsNone(curr_out["c"]["preview"]["est_margin_usdt"])
            self.assertEqual(curr_out["c"]["start_status"], 422)
            self.assertEqual(curr_out["c"]["state"], "stopped")
            self.assertFalse(curr_out["c"]["pending_run"])
            self.assertEqual(curr_out["c"]["okx_requests"], 0)

    def test_start_bat_preserves_nonzero_exit_code(self):
        if sys.platform != "win32":
            self.skipTest("start.bat is Windows-only")
        with tempfile.TemporaryDirectory() as td_str:
            td = Path(td_str)
            shutil.copy2(REPO_ROOT / "start.bat", td / "start.bat")
            scripts_dir = td / "scripts"
            scripts_dir.mkdir()
            (scripts_dir / "start.ps1").write_text("exit 7\n", encoding="utf-8")
            fail_res = subprocess.run(
                ["cmd", "/c", str(td / "start.bat")],
                cwd=td,
                input="\r\n",
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            self.assertEqual(fail_res.returncode, 7, fail_res.stdout + fail_res.stderr)

            (scripts_dir / "start.ps1").write_text("exit 0\n", encoding="utf-8")
            ok_res = subprocess.run(
                ["cmd", "/c", str(td / "start.bat")],
                cwd=td,
                input="",
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            self.assertEqual(ok_res.returncode, 0, ok_res.stdout + ok_res.stderr)

    def test_copy_and_docs_newcomer_requirements(self):
        self.assertNotIn("穩健複利", PRESET_PROFILES["steady"]["label"])
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        install = (REPO_ROOT / "docs" / "selfhost-install.md").read_text(encoding="utf-8")
        known = (REPO_ROOT / "docs" / "known-issues.md").read_text(encoding="utf-8")
        issue_tpl = (REPO_ROOT / ".github" / "ISSUE_TEMPLATE" / "bug_report.md").read_text(encoding="utf-8")

        for text in (readme, install):
            self.assertIn(r".\start.bat", text)
            self.assertIn("如何更新", text)
            self.assertIn("如何回報問題", text)
            self.assertIn("SECURITY.md", text)
            self.assertIn("重新啟動 CatOS", text)
            self.assertIn("known-issues.md", text)
            self.assertNotIn("四大實證策略", text)
            self.assertNotIn("4.92 年 OKX 真實歷史數據驗證", text)

        self.assertIn("重新啟動 CatOS", known)
        self.assertIn("Paper", known)
        self.assertIn("硬停損無法觸發", known)
        self.assertIn("OKX 網頁", known)
        self.assertIn("永續與現貨", known)
        self.assertIn("目前介面上沒有重設 Paper 帳本的按鈕", known)
        self.assertIn("/api/portfolio/paper/reset", known)
        self.assertIn("先**備份", known)
        self.assertNotIn("本金數字按鈕", known)
        self.assertNotIn("重置本金", install)
        self.assertIn("開頭最多 7 天", known)
        self.assertIn("SECURITY.md", issue_tpl)
        self.assertIn("金鑰", issue_tpl)

        with tempfile.TemporaryDirectory() as td_str:
            td = Path(td_str)
            sender = FakeOkxDemoSender(equity_usdt="10000")
            _app, client = _make_app(td, data_dir=td / "no-market", sender=sender)
            rst = client.post("/api/portfolio/paper/reset", json={"total_capital_usdt": "1000"})
            self.assertEqual(rst.status_code, 200, rst.text)
            self.assertTrue(rst.json()["reset"]["ok"], rst.text)
            bt = client.post("/api/portfolio/backtest/run", json={"strategy_id": "core_tsmom_1d"})
            self.assertEqual(bt.status_code, 200, bt.text)
            self.assertEqual(bt.json()["data_source"], "synthetic_fallback")
            self.assertTrue(bt.json()["data_source_label"])
            opt = client.post("/api/portfolio/backtest/optimize", json={"strategy_id": "core_tsmom_1d"})
            self.assertEqual(opt.status_code, 200, opt.text)
            self.assertEqual(opt.json()["data_source"], "synthetic_fallback")
            self.assertTrue(opt.json()["data_source_label"])


if __name__ == "__main__":
    unittest.main()
