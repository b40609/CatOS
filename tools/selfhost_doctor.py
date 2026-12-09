"""Read-only first-run check for someone installing CatOS on their own Windows computer.

It answers one question: "what on this computer still assumes the original author's
machine?" (the eleven items of the 2026-12-08 single-user inventory). Every check only
looks; nothing is created, changed, started or stopped.

- Credential files are checked for existence only. They are never opened.
- The scheduled tasks are read with ``Get-ScheduledTask``; none is registered or run.
- Port 8770 is probed with one GET of the version endpoint; nothing is bound.

Usage (repo root):
    .venv/Scripts/python.exe -B tools/selfhost_doctor.py [--json] [--offline]

``--offline`` skips the two checks that leave this process (scheduled tasks, port 8770).

Exit code: 0 nothing blocks a first start, 2 at least one check failed.

Standard library only, and no import of ``catos``: it must run before the virtual
environment exists.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BASE_URL = "http://127.0.0.1:8770"
TAIPEI_OFFSET = timedelta(hours=8)

OK, WARN, FAIL, INFO = "ok", "warn", "fail", "info"
LABELS = {OK: "[ OK ]", WARN: "[注意]", FAIL: "[失敗]", INFO: "[資訊]"}

# The portfolio's ten swaps and the three spot legs it trades (AGENTS.md, P8).
SWAPS = ("BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "LINK", "AVAX", "BNB", "TRX")
MARKET_DIRS = tuple(f"{coin}-USDT-SWAP" for coin in SWAPS) + ("BTC-USDT", "DOGE-USDT", "LINK-USDT")
FETCH_COMMAND = (r".venv\Scripts\python.exe -B tools\fetch_okx_multi_research.py "
                 r"--output-dir data\okx\btcdom-research --days 1825 "
                 r"--spot-ids BTC-USDT DOGE-USDT LINK-USDT --resume")

# Windows Scheduled Tasks CatOS can register, with the command that registers each one.
# tests/test_selfhost_doctor.py keeps these names equal to the constants in the tools.
TASKS = {
    "CatOS-Portfolio-SoakGuard-10m": r".venv\Scripts\python.exe tools\portfolio_soak_guard.py --install-task",
    "CatOS-IntelRadar-Scan-5m": r".venv\Scripts\python.exe -m catos.intel_radar install-task",
    "CatOS-Portfolio-Daemon": r".venv\Scripts\python.exe -m catos_lite.portfolio_daemon install-task",
    "CatOS-DemoBot-Guardian-5m": "見 README「OKX 模擬盤」的排程表",
    "CatOS-DemoBot-Autostart-5m": "見 README「OKX 模擬盤」的排程表",
    "CatOS-DemoBot-Run": "見 README「OKX 模擬盤」的排程表",
}
_TASK_QUERY = (
    "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
    "@(Get-ScheduledTask -TaskName 'CatOS-*' -ErrorAction SilentlyContinue | ForEach-Object { "
    "[pscustomobject]@{ name = $_.TaskName; state = [string]$_.State; logon = [string]$_.Principal.LogonType; "
    "actions = @($_.Actions | ForEach-Object { [pscustomobject]@{ execute = $_.Execute; "
    "arguments = $_.Arguments; workdir = $_.WorkingDirectory } }) } }) | ConvertTo-Json -Depth 4 -Compress"
)


@dataclass(frozen=True)
class Check:
    id: str
    status: str
    title: str
    detail: str
    fix: str = ""


@dataclass(frozen=True)
class Probe:
    """Everything the checks read from the outside world, so tests can replace each piece."""

    repo: Path = REPO
    home: Path | None = None
    platform: str = sys.platform
    python_version: tuple = tuple(sys.version_info[:3])
    environ: dict | None = None
    which: object = shutil.which
    utc_offset: timedelta | None = None
    list_tasks: object = None   # () -> list[dict] | None (None: could not ask)
    fetch_version: object = None  # (url) -> ("json", dict) | ("other", None) | ("closed", None)

    def env(self, name):
        source = os.environ if self.environ is None else self.environ
        return source.get(name) or ""

    def home_dir(self):
        return Path.home() if self.home is None else self.home


def _fold(path):
    """Windows paths compare without case and with either slash."""
    return str(path).replace("/", "\\").rstrip("\\").lower()


def _same_path(a, b):
    return _fold(os.path.normpath(str(a))) == _fold(os.path.normpath(str(b)))


def check_platform(probe):
    if probe.platform == "win32":
        return Check("platform", OK, "作業系統", "Windows")
    return Check("platform", FAIL, "作業系統", f"{probe.platform}：目前只支援 Windows",
                 "帳戶鎖用 Windows 的檔案鎖（catos/account_lock.py），一鍵啟動與排程也是 Windows 專用；"
                 "請在 Windows 10／11 上安裝。")


def check_python(probe):
    found = ".".join(str(part) for part in probe.python_version)
    if tuple(probe.python_version[:2]) >= (3, 11):
        return Check("python", OK, "Python", found)
    return Check("python", FAIL, "Python", f"{found}：需要 3.11 以上",
                 "從 https://www.python.org/downloads/ 安裝 3.11 以上，再執行 start.bat。")


def check_venv(probe):
    python = probe.repo / ".venv" / "Scripts" / "python.exe"
    stamp = probe.repo / ".venv" / ".catos-requirements"
    if not python.is_file():
        return Check("venv", WARN, "虛擬環境", "還沒有 .venv", "執行 start.bat，它會建立 .venv 並安裝套件。")
    if not stamp.is_file():
        return Check("venv", WARN, "虛擬環境", ".venv 在，但套件還沒裝完", "執行 start.bat 完成安裝。")
    return Check("venv", OK, "虛擬環境", ".venv 與套件已就緒")


def check_frontend(probe):
    if (probe.repo / "frontend" / "cat-os-vite" / "dist" / "index.html").is_file():
        return Check("frontend", OK, "介面", "已建置")
    if probe.which("npm.cmd") or probe.which("npm"):
        return Check("frontend", WARN, "介面", "還沒建置；找到 npm", "執行 start.bat，第一次會自動建置（約幾分鐘）。")
    return Check("frontend", FAIL, "介面", "還沒建置，也找不到 Node.js（npm）",
                 "從 https://nodejs.org/ 安裝 Node.js 18 以上，再執行 start.bat。")


def check_line_endings(probe):
    """Strategy hashes are taken over file bytes, so a CRLF checkout refuses every strategy."""
    sample = probe.repo / "catos" / "strategy_registry.py"
    try:
        with sample.open("rb") as handle:
            crlf = b"\r\n" in handle.read(65536)
    except OSError:
        return Check("line_endings", WARN, "換行字元", "讀不到 catos/strategy_registry.py，無法確認",
                     "確認這是完整的 git checkout。")
    if crlf:
        return Check("line_endings", FAIL, "換行字元", "工作樹被轉成 CRLF，策略雜湊會對不上（artifact_hash_mismatch）",
                     "重新 git clone 一份（repo 的 .gitattributes 會把文字檔固定成 LF）；"
                     "不要用會轉換換行字元的工具複製或解壓縮這個資料夾。")
    return Check("line_endings", OK, "換行字元", "LF")


def check_market_data(probe):
    override = probe.env("CATOS_LITE_DATA_DIR")
    root = Path(override) if override else probe.repo / "data" / "okx" / "btcdom-research"
    missing = [name for name in MARKET_DIRS if not (root / name / "candles_4h.csv").is_file()]
    if not missing:
        return Check("market_data", OK, "組合歷史資料", f"{len(MARKET_DIRS)} 個標的的 4H K 線都在")
    some = "、".join(missing[:4]) + ("…" if len(missing) > 4 else "")
    return Check("market_data", WARN, "組合歷史資料",
                 f"缺 {len(missing)}/{len(MARKET_DIRS)} 個標的（{some}）；四大策略的歷史回測與 Paper 步進會讀不到資料",
                 "資料夾被 git 忽略，要自己抓（OKX 公開端點，不用金鑰，約 5 年 4H K 線與資金費）：" + FETCH_COMMAND
                 + "。單幣研究、local-sim 與內建合成資料不受影響。")


def credential_sources(probe):
    """(label, path, is_desktop_fallback) in the order the code looks. Existence only: never opened."""
    home = probe.home_dir()
    sources = []
    for env_name in ("CATOS_PORTFOLIO_DEMO_CREDENTIALS", "CATOS_OKX_DEMO_CREDENTIALS"):
        if probe.env(env_name):
            sources.append((f"環境變數 {env_name} 指到的檔案", Path(probe.env(env_name)), False))
    sources += [
        ("~/.catos/okx-demo-portfolio.json", home / ".catos" / "okx-demo-portfolio.json", False),
        ("~/.catos/okx-demo-portfolio.txt", home / ".catos" / "okx-demo-portfolio.txt", False),
        ("~/.catos/okx-demo.json", home / ".catos" / "okx-demo.json", False),
        ("桌面的 OKX_API.txt", home / "Desktop" / "OKX_API.txt", True),
    ]
    return sources


def check_credentials(probe):
    present = [(label, desktop) for label, path, desktop in credential_sources(probe) if path.is_file()]
    if not present:
        return Check("credentials", INFO, "OKX 模擬盤金鑰", "沒有金鑰檔：研究、回測、local-sim 與 Paper 都能用，OKX 模擬盤不能",
                     "要接 OKX 模擬盤時，在 OKX 建一把模擬盤專用金鑰（不開提幣），自己存成 ~/.catos/okx-demo.json。"
                     "不要把金鑰貼給任何 AI Agent。")
    names = "、".join(label for label, _ in present)
    if all(desktop for _, desktop in present):
        return Check("credentials", WARN, "OKX 模擬盤金鑰", f"只找到{names}（桌面上的明文檔）",
                     "桌面常被雲端硬碟同步或螢幕分享拍到；建議自己把檔案搬到 ~/.catos/okx-demo.json。")
    return Check("credentials", OK, "OKX 模擬盤金鑰", f"找到 {names}（只確認檔案存在，沒有開啟）")


def check_alerts(probe):
    override = probe.env("CATOS_OWNER_ALERT")
    path = Path(override) if override else probe.home_dir() / ".catos" / "owner-alert.json"
    if path.is_file():
        return Check("alerts", OK, "手機告警", "已設定（經 OmniKeep；只確認設定檔存在）")
    return Check("alerts", INFO, "手機告警", "沒有設定：告警只會跳這台電腦的 Windows 通知，沒登入桌面時看不到",
                 "目前手機告警只支援 OmniKeep（~/.catos/owner-alert.json，格式見 README「OKX 模擬盤」）。"
                 "沒有 OmniKeep 的話，請自己定時看介面的系統事件。")


def check_tasks(probe):
    if probe.platform != "win32" or probe.list_tasks is None:
        return [Check("tasks", INFO, "Windows 排程", "未查詢")]
    found = probe.list_tasks()
    if found is None:
        return [Check("tasks", WARN, "Windows 排程", "查不到工作排程器（PowerShell 沒回應）", "稍後重跑，或開「工作排程器」手動確認。")]
    by_name = {str(row.get("name")): row for row in found if isinstance(row, dict)}
    if not any(name in by_name for name in TASKS):
        return [Check("tasks", INFO, "Windows 排程", "沒有註冊任何 CatOS 排程：看門狗、情報掃描與自動接續都不會自己跑",
                      "排程是選用的，需要再裝。安裝指令見 docs/selfhost-install.md「排程」。")]
    here = _fold(probe.repo)
    checks = []
    for name, install in TASKS.items():
        row = by_name.get(name)
        if row is None:
            continue
        actions = row.get("actions")
        actions = [actions] if isinstance(actions, dict) else (actions or [])
        text = " ".join(str(action.get(key) or "") for action in actions if isinstance(action, dict)
                        for key in ("execute", "arguments", "workdir"))
        state = f"{row.get('logon') or '?'}／{row.get('state') or '?'}"
        if here in _fold(text):
            checks.append(Check(f"task:{name}", OK, name, f"指向這個資料夾（{state}）"))
        else:
            checks.append(Check(f"task:{name}", WARN, name, f"已註冊，但指向別的資料夾（{state}）；它跑的不是這份程式",
                                "在這個資料夾重新註冊：" + install))
    return checks


def check_port(probe):
    if probe.fetch_version is None:
        return Check("port", INFO, "127.0.0.1:8770", "未查詢")
    kind, payload = probe.fetch_version(BASE_URL + "/api/research/version")
    if kind == "closed":
        return Check("port", OK, "127.0.0.1:8770", "沒有程式在用，可以啟動")
    if kind == "json" and isinstance(payload, dict) and payload.get("workspace"):
        if _same_path(payload["workspace"], probe.repo):
            return Check("port", OK, "127.0.0.1:8770", "CatOS 已經從這個資料夾啟動")
        return Check("port", WARN, "127.0.0.1:8770", f"另一份 CatOS 正在用這個埠（{payload['workspace']}）",
                     "一台電腦只能跑一份；先到那個視窗按 Ctrl+C 停掉，再從這裡啟動。")
    return Check("port", WARN, "127.0.0.1:8770", "被其他程式占用", "關掉占用 8770 的程式再啟動；CatOS 不會替你停掉它。")


def check_timezone(probe):
    offset = probe.utc_offset if probe.utc_offset is not None else datetime.now().astimezone().utcoffset()
    if offset == TAIPEI_OFFSET:
        return Check("timezone", OK, "時區", "UTC+8")
    hours = (offset or timedelta(0)).total_seconds() / 3600
    return Check("timezone", WARN, "時區", f"這台電腦是 UTC{hours:+g}；CatOS 的日損切日（00:00）與每日調倉（08:05）固定用台北時間",
                 "可以照常使用，但介面與紀錄裡的「每日」時間都是 UTC+8，換算成你的當地時間再看。")


def run_checks(probe):
    checks = [check_platform(probe), check_python(probe), check_venv(probe), check_frontend(probe),
              check_line_endings(probe), check_market_data(probe), check_credentials(probe), check_alerts(probe)]
    checks += check_tasks(probe)
    checks += [check_port(probe), check_timezone(probe)]
    return checks


def list_tasks_powershell(run=subprocess.run):
    """Ask Windows which ``CatOS-*`` scheduled tasks exist. Read-only; None when it cannot answer."""
    try:
        done = run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _TASK_QUERY],
                   capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    text = (done.stdout or "").strip()
    if not text:
        return []
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return [value] if isinstance(value, dict) else value if isinstance(value, list) else None


def fetch_version(url, *, timeout=3.0):
    """One GET. ("json", body) from a CatOS, ("other", None) from anything else, ("closed", None) when nothing listens."""
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # fixed loopback URL
            body = response.read(65536)
    except urllib.error.HTTPError:
        return "other", None
    except urllib.error.URLError as exc:
        return ("closed", None) if isinstance(exc.reason, ConnectionRefusedError) else ("other", None)
    except (OSError, ValueError):
        return "other", None
    try:
        value = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return "other", None
    return ("json", value) if isinstance(value, dict) else ("other", None)


def render(checks):
    lines = ["CatOS 自裝檢查（只讀，不會改動任何東西）", ""]
    for check in checks:
        lines.append(f"{LABELS[check.status]} {check.title}：{check.detail}")
        if check.fix:
            lines.append(f"        怎麼處理：{check.fix}")
    counts = {status: sum(1 for check in checks if check.status == status) for status in (FAIL, WARN)}
    lines += ["", f"結果：{counts[FAIL]} 項失敗、{counts[WARN]} 項注意。"
              + ("先處理「失敗」的項目再啟動。" if counts[FAIL] else "沒有擋住啟動的問題，執行 start.bat 即可。")]
    return "\n".join(lines)


def main(argv=None, *, probe=None):
    parser = argparse.ArgumentParser(description="Read-only first-run check for a self-hosted CatOS.")
    parser.add_argument("--json", action="store_true", help="print the checks as JSON")
    parser.add_argument("--offline", action="store_true", help="skip the scheduled-task and port 8770 checks")
    args = parser.parse_args(argv)
    if probe is None:
        probe = Probe() if args.offline else Probe(list_tasks=list_tasks_powershell, fetch_version=fetch_version)
    checks = run_checks(probe)
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")  # a cp950 console must not crash on a character it lacks
    if args.json:
        print(json.dumps([asdict(check) for check in checks], ensure_ascii=False, indent=1))
    else:
        print(render(checks))
    return 2 if any(check.status == FAIL for check in checks) else 0


if __name__ == "__main__":
    sys.exit(main())
