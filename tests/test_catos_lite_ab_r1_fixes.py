"""R1 cross-family acceptance (codex-sol, 2026-12-08) blocker regressions B1-B11 + observation 1.

Each test replays the deterministic failure scenario of the R1 report
(``omnikit-status/CatOS/reports/2026-12-08-實盤前工程包-ab跨家獨立驗收-r1.md``) and asserts the fixed behaviour.
Isolation: temp dirs, temp SQLite, in-memory Fake OKX, temp Kill-Switch files; nothing touches C:\\dev\\CatOS,
outputs/core-portfolio, port 8770, a real OKX account or any credential.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlparse

from catos import kill_switch as ks
from catos_lite import demo_instances as di
from catos_lite import okx_demo_broker as odb
from catos_lite import portfolio_runtime as pr
from catos_lite.api import mount_portfolio_routes
from catos_lite.config import LitePortfolioConfig
from catos_lite.ledger import DAY_MS
from catos_lite.okx_demo_broker import DemoBrokerError, DemoExecutionStore, OrderResult
from catos_lite.portfolio_daemon import run_daemon
from catos_lite.process_lock import ExecLock
from catos_lite.reconciler import ReconcileConfig, RiskState, reconcile_targets
from catos_lite.strategies import TargetAllocation
from tests import test_catos_lite_phase_a as phase_a
from tests import test_catos_lite_phase_b as phase_b
from tests.test_catos_lite_cut2 import FakeOkxDemoSender
from tests.test_portfolio_soak_guard import _healthy_payloads

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "tools") not in sys.path:
    sys.path.insert(0, str(REPO / "tools"))
import portfolio_soak_guard as guard

D = Decimal
BTC = "BTC-USDT-SWAP"
ETH = "ETH-USDT-SWAP"
XS = "xsmom_14d_stagger7"
_creds_file = phase_b._creds_file
_fresh = phase_b._fresh
_no_daily = phase_b._no_daily
_posted = phase_b._posted
_instances = phase_a._instances


def _runtime(root: Path, sender) -> pr.PortfolioRuntime:
    return pr.PortfolioRuntime(
        project_root=Path.cwd(), work_dir=root / "work", data_dir=root / "no-data",
        kill_switch_path=root / "ks.jsonl", approvals_path=root / "local-approvals.jsonl",
        demo_credentials_path=_creds_file(root), main_bot_accounts_dir=root / "no-main", demo_sender=sender,
    )


def _web(root: Path, sender):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    mount_portfolio_routes(
        app, project_root=Path.cwd(), work_dir=root / "work", data_dir=root / "no-data",
        external_kill_switch_path=root / "ks.jsonl", demo_credentials_path=_creds_file(root),
        main_bot_accounts_dir=root / "no-main", demo_sender=sender, dist_dir=root / "no-dist",
        auto_scheduler=False, scheduler_mode="external", notifier=lambda *_: None,
    )
    return TestClient(app, base_url="http://testserver.invalid"), app.state.portfolio_runtime


def _daemon(root: Path, sender) -> int:
    return run_daemon(
        project_root=Path.cwd(), work_dir=root / "work", data_dir=root / "no-data", kill_switch_path=root / "ks.jsonl",
        credentials_path=root / "creds.json", main_bot_accounts_dir=root / "no-main", demo_sender=sender,
        once=True, install_signals=False, log_path=root / "daemon.log", notifier=lambda *_: None,
    )


def _own(store: DemoExecutionStore, iid: str, side: str, qty: str, px: str) -> None:
    store.record_order(OrderResult("seed_" + iid.replace("-", ""), iid, side, "market", D(qty), D(qty), D(px), D(0), "FILLED"))


def _market(day: datetime, flip: bool) -> dict:
    out = phase_a._xs_market(0, flip=flip)
    out["day_ms"] = int(day.timestamp() * 1000) // DAY_MS * DAY_MS
    out["as_of_utc"] = day.strftime("%Y-%m-%d")
    out["day_slot"] = out["day_ms"] // DAY_MS % 7
    return out


def _run(root: Path, broker, store, cfg, snapshot, *, dry: bool = False, now: datetime | None = None) -> dict:
    return di.rebalance_instances(
        broker, store, config=cfg, market_snap=snapshot, instances=di.load_instances(store, cfg),
        trigger="daily", dry_run=dry, now_utc=now, kill_switch_path=root / "ks.jsonl",
        main_bot_accounts_dir=root / "no-main",
    )


def _guard_fixture():
    return phase_b.SoakGuardDualModeTests()


# ---------------------------------------------------------------- B1


class B1RefreshRevisionTests(unittest.TestCase):
    def test_lock_free_refresh_cannot_roll_back_a_newer_post_trade_view(self):
        with tempfile.TemporaryDirectory() as td, _fresh():
            root = Path(td)
            sender = FakeOkxDemoSender(equity_usdt="10000")
            old, rebalance = _runtime(root, sender), _runtime(root, sender)
            old.refresh_account()
            di.save_instances(rebalance.demo_store, _instances(donchian_ens_9={
                "state": "running", "alloc_pct": "40", "multiplier": "1", "pending_run": True,
            }))
            captured, release = threading.Event(), threading.Event()
            errors: list[str] = []
            original = pr.fetch_account_view

            def fetch(broker):
                view = original(broker)
                if threading.current_thread().name == "older-get" and not captured.is_set():
                    captured.set()
                    if not release.wait(60):
                        raise TimeoutError("test barrier")
                return view

            def run_old():
                try:
                    old.refresh_account(wait=5)
                except (DemoBrokerError, OSError, RuntimeError, ValueError) as exc:  # pragma: no cover - reported below
                    errors.append(repr(exc))

            with mock.patch.object(pr, "fetch_account_view", fetch):
                sender.equity_usdt = "6500"  # the stale GET sees a -35% equity and no positions
                task = threading.Thread(name="older-get", target=run_old)
                task.start()
                try:
                    self.assertTrue(captured.wait(10))
                    sender.equity_usdt = "10000"
                    outcome = rebalance.instances_rebalance("manual")
                    fresh = rebalance.demo_store.kv_get(di.ACCOUNT_KV)
                    self.assertTrue(outcome["ok"], outcome.get("halt_reason"))
                    self.assertTrue(fresh["positions"] and _posted(sender))
                finally:
                    release.set()
                    task.join(30)
            self.assertEqual(errors, [])
            final = old.demo_store.kv_get(di.ACCOUNT_KV)
            self.assertEqual(
                (final["equity_usdt"], final["positions"], final["risk"]["hard_latched"]),
                (fresh["equity_usdt"], fresh["positions"], False),
            )
            self.assertFalse(old.demo_store.kv_get("hard_latched", False), "the stale -35% never reached the risk latch")
            self.assertFalse(ks.status(root / "ks.jsonl")["engaged"])

    def test_revision_compare_and_set(self):
        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td))
            r0 = store.account_rev()
            store.register_order_intent("rev_probe", BTC, "buy", "market", D("1"))
            r1 = store.account_rev()
            self.assertGreater(r1, r0, "an order intent bumps the revision")
            self.assertFalse(store.kv_set_if_rev({"probe": 1}, r0), "stale revision: nothing written")
            self.assertIsNone(store.kv_get("probe"))
            self.assertTrue(store.kv_set_if_rev({"probe": 2}, r1))
            self.assertEqual(store.kv_get("probe"), 2)
            self.assertGreater(store.account_rev(), r1)


# ---------------------------------------------------------------- B2


class B2ExecLockSidecarTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows sharing modes")
    def test_reader_blocking_os_replace_cannot_hide_a_stalled_daemon(self):
        fixture = _guard_fixture()
        now = fixture.NOW
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            lock = root / "exec.lock"
            parent = ExecLock(lock)
            with parent.hold("previous", timeout=0):
                pass
            sidecar = Path(str(lock) + ".owner.json")
            inst, hist = _healthy_payloads(mon_ts=(now - timedelta(minutes=25)).isoformat())
            inst = fixture._external(inst, hb_age_s=2, alive=True)
            child_code = (
                "from catos_lite.process_lock import ExecLock; from pathlib import Path;"
                "import sys,json; lk=ExecLock(Path(sys.argv[1]));"
                "assert lk.acquire(1.0,purpose='rebalance:daily');"
                "print(json.dumps({**lk.holder(),'published':lk.owner_published}),flush=True);"
                " sys.stdin.readline(); lk.release()"
            )
            # a reader without FILE_SHARE_DELETE keeps the sidecar open: os.replace onto it fails
            with sidecar.open("rb"), subprocess.Popen(
                [sys.executable, "-B", "-c", child_code, str(lock)], cwd=str(REPO),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
            ) as child:
                try:
                    actual = json.loads(child.stdout.readline())
                    inst["exec_lock"] = parent.probe()
                    self.assertTrue(inst["exec_lock"]["busy"])
                    lost = fixture._run(inst, hist, str(root / "lost"))
                finally:
                    child.communicate(input="\n", timeout=20)
            self.assertTrue(actual["published"], "in-place fallback published the holder despite the reader")
            self.assertEqual(inst["exec_lock"].get("purpose"), "rebalance:daily")
            self.assertIsNotNone(lost["evaluation"], "an unverifiable holder never hides a 25-minute stale monitor")
            self.assertIn("invariant:5_monitor_fresh", [f["key"] for f in lost["findings"]])

    def test_guard_busy_clock_bounds_deferral_even_without_holder_age(self):
        fixture = _guard_fixture()
        inst, _hist = _healthy_payloads(mismatch=True)  # mid-run snapshot
        inst = fixture._external(inst, hb_age_s=3, alive=True)
        inst["exec_lock"] = {"busy": True, "purpose": None, "pid": None}  # sidecar lost: held_s is null
        with tempfile.TemporaryDirectory() as td:
            state = Path(td) / "state"
            t0 = fixture.NOW
            first = guard.exec_in_progress(inst, t0, state_dir=state)
            self.assertIsNotNone(first, "fresh monitor + first sight: defer once")
            self.assertIsNone(first["held_s"])
            later = inst | {"scheduler": dict(inst["scheduler"], last_monitor_at=(t0 + timedelta(seconds=850)).strftime("%Y-%m-%dT%H:%M:%SZ"))}
            self.assertIsNotNone(guard.exec_in_progress(later, t0 + timedelta(seconds=880), state_dir=state))
            self.assertIsNone(
                guard.exec_in_progress(later, t0 + timedelta(seconds=901), state_dir=state),
                "busy for more than EXEC_DEFER_MAX_S without a break: evaluate",
            )
            idle = inst | {"exec_lock": {"busy": False}}
            self.assertIsNone(guard.exec_in_progress(idle, t0 + timedelta(seconds=950), state_dir=state))
            self.assertFalse((state / guard.EXEC_BUSY_STATE_FILE).exists(), "an idle lock clears the busy clock")
            # a known-age holder is bounded by the guard's own clock too (a sidecar that keeps a fresh time)
            inst["exec_lock"] = {"busy": True, "purpose": "rebalance:daily", "pid": 1,
                                 "acquired_at": t0.strftime("%Y-%m-%dT%H:%M:%SZ")}
            self.assertIsNotNone(guard.exec_in_progress(inst, t0, state_dir=state))
            moving = dict(inst["exec_lock"], acquired_at=(t0 + timedelta(seconds=900)).strftime("%Y-%m-%dT%H:%M:%SZ"))
            self.assertIsNone(guard.exec_in_progress(inst | {"exec_lock": moving}, t0 + timedelta(seconds=950), state_dir=state))


# ---------------------------------------------------------------- B3


class B3QueuedRequestTests(unittest.TestCase):
    def test_stop_before_tick_cancels_the_queued_start(self):
        with tempfile.TemporaryDirectory() as td, _fresh(), _no_daily():
            root = Path(td)
            sender = FakeOkxDemoSender(equity_usdt="10000")
            client, rt = _web(root, sender)
            di.save_instances(rt.demo_store, _instances(donchian_ens_9={
                "state": "running", "alloc_pct": "40", "multiplier": "1", "pending_run": False,
            }))
            self.assertEqual(_daemon(root, sender), 0)
            self.assertEqual(_posted(sender), [])
            route = "/api/portfolio/instances/core_tsmom_1d/"
            calls = [client.post(route + "start", json={"alloc_pct": "20", "multiplier": "1"}),
                     client.post(route + "pause"), client.post(route + "stop", json={"mode": "keep"})]
            self.assertEqual([r.status_code for r in calls], [200] * 3, [r.text for r in calls])
            self.assertFalse(rt.peek_instances()["core_tsmom_1d"]["pending_run"])
            self.assertEqual(_daemon(root, sender), 0)
            st = rt.demo_store.kv_get(di.SCHEDULER_KV)
            self.assertEqual(_posted(sender), [], "a stale start never trades the other strategies")
            self.assertEqual(st["handled_request_seq"], 1, "the stale request is consumed")

    def test_pause_alone_revokes_start_and_leaves_no_pending_retry(self):
        with tempfile.TemporaryDirectory() as td, _fresh(), _no_daily():
            root = Path(td)
            sender = FakeOkxDemoSender(equity_usdt="10000")
            client, rt = _web(root, sender)
            di.save_instances(rt.demo_store, _instances(donchian_ens_9={
                "state": "running", "alloc_pct": "40", "multiplier": "1", "pending_run": False,
            }))
            route = "/api/portfolio/instances/core_tsmom_1d/"
            self.assertEqual(client.post(route + "start", json={"alloc_pct": "20", "multiplier": "1"}).status_code, 200)
            self.assertEqual(client.post(route + "pause").status_code, 200)
            self.assertEqual(_daemon(root, sender), 0)
            self.assertEqual(_posted(sender), [])

    def test_other_strategys_valid_request_survives_a_stale_one(self):
        with tempfile.TemporaryDirectory() as td, _fresh(), _no_daily():
            root = Path(td)
            sender = FakeOkxDemoSender(equity_usdt="10000")
            client, rt = _web(root, sender)
            base = "/api/portfolio/instances/"
            self.assertEqual(client.post(base + "donchian_ens_9/start", json={"alloc_pct": "40", "multiplier": "1"}).status_code, 200)
            self.assertEqual(client.post(base + "core_tsmom_1d/start", json={"alloc_pct": "20", "multiplier": "1"}).status_code, 200)
            self.assertEqual(client.post(base + "core_tsmom_1d/pause").status_code, 200)
            req = rt.demo_store.kv_get(di.RUN_REQUEST_KV)
            self.assertEqual(sorted(req["requests"]), ["donchian_ens_9"], "only the paused strategy's entry is revoked")
            self.assertEqual(_daemon(root, sender), 0)
            self.assertTrue(_posted(sender), "donchian's own queued start still runs")
            don = rt.peek_instances()["donchian_ens_9"]
            self.assertFalse(don["pending_run"])
            self.assertEqual(don["last_run"]["trigger"], "start")

    def test_in_lock_recheck_skips_a_request_made_stale_after_the_lock_free_read(self):
        with tempfile.TemporaryDirectory() as td, _fresh():
            root = Path(td)
            sender = FakeOkxDemoSender(equity_usdt="10000")
            rt = _runtime(root, sender)
            inst = _instances(core_tsmom_1d={"state": "paused", "alloc_pct": "20", "pending_run": False, "intent_rev": 2},
                              donchian_ens_9={"state": "running", "alloc_pct": "40", "pending_run": False})
            di.save_instances(rt.demo_store, inst)
            entry = {"seq": 1, "trigger": "start", "strategy_id": "core_tsmom_1d", "intent_rev": 1}
            res = rt.instances_rebalance("start", request_entries=[entry])
            self.assertTrue(res.get("stale_request"))
            self.assertEqual(_posted(sender), [])


# ---------------------------------------------------------------- B4


class B4PartialFillShortfallTests(unittest.TestCase):
    def test_partially_filled_then_cancelled_order_counts(self):
        now = datetime.now(UTC)
        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td))
            for cid, kind, qty, px, fee, state in (
                ("mkr091", "post_only", "9", "100", "18", "CANCELED"),
                ("mkrr2091", "post_only", "0", "0", "0", "CANCELED"),
                ("chs091", "market", "1", "100", "0.01", "FILLED"),
            ):
                requested = D(qty) if kind == "market" else D("10")  # Chase only the remaining unit.
                store.register_order_intent(cid, BTC, "buy", kind, requested, ref_px=D("100" if cid.startswith("chs") else "99"))
                store.record_order(OrderResult(cid, BTC, "buy", kind, requested, D(qty), D(px), D(fee), state))
            orders = store.get_history(limit=20)["orders"]
            metrics = guard.compute_implementation_shortfall(orders, {BTC: "100"}, today_taipei=guard._taipei_day(now), now_utc=now)
            self.assertFalse(metrics["passed"])
            self.assertEqual(D(metrics["avg_fee_bps"]), D("180.10"))
            self.assertEqual(metrics["filled_count"], 2)
            self.assertEqual(metrics["maker_attempts"], 1, "a mkrr re-quote is the same leg")
            self.assertEqual(D(metrics["total_notional_usdt"]), D("1000.00"))
            self.assertIsNotNone(metrics["exec_slippage_bps"])
            # the same ledger row twice is still counted once
            twice = guard.compute_implementation_shortfall(orders + orders[:1], {BTC: "100"}, today_taipei=guard._taipei_day(now), now_utc=now)
            self.assertEqual(twice["filled_count"], 2)


# ---------------------------------------------------------------- B5 / B11 (ADL)


class _PagedAdlSender(FakeOkxDemoSender):
    """OKX-style newest-first pages of ``limit`` bills, ``after`` = older than that billId."""

    def __init__(self, rows: list[dict], **kw):
        super().__init__(**kw)
        self.rows = rows  # newest first, numeric billIds descending

    def send(self, method, target, headers, body):
        if target.startswith("/api/v5/account/bills") and "type=9" in target:
            self.requests.append({"method": method, "target": target, "headers": dict(headers), "payload": {}})
            q = parse_qs(urlparse(target).query)
            limit = int(q.get("limit", ["100"])[0])
            after = q.get("after", [None])[0]
            rows = [r for r in self.rows if after is None or int(r["billId"]) < int(after)]
            return 200, json.dumps({"code": "0", "data": rows[:limit]}).encode()
        return super().send(method, target, headers, body)


def _adl_setup(td: str, rows: list[dict], sender_cls=None):
    sender = (sender_cls or phase_a._AdlSender)(rows, equity_usdt="10000")
    broker = odb.OkxDemoBroker(phase_a._creds(), sender=sender, post_only_wait_s=0.0)
    store = DemoExecutionStore(Path(td))
    store.record_order(OrderResult("own_btc_s", BTC, "sell", "market", D("0.05"), D("0.05"), D("60000"), D(0), "FILLED"))
    di.save_instances(store, _instances(
        xsmom_14d_stagger7={"state": "paused", "alloc_pct": "30", "last_qty": {BTC: "-0.03"}, "last_marks": {BTC: "60000"}},
        core_tsmom_1d={"state": "paused", "alloc_pct": "30", "last_qty": {BTC: "-0.02"}, "last_marks": {BTC: "60000"}},
    ))
    sender.positions_contracts[BTC] = D("-3")
    return sender, broker, store


def _adl_run(broker, store, *, dry: bool = False) -> dict:
    cfg = LitePortfolioConfig()
    with mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
        return di.rebalance_instances(
            broker, store, config=cfg, market_snap=phase_a._xs_market(0, flip=False),
            instances=di.load_instances(store, cfg), trigger="daily", dry_run=dry,
        )


def _ms(dt: datetime) -> str:
    return str(int(dt.timestamp() * 1000))


class B5AdlBindingTests(unittest.TestCase):
    ADL = phase_a.AdlReconciliationTests.ADL

    def test_bill_older_than_the_position_cannot_resolve_a_new_gap(self):
        with tempfile.TemporaryDirectory() as td:
            bill = dict(self.ADL, billId="old-unrelated-adl", ts=_ms(datetime.now(UTC) - timedelta(days=1)))
            sender, broker, store = _adl_setup(td, [bill])
            out = _adl_run(broker, store)
            self.assertIn(BTC, out["isolated_insts"])
            self.assertEqual(store.get_external_adjustments(), [])
            self.assertEqual(store.get_owned_positions_qty()[BTC], D("-0.05"))
            self.assertFalse([p for p in _posted(sender) if p["instId"] == BTC])

    def test_bill_direction_must_shrink_our_position(self):
        with tempfile.TemporaryDirectory() as td:
            later = _ms(datetime.now(UTC) + timedelta(seconds=5))
            for sub_type in ("128", "125", "999"):  # ADL sell / close long / unknown on a SHORT position
                bill = dict(self.ADL, billId=f"dir-{sub_type}", subType=sub_type, ts=later)
                sub = Path(td) / sub_type
                sub.mkdir()
                _sender, broker, store = _adl_setup(str(sub), [bill])
                out = _adl_run(broker, store)
                self.assertIn(BTC, out["isolated_insts"], sub_type)
                self.assertEqual(store.get_external_adjustments(), [], sub_type)

    def test_bill_inside_the_position_still_reconciles(self):
        with tempfile.TemporaryDirectory() as td:
            bill = dict(self.ADL, billId="fresh-adl", subType="126", ts=_ms(datetime.now(UTC) + timedelta(seconds=5)))
            _sender, broker, store = _adl_setup(td, [bill])
            out = _adl_run(broker, store)
            self.assertEqual(out["isolated_insts"], [])
            self.assertEqual(store.get_owned_positions_qty(), {BTC: D("-0.03")})

    def test_position_start_resets_after_flat(self):
        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td))
            store.record_order(OrderResult("a1", BTC, "sell", "market", D("1"), D("1"), D("1"), D(0), "FILLED"))
            store.record_order(OrderResult("a2", BTC, "buy", "market", D("1"), D("1"), D("1"), D(0), "FILLED"))
            self.assertNotIn(BTC, store.position_starts_ms())
            store.record_order(OrderResult("a3", BTC, "buy", "market", D("1"), D("1"), D("1"), D(0), "FILLED"))
            self.assertIn(BTC, store.position_starts_ms())


class B11AdlTruncationTests(unittest.TestCase):
    def _rows(self, n: int, btc_at: dict[int, str]) -> list[dict]:
        base = datetime.now(UTC) + timedelta(hours=1)
        rows = []
        for i in range(n):  # i = 0 newest
            inst = BTC if i in btc_at else ETH
            rows.append({
                "billId": str(900000 - i), "type": "9", "subType": "127", "instId": inst,
                "sz": btc_at.get(i, "1"), "px": "61000", "ts": _ms(base - timedelta(seconds=i)),
                "balChg": "0", "pnl": "0", "fee": "0",
            })
        return rows

    def test_truncated_bill_read_keeps_the_instrument_isolated(self):
        with tempfile.TemporaryDirectory() as td:
            rows = self._rows(301, {0: "1", 1: "1", 300: "1"})  # 2 contracts visible on pages 1-3, 1 on page 4
            sender, broker, store = _adl_setup(td, rows, sender_cls=_PagedAdlSender)
            bills = broker.get_position_adjustment_bills()
            self.assertTrue(bills.truncated)
            self.assertEqual(len(bills), 300)
            out = _adl_run(broker, store)
            self.assertIn(BTC, out["isolated_insts"])
            self.assertFalse([a for a in store.get_external_adjustments() if a["status"] == "applied"])
            self.assertEqual(store.get_owned_positions_qty()[BTC], D("-0.05"))
            self.assertFalse([p for p in _posted(sender) if p["instId"] == BTC])
            self.assertTrue(any(e["detail"].get("kind") == "adl_truncated" for e in store.get_history(limit=40)["events"]))

    def test_complete_read_still_reconciles(self):
        with tempfile.TemporaryDirectory() as td:
            rows = self._rows(40, {0: "1", 1: "1"})
            _sender, broker, store = _adl_setup(td, rows, sender_cls=_PagedAdlSender)
            self.assertFalse(broker.get_position_adjustment_bills().truncated)
            out = _adl_run(broker, store)
            self.assertEqual(out["isolated_insts"], [])
            self.assertEqual(store.get_owned_positions_qty(), {BTC: D("-0.03")})


# ---------------------------------------------------------------- B6


class B6StaleXsmomTests(unittest.TestCase):
    def test_stale_xsmom_snapshot_cannot_place_orders(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sender = FakeOkxDemoSender(equity_usdt="10000")
            broker = odb.OkxDemoBroker(phase_a._creds(), sender=sender, post_only_wait_s=0.0)
            store = DemoExecutionStore(root)
            cfg = LitePortfolioConfig(rebalance_buffer_pct=D(0), single_coin_dir_cap_pct=D(50), max_total_short_pct=D(200))
            di.save_instances(store, _instances(xsmom_14d_stagger7={"state": "running", "alloc_pct": "60", "multiplier": "1"}))
            now = datetime(2026, 12, 8, 2, tzinfo=UTC)
            new, old = _market(now - timedelta(days=1), True), _market(now - timedelta(days=2), False)
            self.assertEqual(odb.check_market_signal_freshness(old, now_utc=now), (True, "ok"))
            first = _run(root, broker, store, cfg, new, now=now)
            self.assertTrue(first["ok"], first.get("halt_reason"))
            saved = store.kv_get(di.XSMOM_KV)
            before = len(_posted(sender))
            self.assertGreater(before, 0)
            dry = _run(root, broker, store, cfg, old, dry=True, now=now)
            self.assertTrue(dry["stale_market_snapshot"])
            second = _run(root, broker, store, cfg, old, now=now)
            self.assertEqual(_posted(sender)[before:], [])
            self.assertFalse(second["ok"])
            self.assertEqual(second["halt_reason"], "stale_xsmom_market_snapshot")
            self.assertEqual(store.kv_get(di.XSMOM_KV), saved)
            self.assertEqual(di.stale_signal_reason(saved, new), None)


# ---------------------------------------------------------------- B7


class B7DryRunAdlTests(unittest.TestCase):
    def test_dry_run_never_commits_adl(self):
        now = datetime.now(UTC)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bill = dict(phase_a.AdlReconciliationTests.ADL, billId="valid-dry-adl", ts=_ms(now + timedelta(seconds=2)))
            sender, broker, store = _adl_setup(td, [bill])
            cfg = LitePortfolioConfig()
            before = store.get_owned_positions_qty()[BTC]
            rev = store.account_rev()
            out = _run(root, broker, store, cfg, _market(now, False), dry=True, now=now)
            self.assertTrue(out["dry_run"])
            self.assertEqual(_posted(sender), [])
            self.assertEqual(store.get_external_adjustments(), [], "dry run records nothing")
            self.assertEqual(store.get_owned_positions_qty()[BTC], before)
            shares = sum((D(i["last_qty"].get(BTC, 0)) for i in di.load_instances(store, cfg).values()), D(0))
            self.assertEqual(shares, before)
            self.assertEqual(store.account_rev(), rev)
            self.assertEqual(out["isolated_insts"], [], "the dry plan projects the ADL instead of isolating")
            self.assertFalse([p for p in out["planned_orders"] if p["inst_id"] == BTC], "projection: no re-buy of the ADL'd size")
            # the real run then records and splits it in one write
            real = _adl_run(broker, store)
            self.assertTrue(real["ok"], real.get("halt_reason"))
            adj = store.get_external_adjustments()
            self.assertEqual([(a["status"], a["shares_applied"]) for a in adj], [("applied", 1)])
            shares = sum((D(i["last_qty"].get(BTC, 0)) for i in di.load_instances(store, cfg).values()), D(0))
            self.assertEqual(shares, store.get_owned_positions_qty()[BTC])


# ---------------------------------------------------------------- B8


class B8ShortCapTests(unittest.TestCase):
    def test_hard_short_cap_reduction_skips_the_trade_buffer(self):
        now = datetime.now(UTC)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sender = FakeOkxDemoSender(equity_usdt="10000")
            broker = odb.OkxDemoBroker(phase_a._creds(), sender=sender, post_only_wait_s=0.0)
            store = DemoExecutionStore(root)
            cfg = LitePortfolioConfig(single_coin_dir_cap_pct=D(55))
            _own(store, BTC, "sell", "0.06", "60000")
            sender.positions_contracts[BTC] = D("-6")
            di.save_instances(store, _instances(core_tsmom_1d={"state": "running", "alloc_pct": "40", "multiplier": "1",
                                                              "last_qty": {BTC: "-0.06"}, "last_marks": {BTC: "60000"}}))
            with mock.patch.object(di, "single_strategy_targets", return_value=({BTC: D("-4000")}, {BTC: "TAKER"})):
                out = _run(root, broker, store, cfg, _market(now, False), now=now)
            self.assertTrue(out["ok"], out.get("halt_reason"))
            exposure = abs(sender.positions_contracts[BTC] * D("0.01") * D("60000")) / D("10000") * 100
            self.assertLessEqual(exposure, cfg.max_total_short_pct)
            self.assertNotIn(f"{BTC}:within_buffer", out["skipped"])
            self.assertEqual(out["short_cap"]["scaled"], ["BTC"])
            self.assertEqual(out["short_cap"]["scaled_insts"], [BTC])

    def test_frozen_legs_over_the_cap_report_and_block_new_shorts(self):
        cfg = LitePortfolioConfig()
        inst = _instances(core_tsmom_1d={"state": "paused", "alloc_pct": "30", "last_qty": {BTC: "-0.07"},
                                         "last_marks": {BTC: "60000"}})
        cap_out: dict = {}
        di.build_instance_targets(cfg, _market(datetime.now(UTC), False), equity_usdt=D("10000"),
                                  marks={BTC: D("60000")}, instances=inst, cap_out=cap_out)
        self.assertTrue(cap_out["short_cap"]["breach_unavoidable"])
        sender = FakeOkxDemoSender(equity_usdt="10000")
        broker = odb.OkxDemoBroker(phase_a._creds(), sender=sender, post_only_wait_s=0.0)
        rs = RiskState(taipei_day="2026-12-08", day_baseline_equity=D("10000"))
        targets = [TargetAllocation(ETH, D("-1000"), "TAKER", "directional_3core", "")]
        blocked = reconcile_targets(broker, targets, config=ReconcileConfig(run_key="t", dry_run=True, block_short_increase=True), risk_state=rs)
        self.assertEqual(blocked.planned_orders, [])
        self.assertIn(f"{ETH}:short_cap_blocked_increase", blocked.skipped)
        free = reconcile_targets(broker, targets, config=ReconcileConfig(run_key="t2", dry_run=True), risk_state=rs)
        self.assertEqual([p.side for p in free.planned_orders], ["sell"])

    def test_unavoidable_breach_is_reported_by_the_run(self):
        now = datetime.now(UTC)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sender = FakeOkxDemoSender(equity_usdt="10000")
            broker = odb.OkxDemoBroker(phase_a._creds(), sender=sender, post_only_wait_s=0.0)
            store = DemoExecutionStore(root)
            _own(store, BTC, "sell", "0.07", "60000")
            sender.positions_contracts[BTC] = D("-7")
            di.save_instances(store, _instances(core_tsmom_1d={"state": "paused", "alloc_pct": "30",
                                                              "last_qty": {BTC: "-0.07"}, "last_marks": {BTC: "60000"}}))
            out = _run(root, broker, store, LitePortfolioConfig(single_coin_dir_cap_pct=D(55)), _market(now, False), now=now)
            self.assertTrue(out["short_cap_breach_unavoidable"])
            self.assertTrue(any(a.startswith("short_cap_breach_unavoidable") for a in out["alerts"]))
            self.assertFalse([p for p in _posted(sender) if p["side"] == "sell"], "no new short while over the cap")


# ---------------------------------------------------------------- B9


class B9HardLatchKillSwitchTests(unittest.TestCase):
    def test_flat_engine_hard_latch_from_http_refresh_engages_shared_switch(self):
        with tempfile.TemporaryDirectory() as td, _no_daily():
            root = Path(td)
            sender = FakeOkxDemoSender(equity_usdt="10000")
            client, rt = _web(root, sender)
            sender.positions_contracts[BTC] = D("0.02")  # foreign position only
            di.save_instances(rt.demo_store, _instances(core_tsmom_1d={"state": "running", "alloc_pct": "35"}))
            self.assertEqual(client.post("/api/portfolio/account/refresh").status_code, 200)
            sender.equity_usdt = "6500"
            hard = client.post("/api/portfolio/account/refresh").json()["account"]["risk"]
            self.assertTrue(hard["newly_hard_latched"])
            self.assertTrue(ks.status(root / "ks.jsonl")["engaged"], "engaged right at the refresh")
            scheduler = rt.build_scheduler(mode="external", notifier=lambda *_: None)
            first = datetime.now(UTC)
            for step in (0, 5, 10):
                scheduler.tick(first + timedelta(minutes=step))
            sender.equity_usdt = "9500"  # recovered inside the 10% soft line; rearm still blocked only by Kill-Switch
            rearm = client.post("/api/portfolio/demo/rearm", json={"confirm_text": "解除日損鎖定"})
            self.assertEqual(rearm.status_code, 409)
            self.assertEqual(sender.positions_contracts[BTC], D("0.02"))
            self.assertEqual(_posted(sender), [])
            ks.clear(reason="user reviewed", actor="http", confirm=ks.CONFIRM_WORD, path=root / "ks.jsonl")
            ok = client.post("/api/portfolio/demo/rearm", json={"confirm_text": "解除日損鎖定"})
            self.assertEqual(ok.status_code, 200, ok.text)
            self.assertFalse(rt.demo_store.kv_get("hard_latched"))

    def test_failed_shared_write_stays_pending_retries_every_tick_and_blocks_rearm(self):
        with tempfile.TemporaryDirectory() as td, _no_daily():
            root = Path(td)
            sender = FakeOkxDemoSender(equity_usdt="10000")
            client, rt = _web(root, sender)
            di.save_instances(rt.demo_store, _instances(core_tsmom_1d={"state": "running", "alloc_pct": "35"}))
            self.assertEqual(client.post("/api/portfolio/account/refresh").status_code, 200)
            sender.equity_usdt = "6500"
            with mock.patch.object(odb, "_engage_shared_kill_switch_record", return_value=("engage_failed:OSError", None)):
                client.post("/api/portfolio/account/refresh")
                self.assertTrue(rt.demo_store.kv_get("hard_latched"))
                self.assertTrue(rt.demo_store.kv_get(odb.HARD_KS_PENDING_KV))
                self.assertFalse(ks.status(root / "ks.jsonl")["engaged"])
                sender.equity_usdt = "9000"
                blocked = client.post("/api/portfolio/demo/rearm", json={"confirm_text": "解除日損鎖定"})
                self.assertEqual(blocked.status_code, 409, "never re-armed without the shared switch event")
            scheduler = rt.build_scheduler(mode="external", notifier=lambda *_: None)
            scheduler.tick(datetime.now(UTC))
            self.assertTrue(ks.status(root / "ks.jsonl")["engaged"], "the next tick writes the pending switch")
            self.assertFalse(rt.demo_store.kv_get(odb.HARD_KS_PENDING_KV))
            self.assertEqual(client.post("/api/portfolio/demo/rearm", json={"confirm_text": "解除日損鎖定"}).status_code, 409)

    def test_own_position_hard_refresh_flattens_own_only_and_rearm_409(self):
        with tempfile.TemporaryDirectory() as td, _no_daily():
            root = Path(td)
            sender = FakeOkxDemoSender(equity_usdt="10000")
            client, rt = _web(root, sender)
            _own(rt.demo_store, ETH, "buy", "1", "3000")
            sender.positions_contracts.update({ETH: D("10"), BTC: D("0.02")})
            di.save_instances(rt.demo_store, _instances(core_tsmom_1d={
                "state": "running", "alloc_pct": "35", "last_qty": {ETH: "1"}, "last_marks": {ETH: "3000"},
            }))
            self.assertEqual(client.post("/api/portfolio/account/refresh").status_code, 200)
            sender.equity_usdt = "6500"
            self.assertTrue(client.post("/api/portfolio/account/refresh").json()["account"]["risk"]["newly_hard_latched"])
            rt.build_scheduler(mode="external", notifier=lambda *_: None).tick()
            posts = _posted(sender)
            self.assertEqual(sender.positions_contracts[ETH], D(0))
            self.assertEqual(sender.positions_contracts[BTC], D("0.02"))
            self.assertTrue(posts and all(p.get("reduceOnly") and p["instId"] == ETH for p in posts))
            sender.equity_usdt = "9000"
            self.assertEqual(client.post("/api/portfolio/demo/rearm", json={"confirm_text": "解除日損鎖定"}).status_code, 409)


# ---------------------------------------------------------------- B10


class B10MonitorSuccessTests(unittest.TestCase):
    def test_monitor_errors_cannot_mint_a_healthy_attestation(self):
        fixture = _guard_fixture()
        now = fixture.NOW
        inst, hist = _healthy_payloads()
        with tempfile.TemporaryDirectory() as td, _no_daily():
            root = Path(td)
            rt = _runtime(root, FakeOkxDemoSender())
            store = rt.demo_store
            store.kv_set(di.SCHEDULER_KV, dict(inst["scheduler"], last_monitor_at=None))
            iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
            store.kv_set(pr.DAEMON_STATUS_KV, {"pid": os.getpid(), "owner": "review-daemon", "last_heartbeat_at": iso, "last_tick_at": iso})
            di.save_instances(store, _instances(core_tsmom_1d={"state": "running", "alloc_pct": "35"}))
            with mock.patch.object(rt, "refresh_account", side_effect=DemoBrokerError("isolated OKX balance unavailable")):
                scheduler = rt.build_scheduler(mode="external", notifier=lambda *_: None)
                results = [scheduler.tick(now - timedelta(minutes=step)) for step in (20, 15, 10, 5, 0)]
            self.assertEqual(results, ["monitor:error"] * 5)
            state = store.kv_get(di.SCHEDULER_KV)
            self.assertIsNone(state.get("last_monitor_at"), "a failed read never refreshes the success time")
            self.assertEqual(state["last_monitor_attempt_at"], iso)
            inst["scheduler"] = rt.external_scheduler_status(rt.peek_instances(), now_utc=now)
            self.assertTrue(inst["scheduler"]["daemon_alive"])
            checked = fixture._run(inst, hist, td)
            inv = checked["evaluation"]["invariants"]
            self.assertFalse(inv["5_monitor_fresh"]["passed"])
            self.assertFalse(checked["evaluation"]["all_passed"])

    def test_monitor_error_fails_even_with_a_fresh_success_time(self):
        fixture = _guard_fixture()
        inst, hist = _healthy_payloads()
        inst["scheduler"]["monitor_error"] = "OKX 50001"
        with tempfile.TemporaryDirectory() as td:
            res = fixture._run(inst, hist, td)
            self.assertFalse(res["evaluation"]["invariants"]["5_monitor_fresh"]["passed"])

    def test_success_moves_ok_time_and_cadence_follows_attempts(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = DemoExecutionStore(root)
            calls: list[int] = []
            sched = di.PortfolioScheduler(
                work_dir=root, get_store=lambda: store,
                get_instances=lambda: _instances(core_tsmom_1d={"state": "running"}),
                run_rebalance=lambda t: {"ok": True}, refresh_account=lambda: calls.append(1) or {},
            )
            t0 = datetime(2026, 12, 8, 6, tzinfo=UTC)
            with _no_daily():
                self.assertEqual(sched.tick(t0), "monitor:ok")
                self.assertIsNone(sched.tick(t0 + timedelta(minutes=2)))
            st = store.kv_get(di.SCHEDULER_KV)
            self.assertEqual(st["last_monitor_ok_at"], st["last_monitor_at"])
            self.assertEqual(len(calls), 1)


# ---------------------------------------------------------------- observation 1


class Obs1EmergencyNotifyThrottleTests(unittest.TestCase):
    def test_emergency_backend_exception_keeps_the_30_minute_throttle(self):
        now = datetime(2026, 12, 8, 2, tzinfo=UTC)
        with tempfile.TemporaryDirectory() as td, _no_daily():
            root = Path(td)
            rt = _runtime(root, FakeOkxDemoSender())
            _own(rt.demo_store, ETH, "buy", "1", "3200")
            ks.engage(path=root / "ks.jsonl", actor="http", reason="isolated acceptance")
            alerts: list = []
            scheduler = rt.build_scheduler(mode="external", notifier=lambda title, body: alerts.append((title, body)))
            with mock.patch.object(rt, "emergency_flatten", side_effect=OSError("isolated OKX connection down")) as calls:
                out = [scheduler.tick(now + timedelta(minutes=n)) for n in (0, 1, 2)]
                self.assertEqual(calls.call_count, 3)
                self.assertEqual(len(alerts), 1)
                scheduler.tick(now + timedelta(minutes=31))
                self.assertEqual(len(alerts), 2, "one reminder after 30 minutes")
            self.assertEqual(out, ["emergency:kill_switch_engaged:error"] * 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
