"""開源試用版的預設值與對外規則（2026-12-22，開源試用前修正第 2～5 項）。

倍率：新安裝一律 1 倍，使用者自己調；已經存好的設定與執行中的實例不因預設改變而變動。
零網路、只寫暫存目錄、不開啟任何金鑰檔。
"""

from __future__ import annotations

import io
import os
import tempfile
import unittest
import warnings
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from unittest import mock

from catos import okx_demo, okx_demo_exchange, protection
from catos_lite.api import BacktestRequest
from catos_lite.broker import CATOS_ORDER_TAG
from catos_lite.config import (
    DIRECTIONAL_STRATEGY_IDS,
    PRESET_PROFILES,
    LitePortfolioConfig,
)
from catos_lite.demo_instances import INSTANCE_KV, load_instances
from catos_lite.ledger import DAY_MS, LitePaperEngine, MarketSeriesStore
from catos_lite.okx_demo_store import DemoExecutionStore
from catos_lite.okx_demo_types import PORTFOLIO_CREDENTIALS_ENV, resolve_credentials_path
from catos_lite.strategies import ALL_10_SWAPS, CARRY_3_COINS

REPO = Path(__file__).resolve().parents[1]
D = Decimal


class DefaultMultiplierTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))

    def _engine(self, *, data_dir: Path | None = None) -> LitePaperEngine:
        return LitePaperEngine(
            work_dir=self.root / "paper",
            market_store=MarketSeriesStore(data_dir=data_dir or (self.root / "none"), require_portfolio=True),
        )

    def _seed_archive(self) -> Path:
        arch = self.root / "archive"
        end = int(datetime.now(UTC).timestamp()) // 86400 * DAY_MS
        start = end - 390 * DAY_MS
        candles = "open_time_ms,open,high,low,close\n" + "".join(
            f"{ts},100,101,99,100\n" for ts in range(start, end, DAY_MS // 6)
        )
        fees = "funding_time_ms,funding_rate,source\n" + "".join(
            f"{ts},0.0001,test\n" for ts in range(start, end, DAY_MS // 3)
        )
        for sym in [*ALL_10_SWAPS, *(f"{c}-USDT" for c in CARRY_3_COINS)]:
            dest = arch / sym
            dest.mkdir(parents=True, exist_ok=True)
            (dest / "candles_4h.csv").write_text(candles, encoding="utf-8")
            if sym.endswith("-SWAP"):
                (dest / "funding_full.csv").write_text(fees, encoding="utf-8")
        return arch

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
        arch = self._seed_archive()
        eng = self._engine(data_dir=arch)
        eng.apply_config({"directional_multiplier": "2.00"})
        self.assertEqual(self._engine(data_dir=arch).get_config().directional_multiplier, D(2))

    def test_saved_configs_and_running_instances_keep_their_values(self):
        for pid, preset in PRESET_PROFILES.items():
            saved = LitePortfolioConfig.from_dict({"preset_id": pid}).to_dict()
            with self.subTest(preset=pid):
                again = LitePortfolioConfig.from_dict(saved)
                self.assertEqual(again.to_dict(), saved)
                self.assertEqual(again.directional_multiplier, D(preset["directional_multiplier"]))
                # 2026-12-07 之前存的設定沒有這兩個欄位
                old = {k: v for k, v in saved.items() if k not in ("hard_daily_loss_pct", "max_total_short_pct")}
                self.assertEqual(LitePortfolioConfig.from_dict(old).to_dict(), saved)
        store = DemoExecutionStore(self.root / "demo2")
        store.kv_set(INSTANCE_KV, {"core_tsmom_1d": {"strategy_id": "core_tsmom_1d", "state": "running", "alloc_pct": "31", "multiplier": "2.0"}})
        self.assertEqual(load_instances(store, LitePortfolioConfig())["core_tsmom_1d"]["multiplier"], "2.0")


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
