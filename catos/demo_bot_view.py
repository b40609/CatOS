"""OKX Demo Bot workspace routes: read-only run views plus localhost UI approval/launch controls.

Reads the run folders the Bot writes (manifest.json, status.json, events.jsonl) and the
two scheduled tasks' traces (``outputs/demo-bot-guardian``). Control routes
(``/api/workspace/demo-bot/deployable``, ``preflight``, ``approve-and-start``,
``runs/{run_id}/stop``, ``approvals/{approval_id}/revoke``) are mounted via
``catos/demo_bot_control.py`` (user authorised 2026-12-02).
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re

from fastapi import HTTPException

from catos.demo_bot_control import DemoBotControlService, mount_demo_bot_control, next_decision_ms
from catos.demo_bot_liveness import UNPROTECTED_GRACE_MS, protection_gap, read_heartbeat, running_problem

CONTRACT = "catos.demo-bot.v1"
RUN_ID = re.compile(r"^[0-9a-f]{32}$")
MAX_RUNS = 30
MAX_EVENTS = 60
WATCHER_MAX_MS = 900_000  # three missed five-minute runs of a scheduled task
# Events kept for the UI and the fields each may show; anything else is left out (the manifest
# copy in "started" carries the approval record, which the UI does not need).
EVENT_FIELDS = {
    "started": ("resumed", "missed"), "stopped": ("reason",), "fill": ("leg",),
    "order": (), "protection": ("price", "side", "algo_id"), "protection_alert": ("alert",),
    "protection_altered": ("algo_id",), "protection_config": ("ratio", "source"),
    "protection_config_changed": ("previous", "ratio", "source"), "protection_left": (),
    "protection_wait": ("reason",), "kill_switch": (), "hard_kill_switch": (), "flatten": (),
    "flatten_done": (), "flatten_failed": (), "soft_latched": (), "soft_rearmed": (),
    "soft_rearm_refused": (), "risk": ("reasons", "mode"), "day_basis": (), "read_retry": ("code", "attempt"),
    "status_write_failed": ("error",), "resume_input": ("disposition",), "resume_intent": (), "previous_run_unsettled": (),
}


def _iso_ms(text):
    try:
        return int(datetime.fromisoformat(text).timestamp() * 1000)
    except (TypeError, ValueError):
        return None


def _read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _events(run_dir):
    try:
        lines = (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue  # a line being written right now
        if isinstance(row, dict) and isinstance(row.get("kind"), str):
            rows.append(row)
    return rows


def _summary(run_dir, now_ms):
    manifest = _read_json(run_dir / "manifest.json")
    if manifest.get("mode") != "okx-demo-bot":
        raise ValueError("not a demo bot run")
    try:
        status = _read_json(run_dir / "status.json")
    except FileNotFoundError:
        status = {}
    profile = manifest.get("profile") or {}
    tf = profile.get("timeframe_ms")
    updated = _iso_ms(status.get("updated_at"))
    # Running but not believed (no new bar for over two bars, or the heartbeat stopped): the
    # rule is shared with the watch tool and the Guardian (catos.demo_bot_liveness).
    heartbeat = read_heartbeat(run_dir)
    liveness = running_problem(status, heartbeat, tf, now_ms)
    # Holding a position with no confirmed disaster stop on OKX for over the grace (review F2).
    gap = protection_gap(run_dir, status, heartbeat) if status.get("state") == "running" else None
    unprotected = gap is not None and (gap[0] is None or now_ms - gap[0] > UNPROTECTED_GRACE_MS)
    state = status.get("state", "unknown")
    last_bar_open_ms = status.get("last_bar_open_ms")
    return dict(
        run_id=run_dir.name, created_at_ms=_iso_ms(manifest.get("created_at")),
        state=state, stale=liveness is not None, liveness=liveness,
        unprotected=unprotected, unprotected_why=gap[1] if unprotected else None,
        stop_reason=status.get("stop_reason"),
        bars=status.get("bars", 0), fills=status.get("fills", 0), position=status.get("position"),
        last_bar_open_ms=last_bar_open_ms,
        next_decision_at_ms=next_decision_ms(state, liveness is not None, tf, last_bar_open_ms, now_ms),
        updated_at_ms=updated, finished_at_ms=_iso_ms(status.get("finished_at")),
        strategy_id=profile.get("strategy_id"), version=profile.get("version"),
        parameters=profile.get("parameters"), timeframe_ms=tf, quantity=profile.get("quantity"),
        inst_id=profile.get("inst_id"), disaster_stop=manifest.get("disaster_stop"),
        approval_id=manifest.get("approval_id"), starting_equity=manifest.get("starting_equity"),
        resumes=len(manifest.get("resumes") or []))


def _detail(run_dir, now_ms):
    from catos.demo_bot import _hint
    summary = _summary(run_dir, now_ms)
    events = _events(run_dir)
    last_bar = next((e for e in reversed(events) if e["kind"] == "bar"), None)
    protection = None
    for event in events:
        if event["kind"] == "protection":
            protection = None if event.get("price") is None else dict(
                price=event["price"], side=event.get("side"), algo_id=event.get("algo_id"),
                since_ms=_iso_ms(event.get("time")))
    fills = []
    for event in events:
        if event["kind"] != "fill":
            continue
        rows = event.get("fills") or []
        try:
            quantity = sum((Decimal(str(r.get("quantity", "0"))) for r in rows), Decimal("0"))
        except InvalidOperation:
            quantity = Decimal("0")
        fills.append(dict(time_ms=_iso_ms(event.get("time")), leg=event.get("leg"),
                          cl_ord_id=(event.get("row") or {}).get("cl_ord_id"),
                          state=(event.get("row") or {}).get("state"),
                          quantity=(event.get("row") or {}).get("filled"),
                          side="buy" if quantity > 0 else "sell",
                          prices=[r.get("price") for r in rows], fees=[r.get("fee") for r in rows]))
    shown = []
    for event in events:
        fields = EVENT_FIELDS.get(event["kind"])
        if fields is None:
            continue
        shown.append(dict(time_ms=_iso_ms(event.get("time")), kind=event["kind"],
                          **{k: event[k] for k in fields if k in event}))
    bar = None if last_bar is None else dict(
        open_time_ms=(last_bar.get("bar") or {}).get("open_time_ms"), close=(last_bar.get("bar") or {}).get("close"),
        mark=last_bar.get("mark"), equity=last_bar.get("equity"), disposition=last_bar.get("disposition"),
        reason=last_bar.get("reason"), target=last_bar.get("target"), risk_reasons=last_bar.get("risk_reasons") or [],
        time_ms=_iso_ms(last_bar.get("time")))
    return dict(summary, last_bar=bar, protection=protection, fill_rows=fills[::-1], events=shown[::-1][:MAX_EVENTS],
                stop_hint=_hint(summary["stop_reason"]) if summary["stop_reason"] else None)


def _task(path, now_ms, fields):
    """What a scheduled task last wrote: never ran here, or when, and whether that is too long ago."""
    try:
        seen = _read_json(path)
        checked = _iso_ms(seen.get("checked_at"))
    except (OSError, ValueError, AttributeError):
        return dict(checked_at_ms=None, stale=True)
    return dict(checked_at_ms=checked, stale=checked is None or now_ms - checked > WATCHER_MAX_MS,
                **{name: seen.get(name) for name in fields})


def _watch(watch_dir, now_ms):
    guardian = _task(watch_dir / "last_check.json", now_ms, ("verdict",))
    try:
        findings = _read_json(watch_dir / "last_check.json").get("findings") or []
        guardian["findings"] = [dict(problem=item.get("problem"), message=item.get("message"))
                                for item in findings if isinstance(item, dict)][:10]
    except (OSError, ValueError, AttributeError):
        guardian["findings"] = []
    autostart = _task(watch_dir / "autostart_check.json", now_ms, ("action", "reason"))
    autostart["disabled"] = (watch_dir / "autostart.disabled").exists()
    return dict(guardian=guardian, autostart=autostart)


def _now_ms():
    return int(datetime.now(timezone.utc).timestamp() * 1000)


def mount_demo_bot(
    app,
    *,
    root,
    watch_dir=None,
    loaded_build=None,
    build_fn=None,
    approvals_path=None,
    kill_path=None,
    accounts_dir=None,
    client_factory=None,
    launcher=None,
    handshake_timeout_s=6.0,
    poll_interval_s=0.25,
):
    root = Path(root)
    watch_dir = root.parent / "demo-bot-guardian" if watch_dir is None else Path(watch_dir)
    if build_fn is None:
        from catos.workspace_api import workspace_build
        build_fn = workspace_build
    if loaded_build is None:
        loaded_build = build_fn()
    control = DemoBotControlService(
        root=root,
        build_fn=build_fn,
        loaded_build=loaded_build,
        approvals_path=approvals_path,
        kill_path=kill_path,
        accounts_dir=accounts_dir,
        client_factory=client_factory,
        launcher=launcher,
        handshake_timeout_s=handshake_timeout_s,
        poll_interval_s=poll_interval_s,
    )
    mount_demo_bot_control(app, control)

    def run_dirs():
        if not root.is_dir():
            return []
        found = []
        for path in root.iterdir():
            if RUN_ID.match(path.name) and (path / "manifest.json").is_file():
                found.append(path)
        return found

    @app.get("/api/workspace/demo-bot")
    def overview():
        now = _now_ms()
        runs = []
        for path in run_dirs():
            try:
                runs.append(_summary(path, now))
            except (OSError, ValueError, TypeError, AttributeError):
                continue
        runs.sort(key=lambda r: r["created_at_ms"] or 0, reverse=True)
        runs = runs[:MAX_RUNS]
        current = None
        if runs:
            try:
                current = _detail(root / runs[0]["run_id"], now)
            except (OSError, ValueError, TypeError, AttributeError):
                current = None
        return dict(contract=CONTRACT, runs=runs, current=current, watch=_watch(watch_dir, now), observed_at_ms=now)

    @app.get("/api/workspace/demo-bot/runs/{run_id}")
    def run(run_id: str):
        if not RUN_ID.match(run_id) or not (root / run_id / "manifest.json").is_file():
            raise HTTPException(404, "run_not_found")
        try:
            return dict(contract=CONTRACT, run=_detail(root / run_id, _now_ms()))
        except (OSError, ValueError, TypeError, AttributeError):
            raise HTTPException(503, "run_unreadable") from None

    return app
