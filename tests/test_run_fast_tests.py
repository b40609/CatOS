"""驗證 tools/run_fast_tests.py 分層完整性（無幽靈排除檔、核心錢路徑與自裝測試必留快測試組）。"""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TOOLS = REPO / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import run_fast_tests as fast_runner


class FastTestTierTests(unittest.TestCase):
    def test_partition_covers_every_test_file_without_dangling_exclusions(self):
        all_files = sorted((REPO / "tests").glob("test_*.py"))
        fast_files, slow_files = fast_runner.resolve_test_files()
        fast_names = {p.name for p in fast_files}
        slow_names = {p.name for p in slow_files}
        self.assertEqual(fast_names & slow_names, set())
        self.assertEqual(fast_names | slow_names, {p.name for p in all_files})
        self.assertEqual(slow_names, set(fast_runner.SLOW_TEST_FILES))

    def test_core_risk_accounting_invariants_and_selfhost_stay_in_fast_tier(self):
        fast_files, _ = fast_runner.resolve_test_files()
        fast_names = {p.name for p in fast_files}
        required_fast = {
            "test_risk.py",
            "test_risk_period_r1.py",
            "test_risk_journal.py",
            "test_risk_supervisor.py",
            "test_kill_switch.py",
            "test_journal.py",
            "test_journal_schema.py",
            "test_execution.py",
            "test_protection.py",
            "test_reconciliation_gate.py",
            "test_account_report.py",
            "test_okx_demo.py",
            "test_prelive_money_invariants.py",
            "test_redteam_fable_prelive_fixes.py",
            "test_portfolio_fix_regressions_866652e6_82b5e6db.py",
            "test_selfhost_doctor.py",
            "test_setup_desktop_shortcut.py",
            "test_portfolio_soak_guard.py",
        }
        self.assertTrue(required_fast.issubset(fast_names), required_fast - fast_names)

    def test_missing_excluded_file_is_rejected_and_list_cli_exits_zero(self):
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "test_only_one.py").write_text("", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                fast_runner.resolve_test_files(Path(td))

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = fast_runner.main(["--list"])
        self.assertEqual(rc, 0)
        self.assertIn("快測試組", buf.getvalue())
        self.assertIn("test_catos_lite_instances.py", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
