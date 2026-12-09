"""The self-host first-run check: what it reports for a fresh computer, and that it only looks.

Throwaway folders stand in for the repo and the home folder. The port check runs against a
real loopback HTTP server on a free port; the scheduled tasks are answered by a stand-in for
PowerShell. Nothing here touches the real scheduled tasks, port 8770 or any credential file.
"""

import contextlib
import http.server
import io
import json
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

from catos import intel_radar
from catos_lite import portfolio_daemon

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
            _touch(self.repo / "data" / "okx" / "btcdom-research" / name / "candles_4h.csv")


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
        self.assertIn("還沒有 .venv", doctor.check_venv(self.probe()).detail)
        _touch(self.repo / ".venv" / "Scripts" / "python.exe")
        self.assertIn("還沒裝完", doctor.check_venv(self.probe()).detail)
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
        self.assertIn(f"缺 {len(doctor.MARKET_DIRS)}/{len(doctor.MARKET_DIRS)}", check.detail)
        self.assertIn("fetch_okx_multi_research.py", check.fix)

    def test_one_missing_symbol_is_named(self):
        self.ready_repo()
        (self.repo / "data" / "okx" / "btcdom-research" / "TRX-USDT-SWAP" / "candles_4h.csv").unlink()
        check = doctor.check_market_data(self.probe())
        self.assertEqual(check.status, doctor.WARN)
        self.assertIn("TRX-USDT-SWAP", check.detail)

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
        self.assertEqual(doctor.check_credentials(self.probe()).status, doctor.OK)

    def test_environment_override_counts_and_its_value_is_not_printed(self):
        key = _touch(self.tmp / "vault" / "my-keys.json", SECRET.encode())
        check = doctor.check_credentials(self.probe(environ={"CATOS_OKX_DEMO_CREDENTIALS": str(key)}))
        self.assertEqual(check.status, doctor.OK)
        self.assertNotIn("my-keys.json", check.detail + check.fix)

    def test_lookup_order_matches_the_code_that_loads_the_keys(self):
        single = (REPO / "catos" / "okx_demo.py").read_text(encoding="utf-8")
        broker = (REPO / "catos_lite" / "okx_demo_broker.py").read_text(encoding="utf-8")
        for needle in ('"okx-demo.json"', '"OKX_API.txt"', 'CREDENTIALS_ENV = "CATOS_OKX_DEMO_CREDENTIALS"'):
            self.assertIn(needle, single)
        for needle in ('"okx-demo-portfolio.json"', '"okx-demo-portfolio.txt"',
                       'PORTFOLIO_CREDENTIALS_ENV = "CATOS_PORTFOLIO_DEMO_CREDENTIALS"'):
            self.assertIn(needle, broker)

    def test_credential_files_are_never_opened(self):
        self.ready_repo()
        paths = [_touch(path, SECRET.encode()) for _, path, _ in doctor.credential_sources(self.probe())]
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

    def test_single_action_collapsed_to_an_object_by_powershell_is_read(self):
        row = self.task("CatOS-DemoBot-Run", self.repo)
        row["actions"] = row["actions"][0]
        self.assertEqual(doctor.check_tasks(self.probe(list_tasks=lambda: [row]))[0].status, doctor.OK)

    def test_install_commands_exist(self):
        guard = (REPO / "tools" / "portfolio_soak_guard.py").read_text(encoding="utf-8")
        radar = (REPO / "catos" / "intel_radar.py").read_text(encoding="utf-8")
        daemon = (REPO / "catos_lite" / "portfolio_daemon.py").read_text(encoding="utf-8")
        self.assertIn('"--install-task"', guard)
        self.assertIn('add_parser("install-task"', radar)
        self.assertIn('add_parser("install-task"', daemon)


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
