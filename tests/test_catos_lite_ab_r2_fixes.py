"""R2 cross-family acceptance (Gemini 4 Carbon high, 2026-12-08) blocker regressions R2-B1..R2-B4 + Obs-R2-1/2.

Each blocker test replays the deterministic failure scenario of the R2 report
(``omnikit-status/CatOS/reports/2026-12-08-實盤前工程包-ab跨家獨立驗收-r2.md``, section 3 and the appendix
``BlockerReproductionTests``) and asserts the fixed behaviour, plus the edges around each fix.
Isolation: temp dirs, temp SQLite, in-memory Fake OKX, temp Kill-Switch files; nothing touches C:\\dev\\CatOS,
outputs/core-portfolio, port 8770, a real OKX account or any credential.
"""

from __future__ import annotations

import shutil
import sqlite3
import sys
import tempfile
import threading
import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest import mock

from catos import kill_switch as ks
from catos_lite import demo_instances as di
from catos_lite import okx_demo_broker as odb
from catos_lite import portfolio_runtime as pr
from catos_lite.api import mount_portfolio_routes
from catos_lite.config import LitePortfolioConfig
from catos_lite.ledger import DAY_MS, MarketSeriesStore
from catos_lite.okx_demo_broker import DemoBrokerError, DemoExecutionStore, OrderResult
from catos_lite.strategy_approval import verify_folder_strategy
from tests import test_catos_lite_phase_a as phase_a
from tests import test_catos_lite_phase_b as phase_b
from tests.test_catos_lite_cut2 import FakeOkxDemoSender
from tests.test_portfolio_soak_guard import _healthy_payloads

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "tools") not in sys.path:
    sys.path.insert(0, str(REPO / "tools"))
import portfolio_soak_guard as guard

D = Decimal
ZERO = D("0")
BTC = "BTC-USDT-SWAP"
ETH = "ETH-USDT-SWAP"
_creds_file = phase_b._creds_file
_no_daily = phase_b._no_daily
_posted = phase_b._posted
_instances = phase_a._instances
REARM_WORD = "解除日損鎖定"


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


def _market(day: datetime, flip: bool) -> dict:
    out = phase_a._xs_market(0, flip=flip)
    out["day_ms"] = int(day.timestamp() * 1000) // DAY_MS * DAY_MS
    out["as_of_utc"] = day.strftime("%Y-%m-%d")
    out["day_slot"] = out["day_ms"] // DAY_MS % 7
    return out


def _ms(dt: datetime) -> str:
    return str(int(dt.timestamp() * 1000))


def _broker(sender) -> odb.OkxDemoBroker:
    return odb.OkxDemoBroker(phase_a._creds(), sender=sender, post_only_wait_s=0.0)


def _run(root: Path, broker, store, cfg, snapshot, *, dry: bool = False, now: datetime | None = None,
         trigger: str = "daily") -> dict:
    return di.rebalance_instances(
        broker, store, config=cfg, market_snap=snapshot, instances=di.load_instances(store, cfg),
        trigger=trigger, dry_run=dry, now_utc=now, kill_switch_path=root / "ks.jsonl",
        main_bot_accounts_dir=root / "no-main",
    )


def _db_dump(store: DemoExecutionStore) -> dict[str, list[tuple]]:
    """Every row of every table (the whole lite_demo.sqlite3), for exact before/after comparison."""
    conn = sqlite3.connect(str(store.db_path))
    try:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        return {t: sorted(tuple(map(str, row)) for row in conn.execute(f'SELECT * FROM "{t}"')) for t in tables}
    finally:
        conn.close()


def _file_state(path: Path) -> bytes | None:
    return path.read_bytes() if path.exists() else None


def _shares_sum(store: DemoExecutionStore, cfg: LitePortfolioConfig, iid: str) -> Decimal:
    return sum((D(str(i["last_qty"].get(iid, "0"))) for i in di.load_instances(store, cfg).values()), ZERO)


# ---------------------------------------------------------------- R2-B1


class R2B1RearmRevisionTests(unittest.TestCase):
    def test_stale_lock_free_refresh_cannot_roll_back_rearm_or_reengage_switch(self):
        """Report R2-B1 reproduction: a daemon refresh sampled 6500 U before the re-arm, writes after it."""
        with tempfile.TemporaryDirectory() as td, _no_daily():
            root = Path(td)
            sender = FakeOkxDemoSender(equity_usdt="10000")
            client, rt_web = _web(root, sender)
            rt_daemon = _runtime(root, sender)
            self.assertEqual(client.post("/api/portfolio/account/refresh").status_code, 200)
            sender.equity_usdt = "6500"
            self.assertEqual(client.post("/api/portfolio/account/refresh").status_code, 200)
            self.assertTrue(rt_web.demo_store.kv_get("hard_latched"))
            self.assertTrue(ks.status(root / "ks.jsonl")["engaged"])

            sampled, proceed = threading.Event(), threading.Event()
            orig_fetch = pr.fetch_account_view
            fetched_equities: list[str] = []

            def slow_daemon_fetch(broker):
                view = orig_fetch(broker)
                if threading.current_thread().name == "daemon-monitor":
                    fetched_equities.append(str(view.get("equity_usdt")))
                    if not sampled.is_set():
                        sampled.set()
                        proceed.wait(30)
                return view

            t = threading.Thread(name="daemon-monitor", target=lambda: rt_daemon.refresh_account(wait=10))
            with mock.patch.object(pr, "fetch_account_view", slow_daemon_fetch):
                t.start()
                self.assertTrue(sampled.wait(10))
                rev_before_rearm = rt_web.demo_store.account_rev()
                sender.equity_usdt = "9500"
                ks.clear(reason="equity recovered", actor="http", confirm=ks.CONFIRM_WORD, path=root / "ks.jsonl")
                rearm = client.post("/api/portfolio/demo/rearm", json={"confirm_text": REARM_WORD})
                self.assertEqual(rearm.status_code, 200, rearm.text)
                self.assertEqual(rearm.json()["account_rev"], rev_before_rearm + 1, "re-arm bumps the revision")
                self.assertFalse(rt_web.demo_store.kv_get("hard_latched"))
                proceed.set()
                t.join(15)
            self.assertFalse(t.is_alive())

            store = rt_web.demo_store
            self.assertFalse(store.kv_get("hard_latched"), f"re-arm rolled back: {store.kv_get(di.ACCOUNT_KV)}")
            self.assertFalse(store.kv_get("disaster_latched"))
            self.assertFalse(ks.status(root / "ks.jsonl")["engaged"], "stale snapshot re-engaged the switch")
            self.assertEqual(len(fetched_equities), 2, "the stale 6500 view was dropped and the account read again")
            self.assertEqual(D(fetched_equities[0]), D("6500"))
            self.assertEqual(D(store.kv_get(di.ACCOUNT_KV)["equity_usdt"]), D("9500"))

    def test_clear_is_one_transaction_with_revision_bump(self):
        now = datetime(2026, 12, 8, 3, tzinfo=UTC)
        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td))
            cfg = LitePortfolioConfig()
            store.get_or_update_risk_state(D("10000"), disaster_daily_loss_pct=cfg.disaster_daily_loss_pct,
                                           hard_daily_loss_pct=cfg.hard_daily_loss_pct, now_utc=now)
            store.get_or_update_risk_state(D("6500"), disaster_daily_loss_pct=cfg.disaster_daily_loss_pct,
                                           hard_daily_loss_pct=cfg.hard_daily_loss_pct, now_utc=now)
            store.kv_set_many({"hard_ks_engaged": True, "hard_ks_record_id": "r1"})
            self.assertTrue(store.kv_get("hard_latched"))
            rev0 = store.account_rev()
            before = _db_dump(store)
            # refused (still -35%): nothing written at all, revision unchanged (the transaction rolled back)
            with self.assertRaises(DemoBrokerError):
                store.clear_disaster_latch(D("6500"), disaster_daily_loss_pct=cfg.disaster_daily_loss_pct, now_utc=now)
            self.assertEqual(_db_dump(store), before)
            self.assertEqual(store.account_rev(), rev0)
            out = store.clear_disaster_latch(D("9500"), disaster_daily_loss_pct=cfg.disaster_daily_loss_pct, now_utc=now)
            self.assertEqual(out["account_rev"], rev0 + 1)
            self.assertEqual(store.account_rev(), rev0 + 1)
            for key in ("disaster_latched", "hard_latched", "hard_ks_engaged", "hard_ks_pending"):
                self.assertFalse(store.kv_get(key), key)
            self.assertIsNone(store.kv_get("hard_ks_record_id"))
            self.assertEqual(store.kv_get("day_baseline_equity"), "10000.000000", "same-day baseline kept")
            ev = store.get_history(limit=5)["events"][0]
            self.assertIn("手動解除", ev["title"])
            self.assertEqual(ev["detail"]["account_rev"], rev0 + 1)

    def test_refresh_started_before_clear_is_stale_by_revision(self):
        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td))
            rev = store.account_rev()
            store.clear_disaster_latch(D("10000"))
            self.assertFalse(store.kv_set_if_rev({"probe": 1}, rev), "a pre-clear revision can no longer write")
            self.assertIsNone(store.kv_get("probe"))


# ---------------------------------------------------------------- R2-B2


class R2B2DryRunZeroWriteTests(unittest.TestCase):
    def test_dry_run_on_hard_breach_writes_nothing_anywhere(self):
        """Report R2-B2 reproduction (+ every table and the shared switch file)."""
        now = datetime(2026, 12, 8, 3, tzinfo=UTC)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sender = FakeOkxDemoSender(equity_usdt="10000")
            broker, store = _broker(sender), DemoExecutionStore(root)
            cfg = LitePortfolioConfig()
            di.save_instances(store, _instances(core_tsmom_1d={"state": "running", "alloc_pct": "30"}))
            store.get_or_update_risk_state(D("10000"), disaster_daily_loss_pct=cfg.disaster_daily_loss_pct,
                                           hard_daily_loss_pct=cfg.hard_daily_loss_pct, now_utc=now)
            store.register_order_intent("sub_probe_1", BTC, "buy", "post_only", D("0.01"))
            before, rev0, ks_before = _db_dump(store), store.account_rev(), _file_state(root / "ks.jsonl")

            sender.equity_usdt = "6500"
            with self.assertRaisesRegex(odb.DemoBrokerError, "未確認終態"):
                _run(root, broker, store, cfg, _market(now - timedelta(days=1), False), dry=True, now=now,
                     trigger="manual")
            self.assertEqual(_db_dump(store), before)
            sender.orders_by_cl["sub_probe_1"] = {
                "instId": BTC, "clOrdId": "sub_probe_1", "side": "buy", "state": "canceled", "accFillSz": "0",
            }
            out = _run(root, broker, store, cfg, _market(now - timedelta(days=1), False), dry=True, now=now,
                       trigger="manual")
            self.assertTrue(out["dry_run"])
            self.assertTrue(out["hard_latched"], "the dry plan shows the hard line it would latch")
            self.assertEqual(out["halt_reason"], "hard_daily_loss_latched")
            self.assertEqual(store.account_rev(), rev0)
            self.assertEqual(_db_dump(store), before, "dry run changed lite_demo.sqlite3")
            self.assertEqual(_file_state(root / "ks.jsonl"), ks_before, "dry run touched the shared Kill-Switch")
            self.assertFalse(store.kv_get("hard_latched", False))
            self.assertEqual(_posted(sender), [])

    def test_dry_run_projects_resolved_fills_and_matches_the_real_plan(self):
        """An unresolved order of ours that OKX shows filled: the dry run projects the fill (no foreign gap,
        no write) and plans exactly what the real run then plans after recording it."""
        now = datetime.now(UTC)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sender = FakeOkxDemoSender(equity_usdt="10000")
            broker, store = _broker(sender), DemoExecutionStore(root)
            cfg = LitePortfolioConfig(rebalance_buffer_pct=D(0), single_coin_dir_cap_pct=D(50))
            store.register_order_intent("mkr_landed_1", BTC, "sell", "post_only", D("0.02"))
            sender.orders_by_cl["mkr_landed_1"] = {
                "instId": BTC, "clOrdId": "mkr_landed_1", "side": "sell", "state": "filled",
                "accFillSz": "2", "avgPx": "60000", "fee": "-0.05", "feeCcy": "USDT",
            }
            sender.positions_contracts[BTC] = D("-2")
            di.save_instances(store, _instances(core_tsmom_1d={"state": "running", "alloc_pct": "20", "multiplier": "1"}))
            before = _db_dump(store)
            with mock.patch.object(di, "single_strategy_targets", return_value=({BTC: D("-2400")}, {BTC: "TAKER"})):
                dry = _run(root, broker, store, cfg, _market(now, False), dry=True, now=now)
                self.assertEqual(_db_dump(store), before)
                self.assertEqual(dry["isolated_insts"], [], "the projected fill explains the OKX position")
                self.assertEqual(store.get_unresolved_orders()[0]["cl_ord_id"], "mkr_landed_1", "still unwritten")
                real = _run(root, broker, store, cfg, _market(now, False), now=now)
            self.assertTrue(real["ok"], real.get("halt_reason"))
            dry_plan = [(p["inst_id"], p["side"], p["qty"]) for p in dry["planned_orders"]]
            real_plan = [(p["inst_id"], p["side"], p["qty"]) for p in real["planned_orders"]]
            self.assertEqual(dry_plan, real_plan)
            self.assertTrue(real_plan, "the scenario plans a trade")
            self.assertEqual(store.get_unresolved_orders(), [], "the real run recorded the fill")

    def test_dry_run_freshness_and_stress_paths_leave_no_event(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sender = FakeOkxDemoSender(equity_usdt="10000")
            broker, store = _broker(sender), DemoExecutionStore(root)
            cfg = LitePortfolioConfig()
            di.save_instances(store, _instances(core_tsmom_1d={"state": "running", "alloc_pct": "30"}))
            before = _db_dump(store)
            with self.assertRaises(DemoBrokerError):  # 30-day-old signal: refused, but no audit row from a dry run
                _run(root, broker, store, cfg, _market(datetime.now(UTC) - timedelta(days=30), False), dry=True)
            self.assertEqual(_db_dump(store), before)
            # the real run still writes its audit event
            with self.assertRaises(DemoBrokerError):
                _run(root, broker, store, cfg, _market(datetime.now(UTC) - timedelta(days=30), False))
            self.assertTrue(any("新鮮度" in e["title"] for e in store.get_history(limit=10)["events"]))

    def test_peek_projection_matches_the_persisting_transition(self):
        now = datetime(2026, 12, 8, 3, tzinfo=UTC)
        cfg = LitePortfolioConfig()
        for eq in ("10000", "8500", "7900", "6900"):
            with tempfile.TemporaryDirectory() as td:
                store = DemoExecutionStore(Path(td))
                store.get_or_update_risk_state(D("10000"), disaster_daily_loss_pct=cfg.disaster_daily_loss_pct,
                                               hard_daily_loss_pct=cfg.hard_daily_loss_pct, now_utc=now)
                before = _db_dump(store)
                peek = store.peek_risk_state(D(eq), disaster_daily_loss_pct=cfg.disaster_daily_loss_pct,
                                             hard_daily_loss_pct=cfg.hard_daily_loss_pct, now_utc=now)
                self.assertEqual(_db_dump(store), before, eq)
                real = store.get_or_update_risk_state(D(eq), disaster_daily_loss_pct=cfg.disaster_daily_loss_pct,
                                                      hard_daily_loss_pct=cfg.hard_daily_loss_pct, now_utc=now)
                for key in ("taipei_day", "day_baseline_equity", "dd_pct", "disaster_latched", "hard_latched",
                            "newly_latched", "newly_hard_latched"):
                    self.assertEqual(peek[key], real[key], f"{eq}:{key}")


# ---------------------------------------------------------------- R2-B3


class R2B3AdlHalfCommitTests(unittest.TestCase):
    def _setup(self, td: str, bill_id: str):
        now = datetime.now(UTC)
        bill = dict(phase_a.AdlReconciliationTests.ADL, billId=bill_id, subType="126", ts=_ms(now + timedelta(seconds=5)))
        sender = phase_a._AdlSender([bill], equity_usdt="10000")
        broker, store = _broker(sender), DemoExecutionStore(Path(td))
        store.record_order(OrderResult("own_btc_s", BTC, "sell", "market", D("0.05"), D("0.05"), D("60000"), ZERO, "FILLED"))
        di.save_instances(store, _instances(
            xsmom_14d_stagger7={"state": "paused", "alloc_pct": "30", "last_qty": {BTC: "-0.03"}, "last_marks": {BTC: "60000"}},
            core_tsmom_1d={"state": "paused", "alloc_pct": "30", "last_qty": {BTC: "-0.02"}, "last_marks": {BTC: "60000"}},
        ))
        sender.positions_contracts[BTC] = D("-3")  # OKX ADL bought back 2 contracts (0.02 BTC)
        return now, sender, broker, store

    def test_preflight_blocker_after_adl_record_splits_shares_in_the_same_write(self):
        """Report R2-B3 reproduction: ADL recorded, then an unrelated foreign order blocks the run (twice)."""
        with tempfile.TemporaryDirectory() as td:
            now, sender, broker, store = self._setup(td, "half-commit-adl")
            sender.pending_orders.append({"instId": ETH, "ordId": "991", "clOrdId": "foreign_ord_1"})
            cfg = LitePortfolioConfig()
            with mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
                for _ in range(2):
                    with self.assertRaises(DemoBrokerError):
                        di.rebalance_instances(broker, store, config=cfg, market_snap=_market(now, False),
                                               instances=di.load_instances(store, cfg), trigger="daily")
                    owned = store.get_owned_positions_qty()[BTC]
                    self.assertEqual(owned, D("-0.03"))
                    self.assertEqual(_shares_sum(store, cfg, BTC), owned, "OKX == owned == sum(shares)")
                    adj = store.get_external_adjustments()
                    self.assertEqual([(a["bill_id"], a["status"], a["shares_applied"]) for a in adj],
                                     [("half-commit-adl", "applied", 1)])
                inst = di.load_instances(store, cfg)
                # the 0.02 BTC ADL is split pro rata in whole lots: 0.012 off the 0.03 share, 0.008 off the 0.02 one
                self.assertEqual(D(inst["xsmom_14d_stagger7"]["last_qty"][BTC]), D("-0.018"))
                self.assertEqual(D(inst["core_tsmom_1d"]["last_qty"][BTC]), D("-0.012"))
                # blocker gone: the next real run neither re-splits nor re-records the bill
                sender.pending_orders.clear()
                res = di.rebalance_instances(broker, store, config=cfg, market_snap=_market(now, False),
                                             instances=di.load_instances(store, cfg), trigger="daily")
            self.assertTrue(res["ok"], res.get("halt_reason"))
            self.assertEqual(_shares_sum(store, cfg, BTC), store.get_owned_positions_qty()[BTC])
            self.assertEqual(len(store.get_external_adjustments()), 1)

    def test_earlier_unsplit_adl_is_caught_up_once_by_any_exit(self):
        """A bill a crashed earlier run recorded but never split is split once, also on the stale-signal exit."""
        with tempfile.TemporaryDirectory() as td:
            now, _sender, broker, store = self._setup(td, "orphan-adl")
            cfg = LitePortfolioConfig()
            pf = odb.preflight_demo_account(broker, cfg, store=store, sync_adjustments=True)  # records, no split
            self.assertEqual(pf["position_adjustments"]["applied"][0]["bill_ids"], ["orphan-adl"])
            self.assertEqual(store.get_external_adjustments(pending_shares_only=True)[0]["bill_id"], "orphan-adl")
            self.assertEqual(_shares_sum(store, cfg, BTC), D("-0.05"), "the half-committed starting state")
            store.kv_set(di.XSMOM_KV, {"signal_day_ms": _market(now, False)["day_ms"] + DAY_MS, "tranches": []})
            res = _run(Path(td), broker, store, cfg, _market(now, False), now=now)
            self.assertTrue(res.get("stale_market_snapshot"), res)
            self.assertEqual(_shares_sum(store, cfg, BTC), D("-0.03"))
            self.assertEqual(store.get_external_adjustments(pending_shares_only=True), [])
            res2 = _run(Path(td), broker, store, cfg, _market(now, False), now=now)
            self.assertTrue(res2.get("stale_market_snapshot"))
            self.assertEqual(_shares_sum(store, cfg, BTC), D("-0.03"), "never split twice")

    def test_min_roundtrip_test_never_records_adl(self):
        with tempfile.TemporaryDirectory() as td:
            _now, _sender, broker, store = self._setup(td, "roundtrip-adl")
            cfg = LitePortfolioConfig()
            res = odb.run_demo_min_roundtrip_test(broker, store, inst_id="DOGE-USDT-SWAP",
                                                  kill_switch_path=Path(td) / "ks.jsonl",
                                                  main_bot_accounts_dir=Path(td) / "no-main")
            self.assertEqual(res["open_order"]["state"], "FILLED")
            self.assertEqual(store.get_external_adjustments(), [], "the test order path never records ADL")
            self.assertEqual(store.get_owned_positions_qty()[BTC], D("-0.05"))
            self.assertEqual(_shares_sum(store, cfg, BTC), D("-0.05"), "ledger and shares stay in step")


# ---------------------------------------------------------------- R2-B4


class R2B4HeldShortCapTests(unittest.TestCase):
    def _setup(self, td: str, *, contracts: str = "-6", spot_btc: str | None = None):
        root = Path(td)
        sender = FakeOkxDemoSender(equity_usdt="10000")
        broker, store = _broker(sender), DemoExecutionStore(root)
        qty = abs(D(contracts)) * D("0.01")
        store.record_order(OrderResult("seed_btc_short", BTC, "sell", "market", qty, qty, D("60000"), ZERO, "FILLED"))
        sender.positions_contracts[BTC] = D(contracts)
        last_qty = {BTC: str(-qty)}
        if spot_btc is not None:
            store.record_order(OrderResult("seed_btc_spot", "BTC-USDT", "buy", "market", D(spot_btc), D(spot_btc),
                                           D("60000"), ZERO, "FILLED"))
            sender.spot_balances["BTC"] = D(spot_btc)
        di.save_instances(store, _instances(core_tsmom_1d={
            "state": "running", "alloc_pct": "34", "multiplier": "1", "last_qty": last_qty, "last_marks": {BTC: "60000"},
        }))
        return root, sender, broker, store

    @staticmethod
    def _short_pct(sender) -> Decimal:
        return abs(sender.positions_contracts.get(BTC, ZERO) * D("0.01") * D("60000")) / D("10000") * 100

    def test_held_drift_over_cap_forces_the_reduction_through_the_buffer(self):
        """Report R2-B4 reproduction: held 36% short, today's target 34% (within the 12% buffer)."""
        now = datetime(2026, 12, 8, 3, tzinfo=UTC)
        with tempfile.TemporaryDirectory() as td:
            root, sender, broker, store = self._setup(td)
            cfg = LitePortfolioConfig(single_coin_dir_cap_pct=D(55))
            with mock.patch.object(di, "single_strategy_targets", return_value=({BTC: D("-3400")}, {BTC: "TAKER"})):
                out = _run(root, broker, store, cfg, _market(now - timedelta(days=1), False), now=now)
            self.assertTrue(out["ok"], out.get("halt_reason"))
            self.assertLessEqual(self._short_pct(sender), cfg.max_total_short_pct)
            self.assertNotIn(f"{BTC}:within_buffer", out["skipped"])
            self.assertTrue(out["short_cap"]["held_over_cap"])
            self.assertEqual(out["short_cap"]["held_short_usdt_before"], "3600.00")
            self.assertEqual(out["short_cap"]["over_cap_reduce_insts"], [BTC])
            self.assertFalse(out["short_cap_breach_unavoidable"])
            self.assertFalse(out["short_cap"]["held_over_cap_after"])
            self.assertEqual([p["side"] for p in _posted(sender)], ["buy"], "only the legal reduction")

    def test_over_cap_blocks_new_shorts_while_reducing(self):
        now = datetime(2026, 12, 8, 3, tzinfo=UTC)
        with tempfile.TemporaryDirectory() as td:
            root, sender, broker, store = self._setup(td)
            cfg = LitePortfolioConfig(single_coin_dir_cap_pct=D(50))  # valid config: no stress reduce-only
            targets = ({BTC: D("-3000"), ETH: D("-400")}, {BTC: "TAKER", ETH: "TAKER"})
            with mock.patch.object(di, "single_strategy_targets", return_value=targets):
                out = _run(root, broker, store, cfg, _market(now - timedelta(days=1), False), now=now)
            self.assertFalse(out["stress_reduce_only"], out["stress_reject_reasons"])
            self.assertIn(f"{ETH}:short_cap_blocked_increase", out["skipped"])
            self.assertFalse([p for p in _posted(sender) if p["side"] == "sell"], "no new short while over the cap")
            self.assertEqual(sender.positions_contracts[BTC], D("-5"), "BTC reduced to the 3000 U target")
            self.assertFalse(out["short_cap_breach_unavoidable"])

    def test_unreducible_drift_is_flagged_alerted_and_logged(self):
        now = datetime(2026, 12, 8, 3, tzinfo=UTC)
        with tempfile.TemporaryDirectory() as td:
            root, sender, broker, store = self._setup(td)
            cfg = LitePortfolioConfig(single_coin_dir_cap_pct=D(55), min_trade_usdt=D("1000"))
            with mock.patch.object(di, "single_strategy_targets", return_value=({BTC: D("-3400")}, {BTC: "TAKER"})):
                out = _run(root, broker, store, cfg, _market(now - timedelta(days=1), False), now=now)
            self.assertEqual(_posted(sender), [])
            self.assertIn(f"{BTC}:below_min_trade", out["skipped"])
            self.assertTrue(out["short_cap_breach_unavoidable"])
            self.assertEqual(out["short_cap"]["held_short_usdt_after"], "3600.00")
            self.assertTrue(any(a.startswith("short_cap_breach_unavoidable:") and "held_short_after" in a
                                for a in out["alerts"]))
            kinds = [e["detail"].get("kind") for e in store.get_history(limit=20)["events"]]
            self.assertIn("short_cap_breach_unavoidable", kinds)
            self.assertIn("short_cap_held_over", kinds)

    def test_dry_run_verifies_the_projection_and_writes_nothing(self):
        now = datetime(2026, 12, 8, 3, tzinfo=UTC)
        with tempfile.TemporaryDirectory() as td:
            root, _sender, broker, store = self._setup(td)
            cfg = LitePortfolioConfig(single_coin_dir_cap_pct=D(55))
            before = _db_dump(store)
            with mock.patch.object(di, "single_strategy_targets", return_value=({BTC: D("-3400")}, {BTC: "TAKER"})):
                out = _run(root, broker, store, cfg, _market(now - timedelta(days=1), False), dry=True, now=now)
            self.assertEqual(_db_dump(store), before)
            self.assertEqual([(p["inst_id"], p["side"]) for p in out["planned_orders"]], [(BTC, "buy")])
            self.assertTrue(out["short_cap"]["held_over_cap"])
            self.assertFalse(out["short_cap"]["held_over_cap_after"], "the projected book is back within the cap")
            self.assertFalse(out["short_cap_breach_unavoidable"])

    def test_carry_hedged_short_is_not_directional(self):
        """6 contracts short but 0.02 BTC of it hedged by carry spot: directional 24%, the buffer still applies."""
        now = datetime(2026, 12, 8, 3, tzinfo=UTC)
        with tempfile.TemporaryDirectory() as td:
            root, _sender, broker, store = self._setup(td, spot_btc="0.02")
            cfg = LitePortfolioConfig(single_coin_dir_cap_pct=D(55), carry_spot_pct=D(0))
            with mock.patch.object(di, "single_strategy_targets", return_value=({BTC: D("-3400")}, {BTC: "TAKER"})):
                out = _run(root, broker, store, cfg, _market(now - timedelta(days=1), False), dry=True, now=now)
            self.assertFalse((out["short_cap"] or {}).get("held_over_cap"))
        total, per = odb.directional_short_book({BTC: D("-0.06"), "BTC-USDT": D("0.02")}, {BTC: D("60000")})
        self.assertEqual(total, D("2400.00"))
        self.assertEqual(per, {BTC: D("-2400.00")})

    def test_engine_visible_positions_never_counts_foreign_size(self):
        vis = odb.engine_visible_positions(
            {BTC: D("-0.06"), ETH: D("1"), "SOL-USDT-SWAP": D("2")},
            {BTC: D("-0.08"), ETH: D("0.5"), "SOL-USDT-SWAP": D("-1")},
        )
        self.assertEqual(vis, {BTC: D("-0.06"), ETH: D("0.5")})


# ---------------------------------------------------------------- Obs-R2-1


class ObsR21TodayOrdersTests(unittest.TestCase):
    def test_instances_payload_carries_the_whole_taipei_day(self):
        with tempfile.TemporaryDirectory() as td, _no_daily():
            root = Path(td)
            sender = FakeOkxDemoSender(equity_usdt="10000")
            client, rt = _web(root, sender)
            store = rt.demo_store
            store.record_order(OrderResult("old_yesterday", BTC, "buy", "market", D("0.01"), D("0.01"), D("60000"), ZERO, "FILLED"))
            with store._connect() as conn:
                conn.execute("UPDATE demo_orders SET ts_utc = ? WHERE cl_ord_id = 'old_yesterday'",
                             ((datetime.now(UTC) - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ"),))
            for i in range(55):
                store.record_order(OrderResult(f"mkr{i:03d}x", BTC, "buy", "post_only", D("0.01"), D("0.01"),
                                               D("60000"), D("0.01"), "FILLED"))
            body = client.get("/api/portfolio/instances").json()
            self.assertEqual(len(body["recent_orders"]), 40)
            ids = {o["cl_ord_id"] for o in body["today_orders"]}
            self.assertEqual(len(ids), 55)
            self.assertNotIn("old_yesterday", ids)
            hist = client.get("/api/portfolio/demo/history").json()
            self.assertEqual(len(hist["orders"]), 20)
            self.assertEqual(len(hist["today_orders"]), 55)

    def test_guard_daily_statistics_use_every_order_of_the_day(self):
        now = datetime(2026, 12, 6, 2, 0, tzinfo=UTC)
        inst, hist = _healthy_payloads()

        def row(cid: str, minute: int, fee: str) -> dict:
            return {"cl_ord_id": cid, "ts_utc": (now - timedelta(minutes=minute)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "inst_id": BTC, "side": "buy", "order_type": "post_only" if cid.startswith("mkr") else "market",
                    "requested_qty": "0.1", "filled_qty": "0.1", "avg_px": "60000", "fee_usdt": fee,
                    "state": "FILLED", "ref_px": "60000"}

        early = row("mkr_early_big_fee", 90, "30")
        window = [row(f"chs{i:03d}", i, "0.3") for i in range(40)]
        inst["recent_orders"] = window
        inst["today_orders"] = [*window, early]
        hist["orders"] = window[:20]
        hist["today_orders"] = [*window, early]
        res = guard.evaluate_invariants(inst, hist, now_utc=now)
        sf = res["invariants"]["6_implementation_shortfall"]
        self.assertEqual(sf["filled_count"], 41, "the early fill outside the 40-row window counts once")
        self.assertEqual(sf["maker_attempts"], 1, "the first-round maker leg is in the denominator")
        self.assertEqual(D(sf["daily_fees_usdt"]), D("42.0"))
        # an older server without ``today_orders`` keeps the previous behaviour
        inst.pop("today_orders")
        hist.pop("today_orders")
        self.assertEqual(guard.evaluate_invariants(inst, hist, now_utc=now)["invariants"]["6_implementation_shortfall"]
                         ["filled_count"], 40)

    def test_merge_dedupes_by_client_order_id_and_by_content(self):
        a = {"cl_ord_id": "x1", "v": 1}
        b = {"cl_ord_id": "x1", "v": 2}
        c = {"ts_utc": "t", "inst_id": BTC}
        self.assertEqual(guard.merge_order_rows([a, c], [b, dict(c)], None), [a, c])


# ---------------------------------------------------------------- Obs-R2-2


class ObsR22HardLatchBeforeFreshnessTests(unittest.TestCase):
    def test_persisted_hard_latch_flattens_even_with_a_stale_offline_signal(self):
        now = datetime(2026, 12, 8, 2, tzinfo=UTC)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sender = FakeOkxDemoSender(equity_usdt="10000")
            broker, store = _broker(sender), DemoExecutionStore(root)
            cfg = LitePortfolioConfig(rebalance_buffer_pct=D(0), single_coin_dir_cap_pct=D(50), max_total_short_pct=D(200))
            store.record_order(OrderResult("own_eth_l", ETH, "buy", "market", D("1"), D("1"), D("3200"), ZERO, "FILLED"))
            sender.positions_contracts[ETH] = D("10")
            di.save_instances(store, _instances(core_tsmom_1d={"state": "running", "alloc_pct": "30",
                                                              "last_qty": {ETH: "1"}, "last_marks": {ETH: "3200"}}))
            # hard latch persisted while the shared switch write is still pending (or was cleared by the user)
            store.kv_set_many({"hard_latched": True, "disaster_latched": True, "hard_ks_pending": True})
            stale = _market(now - timedelta(days=5), False)
            ok, why = odb.check_market_signal_freshness(stale, now_utc=now)
            self.assertFalse(ok, why)
            dry_before = _db_dump(store)
            dry = _run(root, broker, store, cfg, stale, dry=True, now=now, trigger="manual")
            self.assertEqual(dry["halt_reason"], "hard_daily_loss_latched")
            self.assertEqual([p["inst_id"] for p in dry["planned_orders"]], [ETH])
            self.assertEqual(_db_dump(store), dry_before)
            res = _run(root, broker, store, cfg, stale, now=now, trigger="manual")
            self.assertIsNotNone(res.get("emergency_flatten"), res)
            self.assertTrue(res["hard_latched_before_freshness_gate"])
            self.assertEqual(store.get_owned_positions_qty(), {})
            self.assertEqual(sender.positions_contracts[ETH], ZERO)
            self.assertTrue(ks.status(root / "ks.jsonl")["engaged"], "the pending shared switch was written")
            self.assertEqual(di.load_instances(store, cfg)["core_tsmom_1d"]["last_qty"], {})


# ---------------------------------------------------------------- R3 follow-ups


class R3ProjectionAndBytecodeTests(unittest.TestCase):
    def test_dry_run_hard_breach_with_resolved_unresolved_sell_matches_real_flatten(self):
        """R3 cross-case 1: hard daily loss triggered in the same run that resolves an unresolved filled sell."""
        now = datetime(2026, 12, 8, 3, tzinfo=UTC)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sender = FakeOkxDemoSender(equity_usdt="10000")
            broker, store = _broker(sender), DemoExecutionStore(root)
            cfg = LitePortfolioConfig()
            di.save_instances(store, _instances(core_tsmom_1d={"state": "running", "alloc_pct": "30"}))
            store.get_or_update_risk_state(
                D("10000"),
                disaster_daily_loss_pct=cfg.disaster_daily_loss_pct,
                hard_daily_loss_pct=cfg.hard_daily_loss_pct,
                now_utc=now,
            )
            # Ledger starts flat, with one unresolved sell intent that OKX actually filled (-2 contracts = -0.02 BTC)
            store.register_order_intent("mkr_hard_fill_1", BTC, "sell", "post_only", D("0.02"))
            sender.orders_by_cl["mkr_hard_fill_1"] = {
                "instId": BTC, "clOrdId": "mkr_hard_fill_1", "side": "sell", "state": "filled",
                "accFillSz": "2", "avgPx": "60000", "fee": "-0.05", "feeCcy": "USDT",
            }
            sender.positions_contracts[BTC] = D("-2")
            sender.equity_usdt = "6500"

            before, rev0, ks_before = _db_dump(store), store.account_rev(), _file_state(root / "ks.jsonl")
            dry = _run(root, broker, store, cfg, _market(now - timedelta(days=1), False), dry=True, now=now, trigger="manual")
            self.assertTrue(dry["dry_run"])
            self.assertTrue(dry["hard_latched"])
            self.assertEqual(dry["halt_reason"], "hard_daily_loss_latched")
            dry_plan = [(p["inst_id"], p["side"], p["qty"]) for p in dry["planned_orders"]]
            self.assertEqual(dry_plan, [(BTC, "buy", "0.02")], "dry-run hard flatten MUST include the resolved fill")
            self.assertEqual(store.account_rev(), rev0)
            self.assertEqual(_db_dump(store), before, "dry run wrote lite_demo.sqlite3")
            self.assertEqual(_file_state(root / "ks.jsonl"), ks_before, "dry run touched shared Kill-Switch")
            self.assertEqual(_posted(sender), [])

            real = _run(root, broker, store, cfg, _market(now - timedelta(days=1), False), dry=False, now=now, trigger="manual")
            self.assertTrue(real["hard_latched"])
            self.assertEqual(real["halt_reason"], "hard_daily_loss_latched")
            real_exec = [(o["inst_id"], o["side"], str(D(o["filled_qty"]).normalize())) for o in real["executed_orders"]]
            self.assertEqual(real_exec, [(BTC, "buy", "0.02")])
            self.assertEqual(dry_plan, real_exec, "dry-run plan must equal real emergency flatten execution")
            self.assertEqual(sender.positions_contracts[BTC], ZERO)
            self.assertEqual(store.get_owned_positions_qty(), {})
            self.assertTrue(ks.status(root / "ks.jsonl")["engaged"])

    def test_dry_run_first_resolved_fill_ignores_earlier_adl_bill_like_real_run(self):
        """R3 cross-case 2: first fill comes from an unresolved order, while an older same-SWAP ADL bill exists."""
        now = datetime.now(UTC)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # ADL bill occurred 10 minutes BEFORE our first opening order was ever submitted.
            early_bill = dict(
                phase_a.AdlReconciliationTests.ADL,
                billId="early-pre-open-adl",
                subType="126",
                sz="1",
                ts=_ms(now - timedelta(minutes=10)),
            )
            sender = phase_a._AdlSender([early_bill], equity_usdt="10000")
            broker, store = _broker(sender), DemoExecutionStore(root)
            cfg = LitePortfolioConfig(rebalance_buffer_pct=D(0), single_coin_dir_cap_pct=D(50))
            store.register_order_intent("mkr_first_open_1", BTC, "sell", "post_only", D("0.02"))
            sender.orders_by_cl["mkr_first_open_1"] = {
                "instId": BTC, "clOrdId": "mkr_first_open_1", "side": "sell", "state": "filled",
                "accFillSz": "2", "avgPx": "60000", "fee": "-0.05", "feeCcy": "USDT",
            }
            # Real exchange shows -1 contract (unexplained 1-contract gap); the older ADL bill MUST NOT explain it!
            sender.positions_contracts[BTC] = D("-1")
            di.save_instances(store, _instances(core_tsmom_1d={"state": "running", "alloc_pct": "20", "multiplier": "1"}))
            before, rev0, ks_before = _db_dump(store), store.account_rev(), _file_state(root / "ks.jsonl")

            with mock.patch.object(di, "single_strategy_targets", return_value=({BTC: D("-2400")}, {BTC: "TAKER"})):
                pf_dry = odb.preflight_demo_account(
                    broker, cfg, store=store, main_bot_accounts_dir=root / "no-main",
                    sync_adjustments=False, dry_run=True,
                )
                self.assertEqual(pf_dry["position_adjustments"]["ignored_pre_position"], ["early-pre-open-adl"])
                self.assertEqual(pf_dry["position_adjustments"]["applied"], [])
                self.assertEqual(pf_dry["foreign_swaps"], [BTC])
                dry = _run(root, broker, store, cfg, _market(now, False), dry=True, now=now)
                self.assertEqual(_db_dump(store), before, "dry run wrote lite_demo.sqlite3")
                self.assertEqual(store.account_rev(), rev0)
                self.assertEqual(_file_state(root / "ks.jsonl"), ks_before)
                self.assertEqual(dry["isolated_insts"], [BTC], "dry run must isolate BTC instead of misapplying pre-open ADL")

                real = _run(root, broker, store, cfg, _market(now, False), dry=False, now=now)
            self.assertEqual(real["isolated_insts"], [BTC])
            dry_plan = [(p["inst_id"], p["side"], p["qty"]) for p in dry["planned_orders"]]
            real_plan = [(p["inst_id"], p["side"], p["qty"]) for p in real["planned_orders"]]
            self.assertEqual(dry_plan, real_plan)
            self.assertEqual(dry_plan, [], "isolated BTC must not receive new orders")
            self.assertEqual(store.get_external_adjustments(), [], "pre-position ADL bill must never be recorded")

    def test_verify_folder_strategy_writes_zero_pyc_in_fresh_dir(self):
        """R3 fs_guard fix: isolated subprocess verification must pass -B and create no __pycache__/.pyc."""
        with tempfile.TemporaryDirectory() as td:
            tmp_root = Path(td)
            dst_strat = tmp_root / "strategies" / "core-tsmom-1d"
            shutil.copytree(
                REPO / "strategies" / "core-tsmom-1d",
                dst_strat,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
            self.assertFalse((dst_strat / "__pycache__").exists())
            ver = verify_folder_strategy(tmp_root, "core-tsmom-1d", MarketSeriesStore(tmp_root / "no-data"))
            self.assertTrue(ver["static_ok"], str(ver))
            self.assertTrue(ver["restart_consistent"], str(ver))
            self.assertEqual(ver["mismatch_count"], 0)
            self.assertEqual(list(dst_strat.rglob("*.pyc")), [])
            self.assertFalse((dst_strat / "__pycache__").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
