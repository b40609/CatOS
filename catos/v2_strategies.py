"""CatOS V2 candidate strategy signals and Carver risk-budget combiners (pure offline math, zero network).

Implements pre-registered literature specifications with zero look-ahead bias:
  1. Alpha Architect Two-Stage FIP (Frog-in-the-Pan Information Discreteness, Da et al. 2014) XSMOM filter
  2. Rob Carver (`pysystemtrade`) 4-speed continuous EWMAC [-20, +20] + Blended Vol + FDM/IDM + FutureMan SPRING 3D gate
  3. Quantitativo Crypto Uptrend `IBS < 0.15` Mean-Reversion protection leg (1D and 4H bar engines)
  4. Extreme Funding-Rate Z-Score Contrarian Reversion protection leg (symmetric and negative-funding squeeze modes)
"""

from __future__ import annotations

import csv
import itertools
import math
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from catos_lite.ledger import DAY_MS, MarketSeriesStore
from catos_lite.strategies import ALL_10_SWAPS, TREND_9_SWAPS
from tools.strategy_robustness_audit import (
    FOUR_H_MS,
    SQRT_365,
    AuditDataset,
    build_dataset,
)

# Default archive lives inside this checkout (REPO / "data" / "okx" / "btcdom-research").

# Rob Carver (Systematic Trading / pysystemtrade) canonical forecast scalars so E[|forecast|] ~= 10
CARVER_EWMAC_SCALARS: dict[tuple[int, int], float] = {
    (2, 8): 10.60,
    (4, 16): 7.50,
    (8, 32): 5.30,
    (16, 64): 3.75,
    (32, 128): 2.65,
    (64, 256): 1.87,
}

CARVER_DEFAULT_4SPEEDS: tuple[tuple[int, int], ...] = (
    (8, 32),
    (16, 64),
    (32, 128),
    (64, 256),
)


@dataclass(frozen=True)
class Bar4H:
    open_time_ms: int
    close_time_ms: int
    open: float
    high: float
    low: float
    close: float


@dataclass(frozen=True)
class V2Dataset:
    store: MarketSeriesStore
    audit_ds: AuditDataset
    bars_4h: dict[str, list[Bar4H]]
    # Map symbol -> sorted list of close_time_ms for binary search without look-ahead
    close_times_4h: dict[str, list[int]]
    # Funding map at 4H/8H resolution: symbol -> dict[funding_time_ms, rate]
    funding_events_by_sym: dict[str, dict[int, float]]


def resolve_okx_archive_dir(data_dir: Path | str | None = None) -> Path:
    """Resolve read-only local 5-year OKX archive path from explicit arg, env var, or repo data/."""
    candidates: list[Path] = []
    if data_dir is not None:
        candidates.append(Path(data_dir))
    env_dir = os.environ.get("CATOS_OKX_ARCHIVE_DIR")
    if env_dir:
        candidates.append(Path(env_dir))
    candidates.append(REPO / "data" / "okx" / "btcdom-research")
    for cand in candidates:
        if (cand / "BTC-USDT-SWAP" / "candles_4h.csv").is_file():
            return cand
    checked = "、".join(str(c) for c in candidates)
    raise RuntimeError(
        f"找不到本機 OKX 歷史資料目錄（btcdom-research，已檢查：{checked}）。"
        "請先執行 "
        r".venv\Scripts\python.exe -B tools\fetch_okx_multi_research.py "
        r"--output-dir data\okx\btcdom-research --days 1825 "
        "--spot-ids BTC-USDT DOGE-USDT LINK-USDT --resume "
        "抓齊公開歷史資料，或設環境變數 CATOS_OKX_ARCHIVE_DIR 指向既有資料夾（詳見 docs/selfhost-install.md）。"
    )


def load_v2_dataset(data_dir: Path | str | None = None) -> V2Dataset:
    """Load 5-year 1D + 4H candles and funding rates strictly read-only."""
    resolved = resolve_okx_archive_dir(data_dir)
    store, ds = build_dataset(repo=REPO, data_dir=resolved)

    bars_4h: dict[str, list[Bar4H]] = {}
    close_times_4h: dict[str, list[int]] = {}
    funding_events: dict[str, dict[int, float]] = {}

    for sym in ds.swaps:
        cpath = resolved / sym / "candles_4h.csv"
        b_list: list[Bar4H] = []
        if cpath.is_file():
            with cpath.open("r", encoding="utf-8", newline="") as fh:
                for row in csv.DictReader(fh):
                    ot = int(row["open_time_ms"])
                    b_list.append(
                        Bar4H(
                            open_time_ms=ot,
                            close_time_ms=ot + FOUR_H_MS,
                            open=float(row["open"]),
                            high=float(row["high"]),
                            low=float(row["low"]),
                            close=float(row["close"]),
                        )
                    )
        b_list.sort(key=lambda b: b.open_time_ms)
        bars_4h[sym] = b_list
        close_times_4h[sym] = [b.close_time_ms for b in b_list]

        fpath = resolved / sym / "funding_full.csv"
        fmap: dict[int, float] = {}
        if fpath.is_file():
            with fpath.open("r", encoding="utf-8", newline="") as fh:
                for row in csv.DictReader(fh):
                    ft = int(row["funding_time_ms"])
                    fmap[ft] = fmap.get(ft, 0.0) + float(row["funding_rate"])
        funding_events[sym] = fmap

    return V2Dataset(
        store=store,
        audit_ds=ds,
        bars_4h=bars_4h,
        close_times_4h=close_times_4h,
        funding_events_by_sym=funding_events,
    )


def _sample_vol(closes: list[float], end_idx: int, lookback: int) -> float | None:
    if end_idx < lookback or lookback < 2:
        return None
    rets: list[float] = []
    for i in range(end_idx - lookback + 1, end_idx + 1):
        p0 = closes[i - 1]
        p1 = closes[i]
        if p0 <= 0.0 or p1 <= 0.0:
            return None
        rets.append((p1 / p0) - 1.0)
    if len(rets) < 2:
        return None
    m = sum(rets) / len(rets)
    var = sum((r - m) ** 2 for r in rets) / (len(rets) - 1)
    return math.sqrt(var) if var > 1e-16 else None


def _bisect_right_int(arr: list[int], target: int) -> int:
    lo, hi = 0, len(arr)
    while lo < hi:
        mid = (lo + hi) // 2
        if arr[mid] <= target:
            lo = mid + 1
        else:
            hi = mid
    return lo


# ============================================================================
# Stage 1-A: Alpha Architect Two-Stage FIP (Frog-in-the-Pan) XSMOM Filter
# ============================================================================

def compute_fip_id(pret: float, sub_returns: list[float]) -> float:
    """Da, Gurun & Warachka (2014) Information Discreteness:
    ID = sign(PRET) * (%neg - %pos) in [-1, +1].
    More negative ID => smoother continuous 'frog-in-the-pan' trend;
    higher / positive ID => discrete lottery jump or crash spike.
    """
    if not sub_returns or abs(pret) <= 1e-12:
        return 0.0
    n = float(len(sub_returns))
    pct_neg = sum(1 for r in sub_returns if r < 0.0) / n
    pct_pos = sum(1 for r in sub_returns if r > 0.0) / n
    sgn = 1.0 if pret > 0.0 else -1.0
    return sgn * (pct_neg - pct_pos)


def build_xsmom_fip_weights(
    v2: V2Dataset,
    *,
    start_idx: int,
    end_idx: int,
    coins: tuple[str, ...] = ALL_10_SWAPS,
    mom_days: int = 14,
    vol_days: int = 30,
    cand_k: int = 4,
    top_k: int = 2,
    bot_k: int = 2,
    long_id_cap: float = 0.05,
    short_id_cap: float = 0.00,
    subbar: str = "4h",
    require_trend_sign: bool = True,
    short_crash_vol_ratio_cap: float = 2.2,
    stagger_tranches: int = 7,
    gross_leverage: float = 1.0,
) -> list[dict[str, float]]:
    """Two-stage XSMOM + Alpha Architect FIP quality screen with 7-tranche daily stagger.

    Stage 1: Rank active coins by `mom_days` return PRET; take top `cand_k` as long candidates
             and bottom `cand_k` as short candidates (requiring PRET > 0 for longs and PRET < 0
             for shorts when `require_trend_sign=True`).
    Stage 2: Within each candidate pool, sort by FIP Information Discreteness `ID` ascending
             (smooth frog-in-the-pan trends first) and reject lottery/squeeze coins whose `ID`
             exceeds `long_id_cap` / `short_id_cap` or whose short-term volatility exploded
             (`vol_7d / vol_30d > short_crash_vol_ratio_cap`, anti-short-squeeze guard).
             Unfilled slots stay in cash (each selected coin capped at its slot share `0.5 / k`)
             rather than concentrating into single volatile lottery coins.
    """
    ds = v2.audit_ds
    tranches: list[dict[str, float]] = []
    weights: list[dict[str, float]] = []

    for idx in range(start_idx, end_idx):
        day_close_ms = ds.common_days[idx] + DAY_MS
        scored: list[dict[str, Any]] = []

        for sym in coins:
            closes = ds.daily_close.get(sym)
            if not closes or idx < max(mom_days, vol_days, 7):
                continue
            p_now = closes[idx]
            p_past = closes[idx - mom_days]
            if p_now <= 0.0 or p_past <= 0.0:
                continue
            vol = _sample_vol(closes, idx, vol_days)
            if vol is None or vol <= 0.0:
                continue
            vol_fast = _sample_vol(closes, idx, 7) or vol
            vol_ratio = vol_fast / vol if vol > 0.0 else 1.0
            pret = (p_now / p_past) - 1.0

            # Compute sub-period returns strictly <= day_close_ms (zero look-ahead)
            sub_rets: list[float] = []
            if subbar == "4h":
                ct_arr = v2.close_times_4h.get(sym, [])
                b_arr = v2.bars_4h.get(sym, [])
                end_pos = _bisect_right_int(ct_arr, day_close_ms)
                need_bars = mom_days * 6
                if end_pos >= need_bars + 1:
                    window_b = b_arr[end_pos - need_bars - 1 : end_pos]
                    for b0, b1 in itertools.pairwise(window_b):
                        if b0.close > 0.0:
                            sub_rets.append((b1.close / b0.close) - 1.0)
            if not sub_rets:
                for j in range(idx - mom_days + 1, idx + 1):
                    c0 = closes[j - 1]
                    c1 = closes[j]
                    if c0 > 0.0:
                        sub_rets.append((c1 / c0) - 1.0)

            fip_id = compute_fip_id(pret, sub_rets)
            scored.append(
                {
                    "sym": sym,
                    "pret": pret,
                    "vol": vol,
                    "vol_ratio": vol_ratio,
                    "fip_id": fip_id,
                }
            )

        tranche_w: dict[str, float] = {}
        if len(scored) >= top_k + bot_k:
            scored.sort(key=lambda r: (r["pret"], r["sym"]))
            eff_cand = min(cand_k, len(scored) // 2) if cand_k > 0 else len(scored) // 2
            eff_cand = max(eff_cand, max(top_k, bot_k))

            short_pool = scored[:eff_cand]
            long_pool = scored[-eff_cand:]

            if require_trend_sign:
                long_pool = [r for r in long_pool if r["pret"] > 0.0]
                short_pool = [r for r in short_pool if r["pret"] < 0.0]

            # Filter by FIP smoothness and anti-squeeze crash volatility ratio
            long_qualified = [r for r in long_pool if r["fip_id"] <= long_id_cap]
            short_qualified = [
                r
                for r in short_pool
                if r["fip_id"] <= short_id_cap and r["vol_ratio"] <= short_crash_vol_ratio_cap
            ]

            # Stage 2: sort by FIP ID ascending (most negative = smoothest continuous frog-in-the-pan)
            long_qualified.sort(key=lambda r: (r["fip_id"], -r["pret"], r["sym"]))
            short_qualified.sort(key=lambda r: (r["fip_id"], r["pret"], r["sym"]))

            chosen_longs = long_qualified[:top_k]
            chosen_shorts = short_qualified[:bot_k]

            # Scale budget proportionally to filled slots so 1 coin never absorbs full 0.50 gross leg
            if chosen_longs and top_k > 0:
                long_budget = 0.5 * (len(chosen_longs) / float(top_k)) * gross_leverage
                inv_sum = sum(1.0 / r["vol"] for r in chosen_longs)
                for r in chosen_longs:
                    tranche_w[r["sym"]] = long_budget * ((1.0 / r["vol"]) / inv_sum)

            if chosen_shorts and bot_k > 0:
                short_budget = 0.5 * (len(chosen_shorts) / float(bot_k)) * gross_leverage
                inv_sum = sum(1.0 / r["vol"] for r in chosen_shorts)
                for r in chosen_shorts:
                    tranche_w[r["sym"]] = -short_budget * ((1.0 / r["vol"]) / inv_sum)

        day_slot = int(ds.common_days[idx] // DAY_MS) % stagger_tranches
        if len(tranches) != stagger_tranches:
            tranches = [dict(tranche_w) for _ in range(stagger_tranches)]
        else:
            tranches[day_slot] = tranche_w

        agg_w: dict[str, float] = {}
        div = float(stagger_tranches)
        for tr in tranches:
            for s, w in tr.items():
                agg_w[s] = agg_w.get(s, 0.0) + (w / div)

        weights.append({s: w for s, w in agg_w.items() if abs(w) > 1e-4})

    return weights


# ============================================================================
# Stage 1-B: Rob Carver 4-Speed EWMAC [-20, +20] + FDM/IDM + SPRING 3D Filter
# ============================================================================

def _carver_scalar_for_pair(fast: int, slow: int) -> float:
    if (fast, slow) in CARVER_EWMAC_SCALARS:
        return CARVER_EWMAC_SCALARS[(fast, slow)]
    # Analytic expected |forecast| approximation for arbitrary (fast, slow) geometric pair
    # Derived from variance of difference of two random-walk EWMAs:
    # Var(EMA_f - EMA_s) / sigma^2 = 1/(2*f - 1) + 1/(2*s - 1) - 2/(f + s - 1) ... using alpha=2/(L+1):
    af = 2.0 / (fast + 1.0)
    as_ = 2.0 / (slow + 1.0)
    var_diff = (af / (2.0 - af)) + (as_ / (2.0 - as_)) - (2.0 * af * as_ / (af + as_ - af * as_))
    std_diff = math.sqrt(max(var_diff, 1e-8))
    expected_abs = std_diff * math.sqrt(2.0 / math.pi)
    return 10.0 / expected_abs


def _precompute_coin_ewmac_series(
    closes: list[float],
    speeds: tuple[tuple[int, int], ...],
    *,
    fdm: float = 1.26,
    forecast_cap: float = 20.0,
    short_vol_span: int = 36,
    long_vol_window: int = 180,
) -> tuple[list[float], list[float]]:
    """Precompute daily (combined_forecast, blended_daily_return_vol) with zero look-ahead."""
    n = len(closes)
    needed_spans = sorted({sp for pair in speeds for sp in pair})
    ema_map: dict[int, list[float]] = {sp: [0.0] * n for sp in needed_spans}
    last_ema: dict[int, float] = dict.fromkeys(needed_spans, 0.0)
    alphas = {sp: 2.0 / (sp + 1.0) for sp in needed_spans}
    initialized = dict.fromkeys(needed_spans, False)

    alpha_vol = 2.0 / (short_vol_span + 1.0)
    ewma_var = 0.0
    vol_init = False
    last_valid_px = 0.0
    rets_hist: list[float] = []
    blended_vols: list[float] = [0.0] * n
    forecasts: list[float] = [0.0] * n

    max_slow = max(s for _, s in speeds)
    active_count = 0

    for i in range(n):
        px = closes[i]
        if px <= 0.0:
            for sp in needed_spans:
                ema_map[sp][i] = last_ema[sp]
            continue
        active_count += 1
        for sp in needed_spans:
            if not initialized[sp]:
                last_ema[sp] = px
                initialized[sp] = True
            else:
                last_ema[sp] = last_ema[sp] + alphas[sp] * (px - last_ema[sp])
            ema_map[sp][i] = last_ema[sp]

        if last_valid_px > 0.0:
            r = (px / last_valid_px) - 1.0
            rets_hist.append(r)
            if not vol_init:
                ewma_var = r * r
                vol_init = True
            else:
                ewma_var = (1.0 - alpha_vol) * ewma_var + alpha_vol * (r * r)
        last_valid_px = px

        if active_count < max(max_slow, short_vol_span + 5):
            continue

        short_vol = math.sqrt(max(ewma_var, 1e-12))
        lw = min(long_vol_window, len(rets_hist))
        if lw >= 20:
            sub = rets_hist[-lw:]
            m = sum(sub) / lw
            lvar = sum((x - m) ** 2 for x in sub) / (lw - 1)
            long_vol = math.sqrt(max(lvar, 1e-12))
        else:
            long_vol = short_vol

        # Carver 70% short-term EWMA vol + 30% long-term vol blend
        b_vol = 0.70 * short_vol + 0.30 * long_vol
        blended_vols[i] = b_vol
        price_vol = px * b_vol
        if price_vol <= 1e-12:
            continue

        scaled_list: list[float] = []
        for fast, slow in speeds:
            raw = (ema_map[fast][i] - ema_map[slow][i]) / price_vol
            sc = _carver_scalar_for_pair(fast, slow) * raw
            scaled_list.append(max(-forecast_cap, min(forecast_cap, sc)))

        comb = fdm * (sum(scaled_list) / float(len(scaled_list)))
        forecasts[i] = max(-forecast_cap, min(forecast_cap, comb))

    return forecasts, blended_vols


def apply_spring_confirmation(
    forecasts: list[float],
    closes: list[float],
    lows: list[float],
    highs: list[float],
    *,
    confirm_days: int = 3,
    deadband: float = 1.0,
    long_only: bool = False,
) -> list[float]:
    """FutureMan SPRING 3-day anti-whipsaw confirmation gate (zero look-ahead).

    - Entry / reversal requires `confirm_days` consecutive closes confirming the new forecast
      direction (`f > deadband` for long, `f < -deadband` for short) without closing back
      below the confirmation window's spring anchor.
    - De-risking / exit is NEVER delayed: once confirmed in a direction, if forecast drops
      to 0 or reverses sign, exposure exits immediately on that close.
    """
    if confirm_days <= 1:
        if long_only:
            return [max(0.0, f) for f in forecasts]
        return list(forecasts)

    n = len(forecasts)
    out = [0.0] * n
    regime = 0  # +1 confirmed long, -1 confirmed short, 0 unconfirmed / flat
    pos_streak = 0
    neg_streak = 0

    for i in range(n):
        f = forecasts[i]
        if f > deadband:
            pos_streak += 1
            neg_streak = 0
        elif f < -deadband:
            neg_streak += 1
            pos_streak = 0
        else:
            pos_streak = 0
            neg_streak = 0

        # Immediate exit if current regime loses forecast support
        if regime == 1 and f <= 0.0 or regime == -1 and f >= 0.0:
            regime = 0

        # Check 3-day confirmation for new regime entry
        if regime == 0:
            if pos_streak >= confirm_days and i >= confirm_days:
                # Confirm close holds above the spring low of the confirmation window
                window_low = min(lows[i - confirm_days + 1 : i + 1])
                if closes[i] > window_low:
                    regime = 1
            elif not long_only and neg_streak >= confirm_days and i >= confirm_days:
                window_high = max(highs[i - confirm_days + 1 : i + 1])
                if closes[i] < window_high:
                    regime = -1

        if regime == 1:
            out[i] = max(0.0, f)
        elif regime == -1 and not long_only:
            out[i] = min(0.0, f)
        else:
            out[i] = 0.0

    return out


def compute_rolling_idm(
    return_series_by_key: dict[str, list[float]],
    active_keys: list[str],
    end_idx: int,
    *,
    lookback: int = 120,
    weights_by_key: dict[str, float] | None = None,
    max_idm: float = 1.65,
) -> float:
    """Rob Carver Instrument / Strategy Diversification Multiplier `1 / sqrt(w^T C_+ w)` (zero look-ahead)."""
    m = len(active_keys)
    if m <= 1 or end_idx < lookback:
        return 1.0
    if weights_by_key is None:
        w = [1.0 / m] * m
    else:
        tot = sum(weights_by_key.get(k, 0.0) for k in active_keys)
        if tot <= 1e-12:
            return 1.0
        w = [weights_by_key.get(k, 0.0) / tot for k in active_keys]

    slices: list[list[float]] = []
    for k in active_keys:
        arr = return_series_by_key[k]
        sub = arr[end_idx - lookback + 1 : end_idx + 1]
        slices.append(sub)

    means = [sum(s) / len(s) for s in slices]
    stds = [math.sqrt(sum((x - mu) ** 2 for x in s)) for s, mu in zip(slices, means)]

    quad = 0.0
    for a in range(m):
        for b in range(m):
            if a == b or stds[a] <= 1e-12 or stds[b] <= 1e-12:
                corr = 1.0
            else:
                cov = sum(
                    (slices[a][t] - means[a]) * (slices[b][t] - means[b])
                    for t in range(len(slices[a]))
                )
                # Carver floors negative correlations at 0.0 when computing IDM
                corr = max(0.0, min(1.0, cov / (stds[a] * stds[b])))
            quad += w[a] * w[b] * corr

    if quad <= 1e-9:
        return 1.0
    return min(max_idm, max(1.0, 1.0 / math.sqrt(quad)))


def build_carver_ewmac_weights(
    ds: AuditDataset,
    *,
    start_idx: int,
    end_idx: int,
    coins: tuple[str, ...] = TREND_9_SWAPS,
    speeds: tuple[tuple[int, int], ...] = CARVER_DEFAULT_4SPEEDS,
    fdm: float = 1.26,
    forecast_cap: float = 20.0,
    target_ann_vol: float = 0.25,
    max_coin_leverage: float = 0.50,
    max_gross_leverage: float = 1.50,
    long_only: bool = True,
    spring_confirm_days: int = 0,
    spring_deadband: float = 1.0,
    use_idm: bool = True,
    idm_lookback: int = 120,
    max_idm: float = 1.60,
) -> list[dict[str, float]]:
    """Rob Carver continuous 4-speed EWMAC with Blended Vol, FDM, rolling IDM and optional SPRING 3D filter."""
    active_coins = [s for s in coins if s in ds.daily_close]
    if not active_coins:
        return [{} for _ in range(end_idx - start_idx)]

    coin_forecasts: dict[str, list[float]] = {}
    coin_vols: dict[str, list[float]] = {}
    coin_rets: dict[str, list[float]] = {}

    for sym in active_coins:
        closes = ds.daily_close[sym]
        f_raw, b_vols = _precompute_coin_ewmac_series(
            closes,
            speeds,
            fdm=fdm,
            forecast_cap=forecast_cap,
        )
        f_eff = apply_spring_confirmation(
            f_raw,
            closes,
            ds.daily_low[sym],
            ds.daily_high[sym],
            confirm_days=spring_confirm_days,
            deadband=spring_deadband,
            long_only=long_only,
        )
        coin_forecasts[sym] = f_eff
        coin_vols[sym] = b_vols
        rets = [0.0] * len(closes)
        for i in range(1, len(closes)):
            if closes[i - 1] > 0.0 and closes[i] > 0.0:
                rets[i] = (closes[i] / closes[i - 1]) - 1.0
        coin_rets[sym] = rets

    weights: list[dict[str, float]] = []
    for idx in range(start_idx, end_idx):
        tradable = [sym for sym in active_coins if coin_vols[sym][idx] > 1e-9]
        if not tradable:
            weights.append({})
            continue

        idm = (
            compute_rolling_idm(coin_rets, tradable, idx, lookback=idm_lookback, max_idm=max_idm)
            if (use_idm and len(tradable) > 1)
            else 1.0
        )
        inst_weight = 1.0 / float(len(tradable))
        day_w: dict[str, float] = {}

        for sym in tradable:
            f = coin_forecasts[sym][idx]
            if abs(f) < 1e-6:
                continue
            ann_vol = coin_vols[sym][idx] * SQRT_365
            # Carver subsystem position: (forecast / 10) * inst_weight * IDM * (target_vol / ann_vol)
            raw_w = (f / 10.0) * inst_weight * idm * (target_ann_vol / ann_vol)
            if long_only:
                w = max(0.0, min(max_coin_leverage, raw_w))
            else:
                w = max(-max_coin_leverage, min(max_coin_leverage, raw_w))
            if abs(w) > 1e-5:
                day_w[sym] = w

        gross = sum(abs(v) for v in day_w.values())
        if gross > max_gross_leverage and gross > 0.0:
            scale = max_gross_leverage / gross
            day_w = {k: v * scale for k, v in day_w.items()}

        weights.append(day_w)

    return weights


def combine_strategies_carver_idm(
    per_strat_weights: dict[str, list[dict[str, float]]],
    per_strat_returns: dict[str, list[float]],
    base_risk_weights: dict[str, float],
    *,
    target_portfolio_vol: float = 0.14,
    vol_lookback: int = 90,
    corr_lookback: int = 120,
    max_idm: float = 1.55,
    max_strat_scale: float = 1.60,
    min_strat_scale: float = 0.50,
    max_gross_leverage: float = 1.50,
) -> list[dict[str, float]]:
    """Cross-strategy Carver risk-budget combiner (rolling vol parity + rolling strategy IDM, zero look-ahead).

    Note: at evaluation step `t`, only realized strategy returns up to `t - 1` (`[:t]`) are observable!
    """
    sids = [k for k, w in base_risk_weights.items() if w > 0.0 and k in per_strat_weights]
    n = len(next(iter(per_strat_weights.values())))
    norm_sum = sum(base_risk_weights[k] for k in sids)
    risk_w = {k: base_risk_weights[k] / norm_sum for k in sids}

    combined: list[dict[str, float]] = []
    for step in range(n):
        # Strictly use past realized returns [0 .. step-1] -> end_idx = step - 1 (zero look-ahead!)
        past_end = step - 1
        if past_end >= corr_lookback:
            idm = compute_rolling_idm(
                per_strat_returns,
                sids,
                past_end,
                lookback=corr_lookback,
                weights_by_key=risk_w,
                max_idm=max_idm,
            )
        else:
            idm = 1.15 if len(sids) >= 3 else 1.0

        row: dict[str, float] = {}
        for sid in sids:
            rw = risk_w[sid]
            scale = rw * idm
            if past_end >= vol_lookback:
                sub = per_strat_returns[sid][past_end - vol_lookback + 1 : past_end + 1]
                mu = sum(sub) / len(sub)
                var = sum((x - mu) ** 2 for x in sub) / (len(sub) - 1)
                s_ann_vol = math.sqrt(max(var, 1e-10)) * SQRT_365
                vol_adj = max(min_strat_scale, min(max_strat_scale, target_portfolio_vol / s_ann_vol))
                scale = rw * idm * vol_adj

            for sym, w in per_strat_weights[sid][step].items():
                row[sym] = row.get(sym, 0.0) + w * scale

        gross = sum(abs(v) for v in row.values())
        if gross > max_gross_leverage and gross > 0.0:
            sc = max_gross_leverage / gross
            row = {k: v * sc for k, v in row.items()}

        combined.append({k: v for k, v in row.items() if abs(v) > 1e-6})

    return combined


# ============================================================================
# Stage 2-A: Quantitativo Crypto Uptrend `IBS < 0.15` Mean-Reversion Leg
# ============================================================================

def build_ibs_reversion_weights(
    ds: AuditDataset,
    *,
    start_idx: int,
    end_idx: int,
    coins: tuple[str, ...] = TREND_9_SWAPS,
    ibs_entry: float = 0.15,
    ibs_exit: float = 0.70,
    regime_sma: int = 200,
    exit_above_prev_high: bool = True,
    max_hold_days: int = 5,
    target_ann_vol: float = 0.20,
    max_coin_leverage: float = 0.30,
    max_gross_leverage: float = 0.90,
    vol_lookback: int = 30,
) -> list[dict[str, float]]:
    """Quantitativo Uptrend Internal Bar Strength (`IBS < 0.15`) short-term dip-buying mean-reversion leg.

    - Uptrend filter: `Close[t] > SMA(Close, regime_sma)[t]` (prevents catching falling knives in bear collapses).
    - Entry trigger: `IBS[t] = (Close - Low) / (High - Low) < ibs_entry`.
    - Quick mean-reversion exit: `IBS[t] > ibs_exit`, `Close[t] > High[t - 1]`, or `held_days >= max_hold_days`,
      or severe trend breakdown (`Close[t] < 0.94 * SMA`).
    """
    active_coins = [s for s in coins if s in ds.daily_close]
    n_total = len(ds.common_days)

    # Precompute full-history zero-lookahead binary state per coin so warm-up state is clean
    in_pos: dict[str, list[int]] = {s: [0] * n_total for s in active_coins}
    for sym in active_coins:
        c = ds.daily_close[sym]
        h = ds.daily_high[sym]
        lo = ds.daily_low[sym]
        holding = 0
        for i in range(regime_sma, n_total):
            if c[i] <= 0.0 or c[i - regime_sma + 1] <= 0.0:
                holding = 0
                continue
            sma = sum(c[i - regime_sma + 1 : i + 1]) / float(regime_sma)
            rng = h[i] - lo[i]
            ibs = ((c[i] - lo[i]) / rng) if rng > 1e-12 else 0.5

            if holding > 0:
                should_exit = (
                    ibs >= ibs_exit
                    or (exit_above_prev_high and c[i] > h[i - 1])
                    or holding >= max_hold_days
                    or c[i] < sma * 0.94
                )
                if should_exit:
                    holding = 0
                else:
                    holding += 1
            else:
                if c[i] > sma and ibs < ibs_entry:
                    holding = 1

            in_pos[sym][i] = 1 if holding > 0 else 0

    weights: list[dict[str, float]] = []
    for idx in range(start_idx, end_idx):
        triggered = [s for s in active_coins if in_pos[s][idx] > 0]
        if not triggered:
            weights.append({})
            continue
        day_w: dict[str, float] = {}
        for sym in triggered:
            dvol = _sample_vol(ds.daily_close[sym], idx, vol_lookback)
            if dvol is None or dvol <= 0.0:
                continue
            ann_vol = dvol * SQRT_365
            # Fixed slot sizing so single dip doesn't take 100% account leverage
            w = min(max_coin_leverage, (target_ann_vol / ann_vol) / max(2.0, float(len(triggered))))
            if w > 1e-4:
                day_w[sym] = w

        gross = sum(day_w.values())
        if gross > max_gross_leverage and gross > 0.0:
            sc = max_gross_leverage / gross
            day_w = {k: v * sc for k, v in day_w.items()}
        weights.append(day_w)

    return weights


def _precompute_ibs_4h_states(
    v2: V2Dataset,
    *,
    coins: tuple[str, ...],
    ibs_entry: float,
    ibs_exit: float,
    regime_ema_bars: int,
    max_hold_bars: int,
    target_ann_vol: float = 0.24,
    vol_lookback_bars: int = 90,
    max_coin_leverage: float = 0.25,
) -> tuple[list[str], dict[str, dict[int, float]], dict[str, dict[int, Bar4H]]]:
    """Precompute causal 4H IBS target weights keyed by bar close_time_ms (zero look-ahead)."""
    active_coins = [s for s in coins if v2.bars_4h.get(s)]
    state_by_sym_ct: dict[str, dict[int, float]] = {}
    bar_by_sym_ct: dict[str, dict[int, Bar4H]] = {}
    alpha = 2.0 / (regime_ema_bars + 1.0)
    eff_buf_len = max(12, int(vol_lookback_bars))
    min_buf_len = min(30, eff_buf_len)

    for sym in active_coins:
        bars = v2.bars_4h[sym]
        ema = 0.0
        ema_init = False
        holding = 0
        rets_buf: list[float] = []
        s_map: dict[int, float] = {}
        b_map: dict[int, Bar4H] = {}

        for i, b in enumerate(bars):
            b_map[b.close_time_ms] = b
            if b.close <= 0.0:
                continue
            if not ema_init:
                ema = b.close
                ema_init = True
            else:
                ema = ema + alpha * (b.close - ema)

            if i > 0 and bars[i - 1].close > 0.0:
                rets_buf.append((b.close / bars[i - 1].close) - 1.0)
                if len(rets_buf) > eff_buf_len:
                    rets_buf.pop(0)

            if i < regime_ema_bars or len(rets_buf) < min_buf_len:
                s_map[b.close_time_ms] = 0.0
                continue

            rng = b.high - b.low
            ibs = ((b.close - b.low) / rng) if rng > 1e-12 else 0.5
            prev_h = bars[i - 1].high

            if holding > 0:
                if ibs >= ibs_exit or b.close > prev_h or holding >= max_hold_bars or b.close < ema * 0.95:
                    holding = 0
                else:
                    holding += 1
            else:
                if b.close > ema and ibs < ibs_entry:
                    holding = 1

            if holding > 0:
                mu = sum(rets_buf) / len(rets_buf)
                var = sum((x - mu) ** 2 for x in rets_buf) / (len(rets_buf) - 1)
                ann_vol = math.sqrt(max(var, 1e-10)) * math.sqrt(365.0 * 6.0)
                w = min(max_coin_leverage, (target_ann_vol * 0.5) / ann_vol)
                s_map[b.close_time_ms] = w
            else:
                s_map[b.close_time_ms] = 0.0

        state_by_sym_ct[sym] = s_map
        bar_by_sym_ct[sym] = b_map

    return active_coins, state_by_sym_ct, bar_by_sym_ct


def build_ibs_4h_eod_weights(
    v2: V2Dataset,
    *,
    start_idx: int,
    end_idx: int,
    coins: tuple[str, ...] = TREND_9_SWAPS,
    ibs_entry: float = 0.15,
    ibs_exit: float = 0.75,
    regime_ema_bars: int = 600,
    max_hold_bars: int = 9,
    target_ann_vol: float = 0.24,
    vol_lookback_bars: int = 90,
    max_coin_leverage: float = 0.25,
    max_gross_leverage: float = 0.80,
) -> list[dict[str, float]]:
    """Causal end-of-day snapshot of 4H IBS signal strictly at day `idx` close `t0 = common_days[idx] + DAY_MS`.

    Zero look-ahead: only the 4H bar closing at or before `t0` is read; mutating any 4H bar closing after
    `t0` cannot alter `weights[idx - start_idx]`.
    """
    ds = v2.audit_ds
    active_coins, state_by_sym_ct, _ = _precompute_ibs_4h_states(
        v2,
        coins=coins,
        ibs_entry=ibs_entry,
        ibs_exit=ibs_exit,
        regime_ema_bars=regime_ema_bars,
        max_hold_bars=max_hold_bars,
        target_ann_vol=target_ann_vol,
        vol_lookback_bars=vol_lookback_bars,
        max_coin_leverage=max_coin_leverage,
    )
    weights: list[dict[str, float]] = []
    for idx in range(start_idx, end_idx):
        t0 = ds.common_days[idx] + DAY_MS
        target = {
            sym: state_by_sym_ct[sym].get(t0, 0.0)
            for sym in active_coins
            if state_by_sym_ct[sym].get(t0, 0.0) > 1e-5
        }
        gross = sum(target.values())
        if gross > max_gross_leverage and gross > 0.0:
            sc = max_gross_leverage / gross
            target = {k: v * sc for k, v in target.items()}
        weights.append(target)
    return weights


def simulate_ibs_4h_daily_returns(
    v2: V2Dataset,
    *,
    start_idx: int,
    end_idx: int,
    coins: tuple[str, ...] = TREND_9_SWAPS,
    ibs_entry: float = 0.15,
    ibs_exit: float = 0.75,
    regime_ema_bars: int = 600,  # 600 * 4H = 100 days
    max_hold_bars: int = 9,      # 36 hours max hold
    fee_bps: float = 5.0,
    delay_4h_bars: int = 0,
    target_ann_vol: float = 0.24,
    vol_lookback_bars: int = 90,
    max_coin_leverage: float = 0.25,
    max_gross_leverage: float = 0.80,
) -> tuple[list[float], list[dict[str, float]]]:
    """Simulate 4H-bar IBS Uptrend Mean-Reversion on real 4H candles & funding, compounded to daily returns."""
    ds = v2.audit_ds
    fee_rate = fee_bps / 10_000.0
    active_coins, state_by_sym_ct, bar_by_sym_ct = _precompute_ibs_4h_states(
        v2,
        coins=coins,
        ibs_entry=ibs_entry,
        ibs_exit=ibs_exit,
        regime_ema_bars=regime_ema_bars,
        max_hold_bars=max_hold_bars,
        target_ann_vol=target_ann_vol,
        vol_lookback_bars=vol_lookback_bars,
        max_coin_leverage=max_coin_leverage,
    )

    # Sorted funding timestamps per coin so any 1H/2H/4H/8H funding inside (t_decision, t_next] is accrued
    sorted_fund_ts: dict[str, list[int]] = {}
    for sym in active_coins:
        sorted_fund_ts[sym] = sorted(v2.funding_events_by_sym.get(sym, {}).keys())

    # Step 4H by 4H across the evaluation calendar [common_days[start_idx] + DAY_MS .. common_days[end_idx] + DAY_MS]
    held: dict[str, float] = {}
    daily_rets: list[float] = []
    daily_avg_weights: list[dict[str, float]] = []

    for idx in range(start_idx, end_idx):
        # Day period runs from day_idx close (t0) to day_{idx+1} close (t0 + 24h) in 6 steps of 4H
        t0 = ds.common_days[idx] + DAY_MS
        day_eq = 1.0
        day_w_acc: dict[str, float] = {}

        for step_4h in range(6):
            t_decision = t0 + step_4h * FOUR_H_MS
            t_next = t_decision + FOUR_H_MS
            t_sig = t_decision - delay_4h_bars * FOUR_H_MS

            target: dict[str, float] = {}
            for sym in active_coins:
                w = state_by_sym_ct[sym].get(t_sig, 0.0)
                if w > 1e-5:
                    target[sym] = w
            gross = sum(target.values())
            if gross > max_gross_leverage and gross > 0.0:
                sc = max_gross_leverage / gross
                target = {k: v * sc for k, v in target.items()}

            turnover = 0.0
            for sym in set(held) | set(target):
                turnover += abs(target.get(sym, 0.0) - held.get(sym, 0.0))
            fee_drag = turnover * fee_rate
            held = target

            pnl = 0.0
            for sym, w in held.items():
                day_w_acc[sym] = day_w_acc.get(sym, 0.0) + w / 6.0
                b0 = bar_by_sym_ct[sym].get(t_decision)
                b1 = bar_by_sym_ct[sym].get(t_next)
                if b0 is None or b1 is None or b0.close <= 0.0:
                    continue
                fts = sorted_fund_ts[sym]
                fmap = v2.funding_events_by_sym[sym]
                lo_f = _bisect_right_int(fts, t_decision)
                hi_f = _bisect_right_int(fts, t_next)
                fr = sum(fmap[fts[k]] for k in range(lo_f, hi_f))
                pnl += w * (((b1.close / b0.close) - 1.0) - fr)

            day_eq *= max(1e-6, 1.0 + pnl - fee_drag)

        daily_rets.append(day_eq - 1.0)
        daily_avg_weights.append({k: round(v, 6) for k, v in day_w_acc.items() if abs(v) > 1e-5})

    return daily_rets, daily_avg_weights


# ============================================================================
# Stage 2-B: Extreme Funding-Rate Contrarian Mean-Reversion Leg
# ============================================================================

def build_funding_reversion_weights(
    ds: AuditDataset,
    *,
    start_idx: int,
    end_idx: int,
    coins: tuple[str, ...] = ALL_10_SWAPS,
    lookback_days: int = 60,
    smooth_days: int = 2,
    z_entry: float = 1.75,
    z_exit: float = 0.40,
    max_hold_days: int = 7,
    mode: str = "panic_long",  # "panic_long" | "symmetric" | "short_overheat_only"
    target_ann_vol: float = 0.20,
    max_coin_leverage: float = 0.25,
    max_gross_leverage: float = 0.80,
    vol_lookback: int = 30,
) -> list[dict[str, float]]:
    """Zero-lookahead Extreme Funding-Rate Z-Score Contrarian Mean-Reversion leg.

    At day `idx` close (`common_days[idx] + DAY_MS`), `ds.daily_funding[sym][idx]` contains the sum of
    the 3 funding intervals settled during day `idx` (00:00, 08:00, 16:00 UTC — all strictly prior to
    24:00 UTC close). We compare recent `smooth_days` funding against the strictly prior trailing window
    `[idx - lookback_days, idx - 1]` so the extreme observation never contaminates its own baseline std.
    """
    active_coins = [s for s in coins if s in ds.daily_close]
    n_total = len(ds.common_days)

    # Precompute daily signed direction (-1, 0, +1) per coin across history
    dir_state: dict[str, list[int]] = {s: [0] * n_total for s in active_coins}
    for sym in active_coins:
        closes = ds.daily_close[sym]
        fund = ds.daily_funding[sym]
        pos_dir = 0
        held_days = 0

        for i in range(lookback_days + smooth_days, n_total):
            if closes[i] <= 0.0 or closes[i - lookback_days] <= 0.0:
                pos_dir = 0
                held_days = 0
                continue

            cur_f = sum(fund[i - smooth_days + 1 : i + 1]) / float(smooth_days)
            hist = [
                sum(fund[j - smooth_days + 1 : j + 1]) / float(smooth_days)
                for j in range(i - lookback_days, i)
            ]
            mu = sum(hist) / len(hist)
            var = sum((x - mu) ** 2 for x in hist) / (len(hist) - 1)
            sd = math.sqrt(var) if var > 1e-14 else 0.0
            if sd <= 1e-8:
                pos_dir = 0
                held_days = 0
                continue
            z = (cur_f - mu) / sd

            if pos_dir == 1:
                if z >= -z_exit or held_days >= max_hold_days:
                    pos_dir = 0
                    held_days = 0
                else:
                    held_days += 1
            elif pos_dir == -1:
                if z <= z_exit or held_days >= max_hold_days:
                    pos_dir = 0
                    held_days = 0
                else:
                    held_days += 1

            if pos_dir == 0:
                if mode in ("panic_long", "symmetric") and cur_f < 0.0 and z <= -z_entry:
                    pos_dir = 1
                    held_days = 1
                elif mode in ("symmetric", "short_overheat_only") and cur_f > 0.0003 and z >= z_entry:
                    # Require non-trivial positive daily funding (> 3 bps/day ~= 11% APR) to fade crowded longs
                    pos_dir = -1
                    held_days = 1

            dir_state[sym][i] = pos_dir

    weights: list[dict[str, float]] = []
    for idx in range(start_idx, end_idx):
        active = [s for s in active_coins if dir_state[s][idx] != 0]
        if not active:
            weights.append({})
            continue
        day_w: dict[str, float] = {}
        for sym in active:
            dvol = _sample_vol(ds.daily_close[sym], idx, vol_lookback)
            if dvol is None or dvol <= 0.0:
                continue
            ann_vol = dvol * SQRT_365
            mag = min(max_coin_leverage, (target_ann_vol / ann_vol) / max(2.0, float(len(active))))
            day_w[sym] = float(dir_state[sym][idx]) * mag

        gross = sum(abs(v) for v in day_w.values())
        if gross > max_gross_leverage and gross > 0.0:
            sc = max_gross_leverage / gross
            day_w = {k: v * sc for k, v in day_w.items()}
        weights.append({k: v for k, v in day_w.items() if abs(v) > 1e-4})

    return weights
