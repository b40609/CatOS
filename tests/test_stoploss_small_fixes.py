"""Minimal-diff regression tests for the 3 original stop-loss defects before beta release.

1. Demo: last snapshot reaching the soft daily-loss line must persist the latch and block subsequent increases.
2. Paper: when increase is blocked (soft latch or pause_new_entries), reversal open leg must be blocked (cut to 0)
   while close and partial reduction still work, and multi-strategy net exposure may never expand.
3. Exact threshold boundary (7-decimal baseline), Taipei midnight rollover, process restart, and non-loss block isolation.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from catos_lite import okx_demo_broker as odb
from catos_lite.config import LitePortfolioConfig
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

    def test_paper_block_increase_cuts_reversal_at_zero_and_allows_partial_reduce(self):
        # Reproduce review.md: existing +1 BTC-USDT-SWAP, block_increase=True, target -0.5 -> MUST stop at 0, not -0.5!
        prices = {"BTC-USDT-SWAP": D("50000"), "ETH-USDT-SWAP": D("3000"), "SOL-USDT-SWAP": D("150")}
        cfg = self.engine.get_config()
        with self.engine._connect() as conn:
            self._set_vpos(conn, "core_tsmom_1d", "BTC-USDT-SWAP", D("1"), D("50000"))
            self._set_vpos(conn, "core_tsmom_1d", "ETH-USDT-SWAP", D("2"), D("3000"))
            self._set_vpos(conn, "core_tsmom_1d", "SOL-USDT-SWAP", D("10"), D("150"))
            res = self.engine._apply_single_writer_deltas(
                conn,
                cfg=cfg,
                prices=prices,
                target_virtual={
                    "core_tsmom_1d": {
                        "BTC-USDT-SWAP": D("-0.5"),  # reversal: must cut to 0 (close +1, block -0.5)
                        "ETH-USDT-SWAP": D("1.0"),   # partial reduction: must execute to +1.0
                        "SOL-USDT-SWAP": D("20"),    # same-dir increase: must block at +10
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
            self.assertEqual(self._get_vpos(conn, "core_tsmom_1d", "BTC-USDT-SWAP"), ZERO, f"reversal must stop at 0: {res}")
            self.assertEqual(self._get_vpos(conn, "core_tsmom_1d", "ETH-USDT-SWAP"), D("1"), "partial reduce must work")
            self.assertEqual(self._get_vpos(conn, "core_tsmom_1d", "SOL-USDT-SWAP"), D("10"), "same-dir increase must be blocked")
            self.assertIn("BTC-USDT-SWAP:blocked_reversal_open", res["skipped"])
            self.assertIn("SOL-USDT-SWAP:blocked_increase", res["skipped"])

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


if __name__ == "__main__":
    unittest.main()
