"""Phase B (2026-12-07) falsification tests: web UI / trading scheduler process split (走法 2), cross-process
single-writer locks, lock-free read endpoints, the ``catos-portfolio`` Kill-Switch actor and the dual-mode
soak guard.

Isolation: every test uses fresh temp dirs, random free 127.0.0.1 ports and a local Fake OKX (in memory or
over loopback HTTP). Nothing touches C:\\dev\\CatOS, outputs/core-portfolio, port 8770, the production
Kill-Switch file or any Windows Scheduled Task; credentials are the fake strings K1/S1/P1.
"""

from __future__ import annotations

import http.server
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest import mock

from catos import kill_switch as shared_ks
from catos_lite import demo_instances
from catos_lite import okx_demo_broker as odb
from catos_lite.api import create_lite_app, mount_portfolio_routes
from catos_lite.config import LitePortfolioConfig
from catos_lite.demo_instances import (
    DAEMON_STATUS_KV,
    RUN_REQUEST_KV,
    SCHEDULER_KV,
    emergency_flatten_instances,
)
from catos_lite.okx_demo_broker import (
    DemoCredentials,
    DemoExecutionStore,
    OkxDemoBroker,
)
from catos_lite.portfolio_daemon import (
    EXIT_LOCK_BUSY,
    build_install_task_ps,
    run_daemon,
)
from catos_lite.process_lock import ExecLock, SingleInstanceLock, exec_lock_for
from tests.test_catos_lite_cut2 import FakeOkxDemoSender
from tests.test_portfolio_soak_guard import _healthy_payloads

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "tools") not in sys.path:
    sys.path.insert(0, str(REPO / "tools"))
import portfolio_soak_guard as guard

D = Decimal
ZERO = D("0")
PY = sys.executable
BASE = "http://127.0.0.1:8770"  # TestClient base_url only (no socket is opened)


def _posted(sender: FakeOkxDemoSender) -> list[dict]:
    return [r["payload"] for r in sender.requests if r["target"] == "/api/v5/trade/order" and r["method"] == "POST"]


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _kill_tree(p: subprocess.Popen) -> None:
    """Hard-kill a spawned process and its children (a Windows venv python.exe is a launcher whose real
    interpreter runs as a child process; killing only the launcher would leave the interpreter alive)."""
    if p.poll() is None:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True, check=False, timeout=30)
        else:  # pragma: no cover - POSIX
            p.kill()
    p.wait(15)
    for stream in (p.stdin, p.stdout, p.stderr):
        if stream is not None:
            stream.close()


def _creds_file(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    cred = root / "creds.json"
    cred.write_text(json.dumps({"api_key": "K1", "secret": "S1", "passphrase": "P1"}), encoding="utf-8")
    return cred


def _fresh() -> mock._patch:
    return mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok"))


def _no_daily() -> mock._patch:
    far = datetime(2999, 1, 1, tzinfo=UTC)
    return mock.patch.object(demo_instances, "daily_run_at", lambda _day: far)


# ---------------------------------------------------------------- 1. process locks


class ProcessLockTests(unittest.TestCase):
    def test_exec_lock_reentrant_per_thread_and_exclusive_across_threads(self):
        with tempfile.TemporaryDirectory() as td:
            lock = ExecLock(Path(td) / "portfolio_exec.lock")
            self.assertTrue(lock.acquire(0.1, purpose="outer"))
            self.assertTrue(lock.acquire(0.1, purpose="inner"), "same thread nests")
            got: list[bool] = []
            t = threading.Thread(target=lambda: got.append(lock.acquire(0.3, purpose="other")))
            t.start()
            t.join()
            self.assertEqual(got, [False], "another thread cannot enter while held")
            probe = lock.probe()
            self.assertIs(probe["busy"], True)
            lock.release()
            lock.release()
            self.assertIs(lock.probe()["busy"], False)
            def _take_and_release() -> None:
                ok = lock.acquire(0.3, purpose="other")
                got.append(ok)
                if ok:
                    lock.release()

            t2 = threading.Thread(target=_take_and_release)
            t2.start()
            t2.join()
            self.assertEqual(got, [False, True])

    def test_exec_lock_excludes_another_process_and_is_freed_when_that_process_dies(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "portfolio_exec.lock"
            code = (
                "import sys,time; from pathlib import Path; from catos_lite.process_lock import ExecLock;"
                f"l=ExecLock(Path(r'{path}')); assert l.acquire(5, purpose='child_rebalance');"
                "print('held', flush=True); time.sleep(60)"
            )
            child = subprocess.Popen([PY, "-B", "-c", code], cwd=str(REPO), stdout=subprocess.PIPE, text=True)
            try:
                self.assertEqual(child.stdout.readline().strip(), "held")
                mine = exec_lock_for(path)
                t0 = time.monotonic()
                self.assertFalse(mine.acquire(0.4, purpose="parent"))
                self.assertGreaterEqual(time.monotonic() - t0, 0.35)
                probe = mine.probe()
                self.assertIs(probe["busy"], True)
                self.assertNotEqual(probe.get("pid"), os.getpid())
                self.assertEqual(probe.get("purpose"), "child_rebalance")
            finally:
                _kill_tree(child)
            self.assertTrue(mine.acquire(5.0, purpose="parent"), "OS releases the lock of a killed process")
            mine.release()

    def test_single_instance_lock_rejects_a_second_holder(self):
        with tempfile.TemporaryDirectory() as td:
            a = SingleInstanceLock(Path(td) / "scheduler.lock")
            b = SingleInstanceLock(Path(td) / "scheduler.lock")
            self.assertTrue(a.acquire(purpose="a"))
            self.assertFalse(b.acquire(purpose="b"))
            a.release()
            self.assertTrue(b.acquire(purpose="b"))
            b.release()


# ---------------------------------------------------------------- 2. P1-4: read endpoints never wait


class _SlowOrderSender(FakeOkxDemoSender):
    """The first order POST takes ``delay_s`` (a segmented maker chase / slow OKX), others are instant."""

    def __init__(self, *, delay_s: float, **kw):
        super().__init__(**kw)
        self.delay_s = delay_s
        self.first_order = threading.Event()

    def send(self, method, target, headers, body):
        if method == "POST" and target == "/api/v5/trade/order" and not self.first_order.is_set():
            self.first_order.set()
            time.sleep(self.delay_s)
        return super().send(method, target, headers, body)


class LockFreeReadTests(unittest.TestCase):
    def test_reads_answer_under_half_a_second_while_a_3s_rebalance_holds_the_exec_lock(self):
        sender = _SlowOrderSender(delay_s=3.2, equity_usdt="10000")
        with tempfile.TemporaryDirectory() as td, _fresh():
            root = Path(td)
            app = create_lite_app(
                project_root=Path.cwd(),
                data_dir=root / "no-data",
                work_dir=root / "work",
                dist_dir=root / "no-dist",
                external_kill_switch_path=root / "ks.jsonl",
                demo_credentials_path=_creds_file(root),
                demo_sender=sender,
            )
            writer = _client(app)
            reader = _client(app)
            out: dict = {}

            def _start():
                t0 = time.monotonic()
                out["resp"] = writer.post("/api/portfolio/instances/donchian_ens_9/start", json={"alloc_pct": "40", "multiplier": "1"})
                out["wall"] = time.monotonic() - t0

            th = threading.Thread(target=_start)
            th.start()
            self.assertTrue(sender.first_order.wait(30), "rebalance reached the slow order")
            timings = {}
            for path in (
                "/api/portfolio/instances",
                "/api/portfolio/instances/core_tsmom_1d",
                "/api/portfolio/demo/history",
                "/api/portfolio/status",
            ):
                t0 = time.monotonic()
                r = reader.get(path)
                timings[path] = time.monotonic() - t0
                self.assertEqual(r.status_code, 200, (path, r.text[:300]))
                self.assertLess(timings[path], 0.5, (path, timings[path]))
                if path == "/api/portfolio/instances":
                    mid = r.json()
                    self.assertIs(mid["exec_lock"]["busy"], True)
                    don = next(i for i in mid["instances"] if i["strategy_id"] == "donchian_ens_9")
                    # the last COMMITTED state: the start was saved before the network part began
                    self.assertEqual((don["state"], don["pending_run"]), ("running", True))
            # a write while the rebalance holds the lock: 409 + Chinese reason, nothing written (no lost update)
            t0 = time.monotonic()
            busy = reader.post("/api/portfolio/instances/core_tsmom_1d/params", json={"alloc_pct": "20"})
            busy_wall = time.monotonic() - t0
            self.assertEqual(busy.status_code, 409, busy.text)
            self.assertEqual(busy.json()["code"], "portfolio_exec_lock_busy")
            self.assertIn("背景排程正在調倉中，請稍候重試", busy.json()["detail"])
            self.assertLess(busy_wall, 3.0)
            th.join(60)
            self.assertFalse(th.is_alive())
            self.assertEqual(out["resp"].status_code, 200, out["resp"].text)
            self.assertTrue(out["resp"].json()["ok"], out["resp"].text)
            self.assertGreaterEqual(out["wall"], 3.0, "the rebalance really was slow")
            after = reader.get("/api/portfolio/instances").json()
            tsmom = next(i for i in after["instances"] if i["strategy_id"] == "core_tsmom_1d")
            self.assertNotEqual(tsmom["alloc_pct"], "20", "the refused write did not land")
            don = next(i for i in after["instances"] if i["strategy_id"] == "donchian_ens_9")
            self.assertFalse(don["pending_run"])
            self.assertTrue(don["last_qty"])
            self.assertIs(after["exec_lock"]["busy"], False)
            print(f"\n[phase-b] lock-free reads during a {out['wall']:.2f}s rebalance: "
                  + ", ".join(f"{p.rsplit('/', 1)[-1]}={t * 1000:.1f}ms" for p, t in timings.items())
                  + f"; busy write -> 409 in {busy_wall:.2f}s")


# ---------------------------------------------------------------- 3. scheduler modes + in-process daemon


def _client(app):
    """Local fastapi imports (as in tests/test_intel_v2.py) keep the module import block identical under any
    ruff first-party detection, whichever directory ruff runs from."""
    from fastapi.testclient import TestClient

    return TestClient(app, base_url=BASE)


def _mount(root: Path, sender, *, scheduler_mode=None, auto_scheduler=False):
    from fastapi import FastAPI

    app = FastAPI()
    mount_portfolio_routes(
        app,
        project_root=Path.cwd(),
        data_dir=root / "no-data",
        work_dir=root / "work",
        dist_dir=root / "no-dist",
        external_kill_switch_path=root / "ks.jsonl",
        demo_credentials_path=_creds_file(root),
        demo_sender=sender,
        auto_scheduler=auto_scheduler,
        scheduler_mode=scheduler_mode,
        notifier=lambda *_a: None,
    )
    return app


class SchedulerModeTests(unittest.TestCase):
    def test_modes_and_backward_compatible_default(self):
        sender = FakeOkxDemoSender(equity_usdt="10000")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.assertEqual(_mount(root / "a", sender).state.portfolio_scheduler_mode, "off")
            self.assertIsNone(_mount(root / "b", sender).state.portfolio_scheduler)
            emb = _mount(root / "c", sender, auto_scheduler=True)
            self.assertEqual(emb.state.portfolio_scheduler_mode, "embedded")
            self.assertIsNotNone(emb.state.portfolio_scheduler)
            ext = _mount(root / "d", sender, auto_scheduler=True, scheduler_mode="external")
            self.assertEqual(ext.state.portfolio_scheduler_mode, "external")
            self.assertIsNone(ext.state.portfolio_scheduler, "external: no thread even with auto_scheduler=True")
            with self.assertRaises(ValueError):
                _mount(root / "e", sender, scheduler_mode="threaded")

    def test_external_status_follows_the_daemon_heartbeat(self):
        sender = FakeOkxDemoSender(equity_usdt="10000")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            app = _mount(root, sender, scheduler_mode="external")
            with _client(app) as client:  # lifespan runs: still no thread
                sched = client.get("/api/portfolio/instances").json()["scheduler"]
                self.assertEqual(sched["mode"], "external")
                self.assertEqual((sched["daemon_alive"], sched["thread_alive"], sched["enabled"]), (False, False, False))
                store = DemoExecutionStore(root / "work")
                now = datetime.now(UTC)
                beat = {"mode": "external", "pid": 4242, "owner": True, "heartbeat_seconds": 10,
                        "last_heartbeat_at": _iso(now), "started_at": _iso(now)}
                store.kv_set(DAEMON_STATUS_KV, beat)
                store.kv_set(SCHEDULER_KV, {"last_monitor_at": _iso(now), "attempts": 0})
                sched = client.get("/api/portfolio/instances").json()["scheduler"]
                self.assertEqual((sched["daemon_alive"], sched["thread_alive"], sched["enabled"]), (True, True, True))
                self.assertEqual(sched["daemon_pid"], 4242)
                self.assertEqual(sched["last_monitor_at"], _iso(now))
                store.kv_set(DAEMON_STATUS_KV, {**beat, "last_heartbeat_at": _iso(now - timedelta(minutes=2))})
                self.assertFalse(client.get("/api/portfolio/instances").json()["scheduler"]["daemon_alive"])
                store.kv_set(DAEMON_STATUS_KV, {**beat, "owner": False, "stopped_at": _iso(now)})
                self.assertFalse(client.get("/api/portfolio/status").json()["scheduler"]["daemon_alive"])
            self.assertEqual(len(sender.requests), 0, "status reads never call OKX")

    def test_external_start_is_queued_and_the_daemon_runs_it_once(self):
        sender = FakeOkxDemoSender(equity_usdt="10000")
        with tempfile.TemporaryDirectory() as td, _fresh(), _no_daily():
            root = Path(td)
            app = _mount(root, sender, scheduler_mode="external")
            client = _client(app)
            t0 = time.monotonic()
            r = client.post("/api/portfolio/instances/donchian_ens_9/start", json={"alloc_pct": "40", "multiplier": "1"})
            self.assertLess(time.monotonic() - t0, 1.5)
            self.assertEqual(r.status_code, 200, r.text)
            body = r.json()
            self.assertTrue(body["queued_for_daemon"])
            self.assertEqual(body["request"]["trigger"], "start")
            self.assertIn("warning", body, "no daemon heartbeat yet: the user is told")
            self.assertEqual(sender.requests, [], "the web process sent nothing to OKX")
            store = DemoExecutionStore(root / "work")
            self.assertEqual(store.kv_get(RUN_REQUEST_KV)["seq"], 1)

            kw = {"project_root": Path.cwd(), "work_dir": root / "work", "data_dir": root / "no-data",
                  "kill_switch_path": root / "ks.jsonl", "credentials_path": root / "creds.json",
                  "main_bot_accounts_dir": root / "no-main", "demo_sender": sender, "once": True,
                  "install_signals": False, "log_path": root / "daemon.log"}
            self.assertEqual(run_daemon(**kw), 0)
            self.assertGreater(len(_posted(sender)), 0)
            don = client.get("/api/portfolio/instances/donchian_ens_9").json()["instance"]
            self.assertFalse(don["pending_run"])
            self.assertTrue(don["last_qty"])
            self.assertEqual(don["last_run"]["trigger"], "start", "the queued trigger label is kept")
            self.assertEqual(store.kv_get(SCHEDULER_KV)["handled_request_seq"], 1)
            status = store.kv_get(DAEMON_STATUS_KV)
            self.assertEqual((status["mode"], status["owner"]), ("external", False))
            self.assertTrue(status["stopped_at"])
            n = len(_posted(sender))
            self.assertEqual(run_daemon(**kw), 0)
            self.assertEqual(len(_posted(sender)), n, "a handled request never runs twice")
            log = (root / "daemon.log").read_text(encoding="utf-8")
            self.assertIn('"event": "daemon_started"', log)
            self.assertIn('"did": "rebalance:start:ok"', log)

    def test_one_scheduler_at_a_time_and_graceful_stop_releases_everything(self):
        sender = FakeOkxDemoSender(equity_usdt="10000")
        with tempfile.TemporaryDirectory() as td, _fresh(), _no_daily():
            root = Path(td)
            stop = threading.Event()
            kw = {"project_root": Path.cwd(), "work_dir": root / "work", "data_dir": root / "no-data",
                  "kill_switch_path": root / "ks.jsonl", "credentials_path": _creds_file(root),
                  "main_bot_accounts_dir": root / "no-main", "demo_sender": sender,
                  "tick_seconds": 0.2, "heartbeat_seconds": 0.2, "install_signals": False,
                  "log_path": root / "daemon.log"}
            codes: list[int] = []
            th = threading.Thread(target=lambda: codes.append(run_daemon(stop_event=stop, **kw)))
            th.start()
            store = DemoExecutionStore(root / "work")
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and not (store.kv_get(DAEMON_STATUS_KV) or {}).get("last_tick_at"):
                time.sleep(0.05)
            first = store.kv_get(DAEMON_STATUS_KV)
            self.assertTrue(first["owner"])
            self.assertEqual(run_daemon(once=True, **kw), EXIT_LOCK_BUSY, "second daemon refused")
            emb = _mount(root, sender, auto_scheduler=True)  # same work dir as the daemon
            self.assertFalse(emb.state.portfolio_scheduler.start(), "embedded scheduler refused beside the daemon")
            time.sleep(1.2)
            self.assertGreater(store.kv_get(DAEMON_STATUS_KV)["last_heartbeat_at"], first["last_heartbeat_at"])
            stop.set()
            th.join(15)
            self.assertEqual(codes, [0])
            final = store.kv_get(DAEMON_STATUS_KV)
            self.assertEqual((final["owner"], bool(final["stopped_at"])), (False, True))
            lock = SingleInstanceLock(root / "work" / "scheduler.lock")
            self.assertTrue(lock.acquire(), "scheduler.lock released on graceful stop")
            lock.release()
            self.assertIs(exec_lock_for(root / "work" / "portfolio_exec.lock").probe()["busy"], False)

    def test_install_task_command_is_windowless_and_unlimited(self):
        cmd = build_install_task_ps(REPO)
        self.assertIn("-m catos_lite.portfolio_daemon run --log", cmd)
        self.assertIn("pythonw.exe", cmd)
        self.assertIn("'CatOS-Portfolio-Daemon'", cmd)
        self.assertIn("-MultipleInstances IgnoreNew", cmd)
        self.assertIn("-ExecutionTimeLimit ([TimeSpan]::Zero)", cmd)
        self.assertIn("-LogonType Interactive", cmd)
        s4u = build_install_task_ps(REPO, logon_type="s4u")
        self.assertIn("-LogonType S4U -RunLevel Limited", s4u)
        self.assertNotIn("Highest", s4u)
        with self.assertRaises(ValueError):
            build_install_task_ps(REPO, logon_type="service")
        out = subprocess.run(
            [PY, "-B", "-m", "catos_lite.portfolio_daemon", "install-task", "--print-only"],
            cwd=str(REPO), capture_output=True, text=True, timeout=60, check=False,
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("Register-ScheduledTask", out.stdout)


# ---------------------------------------------------------------- 4. Kill-Switch actor


class KillSwitchActorTests(unittest.TestCase):
    def test_actor_sets(self):
        self.assertIn("catos-portfolio", shared_ks.ACTORS)
        self.assertEqual(shared_ks.CLEAR_ACTORS, frozenset({"http", "cli"}))
        self.assertEqual(odb.KILL_SWITCH_ACTOR, "catos-portfolio")

    def test_hard_daily_loss_engages_as_catos_portfolio_and_it_cannot_clear(self):
        sender = FakeOkxDemoSender(equity_usdt="10000")
        broker = OkxDemoBroker(DemoCredentials("K", "S", "P"), sender=sender, post_only_wait_s=0.0)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = DemoExecutionStore(root / "work")
            store.record_order(odb.OrderResult("own_eth_1", "ETH-USDT-SWAP", "buy", "market", D("1"), D("1"), D("3200"), ZERO, "FILLED"))
            sender.positions_contracts["ETH-USDT-SWAP"] = D("10")
            cfg = LitePortfolioConfig()
            store.get_or_update_risk_state(D("10000"), disaster_daily_loss_pct=cfg.disaster_daily_loss_pct,
                                           hard_daily_loss_pct=cfg.hard_daily_loss_pct)
            risk = store.get_or_update_risk_state(D("6800"), disaster_daily_loss_pct=cfg.disaster_daily_loss_pct,
                                                  hard_daily_loss_pct=cfg.hard_daily_loss_pct)
            self.assertTrue(risk["newly_hard_latched"])
            ks = root / "kill-switch.jsonl"
            res = emergency_flatten_instances(broker, store, config=cfg, reason="hard_daily_loss_latched",
                                              kill_switch_path=ks, engage_kill_switch=True)
            self.assertTrue(res.get("ok"), res)
            self.assertEqual(sender.positions_contracts["ETH-USDT-SWAP"], ZERO)
            rows = [json.loads(line) for line in ks.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual((rows[-1]["action"], rows[-1]["actor"]), ("engage", "catos-portfolio"))
            self.assertTrue(rows[-1]["reason"].startswith("catos-portfolio"))
            st = shared_ks.status(ks)
            self.assertEqual((st["engaged"], st["error"]), (True, None), st)
            self.assertEqual(st["engaged_record"]["actor"], "catos-portfolio")
            with self.assertRaises(shared_ks.KillSwitchError) as ctx:
                shared_ks.clear(reason="agent", actor="catos-portfolio", confirm=shared_ks.CONFIRM_WORD, path=ks)
            self.assertEqual(str(ctx.exception), "kill_switch_actor_invalid")
            with self.assertRaises(shared_ks.KillSwitchError):
                shared_ks.clear(reason="agent", actor="demo-bot", confirm=shared_ks.CONFIRM_WORD, path=ks)
            self.assertTrue(shared_ks.status(ks)["engaged"])
            shared_ks.clear(reason="user", actor="http", confirm=shared_ks.CONFIRM_WORD, path=ks)
            self.assertFalse(shared_ks.status(ks)["engaged"])


# ---------------------------------------------------------------- 5. soak guard, both modes


class SoakGuardDualModeTests(unittest.TestCase):
    NOW = datetime(2026, 12, 6, 0, 15, tzinfo=UTC)  # 08:15 Taipei, after the 08:05 run

    def _run(self, inst: dict, hist: dict, td: str, **kw) -> dict:
        next_inst = kw.pop("_next_inst", None)
        served = {"n": 0}

        def fetch(url: str) -> dict:
            if url.endswith("/api/workspace/version"):
                return {"contract": "catos.workspace.v1"}
            if url.endswith("/api/portfolio/instances"):
                served["n"] += 1
                return next_inst if (next_inst is not None and served["n"] > 1) else inst
            if url.endswith("/api/portfolio/demo/history"):
                return hist
            raise AssertionError(url)

        quiet = lambda *_a, **_k: {"ok": True, "detail": "mock"}
        root = Path(td)
        return guard.run_once(
            base_url="http://127.0.0.1:9", state_dir=root / "state", attestations_path=root / "att.jsonl",
            dev_pause_path=root / "dev-pause.lock", now_utc=self.NOW, allow_autostart=False,
            fetch_json=fetch, local_notify=quiet, remote_notify=quiet, **kw,
        )

    def _external(self, inst: dict, *, hb_age_s: float, alive: bool) -> dict:
        inst = json.loads(json.dumps(inst))
        inst["scheduler"].update({"mode": "external", "daemon_alive": alive, "thread_alive": alive, "enabled": alive,
                                  "daemon_pid": 777, "last_heartbeat_at": _iso(self.NOW - timedelta(seconds=hb_age_s))})
        return inst

    def test_embedded_and_external_healthy_both_pass_6_of_6(self):
        inst, hist = _healthy_payloads()
        for label, payload in (("embedded", inst), ("external", self._external(inst, hb_age_s=8, alive=True))):
            with tempfile.TemporaryDirectory() as td:
                res = self._run(payload, hist, td)
                self.assertEqual(res["status"], "ok", (label, res["findings"]))
                invs = res["evaluation"]["invariants"]
                self.assertEqual(sum(1 for v in invs.values() if v.get("passed")), 6, (label, invs))
                self.assertTrue(res["attestation_written"], label)

    def test_stale_daemon_is_its_own_finding_not_server_unreachable(self):
        inst, hist = _healthy_payloads()
        stale = self._external(inst, hb_age_s=600, alive=False)
        with tempfile.TemporaryDirectory() as td:
            res = self._run(stale, hist, td)
            keys = [f["key"] for f in res["findings"]]
            self.assertEqual(res["status"], "problem")
            self.assertIn("portfolio_daemon_stale_or_down", keys)
            self.assertNotIn("server_unreachable", keys)
            self.assertNotIn("invariant:5_monitor_fresh", keys, "one alert per cause")
            self.assertFalse(res["evaluation"]["invariants"]["5_monitor_fresh"]["passed"])
        # alive flag but heartbeat silent for 10 minutes (hung host) is also stale
        with tempfile.TemporaryDirectory() as td:
            res = self._run(self._external(inst, hb_age_s=600, alive=True), hist, td)
            self.assertIn("portfolio_daemon_stale_or_down", [f["key"] for f in res["findings"]])

    def test_daemon_autostart_is_opt_in_and_recovers(self):
        inst, hist = _healthy_payloads()
        stale = self._external(inst, hb_age_s=600, alive=False)
        healthy = self._external(inst, hb_age_s=1, alive=True)
        calls: list[int] = []

        def starter() -> dict:
            calls.append(1)
            return {"ok": True, "pid": 777}

        with tempfile.TemporaryDirectory() as td:
            res = self._run(stale, hist, td, daemon_autostart_fn=starter)
            self.assertEqual(calls, [], "default: never launches anything")
            self.assertIn("portfolio_daemon_stale_or_down", [f["key"] for f in res["findings"]])
        with tempfile.TemporaryDirectory() as td:
            res = self._run(stale, hist, td, daemon_autostart=True, daemon_autostart_fn=starter, _next_inst=healthy)
            self.assertEqual(calls, [1])
            self.assertEqual(res["status"], "ok", res["findings"])
            self.assertTrue(res["daemon_autostart_event"]["ok"])

    def test_rebalance_in_progress_defers_the_check_instead_of_false_alarm(self):
        inst, hist = _healthy_payloads(mismatch=True)  # mid-run snapshot: shares not yet saved
        inst = self._external(inst, hb_age_s=3, alive=True)
        inst["exec_lock"] = {"busy": True, "purpose": "rebalance:daily", "pid": 777,
                             "acquired_at": _iso(self.NOW - timedelta(seconds=40))}
        with tempfile.TemporaryDirectory() as td:
            res = self._run(inst, hist, td)
            self.assertEqual(res["status"], "ok", res["findings"])
            self.assertEqual(res["deferred"]["reason"], "exec_in_progress")
            self.assertIsNone(res["evaluation"])
            self.assertFalse(res["attestation_written"])
        inst["exec_lock"]["acquired_at"] = _iso(self.NOW - timedelta(minutes=30))  # stuck: evaluated again
        with tempfile.TemporaryDirectory() as td:
            res = self._run(inst, hist, td)
            self.assertIsNone(res["deferred"])
            self.assertIn("invariant:2_reconcile_exact", [f["key"] for f in res["findings"]])


# ---------------------------------------------------------------- 6. real two-process E2E


class _FakeOkxHttp:
    """Local loopback HTTP Fake OKX shared by the daemon and web processes (state lives in this test)."""

    def __init__(self, fake: FakeOkxDemoSender | None = None) -> None:
        self.fake = fake if fake is not None else FakeOkxDemoSender(equity_usdt="10000")
        self.gate = threading.Lock()
        self.slow_s = 0.0
        # hold mode: order POSTs park until the test releases them (a rebalance stuck mid-chase on OKX)
        self.hold = threading.Event()
        self.order_waiting = threading.Event()
        self.release = threading.Event()
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _do(self) -> None:
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else b""
                if outer.slow_s:
                    time.sleep(outer.slow_s)
                if self.command == "POST" and self.path == "/api/v5/trade/order" and outer.hold.is_set():
                    outer.order_waiting.set()
                    outer.release.wait(90)
                with outer.gate:
                    try:
                        status, raw = outer.fake.send(self.command, self.path, dict(self.headers.items()), body)
                    except ConnectionAbortedError:
                        # A fault script may commit a fill and lose the HTTP reply.
                        self.close_connection = True
                        return
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            do_GET = _do
            do_POST = _do

            def log_message(self, *_a) -> None:
                return

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = int(self.server.server_address[1])
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True)
        self.thread.start()

    def order_posts(self) -> list[dict]:
        with self.gate:
            return [r["payload"] for r in self.fake.requests if r["target"] == "/api/v5/trade/order" and r["method"] == "POST"]

    def position_qty(self) -> dict[str, Decimal]:
        """Open contracts per instrument on the fake exchange (non-zero only)."""
        with self.gate:
            out = {}
            for inst, c in self.fake.positions_contracts.items():
                if c != ZERO:
                    out[inst] = c
            return out

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


def _get(url: str, timeout: float = 5.0) -> tuple[int, dict]:
    try:
        with urllib.request.urlopen(urllib.request.Request(url), timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        with e:  # close the error response (no ResourceWarning)
            return e.code, json.loads(e.read().decode("utf-8") or "{}")


def _post(url: str, payload: dict, timeout: float = 10.0) -> tuple[int, dict]:
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        with e:  # close the error response (no ResourceWarning)
            return e.code, json.loads(e.read().decode("utf-8") or "{}")


def _wait(cond, timeout: float, what: str, step: float = 0.1):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = cond()
        if last:
            return last
        time.sleep(step)
    raise AssertionError(f"timeout waiting for {what} (last={last!r})")


class DualProcessE2ETests(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.okx = _FakeOkxHttp()
        self.work = self.root / "work"
        self.ks = self.root / "ks" / "kill-switch.jsonl"
        self.ks.parent.mkdir(parents=True)
        self.cred = _creds_file(self.root)
        self.procs: list[subprocess.Popen] = []
        self.env = {**os.environ, "PYTHONPATH": str(REPO), "PYTHONIOENCODING": "utf-8"}
        for k in ("CATOS_PORTFOLIO_SCHEDULER_MODE", "CATOS_KILL_SWITCH", "CATOS_LITE_DATA_DIR",
                  "CATOS_PORTFOLIO_DEMO_CREDENTIALS", "CATOS_OKX_DEMO_ACCOUNTS"):
            self.env.pop(k, None)

    def tearDown(self) -> None:
        for p in self.procs:
            _kill_tree(p)
        self.okx.close()
        time.sleep(0.2)
        self.td.cleanup()

    def _common(self) -> list[str]:
        return ["--fake-okx-port", str(self.okx.port), "--work-dir", str(self.work),
                "--data-dir", str(self.root / "no-data"), "--kill-switch", str(self.ks),
                "--credentials", str(self.cred), "--main-bot-accounts-dir", str(self.root / "no-main")]

    def _spawn(self, args: list[str], name: str) -> subprocess.Popen:
        with (self.root / f"{name}.out").open("a", encoding="utf-8") as out:
            p = subprocess.Popen([PY, "-B", *args], cwd=str(REPO), env=self.env, stdout=out, stderr=subprocess.STDOUT)
        self.procs.append(p)
        return p

    def _daemon(self) -> subprocess.Popen:
        return self._spawn(["tests/portfolio_phase_b_launcher.py", "daemon", *self._common(),
                            "--log", str(self.root / "daemon.log"), "--tick-seconds", "0.5",
                            "--heartbeat-seconds", "0.5"], "daemon")

    def _web(self) -> tuple[subprocess.Popen, str]:
        port = _free_port()
        p = self._spawn(["tests/portfolio_phase_b_launcher.py", "web", *self._common(), "--port", str(port),
                         "--scratch", str(self.root / "scratch")], "web")
        base = f"http://127.0.0.1:{port}"

        def ready():
            try:
                return _get(f"{base}/api/portfolio/health", 2.0)[0] == 200
            except (OSError, urllib.error.URLError):
                return False

        _wait(ready, 60, "web process ready", 0.25)
        return p, base

    def _sched(self, base: str) -> dict:
        return _get(f"{base}/api/portfolio/instances")[1]["scheduler"]

    def _instance(self, base: str, sid: str) -> dict:
        return _get(f"{base}/api/portfolio/instances/{sid}")[1]["instance"]

    def _store(self) -> DemoExecutionStore:
        return DemoExecutionStore(self.work)

    def test_web_and_daemon_in_separate_processes(self):
        try:
            self._scenario()
        except BaseException:
            for name in ("daemon.log", "daemon.out", "web.out"):
                p = self.root / name
                if p.exists():
                    tail = p.read_text(encoding="utf-8", errors="replace").splitlines()[-25:]
                    print(f"\n----- {name} (tail) -----\n" + "\n".join(tail))
            raise

    def _scenario(self) -> None:
        t_start = time.monotonic()
        daemon = self._daemon()
        _wait(lambda: (self._store().kv_get(DAEMON_STATUS_KV) or {}).get("owner"), 60, "daemon heartbeat")

        # (a) single writer: a second daemon (the real CLI) refuses to start on scheduler.lock
        second = subprocess.run(
            [PY, "-B", "-m", "catos_lite.portfolio_daemon", "run", *self._common()[2:], "--once", "--no-notify",
             "--log", str(self.root / "second.log")],
            cwd=str(REPO), env=self.env, capture_output=True, text=True, timeout=120, check=False,
        )
        self.assertEqual(second.returncode, EXIT_LOCK_BUSY, second.stdout + second.stderr)
        self.assertIn("scheduler_lock_busy", (self.root / "second.log").read_text(encoding="utf-8"))

        web, base = self._web()
        sched = _wait(lambda: (s := self._sched(base)).get("daemon_alive") and s, 30, "daemon_alive on /instances")
        self.assertEqual(sched["mode"], "external")
        self.assertTrue(sched["thread_alive"])
        daemon_pid = sched["daemon_pid"]  # the interpreter's pid (the venv launcher's child), not Popen.pid
        self.assertNotEqual(daemon_pid, os.getpid())

        # (b) start from the web: saved + queued, returns at once; the daemon trades it within seconds
        t0 = time.monotonic()
        code, body = _post(f"{base}/api/portfolio/instances/donchian_ens_9/start", {"alloc_pct": "40", "multiplier": "1"})
        queued_wall = time.monotonic() - t0
        self.assertEqual(code, 200, body)
        self.assertTrue(body["queued_for_daemon"])
        self.assertTrue(body["daemon_alive"])
        self.assertLess(queued_wall, 2.0)
        t0 = time.monotonic()
        _wait(lambda: str(_get(f"{base}/api/portfolio/status")[1]["exec_lock"].get("purpose") or "").startswith("rebalance:start")
              or self._instance(base, "donchian_ens_9").get("last_run"), 10, "daemon picked the queued run up", 0.05)
        pickup_s = time.monotonic() - t0
        self.assertLess(pickup_s, 3.0, "picked up within a few ticks")
        don = _wait(lambda: (i := self._instance(base, "donchian_ens_9")).get("last_run") and not i["pending_run"] and i,
                    30, "daemon ran the queued start")
        takeover_s = time.monotonic() - t0
        self.assertTrue(don["last_run"]["ok"], don["last_run"])
        self.assertEqual(don["last_run"]["trigger"], "start")
        self.assertTrue(don["last_qty"])
        self.assertGreater(len(self.okx.order_posts()), 0)

        def reconciled():
            inst = _get(f"{base}/api/portfolio/instances")[1]
            hist = _get(f"{base}/api/portfolio/demo/history")[1]
            ev = guard.evaluate_invariants(inst, hist, now_utc=datetime.now(UTC))
            return ev["invariants"]["2_reconcile_exact"]["passed"] and ev

        ev = _wait(reconciled, 20, "three-way reconciliation OKX == ledger == strategy shares")
        self.assertGreater(ev["invariants"]["2_reconcile_exact"]["instruments"], 0)

        # (c) cross-process exec lock: the daemon is mid-rebalance (its order is parked on OKX), web writes get
        # 409, reads stay fast
        self.okx.hold.set()
        code, body = _post(f"{base}/api/portfolio/instances/xsmom_14d_stagger7/start", {"alloc_pct": "25", "multiplier": "1"})
        self.assertEqual(code, 200, body)
        self.assertTrue(self.okx.order_waiting.wait(60), "daemon reached an order of the xsmom run")
        status_mid = _get(f"{base}/api/portfolio/status")[1]
        self.assertIs(status_mid["exec_lock"].get("busy"), True, status_mid)
        self.assertTrue(str(status_mid["exec_lock"].get("purpose", "")).startswith("rebalance:start"), status_mid)
        t0 = time.monotonic()
        code409, busy = _post(f"{base}/api/portfolio/instances/donchian_ens_9/pause", {})
        busy_wall = time.monotonic() - t0
        self.assertEqual(code409, 409, busy)
        self.assertEqual(busy["code"], "portfolio_exec_lock_busy")
        self.assertIn("背景排程正在調倉中", busy["detail"])
        self.assertEqual(busy["holder"].get("pid"), daemon_pid, "the 409 names the daemon as the holder")
        read_times = []
        for _ in range(3):
            t0 = time.monotonic()
            self.assertEqual(_get(f"{base}/api/portfolio/instances")[0], 200)
            read_times.append(time.monotonic() - t0)
        self.assertLess(max(read_times), 0.5, read_times)
        self.okx.hold.clear()
        self.okx.release.set()
        xs = _wait(lambda: (i := self._instance(base, "xsmom_14d_stagger7")).get("last_run") and not i["pending_run"] and i,
                   90, "daemon finished the held rebalance")
        self.assertTrue(xs["last_run"]["ok"], xs["last_run"])
        self.assertEqual(self._instance(base, "donchian_ens_9")["state"], "running", "the refused pause did not land")
        _wait(lambda: _get(f"{base}/api/portfolio/status")[1]["exec_lock"].get("busy") is False, 30, "exec lock free")
        code, body = _post(f"{base}/api/portfolio/instances/donchian_ens_9/pause", {})
        self.assertEqual(code, 200, body)
        time.sleep(1.5)  # several daemon ticks: the daemon must not overwrite the user's change
        self.assertEqual(self._instance(base, "donchian_ens_9")["state"], "paused")
        posts = self.okx.order_posts()
        cl_ids = [p.get("clOrdId") for p in posts]
        self.assertEqual(len(cl_ids), len(set(cl_ids)), "no order was sent twice")
        _wait(reconciled, 20, "reconciled after the contended run")

        # (d) web process down: the daemon keeps beating; web back up sees it alive
        hb_before = self._store().kv_get(DAEMON_STATUS_KV)["last_heartbeat_at"]
        _kill_tree(web)
        time.sleep(2.2)
        hb_after = self._store().kv_get(DAEMON_STATUS_KV)["last_heartbeat_at"]
        self.assertGreater(hb_after, hb_before, "daemon heartbeat continued without the web process")
        self.assertIsNone(daemon.poll())
        web, base = self._web()
        self.assertTrue(_wait(lambda: self._sched(base).get("daemon_alive"), 15, "alive after web restart"))

        # (e) daemon killed: web reports it down, the soak guard says portfolio_daemon_stale_or_down (not
        # server_unreachable); a cold restart re-takes scheduler.lock and carries on
        _kill_tree(daemon)
        _wait(lambda: self._sched(base).get("daemon_alive") is False, 20, "daemon_alive False after kill")
        quiet = lambda *_a, **_k: {"ok": True, "detail": "mock"}
        g = guard.run_once(base_url=base, state_dir=self.root / "guard", attestations_path=self.root / "att.jsonl",
                           dev_pause_path=self.root / "dev-pause.lock", allow_autostart=False,
                           local_notify=quiet, remote_notify=quiet)
        gkeys = [f["key"] for f in g["findings"]]
        self.assertIn("portfolio_daemon_stale_or_down", gkeys)
        self.assertNotIn("server_unreachable", gkeys)
        self._daemon()
        sched = _wait(lambda: (s := self._sched(base)).get("daemon_alive") and s.get("daemon_pid") != daemon_pid and s,
                      60, "restarted daemon alive")
        self.assertNotEqual(sched["daemon_pid"], daemon_pid)

        # (f) Kill-Switch: the daemon flattens this engine's positions reduce-only on its next tick
        owned_before = self._store().get_owned_positions_qty()
        self.assertTrue(owned_before)
        n_posts = len(self.okx.order_posts())
        t_engage = datetime.now(UTC)
        shared_ks.engage(reason="phase-b e2e", actor="http", path=self.ks)
        _wait(lambda: not self.okx.position_qty(), 30, "OKX flat after Kill-Switch")
        flat_s = (datetime.now(UTC) - t_engage).total_seconds()
        new_posts = self.okx.order_posts()[n_posts:]
        self.assertTrue(new_posts)
        self.assertTrue(all(p.get("reduceOnly") is True for p in new_posts), new_posts)
        last_em = _wait(lambda: (self._store().kv_get(SCHEDULER_KV) or {}).get("last_emergency"), 10, "emergency recorded")
        self.assertTrue(last_em["ok"], last_em)
        self.assertEqual(last_em["reason"], "kill_switch_engaged")
        em_at = datetime.strptime(last_em["ts"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        self.assertLessEqual((em_at - t_engage).total_seconds(), 2.0, "flatten started on the first tick after engage")
        self.assertEqual(self._store().get_owned_positions_qty(), {})

        # no database-is-locked anywhere in either process
        for name in ("daemon.log", "daemon.out", "web.out"):
            p = self.root / name
            if p.exists():
                self.assertNotIn("database is locked", p.read_text(encoding="utf-8", errors="replace"), name)
        conn = sqlite3.connect(self.work / "lite_demo.sqlite3")
        try:
            self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
        finally:
            conn.close()
        print(f"\n[phase-b e2e] queued start returned in {queued_wall:.2f}s, daemon picked it up in {pickup_s:.2f}s "
              f"and finished the run {takeover_s:.2f}s later; "
              f"busy write -> 409 in {busy_wall:.2f}s; reads during the slow run max {max(read_times) * 1000:.0f}ms; "
              f"Kill-Switch -> flat in {flat_s:.2f}s; total {time.monotonic() - t_start:.1f}s")


if __name__ == "__main__":
    unittest.main()
