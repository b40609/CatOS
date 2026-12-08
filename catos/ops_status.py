"""Read-only operations & watchdog status view (`/api/workspace/ops-status`).

Strictly read-only against local disk artifacts written by external watchdogs,
schedulers, and the radar scanner:
- `outputs/portfolio-soak-guard/last_check.json` & `alerts.jsonl`
- `outputs/core-portfolio/soak_attestations.jsonl` (strict line-by-line hash-chain verification)
- `outputs/core-portfolio/dev-pause.lock`
- `~/.catos/owner-alert.json` (presence & target existence check ONLY; never reads or returns OmniKeep secrets)
- `outputs/demo-bot-guardian/{last_check.json, autostart_check.json, autostart.disabled, alerts.jsonl}`
- `data/intel_radar.sqlite3` (read-only SQLite URI; never creates or writes DB)

Never imports `catos_lite`, never touches trading locks, never reads exchange keys, never mutates state.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
from typing import Any

CONTRACT = "catos.ops-status.v1"
SOAK_STALE_S = 900          # 15 minutes (10m schedule + grace)
DEMO_WATCH_STALE_MS = 900_000
INTEL_STALE_S = 900         # 15 minutes (5m schedule + grace)
DEV_PAUSE_DEFAULT_EXPIRE_H = 4
RECENT_ALERTS_LIMIT = 8


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts or not isinstance(ts, str):
        return None
    try:
        text = ts.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def _iso_ms(ts: str | None) -> int | None:
    dt = _parse_iso(ts)
    return int(dt.timestamp() * 1000) if dt is not None else None


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else None
    except (OSError, ValueError):
        return None


def _read_recent_alerts(path: Path, limit: int = RECENT_ALERTS_LIMIT) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    for raw in lines[-max(limit * 3, 24):]:
        text = raw.strip()
        if not text:
            continue
        try:
            obj = json.loads(text)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        rows.append(
            {
                "time": obj.get("time"),
                "key": obj.get("key"),
                "message": str(obj.get("message") or "")[:300],
                "cleared": obj.get("cleared"),
                "notified": obj.get("notified"),
                "external": obj.get("external"),
                "external_detail": str(obj.get("external_detail") or "")[:120] or None,
            }
        )
    return rows[-limit:][::-1]


def _canonical_hash(record_without_hash: dict[str, Any]) -> str:
    payload = json.dumps(record_without_hash, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def inspect_attestations(path: Path) -> dict[str, Any]:
    """Strictly parse every non-blank line and verify the hash chain of `soak_attestations.jsonl`."""
    if not path.is_file():
        return {
            "exists": False,
            "empty": True,
            "rows": 0,
            "unparseable_lines": 0,
            "chain_ok": False,
            "latest_day": None,
            "latest_soak_day": None,
            "latest_all_passed": None,
            "errors": ["尚無日結憑證檔案"],
        }
    try:
        raw_lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        return {
            "exists": True,
            "empty": True,
            "rows": 0,
            "unparseable_lines": 1,
            "chain_ok": False,
            "latest_day": None,
            "latest_soak_day": None,
            "latest_all_passed": None,
            "errors": [f"日結憑證無法讀取（{type(exc).__name__}）"],
        }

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
        except ValueError:
            unparseable += 1
            errors.append(f"line {line_no}: JSON 格式損毀")
            expected_prev = "<BROKEN_JSON_LINE>"
            continue
        if not isinstance(obj, dict):
            unparseable += 1
            errors.append(f"line {line_no}: 非 JSON 物件")
            expected_prev = "<BROKEN_JSON_LINE>"
            continue

        day = str(obj.get("taipei_day") or "")
        if not day:
            errors.append(f"line {line_no}: 缺少 taipei_day")
        elif day in seen_days:
            errors.append(f"line {line_no}: 重複 taipei_day ({day})")
        else:
            seen_days.add(day)

        prev = str(obj.get("prev_sha256") or "")
        if prev != expected_prev:
            errors.append(f"line {line_no}: prev_sha256 不符")
        given_hash = str(obj.get("sha256") or "")
        body = {k: v for k, v in obj.items() if k != "sha256"}
        calc = _canonical_hash(body)
        if not given_hash or given_hash != calc:
            errors.append(f"line {line_no}: sha256 校驗失敗")
        expected_prev = given_hash or "<MISSING_SHA256>"
        valid_rows.append(obj)

    empty = non_blank == 0
    if empty:
        errors.append("日結憑證檔案為空")

    latest = valid_rows[-1] if valid_rows else None
    return {
        "exists": True,
        "empty": empty,
        "rows": len(valid_rows),
        "unparseable_lines": unparseable,
        "chain_ok": (not empty) and len(errors) == 0,
        "latest_day": latest.get("taipei_day") if latest else None,
        "latest_soak_day": latest.get("soak_day") if latest else None,
        "latest_all_passed": latest.get("all_passed") if latest else None,
        "errors": errors[:8],
    }


def inspect_dev_pause(path: Path, now_utc: datetime) -> dict[str, Any]:
    if not path.is_file():
        return {"active": False, "expired": False, "until_utc": None, "reason": ""}
    try:
        raw = path.read_text(encoding="utf-8").strip()
        info = json.loads(raw) if raw.startswith("{") else {"note": raw}
        if not isinstance(info, dict):
            info = {}
    except (OSError, ValueError):
        info = {}
    until = _parse_iso(info.get("until_utc"))
    if until is None:
        try:
            mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
            until = mtime + timedelta(hours=DEV_PAUSE_DEFAULT_EXPIRE_H)
        except OSError:
            return {"active": False, "expired": False, "until_utc": None, "reason": ""}
    if now_utc <= until:
        return {
            "active": True,
            "expired": False,
            "until_utc": until.isoformat(),
            "reason": str(info.get("note") or "dev_maintenance")[:120],
        }
    return {
        "active": False,
        "expired": True,
        "until_utc": until.isoformat(),
        "reason": "dev_pause_lock_expired",
    }


def inspect_owner_alert(config_path: Path | None) -> dict[str, Any]:
    """Check whether `~/.catos/owner-alert.json` is configured & reachable without exposing secrets/paths."""
    base = {
        "windows_toast_available": sys.platform == "win32",
        "configured": False,
        "omnikeep_ready": False,
        "status": "not_configured",
        "config_file_name": config_path.name if config_path is not None else "owner-alert.json",
    }
    if config_path is None or not config_path.is_file():
        return base
    base["configured"] = True
    try:
        cfg = json.loads(config_path.read_text(encoding="utf-8"))
        if not isinstance(cfg, dict):
            base["status"] = "config_unreadable"
            return base
        om_root = Path(str(cfg["omnikeep_root"]))
        om_py = Path(str(cfg["python"]))
    except (OSError, ValueError, KeyError, TypeError):
        base["status"] = "config_unreadable"
        return base

    if not (om_root / "app" / "owner_alert.py").is_file():
        base["status"] = "omnikeep_not_found"
        return base
    if not om_py.is_file():
        base["status"] = "omnikeep_python_not_found"
        return base
    base["omnikeep_ready"] = True
    base["status"] = "ready"
    return base


def inspect_soak_guard(
    state_dir: Path,
    portfolio_dir: Path,
    now_utc: datetime,
) -> dict[str, Any]:
    last_raw = _read_json(state_dir / "last_check.json")
    last_check: dict[str, Any] = {
        "available": False,
        "checked_at_utc": None,
        "age_s": None,
        "stale": True,
        "status": "never_ran",
        "server_healthy": None,
        "taipei_day": None,
        "soak_day": None,
        "clean_streak_days": None,
        "window_state": None,
        "equity_usdt": None,
        "invariants_passed": None,
        "invariants_total": None,
        "problems": [],
    }
    if last_raw is not None:
        checked_dt = _parse_iso(last_raw.get("checked_at_utc"))
        age_s = max(0, int((now_utc - checked_dt).total_seconds())) if checked_dt is not None else None
        ev = last_raw.get("evaluation") if isinstance(last_raw.get("evaluation"), dict) else {}
        inv = ev.get("invariants") if isinstance(ev.get("invariants"), dict) else {}
        passed = sum(1 for v in inv.values() if isinstance(v, dict) and v.get("passed") is True)
        total = len(inv)
        problems = last_raw.get("problems")
        if isinstance(problems, list) and problems:
            prob_list = [str(p)[:200] for p in problems[:8]]
        elif isinstance(last_raw.get("findings"), list):
            prob_list = [
                str(f.get("message") or f.get("key") or "")[:200]
                for f in last_raw["findings"][:8]
                if isinstance(f, dict) and (f.get("message") or f.get("key"))
            ]
        else:
            prob_list = []
        last_check = {
            "available": True,
            "checked_at_utc": last_raw.get("checked_at_utc"),
            "age_s": age_s,
            "stale": age_s is None or age_s > SOAK_STALE_S,
            "status": str(last_raw.get("status") or "unknown"),
            "server_healthy": last_raw.get("server_healthy"),
            "taipei_day": last_raw.get("taipei_day"),
            "soak_day": last_raw.get("soak_day"),
            "clean_streak_days": last_raw.get("clean_streak_days"),
            "window_state": ev.get("window_state"),
            "equity_usdt": ev.get("equity_usdt"),
            "invariants_passed": passed if total > 0 else None,
            "invariants_total": total if total > 0 else None,
            "problems": prob_list,
        }

    return {
        "last_check": last_check,
        "attestations": inspect_attestations(portfolio_dir / "soak_attestations.jsonl"),
        "dev_pause": inspect_dev_pause(portfolio_dir / "dev-pause.lock", now_utc),
        "recent_alerts": _read_recent_alerts(state_dir / "alerts.jsonl"),
    }


def inspect_demo_bot_watch(watch_dir: Path, now_ms: int) -> dict[str, Any]:
    g_raw = _read_json(watch_dir / "last_check.json")
    a_raw = _read_json(watch_dir / "autostart_check.json")

    g_ms = _iso_ms(g_raw.get("checked_at")) if g_raw else None
    g_findings_raw = (g_raw or {}).get("findings")
    g_findings = [
        {"problem": str(f.get("problem") or ""), "message": str(f.get("message") or "")[:200]}
        for f in (g_findings_raw if isinstance(g_findings_raw, list) else [])
        if isinstance(f, dict)
    ][:8]

    a_ms = _iso_ms(a_raw.get("checked_at")) if a_raw else None

    return {
        "guardian": {
            "available": g_raw is not None,
            "checked_at_ms": g_ms,
            "stale": g_ms is None or (now_ms - g_ms) > DEMO_WATCH_STALE_MS,
            "verdict": (g_raw or {}).get("verdict"),
            "findings": g_findings,
        },
        "autostart": {
            "available": a_raw is not None,
            "checked_at_ms": a_ms,
            "stale": a_ms is None or (now_ms - a_ms) > DEMO_WATCH_STALE_MS,
            "action": (a_raw or {}).get("action"),
            "reason": (a_raw or {}).get("reason"),
            "disabled": (watch_dir / "autostart.disabled").exists(),
        },
        "recent_alerts": _read_recent_alerts(watch_dir / "alerts.jsonl", limit=5),
    }


def inspect_intel_scanner(db_path: Path, now_ms: int) -> dict[str, Any]:
    if not db_path.is_file():
        return {
            "available": False,
            "last_scan_ts_ms": None,
            "age_s": None,
            "stale": True,
            "universe_n": None,
            "deep_n": None,
            "latency_ms": None,
            "error_count": 0,
            "open_cards_count": 0,
        }
    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=1.5)
        try:
            conn.row_factory = sqlite3.Row
            scan_row = conn.execute(
                "SELECT ts_ms, universe_n, deep_n, latency_ms, errors_json FROM scans ORDER BY ts_ms DESC LIMIT 1"
            ).fetchone()
            open_row = None
            try:
                open_row = conn.execute("SELECT COUNT(*) AS n FROM cards WHERE state='open'").fetchone()
            except sqlite3.Error:
                open_row = None
        finally:
            conn.close()
    except sqlite3.Error:
        return {
            "available": False,
            "last_scan_ts_ms": None,
            "age_s": None,
            "stale": True,
            "universe_n": None,
            "deep_n": None,
            "latency_ms": None,
            "error_count": 0,
            "open_cards_count": 0,
        }

    if scan_row is None:
        return {
            "available": True,
            "last_scan_ts_ms": None,
            "age_s": None,
            "stale": True,
            "universe_n": None,
            "deep_n": None,
            "latency_ms": None,
            "error_count": 0,
            "open_cards_count": int(open_row["n"]) if open_row else 0,
        }

    ts_ms = int(scan_row["ts_ms"])
    age_s = max(0, int((now_ms - ts_ms) / 1000))
    try:
        errs = json.loads(scan_row["errors_json"] or "[]")
        err_n = len(errs) if isinstance(errs, list) else 0
    except ValueError:
        err_n = 0

    return {
        "available": True,
        "last_scan_ts_ms": ts_ms,
        "age_s": age_s,
        "stale": age_s > INTEL_STALE_S,
        "universe_n": scan_row["universe_n"],
        "deep_n": scan_row["deep_n"],
        "latency_ms": scan_row["latency_ms"],
        "error_count": err_n,
        "open_cards_count": int(open_row["n"]) if open_row else 0,
    }


def collect_ops_status(
    *,
    soak_state_dir: Path,
    portfolio_dir: Path,
    demo_watch_dir: Path,
    owner_alert_path: Path | None,
    intel_db_path: Path,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    now = now_utc or datetime.now(UTC)
    now_ms = int(now.timestamp() * 1000)
    return {
        "contract": CONTRACT,
        "observed_at": now.isoformat(),
        "soak_guard": inspect_soak_guard(soak_state_dir, portfolio_dir, now),
        "owner_alert": inspect_owner_alert(owner_alert_path),
        "demo_bot_watch": inspect_demo_bot_watch(demo_watch_dir, now_ms),
        "intel_scanner": inspect_intel_scanner(intel_db_path, now_ms),
    }


def _default_owner_alert_path() -> Path:
    override = os.environ.get("CATOS_OWNER_ALERT")
    return Path(override) if override else Path.home() / ".catos" / "owner-alert.json"


def mount_ops_status(
    app,
    *,
    soak_state_dir: Path,
    portfolio_dir: Path,
    demo_watch_dir: Path,
    owner_alert_path: Path | None = None,
    intel_db_path: Path,
    use_default_owner_alert: bool = True,
):
    resolved_alert = owner_alert_path if owner_alert_path is not None else (
        _default_owner_alert_path() if use_default_owner_alert else None
    )

    @app.get("/api/workspace/ops-status")
    def ops_status():
        return collect_ops_status(
            soak_state_dir=soak_state_dir,
            portfolio_dir=portfolio_dir,
            demo_watch_dir=demo_watch_dir,
            owner_alert_path=resolved_alert,
            intel_db_path=intel_db_path,
        )

    return app
