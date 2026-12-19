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
    HEALTH_MONITOR_KV,
    clear_health_red_latch,
    compute_health_status,
    estimate_baseline_mdd_pct,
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

        entries = sync_alt_short_entries(None, alt_shorts, avg_prices={"SOL-USDT-SWAP": D("100")}, mark_prices={"SOL-USDT-SWAP": D("100")})
        bars = {"SOL-USDT-SWAP": [{"open_time_ms": 1797600000000, "close": "114.99"}]}
        self.assertEqual(evaluate_alt_short_4h_stops(alt_shorts, entries, bars, stop_pct=D("15.0")), [])

        bars_hit = {"SOL-USDT-SWAP": [{"open_time_ms": 1797600000000, "close": "115.00"}]}
        hits = evaluate_alt_short_4h_stops(alt_shorts, entries, bars_hit, stop_pct=D("15.0"))
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["close_qty"], D("5"))

        entries["SOL-USDT-SWAP"]["last_stopped_bar_ms"] = 1797600000000
        self.assertEqual(evaluate_alt_short_4h_stops(alt_shorts, entries, bars_hit, stop_pct=D("15.0")), [])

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
                {"SOL-USDT-SWAP": {"entry_px": "100", "source": "seeded_from_avg_px", "qty": "-10", "last_stopped_bar_ms": None}},
            )
            with (
                mock.patch.object(OkxDemoBroker, "get_funding_rate_info", return_value={"interval_hours": "8", "funding_rate_pct": "0.01"}),
                mock.patch.object(OkxDemoBroker, "get_closed_4h_bars", return_value=[{"open_time_ms": 1797600000000, "close": "120"}]),
            ):
                res = rt.check_tail_guard()
            self.assertTrue(res["ok"])
            self.assertEqual(len(res["actions"]), 1)
            self.assertEqual(res["actions"][0]["inst_id"], "SOL-USDT-SWAP")
            self.assertEqual(res["actions"][0]["state"], "FILLED")
            self.assertEqual(store.get_owned_positions_qty(), {})
            self.assertEqual(load_instances(store, cfg)["xsmom_14d_stagger7"]["last_qty"], {})
            self.assertEqual(store.kv_get(TAIL_GUARD_STATUS_KV)["last_actions"][0]["inst_id"], "SOL-USDT-SWAP")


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


if __name__ == "__main__":
    unittest.main()
