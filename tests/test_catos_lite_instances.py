"""Independent strategy instances on the OKX Demo portfolio + daily auto-rebalance scheduler (2026-12-03)."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from catos_lite import okx_demo_broker as odb
from catos_lite.api import create_lite_app
from catos_lite.broker import OrderResult
from catos_lite.config import LitePortfolioConfig
from catos_lite.demo_instances import (
    PortfolioScheduler,
    _blank_instance,
    accrue_marks,
    build_instance_targets,
    load_instances,
    record_run,
    save_instances,
    validate_params,
)
from catos_lite.ledger import MarketSeriesStore
from catos_lite.okx_demo_broker import (
    DemoCredentials,
    DemoExecutionStore,
    OkxDemoBroker,
    execute_demo_rebalance,
)
from tests.test_catos_lite_cut2 import FakeOkxDemoSender, _fresh_real_snapshot

D = Decimal
ZERO = D("0")
TPE = timezone(timedelta(hours=8))


def _instances(cfg: LitePortfolioConfig, **states: dict) -> dict[str, dict]:
    out = {sid: _blank_instance(cfg, sid) for sid in ("carry_3_spot_swap", "core_tsmom_1d", "donchian_ens_9", "xsmom_14d_stagger7")}
    for sid, patch in states.items():
        out[sid].update(patch)
    return out


def _posted(sender: FakeOkxDemoSender) -> list[dict]:
    return [r["payload"] for r in sender.requests if r["target"] == "/api/v5/trade/order" and r["method"] == "POST"]


class InstanceTargetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.store = MarketSeriesStore(data_dir=Path("__nonexistent_dir_for_synth__"))
        cls.snap = _fresh_real_snapshot(cls.store)
        cls.cfg = LitePortfolioConfig(single_coin_dir_cap_pct=D("50"), carry_spot_pct=ZERO)
        cls.marks = {
            "BTC-USDT-SWAP": D("60000"),
            "ETH-USDT-SWAP": D("3200"),
            "SOL-USDT-SWAP": D("200"),
        }

    def test_each_running_strategy_is_sized_on_its_own(self):
        """Starting a second strategy never changes the first one's size (no re-normalising)."""
        eq = D("10000")
        only_core = _instances(self.cfg, core_tsmom_1d={"state": "running", "alloc_pct": "30", "multiplier": "1"})
        both = _instances(
            self.cfg,
            core_tsmom_1d={"state": "running", "alloc_pct": "30", "multiplier": "1"},
            donchian_ens_9={"state": "running", "alloc_pct": "30", "multiplier": "1"},
        )
        va, _, _ = build_instance_targets(self.cfg, self.snap, equity_usdt=eq, marks=self.marks, instances=only_core)
        vb, _, _ = build_instance_targets(self.cfg, self.snap, equity_usdt=eq, marks=self.marks, instances=both)
        self.assertEqual(va["core_tsmom_1d"], vb["core_tsmom_1d"])
        self.assertEqual(va["donchian_ens_9"], {})
        self.assertEqual(va["xsmom_14d_stagger7"], {})
        # Doubling the multiplier doubles this strategy's legs only
        dbl = _instances(self.cfg, core_tsmom_1d={"state": "running", "alloc_pct": "30", "multiplier": "2"})
        vd, _, _ = build_instance_targets(self.cfg, self.snap, equity_usdt=eq, marks=self.marks, instances=dbl)
        for inst, v in va["core_tsmom_1d"].items():
            self.assertLessEqual(abs(vd["core_tsmom_1d"][inst] - v * 2), D("0.02"))

    def test_paused_and_keep_freeze_share_and_flatten_is_zero(self):
        eq = D("10000")
        frozen = {"last_qty": {"ETH-USDT-SWAP": "1.5"}, "last_marks": {"ETH-USDT-SWAP": "3000"}}
        for state, mode, expect in (
            ("paused", "flatten", D("4800.00")),
            ("stopped", "keep", D("4800.00")),
            ("stopped", "flatten", None),
        ):
            inst = _instances(self.cfg, donchian_ens_9={"state": state, "stop_mode": mode, **frozen})
            v, _, _ = build_instance_targets(self.cfg, self.snap, equity_usdt=eq, marks=self.marks, instances=inst)
            if expect is None:
                self.assertEqual(v["donchian_ens_9"], {}, msg=state + mode)
            else:
                self.assertEqual(v["donchian_ens_9"], {"ETH-USDT-SWAP": expect}, msg=state + mode)

    def test_single_coin_cap_only_scales_running_legs(self):
        cfg = LitePortfolioConfig(single_coin_dir_cap_pct=D("10"), carry_spot_pct=ZERO)
        eq = D("10000")
        inst = _instances(
            cfg,
            core_tsmom_1d={"state": "running", "alloc_pct": "60", "multiplier": "3"},
            xsmom_14d_stagger7={"state": "paused", "last_qty": {"BTC-USDT-SWAP": "0.05"}},
        )
        v, _, _ = build_instance_targets(cfg, self.snap, equity_usdt=eq, marks=self.marks, instances=inst)
        self.assertEqual(v["xsmom_14d_stagger7"], {"BTC-USDT-SWAP": D("3000.00")})  # frozen leg untouched
        run_btc = v["core_tsmom_1d"].get("BTC-USDT-SWAP", ZERO)
        net = run_btc + D("3000")
        self.assertLessEqual(abs(net), max(D("1000"), D("3000")) + D("0.05"))

    def test_validate_params_limits_total_allocation(self):
        inst = _instances(self.cfg, core_tsmom_1d={"state": "running", "alloc_pct": "70"})
        self.assertTrue(validate_params(inst, "donchian_ens_9", D("40"), D("1")))
        self.assertEqual(validate_params(inst, "donchian_ens_9", D("30"), D("1")), [])
        self.assertTrue(validate_params(inst, "donchian_ens_9", D("10"), D("9")))

    def test_accrue_marks_marks_virtual_share_to_market(self):
        inst = _instances(self.cfg, core_tsmom_1d={"state": "running", "last_qty": {"BTC-USDT-SWAP": "0.1"}, "last_marks": {"BTC-USDT-SWAP": "60000"}})
        accrue_marks(inst, {"BTC-USDT-SWAP": D("61000")})
        self.assertEqual(D(inst["core_tsmom_1d"]["pnl_usdt"]), D("100"))
        accrue_marks(inst, {"BTC-USDT-SWAP": D("60500")})
        self.assertEqual(D(inst["core_tsmom_1d"]["pnl_usdt"]), D("50"))


class InstanceDemoFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mstore = MarketSeriesStore(data_dir=Path("__nonexistent_dir_for_synth__"))

    def _run(self, broker, store, cfg, snap, instances, trigger="t"):
        def builder(eq, marks):
            return build_instance_targets(cfg, snap, equity_usdt=eq, marks=marks, instances=instances)

        res = execute_demo_rebalance(broker, store, config=cfg, market_snap=snap, virtual_targets_builder=builder)
        marks = {k: D(v) for k, v in res["mark_prices"].items()}
        accrue_marks(instances, marks)
        record_run(instances, res, marks, trigger=trigger)
        return res

    def test_start_pause_stop_flatten_only_touches_that_strategy(self):
        cfg = LitePortfolioConfig(carry_spot_pct=ZERO, single_coin_dir_cap_pct=D("50"))
        snap = _fresh_real_snapshot(self.mstore)
        sender = FakeOkxDemoSender(equity_usdt="10000")
        broker = OkxDemoBroker(DemoCredentials("K", "S", "P"), td_mode="cross", contract_leverage=D("3"), sender=sender, post_only_wait_s=0.0)
        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td))
            inst = _instances(cfg, donchian_ens_9={"state": "running", "alloc_pct": "40", "multiplier": "1"})
            res1 = self._run(broker, store, cfg, snap, inst)
            self.assertTrue(res1["ok"], msg=res1)
            n1 = len(_posted(sender))
            share = dict(inst["donchian_ens_9"]["last_qty"])
            self.assertTrue(share, msg=f"donchian should hold a share after start: {res1['planned_orders']}")
            self.assertEqual(inst["core_tsmom_1d"]["last_qty"], {})

            # pause: nothing traded, share kept
            inst["donchian_ens_9"]["state"] = "paused"
            res2 = self._run(broker, store, cfg, snap, inst)
            self.assertTrue(res2["ok"])
            self.assertEqual(len(_posted(sender)), n1, msg=res2["planned_orders"])
            self.assertEqual(set(inst["donchian_ens_9"]["last_qty"]), set(share))

            # stop + flatten: only reduce orders, share cleared
            inst["donchian_ens_9"].update({"state": "stopped", "stop_mode": "flatten", "pending_run": True})
            res3 = self._run(broker, store, cfg, snap, inst)
            self.assertTrue(res3["ok"])
            self.assertTrue(res3["planned_orders"])
            self.assertTrue(all(p["is_reduce"] for p in res3["planned_orders"]), msg=res3["planned_orders"])
            self.assertEqual(inst["donchian_ens_9"]["last_qty"], {})
            self.assertFalse(inst["donchian_ens_9"]["pending_run"])
            self.assertTrue(all(v == ZERO for v in sender.positions_contracts.values()), msg=sender.positions_contracts)

    def test_stop_keep_leaves_share_while_other_strategy_trades(self):
        cfg = LitePortfolioConfig(carry_spot_pct=ZERO, single_coin_dir_cap_pct=D("50"))
        snap = _fresh_real_snapshot(self.mstore)
        sender = FakeOkxDemoSender(equity_usdt="10000")
        broker = OkxDemoBroker(DemoCredentials("K", "S", "P"), td_mode="cross", contract_leverage=D("3"), sender=sender, post_only_wait_s=0.0)
        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td))
            inst = _instances(cfg, donchian_ens_9={"state": "running", "alloc_pct": "40", "multiplier": "1"})
            self.assertTrue(self._run(broker, store, cfg, snap, inst)["ok"])
            held = dict(sender.positions_contracts)
            inst["donchian_ens_9"].update({"state": "stopped", "stop_mode": "keep"})
            n = len(_posted(sender))
            res = self._run(broker, store, cfg, snap, inst)
            self.assertTrue(res["ok"])
            self.assertEqual(len(_posted(sender)), n, msg=res["planned_orders"])
            self.assertEqual(sender.positions_contracts, held)
            self.assertTrue(inst["donchian_ens_9"]["last_qty"])


class InstanceApiTests(unittest.TestCase):
    def _app(self, root: Path, sender: FakeOkxDemoSender):
        cred = root / "creds.json"
        cred.write_text(json.dumps({"api_key": "K1", "secret": "S1", "passphrase": "P1"}), encoding="utf-8")
        app = create_lite_app(
            project_root=Path.cwd(),
            data_dir=Path("__nonexistent__"),
            work_dir=root / "work",
            dist_dir=root / "no-dist",
            external_kill_switch_path=root / "no-ks.jsonl",
            demo_credentials_path=cred,
            demo_sender=sender,
        )
        return app, TestClient(app, base_url="http://127.0.0.1:8770")

    def test_auto_scheduler_starts_and_stops_with_app_lifespan(self):
        """Regression: FastAPI 0.141 dropped add_event_handler; 8770 failed to boot (2026-12-03)."""
        from fastapi import FastAPI

        from catos_lite.api import mount_portfolio_routes

        sender = FakeOkxDemoSender(equity_usdt="10000")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            app = FastAPI()
            mount_portfolio_routes(
                app,
                project_root=Path.cwd(),
                data_dir=Path("__nonexistent__"),
                work_dir=root / "work",
                dist_dir=root / "no-dist",
                external_kill_switch_path=root / "no-ks.jsonl",
                demo_credentials_path=root / "no-creds.json",
                demo_sender=sender,
                auto_scheduler=True,
                notifier=lambda *_a: None,
            )
            sched = app.state.portfolio_scheduler
            self.assertIsNotNone(sched)
            with mock.patch.object(type(sched), "tick", return_value="idle"):
                with TestClient(app, base_url="http://127.0.0.1:8770") as client:
                    self.assertTrue(sched._thread is not None and sched._thread.is_alive())
                    self.assertEqual(client.get("/api/portfolio/instances").status_code, 200)
                self.assertFalse(sched._thread is not None and sched._thread.is_alive())

    def test_start_pause_stop_via_http(self):
        sender = FakeOkxDemoSender(equity_usdt="10000")
        with tempfile.TemporaryDirectory() as td, mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
            _app, client = self._app(Path(td), sender)
            listing = client.get("/api/portfolio/instances").json()
            self.assertEqual([i["state"] for i in listing["instances"]], ["stopped"] * 4)  # nothing owned yet
            self.assertEqual(len(sender.requests), 0)  # GET /instances never calls OKX

            prev = client.post("/api/portfolio/instances/donchian_ens_9/preview", json={"alloc_pct": "40", "multiplier": "1"})
            self.assertEqual(prev.status_code, 200, prev.text)
            self.assertEqual(prev.json()["errors"], [])
            self.assertEqual(len(_posted(sender)), 0)

            r = client.post("/api/portfolio/instances/donchian_ens_9/start", json={"alloc_pct": "40", "multiplier": "1"})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertTrue(r.json()["ok"], r.text)
            self.assertGreater(len(_posted(sender)), 0)
            again = client.post("/api/portfolio/instances/donchian_ens_9/start", json={})
            self.assertEqual(again.status_code, 409)
            over = client.post("/api/portfolio/instances/core_tsmom_1d/start", json={"alloc_pct": "70"})
            self.assertEqual(over.status_code, 422)

            detail = client.get("/api/portfolio/instances/donchian_ens_9").json()["instance"]
            self.assertEqual(detail["state"], "running")
            self.assertTrue(detail["last_qty"])
            self.assertFalse(detail["pending_run"])

            self.assertEqual(client.post("/api/portfolio/instances/donchian_ens_9/pause").status_code, 200)
            n = len(_posted(sender))
            keep = client.post("/api/portfolio/instances/donchian_ens_9/stop", json={"mode": "keep"})
            self.assertEqual(keep.status_code, 200, keep.text)
            self.assertEqual(len(_posted(sender)), n)
            flat = client.post("/api/portfolio/instances/donchian_ens_9/stop", json={"mode": "flatten"})
            self.assertEqual(flat.status_code, 200, flat.text)
            self.assertTrue(flat.json()["ok"], flat.text)
            self.assertGreater(len(_posted(sender)), n)
            done = client.get("/api/portfolio/instances/donchian_ens_9").json()["instance"]
            self.assertEqual(done["state"], "stopped")
            self.assertEqual(done["last_qty"], {})
            self.assertEqual(len(done["sessions"]), 1)
            self.assertIsNotNone(client.get("/api/portfolio/instances").json()["account"])

    def test_listing_reports_baseline_and_fee_truth(self):
        """Overview cards must not show the current equity as a day baseline or invent fees (2026-12-04)."""
        sender = FakeOkxDemoSender(equity_usdt="10000")
        with tempfile.TemporaryDirectory() as td, mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
            _app, client = self._app(Path(td), sender)
            empty = client.get("/api/portfolio/instances").json()
            self.assertFalse(empty["day_baseline_known"])  # no account snapshot yet
            self.assertIsNone(empty["day_dd_pct"])
            self.assertEqual(D(empty["fees_total_usdt"]), D("0"))
            self.assertEqual(empty["orders_total_count"], 0)
            self.assertEqual(D(empty["disaster_daily_loss_pct"]), D("20"))

            r = client.post("/api/portfolio/instances/donchian_ens_9/start", json={"alloc_pct": "40", "multiplier": "1"})
            self.assertTrue(r.json()["ok"], r.text)
            listing = client.get("/api/portfolio/instances").json()
            self.assertTrue(listing["day_baseline_known"])
            self.assertEqual(listing["taipei_day"], odb._taipei_today())
            self.assertIsNotNone(listing["day_dd_pct"])
            self.assertEqual(listing["orders_total_count"], len(_posted(sender)))
            fees = sum(D(o["fee_usdt"]) for o in listing["recent_orders"])
            self.assertEqual(D(listing["fees_total_usdt"]), fees)

    def test_carry_start_blocked_when_spot_permission_missing(self):
        sender = FakeOkxDemoSender(equity_usdt="10000")
        with tempfile.TemporaryDirectory() as td:
            app, client = self._app(Path(td), sender)
            store: DemoExecutionStore = app.state.demo_store
            store.record_order(
                OrderResult("x1", "BTC-USDT", "buy", "market", D("0.01"), ZERO, ZERO, ZERO, "REJECTED", reason="definite_reject:50124:no perm")
            )
            r = client.post("/api/portfolio/instances/carry_3_spot_swap/start", json={"alloc_pct": "10"})
            self.assertEqual(r.status_code, 422)
            self.assertIn("50124", r.json()["detail"])
            self.assertEqual(len(_posted(sender)), 0)


class SchedulerTests(unittest.TestCase):
    def _sched(self, td: Path, instances: dict, run=None, notify=None):
        store = DemoExecutionStore(td)
        calls: list[str] = []

        def _run(trigger):
            calls.append(trigger)
            if run is not None:
                return run(trigger)
            return {"ok": True, "planned_orders": [], "executed_orders": []}

        s = PortfolioScheduler(
            work_dir=td,
            get_store=lambda: store,
            get_instances=lambda: instances,
            run_rebalance=_run,
            refresh_account=lambda: {"equity_usdt": "1"},
            notify=notify,
        )
        return s, calls, store

    def test_daily_run_once_after_0805_taipei(self):
        cfg = LitePortfolioConfig()
        inst = _instances(cfg, core_tsmom_1d={"state": "running"})
        with tempfile.TemporaryDirectory() as td:
            s, calls, _ = self._sched(Path(td), inst)
            before = datetime(2026, 12, 4, 8, 0, tzinfo=TPE).astimezone(UTC)
            s.tick(before)
            self.assertEqual(calls, [])
            at = datetime(2026, 12, 4, 8, 6, tzinfo=TPE).astimezone(UTC)
            self.assertEqual(s.tick(at), "rebalance:daily:ok")
            self.assertEqual(s.tick(at + timedelta(minutes=1)), "monitor:ok")
            s.tick(at + timedelta(hours=3))
            self.assertEqual(calls, ["daily"])
            s.tick(at + timedelta(days=1))
            self.assertEqual(calls, ["daily", "daily"])
            nxt = s.public_status(inst, at + timedelta(days=1, minutes=5))["next_run_at"]
            self.assertEqual(nxt, "2026-12-06T00:05:00Z")

    def test_no_running_means_no_trading(self):
        cfg = LitePortfolioConfig()
        inst = _instances(cfg)
        with tempfile.TemporaryDirectory() as td:
            s, calls, _ = self._sched(Path(td), inst)
            s.tick(datetime(2026, 12, 4, 9, 0, tzinfo=TPE).astimezone(UTC))
            self.assertEqual(calls, [])

    def test_failure_retries_every_15_minutes_at_most_4_times_and_alerts(self):
        cfg = LitePortfolioConfig()
        inst = _instances(cfg, core_tsmom_1d={"state": "running"})
        alerts: list[str] = []

        def boom(_t):
            raise odb.DemoBrokerError("OKX 讀不到")

        with tempfile.TemporaryDirectory() as td:
            s, calls, _ = self._sched(Path(td), inst, run=boom, notify=lambda t, b: alerts.append(t))
            t0 = datetime(2026, 12, 4, 8, 6, tzinfo=TPE).astimezone(UTC)
            for i in range(9):
                s.tick(t0 + timedelta(minutes=5 * i))
            self.assertEqual(len(calls), 3)  # 0, 15, 30 min within the first 40 minutes
            for i in range(10, 40):
                s.tick(t0 + timedelta(minutes=5 * i))
            self.assertEqual(len(calls), 4)
            self.assertEqual(len(alerts), 4)
            self.assertIn("讀不到", s.public_status(inst, t0)["error"])

    def test_pending_run_retries_outside_daily_window(self):
        cfg = LitePortfolioConfig()
        inst = _instances(cfg, donchian_ens_9={"state": "stopped", "pending_run": True, "last_qty": {"ETH-USDT-SWAP": "1"}})
        with tempfile.TemporaryDirectory() as td:
            s, calls, _ = self._sched(Path(td), inst)
            s.tick(datetime(2026, 12, 4, 3, 0, tzinfo=TPE).astimezone(UTC))
            self.assertEqual(calls, ["pending_retry"])

    def test_first_load_migrates_combined_portfolio_as_running(self):
        cfg = LitePortfolioConfig()
        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td))
            store.record_order(OrderResult("o1", "AVAX-USDT-SWAP", "sell", "market", D("34.5"), D("34.5"), D("35"), ZERO, "FILLED"))
            inst = load_instances(store, cfg)
            self.assertEqual(inst["core_tsmom_1d"]["state"], "running")
            self.assertEqual(inst["xsmom_14d_stagger7"]["state"], "running")
            self.assertEqual(inst["carry_3_spot_swap"]["state"], "stopped")
            inst["core_tsmom_1d"]["state"] = "paused"
            save_instances(store, inst)
            self.assertEqual(load_instances(store, cfg)["core_tsmom_1d"]["state"], "paused")


if __name__ == "__main__":
    unittest.main()
