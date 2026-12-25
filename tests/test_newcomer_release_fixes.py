"""Regression tests for 2026-12-25 newcomer & release-readiness fixes (Track B).

Covers:
1. Missing real historical market data (synthetic_fallback) blocks OKX Demo portfolio
   /instances/{sid}/preview and /instances/{sid}/start (state never turns running)
   and includes the full fetch_okx_multi_research.py command.
2. Misleading / exaggerated copy removed; D4 checklist reads daily-loss thresholds from config.
3. start.bat preserves the original non-zero exit code after pause on failure.
4. create_lite_app disables /docs, /redoc, and /openapi.json.
5. Research docs contain no personal computer hostnames or absolute local paths.
6. README, docs/selfhost-install.md, and .github/ISSUE_TEMPLATE/bug_report.md cover update & issue reporting.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from catos_lite.api import create_lite_app
from catos_lite.config import PRESET_PROFILES, LitePortfolioConfig
from catos_lite.ledger import MarketSeriesStore
from catos_lite.okx_demo_client import check_market_signal_freshness
from tests.test_catos_lite_cut2 import FakeOkxDemoSender

REPO = Path(__file__).resolve().parents[1]
FETCH_CMD_FRAGMENT = "tools\\fetch_okx_multi_research.py"
FETCH_CMD_FULL = (
    ".venv\\Scripts\\python.exe -B tools\\fetch_okx_multi_research.py "
    "--output-dir data\\okx\\btcdom-research --days 1825 "
    "--spot-ids BTC-USDT DOGE-USDT LINK-USDT --resume"
)


class SyntheticFallbackGateTests(unittest.TestCase):
    def _client(self, root: Path, sender: FakeOkxDemoSender) -> TestClient:
        cred = root / "creds.json"
        cred.write_text(
            json.dumps({"api_key": "K1", "secret": "S1", "passphrase": "P1"}),
            encoding="utf-8",
        )
        app = create_lite_app(
            project_root=REPO,
            data_dir=Path("__nonexistent_dir_for_synth__"),
            work_dir=root / "work",
            dist_dir=root / "no-dist",
            external_kill_switch_path=root / "no-ks.jsonl",
            demo_credentials_path=cred,
            demo_sender=sender,
        )
        return TestClient(app, base_url="http://127.0.0.1:8770")

    def test_preview_blocks_synthetic_fallback_with_fetch_command(self):
        sender = FakeOkxDemoSender(equity_usdt="10000")
        with tempfile.TemporaryDirectory() as td:
            client = self._client(Path(td), sender)
            resp = client.post(
                "/api/portfolio/instances/donchian_ens_9/preview",
                json={"alloc_pct": "30", "multiplier": "1"},
            )
            self.assertEqual(resp.status_code, 200, resp.text)
            body = resp.json()
            self.assertEqual(body.get("data_source"), "synthetic_fallback")
            self.assertTrue(body.get("errors"), f"expected preview errors on synthetic_fallback: {body}")
            joined = " ".join(body["errors"])
            self.assertIn(FETCH_CMD_FULL, joined)
            self.assertEqual(len(sender.requests), 0)

    def test_start_blocks_synthetic_fallback_and_never_sets_running(self):
        sender = FakeOkxDemoSender(equity_usdt="10000")
        with tempfile.TemporaryDirectory() as td:
            client = self._client(Path(td), sender)
            resp = client.post(
                "/api/portfolio/instances/donchian_ens_9/start",
                json={"alloc_pct": "30", "multiplier": "1"},
            )
            self.assertEqual(resp.status_code, 422, resp.text)
            self.assertIn(FETCH_CMD_FULL, resp.json().get("detail", ""))

            listing = client.get("/api/portfolio/instances").json()
            rec = next(i for i in listing["instances"] if i["strategy_id"] == "donchian_ens_9")
            self.assertEqual(rec["state"], "stopped")
            self.assertFalse(rec.get("pending_run"))
            self.assertEqual(len(sender.requests), 0)

    def test_freshness_gate_error_includes_fetch_command(self):
        store = MarketSeriesStore(data_dir=Path("__nonexistent_dir_for_synth__"))
        snap = store.snapshot_at(store.default_paper_start_index())
        ok, msg = check_market_signal_freshness(snap)
        self.assertFalse(ok)
        self.assertIn("synthetic_fallback", msg)
        self.assertIn(FETCH_CMD_FULL, msg)


class LiteAppDocsAndCopyTests(unittest.TestCase):
    def test_create_lite_app_disables_openapi_and_docs(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            app = create_lite_app(
                project_root=REPO,
                data_dir=Path("__nonexistent_dir_for_synth__"),
                work_dir=root / "work",
                dist_dir=root / "no-dist",
                external_kill_switch_path=root / "no-ks.jsonl",
            )
            client = TestClient(app, base_url="http://127.0.0.1:8770")
            for path in ("/docs", "/redoc", "/openapi.json"):
                resp = client.get(path)
                self.assertEqual(resp.status_code, 404, f"{path} should be disabled (got {resp.status_code})")

    def test_demo_48h_checklist_d4_reads_loss_limits_from_config(self):
        from catos_lite.api import build_demo_48h_checklist

        custom_cfg = LitePortfolioConfig(
            disaster_daily_loss_pct=Decimal("10"),
            hard_daily_loss_pct=Decimal("15"),
        )
        items = build_demo_48h_checklist(custom_cfg)
        d4 = next(x for x in items if x["id"] == "D4")
        self.assertNotIn("絕不於急跌底部市價全平", d4["detail"])
        self.assertNotIn("不盲目低點割肉", d4["title"])
        self.assertIn("-10%", d4["detail"])
        self.assertIn("-15%", d4["detail"])

    def test_steady_preset_label_not_exaggerated(self):
        self.assertNotIn("穩健複利", PRESET_PROFILES["steady"]["label"])
        self.assertIn("2.0x", PRESET_PROFILES["steady"]["label"])


class StartBatExitCodeTests(unittest.TestCase):
    def test_start_bat_preserves_nonzero_exit_code_on_failure(self):
        with tempfile.TemporaryDirectory() as td:
            fake_repo = Path(td)
            (fake_repo / "scripts").mkdir()
            shutil.copy2(REPO / "start.bat", fake_repo / "start.bat")
            (fake_repo / "scripts" / "start.ps1").write_text("exit 7\n", encoding="utf-8")

            proc = subprocess.run(
                ["cmd.exe", "/c", str(fake_repo / "start.bat")],
                cwd=str(fake_repo),
                input="\r\n",
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
                check=False,
            )
            self.assertEqual(
                proc.returncode,
                7,
                f"expected start.bat to preserve exit code 7, got {proc.returncode}; stdout={proc.stdout!r} stderr={proc.stderr!r}",
            )


class DocsPrivacyAndGuidesTests(unittest.TestCase):
    def test_research_docs_contain_no_personal_hostname_or_absolute_paths(self):
        pat = re.compile(
            r"(DESKTOP-[A-Z0-9-]+|LAPTOP-[A-Z0-9-]+|[A-Za-z]:[/\\](?:Users|dev)[/\\]|file:///[A-Za-z]:/)",
            re.IGNORECASE,
        )
        targets = (
            list((REPO / "docs" / "research").glob("*.md"))
            + list((REPO / "docs" / "reports").glob("*.md"))
            + [REPO / "docs" / "dcm-research-plan.md"]
        )
        offenders: list[str] = []
        for path in targets:
            text = path.read_text(encoding="utf-8")
            for idx, line in enumerate(text.splitlines(), 1):
                if pat.search(line):
                    offenders.append(f"{path.relative_to(REPO)}:{idx}: {line[:120]}")
        self.assertEqual(offenders, [], "Found personal hostnames or absolute local paths:\n" + "\n".join(offenders))

    def test_readme_install_doc_and_issue_template_cover_update_and_reporting(self):
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        self.assertIn("如何更新", readme)
        self.assertIn("如何回報問題", readme)
        self.assertIn("SECURITY.md", readme)
        self.assertIn(FETCH_CMD_FRAGMENT, readme)
        self.assertNotIn("4.92 年 OKX 真實歷史數據驗證", readme)
        self.assertNotIn("四大實證策略", readme)

        install = (REPO / "docs" / "selfhost-install.md").read_text(encoding="utf-8")
        self.assertIn("如何更新", install)
        self.assertIn("如何回報問題", install)
        self.assertIn("SECURITY.md", install)

        tpl = REPO / ".github" / "ISSUE_TEMPLATE" / "bug_report.md"
        self.assertTrue(tpl.is_file(), "Missing .github/ISSUE_TEMPLATE/bug_report.md")
        tpl_text = tpl.read_text(encoding="utf-8")
        self.assertIn("SECURITY.md", tpl_text)


if __name__ == "__main__":
    unittest.main()
