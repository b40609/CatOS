"""Phase 1 Cut 2 tests: OkxDemoBroker (6 blockers + Opus R1 P1/P2 regressions), 3x3 Optimizer & Strategy Approval."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
import os
import sys
from pathlib import Path
import shutil
import tempfile
import unittest
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from catos_lite.api import create_lite_app
from catos_lite.broker import CATOS_ORDER_TAG, OrderResult, PaperBroker
from catos_lite.config import LitePortfolioConfig
from catos_lite.ledger import MarketSeriesStore
from catos_lite.okx_demo_broker import (
    DemoBrokerError,
    DemoCredentials,
    DemoExecutionStore,
    InstrumentSpec,
    OkxDemoApiError,
    OkxDemoBroker,
    align_carry_pair_orders,
    check_market_signal_freshness,
    execute_demo_rebalance,
    flatten_demo_account,
    preflight_demo_account,
    quantize_single_order,
    reconcile_unresolved_demo_orders,
    resolve_credentials_path,
    run_demo_min_roundtrip_test,
)
from catos_lite.optimizer import run_plateau_optimization
from catos_lite.reconciler import ReconcileConfig, RiskState, _execute_maker_chase, reconcile_targets
from catos_lite.strategies import TargetAllocation
from catos_lite.strategy_approval import StrategyApprovalLedger, _ast_static_audit, verify_folder_strategy

D = Decimal
ZERO = D("0")


class FakeOkxDemoSender:
    """Deterministic in-memory OKX v5 Demo simulator supporting fault injection (50004, stuck live, bills)."""

    def __init__(
        self,
        *,
        acct_lv: str = "2",
        pos_mode: str = "net_mode",
        perm: str = "read_only,trade",
        equity_usdt: str = "4961.14",
        fail_order_network: bool = False,
        post_only_50004_but_filled: bool = False,
        post_only_50004_unrecorded: bool = False,
        stuck_live_after_cancel: bool = False,
        spot_order_50124: bool = False,
    ):
        self.acct_lv = acct_lv
        self.pos_mode = pos_mode
        self.perm = perm
        self.equity_usdt = equity_usdt
        self.fail_order_network = fail_order_network
        self.post_only_50004_but_filled = post_only_50004_but_filled
        self.post_only_50004_unrecorded = post_only_50004_unrecorded
        self.stuck_live_after_cancel = stuck_live_after_cancel
        self.spot_order_50124 = spot_order_50124
        self.requests: list[dict] = []
        self.orders_by_cl: dict[str, dict] = {}
        self.pending_orders: list[dict] = []
        self.algo_orders: list[dict] = []
        self.positions_contracts: dict[str, Decimal] = {}
        self.spot_balances: dict[str, Decimal] = {}
        self.fills: list[dict] | None = None  # Explicit feed overrides for fault injection.
        self.trades: list[dict] = []
        self.by_oid: dict[str, dict] = {}
        self.order_query_50013 = False
        self.prices = {
            "BTC-USDT": "60000",
            "BTC-USDT-SWAP": "60000",
            "ETH-USDT-SWAP": "3200",
            "SOL-USDT-SWAP": "200",
            "XRP-USDT-SWAP": "1.20",
            "DOGE-USDT": "0.20",
            "DOGE-USDT-SWAP": "0.2001",
            "ADA-USDT-SWAP": "0.80",
            "LINK-USDT": "18.0",
            "LINK-USDT-SWAP": "18.01",
            "AVAX-USDT-SWAP": "35.0",
            "TRX-USDT-SWAP": "0.25",
            "BNB-USDT-SWAP": "650.0",
        }

    def _sync_trades(self):
        for row in self.orders_by_cl.values():
            oid = row.setdefault("ordId", str(101 + len(self.by_oid)))
            self.by_oid[oid] = row
            delta = D(row.get("accFillSz") or 0) - D(row.get("_reported") or 0)
            if delta <= ZERO:
                continue
            row["_reported"] = row["accFillSz"]
            n = str(10001 + len(self.trades))
            self.trades.append(dict(
                instId=row["instId"], clOrdId=row["clOrdId"], ordId=oid, side=row["side"], tradeId=n,
                billId=n, fillSz=str(delta), fillPx=row["avgPx"], fee=row["fee"], feeCcy=row["feeCcy"],
            ))

    def send(self, method: str, target: str, headers: dict[str, str], body: bytes) -> tuple[int, bytes]:
        assert headers.get("x-simulated-trading") == "1", f"Missing simulated header: {headers}"
        payload = json.loads(body.decode("utf-8")) if body else {}
        self.requests.append({"method": method, "target": target, "headers": dict(headers), "payload": payload})

        path = target.split("?", 1)[0]
        if path == "/api/v5/account/config":
            return 200, json.dumps(
                {
                    "code": "0",
                    "msg": "",
                    "data": [
                        {
                            "label": "catOSv1_Demo_Mock",
                            "acctLv": self.acct_lv,
                            "posMode": self.pos_mode,
                            "perm": self.perm,
                            "uid": "99991234",
                            "level": "Lv1",
                        }
                    ],
                }
            ).encode()

        if path == "/api/v5/public/funding-rate":
            iid = target.split("instId=")[1].split("&")[0] if "instId=" in target else "BTC-USDT-SWAP"
            return 200, json.dumps({
                "code": "0",
                "msg": "",
                "data": [{
                    "instId": iid,
                    "fundingRate": "0.0001",
                    "fundingTime": "1797600000000",
                    "nextFundingTime": "1797628800000",
                }],
            }).encode()

        if path == "/api/v5/public/instruments":
            if "instType=SPOT" in target:
                rows = [
                    {"instId": "BTC-USDT", "lotSz": "0.00001", "minSz": "0.00001", "tickSz": "0.1", "state": "live"},
                    {"instId": "DOGE-USDT", "lotSz": "1", "minSz": "1", "tickSz": "0.00001", "state": "live"},
                    {"instId": "LINK-USDT", "lotSz": "0.01", "minSz": "0.01", "tickSz": "0.001", "state": "live"},
                ]
            else:
                rows = [
                    {"instId": "BTC-USDT-SWAP", "ctVal": "0.01", "lotSz": "0.01", "minSz": "0.01", "tickSz": "0.1", "state": "live"},
                    {"instId": "ETH-USDT-SWAP", "ctVal": "0.1", "lotSz": "0.1", "minSz": "0.1", "tickSz": "0.01", "state": "live"},
                    {"instId": "SOL-USDT-SWAP", "ctVal": "1", "lotSz": "0.1", "minSz": "0.1", "tickSz": "0.01", "state": "live"},
                    {"instId": "XRP-USDT-SWAP", "ctVal": "100", "lotSz": "1", "minSz": "1", "tickSz": "0.0001", "state": "live"},
                    {"instId": "DOGE-USDT-SWAP", "ctVal": "1000", "lotSz": "1", "minSz": "1", "tickSz": "0.00001", "state": "live"},
                    {"instId": "ADA-USDT-SWAP", "ctVal": "100", "lotSz": "1", "minSz": "1", "tickSz": "0.0001", "state": "live"},
                    {"instId": "LINK-USDT-SWAP", "ctVal": "1", "lotSz": "1", "minSz": "1", "tickSz": "0.001", "state": "live"},
                    {"instId": "AVAX-USDT-SWAP", "ctVal": "1", "lotSz": "1", "minSz": "1", "tickSz": "0.01", "state": "live"},
                    {"instId": "TRX-USDT-SWAP", "ctVal": "1000", "lotSz": "1", "minSz": "1", "tickSz": "0.00001", "state": "live"},
                    {"instId": "BNB-USDT-SWAP", "ctVal": "0.01", "lotSz": "1", "minSz": "1", "tickSz": "0.1", "state": "live"},
                ]
            return 200, json.dumps({"code": "0", "msg": "", "data": rows}).encode()

        if path == "/api/v5/market/tickers" or path == "/api/v5/market/ticker":
            if path == "/api/v5/market/ticker":
                iid = target.split("instId=")[1].split("&")[0]
                px = self.prices.get(iid, "10")
                return 200, json.dumps({"code": "0", "data": [{"instId": iid, "bidPx": px, "askPx": px, "last": px}]}).encode()
            rows = [{"instId": k, "last": v} for k, v in self.prices.items()]
            return 200, json.dumps({"code": "0", "data": rows}).encode()

        if path == "/api/v5/account/balance":
            details = [
                {
                    "ccy": "USDT",
                    "eq": self.equity_usdt,
                    "cashBal": self.equity_usdt,
                    "availBal": self.equity_usdt,
                    "availEq": self.equity_usdt,
                    "eqUsd": self.equity_usdt,
                    "frozenBal": "0",
                }
            ]
            for coin, qty in self.spot_balances.items():
                if qty > ZERO:
                    details.append(
                        {"ccy": coin, "eq": str(qty), "cashBal": str(qty), "availBal": str(qty), "eqUsd": "50"}
                    )
            return 200, json.dumps({"code": "0", "data": [{"totalEq": self.equity_usdt, "details": details}]}).encode()

        if path == "/api/v5/account/positions":
            rows = [
                {"instId": k, "pos": str(v), "markPx": self.prices.get(k, "10")}
                for k, v in self.positions_contracts.items()
                if v != ZERO
            ]
            return 200, json.dumps({"code": "0", "data": rows}).encode()

        if path == "/api/v5/trade/orders-pending":
            return 200, json.dumps({"code": "0", "data": list(self.pending_orders)}).encode()

        if path == "/api/v5/trade/orders-algo-pending":
            rows = [a for a in self.algo_orders if f"ordType={a.get('ordType', 'conditional')}" in target]
            return 200, json.dumps({"code": "0", "data": rows}).encode()

        if path == "/api/v5/account/bills":
            return 200, json.dumps(
                {
                    "code": "0",
                    "data": [
                        {
                            "billId": "bill_001",
                            "ts": "1733097600000",
                            "instId": "DOGE-USDT-SWAP",
                            "ccy": "USDT",
                            "pnl": "0.1842",
                            "balChg": "0.1842",
                            "fee": "0",
                            "subType": "173",
                        }
                    ],
                }
            ).encode()

        if path == "/api/v5/account/set-leverage":
            return 200, json.dumps({"code": "0", "data": [payload]}).encode()

        if path == "/api/v5/trade/order" and method == "POST":
            if self.fail_order_network:
                raise ConnectionResetError("simulated_disconnect")
            iid = payload["instId"]
            side = payload["side"]
            sz = D(payload["sz"])
            cl_id = payload["clOrdId"]
            ord_type = payload.get("ordType", "market")
            if cl_id in self.orders_by_cl:
                if self.orders_by_cl[cl_id]["state"] in ("live", "partially_filled"):
                    return 200, json.dumps({"code": "1", "data": [{"sCode": "51016", "clOrdId": cl_id}]}).encode()
                self._sync_trades()
            oid = str(101 + len(self.by_oid))

            if self.spot_order_50124 and not iid.endswith("-SWAP"):
                return 200, json.dumps({
                    "code": "1", "msg": "All operations failed",
                    "data": [{"clOrdId": cl_id, "sCode": "50124", "sMsg": "This API Key does not have trading permission for the market"}],
                }).encode()

            if ord_type == "post_only" and self.post_only_50004_unrecorded:
                return 400, json.dumps({"code": "50004", "msg": "Endpoint request timeout", "data": []}).encode()

            if ord_type == "post_only" and self.stuck_live_after_cancel:
                self.orders_by_cl[cl_id] = self.by_oid[oid] = {
                    "ordId": oid, "instId": iid,
                    "clOrdId": cl_id,
                    "side": side,
                    "state": "live",
                    "accFillSz": "0",
                    "avgPx": "0",
                    "fee": "0",
                    "feeCcy": "USDT",
                }
                return 200, json.dumps({"code": "0", "data": [{"clOrdId": cl_id, "ordId": oid, "sCode": "0", "sMsg": ""}]}).encode()

            if iid.endswith("-SWAP"):
                delta = sz if side == "buy" else -sz
                self.positions_contracts[iid] = self.positions_contracts.get(iid, ZERO) + delta
            else:
                coin = iid.split("-")[0]
                delta = sz if side == "buy" else -sz
                self.spot_balances[coin] = max(ZERO, self.spot_balances.get(coin, ZERO) + delta)

            self.orders_by_cl[cl_id] = self.by_oid[oid] = {
                "ordId": oid, "instId": iid,
                "clOrdId": cl_id,
                "side": side,
                "state": "filled",
                "accFillSz": str(sz),
                "avgPx": "200" if "SOL" in iid else ("0.2001" if "DOGE" in iid else "60000"),
                "fee": "-0.05",
                "feeCcy": "USDT",
            }
            if ord_type == "post_only" and self.post_only_50004_but_filled:
                # Order actually filled on exchange, yet gateway returned 50004 timeout!
                return 400, json.dumps({"code": "50004", "msg": "Endpoint request timeout", "data": []}).encode()
            return 200, json.dumps({"code": "0", "data": [{"clOrdId": cl_id, "ordId": oid, "sCode": "0", "sMsg": ""}]}).encode()

        if path == "/api/v5/trade/fills":
            query = {k: v[0] for k, v in parse_qs(urlsplit(target).query).items()}
            if self.fills is None:
                self._sync_trades()
            rows = self.trades if self.fills is None else self.fills
            rows = [dict(r, billId=r.get("billId", str(i))) for i, r in enumerate(rows, 1)
                    if all(r[k] == query[k] for k in ("instId", "ordId") if k in query)
                    and query.get("instType", "SWAP" if r["instId"].endswith("-SWAP") else "SPOT")
                    == ("SWAP" if r["instId"].endswith("-SWAP") else "SPOT")]
            rows = sorted(rows, key=lambda r: int(r["billId"]), reverse=True)
            rows = [r for r in rows if ("after" not in query or int(r["billId"]) < int(query["after"]))
                    and ("before" not in query or int(r["billId"]) > int(query["before"]))]
            return 200, json.dumps({"code": "0", "data": rows[:min(100, int(query.get("limit", 100)))]}).encode()

        if path == "/api/v5/trade/order" and method == "GET" and self.order_query_50013:
            return 429, json.dumps({"code": "50013", "msg": "Systems are busy. Please try again later.", "data": []}).encode()

        if path == "/api/v5/trade/order" and method == "GET":
            query = parse_qs(urlsplit(target).query)
            row = (self.by_oid.get(query["ordId"][0]) if "ordId" in query
                   else self.orders_by_cl.get(query["clOrdId"][0]))
            if not row or row["instId"] != query["instId"][0]:
                return 200, json.dumps({"code": "51603", "msg": "Order does not exist", "data": []}).encode()
            return 200, json.dumps({"code": "0", "data": [{k: v for k, v in row.items() if not k.startswith("_")}]}).encode()

        if path == "/api/v5/trade/cancel-order":
            return 200, json.dumps({"code": "0", "data": [{"sCode": "0"}]}).encode()

        return 404, b"{}"


def _fresh_real_snapshot(store: MarketSeriesStore) -> dict:
    """Clone snapshot stamped as fresh okx_live_refreshed for deterministic unit tests."""
    snap = dict(store.snapshot_at(store.default_paper_start_index()))
    snap["source"] = "okx_live_refreshed"
    snap["as_of_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return snap


class CatOSLiteCut2Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.synth_store = MarketSeriesStore(data_dir=Path("__nonexistent_dir_for_synth__"))

    def test_quantization_and_small_account_paired_carry_rounding_and_zero_double_floor(self):
        btc_spot = InstrumentSpec("BTC-USDT", "SPOT", D("1"), D("0.00001"), D("0.00001"), D("0.1"))
        btc_swap_int = InstrumentSpec("BTC-USDT-SWAP", "SWAP", D("0.01"), D("1"), D("1"), D("0.1"))
        btc_swap_frac = InstrumentSpec("BTC-USDT-SWAP", "SWAP", D("0.01"), D("0.01"), D("0.01"), D("0.1"))

        # 500 U small account vs integer contract -> rejected (no naked spot)
        q_sp, q_sw, ok_btc, reason = align_carry_pair_orders(
            btc_spot, btc_swap_int, target_notional_usdt=D("33"), spot_px=D("90000"), swap_px=D("90010")
        )
        self.assertFalse(ok_btc)
        self.assertEqual(q_sp.okx_sz, ZERO)
        self.assertIn("below_min_sz", reason)

        # P2-1 regression: exact_notional_usdt / px MUST NOT double-floor 0.55 contracts down to 0.54!
        q_sp2, q_sw2, ok2, _ = align_carry_pair_orders(
            btc_spot, btc_swap_frac, target_notional_usdt=D("330.34"), spot_px=D("59629.09"), swap_px=D("59629.09")
        )
        self.assertTrue(ok2)
        self.assertEqual(q_sw2.okx_sz, D("0.55"))
        # Simulate reconciler dividing exact_notional_usdt back by price and quantizing again
        re_base = q_sw2.exact_notional_usdt / D("59629.09")
        q_re = quantize_single_order(btc_swap_frac, re_base, D("59629.09"))
        self.assertEqual(q_re.okx_sz, D("0.55"), msg="Double-flooring lost a contract step!")

    def test_p1_1_persistent_taipei_daily_loss_latch_blocks_increases_after_20pct_drop(self):
        """Opus R1 P1-1 regression: equity drop from 4961 -> 2500 on same Taipei day MUST latch & block all increases."""
        creds = DemoCredentials("K1", "S1", "P1")
        sender = FakeOkxDemoSender(equity_usdt="4961.14")
        sender.positions_contracts["ETH-USDT-SWAP"] = D("10")  # pre-existing +1 ETH so reduction can be observed
        broker = OkxDemoBroker(creds, sender=sender, post_only_wait_s=0.0)
        snap = _fresh_real_snapshot(self.synth_store)
        now = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)  # Taipei 2026-12-02 18:00
        snap["as_of_utc"] = "2026-12-02"

        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td))
            # Register pre-existing +1 ETH (10 contracts * 0.1 ctVal) as legitimately owned by this engine
            store.record_order(
                OrderResult("owned_eth_init_1", "ETH-USDT-SWAP", "buy", "market", D("1"), D("1"), D("3200"), ZERO, "FILLED")
            )
            # 2026-12-08 R2-B2 fixture correction (input only, no assertion changed): a dry run is now strictly
            # read-only and no longer persists the Taipei-day baseline, so the baseline is fixed the way production
            # fixes it, by a persisting account observation (the 5-minute monitor), before the two dry runs.
            store.get_or_update_risk_state(
                D("4961.14"),
                disaster_daily_loss_pct=LitePortfolioConfig().disaster_daily_loss_pct,
                hard_daily_loss_pct=LitePortfolioConfig().hard_daily_loss_pct,
                now_utc=now,
            )
            r1 = execute_demo_rebalance(broker, store, config=LitePortfolioConfig(), market_snap=snap, dry_run=True, now_utc=now)
            self.assertFalse(r1["disaster_latched"])
            self.assertEqual(r1["taipei_day"], "2026-12-02")
            self.assertEqual(r1["day_baseline_equity_usdt"], "4961.14")

            # Same Taipei day, equity plunges -49.6% to 2500 -> MUST latch and plan ZERO increases!
            sender.equity_usdt = "2500.00"
            r2 = execute_demo_rebalance(broker, store, config=LitePortfolioConfig(), market_snap=snap, dry_run=True, now_utc=now)
            self.assertTrue(r2["disaster_latched"])
            increases = [p for p in r2["planned_orders"] if not p["is_reduce"]]
            self.assertEqual(len(increases), 0, msg=f"Disaster latch leaked increase orders: {increases}")

    def test_p1_2_and_p2_2_50004_timeout_and_stuck_live_cancel_never_double_fill(self):
        """Opus R1 P1-2 & P2-2 regressions: 50004 timeout queries clOrdId first (no double-fill) and stuck LIVE halts."""
        creds = DemoCredentials("K1", "S1", "P1")

        # Case A: Gateway returned 50004 timeout, but exchange DID fill 10 SOL -> query finds FILLED, pos stays 10 (NOT 20!)
        s_filled = FakeOkxDemoSender(post_only_50004_but_filled=True)
        b_filled = OkxDemoBroker(creds, sender=s_filled, post_only_wait_s=0.0)
        ords_a, halted_a, _ = _execute_maker_chase(
            b_filled, inst_id="SOL-USDT-SWAP", side="buy", qty=D("10"), exec_mode="MAKER_CHASE",
            reduce_only=False, run_key="r2a", leg_tag="t1"
        )
        self.assertFalse(halted_a)
        self.assertEqual(len(ords_a), 1)
        self.assertEqual(ords_a[0].state, "FILLED")
        self.assertEqual(s_filled.positions_contracts["SOL-USDT-SWAP"], D("10"))

        # Case B: Gateway returned 50004 timeout and order NOT found on query -> UNKNOWN & HALTED, zero market resend!
        s_unk = FakeOkxDemoSender(post_only_50004_unrecorded=True)
        b_unk = OkxDemoBroker(creds, sender=s_unk, post_only_wait_s=0.0)
        ords_b, halted_b, _ = _execute_maker_chase(
            b_unk, inst_id="SOL-USDT-SWAP", side="buy", qty=D("10"), exec_mode="MAKER_CHASE",
            reduce_only=False, run_key="r2b", leg_tag="t1"
        )
        self.assertTrue(halted_b)
        self.assertEqual(ords_b[-1].state, "UNKNOWN")
        self.assertEqual(s_unk.positions_contracts.get("SOL-USDT-SWAP", ZERO), ZERO)

        # Case C (P2-2): Post-only stays LIVE even after cancel -> cancel returns UNKNOWN, halted=True, NO chase!
        s_live = FakeOkxDemoSender(stuck_live_after_cancel=True)
        b_live = OkxDemoBroker(creds, sender=s_live, post_only_wait_s=0.0, sleep=lambda _: None)
        ords_c, halted_c, reason_c = _execute_maker_chase(
            b_live, inst_id="SOL-USDT-SWAP", side="buy", qty=D("10"), exec_mode="MAKER_CHASE",
            reduce_only=False, run_key="r2c", leg_tag="t1"
        )
        self.assertTrue(halted_c)
        self.assertIn("unconfirmed_cancel", reason_c)
        self.assertEqual(s_live.positions_contracts.get("SOL-USDT-SWAP", ZERO), ZERO)

    def test_p1_3_stress_gate_scales_or_runs_reduce_only_and_never_blocks_reductions(self):
        """Opus R1 P1-3 regression: when 1x leverage exceeds USDT IM pool, reductions MUST proceed & capital scales cleanly."""
        creds = DemoCredentials("K1", "S1", "P1")
        sender = FakeOkxDemoSender(equity_usdt="4961.14")
        sender.positions_contracts["ETH-USDT-SWAP"] = D("10")  # +1 ETH long (~3200 U) that needs reduction
        broker = OkxDemoBroker(creds, td_mode="cross", contract_leverage=D("1"), sender=sender, post_only_wait_s=0.0)
        snap = _fresh_real_snapshot(self.synth_store)
        cfg_1x = LitePortfolioConfig(contract_leverage=D("1"), directional_multiplier=D("5.00"))

        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td))
            store.record_order(
                OrderResult("owned_eth_init_2", "ETH-USDT-SWAP", "buy", "market", D("1"), D("1"), D("3200"), ZERO, "FILLED")
            )
            res = execute_demo_rebalance(broker, store, config=cfg_1x, market_snap=snap, dry_run=True)
            self.assertTrue(res["ok"])
            # Either scaled down cleanly OR ran reduce-only — NEVER empty zero-reduction freeze!
            self.assertTrue(res["stress_scaled_factor"] is not None or res["stress_reduce_only"])
            eth_reduces = [p for p in res["planned_orders"] if p["inst_id"] == "ETH-USDT-SWAP" and p["is_reduce"]]
            self.assertGreaterEqual(len(eth_reduces), 1, msg=f"ETH reduction was wrongly blocked: {res}")

    def test_p1_4_rejects_synthetic_fallback_and_stale_offline_signals(self):
        """Opus R1 P1-4 regression: synthetic_fallback or stale > 2 days signals MUST be refused for Demo."""
        synth_snap = self.synth_store.snapshot_at(self.synth_store.default_paper_start_index())
        ok_s, msg_s = check_market_signal_freshness(synth_snap)
        self.assertFalse(ok_s)
        self.assertIn("synthetic_fallback", msg_s)

        stale_snap = _fresh_real_snapshot(self.synth_store)
        stale_snap["as_of_utc"] = "2026-11-20"
        ok_st, msg_st = check_market_signal_freshness(
            stale_snap, now_utc=datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc), max_stale_days=2
        )
        self.assertFalse(ok_st)
        self.assertIn("過期", msg_st)

        creds = DemoCredentials("K1", "S1", "P1")
        broker = OkxDemoBroker(creds, sender=FakeOkxDemoSender(), post_only_wait_s=0.0)
        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td))
            with self.assertRaises(DemoBrokerError):
                execute_demo_rebalance(broker, store, config=LitePortfolioConfig(), market_snap=synth_snap, dry_run=True)

    def test_demo_broker_invariants_headers_spot_tgtccy_preflight_bills_total_and_roundtrip(self):
        creds = DemoCredentials("FAKEKEY123", "FAKESECRET456", "FAKEPASS789")
        self.assertNotIn("FAKEKEY123", repr(creds))
        self.assertNotIn("FAKESECRET456", repr(creds))

        sender = FakeOkxDemoSender()
        broker = OkxDemoBroker(creds, td_mode="cross", contract_leverage=D("3"), sender=sender, post_only_wait_s=0.0)

        with self.assertRaises(DemoBrokerError):
            broker._request("POST", "/api/v5/asset/withdrawal", payload={"ccy": "USDT"})

        pf = preflight_demo_account(broker, LitePortfolioConfig())
        self.assertTrue(pf["ready_to_trade"], msg=str(pf["blockers"]))
        self.assertEqual(pf["equity_usdt"], "4961.14")
        # Default carry is off (0%): preflight must not emit bogus carry min-lot warnings.
        self.assertEqual(pf["carry_feasibility"], [])
        self.assertFalse(any("無法滿足雙腿最小張數" in w for w in pf["warnings"]), pf["warnings"])

        bad_sender = FakeOkxDemoSender(acct_lv="1", perm="read_only,trade,withdraw")
        bad_broker = OkxDemoBroker(creds, sender=bad_sender, post_only_wait_s=0.0)
        pf_bad = preflight_demo_account(bad_broker, LitePortfolioConfig())
        self.assertFalse(pf_bad["ready_to_trade"])
        self.assertTrue(any("提幣" in b for b in pf_bad["blockers"]))
        self.assertTrue(any("acctLv=2" in b for b in pf_bad["blockers"]))

        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td))
            broker.bind_store(store)
            rt = run_demo_min_roundtrip_test(broker, store, inst_id="DOGE-USDT-SWAP")
            self.assertTrue(rt["ok"])
            self.assertEqual(D(rt["final_position_base"]), ZERO)

            sp_res = broker.place_market(inst_id="DOGE-USDT", side="buy", qty=D("1000"), cl_ord_id="spbuytest0001")
            self.assertEqual(sp_res.state, "FILLED")
            order_reqs = [r for r in sender.requests if r["target"] == "/api/v5/trade/order" and r["method"] == "POST"]
            self.assertEqual(order_reqs[-1]["payload"]["tgtCcy"], "base_ccy")
            self.assertEqual(order_reqs[-1]["payload"]["tdMode"], "cash")
            self.assertEqual(order_reqs[-1]["payload"]["tag"], CATOS_ORDER_TAG)

            # P2-3 regression: total_funding_reconciled_usdt sums ALL rows, NOT just LIMIT N!
            many_bills = [
                {"bill_id": f"b{i}", "ts_ms": 1733097600000 + i, "inst_id": "DOGE-USDT-SWAP", "ccy": "USDT", "pnl": "1.0", "bal_chg": "1.0", "fee": "0"}
                for i in range(5)
            ]
            self.assertEqual(store.sync_funding_bills(many_bills), 5)
            self.assertEqual(store.sync_funding_bills(many_bills), 0)
            hist = store.get_history(limit=2)
            self.assertEqual(len(hist["funding_bills"]), 2)
            self.assertEqual(hist["total_funding_bills_count"], 5)
            self.assertEqual(D(hist["total_funding_reconciled_usdt"]), D("5.000000"))

            broker.place_market(inst_id="DOGE-USDT-SWAP", side="sell", qty=D("1000"), cl_ord_id="swshort001")
            fl = flatten_demo_account(broker, store)
            self.assertTrue(fl["ok"])
            self.assertEqual(fl["remaining_positions"], {})
            fl_insts = [o["inst_id"] for o in fl["executed_orders"]]
            self.assertEqual(fl_insts[0], "DOGE-USDT-SWAP")
            self.assertEqual(fl_insts[-1], "DOGE-USDT")

        net_sender = FakeOkxDemoSender(fail_order_network=True)
        net_broker = OkxDemoBroker(creds, sender=net_sender, post_only_wait_s=0.0)
        unk = net_broker.place_market(inst_id="DOGE-USDT-SWAP", side="buy", qty=D("1000"), cl_ord_id="netunk001")
        self.assertEqual(unk.state, "UNKNOWN")

    def test_spot_permission_50124_is_definite_reject_and_unblocks_legacy_unknown(self):
        """2026-12-03 Demo 實測：主線金鑰沒有現貨交易權限回 50124，不能卡成 UNKNOWN 擋住之後的調倉。"""
        creds = DemoCredentials("K1", "S1", "P1")
        sender = FakeOkxDemoSender(spot_order_50124=True)
        broker = OkxDemoBroker(creds, sender=sender, post_only_wait_s=0.0)
        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td) / "work")
            broker.bind_store(store)
            res = broker.place_post_only(
                inst_id="BTC-USDT", side="buy", qty=D("0.003"), price=D("90000"), cl_ord_id="mkrperm001"
            )
            self.assertEqual(res.state, "CANCELED")
            self.assertIn("50124", res.reason)
            mres = broker.place_market(inst_id="BTC-USDT", side="buy", qty=D("0.003"), cl_ord_id="mktperm001")
            self.assertEqual(mres.state, "REJECTED")
            self.assertEqual(store.get_unresolved_orders(), [])

            # Ledger rows written before this fix (UNKNOWN + ambiguous_submit:50124) resolve on the next reconcile
            store.record_order(
                OrderResult(
                    "mkrlegacy01", "BTC-USDT", "buy", "post_only", D("0.003"), ZERO, ZERO, ZERO, "UNKNOWN",
                    reason="ambiguous_submit:50124:This API Key does not have trading permission for the market",
                )
            )
            self.assertEqual(reconcile_unresolved_demo_orders(broker, store), [])
            self.assertEqual(store.get_unresolved_orders(), [])

            # Real OKX answers the order query with 51603 (order does not exist) instead of an empty list
            store.record_order(
                OrderResult(
                    "mkrlegacy02", "BTC-USDT", "buy", "post_only", D("0.003"), ZERO, ZERO, ZERO, "UNKNOWN",
                    reason="ambiguous_submit:50124:This API Key does not have trading permission for the market",
                )
            )
            real_get_order = broker.get_order

            def _raise_51603(*, inst_id, cl_ord_id):
                raise OkxDemoApiError("51603", "Order does not exist", http_status=200, outer_code="1", s_code="51603")

            broker.get_order = _raise_51603
            try:
                self.assertEqual(reconcile_unresolved_demo_orders(broker, store), [])
            finally:
                broker.get_order = real_get_order
            self.assertEqual(store.get_unresolved_orders(), [])

            # Other UNKNOWN orders that OKX cannot find stay unresolved (never assumed rejected)
            store.record_order(
                OrderResult("mkrother001", "BTC-USDT", "buy", "post_only", D("0.003"), ZERO, ZERO, ZERO, "UNKNOWN",
                            reason="ambiguous_submit:50004:Endpoint request timeout")
            )
            self.assertEqual(len(reconcile_unresolved_demo_orders(broker, store)), 1)

    def test_ambiguous_submit_confirms_full_fill_from_fills_in_same_run(self):
        """2026-12-03 Demo：送單與查單都回錯誤但成交紀錄已有整筆 -> 當輪記 FILLED；只有部分成交仍是 UNKNOWN。"""
        creds = DemoCredentials("K1", "S1", "P1")
        sender = FakeOkxDemoSender(post_only_50004_unrecorded=True)
        sender.order_query_50013 = True
        sleeps: list[float] = []
        broker = OkxDemoBroker(creds, sender=sender, post_only_wait_s=0.0, sleep=sleeps.append)
        sender.fills = [{"instId": "DOGE-USDT-SWAP", "clOrdId": "mkrsubmit01", "side": "sell", "ordId": "301", "tradeId": "1", "fillSz": "10",
                         "fillPx": "0.2", "fee": "-0.4", "feeCcy": "USDT"}]
        res = broker.place_post_only(
            inst_id="DOGE-USDT-SWAP", side="sell", qty=D("10000"), price=D("0.2"), cl_ord_id="mkrsubmit01"
        )
        self.assertEqual((res.state, res.filled_qty, res.reason), ("FILLED", D("10000"), "confirmed_by_fills"))

        sender.fills = [{"instId": "DOGE-USDT-SWAP", "clOrdId": "mkrsubmit02", "side": "sell", "ordId": "301", "tradeId": "2", "fillSz": "4",
                         "fillPx": "0.2", "fee": "-0.16", "feeCcy": "USDT"}]
        res = broker.place_post_only(
            inst_id="DOGE-USDT-SWAP", side="sell", qty=D("10000"), price=D("0.2"), cl_ord_id="mkrsubmit02"
        )
        self.assertEqual(res.state, "UNKNOWN")
        self.assertEqual((res.filled_qty, res.fee_usdt), (D("4000"), D(".16")))
        self.assertEqual(sleeps.count(1.0), 2)

    def test_unknown_resolved_from_fills_when_order_query_is_busy(self):
        """2026-12-03 Demo 實測：送單回 50013、之後查單一直 50013，但成交紀錄已有整筆成交 -> 照成交記 FILLED。"""
        creds = DemoCredentials("K1", "S1", "P1")
        sender = FakeOkxDemoSender()
        broker = OkxDemoBroker(creds, sender=sender, post_only_wait_s=0.0)
        sender.order_query_50013 = True
        old_ts = (datetime.now(timezone.utc) - timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with tempfile.TemporaryDirectory() as td:
            store = DemoExecutionStore(Path(td) / "work")

            def _unknown(cid, qty="10000", ts=None):
                store.record_order(
                    OrderResult(cid, "DOGE-USDT-SWAP", "sell", "post_only", D(qty), ZERO, ZERO, ZERO, "UNKNOWN",
                                reason="OKX Demo 回應錯誤 50013：Systems are busy. Please try again later.")
                )
                if ts:
                    with store._connect() as conn:
                        conn.execute("UPDATE demo_orders SET ts_utc = ? WHERE cl_ord_id = ?", (ts, cid))

            # 1) Fully filled per /trade/fills -> FILLED with size, average price and fee (any age)
            _unknown("mkrbusy001", "10000")
            sender.fills = [
                {"instId": "DOGE-USDT-SWAP", "clOrdId": "mkrbusy001", "side": "sell", "ordId": "301", "tradeId": "3", "fillSz": "6", "fillPx": "0.2",
                 "fee": "-0.024", "feeCcy": "USDT"},
                {"instId": "DOGE-USDT-SWAP", "clOrdId": "mkrbusy001", "side": "sell", "ordId": "301", "tradeId": "4", "fillSz": "4", "fillPx": "0.21",
                 "fee": "-0.0168", "feeCcy": "USDT"},
                {"instId": "DOGE-USDT-SWAP", "clOrdId": "someoneelse", "side": "buy", "ordId": "301", "tradeId": "5", "fillSz": "99", "fillPx": "0.2",
                 "fee": "-1", "feeCcy": "USDT"},
            ]
            self.assertEqual(reconcile_unresolved_demo_orders(broker, store), [])
            with store._connect() as conn:
                row = conn.execute("SELECT * FROM demo_orders WHERE cl_ord_id = 'mkrbusy001'").fetchone()
            self.assertEqual(row["state"], "FILLED")
            self.assertEqual(D(row["filled_qty"]), D("10000"))
            self.assertEqual(D(row["avg_px"]), D("0.204"))
            self.assertEqual(D(row["fee_usdt"]), D("0.0408"))
            self.assertEqual(row["reason"], "confirmed_by_fills")

            # 2) Fresh order with no fills stays UNKNOWN (fills may not have propagated yet)
            sender.fills = []
            _unknown("mkrbusy002")
            self.assertEqual(len(reconcile_unresolved_demo_orders(broker, store)), 1)

            # 3) Still pending on OKX -> stays UNKNOWN even when old
            _unknown("mkrbusy003", ts=old_ts)
            sender.pending_orders = [{"instId": "DOGE-USDT-SWAP", "clOrdId": "mkrbusy003", "state": "live"}]
            self.assertEqual(len(reconcile_unresolved_demo_orders(broker, store)), 2)
            sender.pending_orders = []

            # 4) Old, not pending, partial fill -> PARTIAL keeping the 3000 filled
            sender.fills = [{"instId": "DOGE-USDT-SWAP", "clOrdId": "mkrbusy003", "side": "sell", "ordId": "301", "tradeId": "6", "fillSz": "3",
                             "fillPx": "0.2", "fee": "-0.012", "feeCcy": "USDT"}]
            self.assertEqual(len(reconcile_unresolved_demo_orders(broker, store)), 2)
            with store._connect() as conn:
                row = conn.execute("SELECT * FROM demo_orders WHERE cl_ord_id = 'mkrbusy003'").fetchone()
            self.assertEqual((row["state"], D(row["filled_qty"])), ("PARTIAL", D("3000")))

            # 5) Old, not pending, no fills -> still unconfirmed
            sender.fills = []
            with store._connect() as conn:
                conn.execute("UPDATE demo_orders SET ts_utc = ? WHERE cl_ord_id = 'mkrbusy002'", (old_ts,))
            self.assertEqual(len(reconcile_unresolved_demo_orders(broker, store)), 2)
            with store._connect() as conn:
                row = conn.execute("SELECT * FROM demo_orders WHERE cl_ord_id = 'mkrbusy002'").fetchone()
            self.assertEqual((row["state"], D(row["filled_qty"]), row["reason"]), ("UNKNOWN", ZERO, "OKX Demo 回應錯誤 50013：Systems are busy. Please try again later."))

            # 6) A full fills page is not conclusive for partial/empty answers
            _unknown("mkrbusy004", ts=old_ts)
            sender.fills = [{"instId": "DOGE-USDT-SWAP", "clOrdId": f"x{i}", "side": "buy", "ordId": "301", "tradeId": "7", "fillSz": "1", "fillPx": "0.2",
                             "fee": "0", "feeCcy": "USDT"} for i in range(100)]
            self.assertEqual(len(reconcile_unresolved_demo_orders(broker, store)), 3)

    def test_carry_and_directional_overlap_on_same_swap_nets_accurately(self):
        pb = PaperBroker(prices={"BTC-USDT": D("90000"), "BTC-USDT-SWAP": D("90000")}, initial_cash_usdt=D("5000"))
        targets = [
            TargetAllocation("BTC-USDT", D("330"), "MAKER_CHASE", "carry_3_spot_swap"),
            TargetAllocation("BTC-USDT-SWAP", D("-330"), "MAKER_CHASE", "carry_3_spot_swap"),
            TargetAllocation("BTC-USDT-SWAP", D("1200"), "TAKER", "directional_3core"),
        ]
        out = reconcile_targets(
            pb,
            targets,
            config=ReconcileConfig(run_key="ovlp1", dry_run=False),
            risk_state=RiskState(taipei_day="2026-12-02", day_baseline_equity=D("5000")),
        )
        self.assertFalse(out.halted)
        snap = pb.get_snapshot()
        self.assertAlmostEqual(float(snap.positions_qty["BTC-USDT"] * D("90000")), 330.0, delta=2.0)
        self.assertAlmostEqual(float(snap.positions_qty["BTC-USDT-SWAP"] * D("90000")), 870.0, delta=2.0)

    def test_plateau_optimizer_outputs_3x3_surface_and_draft_only(self):
        out = run_plateau_optimization(
            self.synth_store,
            strategy_id="core_tsmom_1d",
            initial_capital_usdt=D("1000"),
            lookback_days=90,
        )
        self.assertEqual(out["strategy_id"], "core_tsmom_1d")
        self.assertEqual(out["total_cells"], 16)
        self.assertIn("plateau_sharpe", out["best_cell"])
        self.assertIn("directional_multiplier", out["draft_patch"])

    def test_p2_6_allowlist_ast_blocks_all_opus_escape_vectors_and_subprocess_verify_passes(self):
        """Opus R1 P2-6 regression: builtins/io/__builtins__/__float__ all rejected by allowlist AST."""
        escape_payloads = [
            "import builtins\nx = builtins.open('C:/x')",
            "import io\nx = io.open('C:/x')\n",
            "x = __builtins__['ev'+'al']('1')\n",
            "from decimal import Decimal\nx = Decimal(1).__float__()\n",
            "import os\n",
            "from catos.okx_demo import connect\n",
            "import catos.okx_demo\n",
            "import catos.kill_switch as ks\n",
        ]
        for code in escape_payloads:
            issues = _ast_static_audit(code)
            self.assertGreater(len(issues), 0, msg=f"Escape vector bypassed allowlist AST: {code!r}")

        # Official core-tsmom-1d runs in isolated child subprocess & passes 0-mismatch restart check!
        ver_ok = verify_folder_strategy(Path.cwd(), "core-tsmom-1d", self.synth_store)
        self.assertTrue(ver_ok["static_ok"], msg=str(ver_ok))
        self.assertTrue(ver_ok["restart_consistent"], msg=str(ver_ok))
        self.assertEqual(ver_ok["mismatch_count"], 0)
        self.assertGreaterEqual(ver_ok["bars_compared"], 20)

    def test_strategy_approval_ledger_dynamic_kill_switch_and_paper_zero_network(self):
        with tempfile.TemporaryDirectory() as td:
            fake_root = Path(td)
            shutil.copytree(Path.cwd() / "strategies" / "core-tsmom-1d", fake_root / "strategies" / "core-tsmom-1d")

            drift_dir = fake_root / "strategies" / "stateful-drift"
            drift_dir.mkdir(parents=True)
            (drift_dir / "strategy.json").write_text(
                json.dumps({"strategy_id": "stateful-drift", "version": "v1", "entry": "DriftStrat", "lookback": 10}),
                encoding="utf-8",
            )
            (drift_dir / "strategy.py").write_text(
                "from decimal import Decimal\n"
                "from catos.research import Strategy\n"
                "class DriftStrat(Strategy):\n"
                "    def __init__(self): self.n = 0\n"
                "    def update_indicators(self, bar): self.n += 1\n"
                "    @property\n"
                "    def ready(self): return self.n >= 10\n"
                "    def on_bar(self, bar, account): return Decimal(self.n)\n",
                encoding="utf-8",
            )
            ver_drift = verify_folder_strategy(fake_root, "stateful-drift", self.synth_store)
            self.assertTrue(ver_drift["static_ok"])
            self.assertFalse(ver_drift["restart_consistent"])

            cred_file = fake_root / "mock-demo.json"
            cred_file.write_text(
                json.dumps({"api_key": "K1", "secret": "S1", "passphrase": "P1"}), encoding="utf-8"
            )
            ks_path = fake_root / "kill-switch.jsonl"  # Does NOT exist at startup (P2-5 test!)
            sender = FakeOkxDemoSender()
            app = create_lite_app(
                project_root=fake_root,
                data_dir=Path("__nonexistent__"),
                work_dir=fake_root / "work",
                dist_dir=fake_root / "no-dist",
                external_kill_switch_path=ks_path,
                approvals_path=fake_root / "work" / "approvals.jsonl",
                demo_credentials_path=cred_file,
                demo_sender=sender,
            )
            client = TestClient(app)

            # D6 invariant: cold-start Paper routes trigger ZERO external Demo network requests!
            self.assertEqual(client.get("/api/lite/health").status_code, 200)
            self.assertEqual(client.get("/api/lite/overview").status_code, 200)
            self.assertEqual(client.get("/api/lite/extensions").status_code, 200)
            self.assertEqual(len(sender.requests), 0)

            # P1-4 via API: Demo rebalance with synthetic_fallback MUST be blocked 400!
            dr_synth = client.post("/api/lite/demo/rebalance", json={"dry_run": True})
            self.assertEqual(dr_synth.status_code, 400)
            self.assertIn("synthetic_fallback", dr_synth.json()["detail"])

            # P2-5 + R1 P1-2 regression: shared kill_switch engage, emptied, deleted, or forged clear ALL fail-closed!
            from catos import kill_switch as shared_ks

            shared_ks.engage(reason="test_engage", actor="cli", path=ks_path)
            st_blocked = client.post("/api/lite/paper/step", json={"advance_days": 1})
            self.assertEqual(st_blocked.status_code, 409)
            self.assertEqual(st_blocked.json()["reason"], "external_kill_switch_engaged")

            # Forged unchained clear MUST still read as engaged (fail-closed!)
            with ks_path.open("a", encoding="utf-8") as kf:
                kf.write(json.dumps({"action": "clear"}) + "\n")
            self.assertEqual(client.post("/api/lite/paper/step", json={"advance_days": 1}).status_code, 409)

            # Emptied kill-switch file MUST still read as engaged!
            ks_path.write_bytes(b"")
            self.assertEqual(client.post("/api/lite/paper/step", json={"advance_days": 1}).status_code, 409)

            # Deleted kill-switch file while .lock sidecar exists MUST still read as engaged!
            ks_path.unlink()
            self.assertEqual(client.post("/api/lite/paper/step", json={"advance_days": 1}).status_code, 409)

            # Approval & tamper invalidation & revoke
            bad_app = client.post("/api/lite/strategies/folder/core-tsmom-1d/approve", json={"confirm_text": "nope"})
            self.assertEqual(bad_app.status_code, 400)
            core_item = next(
                x for x in client.get("/api/lite/extensions").json()["folder_strategies"] if x["folder"] == "core-tsmom-1d"
            )
            ok_app = client.post(
                "/api/lite/strategies/folder/core-tsmom-1d/approve",
                json={
                    "confirm_text": "核准策略",
                    "operator_note": "test",
                    "expected_source_sha256": core_item["source_sha256"],
                    "expected_manifest_sha256": core_item["manifest_sha256"],
                },
            )
            self.assertEqual(ok_app.status_code, 200)
            aid = ok_app.json()["approval"]["approval_id"]
            _, chain_ok = StrategyApprovalLedger(fake_root / "work" / "approvals.jsonl").load_records()
            self.assertTrue(chain_ok)

            p_src = fake_root / "strategies" / "core-tsmom-1d" / "strategy.py"
            p_src.write_text(p_src.read_text(encoding="utf-8") + "\n# tamper\n", encoding="utf-8")
            core_tampered = next(
                x for x in client.get("/api/lite/extensions").json()["folder_strategies"] if x["folder"] == "core-tsmom-1d"
            )
            self.assertFalse(core_tampered["approved"])
            self.assertTrue(core_tampered["hash_changed"])

            rev_ok = client.post(f"/api/lite/strategies/folder/{aid}/revoke", json={"confirm_text": "撤銷核准"})
            self.assertEqual(rev_ok.status_code, 200)

    def test_r2_foreign_positions_orders_algos_blocked_and_rearm_preserves_same_day_baseline(self):
        """Opus unified verification P1-1, P1-3, P1-4, P2-1 & P2-2 full end-to-end regression suite."""
        creds = DemoCredentials("K1", "S1", "P1")
        snap = _fresh_real_snapshot(self.synth_store)

        with tempfile.TemporaryDirectory() as td:
            troot = Path(td)
            store = DemoExecutionStore(troot / "work")

            # 1) P1-1: Foreign pre-existing BTC +5 contracts & ETH -30 contracts + foreign pending order + foreign algo
            sender_foreign = FakeOkxDemoSender(equity_usdt="4961.14")
            sender_foreign.positions_contracts["BTC-USDT-SWAP"] = D("5")
            sender_foreign.positions_contracts["ETH-USDT-SWAP"] = D("-30")
            sender_foreign.pending_orders.append({"instId": "BTC-USDT-SWAP", "clOrdId": "otherbot999", "ordId": "888"})
            sender_foreign.algo_orders.append({"instId": "BTC-USDT-SWAP", "algoId": "stop777", "ordType": "conditional"})
            broker_f = OkxDemoBroker(creds, sender=sender_foreign, post_only_wait_s=0.0)

            pf_f = preflight_demo_account(broker_f, LitePortfolioConfig(), store=store)
            self.assertFalse(pf_f["ready_to_trade"])
            self.assertIn("BTC-USDT-SWAP", pf_f["foreign_swaps"])
            self.assertIn("ETH-USDT-SWAP", pf_f["foreign_swaps"])
            self.assertEqual(len(pf_f["foreign_orders"]), 1)
            self.assertEqual(len(pf_f["foreign_algos"]), 1)

            cfg_zero = LitePortfolioConfig(directional_multiplier=ZERO, carry_spot_pct=ZERO, pause_new_entries=True)
            with self.assertRaises(DemoBrokerError):
                execute_demo_rebalance(broker_f, store, config=cfg_zero, market_snap=snap, dry_run=False)
            # Zero order submissions: foreign positions untouched!
            post_orders = [r for r in sender_foreign.requests if r["target"] == "/api/v5/trade/order" and r["method"] == "POST"]
            self.assertEqual(len(post_orders), 0)
            self.assertEqual(sender_foreign.positions_contracts["BTC-USDT-SWAP"], D("5"))
            self.assertEqual(sender_foreign.positions_contracts["ETH-USDT-SWAP"], D("-30"))

            # Flatten MUST skip foreign orders and foreign positions completely!
            fl_res = flatten_demo_account(broker_f, store)
            self.assertFalse(fl_res["ok"])
            self.assertIn("BTC-USDT-SWAP", fl_res["remaining_exchange"])
            self.assertEqual(fl_res["canceled_orders"], 0)
            self.assertEqual(len(fl_res["skipped_foreign_orders"]), 1)
            self.assertIn("BTC-USDT-SWAP", fl_res["skipped_foreign_positions"])
            self.assertIn("ETH-USDT-SWAP", fl_res["skipped_foreign_positions"])
            self.assertEqual(sender_foreign.positions_contracts["BTC-USDT-SWAP"], D("5"))
            self.assertEqual(sender_foreign.positions_contracts["ETH-USDT-SWAP"], D("-30"))

            # 2) P1-3 & P1-4 + P2-1 & P2-2 via HTTP API
            cred_file = troot / "creds.json"
            cred_file.write_text(json.dumps({"api_key": "K1", "secret": "S1", "passphrase": "P1"}), encoding="utf-8")
            sender_clean = FakeOkxDemoSender(equity_usdt="1000.00")
            app = create_lite_app(
                project_root=Path.cwd(),
                data_dir=Path("__nonexistent__"),
                work_dir=troot / "api-work",
                dist_dir=troot / "no-dist",
                external_kill_switch_path=troot / "no-ks.jsonl",
                demo_credentials_path=cred_file,
                demo_sender=sender_clean,
            )
            client = TestClient(app, base_url="http://127.0.0.1:8770")

            # P2-2: GET /demo/status does NOT write funding bills into SQLite
            st_resp = client.get("/api/portfolio/demo/status")
            self.assertEqual(st_resp.status_code, 200)
            self.assertEqual(st_resp.json()["history"]["total_funding_bills_count"], 0)

            # P2-1: POST /demo/test-roundtrip requires typed confirmation word
            rt_no_confirm = client.post("/api/portfolio/demo/test-roundtrip", json={"inst_id": "DOGE-USDT-SWAP"})
            self.assertEqual(rt_no_confirm.status_code, 400)
            rt_ok = client.post(
                "/api/portfolio/demo/test-roundtrip",
                json={"inst_id": "DOGE-USDT-SWAP", "confirm_text": "測試最小開平"},
            )
            self.assertEqual(rt_ok.status_code, 200)
            self.assertTrue(rt_ok.json()["result"]["ok"])

            # P1-3 & P1-4: Seed baseline 1000 -> drop to 890 (-11% >= 10% default) -> latch!
            api_store: DemoExecutionStore = app.state.demo_store
            now_same_day = datetime.now(timezone.utc)
            api_store.get_or_update_risk_state(D("1000.00"), disaster_daily_loss_pct=D("10.0"), now_utc=now_same_day)
            r_drop = api_store.get_or_update_risk_state(D("890.00"), disaster_daily_loss_pct=D("10.0"), now_utc=now_same_day)
            self.assertTrue(r_drop["disaster_latched"])

            # While equity is still 890 (-11%), POST /demo/rearm MUST return 409 (NOT 500, and NOT clear/reset baseline!)
            sender_clean.equity_usdt = "890.00"
            rearm_still_down = client.post("/api/portfolio/demo/rearm", json={"confirm_text": "解除日損鎖定"})
            self.assertEqual(rearm_still_down.status_code, 409)
            self.assertTrue(api_store.kv_get("disaster_latched"))
            self.assertEqual(D(api_store.kv_get("day_baseline_equity")), D("1000"))

            # When equity recovers to 920 (-8% < 10%), POST /demo/rearm succeeds AND preserves baseline 1000.00!
            sender_clean.equity_usdt = "920.00"
            rearm_ok = client.post("/api/portfolio/demo/rearm", json={"confirm_text": "解除日損鎖定"})
            self.assertEqual(rearm_ok.status_code, 200, msg=rearm_ok.text)
            self.assertEqual(rearm_ok.json()["day_baseline_usdt"], "1000.00")
            self.assertFalse(rearm_ok.json()["disaster_latched"])

            # Subsequent drop to 895 (-10.5% vs preserved 1000 baseline, NOT vs 920!) MUST immediately re-latch!
            r_relatch = api_store.get_or_update_risk_state(D("895.00"), disaster_daily_loss_pct=D("10.0"), now_utc=now_same_day)
            self.assertTrue(r_relatch["disaster_latched"])

            # Next Taipei day: rearm establishes new day baseline cleanly
            next_day_res = api_store.clear_disaster_latch(
                D("895.00"), disaster_daily_loss_pct=D("10.0"), now_utc=now_same_day + timedelta(days=1)
            )
            self.assertFalse(next_day_res["disaster_latched"])
            self.assertEqual(next_day_res["day_baseline_usdt"], "895.00")

    def test_r3_p1_1r_isolated_credentials_uid_guard_and_unknown_fill_preservation(self):
        """Credential fallback to main Bot key (2026-12-03), block shared uid while main Bot runs, preserve partial fill on UNKNOWN."""
        creds = DemoCredentials("K1", "S1", "P1")
        snap = _fresh_real_snapshot(self.synth_store)

        # 1) 2026-12-03 使用者指示：沒有組合專用金鑰檔時改用主線 Bot 的金鑰；兩者都沒有才回組合專用預設路徑
        old_p = os.environ.pop("CATOS_PORTFOLIO_DEMO_CREDENTIALS", None)
        old_m = os.environ.get("CATOS_OKX_DEMO_CREDENTIALS")
        home_portfolio = Path.home() / ".catos" / "okx-demo-portfolio.json"
        try:
            with tempfile.TemporaryDirectory() as ctd:
                main_file = Path(ctd) / "main_bot_creds.json"
                os.environ["CATOS_OKX_DEMO_CREDENTIALS"] = str(main_file)
                if not home_portfolio.exists() and not home_portfolio.with_suffix(".txt").exists():
                    self.assertIn("okx-demo-portfolio", resolve_credentials_path().name)
                    main_file.write_text("{}", encoding="utf-8")
                    self.assertEqual(resolve_credentials_path(), main_file)
                os.environ["CATOS_PORTFOLIO_DEMO_CREDENTIALS"] = "C:/fake/portfolio.json"
                self.assertEqual(resolve_credentials_path(), Path("C:/fake/portfolio.json"))
        finally:
            os.environ.pop("CATOS_PORTFOLIO_DEMO_CREDENTIALS", None)
            if old_p is not None:
                os.environ["CATOS_PORTFOLIO_DEMO_CREDENTIALS"] = old_p
            if old_m is None:
                os.environ.pop("CATOS_OKX_DEMO_CREDENTIALS", None)
            else:
                os.environ["CATOS_OKX_DEMO_CREDENTIALS"] = old_m

        with tempfile.TemporaryDirectory() as td:
            troot = Path(td)
            main_accts = troot / "main-bot-accounts"
            main_accts.mkdir(parents=True)
            # FakeOkxDemoSender uses uid="99991234" -> write matching main Demo Bot state digest!
            uid_digest = hashlib.sha256(b"okx-demo:99991234").hexdigest()[:32]
            (main_accts / f"{uid_digest}.json").write_text("{}", encoding="utf-8")
            lock_path = main_accts / f"{uid_digest}.lock"
            lock_path.write_bytes(b"\0")

            # Shared account but main Bot not running -> warning only, no blocker
            idle_pf = preflight_demo_account(
                OkxDemoBroker(creds, sender=FakeOkxDemoSender(equity_usdt="4961.14"), post_only_wait_s=0.0),
                LitePortfolioConfig(),
                store=DemoExecutionStore(troot / "work-idle"),
                main_bot_accounts_dir=main_accts,
            )
            self.assertFalse(any("主線單幣模擬盤 Bot" in b for b in idle_pf["blockers"]))
            self.assertTrue(any("主線單幣 Bot 共用" in w for w in idle_pf["warnings"]))

            # Main Bot running (holds the account lock) -> blocked
            lock_handle = lock_path.open("r+b")
            if sys.platform == "win32":
                import msvcrt
                msvcrt.locking(lock_handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

            # 2) Running main Demo Bot on the same uid blocks preflight, rebalance & roundtrip even when flat
            flat_sender = FakeOkxDemoSender(equity_usdt="4961.14")
            flat_broker = OkxDemoBroker(creds, sender=flat_sender, post_only_wait_s=0.0)
            store = DemoExecutionStore(troot / "work")

            pf_shared = preflight_demo_account(
                flat_broker, LitePortfolioConfig(), store=store, main_bot_accounts_dir=main_accts
            )
            self.assertFalse(pf_shared["ready_to_trade"])
            self.assertTrue(any("主線單幣模擬盤 Bot" in b for b in pf_shared["blockers"]))

            with self.assertRaises(DemoBrokerError):
                execute_demo_rebalance(
                    flat_broker,
                    store,
                    config=LitePortfolioConfig(),
                    market_snap=snap,
                    main_bot_accounts_dir=main_accts,
                    dry_run=False,
                )
            with self.assertRaises(DemoBrokerError):
                run_demo_min_roundtrip_test(flat_broker, store, main_bot_accounts_dir=main_accts)
            post_orders = [r for r in flat_sender.requests if r["target"] == "/api/v5/trade/order" and r["method"] == "POST"]
            self.assertEqual(len(post_orders), 0)
            lock_handle.close()

            # 3) R2 P2-1: Partial fill (5 SOL) followed by UNKNOWN (0 filled_qty) MUST preserve 5 SOL ownership & reconcile on recovery!
            store2 = DemoExecutionStore(troot / "work2")
            store2.record_order(
                OrderResult("mkr_part_5", "SOL-USDT-SWAP", "buy", "post_only", D("10"), D("5"), D("200"), D("0.05"), "PARTIAL")
            )
            store2.record_order(
                OrderResult("mkr_part_5", "SOL-USDT-SWAP", "buy", "post_only", ZERO, ZERO, ZERO, ZERO, "UNKNOWN", reason="cancel_timeout")
            )
            owned_mid = store2.get_owned_positions_qty()
            self.assertEqual(owned_mid.get("SOL-USDT-SWAP"), D("5"))

            # When exchange later reports CANCELED with accFillSz=5, preflight auto-reconciles & flatten closes the 5 SOL cleanly!
            rec_sender = FakeOkxDemoSender(equity_usdt="4961.14")
            rec_sender.positions_contracts["SOL-USDT-SWAP"] = D("5")
            rec_sender.orders_by_cl["mkr_part_5"] = {
                "instId": "SOL-USDT-SWAP",
                "clOrdId": "mkr_part_5",
                "side": "buy",
                "state": "canceled",
                "accFillSz": "5",
                "avgPx": "200",
                "fee": "-0.05",
                "feeCcy": "USDT",
            }
            rec_broker = OkxDemoBroker(creds, sender=rec_sender, post_only_wait_s=0.0)
            pf_rec = preflight_demo_account(
                rec_broker, LitePortfolioConfig(), store=store2, main_bot_accounts_dir=troot / "empty-main"
            )
            self.assertTrue(pf_rec["ready_to_trade"], msg=str(pf_rec["blockers"]))
            fl_rec = flatten_demo_account(rec_broker, store2)
            self.assertTrue(fl_rec["ok"])
            self.assertEqual(rec_sender.positions_contracts["SOL-USDT-SWAP"], ZERO)

            # 4) R3 Obs-5: Initial UNKNOWN with 0 filled_qty MUST be actively re-queried and updated to 5 on preflight!
            store3 = DemoExecutionStore(troot / "work3")
            store3.record_order(
                OrderResult("mkt_unk_0", "SOL-USDT-SWAP", "buy", "market", D("5"), ZERO, ZERO, ZERO, "UNKNOWN", reason="submit_timeout")
            )
            self.assertEqual(store3.get_owned_positions_qty(), {})
            s6_sender = FakeOkxDemoSender(equity_usdt="4961.14")
            s6_sender.positions_contracts["SOL-USDT-SWAP"] = D("5")
            s6_sender.orders_by_cl["mkt_unk_0"] = {
                "instId": "SOL-USDT-SWAP",
                "clOrdId": "mkt_unk_0",
                "side": "buy",
                "state": "filled",
                "accFillSz": "5",
                "avgPx": "200",
                "fee": "-0.05",
                "feeCcy": "USDT",
            }
            s6_broker = OkxDemoBroker(creds, sender=s6_sender, post_only_wait_s=0.0)
            pf_s6 = preflight_demo_account(
                s6_broker, LitePortfolioConfig(), store=store3, main_bot_accounts_dir=troot / "empty-main"
            )
            self.assertTrue(pf_s6["ready_to_trade"], msg=str(pf_s6["blockers"]))
            self.assertEqual(store3.get_owned_positions_qty().get("SOL-USDT-SWAP"), D("5"))


if __name__ == "__main__":
    unittest.main()
