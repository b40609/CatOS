"""Minimal-diff Demo-only regression tests for stop-loss latches, unknown equity, and hard-flatten share sync.

Scope:
1. Demo last snapshot (in-reconcile & post-trade) reaching soft/hard daily-loss line persists latch and blocks increases.
2. Exact 7-decimal baseline boundary, zero-equity baseline guard, Taipei midnight rollover, process restart, pause isolation.
3. Missing/unparseable totalEq: pre-trade blocks increase while allowing reduce without latching/flattening; post-trade never falsely latches; explicit "0" still hard-flattens.
4. Post-trade hard flatten rejected/partial: returns ok=False with real kill_switch state, preserves/scales strategy shares across reopen, and NEVER writes a fake last_run.ok=True onto paused strategies.
"""

from __future__ import annotations

from tests.legacy_exchange import setUpModule  # noqa: F401
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from catos_lite import okx_demo_broker as odb
from catos_lite.config import LitePortfolioConfig
from catos_lite.demo_instances import load_instances, rebalance_instances, save_instances
from catos_lite.ledger import MarketSeriesStore
from catos_lite.okx_demo_execution import execute_demo_rebalance
from catos_lite.okx_demo_store import DemoExecutionStore
from catos_lite.reconciler import is_kill_switch_engaged
from tests.test_catos_lite_cut2 import FakeOkxDemoSender
from tests.test_catos_lite_phase_a import _xs_market

D = Decimal
ZERO = D("0")


class _EquitySeqSender(FakeOkxDemoSender):
    """Fake OKX sender returning a scripted equity sequence on each /account/balance read."""

    def __init__(self, equity_seq: list[str], *, fallback_equity: str = "10000"):
        super().__init__(equity_usdt=equity_seq[0] if equity_seq else fallback_equity)
        self._seq = list(equity_seq)
        self._fallback = fallback_equity

    def send(self, method, target, headers, body):
        if target.split("?", 1)[0] == "/api/v5/account/balance":
            self.equity_usdt = self._seq.pop(0) if self._seq else self._fallback
        return super().send(method, target, headers, body)


class _MissingEqSender(FakeOkxDemoSender):
    """Fake OKX sender injecting missing / empty / unparseable / explicit totalEq values."""

    def __init__(self, tokens: list[str | None]):
        super().__init__(equity_usdt="10000")
        self._tokens = list(tokens)

    def send(self, method, target, headers, body):
        code, raw = super().send(method, target, headers, body)
        if target.split("?", 1)[0] == "/api/v5/account/balance":
            tok = self._tokens.pop(0) if self._tokens else "10000"
            obj = json.loads(raw.decode("utf-8"))
            if tok is None:
                obj["data"][0].pop("totalEq", None)
            else:
                obj["data"][0]["totalEq"] = tok
            return code, json.dumps(obj).encode("utf-8")
        return code, raw


class _HardFlattenSender(_EquitySeqSender):
    """Fake OKX sender that rejects or partially fills reduceOnly orders."""

    def __init__(self, seq: list[str], *, partial_ratio: Decimal = ZERO):
        super().__init__(seq)
        self._partial_ratio = partial_ratio

    def send(self, method, target, headers, body):
        if target.split("?", 1)[0] == "/api/v5/trade/order" and method == "POST":
            payload = json.loads(body.decode("utf-8"))
            if payload.get("reduceOnly"):
                if self._partial_ratio <= ZERO:
                    return 200, json.dumps({
                        "code": "1",
                        "msg": "fail",
                        "data": [{"clOrdId": payload.get("clOrdId", ""), "sCode": "51008", "sMsg": "rejected"}],
                    }).encode("utf-8")
                req_sz = D(str(payload["sz"]))
                half_sz = max(D("1"), (req_sz * self._partial_ratio).to_integral_value())
                if half_sz < req_sz:
                    payload["sz"] = str(half_sz)
                    return super().send(method, target, headers, json.dumps(payload).encode("utf-8"))
        return super().send(method, target, headers, body)


class DemoStopLossSmallFixesTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        self.ks = self.root / "ks.jsonl"
        self.store = DemoExecutionStore(self.root / "store")
        self.cfg = LitePortfolioConfig(
            disaster_daily_loss_pct=D("10"),
            hard_daily_loss_pct=D("15"),
            carry_spot_pct=ZERO,
        )
        self.mkt = MarketSeriesStore(data_dir=Path("__nonexistent_synthetic_only__"))
        self._p1 = mock.patch("catos_lite.okx_demo_client.MIN_INTERVAL_S", 0)
        self._p2 = mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok"))
        self._p1.start()
        self._p2.start()

    def tearDown(self) -> None:
        self._p2.stop()
        self._p1.stop()
        self._td.cleanup()

    def _new_broker(self, sender: FakeOkxDemoSender, store: DemoExecutionStore | None = None) -> odb.OkxDemoBroker:
        b = odb.OkxDemoBroker(
            odb.DemoCredentials("K", "S", "P"),
            sender=sender,
            post_only_wait_s=0.0,
            sleep=lambda _s: None,
        )
        b.bind_store(store or self.store)
        return b

    def test_demo_last_reconcile_snapshot_soft_breach_persists_and_blocks_later_increase_after_rebound_and_restart(self):
        sender = _EquitySeqSender(["10000", "10000", "9000", "10000", "10000", "10000", "10000"])
        broker = self._new_broker(sender)
        mkt = _xs_market(0, flip=False)
        targets_open = lambda *_: (
            {"core_tsmom_1d": {"BTC-USDT-SWAP": D("1000")}, "donchian_ens_9": {}, "xsmom_14d_stagger7": {}, "carry_3_spot_swap": {}},
            {}, [],
        )
        res1 = execute_demo_rebalance(
            broker, self.store, config=self.cfg, market_snap=mkt, kill_switch_path=self.ks,
            virtual_targets_builder=targets_open,
        )
        self.assertTrue(res1["disaster_latched"], f"return must reflect persisted soft latch: {res1}")
        self.assertFalse(res1.get("hard_latched", False))
        self.assertEqual(res1["executed_orders"], [], "must not open new position when reconcile snap breaches soft")

        restarted_store = DemoExecutionStore(self.root / "store")
        self.assertTrue(bool(restarted_store.kv_get("disaster_latched", False)))
        restarted_broker = self._new_broker(sender, restarted_store)
        res2 = execute_demo_rebalance(
            restarted_broker, restarted_store, config=self.cfg, market_snap=mkt, kill_switch_path=self.ks,
            virtual_targets_builder=targets_open,
        )
        self.assertTrue(res2["disaster_latched"])
        self.assertEqual(res2["executed_orders"], [], "rebounded run after restart must still block new increase")

    def test_demo_post_trade_snapshot_soft_breach_persists_and_allows_reduce_only(self):
        sender = _EquitySeqSender(["10000", "10000", "10000", "9000", "10000", "10000", "10000", "10000"])
        broker = self._new_broker(sender)
        mkt = _xs_market(0, flip=False)
        res1 = execute_demo_rebalance(
            broker, self.store, config=self.cfg, market_snap=mkt, kill_switch_path=self.ks,
            virtual_targets_builder=lambda *_: (
                {"core_tsmom_1d": {"BTC-USDT-SWAP": D("2000")}, "donchian_ens_9": {}, "xsmom_14d_stagger7": {}, "carry_3_spot_swap": {}},
                {}, [],
            ),
        )
        self.assertTrue(res1["executed_orders"], "initial healthy open should execute")
        self.assertTrue(res1["disaster_latched"], "snap_after breaching soft line must persist & return disaster_latched=True")
        self.assertTrue(bool(DemoExecutionStore(self.root / "store").kv_get("disaster_latched", False)))

        res2 = execute_demo_rebalance(
            broker, self.store, config=self.cfg, market_snap=mkt, kill_switch_path=self.ks,
            virtual_targets_builder=lambda *_: (
                {"core_tsmom_1d": {"BTC-USDT-SWAP": D("-1000")}, "donchian_ens_9": {}, "xsmom_14d_stagger7": {}, "carry_3_spot_swap": {}},
                {}, [],
            ),
        )
        self.assertTrue(res2["disaster_latched"])
        self.assertEqual(sender.positions_contracts.get("BTC-USDT-SWAP", ZERO), ZERO, "reversal must stop at flat 0")
        self.assertIn("BTC-USDT-SWAP:soft_latched_blocked_reversal_open", res2["skipped"])

    def test_demo_reconcile_hard_breach_persists_both_soft_and_hard_latched_and_engages_ks(self):
        sender = _EquitySeqSender(["10000", "10000", "8500", "10000", "10000"])
        broker = self._new_broker(sender)
        broker.place_market(inst_id="BTC-USDT-SWAP", side="buy", qty=D("0.01"), cl_ord_id="seedlong1")
        res = execute_demo_rebalance(
            broker, self.store, config=self.cfg, market_snap=_xs_market(0, flip=False), kill_switch_path=self.ks,
            virtual_targets_builder=lambda *_: (
                {"core_tsmom_1d": {"BTC-USDT-SWAP": D("2000")}, "donchian_ens_9": {}, "xsmom_14d_stagger7": {}, "carry_3_spot_swap": {}},
                {}, [],
            ),
        )
        self.assertTrue(res["disaster_latched"])
        self.assertTrue(res["hard_latched"])
        self.assertTrue(bool(self.store.kv_get("disaster_latched", False)))
        self.assertTrue(bool(self.store.kv_get("hard_latched", False)))
        self.assertTrue(is_kill_switch_engaged(self.ks))
        self.assertEqual(sender.positions_contracts.get("BTC-USDT-SWAP", ZERO), ZERO)

    def test_demo_pause_new_entries_does_not_falsely_persist_disaster_latch(self):
        sender = _EquitySeqSender(["10000", "10000", "10000", "10000"])
        broker = self._new_broker(sender)
        paused_cfg = LitePortfolioConfig(
            disaster_daily_loss_pct=D("10"),
            hard_daily_loss_pct=D("15"),
            carry_spot_pct=ZERO,
            pause_new_entries=True,
        )
        res = execute_demo_rebalance(
            broker, self.store, config=paused_cfg, market_snap=_xs_market(0, flip=False), kill_switch_path=self.ks,
            virtual_targets_builder=lambda *_: (
                {"core_tsmom_1d": {"BTC-USDT-SWAP": D("1000")}, "donchian_ens_9": {}, "xsmom_14d_stagger7": {}, "carry_3_spot_swap": {}},
                {}, [],
            ),
        )
        self.assertFalse(res["disaster_latched"])
        self.assertFalse(bool(self.store.kv_get("disaster_latched", False)))
        self.assertEqual(res["executed_orders"], [])

    def test_demo_exact_7_decimal_baseline_zero_equity_guard_and_cross_day_latch_persistence(self):
        t_day1 = datetime(2026, 12, 24, 10, 0, tzinfo=UTC)
        r0 = self.store.get_or_update_risk_state(ZERO, disaster_daily_loss_pct=D("10"), hard_daily_loss_pct=D("15"), now_utc=t_day1)
        self.assertEqual(r0["day_baseline_equity"], ZERO)
        self.assertIsNone(self.store.kv_get("day_baseline_equity"))

        r1 = self.store.get_or_update_risk_state(D("1000.0000004"), disaster_daily_loss_pct=D("10"), hard_daily_loss_pct=D("15"), now_utc=t_day1)
        self.assertFalse(r1["disaster_latched"])
        r2 = self.store.get_or_update_risk_state(D("900.00000036"), disaster_daily_loss_pct=D("10"), hard_daily_loss_pct=D("15"), now_utc=t_day1 + timedelta(minutes=5))
        self.assertTrue(r2["disaster_latched"], f"exact 10% loss on 7-decimal baseline must latch: {r2}")
        self.assertFalse(r2["hard_latched"])

        t_day2 = datetime(2026, 12, 24, 17, 0, tzinfo=UTC)
        r3 = self.store.get_or_update_risk_state(D("1050"), disaster_daily_loss_pct=D("10"), hard_daily_loss_pct=D("15"), now_utc=t_day2)
        self.assertTrue(r3["disaster_latched"], "crossing Taipei midnight must NOT auto-clear soft latch")
        self.assertEqual(r3["day_baseline_equity"], D("1050"))

    def test_demo_post_trade_missing_or_unparseable_total_eq_does_not_latch_or_flatten(self):
        sender = _MissingEqSender(["10000", "10000", "10000", None, "10000"])
        broker = self._new_broker(sender)
        res = execute_demo_rebalance(
            broker, self.store, config=self.cfg, market_snap=_xs_market(0, flip=False), kill_switch_path=self.ks,
            virtual_targets_builder=lambda *_: (
                {"core_tsmom_1d": {"BTC-USDT-SWAP": D("1000")}, "donchian_ens_9": {}, "xsmom_14d_stagger7": {}, "carry_3_spot_swap": {}},
                {}, [],
            ),
        )
        self.assertTrue(res["ok"], res)
        self.assertFalse(res["disaster_latched"])
        self.assertFalse(res["hard_latched"])
        self.assertFalse(is_kill_switch_engaged(self.ks))
        self.assertGreater(sender.positions_contracts.get("BTC-USDT-SWAP", ZERO), ZERO)

        for bad_tok in ("", "N/A"):
            s_bad = _MissingEqSender(["10000", "10000", "10000", bad_tok, "10000"])
            st_bad = DemoExecutionStore(self.root / f"store_bad_{len(bad_tok)}")
            ks_bad = self.root / f"ks_bad_{len(bad_tok)}.jsonl"
            b_bad = self._new_broker(s_bad, st_bad)
            r_bad = execute_demo_rebalance(
                b_bad, st_bad, config=self.cfg, market_snap=_xs_market(0, flip=False), kill_switch_path=ks_bad,
                virtual_targets_builder=lambda *_: (
                    {"core_tsmom_1d": {"BTC-USDT-SWAP": D("1000")}, "donchian_ens_9": {}, "xsmom_14d_stagger7": {}, "carry_3_spot_swap": {}},
                    {}, [],
                ),
            )
            self.assertTrue(r_bad["ok"], r_bad)
            self.assertFalse(r_bad["disaster_latched"])
            self.assertFalse(r_bad["hard_latched"])
            self.assertGreater(s_bad.positions_contracts.get("BTC-USDT-SWAP", ZERO), ZERO)

        # Explicit "0" from exchange IS known and MUST trigger hard latch + flatten.
        sender2 = _MissingEqSender(["10000", "10000", "10000", "0", "0"])
        store2 = DemoExecutionStore(self.root / "store_zero_eq")
        ks2 = self.root / "ks_zero_eq.jsonl"
        broker2 = self._new_broker(sender2, store2)
        res2 = execute_demo_rebalance(
            broker2, store2, config=self.cfg, market_snap=_xs_market(0, flip=False), kill_switch_path=ks2,
            virtual_targets_builder=lambda *_: (
                {"core_tsmom_1d": {"BTC-USDT-SWAP": D("1000")}, "donchian_ens_9": {}, "xsmom_14d_stagger7": {}, "carry_3_spot_swap": {}},
                {}, [],
            ),
        )
        self.assertTrue(res2["hard_latched"])
        self.assertTrue(is_kill_switch_engaged(ks2))
        self.assertEqual(sender2.positions_contracts.get("BTC-USDT-SWAP", ZERO), ZERO)

    def test_demo_third_snapshot_missing_total_eq_blocks_increase_allows_reduce_no_latch(self):
        sender = _MissingEqSender(["10000", "10000", None, "10000", "10000"])
        broker = self._new_broker(sender)
        res = execute_demo_rebalance(
            broker, self.store, config=self.cfg, market_snap=_xs_market(0, flip=False), kill_switch_path=self.ks,
            virtual_targets_builder=lambda *_: (
                {"core_tsmom_1d": {"BTC-USDT-SWAP": D("1000")}, "donchian_ens_9": {}, "xsmom_14d_stagger7": {}, "carry_3_spot_swap": {}},
                {}, [],
            ),
        )
        self.assertTrue(res["ok"], res)
        self.assertEqual(sender.positions_contracts.get("BTC-USDT-SWAP", ZERO), ZERO)
        self.assertFalse(res["disaster_latched"])
        self.assertFalse(res["hard_latched"])
        self.assertFalse(is_kill_switch_engaged(self.ks))

        store2 = DemoExecutionStore(self.root / "store_red")
        ks2 = self.root / "ks_red.jsonl"
        sender2 = _MissingEqSender(["10000", "10000", "10000", None, "10000", "10000"])
        broker2 = self._new_broker(sender2, store2)
        broker2.place_market(inst_id="BTC-USDT-SWAP", side="buy", qty=D("0.03"), cl_ord_id="seedr2long1")
        res2 = execute_demo_rebalance(
            broker2, store2, config=self.cfg, market_snap=_xs_market(0, flip=False), kill_switch_path=ks2,
            virtual_targets_builder=lambda *_: (
                {"core_tsmom_1d": {"BTC-USDT-SWAP": D("600")}, "donchian_ens_9": {}, "xsmom_14d_stagger7": {}, "carry_3_spot_swap": {}},
                {}, [],
            ),
        )
        self.assertTrue(res2["ok"], res2)
        self.assertFalse(res2["disaster_latched"])
        self.assertFalse(res2["hard_latched"])
        self.assertGreater(sender2.positions_contracts.get("BTC-USDT-SWAP", ZERO), ZERO)
        self.assertLess(sender2.positions_contracts.get("BTC-USDT-SWAP", ZERO), D("3"))

    def test_demo_post_trade_hard_flatten_rejected_returns_not_ok_and_real_ks_state(self):
        sender = _HardFlattenSender(["10000", "10000", "10000", "8000", "8000", "8000", "8000"], partial_ratio=ZERO)
        broker = self._new_broker(sender)
        res = execute_demo_rebalance(
            broker, self.store, config=self.cfg, market_snap=_xs_market(0, flip=False), kill_switch_path=self.ks,
            virtual_targets_builder=lambda *_: (
                {"core_tsmom_1d": {"BTC-USDT-SWAP": D("1000")}, "donchian_ens_9": {}, "xsmom_14d_stagger7": {}, "carry_3_spot_swap": {}},
                {}, [],
            ),
        )
        self.assertGreater(sender.positions_contracts.get("BTC-USDT-SWAP", ZERO), ZERO)
        self.assertFalse(res["ok"], f"rejected post-trade hard flatten MUST NOT return ok=True: {res}")
        self.assertTrue(res["halted"])
        self.assertTrue(res["hard_latched"])
        self.assertTrue(res["disaster_latched"])
        self.assertTrue(res["kill_switch_engaged"])
        self.assertIsInstance(res.get("emergency_flatten"), dict)
        self.assertFalse(res["emergency_flatten"]["ok"])

    def test_demo_post_trade_hard_flatten_rejected_and_partial_keeps_shares_aligned_after_reopen(self):
        snap = self.mkt.snapshot_at(self.mkt.default_paper_start_index())

        st_rej = DemoExecutionStore(self.root / "st_rej")
        ks_rej = self.root / "ks_rej.jsonl"
        s_rej = _HardFlattenSender(["10000", "10000", "10000", "8000", "8000", "8000", "8000"], partial_ratio=ZERO)
        b_rej = self._new_broker(s_rej, st_rej)
        insts_rej = load_instances(st_rej, self.cfg)
        insts_rej["core_tsmom_1d"]["state"] = "running"
        save_instances(st_rej, insts_rej)
        r_rej = rebalance_instances(
            b_rej, st_rej, config=self.cfg, market_snap=snap, instances=insts_rej, trigger="test_rej", kill_switch_path=ks_rej,
        )
        self.assertFalse(r_rej["ok"])
        st_rej_re = DemoExecutionStore(self.root / "st_rej")
        owned_rej = st_rej_re.get_owned_positions_qty()
        self.assertTrue(owned_rej)
        insts_rej_re = load_instances(st_rej_re, self.cfg)
        sum_shares_rej: dict[str, Decimal] = {}
        for rec in insts_rej_re.values():
            for iid, q in (rec.get("last_qty") or {}).items():
                sum_shares_rej[iid] = sum_shares_rej.get(iid, ZERO) + D(q)
        self.assertEqual(sum_shares_rej, owned_rej)

        st_part = DemoExecutionStore(self.root / "st_part")
        ks_part = self.root / "ks_part.jsonl"
        s_part = _HardFlattenSender(["10000", "10000", "10000", "8000", "8000", "8000", "8000"], partial_ratio=D("0.5"))
        b_part = self._new_broker(s_part, st_part)
        insts_part = load_instances(st_part, self.cfg)
        insts_part["core_tsmom_1d"]["state"] = "running"
        insts_part["donchian_ens_9"]["state"] = "running"
        save_instances(st_part, insts_part)
        r_part = rebalance_instances(
            b_part, st_part, config=self.cfg, market_snap=snap, instances=insts_part, trigger="test_part", kill_switch_path=ks_part,
        )
        self.assertFalse(r_part["ok"])
        st_part_re = DemoExecutionStore(self.root / "st_part")
        owned_part = st_part_re.get_owned_positions_qty()
        self.assertTrue(owned_part)
        insts_part_re = load_instances(st_part_re, self.cfg)
        sum_shares_part: dict[str, Decimal] = {}
        for rec in insts_part_re.values():
            for iid, q in (rec.get("last_qty") or {}).items():
                sum_shares_part[iid] = sum_shares_part.get(iid, ZERO) + D(q)
        self.assertEqual(sum_shares_part, owned_part)

    def test_demo_hard_flatten_rejected_keeps_paused_strategy_last_run_untouched(self):
        """Reproduce round-3 review blocker 3: paused strategy must NEVER get last_run.ok=True when hard flatten fails."""
        snap = self.mkt.snapshot_at(self.mkt.default_paper_start_index())

        # Case A: paused strategy holds 0.01 BTC with last_run=None; running strategy opens ~0.02 BTC then hard flatten is rejected.
        st = DemoExecutionStore(self.root / "st_paused_none")
        ks = self.root / "ks_paused_none.jsonl"
        sender = _HardFlattenSender(["10000", "10000", "10000", "8000", "8000", "8000", "8000"], partial_ratio=ZERO)
        broker = self._new_broker(sender, st)
        broker.place_market(inst_id="BTC-USDT-SWAP", side="buy", qty=D("0.01"), cl_ord_id="seedpaused1")
        insts = load_instances(st, self.cfg)
        insts["donchian_ens_9"]["state"] = "paused"
        insts["donchian_ens_9"]["last_qty"] = {"BTC-USDT-SWAP": "0.01"}
        insts["donchian_ens_9"]["last_run"] = None
        insts["donchian_ens_9"]["runs"] = []
        insts["core_tsmom_1d"]["state"] = "running"
        save_instances(st, insts)

        res = rebalance_instances(
            broker, st, config=self.cfg, market_snap=snap, instances=insts, trigger="test_paused_none", kill_switch_path=ks,
        )
        self.assertFalse(res["ok"])

        st_re = DemoExecutionStore(self.root / "st_paused_none")
        insts_re = load_instances(st_re, self.cfg)
        owned_re = st_re.get_owned_positions_qty()
        self.assertIsNone(insts_re["donchian_ens_9"].get("last_run"), f"paused strategy must NOT gain fake ok=True last_run: {insts_re['donchian_ens_9'].get('last_run')}")
        self.assertEqual(insts_re["donchian_ens_9"].get("runs"), [])
        self.assertEqual(insts_re["donchian_ens_9"].get("last_qty"), {"BTC-USDT-SWAP": "0.01"})
        self.assertFalse(insts_re["core_tsmom_1d"]["last_run"]["ok"])
        sum_shares: dict[str, Decimal] = {}
        for rec in insts_re.values():
            for iid, q in (rec.get("last_qty") or {}).items():
                sum_shares[iid] = sum_shares.get(iid, ZERO) + D(q)
        self.assertEqual(sum_shares, owned_re)

        # Case B: paused strategy has prior error last_run and partial hard flatten executes -> prior last_run preserved, shares synced.
        st2 = DemoExecutionStore(self.root / "st_paused_prev")
        ks2 = self.root / "ks_paused_prev.jsonl"
        sender2 = _HardFlattenSender(["10000", "10000", "10000", "8000", "8000", "8000", "8000"], partial_ratio=D("0.5"))
        broker2 = self._new_broker(sender2, st2)
        broker2.place_market(inst_id="BTC-USDT-SWAP", side="buy", qty=D("0.01"), cl_ord_id="seedpaused2")
        prev_run = {"ts": "2026-12-25T00:00:00Z", "trigger": "manual", "ok": False, "error": "prior_err"}
        insts2 = load_instances(st2, self.cfg)
        insts2["donchian_ens_9"]["state"] = "paused"
        insts2["donchian_ens_9"]["last_qty"] = {"BTC-USDT-SWAP": "0.01"}
        insts2["donchian_ens_9"]["last_run"] = dict(prev_run)
        insts2["donchian_ens_9"]["runs"] = [dict(prev_run)]
        insts2["core_tsmom_1d"]["state"] = "running"
        save_instances(st2, insts2)

        res2 = rebalance_instances(
            broker2, st2, config=self.cfg, market_snap=snap, instances=insts2, trigger="test_paused_part", kill_switch_path=ks2,
        )
        self.assertFalse(res2["ok"])
        st2_re = DemoExecutionStore(self.root / "st_paused_prev")
        insts2_re = load_instances(st2_re, self.cfg)
        owned2_re = st2_re.get_owned_positions_qty()
        self.assertEqual(insts2_re["donchian_ens_9"].get("last_run"), prev_run, "paused strategy must keep its prior last_run unchanged")
        self.assertEqual(insts2_re["donchian_ens_9"].get("runs"), [prev_run])
        self.assertFalse(insts2_re["core_tsmom_1d"]["last_run"]["ok"])
        sum_shares2: dict[str, Decimal] = {}
        for rec in insts2_re.values():
            for iid, q in (rec.get("last_qty") or {}).items():
                sum_shares2[iid] = sum_shares2.get(iid, ZERO) + D(q)
        self.assertEqual(sum_shares2, owned2_re)


if __name__ == "__main__":
    unittest.main()
