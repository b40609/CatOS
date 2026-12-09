"""Put the "CatOS 網頁一鍵啟動" shortcut (a .lnk and a .bat) on the Windows desktop.

Only the two files this script creates are replaced. Anything else on the desktop is left
alone, including files whose name happens to start with "CatOS".

The desktop folder is asked from Windows, so a desktop moved into OneDrive is found too.

Usage (repo root):
    .venv/Scripts/python.exe scripts/setup_desktop_shortcut.py
"""

import base64
import subprocess
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPTS.parent
START_SCRIPT = SCRIPTS / "start.ps1"
LNK_NAME = "CatOS 網頁一鍵啟動.lnk"
BAT_NAME = "CatOS 網頁一鍵啟動.bat"


def _encoded(script):
    return base64.b64encode(script.encode("utf-16le")).decode("ascii")


def _quote(value):
    """A PowerShell single-quoted literal."""
    return "'" + str(value).replace("'", "''") + "'"


def desktop_dir(run=subprocess.run):
    """The current user's desktop as Windows knows it; ``~/Desktop`` when Windows does not answer."""
    script = "[Console]::OutputEncoding = [Text.Encoding]::UTF8; [Environment]::GetFolderPath('Desktop')"
    try:
        done = run(["powershell", "-NoProfile", "-EncodedCommand", _encoded(script)], capture_output=True,
                   text=True, encoding="utf-8", errors="replace", timeout=30, check=False)
        answer = (done.stdout or "").strip() if done.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        answer = ""
    return Path(answer) if answer and Path(answer).is_dir() else Path.home() / "Desktop"


def install(desktop, *, run=subprocess.run):
    """Create or replace the two shortcut files in ``desktop``; returns their paths."""
    desktop = Path(desktop)
    lnk_path, bat_path = desktop / LNK_NAME, desktop / BAT_NAME
    arguments = f'-NoProfile -ExecutionPolicy Bypass -WindowStyle Minimized -File "{START_SCRIPT}"'
    script = (
        "$wsh = New-Object -ComObject WScript.Shell\n"
        f"$shortcut = $wsh.CreateShortcut({_quote(lnk_path)})\n"
        "$shortcut.TargetPath = 'powershell.exe'\n"
        f"$shortcut.Arguments = {_quote(arguments)}\n"
        f"$shortcut.WorkingDirectory = {_quote(PROJECT_ROOT)}\n"
        "$shortcut.Description = 'CatOS Launcher (http://127.0.0.1:8770/)'\n"
        "$shortcut.IconLocation = 'shell32.dll,220'\n"
        "$shortcut.Save()\n"
    )
    run(["powershell", "-NoProfile", "-EncodedCommand", _encoded(script)], check=True)
    bat_path.write_text(
        "@echo off\n"
        "chcp 65001 >nul\n"
        "echo 正在啟動 CatOS 並開啟瀏覽器...\n"
        f'powershell -NoProfile -ExecutionPolicy Bypass -File "{START_SCRIPT}"\n',
        encoding="utf-8-sig",
    )
    return [lnk_path, bat_path]


def main():
    for path in install(desktop_dir()):
        print(f"Successfully created: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
