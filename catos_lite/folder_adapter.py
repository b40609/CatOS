"""Phase 3 Folder Strategy Adapter for ``catos_lite`` portfolio engine.

Bridges ``strategies/<id>/`` folder strategies (1H / 4H / 1D closed bars, pure Decimal)
into ``catos_lite``'s multi-strategy portfolio engine without touching the legacy single-coin
``demo_bot.py``:

  1. Frequency & closed-bar data contract (1H / 4H / 1D, strict closed-bar filtering,
     zero-gap continuity check, lookback <= 512).
  2. Fail-closed security & approval verification: raw-bytes SHA-256 check on both
     ``strategy.py`` and ``strategy.json`` plus AST allowlist audit (and ``approvals.jsonl``
     verification when ``require_approval=True``). Any mismatch or gap sets
     ``should_trade=False`` so callers NEVER pass an empty target list to ``reconcile_targets``.
  3. Virtual ``AccountView`` construction with persisted ``opened_at_ms`` pass-through
     (strictly forbidding entry-time inference from ``average_entry``).
  4. Translation from target contracts -> ``TargetAllocation`` (USDT notional) bounded by
     slot equity/leverage caps, single-coin cap, total short cap, and altcoin-short 10% cap.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from decimal import Context, Decimal, FloatOperation, ROUND_DOWN, ROUND_HALF_EVEN, localcontext
import hashlib
import json
from pathlib import Path
import time
from typing import Any, Callable
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .risk import apply_total_short_cap
from .shadow_data import check_bar_freshness
from .strategies import ALL_10_SWAPS, TargetAllocation
from .strategy_approval import (
    ISOLATED_SUBPROCESS_TIMEOUT_S,
    IsolatedStrategyError,
    MAX_MANIFEST_BYTES,
    MAX_SOURCE_BYTES,
    StrategyApprovalLedger,
    _ast_static_audit,
    _has_symlink_in_chain,
    run_isolated_strategy_subprocess,
)
from .tail_guard import apply_alt_short_cap, is_alt_swap

D = Decimal
ZERO = D("0")
ONE = D("1")
HUNDRED = D("100")

ACCOUNTING_CTX = Context(prec=50, rounding=ROUND_HALF_EVEN, Emin=-99, Emax=99)
ACCOUNTING_CTX.traps[FloatOperation] = True


@dataclass(frozen=True)
class ContractSpec:
    """Zero-coupling mirror of ``catos.research.ContractSpec``."""

    inst_id: str
    base_per_contract: Decimal
    tick_size: Decimal
    lot_size: Decimal
    min_size: Decimal


@dataclass(frozen=True)
class Candle:
    """Zero-coupling mirror of ``catos.research.Candle``."""

    open_time_ms: int
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    closed: bool = True


@dataclass(frozen=True)
class AccountView:
    """Zero-coupling mirror of ``catos.research.AccountView``."""

    time_ms: int
    position: Decimal
    average_entry: Decimal
    balance: Decimal
    realized_pnl: Decimal
    unrealized_pnl: Decimal
    equity: Decimal
    fees: Decimal
    funding_paid: Decimal


class _LiteStrategyBase:
    _contract_spec: ContractSpec | None = None

    @property
    def contract_spec(self) -> ContractSpec | None:
        return self._contract_spec

    @property
    def ready(self) -> bool:
        return True

    def update_indicators(self, bar: Candle) -> None:
        raise NotImplementedError

    def on_bar(self, bar: Candle, account: AccountView) -> Decimal | None:
        raise NotImplementedError

TIMEFRAME_MS: dict[str, int] = {
    "1h": 3_600_000,
    "4h": 14_400_000,
    "1d": 86_400_000,
}
OKX_BAR_PARAM: dict[str, str] = {
    "1h": "1H",
    "4h": "4H",
    "1d": "1Dutc",
}
MAX_LOOKBACK_BARS = 512
AUTHORIZED_10_SWAPS = frozenset(ALL_10_SWAPS)

# Default OKX USDT-SWAP contract specs (base asset units per contract = ctVal)
DEFAULT_SWAP_SPECS: dict[str, ContractSpec] = {
    "BTC-USDT-SWAP": ContractSpec("BTC-USDT-SWAP", D("0.01"), D("0.1"), D("0.01"), D("0.01")),
    "ETH-USDT-SWAP": ContractSpec("ETH-USDT-SWAP", D("0.1"), D("0.01"), D("0.01"), D("0.01")),
    "SOL-USDT-SWAP": ContractSpec("SOL-USDT-SWAP", D("1"), D("0.01"), D("0.01"), D("0.01")),
    "XRP-USDT-SWAP": ContractSpec("XRP-USDT-SWAP", D("100"), D("0.0001"), D("0.01"), D("0.01")),
    "DOGE-USDT-SWAP": ContractSpec("DOGE-USDT-SWAP", D("1000"), D("0.00001"), D("0.01"), D("0.01")),
    "ADA-USDT-SWAP": ContractSpec("ADA-USDT-SWAP", D("100"), D("0.0001"), D("0.01"), D("0.01")),
    "LINK-USDT-SWAP": ContractSpec("LINK-USDT-SWAP", D("1"), D("0.001"), D("0.01"), D("0.01")),
    "AVAX-USDT-SWAP": ContractSpec("AVAX-USDT-SWAP", D("1"), D("0.001"), D("0.01"), D("0.01")),
    "BNB-USDT-SWAP": ContractSpec("BNB-USDT-SWAP", D("0.01"), D("0.01"), D("0.01"), D("0.01")),
    "TRX-USDT-SWAP": ContractSpec("TRX-USDT-SWAP", D("1000"), D("0.00001"), D("0.01"), D("0.01")),
}


@dataclass(frozen=True)
class PortfolioAccountView(AccountView):
    """Backward-compatible AccountView carrying persisted virtual-subledger ``opened_at_ms``."""

    opened_at_ms: int | None = None


@dataclass(frozen=True)
class VirtualSlotPosition:
    """Virtual subledger state for one folder-strategy slot on one instrument."""

    contracts: Decimal = ZERO
    average_entry: Decimal = ZERO
    opened_at_ms: int | None = None
    balance: Decimal = D("1000")
    realized_pnl: Decimal = ZERO
    unrealized_pnl: Decimal = ZERO
    equity: Decimal = D("1000")
    fees: Decimal = ZERO
    funding_paid: Decimal = ZERO

    def to_account_view(self, time_ms: int, mark_price: Decimal, base_per_contract: Decimal) -> PortfolioAccountView:
        with localcontext(ACCOUNTING_CTX):
            if self.contracts != ZERO and self.average_entry > ZERO and mark_price > ZERO:
                upl = self.contracts * base_per_contract * (mark_price - self.average_entry)
            else:
                upl = ZERO
            eq = self.balance + upl
            return PortfolioAccountView(
                time_ms=int(time_ms),
                position=self.contracts,
                average_entry=self.average_entry if self.contracts != ZERO else ZERO,
                balance=self.balance,
                realized_pnl=self.realized_pnl,
                unrealized_pnl=upl,
                equity=eq,
                fees=self.fees,
                funding_paid=self.funding_paid,
                opened_at_ms=self.opened_at_ms if self.contracts != ZERO else None,
            )


def update_opened_at_ms(
    prev_qty: Decimal,
    new_qty: Decimal,
    prev_opened_at_ms: int | None,
    fill_time_ms: int,
) -> int | None:
    """Phase 3.2 invariant: track net-position entry timestamp strictly from subledger fills.

    - Flat -> None
    - 0 -> non-zero: set fill_time_ms
    - Sign flip (reversal through zero): set fill_time_ms
    - Same-direction add/trim: preserve prev_opened_at_ms (never infer from average_entry)
    """
    if new_qty == ZERO:
        return None
    if prev_qty == ZERO:
        return int(fill_time_ms)
    if (prev_qty > ZERO) != (new_qty > ZERO):
        return int(fill_time_ms)
    return int(prev_opened_at_ms) if prev_opened_at_ms is not None else int(fill_time_ms)


@dataclass(frozen=True)
class FolderSlotSpec:
    """Registration contract for mounting a ``strategies/<folder>/`` strategy into ``catos_lite``."""

    slot_id: str
    folder: str
    inst_id: str = "BTC-USDT-SWAP"
    timeframe: str = "4h"
    alloc_pct: Decimal = D("5")
    max_leverage: Decimal = D("1.0")
    quantity: Decimal = D("10")
    params: dict[str, int] = field(default_factory=dict)
    exec_mode: str = "TAKER"
    require_approval: bool = True
    pinned_source_sha256: str = ""
    pinned_manifest_sha256: str = ""
    gate_tier: str = "probe"  # "pass" | "weak" | "probe"

    def validate(self) -> list[str]:
        errs: list[str] = []
        if not self.slot_id or not self.folder:
            errs.append("slot_id 與 folder 不得為空。")
        if self.timeframe not in TIMEFRAME_MS:
            errs.append(f"不支援的週期：{self.timeframe}（僅支援 {sorted(TIMEFRAME_MS)}）。")
        if self.inst_id not in AUTHORIZED_10_SWAPS:
            errs.append(f"合約 {self.inst_id} 不在已授權 10 檔 USDT-SWAP 清單內。")
        if self.alloc_pct <= ZERO or self.alloc_pct > D("50"):
            errs.append("單一資料夾策略插槽資金占比須介於 0%（不含）至 50% 之間。")
        if self.gate_tier == "weak" and self.alloc_pct > D("5"):
            errs.append("WEAK 級策略單一插槽資金占比上限為 5.0% NAV。")
        if self.max_leverage <= ZERO or self.max_leverage > D("3"):
            errs.append("插槽最高槓桿須介於 0x（不含）至 3.0x 之間。")
        if self.quantity <= ZERO or self.quantity > D("1000000"):
            errs.append("quantity 須介於 0（不含）至 1,000,000 之間。")
        if self.exec_mode not in ("TAKER", "MAKER_CHASE"):
            errs.append(f"不支援的執行模式：{self.exec_mode}")
        return errs


@dataclass(frozen=True)
class FolderIntegrityReport:
    ok: bool
    reason: str
    folder: str
    strategy_id: str = ""
    version: str = ""
    entry_class: str = ""
    lookback: int = 0
    defaults: dict[str, int] = field(default_factory=dict)
    source_sha256: str = ""
    manifest_sha256: str = ""
    source_path: Path | None = None
    manifest_path: Path | None = None
    approval_id: str | None = None
    issues: tuple[str, ...] = ()
    source_bytes: bytes = field(default=b"", repr=False)


@dataclass(frozen=True)
class FolderEvaluationResult:
    ok: bool
    should_trade: bool
    status: str  # "ok" | "hold" | "blocked"
    reason: str
    slot_id: str
    inst_id: str
    timeframe: str
    bar_open_time_ms: int | None
    bar_close_time_ms: int | None
    mark_price: Decimal
    raw_target_contracts: Decimal | None
    effective_target_contracts: Decimal | None
    allocation: TargetAllocation | None
    source_sha256: str = ""
    manifest_sha256: str = ""
    notes: tuple[str, ...] = ()


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def verify_folder_slot_integrity(
    project_root: Path,
    slot: FolderSlotSpec,
    *,
    approval_ledger: StrategyApprovalLedger | None = None,
) -> FolderIntegrityReport:
    """Fail-closed raw-bytes SHA-256 + AST allowlist + optional approval ledger verification."""
    spec_errs = slot.validate()
    if spec_errs:
        return FolderIntegrityReport(
            ok=False,
            reason="invalid_slot_spec",
            folder=slot.folder,
            issues=tuple(spec_errs),
        )

    strat_base = project_root / "strategies"
    strat_root = strat_base.resolve()
    raw_strat_dir = strat_base / slot.folder
    if _has_symlink_in_chain(raw_strat_dir, strat_base):
        return FolderIntegrityReport(
            ok=False,
            reason="symlink_forbidden",
            folder=slot.folder,
            issues=("禁止使用符號連結。",),
        )
    strat_dir = raw_strat_dir.resolve()
    try:
        strat_dir.relative_to(strat_root)
    except ValueError:
        return FolderIntegrityReport(
            ok=False,
            reason="path_escape",
            folder=slot.folder,
            issues=("策略資料夾路徑逃逸。",),
        )
    if not strat_dir.is_dir():
        return FolderIntegrityReport(
            ok=False,
            reason="folder_missing",
            folder=slot.folder,
            issues=(f"找不到策略資料夾：{slot.folder}",),
        )

    manifest_path = strat_dir / "strategy.json"
    source_path = strat_dir / "strategy.py"
    if _has_symlink_in_chain(manifest_path, strat_root) or _has_symlink_in_chain(source_path, strat_root):
        return FolderIntegrityReport(
            ok=False,
            reason="symlink_forbidden",
            folder=slot.folder,
            issues=("禁止使用符號連結。",),
        )
    if not manifest_path.is_file() or not source_path.is_file():
        return FolderIntegrityReport(
            ok=False,
            reason="files_missing",
            folder=slot.folder,
            issues=("缺少 strategy.json 或 strategy.py。",),
        )

    try:
        with manifest_path.open("rb") as mfh:
            manifest_bytes = mfh.read(MAX_MANIFEST_BYTES + 1)
        with source_path.open("rb") as sfh:
            source_bytes = sfh.read(MAX_SOURCE_BYTES + 1)
    except OSError:
        return FolderIntegrityReport(
            ok=False,
            reason="files_missing",
            folder=slot.folder,
            issues=("無法讀取 strategy.json 或 strategy.py。",),
        )
    if len(manifest_bytes) > MAX_MANIFEST_BYTES or len(source_bytes) > MAX_SOURCE_BYTES:
        return FolderIntegrityReport(
            ok=False,
            reason="file_too_large",
            folder=slot.folder,
            issues=("策略設定檔或原始碼超過大小上限。",),
        )
    manifest_sha = _sha256_bytes(manifest_bytes)
    source_sha = _sha256_bytes(source_bytes)

    # Compared before anything is parsed: whatever an edit did to the files, the answer is "not what was registered".
    for name, pinned, actual, reason in (
        ("strategy.py", slot.pinned_source_sha256, source_sha, "source_hash_mismatch"),
        ("strategy.json", slot.pinned_manifest_sha256, manifest_sha, "manifest_hash_mismatch"),
    ):
        if pinned and actual != pinned:
            return FolderIntegrityReport(
                ok=False,
                reason=reason,
                folder=slot.folder,
                source_sha256=source_sha,
                manifest_sha256=manifest_sha,
                source_path=source_path,
                manifest_path=manifest_path,
                issues=(f"{name} 雜湊已變動（預期 {pinned[:12]}，實際 {actual[:12]}）。",),
            )

    try:
        manifest = json.loads(manifest_bytes.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        return FolderIntegrityReport(
            ok=False,
            reason="invalid_manifest",
            folder=slot.folder,
            issues=(f"strategy.json 解析失敗：{exc}",),
        )
    if not isinstance(manifest, dict):
        return FolderIntegrityReport(
            ok=False,
            reason="invalid_manifest",
            folder=slot.folder,
            issues=("strategy.json 必須為 JSON 物件。",),
        )

    strategy_id = str(manifest.get("strategy_id") or "")
    version = str(manifest.get("version") or "v1")
    raw_entry = manifest.get("entry")
    if raw_entry is not None and not isinstance(raw_entry, str):
        return FolderIntegrityReport(
            ok=False,
            reason="invalid_manifest",
            folder=slot.folder,
            issues=("strategy.json entry 必須為字串。",),
        )
    entry_class = str(raw_entry or "").split(":")[-1]
    if strategy_id != slot.folder:
        return FolderIntegrityReport(
            ok=False,
            reason="strategy_id_mismatch",
            folder=slot.folder,
            issues=(f"manifest strategy_id ({strategy_id}) 與資料夾名 ({slot.folder}) 不符。",),
        )

    raw_params = manifest.get("parameters")
    if raw_params is not None and not isinstance(raw_params, list):
        return FolderIntegrityReport(
            ok=False,
            reason="invalid_manifest",
            folder=slot.folder,
            issues=("strategy.json parameters 必須為陣列。",),
        )
    defaults: dict[str, int] = {}
    for p in raw_params or []:
        if not isinstance(p, dict):
            return FolderIntegrityReport(
                ok=False,
                reason="invalid_manifest",
                folder=slot.folder,
                issues=("strategy.json parameters 項目必須為 JSON 物件。",),
            )
        name = str(p.get("name") or "")
        if name and "default" in p:
            raw_default = p["default"]
            if isinstance(raw_default, bool):
                return FolderIntegrityReport(
                    ok=False,
                    reason="invalid_manifest",
                    folder=slot.folder,
                    issues=(f"strategy.json 參數 {name} 預設值不得為布林值。",),
                )
            try:
                defaults[name] = int(raw_default)
            except (TypeError, ValueError):
                return FolderIntegrityReport(
                    ok=False,
                    reason="invalid_manifest",
                    folder=slot.folder,
                    issues=(f"strategy.json 參數 {name} 預設值必須為整數。",),
                )
    effective_params = {**defaults, **slot.params}
    lb_field = manifest.get("lookback")
    if isinstance(lb_field, bool):
        return FolderIntegrityReport(
            ok=False,
            reason="invalid_manifest",
            folder=slot.folder,
            issues=("strategy.json lookback 不得為布林值。",),
        )
    if isinstance(lb_field, int):
        lookback = lb_field
    elif isinstance(lb_field, str) and lb_field in effective_params:
        try:
            lookback = int(effective_params[lb_field])
        except (TypeError, ValueError):
            return FolderIntegrityReport(
                ok=False,
                reason="invalid_manifest",
                folder=slot.folder,
                issues=("strategy.json lookback 指向的參數非整數。",),
            )
    elif lb_field is None:
        lookback = 60
    else:
        return FolderIntegrityReport(
            ok=False,
            reason="invalid_manifest",
            folder=slot.folder,
            issues=("strategy.json lookback 欄位無效。",),
        )
    if lookback < 1 or lookback > MAX_LOOKBACK_BARS:
        return FolderIntegrityReport(
            ok=False,
            reason="lookback_out_of_range",
            folder=slot.folder,
            issues=(f"lookback={lookback} 超出 Phase 3 允許範圍 [1, {MAX_LOOKBACK_BARS}]。",),
        )

    try:
        source_text = source_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return FolderIntegrityReport(
            ok=False,
            reason="invalid_source_encoding",
            folder=slot.folder,
            strategy_id=strategy_id,
            version=version,
            entry_class=entry_class,
            lookback=lookback,
            defaults=defaults,
            source_sha256=source_sha,
            manifest_sha256=manifest_sha,
            source_path=source_path,
            manifest_path=manifest_path,
            issues=("strategy.py 必須為有效 UTF-8 編碼。",),
        )

    ast_issues = _ast_static_audit(source_text)
    if ast_issues:
        return FolderIntegrityReport(
            ok=False,
            reason="ast_audit_failed",
            folder=slot.folder,
            strategy_id=strategy_id,
            version=version,
            entry_class=entry_class,
            lookback=lookback,
            defaults=defaults,
            source_sha256=source_sha,
            manifest_sha256=manifest_sha,
            source_path=source_path,
            manifest_path=manifest_path,
            issues=tuple(ast_issues),
        )

    approval_id: str | None = None
    if slot.require_approval:
        if approval_ledger is None:
            return FolderIntegrityReport(
                ok=False,
                reason="approval_ledger_missing",
                folder=slot.folder,
                strategy_id=strategy_id,
                source_sha256=source_sha,
                manifest_sha256=manifest_sha,
                issues=("缺少核准帳本，無法驗證資料夾策略核准狀態。",),
            )
        active, chain_ok = approval_ledger.active_approvals()
        if not chain_ok:
            return FolderIntegrityReport(
                ok=False,
                reason="approval_chain_corrupt",
                folder=slot.folder,
                strategy_id=strategy_id,
                source_sha256=source_sha,
                manifest_sha256=manifest_sha,
                issues=("核准雜湊鏈校驗未通過（可能遭竄改或毀損）。",),
            )
        rec = active.get(slot.folder)
        if not rec:
            return FolderIntegrityReport(
                ok=False,
                reason="approval_missing_or_revoked",
                folder=slot.folder,
                strategy_id=strategy_id,
                source_sha256=source_sha,
                manifest_sha256=manifest_sha,
                issues=(f"資料夾策略 {slot.folder} 尚未核准或已被撤銷。",),
            )
        if rec.get("source_sha256") != source_sha or rec.get("manifest_sha256") != manifest_sha:
            return FolderIntegrityReport(
                ok=False,
                reason="approval_hash_mismatch",
                folder=slot.folder,
                strategy_id=strategy_id,
                source_sha256=source_sha,
                manifest_sha256=manifest_sha,
                issues=("策略檔案內容與核准紀錄雜湊不符，請重新驗證並核准。",),
            )
        approval_id = str(rec.get("approval_id") or "")

    return FolderIntegrityReport(
        ok=True,
        reason="ok",
        folder=slot.folder,
        strategy_id=strategy_id,
        version=version,
        entry_class=entry_class,
        lookback=lookback,
        defaults=defaults,
        source_sha256=source_sha,
        manifest_sha256=manifest_sha,
        source_path=source_path,
        manifest_path=manifest_path,
        approval_id=approval_id,
        source_bytes=source_bytes,
    )


def validate_closed_candles(
    candles: list[Candle],
    *,
    timeframe: str,
    lookback: int,
    now_ms: int | None = None,
) -> tuple[bool, str, list[Candle]]:
    """Enforce closed-bar filtering, freshness, monotonic no-gap continuity, and lookback depth."""
    if timeframe not in TIMEFRAME_MS:
        return False, f"unsupported_timeframe:{timeframe}", []
    tf_ms = TIMEFRAME_MS[timeframe]
    cutoff = int(now_ms) if now_ms is not None else int(time.time() * 1000)

    closed_bars: list[Candle] = []
    for bar in candles:
        if not bar.closed:
            continue
        if bar.open_time_ms + tf_ms > cutoff:
            continue
        if bar.low <= ZERO or bar.open <= ZERO or bar.high <= ZERO or bar.close <= ZERO:
            return False, "invalid_non_positive_price", []
        if bar.high < max(bar.open, bar.close) or bar.low > min(bar.open, bar.close):
            return False, "invalid_ohlc_bounds", []
        closed_bars.append(bar)

    closed_bars.sort(key=lambda b: b.open_time_ms)
    # Deduplicate identical open_time_ms keeping latest parsed
    dedup: list[Candle] = []
    for bar in closed_bars:
        if dedup and dedup[-1].open_time_ms == bar.open_time_ms:
            dedup[-1] = bar
        else:
            dedup.append(bar)

    need = max(1, int(lookback))
    if len(dedup) < need:
        return False, f"insufficient_bars:{len(dedup)}<{need}", []

    stale = check_bar_freshness(dedup[-1].open_time_ms + tf_ms, tf_ms, cutoff)
    if stale is not None:
        return False, stale, []

    # Trim to bounded window (at most MAX_LOOKBACK_BARS)
    window = dedup[-min(len(dedup), max(need, min(MAX_LOOKBACK_BARS, need + 24))):]
    for prev, curr in zip(window, window[1:]):
        if curr.open_time_ms - prev.open_time_ms != tf_ms:
            return False, f"bar_gap:{prev.open_time_ms}->{curr.open_time_ms}", []

    return True, "ok", window


def load_local_archive_candles(
    data_dir: Path,
    inst_id: str,
    timeframe: str,
    *,
    limit: int = MAX_LOOKBACK_BARS,
    now_ms: int | None = None,
) -> list[Candle]:
    """Read local OKX 4H archive (``data/okx/btcdom-research``) as closed 4H or aggregated 1D Candles."""
    if timeframe not in ("4h", "1d"):
        return []
    cpath = data_dir / inst_id / "candles_4h.csv"
    if not cpath.is_file():
        return []
    raw_4h: list[Candle] = []
    with cpath.open("r", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            ot = int(row["open_time_ms"])
            if now_ms is not None and ot + TIMEFRAME_MS["4h"] > now_ms:
                continue
            raw_4h.append(
                Candle(
                    open_time_ms=ot,
                    open=D(row["open"]),
                    high=D(row["high"]),
                    low=D(row["low"]),
                    close=D(row["close"]),
                    closed=True,
                )
            )
    raw_4h.sort(key=lambda b: b.open_time_ms)
    if timeframe == "4h":
        return raw_4h[-max(1, min(limit, MAX_LOOKBACK_BARS)):]

    # Aggregate complete 6x4H UTC days into 1D closed bars
    day_ms = TIMEFRAME_MS["1d"]
    buckets: dict[int, list[Candle]] = {}
    for bar in raw_4h:
        d0 = (bar.open_time_ms // day_ms) * day_ms
        buckets.setdefault(d0, []).append(bar)
    out_1d: list[Candle] = []
    for d0 in sorted(buckets):
        pts = buckets[d0]
        if len(pts) < 6:
            continue
        if now_ms is not None and d0 + day_ms > now_ms:
            continue
        out_1d.append(
            Candle(
                open_time_ms=d0,
                open=pts[0].open,
                high=max(p.high for p in pts),
                low=min(p.low for p in pts),
                close=pts[-1].close,
                closed=True,
            )
        )
    return out_1d[-max(1, min(limit, MAX_LOOKBACK_BARS)):]


def fetch_okx_public_candles(
    inst_id: str,
    timeframe: str,
    *,
    limit: int = 120,
    now_ms: int | None = None,
    fetcher: Callable[[str], dict[str, Any]] | None = None,
    timeout_s: float = 8.0,
) -> list[Candle]:
    """Fetch closed 1H/4H/1Dutc candles from OKX public read-only ``/api/v5/market/candles``."""
    if timeframe not in OKX_BAR_PARAM:
        raise ValueError(f"unsupported timeframe: {timeframe}")
    bar_param = OKX_BAR_PARAM[timeframe]
    tf_ms = TIMEFRAME_MS[timeframe]
    cutoff = int(now_ms) if now_ms is not None else int(time.time() * 1000)
    want = max(1, min(int(limit), MAX_LOOKBACK_BARS))

    def _default_fetch(url: str) -> dict[str, Any]:
        req = Request(url, headers={"Accept": "application/json", "User-Agent": "CatOS-FolderAdapter/1.0"})
        with urlopen(req, timeout=timeout_s) as resp:  # noqa: S310 - fixed OKX HTTPS public endpoint
            return json.loads(resp.read().decode("utf-8"))

    fn = fetcher or _default_fetch
    collected: dict[int, Candle] = {}
    after_ts: str | None = None
    pages = 0
    while len(collected) < want and pages < 6:
        params: dict[str, str] = {
            "instId": inst_id,
            "bar": bar_param,
            "limit": str(min(100, want - len(collected) + 2)),
        }
        if after_ts is not None:
            params["after"] = after_ts
        url = f"https://www.okx.com/api/v5/market/candles?{urlencode(params)}"
        payload = fn(url)
        rows = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(rows, list) or not rows:
            break
        oldest: int | None = None
        for row in rows:
            if not isinstance(row, (list, tuple)) or len(row) < 5:
                continue
            ot = int(row[0])
            oldest = ot if oldest is None else min(oldest, ot)
            confirm = str(row[8]) if len(row) > 8 else "1"
            if confirm != "1" or ot + tf_ms > cutoff:
                continue
            collected[ot] = Candle(
                open_time_ms=ot,
                open=D(str(row[1])),
                high=D(str(row[2])),
                low=D(str(row[3])),
                close=D(str(row[4])),
                closed=True,
            )
        if oldest is None:
            break
        after_ts = str(oldest)
        pages += 1
        if len(rows) < 2:
            break

    bars = [collected[k] for k in sorted(collected)]
    return bars[-want:]


def _evaluate_in_isolated_subprocess(
    report: FolderIntegrityReport,
    slot: FolderSlotSpec,
    closed_bars: list[Candle],
    acct_view: PortfolioAccountView,
    contract_spec: ContractSpec,
) -> tuple[str, Decimal | None]:
    """Run verified strategy source bytes inside the shared scrubbed `-I -S -B` child subprocess.

    Never imports from disk and never reads ``__pycache__/*.pyc``: compiles only the exact
    ``report.source_bytes`` whose SHA-256 and AST passed ``verify_folder_slot_integrity``.
    """
    if not report.source_bytes:
        raise IsolatedStrategyError("missing_verified_source", "缺少已驗證雜湊的策略位元組")
    source_text = report.source_bytes.decode("utf-8")
    effective_params = {**report.defaults, **slot.params}
    payload = {
        "mode": "evaluate",
        "source_text": source_text,
        "expected_source_sha256": report.source_sha256,
        "source_filename": f"strategies/{report.folder}/strategy.py",
        "entry_name": report.entry_class,
        "params": effective_params,
        "quantity": str(slot.quantity),
        "contract_spec": {
            "inst_id": contract_spec.inst_id,
            "base_per_contract": str(contract_spec.base_per_contract),
            "tick_size": str(contract_spec.tick_size),
            "lot_size": str(contract_spec.lot_size),
            "min_size": str(contract_spec.min_size),
        },
        "candles": [
            [b.open_time_ms, str(b.open), str(b.high), str(b.low), str(b.close)]
            for b in closed_bars
        ],
        "account_view": {
            "time_ms": acct_view.time_ms,
            "position": str(acct_view.position),
            "average_entry": str(acct_view.average_entry),
            "balance": str(acct_view.balance),
            "realized_pnl": str(acct_view.realized_pnl),
            "unrealized_pnl": str(acct_view.unrealized_pnl),
            "equity": str(acct_view.equity),
            "fees": str(acct_view.fees),
            "funding_paid": str(acct_view.funding_paid),
            "opened_at_ms": acct_view.opened_at_ms,
        },
    }
    reply = run_isolated_strategy_subprocess(payload, timeout_s=ISOLATED_SUBPROCESS_TIMEOUT_S)
    if not isinstance(reply, dict) or "status" not in reply or "target" not in reply:
        raise IsolatedStrategyError("strategy_protocol_error", "子行程回傳缺少必要欄位 status 或 target")
    status = reply["status"]
    raw_val = reply["target"]
    if status == "not_ready":
        if raw_val is not None:
            raise IsolatedStrategyError("strategy_protocol_error", "not_ready 狀態下 target 必須為 None")
        return "not_ready", None
    if status == "invalid_target_type":
        if raw_val is not None:
            raise IsolatedStrategyError("strategy_protocol_error", "invalid_target_type 狀態下 target 必須為 None")
        return "invalid_target_type", None
    if status != "ok":
        raise IsolatedStrategyError("strategy_protocol_error", f"未知子行程狀態：{status}")
    if raw_val is None:
        return "ok", None
    if not isinstance(raw_val, str) or not raw_val:
        raise IsolatedStrategyError("strategy_protocol_error", f"無效目標張數型別：{type(raw_val).__name__}")
    try:
        dec = D(raw_val)
    except Exception as exc:  # noqa: BLE001
        raise IsolatedStrategyError("strategy_protocol_error", f"無效目標張數：{raw_val}") from exc
    if not dec.is_finite():
        return "invalid_target_type", None
    return "ok", dec


def evaluate_folder_slot(
    project_root: Path,
    slot: FolderSlotSpec,
    *,
    candles: list[Candle],
    position: VirtualSlotPosition,
    portfolio_equity_usdt: Decimal,
    now_ms: int | None = None,
    approval_ledger: StrategyApprovalLedger | None = None,
    contract_spec: ContractSpec | None = None,
) -> FolderEvaluationResult:
    """Evaluate one folder strategy slot on closed bars and translate to ``TargetAllocation``.

    Fail-closed guarantee: any integrity error, approval revocation, bar gap, TOCTOU file swap,
    or isolated-subprocess error returns ``should_trade=False`` and ``allocation=None`` so the
    portfolio reconciler never treats an error as a zero-target flatten command.
    """
    report = verify_folder_slot_integrity(project_root, slot, approval_ledger=approval_ledger)
    if not report.ok:
        return FolderEvaluationResult(
            ok=False,
            should_trade=False,
            status="blocked",
            reason=report.reason,
            slot_id=slot.slot_id,
            inst_id=slot.inst_id,
            timeframe=slot.timeframe,
            bar_open_time_ms=None,
            bar_close_time_ms=None,
            mark_price=ZERO,
            raw_target_contracts=None,
            effective_target_contracts=None,
            allocation=None,
            source_sha256=report.source_sha256,
            manifest_sha256=report.manifest_sha256,
            notes=report.issues,
        )

    bars_ok, bars_reason, closed_bars = validate_closed_candles(
        candles,
        timeframe=slot.timeframe,
        lookback=report.lookback,
        now_ms=now_ms,
    )
    if not bars_ok:
        return FolderEvaluationResult(
            ok=False,
            should_trade=False,
            status="blocked",
            reason=bars_reason,
            slot_id=slot.slot_id,
            inst_id=slot.inst_id,
            timeframe=slot.timeframe,
            bar_open_time_ms=None,
            bar_close_time_ms=None,
            mark_price=ZERO,
            raw_target_contracts=None,
            effective_target_contracts=None,
            allocation=None,
            source_sha256=report.source_sha256,
            manifest_sha256=report.manifest_sha256,
            notes=(f"K 線契約驗證失敗：{bars_reason}",),
        )

    spec = contract_spec or DEFAULT_SWAP_SPECS.get(slot.inst_id)
    if spec is None:
        return FolderEvaluationResult(
            ok=False,
            should_trade=False,
            status="blocked",
            reason="missing_contract_spec",
            slot_id=slot.slot_id,
            inst_id=slot.inst_id,
            timeframe=slot.timeframe,
            bar_open_time_ms=None,
            bar_close_time_ms=None,
            mark_price=ZERO,
            raw_target_contracts=None,
            effective_target_contracts=None,
            allocation=None,
            source_sha256=report.source_sha256,
            manifest_sha256=report.manifest_sha256,
            notes=(f"缺少合約規格：{slot.inst_id}",),
        )

    tf_ms = TIMEFRAME_MS[slot.timeframe]
    last_bar = closed_bars[-1]
    close_ms = last_bar.open_time_ms + tf_ms
    mark_price = last_bar.close
    notes: list[str] = []

    try:
        with localcontext(ACCOUNTING_CTX):
            acct_view = position.to_account_view(close_ms, mark_price, spec.base_per_contract)
        iso_status, raw_target = _evaluate_in_isolated_subprocess(report, slot, closed_bars, acct_view, spec)
    except IsolatedStrategyError as exc:
        reason = "strategy_timeout" if exc.code == "strategy_timeout" else "strategy_runtime_error"
        return FolderEvaluationResult(
            ok=False,
            should_trade=False,
            status="blocked",
            reason=reason,
            slot_id=slot.slot_id,
            inst_id=slot.inst_id,
            timeframe=slot.timeframe,
            bar_open_time_ms=last_bar.open_time_ms,
            bar_close_time_ms=close_ms,
            mark_price=mark_price,
            raw_target_contracts=None,
            effective_target_contracts=None,
            allocation=None,
            source_sha256=report.source_sha256,
            manifest_sha256=report.manifest_sha256,
            notes=(f"隔離子行程執行異常：{exc}",),
        )
    except Exception as exc:  # noqa: BLE001 - isolate unexpected evaluation errors fail-closed
        return FolderEvaluationResult(
            ok=False,
            should_trade=False,
            status="blocked",
            reason="strategy_runtime_error",
            slot_id=slot.slot_id,
            inst_id=slot.inst_id,
            timeframe=slot.timeframe,
            bar_open_time_ms=last_bar.open_time_ms,
            bar_close_time_ms=close_ms,
            mark_price=mark_price,
            raw_target_contracts=None,
            effective_target_contracts=None,
            allocation=None,
            source_sha256=report.source_sha256,
            manifest_sha256=report.manifest_sha256,
            notes=(f"策略執行異常：{type(exc).__name__}: {exc}",),
        )

    # Post-execution TOCTOU check: confirm on-disk files and approval did not change during execution.
    post_report = verify_folder_slot_integrity(project_root, slot, approval_ledger=approval_ledger)
    if (
        not post_report.ok
        or post_report.source_sha256 != report.source_sha256
        or post_report.manifest_sha256 != report.manifest_sha256
    ):
        return FolderEvaluationResult(
            ok=False,
            should_trade=False,
            status="blocked",
            reason="source_changed_during_execution",
            slot_id=slot.slot_id,
            inst_id=slot.inst_id,
            timeframe=slot.timeframe,
            bar_open_time_ms=last_bar.open_time_ms,
            bar_close_time_ms=close_ms,
            mark_price=mark_price,
            raw_target_contracts=None,
            effective_target_contracts=None,
            allocation=None,
            source_sha256=report.source_sha256,
            manifest_sha256=report.manifest_sha256,
            notes=("策略檔案或核准狀態在執行期間發生變動（TOCTOU），已拒絕本次結果。",),
        )

    if iso_status == "not_ready":
        return FolderEvaluationResult(
            ok=False,
            should_trade=False,
            status="blocked",
            reason="strategy_not_ready",
            slot_id=slot.slot_id,
            inst_id=slot.inst_id,
            timeframe=slot.timeframe,
            bar_open_time_ms=last_bar.open_time_ms,
            bar_close_time_ms=close_ms,
            mark_price=mark_price,
            raw_target_contracts=None,
            effective_target_contracts=None,
            allocation=None,
            source_sha256=report.source_sha256,
            manifest_sha256=report.manifest_sha256,
            notes=("預熱完畢後策略 ready 仍為 False。",),
        )

    if iso_status == "invalid_target_type":
        return FolderEvaluationResult(
            ok=False,
            should_trade=False,
            status="blocked",
            reason="invalid_target_type",
            slot_id=slot.slot_id,
            inst_id=slot.inst_id,
            timeframe=slot.timeframe,
            bar_open_time_ms=last_bar.open_time_ms,
            bar_close_time_ms=close_ms,
            mark_price=mark_price,
            raw_target_contracts=None,
            effective_target_contracts=None,
            allocation=None,
            source_sha256=report.source_sha256,
            manifest_sha256=report.manifest_sha256,
            notes=("策略必須回傳有限 Decimal 或 None。",),
        )

    with localcontext(ACCOUNTING_CTX):
        if raw_target is None:
            keep_notional = round(position.contracts * spec.base_per_contract * mark_price, 2)
            return FolderEvaluationResult(
                ok=True,
                should_trade=True,
                status="hold",
                reason="hold_existing",
                slot_id=slot.slot_id,
                inst_id=slot.inst_id,
                timeframe=slot.timeframe,
                bar_open_time_ms=last_bar.open_time_ms,
                bar_close_time_ms=close_ms,
                mark_price=mark_price,
                raw_target_contracts=None,
                effective_target_contracts=position.contracts,
                allocation=TargetAllocation(
                    inst_id=slot.inst_id,
                    target_notional_usdt=keep_notional,
                    exec_mode=slot.exec_mode,
                    strategy_id=slot.slot_id,
                    note=f"tf={slot.timeframe} hold contracts={position.contracts}",
                ),
                source_sha256=report.source_sha256,
                manifest_sha256=report.manifest_sha256,
                notes=("策略回傳 None，維持既有虛擬部位。",),
            )

        if not isinstance(raw_target, Decimal) or not raw_target.is_finite():
            return FolderEvaluationResult(
                ok=False,
                should_trade=False,
                status="blocked",
                reason="invalid_target_type",
                slot_id=slot.slot_id,
                inst_id=slot.inst_id,
                timeframe=slot.timeframe,
                bar_open_time_ms=last_bar.open_time_ms,
                bar_close_time_ms=close_ms,
                mark_price=mark_price,
                raw_target_contracts=None,
                effective_target_contracts=None,
                allocation=None,
                source_sha256=report.source_sha256,
                manifest_sha256=report.manifest_sha256,
                notes=("策略必須回傳有限 Decimal 或 None。",),
            )

        clamped_contracts = max(-slot.quantity, min(slot.quantity, raw_target))
        if clamped_contracts != raw_target:
            notes.append(f"目標張數 {raw_target} 超出槽位上限 ±{slot.quantity}，已夾擠。")

        unit_notional = spec.base_per_contract * mark_price
        raw_notional = clamped_contracts * unit_notional
        slot_budget = portfolio_equity_usdt * (slot.alloc_pct / HUNDRED)
        max_notional = slot_budget * slot.max_leverage
        if max_notional > ZERO and abs(raw_notional) > max_notional:
            sign = ONE if raw_notional > ZERO else -ONE
            capped_contracts = (max_notional / unit_notional).quantize(spec.lot_size, rounding=ROUND_DOWN)
            clamped_contracts = sign * capped_contracts
            raw_notional = clamped_contracts * unit_notional
            notes.append(f"名目金額超出槽位槓桿上限 {round(max_notional, 2)} U，已縮放至 {clamped_contracts} 張。")

        target_notional = round(raw_notional, 2)
        return FolderEvaluationResult(
            ok=True,
            should_trade=True,
            status="ok",
            reason="ok",
            slot_id=slot.slot_id,
            inst_id=slot.inst_id,
            timeframe=slot.timeframe,
            bar_open_time_ms=last_bar.open_time_ms,
            bar_close_time_ms=close_ms,
            mark_price=mark_price,
            raw_target_contracts=raw_target,
            effective_target_contracts=clamped_contracts,
            allocation=TargetAllocation(
                inst_id=slot.inst_id,
                target_notional_usdt=target_notional,
                exec_mode=slot.exec_mode,
                strategy_id=slot.slot_id,
                note=f"tf={slot.timeframe} contracts={clamped_contracts} sha={report.source_sha256[:8]}",
            ),
            source_sha256=report.source_sha256,
            manifest_sha256=report.manifest_sha256,
            notes=tuple(notes),
        )


def apply_folder_risk_boundary(
    virtual_targets: dict[str, dict[str, Decimal]],
    *,
    equity_usdt: Decimal,
    single_coin_cap_pct: Decimal = D("25"),
    max_total_short_pct: Decimal = D("35"),
    alt_short_cap_pct: Decimal = D("10"),
    tail_restricted_insts: frozenset[str] = frozenset(),
    scalable_sids: frozenset[str] | None = None,
) -> tuple[dict[str, dict[str, Decimal]], list[str]]:
    """Apply unified catos_lite portfolio risk caps to a map of ``{slot_id: {inst_id: notional}}``."""
    out: dict[str, dict[str, Decimal]] = {sid: dict(legs) for sid, legs in virtual_targets.items()}
    notes: list[str] = []
    if equity_usdt <= ZERO:
        return out, notes

    with localcontext(ACCOUNTING_CTX):
        sids = list(out.keys())
        can = set(sids) if scalable_sids is None else (set(sids) & set(scalable_sids))

        # 1. Single-coin net cap across all slots
        coin_cap = equity_usdt * (single_coin_cap_pct / HUNDRED)
        if coin_cap > ZERO:
            all_syms = sorted({sym for legs in out.values() for sym in legs})
            for sym in all_syms:
                run_sum = sum((out[sid].get(sym, ZERO) for sid in sids if sid in can), ZERO)
                frozen_sum = sum((out[sid].get(sym, ZERO) for sid in sids if sid not in can), ZERO)
                net = run_sum + frozen_sum
                if abs(net) <= coin_cap or run_sum == ZERO:
                    continue
                sign = ONE if net > ZERO else -ONE
                k = max(ZERO, min(ONE, (sign * coin_cap - frozen_sum) / run_sum))
                for sid in can:
                    if sym in out[sid]:
                        out[sid][sym] = round(out[sid][sym] * k, 2)
                notes.append(f"{sym} 單幣淨上限 {single_coin_cap_pct}% 已壓帽")

        # 2. Reuse catos_lite altcoin short hard cap (<= 10% NAV) & total short cap
        # Note: risk.apply_total_short_cap / tail_guard.apply_alt_short_cap filter on DIRECTIONAL_STRATEGY_IDS,
        # so we apply the same exact caps across dynamic folder slot IDs directly here while keeping parity.
        alt_cap = equity_usdt * (alt_short_cap_pct / HUNDRED)
        if alt_cap > ZERO:
            alt_syms = sorted({sym for legs in out.values() for sym in legs if is_alt_swap(sym)})
            for sym in alt_syms:
                net = sum((out[sid].get(sym, ZERO) for sid in sids), ZERO)
                if net >= ZERO or abs(net) <= alt_cap:
                    continue
                movable_short = sum((out[sid].get(sym, ZERO) for sid in can if out[sid].get(sym, ZERO) < ZERO), ZERO)
                if movable_short == ZERO:
                    continue
                fixed_net = net - movable_short
                allow_short = max(ZERO, alt_cap + fixed_net)
                k = max(ZERO, min(ONE, allow_short / abs(movable_short)))
                for sid in can:
                    v = out[sid].get(sym, ZERO)
                    if v < ZERO:
                        out[sid][sym] = (v * k).quantize(D("0.01"), rounding=ROUND_DOWN)
                notes.append(f"{sym} 山寨單幣空頭硬上限 {alt_short_cap_pct}% 已壓帽")

        # 3. Total short cap across all slots
        short_cap = equity_usdt * (max_total_short_pct / HUNDRED)
        if short_cap > ZERO:
            nets: dict[str, Decimal] = {}
            for sid in sids:
                for sym, v in out[sid].items():
                    nets[sym] = nets.get(sym, ZERO) + v
            short_syms = [s for s, n in nets.items() if n < ZERO]
            total_short = sum((-nets[s] for s in short_syms), ZERO)
            if total_short > short_cap:
                movable = {
                    s: sum((out[sid].get(s, ZERO) for sid in can if out[sid].get(s, ZERO) < ZERO), ZERO)
                    for s in short_syms
                }
                if any(v < ZERO for v in movable.values()):
                    lo, hi = ZERO, ONE
                    for _ in range(80):
                        mid = (lo + hi) / D("2")
                        tot = sum(
                            (max(ZERO, -(nets[s] - movable[s] + mid * movable[s])) for s in short_syms),
                            ZERO,
                        )
                        if tot <= short_cap:
                            lo = mid
                        else:
                            hi = mid
                    for s in short_syms:
                        for sid in can:
                            v = out[sid].get(s, ZERO)
                            if v < ZERO:
                                out[sid][s] = (v * lo).quantize(D("0.01"), rounding=ROUND_DOWN)
                    notes.append(f"全組合總空頭上限 {max_total_short_pct}% 已等比壓縮")

        # 4. TAIL_RESTRICTED altcoin short exits (reduce-only green lane)
        for sym in sorted(tail_restricted_insts):
            if not is_alt_swap(sym):
                continue
            for sid in can:
                if out[sid].get(sym, ZERO) < ZERO:
                    out[sid].pop(sym, None)
                    notes.append(f"{sym} TAIL_RESTRICTED 強制退出山寨空頭")

        # Also invoke canonical helpers for built-in directional keys when present
        apply_total_short_cap(out, short_cap, scalable=frozenset(can))
        apply_alt_short_cap(out, alt_cap, scalable=frozenset(can))

        out = {sid: {k: v for k, v in legs.items() if v != ZERO} for sid, legs in out.items()}
    return out, notes
