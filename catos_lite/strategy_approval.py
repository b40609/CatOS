"""Isolated AI Agent Strategy Verifier (Allowlist AST + Subprocess Execution) & Approval Ledger.

Hardened per Opus 5.5 xhigh verification Round 1 (P2-6) and 2026-12-25 strategy-isolation fixes:
  1. Static AST audit uses a STRICT IMPORT ALLOWLIST (`collections`, `decimal`, `math`,
     `typing`, `dataclasses`, `catos.research`), rejects relative imports (`level != 0`), and blocks
     dunder escapes (`__builtins__`, `__float__`, `__subclasses__`, etc.), `getattr`/`globals`/
     `locals`/`eval`/`exec`/`open`/`float`.
  2. Candidate strategy code is NEVER loaded via `exec_module` / `spec_from_file_location`
     (so bundled `__pycache__/*.pyc` files are NEVER read) and NEVER executes inside the FastAPI
     server process: cold-restart verification, folder-slot evaluation, and offline benchmark
     sequence comparison all run in a shared dedicated child Python subprocess (`-I -S -B -X utf8`)
     with scrubbed env vars, streaming stdout/stderr byte caps, a per-invocation 256-bit protocol
     token on a private duplicated pipe fd (with fd 1 / `sys.stdout` redirected to `os.devnull`),
     and raw UTF-8 source bytes re-hashed inside the child before `compile`/`exec`.
  3. Security boundary honesty (NOT an OS sandbox): process/env separation, raw-byte hashing,
     private protocol framing, and AST allowlisting block accidental host-memory or credential-env
     exposure, `.pyc` hash bypasses, output floods, accidental stdout corruption / missing-field
     downgrades, and check-to-exec swaps. However, this is NOT an OS/kernel container sandbox:
     strategy code shares the child Python process with the runner wrapper and runs under the
     current OS user's permissions, so a deliberately crafted Python escape could still attempt
     local file reads (including `~/.catos/` credential files), network access, or in-process
     tampering with the runner reply (the protocol token/schema check prevents accidental stdout
     interference and malformed replies, NOT cryptographic proof against an in-process escape).
     Manual source review and hash-bound human approval remain mandatory for any third-party strategy.
  4. Hash-chained append-only approval ledger (`approvals.jsonl`) requires explicit human
     confirmation text ("核准策略" / "撤銷核准") and binds every approval to exact full 64-hex
     SHA-256 hashes of both `strategy.py` and `strategy.json`.
"""

from __future__ import annotations

import ast
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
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
MAX_ISOLATED_STDERR_BYTES = 64 * 1024
MAX_ISOLATED_ERROR_CHARS = 512
ISOLATED_SUBPROCESS_TIMEOUT_S = 15.0
MANIFEST_INT_MIN = -1_000_000
MANIFEST_INT_MAX = 1_000_000
MIN_LOOKBACK_BARS = 1
MAX_LOOKBACK_BARS = 512
PORTFOLIO_APPROVALS_ENV = "CATOS_PORTFOLIO_STRATEGY_APPROVALS"


class ManifestLookbackRangeError(ValueError):
    """Raised when strategy.json lookback is a valid integer outside allowed bounds."""


class ApprovalSupersededError(ValueError):
    """Raised when revoking an approval_id already superseded by a newer approval for the same folder."""


class ApprovalAmbiguousIdError(ValueError):
    """Raised when revoking a legacy approval_id that appeared in multiple approve records."""


class ApprovalPersistenceUncertainError(RuntimeError):
    """Raised when ledger persistence failed and post-failure rollback/recheck could not confirm state."""


def resolve_portfolio_approvals_path(
    *,
    project_root: Path | None = None,
    work_dir: Path | None = None,
    explicit_path: str | Path | None = None,
) -> Path:
    """Single source of truth for CatOS Lite portfolio/shadow-follow approval ledger path.

    Both ``explicit_path`` and ``CATOS_PORTFOLIO_STRATEGY_APPROVALS`` resolve relative paths
    against ``project_root`` when provided so CLI, API, and shadow-follow share one file
    regardless of process working directory.
    """
    base_root = Path(project_root).resolve() if project_root is not None else None
    if explicit_path is not None and str(explicit_path).strip():
        raw = Path(explicit_path).expanduser()
        if not raw.is_absolute() and base_root is not None:
            return (base_root / raw).resolve()
        return raw.resolve()
    env_override = (os.environ.get(PORTFOLIO_APPROVALS_ENV) or "").strip()
    if env_override:
        raw = Path(env_override).expanduser()
        if not raw.is_absolute() and base_root is not None:
            return (base_root / raw).resolve()
        return raw.resolve()
    if work_dir is not None:
        return (Path(work_dir).resolve() / "strategy-approvals" / "approvals.jsonl").resolve()
    base = base_root if base_root is not None else Path.cwd().resolve()
    return (base / "outputs" / "core-portfolio" / "strategy-approvals" / "approvals.jsonl").resolve()


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"strategy.json 禁止非有限數值常數：{token}")


def parse_strict_manifest_json(raw_bytes: bytes) -> dict[str, Any]:
    """Decode strategy.json strictly: UTF-8 JSON object with no NaN/Infinity constants."""
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("strategy.json 必須為有效 UTF-8 編碼") from exc
    try:
        manifest = json.loads(text, parse_constant=_reject_json_constant)
    except ValueError as exc:
        raise ValueError(f"strategy.json 解析失敗：{exc}") from exc
    if not isinstance(manifest, dict):
        raise ValueError("strategy.json 必須為 JSON 物件")
    return manifest


def parse_strict_int(
    value: Any,
    *,
    field_name: str,
    min_val: int = MANIFEST_INT_MIN,
    max_val: int = MANIFEST_INT_MAX,
) -> int:
    """Accept ONLY true Python int (reject bool, float like 20.9/1e400/inf, str, None) within bounds."""
    if type(value) is not int:
        raise ValueError(f"strategy.json {field_name} 必須為整數（收到 {type(value).__name__}）")
    if value < min_val or value > max_val:
        raise ValueError(f"strategy.json {field_name} 超出允許整數範圍 [{min_val}, {max_val}]")
    return value


def parse_manifest_params_and_lookback(
    manifest: dict[str, Any],
    *,
    slot_params: dict[str, Any] | None = None,
    min_lookback: int = MIN_LOOKBACK_BARS,
    max_lookback: int = MAX_LOOKBACK_BARS,
) -> tuple[dict[str, int], int]:
    """Shared strict parser for strategy.json parameters and lookback across verify/adapter/scan."""
    if not isinstance(manifest, dict):
        raise ValueError("strategy.json 必須為 JSON 物件")
    raw_params = manifest.get("parameters")
    if raw_params is not None and not isinstance(raw_params, list):
        raise ValueError("strategy.json parameters 必須為陣列")
    defaults: dict[str, int] = {}
    for p in raw_params or []:
        if not isinstance(p, dict):
            raise ValueError("strategy.json parameters 項目必須為 JSON 物件")
        raw_name = p.get("name")
        if raw_name is not None and not isinstance(raw_name, str):
            raise ValueError("strategy.json parameters[].name 必須為字串")
        name = str(raw_name or "")
        for bound_key in ("min", "max"):
            if bound_key in p:
                parse_strict_int(p[bound_key], field_name=f"參數 {name or '?'} {bound_key}")
        if name and "default" in p:
            defaults[name] = parse_strict_int(p["default"], field_name=f"參數 {name} 預設值")

    effective_params: dict[str, int] = dict(defaults)
    if slot_params:
        for k, v in slot_params.items():
            effective_params[str(k)] = parse_strict_int(v, field_name=f"覆寫參數 {k}")

    lb_field = manifest.get("lookback")
    if lb_field is None:
        lookback = 60
    elif type(lb_field) is int:
        lookback = parse_strict_int(lb_field, field_name="lookback")
    elif isinstance(lb_field, str) and lb_field in effective_params:
        lookback = effective_params[lb_field]
    else:
        raise ValueError("strategy.json lookback 欄位無效（必須為整數或已定義的參數名稱）")

    if lookback < min_lookback or lookback > max_lookback:
        raise ManifestLookbackRangeError(
            f"lookback={lookback} 超出允許範圍 [{min_lookback}, {max_lookback}]。"
        )
    return defaults, lookback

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
        manifest = parse_strict_manifest_json(manifest_bytes)
    except Exception as exc:  # noqa: BLE001
        return manifest_path, None, b"", None, str(exc)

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


def _build_default_params(manifest: dict[str, Any]) -> tuple[dict[str, int], int]:
    return parse_manifest_params_and_lookback(
        manifest,
        min_lookback=MIN_LOOKBACK_BARS,
        max_lookback=MAX_LOOKBACK_BARS,
    )


def inspect_strategy_folder(project_root: Path, folder_name: str) -> dict[str, Any]:
    """Bounded, symlink-safe, read-only inspection of one `strategies/<folder>/` directory."""
    if "/" in folder_name or "\\" in folder_name or ".." in folder_name:
        return {"ok": False, "folder": folder_name, "error": "非法策略資料夾名稱"}
    strat_base = project_root / "strategies"
    try:
        base_dir = strat_base.resolve()
    except OSError:
        return {"ok": False, "folder": folder_name, "error": "找不到 strategies 目錄"}
    raw_strat_dir = strat_base / folder_name
    if _has_symlink_in_chain(raw_strat_dir, strat_base):
        return {"ok": False, "folder": folder_name, "error": "策略資料夾禁止使用符號連結"}
    try:
        strat_dir = raw_strat_dir.resolve()
        strat_dir.relative_to(base_dir)
    except (OSError, ValueError):
        return {"ok": False, "folder": folder_name, "error": "非法策略資料夾路徑"}
    if not strat_dir.is_dir():
        return {"ok": False, "folder": folder_name, "error": f"找不到策略資料夾：{folder_name}"}

    manifest_path, src_file, m_bytes, manifest, err = _locate_strategy_files(strat_dir, base_dir=base_dir)
    m_sha = hashlib.sha256(m_bytes).hexdigest() if m_bytes else ""
    if err or manifest_path is None or src_file is None or manifest is None:
        return {
            "ok": False,
            "folder": folder_name,
            "manifest_path": manifest_path,
            "source_path": src_file,
            "manifest": manifest if isinstance(manifest, dict) else None,
            "manifest_sha256": m_sha,
            "source_sha256": "",
            "source_bytes": b"",
            "error": err or "缺少檔案",
        }
    try:
        s_bytes = _read_bounded_regular_file(
            src_file, root=base_dir, max_bytes=MAX_SOURCE_BYTES, label="strategy.py"
        )
    except ValueError as exc:
        return {
            "ok": False,
            "folder": folder_name,
            "manifest_path": manifest_path,
            "source_path": src_file,
            "manifest": manifest,
            "manifest_sha256": m_sha,
            "source_sha256": "",
            "source_bytes": b"",
            "error": str(exc),
        }
    return {
        "ok": True,
        "folder": folder_name,
        "manifest_path": manifest_path,
        "source_path": src_file,
        "manifest": manifest,
        "manifest_sha256": m_sha,
        "source_sha256": hashlib.sha256(s_bytes).hexdigest(),
        "source_bytes": s_bytes,
        "error": "",
    }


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


# Shared isolated child runner executed in a separate subprocess (`-I -S -B -X utf8`) with scrubbed env vars.
# Compiles ONLY the exact UTF-8 source bytes received via stdin after re-verifying SHA-256:
# NEVER uses importlib.util.spec_from_file_location / exec_module, so bundled __pycache__/*.pyc
# files and post-check disk swaps (TOCTOU) are completely unreachable.
# Moves the protocol pipe off fd 1 and redirects fd 1 / sys.stdout to os.devnull so ordinary strategy
# prints consume zero memory and do not corrupt the JSON reply framing.
# Note: this is process-level isolation, NOT an OS/kernel sandbox; strategy and wrapper share one
# Python process, so framing/token checks do not provide cryptographic proof against an in-process escape.
_SUBPROCESS_RUNNER = r"""
import builtins, hashlib, inspect, json, os, sys, types
from dataclasses import dataclass, replace
from decimal import Context, Decimal, FloatOperation, ROUND_HALF_EVEN, localcontext

if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

D = Decimal
ZERO = D("0")
CTX = Context(prec=50, rounding=ROUND_HALF_EVEN, Emin=-99, Emax=99)
CTX.traps[FloatOperation] = True
ALLOWED_ROOT_IMPORTS = frozenset({"collections", "decimal", "math", "typing", "dataclasses", "catos", "__future__"})

def _setup_private_protocol_channel():
    proto_fd = os.dup(1)
    devnull_fd = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(devnull_fd, 1)
    finally:
        os.close(devnull_fd)
    devnull_stream = open(os.devnull, "w", encoding="utf-8")
    sys.stdout = devnull_stream
    sys.__stdout__ = devnull_stream
    return proto_fd

def _write_all(fd, data):
    view = memoryview(data)
    written = 0
    while written < len(view):
        n = os.write(fd, view[written:])
        if n <= 0:
            break
        written += n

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
    proto_fd = _setup_private_protocol_channel()
    raw_in = sys.stdin.buffer.read()
    payload = json.loads(raw_in.decode("utf-8"))
    protocol_token = payload.pop("_protocol_token", None)
    if not isinstance(protocol_token, str) or len(protocol_token) < 32:
        raise RuntimeError("missing_protocol_token")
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
        if restart_idx >= len(candles):
            raise RuntimeError("insufficient_candles_for_restart_check")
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
    elif mode == "sequence":
        quantity = payload["quantity"]
        step_ms = int(payload.get("step_ms", 3_600_000))
        equity = D(str(payload.get("equity", "10000")))
        avg_when_pos = D(str(payload.get("average_entry_when_pos", "100")))
        ready_flags = []
        targets = []
        with localcontext(CTX):
            inst = _build_instance(cls, params, quantity, contract_spec)
            pos = ZERO
            for bar in candles:
                inst.update_indicators(bar)
                is_ready = bool(inst.ready)
                ready_flags.append(is_ready)
                if not is_ready:
                    targets.append(None)
                    continue
                acct = LiteAccountView(
                    time_ms=bar.open_time_ms + step_ms,
                    position=pos,
                    average_entry=avg_when_pos if pos != ZERO else ZERO,
                    balance=equity,
                    realized_pnl=ZERO,
                    unrealized_pnl=ZERO,
                    equity=equity,
                    fees=ZERO,
                    funding_paid=ZERO,
                    cash=equity,
                )
                out = inst.on_bar(bar, acct)
                if out is not None and (not isinstance(out, Decimal) or not out.is_finite()):
                    raise TypeError(f"策略輸出必須是有限 Decimal 或 None，收到 {type(out).__name__}")
                targets.append(None if out is None else str(out))
                if out is not None:
                    pos = out
        result = {"ready_flags": ready_flags, "targets": targets}
    else:
        raise RuntimeError(f"unknown isolated mode: {mode}")

    envelope = {"protocol_token": protocol_token, "mode": mode, "result": result}
    wire_out = (json.dumps(envelope, ensure_ascii=False) + "\n").encode("utf-8")
    try:
        _write_all(proto_fd, wire_out)
    finally:
        os.close(proto_fd)

_run()
"""


def _neutral_subprocess_cwd() -> str:
    """Return an existing directory outside the repo and strategies/ without probing/writing to disk."""
    for raw in (os.environ.get("TEMP"), os.environ.get("TMP"), os.environ.get("TMPDIR"), "/tmp"):
        if raw and os.path.isdir(raw):
            return raw
    return str(Path(sys.executable).resolve().parent)


def _is_finite_decimal_str(val: Any) -> bool:
    if not isinstance(val, str) or not val:
        return False
    try:
        return D(val).is_finite()
    except (InvalidOperation, ValueError):
        return False


def _validate_isolated_result(mode: str, payload: dict[str, Any], result: dict[str, Any]) -> None:
    """Strict schema check on child subprocess results so malformed, empty, or truncated replies fail closed."""
    if mode == "restart_check":
        lookback = int(payload["lookback"])
        expected_bars = len(payload["candles"]) - (lookback + 20)
        bars_compared = result.get("bars_compared")
        mismatch_count = result.get("mismatch_count")
        mismatches = result.get("mismatches")
        sample_signals = result.get("sample_signals")
        if type(bars_compared) is not int or expected_bars < 1 or bars_compared != expected_bars:
            raise IsolatedStrategyError("strategy_protocol_error", "隔離子行程回傳 bars_compared 與預期不符")
        if type(mismatch_count) is not int or mismatch_count < 0 or mismatch_count > bars_compared:
            raise IsolatedStrategyError("strategy_protocol_error", "隔離子行程回傳 mismatch_count 無效")
        if not isinstance(mismatches, list):
            raise IsolatedStrategyError("strategy_protocol_error", "隔離子行程回傳 mismatches 格式無效")
        if mismatch_count == 0 and len(mismatches) != 0:
            raise IsolatedStrategyError("strategy_protocol_error", "隔離子行程回傳 mismatch 筆數矛盾")
        if mismatch_count > 0 and not (1 <= len(mismatches) <= min(mismatch_count, 5)):
            raise IsolatedStrategyError("strategy_protocol_error", "隔離子行程回傳 mismatch 明細異常")
        if not isinstance(sample_signals, list) or not all(isinstance(s, str) for s in sample_signals):
            raise IsolatedStrategyError("strategy_protocol_error", "隔離子行程回傳 sample_signals 格式無效")
    elif mode == "evaluate":
        if "status" not in result or "target" not in result:
            raise IsolatedStrategyError("strategy_protocol_error", "隔離子行程回傳缺少必要欄位 status 或 target")
        status = result["status"]
        target = result["target"]
        if status not in ("ok", "not_ready", "invalid_target_type"):
            raise IsolatedStrategyError("strategy_protocol_error", f"未知子行程狀態：{status}")
        if status == "ok":
            if target is not None and not _is_finite_decimal_str(target):
                raise IsolatedStrategyError("strategy_protocol_error", "隔離子行程回傳無效 target 字串")
        elif target is not None:
            raise IsolatedStrategyError("strategy_protocol_error", "非 ok 狀態下 target 必須為 None")
    elif mode == "sequence":
        n = len(payload["candles"])
        ready_flags = result.get("ready_flags")
        targets = result.get("targets")
        if not isinstance(ready_flags, list) or len(ready_flags) != n or not all(type(f) is bool for f in ready_flags):
            raise IsolatedStrategyError("strategy_protocol_error", "隔離子行程回傳 ready_flags 格式無效")
        if not isinstance(targets, list) or len(targets) != n:
            raise IsolatedStrategyError("strategy_protocol_error", "隔離子行程回傳 targets 長度無效")
        if not all(t is None or _is_finite_decimal_str(t) for t in targets):
            raise IsolatedStrategyError("strategy_protocol_error", "隔離子行程回傳 targets 含非法數值")
    else:
        raise IsolatedStrategyError("strategy_protocol_error", f"未知子行程模式：{mode}")


def run_isolated_strategy_subprocess(
    payload: dict[str, Any],
    *,
    timeout_s: float = ISOLATED_SUBPROCESS_TIMEOUT_S,
) -> dict[str, Any]:
    """Execute verified strategy source bytes in an isolated `-I -S -B -X utf8` child Python subprocess."""
    expected_mode = str(payload.get("mode") or "restart_check")
    expected_token = secrets.token_hex(32)
    wire_payload = dict(payload)
    wire_payload["_protocol_token"] = expected_token
    wire_bytes = json.dumps(wire_payload, ensure_ascii=False).encode("utf-8")
    safe_env = _isolated_subprocess_env()
    # Neutral CWD outside the untrusted strategy folder and repository tree (zero disk writes).
    neutral_cwd = _neutral_subprocess_cwd()
    creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0

    proc = subprocess.Popen(
        [sys.executable, "-I", "-S", "-B", "-X", "utf8", "-c", _SUBPROCESS_RUNNER],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=safe_env,
        cwd=neutral_cwd,
        creationflags=creationflags,
    )
    chunks: dict[str, bytearray] = {"stdout": bytearray(), "stderr": bytearray()}
    overflow = threading.Event()

    def _drain(stream: Any, name: str, limit: int) -> None:
        while True:
            block = stream.read(8192)
            if not block:
                return
            room = limit - len(chunks[name])
            if room > 0:
                chunks[name].extend(block[:room])
            if len(block) > room:
                overflow.set()
                try:
                    proc.kill()
                except OSError:
                    pass
                return

    readers: list[threading.Thread] = []
    timed_out = False
    try:
        assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
        for stream, name, limit in (
            (proc.stdout, "stdout", MAX_ISOLATED_OUTPUT_BYTES),
            (proc.stderr, "stderr", MAX_ISOLATED_STDERR_BYTES),
        ):
            t = threading.Thread(target=_drain, args=(stream, name, limit), daemon=True)
            t.start()
            readers.append(t)
        try:
            proc.stdin.write(wire_bytes)
            proc.stdin.flush()
        except OSError:
            pass
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass
        try:
            proc.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            timed_out = True
            proc.kill()
            proc.wait()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        for t in readers:
            t.join(timeout=2.0)
        for s in (proc.stdout, proc.stderr):
            if s is not None:
                try:
                    s.close()
                except OSError:
                    pass

    if timed_out:
        raise IsolatedStrategyError(
            "strategy_timeout", f"隔離子行程執行逾時（超過 {timeout_s:g} 秒）"
        )
    if overflow.is_set():
        raise IsolatedStrategyError("strategy_output_limit", "隔離子行程輸出超過大小上限")

    stdout_text = bytes(chunks["stdout"]).decode("utf-8", errors="replace")
    stderr_text = bytes(chunks["stderr"]).decode("utf-8", errors="replace")
    if proc.returncode != 0:
        err_lines = [ln for ln in (stderr_text or stdout_text).strip().splitlines() if ln.strip()]
        msg = err_lines[-1] if err_lines else f"exit code {proc.returncode}"
        if len(msg) > MAX_ISOLATED_ERROR_CHARS:
            msg = msg[:MAX_ISOLATED_ERROR_CHARS] + "…"
        raise IsolatedStrategyError("strategy_runtime_error", msg)

    try:
        envelope = json.loads(stdout_text.strip())
    except ValueError as exc:
        raise IsolatedStrategyError("strategy_protocol_error", f"隔離子行程回傳格式無效：{exc}") from exc
    if not isinstance(envelope, dict):
        raise IsolatedStrategyError("strategy_protocol_error", "隔離子行程回傳必須為 JSON 物件")
    got_token = envelope.get("protocol_token")
    if not isinstance(got_token, str) or not hmac.compare_digest(got_token, expected_token):
        raise IsolatedStrategyError("strategy_protocol_error", "隔離子行程協定權杖驗證失敗")
    if envelope.get("mode") != expected_mode:
        raise IsolatedStrategyError("strategy_protocol_error", "隔離子行程回傳模式不符")
    result = envelope.get("result")
    if not isinstance(result, dict):
        raise IsolatedStrategyError("strategy_protocol_error", "隔離子行程回傳結果必須為 JSON 物件")
    _validate_isolated_result(expected_mode, payload, result)
    return result


def verify_folder_strategy(
    project_root: Path,
    folder_name: str,
    market_store: MarketSeriesStore,
    *,
    expected_source_sha256: str | None = None,
    expected_manifest_sha256: str | None = None,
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

    # Pre-execution hash binding: if caller passed the hashes the user inspected, refuse BEFORE running any code.
    if (expected_source_sha256 is not None and s_sha != expected_source_sha256) or (
        expected_manifest_sha256 is not None and m_sha != expected_manifest_sha256
    ):
        return {
            "folder": folder_name,
            "strategy_id": sid,
            "version": ver,
            "manifest_sha256": m_sha,
            "source_sha256": s_sha,
            "static_ok": False,
            "restart_consistent": False,
            "verifiable": False,
            "hash_mismatch": True,
            "issues": ["策略檔案內容已變動，與畫面檢視的雜湊不符，請重新整理並重看內容後再核准"],
            "bars_compared": 0,
            "mismatch_count": 0,
        }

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
    try:
        params, lookback = _build_default_params(manifest)
    except ValueError as exc:
        return {
            "folder": folder_name,
            "strategy_id": sid,
            "version": ver,
            "manifest_sha256": m_sha,
            "source_sha256": s_sha,
            "static_ok": False,
            "restart_consistent": False,
            "verifiable": False,
            "issues": [str(exc)],
            "bars_compared": 0,
            "mismatch_count": 0,
        }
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

    # Defense-in-depth schema check on caller side as well (guards against empty/forged results).
    try:
        if not isinstance(res, dict):
            raise IsolatedStrategyError("strategy_protocol_error", "隔離子行程回傳必須為 JSON 物件")
        _validate_isolated_result("restart_check", payload, res)
    except IsolatedStrategyError as exc:
        return {
            "folder": folder_name,
            "strategy_id": sid,
            "version": ver,
            "manifest_sha256": m_sha,
            "source_sha256": s_sha,
            "static_ok": True,
            "restart_consistent": False,
            "verifiable": False,
            "issues": [f"隔離子行程驗證失敗：{exc}"],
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
            "hash_mismatch": True,
            "changed_during_verification": True,
            "issues": ["驗證期間策略檔案版本已變動（TOCTOU），已拒絕本次驗證結果；請重新整理並重看最新內容"],
            "bars_compared": 0,
            "mismatch_count": 0,
        }

    bars_compared = int(res["bars_compared"])
    mismatch_count = int(res["mismatch_count"])
    consistent = bars_compared >= 1 and mismatch_count == 0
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


def _split_jsonl_lines(text: str) -> list[str]:
    """Split JSONL strictly on physical LF / CRLF (never Unicode U+2028/U+2029/U+0085)."""
    out: list[str] = []
    for part in text.split("\n"):
        if part.endswith("\r"):
            part = part[:-1]
        if part.strip(" \t"):
            out.append(part)
    return out


@dataclass(frozen=True)
class _ApprovalReplayState:
    """Deterministic state folded from an intact append-only approval log.

    Formal state machine rules (single active approval per folder):
      1. Active version per folder: each ``folder`` has at most ONE currently active approval
         record in ``active_by_folder``. If the hash chain is damaged, fail closed (``{}, False``)
         and refuse all writes.
      2. First approval: when ``folder`` has no active approval, allocate a ledger-unique 32-hex
         ``approval_id`` and append ``action="approve"``, making it the folder's active record.
      3. Duplicate approval (idempotent): ONLY when ``active_by_folder[folder]`` ALREADY exists,
         its ID is unambiguous (not in ``duplicate_approval_ids``), and it matches the exact
         5-tuple ``(folder, strategy_id, version, manifest_sha256, source_sha256)``, reuse and
         return that active record without appending.
      4. Version switch & rollback (including A -> B -> A): when the requested version differs
         from ``active_by_folder[folder]`` (even if that version was approved in the past),
         the prior active record transitions to ``"superseded"``, and a brand-new unique
         ``approval_id`` is appended as the sole active record for ``folder``.
      5. Revoke active: revoking an ``"active"`` ``approval_id`` appends ``action="revoke"``,
         clears ``active_by_folder[folder]`` (superseded older versions NEVER revive), and
         transitions that ID to ``"revoked"``.
      6. Replayed / stale / ambiguous revoke:
         - legacy reused ID (in ``duplicate_approval_ids``): raise ``ApprovalAmbiguousIdError``
           without appending; operator must re-approve to mint a unique ID before revoking.
         - already ``"revoked"``: idempotent; return the original revocation record without
           appending and WITHOUT affecting any newer active approval for that folder.
         - already ``"superseded"``: raise ``ApprovalSupersededError`` without appending and
           WITHOUT affecting the newer active approval.
         - unknown ID: raise ``KeyError``.
      7. Re-approval after revoke: after revoking, ``folder`` has no active approval, so approving
         the same or another version (even within the same second) appends a brand-new unique ID.
    """

    active_by_folder: dict[str, dict[str, Any]]
    approvals_by_id: dict[str, dict[str, Any]]
    revocations_by_id: dict[str, dict[str, Any]]
    status_by_id: dict[str, str]
    duplicate_approval_ids: frozenset[str] = frozenset()


class StrategyApprovalLedger:
    """Append-only hash-chained strategy approval ledger with explicit human confirmation & cross-process lock."""

    def __init__(self, approvals_path: Path):
        self.path = approvals_path

    def _load_records_unlocked(self) -> tuple[list[dict[str, Any]], bool]:
        """Every readable record and whether the file is intact. Damaged content is an answer, not an exception."""
        if not self.path.is_file():
            return [], True
        try:
            text = self.path.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            return [], False
        lines = _split_jsonl_lines(text)
        records: list[dict[str, Any]] = []
        prev = "GENESIS"
        chain_ok = True
        for line in lines:
            try:
                rec = json.loads(line)
                expected_hash = _record_hash({k: v for k, v in rec.items() if k != "record_hash"})
            except (ValueError, AttributeError, RecursionError):  # not JSON, not an object, or not encodable
                chain_ok = False
                continue
            if (
                rec.get("action") not in ("approve", "revoke")
                or rec.get("prev_hash") != prev
                or rec.get("record_hash") != expected_hash
            ):
                chain_ok = False
            prev = str(rec.get("record_hash", ""))
            records.append(rec)
        return records, chain_ok

    def _append_record_unlocked(self, rec: dict[str, Any], *, op_label: str) -> None:
        """Shared durable append for approve/revoke with missing-LF repair and rollback-or-unknown handling."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        line_bytes = (json.dumps(rec, ensure_ascii=False) + "\n").encode("utf-8")
        existed_before = self.path.exists()
        prior_size = self.path.stat().st_size if existed_before else 0
        wrote_any = False
        rollback_ok = True
        try:
            mode = "r+b" if existed_before else "w+b"
            with self.path.open(mode) as f:
                f.seek(0, os.SEEK_END)
                prior_size = f.tell()
                needs_leading_lf = False
                if prior_size > 0:
                    f.seek(prior_size - 1)
                    needs_leading_lf = f.read(1) != b"\n"
                payload_bytes = (b"\n" + line_bytes) if needs_leading_lf else line_bytes
                f.seek(0, os.SEEK_END)
                wrote_any = True
                try:
                    f.write(payload_bytes)
                    f.flush()
                    os.fsync(f.fileno())
                except OSError:
                    try:
                        f.seek(prior_size)
                        f.truncate(prior_size)
                        f.flush()
                        try:
                            os.fsync(f.fileno())
                        except OSError:
                            pass
                    except OSError:
                        rollback_ok = False
                    raise
            return
        except OSError as write_exc:
            target_hash = str(rec.get("record_hash") or "")
            try:
                actual_size = self.path.stat().st_size if self.path.exists() else 0
                post_records, post_chain_ok = self._load_records_unlocked()
                rec_present = any(str(r.get("record_hash") or "") == target_hash for r in post_records)
            except OSError:
                actual_size = -1
                post_chain_ok = False
                rec_present = True
            if (not wrote_any or rollback_ok) and actual_size == prior_size and post_chain_ok and not rec_present:
                raise RuntimeError(f"{op_label}紀錄同步失敗，已復原至寫入前狀態（未生效）：{write_exc}") from write_exc
            raise ApprovalPersistenceUncertainError(
                f"{op_label}紀錄同步失敗且無法確認實際寫入狀態（狀態未知，請重新整理確認）：{write_exc}"
            ) from write_exc

    def load_records(self) -> tuple[list[dict[str, Any]], bool]:
        with _APPROVAL_LOCK:
            return self._load_records_unlocked()

    @staticmethod
    def _approval_identity(rec: dict[str, Any]) -> tuple[str, str, str, str, str]:
        return (
            str(rec.get("folder", "")),
            str(rec.get("strategy_id", "")),
            str(rec.get("version", "")),
            str(rec.get("manifest_sha256", "")),
            str(rec.get("source_sha256", "")),
        )

    @staticmethod
    def _replay_state(records: list[dict[str, Any]]) -> _ApprovalReplayState:
        """Fold append-only records into the canonical per-folder active state and per-ID lifecycle."""
        active_by_folder: dict[str, dict[str, Any]] = {}
        approvals_by_id: dict[str, dict[str, Any]] = {}
        revocations_by_id: dict[str, dict[str, Any]] = {}
        status_by_id: dict[str, str] = {}
        duplicate_approval_ids: set[str] = set()
        for r in records:
            action = r.get("action")
            aid = str(r.get("approval_id") or "")
            folder = str(r.get("folder") or "")
            if action == "approve":
                if not aid or not folder:
                    continue
                if aid in approvals_by_id:
                    duplicate_approval_ids.add(aid)
                prev = active_by_folder.get(folder)
                if prev is not None:
                    prev_id = str(prev.get("approval_id") or "")
                    if prev_id and prev_id != aid:
                        status_by_id[prev_id] = "superseded"
                approvals_by_id[aid] = r
                active_by_folder[folder] = r
                status_by_id[aid] = "active"
                # Only reachable if a legacy pre-fix log reused an ID within the same second.
                revocations_by_id.pop(aid, None)
            elif action == "revoke":
                if not aid:
                    continue
                target = approvals_by_id.get(aid)
                target_folder = str(target.get("folder") or "") if target is not None else folder
                current = active_by_folder.get(target_folder) if target_folder else None
                if (
                    status_by_id.get(aid) == "active"
                    and current is not None
                    and str(current.get("approval_id") or "") == aid
                ):
                    active_by_folder.pop(target_folder, None)
                    status_by_id[aid] = "revoked"
                    revocations_by_id[aid] = r
        return _ApprovalReplayState(
            active_by_folder=active_by_folder,
            approvals_by_id=approvals_by_id,
            revocations_by_id=revocations_by_id,
            status_by_id=status_by_id,
            duplicate_approval_ids=frozenset(duplicate_approval_ids),
        )

    def active_approvals(self) -> tuple[dict[str, dict[str, Any]], bool]:
        records, chain_ok = self.load_records()
        if not chain_ok:
            return {}, False  # the damaged line may have been a revocation
        state = self._replay_state(records)
        return dict(state.active_by_folder), True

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
            state = self._replay_state(records)
            folder = str(verification["folder"])
            current = state.active_by_folder.get(folder)
            if (
                current is not None
                and str(current.get("approval_id") or "") not in state.duplicate_approval_ids
                and self._approval_identity(current) == self._approval_identity(verification)
            ):
                return dict(current)

            prev_hash = str(records[-1]["record_hash"]) if records else "GENESIS"
            ts = _now_utc_iso()
            while True:
                nonce = secrets.token_hex(16)
                raw_id = (
                    f"{folder}:{verification['strategy_id']}:{verification['manifest_sha256']}:"
                    f"{verification['source_sha256']}:{ts}:{len(records)}:{prev_hash}:{nonce}"
                )
                approval_id = hashlib.sha256(raw_id.encode("utf-8")).hexdigest()[:32]
                if approval_id not in state.approvals_by_id:
                    break
            body = {
                "approval_id": approval_id,
                "action": "approve",
                "ts_utc": ts,
                "folder": folder,
                "strategy_id": verification["strategy_id"],
                "version": verification["version"],
                "manifest_sha256": verification["manifest_sha256"],
                "source_sha256": verification["source_sha256"],
                "bars_compared": verification["bars_compared"],
                "operator_note": operator_note.strip()[:200],
                "prev_hash": prev_hash,
            }
            rec = {**body, "record_hash": _record_hash(body)}
            self._append_record_unlocked(rec, op_label="核准")
            return rec

    def append_revoke(self, *, approval_id: str, confirm_text: str, reason: str = "") -> dict[str, Any]:
        if confirm_text.strip() != "撤銷核准":
            raise ValueError("請正確輸入「撤銷核准」四字以確認撤銷。")
        with _APPROVAL_LOCK, _sidecar_file_lock(self.path):
            records, chain_ok = self._load_records_unlocked()
            if not chain_ok:
                raise RuntimeError("核准紀錄雜湊鏈異常，已拒絕寫入。")
            state = self._replay_state(records)
            target = state.approvals_by_id.get(approval_id)
            if target is None:
                raise KeyError(f"找不到核准編號：{approval_id}")
            if approval_id in state.duplicate_approval_ids:
                raise ApprovalAmbiguousIdError(
                    f"核准編號 {approval_id} 在舊版紀錄中曾重複使用，無法安全判定撤銷對象；"
                    "請先重新核准該策略以取得唯一新編號後再操作。"
                )
            status = state.status_by_id.get(approval_id)
            if status == "revoked":
                existing_rev = state.revocations_by_id.get(approval_id)
                if existing_rev is not None:
                    return dict(existing_rev)
            if status == "superseded":
                folder = str(target.get("folder") or "")
                cur = state.active_by_folder.get(folder)
                cur_hint = (
                    f"（目前生效編號：{cur['approval_id']}）"
                    if cur is not None
                    else "（該資料夾目前無生效核准）"
                )
                raise ApprovalSupersededError(
                    f"核准編號 {approval_id} 已被更新的核准取代而失效，無法撤銷{cur_hint}。"
                )
            if status != "active":
                raise RuntimeError(f"核准編號 {approval_id} 狀態異常（{status}），已拒絕寫入。")
            prev_hash = str(records[-1]["record_hash"])
            body = {
                "approval_id": approval_id,
                "action": "revoke",
                "ts_utc": _now_utc_iso(),
                "folder": target["folder"],
                "strategy_id": target["strategy_id"],
                "manifest_sha256": str(target.get("manifest_sha256", "")),
                "source_sha256": str(target.get("source_sha256", "")),
                "reason": reason.strip()[:200] or "operator_revoke",
                "prev_hash": prev_hash,
            }
            rec = {**body, "record_hash": _record_hash(body)}
            self._append_record_unlocked(rec, op_label="撤銷")
            return rec
