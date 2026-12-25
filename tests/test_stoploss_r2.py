"""PR 25 第二輪。只用假的成交、合成行情與隔離帳本。"""

from dataclasses import replace
from decimal import Decimal as D
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock

from catos_lite import demo_instances, okx_demo_broker as odb
from catos_lite.broker import OrderResult
from catos_lite.config import LitePortfolioConfig
from catos_lite.demo_instances import rebalance_instances
from catos_lite.ledger import LitePaperEngine
from catos_lite.okx_demo_execution import execute_demo_rebalance, flatten_demo_account
from catos_lite.okx_demo_store import DemoExecutionStore
from catos_lite.portfolio_runtime import PortfolioRuntime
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
