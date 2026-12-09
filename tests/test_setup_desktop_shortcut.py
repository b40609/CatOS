"""The desktop shortcut script: it replaces its own two files and nothing else.

A throwaway folder stands in for the desktop and a stand-in answers for PowerShell, so no
shortcut is created on the real desktop.
"""

import base64
import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("setup_desktop_shortcut", REPO / "scripts" / "setup_desktop_shortcut.py")
shortcut = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(shortcut)


def _decoded(command):
    return base64.b64decode(command[-1]).decode("utf-16le")


class Install(unittest.TestCase):
    def setUp(self):
        self.desktop = Path(tempfile.mkdtemp())
        self.commands = []

    def fake_run(self, command, **kwargs):
        self.commands.append(command)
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
        bat = (self.desktop / shortcut.BAT_NAME).read_text(encoding="utf-8-sig")
        self.assertIn(str(shortcut.START_SCRIPT), bat)
        script = _decoded(self.commands[0])
        self.assertIn(str(self.desktop / shortcut.LNK_NAME), script)
        self.assertIn(str(shortcut.PROJECT_ROOT), script)
        self.assertTrue(shortcut.START_SCRIPT.is_file())

    def test_running_twice_replaces_its_own_bat(self):
        (self.desktop / shortcut.BAT_NAME).write_text("old", encoding="utf-8")
        shortcut.install(self.desktop, run=self.fake_run)
        self.assertNotEqual((self.desktop / shortcut.BAT_NAME).read_text(encoding="utf-8-sig"), "old")

    def test_apostrophe_in_a_path_cannot_break_out_of_the_powershell_string(self):
        odd = self.desktop / "O'Brien"
        odd.mkdir()
        shortcut.install(odd, run=self.fake_run)
        self.assertIn("O''Brien", _decoded(self.commands[0]))


class DesktopFolder(unittest.TestCase):
    def answer(self, stdout, returncode=0):
        def run(command, **kwargs):
            return subprocess.CompletedProcess(command, returncode, stdout=stdout, stderr="")
        return run

    def test_uses_the_folder_windows_reports(self):
        moved = Path(tempfile.mkdtemp()) / "OneDrive" / "桌面"
        moved.mkdir(parents=True)
        self.assertEqual(shortcut.desktop_dir(self.answer(f"{moved}\r\n")), moved)

    def test_falls_back_to_home_desktop(self):
        home = Path(tempfile.mkdtemp())
        with mock.patch.object(Path, "home", lambda: home):
            self.assertEqual(shortcut.desktop_dir(self.answer("", returncode=1)), home / "Desktop")
            self.assertEqual(shortcut.desktop_dir(self.answer("Z:/no/such/folder")), home / "Desktop")

            def missing(command, **kwargs):
                raise FileNotFoundError("powershell")
            self.assertEqual(shortcut.desktop_dir(missing), home / "Desktop")


if __name__ == "__main__":
    unittest.main()
