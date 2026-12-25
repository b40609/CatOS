"""Isolated AI Agent Strategy Verifier (Allowlist AST + Subprocess Execution) & Approval Ledger.

Hardened per Opus 5.5 xhigh verification Round 1 (P2-6) and 2026-12-25 strategy-isolation fix:
  1. Static AST audit uses a STRICT IMPORT ALLOWLIST (`collections`, `decimal`, `math`,
     `typing`, `dataclasses`, `catos.research`), rejects relative imports (`level != 0`), and blocks
     dunder escapes (`__builtins__`, `__float__`, `__subclasses__`, etc.), `getattr`/`globals`/
     `locals`/`eval`/`exec`/`open`/`float`.
  2. Candidate strategy code is NEVER loaded via `exec_module` / `spec_from_file_location`
     (so bundled `__pycache__/*.pyc` files are NEVER read) and NEVER executes inside the FastAPI
     server process: both cold-restart verification and folder-slot evaluation run in a shared
     dedicated child Python subprocess (`-I -S -B`) with scrubbed env vars, compiling ONLY the exact
     hash-verified UTF-8 source bytes piped over stdin (eliminating .pyc bypass and TOCTOU file swaps).
  3. Security boundary honesty: process + env isolation + raw-byte compile + AST allowlist stops
     accidental host-memory/credential-env exposure, `.pyc` hash bypasses, and check-to-exec swaps,
     but it is NOT an OS/kernel container sandbox (a deliberately crafted local Python program that
     escapes Python-level restrictions still runs under the current OS user). Explicit human review
     and approval remain mandatory.
  4. Hash-chained append-only approval ledger (`approvals.jsonl`) requires explicit human
     confirmation text ("核准策略" / "撤銷核准") and binds every approval to exact SHA256 hashes.
"""

from __future__ import annotations

import ast
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from typing import Any

from .ledger import MarketSeriesStore

D = Decimal
ZERO = D("0")

MAX_MANIFEST_BYTES = 64 * 1024
MAX_SOURCE_BYTES = 256 * 1024
MAX_ISOLATED_OUTPUT_BYTES = 1024 * 1024
ISOLATED_SUBPROCESS_TIMEOUT_S = 15.0

ALLOWED_ROOT_IMPORTS = frozenset({"collections", "decimal", "math", "typing", "dataclasses", "catos", "__future__"})
FORBIDDEN_CALLS = frozenset(
    {
        "eval",
        "exec",
        "compile",
        "__import__",
        "open",
        "float",
        "getattr",
        "setattr",
        "delattr",
        "globals",
        "locals",
        "vars",
        "breakpoint",
        "input",
    }
)
FORBIDDEN_NAMES = frozenset({"__builtins__", "__loader__", "__spec__", "__import__", "builtins"})
_APPROVAL_LOCK = threading.RLock()


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ast_static_audit(src_text: str) -> list[str]:
    """Strict allowlist AST audit blocking arbitrary imports, dunder escapes, and float()."""
    issues: list[str] = []
    try:
        tree = ast.parse(src_text)
    except SyntaxError as exc:
        return [f"Python 語法錯誤（第 {exc.lineno} 行）：{exc.msg}"]

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                mod = alias.name
                root_mod = mod.split(".")[0]
                if root_mod not in ALLOWED_ROOT_IMPORTS:
                    issues.append(f"不在允許白名單內的匯入：{mod}（第 {node.lineno} 行）")
                elif root_mod == "catos" and mod != "catos.research":
                    issues.append(f"僅允許匯入 catos.research 介面，禁止：{mod}（第 {node.lineno} 行）")
        elif isinstance(node, ast.ImportFrom):
            if node.level != 0:
                issues.append(f"禁止相對匯入（第 {node.lineno} 行）")
                continue
            mod = node.module or ""
            root_mod = mod.split(".")[0]
            if root_mod not in ALLOWED_ROOT_IMPORTS:
                issues.append(f"不在允許白名單內的匯入：{mod}（第 {node.lineno} 行）")
            elif root_mod == "catos" and mod != "catos.research":
                issues.append(f"僅允許匯入 catos.research 介面，禁止：{mod}（第 {node.lineno} 行）")
        elif isinstance(node, ast.Name):
            if node.id in FORBIDDEN_NAMES:
                issues.append(f"禁止存取敏感名稱：{node.id}（第 {node.lineno} 行）")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__") and node.attr.endswith("__"):
                issues.append(f"禁止存取雙底線魔術屬性：.{node.attr}（第 {node.lineno} 行）")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_CALLS:
                issues.append(f"禁止呼叫 {node.func.id}()（第 {node.lineno} 行；金融策略僅允許 Decimal）")
            elif isinstance(node.func, ast.Attribute) and node.func.attr in FORBIDDEN_CALLS:
                issues.append(f"禁止呼叫 .{node.func.attr}()（第 {node.lineno} 行）")
    return issues


def _has_symlink_in_chain(path: Path, stop_at: Path) -> bool:
    """Return True if ``path`` or any ancestor up to (and excluding) ``stop_at`` is a symlink."""
    stop_norm = os.path.normcase(os.path.abspath(str(stop_at)))
    cursor = path
    while True:
        if cursor.is_symlink():
            return True
        cur_norm = os.path.normcase(os.path.abspath(str(cursor)))
        if cur_norm == stop_norm or cursor == cursor.parent:
            return False
        cursor = cursor.parent


def _read_bounded_regular_file(path: Path, *, root: Path, max_bytes: int, label: str) -> bytes:
    """Read raw bytes of a regular, non-symlink file strictly under ``root`` with a size cap."""
    if _has_symlink_in_chain(path, root):
        raise ValueError(f"{label} 禁止使用符號連結")
    try:
        resolved = path.resolve(strict=True)
        resolved.relative_to(root.resolve())
    except (OSError, ValueError) as exc:
        raise ValueError(f"{label} 路徑無效或超出允許範圍") from exc
    if not resolved.is_file():
        raise ValueError(f"找不到 {label}")
    with resolved.open("rb") as fh:
        raw = fh.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError(f"{label} 超過大小上限（{max_bytes} bytes）")
    return raw


def _locate_strategy_files(
    strat_dir: Path,
    *,
    base_dir: Path | None = None,
) -> tuple[Path | None, Path | None, bytes, dict[str, Any] | None, str]:
    root = base_dir if base_dir is not None else strat_dir.parent
    manifest_path = strat_dir / "strategy.json"
    if not manifest_path.is_file() and not manifest_path.is_symlink():
        manifest_path = strat_dir / "manifest.json"
    if not manifest_path.exists() and not manifest_path.is_symlink():
        return None, None, b"", None, "缺少 strategy.json"
    try:
        manifest_bytes = _read_bounded_regular_file(
            manifest_path, root=root, max_bytes=MAX_MANIFEST_BYTES, label="strategy.json"
        )
        manifest = json.loads(manifest_bytes.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        return manifest_path, None, b"", None, f"strategy.json 解析失敗：{exc}"
    if not isinstance(manifest, dict):
        return manifest_path, None, manifest_bytes, None, "strategy.json 必須為 JSON 物件"

    src_file = strat_dir / "strategy.py"
    if not src_file.exists() and not src_file.is_symlink():
        entry = str(manifest.get("entry") or "strategy.py").split(":")[0]
        cand_name = entry if entry.endswith(".py") else f"{entry}.py"
        if "/" in cand_name or "\\" in cand_name or ".." in cand_name:
            return manifest_path, None, manifest_bytes, manifest, "manifest entry 含有非法路徑字元"
        cand = strat_dir / cand_name
        if cand.exists() or cand.is_symlink():
            src_file = cand
        else:
            py_files = sorted(strat_dir.glob("*.py"))
            src_file = py_files[0] if py_files else src_file
    if not src_file.exists() and not src_file.is_symlink():
        return manifest_path, None, manifest_bytes, manifest, "找不到策略 Python 主檔"
    return manifest_path, src_file, manifest_bytes, manifest, ""


def _build_default_params(manifest: dict[str, Any]) -> tuple[dict[str, Any], int]:
    params: dict[str, Any] = {}
    for p in manifest.get("parameters", []) or []:
        name = str(p.get("name", ""))
        if name and "default" in p:
            params[name] = p["default"]
    lb_field = manifest.get("lookback")
    if isinstance(lb_field, int):
        lookback = lb_field
    elif isinstance(lb_field, str) and lb_field in params:
        lookback = int(params[lb_field])
    else:
        lookback = 60
    lookback = max(5, min(400, lookback))
    return params, lookback


def _isolated_subprocess_env() -> dict[str, str]:
    """Minimal OS bootstrap environment for child strategy processes (zero credentials/user env)."""
    safe_env = {
        k: v
        for k, v in os.environ.items()
        if k.upper() in ("SYSTEMROOT", "WINDIR")
    }
    safe_env["PYTHONUTF8"] = "1"
    safe_env["PYTHONDONTWRITEBYTECODE"] = "1"
    return safe_env


class IsolatedStrategyError(RuntimeError):
    """Raised when an isolated strategy subprocess times out, crashes, or violates protocol."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


# Shared isolated child runner executed in a separate subprocess (`-I -S -B`) with scrubbed env vars.
# Compiles ONLY the exact UTF-8 source bytes received via stdin after re-verifying SHA-256:
# NEVER uses importlib.util.spec_from_file_location / exec_module, so bundled __pycache__/*.pyc
# files and post-check disk swaps (TOCTOU) are completely unreachable.
_SUBPROCESS_RUNNER = r"""
import builtins, hashlib, inspect, io, json, sys, types
from dataclasses import dataclass, replace
from decimal import Context, Decimal, FloatOperation, ROUND_HALF_EVEN, localcontext

D = Decimal
ZERO = D("0")
CTX = Context(prec=50, rounding=ROUND_HALF_EVEN, Emin=-99, Emax=99)
CTX.traps[FloatOperation] = True
ALLOWED_ROOT_IMPORTS = frozenset({"collections", "decimal", "math", "typing", "dataclasses", "catos", "__future__"})

@dataclass(frozen=True)
class LiteContractSpec:
    inst_id: str
    base_per_contract: Decimal
    tick_size: Decimal
    lot_size: Decimal
    min_size: Decimal

@dataclass(frozen=True)
class LiteCandle:
    open_time_ms: int
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    closed: bool = True
    volume: Decimal = ZERO

@dataclass(frozen=True)
class LiteAccountView:
    time_ms: int = 0
    position: Decimal = ZERO
    average_entry: Decimal = ZERO
    balance: Decimal = ZERO
    realized_pnl: Decimal = ZERO
    unrealized_pnl: Decimal = ZERO
    equity: Decimal = ZERO
    fees: Decimal = ZERO
    funding_paid: Decimal = ZERO
    opened_at_ms: int | None = None
    cash: Decimal = ZERO

class LiteStrategyBase:
    _contract_spec: LiteContractSpec | None = None

    @property
    def contract_spec(self):
        return self._contract_spec

    def update_indicators(self, bar):
        raise NotImplementedError

    @property
    def ready(self):
        return True

    def on_bar(self, bar, account):
        raise NotImplementedError

def _compile_verified_strategy_class(source_text, expected_sha256, source_filename, entry_name):
    raw = source_text.encode("utf-8")
    actual_sha = hashlib.sha256(raw).hexdigest()
    if actual_sha != expected_sha256:
        raise RuntimeError(f"isolated_source_hash_mismatch:{actual_sha[:12]}!={expected_sha256[:12]}")

    shim_pkg = types.ModuleType("catos")
    shim_res = types.ModuleType("catos.research")
    shim_res.Candle = LiteCandle
    shim_res.AccountView = LiteAccountView
    shim_res.ContractSpec = LiteContractSpec
    shim_res.Strategy = LiteStrategyBase
    shim_pkg.research = shim_res
    sys.modules["catos"] = shim_pkg
    sys.modules["catos.research"] = shim_res

    orig_import = builtins.__import__
    def restricted_import(name, globals=None, locals=None, fromlist=(), level=0):
        if level != 0:
            raise ImportError(f"relative import forbidden: {name}")
        root = name.split(".")[0]
        if root not in ALLOWED_ROOT_IMPORTS or (root == "catos" and name != "catos.research"):
            raise ImportError(f"import not in allowlist: {name}")
        return orig_import(name, globals, locals, fromlist, level)

    mod_name = "_catos_lite_isolated_strat"
    mod = types.ModuleType(mod_name)
    mod.__file__ = source_filename
    safe_builtins = dict(vars(builtins))
    safe_builtins["__import__"] = restricted_import
    mod.__dict__["__builtins__"] = safe_builtins
    sys.modules[mod_name] = mod
    try:
        code_obj = compile(source_text, source_filename, "exec")
        exec(code_obj, mod.__dict__)
    finally:
        sys.modules.pop(mod_name, None)

    cls_name = entry_name.split(":")[-1]
    cls = getattr(mod, cls_name, None)
    if cls is None or not isinstance(cls, type) or not (hasattr(cls, "update_indicators") and hasattr(cls, "on_bar")):
        raise RuntimeError(f"找不到或無效的策略入口類別：{entry_name}")
    return cls

def _build_instance(cls, params, quantity, contract_spec):
    sig = inspect.signature(cls.__init__)
    init_kwargs = {k: v for k, v in params.items() if k in sig.parameters}
    if "quantity" in sig.parameters:
        init_kwargs["quantity"] = D(str(quantity))
    inst = cls(**init_kwargs)
    if contract_spec is not None:
        inst._contract_spec = replace(contract_spec)
    return inst

def _parse_contract_spec(raw):
    if not raw:
        return None
    return LiteContractSpec(
        inst_id=str(raw["inst_id"]),
        base_per_contract=D(str(raw["base_per_contract"])),
        tick_size=D(str(raw["tick_size"])),
        lot_size=D(str(raw["lot_size"])),
        min_size=D(str(raw["min_size"])),
    )

def _run():
    proto_out = sys.stdout
    sys.stdout = io.StringIO()
    payload = json.loads(sys.stdin.read())
    mode = payload.get("mode", "restart_check")
    cls = _compile_verified_strategy_class(
        payload["source_text"],
        payload["expected_source_sha256"],
        payload.get("source_filename", "<strategy>"),
        payload["entry_name"],
    )
    params = payload.get("params") or {}
    raw_candles = payload["candles"]
    candles = [LiteCandle(int(c[0]), D(c[1]), D(c[2]), D(c[3]), D(c[4]), True, ZERO) for c in raw_candles]
    contract_spec = _parse_contract_spec(payload.get("contract_spec"))

    if mode == "restart_check":
        lookback = int(payload["lookback"])
        quantity = payload.get("quantity", "10")
        restart_idx = lookback + 20
        mismatches = []
        sample_signals = []
        with localcontext(CTX):
            inst_a = _build_instance(cls, params, quantity, contract_spec)
            pos_a = ZERO
            outputs_a = {}
            pos_before = {}
            for i, bar in enumerate(candles):
                inst_a.update_indicators(bar)
                if i >= restart_idx:
                    pos_before[i] = pos_a
                if inst_a.ready:
                    acct = LiteAccountView(
                        time_ms=bar.open_time_ms,
                        position=pos_a,
                        balance=D("5000"),
                        equity=D("5000"),
                        cash=D("5000"),
                    )
                    out = inst_a.on_bar(bar, acct)
                    if out is not None and (not isinstance(out, Decimal) or not out.is_finite()):
                        raise TypeError(f"策略輸出必須是有限 Decimal 或 None，收到 {type(out).__name__}")
                    if i >= restart_idx:
                        outputs_a[i] = out
                    if out is not None:
                        pos_a = out

            inst_b = _build_instance(cls, params, quantity, contract_spec)
            for wb in candles[restart_idx - lookback : restart_idx]:
                inst_b.update_indicators(wb)
            pos_b = pos_before.get(restart_idx, ZERO)
            for i in range(restart_idx, len(candles)):
                bar = candles[i]
                inst_b.update_indicators(bar)
                acct = LiteAccountView(
                    time_ms=bar.open_time_ms,
                    position=pos_b,
                    balance=D("5000"),
                    equity=D("5000"),
                    cash=D("5000"),
                )
                out_b = inst_b.on_bar(bar, acct) if inst_b.ready else None
                if out_b is not None and (not isinstance(out_b, Decimal) or not out_b.is_finite()):
                    raise TypeError(f"策略輸出必須是有限 Decimal 或 None，收到 {type(out_b).__name__}")
                out_a = outputs_a.get(i)
                if out_a != out_b:
                    mismatches.append({"bar_offset": i - restart_idx, "continuous": str(out_a), "restarted": str(out_b)})
                if out_b is not None:
                    pos_b = out_b
                    if len(sample_signals) < 5:
                        sample_signals.append(f"bar+{i - restart_idx} -> {out_b}")

        result = {
            "bars_compared": len(candles) - restart_idx,
            "mismatches": mismatches[:5],
            "mismatch_count": len(mismatches),
            "sample_signals": sample_signals,
        }
    elif mode == "evaluate":
        quantity = payload["quantity"]
        av = payload["account_view"]
        acct_view = LiteAccountView(
            time_ms=int(av["time_ms"]),
            position=D(av["position"]),
            average_entry=D(av["average_entry"]),
            balance=D(av["balance"]),
            realized_pnl=D(av["realized_pnl"]),
            unrealized_pnl=D(av["unrealized_pnl"]),
            equity=D(av["equity"]),
            fees=D(av["fees"]),
            funding_paid=D(av["funding_paid"]),
            opened_at_ms=None if av.get("opened_at_ms") is None else int(av["opened_at_ms"]),
            cash=D(av["balance"]),
        )
        with localcontext(CTX):
            inst = _build_instance(cls, params, quantity, contract_spec)
            for bar in candles:
                inst.update_indicators(bar)
            if not inst.ready:
                result = {"status": "not_ready", "target": None}
            else:
                raw_target = inst.on_bar(candles[-1], acct_view)
                if raw_target is None:
                    result = {"status": "ok", "target": None}
                elif isinstance(raw_target, Decimal) and raw_target.is_finite():
                    result = {"status": "ok", "target": str(raw_target)}
                else:
                    result = {"status": "invalid_target_type", "target": None}
    else:
        raise RuntimeError(f"unknown isolated mode: {mode}")

    proto_out.write(json.dumps(result, ensure_ascii=False))
    proto_out.flush()

_run()
"""


def _neutral_subprocess_cwd() -> str:
    """Return an existing directory outside the repo and strategies/ without probing/writing to disk."""
    for raw in (os.environ.get("TEMP"), os.environ.get("TMP"), os.environ.get("TMPDIR"), "/tmp"):
        if raw and os.path.isdir(raw):
            return raw
    return str(Path(sys.executable).resolve().parent)


def run_isolated_strategy_subprocess(
    payload: dict[str, Any],
    *,
    timeout_s: float = ISOLATED_SUBPROCESS_TIMEOUT_S,
) -> dict[str, Any]:
    """Execute verified strategy source bytes in an isolated `-I -S -B` child Python subprocess."""
    wire_in = json.dumps(payload, ensure_ascii=False)
    safe_env = _isolated_subprocess_env()
    # Neutral CWD outside the untrusted strategy folder and repository tree (zero disk writes).
    neutral_cwd = _neutral_subprocess_cwd()
    creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-S", "-B", "-c", _SUBPROCESS_RUNNER],
            input=wire_in,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=timeout_s,
            env=safe_env,
            cwd=neutral_cwd,
            creationflags=creationflags,
        )
    except subprocess.TimeoutExpired as exc:
        raise IsolatedStrategyError(
            "strategy_timeout", f"隔離子行程執行逾時（超過 {timeout_s:g} 秒）"
        ) from exc

    if proc.returncode != 0:
        err_tail = (proc.stderr or proc.stdout or "").strip().splitlines()
        msg = err_tail[-1] if err_tail else f"exit code {proc.returncode}"
        raise IsolatedStrategyError("strategy_runtime_error", msg)

    stdout = proc.stdout or ""
    if len(stdout.encode("utf-8")) > MAX_ISOLATED_OUTPUT_BYTES:
        raise IsolatedStrategyError("strategy_output_limit", "隔離子行程輸出超過大小上限")
    try:
        parsed = json.loads(stdout.strip())
    except ValueError as exc:
        raise IsolatedStrategyError("strategy_protocol_error", f"隔離子行程回傳格式無效：{exc}") from exc
    if not isinstance(parsed, dict):
        raise IsolatedStrategyError("strategy_protocol_error", "隔離子行程回傳必須為 JSON 物件")
    return parsed


def verify_folder_strategy(
    project_root: Path,
    folder_name: str,
    market_store: MarketSeriesStore,
) -> dict[str, Any]:
    """Run strict allowlist AST check + isolated-subprocess two-pass cold-restart verification."""
    if "/" in folder_name or "\\" in folder_name or ".." in folder_name:
        raise ValueError("非法策略資料夾名稱")
    base_dir = (project_root / "strategies").resolve()
    raw_strat_dir = project_root / "strategies" / folder_name
    if _has_symlink_in_chain(raw_strat_dir, project_root / "strategies"):
        raise ValueError("策略資料夾禁止使用符號連結")
    strat_dir = raw_strat_dir.resolve()
    try:
        strat_dir.relative_to(base_dir)
    except ValueError:
        raise ValueError("非法策略資料夾路徑") from None
    if not strat_dir.is_dir():
        raise FileNotFoundError(f"找不到策略資料夾：{folder_name}")

    manifest_path, src_file, m_bytes, manifest, err = _locate_strategy_files(strat_dir, base_dir=base_dir)
    if err or manifest_path is None or src_file is None or manifest is None:
        return {
            "folder": folder_name,
            "strategy_id": folder_name,
            "version": "—",
            "manifest_sha256": "",
            "source_sha256": "",
            "static_ok": False,
            "restart_consistent": False,
            "verifiable": False,
            "issues": [err or "缺少檔案"],
            "bars_compared": 0,
            "mismatch_count": 0,
        }

    try:
        s_bytes = _read_bounded_regular_file(
            src_file, root=base_dir, max_bytes=MAX_SOURCE_BYTES, label="strategy.py"
        )
    except ValueError as exc:
        return {
            "folder": folder_name,
            "strategy_id": str(manifest.get("strategy_id") or folder_name),
            "version": str(manifest.get("version") or "v1"),
            "manifest_sha256": hashlib.sha256(m_bytes).hexdigest(),
            "source_sha256": "",
            "static_ok": False,
            "restart_consistent": False,
            "verifiable": False,
            "issues": [str(exc)],
            "bars_compared": 0,
            "mismatch_count": 0,
        }

    m_sha = hashlib.sha256(m_bytes).hexdigest()
    s_sha = hashlib.sha256(s_bytes).hexdigest()
    sid = str(manifest.get("strategy_id") or folder_name)
    ver = str(manifest.get("version") or "v1")
    entry_name = str(manifest.get("entry") or "")

    try:
        src_text = s_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return {
            "folder": folder_name,
            "strategy_id": sid,
            "version": ver,
            "manifest_sha256": m_sha,
            "source_sha256": s_sha,
            "static_ok": False,
            "restart_consistent": False,
            "verifiable": False,
            "issues": ["strategy.py 必須為有效 UTF-8 編碼"],
            "bars_compared": 0,
            "mismatch_count": 0,
        }

    issues = _ast_static_audit(src_text)
    if issues:
        return {
            "folder": folder_name,
            "strategy_id": sid,
            "version": ver,
            "manifest_sha256": m_sha,
            "source_sha256": s_sha,
            "static_ok": False,
            "restart_consistent": False,
            "verifiable": False,
            "issues": issues,
            "bars_compared": 0,
            "mismatch_count": 0,
        }

    raw_bars = market_store.daily_bars.get("BTC-USDT-SWAP", [])
    params, lookback = _build_default_params(manifest)
    need_bars = lookback + 40
    if len(raw_bars) < need_bars:
        return {
            "folder": folder_name,
            "strategy_id": sid,
            "version": ver,
            "manifest_sha256": m_sha,
            "source_sha256": s_sha,
            "static_ok": True,
            "restart_consistent": False,
            "verifiable": False,
            "issues": [f"歷史 K 線不足（需要 {need_bars} 根，目前 {len(raw_bars)} 根）"],
            "bars_compared": 0,
            "mismatch_count": 0,
        }

    candles_wire = [
        [b.open_time_ms, str(b.open), str(b.high), str(b.low), str(b.close)]
        for b in raw_bars[-need_bars:]
    ]
    payload = {
        "mode": "restart_check",
        "source_text": src_text,
        "expected_source_sha256": s_sha,
        "source_filename": f"strategies/{folder_name}/{src_file.name}",
        "entry_name": entry_name,
        "params": params,
        "lookback": lookback,
        "quantity": "10",
        "candles": candles_wire,
    }
    try:
        res = run_isolated_strategy_subprocess(payload, timeout_s=ISOLATED_SUBPROCESS_TIMEOUT_S)
    except IsolatedStrategyError as exc:
        msg = exc.args[0] if exc.code == "strategy_timeout" else f"隔離子行程驗證失敗：{exc}"
        return {
            "folder": folder_name,
            "strategy_id": sid,
            "version": ver,
            "manifest_sha256": m_sha,
            "source_sha256": s_sha,
            "static_ok": True,
            "restart_consistent": False,
            "verifiable": False,
            "issues": [msg],
            "bars_compared": 0,
            "mismatch_count": 0,
        }

    # Post-execution TOCTOU check: ensure files on disk did not change while verification was running.
    try:
        post_m = _read_bounded_regular_file(
            manifest_path, root=base_dir, max_bytes=MAX_MANIFEST_BYTES, label="strategy.json"
        )
        post_s = _read_bounded_regular_file(
            src_file, root=base_dir, max_bytes=MAX_SOURCE_BYTES, label="strategy.py"
        )
    except ValueError:
        post_m, post_s = b"", b""
    if hashlib.sha256(post_m).hexdigest() != m_sha or hashlib.sha256(post_s).hexdigest() != s_sha:
        return {
            "folder": folder_name,
            "strategy_id": sid,
            "version": ver,
            "manifest_sha256": m_sha,
            "source_sha256": s_sha,
            "static_ok": False,
            "restart_consistent": False,
            "verifiable": False,
            "issues": ["驗證期間策略檔案已變動（TOCTOU），已拒絕本次驗證結果"],
            "bars_compared": 0,
            "mismatch_count": 0,
        }

    bars_compared = int(res["bars_compared"])
    mismatch_count = int(res["mismatch_count"])
    consistent = mismatch_count == 0
    return {
        "folder": folder_name,
        "strategy_id": sid,
        "version": ver,
        "manifest_sha256": m_sha,
        "source_sha256": s_sha,
        "static_ok": True,
        "restart_consistent": consistent,
        "verifiable": consistent,
        "lookback_bars": lookback,
        "bars_compared": bars_compared,
        "mismatch_count": mismatch_count,
        "mismatches": res.get("mismatches", []),
        "sample_signals": res.get("sample_signals", []),
        "issues": [] if consistent else [f"冷重啟後 {mismatch_count}/{bars_compared} 根輸出不一致，違反無狀態重啟原則"],
        "verified_at_utc": _now_utc_iso(),
    }


def _record_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@contextmanager
def _sidecar_file_lock(target_path: Path):
    lock_file = Path(f"{target_path}.lock")
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    stream = lock_file.open("a+b")
    deadline = time.monotonic() + 5.0
    try:
        while True:
            try:
                stream.seek(0, 2)
                if stream.tell() == 0:
                    stream.write(b"0")
                    stream.flush()
                stream.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise RuntimeError("核准紀錄檔案鎖忙碌逾時，請稍後再試。") from None
                time.sleep(0.05)
        yield
    finally:
        try:
            if os.name == "nt":
                import msvcrt

                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        finally:
            stream.close()


class StrategyApprovalLedger:
    """Append-only hash-chained strategy approval ledger with explicit human confirmation & cross-process lock."""

    def __init__(self, approvals_path: Path):
        self.path = approvals_path

    def _load_records_unlocked(self) -> tuple[list[dict[str, Any]], bool]:
        """Every readable record and whether the file is intact. Damaged content is an answer, not an exception."""
        if not self.path.is_file():
            return [], True
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            return [], False
        records: list[dict[str, Any]] = []
        prev = "GENESIS"
        chain_ok = True
        for line in lines:
            text = line.strip()
            if not text:
                continue
            try:
                rec = json.loads(text)
                expected_hash = _record_hash({k: v for k, v in rec.items() if k != "record_hash"})
            except (ValueError, AttributeError, RecursionError):  # not JSON, not an object, or not encodable
                chain_ok = False
                continue
            if rec.get("prev_hash") != prev or rec.get("record_hash") != expected_hash:
                chain_ok = False
            prev = str(rec.get("record_hash", ""))
            records.append(rec)
        return records, chain_ok

    def load_records(self) -> tuple[list[dict[str, Any]], bool]:
        with _APPROVAL_LOCK:
            return self._load_records_unlocked()

    def active_approvals(self) -> tuple[dict[str, dict[str, Any]], bool]:
        records, chain_ok = self.load_records()
        if not chain_ok:
            return {}, False  # the damaged line may have been a revocation
        active_by_id: dict[str, dict[str, Any]] = {}
        for r in records:
            aid = str(r.get("approval_id", ""))
            if r.get("action") == "approve":
                active_by_id[aid] = r
            elif r.get("action") == "revoke":
                active_by_id.pop(aid, None)
        by_folder: dict[str, dict[str, Any]] = {}
        for rec in active_by_id.values():
            by_folder[str(rec["folder"])] = rec
        return by_folder, chain_ok

    def append_approval(
        self,
        *,
        verification: dict[str, Any],
        confirm_text: str,
        operator_note: str = "",
    ) -> dict[str, Any]:
        if confirm_text.strip() != "核准策略":
            raise ValueError("請正確輸入「核准策略」四字，由使用者本人完成確認。")
        if not verification.get("static_ok") or not verification.get("restart_consistent"):
            raise ValueError("該策略尚未通過白名單靜態檢核與冷重啟一致性驗證，禁止核准。")

        with _APPROVAL_LOCK, _sidecar_file_lock(self.path):
            records, chain_ok = self._load_records_unlocked()
            if not chain_ok:
                raise RuntimeError("核准紀錄雜湊鏈異常，已拒絕寫入。")
            prev_hash = str(records[-1]["record_hash"]) if records else "GENESIS"
            ts = _now_utc_iso()
            raw_id = f"{verification['strategy_id']}:{verification['manifest_sha256']}:{verification['source_sha256']}:{ts}"
            approval_id = hashlib.sha256(raw_id.encode("utf-8")).hexdigest()[:32]
            body = {
                "approval_id": approval_id,
                "action": "approve",
                "ts_utc": ts,
                "folder": verification["folder"],
                "strategy_id": verification["strategy_id"],
                "version": verification["version"],
                "manifest_sha256": verification["manifest_sha256"],
                "source_sha256": verification["source_sha256"],
                "bars_compared": verification["bars_compared"],
                "operator_note": operator_note.strip()[:200],
                "prev_hash": prev_hash,
            }
            rec = {**body, "record_hash": _record_hash(body)}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())
            return rec

    def append_revoke(self, *, approval_id: str, confirm_text: str, reason: str = "") -> dict[str, Any]:
        if confirm_text.strip() != "撤銷核准":
            raise ValueError("請正確輸入「撤銷核准」四字以確認撤銷。")
        with _APPROVAL_LOCK, _sidecar_file_lock(self.path):
            records, chain_ok = self._load_records_unlocked()
            if not chain_ok:
                raise RuntimeError("核准紀錄雜湊鏈異常，已拒絕寫入。")
            target = next((r for r in records if r.get("approval_id") == approval_id and r.get("action") == "approve"), None)
            if target is None:
                raise KeyError(f"找不到核准編號：{approval_id}")
            prev_hash = str(records[-1]["record_hash"])
            body = {
                "approval_id": approval_id,
                "action": "revoke",
                "ts_utc": _now_utc_iso(),
                "folder": target["folder"],
                "strategy_id": target["strategy_id"],
                "reason": reason.strip()[:200] or "operator_revoke",
                "prev_hash": prev_hash,
            }
            rec = {**body, "record_hash": _record_hash(body)}
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())
            return rec
