"""The desktop shortcut script: it replaces its own two files and nothing else.

A throwaway folder stands in for the desktop. Most tests answer for PowerShell with a stand-in;
``RealShell`` runs the real PowerShell and cmd against throwaway folders whose names hold the
characters that broke the script before (a typographic quote, an apostrophe, ``%``, ``&``).
No shortcut is created on the real desktop.
"""

import base64
import contextlib
import functools
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("setup_desktop_shortcut", REPO / "scripts" / "setup_desktop_shortcut.py")
shortcut = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(shortcut)

ODD_DESKTOP = "It’s O'Brien‘s desk"
ODD_PROJECT = "50% off & it’s ‘mine’"


def _decoded(command):
    return base64.b64decode(command[-1]).decode("utf-16le")


class Install(unittest.TestCase):
    def setUp(self):
        self.desktop = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.desktop, True)
        self.calls = []

    def fake_run(self, command, **kwargs):
        self.calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    def test_importing_the_script_runs_nothing(self):
        with mock.patch("subprocess.run", side_effect=AssertionError("ran a command on import")):
            module = importlib.util.module_from_spec(_SPEC)
            _SPEC.loader.exec_module(module)
        self.assertTrue(callable(module.main))

    def test_other_files_named_catos_survive(self):
        keep = [self.desktop / "CatOS 筆記.lnk", self.desktop / "CatOS backup.bat", self.desktop / "CatOS-策略.lnk"]
        for path in keep:
            path.write_bytes(b"mine")
        shortcut.install(self.desktop, run=self.fake_run)
        for path in keep:
            self.assertEqual(path.read_bytes(), b"mine")

    def test_creates_the_bat_and_asks_powershell_for_the_lnk_in_that_folder(self):
        created = shortcut.install(self.desktop, run=self.fake_run)
        self.assertEqual(created, [self.desktop / shortcut.LNK_NAME, self.desktop / shortcut.BAT_NAME])
        self.assertIn(f'-File "{shortcut.START_SCRIPT}"', (self.desktop / shortcut.BAT_NAME).read_text(encoding="utf-8"))
        _command, kwargs = self.calls[0]
        self.assertEqual(kwargs["env"][shortcut.LNK_ENV], str(self.desktop / shortcut.LNK_NAME))
        self.assertEqual(kwargs["env"][shortcut.START_ENV], str(shortcut.START_SCRIPT))
        self.assertEqual(kwargs["env"][shortcut.ROOT_ENV], str(shortcut.PROJECT_ROOT))
        self.assertTrue(kwargs["check"])
        self.assertTrue(shortcut.START_SCRIPT.is_file())

    def test_running_twice_replaces_its_own_bat(self):
        (self.desktop / shortcut.BAT_NAME).write_text("old", encoding="utf-8")
        shortcut.install(self.desktop, run=self.fake_run)
        self.assertNotEqual((self.desktop / shortcut.BAT_NAME).read_text(encoding="utf-8"), "old")

    def test_no_path_is_pasted_into_the_powershell_script(self):
        odd = self.desktop / ODD_DESKTOP
        odd.mkdir()
        with mock.patch.object(shortcut, "START_SCRIPT", self.desktop / ODD_PROJECT / "start.ps1"), \
                mock.patch.object(shortcut, "PROJECT_ROOT", self.desktop / ODD_PROJECT):
            shortcut.install(odd, run=self.fake_run)
        script = _decoded(self.calls[0][0])
        self.assertEqual(script, shortcut.LNK_SCRIPT)  # the same text whatever the paths are
        for fragment in (ODD_DESKTOP, ODD_PROJECT, str(self.desktop), "’", "‘"):
            self.assertNotIn(fragment, script)
        for name in (shortcut.LNK_ENV, shortcut.DRAFT_ENV, shortcut.START_ENV, shortcut.ROOT_ENV):
            self.assertIn(f"$env:{name}", script)
        draft = Path(self.calls[0][1]["env"][shortcut.DRAFT_ENV])
        self.assertEqual(draft.parent, odd)
        self.assertTrue(draft.name.isascii() and draft.suffix == ".lnk", draft.name)

    def test_bat_is_there_and_main_says_so_when_windows_refuses_the_lnk(self):
        def refuse(command, **kwargs):
            raise subprocess.CalledProcessError(1, command)
        with self.assertRaises(subprocess.CalledProcessError):
            shortcut.install(self.desktop, run=refuse)
        self.assertTrue((self.desktop / shortcut.BAT_NAME).is_file())
        out = io.StringIO()
        with mock.patch.object(shortcut, "desktop_dir", lambda run: self.desktop), contextlib.redirect_stdout(out):
            self.assertEqual(shortcut.main(run=refuse), 1)
            self.assertEqual(shortcut.main(run=self.fake_run), 0)
        self.assertIn(str(self.desktop / shortcut.BAT_NAME), out.getvalue())

    def test_main_does_not_crash_when_output_is_a_pipe_that_cannot_show_the_path(self):
        """Redirected output on an English Windows is cp437 or cp1252; the Chinese file name is not in either."""
        for answer, code in ((self.fake_run, 0), (None, 1)):
            def run(command, answer=answer, **kwargs):
                if answer is None:
                    raise subprocess.CalledProcessError(1, command)
                return answer(command, **kwargs)
            raw = io.BytesIO()
            pipe = io.TextIOWrapper(raw, encoding="cp437", errors="strict")
            with mock.patch.object(shortcut, "desktop_dir", lambda run: self.desktop), contextlib.redirect_stdout(pipe):
                self.assertEqual(shortcut.main(run=run), code)
                pipe.flush()
            self.assertIn(b"CatOS", raw.getvalue())

    def test_bat_has_no_byte_order_mark_and_doubles_percent_signs(self):
        with mock.patch.object(shortcut, "START_SCRIPT", self.desktop / "100% mine" / "start.ps1"):
            shortcut.install(self.desktop, run=self.fake_run)
        raw = (self.desktop / shortcut.BAT_NAME).read_bytes()
        self.assertTrue(raw.startswith(b"@echo off\r\nchcp 65001 >nul\r\n"), raw[:40])
        self.assertIn(b"100%% mine", raw)
        self.assertNotIn(b"100% mine", raw)
        self.assertNotIn(b"\r\r\n", raw)


@unittest.skipUnless(sys.platform == "win32" and shutil.which("powershell") and shutil.which("cmd"),
                     "needs Windows PowerShell and cmd")
class RealShell(unittest.TestCase):
    """The real shells, on folders named with every character that used to break out."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.desktop = self.tmp / ODD_DESKTOP
        self.project = self.tmp / ODD_PROJECT
        self.desktop.mkdir()
        (self.project / "scripts").mkdir(parents=True)
        self.start = self.project / "scripts" / "start.ps1"
        self.start.write_text("Set-Content -LiteralPath (Join-Path $PSScriptRoot 'ran.txt') -Value 'ok'\n", encoding="utf-8")
        for name, value in (("START_SCRIPT", self.start), ("PROJECT_ROOT", self.project)):
            patcher = mock.patch.object(shortcut, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_powershell_writes_a_shortcut_holding_the_exact_paths(self):
        lnk, _bat = shortcut.install(self.desktop)
        self.assertTrue(lnk.is_file())
        # WScript.Shell.CreateShortcut only resolves paths representable in the system ANSI code page;
        # copy the created Chinese-named .lnk to a plain ASCII path so read-back works on English Windows CI too.
        probe = self.tmp / "readback.lnk"
        shutil.copy2(lnk, probe)
        read_back = ("[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
                     "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:CATOS_TEST_LNK); "
                     "@{ target = $s.TargetPath; arguments = $s.Arguments; workdir = $s.WorkingDirectory } "
                     "| ConvertTo-Json -Compress")
        done = subprocess.run(["powershell", "-NoProfile", "-EncodedCommand", shortcut._encoded(read_back)],
                              capture_output=True, text=True, encoding="utf-8", timeout=60, check=True,
                              env={**os.environ, "CATOS_TEST_LNK": str(probe)})
        saved = json.loads(done.stdout)
        self.assertTrue(saved["target"].lower().endswith("powershell.exe"), saved)
        self.assertEqual(saved["arguments"],
                         f'-NoProfile -ExecutionPolicy Bypass -WindowStyle Minimized -File "{self.start}"')
        self.assertEqual(saved["workdir"], str(self.project))
        self.assertEqual(sorted(p.name for p in self.desktop.iterdir()), sorted([shortcut.LNK_NAME, shortcut.BAT_NAME]))

    def test_shortcut_name_outside_the_system_code_page_is_still_created(self):
        """U+201A is in no East Asian or Western ANSI code page, like the Chinese name on an English Windows."""
        with mock.patch.object(shortcut, "LNK_NAME", "CatOS ‚ 啟動 ‛.lnk"):
            lnk, _bat = shortcut.install(self.desktop)
        self.assertTrue(lnk.is_file())
        self.assertEqual(sorted(p.name for p in self.desktop.iterdir()), sorted([lnk.name, shortcut.BAT_NAME]))

    def test_no_shortcut_is_left_when_windows_would_store_a_damaged_path(self):
        """A CatOS folder named outside the system code page: the .lnk would hold "?" and start nothing."""
        project = self.tmp / "CatOS ‚‛"
        (project / "scripts").mkdir(parents=True)
        start = project / "scripts" / "start.ps1"
        start.write_text(self.start.read_text(encoding="utf-8"), encoding="utf-8")
        quiet = functools.partial(subprocess.run, capture_output=True)
        with mock.patch.object(shortcut, "START_SCRIPT", start), mock.patch.object(shortcut, "PROJECT_ROOT", project):
            with self.assertRaises(subprocess.CalledProcessError):
                shortcut.install(self.desktop, run=quiet)
            bat = self.desktop / shortcut.BAT_NAME
            self.assertEqual([p.name for p in self.desktop.iterdir()], [shortcut.BAT_NAME])
            done = subprocess.run(["cmd", "/d", "/c", str(bat)], capture_output=True, timeout=120, check=False,
                                  cwd=self.tmp)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertTrue((start.parent / "ran.txt").is_file())

    def test_cmd_runs_the_bat_and_it_starts_the_script_at_that_path(self):
        _lnk, bat = shortcut.install(self.desktop)
        done = subprocess.run(["cmd", "/d", "/c", str(bat)], capture_output=True, timeout=120, check=False,
                              cwd=self.tmp)
        output = (done.stdout + done.stderr).decode("utf-8", errors="replace")
        self.assertEqual(done.returncode, 0, output)
        self.assertTrue((self.start.parent / "ran.txt").is_file(), output)
        self.assertNotIn("is not recognized", output)
        self.assertNotIn("不是內部或外部命令", output)
        self.assertNotIn("@echo", output)


class DesktopFolder(unittest.TestCase):
    def answer(self, stdout, returncode=0):
        def run(command, **kwargs):
            return subprocess.CompletedProcess(command, returncode, stdout=stdout, stderr="")
        return run

    def test_uses_the_folder_windows_reports(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        moved = root / "OneDrive" / "桌面"
        moved.mkdir(parents=True)
        self.assertEqual(shortcut.desktop_dir(self.answer(f"{moved}\r\n")), moved)

    def test_falls_back_to_home_desktop(self):
        home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, home, True)
        with mock.patch.object(Path, "home", lambda: home):
            self.assertEqual(shortcut.desktop_dir(self.answer("", returncode=1)), home / "Desktop")
            self.assertEqual(shortcut.desktop_dir(self.answer("Z:/no/such/folder")), home / "Desktop")

            def missing(command, **kwargs):
                raise FileNotFoundError("powershell")
            self.assertEqual(shortcut.desktop_dir(missing), home / "Desktop")


if __name__ == "__main__":
    unittest.main()
