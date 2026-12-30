"""Regression tests for A2 carry-overlap naked-short guard, B1 specs 2.1/2.2, and id=51 log level."""

from __future__ import annotations

import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from catos_lite import okx_demo_broker as odb
from catos_lite.api import create_lite_app
from catos_lite.broker import BBO, AccountSnapshot, OrderResult
from catos_lite.config import LitePortfolioConfig
from catos_lite.demo_instances import (
    _blank_instance,
    build_instance_targets,
    load_instances,
    save_instances,
)
from catos_lite.health_monitor import (
    CLEAR_CONFIRM_TEXT,
    DAILY_EQUITY_KV,
    HEALTH_MONITOR_KV,
    clear_health_red_latch,
    compute_health_status,
    estimate_baseline_mdd_pct,
    update_daily_equity_history,
)
from catos_lite.ledger import MarketSeriesStore
from catos_lite.okx_demo_broker import (
    DemoCredentials,
    DemoExecutionStore,
    InstrumentSpec,
    OkxDemoBroker,
    execute_demo_rebalance,
)
from catos_lite.portfolio_runtime import PortfolioRuntime
from catos_lite.reconciler import ReconcileConfig, RiskState, reconcile_targets
from catos_lite.strategies import TargetAllocation
from catos_lite.tail_guard import (
    ALT_SHORT_ENTRIES_KV,
    TAIL_GUARD_STATUS_KV,
    apply_alt_short_cap,
    check_instrument_tail_restriction,
    directional_alt_short_qty,
    evaluate_alt_short_4h_stops,
    latest_closed_4h_boundary_ms,
    sync_alt_short_entries,
)
from tests.test_catos_lite_cut2 import FakeOkxDemoSender, _fresh_real_snapshot

D = Decimal
ZERO = D("0")


def _instances(cfg: LitePortfolioConfig, **states: dict) -> dict[str, dict]:
    out = {
        sid: _blank_instance(cfg, sid)
        for sid in ("carry_3_spot_swap", "core_tsmom_1d", "donchian_ens_9", "xsmom_14d_stagger7")
    }
    for sid, patch in states.items():
        out[sid].update(patch)
    return out


class _OverlapStubBroker:
    mode = "demo"

    def __init__(self, *, positions: dict[str, Decimal], marks: dict[str, Decimal], spot_fill_ratio: Decimal):
        self.positions = dict(positions)
        self.marks = dict(marks)
        self.spot_fill_ratio = spot_fill_ratio
        self.spot_state = "REJECTED" if spot_fill_ratio == ZERO else ("PARTIAL" if spot_fill_ratio < D("1") else "FILLED")
        self.placed: list[dict] = []

    def get_snapshot(self) -> AccountSnapshot:
        return AccountSnapshot(
            equity_usdt=D("50000"),
            cash_usdt=D("40000"),
            positions_qty=dict(self.positions),
            mark_prices=dict(self.marks),
        )

    def get_bbo(self, inst_id: str) -> BBO:
        px = self.marks[inst_id]
        return BBO(inst_id, px, px)

    def place_post_only(self, *, inst_id, side, qty, price, cl_ord_id, reduce_only=False, ref_px=None):
        if inst_id == "BTC-USDT" and side == "buy":
            filled = qty * self.spot_fill_ratio
            self.placed.append({"inst_id": inst_id, "side": side, "qty": qty, "filled": filled, "state": self.spot_state})
            return OrderResult(cl_ord_id, inst_id, side, "post_only", qty, filled, price, ZERO, self.spot_state, reason="50124" if filled == ZERO else "")
        self.placed.append({"inst_id": inst_id, "side": side, "qty": qty, "filled": qty, "state": "FILLED"})
        return OrderResult(cl_ord_id, inst_id, side, "post_only", qty, qty, price, ZERO, "FILLED")

    def place_market(self, *, inst_id, side, qty, cl_ord_id, reduce_only=False, ref_px=None):
        if inst_id == "BTC-USDT" and side == "buy":
            filled = qty * self.spot_fill_ratio
            self.placed.append({"inst_id": inst_id, "side": side, "qty": qty, "filled": filled, "state": self.spot_state})
            return OrderResult(cl_ord_id, inst_id, side, "market", qty, filled, self.marks[inst_id], ZERO, self.spot_state, reason="50124" if filled == ZERO else "")
        self.placed.append({"inst_id": inst_id, "side": side, "qty": qty, "filled": qty, "state": "FILLED"})
        return OrderResult(cl_ord_id, inst_id, side, "market", qty, qty, self.marks[inst_id], ZERO, "FILLED")

    def get_order(self, *, inst_id, cl_ord_id):
        raise AssertionError("unexpected get_order")

    def cancel_order(self, *, inst_id, cl_ord_id):
        return OrderResult(cl_ord_id, inst_id, "buy", "post_only", ZERO, ZERO, ZERO, ZERO, "CANCELED")


class CarryOverlapNakedShortGuardTests(unittest.TestCase):
    def _targets(self) -> list[TargetAllocation]:
        # BTC overlaps carry + directional (-5000 held, carry wants +2000 spot / -2000 swap -> merged -7000 swap)
        return [
            TargetAllocation("BTC-USDT", D("2000"), "MAKER_CHASE", "carry_3_spot_swap", "sz=0.04"),
            TargetAllocation("BTC-USDT-SWAP", D("-2000"), "MAKER_CHASE", "carry_3_spot_swap", "ct=4"),
            TargetAllocation("BTC-USDT-SWAP", D("-5000"), "TAKER", "directional_3core", "ct=10"),
        ]

    def test_overlap_spot_50124_withholds_matching_carry_swap_short(self):
        broker = _OverlapStubBroker(
            positions={"BTC-USDT-SWAP": D("-0.10")},  # -5000 U existing directional short at 50000
            marks={"BTC-USDT": D("50000"), "BTC-USDT-SWAP": D("50000")},
            spot_fill_ratio=ZERO,
        )
        cfg = ReconcileConfig(run_key="ov1", buffer_pct=D("0.05"), min_trade_usdt=D("5"))
        rs = RiskState("2026-12-19", D("50000"))
        outcome = reconcile_targets(broker, self._targets(), config=cfg, risk_state=rs)
        self.assertFalse(outcome.halted)
        # Spot buy attempted FIRST and rejected (50124); matching -2000 swap short MUST NOT be placed!
        swap_orders = [p for p in broker.placed if p["inst_id"] == "BTC-USDT-SWAP"]
        self.assertEqual(swap_orders, [])
        self.assertIn("BTC-USDT-SWAP:carry_spot_unfilled_reduced_short", outcome.skipped)

    def test_overlap_spot_partial_fill_cuts_unhedged_swap_short(self):
        broker = _OverlapStubBroker(
            positions={"BTC-USDT-SWAP": D("-0.10")},
            marks={"BTC-USDT": D("50000"), "BTC-USDT-SWAP": D("50000")},
            spot_fill_ratio=D("0.4"),  # only 800 U spot filled; 1200 U unfilled
        )
        cfg = ReconcileConfig(run_key="ov2", buffer_pct=D("0.05"), min_trade_usdt=D("5"))
        rs = RiskState("2026-12-19", D("50000"))
        outcome = reconcile_targets(broker, self._targets(), config=cfg, risk_state=rs)
        self.assertFalse(outcome.halted)
        # First market chase for spot unfilled part fails too -> 0.016 BTC (800 U) filled
        swap_orders = [p for p in broker.placed if p["inst_id"] == "BTC-USDT-SWAP"]
        self.assertEqual(len(swap_orders), 1)
        # Note: reconciler sends spot post_only (0.4*0.04) then market chase (0.4*(0.04-0.016)=0.0096)
        # -> total spot filled = 0.0256 BTC (1280 U), shortfall = 720 U -> swap qty = 0.0256 BTC
        self.assertEqual(swap_orders[0]["qty"], D("0.0256"))
        self.assertEqual(swap_orders[0]["side"], "sell")

    def test_overlap_spot_unknown_halts_before_sending_swap_short(self):
        broker = _OverlapStubBroker(
            positions={"BTC-USDT-SWAP": D("-0.10")},
            marks={"BTC-USDT": D("50000"), "BTC-USDT-SWAP": D("50000")},
            spot_fill_ratio=ZERO,
        )
        broker.spot_state = "UNKNOWN"
        cfg = ReconcileConfig(run_key="ov3", buffer_pct=D("0.05"), min_trade_usdt=D("5"))
        rs = RiskState("2026-12-19", D("50000"))
        outcome = reconcile_targets(broker, self._targets(), config=cfg, risk_state=rs)
        self.assertTrue(outcome.halted)
        self.assertEqual([p for p in broker.placed if p["inst_id"] == "BTC-USDT-SWAP"], [])

    def test_overlap_spot_buffer_skip_and_positive_basis_never_leak_naked_short(self):
        # B01a: spot already holds 0.038 vs target 0.04 (within 12% buffer -> skipped); SWAP sells only 0.038
        broker = _OverlapStubBroker(
            positions={"BTC-USDT": D("0.038"), "BTC-USDT-SWAP": D("-0.10")},
            marks={"BTC-USDT": D("50000"), "BTC-USDT-SWAP": D("50000")},
            spot_fill_ratio=ZERO,
        )
        ts = [
            TargetAllocation("BTC-USDT", D("2000"), "MAKER_CHASE", "carry_3_spot_swap"),
            TargetAllocation("BTC-USDT-SWAP", D("-2000"), "MAKER_CHASE", "carry_3_spot_swap"),
            TargetAllocation("BTC-USDT-SWAP", D("-5000"), "TAKER", "directional_3core"),
        ]
        cfg = ReconcileConfig(run_key="ovb1", buffer_pct=D("0.12"), min_trade_usdt=D("5"))
        out = reconcile_targets(broker, ts, config=cfg, risk_state=RiskState("2026-12-19", D("50000")))
        net_q = D("0.038") + D("-0.10") + sum(p["filled"] * (1 if p["side"] == "buy" else -1) for p in broker.placed)
        self.assertEqual(net_q, D("-0.100"))
        self.assertIn("BTC-USDT:within_buffer", out.skipped)

        # B01b: positive basis (spot 50000, swap 50500), spot 50124 zero-fill -> SWAP MUST sell 0 (no basis leak)
        broker2 = _OverlapStubBroker(
            positions={"BTC-USDT-SWAP": D("-0.10")},
            marks={"BTC-USDT": D("50000"), "BTC-USDT-SWAP": D("50500")},
            spot_fill_ratio=ZERO,
        )
        ts2 = [
            TargetAllocation("BTC-USDT", D("2000"), "MAKER_CHASE", "carry_3_spot_swap"),
            TargetAllocation("BTC-USDT-SWAP", -D("0.04") * D("50500"), "MAKER_CHASE", "carry_3_spot_swap"),
            TargetAllocation("BTC-USDT-SWAP", -D("0.10") * D("50500"), "TAKER", "directional_3core"),
        ]
        out2 = reconcile_targets(broker2, ts2, config=cfg, risk_state=RiskState("2026-12-19", D("50000")))
        self.assertEqual([p for p in broker2.placed if p["inst_id"] == "BTC-USDT-SWAP"], [])
        self.assertIn("BTC-USDT-SWAP:carry_spot_unfilled_reduced_short", out2.skipped)

    def test_red_latch_blocks_selling_hedge_spot_that_would_expose_short(self):
        # B02: neutral +0.04 spot / -0.04 swap; under red latch stopping carry must NOT sell spot alone
        broker = _OverlapStubBroker(
            positions={"BTC-USDT": D("0.04"), "BTC-USDT-SWAP": D("-0.04")},
            marks={"BTC-USDT": D("50000"), "BTC-USDT-SWAP": D("50000")},
            spot_fill_ratio=ZERO,
        )
        ts = [TargetAllocation("BTC-USDT-SWAP", D("-2000"), "TAKER", "directional_3core")]
        cfg = ReconcileConfig(run_key="ovred", buffer_pct=D("0.12"), min_trade_usdt=D("5"))
        out = reconcile_targets(broker, ts, config=cfg, risk_state=RiskState("2026-12-19", D("50000"), soft_latched=True))
        self.assertEqual(broker.placed, [])
        self.assertIn("BTC-USDT:hedge_spot_sell_blocked_would_add_short", out.skipped)


class HealthMonitorTests(unittest.TestCase):
    def test_baseline_interpolation_and_immutability(self):
        self.assertEqual(estimate_baseline_mdd_pct(D("1.0")), D("9.33"))
        self.assertEqual(estimate_baseline_mdd_pct(D("2.0")), D("22.83"))
        self.assertEqual(estimate_baseline_mdd_pct(D("1.5")), D("16.08"))
        now = datetime(2026, 12, 19, 0, 0, tzinfo=UTC)
        st1 = compute_health_status([[ "2026-12-19T00:00:00Z", "10000"]], current_equity=D("10000"), multiplier=D("1.0"), now_utc=now)
        self.assertEqual(st1["baseline_mdd_pct"], "9.33")
        self.assertEqual(st1["red_line_pct"], "14.00")
        self.assertFalse(st1["rolling_6m_known"])
        self.assertFalse(st1["rolling_12m_known"])
        # Subsequent multiplier change must NOT silently inflate immutable baseline MDD!
        st2 = compute_health_status([], current_equity=D("9500"), existing_state=st1, multiplier=D("3.0"), now_utc=now)
        self.assertEqual(st2["baseline_mdd_pct"], "9.33")
        self.assertEqual(st2["red_line_pct"], "14.00")

    def test_yellow_and_review_12m_never_block_trading(self):
        now = datetime(2026, 12, 19, 0, 0, tzinfo=UTC)
        curve_6m = [
            [(now - timedelta(days=190)).strftime("%Y-%m-%dT%H:%M:%SZ"), "10000"],
            [(now - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"), "9500"],
        ]
        st_y = compute_health_status(curve_6m, current_equity=D("9500"), multiplier=D("1.0"), now_utc=now)
        self.assertEqual(st_y["tier"], "yellow")
        self.assertFalse(st_y["block_increase"])
        self.assertFalse(st_y["red_latched"])
        self.assertTrue(st_y["rolling_6m_known"])
        self.assertFalse(st_y["rolling_12m_known"])

        curve_12m = [
            [(now - timedelta(days=370)).strftime("%Y-%m-%dT%H:%M:%SZ"), "10000"],
            [(now - timedelta(days=185)).strftime("%Y-%m-%dT%H:%M:%SZ"), "9800"],
        ]
        st_r12 = compute_health_status(curve_12m, current_equity=D("9600"), multiplier=D("1.0"), now_utc=now)
        self.assertEqual(st_r12["tier"], "review_12m")
        self.assertFalse(st_r12["block_increase"])

    def test_red_latch_persists_across_rebound_until_manual_clear(self):
        now = datetime(2026, 12, 19, 0, 0, tzinfo=UTC)
        curve = [[(now - timedelta(days=5)).strftime("%Y-%m-%dT%H:%M:%SZ"), "10000"]]
        st_red = compute_health_status(curve, current_equity=D("8500"), multiplier=D("1.0"), now_utc=now)
        self.assertEqual(st_red["tier"], "red")
        self.assertTrue(st_red["red_latched"])
        self.assertTrue(st_red["newly_red_latched"])
        self.assertTrue(st_red["block_increase"])

        # Rebound above HWM next day: MUST stay latched!
        st_reb = compute_health_status(curve, current_equity=D("10200"), existing_state=st_red, multiplier=D("1.0"), now_utc=now + timedelta(days=1))
        self.assertEqual(st_reb["tier"], "red")
        self.assertTrue(st_reb["red_latched"])
        self.assertFalse(st_reb["newly_red_latched"])

        # Manual clear below HWM re-anchors epoch so monitor does not immediately re-latch
        cleared = clear_health_red_latch(st_red, current_equity=D("8500"), multiplier=D("1.0"), reason="已檢視市場", now_utc=now + timedelta(hours=1))
        self.assertFalse(cleared["red_latched"])
        self.assertEqual(cleared["hwm_equity"], "8500.00")
        st_after = compute_health_status(curve, current_equity=D("8490"), existing_state=cleared, multiplier=D("1.0"), now_utc=now + timedelta(hours=2))
        self.assertEqual(st_after["tier"], "green")
        self.assertFalse(st_after["red_latched"])

    def test_health_clear_endpoint_bumps_rev_and_red_blocks_only_increases(self):
        sender = FakeOkxDemoSender(equity_usdt="10000")
        with tempfile.TemporaryDirectory() as td:
            app = create_lite_app(
                work_dir=Path(td) / "work",
                dist_dir=Path(td) / "dist",
                external_kill_switch_path=Path(td) / "ks.jsonl",
                demo_credentials_path=Path(td) / "creds.json",
                demo_sender=sender,
            )
            (Path(td) / "creds.json").write_text('{"api_key":"k1","secret":"s1","passphrase":"p1"}', encoding="utf-8")
            store: DemoExecutionStore = app.state.demo_store
            store.kv_set(HEALTH_MONITOR_KV, {"tier": "red", "red_latched": True, "baseline_mdd_pct": "9.33", "hwm_equity": "10000", "current_dd_pct": "15.0"})
            store.kv_set("account_view_v1", {"equity_usdt": "8500", "ts": "2026-12-19T00:00:00Z"})
            rev_before = store.account_rev()

            client = TestClient(app)
            bad = client.post("/api/portfolio/demo/health-clear", json={"confirm_text": "錯的", "reason": "ok"})
            self.assertEqual(bad.status_code, 400)
            ok = client.post("/api/portfolio/demo/health-clear", json={"confirm_text": CLEAR_CONFIRM_TEXT, "reason": "覆核完成"})
            self.assertEqual(ok.status_code, 200)
            self.assertFalse(ok.json()["health_monitor"]["red_latched"])
            self.assertGreater(store.account_rev(), rev_before)

    def test_exact_decimal_red_latch_and_daily_history_and_atomic_clear_rollback(self):
        # B04: 1.0x baseline 9.33 * 1.5 = 13.995; drawdown 14.000% > 13.995% MUST latch red (no pre-rounding)
        r = compute_health_status([], current_equity=D("8600"), existing_state={"hwm_equity": "10000"}, multiplier=D("1"))
        self.assertEqual(r["tier"], "red")
        self.assertTrue(r["red_latched"])
        self.assertEqual(r["red_line_pct"], "14.00")

        # B03: high-freq curve trimmed to 7d still detects 6M yellow & 12M review_12m via daily_history
        now = datetime(2026, 12, 19, 0, 0, tzinfo=UTC)
        hist: list = []
        for day_offset in range(380, 0, -1):
            dt = now - timedelta(days=day_offset)
            eq = D("10000") if day_offset >= 200 else D("9800")
            hist = update_daily_equity_history(hist, eq, now_utc=dt)
        hist = update_daily_equity_history(hist, D("9500"), now_utc=now)
        short_curve = [[(now - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"), "9550"]]
        st_12m = compute_health_status(short_curve, current_equity=D("9500"), multiplier=D("1"), now_utc=now, daily_history=hist)
        self.assertTrue(st_12m["rolling_6m_known"])
        self.assertTrue(st_12m["rolling_12m_known"])
        self.assertEqual(st_12m["tier"], "review_12m")
        self.assertFalse(st_12m["block_increase"])

        # B06: fault inside _bump_rev rolls back ENTIRE health-clear transaction (red remains latched, rev unchanged)
        sender = FakeOkxDemoSender(equity_usdt="8500")
        with tempfile.TemporaryDirectory() as td:
            app = create_lite_app(
                work_dir=Path(td) / "work",
                dist_dir=Path(td) / "dist",
                external_kill_switch_path=Path(td) / "ks.jsonl",
                demo_sender=sender,
            )
            store: DemoExecutionStore = app.state.demo_store
            store.kv_set(HEALTH_MONITOR_KV, {"tier": "red", "red_latched": True, "baseline_mdd_pct": "9.33", "hwm_equity": "10000"})
            store.kv_set("account_view_v1", {"equity_usdt": "8500"})
            rev0 = store.account_rev()
            with mock.patch.object(DemoExecutionStore, "_bump_rev", side_effect=RuntimeError("boom")):
                resp = TestClient(app, raise_server_exceptions=False).post(
                    "/api/portfolio/demo/health-clear", json={"confirm_text": CLEAR_CONFIRM_TEXT, "reason": "fault"}
                )
            self.assertEqual(resp.status_code, 500)
            self.assertTrue(store.kv_get(HEALTH_MONITOR_KV)["red_latched"])
            self.assertEqual(store.account_rev(), rev0)
            # Success bumps rev and rejects stale rev writes
            ok = TestClient(app).post(
                "/api/portfolio/demo/health-clear", json={"confirm_text": CLEAR_CONFIRM_TEXT, "reason": "ok"}
            )
            self.assertEqual(ok.status_code, 200)
            self.assertFalse(store.kv_get(HEALTH_MONITOR_KV)["red_latched"])
            self.assertGreater(store.account_rev(), rev0)
            self.assertFalse(store.kv_set_if_rev({"probe": 1}, rev0))

    def test_rebalance_latches_red_on_fresh_drawdown_before_opening_new_risk(self):
        # B05: stale green state (eq=61000, hwm=70000); fresh equity 60000 (14.29% > 13.995%) MUST block new BTC short
        snap = _fresh_real_snapshot(MarketSeriesStore(data_dir=Path("__nonexistent__")))
        cfg = LitePortfolioConfig(carry_spot_pct=ZERO, max_total_short_pct=D("35"), single_coin_dir_cap_pct=D("50"))
        with tempfile.TemporaryDirectory() as td, mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
            sender = FakeOkxDemoSender(equity_usdt="60000")
            broker = OkxDemoBroker(DemoCredentials("k", "s", "p"), sender=sender, post_only_wait_s=0.0)
            store = DemoExecutionStore(Path(td))
            store.kv_set(
                HEALTH_MONITOR_KV,
                compute_health_status([], current_equity=D("61000"), existing_state={"hwm_equity": "70000"}, multiplier=D("1")),
            )
            res = execute_demo_rebalance(
                broker,
                store,
                config=cfg,
                market_snap=snap,
                virtual_targets_builder=lambda _e, _m: (
                    {"xsmom_14d_stagger7": {"BTC-USDT-SWAP": D("-5000")}},
                    {"BTC-USDT-SWAP": "TAKER"},
                    [],
                    {"no_buffer_insts": {"BTC-USDT-SWAP"}, "short_cap": {"cap_usdt": "21000"}},
                ),
            )
            self.assertTrue(res["health_red_latched"])
            self.assertEqual(sender.positions_contracts, {})
            self.assertFalse(res["short_cap_breach_unavoidable"])
            events = store.get_history(limit=20)["events"]
            self.assertTrue(any(e["level"] == "error" and "紅燈煞車" in e["title"] for e in events))
            self.assertFalse(any("無法完全壓回" in e["title"] for e in events))


class AltShortTailGuardTests(unittest.TestCase):
    def test_alt_short_cap_excludes_btc_eth_and_frozen_legs_and_never_exceeded_by_multiplier(self):
        virtual = {
            "core_tsmom_1d": {"BTC-USDT-SWAP": D("-4000"), "ETH-USDT-SWAP": D("-3000"), "SOL-USDT-SWAP": D("-1500")},
            "donchian_ens_9": {"SOL-USDT-SWAP": D("-1000"), "XRP-USDT-SWAP": D("-1200")},
            "xsmom_14d_stagger7": {"AVAX-USDT-SWAP": D("-1800"), "DOGE-USDT-SWAP": D("900")},
        }
        capped, breach = apply_alt_short_cap(virtual, D("1000"), scalable=frozenset({"core_tsmom_1d", "donchian_ens_9"}))
        self.assertEqual(capped, ["SOL-USDT-SWAP", "XRP-USDT-SWAP"])
        self.assertEqual(breach, ["AVAX-USDT-SWAP"])  # frozen leg alone exceeds 1000
        self.assertEqual(virtual["core_tsmom_1d"]["BTC-USDT-SWAP"], D("-4000"))
        self.assertEqual(virtual["core_tsmom_1d"]["ETH-USDT-SWAP"], D("-3000"))
        self.assertEqual(virtual["core_tsmom_1d"]["SOL-USDT-SWAP"] + virtual["donchian_ens_9"]["SOL-USDT-SWAP"], D("-1000.00"))
        self.assertEqual(virtual["donchian_ens_9"]["XRP-USDT-SWAP"], D("-1000.00"))
        self.assertEqual(virtual["xsmom_14d_stagger7"]["AVAX-USDT-SWAP"], D("-1800"))
        self.assertEqual(virtual["xsmom_14d_stagger7"]["DOGE-USDT-SWAP"], D("900"))

        # Via build_instance_targets with 3.0x multiplier, altcoin directional shorts remain <= 10%
        store = MarketSeriesStore(data_dir=Path("__nonexistent__"))
        snap = _fresh_real_snapshot(store)
        cfg = LitePortfolioConfig(single_coin_dir_cap_pct=D("50"), max_total_short_pct=D("200"), alt_short_single_coin_cap_pct=D("10"), carry_spot_pct=ZERO)
        inst = _instances(
            cfg,
            core_tsmom_1d={"state": "running", "alloc_pct": "33", "multiplier": "3.0"},
            donchian_ens_9={"state": "running", "alloc_pct": "33", "multiplier": "3.0"},
            xsmom_14d_stagger7={"state": "running", "alloc_pct": "34", "multiplier": "3.0"},
        )
        vt, _, _ = build_instance_targets(cfg, snap, equity_usdt=D("10000"), marks={}, instances=inst)
        alt_syms = {s for sid in ("core_tsmom_1d", "donchian_ens_9", "xsmom_14d_stagger7") for s in vt[sid] if s not in ("BTC-USDT-SWAP", "ETH-USDT-SWAP")}
        for sym in alt_syms:
            net = sum((vt[sid].get(sym, ZERO) for sid in ("core_tsmom_1d", "donchian_ens_9", "xsmom_14d_stagger7")), ZERO)
            self.assertGreaterEqual(net, D("-1000.00"), msg=f"{sym} exceeded alt short cap")

    def test_tail_restriction_detection(self):
        live_spec = InstrumentSpec("SOL-USDT-SWAP", "SWAP", D("1"), D("0.01"), D("0.01"), D("0.01"), state="live", exp_time="")
        ok, reasons = check_instrument_tail_restriction("SOL-USDT-SWAP", live_spec, {"interval_hours": "8", "funding_rate_pct": "-0.01"})
        self.assertFalse(ok)
        self.assertEqual(reasons, [])

        susp_spec = InstrumentSpec("SOL-USDT-SWAP", "SWAP", D("1"), D("0.01"), D("0.01"), D("0.01"), state="suspend", exp_time="1799999999000")
        bad1, r1 = check_instrument_tail_restriction("SOL-USDT-SWAP", susp_spec, None)
        self.assertTrue(bad1)
        self.assertEqual(len(r1), 2)

        bad2, r2 = check_instrument_tail_restriction("SOL-USDT-SWAP", live_spec, {"interval_hours": "4", "funding_rate_pct": "-0.45"})
        self.assertTrue(bad2)
        self.assertTrue(any("funding_interval_shortened" in x for x in r2))
        self.assertTrue(any("extreme_negative_funding" in x for x in r2))

        # BTC/ETH never flagged
        btc_ok, _ = check_instrument_tail_restriction("BTC-USDT-SWAP", susp_spec, {"interval_hours": "1", "funding_rate_pct": "-5.0"})
        self.assertFalse(btc_ok)

    def test_4h_stop_loss_and_dedup_and_carry_exclusion(self):
        cfg = LitePortfolioConfig()
        inst = _instances(
            cfg,
            carry_3_spot_swap={"state": "running", "last_qty": {"LINK-USDT": "10", "LINK-USDT-SWAP": "-10"}},
            xsmom_14d_stagger7={"state": "running", "last_qty": {"SOL-USDT-SWAP": "-5", "BTC-USDT-SWAP": "-0.5"}},
        )
        owned = {"LINK-USDT": D("10"), "LINK-USDT-SWAP": D("-10"), "SOL-USDT-SWAP": D("-5"), "BTC-USDT-SWAP": D("-0.5")}
        alt_shorts = directional_alt_short_qty(inst, owned)
        self.assertEqual(alt_shorts, {"SOL-USDT-SWAP": D("-5")})  # BTC & carry LINK excluded!

        open_dt = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
        bar_after_open_ms = int(datetime(2026, 12, 18, 12, 0, tzinfo=UTC).timestamp() * 1000)  # closes 16:00 > 12:00
        bar_before_open_ms = int(datetime(2026, 12, 18, 8, 0, tzinfo=UTC).timestamp() * 1000)  # closes 12:00 == open

        entries = sync_alt_short_entries(
            None, alt_shorts, avg_prices={"SOL-USDT-SWAP": D("100")}, mark_prices={"SOL-USDT-SWAP": D("100")}, now_utc=open_dt
        )
        # B09: bar closed at/before entry must NEVER trigger stop
        self.assertEqual(
            evaluate_alt_short_4h_stops(alt_shorts, entries, {"SOL-USDT-SWAP": [{"open_time_ms": bar_before_open_ms, "close": "130"}]}, stop_pct=D("15.0")),
            [],
        )
        bars = {"SOL-USDT-SWAP": [{"open_time_ms": bar_after_open_ms, "close": "114.99"}]}
        self.assertEqual(evaluate_alt_short_4h_stops(alt_shorts, entries, bars, stop_pct=D("15.0")), [])

        bars_hit = {"SOL-USDT-SWAP": [{"open_time_ms": bar_after_open_ms, "close": "115.00"}]}
        hits = evaluate_alt_short_4h_stops(alt_shorts, entries, bars_hit, stop_pct=D("15.0"))
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["close_qty"], D("5"))

        entries["SOL-USDT-SWAP"]["last_stopped_bar_ms"] = bar_after_open_ms
        self.assertEqual(evaluate_alt_short_4h_stops(alt_shorts, entries, bars_hit, stop_pct=D("15.0")), [])

        # B10: provisional mark seed is upgraded when trustworthy avg_px arrives (preserving opened_at)
        prov = sync_alt_short_entries(None, alt_shorts, avg_prices={}, mark_prices={"SOL-USDT-SWAP": D("120")}, now_utc=open_dt)
        self.assertTrue(prov["SOL-USDT-SWAP"]["is_provisional"])
        fixed = sync_alt_short_entries(prov, alt_shorts, avg_prices={"SOL-USDT-SWAP": D("100")}, mark_prices={"SOL-USDT-SWAP": D("120")}, now_utc=open_dt + timedelta(minutes=5))
        self.assertEqual(fixed["SOL-USDT-SWAP"]["entry_px"], "100")
        self.assertFalse(fixed["SOL-USDT-SWAP"]["is_provisional"])
        self.assertEqual(fixed["SOL-USDT-SWAP"]["opened_at"], prov["SOL-USDT-SWAP"]["opened_at"])

    def test_build_instance_targets_does_not_flip_sign_via_per_strategy_alt_cap(self):
        # B07: +400 and -600 merge to -200 (well under account cap 1000); must NOT cap -600 at 10% of 3000 first
        cfg = LitePortfolioConfig()
        rec = {"state": "running", "alloc_pct": "30", "multiplier": "2"}
        inst = _instances(cfg, donchian_ens_9=rec, xsmom_14d_stagger7=rec)
        with (
            mock.patch("catos_lite.risk.compute_donchian_ensemble_9", return_value=[TargetAllocation("SOL-USDT-SWAP", D("200"), "TAKER", "donchian_ens_9", "")]),
            mock.patch("catos_lite.risk.compute_xsmom_14d_stagger7", return_value=([TargetAllocation("SOL-USDT-SWAP", D("-300"), "TAKER", "xsmom_14d_stagger7", "")], [])),
        ):
            caps: dict = {}
            vt, _, _ = build_instance_targets(
                cfg, {"daily_bars": {"SOL-USDT-SWAP": [1]}, "daily_closes": {"SOL-USDT-SWAP": [1]}},
                equity_usdt=D("10000"), marks={"SOL-USDT-SWAP": D("100")}, instances=inst, cap_out=caps,
            )
            net = sum((x.get("SOL-USDT-SWAP", ZERO) for x in vt.values()), ZERO)
            self.assertEqual(net, D("-200.00"))
            self.assertEqual(caps["alt_short_cap"]["capped_insts"], [])

    def test_tail_guard_restricted_sticky_timeout_retry_and_gap_unknown_partial_isolation(self):
        # B08 + B09 + B11 end-to-end runtime verification
        now = datetime(2026, 12, 19, 0, 5, tzinfo=UTC)
        bar = latest_closed_4h_boundary_ms(now)  # 2026-12-18 16:00 -> closes 20:00? Actually 20:00 -> closes 00:00
        opened_before = "2026-12-18T12:00:00Z"

        def _make_rt(td: str):
            root = Path(td)
            rt = PortfolioRuntime(project_root=root, work_dir=root / "work", kill_switch_path=root / "ks.jsonl")
            st = rt.demo_store
            st.record_order(OrderResult("seed", "SOL-USDT-SWAP", "sell", "market", D("10"), D("10"), D("100"), ZERO, "FILLED"))
            save_instances(st, _instances(rt.config(), xsmom_14d_stagger7={"state": "running", "last_qty": {"SOL-USDT-SWAP": "-10"}}))
            st.kv_set(
                ALT_SHORT_ENTRIES_KV,
                {"SOL-USDT-SWAP": {"entry_px": "100", "source": "seeded_from_avg_px", "opened_at": opened_before, "qty": "-10", "last_stopped_bar_ms": None}},
            )
            b = mock.Mock()
            b.get_snapshot.return_value = mock.Mock(positions_qty={"SOL-USDT-SWAP": D("-10")}, mark_prices={"SOL-USDT-SWAP": D("100")})
            b.get_raw_positions.return_value = [{"instId": "SOL-USDT-SWAP", "avgPx": "100"}]
            b.load_instruments.return_value = {
                "SOL-USDT-SWAP": InstrumentSpec("SOL-USDT-SWAP", "SWAP", D("1"), D("0.1"), D("0.1"), D("0.01"), state="live", exp_time="")
            }
            b.get_funding_rate_info.return_value = {"interval_hours": "8", "funding_rate_pct": "0.01"}
            b.get_closed_4h_bars.return_value = [{"open_time_ms": bar, "close": "120"}]
            b.place_market.side_effect = lambda **kw: OrderResult(kw["cl_ord_id"], "SOL-USDT-SWAP", "buy", "market", kw["qty"], kw["qty"], D("120"), ZERO, "FILLED")
            rt.connect_demo = lambda: (b, None)
            rt._refresh_after_trade = lambda: None
            return rt, st, b

        # B08: restricted coin keeps being re-checked after flat; funding error retains restriction
        with tempfile.TemporaryDirectory() as td:
            rt, st, b = _make_rt(td)
            b.get_funding_rate_info.side_effect = [
                {"interval_hours": "4", "funding_rate_pct": "0.01"},
                TimeoutError("net"),
                {"interval_hours": "8", "funding_rate_pct": "0.01"},
            ]
            b.get_closed_4h_bars.return_value = []
            r1 = rt.check_tail_guard(now_utc=now)
            self.assertEqual(r1["restricted_insts"], ["SOL-USDT-SWAP"])
            r2 = rt.check_tail_guard(now_utc=now + timedelta(minutes=5))
            self.assertEqual(r2["restricted_insts"], ["SOL-USDT-SWAP"])
            self.assertIn("SOL-USDT-SWAP", r2["stale_insts"])
            r3 = rt.check_tail_guard(now_utc=now + timedelta(minutes=10))
            self.assertEqual(r3["restricted_insts"], [])
            self.assertEqual(b.get_funding_rate_info.call_count, 3)

        # B09: bar TimeoutError keeps all_boundary_ready=False so next tick retries and succeeds
        with tempfile.TemporaryDirectory() as td:
            rt, st, b = _make_rt(td)
            b.get_closed_4h_bars.side_effect = [TimeoutError("slow"), [{"open_time_ms": bar, "close": "120"}]]
            r1 = rt.check_tail_guard(now_utc=now)
            self.assertFalse(r1["all_boundary_ready"])
            self.assertEqual(b.place_market.call_count, 0)
            r2 = rt.check_tail_guard(now_utc=now + timedelta(seconds=30))
            self.assertTrue(r2["all_boundary_ready"])
            self.assertEqual(b.place_market.call_count, 1)

        # B11: gap isolated; UNKNOWN blocks duplicate send on second call; PARTIAL does not mark stopped bar
        with tempfile.TemporaryDirectory() as td:
            rt, st, b = _make_rt(td)
            b.get_snapshot.return_value.positions_qty["SOL-USDT-SWAP"] = D("-4")
            res = rt.check_tail_guard(now_utc=now)
            self.assertEqual(res["actions"], [])
            self.assertEqual(res["isolated_insts"], ["SOL-USDT-SWAP"])
            self.assertEqual(st.get_owned_positions_qty()["SOL-USDT-SWAP"], D("-10"))

        with tempfile.TemporaryDirectory() as td:
            rt, st, b = _make_rt(td)
            b.place_market.side_effect = lambda **kw: OrderResult(kw["cl_ord_id"], "SOL-USDT-SWAP", "buy", "market", kw["qty"], ZERO, ZERO, ZERO, "UNKNOWN")
            r1 = rt.check_tail_guard(now_utc=now)
            r2 = rt.check_tail_guard(now_utc=now + timedelta(seconds=30))
            self.assertTrue(r1["halted"])
            self.assertEqual(b.place_market.call_count, 1)
            self.assertEqual(r2["actions"], [])

        with tempfile.TemporaryDirectory() as td:
            rt, st, b = _make_rt(td)
            b.place_market.side_effect = lambda **kw: OrderResult(kw["cl_ord_id"], "SOL-USDT-SWAP", "buy", "market", kw["qty"], D("4"), D("120"), ZERO, "PARTIAL")
            r1 = rt.check_tail_guard(now_utc=now)
            self.assertFalse(r1["all_boundary_ready"])
            self.assertIsNone(st.kv_get(ALT_SHORT_ENTRIES_KV)["SOL-USDT-SWAP"]["last_stopped_bar_ms"])
            self.assertEqual(st.get_owned_positions_qty()["SOL-USDT-SWAP"], D("-6"))
            # Order resolves to CANCELED (final 4 filled), exchange holds -6 -> next check closes remaining 6
            first_cl = r1["actions"][0]["cl_ord_id"]
            b.get_order.return_value = OrderResult(first_cl, "SOL-USDT-SWAP", "buy", "market", D("10"), D("4"), D("120"), ZERO, "CANCELED")
            b.get_snapshot.return_value.positions_qty["SOL-USDT-SWAP"] = D("-6")
            b.place_market.side_effect = lambda **kw: OrderResult(kw["cl_ord_id"], "SOL-USDT-SWAP", "buy", "market", kw["qty"], kw["qty"], D("120"), ZERO, "FILLED")
            r2 = rt.check_tail_guard(now_utc=now + timedelta(seconds=30))
            self.assertTrue(r2["all_boundary_ready"])
            self.assertEqual(r2["actions"][0]["requested_qty"], "6")
            self.assertEqual(st.get_owned_positions_qty(), {})

    def test_runtime_check_tail_guard_closes_alt_short_reduce_only(self):
        sender = FakeOkxDemoSender(equity_usdt="50000")
        sender.positions_contracts["SOL-USDT-SWAP"] = D("-10")
        with tempfile.TemporaryDirectory() as td:
            work = Path(td) / "work"
            creds = Path(td) / "creds.json"
            creds.write_text('{"api_key":"k1","secret":"s1","passphrase":"p1"}', encoding="utf-8")
            rt = PortfolioRuntime(
                project_root=Path(td),
                work_dir=work,
                kill_switch_path=Path(td) / "ks.jsonl",
                demo_credentials_path=creds,
                demo_sender=sender,
            )
            store = rt.demo_store
            cfg = rt.config()
            store.record_order(OrderResult("seed1", "SOL-USDT-SWAP", "sell", "market", D("10"), D("10"), D("100"), ZERO, "FILLED"))
            inst = _instances(cfg, xsmom_14d_stagger7={"state": "running", "last_qty": {"SOL-USDT-SWAP": "-10"}})
            save_instances(store, inst)
            store.kv_set(
                ALT_SHORT_ENTRIES_KV,
                {"SOL-USDT-SWAP": {"entry_px": "100", "source": "seeded_from_avg_px", "opened_at": "2026-12-18T12:00:00Z", "qty": "-10", "last_stopped_bar_ms": None}},
            )
            now_tg = datetime(2026, 12, 19, 0, 5, tzinfo=UTC)
            bar_tg = latest_closed_4h_boundary_ms(now_tg)
            with (
                mock.patch.object(OkxDemoBroker, "get_funding_rate_info", return_value={"interval_hours": "8", "funding_rate_pct": "0.01"}),
                mock.patch.object(OkxDemoBroker, "get_closed_4h_bars", return_value=[{"open_time_ms": bar_tg, "close": "120"}]),
            ):
                res = rt.check_tail_guard(now_utc=now_tg)
            self.assertTrue(res["ok"])
            self.assertEqual(len(res["actions"]), 1)
            self.assertEqual(res["actions"][0]["inst_id"], "SOL-USDT-SWAP")
            self.assertEqual(res["actions"][0]["state"], "FILLED")
            self.assertEqual(store.get_owned_positions_qty(), {})
            self.assertEqual(load_instances(store, cfg)["xsmom_14d_stagger7"]["last_qty"], {})
            self.assertEqual(store.kv_get(TAIL_GUARD_STATUS_KV)["last_actions"][0]["inst_id"], "SOL-USDT-SWAP")

    def test_rebalance_live_checks_candidate_alt_short_and_write_account_persists_daily_history(self):
        # B08 live candidate check before opening a new altcoin short (fail-closed on 4h funding interval)
        snap = _fresh_real_snapshot(MarketSeriesStore(data_dir=Path("__nonexistent__")))
        cfg = LitePortfolioConfig(carry_spot_pct=ZERO, max_total_short_pct=D("35"), single_coin_dir_cap_pct=D("50"))
        with tempfile.TemporaryDirectory() as td, mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
            sender = FakeOkxDemoSender(equity_usdt="60000")
            broker = OkxDemoBroker(DemoCredentials("k", "s", "p"), sender=sender, post_only_wait_s=0.0)
            store = DemoExecutionStore(Path(td))
            with mock.patch.object(
                OkxDemoBroker, "get_funding_rate_info", return_value={"interval_hours": "4", "funding_rate_pct": "0.01"}
            ) as m_fund:
                res = execute_demo_rebalance(
                    broker, store, config=cfg, market_snap=snap,
                    virtual_targets_builder=lambda _e, _m: (
                        {"xsmom_14d_stagger7": {"SOL-USDT-SWAP": D("-3000")}},
                        {"SOL-USDT-SWAP": "TAKER"},
                        [],
                        {},
                    ),
                )
            self.assertGreaterEqual(m_fund.call_count, 1)
            self.assertEqual(sender.positions_contracts, {})
            self.assertIn("SOL-USDT-SWAP:short_cap_blocked_increase", res["skipped"])
            self.assertIn("SOL-USDT-SWAP", store.kv_get(TAIL_GUARD_STATUS_KV)["restricted_insts"])

        # B03: PortfolioRuntime._write_account persists DAILY_EQUITY_KV atomically
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rt = PortfolioRuntime(project_root=root, work_dir=root / "work", kill_switch_path=root / "ks.jsonl")
            st = rt.demo_store
            rev0 = st.account_rev()
            with rt.exec_section("test_write", wait=5.0):
                rt._write_account(st, {"equity_usdt": "50000", "marks": {}, "positions": []}, rev0)
            daily = st.kv_get(DAILY_EQUITY_KV)
            self.assertEqual(len(daily), 1)
            self.assertEqual(daily[0][1], "50000")

    def test_r2_f01_to_f10_regressions(self):
        cfg = LitePortfolioConfig()
        s, w, a = "BTC-USDT", "BTC-USDT-SWAP", "SOL-USDT-SWAP"
        sid = "xsmom_14d_stagger7"
        carry = "carry_3_spot_swap"

        # F01: overlap shrink where SWAP is buffered must NOT sell SPOT alone
        b1 = _OverlapStubBroker(positions={s: D("0.04"), w: D("-0.14")}, marks={s: D("50000"), w: D("50000")}, spot_fill_ratio=D("1"))
        ts1 = [
            TargetAllocation(w, D("-5000"), "TAKER", "directional_3core"),
            TargetAllocation(s, D("1500"), "MAKER_CHASE", carry),
            TargetAllocation(w, D("-1500"), "MAKER_CHASE", carry),
        ]
        r1 = reconcile_targets(b1, ts1, config=ReconcileConfig(run_key="f01", buffer_pct=D("0.12"), min_trade_usdt=D("5")), risk_state=RiskState("2026-12-19", D("50000")))
        self.assertEqual(b1.placed, [])
        self.assertIn("BTC-USDT:hedge_spot_sell_blocked_would_add_short", r1.skipped)

        # F02: pure paired carry close under red latch where SWAP buyback REJECTED must NOT sell SPOT
        b2 = _OverlapStubBroker(positions={s: D("0.04"), w: D("-0.04")}, marks={s: D("50000"), w: D("50000")}, spot_fill_ratio=D("1"))
        b2.place_post_only = lambda **k: OrderResult(k["cl_ord_id"], k["inst_id"], k["side"], "post_only", k["qty"], ZERO, D("50000"), ZERO, "REJECTED") if k["inst_id"] == w else _OverlapStubBroker.place_post_only(b2, **k)
        b2.place_market = lambda **k: OrderResult(k["cl_ord_id"], k["inst_id"], k["side"], "market", k["qty"], ZERO, D("50000"), ZERO, "REJECTED") if k["inst_id"] == w else _OverlapStubBroker.place_market(b2, **k)
        ts2 = [TargetAllocation(s, D("1000"), "MAKER_CHASE", carry), TargetAllocation(w, D("-1000"), "MAKER_CHASE", carry)]
        r2 = reconcile_targets(b2, ts2, config=ReconcileConfig(run_key="f02", buffer_pct=D("0.12"), min_trade_usdt=D("5")), risk_state=RiskState("2026-12-19", D("50000"), soft_latched=True))
        self.assertIn("BTC-USDT:carry_close_swap_unfilled_blocked_spot_sell", r2.skipped)
        self.assertEqual([o for o in r2.executed_orders if o.inst_id == s], [])

        # F03: green-light transfer after SWAP buyback fills must sell full 0.04 SPOT
        b3 = _OverlapStubBroker(positions={s: D("0.04"), w: D("-0.04")}, marks={s: D("50000"), w: D("50000")}, spot_fill_ratio=D("1"))
        r3 = reconcile_targets(b3, [TargetAllocation(w, D("-1000"), "TAKER", "directional_3core")], config=ReconcileConfig(run_key="f03", buffer_pct=D("0.12"), min_trade_usdt=D("5")), risk_state=RiskState("2026-12-19", D("50000")))
        net3 = D("0.04") + D("-0.04") + sum(o.filled_qty * (1 if o.side == "buy" else -1) for o in r3.executed_orders)
        self.assertEqual(net3, D("-0.02"))
        self.assertEqual(r3.skipped, [])

        # F04: refresh_account compares exact unrounded equity (8600.499 -> 13.99501% > 13.995% -> red)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rt = PortfolioRuntime(project_root=root, work_dir=root / "work", kill_switch_path=root / "ks.jsonl")
            sender = FakeOkxDemoSender(equity_usdt="8600.499")
            br = OkxDemoBroker(DemoCredentials("k", "s", "p"), sender=sender, post_only_wait_s=0.0)
            rt.connect_demo = lambda: (br, None)
            rt.demo_store.kv_set(HEALTH_MONITOR_KV, {"hwm_equity_exact": "10000", "baseline_mdd_pct": "9.33"})
            v = rt.refresh_account()
            self.assertEqual(v["equity_usdt"], "8600.50")
            self.assertEqual(rt.demo_store.kv_get(HEALTH_MONITOR_KV)["tier"], "red")

        # F05: late equity drop between pre-check and reconcile_targets MUST latch red and block new BTC short
        snap = _fresh_real_snapshot(MarketSeriesStore(data_dir=Path("__nonexistent__")))
        cfg_r = LitePortfolioConfig(carry_spot_pct=ZERO, max_total_short_pct=D("35"), single_coin_dir_cap_pct=D("50"))
        with tempfile.TemporaryDirectory() as td, mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
            sender = FakeOkxDemoSender(equity_usdt="61000")
            br = OkxDemoBroker(DemoCredentials("k", "s", "p"), sender=sender, post_only_wait_s=0.0)
            st = DemoExecutionStore(Path(td))
            st.kv_set(HEALTH_MONITOR_KV, compute_health_status([], current_equity=D("61000"), existing_state={"hwm_equity": "70000"}, multiplier=D("1")))

            def _builder(_eq, _marks):
                sender.equity_usdt = "60000"
                return ({"xsmom_14d_stagger7": {w: D("-5000")}}, {w: "TAKER"}, [], {"no_buffer_insts": {w}, "short_cap": {"cap_usdt": "21000"}})

            res5 = execute_demo_rebalance(br, st, config=cfg_r, market_snap=snap, virtual_targets_builder=_builder)
            self.assertTrue(res5["health_red_latched"])
            self.assertTrue(st.kv_get(HEALTH_MONITOR_KV)["red_latched"])
            self.assertEqual(sender.positions_contracts, {})

        # F06/F07/F09: missing spec state keeps restriction; missing current 4H bar waits; full reconcile persists shares
        now = datetime(2026, 12, 19, 0, 5, tzinfo=UTC)
        bar = latest_closed_4h_boundary_ms(now)

        def _rt(td: str):
            root = Path(td)
            rt = PortfolioRuntime(project_root=root, work_dir=root / "work", kill_switch_path=root / "ks.jsonl")
            st = rt.demo_store
            st.record_order(OrderResult("seed", a, "sell", "market", D("10"), D("10"), D("100"), ZERO, "FILLED"))
            save_instances(st, _instances(cfg, **{sid: {"state": "running", "last_qty": {a: "-10"}}}))
            st.kv_set(ALT_SHORT_ENTRIES_KV, {a: {"entry_px": "100", "source": "seeded_from_avg_px", "opened_at": "2026-12-18T12:00:00Z", "qty": "-10"}})
            b = mock.Mock()
            b.get_snapshot.return_value = mock.Mock(positions_qty={a: D("-10")}, mark_prices={a: D("100")})
            b.get_raw_positions.return_value = [{"instId": a, "avgPx": "100"}]
            b.load_instruments.return_value = {a: InstrumentSpec(a, "SWAP", D("1"), D("0.1"), D("0.1"), D("0.01"), state="live", exp_time="")}
            b.get_funding_rate_info.return_value = {"interval_hours": "8", "funding_rate_pct": "0.01"}
            b.get_closed_4h_bars.return_value = [{"open_time_ms": bar, "close": "120"}]
            b.place_market.side_effect = lambda **kw: OrderResult(kw["cl_ord_id"], a, "buy", "market", kw["qty"], kw["qty"], D("120"), ZERO, "FILLED")
            rt.connect_demo = lambda: (b, None)
            rt._refresh_after_trade = lambda: None
            return rt, st, b

        with tempfile.TemporaryDirectory() as td:
            rt, st, b = _rt(td)
            st.kv_set(TAIL_GUARD_STATUS_KV, {"restricted_reasons": {a: ["instrument_state:suspend"]}, "restricted_insts": [a]})
            b.get_closed_4h_bars.return_value = [{"open_time_ms": bar, "close": "100"}]
            px_dummy = mock.Mock(_specs={}, _request=lambda *args, **kw: [{
                "instId": a, "ctVal": "1", "lotSz": "0.1", "minSz": "0.1", "tickSz": "0.01",
                "instType": "SWAP", "ctMult": "1", "ctValCcy": a.split("-")[0], "ctType": "linear", "settleCcy": "USDT",
            }])
            b.load_instruments.return_value = OkxDemoBroker.load_instruments(px_dummy, [a])
            r6 = rt.check_tail_guard(now_utc=now)
            self.assertEqual(r6["restricted_insts"], [a])
            self.assertEqual(r6["stale_insts"], [a])

        with tempfile.TemporaryDirectory() as td:
            rt, st, b = _rt(td)
            b.get_closed_4h_bars.return_value = [{"open_time_ms": bar - 14400000, "close": "120"}]
            r7 = rt.check_tail_guard(now_utc=now)
            self.assertEqual(r7["inst_states"][a], "waiting_data")
            self.assertFalse(r7["all_boundary_ready"])
            self.assertEqual(r7["actions"], [])

        with tempfile.TemporaryDirectory() as td:
            rt, st, b = _rt(td)
            b.place_market.side_effect = lambda **kw: OrderResult(kw["cl_ord_id"], a, "buy", "market", D("10"), D("4"), D("120"), ZERO, "PARTIAL")
            cid = rt.check_tail_guard(now_utc=now)["actions"][0]["cl_ord_id"]
            b.get_order.return_value = OrderResult(cid, a, "buy", "market", D("10"), D("10"), D("120"), ZERO, "FILLED")
            b.get_snapshot.return_value.positions_qty[a] = ZERO
            r9 = rt.check_tail_guard(now_utc=now + timedelta(seconds=30))
            self.assertTrue(r9["all_boundary_ready"])
            self.assertEqual(st.get_owned_positions_qty(), {})
            self.assertEqual(load_instances(st, cfg)[sid]["last_qty"], {})
            self.assertFalse(bool(st.kv_get(ALT_SHORT_ENTRIES_KV).get(a, {}).get("pending_cl_ord_id")))

        # F08: quantity add while avg_px missing marks provisional and upgrades on next valid avg_px
        ent = sync_alt_short_entries(None, {a: D("-10")}, avg_prices={a: D("100")}, mark_prices={a: D("120")}, now_utc=now - timedelta(hours=3))
        ent = sync_alt_short_entries(ent, {a: D("-20")}, avg_prices={}, mark_prices={a: D("120")}, now_utc=now - timedelta(hours=2))
        self.assertTrue(ent[a]["degraded"])
        ent = sync_alt_short_entries(ent, {a: D("-20")}, avg_prices={a: D("90")}, mark_prices={a: D("120")}, now_utc=now - timedelta(hours=1))
        self.assertEqual(ent[a]["entry_px"], "90")
        self.assertFalse(ent[a]["degraded"])
        self.assertEqual(len(evaluate_alt_short_4h_stops({a: D("-20")}, ent, {a: [{"open_time_ms": bar, "close": "105"}]}, expected_boundary_ms=bar)), 1)

        # F10: 999.9/1000 PARTIAL MUST stay error (no 99.99% false pass)
        with tempfile.TemporaryDirectory() as td, mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
            sender = FakeOkxDemoSender(equity_usdt="500000")
            br = OkxDemoBroker(DemoCredentials("k", "s", "p"), sender=sender, post_only_wait_s=0.0)
            st = DemoExecutionStore(Path(td))
            sender.positions_contracts[a] = D("-1000")
            st.record_order(OrderResult("seed", a, "sell", "market", D("1000"), D("1000"), D("200"), ZERO, "FILLED"))
            br.place_market = lambda **k: OrderResult(k["cl_ord_id"], a, "buy", "market", k["qty"], D("999.9"), D("200"), ZERO, "PARTIAL")
            res10 = execute_demo_rebalance(
                br, st, config=cfg_r, market_snap=snap,
                virtual_targets_builder=lambda eq, _m: ({sid: {w: D("-5000")}}, {w: "TAKER"}, [], {"no_buffer_insts": {w}, "short_cap": {"cap_usdt": str(eq * D("0.35"))}}),
            )
            self.assertTrue(res10["short_cap_breach_unavoidable"])
            events10 = st.get_history(limit=10)["events"]
            self.assertTrue(any(e["level"] == "error" for e in events10))
            self.assertFalse(any(e["level"] == "info" and "已壓回" in e["title"] for e in events10))

    def test_r3_g01_g02_g03_regressions(self):
        cfg = LitePortfolioConfig()
        w, a = "BTC-USDT-SWAP", "SOL-USDT-SWAP"
        sid = "xsmom_14d_stagger7"
        now = datetime(2026, 12, 19, 0, 5, tzinfo=UTC)
        bar = latest_closed_4h_boundary_ms(now)

        # G01: snapshot timeout right after reconcile_unresolved_demo_orders fills MUST persist shares
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rt = PortfolioRuntime(project_root=root, work_dir=root / "work", kill_switch_path=root / "ks.jsonl")
            st = rt.demo_store
            st.record_order(OrderResult("seed", a, "sell", "market", D("10"), D("10"), D("100"), ZERO, "FILLED"))
            save_instances(st, _instances(cfg, **{sid: {"state": "running", "last_qty": {a: "-10"}}}))
            st.kv_set(ALT_SHORT_ENTRIES_KV, {a: {"entry_px": "100", "source": "seeded_from_avg_px", "opened_at": "2026-12-18T12:00:00Z", "qty": "-10"}})
            b = mock.Mock()
            b.get_snapshot.return_value = mock.Mock(positions_qty={a: D("-10")}, mark_prices={a: D("100")})
            b.get_raw_positions.return_value = [{"instId": a, "avgPx": "100"}]
            b.load_instruments.return_value = {a: InstrumentSpec(a, "SWAP", D("1"), D("0.1"), D("0.1"), D("0.01"), state="live", exp_time="")}
            b.get_funding_rate_info.return_value = {"interval_hours": "8", "funding_rate_pct": "0.01"}
            b.get_closed_4h_bars.return_value = [{"open_time_ms": bar, "close": "120"}]
            b.place_market.side_effect = lambda **kw: OrderResult(kw["cl_ord_id"], a, "buy", "market", D("10"), D("4"), D("120"), ZERO, "PARTIAL")
            rt.connect_demo = lambda: (b, None)
            rt._refresh_after_trade = lambda: None
            cid = rt.check_tail_guard(now_utc=now)["actions"][0]["cl_ord_id"]
            b.get_order.return_value = OrderResult(cid, a, "buy", "market", D("10"), D("10"), D("120"), ZERO, "FILLED")
            b.get_snapshot.return_value.positions_qty[a] = ZERO
            b.get_snapshot.side_effect = TimeoutError("snapshot")
            with self.assertRaises(TimeoutError):
                rt.check_tail_guard(now_utc=now + timedelta(seconds=30))
            b.get_snapshot.side_effect = None
            r = rt.check_tail_guard(now_utc=now + timedelta(seconds=60))
            self.assertTrue(r["all_boundary_ready"])
            self.assertEqual(st.get_owned_positions_qty(), {})
            self.assertEqual(load_instances(st, cfg)[sid]["last_qty"], {})
            self.assertEqual(st.kv_get(ALT_SHORT_ENTRIES_KV), {})

        # G02: health-clear API reads equity_usdt_exact (8600.499) so HWM re-anchors and next refresh stays green
        with tempfile.TemporaryDirectory() as td:
            app = create_lite_app(
                work_dir=Path(td) / "work",
                dist_dir=Path(td) / "dist",
                external_kill_switch_path=Path(td) / "ks",
                demo_sender=FakeOkxDemoSender(equity_usdt="8600.499"),
            )
            rt = app.state.portfolio_runtime
            br = OkxDemoBroker(DemoCredentials("k", "s", "p"), sender=FakeOkxDemoSender(equity_usdt="8600.499"), post_only_wait_s=0.0)
            rt.connect_demo = lambda: (br, None)
            st = app.state.demo_store
            st.kv_set(HEALTH_MONITOR_KV, {"hwm_equity_exact": "10000", "baseline_mdd_pct": "9.33"})
            v1 = rt.refresh_account()
            self.assertEqual(v1["equity_usdt"], "8600.50")
            self.assertEqual(v1["health_monitor"]["tier"], "red")
            resp = TestClient(app).post("/api/portfolio/demo/health-clear", json={"confirm_text": CLEAR_CONFIRM_TEXT, "reason": "test"})
            self.assertEqual(resp.status_code, 200)
            hm = st.kv_get(HEALTH_MONITOR_KV)
            self.assertTrue(hm["clear_history"][-1]["reanchored_hwm"])
            self.assertEqual(hm["hwm_equity_exact"], "8600.499")
            self.assertEqual(rt.refresh_account()["health_monitor"]["tier"], "green")

        # G03: sub-lot price drift (200 -> 200.10) with full legal quantized fill (120 vs 120.00249875) MUST pass as info
        snap = _fresh_real_snapshot(MarketSeriesStore(data_dir=Path("__nonexistent__")))
        cfg_r = LitePortfolioConfig(carry_spot_pct=ZERO, max_total_short_pct=D("35"), single_coin_dir_cap_pct=D("50"))
        with tempfile.TemporaryDirectory() as td, mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
            sender = FakeOkxDemoSender(equity_usdt="60000")
            br = OkxDemoBroker(DemoCredentials("k", "s", "p"), sender=sender, post_only_wait_s=0.0)
            st = DemoExecutionStore(Path(td))
            sender.positions_contracts[a] = D("-125")
            st.record_order(OrderResult("seed", a, "sell", "market", D("125"), D("125"), D("200"), ZERO, "FILLED"))
            br.place_post_only = lambda **k: OrderResult(k["cl_ord_id"], a, "buy", "post_only", k["qty"], ZERO, ZERO, ZERO, "CANCELED")
            orig_snap = br.get_snapshot
            moved: list[bool] = []

            def _drifted_snap():
                vw = orig_snap()
                if moved:
                    vw.mark_prices[a] = D("200.10")
                return vw

            br.get_snapshot = _drifted_snap

            def _b(eq, _m):
                moved.append(True)
                return ({sid: {w: D("-5000"), a: D("-1000")}}, {w: "TAKER", a: "MAKER_CHASE"}, [], {"no_buffer_insts": {w}, "short_cap": {"cap_usdt": str(eq * D("0.35"))}})

            res_g3 = execute_demo_rebalance(br, st, config=cfg_r, market_snap=snap, virtual_targets_builder=_b)
            self.assertFalse(res_g3["short_cap_breach_unavoidable"])
            events_g3 = st.get_history(limit=10)["events"]
            self.assertFalse(any(e["level"] == "error" for e in events_g3))
            self.assertTrue(any(e["level"] == "info" and "已壓回" in e["title"] for e in events_g3))


class Id51ShortCapLogLevelTests(unittest.TestCase):
    def test_blocked_new_short_after_cap_restored_logs_info_not_error(self):
        sender = FakeOkxDemoSender(equity_usdt="60000")
        store_m = MarketSeriesStore(data_dir=Path("__nonexistent__"))
        snap = _fresh_real_snapshot(store_m)
        cfg = LitePortfolioConfig(carry_spot_pct=ZERO, max_total_short_pct=D("35"), single_coin_dir_cap_pct=D("50"))
        with tempfile.TemporaryDirectory() as td, mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
            broker = OkxDemoBroker(DemoCredentials("k", "s", "p"), sender=sender, post_only_wait_s=0.0)
            # SOL mark in FakeOkxDemoSender tickers is 200; 125 contracts (ctVal=1) -> 25000 U short > 21000 cap (35% of 60000)
            sol_px = broker.get_bbo("SOL-USDT-SWAP").mid
            btc_px = broker.get_bbo("BTC-USDT-SWAP").mid
            sol_qty = (D("25000") / sol_px).quantize(D("1"))
            sender.positions_contracts["SOL-USDT-SWAP"] = -sol_qty
            dstore2 = DemoExecutionStore(Path(td) / "sub2")
            dstore2.record_order(OrderResult("s1", "SOL-USDT-SWAP", "sell", "market", sol_qty, sol_qty, sol_px, ZERO, "FILLED"))

            def _builder(_eq, _marks):
                # SOL reduces to 0, BTC wants to add -5000 (blocked by held_over_cap!)
                return (
                    {"core_tsmom_1d": {"BTC-USDT-SWAP": D("-5000")}},
                    {"BTC-USDT-SWAP": "TAKER"},
                    [],
                    {"no_buffer_insts": {"BTC-USDT-SWAP"}, "short_cap": {"cap_usdt": "21000"}},
                )

            res = execute_demo_rebalance(
                broker, dstore2, config=cfg, market_snap=snap, virtual_targets_builder=_builder
            )
            self.assertFalse(res["short_cap_breach_unavoidable"])
            events = dstore2.get_history(limit=20)["events"]
            self.assertFalse(any(e["level"] == "error" and "無法完全壓回" in e["title"] for e in events))
            self.assertTrue(any(e["level"] == "info" and "已壓回" in e["title"] for e in events))
            self.assertGreater(btc_px, ZERO)

    def test_rejected_reduce_and_single_coin_alt_over_cap_stay_error(self):
        # B12: SOL reduce REJECTED leaves SOL 8000 > alt cap 6000 even when total short <= 21000 -> MUST log error
        snap = _fresh_real_snapshot(MarketSeriesStore(data_dir=Path("__nonexistent__")))
        cfg = LitePortfolioConfig(carry_spot_pct=ZERO, max_total_short_pct=D("35"), single_coin_dir_cap_pct=D("50"))
        for case in ("total_plus_alt", "alt_only"):
            with tempfile.TemporaryDirectory() as td, mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
                sender = FakeOkxDemoSender(equity_usdt="60000")
                broker = OkxDemoBroker(DemoCredentials("k", "s", "p"), sender=sender, post_only_wait_s=0.0)
                store = DemoExecutionStore(Path(td))
                syms = [("SOL-USDT-SWAP", 40), ("ETH-USDT-SWAP", 50)] if case == "total_plus_alt" else [("SOL-USDT-SWAP", 40)]
                for sym, q in syms:
                    sender.positions_contracts[sym] = -D(q)
                    qty = D(q) * broker.get_spec(sym).ct_val
                    store.record_order(OrderResult(sym, sym, "sell", "market", qty, qty, broker.get_bbo(sym).mid, ZERO, "FILLED"))
                orig_mkt = broker.place_market
                broker.place_market = lambda **k: (
                    OrderResult(k["cl_ord_id"], "SOL-USDT-SWAP", "buy", "market", k["qty"], ZERO, ZERO, ZERO, "REJECTED")
                    if k["inst_id"] == "SOL-USDT-SWAP"
                    else orig_mkt(**k)
                )
                res = execute_demo_rebalance(
                    broker, store, config=cfg, market_snap=snap,
                    virtual_targets_builder=lambda _e, _m: (
                        {"xsmom_14d_stagger7": {"BTC-USDT-SWAP": D("-5000")}},
                        {"BTC-USDT-SWAP": "TAKER"},
                        [],
                        {"no_buffer_insts": {"BTC-USDT-SWAP"}, "short_cap": {"cap_usdt": "21000"}},
                    ),
                )
                self.assertTrue(res["short_cap_breach_unavoidable"])
                events = store.get_history(limit=20)["events"]
                self.assertTrue(any(e["level"] == "error" for e in events), msg=f"case={case} missing error")
                self.assertFalse(any(e["level"] == "info" and "已壓回" in e["title"] for e in events), msg=f"case={case} bogus info")


if __name__ == "__main__":
    unittest.main()
