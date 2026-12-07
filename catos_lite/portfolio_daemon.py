"""Standalone portfolio scheduler process (2026-12-07 Phase B, "走法 2").

    python -m catos_lite.portfolio_daemon run [--work-dir ...] [--log outputs/core-portfolio/daemon.log]
    python -m catos_lite.portfolio_daemon install-task [--logon-type interactive|s4u]

Runs the same ``PortfolioScheduler`` the 8770 web process used to host in a thread (daily 08:05 Taipei
rebalance, 5-minute account monitor, Kill-Switch / hard-line flatten, pending runs), through the same
``PortfolioRuntime`` money paths, in its own process:

  - ``scheduler.lock`` (non-blocking): a second daemon, or an embedded scheduler, cannot start beside it.
  - ``portfolio_exec.lock`` (per trade section): serialises it with the web's write endpoints (409 there).
  - heartbeat thread -> demo_kv ``portfolio_daemon_status_v1`` every ``--heartbeat-seconds`` (also during a
    150-second segmented-maker rebalance), so the web shows ``daemon_alive`` and the soak guard can tell
    "daemon down" from "server down".
  - SIGINT / SIGTERM / SIGBREAK: finish the current tick, write ``owner=False``, release the locks.

The web process must run with ``CATOS_PORTFOLIO_SCHEDULER_MODE=external`` (no embedded thread); if it still
runs the embedded scheduler, that one holds ``scheduler.lock`` and this daemon exits with code 3.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import threading
import time
import traceback
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .demo_instances import DAEMON_STATUS_KV
from .okx_demo_broker import HttpSender
from .portfolio_runtime import DEFAULT_HEARTBEAT_S, PortfolioRuntime

ROOT = Path(__file__).resolve().parents[1]
TASK_NAME = "CatOS-Portfolio-Daemon"
DEFAULT_TICK_S = 5.0
EXIT_OK = 0
EXIT_TICK_ERROR = 1
EXIT_LOCK_BUSY = 3
LOG_MAX_BYTES = 5 * 1024 * 1024
IDLE_LOG_EVERY_S = 600.0


def _now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def emit(log_path: str | Path | None, obj: dict[str, Any]) -> None:
    """One JSON line per event; to a 5 MB-rotated file when windowless (pythonw has no console)."""
    rec = {"at": _now_iso(), "pid": os.getpid(), **obj}
    line = json.dumps(rec, ensure_ascii=False, default=str)
    if not log_path:
        try:
            print(line, flush=True)
        except (OSError, ValueError):  # pythonw: no stdout
            pass
        return
    path = Path(log_path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > LOG_MAX_BYTES:
            path.replace(path.with_name(path.name + ".1"))
        with path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def default_notifier() -> Callable[[str, str], Any]:
    """Same phone alert path as the 8770 web process (OmniKeep, toast fallback)."""
    tools_dir = str(ROOT / "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)

    def _notify(title: str, body: str) -> dict[str, Any]:
        import demo_bot_notify

        res = demo_bot_notify.external(title, body)
        if not res.get("ok"):
            demo_bot_notify.toast(title, body)
        return res

    return _notify


class DaemonStatus:
    """In-memory status mirrored to ``portfolio_daemon_status_v1`` (heartbeat thread + tick loop share it)."""

    def __init__(self, runtime: PortfolioRuntime, *, tick_seconds: float, heartbeat_seconds: float):
        self.runtime = runtime
        self._lock = threading.Lock()
        self.data: dict[str, Any] = {
            "mode": "external",
            "pid": os.getpid(),
            "started_at": _now_iso(),
            "last_heartbeat_at": None,
            "owner": True,
            "tick_seconds": tick_seconds,
            "heartbeat_seconds": heartbeat_seconds,
            "work_dir": str(runtime.work_dir),
            "stopped_at": None,
            "tick_error": None,
            "busy": None,
        }

    def _write(self) -> None:
        try:
            self.runtime.demo_store.kv_set(DAEMON_STATUS_KV, self.data)
            self.write_failures = 0
        except Exception as exc:  # noqa: BLE001 - a failed heartbeat write must not kill the trading loop
            self.write_failures = getattr(self, "write_failures", 0) + 1
            self.last_write_error = f"{type(exc).__name__}: {exc}"[:300]

    def beat(self) -> None:
        with self._lock:
            self.data["last_heartbeat_at"] = _now_iso()
            self._write()

    def update(self, **fields: Any) -> None:
        with self._lock:
            self.data.update(fields)
            self.data["last_heartbeat_at"] = _now_iso()
            self._write()


def run_daemon(
    *,
    project_root: Path = ROOT,
    work_dir: Path | None = None,
    data_dir: Path | None = None,
    kill_switch_path: Path | None = None,
    credentials_path: Path | None = None,
    main_bot_accounts_dir: Path | None = None,
    log_path: str | Path | None = None,
    once: bool = False,
    tick_seconds: float = DEFAULT_TICK_S,
    heartbeat_seconds: float = DEFAULT_HEARTBEAT_S,
    demo_sender: HttpSender | None = None,
    notifier: Callable[[str, str], Any] | None = None,
    stop_event: threading.Event | None = None,
    install_signals: bool = True,
) -> int:
    stop = stop_event or threading.Event()
    runtime = PortfolioRuntime(
        project_root=project_root,
        data_dir=data_dir,
        work_dir=work_dir,
        kill_switch_path=kill_switch_path,
        demo_credentials_path=credentials_path,
        main_bot_accounts_dir=main_bot_accounts_dir,
        demo_sender=demo_sender,
        lazy=True,
    )
    sched = runtime.build_scheduler(notifier=notifier, mode="external", tick_seconds=tick_seconds)
    if not sched.acquire_ownership():
        emit(log_path, {"event": "scheduler_lock_busy", "work_dir": str(runtime.work_dir),
                        "detail": "另一個組合排程（獨立行程或 8770 內嵌）正持有 scheduler.lock，本行程不啟動。"})
        return EXIT_LOCK_BUSY

    status = DaemonStatus(runtime, tick_seconds=tick_seconds, heartbeat_seconds=heartbeat_seconds)
    previous_handlers: dict[int, Any] = {}
    if install_signals and threading.current_thread() is threading.main_thread():
        for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
            signum = getattr(signal, name, None)
            if signum is None:
                continue
            try:
                previous_handlers[signum] = signal.signal(signum, lambda _s, _f: stop.set())
            except (OSError, ValueError):
                pass

    hb_stop = threading.Event()

    def _heartbeat() -> None:
        while not hb_stop.wait(heartbeat_seconds):
            status.beat()

    exit_code = EXIT_OK
    try:
        status.beat()
        emit(log_path, {"event": "daemon_started", "work_dir": str(runtime.work_dir), "tick_seconds": tick_seconds,
                        "heartbeat_seconds": heartbeat_seconds, "kill_switch": str(runtime.resolve_ks())})
        hb_thread = threading.Thread(target=_heartbeat, name="catos-portfolio-daemon-heartbeat", daemon=True)
        hb_thread.start()
        last_idle_log = 0.0
        while not stop.is_set():
            t0 = time.monotonic()
            status.update(busy="tick", last_tick_started_at=_now_iso())
            did: str | None = None
            tick_error: str | None = None
            try:
                did = sched.tick()
            except Exception as exc:  # noqa: BLE001 - the loop must survive and report
                tick_error = f"{type(exc).__name__}: {exc}"[:500]
                sched.last_tick_error = tick_error
                emit(log_path, {"event": "tick_error", "error": tick_error, "traceback": traceback.format_exc()[-3000:]})
                exit_code = EXIT_TICK_ERROR if once else exit_code
            else:
                sched.last_tick_error = None
            pub: dict[str, Any] = {}
            try:
                pub = sched.public_status(runtime.peek_instances())
            except Exception as exc:  # noqa: BLE001
                pub = {"status_error": f"{type(exc).__name__}: {exc}"[:300]}
            status.update(
                busy=None,
                last_tick_at=_now_iso(),
                last_tick_did=did,
                tick_error=tick_error,
                owner=True,
                next_run_at=pub.get("next_run_at"),
                last_auto_run_day=pub.get("last_auto_run_day"),
                last_result=pub.get("last_result"),
                attempts_today=pub.get("attempts_today"),
                max_attempts=pub.get("max_attempts"),
                last_monitor_at=pub.get("last_monitor_at"),
                monitor_error=pub.get("monitor_error"),
                error=pub.get("error"),
                last_emergency=pub.get("last_emergency"),
            )
            wall = round(time.monotonic() - t0, 3)
            if did is not None or tick_error is not None:
                emit(log_path, {"event": "tick", "did": did, "error": tick_error, "wall_s": wall})
            elif time.monotonic() - last_idle_log >= IDLE_LOG_EVERY_S:
                last_idle_log = time.monotonic()
                emit(log_path, {"event": "idle", "next_run_at": pub.get("next_run_at")})
            if once:
                break
            stop.wait(max(0.05, tick_seconds - (time.monotonic() - t0)))
    finally:
        hb_stop.set()
        status.update(owner=False, stopped_at=_now_iso(), busy=None)
        sched.release_ownership()
        for signum, handler in previous_handlers.items():
            try:
                signal.signal(signum, handler)
            except (OSError, ValueError):
                pass
        emit(log_path, {"event": "daemon_stopped", "exit_code": exit_code})
    return exit_code


def build_install_task_ps(
    repo: Path = ROOT,
    *,
    task_name: str = TASK_NAME,
    logon_type: str = "interactive",
    restart_minutes: int = 5,
    log_rel: str = r"outputs\core-portfolio\daemon.log",
) -> str:
    """One-line PowerShell registering the windowless long-running daemon (same pattern as the soak guard
    and the intel radar). The repetition trigger only re-launches a dead daemon: ``MultipleInstances
    IgnoreNew`` plus ``scheduler.lock`` keep it to one; no execution time limit (it runs for days)."""
    if logon_type not in ("interactive", "s4u"):
        raise ValueError(f"unsupported logon_type: {logon_type}")
    mins = max(1, min(60, int(restart_minutes)))
    repo_s = str(Path(repo).resolve()).replace("'", "''")
    pyw = str(Path(repo).resolve() / ".venv" / "Scripts" / "pythonw.exe").replace("'", "''")
    tn = task_name.replace("'", "''")
    log_s = log_rel.replace("'", "''")
    first = "New-ScheduledTaskTrigger -AtStartup" if logon_type == "s4u" else "New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME"
    principal = "-LogonType S4U -RunLevel Highest" if logon_type == "s4u" else "-LogonType Interactive -RunLevel Limited"
    return (
        "$ErrorActionPreference = 'Stop'; "
        f"$a = New-ScheduledTaskAction -Execute '{pyw}' "
        f"-Argument '-B -m catos_lite.portfolio_daemon run --log {log_s}' -WorkingDirectory '{repo_s}'; "
        f"$t1 = {first}; "
        "$t2 = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) "
        f"-RepetitionInterval (New-TimeSpan -Minutes {mins}) -RepetitionDuration (New-TimeSpan -Days 3650); "
        f"$p = New-ScheduledTaskPrincipal -UserId $env:USERNAME {principal}; "
        "$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable "
        "-MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero); "
        f"Register-ScheduledTask -TaskName '{tn}' -Action $a -Trigger @($t1, $t2) -Principal $p -Settings $s -Force | Out-Null; "
        f"$i = Get-ScheduledTask -TaskName '{tn}'; Write-Output ($i.TaskName + '|' + $i.Principal.LogonType + '|' + $i.State)"
    )


def _path_or_none(raw: str | None) -> Path | None:
    return Path(raw) if raw else None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="CatOS portfolio scheduler daemon (OKX Demo only; Live stays hard-locked)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run the scheduler loop in this process")
    r.add_argument("--project-root", default=str(ROOT))
    r.add_argument("--work-dir", default=None, help="portfolio work dir (default <root>/outputs/core-portfolio)")
    r.add_argument("--data-dir", default=None)
    r.add_argument("--kill-switch", default=None)
    r.add_argument("--credentials", default=None, help="OKX Demo credentials file (default: same lookup as 8770)")
    r.add_argument("--main-bot-accounts-dir", default=None)
    r.add_argument("--log", default=None, help="append JSON lines here instead of stdout (5 MB rotation)")
    r.add_argument("--once", action="store_true", help="one tick, then exit")
    r.add_argument("--tick-seconds", type=float, default=DEFAULT_TICK_S)
    r.add_argument("--heartbeat-seconds", type=float, default=DEFAULT_HEARTBEAT_S)
    r.add_argument("--no-notify", action="store_true", help="do not send phone alerts (tests)")
    it = sub.add_parser("install-task", help="register the windowless Windows Scheduled Task and exit")
    it.add_argument("--logon-type", choices=("interactive", "s4u"), default="interactive")
    it.add_argument("--restart-minutes", type=int, default=5)
    it.add_argument("--task-name", default=TASK_NAME)
    it.add_argument("--print-only", action="store_true", help="print the PowerShell command, register nothing")
    args = ap.parse_args(argv)

    if args.cmd == "install-task":
        cmd = build_install_task_ps(ROOT, task_name=args.task_name, logon_type=args.logon_type,
                                    restart_minutes=args.restart_minutes)
        if args.print_only:
            print(cmd)
            return 0
        out = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", cmd],
                             capture_output=True, text=True, check=False)
        print((out.stdout or "").strip() or (out.stderr or "").strip()[-2000:])
        return out.returncode

    root = Path(args.project_root).resolve()
    return run_daemon(
        project_root=root,
        work_dir=_path_or_none(args.work_dir),
        data_dir=_path_or_none(args.data_dir),
        kill_switch_path=_path_or_none(args.kill_switch),
        credentials_path=_path_or_none(args.credentials),
        main_bot_accounts_dir=_path_or_none(args.main_bot_accounts_dir),
        log_path=args.log,
        once=bool(args.once),
        tick_seconds=max(0.2, float(args.tick_seconds)),
        heartbeat_seconds=max(0.2, float(args.heartbeat_seconds)),
        notifier=None if args.no_notify else default_notifier(),
    )


if __name__ == "__main__":
    sys.exit(main())
