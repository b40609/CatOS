"""Localhost UI control plane for OKX Demo Bot approval, preflight and launch.

Authorised by the user on 2026-12-02 ("同意新增介面核准，CLI 保留給進階用戶"):
- Users can inspect a strategy's behaviour, simulated capital, risk limits and
  automated read-only preflight checks (source hash, restart consistency,
  Kill-Switch, running Bot, OKX Demo account equity/positions/orders/algos)
  directly in CatOS (127.0.0.1:8770), type the confirmation word, and approve
  + launch the OKX Demo Bot without leaving the app for PowerShell.
- CLI (`python -m catos.cli strategy approve/revoke`, `demo bot`) remains fully
  supported for advanced users and shares the exact same hash-chained
  `approvals.jsonl` file (guarded by a sidecar lock).
- Agents must NEVER call the mutation endpoints or click confirmation on behalf
  of the user (AGENTS.md 紅線). Isolated tests inject temporary roots, fake
  clients and mock launchers so real credentials and live Demo runs are untouched.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess
import sys
import threading
import time
import uuid

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from catos import kill_switch, research, research_catalog, research_trades, risk, strategy_approvals
from catos.demo_bot import (
    APPROVALS_COVER_DEMO_SINCE,
    AUTHORIZED_INSTRUMENTS,
    BOT_ID,
    RESUME_CANDLES,
    _hint,
    _percent,
    accounts_directory,
)
from catos.demo_bot_liveness import claimed_running, judge, newest_run
from catos.local_sim_r4 import atomic_json
from catos.local_sim_replay import worker_config
from catos.okx_demo import DemoError, account_issues, credentials_path

D = Decimal
CONTRACT = "catos.demo-bot.v1"
START_CONFIRM_WORD = "啟動模擬盤"
REVOKE_CONFIRM_WORD = "撤銷"
DEFAULT_DISASTER_STOP_PCT = "10"
PREFLIGHT_TTL_S = 300
MAX_PREFLIGHT_TOKENS = 32
MAX_BODY_BYTES = 8192
MAX_IDEMPOTENT = 64
REQUEST_ID_RE = re.compile(r"^[0-9a-f]{32}$")
TOKEN_RE = re.compile(r"^[0-9a-f]{32}$")
RUN_ID_RE = re.compile(r"^[0-9a-f]{32}$")
APPROVAL_ID_RE = re.compile(r"^[0-9a-f]{32}$")

TIMEFRAME_LABELS = {
    300_000: "5 分鐘",
    900_000: "15 分鐘",
    3_600_000: "1 小時",
    14_400_000: "4 小時",
    86_400_000: "日線（1D UTC · 台北 08:00 收盤）",
}

STRATEGY_PLAIN_GUIDE = {
    "core-tsmom-1d": {
        "what_it_does": "每天台北 08:00 日線收盤後，綜合 30／91／365 日趨勢動能與 60 日波動率自動計算多空目標倉位，並設 20% 緩衝帶減少無效換手。",
        "exit_rule": "趨勢轉弱或反轉時於次日 08:00 收盤自動減倉、平倉或反手；持倉期間搭配交易所端保底停損與帳戶日損風控。",
        "default_timeframe_ms": 86_400_000,
    },
    "donchian-breakout": {
        "what_it_does": "收盤突破近 N 根高點做多、跌破近 N 根低點做空，屬於經典順勢突破策略。",
        "exit_rule": "收盤跌破或突破出場通道時平倉或反手；持倉期間受交易所端保底停損與帳戶日損風控保護。",
        "default_timeframe_ms": 900_000,
    },
    "example-sma-cross": {
        "what_it_does": "以短長兩條收盤簡單移動平均線交叉判斷趨勢方向，快線上穿慢線偏多、下穿偏空或退場。",
        "exit_rule": "均線反向交叉時於下一根開盤平倉或反手，搭配交易所端保底停損保護。",
        "default_timeframe_ms": 3_600_000,
    },
    "example-rsi-reversion": {
        "what_it_does": "在趨勢均線過濾下，利用短週期 RSI 超賣／超買訊號進行均值回歸進出。",
        "exit_rule": "RSI 回到中性區間或反向極值時於收盤出場，並受保底停損與日損風控保護。",
        "default_timeframe_ms": 14_400_000,
    },
    "example-dual-thrust": {
        "what_it_does": "依近 N 根震幅區間建立上下突破軌道，收盤有效突破軌道即順勢進場。",
        "exit_rule": "收盤穿越反向軌道時平倉或反手，搭配交易所端保底停損保護。",
        "default_timeframe_ms": 14_400_000,
    },
    "example-vol-rebalance": {
        "what_it_does": "依近期實現波動率動態調整多空倉位規模，波動過高時自動避險減倉。",
        "exit_rule": "波動超過避險上限或訊號轉向時減倉出場，並由保底停損與日損風控兜底。",
        "default_timeframe_ms": 14_400_000,
    },
}

PRESET_LABELS = {
    "core-tsmom-1d-btc-5k.json": "推薦 · 5,000 USDT（最多 5 張 · 日線）",
    "core-tsmom-1d-btc-10k.json": "進階 · 10,000 USDT（最多 10 張 · 日線）",
    "donchian-breakout-15m-192-48.json": "15 分鐘突破 · 192／48（1 張）",
    "donchian-breakout-4h-192-48.json": "4 小時突破 · 192／48（1 張）",
    "donchian-breakout-5m-4-2-test.json": "5 分鐘高頻測試 · 4／2（1 張）",
}


class DemoControlError(Exception):
    def __init__(self, detail: str, status: int = 400, extra: dict | None = None):
        super().__init__(detail)
        self.detail = detail
        self.status = status
        self.extra = extra or {}


def _now_ms() -> int:
    return int(datetime.now(timezone.utc).timestamp() * 1000)


def next_decision_ms(
    state: str | None,
    stale: bool,
    timeframe_ms: int | None,
    last_bar_open_ms: int | None,
    now_ms: int,
) -> int | None:
    """Next closed-bar decision timestamp (UTC ms) for an active run, or None."""
    if state != "running" or stale or type(timeframe_ms) is not int or timeframe_ms <= 0:
        return None
    if type(last_bar_open_ms) is int and last_bar_open_ms > 0:
        candidate = last_bar_open_ms + 2 * timeframe_ms
        if candidate > now_ms:
            return candidate
    return ((now_ms // timeframe_ms) + 1) * timeframe_ms


def next_bar_close_ms(timeframe_ms: int, now_ms: int) -> int:
    return ((now_ms // timeframe_ms) + 1) * timeframe_ms


def _strict_json_bytes(raw: bytes):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise DemoControlError("duplicate_json_field", 422)
            result[key] = value
        return result

    def reject(_value):
        raise DemoControlError("invalid_json_constant", 422)

    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=reject, parse_float=reject)
    except DemoControlError:
        raise
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise DemoControlError("invalid_json", 422) from None


def _parse_disaster_stop_pct(raw) -> tuple[Decimal, str]:
    """Accept string like '10' or '10%' or '0' -> (Decimal('0.1'), '10')."""
    if type(raw) is not str or not 1 <= len(raw.strip()) <= 16:
        raise DemoControlError("disaster_stop_invalid", 422)
    text = raw.strip()
    try:
        ratio = _percent(text)
    except Exception as exc:
        raise DemoControlError(f"disaster_stop_invalid:{exc}", 422) from None
    pct = (ratio * D("100")).normalize()
    pct_text = format(pct, "f")
    if "." in pct_text:
        pct_text = pct_text.rstrip("0").rstrip(".") or "0"
    return ratio, pct_text


def _find_demo_approval(profile: dict, path: Path | None) -> dict | None:
    try:
        record = strategy_approvals.find_active(profile, path=path)
    except strategy_approvals.ApprovalError:
        return None
    if record["created_at"] < APPROVALS_COVER_DEMO_SINCE:
        return None
    try:
        artifact, manifest_sha = strategy_approvals.deployment_identity(profile)
    except (strategy_approvals.ApprovalError, ValueError, OSError):
        return None
    if (record["source_sha256"], record["manifest_sha256"]) != (artifact["sha256"], manifest_sha):
        return None
    return record


def _default_profile_for_spec(spec, presets: list[dict]) -> dict:
    if presets:
        return presets[0]["profile"]
    params = {}
    preset_params = (spec.preset or {}).get("parameters") or {}
    for name, low, high in spec.parameters:
        value = preset_params.get(name, low)
        if type(value) is not int or not low <= value <= high:
            value = low
        params[name] = value
    # Satisfy ordering constraints if defaults collide.
    for a, op, b in spec.constraints:
        if op == "<" and params[a] >= params[b]:
            params[b] = min(dict((n, h) for n, _, h in spec.parameters)[b], params[a] + 1)
        elif op == "<=" and params[a] > params[b]:
            params[b] = params[a]
    lookback = params[spec.lookback]
    guide = STRATEGY_PLAIN_GUIDE.get(spec.strategy_id) or {}
    tf = guide.get("default_timeframe_ms", 3_600_000)
    raw = {
        "schema": strategy_approvals.PROFILE_SCHEMA,
        "schema_version": 1,
        "strategy_id": spec.strategy_id,
        "version": spec.version,
        "parameters": params,
        "quantity": "1",
        "inst_id": "BTC-USDT-SWAP",
        "timeframe_ms": tf,
        "warmup_bars": lookback,
        "initial_balance": "5000",
        "fee_rate": "0.0005",
        "slippage_bps": "2",
    }
    return strategy_approvals.validate_profile(raw)


def _inspect_account_guard_readonly(directory: Path, uid: str) -> dict:
    """Strictly read-only probe of ~/.catos/okx-demo-accounts/<uid_hash>.{lock,json}.

    Never creates any file or directory and never acquires the OS file lock (so a
    concurrent autostart or Bot start is never falsely blocked as account_busy;
    real exclusivity is enforced by AccountGuard.acquire() when demo_bot starts).
    """
    if not uid:
        return {"ok": False, "code": "account_uid_missing", "state": None, "busy": False}
    uid_sha256 = hashlib.sha256(("okx-demo:" + uid).encode("utf-8")).hexdigest()
    state_path = Path(directory) / f"{uid_sha256[:32]}.json"
    lock_path = Path(directory) / f"{uid_sha256[:32]}.lock"
    if not lock_path.exists() and not state_path.exists():
        return {"ok": True, "code": "fresh", "state": None, "busy": False, "uid_hash": uid_sha256[:8]}
    if lock_path.exists() and not state_path.exists():
        return {"ok": False, "code": "account_state_missing", "state": None, "busy": False, "uid_hash": uid_sha256[:8]}
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
        ok = (
            type(state) is dict
            and state.get("schema") == "catos.okx-demo-account"
            and state.get("uid_sha256") == uid_sha256
            and type(state.get("soft_latched")) is bool
        )
        if ok and state.get("day") is None:
            ok = state.get("basis") is None
        elif ok:
            ok = (
                type(state.get("day")) is int
                and type(state.get("basis")) is dict
                and type(state["basis"].get("observed_at_ms")) is int
                and D(state["basis"]["equity"]) > 0
                and type(state["basis"].get("digest")) is str
            )
        run = state.get("run") if ok else None
        if run is not None:
            ok = type(run) is dict and type(run.get("dir")) is str and type(run.get("account_id")) is str
    except (OSError, ValueError, ArithmeticError, KeyError, TypeError):
        ok = False
        state = None
    if not ok:
        return {"ok": False, "code": "account_state_unreadable", "state": None, "busy": False, "uid_hash": uid_sha256[:8]}
    return {"ok": True, "code": "ready", "state": state, "busy": False, "uid_hash": uid_sha256[:8]}


def _check_resumable_readonly(
    account_state: dict | None,
    record: dict | None,
    contract: research.ContractSpec,
    position: Decimal,
    timeframe_ms: int,
    now_ms: int,
) -> tuple[bool, str, str | None]:
    """Read-only mirror of DemoBot._resumable_run; returns (ok, reason_code, run_id)."""
    if account_state is None or account_state.get("run") is None:
        return False, "contract_not_flat_at_start", None
    pointer = account_state["run"]
    directory = Path(pointer["dir"])
    try:
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        database = directory / manifest["database"]
        ok = (
            manifest.get("mode") == "okx-demo-bot"
            and manifest.get("bot_id") == BOT_ID
            and manifest.get("account_id") == pointer["account_id"]
            and database.is_file()
            and D(manifest["starting_equity"]) > 0
        )
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError):
        ok = False
        manifest = None
        database = None
    if not ok or manifest is None or database is None:
        return False, "resume_run_unreadable", None
    if record is None or manifest.get("approval_id") != record["record_id"]:
        return False, "resume_approval_changed", manifest.get("run_id")
    try:
        worker = worker_config(record, contract)
        limits = risk.Limits()
    except Exception:
        return False, "resume_config_changed", manifest.get("run_id")
    if (
        manifest.get("worker_config") != json.loads(json.dumps(worker.to_wire(), default=str))
        or manifest.get("risk_limits") != json.loads(json.dumps(limits.to_wire(), default=str))
    ):
        return False, "resume_config_changed", manifest.get("run_id")
    try:
        connection = sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            owner = connection.execute("SELECT position FROM ownership WHERE bot_id=?", (BOT_ID,)).fetchone()
            bot = connection.execute("SELECT isolated FROM bots WHERE bot_id=?", (BOT_ID,)).fetchone()
            unresolved = connection.execute("SELECT COUNT(*) FROM execution_orders WHERE settled=0").fetchone()[0]
        finally:
            connection.close()
    except sqlite3.Error:
        return False, "resume_run_unreadable", manifest.get("run_id")
    if bot is None or bot[0] or owner is None:
        return False, "resume_run_unreadable", manifest.get("run_id")
    owned = D("0") if owner[0] is None else D(owner[0])
    if not unresolved and owned != position:
        return False, "resume_position_mismatch", manifest.get("run_id")
    try:
        status = json.loads((directory / "status.json").read_text(encoding="utf-8"))
        last_open = status.get("last_bar_open_ms")
        if type(last_open) is int and (now_ms - last_open) // timeframe_ms >= RESUME_CANDLES - 1:
            return False, "resume_gap_too_long", manifest.get("run_id")
    except (OSError, ValueError, TypeError):
        pass
    return True, "resumable", manifest.get("run_id") or directory.name


def _active_running_bot(root: Path, now_ms: int) -> dict | None:
    """Return summary of an actively running/starting Demo Bot in `root`, or None."""
    root = Path(root)
    candidates: list[Path] = []
    latest = newest_run(root)
    if latest is not None:
        candidates.append(latest)
    for other in claimed_running(root, besides=latest):
        candidates.append(other)
    for run_dir in candidates:
        judged = judge(run_dir, now_ms)
        if judged["verdict"] in ("alive", "starting") or judged["problem"] in ("position_unprotected", "bars_stalled"):
            try:
                manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                manifest = {}
            profile = manifest.get("profile") or {}
            return {
                "run_id": run_dir.name,
                "verdict": judged["verdict"],
                "problem": judged["problem"],
                "state": judged["state"],
                "position": judged["position"],
                "bars": judged["bars"],
                "strategy_id": profile.get("strategy_id"),
                "version": profile.get("version"),
                "timeframe_ms": profile.get("timeframe_ms"),
                "profile": profile,
            }
    return None


def _resolve_profile_file(profile: dict, root: Path) -> Path:
    """Reuse a shipped profile file if identical, else write a canonical profile under root/_profiles/."""
    for preset in strategy_approvals.list_deployment_profiles():
        if preset["profile"] == profile:
            return Path(preset["path"])
    digest = hashlib.sha256(strategy_approvals.canonical(profile).encode("utf-8")).hexdigest()[:16]
    target = Path(root) / "_profiles" / f"{profile['strategy_id']}-{digest}.json"
    atomic_json(target, profile)
    return target


def _spawn_demo_bot(
    *,
    profile_path: Path,
    output_root: Path,
    disaster_stop: str,
    approvals_path: Path | None,
    kill_path: Path | None,
    accounts_dir: Path | None,
    log_path: Path,
    trial_version: str | None = None,
):
    """Launch `catos.cli demo bot` as a detached process that survives 8770 restarts."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if approvals_path is not None:
        env[strategy_approvals.ENV_PATH] = str(approvals_path)
    if kill_path is not None:
        env[kill_switch.ENV_PATH] = str(kill_path)
    if accounts_dir is not None:
        env["CATOS_OKX_DEMO_ACCOUNTS"] = str(accounts_dir)
    cmd = [
        sys.executable, "-X", "utf8", "-m", "catos.cli", "demo", "bot",
        "--profile", str(profile_path),
        "--output-root", str(output_root),
        "--disaster-stop", disaster_stop,
    ]
    if trial_version:
        cmd.extend(["--trial-version", trial_version])
    creationflags = 0
    if sys.platform == "win32":
        creationflags = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "DETACHED_PROCESS", 0)
        )
    stream = log_path.open("a", encoding="utf-8")
    stream.write(f"\n==== {datetime.now(timezone.utc).isoformat()} ui-launch: {' '.join(cmd)} ====\n")
    stream.flush()
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(research_catalog.ROOT),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=stream,
            stderr=subprocess.STDOUT,
            close_fds=True,
            creationflags=creationflags,
            start_new_session=(sys.platform != "win32"),
        )
    finally:
        stream.close()
    return proc


def _read_tail(path: Path, max_lines: int = 12) -> str:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[-max_lines:]).strip()


def _cli_commands(profile: dict, source_sha256: str, disaster_stop_pct: str) -> tuple[str, str]:
    profile_ref = "<部署設定檔.json>"
    for preset in strategy_approvals.list_deployment_profiles():
        if preset["profile"] == profile:
            profile_ref = f"catos/deployment_profiles/{preset['filename']}"
            break
    approve_cmd = (
        f".venv/Scripts/python.exe -m catos.cli strategy approve "
        f"--strategy {profile['strategy_id']} --version {profile['version']} "
        f"--sha256 {source_sha256} --profile {profile_ref}"
    )
    start_cmd = (
        f".venv/Scripts/python.exe -m catos.cli demo bot "
        f"--profile {profile_ref} --disaster-stop {disaster_stop_pct}%"
    )
    return approve_cmd, start_cmd


class DemoBotControlService:
    """Stateful localhost coordinator for Demo Bot preflight tokens and launch handshake."""

    def __init__(
        self,
        *,
        root: Path,
        build_fn,
        loaded_build: str,
        approvals_path: Path | None = None,
        kill_path: Path | None = None,
        accounts_dir: Path | None = None,
        client_factory=None,
        launcher=None,
        handshake_timeout_s: float = 6.0,
        poll_interval_s: float = 0.25,
    ):
        self.root = Path(root)
        self.build_fn = build_fn
        self.loaded_build = loaded_build
        self.instance_id = uuid.uuid4().hex
        self.approvals_path_override = Path(approvals_path) if approvals_path is not None else None
        self.kill_path_override = Path(kill_path) if kill_path is not None else None
        self.accounts_dir_override = Path(accounts_dir) if accounts_dir is not None else None
        from catos.demo_trial import connect_trial
        self.client_factory = client_factory or connect_trial
        self.launcher = launcher or _spawn_demo_bot
        self.handshake_timeout_s = handshake_timeout_s
        self.poll_interval_s = poll_interval_s
        self._lock = threading.Lock()
        self._launching = False
        self._tokens: dict[str, dict] = {}
        self._idempotent: dict[str, dict] = {}

    def _approvals_path(self) -> Path:
        return self.approvals_path_override if self.approvals_path_override is not None else strategy_approvals.approvals_path()

    def _kill_path(self) -> Path:
        return self.kill_path_override if self.kill_path_override is not None else kill_switch.kill_switch_path()

    def _accounts_dir(self) -> Path:
        return self.accounts_dir_override if self.accounts_dir_override is not None else accounts_directory()

    def _prune_tokens_locked(self, now_mono: float) -> None:
        expired = [tok for tok, item in self._tokens.items() if now_mono > item["expires_mono"]]
        for tok in expired:
            del self._tokens[tok]
        while len(self._tokens) > MAX_PREFLIGHT_TOKENS:
            oldest = min(self._tokens, key=lambda k: self._tokens[k]["created_mono"])
            del self._tokens[oldest]

    def _remember_idempotent_locked(self, key: str, result: dict) -> None:
        self._idempotent[key] = result
        while len(self._idempotent) > MAX_IDEMPOTENT:
            first = next(iter(self._idempotent))
            del self._idempotent[first]

    def deployable_catalog(self) -> dict:
        """Read-only list of bot-eligible strategies, presets and active Demo approvals. Never calls OKX."""
        now_ms = _now_ms()
        specs, folder_errors = research_catalog.all_strategies()
        presets_all = strategy_approvals.list_deployment_profiles()
        approvals_path = self._approvals_path()
        try:
            active_records = strategy_approvals.active_approvals(path=approvals_path)
            approvals_state = "available"
        except (strategy_approvals.ApprovalError, OSError, ValueError):
            active_records = []
            approvals_state = "unavailable"

        items = []
        extra_folder_errors = list(folder_errors)
        for spec in specs:
            try:
                bot = strategy_approvals.bot_strategy(spec.strategy_id, spec.version)
            except strategy_approvals.ApprovalError:
                continue
            try:
                artifact = research_catalog.load_strategy_manifest(spec)
                manifest_sha = research_catalog.file_hash(spec.manifest)
            except (ValueError, OSError):
                continue

            matching_presets = [
                {
                    "id": p["filename"],
                    "label": PRESET_LABELS.get(p["filename"], p["filename"].removesuffix(".json")),
                    "profile": p["profile"],
                }
                for p in presets_all
                if p["profile"]["strategy_id"] == spec.strategy_id and p["profile"]["version"] == spec.version
            ]
            try:
                default_profile = _default_profile_for_spec(spec, matching_presets)
            except (strategy_approvals.ApprovalError, ValueError, KeyError, TypeError) as exc:
                extra_folder_errors.append({"strategy_id": spec.strategy_id, "error": f"default_profile_invalid:{exc}"})
                continue
            if not matching_presets:
                tf_label = TIMEFRAME_LABELS.get(default_profile["timeframe_ms"], f"{default_profile['timeframe_ms']} ms")
                matching_presets = [{
                    "id": f"default:{spec.strategy_id}",
                    "label": f"預設設定 · {tf_label}（{default_profile['quantity']} 張 · 5,000 USDT）",
                    "profile": default_profile,
                }]

            demo_approvals = []
            for rec in reversed(active_records):
                if (
                    rec["strategy_id"] == spec.strategy_id
                    and rec["version"] == spec.version
                    and rec["created_at"] >= APPROVALS_COVER_DEMO_SINCE
                    and rec["source_sha256"] == artifact["sha256"]
                    and rec["manifest_sha256"] == manifest_sha
                ):
                    demo_approvals.append({
                        "approval_id": rec["record_id"],
                        "created_at": rec["created_at"],
                        "profile": rec["profile"],
                    })

            guide = STRATEGY_PLAIN_GUIDE.get(spec.strategy_id) or {}
            description = getattr(spec, "description", None) or spec.name
            items.append({
                "strategy_id": spec.strategy_id,
                "version": spec.version,
                "name": spec.name,
                "description": description,
                "what_it_does": guide.get("what_it_does") or description,
                "exit_rule": guide.get("exit_rule") or "依策略收盤訊號平倉或反手，持倉期間由交易所端保底停損與帳戶日損風控保護。",
                "origin": spec.origin,
                "source_sha256": artifact["sha256"],
                "manifest_sha256": manifest_sha,
                "lookback_param": bot.lookback_parameter,
                "warmup_limit": spec.warmup_limit,
                "parameters": [
                    {"name": name, "min": low, "max": high}
                    for name, low, high in spec.parameters
                ],
                "constraints": [[a, op, b] for a, op, b in spec.constraints],
                "presets": matching_presets,
                "active_approvals": demo_approvals,
            })

        # Keep core-tsmom-1d first as the recommended turnkey strategy, then donchian, then alphabetical.
        order = {"core-tsmom-1d": 0, "donchian-breakout": 1}
        items.sort(key=lambda x: (order.get(x["strategy_id"], 2), x["strategy_id"]))

        current_build = self.build_fn()
        active_run = _active_running_bot(self.root, now_ms)
        limits = risk.Limits()
        return {
            "contract": CONTRACT,
            "instance_id": self.instance_id,
            "build_id": self.loaded_build,
            "restart_required": current_build != self.loaded_build,
            "confirm_word": START_CONFIRM_WORD,
            "revoke_word": REVOKE_CONFIRM_WORD,
            "approvals_state": approvals_state,
            "authorized_instruments": sorted(AUTHORIZED_INSTRUMENTS),
            "allowed_timeframes_ms": sorted(strategy_approvals.TIMEFRAMES_MS),
            "risk_defaults": {
                "leverage_limit": str(limits.leverage),
                "single_coin_share": str(limits.symbol_share),
                "single_coin_leverage": str(research_trades._compact(limits.leverage * limits.symbol_share)),
                "soft_loss_pct": str(research_trades._compact(limits.soft_loss * D("100"))),
                "hard_loss_pct": str(research_trades._compact(limits.hard_loss * D("100"))),
                "default_disaster_stop_pct": DEFAULT_DISASTER_STOP_PCT,
            },
            "autostart_profile_name": "core-tsmom-1d-btc-5k.json",
            "active_run": active_run,
            "strategies": items,
            "folder_errors": extra_folder_errors,
            "observed_at_ms": now_ms,
        }

    def preflight(self, raw_profile: dict, disaster_stop_pct_raw: str) -> dict:
        """Run full read-only preflight checks and issue a short-lived one-time token when ready."""
        now_ms = _now_ms()
        checks: list[dict] = []

        def add_check(check_id: str, label: str, status: str, detail: str, hint: str | None = None, code: str | None = None):
            checks.append({
                "id": check_id,
                "label": label,
                "status": status,  # "pass" | "warn" | "block"
                "code": code,
                "detail": detail,
                "hint": hint,
            })

        try:
            disaster_stop_ratio, disaster_stop_pct = _parse_disaster_stop_pct(disaster_stop_pct_raw)
        except DemoControlError as exc:
            raise exc

        try:
            profile = strategy_approvals.validate_profile(raw_profile)
        except strategy_approvals.ApprovalError as exc:
            raise DemoControlError(f"invalid_profile:{exc}", 422) from None

        if profile["inst_id"] not in AUTHORIZED_INSTRUMENTS:
            add_check(
                "instrument",
                "合約授權範圍",
                "block",
                f"目前僅授權 {', '.join(sorted(AUTHORIZED_INSTRUMENTS))}，收到 {profile['inst_id']}。",
                "請改選 BTC-USDT-SWAP。",
                code="instrument_not_authorized",
            )

        try:
            spec = strategy_approvals.bot_strategy(profile["strategy_id"], profile["version"]).research
            artifact, manifest_sha = strategy_approvals.deployment_identity(profile)
        except (strategy_approvals.ApprovalError, ValueError, OSError) as exc:
            raise DemoControlError(f"strategy_unavailable:{exc}", 422) from None

        source_sha = artifact["sha256"]
        approvals_path = self._approvals_path()
        try:
            strategy_approvals.read_records(approvals_path)
            approvals_readable = True
        except (strategy_approvals.ApprovalError, OSError, ValueError) as exc:
            approvals_readable = False
            add_check(
                "approvals_file",
                "核准紀錄完整性",
                "block",
                f"核准紀錄檔異常（{exc}），無法寫入或驗證核准。",
                "請先檢查 outputs/strategy-approvals/approvals.jsonl 是否損毀。",
                code=f"approvals_{exc}",
            )

        existing_approval = _find_demo_approval(profile, approvals_path) if approvals_readable else None
        if approvals_readable:
            if existing_approval is not None:
                add_check(
                    "profile_and_source",
                    "策略版本與雜湊核對",
                    "pass",
                    f"已核對目前程式碼與設定檔，已有有效模擬盤核准（{existing_approval['record_id'][:8]}…），啟動將直接沿用。",
                    code="approval_reused",
                )
            else:
                add_check(
                    "profile_and_source",
                    "策略版本與雜湊核對",
                    "pass",
                    f"已核對 {profile['strategy_id']}@{profile['version']} 磁碟程式碼（{source_sha[:8]}…），本人確認後將自動寫入核准紀錄。",
                    code="approval_required",
                )

        # Folder strategy restart-consistency check: always run on preflight (even when reusing
        # an existing approval) so holding_branch_untested warnings and deployment-timeframe checks
        # are never silently masked by an earlier or CLI-created approval.
        holding_branch_untested = False
        if spec.origin == "folder":
            try:
                report = strategy_approvals.folder_check(profile, artifact, manifest_sha)
                reuse_note = "（沿用既有核准）" if existing_approval is not None else ""
                if report.get("holding_branch_untested"):
                    holding_branch_untested = True
                    add_check(
                        "restart_consistency",
                        "重啟一致性驗證",
                        "warn",
                        f"警告（holding_branch_untested）{reuse_note}：合成資料（{report['bars']} 根）經多尺度價格／波動重試後仍為 0 筆成交，僅驗證空倉分支（逐根比對 {report['decisions_checked']} 個重啟時點）。",
                        "策略持倉分支未經重啟一致性實測；若持倉期間保存額外狀態，重啟後可能發生決策漂移。請先人工核對持倉邏輯或確認後再啟動。",
                        code="holding_branch_untested",
                    )
                else:
                    scale_note = (
                        f"、尺度 {report['scale_used']}"
                        if report.get("scale_used") and report.get("scale_used") != "default"
                        else ""
                    )
                    add_check(
                        "restart_consistency",
                        "重啟一致性驗證",
                        "pass",
                        f"通過{reuse_note}（合成資料 {report['bars']} 根{scale_note}、{report['trades']} 筆成交、逐根比對 {report['decisions_checked']} 個重啟時點完全一致）。",
                        code="already_verified" if existing_approval is not None else "passed",
                    )
            except strategy_approvals.ApprovalError as exc:
                add_check(
                    "restart_consistency",
                    "重啟一致性驗證",
                    "block",
                    f"資料夾策略未通過重啟一致性檢查（{exc}），依 P1 規則不可部署至模擬盤。",
                    "策略決策必須只依賴最近 lookback 根已收盤 K 線；請修正策略後重新檢查。",
                    code=str(exc),
                )

        # Disaster stop check.
        if disaster_stop_ratio == 0:
            add_check(
                "disaster_stop",
                "OKX 交易所端保底停損",
                "warn",
                "已選擇 0%（關閉保底停損）：電腦當機或斷線時，OKX 端不會有自動平倉停損單。",
                "建議開啟 10% 保底停損作為最後一道保險。",
                code="disaster_stop_off",
            )
        else:
            add_check(
                "disaster_stop",
                "OKX 交易所端保底停損",
                "pass",
                f"價格從進場均價反向 {disaster_stop_pct}% 時，由 OKX 以標記價格觸發市價整倉平倉。",
                code="disaster_stop_on",
            )

        # Kill-Switch check.
        kill_state = kill_switch.status(self._kill_path())
        if kill_state["engaged"]:
            reason = kill_state["error"] or (kill_state["engaged_record"] or {}).get("reason") or "已觸發"
            add_check(
                "kill_switch",
                "Kill-Switch 總開關",
                "block",
                f"總開關目前處於觸發狀態（{reason}），禁止啟動任何新 Bot。",
                "請先由你本人在風險頁面或終端機解除 Kill-Switch 後再重新檢查。",
                code="kill_switch_engaged",
            )
        else:
            add_check(
                "kill_switch",
                "Kill-Switch 總開關",
                "pass",
                "總開關未觸發，允許啟動模擬盤 Bot。",
                code="clear",
            )

        # Active local Bot check.
        active_run = _active_running_bot(self.root, now_ms)
        blocking_run_id = None
        if active_run is not None:
            blocking_run_id = active_run["run_id"]
            if active_run.get("profile") == profile:
                add_check(
                    "running_bot",
                    "本機模擬盤 Bot 狀態",
                    "block",
                    f"相同策略設定目前已在運行中（run {active_run['run_id'][:8]}…，部位 {active_run['position'] or '0'}）。",
                    "可直接前往「模擬盤 Bot」頁檢視即時狀態，無需重複啟動。",
                    code="same_strategy_running",
                )
            else:
                add_check(
                    "running_bot",
                    "本機模擬盤 Bot 狀態",
                    "block",
                    f"目前已有另一個模擬盤 Bot 運行中（{active_run['strategy_id'] or '未知策略'} · run {active_run['run_id'][:8]}…，部位 {active_run['position'] or '0'}）。",
                    "同一 OKX 模擬盤帳戶一次只能跑一個 Bot；可先點擊下方「停止現有 Bot」（不強制平倉）再重新檢查。",
                    code="another_bot_running",
                )
        else:
            add_check(
                "running_bot",
                "本機模擬盤 Bot 狀態",
                "pass",
                "本機目前沒有運行中的模擬盤 Bot。",
                code="idle",
            )

        # OKX Demo live read-only account check.
        account_info = {
            "connected": False,
            "note": None,
            "equity_usdt": None,
            "mark_price": None,
            "contract_value_btc": None,
            "estimated_max_notional_usdt": None,
            "estimated_leverage_ratio": None,
            "position": None,
            "pending_orders": None,
            "pending_algos": None,
            "other_instruments": [],
            "soft_latched": False,
        }
        start_mode = "new"
        resume_run_id = None

        try:
            client, note = self.client_factory()
            if getattr(client, "stopped", lambda: False)():
                raise DemoError("請先在首頁允許模擬盤下單")
            account_info["note"] = note
            config = client.account_config()
            issues = account_issues(config)
            if issues:
                add_check(
                    "okx_demo_account",
                    "OKX 模擬盤帳戶核對",
                    "block",
                    f"帳戶設定不符合交易條件：{'；'.join(issues)}。",
                    "請確認已切換為 OKX 模擬盤單向持倉（net_mode）專用子帳戶。",
                    code="account_not_tradeable",
                )
            else:
                spec_inst = client.instrument(profile["inst_id"])
                if spec_inst["state"] != "live":
                    add_check(
                        "okx_demo_account",
                        "OKX 模擬盤帳戶核對",
                        "block",
                        f"合約 {profile['inst_id']} 目前非可交易狀態（{spec_inst['state']}）。",
                        code="contract_not_live",
                    )
                else:
                    contract = research.ContractSpec(
                        profile["inst_id"], spec_inst["ct_val"], spec_inst["tick_sz"],
                        spec_inst["lot_sz"], spec_inst["min_sz"],
                    )
                    snapshot = client.account_snapshot()
                    every = client.positions()
                    rows = [row for row in every if row["inst_id"] == profile["inst_id"]]
                    orders = client.pending_orders()
                    pending = [row for row in orders if row["inst_id"] == profile["inst_id"]]
                    algos = client.pending_algos()
                    inst_algos = [row for row in algos if row["inst_id"] == profile["inst_id"]]
                    others = sorted({row["inst_id"] for row in every + orders + algos if row["inst_id"] != profile["inst_id"]})
                    mark = client.mark_price(profile["inst_id"])
                    position = sum((row["pos"] for row in rows), D("0"))
                    equity = snapshot["usdt_eq"]
                    qty_dec = D(profile["quantity"])
                    max_notional = (qty_dec * contract.base_per_contract * mark).quantize(D("0.01"))
                    lev_ratio = (max_notional / equity).quantize(D("0.01")) if equity > 0 else None

                    account_info.update({
                        "connected": True,
                        "equity_usdt": str(equity),
                        "mark_price": str(mark),
                        "contract_value_btc": str(contract.base_per_contract),
                        "estimated_max_notional_usdt": str(max_notional),
                        "estimated_leverage_ratio": str(lev_ratio) if lev_ratio is not None else None,
                        "position": str(position),
                        "pending_orders": len(pending),
                        "pending_algos": len(inst_algos),
                        "other_instruments": others,
                    })

                    guard_probe = _inspect_account_guard_readonly(self._accounts_dir(), config.get("uid", ""))
                    if not guard_probe["ok"]:
                        add_check(
                            "okx_demo_account",
                            "OKX 模擬盤帳戶核對",
                            "block",
                            f"模擬盤帳戶鎖／風控狀態阻擋（{guard_probe['code']}）。",
                            _hint(guard_probe["code"]) or "請確認沒有其他 Bot 正在使用這個 OKX 帳戶。",
                            code=guard_probe["code"],
                        )
                    elif any(row["mgn_mode"] != "cross" for row in rows):
                        add_check(
                            "okx_demo_account",
                            "OKX 模擬盤帳戶核對",
                            "block",
                            "帳戶內偵測到逐倉（isolated）部位，CatOS 僅允許全倉（cross）模式。",
                            "請先到 OKX 模擬盤平掉逐倉部位後再重新檢查。",
                            code="foreign_isolated_position",
                        )
                    elif others:
                        add_check(
                            "okx_demo_account",
                            "OKX 模擬盤帳戶核對",
                            "block",
                            f"帳戶內有其他合約的部位或掛單：{', '.join(others)}。",
                            _hint("foreign_positions_or_orders_in_account"),
                            code="foreign_positions_or_orders_in_account",
                        )
                    elif pending or (position == 0 and inst_algos):
                        add_check(
                            "okx_demo_account",
                            "OKX 模擬盤帳戶核對",
                            "block",
                            f"{profile['inst_id']} 目前有 {len(pending)} 筆掛單、{len(inst_algos)} 筆條件單尚未清空。",
                            _hint("contract_not_flat_at_start"),
                            code="contract_not_flat_at_start",
                        )
                    elif position != 0:
                        can_resume, resume_code, resume_run_id = _check_resumable_readonly(
                            guard_probe["state"], existing_approval, contract, position, profile["timeframe_ms"], now_ms
                        )
                        if can_resume:
                            start_mode = "resume"
                            add_check(
                                "okx_demo_account",
                                "OKX 模擬盤帳戶核對",
                                "pass",
                                f"已連線（權益 ${equity.quantize(D('0.01'))} USDT）；偵測到持倉 {position} 張與上次帳本吻合，啟動後將自動接續 run {str(resume_run_id)[:8]}…",
                                code="resumable",
                            )
                        else:
                            add_check(
                                "okx_demo_account",
                                "OKX 模擬盤帳戶核對",
                                "block",
                                f"模擬盤目前持有 {position} 張 {profile['inst_id']}，無法以這份策略設定直接接續（{resume_code}）。",
                                _hint(resume_code) or "請先到 OKX 模擬盤網頁平倉後再重新檢查。",
                                code=resume_code,
                            )
                    else:
                        add_check(
                            "okx_demo_account",
                            "OKX 模擬盤帳戶核對",
                            "pass",
                            f"模擬盤已連線且帳戶淨空（USDT 權益 ${equity.quantize(D('0.01'))}、0 持倉、0 掛單、0 條件單）。",
                            code="clean_flat",
                        )

                    if guard_probe["ok"] and (guard_probe["state"] or {}).get("soft_latched"):
                        account_info["soft_latched"] = True
                        add_check(
                            "account_soft_latch",
                            "帳戶 Soft 日損鎖定狀態",
                            "warn",
                            "這個模擬盤帳戶目前處於 Soft 日損鎖定：啟動後只允許減倉／平倉，不會開新倉。",
                            "若確認要恢復開倉，需由你本人在終端機執行 `python -m catos.cli demo rearm --reason \"原因\"`。",
                            code="soft_latched",
                        )
        except DemoError as exc:
            add_check(
                "okx_demo_account",
                "OKX 模擬盤帳戶核對",
                "block",
                f"無法連線 OKX 模擬盤：{exc}",
                f"請確認模擬盤金鑰檔（預設 {credentials_path()}）已就緒且網路可連線 OKX。",
                code="okx_demo_unavailable",
            )
        except Exception as exc:  # noqa: BLE001 - never leak internals or secrets
            add_check(
                "okx_demo_account",
                "OKX 模擬盤帳戶核對",
                "block",
                f"檢查 OKX 模擬盤帳戶時發生錯誤（{type(exc).__name__}）。",
                "請稍後重試或確認 OKX 模擬盤金鑰與網路連線。",
                code="okx_demo_check_error",
            )

        blockers = [c for c in checks if c["status"] == "block"]
        ready = len(blockers) == 0
        token = None
        expires_at_ms = None
        if ready:
            now_mono = time.monotonic()
            token = secrets.token_hex(16)
            expires_at_ms = now_ms + PREFLIGHT_TTL_S * 1000
            with self._lock:
                self._prune_tokens_locked(now_mono)
                self._tokens[token] = {
                    "trial_version": getattr(client, "version", None),
                    "profile": profile,
                    "profile_canonical": strategy_approvals.canonical(profile),
                    "strategy_id": profile["strategy_id"],
                    "version": profile["version"],
                    "source_sha256": source_sha,
                    "manifest_sha256": manifest_sha,
                    "disaster_stop_ratio": str(disaster_stop_ratio),
                    "disaster_stop_pct": disaster_stop_pct,
                    "approval_needed": existing_approval is None,
                    "existing_approval_id": existing_approval["record_id"] if existing_approval else None,
                    "start_mode": start_mode,
                    "resume_run_id": resume_run_id,
                    "created_mono": now_mono,
                    "expires_mono": now_mono + PREFLIGHT_TTL_S,
                }

        guide = STRATEGY_PLAIN_GUIDE.get(profile["strategy_id"]) or {}
        approve_cmd, start_cmd = _cli_commands(profile, source_sha, disaster_stop_pct)
        return {
            "contract": CONTRACT,
            "ready": ready,
            "preflight_token": token,
            "expires_at_ms": expires_at_ms,
            "confirm_word": START_CONFIRM_WORD,
            "blocking_run_id": blocking_run_id,
            "checks": checks,
            "blockers": blockers,
            "account": account_info,
            "plan": {
                "strategy_id": profile["strategy_id"],
                "strategy_name": spec.name,
                "version": profile["version"],
                "what_it_does": guide.get("what_it_does") or getattr(spec, "description", None) or spec.name,
                "exit_rule": guide.get("exit_rule") or "依策略收盤訊號平倉或反手，持倉期間由保底停損與日損風控保護。",
                "inst_id": profile["inst_id"],
                "timeframe_ms": profile["timeframe_ms"],
                "timeframe_label": TIMEFRAME_LABELS.get(profile["timeframe_ms"], f"{profile['timeframe_ms']} ms"),
                "quantity": profile["quantity"],
                "warmup_bars": profile["warmup_bars"],
                "initial_balance": profile["initial_balance"],
                "parameters": profile["parameters"],
                "disaster_stop_pct": disaster_stop_pct,
                "disaster_stop_ratio": str(disaster_stop_ratio),
                "next_decision_at_ms": next_bar_close_ms(profile["timeframe_ms"], now_ms),
                "approval_needed": existing_approval is None,
                "existing_approval_id": existing_approval["record_id"] if existing_approval else None,
                "holding_branch_untested": holding_branch_untested,
                "start_mode": start_mode,
                "resume_run_id": resume_run_id,
                "source_sha256": source_sha,
                "manifest_sha256": manifest_sha,
                "cli_approve_cmd": approve_cmd,
                "cli_start_cmd": start_cmd,
            },
            "observed_at_ms": now_ms,
        }

    async def approve_and_start(self, *, request_id: str, preflight_token: str, confirm: str) -> dict:
        """Consume one-time preflight token, append approval if needed, launch detached Demo Bot."""
        if confirm != START_CONFIRM_WORD:
            raise DemoControlError("confirmation_required", 422)
        if type(preflight_token) is not str or TOKEN_RE.fullmatch(preflight_token) is None:
            raise DemoControlError("preflight_token_invalid", 422)

        with self._lock:
            replay = self._idempotent.get(f"start:{request_id}")
            if replay is not None:
                return replay
            if self._launching:
                raise DemoControlError("demo_bot_launch_in_progress", 409)
            now_mono = time.monotonic()
            self._prune_tokens_locked(now_mono)
            entry = self._tokens.pop(preflight_token, None)
            if entry is None:
                raise DemoControlError("preflight_expired_or_invalid", 409)
            self._launching = True

        try:
            return await self._commit_approve_and_start(request_id=request_id, entry=entry)
        finally:
            with self._lock:
                self._launching = False

    async def _commit_approve_and_start(self, *, request_id: str, entry: dict) -> dict:
        from catos.demo_trial import Switch
        version = entry.get("trial_version")
        if version and not Switch(self._accounts_dir()).enabled(version):
            raise DemoControlError("停止狀態已更新，請重新預檢", 409)
        profile = entry["profile"]
        approvals_path = self._approvals_path()
        kill_path = self._kill_path()

        # Re-verify disk source hash, Kill-Switch and running Bot right before committing.
        try:
            artifact, manifest_sha = strategy_approvals.deployment_identity(profile)
        except (strategy_approvals.ApprovalError, ValueError, OSError) as exc:
            raise DemoControlError(f"strategy_unavailable:{exc}", 409) from None
        if (artifact["sha256"], manifest_sha) != (entry["source_sha256"], entry["manifest_sha256"]):
            raise DemoControlError("strategy_source_changed_recheck_required", 409)

        try:
            kill_switch.require_clear(kill_path)
        except kill_switch.KillSwitchError as exc:
            raise DemoControlError(str(exc), 409) from None

        if _active_running_bot(self.root, _now_ms()) is not None:
            raise DemoControlError("demo_bot_already_running", 409)

        # Reuse valid Demo approval if identical; never silently create a new approval when
        # the user confirmed an "existing approval reuse" preflight that was revoked since.
        existing = _find_demo_approval(profile, approvals_path)
        expected_existing = entry.get("existing_approval_id")
        if expected_existing is not None and (existing is None or existing["record_id"] != expected_existing):
            raise DemoControlError("approval_changed_recheck_required", 409)
        approval_created = False
        if existing is not None:
            record = existing
        else:
            try:
                record = await run_in_threadpool(
                    strategy_approvals.approve,
                    strategy_id=profile["strategy_id"],
                    version=profile["version"],
                    sha256=entry["source_sha256"],
                    profile=profile,
                    confirm=lambda _text, _word: True,
                    research_basis="ui-demo-launch",
                    path=approvals_path,
                )
            except strategy_approvals.ApprovalError as exc:
                raise DemoControlError(f"approval_failed:{exc}", 409) from None
            approval_created = True

        self.root.mkdir(parents=True, exist_ok=True)
        before_runs = {p.name for p in self.root.iterdir() if p.is_dir() and RUN_ID_RE.match(p.name)}
        resume_id = entry.get("resume_run_id")
        before_resumes = None
        if resume_id and (self.root / resume_id / "manifest.json").is_file():
            try:
                before_resumes = len(json.loads((self.root / resume_id / "manifest.json").read_text(encoding="utf-8")).get("resumes") or [])
            except (OSError, ValueError):
                before_resumes = None

        profile_path = _resolve_profile_file(profile, self.root)
        launch_id = uuid.uuid4().hex[:12]
        log_path = self.root / "_launch_logs" / f"{launch_id}.log"
        disaster_stop_arg = f"{entry['disaster_stop_pct']}%"

        try:
            proc = self.launcher(
                profile_path=profile_path,
                output_root=self.root,
                disaster_stop=disaster_stop_arg,
                approvals_path=approvals_path,
                kill_path=kill_path,
                accounts_dir=self._accounts_dir(),
                log_path=log_path,
                trial_version=version,
            )
        except Exception as exc:  # noqa: BLE001
            raise DemoControlError(
                "demo_bot_launch_failed",
                500,
                extra={"reason": f"{type(exc).__name__}", "approval_id": record["record_id"], "approval_created": approval_created},
            ) from None

        # Handshake poll: detect early crash vs healthy starting/running state without blocking the event loop.
        deadline = time.monotonic() + self.handshake_timeout_s
        detected_run_id = None
        detected_status = None
        while time.monotonic() < deadline:
            # Look for newly created run folder or resumed run folder update.
            current_runs = [p for p in self.root.iterdir() if p.is_dir() and RUN_ID_RE.match(p.name)]
            new_runs = [p for p in current_runs if p.name not in before_runs]
            target_dir = None
            if new_runs:
                new_runs.sort(key=lambda p: p.stat().st_mtime, reverse=True)
                target_dir = new_runs[0]
            elif resume_id and (self.root / resume_id / "manifest.json").is_file():
                try:
                    cur_resumes = len(json.loads((self.root / resume_id / "manifest.json").read_text(encoding="utf-8")).get("resumes") or [])
                except (OSError, ValueError):
                    cur_resumes = before_resumes
                if before_resumes is not None and cur_resumes != before_resumes:
                    target_dir = self.root / resume_id

            if target_dir is not None:
                detected_run_id = target_dir.name
                status_file = target_dir / "status.json"
                if status_file.is_file():
                    try:
                        detected_status = json.loads(status_file.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        detected_status = None
                if detected_status and detected_status.get("state") == "running":
                    break

            exit_code = proc.poll() if hasattr(proc, "poll") else None
            if exit_code is not None:
                # Re-read target_dir status in case it stopped right before exiting.
                if target_dir is not None and (target_dir / "status.json").is_file():
                    try:
                        detected_status = json.loads((target_dir / "status.json").read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        pass
                stop_reason = (detected_status or {}).get("stop_reason") or f"process_exited_{exit_code}"
                raise DemoControlError(
                    "demo_bot_start_failed",
                    409,
                    extra={
                        "stop_reason": stop_reason,
                        "stop_hint": _hint(stop_reason),
                        "log_tail": _read_tail(log_path),
                        "run_id": detected_run_id,
                        "approval_id": record["record_id"],
                        "approval_created": approval_created,
                    },
                )
            await asyncio.sleep(self.poll_interval_s)

        now_ms = _now_ms()
        run_state = (detected_status or {}).get("state") or "starting"
        last_bar_open_ms = (detected_status or {}).get("last_bar_open_ms")
        next_decision = next_decision_ms(
            run_state, False, profile["timeframe_ms"], last_bar_open_ms, now_ms
        ) or next_bar_close_ms(profile["timeframe_ms"], now_ms)

        result = {
            "contract": CONTRACT,
            "status": "started",
            "approval_id": record["record_id"],
            "approval_created": approval_created,
            "run_id": detected_run_id,
            "run_state": run_state,
            "position": (detected_status or {}).get("position") or "0",
            "bars": (detected_status or {}).get("bars", 0),
            "fills": (detected_status or {}).get("fills", 0),
            "strategy_id": profile["strategy_id"],
            "version": profile["version"],
            "inst_id": profile["inst_id"],
            "timeframe_ms": profile["timeframe_ms"],
            "disaster_stop_pct": entry["disaster_stop_pct"],
            "next_decision_at_ms": next_decision,
            "pid": getattr(proc, "pid", None),
            "observed_at_ms": now_ms,
        }
        with self._lock:
            self._remember_idempotent_locked(f"start:{request_id}", result)
        return result

    async def stop_run(self, *, run_id: str, request_id: str) -> dict:
        """Write stop.request inside the run folder for a clean operator_stop_file shutdown (no forced flatten)."""
        if type(run_id) is not str or RUN_ID_RE.fullmatch(run_id) is None:
            raise DemoControlError("run_id_invalid", 422)
        run_dir = self.root / run_id
        manifest_path = run_dir / "manifest.json"
        if not manifest_path.is_file():
            raise DemoControlError("run_not_found", 404)
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise DemoControlError("run_unreadable", 503) from None
        if manifest.get("mode") != "okx-demo-bot":
            raise DemoControlError("run_not_found", 404)

        with self._lock:
            replay = self._idempotent.get(f"stop:{run_id}:{request_id}")
            if replay is not None:
                return replay

        status_path = run_dir / "status.json"
        try:
            status = json.loads(status_path.read_text(encoding="utf-8")) if status_path.is_file() else {}
        except (OSError, ValueError):
            status = {}
        if status.get("state") in ("stopped", "failed"):
            result = {
                "contract": CONTRACT,
                "status": "already_stopped",
                "run_id": run_id,
                "run_state": status.get("state"),
                "stop_reason": status.get("stop_reason"),
                "position": status.get("position"),
            }
            with self._lock:
                self._remember_idempotent_locked(f"stop:{run_id}:{request_id}", result)
            return result

        from catos.demo_trial import Switch
        await run_in_threadpool(Switch(self._accounts_dir()).change, True)
        stop_file = run_dir / "stop.request"
        stop_file.write_text(f"operator_stop_ui {datetime.now(timezone.utc).isoformat()}\n", encoding="utf-8")

        deadline = time.monotonic() + 3.0
        latest = status
        while time.monotonic() < deadline:
            if status_path.is_file():
                try:
                    latest = json.loads(status_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    pass
                if latest.get("state") in ("stopped", "failed"):
                    break
            await asyncio.sleep(0.2)

        stopped = latest.get("state") in ("stopped", "failed")
        result = {
            "contract": CONTRACT,
            "status": "stopped" if stopped else "stop_requested",
            "run_id": run_id,
            "run_state": latest.get("state", "unknown"),
            "stop_reason": latest.get("stop_reason"),
            "position": latest.get("position"),
        }
        with self._lock:
            self._remember_idempotent_locked(f"stop:{run_id}:{request_id}", result)
        return result

    def revoke_approval(self, *, approval_id: str, request_id: str, confirm: str) -> dict:
        if confirm != REVOKE_CONFIRM_WORD:
            raise DemoControlError("revoke_confirmation_required", 422)
        if type(approval_id) is not str or APPROVAL_ID_RE.fullmatch(approval_id) is None:
            raise DemoControlError("approval_id_invalid", 422)
        with self._lock:
            replay = self._idempotent.get(f"revoke:{approval_id}:{request_id}")
            if replay is not None:
                return replay
        try:
            record = strategy_approvals.revoke(
                approval_id=approval_id,
                confirm=lambda _text, _word: True,
                path=self._approvals_path(),
            )
        except strategy_approvals.ApprovalError as exc:
            status = 404 if str(exc) == "approval_not_found" else 409
            raise DemoControlError(str(exc), status) from None
        result = {
            "contract": CONTRACT,
            "status": "revoked",
            "approval_id": approval_id,
            "record_id": record["record_id"],
        }
        with self._lock:
            self._remember_idempotent_locked(f"revoke:{approval_id}:{request_id}", result)
        return result


def mount_demo_bot_control(app, control: DemoBotControlService):
    """Mount localhost-only preflight, UI approval/launch, stop and revoke endpoints."""
    app.state.demo_bot_control = control

    def stamp(response):
        response.headers["X-CatOS-Build"] = control.loaded_build
        response.headers["X-CatOS-Instance"] = control.instance_id
        response.headers["Cache-Control"] = "no-store, max-age=0"
        return response

    async def parse_json_body(request: Request, *, bound: bool) -> dict:
        if request.url.hostname != "127.0.0.1":
            raise DemoControlError("demo_bot_requires_127_0_0_1", 403)
        if request.headers.get("origin") not in (None, str(request.base_url).rstrip("/")):
            raise DemoControlError("demo_bot_origin_mismatch", 403)
        if request.headers.get("content-type", "").split(";", 1)[0] != "application/json":
            raise DemoControlError("application_json_required", 415)
        if bound:
            if control.build_fn() != control.loaded_build:
                raise DemoControlError("source_changed_restart_required", 409)
            if request.headers.get("x-catos-instance") != control.instance_id:
                raise DemoControlError("service_instance_mismatch", 409)
            if request.headers.get("x-catos-build") != control.loaded_build:
                raise DemoControlError("page_version_mismatch_reload_required", 409)
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > MAX_BODY_BYTES:
                raise DemoControlError("demo_bot_request_limit", 413)
            body.extend(chunk)
        data = _strict_json_bytes(bytes(body))
        if type(data) is not dict:
            raise DemoControlError("invalid_json_object", 422)
        return data

    def _error_response(exc: DemoControlError):
        payload = {"detail": exc.detail, **exc.extra}
        return stamp(JSONResponse(payload, status_code=exc.status))

    from catos.demo_trial import Switch, TrialClient
    from catos.demo_bot import BotStopped
    from catos_lite.process_lock import ExecLockBusy

    switch = Switch(control._accounts_dir())
    permits = {}

    def issue_permit():
        with control._lock:
            while len(permits) >= 64:
                permits.pop(next(iter(permits)))
            permit = secrets.token_hex(16)
            permits[permit] = time.monotonic() + PREFLIGHT_TTL_S
            return permit

    actions = {"check": "", "snapshot": "", "stop": "停止", "enable": "允許模擬盤下單",
               "trial": "最小單試單", "flatten": "全平模擬盤"}

    @app.get("/api/workspace/demo-trial")
    def trial_state():
        return stamp(JSONResponse(dict(switch.read(), permit=issue_permit())))

    def run_action(action, version):
        if action == "stop":
            return switch.change(True)
        if action == "enable":
            return switch.change(False, version)
        client, _ = control.client_factory()
        if not isinstance(client, TrialClient) or client.switch.path != switch.path:
            raise DemoError("模擬盤未設定")
        if action in ("check", "snapshot"):
            return client.snapshot(check=action == "check")
        if client.version != version:
            raise DemoError("頁面已過期，請重新整理")
        if action == "flatten" and not client.stopped():
            raise DemoError("請先停止策略，再全平")
        return dict(orders=client.manual(action == "trial"), permit=issue_permit())

    @app.post("/api/workspace/demo-trial/{action}")
    async def trial_action(action: str, request: Request):
        try:
            data = await parse_json_body(request, bound=action != "stop")
            if action in ("trial", "flatten"):
                permit = data.pop("permit", None)
                with control._lock:
                    if not isinstance(permit, str) or permits.pop(permit, 0) <= time.monotonic():
                        raise DemoControlError("確認已使用或過期，請重新整理", 409)
            if (action not in actions or set(data) != {"version", "confirm"}
                    or data["confirm"] != actions[action] or not isinstance(data["version"], str)):
                raise DemoControlError("請確認操作與確認字", 422)
            return stamp(JSONResponse(await run_in_threadpool(run_action, action, data["version"])))
        except DemoControlError as exc:
            return _error_response(exc)
        except (BotStopped, ExecLockBusy):
            return _error_response(DemoControlError("帳戶使用中或狀態異常，請先確認策略已停止", 409))
        except kill_switch.KillSwitchError:
            return _error_response(DemoControlError("總開關鎖定或無法確認，禁止開倉", 409))
        except DemoError as exc:
            from catos.okx_demo import OkxApiError
            if isinstance(exc, OkxApiError):
                message = "金鑰與模擬盤不符（50101）" if exc.code == "50101" else "OKX 查詢失敗"
            else:
                message = str(exc)
            return _error_response(DemoControlError(message, 409))
        except (OSError, ValueError, KeyError, TypeError, ArithmeticError):
            return _error_response(DemoControlError("資料未知，請在 OKX 核對", 503))

    @app.get("/api/workspace/demo-bot/deployable")
    def deployable():
        return stamp(JSONResponse(control.deployable_catalog()))

    @app.post("/api/workspace/demo-bot/preflight")
    async def preflight(request: Request):
        try:
            data = await parse_json_body(request, bound=False)
            if set(data) != {"profile", "disaster_stop_pct"}:
                raise DemoControlError("invalid_preflight_contract", 422)
            result = await run_in_threadpool(control.preflight, data["profile"], data["disaster_stop_pct"])
            return stamp(JSONResponse(result))
        except DemoControlError as exc:
            return _error_response(exc)

    @app.post("/api/workspace/demo-bot/approve-and-start", status_code=202)
    async def approve_and_start(request: Request):
        try:
            data = await parse_json_body(request, bound=True)
            if set(data) != {"request_id", "preflight_token", "confirm"}:
                raise DemoControlError("invalid_start_contract", 422)
            req_id = data["request_id"]
            if type(req_id) is not str or REQUEST_ID_RE.fullmatch(req_id) is None:
                raise DemoControlError("invalid_request_id", 422)
            if type(data["confirm"]) is not str:
                raise DemoControlError("confirmation_required", 422)
            result = await control.approve_and_start(
                request_id=req_id,
                preflight_token=data["preflight_token"],
                confirm=data["confirm"],
            )
            return stamp(JSONResponse(result, status_code=202))
        except DemoControlError as exc:
            return _error_response(exc)

    @app.post("/api/workspace/demo-bot/runs/{run_id}/stop")
    async def stop_run(run_id: str, request: Request):
        try:
            data = await parse_json_body(request, bound=True)
            if set(data) != {"request_id"}:
                raise DemoControlError("invalid_stop_contract", 422)
            req_id = data["request_id"]
            if type(req_id) is not str or REQUEST_ID_RE.fullmatch(req_id) is None:
                raise DemoControlError("invalid_request_id", 422)
            result = await control.stop_run(run_id=run_id, request_id=req_id)
            return stamp(JSONResponse(result))
        except DemoControlError as exc:
            return _error_response(exc)

    @app.post("/api/workspace/demo-bot/approvals/{approval_id}/revoke")
    async def revoke_approval(approval_id: str, request: Request):
        try:
            data = await parse_json_body(request, bound=True)
            if set(data) != {"request_id", "confirm"}:
                raise DemoControlError("invalid_revoke_contract", 422)
            req_id = data["request_id"]
            if type(req_id) is not str or REQUEST_ID_RE.fullmatch(req_id) is None:
                raise DemoControlError("invalid_request_id", 422)
            if type(data["confirm"]) is not str:
                raise DemoControlError("revoke_confirmation_required", 422)
            result = await run_in_threadpool(
                control.revoke_approval,
                approval_id=approval_id,
                request_id=req_id,
                confirm=data["confirm"],
            )
            return stamp(JSONResponse(result))
        except DemoControlError as exc:
            return _error_response(exc)

    return app
