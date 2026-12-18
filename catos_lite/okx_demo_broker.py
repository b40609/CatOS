"""Standalone OKX Demo (Simulated Trading) Broker & Execution Service for CatOS-Lite.

Hard safety invariants (hardened per Opus 5.5 xhigh cross-model verification Round 1):
  1. `x-simulated-trading: 1` is unconditionally injected into every HTTP request;
     there is NO switch to disable it and NO live trading mode (`live` is hard-locked).
  2. Credentials are loaded strictly from isolated portfolio config (`CATOS_PORTFOLIO_DEMO_CREDENTIALS`
     or `~/.catos/okx-demo-portfolio.{json,txt}`, never falling back to main single-coin Bot keys)
     and NEVER printed, logged, returned over HTTP, or persisted in SQLite.
  3. Strict endpoint allowlist (no withdrawal, no transfer, no account mode mutation).
  4. Definite business rejections (HTTP 200 + 51xxx sCode) are strictly separated from
     system/timeout errors (50xxx / HTTP 5xx / network errors): ambiguous errors ALWAYS
     query `clOrdId` first and return `UNKNOWN` (halt without resend) if unresolved.
  5. Cancel MUST confirm terminal state (`FILLED` / `CANCELED` / `REJECTED`); still-`LIVE`
     after cancel returns `UNKNOWN` so reconciler NEVER double-fills via chase market order.
  6. Persistent Taipei-day (`UTC+8`) baseline & `-20%` disaster stop-new-entries latch in SQLite.
  7. Stress gate NEVER blocks reductions/exits: first scales new risk proportionally down to fit
     available USDT margin (preventing idle capital), and if still blocked runs reduce-only.
  8. Refuses `synthetic_fallback` or stale (> 2 days) signals for Demo order execution; supports
     live public-endpoint 1Dutc candle/funding refresh from OKX.
"""

from __future__ import annotations

import base64
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from decimal import Context, Decimal, FloatOperation, InvalidOperation, ROUND_DOWN, ROUND_HALF_EVEN, localcontext
import hashlib
import hmac
import http.client
import itertools
import json
import os
import sys
from pathlib import Path
import re
import sqlite3
import ssl
import threading
import time
from typing import Any, Callable, Protocol
from urllib.parse import urlencode

from .broker import (
    BBO,
    CATOS_ORDER_TAG,
    AccountSnapshot,
    OrderResult,
    assert_mode_authorized,
    make_cl_ord_id,
)
from .config import STRATEGY_IDS, LitePortfolioConfig
from .ledger import DAY_MS, MarketSeriesStore
from .reconciler import (
    ReconcileConfig,
    RiskState,
    _execute_maker_chase,
    is_kill_switch_engaged,
    reconcile_targets,
)
from .risk import evaluate_config_and_stress
from .strategies import ALL_10_SWAPS, CARRY_3_COINS, DailyBar, TargetAllocation

D = Decimal
ZERO = D("0")
ONE = D("1")
TWO = D("2")
HUNDRED = D("100")
TAIPEI_TZ = timezone(timedelta(hours=8))

ACCOUNTING_CTX = Context(prec=50, rounding=ROUND_HALF_EVEN, Emin=-99, Emax=99)
ACCOUNTING_CTX.traps[FloatOperation] = True

DEMO_HOST = "openapi.okx.com"
PORTFOLIO_CREDENTIALS_ENV = "CATOS_PORTFOLIO_DEMO_CREDENTIALS"
CREDENTIALS_ENV = "CATOS_OKX_DEMO_CREDENTIALS"
MIN_INTERVAL_S = 0.25
TIMEOUT_S = 12.0
MAX_BODY = 2_000_000
ALGO_ORDER_TYPES = ("conditional", "oco", "trigger", "move_order_stop")

_GET_PATHS = frozenset(
    (
        "/api/v5/public/time",
        "/api/v5/public/instruments",
        "/api/v5/public/mark-price",
        "/api/v5/public/funding-rate-history",
        "/api/v5/market/ticker",
        "/api/v5/market/tickers",
        "/api/v5/market/candles",
        "/api/v5/account/config",
        "/api/v5/account/balance",
        "/api/v5/account/positions",
        "/api/v5/account/bills",
        "/api/v5/trade/order",
        "/api/v5/trade/orders-pending",
        "/api/v5/trade/orders-algo-pending",
        "/api/v5/trade/fills",
    )
)
_POST_PATHS = frozenset(
    (
        "/api/v5/trade/order",
        "/api/v5/trade/cancel-order",
        "/api/v5/account/set-leverage",
    )
)
_PUBLIC_PREFIXES = ("/api/v5/public/", "/api/v5/market/")
_INST_RE = re.compile(r"^[A-Z0-9]{2,16}-USDT(-SWAP)?$")
_CL_ORD_RE = re.compile(r"^[A-Za-z0-9]{1,32}$")

_CRED_LABELS = {
    "apikey": "api_key",
    "okxapikey": "api_key",
    "secret": "secret",
    "secretkey": "secret",
    "apisecret": "secret",
    "okxsecretkey": "secret",
    "passphrase": "passphrase",
    "apipassphrase": "passphrase",
    "okxpassphrase": "passphrase",
}
_CRED_LINE_RE = re.compile(r"\s*([^:=：]+?)\s*[:=：]\s*(.+?)\s*$")


PERMISSION_REJECT_CODE = "50124"
ORDER_NOT_FOUND_CODE = "51603"
# Fills fallback for UNKNOWN orders: /trade/fills keeps 3 days; wait for propagation before trusting "no fill".
FILLS_PAGE_LIMIT = 100
FILLS_CONFIRM_MIN_AGE_S = 600.0
FILLS_CONFIRM_MAX_AGE_S = 2 * 86_400.0
# RT-2: minimum propagation grace before a write-ahead SUBMITTING intent receiving HTTP 200 51603 is closed out.
SUBMITTING_NOT_FOUND_MIN_AGE_S = 60.0
# Right after an ambiguous submit, look for the fills a few times before declaring UNKNOWN.
SUBMIT_FILLS_CHECKS = 3
SUBMIT_FILLS_WAIT_S = 1.0

# RT-3: paginated 1Dutc candle backfill & strict contiguous window before strategy signal evaluation.
CANDLE_FIRST_PAGE_LIMIT = 100
CANDLE_NEXT_PAGE_LIMIT = 300
MAX_CANDLE_BACKFILL_PAGES = 6
MIN_CONTIGUOUS_SIGNAL_DAYS = 367
MAX_SIGNAL_LOOKBACK_DAYS = 500

# 2026-12-07 Phase A (P1-1): follow the best quote for a few rounds before chasing with a market order.
DEFAULT_POST_ONLY_ROUNDS = 3
DEFAULT_POST_ONLY_WAIT_S = 15.0

# 2026-12-07 Phase A (P1-3): OKX bill types that change a position without an order of ours.
# 9 = ADL (auto-deleveraging). Its subType (e.g. 127 seen on 2026-12-05) is recorded for audit only:
# the direction is taken from the engine's own position (ADL only ever reduces it) and the size must
# reconcile the observed gap exactly, so an unverified subType or unit never moves the ledger.
POSITION_ADJUSTMENT_BILL_TYPES: tuple[str, ...] = ("9",)
# 2026-12-08 R1 B5: the bill's own direction must match the reduction of our position. OKX v5 "Get bills
# details" subType: 125 ADL close long, 126 ADL close short, 127 ADL buy, 128 ADL sell (doc listing found on
# 2026-12-08; not yet checked against a real ADL payload -> unknown subTypes stay unexplained, fail closed).
ADL_SUBTYPE_SIDE: dict[str, str] = {"125": "sell", "126": "buy", "127": "buy", "128": "sell"}
# 2026-12-08 R1 B1: monotonic revision of what this engine holds / last wrote about the account.
ACCOUNT_REV_KV = "account_state_rev"
SQLITE_BUSY_TIMEOUT_MS = 15000


class BillList(list):
    """List of bills plus completeness metadata (2026-12-08 R1 B11). ``truncated``: the page cap was hit
    with full pages still coming; ``oldest_ts_ms``: oldest bill time read for a truncated type."""

    truncated: bool = False
    oldest_ts_ms: int | None = None
# 2026-12-07 Phase B: the portfolio engine's own actor (Phase A borrowed "demo-bot"), so the shared audit
# chain tells the single-coin Bot and the portfolio engine apart. Engage-only: catos.kill_switch.CLEAR_ACTORS
# stays {"http", "cli"}.
KILL_SWITCH_ACTOR = "catos-portfolio"


class DemoBrokerError(Exception):
    """Sanitized error that NEVER exposes credentials or raw headers."""


class OkxDemoApiError(DemoBrokerError):
    def __init__(self, code: str, msg: str, *, http_status: int = 200, outer_code: str = "", s_code: str = ""):
        super().__init__(f"OKX Demo 回應錯誤 {code}：{msg}")
        self.code = code
        self.msg = msg
        self.http_status = http_status
        self.outer_code = outer_code
        self.s_code = s_code

    @property
    def is_definite_business_reject(self) -> bool:
        """True ONLY for explicit HTTP 200 OKX order business rejections (sCode 51xxx, never 50xxx/5xx)."""
        return (
            self.http_status == 200
            and self.outer_code == "1"
            and self.s_code.startswith("51")
            and len(self.s_code) == 5
        ) or self.is_permission_reject

    @property
    def is_permission_reject(self) -> bool:
        """HTTP 200 with 50124 (API key has no trading permission for this market): OKX refused before matching."""
        return self.http_status == 200 and PERMISSION_REJECT_CODE in (self.s_code, self.code)


@dataclass(frozen=True, repr=False)
class DemoCredentials:
    api_key: str
    secret: str
    passphrase: str

    def __post_init__(self) -> None:
        for val in (self.api_key, self.secret, self.passphrase):
            if type(val) is not str or not (1 <= len(val) <= 512) or any(not (33 <= ord(c) <= 126) for c in val):
                raise DemoBrokerError("金鑰檔格式不正確（欄位須為非空、無空白的可見英數字串）")

    def __repr__(self) -> str:
        return "DemoCredentials(<redacted>)"


@dataclass(frozen=True)
class InstrumentSpec:
    inst_id: str
    inst_type: str  # "SPOT" | "SWAP"
    ct_val: Decimal
    lot_sz: Decimal
    min_sz: Decimal
    tick_sz: Decimal


@dataclass(frozen=True)
class QuantizedOrder:
    inst_id: str
    inst_type: str
    okx_sz: Decimal  # contracts for SWAP, base coin for SPOT
    base_qty: Decimal  # base coin equivalent
    notional_usdt: Decimal  # rounded 2dp for UI display
    exact_notional_usdt: Decimal  # full precision to avoid double-flooring drift in reconciler
    feasible: bool
    reason: str = ""


class HttpSender(Protocol):
    def send(self, method: str, target: str, headers: dict[str, str], body: bytes) -> tuple[int, bytes]:
        """Execute one HTTP request without retry or redirect."""


class DirectHttpsSender:
    """Direct TLS connection to openapi.okx.com (no env proxy, no cookies)."""

    def send(self, method: str, target: str, headers: dict[str, str], body: bytes) -> tuple[int, bytes]:
        conn = http.client.HTTPSConnection(
            DEMO_HOST, 443, timeout=TIMEOUT_S, context=ssl.create_default_context()
        )
        try:
            conn.request(method, target, body=body or None, headers=headers)
            resp = conn.getresponse()
            data = resp.read(MAX_BODY + 1)
            if len(data) > MAX_BODY:
                raise DemoBrokerError("OKX Demo 回應超過大小上限，已中止")
            return resp.status, data
        except DemoBrokerError:
            raise
        except Exception as exc:
            raise DemoBrokerError(f"連線 OKX Demo 失敗（{type(exc).__name__}）") from None
        finally:
            conn.close()


_RUN_KEY_SEQ = 0
_RUN_KEY_LOCK = threading.Lock()


def _next_run_key(tag: str) -> str:
    global _RUN_KEY_SEQ
    with _RUN_KEY_LOCK:
        _RUN_KEY_SEQ = (_RUN_KEY_SEQ + 1) % 10000
        seq = _RUN_KEY_SEQ
    return f"{tag}{time.time_ns() // 1_000_000}_{seq}"


def _taipei_today(now_utc: datetime | None = None) -> str:
    dt = now_utc or datetime.now(timezone.utc)
    return dt.astimezone(TAIPEI_TZ).strftime("%Y-%m-%d")


def taipei_day_start_utc(now_utc: datetime | None = None) -> str:
    """Obs-R2-1: Taipei 00:00 of the current Taipei day as a ``%Y-%m-%dT%H:%M:%SZ`` UTC string."""
    local = (now_utc or datetime.now(UTC)).astimezone(TAIPEI_TZ)
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return start.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def resolve_credentials_path() -> Path:
    """Portfolio credential path: dedicated file first, else the main single-coin Bot's demo key.

    2026-12-03 使用者指示「只是要測試而已直接用共用主線 Bot 的金鑰就好」：沒有組合專用金鑰檔時，
    改用主線 Bot 的金鑰（同 `catos/okx_demo.py` 的找法）。兩套引擎同帳戶時，主線 Bot 執行中由
    preflight 擋下（見 `_main_bot_lock_held`）。
    """
    portfolio_raw = os.environ.get(PORTFOLIO_CREDENTIALS_ENV)
    if portfolio_raw:
        return Path(portfolio_raw)
    portfolio_json = Path.home() / ".catos" / "okx-demo-portfolio.json"
    portfolio_txt = Path.home() / ".catos" / "okx-demo-portfolio.txt"
    if portfolio_json.exists():
        return portfolio_json
    if portfolio_txt.exists():
        return portfolio_txt
    # 與 catos/okx_demo.py credentials_path() 相同順序（catos_lite 不 import catos）
    main_raw = os.environ.get("CATOS_OKX_DEMO_CREDENTIALS")
    candidates = (
        [Path(main_raw)]
        if main_raw
        else [Path.home() / ".catos" / "okx-demo.json", Path.home() / "Desktop" / "OKX_API.txt"]
    )
    for main_path in candidates:
        if main_path.exists():
            return main_path
    return portfolio_json


def _main_bot_lock_held(lock_path: Path) -> bool:
    """True when a running main demo Bot holds its account lock (catos/demo_bot.py AccountGuard)."""
    try:
        handle = lock_path.open("r+b")
    except FileNotFoundError:
        return False
    except OSError:
        return True
    try:
        handle.seek(0)
        if sys.platform == "win32":
            import msvcrt

            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                return True
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return True
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        return False
    finally:
        handle.close()


def resolve_main_bot_accounts_dir(override: Path | None = None) -> Path:
    if override is not None:
        return Path(override)
    env_dir = os.environ.get("CATOS_OKX_DEMO_ACCOUNTS")
    if env_dir:
        return Path(env_dir)
    return Path.home() / ".catos" / "okx-demo-accounts"


def _parse_text_credentials(text: str, path: Path) -> list[DemoCredentials]:
    sets: list[dict[str, str]] = []
    for line in text.splitlines():
        m = _CRED_LINE_RE.match(line)
        if not m:
            continue
        key = _CRED_LABELS.get(re.sub(r"[ _-]", "", m.group(1)).lower())
        if key is None:
            continue
        val = m.group(2).strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        # Any field order (OKX's newer export lists passphrase, apikey, secretkey); a repeated field starts the next set.
        if not sets or key in sets[-1]:
            sets.append({})
        sets[-1][key] = val
    if not sets:
        raise DemoBrokerError(f"金鑰檔內找不到 apikey 欄位（{path.name}）")
    for idx, entry in enumerate(sets, 1):
        if set(entry) != {"api_key", "secret", "passphrase"}:
            raise DemoBrokerError(f"金鑰檔第 {idx} 組缺少必要欄位（{path.name}）")
    return [DemoCredentials(e["api_key"], e["secret"], e["passphrase"]) for e in sets]


def load_demo_credential_sets(path: Path | None = None) -> tuple[list[DemoCredentials], Path]:
    resolved = Path(path) if path is not None else resolve_credentials_path()
    try:
        raw = resolved.read_bytes()
    except FileNotFoundError:
        raise DemoBrokerError(
            f"找不到 OKX Demo 金鑰檔：{resolved}（組合專用 ~/.catos/okx-demo-portfolio.json 與主線 Bot 金鑰都不存在）"
        ) from None
    except OSError:
        raise DemoBrokerError(f"無法讀取 OKX Demo 金鑰檔：{resolved}") from None
    if len(raw) > 16384:
        raise DemoBrokerError(f"金鑰檔體積異常，已拒絕讀取：{resolved.name}")
    try:
        text = raw.decode("utf-16") if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise DemoBrokerError(f"金鑰檔編碼非 UTF-8/UTF-16：{resolved.name}") from None
    if text.lstrip().startswith("{"):
        try:
            obj = json.loads(text)
        except ValueError:
            raise DemoBrokerError(f"金鑰檔 JSON 解析失敗：{resolved.name}") from None
        if not isinstance(obj, dict) or set(obj) != {"api_key", "secret", "passphrase"}:
            raise DemoBrokerError(f"JSON 金鑰檔須剛好包含 api_key、secret、passphrase（{resolved.name}）")
        return [DemoCredentials(obj["api_key"], obj["secret"], obj["passphrase"])], resolved
    return _parse_text_credentials(text, resolved), resolved


def _iso_stamp(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _sign_okx(secret: str, timestamp: str, method: str, target: str, body: str) -> str:
    digest = hmac.new(secret.encode("ascii"), (timestamp + method + target + body).encode("utf-8"), hashlib.sha256).digest()
    return base64.b64encode(digest).decode("ascii")


def _dec(val: Any, default: Decimal = ZERO) -> Decimal:
    if val in (None, ""):
        return default
    try:
        d = D(str(val))
    except InvalidOperation:
        raise DemoBrokerError(f"OKX 數值欄位格式錯誤：{val!r}") from None
    if not d.is_finite():
        raise DemoBrokerError("OKX 數值欄位非有限數字")
    return d


def _fmt_dec(val: Decimal) -> str:
    with localcontext(ACCOUNTING_CTX):
        s = format(val.normalize(), "f")
        if "." in s:
            s = s.rstrip("0").rstrip(".")
        return s or "0"


def floor_to_step(value: Decimal, step: Decimal) -> Decimal:
    """Strictly floor positive value down to integer multiple of step (tolerant only to 1e-9 division dust)."""
    with localcontext(ACCOUNTING_CTX):
        if value <= ZERO or step <= ZERO:
            return ZERO
        units = ((value / step) + D("1e-9")).to_integral_value(rounding=ROUND_DOWN)
        return units * step


def align_price_to_tick(price: Decimal, tick_sz: Decimal, side: str) -> Decimal:
    with localcontext(ACCOUNTING_CTX):
        if price <= ZERO or tick_sz <= ZERO:
            return price
        steps = (price / tick_sz).to_integral_value(rounding=ROUND_DOWN)
        aligned = steps * tick_sz
        if side == "sell" and aligned < price:
            aligned += tick_sz
        return aligned


def quantize_single_order(spec: InstrumentSpec, base_qty: Decimal, mark_px: Decimal) -> QuantizedOrder:
    with localcontext(ACCOUNTING_CTX):
        if base_qty <= ZERO or mark_px <= ZERO:
            return QuantizedOrder(spec.inst_id, spec.inst_type, ZERO, ZERO, ZERO, ZERO, False, "zero_qty_or_price")
        if spec.inst_type == "SWAP":
            raw_contracts = base_qty / spec.ct_val
            contracts = floor_to_step(raw_contracts, spec.lot_sz)
            if contracts < spec.min_sz:
                return QuantizedOrder(
                    spec.inst_id,
                    "SWAP",
                    ZERO,
                    ZERO,
                    ZERO,
                    ZERO,
                    False,
                    f"below_min_sz (need >= {spec.min_sz} contracts = {round(spec.min_sz * spec.ct_val * mark_px, 2)} U)",
                )
            eff_base = contracts * spec.ct_val
            exact_n = eff_base * mark_px
            return QuantizedOrder(spec.inst_id, "SWAP", contracts, eff_base, round(exact_n, 2), exact_n, True)
        sp_qty = floor_to_step(base_qty, spec.lot_sz)
        if sp_qty < spec.min_sz:
            return QuantizedOrder(
                spec.inst_id,
                "SPOT",
                ZERO,
                ZERO,
                ZERO,
                ZERO,
                False,
                f"below_min_sz (need >= {spec.min_sz} base = {round(spec.min_sz * mark_px, 2)} U)",
            )
        exact_n = sp_qty * mark_px
        return QuantizedOrder(spec.inst_id, "SPOT", sp_qty, sp_qty, round(exact_n, 2), exact_n, True)


def align_carry_pair_orders(
    spot_spec: InstrumentSpec,
    swap_spec: InstrumentSpec,
    *,
    target_notional_usdt: Decimal,
    spot_px: Decimal,
    swap_px: Decimal,
    target_swap_notional_usdt: Decimal | None = None,
    max_imbalance_pct: Decimal = D("5.0"),
) -> tuple[QuantizedOrder, QuantizedOrder, bool, str]:
    """Quantize paired Spot + Swap carry legs DOWN together with exact precision.

    When ``target_swap_notional_usdt`` is supplied (e.g. a frozen carry share whose spot and swap
    notionals are each valued at their own mark price), base qty is bounded by
    ``min(spot_notional / spot_px, swap_notional / swap_px)`` so positive carry basis
    (``swap_px > spot_px``) never floors a frozen contract down by 1 lot.
    """
    with localcontext(ACCOUNTING_CTX):
        if target_notional_usdt <= ZERO or spot_px <= ZERO or swap_px <= ZERO:
            empty_sp = QuantizedOrder(spot_spec.inst_id, "SPOT", ZERO, ZERO, ZERO, ZERO, False, "zero_target")
            empty_sw = QuantizedOrder(swap_spec.inst_id, "SWAP", ZERO, ZERO, ZERO, ZERO, False, "zero_target")
            return empty_sp, empty_sw, False, "zero_target"

        if target_swap_notional_usdt is not None:
            if target_swap_notional_usdt <= ZERO:
                empty_sp = QuantizedOrder(spot_spec.inst_id, "SPOT", ZERO, ZERO, ZERO, ZERO, False, "zero_target")
                empty_sw = QuantizedOrder(swap_spec.inst_id, "SWAP", ZERO, ZERO, ZERO, ZERO, False, "zero_target")
                return empty_sp, empty_sw, False, "zero_target"
            raw_sw_base = min(target_notional_usdt / spot_px, target_swap_notional_usdt / swap_px)
        else:
            raw_sw_base = target_notional_usdt / swap_px
        q_sw = quantize_single_order(swap_spec, raw_sw_base, swap_px)
        if not q_sw.feasible:
            empty_sp = QuantizedOrder(spot_spec.inst_id, "SPOT", ZERO, ZERO, ZERO, ZERO, False, q_sw.reason)
            return empty_sp, q_sw, False, f"swap_infeasible:{q_sw.reason}"

        q_sp = quantize_single_order(spot_spec, q_sw.base_qty, spot_px)
        if not q_sp.feasible:
            return q_sp, q_sw, False, f"spot_infeasible:{q_sp.reason}"

        # Re-align SWAP down if SPOT lotSz caused base_qty to shrink slightly
        if q_sp.base_qty < q_sw.base_qty:
            q_sw = quantize_single_order(swap_spec, q_sp.base_qty, swap_px)
            if not q_sw.feasible:
                return q_sp, q_sw, False, f"swap_realign_infeasible:{q_sw.reason}"

        max_leg = max(q_sp.exact_notional_usdt, q_sw.exact_notional_usdt)
        imb_pct = (
            abs(q_sp.exact_notional_usdt - q_sw.exact_notional_usdt) / max_leg * HUNDRED
            if max_leg > ZERO
            else ZERO
        )
        if imb_pct > max_imbalance_pct:
            return q_sp, q_sw, False, f"imbalance_too_high:{round(imb_pct, 2)}%"
        return q_sp, q_sw, True, "ok"


class OkxDemoBroker:
    """Live-locked OKX Demo REST v5 broker implementing BrokerAdapter + real bills reconciliation."""

    mode = "demo"

    def __init__(
        self,
        credentials: DemoCredentials,
        *,
        td_mode: str = "cross",
        contract_leverage: Decimal = D("3"),
        sender: HttpSender | None = None,
        clock_ms: Callable[[], int] | None = None,
        sleep: Callable[[float], None] | None = None,
        monotonic: Callable[[], float] | None = None,
        post_only_wait_s: float = DEFAULT_POST_ONLY_WAIT_S,
        post_only_rounds: int = DEFAULT_POST_ONLY_ROUNDS,
    ):
        assert_mode_authorized(self.mode)
        if td_mode not in ("cross", "isolated"):
            raise DemoBrokerError(f"不支援的保證金模式：{td_mode}")
        self._credentials = credentials
        self.td_mode = td_mode
        self.contract_leverage = contract_leverage
        self._sender = sender if sender is not None else DirectHttpsSender()
        self._clock_ms = clock_ms or (lambda: time.time_ns() // 1_000_000)
        self._sleep = sleep or time.sleep
        self._monotonic = monotonic or time.monotonic
        self._post_only_wait_s = max(0.0, float(post_only_wait_s))
        # Read by reconciler._execute_maker_chase (segmented BBO follow) and its ref_px plumbing.
        self.post_only_rounds = max(1, int(post_only_rounds))
        self.accepts_ref_px = True
        self._gate = threading.Lock()
        self._last_req: float | None = None
        self._specs: dict[str, InstrumentSpec] = {}
        self._leverage_set: set[tuple[str, str, str]] = set()
        self._bound_store: DemoExecutionStore | None = None

    def bind_store(self, store: DemoExecutionStore | None) -> None:
        """Bind execution ledger so write-ahead order intents & fills are tracked atomically."""
        self._bound_store = store

    def __repr__(self) -> str:
        return f"OkxDemoBroker(mode=demo, td_mode={self.td_mode})"

    @property
    def post_only_wait_s(self) -> float:
        return self._post_only_wait_s

    def wait_post_only(self) -> None:
        """One resting period for a post-only order that is still the best quote (segmented BBO follow)."""
        if self._post_only_wait_s > 0:
            self._sleep(self._post_only_wait_s)

    def _request(
        self,
        method: str,
        path: str,
        params: dict[str, str] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        allowed = _GET_PATHS if method == "GET" else _POST_PATHS if method == "POST" else frozenset()
        if path not in allowed:
            raise DemoBrokerError(f"端點不在白名單：{method} {path}")
        target = path + ("?" + urlencode(params) if params else "")
        body = json.dumps(payload, separators=(",", ":")) if payload is not None else ""
        # HARD INVARIANT: x-simulated-trading: 1 is unconditionally set on every request!
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "x-simulated-trading": "1",
        }
        is_private = not path.startswith(_PUBLIC_PREFIXES)
        with self._gate:
            if self._last_req is not None:
                wait = MIN_INTERVAL_S - (self._monotonic() - self._last_req)
                if wait > 0:
                    self._sleep(wait)
            if is_private:
                stamp = _iso_stamp(self._clock_ms())
                headers.update(
                    {
                        "OK-ACCESS-KEY": self._credentials.api_key,
                        "OK-ACCESS-PASSPHRASE": self._credentials.passphrase,
                        "OK-ACCESS-TIMESTAMP": stamp,
                        "OK-ACCESS-SIGN": _sign_okx(self._credentials.secret, stamp, method, target, body),
                    }
                )
            try:
                status, raw = self._sender.send(method, target, headers, body.encode("utf-8"))
            except DemoBrokerError:
                raise
            except Exception as exc:
                raise DemoBrokerError(f"OKX Demo 請求失敗（{type(exc).__name__}）") from None
            finally:
                self._last_req = self._monotonic()

        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception:
            raise DemoBrokerError(f"OKX Demo 回應非有效 JSON（HTTP {status}）") from None
        if not isinstance(parsed, dict):
            raise DemoBrokerError("OKX Demo 回應結構異常")
        outer_code = str(parsed.get("code", ""))
        if status >= 400 or outer_code != "0":
            msg = str(parsed.get("msg", ""))
            s_code = ""
            s_msg = ""
            data_list = parsed.get("data")
            if isinstance(data_list, list) and data_list and isinstance(data_list[0], dict):
                s_code = str(data_list[0].get("sCode", ""))
                s_msg = str(data_list[0].get("sMsg", ""))
            if s_code and s_code != "0":
                raise OkxDemoApiError(
                    s_code,
                    s_msg or msg,
                    http_status=status,
                    outer_code=outer_code,
                    s_code=s_code,
                )
            raise OkxDemoApiError(
                outer_code or str(status),
                msg,
                http_status=status,
                outer_code=outer_code,
                s_code="",
            )
        data = parsed.get("data", [])
        return data if isinstance(data, list) else []

    def get_account_config(self) -> dict[str, Any]:
        rows = self._request("GET", "/api/v5/account/config")
        if not rows:
            raise DemoBrokerError("OKX account/config 回應為空")
        row = rows[0]
        raw_uid = str(row.get("uid", "")).strip()
        uid_digest = hashlib.sha256(("okx-demo:" + raw_uid).encode("utf-8")).hexdigest()[:32] if raw_uid else ""
        return {
            "label": str(row.get("label", "")),
            "acctLv": str(row.get("acctLv", "")),
            "posMode": str(row.get("posMode", "")),
            "perm": str(row.get("perm", "")),
            "uid": raw_uid[-4:],
            "uid_digest": uid_digest,
            "level": str(row.get("level", "")),
        }

    def load_instruments(self, inst_ids: list[str] | None = None) -> dict[str, InstrumentSpec]:
        want = set(inst_ids or (list(ALL_10_SWAPS) + [f"{c}-USDT" for c in CARRY_3_COINS]))
        need_types = set()
        for sym in want:
            if sym not in self._specs:
                need_types.add("SWAP" if sym.endswith("-SWAP") else "SPOT")
        for itype in sorted(need_types):
            rows = self._request("GET", "/api/v5/public/instruments", params={"instType": itype})
            for r in rows:
                iid = str(r.get("instId", ""))
                if iid not in want:
                    continue
                self._specs[iid] = InstrumentSpec(
                    inst_id=iid,
                    inst_type=itype,
                    ct_val=ONE if itype == "SPOT" else _dec(r.get("ctVal"), ONE),
                    lot_sz=_dec(r.get("lotSz"), D("0.0001")),
                    min_sz=_dec(r.get("minSz"), D("0.0001")),
                    tick_sz=_dec(r.get("tickSz"), D("0.0001")),
                )
        return {k: self._specs[k] for k in sorted(want) if k in self._specs}

    def get_spec(self, inst_id: str) -> InstrumentSpec:
        if inst_id not in self._specs:
            self.load_instruments([inst_id])
        if inst_id not in self._specs:
            raise DemoBrokerError(f"找不到 OKX 商品規格：{inst_id}")
        return self._specs[inst_id]

    def ensure_leverage(self, inst_id: str) -> None:
        if not inst_id.endswith("-SWAP"):
            return
        lev_str = _fmt_dec(self.contract_leverage)
        key = (inst_id, self.td_mode, lev_str)
        if key in self._leverage_set:
            return
        self._request(
            "POST",
            "/api/v5/account/set-leverage",
            payload={"instId": inst_id, "lever": lev_str, "mgnMode": self.td_mode},
        )
        self._leverage_set.add(key)

    def get_balance_summary(self) -> dict[str, Any]:
        rows = self._request("GET", "/api/v5/account/balance")
        if not rows:
            raise DemoBrokerError("OKX account/balance 回應為空")
        top = rows[0]
        total_eq = _dec(top.get("totalEq"), ZERO)
        details: dict[str, dict[str, Decimal]] = {}
        for d in top.get("details", []) or []:
            ccy = str(d.get("ccy", ""))
            if not ccy:
                continue
            details[ccy] = {
                "eq": _dec(d.get("eq"), ZERO),
                "cash_bal": _dec(d.get("cashBal"), ZERO),
                "avail_bal": _dec(d.get("availBal"), ZERO),
                "avail_eq": _dec(d.get("availEq"), ZERO),
                "eq_usd": _dec(d.get("eqUsd"), ZERO),
                "frozen_bal": _dec(d.get("frozenBal"), ZERO),
            }
        usdt = details.get(
            "USDT",
            {"eq": ZERO, "cash_bal": ZERO, "avail_bal": ZERO, "avail_eq": ZERO, "eq_usd": ZERO, "frozen_bal": ZERO},
        )
        return {
            "total_eq_usd": total_eq,
            "usdt_eq": usdt["eq"],
            "usdt_avail": usdt["avail_bal"],
            "usdt_cash_bal": usdt["cash_bal"],
            "details": details,
        }

    def get_raw_positions(self) -> list[dict[str, Any]]:
        return self._request("GET", "/api/v5/account/positions", params={"instType": "SWAP"})

    def get_pending_orders(self) -> list[dict[str, Any]]:
        return self._request("GET", "/api/v5/trade/orders-pending")

    def get_pending_algo_orders(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for ord_type in ALGO_ORDER_TYPES:
            rows = self._request("GET", "/api/v5/trade/orders-algo-pending", params={"instType": "SWAP", "ordType": ord_type})
            out.extend(rows)
        return out

    def get_funding_bills(self, limit: int = 100, max_pages: int = 3) -> list[dict[str, Any]]:
        """Paginated real OKX funding fee settlement bills (type=8) up to max_pages * 100 rows."""
        page_size = max(1, min(100, int(limit)))
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        after_id: str | None = None

        for _ in range(max(1, int(max_pages))):
            params = {"instType": "SWAP", "type": "8", "limit": str(page_size)}
            if after_id:
                params["after"] = after_id
            rows = self._request("GET", "/api/v5/account/bills", params=params)
            if not rows:
                break
            added_this_page = 0
            for r in rows:
                bid = str(r.get("billId", ""))
                if not bid or bid in seen:
                    continue
                seen.add(bid)
                added_this_page += 1
                out.append(
                    {
                        "bill_id": bid,
                        "ts_ms": int(r.get("ts", "0") or "0"),
                        "inst_id": str(r.get("instId", "")),
                        "ccy": str(r.get("ccy", "USDT")),
                        "pnl": str(_dec(r.get("pnl"), ZERO)),
                        "bal_chg": str(_dec(r.get("balChg"), ZERO)),
                        "fee": str(_dec(r.get("fee"), ZERO)),
                        "sub_type": str(r.get("subType", "")),
                    }
                )
            if len(rows) < page_size or added_this_page == 0:
                break
            after_id = str(rows[-1].get("billId", "")) or None
            if not after_id:
                break
        return out

    def get_position_adjustment_bills(
        self, *, bill_types: tuple[str, ...] = POSITION_ADJUSTMENT_BILL_TYPES, limit: int = 100, max_pages: int = 3
    ) -> BillList:
        """Paginated ADL (type=9) bills for SWAP. Only rows whose own ``type`` echoes the request are kept.

        2026-12-08 R1 B11: returns a ``BillList`` (a plain list for old callers) whose ``truncated`` is True
        when a bill type still had a full page after ``max_pages`` (older bills may exist that were not
        read) and whose ``oldest_ts_ms`` is the oldest bill time actually read for such a type, so the caller
        can prove whether the read covers a position's whole lifetime."""
        page_size = max(1, min(100, int(limit)))
        out = BillList()
        seen: set[str] = set()
        for bill_type in bill_types:
            after_id: str | None = None
            pages = max(1, int(max_pages))
            exhausted = False
            oldest: int | None = None
            for _ in range(pages):
                params = {"instType": "SWAP", "type": bill_type, "limit": str(page_size)}
                if after_id:
                    params["after"] = after_id
                rows = self._request("GET", "/api/v5/account/bills", params=params)
                if not rows:
                    exhausted = True
                    break
                added = 0
                for r in rows:
                    bid = str(r.get("billId", ""))
                    if not bid or bid in seen or str(r.get("type", "")) != bill_type:
                        continue
                    seen.add(bid)
                    added += 1
                    out.append(
                        {
                            "bill_id": bid,
                            "bill_type": bill_type,
                            "sub_type": str(r.get("subType", "")),
                            "ts_ms": int(r.get("ts", "0") or "0"),
                            "inst_id": str(r.get("instId", "")),
                            "sz": str(_dec(r.get("sz"), ZERO)),
                            "px": str(_dec(r.get("px"), ZERO)),
                            "bal_chg": str(_dec(r.get("balChg"), ZERO)),
                            "pnl": str(_dec(r.get("pnl"), ZERO)),
                            "fee": str(_dec(r.get("fee"), ZERO)),
                        }
                    )
                for r in rows:
                    try:
                        ts_r = int(r.get("ts", "0") or "0")
                    except (TypeError, ValueError):
                        continue
                    oldest = ts_r if oldest is None else min(oldest, ts_r)
                if len(rows) < page_size or added == 0:
                    exhausted = True
                    break
                after_id = str(rows[-1].get("billId", "")) or None
                if not after_id:
                    exhausted = True
                    break
            else:
                exhausted = False
            if not exhausted:
                out.truncated = True
                if oldest is not None:
                    out.oldest_ts_ms = oldest if out.oldest_ts_ms is None else max(out.oldest_ts_ms, oldest)
        return out

    def get_bbo(self, inst_id: str) -> BBO:
        if not _INST_RE.match(inst_id):
            raise DemoBrokerError(f"不合法商品代碼：{inst_id}")
        rows = self._request("GET", "/api/v5/market/ticker", params={"instId": inst_id})
        if not rows:
            raise DemoBrokerError(f"讀不到 {inst_id} 盤口報價")
        r = rows[0]
        bid = _dec(r.get("bidPx"), ZERO)
        ask = _dec(r.get("askPx"), ZERO)
        last = _dec(r.get("last"), ZERO)
        if bid <= ZERO:
            bid = last
        if ask <= ZERO:
            ask = last
        if bid <= ZERO or ask <= ZERO:
            raise DemoBrokerError(f"{inst_id} 盤口報價異常")
        return BBO(inst_id=inst_id, bid=bid, ask=ask)

    def get_snapshot(self) -> AccountSnapshot:
        with localcontext(ACCOUNTING_CTX):
            bal = self.get_balance_summary()
            raw_pos = self.get_raw_positions()
            all_want = list(ALL_10_SWAPS) + [f"{c}-USDT" for c in CARRY_3_COINS]
            specs = self.load_instruments(all_want)

            positions_qty: dict[str, Decimal] = {}
            mark_prices: dict[str, Decimal] = {}

            for p in raw_pos:
                iid = str(p.get("instId", ""))
                pos_contracts = _dec(p.get("pos"), ZERO)
                if pos_contracts == ZERO:
                    continue
                spec = specs.get(iid) or self.get_spec(iid)
                positions_qty[iid] = positions_qty.get(iid, ZERO) + (pos_contracts * spec.ct_val)
                mpx = _dec(p.get("markPx"), ZERO)
                if mpx > ZERO:
                    mark_prices[iid] = mpx

            for coin in CARRY_3_COINS:
                det = bal["details"].get(coin)
                if det and det["cash_bal"] > ZERO and det["eq_usd"] >= ONE:
                    positions_qty[f"{coin}-USDT"] = det["cash_bal"]

            for itype in ("SWAP", "SPOT"):
                trows = self._request("GET", "/api/v5/market/tickers", params={"instType": itype})
                for tr in trows:
                    iid = str(tr.get("instId", ""))
                    if iid in all_want or iid in positions_qty:
                        px = _dec(tr.get("last"), ZERO)
                        if px > ZERO:
                            mark_prices[iid] = px

            return AccountSnapshot(
                equity_usdt=bal["total_eq_usd"],
                cash_usdt=bal["usdt_avail"],
                positions_qty=positions_qty,
                mark_prices=mark_prices,
            )

    def _query_order_result(
        self,
        inst_id: str,
        cl_ord_id: str,
        fallback_side: str,
        fallback_type: str,
        req_base_qty: Decimal,
    ) -> OrderResult:
        rows = self._request("GET", "/api/v5/trade/order", params={"instId": inst_id, "clOrdId": cl_ord_id})
        if not rows:
            return OrderResult(
                cl_ord_id, inst_id, fallback_side, fallback_type, req_base_qty, ZERO, ZERO, ZERO, "UNKNOWN", reason="order_not_found"
            )
        r = rows[0]
        spec = self.get_spec(inst_id)
        # Keep LIVE distinct from PARTIAL so cancel_order verifies terminal state before chase!
        st_map = {
            "filled": "FILLED",
            "partially_filled": "PARTIAL",
            "canceled": "CANCELED",
            "mmp_canceled": "CANCELED",
            "live": "LIVE",
        }
        okx_state = str(r.get("state", "")).lower()
        state = st_map.get(okx_state, "UNKNOWN")
        acc_sz = _dec(r.get("accFillSz"), ZERO)
        filled_base = acc_sz * spec.ct_val if spec.inst_type == "SWAP" else acc_sz
        avg_px = _dec(r.get("avgPx"), ZERO)
        fee_raw = _dec(r.get("fee"), ZERO)
        fee_ccy = str(r.get("feeCcy", "USDT"))
        fee_usdt = abs(fee_raw) if fee_ccy == "USDT" else (abs(fee_raw) * avg_px if avg_px > ZERO else ZERO)
        return OrderResult(
            cl_ord_id=cl_ord_id,
            inst_id=inst_id,
            side=str(r.get("side", fallback_side)),
            order_type=fallback_type,
            requested_qty=req_base_qty,
            filled_qty=filled_base,
            avg_fill_px=avg_px,
            fee_usdt=round(fee_usdt, 6),
            state=state,
            tag=CATOS_ORDER_TAG,
            reason=okx_state,
        )

    def _resolve_ambiguous_submit(
        self,
        *,
        inst_id: str,
        cl_ord_id: str,
        side: str,
        order_type: str,
        req_base_qty: Decimal,
        err_note: str,
    ) -> OrderResult:
        """For 50xxx / HTTP 5xx / timeout errors, ALWAYS query clOrdId; if unresolved return UNKNOWN (never resend!)."""
        try:
            queried = self._query_order_result(inst_id, cl_ord_id, side, order_type, req_base_qty)
            if queried.state in ("FILLED", "PARTIAL", "LIVE", "CANCELED"):
                return queried
        except DemoBrokerError:
            pass
        # 2026-12-03 Demo: order submit and order query both answered 50013 while the order had filled.
        # Fills only ever grow, so a full-size match is conclusive right away; anything less stays UNKNOWN.
        for attempt in range(SUBMIT_FILLS_CHECKS):
            if attempt:
                self._sleep(SUBMIT_FILLS_WAIT_S)
            try:
                confirmed = self.confirm_order_from_fills(
                    inst_id=inst_id, cl_ord_id=cl_ord_id, side=side, order_type=order_type,
                    requested_qty=req_base_qty, age_s=0.0,
                )
            except DemoBrokerError:
                continue
            if confirmed is not None and confirmed.state == "FILLED":
                return confirmed
        return OrderResult(
            cl_ord_id,
            inst_id,
            side,
            order_type,
            req_base_qty,
            ZERO,
            ZERO,
            ZERO,
            "UNKNOWN",
            reason=f"ambiguous_submit:{err_note}",
        )

    def place_post_only(
        self,
        *,
        inst_id: str,
        side: str,
        qty: Decimal,
        price: Decimal,
        cl_ord_id: str,
        reduce_only: bool = False,
        ref_px: Decimal | None = None,
    ) -> OrderResult:
        assert_mode_authorized(self.mode)
        if not _INST_RE.match(inst_id) or not _CL_ORD_RE.match(cl_ord_id):
            raise DemoBrokerError("非法商品代碼或委託編號")
        spec = self.get_spec(inst_id)
        q = quantize_single_order(spec, qty, price)
        if not q.feasible:
            return OrderResult(cl_ord_id, inst_id, side, "post_only", qty, ZERO, ZERO, ZERO, "REJECTED", reason=q.reason)

        aligned_px = align_price_to_tick(price, spec.tick_sz, side)
        if spec.inst_type == "SWAP":
            self.ensure_leverage(inst_id)

        payload: dict[str, Any] = {
            "instId": inst_id,
            "tdMode": self.td_mode if spec.inst_type == "SWAP" else "cash",
            "side": side,
            "ordType": "post_only",
            "sz": _fmt_dec(q.okx_sz),
            "px": _fmt_dec(aligned_px),
            "clOrdId": cl_ord_id,
            "tag": CATOS_ORDER_TAG,
        }
        if reduce_only and spec.inst_type == "SWAP":
            payload["reduceOnly"] = True

        if self._bound_store is not None:
            self._bound_store.register_order_intent(
                cl_ord_id, inst_id, side, "post_only", q.base_qty, ref_px=ref_px if ref_px is not None else price
            )

        try:
            self._request("POST", "/api/v5/trade/order", payload=payload)
        except OkxDemoApiError as exc:
            # P1-2 FIX: ONLY explicit HTTP 200 + 51xxx business rejects are safe CANCELED!
            # Any 50xxx / HTTP 5xx / timeout MUST be queried first or treated as UNKNOWN halt!
            if exc.is_definite_business_reject:
                res_rej = OrderResult(
                    cl_ord_id, inst_id, side, "post_only", q.base_qty, ZERO, ZERO, ZERO, "CANCELED", reason=f"{exc.code}:{exc.msg}"
                )
                if self._bound_store is not None:
                    self._bound_store.record_order(res_rej)
                return res_rej
            res_amb = self._resolve_ambiguous_submit(
                inst_id=inst_id,
                cl_ord_id=cl_ord_id,
                side=side,
                order_type="post_only",
                req_base_qty=q.base_qty,
                err_note=f"{exc.code}:{exc.msg}",
            )
            if self._bound_store is not None:
                self._bound_store.record_order(res_amb)
            return res_amb
        except DemoBrokerError as exc:
            res_amb2 = self._resolve_ambiguous_submit(
                inst_id=inst_id,
                cl_ord_id=cl_ord_id,
                side=side,
                order_type="post_only",
                req_base_qty=q.base_qty,
                err_note=str(exc),
            )
            if self._bound_store is not None:
                self._bound_store.record_order(res_amb2)
            return res_amb2

        if self._post_only_wait_s > 0:
            self._sleep(self._post_only_wait_s)
        try:
            res_ok = self._query_order_result(inst_id, cl_ord_id, side, "post_only", q.base_qty)
        except DemoBrokerError as exc:
            # RT-1 FIX: POST succeeded so the order may be resting on OKX; attempt immediate cancel before returning UNKNOWN.
            c_res = self.cancel_order(inst_id=inst_id, cl_ord_id=cl_ord_id)
            if c_res.state in ("FILLED", "CANCELED", "REJECTED"):
                res_ok = OrderResult(
                    cl_ord_id=cl_ord_id,
                    inst_id=inst_id,
                    side=c_res.side or side,
                    order_type="post_only",
                    requested_qty=q.base_qty,
                    filled_qty=c_res.filled_qty,
                    avg_fill_px=c_res.avg_fill_px,
                    fee_usdt=c_res.fee_usdt,
                    state=c_res.state,
                    tag=c_res.tag,
                    reason=c_res.reason,
                )
            else:
                res_ok = OrderResult(cl_ord_id, inst_id, side, "post_only", q.base_qty, ZERO, ZERO, ZERO, "UNKNOWN", reason=str(exc))
        if self._bound_store is not None:
            self._bound_store.record_order(res_ok)
        return res_ok

    def place_market(
        self,
        *,
        inst_id: str,
        side: str,
        qty: Decimal,
        cl_ord_id: str,
        reduce_only: bool = False,
        ref_px: Decimal | None = None,
    ) -> OrderResult:
        assert_mode_authorized(self.mode)
        if not _INST_RE.match(inst_id) or not _CL_ORD_RE.match(cl_ord_id):
            raise DemoBrokerError("非法商品代碼或委託編號")
        spec = self.get_spec(inst_id)
        bbo = self.get_bbo(inst_id)
        q = quantize_single_order(spec, qty, bbo.mid)
        if not q.feasible:
            return OrderResult(cl_ord_id, inst_id, side, "market", qty, ZERO, ZERO, ZERO, "REJECTED", reason=q.reason)

        if spec.inst_type == "SWAP":
            self.ensure_leverage(inst_id)

        payload: dict[str, Any] = {
            "instId": inst_id,
            "tdMode": self.td_mode if spec.inst_type == "SWAP" else "cash",
            "side": side,
            "ordType": "market",
            "sz": _fmt_dec(q.okx_sz),
            "clOrdId": cl_ord_id,
            "tag": CATOS_ORDER_TAG,
        }
        if spec.inst_type == "SPOT":
            payload["tgtCcy"] = "base_ccy"
        if reduce_only and spec.inst_type == "SWAP":
            payload["reduceOnly"] = True

        if self._bound_store is not None:
            # ref_px = decision-time BBO mid (a chase keeps the mid seen when its maker leg was decided).
            self._bound_store.register_order_intent(
                cl_ord_id, inst_id, side, "market", q.base_qty, ref_px=ref_px if ref_px is not None else bbo.mid
            )

        try:
            self._request("POST", "/api/v5/trade/order", payload=payload)
        except OkxDemoApiError as exc:
            if exc.is_definite_business_reject:
                res_mrej = OrderResult(
                    cl_ord_id, inst_id, side, "market", q.base_qty, ZERO, ZERO, ZERO, "REJECTED", reason=f"{exc.code}:{exc.msg}"
                )
                if self._bound_store is not None:
                    self._bound_store.record_order(res_mrej)
                return res_mrej
            res_mamb = self._resolve_ambiguous_submit(
                inst_id=inst_id,
                cl_ord_id=cl_ord_id,
                side=side,
                order_type="market",
                req_base_qty=q.base_qty,
                err_note=f"{exc.code}:{exc.msg}",
            )
            if self._bound_store is not None:
                self._bound_store.record_order(res_mamb)
            return res_mamb
        except DemoBrokerError as exc:
            res_mamb2 = self._resolve_ambiguous_submit(
                inst_id=inst_id,
                cl_ord_id=cl_ord_id,
                side=side,
                order_type="market",
                req_base_qty=q.base_qty,
                err_note=str(exc),
            )
            if self._bound_store is not None:
                self._bound_store.record_order(res_mamb2)
            return res_mamb2

        try:
            res = self._query_order_result(inst_id, cl_ord_id, side, "market", q.base_qty)
            if res.state != "FILLED":
                self._sleep(0.5)
                res = self._query_order_result(inst_id, cl_ord_id, side, "market", q.base_qty)
        except DemoBrokerError as exc:
            res = OrderResult(cl_ord_id, inst_id, side, "market", q.base_qty, ZERO, ZERO, ZERO, "UNKNOWN", reason=str(exc))
        if self._bound_store is not None:
            self._bound_store.record_order(res)
        return res

    def confirm_order_from_fills(
        self,
        *,
        inst_id: str,
        cl_ord_id: str,
        side: str,
        order_type: str,
        requested_qty: Decimal,
        age_s: float,
    ) -> OrderResult | None:
        """Fallback when /trade/order cannot answer (2026-12-03 Demo: 50013 on query while the order had filled).

        Uses the pending list plus /trade/fills for this clOrdId. Returns None (stay UNKNOWN) unless:
        - fills cover the whole requested size -> FILLED (any age; fills only ever grow), or
        - the order is not pending, the fills page is not full and
          FILLS_CONFIRM_MIN_AGE_S <= age <= FILLS_CONFIRM_MAX_AGE_S -> CANCELED keeping the filled size (0 = never traded).
        """
        with localcontext(ACCOUNTING_CTX):
            spec = self.get_spec(inst_id)
            inst_type = "SWAP" if spec.inst_type == "SWAP" else "SPOT"
            pending = self._request("GET", "/api/v5/trade/orders-pending", params={"instType": inst_type, "instId": inst_id})
            if len(pending) >= FILLS_PAGE_LIMIT or any(str(p.get("clOrdId", "")) == cl_ord_id for p in pending):
                return None
            fills = self._request(
                "GET", "/api/v5/trade/fills", params={"instType": inst_type, "instId": inst_id, "limit": str(FILLS_PAGE_LIMIT)}
            )
            mine = [f for f in fills if str(f.get("clOrdId", "")) == cl_ord_id]
            size = ZERO
            notional = ZERO
            fee_usdt = ZERO
            for f in mine:
                sz = _dec(f.get("fillSz"), ZERO)
                sz_base = sz * spec.ct_val if spec.inst_type == "SWAP" else sz
                px = _dec(f.get("fillPx"), ZERO)
                fee = abs(_dec(f.get("fee"), ZERO))
                fee_usdt += fee if str(f.get("feeCcy", "USDT")) == "USDT" else fee * px
                size += sz_base
                notional += sz_base * px
            avg_px = notional / size if size > ZERO else ZERO
            fill_side = str(mine[0].get("side", side)) if mine else side
            if requested_qty > ZERO and size >= requested_qty:
                return OrderResult(
                    cl_ord_id, inst_id, fill_side, order_type, requested_qty, size, avg_px, round(fee_usdt, 6), "FILLED",
                    reason="confirmed_by_fills",
                )
            # A partial or empty answer is conclusive only when the page is not full and the age window is safe.
            if len(fills) >= FILLS_PAGE_LIMIT or not (FILLS_CONFIRM_MIN_AGE_S <= age_s <= FILLS_CONFIRM_MAX_AGE_S):
                return None
            return OrderResult(
                cl_ord_id, inst_id, fill_side, order_type, requested_qty, size, avg_px, round(fee_usdt, 6), "CANCELED",
                reason="confirmed_by_fills_not_pending" if size > ZERO else "not_pending_no_fills",
            )

    def get_order(self, *, inst_id: str, cl_ord_id: str) -> OrderResult:
        return self._query_order_result(inst_id, cl_ord_id, "buy", "post_only", ZERO)

    def cancel_order(self, *, inst_id: str, cl_ord_id: str) -> OrderResult:
        """Cancel and strictly confirm terminal state; still-LIVE returns UNKNOWN so chase never double-fills."""
        try:
            self._request("POST", "/api/v5/trade/cancel-order", payload={"instId": inst_id, "clOrdId": cl_ord_id})
        except OkxDemoApiError:
            pass
        except DemoBrokerError as exc:
            return OrderResult(cl_ord_id, inst_id, "buy", "post_only", ZERO, ZERO, ZERO, ZERO, "UNKNOWN", reason=str(exc))

        for attempt in range(3):
            try:
                res = self._query_order_result(inst_id, cl_ord_id, "buy", "post_only", ZERO)
            except DemoBrokerError as exc:
                return OrderResult(cl_ord_id, inst_id, "buy", "post_only", ZERO, ZERO, ZERO, ZERO, "UNKNOWN", reason=str(exc))
            if res.state in ("FILLED", "CANCELED", "REJECTED"):
                if self._bound_store is not None and self._bound_store.owns_order(cl_ord_id):
                    self._bound_store.record_order(res)
                return res
            if attempt < 2:
                self._sleep(0.3)

        # P2-2 FIX: Order still LIVE/PARTIAL after cancel retries -> return UNKNOWN so reconciler halts cleanly!
        return OrderResult(
            cl_ord_id, inst_id, "buy", "post_only", ZERO, ZERO, ZERO, ZERO, "UNKNOWN", reason="cancel_not_confirmed_terminal"
        )


def _trailing_contiguous_days(day_ms_iter: Any) -> list[int]:
    """Return the longest strictly contiguous (step == DAY_MS) trailing suffix of UTC day open timestamps."""
    s = sorted(set(day_ms_iter))
    if not s:
        return []
    cut = len(s) - 1
    while cut > 0 and s[cut] - s[cut - 1] == DAY_MS:
        cut -= 1
    return s[cut:]


def _fmt_day_ms(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=UTC).strftime("%Y-%m-%d")


def _backfill_closed_daily_bars(
    broker: OkxDemoBroker,
    inst_id: str,
    dmap: dict[int, DailyBar],
) -> None:
    """Paginate backwards on /api/v5/market/candles (1Dutc) until closed bars join the local archive contiguously."""
    archive_max = max(dmap) if dmap else None
    archive_tail_len = len(_trailing_contiguous_days(dmap.keys()))
    target_tail_len = max(MIN_CONTIGUOUS_SIGNAL_DAYS, min(archive_tail_len, MAX_SIGNAL_LOOKBACK_DAYS))
    after_ms: int | None = None

    for page in range(MAX_CANDLE_BACKFILL_PAGES):
        limit = CANDLE_FIRST_PAGE_LIMIT if page == 0 else CANDLE_NEXT_PAGE_LIMIT
        params: dict[str, str] = {"instId": inst_id, "bar": "1Dutc", "limit": str(limit)}
        if after_ms is not None:
            params["after"] = str(after_ms)
        rows = broker._request("GET", "/api/v5/market/candles", params=params)
        if not rows:
            break
        page_oldest_ms: int | None = None
        for r in rows:
            if not r:
                continue
            try:
                raw_ts = int(r[0])
            except (TypeError, ValueError):
                continue
            ms = (raw_ts // DAY_MS) * DAY_MS
            if page_oldest_ms is None or ms < page_oldest_ms:
                page_oldest_ms = ms
            if len(r) < 9 or str(r[8]) != "1":  # strictly closed 1D UTC candles only!
                continue
            dmap[ms] = DailyBar(ms, _dec(r[1]), _dec(r[2]), _dec(r[3]), _dec(r[4]))
        if page_oldest_ms is None or (after_ms is not None and page_oldest_ms >= after_ms):
            break
        tail = _trailing_contiguous_days(dmap.keys())
        joined_archive = archive_max is not None and page_oldest_ms <= archive_max + DAY_MS and len(tail) >= target_tail_len
        if joined_archive or len(tail) >= MAX_SIGNAL_LOOKBACK_DAYS:
            break
        after_ms = page_oldest_ms


def check_market_signal_freshness(
    market_snap: dict[str, Any],
    *,
    now_utc: datetime | None = None,
    max_stale_days: int = 2,
) -> tuple[bool, str]:
    """P1-4 + RT-3 hard gate: reject synthetic fallback, stale offline data, or non-contiguous daily series."""
    src = str(market_snap.get("source", ""))
    as_of = str(market_snap.get("as_of_utc", ""))
    if src == "synthetic_fallback" or src not in ("okx_local_archive", "okx_live_refreshed"):
        return (
            False,
            f"禁止以非真實行情（source={src or 'unknown'}）送出 OKX Demo 委託；請連線更新 OKX 真實歷史 K 線。",
        )
    if not as_of:
        return False, "缺少行情日期（as_of_utc），無法確認訊號新鮮度。"
    try:
        bar_date = datetime.strptime(as_of[:10], "%Y-%m-%d").replace(tzinfo=UTC)
    except ValueError:
        return False, f"無效行情日期格式：{as_of}"
    now = now_utc or datetime.now(UTC)
    age_days = (now.date() - bar_date.date()).days
    if age_days > max_stale_days:
        return (
            False,
            f"行情訊號已過期（最後完整日線 {as_of} 距今已 {age_days} 天，上限 {max_stale_days} 天）；請先刷新 OKX 日線後再調倉。",
        )
    daily_bars = market_snap.get("daily_bars")
    if isinstance(daily_bars, dict) and daily_bars:
        for sym in sorted(daily_bars):
            bars = daily_bars[sym] or []
            if len(bars) < 366:
                return (
                    False,
                    f"行情完整日線長度不足（{sym} 僅 {len(bars)} 根，至少需 366 根）；請重新同步完整歷史 K 線。",
                )
            window = bars[-MAX_SIGNAL_LOOKBACK_DAYS:]
            for prev_b, cur_b in itertools.pairwise(window):
                if cur_b.open_time_ms - prev_b.open_time_ms != DAY_MS:
                    msg = (
                        f"行情日線序列存在缺口（{sym}：{_fmt_day_ms(prev_b.open_time_ms)} -> {_fmt_day_ms(cur_b.open_time_ms)}），"
                        "為防趨勢訊號失真已拒絕交易；請重新同步完整歷史 K 線。"
                    )
                    return False, msg
    return True, "ok"


def refresh_market_snapshot_from_okx(
    broker: OkxDemoBroker,
    base_store: MarketSeriesStore,
) -> dict[str, Any]:
    """Append latest closed OKX 1Dutc candles (confirm='1') & 30d funding onto real archive."""
    if base_store.source != "okx_local_archive":
        # Without >= 366 days of real base history, TSMOM cannot warm up honestly on public 100-bar endpoint
        return base_store.snapshot_at(len(base_store.common_days) - 1)

    with localcontext(ACCOUNTING_CTX):
        # Copy existing bars per symbol indexed by open_time_ms
        bars_by_sym: dict[str, dict[int, DailyBar]] = {
            sym: {b.open_time_ms: b for b in bars}
            for sym, bars in base_store.daily_bars.items()
        }
        funding_by_coin: dict[str, dict[int, Decimal]] = {
            c: dict(fmap) for c, fmap in base_store.daily_funding_by_coin.items()
        }
        spot_by_sym: dict[str, dict[int, Decimal]] = {
            sp: dict(smap) for sp, smap in base_store.spot_closes.items()
        }

        for sym in ALL_10_SWAPS:
            dmap = bars_by_sym.setdefault(sym, {})
            _backfill_closed_daily_bars(broker, sym, dmap)

        for coin in CARRY_3_COINS:
            sp = f"{coin}-USDT"
            rows = broker._request("GET", "/api/v5/market/candles", params={"instId": sp, "bar": "1Dutc", "limit": "30"})
            smap = spot_by_sym.setdefault(sp, {})
            for r in rows:
                if len(r) < 9 or str(r[8]) != "1":
                    continue
                ms = (int(r[0]) // DAY_MS) * DAY_MS
                smap[ms] = _dec(r[4])

            frows = broker._request(
                "GET", "/api/v5/public/funding-rate-history", params={"instId": f"{coin}-USDT-SWAP", "limit": "100"}
            )
            fmap = funding_by_coin.setdefault(coin, {})
            day_acc: dict[int, Decimal] = {}
            for fr in frows:
                ms = (int(fr.get("fundingTime", "0") or "0") // DAY_MS) * DAY_MS
                if ms > 0:
                    day_acc[ms] = day_acc.get(ms, ZERO) + _dec(fr.get("realizedRate") or fr.get("fundingRate"), ZERO)
            fmap.update(day_acc)

        common = set(bars_by_sym.get("BTC-USDT-SWAP", {}).keys())
        for sym in ALL_10_SWAPS:
            common &= set(bars_by_sym.get(sym, {}).keys())
        all_sorted = sorted(common)
        sorted_days = _trailing_contiguous_days(all_sorted)[-1600:]
        if len(sorted_days) < MIN_CONTIGUOUS_SIGNAL_DAYS:
            if len(all_sorted) > len(sorted_days) and sorted_days:
                gap_idx = len(all_sorted) - len(sorted_days) - 1
                d_before = _fmt_day_ms(all_sorted[gap_idx])
                d_after = _fmt_day_ms(all_sorted[gap_idx + 1])
                raise DemoBrokerError(
                    f"OKX 日線序列存在無法回補的缺口（{d_before} -> {d_after}，最新連續完整日線僅 {len(sorted_days)} 根，"
                    f"低於 {MIN_CONTIGUOUS_SIGNAL_DAYS} 根安全門檻），拒絕以失真行情產生訊號。"
                )
            raise DemoBrokerError(
                f"OKX 共同連續完整日線不足（僅 {len(sorted_days)} 根，至少需 {MIN_CONTIGUOUS_SIGNAL_DAYS} 根），拒絕產生交易訊號。"
            )

        latest_day_ms = sorted_days[-1]
        as_of_utc = datetime.fromtimestamp((latest_day_ms + DAY_MS) / 1000, tz=timezone.utc).strftime("%Y-%m-%d")

        daily_bars: dict[str, list[DailyBar]] = {}
        daily_closes: dict[str, list[Decimal]] = {}
        latest_prices: dict[str, Decimal] = {}
        funding_30d_pct: dict[str, Decimal] = {}
        daily_funding_rate: dict[str, Decimal] = {}

        for sym in ALL_10_SWAPS:
            seq = [bars_by_sym[sym][d] for d in sorted_days]
            daily_bars[sym] = seq
            daily_closes[sym] = [b.close for b in seq]
            latest_prices[sym] = seq[-1].close
            coin = sym.split("-")[0]
            fmap = funding_by_coin.get(coin, {})
            daily_funding_rate[coin] = fmap.get(latest_day_ms, ZERO)
            trailing = sum((fmap.get(d, ZERO) for d in sorted_days[-30:]), ZERO)
            funding_30d_pct[coin] = round(trailing * HUNDRED, 3)

        for coin in CARRY_3_COINS:
            sp = f"{coin}-USDT"
            sw = f"{coin}-USDT-SWAP"
            sp_px = spot_by_sym.get(sp, {}).get(latest_day_ms)
            latest_prices[sp] = sp_px if (sp_px and sp_px > ZERO) else latest_prices[sw]

        return {
            "bar_index": len(sorted_days) - 1,
            "max_bar_index": len(sorted_days) - 1,
            "day_ms": latest_day_ms,
            "as_of_utc": as_of_utc,
            "day_slot": int(latest_day_ms // DAY_MS) % 7,
            "source": "okx_live_refreshed",
            "source_label": "OKX 即時公開 1Dutc 已收盤 K 線＋本機歷史歸檔",
            "daily_bars": daily_bars,
            "daily_closes": daily_closes,
            "latest_prices": latest_prices,
            "funding_30d_pct": funding_30d_pct,
            "daily_funding_rate": daily_funding_rate,
        }


def connect_okx_demo(
    *,
    path: Path | None = None,
    td_mode: str = "cross",
    contract_leverage: Decimal = D("3"),
    sender: HttpSender | None = None,
    post_only_wait_s: float = DEFAULT_POST_ONLY_WAIT_S,
    post_only_rounds: int = DEFAULT_POST_ONLY_ROUNDS,
) -> tuple[OkxDemoBroker, dict[str, Any]]:
    cred_sets, resolved_path = load_demo_credential_sets(path)
    if len(cred_sets) == 1:
        broker = OkxDemoBroker(
            cred_sets[0],
            td_mode=td_mode,
            contract_leverage=contract_leverage,
            sender=sender,
            post_only_wait_s=post_only_wait_s,
            post_only_rounds=post_only_rounds,
        )
        acct_cfg = broker.get_account_config()
        return broker, {
            "credentials_file": resolved_path.name,
            "sets_found": 1,
            "selected_set": 1,
            "account_config": acct_cfg,
            "note": f"已驗證唯一金鑰組（OKX 標籤 {acct_cfg['label'] or '未命名'}）",
        }

    usable: list[tuple[int, OkxDemoBroker, dict[str, Any]]] = []
    failures: list[str] = []
    for idx, creds in enumerate(cred_sets, 1):
        cand = OkxDemoBroker(
            creds,
            td_mode=td_mode,
            contract_leverage=contract_leverage,
            sender=sender,
            post_only_wait_s=post_only_wait_s,
            post_only_rounds=post_only_rounds,
        )
        try:
            acct_cfg = cand.get_account_config()
            usable.append((idx, cand, acct_cfg))
        except OkxDemoApiError as exc:
            failures.append(f"第 {idx} 組不可用({exc.code})")
    if len(usable) != 1:
        raise DemoBrokerError(
            f"金鑰檔內共有 {len(cred_sets)} 組，OKX Demo 可用組數為 {len(usable)}（{'、'.join(failures) or '多組同時可用'}），請確認唯一可用金鑰組"
        )
    idx, broker, acct_cfg = usable[0]
    return broker, {
        "credentials_file": resolved_path.name,
        "sets_found": len(cred_sets),
        "selected_set": idx,
        "account_config": acct_cfg,
        "note": f"共 {len(cred_sets)} 組金鑰，自動選定第 {idx} 組（標籤 {acct_cfg['label'] or '未命名'}；{'、'.join(failures)}）",
    }


class DemoExecutionStore:
    """Isolated SQLite WAL audit ledger for OKX Demo executions, Taipei daily risk state & funding bills."""

    def __init__(self, work_dir: Path):
        self.work_dir = work_dir
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.work_dir / "lite_demo.sqlite3"
        self._init_db()

    @contextmanager
    def _connect(self):
        # 2026-12-07 Phase B: shared by the web process and the standalone scheduler process. WAL lets
        # readers see the last commit while a writer is busy; every method is one short transaction (no
        # network I/O inside), and busy_timeout bounds a writer-vs-writer wait.
        conn = sqlite3.connect(str(self.db_path), timeout=SQLITE_BUSY_TIMEOUT_MS / 1000)
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout = {SQLITE_BUSY_TIMEOUT_MS}")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS demo_kv (
                    k TEXT PRIMARY KEY,
                    v TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS demo_orders (
                    cl_ord_id TEXT PRIMARY KEY,
                    ts_utc TEXT NOT NULL,
                    inst_id TEXT NOT NULL,
                    side TEXT NOT NULL,
                    order_type TEXT NOT NULL,
                    requested_qty TEXT NOT NULL,
                    filled_qty TEXT NOT NULL,
                    avg_px TEXT NOT NULL,
                    fee_usdt TEXT NOT NULL,
                    state TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    tag TEXT NOT NULL,
                    ref_px TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS demo_funding_bills (
                    bill_id TEXT PRIMARY KEY,
                    ts_ms INTEGER NOT NULL,
                    inst_id TEXT NOT NULL,
                    ccy TEXT NOT NULL,
                    pnl TEXT NOT NULL,
                    bal_chg TEXT NOT NULL,
                    fee TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS demo_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts_utc TEXT NOT NULL,
                    level TEXT NOT NULL,
                    title TEXT NOT NULL,
                    detail_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS demo_external_adjustments (
                    bill_id TEXT PRIMARY KEY,
                    ts_ms INTEGER NOT NULL,
                    bill_type TEXT NOT NULL,
                    sub_type TEXT NOT NULL,
                    inst_id TEXT NOT NULL,
                    side TEXT NOT NULL,
                    base_qty TEXT NOT NULL,
                    px TEXT NOT NULL,
                    status TEXT NOT NULL,
                    shares_applied INTEGER NOT NULL DEFAULT 0,
                    recorded_at TEXT NOT NULL,
                    raw_json TEXT NOT NULL
                );
                """
            )
            # 2026-12-07 Phase A (P1-1): idempotent upgrade of ledgers created before ref_px existed.
            cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(demo_orders)").fetchall()}
            if "ref_px" not in cols:
                conn.execute("ALTER TABLE demo_orders ADD COLUMN ref_px TEXT NOT NULL DEFAULT ''")

    def kv_get(self, key: str, default: Any = None) -> Any:
        with self._connect() as conn:
            row = conn.execute("SELECT v FROM demo_kv WHERE k = ?", (key,)).fetchone()
            return json.loads(row["v"]) if row is not None else default

    def kv_set(self, key: str, value: Any) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO demo_kv (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
                (key, json.dumps(value, ensure_ascii=False)),
            )

    def kv_set_many(self, values: dict[str, Any]) -> None:
        """2026-12-07 Phase B: several kv writes in ONE transaction (readers see all or none of them)."""
        with self._connect() as conn:
            for key, value in values.items():
                conn.execute(
                    "INSERT INTO demo_kv (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
                    (key, json.dumps(value, ensure_ascii=False)),
                )

    # --- 2026-12-08 R1 B1: monotonic account-state revision ------------------------------------------
    # Bumped in the same transaction as every write that changes what this engine holds (order intent,
    # order result, ADL adjustment) and by every account write-back. ``refresh_account`` reads it before its
    # lock-free GETs and writes only when it is unchanged, so an older snapshot can never overwrite the view
    # (and the risk state) committed by a rebalance / flatten that ran in between.
    @staticmethod
    def _bump_rev(conn: sqlite3.Connection) -> None:
        conn.execute(
            "INSERT INTO demo_kv (k, v) VALUES (?, '1') ON CONFLICT(k) DO UPDATE SET"
            " v = CAST(CAST(demo_kv.v AS INTEGER) + 1 AS TEXT)",
            (ACCOUNT_REV_KV,),
        )

    def account_rev(self) -> int:
        try:
            return int(self.kv_get(ACCOUNT_REV_KV, 0) or 0)
        except (TypeError, ValueError):
            return 0

    def bump_account_rev(self) -> int:
        with self._connect() as conn:
            self._bump_rev(conn)
            row = conn.execute("SELECT v FROM demo_kv WHERE k = ?", (ACCOUNT_REV_KV,)).fetchone()
            return int(json.loads(row["v"]))

    def kv_set_if_rev(self, values: dict[str, Any], expected_rev: int) -> bool:
        """Write ``values`` and bump the revision in ONE transaction, only if the revision is still
        ``expected_rev`` (compare-and-set; False = a newer write landed first, nothing written)."""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT v FROM demo_kv WHERE k = ?", (ACCOUNT_REV_KV,)).fetchone()
            cur = int(json.loads(row["v"])) if row is not None else 0
            if cur != int(expected_rev):
                return False
            for key, value in values.items():
                conn.execute(
                    "INSERT INTO demo_kv (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
                    (key, json.dumps(value, ensure_ascii=False)),
                )
            self._bump_rev(conn)
            return True

    def kv_set_marking_adjustments(self, key: str, value: Any, bill_ids: list[str]) -> None:
        """Write a kv value and mark ADL adjustments as applied to strategy shares in ONE transaction."""
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO demo_kv (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
                (key, json.dumps(value, ensure_ascii=False)),
            )
            for bid in bill_ids:
                conn.execute("UPDATE demo_external_adjustments SET shares_applied = 1 WHERE bill_id = ?", (bid,))

    # --- 2026-12-07 Phase A (P1-3): exchange-side position changes (ADL) reconciled into the ledger
    def known_adjustment_bill_ids(self) -> set[str]:
        with self._connect() as conn:
            return {str(r["bill_id"]) for r in conn.execute("SELECT bill_id FROM demo_external_adjustments").fetchall()}

    def record_external_adjustments(self, rows: list[dict[str, Any]]) -> int:
        """Insert verified adjustment bills keyed by OKX billId (idempotent: a known billId is never re-applied)."""
        ts = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        inserted = 0
        with self._connect() as conn:
            for r in rows:
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO demo_external_adjustments
                      (bill_id, ts_ms, bill_type, sub_type, inst_id, side, base_qty, px, status, shares_applied,
                       recorded_at, raw_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        r["bill_id"],
                        int(r.get("ts_ms") or 0),
                        str(r.get("bill_type", "")),
                        str(r.get("sub_type", "")),
                        r["inst_id"],
                        r["side"],
                        str(r["base_qty"]),
                        str(r.get("px", "0")),
                        r["status"],
                        0 if r["status"] == "applied" else 1,
                        ts,
                        json.dumps(r.get("raw") or {}, ensure_ascii=False),
                    ),
                )
                inserted += max(0, cur.rowcount)
            if inserted:
                self._bump_rev(conn)
        return inserted

    def get_external_adjustments(self, *, pending_shares_only: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM demo_external_adjustments"
        if pending_shares_only:
            sql += " WHERE status = 'applied' AND shares_applied = 0"
        sql += " ORDER BY ts_ms, bill_id"
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(sql).fetchall()]

    def get_or_update_risk_state(
        self,
        current_equity_usdt: Decimal,
        *,
        disaster_daily_loss_pct: Decimal,
        now_utc: datetime | None = None,
        hard_daily_loss_pct: Decimal | None = None,
    ) -> dict[str, Any]:
        """P1-1 FIX: Persist Taipei-day (UTC+8) baseline equity & disaster_latched across runs.

        2026-12-07 Phase A (P0-2): also called by the 5-minute monitor, so the first observation after
        Taipei 00:00 fixes the day baseline (never the 08:05 run). With ``hard_daily_loss_pct`` a breach of
        the hard line persists ``hard_latched`` (and the soft latch); neither is ever reset by a new day.
        """
        with localcontext(ACCOUNTING_CTX):
            today_tp = _taipei_today(now_utc)
            saved_day = self.kv_get("taipei_day")
            latched = bool(self.kv_get("disaster_latched", False))
            hard_latched = bool(self.kv_get("hard_latched", False))
            baseline_raw = self.kv_get("day_baseline_equity")

            if saved_day != today_tp or baseline_raw is None:
                baseline = current_equity_usdt
                self.kv_set("taipei_day", today_tp)
                self.kv_set("day_baseline_equity", str(round(baseline, 6)))
            else:
                baseline = D(str(baseline_raw))

            dd_pct = ((baseline - current_equity_usdt) / baseline * HUNDRED) if baseline > ZERO else ZERO
            newly_latched = False
            if dd_pct >= disaster_daily_loss_pct and not latched:
                latched = True
                newly_latched = True
                self.kv_set("disaster_latched", True)
                self.log_event(
                    "error",
                    f"OKX Demo 觸發極端日損防線（-{round(dd_pct, 2)}% >= -{disaster_daily_loss_pct}%），已落盤鎖定暫停新增部位（合法減倉照常）",
                    {"taipei_day": today_tp, "baseline": str(round(baseline, 2)), "equity": str(round(current_equity_usdt, 2))},
                )
            newly_hard = False
            if hard_daily_loss_pct is not None and dd_pct >= hard_daily_loss_pct and not hard_latched:
                hard_latched = True
                newly_hard = True
                latched = True
                self.kv_set("hard_latched", True)
                self.kv_set("disaster_latched", True)
                self.log_event(
                    "error",
                    f"OKX Demo 觸發硬日損全平線（-{round(dd_pct, 2)}% >= -{hard_daily_loss_pct}%），"
                    "已鎖定：只減倉全平本引擎部位並拉起共用總開關，跨日不自動解除",
                    {"taipei_day": today_tp, "baseline": str(round(baseline, 2)), "equity": str(round(current_equity_usdt, 2))},
                )
            return {
                "taipei_day": today_tp,
                "day_baseline_equity": baseline,
                "dd_pct": dd_pct,
                "disaster_latched": latched,
                "newly_latched": newly_latched,
                "hard_latched": hard_latched,
                "newly_hard_latched": newly_hard,
            }

    def peek_risk_state(
        self,
        current_equity_usdt: Decimal | None,
        *,
        disaster_daily_loss_pct: Decimal,
        now_utc: datetime | None = None,
        hard_daily_loss_pct: Decimal | None = None,
    ) -> dict[str, Any]:
        """Read-only snapshot of Taipei-day baseline & disaster_latched without mutating SQLite.

        2026-12-08 R2-B2: with ``hard_daily_loss_pct`` (dry runs) it is the pure projection of
        ``get_or_update_risk_state``: the same keys (``hard_latched``, ``newly_latched``, ``newly_hard_latched``)
        computed the same way, but nothing is persisted and no event is logged."""
        with localcontext(ACCOUNTING_CTX):
            today_tp = _taipei_today(now_utc)
            saved_day = self.kv_get("taipei_day")
            latched = bool(self.kv_get("disaster_latched", False))
            hard_saved = bool(self.kv_get("hard_latched", False))
            baseline_raw = self.kv_get("day_baseline_equity")
            has_baseline = saved_day == today_tp and baseline_raw is not None
            if current_equity_usdt is None:
                return {
                    "taipei_day": today_tp,
                    "day_baseline_equity": D(str(baseline_raw)) if has_baseline else ZERO,
                    "baseline_known": has_baseline,
                    "dd_pct": None,
                    "disaster_latched": latched,
                    "hard_latched": hard_saved,
                }
            if not has_baseline:
                baseline = current_equity_usdt
            else:
                baseline = D(str(baseline_raw))
            dd_pct = ((baseline - current_equity_usdt) / baseline * HUNDRED) if baseline > ZERO else ZERO
            out = {
                "taipei_day": today_tp,
                "day_baseline_equity": baseline,
                # False when today's baseline was never persisted: the value above is then just the
                # current equity, so callers must not present it as a real day baseline.
                "baseline_known": has_baseline,
                "dd_pct": dd_pct,
                "disaster_latched": latched or (dd_pct >= disaster_daily_loss_pct),
                "hard_latched": hard_saved,
            }
            if hard_daily_loss_pct is not None:
                newly_hard = (not hard_saved) and dd_pct >= hard_daily_loss_pct
                out["newly_latched"] = (not latched) and dd_pct >= disaster_daily_loss_pct
                out["newly_hard_latched"] = newly_hard
                out["hard_latched"] = hard_saved or newly_hard
                out["disaster_latched"] = bool(out["disaster_latched"] or newly_hard)
                out["projected_only"] = True
            return out

    @staticmethod
    def _kv_read(conn: sqlite3.Connection, key: str, default: Any = None) -> Any:
        row = conn.execute("SELECT v FROM demo_kv WHERE k = ?", (key,)).fetchone()
        return json.loads(row["v"]) if row is not None else default

    @staticmethod
    def _kv_put(conn: sqlite3.Connection, key: str, value: Any) -> None:
        conn.execute(
            "INSERT INTO demo_kv (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
            (key, json.dumps(value, ensure_ascii=False)),
        )

    def clear_disaster_latch(
        self,
        current_equity_usdt: Decimal,
        *,
        disaster_daily_loss_pct: Decimal = D("20.0"),
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        """Clear disaster latch WITHOUT resetting same-day baseline; refuse if same-day loss still >= threshold.

        2026-12-08 R2-B1: the check, every write (baseline, soft / hard latch, shared-switch flags), the audit
        event and an ``account_state_rev`` bump are ONE transaction. An account snapshot read lock-free before
        this re-arm is then stale by revision: ``refresh_account`` drops it and reads again, so an older low
        equity can never roll the re-arm back, re-latch the hard line or re-engage the shared Kill-Switch."""
        with localcontext(ACCOUNTING_CTX):
            today_tp = _taipei_today(now_utc)
            ts = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                saved_day = self._kv_read(conn, "taipei_day")
                baseline_raw = self._kv_read(conn, "day_baseline_equity")
                if saved_day == today_tp and baseline_raw is not None:
                    baseline = D(str(baseline_raw))
                    dd_pct = ((baseline - current_equity_usdt) / baseline * HUNDRED) if baseline > ZERO else ZERO
                    if dd_pct >= disaster_daily_loss_pct:
                        raise DemoBrokerError(
                            f"今日日損仍達 -{round(dd_pct, 2)}%（未低於 -{disaster_daily_loss_pct}% 門檻，當日基準 {round(baseline, 2)} U），"
                            "依風控底線禁止覆蓋有效風險原因或重設同日虧損額度；請待台北時間 00:00（UTC 16:00）換日或權益回升至門檻內再解除。"
                        )
                else:
                    baseline = current_equity_usdt
                    dd_pct = ZERO
                    self._kv_put(conn, "taipei_day", today_tp)
                    self._kv_put(conn, "day_baseline_equity", str(round(baseline, 6)))

                self._kv_put(conn, "disaster_latched", False)
                # The hard latch is cleared only here, after the caller has confirmed the shared Kill-Switch is clear.
                self._kv_put(conn, "hard_latched", False)
                for key, value in (("hard_ks_engaged", False), ("hard_ks_pending", False), ("hard_ks_record_id", None)):
                    self._kv_put(conn, key, value)
                self._bump_rev(conn)
                rev = int(json.loads(conn.execute("SELECT v FROM demo_kv WHERE k = ?", (ACCOUNT_REV_KV,)).fetchone()["v"]))
                conn.execute(
                    "INSERT INTO demo_events (ts_utc, level, title, detail_json) VALUES (?, ?, ?, ?)",
                    (
                        ts,
                        "warn",
                        "操作者已手動解除 Demo 極端日損停新增鎖定（同日基準維持不變）",
                        json.dumps(
                            {
                                "taipei_day": today_tp,
                                "day_baseline_usdt": str(round(baseline, 2)),
                                "equity_usdt": str(round(current_equity_usdt, 2)),
                                "current_dd_pct": str(round(max(ZERO, dd_pct), 2)),
                                "account_rev": rev,
                            },
                            ensure_ascii=False,
                        ),
                    ),
                )
            return {
                "taipei_day": today_tp,
                "day_baseline_usdt": str(round(baseline, 2)),
                "current_dd_pct": str(round(max(ZERO, dd_pct), 2)),
                "disaster_latched": False,
                "account_rev": rev,
            }

    def register_order_intent(
        self,
        cl_ord_id: str,
        inst_id: str,
        side: str,
        order_type: str,
        requested_qty: Decimal,
        *,
        ref_px: Decimal | None = None,
    ) -> None:
        """Write-ahead order ownership intent BEFORE network transmission.

        ``ref_px`` (2026-12-07 Phase A, P1-1) is the decision-time reference price (BBO mid) used by the
        soak guard's implementation shortfall; empty when unknown.
        """
        if not cl_ord_id:
            return
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        ref_s = _fmt_dec(ref_px) if ref_px is not None and ref_px > ZERO else ""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO demo_orders
                  (cl_ord_id, ts_utc, inst_id, side, order_type, requested_qty, filled_qty, avg_px, fee_usdt, state, reason, tag,
                   ref_px)
                VALUES (?, ?, ?, ?, ?, ?, '0', '0', '0', 'SUBMITTING', 'write_ahead_intent', ?, ?)
                ON CONFLICT(cl_ord_id) DO NOTHING
                """,
                (cl_ord_id, ts, inst_id, side, order_type, str(requested_qty), CATOS_ORDER_TAG, ref_s),
            )
            self._bump_rev(conn)

    def owns_order(self, cl_ord_id: str) -> bool:
        if not cl_ord_id:
            return False
        with self._connect() as conn:
            row = conn.execute("SELECT 1 FROM demo_orders WHERE cl_ord_id = ? LIMIT 1", (cl_ord_id,)).fetchone()
            return row is not None

    def get_owned_positions_qty(self) -> dict[str, Decimal]:
        """Exact net base-asset ownership computed from this engine's own filled orders."""
        with localcontext(ACCOUNTING_CTX):
            with self._connect() as conn:
                rows = conn.execute("SELECT inst_id, side, filled_qty FROM demo_orders").fetchall()
                adj = conn.execute(
                    "SELECT inst_id, side, base_qty FROM demo_external_adjustments WHERE status = 'applied'"
                ).fetchall()
            net: dict[str, Decimal] = {}
            for r in rows:
                fq = D(str(r["filled_qty"] or "0"))
                if fq <= ZERO:
                    continue
                iid = str(r["inst_id"])
                signed = fq if str(r["side"]).lower() == "buy" else -fq
                net[iid] = net.get(iid, ZERO) + signed
            # Verified exchange-side reductions (ADL) without an order of ours.
            for r in adj:
                q = D(str(r["base_qty"] or "0"))
                if q <= ZERO:
                    continue
                iid = str(r["inst_id"])
                net[iid] = net.get(iid, ZERO) + (q if str(r["side"]).lower() == "buy" else -q)
            return {k: v for k, v in net.items() if abs(v) > D("1e-12")}

    def position_starts_ms(self, projected_orders: list[OrderResult] | None = None) -> dict[str, int]:
        """2026-12-08 R1 B5: per instrument, when the CURRENT continuous holding of this engine began (ms).

        Replays our own fills (write-ahead time, always <= the fill) and applied ADL adjustments in time
        order; the start resets whenever the net crosses or touches zero. Instruments held now only.

        ``projected_orders`` (dry runs) overlays would-be ``record_order`` updates in memory (preserving each
        existing row's original ``rowid`` and write-ahead ``ts_utc``, matching ``record_order``'s upsert) so
        dry-run ADL pre-position filtering matches a real run after recording those fills."""
        with localcontext(ACCOUNTING_CTX):
            events: list[tuple[int, int, str, Decimal]] = []
            now_ms = int(datetime.now(UTC).timestamp() * 1000)
            with self._connect() as conn:
                order_rows: dict[str, tuple[int, int, str, str, Decimal]] = {}
                max_rowid = 0
                for r in conn.execute(
                    "SELECT cl_ord_id, rowid, ts_utc, inst_id, side, filled_qty FROM demo_orders"
                ).fetchall():
                    rid = int(r["rowid"])
                    max_rowid = max(max_rowid, rid)
                    try:
                        ms = int(datetime.strptime(str(r["ts_utc"]), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp() * 1000)
                    except ValueError:
                        ms = 0
                    order_rows[str(r["cl_ord_id"])] = (
                        ms,
                        rid,
                        str(r["inst_id"]),
                        str(r["side"]),
                        D(str(r["filled_qty"] or "0")),
                    )
                if projected_orders:
                    for res in projected_orders:
                        cid = res.cl_ord_id
                        if cid in order_rows:
                            ms, rid, iid, side, prev_fq = order_rows[cid]
                            eff_fq = max(prev_fq, res.filled_qty)
                            order_rows[cid] = (ms, rid, iid or res.inst_id, side or res.side, eff_fq)
                        else:
                            max_rowid += 1
                            order_rows[cid] = (now_ms, max_rowid, res.inst_id, res.side, res.filled_qty)
                for ms, rid, iid, side, fq in order_rows.values():
                    if fq <= ZERO:
                        continue
                    events.append((ms, rid, iid, fq if side.lower() == "buy" else -fq))
                for r in conn.execute(
                    "SELECT ts_ms, inst_id, side, base_qty FROM demo_external_adjustments WHERE status = 'applied'"
                ).fetchall():
                    q = D(str(r["base_qty"] or "0"))
                    if q <= ZERO:
                        continue
                    events.append((int(r["ts_ms"] or 0), 1 << 62, str(r["inst_id"]), q if str(r["side"]).lower() == "buy" else -q))
            events.sort(key=lambda e: (e[0], e[1]))
            net: dict[str, Decimal] = {}
            start: dict[str, int] = {}
            eps = D("1e-12")
            for ms, _rid, iid, signed in events:
                before = net.get(iid, ZERO)
                after = before + signed
                net[iid] = after
                if abs(after) <= eps:
                    start.pop(iid, None)
                elif abs(before) <= eps or (before > ZERO) != (after > ZERO):
                    start[iid] = ms  # opened from flat, or flipped through zero
            return {k: v for k, v in start.items() if abs(net.get(k, ZERO)) > eps}

    def has_managed_spot_orders(self, inst_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM demo_orders WHERE inst_id = ? AND state = 'FILLED' LIMIT 1", (inst_id,)
            ).fetchone()
            return row is not None

    def get_unresolved_orders(self) -> list[dict[str, str]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT cl_ord_id, inst_id, state, reason, side, order_type, requested_qty, ts_utc FROM demo_orders"
                " WHERE state IN ('SUBMITTING', 'UNKNOWN', 'LIVE', 'PARTIAL')"
            ).fetchall()
            return [
                {
                    "cl_ord_id": str(r["cl_ord_id"]),
                    "inst_id": str(r["inst_id"]),
                    "state": str(r["state"]),
                    "reason": str(r["reason"] or ""),
                    "side": str(r["side"] or ""),
                    "order_type": str(r["order_type"] or ""),
                    "requested_qty": str(r["requested_qty"] or "0"),
                    "ts_utc": str(r["ts_utc"] or ""),
                }
                for r in rows
            ]

    def projected_fill_delta(self, results: list[OrderResult]) -> dict[str, Decimal]:
        """2026-12-08 R2-B2: owned-quantity change ``record_order`` WOULD make for ``results`` (read only).

        Mirrors ``record_order`` (a known fill never regresses) so a dry run can project resolved orders of
        ours into its ownership view without writing ``demo_orders``."""
        delta: dict[str, Decimal] = {}
        prev_by_id: dict[str, tuple[Decimal, str, str]] = {}
        with localcontext(ACCOUNTING_CTX), self._connect() as conn:
            for res in results:
                if res.cl_ord_id not in prev_by_id:
                    row = conn.execute(
                        "SELECT filled_qty, side, inst_id FROM demo_orders WHERE cl_ord_id = ?", (res.cl_ord_id,)
                    ).fetchone()
                    prev_by_id[res.cl_ord_id] = (
                        (D(str(row["filled_qty"] or "0")), str(row["side"] or ""), str(row["inst_id"] or ""))
                        if row is not None
                        else (ZERO, "", "")
                    )
                prev, side, iid = prev_by_id[res.cl_ord_id]
                eff = max(prev, res.filled_qty)
                inc = eff - prev
                side = (side or res.side or "").lower()
                iid = iid or res.inst_id
                prev_by_id[res.cl_ord_id] = (eff, side, iid)
                if inc <= ZERO or side not in ("buy", "sell") or not iid:
                    continue
                delta[iid] = delta.get(iid, ZERO) + (inc if side == "buy" else -inc)
        return {k: v for k, v in delta.items() if v != ZERO}

    def count_new_funding_bills(self, bills: list[dict[str, Any]]) -> int:
        """R2-B2: how many of ``bills`` ``sync_funding_bills`` would insert (read only, for dry runs)."""
        ids = [str(b["bill_id"]) for b in bills if b.get("bill_id")]
        if not ids:
            return 0
        with self._connect() as conn:
            known = {
                str(r["bill_id"])
                for r in conn.execute("SELECT bill_id FROM demo_funding_bills").fetchall()
            }
        return len(set(ids) - known)

    def get_orders_since(self, ts_utc: str, limit: int = 2000) -> list[dict[str, Any]]:
        """2026-12-08 Obs-R2-1: every order row written at or after ``ts_utc`` (``%Y-%m-%dT%H:%M:%SZ``), newest
        first, capped at ``limit`` so one Taipei day of segmented BBO chases is never cut at a display window."""
        with self._connect() as conn:
            return [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM demo_orders WHERE ts_utc >= ? ORDER BY ts_utc DESC LIMIT ?",
                    (ts_utc, int(limit)),
                ).fetchall()
            ]

    def record_order(self, order: OrderResult) -> None:
        """Idempotently record order result while NEVER regressing known filled_qty down on ambiguous UNKNOWN updates."""
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with localcontext(ACCOUNTING_CTX), self._connect() as conn:
            existing = conn.execute(
                "SELECT filled_qty, avg_px, fee_usdt, state FROM demo_orders WHERE cl_ord_id = ?",
                (order.cl_ord_id,),
            ).fetchone()
            eff_filled = order.filled_qty
            eff_avg_px = order.avg_fill_px
            eff_fee = order.fee_usdt
            if existing is not None:
                prev_filled = D(str(existing["filled_qty"] or "0"))
                if prev_filled > eff_filled:
                    eff_filled = prev_filled
                    if eff_avg_px <= ZERO:
                        eff_avg_px = D(str(existing["avg_px"] or "0"))
                    if eff_fee <= ZERO:
                        eff_fee = D(str(existing["fee_usdt"] or "0"))
            conn.execute(
                """
                INSERT INTO demo_orders
                  (cl_ord_id, ts_utc, inst_id, side, order_type, requested_qty, filled_qty, avg_px, fee_usdt, state, reason, tag)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(cl_ord_id) DO UPDATE SET
                  filled_qty=excluded.filled_qty, avg_px=excluded.avg_px, fee_usdt=excluded.fee_usdt,
                  state=excluded.state, reason=excluded.reason
                """,
                (
                    order.cl_ord_id,
                    ts,
                    order.inst_id,
                    order.side,
                    order.order_type,
                    str(order.requested_qty),
                    str(eff_filled),
                    str(eff_avg_px),
                    str(eff_fee),
                    order.state,
                    order.reason,
                    order.tag,
                ),
            )
            self._bump_rev(conn)

    def sync_funding_bills(self, bills: list[dict[str, Any]]) -> int:
        inserted = 0
        with self._connect() as conn:
            for b in bills:
                if not b.get("bill_id"):
                    continue
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO demo_funding_bills
                      (bill_id, ts_ms, inst_id, ccy, pnl, bal_chg, fee)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        b["bill_id"],
                        int(b["ts_ms"]),
                        b["inst_id"],
                        b["ccy"],
                        b["pnl"],
                        b["bal_chg"],
                        b["fee"],
                    ),
                )
                if cur.rowcount > 0:
                    inserted += 1
        return inserted

    def log_event(self, level: str, title: str, detail: dict[str, Any] | None = None) -> None:
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO demo_events (ts_utc, level, title, detail_json) VALUES (?, ?, ?, ?)",
                (ts, level, title, json.dumps(detail or {}, ensure_ascii=False)),
            )

    def get_history(self, limit: int = 30) -> dict[str, Any]:
        with self._connect() as conn:
            orders = [
                dict(r)
                for r in conn.execute("SELECT * FROM demo_orders ORDER BY ts_utc DESC LIMIT ?", (limit,)).fetchall()
            ]
            bills = [
                dict(r)
                for r in conn.execute("SELECT * FROM demo_funding_bills ORDER BY ts_ms DESC LIMIT ?", (limit,)).fetchall()
            ]
            # P2-3 FIX: Exact full-table sum across ALL reconciled bills, not just LIMIT N!
            all_pnls = conn.execute("SELECT pnl FROM demo_funding_bills").fetchall()
            total_funding = sum((D(r["pnl"]) for r in all_pnls), ZERO)
            total_bills_count = len(all_pnls)
            # Exact full-table fee sum over every recorded order (display only, not a risk input).
            all_fees = conn.execute("SELECT fee_usdt FROM demo_orders").fetchall()
            total_fees = sum((D(r["fee_usdt"]) for r in all_fees if r["fee_usdt"] not in (None, "")), ZERO)
            events = [
                {
                    "id": r["id"],
                    "ts_utc": r["ts_utc"],
                    "level": r["level"],
                    "title": r["title"],
                    "detail": json.loads(r["detail_json"]),
                }
                for r in conn.execute("SELECT * FROM demo_events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            ]
            adjustments = [
                dict(r)
                for r in conn.execute(
                    "SELECT bill_id, ts_ms, bill_type, sub_type, inst_id, side, base_qty, px, status, shares_applied,"
                    " recorded_at FROM demo_external_adjustments ORDER BY ts_ms DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            ]
            return {
                "orders": orders,
                "external_adjustments": adjustments,
                "funding_bills": bills,
                "total_funding_bills_count": total_bills_count,
                "total_funding_reconciled_usdt": str(round(total_funding, 6)),
                "total_fees_usdt": str(round(total_fees, 6)),
                "total_orders_count": len(all_fees),
                "events": events,
            }


def audit_demo_ownership(
    *,
    snap: AccountSnapshot,
    pending_orders: list[dict[str, Any]],
    algo_orders: list[dict[str, Any]],
    specs: dict[str, InstrumentSpec],
    store: DemoExecutionStore | None,
    owned_extra: dict[str, Decimal] | None = None,
) -> dict[str, Any]:
    """Strictly verify every open order, algo order, SWAP position & carry SPOT balance belongs to this engine.

    ``owned_extra`` (2026-12-07 Phase A, P1-3) adds verified-but-not-yet-recorded ADL reductions so a
    read-only preflight shows the same verdict a real run will reach after recording them.
    """
    with localcontext(ACCOUNTING_CTX):
        owned = dict(store.get_owned_positions_qty()) if store is not None else {}
        for k, v in (owned_extra or {}).items():
            owned[k] = owned.get(k, ZERO) + v
        blockers: list[str] = []
        swap_gap_blockers: list[str] = []
        foreign_orders: list[str] = []
        foreign_algos: list[str] = []
        foreign_swaps: list[str] = []
        foreign_spots: list[str] = []

        for p in pending_orders:
            cid = str(p.get("clOrdId", ""))
            iid = str(p.get("instId", ""))
            oid = str(p.get("ordId", ""))
            if store is None or not store.owns_order(cid):
                foreign_orders.append(f"{iid}:{cid or oid or 'unknown'}")
        if foreign_orders:
            blockers.append(
                f"偵測到帳戶內有非本組合引擎建立之未成交掛單（{', '.join(foreign_orders)}）；依 INVARIANTS 禁止接管或處置外部掛單。"
            )

        for a in algo_orders:
            iid = str(a.get("instId", ""))
            aid = str(a.get("algoId", ""))
            foreign_algos.append(f"{iid}:{aid or 'algo'}")
        if foreign_algos:
            blockers.append(
                f"偵測到帳戶內有未結條件委託／停損單（{', '.join(foreign_algos)}）；請確認沒有其他單幣 Bot 共用同一帳戶。"
            )

        swap_syms = sorted(
            {k for k in snap.positions_qty if k.endswith("-SWAP")}
            | {k for k in owned if k.endswith("-SWAP")}
        )
        for iid in swap_syms:
            act_q = snap.positions_qty.get(iid, ZERO)
            own_q = owned.get(iid, ZERO)
            spec = specs.get(iid)
            tol = (spec.lot_sz * spec.ct_val * D("0.01")) if spec is not None else D("1e-8")
            if abs(act_q - own_q) > tol:
                foreign_swaps.append(iid)
                msg = (
                    f"偵測到非本組合引擎歸屬或張數不符之永續部位 {iid}（帳戶實倉 {_fmt_dec(act_q)} vs 本引擎歸屬帳 {_fmt_dec(own_q)}）；"
                    "依 INVARIANTS 禁止自動歸因、接管或平掉外部倉位（請使用獨立模擬盤子帳戶或先停妥單幣 Bot）。"
                )
                blockers.append(msg)
                swap_gap_blockers.append(msg)

        for coin in CARRY_3_COINS:
            sp_id = f"{coin}-USDT"
            act_sp = snap.positions_qty.get(sp_id, ZERO)
            own_sp = max(ZERO, owned.get(sp_id, ZERO))
            spec = specs.get(sp_id)
            min_step = spec.min_sz if spec is not None else D("0.0001")
            if own_sp == ZERO and act_sp > ZERO:
                foreign_spots.append(sp_id)
                blockers.append(
                    f"偵測到帳戶內已有非本組合引擎買入之現貨餘額 {sp_id}（實倉 {_fmt_dec(act_sp)} vs 歸屬帳 0）；"
                    "依 INVARIANTS 禁止接管或賣出外部現貨。"
                )
            elif own_sp > ZERO and (
                act_sp > own_sp + max(min_step, own_sp * D("0.005"))
                or act_sp < own_sp * D("0.98") - min_step
            ):
                foreign_spots.append(sp_id)
                blockers.append(
                    f"偵測到現貨部位 {sp_id} 實倉與本引擎歸屬帳不符（實倉 {_fmt_dec(act_sp)} vs 歸屬帳 {_fmt_dec(own_sp)}），已阻斷自動調倉。"
                )

        return {
            "owned_positions": {k: _fmt_dec(v) for k, v in sorted(owned.items())},
            "foreign_orders": foreign_orders,
            "foreign_algos": foreign_algos,
            "foreign_swaps": foreign_swaps,
            "foreign_spots": foreign_spots,
            "blockers": blockers,
            "swap_gap_blockers": swap_gap_blockers,
        }


def sync_position_adjustments(
    broker: OkxDemoBroker,
    store: DemoExecutionStore | None,
    *,
    snap: AccountSnapshot,
    specs: dict[str, InstrumentSpec],
    record: bool,
    owned_base_extra: dict[str, Decimal] | None = None,
    position_starts_override: dict[str, int] | None = None,
) -> dict[str, Any]:
    """P1-3 (2026-12-07): reconcile OKX ADL bills (type=9) into the engine ledger, idempotently by billId.

    A new bill is accepted only when it explains the observed gap exactly: the engine holds the instrument,
    the exchange position is smaller in size on the same side (ADL only reduces), and
    ``owned + sum(new bills) == actual`` within 1% of a lot. Then each bill is recorded ``applied`` (it
    enters ``get_owned_positions_qty`` and later reduces the strategies' shares). When the ledger already
    equals the exchange (e.g. repaired by hand) the bills are recorded ``no_gap`` with no quantity effect.
    Anything else stays unexplained: nothing is recorded and the instrument keeps blocking as foreign.
    With ``record=False`` nothing is written; ``owned_extra`` previews what recording would add.

    2026-12-08 R1 B5/B11: a bill may only explain the gap of the position it can have hit. Bills older than
    the start of the current continuous holding (``position_starts_ms``) are ignored (never recorded), and
    the bill's own direction (``ADL_SUBTYPE_SIDE``) must be the one that shrinks our position; an unknown
    subType cannot be bound and explains nothing. When the bill read was truncated at its page cap and the
    oldest bill read is not older than the position start, the read cannot be proven complete for that
    instrument: nothing is applied and it stays isolated (``truncated`` entry, error event when recording).
    ``applied_rows`` lists the would-be ledger rows so a dry run can project them without writing.

    2026-12-08 R2-B2: ``owned_base_extra`` (dry runs) adds the projected fills of our unresolved orders that a
    real run would have recorded first, so the gap is measured against the same ownership a real run sees.
    """
    out: dict[str, Any] = {
        "applied": [], "no_gap": [], "unexplained": [], "owned_extra": {}, "error": None,
        "applied_rows": [], "truncated": False, "ignored_pre_position": [],
    }
    if store is None:
        return out
    try:
        bills = broker.get_position_adjustment_bills()
    except DemoBrokerError as exc:
        out["error"] = str(exc)[:300]
        return out
    truncated = bool(getattr(bills, "truncated", False))
    oldest_read = getattr(bills, "oldest_ts_ms", None)
    out["truncated"] = truncated
    known = store.known_adjustment_bill_ids()
    starts = position_starts_override if position_starts_override is not None else store.position_starts_ms()
    fresh: list[dict[str, Any]] = []
    for b in bills:
        if b["bill_id"] in known or not b["inst_id"].endswith("-SWAP"):
            continue
        start = starts.get(b["inst_id"])
        if start is not None and int(b.get("ts_ms") or 0) < start:
            out["ignored_pre_position"].append(b["bill_id"])
            continue
        fresh.append(b)
    with localcontext(ACCOUNTING_CTX):
        owned = store.get_owned_positions_qty()
        for k, v in (owned_base_extra or {}).items():
            owned[k] = owned.get(k, ZERO) + v
        if truncated:
            # Instruments with a gap whose lifetime the truncated read does not reach back to stay isolated,
            # even when no visible bill mentions them (the explaining bill may be on an unread page).
            for inst, own_q in sorted(owned.items()):
                if not inst.endswith("-SWAP"):
                    continue
                start = starts.get(inst)
                covered = oldest_read is not None and start is not None and oldest_read < start
                if covered:
                    continue
                act_q = snap.positions_qty.get(inst, ZERO)
                if act_q != own_q and not any(b["inst_id"] == inst for b in fresh):
                    out["unexplained"].append(
                        {"inst_id": inst, "bill_ids": [], "gap_base": _fmt_dec(act_q - own_q), "why": "adl_bills_truncated"}
                    )
        if not fresh:
            if record:
                for u in out["unexplained"]:
                    store.log_event(
                        "error",
                        f"OKX ADL 帳單讀取被截斷，無法證明已涵蓋 {u['inst_id']} 整段持倉，維持隔離該合約",
                        {"kind": "adl_truncated", **u},
                    )
            return out
        by_inst: dict[str, list[dict[str, Any]]] = {}
        for b in fresh:
            by_inst.setdefault(b["inst_id"], []).append(b)
        rows: list[dict[str, Any]] = []
        for inst, items in sorted(by_inst.items()):
            items.sort(key=lambda b: (b["ts_ms"], b["bill_id"]))
            spec = specs.get(inst)
            if spec is None:
                try:
                    spec = broker.get_spec(inst)
                except DemoBrokerError:
                    out["unexplained"].append({"inst_id": inst, "bill_ids": [b["bill_id"] for b in items], "why": "no_spec"})
                    continue
            ct_val = spec.ct_val if spec.inst_type == "SWAP" else ONE
            tol = spec.lot_sz * ct_val * D("0.01")
            act = snap.positions_qty.get(inst, ZERO)
            own = owned.get(inst, ZERO)
            gap = act - own
            base_each = [abs(_dec(b["sz"], ZERO)) * ct_val for b in items]
            if abs(gap) <= tol:
                for b, q in zip(items, base_each):
                    rows.append({**b, "side": "", "base_qty": _fmt_dec(q), "status": "no_gap", "raw": b})
                out["no_gap"].append({"inst_id": inst, "bill_ids": [b["bill_id"] for b in items]})
                continue
            reduces_only = own != ZERO and abs(act) < abs(own) and (act == ZERO or (act > ZERO) == (own > ZERO))
            side = "buy" if own < ZERO else "sell"
            total = sum(base_each, ZERO)
            signed_total = total if side == "buy" else -total
            start = starts.get(inst)
            covered = (not truncated) or (oldest_read is not None and start is not None and oldest_read < start)
            if not covered:
                out["unexplained"].append(
                    {
                        "inst_id": inst,
                        "bill_ids": [b["bill_id"] for b in items],
                        "gap_base": _fmt_dec(gap),
                        "bills_base": _fmt_dec(signed_total),
                        "why": "adl_bills_truncated",
                    }
                )
                continue
            bill_sides = {ADL_SUBTYPE_SIDE.get(str(b.get("sub_type") or "")) for b in items}
            if bill_sides != {side}:
                out["unexplained"].append(
                    {
                        "inst_id": inst,
                        "bill_ids": [b["bill_id"] for b in items],
                        "gap_base": _fmt_dec(gap),
                        "bills_base": _fmt_dec(signed_total),
                        "why": "adl_bill_direction_unbound",
                    }
                )
                continue
            if not reduces_only or total <= ZERO or abs(gap - signed_total) > tol:
                out["unexplained"].append(
                    {
                        "inst_id": inst,
                        "bill_ids": [b["bill_id"] for b in items],
                        "gap_base": _fmt_dec(gap),
                        "bills_base": _fmt_dec(signed_total),
                        "why": "gap_not_explained_by_adl_bills",
                    }
                )
                continue
            for b, q in zip(items, base_each):
                row = {**b, "side": side, "base_qty": _fmt_dec(q), "status": "applied", "raw": b}
                rows.append(row)
                out["applied_rows"].append({k: v for k, v in row.items() if k != "raw"})
            out["applied"].append(
                {"inst_id": inst, "side": side, "base_qty": _fmt_dec(total), "bill_ids": [b["bill_id"] for b in items]}
            )
            out["owned_extra"][inst] = signed_total
        if record and rows:
            store.record_external_adjustments(rows)
            for a in out["applied"]:
                store.log_event(
                    "error",
                    f"OKX 自動減倉（ADL）已對帳入帳：{a['inst_id']} {a['side']} {a['base_qty']}（帳單 {', '.join(a['bill_ids'])}）",
                    {"kind": "adl_reconciled", **a},
                )
            for g in out["no_gap"]:
                store.log_event(
                    "warn",
                    f"OKX ADL 帳單 {', '.join(g['bill_ids'])} 已記錄（{g['inst_id']} 歸屬帳與實倉本來就一致，不調整數量）",
                    {"kind": "adl_no_gap", **g},
                )
        if record:
            for u in out["unexplained"]:
                store.log_event(
                    "error",
                    (
                        f"OKX ADL 帳單讀取被截斷，無法證明已涵蓋 {u['inst_id']} 整段持倉，維持隔離該合約"
                        if u.get("why") == "adl_bills_truncated"
                        else f"OKX ADL 帳單無法解釋 {u['inst_id']} 的倉差，維持隔離該合約（不新開倉、不自動歸因）"
                    ),
                    {"kind": "adl_truncated" if u.get("why") == "adl_bills_truncated" else "adl_unexplained", **u},
                )
        if record:
            out["owned_extra"] = {}  # now part of store.get_owned_positions_qty()
    return out


def _is_order_not_found_error(exc: OkxDemoApiError) -> bool:
    """True when OKX answers HTTP 200 with 51603 ('Order does not exist') on GET /api/v5/trade/order."""
    return exc.http_status == 200 and ORDER_NOT_FOUND_CODE in (exc.code, exc.s_code, exc.outer_code)


def _resolve_not_found_order(
    broker: OkxDemoBroker,
    item: dict[str, str],
    *,
    min_age_s: float,
    not_found_reason: str,
    cancel_resting: bool = False,
    record: bool = True,
    canceled_out: list[OrderResult] | None = None,
) -> OrderResult | None:
    """RT-2 / P2-1: deterministically close out a SUBMITTING/UNKNOWN/LIVE order after OKX reports not-found.

    PARTIAL orders are intentionally excluded by callers so known partial fills on expired history are never
    auto-closed without operator review. Double-checks /trade/orders-pending and /trade/fills so an
    eventual-consistency lag on /trade/order can never drop a resting order or an already executed fill.
    Requires ``age_s >= min_age_s`` before declaring zero-fill cancelation (in-flight wire / fill propagation
    grace), without a 2-day upper ceiling because /trade/order itself answered HTTP 200 not-found rather than
    50013 busy.
    """
    iid = item["inst_id"]
    cid = item["cl_ord_id"]
    side = item.get("side", "")
    order_type = item.get("order_type", "")
    requested_qty = _dec(item.get("requested_qty"), ZERO)
    try:
        submitted = datetime.strptime(item.get("ts_utc", ""), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        age_s = (datetime.now(UTC) - submitted).total_seconds()
        with localcontext(ACCOUNTING_CTX):
            spec = broker.get_spec(iid)
            inst_type = "SWAP" if spec.inst_type == "SWAP" else "SPOT"
            pending = broker._request("GET", "/api/v5/trade/orders-pending", params={"instType": inst_type, "instId": iid})
            if any(str(p.get("clOrdId", "")) == cid for p in pending):
                if cancel_resting and record:
                    c_res = broker.cancel_order(inst_id=iid, cl_ord_id=cid)
                    if c_res.state in ("FILLED", "CANCELED", "REJECTED"):
                        if canceled_out is not None:
                            canceled_out.append(c_res)
                        return c_res
                return None
            if len(pending) >= FILLS_PAGE_LIMIT:
                return None
            fills = broker._request(
                "GET", "/api/v5/trade/fills", params={"instType": inst_type, "instId": iid, "limit": str(FILLS_PAGE_LIMIT)}
            )
            mine = [f for f in fills if str(f.get("clOrdId", "")) == cid]
            size = ZERO
            notional = ZERO
            fee_usdt = ZERO
            for f in mine:
                sz = _dec(f.get("fillSz"), ZERO)
                sz_base = sz * spec.ct_val if spec.inst_type == "SWAP" else sz
                px = _dec(f.get("fillPx"), ZERO)
                fee = abs(_dec(f.get("fee"), ZERO))
                fee_usdt += fee if str(f.get("feeCcy", "USDT")) == "USDT" else fee * px
                size += sz_base
                notional += sz_base * px
            avg_px = notional / size if size > ZERO else ZERO
            fill_side = str(mine[0].get("side", side)) if mine else side
            if requested_qty > ZERO and size >= requested_qty:
                return OrderResult(
                    cid, iid, fill_side, order_type, requested_qty, size, avg_px, round(fee_usdt, 6), "FILLED",
                    reason="confirmed_by_fills",
                )
            if age_s < min_age_s:
                return None
            if len(fills) >= FILLS_PAGE_LIMIT and item.get("state") in ("UNKNOWN", "LIVE"):
                return None
            return OrderResult(
                cid,
                iid,
                fill_side,
                order_type,
                requested_qty,
                size,
                avg_px,
                round(fee_usdt, 6),
                "CANCELED",
                reason="confirmed_by_fills_not_pending" if size > ZERO else not_found_reason,
            )
    except (DemoBrokerError, ValueError):
        return None


def _record_from_fills(
    broker: OkxDemoBroker,
    store: DemoExecutionStore,
    item: dict[str, str],
    *,
    record: bool = True,
    projected: list[OrderResult] | None = None,
) -> bool:
    """Resolve an UNKNOWN order from fills + pending list when the order query cannot answer; True if recorded.

    ``record=False`` (R2-B2 dry runs): the result goes to ``projected`` instead of the ledger."""
    if item.get("state") != "UNKNOWN":
        return False
    try:
        submitted = datetime.strptime(item.get("ts_utc", ""), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        age_s = (datetime.now(UTC) - submitted).total_seconds()
        res = broker.confirm_order_from_fills(
            inst_id=item["inst_id"],
            cl_ord_id=item["cl_ord_id"],
            side=item.get("side", ""),
            order_type=item.get("order_type", ""),
            requested_qty=_dec(item.get("requested_qty"), ZERO),
            age_s=age_s,
        )
    except (DemoBrokerError, ValueError):
        return False
    if res is None:
        return False
    if record:
        store.record_order(res)
    elif projected is not None:
        projected.append(res)
    return True


def reconcile_unresolved_demo_orders(
    broker: OkxDemoBroker,
    store: DemoExecutionStore | None,
    *,
    record: bool = True,
    projected: list[OrderResult] | None = None,
    cancel_resting: bool = False,
) -> list[str]:
    """Re-query any SUBMITTING/UNKNOWN/LIVE/PARTIAL own orders by clOrdId before ownership checks.

    2026-12-08 R2-B2: ``record=False`` (dry runs) runs the same OKX GETs and returns the same unresolved
    list, but writes nothing: every result a real run would record is appended to ``projected`` (project
    its fills with ``DemoExecutionStore.projected_fill_delta``).
    RT-1: ``cancel_resting=True`` (real rebalances) actively cancels any lingering LIVE/PARTIAL own order
    orphaned by an aborted earlier run and confirms its terminal state before trading."""
    if store is None:
        return []
    still_unresolved: list[str] = []

    def _rec(res: OrderResult) -> None:
        if record:
            store.record_order(res)
        elif projected is not None:
            projected.append(res)

    def _log_orphan_canceled(iid: str, cid: str, c_res: OrderResult, floor_qty: Decimal = ZERO) -> None:
        if not record:
            return
        eff_qty = max(floor_qty, c_res.filled_qty)
        with store._connect() as conn:
            row = conn.execute("SELECT filled_qty FROM demo_orders WHERE cl_ord_id = ?", (cid,)).fetchone()
            if row is not None:
                eff_qty = max(eff_qty, _dec(row["filled_qty"], ZERO))
        store.log_event(
            "warn",
            f"預檢自動撤銷殘留掛單：{iid}:{cid} -> {c_res.state}",
            {
                "kind": "orphan_order_canceled",
                "inst_id": iid,
                "cl_ord_id": cid,
                "terminal_state": c_res.state,
                "filled_qty": _fmt_dec(eff_qty),
            },
        )

    for item in store.get_unresolved_orders():
        cid = item["cl_ord_id"]
        iid = item["inst_id"]
        permission_rejected = item["state"] == "UNKNOWN" and str(item.get("reason") or "").startswith(
            f"ambiguous_submit:{PERMISSION_REJECT_CODE}:"
        )
        try:
            q_res = broker.get_order(inst_id=iid, cl_ord_id=cid)
        except OkxDemoApiError as exc:
            if permission_rejected and _is_order_not_found_error(exc):
                # OKX refused with 50124 and confirms the order does not exist (51603)
                _rec(
                    OrderResult(cid, iid, "", "", ZERO, ZERO, ZERO, ZERO, "REJECTED", reason=str(item["reason"]))
                )
                continue
            if _is_order_not_found_error(exc) and item["state"] in ("SUBMITTING", "UNKNOWN", "LIVE"):
                min_age = SUBMITTING_NOT_FOUND_MIN_AGE_S if item["state"] == "SUBMITTING" else FILLS_CONFIRM_MIN_AGE_S
                nf_reason = "intent_never_landed" if item["state"] == "SUBMITTING" else "not_pending_no_fills"
                canceled_out: list[OrderResult] = []
                resolved = _resolve_not_found_order(
                    broker,
                    item,
                    min_age_s=min_age,
                    not_found_reason=nf_reason,
                    cancel_resting=cancel_resting,
                    record=record,
                    canceled_out=canceled_out,
                )
                if resolved is not None:
                    _rec(resolved)
                    if canceled_out:
                        _log_orphan_canceled(iid, cid, resolved)
                    continue
                still_unresolved.append(f"{iid}:{cid}")
                continue
            if cancel_resting and record and item["state"] in ("LIVE", "PARTIAL"):
                c_res = broker.cancel_order(inst_id=iid, cl_ord_id=cid)
                if c_res.state in ("FILLED", "CANCELED", "REJECTED"):
                    _rec(c_res)
                    _log_orphan_canceled(iid, cid, c_res)
                    continue
            if _record_from_fills(broker, store, item, record=record, projected=projected):
                continue
            still_unresolved.append(f"{iid}:{cid}")
            continue
        except DemoBrokerError:
            if cancel_resting and record and item["state"] in ("LIVE", "PARTIAL"):
                c_res = broker.cancel_order(inst_id=iid, cl_ord_id=cid)
                if c_res.state in ("FILLED", "CANCELED", "REJECTED"):
                    _rec(c_res)
                    _log_orphan_canceled(iid, cid, c_res)
                    continue
            if _record_from_fills(broker, store, item, record=record, projected=projected):
                continue
            still_unresolved.append(f"{iid}:{cid}")
            continue
        if q_res.reason == "order_not_found":
            if permission_rejected:
                # OKX refused with 50124 (no permission for this market) and has no record of the order
                _rec(
                    OrderResult(cid, iid, q_res.side, q_res.order_type, ZERO, ZERO, ZERO, ZERO, "REJECTED", reason=str(item["reason"]))
                )
                continue
            if item["state"] in ("SUBMITTING", "UNKNOWN", "LIVE"):
                # Keep 0s min_age for empty-list SUBMITTING (FakeOkxDemoSender / R2-B2 dry-run probe contract),
                # while enforcing FILLS_CONFIRM_MIN_AGE_S for UNKNOWN and LIVE.
                min_age = 0.0 if item["state"] == "SUBMITTING" else FILLS_CONFIRM_MIN_AGE_S
                nf_reason = "intent_never_landed" if item["state"] == "SUBMITTING" else "not_pending_no_fills"
                canceled_out_nf: list[OrderResult] = []
                resolved_nf = _resolve_not_found_order(
                    broker,
                    item,
                    min_age_s=min_age,
                    not_found_reason=nf_reason,
                    cancel_resting=cancel_resting,
                    record=record,
                    canceled_out=canceled_out_nf,
                )
                if resolved_nf is not None:
                    _rec(resolved_nf)
                    if canceled_out_nf:
                        _log_orphan_canceled(iid, cid, resolved_nf)
                    continue
                still_unresolved.append(f"{iid}:{cid}({item['state']})")
                continue
            if cancel_resting and record and item["state"] == "PARTIAL":
                c_res = broker.cancel_order(inst_id=iid, cl_ord_id=cid)
                if c_res.state in ("FILLED", "CANCELED", "REJECTED"):
                    _rec(c_res)
                    _log_orphan_canceled(iid, cid, c_res)
                    continue
            still_unresolved.append(f"{iid}:{cid}({item['state']})")
            continue
        _rec(q_res)
        if q_res.state not in ("FILLED", "CANCELED", "REJECTED"):
            if cancel_resting and record and q_res.state in ("LIVE", "PARTIAL"):
                c_res = broker.cancel_order(inst_id=iid, cl_ord_id=cid)
                if c_res.state in ("FILLED", "CANCELED", "REJECTED"):
                    _rec(c_res)
                    _log_orphan_canceled(iid, cid, c_res, floor_qty=q_res.filled_qty)
                    continue
            still_unresolved.append(f"{iid}:{cid}({q_res.state})")
    return still_unresolved


def _sum_qty_maps(*maps: dict[str, Decimal]) -> dict[str, Decimal]:
    out: dict[str, Decimal] = {}
    with localcontext(ACCOUNTING_CTX):
        for m in maps:
            for k, v in m.items():
                out[k] = out.get(k, ZERO) + v
    return {k: v for k, v in out.items() if v != ZERO}


def preflight_demo_account(
    broker: OkxDemoBroker,
    config: LitePortfolioConfig,
    *,
    store: DemoExecutionStore | None = None,
    main_bot_accounts_dir: Path | None = None,
    sync_adjustments: bool = False,
    dry_run: bool = False,
    cancel_resting: bool = False,
) -> dict[str, Any]:
    """Read-mostly account preflight. ``sync_adjustments=True`` (real runs) records verified ADL bills;
    the read-only status view only previews them (``owned_extra``) and writes nothing new.

    2026-12-08 R2-B2: ``dry_run=True`` writes NOTHING (no ``demo_orders`` update, no revision bump, no ADL
    row, no event): our unresolved orders are re-queried the same way, but their would-be ledger updates
    are projected in memory (``projected_owned_delta``) and fed to the ADL gap check and the ownership
    audit, so the dry verdict equals the one a real run reaches after recording them."""
    with localcontext(ACCOUNTING_CTX):
        projected_orders: list[OrderResult] = []
        unresolved_own = reconcile_unresolved_demo_orders(
            broker,
            store,
            record=not dry_run,
            projected=projected_orders,
            cancel_resting=cancel_resting and not dry_run,
        )
        order_extra: dict[str, Decimal] = (
            store.projected_fill_delta(projected_orders) if dry_run and store is not None and projected_orders else {}
        )
        acct_cfg = broker.get_account_config()
        snap = broker.get_snapshot()
        pending = broker.get_pending_orders()
        algos = broker.get_pending_algo_orders()
        raw_pos = broker.get_raw_positions()
        specs = broker.load_instruments(list(ALL_10_SWAPS) + [f"{c}-USDT" for c in CARRY_3_COINS])
        bills = broker.get_funding_bills(limit=100, max_pages=3)
        projected_starts = (
            store.position_starts_ms(projected_orders=projected_orders)
            if dry_run and store is not None and projected_orders
            else None
        )
        adl = sync_position_adjustments(
            broker, store, snap=snap, specs=specs, record=sync_adjustments and not dry_run,
            owned_base_extra=order_extra or None,
            position_starts_override=projected_starts,
        )

        blockers: list[str] = []
        warnings: list[str] = []
        if adl.get("error"):
            warnings.append(f"讀不到 OKX ADL 帳單（{adl['error']}），本次無法自動對帳交易所端減倉。")

        # Hard isolation check against main single-coin Demo Bot account uid!
        uid_digest = str(acct_cfg.get("uid_digest", ""))
        if not uid_digest:
            blockers.append("OKX account/config 未回傳帳戶 uid，依 fail-closed 原則無法驗證子帳戶隔離，拒絕操作。")
        else:
            m_dir = resolve_main_bot_accounts_dir(main_bot_accounts_dir)
            if _main_bot_lock_held(m_dir / f"{uid_digest}.lock"):
                blockers.append(
                    "主線單幣模擬盤 Bot 正在這個 OKX Demo 帳戶上執行，兩套引擎不能同時用同一帳戶；請先在介面停止主線 Bot 再預檢。"
                )
            elif (m_dir / f"{uid_digest}.json").exists() or (m_dir / f"{uid_digest}.lock").exists():
                warnings.append(
                    "這個 OKX Demo 帳戶與主線單幣 Bot 共用（2026-12-03 測試用）。主線 Bot 目前沒在跑；組合有部位時重開主線 Bot，它會把組合部位視為陌生部位而禁止加倉。"
                )

        if unresolved_own:
            blockers.append(
                f"本組合引擎尚有未確認終態之委託（{', '.join(unresolved_own)}），為防重複下單已暫停新增調倉；請稍後重試預檢自動補查或於 OKX 確認。"
            )

        if acct_cfg["acctLv"] != "2":
            blockers.append(f"OKX 帳戶模式為 acctLv={acct_cfg['acctLv']}，CatOS-Lite 需要 acctLv=2（單幣種保證金模式）。")
        if acct_cfg["posMode"] != "net_mode":
            blockers.append(f"OKX 持倉模式為 {acct_cfg['posMode']}，須為單向持倉 net_mode。")
        if "withdraw" in acct_cfg["perm"].lower():
            blockers.append("偵測到金鑰含提幣權限（withdraw），依資安底線拒絕使用，請移除提幣權限。")
        if "trade" not in acct_cfg["perm"].lower():
            blockers.append(f"金鑰權限為 {acct_cfg['perm'] or '空'}，缺少交易權限 trade。")
        if snap.equity_usdt < D("100"):
            blockers.append(f"OKX Demo 帳戶總權益僅 {round(snap.equity_usdt, 2)} U（低於 100 U 最低運行門檻）。")

        for rp in raw_pos:
            if _dec(rp.get("pos"), ZERO) == ZERO:
                continue
            rp_iid = str(rp.get("instId", ""))
            rp_mgn = str(rp.get("mgnMode", "cross")).lower()
            rp_side = str(rp.get("posSide", "net")).lower()
            if config.td_mode == "cross" and rp_mgn not in ("cross", ""):
                blockers.append(f"偵測到非全倉模式部位 {rp_iid}（mgnMode={rp_mgn}），禁止在混有逐倉部位之帳戶調倉。")
            if rp_side not in ("net", ""):
                blockers.append(f"偵測到雙向持倉部位 {rp_iid}（posSide={rp_side}），本引擎僅支援單向 net_mode。")

        ownership = audit_demo_ownership(
            snap=snap,
            pending_orders=pending,
            algo_orders=algos,
            specs=specs,
            store=store,
            owned_extra=_sum_qty_maps(order_extra, adl.get("owned_extra") or {}) or None,
        )
        blockers.extend(ownership["blockers"])
        foreign_spots = ownership["foreign_spots"]
        foreign_swaps = ownership["foreign_swaps"]

        risk_preview = (
            store.peek_risk_state(snap.equity_usdt, disaster_daily_loss_pct=config.disaster_daily_loss_pct)
            if store is not None
            else {
                "taipei_day": _taipei_today(),
                "day_baseline_equity": snap.equity_usdt,
                "dd_pct": ZERO,
                "disaster_latched": False,
            }
        )

        feasibility: list[dict[str, Any]] = []
        carry_per_coin = (snap.equity_usdt * (config.carry_spot_pct / HUNDRED)) / D(max(1, len(config.carry_coins)))
        for coin in config.carry_coins:
            sp_id = f"{coin}-USDT"
            sw_id = f"{coin}-USDT-SWAP"
            if sp_id in specs and sw_id in specs and sp_id in snap.mark_prices and sw_id in snap.mark_prices:
                q_sp, q_sw, ok_pair, reason = align_carry_pair_orders(
                    specs[sp_id],
                    specs[sw_id],
                    target_notional_usdt=carry_per_coin,
                    spot_px=snap.mark_prices[sp_id],
                    swap_px=snap.mark_prices[sw_id],
                )
                feasibility.append(
                    {
                        "pair": f"{coin} 現貨+永續套利",
                        "target_usdt": str(round(carry_per_coin, 2)),
                        "spot_qty": _fmt_dec(q_sp.okx_sz),
                        "swap_contracts": _fmt_dec(q_sw.okx_sz),
                        "actual_notional_usdt": str(q_sw.notional_usdt),
                        "feasible": ok_pair,
                        "note": "可雙腿成對下單" if ok_pair else reason,
                    }
                )
                if not ok_pair:
                    warnings.append(f"{coin} 套利以目前權益 {round(snap.equity_usdt, 2)} U 無法滿足雙腿最小張數：{reason}")

        open_positions = [
            {
                "inst_id": iid,
                "base_qty": _fmt_dec(qty),
                "mark_px": str(round(snap.mark_prices.get(iid, ZERO), 4)),
                "notional_usdt": str(round(qty * snap.mark_prices.get(iid, ZERO), 2)),
            }
            for iid, qty in sorted(snap.positions_qty.items())
            if qty != ZERO
        ]

        gap_only = bool(ownership["foreign_swaps"]) and all(b in ownership["swap_gap_blockers"] for b in blockers)
        return {
            "ready_to_trade": len(blockers) == 0,
            "blockers": blockers,
            "warnings": warnings,
            # P1-3: True when the only blockers are unexplained SWAP position gaps -> a real run isolates
            # those instruments and runs reduce-only on the rest instead of freezing the whole book.
            "isolatable_position_gap": gap_only,
            "position_adjustments": {k: v for k, v in adl.items() if k != "owned_extra"},
            # R2-B2: dry runs only: fills of our unresolved orders a real run would record first (not written).
            "projected_owned_delta": {k: _fmt_dec(v) for k, v in order_extra.items()},
            "foreign_spots": foreign_spots,
            "foreign_swaps": foreign_swaps,
            "foreign_orders": ownership["foreign_orders"],
            "foreign_algos": ownership["foreign_algos"],
            "owned_positions": ownership["owned_positions"],
            "disaster_latched": bool(risk_preview["disaster_latched"]),
            "taipei_day": risk_preview["taipei_day"],
            "day_baseline_equity_usdt": str(round(risk_preview["day_baseline_equity"], 2)),
            "account_config": acct_cfg,
            "equity_usdt": str(round(snap.equity_usdt, 2)),
            "usdt_avail": str(round(snap.cash_usdt, 2)),
            "open_positions_count": len(open_positions),
            "open_positions": open_positions,
            "pending_orders_count": len(pending),
            "pending_algo_orders_count": len(algos),
            "raw_swap_positions_count": sum(1 for r in raw_pos if _dec(r.get("pos"), ZERO) != ZERO),
            "carry_feasibility": feasibility,
            "recent_funding_bills": bills[:30],
            "all_fetched_funding_bills": bills,
            "checked_at_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }


def run_demo_min_roundtrip_test(
    broker: OkxDemoBroker,
    store: DemoExecutionStore,
    *,
    inst_id: str = "DOGE-USDT-SWAP",
    kill_switch_path: Path | None = None,
    main_bot_accounts_dir: Path | None = None,
) -> dict[str, Any]:
    assert_mode_authorized(broker.mode)
    if is_kill_switch_engaged(kill_switch_path):
        raise DemoBrokerError("偵測到外部共用總開關已觸發，拒絕執行 Demo 實機測試單。")

    broker.bind_store(store)
    pf = preflight_demo_account(
        broker, LitePortfolioConfig(), store=store, main_bot_accounts_dir=main_bot_accounts_dir,
        # R2-B3: the connectivity test never records ADL (it cannot split the strategies' shares); the
        # ADL stays a previewed ``owned_extra`` here and is recorded + split by the next real rebalance.
        sync_adjustments=False,
    )
    if not pf["ready_to_trade"]:
        raise DemoBrokerError("OKX Demo 帳戶預檢未過，拒絕送出測試單：" + "；".join(pf["blockers"]))

    spec = broker.get_spec(inst_id)
    bbo = broker.get_bbo(inst_id)
    min_base_qty = spec.min_sz * spec.ct_val if spec.inst_type == "SWAP" else spec.min_sz
    run_key = _next_run_key("rt")

    cl_open = make_cl_ord_id("dmo", inst_id, run_key, "open")
    open_res = broker.place_market(inst_id=inst_id, side="buy", qty=min_base_qty, cl_ord_id=cl_open, reduce_only=False)
    store.record_order(open_res)
    if open_res.state != "FILLED" or open_res.filled_qty <= ZERO:
        store.log_event("error", f"Demo 最小實機開倉失敗（{inst_id}）", {"state": open_res.state, "reason": open_res.reason})
        raise DemoBrokerError(f"Demo 最小開倉未完全成交：{open_res.state} ({open_res.reason})")

    snap_mid = broker.get_snapshot()
    mid_pos = snap_mid.positions_qty.get(inst_id, ZERO)

    cl_close = make_cl_ord_id("dmc", inst_id, run_key, "close")
    close_res = broker.place_market(
        inst_id=inst_id,
        side="sell",
        qty=open_res.filled_qty,
        cl_ord_id=cl_close,
        reduce_only=(spec.inst_type == "SWAP"),
    )
    store.record_order(close_res)
    snap_after = broker.get_snapshot()
    after_pos = snap_after.positions_qty.get(inst_id, ZERO)

    ok = close_res.state == "FILLED" and after_pos == ZERO
    store.log_event(
        "info" if ok else "error",
        f"OKX Demo 最小單開平實機驗證（{inst_id}：開 {open_res.filled_qty} → 平 {close_res.filled_qty} → 餘倉 {after_pos}）",
        {
            "open_cl_ord_id": open_res.cl_ord_id,
            "close_cl_ord_id": close_res.cl_ord_id,
            "open_px": str(open_res.avg_fill_px),
            "close_px": str(close_res.avg_fill_px),
            "mid_pos": str(mid_pos),
            "after_pos": str(after_pos),
        },
    )
    return {
        "ok": ok,
        "inst_id": inst_id,
        "bbo_mid": str(bbo.mid),
        "open_order": {
            "cl_ord_id": open_res.cl_ord_id,
            "filled_qty": str(open_res.filled_qty),
            "avg_px": str(open_res.avg_fill_px),
            "fee_usdt": str(open_res.fee_usdt),
            "state": open_res.state,
            "tag": open_res.tag,
        },
        "close_order": {
            "cl_ord_id": close_res.cl_ord_id,
            "filled_qty": str(close_res.filled_qty),
            "avg_px": str(close_res.avg_fill_px),
            "fee_usdt": str(close_res.fee_usdt),
            "state": close_res.state,
            "tag": close_res.tag,
        },
        "mid_position_base": str(mid_pos),
        "final_position_base": str(after_pos),
        "final_equity_usdt": str(round(snap_after.equity_usdt, 2)),
    }


def _find_proportional_stress_scale(
    config: LitePortfolioConfig,
    market_snap: dict[str, Any],
    *,
    total_equity_usdt: Decimal,
    raw_virtual: dict[str, dict[str, Decimal]],
) -> tuple[Decimal | None, Any]:
    """P1-3 anti-idle-capital fix: binary-search max scale in [0.10, 0.98] passing stress & IM."""
    with localcontext(ACCOUNTING_CTX):
        if config.validate():
            return None, None
        lo = D("0.10")
        hi = D("0.98")
        best_scale: Decimal | None = None
        best_ev = None
        for _ in range(8):
            mid = round((lo + hi) / TWO, 4)
            scaled = {
                sid: {inst: round(val * mid, 2) for inst, val in m.items()}
                for sid, m in raw_virtual.items()
            }
            ev_try = evaluate_config_and_stress(
                config,
                market_snap,
                total_equity_usdt=total_equity_usdt,
                forced_virtual_targets=scaled,
            )
            if ev_try.approved:
                best_scale = mid
                best_ev = ev_try
                lo = mid
            else:
                hi = mid
        return best_scale, best_ev


def engine_visible_positions(owned: dict[str, Decimal], actual: dict[str, Decimal]) -> dict[str, Decimal]:
    """2026-12-08 R2-B4: this engine's own positions as the exchange shows them.

    Per instrument the owned size, capped by the same-side size OKX reports (a foreign or missing size is
    never counted as ours; an opposite or zero actual size counts as nothing)."""
    out: dict[str, Decimal] = {}
    for iid, own in owned.items():
        act = actual.get(iid, ZERO)
        if own == ZERO or act == ZERO or (own > ZERO) != (act > ZERO):
            continue
        out[iid] = min(own, act, key=abs)
    return out


def directional_short_book(
    qty: dict[str, Decimal], marks: dict[str, Decimal]
) -> tuple[Decimal, dict[str, Decimal]]:
    """2026-12-08 R2-B4: merged directional short notional of HELD positions (same basis as the target cap).

    Per USDT SWAP the held size plus the engine's spot holding of that coin: spot is only ever held by the
    carry book as the 1:1 hedge of its SWAP short, so adding it back removes the hedged carry short from the
    directional book. Returns (sum of |short| USDT over short-net SWAPs, signed directional notional per
    SWAP). An instrument without a mark price cannot be valued and is left out."""
    dir_n: dict[str, Decimal] = {}
    with localcontext(ACCOUNTING_CTX):
        for iid, q in qty.items():
            if not iid.endswith("-USDT-SWAP"):
                continue
            hedge = qty.get(iid[: -len("-SWAP")], ZERO)
            d = q + max(ZERO, hedge)
            px = marks.get(iid, ZERO)
            if d == ZERO or px is None or px <= ZERO:
                continue
            dir_n[iid] = d * px
        total = sum((-n for n in dir_n.values() if n < ZERO), ZERO)
    return total, dir_n


def project_planned_positions(held: dict[str, Decimal], planned: list[Any]) -> dict[str, Decimal]:
    """R2-B4 dry runs: ``held`` after every planned order filled in full (buy adds, sell subtracts)."""
    out = dict(held)
    with localcontext(ACCOUNTING_CTX):
        for p in planned:
            q = abs(p.qty)
            out[p.inst_id] = out.get(p.inst_id, ZERO) + (q if str(p.side).lower() == "buy" else -q)
    return {k: v for k, v in out.items() if v != ZERO}


def execute_demo_rebalance(
    broker: OkxDemoBroker,
    store: DemoExecutionStore,
    *,
    config: LitePortfolioConfig,
    market_snap: dict[str, Any],
    kill_switch_path: Path | None = None,
    main_bot_accounts_dir: Path | None = None,
    dry_run: bool = False,
    now_utc: datetime | None = None,
    max_stale_days: int = 2,
    virtual_targets_builder: Callable[
        [Decimal, dict[str, Decimal]], tuple[dict[str, dict[str, Decimal]], dict[str, str], list[str]]
    ]
    | None = None,
    no_buffer_insts: set[str] | frozenset[str] | None = None,
    adl_preview: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run preflight -> freshness -> Taipei daily loss -> stress/scale -> quantized -> reconciled Demo rebalance.

    2026-12-08 R1 B7: a dry run never records ADL bills (pure read projection); the would-be rows are handed
    to the builder through ``adl_preview["rows"]`` and added to the projected ownership instead. R1 B8: the
    builder may return a 4th element ``{"no_buffer_insts": ..., "short_cap": {...}}``: instruments a hard cap
    shrank skip the ordinary rebalance buffer, and an unavoidable short-cap breach blocks new short risk.

    ``virtual_targets_builder(equity, marks)`` (2026-12-03, independent strategy instances) supplies the
    per-strategy virtual targets instead of the all-in-one config; everything after it (stress gate,
    proportional scaling, quantiser, reconciler, latches) is unchanged.
    """
    assert_mode_authorized(broker.mode)
    broker.bind_store(store)
    if is_kill_switch_engaged(kill_switch_path):
        # 2026-12-07 Phase A (P0-2): the Kill-Switch used to raise here, which made the reconciler's
        # must_flatten dead code and left every position on. Now: reduce-only flatten of what this engine
        # owns (never foreign positions), no new risk, and stay flat until the user clears the switch.
        return _emergency_rebalance_result(
            broker, store, reason="kill_switch_engaged", kill_switch_path=kill_switch_path,
            engage_kill_switch=False, dry_run=dry_run,
        )
    if bool(store.kv_get("hard_latched", False)):
        # 2026-12-08 Obs-R2-2: an already persisted hard latch flattens BEFORE the freshness gate and the
        # preflight, like the Kill-Switch above: a stale offline signal (or a preflight blocker) can never
        # keep the engine's own positions on while the hard line is latched. The flatten uses no target.
        held = store.peek_risk_state(None, disaster_daily_loss_pct=config.disaster_daily_loss_pct, now_utc=now_utc)
        return _emergency_rebalance_result(
            broker, store, reason="hard_daily_loss_latched", kill_switch_path=kill_switch_path,
            engage_kill_switch=False, dry_run=dry_run,
            extra={
                "taipei_day": held["taipei_day"],
                "day_baseline_equity_usdt": str(round(held["day_baseline_equity"], 2)),
                "hard_latched_before_freshness_gate": True,
            },
        )

    # P1-4 FIX: Refuse synthetic fallback or stale offline signals BEFORE touching Demo!
    fresh_ok, fresh_msg = check_market_signal_freshness(
        market_snap, now_utc=now_utc, max_stale_days=max_stale_days
    )
    if not fresh_ok:
        if not dry_run:  # R2-B2: a dry run writes nothing, not even the audit event
            store.log_event("error", "Demo 調倉遭行情來源／新鮮度門禁擋下", {"reason": fresh_msg})
        raise DemoBrokerError(fresh_msg)

    pf = preflight_demo_account(
        broker,
        config,
        store=store,
        main_bot_accounts_dir=main_bot_accounts_dir,
        sync_adjustments=not dry_run,
        dry_run=dry_run,
        cancel_resting=not dry_run,
    )
    order_extra_preview: dict[str, Decimal] = (
        {k: _dec(v, ZERO) for k, v in (pf.get("projected_owned_delta") or {}).items()} if dry_run else {}
    )
    adl_rows_preview: list[dict[str, Any]] = (
        list((pf.get("position_adjustments") or {}).get("applied_rows") or []) if dry_run else []
    )
    if adl_preview is not None:
        adl_preview["rows"] = adl_rows_preview
    isolated: frozenset[str] = frozenset()
    if not pf["ready_to_trade"]:
        if not pf.get("isolatable_position_gap"):
            raise DemoBrokerError("OKX Demo 帳戶預檢未過：" + "；".join(pf["blockers"]))
        # P1-3: an unexplained gap on one SWAP no longer freezes the whole book. That instrument gets no
        # order at all (no takeover, no new risk) and every other instrument runs reduce-only.
        isolated = frozenset(pf["foreign_swaps"])
        if not dry_run:
            store.log_event(
                "error",
                f"偵測到無法解釋的永續倉差（{', '.join(sorted(isolated))}），已隔離該合約；其餘合約本次只減倉、不新增",
                {"kind": "position_gap_isolated", "isolated": sorted(isolated), "blockers": pf["blockers"]},
            )

    snap = broker.get_snapshot()
    bills = pf.get("all_fetched_funding_bills") or broker.get_funding_bills(limit=100, max_pages=3)
    # R2-B2: a dry run only counts the bills a real run would insert.
    new_bills = store.count_new_funding_bills(bills) if dry_run else store.sync_funding_bills(bills)

    # P1-1 FIX: Persistent Taipei-day (UTC+8) baseline & -20% disaster latch!
    # R2-B2: a dry run projects the same transition read-only (``peek_risk_state``): no baseline, soft or
    # hard latch is persisted, so a dry run can neither latch the book nor leave a latch without its switch.
    if dry_run:
        risk_persist = store.peek_risk_state(
            snap.equity_usdt,
            disaster_daily_loss_pct=config.disaster_daily_loss_pct,
            hard_daily_loss_pct=config.hard_daily_loss_pct,
            now_utc=now_utc,
        )
    else:
        risk_persist = store.get_or_update_risk_state(
            snap.equity_usdt,
            disaster_daily_loss_pct=config.disaster_daily_loss_pct,
            hard_daily_loss_pct=config.hard_daily_loss_pct,
            now_utc=now_utc,
        )
    if risk_persist["hard_latched"]:
        # P0-2: hard line breached (now or earlier, still latched): stay flat until the user re-arms.
        dry_owned = (
            _project_dry_owned(store, adl_rows_preview, order_extra_preview)
            if dry_run
            else None
        )
        return _emergency_rebalance_result(
            broker, store, reason="hard_daily_loss_latched", kill_switch_path=kill_switch_path,
            engage_kill_switch=bool(risk_persist.get("newly_hard_latched")), dry_run=dry_run,
            owned_override=dry_owned,
            snap_positions=snap.positions_qty if dry_run else None,
            extra={
                "dd_pct": str(round(risk_persist["dd_pct"], 4)),
                "taipei_day": risk_persist["taipei_day"],
                "day_baseline_equity_usdt": str(round(risk_persist["day_baseline_equity"], 2)),
            },
        )

    builder_notes: list[str] = []
    builder_extra: dict[str, Any] = {}
    if virtual_targets_builder is not None:
        built = virtual_targets_builder(snap.equity_usdt, dict(snap.mark_prices))
        forced_v, forced_modes, builder_notes = built[0], built[1], built[2]
        if len(built) > 3 and isinstance(built[3], dict):
            builder_extra = built[3]
        ev = evaluate_config_and_stress(
            config, market_snap, total_equity_usdt=snap.equity_usdt, forced_virtual_targets=forced_v
        )
        ev.exec_modes.update({k: v for k, v in forced_modes.items() if k in ev.exec_modes})
    else:
        ev = evaluate_config_and_stress(config, market_snap, total_equity_usdt=snap.equity_usdt)
    stress_scaled_factor: Decimal | None = None
    stress_reduce_only = False
    stress_reject_reasons: list[str] = []

    if not ev.approved:
        stress_reject_reasons = list(ev.reject_reasons)
        # P1-3 FIX: Try proportional scaling down so capital doesn't sleep 100% AND reductions ALWAYS proceed!
        scale_f, ev_scaled = _find_proportional_stress_scale(
            config,
            market_snap,
            total_equity_usdt=snap.equity_usdt,
            raw_virtual=ev.virtual_targets,
        )
        if scale_f is not None and ev_scaled is not None and not risk_persist["disaster_latched"]:
            stress_scaled_factor = scale_f
            ev = ev_scaled
            if virtual_targets_builder is not None:
                ev.exec_modes.update({k: v for k, v in forced_modes.items() if k in ev.exec_modes})
            if not dry_run:
                store.log_event(
                    "warn",
                    f"Demo 目標已自動等比例縮放至 {round(scale_f * HUNDRED, 1)}% 以符合可用保證金與壓測（同時放行全部減倉）",
                    {"orig_rejects": stress_reject_reasons, "scale": str(scale_f)},
                )
        else:
            # Even if scaling cannot pass, NEVER skip reconcile: proceed in strict reduce-only mode!
            stress_reduce_only = True
            if not dry_run:
                store.log_event(
                    "warn",
                    "Demo 壓測預檢未通過，已切為只減倉模式（放行合法減倉與平倉，攔截全部新增部位）",
                    {"reject_reasons": stress_reject_reasons},
                )

    specs = broker.load_instruments(list(ALL_10_SWAPS) + [f"{c}-USDT" for c in CARRY_3_COINS])
    targets: list[TargetAllocation] = []
    quant_notes: list[str] = []

    # 1. Carry paired legs quantized together with exact_notional_usdt (P2-1 FIX: zero double-flooring drift!)
    carry_v = ev.virtual_targets.get("carry_3_spot_swap", {})
    carry_coins = sorted(
        set(config.carry_coins)
        | {k[:-5] for k in carry_v if k.endswith("-USDT") and not k.endswith("-USDT-SWAP")}
    )
    for coin in carry_coins:
        sp_id = f"{coin}-USDT"
        sw_id = f"{coin}-USDT-SWAP"
        tgt_sp = abs(carry_v.get(sp_id, ZERO))
        if tgt_sp <= ZERO:
            continue
        tgt_sw = abs(carry_v.get(sw_id, ZERO)) if sw_id in carry_v else None
        sp_px = snap.mark_prices.get(sp_id, ZERO)
        sw_px = snap.mark_prices.get(sw_id, ZERO)
        if sp_id in specs and sw_id in specs and sp_px > ZERO and sw_px > ZERO:
            q_sp, q_sw, ok_p, reason = align_carry_pair_orders(
                specs[sp_id],
                specs[sw_id],
                target_notional_usdt=tgt_sp,
                spot_px=sp_px,
                swap_px=sw_px,
                target_swap_notional_usdt=tgt_sw,
            )
            if ok_p:
                targets.append(
                    TargetAllocation(sp_id, q_sp.exact_notional_usdt, "MAKER_CHASE", "carry_3_spot_swap", f"sz={q_sp.okx_sz}")
                )
                targets.append(
                    TargetAllocation(sw_id, -q_sw.exact_notional_usdt, "MAKER_CHASE", "carry_3_spot_swap", f"ct={q_sw.okx_sz}")
                )
            else:
                quant_notes.append(f"{coin} 套利跳過（{reason}）")

    # 2. Directional merged legs quantized down per SWAP instrument using exact_notional_usdt
    dir_net: dict[str, Decimal] = {}
    for sid in ("core_tsmom_1d", "donchian_ens_9", "xsmom_14d_stagger7"):
        for iid, val in ev.virtual_targets.get(sid, {}).items():
            dir_net[iid] = dir_net.get(iid, ZERO) + val
    for iid, net_val in sorted(dir_net.items()):
        if net_val == ZERO:
            continue
        if abs(net_val) < config.min_trade_usdt and snap.positions_qty.get(iid, ZERO) == ZERO:
            continue
        px = snap.mark_prices.get(iid, ZERO)
        if iid not in specs or px <= ZERO:
            continue
        q = quantize_single_order(specs[iid], abs(net_val) / px, px)
        if q.feasible:
            signed_n = q.exact_notional_usdt if net_val > ZERO else -q.exact_notional_usdt
            em = ev.exec_modes.get(iid, "TAKER")
            targets.append(TargetAllocation(iid, signed_n, em, "directional_3core", f"ct={q.okx_sz}"))
        else:
            quant_notes.append(f"{iid} 方向跳過（{q.reason}）")

    run_key = _next_run_key("dm")
    block_inc = config.pause_new_entries or risk_persist["disaster_latched"] or stress_reduce_only or bool(isolated)
    short_cap = dict(builder_extra.get("short_cap") or {})
    cap_insts = frozenset(builder_extra.get("no_buffer_insts") or ())
    owned_for_rec = (
        _project_dry_owned(store, adl_rows_preview, order_extra_preview)
        if dry_run
        else store.get_owned_positions_qty()
    )

    # 2026-12-08 R2-B4: the 35% directional short cap is checked on what the engine HOLDS, not only on
    # today's targets. When price drift already pushed the held directional short book over the cap, every
    # instrument whose target is less short than its held short skips the ordinary rebalance buffer (the
    # legal reduction must trade) and no short may be added this run while the book is over the cap.
    short_cap_usdt = (
        snap.equity_usdt * (config.max_total_short_pct / HUNDRED) if config.max_total_short_pct > ZERO else ZERO
    )
    held_vis = engine_visible_positions(owned_for_rec, snap.positions_qty)
    held_short, held_dir = directional_short_book(held_vis, snap.mark_prices)
    held_over_cap = short_cap_usdt > ZERO and held_short > short_cap_usdt
    over_cap_insts: set[str] = set()
    if held_over_cap:
        with localcontext(ACCOUNTING_CTX):
            tgt_dir: dict[str, Decimal] = {}
            for t in targets:
                if t.strategy_id == "directional_3core":
                    tgt_dir[t.inst_id] = tgt_dir.get(t.inst_id, ZERO) + t.target_notional_usdt
            for iid, cur_n in held_dir.items():
                if cur_n < ZERO and iid not in isolated and tgt_dir.get(iid, ZERO) > cur_n:
                    over_cap_insts.add(iid)
        short_cap.update(
            {
                "cap_usdt": str(round(short_cap_usdt, 2)),
                "held_short_usdt_before": str(round(held_short, 2)),
                "held_over_cap": True,
                "over_cap_reduce_insts": sorted(over_cap_insts),
            }
        )
        if not dry_run:
            store.log_event(
                "warn",
                f"實倉方向性空頭 {round(held_short, 2)} U 已超過上限 {round(short_cap_usdt, 2)} U"
                f"（{config.max_total_short_pct}%），本次強制減倉（略過一般調倉緩衝）並禁止新增空頭",
                {"kind": "short_cap_held_over", "reduce_insts": sorted(over_cap_insts), "run_key": run_key},
            )
    rec_cfg = ReconcileConfig(
        run_key=run_key,
        buffer_pct=config.rebalance_buffer_pct,
        carry_buffer_pct=D("0.10"),
        min_trade_usdt=config.min_trade_usdt,
        soft_daily_loss_pct=config.disaster_daily_loss_pct,
        # 2026-12-07 Phase A (P0-2): the real hard line replaces the old 99% dummy; an emergency flatten
        # inside the reconciler only closes what this engine owns and skips isolated instruments.
        hard_daily_loss_pct=config.hard_daily_loss_pct,
        kill_switch_path=kill_switch_path,
        dry_run=dry_run,
        no_buffer_insts=frozenset(no_buffer_insts or ()) | cap_insts | frozenset(over_cap_insts),
        owned_qty=owned_for_rec,
        excluded_insts=isolated,
        block_short_increase=bool(short_cap.get("breach_unavoidable")) or held_over_cap,
    )
    rstate = RiskState(
        taipei_day=risk_persist["taipei_day"],
        day_baseline_equity=risk_persist["day_baseline_equity"],
        soft_latched=block_inc,
        hard_latched=False,
    )
    outcome = reconcile_targets(broker, targets, config=rec_cfg, risk_state=rstate)
    for o in outcome.executed_orders:
        store.record_order(o)
    if outcome.hard_latched and not dry_run and not risk_persist["hard_latched"]:
        # Equity crossed the hard line between the risk read and the reconcile: persist and lock as well.
        store.kv_set("hard_latched", True)
        store.kv_set("disaster_latched", True)
        ks_note, ks_rid = _engage_shared_kill_switch_record(kill_switch_path, "hard_daily_loss_in_reconcile")
        _note_hard_ks(store, ks_note, ks_rid)
        store.log_event(
            "error",
            "調倉中觸發硬日損全平線：已只減倉全平本引擎部位並拉起共用總開關",
            {"kill_switch": ks_note, "run_key": run_key},
        )

    snap_after = broker.get_snapshot() if not dry_run else snap
    # R2-B4: verify the result on the positions, not on the plan: a real run measures the engine's positions
    # as OKX shows them after the trades, a dry run the projection of its planned orders; both against this
    # run's cap. Whatever kept the book over it (frozen legs, isolation, min trade, rejects) is reported.
    if dry_run:
        after_vis = project_planned_positions(held_vis, outcome.planned_orders)
        after_marks = dict(snap.mark_prices)
    else:
        after_vis = engine_visible_positions(store.get_owned_positions_qty(), snap_after.positions_qty)
        after_marks = {**snap.mark_prices, **{k: v for k, v in snap_after.mark_prices.items() if v > ZERO}}
    held_short_after, _ = directional_short_book(after_vis, after_marks)
    over_cap_after = short_cap_usdt > ZERO and held_short_after > short_cap_usdt
    if short_cap or over_cap_after:
        # R1 B8: a capped instrument that still could not be traded down (min trade, no price, isolated)
        # leaves the account over the hard short line: surface it, and the next runs keep blocking new shorts.
        forced = cap_insts | frozenset(over_cap_insts)
        cap_skips = [k for k in outcome.skipped if k.split(":", 1)[0] in forced and not k.endswith(":within_buffer")]
        if cap_skips:
            short_cap["reduce_skipped"] = cap_skips
        short_cap.setdefault("cap_usdt", str(round(short_cap_usdt, 2)))
        short_cap["held_short_usdt_after"] = str(round(held_short_after, 2))
        short_cap["held_over_cap_after"] = over_cap_after
        if short_cap.get("breach_unavoidable") or cap_skips or over_cap_after:
            short_cap["short_cap_breach_unavoidable"] = True
            why = list(cap_skips)
            if short_cap.get("breach_unavoidable"):
                why.append("frozen_legs_exceed_cap")
            if over_cap_after:
                why.append(f"held_short_after={round(held_short_after, 2)}>cap={round(short_cap_usdt, 2)}")
            outcome.alerts.append("short_cap_breach_unavoidable:" + ",".join(why))
            if not dry_run:
                store.log_event(
                    "error",
                    f"總空頭上限 {config.max_total_short_pct}% 本次無法完全壓回（{', '.join(why)}），已禁止新增空頭",
                    {"kind": "short_cap_breach_unavoidable", **{k: v for k, v in short_cap.items() if k != "short_cap_breach_unavoidable"}},
                )
    if not dry_run:  # R2-B2: a dry run leaves no event behind
        status_word = "中止" if outcome.halted else "完成"
        store.log_event(
            "error" if outcome.halted else "info",
            f"OKX Demo 實機調倉{status_word}（規劃 {len(outcome.planned_orders)} 筆、送單 {len(outcome.executed_orders)} 筆）",
            {
                "run_key": run_key,
                "signal_source": market_snap.get("source"),
                "signal_as_of_utc": market_snap.get("as_of_utc"),
                "stress_scaled_factor": str(stress_scaled_factor) if stress_scaled_factor else None,
                "stress_reduce_only": stress_reduce_only,
                "disaster_latched": risk_persist["disaster_latched"],
                "halted": outcome.halted,
                "halt_reason": outcome.halt_reason,
                "equity_after": str(round(snap_after.equity_usdt, 2)),
            },
        )
    return {
        "ok": not outcome.halted,
        "dry_run": dry_run,
        "run_key": run_key,
        "signal_source": market_snap.get("source"),
        "signal_as_of_utc": market_snap.get("as_of_utc"),
        "taipei_day": risk_persist["taipei_day"],
        "day_baseline_equity_usdt": str(round(risk_persist["day_baseline_equity"], 2)),
        "disaster_latched": risk_persist["disaster_latched"],
        "stress_scaled_factor": str(stress_scaled_factor) if stress_scaled_factor else None,
        "stress_reduce_only": stress_reduce_only,
        "stress_reject_reasons": stress_reject_reasons,
        "halted": outcome.halted,
        "halt_reason": outcome.halt_reason,
        "planned_orders": [
            {
                "inst_id": p.inst_id,
                "side": p.side,
                "qty": _fmt_dec(round(p.qty, 8)),
                "delta_usdt": str(round(p.delta_usdt, 2)),
                "exec_mode": p.exec_mode,
                "is_reduce": p.is_reduce,
                "strategy_id": p.strategy_id,
                "note": p.note,
            }
            for p in outcome.planned_orders
        ],
        "executed_orders": [
            {
                "cl_ord_id": o.cl_ord_id,
                "inst_id": o.inst_id,
                "side": o.side,
                "order_type": o.order_type,
                "filled_qty": str(o.filled_qty),
                "avg_px": str(o.avg_fill_px),
                "fee_usdt": str(o.fee_usdt),
                "state": o.state,
                "reason": o.reason,
            }
            for o in outcome.executed_orders
        ],
        "skipped": outcome.skipped,
        "quant_notes": builder_notes + quant_notes,
        "strategy_virtual_targets": {
            sid: {inst: str(v) for inst, v in legs.items() if v != ZERO} for sid, legs in ev.virtual_targets.items()
        },
        "mark_prices": {k: str(v) for k, v in snap.mark_prices.items()},
        "lot_steps": {
            iid: _fmt_dec(spec.lot_sz * spec.ct_val if spec.inst_type == "SWAP" else spec.lot_sz)
            for iid, spec in specs.items()
        },
        "alerts": outcome.alerts,
        "new_funding_bills": new_bills,
        "equity_after_usdt": str(round(snap_after.equity_usdt, 2)),
        "hard_latched": bool(outcome.hard_latched or risk_persist["hard_latched"]),
        "kill_switch_engaged": bool(outcome.kill_switch_active),
        "isolated_insts": sorted(isolated),
        "position_adjustments": pf.get("position_adjustments"),
        "short_cap": short_cap or None,
        "short_cap_breach_unavoidable": bool(short_cap.get("short_cap_breach_unavoidable")),
    }


def _engage_shared_kill_switch_record(kill_switch_path: Path | None, reason: str) -> tuple[str, str | None]:
    """Engage the shared CatOS Kill-Switch (user-only clear). Returns (note, engage record id); never raises."""
    if kill_switch_path is None:
        return "no_kill_switch_path", None
    from catos.kill_switch import KillSwitchError
    from catos.kill_switch import engage as ks_engage

    try:
        rec, appended = ks_engage(reason=f"catos-portfolio {reason}"[:200], actor=KILL_SWITCH_ACTOR, path=kill_switch_path)
        return ("engaged" if appended else "already_engaged"), str(rec.get("record_id") or "") or None
    except (KillSwitchError, OSError, ValueError) as exc:  # the flatten still runs; the failure is logged
        return f"engage_failed:{type(exc).__name__}", None


def _engage_shared_kill_switch(kill_switch_path: Path | None, reason: str) -> str:
    """Engage the shared CatOS Kill-Switch (user-only clear). Returns a short note; never raises."""
    return _engage_shared_kill_switch_record(kill_switch_path, reason)[0]


HARD_KS_PENDING_KV = "hard_ks_pending"
HARD_KS_RECORD_KV = "hard_ks_record_id"


def _note_hard_ks(store: DemoExecutionStore, note: str, record_id: str | None) -> None:
    if note in ("engaged", "already_engaged"):
        store.kv_set_many({"hard_ks_engaged": True, HARD_KS_PENDING_KV: False, HARD_KS_RECORD_KV: record_id})
    else:
        store.kv_set(HARD_KS_PENDING_KV, True)


def ensure_hard_kill_switch(store: DemoExecutionStore, kill_switch_path: Path | None, reason: str = "hard_daily_loss_latched") -> str:
    """2026-12-08 R1 B9: a persisted hard latch must reach the shared Kill-Switch whatever the engine holds.

    No-op unless ``hard_latched`` is set and the shared engage is not confirmed (``hard_ks_engaged``). A failed
    write leaves ``hard_ks_pending`` so every scheduler tick / account write-back retries. Never raises."""
    try:
        if not bool(store.kv_get("hard_latched", False)) or bool(store.kv_get("hard_ks_engaged", False)):
            return "not_needed"
    except (OSError, sqlite3.Error, ValueError):
        return "store_unreadable"
    note, rid = _engage_shared_kill_switch_record(kill_switch_path, reason)
    _note_hard_ks(store, note, rid)
    try:
        store.log_event(
            "error" if note.startswith("engage_failed") or note == "no_kill_switch_path" else "warn",
            f"硬日損鎖存補寫共用總開關：{note}",
            {"kind": "hard_ks_ensure", "note": note, "record_id": rid},
        )
    except (OSError, sqlite3.Error):
        pass
    return note


def hard_latch_rearm_block(store: DemoExecutionStore, kill_switch_path: Path | None) -> str | None:
    """2026-12-08 R1 B9: why ``/demo/rearm`` must refuse a hard latch (None = allowed).

    The hard latch may only be re-armed after the shared Kill-Switch was really engaged for it and then
    cleared by the user (actor http/cli). A latch whose shared write never landed is written now and the
    re-arm refused; a missing engage record (e.g. a reset switch file) is engaged anew and refused."""
    if not bool(store.kv_get("hard_latched", False)):
        return None
    from catos.kill_switch import CLEAR_ACTORS, KillSwitchError, read_records

    if not bool(store.kv_get("hard_ks_engaged", False)):
        note = ensure_hard_kill_switch(store, kill_switch_path)
        return f"hard_ks_pending:{note}"
    if kill_switch_path is None:
        return "no_kill_switch_path"
    try:
        records = read_records(kill_switch_path)
    except (KillSwitchError, OSError):
        return "kill_switch_unreadable"
    if records and records[-1]["action"] == "engage":
        return "kill_switch_engaged"
    rid = store.kv_get(HARD_KS_RECORD_KV)
    if rid:
        idx = next((i for i, r in enumerate(records) if r.get("record_id") == rid), None)
        cleared = idx is not None and any(
            r["action"] == "clear" and r["actor"] in CLEAR_ACTORS for r in records[idx + 1 :]
        )
    else:  # latched before record ids were kept: the last record must be a user clear
        cleared = bool(records) and records[-1]["action"] == "clear" and records[-1]["actor"] in CLEAR_ACTORS
    if cleared:
        return None
    # No provable engage -> clear sequence for this latch: engage it now; the user clears it, then re-arms.
    store.kv_set("hard_ks_engaged", False)
    note = ensure_hard_kill_switch(store, kill_switch_path)
    return f"hard_ks_unproven:{note}"


def emergency_flatten_and_lock(
    broker: OkxDemoBroker,
    store: DemoExecutionStore,
    *,
    reason: str,
    kill_switch_path: Path | None,
    engage_kill_switch: bool,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """P0-2 (2026-12-07): reduce-only market flatten of this engine's own positions (+ own open orders).

    Used for the Kill-Switch and the hard daily-loss line, from the daily run and from the 5-minute
    monitor. Foreign positions and orders are never touched (``flatten_demo_account``). With
    ``engage_kill_switch`` the shared switch is engaged first, so every other writer stops too.
    """
    assert_mode_authorized(broker.mode)
    broker.bind_store(store)
    # A hard-line latch engages the shared switch exactly once (also when the breach was first seen by a
    # dry run or a monitor tick); after the user clears the switch it is not re-engaged until re-armed.
    is_hard = reason.startswith("hard")
    if engage_kill_switch or (is_hard and not bool(store.kv_get("hard_ks_engaged", False))):
        ks_note, ks_rid = _engage_shared_kill_switch_record(kill_switch_path, reason)
        if is_hard:
            _note_hard_ks(store, ks_note, ks_rid)
    else:
        ks_note = "not_requested"
    store.log_event(
        "error",
        f"組合引擎緊急只減倉全平啟動（{reason}）：只平本引擎歸屬部位，鎖定禁止新開倉直到使用者解除",
        {"kind": "emergency_flatten", "reason": reason, "kill_switch": ks_note, **(extra or {})},
    )
    res = flatten_demo_account(broker, store, reason=reason)
    res["kill_switch"] = ks_note
    res["reason"] = reason
    return res


def _project_dry_owned(
    store: DemoExecutionStore,
    adl_rows_preview: list[dict[str, Any]],
    order_extra_preview: dict[str, Decimal],
) -> dict[str, Decimal]:
    """Read-only ownership projection for dry runs: persisted owned + previewed ADL + resolved order fills."""
    owned = store.get_owned_positions_qty()
    with localcontext(ACCOUNTING_CTX):
        for row in adl_rows_preview:
            q = _dec(row.get("base_qty"), ZERO)
            iid = str(row.get("inst_id") or "")
            if q > ZERO and iid:
                owned[iid] = owned.get(iid, ZERO) + (q if str(row.get("side")) == "buy" else -q)
        for iid, q in order_extra_preview.items():
            owned[iid] = owned.get(iid, ZERO) + q
        return {k: v for k, v in owned.items() if v != ZERO}


def _emergency_rebalance_result(
    broker: OkxDemoBroker,
    store: DemoExecutionStore,
    *,
    reason: str,
    kill_switch_path: Path | None,
    engage_kill_switch: bool,
    dry_run: bool,
    owned_override: dict[str, Decimal] | None = None,
    snap_positions: dict[str, Decimal] | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Rebalance-shaped result for a Kill-Switch / hard-line run (``ok`` False: no target was traded)."""
    owned = owned_override if owned_override is not None else store.get_owned_positions_qty()
    planned: list[dict[str, Any]] = []
    for iid, own_q in sorted(owned.items()):
        if snap_positions is not None:
            cur_q = snap_positions.get(iid, ZERO)
            same_sign = (cur_q > ZERO and own_q > ZERO) or (cur_q < ZERO and own_q < ZERO)
            if cur_q == ZERO or not same_sign:
                continue
            close_qty = min(abs(cur_q), abs(own_q))
            side = "sell" if cur_q > ZERO else "buy"
        else:
            close_qty = abs(own_q)
            side = "sell" if own_q > ZERO else "buy"
        if close_qty <= ZERO:
            continue
        planned.append(
            {
                "inst_id": iid,
                "side": side,
                "qty": _fmt_dec(close_qty),
                "delta_usdt": "0",
                "exec_mode": "TAKER",
                "is_reduce": True,
                "strategy_id": "emergency_flatten",
                "note": reason,
            }
        )
    base: dict[str, Any] = {
        "ok": False,
        "dry_run": dry_run,
        "halted": True,
        "halt_reason": reason,
        "kill_switch_engaged": reason == "kill_switch_engaged",
        "hard_latched": reason == "hard_daily_loss_latched",
        "disaster_latched": reason == "hard_daily_loss_latched" or bool(store.kv_get("disaster_latched", False)),
        "planned_orders": planned,
        "executed_orders": [],
        "skipped": [],
        "strategy_virtual_targets": {},
        "mark_prices": {},
        "emergency_flatten": None,
        **(extra or {}),
    }
    if dry_run:
        return base
    fl = emergency_flatten_and_lock(
        broker, store, reason=reason, kill_switch_path=kill_switch_path, engage_kill_switch=engage_kill_switch, extra=extra
    )
    base["emergency_flatten"] = fl
    base["executed_orders"] = fl.get("executed_orders") or []
    if fl.get("halt_reason"):
        base["halt_reason"] = f"{reason}:{fl['halt_reason']}"
    return base


def flatten_demo_account(broker: OkxDemoBroker, store: DemoExecutionStore, *, reason: str = "operator_demo_flatten") -> dict[str, Any]:
    """Flatten ONLY positions & pending orders owned by this portfolio engine; NEVER touch foreign positions/orders."""
    assert_mode_authorized(broker.mode)
    broker.bind_store(store)
    reconcile_unresolved_demo_orders(broker, store)

    pending = broker.get_pending_orders()
    canceled = 0
    skipped_foreign_orders: list[str] = []
    for p in pending:
        iid = str(p.get("instId", ""))
        cid = str(p.get("clOrdId", ""))
        oid = str(p.get("ordId", ""))
        if iid and cid and store.owns_order(cid):
            broker.cancel_order(inst_id=iid, cl_ord_id=cid)
            canceled += 1
        elif iid:
            skipped_foreign_orders.append(f"{iid}:{cid or oid or 'foreign'}")

    snap = broker.get_snapshot()
    owned = store.get_owned_positions_qty()
    run_key = _next_run_key("fl")
    executed: list[dict[str, Any]] = []
    skipped_foreign_positions: dict[str, str] = {}

    syms = sorted(
        set(snap.positions_qty.keys()) | set(owned.keys()),
        key=lambda s: (0 if s.endswith("-SWAP") else 1, s),
    )
    for sym in syms:
        cur_q = snap.positions_qty.get(sym, ZERO)
        own_q = owned.get(sym, ZERO)
        if cur_q == ZERO:
            continue
        same_sign = (cur_q > ZERO and own_q > ZERO) or (cur_q < ZERO and own_q < ZERO)
        if own_q == ZERO or not same_sign:
            skipped_foreign_positions[sym] = _fmt_dec(cur_q)
            continue
        close_qty = min(abs(cur_q), abs(own_q))
        if close_qty <= ZERO:
            continue
        side = "sell" if cur_q > ZERO else "buy"
        ords, halted, hr = _execute_maker_chase(
            broker,
            inst_id=sym,
            side=side,
            qty=close_qty,
            exec_mode="TAKER",
            reduce_only=sym.endswith("-SWAP"),
            run_key=run_key,
            leg_tag="dflat",
        )
        for o in ords:
            store.record_order(o)
            executed.append(
                {
                    "cl_ord_id": o.cl_ord_id,
                    "inst_id": o.inst_id,
                    "side": o.side,
                    "filled_qty": str(o.filled_qty),
                    "avg_px": str(o.avg_fill_px),
                    "state": o.state,
                }
            )
        if halted:
            store.log_event("error", f"Demo 全平中途遇未知狀態停機：{hr}", {"reason": reason})
            return {
                "ok": False,
                "halt_reason": hr,
                "canceled_orders": canceled,
                "skipped_foreign_orders": skipped_foreign_orders,
                "skipped_foreign_positions": skipped_foreign_positions,
                "executed_orders": executed,
            }

    snap_after = broker.get_snapshot()
    owned_after = store.get_owned_positions_qty()
    rem_owned = {k: _fmt_dec(v) for k, v in owned_after.items() if snap_after.positions_qty.get(k, ZERO) != ZERO}
    store.log_event(
        "warn",
        f"已完成本組合引擎 OKX Demo 平倉（撤單 {canceled}、平倉 {len(executed)}、跳過外部倉位 {len(skipped_foreign_positions)}）",
        {
            "reason": reason,
            "remaining_owned": rem_owned,
            "skipped_foreign_positions": skipped_foreign_positions,
            "skipped_foreign_orders": skipped_foreign_orders,
        },
    )
    return {
        "ok": len(rem_owned) == 0,
        "canceled_orders": canceled,
        "skipped_foreign_orders": skipped_foreign_orders,
        "skipped_foreign_positions": skipped_foreign_positions,
        "executed_orders": executed,
        "remaining_positions": rem_owned,
        "equity_after_usdt": str(round(snap_after.equity_usdt, 2)),
    }
