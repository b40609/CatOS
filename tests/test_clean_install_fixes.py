"""Regression tests for the 2026-12-24 clean-install fixes.

Covers:
1. No hardcoded maintainer paths in active code/scripts (``v2_strategies.py``, ``load-playwright.mjs``, ``deepseek-r3-mcp.cordis.yml``).
2. ``scripts/start.ps1`` checks an already-running CatOS / occupied port BEFORE creating ``.venv`` or running ``pip``/``npm``.
3. Reliable "already installed" checks for manual Python (``requirements-lock.txt``) and UI (``node_modules/.package-lock.json``) installs so ``start.ps1`` skips unnecessary reinstalls while failing closed on any mismatch.
4. ``requirements-lock.txt`` pins all direct + transitive packages and is referenced consistently by ``start.ps1``, ``README.md``, and CI.

Every HTTP/TCP test binds an ephemeral port on 127.0.0.1 and never contacts port 8770.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from catos import v2_strategies

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))
import selfhost_doctor as doctor  # noqa: E402


def _make_json_server(payload: dict[str, object], endpoint="/api/research/version") -> tuple[HTTPServer, int]:
    # Match the real API: literal UTF-8 JSON with no charset parameter.
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == endpoint:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, server.server_address[1]


def _write_archive(root: Path) -> Path:
    candle = root / "BTC-USDT-SWAP" / "candles_4h.csv"
    candle.parent.mkdir(parents=True, exist_ok=True)
    candle.write_text("open_time_ms,open,high,low,close\n", encoding="utf-8")
    return root


def _parse_direct_pins(repo: Path) -> dict[str, str]:
    pins: dict[str, str] = {}
    for name in ("requirements-http.txt", "requirements-research.txt"):
        for raw in (repo / name).read_text(encoding="utf-8").splitlines():
            line = raw.split("#", 1)[0].strip()
            if not line or line.startswith("-r "):
                continue
            pkg, _, ver = line.partition("==")
            pins[re.sub(r"[-_.]+", "-", pkg.strip()).lower()] = ver.strip()
    return pins


def _install_dist(site_packages: Path, name: str, version: str) -> None:
    dist_info = site_packages / f"{name.replace('-', '_')}-{version}.dist-info"
    dist_info.mkdir(parents=True, exist_ok=True)
    (dist_info / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n",
        encoding="utf-8",
    )


class Fix1NoHardcodedMaintainerPathsTests(unittest.TestCase):
    def test_portfolio_archive_never_borrows_a_sibling_checkout(self):
        from catos_lite.portfolio_runtime import resolve_data_dir

        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ):
            os.environ.pop("CATOS_LITE_DATA_DIR", None)
            root = Path(tmp) / "新手 試裝"
            root.mkdir()
            archive = Path("data/okx/btcdom-research")
            sibling = _write_archive(root.parent / "CatOS" / archive)
            self.assertEqual(resolve_data_dir(root, None), root / archive)
            own = _write_archive(root / archive)
            self.assertEqual(resolve_data_dir(root, None), own)
            os.environ["CATOS_LITE_DATA_DIR"] = str(sibling)
            self.assertEqual(resolve_data_dir(root, None), sibling)
            self.assertEqual(resolve_data_dir(root, own), own)

    def test_v2_strategies_has_no_fallback_main_archive_constant(self):
        self.assertFalse(hasattr(v2_strategies, "FALLBACK_MAIN_ARCHIVE"))
        source = (REPO / "catos" / "v2_strategies.py").read_text(encoding="utf-8")
        self.assertNotIn(r"C:\dev\CatOS", source)
        self.assertNotIn("C:/dev/CatOS", source)

    def test_resolve_okx_archive_dir_fails_with_helpful_message_when_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_repo = Path(tmp) / "empty_repo"
            fake_repo.mkdir()
            with (
                mock.patch.object(v2_strategies, "REPO", fake_repo),
                mock.patch.dict(os.environ, {}, clear=False) as env,
            ):
                env.pop("CATOS_OKX_ARCHIVE_DIR", None)
                with self.assertRaises(RuntimeError) as caught:
                    v2_strategies.resolve_okx_archive_dir()
            msg = str(caught.exception)
            self.assertIn("btcdom-research", msg)
            self.assertIn("fetch_okx_multi_research.py", msg)
            self.assertIn("CATOS_OKX_ARCHIVE_DIR", msg)
            self.assertIn("docs/selfhost-install.md", msg)
            self.assertIn(str(fake_repo / "data" / "okx" / "btcdom-research"), msg)

    def test_resolve_okx_archive_dir_prefers_arg_then_env_then_repo_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            arg_dir = _write_archive(base / "arg")
            env_dir = _write_archive(base / "env")
            fake_repo = base / "repo"
            repo_dir = _write_archive(fake_repo / "data" / "okx" / "btcdom-research")

            with (
                mock.patch.object(v2_strategies, "REPO", fake_repo),
                mock.patch.dict(os.environ, {"CATOS_OKX_ARCHIVE_DIR": str(env_dir)}),
            ):
                self.assertEqual(v2_strategies.resolve_okx_archive_dir(arg_dir), arg_dir)
                self.assertEqual(v2_strategies.resolve_okx_archive_dir(), env_dir)

            with (
                mock.patch.object(v2_strategies, "REPO", fake_repo),
                mock.patch.dict(os.environ, {}, clear=False) as env,
            ):
                env.pop("CATOS_OKX_ARCHIVE_DIR", None)
                self.assertEqual(v2_strategies.resolve_okx_archive_dir(), repo_dir)

    def test_other_active_scripts_have_no_maintainer_local_paths(self):
        load_pw = (REPO / "frontend" / "cat-os-vite" / "scripts" / "load-playwright.mjs").read_text(encoding="utf-8")
        self.assertNotIn("C:\\\\Users\\\\user", load_pw)
        self.assertNotIn("C:/Users/user", load_pw)

        cordis = (REPO / "scripts" / "compat" / "deepseek-r3-mcp.cordis.yml").read_text(encoding="utf-8")
        self.assertNotIn(r"C:\dev\CatOS", cordis)
        self.assertNotIn("C:/dev/CatOS", cordis)


class Fix2StartPs1EarlyPortCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.fake_repo = self.tmp / getattr(self, "checkout_name", "catos")
        (self.fake_repo / "scripts").mkdir(parents=True)
        shutil.copy2(REPO / "scripts" / "start.ps1", self.fake_repo / "scripts" / "start.ps1")
        (self.fake_repo / "requirements-http.txt").write_text("fastapi==0.141.1\n", encoding="utf-8")
        (self.fake_repo / "requirements-research.txt").write_text("optuna==4.9.0\n", encoding="utf-8")
        (self.fake_repo / "requirements-lock.txt").write_text("fastapi==0.141.1\n", encoding="utf-8")

    def _run_start_ps1(self, port: int) -> subprocess.CompletedProcess[str]:
        ps_exe = shutil.which("powershell.exe") or shutil.which("pwsh")
        self.assertIsNotNone(ps_exe, "PowerShell is required to test scripts/start.ps1")
        return subprocess.run(
            [
                ps_exe,
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(self.fake_repo / "scripts" / "start.ps1"),
                "-NoBrowser",
                "-Port",
                str(port),
            ],
            cwd=str(self.fake_repo),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )

    def test_already_running_same_checkout_exits_0_without_creating_venv(self):
        server, port = _make_json_server({"workspace": str(self.fake_repo), "restart_required": False})
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        res = self._run_start_ps1(port)
        self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)
        self.assertIn("CatOS is already running", res.stdout)
        self.assertFalse((self.fake_repo / ".venv").exists(), ".venv must not be created when CatOS is already running")

    def test_already_running_other_checkout_exits_1_without_creating_venv(self):
        server, port = _make_json_server({"workspace": str(self.tmp / "other-checkout"), "restart_required": False})
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        res = self._run_start_ps1(port)
        self.assertEqual(res.returncode, 1, msg=res.stdout + res.stderr)
        output = re.sub(r"\s+", "", res.stdout + res.stderr)
        self.assertIn("servinganotherCatOScheckout", output)
        self.assertFalse((self.fake_repo / ".venv").exists(), ".venv must not be created when another CatOS owns the port")

    def test_workspace_only_response_on_requested_port_identifies_catos(self):
        server, port = _make_json_server({"contract": "catos.workspace.v1"}, "/api/workspace/version")
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        res = self._run_start_ps1(port)
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn(f"127.0.0.1:{port}isalreadyrunningCatOS",
                      re.sub(r"\s+", "", res.stdout + res.stderr))
        self.assertFalse((self.fake_repo / ".venv").exists())

    def test_occupied_non_catos_port_exits_1_without_creating_venv(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind(("127.0.0.1", 0))
            sock.listen(1)
            port = sock.getsockname()[1]
            res = self._run_start_ps1(port)
        self.assertEqual(res.returncode, 1, msg=res.stdout + res.stderr)
        self.assertIn("in use by another program", res.stdout + res.stderr)
        self.assertFalse((self.fake_repo / ".venv").exists(), ".venv must not be created when port is occupied")

    def test_concurrent_setup_in_same_checkout_exits_1_without_creating_venv(self):
        import ctypes
        import hashlib

        # Mirror scripts/start.ps1's canonical path + Local\CatOS-Start-<sha256[:32]> lock name.
        raw_path = str(self.fake_repo.resolve())
        buf = ctypes.create_unicode_buffer(1024)
        length = ctypes.windll.kernel32.GetLongPathNameW(raw_path, buf, len(buf))
        canonical = (buf.value if length else raw_path).rstrip("\\/").lower()
        lock_name = "Local\\CatOS-Start-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.ReleaseMutex.argtypes = [ctypes.c_void_p]
        kernel32.ReleaseMutex.restype = ctypes.c_bool
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_bool

        handle = kernel32.CreateMutexW(None, True, lock_name)
        self.assertTrue(handle, f"CreateMutexW failed: {ctypes.get_last_error()}")
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.bind(("127.0.0.1", 0))
                free_port = sock.getsockname()[1]
            res = self._run_start_ps1(free_port)
        finally:
            kernel32.ReleaseMutex(handle)
            kernel32.CloseHandle(handle)
        self.assertEqual(res.returncode, 1, msg=res.stdout + res.stderr)
        output = re.sub(r"\s+", "", res.stdout + res.stderr)
        self.assertIn("alreadysettinguporstartinginanotherwindow", output)
        self.assertFalse((self.fake_repo / ".venv").exists(), ".venv must not be created while another setup holds the lock")


class Fix2UnicodeCheckoutTests(Fix2StartPs1EarlyPortCheckTests):
    checkout_name = "\u4e2d\u6587 \u8def\u5f91"

    def test_already_running_other_unicode_checkout_exits_1_without_creating_venv(self):
        other = self.tmp / "\u53e6\u4e00 \u8def\u5f91"
        other.mkdir()
        server, port = _make_json_server({"workspace": str(other), "restart_required": False})
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        res = self._run_start_ps1(port)
        self.assertEqual(res.returncode, 1, msg=res.stdout + res.stderr)
        self.assertIn("servinganotherCatOScheckout", re.sub(r"\s+", "", res.stdout + res.stderr))
        self.assertFalse((self.fake_repo / ".venv").exists())


class Fix3ManualInstallSkipReinstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_lockfile_missing_packages_respects_markers_and_fails_closed(self):
        self.assertTrue(hasattr(doctor, "lockfile_missing_packages"))
        site_dir = self.tmp / "site-packages"
        site_dir.mkdir()
        lock = self.tmp / "requirements-lock.txt"
        lock.write_text(
            "# comment\n"
            "alpha-pkg==1.2.3\n"
            "beta_pkg==2.0.0 ; python_full_version >= '3.0'\n"
            "never-pkg==9.9.9 ; sys_platform == 'no_such_os'\n",
            encoding="utf-8",
        )
        _install_dist(site_dir, "Alpha_Pkg", "1.2.3")
        missing = doctor.lockfile_missing_packages(lock, site_packages=[site_dir])
        self.assertEqual(missing, ["beta-pkg 沒裝"])

        _install_dist(site_dir, "beta-pkg", "2.0.0")
        self.assertEqual(doctor.lockfile_missing_packages(lock, site_packages=[site_dir]), [])

        # Version mismatch is caught.
        wrong_site = self.tmp / "wrong-site"
        wrong_site.mkdir()
        _install_dist(wrong_site, "alpha-pkg", "1.2.2")
        _install_dist(wrong_site, "beta-pkg", "2.0.0")
        self.assertEqual(
            doctor.lockfile_missing_packages(lock, site_packages=[wrong_site]),
            ["alpha-pkg 版本是 1.2.2，要 1.2.3"],
        )

        # Unsupported/unpinned requirement line fails closed (returns None -> reinstall).
        bad_lock = self.tmp / "bad-lock.txt"
        bad_lock.write_text("alpha-pkg>=1.0.0\n", encoding="utf-8")
        self.assertIsNone(doctor.lockfile_missing_packages(bad_lock, site_packages=[site_dir]))

        # Conflicting duplicate pins fail closed.
        dup_lock = self.tmp / "dup-lock.txt"
        dup_lock.write_text("alpha-pkg==1.2.3\nalpha_pkg==1.2.4\n", encoding="utf-8")
        self.assertIsNone(doctor.lockfile_missing_packages(dup_lock, site_packages=[site_dir]))

    def test_start_ps1_checks_installed_python_and_ui_packages_before_reinstalling(self):
        script = (REPO / "scripts" / "start.ps1").read_text(encoding="utf-8")
        self.assertIn("lockfile_missing_packages", script)
        self.assertIn("check_ui_lock.mjs", script)
        checker = (REPO / "scripts" / "check_ui_lock.mjs").read_text(encoding="utf-8")
        self.assertIn(".package-lock.json", checker)

    def test_ui_lock_checker_accepts_matching_and_rejects_mismatch(self):
        node_exe = shutil.which("node")
        self.assertIsNotNone(node_exe, "node is required to test UI lock checker")
        checker = REPO / "scripts" / "check_ui_lock.mjs"
        self.assertTrue(checker.is_file(), "scripts/check_ui_lock.mjs must exist")

        ui = self.tmp / "ui"
        pkg_dir = ui / "node_modules" / "demo-pkg"
        pkg_dir.mkdir(parents=True)
        lock = {
            "lockfileVersion": 3,
            "packages": {
                "": {"name": "ui"},
                "node_modules/demo-pkg": {"version": "1.0.0", "integrity": "sha512-aaa"},
                "node_modules/linux-only": {
                    "version": "1.0.0",
                    "optional": True,
                    "os": ["no-such-os"],
                },
            },
        }
        installed = {
            "lockfileVersion": 3,
            "packages": {
                "node_modules/demo-pkg": {"version": "1.0.0", "integrity": "sha512-aaa"},
            },
        }
        (ui / "package-lock.json").write_text(json.dumps(lock), encoding="utf-8")
        (ui / "node_modules" / ".package-lock.json").write_text(json.dumps(installed), encoding="utf-8")

        ok = subprocess.run([node_exe, str(checker), str(ui)], capture_output=True, text=True, check=False)
        self.assertEqual(ok.returncode, 0, msg=ok.stdout + ok.stderr)

        # Mismatched integrity must fail closed (trigger npm ci).
        installed["packages"]["node_modules/demo-pkg"]["integrity"] = "sha512-bbb"
        (ui / "node_modules" / ".package-lock.json").write_text(json.dumps(installed), encoding="utf-8")
        bad = subprocess.run([node_exe, str(checker), str(ui)], capture_output=True, text=True, check=False)
        self.assertNotEqual(bad.returncode, 0)

        # Missing installed package directory must fail closed.
        installed["packages"]["node_modules/demo-pkg"]["integrity"] = "sha512-aaa"
        (ui / "node_modules" / ".package-lock.json").write_text(json.dumps(installed), encoding="utf-8")
        shutil.rmtree(pkg_dir)
        missing_dir = subprocess.run([node_exe, str(checker), str(ui)], capture_output=True, text=True, check=False)
        self.assertNotEqual(missing_dir.returncode, 0)


class Fix4PythonLockfileTests(unittest.TestCase):
    def test_install_and_rollback_instructions_match_launcher(self):
        launcher = (REPO / "scripts" / "start.ps1").read_text(encoding="utf-8")
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        install = (REPO / "docs" / "selfhost-install.md").read_text(encoding="utf-8")
        self.assertIn("[version]'22.12.0'", launcher)
        self.assertIn("[switch]$Rebuild", launcher)
        for doc in (readme, install):
            self.assertIn("22.12.0", doc)
            self.assertIn("#如何退回", doc)
        update, rollback = readme.split("## 如何更新", 1)[1].split("## 如何退回", 1)
        self.assertLess(update.index("git rev-parse HEAD"), update.index("git pull --ff-only"))
        self.assertLess(rollback.index("git switch --detach"), rollback.index(r".\start.bat -Rebuild"))
        self.assertIn("無法撤回委託", rollback)
        self.assertIn("git switch main", rollback)

    def test_lockfile_exists_is_strictly_pinned_and_covers_direct_deps(self):
        lock_path = REPO / "requirements-lock.txt"
        self.assertTrue(lock_path.is_file(), "requirements-lock.txt must exist")
        text = lock_path.read_text(encoding="utf-8")
        self.assertNotIn("C:\\", text)
        self.assertNotIn("C:/", text)
        self.assertNotIn("Users\\", text)
        self.assertNotIn("Users/", text)

        locked: dict[str, set[str]] = {}
        line_re = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;#]+)(?:\s*;\s*(.+))?$")
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            m = line_re.match(line)
            self.assertIsNotNone(m, f"Non-pinned line in requirements-lock.txt: {line}")
            pkg = re.sub(r"[-_.]+", "-", m.group(1)).lower()
            locked.setdefault(pkg, set()).add(m.group(2))

        direct = _parse_direct_pins(REPO)
        self.assertEqual(set(direct), {"fastapi", "uvicorn", "httpx", "optuna", "tzdata", "mcp"})
        for pkg, ver in direct.items():
            self.assertEqual(locked.get(pkg), {ver}, f"Direct pin mismatch for {pkg}")
        # Key transitive deps must be pinned too.
        for transitive in ("starlette", "pydantic", "numpy", "sqlalchemy"):
            self.assertIn(transitive, locked)

    def test_start_ps1_readme_and_ci_all_use_requirements_lock(self):
        start_ps1 = (REPO / "scripts" / "start.ps1").read_text(encoding="utf-8")
        self.assertIn("requirements-lock.txt", start_ps1)

        readme = (REPO / "README.md").read_text(encoding="utf-8")
        self.assertIn("requirements-lock.txt", readme)

        ci = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertEqual(ci.count("pip install -r requirements-lock.txt"), 2)
        self.assertNotIn("pip install -r requirements-http.txt", ci)


if __name__ == "__main__":
    unittest.main()
