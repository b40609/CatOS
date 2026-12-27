"""External watchdog, daily 08:10 attestation ledger, implementation-shortfall tracker & canary promotion notifier for CatOS portfolio demo.

Design principles (Move 37+ / R2 + R6):
- Zero modifications to ``catos_lite/`` trading core; read-only against ``127.0.0.1:8770`` APIs.
- Never reads or prints credentials, never submits orders, never auto-upgrades leverage (1.0x -> 1.5x -> 2.0x
  always requires operator decision; this guard only notifies when a gate is satisfied).
- Respects ``outputs/core-portfolio/dev-pause.lock`` so frontend dev restarts never fight the watchdog.
- Appends one hash-chained daily attestation record per Taipei day into ``soak_attestations.jsonl`` with
  6 hard invariants (including execution implementation-shortfall fee/chase telemetry and honest catch-up delay).

Usage:
    .venv/Scripts/pythonw.exe tools/portfolio_soak_guard.py [--once] [--no-autostart] [--no-notify]
    .venv/Scripts/python.exe  tools/portfolio_soak_guard.py --dev-pause 20
    .venv/Scripts/python.exe  tools/portfolio_soak_guard.py --dev-resume
    .venv/Scripts/python.exe  tools/portfolio_soak_guard.py --verify-chain
    .venv/Scripts/python.exe  tools/portfolio_soak_guard.py --install-task [--soak-start-day YYYY-MM-DD] --logon-type interactive|s4u

Exit code:
    0  healthy (or maintenance paused / within normal retry window)
    2  one or more problems detected
    1  internal guard error (recorded to errors.log and announced)
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import socket
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

REPO = Path(__file__).resolve().parents[1]
for _p in (str(REPO), str(Path(__file__).resolve().parent)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import demo_bot_notify as notifier  # standard library only

D = Decimal
ZERO = D("0")
TPE = timezone(timedelta(hours=8))

DEFAULT_BASE_URL = "http://127.0.0.1:8770"
DEFAULT_PORTFOLIO_DIR = REPO / "outputs" / "core-portfolio"
DEFAULT_STATE_DIR = REPO / "outputs" / "portfolio-soak-guard"
DEFAULT_ATTESTATIONS = DEFAULT_PORTFOLIO_DIR / "soak_attestations.jsonl"
DEFAULT_DEV_PAUSE = DEFAULT_PORTFOLIO_DIR / "dev-pause.lock"
DEFAULT_SOAK_START_DAY = "2026-12-04"
DEFAULT_NEW_ENGINE_START_DAY = "2026-12-06"

DAILY_RUN_HOUR = 8
DAILY_RUN_MINUTE = 5
ATTEST_OPEN_MINUTE = 10      # 08:10 Taipei
RETRY_GRACE_HOUR = 9
RETRY_GRACE_MINUTE = 5       # 09:05 Taipei (covers 4 retries x 15m from 08:05)
MONITOR_MAX_AGE_S = 900      # 15 minutes
MAX_AUTOSTARTS_24H = 3
AUTOSTART_COOLDOWN_S = 600   # 10 minutes
MAX_AVG_FEE_BPS = D("15")    # OKX LV1 taker is 5 bps; > 15 bps flags fee/currency anomaly
NEAR_FILL_WINDOW_MINUTES = 15.0
DEV_PAUSE_DEFAULT_EXPIRE_H = 4
TASK_NAME = "CatOS-Portfolio-SoakGuard-10m"
# 2026-12-07 Phase B: external scheduler mode (standalone catos_lite.portfolio_daemon).
DAEMON_HEARTBEAT_MAX_AGE_S = 120     # the daemon beats every 10 s; > 2 minutes silent = stale or down
EXEC_DEFER_MAX_S = 900               # a rebalance holding the exec lock defers the check for up to 15 minutes
DAEMON_RECOVER_TITLE = "CatOS 組合排程行程已自動拉起"
DIRECTIONAL_IDS = ("core_tsmom_1d", "donchian_ens_9", "xsmom_14d_stagger7")

ALERT_TITLE = "CatOS 模擬盤守護：需要你看一下"
SELF_TITLE = "CatOS 模擬盤守護程式發生錯誤"
PROMO_TITLE = "CatOS 模擬盤達標通知"
RECOVER_TITLE = "CatOS 8770 服務已自動拉起"
_DETACHED_PROCS: list[subprocess.Popen[Any]] = []


def _d(val: Any, default: Decimal = ZERO) -> Decimal:
    try:
        if val is None or val == "":
            return default
        return D(str(val))
    except (ArithmeticError, ValueError, TypeError):
        return default


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        text = str(ts).strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    except (TypeError, ValueError):
        return None


def _taipei_day(dt: datetime) -> str:
    return dt.astimezone(TPE).strftime("%Y-%m-%d")


def _validate_soak_day(day_str: str) -> str:
    text = str(day_str).strip()
    try:
        parsed = datetime.strptime(text, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError(f"invalid soak_start_day (expected YYYY-MM-DD): {day_str!r}") from exc
    if parsed.strftime("%Y-%m-%d") != text:
        raise ValueError(f"invalid soak_start_day (expected YYYY-MM-DD): {day_str!r}")
    return text


def _day_num(day_str: str, start_day: str) -> int:
    d0 = datetime.strptime(start_day, "%Y-%m-%d").date()
    d1 = datetime.strptime(day_str, "%Y-%m-%d").date()
    return (d1 - d0).days + 1


def _canonical_hash(record_without_hash: dict[str, Any]) -> str:
    payload = json.dumps(record_without_hash, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def load_attestations(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            if isinstance(obj, dict):
                rows.append(obj)
        except ValueError:
            continue
    return rows


def inspect_attestation_chain(path: Path) -> dict[str, Any]:
    """Strictly parse every non-blank line and verify hash-chain integrity of ``soak_attestations.jsonl``."""
    if not path.is_file():
        return {
            "exists": False,
            "empty": True,
            "rows": 0,
            "unparseable_lines": 0,
            "latest_day": None,
            "valid_rows": [],
            "errors": ["attestation file does not exist (no evidence yet)"],
        }
    raw_lines = path.read_text(encoding="utf-8").splitlines()
    errors: list[str] = []
    valid_rows: list[dict[str, Any]] = []
    expected_prev = "GENESIS"
    seen_days: set[str] = set()
    unparseable = 0
    non_blank = 0

    for line_no, raw in enumerate(raw_lines, start=1):
        stripped = raw.strip()
        if not stripped:
            continue
        non_blank += 1
        try:
            obj = json.loads(stripped)
        except ValueError as exc:
            unparseable += 1
            errors.append(f"line {line_no}: unparseable JSON ({exc})")
            expected_prev = "<BROKEN_JSON_LINE>"
            continue
        if not isinstance(obj, dict):
            unparseable += 1
            errors.append(f"line {line_no}: expected JSON object, got {type(obj).__name__}")
            expected_prev = "<BROKEN_JSON_LINE>"
            continue

        day = str(obj.get("taipei_day") or "")
        if not day:
            errors.append(f"line {line_no}: missing taipei_day")
        elif day in seen_days:
            errors.append(f"line {line_no}: duplicate taipei_day {day}")
        else:
            seen_days.add(day)

        prev = str(obj.get("prev_sha256") or "")
        if prev != expected_prev:
            errors.append(f"line {line_no}: prev_sha256 mismatch ({prev} != {expected_prev})")
        given_hash = str(obj.get("sha256") or "")
        body = {k: v for k, v in obj.items() if k != "sha256"}
        calc = _canonical_hash(body)
        if not given_hash or given_hash != calc:
            errors.append(f"line {line_no}: sha256 mismatch ({given_hash} != {calc})")
        expected_prev = given_hash or "<MISSING_SHA256>"
        valid_rows.append(obj)

    empty = non_blank == 0
    if empty:
        errors.append("attestation file is empty (no evidence yet)")

    return {
        "exists": True,
        "empty": empty,
        "rows": len(valid_rows),
        "unparseable_lines": unparseable,
        "latest_day": valid_rows[-1].get("taipei_day") if valid_rows else None,
        "valid_rows": valid_rows,
        "errors": errors,
    }


def verify_attestation_chain(path: Path, *, allow_empty: bool = True) -> tuple[bool, list[str]]:
    """Verify strict line-by-line JSON & hash-chain integrity of ``soak_attestations.jsonl``."""
    info = inspect_attestation_chain(path)
    if info["empty"] and info["unparseable_lines"] == 0:
        if allow_empty:
            return True, []
        return False, list(info["errors"])
    return len(info["errors"]) == 0, list(info["errors"])


def append_attestation(path: Path, record: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    """Idempotently append one hash-chained attestation per Taipei day. Returns (written, final_row)."""
    rows = load_attestations(path)
    day = str(record["taipei_day"])
    for existing in rows:
        if existing.get("taipei_day") == day:
            return False, existing
    prev_hash = str(rows[-1]["sha256"]) if rows and rows[-1].get("sha256") else "GENESIS"
    body = dict(record, prev_sha256=prev_hash)
    body.pop("sha256", None)
    row = dict(body, sha256=_canonical_hash(body))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return True, row


def compute_clean_streak(rows: list[dict[str, Any]], *, min_day: str | None = None) -> int:
    """Count consecutive trailing passing days (calendar-adjacent) in the attestation ledger."""
    filtered = [r for r in rows if not min_day or str(r.get("taipei_day") or "") >= min_day]
    if not filtered:
        return 0
    streak = 0
    prev_date = None
    for row in reversed(filtered):
        if not row.get("all_passed"):
            break
        try:
            cur_date = datetime.strptime(str(row["taipei_day"]), "%Y-%m-%d").date()
        except (KeyError, ValueError):
            break
        if prev_date is not None and (prev_date - cur_date).days != 1:
            break
        streak += 1
        prev_date = cur_date
    return streak


def compute_multiplier_streak(rows: list[dict[str, Any]], target_mult: Decimal) -> int:
    """Count consecutive trailing passing days where all running directional strategies used >= target_mult."""
    streak = 0
    prev_date = None
    for row in reversed(rows):
        if not row.get("all_passed"):
            break
        mults = row.get("active_multipliers") or {}
        if not mults:
            break
        if not all(_d(v) == target_mult for v in mults.values()):
            break
        try:
            cur_date = datetime.strptime(str(row["taipei_day"]), "%Y-%m-%d").date()
        except (KeyError, ValueError):
            break
        if prev_date is not None and (prev_date - cur_date).days != 1:
            break
        streak += 1
        prev_date = cur_date
    return streak


def read_dev_pause(path: Path, now_utc: datetime) -> dict[str, Any]:
    """Check maintenance pause lock created by frontend dev sessions to avoid port-restart races."""
    if not path.is_file():
        return {"active": False, "expired": False, "reason": ""}
    try:
        raw = path.read_text(encoding="utf-8").strip()
        info = json.loads(raw) if raw.startswith("{") else {"note": raw}
    except (OSError, ValueError):
        info = {}
    until = _parse_iso(info.get("until_utc"))
    if until is None:
        try:
            mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
            until = mtime + timedelta(hours=DEV_PAUSE_DEFAULT_EXPIRE_H)
        except OSError:
            return {"active": False, "expired": False, "reason": ""}
    if now_utc <= until:
        return {
            "active": True,
            "expired": False,
            "until_utc": until.isoformat(),
            "reason": str(info.get("note") or "dev_maintenance"),
        }
    return {
        "active": False,
        "expired": True,
        "until_utc": until.isoformat(),
        "reason": "dev_pause_lock_expired",
    }


def write_dev_pause(path: Path, minutes: int, note: str = "frontend_dev_restart") -> dict[str, Any]:
    now = datetime.now(UTC)
    until = now + timedelta(minutes=max(1, minutes))
    payload = {"created_at_utc": now.isoformat(), "until_utc": until.isoformat(), "note": note}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload


def _http_get_json(url: str, timeout: float = 8.0) -> dict[str, Any]:
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _tcp_port_open(host: str, port: int, timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _autostart_server(
    repo: Path,
    state_dir: Path,
    base_url: str,
    *,
    launch_cmd: list[str] | None = None,
    wait_timeout_s: float = 20.0,
) -> dict[str, Any]:
    """Start CatOS workspace_api cleanly in the background (never kills any unknown port owner)."""
    parsed = urlparse(base_url)
    host = parsed.hostname or "127.0.0.1"
    port = int(parsed.port or 8770)
    if _tcp_port_open(host, port):
        return {"ok": False, "reason": "port_occupied_by_non_catos"}

    pythonw = repo / ".venv" / "Scripts" / "pythonw.exe"
    exe = pythonw if pythonw.is_file() else Path(sys.executable)
    cmd = list(launch_cmd) if launch_cmd is not None else [str(exe), "-B", "-m", "catos.workspace_api"]
    state_dir.mkdir(parents=True, exist_ok=True)
    log_path = state_dir / "server-autostart.log"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    with log_path.open("a", encoding="utf-8") as logf:
        logf.write(f"\n[{datetime.now(UTC).isoformat()}] autostarting via {' '.join(cmd)}\n")
        proc = subprocess.Popen(
            cmd,
            cwd=str(repo),
            stdout=logf,
            stderr=logf,
            creationflags=flags,
            close_fds=True,
        )
    _DETACHED_PROCS[:] = [p for p in _DETACHED_PROCS if p.poll() is None]
    _DETACHED_PROCS.append(proc)
    deadline = time.monotonic() + max(1.0, float(wait_timeout_s))
    last_err = ""
    while time.monotonic() < deadline:
        try:
            ver = _http_get_json(f"{base_url}/api/workspace/version", timeout=2.0)
            if ver.get("contract") == "catos.workspace.v1":
                return {"ok": True, "pid": proc.pid, "exe": cmd[0], "version": ver}
        except (urllib.error.URLError, OSError, ValueError) as exc:
            last_err = f"{type(exc).__name__}: {exc}"
        time.sleep(0.5)
    return {"ok": False, "reason": "autostart_health_timeout", "pid": proc.pid, "last_error": last_err}


def build_task_install_command(
    *,
    repo: Path = REPO,
    task_name: str = TASK_NAME,
    logon_type: str = "interactive",
    interval_minutes: int = 10,
    soak_start_day: str | None = None,
    now_utc: datetime | None = None,
) -> str:
    """Build a single-line PowerShell command to install/update the Windows Scheduled Task."""
    if logon_type not in ("interactive", "s4u"):
        raise ValueError(f"unsupported logon_type: {logon_type}")
    resolved_day = (
        _taipei_day(now_utc or datetime.now(UTC))
        if soak_start_day is None
        else _validate_soak_day(soak_start_day)
    )
    mins = max(1, min(60, int(interval_minutes)))
    repo_str = str(Path(repo).resolve()).replace("'", "''")
    pyw = str(Path(repo).resolve() / ".venv" / "Scripts" / "pythonw.exe").replace("'", "''")
    tn = task_name.replace("'", "''")
    action = (
        "$ErrorActionPreference = 'Stop'; "
        f"$a = New-ScheduledTaskAction -Execute '{pyw}' "
        f"-Argument '-B tools\\portfolio_soak_guard.py --once --soak-start-day {resolved_day}' -WorkingDirectory '{repo_str}'; "
    )
    if logon_type == "s4u":
        triggers = (
            "$t1 = New-ScheduledTaskTrigger -AtStartup; "
            "$t2 = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) "
            f"-RepetitionInterval (New-TimeSpan -Minutes {mins}) -RepetitionDuration (New-TimeSpan -Days 3650); "
            "$triggers = @($t1, $t2); "
            "$p = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType S4U -RunLevel Limited; "
        )
    else:
        triggers = (
            "$t1 = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME; "
            "$t2 = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) "
            f"-RepetitionInterval (New-TimeSpan -Minutes {mins}) -RepetitionDuration (New-TimeSpan -Days 3650); "
            "$triggers = @($t1, $t2); "
            "$p = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited; "
        )
    settings = (
        "$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
        "-StartWhenAvailable -MultipleInstances IgnoreNew; "
        f"Register-ScheduledTask -TaskName '{tn}' -Action $a -Trigger $triggers -Principal $p -Settings $s -Force | Out-Null; "
        f"$info = Get-ScheduledTask -TaskName '{tn}'; "
        "Write-Output ($info.TaskName + '|' + $info.Principal.LogonType + '|' + $info.State)"
    )
    return action + triggers + settings


def install_scheduled_task(
    *,
    repo: Path = REPO,
    task_name: str = TASK_NAME,
    logon_type: str = "interactive",
    interval_minutes: int = 10,
    soak_start_day: str | None = None,
    now_utc: datetime | None = None,
    run_cmd=None,
) -> dict[str, Any]:
    """Register or update the Windows Scheduled Task; returns an admin upgrade command if S4U lacks privileges."""
    if run_cmd is None:
        return {"ok": False, "reason": "paper-only"}
    runner = run_cmd
    resolved_day = (
        _taipei_day(now_utc or datetime.now(UTC))
        if soak_start_day is None
        else _validate_soak_day(soak_start_day)
    )
    ps_cmd = build_task_install_command(
        repo=repo,
        task_name=task_name,
        logon_type=logon_type,
        interval_minutes=interval_minutes,
        soak_start_day=resolved_day,
    )
    s4u_cmd = build_task_install_command(
        repo=repo,
        task_name=task_name,
        logon_type="s4u",
        interval_minutes=interval_minutes,
        soak_start_day=resolved_day,
    )
    proc = runner(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
        cwd=str(repo),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )
    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()
    expected_logon = "S4U" if logon_type == "s4u" else "Interactive"
    verified = proc.returncode == 0 and stdout.startswith(f"{task_name}|{expected_logon}|")
    if verified:
        return {
            "ok": True,
            "task_name": task_name,
            "logon_type": logon_type,
            "interval_minutes": max(1, min(60, int(interval_minutes))),
            "soak_start_day": resolved_day,
            "stdout": stdout,
            "admin_s4u_upgrade_command": None if logon_type == "s4u" else s4u_cmd,
        }
    combined_err = (stderr or stdout or f"unexpected_output:{stdout}").strip()
    return {
        "ok": False,
        "task_name": task_name,
        "logon_type": logon_type,
        "soak_start_day": resolved_day,
        "reason": "admin_required_for_s4u" if logon_type == "s4u" else "register_scheduled_task_failed",
        "stderr": combined_err[:600],
        "admin_s4u_upgrade_command": s4u_cmd,
    }


def merge_order_rows(*sources: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Obs-R2-1: union of order-row lists, first occurrence per ``cl_ord_id`` wins (an id-less row is keyed by
    its whole content, so the same row seen in two windows still counts once)."""
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for rows in sources:
        for o in rows or []:
            cid = str(o.get("cl_ord_id") or "")
            key = cid or "row:" + json.dumps(o, sort_keys=True, ensure_ascii=False, default=str)
            if key in seen:
                continue
            seen.add(key)
            out.append(o)
    return out


def compute_implementation_shortfall(
    recent_orders: list[dict[str, Any]],
    marks: dict[str, Any],
    *,
    today_taipei: str,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Compute daily execution cost & drift metrics (fees bps, chase ratio, near-fill mark gap & slippage)."""
    ref_now = now_utc or datetime.now(UTC)
    day_orders: list[dict[str, Any]] = []
    for o in recent_orders or []:
        dt = _parse_iso(o.get("ts_utc"))
        if dt is not None and _taipei_day(dt) == today_taipei:
            day_orders.append(o)

    # 2026-12-08 R1 B4: every order with a real fill counts, whatever its terminal state (a post-only that
    # filled 9 of 10 and was then cancelled, a partial before a reject). One row per client order id, so a
    # ledger row seen twice is never double counted.
    filled_by_id: dict[str, dict[str, Any]] = {}
    for o in day_orders:
        if abs(_d(o.get("filled_qty"))) <= ZERO:
            continue
        key = str(o.get("cl_ord_id") or "") or f"_row{len(filled_by_id)}"
        filled_by_id[key] = o
    filled = list(filled_by_id.values())
    # One maker attempt per leg: segmented BBO re-quotes (2026-12-07, ids "mkrr<n>...") are the same leg.
    maker_ids: dict[str, dict[str, Any]] = {}
    for o in day_orders:
        cid = str(o.get("cl_ord_id") or "")
        if (str(o.get("order_type") or "") == "post_only" or cid.startswith("mkr")) and not cid.startswith("mkrr"):
            maker_ids[cid or f"_row{len(maker_ids)}"] = o
    maker_attempts = list(maker_ids.values())
    chase_fills = [o for o in filled if str(o.get("cl_ord_id") or "").startswith("chs")]

    total_notional = ZERO
    total_fees = ZERO
    mark_gaps_bps: list[Decimal] = []
    exec_slippages_bps: list[Decimal] = []
    latest_fill_dt: datetime | None = None

    for o in filled:
        fill_dt = _parse_iso(o.get("ts_utc"))
        if fill_dt is not None and (latest_fill_dt is None or fill_dt > latest_fill_dt):
            latest_fill_dt = fill_dt
        qty = abs(_d(o.get("filled_qty")))
        px = _d(o.get("avg_px"))
        fee = abs(_d(o.get("fee_usdt")))
        notional = qty * px
        total_notional += notional
        total_fees += fee
        iid = str(o.get("inst_id") or "")
        mark_px = _d((marks or {}).get(iid))
        if px > ZERO and mark_px > ZERO:
            gap_bps = abs(px - mark_px) / mark_px * D("10000")
            mark_gaps_bps.append(gap_bps)
        ref_px = _d(o.get("ref_px"))
        if px > ZERO and ref_px > ZERO:
            side = str(o.get("side") or "").lower()
            signed_slip = ((px - ref_px) / ref_px * D("10000")) if side == "buy" else ((ref_px - px) / ref_px * D("10000"))
            exec_slippages_bps.append(signed_slip)

    avg_fee_bps = (total_fees / total_notional * D("10000")) if total_notional > ZERO else ZERO
    avg_mark_gap_bps = (sum(mark_gaps_bps, ZERO) / D(len(mark_gaps_bps))) if mark_gaps_bps else ZERO
    chase_ratio_pct = (D(len(chase_fills)) / D(len(maker_attempts)) * D("100")) if maker_attempts else ZERO
    exec_slippage_bps = (
        str(round(sum(exec_slippages_bps, ZERO) / D(len(exec_slippages_bps)), 2))
        if exec_slippages_bps
        else None
    )

    if latest_fill_dt is not None:
        measured_after_fill_minutes: float | None = round(max(0.0, (ref_now - latest_fill_dt).total_seconds() / 60.0), 2)
        is_near_fill_window: bool | None = measured_after_fill_minutes <= NEAR_FILL_WINDOW_MINUTES
        mark_gap_note = "near_fill_window" if is_near_fill_window else "measured_after_15m_includes_intraday_drift"
    else:
        measured_after_fill_minutes = None
        is_near_fill_window = None
        mark_gap_note = "no_fills_today"

    passed = avg_fee_bps <= MAX_AVG_FEE_BPS
    return {
        "passed": passed,
        "today_orders_total": len(day_orders),
        "filled_count": len(filled),
        "maker_attempts": len(maker_attempts),
        "chase_fills": len(chase_fills),
        "chase_ratio_pct": str(round(chase_ratio_pct, 2)),
        "total_notional_usdt": str(round(total_notional, 2)),
        "daily_fees_usdt": str(round(total_fees, 6)),
        "avg_fee_bps": str(round(avg_fee_bps, 2)),
        "max_fee_bps_limit": str(MAX_AVG_FEE_BPS),
        "avg_mark_gap_bps": str(round(avg_mark_gap_bps, 2)),
        "measured_after_fill_minutes": measured_after_fill_minutes,
        "is_near_fill_window": is_near_fill_window,
        "mark_gap_note": mark_gap_note,
        "exec_slippage_bps": exec_slippage_bps,
        "exec_slippage_note": "computed_from_order_ref_px" if exec_slippage_bps is not None else "ledger_has_no_decision_ref_px",
        "time_invariant_metrics": {
            "avg_fee_bps": str(round(avg_fee_bps, 2)),
            "chase_ratio_pct": str(round(chase_ratio_pct, 2)),
            "filled_count": len(filled),
            "maker_attempts": len(maker_attempts),
            "exec_slippage_bps": exec_slippage_bps,
        },
    }


def evaluate_invariants(
    inst_payload: dict[str, Any],
    hist_payload: dict[str, Any],
    *,
    now_utc: datetime,
) -> dict[str, Any]:
    """Evaluate the 6 hard invariants against read-only /instances and /demo/history payloads."""
    now_tpe = now_utc.astimezone(TPE)
    today = now_tpe.strftime("%Y-%m-%d")
    sched = inst_payload.get("scheduler") or {}
    acct = inst_payload.get("account") or {}
    instances = inst_payload.get("instances") or []
    # Obs-R2-1 (2026-12-08): the daily statistics read the whole Taipei day (``today_orders``) merged with the
    # display windows, one row per client order id, so a busy day never drops its early fills or maker legs.
    recent_orders = merge_order_rows(
        inst_payload.get("today_orders"),
        hist_payload.get("today_orders"),
        inst_payload.get("recent_orders") or hist_payload.get("orders"),
    )

    # 1. Daily run status + honest catch-up delay + retry window awareness
    last_day = str(sched.get("last_auto_run_day") or "")
    last_res = sched.get("last_result") or {}
    attempts = int(sched.get("attempts_today") or 0)
    max_attempts = int(sched.get("max_attempts") or 4)
    before_attest_open = (now_tpe.hour, now_tpe.minute) < (DAILY_RUN_HOUR, ATTEST_OPEN_MINUTE)
    in_retry_grace = (DAILY_RUN_HOUR, ATTEST_OPEN_MINUTE) <= (now_tpe.hour, now_tpe.minute) <= (RETRY_GRACE_HOUR, RETRY_GRACE_MINUTE)

    delay_minutes = 0.0
    delayed_catchup = False
    run_ts_utc = str(last_res.get("ts") or "")
    run_dt = _parse_iso(run_ts_utc)
    if last_day == today and run_dt is not None:
        target_tpe = datetime(now_tpe.year, now_tpe.month, now_tpe.day, DAILY_RUN_HOUR, DAILY_RUN_MINUTE, tzinfo=TPE)
        delta_m = (run_dt.astimezone(TPE) - target_tpe).total_seconds() / 60.0
        delay_minutes = round(max(0.0, delta_m), 2)
        delayed_catchup = delay_minutes > 10.0

    daily_ran_ok = last_day == today and bool(last_res.get("ok"))
    if daily_ran_ok:
        window_state = "attested_ready"
        inv_daily = {"passed": True, "detail": f"last_auto_run_day={last_day}, ok=True, delay_min={delay_minutes}"}
    elif before_attest_open:
        window_state = "before_0810_taipei"
        inv_daily = {"passed": True, "detail": f"尚未到 08:10 核證視窗（last_auto_run_day={last_day or 'none'}）"}
    elif in_retry_grace and attempts < max_attempts:
        window_state = "retry_window_waiting"
        inv_daily = {"passed": True, "detail": f"位於 08:10-09:05 重試寬限窗（attempts={attempts}/{max_attempts}）"}
    else:
        window_state = "daily_missed_or_failed"
        inv_daily = {
            "passed": False,
            "detail": f"今日 {today} 自動調倉未完成（last_day={last_day or 'none'}, ok={last_res.get('ok')}, error={sched.get('error')}）",
        }

    # 2. Three-way exact position reconciliation (OKX == owned_positions == sum(strategy last_qty))
    okx_pos: dict[str, Decimal] = {}
    for p in acct.get("positions") or []:
        q = _d(p.get("qty"))
        if q != ZERO:
            okx_pos[str(p["inst_id"])] = q

    owned_pos: dict[str, Decimal] = {}
    for iid, q_s in (hist_payload.get("owned_positions") or {}).items():
        q = _d(q_s)
        if q != ZERO:
            owned_pos[str(iid)] = q

    strat_sum: dict[str, Decimal] = {}
    for it in instances:
        for iid, q_s in (it.get("last_qty") or {}).items():
            q = _d(q_s)
            if q != ZERO:
                strat_sum[str(iid)] = strat_sum.get(str(iid), ZERO) + q
    strat_sum = {k: v for k, v in strat_sum.items() if v != ZERO}

    mismatches: list[dict[str, str]] = []
    for iid in sorted(set(okx_pos) | set(owned_pos) | set(strat_sum)):
        a, b, c = okx_pos.get(iid, ZERO), owned_pos.get(iid, ZERO), strat_sum.get(iid, ZERO)
        if not (a == b == c):
            mismatches.append({"inst_id": iid, "okx": str(a), "owned": str(b), "strat_sum": str(c)})
    inv_reconcile = {
        "passed": len(mismatches) == 0,
        "instruments": len(okx_pos),
        "mismatches": mismatches,
    }

    # 3. No open pending orders and no UNKNOWN/REJECTED orders today
    pending_orders = acct.get("pending_orders") or []
    bad_today: list[str] = []
    for o in recent_orders:
        dt = _parse_iso(o.get("ts_utc"))
        st = str(o.get("state") or "")
        if dt is not None and _taipei_day(dt) == today and st in ("UNKNOWN", "REJECTED"):
            bad_today.append(f"{o.get('inst_id')}:{o.get('cl_ord_id')}({st})")
    inv_orders = {
        "passed": len(pending_orders) == 0 and len(bad_today) == 0,
        "pending_count": len(pending_orders),
        "bad_today": bad_today,
    }

    # 4. No unexpected halt / kill-switch / disaster latch / live unlock / all-directional-stopped
    ks = bool(inst_payload.get("kill_switch_engaged"))
    dl = bool(inst_payload.get("disaster_latched"))
    live_locked = inst_payload.get("live_locked") is True
    running_dirs = [it for it in instances if it.get("strategy_id") in DIRECTIONAL_IDS and it.get("state") == "running"]
    active_multipliers = {str(it["strategy_id"]): str(it.get("multiplier") or "") for it in running_dirs}
    halt_issues: list[str] = []
    if ks:
        halt_issues.append("kill_switch_engaged")
    if dl:
        halt_issues.append("disaster_latched")
    if not live_locked:
        halt_issues.append("live_locked_false")
    if not running_dirs:
        halt_issues.append("no_running_directional_strategy")
    inv_halt = {
        "passed": len(halt_issues) == 0,
        "running_directional_count": len(running_dirs),
        "issues": halt_issues,
    }

    # 5. Scheduler thread (embedded) or daemon heartbeat (external) alive & monitor heartbeat fresh
    # 2026-12-08 R1 B10: freshness is measured on the last SUCCESSFUL account read (``last_monitor_ok_at``;
    # older payloads only have ``last_monitor_at``, which the fixed scheduler also writes on success only),
    # and a standing ``monitor_error`` fails the check: a live heartbeat plus failing reads is not healthy.
    thread_alive = bool(sched.get("thread_alive"))
    mon_ok_ts = sched.get("last_monitor_ok_at") or sched.get("last_monitor_at")
    mon_dt = _parse_iso(mon_ok_ts)
    mon_age_s = round((now_utc - mon_dt).total_seconds(), 1) if mon_dt is not None else None
    monitor_error = sched.get("monitor_error") or None
    mon_ok = thread_alive and (mon_age_s is not None and mon_age_s <= MONITOR_MAX_AGE_S) and not monitor_error
    sched_mode = str(sched.get("mode") or "embedded")
    inv_monitor = {
        "passed": mon_ok,
        "mode": sched_mode,
        "thread_alive": thread_alive,
        "last_monitor_at": sched.get("last_monitor_at"),
        "last_monitor_ok_at": mon_ok_ts,
        "last_monitor_attempt_at": sched.get("last_monitor_attempt_at"),
        "monitor_error": monitor_error,
        "monitor_age_s": mon_age_s,
    }
    if sched_mode == "external":
        daemon_ok, hb_age_s = daemon_health(sched, now_utc)
        inv_monitor.update({"daemon_alive": bool(sched.get("daemon_alive")), "heartbeat_age_s": hb_age_s})
        inv_monitor["passed"] = bool(mon_ok and daemon_ok)

    # 6. Implementation shortfall telemetry
    shortfall = compute_implementation_shortfall(
        recent_orders,
        acct.get("marks") or {},
        today_taipei=today,
        now_utc=now_utc,
    )

    invariants = {
        "1_daily_run_ok": inv_daily,
        "2_reconcile_exact": inv_reconcile,
        "3_no_open_or_bad_orders": inv_orders,
        "4_no_unexpected_halt": inv_halt,
        "5_monitor_fresh": inv_monitor,
        "6_implementation_shortfall": shortfall,
    }
    all_passed = all(bool(v.get("passed")) for v in invariants.values())

    return {
        "taipei_day": today,
        "window_state": window_state,
        "daily_ran_ok": daily_ran_ok,
        "run_ts_utc": run_ts_utc,
        "delay_minutes": delay_minutes,
        "delayed_catchup": delayed_catchup,
        "equity_usdt": str(acct.get("equity_usdt") or ""),
        "active_multipliers": active_multipliers,
        "invariants": invariants,
        "all_passed": all_passed,
    }


def daemon_health(sched: dict[str, Any], now_utc: datetime) -> tuple[bool, float | None]:
    """External mode: (daemon alive with a fresh heartbeat, heartbeat age in seconds)."""
    hb = _parse_iso(sched.get("last_heartbeat_at"))
    age = round((now_utc - hb).total_seconds(), 1) if hb is not None else None
    ok = bool(sched.get("daemon_alive")) and age is not None and age <= DAEMON_HEARTBEAT_MAX_AGE_S
    return ok, age


EXEC_BUSY_STATE_FILE = "exec_busy_since.json"
HOLDER_CLOCK_SKEW_S = 60.0


def _read_busy_since(state_dir: Path | None) -> datetime | None:
    if state_dir is None:
        return None
    try:
        raw = json.loads((Path(state_dir) / EXEC_BUSY_STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return _parse_iso(raw.get("since")) if isinstance(raw, dict) else None


def exec_in_progress(
    inst_payload: dict[str, Any], now_utc: datetime, *, state_dir: Path | None = None
) -> dict[str, Any] | None:
    """The portfolio exec lock is held (a rebalance / flatten is mid-flight): the lock-free snapshot may show
    half a run (orders filled, shares not yet saved), so the invariants wait for the next round. A holder
    older than EXEC_DEFER_MAX_S is not deferred any more (stuck run must surface).

    2026-12-08 R1 B2: the holder's own ``acquired_at`` is only a hint (its sidecar can fail to publish on
    Windows, leaving ``held_s`` null). With ``state_dir`` the guard keeps its own clock of how long it has
    seen the lock busy without a break; past EXEC_DEFER_MAX_S it evaluates regardless of what the sidecar
    says. A holder whose age cannot be verified (missing / future ``acquired_at``) may not hide a stale
    monitor either: then the check runs at once."""
    lock = inst_payload.get("exec_lock")
    busy_file = Path(state_dir) / EXEC_BUSY_STATE_FILE if state_dir is not None else None
    if not isinstance(lock, dict) or lock.get("busy") is not True:
        if busy_file is not None:
            try:
                busy_file.unlink()
            except OSError:
                pass
        return None
    since_busy = _read_busy_since(state_dir)
    if since_busy is None or since_busy > now_utc:
        since_busy = now_utc
        if busy_file is not None:
            try:
                busy_file.parent.mkdir(parents=True, exist_ok=True)
                notifier.save(busy_file, {"since": now_utc.isoformat(), "purpose": lock.get("purpose"), "pid": lock.get("pid")})
            except OSError:
                return None  # cannot keep the busy clock: never defer blindly (fail closed)
    busy_for_s = round((now_utc - since_busy).total_seconds(), 1)
    if busy_for_s > EXEC_DEFER_MAX_S:
        return None
    since = _parse_iso(lock.get("acquired_at"))
    age = round((now_utc - since).total_seconds(), 1) if since is not None else None
    holder_known = age is not None and age >= -HOLDER_CLOCK_SKEW_S
    if holder_known and age is not None and age > EXEC_DEFER_MAX_S:
        return None
    if not holder_known:
        sched = inst_payload.get("scheduler") or {}
        mon_dt = _parse_iso(sched.get("last_monitor_ok_at") or sched.get("last_monitor_at"))
        if mon_dt is None or (now_utc - mon_dt).total_seconds() > MONITOR_MAX_AGE_S:
            return None
    return {
        "purpose": lock.get("purpose"),
        "pid": lock.get("pid"),
        "held_s": age if holder_known else None,
        "holder_known": holder_known,
        "busy_for_s": busy_for_s,
    }


def _autostart_daemon(
    repo: Path,
    state_dir: Path,
    base_url: str,
    *,
    launch_cmd: list[str] | None = None,
    wait_timeout_s: float = 30.0,
) -> dict[str, Any]:
    """Launch the standalone portfolio daemon windowless and wait for its heartbeat on /instances.

    Safe by construction: a second daemon exits on scheduler.lock (code 3), so this never doubles a writer."""
    pythonw = repo / ".venv" / "Scripts" / "pythonw.exe"
    exe = pythonw if pythonw.is_file() else Path(sys.executable)
    cmd = list(launch_cmd) if launch_cmd is not None else [
        str(exe), "-B", "-m", "catos_lite.portfolio_daemon", "run", "--log", str(Path("outputs") / "core-portfolio" / "daemon.log"),
    ]
    state_dir.mkdir(parents=True, exist_ok=True)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    # A Windows venv pythonw.exe is a launcher whose interpreter is a child process with another pid, so the
    # new daemon is recognised by a heartbeat that started after this launch, not by Popen.pid.
    launched_at = datetime.now(UTC).replace(microsecond=0) - timedelta(seconds=1)
    with (state_dir / "daemon-autostart.log").open("a", encoding="utf-8") as logf:
        logf.write(f"\n[{datetime.now(UTC).isoformat()}] autostarting daemon via {' '.join(cmd)}\n")
        proc = subprocess.Popen(cmd, cwd=str(repo), stdout=logf, stderr=logf, creationflags=flags, close_fds=True)
    _DETACHED_PROCS[:] = [p for p in _DETACHED_PROCS if p.poll() is None]
    _DETACHED_PROCS.append(proc)
    deadline = time.monotonic() + max(1.0, float(wait_timeout_s))
    last_err = ""
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return {"ok": False, "reason": "daemon_exited", "pid": proc.pid, "exit_code": proc.returncode}
        try:
            sched = (_http_get_json(f"{base_url}/api/portfolio/instances", timeout=2.0).get("scheduler") or {})
            started = _parse_iso(sched.get("daemon_started_at"))
            if sched.get("daemon_alive") and started is not None and started >= launched_at:
                return {"ok": True, "pid": sched.get("daemon_pid"), "launcher_pid": proc.pid}
        except (urllib.error.URLError, OSError, ValueError) as exc:
            last_err = f"{type(exc).__name__}: {exc}"
        time.sleep(0.5)
    return {"ok": False, "reason": "daemon_heartbeat_timeout", "pid": proc.pid, "last_error": last_err}


def _record_autostart_attempt(state_dir: Path, now_utc: datetime, outcome: dict[str, Any], *, kind: str = "server") -> None:
    path = state_dir / ("autostart_history.jsonl" if kind == "server" else f"{kind}_autostart_history.jsonl")
    state_dir.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"ts_utc": now_utc.isoformat(), **outcome}, ensure_ascii=False) + "\n")


def _recent_autostarts(state_dir: Path, now_utc: datetime, *, kind: str = "server") -> list[datetime]:
    path = state_dir / ("autostart_history.jsonl" if kind == "server" else f"{kind}_autostart_history.jsonl")
    if not path.is_file():
        return []
    out: list[datetime] = []
    cutoff = now_utc - timedelta(hours=24)
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
            dt = _parse_iso(row.get("ts_utc"))
            if dt is not None and dt >= cutoff:
                out.append(dt)
        except ValueError:
            continue
    return out


def _evaluate_promotions(
    rows: list[dict[str, Any]],
    *,
    latest_row: dict[str, Any],
    soak_start_day: str,
    new_engine_start_day: str,
    state_dir: Path,
    now_ms: int,
    local_notify,
    remote_notify,
) -> list[dict[str, Any]]:
    """One-time canary promotion push notifications (never mutates leverage automatically)."""
    if not latest_row.get("all_passed"):
        return []
    m_path = state_dir / "milestones.json"
    sent_map = notifier.load(m_path) or {}
    triggered: list[dict[str, Any]] = []

    today = str(latest_row["taipei_day"])
    soak_day = _day_num(today, soak_start_day)
    clean_streak = compute_clean_streak(rows, min_day=new_engine_start_day)
    mults = latest_row.get("active_multipliers") or {}
    mult_vals = [_d(v) for v in mults.values()]
    shortfall = (latest_row.get("invariants") or {}).get("6_implementation_shortfall") or {}
    fee_bps = shortfall.get("avg_fee_bps", "0")

    def fire_once(key: str, msg: str) -> None:
        if key in sent_map:
            return
        sent_map[key] = {"sent_at_utc": datetime.fromtimestamp(now_ms / 1000, UTC).isoformat(), "taipei_day": today, "message": msg}
        notifier.save(m_path, sent_map)
        notifier.deliver(
            state_dir,
            f"milestone:{key}",
            PROMO_TITLE,
            msg,
            now_ms,
            local=local_notify,
            remote=remote_notify,
            repeat=False,
            fields={"milestone": key, "taipei_day": today},
        )
        triggered.append({"milestone": key, "message": msg})

    # Gate 1: 1.0x -> 1.5x (on/after 2026-12-08 with >= 3 consecutive clean daily runs on the new engine)
    if mult_vals and all(m <= D("1.0") for m in mult_vals) and today >= "2026-12-08" and clean_streak >= 3:
        fire_once(
            "ready_for_1_5x",
            f"CatOS 新版模擬盤 1.0x 已連續 {clean_streak} 個交易日 6/6 核證全過（今日權益 {latest_row.get('equity_usdt')} U、平均手續費 {fee_bps} bps、三方對帳 0 差）。可拍板升至 1.5x（未經你同意不會自動調高倍率）。",
        )

    # Gate 2: 1.5x -> 2.0x (4 consecutive clean days at 1.5x)
    if mult_vals and all(m == D("1.5") for m in mult_vals) and compute_multiplier_streak(rows, D("1.5")) >= 4:
        fire_once(
            "ready_for_2_0x",
            f"CatOS 模擬盤 1.5x 已連續 4 個交易日 6/6 核證全過（今日權益 {latest_row.get('equity_usdt')} U）。可拍板升至 2.0x。",
        )

    # Gate 3: 14-day soak complete
    if soak_day >= 14 and clean_streak >= 7:
        fire_once(
            "soak_14d_complete",
            f"CatOS 模擬盤已達第 {soak_day} 天（近期連穩 {clean_streak} 天、6/6 全過）。14 天觀察期達標，可檢視 soak_attestations.jsonl 並進入實盤前排程解耦（走法 2）。",
        )

    return triggered


def run_once(
    *,
    base_url: str = DEFAULT_BASE_URL,
    state_dir: Path = DEFAULT_STATE_DIR,
    attestations_path: Path = DEFAULT_ATTESTATIONS,
    dev_pause_path: Path = DEFAULT_DEV_PAUSE,
    soak_start_day: str = DEFAULT_SOAK_START_DAY,
    new_engine_start_day: str = DEFAULT_NEW_ENGINE_START_DAY,
    now_utc: datetime | None = None,
    allow_autostart: bool = True,
    fetch_json=None,
    autostart_fn=None,
    local_notify=None,
    remote_notify=None,
    daemon_autostart: bool = False,
    daemon_autostart_fn=None,
) -> dict[str, Any]:
    if fetch_json is None:
        raise RuntimeError("paper-only: monitor disabled")
    now = now_utc or datetime.now(UTC)
    now_ms = int(now.timestamp() * 1000)
    state_dir = Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    fetch = _http_get_json if fetch_json is None else fetch_json
    starter = (lambda: _autostart_server(REPO, state_dir, base_url)) if autostart_fn is None else autostart_fn
    local_n = notifier.toast if local_notify is None else local_notify
    remote_n = notifier.external if remote_notify is None else remote_notify

    findings: list[dict[str, Any]] = []
    pause = read_dev_pause(Path(dev_pause_path), now)
    if pause["active"]:
        result = {
            "checked_at_utc": now.isoformat(),
            "taipei_day": _taipei_day(now),
            "status": "maintenance_paused",
            "dev_pause": pause,
            "findings": [],
        }
        notifier.save(state_dir / "last_check.json", result)
        return result
    if pause["expired"]:
        findings.append(
            {
                "key": "dev_pause_expired",
                "repeat": False,
                "message": f"維護鎖檔 {Path(dev_pause_path).name} 已超過時限（{pause.get('until_utc')}），守護程式已自動恢復監看；請刪除舊鎖檔。",
            }
        )

    autostart_event: dict[str, Any] | None = None
    ver: dict[str, Any] | None = None
    try:
        ver = fetch(f"{base_url}/api/workspace/version")
        if ver.get("contract") != "catos.workspace.v1":
            raise ValueError(f"unexpected_contract:{ver.get('contract')}")
    except (urllib.error.URLError, OSError, ValueError) as exc:
        if allow_autostart:
            recent = _recent_autostarts(state_dir, now)
            cooling = any((now - t).total_seconds() < AUTOSTART_COOLDOWN_S for t in recent)
            if len(recent) >= MAX_AUTOSTARTS_24H:
                findings.append(
                    {
                        "key": "server_down_too_many_restarts",
                        "repeat": True,
                        "message": f"CatOS 8770 無法連線（{type(exc).__name__}），且 24 小時內已自動拉起 {len(recent)} 次達上限，請人工檢查。",
                    }
                )
            elif cooling:
                findings.append(
                    {
                        "key": "server_down_cooling_down",
                        "repeat": True,
                        "message": f"CatOS 8770 無法連線（{type(exc).__name__}），10 分鐘內才剛嘗試重啟，暫停再次拉起。",
                    }
                )
            else:
                autostart_event = starter()
                _record_autostart_attempt(state_dir, now, autostart_event)
                if autostart_event.get("ok"):
                    ver = autostart_event.get("version") or fetch(f"{base_url}/api/workspace/version")
                    notifier.deliver(
                        state_dir,
                        f"autostart_recovered:{_taipei_day(now)}:{len(recent) + 1}",
                        RECOVER_TITLE,
                        f"偵測到 CatOS 8770 服務中斷，守護程式已自動拉起並驗證健康（PID {autostart_event.get('pid')}）。",
                        now_ms,
                        local=local_n,
                        remote=remote_n,
                        repeat=False,
                        fields={"event": "autostart_recovered"},
                    )
                else:
                    findings.append(
                        {
                            "key": "server_down_autostart_failed",
                            "repeat": True,
                            "message": f"CatOS 8770 無法連線且自動拉起失敗（{autostart_event.get('reason')}），絕不停止不明進程，請檢查埠占用或日誌。",
                        }
                    )
        else:
            findings.append(
                {
                    "key": "server_unreachable",
                    "repeat": True,
                    "message": f"CatOS 8770 無法連線（{type(exc).__name__}: {exc}），目前以 --no-autostart 執行未自動拉起。",
                }
            )

    eval_res: dict[str, Any] | None = None
    attestation_written = False
    attestation_row: dict[str, Any] | None = None
    chain_ok = True
    chain_errors: list[str] = []
    promotions: list[dict[str, Any]] = []
    clean_streak = 0

    portfolio_payloads: tuple[dict[str, Any], dict[str, Any]] | None = None
    if ver is not None:
        # 2026-12-07 Phase A (P1-4 prerequisite): the portfolio API can be busy for seconds while a rebalance
        # holds its lock; a timeout here is a structured finding, never a crash into _own_failure.
        try:
            portfolio_payloads = (
                fetch(f"{base_url}/api/portfolio/instances"),
                fetch(f"{base_url}/api/portfolio/demo/history"),
            )
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            findings.append(
                {
                    "key": "portfolio_api_unavailable",
                    "repeat": True,
                    "message": (
                        f"CatOS 8770 組合 API 讀取失敗（{type(exc).__name__}: {str(exc)[:160]}），"
                        "可能正在調倉持鎖；本輪跳過不變式檢查，下一輪重試。"
                    ),
                }
            )

    # 2026-12-07 Phase B: external scheduler mode. The web answering while the standalone daemon is down or
    # silent is its own problem (never reported as server_unreachable); optionally relaunch it.
    daemon_event: dict[str, Any] | None = None
    daemon_down = False
    deferred: dict[str, Any] | None = None
    if portfolio_payloads is not None:
        sched0 = portfolio_payloads[0].get("scheduler") or {}
        if str(sched0.get("mode") or "") == "external":
            d_ok, d_age = daemon_health(sched0, now)
            if not d_ok and daemon_autostart:
                recent_d = _recent_autostarts(state_dir, now, kind="daemon")
                if len(recent_d) < MAX_AUTOSTARTS_24H and not any(
                    (now - t).total_seconds() < AUTOSTART_COOLDOWN_S for t in recent_d
                ):
                    d_starter = (
                        (lambda: _autostart_daemon(REPO, state_dir, base_url))
                        if daemon_autostart_fn is None
                        else daemon_autostart_fn
                    )
                    daemon_event = d_starter()
                    _record_autostart_attempt(state_dir, now, daemon_event, kind="daemon")
                    if daemon_event.get("ok"):
                        try:
                            portfolio_payloads = (fetch(f"{base_url}/api/portfolio/instances"), portfolio_payloads[1])
                            d_ok, d_age = daemon_health(portfolio_payloads[0].get("scheduler") or {}, now)
                        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
                            d_ok = False
                        if d_ok:
                            notifier.deliver(
                                state_dir,
                                f"daemon_autostart_recovered:{_taipei_day(now)}:{len(recent_d) + 1}",
                                DAEMON_RECOVER_TITLE,
                                f"偵測到組合排程行程沒有心跳，守護程式已自動拉起並驗證心跳（PID {daemon_event.get('pid')}）。",
                                now_ms,
                                local=local_n,
                                remote=remote_n,
                                repeat=False,
                                fields={"event": "daemon_autostart_recovered"},
                            )
            if not d_ok:
                daemon_down = True
                findings.append(
                    {
                        "key": "portfolio_daemon_stale_or_down",
                        "repeat": True,
                        "message": (
                            "CatOS 8770 正常回應，但獨立組合排程行程沒有心跳（"
                            f"daemon_alive={sched0.get('daemon_alive')}，最後心跳 {sched0.get('last_heartbeat_at') or '無'}，"
                            f"距今 {d_age if d_age is not None else '—'} 秒）；自動調倉、5 分鐘監看與 Kill-Switch 全平都不會執行。"
                            + (f" 自動拉起：{daemon_event.get('reason') or daemon_event.get('ok')}" if daemon_event else "")
                        ),
                    }
                )
        deferred = exec_in_progress(portfolio_payloads[0], now, state_dir=state_dir)

    if portfolio_payloads is not None and deferred is None:
        inst_payload, hist_payload = portfolio_payloads
        eval_res = evaluate_invariants(inst_payload, hist_payload, now_utc=now)

        for name, detail in eval_res["invariants"].items():
            if daemon_down and name == "5_monitor_fresh":
                continue  # already reported once as portfolio_daemon_stale_or_down
            if not detail.get("passed"):
                findings.append(
                    {
                        "key": f"invariant:{name}",
                        "repeat": True,
                        "message": f"CatOS 模擬盤不變式 {name} 未過：{json.dumps(detail, ensure_ascii=False)[:260]}",
                    }
                )

        # Write hash-chained daily attestation once daily_ran_ok is true OR once the daily window failed past 09:05
        if eval_res["window_state"] in ("attested_ready", "daily_missed_or_failed"):
            existing_rows = load_attestations(Path(attestations_path))
            provisional_row = {
                "schema": "catos.soak_attestation.v1",
                "taipei_day": eval_res["taipei_day"],
                "soak_day": _day_num(eval_res["taipei_day"], soak_start_day),
                "attested_at_utc": now.isoformat(),
                "run_ts_utc": eval_res["run_ts_utc"],
                "delay_minutes": eval_res["delay_minutes"],
                "delayed_catchup": eval_res["delayed_catchup"],
                "all_passed": eval_res["all_passed"],
                "invariants": eval_res["invariants"],
                "equity_usdt": eval_res["equity_usdt"],
                "active_multipliers": eval_res["active_multipliers"],
                "clean_streak_days": compute_clean_streak(
                    existing_rows + [{"taipei_day": eval_res["taipei_day"], "all_passed": eval_res["all_passed"]}],
                    min_day=new_engine_start_day,
                ),
            }
            attestation_written, attestation_row = append_attestation(Path(attestations_path), provisional_row)

        all_rows = load_attestations(Path(attestations_path))
        chain_ok, chain_errors = verify_attestation_chain(Path(attestations_path))
        clean_streak = compute_clean_streak(all_rows, min_day=new_engine_start_day)
        if not chain_ok:
            findings.append(
                {
                    "key": "attestation_chain_broken",
                    "repeat": True,
                    "message": f"日結憑證雜湊鏈校驗失敗：{'; '.join(chain_errors[:3])}",
                }
            )
        elif attestation_row is not None:
            promotions = _evaluate_promotions(
                all_rows,
                latest_row=attestation_row,
                soak_start_day=soak_start_day,
                new_engine_start_day=new_engine_start_day,
                state_dir=state_dir,
                now_ms=now_ms,
                local_notify=local_n,
                remote_notify=remote_n,
            )

    active_keys = {f["key"] for f in findings}
    notifier.settle(
        state_dir,
        active_keys,
        now_ms,
        remote=remote_n,
        fields={"taipei_day": _taipei_day(now), "guard": "portfolio_soak_guard"},
    )
    for item in findings:
        notifier.deliver(
            state_dir,
            item["key"],
            ALERT_TITLE,
            item["message"],
            now_ms,
            local=local_n,
            remote=remote_n,
            repeat=item["repeat"],
            fields={"problem": item["key"], "taipei_day": _taipei_day(now)},
        )

    result = {
        "checked_at_utc": now.isoformat(),
        "taipei_day": _taipei_day(now),
        "soak_day": _day_num(_taipei_day(now), soak_start_day),
        "status": "ok" if not any(f["repeat"] for f in findings) else "problem",
        "server_healthy": ver is not None,
        "autostart_event": autostart_event,
        "daemon_autostart_event": daemon_event,
        "deferred": ({"reason": "exec_in_progress", **deferred} if deferred is not None else None),
        "evaluation": eval_res,
        "attestation_written": attestation_written,
        "attestation_chain_ok": chain_ok,
        "attestation_chain_errors": chain_errors,
        "clean_streak_days": clean_streak,
        "promotions": promotions,
        "findings": findings,
    }
    notifier.save(state_dir / "last_check.json", result)
    return result


def _own_failure(state_dir: Path, local_n, remote_n) -> int:
    detail = traceback.format_exc()
    kind = (sys.exc_info()[0] or Exception).__name__
    now_ms = int(datetime.now(UTC).timestamp() * 1000)
    with contextlib.suppress(OSError):
        state_dir.mkdir(parents=True, exist_ok=True)
        with (state_dir / "errors.log").open("a", encoding="utf-8") as handle:
            handle.write(datetime.now(UTC).isoformat() + "\n" + detail + "\n")
    try:
        notifier.deliver(
            state_dir,
            "soak_guard:failed",
            SELF_TITLE,
            f"組合模擬盤守護程式執行失敗（{kind}）：請查看 outputs/portfolio-soak-guard/errors.log。",
            now_ms,
            local=local_n,
            remote=remote_n,
            fields={"problem": "soak_guard_failed"},
        )
    except Exception:  # noqa: BLE001
        return 1
    return 1


def main(argv: list[str] | None = None) -> int:
    print("paper-only: disabled", file=sys.stderr)
    return 1


def _legacy_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CatOS portfolio demo soak guard & daily attestation verifier")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--state-dir", type=Path, default=DEFAULT_STATE_DIR)
    parser.add_argument("--attestations", type=Path, default=DEFAULT_ATTESTATIONS)
    parser.add_argument("--dev-pause-file", type=Path, default=DEFAULT_DEV_PAUSE)
    parser.add_argument(
        "--soak-start-day",
        default=None,
        help=(
            "soak start date YYYY-MM-DD (defaults to today in Taipei for --install-task, "
            f"or {DEFAULT_SOAK_START_DAY} for direct check runs)"
        ),
    )
    parser.add_argument("--new-engine-start-day", default=DEFAULT_NEW_ENGINE_START_DAY)
    parser.add_argument("--once", action="store_true", help="run a single check (default behaviour)")
    parser.add_argument("--no-autostart", action="store_true", help="never attempt to launch workspace_api")
    parser.add_argument(
        "--daemon-autostart",
        action="store_true",
        help="external scheduler mode: relaunch the standalone portfolio daemon when its heartbeat is missing (default off)",
    )
    parser.add_argument("--no-notify", action="store_true", help="record state only without toast/OmniKeep alerts")
    parser.add_argument("--dev-pause", type=int, metavar="MINUTES", help="create dev-pause.lock for N minutes and exit")
    parser.add_argument("--dev-resume", action="store_true", help="remove dev-pause.lock and exit")
    parser.add_argument("--verify-chain", action="store_true", help="verify hash-chain integrity of soak_attestations.jsonl and exit")
    parser.add_argument("--install-task", action="store_true", help="register/update Windows Scheduled Task and exit")
    parser.add_argument("--task-name", default=TASK_NAME, help="Windows Scheduled Task name for --install-task")
    parser.add_argument("--logon-type", choices=("interactive", "s4u"), default="interactive", help="task logon type for --install-task")
    parser.add_argument("--interval-minutes", type=int, default=10, help="task repeat interval in minutes for --install-task")
    args = parser.parse_args(argv)
    if args.soak_start_day is not None:
        try:
            args.soak_start_day = _validate_soak_day(args.soak_start_day)
        except ValueError as exc:
            parser.error(str(exc))

    if args.verify_chain:
        info = inspect_attestation_chain(args.attestations)
        ok_chain, errs = verify_attestation_chain(args.attestations, allow_empty=False)
        status = "ok" if ok_chain else ("empty_no_evidence" if info["empty"] and info["unparseable_lines"] == 0 else "corrupted")
        out = {
            "ok": ok_chain,
            "status": status,
            "empty": info["empty"],
            "exists": info["exists"],
            "path": str(args.attestations),
            "rows": info["rows"],
            "unparseable_lines": info["unparseable_lines"],
            "latest_day": info["latest_day"],
            "clean_streak_days": compute_clean_streak(info["valid_rows"], min_day=args.new_engine_start_day),
            "errors": errs,
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if ok_chain else 2
    if args.install_task:
        res_task = install_scheduled_task(
            repo=REPO,
            task_name=args.task_name,
            logon_type=args.logon_type,
            interval_minutes=args.interval_minutes,
            soak_start_day=args.soak_start_day,
        )
        print(json.dumps(res_task, ensure_ascii=False, indent=2))
        return 0 if res_task.get("ok") else 2
    if args.dev_pause is not None:
        info = write_dev_pause(args.dev_pause_file, args.dev_pause)
        print(json.dumps({"dev_pause_set": True, "path": str(args.dev_pause_file), **info}, ensure_ascii=False))
        return 0
    if args.dev_resume:
        removed = False
        if args.dev_pause_file.exists():
            args.dev_pause_file.unlink()
            removed = True
        print(json.dumps({"dev_pause_removed": removed, "path": str(args.dev_pause_file)}, ensure_ascii=False))
        return 0

    def _silent(title: str, body: str) -> dict[str, Any]:
        return {"ok": False, "final": True, "detail": "no_notify"}

    local_n, remote_n = (_silent, _silent) if args.no_notify else (notifier.toast, notifier.external)
    try:
        res = run_once(
            base_url=args.base_url,
            state_dir=args.state_dir,
            attestations_path=args.attestations,
            dev_pause_path=args.dev_pause_file,
            soak_start_day=args.soak_start_day or DEFAULT_SOAK_START_DAY,
            new_engine_start_day=args.new_engine_start_day,
            allow_autostart=not args.no_autostart,
            local_notify=local_n,
            remote_notify=remote_n,
            daemon_autostart=bool(args.daemon_autostart),
        )
    except Exception:  # noqa: BLE001
        return _own_failure(args.state_dir, local_n, remote_n)

    if sys.stdout is not None:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    return 2 if any(f.get("repeat") for f in res.get("findings") or []) else 0


if __name__ == "__main__":
    sys.exit(main())
