"""PR 25 第二輪。只用假的成交、合成行情與隔離帳本。"""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
import json
from pathlib import Path
import random
import sqlite3
import tempfile
import time
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from catos_lite import demo_instances, okx_demo_broker as odb
from catos_lite.api import create_lite_app
from catos_lite.broker import AccountSnapshot, OrderResult, PaperBroker
from catos_lite.config import LitePortfolioConfig
from catos_lite.demo_instances import PortfolioScheduler, emergency_flatten_instances, rebalance_instances
from catos_lite.ledger import LitePaperEngine
from catos_lite.okx_demo_execution import execute_demo_rebalance, flatten_demo_account
from catos_lite.okx_demo_store import DemoExecutionStore
from catos_lite.portfolio_runtime import PortfolioRuntime
from catos_lite.reconciler import ReconcileConfig, RiskState, reconcile_targets
from catos_lite.risk_gate import DemoEntryRiskGate
from catos_lite.runner import _run_one_sleeve
from tests.test_catos_lite_cut2 import FakeOkxDemoSender
from tests.test_catos_lite_phase_a import _instances, _posted, _xs_market
from tests.test_stoploss_fixes import _make_sequence_broker, _synth_store

SPOT = "DOGE-USDT"
SWAP = SPOT + "-SWAP"
BTC = "BTC-USDT-SWAP"
CARRY = "carry_3_spot_swap"
CORE = "core_tsmom_1d"
PAUSED = "donchian_ens_9"


def _targets(**legs):
    virtual = {sid: legs.get(sid, {}) for sid in _instances()}
    return virtual, {iid: "TAKER" for positions in legs.values() for iid in positions}, []


class StopLossR2(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ks = self.root / "kill.jsonl"
        self.store = DemoExecutionStore(self.root / "demo")
        self.cfg = LitePortfolioConfig(disaster_daily_loss_pct=D("20"), hard_daily_loss_pct=D("30"))
        self.enterContext(mock.patch("catos_lite.okx_demo_client.MIN_INTERVAL_S", 0))
        self.sender = FakeOkxDemoSender(equity_usdt="10000")
        self.broker = _make_sequence_broker(self.sender, ["10000"])
        self.enterContext(mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")))

    def _buy_btc(self, equity="10000"):
        return execute_demo_rebalance(
            _make_sequence_broker(self.sender, [equity]), self.store, config=self.cfg,
            market_snap=_xs_market(0, flip=False), kill_switch_path=self.ks,
            virtual_targets_builder=lambda *_: _targets(**{CORE: {BTC: D("1000")}}),
        )

    def _restart_and_check(self, *, hard):
        self.store = DemoExecutionStore(self.root / "demo")
        count = len(_posted(self.sender))
        self._buy_btc()
        self.assertEqual(_posted(self.sender)[count:], [])
        self.assertTrue(self.store.is_soft_latched())
        self.assertEqual(self.store.is_hard_latched(), hard)
        self.assertEqual(odb.is_kill_switch_engaged(self.ks), hard)

    def _rebalance(self, instances, **legs):
        with mock.patch.object(demo_instances, "build_instance_targets", return_value=_targets(**legs)):
            return rebalance_instances(
                self.broker, self.store, config=self.cfg, market_snap=_xs_market(0, flip=False),
                instances=instances, trigger="daily", kill_switch_path=self.ks,
            )

    def _seed_short(self):
        self.sender.positions_contracts[SWAP] = D("-2")
        self.store.record_order(OrderResult("seed", SWAP, "sell", "market", D("2000"), D("2000"),
                                            D("0.2001"), D("0"), "FILLED"))

    def test_partial_spot_then_hard_breach_before_requote(self):
        self.broker = _make_sequence_broker(self.sender, ["10000"] * 3 + ["7000"])
        post = self.broker.place_post_only

        def partial(**kw):
            if kw["inst_id"] == SPOT:
                self.assertEqual(kw["qty"], D("2000"))
                return replace(post(**{**kw, "qty": D("1000")}), state="CANCELED", requested_qty=kw["qty"])
            return post(**kw)

        self.broker.place_post_only = partial
        inst = _instances(carry_3_spot_swap={"state": "running"})
        res = self._rebalance(inst, **{CARRY: {SPOT: D("400"), SWAP: D("-400.2")}})
        self.assertTrue(res["hard_latched"])
        self.assertEqual(self.store.get_owned_positions_qty(), {})
        self.assertEqual([(o["instId"], o["side"]) for o in _posted(self.sender)], [(SPOT, "buy"), (SPOT, "sell")])
        self.assertTrue(res["emergency_flatten"]["ok"])
        self.assertTrue(res["share_sync"]["aligned"])

    def test_flatten_requires_post_trade_confirmation(self):
        self._seed_short()
        place = self.broker.place_market

        def stale_balance(**kw):
            order = place(**kw)
            self.sender.positions_contracts[SWAP] = D("-2")
            return order

        self.broker.place_market = stale_balance
        res = flatten_demo_account(self.broker, self.store)
        self.assertFalse(res["ok"])
        self.assertIn(SWAP, res["remaining_positions"])

    def _monitor_fault(self, equity, *, hard):
        self.cfg = replace(self.cfg, disaster_daily_loss_pct=D("10"), hard_daily_loss_pct=D("15"))
        self.store.get_or_update_risk_state(D("10000"), disaster_daily_loss_pct=D("10"))
        rt = PortfolioRuntime(project_root=self.root, work_dir=self.store.work_dir, kill_switch_path=self.ks)
        rt.config = lambda: self.cfg
        # Fail the first SQLite latch write irrespective of which store helper is used.
        failed = []

        def fail_once(method):
            def write(key, *args, **kwargs):
                if not failed and "disaster_latched" in key:
                    failed.append(True)
                    raise sqlite3.OperationalError("disk")
                return method(key, *args, **kwargs)
            return write

        with (
            mock.patch.object(self.store, "kv_set", fail_once(self.store.kv_set)),
            mock.patch.object(self.store, "kv_set_many", fail_once(self.store.kv_set_many)),
            mock.patch.object(self.store, "kv_set_and_bump_rev", fail_once(self.store.kv_set_and_bump_rev)),
        ):
            try:
                rt._write_account(self.store, {"equity_usdt_exact": equity, "marks": {}}, self.store.account_rev())
            except sqlite3.OperationalError:
                pass
        self.assertTrue(failed)
        self._restart_and_check(hard=hard)

    def test_monitor_soft_write_error(self):
        self._monitor_fault("9000", hard=False)

    def test_monitor_hard_write_error(self):
        self._monitor_fault("8500", hard=True)

    def test_scheduler_retries_failed_switch_with_only_pending_hard_latch(self):
        self.store.get_or_update_risk_state(D("10000"), disaster_daily_loss_pct=D("20"))
        with (
            mock.patch("catos.kill_switch.engage", side_effect=OSError("switch unavailable")) as engage,
            mock.patch.object(self.store, "persist_reconcile_daily_loss", side_effect=sqlite3.OperationalError("disk")),
            mock.patch.object(self.store, "write_fallback_latch", return_value=False),
        ):
            risk = self.store.get_or_update_risk_state(
                D("7000"), disaster_daily_loss_pct=D("20"), hard_daily_loss_pct=D("30"), kill_switch_path=self.ks,
            )
        engage.assert_called_once()
        self.assertTrue(risk["hard_latched"])
        self.assertTrue(self.store.kv_get(odb.HARD_KS_PENDING_KV))
        self.assertFalse(odb.is_kill_switch_engaged(self.ks))
        # No running strategies or positions: the retry must not depend on a refresh or a flatten.
        restarted = DemoExecutionStore(self.store.work_dir)
        self.assertTrue(restarted.is_hard_latched())
        scheduler = demo_instances.PortfolioScheduler(
            work_dir=restarted.work_dir, get_store=lambda: restarted, get_instances=lambda: {},
            run_rebalance=self.fail, refresh_account=self.fail,
            ensure_hard_kill_switch=lambda: odb.ensure_hard_kill_switch(restarted, self.ks),
        )
        scheduler.tick()
        self.assertTrue(odb.is_kill_switch_engaged(self.ks))
        self.assertFalse(restarted.kv_get(odb.HARD_KS_PENDING_KV))

    def test_double_write_failure_survives_restart(self):
        self.cfg = replace(self.cfg, disaster_daily_loss_pct=D("10"), hard_daily_loss_pct=D("15"))
        self.store.get_or_update_risk_state(D("10000"), disaster_daily_loss_pct=D("10"))
        with (
            mock.patch.object(self.store, "persist_reconcile_daily_loss", side_effect=sqlite3.OperationalError("disk")),
            mock.patch("os.fsync", side_effect=OSError("fsync")),
        ):
            res = self._buy_btc("9000")
        self.assertTrue(res["latch_persist_failed"])
        self._restart_and_check(hard=False)

    def test_restart_immediately_after_lost_latch_and_no_sidecar(self):
        self.store.get_or_update_risk_state(D("10000"), disaster_daily_loss_pct=D("20"))
        gate = DemoEntryRiskGate(store=self.store, config=self.cfg, kill_switch_path=self.ks)
        with (
            mock.patch.object(self.store, "persist_reconcile_daily_loss", side_effect=sqlite3.OperationalError("disk")),
            mock.patch.object(self.store, "write_fallback_latch", return_value=False),
        ):
            dec = gate.check(D("8000"))
        self.assertFalse(dec.allow_increase)
        self.assertTrue(dec.latch_persist_failed)
        self._restart_and_check(hard=False)

    def test_same_day_corrupt_baseline_cannot_be_rebased(self):
        self.store.get_or_update_risk_state(D("10000"), disaster_daily_loss_pct=D("20"))
        self.store.kv_set("day_baseline_equity", "0")
        self._buy_btc()
        self.assertEqual(_posted(self.sender), [])
        self.assertEqual(self.store.kv_get("day_baseline_equity"), "0")

    def test_monitor_cannot_seed_day_at_zero(self):
        self.store.get_or_update_risk_state(D("0"), disaster_daily_loss_pct=D("20"))
        self.assertIsNone(self.store.kv_get("day_baseline_equity"))
        self._buy_btc()
        self.assertEqual(D(self.store.kv_get("day_baseline_equity")), D("10000"))

    def test_zero_at_rollover_waits_for_positive_equity(self):
        self.store.kv_set_many({"taipei_day": "2020-01-01", "day_baseline_equity": "12000"})
        with self.assertRaises(odb.DemoBrokerError):
            self._buy_btc("0")
        self._buy_btc()
        self.assertGreater(self.sender.positions_contracts.get(BTC, 0), 0)
        res = self._buy_btc("7000")
        self.assertTrue(res["hard_latched"])
        self.assertEqual(D(self.store.kv_get("day_baseline_equity")), D("10000"))
        self.assertEqual(self.sender.positions_contracts[BTC], 0)
        self.assertTrue(odb.is_kill_switch_engaged(self.ks))

    def _roundtrip(self, equity, *, hard):
        broker = _make_sequence_broker(self.sender, ["10000", equity, "10000"])
        odb.run_demo_min_roundtrip_test(broker, self.store, inst_id=SWAP, kill_switch_path=self.ks, config=self.cfg)
        self.assertEqual([o["side"] for o in _posted(self.sender)], ["buy", "sell"])
        self.assertEqual(self.sender.positions_contracts[SWAP], 0)
        self._restart_and_check(hard=hard)

    def test_roundtrip_middle_soft(self):
        self._roundtrip("8000", hard=False)

    def test_roundtrip_middle_hard(self):
        self._roundtrip("7000", hard=True)

    def test_test_order_cleanup_survives_mid_snapshot_failure(self):
        snapshot = self.broker.get_snapshot
        with mock.patch.object(self.broker, "get_snapshot", side_effect=[snapshot(), OSError("offline")]):
            with self.assertRaises(OSError):
                odb.run_demo_min_roundtrip_test(self.broker, self.store, inst_id=SWAP,
                                                kill_switch_path=self.ks, config=self.cfg)
        self.assertEqual(self.sender.positions_contracts[SWAP], 0)
        self.assertTrue(_posted(self.sender)[-1]["reduceOnly"])

    def test_share_mismatch_blocks_new_orders_even_after_rearm(self):
        self._seed_short()
        self.store.kv_set("hard_latched", True)
        self.broker.place_market = lambda **kw: OrderResult(
            kw["cl_ord_id"], SWAP, "buy", "market", kw["qty"], D("0"), D("0"), D("0"), "REJECTED",
        )
        inst = _instances(donchian_ens_9={"state": "paused", "last_qty": {SWAP: "-1000"}})
        res = self._rebalance(inst)
        self.assertFalse(res["share_sync"]["aligned"])
        self.store.clear_disaster_latch(D("10000"))
        # Model a cleared external switch separately, so it cannot mask a missing share guard.
        self.ks = self.root / "clear.jsonl"
        self._buy_btc()
        self.assertFalse(any(o["instId"] == BTC for o in _posted(self.sender)))

    def test_added_then_partially_flattened_shares(self):
        self._seed_short()
        self.broker = _make_sequence_broker(self.sender, ["10000"] * 3 + ["7000"])
        place = self.broker.place_market

        def partial(**kw):
            if kw["side"] == "buy":
                self.assertEqual(kw["qty"], D("4000"))
                return replace(place(**{**kw, "qty": D("2000")}), state="CANCELED", requested_qty=kw["qty"])
            return place(**kw)

        self.broker.place_market = partial
        inst = _instances(core_tsmom_1d={"state": "running"},
                          donchian_ens_9={"state": "paused", "last_qty": {SWAP: "-2000"}})
        res = self._rebalance(inst, **{CORE: {SWAP: D("-400.2")}, PAUSED: {SWAP: D("-400.2")}})
        self.assertEqual(self.store.get_owned_positions_qty()[SWAP], D("-2000"))
        self.assertFalse(res["emergency_flatten"]["ok"])
        self.assertTrue(res["share_sync"]["aligned"], res["share_sync"])
        for sid in (CORE, PAUSED):
            self.assertEqual(D(inst[sid]["last_qty"][SWAP]), D("-1000"))

    def _paper(self, reserve):
        eng = LitePaperEngine(work_dir=self.root / "paper", market_store=_synth_store())
        eng.reset_paper(total_capital_usdt=D("1000"))
        self.assertTrue(eng.apply_config({"reserve_pct": reserve, "disaster_daily_loss_pct": "20"})["applied"])
        if reserve == "0":
            with eng._connect() as conn:
                eng._kv_set(conn, "usdt_cash_usdt", "800.01")
        eng.step_rebalance(advance_days=1)
        with eng._connect() as conn:
            legs = {r["inst_id"]: D(r["qty"]) for r in conn.execute(
                "SELECT * FROM virtual_positions WHERE strategy_id = ?", (CARRY,))}
        return eng.get_overview()["account"], legs

    def test_paper_reserve_counts_during_fills(self):
        account, legs = self._paper("20")
        self.assertGreater(D(account["total_equity_usdt"]), D("990"))
        self.assertFalse(account["disaster_latched"])
        self.assertIn(BTC, legs)

    def test_paper_rollover_at_zero_waits_for_valid_baseline(self):
        eng = LitePaperEngine(work_dir=self.root / "paper", market_store=_synth_store())
        eng.reset_paper(total_capital_usdt=D("1000"))
        eng.apply_config({"reserve_pct": "0", "disaster_daily_loss_pct": "20"})
        eng.set_pause_new_entries(True)
        with eng._connect() as conn:
            eng._kv_set(conn, "taipei_day", "2020-01-01")
        for cash in ("0", "1000", "780"):
            with eng._connect() as conn:
                eng._kv_set(conn, "usdt_cash_usdt", cash)
            eng.step_rebalance()
        self.assertTrue(eng.get_overview()["account"]["disaster_latched"])
        with eng._connect() as conn:
            self.assertEqual(D(eng._kv_get(conn, "day_baseline_equity")), D("1000"))

    def test_paper_cli_zero_does_not_poison_later_observations(self):
        market = _synth_store().snapshot_at(100)
        folder = self.root / "carry"
        folder.mkdir()
        for cash in ("0", "1000", "940"):
            (folder / "paper_state.json").write_text(json.dumps({"cash_usdt": cash}), encoding="utf-8")
            _, outcome = _run_one_sleeve(sleeve_name="carry", market=market, sleeve_dir=folder,
                                         initial_cash_usdt=D("1000"), dry_run=False, kill_switch_path=self.ks)
        self.assertTrue(outcome.soft_latched)
        self.assertFalse(outcome.executed_orders)

    def test_paper_soft_breach_leaves_no_lone_spot(self):
        account, legs = self._paper("0")
        self.assertTrue(account["disaster_latched"])
        self.assertFalse(any(legs.values()), legs)
        with LitePaperEngine(work_dir=self.root / "paper", market_store=_synth_store())._connect() as conn:
            fills = conn.execute("SELECT inst_id, side, qty FROM fills ORDER BY rowid").fetchall()
        self.assertEqual([(r["inst_id"], r["side"]) for r in fills], [("BTC-USDT", "buy"), ("BTC-USDT", "sell")])
        self.assertEqual(D(fills[0]["qty"]), D(fills[1]["qty"]))


class StopLossR3(unittest.TestCase):
    """PR #25 第三輪獨立複核回歸測試：快照漏報／矛盾不留裸空不誤報成功，與手動全平對齊後清旗標。"""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ks = self.root / "kill.jsonl"
        self.store = DemoExecutionStore(self.root / "demo")
        self.cfg = LitePortfolioConfig(disaster_daily_loss_pct=D("20"), hard_daily_loss_pct=D("30"))
        self.enterContext(mock.patch("catos_lite.okx_demo_client.MIN_INTERVAL_S", 0))
        self.sender = FakeOkxDemoSender(equity_usdt="10000")
        self.broker = _make_sequence_broker(self.sender, ["10000"])
        self.broker.bind_store(self.store)
        self.enterContext(mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")))

    def _seed_carry(self, qty: str = "2000"):
        self.broker.place_market(inst_id=SPOT, side="buy", qty=D(qty), cl_ord_id="r3sp1")
        self.broker.place_market(inst_id=SWAP, side="sell", qty=D(qty), cl_ord_id="r3sw1")

    def _book(self) -> tuple[D, D]:
        return (
            self.sender.spot_balances.get("DOGE", D("0")),
            self.sender.positions_contracts.get(SWAP, D("0")) * D("1000"),
        )

    def _with_snapshot_overrides(self, broker, overrides: list[dict[str, D] | None]):
        orig_get_snap = broker.get_snapshot
        seq = list(overrides)

        def fake_get_snap():
            real = orig_get_snap()
            if seq:
                ov = seq.pop(0)
                if ov is not None:
                    return AccountSnapshot(
                        equity_usdt=real.equity_usdt,
                        cash_usdt=real.cash_usdt,
                        positions_qty=dict(ov),
                        mark_prices=real.mark_prices,
                        equity_known=real.equity_known,
                    )
            return real

        broker.get_snapshot = fake_get_snap

    def test_r3_p0_flatten_missing_swap_in_snapshot_keeps_hedge_spot_and_fails(self):
        self._seed_carry("2000")
        # Trigger hard latch first; flatten snapshot transiently omits SWAP while SPOT +2000 is visible.
        self.store.get_or_update_risk_state(D("10000"), disaster_daily_loss_pct=D("20"))
        self.store.get_or_update_risk_state(
            D("7000"), disaster_daily_loss_pct=D("20"), hard_daily_loss_pct=D("30"), kill_switch_path=self.ks,
        )
        self._with_snapshot_overrides(self.broker, [{SPOT: D("2000")}, None])
        res = execute_demo_rebalance(
            self.broker, self.store, config=self.cfg, market_snap=_xs_market(0, flip=False),
            kill_switch_path=self.ks,
        )
        fl = res["emergency_flatten"]
        self.assertFalse(fl["ok"], fl)
        self.assertEqual(self._book(), (D("2000"), D("-2000")), "must keep hedge spot, never leave naked short")
        self.assertEqual(D(fl["hedge_spot_held"][SPOT]), D("2000"))
        self.assertIn(SPOT, fl["remaining_positions"])
        self.assertIn(SWAP, fl["remaining_positions"])
        # Next retry with intact snapshots flattens both legs cleanly.
        again = flatten_demo_account(self.broker, self.store)
        self.assertTrue(again["ok"], again)
        self.assertEqual(self._book(), (D("0"), D("0")))

    def test_r3_p0_flatten_missing_swap_in_both_snapshots_still_not_ok_and_no_naked_short(self):
        self._seed_carry("2000")
        self._with_snapshot_overrides(self.broker, [{SPOT: D("2000")}, {SPOT: D("2000")}])
        fl = flatten_demo_account(self.broker, self.store)
        self.assertFalse(fl["ok"], fl)
        self.assertEqual(self._book(), (D("2000"), D("-2000")))
        self.assertEqual(D(fl["hedge_spot_held"][SPOT]), D("2000"))
        self.assertIn(SPOT, fl["remaining_positions"])
        self.assertIn(SWAP, fl["remaining_positions"])

    def test_r3_p0_flatten_missing_spot_in_pre_snapshot_fails_and_retries(self):
        self._seed_carry("2000")
        # Pre-flatten snapshot omits SPOT; SWAP closes safely, then post-snapshot sees SPOT +2000.
        self._with_snapshot_overrides(self.broker, [{SWAP: D("-2000")}, None])
        fl = flatten_demo_account(self.broker, self.store)
        self.assertFalse(fl["ok"], fl)
        self.assertEqual(self._book(), (D("2000"), D("0")))
        self.assertIn(SPOT, fl["remaining_positions"])
        again = flatten_demo_account(self.broker, self.store)
        self.assertTrue(again["ok"], again)
        self.assertEqual(self._book(), (D("0"), D("0")))

    def test_r3_p0_flatten_empty_pre_snapshot_recovers_on_post_snapshot_not_ok(self):
        self._seed_carry("2000")
        self._with_snapshot_overrides(self.broker, [{}, None])
        fl = flatten_demo_account(self.broker, self.store)
        self.assertFalse(fl["ok"], fl)
        self.assertEqual(self._book(), (D("2000"), D("-2000")))
        self.assertIn(SPOT, fl["remaining_positions"])
        self.assertIn(SWAP, fl["remaining_positions"])

    def test_r3_p0_flatten_stale_swap_qty_keeps_matching_hedge_spot_and_fails(self):
        self._seed_carry("2000")
        # Pre-flatten snapshot reports stale SWAP -1000 while real & ledger hold -2000.
        # Mid-flatten live snapshot also transiently reports 0 for SWAP; ledger must still hold 1000 spot.
        self._with_snapshot_overrides(self.broker, [{SPOT: D("2000"), SWAP: D("-1000")}, {}, None])
        fl = flatten_demo_account(self.broker, self.store)
        self.assertFalse(fl["ok"], fl)
        spot_after, swap_after = self._book()
        self.assertGreaterEqual(spot_after + swap_after, D("0"), f"naked short: spot={spot_after}, swap={swap_after}")
        self.assertEqual((spot_after, swap_after), (D("1000"), D("-1000")))
        self.assertEqual(D(fl["hedge_spot_held"][SPOT]), D("1000"))
        again = flatten_demo_account(self.broker, self.store)
        self.assertTrue(again["ok"], again)
        self.assertEqual(self._book(), (D("0"), D("0")))

    def test_r3_p0_flatten_partial_fill_with_dropped_post_snapshot_still_not_ok(self):
        self.broker.place_market(inst_id=SWAP, side="sell", qty=D("2000"), cl_ord_id="r3swonly")
        orig_place = self.broker.place_market

        def partial_buy(**kw):
            if kw["side"] == "buy":
                return replace(orig_place(**{**kw, "qty": D("1000")}), state="CANCELED", requested_qty=kw["qty"])
            return orig_place(**kw)

        self.broker.place_market = partial_buy
        # Pre-snapshot sees -2000; post-snapshot transiently drops SWAP (empty dict).
        self._with_snapshot_overrides(self.broker, [None, {}])
        fl = flatten_demo_account(self.broker, self.store)
        self.assertFalse(fl["ok"], fl)
        self.assertIn(SWAP, fl["remaining_positions"])

    def test_r3_p0_reconciler_direct_flatten_missing_swap_keeps_hedge_spot(self):
        prices = {SPOT: D("1"), SWAP: D("1")}
        pb = PaperBroker(prices=prices, initial_cash_usdt=D("10000"))
        pb.positions_qty.update({SPOT: D("2000"), SWAP: D("-2000")})
        orig_snap = pb.get_snapshot
        pb.get_snapshot = lambda: AccountSnapshot(
            equity_usdt=orig_snap().equity_usdt, cash_usdt=orig_snap().cash_usdt,
            positions_qty={SPOT: D("2000")}, mark_prices=prices,
        )
        out = reconcile_targets(
            pb, [],
            config=ReconcileConfig(run_key="r3rec", owned_qty={SPOT: D("2000"), SWAP: D("-2000")}),
            risk_state=RiskState("2026-12-25", D("10000"), hard_latched=True),
        )
        self.assertTrue(out.halted, out)
        self.assertEqual(pb.positions_qty, {SPOT: D("2000"), SWAP: D("-2000")})

    def test_r3_p0_scheduler_and_monitor_flatten_share_guard_and_retry_without_settling(self):
        self._seed_carry("2000")
        self.store.get_or_update_risk_state(D("10000"), disaster_daily_loss_pct=D("20"))
        self.store.get_or_update_risk_state(
            D("7000"), disaster_daily_loss_pct=D("20"), hard_daily_loss_pct=D("30"), kill_switch_path=self.ks,
        )
        self._with_snapshot_overrides(self.broker, [{SPOT: D("2000")}, {SPOT: D("2000")}, None, None])
        sched = PortfolioScheduler(
            work_dir=self.root,
            get_store=lambda: self.store,
            get_instances=lambda: _instances(carry_3_spot_swap={"state": "running", "last_qty": {SPOT: "2000", SWAP: "-2000"}}),
            run_rebalance=self.fail,
            refresh_account=dict,
            kill_switch_engaged=lambda: odb.is_kill_switch_engaged(self.ks),
            emergency_flatten=lambda reason, engage: emergency_flatten_instances(
                self.broker, self.store, config=self.cfg, reason=reason,
                kill_switch_path=self.ks, engage_kill_switch=engage,
            ),
        )
        t0 = datetime(2026, 12, 24, 23, 0, tzinfo=UTC)  # 07:00 Taipei: before 08:05 daily rebalance, triggers monitor
        did1 = sched.tick(now_utc=t0)
        self.assertEqual(did1, "emergency:kill_switch_engaged:incomplete")
        self.assertEqual(self._book(), (D("2000"), D("-2000")), "scheduler path must keep hedge spot")
        self.assertNotIn("emergency_settled", sched.state())
        did2 = sched.tick(now_utc=t0 + timedelta(minutes=2))
        self.assertEqual(did2, "emergency:kill_switch_engaged:ok")
        self.assertEqual(self._book(), (D("0"), D("0")))

    def test_r3_p0_monitor_hard_breach_flatten_missing_swap_keeps_hedge_spot(self):
        self._seed_carry("2000")
        self.store.get_or_update_risk_state(D("10000"), disaster_daily_loss_pct=D("20"))
        self._with_snapshot_overrides(self.broker, [{SPOT: D("2000")}, {SPOT: D("2000")}, None, None])

        def fake_refresh():
            risk = self.store.get_or_update_risk_state(
                D("7000"), disaster_daily_loss_pct=D("20"), hard_daily_loss_pct=D("30"), kill_switch_path=self.ks,
            )
            return {"risk": risk}

        sched = PortfolioScheduler(
            work_dir=self.root,
            get_store=lambda: self.store,
            get_instances=lambda: _instances(carry_3_spot_swap={"state": "running", "last_qty": {SPOT: "2000", SWAP: "-2000"}}),
            run_rebalance=self.fail,
            refresh_account=fake_refresh,
            kill_switch_engaged=lambda: odb.is_kill_switch_engaged(self.ks),
            emergency_flatten=lambda reason, engage: emergency_flatten_instances(
                self.broker, self.store, config=self.cfg, reason=reason,
                kill_switch_path=self.ks, engage_kill_switch=engage,
            ),
        )
        t0 = datetime(2026, 12, 24, 23, 0, tzinfo=UTC)  # 07:00 Taipei: before 08:05 daily rebalance, triggers monitor
        did1 = sched.tick(now_utc=t0)
        self.assertEqual(did1, "emergency:hard_daily_loss_latched:incomplete")
        self.assertEqual(self._book(), (D("2000"), D("-2000")), "monitor flatten must keep hedge spot")
        self.assertNotIn("emergency_settled", sched.state())
        did2 = sched.tick(now_utc=t0 + timedelta(minutes=2))
        self.assertIn(did2, ("emergency:hard_daily_loss_latched:ok", "emergency:kill_switch_engaged:ok"))
        self.assertEqual(self._book(), (D("0"), D("0")))

    def test_r3_p1_manual_flatten_clears_share_sync_mismatch_when_aligned_and_keeps_when_unaligned(self):
        work_dir = self.root / "api_work"
        app = create_lite_app(
            project_root=Path.cwd(),
            data_dir=Path("__nonexistent_dir_for_stoploss_r3__"),
            work_dir=work_dir,
            dist_dir=self.root / "no-dist",
            external_kill_switch_path=self.ks,
        )
        client = TestClient(app)
        store = DemoExecutionStore(work_dir)
        sender = FakeOkxDemoSender(equity_usdt="10000")
        broker = _make_sequence_broker(sender, ["10000"])
        broker.bind_store(store)

        # Seed a position + stale share_sync_mismatch + soft latch (reproducing post-mismatch recovery)
        broker.place_market(inst_id=SWAP, side="sell", qty=D("2000"), cl_ord_id="r3m1")
        store.get_or_update_risk_state(D("10000"), disaster_daily_loss_pct=D("20"))
        store.get_or_update_risk_state(D("7900"), disaster_daily_loss_pct=D("20"), hard_daily_loss_pct=D("30"))
        inst = _instances(donchian_ens_9={"state": "paused", "last_qty": {SWAP: "-1000"}})
        store.kv_set_many({
            demo_instances.INSTANCE_KV: inst,
            "share_sync_mismatch": {SWAP: {"share_sum": "-1000", "owned": "-2000"}},
        })

        # Case A: unaligned manual flatten (rejected order) MUST keep share_sync_mismatch even after rearm.
        orig_place = broker.place_market
        broker.place_market = lambda **kw: OrderResult(
            kw["cl_ord_id"], kw["inst_id"], kw["side"], "market", kw["qty"], D("0"), D("0"), D("0"), "REJECTED",
        )
        with mock.patch.object(PortfolioRuntime, "connect_demo", return_value=(broker, {"ok": True})):
            r_fl_fail = client.post("/api/lite/demo/flatten", json={"confirm_text": "全平模擬盤"})
            self.assertEqual(r_fl_fail.status_code, 200, r_fl_fail.text)
            self.assertFalse(r_fl_fail.json()["flatten"]["share_sync"]["aligned"])
            self.assertTrue(store.kv_get("share_sync_mismatch"))

            r_rearm1 = client.post("/api/lite/demo/rearm", json={"confirm_text": "解除日損鎖定"})
            self.assertEqual(r_rearm1.status_code, 200, r_rearm1.text)
        restarted1 = DemoExecutionStore(work_dir)
        self.assertTrue(restarted1.kv_get("share_sync_mismatch"))
        res_blocked = execute_demo_rebalance(
            _make_sequence_broker(sender, ["10000"]), restarted1, config=self.cfg,
            market_snap=_xs_market(0, flip=False), kill_switch_path=self.ks,
            virtual_targets_builder=lambda *_: ({sid: ({BTC: D("1000")} if sid == CORE else {}) for sid in _instances()}, {BTC: "TAKER"}, []),
        )
        self.assertFalse(any(o["inst_id"] == BTC for o in res_blocked["executed_orders"]))

        # Case B: clean manual flatten aligns shares -> clears share_sync_mismatch; restart allows trading twice.
        broker.place_market = orig_place
        with mock.patch.object(PortfolioRuntime, "connect_demo", return_value=(broker, {"ok": True})):
            r_fl_ok = client.post("/api/lite/demo/flatten", json={"confirm_text": "全平模擬盤"})
            self.assertEqual(r_fl_ok.status_code, 200, r_fl_ok.text)
            self.assertTrue(r_fl_ok.json()["flatten"]["ok"], r_fl_ok.json()["flatten"])
            self.assertTrue(r_fl_ok.json()["flatten"]["share_sync"]["aligned"])
            self.assertEqual(store.kv_get("share_sync_mismatch"), {})

        restarted2 = DemoExecutionStore(work_dir)
        self.assertEqual(restarted2.kv_get("share_sync_mismatch"), {})
        for idx in range(2):
            res_ok = execute_demo_rebalance(
                _make_sequence_broker(sender, ["10000"]), restarted2, config=self.cfg,
                market_snap=_xs_market(0, flip=False), kill_switch_path=self.ks,
                virtual_targets_builder=lambda *_, i=idx: (
                    {sid: ({BTC: D(str(1000 * (i + 1)))} if sid == CORE else {}) for sid in _instances()},
                    {BTC: "TAKER"},
                    [],
                ),
            )
            self.assertTrue(res_ok["ok"], res_ok)
            self.assertTrue(any(o["inst_id"] == BTC and o["side"] == "buy" for o in res_ok["executed_orders"]), res_ok)


class _R4FaultSender(FakeOkxDemoSender):
    """Fault-injecting fake OKX sender tracking true exchange positions for R4 flatten tests."""

    CT = D("1000")

    def __init__(self, *, equity_usdt: str = "10000"):
        super().__init__(equity_usdt=equity_usdt)
        self.adl_bills: list[dict] = []
        self.snap_faults: list[str] = []
        self.order_faults: list[str] = []
        self.equity_seq: list[str] = []
        self.last_snap_pos: dict[str, D] = {}
        self.last_snap_spot: dict[str, D] = {}
        self.snaps_seen: list[tuple[D, D]] = []
        self._cur_fault: str = "ok"
        self._last_spot: D = D("0")

    def true_book(self) -> tuple[D, D]:
        return (
            self.spot_balances.get("DOGE", D("0")),
            self.positions_contracts.get(SWAP, D("0")) * self.CT,
        )

    def send(self, method, target, headers, body):
        path = target.split("?", 1)[0]
        payload = json.loads(body.decode("utf-8")) if body else {}
        if path == "/api/v5/account/balance":
            if self.equity_seq:
                self.equity_usdt = self.equity_seq.pop(0)
            self._cur_fault = self.snap_faults.pop(0) if self.snap_faults else "ok"
            code, raw = super().send(method, target, headers, body)
            obj = json.loads(raw.decode("utf-8"))
            true_spot = self.spot_balances.get("DOGE", D("0"))
            shown = true_spot
            if self._cur_fault in ("omit_spot", "empty_snap"):
                shown = D("0")
            elif self._cur_fault == "stale_spot_low" and true_spot >= self.CT:
                shown = true_spot - self.CT
            elif self._cur_fault == "stale_after_fill" and "DOGE" in self.last_snap_spot:
                shown = self.last_snap_spot["DOGE"]
            self.last_snap_spot["DOGE"] = shown
            self._last_spot = shown
            details = [d for d in obj["data"][0]["details"] if d.get("ccy") != "DOGE"]
            if shown > D("0"):
                details.append({
                    "ccy": "DOGE", "eq": str(shown), "cashBal": str(shown),
                    "availBal": str(shown), "availEq": str(shown),
                    "eqUsd": str(shown * D("0.2")), "frozenBal": "0",
                })
            obj["data"][0]["details"] = details
            return code, json.dumps(obj).encode("utf-8")
        if path == "/api/v5/account/positions":
            true_ct = self.positions_contracts.get(SWAP, D("0"))
            shown_ct = true_ct
            if self._cur_fault in ("omit_swap", "empty_snap"):
                shown_ct = D("0")
            elif self._cur_fault == "stale_swap_low" and abs(true_ct) >= D("2"):
                shown_ct = true_ct / D("2")
            elif self._cur_fault == "stale_swap_high" and true_ct != D("0"):
                shown_ct = true_ct + (D("-1") if true_ct < D("0") else D("1"))
            elif self._cur_fault == "stale_after_fill" and SWAP in self.last_snap_pos:
                shown_ct = self.last_snap_pos[SWAP]
            self.last_snap_pos[SWAP] = shown_ct
            self.snaps_seen.append((self._last_spot, shown_ct * self.CT))
            rows = [{"instId": SWAP, "pos": str(shown_ct), "markPx": "0.2001"}] if shown_ct != D("0") else []
            return 200, json.dumps({"code": "0", "data": rows}).encode("utf-8")
        if path == "/api/v5/account/bills" and "type=9" in target:
            return 200, json.dumps({"code": "0", "data": list(self.adl_bills)}).encode("utf-8")
        if path == "/api/v5/trade/order" and method == "POST":
            iid, side, cl = payload.get("instId", ""), payload.get("side", ""), payload.get("clOrdId", "")
            ofault = self.order_faults.pop(0) if self.order_faults else "ok"
            if ofault == "reject_buyback" and iid == SWAP and side == "buy":
                return 200, json.dumps({"code": "1", "data": [{"clOrdId": cl, "sCode": "51008", "sMsg": "reject"}]}).encode("utf-8")
            if ofault == "reject_spot" and iid == SPOT and side == "sell":
                return 200, json.dumps({"code": "1", "data": [{"clOrdId": cl, "sCode": "51008", "sMsg": "reject"}]}).encode("utf-8")
            if ofault == "timeout_unfilled" and iid == SWAP and side == "buy":
                raise ConnectionResetError("simulated_timeout_before_fill")
            eff_payload, capped = payload, False
            if iid.endswith("-SWAP") and payload.get("reduceOnly"):
                cur_ct = self.positions_contracts.get(iid, D("0"))
                req_sz = D(payload["sz"])
                max_close = (-cur_ct) if (side == "buy" and cur_ct < D("0")) else (cur_ct if (side == "sell" and cur_ct > D("0")) else D("0"))
                if max_close <= D("0"):
                    return 200, json.dumps({"code": "1", "data": [{"clOrdId": cl, "sCode": "51169", "sMsg": "reduceOnly"}]}).encode("utf-8")
                if req_sz > max_close:
                    eff_payload, capped = {**payload, "sz": str(max_close)}, True
            if ofault == "partial_buyback" and iid == SWAP and side == "buy" and D(eff_payload["sz"]) >= D("2"):
                half = {**eff_payload, "sz": str(D(eff_payload["sz"]) - D("1"))}
                res = super().send(method, target, headers, json.dumps(half).encode("utf-8"))
                self.orders_by_cl[cl]["state"] = "canceled"
                return res
            if ofault == "timeout_filled" and iid == SWAP and side == "buy":
                super().send(method, target, headers, json.dumps(eff_payload).encode("utf-8"))
                if capped:
                    self.orders_by_cl[cl]["state"] = "canceled"
                raise ConnectionResetError("simulated_timeout_after_fill")
            if capped:
                res = super().send(method, target, headers, json.dumps(eff_payload).encode("utf-8"))
                self.orders_by_cl[cl]["state"] = "canceled"
                return res
        return super().send(method, target, headers, body)


class StopLossR4(unittest.TestCase):
    """PR #25 第四輪複核回歸：最終快照複核剩倉、全平前 ADL 核銷與份額對齊、固定種子不變量測試。"""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ks = self.root / "kill.jsonl"
        self.store = DemoExecutionStore(self.root / "demo")
        self.cfg = LitePortfolioConfig(disaster_daily_loss_pct=D("20"), hard_daily_loss_pct=D("30"))
        self.enterContext(mock.patch("catos_lite.okx_demo_client.MIN_INTERVAL_S", 0))
        self.enterContext(mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")))
        self.enterContext(mock.patch("catos_lite.okx_demo_reconcile.SUBMITTING_NOT_FOUND_MIN_AGE_S", 0))

    def _new_broker(self, sender: _R4FaultSender, store: DemoExecutionStore | None = None) -> odb.OkxDemoBroker:
        b = odb.OkxDemoBroker(odb.DemoCredentials("K", "S", "P"), sender=sender, post_only_wait_s=0.0, sleep=lambda _s: None)
        b.bind_store(store or self.store)
        return b

    def _seed_carry(self, broker: odb.OkxDemoBroker, qty: str = "2000"):
        broker.place_market(inst_id=SPOT, side="buy", qty=D(qty), cl_ord_id="r4sp1")
        broker.place_market(inst_id=SWAP, side="sell", qty=D(qty), cl_ord_id="r4sw1")

    def _add_adl_short_reduce(self, sender: _R4FaultSender, contracts: int, bill_id: str):
        sender.positions_contracts[SWAP] = sender.positions_contracts.get(SWAP, D("0")) + D(str(contracts))
        sender.adl_bills.append({
            "billId": bill_id, "type": "9", "subType": "126",
            "ts": str(int(time.time() * 1000) + 5000),
            "instId": SWAP, "sz": str(contracts), "px": "0.2001", "balChg": "0", "pnl": "0", "fee": "0",
        })

    def test_r4_p0_rebalance_two_omit_spot_then_final_snapshot_sees_spot_not_ok(self):
        sender = _R4FaultSender(equity_usdt="10000")
        broker = self._new_broker(sender)
        self._seed_carry(broker, "2000")
        self.store.get_or_update_risk_state(D("10000"), disaster_daily_loss_pct=D("20"))
        # preflight(10000), pre_reconcile(10000), reconcile_start(7000 -> hard), post_trade(7000),
        # flatten_pre(omit_spot), flatten_post(omit_spot), exec_final(ok -> sees 2000 DOGE).
        sender.equity_seq = ["10000", "10000", "7000", "7000", "7000", "7000", "7000"]
        sender.snap_faults = ["ok", "ok", "ok", "ok", "omit_spot", "omit_spot", "ok"]
        res = execute_demo_rebalance(
            broker, self.store, config=self.cfg, market_snap=_xs_market(0, flip=False), kill_switch_path=self.ks,
            virtual_targets_builder=lambda *_: ({sid: {} for sid in _instances()}, {}, []),
        )
        fl = res["emergency_flatten"]
        self.assertFalse(fl["ok"], fl)
        self.assertIn(SPOT, fl["remaining_positions"], fl)
        self.assertIn("flatten_incomplete", str(fl.get("halt_reason")))
        self.assertEqual(sender.true_book(), (D("2000"), D("0")))
        # Retry with healthy snapshots finishes cleanly.
        again = flatten_demo_account(broker, self.store, reason="hard_daily_loss_latched")
        self.assertTrue(again["ok"], again)
        self.assertEqual(sender.true_book(), (D("0"), D("0")))

    def test_r4_p0_rebalance_even_post_trade_omits_spot_final_snapshot_still_reconciles(self):
        sender = _R4FaultSender(equity_usdt="10000")
        broker = self._new_broker(sender)
        self._seed_carry(broker, "2000")
        self.store.get_or_update_risk_state(D("10000"), disaster_daily_loss_pct=D("20"))
        # Even post_trade + both flatten snapshots omit spot; only line-561 final snapshot sees 2000 DOGE.
        sender.equity_seq = ["10000", "10000", "7000", "7000", "7000", "7000", "7000"]
        sender.snap_faults = ["ok", "ok", "ok", "omit_spot", "omit_spot", "omit_spot", "ok"]
        res = execute_demo_rebalance(
            broker, self.store, config=self.cfg, market_snap=_xs_market(0, flip=False), kill_switch_path=self.ks,
            virtual_targets_builder=lambda *_: ({sid: {} for sid in _instances()}, {}, []),
        )
        fl = res["emergency_flatten"]
        self.assertFalse(fl["ok"], fl)
        self.assertEqual(D(fl["remaining_positions"][SPOT]), D("2000"))
        self.assertIn(SPOT, str(fl.get("halt_reason")))
        self.assertEqual(sender.true_book(), (D("2000"), D("0")))

    def test_r4_p1_adl_zeroed_swap_reconciled_during_hard_flatten_unblocks_spot(self):
        sender = _R4FaultSender(equity_usdt="10000")
        broker = self._new_broker(sender)
        self._seed_carry(broker, "2000")
        inst = _instances(carry_3_spot_swap={"state": "running", "last_qty": {SPOT: "2000", SWAP: "-2000"}})
        self.store.kv_set(demo_instances.INSTANCE_KV, inst)
        self.store.get_or_update_risk_state(D("10000"), disaster_daily_loss_pct=D("20"))
        self.store.get_or_update_risk_state(
            D("7000"), disaster_daily_loss_pct=D("20"), hard_daily_loss_pct=D("30"), kill_switch_path=self.ks,
        )
        # Exchange ADL zeroes SWAP short while ledger still holds -2000.
        self._add_adl_short_reduce(sender, 2, "adl_zero_1")
        self.assertEqual(sender.true_book(), (D("2000"), D("0")))
        sched = PortfolioScheduler(
            work_dir=self.root,
            get_store=lambda: self.store,
            get_instances=lambda: demo_instances.load_instances(self.store, self.cfg),
            run_rebalance=self.fail,
            refresh_account=dict,
            kill_switch_engaged=lambda: odb.is_kill_switch_engaged(self.ks),
            emergency_flatten=lambda reason, engage: emergency_flatten_instances(
                broker, self.store, config=self.cfg, reason=reason,
                kill_switch_path=self.ks, engage_kill_switch=engage,
            ),
        )
        did = sched.tick(now_utc=datetime(2026, 12, 24, 23, 0, tzinfo=UTC))
        self.assertEqual(did, "emergency:kill_switch_engaged:ok")
        self.assertEqual(sender.true_book(), (D("0"), D("0")))
        self.assertEqual(self.store.get_owned_positions_qty(), {})
        self.assertEqual(self.store.get_external_adjustments(pending_shares_only=True), [])
        self.assertFalse(self.store.kv_get("share_sync_mismatch"))

    def test_r4_p1_partial_adl_scheduler_and_manual_flatten_align_shares(self):
        work_dir = self.root / "api_r4"
        app = create_lite_app(
            project_root=Path.cwd(),
            data_dir=Path("__nonexistent_dir_for_stoploss_r4__"),
            work_dir=work_dir,
            dist_dir=self.root / "no-dist",
            external_kill_switch_path=self.ks,
        )
        client = TestClient(app)
        store = DemoExecutionStore(work_dir)
        sender = _R4FaultSender(equity_usdt="10000")
        broker = self._new_broker(sender, store)
        self._seed_carry(broker, "2000")
        inst = _instances(
            carry_3_spot_swap={"state": "running", "last_qty": {SPOT: "2000", SWAP: "-1000"}},
            donchian_ens_9={"state": "paused", "last_qty": {SWAP: "-1000"}},
        )
        store.kv_set(demo_instances.INSTANCE_KV, inst)
        # Partial ADL closes 1000 of the -2000 short; buyback rejects so remaining -1000 SWAP stays open.
        self._add_adl_short_reduce(sender, 1, "adl_part_1")
        sender.order_faults = ["reject_buyback"]
        res = emergency_flatten_instances(
            broker, store, config=self.cfg, reason="hard_daily_loss_latched",
            kill_switch_path=self.ks, engage_kill_switch=True,
        )
        self.assertFalse(res["ok"], res)
        # ADL reduced short to -1000 -> 1000 excess spot sold, 1000 spot kept to hedge -1000 SWAP (0 naked short).
        self.assertEqual(sender.true_book(), (D("1000"), D("-1000")))
        self.assertTrue(res["share_sync"]["aligned"], res["share_sync"])
        self.assertEqual(store.get_external_adjustments(pending_shares_only=True), [])
        self.assertFalse(store.kv_get("share_sync_mismatch"))
        # Manual flatten after buyback recovers closes remaining 1000/1000 cleanly and keeps shares aligned.
        with mock.patch.object(PortfolioRuntime, "connect_demo", return_value=(broker, {"ok": True})):
            r_fl = client.post("/api/lite/demo/flatten", json={"confirm_text": "全平模擬盤"})
            self.assertEqual(r_fl.status_code, 200, r_fl.text)
            fl_body = r_fl.json()["flatten"]
            self.assertTrue(fl_body["ok"], fl_body)
            self.assertTrue(fl_body["share_sync"]["aligned"], fl_body["share_sync"])
        self.assertEqual(sender.true_book(), (D("0"), D("0")))
        self.assertFalse(store.kv_get("share_sync_mismatch"))

    def test_r4_randomized_flatten_invariants_fixed_seed(self):
        rng = random.Random(20261226)
        snap_pool = ["ok", "omit_spot", "omit_swap", "empty_snap", "stale_swap_low", "stale_swap_high", "stale_after_fill"]
        ord_pool = ["ok", "ok", "partial_buyback", "reject_buyback", "reject_spot", "timeout_filled", "timeout_unfilled"]
        mkt_snap = _xs_market(0, flip=False)
        for idx in range(24):
            sc_root = self.root / f"fuzz_{idx}"
            sc_root.mkdir()
            ks = sc_root / "ks.jsonl"
            sdir = sc_root / "store"
            store = DemoExecutionStore(sdir)
            sender = _R4FaultSender(equity_usdt="10000")
            broker = self._new_broker(sender, store)
            init_q = D(rng.choice(["1000", "2000", "3000"]))
            broker.place_market(inst_id=SPOT, side="buy", qty=init_q, cl_ord_id=f"fsp{idx}")
            broker.place_market(inst_id=SWAP, side="sell", qty=init_q, cl_ord_id=f"fsw{idx}")
            store.get_or_update_risk_state(D("10000"), disaster_daily_loss_pct=D("20"))
            for step_i in range(rng.randint(1, 2)):
                if step_i > 0 and rng.random() < 0.5:
                    store = DemoExecutionStore(sdir)
                    broker = self._new_broker(sender, store)
                _, cur_sw = sender.true_book()
                if cur_sw < D("0") and (idx == 0 or rng.random() < 0.4):
                    adl_ct = min(rng.choice([1, 2]), int((-cur_sw) / _R4FaultSender.CT))
                    if adl_ct > 0:
                        self._add_adl_short_reduce(sender, adl_ct, f"adl_{idx}_{step_i}")
                sender.snaps_seen = []
                if idx == 1 and step_i == 0:
                    sender.equity_seq = ["10000", "10000", "7000", "7000", "7000", "7000", "7000"]
                    sender.snap_faults = ["ok", "ok", "ok", "ok", "omit_spot", "omit_spot", "ok"]
                    sender.order_faults = []
                    res = execute_demo_rebalance(
                        broker, store, config=self.cfg, market_snap=mkt_snap, kill_switch_path=ks,
                        virtual_targets_builder=lambda *_: ({sid: {} for sid in _instances()}, {}, []),
                    )
                    ok_flag = bool((res.get("emergency_flatten") or {}).get("ok"))
                else:
                    sender.snap_faults = [rng.choice(snap_pool) for _ in range(rng.randint(1, 3))]
                    sender.order_faults = [rng.choice(ord_pool) for _ in range(rng.randint(1, 2))]
                    try:
                        fl = flatten_demo_account(broker, store, reason="hard_daily_loss_latched")
                        ok_flag = bool(fl.get("ok"))
                    except ConnectionResetError:
                        ok_flag = False
                sp, sw = sender.true_book()
                self.assertGreaterEqual(sp + sw, D("0"), f"sc={idx} step={step_i} naked short sp={sp} sw={sw}")
                if ok_flag and (sp != D("0") or sw != D("0")):
                    # Only continuous all-empty-snapshot ghosts (pre-existing main behavior) can be exempt.
                    sp_vis = any(s_sp != D("0") for s_sp, _ in sender.snaps_seen) if sp != D("0") else False
                    sw_vis = any(s_sw != D("0") for _, s_sw in sender.snaps_seen) if sw != D("0") else False
                    self.assertFalse(sp_vis or sw_vis, f"sc={idx} step={step_i} false ok sp={sp} sw={sw} snaps={sender.snaps_seen}")
            # Healthy recovery + restart must converge to zero within 6 retries.
            sender.snap_faults, sender.order_faults, sender.equity_seq = [], [], []
            converged = False
            for r_i in range(6):
                if r_i == 2:
                    store = DemoExecutionStore(sdir)
                    broker = self._new_broker(sender, store)
                if r_i >= 4:
                    with mock.patch("catos_lite.okx_demo_reconcile.FILLS_CONFIRM_MIN_AGE_S", 0):
                        fl = flatten_demo_account(broker, store, reason="hard_daily_loss_latched")
                else:
                    fl = flatten_demo_account(broker, store, reason="hard_daily_loss_latched")
                sp, sw = sender.true_book()
                self.assertGreaterEqual(sp + sw, D("0"), f"sc={idx} rec={r_i} naked short sp={sp} sw={sw}")
                if fl.get("ok") and sp == D("0") and sw == D("0"):
                    converged = True
                    break
            self.assertTrue(converged, f"sc={idx} did not converge: book={sender.true_book()} owned={store.get_owned_positions_qty()}")


class StopLossR5(unittest.TestCase):
    """PR #25 第五輪複核回歸：單一最大見倉＋帳本連續確認規則，杜絕現貨/永續低報與雙異常誤結案。"""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ks = self.root / "kill.jsonl"
        self.ks.write_text(json.dumps({"action": "engage", "reason": "r5_ks", "actor": "operator"}) + "\n", encoding="utf-8")
        self.store = DemoExecutionStore(self.root / "demo")
        self.cfg = LitePortfolioConfig(disaster_daily_loss_pct=D("20"), hard_daily_loss_pct=D("30"))
        self.enterContext(mock.patch("catos_lite.okx_demo_client.MIN_INTERVAL_S", 0))
        self.enterContext(mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")))
        self.enterContext(mock.patch("catos_lite.okx_demo_reconcile.SUBMITTING_NOT_FOUND_MIN_AGE_S", 0))

    def _new_broker(self, sender: _R4FaultSender, store: DemoExecutionStore | None = None) -> odb.OkxDemoBroker:
        b = odb.OkxDemoBroker(odb.DemoCredentials("K", "S", "P"), sender=sender, post_only_wait_s=0.0, sleep=lambda _s: None)
        b.bind_store(store or self.store)
        return b

    def _new_sched(self, broker: odb.OkxDemoBroker, store: DemoExecutionStore | None = None, root: Path | None = None) -> PortfolioScheduler:
        s = store or self.store
        r = root or self.root
        return PortfolioScheduler(
            work_dir=r,
            get_store=lambda: s,
            get_instances=lambda: demo_instances.load_instances(s, self.cfg),
            run_rebalance=self.fail,
            refresh_account=dict,
            kill_switch_engaged=lambda: odb.is_kill_switch_engaged(self.ks),
            emergency_flatten=lambda reason, engage: emergency_flatten_instances(
                broker, s, config=self.cfg, reason=reason, kill_switch_path=self.ks, engage_kill_switch=engage,
            ),
        )

    def test_r5_p0_spot_low_then_mid_snapshot_recovers_then_final_omits_scheduler_must_not_settle(self):
        sender = _R4FaultSender(equity_usdt="10000")
        broker = self._new_broker(sender)
        broker.place_market(inst_id=SPOT, side="buy", qty=D("2000"), cl_ord_id="r5sp1")
        broker.place_market(inst_id=SWAP, side="sell", qty=D("2000"), cl_ord_id="r5sw1")
        # Snap 1 low-reports spot 1000, mid live_snap recovers to 2000, snap 3 omits spot (0).
        sender.snap_faults = ["stale_spot_low", "ok", "omit_spot"]
        sched = self._new_sched(broker)
        t0 = datetime(2026, 12, 24, 23, 0, tzinfo=UTC)
        did1 = sched.tick(now_utc=t0)
        self.assertEqual(did1, "emergency:kill_switch_engaged:incomplete")
        self.assertEqual(sender.true_book(), (D("1000"), D("0")), "must have closed SWAP and 1000 spot with no naked short")
        self.assertNotIn("emergency_settled", sched.state(), "scheduler must NOT settle while 1000 spot remains")
        # Next healthy tick flattens the remaining 1000 spot and settles cleanly.
        did2 = sched.tick(now_utc=t0 + timedelta(minutes=2))
        self.assertEqual(did2, "emergency:kill_switch_engaged:ok")
        self.assertEqual(sender.true_book(), (D("0"), D("0")))
        self.assertTrue(sched.state().get("emergency_settled"))

    def test_r5_p0_double_fault_spot_low_then_omit_without_mid_snapshot_recovers(self):
        sender = _R4FaultSender(equity_usdt="10000")
        broker = self._new_broker(sender)
        broker.place_market(inst_id=SPOT, side="buy", qty=D("2000"), cl_ord_id="r5sp2")
        # No SWAP -> no mid live_snap. Snap 1 low-reports 1000, snap 2 omits spot (0), confirmation snap sees 1000.
        sender.snap_faults = ["stale_spot_low", "omit_spot"]
        sched = self._new_sched(broker)
        t0 = datetime(2026, 12, 24, 23, 0, tzinfo=UTC)
        did1 = sched.tick(now_utc=t0)
        self.assertEqual(did1, "emergency:kill_switch_engaged:incomplete")
        self.assertEqual(sender.true_book(), (D("1000"), D("0")))
        self.assertNotIn("emergency_settled", sched.state())
        did2 = sched.tick(now_utc=t0 + timedelta(minutes=2))
        self.assertEqual(did2, "emergency:kill_switch_engaged:ok")
        self.assertEqual(sender.true_book(), (D("0"), D("0")))

    def test_r5_p0_double_fault_swap_low_then_omit_no_naked_short_and_recovers(self):
        sender = _R4FaultSender(equity_usdt="10000")
        broker = self._new_broker(sender)
        broker.place_market(inst_id=SPOT, side="buy", qty=D("2000"), cl_ord_id="r5sp3")
        broker.place_market(inst_id=SWAP, side="sell", qty=D("2000"), cl_ord_id="r5sw3")
        # Snap 1 low-reports SWAP (-1000), mid live_snap omits SWAP, post snap omits SWAP.
        sender.snap_faults = ["stale_swap_low", "omit_swap", "omit_swap"]
        sched = self._new_sched(broker)
        t0 = datetime(2026, 12, 24, 23, 0, tzinfo=UTC)
        did1 = sched.tick(now_utc=t0)
        self.assertEqual(did1, "emergency:kill_switch_engaged:incomplete")
        sp, sw = sender.true_book()
        self.assertGreaterEqual(sp + sw, D("0"), f"naked short: sp={sp}, sw={sw}")
        self.assertEqual((sp, sw), (D("1000"), D("-1000")))
        self.assertNotIn("emergency_settled", sched.state())
        did2 = sched.tick(now_utc=t0 + timedelta(minutes=2))
        self.assertEqual(did2, "emergency:kill_switch_engaged:ok")
        self.assertEqual(sender.true_book(), (D("0"), D("0")))

    def test_r5_p0_continuous_empty_confirms_ghost_can_settle_after_confirmation(self):
        sender = _R4FaultSender(equity_usdt="10000")
        broker = self._new_broker(sender)
        # Ledger thinks +2000 spot exists, exchange genuinely flat (closed manually on exchange).
        self.store.record_order(OrderResult("r5ghost", SPOT, "buy", "market", D("2000"), D("2000"), D("0.2"), D("0"), "FILLED"))
        sched = self._new_sched(broker)
        t0 = datetime(2026, 12, 24, 23, 0, tzinfo=UTC)
        did1 = sched.tick(now_utc=t0)
        self.assertEqual(did1, "emergency:kill_switch_engaged:ok")
        self.assertTrue(sched.state().get("emergency_settled"))
        self.assertFalse(str(sched.tick(now_utc=t0 + timedelta(minutes=2)) or "").startswith("emergency"))

    def test_r5_p0_final_reverify_snapshot_catches_remaining_even_after_repeated_omits(self):
        sender = _R4FaultSender(equity_usdt="10000")
        ks = self.root / "rebal_ks.jsonl"
        store = DemoExecutionStore(self.root / "rebal_demo")
        broker = self._new_broker(sender, store)
        broker.place_market(inst_id=SPOT, side="buy", qty=D("2000"), cl_ord_id="r5sp4")
        broker.place_market(inst_id=SWAP, side="sell", qty=D("2000"), cl_ord_id="r5sw4")
        store.get_or_update_risk_state(D("10000"), disaster_daily_loss_pct=D("20"))
        # preflight(10000), pre_reconcile(10000), reconcile_start(7000->hard), post_trade(omit_spot),
        # flatten_pre(omit_spot), flatten_post(omit_spot), confirm1(omit_spot), confirm2(omit_spot),
        # exec_final(ok -> sees 2000 DOGE!).
        sender.equity_seq = ["10000", "10000"] + ["7000"] * 7
        sender.snap_faults = ["ok", "ok", "ok", "omit_spot", "omit_spot", "omit_spot", "omit_spot", "omit_spot", "ok"]
        res = execute_demo_rebalance(
            broker, store, config=self.cfg, market_snap=_xs_market(0, flip=False), kill_switch_path=ks,
            virtual_targets_builder=lambda *_: ({sid: {} for sid in _instances()}, {}, []),
        )
        fl = res["emergency_flatten"]
        self.assertFalse(fl["ok"], fl)
        self.assertEqual(D(fl["remaining_positions"][SPOT]), D("2000"))
        self.assertEqual(sender.true_book(), (D("2000"), D("0")))

    def test_r5_randomized_multi_seed_double_fault_and_scheduler_invariants(self):
        snap_pool = ["omit_spot", "omit_swap", "empty_snap", "stale_spot_low", "stale_swap_low", "stale_swap_high", "stale_after_fill"]
        ord_pool = ["ok", "ok", "partial_buyback", "reject_buyback", "reject_spot", "timeout_filled", "timeout_unfilled"]
        for seed in (2602, 2701, 2702):
            rng = random.Random(seed)
            for idx in range(10):
                sc_root = self.root / f"r5_{seed}_{idx}"
                sc_root.mkdir()
                ks = sc_root / "ks.jsonl"
                ks.write_text(json.dumps({"action": "engage", "reason": "r5_fuzz", "actor": "operator"}) + "\n", encoding="utf-8")
                sdir = sc_root / "store"
                store = DemoExecutionStore(sdir)
                sender = _R4FaultSender(equity_usdt="10000")
                broker = self._new_broker(sender, store)
                init_sp = D(rng.choice(["2000", "3000"]))
                init_sw = D("0") if idx % 4 == 0 else -init_sp
                broker.place_market(inst_id=SPOT, side="buy", qty=init_sp, cl_ord_id=f"sp{seed}x{idx}")
                if init_sw < D("0"):
                    broker.place_market(inst_id=SWAP, side="sell", qty=-init_sw, cl_ord_id=f"sw{seed}x{idx}")
                if init_sw < D("0") and rng.random() < 0.35:
                    adl_ct = min(rng.choice([1, 2]), int((-init_sw) / _R4FaultSender.CT))
                    sender.positions_contracts[SWAP] += D(str(adl_ct))
                    sender.adl_bills.append({
                        "billId": f"adl_{seed}_{idx}", "type": "9", "subType": "126",
                        "ts": str(int(time.time() * 1000) + 5000),
                        "instId": SWAP, "sz": str(adl_ct), "px": "0.2001", "balChg": "0", "pnl": "0", "fee": "0",
                    })
                sched = PortfolioScheduler(
                    work_dir=sc_root, get_store=lambda s=store: s,
                    get_instances=lambda s=store: demo_instances.load_instances(s, self.cfg),
                    run_rebalance=self.fail, refresh_account=dict,
                    kill_switch_engaged=lambda p=ks: odb.is_kill_switch_engaged(p),
                    emergency_flatten=lambda reason, engage, b=broker, s=store, p=ks: emergency_flatten_instances(
                        b, s, config=self.cfg, reason=reason, kill_switch_path=p, engage_kill_switch=engage,
                    ),
                )
                f1, f2 = rng.choice(snap_pool), rng.choice(snap_pool)
                sender.snap_faults = [f1, "ok", f2] if idx % 2 == 0 else [f1, f2]
                sender.order_faults = [rng.choice(ord_pool)]
                sender.snaps_seen = []
                t = datetime(2026, 12, 24, 23, 0, tzinfo=UTC)
                did1 = sched.tick(now_utc=t) or ""
                sp, sw = sender.true_book()
                self.assertGreaterEqual(sp + sw, D("0"), f"seed={seed} idx={idx} naked short sp={sp} sw={sw}")
                if sp != D("0") or sw != D("0"):
                    self.assertFalse(did1.endswith(":ok"), f"seed={seed} idx={idx} false ok sp={sp} sw={sw} faults={[f1, f2]}")
                    self.assertFalse(sched.state().get("emergency_settled"), f"seed={seed} idx={idx} premature settle sp={sp} sw={sw}")
                # Recovery across restart must converge to zero and settle cleanly.
                sender.snap_faults, sender.order_faults = [], []
                converged = False
                for r_i in range(6):
                    if r_i == 2:
                        store = DemoExecutionStore(sdir)
                        broker = self._new_broker(sender, store)
                        sched = PortfolioScheduler(
                            work_dir=sc_root, get_store=lambda s=store: s,
                            get_instances=lambda s=store: demo_instances.load_instances(s, self.cfg),
                            run_rebalance=self.fail, refresh_account=dict,
                            kill_switch_engaged=lambda p=ks: odb.is_kill_switch_engaged(p),
                            emergency_flatten=lambda reason, engage, b=broker, s=store, p=ks: emergency_flatten_instances(
                                b, s, config=self.cfg, reason=reason, kill_switch_path=p, engage_kill_switch=engage,
                            ),
                        )
                    t += timedelta(minutes=2)
                    if r_i >= 4:
                        with mock.patch("catos_lite.okx_demo_reconcile.FILLS_CONFIRM_MIN_AGE_S", 0):
                            did = sched.tick(now_utc=t) or ""
                    else:
                        did = sched.tick(now_utc=t) or ""
                    sp, sw = sender.true_book()
                    self.assertGreaterEqual(sp + sw, D("0"), f"seed={seed} idx={idx} rec={r_i} naked short sp={sp} sw={sw}")
                    if sp == D("0") and sw == D("0") and (did.endswith(":ok") or sched.state().get("emergency_settled")):
                        converged = True
                        break
                self.assertTrue(converged, f"seed={seed} idx={idx} did not converge: book={sender.true_book()}")


class StopLossR6(unittest.TestCase):
    """PR #25 第六輪複核回歸：整輪見倉傳遞（含預檢/盤中/監控）、跨輪重啟持久化與持續漏報，及真無倉有限次結案。"""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ks = self.root / "kill.jsonl"
        self.store = DemoExecutionStore(self.root / "demo")
        self.cfg = LitePortfolioConfig(disaster_daily_loss_pct=D("20"), hard_daily_loss_pct=D("30"))
        self.enterContext(mock.patch("catos_lite.okx_demo_client.MIN_INTERVAL_S", 0))
        self.enterContext(mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")))
        self.enterContext(mock.patch("catos_lite.okx_demo_reconcile.SUBMITTING_NOT_FOUND_MIN_AGE_S", 0))

    def _new_broker(self, sender: _R4FaultSender, store: DemoExecutionStore | None = None) -> odb.OkxDemoBroker:
        b = odb.OkxDemoBroker(odb.DemoCredentials("K", "S", "P"), sender=sender, post_only_wait_s=0.0, sleep=lambda _s: None)
        b.bind_store(store or self.store)
        return b

    def _new_sched(self, broker: odb.OkxDemoBroker, store: DemoExecutionStore, root: Path, ks: Path) -> PortfolioScheduler:
        return PortfolioScheduler(
            work_dir=root,
            get_store=lambda: store,
            get_instances=lambda: demo_instances.load_instances(store, self.cfg),
            run_rebalance=self.fail,
            refresh_account=dict,
            kill_switch_engaged=lambda: odb.is_kill_switch_engaged(ks),
            emergency_flatten=lambda reason, engage: emergency_flatten_instances(
                broker, store, config=self.cfg, reason=reason, kill_switch_path=ks, engage_kill_switch=engage,
            ),
        )

    def test_r6_p0_rebalance_hard_on_snap3_then_persistent_omit_spot_never_reports_ok_and_survives_restart(self):
        sender = _R4FaultSender(equity_usdt="10000")
        broker = self._new_broker(sender)
        broker.place_market(inst_id=SPOT, side="buy", qty=D("2000"), cl_ord_id="r6sp1")
        broker.place_market(inst_id=SWAP, side="sell", qty=D("2000"), cl_ord_id="r6sw1")
        self.store.get_or_update_risk_state(D("10000"), disaster_daily_loss_pct=D("20"))
        # Snap 1 (preflight), Snap 2 (pre_reconcile), Snap 3 (reconcile_start -> hard 7000) see SPOT +2000.
        # Snap 4 (post_trade) onward persistently omits SPOT forever until recovered!
        sender.equity_seq = ["10000", "10000"] + ["7000"] * 12
        sender.snap_faults = ["ok", "ok", "ok"] + ["omit_spot"] * 12
        res = execute_demo_rebalance(
            broker, self.store, config=self.cfg, market_snap=_xs_market(0, flip=False), kill_switch_path=self.ks,
            virtual_targets_builder=lambda *_: ({sid: {} for sid in _instances()}, {}, []),
        )
        fl = res["emergency_flatten"]
        self.assertFalse(fl["ok"], fl)
        self.assertEqual(D(fl["remaining_positions"][SPOT]), D("2000"))
        self.assertIn(SPOT, str(fl.get("halt_reason")))
        self.assertEqual(sender.true_book(), (D("2000"), D("0")))

        # Restart process while spot is STILL omitted -> must carry persisted sighting and still NOT report ok!
        restarted_store = DemoExecutionStore(self.root / "demo")
        restarted_broker = self._new_broker(sender, restarted_store)
        sender.snap_faults = ["omit_spot"] * 6
        fl2 = flatten_demo_account(restarted_broker, restarted_store, reason="hard_daily_loss_latched")
        self.assertFalse(fl2["ok"], fl2)
        self.assertEqual(D(fl2["remaining_positions"][SPOT]), D("2000"))
        self.assertEqual(sender.true_book(), (D("2000"), D("0")))

        # Once snapshots recover, remaining 2000 spot flattens cleanly and settles.
        sender.snap_faults = []
        fl3 = flatten_demo_account(restarted_broker, restarted_store, reason="hard_daily_loss_latched")
        self.assertTrue(fl3["ok"], fl3)
        self.assertEqual(sender.true_book(), (D("0"), D("0")))

    def test_r6_p0_monitor_refresh_sighting_carries_into_emergency_flatten_when_spot_omitted(self):
        sender = _R4FaultSender(equity_usdt="10000")
        broker = self._new_broker(sender)
        broker.place_market(inst_id=SPOT, side="buy", qty=D("2000"), cl_ord_id="r6monsp")
        broker.place_market(inst_id=SWAP, side="sell", qty=D("2000"), cl_ord_id="r6monsw")
        self.store.get_or_update_risk_state(D("10000"), disaster_daily_loss_pct=D("20"))
        rt = PortfolioRuntime(project_root=self.root, work_dir=self.store.work_dir, kill_switch_path=self.ks)
        rt.config = lambda: self.cfg
        view = {
            "equity_usdt_exact": "7000", "equity_known": True, "marks": {SPOT: "0.2", SWAP: "0.2001"},
            "positions": [{"inst_id": SWAP, "qty": "-2000"}],
            "spot": [{"ccy": "DOGE", "qty": "2000"}],
        }
        rt._write_account(self.store, view, self.store.account_rev())
        # Immediately after monitor sees SPOT +2000 and triggers hard latch, snapshots persistently omit SPOT.
        sender.snap_faults = ["omit_spot"] * 8
        sched = self._new_sched(broker, self.store, self.root, self.ks)
        t0 = datetime(2026, 12, 24, 23, 0, tzinfo=UTC)
        did1 = sched.tick(now_utc=t0)
        self.assertIn(did1, ("emergency:hard_daily_loss_latched:incomplete", "emergency:kill_switch_engaged:incomplete"))
        self.assertEqual(sender.true_book(), (D("2000"), D("0")))
        self.assertNotIn("emergency_settled", sched.state())
        # Recovery flattens remaining 2000 spot cleanly.
        sender.snap_faults = []
        did2 = sched.tick(now_utc=t0 + timedelta(minutes=2))
        self.assertTrue(str(did2).endswith(":ok"), did2)
        self.assertEqual(sender.true_book(), (D("0"), D("0")))

    def test_r6_opposite_direction_genuinely_flat_exchange_settles_within_finite_retries_even_after_prior_sighting(self):
        sender = _R4FaultSender(equity_usdt="10000")
        broker = self._new_broker(sender)
        broker.place_market(inst_id=SPOT, side="buy", qty=D("2000"), cl_ord_id="r6opsp")
        self.store.get_or_update_risk_state(D("10000"), disaster_daily_loss_pct=D("20"))
        # First, rebalance sees SPOT +2000 on snaps 1-3, then user manually closes SPOT on exchange (genuinely 0).
        sender.equity_seq = ["10000", "10000"] + ["7000"] * 10
        orig_send = sender.send
        bal_calls = {"n": 0}

        def send_then_manual_close(method, target, headers, body):
            if target.split("?", 1)[0] == "/api/v5/account/balance":
                bal_calls["n"] += 1
                if bal_calls["n"] == 4:
                    sender.spot_balances["DOGE"] = D("0")
            return orig_send(method, target, headers, body)

        sender.send = send_then_manual_close
        res = execute_demo_rebalance(
            broker, self.store, config=self.cfg, market_snap=_xs_market(0, flip=False), kill_switch_path=self.ks,
            virtual_targets_builder=lambda *_: ({sid: {} for sid in _instances()}, {}, []),
        )
        # Same run where SPOT was just seen refuses premature ok=True.
        self.assertFalse(res["emergency_flatten"]["ok"])
        # Without fill/bill proof, empty snapshots NEVER falsely report ok=True: after 3 retries it enters
        # needs_reconcile (locked, stops blind retries, monitor keeps running), and manual rearm clears it!
        sched = self._new_sched(broker, self.store, self.root, self.ks)
        t = datetime(2026, 12, 24, 23, 0, tzinfo=UTC)
        saw_needs_reconcile = False
        for r_i in range(5):
            if r_i == 1:
                self.store = DemoExecutionStore(self.root / "demo")
                broker = self._new_broker(sender, self.store)
                sched = self._new_sched(broker, self.store, self.root, self.ks)
            t += timedelta(minutes=2)
            did = sched.tick(now_utc=t) or ""
            self.assertFalse(did.endswith(":ok"), f"empty snapshots must never fabricate ok=True: {did}")
            self.assertNotIn("emergency_settled", sched.state())
            if did.endswith(":needs_reconcile"):
                saw_needs_reconcile = True
                break
        self.assertTrue(saw_needs_reconcile, f"must enter needs_reconcile after retry cap; state={sched.state()}")
        # After entering needs_reconcile, further ticks stop retrying flatten automatically (monitor only).
        post_cnt = len(_posted(sender))
        did_quiet = sched.tick(now_utc=t + timedelta(minutes=2)) or ""
        self.assertFalse(did_quiet.startswith("emergency:"), did_quiet)
        self.assertEqual(len(_posted(sender)), post_cnt)
        # Operator reconciles on exchange (genuinely 0), clears kill-switch, and clears via rearm helper.
        from catos_lite.risk_gate import FLATTEN_NEEDS_RECONCILE_KV, clear_reconciled_flatten_state

        self.assertTrue(clear_reconciled_flatten_state(self.store, snap=broker.get_snapshot(), actor="operator_rearm"))
        self.assertFalse((self.store.kv_get(FLATTEN_NEEDS_RECONCILE_KV) or {}).get("active"))
        self.assertEqual(self.store.kv_get("flatten_seen_v1"), {})

    def test_r6_prior_sighting_cleared_immediately_after_adl_reconciliation(self):
        sender = _R4FaultSender(equity_usdt="10000")
        broker = self._new_broker(sender)
        broker.place_market(inst_id=SPOT, side="buy", qty=D("2000"), cl_ord_id="r6adlsp")
        broker.place_market(inst_id=SWAP, side="sell", qty=D("2000"), cl_ord_id="r6adlsw")
        # Persist prior sightings of both legs (as if monitor/earlier rebalance saw them).
        self.store.kv_set("flatten_seen_v1", {
            SPOT: {"qty": "2000", "empty_rounds": 0},
            SWAP: {"qty": "-2000", "empty_rounds": 0},
        })
        # Exchange ADL zeroes SWAP short.
        sender.positions_contracts[SWAP] = D("0")
        sender.adl_bills.append({
            "billId": "r6_adl_zero", "type": "9", "subType": "126",
            "ts": str(int(time.time() * 1000) + 5000),
            "instId": SWAP, "sz": "2", "px": "0.2001", "balChg": "0", "pnl": "0", "fee": "0",
        })
        fl = flatten_demo_account(broker, self.store, reason="hard_daily_loss_latched")
        self.assertTrue(fl["ok"], fl)
        self.assertEqual(sender.true_book(), (D("0"), D("0")))
        self.assertEqual(self.store.kv_get("flatten_seen_v1"), {})


class StopLossR7(unittest.TestCase):
    """PR #25 第七輪複核回歸：證據驅動剩倉（空快照不歸零）、SWAP 照紀錄只減倉、現貨查可用餘額與待核對狀態機。"""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ks = self.root / "kill.jsonl"
        self.store = DemoExecutionStore(self.root / "demo")
        self.cfg = LitePortfolioConfig(disaster_daily_loss_pct=D("20"), hard_daily_loss_pct=D("30"))
        self.enterContext(mock.patch("catos_lite.okx_demo_client.MIN_INTERVAL_S", 0))
        self.enterContext(mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")))
        self.enterContext(mock.patch("catos_lite.okx_demo_reconcile.SUBMITTING_NOT_FOUND_MIN_AGE_S", 0))

    def _new_broker(self, sender: _R4FaultSender, store: DemoExecutionStore | None = None) -> odb.OkxDemoBroker:
        b = odb.OkxDemoBroker(odb.DemoCredentials("K", "S", "P"), sender=sender, post_only_wait_s=0.0, sleep=lambda _s: None)
        b.bind_store(store or self.store)
        return b

    def test_r7_p0_persistent_omit_spot_never_clears_or_reports_ok_enters_needs_reconcile_and_monitor_resumes_flatten(self):
        from catos_lite.risk_gate import FLATTEN_NEEDS_RECONCILE_KV, FLATTEN_SEEN_KV, merge_account_view_seen

        sender = _R4FaultSender(equity_usdt="10000")
        broker = self._new_broker(sender)
        broker.place_market(inst_id=SPOT, side="buy", qty=D("2000"), cl_ord_id="r7sp1")
        broker.place_market(inst_id=SWAP, side="sell", qty=D("2000"), cl_ord_id="r7sw1")
        self.store.get_or_update_risk_state(D("10000"), disaster_daily_loss_pct=D("20"))
        # Snap 3 hits hard line; Snap 4 onward persistently omits SPOT.
        sender.equity_seq = ["10000", "10000"] + ["7000"] * 30
        sender.snap_faults = ["ok", "ok", "ok"] + ["omit_spot"] * 40
        res = execute_demo_rebalance(
            broker, self.store, config=self.cfg, market_snap=_xs_market(0, flip=False), kill_switch_path=self.ks,
            virtual_targets_builder=lambda *_: ({sid: {} for sid in _instances()}, {}, []),
        )
        self.assertFalse(res["emergency_flatten"]["ok"])
        self.assertEqual(sender.true_book(), (D("2000"), D("0")))

        # Restart and run 5 scheduler retries while SPOT stays omitted: NEVER clear record or report ok=True!
        restarted_store = DemoExecutionStore(self.root / "demo")
        restarted_broker = self._new_broker(sender, restarted_store)
        flatten_calls = {"n": 0}
        monitor_calls = {"n": 0}

        def _monitor_refresh():
            monitor_calls["n"] += 1
            s = restarted_broker.get_snapshot()
            view = {
                "equity_usdt_exact": str(s.equity_usdt), "equity_known": True,
                "positions": [{"inst_id": k, "qty": str(v)} for k, v in s.positions_qty.items() if k.endswith("-SWAP")],
                "spot": [{"ccy": k.split("-")[0], "qty": str(v)} for k, v in s.positions_qty.items() if not k.endswith("-SWAP")],
                "marks": {},
            }
            seen_next, nr_next = merge_account_view_seen(restarted_store, view, restarted_store.get_owned_positions_qty())
            updates = {FLATTEN_SEEN_KV: seen_next}
            if nr_next is not None:
                updates[FLATTEN_NEEDS_RECONCILE_KV] = nr_next
            restarted_store.kv_set_many(updates)
            return view

        def _em_flatten(reason, engage):
            flatten_calls["n"] += 1
            return emergency_flatten_instances(
                restarted_broker, restarted_store, config=self.cfg, reason=reason,
                kill_switch_path=self.ks, engage_kill_switch=engage,
            )

        sched = PortfolioScheduler(
            work_dir=self.root,
            get_store=lambda: restarted_store,
            get_instances=lambda: demo_instances.load_instances(restarted_store, self.cfg),
            run_rebalance=self.fail,
            refresh_account=_monitor_refresh,
            kill_switch_engaged=lambda: odb.is_kill_switch_engaged(self.ks),
            emergency_flatten=_em_flatten,
        )
        t = datetime(2026, 12, 24, 23, 0, tzinfo=UTC)
        dids: list[str] = []
        for _ in range(5):
            t += timedelta(minutes=6)
            did = sched.tick(now_utc=t) or ""
            dids.append(did)
            self.assertFalse(
                did.startswith("emergency:") and did.endswith(":ok"),
                f"must NEVER report emergency ok while 2000 DOGE remains: {dids}",
            )
            self.assertNotIn("emergency_settled", sched.state())
            self.assertEqual(sender.true_book(), (D("2000"), D("0")))
        # Entered needs_reconcile on 3rd retry, stopped blind flatten retries (3 calls total), monitor ran!
        self.assertIn("needs_reconcile", dids[2], dids)
        self.assertEqual(flatten_calls["n"], 3, f"must stop blind retries after cap: {dids}")
        self.assertGreaterEqual(monitor_calls["n"], 2, "monitor must keep running during needs_reconcile")
        nr = restarted_store.kv_get(FLATTEN_NEEDS_RECONCILE_KV)
        self.assertTrue(nr.get("active"))
        self.assertEqual(D(nr["remaining_positions"][SPOT]), D("2000"))

        # Snapshots recover -> monitor sees 2000 DOGE -> immediately resumes flatten and settles!
        sender.snap_faults = []
        t += timedelta(minutes=6)
        did_rec = sched.tick(now_utc=t) or ""
        self.assertTrue(did_rec.startswith("emergency:") and did_rec.endswith(":ok"), did_rec)
        self.assertEqual(sender.true_book(), (D("0"), D("0")))
        self.assertFalse((restarted_store.kv_get(FLATTEN_NEEDS_RECONCILE_KV) or {}).get("active"))
        self.assertEqual(restarted_store.kv_get(FLATTEN_SEEN_KV), {})

    def test_r7_p0_restart_manual_flatten_with_low_spot_then_omit_keeps_remaining_1000(self):
        work_dir = self.root / "api_r7"
        app = create_lite_app(
            project_root=Path.cwd(),
            data_dir=Path("__nonexistent_dir_for_stoploss_r7__"),
            work_dir=work_dir,
            dist_dir=self.root / "no-dist",
            external_kill_switch_path=self.ks,
        )
        client = TestClient(app)
        store = DemoExecutionStore(work_dir)
        sender = _R4FaultSender(equity_usdt="10000")
        broker = self._new_broker(sender, store)
        broker.place_market(inst_id=SPOT, side="buy", qty=D("2000"), cl_ord_id="r7msp")
        # Prior run saw 2000 DOGE and persisted it.
        store.kv_set("flatten_seen_v1", {SPOT: {"qty": "2000", "no_progress_rounds": 0}})

        # Restart store; manual flatten hits snap low-report (1000), balance query also low-report (1000),
        # sells 1000, then post-trade snapshots omit spot (0). Must NOT report ok=True!
        restarted_store = DemoExecutionStore(work_dir)
        restarted_broker = self._new_broker(sender, restarted_store)
        sender.snap_faults = ["stale_spot_low", "stale_spot_low", "omit_spot", "omit_spot", "omit_spot"]
        with mock.patch.object(PortfolioRuntime, "connect_demo", return_value=(restarted_broker, {"ok": True})):
            r1 = client.post("/api/lite/demo/flatten", json={"confirm_text": "全平模擬盤"})
            self.assertEqual(r1.status_code, 200, r1.text)
            fl1 = r1.json()["flatten"]
            self.assertFalse(fl1["ok"], fl1)
            self.assertEqual(D(fl1["remaining_positions"][SPOT]), D("1000"))
            self.assertEqual(sender.true_book(), (D("1000"), D("0")))
            self.assertEqual(D(restarted_store.kv_get("flatten_seen_v1")[SPOT]["qty"]), D("1000"))

            # Snapshots recover -> manual flatten closes the remaining 1000 cleanly.
            sender.snap_faults = []
            r2 = client.post("/api/lite/demo/flatten", json={"confirm_text": "全平模擬盤"})
            self.assertEqual(r2.status_code, 200, r2.text)
            self.assertTrue(r2.json()["flatten"]["ok"], r2.json()["flatten"])
            self.assertEqual(sender.true_book(), (D("0"), D("0")))

    def test_r7_p0_swap_omitted_sends_reduce_only_from_record_and_accepts_51169_proof(self):
        # Subcase A: SWAP -2000 was seen, then persistently omitted -> sends reduceOnly buyback from record and flattens!
        sender = _R4FaultSender(equity_usdt="10000")
        broker = self._new_broker(sender)
        broker.place_market(inst_id=SPOT, side="buy", qty=D("2000"), cl_ord_id="r7swsp1")
        broker.place_market(inst_id=SWAP, side="sell", qty=D("2000"), cl_ord_id="r7swsw1")
        self.store.kv_set("flatten_seen_v1", {
            SPOT: {"qty": "2000", "no_progress_rounds": 0},
            SWAP: {"qty": "-2000", "no_progress_rounds": 0},
        })
        sender.snap_faults = ["omit_swap"] * 8
        fl_a = flatten_demo_account(broker, self.store, reason="hard_daily_loss_latched")
        self.assertTrue(fl_a["ok"], fl_a)
        self.assertEqual(sender.true_book(), (D("0"), D("0")))

        # Subcase B: SWAP -2000 was manually closed on exchange (true 0) -> reduceOnly gets 51169 proof -> clears & settles!
        store_b = DemoExecutionStore(self.root / "demo_b")
        sender_b = _R4FaultSender(equity_usdt="10000")
        broker_b = self._new_broker(sender_b, store_b)
        broker_b.place_market(inst_id=SWAP, side="sell", qty=D("2000"), cl_ord_id="r7swsw2")
        store_b.kv_set("flatten_seen_v1", {SWAP: {"qty": "-2000", "no_progress_rounds": 0}})
        sender_b.positions_contracts[SWAP] = D("0")  # genuinely closed on exchange
        fl_b = flatten_demo_account(broker_b, store_b, reason="hard_daily_loss_latched")
        self.assertTrue(fl_b["ok"], fl_b)
        self.assertEqual(store_b.kv_get("flatten_seen_v1"), {})
        self.assertTrue(any("51169" in str(o.get("reason", "")) for o in fl_b["executed_orders"]), fl_b)

    def test_r7_p0_spot_omitted_queries_available_balance_and_never_oversells_or_leaves_naked_short(self):
        sender = _R4FaultSender(equity_usdt="10000")
        broker = self._new_broker(sender)
        broker.place_market(inst_id=SPOT, side="buy", qty=D("2000"), cl_ord_id="r7avsp")
        self.store.kv_set("flatten_seen_v1", {SPOT: {"qty": "2000", "no_progress_rounds": 0}})
        # Snap 1 omits spot, then available-balance query sees 2000 -> sells exact 2000 and finishes cleanly!
        sender.snap_faults = ["omit_spot", "ok"]
        fl = flatten_demo_account(broker, self.store, reason="hard_daily_loss_latched")
        self.assertTrue(fl["ok"], fl)
        self.assertEqual(sender.true_book(), (D("0"), D("0")))

    def test_r7_needs_reconcile_blocks_new_entries_until_manual_rearm_or_full_preflight(self):
        from catos_lite.risk_gate import FLATTEN_NEEDS_RECONCILE_KV

        work_dir = self.root / "api_r7_rearm"
        app = create_lite_app(
            project_root=Path.cwd(),
            data_dir=Path("__nonexistent_dir_for_stoploss_r7_rearm__"),
            work_dir=work_dir,
            dist_dir=self.root / "no-dist",
            external_kill_switch_path=self.ks,
        )
        client = TestClient(app)
        store = DemoExecutionStore(work_dir)
        sender = _R4FaultSender(equity_usdt="10000")
        broker = self._new_broker(sender, store)
        store.get_or_update_risk_state(D("10000"), disaster_daily_loss_pct=D("20"))
        store.kv_set_many({
            "flatten_seen_v1": {SPOT: {"qty": "2000", "no_progress_rounds": 3}},
            FLATTEN_NEEDS_RECONCILE_KV: {"active": True, "remaining_positions": {SPOT: "2000"}},
        })
        gate = DemoEntryRiskGate(store=store, config=self.cfg, kill_switch_path=self.ks)
        dec = gate.check(D("10000"))
        self.assertFalse(dec.allow_increase)
        self.assertIn("flatten_needs_reconcile", dec.reasons)

        # Operator verifies exchange is genuinely flat (0 DOGE) and runs /api/lite/demo/rearm -> clears!
        with mock.patch.object(PortfolioRuntime, "connect_demo", return_value=(broker, {"ok": True})):
            r_rearm = client.post("/api/lite/demo/rearm", json={"confirm_text": "解除日損鎖定"})
            self.assertEqual(r_rearm.status_code, 200, r_rearm.text)
        self.assertFalse((store.kv_get(FLATTEN_NEEDS_RECONCILE_KV) or {}).get("active"))
        self.assertEqual(store.kv_get("flatten_seen_v1"), {})
        gate2 = DemoEntryRiskGate(store=store, config=self.cfg, kill_switch_path=self.ks)
        self.assertTrue(gate2.check(D("10000")).allow_increase)

    def test_r7_p0_partial_buyback_with_stale_spot_low_never_shrinks_seen_qty_or_false_ok(self):
        sender = _R4FaultSender(equity_usdt="10000")
        broker = self._new_broker(sender)
        broker.place_market(inst_id=SPOT, side="buy", qty=D("2000"), cl_ord_id="r7lowsp")
        broker.place_market(inst_id=SWAP, side="sell", qty=D("2000"), cl_ord_id="r7lowsw")
        self.store.get_or_update_risk_state(D("10000"), disaster_daily_loss_pct=D("20"))

        # Step 1: rebalance sees 2000 DOGE, hits hard line on snap 3, swap partial buyback (-2000 -> -1000),
        # post-trade snap under-reports spot as 1000. Persisted seen MUST stay 2000 (not shrink to 1000)!
        sender.equity_seq = ["10000", "10000"] + ["7000"] * 16
        sender.snap_faults = ["ok", "ok", "ok"] + ["stale_spot_low"] * 16
        sender.order_faults = ["partial_buyback"]
        res = execute_demo_rebalance(
            broker, self.store, config=self.cfg, market_snap=_xs_market(0, flip=False),
            kill_switch_path=self.ks,
            virtual_targets_builder=lambda *_: ({k: {} for k in ("core_tsmom_1d", "donchian_ens_9", "xsmom_14d_stagger7", "carry_3_spot_swap")}, {}, []),
        )
        fl0 = res["emergency_flatten"]
        self.assertFalse(fl0["ok"], fl0)
        self.assertEqual(D(self.store.kv_get("flatten_seen_v1")[SPOT]["qty"]), D("2000"))

        # Step 2: retry still under-reports spot as 1000; swap closes -1000->0, spot sells 1000 (1000 left).
        # Must NOT report ok=True while 1000 DOGE remains!
        sender.snap_faults = ["stale_spot_low"] * 8
        sender.order_faults = []
        fl1 = flatten_demo_account(broker, self.store, reason="hard_daily_loss_latched")
        self.assertFalse(fl1["ok"], fl1)
        self.assertEqual(D(fl1["remaining_positions"][SPOT]), D("1000"))
        self.assertEqual(sender.true_book(), (D("1000"), D("0")))

        # Step 3: snapshots recover -> sells remaining 1000 and settles cleanly.
        sender.snap_faults = []
        fl2 = flatten_demo_account(broker, self.store, reason="hard_daily_loss_latched")
        self.assertTrue(fl2["ok"], fl2)
        self.assertEqual(sender.true_book(), (D("0"), D("0")))

    def test_r7_scheduler_retries_unfinished_emergency_even_when_owned_zero_after_stale_snap(self):
        sender = _R4FaultSender(equity_usdt="10000")
        broker = self._new_broker(sender)
        broker.place_market(inst_id=SPOT, side="buy", qty=D("1000"), cl_ord_id="r7stsp")
        self.ks.write_text(json.dumps({"action": "engage", "reason": "r7_ks", "actor": "operator"}) + "\n", encoding="utf-8")
        sched = PortfolioScheduler(
            work_dir=self.root,
            get_store=lambda: self.store,
            get_instances=lambda: demo_instances.load_instances(self.store, self.cfg),
            run_rebalance=self.fail,
            refresh_account=lambda: {},
            kill_switch_engaged=lambda: odb.is_kill_switch_engaged(self.ks),
            emergency_flatten=lambda reason, engage: emergency_flatten_instances(
                broker, self.store, config=self.cfg, reason=reason, kill_switch_path=self.ks, engage_kill_switch=engage,
            ),
        )
        # First tick sells 1000 (owned -> {}), but post-trade snapshot is stale -> incomplete (not settled).
        sender.snap_faults = ["ok", "stale_after_fill", "stale_after_fill", "stale_after_fill"]
        t = datetime(2026, 12, 24, 23, 0, tzinfo=UTC)
        did1 = sched.tick(now_utc=t) or ""
        self.assertTrue(did1.startswith("emergency:") and did1.endswith(":incomplete"), did1)
        self.assertEqual(self.store.get_owned_positions_qty(), {})
        self.assertNotIn("emergency_settled", sched.state())

        # Second tick (snapshots healthy): MUST still run emergency verification and settle!
        sender.snap_faults = []
        did2 = sched.tick(now_utc=t + timedelta(minutes=6)) or ""
        self.assertTrue(did2.startswith("emergency:") and did2.endswith(":ok"), did2)
        self.assertTrue(sched.state().get("emergency_settled"))
