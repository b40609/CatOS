"""開源試用版的預設值與對外規則（2026-12-22 起，2026-12-25 收緊為 10%/15% 日損與收租預設關閉）。

倍率：新安裝一律 1 倍，使用者自己調；日損預設 10% 停新增／15% 全平；收租預設關閉（0%，留全倉 USDT 現金池）。
已經存好的設定（含 2026-12-07 前未寫入 hard_daily_loss_pct 的舊帳本）與執行中的實例不因預設改變而變動。
零網路、只寫暫存目錄、不開啟任何金鑰檔。
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sqlite3
import tempfile
import threading
import unittest
import warnings
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest import mock

from catos import kill_switch as shared_ks
from catos import okx_demo, okx_demo_exchange, protection
from catos_lite.api import LITE_VERSION, BacktestRequest
from catos_lite.broker import CATOS_ORDER_TAG, OrderResult
from catos_lite.config import (
    DIRECTIONAL_STRATEGY_IDS,
    LEGACY_HARD_DAILY_LOSS_PCT,
    PRESET_PROFILES,
    LitePortfolioConfig,
)
from catos_lite.demo_instances import INSTANCE_KV, load_instances, peek_instances
from catos_lite.ledger import LitePaperEngine, MarketSeriesStore
from catos_lite.okx_demo_client import OkxDemoBroker
from catos_lite.okx_demo_execution import execute_demo_rebalance
from catos_lite.okx_demo_reconcile import preflight_demo_account
from catos_lite.okx_demo_store import DemoExecutionStore
from catos_lite.okx_demo_types import PORTFOLIO_CREDENTIALS_ENV, DemoBrokerError, DemoCredentials, resolve_credentials_path
from catos_lite.portfolio_runtime import PortfolioRuntime
from catos_lite.risk import compute_virtual_and_net_targets, evaluate_config_and_stress

REPO = Path(__file__).resolve().parents[1]
D = Decimal


class DefaultMultiplierTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))

    def _engine(self) -> LitePaperEngine:
        return LitePaperEngine(work_dir=self.root / "paper", market_store=MarketSeriesStore(data_dir=self.root / "none"))

    def test_fresh_install_starts_at_one_x_everywhere(self):
        cfg = self._engine().get_config()
        self.assertEqual(cfg.directional_multiplier, D(1))
        instances = load_instances(DemoExecutionStore(self.root / "demo"), cfg)
        self.assertEqual({sid: D(instances[sid]["multiplier"]) for sid in DIRECTIONAL_STRATEGY_IDS},
                         dict.fromkeys(DIRECTIONAL_STRATEGY_IDS, D(1)))
        self.assertEqual(D(BacktestRequest(strategy_id="core_tsmom_1d").multiplier), D(1))

    def test_default_config_is_exactly_its_preset(self):
        """預設檔位的每個值都要和 dataclass 預設一致，否則舊帳本缺欄位時會補到不同的數字。"""
        cfg = LitePortfolioConfig()
        for key, want in PRESET_PROFILES[cfg.preset_id].items():
            if key in ("id", "label", "summary"):
                continue
            have = getattr(cfg, key)
            self.assertEqual(have if isinstance(have, str) else D(have), want if isinstance(have, str) else D(want), key)

    def test_no_preset_above_one_x_is_labelled_recommended_or_default(self):
        for pid, preset in PRESET_PROFILES.items():
            if D(preset["directional_multiplier"]) > 1:
                self.assertNotIn("推薦", preset["label"], pid)
                self.assertNotIn("預設", preset["label"], pid)

    def test_user_can_raise_the_multiplier(self):
        eng = self._engine()
        eng.apply_config({"directional_multiplier": "2.00"})
        self.assertEqual(self._engine().get_config().directional_multiplier, D(2))

    def test_fresh_install_daily_loss_and_carry_defaults(self):
        eng = self._engine()
        cfg = eng.get_config()
        self.assertEqual(cfg.preset_id, "demo_first_1x")
        self.assertEqual(cfg.disaster_daily_loss_pct, D("10.0"))
        self.assertEqual(cfg.hard_daily_loss_pct, D("15.0"))
        self.assertEqual(cfg.carry_spot_pct, D("0"))
        self.assertFalse(cfg.strategy_enabled["carry_3_spot_swap"])
        for sid in DIRECTIONAL_STRATEGY_IDS:
            self.assertTrue(cfg.strategy_enabled[sid], sid)
        ov = eng.get_overview()
        self.assertEqual(D(ov["pools"]["carry_spot_pct"]), D("0"))
        self.assertEqual(D(ov["pools"]["usdt_pool_pct"]), D("100"))
        self.assertEqual(D(ov["account"]["disaster_daily_loss_pct"]), D("10.0"))
        instances = load_instances(DemoExecutionStore(self.root / "demo_fresh"), cfg)
        self.assertEqual(instances["carry_3_spot_swap"]["state"], "stopped")
        self.assertTrue(all(rec["state"] == "stopped" for rec in instances.values()))

    def test_carry_disabled_keeps_capital_in_usdt_pool_without_resizing_directional(self):
        store = MarketSeriesStore(data_dir=self.root / "none")
        snap = store.snapshot_at(store.default_paper_start_index())
        cfg_old = LitePortfolioConfig(
            carry_spot_pct=D("10"),
            disaster_daily_loss_pct=D("20.0"),
            hard_daily_loss_pct=D("30.0"),
            strategy_enabled={
                "carry_3_spot_swap": True,
                "core_tsmom_1d": True,
                "donchian_ens_9": True,
                "xsmom_14d_stagger7": True,
            },
        )
        cfg_new = LitePortfolioConfig()
        v_old, _, _, _, _ = compute_virtual_and_net_targets(cfg_old, snap)
        v_new, _, _, _, _ = compute_virtual_and_net_targets(cfg_new, snap)
        self.assertEqual(v_new["carry_3_spot_swap"], {})
        for sid in DIRECTIONAL_STRATEGY_IDS:
            self.assertEqual(v_new[sid], v_old[sid], f"cross mode should keep {sid} sizing unchanged")
        ev_old = evaluate_config_and_stress(cfg_old, snap)
        ev_new = evaluate_config_and_stress(cfg_new, snap)
        self.assertEqual(D(ev_new.summary["carry_spot_notional_usdt"]), D("0"))
        self.assertEqual(D(ev_new.summary["directional_equity_usdt"]), D("1000.00"))
        self.assertGreaterEqual(D(ev_new.summary["post_30_mgn_ratio_x"]), D(ev_old.summary["post_30_mgn_ratio_x"]))

    def test_saved_configs_and_running_instances_keep_their_values(self):
        for pid, preset in PRESET_PROFILES.items():
            saved = LitePortfolioConfig.from_dict({"preset_id": pid}).to_dict()
            with self.subTest(preset=pid):
                again = LitePortfolioConfig.from_dict(saved)
                self.assertEqual(again.to_dict(), saved)
                self.assertEqual(again.directional_multiplier, D(preset["directional_multiplier"]))
                self.assertEqual(again.disaster_daily_loss_pct, D(preset["disaster_daily_loss_pct"]))
                self.assertEqual(again.hard_daily_loss_pct, D(preset["hard_daily_loss_pct"]))

        # 2026-12-07 之前存下來的舊帳本沒有 hard_daily_loss_pct 與 max_total_short_pct：
        # 即使新安裝預設已改為 10%/15% 且收租關，舊帳本必須保留原本的 20%/30%（aggressive 25%/35%）與收租設定。
        legacy_cases = [
            ("demo_first_1x", "10.00", True, "20.0", LEGACY_HARD_DAILY_LOSS_PCT),
            ("demo_first_1x", "0.00", False, "20.0", LEGACY_HARD_DAILY_LOSS_PCT),
            ("steady", "10.00", True, "20.0", D("30")),
            ("recommended", "20.00", True, "20.0", D("30")),
            ("aggressive", "20.00", True, "25", D("35")),
        ]
        for pid, carry_pct, carry_on, soft_s, want_hard in legacy_cases:
            with self.subTest(legacy_preset=pid, carry_on=carry_on):
                legacy_saved = {
                    "total_capital_usdt": "64750.00",
                    "preset_id": pid,
                    "carry_spot_pct": carry_pct,
                    "reserve_pct": "0.00",
                    "td_mode": "cross",
                    "contract_leverage": "3",
                    "directional_multiplier": "2.00",
                    "single_coin_dir_cap_pct": "20.00",
                    "pause_new_entries": False,
                    "strategy_enabled": {
                        "carry_3_spot_swap": carry_on,
                        "core_tsmom_1d": True,
                        "donchian_ens_9": True,
                        "xsmom_14d_stagger7": True,
                    },
                    "disaster_daily_loss_pct": soft_s,
                }
                loaded = LitePortfolioConfig.from_dict(legacy_saved)
                self.assertEqual(loaded.disaster_daily_loss_pct, D(soft_s))
                self.assertEqual(loaded.hard_daily_loss_pct, want_hard)
                self.assertEqual(loaded.carry_spot_pct, D(carry_pct))
                self.assertEqual(loaded.strategy_enabled["carry_3_spot_swap"], carry_on)

        # 端到端 SQLite 既有帳本測試：寫入 2026-12-07 前／後既有設定後重開引擎，絕不被新預設覆蓋；
        # 之後只修改單一欄位（例如倍率）也維持原本的 20%/30% 與收租設定。
        for label, stored_cfg in (
            (
                "pre_20261207_no_hard_key",
                {
                    "total_capital_usdt": "64750.00",
                    "preset_id": "demo_first_1x",
                    "carry_spot_pct": "10.00",
                    "reserve_pct": "0.00",
                    "td_mode": "cross",
                    "contract_leverage": "3",
                    "directional_multiplier": "1.50",
                    "single_coin_dir_cap_pct": "20.00",
                    "strategy_enabled": {
                        "carry_3_spot_swap": True,
                        "core_tsmom_1d": True,
                        "donchian_ens_9": True,
                        "xsmom_14d_stagger7": True,
                    },
                    "disaster_daily_loss_pct": "20.0",
                },
            ),
            (
                "post_20261207_full_keys",
                {
                    "total_capital_usdt": "64750.00",
                    "preset_id": "demo_first_1x",
                    "carry_spot_pct": "0.00",
                    "reserve_pct": "0.00",
                    "td_mode": "cross",
                    "contract_leverage": "3",
                    "directional_multiplier": "2.00",
                    "single_coin_dir_cap_pct": "20.00",
                    "strategy_enabled": {
                        "carry_3_spot_swap": False,
                        "core_tsmom_1d": True,
                        "donchian_ens_9": True,
                        "xsmom_14d_stagger7": True,
                    },
                    "disaster_daily_loss_pct": "20.0",
                    "hard_daily_loss_pct": "30.0",
                    "max_total_short_pct": "35.0",
                },
            ),
        ):
            with self.subTest(sqlite_ledger=label):
                wdir = self.root / f"existing_{label}"
                mstore = MarketSeriesStore(data_dir=self.root / "none")
                eng0 = LitePaperEngine(work_dir=wdir, market_store=mstore)
                with eng0._connect() as conn:
                    eng0._kv_set(conn, "config", stored_cfg)
                eng_reopened = LitePaperEngine(work_dir=wdir, market_store=mstore)
                got = eng_reopened.get_config()
                self.assertEqual(got.disaster_daily_loss_pct, D("20.0"))
                self.assertEqual(got.hard_daily_loss_pct, D("30.0"))
                self.assertEqual(got.carry_spot_pct, D(stored_cfg["carry_spot_pct"]))
                self.assertEqual(
                    got.strategy_enabled["carry_3_spot_swap"],
                    stored_cfg["strategy_enabled"]["carry_3_spot_swap"],
                )
                patched = eng_reopened.apply_config({"directional_multiplier": "2.00"})
                self.assertTrue(patched["applied"])
                got2 = eng_reopened.get_config()
                self.assertEqual(got2.disaster_daily_loss_pct, D("20.0"))
                self.assertEqual(got2.hard_daily_loss_pct, D("30.0"))

        store = DemoExecutionStore(self.root / "demo2")
        store.kv_set(
            INSTANCE_KV,
            {
                "core_tsmom_1d": {"strategy_id": "core_tsmom_1d", "state": "running", "alloc_pct": "31", "multiplier": "2.0"},
                "donchian_ens_9": {"strategy_id": "donchian_ens_9", "state": "running", "alloc_pct": "30", "multiplier": "2.0"},
                "xsmom_14d_stagger7": {"strategy_id": "xsmom_14d_stagger7", "state": "running", "alloc_pct": "30", "multiplier": "2.0"},
                "carry_3_spot_swap": {"strategy_id": "carry_3_spot_swap", "state": "stopped", "alloc_pct": "10", "multiplier": "1"},
            },
        )
        loaded_inst = load_instances(store, LitePortfolioConfig())
        self.assertEqual(loaded_inst["core_tsmom_1d"]["multiplier"], "2.0")
        self.assertEqual(loaded_inst["core_tsmom_1d"]["alloc_pct"], "31")
        self.assertEqual(loaded_inst["carry_3_spot_swap"]["state"], "stopped")

    def test_release_version_aligned_across_backend_frontend_and_changelog(self):
        want = "0.5.0-beta.1"
        self.assertEqual(LITE_VERSION, want)
        pkg = json.loads((REPO / "frontend" / "cat-os-vite" / "package.json").read_text(encoding="utf-8"))
        lock = json.loads((REPO / "frontend" / "cat-os-vite" / "package-lock.json").read_text(encoding="utf-8"))
        self.assertEqual(pkg["version"], want)
        self.assertEqual(lock["version"], want)
        self.assertEqual(lock["packages"][""]["version"], want)
        changelog = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn(f"## [v{want}]", changelog)

    def test_partial_legacy_ledger_preserves_legacy_defaults_even_after_patch_or_reset(self):
        mstore = MarketSeriesStore(data_dir=self.root / "none")

        # 1) 已初始化帳本只存 {"directional_multiplier": "2"}：補缺須用舊版 20/30、收租 10% 開啟，
        # 且套用局部更新（改緩衝值）或未指定檔位重設後都維持舊預設，不被新安裝預設汙染。
        wdir = self.root / "partial_minimal"
        eng = LitePaperEngine(work_dir=wdir, market_store=mstore)
        with eng._connect() as conn:
            eng._kv_set(conn, "config", {"directional_multiplier": "2"})
        eng2 = LitePaperEngine(work_dir=wdir, market_store=mstore)
        c = eng2.get_config()
        self.assertEqual((c.disaster_daily_loss_pct, c.hard_daily_loss_pct), (D("20.0"), D("30.0")))
        self.assertEqual(c.carry_spot_pct, D("10"))
        self.assertTrue(c.strategy_enabled["carry_3_spot_swap"])
        self.assertEqual(c.directional_multiplier, D("2"))

        ap = eng2.apply_config({"rebalance_buffer_pct": "0.15"})
        self.assertTrue(ap["applied"])
        c_after_patch = LitePaperEngine(work_dir=wdir, market_store=mstore).get_config()
        self.assertEqual((c_after_patch.disaster_daily_loss_pct, c_after_patch.hard_daily_loss_pct), (D("20.0"), D("30.0")))
        self.assertEqual(c_after_patch.carry_spot_pct, D("10"))
        self.assertTrue(c_after_patch.strategy_enabled["carry_3_spot_swap"])
        self.assertEqual(c_after_patch.directional_multiplier, D("2"))

        eng2.reset_paper(total_capital_usdt=D("2000"))
        c_after_reset = LitePaperEngine(work_dir=wdir, market_store=mstore).get_config()
        self.assertEqual((c_after_reset.disaster_daily_loss_pct, c_after_reset.hard_daily_loss_pct), (D("20.0"), D("30.0")))
        self.assertEqual(c_after_reset.carry_spot_pct, D("10"))
        self.assertTrue(c_after_reset.strategy_enabled["carry_3_spot_swap"])

        # 2) 完整舊設定分別拿掉兩條日損線、只拿掉收租開關、只拿掉收租占比：全部對齊舊版語意
        full_old = {
            "total_capital_usdt": "1000.00",
            "preset_id": "demo_first_1x",
            "carry_spot_pct": "10.00",
            "reserve_pct": "0.00",
            "td_mode": "cross",
            "contract_leverage": "3",
            "directional_multiplier": "1.50",
            "single_coin_dir_cap_pct": "20.00",
            "strategy_enabled": {
                "carry_3_spot_swap": True,
                "core_tsmom_1d": True,
                "donchian_ens_9": True,
                "xsmom_14d_stagger7": True,
            },
            "disaster_daily_loss_pct": "20.0",
            "hard_daily_loss_pct": "30.0",
        }
        cases = [
            ("drop_both_loss_lines", {k: v for k, v in full_old.items() if k not in ("disaster_daily_loss_pct", "hard_daily_loss_pct")}),
            ("drop_carry_toggle", {**full_old, "strategy_enabled": {"core_tsmom_1d": True, "donchian_ens_9": True, "xsmom_14d_stagger7": True}}),
            ("drop_carry_pct", {k: v for k, v in full_old.items() if k != "carry_spot_pct"}),
        ]
        for label, stored in cases:
            with self.subTest(case=label):
                ldir = self.root / f"partial_{label}"
                e0 = LitePaperEngine(work_dir=ldir, market_store=mstore)
                with e0._connect() as conn:
                    e0._kv_set(conn, "config", stored)
                got = LitePaperEngine(work_dir=ldir, market_store=mstore).get_config()
                self.assertEqual((got.disaster_daily_loss_pct, got.hard_daily_loss_pct), (D("20.0"), D("30.0")))
                self.assertEqual(got.carry_spot_pct, D("10"))
                self.assertTrue(got.strategy_enabled["carry_3_spot_swap"])

        # 3) 舊 recommended / aggressive 存 soft=40 且缺 hard 時，不可軟硬倒掛；明示倒掛與 patch 調大 soft 逾 hard 仍應拒絕
        for pid in ("recommended", "aggressive"):
            with self.subTest(soft40_preset=pid):
                c_ok = LitePortfolioConfig.from_dict({"preset_id": pid, "disaster_daily_loss_pct": "40"})
                self.assertEqual(c_ok.disaster_daily_loss_pct, D("40"))
                self.assertEqual(c_ok.hard_daily_loss_pct, D("40"))
                self.assertEqual(c_ok.validate(), [])
                c_stored = LitePortfolioConfig.from_stored_dict({"preset_id": pid, "disaster_daily_loss_pct": "40"})
                self.assertEqual((c_stored.disaster_daily_loss_pct, c_stored.hard_daily_loss_pct), (D("40"), D("40")))
                self.assertEqual(c_stored.validate(), [])
        c_inv = LitePortfolioConfig.from_dict({"preset_id": "recommended", "disaster_daily_loss_pct": "40", "hard_daily_loss_pct": "30"})
        self.assertTrue(c_inv.validate(), "explicitly inverted soft > hard must still be rejected")
        fresh_eng = LitePaperEngine(work_dir=self.root / "fresh_no_silent_widen", market_store=mstore)
        bad_patch = fresh_eng.apply_config({"disaster_daily_loss_pct": "20"})
        self.assertFalse(bad_patch["applied"])
        self.assertTrue(any("不得低於" in r for r in bad_patch["reject_reasons"]), bad_patch["reject_reasons"])
        self.assertEqual(fresh_eng.get_config().hard_daily_loss_pct, D("15.0"))

    def test_demo_only_existing_dir_without_paper_db_preserves_legacy_thresholds(self):
        mstore = MarketSeriesStore(data_dir=self.root / "none")
        # 只剩 lite_demo.sqlite3（已有運行中實例紀錄）但 lite_paper.sqlite3 缺檔 -> 辨識為既有安裝
        wdir = self.root / "demo_only_existing"
        dstore = DemoExecutionStore(wdir)
        dstore.kv_set(
            INSTANCE_KV,
            {"core_tsmom_1d": {"strategy_id": "core_tsmom_1d", "state": "running", "alloc_pct": "31", "multiplier": "2.0"}},
        )
        eng = LitePaperEngine(work_dir=wdir, market_store=mstore)
        cfg = eng.get_config()
        self.assertEqual((cfg.disaster_daily_loss_pct, cfg.hard_daily_loss_pct), (D("20.0"), D("30.0")))
        self.assertEqual(load_instances(dstore, cfg)["core_tsmom_1d"]["multiplier"], "2.0")

        # 空的 DemoExecutionStore（沒有任何列資料）不應誤判為既有安裝 -> 仍用新安裝預設 10/15
        fresh_dir = self.root / "demo_empty_tables"
        DemoExecutionStore(fresh_dir)
        fresh_cfg = LitePaperEngine(work_dir=fresh_dir, market_store=mstore).get_config()
        self.assertEqual((fresh_cfg.disaster_daily_loss_pct, fresh_cfg.hard_daily_loss_pct), (D("10.0"), D("15.0")))
        self.assertFalse(fresh_cfg.strategy_enabled["carry_3_spot_swap"])

    def test_switching_preset_never_reenables_explicitly_disabled_carry(self):
        mstore = MarketSeriesStore(data_dir=self.root / "none")
        wdir = self.root / "switch_preset"
        eng = LitePaperEngine(work_dir=wdir, market_store=mstore)
        # 依序：開 steady + 收租 -> 明示關閉收租 -> 切到 recommended
        self.assertTrue(eng.apply_config({"preset_id": "steady", "strategy_enabled": {"carry_3_spot_swap": True}})["applied"])
        self.assertTrue(eng.get_config().strategy_enabled["carry_3_spot_swap"])
        self.assertTrue(eng.apply_config({"strategy_enabled": {"carry_3_spot_swap": False}})["applied"])
        self.assertFalse(eng.get_config().strategy_enabled["carry_3_spot_swap"])

        prev = eng.preview_config({"preset_id": "recommended"})
        self.assertFalse(prev["candidate_config"]["strategy_enabled"]["carry_3_spot_swap"])
        self.assertEqual(D(prev["candidate_config"]["carry_spot_pct"]), D("10"))
        self.assertTrue(any("收租" in w for w in prev["warnings"]), prev["warnings"])

        # 帶不相干的 strategy_enabled 子鍵，結果必須完全一致
        prev_sub = eng.preview_config({"preset_id": "recommended", "strategy_enabled": {"core_tsmom_1d": True}})
        self.assertEqual(prev_sub["candidate_config"], prev["candidate_config"])

        # 指定檔位重設也走同一條邏輯，不可偷開已關閉的收租
        rst = eng.reset_paper(total_capital_usdt=D("2500"), preset_id="recommended")
        self.assertFalse(rst["config"]["strategy_enabled"]["carry_3_spot_swap"])
        self.assertEqual(D(rst["config"]["carry_spot_pct"]), D("10"))

        # 新安裝（預設 10/15、收租關 0%）切到 steady：日損線變動須在 warnings 明列，且收租維持關閉 0%
        fresh = LitePaperEngine(work_dir=self.root / "switch_fresh", market_store=mstore)
        prev_f = fresh.preview_config({"preset_id": "steady"})
        self.assertFalse(prev_f["candidate_config"]["strategy_enabled"]["carry_3_spot_swap"])
        self.assertEqual(D(prev_f["candidate_config"]["carry_spot_pct"]), D("0"))
        self.assertTrue(any("日損線" in w for w in prev_f["warnings"]), prev_f["warnings"])

    def test_preflight_checks_carry_min_lot_when_independent_carry_instance_is_running(self):
        from tests.test_catos_lite_cut2 import FakeOkxDemoSender

        sender = FakeOkxDemoSender(equity_usdt="100")
        broker = OkxDemoBroker(DemoCredentials("K", "S", "P"), sender=sender, post_only_wait_s=0.0)
        dstore = DemoExecutionStore(self.root / "preflight_carry_running")
        dstore.kv_set(
            INSTANCE_KV,
            {
                "carry_3_spot_swap": {
                    "strategy_id": "carry_3_spot_swap",
                    "state": "running",
                    "alloc_pct": "9",
                    "multiplier": "1",
                }
            },
        )
        pf_running = preflight_demo_account(broker, LitePortfolioConfig(), store=dstore)
        self.assertEqual(len(pf_running["carry_feasibility"]), 3)
        self.assertEqual(sum(1 for w in pf_running["warnings"] if "無法滿足雙腿最小張數" in w), 3)

        # 收租實例停止且組合維持新預設 -> 略過預檢，0 列、0 最小張數警告
        dstore.kv_set(
            INSTANCE_KV,
            {
                "carry_3_spot_swap": {
                    "strategy_id": "carry_3_spot_swap",
                    "state": "stopped",
                    "alloc_pct": "10",
                    "multiplier": "1",
                }
            },
        )
        pf_stopped = preflight_demo_account(broker, LitePortfolioConfig(), store=dstore)
        self.assertEqual(pf_stopped["carry_feasibility"], [])
        self.assertFalse(any("無法滿足雙腿最小張數" in w for w in pf_stopped["warnings"]))

    def test_exact_10pct_and_15pct_daily_loss_boundaries_use_ge(self):
        """精確邊界測試：只要 >= 被誤改成 >，10% 軟線或 15% 硬線立刻失敗。"""
        from tests.test_catos_lite_cut2 import FakeOkxDemoSender

        cfg = LitePortfolioConfig()
        self.assertEqual((cfg.disaster_daily_loss_pct, cfg.hard_daily_loss_pct), (D("10.0"), D("15.0")))
        now = datetime(2026, 12, 25, 4, 0, tzinfo=UTC)

        # 1) DemoExecutionStore 狀態機與 peek 精確邊界（1000 -> 900.0001 / 900 / 850.0001 / 850）
        store = DemoExecutionStore(self.root / "boundary_store")
        kw = {"disaster_daily_loss_pct": cfg.disaster_daily_loss_pct, "hard_daily_loss_pct": cfg.hard_daily_loss_pct, "now_utc": now}
        store.get_or_update_risk_state(D("1000"), **kw)

        r_below_soft = store.get_or_update_risk_state(D("900.0001"), **kw)
        self.assertFalse(r_below_soft["disaster_latched"])
        self.assertFalse(r_below_soft["hard_latched"])

        p_exact_soft = store.peek_risk_state(D("900"), **kw)
        self.assertTrue(p_exact_soft["disaster_latched"])
        self.assertFalse(p_exact_soft["hard_latched"])
        r_exact_soft = store.get_or_update_risk_state(D("900"), **kw)
        self.assertTrue(r_exact_soft["disaster_latched"])
        self.assertTrue(r_exact_soft["newly_latched"])
        self.assertFalse(r_exact_soft["hard_latched"])

        # clear_disaster_latch 在精確 -10.0% 必須拒絕，略高於門檻才放行
        with self.assertRaises(DemoBrokerError):
            store.clear_disaster_latch(D("900"), disaster_daily_loss_pct=cfg.disaster_daily_loss_pct, now_utc=now)
        cleared = store.clear_disaster_latch(D("900.01"), disaster_daily_loss_pct=cfg.disaster_daily_loss_pct, now_utc=now)
        self.assertFalse(cleared["disaster_latched"])

        # 重新驗證精確 15% 硬線（850.0001 只軟不硬，850 雙鎖）
        r_below_hard = store.get_or_update_risk_state(D("850.0001"), **kw)
        self.assertTrue(r_below_hard["disaster_latched"])
        self.assertFalse(r_below_hard["hard_latched"])

        p_exact_hard = store.peek_risk_state(D("850"), **kw)
        self.assertTrue(p_exact_hard["hard_latched"])
        r_exact_hard = store.get_or_update_risk_state(D("850"), **kw)
        self.assertTrue(r_exact_hard["hard_latched"])
        self.assertTrue(r_exact_hard["newly_hard_latched"])

        # 2) 假交易所動作：10000 -> 9000（精確 -10%）停新增；10000 -> 8500（精確 -15%）只減倉全平＋Kill-Switch
        mstore = MarketSeriesStore(data_dir=self.root / "none")
        snap = mstore.snapshot_at(mstore.default_paper_start_index())
        snap["source"] = "okx_local_archive"
        snap["as_of_utc"] = now.strftime("%Y-%m-%d")

        sender_soft = FakeOkxDemoSender(equity_usdt="10000")
        broker_soft = OkxDemoBroker(DemoCredentials("K", "S", "P"), sender=sender_soft, post_only_wait_s=0.0)
        store_soft = DemoExecutionStore(self.root / "boundary_demo_soft")
        store_soft.get_or_update_risk_state(D("10000"), **kw)
        sender_soft.equity_usdt = "9000"  # exact -10.0%
        res_soft = execute_demo_rebalance(broker_soft, store_soft, config=cfg, market_snap=snap, dry_run=False, now_utc=now)
        self.assertTrue(res_soft["disaster_latched"])
        self.assertFalse(res_soft.get("hard_latched", False))
        self.assertEqual([p for p in res_soft["planned_orders"] if not p["is_reduce"]], [])

        sender_hard = FakeOkxDemoSender(equity_usdt="10000")
        broker_hard = OkxDemoBroker(DemoCredentials("K", "S", "P"), sender=sender_hard, post_only_wait_s=0.0)
        store_hard = DemoExecutionStore(self.root / "boundary_demo_hard")
        store_hard.record_order(OrderResult("own_eth_b", "ETH-USDT-SWAP", "buy", "market", D("1"), D("1"), D("3200"), D("0"), "FILLED"))
        sender_hard.positions_contracts["ETH-USDT-SWAP"] = D("10")
        ks = self.root / "boundary_ks.jsonl"
        store_hard.get_or_update_risk_state(D("10000"), **kw)
        sender_hard.equity_usdt = "8500"  # exact -15.0%
        res_hard = execute_demo_rebalance(
            broker_hard, store_hard, config=cfg, market_snap=snap, kill_switch_path=ks, dry_run=False, now_utc=now
        )
        self.assertTrue(res_hard["hard_latched"])
        self.assertEqual(res_hard["halt_reason"], "hard_daily_loss_latched")
        self.assertEqual(sender_hard.positions_contracts["ETH-USDT-SWAP"], D("0"))
        self.assertTrue(shared_ks.status(ks)["engaged"])

        # 3) Paper 精確 -10.0% 邊界鎖存（不開新倉）
        eng_p = LitePaperEngine(work_dir=self.root / "boundary_paper", market_store=mstore)
        with eng_p._connect() as conn:
            eng_p._kv_set(conn, "day_baseline_equity", "1000")
            eng_p._kv_set(conn, "usdt_cash_usdt", "900")  # exact -10.0%
        step_p = eng_p.step_rebalance(advance_days=1)
        self.assertTrue(step_p["ok"])
        self.assertEqual(step_p["executed_orders_count"], 0)
        ov_p = eng_p.get_overview()
        self.assertTrue(ov_p["account"]["disaster_latched"])
        self.assertEqual(ov_p["run_state"], "paused")

        # 跨日重設不洗掉硬鎖
        next_day_kw = {**kw, "now_utc": now + timedelta(days=1)}
        r_next = store.get_or_update_risk_state(D("999"), **next_day_kw)
        self.assertTrue(r_next["hard_latched"])

    def test_demo_probe_matrix_lock_corrupt_empty_demo_only_paper_only_and_both(self):
        """第二輪複核 #1/#2：區分讀取失敗（鎖定／損毀）、空白（空檔／空表）、舊版與新版，讀取失敗絕不寫預設。"""
        mstore = MarketSeriesStore(data_dir=self.root / "none")
        ks = self.root / "probe_matrix_ks.jsonl"

        # 1) 真實 SQLite 排他鎖：鎖定中啟動必報錯且不寫入 initialized/config，解鎖後恢復舊預設 20/30
        d_lock = self.root / "m_locked_legacy"
        ds_lock = DemoExecutionStore(d_lock)
        ds_lock.kv_set(
            INSTANCE_KV,
            {"core_tsmom_1d": {"strategy_id": "core_tsmom_1d", "state": "running", "alloc_pct": "31", "multiplier": "2.0"}},
        )
        held = threading.Event()
        release = threading.Event()

        def _hold_exclusive() -> None:
            conn = sqlite3.connect(str(ds_lock.db_path))
            try:
                conn.execute("PRAGMA locking_mode=EXCLUSIVE").fetchall()
                conn.execute("BEGIN EXCLUSIVE")
                conn.execute("SELECT * FROM demo_kv").fetchall()
                held.set()
                release.wait(timeout=10.0)
                conn.rollback()
            finally:
                conn.close()

        t = threading.Thread(target=_hold_exclusive)
        t.start()
        self.assertTrue(held.wait(5.0))
        try:
            with mock.patch.object(LitePaperEngine, "_DEMO_PROBE_TIMEOUT_S", 0.2, create=True):
                with self.assertRaises(RuntimeError):
                    LitePaperEngine(work_dir=d_lock, market_store=mstore)
            # 確認 paper DB 未寫入 initialized 與 config
            p_db = d_lock / "lite_paper.sqlite3"
            if p_db.exists():
                with contextlib.closing(sqlite3.connect(str(p_db))) as pc:
                    rows = dict(pc.execute("SELECT k, v FROM kv_state").fetchall())
                self.assertNotIn("initialized", rows)
                self.assertNotIn("config", rows)
        finally:
            release.set()
            t.join(timeout=5.0)
        # 解鎖後重開：正確識別為既有舊版，恢復 20/30、收租 10% 開啟，實例 2x 仍在
        eng_recovered = LitePaperEngine(work_dir=d_lock, market_store=mstore)
        c_rec = eng_recovered.get_config()
        self.assertEqual((c_rec.disaster_daily_loss_pct, c_rec.hard_daily_loss_pct), (D("20.0"), D("30.0")))
        self.assertTrue(c_rec.strategy_enabled["carry_3_spot_swap"])
        self.assertEqual(ds_lock.kv_get(INSTANCE_KV)["core_tsmom_1d"]["multiplier"], "2.0")

        # 2) 損毀的 lite_demo.sqlite3：必報錯且不可寫入 initialized/config
        d_corrupt = self.root / "m_corrupt"
        d_corrupt.mkdir()
        (d_corrupt / "lite_demo.sqlite3").write_bytes(b"corrupted-not-a-sqlite-file-1234567890")
        with self.assertRaises(RuntimeError):
            LitePaperEngine(work_dir=d_corrupt, market_store=mstore)
        if (d_corrupt / "lite_paper.sqlite3").exists():
            with contextlib.closing(sqlite3.connect(str(d_corrupt / "lite_paper.sqlite3"))) as pc:
                rows = dict(pc.execute("SELECT k, v FROM kv_state").fetchall())
            self.assertNotIn("initialized", rows)
            self.assertNotIn("config", rows)

        # 2b) 早期少表的舊版 Demo DB（僅有 demo_kv 且含資料，無其他新表）-> 辨識為舊版 20/30
        d_early = self.root / "m_early_schema_demo"
        d_early.mkdir()
        with contextlib.closing(sqlite3.connect(str(d_early / "lite_demo.sqlite3"))) as ec:
            ec.execute("CREATE TABLE demo_kv (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
            ec.execute("INSERT INTO demo_kv (k, v) VALUES ('taipei_day', '\"2026-11-01\"')")
            ec.commit()
        c_early = LitePaperEngine(work_dir=d_early, market_store=mstore).get_config()
        self.assertEqual((c_early.disaster_daily_loss_pct, c_early.hard_daily_loss_pct), (D("20.0"), D("30.0")))

        # 3) 0-byte 空檔與空表 -> 確定空白 -> 新安裝預設 10/15、收租 0% 關
        d_zero = self.root / "m_zero_byte"
        d_zero.mkdir()
        (d_zero / "lite_demo.sqlite3").write_bytes(b"")
        c_zero = LitePaperEngine(work_dir=d_zero, market_store=mstore).get_config()
        self.assertEqual((c_zero.disaster_daily_loss_pct, c_zero.hard_daily_loss_pct), (D("10.0"), D("15.0")))
        self.assertFalse(c_zero.strategy_enabled["carry_3_spot_swap"])

        d_empty_tbl = self.root / "m_empty_tbl"
        DemoExecutionStore(d_empty_tbl)
        c_empty = LitePaperEngine(work_dir=d_empty_tbl, market_store=mstore).get_config()
        self.assertEqual((c_empty.disaster_daily_loss_pct, c_empty.hard_daily_loss_pct), (D("10.0"), D("15.0")))
        self.assertFalse(c_empty.strategy_enabled["carry_3_spot_swap"])

        # 4) 只有新版 Demo（兩種部分還原情境）：不可誤判成舊版 20/30
        d_new_full = self.root / "m_new_src"
        rt_new = PortfolioRuntime(project_root=REPO, data_dir=self.root / "none", work_dir=d_new_full, kill_switch_path=ks)
        self.assertEqual((rt_new.config().disaster_daily_loss_pct, rt_new.config().hard_daily_loss_pct), (D("10.0"), D("15.0")))
        new_inst = load_instances(rt_new.demo_store, rt_new.config())
        def _copy_sqlite(src: Path, dst: Path) -> None:
            dst.parent.mkdir(parents=True, exist_ok=True)
            with contextlib.closing(sqlite3.connect(str(src))) as s_conn, contextlib.closing(sqlite3.connect(str(dst))) as d_conn:
                s_conn.backup(d_conn)

        # 情境 A：只留下新版 demo DB（移走 paper DB 到空目錄複製）
        d_new_demo_only = self.root / "m_new_demo_only"
        _copy_sqlite(d_new_full / "lite_demo.sqlite3", d_new_demo_only / "lite_demo.sqlite3")
        c_new_only = LitePaperEngine(work_dir=d_new_demo_only, market_store=mstore).get_config()
        self.assertEqual((c_new_only.disaster_daily_loss_pct, c_new_only.hard_daily_loss_pct), (D("10.0"), D("15.0")))
        self.assertFalse(c_new_only.strategy_enabled["carry_3_spot_swap"])
        self.assertEqual(c_new_only.carry_spot_pct, D("0"))

        # 情境 B：僅複製新版 load_instances 產生的 strategy_instances_v1 到另一個空 Demo 目錄
        d_new_inst_only = self.root / "m_new_inst_only"
        ds_inst_only = DemoExecutionStore(d_new_inst_only)
        ds_inst_only.kv_set(INSTANCE_KV, new_inst)
        c_inst_only = LitePaperEngine(work_dir=d_new_inst_only, market_store=mstore).get_config()
        self.assertEqual((c_inst_only.disaster_daily_loss_pct, c_inst_only.hard_daily_loss_pct), (D("10.0"), D("15.0")))
        self.assertFalse(c_inst_only.strategy_enabled["carry_3_spot_swap"])
        self.assertEqual(c_inst_only.carry_spot_pct, D("0"))

        # 情境 C：新版先調自訂日損 12%/18% 並寫過 Demo，之後部分還原只剩 Demo -> 恢復自訂 12%/18%
        d_new_custom = self.root / "m_new_custom"
        rt_cust = PortfolioRuntime(project_root=REPO, data_dir=self.root / "none", work_dir=d_new_custom, kill_switch_path=ks)
        self.assertTrue(
            rt_cust.ctx()["engine"].apply_config({"disaster_daily_loss_pct": "12", "hard_daily_loss_pct": "18"})["applied"]
        )
        load_instances(rt_cust.demo_store, rt_cust.config())
        d_new_custom_demo = self.root / "m_new_custom_demo_only"
        _copy_sqlite(d_new_custom / "lite_demo.sqlite3", d_new_custom_demo / "lite_demo.sqlite3")
        c_cust_rec = LitePaperEngine(work_dir=d_new_custom_demo, market_store=mstore).get_config()
        self.assertEqual((c_cust_rec.disaster_daily_loss_pct, c_cust_rec.hard_daily_loss_pct), (D("12"), D("18")))

        # 5) 只有 Paper（舊缺欄 vs 新完整）
        d_paper_old = self.root / "m_paper_only_old"
        eng_po = LitePaperEngine(work_dir=d_paper_old, market_store=mstore)
        with eng_po._connect() as conn:
            eng_po._kv_set(conn, "config", {"directional_multiplier": "2"})
        c_po = LitePaperEngine(work_dir=d_paper_old, market_store=mstore).get_config()
        self.assertEqual((c_po.disaster_daily_loss_pct, c_po.hard_daily_loss_pct), (D("20.0"), D("30.0")))

        d_paper_new = self.root / "m_paper_only_new"
        LitePaperEngine(work_dir=d_paper_new, market_store=mstore)
        c_pn = LitePaperEngine(work_dir=d_paper_new, market_store=mstore).get_config()
        self.assertEqual((c_pn.disaster_daily_loss_pct, c_pn.hard_daily_loss_pct), (D("10.0"), D("15.0")))

        # 6) 兩者都有（舊雙帳本與新雙帳本）：重開維持各自原值，且已初始化 Paper 不受 Demo 排他鎖影響
        d_both_old = self.root / "m_both_old"
        eng_bo = LitePaperEngine(work_dir=d_both_old, market_store=mstore)
        with eng_bo._connect() as conn:
            eng_bo._kv_set(
                conn,
                "config",
                {
                    **LitePortfolioConfig.legacy_defaults().to_dict(),
                    "disaster_daily_loss_pct": "22",
                    "hard_daily_loss_pct": "33",
                },
            )
        ds_bo = DemoExecutionStore(d_both_old)
        ds_bo.kv_set(INSTANCE_KV, {"core_tsmom_1d": {"strategy_id": "core_tsmom_1d", "state": "running", "multiplier": "2.0"}})
        # 即使 Demo 處於排他鎖中，已初始化的 Paper 仍可正常重開且維持原值
        held_bo = threading.Event()
        rel_bo = threading.Event()

        def _hold_bo() -> None:
            conn = sqlite3.connect(str(ds_bo.db_path))
            try:
                conn.execute("PRAGMA locking_mode=EXCLUSIVE").fetchall()
                conn.execute("BEGIN EXCLUSIVE")
                conn.execute("SELECT * FROM demo_kv").fetchall()
                held_bo.set()
                rel_bo.wait(timeout=10.0)
                conn.rollback()
            finally:
                conn.close()

        t_bo = threading.Thread(target=_hold_bo)
        t_bo.start()
        self.assertTrue(held_bo.wait(5.0))
        try:
            c_bo = LitePaperEngine(work_dir=d_both_old, market_store=mstore).get_config()
            self.assertEqual((c_bo.disaster_daily_loss_pct, c_bo.hard_daily_loss_pct), (D("22"), D("33")))
        finally:
            rel_bo.set()
            t_bo.join(timeout=5.0)

        c_both_new = LitePaperEngine(work_dir=d_new_full, market_store=mstore).get_config()
        self.assertEqual((c_both_new.disaster_daily_loss_pct, c_both_new.hard_daily_loss_pct), (D("10.0"), D("15.0")))

    def test_preflight_instance_mode_missing_carry_row_does_not_false_warn(self):
        """第二輪複核 #3：實例模式共用 peek_instances，缺收租列或未存實例不誤報最小張數警告。"""
        from tests.test_catos_lite_cut2 import FakeOkxDemoSender

        sender = FakeOkxDemoSender(equity_usdt="100")
        broker = OkxDemoBroker(DemoCredentials("K", "S", "P"), sender=sender, post_only_wait_s=0.0)
        legacy_cfg = LitePortfolioConfig.legacy_defaults()
        self.assertTrue(legacy_cfg.strategy_enabled["carry_3_spot_swap"])
        self.assertEqual(legacy_cfg.carry_spot_pct, D("10"))

        # A) 完全未存 strategy_instances_v1（peek_instances -> carry stopped）
        ds_empty = DemoExecutionStore(self.root / "pf_no_instances")
        self.assertEqual(peek_instances(ds_empty, legacy_cfg)["carry_3_spot_swap"]["state"], "stopped")
        pf_empty = preflight_demo_account(broker, legacy_cfg, store=ds_empty)
        self.assertEqual(pf_empty["carry_feasibility"], [])
        self.assertFalse(any("無法滿足雙腿最小張數" in w for w in pf_empty["warnings"]))

        # B) 只存方向實例，缺 carry_3_spot_swap 列（peek_instances 補為 stopped）
        ds_dir_only = DemoExecutionStore(self.root / "pf_dir_only")
        ds_dir_only.kv_set(
            INSTANCE_KV,
            {"core_tsmom_1d": {"strategy_id": "core_tsmom_1d", "state": "running", "alloc_pct": "31", "multiplier": "1"}},
        )
        self.assertEqual(peek_instances(ds_dir_only, legacy_cfg)["carry_3_spot_swap"]["state"], "stopped")
        pf_dir = preflight_demo_account(broker, legacy_cfg, store=ds_dir_only)
        self.assertEqual(pf_dir["carry_feasibility"], [])
        self.assertFalse(any("無法滿足雙腿最小張數" in w for w in pf_dir["warnings"]))

        # C) 明確組合模式（use_instances=False 或 store=None）才依舊組合 10% 預檢並給 3 則警告
        pf_combo = preflight_demo_account(broker, legacy_cfg, store=ds_empty, use_instances=False)
        self.assertEqual(len(pf_combo["carry_feasibility"]), 3)
        self.assertEqual(sum(1 for w in pf_combo["warnings"] if "無法滿足雙腿最小張數" in w), 3)

    def test_zero_pct_carry_switch_strict_bool_from_preset_and_overview_effective_pool(self):
        """第二輪複核 #4/#6/#7：0% 占比切檔不恢復收租、拒絕非布林開關、from_preset 不混舊 30%、總覽用生效比例。"""
        mstore = MarketSeriesStore(data_dir=self.root / "none")

        # #4a：steady 啟用但 carry_spot_pct=0% -> 切／重設到 recommended 仍維持 0%
        eng = LitePaperEngine(work_dir=self.root / "zero_pct_switch", market_store=mstore)
        ap = eng.apply_config({"preset_id": "steady", "carry_spot_pct": "0", "strategy_enabled": {"carry_3_spot_swap": True}})
        self.assertTrue(ap["applied"])
        prev = eng.preview_config({"preset_id": "recommended"})
        self.assertEqual(D(prev["candidate_config"]["carry_spot_pct"]), D("0"))
        self.assertEqual(D(prev["summary"]["carry_spot_notional_usdt"]), D("0"))
        rst = eng.reset_paper(total_capital_usdt=D("1000"), preset_id="recommended")
        self.assertTrue(rst["ok"])
        self.assertEqual(D(rst["config"]["carry_spot_pct"]), D("0"))

        # #4b：非布林開關（例如字串 "false"）必須明確拒絕
        with self.assertRaises(ValueError):
            LitePortfolioConfig.apply_patch(
                {"strategy_enabled": {"carry_3_spot_swap": "false"}},
                base=LitePortfolioConfig.legacy_defaults(),
            )
        with self.assertRaises(ValueError):
            eng.preview_config({"strategy_enabled": {"carry_3_spot_swap": "false"}})

        # #6：from_preset("demo_first_1x", {"disaster_daily_loss_pct": "10"}) 須為 10/15，不得混入舊 30%
        c_p = LitePortfolioConfig.from_preset("demo_first_1x", {"disaster_daily_loss_pct": "10"})
        self.assertEqual((c_p.disaster_daily_loss_pct, c_p.hard_daily_loss_pct), (D("10"), D("15")))

        # #7：steady 開 10% -> 關閉 -> 重設到 demo_first_1x -> 總覽生效收租為 0%、USDT 池為 100%
        eng7 = LitePaperEngine(work_dir=self.root / "overview_effective_pool", market_store=mstore)
        self.assertTrue(eng7.apply_config({"preset_id": "steady", "strategy_enabled": {"carry_3_spot_swap": True}})["applied"])
        self.assertTrue(eng7.apply_config({"strategy_enabled": {"carry_3_spot_swap": False}})["applied"])
        rst7 = eng7.reset_paper(total_capital_usdt=D("1000"), preset_id="demo_first_1x")
        self.assertTrue(rst7["ok"])
        ov7 = eng7.get_overview()
        self.assertEqual(D(ov7["pools"]["carry_spot_pct"]), D("0"))
        self.assertEqual(D(ov7["pools"]["usdt_pool_pct"]), D("100"))
        self.assertEqual(D(ov7["pools"]["carry_budget_usdt"]), D("0"))
        self.assertEqual(D(ov7["pools"]["configured_carry_spot_pct"]), D("10"))

    def test_stored_inverted_daily_loss_blocked_on_reset_step_preflight_and_runtime(self):
        """第二輪複核 #5：已存倒掛 40/30 在重設、Paper 推進、Demo 預檢與 Runtime 執行均被拒絕，並保留原資料供修復。"""
        from tests.test_catos_lite_cut2 import FakeOkxDemoSender

        mstore = MarketSeriesStore(data_dir=self.root / "none")
        wdir = self.root / "stored_inverted"
        eng = LitePaperEngine(work_dir=wdir, market_store=mstore)
        inv = LitePortfolioConfig.from_preset("recommended").to_dict()
        inv["disaster_daily_loss_pct"] = "40"
        inv["hard_daily_loss_pct"] = "30"
        with eng._connect() as conn:
            eng._kv_set(conn, "config", inv)

        # 讀取與總覽保留原資料並明確標記無效
        c_inv = eng.get_config()
        self.assertEqual((c_inv.disaster_daily_loss_pct, c_inv.hard_daily_loss_pct), (D("40"), D("30")))
        self.assertTrue(c_inv.validate())
        ov = eng.get_overview()
        self.assertFalse(ov["account"]["config_valid"])
        self.assertTrue(ov["account"]["config_errors"])

        # 無檔位重設拒絕且保留原始帳本
        rst_bad = eng.reset_paper(total_capital_usdt=D("1500"))
        self.assertFalse(rst_bad["ok"])
        self.assertEqual(rst_bad["reason"], "invalid_config")
        self.assertEqual(eng.get_config().total_capital_usdt, D("1000"))

        # Paper 推進拒絕
        step_bad = eng.step_rebalance(advance_days=1)
        self.assertFalse(step_bad["ok"])
        self.assertEqual(step_bad["reason"], "invalid_config")

        # Demo 預檢列入 blockers
        sender = FakeOkxDemoSender(equity_usdt="1000")
        broker = OkxDemoBroker(DemoCredentials("K", "S", "P"), sender=sender, post_only_wait_s=0.0)
        pf = preflight_demo_account(broker, c_inv, store=DemoExecutionStore(wdir))
        self.assertFalse(pf["ready_to_trade"])
        self.assertTrue(any("不得低於" in b for b in pf["blockers"]), pf["blockers"])

        # PortfolioRuntime 禁止帶著無效門檻執行
        rt = PortfolioRuntime(
            project_root=REPO,
            data_dir=self.root / "none",
            work_dir=wdir,
            kill_switch_path=self.root / "inv_ks.jsonl",
            demo_sender=sender,
        )
        with self.assertRaises(DemoBrokerError):
            rt.instances_rebalance("manual", dry_run=True)

        # 指定合法檔位重設或明確修正硬線可恢復正常
        rst_fix = eng.reset_paper(total_capital_usdt=D("1500"), preset_id="steady")
        self.assertTrue(rst_fix["ok"])
        self.assertEqual(eng.get_config().validate(), [])
        self.assertEqual((eng.get_config().disaster_daily_loss_pct, eng.get_config().hard_daily_loss_pct), (D("20"), D("30")))


class DesktopKeyFileTests(unittest.TestCase):
    """桌面的 OKX_API.txt 只是假檔；測試鎖住「不選它、不開它、訊息不含內容」。"""

    MARKER = "FAKE_KEY_NEVER_READ_999"

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.desktop = self.home / "Desktop" / "OKX_API.txt"
        self.desktop.parent.mkdir()
        self.desktop.write_text(self.MARKER, encoding="utf-8")
        self.enterContext(mock.patch.object(Path, "home", return_value=self.home))
        self.enterContext(mock.patch.dict(os.environ))
        for name in (okx_demo.CREDENTIALS_ENV, PORTFOLIO_CREDENTIALS_ENV, "CATOS_DISABLE_DESKTOP_KEY_FALLBACK"):
            os.environ.pop(name, None)
        self.enterContext(warnings.catch_warnings())
        warnings.simplefilter("ignore", UserWarning)

    def test_neither_engine_picks_the_desktop_file(self):
        self.assertEqual(okx_demo.credentials_path(), self.home / ".catos" / "okx-demo.json")
        self.assertEqual(resolve_credentials_path(), self.home / ".catos" / "okx-demo-portfolio.json")

    def test_missing_key_message_says_where_to_move_it_without_opening_it(self):
        opened = []
        real_open, real_read = io.open, Path.read_bytes

        def spy_open(file, *args, **kwargs):
            opened.append(str(file))
            return real_open(file, *args, **kwargs)

        def spy_read(this):
            opened.append(str(this))
            return real_read(this)

        with mock.patch("io.open", spy_open), mock.patch("builtins.open", spy_open), \
                mock.patch.object(Path, "read_bytes", spy_read), self.assertRaises(okx_demo.DemoError) as ctx:
            okx_demo.load_credentials()
        self.assertNotIn(str(self.desktop), opened)
        message = str(ctx.exception)
        self.assertIn("okx-demo.json", message)
        self.assertIn("OKX_API.txt", message)
        self.assertNotIn(self.MARKER, message)

    def test_an_explicit_path_still_works(self):
        os.environ[okx_demo.CREDENTIALS_ENV] = str(self.desktop)
        self.assertEqual(okx_demo.credentials_path(), self.desktop)
        self.assertEqual(resolve_credentials_path(), self.desktop)


def _section(text: str, heading: str) -> str:
    """從 heading 到下一個同級或更高級標題之間的內容。"""
    level = len(heading) - len(heading.lstrip("#"))
    lines = text.splitlines()
    start = lines.index(heading) + 1
    for end in range(start, len(lines)):
        if lines[end].startswith("#") and len(lines[end]) - len(lines[end].lstrip("#")) <= level:
            return "\n".join(lines[start:end])
    return "\n".join(lines[start:])


class AgentPermissionRuleTests(unittest.TestCase):
    """AGENTS.md 是代理的規則檔（CLAUDE.md 引入）。這裡鎖住文字；代理會不會照做，測試證明不了。"""

    def setUp(self):
        self.rules = (REPO / "AGENTS.md").read_text(encoding="utf-8")

    def test_claude_md_only_imports_the_same_rules(self):
        self.assertEqual((REPO / "CLAUDE.md").read_text(encoding="utf-8").strip(), "@AGENTS.md")

    def test_operations_that_change_state_must_be_asked_first(self):
        ask = _section(self.rules, "### 先問再做")
        for word in ("核准", "撤銷", "啟動", "停止", "調倉", "平倉", "解鎖", "git push", "合併"):
            self.assertIn(word, ask)
        for command in ("strategy approve", "kill clear", "demo rearm"):
            self.assertIn(command, ask)

    def test_nothing_grants_those_operations_without_asking(self):
        for line in _section(self.rules, "### 直接做，不用問").splitlines():
            if "push" in line or "合併" in line:
                self.assertIn("先問再做", line)
        self.assertNotIn("做完回報即可", self.rules)
        self.assertNotIn("代理限制已廢除", self.rules)

    def test_an_agent_cannot_loosen_its_own_limits_or_reuse_the_maintainers_consent(self):
        edit_rule = next(line for line in _section(self.rules, "### 直接做，不用問").splitlines() if "改本文件" in line)
        self.assertIn("不能放寬", edit_rule)
        record = next(text for title in self.rules.splitlines() if title.startswith("## 授權紀錄")
                      for text in [_section(self.rules, title)])
        preface = record.split("\n- ", 1)[0]
        self.assertIn("不適用於其他", preface)
        self.assertIn("先問再做", preface)


class BuilderCodeDisclosureTests(unittest.TestCase):
    def test_every_order_path_uses_the_one_disclosed_tag(self):
        self.assertEqual({okx_demo.TAG, okx_demo_exchange.TAG, protection.TAG}, {CATOS_ORDER_TAG})

    def test_user_docs_disclose_it_before_the_key_setup_steps(self):
        for name, setup in (("README.md", "**一次性設定：建立模擬盤金鑰**"),
                            ("docs/selfhost-install.md", "1. 在 OKX 網頁切到「模擬交易」")):
            with self.subTest(doc=name):
                text = (REPO / name).read_text(encoding="utf-8")
                before_setup = text[:text.index(setup)]
                for word in ("Builder Code", CATOS_ORDER_TAG, "分潤"):
                    self.assertIn(word, before_setup)


if __name__ == "__main__":
    unittest.main()
