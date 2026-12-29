"""Core constants, allowlists, credential resolution, types, and quantizers for CatOS-Lite OKX Demo."""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
import types
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from decimal import (
    ROUND_DOWN,
    ROUND_HALF_EVEN,
    Context,
    Decimal,
    FloatOperation,
    InvalidOperation,
    localcontext,
)
from pathlib import Path
from typing import Any

from catos.okx_shared import (
    _CRED_LABELS,  # noqa: F401 - re-exported top-level symbol
    _CRED_LINE_RE,  # noqa: F401 - re-exported top-level symbol
    DEMO_HOST,  # noqa: F401 - re-exported top-level symbol
    MAX_BODY,
    SIMULATED_HEADER,  # noqa: F401 - re-exported top-level symbol
    CredentialParseError,
    HttpSender,  # noqa: F401 - re-exported top-level symbol
    desktop_key_hint,
    iso_stamp,
    parse_credential_bytes,
    parse_json_credential_dicts,  # noqa: F401 - re-exported shared parser
    parse_text_credential_dicts,
    sign_okx,
    validate_credential_fields,
)
from catos.okx_shared import (
    DirectHttpsSender as _SharedDirectHttpsSender,
)

D = Decimal
ZERO = D("0")
ONE = D("1")
TWO = D("2")
HUNDRED = D("100")
TAIPEI_TZ = timezone(timedelta(hours=8))

ACCOUNTING_CTX = Context(prec=50, rounding=ROUND_HALF_EVEN, Emin=-99, Emax=99)
ACCOUNTING_CTX.traps[FloatOperation] = True

PORTFOLIO_CREDENTIALS_ENV = "CATOS_PORTFOLIO_DEMO_CREDENTIALS"
CREDENTIALS_ENV = "CATOS_OKX_DEMO_CREDENTIALS"
MIN_INTERVAL_S = 0.25
TIMEOUT_S = 12.0
ALGO_ORDER_TYPES = ("conditional", "oco", "trigger", "move_order_stop")

_GET_PATHS = frozenset(
    (
        "/api/v5/public/time",
        "/api/v5/public/instruments",
        "/api/v5/public/mark-price",
        "/api/v5/public/funding-rate",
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
        try:
            validate_credential_fields(self.api_key, self.secret, self.passphrase)
        except ValueError:
            raise DemoBrokerError("金鑰檔格式不正確（欄位須為非空、無空白的可見英數字串）") from None

    def __repr__(self) -> str:
        return "DemoCredentials(<redacted>)"

    def reject_echo(self, data: dict[str, Any]) -> None:
        """Refuse credential echoes in decoded JSON, including escaped strings and keys."""
        encoded = json.dumps(data, ensure_ascii=False)
        if any(json.dumps(v)[1:-1] in encoded for v in (self.api_key, self.secret, self.passphrase)):
            raise DemoBrokerError("OKX Demo 回應含敏感資料，已阻擋。請核對委託狀態。")


@dataclass(frozen=True)
class InstrumentSpec:
    inst_id: str
    inst_type: str  # "SPOT" | "SWAP"
    ct_val: Decimal
    lot_sz: Decimal
    min_sz: Decimal
    tick_sz: Decimal
    state: str = "live"
    exp_time: str = ""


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


class DirectHttpsSender(_SharedDirectHttpsSender):
    """Direct TLS connection to openapi.okx.com (no env proxy, no cookies)."""

    def __init__(self, *, timeout: float | None = None) -> None:
        super().__init__(
            timeout=TIMEOUT_S if timeout is None else timeout,
            max_body=MAX_BODY,
            error_cls=DemoBrokerError,
            too_large_msg="OKX Demo 回應超過大小上限，已中止",
            conn_fail_prefix="連線 OKX Demo 失敗",
        )


_RUN_KEY_SEQ = 0
_RUN_KEY_LOCK = threading.Lock()
_SYNC_ATTRS = frozenset(("_RUN_KEY_SEQ",))
_SYNC_LISTENERS: dict[str, Callable[[str, object, bool], None]] = {}


def _notify_sync_attr(name: str, value: object, present: bool) -> None:
    for listener in tuple(_SYNC_LISTENERS.values()):
        listener(name, value, present)


def _next_run_key(tag: str) -> str:
    global _RUN_KEY_SEQ
    with _RUN_KEY_LOCK:
        _RUN_KEY_SEQ = (_RUN_KEY_SEQ + 1) % 10000
        seq = _RUN_KEY_SEQ
        _notify_sync_attr("_RUN_KEY_SEQ", seq, True)
    return f"{tag}{time.time_ns() // 1_000_000}_{seq}"


def _taipei_today(now_utc: datetime | None = None) -> str:
    dt = now_utc or datetime.now(UTC)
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
    # 與 catos/okx_demo.py credentials_path() 相同順序（保留組合引擎獨立尋址契約；底層解析與簽名共用 catos.okx_shared）
    main_raw = os.environ.get(CREDENTIALS_ENV)
    main_path = Path(main_raw) if main_raw else Path.home() / ".catos" / "okx-demo.json"
    return main_path if main_path.exists() else portfolio_json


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


def _raise_broker_cred_error(exc: CredentialParseError, resolved: Path) -> None:
    if exc.code == "file_too_large":
        raise DemoBrokerError(f"金鑰檔體積異常，已拒絕讀取：{resolved.name}") from None
    if exc.code == "bad_encoding":
        raise DemoBrokerError(f"金鑰檔編碼非 UTF-8/UTF-16：{resolved.name}") from None
    if exc.code == "invalid_json":
        raise DemoBrokerError(f"金鑰檔 JSON 解析失敗：{resolved.name}") from None
    if exc.code == "json_missing_fields":
        raise DemoBrokerError(f"JSON 金鑰檔須剛好包含 api_key、secret、passphrase（{resolved.name}）") from None
    if exc.code == "text_missing_apikey":
        raise DemoBrokerError(f"金鑰檔內找不到 apikey 欄位（{resolved.name}）") from None
    if exc.code == "text_incomplete_set":
        raise DemoBrokerError(f"金鑰檔第 {exc.index} 組缺少必要欄位（{resolved.name}）") from None
    raise DemoBrokerError("金鑰檔格式不正確（欄位須為非空、無空白的可見英數字串）") from None


def _parse_text_credentials(text: str, path: Path) -> list[DemoCredentials]:
    try:
        sets = parse_text_credential_dicts(text, path)
    except CredentialParseError as exc:
        _raise_broker_cred_error(exc, path)
        raise AssertionError("unreachable") from None  # pragma: no cover
    return [DemoCredentials(e["api_key"], e["secret"], e["passphrase"]) for e in sets]


def load_demo_credential_sets(path: Path | None = None) -> tuple[list[DemoCredentials], Path]:
    resolved = Path(path) if path is not None else resolve_credentials_path()
    try:
        raw = resolved.read_bytes()
    except FileNotFoundError:
        raise DemoBrokerError(
            f"找不到 OKX Demo 金鑰檔：{resolved}（組合專用 ~/.catos/okx-demo-portfolio.json 與主線 Bot 金鑰都不存在）{desktop_key_hint()}"
        ) from None
    except OSError:
        raise DemoBrokerError(f"無法讀取 OKX Demo 金鑰檔：{resolved}") from None
    try:
        sets = parse_credential_bytes(raw, resolved)
    except CredentialParseError as exc:
        _raise_broker_cred_error(exc, resolved)
        raise AssertionError("unreachable") from None  # pragma: no cover
    return [DemoCredentials(e["api_key"], e["secret"], e["passphrase"]) for e in sets], resolved


_iso_stamp = iso_stamp
_sign_okx = sign_okx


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


def demo_fee(row: dict[str, Any], iid: str, px: Decimal, size: Decimal) -> tuple[Decimal, Decimal]:
    """Report USDT cost separately from signed base units credited/debited by the exchange."""
    spot = not iid.endswith("-SWAP")
    if spot and size > ZERO and row.get("fee") in (None, ""):
        raise DemoBrokerError("現貨成交缺少手續費，歸屬待核對")
    fee = _dec(row.get("fee"))
    ccy = row.get("feeCcy")
    if spot and fee and not ccy:
        raise DemoBrokerError("現貨手續費幣別不明，歸屬待核對")
    base = fee if spot and ccy == iid.split("-")[0] else ZERO
    if base and abs(base) >= size:
        raise DemoBrokerError("現貨手續費與成交量不符")
    return (abs(fee) if not ccy or ccy == "USDT" else abs(fee) * px), base


def sum_demo_fills(rows: list[dict[str, Any]], iid: str, spec: InstrumentSpec) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    """Both ambiguous-submit and order-not-found recovery use the same fill accounting."""
    size = notional = cost = base = ZERO
    with localcontext(ACCOUNTING_CTX):
        for row in rows:
            qty = _dec(row.get("fillSz"))
            qty *= spec.ct_val if spec.inst_type == "SWAP" else ONE
            px = _dec(row.get("fillPx"))
            fee, delta = demo_fee(row, iid, px, qty)
            size += qty
            notional += qty * px
            cost += fee
            base += delta
        return size, notional / size if size > ZERO else ZERO, cost, base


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
    max_imbalance_pct: Decimal = D("5.0"),  # noqa: B008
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


class _SyncOwnerModule(types.ModuleType):
    """Notify registered facade listeners when live mutable module attributes change."""

    def __setattr__(self, name: str, value: object) -> None:
        super().__setattr__(name, value)
        if name in _SYNC_ATTRS:
            _notify_sync_attr(name, value, True)

    def __delattr__(self, name: str) -> None:
        super().__delattr__(name)
        if name in _SYNC_ATTRS:
            _notify_sync_attr(name, None, False)


sys.modules[__name__].__class__ = _SyncOwnerModule
