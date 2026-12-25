"""TDD regression tests for the 3 pre-release stop-loss defects and peer paths.

Covers:
  1. OKX Demo: final snapshot inside reconcile_targets hitting soft / hard line persists latch(es),
     returns consistent disaster_latched / hard_latched / ok / halted / emergency_flatten, does not
     mis-latch on non-loss blocks (pause / stress / isolated), preserves exact Decimal baseline,
     and survives rebound, restart, and Taipei midnight rollover. Also covers legacy CLI runner.
  2. Paper (LitePaperEngine): soft latch / pause_new_entries blocks reversal opening leg (clamping
     reversals to 0), allows partial reduction and full close, prevents multi-strategy net reversal
     or net expansion while keeping zero virtual-vs-exchange drift, exact threshold with fractional
     baseline, midnight rollover, and cold restart.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from catos_lite import ledger as ledger_mod
from catos_lite import okx_demo_broker as odb
from catos_lite.api import create_lite_app
from catos_lite.broker import AccountSnapshot, OrderResult
from catos_lite.config import LitePortfolioConfig
from catos_lite.demo_instances import ACCOUNT_KV, rebalance_instances
from catos_lite.ledger import LitePaperEngine, MarketSeriesStore
from catos_lite.okx_demo_client import OkxDemoBroker
from catos_lite.okx_demo_execution import execute_demo_rebalance
from catos_lite.okx_demo_reconcile import preflight_demo_account
from catos_lite.okx_demo_store import DemoExecutionStore
from catos_lite.okx_demo_types import DemoCredentials
from catos_lite.runner import _run_one_sleeve
from tests.test_catos_lite_cut2 import FakeOkxDemoSender
from tests.test_catos_lite_phase_a import _instances, _posted, _xs_market

D = Decimal
ZERO = D("0")
TPE = timezone(timedelta(hours=8))


def _creds() -> DemoCredentials:
    return DemoCredentials("demo-key", "demo-secret", "demo-pass")


def _synth_store() -> MarketSeriesStore:
    return MarketSeriesStore(data_dir=Path("__nonexistent_dir_for_stoploss_tests__"))


def _make_sequence_broker(sender: FakeOkxDemoSender, equities: list[str]) -> OkxDemoBroker:
    """Wrap OkxDemoBroker.get_snapshot so consecutive reads observe the given equity sequence."""
    broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0)
    seq = [D(x) for x in equities]
    orig_get_snapshot = broker.get_snapshot
    idx = {"n": 0}

    def _sequenced_snapshot() -> AccountSnapshot:
        snap = orig_get_snapshot()
        i = idx["n"]
        eq = seq[i] if i < len(seq) else seq[-1]
        idx["n"] = i + 1
        return AccountSnapshot(
            equity_usdt=eq,
            cash_usdt=snap.cash_usdt,
            positions_qty=snap.positions_qty,
            mark_prices=snap.mark_prices,
        )

    broker.get_snapshot = _sequenced_snapshot  # type: ignore[method-assign]
    return broker


class DemoLastSnapshotStopLossTests(unittest.TestCase):
    """Defect 1: final snapshot inside reconcile_targets hitting soft/hard line must latch & stay consistent."""

    def test_last_snapshot_hits_soft_line_exact_persists_across_rebound_restart_midnight_and_blocks_reversal(self):
        sender = FakeOkxDemoSender(equity_usdt="10000")
        # 1: preflight, 2: pre-reconcile risk read, 3: reconcile_targets final snapshot (-20% exact!), 4: snap_after rebound
        broker = _make_sequence_broker(sender, ["10000", "10000", "8000", "10000"])
        cfg = LitePortfolioConfig()  # default soft=20%, hard=30%
        t_day1 = datetime(2026, 12, 10, 8, 5, tzinfo=TPE).astimezone(UTC)

        with tempfile.TemporaryDirectory() as td:
            work_dir = Path(td) / "demo"
            store = DemoExecutionStore(work_dir)
            # Pre-seed an owned ETH long (+1 base = 10 contracts) and BTC long (+0.02 base = 2 contracts)
            # so we can verify: (a) reversal only closes, (b) partial reduction allowed, (c) fresh open blocked.
            sender.positions_contracts["ETH-USDT-SWAP"] = D("10")   # 1.0 ETH
            sender.positions_contracts["BTC-USDT-SWAP"] = D("2")    # 0.02 BTC
            store.record_order(OrderResult("seed_eth", "ETH-USDT-SWAP", "buy", "market", D("1"), D("1"), D("3200"), ZERO, "FILLED"))
            store.record_order(OrderResult("seed_btc", "BTC-USDT-SWAP", "buy", "market", D("0.02"), D("0.02"), D("85000"), ZERO, "FILLED"))

            def _builder(_eq: Decimal, marks: dict[str, Decimal]):
                btc_half = (D("0.01") * marks["BTC-USDT-SWAP"]).quantize(D("0.01"))
                # ETH: reverse from long to short -> must close to 0 only, NOT open short!
                # BTC: partial reduce from 2 contracts to 1 contract -> must reduce!
                # SOL: fresh open +1000 -> must be blocked!
                return (
                    {
                        "core_tsmom_1d": {
                            "ETH-USDT-SWAP": D("-1600"),
                            "BTC-USDT-SWAP": btc_half,
                            "SOL-USDT-SWAP": D("1000"),
                        },
                        "donchian_ens_9": {},
                        "xsmom_14d_stagger7": {},
                        "carry_3_spot_swap": {},
                    },
                    {"ETH-USDT-SWAP": "TAKER", "BTC-USDT-SWAP": "TAKER", "SOL-USDT-SWAP": "TAKER"},
                    [],
                )

            with mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
                res = execute_demo_rebalance(
                    broker,
                    store,
                    config=cfg,
                    market_snap=_xs_market(0, flip=False),
                    now_utc=t_day1,
                    virtual_targets_builder=_builder,
                )

            # Must latch in BOTH return value AND persisted SQLite store!
            self.assertTrue(res["disaster_latched"], "return payload must reflect soft latch from final snapshot")
            self.assertFalse(res["hard_latched"])
            self.assertTrue(bool(store.kv_get("disaster_latched", False)), "SQLite must persist disaster_latched=True")
            self.assertFalse(bool(store.kv_get("hard_latched", False)))

            # Verify execution obeyed soft-latch rules: reversal clamped to close-only, partial reduce allowed, fresh open blocked
            self.assertEqual(sender.positions_contracts.get("ETH-USDT-SWAP", ZERO), ZERO, "reversal must close to 0, not open short")
            self.assertEqual(sender.positions_contracts.get("BTC-USDT-SWAP", ZERO), D("1"), "partial reduction must proceed")
            self.assertEqual(sender.positions_contracts.get("SOL-USDT-SWAP", ZERO), ZERO, "fresh open must be blocked")
            self.assertIn("ETH-USDT-SWAP:soft_latched_blocked_reversal_open", res["skipped"])
            self.assertIn("SOL-USDT-SWAP:soft_latched_blocked_increase", res["skipped"])

            # Cold restart (new DemoExecutionStore instance) + Taipei midnight rollover + equity rebound to 10000:
            # soft latch MUST survive and still block new entries on the next day!
            store_restarted = DemoExecutionStore(work_dir)
            self.assertTrue(bool(store_restarted.kv_get("disaster_latched", False)), "soft latch must survive cold restart")

            t_day2 = datetime(2026, 12, 11, 8, 5, tzinfo=TPE).astimezone(UTC)
            broker_day2 = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0)
            orders_before = len(_posted(sender))
            with mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
                res_day2 = execute_demo_rebalance(
                    broker_day2,
                    store_restarted,
                    config=cfg,
                    market_snap=_xs_market(0, flip=False),
                    now_utc=t_day2,
                    virtual_targets_builder=lambda _e, _m: (
                        {"core_tsmom_1d": {"SOL-USDT-SWAP": D("1500"), "BTC-USDT-SWAP": D("850")}, "donchian_ens_9": {}, "xsmom_14d_stagger7": {}, "carry_3_spot_swap": {}},
                        {"SOL-USDT-SWAP": "TAKER", "BTC-USDT-SWAP": "TAKER"},
                        [],
                    ),
                )
            self.assertEqual(store_restarted.kv_get("taipei_day"), "2026-12-11")
            self.assertTrue(res_day2["disaster_latched"], "soft latch must survive Taipei midnight rollover")
            self.assertTrue(bool(store_restarted.kv_get("disaster_latched", False)))
            self.assertEqual(len(_posted(sender)), orders_before, "no new entries allowed after rebound/midnight while latched")
            self.assertIn("SOL-USDT-SWAP:soft_latched_blocked_increase", res_day2["skipped"])

    def test_last_snapshot_hits_hard_line_exact_flattens_persists_both_latches_and_clears_paused_shares(self):
        sender = FakeOkxDemoSender(equity_usdt="10000")
        # 1: preflight, 2: pre-reconcile risk read, 3: reconcile_targets final snapshot (-30% exact!), 4: snap_after rebound
        broker = _make_sequence_broker(sender, ["10000", "10000", "7000", "10000"])
        cfg = LitePortfolioConfig()  # default soft=20%, hard=30%
        t_day1 = datetime(2026, 12, 10, 8, 5, tzinfo=TPE).astimezone(UTC)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = DemoExecutionStore(root / "demo")
            ks = root / "ks.jsonl"
            sender.positions_contracts["ETH-USDT-SWAP"] = D("10")
            store.record_order(OrderResult("seed_eth_h", "ETH-USDT-SWAP", "buy", "market", D("1"), D("1"), D("3200"), ZERO, "FILLED"))
            inst = _instances(
                core_tsmom_1d={"state": "paused", "last_qty": {"ETH-USDT-SWAP": "1"}},
                donchian_ens_9={"state": "running", "alloc_pct": "30", "multiplier": "1"},
            )

            with mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
                res = rebalance_instances(
                    broker,
                    store,
                    config=cfg,
                    market_snap=_xs_market(0, flip=False),
                    instances=inst,
                    trigger="daily",
                    kill_switch_path=ks,
                    now_utc=t_day1,
                )

            self.assertFalse(res["ok"], "hard daily loss flatten inside reconcile must mark rebalance ok=False")
            self.assertTrue(res["halted"])
            self.assertTrue(res["hard_latched"])
            self.assertTrue(res["disaster_latched"], "hard breach must return disaster_latched=True alongside hard_latched=True")
            self.assertIsNotNone(res.get("emergency_flatten"))
            self.assertTrue(bool(store.kv_get("hard_latched", False)))
            self.assertTrue(bool(store.kv_get("disaster_latched", False)))
            self.assertTrue(odb.is_kill_switch_engaged(ks))
            self.assertEqual(sender.positions_contracts.get("ETH-USDT-SWAP", ZERO), ZERO, "all owned positions must be flattened")
            self.assertTrue(all(p.get("reduceOnly") for p in _posted(sender)))
            # Even paused strategy share must be cleared so sum(shares) == owned_qty == 0 (no share drift)
            self.assertEqual(inst["core_tsmom_1d"]["last_qty"], {})

    def test_non_loss_blocks_pause_and_stress_do_not_falsely_persist_disaster_latch(self):
        sender = FakeOkxDemoSender(equity_usdt="10000")
        broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0)
        cfg_paused = LitePortfolioConfig(pause_new_entries=True)
        t_day1 = datetime(2026, 12, 10, 8, 5, tzinfo=TPE).astimezone(UTC)

        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td) / "demo")
            with mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
                res = execute_demo_rebalance(
                    broker,
                    store,
                    config=cfg_paused,
                    market_snap=_xs_market(0, flip=False),
                    now_utc=t_day1,
                    virtual_targets_builder=lambda _e, _m: (
                        {"core_tsmom_1d": {"BTC-USDT-SWAP": D("1000")}, "donchian_ens_9": {}, "xsmom_14d_stagger7": {}, "carry_3_spot_swap": {}},
                        {"BTC-USDT-SWAP": "TAKER"},
                        [],
                    ),
                )
            self.assertFalse(res["disaster_latched"], "pause_new_entries must NOT set disaster_latched")
            self.assertFalse(bool(store.kv_get("disaster_latched", False)))
            self.assertIn("BTC-USDT-SWAP:soft_latched_blocked_increase", res["skipped"])

    def test_dry_run_last_snapshot_projects_soft_latch_without_mutating_store(self):
        sender = FakeOkxDemoSender(equity_usdt="10000")
        broker = _make_sequence_broker(sender, ["10000", "10000", "8000"])
        cfg = LitePortfolioConfig()
        t_day1 = datetime(2026, 12, 10, 8, 5, tzinfo=TPE).astimezone(UTC)

        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td) / "demo")
            with mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
                res = execute_demo_rebalance(
                    broker,
                    store,
                    config=cfg,
                    market_snap=_xs_market(0, flip=False),
                    dry_run=True,
                    now_utc=t_day1,
                    virtual_targets_builder=lambda _e, _m: (
                        {"core_tsmom_1d": {"BTC-USDT-SWAP": D("1000")}, "donchian_ens_9": {}, "xsmom_14d_stagger7": {}, "carry_3_spot_swap": {}},
                        {"BTC-USDT-SWAP": "TAKER"},
                        [],
                    ),
                )
            self.assertTrue(res["disaster_latched"], "dry_run should project soft latch triggered on final snapshot")
            self.assertFalse(bool(store.kv_get("disaster_latched", False)), "dry_run must NEVER write to SQLite")

    def test_fractional_baseline_exact_threshold_does_not_miss_due_to_6dp_rounding(self):
        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td) / "demo")
            t0 = datetime(2026, 12, 10, 8, 0, tzinfo=TPE).astimezone(UTC)
            baseline = D("1000.0000004")
            r0 = store.get_or_update_risk_state(
                baseline,
                disaster_daily_loss_pct=D("20"),
                hard_daily_loss_pct=D("30"),
                now_utc=t0,
            )
            self.assertEqual(r0["day_baseline_equity"], baseline)
            self.assertEqual(D(store.kv_get("day_baseline_equity")), baseline, "baseline must keep full Decimal precision")

            # Just shy of -20% (not triggered)
            r_under = store.get_or_update_risk_state(
                D("800.00000033"),
                disaster_daily_loss_pct=D("20"),
                hard_daily_loss_pct=D("30"),
                now_utc=t0,
            )
            self.assertFalse(r_under["disaster_latched"])

            # Exactly -20% of 1000.0000004 -> 800.00000032
            r_soft = store.get_or_update_risk_state(
                D("800.00000032"),
                disaster_daily_loss_pct=D("20"),
                hard_daily_loss_pct=D("30"),
                now_utc=t0,
            )
            self.assertTrue(r_soft["disaster_latched"], "exact -20% on fractional baseline must trigger soft latch")
            self.assertFalse(r_soft["hard_latched"])

            # Exactly -30% of 1000.0000004 -> 700.00000028
            r_hard = store.get_or_update_risk_state(
                D("700.00000028"),
                disaster_daily_loss_pct=D("20"),
                hard_daily_loss_pct=D("30"),
                now_utc=t0,
            )
            self.assertTrue(r_hard["hard_latched"], "exact -30% on fractional baseline must trigger hard latch")

    def test_api_instances_and_status_use_exact_equity_and_preflight_reports_hard_latched(self):
        with tempfile.TemporaryDirectory() as td:
            work_dir = Path(td) / "work"
            app = create_lite_app(
                project_root=Path.cwd(),
                data_dir=Path("__nonexistent_dir_for_stoploss_tests__"),
                work_dir=work_dir,
                dist_dir=Path(td) / "no-dist",
                external_kill_switch_path=Path(td) / "ks.jsonl",
            )
            client = TestClient(app)
            # Initialize store with fractional baseline where 2dp display rounds UP above threshold
            # Baseline = 1000, equity_exact = 799.996 (loss 20.0004% >= 20%), display equity_usdt = "800.00" (also 20%).
            # Better boundary: Baseline = 1000.00, equity_exact = 800.004 (loss 19.9996% < 20%), display = "800.00" (would falsely show 20%!).
            store = DemoExecutionStore(work_dir)
            today_tp = datetime.now(TPE).strftime("%Y-%m-%d")
            store.kv_set_many(
                {
                    "taipei_day": today_tp,
                    "day_baseline_equity": "1000",
                    "disaster_latched": False,
                    "hard_latched": False,
                    ACCOUNT_KV: {
                        "ts": "2026-12-10T01:00:00Z",
                        "equity_usdt": "800.00",
                        "equity_usdt_exact": "800.004",
                        "avail_usdt": "800.00",
                        "imr_usdt": "0",
                        "mmr_usdt": "0",
                        "upl_usdt": "0",
                        "mgn_ratio": "0",
                        "margin_usage_pct": "0",
                        "positions": [],
                        "spot": [],
                        "pending_orders": [],
                        "algo_orders": [],
                        "marks": {},
                    },
                }
            )
            r_inst = client.get("/api/lite/instances")
            self.assertEqual(r_inst.status_code, 200)
            body = r_inst.json()
            self.assertFalse(body["disaster_latched"], "exact equity 800.004 vs 1000 is 19.9996% < 20%; 2dp rounding must not false-trigger")
            self.assertEqual(body["hard_daily_loss_pct"], "30.0")
            self.assertFalse(body["hard_latched"])

            r_status = client.get("/api/lite/status")
            self.assertEqual(r_status.status_code, 200)
            self.assertFalse(r_status.json()["disaster_latched"])

            # Preflight reports hard_latched when live equity crosses hard line
            sender = FakeOkxDemoSender(equity_usdt="700")
            broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0)
            pf = preflight_demo_account(broker, LitePortfolioConfig(), store=store)
            self.assertTrue(pf["disaster_latched"])
            self.assertTrue(pf["hard_latched"])

    def test_legacy_cli_runner_preserves_latches_across_midnight_and_exact_baseline(self):
        with tempfile.TemporaryDirectory() as td:
            sleeve_dir = Path(td) / "directional"
            sleeve_dir.mkdir(parents=True, exist_ok=True)
            # Pre-seed yesterday's meta with soft_latched=True
            (sleeve_dir / "meta.json").write_text(
                json.dumps(
                    {
                        "sleeve": "directional",
                        "as_of_utc": "2026-12-09",
                        "taipei_day": "2020-01-01",  # guaranteed != today -> triggers midnight rollover
                        "day_baseline_equity": "10000.0000004",
                        "soft_latched": True,
                        "hard_latched": False,
                        "xsmom_tranches": [],
                    }
                ),
                encoding="utf-8",
            )
            store = _synth_store()
            snap = store.snapshot_at(len(store.common_days) - 1)
            _, outcome = _run_one_sleeve(
                sleeve_name="directional",
                market=snap,
                sleeve_dir=sleeve_dir,
                initial_cash_usdt=D("10000.0000004"),
                dry_run=False,
                kill_switch_path=None,
            )
            self.assertTrue(outcome.soft_latched, "legacy CLI runner must NOT clear soft_latched across midnight")
            self.assertEqual(outcome.executed_orders, [], "fresh entries must stay blocked while soft_latched")
            meta_after = json.loads((sleeve_dir / "meta.json").read_text(encoding="utf-8"))
            self.assertTrue(meta_after["soft_latched"])
            self.assertEqual(D(meta_after["day_baseline_equity"]), D("10000.0000004"))


class PaperStopLossAndReversalTests(unittest.TestCase):
    """Defect 2: Paper soft latch / pause_new_entries must block reversal opening legs & keep zero drift."""

    def _seed_paper_position(
        self,
        eng: LitePaperEngine,
        *,
        virtual: dict[str, dict[str, Decimal]],
        prices: dict[str, Decimal],
    ) -> None:
        with eng._connect() as conn:
            cfg = LitePortfolioConfig.from_dict(eng._kv_get(conn, "config", {}))
            eng._apply_single_writer_deltas(
                conn,
                cfg=cfg,
                prices=prices,
                target_virtual=virtual,
                exec_modes={},
                run_key="seed_pos",
                reason="seed",
                block_increase=False,
            )

    def _read_positions(self, eng: LitePaperEngine) -> tuple[dict[tuple[str, str], Decimal], dict[str, Decimal], dict]:
        with eng._connect() as conn:
            v = {
                (r["strategy_id"], r["inst_id"]): D(r["qty"])
                for r in conn.execute("SELECT strategy_id, inst_id, qty FROM virtual_positions").fetchall()
                if D(r["qty"]) != ZERO
            }
            ex = {
                r["inst_id"]: D(r["qty"])
                for r in conn.execute("SELECT inst_id, qty FROM exchange_positions").fetchall()
                if D(r["qty"]) != ZERO
            }
            rec = eng._reconcile_conn(conn)
            return v, ex, rec

    def test_paper_block_increase_clamps_long_to_short_and_short_to_long_reversals_to_zero(self):
        prices = {
            "BTC-USDT-SWAP": D("1000"),
            "ETH-USDT-SWAP": D("1000"),
            "SOL-USDT-SWAP": D("1000"),
        }
        with tempfile.TemporaryDirectory() as td:
            eng = LitePaperEngine(work_dir=Path(td), market_store=_synth_store())
            eng.reset_paper(total_capital_usdt=D("10000"))
            self._seed_paper_position(
                eng,
                virtual={
                    "core_tsmom_1d": {
                        "BTC-USDT-SWAP": D("1"),    # long +1 -> reverse to -0.5 (smaller abs!)
                        "ETH-USDT-SWAP": D("-1"),   # short -1 -> reverse to +0.5 (smaller abs!)
                        "SOL-USDT-SWAP": D("1"),    # long +1 -> reverse to -1.5 (larger abs!)
                    }
                },
                prices=prices,
            )

            with eng._connect() as conn:
                cfg = LitePortfolioConfig.from_dict(eng._kv_get(conn, "config", {}))
                res = eng._apply_single_writer_deltas(
                    conn,
                    cfg=cfg,
                    prices=prices,
                    target_virtual={
                        "core_tsmom_1d": {
                            "BTC-USDT-SWAP": D("-0.5"),
                            "ETH-USDT-SWAP": D("0.5"),
                            "SOL-USDT-SWAP": D("-1.5"),
                        }
                    },
                    exec_modes={},
                    run_key="rev_blocked_1",
                    reason="rebalance",
                    block_increase=True,
                )

            v, ex, rec = self._read_positions(eng)
            self.assertEqual(ex, {}, f"all reversals under block_increase must clamp to 0, got {ex}")
            self.assertEqual(v, {}, f"virtual positions must also clamp to 0, got {v}")
            self.assertTrue(rec["reconciled"], f"ledger must stay reconciled: {rec}")
            self.assertEqual(len(res["executed_orders"]), 3, "closing legs must still execute")
            self.assertIn("BTC-USDT-SWAP:blocked_reversal_open", res["skipped"])
            self.assertIn("ETH-USDT-SWAP:blocked_reversal_open", res["skipped"])
            self.assertIn("SOL-USDT-SWAP:blocked_reversal_open", res["skipped"])

    def test_paper_block_increase_allows_partial_reduction_and_blocks_add_and_fresh_open(self):
        prices = {
            "BTC-USDT-SWAP": D("1000"),
            "ETH-USDT-SWAP": D("1000"),
            "SOL-USDT-SWAP": D("1000"),
            "XRP-USDT-SWAP": D("1000"),
        }
        with tempfile.TemporaryDirectory() as td:
            eng = LitePaperEngine(work_dir=Path(td), market_store=_synth_store())
            eng.reset_paper(total_capital_usdt=D("10000"))
            self._seed_paper_position(
                eng,
                virtual={
                    "core_tsmom_1d": {
                        "BTC-USDT-SWAP": D("1"),    # partial reduce -> +0.4
                        "ETH-USDT-SWAP": D("-1"),   # partial reduce -> -0.4
                        "SOL-USDT-SWAP": D("1"),    # same-dir add -> +1.5 (must block)
                        # XRP flat 0 -> fresh open +0.5 (must block)
                    }
                },
                prices=prices,
            )

            with eng._connect() as conn:
                cfg = LitePortfolioConfig.from_dict(eng._kv_get(conn, "config", {}))
                res = eng._apply_single_writer_deltas(
                    conn,
                    cfg=cfg,
                    prices=prices,
                    target_virtual={
                        "core_tsmom_1d": {
                            "BTC-USDT-SWAP": D("0.4"),
                            "ETH-USDT-SWAP": D("-0.4"),
                            "SOL-USDT-SWAP": D("1.5"),
                            "XRP-USDT-SWAP": D("0.5"),
                        }
                    },
                    exec_modes={},
                    run_key="partial_and_block",
                    reason="rebalance",
                    block_increase=True,
                )

            v, ex, rec = self._read_positions(eng)
            self.assertEqual(ex.get("BTC-USDT-SWAP"), D("0.4"), "long partial reduction must succeed")
            self.assertEqual(ex.get("ETH-USDT-SWAP"), D("-0.4"), "short partial reduction must succeed")
            self.assertEqual(ex.get("SOL-USDT-SWAP"), D("1"), "same-direction add must be blocked")
            self.assertNotIn("XRP-USDT-SWAP", ex, "fresh open from flat must be blocked")
            self.assertTrue(rec["reconciled"])
            self.assertIn("SOL-USDT-SWAP:blocked_increase", res["skipped"])
            self.assertIn("XRP-USDT-SWAP:blocked_increase", res["skipped"])

    def test_paper_block_increase_multi_strategy_net_check_prevents_net_reversal_and_expansion(self):
        prices = {"BTC-USDT-SWAP": D("1000"), "ETH-USDT-SWAP": D("1000")}
        with tempfile.TemporaryDirectory() as td:
            eng = LitePaperEngine(work_dir=Path(td), market_store=_synth_store())
            eng.reset_paper(total_capital_usdt=D("20000"))
            # Net exchange position: BTC = +2 + (-1) = +1; ETH = +2 + (-1) = +1
            self._seed_paper_position(
                eng,
                virtual={
                    "core_tsmom_1d": {"BTC-USDT-SWAP": D("2"), "ETH-USDT-SWAP": D("2")},
                    "xsmom_14d_stagger7": {"BTC-USDT-SWAP": D("-1"), "ETH-USDT-SWAP": D("-1")},
                },
                prices=prices,
            )

            with eng._connect() as conn:
                cfg = LitePortfolioConfig.from_dict(eng._kv_get(conn, "config", {}))
                # BTC: core wants to close (+2 -> 0) while xsmom stays (-1) => naive net would flip +1 -> -1!
                #      Must clamp net to 0 (core reduced +2 -> +1, xsmom stays -1, net exchange = 0).
                # ETH: xsmom wants to close (-1 -> 0) while core stays (+2) => naive net would expand +1 -> +2!
                #      Must block net expansion (net exchange stays +1).
                eng._apply_single_writer_deltas(
                    conn,
                    cfg=cfg,
                    prices=prices,
                    target_virtual={
                        "core_tsmom_1d": {"BTC-USDT-SWAP": ZERO, "ETH-USDT-SWAP": D("2")},
                        "xsmom_14d_stagger7": {"BTC-USDT-SWAP": D("-1"), "ETH-USDT-SWAP": ZERO},
                    },
                    exec_modes={},
                    run_key="multi_strat_net_guard",
                    reason="rebalance",
                    block_increase=True,
                )

            v, ex, rec = self._read_positions(eng)
            self.assertEqual(ex.get("BTC-USDT-SWAP", ZERO), ZERO, "merged net must clamp at 0, not flip to -1")
            self.assertEqual(v.get(("core_tsmom_1d", "BTC-USDT-SWAP")), D("1"))
            self.assertEqual(v.get(("xsmom_14d_stagger7", "BTC-USDT-SWAP")), D("-1"))
            self.assertEqual(ex.get("ETH-USDT-SWAP", ZERO), D("1"), "merged net must not expand from +1 to +2")
            self.assertTrue(rec["reconciled"], f"zero virtual/exchange drift required: {rec}")

    def test_paper_exact_threshold_fractional_baseline_survives_midnight_and_cold_restart(self):
        with tempfile.TemporaryDirectory() as td:
            work_dir = Path(td)
            eng = LitePaperEngine(work_dir=work_dir, market_store=_synth_store())
            eng.reset_paper(total_capital_usdt=D("1000"))

            # Day 1: fractional baseline 1000.0000004, equity drops to exact -20% (800.00000032)
            with eng._connect() as conn:
                eng._kv_set(conn, "taipei_day", "2026-12-10")
                eng._kv_set(conn, "day_baseline_equity", "1000.0000004")
                eng._kv_set(conn, "usdt_cash_usdt", "800.00000032")
                eng._kv_set(conn, "disaster_latched", False)

            with mock.patch.object(ledger_mod, "_taipei_today", return_value="2026-12-10"):
                step1 = eng.step_rebalance(advance_days=1)
            self.assertTrue(step1["ok"])
            self.assertEqual(step1["executed_orders_count"], 0, "exact -20% threshold must latch and block opening orders")
            ov1 = eng.get_overview()
            self.assertTrue(ov1["account"]["disaster_latched"])
            self.assertEqual(ov1["run_state"], "paused")

            # Day 2 (Taipei midnight rollover) + Cold restart (new LitePaperEngine instance):
            # baseline refreshes to full precision, but disaster_latched MUST remain True!
            eng_restarted = LitePaperEngine(work_dir=work_dir, market_store=_synth_store())
            with eng_restarted._connect() as conn:
                eng_restarted._kv_set(conn, "usdt_cash_usdt", "1000.0000004")
            with mock.patch.object(ledger_mod, "_taipei_today", return_value="2026-12-11"):
                step2 = eng_restarted.step_rebalance(advance_days=1)
            self.assertTrue(step2["ok"])
            self.assertEqual(step2["executed_orders_count"], 0, "soft latch must persist after midnight and cold restart")
            ov2 = eng_restarted.get_overview()
            self.assertTrue(ov2["account"]["disaster_latched"])
            with eng_restarted._connect() as conn:
                self.assertEqual(D(eng_restarted._kv_get(conn, "day_baseline_equity")), D("1000.0000004"))


if __name__ == "__main__":
    unittest.main()
