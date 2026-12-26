"""Comprehensive offline Decimal backtest matrix:
  1. Matrix A: BTC across all 5 timeframes (5m / 15m / 1H / 4H / 1D) x 9 strategies x 5 execution modes
     (taker, maker_ideal, maker_limit, maker_entry_taker_exit, maker_chase) with full real OKX funding
     and direct Adverse Selection measurement (filled vs missed forward-5-bar return gap).
  2. Matrix B: 10 major OKX USDT-SWAP coins x 10 strategies (1D & 4H) x 3 execution modes
     (taker, maker_ideal, maker_limit) over common 4Y window (2023-01-01 .. 2026-12-01) with real funding.
  3. Matrix C: 10-coin Cross-Sectional Momentum upgraded with 7-Tranche Overlapping Staggered Rebalance
     (vs 7 single-weekday phases) + BTC Spot-Perp Carry under Taker / Ideal Maker / Limit Maker / Maker-Chase.
  4. Matrix D: 10-coin 5-year real perpetual funding rate breakdown (per-year yield, positive month ratio,
     worst 30D negative funding streak; clearly labeled as perp-only funding benchmark for non-BTC coins).

Zero modifications to catos/ core; strict Decimal arithmetic with FloatOperation trapped.
"""

from __future__ import annotations

import argparse
from collections import deque
import csv
from datetime import datetime, timezone
from decimal import (
    Context, Decimal, FloatOperation, ROUND_CEILING, ROUND_DOWN, ROUND_FLOOR,
    ROUND_HALF_EVEN, localcontext,
)
import hashlib
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from catos import research, research_daily, research_donchian, research_intraday, research_robustness  # noqa: E402
from catos_lite.strategy_approval import (  # noqa: E402
    _ast_static_audit,
    inspect_strategy_folder,
    run_isolated_strategy_subprocess,
)
from tools import btcdom_backtest as bb  # noqa: E402
from tools import core_engines_eval as ce  # noqa: E402

D = Decimal
ZERO = D("0")
ONE = D("1")
TWO = D("2")
HUNDRED = D("100")
BPS = D("10000")
DAY_MS = 86_400_000
BAR_4H_MS = 14_400_000
INITIAL_BALANCE = D("10000")

# Fee & slippage schedule (OKX LV1 regular user perpetual swap rates)
TAKER_FEE = D("0.0005")        # 5 bps
TAKER_SLIP_BPS = D("2")        # 2 bps
MAKER_FEE = D("0.0002")        # 2 bps (OKX LV1 Maker; negative rebate only starts at VIP6+)
MAKER_SLIP_BPS = ZERO          # 0 bps
VIP_ZERO_FEE = ZERO            # Reference sensitivity: 0 bps Maker (VIP4+ tier)

PERP_MMR = D("0.005")          # Conservative cross maintenance margin check
COMMON_START_MS = ce.COMMON_START_MS
FULL_START_MS = ce.FULL_START_MS
ALL_10_SWAPS = ce.ALL_10_SWAPS
FULL_9_SWAPS = ce.FULL_9_SWAPS

ACCOUNTING_CTX = Context(prec=50, rounding=ROUND_HALF_EVEN, Emin=-99, Emax=99)
ACCOUNTING_CTX.traps[FloatOperation] = True


# ---------------------------------------------------------------------------
# Pinned Reference Folder Strategies (NEVER executed at import time or in host process)
# ---------------------------------------------------------------------------

PINNED_BENCHMARK_STRATEGIES: dict[str, dict[str, str]] = {
    "core-tsmom-1d": {
        "entry": "CoreTsmom1D",
        "source_sha256": "53d24bc9ff042c95cc6d20a1bda9b89141f2ed12b3dc32075aab1bf56e84032c",
        "manifest_sha256": "75643a51a038e10d13b0902c306ab894c99745713711b35c569493c06016cf41",
    },
    "example-rsi-reversion": {
        "entry": "RsiReversion",
        "source_sha256": "fa8602ee5eccdbd63748fcf8e3b30308e2f0bf9d52ef4c351fb35eeebf3b261d",
        "manifest_sha256": "83a434bac66f410c35b1897e338d211f36b4d76ff3e751fe6dd6dfa99a85ca99",
    },
    "example-dual-thrust": {
        "entry": "DualThrust",
        "source_sha256": "883bce6848e54eac76fc50a95c913928b6e2692f5f3d8d246d3107ebe6dcc44c",
        "manifest_sha256": "76afa4a1759bac68a8a32365e36c26c03fba140598c27c782dfce61376319b90",
    },
    "example-vol-rebalance": {
        "entry": "VolTargetRebalance",
        "source_sha256": "5b32902563d999668a86ff090279a4faa902bb2938e91a47d31961ca6d624a82",
        "manifest_sha256": "3b24a0827f4415ced19b30f37bbd2058928b79d4390d1a53a58b7057b905c277",
    },
    "example-sma-cross": {
        "entry": "SmaCross",
        "source_sha256": "b7b9151a3076bc1fdd4da42603060ef6868f7e1c74731bace9bf5c0f506bfbaf",
        "manifest_sha256": "5d173e50bf720c33bdddab23315b83cccfebf8158d7a84649d462d47f134e940",
    },
}


def run_folder_strategy_signals_isolated(
    folder_name: str,
    bars: list[research.Candle],
    *,
    params: dict[str, int],
    quantity: Decimal,
    step_ms: int = 3_600_000,
    equity: Decimal = INITIAL_BALANCE,
    average_entry_when_pos: Decimal = HUNDRED,
    project_root: Path = ROOT,
) -> tuple[list[bool], list[Decimal | None]]:
    """Run a hash-pinned reference folder strategy inside the isolated `-I -S -B -X utf8` child process.

    Verifies exact pinned SHA-256 of both `strategy.py` and `strategy.json` and runs static AST
    allowlist auditing before piping raw UTF-8 source bytes into the child subprocess (never
    executes strategy files in the host process and never reads `__pycache__/*.pyc`).
    """
    pinned = PINNED_BENCHMARK_STRATEGIES.get(folder_name)
    if pinned is None:
        raise ValueError(f"unpinned_benchmark_strategy:{folder_name}")
    snap = inspect_strategy_folder(project_root, folder_name)
    if not snap.get("ok"):
        raise ValueError(f"strategy_folder_unreadable:{snap.get('error')}")
    if snap["source_sha256"] != pinned["source_sha256"] or snap["manifest_sha256"] != pinned["manifest_sha256"]:
        raise ValueError(f"pinned_benchmark_hash_mismatch:{folder_name}")
    source_bytes: bytes = snap["source_bytes"]
    source_text = source_bytes.decode("utf-8")
    issues = _ast_static_audit(source_text)
    if issues:
        raise ValueError(f"pinned_benchmark_ast_failed:{issues[0]}")
    res = run_isolated_strategy_subprocess(
        {
            "mode": "sequence",
            "source_text": source_text,
            "expected_source_sha256": pinned["source_sha256"],
            "source_filename": f"strategies/{folder_name}/strategy.py",
            "entry_name": pinned["entry"],
            "params": dict(params),
            "quantity": str(quantity),
            "step_ms": int(step_ms),
            "equity": str(equity),
            "average_entry_when_pos": str(average_entry_when_pos),
            "candles": [
                [b.open_time_ms, str(b.open), str(b.high), str(b.low), str(b.close)]
                for b in bars
            ],
        }
    )
    # Post-execution TOCTOU check on pinned files
    post = inspect_strategy_folder(project_root, folder_name)
    if (
        not post.get("ok")
        or post["source_sha256"] != pinned["source_sha256"]
        or post["manifest_sha256"] != pinned["manifest_sha256"]
        or hashlib.sha256(source_bytes).hexdigest() != pinned["source_sha256"]
    ):
        raise ValueError(f"pinned_benchmark_changed_during_run:{folder_name}")
    ready_flags = list(res["ready_flags"])
    targets = [None if t is None else D(t) for t in res["targets"]]
    return ready_flags, targets


# ---------------------------------------------------------------------------
# Fast Exact-Decimal Equivalents for Offline Matrix Benchmarks
# (Unit-tested via isolated subprocess to produce bit-identical signals vs strategies/*/strategy.py)
# ---------------------------------------------------------------------------

class FastDualThrust(research.Strategy):
    """Exact Decimal equivalent of strategies/example-dual-thrust."""

    def __init__(self, range_bars: int, k_bps: int, quantity: Decimal):
        self.bars: deque[research.Candle] = deque(maxlen=range_bars)
        self.k = D(k_bps) / BPS
        self.quantity = quantity

    def update_indicators(self, bar: research.Candle) -> None:
        self.bars.append(bar)

    @property
    def ready(self) -> bool:
        return len(self.bars) == self.bars.maxlen

    def on_bar(self, bar: research.Candle, account: research.AccountView) -> Decimal | None:
        prior = list(self.bars)[:-1]
        if not prior:
            return None
        hh = max(item.high for item in prior)
        ll = min(item.low for item in prior)
        hc = max(item.close for item in prior)
        lc = min(item.close for item in prior)
        span = max(hh - lc, hc - ll)
        if span <= ZERO:
            return None
        offset = span * self.k
        upper = bar.open + offset
        lower = bar.open - offset
        if bar.close > upper:
            return self.quantity
        if bar.close < lower:
            return -self.quantity
        return None


class FastCoreTsmom1D(research.Strategy):
    """Exact Decimal equivalent of strategies/core-tsmom-1d."""

    _THREE = D("3")
    _DAYS_PER_YEAR = D("365")
    _CONTRACT_BTC = D("0.01")
    _REBALANCE_BAND = D("0.20")

    def __init__(
        self,
        fast_days: int,
        mid_days: int,
        slow_bars: int,
        vol_days: int,
        target_vol_pct: int,
        max_lev_pct: int,
        quantity: Decimal,
    ):
        self.fast_days = fast_days
        self.mid_days = mid_days
        self.slow_bars = slow_bars
        self.vol_days = vol_days
        self.target_vol = D(target_vol_pct) / HUNDRED
        self.max_lev = D(max_lev_pct) / HUNDRED
        self.quantity = quantity
        self.closes: deque[Decimal] = deque(maxlen=slow_bars)

    def update_indicators(self, bar: research.Candle) -> None:
        self.closes.append(bar.close)

    @property
    def ready(self) -> bool:
        return len(self.closes) == self.closes.maxlen

    @staticmethod
    def _sign(value: Decimal) -> Decimal:
        if value > ZERO:
            return ONE
        if value < ZERO:
            return -ONE
        return ZERO

    def _annualized_vol(self, closes: list[Decimal]) -> Decimal:
        window = closes[-(self.vol_days + 1):]
        returns = [(curr / prev) - ONE for prev, curr in zip(window, window[1:]) if prev > ZERO]
        count = len(returns)
        if count < 2:
            return ZERO
        mean = sum(returns, ZERO) / D(count)
        variance = sum(((ret - mean) ** 2 for ret in returns), ZERO) / D(count - 1)
        return (variance * self._DAYS_PER_YEAR).sqrt() if variance > ZERO else ZERO

    def on_bar(self, bar: research.Candle, account: research.AccountView) -> Decimal | None:
        closes = list(self.closes)
        last = closes[-1]
        if last <= ZERO or account.equity <= ZERO:
            return ZERO if account.position != ZERO else None

        p_fast = closes[-1 - self.fast_days]
        p_mid = closes[-1 - self.mid_days]
        p_slow = closes[0]
        if p_fast <= ZERO or p_mid <= ZERO or p_slow <= ZERO:
            return None

        score = (
            self._sign(last / p_fast - ONE)
            + self._sign(last / p_mid - ONE)
            + self._sign(last / p_slow - ONE)
        ) / self._THREE

        ann_vol = self._annualized_vol(closes)
        leverage = self.max_lev if ann_vol == ZERO else min(self.max_lev, self.target_vol / ann_vol)
        notional = account.equity * score * leverage
        raw_contracts = notional / (last * self._CONTRACT_BTC)
        target = raw_contracts.to_integral_value(rounding=ROUND_DOWN)
        target = max(-self.quantity, min(self.quantity, target))

        position = account.position
        if target == position:
            return None
        if target == ZERO or position == ZERO or (target > ZERO) != (position > ZERO):
            return target
        if abs(target - position) > abs(position) * self._REBALANCE_BAND:
            return target
        return None

class FastSmaCross(research.Strategy):
    """Exact Decimal O(1)-per-bar equivalent of strategies/example-sma-cross."""

    def __init__(self, fast: int, slow: int, quantity: Decimal):
        self.fast = fast
        self.slow = slow
        self.quantity = quantity
        self.closes: deque[Decimal] = deque()
        self.sum_slow = ZERO
        self.sum_fast = ZERO
        self._fast_d = D(fast)
        self._slow_d = D(slow)

    def update_indicators(self, bar: research.Candle) -> None:
        c = bar.close
        if len(self.closes) >= self.fast:
            self.sum_fast -= self.closes[-self.fast]
        if len(self.closes) == self.slow:
            self.sum_slow -= self.closes[0]
            self.closes.popleft()
        self.closes.append(c)
        self.sum_slow += c
        self.sum_fast += c

    @property
    def ready(self) -> bool:
        return len(self.closes) == self.slow

    def on_bar(self, bar: research.Candle, account: research.AccountView) -> Decimal | None:
        fast_ma = self.sum_fast / self._fast_d
        slow_ma = self.sum_slow / self._slow_d
        if fast_ma > slow_ma:
            return self.quantity
        if fast_ma < slow_ma:
            return -self.quantity
        return None


class FastRsiReversion(research.Strategy):
    """Exact Decimal O(1)-per-bar equivalent of strategies/example-rsi-reversion."""

    def __init__(
        self,
        rsi_period: int,
        trend_bars: int,
        oversold: int,
        overbought: int,
        quantity: Decimal,
    ):
        self.rsi_period = rsi_period
        self.trend_bars = trend_bars
        self.oversold = D(oversold)
        self.overbought = D(overbought)
        self.quantity = quantity
        self._trend_d = D(trend_bars)
        self.closes: deque[Decimal] = deque()
        self.sum_closes = ZERO
        self.diffs: deque[Decimal] = deque()
        self.gains = ZERO
        self.losses = ZERO

    def update_indicators(self, bar: research.Candle) -> None:
        c = bar.close
        if self.closes:
            diff = c - self.closes[-1]
            if len(self.diffs) == self.rsi_period:
                old = self.diffs.popleft()
                if old > ZERO:
                    self.gains -= old
                elif old < ZERO:
                    self.losses += old
            self.diffs.append(diff)
            if diff > ZERO:
                self.gains += diff
            elif diff < ZERO:
                self.losses -= diff
        if len(self.closes) == self.trend_bars:
            self.sum_closes -= self.closes.popleft()
        self.closes.append(c)
        self.sum_closes += c

    @property
    def ready(self) -> bool:
        return len(self.closes) == self.trend_bars

    def on_bar(self, bar: research.Candle, account: research.AccountView) -> Decimal | None:
        trend_ma = self.sum_closes / self._trend_d
        if self.gains == ZERO and self.losses == ZERO:
            rsi = D("50")
        elif self.losses == ZERO:
            rsi = HUNDRED
        elif self.gains == ZERO:
            rsi = ZERO
        else:
            rs = self.gains / self.losses
            rsi = HUNDRED - (HUNDRED / (ONE + rs))

        if bar.close > trend_ma:
            if rsi <= self.oversold:
                return self.quantity
            if account.position < ZERO or (account.position > ZERO and rsi >= D("50")):
                return ZERO
            return None
        if bar.close < trend_ma:
            if rsi >= self.overbought:
                return -self.quantity
            if account.position > ZERO or (account.position < ZERO and rsi <= D("50")):
                return ZERO
            return None
        return None


class FastVolTargetRebalance(research.Strategy):
    """Exact Decimal O(1)-per-bar equivalent of strategies/example-vol-rebalance."""

    def __init__(self, vol_bars: int, band_bps: int, max_vol_bps: int, quantity: Decimal):
        self.vol_bars = vol_bars
        self.band = D(band_bps) / BPS
        self.max_vol_bps = D(max_vol_bps)
        self.quantity = quantity
        self.half_qty = quantity // TWO
        self._n_closes = D(vol_bars)
        self.closes: deque[Decimal] = deque()
        self.sum_closes = ZERO
        self.rets: deque[Decimal] = deque()
        self.sum_r = ZERO
        self.sum_r2 = ZERO

    def update_indicators(self, bar: research.Candle) -> None:
        c = bar.close
        if self.closes:
            prev = self.closes[-1]
            if prev > ZERO:
                r = (c / prev) - ONE
                if len(self.rets) == self.vol_bars - 1:
                    old_r = self.rets.popleft()
                    self.sum_r -= old_r
                    self.sum_r2 -= old_r * old_r
                self.rets.append(r)
                self.sum_r += r
                self.sum_r2 += r * r
        if len(self.closes) == self.vol_bars:
            self.sum_closes -= self.closes.popleft()
        self.closes.append(c)
        self.sum_closes += c

    @property
    def ready(self) -> bool:
        return len(self.closes) == self.vol_bars

    def on_bar(self, bar: research.Candle, account: research.AccountView) -> Decimal | None:
        n = len(self.rets)
        if n < 2:
            vol_bps = ZERO
        else:
            nd = D(n)
            mean_r = self.sum_r / nd
            # Numerical safety: exact non-negative variance in 50-digit Decimal context
            var_num = self.sum_r2 - nd * mean_r * mean_r
            var = var_num / (nd - ONE) if var_num > ZERO else ZERO
            vol_bps = var.sqrt() * BPS
        if vol_bps > self.max_vol_bps:
            return ZERO if account.position != ZERO else None

        mean_px = self.sum_closes / self._n_closes
        buy_level = mean_px * (ONE - self.band)
        sell_level = mean_px * (ONE + self.band)
        if bar.close <= buy_level:
            return None if account.position == self.quantity else self.quantity
        if bar.close >= sell_level:
            return None if account.position == self.half_qty else self.half_qty
        return None


class NotionalScaledWrapper(research.Strategy):
    """Wraps a fixed-quantity strategy to target fixed equity leverage (default 0.50x).

    - Preserves exact signal timing (only re-emits when the strategy's normalized target fraction changes
      OR when the actual account position does not match the last desired fraction, e.g., after a missed Maker fill).
    - Keeps exposure within CatOS's default 0.50x single-symbol limit across coins and price regimes.
    """

    UNIT = TWO  # Allows half_qty = UNIT // 2 = 1 cleanly for VolTargetRebalance

    def __init__(
        self,
        inner: research.Strategy,
        contract: research.ContractSpec,
        target_leverage: Decimal = D("0.50"),
    ):
        self.inner = inner
        self.contract = contract
        self.target_leverage = target_leverage
        self._active_frac: Decimal = ZERO
        self._pending_qty: Decimal | None = None
        self._pending_frac: Decimal = ZERO

    def update_indicators(self, bar: research.Candle) -> None:
        self.inner.update_indicators(bar)

    @property
    def ready(self) -> bool:
        return self.inner.ready

    def _sync_active_frac(self, actual_pos: Decimal) -> Decimal:
        if actual_pos == ZERO:
            self._active_frac = ZERO
        elif self._pending_qty is not None and actual_pos == self._pending_qty:
            self._active_frac = self._pending_frac
        self._pending_qty = None
        return self._active_frac

    def on_bar(self, bar: research.Candle, account: research.AccountView) -> Decimal | None:
        cur_frac = self._sync_active_frac(account.position)
        v_pos = cur_frac * self.UNIT
        v_acc = research.AccountView(
            time_ms=account.time_ms,
            position=v_pos,
            average_entry=account.average_entry,
            balance=account.balance,
            realized_pnl=account.realized_pnl,
            unrealized_pnl=account.unrealized_pnl,
            equity=account.equity,
            fees=account.fees,
            funding_paid=account.funding_paid,
        )
        raw = self.inner.on_bar(bar, v_acc)
        if raw is None:
            return None
        frac = raw / self.UNIT
        # If actual position already reflects this exact target fraction, do not churn for tiny price drift
        if frac == cur_frac and (
            (frac == ZERO and account.position == ZERO)
            or (frac > ZERO and account.position > ZERO)
            or (frac < ZERO and account.position < ZERO)
        ):
            return None
        if frac == ZERO:
            self._pending_qty = ZERO
            self._pending_frac = ZERO
            return ZERO if account.position != ZERO else None
        if bar.close <= ZERO or account.equity <= ZERO:
            self._pending_qty = ZERO
            self._pending_frac = ZERO
            return ZERO if account.position != ZERO else None
        notional = account.equity * self.target_leverage * frac
        raw_qty = notional / (bar.close * self.contract.base_per_contract)
        lots = (raw_qty / self.contract.lot_size).to_integral_value(rounding=ROUND_DOWN)
        qty = lots * self.contract.lot_size
        if abs(qty) < self.contract.min_size:
            return None
        self._pending_qty = qty
        self._pending_frac = frac
        return qty


# ---------------------------------------------------------------------------
# Data Loading Helpers (Multi-Timeframe + Real Funding Alignment)
# ---------------------------------------------------------------------------

def load_candles_any_csv(path: Path) -> list[research.Candle]:
    bars: list[research.Candle] = []
    with path.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            bars.append(
                research.Candle(
                    open_time_ms=int(row["open_time_ms"]),
                    open=D(row["open"]),
                    high=D(row["high"]),
                    low=D(row["low"]),
                    close=D(row["close"]),
                    closed=True,
                )
            )
    bars.sort(key=lambda b: b.open_time_ms)
    return bars


def load_funding_map(path: Path) -> dict[int, Decimal]:
    out: dict[int, Decimal] = {}
    if not path.is_file():
        return out
    with path.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            out[int(row["funding_time_ms"])] = D(row["funding_rate"])
    return out


def aggregate_4h_to_1d(bars_4h: list[research.Candle]) -> list[research.Candle]:
    """Aggregate 4H candles strictly into complete UTC 1D bars (exact 6 x 4H per day)."""
    buckets: dict[int, list[research.Candle]] = {}
    for b in bars_4h:
        d = b.open_time_ms // DAY_MS
        buckets.setdefault(d, []).append(b)
    daily: list[research.Candle] = []
    for d in sorted(buckets):
        grp = sorted(buckets[d], key=lambda x: x.open_time_ms)
        if len(grp) != 6 or grp[0].open_time_ms != d * DAY_MS:
            continue
        daily.append(
            research.Candle(
                open_time_ms=d * DAY_MS,
                open=grp[0].open,
                high=max(x.high for x in grp),
                low=min(x.low for x in grp),
                close=grp[-1].close,
                closed=True,
            )
        )
    return daily


def align_funding_to_bars(
    bars: list[research.Candle],
    timeframe_ms: int,
    funding_map: dict[int, Decimal],
    mark_lookup: dict[int, Decimal] | None = None,
) -> list[list[tuple[int, Decimal, Decimal]]]:
    """Map funding events occurring in [bar.open_time_ms, bar.open_time_ms + timeframe_ms) to each bar.

    Uses causal mark price: exact 4H open at funding_time_ms if mark_lookup provided, else bar.open.
    """
    if not bars or not funding_map:
        return [[] for _ in bars]
    start_ms = bars[0].open_time_ms
    end_ms = bars[-1].open_time_ms + timeframe_ms
    events = sorted((t, r) for t, r in funding_map.items() if start_ms <= t < end_ms)
    per_bar: list[list[tuple[int, Decimal, Decimal]]] = [[] for _ in bars]
    ei = 0
    ne = len(events)
    for i, b in enumerate(bars):
        b_start = b.open_time_ms
        b_end = b_start + timeframe_ms
        while ei < ne and events[ei][0] < b_start:
            ei += 1
        while ei < ne and events[ei][0] < b_end:
            t_ms, rate = events[ei]
            mark = mark_lookup.get(t_ms, b.open) if mark_lookup else b.open
            if mark > ZERO:
                per_bar[i].append((t_ms, rate, mark))
            ei += 1
    return per_bar


# ---------------------------------------------------------------------------
# Single-Contract Execution Engine (5 Execution Modes + Adverse Selection Audit)
# ---------------------------------------------------------------------------

EXEC_MODES = (
    "taker",
    "maker_ideal",
    "maker_limit",
    "maker_entry_taker_exit",
    "maker_chase",
)


def _apply_fill(
    pos: Decimal,
    avg_entry: Decimal,
    balance: Decimal,
    realized_pnl: Decimal,
    fees_total: Decimal,
    turnover_total: Decimal,
    delta: Decimal,
    fill_px: Decimal,
    fee_rate: Decimal,
    base_per_contract: Decimal,
) -> tuple[Decimal, Decimal, Decimal, Decimal, Decimal, Decimal]:
    """Exact Decimal single-contract position & realized PnL update (matches catos.research)."""
    if delta == ZERO:
        return pos, avg_entry, balance, realized_pnl, fees_total, turnover_total

    notional = abs(delta) * base_per_contract * fill_px
    fee = notional * fee_rate
    balance -= fee
    fees_total += fee
    turnover_total += notional

    rpnl = ZERO
    new_pos = pos + delta
    if pos == ZERO or (pos > ZERO) == (delta > ZERO):
        # Opening or adding
        total_qty = abs(new_pos)
        if total_qty > ZERO:
            avg_entry = (abs(pos) * avg_entry + abs(delta) * fill_px) / total_qty
        else:
            avg_entry = ZERO
    else:
        # Reducing, closing, or reversing
        closed_qty = min(abs(pos), abs(delta))
        sign_pos = ONE if pos > ZERO else -ONE
        rpnl = closed_qty * base_per_contract * (fill_px - avg_entry) * sign_pos
        balance += rpnl
        realized_pnl += rpnl
        if new_pos == ZERO:
            avg_entry = ZERO
        elif (new_pos > ZERO) != (pos > ZERO):
            avg_entry = fill_px
    return new_pos, avg_entry, balance, realized_pnl, fees_total, turnover_total


def _tick_round(raw_price: Decimal, tick_size: Decimal, round_up: bool) -> Decimal:
    rounding = ROUND_CEILING if round_up else ROUND_FLOOR
    return (raw_price / tick_size).to_integral_value(rounding=rounding) * tick_size


def run_single_contract_exec(
    strategy_factory,
    bars: list[research.Candle],
    contract: research.ContractSpec,
    timeframe_ms: int,
    per_bar_funding: list[list[tuple[int, Decimal, Decimal]]],
    *,
    warmup_bars: int,
    mode: str = "taker",
    initial_balance: Decimal = INITIAL_BALANCE,
    taker_fee: Decimal = TAKER_FEE,
    taker_slip_bps: Decimal = TAKER_SLIP_BPS,
    maker_fee: Decimal = MAKER_FEE,
    maker_offset_bps: Decimal = ZERO,
    fwd_horizon: int = 5,
) -> tuple[dict[int, Decimal], dict]:
    """Strict causal Decimal single-contract backtester supporting 5 execution models.

    Modes:
      - taker:                  next bar open, taker_fee + taker_slip_bps
      - maker_ideal:            next bar open, maker_fee + 0 slip (100% fill theoretical ceiling)
      - maker_limit:            Post-Only limit on next bar; buy fills iff bar.low < limit_px,
                                sell fills iff bar.high > limit_px (strict queue penetration).
                                Missed orders expire unfilled.
      - maker_entry_taker_exit: opening/adding uses strict maker_limit; reducing/closing uses taker.
      - maker_chase:            attempts maker_limit during next bar; if unfilled, chases taker at bar.close.
    """
    if mode not in EXEC_MODES and mode != "maker_zero_fee":
        raise ValueError(f"unsupported mode: {mode}")

    with localcontext(ACCOUNTING_CTX):
        strat: research.Strategy = strategy_factory()
        slip_frac = taker_slip_bps / BPS
        offset_frac = maker_offset_bps / BPS
        bpc = contract.base_per_contract

        pos = ZERO
        avg_entry = ZERO
        balance = initial_balance
        realized_pnl = ZERO
        fees_total = ZERO
        funding_paid_total = ZERO
        turnover_total = ZERO
        trades_count = 0
        liquidated = False

        # Execution & microstructure diagnostics
        signals_total = 0
        maker_attempts = 0
        maker_filled = 0
        maker_missed = 0
        chase_taker_fills = 0
        taker_exit_fills = 0
        # Adverse selection tracking on entry/add Maker attempts: (bar_idx, side_sign, decision_close)
        filled_entries: list[tuple[int, Decimal, Decimal]] = []
        missed_entries: list[tuple[int, Decimal, Decimal]] = []

        # Pending intent from bar t close -> executes on bar t+1: (target_pos, prev_close)
        pending: tuple[Decimal, Decimal] | None = None

        day_equity: dict[int, Decimal] = {}
        n_bars = len(bars)

        # Warm-up strictly without trading
        for i in range(warmup_bars):
            strat.update_indicators(bars[i])

        if warmup_bars < n_bars:
            day_equity[bars[warmup_bars].open_time_ms // DAY_MS] = initial_balance

        for i in range(warmup_bars, n_bars):
            bar = bars[i]

            # 1. Funding settlements occurring within this bar
            if not liquidated and pos != ZERO and per_bar_funding[i]:
                for _, fr, mark in per_bar_funding[i]:
                    amt = pos * bpc * mark * fr
                    balance -= amt
                    funding_paid_total += amt

            # 2. Execute pending intent from previous bar close
            if not liquidated and pending is not None:
                target_pos, prev_close = pending
                pending = None
                delta = target_pos - pos
                if delta != ZERO:
                    signals_total += 1
                    is_buy = delta > ZERO
                    is_entry_or_add = (pos == ZERO) or ((pos > ZERO) == (delta > ZERO))

                    if mode == "taker":
                        raw_px = bar.open * (ONE + slip_frac) if is_buy else bar.open * (ONE - slip_frac)
                        fill_px = _tick_round(raw_px, contract.tick_size, is_buy)
                        pos, avg_entry, balance, realized_pnl, fees_total, turnover_total = _apply_fill(
                            pos, avg_entry, balance, realized_pnl, fees_total, turnover_total,
                            delta, fill_px, taker_fee, bpc,
                        )
                        trades_count += 1

                    elif mode == "maker_ideal":
                        pos, avg_entry, balance, realized_pnl, fees_total, turnover_total = _apply_fill(
                            pos, avg_entry, balance, realized_pnl, fees_total, turnover_total,
                            delta, bar.open, maker_fee, bpc,
                        )
                        trades_count += 1
                        maker_attempts += 1
                        maker_filled += 1

                    elif mode == "maker_zero_fee":
                        pos, avg_entry, balance, realized_pnl, fees_total, turnover_total = _apply_fill(
                            pos, avg_entry, balance, realized_pnl, fees_total, turnover_total,
                            delta, bar.open, VIP_ZERO_FEE, bpc,
                        )
                        trades_count += 1
                        maker_attempts += 1
                        maker_filled += 1

                    elif mode == "maker_limit":
                        maker_attempts += 1
                        if is_buy:
                            limit_px = _tick_round(min(prev_close, bar.open) * (ONE - offset_frac), contract.tick_size, False)
                            filled = bar.low < limit_px
                        else:
                            limit_px = _tick_round(max(prev_close, bar.open) * (ONE + offset_frac), contract.tick_size, True)
                            filled = bar.high > limit_px

                        if filled:
                            maker_filled += 1
                            pos, avg_entry, balance, realized_pnl, fees_total, turnover_total = _apply_fill(
                                pos, avg_entry, balance, realized_pnl, fees_total, turnover_total,
                                delta, limit_px, maker_fee, bpc,
                            )
                            trades_count += 1
                            if is_entry_or_add:
                                filled_entries.append((i, ONE if is_buy else -ONE, prev_close))
                        else:
                            maker_missed += 1
                            if is_entry_or_add:
                                missed_entries.append((i, ONE if is_buy else -ONE, prev_close))

                    elif mode == "maker_entry_taker_exit":
                        # Split reversal into close (taker) + open (strict maker_limit)
                        if pos != ZERO and (pos > ZERO) != (delta > ZERO):
                            close_qty = -pos if abs(delta) >= abs(pos) else delta
                            close_buy = close_qty > ZERO
                            raw_c = bar.open * (ONE + slip_frac) if close_buy else bar.open * (ONE - slip_frac)
                            c_px = _tick_round(raw_c, contract.tick_size, close_buy)
                            pos, avg_entry, balance, realized_pnl, fees_total, turnover_total = _apply_fill(
                                pos, avg_entry, balance, realized_pnl, fees_total, turnover_total,
                                close_qty, c_px, taker_fee, bpc,
                            )
                            trades_count += 1
                            taker_exit_fills += 1
                            rem_delta = target_pos - pos
                        else:
                            rem_delta = delta

                        if rem_delta != ZERO:
                            maker_attempts += 1
                            r_buy = rem_delta > ZERO
                            if r_buy:
                                limit_px = _tick_round(min(prev_close, bar.open) * (ONE - offset_frac), contract.tick_size, False)
                                filled = bar.low < limit_px
                            else:
                                limit_px = _tick_round(max(prev_close, bar.open) * (ONE + offset_frac), contract.tick_size, True)
                                filled = bar.high > limit_px
                            if filled:
                                maker_filled += 1
                                pos, avg_entry, balance, realized_pnl, fees_total, turnover_total = _apply_fill(
                                    pos, avg_entry, balance, realized_pnl, fees_total, turnover_total,
                                    rem_delta, limit_px, maker_fee, bpc,
                                )
                                trades_count += 1
                                filled_entries.append((i, ONE if r_buy else -ONE, prev_close))
                            else:
                                maker_missed += 1
                                missed_entries.append((i, ONE if r_buy else -ONE, prev_close))

                    elif mode == "maker_chase":
                        maker_attempts += 1
                        if is_buy:
                            limit_px = _tick_round(min(prev_close, bar.open) * (ONE - offset_frac), contract.tick_size, False)
                            filled = bar.low < limit_px
                        else:
                            limit_px = _tick_round(max(prev_close, bar.open) * (ONE + offset_frac), contract.tick_size, True)
                            filled = bar.high > limit_px
                        if filled:
                            maker_filled += 1
                            pos, avg_entry, balance, realized_pnl, fees_total, turnover_total = _apply_fill(
                                pos, avg_entry, balance, realized_pnl, fees_total, turnover_total,
                                delta, limit_px, maker_fee, bpc,
                            )
                            trades_count += 1
                            if is_entry_or_add:
                                filled_entries.append((i, ONE if is_buy else -ONE, prev_close))
                        else:
                            # Unfilled during the bar -> chase via Taker at bar.close
                            maker_missed += 1
                            chase_taker_fills += 1
                            raw_c = bar.close * (ONE + slip_frac) if is_buy else bar.close * (ONE - slip_frac)
                            c_px = _tick_round(raw_c, contract.tick_size, is_buy)
                            pos, avg_entry, balance, realized_pnl, fees_total, turnover_total = _apply_fill(
                                pos, avg_entry, balance, realized_pnl, fees_total, turnover_total,
                                delta, c_px, taker_fee, bpc,
                            )
                            trades_count += 1
                            if is_entry_or_add:
                                missed_entries.append((i, ONE if is_buy else -ONE, prev_close))

            # 3. Intra-bar adverse liquidation check
            if not liquidated and pos != ZERO:
                adverse_px = bar.low if pos > ZERO else bar.high
                worst_upnl = pos * bpc * (adverse_px - avg_entry)
                worst_eq = balance + worst_upnl
                worst_notional = abs(pos) * bpc * adverse_px
                if worst_eq <= worst_notional * PERP_MMR:
                    liquidated = True
                    balance = ZERO
                    pos = ZERO
                    avg_entry = ZERO
                    pending = None

            # 4. Mark-to-market equity at bar close
            if liquidated:
                upnl = ZERO
                equity = ZERO
            else:
                upnl = pos * bpc * (bar.close - avg_entry) if pos != ZERO else ZERO
                equity = balance + upnl

            close_ms = bar.open_time_ms + timeframe_ms
            day_key = (close_ms - 1) // DAY_MS if close_ms > bar.open_time_ms else bar.open_time_ms // DAY_MS
            day_equity[day_key] = equity

            # 5. Update indicators & decide for next bar
            strat.update_indicators(bar)
            if liquidated or equity <= ZERO or i == n_bars - 1:
                continue
            if not strat.ready:
                continue

            acc_view = research.AccountView(
                time_ms=close_ms,
                position=pos,
                average_entry=avg_entry,
                balance=balance,
                realized_pnl=realized_pnl,
                unrealized_pnl=upnl,
                equity=equity,
                fees=fees_total,
                funding_paid=funding_paid_total,
            )
            dec = strat.on_bar(bar, acc_view)
            if dec is not None and dec != pos:
                pending = (dec, bar.close)

        # Compute adverse selection forward-H-bar directional return (bps)
        def _avg_fwd_bps(events: list[tuple[int, Decimal, Decimal]]) -> str | None:
            vals: list[Decimal] = []
            for idx_e, sgn, dec_close in events:
                t_idx = idx_e + fwd_horizon
                if t_idx < n_bars and dec_close > ZERO:
                    ret = (bars[t_idx].close / dec_close - ONE) * sgn * BPS
                    vals.append(ret)
            if not vals:
                return None
            return str(round(sum(vals, ZERO) / D(len(vals)), 1))

        filled_fwd = _avg_fwd_bps(filled_entries)
        missed_fwd = _avg_fwd_bps(missed_entries)
        adv_gap = (
            str(round(D(filled_fwd) - D(missed_fwd), 1))
            if (filled_fwd is not None and missed_fwd is not None)
            else None
        )

        fill_rate = (
            str(round(D(maker_filled) / D(maker_attempts) * HUNDRED, 1))
            if maker_attempts > 0
            else None
        )

        summary = ce.summarize_daily_curve(
            day_equity,
            trades=trades_count,
            fees=fees_total,
            funding_net=-funding_paid_total,
            turnover=turnover_total,
            liquidated=liquidated,
        )
        summary["mode"] = mode
        summary["signals_total"] = signals_total
        summary["maker_attempts"] = maker_attempts
        summary["maker_filled"] = maker_filled
        summary["maker_missed"] = maker_missed
        summary["maker_fill_rate_pct"] = fill_rate
        summary["chase_taker_fills"] = chase_taker_fills
        summary["taker_exit_fills"] = taker_exit_fills
        summary["filled_entry_fwd5_bps"] = filled_fwd
        summary["missed_entry_fwd5_bps"] = missed_fwd
        summary["adverse_selection_gap_bps"] = adv_gap
        return day_equity, summary


# ---------------------------------------------------------------------------
# Multi-Asset Execution Engine with Maker Microstructure (for Matrix C)
# ---------------------------------------------------------------------------

def run_multi_asset_exec(
    bundle: dict,
    *,
    eval_start_ms: int,
    initial_balance: Decimal,
    mode: str,
    apply_spot_margin_costs: bool,
    decide_fn,
    spot_discounts: dict[str, Decimal] | None = None,
    taker_fee: Decimal = TAKER_FEE,
    taker_slip_bps: Decimal = TAKER_SLIP_BPS,
    maker_fee: Decimal = MAKER_FEE,
    perp_mmr: Decimal = bb.PERP_MMR,
    usdt_daily_interest: Decimal = bb.OKX_USDT_DAILY_INTEREST,
    paired_liquidation_check: bool = False,
) -> tuple[dict[int, Decimal], dict]:
    """Multi-asset causal 4H backtester supporting taker / maker_ideal / maker_limit / maker_chase."""
    with localcontext(ACCOUNTING_CTX):
        timeline: list[int] = bundle["timeline"]
        candles: dict[str, dict[int, bb.Bar]] = bundle["candles"]
        funding: dict[str, dict[int, Decimal]] = bundle["funding"]
        discounts = spot_discounts if spot_discounts is not None else {"BTC-USDT": bb.OKX_BTC_DISCOUNT}

        eval_start_idx = 0
        for i, ms in enumerate(timeline):
            if ms >= eval_start_ms:
                eval_start_idx = i
                break
        else:
            raise ValueError(f"eval_start_ms {eval_start_ms} past end of timeline")

        slip_frac = taker_slip_bps / BPS
        positions: dict[str, Decimal] = {}
        cash_usdt = initial_balance
        pending_target: tuple[dict[str, Decimal], dict[str, Decimal]] | None = None

        fees_total = ZERO
        funding_total = ZERO
        interest_total = ZERO
        turnover_total = ZERO
        trades_count = 0
        maker_attempts = 0
        maker_filled = 0
        maker_missed = 0
        chase_fills = 0
        liquidated = False
        min_margin_buffer_pct: Decimal | None = None

        day_equity: dict[int, Decimal] = {}
        state: dict = {"eval_start_idx": eval_start_idx}
        day_equity[timeline[eval_start_idx] // DAY_MS] = initial_balance

        for idx in range(eval_start_idx, len(timeline)):
            ms = timeline[idx]

            # 1. Funding (applies to SWAP instruments only, never SPOT)
            if not liquidated and positions:
                for sym, qty in list(positions.items()):
                    if qty == ZERO or not sym.endswith("-SWAP"):
                        continue
                    fr = funding.get(sym, {}).get(ms)
                    if fr is not None:
                        sbar = candles[sym].get(ms)
                        mark = sbar.open if sbar is not None else candles[sym][timeline[idx - 1]].close
                        pnl_f = -qty * mark * fr
                        cash_usdt += pnl_f
                        funding_total += pnl_f

            # 2. Liquidation check
            if not liquidated and positions:
                if paired_liquidation_check:
                    # Synchronous 3-scenario check (bar high / bar low / bar close):
                    # avoids false liquidation from pairing intra-bar spot.low with perp.high
                    # at different moments, while accurately catching haircut squeeze,
                    # basis blow-out, and unhedged single-leg liquidation!
                    worst_ratio: Decimal | None = None
                    for field in ("high", "low", "close"):
                        eq_s = cash_usdt
                        gross_s = ZERO
                        for sym, qty in positions.items():
                            if qty == ZERO:
                                continue
                            sbar = candles[sym].get(ms)
                            if sbar is None:
                                continue
                            px = getattr(sbar, field)
                            if not sym.endswith("-SWAP"):
                                disc = discounts.get(sym, ONE) if (apply_spot_margin_costs and qty > ZERO) else ONE
                                eq_s += qty * px * disc
                                gross_s += abs(qty) * px * disc
                            else:
                                eq_s += qty * px
                                gross_s += abs(qty) * px
                        if gross_s > ZERO:
                            ratio_pct = (eq_s / gross_s) * HUNDRED
                            if worst_ratio is None or ratio_pct < worst_ratio:
                                worst_ratio = ratio_pct
                        if eq_s <= gross_s * perp_mmr:
                            liquidated = True
                            cash_usdt = ZERO
                            positions.clear()
                            pending_target = None
                            break
                    if worst_ratio is not None and (min_margin_buffer_pct is None or worst_ratio < min_margin_buffer_pct):
                        min_margin_buffer_pct = worst_ratio
                else:
                    spot_qty = positions.get("BTC-USDT", ZERO)
                    btc_spot_bar = candles["BTC-USDT"][ms]
                    worst_spot = spot_qty * btc_spot_bar.low if spot_qty > ZERO else ZERO
                    worst_perp = ZERO
                    gross_worst = worst_spot
                    for sym, qty in positions.items():
                        if sym == "BTC-USDT" or qty == ZERO:
                            continue
                        sbar = candles[sym].get(ms)
                        if sbar is None:
                            continue
                        adverse_px = sbar.low if qty > ZERO else sbar.high
                        worst_perp += qty * adverse_px
                        gross_worst += abs(qty) * adverse_px
                    discount = discounts.get("BTC-USDT", bb.OKX_BTC_DISCOUNT) if (apply_spot_margin_costs and spot_qty > ZERO) else ONE
                    worst_eq = cash_usdt + worst_spot * discount + worst_perp
                    if worst_eq <= gross_worst * perp_mmr:
                        liquidated = True
                        cash_usdt = ZERO
                        positions.clear()
                        pending_target = None

            # 3. USDT debt interest (whenever long spot market value exceeds account open equity)
            if not liquidated and apply_spot_margin_costs:
                spot_val = ZERO
                perp_val = ZERO
                for sym, qty in positions.items():
                    if qty == ZERO or ms not in candles[sym]:
                        continue
                    px_o = candles[sym][ms].open
                    if not sym.endswith("-SWAP"):
                        if qty > ZERO:
                            spot_val += qty * px_o
                    else:
                        perp_val += qty * px_o
                if spot_val > ZERO:
                    open_eq = cash_usdt + spot_val + perp_val
                    usdt_debt = max(ZERO, spot_val - open_eq)
                    if usdt_debt > ZERO:
                        bar_int = usdt_debt * (usdt_daily_interest / ce.BARS_PER_DAY)
                        cash_usdt -= bar_int
                        interest_total += bar_int

            # 4. Execute pending rebalance
            if not liquidated and pending_target is not None:
                target_notionals, prev_closes = pending_target
                pending_target = None
                all_syms = sorted(set(positions) | set(target_notionals))
                for sym in all_syms:
                    sbar = candles[sym].get(ms)
                    if sbar is None or sbar.open <= ZERO:
                        continue
                    tgt_notional = target_notionals.get(sym, ZERO)
                    tgt_qty = tgt_notional / sbar.open
                    cur_qty = positions.get(sym, ZERO)
                    dq = tgt_qty - cur_qty
                    if abs(dq) * sbar.open < ONE:
                        continue
                    is_buy = dq > ZERO
                    p_close = prev_closes.get(sym, sbar.open)

                    if mode == "taker":
                        fill_px = sbar.open * (ONE + slip_frac) if is_buy else sbar.open * (ONE - slip_frac)
                        fee_r = taker_fee
                        did_fill = True
                    elif mode == "maker_ideal":
                        fill_px = sbar.open
                        fee_r = maker_fee
                        did_fill = True
                        maker_attempts += 1
                        maker_filled += 1
                    elif mode in ("maker_limit", "maker_chase"):
                        maker_attempts += 1
                        if is_buy:
                            limit_px = min(p_close, sbar.open)
                            hit = sbar.low < limit_px
                        else:
                            limit_px = max(p_close, sbar.open)
                            hit = sbar.high > limit_px
                        if hit:
                            maker_filled += 1
                            fill_px = limit_px
                            fee_r = maker_fee
                            did_fill = True
                        elif mode == "maker_chase":
                            maker_missed += 1
                            chase_fills += 1
                            fill_px = sbar.close * (ONE + slip_frac) if is_buy else sbar.close * (ONE - slip_frac)
                            fee_r = taker_fee
                            did_fill = True
                        else:
                            maker_missed += 1
                            did_fill = False
                    else:
                        raise ValueError(f"unsupported multi-asset mode: {mode}")

                    if not did_fill:
                        continue
                    trade_notional = abs(dq) * fill_px
                    fee = trade_notional * fee_r
                    cash_usdt -= dq * fill_px + fee
                    positions[sym] = cur_qty + dq
                    if abs(positions[sym]) * sbar.open < D("0.01"):
                        positions.pop(sym, None)
                    fees_total += fee
                    turnover_total += trade_notional
                    trades_count += 1

            # 5. MTM equity
            if liquidated:
                close_eq = ZERO
            else:
                close_eq = cash_usdt
                for sym, qty in positions.items():
                    sbar = candles[sym].get(ms)
                    px = sbar.close if sbar is not None else candles[sym][timeline[idx - 1]].close
                    close_eq += qty * px

            day_equity[ms // DAY_MS] = close_eq

            if liquidated or close_eq <= ZERO or idx == len(timeline) - 1:
                continue

            desired = decide_fn(idx, ms, close_eq, positions, state)
            if desired is not None:
                p_closes = {
                    s: candles[s][ms].close
                    for s in (set(positions) | set(desired))
                    if ms in candles[s]
                }
                pending_target = (desired, p_closes)

        summary = ce.summarize_daily_curve(
            day_equity,
            trades=trades_count,
            fees=fees_total,
            funding_net=funding_total,
            margin_interest=interest_total,
            turnover=turnover_total,
            liquidated=liquidated,
        )
        summary["mode"] = mode
        summary["maker_attempts"] = maker_attempts
        summary["maker_filled"] = maker_filled
        summary["maker_missed"] = maker_missed
        summary["chase_taker_fills"] = chase_fills
        summary["maker_fill_rate_pct"] = (
            str(round(D(maker_filled) / D(maker_attempts) * HUNDRED, 1))
            if maker_attempts > 0
            else None
        )
        if min_margin_buffer_pct is not None:
            summary["min_margin_buffer_pct"] = str(round(min_margin_buffer_pct, 2))
        return day_equity, summary


# ---------------------------------------------------------------------------
# Matrix A: BTC All 5 Timeframes x All Strategies x 5 Execution Modes
# ---------------------------------------------------------------------------

def run_matrix_a_btc_timeframes(data_root: Path) -> dict:
    btcdom_dir = data_root / "btcdom-research"
    funding_map = load_funding_map(btcdom_dir / "BTC-USDT-SWAP" / "funding_full.csv")
    bars_4h_all = load_candles_any_csv(btcdom_dir / "BTC-USDT-SWAP" / "candles_4h.csv")
    mark_4h = {b.open_time_ms: b.open for b in bars_4h_all}
    bars_1d_all = aggregate_4h_to_1d(bars_4h_all)

    tf_sources = {
        "5m": (
            300_000,
            load_candles_any_csv(
                data_root / "BTC-USDT-SWAP/5m/okx-btc-usdt-swap-5m-20260508-20261107/candles.csv"
            ),
            288,  # 1 day warmup
            "6個月 (2026-05 ~ 2026-11)",
        ),
        "15m": (
            900_000,
            load_candles_any_csv(
                data_root / "BTC-USDT-SWAP/15m/okx-btc-usdt-swap-15m-20251107-20261107/candles.csv"
            ),
            240,  # 2.5 days warmup
            "1年 (2025-11 ~ 2026-11)",
        ),
        "1H": (
            3_600_000,
            load_candles_any_csv(
                data_root / "BTC-USDT-SWAP/1H/okx-btc-usdt-swap-1h-20231107-20261107/candles.csv"
            ),
            120,  # 5 days warmup
            "3年 (2023-11 ~ 2026-11)",
        ),
        "4H": (
            14_400_000,
            bars_4h_all,
            # Start eval strictly at 2023-01-01 (4Y common window, 1Y prior warmup)
            next(i for i, b in enumerate(bars_4h_all) if b.open_time_ms >= COMMON_START_MS),
            "4年共同窗 (2023-01 ~ 2026-12)",
        ),
        "1D": (
            DAY_MS,
            bars_1d_all,
            next(i for i, b in enumerate(bars_1d_all) if b.open_time_ms >= COMMON_START_MS),
            "4年共同窗 (2023-01 ~ 2026-12)",
        ),
    }

    spec = ce.load_contract_spec(btcdom_dir, "BTC-USDT-SWAP", bars_4h_all)
    # Also ensure tick size covers finer 5m/15m if any
    unit = NotionalScaledWrapper.UNIT
    cap = D("100000000")

    out: dict[str, dict] = {}
    for tf_name, (tf_ms, bars, warmup, label) in tf_sources.items():
        per_bar_f = align_funding_to_bars(bars, tf_ms, funding_map, mark_lookup=mark_4h if tf_name == "1D" else None)

        # Build strategy factories for this timeframe
        slow_e, slow_x = {
            "5m": (192, 48),
            "15m": (192, 48),
            "1H": (96, 48),
            "4H": (60, 20),
            "1D": (50, 20),
        }[tf_name]

        factories: dict[str, tuple[str, str, object]] = {
            "donchian_20_10": (
                "突破",
                "標準海龜 Donchian (20/10, 0.5x)",
                lambda: NotionalScaledWrapper(research_donchian.RegisteredDonchian(20, 10, unit), spec),
            ),
            "donchian_slow": (
                "突破",
                f"中長週期 Donchian ({slow_e}/{slow_x}, 0.5x)",
                lambda e=slow_e, x=slow_x: NotionalScaledWrapper(
                    research_donchian.RegisteredDonchian(e, x, unit), spec
                ),
            ),
            "dual_thrust": (
                "突破",
                "Dual Thrust 波動突破 (25, k=0.5, 0.5x)",
                lambda: NotionalScaledWrapper(FastDualThrust(25, 5000, unit), spec),
            ),
            "sma_cross": (
                "趨勢",
                "SMA 均線交叉 (20/50, 0.5x)",
                lambda: NotionalScaledWrapper(FastSmaCross(20, 50, unit), spec),
            ),
            "rsi_reversion": (
                "均值回歸",
                "RSI 順勢均值回歸 (4/60, 15/85, 0.5x)",
                lambda: NotionalScaledWrapper(FastRsiReversion(4, 60, 15, 85, unit), spec),
            ),
            "vol_rebalance": (
                "波動再平衡",
                "波動控倉門檻再平衡 (30, 2%, 0.5x)",
                lambda: NotionalScaledWrapper(FastVolTargetRebalance(30, 200, 450, unit), spec),
            ),
        }

        if tf_name in ("5m", "15m", "1H", "4H"):
            factories["dcm_fade"] = (
                "均值回歸",
                "DCM 假突破回歸 (Fade, 0.5x)",
                lambda: NotionalScaledWrapper(research_intraday.DCMFade(0, unit), spec),
            )
            factories["dcm_pullback"] = (
                "趨勢回踩",
                "DCM 強勢回踩 (Pullback 3D, 0.5x)",
                lambda: NotionalScaledWrapper(research_intraday.DCMPullback(3, unit), spec),
            )

        if tf_name == "4H":
            # Preregistered daily strategies that aggregate 4H internally and execute on 4H bar open
            factories["tsmom_multi_4h_exec"] = (
                "趨勢旗艦",
                "TSMOM 多週期 30/91/365D（4H掛單窗）",
                lambda: research_daily.TimeSeriesMomentum(1, cap, spec),
            )
            factories["donchian_ensemble_4h_exec"] = (
                "趨勢旗艦",
                "Donchian 9週期集成（4H掛單窗）",
                lambda: research_daily.DonchianEnsemble(1, cap, spec),
            )

        if tf_name == "1D":
            factories["core_tsmom_1d"] = (
                "趨勢旗艦",
                "Core TSMOM 1D 實盤版（0.45x上限, 1D掛單窗）",
                lambda: FastCoreTsmom1D(30, 91, 366, 60, 25, 45, D("100000")),
            )

        tf_res: dict[str, dict] = {}
        for skey, (archetype, title, fac) in factories.items():
            modes_data: dict[str, dict] = {}
            for m in EXEC_MODES:
                _, sm = run_single_contract_exec(
                    fac, bars, spec, tf_ms, per_bar_f, warmup_bars=warmup, mode=m
                )
                modes_data[m] = sm
            # Reference VIP 0% Maker ceiling for 15m/1H/5m clarity
            if tf_name in ("5m", "15m", "1H"):
                _, sm0 = run_single_contract_exec(
                    fac, bars, spec, tf_ms, per_bar_f, warmup_bars=warmup, mode="maker_zero_fee"
                )
                modes_data["maker_zero_fee"] = sm0
            tf_res[skey] = {
                "archetype": archetype,
                "title": title,
                "modes": modes_data,
            }

        out[tf_name] = {
            "window_label": label,
            "bars": len(bars),
            "warmup_bars": warmup,
            "eval_start_utc": datetime.fromtimestamp(
                bars[warmup].open_time_ms / 1000, tz=timezone.utc
            ).strftime("%Y-%m-%d"),
            "eval_end_utc": datetime.fromtimestamp(
                (bars[-1].open_time_ms + tf_ms) / 1000, tz=timezone.utc
            ).strftime("%Y-%m-%d"),
            "strategies": tf_res,
        }
    return out


# ---------------------------------------------------------------------------
# Matrix B: 10 Major Coins x 10 Strategies (1D & 4H) x 3 Execution Modes
# ---------------------------------------------------------------------------

def run_matrix_b_10coins(data_root: Path) -> dict:
    btcdom_dir = data_root / "btcdom-research"
    unit = NotionalScaledWrapper.UNIT
    cap = D("100000000")

    coin_data: dict[str, dict] = {}
    for sym in ALL_10_SWAPS:
        bars_4h = load_candles_any_csv(btcdom_dir / sym / "candles_4h.csv")
        fmap = load_funding_map(btcdom_dir / sym / "funding_full.csv")
        mark_4h = {b.open_time_ms: b.open for b in bars_4h}
        bars_1d = aggregate_4h_to_1d(bars_4h)
        spec = ce.load_contract_spec(btcdom_dir, sym, bars_4h)
        f_4h = align_funding_to_bars(bars_4h, BAR_4H_MS, fmap)
        f_1d = align_funding_to_bars(bars_1d, DAY_MS, fmap, mark_lookup=mark_4h)
        w_4h = next(i for i, b in enumerate(bars_4h) if b.open_time_ms >= COMMON_START_MS)
        w_1d = next(i for i, b in enumerate(bars_1d) if b.open_time_ms >= COMMON_START_MS)
        coin_data[sym] = {
            "spec": spec,
            "bars_4h": bars_4h,
            "f_4h": f_4h,
            "w_4h": w_4h,
            "bars_1d": bars_1d,
            "f_1d": f_1d,
            "w_1d": w_1d,
        }

    strategy_specs = [
        ("tsmom_1d", "1D", "趨勢旗艦", "TSMOM 多週期 30/91/365D (25%波動目標)", True),
        ("donchian_ens_1d", "1D", "趨勢旗艦", "Donchian 9週期集成 (只做多, 25%波動)", True),
        ("donchian_1d_20_10", "1D", "突破", "日線海龜 Donchian 20/10 (多空, 0.5x)", False),
        ("sma_cross_1d", "1D", "趨勢", "日線 SMA 20/50 均線交叉 (多空, 0.5x)", False),
        ("rsi_reversion_1d", "1D", "均值回歸", "日線 RSI 順勢均值回歸 (多空, 0.5x)", False),
        ("vol_rebalance_1d", "1D", "波動再平衡", "日線波動控倉門檻再平衡 (多/平, 0.5x)", False),
        ("donchian_4h_60_20", "4H", "突破", "4H 中期海龜 Donchian 60/20 (多空, 0.5x)", False),
        ("dual_thrust_4h", "4H", "突破", "4H Dual Thrust 波動突破 (多空, 0.5x)", False),
        ("rsi_reversion_4h", "4H", "均值回歸", "4H RSI 順勢均值回歸 (多空, 0.5x)", False),
        ("vol_rebalance_4h", "4H", "波動再平衡", "4H 波動控倉門檻再平衡 (多/平, 0.5x)", False),
    ]

    def _make_factory(skey: str, spec: research.ContractSpec):
        if skey == "tsmom_1d":
            return lambda: research_daily.TimeSeriesMomentum(1, cap, spec)
        if skey == "donchian_ens_1d":
            return lambda: research_daily.DonchianEnsemble(1, cap, spec)
        if skey == "donchian_1d_20_10":
            return lambda: NotionalScaledWrapper(research_donchian.RegisteredDonchian(20, 10, unit), spec)
        if skey == "sma_cross_1d":
            return lambda: NotionalScaledWrapper(FastSmaCross(20, 50, unit), spec)
        if skey == "rsi_reversion_1d":
            return lambda: NotionalScaledWrapper(FastRsiReversion(4, 60, 15, 85, unit), spec)
        if skey == "vol_rebalance_1d":
            return lambda: NotionalScaledWrapper(FastVolTargetRebalance(30, 200, 450, unit), spec)
        if skey == "donchian_4h_60_20":
            return lambda: NotionalScaledWrapper(research_donchian.RegisteredDonchian(60, 20, unit), spec)
        if skey == "dual_thrust_4h":
            return lambda: NotionalScaledWrapper(FastDualThrust(25, 5000, unit), spec)
        if skey == "rsi_reversion_4h":
            return lambda: NotionalScaledWrapper(FastRsiReversion(4, 60, 15, 85, unit), spec)
        if skey == "vol_rebalance_4h":
            return lambda: NotionalScaledWrapper(FastVolTargetRebalance(30, 200, 450, unit), spec)
        raise ValueError(skey)

    modes_b = ("taker", "maker_ideal", "maker_limit")
    out: dict[str, dict] = {}

    for skey, tf_label, archetype, title, needs_1y_warmup in strategy_specs:
        # Strategies needing 365-day lookback before 2023-01-01 use the 9 coins with 2021-12 start
        # (BNB started 2022-12-23 -> included for all strategies with <= 60 bars warmup!)
        coins = FULL_9_SWAPS if needs_1y_warmup else ALL_10_SWAPS
        use_4h_bars = (tf_label == "4H") or (skey in ("tsmom_1d", "donchian_ens_1d"))

        mode_results: dict[str, dict] = {}
        for m in modes_b:
            curves: dict[str, dict[int, Decimal]] = {}
            per_coin: dict[str, dict] = {}
            metas: list[dict] = []
            winners = 0
            for sym in coins:
                cd = coin_data[sym]
                bars = cd["bars_4h"] if use_4h_bars else cd["bars_1d"]
                f_ev = cd["f_4h"] if use_4h_bars else cd["f_1d"]
                tf_ms = BAR_4H_MS if use_4h_bars else DAY_MS
                warmup = cd["w_4h"] if use_4h_bars else cd["w_1d"]
                # For BNB (starts 2022-12-23), ensure at least 60 bars of warmup before trading
                if sym == "BNB-USDT-SWAP" and warmup < 60:
                    warmup = 60
                fac = _make_factory(skey, cd["spec"])
                curve, sm = run_single_contract_exec(
                    fac, bars, cd["spec"], tf_ms, f_ev, warmup_bars=warmup, mode=m
                )
                curves[sym] = curve
                metas.append(sm)
                if D(sm["total_return_pct"]) > ZERO:
                    winners += 1
                per_coin[sym] = {
                    "total_return_pct": sm["total_return_pct"],
                    "cagr_pct": sm["cagr_pct"],
                    "max_drawdown_pct": sm["max_drawdown_pct"],
                    "sharpe": sm["sharpe"],
                    "trades": sm["trades"],
                    "fees_paid": sm["fees_paid"],
                    "funding_net_pnl": sm["funding_net_pnl"],
                    "maker_fill_rate_pct": sm["maker_fill_rate_pct"],
                    "adverse_selection_gap_bps": sm["adverse_selection_gap_bps"],
                    "liquidated": sm["liquidated"],
                }

            weights = {c: ONE / D(len(coins)) for c in coins}
            _, eq_port = ce.combine_independent_buckets(curves, weights, meta_list=metas)

            # Average adverse selection gap across coins (for maker_limit)
            gaps = [
                D(per_coin[c]["adverse_selection_gap_bps"])
                for c in coins
                if per_coin[c]["adverse_selection_gap_bps"] is not None
            ]
            fill_rates = [
                D(per_coin[c]["maker_fill_rate_pct"])
                for c in coins
                if per_coin[c]["maker_fill_rate_pct"] is not None
            ]
            mode_results[m] = {
                "coins_count": len(coins),
                "winning_coins": f"{winners}/{len(coins)}",
                "equal_weight_portfolio": eq_port,
                "avg_maker_fill_rate_pct": (
                    str(round(sum(fill_rates, ZERO) / D(len(fill_rates)), 1)) if fill_rates else None
                ),
                "avg_adverse_selection_gap_bps": (
                    str(round(sum(gaps, ZERO) / D(len(gaps)), 1)) if gaps else None
                ),
                "per_coin": per_coin,
            }

        out[skey] = {
            "timeframe": tf_label,
            "archetype": archetype,
            "title": title,
            "coins_universe": list(coins),
            "modes": mode_results,
        }
    return out


# ---------------------------------------------------------------------------
# Matrix C: Staggered 7-Tranche Cross-Sectional Momentum + BTC Carry (Maker vs Taker)
# ---------------------------------------------------------------------------

def _run_xsmom_variant(
    bundle: dict,
    *,
    mom_bars: int,
    top_k: int,
    bot_k: int,
    stagger_tranches: int,  # 1 = weekly single-phase; 7 = daily 1/7 overlapping staggered
    phase_day: int,         # 0..6 for single-phase offset
    mode: str,
    eval_start_ms: int = COMMON_START_MS,
) -> tuple[dict[int, Decimal], dict]:
    timeline = bundle["timeline"]
    candles = bundle["candles"]
    pool = ALL_10_SWAPS
    vol_bars = 180
    gross_lev = ONE

    with localcontext(ACCOUNTING_CTX):
        vol_prefix = {
            sym: bb._build_return_prefix_stats(timeline, candles["BTC-USDT-SWAP"], candles[sym])
            for sym in pool
        }

    def _compute_tranche_weights(idx: int, ms: int) -> dict[str, Decimal] | None:
        if idx < mom_bars:
            return None
        past_ms = timeline[idx - mom_bars]
        w_start = max(0, idx - vol_bars)
        scored: list[tuple[Decimal, str, Decimal]] = []
        for sym in pool:
            cur_bar = candles[sym].get(ms)
            past_bar = candles[sym].get(past_ms)
            if cur_bar is None or past_bar is None or past_bar.close <= ZERO:
                continue
            pstat = vol_prefix[sym]
            if (pstat.cnt[idx + 1] - pstat.cnt[w_start + 1]) < 29:
                continue
            vol_a, _ = pstat.query(w_start, idx)
            if vol_a <= ZERO:
                continue
            mom = cur_bar.close / past_bar.close - ONE
            scored.append((mom, sym, vol_a))
        if len(scored) < top_k + bot_k:
            return None
        scored.sort(key=lambda x: (x[0], x[1]))
        shorts = scored[:bot_k]
        longs = scored[-top_k:]
        long_w = bb._normalize_with_cap({s: ONE / v for _, s, v in longs}, None)
        short_w = bb._normalize_with_cap({s: ONE / v for _, s, v in shorts}, None)
        out_w: dict[str, Decimal] = {}
        for s, w in long_w.items():
            out_w[s] = w / TWO
        for s, w in short_w.items():
            out_w[s] = -(w / TWO)
        return out_w

    def decide(idx: int, ms: int, close_eq: Decimal, positions: dict[str, Decimal], state: dict):
        rel = idx - state["eval_start_idx"]
        if stagger_tranches == 1:
            if rel < phase_day * 6 or (rel - phase_day * 6) % 42 != 0:
                return None
            tw = _compute_tranche_weights(idx, ms)
            if tw is None:
                return None
            return {s: close_eq * gross_lev * w for s, w in tw.items()}

        # Overlapping 7-tranche daily staggered rebalance (at every UTC day boundary, i.e., every 6 bars)
        if rel % 6 != 0:
            return None
        day_n = rel // 6
        tranches: list[dict[str, Decimal]] = state.setdefault("tranches", [])
        tw = _compute_tranche_weights(idx, ms)
        if tw is None:
            return None
        if not tranches:
            # Seed all 7 tranches identically on day 0 so capital isn't idle for 6 days
            for _ in range(stagger_tranches):
                tranches.append(dict(tw))
        else:
            slot = day_n % stagger_tranches
            tranches[slot] = tw

        agg_w: dict[str, Decimal] = {}
        div = D(len(tranches))
        for tr in tranches:
            for s, w in tr.items():
                agg_w[s] = agg_w.get(s, ZERO) + w / div
        return {s: close_eq * gross_lev * w for s, w in agg_w.items() if abs(w) > D("0.001")}

    return run_multi_asset_exec(
        bundle,
        eval_start_ms=eval_start_ms,
        initial_balance=INITIAL_BALANCE,
        mode=mode,
        apply_spot_margin_costs=False,
        decide_fn=decide,
    )


def _run_btc_carry_mode(bundle: dict, *, gated: bool, mode: str, eval_start_ms: int) -> dict:
    timeline = bundle["timeline"]
    candles = bundle["candles"]
    funding_btc = bundle["funding"].get("BTC-USDT-SWAP", {})
    ev_history: list[Decimal] = []
    for ms in timeline:
        if ms >= eval_start_ms:
            break
        fr = funding_btc.get(ms)
        if fr is not None:
            ev_history.append(fr)
    ann_mult = D("1095")

    def decide(idx: int, ms: int, close_eq: Decimal, positions: dict[str, Decimal], state: dict):
        fr = funding_btc.get(ms)
        if fr is not None:
            ev_history.append(fr)
        active = state.get("carry_active", not gated)
        if gated and len(ev_history) >= 21:
            ann_fr = (sum(ev_history[-21:], ZERO) / D("21")) * ann_mult
            if active and ann_fr < ZERO:
                active = False
            elif not active and ann_fr >= D("0.03"):
                active = True
        state["carry_active"] = active
        if not active:
            return {} if positions else None
        target = {"BTC-USDT": close_eq, "BTC-USDT-SWAP": -close_eq}
        if not positions:
            return target
        if (idx - state["eval_start_idx"]) % 42 != 0:
            return None
        spot_n = positions.get("BTC-USDT", ZERO) * candles["BTC-USDT"][ms].close
        perp_n = positions.get("BTC-USDT-SWAP", ZERO) * candles["BTC-USDT-SWAP"][ms].close
        if (
            abs(spot_n - close_eq) / close_eq > D("0.05")
            or abs(perp_n + close_eq) / close_eq > D("0.05")
        ):
            return target
        return None

    _, sm = run_multi_asset_exec(
        bundle,
        eval_start_ms=eval_start_ms,
        initial_balance=INITIAL_BALANCE,
        mode=mode,
        apply_spot_margin_costs=True,
        decide_fn=decide,
    )
    return sm


def run_matrix_c_xsmom_and_carry(data_root: Path) -> dict:
    btcdom_dir = data_root / "btcdom-research"
    bundle = bb.load_research_bundle(btcdom_dir)

    modes_c = ("taker", "maker_ideal", "maker_limit", "maker_chase")

    # 1. Single-phase weekday sensitivity (7 phases for 28D Top2/Bot2 & 14D Top2/Bot2 under taker)
    phase_sensitivity: dict[str, dict] = {}
    for label, mb in (("28D_top2_bot2", 168), ("14D_top2_bot2", 84)):
        phases = []
        for p in range(7):
            _, sm = _run_xsmom_variant(
                bundle, mom_bars=mb, top_k=2, bot_k=2, stagger_tranches=1, phase_day=p, mode="taker"
            )
            phases.append({
                "phase_day": p,
                "total_return_pct": sm["total_return_pct"],
                "cagr_pct": sm["cagr_pct"],
                "max_drawdown_pct": sm["max_drawdown_pct"],
                "sharpe": sm["sharpe"],
            })
        rets = [D(x["total_return_pct"]) for x in phases]
        sharpes = [D(x["sharpe"]) for x in phases]
        phase_sensitivity[label] = {
            "min_return_pct": str(min(rets)),
            "max_return_pct": str(max(rets)),
            "spread_return_pct": str(max(rets) - min(rets)),
            "min_sharpe": str(min(sharpes)),
            "max_sharpe": str(max(sharpes)),
            "phases": phases,
        }

    # 2. Staggered 7-tranche variants across 4 execution modes (Common 4Y + Full 4.67Y)
    xsmom_variants: dict[str, dict] = {}
    specs = [
        ("xsmom_28d_t2b2_weekly", "週調基準：28D 多2/空2（單相位）", 168, 2, 2, 1),
        ("xsmom_28d_t2b2_stagger7", "7相位交錯改良：28D 多2/空2（每日換1/7）", 168, 2, 2, 7),
        ("xsmom_28d_t3b3_stagger7", "7相位交錯改良：28D 多3/空3（更分散）", 168, 3, 3, 7),
        ("xsmom_14d_t2b2_stagger7", "7相位交錯改良：14D 多2/空2（每日換1/7）", 84, 2, 2, 7),
        ("xsmom_14d_t3b3_stagger7", "7相位交錯改良：14D 多3/空3（更分散）", 84, 3, 3, 7),
    ]
    for key, title, mb, tk, bk, stag in specs:
        m_4y: dict[str, dict] = {}
        m_full: dict[str, dict] = {}
        for m in modes_c:
            _, s4 = _run_xsmom_variant(
                bundle, mom_bars=mb, top_k=tk, bot_k=bk, stagger_tranches=stag, phase_day=0,
                mode=m, eval_start_ms=COMMON_START_MS,
            )
            _, sf = _run_xsmom_variant(
                bundle, mom_bars=mb, top_k=tk, bot_k=bk, stagger_tranches=stag, phase_day=0,
                mode=m, eval_start_ms=FULL_START_MS,
            )
            m_4y[m] = s4
            m_full[m] = sf
        xsmom_variants[key] = {"title": title, "common_4y": m_4y, "full_4_67y": m_full}

    # 3. BTC Spot+Perp Carry under 4 execution modes
    btc_carry: dict[str, dict] = {}
    for key, title, gated in (
        ("btc_carry_always_on", "BTC 長駐資金費套利（1x現貨+1x空永續）", False),
        ("btc_carry_gated", "BTC 帶負費率停機開關資金費套利", True),
    ):
        btc_carry[key] = {
            "title": title,
            "common_4y": {
                m: _run_btc_carry_mode(bundle, gated=gated, mode=m, eval_start_ms=COMMON_START_MS)
                for m in modes_c
            },
            "full_4_67y": {
                m: _run_btc_carry_mode(bundle, gated=gated, mode=m, eval_start_ms=FULL_START_MS)
                for m in modes_c
            },
        }

    return {
        "weekday_phase_sensitivity": phase_sensitivity,
        "xsmom_variants": xsmom_variants,
        "btc_carry_modes": btc_carry,
    }


# ---------------------------------------------------------------------------
# Matrix D: 10-Coin 5-Year Real Perpetual Funding Yield Breakdown
# ---------------------------------------------------------------------------

def run_matrix_d_funding_10coins(data_root: Path) -> dict:
    btcdom_dir = data_root / "btcdom-research"
    per_coin: dict[str, dict] = {}
    daily_sum_by_coin: dict[str, dict[int, Decimal]] = {}

    with localcontext(ACCOUNTING_CTX):
        for sym in ALL_10_SWAPS:
            fmap = load_funding_map(btcdom_dir / sym / "funding_full.csv")
            # Filter to common 4Y (2023-01-01 .. 2026-12-01) and full history
            events_4y = sorted((t, r) for t, r in fmap.items() if t >= COMMON_START_MS)
            events_all = sorted(fmap.items())

            cum_4y = sum((r for _, r in events_4y), ZERO) * HUNDRED
            days_4y = D(max(1, (events_4y[-1][0] - events_4y[0][0]) // DAY_MS))
            ann_4y = cum_4y * (D("365") / days_4y)
            pos_events = sum(1 for _, r in events_4y if r > ZERO)
            pos_event_pct = D(pos_events) / D(len(events_4y)) * HUNDRED

            # Monthly & yearly aggregation
            by_year: dict[str, Decimal] = {}
            by_month: dict[tuple[int, int], Decimal] = {}
            by_day: dict[int, Decimal] = {}
            for t, r in events_all:
                dt = datetime.fromtimestamp(t / 1000, tz=timezone.utc)
                yr = str(dt.year)
                by_year[yr] = by_year.get(yr, ZERO) + r * HUNDRED
                if t >= COMMON_START_MS:
                    ym = (dt.year, dt.month)
                    by_month[ym] = by_month.get(ym, ZERO) + r * HUNDRED
                    d = t // DAY_MS
                    by_day[d] = by_day.get(d, ZERO) + r * HUNDRED

            daily_sum_by_coin[sym] = by_day
            pos_months = sum(1 for v in by_month.values() if v > ZERO)
            worst_month = min(by_month.values()) if by_month else ZERO

            # Worst rolling 30-day funding sum in common 4Y
            d_keys = sorted(by_day)
            worst_30d = ZERO
            run_sum = ZERO
            q: deque[Decimal] = deque()
            for dk in d_keys:
                v = by_day[dk]
                q.append(v)
                run_sum += v
                if len(q) > 30:
                    run_sum -= q.popleft()
                if len(q) == 30 and run_sum < worst_30d:
                    worst_30d = run_sum

            spot_sym = sym.removesuffix("-SWAP")
            per_coin[sym] = {
                "has_local_spot_4h": (btcdom_dir / spot_sym / "candles_4h.csv").is_file(),
                "events_4y": len(events_4y),
                "cum_funding_4y_pct": str(round(cum_4y, 2)),
                "ann_funding_4y_pct": str(round(ann_4y, 2)),
                "pos_settlements_pct": str(round(pos_event_pct, 1)),
                "pos_months_4y": f"{pos_months}/{len(by_month)}",
                "worst_month_pct": str(round(worst_month, 2)),
                "worst_30d_pct": str(round(worst_30d, 2)),
                "yearly_funding_pct": {yr: str(round(v, 2)) for yr, v in sorted(by_year.items())},
            }

        # Equal-weight 10-coin pure perp funding index (common 4Y)
        all_days = sorted(set().union(*(d.keys() for d in daily_sum_by_coin.values())))
        ew_day: dict[int, Decimal] = {}
        for dk in all_days:
            vals = [daily_sum_by_coin[s][dk] for s in ALL_10_SWAPS if dk in daily_sum_by_coin[s]]
            ew_day[dk] = sum(vals, ZERO) / D(len(vals))
        ew_cum = sum(ew_day.values(), ZERO)
        ew_ann = ew_cum * (D("365") / D(max(1, all_days[-1] - all_days[0])))
        ew_month: dict[tuple[int, int], Decimal] = {}
        for dk, v in ew_day.items():
            dt = datetime.fromtimestamp(dk * 86400, tz=timezone.utc)
            ym = (dt.year, dt.month)
            ew_month[ym] = ew_month.get(ym, ZERO) + v
        ew_pos_m = sum(1 for v in ew_month.values() if v > ZERO)
        ew_worst_m = min(ew_month.values()) if ew_month else ZERO

        ew_worst_30d = ZERO
        run_s = ZERO
        q2: deque[Decimal] = deque()
        for dk in all_days:
            v = ew_day[dk]
            q2.append(v)
            run_s += v
            if len(q2) > 30:
                run_s -= q2.popleft()
            if len(q2) == 30 and run_s < ew_worst_30d:
                ew_worst_30d = run_s

        return {
            "note": (
                "純永續資金費率基準（1x做空永續實收費率）；僅 BTC 本機已授權並含現貨 4H K 線與完整基差／借貸成本，"
                "其餘 9 檔尚未抓取現貨 4H K 線，實際雙腿套利須額外扣除開平倉手續費與現貨-永續基差波動。"
            ),
            "common_4y_equal_weight_10coins": {
                "cum_funding_4y_pct": str(round(ew_cum, 2)),
                "ann_funding_4y_pct": str(round(ew_ann, 2)),
                "pos_months_4y": f"{ew_pos_m}/{len(ew_month)}",
                "worst_month_pct": str(round(ew_worst_m, 2)),
                "worst_30d_pct": str(round(ew_worst_30d, 2)),
            },
            "per_coin": per_coin,
        }


# ---------------------------------------------------------------------------
# Matrix E: 5-Coin True Dual-Leg (Spot + Short Swap) Carry & Basis Audit
# ---------------------------------------------------------------------------

SPOT_CARRY_5_PAIRS: tuple[tuple[str, str], ...] = (
    ("BTC-USDT", "BTC-USDT-SWAP"),
    ("DOGE-USDT", "DOGE-USDT-SWAP"),
    ("LINK-USDT", "LINK-USDT-SWAP"),
    ("XRP-USDT", "XRP-USDT-SWAP"),
    ("ETH-USDT", "ETH-USDT-SWAP"),
)

# Conservative collateral haircut assumptions for OKX multi-currency cross margin.
# BTC uses bb.OKX_BTC_DISCOUNT (0.98); non-BTC haircuts are conservative research
# assumptions (live deployment must verify actual OKX tier discount rates).
SPOT_CARRY_DISCOUNTS: dict[str, Decimal] = {
    "BTC-USDT": bb.OKX_BTC_DISCOUNT,
    "ETH-USDT": D("0.95"),
    "XRP-USDT": D("0.85"),
    "DOGE-USDT": D("0.85"),
    "LINK-USDT": D("0.85"),
}


def compute_basis_stats(
    spot_bars: dict[int, bb.Bar],
    swap_bars: dict[int, bb.Bar],
    start_ms: int,
) -> dict:
    """Compute exact Decimal 4H close basis = (swap - spot) / spot in bps."""
    with localcontext(ACCOUNTING_CTX):
        common_ms = sorted(ms for ms in (set(spot_bars) & set(swap_bars)) if ms >= start_ms)
        if not common_ms:
            raise ValueError("no overlapping spot/swap bars for basis stats")

        samples: list[tuple[Decimal, int]] = []
        pos_cnt = 0
        for ms in common_ms:
            sp = spot_bars[ms].close
            sw = swap_bars[ms].close
            if sp <= ZERO:
                continue
            bps = ((sw - sp) / sp) * BPS
            samples.append((bps, ms))
            if bps > ZERO:
                pos_cnt += 1

        n = len(samples)
        vals = sorted(x[0] for x in samples)
        mean_bps = sum(vals, ZERO) / D(n)
        var_bps = sum(((v - mean_bps) * (v - mean_bps) for v in vals), ZERO) / D(max(1, n - 1))
        std_bps = var_bps.sqrt() if var_bps > ZERO else ZERO

        def pct(p: Decimal) -> Decimal:
            idx = int(((D(n - 1) * p) / HUNDRED).to_integral_value(rounding=ROUND_HALF_EVEN))
            idx = max(0, min(n - 1, idx))
            return vals[idx]

        max_bps, max_ms = max(samples, key=lambda x: x[0])
        min_bps, min_ms = min(samples, key=lambda x: x[0])

        return {
            "bars": n,
            "mean_bps": str(round(mean_bps, 2)),
            "std_bps": str(round(std_bps, 2)),
            "p01_bps": str(round(pct(D("1")), 2)),
            "p05_bps": str(round(pct(D("5")), 2)),
            "median_bps": str(round(pct(D("50")), 2)),
            "p95_bps": str(round(pct(D("95")), 2)),
            "p99_bps": str(round(pct(D("99")), 2)),
            "max_pos_bps": str(round(max_bps, 2)),
            "max_pos_utc": datetime.fromtimestamp(max_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
            "min_neg_bps": str(round(min_bps, 2)),
            "min_neg_utc": datetime.fromtimestamp(min_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
            "pct_positive_basis": str(round(D(pos_cnt) / D(n) * HUNDRED, 1)),
        }


def _monthly_stats_from_curve(day_equity: dict[int, Decimal]) -> tuple[str, str]:
    """Compute positive months count and worst monthly return % from a daily equity curve."""
    with localcontext(ACCOUNTING_CTX):
        days = sorted(day_equity)
        if len(days) < 2:
            return "0/0", "0.00"
        by_ym: dict[tuple[int, int], list[tuple[int, Decimal]]] = {}
        for dk in days:
            dt = datetime.fromtimestamp(dk * 86400, tz=timezone.utc)
            by_ym.setdefault((dt.year, dt.month), []).append((dk, day_equity[dk]))
        ym_keys = sorted(by_ym)
        prev_eq = by_ym[ym_keys[0]][0][1]
        rets: list[Decimal] = []
        for ym in ym_keys:
            pts = by_ym[ym]
            if len(pts) < 10:
                # Skip tiny boundary stub month (< 10 days, e.g. Dec 1 cutoff)
                prev_eq = pts[-1][1]
                continue
            end_eq = pts[-1][1]
            r_pct = ((end_eq - prev_eq) / prev_eq * HUNDRED) if prev_eq > ZERO else ZERO
            rets.append(r_pct)
            prev_eq = end_eq
        if not rets:
            return "0/0", "0.00"
        pos = sum(1 for r in rets if r > ZERO)
        return f"{pos}/{len(rets)}", str(round(min(rets), 2))


def _run_pair_carry_mode(
    bundle: dict,
    *,
    spot_sym: str,
    swap_sym: str,
    gated: bool,
    mode: str,
    eval_start_ms: int,
    spot_discounts: dict[str, Decimal] | None = None,
    taker_fee: Decimal = TAKER_FEE,
    taker_slip_bps: Decimal = TAKER_SLIP_BPS,
    maker_fee: Decimal = MAKER_FEE,
    perp_mmr: Decimal = bb.PERP_MMR,
    usdt_daily_interest: Decimal = bb.OKX_USDT_DAILY_INTEREST,
) -> tuple[dict[int, Decimal], dict]:
    timeline = bundle["timeline"]
    candles = bundle["candles"]
    funding_sym = bundle["funding"].get(swap_sym, {})
    ev_history: list[Decimal] = []
    for ms in timeline:
        if ms >= eval_start_ms:
            break
        fr = funding_sym.get(ms)
        if fr is not None:
            ev_history.append(fr)
    ann_mult = D("1095")

    def decide(idx: int, ms: int, close_eq: Decimal, positions: dict[str, Decimal], state: dict):
        fr = funding_sym.get(ms)
        if fr is not None:
            ev_history.append(fr)
        active = state.get("carry_active", not gated)
        if gated and len(ev_history) >= 21:
            ann_fr = (sum(ev_history[-21:], ZERO) / D("21")) * ann_mult
            if active and ann_fr < ZERO:
                active = False
            elif not active and ann_fr >= D("0.03"):
                active = True
        state["carry_active"] = active
        if not active:
            return {} if positions else None
        target = {spot_sym: close_eq, swap_sym: -close_eq}
        if not positions:
            return target
        if (idx - state["eval_start_idx"]) % 42 != 0:
            return None
        spot_n = positions.get(spot_sym, ZERO) * candles[spot_sym][ms].close
        perp_n = positions.get(swap_sym, ZERO) * candles[swap_sym][ms].close
        if (
            abs(spot_n - close_eq) / close_eq > D("0.05")
            or abs(perp_n + close_eq) / close_eq > D("0.05")
        ):
            return target
        return None

    curve, sm = run_multi_asset_exec(
        bundle,
        eval_start_ms=eval_start_ms,
        initial_balance=INITIAL_BALANCE,
        mode=mode,
        apply_spot_margin_costs=True,
        decide_fn=decide,
        spot_discounts=spot_discounts if spot_discounts is not None else SPOT_CARRY_DISCOUNTS,
        taker_fee=taker_fee,
        taker_slip_bps=taker_slip_bps,
        maker_fee=maker_fee,
        perp_mmr=perp_mmr,
        usdt_daily_interest=usdt_daily_interest,
        paired_liquidation_check=True,
    )
    with localcontext(ACCOUNTING_CTX):
        net_pnl = D(sm["end_equity"]) - INITIAL_BALANCE
        basis_reb_pnl = net_pnl - D(sm["funding_net_pnl"]) + D(sm["fees_paid"]) + D(sm["margin_interest_paid"])
        sm["net_pnl"] = str(round(net_pnl, 2))
        sm["basis_and_rebalance_pnl"] = str(round(basis_reb_pnl, 2))
        pos_m, worst_m = _monthly_stats_from_curve(curve)
        sm["pos_months"] = pos_m
        sm["worst_month_pct"] = worst_m
    return curve, sm


def load_spot_carry_bundle(btcdom_dir: Path, pairs: tuple[tuple[str, str], ...] = SPOT_CARRY_5_PAIRS) -> dict:
    candles: dict[str, dict[int, bb.Bar]] = {}
    funding: dict[str, dict[int, Decimal]] = {}
    manifests: dict[str, dict] = {}
    common_times: set[int] | None = None

    for spot_sym, swap_sym in pairs:
        for sym, is_swap in ((spot_sym, False), (swap_sym, True)):
            idir = btcdom_dir / sym
            manifests[sym] = json.loads((idir / "manifest.json").read_text(encoding="utf-8"))
            c = bb.load_candles_csv(idir / "candles_4h.csv")
            candles[sym] = c
            ts = set(c.keys())
            common_times = ts if common_times is None else (common_times & ts)
            if is_swap:
                funding[sym] = bb.load_funding_csv(idir / "funding_full.csv")

    timeline = sorted(common_times or ())
    return {"timeline": timeline, "candles": candles, "funding": funding, "manifests": manifests}


def run_matrix_e_multi_spot_carry(data_root: Path) -> dict:
    btcdom_dir = data_root / "btcdom-research"
    bundle = load_spot_carry_bundle(btcdom_dir, SPOT_CARRY_5_PAIRS)
    modes_e = ("taker", "maker_ideal", "maker_limit", "maker_chase")

    per_coin: dict[str, dict] = {}
    # Store curves for portfolio combinations
    curves_4y_always_chase: dict[str, dict[int, Decimal]] = {}
    curves_full_always_chase: dict[str, dict[int, Decimal]] = {}
    curves_4y_always_taker: dict[str, dict[int, Decimal]] = {}
    curves_full_always_taker: dict[str, dict[int, Decimal]] = {}
    curves_4y_gated_chase: dict[str, dict[int, Decimal]] = {}
    curves_full_gated_chase: dict[str, dict[int, Decimal]] = {}
    curves_4y_stress_2x: dict[str, dict[int, Decimal]] = {}
    curves_4y_stress_3x_int: dict[str, dict[int, Decimal]] = {}
    metas_4y_always_chase: list[dict] = []
    metas_full_always_chase: list[dict] = []
    metas_4y_always_taker: list[dict] = []
    metas_full_always_taker: list[dict] = []
    metas_4y_gated_chase: list[dict] = []
    metas_full_gated_chase: list[dict] = []

    for spot_sym, swap_sym in SPOT_CARRY_5_PAIRS:
        coin = spot_sym.split("-")[0]
        basis_4y = compute_basis_stats(bundle["candles"][spot_sym], bundle["candles"][swap_sym], COMMON_START_MS)
        basis_full = compute_basis_stats(bundle["candles"][spot_sym], bundle["candles"][swap_sym], FULL_START_MS)

        always_4y: dict[str, dict] = {}
        always_full: dict[str, dict] = {}
        gated_4y: dict[str, dict] = {}
        gated_full: dict[str, dict] = {}

        for m in modes_e:
            c4a, s4a = _run_pair_carry_mode(bundle, spot_sym=spot_sym, swap_sym=swap_sym, gated=False, mode=m, eval_start_ms=COMMON_START_MS)
            cfa, sfa = _run_pair_carry_mode(bundle, spot_sym=spot_sym, swap_sym=swap_sym, gated=False, mode=m, eval_start_ms=FULL_START_MS)
            c4g, s4g = _run_pair_carry_mode(bundle, spot_sym=spot_sym, swap_sym=swap_sym, gated=True, mode=m, eval_start_ms=COMMON_START_MS)
            cfg, sfg = _run_pair_carry_mode(bundle, spot_sym=spot_sym, swap_sym=swap_sym, gated=True, mode=m, eval_start_ms=FULL_START_MS)
            always_4y[m] = s4a
            always_full[m] = sfa
            gated_4y[m] = s4g
            gated_full[m] = sfg

            if m == "maker_chase":
                curves_4y_always_chase[coin] = c4a
                metas_4y_always_chase.append(s4a)
                curves_full_always_chase[coin] = cfa
                metas_full_always_chase.append(sfa)
                curves_4y_gated_chase[coin] = c4g
                metas_4y_gated_chase.append(s4g)
                curves_full_gated_chase[coin] = cfg
                metas_full_gated_chase.append(sfg)
            elif m == "taker":
                curves_4y_always_taker[coin] = c4a
                metas_4y_always_taker.append(s4a)
                curves_full_always_taker[coin] = cfa
                metas_full_always_taker.append(sfa)

        # Stress tests (Maker-Chase, Always-On, Common 4Y + Full 4.67Y)
        c_2x, st_2x_4y = _run_pair_carry_mode(
            bundle, spot_sym=spot_sym, swap_sym=swap_sym, gated=False, mode="maker_chase",
            eval_start_ms=COMMON_START_MS, taker_fee=D("0.0010"), taker_slip_bps=D("4"), maker_fee=D("0.0004"),
        )
        curves_4y_stress_2x[coin] = c_2x
        _, st_hc_4y = _run_pair_carry_mode(
            bundle, spot_sym=spot_sym, swap_sym=swap_sym, gated=False, mode="maker_chase",
            eval_start_ms=COMMON_START_MS, spot_discounts={spot_sym: D("0.80")}, perp_mmr=D("0.05"),
        )
        _, st_hc_full = _run_pair_carry_mode(
            bundle, spot_sym=spot_sym, swap_sym=swap_sym, gated=False, mode="maker_chase",
            eval_start_ms=FULL_START_MS, spot_discounts={spot_sym: D("0.80")}, perp_mmr=D("0.05"),
        )
        c_3i, st_3i_4y = _run_pair_carry_mode(
            bundle, spot_sym=spot_sym, swap_sym=swap_sym, gated=False, mode="maker_chase",
            eval_start_ms=COMMON_START_MS, usdt_daily_interest=bb.OKX_USDT_DAILY_INTEREST * D("3"),
        )
        curves_4y_stress_3x_int[coin] = c_3i
        _, st_3i_full = _run_pair_carry_mode(
            bundle, spot_sym=spot_sym, swap_sym=swap_sym, gated=False, mode="maker_chase",
            eval_start_ms=FULL_START_MS, usdt_daily_interest=bb.OKX_USDT_DAILY_INTEREST * D("3"),
        )

        per_coin[coin] = {
            "spot_sym": spot_sym,
            "swap_sym": swap_sym,
            "assumed_collateral_discount": str(SPOT_CARRY_DISCOUNTS[spot_sym]),
            "spot_bars": bundle["manifests"][spot_sym]["bars"],
            "spot_candle_gaps": len(bundle["manifests"][spot_sym]["candle_gaps"]),
            "basis_4y": basis_4y,
            "basis_full_4_67y": basis_full,
            "always_on": {"common_4y": always_4y, "full_4_67y": always_full},
            "gated": {"common_4y": gated_4y, "full_4_67y": gated_full},
            "stress_always_on_chase": {
                "stress_2x_cost_4y": st_2x_4y,
                "stress_haircut_80_mmr_5_4y": st_hc_4y,
                "stress_haircut_80_mmr_5_full": st_hc_full,
                "stress_3x_interest_4y": st_3i_4y,
                "stress_3x_interest_full": st_3i_full,
            },
        }

    def _combine(curves: dict[str, dict[int, Decimal]], coins: tuple[str, ...], metas: list[dict] | None = None) -> dict:
        sub = {c: curves[c] for c in coins}
        w = {c: ONE / D(len(coins)) for c in coins}
        comb_curve, comb_sm = ce.combine_independent_buckets(sub, w, meta_list=metas)
        pos_m, worst_m = _monthly_stats_from_curve(comb_curve)
        comb_sm["pos_months"] = pos_m
        comb_sm["worst_month_pct"] = worst_m
        return comb_sm

    all5 = ("BTC", "DOGE", "LINK", "XRP", "ETH")
    top3 = ("BTC", "DOGE", "LINK")
    portfolios = {
        "btc_only_always_on_chase": {
            "title": "基準：單 BTC 長駐雙腿套利（Maker-Chase）",
            "common_4y": per_coin["BTC"]["always_on"]["common_4y"]["maker_chase"],
            "full_4_67y": per_coin["BTC"]["always_on"]["full_4_67y"]["maker_chase"],
        },
        "top3_btc_doge_link_always_on_chase": {
            "title": "3 幣精選等權長駐（BTC/DOGE/LINK，Maker-Chase）",
            "common_4y": _combine(curves_4y_always_chase, top3),
            "full_4_67y": _combine(curves_full_always_chase, top3),
        },
        "five_coin_always_on_chase": {
            "title": "5 幣等權長駐（BTC/DOGE/LINK/XRP/ETH，Maker-Chase）",
            "common_4y": _combine(curves_4y_always_chase, all5, metas_4y_always_chase),
            "full_4_67y": _combine(curves_full_always_chase, all5, metas_full_always_chase),
        },
        "five_coin_always_on_taker": {
            "title": "5 幣等權長駐（BTC/DOGE/LINK/XRP/ETH，Taker）",
            "common_4y": _combine(curves_4y_always_taker, all5, metas_4y_always_taker),
            "full_4_67y": _combine(curves_full_always_taker, all5, metas_full_always_taker),
        },
        "five_coin_gated_chase": {
            "title": "5 幣等權負費率開關版（Maker-Chase）",
            "common_4y": _combine(curves_4y_gated_chase, all5, metas_4y_gated_chase),
            "full_4_67y": _combine(curves_full_gated_chase, all5, metas_full_gated_chase),
        },
        "five_coin_always_on_stress_2x_cost_4y": _combine(curves_4y_stress_2x, all5),
        "five_coin_always_on_stress_3x_interest_4y": _combine(curves_4y_stress_3x_int, all5),
    }

    return {
        "assumptions_note": (
            "1x 現貨多頭 + 1x 永續空頭（獨立子帳戶），採用真實 OKX 4H 現貨與永續 K 線及 5 年完整資金費率；"
            "抵押折算率（BTC 0.98 / ETH 0.95 / XRP·DOGE·LINK 0.85）與 USDT 借貸日息（0.0096%/日，年化 ~3.5%）為研究保守假設，"
            "實盤上線前須依 OKX 帳戶實時折算率分級表與借幣利率表核對。"
        ),
        "per_coin": per_coin,
        "portfolios": portfolios,
    }


def run_dual_thrust_audit(data_root: Path) -> dict:
    """Stress & parameter-neighborhood audit for the 4H Dual Thrust standout candidate."""
    btcdom_dir = data_root / "btcdom-research"
    unit = NotionalScaledWrapper.UNIT
    cache: dict[str, tuple] = {}
    for sym in ALL_10_SWAPS:
        bars = load_candles_any_csv(btcdom_dir / sym / "candles_4h.csv")
        fmap = load_funding_map(btcdom_dir / sym / "funding_full.csv")
        spec = ce.load_contract_spec(btcdom_dir, sym, bars)
        fev = align_funding_to_bars(bars, BAR_4H_MS, fmap)
        w4 = max(60, next(i for i, b in enumerate(bars) if b.open_time_ms >= COMMON_START_MS))
        cache[sym] = (bars, fev, spec, w4)

    cases = [
        ("baseline_25_k05_4y", 25, 5000, TAKER_FEE, TAKER_SLIP_BPS, False, False),
        ("full_4_67y_9coins", 25, 5000, TAKER_FEE, TAKER_SLIP_BPS, False, True),
        ("stress_2x_cost", 25, 5000, D("0.0010"), D("4"), False, False),
        ("stress_1bar_delay", 25, 5000, TAKER_FEE, TAKER_SLIP_BPS, True, False),
        ("param_rb15_k05", 15, 5000, TAKER_FEE, TAKER_SLIP_BPS, False, False),
        ("param_rb40_k05", 40, 5000, TAKER_FEE, TAKER_SLIP_BPS, False, False),
        ("param_rb25_k03", 25, 3000, TAKER_FEE, TAKER_SLIP_BPS, False, False),
        ("param_rb25_k07", 25, 7000, TAKER_FEE, TAKER_SLIP_BPS, False, False),
    ]
    out: dict[str, dict] = {}
    for key, rb, kbps, fee, slip, delay, full in cases:
        coins = FULL_9_SWAPS if full else ALL_10_SWAPS
        curves: dict[str, dict[int, Decimal]] = {}
        metas: list[dict] = []
        wins = 0
        for sym in coins:
            bars, fev, spec, w = cache[sym]
            if full:
                w = max(60, next(i for i, b in enumerate(bars) if b.open_time_ms >= FULL_START_MS))

            def fac(s=spec, _rb=rb, _k=kbps, _d=delay):
                inner = NotionalScaledWrapper(FastDualThrust(_rb, _k, unit), s)
                return research_robustness.Delayed(inner) if _d else inner

            c, sm = run_single_contract_exec(
                fac, bars, spec, BAR_4H_MS, fev, warmup_bars=w,
                mode="taker", taker_fee=fee, taker_slip_bps=slip,
            )
            curves[sym] = c
            metas.append(sm)
            if D(sm["total_return_pct"]) > ZERO:
                wins += 1
        ww = {c: ONE / D(len(coins)) for c in coins}
        _, comb = ce.combine_independent_buckets(curves, ww, meta_list=metas)
        out[key] = {
            "winning_coins": f"{wins}/{len(coins)}",
            "equal_weight_portfolio": comb,
        }
    return out


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

def run_all(data_root: Path) -> dict:
    t0 = time.perf_counter()
    print("[1/4] Running Matrix A: BTC 5 timeframes x strategies x 5 execution modes ...", flush=True)
    ma = run_matrix_a_btc_timeframes(data_root)
    t1 = time.perf_counter()
    print(f"      Matrix A done in {t1 - t0:.1f}s", flush=True)

    print("[2/4] Running Matrix B: 10 coins x 10 strategies x 3 execution modes ...", flush=True)
    mb = run_matrix_b_10coins(data_root)
    t2 = time.perf_counter()
    print(f"      Matrix B done in {t2 - t1:.1f}s", flush=True)

    print("[3/4] Running Matrix C: 7-tranche staggered XSMOM + BTC carry Maker vs Taker ...", flush=True)
    mc = run_matrix_c_xsmom_and_carry(data_root)
    t3 = time.perf_counter()
    print(f"      Matrix C done in {t3 - t2:.1f}s", flush=True)

    print("[4/4] Running Matrix D: 10-coin 5Y real funding yield breakdown ...", flush=True)
    md = run_matrix_d_funding_10coins(data_root)
    t4 = time.perf_counter()
    print(f"      Matrix D done in {t4 - t3:.1f}s (total {t4 - t0:.1f}s)", flush=True)

    return {
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "cost_model": {
            "taker_fee_bps": "5.0",
            "taker_slip_bps": "2.0",
            "maker_fee_bps": "2.0 (OKX LV1 regular user; negative rebate starts at VIP6+)",
            "maker_slip_bps": "0.0",
            "maker_limit_fill_rule": "strict Post-Only queue penetration: buy requires bar.low < min(prev_close, bar.open); sell requires bar.high > max(prev_close, bar.open)",
        },
        "elapsed_seconds": f"{t4 - t0:.1f}",
        "matrix_a_btc_timeframes": ma,
        "matrix_b_10coins": mb,
        "matrix_c_xsmom_and_carry": mc,
        "matrix_d_funding_10coins": md,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Run full multi-timeframe, multi-coin & Maker microstructure matrix.")
    parser.add_argument("--data-root", default="data/okx")
    parser.add_argument("--out-json", default="reports/full-matrix-20261202/results.json")
    parser.add_argument("--audit-dual-thrust-only", action="store_true")
    parser.add_argument("--matrix-e-only", action="store_true")
    args = parser.parse_args(argv)

    data_root = Path(args.data_root)
    out_path = Path(args.out_json)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if args.audit_dual_thrust_only:
        result = run_dual_thrust_audit(data_root)
    elif args.matrix_e_only:
        result = run_matrix_e_multi_spot_carry(data_root)
    else:
        result = run_all(data_root)
        result["dual_thrust_4h_audit"] = run_dual_thrust_audit(data_root)
        btcdom_dir = data_root / "btcdom-research"
        if all((btcdom_dir / sp / "candles_4h.csv").is_file() for sp, _ in SPOT_CARRY_5_PAIRS):
            print("[5/5] Running Matrix E: 5-coin true dual-leg spot+swap carry & basis audit ...", flush=True)
            result["matrix_e_spot_carry_5coins"] = run_matrix_e_multi_spot_carry(data_root)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"SAVED -> {out_path} ({out_path.stat().st_size:,} bytes)", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
