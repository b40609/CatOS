"""The self-host first-run check: what it reports for a fresh computer, and that it only looks.

Throwaway folders stand in for the repo and the home folder. The port check runs against a
real loopback HTTP server on a free port; the scheduled tasks are answered by a stand-in for
PowerShell. Nothing here touches the real scheduled tasks, port 8770 or any credential file.
"""

import contextlib
import http.server
import io
import itertools
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock
import warnings

from catos import intel_radar, okx_demo
from catos_lite import okx_demo_broker, portfolio_daemon, portfolio_runtime

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))
import demo_bot_autostart
import demo_bot_notify
import portfolio_soak_guard
import selfhost_doctor as doctor

SECRET = "do-not-read-0123456789abcdef"


def _touch(path, data=b"x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _tree(root):
    return sorted(str(p.relative_to(root)) + (":" + str(p.stat().st_size) if p.is_file() else "/")
                  for p in root.rglob("*"))


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo, self.home = self.tmp / "repo", self.tmp / "home"
        self.repo.mkdir()
        self.home.mkdir()

    def probe(self, **fields):
        base = {"repo": self.repo, "home": self.home, "platform": "win32", "python_version": (3, 12, 1),
                "environ": {}, "which": lambda name: None, "utc_offset": timedelta(hours=8)}
        return doctor.Probe(**{**base, **fields})

    def ready_repo(self):
        _touch(self.repo / ".venv" / "Scripts" / "python.exe")
        _touch(self.repo / ".venv" / ".catos-requirements")
        _touch(self.repo / "frontend" / "cat-os-vite" / "dist" / "index.html")
        _touch(self.repo / "catos" / "strategy_registry.py", b"import os\n")
        for name in doctor.MARKET_DIRS:
            folder = self.repo / "data" / "okx" / "btcdom-research" / name
            _touch(folder / "candles_4h.csv", b"open_time_ms\n" + b"0\n" * (doctor.MIN_DAYS * doctor.BARS_PER_DAY))
            if name.endswith("-SWAP"):
                _touch(folder / "funding_full.csv", b"funding_time_ms,funding_rate\n0,0\n")


class EnvironmentChecks(_Base):
    def test_only_windows_is_supported(self):
        self.assertEqual(doctor.check_platform(self.probe()).status, doctor.OK)
        other = doctor.check_platform(self.probe(platform="linux"))
        self.assertEqual(other.status, doctor.FAIL)
        self.assertIn("account_lock", other.fix)

    def test_python_must_be_3_11_or_newer(self):
        self.assertEqual(doctor.check_python(self.probe(python_version=(3, 11, 0))).status, doctor.OK)
        self.assertEqual(doctor.check_python(self.probe(python_version=(3, 10, 14))).status, doctor.FAIL)

    def test_virtual_environment_missing_then_half_installed_then_ready(self):
        missing = doctor.check_venv(self.probe())
        self.assertEqual((missing.status, "還沒有 .venv" in missing.detail), (doctor.WARN, True))
        _touch(self.repo / ".venv" / "Scripts" / "python.exe")
        half = doctor.check_venv(self.probe())
        self.assertEqual((half.status, "還沒裝完" in half.detail), (doctor.WARN, True))
        _touch(self.repo / ".venv" / ".catos-requirements")
        self.assertEqual(doctor.check_venv(self.probe()).status, doctor.OK)

    def test_unbuilt_interface_fails_only_without_node(self):
        self.assertEqual(doctor.check_frontend(self.probe()).status, doctor.FAIL)
        with_npm = self.probe(which=lambda name: "C:/node/npm.cmd" if name == "npm.cmd" else None)
        self.assertEqual(doctor.check_frontend(with_npm).status, doctor.WARN)
        _touch(self.repo / "frontend" / "cat-os-vite" / "dist" / "index.html")
        self.assertEqual(doctor.check_frontend(self.probe()).status, doctor.OK)

    def test_crlf_checkout_is_a_failure_because_strategy_hashes_break(self):
        sample = _touch(self.repo / "catos" / "strategy_registry.py", b"import os\nimport sys\n")
        self.assertEqual(doctor.check_line_endings(self.probe()).status, doctor.OK)
        sample.write_bytes(b"import os\r\nimport sys\r\n")
        broken = doctor.check_line_endings(self.probe())
        self.assertEqual(broken.status, doctor.FAIL)
        self.assertIn("artifact_hash_mismatch", broken.detail)
        sample.unlink()
        self.assertEqual(doctor.check_line_endings(self.probe()).status, doctor.WARN)

    def test_timezone_other_than_taipei_is_a_notice_not_a_failure(self):
        self.assertEqual(doctor.check_timezone(self.probe()).status, doctor.OK)
        away = doctor.check_timezone(self.probe(utc_offset=timedelta(hours=-5)))
        self.assertEqual(away.status, doctor.WARN)
        self.assertIn("UTC-5", away.detail)


class MarketData(_Base):
    def test_fresh_clone_has_no_portfolio_history_and_is_told_how_to_fetch_it(self):
        check = doctor.check_market_data(self.probe())
        self.assertEqual(check.status, doctor.WARN)
        self.assertIn(f"{len(doctor.MARKET_DIRS)}/{len(doctor.MARKET_DIRS)} 個標的不完整", check.detail)
        self.assertIn("合成樣本", check.detail)
        self.assertIn("OKX 模擬盤的組合調倉會被擋下", check.detail)
        self.assertIn("fetch_okx_multi_research.py", check.fix)

    def test_one_missing_symbol_is_named(self):
        self.ready_repo()
        (self.repo / "data" / "okx" / "btcdom-research" / "TRX-USDT-SWAP" / "candles_4h.csv").unlink()
        check = doctor.check_market_data(self.probe())
        self.assertEqual(check.status, doctor.WARN)
        self.assertIn("TRX-USDT-SWAP 沒有 K 線", check.detail)

    def test_empty_short_or_fundingless_files_do_not_pass(self):
        self.ready_repo()
        root = self.repo / "data" / "okx" / "btcdom-research"
        (root / "ETH-USDT-SWAP" / "candles_4h.csv").write_bytes(b"")
        (root / "SOL-USDT-SWAP" / "candles_4h.csv").write_bytes(
            b"open_time_ms\n" + b"0\n" * (doctor.MIN_DAYS * doctor.BARS_PER_DAY - 1))
        (root / "XRP-USDT-SWAP" / "funding_full.csv").unlink()
        (root / "ADA-USDT-SWAP" / "funding_full.csv").write_bytes(b"funding_time_ms,funding_rate\n")
        (root / "DOGE-USDT" / "candles_4h.csv").write_bytes(b"open_time_ms\n")
        check = doctor.check_market_data(self.probe())
        self.assertEqual(check.status, doctor.WARN)
        self.assertIn("5/13 個標的不完整", check.detail)
        self.assertIn("ETH-USDT-SWAP 的 K 線只有 0 列", check.detail)
        self.assertIn(f"SOL-USDT-SWAP 的 K 線只有 {doctor.MIN_DAYS * doctor.BARS_PER_DAY - 1} 列", check.detail)
        self.assertIn("XRP-USDT-SWAP 沒有資金費", check.detail)
        self.assertIn("ADA-USDT-SWAP 沒有資金費", check.detail)

    def test_last_row_without_a_line_break_is_counted(self):
        self.ready_repo()
        candles = self.repo / "data" / "okx" / "btcdom-research" / "BTC-USDT-SWAP" / "candles_4h.csv"
        candles.write_bytes(candles.read_bytes().rstrip(b"\n"))
        self.assertEqual(doctor.check_market_data(self.probe()).status, doctor.OK)
        candles.write_bytes(b"open_time_ms\n" + b"0\n" * (doctor.MIN_DAYS * doctor.BARS_PER_DAY - 2) + b"0")
        self.assertEqual(doctor.check_market_data(self.probe()).status, doctor.WARN)

    def test_thresholds_are_the_ones_the_portfolio_loader_uses(self):
        ledger = (REPO / "catos_lite" / "ledger.py").read_text(encoding="utf-8")
        self.assertIn(f"len(self.common_days) >= {doctor.MIN_DAYS}", ledger)
        self.assertIn(f"if len(pts) < {doctor.BARS_PER_DAY}:", ledger)
        self.assertIn('"funding_full.csv"', ledger)
        self.assertIn('if src == "synthetic_fallback"',
                      (REPO / "catos_lite" / "okx_demo_broker.py").read_text(encoding="utf-8"))

    def test_complete_archive_passes_and_the_override_folder_is_honoured(self):
        self.ready_repo()
        self.assertEqual(doctor.check_market_data(self.probe()).status, doctor.OK)
        elsewhere = self.tmp / "empty"
        elsewhere.mkdir()
        moved = doctor.check_market_data(self.probe(environ={"CATOS_LITE_DATA_DIR": str(elsewhere)}))
        self.assertEqual(moved.status, doctor.WARN)

    def test_fetch_command_names_a_tool_and_flags_that_exist(self):
        source = (REPO / "tools" / "fetch_okx_multi_research.py").read_text(encoding="utf-8")
        for flag in ("--output-dir", "--days", "--spot-ids", "--resume"):
            self.assertIn(flag, doctor.FETCH_COMMAND)
            self.assertIn(f'"{flag}"', source)
        for name in doctor.MARKET_DIRS:
            if not name.endswith("-SWAP"):
                self.assertIn(name, doctor.FETCH_COMMAND)  # spot legs are not fetched unless named
            else:
                self.assertIn(f'"{name}"', source)  # the ten swaps are the tool's default


class Credentials(_Base):
    def test_no_key_file_is_information_not_a_problem(self):
        check = doctor.check_credentials(self.probe())
        self.assertEqual(check.status, doctor.INFO)
        self.assertIn("Paper", check.detail)

    def test_plaintext_file_on_the_desktop_alone_is_a_warning(self):
        _touch(self.home / "Desktop" / "OKX_API.txt", SECRET.encode())
        check = doctor.check_credentials(self.probe())
        self.assertEqual(check.status, doctor.WARN)
        self.assertIn("桌面", check.detail)

    def test_key_file_under_dot_catos_passes(self):
        _touch(self.home / ".catos" / "okx-demo.json", SECRET.encode())
        _touch(self.home / "Desktop" / "OKX_API.txt", SECRET.encode())
        check = doctor.check_credentials(self.probe())
        self.assertEqual(check.status, doctor.OK)
        self.assertNotIn("桌面", check.detail)

    def test_portfolio_key_alone_leaves_the_single_bot_reading_the_desktop_file(self):
        _touch(self.home / ".catos" / "okx-demo-portfolio.json", SECRET.encode())
        _touch(self.home / "Desktop" / "OKX_API.txt", SECRET.encode())
        check = doctor.check_credentials(self.probe())
        self.assertEqual(check.status, doctor.WARN)
        self.assertIn("單幣 Bot：桌面的 OKX_API.txt", check.detail)
        self.assertIn("四大策略組合：~/.catos/okx-demo-portfolio.json", check.detail)

    def test_environment_variable_naming_a_missing_file_is_a_warning_even_with_other_keys_present(self):
        for name in ("okx-demo.json", "okx-demo-portfolio.json"):
            _touch(self.home / ".catos" / name, SECRET.encode())
        gone = str(self.tmp / "vault" / "gone.json")
        for variable in (doctor.SINGLE_KEY_ENV, doctor.PORTFOLIO_KEY_ENV):
            check = doctor.check_credentials(self.probe(environ={variable: gone}))
            self.assertEqual(check.status, doctor.WARN, variable)
            self.assertIn(f"環境變數 {variable} 指到的檔案不存在", check.detail)
            self.assertNotIn("gone.json", check.detail + check.fix)

    def test_environment_override_counts_and_its_value_is_not_printed(self):
        key = _touch(self.tmp / "vault" / "my-keys.json", SECRET.encode())
        check = doctor.check_credentials(self.probe(environ={"CATOS_OKX_DEMO_CREDENTIALS": str(key)}))
        self.assertEqual(check.status, doctor.OK)
        self.assertNotIn("my-keys.json", check.detail + check.fix)

    def test_folder_where_a_key_file_should_be_is_a_warning(self):
        """Both engines pick a folder that sits at the path and then fail to read it; nothing falls back."""
        vault = self.tmp / "vault"
        vault.mkdir()
        _touch(self.home / ".catos" / "okx-demo-portfolio.json", SECRET.encode())
        for variable in (doctor.SINGLE_KEY_ENV, doctor.PORTFOLIO_KEY_ENV):
            check = doctor.check_credentials(self.probe(environ={variable: str(vault)}))
            self.assertEqual(check.status, doctor.WARN, variable)
            self.assertIn(f"環境變數 {variable} 指到的檔案是資料夾", check.detail)
            self.assertNotIn("vault", check.detail + check.fix)
        (self.home / ".catos" / "okx-demo.json").mkdir()
        default = doctor.check_credentials(self.probe())
        self.assertEqual(default.status, doctor.WARN)
        self.assertIn("~/.catos/okx-demo.json是資料夾", default.detail)
        with mock.patch.object(Path, "home", lambda: self.home), mock.patch.dict("os.environ"):
            os.environ.pop(doctor.SINGLE_KEY_ENV, None)
            self.assertEqual(okx_demo.credentials_path(), self.home / ".catos" / "okx-demo.json")

    def test_chosen_file_equals_what_the_two_engines_resolve_on_every_layout(self):
        """Every mix of the four files and the two variables, against the functions that load the keys."""
        self.assertEqual((doctor.SINGLE_KEY_ENV, doctor.PORTFOLIO_KEY_ENV),
                         (okx_demo.CREDENTIALS_ENV, okx_demo_broker.PORTFOLIO_CREDENTIALS_ENV))
        files = [self.home / ".catos" / "okx-demo-portfolio.json", self.home / ".catos" / "okx-demo-portfolio.txt",
                 self.home / ".catos" / "okx-demo.json", self.home / "Desktop" / "OKX_API.txt"]
        there, gone = _touch(self.tmp / "vault" / "there.json"), self.tmp / "vault" / "gone.json"
        compared = 0
        for present in itertools.product((False, True), repeat=len(files)):
            for path, wanted in zip(files, present, strict=True):
                if wanted:
                    _touch(path)
                else:
                    path.unlink(missing_ok=True)
            for single_env, portfolio_env in itertools.product((None, there, gone), repeat=2):
                environ = {name: str(value) for name, value in ((doctor.SINGLE_KEY_ENV, single_env),
                                                                (doctor.PORTFOLIO_KEY_ENV, portfolio_env)) if value}
                plan = doctor.credential_plan(self.probe(environ=environ))
                with mock.patch.dict("os.environ", environ), mock.patch.object(Path, "home", lambda: self.home), \
                        warnings.catch_warnings():
                    warnings.simplefilter("ignore", UserWarning)
                    for name in (doctor.SINGLE_KEY_ENV, doctor.PORTFOLIO_KEY_ENV, doctor.DISABLE_DESKTOP_KEY_FALLBACK_ENV):
                        if name not in environ:
                            os.environ.pop(name, None)
                    expected = {"single": okx_demo.credentials_path(),
                                "portfolio": okx_demo_broker.resolve_credentials_path()}
                self.assertEqual({key: source.path for key, source in plan.items()}, expected, (present, environ))
                compared += 1
        self.assertEqual(compared, 16 * 9)

    def test_disable_desktop_key_fallback_matches_both_engines_on_every_layout_without_opening_files(self):
        files = [self.home / ".catos" / "okx-demo-portfolio.json", self.home / ".catos" / "okx-demo-portfolio.txt",
                 self.home / ".catos" / "okx-demo.json", self.home / "Desktop" / "OKX_API.txt"]
        there, gone = _touch(self.tmp / "vault" / "there.json", SECRET.encode()), self.tmp / "vault" / "gone.json"
        guarded = {str(p.resolve()).lower() for p in (*files, there, gone)}
        opened = []
        real_open, real_io_open = Path.open, io.open

        def path_open(this, *args, **kwargs):
            if str(Path(this).resolve()).lower() in guarded:
                opened.append(str(this))
            return real_open(this, *args, **kwargs)

        def io_open(file, *args, **kwargs):
            if isinstance(file, (str, Path)) and str(Path(file).resolve()).lower() in guarded:
                opened.append(str(file))
            return real_io_open(file, *args, **kwargs)

        compared = 0
        with mock.patch.object(Path, "open", path_open), mock.patch("builtins.open", io_open), \
                mock.patch("io.open", io_open), warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            for disable_val in ("1", "true", "0"):
                for present in itertools.product((False, True), repeat=len(files)):
                    for path, wanted in zip(files, present, strict=True):
                        if wanted:
                            if not path.exists():
                                path.parent.mkdir(parents=True, exist_ok=True)
                                with real_io_open(path, "wb") as fh:
                                    fh.write(SECRET.encode())
                        else:
                            path.unlink(missing_ok=True)
                    for single_env, portfolio_env in itertools.product((None, there, gone), repeat=2):
                        environ = {doctor.DISABLE_DESKTOP_KEY_FALLBACK_ENV: disable_val}
                        for name, value in ((doctor.SINGLE_KEY_ENV, single_env),
                                            (doctor.PORTFOLIO_KEY_ENV, portfolio_env)):
                            if value:
                                environ[name] = str(value)
                        plan = doctor.credential_plan(self.probe(environ=environ))
                        with mock.patch.dict("os.environ", environ), mock.patch.object(Path, "home", lambda: self.home):
                            for name in (doctor.SINGLE_KEY_ENV, doctor.PORTFOLIO_KEY_ENV):
                                if name not in environ:
                                    os.environ.pop(name, None)
                            expected = {"single": okx_demo.credentials_path(),
                                        "portfolio": okx_demo_broker.resolve_credentials_path()}
                        self.assertEqual({k: s.path for k, s in plan.items()}, expected, (disable_val, present, environ))
                        compared += 1
            # 當組合已有 ~/.catos/okx-demo-portfolio.json 且設了 CATOS_DISABLE_DESKTOP_KEY_FALLBACK=1 時，單幣不再讀桌面檔，自檢轉為 OK
            for p in files:
                p.unlink(missing_ok=True)
            for p in (self.home / ".catos" / "okx-demo-portfolio.json", self.home / "Desktop" / "OKX_API.txt"):
                p.parent.mkdir(parents=True, exist_ok=True)
                with real_io_open(p, "wb") as fh:
                    fh.write(SECRET.encode())
            strict_check = doctor.check_credentials(
                self.probe(environ={doctor.DISABLE_DESKTOP_KEY_FALLBACK_ENV: "1"})
            )
            self.assertEqual(strict_check.status, doctor.OK)
            self.assertIn("單幣 Bot：沒有金鑰檔", strict_check.detail)
            self.assertNotIn("桌面", strict_check.detail)
        self.assertEqual(compared, 3 * 16 * 9)
        self.assertEqual(opened, [])

    def test_credential_files_are_never_opened(self):
        self.ready_repo()
        paths = [_touch(source.path, SECRET.encode()) for source in doctor.credential_sources(self.probe())]
        _touch(self.home / ".catos" / "owner-alert.json", SECRET.encode())
        guarded = {str(path.resolve()).lower() for path in paths}
        guarded.add(str((self.home / ".catos" / "owner-alert.json").resolve()).lower())
        opened = []
        real_open, real_io_open = Path.open, io.open

        def path_open(this, *args, **kwargs):
            if str(Path(this).resolve()).lower() in guarded:
                opened.append(str(this))
            return real_open(this, *args, **kwargs)

        def io_open(file, *args, **kwargs):
            if isinstance(file, (str, Path)) and str(Path(file).resolve()).lower() in guarded:
                opened.append(str(file))
            return real_io_open(file, *args, **kwargs)

        out = io.StringIO()
        with mock.patch.object(Path, "open", path_open), mock.patch("builtins.open", io_open), \
                mock.patch("io.open", io_open), contextlib.redirect_stdout(out):
            code = doctor.main(["--json"], probe=self.probe())
        self.assertEqual(opened, [])
        self.assertEqual(code, 0)
        self.assertNotIn(SECRET, out.getvalue())
        # the guard itself works: opening one of the files is noticed
        with mock.patch.object(Path, "open", path_open), paths[0].open("rb"):
            pass
        self.assertEqual(len(opened), 1)


class Alerts(_Base):
    def test_without_omnikeep_only_this_computer_is_notified(self):
        check = doctor.check_alerts(self.probe())
        self.assertEqual(check.status, doctor.INFO)
        self.assertIn("Windows 通知", check.detail)

    def test_config_file_or_override_counts_as_configured(self):
        _touch(self.home / ".catos" / "owner-alert.json", b"{}")
        self.assertEqual(doctor.check_alerts(self.probe()).status, doctor.OK)
        elsewhere = self.probe(environ={"CATOS_OWNER_ALERT": str(self.tmp / "nope.json")})
        self.assertEqual(doctor.check_alerts(elsewhere).status, doctor.INFO)

    def test_config_location_matches_the_notifier(self):
        with mock.patch.dict("os.environ", {}, clear=False) as env, mock.patch.object(Path, "home", lambda: self.home):
            env.pop("CATOS_OWNER_ALERT", None)
            self.assertEqual(demo_bot_notify.config_path(), self.home / ".catos" / "owner-alert.json")


class ScheduledTasks(_Base):
    def task(self, name, folder, **fields):
        return {"name": name, "state": "Ready", "logon": "S4U",
                "actions": [{"execute": str(Path(folder) / ".venv" / "Scripts" / "pythonw.exe"),
                             "arguments": "tools/portfolio_soak_guard.py", "workdir": str(folder)}], **fields}

    def test_task_names_match_the_tools_that_register_them(self):
        for name in (portfolio_soak_guard.TASK_NAME, intel_radar.TASK_NAME, portfolio_daemon.TASK_NAME,
                     demo_bot_autostart.RUN_TASK):
            self.assertIn(name, doctor.TASKS)
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        for name in ("CatOS-DemoBot-Guardian-5m", "CatOS-DemoBot-Autostart-5m", "CatOS-DemoBot-Run"):
            self.assertIn(name, readme)
            self.assertIn(name, doctor.TASKS)

    def test_not_asked_when_offline_or_not_windows(self):
        self.assertEqual(doctor.check_tasks(self.probe())[0].detail, "未查詢")
        asked = []
        doctor.check_tasks(self.probe(platform="linux", list_tasks=lambda: asked.append(1) or []))
        self.assertEqual(asked, [])

    def test_no_catos_task_registered_is_information(self):
        checks = doctor.check_tasks(self.probe(list_tasks=lambda: [{"name": "CatOS-Something-Else"}]))
        self.assertEqual([check.status for check in checks], [doctor.INFO])
        self.assertIn("沒有註冊任何 CatOS 排程", checks[0].detail)

    def test_scheduler_that_cannot_answer_is_a_warning(self):
        self.assertEqual(doctor.check_tasks(self.probe(list_tasks=lambda: None))[0].status, doctor.WARN)

    def test_task_pointing_at_this_folder_passes_whatever_the_case_or_slash(self):
        row = self.task("CatOS-Portfolio-SoakGuard-10m", str(self.repo).upper().replace("\\", "/"))
        checks = doctor.check_tasks(self.probe(list_tasks=lambda: [row]))
        self.assertEqual([(check.title, check.status) for check in checks],
                         [("CatOS-Portfolio-SoakGuard-10m", doctor.OK)])
        self.assertIn("S4U／Ready", checks[0].detail)

    def test_task_pointing_at_another_checkout_is_flagged_with_the_reinstall_command(self):
        rows = [self.task("CatOS-Portfolio-SoakGuard-10m", "C:/somewhere/else/CatOS"),
                self.task("CatOS-IntelRadar-Scan-5m", self.repo)]
        checks = {check.title: check for check in doctor.check_tasks(self.probe(list_tasks=lambda: rows))}
        self.assertEqual(checks["CatOS-Portfolio-SoakGuard-10m"].status, doctor.WARN)
        self.assertIn("--install-task", checks["CatOS-Portfolio-SoakGuard-10m"].fix)
        self.assertEqual(checks["CatOS-IntelRadar-Scan-5m"].status, doctor.OK)

    def test_sibling_folder_sharing_the_prefix_is_another_checkout(self):
        for sibling in (f"{self.repo}-old", f"{self.repo}2", f"{self.repo}.bak"):
            row = self.task("CatOS-Portfolio-SoakGuard-10m", sibling)
            check = doctor.check_tasks(self.probe(list_tasks=lambda row=row: [row]))[0]
            self.assertEqual(check.status, doctor.WARN, sibling)
            self.assertIn("指向別的資料夾", check.detail)
        for sibling in (f"{self.repo} - 複製", f"{self.repo} - Copy", f"{self.repo} 備份", f"{self.repo} (2)"):
            row = self.task("CatOS-Portfolio-SoakGuard-10m", sibling)
            check = doctor.check_tasks(self.probe(list_tasks=lambda row=row: [row]))[0]
            self.assertEqual(check.status, doctor.WARN, sibling)
        spaced = self.tmp / "My CatOS"
        for sibling in (f"{spaced} 2", f"{spaced} - Copy"):
            row = self.task("CatOS-Portfolio-SoakGuard-10m", sibling)
            check = doctor.check_tasks(self.probe(repo=spaced, list_tasks=lambda row=row: [row]))[0]
            self.assertEqual(check.status, doctor.WARN, sibling)
        own = self.task("CatOS-Portfolio-SoakGuard-10m", spaced)
        self.assertEqual(doctor.check_tasks(self.probe(repo=spaced, list_tasks=lambda: [own]))[0].status, doctor.OK)
        quoted = {"name": "CatOS-DemoBot-Run", "state": "Ready", "logon": "Interactive", "actions": [
            {"execute": "cmd.exe", "arguments": f'/c "{self.repo}\\run.bat"', "workdir": ""}]}
        self.assertEqual(doctor.check_tasks(self.probe(list_tasks=lambda: [quoted]))[0].status, doctor.OK)

    def test_fields_that_disagree_do_not_count_as_this_folder(self):
        other = f"{self.repo}-old"
        cases = {
            "interpreter from another checkout": {"execute": f"{other}\\.venv\\Scripts\\pythonw.exe",
                                                  "arguments": "-B tools\\x.py", "workdir": str(self.repo)},
            "working directory elsewhere": {"execute": f"{self.repo}\\.venv\\Scripts\\pythonw.exe",
                                            "arguments": "-B tools\\x.py", "workdir": other},
            "nothing names a folder": {"execute": "pythonw.exe", "arguments": "-B tools\\x.py", "workdir": ""},
            "unquoted sibling in the arguments": {"execute": "cmd.exe", "arguments": f"/c {other}\\run.bat",
                                                  "workdir": ""},
        }
        for label, action in cases.items():
            row = {"name": "CatOS-DemoBot-Run", "state": "Ready", "logon": "S4U", "actions": [action]}
            check = doctor.check_tasks(self.probe(list_tasks=lambda row=row: [row]))[0]
            self.assertEqual(check.status, doctor.WARN, label)
        here = {"execute": f"{self.repo}\\.venv\\Scripts\\pythonw.exe", "arguments": "", "workdir": str(self.repo)}
        both = {"name": "CatOS-DemoBot-Run", "state": "Ready", "logon": "S4U",
                "actions": [here, cases["working directory elsewhere"]]}
        self.assertEqual(doctor.check_tasks(self.probe(list_tasks=lambda: [both]))[0].status, doctor.WARN)
        bare = {"name": "CatOS-DemoBot-Run", "state": "Ready", "logon": "S4U", "actions": [
            {"execute": "cmd.exe", "arguments": f"/c {self.repo}\\run.bat", "workdir": ""}]}
        self.assertEqual(doctor.check_tasks(self.probe(list_tasks=lambda: [bare]))[0].status, doctor.OK)
        empty = {"name": "CatOS-DemoBot-Run", "state": "Ready", "logon": "S4U", "actions": []}
        self.assertEqual(doctor.check_tasks(self.probe(list_tasks=lambda: [empty]))[0].status, doctor.WARN)
        for workdir, status in ((f"{self.repo.parent}\\other\\..\\{self.repo.name}", doctor.OK),
                                (f"{self.repo}\\..\\elsewhere", doctor.WARN)):  # ".." is resolved before comparing
            dotted = {"name": "CatOS-DemoBot-Run", "state": "Ready", "logon": "S4U", "actions": [
                {"execute": "cmd.exe", "arguments": "/c run.bat", "workdir": workdir}]}
            probe = self.probe(list_tasks=lambda dotted=dotted: [dotted])
            self.assertEqual(doctor.check_tasks(probe)[0].status, status, workdir)
        system = {"name": "CatOS-DemoBot-Run", "state": "Ready", "logon": "S4U", "actions": [
            {"execute": "C:\\Windows\\System32\\cmd.exe", "arguments": f"/c '{self.repo}\\run.bat'", "workdir": ""}]}
        self.assertEqual(doctor.check_tasks(self.probe(list_tasks=lambda: [system]))[0].status, doctor.OK)

    def test_disabled_task_is_a_warning_because_it_will_not_run(self):
        row = self.task("CatOS-IntelRadar-Scan-5m", self.repo, state="Disabled")
        check = doctor.check_tasks(self.probe(list_tasks=lambda: [row]))[0]
        self.assertEqual(check.status, doctor.WARN)
        self.assertIn("已停用", check.detail)

    def test_daemon_task_needs_the_web_process_in_external_scheduler_mode(self):
        self.assertEqual((doctor.DAEMON_TASK, doctor.SCHEDULER_MODE_ENV),
                         (portfolio_daemon.TASK_NAME, portfolio_runtime.SCHEDULER_MODE_ENV))
        row = self.task(doctor.DAEMON_TASK, self.repo)
        clash = doctor.check_tasks(self.probe(list_tasks=lambda: [row]))[0]
        self.assertEqual(clash.status, doctor.WARN)
        self.assertIn("結束碼 3", clash.detail)
        self.assertEqual(portfolio_daemon.EXIT_LOCK_BUSY, 3)
        external = self.probe(list_tasks=lambda: [row], environ={doctor.SCHEDULER_MODE_ENV: "external"})
        self.assertEqual(doctor.check_tasks(external)[0].status, doctor.OK)

    def test_single_action_collapsed_to_an_object_by_powershell_is_read(self):
        row = self.task("CatOS-DemoBot-Run", self.repo)
        row["actions"] = row["actions"][0]
        self.assertEqual(doctor.check_tasks(self.probe(list_tasks=lambda: [row]))[0].status, doctor.OK)

    def test_each_install_command_is_accepted_by_the_tool_it_names(self):
        """Run every command with ``--help`` added: the tool must parse it, and nothing gets registered."""
        prefix = ".venv\\Scripts\\python.exe "
        commands = {name: text for name, text in doctor.TASKS.items() if text.startswith(prefix)}
        self.assertEqual(set(commands), {portfolio_soak_guard.TASK_NAME, intel_radar.TASK_NAME,
                                         portfolio_daemon.TASK_NAME})
        targets = {portfolio_soak_guard.TASK_NAME: ["tools\\portfolio_soak_guard.py"],
                   intel_radar.TASK_NAME: ["-m", intel_radar.__name__],
                   portfolio_daemon.TASK_NAME: ["-m", portfolio_daemon.__name__]}
        for name, text in commands.items():
            argv = text[len(prefix):].split()
            target, rest = argv[:len(targets[name])], argv[len(targets[name]):]
            self.assertEqual(target, targets[name], name)
            usage = subprocess.run([sys.executable, "-B", *target, "--help"], cwd=REPO, capture_output=True,
                                   text=True, encoding="utf-8", errors="replace", timeout=120, check=False)
            self.assertEqual(usage.returncode, 0, usage.stderr)
            self.assertEqual(len(rest), 1, text)
            self.assertIn(rest[0], usage.stdout, name)  # the flag or subcommand the tool itself lists
            if not rest[0].startswith("-"):
                sub = subprocess.run([sys.executable, "-B", *target, rest[0], "--help"], cwd=REPO,
                                     capture_output=True, text=True, encoding="utf-8", errors="replace",
                                     timeout=120, check=False)
                self.assertEqual(sub.returncode, 0, sub.stderr)
        for name, text in doctor.TASKS.items():
            if name not in commands:
                self.assertIn("README", text)


class PowerShellQuery(unittest.TestCase):
    def answer(self, stdout="", returncode=0):
        calls = []

        def run(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(command, returncode, stdout=stdout, stderr="")
        return run, calls

    def test_query_only_reads(self):
        run, calls = self.answer("[]")
        doctor.list_tasks_powershell(run)
        script = calls[0][-1]
        self.assertIn("Get-ScheduledTask", script)
        for verb in ("Register-", "Unregister-", "Set-ScheduledTask", "Start-ScheduledTask", "Stop-ScheduledTask",
                     "Enable-", "Disable-", "schtasks", "Remove-"):
            self.assertNotIn(verb, script)

    def test_answers_are_parsed(self):
        self.assertEqual(doctor.list_tasks_powershell(self.answer("")[0]), [])
        self.assertEqual(doctor.list_tasks_powershell(self.answer('{"name": "a"}')[0]), [{"name": "a"}])
        self.assertEqual(doctor.list_tasks_powershell(self.answer('[{"name": "a"}, {"name": "b"}]')[0]),
                         [{"name": "a"}, {"name": "b"}])

    def test_failures_answer_none(self):
        self.assertIsNone(doctor.list_tasks_powershell(self.answer("[]", returncode=1)[0]))
        self.assertIsNone(doctor.list_tasks_powershell(self.answer("not json")[0]))

        def missing(command, **kwargs):
            raise FileNotFoundError("powershell.exe")
        self.assertIsNone(doctor.list_tasks_powershell(missing))


class _Handler(http.server.BaseHTTPRequestHandler):
    body, content_type = b"{}", "application/json"

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", self.content_type)
        self.send_header("Content-Length", str(len(self.body)))
        self.end_headers()
        self.wfile.write(self.body)

    def log_message(self, *args):
        pass


class Port(_Base):
    def serve(self, body, content_type="application/json"):
        handler = type("Handler", (_Handler,), {"body": body, "content_type": content_type})
        server = http.server.HTTPServer(("127.0.0.1", 0), handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}/api/research/version"

    def test_real_http_catos_answer_other_program_and_closed_port(self):
        url = self.serve(json.dumps({"workspace": str(self.repo), "build_id": "x"}).encode())
        self.assertEqual(doctor.fetch_version(url), ("json", {"workspace": str(self.repo), "build_id": "x"}))
        self.assertEqual(doctor.fetch_version(self.serve(b"<html>hi</html>", "text/html")), ("other", None))
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            closed = free.getsockname()[1]
        self.assertEqual(doctor.fetch_version(f"http://127.0.0.1:{closed}/api/research/version"), ("closed", None))

    def test_loopback_probe_ignores_a_configured_proxy(self):
        url = self.serve(json.dumps({"workspace": "w"}).encode())
        with mock.patch.dict("os.environ", {"HTTP_PROXY": "http://127.0.0.1:9", "http_proxy": "http://127.0.0.1:9",
                                            "NO_PROXY": "", "no_proxy": ""}):
            self.assertEqual(doctor.fetch_version(url), ("json", {"workspace": "w"}))

    def test_port_verdicts(self):
        def verdict(answer):
            return doctor.check_port(self.probe(fetch_version=lambda url: answer))
        self.assertEqual(verdict(("closed", None)).status, doctor.OK)
        mine = verdict(("json", {"workspace": str(self.repo).upper()}))
        self.assertEqual((mine.status, mine.detail), (doctor.OK, "CatOS 已經從這個資料夾啟動"))
        theirs = verdict(("json", {"workspace": "C:/dev/CatOS"}))
        self.assertEqual(theirs.status, doctor.WARN)
        self.assertIn("C:/dev/CatOS", theirs.detail)
        self.assertEqual(verdict(("other", None)).status, doctor.WARN)
        self.assertEqual(verdict(("json", {"no": "workspace"})).status, doctor.WARN)

    def test_asks_the_version_endpoint_of_port_8770_only(self):
        asked = []
        doctor.check_port(self.probe(fetch_version=lambda url: asked.append(url) or ("closed", None)))
        self.assertEqual(asked, ["http://127.0.0.1:8770/api/research/version"])


class WholeRun(_Base):
    def run_main(self, argv, probe):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = doctor.main(argv, probe=probe)
        return code, out.getvalue()

    def test_fresh_clone_without_node_exits_2_and_says_what_to_install(self):
        _touch(self.repo / "catos" / "strategy_registry.py", b"import os\n")
        code, text = self.run_main([], self.probe())
        self.assertEqual(code, 2)
        self.assertIn("[失敗] 介面", text)
        self.assertIn("nodejs.org", text)
        self.assertIn("先處理「失敗」的項目再啟動", text)

    def test_ready_computer_exits_0(self):
        self.ready_repo()
        code, text = self.run_main([], self.probe(list_tasks=list, fetch_version=lambda url: ("closed", None)))
        self.assertEqual(code, 0)
        self.assertIn("0 項失敗", text)
        self.assertNotIn("[失敗]", text)

    def test_json_output_lists_every_check(self):
        self.ready_repo()
        code, text = self.run_main(["--json"], self.probe())
        rows = json.loads(text)
        self.assertEqual(code, 0)
        self.assertEqual([row["id"] for row in rows],
                         ["platform", "python", "venv", "frontend", "line_endings", "market_data", "credentials",
                          "alerts", "tasks", "port", "timezone"])
        self.assertTrue(all(set(row) == {"id", "status", "title", "detail", "fix"} for row in rows))

    def test_nothing_is_written_anywhere(self):
        self.ready_repo()
        _touch(self.home / ".catos" / "okx-demo.json", SECRET.encode())
        before = _tree(self.tmp)
        self.run_main([], self.probe(list_tasks=list, fetch_version=lambda url: ("closed", None)))
        self.run_main(["--json"], self.probe())
        self.assertEqual(_tree(self.tmp), before)

    def test_offline_run_against_the_real_checkout_does_not_raise(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = doctor.main(["--offline"])
        self.assertIn(code, (0, 2))
        self.assertIn("CatOS 自裝檢查", out.getvalue())


if __name__ == "__main__":
    unittest.main()
