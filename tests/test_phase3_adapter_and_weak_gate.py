"""Unit and integration tests for Phase 3 Folder Adapter, WEAK Follow Gate, and V2 Shadow Follow."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

from fastapi.testclient import TestClient
from shadow_archive_fixture import END_MS, write_archive

from catos.research import Candle
from catos_lite.api import create_lite_app
from catos_lite.folder_adapter import (
    TIMEFRAME_MS,
    FolderSlotSpec,
    VirtualSlotPosition,
    apply_folder_risk_boundary,
    evaluate_folder_slot,
    update_opened_at_ms,
    verify_folder_slot_integrity,
)
from catos_lite.shadow_follow import (
    ShadowFollowEngine,
    ShadowSlotConfig,
    assert_not_fail_blacklisted,
    compute_crowding_short_only_targets,
    evaluate_objective_and_kill_criteria,
)
from catos_lite.strategy_approval import StrategyApprovalLedger, verify_folder_strategy
from catos_lite.ledger import MarketSeriesStore

REPO = Path(__file__).resolve().parents[1]
D = Decimal


def _make_candles(count: int, timeframe: str, *, start_ms: int = 1_700_000_000_000, trend: str = "up") -> list[Candle]:
    tf_ms = TIMEFRAME_MS[timeframe]
    bars: list[Candle] = []
    px = D("50000")
    for i in range(count):
        ot = start_ms + i * tf_ms
        delta = D("120") if trend == "up" else D("-120")
        o = px
        c = max(D("1000"), o + delta)
        h = max(o, c) + D("80")
        lo = min(o, c) - D("80")
        bars.append(Candle(open_time_ms=ot, open=o, high=h, low=lo, close=c, closed=True))
        px = c
    return bars


class Phase3FolderAdapterTests(unittest.TestCase):
    def test_opened_at_ms_state_machine_invariants(self) -> None:
        # 0 -> long sets fill time
        t1 = update_opened_at_ms(D("0"), D("2"), None, 1000)
        self.assertEqual(t1, 1000)
        # Same direction add keeps original open timestamp (never overwritten)
        t2 = update_opened_at_ms(D("2"), D("5"), t1, 2000)
        self.assertEqual(t2, 1000)
        # Same direction trim keeps original open timestamp
        t3 = update_opened_at_ms(D("5"), D("1"), t2, 3000)
        self.assertEqual(t3, 1000)
        # Reversal through zero sets new timestamp
        t4 = update_opened_at_ms(D("1"), D("-2"), t3, 4000)
        self.assertEqual(t4, 4000)
        # Flatten clears to None
        t5 = update_opened_at_ms(D("-2"), D("0"), t4, 5000)
        self.assertIsNone(t5)

    def test_example_sma_cross_4h_and_dual_thrust_1h_evaluate_to_allocations(self) -> None:
        # 4H example-sma-cross
        bars_4h = _make_candles(80, "4h", trend="up")
        now_ms = bars_4h[-1].open_time_ms + TIMEFRAME_MS["4h"] + 1000
        slot_4h = FolderSlotSpec(
            slot_id="folder:example-sma-cross@4h",
            folder="example-sma-cross",
            inst_id="BTC-USDT-SWAP",
            timeframe="4h",
            alloc_pct=D("5"),
            max_leverage=D("1.0"),
            quantity=D("1"),
            params={"fast": 20, "slow": 50},
            require_approval=False,
        )
        res = evaluate_folder_slot(
            REPO,
            slot_4h,
            candles=bars_4h,
            position=VirtualSlotPosition(balance=D("1000"), equity=D("1000")),
            portfolio_equity_usdt=D("20000"),
            now_ms=now_ms,
        )
        self.assertTrue(res.ok)
        self.assertTrue(res.should_trade)
        self.assertIsNotNone(res.allocation)
        assert res.allocation is not None
        self.assertGreater(res.allocation.target_notional_usdt, D("0"))
        self.assertEqual(res.allocation.inst_id, "BTC-USDT-SWAP")
        self.assertEqual(res.timeframe, "4h")

        # 1H example-dual-thrust
        bars_1h = _make_candles(60, "1h", trend="up")
        now_1h = bars_1h[-1].open_time_ms + TIMEFRAME_MS["1h"] + 1000
        slot_1h = FolderSlotSpec(
            slot_id="folder:example-dual-thrust@1h",
            folder="example-dual-thrust",
            inst_id="ETH-USDT-SWAP",
            timeframe="1h",
            alloc_pct=D("5"),
            max_leverage=D("1.0"),
            quantity=D("2"),
            require_approval=False,
        )
        res_1h = evaluate_folder_slot(
            REPO,
            slot_1h,
            candles=bars_1h,
            position=VirtualSlotPosition(balance=D("1000"), equity=D("1000")),
            portfolio_equity_usdt=D("20000"),
            now_ms=now_1h,
        )
        self.assertTrue(res_1h.ok)
        self.assertTrue(res_1h.should_trade)
        self.assertEqual(res_1h.timeframe, "1h")

    def test_bar_gap_and_unclosed_bar_fail_closed_without_empty_flatten(self) -> None:
        bars = _make_candles(70, "4h", trend="up")
        # Inject a 1-bar gap near the tail
        broken = bars[:50] + bars[51:]
        now_ms = broken[-1].open_time_ms + TIMEFRAME_MS["4h"] + 1000
        slot = FolderSlotSpec(
            slot_id="folder:example-sma-cross@4h",
            folder="example-sma-cross",
            timeframe="4h",
            require_approval=False,
        )
        res = evaluate_folder_slot(
            REPO,
            slot,
            candles=broken,
            position=VirtualSlotPosition(contracts=D("1"), opened_at_ms=1000),
            portfolio_equity_usdt=D("20000"),
            now_ms=now_ms,
        )
        self.assertFalse(res.ok)
        self.assertFalse(res.should_trade)
        self.assertIsNone(res.allocation)
        self.assertTrue(res.reason.startswith("bar_gap:"))

    def test_hash_tamper_and_approval_revocation_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dst = root / "strategies" / "example-sma-cross"
            shutil.copytree(REPO / "strategies" / "example-sma-cross", dst)
            ledger = StrategyApprovalLedger(root / "approvals.jsonl")
            mstore = MarketSeriesStore(None)
            ver = verify_folder_strategy(root, "example-sma-cross", mstore)
            self.assertTrue(ver["verifiable"])
            app_rec = ledger.append_approval(verification=ver, confirm_text="核准策略", operator_note="test")

            slot = FolderSlotSpec(
                slot_id="folder:example-sma-cross@4h",
                folder="example-sma-cross",
                timeframe="4h",
                require_approval=True,
                pinned_source_sha256=ver["source_sha256"],
                pinned_manifest_sha256=ver["manifest_sha256"],
            )
            rep_ok = verify_folder_slot_integrity(root, slot, approval_ledger=ledger)
            self.assertTrue(rep_ok.ok)

            # Tamper 1 byte in strategy.py -> fail-closed immediately
            py_path = dst / "strategy.py"
            orig_bytes = py_path.read_bytes()
            py_path.write_bytes(orig_bytes + b"\n")
            rep_tamper = verify_folder_slot_integrity(root, slot, approval_ledger=ledger)
            self.assertFalse(rep_tamper.ok)
            self.assertEqual(rep_tamper.reason, "source_hash_mismatch")

            # Restore exact original bytes, then revoke approval -> fail-closed immediately
            py_path.write_bytes(orig_bytes)
            ledger.append_revoke(approval_id=app_rec["approval_id"], confirm_text="撤銷核准", reason="test")
            rep_revoked = verify_folder_slot_integrity(root, slot, approval_ledger=ledger)
            self.assertFalse(rep_revoked.ok)
            self.assertEqual(rep_revoked.reason, "approval_missing_or_revoked")

    def test_folder_risk_boundary_enforces_alt_short_cap_and_tail_restricted(self) -> None:
        raw = {
            "folder:a": {"SOL-USDT-SWAP": D("-2500"), "DOGE-USDT-SWAP": D("-1800")},
            "folder:b": {"BTC-USDT-SWAP": D("4000")},
        }
        capped, notes = apply_folder_risk_boundary(
            raw,
            equity_usdt=D("10000"),
            single_coin_cap_pct=D("25"),
            max_total_short_pct=D("35"),
            alt_short_cap_pct=D("10"),
            tail_restricted_insts=frozenset({"DOGE-USDT-SWAP"}),
        )
        # BTC long capped at 25% of 10,000 = 2,500
        self.assertEqual(capped["folder:b"]["BTC-USDT-SWAP"], D("2500.00"))
        # SOL alt short capped at 10% of 10,000 = -1,000
        self.assertEqual(capped["folder:a"]["SOL-USDT-SWAP"], D("-1000.00"))
        # DOGE is TAIL_RESTRICTED -> short cleared to 0
        self.assertNotIn("DOGE-USDT-SWAP", capped["folder:a"])
        self.assertTrue(notes)


class WeakGateAndShadowFollowTests(unittest.TestCase):
    def test_fail_blacklist_rejects_closed_fail_families(self) -> None:
        for bad in ("liq_4h_long", "ibs_uptrend_1d", "top3-s2-breakout", "vb_ma5_hirange", "dip_basket_h1", "delisting_short", "listing_short", "kol_distill_v1"):
            with self.assertRaises(ValueError):
                assert_not_fail_blacklisted(bad)

    def test_weak_alloc_caps_enforced_in_registry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            eng = ShadowFollowEngine(project_root=REPO, work_dir=Path(tmp))
            with self.assertRaises(ValueError):
                eng.register_slot(
                    ShadowSlotConfig(
                        slot_id="weak_too_big",
                        strategy_kind="v2_funding_panic_long",
                        gate_tier="weak",
                        label="超限 WEAK",
                        alloc_pct=D("6.0"),
                        initial_equity_usdt=D("1000"),
                    )
                )
            # Three 5% WEAK slots reach 15% cap; fourth must be rejected
            for idx in range(3):
                eng.register_slot(
                    ShadowSlotConfig(
                        slot_id=f"weak_ok_{idx}",
                        strategy_kind="v2_funding_panic_long",
                        gate_tier="weak",
                        label=f"WEAK #{idx}",
                        alloc_pct=D("5.0"),
                        initial_equity_usdt=D("1000"),
                    )
                )
            with self.assertRaises(ValueError):
                eng.register_slot(
                    ShadowSlotConfig(
                        slot_id="weak_overflow",
                        strategy_kind="crowding_short_only",
                        gate_tier="weak",
                        label="WEAK overflow",
                        alloc_pct=D("1.0"),
                        initial_equity_usdt=D("1000"),
                    )
                )

    def test_crowding_short_only_blocks_missing_data_and_caps_alt_shorts(self) -> None:
        # Missing universe -> blocked (never empty target flatten)
        ok_b, reason_b, t_b = compute_crowding_short_only_targets({}, {}, equity_usdt=D("10000"))
        self.assertFalse(ok_b)
        self.assertTrue(reason_b.startswith("blocked:"))
        self.assertEqual(t_b, {})

        # Valid crowded funding on altcoins -> capped <= 8% NAV each, short only
        f_hist = {
            "SOL-USDT-SWAP": [D("0.0001")] * 11 + [D("0.0012")] * 3,
            "DOGE-USDT-SWAP": [D("0.0001")] * 11 + [D("0.0010")] * 3,
            "BTC-USDT-SWAP": [D("0.0001")] * 14,
            "ETH-USDT-SWAP": [D("0.0001")] * 14,
        }
        c_hist = {sym: [D("100") + D(i) for i in range(35)] for sym in f_hist}
        ok_c, _, targets = compute_crowding_short_only_targets(f_hist, c_hist, equity_usdt=D("10000"))
        self.assertTrue(ok_c)
        self.assertTrue(targets)
        for _sym, notional in targets.items():
            self.assertLess(notional, D("0"))
            self.assertLessEqual(abs(notional), D("800.00"))

    def test_objective_and_kill_criteria_enforce_mdd_and_net_ev_floor(self) -> None:
        # K1: MDD > 1.5x baseline (12% * 1.5 = 18%) -> killed
        obj1, ks1, kr1 = evaluate_objective_and_kill_criteria(
            gate_tier="weak",
            initial_equity=D("1000"),
            current_equity=D("810"),
            max_dd_pct=D("19.0"),
            baseline_mdd_pct=D("12.0"),
            cumulative_turnover=D("2.0"),
            total_fees_usdt=D("1.0"),
            signal_switches=4,
            trade_count=6,
            days_observed=15,
        )
        self.assertEqual(ks1, "killed")
        self.assertTrue(any(k.startswith("K1_MDD_BREACH") for k in kr1))

        # K2: Mature 60 days with net PnL <= 0 -> floor breached & killed even with high engagement
        obj2, ks2, kr2 = evaluate_objective_and_kill_criteria(
            gate_tier="weak",
            initial_equity=D("1000"),
            current_equity=D("990"),
            max_dd_pct=D("3.0"),
            baseline_mdd_pct=D("12.0"),
            cumulative_turnover=D("5.0"),
            total_fees_usdt=D("2.5"),
            signal_switches=20,
            trade_count=35,
            days_observed=60,
        )
        self.assertEqual(ks2, "killed")
        self.assertFalse(obj2["net_ev_floor_ok"])
        self.assertEqual(obj2["composite_score"], "FLOOR_BREACHED")
        self.assertTrue(any(k.startswith("K2_NET_EV_BREACH") for k in kr2))

    def test_api_bootstrap_and_tick_runs_v2_weak_and_folder_slot(self) -> None:
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch("catos_lite.shadow_follow._now_ms", return_value=END_MS + 60_000),
        ):
            archive = write_archive(Path(tmp) / "archive")
            app = create_lite_app(project_root=REPO, data_dir=archive, work_dir=Path(tmp) / "work")
            client = TestClient(app)

            r_bad = client.post("/api/portfolio/shadow-follow/bootstrap", json={"base_nav_usdt": "NaN"})
            self.assertEqual(r_bad.status_code, 400)

            # Before operator approval, bootstrap mounts only the 3 built-in slots (unapproved folder stays excluded)
            r_boot_unapproved = client.post("/api/portfolio/shadow-follow/bootstrap", json={"base_nav_usdt": "64750"})
            self.assertEqual(r_boot_unapproved.status_code, 200)
            self.assertEqual(r_boot_unapproved.json()["summary"]["total_slots"], 3)
            self.assertEqual(r_boot_unapproved.json()["summary"]["folder_adapter_slots"], [])

            # Explicit operator approval enables the example-sma-cross folder slot
            sma_item = next(
                x
                for x in client.get("/api/portfolio/extensions").json()["folder_strategies"]
                if x["folder"] == "example-sma-cross"
            )
            r_app = client.post(
                "/api/portfolio/strategies/folder/example-sma-cross/approve",
                json={
                    "confirm_text": "核准策略",
                    "operator_note": "phase3-api-test",
                    "expected_source_sha256": sma_item["source_sha256"],
                    "expected_manifest_sha256": sma_item["manifest_sha256"],
                },
            )
            self.assertEqual(r_app.status_code, 200, r_app.text)

            r_boot = client.post("/api/portfolio/shadow-follow/bootstrap", json={"base_nav_usdt": "64750"})
            self.assertEqual(r_boot.status_code, 200)
            boot_data = r_boot.json()
            self.assertTrue(boot_data["live_locked"])
            self.assertEqual(boot_data["summary"]["total_slots"], 4)
            self.assertEqual(
                sorted(boot_data["summary"]["weak_slots"]),
                ["crowding_short_only", "v2_funding_panic_long"],
            )
            self.assertEqual(boot_data["summary"]["weak_committed_alloc_pct"], "10.0")

            r_tick = client.post("/api/portfolio/shadow-follow/tick", json={"source": "local_archive"})
            self.assertEqual(r_tick.status_code, 200)
            tick_data = r_tick.json()
            self.assertTrue(tick_data["ok"])
            by_id = {r["slot_id"]: r for r in tick_data["results"]}
            self.assertTrue(by_id["v2_4core_carver_idm"]["ok"])
            self.assertTrue(by_id["v2_funding_panic_long"]["ok"])
            self.assertTrue(by_id["crowding_short_only"]["ok"])
            self.assertTrue(by_id["folder:example-sma-cross@4h"]["ok"])
            # Folder slot actually opened a position with persisted opened_at_ms
            folder_res = by_id["folder:example-sma-cross@4h"]
            self.assertIn("BTC-USDT-SWAP", folder_res["positions"])
            self.assertIn("BTC-USDT-SWAP", folder_res["opened_at_ms"])
            first_open_ms = folder_res["opened_at_ms"]["BTC-USDT-SWAP"]

            # Second tick on same closed bar keeps opened_at_ms unchanged (idempotent, no drift)
            r_tick2 = client.post(
                "/api/portfolio/shadow-follow/tick",
                json={"slot_id": "folder:example-sma-cross@4h", "source": "local_archive"},
            )
            self.assertEqual(r_tick2.status_code, 200)
            self.assertEqual(r_tick2.json()["results"]["opened_at_ms"]["BTC-USDT-SWAP"], first_open_ms)

            r_fs = client.get("/api/portfolio/folder-slots")
            self.assertEqual(r_fs.status_code, 200)
            fs_data = r_fs.json()
            self.assertEqual(fs_data["phase"], "phase3_folder_adapter")
            self.assertTrue(fs_data["contract"]["opened_at_ms_subledger_tracked"])
            self.assertEqual(len(fs_data["mounted_slots"]), 1)


if __name__ == "__main__":
    unittest.main()
