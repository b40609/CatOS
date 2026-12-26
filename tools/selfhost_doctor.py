"""Read-only first-run check for someone installing CatOS on their own Windows computer.

It answers one question: "what on this computer still assumes the original author's
machine?" (the eleven items of the 2026-12-08 single-user inventory). Every check only
looks; nothing is created, changed, started or stopped.

- Credential files are checked for existence only. They are never opened.
- The scheduled tasks are read with ``Get-ScheduledTask``; none is registered or run.
- The port (8770 unless ``--port``) is probed with one GET of the version endpoint; nothing is bound.

Usage (repo root):
    .venv/Scripts/python.exe -B tools/selfhost_doctor.py [--json] [--offline] [--port PORT]

``--offline`` skips the two checks that leave this process (scheduled tasks, port).

Exit code: 0 nothing blocks a first start, 2 at least one check failed.

Standard library only, and no import of ``catos``: it must run before the virtual
environment exists.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEFAULT_PORT = 8770
TAIPEI_OFFSET = timedelta(hours=8)

OK, WARN, FAIL, INFO = "ok", "warn", "fail", "info"
LABELS = {OK: "[ OK ]", WARN: "[注意]", FAIL: "[失敗]", INFO: "[資訊]"}

# The portfolio's ten swaps and the three spot legs it trades (AGENTS.md, P8).
SWAPS = ("BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "LINK", "AVAX", "BNB", "TRX")
MARKET_DIRS = tuple(f"{coin}-USDT-SWAP" for coin in SWAPS) + ("BTC-USDT", "DOGE-USDT", "LINK-USDT")
FETCH_COMMAND = (r".venv\Scripts\python.exe -B tools\fetch_okx_multi_research.py "
                 r"--output-dir data\okx\btcdom-research --days 1825 "
                 r"--spot-ids BTC-USDT DOGE-USDT LINK-USDT --resume")
# catos_lite/ledger.py: fewer than 380 common days (six 4H bars each) falls back to the built-in sample.
MIN_DAYS, BARS_PER_DAY = 380, 6
SINGLE_KEY_ENV, PORTFOLIO_KEY_ENV = "CATOS_OKX_DEMO_CREDENTIALS", "CATOS_PORTFOLIO_DEMO_CREDENTIALS"
SCHEDULER_MODE_ENV, DAEMON_TASK = "CATOS_PORTFOLIO_SCHEDULER_MODE", "CatOS-Portfolio-Daemon"

# Windows Scheduled Tasks CatOS can register, with the command that registers each one.
# tests/test_selfhost_doctor.py keeps these names equal to the constants in the tools.
TASKS = {
    "CatOS-Portfolio-SoakGuard-10m": r".venv\Scripts\python.exe tools\portfolio_soak_guard.py --install-task",
    "CatOS-IntelRadar-Scan-5m": r".venv\Scripts\python.exe -m catos.intel_radar install-task",
    "CatOS-Shadow-ArchiveUpdate": r".venv\Scripts\python.exe tools\shadow_archive_update.py --install-task",
    "CatOS-Shadow-DailyTick": r".venv\Scripts\python.exe tools\shadow_daily_tick.py --install-task",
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
    port: int = DEFAULT_PORT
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


def _inside(path, folder):
    """True when ``path`` is ``folder`` or something in it. ``folder-old`` and ``folder - Copy`` are neither."""
    raw = str(path).strip().strip("\"'")
    if not raw:
        return False
    path, folder = _fold(os.path.normpath(raw)), _fold(os.path.normpath(str(folder)))
    return path == folder or path.startswith(folder + "\\")


def _action_points_here(action, repo):
    """Does one scheduled-task action run this checkout? Each field is judged on its own, never as joined text.

    A working directory elsewhere, or an interpreter from another checkout's ``.venv``, means elsewhere
    even when another field names this folder. Otherwise one field naming this folder is enough.
    """
    workdir = str(action.get("workdir") or "").strip().strip("\"'")
    execute = str(action.get("execute") or "").strip().strip("\"'")
    if workdir and not _inside(workdir, repo):
        return False
    venv = _fold(execute).partition("\\.venv\\")
    if venv[1] and not _same_path(venv[0], repo):
        return False
    arguments = str(action.get("arguments") or "")
    quoted = re.findall(r"\"([^\"]*)\"|'([^']*)'", arguments)
    bare = re.sub(r"\"[^\"]*\"|'[^']*'", " ", arguments).split()
    named = [workdir, execute, *bare, *(first or second for first, second in quoted)]
    return any(_inside(value, repo) for value in named)


def check_platform(probe):
    if probe.platform == "win32":
        return Check("platform", OK, "作業系統", "Windows")
    return Check("platform", FAIL, "作業系統", f"{probe.platform}：目前只支援 Windows",
                 "一鍵啟動、排程與這支自檢只支援 Windows，整套安裝沒有在別的系統驗證過；"
                 "請在 Windows 10／11 上安裝。")


def check_python(probe):
    found = ".".join(str(part) for part in probe.python_version)
    if tuple(probe.python_version[:2]) >= (3, 11):
        return Check("python", OK, "Python", found)
    return Check("python", FAIL, "Python", f"{found}：需要 3.11 以上",
                 "從 https://www.python.org/downloads/ 安裝 3.11 以上，再執行 start.bat。")


_LOCK_PIN_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;#]+)(?:\s*;\s*(.+))?$")


def _load_packaging_helpers():
    """Return (Marker, Version) from packaging or pip's vendored copy; (None, None) if unavailable."""
    try:
        from packaging.markers import Marker
        from packaging.version import Version
        return Marker, Version
    except Exception:
        try:
            from pip._vendor.packaging.markers import Marker
            from pip._vendor.packaging.version import Version
            return Marker, Version
        except Exception:
            return None, None


def _norm_pkg_name(name):
    return re.sub(r"[-_.]+", "-", name.strip()).lower()


def _installed_versions(site_packages):
    # A fast install can add dist-info without advancing the directory mtime.
    importlib.invalidate_caches()
    paths = {} if site_packages is None else {"path": [str(p) for p in site_packages]}
    installed = {}
    for found in importlib.metadata.distributions(**paths):
        if found.metadata["Name"]:
            installed[_norm_pkg_name(found.metadata["Name"])] = found.version
    return installed


def lockfile_missing_packages(lockfile, *, site_packages=None):
    """Exact ``name==version`` lockfile check with PEP 508 markers; fail closed (None) on any doubt.

    Returns ``[]`` only when every applicable line is strictly pinned and matches installed metadata.
    Returns ``None`` when unreadable, containing non-pinned syntax, conflicting duplicate pins, or
    an unevaluable environment marker so callers fall back to reinstalling.
    """
    try:
        lines = Path(lockfile).read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return None
    marker_cls, version_cls = _load_packaging_helpers()
    pins = {}
    for raw in lines:
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        match = _LOCK_PIN_RE.match(line)
        if not match:
            return None
        name, version, marker_text = match.group(1), match.group(2).strip(), match.group(3)
        if marker_text:
            if marker_cls is None:
                return None
            try:
                if not marker_cls(marker_text).evaluate():
                    continue
            except Exception:
                return None
        norm = _norm_pkg_name(name)
        if norm in pins and pins[norm] != version:
            return None
        pins[norm] = version
    installed = _installed_versions(site_packages)

    def _same_version(got, want):
        if got == want:
            return True
        if version_cls is not None:
            try:
                return version_cls(got) == version_cls(want)
            except Exception:
                return False
        return False

    missing = []
    for name, version in sorted(pins.items()):
        got = installed.get(name)
        if got is None:
            missing.append(f"{name} 沒裝")
        elif not _same_version(got, version):
            missing.append(f"{name} 版本是 {got}，要 {version}")
    return missing


def _missing_packages(repo):
    """Pinned requirements the ``.venv`` lacks or has in another version; None when unreadable.

    Prefers ``requirements-lock.txt`` when present (full pinned graph with markers). Falls back
    to ``requirements-http.txt`` traversal when only the top-level files are present.
    Only package metadata is read; nothing is imported or run from the environment.
    """
    lockfile = repo / "requirements-lock.txt"
    if lockfile.is_file():
        return lockfile_missing_packages(lockfile, site_packages=[repo / ".venv" / "Lib" / "site-packages"])
    pins, files, seen = {}, ["requirements-http.txt"], set()
    while files:
        name = files.pop()
        if name in seen:
            continue
        seen.add(name)
        try:
            lines = (repo / name).read_text(encoding="utf-8").splitlines()
        except (OSError, ValueError):
            return None
        for line in (raw.split("#", 1)[0].strip() for raw in lines):
            if line.startswith("-r "):
                files.append(line[3:].strip())
            elif "==" in line:
                package, _, version = line.partition("==")
                pins[_norm_pkg_name(package)] = version.strip()
    installed = _installed_versions([repo / ".venv" / "Lib" / "site-packages"])
    return [f"{name} {'沒裝' if name not in installed else '版本是 ' + installed[name] + '，要 ' + version}"
            for name, version in sorted(pins.items()) if installed.get(name) != version]


def check_venv(probe):
    python = probe.repo / ".venv" / "Scripts" / "python.exe"
    stamp = probe.repo / ".venv" / ".catos-requirements"
    req_name = "requirements-lock.txt" if (probe.repo / "requirements-lock.txt").is_file() else "requirements-http.txt"
    if not python.is_file():
        return Check("venv", WARN, "虛擬環境", "還沒有 .venv", "執行 start.bat，它會建立 .venv 並安裝套件。")
    if not stamp.is_file():  # start.bat writes it; a manual `pip install` does not, so look at the packages
        missing = _missing_packages(probe.repo)
        if missing is None:
            return Check("venv", WARN, "虛擬環境", f"讀不到或無法驗證 {req_name}，無法確認套件",
                         "確認這是完整的 git checkout。")
        if missing:
            return Check("venv", WARN, "虛擬環境", f".venv 在，但套件還沒裝完（{'、'.join(missing)}）",
                         rf"執行 start.bat，或 .venv\Scripts\python.exe -m pip install -r {req_name}。")
    return Check("venv", OK, "虛擬環境", ".venv 與套件已就緒")


def check_frontend(probe):
    if (probe.repo / "frontend" / "cat-os-vite" / "dist" / "index.html").is_file():
        return Check("frontend", OK, "介面", "已建置")
    if probe.which("npm.cmd") or probe.which("npm"):
        return Check("frontend", WARN, "介面", "還沒建置；找到 npm", "執行 start.bat，第一次會自動建置（約幾分鐘）。")
    return Check("frontend", FAIL, "介面", "還沒建置，也找不到 Node.js（npm）",
                 "從 https://nodejs.org/ 安裝 Node.js 22.12.0 以上，再執行 start.bat。")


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


def _data_rows(path):
    """Data rows of a CSV (lines after the header); -1 when the file is not there. Counts bytes only."""
    try:
        with path.open("rb") as handle:
            lines, last = 0, b"\n"
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                lines, last = lines + chunk.count(b"\n"), chunk[-1:]
            unfinished = int(last != b"\n")  # a final row without a line break still counts
    except OSError:
        return -1
    return max(0, lines - 1 + unfinished)


def check_market_data(probe):
    """What catos_lite/ledger.py MarketSeriesStore needs before it uses the archive instead of its sample."""
    override = probe.env("CATOS_LITE_DATA_DIR")
    root = Path(override) if override else probe.repo / "data" / "okx" / "btcdom-research"
    problems = []
    for name in MARKET_DIRS:
        swap = name.endswith("-SWAP")
        candles = _data_rows(root / name / "candles_4h.csv")
        funding = _data_rows(root / name / "funding_full.csv") if swap else 1
        if candles < 0:
            problems.append(f"{name} 沒有 K 線")
        elif candles < (MIN_DAYS * BARS_PER_DAY if swap else 1):
            problems.append(f"{name} 的 K 線只有 {candles} 列" + (f"（要 {MIN_DAYS} 天以上）" if swap else ""))
        elif funding < 1:
            problems.append(f"{name} 沒有資金費")
    if not problems:
        return Check("market_data", OK, "組合歷史資料", f"{len(MARKET_DIRS)} 個標的的 4H K 線與資金費都在")
    some = "、".join(problems[:4]) + ("…" if len(problems) > 4 else "")
    return Check("market_data", WARN, "組合歷史資料",
                 f"{len(problems)}/{len(MARKET_DIRS)} 個標的不完整（{some}）；資料不夠時四大策略的回測與 Paper 會改用"
                 f"內建 420 日合成樣本（不是真實行情），OKX 模擬盤的組合調倉會被擋下",
                 "資料夾被 git 忽略，要自己抓（OKX 公開端點，不用金鑰，約 5 年 4H K 線與資金費）：" + FETCH_COMMAND
                 + "。單幣研究與 local-sim 不受影響。")


@dataclass(frozen=True)
class KeySource:
    label: str
    path: Path
    kind: str  # "env" (an environment variable names it) or "home" (~/.catos)

    def exists(self):
        return self.path.exists()


def credential_sources(probe):
    """Every place a key file can live. Existence only: never opened."""
    home = probe.home_dir()
    sources = [KeySource(f"環境變數 {name} 指到的檔案", Path(probe.env(name)), "env")
               for name in (PORTFOLIO_KEY_ENV, SINGLE_KEY_ENV) if probe.env(name)]
    return [*sources,
            KeySource("~/.catos/okx-demo-portfolio.json", home / ".catos" / "okx-demo-portfolio.json", "home"),
            KeySource("~/.catos/okx-demo-portfolio.txt", home / ".catos" / "okx-demo-portfolio.txt", "home"),
            KeySource("~/.catos/okx-demo.json", home / ".catos" / "okx-demo.json", "home")]


def credential_plan(probe):
    """The one file each engine would load: {"single": KeySource, "portfolio": KeySource}.

    Same order as ``catos/okx_demo.py credentials_path()`` and ``catos_lite/okx_demo_broker.py
    resolve_credentials_path()``; tests/test_selfhost_doctor.py compares the three on every layout.
    An environment variable wins and is never backed up by another file.
    """
    by_label = {source.label: source for source in credential_sources(probe)}
    single = by_label.get(f"環境變數 {SINGLE_KEY_ENV} 指到的檔案") or by_label["~/.catos/okx-demo.json"]
    dedicated = [by_label["~/.catos/okx-demo-portfolio.json"], by_label["~/.catos/okx-demo-portfolio.txt"]]
    portfolio = by_label.get(f"環境變數 {PORTFOLIO_KEY_ENV} 指到的檔案")
    if portfolio is None:
        portfolio = next((source for source in dedicated if source.exists()),
                         single if single.exists() else dedicated[0])
    return {"single": single, "portfolio": portfolio}


def check_credentials(probe):
    plan = credential_plan(probe)
    engines = (("單幣 Bot", plan["single"]), ("四大策略組合", plan["portfolio"]))
    summary = "；".join(f"{engine}：{source.label}" if source.exists() else f"{engine}：沒有金鑰檔"
                        for engine, source in engines)
    folders = [source.label for _, source in engines if source.path.is_dir()]
    if folders:
        return Check("credentials", WARN, "OKX 模擬盤金鑰",
                     f"{'、'.join(dict.fromkeys(folders))}是資料夾，不是檔案；程式會選到它，讀取時失敗，也不會改找別處",
                     "在那個路徑放檔案（JSON）而不是資料夾，或把環境變數改成指向檔案。")
    dangling = [source.label for _, source in engines if source.kind == "env" and not source.exists()]
    if dangling:
        return Check("credentials", WARN, "OKX 模擬盤金鑰",
                     f"{'、'.join(dict.fromkeys(dangling))}不存在；設了環境變數就只認那個檔，不會改找 ~/.catos",
                     "把環境變數改成正確的路徑，或拿掉它改用預設位置 ~/.catos/okx-demo.json。")
    if not all(source.exists() for _, source in engines) and (probe.home_dir() / "Desktop" / "OKX_API.txt").exists():
        return Check("credentials", WARN, "OKX 模擬盤金鑰", f"{summary}；桌面的 OKX_API.txt 已不再讀取（2026-12-22 起）",
                     "自己把那個檔搬到 ~/.catos/okx-demo.json，內容不用改；桌面常被雲端硬碟同步，不適合放明文金鑰。")
    if not any(source.exists() for _, source in engines):
        return Check("credentials", INFO, "OKX 模擬盤金鑰", "沒有金鑰檔：研究、回測、local-sim 與 Paper 都能用，OKX 模擬盤不能",
                     "要接 OKX 模擬盤時，在 OKX 建一把模擬盤專用金鑰（不開提幣），自己存成 ~/.catos/okx-demo.json。"
                     "不要把金鑰貼給任何 AI Agent。")
    return Check("credentials", OK, "OKX 模擬盤金鑰", f"{summary}（只確認檔案存在，沒有開啟）")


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
    checks = []
    for name, install in TASKS.items():
        row = by_name.get(name)
        if row is None:
            continue
        actions = row.get("actions")
        actions = [actions] if isinstance(actions, dict) else (actions or [])
        actions = [action for action in actions if isinstance(action, dict)]
        state = f"{row.get('logon') or '?'}／{row.get('state') or '?'}"
        if not actions or not all(_action_points_here(action, probe.repo) for action in actions):
            checks.append(Check(f"task:{name}", WARN, name, f"已註冊，但指向別的資料夾（{state}）；它跑的不是這份程式",
                                "在這個資料夾重新註冊：" + install))
        elif str(row.get("state") or "").lower() == "disabled":
            checks.append(Check(f"task:{name}", WARN, name, f"指向這個資料夾，但已停用（{state}），不會執行",
                                "要用就在「工作排程器」啟用它；不用可以不管。"))
        elif name == DAEMON_TASK and probe.env(SCHEDULER_MODE_ENV).strip().lower() != "external":
            checks.append(Check(f"task:{name}", WARN, name,
                                f"指向這個資料夾（{state}），但這裡看不到 {SCHEDULER_MODE_ENV}=external；"
                                "8770 用預設模式啟動時會自己排程並占住鎖，這個排程一啟動就結束（結束碼 3）",
                                f"兩者只能擇一：用這個排程就先設 {SCHEDULER_MODE_ENV}=external 再執行 start.bat，"
                                "不用就在「工作排程器」把它停用。"))
        else:
            checks.append(Check(f"task:{name}", OK, name, f"指向這個資料夾（{state}）"))
    return checks


def check_port(probe):
    title = f"127.0.0.1:{probe.port}"
    if probe.fetch_version is None:
        return Check("port", INFO, title, "未查詢")
    kind, payload = probe.fetch_version(f"http://{title}/api/research/version")
    if kind == "closed":
        return Check("port", OK, title, "沒有程式在用，可以啟動")
    if kind == "json" and isinstance(payload, dict) and payload.get("workspace"):
        if _same_path(payload["workspace"], probe.repo):
            return Check("port", OK, title, "CatOS 已經從這個資料夾啟動")
        return Check("port", WARN, title, f"另一份 CatOS 正在用這個埠（{payload['workspace']}）",
                     "一台電腦只能跑一份；先到那個視窗按 Ctrl+C 停掉，再從這裡啟動。")
    other = probe.port + 1 if probe.port < 65535 else DEFAULT_PORT
    return Check("port", WARN, title, "被其他程式占用",
                 f"關掉占用它的程式，或換一個埠啟動：start.bat -Port {other}。CatOS 不會替你停掉它。")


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
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # loopback: never through a proxy
    try:
        with direct.open(request, timeout=timeout) as response:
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
    parser.add_argument("--offline", action="store_true", help="skip the scheduled-task and port checks")
    parser.add_argument("--port", type=int, choices=range(1024, 65536), metavar="PORT", default=DEFAULT_PORT,
                        help=f"port CatOS uses on this computer (default {DEFAULT_PORT})")
    args = parser.parse_args(argv)
    if probe is None:
        probe = (Probe(port=args.port) if args.offline
                 else Probe(port=args.port, list_tasks=list_tasks_powershell, fetch_version=fetch_version))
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
