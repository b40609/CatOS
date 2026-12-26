"""Minimal-diff regression tests for the 3 original stop-loss defects before beta release.

1. Demo: last snapshot reaching the soft daily-loss line must persist the latch and block subsequent increases.
2. Paper: when increase is blocked (soft latch or pause_new_entries), reversal open leg must be blocked (cut to 0)
   while close and partial reduction still work, and multi-strategy net exposure may never expand.
3. Exact threshold boundary (7-decimal baseline), Taipei midnight rollover, process restart, and non-loss block isolation.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
import json
from pathlib import Path
import random
import tempfile
import unittest
from unittest import mock

from catos_lite import okx_demo_broker as odb
from catos_lite.config import LitePortfolioConfig
from catos_lite.demo_instances import load_instances, rebalance_instances, save_instances
from catos_lite.ledger import LitePaperEngine, MarketSeriesStore
from catos_lite.okx_demo_execution import execute_demo_rebalance
from catos_lite.okx_demo_store import DemoExecutionStore
from catos_lite.reconciler import is_kill_switch_engaged
from tests.test_catos_lite_cut2 import FakeOkxDemoSender
from tests.test_catos_lite_phase_a import _xs_market

D = Decimal
ZERO = D("0")


class _EquitySeqSender(FakeOkxDemoSender):
    """Fake OKX sender that returns a scripted equity sequence on each /account/balance read."""

    def __init__(self, equity_seq: list[str], *, fallback_equity: str = "10000"):
        super().__init__(equity_usdt=equity_seq[0] if equity_seq else fallback_equity)
        self._seq = list(equity_seq)
        self._fallback = fallback_equity

    def send(self, method, target, headers, body):
        if target.split("?", 1)[0] == "/api/v5/account/balance":
            self.equity_usdt = self._seq.pop(0) if self._seq else self._fallback
        return super().send(method, target, headers, body)


class DemoSoftLatchSmallFixesTests(unittest.TestCase):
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
        # Reproduce review.md: preflight=10000, snap=10000, reconcile_snap=9000 (exact -10% soft), snap_after=10000.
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

        # Restart store -> soft latch MUST survive restart even after equity rebounded to 10000.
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
        # preflight=10000, snap=10000, reconcile_snap=10000 (opens long), snap_after=9000 (hits -10% soft!).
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

        # Next run rebounds to 10000 and tries to reverse to -1000: MUST close existing long, NEVER open short!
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
        # Reproduce review.md: 10000, 10000, 8500 (-15% hard), 10000 -> both latches & KS must be True in store and return.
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
        self.assertTrue(res["disaster_latched"], f"return disaster_latched must match persisted hard/soft latch: {res}")
        self.assertTrue(res["hard_latched"], f"return hard_latched must be True: {res}")
        self.assertTrue(bool(self.store.kv_get("disaster_latched", False)))
        self.assertTrue(bool(self.store.kv_get("hard_latched", False)))
        self.assertTrue(is_kill_switch_engaged(self.ks))
        self.assertEqual(sender.positions_contracts.get("BTC-USDT-SWAP", ZERO), ZERO)

    def test_demo_pause_new_entries_does_not_falsely_persist_disaster_latch(self):
        # Non-loss block_increase (pause_new_entries) must block opening WITHOUT setting disaster_latched.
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
        # Zero equity must NOT establish a 0 baseline that disables daily loss for the whole day.
        r0 = self.store.get_or_update_risk_state(ZERO, disaster_daily_loss_pct=D("10"), hard_daily_loss_pct=D("15"), now_utc=t_day1)
        self.assertEqual(r0["day_baseline_equity"], ZERO)
        self.assertIsNone(self.store.kv_get("day_baseline_equity"))

        # 7-decimal baseline 1000.0000004 must NOT be rounded to 6 decimals; exact -10% (900.00000036) must latch!
        r1 = self.store.get_or_update_risk_state(D("1000.0000004"), disaster_daily_loss_pct=D("10"), hard_daily_loss_pct=D("15"), now_utc=t_day1)
        self.assertFalse(r1["disaster_latched"])
        r2 = self.store.get_or_update_risk_state(D("900.00000036"), disaster_daily_loss_pct=D("10"), hard_daily_loss_pct=D("15"), now_utc=t_day1 + timedelta(minutes=5))
        self.assertTrue(r2["disaster_latched"], f"exact 10% loss on 7-decimal baseline must latch: {r2}")
        self.assertFalse(r2["hard_latched"])

        # Cross Taipei midnight (UTC 16:00+): baseline updates to new day's positive equity, but soft latch stays True!
        t_day2 = datetime(2026, 12, 24, 17, 0, tzinfo=UTC)
        r3 = self.store.get_or_update_risk_state(D("1050"), disaster_daily_loss_pct=D("10"), hard_daily_loss_pct=D("15"), now_utc=t_day2)
        self.assertTrue(r3["disaster_latched"], "crossing Taipei midnight must NOT auto-clear soft latch")
        self.assertEqual(r3["day_baseline_equity"], D("1050"))


class PaperBlockIncreaseReversalTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        self.mkt = MarketSeriesStore(data_dir=Path("__nonexistent_synthetic_only__"))
        self.engine = LitePaperEngine(work_dir=self.root / "paper", market_store=self.mkt)

    def tearDown(self) -> None:
        self._td.cleanup()

    def _set_vpos(self, conn, sid: str, inst_id: str, qty: Decimal, px: Decimal) -> None:
        conn.execute(
            """
            INSERT OR REPLACE INTO virtual_positions
              (strategy_id, inst_id, qty, avg_entry_px, realized_pnl, fees_paid, funding_pnl)
            VALUES (?, ?, ?, ?, '0', '0', '0')
            """,
            (sid, inst_id, str(qty), str(px)),
        )
        rows = conn.execute("SELECT qty FROM virtual_positions WHERE inst_id = ?", (inst_id,)).fetchall()
        net_q = sum((D(r["qty"]) for r in rows), ZERO)
        if net_q == ZERO:
            conn.execute("DELETE FROM exchange_positions WHERE inst_id = ?", (inst_id,))
        else:
            conn.execute(
                """
                INSERT OR REPLACE INTO exchange_positions
                  (inst_id, qty, avg_entry_px, isolated_margin, td_mode, leverage)
                VALUES (?, ?, ?, '0', 'cross', '3')
                """,
                (inst_id, str(net_q), str(px)),
            )

    def _get_vpos(self, conn, sid: str, inst_id: str) -> Decimal:
        row = conn.execute(
            "SELECT qty FROM virtual_positions WHERE strategy_id = ? AND inst_id = ?", (sid, inst_id)
        ).fetchone()
        return D(row["qty"]) if row else ZERO

    def test_paper_block_increase_whole_round_blocks_reversal_and_mixed_while_allowing_pure_reduce(self):
        # Whole-round gate under block_increase=True:
        # 1) A mixed/reversal round (+1 -> -0.5 BTC, +2 -> +1 ETH, +10 -> +20 SOL) places ZERO orders and preserves all positions.
        # 2) A standalone reversal round (+1 -> -0.5 BTC) is also blocked completely.
        # 3) A pure close + partial-reduce round (+1 -> 0 BTC, +2 -> +1 ETH, +10 -> +10 SOL) executes normally.
        prices = {"BTC-USDT-SWAP": D("50000"), "ETH-USDT-SWAP": D("3000"), "SOL-USDT-SWAP": D("150")}
        cfg = self.engine.get_config()
        with self.engine._connect() as conn:
            self._set_vpos(conn, "core_tsmom_1d", "BTC-USDT-SWAP", D("1"), D("50000"))
            self._set_vpos(conn, "core_tsmom_1d", "ETH-USDT-SWAP", D("2"), D("3000"))
            self._set_vpos(conn, "core_tsmom_1d", "SOL-USDT-SWAP", D("10"), D("150"))
            res_mix = self.engine._apply_single_writer_deltas(
                conn,
                cfg=cfg,
                prices=prices,
                target_virtual={
                    "core_tsmom_1d": {
                        "BTC-USDT-SWAP": D("-0.5"),  # reversal
                        "ETH-USDT-SWAP": D("1.0"),   # partial reduction
                        "SOL-USDT-SWAP": D("20"),    # same-dir increase
                    },
                    "donchian_ens_9": {"BTC-USDT-SWAP": D("0")},
                    "xsmom_14d_stagger7": {},
                    "carry_3_spot_swap": {},
                },
                exec_modes={"BTC-USDT-SWAP": "TAKER", "ETH-USDT-SWAP": "TAKER", "SOL-USDT-SWAP": "TAKER"},
                run_key="rev_test_1",
                reason="rebalance",
                block_increase=True,
            )
            self.assertEqual(res_mix["executed_orders"], [], f"mixed/reversal round must place no orders: {res_mix}")
            self.assertEqual(self._get_vpos(conn, "core_tsmom_1d", "BTC-USDT-SWAP"), D("1"))
            self.assertEqual(self._get_vpos(conn, "core_tsmom_1d", "ETH-USDT-SWAP"), D("2"))
            self.assertEqual(self._get_vpos(conn, "core_tsmom_1d", "SOL-USDT-SWAP"), D("10"))
            self.assertIn("BTC-USDT-SWAP:soft_latch_round_blocked", res_mix["skipped"])
            self.assertIn("SOL-USDT-SWAP:soft_latch_round_blocked", res_mix["skipped"])

            res_red = self.engine._apply_single_writer_deltas(
                conn,
                cfg=cfg,
                prices=prices,
                target_virtual={
                    "core_tsmom_1d": {
                        "BTC-USDT-SWAP": ZERO,
                        "ETH-USDT-SWAP": D("1.0"),
                        "SOL-USDT-SWAP": D("10"),
                    },
                    "donchian_ens_9": {},
                    "xsmom_14d_stagger7": {},
                    "carry_3_spot_swap": {},
                },
                exec_modes={"BTC-USDT-SWAP": "TAKER", "ETH-USDT-SWAP": "TAKER", "SOL-USDT-SWAP": "TAKER"},
                run_key="rev_test_2",
                reason="rebalance",
                block_increase=True,
            )
            self.assertEqual(len(res_red["executed_orders"]), 2, f"pure close + partial reduce must execute: {res_red}")
            self.assertEqual(self._get_vpos(conn, "core_tsmom_1d", "BTC-USDT-SWAP"), ZERO)
            self.assertEqual(self._get_vpos(conn, "core_tsmom_1d", "ETH-USDT-SWAP"), D("1"))
            self.assertEqual(self._get_vpos(conn, "core_tsmom_1d", "SOL-USDT-SWAP"), D("10"))

    def test_paper_block_increase_multi_strategy_net_check_blocks_net_expansion(self):
        # Strategy A holds +1 (wants 0), Strategy B holds -2 (keeps -2): net is -1 -> -2 (net exposure EXPANDS!).
        # Under block_increase=True, merged net exposure must NOT expand from -1 to -2.
        prices = {"BTC-USDT-SWAP": D("50000")}
        cfg = self.engine.get_config()
        with self.engine._connect() as conn:
            self._set_vpos(conn, "core_tsmom_1d", "BTC-USDT-SWAP", D("1"), D("50000"))
            self._set_vpos(conn, "donchian_ens_9", "BTC-USDT-SWAP", D("-2"), D("50000"))
            res = self.engine._apply_single_writer_deltas(
                conn,
                cfg=cfg,
                prices=prices,
                target_virtual={
                    "core_tsmom_1d": {"BTC-USDT-SWAP": ZERO},
                    "donchian_ens_9": {"BTC-USDT-SWAP": D("-2")},
                    "xsmom_14d_stagger7": {},
                    "carry_3_spot_swap": {},
                },
                exec_modes={"BTC-USDT-SWAP": "TAKER"},
                run_key="net_exp_1",
                reason="rebalance",
                block_increase=True,
            )
            self.assertEqual(res["executed_orders"], [], "must block merged net exposure expansion -1 -> -2")
            net_after = (
                self._get_vpos(conn, "core_tsmom_1d", "BTC-USDT-SWAP")
                + self._get_vpos(conn, "donchian_ens_9", "BTC-USDT-SWAP")
            )
            self.assertEqual(net_after, D("-1"))

    def test_paper_exit_strategy_blocked_when_soft_latched_and_expands_net_exposure(self):
        # When disaster_latched=True, exiting a strategy that offsets another strategy's larger opposite position
        # would expand net exposure and must be refused; exiting a non-expanding strategy still succeeds.
        idx = self.mkt.default_paper_start_index()
        px_btc = self.mkt.snapshot_at(idx)["latest_prices"]["BTC-USDT-SWAP"]
        px_eth = self.mkt.snapshot_at(idx)["latest_prices"]["ETH-USDT-SWAP"]
        with self.engine._connect() as conn:
            self._set_vpos(conn, "core_tsmom_1d", "BTC-USDT-SWAP", D("0.0005"), px_btc)
            self._set_vpos(conn, "donchian_ens_9", "BTC-USDT-SWAP", D("-0.001"), px_btc)
            self._set_vpos(conn, "xsmom_14d_stagger7", "ETH-USDT-SWAP", D("0.01"), px_eth)
            self.engine._kv_set(conn, "disaster_latched", True)

        # Exiting core_tsmom_1d would expand BTC net from -0.03 to -0.05 -> refused!
        res_bad = self.engine.exit_single_strategy("core_tsmom_1d")
        self.assertFalse(res_bad["ok"], f"exit expanding net exposure under soft latch must fail: {res_bad}")

        # Exiting xsmom_14d_stagger7 strictly closes ETH +0.1 -> 0 -> allowed!
        res_ok = self.engine.exit_single_strategy("xsmom_14d_stagger7")
        self.assertTrue(res_ok["ok"], f"purely reducing exit under soft latch must succeed: {res_ok}")

    def test_paper_exact_threshold_and_cross_day_restart_keeps_soft_latch(self):
        with self.engine._connect() as conn:
            cfg = LitePortfolioConfig.from_dict({"disaster_daily_loss_pct": "10", "carry_spot_pct": "0"}, base=self.engine.get_config())
            self.engine._kv_set(conn, "config", cfg.to_dict())
            self.engine._kv_set(conn, "taipei_day", "2026-12-24")
            self.engine._kv_set(conn, "day_baseline_equity", "1000.0000004")
            self.engine._kv_set(conn, "usdt_cash_usdt", "900.00000036")
            self.engine._kv_set(conn, "reserve_cash_usdt", "0")
            self.engine._kv_set(conn, "disaster_latched", False)

        # Exact -10% on 7-decimal baseline triggers soft latch during step_rebalance.
        with mock.patch("catos_lite.ledger._taipei_today", return_value="2026-12-24"):
            self.engine.step_rebalance(advance_days=1)

        restarted = LitePaperEngine(work_dir=self.root / "paper", market_store=self.mkt)
        with restarted._connect() as conn:
            self.assertTrue(bool(restarted._kv_get(conn, "disaster_latched", False)), "exact -10% must persist soft latch")

        # Cross Taipei day -> latch stays True (manual rearm required).
        with mock.patch("catos_lite.ledger._taipei_today", return_value="2026-12-25"):
            restarted.step_rebalance(advance_days=1)
        with restarted._connect() as conn:
            self.assertTrue(bool(restarted._kv_get(conn, "disaster_latched", False)), "cross-day must NOT clear soft latch")


class PR29ReviewRegressionsTests(unittest.TestCase):
    """Regressions for all 5 code findings from PR #29 cross-provider review (must fail on 2071b150)."""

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
        self.engine = LitePaperEngine(work_dir=self.root / "paper", market_store=self.mkt)
        self._p1 = mock.patch("catos_lite.okx_demo_client.MIN_INTERVAL_S", 0)
        self._p2 = mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok"))
        self._p1.start()
        self._p2.start()

    def tearDown(self) -> None:
        self._p2.stop()
        self._p1.stop()
        self._td.cleanup()

    def _new_broker(self, sender: FakeOkxDemoSender) -> odb.OkxDemoBroker:
        b = odb.OkxDemoBroker(
            odb.DemoCredentials("K", "S", "P"),
            sender=sender,
            post_only_wait_s=0.0,
            sleep=lambda _s: None,
        )
        b.bind_store(self.store)
        return b

    def _set_vpos(self, conn, sid: str, inst_id: str, qty: Decimal, px: Decimal) -> None:
        conn.execute(
            """
            INSERT OR REPLACE INTO virtual_positions
              (strategy_id, inst_id, qty, avg_entry_px, realized_pnl, fees_paid, funding_pnl)
            VALUES (?, ?, ?, ?, '0', '0', '0')
            """,
            (sid, inst_id, str(qty), str(px)),
        )
        rows = conn.execute("SELECT qty FROM virtual_positions WHERE inst_id = ?", (inst_id,)).fetchall()
        net_q = sum((D(r["qty"]) for r in rows), ZERO)
        if net_q == ZERO:
            conn.execute("DELETE FROM exchange_positions WHERE inst_id = ?", (inst_id,))
        else:
            conn.execute(
                """
                INSERT OR REPLACE INTO exchange_positions
                  (inst_id, qty, avg_entry_px, isolated_margin, td_mode, leverage)
                VALUES (?, ?, ?, '0', 'cross', '3')
                """,
                (inst_id, str(net_q), str(px)),
            )

    def _net_book(self, conn) -> dict[str, Decimal]:
        out: dict[str, Decimal] = {}
        for r in conn.execute("SELECT inst_id, qty FROM virtual_positions").fetchall():
            q = D(r["qty"])
            if q != ZERO:
                out[r["inst_id"]] = out.get(r["inst_id"], ZERO) + q
        return {k: v for k, v in out.items() if v != ZERO}

    def test_pr29_1_post_trade_missing_or_unparseable_total_eq_does_not_latch_or_flatten(self):
        class _MissingEqSender(FakeOkxDemoSender):
            def __init__(self, eq_tokens: list[str | None]):
                super().__init__(equity_usdt="10000")
                self._tokens = list(eq_tokens)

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

        # preflight=10000, snap=10000, reconcile_snap=10000 (opens ~0.0166 BTC), snap_after omits totalEq!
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
        self.assertFalse(res["disaster_latched"], "missing totalEq must NOT latch soft")
        self.assertFalse(res["hard_latched"], "missing totalEq must NOT latch hard")
        self.assertFalse(bool(self.store.kv_get("hard_latched", False)))
        self.assertFalse(is_kill_switch_engaged(self.ks))
        self.assertGreater(sender.positions_contracts.get("BTC-USDT-SWAP", ZERO), ZERO, "must NOT falsely flatten position")

        # Also verify unparseable totalEq ("N/A") and empty string ("") are treated as unknown (never 0).
        for bad_tok in ("", "N/A"):
            s_bad = _MissingEqSender(["10000", "10000", "10000", bad_tok, "10000"])
            st_bad = DemoExecutionStore(self.root / f"store_bad_{len(bad_tok)}")
            ks_bad = self.root / f"ks_bad_{len(bad_tok)}.jsonl"
            b_bad = odb.OkxDemoBroker(odb.DemoCredentials("K", "S", "P"), sender=s_bad, post_only_wait_s=0.0, sleep=lambda _s: None)
            b_bad.bind_store(st_bad)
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

        # Contrast: explicit "0" from exchange IS known and MUST trigger hard latch + flatten.
        sender2 = _MissingEqSender(["10000", "10000", "10000", "0", "0"])
        store2 = DemoExecutionStore(self.root / "store_zero_eq")
        ks2 = self.root / "ks_zero_eq.jsonl"
        broker2 = odb.OkxDemoBroker(odb.DemoCredentials("K", "S", "P"), sender=sender2, post_only_wait_s=0.0, sleep=lambda _s: None)
        broker2.bind_store(store2)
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

    def test_pr29_4_post_trade_hard_flatten_rejected_returns_not_ok_and_real_ks_state(self):
        class _RejectReduceSender(_EquitySeqSender):
            def send(self, method, target, headers, body):
                if target.split("?", 1)[0] == "/api/v5/trade/order" and method == "POST":
                    payload = json.loads(body.decode("utf-8"))
                    if payload.get("reduceOnly"):
                        return 200, json.dumps({
                            "code": "1", "msg": "All operations failed",
                            "data": [{"clOrdId": payload.get("clOrdId", ""), "sCode": "51008", "sMsg": "Order rejected"}],
                        }).encode("utf-8")
                return super().send(method, target, headers, body)

        # Opens ~0.0166 BTC, then snap_after drops to 8000 (-20% >= 15% hard), flatten reduce-only order is rejected!
        sender = _RejectReduceSender(["10000", "10000", "10000", "8000", "8000", "8000", "8000"])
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
        self.assertTrue(res["kill_switch_engaged"], "return kill_switch_engaged must reflect engaged switch")
        self.assertIsInstance(res.get("emergency_flatten"), dict)
        self.assertFalse(res["emergency_flatten"]["ok"])

    def test_pr29_2_paper_soft_latch_exit_single_strategy_blocks_cross_zero_reversal(self):
        idx = self.mkt.default_paper_start_index()
        px_btc = self.mkt.snapshot_at(idx)["latest_prices"]["BTC-USDT-SWAP"]
        with self.engine._connect() as conn:
            self._set_vpos(conn, "core_tsmom_1d", "BTC-USDT-SWAP", D("0.003"), px_btc)
            self._set_vpos(conn, "donchian_ens_9", "BTC-USDT-SWAP", D("-0.001"), px_btc)
            self.engine._kv_set(conn, "disaster_latched", True)

        # Exiting core_tsmom_1d would flip net BTC from +0.002 across zero to -0.001 -> MUST be blocked!
        res = self.engine.exit_single_strategy("core_tsmom_1d")
        self.assertFalse(res["ok"], f"cross-zero exit under soft latch must be refused: {res}")
        self.assertIn("全平", res.get("message", ""))
        with self.engine._connect() as conn:
            self.assertEqual(self._net_book(conn).get("BTC-USDT-SWAP"), D("0.002"))

    def test_pr29_3_paper_soft_latch_rebalance_keeps_carry_paired_and_never_leaves_naked_short(self):
        # carry holds +0.0006 BTC spot & -0.0006 BTC swap; core holds +0.0003 BTC swap -> net swap = -0.0003.
        # Under block_increase=True, carry wants to close both legs to 0 while core keeps +0.0003:
        # swap net may at most reduce -0.0003 -> 0 (buy back 0.0003), so spot may at most sell 0.0003 (NEVER all 0.0006!).
        prices = {"BTC-USDT": D("60000"), "BTC-USDT-SWAP": D("60000")}
        cfg = self.engine.get_config()
        with self.engine._connect() as conn:
            self._set_vpos(conn, "carry_3_spot_swap", "BTC-USDT", D("0.0006"), D("60000"))
            self._set_vpos(conn, "carry_3_spot_swap", "BTC-USDT-SWAP", D("-0.0006"), D("60000"))
            self._set_vpos(conn, "core_tsmom_1d", "BTC-USDT-SWAP", D("0.0003"), D("60000"))
            self.engine._apply_single_writer_deltas(
                conn,
                cfg=cfg,
                prices=prices,
                target_virtual={
                    "carry_3_spot_swap": {"BTC-USDT": ZERO, "BTC-USDT-SWAP": ZERO},
                    "core_tsmom_1d": {"BTC-USDT-SWAP": D("0.0003")},
                    "donchian_ens_9": {},
                    "xsmom_14d_stagger7": {},
                },
                exec_modes={"BTC-USDT": "TAKER", "BTC-USDT-SWAP": "TAKER"},
                run_key="carry_pair_1",
                reason="rebalance",
                block_increase=True,
            )
            book = self._net_book(conn)
            sp_after = book.get("BTC-USDT", ZERO)
            sw_after = book.get("BTC-USDT-SWAP", ZERO)
            uncovered = max(ZERO, -sw_after - max(ZERO, sp_after))
            self.assertEqual(uncovered, ZERO, f"must NOT create naked short: spot={sp_after}, swap={sw_after}")
            self.assertLessEqual(sw_after, ZERO, f"net swap must not cross zero: swap={sw_after}")
            self.assertGreaterEqual(sw_after, D("-0.0003"))

    def test_pr29_5_paper_non_breach_reversal_keeps_main_priority_and_reduce_only(self):
        # Without block_increase, +1.0 -> -0.5 on BTC-USDT-SWAP has abs(-0.5) < abs(+1.0):
        # main sets is_reduce_net=True (prio 0, reduce_only=1) ahead of an ETH-USDT-SWAP increase (prio 3, reduce_only=0).
        prices = {"BTC-USDT-SWAP": D("50000"), "ETH-USDT-SWAP": D("3000")}
        cfg = self.engine.get_config()
        with self.engine._connect() as conn:
            self._set_vpos(conn, "core_tsmom_1d", "BTC-USDT-SWAP", D("1.0"), D("50000"))
            self._set_vpos(conn, "core_tsmom_1d", "ETH-USDT-SWAP", D("1.0"), D("3000"))
            self.engine._apply_single_writer_deltas(
                conn,
                cfg=cfg,
                prices=prices,
                target_virtual={
                    "core_tsmom_1d": {"BTC-USDT-SWAP": D("-0.5"), "ETH-USDT-SWAP": D("2.0")},
                    "donchian_ens_9": {},
                    "xsmom_14d_stagger7": {},
                    "carry_3_spot_swap": {},
                },
                exec_modes={"BTC-USDT-SWAP": "TAKER", "ETH-USDT-SWAP": "TAKER"},
                run_key="main_parity_1",
                reason="rebalance",
                block_increase=False,
            )
            rows = conn.execute("SELECT inst_id, side, reduce_only, filled_qty FROM orders ORDER BY rowid").fetchall()
            self.assertEqual(
                [(r["inst_id"], r["side"], r["reduce_only"], D(r["filled_qty"])) for r in rows],
                [
                    ("BTC-USDT-SWAP", "sell", 1, D("1.5")),
                    ("ETH-USDT-SWAP", "buy", 0, D("1.0")),
                ],
            )

    def test_pr29_paper_soft_latch_randomized_rebalance_and_exit_invariants(self):
        # Fixed-seed randomized property test: under soft latch, random rebalances and single-strategy exits
        # must NEVER cross zero, NEVER expand any net position, NEVER open from 0, and NEVER add uncovered short.
        rng = random.Random(20261226)
        idx = self.mkt.default_paper_start_index()
        snap = self.mkt.snapshot_at(idx)
        prices = snap["latest_prices"]
        cfg = self.engine.get_config()
        sids = ("core_tsmom_1d", "donchian_ens_9", "xsmom_14d_stagger7", "carry_3_spot_swap")
        coins = ("BTC", "DOGE", "LINK")

        def _uncovered(book: dict[str, Decimal]) -> dict[str, Decimal]:
            return {
                c: max(ZERO, -book.get(f"{c}-USDT-SWAP", ZERO) - max(ZERO, book.get(f"{c}-USDT", ZERO)))
                for c in coins
            }

        for trial in range(120):
            with self.engine._connect() as conn:
                conn.execute("DELETE FROM virtual_positions")
                conn.execute("DELETE FROM exchange_positions")
                conn.execute("DELETE FROM orders")
                self.engine._kv_set(conn, "disaster_latched", True)
                self.engine._kv_set(conn, "config", cfg.to_dict())
                for c in coins:
                    sp_id, sw_id = f"{c}-USDT", f"{c}-USDT-SWAP"
                    if rng.random() < 0.65:
                        cq = D(str(rng.choice(["0.0004", "0.0008", "0.0012"]))) if c == "BTC" else (D(str(rng.choice(["100", "200", "300"]))) if c == "DOGE" else D(str(rng.choice(["1", "2", "3"]))))
                        self._set_vpos(conn, "carry_3_spot_swap", sp_id, cq, prices[sp_id])
                        self._set_vpos(conn, "carry_3_spot_swap", sw_id, -cq, prices[sw_id])
                    for sid in ("core_tsmom_1d", "donchian_ens_9", "xsmom_14d_stagger7"):
                        if rng.random() < 0.55:
                            unit = D("0.0003") if c == "BTC" else (D("50") if c == "DOGE" else D("1"))
                            q = unit * D(str(rng.choice([-3, -2, -1, 1, 2, 3])))
                            self._set_vpos(conn, sid, sw_id, q, prices[sw_id])
                before = self._net_book(conn)
                uncov_before = _uncovered(before)

                if trial % 3 == 0:
                    pass
                else:
                    tgt: dict[str, dict[str, Decimal]] = {sid: {} for sid in sids}
                    for c in coins:
                        sp_id, sw_id = f"{c}-USDT", f"{c}-USDT-SWAP"
                        if rng.random() < 0.7:
                            cq = D(str(rng.choice(["0", "0", "0.0004", "0.001"]))) if c == "BTC" else (D(str(rng.choice(["0", "0", "100", "250"]))) if c == "DOGE" else D(str(rng.choice(["0", "0", "1", "3"]))))
                            tgt["carry_3_spot_swap"][sp_id] = cq
                            tgt["carry_3_spot_swap"][sw_id] = -cq
                        for sid in ("core_tsmom_1d", "donchian_ens_9", "xsmom_14d_stagger7"):
                            unit = D("0.0003") if c == "BTC" else (D("50") if c == "DOGE" else D("1"))
                            tgt[sid][sw_id] = unit * D(str(rng.choice([-3, -1, 0, 0, 1, 3])))
                    self.engine._apply_single_writer_deltas(
                        conn,
                        cfg=cfg,
                        prices=prices,
                        target_virtual=tgt,
                        exec_modes={k: "TAKER" for k in prices},
                        run_key=f"rnd_soft_{trial}",
                        reason="rebalance",
                        block_increase=True,
                    )
                    after = self._net_book(conn)
            if trial % 3 == 0:
                self.engine.exit_single_strategy(rng.choice(sids))
                with self.engine._connect() as conn:
                    after = self._net_book(conn)
            uncov_after = _uncovered(after)
            for iid in set(before) | set(after):
                b, a = before.get(iid, ZERO), after.get(iid, ZERO)
                if b == ZERO:
                    self.assertEqual(a, ZERO, f"trial {trial} opened {iid} from 0 -> {a}")
                else:
                    self.assertFalse((b > ZERO and a < ZERO) or (b < ZERO and a > ZERO), f"trial {trial} crossed zero on {iid}: {b} -> {a}")
                    self.assertLessEqual(abs(a), abs(b), f"trial {trial} expanded {iid}: {b} -> {a}")
            for c in coins:
                self.assertLessEqual(
                    uncov_after[c], uncov_before[c],
                    f"trial {trial} added uncovered short on {c}: {uncov_before[c]} -> {uncov_after[c]} (before={before}, after={after})",
                )


class PR29Round2ReviewRegressionsTests(unittest.TestCase):
    """Regressions for all PR #29 round-2 cross-provider review blockers (must fail on fc955f24)."""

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
        self.engine = LitePaperEngine(work_dir=self.root / "paper", market_store=self.mkt)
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

    def _set_vpos(self, conn, sid: str, inst_id: str, qty: Decimal, px: Decimal) -> None:
        conn.execute(
            """
            INSERT OR REPLACE INTO virtual_positions
              (strategy_id, inst_id, qty, avg_entry_px, realized_pnl, fees_paid, funding_pnl)
            VALUES (?, ?, ?, ?, '0', '0', '0')
            """,
            (sid, inst_id, str(qty), str(px)),
        )
        rows = conn.execute("SELECT qty FROM virtual_positions WHERE inst_id = ?", (inst_id,)).fetchall()
        net_q = sum((D(r["qty"]) for r in rows), ZERO)
        if net_q == ZERO:
            conn.execute("DELETE FROM exchange_positions WHERE inst_id = ?", (inst_id,))
        else:
            conn.execute(
                """
                INSERT OR REPLACE INTO exchange_positions
                  (inst_id, qty, avg_entry_px, isolated_margin, td_mode, leverage)
                VALUES (?, ?, ?, '0', 'cross', '3')
                """,
                (inst_id, str(net_q), str(px)),
            )

    def _net_book(self, conn) -> dict[str, Decimal]:
        out: dict[str, Decimal] = {}
        for r in conn.execute("SELECT inst_id, qty FROM virtual_positions").fetchall():
            q = D(r["qty"])
            if q != ZERO:
                out[r["inst_id"]] = out.get(r["inst_id"], ZERO) + q
        return {k: v for k, v in out.items() if v != ZERO}

    def test_r2_1_paper_9_days_flatten_all_clears_in_one_shot_and_unflat_returns_false(self):
        # Reproduce Astra blocker 1: 9 days of default Paper stepping followed by emergency_flatten_all().
        for _ in range(9):
            self.engine.step_rebalance(advance_days=1)
        res = self.engine.emergency_flatten_all("r2_9day_flatten")
        self.assertTrue(res["ok"], f"flatten-all must succeed cleanly: {res}")
        with self.engine._connect() as conn:
            rem_ex = [
                (r["inst_id"], r["qty"])
                for r in conn.execute("SELECT inst_id, qty FROM exchange_positions").fetchall()
                if D(r["qty"]) != ZERO
            ]
            rem_vp = [
                (r["strategy_id"], r["inst_id"], r["qty"])
                for r in conn.execute("SELECT strategy_id, inst_id, qty FROM virtual_positions").fetchall()
                if D(r["qty"]) != ZERO
            ]
        self.assertEqual(rem_ex, [], f"flatten-all must clear every exchange position in one shot: {rem_ex}")
        self.assertEqual(rem_vp, [], f"flatten-all must clear every virtual position in one shot: {rem_vp}")

        # If a position cannot be closed (e.g. missing price), flatten-all must NEVER report ok=True.
        eng2 = LitePaperEngine(work_dir=self.root / "paper_unflat", market_store=self.mkt)
        with eng2._connect() as conn:
            self._set_vpos(conn, "core_tsmom_1d", "UNKNOWN-USDT-SWAP", D("1"), D("10"))
        res2 = eng2.emergency_flatten_all("r2_missing_price_flatten")
        self.assertFalse(res2["ok"], f"flatten-all with leftover position must NOT report ok=True: {res2}")
        self.assertIn("UNKNOWN-USDT-SWAP", res2.get("remaining_positions", {}))

    def test_r2_2_paper_soft_latch_whole_round_check_and_zero_tolerance_exit(self):
        # Reproduce Astra blocker 4 API probe: exiting +0.000001 BTC against -0.001 BTC widens net short -0.000999 -> -0.001.
        idx = self.mkt.default_paper_start_index()
        px_btc = self.mkt.snapshot_at(idx)["latest_prices"]["BTC-USDT-SWAP"]
        with self.engine._connect() as conn:
            self._set_vpos(conn, "core_tsmom_1d", "BTC-USDT-SWAP", D("0.000001"), px_btc)
            self._set_vpos(conn, "donchian_ens_9", "BTC-USDT-SWAP", D("-0.001"), px_btc)
            self.engine._kv_set(conn, "disaster_latched", True)
        res_exit = self.engine.exit_single_strategy("core_tsmom_1d")
        self.assertFalse(res_exit["ok"], f"0.000001 expansion must be blocked with zero tolerance: {res_exit}")
        self.assertIn("全平", res_exit.get("message", ""))
        with self.engine._connect() as conn:
            self.assertEqual(self._net_book(conn).get("BTC-USDT-SWAP"), D("-0.000999"))

        # Whole-round check: a mixed round (reduce ETH + reverse BTC) must place ZERO orders and keep all positions.
        eng_mix = LitePaperEngine(work_dir=self.root / "paper_mix", market_store=self.mkt)
        prices = {"BTC-USDT-SWAP": D("50000"), "ETH-USDT-SWAP": D("3000")}
        cfg = eng_mix.get_config()
        with eng_mix._connect() as conn:
            self._set_vpos(conn, "core_tsmom_1d", "BTC-USDT-SWAP", D("1"), D("50000"))
            self._set_vpos(conn, "core_tsmom_1d", "ETH-USDT-SWAP", D("2"), D("3000"))
            r_mix = eng_mix._apply_single_writer_deltas(
                conn,
                cfg=cfg,
                prices=prices,
                target_virtual={
                    "core_tsmom_1d": {"BTC-USDT-SWAP": D("-0.5"), "ETH-USDT-SWAP": D("1")},
                    "donchian_ens_9": {},
                    "xsmom_14d_stagger7": {},
                    "carry_3_spot_swap": {},
                },
                exec_modes={"BTC-USDT-SWAP": "TAKER", "ETH-USDT-SWAP": "TAKER"},
                run_key="r2_mix_block",
                reason="rebalance",
                block_increase=True,
            )
            self.assertEqual(r_mix["executed_orders"], [], f"mixed round under soft latch must do nothing: {r_mix}")
            self.assertEqual(self._net_book(conn), {"BTC-USDT-SWAP": D("1"), "ETH-USDT-SWAP": D("2")})
            # Pure reduction round (close BTC + partial reduce ETH) must still execute cleanly.
            r_red = eng_mix._apply_single_writer_deltas(
                conn,
                cfg=cfg,
                prices=prices,
                target_virtual={
                    "core_tsmom_1d": {"BTC-USDT-SWAP": ZERO, "ETH-USDT-SWAP": D("1")},
                    "donchian_ens_9": {},
                    "xsmom_14d_stagger7": {},
                    "carry_3_spot_swap": {},
                },
                exec_modes={"BTC-USDT-SWAP": "TAKER", "ETH-USDT-SWAP": "TAKER"},
                run_key="r2_pure_reduce",
                reason="rebalance",
                block_increase=True,
            )
            self.assertEqual(len(r_red["executed_orders"]), 2)
            self.assertEqual(self._net_book(conn), {"ETH-USDT-SWAP": D("1")})

    def test_r2_3_demo_third_snapshot_missing_total_eq_blocks_increase_allows_reduce_no_latch(self):
        class _MissingEqSender(FakeOkxDemoSender):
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

        # Reproduce Astra blocker 2: 3rd snapshot (inside reconcile_targets) misses totalEq -> must NOT open, NOT latch/flatten.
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
        self.assertEqual(sender.positions_contracts.get("BTC-USDT-SWAP", ZERO), ZERO, "unknown equity on 3rd snap must block open")
        self.assertFalse(res["disaster_latched"], "unknown equity must NOT persist soft latch")
        self.assertFalse(res["hard_latched"], "unknown equity must NOT persist hard latch")
        self.assertFalse(is_kill_switch_engaged(self.ks))

        # With existing long position, 3rd snapshot missing totalEq must still allow reduction (and not flatten all).
        store2 = DemoExecutionStore(self.root / "store_red")
        ks2 = self.root / "ks_red.jsonl"
        sender2 = _MissingEqSender(["10000", "10000", "10000", None, "10000", "10000"])
        broker2 = self._new_broker(sender2, store2)
        # Seed 0.03 BTC (~1800 U) owned long position.
        broker2.place_market(inst_id="BTC-USDT-SWAP", side="buy", qty=D("0.03"), cl_ord_id="seedr2long1")
        # Target 600 U (~0.01 BTC): pure reduction must execute while leaving ~0.01 BTC open (no full flatten, no latch).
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

    def test_r2_4_demo_post_trade_hard_flatten_rejected_and_partial_keeps_shares_aligned_after_reopen(self):
        class _HardFlattenSender(_EquitySeqSender):
            def __init__(self, seq: list[str], *, partial_ratio: Decimal = ZERO):
                super().__init__(seq)
                self._partial_ratio = partial_ratio

            def send(self, method, target, headers, body):
                if target.split("?", 1)[0] == "/api/v5/trade/order" and method == "POST":
                    payload = json.loads(body.decode("utf-8"))
                    if payload.get("reduceOnly"):
                        if self._partial_ratio <= ZERO:
                            return 200, json.dumps({
                                "code": "1", "msg": "fail",
                                "data": [{"clOrdId": payload.get("clOrdId", ""), "sCode": "51008", "sMsg": "rejected"}],
                            }).encode("utf-8")
                        # Fill only half of requested contracts and return the partial fill cleanly.
                        req_sz = D(str(payload["sz"]))
                        half_sz = max(D("1"), (req_sz * self._partial_ratio).to_integral_value())
                        if half_sz < req_sz:
                            payload["sz"] = str(half_sz)
                            code, raw = super().send(method, target, headers, json.dumps(payload).encode("utf-8"))
                            return code, raw
                return super().send(method, target, headers, body)

        snap = self.mkt.snapshot_at(self.mkt.default_paper_start_index())

        # Case A: post-trade hard flatten completely rejected -> reopen store must still show full strategy shares == owned.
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
        self.assertTrue(owned_rej, "must still own position after rejected flatten")
        insts_rej_re = load_instances(st_rej_re, self.cfg)
        sum_shares_rej: dict[str, Decimal] = {}
        for rec in insts_rej_re.values():
            for iid, q in (rec.get("last_qty") or {}).items():
                sum_shares_rej[iid] = sum_shares_rej.get(iid, ZERO) + D(q)
        self.assertEqual(sum_shares_rej, owned_rej, f"reopened shares {sum_shares_rej} must match owned {owned_rej}")

        # Case B: post-trade hard flatten partially fills (~50%) -> reopened shares must shrink to match remaining owned.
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
        self.assertTrue(owned_part, "partial flatten should leave remaining owned position")
        insts_part_re = load_instances(st_part_re, self.cfg)
        sum_shares_part: dict[str, Decimal] = {}
        for rec in insts_part_re.values():
            for iid, q in (rec.get("last_qty") or {}).items():
                sum_shares_part[iid] = sum_shares_part.get(iid, ZERO) + D(q)
        self.assertEqual(sum_shares_part, owned_part, f"partial-flatten shares {sum_shares_part} must match owned {owned_part}")

    def _seed_random_paper_book(self, conn, rng: random.Random, prices: dict[str, Decimal], coins: tuple[str, ...]) -> None:
        conn.execute("DELETE FROM virtual_positions")
        conn.execute("DELETE FROM exchange_positions")
        conn.execute("DELETE FROM orders")
        btc_units = ["0.000001", "0.0000005", "0.0003", "0.0006", "0.0012"]
        doge_units = ["0.01", "0.5", "50", "100", "250"]
        link_units = ["0.001", "0.01", "1", "2", "4"]
        for c in coins:
            sp_id, sw_id = f"{c}-USDT", f"{c}-USDT-SWAP"
            units = btc_units if c == "BTC" else (doge_units if c == "DOGE" else link_units)
            if rng.random() < 0.7:
                cq = D(rng.choice(units))
                basis = D(rng.choice(["0", "0.00000001", "0.0000005"])) if c == "BTC" else D(rng.choice(["0", "0.00000001", "0.005"]))
                self._set_vpos(conn, "carry_3_spot_swap", sp_id, cq + basis, prices[sp_id])
                self._set_vpos(conn, "carry_3_spot_swap", sw_id, -cq, prices[sw_id])
            for sid in ("core_tsmom_1d", "donchian_ens_9", "xsmom_14d_stagger7"):
                if rng.random() < 0.6:
                    q = D(rng.choice(units)) * D(str(rng.choice([-2, -1, 1, 2])))
                    self._set_vpos(conn, sid, sw_id, q, prices[sw_id])

    def test_r2_5_paper_soft_latch_rebalance_1000_randomized_zero_tolerance(self):
        idx = self.mkt.default_paper_start_index()
        prices = self.mkt.snapshot_at(idx)["latest_prices"]
        cfg = self.engine.get_config()
        sids = ("core_tsmom_1d", "donchian_ens_9", "xsmom_14d_stagger7", "carry_3_spot_swap")
        coins = ("BTC", "DOGE", "LINK")
        btc_t = ["0", "0", "0.000001", "0.0000005", "0.0003", "0.001"]
        doge_t = ["0", "0", "0.01", "50", "200"]
        link_t = ["0", "0", "0.001", "1", "3"]

        def _uncov(book: dict[str, Decimal]) -> dict[str, Decimal]:
            return {c: max(ZERO, -book.get(f"{c}-USDT-SWAP", ZERO) - max(ZERO, book.get(f"{c}-USDT", ZERO))) for c in coins}

        with self.engine._connect() as conn:
            self.engine._kv_set(conn, "disaster_latched", True)
            self.engine._kv_set(conn, "config", cfg.to_dict())
            for seed_idx, seed in enumerate((2901, 2902, 2903, 2904, 2905)):
                rng = random.Random(seed)
                for trial in range(200):
                    self._seed_random_paper_book(conn, rng, prices, coins)
                    before = self._net_book(conn)
                    u0 = _uncov(before)
                    tgt: dict[str, dict[str, Decimal]] = {sid: {} for sid in sids}
                    for c in coins:
                        sp_id, sw_id = f"{c}-USDT", f"{c}-USDT-SWAP"
                        ts = btc_t if c == "BTC" else (doge_t if c == "DOGE" else link_t)
                        if rng.random() < 0.75:
                            cq = D(rng.choice(ts))
                            tgt["carry_3_spot_swap"][sp_id] = cq
                            tgt["carry_3_spot_swap"][sw_id] = -cq
                        for sid in ("core_tsmom_1d", "donchian_ens_9", "xsmom_14d_stagger7"):
                            tgt[sid][sw_id] = D(rng.choice(ts)) * D(str(rng.choice([-2, -1, 0, 1, 2])))
                    self.engine._apply_single_writer_deltas(
                        conn,
                        cfg=cfg,
                        prices=prices,
                        target_virtual=tgt,
                        exec_modes={k: "TAKER" for k in prices},
                        run_key=f"r2_reb_{seed_idx}_{trial}",
                        reason="rebalance",
                        block_increase=True,
                    )
                    after = self._net_book(conn)
                    u1 = _uncov(after)
                    for iid in set(before) | set(after):
                        b, a = before.get(iid, ZERO), after.get(iid, ZERO)
                        if b == ZERO:
                            self.assertEqual(a, ZERO, f"seed {seed} trial {trial}: opened {iid} 0 -> {a}")
                        else:
                            self.assertFalse((b > ZERO and a < ZERO) or (b < ZERO and a > ZERO), f"seed {seed} trial {trial}: crossed zero {iid} {b} -> {a}")
                            self.assertLessEqual(abs(a), abs(b), f"seed {seed} trial {trial}: expanded {iid} {b} -> {a}")
                    for c in coins:
                        self.assertLessEqual(u1[c], u0[c], f"seed {seed} trial {trial}: naked short grew on {c} {u0[c]} -> {u1[c]}")

    def test_r2_6_paper_soft_latch_exit_1000_randomized_zero_tolerance(self):
        idx = self.mkt.default_paper_start_index()
        prices = self.mkt.snapshot_at(idx)["latest_prices"]
        cfg = self.engine.get_config()
        sids = ("core_tsmom_1d", "donchian_ens_9", "xsmom_14d_stagger7", "carry_3_spot_swap")
        coins = ("BTC", "DOGE", "LINK")

        def _uncov(book: dict[str, Decimal]) -> dict[str, Decimal]:
            return {c: max(ZERO, -book.get(f"{c}-USDT-SWAP", ZERO) - max(ZERO, book.get(f"{c}-USDT", ZERO))) for c in coins}

        for seed in (3901, 3902, 3903, 3904, 3905):
            rng = random.Random(seed)
            for trial in range(200):
                with self.engine._connect() as conn:
                    self.engine._kv_set(conn, "disaster_latched", True)
                    self.engine._kv_set(conn, "config", cfg.to_dict())
                    self._seed_random_paper_book(conn, rng, prices, coins)
                    before = self._net_book(conn)
                    u0 = _uncov(before)
                self.engine.exit_single_strategy(rng.choice(sids))
                with self.engine._connect() as conn:
                    after = self._net_book(conn)
                u1 = _uncov(after)
                for iid in set(before) | set(after):
                    b, a = before.get(iid, ZERO), after.get(iid, ZERO)
                    if b == ZERO:
                        self.assertEqual(a, ZERO, f"seed {seed} trial {trial}: exit opened {iid} 0 -> {a}")
                    else:
                        self.assertFalse((b > ZERO and a < ZERO) or (b < ZERO and a > ZERO), f"seed {seed} trial {trial}: exit crossed zero {iid} {b} -> {a}")
                        self.assertLessEqual(abs(a), abs(b), f"seed {seed} trial {trial}: exit expanded {iid} {b} -> {a}")
                for c in coins:
                    self.assertLessEqual(u1[c], u0[c], f"seed {seed} trial {trial}: exit naked short grew on {c} {u0[c]} -> {u1[c]}")

    def test_r2_7_paper_flatten_all_1000_randomized_clears_in_one_shot(self):
        idx = self.mkt.default_paper_start_index()
        prices = self.mkt.snapshot_at(idx)["latest_prices"]
        cfg = self.engine.get_config()
        coins = ("BTC", "DOGE", "LINK")

        for seed in (4901, 4902, 4903, 4904, 4905):
            rng = random.Random(seed)
            for trial in range(200):
                with self.engine._connect() as conn:
                    self.engine._kv_set(conn, "killed", False)
                    self.engine._kv_set(conn, "disaster_latched", bool(trial % 2))
                    self.engine._kv_set(conn, "config", cfg.to_dict())
                    self._seed_random_paper_book(conn, rng, prices, coins)
                res = self.engine.emergency_flatten_all(f"rnd_flat_{seed}_{trial}")
                self.assertTrue(res["ok"], f"seed {seed} trial {trial}: flatten-all failed: {res}")
                with self.engine._connect() as conn:
                    rem_ex = [r["inst_id"] for r in conn.execute("SELECT inst_id, qty FROM exchange_positions").fetchall() if D(r["qty"]) != ZERO]
                    rem_vp = [r["inst_id"] for r in conn.execute("SELECT inst_id, qty FROM virtual_positions").fetchall() if D(r["qty"]) != ZERO]
                self.assertEqual(rem_ex, [], f"seed {seed} trial {trial}: leftover exchange positions {rem_ex}")
                self.assertEqual(rem_vp, [], f"seed {seed} trial {trial}: leftover virtual positions {rem_vp}")


if __name__ == "__main__":
    unittest.main()
