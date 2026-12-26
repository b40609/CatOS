"""開源試用版的預設值與對外規則（2026-12-22 起，2026-12-26 小改版收緊為 10%/15% 日損與收租預設關閉）。

倍率：新安裝一律 1 倍，使用者自己調；日損預設 10% 停新增／15% 全平；收租預設關閉（0%，留全倉 USDT 現金池）。
既有安裝維持原本設定（含缺欄位舊帳本補舊版 20%/30%、收租 10% 開），只剩 Demo 帳本時走新預設 10%/15%（比主幹更嚴且保留既有實例倍率），
不引入額外設定檔或跨檔協調機制。
零網路、只寫暫存目錄、不開啟任何金鑰檔。
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sqlite3
import tempfile
import unittest
import warnings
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
    def _write_paper_config_db(wdir: Path, stored_cfg: dict) -> Path:
        wdir.mkdir(parents=True, exist_ok=True)
        db = wdir / "lite_paper.sqlite3"
        with contextlib.closing(sqlite3.connect(str(db))) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS kv_state (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
            conn.execute("INSERT OR REPLACE INTO kv_state (k, v) VALUES ('initialized', 'true')")
            conn.execute(
                "INSERT OR REPLACE INTO kv_state (k, v) VALUES ('config', ?)",
                (json.dumps(stored_cfg, ensure_ascii=False),),
            )
            conn.commit()
        return db

    def _isolate_demo_credentials(self) -> None:
        # FakeOkxDemoSender 只替代傳輸層，連線前也必須隔離本機憑證載入。
        self.enterContext(
            mock.patch(
                "catos_lite.okx_demo_client.load_demo_credential_sets",
                return_value=([DemoCredentials("K", "S", "P")], self.root / "fake-demo.json"),
            )
        )

    def test_fresh_install_starts_at_one_x_everywhere(self):
        eng = self._engine()
        cfg = eng.get_config()
        self.assertEqual(cfg.directional_multiplier, D(1))
        self.assertEqual(cfg.disaster_daily_loss_pct, D("10.0"))
        self.assertEqual(cfg.hard_daily_loss_pct, D("15.0"))
        self.assertEqual(cfg.carry_spot_pct, D("0"))
        self.assertFalse(cfg.strategy_enabled["carry_3_spot_swap"])
        self.assertFalse(cfg.carry_effective_enabled)
        self.assertEqual(cfg.effective_carry_spot_pct, D("0"))
        self.assertEqual(cfg.carry_budget_usdt, D("0"))
        self.assertEqual(cfg.directional_budget_usdt, D("1000"))
        self.assertEqual(D(cfg.to_dict()["usdt_pool_pct"]), D("100"))
        self.assertEqual(
            cfg.directional_weights,
            {"core_tsmom_1d": D("0.34"), "donchian_ens_9": D("0.33"), "xsmom_14d_stagger7": D("0.33")},
        )
        # 收租關閉後不產生現貨或套利永續空單，資金留在全倉 USDT 活水池，方向三核權重不變
        snap = eng.market_store.snapshot_at(eng.market_store.default_paper_start_index())
        virtual, _, _, _, _ = compute_virtual_and_net_targets(cfg, snap)
        self.assertEqual(virtual["carry_3_spot_swap"], {})
        ev = evaluate_config_and_stress(cfg, snap)
        self.assertTrue(ev.approved, ev.reject_reasons)
        self.assertEqual(D(ev.summary["carry_spot_notional_usdt"]), D("0"))

        instances = load_instances(DemoExecutionStore(self.root / "demo"), cfg)
        self.assertEqual(
            {sid: D(instances[sid]["multiplier"]) for sid in DIRECTIONAL_STRATEGY_IDS},
            dict.fromkeys(DIRECTIONAL_STRATEGY_IDS, D(1)),
        )
        self.assertEqual(instances["carry_3_spot_swap"]["state"], "stopped")
        self.assertEqual(D(BacktestRequest(strategy_id="core_tsmom_1d").multiplier), D(1))
        # 小改版不應建立額外設定檔
        self.assertFalse((self.root / "paper" / "lite_config.sqlite3").exists())

    def test_default_config_is_exactly_its_preset(self):
        """預設檔位的每個值都要和 dataclass 預設一致；進階檔位維持 20%/30%（aggressive 25%/35%）。"""
        cfg = LitePortfolioConfig()
        for key, want in PRESET_PROFILES[cfg.preset_id].items():
            if key in ("id", "label", "summary"):
                continue
            have = getattr(cfg, key)
            self.assertEqual(have if isinstance(have, str) else D(have), want if isinstance(have, str) else D(want), key)
        for pid in ("demo_step_1_5x", "steady", "recommended"):
            self.assertEqual(D(PRESET_PROFILES[pid]["disaster_daily_loss_pct"]), D("20"), pid)
            self.assertEqual(D(PRESET_PROFILES[pid]["hard_daily_loss_pct"]), D("30"), pid)
        self.assertEqual(D(PRESET_PROFILES["aggressive"]["disaster_daily_loss_pct"]), D("25"))
        self.assertEqual(D(PRESET_PROFILES["aggressive"]["hard_daily_loss_pct"]), D("35"))

    def test_no_preset_above_one_x_is_labelled_recommended_or_default(self):
        for pid, preset in PRESET_PROFILES.items():
            if D(preset["directional_multiplier"]) > 1:
                self.assertNotIn("推薦", preset["label"], pid)
                self.assertNotIn("預設", preset["label"], pid)

    def test_user_can_raise_the_multiplier(self):
        eng = self._engine()
        eng.apply_config({"directional_multiplier": "2.00"})
        self.assertEqual(self._engine().get_config().directional_multiplier, D(2))

    def test_saved_configs_and_running_instances_keep_their_values(self):
        for pid, preset in PRESET_PROFILES.items():
            saved = LitePortfolioConfig.from_dict({"preset_id": pid}).to_dict()
            with self.subTest(preset=pid):
                again = LitePortfolioConfig.from_dict(saved)
                self.assertEqual(again.to_dict(), saved)
                self.assertEqual(again.directional_multiplier, D(preset["directional_multiplier"]))
                self.assertEqual(LitePortfolioConfig.from_stored_dict(saved).to_dict(), saved)
                # 2026-12-07 之前存的設定沒有這兩個欄位
                old = {k: v for k, v in saved.items() if k not in ("hard_daily_loss_pct", "max_total_short_pct")}
                self.assertEqual(LitePortfolioConfig.from_dict(old).to_dict(), saved)

        # 端到端 SQLite 既有完整帳本測試：寫入 2026-12-07 前／後既有設定後重開引擎，絕不被新預設覆蓋；
        # 之後只修改單一欄位（例如倍率）也維持原本的 20%/30% 與收租設定。
        mstore = MarketSeriesStore(data_dir=self.root / "none")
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
                self._write_paper_config_db(wdir, stored_cfg)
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
                got2 = LitePaperEngine(work_dir=wdir, market_store=mstore).get_config()
                self.assertEqual((got2.disaster_daily_loss_pct, got2.hard_daily_loss_pct), (D("20.0"), D("30.0")))
                self.assertEqual(
                    got2.strategy_enabled["carry_3_spot_swap"],
                    stored_cfg["strategy_enabled"]["carry_3_spot_swap"],
                )

        store = DemoExecutionStore(self.root / "demo2")
        store.kv_set(
            INSTANCE_KV,
            {"core_tsmom_1d": {"strategy_id": "core_tsmom_1d", "state": "running", "alloc_pct": "31", "multiplier": "2.0"}},
        )
        self.assertEqual(load_instances(store, LitePortfolioConfig())["core_tsmom_1d"]["multiplier"], "2.0")

    def test_four_install_scenarios_match_or_tighter_than_main(self):
        """四種安裝情境：全新安裝、既有完整帳本、缺欄位舊帳本、只剩 Demo，均維持與 main 一致或更嚴。"""
        mstore = MarketSeriesStore(data_dir=self.root / "none")

        # 情境 1：全新安裝 -> 10/15、收租 0% 關
        w_fresh = self.root / "sc_fresh"
        c_fresh = LitePaperEngine(work_dir=w_fresh, market_store=mstore).get_config()
        self.assertEqual((c_fresh.disaster_daily_loss_pct, c_fresh.hard_daily_loss_pct), (D("10.0"), D("15.0")))
        self.assertEqual(c_fresh.carry_spot_pct, D("0"))
        self.assertFalse(c_fresh.strategy_enabled["carry_3_spot_swap"])

        # 情境 2：既有完整帳本（含自訂 22/33、2x）-> 完整原值保留
        w_full = self.root / "sc_full"
        full_old = {
            **LitePortfolioConfig.legacy_defaults().to_dict(),
            "directional_multiplier": "2.00",
            "disaster_daily_loss_pct": "22.0",
            "hard_daily_loss_pct": "33.0",
        }
        self._write_paper_config_db(w_full, full_old)
        c_full = LitePaperEngine(work_dir=w_full, market_store=mstore).get_config()
        self.assertEqual((c_full.disaster_daily_loss_pct, c_full.hard_daily_loss_pct), (D("22.0"), D("33.0")))
        self.assertEqual(c_full.directional_multiplier, D("2.00"))
        self.assertEqual(c_full.carry_spot_pct, D("10"))
        self.assertTrue(c_full.strategy_enabled["carry_3_spot_swap"])

        # 情境 3：缺欄位舊帳本（只存倍率、缺日損線、缺收租開關、缺收租占比、舊檔位 soft=40 缺 hard）
        w_partial = self.root / "sc_partial_minimal"
        self._write_paper_config_db(w_partial, {"directional_multiplier": "2"})
        eng_p = LitePaperEngine(work_dir=w_partial, market_store=mstore)
        c_p = eng_p.get_config()
        self.assertEqual((c_p.disaster_daily_loss_pct, c_p.hard_daily_loss_pct), (D("20.0"), D("30.0")))
        self.assertEqual(c_p.carry_spot_pct, D("10"))
        self.assertTrue(c_p.strategy_enabled["carry_3_spot_swap"])
        self.assertEqual(c_p.directional_multiplier, D("2"))
        # 局部更新與未指定檔位重設後仍維持舊預設，不回落成新預設
        self.assertTrue(eng_p.apply_config({"rebalance_buffer_pct": "0.15"})["applied"])
        c_p2 = LitePaperEngine(work_dir=w_partial, market_store=mstore).get_config()
        self.assertEqual((c_p2.disaster_daily_loss_pct, c_p2.hard_daily_loss_pct), (D("20.0"), D("30.0")))
        self.assertTrue(eng_p.reset_paper(total_capital_usdt=D("2000"))["ok"])
        c_p3 = LitePaperEngine(work_dir=w_partial, market_store=mstore).get_config()
        self.assertEqual((c_p3.disaster_daily_loss_pct, c_p3.hard_daily_loss_pct), (D("20.0"), D("30.0")))
        self.assertEqual(c_p3.carry_spot_pct, D("10"))
        self.assertTrue(c_p3.strategy_enabled["carry_3_spot_swap"])

        legacy_full = LitePortfolioConfig.legacy_defaults().to_dict()
        for label, partial in (
            ("drop_both_loss_lines", {k: v for k, v in legacy_full.items() if k not in ("disaster_daily_loss_pct", "hard_daily_loss_pct")}),
            ("drop_carry_toggle", {**legacy_full, "strategy_enabled": {"core_tsmom_1d": True, "donchian_ens_9": True, "xsmom_14d_stagger7": True}}),
            ("drop_carry_pct", {k: v for k, v in legacy_full.items() if k != "carry_spot_pct"}),
        ):
            with self.subTest(partial_case=label):
                ldir = self.root / f"sc_partial_{label}"
                self._write_paper_config_db(ldir, partial)
                got = LitePaperEngine(work_dir=ldir, market_store=mstore).get_config()
                self.assertEqual((got.disaster_daily_loss_pct, got.hard_daily_loss_pct), (D("20.0"), D("30.0")))
                self.assertEqual(got.carry_spot_pct, D("10"))
                self.assertTrue(got.strategy_enabled["carry_3_spot_swap"])

        # 舊帳本存 soft=40 且缺 hard 時，必須保留 main 原有效硬線（不可放寬到 40%）並把軟線收緊至硬線；
        # 明示倒掛仍應拒絕。
        for pid, want_hard in (("demo_first_1x", D("30")), ("steady", D("30")), ("recommended", D("30")), ("aggressive", D("35"))):
            with self.subTest(soft40_preset=pid):
                c_ok = LitePortfolioConfig.from_stored_dict({"preset_id": pid, "disaster_daily_loss_pct": "40"})
                self.assertEqual((c_ok.disaster_daily_loss_pct, c_ok.hard_daily_loss_pct), (want_hard, want_hard))
                self.assertEqual(c_ok.validate(), [])
        # 端到端假交易所驗證：舊 recommended(30%) / aggressive(35%) 軟線 40% 缺硬線時，虧損達原硬線即全平＋硬鎖＋Kill-Switch
        from tests.test_catos_lite_cut2 import FakeOkxDemoSender

        now_legacy = datetime(2026, 12, 25, 4, 0, tzinfo=UTC)
        snap_legacy = mstore.snapshot_at(mstore.default_paper_start_index())
        snap_legacy["source"] = "okx_local_archive"
        snap_legacy["as_of_utc"] = now_legacy.strftime("%Y-%m-%d")
        for pid, drop_eq, want_hard in (("recommended", "7000", D("30")), ("aggressive", "6500", D("35"))):
            with self.subTest(legacy_hard_action=pid):
                ldir = self.root / f"sc_legacy_soft40_{pid}"
                self._write_paper_config_db(
                    ldir,
                    {
                        "total_capital_usdt": "1000.00",
                        "preset_id": pid,
                        "carry_spot_pct": "20.00",
                        "reserve_pct": "0.00",
                        "td_mode": "cross",
                        "contract_leverage": "3",
                        "directional_multiplier": PRESET_PROFILES[pid]["directional_multiplier"],
                        "single_coin_dir_cap_pct": PRESET_PROFILES[pid]["single_coin_dir_cap_pct"],
                        "strategy_enabled": {
                            "carry_3_spot_swap": True,
                            "core_tsmom_1d": True,
                            "donchian_ens_9": True,
                            "xsmom_14d_stagger7": True,
                        },
                        "disaster_daily_loss_pct": "40.0",
                    },
                )
                c_leg = LitePaperEngine(work_dir=ldir, market_store=mstore).get_config()
                self.assertEqual((c_leg.disaster_daily_loss_pct, c_leg.hard_daily_loss_pct), (want_hard, want_hard))
                sender_l = FakeOkxDemoSender(equity_usdt="10000")
                broker_l = OkxDemoBroker(DemoCredentials("K", "S", "P"), sender=sender_l, post_only_wait_s=0.0)
                store_l = DemoExecutionStore(ldir)
                store_l.record_order(OrderResult("eth_l", "ETH-USDT-SWAP", "buy", "market", D("1"), D("1"), D("3200"), D("0"), "FILLED"))
                sender_l.positions_contracts["ETH-USDT-SWAP"] = D("10")
                store_l.get_or_update_risk_state(
                    D("10000"),
                    disaster_daily_loss_pct=c_leg.disaster_daily_loss_pct,
                    hard_daily_loss_pct=c_leg.hard_daily_loss_pct,
                    now_utc=now_legacy,
                )
                sender_l.equity_usdt = drop_eq
                ks_l = ldir / "ks.jsonl"
                res_l = execute_demo_rebalance(
                    broker_l, store_l, config=c_leg, market_snap=snap_legacy, kill_switch_path=ks_l, dry_run=False, now_utc=now_legacy
                )
                self.assertEqual(res_l["halt_reason"], "hard_daily_loss_latched")
                self.assertTrue(store_l.kv_get("hard_latched"))
                self.assertTrue(shared_ks.status(ks_l)["engaged"])
                self.assertEqual(sender_l.positions_contracts["ETH-USDT-SWAP"], D("0"))
                self.assertEqual([p for p in res_l["planned_orders"] if not p["is_reduce"]], [])

        self.assertTrue(
            LitePortfolioConfig.from_dict({"preset_id": "recommended", "disaster_daily_loss_pct": "40", "hard_daily_loss_pct": "30"}).validate()
        )
        # 新裝帳本僅調大軟線超過硬線必須被擋，不可靜默放寬硬線
        fresh_eng = LitePaperEngine(work_dir=self.root / "sc_fresh_no_widen", market_store=mstore)
        bad_patch = fresh_eng.apply_config({"disaster_daily_loss_pct": "20"})
        self.assertFalse(bad_patch["applied"])
        self.assertTrue(any("不得低於" in r for r in bad_patch["reject_reasons"]), bad_patch["reject_reasons"])
        self.assertEqual(fresh_eng.get_config().hard_daily_loss_pct, D("15.0"))

        # 情境 4：只剩 Demo（無 lite_paper.sqlite3；含舊實例或純心跳）-> 走新預設 10/15、收租 0% 關（嚴於 main 的 20/30、收租 10% 開），
        # 且保留既有 Demo 實例倍率 2.0，不探測 Demo、不建額外設定檔。
        w_demo_only = self.root / "sc_demo_only"
        ds = DemoExecutionStore(w_demo_only)
        ds.kv_set(
            INSTANCE_KV,
            {"core_tsmom_1d": {"strategy_id": "core_tsmom_1d", "state": "running", "alloc_pct": "31", "multiplier": "2.0"}},
        )
        eng_d = LitePaperEngine(work_dir=w_demo_only, market_store=mstore)
        c_d = eng_d.get_config()
        self.assertEqual((c_d.disaster_daily_loss_pct, c_d.hard_daily_loss_pct), (D("10.0"), D("15.0")))
        self.assertEqual(c_d.carry_spot_pct, D("0"))
        self.assertFalse(c_d.strategy_enabled["carry_3_spot_swap"])
        self.assertEqual(load_instances(ds, c_d)["core_tsmom_1d"]["multiplier"], "2.0")
        self.assertFalse((w_demo_only / "lite_config.sqlite3").exists())
        self.assertIsNone(ds.kv_get("install_meta_v1"))

        # 新版 Demo 只寫心跳後單獨還原 Demo（無 Paper）-> 仍為 10/15，不退回 20/30
        w_hb = self.root / "sc_demo_heartbeat"
        rt_hb = PortfolioRuntime(project_root=REPO, data_dir=self.root / "none", work_dir=w_hb, kill_switch_path=self.root / "hb_ks.jsonl")
        rt_hb.ctx()
        DaemonStatus(rt_hb, tick_seconds=5.0, heartbeat_seconds=10.0).beat()
        (w_hb / "lite_paper.sqlite3").unlink()
        for suffix in ("-wal", "-shm"):
            side = w_hb / f"lite_paper.sqlite3{suffix}"
            if side.exists():
                side.unlink()
        c_hb = LitePaperEngine(work_dir=w_hb, market_store=mstore).get_config()
        self.assertEqual((c_hb.disaster_daily_loss_pct, c_hb.hard_daily_loss_pct), (D("10.0"), D("15.0")))
        self.assertFalse(c_hb.strategy_enabled["carry_3_spot_swap"])

    def test_switching_preset_never_reenables_disabled_or_zero_pct_carry(self):
        """R1 #2 + R2 #4：切檔／重設絕不重開已停用或 0% 占比的收租，拒絕非布林開關。"""
        mstore = MarketSeriesStore(data_dir=self.root / "none")

        # 1) 開 steady + 收租 -> 明示關閉 -> 切到 recommended：維持關閉且不改寫占比
        eng = LitePaperEngine(work_dir=self.root / "switch_disabled", market_store=mstore)
        self.assertTrue(eng.apply_config({"preset_id": "steady", "strategy_enabled": {"carry_3_spot_swap": True}})["applied"])
        self.assertTrue(eng.apply_config({"strategy_enabled": {"carry_3_spot_swap": False}})["applied"])
        prev = eng.preview_config({"preset_id": "recommended"})
        self.assertFalse(prev["candidate_config"]["strategy_enabled"]["carry_3_spot_swap"])
        self.assertEqual(D(prev["candidate_config"]["carry_spot_pct"]), D("10"))

        # 帶不相干子鍵結果完全一致
        prev_sub = eng.preview_config({"preset_id": "recommended", "strategy_enabled": {"core_tsmom_1d": True}})
        self.assertEqual(prev_sub["candidate_config"], prev["candidate_config"])

        rst = eng.reset_paper(total_capital_usdt=D("2500"), preset_id="recommended")
        self.assertTrue(rst["ok"])
        self.assertFalse(rst["config"]["strategy_enabled"]["carry_3_spot_swap"])
        self.assertEqual(D(rst["config"]["carry_spot_pct"]), D("10"))

        # 2) 新裝 10/15 收租關 0% 切到 steady -> 收租維持關 0%
        fresh = LitePaperEngine(work_dir=self.root / "switch_fresh", market_store=mstore)
        prev_f = fresh.preview_config({"preset_id": "steady"})
        self.assertFalse(prev_f["candidate_config"]["strategy_enabled"]["carry_3_spot_swap"])
        self.assertEqual(D(prev_f["candidate_config"]["carry_spot_pct"]), D("0"))

        # 3) R2 #4：carry_spot_pct=0%（即使開關為 True）切／重設到 recommended 仍維持 0%
        eng_z = LitePaperEngine(work_dir=self.root / "switch_zero_pct", market_store=mstore)
        self.assertTrue(
            eng_z.apply_config({"preset_id": "steady", "carry_spot_pct": "0", "strategy_enabled": {"carry_3_spot_swap": True}})["applied"]
        )
        prev_z = eng_z.preview_config({"preset_id": "recommended"})
        self.assertEqual(D(prev_z["candidate_config"]["carry_spot_pct"]), D("0"))
        self.assertEqual(D(prev_z["summary"]["carry_spot_notional_usdt"]), D("0"))
        rst_z = eng_z.reset_paper(total_capital_usdt=D("1000"), preset_id="recommended")
        self.assertTrue(rst_z["ok"])
        self.assertEqual(D(rst_z["config"]["carry_spot_pct"]), D("0"))

        # 4) 嚴格布林：字串 "false" 不可被靜默當成 True
        with self.assertRaises(ValueError):
            LitePortfolioConfig.apply_patch(
                {"strategy_enabled": {"carry_3_spot_swap": "false"}},
                base=LitePortfolioConfig.legacy_defaults(),
            )
        with self.assertRaises(ValueError):
            eng.preview_config({"strategy_enabled": {"carry_3_spot_swap": "false"}})

    def test_from_dict_and_overview_effective_pool(self):
        """R2 #6/#7：from_dict 新檔不混舊 30%；總覽 pools 顯示生效收租占比與 100% USDT 池。"""
        mstore = MarketSeriesStore(data_dir=self.root / "none")
        c_p = LitePortfolioConfig.from_dict({"preset_id": "demo_first_1x", "disaster_daily_loss_pct": "10"})
        self.assertEqual((c_p.disaster_daily_loss_pct, c_p.hard_daily_loss_pct), (D("10"), D("15")))
        self.assertEqual(LEGACY_HARD_DAILY_LOSS_PCT, D("30.0"))

        eng = LitePaperEngine(work_dir=self.root / "overview_effective_pool", market_store=mstore)
        self.assertTrue(eng.apply_config({"preset_id": "steady", "strategy_enabled": {"carry_3_spot_swap": True}})["applied"])
        self.assertTrue(eng.apply_config({"strategy_enabled": {"carry_3_spot_swap": False}})["applied"])
        rst = eng.reset_paper(total_capital_usdt=D("1000"), preset_id="demo_first_1x")
        self.assertTrue(rst["ok"])
        ov = eng.get_overview()
        self.assertEqual(D(ov["pools"]["carry_spot_pct"]), D("0"))
        self.assertEqual(D(ov["pools"]["usdt_pool_pct"]), D("100"))
        self.assertEqual(D(ov["pools"]["carry_budget_usdt"]), D("0"))
        self.assertEqual(D(ov["pools"]["configured_carry_spot_pct"]), D("10"))

    def test_preflight_carry_min_lot_respects_disabled_carry_and_instance_mode(self):
        """R1 #3 + R2 #3：預設關閉不要求現貨最小張數；實例模式共用 peek_instances（缺列不誤報、獨立收租 running 必檢）。"""
        from tests.test_catos_lite_cut2 import FakeOkxDemoSender

        sender = FakeOkxDemoSender(equity_usdt="100")
        broker = OkxDemoBroker(DemoCredentials("K", "S", "P"), sender=sender, post_only_wait_s=0.0)

        # 獨立收租實例 running -> 依實例 alloc_pct 檢查並回 3 則警告
        ds_run = DemoExecutionStore(self.root / "pf_carry_running")
        ds_run.kv_set(
            INSTANCE_KV,
            {"carry_3_spot_swap": {"strategy_id": "carry_3_spot_swap", "state": "running", "alloc_pct": "9", "multiplier": "1"}},
        )
        pf_run = preflight_demo_account(broker, LitePortfolioConfig(), store=ds_run)
        self.assertEqual(len(pf_run["carry_feasibility"]), 3)
        self.assertEqual(sum(1 for w in pf_run["warnings"] if "無法滿足雙腿最小張數" in w), 3)

        # 獨立收租實例 stopped -> 略過預檢
        ds_run.kv_set(
            INSTANCE_KV,
            {"carry_3_spot_swap": {"strategy_id": "carry_3_spot_swap", "state": "stopped", "alloc_pct": "10", "multiplier": "1"}},
        )
        pf_stop = preflight_demo_account(broker, LitePortfolioConfig(), store=ds_run)
        self.assertEqual(pf_stop["carry_feasibility"], [])
        self.assertFalse(any("無法滿足雙腿最小張數" in w for w in pf_stop["warnings"]))

        # 既有設定（carry=10% 開）在實例模式但未存實例／缺收租列 -> peek_instances 補為 stopped，不誤報
        legacy_cfg = LitePortfolioConfig.legacy_defaults()
        ds_empty = DemoExecutionStore(self.root / "pf_empty")
        self.assertEqual(peek_instances(ds_empty, legacy_cfg)["carry_3_spot_swap"]["state"], "stopped")
        pf_empty = preflight_demo_account(broker, legacy_cfg, store=ds_empty)
        self.assertEqual(pf_empty["carry_feasibility"], [])
        self.assertFalse(any("無法滿足雙腿最小張數" in w for w in pf_empty["warnings"]))

        ds_dir_only = DemoExecutionStore(self.root / "pf_dir_only")
        ds_dir_only.kv_set(
            INSTANCE_KV,
            {"core_tsmom_1d": {"strategy_id": "core_tsmom_1d", "state": "running", "alloc_pct": "31", "multiplier": "1"}},
        )
        pf_dir = preflight_demo_account(broker, legacy_cfg, store=ds_dir_only)
        self.assertEqual(pf_dir["carry_feasibility"], [])
        self.assertFalse(any("無法滿足雙腿最小張數" in w for w in pf_dir["warnings"]))

        # 明確組合模式（use_instances=False）才回退組合設定（10% -> 3 則警告；新預設 0% -> 0 則）
        pf_combo_legacy = preflight_demo_account(broker, legacy_cfg, store=ds_empty, use_instances=False)
        self.assertEqual(len(pf_combo_legacy["carry_feasibility"]), 3)
        self.assertEqual(sum(1 for w in pf_combo_legacy["warnings"] if "無法滿足雙腿最小張數" in w), 3)
        pf_combo_fresh = preflight_demo_account(broker, LitePortfolioConfig(), store=ds_empty, use_instances=False)
        self.assertEqual(pf_combo_fresh["carry_feasibility"], [])
        self.assertFalse(any("無法滿足雙腿最小張數" in w for w in pf_combo_fresh["warnings"]))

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

        with self.assertRaises(DemoBrokerError):
            store.clear_disaster_latch(D("900"), disaster_daily_loss_pct=cfg.disaster_daily_loss_pct, now_utc=now)
        cleared = store.clear_disaster_latch(D("900.01"), disaster_daily_loss_pct=cfg.disaster_daily_loss_pct, now_utc=now)
        self.assertFalse(cleared["disaster_latched"])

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

        # 跨日不洗硬鎖
        next_day_kw = {**kw, "now_utc": now + timedelta(days=1)}
        self.assertTrue(store.get_or_update_risk_state(D("999"), **next_day_kw)["hard_latched"])

    def test_stored_inverted_daily_loss_blocked_on_reset_step_preflight_and_runtime(self):
        """R2 #5：已存倒掛 40/30 在無檔位重設（含 HTTP 422）、Paper 推進、Demo 預檢與 Runtime 調倉均被阻擋並保留原資料。"""
        from tests.test_catos_lite_cut2 import FakeOkxDemoSender

        mstore = MarketSeriesStore(data_dir=self.root / "none")
        wdir = self.root / "stored_inverted"
        eng = LitePaperEngine(work_dir=wdir, market_store=mstore)
        inv = LitePortfolioConfig.from_dict({"preset_id": "recommended"}).to_dict()
        inv["disaster_daily_loss_pct"] = "40"
        inv["hard_daily_loss_pct"] = "30"
        with eng._connect() as conn:
            eng._kv_set(conn, "config", inv)

        c_inv = eng.get_config()
        self.assertEqual((c_inv.disaster_daily_loss_pct, c_inv.hard_daily_loss_pct), (D("40"), D("30")))
        self.assertTrue(c_inv.validate())
        ov = eng.get_overview()
        self.assertFalse(ov["account"]["config_valid"])
        self.assertTrue(ov["account"]["config_errors"])

        rst_bad = eng.reset_paper(total_capital_usdt=D("1500"))
        self.assertFalse(rst_bad["ok"])
        self.assertEqual(rst_bad["reason"], "invalid_config")
        self.assertEqual(eng.get_config().total_capital_usdt, D("1000"))

        # API 層同樣回 HTTP 422
        app = create_lite_app(
            project_root=REPO,
            data_dir=self.root / "none",
            work_dir=wdir,
            dist_dir=self.root / "no-dist",
            external_kill_switch_path=self.root / "inv_api_ks.jsonl",
        )
        client = TestClient(app)
        resp_reset = client.post("/api/lite/paper/reset", json={"total_capital_usdt": "1500"})
        self.assertEqual(resp_reset.status_code, 422, resp_reset.text)
        self.assertFalse(resp_reset.json()["reset"]["ok"])

        step_bad = eng.step_rebalance(advance_days=1)
        self.assertFalse(step_bad["ok"])
        self.assertEqual(step_bad["reason"], "invalid_config")

        sender = FakeOkxDemoSender(equity_usdt="1000")
        broker = OkxDemoBroker(DemoCredentials("K", "S", "P"), sender=sender, post_only_wait_s=0.0)
        pf = preflight_demo_account(broker, c_inv, store=DemoExecutionStore(wdir))
        self.assertFalse(pf["ready_to_trade"])
        self.assertTrue(any("不得低於" in b for b in pf["blockers"]), pf["blockers"])

        rt = PortfolioRuntime(
            project_root=REPO,
            data_dir=self.root / "none",
            work_dir=wdir,
            kill_switch_path=self.root / "inv_ks.jsonl",
            demo_sender=sender,
        )
        with self.assertRaises(DemoBrokerError):
            rt.instances_rebalance("manual", dry_run=True)

        # 指定合法檔位重設可恢復正常
        rst_fix = eng.reset_paper(total_capital_usdt=D("1500"), preset_id="steady")
        self.assertTrue(rst_fix["ok"])
        self.assertEqual(eng.get_config().validate(), [])
        self.assertEqual((eng.get_config().disaster_daily_loss_pct, eng.get_config().hard_daily_loss_pct), (D("20"), D("30")))

    def test_non_loss_invalid_paper_field_never_blocks_demo_hard_stop_monitoring(self):
        """R3 #1：Paper 本金等非日損欄位無效時，Demo 虧損 15% 仍必觸發硬鎖與 Kill-Switch；一般調倉仍被擋。"""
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

        eng = rt.ctx()["engine"]
        bad = eng.get_config().to_dict()
        bad["total_capital_usdt"] = "99"
        with eng._connect() as conn:
            eng._kv_set(conn, "config", bad)
        self.assertTrue(eng.get_config().validate())
        self.assertEqual(eng.get_config().validate_daily_loss_thresholds(), [])

        sender.equity_usdt = "8500"
        res = client.post("/api/portfolio/account/refresh")
        self.assertEqual(res.status_code, 200, res.text)
        acct = res.json()["account"]
        self.assertTrue(acct["risk"]["hard_latched"])
        self.assertTrue(rt.demo_store.kv_get("hard_latched"))
        self.assertTrue(shared_ks.status(ks_path)["engaged"])
        self.assertTrue(acct.get("config_warnings"))
        self.assertTrue(acct.get("new_exposure_blocked"))

        with self.assertRaises(DemoBrokerError):
            rt.instances_rebalance("manual", dry_run=True)

        # 日損線本身倒掛（40/30）時，監控拒絕猜值並回報 400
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
        with eng_inv._connect() as conn:
            eng_inv._kv_set(conn, "config", d_inv)
        self.assertEqual(c_inv.post("/api/portfolio/account/refresh").status_code, 400)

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
        for word in ("核准", "撤銷", "啟動", "暫停", "恢復", "停止", "調倉", "平倉", "解鎖", "git push", "合併"):
            self.assertIn(word, ask)
        for command in ("strategy approve", "kill clear", "demo rearm"):
            self.assertIn(command, ask)
        self.assertIn("一次同意只涵蓋那一次操作", ask)
        self.assertIn("兩件事都取得明確同意", ask)

    def test_personal_authorizations_stay_local(self):
        ignored = (REPO / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn("CLAUDE.local.md", ignored)
        self.assertIn("/docs/maintainer-authorizations.local.md", ignored)
        self.assertFalse((REPO / "docs" / "maintainer-authorizations.md").exists())
        self.assertNotIn("docs/maintainer-authorizations.md", self.rules)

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
    def test_first_screen_explains_simulation_and_links_to_limits(self):
        intro = (REPO / "README.md").read_text(encoding="utf-8").split("![", 1)[0]
        for phrase in ("可能賠光", "沒有實盤", "Builder Code", "可能獲得分潤", "沒有真實手續費", "自動送出模擬委託"):
            self.assertIn(phrase, intro)
        for name in ("risk-disclosure", "builder-code", "known-issues", "using-ai-agents"):
            path = f"docs/{name}.md"
            self.assertIn(f"]({path})", intro)
            self.assertTrue((REPO / path).is_file())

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
