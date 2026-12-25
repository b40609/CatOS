"""Comprehensive unit & API tests for CatOS-Lite v3 (cross-margin, any-capital, Astra 4.92y audited)."""

from __future__ import annotations

from datetime import UTC, datetime
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from catos_lite.api import create_lite_app
from catos_lite.backtest_lite import run_fixed_param_backtest
from catos_lite.config import PRESET_PROFILES, LitePortfolioConfig
from catos_lite.ledger import DAY_MS, LitePaperEngine, MarketSeriesStore
from catos_lite.risk import compute_virtual_and_net_targets, evaluate_config_and_stress
from catos_lite.strategies import ALL_10_SWAPS, CARRY_3_COINS

D = Decimal
ZERO = D("0")


def _write_test_okx_archive(root: Path, days: int = 395) -> Path:
    end = int(datetime.now(UTC).timestamp()) // 86400 * DAY_MS
    start = end - days * DAY_MS
    step_4h = DAY_MS // 6
    step_8h = DAY_MS // 3
    all_syms = [*ALL_10_SWAPS, *(f"{c}-USDT" for c in CARRY_3_COINS)]
    for s_idx, sym in enumerate(all_syms):
        dest = root / sym
        dest.mkdir(parents=True, exist_ok=True)
        rows = ["open_time_ms,open,high,low,close"]
        px = 100.0 + s_idx * 12.0
        for i in range(days):
            day = start + i * DAY_MS
            daily_mult = 1.003 + (s_idx % 4) * 0.0004 if i > days - 90 else 1.0005
            per_bar = 1.0 + (daily_mult - 1.0) / 6.0
            for h in range(6):
                o = px
                c = px * per_bar
                rows.append(f"{day + h * step_4h},{o:.4f},{c * 1.002:.4f},{o * 0.998:.4f},{c:.4f}")
                px = c
        (dest / "candles_4h.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
        if sym.endswith("-SWAP"):
            fees = "funding_time_ms,funding_rate,source\n" + "".join(
                f"{ts},0.0001,monthly_zip\n" for ts in range(start, end, step_8h)
            )
            (dest / "funding_full.csv").write_text(fees, encoding="utf-8")
    return root


class CatOSLiteV3Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        # Synthetic fallback store for pure stress/backtest math; real-format archive for Paper engine tests
        cls.synth_store = MarketSeriesStore(data_dir=Path("__nonexistent_dir_for_synth__"))
        cls._archive_tmp = tempfile.TemporaryDirectory()
        cls.archive_dir = _write_test_okx_archive(Path(cls._archive_tmp.name) / "okx-archive")
        cls.real_store = MarketSeriesStore(data_dir=cls.archive_dir, require_portfolio=True)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._archive_tmp.cleanup()

    def test_v3_cross_margin_presets_spot_illiquid_stress_and_isolated_fallback(self):
        snap = self.synth_store.snapshot_at(self.synth_store.default_paper_start_index())

        # 1) Default "demo_first_1x" preset: cross, 10% carry spot, 0% reserve, 1.0x dir, 20% coin cap -> APPROVED & SAFE
        cfg_default = LitePortfolioConfig()
        self.assertEqual(cfg_default.td_mode, "cross")
        self.assertEqual(cfg_default.carry_spot_pct, D("10"))
        self.assertEqual(cfg_default.reserve_pct, ZERO)
        self.assertEqual(cfg_default.directional_multiplier, D("1.00"))
        self.assertEqual(cfg_default.single_coin_dir_cap_pct, D("20"))
        self.assertEqual(cfg_default.disaster_daily_loss_pct, D("20.0"))

        ev_ok = evaluate_config_and_stress(cfg_default, snap)
        self.assertTrue(ev_ok.approved, msg=f"unexpected rejects: {ev_ok.reject_reasons}")
        self.assertEqual(ev_ok.zone, "safe")
        self.assertTrue(ev_ok.summary["stress_30_pass"])
        self.assertTrue(ev_ok.summary["stress_40_pass"])
        self.assertGreaterEqual(D(ev_ok.summary["post_30_mgn_ratio_x"]), D("3.0"))
        self.assertGreaterEqual(D(ev_ok.summary["post_40_mgn_ratio_x"]), D("3.0"))

        # 2) All 3 Astra presets (steady / recommended / aggressive) work across arbitrary capitals
        for pid in ("steady", "recommended", "aggressive"):
            for cap in ("500", "4961.14", "10000"):
                cfg_p = LitePortfolioConfig.from_dict({"total_capital_usdt": cap, "preset_id": pid})
                ev_p = evaluate_config_and_stress(cfg_p, snap)
                self.assertTrue(ev_p.approved, msg=f"{pid}@{cap} rejected: {ev_p.reject_reasons}")
                if pid == "aggressive":
                    self.assertEqual(ev_p.zone, "red")
                    self.assertTrue(any("紅區" in w for w in ev_p.warnings))
                else:
                    self.assertEqual(ev_p.zone, "safe")

        # 3) Single-coin directional cap (25%) actually caps high-multiplier single-coin exposure
        cfg_cap_test = LitePortfolioConfig(
            total_capital_usdt=D("1000"),
            directional_multiplier=D("5.00"),
            single_coin_dir_cap_pct=D("15"),
        )
        virt, _, _, _, _ = compute_virtual_and_net_targets(cfg_cap_test, snap)
        for sym in {s for sid in ("core_tsmom_1d", "donchian_ens_9", "xsmom_14d_stagger7") for s in virt[sid]}:
            net_dir = sum((virt[sid].get(sym, ZERO) for sid in ("core_tsmom_1d", "donchian_ens_9", "xsmom_14d_stagger7")), ZERO)
            self.assertLessEqual(abs(net_dir), D("150.05"), msg=f"{sym} exceeded 15% cap: {net_dir}")

        # 4) Forced oversized short under spot-illiquid cross stress -> REJECTED by 30%/40%/+100% gate!
        forced = {
            "carry_3_spot_swap": {"BTC-USDT": D("200"), "BTC-USDT-SWAP": D("-200")},
            "core_tsmom_1d": {"XRP-USDT-SWAP": D("-2400")},  # exceeds USDT cross pool safety on +30%/+40%/+100%!
            "donchian_ens_9": {},
            "xsmom_14d_stagger7": {},
        }
        ev_over = evaluate_config_and_stress(cfg_default, snap, forced_virtual_targets=forced)
        self.assertFalse(ev_over.approved)
        self.assertFalse(ev_over.summary["stress_30_pass"])
        self.assertTrue(any("現貨賣不掉" in r or "保證金池不足" in r or "軋空" in r for r in ev_over.reject_reasons))

        # 5) Explicit isolated fallback with 3x contract leverage -> still REJECTED by 40% isolated stress!
        cfg_iso_3x = LitePortfolioConfig(td_mode="isolated", contract_leverage=D("3"))
        ev_iso_3x = evaluate_config_and_stress(cfg_iso_3x, snap)
        self.assertFalse(ev_iso_3x.approved)
        self.assertFalse(ev_iso_3x.summary["stress_40_pass"])
        self.assertTrue(any("逐倉" in r and "40%" in r for r in ev_iso_3x.reject_reasons))

        # 6) Invalid percentage combination (> 70% carry+reserve) -> REJECTED
        cfg_bad_pct = LitePortfolioConfig(carry_spot_pct=D("45"), reserve_pct=D("35"))
        ev_bp = evaluate_config_and_stress(cfg_bad_pct, snap)
        self.assertFalse(ev_bp.approved)
        self.assertTrue(any("合計不得超過 70%" in r for r in ev_bp.reject_reasons))

    def test_any_capital_paper_step_rebalance_buffer_and_cold_restart_reconcile(self):
        with tempfile.TemporaryDirectory() as td:
            wdir = Path(td) / "lite-ui"
            eng1 = LitePaperEngine(work_dir=wdir, market_store=self.real_store)

            # Reset to non-1000 arbitrary capital (matches user's real Demo equity 4961.14 U)
            eng1.reset_paper(total_capital_usdt=D("4961.14"), preset_id="recommended")
            ov0 = eng1.get_overview()
            self.assertEqual(ov0["mode"], "paper")
            self.assertTrue(ov0["zero_key_ready"])
            self.assertEqual(ov0["account"]["td_mode"], "cross")
            self.assertEqual(ov0["account"]["total_equity_usdt"], "4961.14")
            self.assertEqual(ov0["pools"]["reserve_cash_usdt"], "0.00")

            # Step 1 (initial open) + Step 2 (advance 3 days with funding accrual)
            s1 = eng1.step_rebalance(advance_days=1)
            self.assertTrue(s1["ok"])
            self.assertGreater(s1["executed_orders_count"], 0)
            self.assertTrue(s1["reconcile"]["reconciled"])

            s2 = eng1.step_rebalance(advance_days=3)
            self.assertTrue(s2["ok"])
            self.assertGreater(s2["funding_events_count"], 0)
            self.assertTrue(s2["reconcile"]["reconciled"])
            self.assertEqual(D(s2["reconcile"]["max_qty_drift"]), ZERO)
            self.assertEqual(D(s2["reconcile"]["fee_drift_usdt"]), ZERO)
            self.assertEqual(D(s2["reconcile"]["funding_drift_usdt"]), ZERO)

            # Verify rebalance_buffer_pct actually skips small same-direction drift (< 12%)
            with eng1._connect() as conn:
                cfg = LitePortfolioConfig.from_dict(eng1._kv_get(conn, "config", {}))
                idx = int(eng1._kv_get(conn, "bar_index", 0))
                snap = self.real_store.snapshot_at(idx)
                cur_v = {}
                for r in conn.execute("SELECT strategy_id, inst_id, qty FROM virtual_positions").fetchall():
                    cur_v.setdefault(r["strategy_id"], {})[r["inst_id"]] = D(r["qty"])
                # Nudge every existing position by only +4% (< 12% buffer)
                nudged = {
                    sid: {inst: q * D("1.04") for inst, q in m.items()}
                    for sid, m in cur_v.items()
                }
                buf_res = eng1._apply_single_writer_deltas(
                    conn,
                    cfg=cfg,
                    prices=snap["latest_prices"],
                    target_virtual=nudged,
                    exec_modes={},
                    run_key="buf_test_1",
                    reason="buf_test",
                    block_increase=False,
                )
                self.assertEqual(len(buf_res["executed_orders"]), 0)
                self.assertTrue(any("within_rebalance_buffer" in s for s in buf_res["skipped"]))

            ov_mid = eng1.get_overview()

            # Cold restart: open brand new LitePaperEngine pointing to same SQLite DB
            eng2 = LitePaperEngine(work_dir=wdir, market_store=self.real_store)
            ov_restarted = eng2.get_overview()
            self.assertTrue(ov_restarted["reconcile"]["reconciled"])
            self.assertEqual(ov_restarted["step_count"], ov_mid["step_count"])
            self.assertEqual(ov_restarted["account"]["total_equity_usdt"], ov_mid["account"]["total_equity_usdt"])

            # Non-zero reserve_pct (15%) stays strictly isolated across rebalances and cold restarts
            wdir_res = Path(td) / "lite-reserve"
            eng_r1 = LitePaperEngine(work_dir=wdir_res, market_store=self.real_store)
            eng_r1.reset_paper(total_capital_usdt=D("2000"), preset_id="steady")
            ap_r = eng_r1.apply_config({"reserve_pct": "15", "carry_spot_pct": "20"})
            self.assertTrue(ap_r["applied"])
            eng_r1.step_rebalance(advance_days=2)
            ov_r1 = eng_r1.get_overview()
            self.assertEqual(D(ov_r1["pools"]["reserve_pct"]), D("15"))
            self.assertEqual(ov_r1["pools"]["reserve_cash_usdt"], "300.00")
            eng_r2 = LitePaperEngine(work_dir=wdir_res, market_store=self.real_store)
            ov_r2 = eng_r2.get_overview()
            self.assertEqual(ov_r2["pools"]["reserve_cash_usdt"], "300.00")
            self.assertTrue(ov_r2["reconcile"]["reconciled"])

    def test_single_strategy_exit_does_not_flatten_other_strategies(self):
        with tempfile.TemporaryDirectory() as td:
            eng = LitePaperEngine(work_dir=Path(td), market_store=self.real_store)
            eng.step_rebalance(advance_days=1)
            tv_before = eng.get_trading_view()
            self.assertGreater(len(tv_before["reconcile_rows"]), 0)

            res = eng.exit_single_strategy("carry_3_spot_swap")
            self.assertTrue(res["ok"], msg=str(res))
            self.assertTrue(res["reconcile"]["reconciled"])

            tv_after = eng.get_trading_view()
            self.assertFalse(tv_after["strategy_enabled"]["carry_3_spot_swap"])
            self.assertTrue(tv_after["strategy_enabled"]["core_tsmom_1d"])
            for cp in tv_after["carry_pairs"]:
                self.assertEqual(D(cp["spot_qty"]), ZERO)
                self.assertEqual(D(cp["swap_qty"]), ZERO)
            self.assertTrue(tv_after["reconcile"]["reconciled"])
            self.assertEqual(D(tv_after["reconcile"]["max_qty_drift"]), ZERO)

    def test_four_actions_presets_any_capital_reset_and_api_endpoints(self):
        with tempfile.TemporaryDirectory() as td:
            app = create_lite_app(
                project_root=Path.cwd(),
                data_dir=self.archive_dir,
                work_dir=Path(td) / "ui-work",
                dist_dir=Path(td) / "no-dist",
                external_kill_switch_path=Path(td) / "no-ks.jsonl",
            )
            client = TestClient(app)

            # 1) Health verifies standalone v3 cold start with zero Pro dependency & Live hard locked
            h = client.get("/api/lite/health")
            self.assertEqual(h.status_code, 200)
            hj = h.json()
            self.assertEqual(hj["version"], "0.4.0-demo-cut2")
            self.assertFalse(hj["pro_modules_loaded"])
            self.assertTrue(hj["live_locked"])
            self.assertTrue(hj["zero_key_ready"])

            # 2) Strategies exposes 3 presets + 4 cards; preview/apply guards invalid pct/isolated 3x
            st = client.get("/api/lite/strategies")
            self.assertEqual(st.status_code, 200)
            stj = st.json()
            self.assertEqual(len(stj["presets"]), len(PRESET_PROFILES))
            self.assertEqual(len(stj["history_cards"]), 4)

            bad_apply = client.post(
                "/api/lite/config/apply",
                json={"patch": {"td_mode": "isolated", "contract_leverage": "4"}},
            )
            self.assertEqual(bad_apply.status_code, 422)
            self.assertFalse(bad_apply.json()["applied"])

            ok_apply = client.post(
                "/api/lite/config/apply",
                json={"patch": {"preset_id": "steady"}},
            )
            self.assertEqual(ok_apply.status_code, 200)
            self.assertTrue(ok_apply.json()["applied"])
            self.assertEqual(ok_apply.json()["candidate_config"]["directional_multiplier"], "2.00")

            # 3) Reset with arbitrary capital 2500 U & recommended preset
            r_rst = client.post(
                "/api/lite/paper/reset",
                json={"total_capital_usdt": "2500", "preset_id": "recommended"},
            )
            self.assertEqual(r_rst.status_code, 200)
            self.assertEqual(r_rst.json()["overview"]["account"]["total_equity_usdt"], "2500.00")
            self.assertEqual(r_rst.json()["overview"]["account"]["directional_multiplier"], "3.00")

            # 4) Step Paper -> Pause -> Cancel -> Flatten (confirm text guarded!)
            r_step = client.post("/api/lite/paper/step", json={"advance_days": 1})
            self.assertEqual(r_step.status_code, 200)
            self.assertTrue(r_step.json()["overview"]["reconcile"]["reconciled"])

            r_pause = client.post("/api/lite/actions/pause", json={"paused": True})
            self.assertEqual(r_pause.status_code, 200)
            self.assertTrue(r_pause.json()["trading"]["pause_new_entries"])

            r_cancel = client.post("/api/lite/actions/cancel-orders")
            self.assertEqual(r_cancel.status_code, 200)

            r_kill_bad = client.post("/api/lite/actions/flatten-all", json={"confirm_text": "wrong"})
            self.assertEqual(r_kill_bad.status_code, 400)

            r_kill_ok = client.post("/api/lite/actions/flatten-all", json={"confirm_text": "全平清倉", "reason": "test"})
            self.assertEqual(r_kill_ok.status_code, 200)
            tj = r_kill_ok.json()["trading"]
            self.assertTrue(tj["killed"])
            self.assertEqual(len(tj["reconcile_rows"]), 0)
            self.assertTrue(tj["reconcile"]["reconciled"])
            exec_insts = [o["inst_id"] for o in r_kill_ok.json()["action"]["executed_orders"]]
            swap_indices = [i for i, sym in enumerate(exec_insts) if sym.endswith("-SWAP")]
            spot_indices = [i for i, sym in enumerate(exec_insts) if not sym.endswith("-SWAP")]
            if swap_indices and spot_indices:
                self.assertLess(max(swap_indices), min(spot_indices))

            # 5) Fixed-parameter backtest API works with 3.0x multiplier & arbitrary capital
            r_bt = client.post(
                "/api/lite/backtest/run",
                json={
                    "strategy_id": "core_tsmom_1d",
                    "initial_capital_usdt": "4961",
                    "multiplier": "3.0",
                    "lookback_days": 45,
                },
            )
            self.assertEqual(r_bt.status_code, 200)
            btj = r_bt.json()
            self.assertEqual(btj["params"]["multiplier"], "3.0")
            self.assertGreater(len(btj["curve"]), 3)

            # 6) Extensions scans strategies/ read-only and reports Live hard locked
            r_ext = client.get("/api/lite/extensions")
            self.assertEqual(r_ext.status_code, 200)
            ej = r_ext.json()
            env_map = {e["id"]: e for e in ej["environments"]}
            self.assertEqual(env_map["paper"]["status"], "active")
            self.assertIn(env_map["demo"]["status"], ("ready", "needs_key"))
            self.assertEqual(env_map["live"]["status"], "hard_locked")
            self.assertEqual(len(ej["demo_48h_checklist"]), 6)
            core_strat = next((s for s in ej["folder_strategies"] if s["strategy_id"] == "core-tsmom-1d"), None)
            self.assertIsNotNone(core_strat)
            self.assertTrue(core_strat["static_ok"])
            self.assertTrue(bool(core_strat["source_sha256"]))

    def test_backtest_all_four_strategies_decimal_clean(self):
        for sid in ("carry_3_spot_swap", "core_tsmom_1d", "donchian_ens_9", "xsmom_14d_stagger7"):
            out = run_fixed_param_backtest(self.synth_store, strategy_id=sid, multiplier=D("3.0"), lookback_days=45)
            self.assertEqual(out["strategy_id"], sid)
            self.assertGreater(len(out["curve"]), 3)

    def test_carry_jump_pair_reduction_triggers_on_plus_25_pct_surge(self):
        with tempfile.TemporaryDirectory() as td:
            eng = LitePaperEngine(work_dir=Path(td), market_store=self.real_store)
            eng.step_rebalance(advance_days=1)
            with eng._connect() as conn:
                row = conn.execute(
                    "SELECT avg_entry_px FROM virtual_positions WHERE strategy_id='carry_3_spot_swap' AND inst_id='DOGE-USDT-SWAP'"
                ).fetchone()
                self.assertIsNotNone(row)
                fake_low_entry = str(round(D(row["avg_entry_px"]) * D("0.70"), 6))
                conn.execute(
                    "UPDATE virtual_positions SET avg_entry_px = ? WHERE strategy_id='carry_3_spot_swap' AND inst_id='DOGE-USDT-SWAP'",
                    (fake_low_entry,),
                )
            res = eng.step_rebalance(advance_days=1)
            self.assertTrue(res["ok"])
            self.assertTrue(any("DOGE" in msg and "成對縮倉" in msg for msg in res["jump_protections"]))
            self.assertTrue(res["reconcile"]["reconciled"])

    def test_zero_coupling_to_full_catos_pro_backend_and_unified_workspace_mount(self):
        import ast

        # Only shared fail-closed catos.kill_switch and stateless catos.okx_shared are permitted inside catos_lite
        allowed_catos_mods = {"catos.kill_switch", "catos.okx_shared"}
        py_bad: list[tuple[str, str]] = []
        for p in sorted(Path("catos_lite").glob("*.py")):
            tree = ast.parse(p.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[0] == "catos":
                    if node.module not in allowed_catos_mods:
                        py_bad.append((str(p), node.module))
                    for alias in node.names:
                        full = f"{node.module}.{alias.name}" if node.module == "catos" else node.module
                        if full not in allowed_catos_mods:
                            py_bad.append((str(p), full))
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name.split(".")[0] == "catos" and alias.name not in allowed_catos_mods:
                            py_bad.append((str(p), alias.name))
        self.assertEqual(py_bad, [], msg=f"catos_lite coupled to unauthorized catos module: {py_bad}")

        # Forked 5-page Lite UI is retired; unified CatOS UI lives in frontend/cat-os-vite/src
        self.assertFalse(Path("frontend/cat-os-vite/src/lite").exists())
        self.assertFalse(Path("frontend/cat-os-vite/lite.html").exists())
        self.assertFalse(Path("start-lite.bat").exists())
        self.assertTrue(Path("frontend/cat-os-vite/src/components/catos/shell.tsx").is_file())

        # Unified workspace_api mounts /api/portfolio/* & /api/lite/* with full test isolation & cross-site guards
        from catos.workspace_api import create_app

        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            uapp = create_app(
                output_dir=tpath / "research",
                evidence_root=tpath / "evidence",
                simulation_root=tpath / "simulation",
                demo_bot_root=tpath / "demo-bot",
                portfolio_root=tpath / "core-portfolio",
                portfolio_data_dir=self.archive_dir,
            )
            with TestClient(uapp, base_url="http://127.0.0.1:8770") as uc:
                h = uc.get("/api/portfolio/health")
                self.assertEqual(h.status_code, 200)
                self.assertEqual(h.json()["edition"], "catos")
                self.assertTrue(h.json()["pro_modules_loaded"])

                # Verify isolated kill-switch path (never reads production outputs/controls/kill-switch.jsonl)
                self.assertTrue(str(uapp.state.engine.external_kill_switch_path).startswith(str(tpath)))

                ov = uc.get("/api/portfolio/overview")
                self.assertEqual(ov.status_code, 200)
                self.assertEqual(len(ov.json()["strategies"]), 4)

                blocked = uc.post(
                    "/api/portfolio/paper/step",
                    json={"advance_days": 1},
                    headers={"Origin": "https://evil.example"},
                )
                self.assertEqual(blocked.status_code, 403)

                blocked_compat = uc.post(
                    "/api/lite/paper/step",
                    json={"advance_days": 1},
                    headers={"Origin": "https://evil.example"},
                )
                self.assertEqual(blocked_compat.status_code, 403)

                blocked_get_xsite = uc.get(
                    "/api/portfolio/demo/status",
                    headers={"Sec-Fetch-Site": "cross-site"},
                )
                self.assertEqual(blocked_get_xsite.status_code, 403)

                allowed = uc.post(
                    "/api/portfolio/paper/step",
                    json={"advance_days": 1},
                    headers={"Origin": "http://127.0.0.1:8770"},
                )
                self.assertEqual(allowed.status_code, 200)
                self.assertTrue(allowed.json()["step"]["ok"])


if __name__ == "__main__":
    unittest.main()
