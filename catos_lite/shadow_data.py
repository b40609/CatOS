"""Market-data contract for the shadow-follow engine: stale, missing or partial data must fail closed.

Every check returns a machine-readable reason (``stale_bar:...``, ``missing_funding:...``) instead of
substituting a default. The engine turns that reason into a ``blocked:...`` run that changes no position.
"""

from __future__ import annotations

import csv
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable

D = Decimal
ZERO = D("0")
HOUR_MS = 3_600_000
FOUR_H_MS = 4 * HOUR_MS
DAY_MS = 24 * HOUR_MS
# OKX settles funding at 00:00/08:00/16:00 UTC; contracts on a shorter interval settle at these times too.
FUNDING_GRID_MS = 8 * HOUR_MS
# Some archived settlements carry a few seconds of jitter after the hour.
FUNDING_JITTER_MS = HOUR_MS // 2
# A last-traded price older than this is not a live price.
LIVE_QUOTE_MAX_AGE_MS = 5 * 60_000


def utc_label(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=UTC).strftime("%Y-%m-%dT%H:%MZ")


def archive_signature(data_dir: Path) -> tuple[tuple[str, int, int], ...]:
    """Identity of every archive file, so a long-lived process notices a refreshed archive."""
    out: list[tuple[str, int, int]] = []
    for name in ("candles_4h.csv", "funding_full.csv"):
        for path in sorted(Path(data_dir).glob(f"*/{name}")):
            st = path.stat()
            out.append((f"{path.parent.name}/{name}", st.st_mtime_ns, st.st_size))
    return tuple(out)


def check_bar_freshness(bar_close_ms: int, timeframe_ms: int, now_ms: int) -> str | None:
    """The newest bar that can already be closed must be present; anything older is stale."""
    expected = (int(now_ms) // timeframe_ms) * timeframe_ms
    if bar_close_ms > now_ms:
        return f"future_bar:{utc_label(bar_close_ms)}"
    if bar_close_ms < expected:
        return f"stale_bar:{utc_label(bar_close_ms)}<{utc_label(expected)}"
    return None


@dataclass(frozen=True)
class LiveQuote:
    last: Decimal
    half_spread_bps: Decimal | None  # None when the ticker carries no usable bid/ask


def parse_live_quotes(payload: Any, inst_ids: Sequence[str], now_ms: int) -> tuple[dict[str, LiveQuote], str | None]:
    """Parse OKX ``/market/tickers``. All requested instruments must have a current positive price."""
    rows = payload.get("data") if isinstance(payload, dict) else None
    want = set(inst_ids)
    quotes: dict[str, LiveQuote] = {}
    bad: dict[str, str] = {}
    for row in rows if isinstance(rows, list) else []:
        inst = str(row.get("instId") or "") if isinstance(row, dict) else ""
        if inst not in want:
            continue
        last = _positive(row.get("last"))
        ts = str(row.get("ts") or "")
        if last is None:
            bad[inst] = "price"
        elif not ts.isdigit() or abs(int(now_ms) - int(ts)) > LIVE_QUOTE_MAX_AGE_MS:
            bad[inst] = "ts"
        else:
            bid, ask = _positive(row.get("bidPx")), _positive(row.get("askPx"))
            half = None
            if bid is not None and ask is not None and ask >= bid:
                half = (ask - bid) / (ask + bid) * D("10000")
            quotes[inst] = LiveQuote(last=last, half_spread_bps=half)
    missing = sorted(want - set(quotes))
    if missing:
        detail = ",".join(f"{s}({bad.get(s, 'absent')})" for s in missing)
        return {}, f"live_quote_unavailable:{detail}"
    return quotes, None


def _positive(raw: Any) -> Decimal | None:
    try:
        val = D(str(raw))
    except (ArithmeticError, ValueError):
        return None
    return val if val.is_finite() and val > ZERO else None


def _snap_hour(ts_ms: int) -> int:
    off = ts_ms % HOUR_MS
    return ts_ms - off if off < FUNDING_JITTER_MS else ts_ms


class ArchiveTape:
    """Funding settlements and 4H closes per instrument, reloaded whenever the archive file changes."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self._cache: dict[tuple[str, str], tuple[tuple[int, int], dict[int, Decimal]]] = {}

    def _series(self, inst_id: str, name: str, key_col: str, val_col: str) -> dict[int, Decimal]:
        path = self.data_dir / inst_id / name
        if not path.is_file():
            return {}
        st = path.stat()
        sig = (st.st_mtime_ns, st.st_size)
        hit = self._cache.get((inst_id, name))
        if hit is not None and hit[0] == sig:
            return hit[1]
        with path.open("r", encoding="utf-8", newline="") as fh:
            series = {_snap_hour(int(row[key_col])): D(row[val_col]) for row in csv.DictReader(fh)}
        self._cache[(inst_id, name)] = (sig, series)
        return series

    def funding(self, inst_id: str) -> dict[int, Decimal]:
        """Settlement time (snapped to the hour) -> realized funding rate."""
        return self._series(inst_id, "funding_full.csv", "funding_time_ms", "funding_rate")

    def funding_between(self, inst_id: str, after_ms: int, through_ms: int) -> tuple[list[tuple[int, Decimal]], int | None]:
        """Settlements in ``(after_ms, through_ms]`` plus the first 8H settlement that is missing, if any."""
        series = self.funding(inst_id)
        grid = (after_ms // FUNDING_GRID_MS + 1) * FUNDING_GRID_MS
        while grid <= through_ms:
            if grid not in series:
                return [], grid
            grid += FUNDING_GRID_MS
        return sorted((ts, r) for ts, r in series.items() if after_ms < ts <= through_ms), None

    def daily_funding(self, inst_id: str, day_open_ms: int) -> Decimal | None:
        """Summed funding of one UTC day, or None when any of its 8H settlements is missing."""
        series = self.funding(inst_id)
        if any(day_open_ms + k * FUNDING_GRID_MS not in series for k in range(3)):
            return None
        return sum((series.get(day_open_ms + h * HOUR_MS, ZERO) for h in range(24)), ZERO)

    def close_at(self, inst_id: str, ts_ms: int) -> Decimal | None:
        """Close of the 4H bar that ends exactly at ``ts_ms``."""
        return self._series(inst_id, "candles_4h.csv", "open_time_ms", "close").get(ts_ms - FOUR_H_MS)


def last_closed_day_index(common_days: Sequence[int], now_ms: int) -> int:
    """Index of the newest day already closed at ``now_ms`` (-1 when there is none); never looks ahead."""
    idx = len(common_days) - 1
    while idx >= 0 and common_days[idx] + DAY_MS > now_ms:
        idx -= 1
    return idx


def check_daily_window(
    *,
    common_days: Sequence[int],
    eval_end: int,
    closes_by_sym: Mapping[str, Sequence[Any]],
    symbols: Sequence[str],
    history_days: int,
    candle_days: int,
    funding_days: int,
    tape: ArchiveTape,
    now_ms: int,
) -> str | None:
    """Reason why the daily inputs ending at ``eval_end`` cannot produce a trustworthy signal, or None.

    The calendar must be gap-free over ``history_days``; every symbol needs a price over ``candle_days`` and
    all funding settlements over ``funding_days``. One missing symbol blocks the slot: dropping it from the
    universe would silently flatten a position held in it.
    """
    if eval_end + 1 < max(history_days, candle_days, funding_days):
        return f"insufficient_archive_days:{eval_end + 1}<{max(history_days, candle_days, funding_days)}"
    stale = check_bar_freshness(common_days[eval_end] + DAY_MS, DAY_MS, now_ms)
    if stale is not None:
        return stale
    for i in range(eval_end - history_days + 2, eval_end + 1):
        if common_days[i] - common_days[i - 1] != DAY_MS:
            return f"bar_gap:{utc_label(common_days[i - 1])}->{utc_label(common_days[i])}"
    for sym in symbols:
        closes = closes_by_sym.get(sym) or ()
        if len(closes) <= eval_end or any(
            not closes[i] > 0 for i in range(eval_end - candle_days + 1, eval_end + 1)
        ):
            return f"missing_candles:{sym}"
    for sym in symbols:
        gone = [
            d for d in common_days[eval_end - funding_days + 1 : eval_end + 1] if tape.daily_funding(sym, d) is None
        ]
        if gone:
            return f"missing_funding:{sym}:{len(gone)}d_from_{utc_label(gone[0])}"
    return None


@dataclass(frozen=True)
class SlotMarket:
    """What one tick may trust. ``marks`` is empty when no price is trustworthy; ``targets`` runs only on a new bar."""

    reason: str | None = None  # None = the signal inputs are complete and current
    bar_close_ms: int | None = None
    marks: dict[str, Decimal] = field(default_factory=dict)
    as_of_ms: int | None = None
    half_spread_bps: dict[str, Decimal] = field(default_factory=dict)
    notes: tuple[str, ...] = ()
    # equity -> (ok, status, targets, notes)
    targets: Callable[[Decimal], tuple[bool, str, dict[str, Decimal], list[str]]] | None = None


def stress_correlation(
    slot_equity: Mapping[int, Decimal],
    core_returns: Mapping[int, Decimal],
    *,
    drawdown_pct: Decimal,
) -> tuple[Decimal | None, int]:
    """K5: correlation of daily returns on the days the three-core book sits in a drawdown >= ``drawdown_pct``.

    Keys are UTC day-close timestamps. Returns ``(correlation or None, number of stress days compared)``.
    """
    pairs: list[tuple[Decimal, Decimal]] = []
    eq = peak = D("1")
    for day in sorted(core_returns):
        eq *= D("1") + core_returns[day]
        peak = max(peak, eq)
        prev, cur = slot_equity.get(day - DAY_MS), slot_equity.get(day)
        if (peak - eq) / peak * D("100") >= drawdown_pct and prev and cur is not None:
            pairs.append((cur / prev - D("1"), core_returns[day]))
    n = len(pairs)
    if n < 2:
        return None, n
    mx = sum((x for x, _ in pairs), ZERO) / D(n)
    my = sum((y for _, y in pairs), ZERO) / D(n)
    sxx = sum(((x - mx) ** 2 for x, _ in pairs), ZERO)
    syy = sum(((y - my) ** 2 for _, y in pairs), ZERO)
    if sxx <= ZERO or syy <= ZERO:
        return None, n
    return sum(((x - mx) * (y - my) for x, y in pairs), ZERO) / (sxx * syy).sqrt(), n
