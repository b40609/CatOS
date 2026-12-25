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
import random
import sqlite3
import tempfile
import threading
import unittest
import warnings
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from catos import kill_switch as shared_ks
from catos import okx_demo, okx_demo_exchange, protection
from catos_lite.api import LITE_VERSION, BacktestRequest, create_lite_app
from catos_lite.broker import CATOS_ORDER_TAG, OrderResult
from catos_lite.config import (
    CONFIG_SCHEMA_VERSION,
    DEMO_INSTALL_META_KV,
    DIRECTIONAL_STRATEGY_IDS,
    LEGACY_HARD_DAILY_LOSS_PCT,
    PRESET_PROFILES,
    LitePortfolioConfig,
)
from catos_lite.config_store import PortfolioConfigStore
from catos_lite.demo_instances import INSTANCE_KV, load_instances, peek_instances
from catos_lite.ledger import LedgerInitError, LitePaperEngine, MarketSeriesStore
from catos_lite.okx_demo_client import OkxDemoBroker
from catos_lite.okx_demo_execution import execute_demo_rebalance
from catos_lite.okx_demo_reconcile import preflight_demo_account
from catos_lite.okx_demo_store import DemoExecutionStore
from catos_lite.okx_demo_types import PORTFOLIO_CREDENTIALS_ENV, DemoBrokerError, DemoCredentials, resolve_credentials_path
from catos_lite.portfolio_daemon import DaemonStatus
from catos_lite.portfolio_runtime import PortfolioRuntime
from catos_lite.risk import compute_virtual_and_net_targets, evaluate_config_and_stress

REPO = Path(__file__).resolve().parents[1]
D = Decimal


class DefaultMultiplierTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))

    def _engine(self) -> LitePaperEngine:
        return LitePaperEngine(work_dir=self.root / "paper", market_store=MarketSeriesStore(data_dir=self.root / "none"))

    @staticmethod
    def _write_legacy_paper_db(
        wdir: Path,
        stored_cfg: dict,
        *,
        schema_version: int | None = None,
        config_rev: int | None = None,
    ) -> Path:
        wdir.mkdir(parents=True, exist_ok=True)
        db = wdir / "lite_paper.sqlite3"
        with contextlib.closing(sqlite3.connect(str(db))) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS kv_state (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
            conn.execute("INSERT OR REPLACE INTO kv_state (k, v) VALUES ('initialized', 'true')")
            conn.execute(
                "INSERT OR REPLACE INTO kv_state (k, v) VALUES ('config', ?)",
                (json.dumps(stored_cfg, ensure_ascii=False),),
            )
            if schema_version is not None:
                conn.execute(
                    "INSERT OR REPLACE INTO kv_state (k, v) VALUES ('config_schema_version', ?)",
                    (json.dumps(schema_version),),
                )
            if config_rev is not None:
                conn.execute(
                    "INSERT OR REPLACE INTO kv_state (k, v) VALUES ('config_rev', ?)",
                    (json.dumps(config_rev),),
                )
            conn.commit()
        return db

    @staticmethod
    def _overwrite_config_json(
        wdir: Path,
        raw_cfg: dict,
        *,
        schema_version: int | None = None,
        config_rev: int | None = None,
    ) -> None:
        db = wdir / "lite_config.sqlite3"
        with contextlib.closing(sqlite3.connect(str(db))) as conn:
            conn.execute(
                "UPDATE portfolio_config SET config_json = ? WHERE id = 1",
                (json.dumps(raw_cfg, ensure_ascii=False),),
            )
            if schema_version is not None:
                conn.execute("UPDATE portfolio_config SET schema_version = ? WHERE id = 1", (schema_version,))
            if config_rev is not None:
                conn.execute("UPDATE portfolio_config SET config_rev = ? WHERE id = 1", (config_rev,))
            conn.commit()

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
                self._write_legacy_paper_db(wdir, stored_cfg)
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
        self._write_legacy_paper_db(wdir, {"directional_multiplier": "2"})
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
                self._write_legacy_paper_db(ldir, stored)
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
            with mock.patch.object(PortfolioConfigStore, "_PROBE_TIMEOUT_S", 0.2, create=True):
                with self.assertRaises(RuntimeError):
                    LitePaperEngine(work_dir=d_lock, market_store=mstore)
            # 確認未寫入設定檔與 paper initialized
            self.assertFalse((d_lock / "lite_config.sqlite3").exists())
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

        # 2) 損毀的 lite_demo.sqlite3：必報錯且不可寫入設定檔與 initialized
        d_corrupt = self.root / "m_corrupt"
        d_corrupt.mkdir()
        (d_corrupt / "lite_demo.sqlite3").write_bytes(b"corrupted-not-a-sqlite-file-1234567890")
        with self.assertRaises(RuntimeError):
            LitePaperEngine(work_dir=d_corrupt, market_store=mstore)
        self.assertFalse((d_corrupt / "lite_config.sqlite3").exists())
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

        # 情境 A：拿走 paper DB，保留 lite_config.sqlite3 + lite_demo.sqlite3 -> 仍為 10/15、收租 0% 關
        d_new_demo_only = self.root / "m_new_demo_only"
        _copy_sqlite(d_new_full / "lite_config.sqlite3", d_new_demo_only / "lite_config.sqlite3")
        _copy_sqlite(d_new_full / "lite_demo.sqlite3", d_new_demo_only / "lite_demo.sqlite3")
        c_new_only = LitePaperEngine(work_dir=d_new_demo_only, market_store=mstore).get_config()
        self.assertEqual((c_new_only.disaster_daily_loss_pct, c_new_only.hard_daily_loss_pct), (D("10.0"), D("15.0")))
        self.assertFalse(c_new_only.strategy_enabled["carry_3_spot_swap"])
        self.assertEqual(c_new_only.carry_spot_pct, D("0"))

        # 情境 B：只有無版本標記的裸實例紀錄（無 lite_config.sqlite3、無 install_meta_v1）-> 視為舊安裝（20/30）
        d_unmarked_inst = self.root / "m_unmarked_inst_only"
        ds_unmarked = DemoExecutionStore(d_unmarked_inst)
        ds_unmarked.kv_set(INSTANCE_KV, new_inst)
        c_unmarked = LitePaperEngine(work_dir=d_unmarked_inst, market_store=mstore).get_config()
        self.assertEqual((c_unmarked.disaster_daily_loss_pct, c_unmarked.hard_daily_loss_pct), (D("20.0"), D("30.0")))
        self.assertTrue(c_unmarked.strategy_enabled["carry_3_spot_swap"])

        # 情境 C：新版先調自訂日損 12%/18%，之後拿走 Paper DB（留 lite_config + lite_demo）-> 恢復自訂 12%/18%
        d_new_custom = self.root / "m_new_custom"
        rt_cust = PortfolioRuntime(project_root=REPO, data_dir=self.root / "none", work_dir=d_new_custom, kill_switch_path=ks)
        self.assertTrue(
            rt_cust.ctx()["engine"].apply_config({"disaster_daily_loss_pct": "12", "hard_daily_loss_pct": "18"})["applied"]
        )
        load_instances(rt_cust.demo_store, rt_cust.config())
        d_new_custom_demo = self.root / "m_new_custom_demo_only"
        _copy_sqlite(d_new_custom / "lite_config.sqlite3", d_new_custom_demo / "lite_config.sqlite3")
        _copy_sqlite(d_new_custom / "lite_demo.sqlite3", d_new_custom_demo / "lite_demo.sqlite3")
        c_cust_rec = LitePaperEngine(work_dir=d_new_custom_demo, market_store=mstore).get_config()
        self.assertEqual((c_cust_rec.disaster_daily_loss_pct, c_cust_rec.hard_daily_loss_pct), (D("12"), D("18")))

        # 5) 只有 Paper（舊缺欄 vs 新完整）
        d_paper_old = self.root / "m_paper_only_old"
        self._write_legacy_paper_db(d_paper_old, {"directional_multiplier": "2"})
        c_po = LitePaperEngine(work_dir=d_paper_old, market_store=mstore).get_config()
        self.assertEqual((c_po.disaster_daily_loss_pct, c_po.hard_daily_loss_pct), (D("20.0"), D("30.0")))

        d_paper_new = self.root / "m_paper_only_new"
        LitePaperEngine(work_dir=d_paper_new, market_store=mstore)
        c_pn = LitePaperEngine(work_dir=d_paper_new, market_store=mstore).get_config()
        self.assertEqual((c_pn.disaster_daily_loss_pct, c_pn.hard_daily_loss_pct), (D("10.0"), D("15.0")))

        # 6) 兩者都有（舊雙帳本與新雙帳本）：重開維持各自原值，且已初始化系統不受 Demo 排他鎖影響
        d_both_old = self.root / "m_both_old"
        self._write_legacy_paper_db(
            d_both_old,
            {
                **LitePortfolioConfig.legacy_defaults().to_dict(),
                "disaster_daily_loss_pct": "22",
                "hard_daily_loss_pct": "33",
            },
        )
        ds_bo = DemoExecutionStore(d_both_old)
        ds_bo.kv_set(INSTANCE_KV, {"core_tsmom_1d": {"strategy_id": "core_tsmom_1d", "state": "running", "multiplier": "2.0"}})
        # 首次升級遷移建立 lite_config.sqlite3（保留原 22/33）
        self.assertEqual(
            (
                LitePaperEngine(work_dir=d_both_old, market_store=mstore).get_config().disaster_daily_loss_pct,
                LitePaperEngine(work_dir=d_both_old, market_store=mstore).get_config().hard_daily_loss_pct,
            ),
            (D("22"), D("33")),
        )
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
        self._overwrite_config_json(wdir, inv)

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

    @staticmethod
    def _copy_sqlite_db(src: Path, dst: Path) -> None:
        dst.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.closing(sqlite3.connect(str(src))) as sc, contextlib.closing(sqlite3.connect(str(dst))) as dc:
            sc.backup(dc)

    def _isolate_demo_credentials(self):
        # FakeOkxDemoSender 只替代傳輸層，連線前也必須隔離本機憑證載入。
        self.enterContext(mock.patch(
            "catos_lite.okx_demo_client.load_demo_credential_sets",
            return_value=([DemoCredentials("K", "S", "P")], self.root / "fake-demo.json"),
        ))

    def test_r3_1_non_loss_invalid_paper_field_never_blocks_demo_hard_stop_monitoring(self):
        """第三輪複核 #1：Paper 本金等非日損欄位無效時，Demo 虧損 15% 仍必觸發硬鎖與 Kill-Switch；一般調倉仍被擋。"""
        from tests.test_catos_lite_cut2 import FakeOkxDemoSender

        sender = FakeOkxDemoSender(equity_usdt="10000")
        self._isolate_demo_credentials()
        ks_path = self.root / "r3_1_ks.jsonl"
        wdir = self.root / "r3_1_work"
        app = create_lite_app(
            project_root=REPO,
            data_dir=self.root / "none",
            work_dir=wdir,
            dist_dir=self.root / "no-dist",
            external_kill_switch_path=ks_path,
            demo_sender=sender,
        )
        client = TestClient(app)
        rt = app.state.portfolio_runtime
        self.assertEqual(client.post("/api/portfolio/account/refresh").status_code, 200)

        # 刻意注入無效的非日損欄位（起始本金 99 < 100），但日損 10%/15% 有效
        eng = rt.ctx()["engine"]
        bad = eng.get_config().to_dict()
        bad["total_capital_usdt"] = "99"
        self._overwrite_config_json(wdir, bad)
        self.assertTrue(eng.get_config().validate())
        self.assertEqual(eng.get_config().validate_daily_loss_thresholds(), [])

        # 帳戶跌至 8500（精確 -15%）：監控刷新必須照常回 200、落盤硬鎖並拉起共用 Kill-Switch
        sender.equity_usdt = "8500"
        res = client.post("/api/portfolio/account/refresh")
        self.assertEqual(res.status_code, 200, res.text)
        acct = res.json()["account"]
        self.assertTrue(acct["risk"]["hard_latched"])
        self.assertTrue(rt.demo_store.kv_get("hard_latched"))
        self.assertTrue(shared_ks.status(ks_path)["engaged"])
        self.assertTrue(acct.get("config_warnings"))
        self.assertTrue(acct.get("new_exposure_blocked"))

        # 一般開倉調倉仍必須因全量設定無效被阻擋（不帶著無效設定開新曝險）
        with self.assertRaises(DemoBrokerError):
            rt.instances_rebalance("manual", dry_run=True)

        # 日損線本身倒掛（40/30）時，監控拒絕猜值並回報錯誤
        wdir_inv = self.root / "r3_1_inv"
        sender_inv = FakeOkxDemoSender(equity_usdt="10000")
        app_inv = create_lite_app(
            project_root=REPO,
            data_dir=self.root / "none",
            work_dir=wdir_inv,
            dist_dir=self.root / "no-dist",
            external_kill_switch_path=self.root / "r3_1_inv_ks.jsonl",
            demo_sender=sender_inv,
        )
        c_inv = TestClient(app_inv)
        eng_inv = app_inv.state.portfolio_runtime.ctx()["engine"]
        d_inv = eng_inv.get_config().to_dict()
        d_inv["disaster_daily_loss_pct"] = "40"
        d_inv["hard_daily_loss_pct"] = "30"
        self._overwrite_config_json(wdir_inv, d_inv)
        r_inv = c_inv.post("/api/portfolio/account/refresh")
        self.assertEqual(r_inv.status_code, 400)

    def test_r3_2_new_demo_with_heartbeat_only_never_falls_back_to_legacy_20_30(self):
        """第三輪複核 #2：新版 PortfolioRuntime 建立 Demo 即寫入唯一版本標記；僅有心跳紀錄也絕不判成舊版 20/30。"""
        mstore = MarketSeriesStore(data_dir=self.root / "none")

        # 1) 新版 PortfolioRuntime 未建實例、未刷新帳戶，只寫一次心跳 -> 單獨還原 Demo 仍為 10/15、收租 0% 關
        w_rt = self.root / "r3_2_rt"
        rt = PortfolioRuntime(
            project_root=REPO,
            data_dir=self.root / "none",
            work_dir=w_rt,
            kill_switch_path=self.root / "r3_2_ks.jsonl",
        )
        rt.ctx()
        DaemonStatus(rt, tick_seconds=5.0, heartbeat_seconds=10.0).beat()
        w_rt_restored = self.root / "r3_2_rt_restored"
        self._copy_sqlite_db(w_rt / "lite_demo.sqlite3", w_rt_restored / "lite_demo.sqlite3")
        c_rt = LitePaperEngine(work_dir=w_rt_restored, market_store=mstore).get_config()
        self.assertEqual((c_rt.disaster_daily_loss_pct, c_rt.hard_daily_loss_pct), (D("10.0"), D("15.0")))
        self.assertFalse(c_rt.strategy_enabled["carry_3_spot_swap"])
        self.assertEqual(c_rt.carry_spot_pct, D("0"))

        # 2) 單獨空 Demo 只含暫態心跳鍵（無實質業務紀錄、無版本標記）-> 不可視為舊安裝 20/30
        w_hb = self.root / "r3_2_hb_only"
        ds_hb = DemoExecutionStore(w_hb)
        ds_hb.kv_set("portfolio_daemon_status_v1", {"mode": "external", "last_heartbeat_at": "2026-12-25T12:00:00Z"})
        c_hb = LitePaperEngine(work_dir=w_hb, market_store=mstore).get_config()
        self.assertEqual((c_hb.disaster_daily_loss_pct, c_hb.hard_daily_loss_pct), (D("10.0"), D("15.0")))
        self.assertFalse(c_hb.strategy_enabled["carry_3_spot_swap"])

    def test_r3_3_corrupt_or_incomplete_v2_marker_and_v2_paper_never_write_defaults(self):
        """第三輪複核 #3：標記殘缺／倒掛／不支援版本，以及 v2 Paper 缺必要鍵皆須 fail-closed，絕不寫入 10/15 或補 30%。"""
        mstore = MarketSeriesStore(data_dir=self.root / "none")
        valid_21_31 = {
            **LitePortfolioConfig().to_dict(),
            "disaster_daily_loss_pct": "21",
            "hard_daily_loss_pct": "31",
        }
        bad_payloads = (
            ("missing_effective_config", {"schema_version": CONFIG_SCHEMA_VERSION}),
            ("partial_soft_only", {"schema_version": CONFIG_SCHEMA_VERSION, "effective_config": {"disaster_daily_loss_pct": "21"}}),
            (
                "inverted_21_15",
                {
                    "schema_version": CONFIG_SCHEMA_VERSION,
                    "effective_config": {**valid_21_31, "hard_daily_loss_pct": "15"},
                },
            ),
            ("unsupported_v3", {"schema_version": 3, "effective_config": {"foo": "bar"}}),
            ("unsupported_v1", {"schema_version": 1, "effective_config": valid_21_31}),
            ("missing_carry_subkey", {
                "schema_version": CONFIG_SCHEMA_VERSION,
                "effective_config": {
                    **valid_21_31,
                    "strategy_enabled": {"core_tsmom_1d": True, "donchian_ens_9": True, "xsmom_14d_stagger7": True},
                },
            }),
        )
        for label, bad_meta in bad_payloads:
            with self.subTest(bad_demo_marker=label):
                wdir = self.root / f"r3_3_{label}"
                ds = DemoExecutionStore(wdir)
                ds.kv_set(DEMO_INSTALL_META_KV, bad_meta)
                with self.assertRaises(LedgerInitError):
                    LitePaperEngine(work_dir=wdir, market_store=mstore)
                # 確認未寫入 initialized 與 config
                p_db = wdir / "lite_paper.sqlite3"
                if p_db.exists():
                    with contextlib.closing(sqlite3.connect(str(p_db))) as pc:
                        kv = dict(pc.execute("SELECT k, v FROM kv_state").fetchall())
                    self.assertNotIn("initialized", kv)
                    self.assertNotIn("config", kv)
                # 修復標記後重開必須恢復原 21/31
                ds.kv_set(
                    DEMO_INSTALL_META_KV,
                    {"schema_version": CONFIG_SCHEMA_VERSION, "config_rev": 2, "effective_config": valid_21_31},
                )
                c_ok = LitePaperEngine(work_dir=wdir, market_store=mstore).get_config()
                self.assertEqual((c_ok.disaster_daily_loss_pct, c_ok.hard_daily_loss_pct), (D("21"), D("31")))

        # 舊版 v2 Paper 缺 hard 鍵（尚未遷移）：無合法同版 Demo 副本時必報 LedgerInitError，絕不補 30%
        w_p_only = self.root / "r3_3_v2_paper_no_demo"
        d = LitePortfolioConfig().to_dict()
        d["disaster_daily_loss_pct"] = "12"
        d.pop("hard_daily_loss_pct")
        self._write_legacy_paper_db(w_p_only, d, schema_version=CONFIG_SCHEMA_VERSION, config_rev=2)
        with self.assertRaises(LedgerInitError):
            LitePaperEngine(work_dir=w_p_only, market_store=mstore)
        self.assertFalse((w_p_only / "lite_config.sqlite3").exists())

        # 舊版 v2 Paper 缺 hard 鍵，但同目錄 Demo 有可證實同版次的合法 12/18 副本 -> 還原 12/18
        w_p_with_demo = self.root / "r3_3_v2_paper_with_demo"
        d12_18 = {**LitePortfolioConfig().to_dict(), "disaster_daily_loss_pct": "12", "hard_daily_loss_pct": "18"}
        d2 = dict(d12_18)
        d2.pop("hard_daily_loss_pct")
        self._write_legacy_paper_db(w_p_with_demo, d2, schema_version=CONFIG_SCHEMA_VERSION, config_rev=2)
        DemoExecutionStore(w_p_with_demo).kv_set(
            DEMO_INSTALL_META_KV,
            {"schema_version": CONFIG_SCHEMA_VERSION, "config_rev": 2, "effective_config": d12_18},
        )
        c_rest = LitePaperEngine(work_dir=w_p_with_demo, market_store=mstore).get_config()
        self.assertEqual((c_rest.disaster_daily_loss_pct, c_rest.hard_daily_loss_pct), (D("12"), D("18")))

        # 舊版 v2 Paper 缺 hard 鍵，若 Demo 副本版次落後於 Paper -> 不可拿舊版次冒充，必拋 LedgerInitError
        w_p_stale_demo = self.root / "r3_3_v2_paper_stale_demo"
        self._write_legacy_paper_db(w_p_stale_demo, d2, schema_version=CONFIG_SCHEMA_VERSION, config_rev=99)
        DemoExecutionStore(w_p_stale_demo).kv_set(
            DEMO_INSTALL_META_KV,
            {"schema_version": CONFIG_SCHEMA_VERSION, "config_rev": 2, "effective_config": d12_18},
        )
        with self.assertRaises(LedgerInitError):
            LitePaperEngine(work_dir=w_p_stale_demo, market_store=mstore)

        # lite_config.sqlite3 本身殘缺／版本不支援（規則 B）：保留損毀原檔、程式照常啟動並啟用最嚴保護（<=10/15、收租關、低槓桿）＋警告
        w_cfg_bad = self.root / "r3_3_cfg_bad"
        LitePaperEngine(work_dir=w_cfg_bad, market_store=mstore)
        for label, bad_raw, bad_sv in (("missing_hard", d2, None), ("unsupported_v3", d12_18, 3)):
            with self.subTest(degraded_config=label):
                self._overwrite_config_json(w_cfg_bad, bad_raw, schema_version=bad_sv)
                raw_before = (w_cfg_bad / "lite_config.sqlite3").read_bytes()
                eng_deg = LitePaperEngine(work_dir=w_cfg_bad, market_store=mstore)
                c_deg = eng_deg.get_config()
                self.assertLessEqual(c_deg.disaster_daily_loss_pct, D("10.0"))
                self.assertLessEqual(c_deg.hard_daily_loss_pct, D("15.0"))
                self.assertFalse(c_deg.carry_effective_enabled)
                self.assertEqual(c_deg.carry_spot_pct, D("0"))
                self.assertTrue(eng_deg.config_store.recovery_warning)
                self.assertEqual((w_cfg_bad / "lite_config.sqlite3").read_bytes(), raw_before)
                # 損毀降級期間拒絕盲寫覆蓋原損毀檔
                self.assertEqual(eng_deg.reset_paper(preset_id="aggressive")["reason"], "config_store_sync_failed")

    def test_r3_4_config_write_lock_blocks_config_mutation_and_keeps_single_source_consistent(self):
        """第三輪複核 #4：設定檔寫鎖期間所有設定寫入必回失敗（HTTP 503）且回滾 Paper，解鎖重試後兩邊完全一致。"""
        mstore = MarketSeriesStore(data_dir=self.root / "none")
        wdir = self.root / "r3_4_sync"
        eng = LitePaperEngine(work_dir=wdir, market_store=mstore)
        ds = DemoExecutionStore(wdir)
        self.assertTrue(eng.reset_paper(total_capital_usdt=D("1000"), preset_id="aggressive")["ok"])

        # 驗證無鎖時拿掉 Paper 只留 lite_config + lite_demo 還原必為 25/35 4x
        r_agg = self.root / "r3_4_restored_agg"
        self._copy_sqlite_db(eng.config_store.db_path, r_agg / "lite_config.sqlite3")
        self._copy_sqlite_db(ds.db_path, r_agg / "lite_demo.sqlite3")
        c_agg = LitePaperEngine(work_dir=r_agg, market_store=mstore).get_config()
        self.assertEqual((c_agg.disaster_daily_loss_pct, c_agg.hard_daily_loss_pct, c_agg.directional_multiplier), (D("25"), D("35"), D("4.00")))

        # 持有 lite_config.sqlite3 SQLite 寫鎖（BEGIN IMMEDIATE）：reset / apply / pause / exit 全數必須回失敗且回滾 Paper
        with contextlib.closing(sqlite3.connect(str(eng.config_store.db_path), isolation_level=None)) as wconn:
            wconn.execute("BEGIN IMMEDIATE")
            try:
                with mock.patch.object(PortfolioConfigStore, "_WRITE_TIMEOUT_S", 0.15, create=True):
                    r_rst = eng.reset_paper(total_capital_usdt=D("1000"), preset_id="demo_first_1x")
                    self.assertFalse(r_rst["ok"])
                    self.assertEqual(r_rst["reason"], "config_store_sync_failed")

                    r_ap = eng.apply_config({"disaster_daily_loss_pct": "12", "hard_daily_loss_pct": "18"})
                    self.assertFalse(r_ap["applied"])
                    self.assertEqual(r_ap["reason"], "config_store_sync_failed")

                    r_pause = eng.set_pause_new_entries(True)
                    self.assertFalse(r_pause["ok"])
                    self.assertEqual(r_pause["reason"], "config_store_sync_failed")

                    r_exit = eng.exit_single_strategy("core_tsmom_1d")
                    self.assertFalse(r_exit["ok"])
                    self.assertEqual(r_exit["reason"], "config_store_sync_failed")
            finally:
                wconn.execute("ROLLBACK")

        # 鎖定失敗期間必維持原值 25/35 4x、未暫停、core_tsmom_1d 仍啟用
        c_after_lock = eng.get_config()
        self.assertEqual((c_after_lock.disaster_daily_loss_pct, c_after_lock.hard_daily_loss_pct), (D("25"), D("35")))
        self.assertFalse(c_after_lock.pause_new_entries)
        self.assertTrue(c_after_lock.strategy_enabled["core_tsmom_1d"])

        # 驗證 HTTP API 在設定檔寫鎖時回傳 503（絕不假報 200）
        app_lock = create_lite_app(
            project_root=REPO,
            data_dir=self.root / "none",
            work_dir=wdir,
            dist_dir=self.root / "no-dist",
            external_kill_switch_path=self.root / "r3_4_ks.jsonl",
        )
        c_lock_api = TestClient(app_lock)
        with contextlib.closing(sqlite3.connect(str(eng.config_store.db_path), isolation_level=None)) as wconn:
            wconn.execute("BEGIN IMMEDIATE")
            try:
                with mock.patch.object(PortfolioConfigStore, "_WRITE_TIMEOUT_S", 0.15, create=True):
                    self.assertEqual(
                        c_lock_api.post("/api/lite/paper/reset", json={"total_capital_usdt": "1000", "preset_id": "demo_first_1x"}).status_code,
                        503,
                    )
                    self.assertEqual(
                        c_lock_api.post("/api/lite/config/apply", json={"patch": {"disaster_daily_loss_pct": "12", "hard_daily_loss_pct": "18"}}).status_code,
                        503,
                    )
                    self.assertEqual(
                        c_lock_api.post("/api/lite/actions/pause", json={"paused": True}).status_code,
                        503,
                    )
            finally:
                wconn.execute("ROLLBACK")

        # 解鎖後重試全部 4 種寫入：皆成功，且移除 Paper 後單由 lite_config + lite_demo 還原完全一致
        self.assertTrue(eng.reset_paper(total_capital_usdt=D("1000"), preset_id="demo_first_1x")["ok"])
        self.assertTrue(eng.apply_config({"disaster_daily_loss_pct": "12", "hard_daily_loss_pct": "18"})["applied"])
        self.assertTrue(eng.set_pause_new_entries(True)["ok"])
        self.assertTrue(eng.exit_single_strategy("core_tsmom_1d")["ok"])

        r_final = self.root / "r3_4_restored_final"
        self._copy_sqlite_db(eng.config_store.db_path, r_final / "lite_config.sqlite3")
        self._copy_sqlite_db(ds.db_path, r_final / "lite_demo.sqlite3")
        c_paper = eng.get_config()
        c_demo = LitePaperEngine(work_dir=r_final, market_store=mstore).get_config()
        self.assertEqual(c_demo.to_dict(), c_paper.to_dict())
        self.assertEqual((c_demo.disaster_daily_loss_pct, c_demo.hard_daily_loss_pct), (D("12"), D("18")))
        self.assertTrue(c_demo.pause_new_entries)
        self.assertFalse(c_demo.strategy_enabled["core_tsmom_1d"])

    def test_r3_random_sequence_invariants_across_install_upgrade_sync_lock_corrupt_restore_restart(self):
        """狀態規則表不變量隨機序列測試：新裝／升級／改設定／切檔／重設／單邊鎖定／單庫還原／標記損壞／重啟／停損監控。"""
        self._isolate_demo_credentials()
        from tests.test_catos_lite_cut2 import FakeOkxDemoSender

        mstore = MarketSeriesStore(data_dir=self.root / "none")
        presets = ("demo_first_1x", "demo_step_1_5x", "steady", "recommended", "aggressive")

        for seed in range(6):
            rng = random.Random(20261225 + seed)
            wdir = self.root / f"rand_seed_{seed}"
            ks_path = self.root / f"rand_ks_{seed}.jsonl"
            sender = FakeOkxDemoSender(equity_usdt="10000")

            # 一半種子從全新安裝開始，一半種子從舊版（v1 22/33 + 舊 Demo）升級開始
            if seed % 2 == 0:
                rt = PortfolioRuntime(
                    project_root=REPO, data_dir=self.root / "none", work_dir=wdir, kill_switch_path=ks_path, demo_sender=sender, lazy=True
                )
                rt.ctx()
            else:
                self._write_legacy_paper_db(
                    wdir,
                    {
                        "total_capital_usdt": "1000.00",
                        "preset_id": "steady",
                        "carry_spot_pct": "10.00",
                        "directional_multiplier": "2.00",
                        "disaster_daily_loss_pct": "22",
                        "hard_daily_loss_pct": "33",
                    },
                )
                ds_v1 = DemoExecutionStore(wdir)
                ds_v1.kv_set(INSTANCE_KV, {"core_tsmom_1d": {"strategy_id": "core_tsmom_1d", "state": "running", "multiplier": "2.0"}})
                rt = PortfolioRuntime(
                    project_root=REPO, data_dir=self.root / "none", work_dir=wdir, kill_switch_path=ks_path, demo_sender=sender, lazy=True
                )
                rt.ctx()

            expected = LitePortfolioConfig() if seed % 2 == 0 else replace(
                LitePortfolioConfig.legacy_defaults(), preset_id="steady", directional_multiplier=D("2.00"),
                disaster_daily_loss_pct=D("22"), hard_daily_loss_pct=D("33"), max_total_short_pct=D("35"),
            )
            self.assertEqual(rt.config(), expected)

            for step in range(14):
                op = rng.choice((
                    "patch_loss",
                    "switch_preset",
                    "reset_same",
                    "pause_toggle",
                    "locked_write",
                    "restore_demo_only",
                    "corrupt_marker_copy",
                    "restart_both",
                    "monitor_under_bad_capital",
                ))
                eng = rt.ctx()["engine"]

                if op == "patch_loss":
                    soft = rng.choice((10, 12, 15, 20, 22))
                    hard = soft + rng.choice((5, 8, 10))
                    ap = eng.apply_config({"disaster_daily_loss_pct": str(soft), "hard_daily_loss_pct": str(hard)})
                    self.assertTrue(ap["applied"], (seed, step, ap))
                    expected = replace(expected, disaster_daily_loss_pct=D(soft), hard_daily_loss_pct=D(hard))

                elif op == "switch_preset":
                    pid = rng.choice(presets)
                    was_carry = expected.carry_effective_enabled
                    ap = eng.apply_config({"preset_id": pid})
                    self.assertTrue(ap["applied"], (seed, step, pid, ap))
                    got = eng.get_config()
                    if not was_carry:
                        self.assertFalse(got.carry_effective_enabled, "switched preset re-enabled inactive carry")
                    # 重選目前檔位要保留自訂值與原始精度，只有換檔才套用檔位數值。
                    if pid != expected.preset_id:
                        profile = PRESET_PROFILES[pid]
                        carry = D(profile["carry_spot_pct"]) if was_carry else expected.carry_spot_pct
                        expected = replace(
                            expected, preset_id=pid, carry_spot_pct=carry,
                            strategy_enabled={**expected.strategy_enabled, "carry_3_spot_swap": was_carry and carry > 0},
                            directional_multiplier=D(profile["directional_multiplier"]),
                            single_coin_dir_cap_pct=D(profile["single_coin_dir_cap_pct"]),
                            max_total_short_pct=D(profile["max_total_short_pct"]),
                            disaster_daily_loss_pct=D(profile["disaster_daily_loss_pct"]),
                            hard_daily_loss_pct=D(profile["hard_daily_loss_pct"]),
                        )

                elif op == "reset_same":
                    cap = D(str(rng.choice((500, 1000, 2500))))
                    rst = eng.reset_paper(total_capital_usdt=cap)
                    self.assertTrue(rst["ok"], (seed, step, rst))
                    got = eng.get_config()
                    self.assertEqual(
                        (got.disaster_daily_loss_pct, got.hard_daily_loss_pct),
                        (expected.disaster_daily_loss_pct, expected.hard_daily_loss_pct),
                    )
                    expected = replace(expected, total_capital_usdt=cap)

                elif op == "pause_toggle":
                    new_p = not expected.pause_new_entries
                    r_p = eng.set_pause_new_entries(new_p)
                    self.assertTrue(r_p["ok"], (seed, step, r_p))
                    expected = replace(expected, pause_new_entries=new_p)
                    self.assertEqual(eng.get_config().pause_new_entries, new_p)

                elif op == "locked_write":
                    with contextlib.closing(sqlite3.connect(str(wdir / "lite_config.sqlite3"), isolation_level=None)) as wc:
                        wc.execute("BEGIN IMMEDIATE")
                        try:
                            with mock.patch.object(PortfolioConfigStore, "_WRITE_TIMEOUT_S", 0.1, create=True):
                                fail_r = eng.apply_config({"disaster_daily_loss_pct": "35", "hard_daily_loss_pct": "45"})
                                self.assertFalse(fail_r["applied"])
                                self.assertEqual(fail_r["reason"], "config_store_sync_failed")
                        finally:
                            wc.execute("ROLLBACK")
                    # 寫鎖失敗不得改動原值或放寬停損
                    self.assertEqual(eng.get_config().to_dict(), expected.to_dict())

                elif op == "restore_demo_only":
                    # 拿掉 Paper 只留 lite_config + lite_demo 重開仍維持原值
                    rdir = self.root / f"rand_rest_{seed}_{step}"
                    self._copy_sqlite_db(wdir / "lite_config.sqlite3", rdir / "lite_config.sqlite3")
                    self._copy_sqlite_db(wdir / "lite_demo.sqlite3", rdir / "lite_demo.sqlite3")
                    restored = LitePaperEngine(work_dir=rdir, market_store=mstore).get_config()
                    self.assertEqual(restored.to_dict(), expected.to_dict())

                elif op == "corrupt_marker_copy":
                    cdir = self.root / f"rand_corrupt_{seed}_{step}"
                    self._copy_sqlite_db(wdir / "lite_config.sqlite3", cdir / "lite_config.sqlite3")
                    self._overwrite_config_json(cdir, {"disaster_daily_loss_pct": "10"})
                    raw_corrupt = (cdir / "lite_config.sqlite3").read_bytes()
                    eng_c = LitePaperEngine(work_dir=cdir, market_store=mstore)
                    c_c = eng_c.get_config()
                    self.assertLessEqual(c_c.disaster_daily_loss_pct, D("10.0"))
                    self.assertLessEqual(c_c.hard_daily_loss_pct, D("15.0"))
                    self.assertFalse(c_c.carry_effective_enabled)
                    self.assertTrue(eng_c.config_store.recovery_warning)
                    self.assertEqual((cdir / "lite_config.sqlite3").read_bytes(), raw_corrupt)

                elif op == "restart_both":
                    rt = PortfolioRuntime(
                        project_root=REPO, data_dir=self.root / "none", work_dir=wdir, kill_switch_path=ks_path, demo_sender=sender, lazy=True
                    )
                    rt.ctx()
                    self.assertEqual(rt.config().to_dict(), expected.to_dict())

                elif op == "monitor_under_bad_capital":
                    # 複製一份隔離目錄測日損監控在非日損欄位無效時仍必觸發硬鎖
                    mdir = self.root / f"rand_mon_{seed}_{step}"
                    self._copy_sqlite_db(wdir / "lite_config.sqlite3", mdir / "lite_config.sqlite3")
                    self._copy_sqlite_db(wdir / "lite_paper.sqlite3", mdir / "lite_paper.sqlite3")
                    self._copy_sqlite_db(wdir / "lite_demo.sqlite3", mdir / "lite_demo.sqlite3")
                    mks = self.root / f"rand_mon_ks_{seed}_{step}.jsonl"
                    msender = FakeOkxDemoSender(equity_usdt="10000")
                    mrt = PortfolioRuntime(
                        project_root=REPO, data_dir=self.root / "none", work_dir=mdir, kill_switch_path=mks, demo_sender=msender, lazy=True
                    )
                    meng = mrt.ctx()["engine"]
                    mrt.refresh_account(wait=2.0)
                    bad_d = meng.get_config().to_dict()
                    bad_d["total_capital_usdt"] = "99"
                    self._overwrite_config_json(mdir, bad_d)
                    hard_pct = expected.hard_daily_loss_pct
                    msender.equity_usdt = str(D("10000") * (D("100") - hard_pct) / D("100"))
                    view = mrt.refresh_account(wait=2.0)
                    self.assertTrue(view["risk"]["hard_latched"])
                    self.assertTrue(shared_ks.status(mks)["engaged"])

                # 每一步不變量檢查：使用者原值不變、有效門檻與期望一致
                cur = rt.config()
                self.assertEqual(cur.to_dict(), expected.to_dict())
                self.assertEqual(cur.validate(), [])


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
