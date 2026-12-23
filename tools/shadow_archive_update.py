"""Keep the local OKX archive (``data/okx/btcdom-research``) current for the shadow-follow engine.

``fetch_okx_multi_research.py`` builds the five-year archive from scratch (about 1,800 requests). This tool
only appends what is missing at the end: 4H candles up to the last closed bar and every settled funding rate,
about 25 requests a day. It uses two public GET endpoints (history-candles, funding-rate-history), no API key,
and never touches an account, an order or the shadow ledger.

- Existing rows are never changed. The last day is fetched again and must match, otherwise nothing is written.
- All instruments are fetched and checked first, then written. A run that dies while writing is repaired by
  the next one: the manifest lists the hashes before and after, so both versions of a file are recognised.
- The five spot folders are kept in step when they exist, because the Paper portfolio reads them too.

    .venv/Scripts/python.exe  -B tools/shadow_archive_update.py              # now, up to the last closed 4H bar
    .venv/Scripts/pythonw.exe -B tools/shadow_archive_update.py --daily      # scheduled: once per UTC day
    .venv/Scripts/python.exe  -B tools/shadow_archive_update.py --install-task --logon-type interactive|s4u
    .venv/Scripts/python.exe  -B tools/shadow_archive_update.py --install-task --print-only

The task runs every 30 minutes, and ``--daily`` stops without any request once the day that ended at 00:00 UTC
is in the archive. That gives retries and catch-up after a shutdown without a fixed clock time.

State: ``outputs/shadow-archive-update/`` (``last_check.json``, ``alerts.jsonl``, ``errors.log``).
Exit code: 0 current or updated, 2 behind or the archive needs a person, 1 this tool itself failed.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback

REPO = Path(__file__).resolve().parents[1]
for _entry in (str(REPO), str(Path(__file__).resolve().parent)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import demo_bot_notify as notifier
import fetch_okx_multi_research as okx

from catos_lite.process_lock import SingleInstanceLock

SWAPS = okx.DEFAULT_SWAPS
SPOTS = ("BTC-USDT", "ETH-USDT", "XRP-USDT", "DOGE-USDT", "LINK-USDT")
CANDLES = "candles_4h.csv"
FUNDING = "funding_full.csv"
HOUR_MS = 3_600_000
H4_MS = 4 * HOUR_MS
H8_MS = 8 * HOUR_MS
DAY_MS = 24 * HOUR_MS
OVERLAP_BARS = 6
ALERT_AFTER_MS = 2 * HOUR_MS
WRITE_TRIES = 20
WRITE_WAIT_S = 0.25

STATE_DIR = REPO / "outputs" / "shadow-archive-update"
TASK_NAME = "CatOS-Shadow-ArchiveUpdate"
TASK_COMMAND = r"tools\shadow_archive_update.py --daily"
TASK_INTERVAL_MINUTES = 30
TITLE = "CatOS 影子跟跑歷史行情"


class ArchiveError(RuntimeError):
    """The archive on disk cannot be continued; retrying does not help."""


@dataclass
class Series:
    """One instrument as it is on disk. ``funding`` is None for spot."""

    inst_id: str
    folder: Path
    manifest: dict
    candles: str
    funding: str | None
    last_open_ms: int
    last_funding_ms: int | None  # rounded to the hour
    tail_candles: dict[int, tuple[Decimal, ...]]
    tail_funding: dict[int, Decimal]

    def covers(self, ts_ms: int) -> bool:
        """Every bar closed by ``ts_ms`` and every 8H settlement up to and including it is present."""
        funding_ok = self.last_funding_ms is None or self.last_funding_ms >= ts_ms // H8_MS * H8_MS
        return self.last_open_ms + H4_MS >= ts_ms and funding_ok


def _hour(ts_ms: int) -> int:
    """Archived settlements can carry some seconds of jitter."""
    return (ts_ms + HOUR_MS // 2) // HOUR_MS * HOUR_MS


def default_archive_dir() -> Path:
    return Path(os.environ.get("CATOS_LITE_DATA_DIR") or REPO / "data" / "okx" / "btcdom-research")


def read_instrument(root: Path, inst_id: str) -> Series:
    folder = root / inst_id
    texts: dict[str, str] = {}
    try:
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        known = [manifest["files"], manifest.get("previous_files") or {}]
        for name in (CANDLES, FUNDING) if inst_id.endswith("-SWAP") else (CANDLES,):
            raw = (folder / name).read_bytes()
            if okx.sha256_bytes(raw) not in {files.get(name) for files in known}:
                raise ArchiveError(f"{inst_id}/{name} 的內容與 manifest 不符")
            texts[name] = raw.decode("utf-8")
        candles = [line.split(",") for line in texts[CANDLES].splitlines()[1:]]
        funding = [line.split(",") for line in texts.get(FUNDING, "").splitlines()[1:]]
        return Series(
            inst_id=inst_id,
            folder=folder,
            manifest=manifest,
            candles=texts[CANDLES],
            funding=texts.get(FUNDING),
            last_open_ms=int(candles[-1][0]),
            last_funding_ms=_hour(int(funding[-1][0])) if FUNDING in texts else None,
            tail_candles={int(r[0]): tuple(Decimal(v) for v in r[1:5]) for r in candles[-OVERLAP_BARS:]},
            # Monthly files may round differently from the API, so only API rows are compared again.
            tail_funding={_hour(int(r[0])): Decimal(r[1]) for r in funding[-3:] if r[2] == "funding_history_api"},
        )
    except (OSError, ValueError, KeyError, IndexError, TypeError, ArithmeticError) as exc:
        raise ArchiveError(f"{inst_id} 讀不到或不完整（{type(exc).__name__}: {exc}）") from exc


def new_candles(client: okx.PacedClient, series: Series, end_ms: int) -> list[tuple]:
    rows, _ = okx.fetch_candles_resumable(client, series.inst_id, "4H", min(series.tail_candles), end_ms, None)
    got = {row[0]: row for row in rows}
    for ts, old in series.tail_candles.items():
        if ts in got and tuple(Decimal(v) for v in got[ts][1:5]) != old:
            raise ArchiveError(f"{series.inst_id} 的既有 K 線 {okx.utc_iso(ts)} 與 OKX 現在的數值不同")
    want = list(range(series.last_open_ms + H4_MS, end_ms, H4_MS))
    missing = [ts for ts in [*series.tail_candles, *want] if ts not in got]
    if missing:
        raise okx.FetchError(f"candles_missing: {series.inst_id} {okx.utc_iso(missing[0])}")
    return [got[ts] for ts in want]


def new_funding(client: okx.PacedClient, series: Series, end_ms: int) -> list[tuple[int, str, str]]:
    """Settlements after the last archived one, including the one exactly at ``end_ms``."""
    got: dict[int, tuple[int, str]] = {}
    cursor = end_ms + H4_MS  # only settled rates are listed, so this is "everything so far"
    while cursor > series.last_funding_ms:
        page = client.get_api(
            okx.FUNDING_PATH, {"instId": series.inst_id, "after": str(cursor), "limit": str(okx.PAGE_LIMIT)}
        )
        if not page:
            break
        times = [int(item["fundingTime"]) for item in page]
        if any(ts >= cursor for ts in times) or times != sorted(set(times), reverse=True):
            raise okx.FetchError(f"funding_pagination_unexpected: {series.inst_id}")
        for ts, item in zip(times, page):
            rate = okx._valid_rate(str(item.get("realizedRate") or item.get("fundingRate")), "funding_rate")
            got[_hour(ts)] = (ts, rate)
        cursor = times[-1]
    for ts, old in series.tail_funding.items():
        if ts in got and Decimal(got[ts][1]) != old:
            raise ArchiveError(f"{series.inst_id} 的既有資金費 {okx.utc_iso(ts)} 與 OKX 現在的數值不同")
    first = (series.last_funding_ms // H8_MS + 1) * H8_MS
    missing = [ts for ts in range(first, end_ms + 1, H8_MS) if ts not in got]
    if missing and got and min(got) > missing[0]:
        raise ArchiveError(f"{series.inst_id} 停更太久，OKX 已不提供 {okx.utc_iso(missing[0])} 的資金費")
    if missing:
        raise okx.FetchError(f"funding_missing: {series.inst_id} {okx.utc_iso(missing[0])}")
    return [(*got[ts], "funding_history_api") for ts in sorted(got) if ts > series.last_funding_ms]


def _write(path: Path, text: str) -> None:
    """Atomic replace; on Windows it is refused for the moment another process has the file open."""
    for attempt in range(WRITE_TRIES):
        try:
            return okx._atomic_write_text(path, text)
        except PermissionError:
            if attempt == WRITE_TRIES - 1:
                raise
            time.sleep(WRITE_WAIT_S)


def _appended(text: str, rows: list[tuple]) -> str:
    return text + "".join(",".join(str(v) for v in row) + "\n" for row in rows)


def write_instrument(series: Series, candles: list[tuple], funding: list[tuple], end_ms: int) -> None:
    texts = {CANDLES: _appended(series.candles, candles)}
    old = {CANDLES: series.candles}
    manifest = dict(series.manifest, end_ms=end_ms, end_utc=okx.utc_iso(end_ms), bars=texts[CANDLES].count("\n") - 1)
    if series.funding is not None:
        old[FUNDING] = series.funding
        texts[FUNDING] = _appended(series.funding, funding)
        events = texts[FUNDING].count("\n") - 1
        expected = max(1, (end_ms - int(manifest["actual_start_ms"])) // H8_MS)
        last_ms = funding[-1][0] if funding else series.last_funding_ms
        manifest["funding"] = dict(
            manifest.get("funding") or {},
            events=events,
            expected_8h_events=expected,
            coverage_pct=round(events / expected * 100.0, 2),
            last_ms=last_ms,
            last_utc=okx.utc_iso(last_ms),
        )
    manifest["previous_files"] = {name: okx.sha256_bytes(text.encode("utf-8")) for name, text in old.items()}
    manifest["files"] = dict(
        manifest["files"], **{name: okx.sha256_bytes(text.encode("utf-8")) for name, text in texts.items()}
    )
    # The manifest goes first: whatever is on disk afterwards is either the old or the new version of each file.
    _write(series.folder / "manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    for name in reversed(texts):
        _write(series.folder / name, texts[name])


def update(root: Path, client: okx.PacedClient, now_ms: int, *, daily: bool) -> dict:
    """Append what is missing. Returns the outcome; raises nothing that a later run could solve by itself."""
    end_ms = now_ms // H4_MS * H4_MS
    out: dict = {"status": "current", "error": None, "covered_midnight_ms": None, "archive_end_ms": None, "updated": []}
    names = [*SWAPS, *(s for s in SPOTS if (root / s).is_dir())]

    def survey() -> list[Series]:
        found = [read_instrument(root, name) for name in names]
        out["archive_end_ms"] = min(s.last_open_ms + H4_MS for s in found)
        whole = min(out["archive_end_ms"], *(s.last_funding_ms for s in found if s.last_funding_ms is not None))
        out["covered_midnight_ms"] = whole // DAY_MS * DAY_MS
        return found

    try:
        series = survey()
        if all(s.covers(now_ms // DAY_MS * DAY_MS if daily else end_ms) for s in series):
            return out
        behind = [s for s in series if not s.covers(end_ms)]
        fetched = [
            (s, new_candles(client, s, end_ms), new_funding(client, s, end_ms) if s.funding is not None else [])
            for s in behind
        ]
        for s, candles, funding in fetched:
            write_instrument(s, candles, funding, end_ms)
            out["updated"].append(s.inst_id)
        survey()
        out["status"] = "updated"
    except ArchiveError as exc:
        out.update(status="needs_refetch", error=str(exc))
    except (okx.FetchError, OSError, json.JSONDecodeError) as exc:
        out.update(status="behind", error=f"{type(exc).__name__}: {exc}"[:400])
    return out


def problem(out: dict, now_ms: int) -> tuple[str, str] | None:
    """``(key, message)`` worth telling the owner, or None. One failed try is not: the next is 30 minutes away."""
    effect = "影子跟跑的槽位會一直 blocked，60 天不會往前算。"
    if out["status"] == "needs_refetch":
        return "archive_needs_refetch", (
            f"歷史行情無法自動接續：{out['error']}。沒有改動任何檔案。{effect}"
            "處理：把 data/okx/btcdom-research 改名備份，再用 tools/fetch_okx_multi_research.py 整包重抓。"
        )
    if out["status"] == "behind" and out["covered_midnight_ms"] is not None:
        if now_ms - (out["covered_midnight_ms"] + DAY_MS) >= ALERT_AFTER_MS:
            return "archive_behind", (
                f"歷史行情只完整到 {okx.utc_iso(out['covered_midnight_ms'])}，更新一直失敗（{out['error']}）。{effect}"
                f"每 {TASK_INTERVAL_MINUTES} 分鐘會自動重試。"
            )
    return None


def silent(title: str, body: str) -> dict:
    return {"ok": False, "final": True, "detail": "no_notify"}


def run_once(
    *,
    root: Path,
    state_dir: Path = STATE_DIR,
    now_ms: int | None = None,
    daily: bool = False,
    client: okx.PacedClient | None = None,
    local=silent,
    remote=silent,
) -> dict:
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    client = okx.PacedClient() if client is None else client
    state_dir.mkdir(parents=True, exist_ok=True)
    lock = SingleInstanceLock(state_dir / "update.lock")
    if not lock.acquire(purpose="shadow_archive_update"):
        return {"status": "busy", "error": None, "requests": 0}
    try:
        out = update(root, client, now_ms, daily=daily)
        out["requests"] = client.requests
        out["checked_at_utc"] = okx.utc_iso(now_ms)
        for name in ("covered_midnight", "archive_end"):
            out[f"{name}_utc"] = None if out[f"{name}_ms"] is None else okx.utc_iso(out[f"{name}_ms"])
        told = problem(out, now_ms)
        notifier.settle(state_dir, {told[0]} if told else set(), now_ms, remote=remote)
        if told:
            notifier.deliver(state_dir, told[0], TITLE, told[1], now_ms, local=local, remote=remote)
        notifier.save(state_dir / "last_check.json", out)
        return out
    finally:
        lock.release()


def build_install_task_ps(
    repo: Path = REPO, *, task_name: str = TASK_NAME, command: str = TASK_COMMAND, logon_type: str = "interactive"
) -> str:
    """One-line PowerShell registering the windowless task (same pattern as the soak guard and the daemon)."""
    if logon_type not in ("interactive", "s4u"):
        raise ValueError(f"unsupported logon_type: {logon_type}")
    repo_s = str(Path(repo).resolve()).replace("'", "''")
    pyw = str(Path(repo).resolve() / ".venv" / "Scripts" / "pythonw.exe").replace("'", "''")
    tn = task_name.replace("'", "''")
    s4u = logon_type == "s4u"
    first = "-AtStartup" if s4u else "-AtLogOn -User $env:USERNAME"
    return (
        "$ErrorActionPreference = 'Stop'; "
        f"$a = New-ScheduledTaskAction -Execute '{pyw}' "
        f"-Argument '-B {command}' -WorkingDirectory '{repo_s}'; "
        f"$t1 = New-ScheduledTaskTrigger {first}; "
        "$t2 = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) "
        f"-RepetitionInterval (New-TimeSpan -Minutes {TASK_INTERVAL_MINUTES}) "
        "-RepetitionDuration (New-TimeSpan -Days 3650); "
        # Nothing here needs elevation, so unlike the other tasks S4U also runs with the limited token.
        f"$p = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType {'S4U' if s4u else 'Interactive'} "
        "-RunLevel Limited; "
        "$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable "
        "-MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 25); "
        f"Register-ScheduledTask -TaskName '{tn}' -Action $a -Trigger @($t1, $t2) -Principal $p -Settings $s -Force "
        "| Out-Null; "
        f"$i = Get-ScheduledTask -TaskName '{tn}'; Write-Output ($i.TaskName + '|' + $i.Principal.LogonType + '|' + $i.State)"
    )


def install_task(logon_type: str, *, task_name: str = TASK_NAME, command: str = TASK_COMMAND) -> int:
    script = build_install_task_ps(task_name=task_name, command=command, logon_type=logon_type)
    done = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True, text=True, errors="replace", timeout=60, check=False,
    )
    answer = (done.stdout or "").strip()
    if done.returncode == 0 and answer.lower().startswith(f"{task_name}|{logon_type}|".lower()):
        print(answer)
        return 0
    print((done.stderr or answer or "no_output").strip()[-1500:])
    if logon_type == "s4u":
        print("s4u 排程要在「以系統管理員身分執行」的 PowerShell 註冊。")
    return 2


def log_error(state_dir: Path) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    with (state_dir / "errors.log").open("a", encoding="utf-8") as handle:
        handle.write(datetime.now(UTC).isoformat() + "\n" + traceback.format_exc() + "\n")


def own_failure(state_dir: Path, local, remote, *, title: str = TITLE) -> int:
    kind = (sys.exc_info()[0] or Exception).__name__
    log_error(state_dir)
    notifier.deliver(
        state_dir, "tool_failed", title, f"排程工具自己出錯（{kind}），內容在 {state_dir / 'errors.log'}。",
        int(time.time() * 1000), local=local, remote=remote,
    )
    return 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Append new OKX public candles and funding to the shadow-follow archive")
    ap.add_argument("--data-dir", type=Path, default=None, help="archive folder (default data/okx/btcdom-research)")
    ap.add_argument("--state-dir", type=Path, default=STATE_DIR)
    ap.add_argument("--daily", action="store_true", help="scheduled mode: once per UTC day, alerts when it stays behind")
    ap.add_argument("--no-notify", action="store_true", help="with --daily: record the state only")
    ap.add_argument("--install-task", action="store_true", help="register or update the Windows scheduled task and exit")
    ap.add_argument("--logon-type", choices=("interactive", "s4u"), default="interactive")
    ap.add_argument("--print-only", action="store_true", help="with --install-task: print the command, register nothing")
    args = ap.parse_args(argv)

    if args.install_task:
        if args.print_only:
            print(build_install_task_ps(logon_type=args.logon_type))
            return 0
        return install_task(args.logon_type)

    root = args.data_dir or default_archive_dir()
    speak = args.daily and not args.no_notify
    local, remote = (notifier.toast, notifier.external) if speak else (silent, silent)
    try:
        out = run_once(root=root, state_dir=args.state_dir, daily=args.daily, local=local, remote=remote)
    except Exception:  # noqa: BLE001 - a windowless task has nowhere else to show this
        return own_failure(args.state_dir, local, remote)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["status"] in ("current", "updated", "busy") else 2


if __name__ == "__main__":
    sys.exit(main())
