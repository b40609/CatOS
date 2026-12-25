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
        # Explicit thresholds so merging PR #22 (10%/15% defaults) never breaks this boundary test
        cfg = LitePortfolioConfig(disaster_daily_loss_pct=D("20"), hard_daily_loss_pct=D("30"))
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
        cfg = LitePortfolioConfig(disaster_daily_loss_pct=D("20"), hard_daily_loss_pct=D("30"))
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

            # Real stress_reduce_only failure (oversized targets that cannot pass stress/IM even after scaling)
            store_stress = DemoExecutionStore(Path(td) / "demo_stress")
            cfg_normal = LitePortfolioConfig(disaster_daily_loss_pct=D("20"), hard_daily_loss_pct=D("30"))
            with mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
                res_stress = execute_demo_rebalance(
                    broker,
                    store_stress,
                    config=cfg_normal,
                    market_snap=_xs_market(0, flip=False),
                    now_utc=t_day1,
                    virtual_targets_builder=lambda _e, _m: (
                        {"core_tsmom_1d": {"BTC-USDT-SWAP": D("500000")}, "donchian_ens_9": {}, "xsmom_14d_stagger7": {}, "carry_3_spot_swap": {}},
                        {"BTC-USDT-SWAP": "TAKER"},
                        [],
                    ),
                )
            self.assertTrue(res_stress["stress_reduce_only"], "oversized target must trigger stress_reduce_only")
            self.assertFalse(res_stress["disaster_latched"], "stress_reduce_only must NOT persist disaster_latched")
            self.assertFalse(bool(store_stress.kv_get("disaster_latched", False)))

    def test_dry_run_last_snapshot_projects_soft_latch_without_mutating_store(self):
        sender = FakeOkxDemoSender(equity_usdt="10000")
        broker = _make_sequence_broker(sender, ["10000", "10000", "8000"])
        cfg = LitePortfolioConfig(disaster_daily_loss_pct=D("20"), hard_daily_loss_pct=D("30"))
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
            # Explicitly apply 20%/30% thresholds via config/apply so test is independent of PR #22 default change
            r_cfg = client.post(
                "/api/lite/config/apply",
                json={"patch": {"disaster_daily_loss_pct": "20", "hard_daily_loss_pct": "30"}},
            )
            self.assertEqual(r_cfg.status_code, 200, r_cfg.text)
            # Initialize store with fractional baseline where 2dp display rounds UP above threshold
            # Baseline = 1000.00, equity_exact = 800.004 (loss 19.9996% < 20%), display = "800.00" (would falsely show 20%!).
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
            self.assertFalse(body["projected_disaster_latched"])
            self.assertEqual(D(body["hard_daily_loss_pct"]), D("30"))
            self.assertFalse(body["hard_latched"])

            r_status = client.get("/api/lite/status")
            self.assertEqual(r_status.status_code, 200)
            self.assertFalse(r_status.json()["disaster_latched"])
            self.assertFalse(r_status.json()["projected_disaster_latched"])

            # Preflight reports hard_latched when live equity crosses hard line (explicit 10%/15% and 20%/30%)
            sender = FakeOkxDemoSender(equity_usdt="700")
            broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0)
            pf = preflight_demo_account(
                broker,
                LitePortfolioConfig(disaster_daily_loss_pct=D("20"), hard_daily_loss_pct=D("30")),
                store=store,
            )
            self.assertTrue(pf["disaster_latched"])
            self.assertTrue(pf["hard_latched"])
            pf_10_15 = preflight_demo_account(
                OkxDemoBroker(_creds(), sender=FakeOkxDemoSender(equity_usdt="850"), post_only_wait_s=0.0),
                LitePortfolioConfig(disaster_daily_loss_pct=D("10"), hard_daily_loss_pct=D("15")),
                store=store,
            )
            self.assertTrue(pf_10_15["disaster_latched"])
            self.assertTrue(pf_10_15["hard_latched"])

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

            # Multi-pushing-leg proportional split: core=+1, donchian=+2, xsmom=-1.5 (net +1.5).
            # Under block_increase, core & donchian both target 0 while xsmom holds -1.5 -> pushing sum=-3,
            # net allowed=-1.5 -> proportional split yields core=+0.5, donchian=+1.0, xsmom=-1.5, net=0.
            eng2 = LitePaperEngine(work_dir=Path(td) / "prop", market_store=_synth_store())
            eng2.reset_paper(total_capital_usdt=D("20000"))
            self._seed_paper_position(
                eng2,
                virtual={
                    "core_tsmom_1d": {"BTC-USDT-SWAP": D("1")},
                    "donchian_ens_9": {"BTC-USDT-SWAP": D("2")},
                    "xsmom_14d_stagger7": {"BTC-USDT-SWAP": D("-1.5")},
                },
                prices=prices,
            )
            with eng2._connect() as conn:
                cfg2 = LitePortfolioConfig.from_dict(eng2._kv_get(conn, "config", {}))
                eng2._apply_single_writer_deltas(
                    conn,
                    cfg=cfg2,
                    prices=prices,
                    target_virtual={
                        "core_tsmom_1d": {"BTC-USDT-SWAP": ZERO},
                        "donchian_ens_9": {"BTC-USDT-SWAP": ZERO},
                        "xsmom_14d_stagger7": {"BTC-USDT-SWAP": D("-1.5")},
                    },
                    exec_modes={},
                    run_key="multi_push_prop",
                    reason="rebalance",
                    block_increase=True,
                )
            v2, ex2, rec2 = self._read_positions(eng2)
            self.assertEqual(ex2.get("BTC-USDT-SWAP", ZERO), ZERO)
            self.assertEqual(v2.get(("core_tsmom_1d", "BTC-USDT-SWAP")), D("0.5"))
            self.assertEqual(v2.get(("donchian_ens_9", "BTC-USDT-SWAP")), D("1"))
            self.assertEqual(v2.get(("xsmom_14d_stagger7", "BTC-USDT-SWAP")), D("-1.5"))
            self.assertTrue(rec2["reconciled"])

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


class Review25UnifiedRiskGateTests(unittest.TestCase):
    """TDD regression tests for PR #25 cross-model review findings (P0/P1 + existing bypass paths)."""

    def test_p0_latch_persist_failure_soft_writes_fallback_and_blocks_restart_without_health_red(self):
        sender = FakeOkxDemoSender(equity_usdt="10000")
        # 10%/15% thresholds so 9000 (-10%) hits soft daily loss WITHOUT tripping 3-tier health red brake
        broker = _make_sequence_broker(sender, ["10000", "10000", "9000", "10000"])
        cfg = LitePortfolioConfig(disaster_daily_loss_pct=D("10"), hard_daily_loss_pct=D("15"))
        t0 = datetime(2026, 12, 10, 8, 5, tzinfo=TPE).astimezone(UTC)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            work_dir = root / "demo"
            ks = root / "ks.jsonl"
            store = DemoExecutionStore(work_dir)
            sender.positions_contracts["ETH-USDT-SWAP"] = D("10")
            store.record_order(OrderResult("seed_eth", "ETH-USDT-SWAP", "buy", "market", D("1"), D("1"), D("3200"), ZERO, "FILLED"))

            orig_kv = store.kv_set_and_bump_rev

            def _fail_latch_write(values, **kwargs):
                if "disaster_latched" in values or "hard_latched" in values:
                    raise OSError("simulated_sqlite_disk_error")
                return orig_kv(values, **kwargs)

            store.kv_set_and_bump_rev = _fail_latch_write  # type: ignore[method-assign]
            with mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
                res1 = execute_demo_rebalance(
                    broker,
                    store,
                    config=cfg,
                    market_snap=_xs_market(0, flip=False),
                    kill_switch_path=ks,
                    now_utc=t0,
                    virtual_targets_builder=lambda _e, _m: (
                        {"core_tsmom_1d": {"ETH-USDT-SWAP": D("-1600"), "BTC-USDT-SWAP": D("1000")}, "donchian_ens_9": {}, "xsmom_14d_stagger7": {}, "carry_3_spot_swap": {}},
                        {"ETH-USDT-SWAP": "TAKER", "BTC-USDT-SWAP": "TAKER"},
                        [],
                    ),
                )

            self.assertFalse(res1["ok"], "persist failure must mark run ok=False")
            self.assertTrue(res1["halted"])
            self.assertTrue(res1["disaster_latched"])
            self.assertTrue(res1.get("latch_persist_failed"), "must explicitly report latch_persist_failed=True")
            self.assertFalse(res1.get("health_red_latched"), "must not rely on health red brake to mask persist bug")
            self.assertEqual(sender.positions_contracts.get("BTC-USDT-SWAP", ZERO), ZERO, "no new BTC exposure on persist failure")
            self.assertGreaterEqual(sender.positions_contracts.get("ETH-USDT-SWAP", ZERO), ZERO, "no reverse short on persist failure")

            # Restart with fresh DemoExecutionStore + equity rebound to 10000: MUST still block new entries!
            store_restarted = DemoExecutionStore(work_dir)
            broker2 = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0)
            orders_before = len(_posted(sender))
            with mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
                res2 = execute_demo_rebalance(
                    broker2,
                    store_restarted,
                    config=cfg,
                    market_snap=_xs_market(0, flip=False),
                    kill_switch_path=ks,
                    now_utc=t0,
                    virtual_targets_builder=lambda _e, _m: (
                        {"core_tsmom_1d": {"ETH-USDT-SWAP": D("-1600"), "BTC-USDT-SWAP": D("1000")}, "donchian_ens_9": {}, "xsmom_14d_stagger7": {}, "carry_3_spot_swap": {}},
                        {"ETH-USDT-SWAP": "TAKER", "BTC-USDT-SWAP": "TAKER"},
                        [],
                    ),
                )
            self.assertTrue(res2["disaster_latched"], "fallback latch must survive restart and equity rebound")
            self.assertEqual(len(_posted(sender)), orders_before, "restart after persist failure must NOT add any new exposure")
            self.assertTrue(bool(store_restarted.kv_get("disaster_latched", False)), "recovered store should heal SQLite latch")

    def test_p0_latch_persist_failure_hard_and_record_order_failure_still_lock_and_flatten(self):
        sender = FakeOkxDemoSender(equity_usdt="10000")
        broker = _make_sequence_broker(sender, ["10000", "10000", "8500", "10000"])
        cfg = LitePortfolioConfig(disaster_daily_loss_pct=D("10"), hard_daily_loss_pct=D("15"))
        t0 = datetime(2026, 12, 10, 8, 5, tzinfo=TPE).astimezone(UTC)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            work_dir = root / "demo_hard"
            ks = root / "ks.jsonl"
            store = DemoExecutionStore(work_dir)
            sender.positions_contracts["ETH-USDT-SWAP"] = D("10")
            store.record_order(OrderResult("seed_eth", "ETH-USDT-SWAP", "buy", "market", D("1"), D("1"), D("3200"), ZERO, "FILLED"))

            orig_kv = store.kv_set_and_bump_rev

            def _fail_latch_write(values, **kwargs):
                if "disaster_latched" in values or "hard_latched" in values:
                    raise OSError("simulated_sqlite_disk_error")
                return orig_kv(values, **kwargs)

            store.kv_set_and_bump_rev = _fail_latch_write  # type: ignore[method-assign]
            with mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
                res = execute_demo_rebalance(
                    broker,
                    store,
                    config=cfg,
                    market_snap=_xs_market(0, flip=False),
                    kill_switch_path=ks,
                    now_utc=t0,
                )
            self.assertFalse(res["ok"])
            self.assertTrue(res["hard_latched"])
            self.assertTrue(res["disaster_latched"])
            self.assertTrue(res["kill_switch_engaged"], "hard breach must independently engage shared Kill-Switch")
            self.assertTrue(odb.is_kill_switch_engaged(ks))
            self.assertTrue(res.get("latch_persist_failed"))
            self.assertEqual(sender.positions_contracts.get("ETH-USDT-SWAP", ZERO), ZERO, "hard breach must still flatten owned ETH")

            # Also verify record_order failure AFTER fill cannot drop a soft latch (latch writes BEFORE trade side-effects)
            work_dir2 = root / "demo_rec_fail"
            store2 = DemoExecutionStore(work_dir2)
            sender2 = FakeOkxDemoSender(equity_usdt="10000")
            sender2.positions_contracts["ETH-USDT-SWAP"] = D("10")
            store2.record_order(OrderResult("seed_eth2", "ETH-USDT-SWAP", "buy", "market", D("1"), D("1"), D("3200"), ZERO, "FILLED"))
            broker2 = _make_sequence_broker(sender2, ["10000", "10000", "9000", "10000"])
            store2.record_order = mock.Mock(side_effect=OSError("record_order_io_error"))  # type: ignore[method-assign]
            with mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
                with self.assertRaises(OSError):
                    execute_demo_rebalance(
                        broker2,
                        store2,
                        config=cfg,
                        market_snap=_xs_market(0, flip=False),
                        now_utc=t0,
                        virtual_targets_builder=lambda _e, _m: (
                            {"core_tsmom_1d": {"ETH-USDT-SWAP": D("-1600")}, "donchian_ens_9": {}, "xsmom_14d_stagger7": {}, "carry_3_spot_swap": {}},
                            {"ETH-USDT-SWAP": "TAKER"},
                            [],
                        ),
                    )
            store2_restarted = DemoExecutionStore(work_dir2)
            self.assertTrue(bool(store2_restarted.kv_get("disaster_latched", False)), "soft latch must already be persisted before record_order")

    def test_p0_mid_run_drop_blocks_same_run_reversal_open_and_maker_chase_requote(self):
        t0 = datetime(2026, 12, 10, 8, 5, tzinfo=TPE).astimezone(UTC)
        cfg = LitePortfolioConfig(disaster_daily_loss_pct=D("20"), hard_daily_loss_pct=D("30"))

        # Case A: ETH close fill causes equity to drop to 7900 (-21%) -> same-run BTC buy & ETH reverse short MUST be blocked
        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td) / "demo")
            sender = FakeOkxDemoSender(equity_usdt="10000")
            sender.positions_contracts["ETH-USDT-SWAP"] = D("10")
            store.record_order(OrderResult("seed_eth", "ETH-USDT-SWAP", "buy", "market", D("1"), D("1"), D("3200"), ZERO, "FILLED"))
            orig_send = sender.send

            def _drop_after_first_order(method, target, headers, body):
                out = orig_send(method, target, headers, body)
                if method == "POST" and "/api/v5/trade/order" in target:
                    sender.equity_usdt = "7900"
                return out

            sender.send = _drop_after_first_order  # type: ignore[method-assign]
            broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0)
            with mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
                res = execute_demo_rebalance(
                    broker,
                    store,
                    config=cfg,
                    market_snap=_xs_market(0, flip=False),
                    now_utc=t0,
                    virtual_targets_builder=lambda _e, _m: (
                        {"core_tsmom_1d": {"ETH-USDT-SWAP": D("-1600"), "BTC-USDT-SWAP": D("1000")}, "donchian_ens_9": {}, "xsmom_14d_stagger7": {}, "carry_3_spot_swap": {}},
                        {"ETH-USDT-SWAP": "TAKER", "BTC-USDT-SWAP": "TAKER"},
                        [],
                    ),
                )
            self.assertTrue(res["disaster_latched"])
            self.assertTrue(bool(store.kv_get("disaster_latched", False)))
            self.assertEqual(sender.positions_contracts.get("ETH-USDT-SWAP", ZERO), ZERO, "ETH close leg runs, reverse short MUST be blocked")
            self.assertEqual(sender.positions_contracts.get("BTC-USDT-SWAP", ZERO), ZERO, "subsequent BTC buy in same run MUST be blocked")

        # Case B: Maker-chase post-only crossed -> equity drops to 7900 before market chase -> chase MUST be blocked!
        with tempfile.TemporaryDirectory() as td:
            store_m = DemoExecutionStore(Path(td) / "demo_maker")
            sender_m = FakeOkxDemoSender(equity_usdt="10000")
            broker_m = OkxDemoBroker(_creds(), sender=sender_m, post_only_wait_s=0.0, post_only_rounds=2)

            def _post_only_rejected(*, inst_id, side, qty, price, cl_ord_id, reduce_only=False, **kw):
                sender_m.equity_usdt = "7900"
                return OrderResult(cl_ord_id, inst_id, side, "post_only", qty, ZERO, ZERO, ZERO, "CANCELED", reason="post_only_crossed")

            broker_m.place_post_only = _post_only_rejected  # type: ignore[method-assign]
            with mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
                res_m = execute_demo_rebalance(
                    broker_m,
                    store_m,
                    config=cfg,
                    market_snap=_xs_market(0, flip=False),
                    now_utc=t0,
                    virtual_targets_builder=lambda _e, _m: (
                        {"core_tsmom_1d": {"BTC-USDT-SWAP": D("1000")}, "donchian_ens_9": {}, "xsmom_14d_stagger7": {}, "carry_3_spot_swap": {}},
                        {"BTC-USDT-SWAP": "MAKER_CHASE"},
                        [],
                    ),
                )
            self.assertTrue(res_m["disaster_latched"])
            self.assertEqual(sender_m.positions_contracts.get("BTC-USDT-SWAP", ZERO), ZERO, "maker requote / market chase MUST be blocked after drop")

    def test_p0_post_trade_zero_equity_flattens_while_missing_total_eq_blocks_without_false_flatten(self):
        t0 = datetime(2026, 12, 10, 8, 5, tzinfo=TPE).astimezone(UTC)
        cfg = LitePortfolioConfig(disaster_daily_loss_pct=D("20"), hard_daily_loss_pct=D("30"))

        # Subcase A: valid 0 equity on post-trade snapshot triggers hard line, Kill-Switch, and emergency flatten!
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = DemoExecutionStore(root / "demo0")
            ks = root / "ks0.jsonl"
            sender = FakeOkxDemoSender(equity_usdt="10000")
            sender.positions_contracts["ETH-USDT-SWAP"] = D("10")
            store.record_order(OrderResult("seed_eth", "ETH-USDT-SWAP", "buy", "market", D("1"), D("1"), D("3200"), ZERO, "FILLED"))
            broker = _make_sequence_broker(sender, ["10000", "10000", "10000", "0"])
            with mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
                res = execute_demo_rebalance(
                    broker,
                    store,
                    config=cfg,
                    market_snap=_xs_market(0, flip=False),
                    kill_switch_path=ks,
                    now_utc=t0,
                    virtual_targets_builder=lambda _e, _m: (
                        {"core_tsmom_1d": {"ETH-USDT-SWAP": D("3200")}, "donchian_ens_9": {}, "xsmom_14d_stagger7": {}, "carry_3_spot_swap": {}},
                        {"ETH-USDT-SWAP": "TAKER"},
                        [],
                    ),
                )
            self.assertFalse(res["ok"])
            self.assertTrue(res["hard_latched"])
            self.assertTrue(res["disaster_latched"])
            self.assertTrue(res["kill_switch_engaged"])
            self.assertTrue(odb.is_kill_switch_engaged(ks))
            self.assertEqual(sender.positions_contracts.get("ETH-USDT-SWAP", ZERO), ZERO, "valid 0 equity must flatten owned positions")

        # Subcase B: missing/empty totalEq from OKX balance is equity_known=False -> blocks new risk, NO false hard flatten!
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store_u = DemoExecutionStore(root / "demo_unk")
            ks_u = root / "ks_unk.jsonl"
            sender_u = FakeOkxDemoSender(equity_usdt="10000")
            sender_u.positions_contracts["ETH-USDT-SWAP"] = D("10")
            store_u.record_order(OrderResult("seed_eth_u", "ETH-USDT-SWAP", "buy", "market", D("1"), D("1"), D("3200"), ZERO, "FILLED"))
            broker_u = OkxDemoBroker(_creds(), sender=sender_u, post_only_wait_s=0.0)
            orig_send_u = sender_u.send
            bal_calls = {"n": 0}

            def _missing_eq_on_reconcile(method, target, headers, body):
                st, raw = orig_send_u(method, target, headers, body)
                if method == "GET" and target.startswith("/api/v5/account/balance"):
                    bal_calls["n"] += 1
                    if bal_calls["n"] >= 3:
                        payload = json.loads(raw.decode("utf-8"))
                        payload["data"][0]["totalEq"] = ""
                        return st, json.dumps(payload).encode("utf-8")
                return st, raw

            sender_u.send = _missing_eq_on_reconcile  # type: ignore[method-assign]
            with mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
                res_u = execute_demo_rebalance(
                    broker_u,
                    store_u,
                    config=cfg,
                    market_snap=_xs_market(0, flip=False),
                    kill_switch_path=ks_u,
                    now_utc=t0,
                    virtual_targets_builder=lambda _e, _m: (
                        {"core_tsmom_1d": {"ETH-USDT-SWAP": D("3200"), "BTC-USDT-SWAP": D("1000")}, "donchian_ens_9": {}, "xsmom_14d_stagger7": {}, "carry_3_spot_swap": {}},
                        {"ETH-USDT-SWAP": "TAKER", "BTC-USDT-SWAP": "TAKER"},
                        [],
                    ),
                )
            self.assertFalse(res_u["hard_latched"], "missing totalEq must NOT falsely trigger hard flatten")
            self.assertFalse(odb.is_kill_switch_engaged(ks_u))
            self.assertEqual(sender_u.positions_contracts.get("ETH-USDT-SWAP", ZERO), D("10"), "existing position must not be false-flattened")
            self.assertEqual(sender_u.positions_contracts.get("BTC-USDT-SWAP", ZERO), ZERO, "missing equity must block new BTC exposure")
            self.assertTrue(any("EQUITY_UNKNOWN" in a for a in res_u["alerts"]))

    def test_p1_hard_latch_and_kill_switch_return_fields_accurate_across_runs(self):
        t0 = datetime(2026, 12, 10, 8, 5, tzinfo=TPE).astimezone(UTC)
        cfg = LitePortfolioConfig(disaster_daily_loss_pct=D("20"), hard_daily_loss_pct=D("30"))
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = DemoExecutionStore(root / "demo")
            ks = root / "ks.jsonl"
            sender = FakeOkxDemoSender(equity_usdt="10000")
            sender.positions_contracts["ETH-USDT-SWAP"] = D("10")
            store.record_order(OrderResult("seed_eth", "ETH-USDT-SWAP", "buy", "market", D("1"), D("1"), D("3200"), ZERO, "FILLED"))
            broker = _make_sequence_broker(sender, ["10000", "10000", "7000", "10000"])
            with mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
                r1 = execute_demo_rebalance(broker, store, config=cfg, market_snap=_xs_market(0, flip=False), kill_switch_path=ks, now_utc=t0)
                r2 = execute_demo_rebalance(
                    OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0),
                    store,
                    config=cfg,
                    market_snap=_xs_market(0, flip=False),
                    kill_switch_path=ks,
                    now_utc=t0,
                )
            self.assertTrue(r1["hard_latched"])
            self.assertTrue(r1["kill_switch_engaged"], "r1 must reflect actual engaged Kill-Switch, not pre-trigger False")
            self.assertTrue(r2["kill_switch_engaged"])
            self.assertTrue(r2["hard_latched"], "r2 Kill-Switch branch must still report persisted hard_latched=True")

    def test_p1_partial_emergency_flatten_syncs_paused_carry_shares_to_confirmed_fills(self):
        t0 = datetime(2026, 12, 10, 8, 5, tzinfo=TPE).astimezone(UTC)
        cfg = LitePortfolioConfig(disaster_daily_loss_pct=D("20"), hard_daily_loss_pct=D("30"))
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = DemoExecutionStore(root / "demo")
            ks = root / "ks.jsonl"
            sender = FakeOkxDemoSender(equity_usdt="10000")
            b_tmp = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0)
            ct = b_tmp.load_instruments(["DOGE-USDT-SWAP"])["DOGE-USDT-SWAP"].ct_val
            sender.positions_contracts["DOGE-USDT-SWAP"] = D("-2000") / ct
            sender.spot_balances["DOGE"] = D("2000")
            store.record_order(OrderResult("s_sw", "DOGE-USDT-SWAP", "sell", "market", D("2000"), D("2000"), D("0.2"), ZERO, "FILLED"))
            store.record_order(OrderResult("s_sp", "DOGE-USDT", "buy", "market", D("2000"), D("2000"), D("0.2"), ZERO, "FILLED"))
            inst = _instances(carry_3_spot_swap={"state": "paused", "last_qty": {"DOGE-USDT": "2000", "DOGE-USDT-SWAP": "-2000"}})
            broker = _make_sequence_broker(sender, ["10000", "10000", "7000", "7000"])
            orig_pm = broker.place_market

            def _half_fill_swap(*, inst_id, side, qty, cl_ord_id, reduce_only=False, **kw):
                if inst_id == "DOGE-USDT-SWAP" and side == "buy":
                    r = orig_pm(inst_id=inst_id, side=side, qty=qty / D("2"), cl_ord_id=cl_ord_id, reduce_only=reduce_only, **kw)
                    return OrderResult(r.cl_ord_id, r.inst_id, r.side, r.order_type, qty, r.filled_qty, r.avg_fill_px, r.fee_usdt, "CANCELED", reason="partial_fill")
                return orig_pm(inst_id=inst_id, side=side, qty=qty, cl_ord_id=cl_ord_id, reduce_only=reduce_only, **kw)

            broker.place_market = _half_fill_swap  # type: ignore[method-assign]
            with mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
                res = rebalance_instances(
                    broker,
                    store,
                    config=cfg,
                    market_snap=_xs_market(0, flip=False),
                    instances=inst,
                    trigger="daily",
                    kill_switch_path=ks,
                    now_utc=t0,
                )
            owned = store.get_owned_positions_qty()
            self.assertEqual(owned.get("DOGE-USDT"), D("1000"))
            self.assertEqual(owned.get("DOGE-USDT-SWAP"), D("-1000"))
            self.assertEqual(D(inst["carry_3_spot_swap"]["last_qty"]["DOGE-USDT"]), D("1000"))
            self.assertEqual(D(inst["carry_3_spot_swap"]["last_qty"]["DOGE-USDT-SWAP"]), D("-1000"))
            self.assertTrue(res.get("share_sync", {}).get("aligned"), f"shares must align with owned: {res.get('share_sync')}")
            # Event log must NOT falsely claim flatten completed when positions remain
            ev_titles = [e["title"] for e in store.get_history(limit=10)["events"]]
            self.assertFalse(any("已只減倉全平本引擎部位" in t for t in ev_titles), f"incomplete flatten misreported as completed: {ev_titles}")

    def test_p1_paper_proportional_net_zeroing_allowed_below_min_trade_while_partial_trim_stays_gated(self):
        prices = {"BTC-USDT-SWAP": D("1000")}
        with tempfile.TemporaryDirectory() as td:
            eng = LitePaperEngine(work_dir=Path(td), market_store=_synth_store())
            eng.reset_paper(total_capital_usdt=D("20000"))
            with eng._connect() as conn:
                cfg = LitePortfolioConfig.from_dict(eng._kv_get(conn, "config", {}))
                # Step 1 & 2: build +1, +2, -2.999 -> net +0.001 (1 USDT < min_trade 10 USDT)
                eng._apply_single_writer_deltas(
                    conn, cfg=cfg, prices=prices,
                    target_virtual={"core_tsmom_1d": {"BTC-USDT-SWAP": D("1")}, "donchian_ens_9": {"BTC-USDT-SWAP": D("2")}, "xsmom_14d_stagger7": {"BTC-USDT-SWAP": D("-2.98")}},
                    exec_modes={}, run_key="s1", reason="seed", block_increase=False,
                )
                eng._apply_single_writer_deltas(
                    conn, cfg=cfg, prices=prices,
                    target_virtual={"core_tsmom_1d": {"BTC-USDT-SWAP": D("1")}, "donchian_ens_9": {"BTC-USDT-SWAP": D("2")}, "xsmom_14d_stagger7": {"BTC-USDT-SWAP": D("-2.999")}},
                    exec_modes={}, run_key="s2", reason="seed", block_increase=False,
                )
                res_zero = eng._apply_single_writer_deltas(
                    conn, cfg=cfg, prices=prices,
                    target_virtual={"core_tsmom_1d": {"BTC-USDT-SWAP": ZERO}, "donchian_ens_9": {"BTC-USDT-SWAP": ZERO}, "xsmom_14d_stagger7": {"BTC-USDT-SWAP": D("-2.999")}},
                    exec_modes={}, run_key="z1", reason="rebalance", block_increase=True,
                )
                ex_after = {r["inst_id"]: D(r["qty"]) for r in conn.execute("SELECT inst_id, qty FROM exchange_positions").fetchall()}
                rec = eng._reconcile_conn(conn)
            self.assertEqual(ex_after, {}, f"net close to 0 must bypass min_trade_usdt, skipped={res_zero['skipped']}")
            self.assertTrue(rec["reconciled"])

            # 5 USDT boundary check (default min_trade_usdt = 5 USDT):
            # - 4.99 USDT partial non-zeroing trim -> skipped (below_min_trade)
            # - 5.00 USDT partial non-zeroing trim -> allowed
            # - 4.99 USDT net close to 0 -> allowed (bypasses min_trade_usdt)
            eng2 = LitePaperEngine(work_dir=Path(td) / "b5", market_store=_synth_store())
            eng2.reset_paper(total_capital_usdt=D("20000"))
            with eng2._connect() as conn:
                cfg2 = LitePortfolioConfig.from_dict(eng2._kv_get(conn, "config", {}))
                eng2._apply_single_writer_deltas(
                    conn, cfg=cfg2, prices=prices,
                    target_virtual={"core_tsmom_1d": {"BTC-USDT-SWAP": D("0.020")}},
                    exec_modes={}, run_key="b5_seed", reason="seed", block_increase=False,
                )
                res_trim_under = eng2._apply_single_writer_deltas(
                    conn, cfg=cfg2, prices=prices,
                    target_virtual={"core_tsmom_1d": {"BTC-USDT-SWAP": D("0.01501")}},  # 4.99 USDT partial trim (< 5)
                    exec_modes={}, run_key="b5_trim_under", reason="rebalance", block_increase=True,
                )
                self.assertIn("BTC-USDT-SWAP:below_min_trade", res_trim_under["skipped"])
                res_trim_exact = eng2._apply_single_writer_deltas(
                    conn, cfg=cfg2, prices=prices,
                    target_virtual={"core_tsmom_1d": {"BTC-USDT-SWAP": D("0.015")}},  # 5.00 USDT partial trim (== 5)
                    exec_modes={}, run_key="b5_trim_exact", reason="rebalance", block_increase=True,
                )
                self.assertEqual(len(res_trim_exact["executed_orders"]), 1, f"exact 5 USDT partial trim must execute: {res_trim_exact}")
                # Reduce down to 0.00499 (4.99 USDT remaining), then net close to 0 must succeed
                eng2._apply_single_writer_deltas(
                    conn, cfg=cfg2, prices=prices,
                    target_virtual={"core_tsmom_1d": {"BTC-USDT-SWAP": D("0.00499")}},  # 10.01 USDT reduce -> leaves 0.00499
                    exec_modes={}, run_key="b5_red10", reason="rebalance", block_increase=True,
                )
                res_close_under5 = eng2._apply_single_writer_deltas(
                    conn, cfg=cfg2, prices=prices,
                    target_virtual={"core_tsmom_1d": {"BTC-USDT-SWAP": ZERO}},  # 4.99 USDT net close to 0
                    exec_modes={}, run_key="b5_close499", reason="rebalance", block_increase=True,
                )
                ex2 = {r["inst_id"]: D(r["qty"]) for r in conn.execute("SELECT inst_id, qty FROM exchange_positions").fetchall()}
            self.assertEqual(ex2, {}, f"4.99 USDT net close to 0 must succeed, skipped={res_close_under5['skipped']}")

    def test_p0_existing_preflight_breach_persists_in_real_run_and_stays_readonly_in_preflight_and_dry_run(self):
        t0 = datetime(2026, 12, 10, 8, 5, tzinfo=TPE).astimezone(UTC)
        cfg = LitePortfolioConfig(disaster_daily_loss_pct=D("20"), hard_daily_loss_pct=D("30"))
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = DemoExecutionStore(root / "demo")
            ks = root / "ks.jsonl"
            store.get_or_update_risk_state(D("10000"), disaster_daily_loss_pct=D("20"), hard_daily_loss_pct=D("30"), now_utc=t0)
            sender = FakeOkxDemoSender(equity_usdt="10000")
            sender.positions_contracts["ETH-USDT-SWAP"] = D("10")
            store.record_order(OrderResult("seed_eth", "ETH-USDT-SWAP", "buy", "market", D("1"), D("1"), D("3200"), ZERO, "FILLED"))

            # 1) Standalone preflight stays strictly read-only
            pf = preflight_demo_account(
                _make_sequence_broker(sender, ["7000"]),
                cfg,
                store=store,
                now_utc=t0,
            )
            self.assertTrue(pf["hard_latched"])
            self.assertFalse(bool(store.kv_get("hard_latched", False)), "standalone preflight must remain read-only")

            # 2) dry_run preserves preflight breach projection across rebound, writing nothing
            with mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
                dry_res = execute_demo_rebalance(
                    _make_sequence_broker(sender, ["7000", "10000", "10000"]),
                    store,
                    config=cfg,
                    market_snap=_xs_market(0, flip=False),
                    kill_switch_path=ks,
                    dry_run=True,
                    now_utc=t0,
                )
            self.assertTrue(dry_res["hard_latched"], "dry_run must propagate preflight hard breach across rebound")
            self.assertFalse(bool(store.kv_get("hard_latched", False)), "dry_run must NOT write SQLite")
            self.assertFalse(odb.is_kill_switch_engaged(ks))

            # 3) Real run persists preflight breach BEFORE rebound and flattens ETH without buying BTC or reversing
            with mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
                real_res = execute_demo_rebalance(
                    _make_sequence_broker(sender, ["7000", "10000", "10000", "10000"]),
                    store,
                    config=cfg,
                    market_snap=_xs_market(0, flip=False),
                    kill_switch_path=ks,
                    dry_run=False,
                    now_utc=t0,
                    virtual_targets_builder=lambda _e, _m: (
                        {"core_tsmom_1d": {"ETH-USDT-SWAP": D("-1600"), "BTC-USDT-SWAP": D("1000")}, "donchian_ens_9": {}, "xsmom_14d_stagger7": {}, "carry_3_spot_swap": {}},
                        {"ETH-USDT-SWAP": "TAKER", "BTC-USDT-SWAP": "TAKER"},
                        [],
                    ),
                )
            self.assertFalse(real_res["ok"])
            self.assertTrue(real_res["hard_latched"])
            self.assertTrue(real_res["kill_switch_engaged"])
            self.assertTrue(bool(store.kv_get("hard_latched", False)))
            self.assertTrue(odb.is_kill_switch_engaged(ks))
            self.assertEqual(sender.positions_contracts.get("ETH-USDT-SWAP", ZERO), ZERO)
            self.assertEqual(sender.positions_contracts.get("BTC-USDT-SWAP", ZERO), ZERO)

    def test_p0_existing_demo_min_roundtrip_blocked_by_soft_latch_and_uses_real_config(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = DemoExecutionStore(root / "demo")
            ks = root / "ks.jsonl"
            store.kv_set("disaster_latched", True)
            sender = FakeOkxDemoSender(equity_usdt="10000")
            broker = OkxDemoBroker(_creds(), sender=sender, post_only_wait_s=0.0)
            with self.assertRaises(odb.DemoBrokerError):
                odb.run_demo_min_roundtrip_test(
                    broker, store, inst_id="DOGE-USDT-SWAP", kill_switch_path=ks,
                    config=LitePortfolioConfig(disaster_daily_loss_pct=D("10"), hard_daily_loss_pct=D("15")),
                )
            self.assertEqual(_posted(sender), [], "soft latch must block Demo min roundtrip open order")

            # Live breach under custom account config (soft=10%, baseline=10000, equity=9000) must also block & latch
            store2 = DemoExecutionStore(root / "demo2")
            store2.get_or_update_risk_state(D("10000"), disaster_daily_loss_pct=D("10"), hard_daily_loss_pct=D("15"))
            sender2 = FakeOkxDemoSender(equity_usdt="9000")
            broker2 = OkxDemoBroker(_creds(), sender=sender2, post_only_wait_s=0.0)
            with self.assertRaises(odb.DemoBrokerError):
                odb.run_demo_min_roundtrip_test(
                    broker2, store2, inst_id="DOGE-USDT-SWAP", kill_switch_path=ks,
                    config=LitePortfolioConfig(disaster_daily_loss_pct=D("10"), hard_daily_loss_pct=D("15")),
                )
            self.assertEqual(_posted(sender2), [], "roundtrip hitting custom 10% soft line must refuse open order")
            self.assertTrue(bool(store2.kv_get("disaster_latched", False)), "roundtrip soft breach must persist latch")

    def test_p0_existing_paper_exit_single_strategy_blocks_net_reversal_under_soft_latch_and_allows_reduce(self):
        with tempfile.TemporaryDirectory() as td:
            eng = LitePaperEngine(work_dir=Path(td), market_store=_synth_store())
            eng.reset_paper(total_capital_usdt=D("10000"))
            idx = int(eng.get_overview()["bar_index"])
            prices = eng.market_store.snapshot_at(idx)["latest_prices"]
            with eng._connect() as conn:
                cfg = LitePortfolioConfig.from_dict(eng._kv_get(conn, "config", {}))
                eng._apply_single_writer_deltas(
                    conn, cfg=cfg, prices=prices,
                    target_virtual={
                        "core_tsmom_1d": {"BTC-USDT-SWAP": D("0.010")},
                        "xsmom_14d_stagger7": {"BTC-USDT-SWAP": D("-0.005")},
                        "donchian_ens_9": {"ETH-USDT-SWAP": D("0.20")},
                    },
                    exec_modes={}, run_key="seed_exit", reason="seed", block_increase=False,
                )
                eng._kv_set(conn, "disaster_latched", True)

            # Exiting core_tsmom_1d would flip BTC net from +0.005 to -0.005 -> MUST be refused & stay enabled!
            res_rev = eng.exit_single_strategy("core_tsmom_1d")
            self.assertFalse(res_rev["ok"], f"exit causing net reversal under soft latch must be refused: {res_rev}")
            self.assertTrue(eng.get_config().strategy_enabled["core_tsmom_1d"], "refused exit must NOT disable strategy")
            with eng._connect() as conn:
                ex_map = {r["inst_id"]: D(r["qty"]) for r in conn.execute("SELECT inst_id, qty FROM exchange_positions").fetchall()}
            self.assertEqual(ex_map.get("BTC-USDT-SWAP"), D("0.005"), "net BTC must remain +0.005, not flip to -0.005")

            # Exiting donchian_ens_9 is pure reduction (ETH +0.20 -> 0) -> MUST be allowed even under soft latch!
            res_ok = eng.exit_single_strategy("donchian_ens_9")
            self.assertTrue(res_ok["ok"], f"pure-reduce exit must be allowed under soft latch: {res_ok}")
            self.assertFalse(eng.get_config().strategy_enabled["donchian_ens_9"])
            with eng._connect() as conn:
                ex_map2 = {r["inst_id"]: D(r["qty"]) for r in conn.execute("SELECT inst_id, qty FROM exchange_positions").fetchall()}
            self.assertNotIn("ETH-USDT-SWAP", ex_map2)

    def test_p1_existing_paper_post_trade_loss_latches_and_zero_trade_keeps_exact_cash(self):
        # Subcase A: equity starts just above -20% (800.01 / 1000), fees/slippage push post-trade equity < 800 -> MUST latch!
        with tempfile.TemporaryDirectory() as td:
            eng = LitePaperEngine(work_dir=Path(td) / "a", market_store=_synth_store())
            eng.reset_paper(total_capital_usdt=D("1000"))
            eng.apply_config({"disaster_daily_loss_pct": "20"})
            with eng._connect() as conn:
                eng._kv_set(conn, "taipei_day", "2026-12-10")
                eng._kv_set(conn, "day_baseline_equity", "1000")
                eng._kv_set(conn, "usdt_cash_usdt", "800.01")
                eng._kv_set(conn, "disaster_latched", False)
            with mock.patch.object(ledger_mod, "_taipei_today", return_value="2026-12-10"):
                eng.step_rebalance(advance_days=1)
            ov = eng.get_overview()
            self.assertLess(D(ov["account"]["total_equity_usdt"]), D("800"))
            self.assertTrue(ov["account"]["disaster_latched"], "post-trade equity breach must latch immediately")
            self.assertEqual(ov["run_state"], "paused")

        # Subcase B: zero trades while paused MUST NOT round exact cash 800.00000033 down to 800.000000!
        with tempfile.TemporaryDirectory() as td:
            eng2 = LitePaperEngine(work_dir=Path(td) / "b", market_store=_synth_store())
            eng2.reset_paper(total_capital_usdt=D("1000"))
            eng2.apply_config({"disaster_daily_loss_pct": "20"})
            eng2.set_pause_new_entries(True)
            with eng2._connect() as conn:
                eng2._kv_set(conn, "taipei_day", "2026-12-10")
                eng2._kv_set(conn, "day_baseline_equity", "1000.0000004")
                eng2._kv_set(conn, "usdt_cash_usdt", "800.00000033")
                eng2._kv_set(conn, "disaster_latched", False)
            with mock.patch.object(ledger_mod, "_taipei_today", return_value="2026-12-10"):
                eng2.step_rebalance(advance_days=1)
                with eng2._connect() as conn:
                    cash_after = eng2._kv_get(conn, "usdt_cash_usdt")
                eng2.step_rebalance(advance_days=1)
            self.assertEqual(D(cash_after), D("800.00000033"), "zero-trade step must not truncate exact cash")
            self.assertFalse(eng2.get_overview()["account"]["disaster_latched"], "exact cash above threshold must not false-latch")

    def test_p1_existing_clear_disaster_latch_updates_stale_account_snapshot_for_get_endpoints(self):
        with tempfile.TemporaryDirectory() as td:
            wdir = Path(td) / "w"
            app = create_lite_app(
                project_root=Path.cwd(),
                data_dir=Path("__nonexistent_dir_for_stoploss_tests__"),
                work_dir=wdir,
                dist_dir=Path(td) / "no-dist",
                external_kill_switch_path=Path(td) / "ks.jsonl",
            )
            client = TestClient(app)
            client.post("/api/lite/config/apply", json={"patch": {"disaster_daily_loss_pct": "20", "hard_daily_loss_pct": "30"}})
            store = DemoExecutionStore(wdir)
            today = datetime.now(TPE).strftime("%Y-%m-%d")
            store.kv_set_many(
                {
                    "taipei_day": today,
                    "day_baseline_equity": "10000",
                    "disaster_latched": True,
                    "hard_latched": False,
                    ACCOUNT_KV: {
                        "ts": "2026-12-10T01:00:00Z",
                        "equity_usdt": "7000.00",
                        "equity_usdt_exact": "7000",
                        "avail_usdt": "7000.00",
                        "imr_usdt": "0",
                        "mmr_usdt": "0",
                        "upl_usdt": "0",
                        "mgn_ratio": "0",
                        "margin_usage_pct": "0",
                        "marks": {},
                        "positions": [],
                        "spot": [],
                        "pending_orders": [],
                        "algo_orders": [],
                    },
                }
            )
            store.clear_disaster_latch(D("9900"), disaster_daily_loss_pct=D("20"))
            r_inst = client.get("/api/lite/instances").json()
            r_stat = client.get("/api/lite/status").json()
            self.assertFalse(r_inst["disaster_latched"], "GET /instances must not re-latch from stale 7000 snapshot after clear")
            self.assertFalse(r_stat["disaster_latched"], "GET /status must not re-latch from stale 7000 snapshot after clear")
            self.assertFalse(r_inst["hard_latched"])
            self.assertFalse(r_stat["hard_latched"])


if __name__ == "__main__":
    unittest.main()
