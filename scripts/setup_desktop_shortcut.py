"""Put the "CatOS 網頁一鍵啟動" shortcut (a .lnk and a .bat) on the Windows desktop.

Only the two files this script creates are replaced. Anything else on the desktop is left
alone, including files whose name happens to start with "CatOS".

The desktop folder is asked from Windows, so a desktop moved into OneDrive is found too.

Usage (repo root):
    .venv/Scripts/python.exe scripts/setup_desktop_shortcut.py
"""

import base64
import os
import subprocess
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPTS.parent
START_SCRIPT = SCRIPTS / "start.ps1"
LNK_NAME = "CatOS 網頁一鍵啟動.lnk"
BAT_NAME = "CatOS 網頁一鍵啟動.bat"

# Paths reach PowerShell as environment variables, never as script text. PowerShell ends a
# single-quoted string at ' and also at the typographic quotes (U+2018 to U+201B), so a folder
# named "It’s mine" pasted into the script would run whatever follows the quote as code.
LNK_ENV, START_ENV, ROOT_ENV = "CATOS_SHORTCUT_LNK", "CATOS_SHORTCUT_START", "CATOS_SHORTCUT_ROOT"
DRAFT_ENV = "CATOS_SHORTCUT_DRAFT"
# The Windows shortcut component only handles text of the system code page. The shortcut is
# therefore saved under a plain ASCII name and renamed to the Chinese one afterwards, and it is
# not saved at all when the component changed a path it was given (it turns other characters into "?").
LNK_SCRIPT = (
    "$ErrorActionPreference = 'Stop'\n"
    "$ProgressPreference = 'SilentlyContinue'\n"
    "$wsh = New-Object -ComObject WScript.Shell\n"
    f"$shortcut = $wsh.CreateShortcut($env:{DRAFT_ENV})\n"
    "$shortcut.TargetPath = 'powershell.exe'\n"
    "$arguments = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Minimized -File \"' + "
    f"$env:{START_ENV} + '\"'\n"
    "$shortcut.Arguments = $arguments\n"
    f"$shortcut.WorkingDirectory = $env:{ROOT_ENV}\n"
    f"if ($shortcut.Arguments -cne $arguments -or $shortcut.WorkingDirectory -cne $env:{ROOT_ENV}) "
    "{ throw 'the shortcut component altered a path' }\n"
    "$shortcut.Description = 'CatOS Launcher (http://127.0.0.1:8770/)'\n"
    "$shortcut.IconLocation = 'shell32.dll,220'\n"
    "$shortcut.Save()\n"
    f"try {{ Move-Item -LiteralPath $env:{DRAFT_ENV} -Destination $env:{LNK_ENV} -Force }}\n"
    f"catch {{ Remove-Item -LiteralPath $env:{DRAFT_ENV} -Force -ErrorAction SilentlyContinue; throw }}\n"
)


def _encoded(script):
    return base64.b64encode(script.encode("utf-16le")).decode("ascii")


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


def bat_text(start_script):
    """The .bat body. ``%`` is doubled: inside a batch file a single one starts a variable."""
    target = str(start_script).replace("%", "%%")
    return ("@echo off\n"
            "chcp 65001 >nul\n"
            "echo 正在啟動 CatOS 並開啟瀏覽器...\n"
            f'powershell -NoProfile -ExecutionPolicy Bypass -File "{target}"\n')


def install(desktop, *, run=subprocess.run):
    """Create or replace the two shortcut files in ``desktop``; returns their paths.

    The .bat is written first, so it is there even when Windows refuses to make the .lnk
    (``subprocess.CalledProcessError``).
    """
    desktop = Path(desktop)
    lnk_path, bat_path = desktop / LNK_NAME, desktop / BAT_NAME
    # UTF-8 without a byte-order mark: cmd reads a mark as part of the first command and prints
    # "'@echo' is not recognized". Line 2 switches the code page before the first non-ASCII line.
    bat_path.write_text(bat_text(START_SCRIPT), encoding="utf-8", newline="\r\n")
    values = {LNK_ENV: str(lnk_path), DRAFT_ENV: str(desktop / f"catos-shortcut-{os.getpid()}.lnk"),
              START_ENV: str(START_SCRIPT), ROOT_ENV: str(PROJECT_ROOT)}
    run(["powershell", "-NoProfile", "-EncodedCommand", _encoded(LNK_SCRIPT)], check=True,
        env={**os.environ, **values})
    return [lnk_path, bat_path]


def main(run=subprocess.run):
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")  # a redirected cp437 or cp950 pipe must not crash on a path
    desktop = desktop_dir(run)
    try:
        created = install(desktop, run=run)
    except subprocess.CalledProcessError:
        print(f"The .lnk shortcut could not be created; the .bat is ready: {desktop / BAT_NAME}")
        print("Windows cannot make a working shortcut when the desktop or CatOS folder path has characters "
              "outside this computer's system code page. Double-click the .bat instead.")
        return 1
    for path in created:
        print(f"Successfully created: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
