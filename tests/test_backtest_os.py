"""100% offline unit & API tests for Stage 4 CatOS Backtest OS:
  1. Declarative No-Code Backtest Spec Engine + Deterministic Spec Echo (SHA-256 invariance)
  2. Strict 2026-12-07 Project Boundary Guard (US stocks/ETFs/unisolated X-Perps blocked)
  3. Unified Multi-Coin Multi-Strategy Portfolio Backtest Workbench (Fixed & Carver IDM, Margin Check, MCPT/DSR/PBO/Lag)
  4. FastAPI `/api/backtest-os/*` localhost-only routes
"""

from __future__ import annotations

import math
import random
import tempfile
import unittest
import urllib.request
from decimal import Decimal
from pathlib import Path
from unittest import mock

from catos.backtest_os import (
    SpecValidationError,
    build_weights_from_canonical_spec,
    normalize_and_echo_portfolio_spec,
    normalize_and_echo_spec,
    run_declarative_backtest,
    run_portfolio_workbench,
)
from catos.backtest_os_api import mount_backtest_os
from catos.v2_strategies import Bar4H, V2Dataset
from catos_lite.ledger import DAY_MS, MarketSeriesStore
from catos_lite.strategies import ALL_10_SWAPS, DailyBar
from tools.strategy_robustness_audit import FOUR_H_MS, AuditDataset

_NET_GUARD = mock.patch.object(
    urllib.request,
    "urlopen",
    side_effect=AssertionError("real network call forbidden in offline Backtest OS test"),
)


def setUpModule():
    _NET_GUARD.start()


def tearDownModule():
    _NET_GUARD.stop()


def _make_offline_v2_dataset(n_days: int = 560, *, seed: int = 19) -> V2Dataset:
    """Create a deterministic offline 10-coin 1D + 4H + funding dataset with zero disk/network access."""
    rng = random.Random(seed)
    t0 = 1_680_000_000_000 - (1_680_000_000_000 % DAY_MS)
    common_days = [t0 + i * DAY_MS for i in range(n_days)]
    dates = [f"{2023 + (i // 365):04d}-{((i % 365) // 30) + 1:02d}-{(i % 28) + 1:02d}" for i in range(n_days)]
    swaps = ALL_10_SWAPS

    d_open: dict[str, list[float]] = {}
    d_high: dict[str, list[float]] = {}
    d_low: dict[str, list[float]] = {}
    d_close: dict[str, list[float]] = {}
    d_fund: dict[str, list[float]] = {}
    bar4h_close_map: dict[str, dict[int, float]] = {}
    bars_4h: dict[str, list[Bar4H]] = {}
    ct_4h: dict[str, list[int]] = {}
    fund_events: dict[str, dict[int, float]] = {}
    daily_bars_dec: dict[str, list[DailyBar]] = {}
    daily_fund_dec: dict[str, dict[int, Decimal]] = {}

    for s_idx, sym in enumerate(swaps):
        px = 100.0 * (s_idx + 1)
        opens, highs, lows, closes, funds = [], [], [], [], []
        m4: dict[int, float] = {}
        b4_list: list[Bar4H] = []
        fe_map: dict[int, float] = {}
        dec_bars: list[DailyBar] = []
        coin = sym.split("-")[0]
        fmap_dec: dict[int, Decimal] = {}

        for i in range(n_days):
            drift = 0.003 * (1 + 0.1 * (s_idx % 3)) if ((i + s_idx * 5) // 40) % 2 == 0 else -0.0025
            r = drift + rng.gauss(0.0, 0.016)
            o = px
            c = max(2.0, o * (1.0 + r))
            h = max(o, c) * (1.0 + abs(rng.gauss(0.0, 0.007)))
            lo = min(o, c) * max(0.5, 1.0 - abs(rng.gauss(0.0, 0.007)))
            fr = -0.0009 if (i % 37 == s_idx) else 0.0001
            opens.append(o)
            highs.append(h)
            lows.append(lo)
            closes.append(c)
            funds.append(fr)
            fmap_dec[common_days[i]] = Decimal(str(fr))
            dec_bars.append(
                DailyBar(
                    open_time_ms=common_days[i],
                    open=Decimal(str(round(o, 6))),
                    high=Decimal(str(round(h, 6))),
                    low=Decimal(str(round(lo, 6))),
                    close=Decimal(str(round(c, 6))),
                )
            )
            day_open = common_days[i]
            for k in range(6):
                ot = day_open + k * FOUR_H_MS
                ct = ot + FOUR_H_MS
                f0 = k / 6.0
                f1 = (k + 1) / 6.0
                bo = o * (1.0 - f0) + c * f0
                bc = o * (1.0 - f1) + c * f1
                bh = max(bo, bc) * 1.002
                bl = min(bo, bc) * 0.998
                m4[ct] = bc
                b4_list.append(Bar4H(open_time_ms=ot, close_time_ms=ct, open=bo, high=bh, low=bl, close=bc))
                if k in (1, 3, 5):
                    fe_map[ct] = fr / 3.0
            px = c

        d_open[sym] = opens
        d_high[sym] = highs
        d_low[sym] = lows
        d_close[sym] = closes
        d_fund[sym] = funds
        bar4h_close_map[sym] = m4
        bars_4h[sym] = b4_list
        ct_4h[sym] = [b.close_time_ms for b in b4_list]
        fund_events[sym] = fe_map
        daily_bars_dec[sym] = dec_bars
        daily_fund_dec[coin] = fmap_dec

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        store = MarketSeriesStore(Path(tmp))
    store.common_days = common_days
    store.daily_bars = daily_bars_dec
    store.daily_funding_by_coin = daily_fund_dec

    audit_ds = AuditDataset(
        common_days=common_days,
        dates=dates,
        swaps=swaps,
        daily_open=d_open,
        daily_high=d_high,
        daily_low=d_low,
        daily_close=d_close,
        daily_funding=d_fund,
        bar4h_close_by_sym=bar4h_close_map,
    )
    return V2Dataset(
        store=store,
        audit_ds=audit_ds,
        bars_4h=bars_4h,
        close_times_4h=ct_4h,
        funding_events_by_sym=fund_events,
    )


class DeclarativeSpecAndBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.v2 = _make_offline_v2_dataset(n_days=560, seed=19)

    def test_spec_echo_is_deterministic_and_invariant_to_key_order_or_omitted_defaults(self):
        spec_minimal = {
            "name": "fip_demo",
            "universe": "ALL_10_SWAPS",
            "signal": {"family": "xsmom_fip", "mom_days": 14},
        }
        echo1 = normalize_and_echo_spec(spec_minimal)
        # Feed back explicit defaults in reversed key order -> SHA-256 must match bit-for-bit
        spec_explicit = {
            "gates": {
                "pbo_max": None,
                "mcpt_max_p": 0.05,
                "mcpt_seed": 42,
                "mcpt_perms": 1000,
                "min_lag_24h_retention_pct": 70.0,
                "dsr_trials_ref": 30,
            },
            "execution": {"warmup_days": 366, "rebalance_buffer": 0.12, "fee_bps": 5.0, "maintenance_margin_rate": 0.02},
            "sizing": {"vol_lookback": 60, "target_ann_vol": 0.25, "max_gross_leverage": 1.50, "max_coin_leverage": 0.50},
            "signal": {
                "stagger_tranches": 7,
                "short_crash_vol_ratio_cap": 2.2,
                "require_trend_sign": True,
                "subbar": "1d",
                "short_id_cap": 0.0,
                "long_id_cap": 0.05,
                "bot_k": 2,
                "top_k": 2,
                "cand_k": 4,
                "vol_days": 30,
                "mom_days": 14,
                "family": "xsmom_fip",
            },
            "universe": list(reversed(ALL_10_SWAPS)),
            "description": "",
            "name": "fip_demo",
            "spec_version": "catos.declarative_backtest.v1",
        }
        echo2 = normalize_and_echo_spec(spec_explicit)
        self.assertEqual(echo1["spec_sha256"], echo2["spec_sha256"])
        self.assertEqual(echo1["canonical_json"], echo2["canonical_json"])
        self.assertEqual(echo1["expanded_trial_count"], 1)

        # Setting pbo_max without param_grid must fail fast instead of silently passing PBO (B2 guard)
        with self.assertRaises(SpecValidationError):
            normalize_and_echo_spec(
                {
                    "name": "no_grid_but_pbo",
                    "universe": "BTC_ONLY",
                    "signal": {"family": "tsmom"},
                    "gates": {"pbo_max": 0.10},
                }
            )

    def test_1207_project_boundary_rejects_us_equities_etfs_and_xperps(self):
        for forbidden_sym in ("SPY", "NVDA-USDT-SWAP", "QQQ-USDT-SWAP", "TSLA-X-PERP", "IBIT"):
            with self.assertRaises(SpecValidationError) as ctx:
                normalize_and_echo_spec(
                    {
                        "name": "illegal_tradfi",
                        "universe": [forbidden_sym],
                        "signal": {"family": "tsmom"},
                    }
                )
            self.assertIn("12-07", str(ctx.exception))

        # Unknown fields or invalid exit >= entry must also fail fast
        with self.assertRaises(SpecValidationError):
            normalize_and_echo_spec({"name": "bad", "unknown_key": 1, "signal": {"family": "tsmom"}})
        with self.assertRaises(SpecValidationError):
            normalize_and_echo_spec({"name": "bad_dc", "signal": {"family": "donchian", "channels": [[20, 25]]}})

    def test_declarative_grid_backtest_computes_mcpt_dsr_pbo_and_margin_metrics(self):
        spec = {
            "name": "carver_grid_test",
            "universe": "BTC_ETH",
            "signal": {
                "family": "carver_ewmac",
                "speeds": [[4, 16], [8, 32]],
                "spring_confirm_days": 3,
            },
            "execution": {"fee_bps": 7.0, "warmup_days": 80},
            "param_grid": {
                "signal.spring_confirm_days": [0, 3],
                "sizing.target_ann_vol": [0.20, 0.25, 0.30],
            },
            "gates": {"mcpt_perms": 80, "mcpt_seed": 7},
        }
        res = run_declarative_backtest(spec, dataset=self.v2)
        self.assertEqual(res["schema"], "catos.declarative_backtest_result.v1")
        self.assertEqual(res["spec_echo"]["expanded_trial_count"], 6)
        self.assertEqual(len(res["grid_trials"]), 6)
        gates = res["statistical_gates"]
        self.assertIsNotNone(gates["cscv_pbo"])
        self.assertEqual(gates["cscv_pbo"]["splits"], 70)
        self.assertIn("N=30", gates["dsr"]["dsr_empirical_variance"])
        self.assertIn(gates["verdict"]["verdict"], ("PASS", "FAIL"))
        self.assertFalse(res["margin_and_exposure"]["liquidated"])
        self.assertTrue(math.isfinite(res["performance"]["sharpe"]))

    def test_declarative_ibs_4h_mode_has_zero_lookahead_and_honors_sizing(self):
        # Regression test for B1 & O9: mutating future 4H bars after day cutoff close must never alter weights[<=cutoff]
        from tests.test_v2_strategies import _corrupt_future_after

        cutoff = 420
        v2_mut = _corrupt_future_after(self.v2, cutoff)
        spec_low_vol = {
            "name": "ibs4h_causal",
            "universe": "BTC_ETH",
            "signal": {"family": "ibs_reversion", "bar_mode": "4h", "ibs_entry": 0.45, "regime_sma": 20},
            "sizing": {"target_ann_vol": 0.10, "vol_lookback": 10, "max_coin_leverage": 0.80},
            "execution": {"warmup_days": 150},
        }
        spec_high_vol = {
            **spec_low_vol,
            "sizing": {"target_ann_vol": 0.40, "vol_lookback": 10, "max_coin_leverage": 0.80},
        }
        c_low = normalize_and_echo_spec(spec_low_vol)["canonical_spec"]
        c_high = normalize_and_echo_spec(spec_high_vol)["canonical_spec"]
        start_idx = 150
        end_idx = 500
        check_len = cutoff - start_idx + 1

        w_clean = build_weights_from_canonical_spec(self.v2, c_low, start_idx=start_idx, end_idx=end_idx)
        w_mut = build_weights_from_canonical_spec(v2_mut, c_low, start_idx=start_idx, end_idx=end_idx)
        self.assertEqual(w_clean[:check_len], w_mut[:check_len], "B1 regression: 4H IBS leaked future bars")

        w_high = build_weights_from_canonical_spec(self.v2, c_high, start_idx=start_idx, end_idx=end_idx)
        sum_low = sum(sum(d.values()) for d in w_clean)
        sum_high = sum(sum(d.values()) for d in w_high)
        self.assertGreater(sum_high, sum_low, "O9 regression: 4H IBS ignored sizing.target_ann_vol")


class PortfolioWorkbenchAndApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.v2 = _make_offline_v2_dataset(n_days=560, seed=23)

    def test_unified_portfolio_workbench_mixes_presets_and_inline_specs_with_carver_idm(self):
        req = {
            "name": "v2_hybrid_4core",
            "allocation_mode": "carver_idm",
            "target_portfolio_vol": 0.14,
            "max_portfolio_gross_leverage": 1.60,
            "max_coin_net_leverage": 0.50,
            "warmup_days": 370,
            "strategies": [
                {"preset_id": "core_tsmom_1d", "weight": 28},
                {"preset_id": "carver_ewmac_9_fast_idm_spring3d", "weight": 27},
                {"preset_id": "xsmom_fip_14d_1d", "weight": 25},
                {
                    "id": "custom_funding_guard",
                    "weight": 20,
                    "declarative_spec": {
                        "name": "custom_funding_guard",
                        "universe": "ALL_10_SWAPS",
                        "signal": {"family": "funding_reversion", "mode": "panic_long", "z_entry": 1.5},
                    },
                },
            ],
            "gates": {"mcpt_perms": 80, "mcpt_seed": 11},
        }
        out = run_portfolio_workbench(req, dataset=self.v2)
        echo_a = normalize_and_echo_portfolio_spec(req)
        echo_b = normalize_and_echo_portfolio_spec(dict(reversed(list(req.items()))))
        self.assertEqual(echo_a["portfolio_spec_sha256"], echo_b["portfolio_spec_sha256"])
        self.assertEqual(out["schema"], "catos.portfolio_workbench_result.v1")
        self.assertEqual(len(out["per_strategy"]), 4)
        self.assertLessEqual(out["margin_and_exposure"]["max_gross_leverage"], 1.6001)
        self.assertLessEqual(out["margin_and_exposure"]["max_single_coin_leverage"], 0.5001)
        self.assertEqual(set(out["correlation_matrix"].keys()), set(out["per_strategy"].keys()))
        self.assertIn("verdict", out["statistical_gates"])
        # Single portfolio without weight_grid must explicitly mark cscv_pbo skipped and never claim PBO passed
        self.assertIn("cscv_pbo", out["statistical_gates"]["verdict"]["skipped_gates"])
        self.assertNotEqual(out["statistical_gates"]["verdict"]["verdict"], "PASS")

        # Supplying gates.pbo_max on a single portfolio without weight_grid must raise SpecValidationError (B2 guard)
        with self.assertRaises(SpecValidationError):
            normalize_and_echo_portfolio_spec({**req, "gates": {"pbo_max": 0.05}})

        # Supplying weight_grid (>=2 candidates) computes real portfolio CSCV PBO and enforces pbo_max
        req_with_grid = {
            "name": "v2_grid_port",
            "allocation_mode": "fixed_weights",
            "warmup_days": 120,
            "strategies": [
                {"id": "s_fip", "preset_id": "xsmom_fip_14d_1d", "weight": 50},
                {"id": "s_ewmac", "preset_id": "carver_ewmac_9_fast_idm_spring3d", "weight": 50},
            ],
            "weight_grid": [
                {"s_fip": 20, "s_ewmac": 80},
                {"s_fip": 50, "s_ewmac": 50},
                {"s_fip": 80, "s_ewmac": 20},
            ],
            "gates": {"mcpt_perms": 60, "pbo_max": 0.50},
        }
        out_grid = run_portfolio_workbench(req_with_grid, dataset=self.v2)
        self.assertIsNotNone(out_grid["statistical_gates"]["cscv_pbo"])
        self.assertEqual(len(out_grid["weight_grid_trials"]), 3)
        self.assertIn("cscv_pbo", out_grid["statistical_gates"]["verdict"]["checked_gates"])

    def test_fastapi_routes_enforce_localhost_and_execute_echo_and_runs(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        app = mount_backtest_os(FastAPI(), dataset=self.v2)

        # Non-127.0.0.1 host must be rejected with 403
        ext_client = TestClient(app, base_url="http://example.com")
        self.assertEqual(ext_client.get("/api/backtest-os/catalog").status_code, 403)

        client = TestClient(app, base_url="http://127.0.0.1:18799")
        cat = client.get("/api/backtest-os/catalog")
        self.assertEqual(cat.status_code, 200)
        self.assertIn("xsmom_fip", cat.json()["signal_families"])

        # Boundary violation via HTTP -> 422
        bad = client.post(
            "/api/backtest-os/spec/echo",
            json={"name": "spy_test", "universe": ["SPY"], "signal": {"family": "tsmom"}},
        )
        self.assertEqual(bad.status_code, 422)

        # Duplicate JSON field -> 422
        dup = client.post(
            "/api/backtest-os/spec/echo",
            content=b'{"name":"a","name":"b","signal":{"family":"tsmom"}}',
            headers={"content-type": "application/json"},
        )
        self.assertEqual(dup.status_code, 422)

        # Valid declarative run via HTTP
        run_resp = client.post(
            "/api/backtest-os/declarative/run",
            json={
                "name": "api_fip_run",
                "universe": "ALL_10_SWAPS",
                "signal": {"family": "xsmom_fip", "mom_days": 14},
                "execution": {"warmup_days": 80},
                "gates": {"mcpt_perms": 60},
            },
        )
        self.assertEqual(run_resp.status_code, 200)
        self.assertEqual(run_resp.json()["spec_echo"]["canonical_spec"]["name"], "api_fip_run")

        # Valid portfolio workbench run via HTTP
        port_resp = client.post(
            "/api/backtest-os/portfolio/run",
            json={
                "name": "api_port_run",
                "allocation_mode": "fixed_weights",
                "warmup_days": 370,
                "strategies": [
                    {"preset_id": "core_tsmom_1d", "weight": 50},
                    {"preset_id": "xsmom_fip_14d_1d", "weight": 50},
                ],
                "gates": {"mcpt_perms": 60},
            },
        )
        self.assertEqual(port_resp.status_code, 200)
        self.assertEqual(port_resp.json()["schema"], "catos.portfolio_workbench_result.v1")


if __name__ == "__main__":
    unittest.main()
