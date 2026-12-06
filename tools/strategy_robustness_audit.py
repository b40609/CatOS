"""Offline robustness audit for CatOS Lite directional strategies (MCPT, DSR, Lag Decay, Donchian 2D Plateau & PBO).

Zero network calls, zero modifications to ``catos/`` or ``catos_lite/``, zero interference with port 8770.
Uses the verified 5-year local OKX dataset in ``data/okx/btcdom-research/`` and reuses
``catos.research_overfit`` (Bailey & Lopez de Prado DSR & CSCV PBO) for strict statistical evaluation.

Usage:
    .venv/Scripts/python.exe -B tools/strategy_robustness_audit.py
    .venv/Scripts/python.exe -B tools/strategy_robustness_audit.py --perms 1000 --seed 42
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
import statistics
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from catos import research_overfit as overfit
from catos_lite.ledger import DAY_MS, MarketSeriesStore
from catos_lite.strategies import (
    ALL_10_SWAPS,
    CARRY_3_COINS,
    DONCHIAN_ENSEMBLE_CHANNELS,
    TREND_9_SWAPS,
    DailyBar,
    compute_core_tsmom_1d,
    compute_spot_swap_carry_3,
    compute_xsmom_14d_stagger7,
)

D = Decimal
SQRT_365 = math.sqrt(365.0)
FOUR_H_MS = 4 * 3_600_000

DEFAULT_OUT = REPO / "reports" / "robustness-audit-20261206" / "results.json"
DEFAULT_DATA_DIR = REPO / "data" / "okx" / "btcdom-research"

# Matches live demo allocation across the 3 active directional strategies (normalized 31:30:30)
DIRECTIONAL_WEIGHTS: dict[str, float] = {
    "core_tsmom_1d": 31.0 / 91.0,
    "donchian_ens_9": 30.0 / 91.0,
    "xsmom_14d_stagger7": 30.0 / 91.0,
}

# Fee assumptions aligned with catos_lite/backtest_lite.py & OKX LV1 reality (total one-way bps including slippage)
STRATEGY_COST_BPS: dict[str, float] = {
    "core_tsmom_1d": 5.0,       # MAKER_CHASE blended conservative (backtest_lite default 5 bps)
    "donchian_ens_9": 7.0,      # Strict TAKER 5 bps + 2 bps slippage
    "xsmom_14d_stagger7": 5.0,  # MAKER_CHASE blended conservative
    "carry_3_spot_swap": 8.0,   # Spot/swap leg conservative
}

DONCHIAN_GRID_ENTRIES: tuple[int, ...] = (10, 15, 20, 30, 40, 60, 90, 120, 180, 240)
DONCHIAN_GRID_EXITS: tuple[int, ...] = (5, 10, 15, 20, 30, 45, 60, 90, 120)


@dataclass(frozen=True)
class AuditDataset:
    common_days: list[int]
    dates: list[str]
    swaps: tuple[str, ...]
    daily_open: dict[str, list[float]]
    daily_high: dict[str, list[float]]
    daily_low: dict[str, list[float]]
    daily_close: dict[str, list[float]]
    daily_funding: dict[str, list[float]]  # aligned with common_days (funding paid at bar close)
    bar4h_close_by_sym: dict[str, dict[int, float]]  # open_time_ms -> close price


def load_4h_close_map(data_dir: Path, symbols: tuple[str, ...]) -> dict[str, dict[int, float]]:
    """Load 4H close price lookup maps keyed by 4H bar close_time_ms (open_time_ms + 4h)."""
    out: dict[str, dict[int, float]] = {}
    for sym in symbols:
        csv_path = data_dir / sym / "candles_4h.csv"
        if not csv_path.is_file():
            continue
        sym_map: dict[int, float] = {}
        with csv_path.open("r", encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                ts_open = int(row["open_time_ms"])
                sym_map[ts_open + FOUR_H_MS] = float(row["close"])
        out[sym] = sym_map
    return out


def build_dataset(repo: Path = REPO, data_dir: Path = DEFAULT_DATA_DIR) -> tuple[MarketSeriesStore, AuditDataset]:
    """Load the complete 5-year OKX archive aligned on TREND_9_SWAPS (no truncation by BNB's later listing).

    BNB-USDT-SWAP (listed 2022-12-23) is zero-padded prior to listing so XSMOM naturally skips it until
    sufficient history exists — zero look-ahead, zero truncation of 2023 for the other 9 coins.
    """
    if not (data_dir / "BTC-USDT-SWAP" / "candles_4h.csv").is_file():
        raise RuntimeError(f"Missing real OKX archive in {data_dir}")

    # Load full 4H -> 1D bars and funding per coin without MarketSeriesStore's 1600-day / 10-coin intersection cap
    raw_days_by_sym: dict[str, dict[int, DailyBar]] = {}
    raw_funding_by_coin: dict[str, dict[int, Decimal]] = {}
    for sym in ALL_10_SWAPS:
        cpath = data_dir / sym / "candles_4h.csv"
        if not cpath.is_file():
            continue
        buckets: dict[int, list[tuple[int, Decimal, Decimal, Decimal, Decimal]]] = {}
        with cpath.open("r", encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                ms = int(row["open_time_ms"])
                day = (ms // DAY_MS) * DAY_MS
                buckets.setdefault(day, []).append(
                    (ms, D(row["open"]), D(row["high"]), D(row["low"]), D(row["close"]))
                )
        dmap: dict[int, DailyBar] = {}
        for day in sorted(buckets):
            pts = sorted(buckets[day], key=lambda x: x[0])
            if len(pts) < 6:
                continue
            dmap[day] = DailyBar(
                open_time_ms=day,
                open=pts[0][1],
                high=max(p[2] for p in pts),
                low=min(p[3] for p in pts),
                close=pts[-1][4],
            )
        raw_days_by_sym[sym] = dmap

        fpath = data_dir / sym / "funding_full.csv"
        coin = sym.split("-")[0]
        fmap: dict[int, Decimal] = {}
        if fpath.is_file():
            with fpath.open("r", encoding="utf-8", newline="") as fh:
                for row in csv.DictReader(fh):
                    ms = int(row["funding_time_ms"])
                    day = (ms // DAY_MS) * DAY_MS
                    fmap[day] = fmap.get(day, D("0")) + D(row["funding_rate"])
        raw_funding_by_coin[coin] = fmap

    core_syms = [s for s in TREND_9_SWAPS if s in raw_days_by_sym]
    common = set(raw_days_by_sym[core_syms[0]].keys())
    for sym in core_syms[1:]:
        common &= set(raw_days_by_sym[sym].keys())
    common_days = sorted(common)

    # Construct a compatible MarketSeriesStore-like container holding the full 5-year calendar
    store = MarketSeriesStore(data_dir)
    if store.source != "okx_local_archive":
        raise RuntimeError(f"Refusing to run robustness audit on {store.source}; expected okx_local_archive in {data_dir}")
    store.common_days = common_days
    store.daily_funding_by_coin = raw_funding_by_coin
    zero_bar_cache = {d: DailyBar(d, D("0"), D("0"), D("0"), D("0")) for d in common_days}
    store.daily_bars = {
        sym: [raw_days_by_sym[sym].get(d, zero_bar_cache[d]) for d in common_days]
        for sym in ALL_10_SWAPS
        if sym in raw_days_by_sym
    }
    # Reload full spot closes for carry reference across full 5-year calendar
    for coin in CARRY_3_COINS:
        sp = f"{coin}-USDT"
        cpath = data_dir / sp / "candles_4h.csv"
        smap: dict[int, Decimal] = {}
        if cpath.is_file():
            with cpath.open("r", encoding="utf-8", newline="") as fh:
                for row in csv.DictReader(fh):
                    ms = int(row["open_time_ms"])
                    day = (ms // DAY_MS) * DAY_MS
                    smap[day] = D(row["close"])
        store.spot_closes[sp] = smap

    swaps = tuple(s for s in ALL_10_SWAPS if s in store.daily_bars)
    dates = [datetime.fromtimestamp((d + DAY_MS) / 1000, tz=UTC).strftime("%Y-%m-%d") for d in common_days]
    d_open: dict[str, list[float]] = {}
    d_high: dict[str, list[float]] = {}
    d_low: dict[str, list[float]] = {}
    d_close: dict[str, list[float]] = {}
    d_fund: dict[str, list[float]] = {}
    for sym in swaps:
        bars = store.daily_bars[sym]
        d_open[sym] = [float(b.open) for b in bars]
        d_high[sym] = [float(b.high) for b in bars]
        d_low[sym] = [float(b.low) for b in bars]
        d_close[sym] = [float(b.close) for b in bars]
        coin = sym.split("-")[0]
        fmap = store.daily_funding_by_coin.get(coin, {})
        d_fund[sym] = [float(fmap.get(day_ms, D("0"))) for day_ms in common_days]

    bar4h_map = load_4h_close_map(data_dir, swaps)
    ds = AuditDataset(
        common_days=common_days,
        dates=dates,
        swaps=swaps,
        daily_open=d_open,
        daily_high=d_high,
        daily_low=d_low,
        daily_close=d_close,
        daily_funding=d_fund,
        bar4h_close_by_sym=bar4h_map,
    )
    return store, ds


def _sample_daily_vol_float(closes: list[float], end_idx: int, lookback: int = 60) -> float | None:
    if end_idx < lookback:
        return None
    rets: list[float] = []
    for i in range(end_idx - lookback + 1, end_idx + 1):
        p0 = closes[i - 1]
        p1 = closes[i]
        if p0 <= 0.0:
            return None
        rets.append((p1 / p0) - 1.0)
    if len(rets) < 2:
        return None
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
    return math.sqrt(var) if var > 0.0 else None


def compute_donchian_channel_states(
    highs: list[float],
    lows: list[float],
    closes: list[float],
    entry_n: int,
    exit_n: int,
) -> list[int]:
    """Exact incremental zero-lookahead long-only Donchian state (0/1) for every bar index."""
    n = len(closes)
    states = [0] * n
    in_pos = False
    start = max(entry_n, exit_n)
    for i in range(start, n):
        c = closes[i]
        if not in_pos:
            prev_high = max(highs[i - entry_n : i])
            if c > prev_high:
                in_pos = True
        else:
            prev_low = min(lows[i - exit_n : i])
            if c < prev_low:
                in_pos = False
        states[i] = 1 if in_pos else 0
    return states


def build_donchian_weights(
    ds: AuditDataset,
    *,
    channels: tuple[tuple[int, int], ...] = DONCHIAN_ENSEMBLE_CHANNELS,
    coins: tuple[str, ...] = TREND_9_SWAPS,
    start_idx: int,
    end_idx: int,
    target_ann_vol: float = 0.25,
    max_coin_leverage: float = 0.50,
    vol_lookback: int = 60,
    stateless_window: int | None = None,
) -> list[dict[str, float]]:
    """Compute target exposure weights (as fraction of strategy equity) for each day in [start_idx, end_idx).

    When ``stateless_window`` is set (e.g. 260), reproduces the exact trailing reconstruction window used in
    ``catos_lite.strategies.compute_donchian_ensemble_9`` (``start_i = max(240, idx + 1 - stateless_window)``).
    """
    active_coins = [s for s in coins if s in ds.daily_close]
    n_coins = len(active_coins)
    if n_coins == 0:
        return [{} for _ in range(end_idx - start_idx)]

    n_ch = float(len(channels))
    bucket = 1.0 / float(n_coins)

    chan_states: dict[str, list[list[int]]] | None = None
    if stateless_window is None:
        chan_states = {}
        for sym in active_coins:
            h = ds.daily_high[sym]
            lo = ds.daily_low[sym]
            c = ds.daily_close[sym]
            chan_states[sym] = [compute_donchian_channel_states(h, lo, c, en, ex) for en, ex in channels]

    weights: list[dict[str, float]] = []
    for idx in range(start_idx, end_idx):
        day_w: dict[str, float] = {}
        for sym in active_coins:
            if chan_states is not None:
                active_cnt = sum(st[idx] for st in chan_states[sym])
            else:
                h = ds.daily_high[sym]
                lo = ds.daily_low[sym]
                c = ds.daily_close[sym]
                start_i = max(240, (idx + 1) - int(stateless_window))
                active_cnt = 0
                for en, ex in channels:
                    in_pos = False
                    for i in range(start_i, idx + 1):
                        cc = c[i]
                        if not in_pos:
                            if cc > max(h[i - en : i]):
                                in_pos = True
                        else:
                            if cc < min(lo[i - ex : i]):
                                in_pos = False
                    if in_pos:
                        active_cnt += 1
            if active_cnt <= 0:
                continue
            dvol = _sample_daily_vol_float(ds.daily_close[sym], idx, vol_lookback)
            if dvol is None or dvol <= 0.0:
                continue
            frac = active_cnt / n_ch
            ann_vol = dvol * SQRT_365
            lev = min(max_coin_leverage, (target_ann_vol / ann_vol) * frac)
            w = bucket * lev
            if w > 0.0:
                day_w[sym] = w
        weights.append(day_w)
    return weights


def build_tsmom_weights(
    store: MarketSeriesStore,
    *,
    start_idx: int,
    end_idx: int,
    horizons: tuple[int, ...] = (30, 91, 365),
    target_ann_vol: float = 0.25,
    max_leverage: float = 0.45,
    vol_lookback: int = 60,
    use_exact_decimal: bool = True,
) -> list[dict[str, float]]:
    """Compute daily TSMOM exposure weights on BTC-USDT-SWAP."""
    btc_bars = store.daily_bars["BTC-USDT-SWAP"]
    closes_d = [b.close for b in btc_bars]
    closes_f = [float(c) for c in closes_d]
    weights: list[dict[str, float]] = []
    for idx in range(start_idx, end_idx):
        if use_exact_decimal and horizons == (30, 91, 365):
            allocs = compute_core_tsmom_1d(
                closes_d[: idx + 1],
                equity_usdt=D("10000"),
                target_ann_vol=D(str(target_ann_vol)),
                max_leverage=D(str(max_leverage)),
                vol_lookback=vol_lookback,
            )
            w = float(allocs[0].target_notional_usdt / D("10000")) if allocs else 0.0
        else:
            if idx < max(horizons) or idx < vol_lookback:
                w = 0.0
            else:
                cur = closes_f[idx]
                signs = [1.0 if cur > closes_f[idx - h] else (-1.0 if cur < closes_f[idx - h] else 0.0) for h in horizons]
                sig = sum(signs) / float(len(horizons))
                dvol = _sample_daily_vol_float(closes_f, idx, vol_lookback)
                if dvol is None or dvol <= 0.0:
                    w = 0.0
                else:
                    raw = (target_ann_vol / (dvol * SQRT_365)) * sig
                    w = max(-max_leverage, min(max_leverage, raw))
        weights.append({"BTC-USDT-SWAP": w} if abs(w) > 1e-9 else {})
    return weights


def build_xsmom_weights(
    store: MarketSeriesStore,
    *,
    start_idx: int,
    end_idx: int,
    mom_days: int = 14,
    vol_days: int = 30,
    top_k: int = 2,
    stagger_tranches: int = 7,
) -> list[dict[str, float]]:
    """Compute daily 10-coin cross-sectional momentum weights (exact catos_lite implementation)."""
    all_closes = {s: [b.close for b in store.daily_bars[s]] for s in ALL_10_SWAPS if s in store.daily_bars}
    tranches: list[dict[Decimal, Any]] | None = None
    weights: list[dict[str, float]] = []
    for idx in range(start_idx, end_idx):
        closes_slice = {s: arr[: idx + 1] for s, arr in all_closes.items()}
        day_slot = int(store.common_days[idx] // DAY_MS) % stagger_tranches
        allocs, tranches = compute_xsmom_14d_stagger7(
            closes_slice,
            equity_usdt=D("10000"),
            prev_tranches=tranches,
            day_slot=day_slot,
            mom_days=mom_days,
            vol_days=vol_days,
            top_k=top_k,
            bot_k=top_k,
            stagger_tranches=stagger_tranches,
        )
        day_w: dict[str, float] = {}
        for a in allocs:
            w = float(a.target_notional_usdt / D("10000"))
            if abs(w) > 1e-6:
                day_w[a.inst_id] = w
        weights.append(day_w)
    return weights


def build_carry_reference_returns(
    store: MarketSeriesStore,
    *,
    start_idx: int,
    end_idx: int,
) -> list[float]:
    """Compute daily net returns of 3-coin spot+swap carry over the same evaluation window (reference only)."""
    eq = 1.0
    pos_w: dict[str, float] = {}
    rets: list[float] = []
    for idx in range(start_idx, end_idx):
        day_ms = store.common_days[idx]
        next_day_ms = store.common_days[idx + 1]
        f30: dict[str, Decimal] = {}
        for coin in CARRY_3_COINS:
            fmap = store.daily_funding_by_coin.get(coin, {})
            s30 = sum((fmap.get(store.common_days[j], D("0")) for j in range(max(0, idx - 29), idx + 1)), D("0"))
            f30[coin] = round(s30 * D("100"), 3)
        allocs = compute_spot_swap_carry_3(
            equity_usdt=D("10000"),
            funding_30d_pct_by_coin=f30,
            per_leg_utilization=D("0.60"),
        )
        tgt = {a.inst_id: float(a.target_notional_usdt / D("10000")) for a in allocs if a.target_notional_usdt != D("0")}
        fee = 0.0
        for iid in set(pos_w) | set(tgt):
            w0 = pos_w.get(iid, 0.0)
            w1 = tgt.get(iid, 0.0)
            diff = abs(w1 - w0)
            if diff < 0.005:
                continue
            rate = 0.0008 if not iid.endswith("-SWAP") else 0.0005
            fee += diff * rate
            pos_w[iid] = w1
        pnl = 0.0
        for iid, w in pos_w.items():
            if abs(w) <= 1e-9:
                continue
            if iid.endswith("-SWAP"):
                p0 = float(store.daily_bars[iid][idx].close)
                p1 = float(store.daily_bars[iid][idx + 1].close)
                coin = iid.split("-")[0]
                fr = float(store.daily_funding_by_coin.get(coin, {}).get(next_day_ms, D("0")))
                pnl += w * ((p1 / p0 - 1.0) - fr) if p0 > 0 else 0.0
            else:
                p0 = float(store.spot_closes.get(iid, {}).get(day_ms, store.daily_bars[f"{iid}-SWAP"][idx].close))
                p1 = float(store.spot_closes.get(iid, {}).get(next_day_ms, store.daily_bars[f"{iid}-SWAP"][idx + 1].close))
                pnl += w * (p1 / p0 - 1.0) if p0 > 0 else 0.0
        r = pnl - fee
        eq = max(1e-6, eq * (1.0 + r))
        rets.append(r)
    return rets


def simulate_weights_returns(
    ds: AuditDataset,
    weights: list[dict[str, float]],
    *,
    start_idx: int,
    fee_bps: float = 5.0,
    rebalance_buffer: float = 0.12,
    delay_days: int = 0,
    delay_hours: int = 0,
) -> list[float]:
    """Simulate daily portfolio returns from target exposure weights with 12% buffer, fees, funding & optional lag.

    - ``delay_days``: signal computed at day ``t`` is executed at day ``t + delay_days`` close.
    - ``delay_hours``: signal computed at day ``t`` 00:00 UTC close is executed ``delay_hours`` later using
      actual 4H bar closes (0, 4, 8, 12, 24h), modeling PC sleep / OKX 50013 retry catch-up delay.
    """
    n = len(weights)
    fee_rate = fee_bps / 10_000.0
    held: dict[str, float] = {}
    rets: list[float] = []

    for step in range(n):
        idx = start_idx + step
        sig_step = step - delay_days
        target = weights[sig_step] if sig_step >= 0 else {}

        # Apply 12% same-direction rebalance buffer (aligned with catos_lite/backtest_lite.py)
        next_held: dict[str, float] = {}
        traded_delta: dict[str, float] = {}
        turnover = 0.0
        for sym in set(held) | set(target):
            w0 = held.get(sym, 0.0)
            w1 = target.get(sym, 0.0)
            diff = w1 - w0
            same_dir = (w0 > 0.0 and w1 > 0.0) or (w0 < 0.0 and w1 < 0.0)
            if abs(diff) < 1e-6 or (same_dir and abs(diff) < abs(w0) * rebalance_buffer):
                if abs(w0) > 1e-9:
                    next_held[sym] = w0
            else:
                if abs(w1) > 1e-9:
                    next_held[sym] = w1
                traded_delta[sym] = diff
                turnover += abs(diff)

        fee_drag = turnover * fee_rate
        day_close_ms = ds.common_days[idx] + DAY_MS

        # PnL accrual from day idx close -> day idx+1 close
        pnl = 0.0
        if delay_hours > 0 and traded_delta:
            exec_ms = day_close_ms + delay_hours * 3_600_000
            for sym in set(held) | set(next_held):
                p0 = ds.daily_close[sym][idx]
                p1 = ds.daily_close[sym][idx + 1]
                if p0 <= 0.0:
                    continue
                w_old = held.get(sym, 0.0)
                w_new = next_held.get(sym, 0.0)
                fr = ds.daily_funding[sym][idx + 1]
                p_exec = ds.bar4h_close_by_sym.get(sym, {}).get(exec_ms)
                if p_exec is not None and p_exec > 0.0 and sym in traded_delta:
                    # Old position held [t_close, t_exec]; new position held [t_exec, t+1_close]
                    r_pre = (p_exec / p0) - 1.0
                    r_post = (p1 / p_exec) - 1.0
                    frac_post = max(0.0, 1.0 - delay_hours / 24.0)
                    pnl += w_old * r_pre + w_new * r_post - (w_old * (1.0 - frac_post) + w_new * frac_post) * fr
                else:
                    # Fallback if 4H timestamp missing (e.g., delay_hours == 24 equals next day close)
                    eff_w = w_old if delay_hours >= 24 else w_new
                    pnl += eff_w * (((p1 / p0) - 1.0) - fr)
        else:
            for sym, w in next_held.items():
                p0 = ds.daily_close[sym][idx]
                p1 = ds.daily_close[sym][idx + 1]
                if p0 <= 0.0:
                    continue
                fr = ds.daily_funding[sym][idx + 1]
                pnl += w * (((p1 / p0) - 1.0) - fr)

        rets.append(pnl - fee_drag)
        held = next_held

    return rets


def summarize_returns(rets: list[float]) -> dict[str, float]:
    """Compute standard performance metrics from daily simple returns."""
    n = len(rets)
    if n < 2:
        return {"days": n, "total_return_pct": 0.0, "cagr_pct": 0.0, "sharpe": 0.0, "max_drawdown_pct": 0.0, "ann_vol_pct": 0.0}
    eq = 1.0
    peak = 1.0
    max_dd = 0.0
    for r in rets:
        eq = max(1e-6, eq * (1.0 + r))
        peak = max(peak, eq)
        dd = (peak - eq) / peak
        max_dd = max(max_dd, dd)
    mean = sum(rets) / n
    var = sum((r - mean) ** 2 for r in rets) / (n - 1)
    std = math.sqrt(var) if var > 0.0 else 0.0
    sharpe_ann = (mean / std) * SQRT_365 if std > 0.0 else 0.0
    years = n / 365.0
    cagr = ((eq ** (1.0 / years)) - 1.0) if (years > 0.0 and eq > 0.0) else -1.0
    return {
        "days": n,
        "total_return_pct": round((eq - 1.0) * 100.0, 2),
        "cagr_pct": round(cagr * 100.0, 2),
        "sharpe": round(sharpe_ann, 3),
        "per_bar_sharpe": round(mean / std if std > 0.0 else 0.0, 6),
        "max_drawdown_pct": round(max_dd * 100.0, 2),
        "ann_vol_pct": round(std * SQRT_365 * 100.0, 2),
        "win_day_rate_pct": round(sum(1 for r in rets if r > 0.0) / n * 100.0, 1),
    }


def run_mcpt(
    ds: AuditDataset,
    weights: list[dict[str, float]],
    *,
    start_idx: int,
    fee_bps: float = 5.0,
    n_perms: int = 1000,
    block_size: int = 5,
    seed: int = 42,
) -> dict[str, Any]:
    """Monte Carlo Permutation Test with both Circular Time-Shift and 5-day Block Permutation.

    H0: Strategy daily exposures have no predictive alignment with future market returns.
    Both methods preserve cross-asset correlations, volatility clustering, and transaction cost structure.
    """
    n = len(weights)
    real_rets = simulate_weights_returns(ds, weights, start_idx=start_idx, fee_bps=fee_bps)
    real_stats = summarize_returns(real_rets)
    real_sharpe = real_stats["sharpe"]
    real_tot = real_stats["total_return_pct"]

    # Precompute daily held weights & fee drags (fixed strategy path) + per-day net asset return matrix
    held_series: list[dict[str, float]] = []
    fee_series: list[float] = []
    held: dict[str, float] = {}
    fee_rate = fee_bps / 10_000.0
    for target in weights:
        next_held: dict[str, float] = {}
        turnover = 0.0
        for sym in set(held) | set(target):
            w0 = held.get(sym, 0.0)
            w1 = target.get(sym, 0.0)
            diff = w1 - w0
            same_dir = (w0 > 0.0 and w1 > 0.0) or (w0 < 0.0 and w1 < 0.0)
            if abs(diff) < 1e-6 or (same_dir and abs(diff) < abs(w0) * 0.12):
                if abs(w0) > 1e-9:
                    next_held[sym] = w0
            else:
                if abs(w1) > 1e-9:
                    next_held[sym] = w1
                turnover += abs(diff)
        held_series.append(next_held)
        fee_series.append(turnover * fee_rate)
        held = next_held

    # Net asset return (price return - funding) for each day step in [0, n)
    syms = ds.swaps
    sym_idx = {s: i for i, s in enumerate(syms)}
    asset_ret_rows: list[list[float]] = []
    for step in range(n):
        idx = start_idx + step
        row = []
        for s in syms:
            p0 = ds.daily_close[s][idx]
            p1 = ds.daily_close[s][idx + 1]
            fr = ds.daily_funding[s][idx + 1]
            row.append(((p1 / p0) - 1.0 - fr) if p0 > 0.0 else 0.0)
        asset_ret_rows.append(row)

    # Compact sparse representation of held_series: list of list[(sym_i, weight)]
    sparse_held: list[list[tuple[int, float]]] = [
        [(sym_idx[s], w) for s, w in h.items() if s in sym_idx] for h in held_series
    ]

    def _eval_perm(perm_indices: list[int]) -> tuple[float, float]:
        eq = 1.0
        s1 = 0.0
        s2 = 0.0
        for step in range(n):
            row = asset_ret_rows[perm_indices[step]]
            pnl = 0.0
            for si, w in sparse_held[step]:
                pnl += w * row[si]
            r = pnl - fee_series[step]
            eq = max(1e-6, eq * (1.0 + r))
            s1 += r
            s2 += r * r
        mean = s1 / n
        var = max(0.0, (s2 - n * mean * mean) / (n - 1))
        sh = (mean / math.sqrt(var)) * SQRT_365 if var > 1e-18 else 0.0
        return sh, (eq - 1.0) * 100.0

    rng = random.Random(seed)

    # 1. Circular Time-Shift (excluding near-zero offsets within +-15 days)
    valid_shifts = list(range(16, max(17, n - 15)))
    circ_sharpes: list[float] = []
    circ_ge_sh = 0
    circ_ge_ret = 0
    for _ in range(n_perms):
        shift = rng.choice(valid_shifts)
        perm_idx = [(i + shift) % n for i in range(n)]
        sh, tot = _eval_perm(perm_idx)
        circ_sharpes.append(sh)
        if sh >= real_sharpe:
            circ_ge_sh += 1
        if tot >= real_tot:
            circ_ge_ret += 1

    # 2. Block Permutation (block_size=5 days, cross-asset synchronized)
    blocks = [list(range(i, min(i + block_size, n))) for i in range(0, n, block_size)]
    blk_sharpes: list[float] = []
    blk_ge_sh = 0
    blk_ge_ret = 0
    for _ in range(n_perms):
        order = list(range(len(blocks)))
        rng.shuffle(order)
        perm_idx = [idx for bi in order for idx in blocks[bi]]
        sh, tot = _eval_perm(perm_idx)
        blk_sharpes.append(sh)
        if sh >= real_sharpe:
            blk_ge_sh += 1
        if tot >= real_tot:
            blk_ge_ret += 1

    p_circ_sh = (1 + circ_ge_sh) / (1 + n_perms)
    p_circ_ret = (1 + circ_ge_ret) / (1 + n_perms)
    p_blk_sh = (1 + blk_ge_sh) / (1 + n_perms)
    p_blk_ret = (1 + blk_ge_ret) / (1 + n_perms)

    return {
        "n_perms": n_perms,
        "seed": seed,
        "block_size_days": block_size,
        "real_sharpe": real_sharpe,
        "real_total_return_pct": real_tot,
        "circular_shift": {
            "p_value_sharpe": round(p_circ_sh, 4),
            "p_value_return": round(p_circ_ret, 4),
            "null_median_sharpe": round(statistics.median(circ_sharpes), 3),
            "null_p95_sharpe": round(sorted(circ_sharpes)[int(0.95 * len(circ_sharpes))], 3),
            "significant_5pct": p_circ_sh < 0.05,
        },
        "block_permutation": {
            "p_value_sharpe": round(p_blk_sh, 4),
            "p_value_return": round(p_blk_ret, 4),
            "null_median_sharpe": round(statistics.median(blk_sharpes), 3),
            "null_p95_sharpe": round(sorted(blk_sharpes)[int(0.95 * len(blk_sharpes))], 3),
            "significant_5pct": p_blk_sh < 0.05,
        },
    }


def compute_dsr_report(
    rets: list[float],
    *,
    empirical_trial_sharpes: list[float],
    n_grid: tuple[int, ...] = (10, 30, 100),
) -> dict[str, Any]:
    """Compute strict Bailey & Lopez de Prado (2014) DSR via catos.research_overfit."""
    stats = overfit.moments(rets)
    obs_sr = overfit.sharpe(rets)
    psr_zero = overfit.probabilistic_sharpe(obs_sr, 0.0, stats)

    # Empirical cross-trial variance of per-bar Sharpe (fallback to conservative 0.35 annualized std)
    fallback_var = (0.35 / SQRT_365) ** 2
    if len(empirical_trial_sharpes) >= 2:
        m = sum(empirical_trial_sharpes) / len(empirical_trial_sharpes)
        emp_var = sum((x - m) ** 2 for x in empirical_trial_sharpes) / (len(empirical_trial_sharpes) - 1)
    else:
        emp_var = fallback_var
    use_var = max(emp_var, 1e-10)

    def _table(var_sr: float) -> dict[str, dict[str, float | None]]:
        rows: dict[str, dict[str, float | None]] = {}
        for n_trials in n_grid:
            bench = overfit.expected_max_sharpe(var_sr, n_trials)
            dsr = overfit.probabilistic_sharpe(obs_sr, bench, stats)
            rows[f"N={n_trials}"] = {
                "expected_max_sharpe_ann": round(bench * SQRT_365, 3),
                "dsr": round(dsr, 4) if dsr is not None else None,
            }
        return rows

    return {
        "bars": stats.count,
        "observed_sharpe_ann": round(obs_sr * SQRT_365, 3),
        "observed_per_bar_sharpe": round(obs_sr, 6),
        "skewness": round(stats.skew, 3),
        "kurtosis_non_excess": round(stats.kurtosis, 3),
        "psr_vs_zero": round(psr_zero, 4) if psr_zero is not None else None,
        "empirical_family_trials": len(empirical_trial_sharpes),
        "empirical_cross_trial_std_ann": round(math.sqrt(use_var) * SQRT_365, 3),
        "dsr_empirical_variance": _table(use_var),
        "dsr_conservative_std_0_35": _table(fallback_var),
    }


def run_lag_stress_test(
    ds: AuditDataset,
    weights: list[dict[str, float]],
    *,
    start_idx: int,
    fee_bps: float = 5.0,
) -> dict[str, Any]:
    """Run both 4H-precision execution lag (0h/4h/8h/12h/24h) and daily bar lag (0d/1d/2d/3d)."""
    by_hours: dict[str, dict[str, float]] = {}
    base_sh = 0.0
    for h in (0, 4, 8, 12, 24):
        rets = simulate_weights_returns(ds, weights, start_idx=start_idx, fee_bps=fee_bps, delay_hours=h)
        st = summarize_returns(rets)
        if h == 0:
            base_sh = st["sharpe"]
        st["sharpe_retention_pct"] = round((st["sharpe"] / base_sh * 100.0), 1) if abs(base_sh) > 1e-6 else 0.0
        by_hours[f"{h}h"] = st

    by_days: dict[str, dict[str, float]] = {}
    for d in (0, 1, 2, 3):
        rets = simulate_weights_returns(ds, weights, start_idx=start_idx, fee_bps=fee_bps, delay_days=d)
        st = summarize_returns(rets)
        st["sharpe_retention_pct"] = round((st["sharpe"] / base_sh * 100.0), 1) if abs(base_sh) > 1e-6 else 0.0
        by_days[f"{d}d"] = st

    return {"intraday_4h_delay": by_hours, "daily_bar_delay": by_days}


def run_donchian_2d_plateau(
    ds: AuditDataset,
    *,
    start_idx: int,
    end_idx: int,
    entries: tuple[int, ...] = DONCHIAN_GRID_ENTRIES,
    exits: tuple[int, ...] = DONCHIAN_GRID_EXITS,
    fee_bps: float = 7.0,
) -> dict[str, Any]:
    """2D Entry x Exit parameter plateau scan on TREND_9_SWAPS + strict CSCV PBO."""
    cells: list[dict[str, Any]] = []
    cell_map: dict[tuple[int, int], float] = {}
    candidate_series: list[list[float]] = []
    per_bar_sharpes: list[float] = []

    for en in entries:
        for ex in exits:
            if ex >= en:
                continue
            w = build_donchian_weights(ds, channels=((en, ex),), start_idx=start_idx, end_idx=end_idx)
            rets = simulate_weights_returns(ds, w, start_idx=start_idx, fee_bps=fee_bps)
            st = summarize_returns(rets)
            is_prod_member = (en, ex) in DONCHIAN_ENSEMBLE_CHANNELS
            cells.append(
                {
                    "entry": en,
                    "exit": ex,
                    "in_prod_ensemble": is_prod_member,
                    "total_return_pct": st["total_return_pct"],
                    "cagr_pct": st["cagr_pct"],
                    "sharpe": st["sharpe"],
                    "max_drawdown_pct": st["max_drawdown_pct"],
                }
            )
            cell_map[(en, ex)] = st["sharpe"]
            candidate_series.append(rets)
            per_bar_sharpes.append(overfit.sharpe(rets))

    total_cells = len(cells)
    sharpes = [c["sharpe"] for c in cells]
    pos_ret = sum(1 for c in cells if c["total_return_pct"] > 0.0)
    sh_ge_05 = sum(1 for s in sharpes if s >= 0.5)
    sh_ge_07 = sum(1 for s in sharpes if s >= 0.7)
    sh_ge_10 = sum(1 for s in sharpes if s >= 1.0)
    best_cell = max(cells, key=lambda c: c["sharpe"]) if cells else None
    worst_cell = min(cells, key=lambda c: c["sharpe"]) if cells else None

    # Neighborhood smoothness: average absolute Sharpe delta between adjacent valid grid cells
    en_idx = {v: i for i, v in enumerate(entries)}
    ex_idx = {v: i for i, v in enumerate(exits)}
    neighbor_diffs: list[float] = []
    for (en, ex), sh in cell_map.items():
        ei, xi = en_idx[en], ex_idx[ex]
        for dei, dxi in ((1, 0), (0, 1)):
            if ei + dei < len(entries) and xi + dxi < len(exits):
                nb = (entries[ei + dei], exits[xi + dxi])
                if nb in cell_map:
                    neighbor_diffs.append(abs(sh - cell_map[nb]))

    pbo = overfit.pbo_cscv(candidate_series, blocks=8)
    sorted_sh = sorted(sharpes)
    q25 = sorted_sh[len(sorted_sh) // 4] if sorted_sh else 0.0
    q75 = sorted_sh[(3 * len(sorted_sh)) // 4] if sorted_sh else 0.0

    return {
        "entries": list(entries),
        "exits": list(exits),
        "total_valid_cells": total_cells,
        "positive_return_cells": pos_ret,
        "positive_return_ratio_pct": round(pos_ret / total_cells * 100.0, 1) if total_cells else 0.0,
        "sharpe_ge_0_5_ratio_pct": round(sh_ge_05 / total_cells * 100.0, 1) if total_cells else 0.0,
        "sharpe_ge_0_7_ratio_pct": round(sh_ge_07 / total_cells * 100.0, 1) if total_cells else 0.0,
        "sharpe_ge_1_0_ratio_pct": round(sh_ge_10 / total_cells * 100.0, 1) if total_cells else 0.0,
        "median_sharpe": round(statistics.median(sharpes), 3) if sharpes else 0.0,
        "iqr_sharpe": round(q75 - q25, 3),
        "avg_adjacent_sharpe_delta": round(sum(neighbor_diffs) / len(neighbor_diffs), 3) if neighbor_diffs else 0.0,
        "best_cell": best_cell,
        "worst_cell": worst_cell,
        "cscv_pbo": (
            {
                "pbo": round(pbo["pbo"], 4),
                "prob_oos_loss": round(pbo["prob_oos_loss"], 4),
                "logit_median": round(pbo["logit_median"], 4),
                "splits": pbo["splits"],
                "blocks": pbo["blocks"],
                "bars_per_block": pbo["bars_per_block"],
            }
            if pbo is not None
            else None
        ),
        "per_bar_sharpes_internal": per_bar_sharpes,
        "cells": cells,
    }


def _combine_weights(
    per_strat_weights: dict[str, list[dict[str, float]]],
    alloc_map: dict[str, float],
    leverage: float = 1.0,
) -> list[dict[str, float]]:
    n = len(next(iter(per_strat_weights.values())))
    combined: list[dict[str, float]] = []
    for step in range(n):
        row: dict[str, float] = {}
        for sid, alloc in alloc_map.items():
            for sym, w in per_strat_weights[sid][step].items():
                row[sym] = row.get(sym, 0.0) + w * alloc * leverage
        combined.append({k: v for k, v in row.items() if abs(v) > 1e-9})
    return combined


def run_full_audit(
    *,
    repo: Path = REPO,
    data_dir: Path = DEFAULT_DATA_DIR,
    n_perms: int = 1000,
    seed: int = 42,
    out_path: Path | None = DEFAULT_OUT,
) -> dict[str, Any]:
    store, ds = build_dataset(repo=repo, data_dir=data_dir)
    n_total = len(ds.common_days)
    start_idx = 366
    end_idx = n_total - 1
    if end_idx <= start_idx + 60:
        raise ValueError(f"insufficient common_days ({n_total}) for full audit")

    # 1. Build base weights for the 3 live directional strategies + normalized 3-core portfolio
    w_tsmom = build_tsmom_weights(store, start_idx=start_idx, end_idx=end_idx)
    # Match production catos_lite.strategies.compute_donchian_ensemble_9 exact 260-bar trailing window
    w_donchian = build_donchian_weights(ds, start_idx=start_idx, end_idx=end_idx, stateless_window=260)
    w_donchian_full_history = build_donchian_weights(ds, start_idx=start_idx, end_idx=end_idx, stateless_window=None)
    w_xsmom = build_xsmom_weights(store, start_idx=start_idx, end_idx=end_idx)
    w_3core_1x = _combine_weights(
        {"core_tsmom_1d": w_tsmom, "donchian_ens_9": w_donchian, "xsmom_14d_stagger7": w_xsmom},
        DIRECTIONAL_WEIGHTS,
        leverage=1.0,
    )
    w_3core_1_5x = _combine_weights(
        {"core_tsmom_1d": w_tsmom, "donchian_ens_9": w_donchian, "xsmom_14d_stagger7": w_xsmom},
        DIRECTIONAL_WEIGHTS,
        leverage=1.5,
    )
    w_3core_2x = _combine_weights(
        {"core_tsmom_1d": w_tsmom, "donchian_ens_9": w_donchian, "xsmom_14d_stagger7": w_xsmom},
        DIRECTIONAL_WEIGHTS,
        leverage=2.0,
    )

    # 2. Donchian 2D parameter plateau + PBO (also supplies empirical cross-trial variance for Donchian DSR)
    donchian_plateau = run_donchian_2d_plateau(ds, start_idx=start_idx, end_idx=end_idx, fee_bps=STRATEGY_COST_BPS["donchian_ens_9"])
    donchian_trial_sharpes = donchian_plateau.pop("per_bar_sharpes_internal")

    # Empirical small family sweeps for TSMOM & XSMOM cross-trial Sharpe variance (strictly for DSR denominator)
    tsmom_family_sharpes: list[float] = []
    for horizons in ((15, 60, 180), (20, 60, 240), (30, 91, 365), (45, 120, 365), (14, 45, 180), (60, 180, 365)):
        for cap in (0.35, 0.45, 0.60):
            wf = build_tsmom_weights(
                store, start_idx=start_idx, end_idx=end_idx, horizons=horizons, max_leverage=cap, use_exact_decimal=False
            )
            rf = simulate_weights_returns(ds, wf, start_idx=start_idx, fee_bps=STRATEGY_COST_BPS["core_tsmom_1d"])
            tsmom_family_sharpes.append(overfit.sharpe(rf))

    xsmom_family_sharpes: list[float] = []
    for md in (7, 10, 14, 21, 30):
        for tk in (1, 2, 3):
            wf = build_xsmom_weights(store, start_idx=start_idx, end_idx=end_idx, mom_days=md, top_k=tk)
            rf = simulate_weights_returns(ds, wf, start_idx=start_idx, fee_bps=STRATEGY_COST_BPS["xsmom_14d_stagger7"])
            xsmom_family_sharpes.append(overfit.sharpe(rf))

    # 3. Full suite per strategy & combined 3-core portfolio
    targets = [
        ("core_tsmom_1d", w_tsmom, STRATEGY_COST_BPS["core_tsmom_1d"], tsmom_family_sharpes),
        ("donchian_ens_9", w_donchian, STRATEGY_COST_BPS["donchian_ens_9"], donchian_trial_sharpes),
        ("xsmom_14d_stagger7", w_xsmom, STRATEGY_COST_BPS["xsmom_14d_stagger7"], xsmom_family_sharpes),
        (
            "directional_3core_1x",
            w_3core_1x,
            5.66,  # Weighted blended cost across 31/30/30
            tsmom_family_sharpes + donchian_trial_sharpes + xsmom_family_sharpes,
        ),
    ]

    strategies_out: dict[str, Any] = {}
    daily_rets_map: dict[str, list[float]] = {}
    for idx_s, (sid, weights, fee_bps, family_srs) in enumerate(targets):
        base_rets = simulate_weights_returns(ds, weights, start_idx=start_idx, fee_bps=fee_bps)
        daily_rets_map[sid] = base_rets
        strategies_out[sid] = {
            "fee_bps": fee_bps,
            "baseline": summarize_returns(base_rets),
            "mcpt": run_mcpt(ds, weights, start_idx=start_idx, fee_bps=fee_bps, n_perms=n_perms, seed=seed + idx_s),
            "dsr": compute_dsr_report(base_rets, empirical_trial_sharpes=family_srs),
            "lag_stress": run_lag_stress_test(ds, weights, start_idx=start_idx, fee_bps=fee_bps),
        }

    # Leverage scaling reference for 3-core (1.0x / 1.5x / 2.0x)
    leverage_scaling = {
        "1.0x": summarize_returns(daily_rets_map["directional_3core_1x"]),
        "1.5x": summarize_returns(simulate_weights_returns(ds, w_3core_1_5x, start_idx=start_idx, fee_bps=5.66)),
        "2.0x": summarize_returns(simulate_weights_returns(ds, w_3core_2x, start_idx=start_idx, fee_bps=5.66)),
    }

    # Pairwise correlation matrix among the 3 directional strategies + carry reference
    carry_rets = build_carry_reference_returns(store, start_idx=start_idx, end_idx=end_idx)
    corr_keys = ["core_tsmom_1d", "donchian_ens_9", "xsmom_14d_stagger7", "carry_3_spot_swap"]
    series_for_corr = {
        "core_tsmom_1d": daily_rets_map["core_tsmom_1d"],
        "donchian_ens_9": daily_rets_map["donchian_ens_9"],
        "xsmom_14d_stagger7": daily_rets_map["xsmom_14d_stagger7"],
        "carry_3_spot_swap": carry_rets,
    }
    corr_matrix: dict[str, dict[str, float]] = {}
    for a in corr_keys:
        corr_matrix[a] = {}
        xa = series_for_corr[a]
        ma = sum(xa) / len(xa)
        sa = math.sqrt(sum((v - ma) ** 2 for v in xa))
        for b in corr_keys:
            xb = series_for_corr[b]
            mb = sum(xb) / len(xb)
            sb = math.sqrt(sum((v - mb) ** 2 for v in xb))
            cov = sum((va - ma) * (vb - mb) for va, vb in zip(xa, xb))
            corr_matrix[a][b] = round(cov / (sa * sb), 3) if sa > 0 and sb > 0 else 0.0

    # Yearly breakdown for 3-core 1x & each directional strategy
    yearly: dict[str, dict[str, dict[str, float]]] = {}
    eval_dates = ds.dates[start_idx:end_idx]
    years = sorted({d[:4] for d in eval_dates})
    for sid in ("core_tsmom_1d", "donchian_ens_9", "xsmom_14d_stagger7", "directional_3core_1x"):
        yearly[sid] = {}
        r_all = daily_rets_map[sid]
        for yr in years:
            sub = [r for d, r in zip(eval_dates, r_all) if d.startswith(yr)]
            if len(sub) >= 10:
                yearly[sid][yr] = summarize_returns(sub)

    # Recent sub-period check (2024-01-01 ~ end) to expose any 2025-2026 regime decay transparently
    recent_offset = next((i for i, d in enumerate(eval_dates) if d >= "2024-01-01"), 0)
    recent_subperiod: dict[str, Any] = {}
    for sid, weights, fee_bps, _ in targets:
        r_sub = daily_rets_map[sid][recent_offset:]
        recent_subperiod[sid] = {
            "start_date": eval_dates[recent_offset],
            "end_date": eval_dates[-1],
            "metrics": summarize_returns(r_sub),
            "mcpt": run_mcpt(
                ds,
                weights[recent_offset:],
                start_idx=start_idx + recent_offset,
                fee_bps=fee_bps,
                n_perms=min(n_perms, 500),
                seed=seed + 100,
            ),
        }

    result = {
        "schema": "catos.robustness_audit.v1",
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "data_source": store.source,
        "data_source_label": store.source_label,
        "eval_window": {
            "start_date": ds.dates[start_idx],
            "end_date": ds.dates[end_idx],
            "eval_days": end_idx - start_idx,
            "warmup_days": start_idx,
            "swaps_count": len(ds.swaps),
            "has_4h_intraday_data": len(ds.bar4h_close_by_sym) == len(ds.swaps),
        },
        "config": {
            "n_perms": n_perms,
            "seed": seed,
            "block_size_days": 5,
            "directional_weights": {k: round(v, 4) for k, v in DIRECTIONAL_WEIGHTS.items()},
        },
        "strategies": strategies_out,
        "recent_2024_2026_subperiod": recent_subperiod,
        "leverage_scaling_3core": leverage_scaling,
        "carry_reference": summarize_returns(carry_rets),
        "correlation_matrix": corr_matrix,
        "yearly_breakdown": yearly,
        "donchian_stateful_vs_stateless_check": {
            "prod_stateless_260d": strategies_out["donchian_ens_9"]["baseline"],
            "full_history_stateful": summarize_returns(
                simulate_weights_returns(
                    ds, w_donchian_full_history, start_idx=start_idx, fee_bps=STRATEGY_COST_BPS["donchian_ens_9"]
                )
            ),
        },
        "donchian_2d_plateau": donchian_plateau,
    }
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline robustness audit (MCPT, DSR, Lag Decay, Donchian 2D Plateau)")
    parser.add_argument("--perms", type=int, default=1000, help="number of MCPT permutations (default 1000)")
    parser.add_argument("--seed", type=int, default=42, help="PRNG seed for reproducibility")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="output JSON path")
    args = parser.parse_args(argv)

    res = run_full_audit(n_perms=args.perms, seed=args.seed, out_path=args.out)
    print(f"Audit completed -> {args.out}")
    print(f"Window: {res['eval_window']['start_date']} ~ {res['eval_window']['end_date']} ({res['eval_window']['eval_days']} days)")
    for sid, info in res["strategies"].items():
        b = info["baseline"]
        mc = info["mcpt"]
        dsr = info["dsr"]
        lag4 = info["lag_stress"]["intraday_4h_delay"]["4h"]
        lag24 = info["lag_stress"]["intraday_4h_delay"]["24h"]
        print(
            f"  {sid:22s} | Ret={b['total_return_pct']:+6.2f}% Sh={b['sharpe']:.3f} MDD={b['max_drawdown_pct']:5.2f}% "
            f"| MCPT(circ={mc['circular_shift']['p_value_sharpe']:.4f}, blk={mc['block_permutation']['p_value_sharpe']:.4f}) "
            f"| DSR(N=30)={dsr['dsr_empirical_variance']['N=30']['dsr']} "
            f"| Lag 4h={lag4['sharpe']:.3f} / 24h={lag24['sharpe']:.3f}"
        )
    dp = res["donchian_2d_plateau"]
    pbo_val = dp["cscv_pbo"]["pbo"] if dp["cscv_pbo"] else None
    print(
        f"  Donchian 2D Plateau ({dp['total_valid_cells']} cells): "
        f"pos_ret={dp['positive_return_ratio_pct']}%, Sh>=0.7={dp['sharpe_ge_0_7_ratio_pct']}%, "
        f"med_Sh={dp['median_sharpe']}, PBO={pbo_val}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
