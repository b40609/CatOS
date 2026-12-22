"""Tick the shadow-follow slots once per UTC day, after the archive refresh (paper only, never an order).

A tick marks each virtual slot, books its funding and rebalances it on paper. It writes the shadow ledger
(``shadow_follow.sqlite3``) and nothing else of the portfolio: no API key, no order, no Kill-Switch, no main
ledger. Prices come from two public OKX endpoints (tickers, candles); signals and funding from the archive that
``shadow_archive_update.py`` keeps current. K3 needs the measured spread, which only these live prices have.

    .venv/Scripts/python.exe  -B tools/shadow_daily_tick.py              # tick what is still due today
    .venv/Scripts/pythonw.exe -B tools/shadow_daily_tick.py --daily      # scheduled: the same, plus alerts
    .venv/Scripts/python.exe  -B tools/shadow_daily_tick.py --install-task --logon-type interactive|s4u
    .venv/Scripts/python.exe  -B tools/shadow_daily_tick.py --install-task --print-only

The task runs every 30 minutes. A slot that accepted the bar closed at 00:00 UTC is done for the day, so later
runs do nothing. Until the archive covers that midnight nothing is ticked. A missed day is not made up for.

State: ``outputs/shadow-daily-tick/`` (``last_check.json``, ``alerts.jsonl``, ``errors.log``).
Exit code: 0 done for today, 2 still waiting or blocked, 1 this tool itself failed.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import time

REPO = Path(__file__).resolve().parents[1]
for _entry in (str(REPO), str(Path(__file__).resolve().parent)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import demo_bot_notify as notifier
import shadow_archive_update as archive

from catos_lite.process_lock import SingleInstanceLock
from catos_lite.shadow_follow import ShadowFollowEngine
from catos_lite.strategy_approval import StrategyApprovalLedger

DAY_MS = archive.DAY_MS
SOURCE = "live_okx"
LEDGER = "shadow_follow.sqlite3"
ALERT_AFTER_MS = 3 * archive.HOUR_MS  # the archive refresh already speaks up after two

WORK_DIR = REPO / "outputs" / "core-portfolio"
STATE_DIR = REPO / "outputs" / "shadow-daily-tick"
TASK_NAME = "CatOS-Shadow-DailyTick"
TASK_COMMAND = r"tools\shadow_daily_tick.py --daily"
TITLE = "CatOS 影子跟跑每日記帳"


def archive_gap(data_dir: Path, midnight_ms: int) -> str | None:
    """Why today's signals cannot be computed yet, or None."""
    try:
        for inst_id in archive.SWAPS:
            if not archive.read_instrument(data_dir, inst_id).covers(midnight_ms):
                return f"{inst_id} 還沒補到 {archive.okx.utc_iso(midnight_ms)}"
    except archive.ArchiveError as exc:
        return str(exc)
    return None


def tick(*, root: Path, work_dir: Path, data_dir: Path, state_dir: Path, now_ms: int | None, fetcher=None) -> dict:
    midnight = (int(time.time() * 1000) if now_ms is None else now_ms) // DAY_MS * DAY_MS
    out: dict = {"status": "current", "error": None, "day_close_utc": archive.okx.utc_iso(midnight), "ticked": {}}
    if not (work_dir / LEDGER).is_file():  # opening the engine would create an empty one
        return dict(out, status="no_slots", error="找不到影子帳本，還沒登記槽位")
    approvals = os.environ.get("CATOS_PORTFOLIO_STRATEGY_APPROVALS")
    engine = ShadowFollowEngine(
        project_root=root,
        work_dir=work_dir,
        data_dir=data_dir,
        fetcher=fetcher,
        approval_ledger=StrategyApprovalLedger(
            Path(approvals) if approvals else work_dir / "strategy-approvals" / "approvals.jsonl"
        ),
    )

    def survey() -> list[str]:
        slots = engine.list_slots()
        out["slots"] = {s["slot_id"]: s["kill_status"] for s in slots}
        return [s["slot_id"] for s in slots if s["state"] == "running" and (s["last_bar_ms"] or 0) < midnight]

    due = survey()
    if not out["slots"]:
        return dict(out, status="no_slots", error="影子帳本裡沒有槽位")
    if not due:
        return out
    gap = archive_gap(data_dir, midnight)
    if gap is not None:
        return dict(out, status="waiting_archive", error=gap)
    for slot_id in due:
        try:
            result = engine.tick_slot(slot_id, trigger="schedule", source=SOURCE, now_ms=now_ms)["status"]
        except Exception as exc:  # noqa: BLE001 - one broken slot must not cost the others their day
            archive.log_error(state_dir)
            result = f"error:{type(exc).__name__}"
        out["ticked"][slot_id] = result
    left = survey()
    out["status"] = "behind" if left else "ticked"
    if left:
        out["error"] = "；".join(f"{slot_id} {out['ticked'].get(slot_id, '')}" for slot_id in left)
    return out


def problem(out: dict, now_ms: int) -> tuple[str, str] | None:
    """``(key, message)`` worth telling the owner, or None while there is still time to retry quietly."""
    if out["status"] in ("current", "ticked") or now_ms % DAY_MS < ALERT_AFTER_MS:
        return None
    return "shadow_tick_behind", (
        f"今天的影子跟跑還沒記帳（{out['status']}：{out['error']}）。部位不會被動到，但今天沒補上就不計入 60 天。"
        f"每 {archive.TASK_INTERVAL_MINUTES} 分鐘會自動重試。"
        "要立刻處理：先執行 tools/shadow_archive_update.py，再執行 tools/shadow_daily_tick.py。"
    )


def run_once(
    *,
    root: Path = REPO,
    work_dir: Path = WORK_DIR,
    data_dir: Path,
    state_dir: Path = STATE_DIR,
    now_ms: int | None = None,
    fetcher=None,
    local=archive.silent,
    remote=archive.silent,
) -> dict:
    checked_ms = int(time.time() * 1000) if now_ms is None else now_ms
    state_dir.mkdir(parents=True, exist_ok=True)
    lock = SingleInstanceLock(state_dir / "tick.lock")
    if not lock.acquire(purpose="shadow_daily_tick"):
        return {"status": "busy", "error": None}
    try:
        out = tick(
            root=root, work_dir=work_dir, data_dir=data_dir, state_dir=state_dir, now_ms=now_ms, fetcher=fetcher
        )
        out["checked_at_utc"] = archive.okx.utc_iso(checked_ms)
        told = problem(out, checked_ms)
        notifier.settle(state_dir, {told[0]} if told else set(), checked_ms, remote=remote)
        if told:
            notifier.deliver(state_dir, told[0], TITLE, told[1], checked_ms, local=local, remote=remote)
        notifier.save(state_dir / "last_check.json", out)
        return out
    finally:
        lock.release()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Tick the paper-only shadow-follow slots once per UTC day")
    ap.add_argument("--work-dir", type=Path, default=WORK_DIR, help="folder of shadow_follow.sqlite3")
    ap.add_argument("--data-dir", type=Path, default=None, help="archive folder (default data/okx/btcdom-research)")
    ap.add_argument("--state-dir", type=Path, default=STATE_DIR)
    ap.add_argument("--daily", action="store_true", help="scheduled mode: alert when the day is still not booked")
    ap.add_argument("--install-task", action="store_true", help="register or update the Windows scheduled task and exit")
    ap.add_argument("--logon-type", choices=("interactive", "s4u"), default="interactive")
    ap.add_argument("--print-only", action="store_true", help="with --install-task: print the command, register nothing")
    args = ap.parse_args(argv)

    if args.install_task:
        task = {"task_name": TASK_NAME, "command": TASK_COMMAND}
        if args.print_only:
            print(archive.build_install_task_ps(logon_type=args.logon_type, **task))
            return 0
        return archive.install_task(args.logon_type, **task)

    local, remote = (notifier.toast, notifier.external) if args.daily else (archive.silent, archive.silent)
    try:
        out = run_once(
            work_dir=args.work_dir, data_dir=args.data_dir or archive.default_archive_dir(), state_dir=args.state_dir,
            local=local, remote=remote,
        )
    except Exception:  # noqa: BLE001 - a windowless task has nowhere else to show this
        return archive.own_failure(args.state_dir, local, remote, title=TITLE)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["status"] in ("current", "ticked", "busy") else 2


if __name__ == "__main__":
    sys.exit(main())
