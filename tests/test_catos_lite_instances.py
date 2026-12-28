"""Independent strategy instances on the OKX Demo portfolio + daily auto-rebalance scheduler (2026-12-03)."""

from __future__ import annotations

from tests.legacy_exchange import setUpModule  # noqa: F401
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
    SCHEDULER_KV,
    PortfolioScheduler,
    _blank_instance,
    accrue_marks,
    build_instance_targets,
    flattening_instruments,
    frozen_targets,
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


class RecordRunShareTests(unittest.TestCase):
    """Shares keep summing to what the account holds when a run trades nothing (2026-12-04 production walk)."""

    PX = D("100000")

    def _inst(self, **states: dict) -> dict[str, dict]:
        return _instances(LitePortfolioConfig(carry_spot_pct=ZERO), **states)

    def _vt(self, **legs: dict[str, str]) -> dict:
        return {sid: {inst: str(D(q) * self.PX) for inst, q in m.items()} for sid, m in legs.items()}

    def test_untraded_instrument_keeps_running_shares_on_equity_drift(self):
        inst = self._inst(
            core_tsmom_1d={"state": "running", "last_qty": {"BTC-USDT-SWAP": "-0.1618153232"}},
            xsmom_14d_stagger7={"state": "running", "last_qty": {"BTC-USDT-SWAP": "-0.1007069120", "AVAX-USDT-SWAP": "500.9871314546"}},
        )
        # equity moved ~0.56%: every running target drifts by the same ratio, nothing trades
        r = D("0.99443")
        vt = self._vt(
            core_tsmom_1d={"BTC-USDT-SWAP": str(D("-0.1618153232") * r)},
            xsmom_14d_stagger7={"BTC-USDT-SWAP": str(D("-0.1007069120") * r), "AVAX-USDT-SWAP": str(D("500.9871314546") * r)},
        )
        record_run(inst, {"ok": True, "strategy_virtual_targets": vt, "executed_orders": []}, {"BTC-USDT-SWAP": self.PX, "AVAX-USDT-SWAP": self.PX}, trigger="resume")
        self.assertLess(abs(D(inst["core_tsmom_1d"]["last_qty"]["BTC-USDT-SWAP"]) - D("-0.1618153232")), D("1e-9"))
        self.assertLess(abs(D(inst["xsmom_14d_stagger7"]["last_qty"]["BTC-USDT-SWAP"]) - D("-0.1007069120")), D("1e-9"))
        self.assertLess(abs(D(inst["xsmom_14d_stagger7"]["last_qty"]["AVAX-USDT-SWAP"]) - D("500.9871314546")), D("1e-8"))

    def test_traded_instrument_takes_the_new_targets(self):
        inst = self._inst(core_tsmom_1d={"state": "running", "last_qty": {"BTC-USDT-SWAP": "-0.16"}})
        vt = self._vt(core_tsmom_1d={"BTC-USDT-SWAP": "-0.20"})
        executed = [{"inst_id": "BTC-USDT-SWAP", "filled_qty": "0.04", "state": "FILLED"}]
        record_run(inst, {"ok": True, "strategy_virtual_targets": vt, "executed_orders": executed}, {"BTC-USDT-SWAP": self.PX}, trigger="daily")
        self.assertEqual(D(inst["core_tsmom_1d"]["last_qty"]["BTC-USDT-SWAP"]), D("-0.2"))

    def test_unknown_order_counts_as_traded(self):
        inst = self._inst(core_tsmom_1d={"state": "running", "last_qty": {"BTC-USDT-SWAP": "-0.16"}})
        vt = self._vt(core_tsmom_1d={"BTC-USDT-SWAP": "-0.20"})
        executed = [{"inst_id": "BTC-USDT-SWAP", "filled_qty": "0", "state": "UNKNOWN"}]
        record_run(inst, {"ok": True, "strategy_virtual_targets": vt, "executed_orders": executed}, {"BTC-USDT-SWAP": self.PX}, trigger="daily")
        self.assertEqual(D(inst["core_tsmom_1d"]["last_qty"]["BTC-USDT-SWAP"]), D("-0.2"))

    def test_frozen_share_never_scaled_and_untraded_new_starter_owns_nothing(self):
        inst = self._inst(
            core_tsmom_1d={"state": "running", "last_qty": {}},  # just started, owns nothing yet
            donchian_ens_9={"state": "paused", "last_qty": {"BTC-USDT-SWAP": "0.05"}},
            xsmom_14d_stagger7={"state": "running", "last_qty": {"BTC-USDT-SWAP": "-0.10"}},
        )
        vt = self._vt(
            core_tsmom_1d={"BTC-USDT-SWAP": "-0.00002"},  # below one lot: nothing trades
            donchian_ens_9={"BTC-USDT-SWAP": "0.05"},
            xsmom_14d_stagger7={"BTC-USDT-SWAP": "-0.10"},
        )
        record_run(inst, {"ok": True, "strategy_virtual_targets": vt, "executed_orders": []}, {"BTC-USDT-SWAP": self.PX}, trigger="start")
        self.assertEqual(D(inst["donchian_ens_9"]["last_qty"]["BTC-USDT-SWAP"]), D("0.05"))
        running_sum = D(inst["core_tsmom_1d"]["last_qty"].get("BTC-USDT-SWAP", "0")) + D(inst["xsmom_14d_stagger7"]["last_qty"]["BTC-USDT-SWAP"])
        self.assertLess(abs(running_sum - D("-0.10")), D("1e-9"), "running shares still add up to what they held")
        # the new starter's sub-lot order never traded, so the residual goes back to it, not to xsmom
        self.assertEqual(D(inst["xsmom_14d_stagger7"]["last_qty"]["BTC-USDT-SWAP"]), D("-0.10"))

    def test_owned_qty_heals_an_earlier_drift(self):
        # the 12-04 production state: shares had drifted to -0.2610634 while the engine owned -0.2625
        inst = self._inst(
            core_tsmom_1d={"state": "running", "last_qty": {"BTC-USDT-SWAP": "-0.1609148230"}},
            donchian_ens_9={"state": "paused", "last_qty": {"BTC-USDT-SWAP": "0.0100000000"}},
            xsmom_14d_stagger7={"state": "running", "last_qty": {"BTC-USDT-SWAP": "-0.1001465581"}},
        )
        vt = self._vt(
            core_tsmom_1d={"BTC-USDT-SWAP": "-0.1609148230"},
            donchian_ens_9={"BTC-USDT-SWAP": "0.0100000000"},
            xsmom_14d_stagger7={"BTC-USDT-SWAP": "-0.1001465581"},
        )
        owned = {"BTC-USDT-SWAP": D("-0.2525")}  # -0.2625 running + 0.01 frozen
        record_run(inst, {"ok": True, "strategy_virtual_targets": vt, "executed_orders": []}, {"BTC-USDT-SWAP": self.PX}, trigger="daily", owned_qty=owned)
        self.assertEqual(D(inst["donchian_ens_9"]["last_qty"]["BTC-USDT-SWAP"]), D("0.01"))
        total = sum(D(inst[s]["last_qty"]["BTC-USDT-SWAP"]) for s in ("core_tsmom_1d", "donchian_ens_9", "xsmom_14d_stagger7"))
        self.assertLess(abs(total - D("-0.2525")), D("1e-9"), "shares add up to what the engine owns again")

    def test_traded_instrument_absorbs_lot_rounding_into_owned_qty(self):
        inst = self._inst(
            core_tsmom_1d={"state": "running", "last_qty": {}},
            xsmom_14d_stagger7={"state": "running", "last_qty": {"ETH-USDT-SWAP": "0.10"}},
        )
        vt = self._vt(core_tsmom_1d={"ETH-USDT-SWAP": "0.1013625"}, xsmom_14d_stagger7={"ETH-USDT-SWAP": "0.10"})
        executed = [{"inst_id": "ETH-USDT-SWAP", "filled_qty": "0.1", "state": "FILLED"}]  # lot 0.01 rounding
        record_run(inst, {"ok": True, "strategy_virtual_targets": vt, "executed_orders": executed}, {"ETH-USDT-SWAP": self.PX}, trigger="start", owned_qty={"ETH-USDT-SWAP": D("0.2")})
        total = D(inst["core_tsmom_1d"]["last_qty"]["ETH-USDT-SWAP"]) + D(inst["xsmom_14d_stagger7"]["last_qty"]["ETH-USDT-SWAP"])
        self.assertLess(abs(total - D("0.2")), D("1e-9"))

    def test_nothing_owned_means_no_running_share(self):
        inst = self._inst(donchian_ens_9={"state": "running", "last_qty": {}})
        vt = self._vt(donchian_ens_9={"TRX-USDT-SWAP": "0.0066668"})  # under one contract: never trades
        record_run(inst, {"ok": True, "strategy_virtual_targets": vt, "executed_orders": []}, {"TRX-USDT-SWAP": self.PX}, trigger="start", owned_qty={})
        self.assertEqual(inst["donchian_ens_9"]["last_qty"], {})

    def test_unknown_order_keeps_targets_even_with_owned_qty(self):
        inst = self._inst(core_tsmom_1d={"state": "running", "last_qty": {"BTC-USDT-SWAP": "-0.16"}})
        vt = self._vt(core_tsmom_1d={"BTC-USDT-SWAP": "-0.20"})
        executed = [{"inst_id": "BTC-USDT-SWAP", "filled_qty": "0", "state": "UNKNOWN"}]
        record_run(inst, {"ok": True, "strategy_virtual_targets": vt, "executed_orders": executed}, {"BTC-USDT-SWAP": self.PX}, trigger="daily", owned_qty={"BTC-USDT-SWAP": D("-0.16")})
        self.assertEqual(D(inst["core_tsmom_1d"]["last_qty"]["BTC-USDT-SWAP"]), D("-0.2"))

    def test_target_to_zero_drops_the_share(self):
        inst = self._inst(core_tsmom_1d={"state": "running", "last_qty": {"BTC-USDT-SWAP": "0.00004"}})
        record_run(inst, {"ok": True, "strategy_virtual_targets": {"core_tsmom_1d": {}}, "executed_orders": []}, {"BTC-USDT-SWAP": self.PX}, trigger="daily", owned_qty={})
        self.assertEqual(inst["core_tsmom_1d"]["last_qty"], {})

    # ---- 2026-12-04 independent acceptance (Gemini Neon) B1-B3

    def _sum(self, inst, key):
        return sum((D(r["last_qty"].get(key, "0")) for r in inst.values() if r.get("last_qty")), D("0"))

    def test_opposite_sides_netting_to_nothing_keep_both_shares(self):
        # B1-1: long and short cancel out, nothing traded and nothing owned: both strategies keep their side,
        # so pausing one later freezes its side instead of trading the other one out
        inst = self._inst(
            donchian_ens_9={"state": "running", "last_qty": {}},
            xsmom_14d_stagger7={"state": "running", "last_qty": {}},
        )
        vt = self._vt(donchian_ens_9={"BTC-USDT-SWAP": "0.05"}, xsmom_14d_stagger7={"BTC-USDT-SWAP": "-0.05"})
        record_run(inst, {"ok": True, "strategy_virtual_targets": vt, "executed_orders": []}, {"BTC-USDT-SWAP": self.PX}, trigger="start", owned_qty={})
        self.assertEqual(D(inst["donchian_ens_9"]["last_qty"]["BTC-USDT-SWAP"]), D("0.05"))
        self.assertEqual(D(inst["xsmom_14d_stagger7"]["last_qty"]["BTC-USDT-SWAP"]), D("-0.05"))

    def test_opposite_sides_residual_moves_no_share_by_more_than_the_residual(self):
        # B1-2: lot floor (+0.1199 vs -0.1000, owned +0.01) and a near-zero net (+0.1005 vs -0.1000, owned +0.01)
        for long_t, owned in (("0.1199", "0.01"), ("0.1005", "0.01")):
            inst = self._inst(
                donchian_ens_9={"state": "running", "last_qty": {}},
                xsmom_14d_stagger7={"state": "running", "last_qty": {}},
            )
            vt = self._vt(donchian_ens_9={"BTC-USDT-SWAP": long_t}, xsmom_14d_stagger7={"BTC-USDT-SWAP": "-0.1000"})
            executed = [{"inst_id": "BTC-USDT-SWAP", "filled_qty": owned, "state": "FILLED"}]
            record_run(inst, {"ok": True, "strategy_virtual_targets": vt, "executed_orders": executed}, {"BTC-USDT-SWAP": self.PX}, trigger="t", owned_qty={"BTC-USDT-SWAP": D(owned)})
            residual = abs(D(owned) - (D(long_t) - D("0.1")))
            don = D(inst["donchian_ens_9"]["last_qty"]["BTC-USDT-SWAP"])
            xs = D(inst["xsmom_14d_stagger7"]["last_qty"]["BTC-USDT-SWAP"])
            self.assertEqual(don + xs, D(owned))
            self.assertLessEqual(abs(don - D(long_t)), residual)
            self.assertLessEqual(abs(xs - D("-0.1")), residual)
            self.assertGreater(don, D("0"))
            self.assertLess(xs, D("0"))

    def test_frozen_share_is_never_rewritten(self):
        # B2: missing mark, mark round trip, and a stress-scaled target all leave a frozen share untouched
        cases = [
            ({"ETH-USDT-SWAP": self.PX}, {"donchian_ens_9": {}}),  # no BTC mark this run
            ({"BTC-USDT-SWAP": D("61803.39")}, {"donchian_ens_9": {"BTC-USDT-SWAP": str(round(D("0.1618153232") * D("61803.39"), 2))}}),
            ({"BTC-USDT-SWAP": self.PX}, {"donchian_ens_9": {"BTC-USDT-SWAP": str(D("0.05") * self.PX)}}),  # stress halved
        ]
        for marks, vt in cases:
            inst = self._inst(
                donchian_ens_9={"state": "paused", "last_qty": {"BTC-USDT-SWAP": "0.1618153232"}, "last_marks": {"BTC-USDT-SWAP": "60000"}},
                core_tsmom_1d={"state": "running", "last_qty": {"BTC-USDT-SWAP": "0.10"}},
            )
            vt = dict(vt, core_tsmom_1d={"BTC-USDT-SWAP": str(D("0.10") * marks.get("BTC-USDT-SWAP", self.PX))})
            record_run(inst, {"ok": True, "strategy_virtual_targets": vt, "executed_orders": []}, marks, trigger="t", owned_qty={"BTC-USDT-SWAP": D("0.2618153232")})
            self.assertEqual(inst["donchian_ens_9"]["last_qty"], {"BTC-USDT-SWAP": "0.1618153232"})
            self.assertEqual(inst["donchian_ens_9"]["last_marks"], {"BTC-USDT-SWAP": "60000"})
            self.assertEqual(self._sum(inst, "BTC-USDT-SWAP"), D("0.2618153232"))

    def test_rejected_reversal_keeps_the_side_the_account_holds(self):
        # B3-1: long +0.05 wants to flip to -0.05, the order is rejected and +0.02 is still owned
        inst = self._inst(core_tsmom_1d={"state": "running", "last_qty": {"BTC-USDT-SWAP": "0.05"}})
        vt = self._vt(core_tsmom_1d={"BTC-USDT-SWAP": "-0.05"})
        executed = [{"inst_id": "BTC-USDT-SWAP", "filled_qty": "0.03", "state": "FILLED"}, {"inst_id": "BTC-USDT-SWAP", "filled_qty": "0", "state": "REJECTED"}]
        record_run(inst, {"ok": True, "strategy_virtual_targets": vt, "executed_orders": executed}, {"BTC-USDT-SWAP": self.PX}, trigger="t", owned_qty={"BTC-USDT-SWAP": D("0.02")})
        self.assertEqual(D(inst["core_tsmom_1d"]["last_qty"]["BTC-USDT-SWAP"]), D("0.02"))

    def test_frozen_larger_than_owned_still_adds_up(self):
        # B3-2: frozen +0.10, running wants +0.05, engine owns +0.08
        inst = self._inst(
            donchian_ens_9={"state": "paused", "last_qty": {"BTC-USDT-SWAP": "0.10"}},
            core_tsmom_1d={"state": "running", "last_qty": {}},
        )
        vt = self._vt(donchian_ens_9={"BTC-USDT-SWAP": "0.10"}, core_tsmom_1d={"BTC-USDT-SWAP": "0.05"})
        record_run(inst, {"ok": True, "strategy_virtual_targets": vt, "executed_orders": []}, {"BTC-USDT-SWAP": self.PX}, trigger="t", owned_qty={"BTC-USDT-SWAP": D("0.08")})
        self.assertEqual(D(inst["donchian_ens_9"]["last_qty"]["BTC-USDT-SWAP"]), D("0.10"))
        self.assertEqual(self._sum(inst, "BTC-USDT-SWAP"), D("0.08"))

    def test_rejected_close_keeps_the_running_share(self):
        # B3-3: a running strategy's target went to zero but the close was rejected: it still owns +0.05
        inst = self._inst(core_tsmom_1d={"state": "running", "last_qty": {"BTC-USDT-SWAP": "0.05"}})
        executed = [{"inst_id": "BTC-USDT-SWAP", "filled_qty": "0", "state": "REJECTED"}]
        record_run(inst, {"ok": True, "strategy_virtual_targets": {"core_tsmom_1d": {}}, "executed_orders": executed}, {"BTC-USDT-SWAP": self.PX}, trigger="t", owned_qty={"BTC-USDT-SWAP": D("0.05")})
        self.assertEqual(D(inst["core_tsmom_1d"]["last_qty"]["BTC-USDT-SWAP"]), D("0.05"))

    def test_maker_chase_rows_fold_to_their_final_state(self):
        # round 3 D1: a LIVE post-only cancelled and chased by a filled market order is settled
        inst = self._inst(core_tsmom_1d={"state": "running", "last_qty": {}})
        vt = self._vt(core_tsmom_1d={"BTC-USDT-SWAP": "0.010609"})
        executed = [
            {"cl_ord_id": "mkr1", "inst_id": "BTC-USDT-SWAP", "filled_qty": "0", "state": "LIVE"},
            {"cl_ord_id": "mkr1", "inst_id": "BTC-USDT-SWAP", "filled_qty": "0", "state": "CANCELED"},
            {"cl_ord_id": "chs1", "inst_id": "BTC-USDT-SWAP", "filled_qty": "0.0106", "state": "FILLED"},
        ]
        record_run(inst, {"ok": True, "strategy_virtual_targets": vt, "executed_orders": executed}, {"BTC-USDT-SWAP": self.PX}, trigger="t", owned_qty={"BTC-USDT-SWAP": D("0.0106")})
        self.assertEqual(D(inst["core_tsmom_1d"]["last_qty"]["BTC-USDT-SWAP"]), D("0.0106"))

    def test_maker_chase_reversal_close_only_records_flat(self):
        # round 3 D1-b: soft latch lets the close through and blocks the reversal: the account is flat
        inst = self._inst(core_tsmom_1d={"state": "running", "last_qty": {"BTC-USDT-SWAP": "0.05"}})
        vt = self._vt(core_tsmom_1d={"BTC-USDT-SWAP": "-0.05"})
        executed = [
            {"cl_ord_id": "mkr2", "inst_id": "BTC-USDT-SWAP", "filled_qty": "0", "state": "LIVE"},
            {"cl_ord_id": "mkr2", "inst_id": "BTC-USDT-SWAP", "filled_qty": "0", "state": "CANCELED"},
            {"cl_ord_id": "chs2", "inst_id": "BTC-USDT-SWAP", "filled_qty": "0.05", "state": "FILLED"},
        ]
        record_run(inst, {"ok": True, "strategy_virtual_targets": vt, "executed_orders": executed}, {"BTC-USDT-SWAP": self.PX}, trigger="t", owned_qty={})
        self.assertEqual(inst["core_tsmom_1d"]["last_qty"], {})

    def test_stress_scaled_run_re_targets_frozen_legs_it_traded(self):
        # round 3 D2: the stress scale really sold 0.36 of a paused-only ETH leg
        inst = self._inst(
            donchian_ens_9={"state": "paused", "last_qty": {"ETH-USDT-SWAP": "1.0"}},
            core_tsmom_1d={"state": "running", "last_qty": {}},
        )
        vt = self._vt(donchian_ens_9={"ETH-USDT-SWAP": "0.6431"})
        executed = [{"cl_ord_id": "c1", "inst_id": "ETH-USDT-SWAP", "filled_qty": "0.36", "state": "FILLED"}]
        result = {"ok": True, "strategy_virtual_targets": vt, "executed_orders": executed, "stress_scaled_factor": "0.6431"}
        record_run(inst, result, {"ETH-USDT-SWAP": self.PX}, trigger="t", owned_qty={"ETH-USDT-SWAP": D("0.64")})
        self.assertEqual(D(inst["donchian_ens_9"]["last_qty"]["ETH-USDT-SWAP"]), D("0.64"))

    def test_stress_scaled_run_keeps_frozen_legs_it_did_not_trade(self):
        # round 3 D2 (BTC): stress scaled the paused BTC leg on paper, but nothing traded on BTC
        inst = self._inst(
            donchian_ens_9={"state": "paused", "last_qty": {"BTC-USDT-SWAP": "0.05"}},
            core_tsmom_1d={"state": "running", "last_qty": {}},
        )
        vt = self._vt(donchian_ens_9={"BTC-USDT-SWAP": "0.0321550"}, core_tsmom_1d={"BTC-USDT-SWAP": "0.0192930"})
        result = {"ok": True, "strategy_virtual_targets": vt, "executed_orders": [], "stress_scaled_factor": "0.6431"}
        record_run(inst, result, {"BTC-USDT-SWAP": self.PX}, trigger="t", owned_qty={"BTC-USDT-SWAP": D("0.05")})
        self.assertEqual(D(inst["donchian_ens_9"]["last_qty"]["BTC-USDT-SWAP"]), D("0.05"))
        self.assertEqual(inst["core_tsmom_1d"]["last_qty"], {})

    def test_rejected_order_does_not_move_a_strategy_that_asked_for_nothing(self):
        # round 3 D3: A holds +0.05 and keeps it, B wants -0.05 and the sell is rejected
        inst = self._inst(
            core_tsmom_1d={"state": "running", "last_qty": {"BTC-USDT-SWAP": "0.05"}},
            xsmom_14d_stagger7={"state": "running", "last_qty": {}},
        )
        vt = self._vt(core_tsmom_1d={"BTC-USDT-SWAP": "0.05"}, xsmom_14d_stagger7={"BTC-USDT-SWAP": "-0.05"})
        executed = [{"cl_ord_id": "r1", "inst_id": "BTC-USDT-SWAP", "filled_qty": "0", "state": "REJECTED"}]
        record_run(inst, {"ok": True, "strategy_virtual_targets": vt, "executed_orders": executed}, {"BTC-USDT-SWAP": self.PX}, trigger="t", owned_qty={"BTC-USDT-SWAP": D("0.05")})
        self.assertEqual(D(inst["core_tsmom_1d"]["last_qty"]["BTC-USDT-SWAP"]), D("0.05"))
        self.assertEqual(inst["xsmom_14d_stagger7"]["last_qty"], {})

    def test_live_or_partial_order_keeps_targets(self):
        for state in ("LIVE", "PARTIAL"):
            inst = self._inst(core_tsmom_1d={"state": "running", "last_qty": {"BTC-USDT-SWAP": "-0.16"}})
            vt = self._vt(core_tsmom_1d={"BTC-USDT-SWAP": "-0.20"})
            executed = [{"inst_id": "BTC-USDT-SWAP", "filled_qty": "0.01", "state": state}]
            record_run(inst, {"ok": True, "strategy_virtual_targets": vt, "executed_orders": executed}, {"BTC-USDT-SWAP": self.PX}, trigger="t", owned_qty={"BTC-USDT-SWAP": D("-0.17")})
            self.assertEqual(D(inst["core_tsmom_1d"]["last_qty"]["BTC-USDT-SWAP"]), D("-0.2"))

    def test_stop_flatten_missing_price_keeps_share_and_pending_run(self):
        # E2 (2C): missing mark price during stop-flatten must keep leftover share & pending_run for retry
        inst = self._inst(
            donchian_ens_9={"state": "stopped", "stop_mode": "flatten", "pending_run": True, "last_qty": {"ETH-USDT-SWAP": "1.0"}, "last_marks": {"ETH-USDT-SWAP": "3200"}},
        )
        record_run(
            inst,
            {"ok": True, "strategy_virtual_targets": {}, "executed_orders": [], "skipped": ["ETH-USDT-SWAP:no_price"]},
            {"BTC-USDT-SWAP": self.PX},
            trigger="stop_flatten",
            owned_qty={"ETH-USDT-SWAP": D("1.0")},
        )
        self.assertEqual(D(inst["donchian_ens_9"]["last_qty"]["ETH-USDT-SWAP"]), D("1.0"))
        self.assertTrue(inst["donchian_ens_9"]["pending_run"])

    def test_stop_flatten_partial_order_keeps_share_and_pending_run(self):
        # E2: an open/partial exit order must not prematurely clear a flattening strategy's share or pending_run
        inst = self._inst(
            donchian_ens_9={"state": "stopped", "stop_mode": "flatten", "pending_run": True, "last_qty": {"ETH-USDT-SWAP": "1.0"}},
        )
        executed = [{"cl_ord_id": "m1", "inst_id": "ETH-USDT-SWAP", "filled_qty": "0.4", "state": "PARTIAL"}]
        record_run(
            inst,
            {"ok": True, "strategy_virtual_targets": {}, "executed_orders": executed},
            {"ETH-USDT-SWAP": D("3200")},
            trigger="stop_flatten",
            owned_qty={"ETH-USDT-SWAP": D("0.6")},
        )
        self.assertEqual(D(inst["donchian_ens_9"]["last_qty"]["ETH-USDT-SWAP"]), D("1.0"))
        self.assertTrue(inst["donchian_ens_9"]["pending_run"])

    def test_stop_flatten_skipped_by_buffer_keeps_share_and_never_pollutes_peers(self):
        # E2 (2A & 2B): even if an exit is skipped with 0 fills, the stopped strategy keeps its share & pending_run
        # Case 2A: paused peer + skipped stop-flatten -> later opposite-side starter does not get reversed sign
        inst = self._inst(
            core_tsmom_1d={"state": "paused", "last_qty": {"BTC-USDT-SWAP": "0.05"}},
            xsmom_14d_stagger7={"state": "stopped", "stop_mode": "flatten", "pending_run": True, "last_qty": {"BTC-USDT-SWAP": "0.005"}},
        )
        record_run(
            inst,
            {"ok": True, "strategy_virtual_targets": self._vt(core_tsmom_1d={"BTC-USDT-SWAP": "0.05"}), "executed_orders": []},
            {"BTC-USDT-SWAP": self.PX},
            trigger="stop_flatten",
            owned_qty={"BTC-USDT-SWAP": D("0.055")},
        )
        self.assertEqual(D(inst["xsmom_14d_stagger7"]["last_qty"]["BTC-USDT-SWAP"]), D("0.005"))
        self.assertTrue(inst["xsmom_14d_stagger7"]["pending_run"])
        self.assertEqual(self._sum(inst, "BTC-USDT-SWAP"), D("0.055"))

        # Next run: donchian wants SHORT -0.001 (0 fills) -> must stay flat, not absorb +0.005 as LONG
        inst["donchian_ens_9"].update({"state": "running"})
        record_run(
            inst,
            {"ok": True, "strategy_virtual_targets": self._vt(core_tsmom_1d={"BTC-USDT-SWAP": "0.05"}, donchian_ens_9={"BTC-USDT-SWAP": "-0.001"}), "executed_orders": []},
            {"BTC-USDT-SWAP": self.PX},
            trigger="start",
            owned_qty={"BTC-USDT-SWAP": D("0.055")},
        )
        self.assertEqual(inst["donchian_ens_9"]["last_qty"], {})
        self.assertEqual(D(inst["xsmom_14d_stagger7"]["last_qty"]["BTC-USDT-SWAP"]), D("0.005"))
        self.assertEqual(self._sum(inst, "BTC-USDT-SWAP"), D("0.055"))

        # Case 2B: running peer keeping its target must not silently absorb the unflattened share
        inst2 = self._inst(
            core_tsmom_1d={"state": "running", "last_qty": {"BTC-USDT-SWAP": "0.05"}},
            xsmom_14d_stagger7={"state": "stopped", "stop_mode": "flatten", "pending_run": True, "last_qty": {"BTC-USDT-SWAP": "0.005"}},
        )
        record_run(
            inst2,
            {"ok": True, "strategy_virtual_targets": self._vt(core_tsmom_1d={"BTC-USDT-SWAP": "0.05"}), "executed_orders": []},
            {"BTC-USDT-SWAP": self.PX},
            trigger="stop_flatten",
            owned_qty={"BTC-USDT-SWAP": D("0.055")},
        )
        self.assertEqual(D(inst2["core_tsmom_1d"]["last_qty"]["BTC-USDT-SWAP"]), D("0.05"))
        self.assertEqual(D(inst2["xsmom_14d_stagger7"]["last_qty"]["BTC-USDT-SWAP"]), D("0.005"))
        self.assertTrue(inst2["xsmom_14d_stagger7"]["pending_run"])

    def test_opposing_stop_flatten_under_soft_latch_keeps_share_and_blocks_sign_flip(self):
        # Probe 3: paused +0.05 and flattening -0.05 (owned=0) blocked by soft_latch -> keep -0.05 & pending_run
        inst = self._inst(
            core_tsmom_1d={"state": "paused", "last_qty": {"BTC-USDT-SWAP": "0.05"}},
            donchian_ens_9={"state": "stopped", "stop_mode": "flatten", "pending_run": True, "last_qty": {"BTC-USDT-SWAP": "-0.05"}},
        )
        record_run(
            inst,
            {"ok": True, "strategy_virtual_targets": self._vt(core_tsmom_1d={"BTC-USDT-SWAP": "0.05"}), "executed_orders": []},
            {"BTC-USDT-SWAP": self.PX},
            trigger="stop_flatten",
            owned_qty={},
        )
        self.assertEqual(D(inst["donchian_ens_9"]["last_qty"]["BTC-USDT-SWAP"]), D("-0.05"))
        self.assertTrue(inst["donchian_ens_9"]["pending_run"])
        self.assertEqual(self._sum(inst, "BTC-USDT-SWAP"), ZERO)

        inst["xsmom_14d_stagger7"].update({"state": "running"})
        record_run(
            inst,
            {"ok": True, "strategy_virtual_targets": self._vt(core_tsmom_1d={"BTC-USDT-SWAP": "0.05"}, xsmom_14d_stagger7={"BTC-USDT-SWAP": "0.02"}), "executed_orders": []},
            {"BTC-USDT-SWAP": self.PX},
            trigger="start",
            owned_qty={},
        )
        self.assertEqual(inst["xsmom_14d_stagger7"]["last_qty"], {})
        self.assertEqual(D(inst["donchian_ens_9"]["last_qty"]["BTC-USDT-SWAP"]), D("-0.05"))
        self.assertEqual(self._sum(inst, "BTC-USDT-SWAP"), ZERO)

    def test_opposite_delta_residual_does_not_overshoot_counter_strategy(self):
        # Probe 5a: A wants +0.04 (0.05->0.09), B wants -0.01 (0->-0.01), blocked 0 fills (owned=0.05)
        inst = self._inst(
            core_tsmom_1d={"state": "running", "last_qty": {"BTC-USDT-SWAP": "0.05"}},
            donchian_ens_9={"state": "running", "last_qty": {}},
        )
        vt = self._vt(core_tsmom_1d={"BTC-USDT-SWAP": "0.09"}, donchian_ens_9={"BTC-USDT-SWAP": "-0.01"})
        record_run(inst, {"ok": True, "strategy_virtual_targets": vt, "executed_orders": []}, {"BTC-USDT-SWAP": self.PX}, trigger="t", owned_qty={"BTC-USDT-SWAP": D("0.05")})
        self.assertEqual(D(inst["core_tsmom_1d"]["last_qty"]["BTC-USDT-SWAP"]), D("0.06"))
        self.assertEqual(D(inst["donchian_ens_9"]["last_qty"]["BTC-USDT-SWAP"]), D("-0.01"))
        self.assertEqual(self._sum(inst, "BTC-USDT-SWAP"), D("0.05"))

    def test_flattening_strategy_never_receives_reversed_rounding_dust(self):
        # R4-1: lot rounding leaves owned slightly below running peer's target -> dust goes to running peer, never flips flattening
        inst = self._inst(
            core_tsmom_1d={"state": "running", "last_qty": {"BTC-USDT-SWAP": "0.0251"}},
            xsmom_14d_stagger7={"state": "stopped", "stop_mode": "flatten", "pending_run": True, "last_qty": {"BTC-USDT-SWAP": "0.0200"}},
        )
        vt = {"core_tsmom_1d": {"BTC-USDT-SWAP": str(D("1499.99"))}}  # 0.0249998333 @ 60000 -> floored to 0.0249
        executed = [{"cl_ord_id": "x1", "inst_id": "BTC-USDT-SWAP", "filled_qty": "0.0202", "state": "FILLED"}]
        record_run(
            inst,
            {"ok": True, "strategy_virtual_targets": vt, "executed_orders": executed, "lot_steps": {"BTC-USDT-SWAP": "0.0001"}},
            {"BTC-USDT-SWAP": D("60000")},
            trigger="stop_flatten",
            owned_qty={"BTC-USDT-SWAP": D("0.0249")},
        )
        self.assertEqual(D(inst["core_tsmom_1d"]["last_qty"]["BTC-USDT-SWAP"]), D("0.0249"))
        self.assertEqual(inst["xsmom_14d_stagger7"]["last_qty"], {})
        self.assertFalse(inst["xsmom_14d_stagger7"]["pending_run"])

    def test_lot_quantization_assigns_whole_lots_for_shared_contract(self):
        # R4-1: 1-contract DOGE (1000 DOGE) requested 50/50 by two strategies snaps to whole lots (1000 / 0)
        inst = self._inst(
            core_tsmom_1d={"state": "running", "last_qty": {}},
            xsmom_14d_stagger7={"state": "running", "last_qty": {}},
        )
        px = D("0.2001")
        vt = {"core_tsmom_1d": {"DOGE-USDT-SWAP": "150"}, "xsmom_14d_stagger7": {"DOGE-USDT-SWAP": "150"}}
        executed = [{"cl_ord_id": "d1", "inst_id": "DOGE-USDT-SWAP", "filled_qty": "1000", "state": "FILLED"}]
        record_run(
            inst,
            {"ok": True, "strategy_virtual_targets": vt, "executed_orders": executed, "lot_steps": {"DOGE-USDT-SWAP": "1000"}},
            {"DOGE-USDT-SWAP": px},
            trigger="start",
            owned_qty={"DOGE-USDT-SWAP": D("1000")},
        )
        a = D(inst["core_tsmom_1d"]["last_qty"].get("DOGE-USDT-SWAP", "0"))
        b = D(inst["xsmom_14d_stagger7"]["last_qty"].get("DOGE-USDT-SWAP", "0"))
        self.assertEqual(a + b, D("1000"))
        self.assertEqual({a, b}, {D("1000"), ZERO})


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
        record_run(instances, res, marks, trigger=trigger, owned_qty=store.get_owned_positions_qty())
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

    def _ticker_sender(self, price_overrides: dict[str, str]):
        class _PriceSender(FakeOkxDemoSender):
            def __init__(self, overrides: dict[str, str]):
                super().__init__(equity_usdt="10000")
                self.overrides = dict(overrides)

            def send(self, method: str, target: str, headers: dict[str, str], body: bytes):
                status, raw = super().send(method, target, headers, body)
                path = target.split("?", 1)[0]
                if path in ("/api/v5/market/tickers", "/api/v5/market/ticker", "/api/v5/account/positions"):
                    obj = json.loads(raw.decode("utf-8"))
                    for row in obj.get("data") or []:
                        iid = row.get("instId")
                        if iid in self.overrides:
                            px = self.overrides[iid]
                            if path == "/api/v5/account/positions":
                                row["markPx"] = px
                            else:
                                row["last"] = px
                                if "bidPx" in row:
                                    row["bidPx"] = px
                                if "askPx" in row:
                                    row["askPx"] = px
                    return status, json.dumps(obj).encode("utf-8")
                return status, raw

        return _PriceSender(price_overrides)

    def test_frozen_swap_keeps_full_precision_and_never_drops_lot_on_tick(self):
        # E1-A: valid OKX ticks whose qty*px rounds down at 2dp must not liquidate or cut paused SWAP lots
        cfg = LitePortfolioConfig(carry_spot_pct=ZERO, single_coin_dir_cap_pct=D("50"))
        snap = _fresh_real_snapshot(self.mstore)
        sender = self._ticker_sender({"ETH-USDT-SWAP": "3200.00", "SOL-USDT-SWAP": "200.00", "LINK-USDT-SWAP": "18.000"})
        broker = OkxDemoBroker(DemoCredentials("K", "S", "P"), td_mode="cross", contract_leverage=D("3"), sender=sender, post_only_wait_s=0.0)
        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td))
            inst = _instances(cfg, donchian_ens_9={"state": "running", "alloc_pct": "20", "multiplier": "1"})

            def b_seed(eq, marks):
                return (
                    {"carry_3_spot_swap": {}, "core_tsmom_1d": {}, "donchian_ens_9": {"ETH-USDT-SWAP": D("32"), "SOL-USDT-SWAP": D("20"), "LINK-USDT-SWAP": D("36")}, "xsmom_14d_stagger7": {}},
                    {"ETH-USDT-SWAP": "TAKER", "SOL-USDT-SWAP": "TAKER", "LINK-USDT-SWAP": "TAKER"},
                    [],
                )

            r1 = execute_demo_rebalance(broker, store, config=cfg, market_snap=snap, virtual_targets_builder=b_seed)
            record_run(inst, r1, {k: D(v) for k, v in r1["mark_prices"].items()}, trigger="start", owned_qty=store.get_owned_positions_qty())
            inst["donchian_ens_9"]["state"] = "paused"
            inst["core_tsmom_1d"].update({"state": "running", "alloc_pct": "30", "multiplier": "1"})

            for tick in (
                {"ETH-USDT-SWAP": "3200.40", "SOL-USDT-SWAP": "200.04", "LINK-USDT-SWAP": "18.002"},
                {"ETH-USDT-SWAP": "3200.60", "SOL-USDT-SWAP": "200.06", "LINK-USDT-SWAP": "18.003"},
            ):
                sender.overrides.update(tick)
                r = self._run(broker, store, cfg, snap, inst)
                self.assertTrue(r["ok"])
                paused_exec = [o for o in r["executed_orders"] if o["inst_id"] != "BTC-USDT-SWAP"]
                self.assertEqual(paused_exec, [], msg=f"paused legs must never trade on tick {tick}: {paused_exec}")
                owned = store.get_owned_positions_qty()
                for sym, expect in (("ETH-USDT-SWAP", D("0.01")), ("SOL-USDT-SWAP", D("0.1")), ("LINK-USDT-SWAP", D("2"))):
                    self.assertEqual(owned.get(sym), expect)
                    self.assertEqual(D(inst["donchian_ens_9"]["last_qty"][sym]), expect)

    def test_frozen_sub_min_trade_position_not_wiped_when_peer_exits(self):
        # E1-A variant: a frozen 1-lot position worth < min_trade_usdt (8 U) survives when a running peer exits
        cfg = LitePortfolioConfig(carry_spot_pct=ZERO, single_coin_dir_cap_pct=D("50"))
        snap = _fresh_real_snapshot(self.mstore)
        sender = self._ticker_sender({"ETH-USDT-SWAP": "800.00"})
        broker = OkxDemoBroker(DemoCredentials("K", "S", "P"), td_mode="cross", contract_leverage=D("3"), sender=sender, post_only_wait_s=0.0)
        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td))
            inst = _instances(
                cfg,
                core_tsmom_1d={"state": "running", "alloc_pct": "30", "multiplier": "1"},
                xsmom_14d_stagger7={"state": "running", "alloc_pct": "30", "multiplier": "1"},
            )

            def b_seed(eq, marks):
                return (
                    {"carry_3_spot_swap": {}, "core_tsmom_1d": {"ETH-USDT-SWAP": D("8")}, "donchian_ens_9": {}, "xsmom_14d_stagger7": {"ETH-USDT-SWAP": D("16")}},
                    {"ETH-USDT-SWAP": "TAKER"},
                    [],
                )

            r1 = execute_demo_rebalance(broker, store, config=cfg, market_snap=snap, virtual_targets_builder=b_seed)
            record_run(inst, r1, {k: D(v) for k, v in r1["mark_prices"].items()}, trigger="start", owned_qty=store.get_owned_positions_qty())
            self.assertEqual(store.get_owned_positions_qty()["ETH-USDT-SWAP"], D("0.03"))

            inst["core_tsmom_1d"]["state"] = "paused"
            inst["xsmom_14d_stagger7"].update({"state": "stopped", "stop_mode": "flatten", "pending_run": True})
            r2 = execute_demo_rebalance(
                broker, store, config=cfg, market_snap=snap,
                virtual_targets_builder=lambda eq, marks: build_instance_targets(cfg, snap, equity_usdt=eq, marks=marks, instances=inst),
                no_buffer_insts=flattening_instruments(inst),
            )
            owned2 = store.get_owned_positions_qty()
            record_run(inst, r2, {k: D(v) for k, v in r2["mark_prices"].items()}, trigger="stop_flatten", owned_qty=owned2)
            self.assertEqual(owned2.get("ETH-USDT-SWAP"), D("0.01"))
            self.assertEqual(D(inst["core_tsmom_1d"]["last_qty"]["ETH-USDT-SWAP"]), D("0.01"))
            self.assertEqual(inst["xsmom_14d_stagger7"]["last_qty"], {})
            self.assertFalse(inst["xsmom_14d_stagger7"]["pending_run"])

    def test_frozen_carry_survives_positive_basis_without_liquidation(self):
        # E1-B: positive carry basis (DOGE spot=0.20, swap=0.2001) must not floor a paused carry leg down by 1 contract
        cfg = LitePortfolioConfig(carry_spot_pct=D("10"), single_coin_dir_cap_pct=D("50"))
        snap = _fresh_real_snapshot(self.mstore)
        sender = FakeOkxDemoSender(equity_usdt="10000")  # default DOGE-USDT=0.20, DOGE-USDT-SWAP=0.2001
        broker = OkxDemoBroker(DemoCredentials("K", "S", "P"), td_mode="cross", contract_leverage=D("3"), sender=sender, post_only_wait_s=0.0)
        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td))
            inst = _instances(cfg, carry_3_spot_swap={"state": "running", "alloc_pct": "10", "multiplier": "1"})

            def b_seed(eq, marks):
                return (
                    {"carry_3_spot_swap": {"DOGE-USDT": D("250"), "DOGE-USDT-SWAP": D("-250")}, "core_tsmom_1d": {}, "donchian_ens_9": {}, "xsmom_14d_stagger7": {}},
                    {"DOGE-USDT": "MAKER_CHASE", "DOGE-USDT-SWAP": "MAKER_CHASE"},
                    [],
                )

            r1 = execute_demo_rebalance(broker, store, config=cfg, market_snap=snap, virtual_targets_builder=b_seed)
            record_run(inst, r1, {k: D(v) for k, v in r1["mark_prices"].items()}, trigger="start", owned_qty=store.get_owned_positions_qty())
            self.assertEqual(store.get_owned_positions_qty().get("DOGE-USDT"), D("1000"))
            self.assertEqual(store.get_owned_positions_qty().get("DOGE-USDT-SWAP"), D("-1000"))

            inst["carry_3_spot_swap"]["state"] = "paused"
            inst["core_tsmom_1d"].update({"state": "running", "alloc_pct": "30", "multiplier": "1"})
            r2 = self._run(broker, store, cfg, snap, inst)
            self.assertTrue(r2["ok"])
            self.assertEqual([o for o in r2["executed_orders"] if "DOGE" in o["inst_id"]], [])
            self.assertEqual([n for n in r2["quant_notes"] if "DOGE" in n], [])
            owned2 = store.get_owned_positions_qty()
            self.assertEqual(owned2.get("DOGE-USDT"), D("1000"))
            self.assertEqual(owned2.get("DOGE-USDT-SWAP"), D("-1000"))
            self.assertEqual(D(inst["carry_3_spot_swap"]["last_qty"]["DOGE-USDT"]), D("1000"))
            self.assertEqual(D(inst["carry_3_spot_swap"]["last_qty"]["DOGE-USDT-SWAP"]), D("-1000"))

    def test_stop_flatten_bypasses_rebalance_buffer_and_clears_share(self):
        # E2 execution layer: stop(flatten) of a small peer (< 12% of total inst notional) must still trade & clear
        cfg = LitePortfolioConfig(carry_spot_pct=ZERO, single_coin_dir_cap_pct=D("50"))
        snap = _fresh_real_snapshot(self.mstore)
        sender = FakeOkxDemoSender(equity_usdt="10000")
        broker = OkxDemoBroker(DemoCredentials("K", "S", "P"), td_mode="cross", contract_leverage=D("3"), sender=sender, post_only_wait_s=0.0)
        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td))
            inst = _instances(
                cfg,
                core_tsmom_1d={"state": "running", "alloc_pct": "30", "multiplier": "1"},
                xsmom_14d_stagger7={"state": "running", "alloc_pct": "25", "multiplier": "1"},
            )

            def b_seed(eq, marks):
                return (
                    {"carry_3_spot_swap": {}, "core_tsmom_1d": {"BTC-USDT-SWAP": D("3000")}, "donchian_ens_9": {}, "xsmom_14d_stagger7": {"BTC-USDT-SWAP": D("300")}},
                    {"BTC-USDT-SWAP": "TAKER"},
                    [],
                )

            r1 = execute_demo_rebalance(broker, store, config=cfg, market_snap=snap, virtual_targets_builder=b_seed)
            record_run(inst, r1, {k: D(v) for k, v in r1["mark_prices"].items()}, trigger="start", owned_qty=store.get_owned_positions_qty())
            self.assertEqual(store.get_owned_positions_qty()["BTC-USDT-SWAP"], D("0.055"))

            inst["core_tsmom_1d"]["state"] = "paused"
            inst["xsmom_14d_stagger7"].update({"state": "stopped", "stop_mode": "flatten", "pending_run": True})
            r2 = execute_demo_rebalance(
                broker,
                store,
                config=cfg,
                market_snap=snap,
                virtual_targets_builder=lambda eq, marks: build_instance_targets(cfg, snap, equity_usdt=eq, marks=marks, instances=inst),
                no_buffer_insts=flattening_instruments(inst),
            )
            owned2 = store.get_owned_positions_qty()
            record_run(inst, r2, {k: D(v) for k, v in r2["mark_prices"].items()}, trigger="stop_flatten", owned_qty=owned2)
            self.assertTrue(r2["ok"])
            self.assertEqual(r2["skipped"], [])
            self.assertEqual(owned2["BTC-USDT-SWAP"], D("0.05"))
            self.assertEqual(D(inst["core_tsmom_1d"]["last_qty"]["BTC-USDT-SWAP"]), D("0.05"))
            self.assertEqual(inst["xsmom_14d_stagger7"]["last_qty"], {})
            self.assertFalse(inst["xsmom_14d_stagger7"]["pending_run"])

    def test_small_account_shared_stop_flatten_preserves_paused_and_clears_stopped(self):
        # R4-1 E2E: 1,000 U account, 3 directional running -> pause donchian -> stop-flatten xsmom cleanly clears xsmom & keeps donchian
        cfg = LitePortfolioConfig(carry_spot_pct=ZERO)
        snap = _fresh_real_snapshot(self.mstore)
        sender = FakeOkxDemoSender(equity_usdt="1000")
        broker = OkxDemoBroker(DemoCredentials("K", "S", "P"), td_mode="cross", contract_leverage=D("3"), sender=sender, post_only_wait_s=0.0)
        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td))
            inst = _instances(
                cfg,
                core_tsmom_1d={"state": "running", "alloc_pct": "30", "multiplier": "1.5"},
                donchian_ens_9={"state": "running", "alloc_pct": "30", "multiplier": "1.5"},
                xsmom_14d_stagger7={"state": "running", "alloc_pct": "30", "multiplier": "1.5"},
            )

            def run_once(trigger: str):
                res = execute_demo_rebalance(
                    broker, store, config=cfg, market_snap=snap,
                    virtual_targets_builder=lambda eq, marks: build_instance_targets(cfg, snap, equity_usdt=eq, marks=marks, instances=inst),
                    no_buffer_insts=flattening_instruments(inst),
                )
                marks = {k: D(v) for k, v in res["mark_prices"].items()}
                accrue_marks(inst, marks)
                record_run(inst, res, marks, trigger=trigger, owned_qty=store.get_owned_positions_qty())
                return res

            self.assertTrue(run_once("start")["ok"])
            don_before = dict(inst["donchian_ens_9"]["last_qty"])
            self.assertTrue(don_before)
            inst["donchian_ens_9"]["state"] = "paused"
            inst["xsmom_14d_stagger7"].update({"state": "stopped", "stop_mode": "flatten", "pending_run": True})
            r2 = run_once("stop_flatten")
            self.assertTrue(r2["ok"])
            self.assertEqual(inst["donchian_ens_9"]["last_qty"], don_before)
            self.assertEqual(inst["xsmom_14d_stagger7"]["last_qty"], {})
            self.assertFalse(inst["xsmom_14d_stagger7"]["pending_run"])
            owned = store.get_owned_positions_qty()
            for sym in set(owned) | {k for r in inst.values() for k in r.get("last_qty") or {}}:
                tot = sum((D(r["last_qty"].get(sym, "0")) for r in inst.values() if r.get("last_qty")), ZERO)
                self.assertEqual(tot, owned.get(sym, ZERO), sym)
            # Subsequent run trades nothing
            r3 = run_once("daily")
            self.assertEqual(r3["executed_orders"], [])

    def test_opposing_paused_short_and_flattening_long_never_traps_rounding_lot(self):
        # R5-1: A running long (100.4 lots), P paused short (-350 lots), B stop-flatten long (+200 lots)
        # Net -249.6 truncates toward 0 to -249 -> +0.6 rounding dust must stay with A (101 lots), leaving B flat & pending_run=False.
        cfg = LitePortfolioConfig(carry_spot_pct=ZERO, single_coin_dir_cap_pct=D("50"))
        snap = _fresh_real_snapshot(self.mstore)
        sender = FakeOkxDemoSender(equity_usdt="10000")
        broker = OkxDemoBroker(DemoCredentials("K", "S", "P"), td_mode="cross", contract_leverage=D("3"), sender=sender, post_only_wait_s=0.0)
        sym = "BTC-USDT-SWAP"
        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td))
            inst = _instances(
                cfg,
                core_tsmom_1d={"state": "running", "alloc_pct": "30", "multiplier": "1"},
                donchian_ens_9={"state": "running", "alloc_pct": "30", "multiplier": "1"},
                xsmom_14d_stagger7={"state": "running", "alloc_pct": "30", "multiplier": "1"},
            )
            tgt = {"core_tsmom_1d": D("600"), "donchian_ens_9": D("-2100"), "xsmom_14d_stagger7": D("1200")}

            def builder(eq, marks):
                v = {s: {} for s in ("carry_3_spot_swap", "core_tsmom_1d", "donchian_ens_9", "xsmom_14d_stagger7")}
                for sid in ("core_tsmom_1d", "donchian_ens_9", "xsmom_14d_stagger7"):
                    if inst[sid]["state"] == "running":
                        v[sid] = {sym: tgt[sid]}
                    elif inst[sid]["state"] == "paused":
                        v[sid], _ = frozen_targets(inst[sid], marks)
                return v, {sym: "TAKER"}, []

            def run_once(trigger: str):
                res = execute_demo_rebalance(
                    broker, store, config=cfg, market_snap=snap,
                    virtual_targets_builder=builder, no_buffer_insts=flattening_instruments(inst),
                )
                marks = {k: D(v) for k, v in res["mark_prices"].items()}
                accrue_marks(inst, marks)
                record_run(inst, res, marks, trigger=trigger, owned_qty=store.get_owned_positions_qty())
                return res

            self.assertTrue(run_once("start")["ok"])
            inst["donchian_ens_9"]["state"] = "paused"
            inst["xsmom_14d_stagger7"].update({"state": "stopped", "stop_mode": "flatten", "pending_run": True})
            tgt["core_tsmom_1d"] = D("602.4")  # 100.4 lots -> 0.6 lot rounding residual
            r2 = run_once("stop_flatten")
            self.assertTrue(r2["ok"])
            owned = store.get_owned_positions_qty()
            self.assertEqual(owned.get(sym), D("-0.0249"))
            self.assertEqual(D(inst["core_tsmom_1d"]["last_qty"][sym]), D("0.0101"))
            self.assertEqual(D(inst["donchian_ens_9"]["last_qty"][sym]), D("-0.0350"))
            self.assertEqual(inst["xsmom_14d_stagger7"]["last_qty"], {})
            self.assertFalse(inst["xsmom_14d_stagger7"]["pending_run"])

    def test_quantize_shares_handles_multiple_flattening_peers_with_single_running(self):
        from catos_lite.demo_instances import _quantize_shares_to_lots

        # Partial exits (q != 0) can share remaining lots instead of aborting quantization
        s1 = {"A": D("10.6"), "B1": D("5.7"), "B2": D("5.7")}
        p1 = {"A": D("10"), "B1": D("10"), "B2": D("10")}
        _quantize_shares_to_lots(s1, p1, D("1"), D("22"), flattening={"B1", "B2"})
        self.assertEqual(s1, {"A": D("11"), "B1": D("6"), "B2": D("5")})

        # Sub-lot completed exits (q == 0) must stay 0 even when |diff| > len(running_peers)
        s2 = {"A": D("10.4"), "B1": D("0.8"), "B2": D("0.8")}
        p2 = {"A": D("10"), "B1": D("10"), "B2": D("10")}
        _quantize_shares_to_lots(s2, p2, D("1"), D("12"), flattening={"B1", "B2"})
        self.assertEqual(s2, {"A": D("12"), "B1": D("0"), "B2": D("0")})

    def test_partial_flatten_with_opposite_rounding_dust_keeps_shortfall_on_flattening(self):
        # B6-1: partial exit (PARTIAL_CANCELED) + opposite rounding dust must keep unsold lots on flattening strategy
        cfg = LitePortfolioConfig(carry_spot_pct=ZERO)
        sym, px, lot = "BTC-USDT-SWAP", D("60000"), D("0.0001")
        cases = [
            # (a_target_lots, filled_lots, ordered_lots, exp_a, exp_b, exp_pending)
            ("300.4", 199, 200, D("0.0300"), D("0.0001"), True),   # P1: 1-lot shortfall + -0.4 dust (+0.6 residual)
            ("300.7", 199, 200, D("0.0300"), D("0.0001"), True),   # P1b: 1-lot shortfall + -0.7 dust (+0.3 residual)
            ("300.4", 198, 200, D("0.0300"), D("0.0002"), True),   # P2: 2-lot shortfall + -0.4 dust (+1.6 residual)
            ("300", 199, 200, D("0.0300"), D("0.0001"), True),     # P3: 1-lot shortfall, no dust
            ("300.4", 200, 200, D("0.0300"), None, False),         # P4: full fill -> clean exit
        ]
        for a_lots, filled_lots, ordered_lots, exp_a, exp_b, exp_pending in cases:
            with self.subTest(a_lots=a_lots, filled_lots=filled_lots):
                inst = _instances(
                    cfg,
                    core_tsmom_1d={"state": "running", "last_qty": {sym: "0.0300"}, "last_marks": {sym: str(px)}},
                    xsmom_14d_stagger7={
                        "state": "stopped",
                        "stop_mode": "flatten",
                        "pending_run": True,
                        "last_qty": {sym: "0.0200"},
                        "last_marks": {sym: str(px)},
                    },
                )
                vt = {s: {} for s in inst}
                vt["core_tsmom_1d"] = {sym: str(D(a_lots) * lot * px)}
                filled = D(filled_lots) * lot
                owned = {sym: D("0.0500") - filled}
                state = "FILLED" if filled_lots == ordered_lots else "PARTIAL_CANCELED"
                res = {
                    "ok": True,
                    "strategy_virtual_targets": vt,
                    "planned_orders": [],
                    "executed_orders": [
                        {"cl_ord_id": "x1", "inst_id": sym, "side": "sell", "filled_qty": str(filled), "state": state}
                    ],
                    "skipped": [],
                    "stress_scaled_factor": None,
                    "lot_steps": {sym: str(lot)},
                }
                record_run(inst, res, {sym: px}, trigger="stop_flatten", owned_qty=owned)
                self.assertEqual(D(inst["core_tsmom_1d"]["last_qty"][sym]), exp_a)
                if exp_b is None:
                    self.assertNotIn(sym, inst["xsmom_14d_stagger7"]["last_qty"])
                else:
                    self.assertEqual(D(inst["xsmom_14d_stagger7"]["last_qty"][sym]), exp_b)
                self.assertEqual(inst["xsmom_14d_stagger7"]["pending_run"], exp_pending)

    def test_maker_chase_completed_flatten_clears_opposing_rounding_dust(self):
        # Completed maker-chase (post_only CANCELED -> market FILLED) is clean fill; partial chase keeps shortfall
        cfg = LitePortfolioConfig(carry_spot_pct=ZERO)
        sym, px, lot = "BTC-USDT-SWAP", D("60000"), D("0.0001")
        inst = _instances(
            cfg,
            core_tsmom_1d={"state": "running", "last_qty": {sym: "0.0100"}, "last_marks": {sym: str(px)}},
            donchian_ens_9={"state": "paused", "last_qty": {sym: "-0.0350"}, "last_marks": {sym: str(px)}},
            xsmom_14d_stagger7={
                "state": "stopped",
                "stop_mode": "flatten",
                "pending_run": True,
                "last_qty": {sym: "0.0200"},
                "last_marks": {sym: str(px)},
            },
        )
        vt = {s: {} for s in inst}
        vt["core_tsmom_1d"] = {sym: "602.4"}  # 100.4 lots
        res = {
            "ok": True,
            "strategy_virtual_targets": vt,
            "planned_orders": [],
            "executed_orders": [
                {"cl_ord_id": "mkr1", "inst_id": sym, "side": "sell", "order_type": "post_only", "filled_qty": "0", "state": "CANCELED"},
                {"cl_ord_id": "chs1", "inst_id": sym, "side": "sell", "order_type": "market", "filled_qty": "0.0199", "state": "FILLED"},
            ],
            "skipped": [],
            "stress_scaled_factor": None,
            "lot_steps": {sym: str(lot)},
        }
        record_run(inst, res, {sym: px}, trigger="stop_flatten", owned_qty={sym: D("-0.0249")})
        self.assertEqual(D(inst["core_tsmom_1d"]["last_qty"][sym]), D("0.0101"))
        self.assertEqual(inst["xsmom_14d_stagger7"]["last_qty"], {})
        self.assertFalse(inst["xsmom_14d_stagger7"]["pending_run"])

    def test_opposing_book_partial_flatten_converges_on_retry(self):
        # Opposing book + partial exit (198/199) keeps pending_run=True, then 1-lot retry clears B cleanly
        cfg = LitePortfolioConfig(carry_spot_pct=ZERO)
        sym, px, lot = "BTC-USDT-SWAP", D("60000"), D("0.0001")
        inst = _instances(
            cfg,
            core_tsmom_1d={"state": "running", "last_qty": {sym: "0.0100"}, "last_marks": {sym: str(px)}},
            donchian_ens_9={"state": "paused", "last_qty": {sym: "-0.0350"}, "last_marks": {sym: str(px)}},
            xsmom_14d_stagger7={
                "state": "stopped",
                "stop_mode": "flatten",
                "pending_run": True,
                "last_qty": {sym: "0.0200"},
                "last_marks": {sym: str(px)},
            },
        )
        vt = {s: {} for s in inst}
        vt["core_tsmom_1d"] = {sym: "602.4"}  # 100.4 lots -> net -249.6 -> -249 lots
        res1 = {
            "ok": True,
            "strategy_virtual_targets": vt,
            "planned_orders": [],
            "executed_orders": [
                {"cl_ord_id": "p1", "inst_id": sym, "side": "sell", "order_type": "market", "filled_qty": "0.0198", "state": "PARTIAL_CANCELED"}
            ],
            "skipped": [],
            "stress_scaled_factor": None,
            "lot_steps": {sym: str(lot)},
        }
        record_run(inst, res1, {sym: px}, trigger="stop_flatten", owned_qty={sym: D("-0.0248")})
        self.assertTrue(inst["xsmom_14d_stagger7"]["pending_run"])
        self.assertGreater(D(inst["xsmom_14d_stagger7"]["last_qty"][sym]), ZERO)

        res2 = {
            "ok": True,
            "strategy_virtual_targets": vt,
            "planned_orders": [],
            "executed_orders": [
                {"cl_ord_id": "p2", "inst_id": sym, "side": "sell", "order_type": "market", "filled_qty": "0.0001", "state": "FILLED"}
            ],
            "skipped": [],
            "stress_scaled_factor": None,
            "lot_steps": {sym: str(lot)},
        }
        record_run(inst, res2, {sym: px}, trigger="pending_retry", owned_qty={sym: D("-0.0249")})
        self.assertEqual(D(inst["core_tsmom_1d"]["last_qty"][sym]), D("0.0101"))
        self.assertEqual(D(inst["donchian_ens_9"]["last_qty"][sym]), D("-0.0350"))
        self.assertEqual(inst["xsmom_14d_stagger7"]["last_qty"], {})
        self.assertFalse(inst["xsmom_14d_stagger7"]["pending_run"])

    def test_flattening_only_sublot_residual_preserves_exact_sum(self):
        # R6 obs 1: legacy fractional share with only a flattening mover must not drop sub-lot residual
        cfg = LitePortfolioConfig(carry_spot_pct=ZERO)
        sym, px, lot = "ETH-USDT-SWAP", D("3200"), D("0.01")
        inst = _instances(
            cfg,
            xsmom_14d_stagger7={
                "state": "stopped",
                "stop_mode": "flatten",
                "pending_run": True,
                "last_qty": {sym: "0.0163"},
                "last_marks": {sym: str(px)},
            },
        )
        res = {
            "ok": True,
            "strategy_virtual_targets": {s: {} for s in inst},
            "planned_orders": [],
            "executed_orders": [
                {"cl_ord_id": "e1", "inst_id": sym, "side": "sell", "order_type": "market", "filled_qty": "0.01", "state": "FILLED"}
            ],
            "skipped": [],
            "stress_scaled_factor": None,
            "lot_steps": {sym: str(lot)},
        }
        record_run(inst, res, {sym: px}, trigger="stop_flatten", owned_qty={sym: D("0.0063")})
        self.assertEqual(D(inst["xsmom_14d_stagger7"]["last_qty"][sym]), D("0.0063"))
        self.assertTrue(inst["xsmom_14d_stagger7"]["pending_run"])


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

    def test_pause_resume_one_strategy_leaves_the_others_shares_when_nothing_trades(self):
        """2026-12-04 production walk: resume re-targeted every running strategy at the new equity."""
        sender = FakeOkxDemoSender(equity_usdt="10000")
        with tempfile.TemporaryDirectory() as td, mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
            _app, client = self._app(Path(td), sender)
            for sid, alloc in (("core_tsmom_1d", "30"), ("xsmom_14d_stagger7", "25")):
                r = client.post(f"/api/portfolio/instances/{sid}/start", json={"alloc_pct": alloc, "multiplier": "1"})
                self.assertEqual(r.status_code, 200, r.text)
                self.assertTrue(r.json()["ok"], r.text)
            before = {i["strategy_id"]: i["last_qty"] for i in client.get("/api/portfolio/instances").json()["instances"]}
            n_orders = len(_posted(sender))
            sender.equity_usdt = "10050"  # +0.5%: inside the rebalance buffer, nothing should trade
            self.assertEqual(client.post("/api/portfolio/instances/core_tsmom_1d/pause").status_code, 200)
            r = client.post("/api/portfolio/instances/core_tsmom_1d/resume")
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(len(_posted(sender)), n_orders, "resume inside the buffer sends no order")
            after_listing = client.get("/api/portfolio/instances").json()
            after = {i["strategy_id"]: i["last_qty"] for i in after_listing["instances"]}
            for inst, q in before["xsmom_14d_stagger7"].items():
                self.assertLess(abs(D(after["xsmom_14d_stagger7"][inst]) - D(q)), D("1e-8"), inst)
            for inst, q in before["core_tsmom_1d"].items():
                self.assertLess(abs(D(after["core_tsmom_1d"][inst]) - D(q)), D("1e-8"), inst)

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
            listing = client.get("/api/portfolio/instances").json()
            self.assertIsNotNone(listing["account"])
            stop_events = [e for e in listing["events"] if e["title"].startswith("停止策略：")]
            self.assertEqual(len(stop_events), 2)
            self.assertTrue(all(e["level"] == "info" for e in stop_events), stop_events)
            self.assertEqual({e["detail"].get("mode") for e in stop_events}, {"keep", "flatten"})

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
            self.assertEqual(D(empty["disaster_daily_loss_pct"]), D("10"))
            self.assertEqual(D(empty["hard_daily_loss_pct"]), D("15"))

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

    def test_listing_account_none_does_not_falsely_latch_disaster(self):
        # Probe 4a: persisted today baseline with missing account snapshot must not report disaster_latched=True
        sender = FakeOkxDemoSender(equity_usdt="10000")
        with tempfile.TemporaryDirectory() as td:
            app, client = self._app(Path(td), sender)
            store: DemoExecutionStore = app.state.demo_store
            store.kv_set("taipei_day", odb._taipei_today())
            store.kv_set("day_baseline_equity", "10000")
            listing = client.get("/api/portfolio/instances").json()
            self.assertFalse(listing["day_baseline_known"])
            self.assertIsNone(listing["day_dd_pct"])
            self.assertFalse(listing["disaster_latched"])
            # Real persisted latch still reports True even without cached account snapshot
            store.kv_set("disaster_latched", True)
            self.assertTrue(client.get("/api/portfolio/instances").json()["disaster_latched"])

    def test_demo_flatten_clears_flattened_instance_shares(self):
        # Probe 4b: /demo/flatten must clear flattened instruments from paused/stopped shares so next run never re-buys them
        sender = FakeOkxDemoSender(equity_usdt="10000")
        with tempfile.TemporaryDirectory() as td, mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")):
            app, client = self._app(Path(td), sender)
            store: DemoExecutionStore = app.state.demo_store
            self.assertTrue(client.post("/api/portfolio/instances/donchian_ens_9/start", json={"alloc_pct": "40", "multiplier": "1"}).json()["ok"])
            self.assertEqual(client.post("/api/portfolio/instances/donchian_ens_9/pause").status_code, 200)
            fl = client.post("/api/portfolio/demo/flatten", json={"confirm_text": "全平模擬盤", "reason": "test"})
            self.assertEqual(fl.status_code, 200, fl.text)
            self.assertEqual(store.get_owned_positions_qty(), {})
            listing = client.get("/api/portfolio/instances").json()
            don = next(i for i in listing["instances"] if i["strategy_id"] == "donchian_ens_9")
            self.assertEqual(don["last_qty"], {})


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

    def test_pending_run_backs_off_when_still_pending_after_ok_run(self):
        # Regression: an ok run that leaves pending_run=True (e.g. missing price / soft_latched) must back off 15m, max 4/day
        cfg = LitePortfolioConfig()
        inst = _instances(cfg, donchian_ens_9={"state": "stopped", "stop_mode": "flatten", "pending_run": True, "last_qty": {"ETH-USDT-SWAP": "1"}})
        alerts: list[str] = []
        with tempfile.TemporaryDirectory() as td:
            s, calls, _ = self._sched(Path(td), inst, notify=lambda t, b: alerts.append(t))
            t0 = datetime(2026, 12, 4, 3, 0, tzinfo=TPE).astimezone(UTC)
            s.tick(t0)
            self.assertEqual(s.public_status(inst, t0 + timedelta(minutes=1))["next_run_at"], "2026-12-03T19:15:00Z")
            for i in range(1, 25):  # every 5 minutes for 2 hours
                s.tick(t0 + timedelta(minutes=5 * i))
            self.assertEqual(len(calls), 4)
            self.assertEqual(len(alerts), 1)
            self.assertIsNone(s.public_status(inst, t0 + timedelta(hours=2))["next_run_at"])

    def test_pending_retry_budget_never_starves_daily_0805_rebalance(self):
        # R4-2: even when a legitimate pending_run exhausts 4 retries at 00:00-00:45, 08:05 daily rebalance still runs every day
        cfg = LitePortfolioConfig()
        inst = _instances(
            cfg,
            core_tsmom_1d={"state": "running"},
            donchian_ens_9={"state": "stopped", "stop_mode": "flatten", "pending_run": True, "last_qty": {"ETH-USDT-SWAP": "1"}},
        )
        alerts: list[str] = []
        with tempfile.TemporaryDirectory() as td:
            s, calls, _ = self._sched(Path(td), inst, notify=lambda t, b: alerts.append(t))
            t = datetime(2026, 12, 7, 0, 0, tzinfo=TPE)
            end = datetime(2026, 12, 9, 12, 0, tzinfo=TPE)
            while t <= end:
                s.tick(t.astimezone(UTC))
                t += timedelta(minutes=5)
            self.assertEqual(calls.count("daily"), 3)
            self.assertEqual(calls.count("pending_retry"), 12)  # 4 per Taipei day
            self.assertEqual(s.state().get("last_auto_run_day"), "2026-12-09")
            self.assertEqual(len(alerts), 3)  # once per day when pending hits 4/4

    def test_legacy_scheduler_state_upgrade_does_not_starve_daily_run(self):
        # R5 obs 1 (S3): legacy single-counter state on upgrade day must keep daily_attempts separate from pending_retry
        cfg = LitePortfolioConfig()
        inst = _instances(
            cfg,
            core_tsmom_1d={"state": "running"},
            xsmom_14d_stagger7={"state": "stopped", "stop_mode": "flatten", "pending_run": True, "last_qty": {"BTC-USDT-SWAP": "0.0001"}},
        )
        with tempfile.TemporaryDirectory() as td:
            s, calls, store = self._sched(Path(td), inst)
            store.kv_set(
                SCHEDULER_KV,
                {"attempts_day": "2026-12-07", "attempts": 1, "next_retry_at": "2026-12-06T21:00:00Z", "last_auto_run_day": "2026-12-06"},
            )
            t = datetime(2026, 12, 7, 6, 0, tzinfo=TPE)
            end = datetime(2026, 12, 7, 9, 30, tzinfo=TPE)
            while t <= end:
                s.tick(t.astimezone(UTC))
                t += timedelta(minutes=5)
            self.assertEqual(calls.count("daily"), 1)
            self.assertEqual(calls.count("pending_retry"), 4)
            self.assertEqual(s.state().get("last_auto_run_day"), "2026-12-07")

    def test_simultaneous_daily_and_pending_failure_does_not_double_fire(self):
        # R5 obs 2 (S2): when daily + pending are both due at 08:05 and broker fails, pending must also back off 15m
        cfg = LitePortfolioConfig()
        inst = _instances(
            cfg,
            core_tsmom_1d={"state": "running"},
            xsmom_14d_stagger7={"state": "stopped", "stop_mode": "flatten", "pending_run": True, "last_qty": {"BTC-USDT-SWAP": "0.0001"}},
        )
        alerts: list[str] = []

        def boom(_t):
            raise odb.DemoBrokerError("OKX timeout")

        with tempfile.TemporaryDirectory() as td:
            s, calls, _ = self._sched(Path(td), inst, run=boom, notify=lambda t, b: alerts.append(t))
            t = datetime(2026, 12, 7, 8, 5, tzinfo=TPE)
            end = datetime(2026, 12, 7, 9, 0, tzinfo=TPE)  # 08:05, 08:20, 08:35, 08:50 -> 4 daily failures, 0 back-to-back pending calls
            while t <= end:
                s.tick(t.astimezone(UTC))
                t += timedelta(seconds=30)
            self.assertEqual(calls, ["daily", "daily", "daily", "daily"])
            self.assertEqual(len(alerts), 4)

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


class CarryDirectionalOverlapQuantizationTests(unittest.TestCase):
    """Verify R7 observation 2: carry_3_spot_swap + directional overlap on the same SWAP instrument.

    ``execute_demo_rebalance`` quantizes carry's swap leg (``align_carry_pair_orders``) and
    directional's swap leg (``quantize_single_order``) separately toward zero, whereas
    ``_shares_after_run`` computes ``expected_total`` by truncating the summed virtual target.
    When both carry and directional have fractional lots on the same side (e.g. -1.6 + -1.6 = -3.2
    vs floor(-1.6) + floor(-1.6) = -2), ``owned_total`` differs from ``expected_total`` by 1 lot.
    These tests lock the exact accounting invariants and edge behaviour before carry is re-enabled.
    """

    def test_same_side_carry_and_directional_overlap_keeps_exact_whole_lot_sum(self):
        cfg = LitePortfolioConfig()
        inst = _instances(
            cfg,
            carry_3_spot_swap={"state": "running", "alloc_pct": "10", "multiplier": "1"},
            core_tsmom_1d={"state": "running", "alloc_pct": "31", "multiplier": "1"},
        )
        # Price = 1000, lot_step = 0.01 BTC (10 USDT/lot):
        # carry wants -1.6 lots (-16 USDT -> separate floor = -1 lot = -0.01 BTC)
        # directional wants -1.6 lots (-16 USDT -> separate floor = -1 lot = -0.01 BTC)
        # actual owned_total = -0.02 BTC (-2 lots), whereas summed target -3.2 lots floors to -3 lots.
        marks = {"BTC-USDT": D("1000"), "BTC-USDT-SWAP": D("1000")}
        lot_steps = {"BTC-USDT": D("0.0001"), "BTC-USDT-SWAP": D("0.01")}
        vt = {
            "carry_3_spot_swap": {"BTC-USDT": "10", "BTC-USDT-SWAP": "-16"},
            "core_tsmom_1d": {"BTC-USDT-SWAP": "-16"},
        }
        res = {
            "ok": True,
            "strategy_virtual_targets": vt,
            "planned_orders": [],
            "executed_orders": [
                {"cl_ord_id": "m1", "inst_id": "BTC-USDT", "side": "buy", "order_type": "market", "filled_qty": "0.01", "state": "FILLED"},
                {"cl_ord_id": "m2", "inst_id": "BTC-USDT-SWAP", "side": "sell", "order_type": "market", "filled_qty": "0.02", "state": "FILLED"},
            ],
            "lot_steps": {k: str(v) for k, v in lot_steps.items()},
            "skipped": [],
        }
        owned = {"BTC-USDT": D("0.01"), "BTC-USDT-SWAP": D("-0.02")}
        record_run(inst, res, marks, trigger="daily", owned_qty=owned)

        carry_swap = D(inst["carry_3_spot_swap"]["last_qty"].get("BTC-USDT-SWAP", "0"))
        dir_swap = D(inst["core_tsmom_1d"]["last_qty"].get("BTC-USDT-SWAP", "0"))
        self.assertEqual(carry_swap + dir_swap, owned["BTC-USDT-SWAP"])
        self.assertEqual(carry_swap % lot_steps["BTC-USDT-SWAP"], ZERO)
        self.assertEqual(dir_swap % lot_steps["BTC-USDT-SWAP"], ZERO)
        self.assertEqual(D(inst["carry_3_spot_swap"]["last_qty"]["BTC-USDT"]), D("0.01"))

    def test_opposite_side_carry_short_and_directional_long_keeps_exact_whole_lot_sum(self):
        cfg = LitePortfolioConfig()
        inst = _instances(
            cfg,
            carry_3_spot_swap={"state": "running", "alloc_pct": "10", "multiplier": "1"},
            core_tsmom_1d={"state": "running", "alloc_pct": "31", "multiplier": "1"},
        )
        # carry short -1.6 lots -> floor -1 lot; directional long +2.7 lots -> floor +2 lots => net +1 lot (+0.01)
        marks = {"BTC-USDT": D("1000"), "BTC-USDT-SWAP": D("1000")}
        lot_steps = {"BTC-USDT": D("0.0001"), "BTC-USDT-SWAP": D("0.01")}
        vt = {
            "carry_3_spot_swap": {"BTC-USDT": "10", "BTC-USDT-SWAP": "-16"},
            "core_tsmom_1d": {"BTC-USDT-SWAP": "27"},
        }
        res = {
            "ok": True,
            "strategy_virtual_targets": vt,
            "planned_orders": [],
            "executed_orders": [
                {"cl_ord_id": "m1", "inst_id": "BTC-USDT", "side": "buy", "order_type": "market", "filled_qty": "0.01", "state": "FILLED"},
                {"cl_ord_id": "m2", "inst_id": "BTC-USDT-SWAP", "side": "buy", "order_type": "market", "filled_qty": "0.01", "state": "FILLED"},
            ],
            "lot_steps": {k: str(v) for k, v in lot_steps.items()},
            "skipped": [],
        }
        owned = {"BTC-USDT": D("0.01"), "BTC-USDT-SWAP": D("0.01")}
        record_run(inst, res, marks, trigger="daily", owned_qty=owned)

        carry_swap = D(inst["carry_3_spot_swap"]["last_qty"].get("BTC-USDT-SWAP", "0"))
        dir_swap = D(inst["core_tsmom_1d"]["last_qty"].get("BTC-USDT-SWAP", "0"))
        self.assertEqual(carry_swap + dir_swap, owned["BTC-USDT-SWAP"])
        self.assertEqual(carry_swap % lot_steps["BTC-USDT-SWAP"], ZERO)
        self.assertEqual(dir_swap % lot_steps["BTC-USDT-SWAP"], ZERO)

    def test_overlap_1lot_truncation_gap_while_peer_flattens_with_fresh_movers_clears_exit(self):
        # When carry (-1.6 -> -1 lot) and running dir (-1.6 -> -1 lot) both open fresh alongside a
        # flattening peer (+1 -> 0), the +1.2-lot residual splits across all three opposing movers
        # proportionally, so the flattening peer receives < 1 lot and truncates cleanly to 0.
        cfg = LitePortfolioConfig()
        inst = _instances(
            cfg,
            carry_3_spot_swap={"state": "running", "alloc_pct": "10", "multiplier": "1"},
            core_tsmom_1d={"state": "running", "alloc_pct": "31", "multiplier": "1"},
            donchian_ens_9={
                "state": "stopped",
                "stop_mode": "flatten",
                "pending_run": True,
                "last_qty": {"BTC-USDT-SWAP": "0.01"},
            },
        )
        marks = {"BTC-USDT": D("1000"), "BTC-USDT-SWAP": D("1000")}
        lot_steps = {"BTC-USDT": D("0.0001"), "BTC-USDT-SWAP": D("0.01")}
        vt = {
            "carry_3_spot_swap": {"BTC-USDT": "10", "BTC-USDT-SWAP": "-16"},
            "core_tsmom_1d": {"BTC-USDT-SWAP": "-16"},
        }
        res = {
            "ok": True,
            "strategy_virtual_targets": vt,
            "planned_orders": [],
            "executed_orders": [
                {"cl_ord_id": "m1", "inst_id": "BTC-USDT", "side": "buy", "order_type": "market", "filled_qty": "0.01", "state": "FILLED"},
                {"cl_ord_id": "m2", "inst_id": "BTC-USDT-SWAP", "side": "sell", "order_type": "market", "filled_qty": "0.03", "state": "FILLED"},
            ],
            "lot_steps": {k: str(v) for k, v in lot_steps.items()},
            "skipped": [],
        }
        owned = {"BTC-USDT": D("0.01"), "BTC-USDT-SWAP": D("-0.02")}
        record_run(inst, res, marks, trigger="stop_flatten", owned_qty=owned)

        total_swap = sum(
            (D(inst[s]["last_qty"].get("BTC-USDT-SWAP", "0")) for s in ("carry_3_spot_swap", "core_tsmom_1d", "donchian_ens_9")),
            ZERO,
        )
        self.assertEqual(total_swap, owned["BTC-USDT-SWAP"])
        for s in ("carry_3_spot_swap", "core_tsmom_1d", "donchian_ens_9"):
            q = D(inst[s]["last_qty"].get("BTC-USDT-SWAP", "0"))
            self.assertEqual(q % lot_steps["BTC-USDT-SWAP"], ZERO)
        self.assertEqual(D(inst["donchian_ens_9"]["last_qty"].get("BTC-USDT-SWAP", "0")), ZERO)
        self.assertFalse(inst["donchian_ens_9"]["pending_run"])

    def test_overlap_1lot_truncation_gap_with_static_peers_pins_flattening_edge_and_preserves_sum(self):
        # Exact R7 obs 2 worst case: carry and core_tsmom_1d ALREADY hold -1.6 lots worth of target
        # (prev = -0.02 each -> delta = +0.004 > 0), while donchian_ens_9 is LONG (+0.02) flattening to 0
        # (delta = -0.02 < 0). Because separate truncation delivers owned = -0.02 instead of summed
        # expected_total = -0.03 (pure_rounding=False), positive residual +0.012 lands solely on the
        # opposing flattening peer, leaving it with +0.01 (pending_run=True) while exact sum == owned.
        cfg = LitePortfolioConfig()
        inst = _instances(
            cfg,
            carry_3_spot_swap={
                "state": "running",
                "alloc_pct": "10",
                "multiplier": "1",
                "last_qty": {"BTC-USDT": "0.01", "BTC-USDT-SWAP": "-0.02"},
            },
            core_tsmom_1d={
                "state": "running",
                "alloc_pct": "31",
                "multiplier": "1",
                "last_qty": {"BTC-USDT-SWAP": "-0.02"},
            },
            donchian_ens_9={
                "state": "stopped",
                "stop_mode": "flatten",
                "pending_run": True,
                "last_qty": {"BTC-USDT-SWAP": "0.02"},
            },
        )
        marks = {"BTC-USDT": D("1000"), "BTC-USDT-SWAP": D("1000")}
        lot_steps = {"BTC-USDT": D("0.0001"), "BTC-USDT-SWAP": D("0.01")}
        vt = {
            "carry_3_spot_swap": {"BTC-USDT": "10", "BTC-USDT-SWAP": "-16"},
            "core_tsmom_1d": {"BTC-USDT-SWAP": "-16"},
        }
        res = {
            "ok": True,
            "strategy_virtual_targets": vt,
            "planned_orders": [],
            "executed_orders": [
                {"cl_ord_id": "m2", "inst_id": "BTC-USDT-SWAP", "side": "sell", "order_type": "market", "filled_qty": "0.01", "state": "FILLED"},
            ],
            "lot_steps": {k: str(v) for k, v in lot_steps.items()},
            "skipped": [],
        }
        owned = {"BTC-USDT": D("0.01"), "BTC-USDT-SWAP": D("-0.02")}
        record_run(inst, res, marks, trigger="stop_flatten", owned_qty=owned)

        total_swap = sum(
            (D(inst[s]["last_qty"].get("BTC-USDT-SWAP", "0")) for s in ("carry_3_spot_swap", "core_tsmom_1d", "donchian_ens_9")),
            ZERO,
        )
        self.assertEqual(total_swap, owned["BTC-USDT-SWAP"])
        for s in ("carry_3_spot_swap", "core_tsmom_1d", "donchian_ens_9"):
            q = D(inst[s]["last_qty"].get("BTC-USDT-SWAP", "0"))
            self.assertEqual(q % lot_steps["BTC-USDT-SWAP"], ZERO)
        self.assertEqual(D(inst["donchian_ens_9"]["last_qty"].get("BTC-USDT-SWAP", "0")), D("0.01"))
        self.assertTrue(inst["donchian_ens_9"]["pending_run"])


if __name__ == "__main__":
    unittest.main()
