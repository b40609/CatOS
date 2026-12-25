"""開源試用版的預設值與對外規則（2026-12-22 起，2026-12-25 收緊為 10%/15% 日損與收租預設關閉）。

倍率：新安裝一律 1 倍，使用者自己調；日損預設 10% 停新增／15% 全平；收租預設關閉（0%，留全倉 USDT 現金池）。
已經存好的設定（含 2026-12-07 前未寫入 hard_daily_loss_pct 的舊帳本）與執行中的實例不因預設改變而變動。
零網路、只寫暫存目錄、不開啟任何金鑰檔。
"""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
import warnings
from decimal import Decimal
from pathlib import Path
from unittest import mock

from catos import okx_demo, okx_demo_exchange, protection
from catos_lite.api import LITE_VERSION, BacktestRequest
from catos_lite.broker import CATOS_ORDER_TAG
from catos_lite.config import (
    DIRECTIONAL_STRATEGY_IDS,
    LEGACY_HARD_DAILY_LOSS_PCT,
    PRESET_PROFILES,
    LitePortfolioConfig,
)
from catos_lite.demo_instances import INSTANCE_KV, load_instances
from catos_lite.ledger import LitePaperEngine, MarketSeriesStore
from catos_lite.okx_demo_store import DemoExecutionStore
from catos_lite.okx_demo_types import PORTFOLIO_CREDENTIALS_ENV, resolve_credentials_path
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
