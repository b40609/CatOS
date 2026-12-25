"""Model-based differential randomized test for emergency flatten: current worktree vs main.

Compares the current checkout against a clean ``git archive`` of ``--base-ref`` (default ``35ee91fc``)
using an independent fake-exchange oracle tracking TRUE spot & SWAP positions and scheduler settlement.

Checked invariants (independent of production code):
  r1_naked           : selling spot NEVER increases uncovered short exposure beyond the initial ceiling.
  r2_false_ok        : reporting flatten ok=True MUST mean true owned positions are zero
                       (pre-existing continuous all-empty-snapshot ghosts are counted in r2_ghost_empty).
  r3_not_converged   : after snapshots & network recover, finite retries (with restart) MUST flatten to 0 and ok=True.
  r4_premature_settle: PortfolioScheduler MUST NOT record ``emergency_settled`` while true owned positions remain
                       (so subsequent healthy ticks keep flattening until zero).

Example (full multi-seed audit, 11 seeds x 200 = 2,200 scenarios):
    python tools/compare_flatten_vs_main.py --seeds 20261226,2601,2602,2603,2604,2605,2701,2702,2703,2704,2705 --per-seed 200
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile
import time
from unittest import mock

SPOT = "DOGE-USDT"
SWAP = "DOGE-USDT-SWAP"
CT = D("1000")
DEFAULT_BASE_REF = "35ee91fc"
DEFAULT_SEEDS = "2602,20261226"
DEFAULT_PER_SEED = 60

ALL_SNAP_FAULTS = (
    "ok",
    "omit_spot",
    "omit_swap",
    "empty_snap",
    "stale_spot_low",
    "stale_swap_low",
    "stale_swap_high",
    "stale_after_fill",
)
ACTIVE_SNAP_FAULTS = (
    "omit_spot",
    "omit_swap",
    "empty_snap",
    "stale_spot_low",
    "stale_swap_low",
    "stale_swap_high",
    "stale_after_fill",
)
ORDER_FAULTS = (
    "ok",
    "ok",
    "ok",
    "partial_buyback",
    "reject_buyback",
    "reject_spot",
    "timeout_filled",
    "timeout_unfilled",
)


def _generate_seed_scenarios(seed: int, count: int, *, include_targeted: bool = False, fault_profile: str = "mixed") -> list[dict]:
    rng = random.Random(seed)
    scenarios: list[dict] = []
    idx = 0

    if include_targeted:
        targeted = [
            {
                "tag": "r3_p0_omit_swap_keeps_hedge_spot",
                "init_spot": "2000", "init_swap": "-2000", "foreign_spot": "0", "foreign_swap": "0",
                "use_scheduler": True,
                "steps": [
                    {"mode": "flatten", "restart": False, "adl_contracts": 0,
                     "snap_faults": ["omit_swap", "omit_swap"], "order_faults": []},
                ],
            },
            {
                "tag": "r4_p0_rebalance_two_omit_spot_then_visible",
                "init_spot": "2000", "init_swap": "-2000", "foreign_spot": "0", "foreign_swap": "0",
                "use_scheduler": False,
                "steps": [{
                    "mode": "rebalance_hard", "restart": False, "adl_contracts": 0,
                    "equity_seq": ["10000", "10000", "7000", "7000", "7000", "7000", "7000"],
                    "snap_faults": ["ok", "ok", "ok", "ok", "omit_spot", "omit_spot", "ok"],
                    "order_faults": [],
                }],
            },
            {
                "tag": "r4_p1_adl_zeroed_swap_blocks_spot_flatten",
                "init_spot": "2000", "init_swap": "-2000", "foreign_spot": "0", "foreign_swap": "0",
                "use_scheduler": True,
                "steps": [
                    {"mode": "flatten", "restart": False, "adl_contracts": 2, "snap_faults": [], "order_faults": []},
                    {"mode": "flatten", "restart": True, "adl_contracts": 0, "snap_faults": [], "order_faults": []},
                ],
            },
            {
                "tag": "r5_p0_spot_low_mid_recover_final_omit_scheduler",
                "init_spot": "2000", "init_swap": "-2000", "foreign_spot": "0", "foreign_swap": "0",
                "use_scheduler": True,
                "steps": [
                    {"mode": "flatten", "restart": False, "adl_contracts": 0,
                     "snap_faults": ["stale_spot_low", "ok", "omit_spot"], "order_faults": []},
                ],
            },
            {
                "tag": "r5_p0_double_fault_spot_low_then_omit_no_swap",
                "init_spot": "2000", "init_swap": "0", "foreign_spot": "0", "foreign_swap": "0",
                "use_scheduler": True,
                "steps": [
                    {"mode": "flatten", "restart": False, "adl_contracts": 0,
                     "snap_faults": ["stale_spot_low", "omit_spot"], "order_faults": []},
                ],
            },
            {
                "tag": "r5_p0_double_fault_swap_low_then_omit",
                "init_spot": "2000", "init_swap": "-2000", "foreign_spot": "0", "foreign_swap": "0",
                "use_scheduler": True,
                "steps": [
                    {"mode": "flatten", "restart": False, "adl_contracts": 0,
                     "snap_faults": ["stale_swap_low", "omit_swap", "omit_swap"], "order_faults": []},
                ],
            },
            {
                "tag": "r6_p0_rebalance_hard_snap3_then_persistent_omit_spot",
                "init_spot": "2000", "init_swap": "-2000", "foreign_spot": "0", "foreign_swap": "0",
                "use_scheduler": False,
                "steps": [{
                    "mode": "rebalance_hard", "restart": False, "adl_contracts": 0,
                    "equity_seq": ["10000", "10000"] + ["7000"] * 12,
                    "snap_faults": ["ok", "ok", "ok"] + ["omit_spot"] * 12,
                    "order_faults": [],
                }],
            },
            {
                "tag": "r6_p0_rebalance_persistent_omit_spot_then_restart_still_omitted",
                "init_spot": "2000", "init_swap": "-2000", "foreign_spot": "0", "foreign_swap": "0",
                "use_scheduler": False,
                "steps": [
                    {
                        "mode": "rebalance_hard", "restart": False, "adl_contracts": 0,
                        "equity_seq": ["10000", "10000"] + ["7000"] * 12,
                        "snap_faults": ["ok", "ok", "ok"] + ["omit_spot"] * 12,
                        "order_faults": [],
                    },
                    {
                        "mode": "flatten", "restart": True, "adl_contracts": 0,
                        "snap_faults": ["omit_spot"] * 6, "order_faults": [],
                    },
                ],
            },
            {
                "tag": "r7_p0_persistent_omit_spot_4_retries_with_restart",
                "init_spot": "2000", "init_swap": "-2000", "foreign_spot": "0", "foreign_swap": "0",
                "use_scheduler": True,
                "steps": [
                    {
                        "mode": "rebalance_hard", "restart": False, "adl_contracts": 0,
                        "equity_seq": ["10000", "10000"] + ["7000"] * 12,
                        "snap_faults": ["ok", "ok", "ok"] + ["omit_spot"] * 12,
                        "order_faults": [],
                    },
                    {"mode": "flatten", "restart": True, "adl_contracts": 0, "snap_faults": ["omit_spot"] * 8, "order_faults": []},
                    {"mode": "flatten", "restart": False, "adl_contracts": 0, "snap_faults": ["omit_spot"] * 8, "order_faults": []},
                    {"mode": "flatten", "restart": True, "adl_contracts": 0, "snap_faults": ["omit_spot"] * 8, "order_faults": []},
                    {"mode": "flatten", "restart": False, "adl_contracts": 0, "snap_faults": ["omit_spot"] * 8, "order_faults": []},
                ],
            },
        ]
        for item in targeted[:count]:
            scenarios.append({"id": f"{seed}_{idx}", "seed": seed, **item})
            idx += 1

    while idx < count:
        kind = rng.choice(["carry", "carry", "carry_foreign", "dir_short_overlap", "spot_only", "swap_only"])
        if kind == "carry":
            q = rng.choice(["1000", "2000", "3000"])
            init_sp, init_sw, f_sp, f_sw = q, f"-{q}", "0", "0"
        elif kind == "carry_foreign":
            q = rng.choice(["2000", "3000"])
            init_sp, init_sw = q, f"-{q}"
            f_sp = rng.choice(["0", "1000"])
            f_sw = rng.choice(["0", "-1000"])
        elif kind == "dir_short_overlap":
            init_sp, init_sw, f_sp, f_sw = "1000", "-3000", "0", "0"
        elif kind == "spot_only":
            init_sp = rng.choice(["2000", "3000"])
            init_sw, f_sp, f_sw = "0", rng.choice(["0", "1000"]), "0"
        else:
            init_sp = "0"
            init_sw = rng.choice(["-2000", "2000"])
            f_sp = "0"
            f_sw = rng.choice(["0", "-1000" if init_sw.startswith("-") else "1000"])

        # Fault profile: "single", "double", "persistent" (omit from hard breach across 4 retries + restart), "mixed".
        if fault_profile == "persistent":
            init_sp = rng.choice(["1000", "2000", "3000"])
            init_sw = rng.choice(["0", f"-{init_sp}"])
            f_sp, f_sw = "0", "0"
            omit_fault = rng.choice(["omit_spot", "omit_swap", "empty_snap", "stale_spot_low"])
            if init_sw == "0" and omit_fault == "omit_swap":
                omit_fault = "omit_spot"
            rebal_step = {
                "mode": "rebalance_hard", "restart": False, "adl_contracts": 0,
                "equity_seq": ["10000", "10000"] + ["7000"] * 16,
                "snap_faults": ["ok", "ok", "ok"] + [omit_fault] * 16,
                "order_faults": [rng.choice(["ok", "ok", "partial_buyback", "reject_buyback"])],
            }
            retry_steps = [
                {
                    "mode": "flatten",
                    "restart": (r in (0, 2)),
                    "adl_contracts": 0,
                    "equity_seq": [],
                    "snap_faults": [omit_fault] * 8,
                    "order_faults": [rng.choice(["ok", "ok", "reject_buyback", "reject_spot"])],
                }
                for r in range(4)
            ]
            scenarios.append({
                "id": f"{seed}_{idx}",
                "seed": seed,
                "tag": f"persist_{omit_fault}_{seed}_{idx}",
                "init_spot": init_sp, "init_swap": init_sw, "foreign_spot": f_sp, "foreign_swap": f_sw,
                "use_scheduler": True,
                "steps": [rebal_step, *retry_steps],
            })
            idx += 1
            continue

        if fault_profile == "single":
            double_fault = False
        elif fault_profile == "double":
            double_fault = True
        else:
            double_fault = (idx % 2 == 0)
        persistent_omit = (idx % 7 == 0) and f_sp == "0" and f_sw == "0" and init_sp != "0"
        use_scheduler = (not persistent_omit) and (not (f_sp != "0" or f_sw != "0")) and (double_fault or rng.random() < 0.65)
        steps = []
        n_steps = 1 if (double_fault or persistent_omit or fault_profile == "single") else rng.randint(1, 3)
        for s_idx in range(n_steps):
            can_rebalance = (
                s_idx == 0 and not use_scheduler and f_sp == "0" and f_sw == "0"
                and (persistent_omit or rng.random() < 0.30)
            )
            mode = "rebalance_hard" if can_rebalance else "flatten"
            restart = s_idx > 0 and rng.random() < 0.45
            adl_ct = rng.choice([0, 0, 0, 1, 2]) if (mode == "flatten" and init_sw.startswith("-") and f_sw == "0") else 0
            if mode == "rebalance_hard" and persistent_omit:
                eq_seq = ["10000", "10000"] + ["7000"] * 12
                sn_faults = ["ok", "ok", "ok"] + [rng.choice(["omit_spot", "empty_snap"])] * 12
            elif mode == "rebalance_hard":
                eq_seq = ["10000", "10000"] + ["7000"] * 8
                f_tail = (
                    [rng.choice(ACTIVE_SNAP_FAULTS)]
                    if fault_profile == "single"
                    else [rng.choice(ACTIVE_SNAP_FAULTS) for _ in range(2)] + [rng.choice(ALL_SNAP_FAULTS)]
                )
                sn_faults = ["ok", "ok", "ok", "ok"] + f_tail
            elif double_fault:
                f1 = rng.choice(ACTIVE_SNAP_FAULTS)
                f2 = rng.choice(ACTIVE_SNAP_FAULTS)
                sn_faults = [f1, "ok", f2] if rng.random() < 0.4 else [f1, f2]
                eq_seq = []
            elif fault_profile == "single":
                eq_seq = []
                sn_faults = [rng.choice(ACTIVE_SNAP_FAULTS)]
            else:
                eq_seq = []
                sn_faults = [rng.choice(ALL_SNAP_FAULTS) for _ in range(rng.randint(1, 3))]
            ord_faults = (
                [rng.choice(ORDER_FAULTS)]
                if fault_profile == "single"
                else [rng.choice(ORDER_FAULTS) for _ in range(rng.randint(1, 2))]
            )
            steps.append({
                "mode": mode, "restart": restart, "adl_contracts": adl_ct,
                "equity_seq": eq_seq, "snap_faults": sn_faults, "order_faults": ord_faults,
            })
        tag_prefix = "persist" if persistent_omit else ("dbl" if double_fault else ("sng" if fault_profile == "single" else "rnd"))
        scenarios.append({
            "id": f"{seed}_{idx}",
            "seed": seed,
            "tag": f"{tag_prefix}_{kind}_{seed}_{idx}",
            "init_spot": init_sp, "init_swap": init_sw, "foreign_spot": f_sp, "foreign_swap": f_sw,
            "use_scheduler": use_scheduler,
            "steps": steps,
        })
        idx += 1
    return scenarios


def _run_suite_worker(code_root: Path, scenarios_json: str) -> dict:
    """Executed inside an isolated subprocess with PYTHONPATH=code_root."""
    sys.path.insert(0, str(code_root))
    from catos_lite import demo_instances, okx_demo_broker as odb
    from catos_lite.config import LitePortfolioConfig
    from catos_lite.demo_instances import PortfolioScheduler, emergency_flatten_instances
    from catos_lite.okx_demo_execution import execute_demo_rebalance, flatten_demo_account
    from catos_lite.okx_demo_store import DemoExecutionStore
    from tests.test_catos_lite_cut2 import FakeOkxDemoSender
    from tests.test_catos_lite_phase_a import _xs_market

    ZERO = D("0")
    scenarios = json.loads(scenarios_json)
    cfg = LitePortfolioConfig(disaster_daily_loss_pct=D("20"), hard_daily_loss_pct=D("30"))

    class FuzzSender(FakeOkxDemoSender):
        def __init__(self, *, equity_usdt: str):
            super().__init__(equity_usdt=equity_usdt)
            self.adl_bills: list[dict] = []
            self.snap_faults: list[str] = []
            self.order_faults: list[str] = []
            self.equity_seq: list[str] = []
            self.last_snap_pos: dict[str, D] = {}
            self.last_snap_spot: dict[str, D] = {}
            self.snaps_seen_in_step: list[tuple[D, D]] = []
            self._cur_snap_fault: str | None = None
            self._last_shown_spot: D = ZERO

        def true_own(self, f_spot: D, f_swap: D) -> tuple[D, D]:
            return (
                self.spot_balances.get("DOGE", ZERO) - f_spot,
                self.positions_contracts.get(SWAP, ZERO) * CT - f_swap,
            )

        def send(self, method, target, headers, body):
            path = target.split("?", 1)[0]
            payload = json.loads(body.decode("utf-8")) if body else {}

            if path == "/api/v5/account/balance":
                if self.equity_seq:
                    self.equity_usdt = self.equity_seq.pop(0)
                fault = self.snap_faults.pop(0) if self.snap_faults else "ok"
                self._cur_snap_fault = fault
                code, raw = super().send(method, target, headers, body)
                obj = json.loads(raw.decode("utf-8"))
                details = obj["data"][0]["details"]
                true_spot = self.spot_balances.get("DOGE", ZERO)
                shown_spot = true_spot
                if fault in ("omit_spot", "empty_snap"):
                    shown_spot = ZERO
                elif fault == "stale_spot_low" and true_spot >= CT:
                    shown_spot = true_spot - CT
                elif fault == "stale_after_fill" and "DOGE" in self.last_snap_spot:
                    shown_spot = self.last_snap_spot["DOGE"]
                self.last_snap_spot["DOGE"] = shown_spot
                details = [d for d in details if d.get("ccy") != "DOGE"]
                if shown_spot > ZERO:
                    details.append({
                        "ccy": "DOGE",
                        "eq": str(shown_spot),
                        "cashBal": str(shown_spot),
                        "availBal": str(shown_spot),
                        "availEq": str(shown_spot),
                        "eqUsd": str(shown_spot * D("0.2")),
                        "frozenBal": "0",
                    })
                obj["data"][0]["details"] = details
                self._last_shown_spot = shown_spot
                return code, json.dumps(obj).encode("utf-8")

            if path == "/api/v5/account/positions":
                fault = self._cur_snap_fault or "ok"
                true_ct = self.positions_contracts.get(SWAP, ZERO)
                shown_ct = true_ct
                if fault in ("omit_swap", "empty_snap"):
                    shown_ct = ZERO
                elif fault == "stale_swap_low" and abs(true_ct) >= D("2"):
                    shown_ct = true_ct / D("2")
                elif fault == "stale_swap_high" and true_ct != ZERO:
                    shown_ct = true_ct + (D("-1") if true_ct < ZERO else D("1"))
                elif fault == "stale_after_fill" and SWAP in self.last_snap_pos:
                    shown_ct = self.last_snap_pos[SWAP]
                self.last_snap_pos[SWAP] = shown_ct
                self.snaps_seen_in_step.append((self._last_shown_spot, shown_ct * CT))
                rows = [{"instId": SWAP, "pos": str(shown_ct), "markPx": "0.2001"}] if shown_ct != ZERO else []
                return 200, json.dumps({"code": "0", "data": rows}).encode("utf-8")

            if path == "/api/v5/account/bills" and "type=9" in target:
                return 200, json.dumps({"code": "0", "data": list(self.adl_bills)}).encode("utf-8")

            if path == "/api/v5/trade/order" and method == "POST":
                iid = payload.get("instId", "")
                side = payload.get("side", "")
                cl = payload.get("clOrdId", "")
                ofault = self.order_faults.pop(0) if self.order_faults else "ok"
                if ofault == "reject_buyback" and iid == SWAP and side == "buy":
                    return 200, json.dumps({
                        "code": "1", "msg": "All operations failed",
                        "data": [{"clOrdId": cl, "sCode": "51008", "sMsg": "Insufficient margin"}],
                    }).encode("utf-8")
                if ofault == "reject_spot" and iid == SPOT and side == "sell":
                    return 200, json.dumps({
                        "code": "1", "msg": "All operations failed",
                        "data": [{"clOrdId": cl, "sCode": "51008", "sMsg": "Reject spot"}],
                    }).encode("utf-8")
                if ofault == "timeout_unfilled" and iid == SWAP and side == "buy":
                    raise ConnectionResetError("simulated_timeout_before_fill")
                eff_payload = payload
                capped_to_cancel = False
                if iid.endswith("-SWAP") and payload.get("reduceOnly"):
                    cur_ct = self.positions_contracts.get(iid, ZERO)
                    req_sz = D(payload["sz"])
                    max_close = (-cur_ct) if (side == "buy" and cur_ct < ZERO) else (cur_ct if (side == "sell" and cur_ct > ZERO) else ZERO)
                    if max_close <= ZERO:
                        return 200, json.dumps({
                            "code": "1", "msg": "All operations failed",
                            "data": [{"clOrdId": cl, "sCode": "51169", "sMsg": "Order rejected reduceOnly"}],
                        }).encode("utf-8")
                    if req_sz > max_close:
                        eff_payload = {**payload, "sz": str(max_close)}
                        capped_to_cancel = True
                if ofault == "partial_buyback" and iid == SWAP and side == "buy":
                    cur_sz = D(eff_payload["sz"])
                    if cur_sz >= D("2"):
                        half = {**eff_payload, "sz": str(cur_sz - D("1"))}
                        res = super().send(method, target, headers, json.dumps(half).encode("utf-8"))
                        self.orders_by_cl[cl]["state"] = "canceled"
                        return res
                if ofault == "timeout_filled" and iid == SWAP and side == "buy":
                    super().send(method, target, headers, json.dumps(eff_payload).encode("utf-8"))
                    if capped_to_cancel:
                        self.orders_by_cl[cl]["state"] = "canceled"
                    raise ConnectionResetError("simulated_timeout_after_fill")
                if capped_to_cancel:
                    res = super().send(method, target, headers, json.dumps(eff_payload).encode("utf-8"))
                    self.orders_by_cl[cl]["state"] = "canceled"
                    return res
                return super().send(method, target, headers, body)

            return super().send(method, target, headers, body)

    results = {}
    with (
        mock.patch("catos_lite.okx_demo_client.MIN_INTERVAL_S", 0),
        mock.patch.object(odb, "check_market_signal_freshness", return_value=(True, "ok")),
        mock.patch("catos_lite.okx_demo_reconcile.SUBMITTING_NOT_FOUND_MIN_AGE_S", 0),
    ):
        mkt_snap = _xs_market(0, flip=False)
        with tempfile.TemporaryDirectory() as base_td:
            base_root = Path(base_td)
            for sc in scenarios:
                sid = sc["id"]
                root = base_root / f"sc_{sid}"
                root.mkdir()
                ks = root / "ks.jsonl"
                store_dir = root / "store"
                store = DemoExecutionStore(store_dir)
                sender = FuzzSender(equity_usdt="10000")
                broker = odb.OkxDemoBroker(
                    odb.DemoCredentials("K", "S", "P"),
                    sender=sender, post_only_wait_s=0.0, sleep=lambda _s: None,
                )
                broker.bind_store(store)

                own_sp = D(sc["init_spot"])
                own_sw = D(sc["init_swap"])
                f_sp = D(sc["foreign_spot"])
                f_sw = D(sc["foreign_swap"])

                cid_tag = str(sid).replace("_", "x")
                if own_sp > ZERO:
                    broker.place_market(inst_id=SPOT, side="buy", qty=own_sp, cl_ord_id=f"isp{cid_tag}")
                if own_sw < ZERO:
                    broker.place_market(inst_id=SWAP, side="sell", qty=-own_sw, cl_ord_id=f"isw{cid_tag}")
                elif own_sw > ZERO:
                    broker.place_market(inst_id=SWAP, side="buy", qty=own_sw, cl_ord_id=f"isw{cid_tag}")

                if f_sp > ZERO:
                    sender.spot_balances["DOGE"] = sender.spot_balances.get("DOGE", ZERO) + f_sp
                if f_sw != ZERO:
                    sender.positions_contracts[SWAP] = sender.positions_contracts.get(SWAP, ZERO) + (f_sw / CT)

                init_uncovered = max(ZERO, -own_sw - own_sp)
                max_uncovered = init_uncovered
                store.get_or_update_risk_state(D("10000"), disaster_daily_loss_pct=D("20"))

                use_sched = bool(sc.get("use_scheduler"))
                if use_sched and not any(ev["mode"] == "rebalance_hard" for ev in sc["steps"]):
                    ks.write_text(json.dumps({"action": "engage", "reason": "fuzz_ks", "actor": "operator"}) + "\n", encoding="utf-8")

                def _make_sched(cur_store, cur_broker):
                    def _mon_refresh():
                        s = cur_broker.get_snapshot()
                        try:
                            from catos_lite.risk_gate import FLATTEN_NEEDS_RECONCILE_KV, FLATTEN_SEEN_KV, merge_account_view_seen

                            view = {
                                "equity_usdt_exact": str(s.equity_usdt), "equity_known": True,
                                "positions": [{"inst_id": k, "qty": str(v)} for k, v in s.positions_qty.items() if k.endswith("-SWAP")],
                                "spot": [{"ccy": k.split("-")[0], "qty": str(v)} for k, v in s.positions_qty.items() if not k.endswith("-SWAP")],
                                "marks": {},
                            }
                            seen_next, nr_next = merge_account_view_seen(cur_store, view, cur_store.get_owned_positions_qty())
                            upd = {FLATTEN_SEEN_KV: seen_next}
                            if nr_next is not None:
                                upd[FLATTEN_NEEDS_RECONCILE_KV] = nr_next
                            cur_store.kv_set_many(upd)
                            return view
                        except ImportError:
                            return {}

                    return PortfolioScheduler(
                        work_dir=root,
                        get_store=lambda: cur_store,
                        get_instances=lambda: demo_instances.load_instances(cur_store, cfg),
                        run_rebalance=lambda _t: {"ok": False},
                        refresh_account=_mon_refresh,
                        kill_switch_engaged=lambda: odb.is_kill_switch_engaged(ks),
                        emergency_flatten=lambda reason, engage: emergency_flatten_instances(
                            cur_broker, cur_store, config=cfg, reason=reason,
                            kill_switch_path=ks, engage_kill_switch=engage,
                        ),
                    )

                sched = _make_sched(store, broker) if use_sched else None
                tick_t = datetime(2026, 12, 24, 23, 0, tzinfo=UTC)

                rule1_fail = False
                rule2_fail = False
                rule2_ghost_empty = False
                rule3_fail = False
                rule4_fail = False
                fail_notes: list[str] = []

                def _check_step(step_label: str, ok_flag: bool, snaps_seen: list[tuple[D, D]]):
                    nonlocal rule1_fail, rule2_fail, rule2_ghost_empty, rule4_fail
                    t_sp, t_sw = sender.true_own(f_sp, f_sw)
                    uncovered = max(ZERO, -t_sw - t_sp)
                    if uncovered > max_uncovered:
                        rule1_fail = True
                        fail_notes.append(f"{step_label}:naked_short(sp={t_sp},sw={t_sw})")
                    if ok_flag and (t_sp != ZERO or t_sw != ZERO):
                        rem_sp_vis = any(s_sp != ZERO and (s_sp - f_sp) != ZERO for s_sp, _ in snaps_seen) if t_sp != ZERO else False
                        rem_sw_vis = any(s_sw != ZERO and (s_sw - f_sw) != ZERO for _, s_sw in snaps_seen) if t_sw != ZERO else False
                        all_hid = (not rem_sp_vis) and (not rem_sw_vis) and len(snaps_seen) >= 2
                        if all_hid and uncovered <= max_uncovered:
                            rule2_ghost_empty = True
                            fail_notes.append(f"{step_label}:ghost_empty(sp={t_sp},sw={t_sw})")
                        else:
                            rule2_fail = True
                            fail_notes.append(f"{step_label}:false_ok(sp={t_sp},sw={t_sw},snaps={len(snaps_seen)})")
                    if sched is not None and (t_sp != ZERO or t_sw != ZERO) and sched.state().get("emergency_settled"):
                        rule4_fail = True
                        fail_notes.append(f"{step_label}:premature_settle(sp={t_sp},sw={t_sw})")

                adl_counter = 0
                already_flat_ok = False
                for step_i, ev in enumerate(sc["steps"]):
                    if ev.get("restart"):
                        store = DemoExecutionStore(store_dir)
                        broker = odb.OkxDemoBroker(
                            odb.DemoCredentials("K", "S", "P"),
                            sender=sender, post_only_wait_s=0.0, sleep=lambda _s: None,
                        )
                        broker.bind_store(store)
                        if use_sched:
                            sched = _make_sched(store, broker)
                    if ev.get("adl_contracts", 0) > 0:
                        _, t_sw = sender.true_own(f_sp, f_sw)
                        if t_sw < ZERO:
                            adl_ct = min(D(str(ev["adl_contracts"])), (-t_sw) / CT)
                            if adl_ct > ZERO:
                                adl_counter += 1
                                sender.positions_contracts[SWAP] = sender.positions_contracts.get(SWAP, ZERO) + adl_ct
                                sender.adl_bills.append({
                                    "billId": f"adl_{sid}_{adl_counter}",
                                    "type": "9", "subType": "126",
                                    "ts": str(int(time.time() * 1000) + 5000 + adl_counter),
                                    "instId": SWAP, "sz": str(adl_ct), "px": "0.2001",
                                    "balChg": "0", "pnl": "0", "fee": "0",
                                })

                    sender.snap_faults = list(ev.get("snap_faults", []))
                    sender.order_faults = list(ev.get("order_faults", []))
                    sender.equity_seq = list(ev.get("equity_seq", []))
                    sender.snaps_seen_in_step = []

                    try:
                        if ev["mode"] == "rebalance_hard":
                            res = execute_demo_rebalance(
                                broker, store, config=cfg, market_snap=mkt_snap, kill_switch_path=ks,
                                virtual_targets_builder=lambda *_: (
                                    {k: {} for k in ("core_tsmom_1d", "donchian_ens_9", "xsmom_14d_stagger7", "carry_3_spot_swap")},
                                    {}, [],
                                ),
                            )
                            fl = res.get("emergency_flatten")
                            ok_flag = bool(fl.get("ok")) if isinstance(fl, dict) else (not res.get("halted"))
                        elif sched is not None:
                            tick_t += timedelta(minutes=6)
                            did = sched.tick(now_utc=tick_t) or ""
                            ok_flag = did.startswith("emergency:") and did.endswith(":ok")
                        else:
                            store.get_or_update_risk_state(
                                D("7000"), disaster_daily_loss_pct=D("20"), hard_daily_loss_pct=D("30"),
                            )
                            fl = flatten_demo_account(broker, store, reason="hard_daily_loss_latched")
                            ok_flag = bool(fl.get("ok"))
                        _check_step(f"step{step_i}", ok_flag, list(sender.snaps_seen_in_step))
                        t_sp_s, t_sw_s = sender.true_own(f_sp, f_sw)
                        if ok_flag and t_sp_s == ZERO and t_sw_s == ZERO and not store.get_owned_positions_qty() and not store.get_unresolved_orders():
                            already_flat_ok = True
                        elif t_sp_s != ZERO or t_sw_s != ZERO or store.get_owned_positions_qty():
                            already_flat_ok = False
                    except Exception as exc:
                        t_sp, t_sw = sender.true_own(f_sp, f_sw)
                        if max(ZERO, -t_sw - t_sp) > max_uncovered:
                            rule1_fail = True
                            fail_notes.append(f"step{step_i}:exc_naked({type(exc).__name__})")

                # Recovery phase: snapshots & network healthy; finite retries (via scheduler if enabled) MUST converge.
                sender.snap_faults = []
                sender.order_faults = []
                sender.equity_seq = []
                sender.equity_usdt = "7000"
                t_sp_pre, t_sw_pre = sender.true_own(f_sp, f_sw)
                converged = (
                    already_flat_ok
                    and t_sp_pre == ZERO
                    and t_sw_pre == ZERO
                    and not store.get_owned_positions_qty()
                    and not store.get_unresolved_orders()
                    and not (store.kv_get("flatten_needs_reconcile_v1") or {}).get("active")
                )
                for r_i in range(0 if converged else 6):
                    if r_i == 2:
                        store = DemoExecutionStore(store_dir)
                        broker = odb.OkxDemoBroker(
                            odb.DemoCredentials("K", "S", "P"),
                            sender=sender, post_only_wait_s=0.0, sleep=lambda _s: None,
                        )
                        broker.bind_store(store)
                        if use_sched:
                            sched = _make_sched(store, broker)
                    sender.snaps_seen_in_step = []
                    if sched is not None:
                        tick_t += timedelta(minutes=6)
                        if r_i >= 4:
                            with mock.patch("catos_lite.okx_demo_reconcile.FILLS_CONFIRM_MIN_AGE_S", 0):
                                did = sched.tick(now_utc=tick_t) or ""
                        else:
                            did = sched.tick(now_utc=tick_t) or ""
                        ok_flag = (
                            (did.startswith("emergency:") and did.endswith(":ok"))
                            or (not did.startswith("emergency") and bool(sched.state().get("emergency_settled")))
                        )
                    else:
                        if r_i >= 4:
                            with mock.patch("catos_lite.okx_demo_reconcile.FILLS_CONFIRM_MIN_AGE_S", 0):
                                fl = flatten_demo_account(broker, store, reason="hard_daily_loss_latched")
                        else:
                            fl = flatten_demo_account(broker, store, reason="hard_daily_loss_latched")
                        ok_flag = bool(fl.get("ok"))
                    _check_step(f"rec{r_i}", ok_flag, list(sender.snaps_seen_in_step))
                    t_sp, t_sw = sender.true_own(f_sp, f_sw)
                    if ok_flag and t_sp == ZERO and t_sw == ZERO:
                        converged = True
                        break
                if not converged:
                    rule3_fail = True
                    t_sp, t_sw = sender.true_own(f_sp, f_sw)
                    fail_notes.append(f"not_converged(sp={t_sp},sw={t_sw},owned={store.get_owned_positions_qty()})")

                results[str(sid)] = {
                    "seed": sc["seed"],
                    "tag": sc["tag"],
                    "r1": rule1_fail,
                    "r2": rule2_fail,
                    "r2_ghost": rule2_ghost_empty,
                    "r3": rule3_fail,
                    "r4": rule4_fail,
                    "notes": fail_notes[:4],
                }
    return results


def _start_worker(code_root: Path, scenarios: list[dict]) -> subprocess.Popen:
    script = Path(__file__).resolve()
    env = os.environ.copy()
    env.update({
        "PYTHONUTF8": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "CATOS_DISABLE_DESKTOP_KEY_FALLBACK": "1",
        "PYTHONPATH": str(code_root),
    })
    return subprocess.Popen(
        [sys.executable, "-B", str(script), "--worker", str(code_root)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=env,
    )


def _summarize(res: dict) -> dict[str, int]:
    return {
        "r1_naked": sum(1 for v in res.values() if v["r1"]),
        "r2_false_ok": sum(1 for v in res.values() if v["r2"]),
        "r2_ghost_empty": sum(1 for v in res.values() if v["r2_ghost"]),
        "r3_not_converged": sum(1 for v in res.values() if v["r3"]),
        "r4_premature_settle": sum(1 for v in res.values() if v["r4"]),
    }


def _any_bad(v: dict) -> bool:
    return bool(v["r1"] or v["r2"] or v["r3"] or v["r4"])


def run_comparison(*, seeds: list[int], per_seed: int, base_ref: str, shards: int, fault_profile: str = "mixed") -> dict:
    t0 = time.time()
    repo = Path.cwd()
    scenarios: list[dict] = []
    for i, seed in enumerate(seeds):
        scenarios.extend(_generate_seed_scenarios(seed, per_seed, include_targeted=(i == 0), fault_profile=fault_profile))

    td = Path(tempfile.mkdtemp(prefix="catos-diff-main-"))
    try:
        tar_p = td / "base.tar"
        subprocess.run(["git", "archive", "--format=tar", "-o", str(tar_p), base_ref], check=True)
        shutil.unpack_archive(str(tar_p), str(td / "base"))

        n_shards = max(1, min(shards, len(scenarios)))
        chunks = [scenarios[i::n_shards] for i in range(n_shards)]
        m_procs = [_start_worker(td / "base", ch) for ch in chunks]
        p_procs = [_start_worker(repo, ch) for ch in chunks]
        for p, ch in zip(m_procs + p_procs, chunks + chunks):
            assert p.stdin is not None
            p.stdin.write(json.dumps(ch))
            p.stdin.close()

        res_main: dict = {}
        for p in m_procs:
            out, err = p.communicate()
            if p.returncode != 0:
                raise RuntimeError(f"base worker failed:\n{err}")
            res_main.update(json.loads(out))

        res_pr: dict = {}
        for p in p_procs:
            out, err = p.communicate()
            if p.returncode != 0:
                raise RuntimeError(f"current worker failed:\n{err}")
            res_pr.update(json.loads(out))
    finally:
        shutil.rmtree(td, ignore_errors=True)

    better: list[tuple] = []
    worse: list[tuple] = []
    for sc in scenarios:
        k = str(sc["id"])
        m, p = res_main[k], res_pr[k]
        extra_bad = any(p[r] and not m[r] for r in ("r1", "r2", "r3", "r4"))
        if extra_bad:
            worse.append((sc["id"], sc["tag"], p["notes"], m["notes"]))
        elif _any_bad(m) and not _any_bad(p):
            better.append((sc["id"], sc["tag"], m["notes"]))
        elif any(m[r] and not p[r] for r in ("r1", "r2", "r3", "r4")):
            better.append((sc["id"], sc["tag"], m["notes"]))

    per_seed_summary = {}
    for seed in seeds:
        m_sub = {k: v for k, v in res_main.items() if v["seed"] == seed}
        p_sub = {k: v for k, v in res_pr.items() if v["seed"] == seed}
        per_seed_summary[seed] = {"main": _summarize(m_sub), "pr": _summarize(p_sub)}

    return {
        "elapsed_s": round(time.time() - t0, 2),
        "base_ref": base_ref,
        "seeds": seeds,
        "per_seed": per_seed,
        "total_scenarios": len(scenarios),
        "main": _summarize(res_main),
        "pr": _summarize(res_pr),
        "better_count": len(better),
        "worse_count": len(worse),
        "worse_samples": worse[:15],
        "better_samples": better[:5],
        "per_seed_summary": per_seed_summary,
    }


def main() -> int:
    if len(sys.argv) >= 3 and sys.argv[1] == "--worker":
        print(json.dumps(_run_suite_worker(Path(sys.argv[2]), sys.stdin.read())))
        return 0

    ap = argparse.ArgumentParser(description="Differential flatten fuzz test: current branch vs main.")
    ap.add_argument("--seeds", default=DEFAULT_SEEDS, help="Comma-separated integer seeds.")
    ap.add_argument("--per-seed", type=int, default=DEFAULT_PER_SEED, help="Scenarios per seed.")
    ap.add_argument("--base-ref", default=DEFAULT_BASE_REF, help="Git ref of baseline main.")
    ap.add_argument("--shards", type=int, default=4, help="Parallel worker shards per side.")
    ap.add_argument("--fault-profile", choices=("mixed", "single", "double", "persistent"), default="mixed", help="Fault injection profile.")
    args = ap.parse_args()

    seeds = [int(s.strip()) for s in args.seeds.split(",") if s.strip()]
    summary = run_comparison(
        seeds=seeds, per_seed=args.per_seed, base_ref=args.base_ref, shards=args.shards, fault_profile=args.fault_profile,
    )
    print(
        f"Elapsed: {summary['elapsed_s']}s | Base={summary['base_ref']} | "
        f"Seeds={summary['seeds']} x {summary['per_seed']} = {summary['total_scenarios']} scenarios"
    )
    print("MAIN:", summary["main"])
    print("PR  :", summary["pr"])
    print(f"PR better than main: {summary['better_count']} | PR worse than main: {summary['worse_count']}")
    for seed, row in summary["per_seed_summary"].items():
        print(f"  seed {seed}: MAIN={row['main']} | PR={row['pr']}")
    if summary["worse_samples"]:
        print("--- WORSE THAN MAIN ---")
        for row in summary["worse_samples"]:
            print(" ", row)
    return 1 if summary["worse_count"] > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
