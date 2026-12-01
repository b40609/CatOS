"""CatOS Pro read-only analytics & simulation engine powered by local authorized OKX datasets.

Zero external network requests, zero credential access, zero writes to live/demo ledgers.
All calculations run purely on authorized local historical CSV datasets under `data/okx/`.
"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
from functools import lru_cache
import math
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Query
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_ROOT = ROOT / "data" / "okx"

RESEARCH_PAIRS = (
    "BTC-USDT-SWAP",
    "ETH-USDT-SWAP",
    "SOL-USDT-SWAP",
    "BNB-USDT-SWAP",
    "XRP-USDT-SWAP",
    "DOGE-USDT-SWAP",
    "ADA-USDT-SWAP",
    "LINK-USDT-SWAP",
    "AVAX-USDT-SWAP",
    "TRX-USDT-SWAP",
    "BTC-USDT",
)

RADAR_TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "strongVolumePrice",
        "name": "帶量續漲",
        "description": "24H 與 4H 動能同步走強，價格位於近 24H 上緣且 RSI 強勢。",
        "logic": "AND",
        "conditions": ["24H 漲幅 >= +1.5%", "4H 漲幅 >= 0%", "RSI(4H) >= 52"],
    },
    {
        "id": "activeNotUp",
        "name": "波動升溫・價未遠離",
        "description": "波動度處於近 30 天高分位但價格距均線乖離仍低，適合盯突破方向。",
        "logic": "AND",
        "conditions": ["振幅分位 >= 60%", "|均線乖離| <= 1.8 ATR"],
    },
    {
        "id": "bearSetup",
        "name": "空方趨勢壓制",
        "description": "價格貼近 24H 低點且短中期均線空頭排列，RSI 偏弱。",
        "logic": "AND",
        "conditions": ["24H 區間位置 <= 35%", "RSI(4H) <= 46"],
    },
    {
        "id": "fundingHot",
        "name": "多方費率過熱",
        "description": "年化資金費率偏高且 RSI 偏強，多頭持倉成本昂貴、慎防回調。",
        "logic": "AND",
        "conditions": ["資金費率年化 >= +10%", "RSI(4H) >= 55"],
    },
    {
        "id": "volatilitySqueeze",
        "name": "橫盤收斂・變盤前夕",
        "description": "布林帶寬壓縮至近 120 根低分位且 4H 振幅收斂，隨時可能選方向。",
        "logic": "AND",
        "conditions": ["布林帶寬分位 <= 35%", "|4H 漲跌| <= 2.0%"],
    },
    {
        "id": "negativeFunding",
        "name": "費率轉負・空方擁擠",
        "description": "資金費率為負值，空頭付費給多頭，具軋空或反向觀察價值。",
        "logic": "AND",
        "conditions": ["資金費率 < 0%"],
    },
    {
        "id": "earlyAccumulation",
        "name": "早期轉強（未過度延伸）",
        "description": "7 日動能為正且價格尚未遠離 EMA20，費率溫和不過熱。",
        "logic": "AND",
        "conditions": ["7D 漲幅 > 0%", "均線乖離 <= 2.0 ATR", "費率年化 <= 18%"],
    },
    {
        "id": "bullConfluence",
        "name": "多頭結構共振",
        "description": "EMA20 > EMA50、MACD 柱體偏多且 RSI > 50，趨勢共振最乾淨。",
        "logic": "AND",
        "conditions": ["EMA20 > EMA50", "MACD 柱體 > 0", "RSI(4H) >= 50"],
    },
    {
        "id": "oversoldRebound",
        "name": "超賣反彈觀察",
        "description": "4H RSI 落入偏低區間且價格低於布林下緣附近，留意左側企穩。",
        "logic": "AND",
        "conditions": ["RSI(4H) <= 38"],
    },
    {
        "id": "carryCandidate",
        "name": "資金費率套利候選",
        "description": "近 7 日平均年化資金費率穩健為正且波動相對可控，適合中性費率策略。",
        "logic": "AND",
        "conditions": ["7D 平均年化費率 >= +6%"],
    },
    {
        "id": "breakout20",
        "name": "唐奇安 20 根通道突破",
        "description": "最新收盤站上或逼近近 20 根 4H 通道上緣，趨勢突破型態。",
        "logic": "AND",
        "conditions": ["收盤價 >= 近 20 根高點 × 99%"],
    },
]


def _resolve_candle_path(data_root: Path, symbol: str, interval: str) -> Path | None:
    sym = symbol.upper().strip()
    iv = interval.strip()
    # 1. Check multi-pair 4H research bundle
    if iv.upper() == "4H":
        p = data_root / "btcdom-research" / sym / "candles_4h.csv"
        if p.is_file():
            return p
    # 2. Check BTC multi-interval folders (5m, 15m, 1H, 4H)
    for folder_name in (iv, iv.upper(), iv.lower()):
        iv_dir = data_root / sym / folder_name
        if iv_dir.is_dir():
            matches = sorted(iv_dir.glob("*/candles.csv"))
            if matches:
                return matches[-1]
    # 3. Fallback to btcdom-research 4H if exact interval not found
    p_fallback = data_root / "btcdom-research" / sym / "candles_4h.csv"
    if p_fallback.is_file() and iv.upper() == "4H":
        return p_fallback
    return None


def _resolve_funding_path(data_root: Path, symbol: str) -> Path | None:
    sym = symbol.upper().strip()
    p = data_root / "btcdom-research" / sym / "funding_full.csv"
    if p.is_file():
        return p
    sym_dir = data_root / sym
    if sym_dir.is_dir():
        matches = sorted(sym_dir.glob("*/*/funding.csv"))
        if matches:
            return matches[-1]
    return None


@lru_cache(maxsize=64)
def _load_candles_cached(path_str: str, mtime_ns: int) -> tuple[dict[str, float], ...]:
    del mtime_ns
    rows: list[dict[str, float]] = []
    with open(path_str, "r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            try:
                ts = int(float(row["open_time_ms"]))
                o = float(row["open"])
                h = float(row["high"])
                l = float(row["low"])
                c = float(row["close"])
            except (KeyError, ValueError, TypeError):
                continue
            if o <= 0 or h <= 0 or l <= 0 or c <= 0:
                continue
            rows.append({"t": ts, "o": o, "h": h, "l": l, "c": c})
    rows.sort(key=lambda x: x["t"])
    return tuple(rows)


@lru_cache(maxsize=32)
def _load_funding_cached(path_str: str, mtime_ns: int) -> tuple[dict[str, float], ...]:
    del mtime_ns
    rows: list[dict[str, float]] = []
    with open(path_str, "r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            try:
                ts = int(float(row["funding_time_ms"]))
                rate = float(row["funding_rate"])
            except (KeyError, ValueError, TypeError):
                continue
            rows.append({"t": ts, "r": rate})
    rows.sort(key=lambda x: x["t"])
    return tuple(rows)


def load_candles(data_root: Path, symbol: str, interval: str = "4H") -> list[dict[str, float]]:
    path = _resolve_candle_path(data_root, symbol, interval)
    if path is None:
        return []
    return list(_load_candles_cached(str(path), path.stat().st_mtime_ns))


def load_funding(data_root: Path, symbol: str) -> list[dict[str, float]]:
    path = _resolve_funding_path(data_root, symbol)
    if path is None:
        return []
    return list(_load_funding_cached(str(path), path.stat().st_mtime_ns))


# ---- Technical math helpers ------------------------------------------------

def _ema_series(values: list[float], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if len(values) < period or period <= 0:
        return out
    k = 2.0 / (period + 1.0)
    ema = sum(values[:period]) / period
    out[period - 1] = ema
    for i in range(period, len(values)):
        ema = values[i] * k + ema * (1.0 - k)
        out[i] = ema
    return out


def _rsi_series(closes: list[float], period: int = 14) -> list[float | None]:
    n = len(closes)
    out: list[float | None] = [None] * n
    if n <= period:
        return out
    gains = 0.0
    losses = 0.0
    for i in range(1, period + 1):
        d = closes[i] - closes[i - 1]
        if d >= 0:
            gains += d
        else:
            losses -= d
    avg_g = gains / period
    avg_l = losses / period
    out[period] = 100.0 if avg_l == 0 else 100.0 - 100.0 / (1.0 + avg_g / avg_l)
    for i in range(period + 1, n):
        d = closes[i] - closes[i - 1]
        g = d if d > 0 else 0.0
        l = -d if d < 0 else 0.0
        avg_g = (avg_g * (period - 1) + g) / period
        avg_l = (avg_l * (period - 1) + l) / period
        out[i] = 100.0 if avg_l == 0 else 100.0 - 100.0 / (1.0 + avg_g / avg_l)
    return out


def _atr_series(candles: list[dict[str, float]], period: int = 14) -> list[float | None]:
    n = len(candles)
    out: list[float | None] = [None] * n
    if n <= period:
        return out
    trs: list[float] = [candles[0]["h"] - candles[0]["l"]]
    for i in range(1, n):
        h, l, pc = candles[i]["h"], candles[i]["l"], candles[i - 1]["c"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    atr = sum(trs[1 : period + 1]) / period
    out[period] = atr
    for i in range(period + 1, n):
        atr = (atr * (period - 1) + trs[i]) / period
        out[i] = atr
    return out


def _macd_series(closes: list[float]) -> tuple[list[float | None], list[float | None], list[float | None]]:
    e12 = _ema_series(closes, 12)
    e26 = _ema_series(closes, 26)
    n = len(closes)
    dif: list[float | None] = [None] * n
    valid_dif: list[float] = []
    valid_idx: list[int] = []
    for i in range(n):
        if e12[i] is not None and e26[i] is not None:
            v = e12[i] - e26[i]
            dif[i] = v
            valid_dif.append(v)
            valid_idx.append(i)
    sig_raw = _ema_series(valid_dif, 9)
    dea: list[float | None] = [None] * n
    hist: list[float | None] = [None] * n
    for pos, idx in enumerate(valid_idx):
        if sig_raw[pos] is not None and dif[idx] is not None:
            dea[idx] = sig_raw[pos]
            hist[idx] = dif[idx] - sig_raw[pos]
    return dif, dea, hist


def _bollinger(closes: list[float], period: int = 20, mult: float = 2.0) -> tuple[list[float | None], list[float | None], list[float | None], list[float | None]]:
    n = len(closes)
    mid: list[float | None] = [None] * n
    up: list[float | None] = [None] * n
    lo: list[float | None] = [None] * n
    bw: list[float | None] = [None] * n
    for i in range(period - 1, n):
        win = closes[i - period + 1 : i + 1]
        m = sum(win) / period
        var = sum((x - m) ** 2 for x in win) / period
        sd = math.sqrt(var)
        mid[i] = m
        up[i] = m + mult * sd
        lo[i] = m - mult * sd
        bw[i] = ((up[i] - lo[i]) / m * 100.0) if m > 0 else 0.0
    return up, mid, lo, bw


def _adx_latest(candles: list[dict[str, float]], period: int = 14) -> float:
    n = len(candles)
    if n < period * 2 + 2:
        return 18.0
    plus_dm: list[float] = []
    minus_dm: list[float] = []
    trs: list[float] = []
    for i in range(1, n):
        up_move = candles[i]["h"] - candles[i - 1]["h"]
        down_move = candles[i - 1]["l"] - candles[i]["l"]
        plus_dm.append(up_move if up_move > down_move and up_move > 0 else 0.0)
        minus_dm.append(down_move if down_move > up_move and down_move > 0 else 0.0)
        trs.append(
            max(
                candles[i]["h"] - candles[i]["l"],
                abs(candles[i]["h"] - candles[i - 1]["c"]),
                abs(candles[i]["l"] - candles[i - 1]["c"]),
            )
        )
    tr_s = sum(trs[:period])
    p_s = sum(plus_dm[:period])
    m_s = sum(minus_dm[:period])
    dxs: list[float] = []
    for i in range(period, len(trs)):
        tr_s = tr_s - tr_s / period + trs[i]
        p_s = p_s - p_s / period + plus_dm[i]
        m_s = m_s - m_s / period + minus_dm[i]
        if tr_s <= 0:
            continue
        pdi = 100.0 * p_s / tr_s
        mdi = 100.0 * m_s / tr_s
        denom = pdi + mdi
        dxs.append(0.0 if denom == 0 else 100.0 * abs(pdi - mdi) / denom)
    if not dxs:
        return 18.0
    adx = sum(dxs[:period]) / min(period, len(dxs))
    for v in dxs[period:]:
        adx = (adx * (period - 1) + v) / period
    return round(adx, 2)


def _percentile_rank(series: list[float | None], lookback: int = 120) -> float:
    vals = [x for x in series[-lookback:] if x is not None]
    if len(vals) < 2:
        return 50.0
    cur = vals[-1]
    less_eq = sum(1 for v in vals if v <= cur)
    return round(less_eq / len(vals) * 100.0, 1)


def _detect_swings(candles: list[dict[str, float]], left: int = 3, right: int = 3) -> list[dict[str, Any]]:
    swings: list[dict[str, Any]] = []
    n = len(candles)
    for i in range(left, n - right):
        hi = candles[i]["h"]
        lo = candles[i]["l"]
        if all(hi >= candles[j]["h"] for j in range(i - left, i + right + 1) if j != i):
            swings.append({"index": i, "t": candles[i]["t"], "kind": "high", "price": hi})
        if all(lo <= candles[j]["l"] for j in range(i - left, i + right + 1) if j != i):
            swings.append({"index": i, "t": candles[i]["t"], "kind": "low", "price": lo})
    return swings


def _quantile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = q * (len(sorted_vals) - 1)
    lo = int(math.floor(idx))
    hi = int(math.ceil(idx))
    if lo == hi:
        return sorted_vals[lo]
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (idx - lo)


# ---- Public Service Functions ----------------------------------------------

def build_catalog(data_root: Path) -> dict[str, Any]:
    symbols: list[dict[str, Any]] = []
    for sym in RESEARCH_PAIRS:
        intervals: list[str] = []
        for iv in ("5m", "15m", "1H", "4H"):
            if _resolve_candle_path(data_root, sym, iv) is not None:
                intervals.append(iv)
        if not intervals:
            continue
        candles = load_candles(data_root, sym, "4H")
        funding = load_funding(data_root, sym)
        latest = candles[-1] if candles else None
        first = candles[0] if candles else None
        prev_24h = candles[-7] if len(candles) >= 7 else first
        chg_24h = ((latest["c"] / prev_24h["c"] - 1.0) * 100.0) if (latest and prev_24h and prev_24h["c"] > 0) else 0.0
        symbols.append(
            {
                "symbol": sym,
                "base": sym.split("-")[0],
                "kind": "spot" if not sym.endswith("-SWAP") else "swap",
                "intervals": intervals,
                "bars_4h": len(candles),
                "funding_points": len(funding),
                "from_ms": int(first["t"]) if first else None,
                "to_ms": int(latest["t"]) if latest else None,
                "last_close": round(latest["c"], 6) if latest else None,
                "change_24h_pct": round(chg_24h, 2),
                "latest_funding_rate": round(funding[-1]["r"], 8) if funding else None,
            }
        )
    return {
        "source": "okx_local_authorized_archive",
        "symbols": symbols,
        "templates": RADAR_TEMPLATES,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def build_candles_payload(data_root: Path, symbol: str, interval: str = "4H", limit: int = 360) -> dict[str, Any]:
    candles = load_candles(data_root, symbol, interval)
    if not candles:
        raise HTTPException(404, f"dataset_not_found:{symbol}:{interval}")
    funding = load_funding(data_root, symbol)

    # Compute indicators on a generous tail so EMA200 is warmed up
    work = candles[-(limit + 260) :]
    closes = [b["c"] for b in work]
    e20 = _ema_series(closes, 20)
    e50 = _ema_series(closes, 50)
    e200 = _ema_series(closes, 200)
    rsi = _rsi_series(closes, 14)
    atr = _atr_series(work, 14)
    bb_up, bb_mid, bb_lo, _ = _bollinger(closes, 20, 2.0)

    slice_start = max(0, len(work) - limit)
    vis = work[slice_start:]
    bars_out = []
    for offset, bar in enumerate(vis):
        idx = slice_start + offset
        bars_out.append(
            {
                "t": int(bar["t"]),
                "o": bar["o"],
                "h": bar["h"],
                "l": bar["l"],
                "c": bar["c"],
                "ema20": round(e20[idx], 6) if e20[idx] is not None else None,
                "ema50": round(e50[idx], 6) if e50[idx] is not None else None,
                "ema200": round(e200[idx], 6) if e200[idx] is not None else None,
                "rsi14": round(rsi[idx], 2) if rsi[idx] is not None else None,
                "atr14": round(atr[idx], 6) if atr[idx] is not None else None,
                "bb_upper": round(bb_up[idx], 6) if bb_up[idx] is not None else None,
                "bb_mid": round(bb_mid[idx], 6) if bb_mid[idx] is not None else None,
                "bb_lower": round(bb_lo[idx], 6) if bb_lo[idx] is not None else None,
            }
        )

    swings = _detect_swings(vis, 3, 3)[-16:]
    recent_24h_bars = {"5m": 288, "15m": 96, "1H": 24, "4H": 6}.get(interval, 6)
    win24 = vis[-recent_24h_bars:] if len(vis) >= 2 else vis
    hi24 = max(b["h"] for b in win24)
    lo24 = min(b["l"] for b in win24)
    last_c = vis[-1]["c"]
    prev_c = win24[0]["o"]
    chg24 = ((last_c / prev_c) - 1.0) * 100.0 if prev_c > 0 else 0.0

    # Key support & resistance levels from recent swings
    highs = sorted({round(s["price"], 4) for s in swings if s["kind"] == "high" and s["price"] > last_c})[:3]
    lows = sorted({round(s["price"], 4) for s in swings if s["kind"] == "low" and s["price"] < last_c}, reverse=True)[:3]

    min_t = vis[0]["t"]
    funding_vis = [
        {"t": int(f["t"]), "rate_pct": round(f["r"] * 100.0, 5), "apr_pct": round(f["r"] * 3.0 * 365.0 * 100.0, 2)}
        for f in funding
        if f["t"] >= min_t
    ][-120:]

    latest_fr = funding[-1]["r"] if funding else 0.0
    return {
        "symbol": symbol.upper(),
        "interval": interval,
        "source": "okx_local_authorized_archive",
        "summary": {
            "price": last_c,
            "change_24h_pct": round(chg24, 2),
            "high_24h": hi24,
            "low_24h": lo24,
            "funding_rate_pct": round(latest_fr * 100.0, 5),
            "funding_apr_pct": round(latest_fr * 3.0 * 365.0 * 100.0, 2),
            "rsi14": bars_out[-1]["rsi14"],
            "atr_pct": round((bars_out[-1]["atr14"] / last_c) * 100.0, 2) if bars_out[-1]["atr14"] else None,
            "as_of_ms": int(vis[-1]["t"]),
        },
        "key_levels": {"resistances": highs, "supports": lows},
        "swings": swings,
        "bars": bars_out,
        "funding": funding_vis,
    }


def _evaluate_radar_row(data_root: Path, sym: str) -> dict[str, Any] | None:
    candles = load_candles(data_root, sym, "4H")
    if len(candles) < 60:
        return None
    funding = load_funding(data_root, sym)
    work = candles[-260:]
    closes = [b["c"] for b in work]
    e20 = _ema_series(closes, 20)
    e50 = _ema_series(closes, 50)
    e200 = _ema_series(closes, 200)
    rsi = _rsi_series(closes, 14)
    atr = _atr_series(work, 14)
    _, _, hist = _macd_series(closes)
    _, _, _, bb_bw = _bollinger(closes, 20, 2.0)

    last = work[-1]
    price = last["c"]
    chg_4h = (price / work[-2]["c"] - 1.0) * 100.0
    chg_24h = (price / work[-7]["c"] - 1.0) * 100.0
    chg_7d = (price / work[-43]["c"] - 1.0) * 100.0 if len(work) >= 43 else chg_24h
    chg_30d = (price / work[-181]["c"] - 1.0) * 100.0 if len(work) >= 181 else chg_7d

    win24 = work[-6:]
    hi24 = max(b["h"] for b in win24)
    lo24 = min(b["l"] for b in win24)
    range_pos_24h = ((price - lo24) / (hi24 - lo24) * 100.0) if hi24 > lo24 else 50.0

    rsi_v = rsi[-1] if rsi[-1] is not None else 50.0
    atr_v = atr[-1] if atr[-1] is not None else price * 0.015
    atr_pct = (atr_v / price) * 100.0
    e20_v = e20[-1] or price
    e50_v = e50[-1] or price
    e200_v = e200[-1] or e50_v
    ext_atr = (price - e20_v) / atr_v if atr_v > 0 else 0.0
    macd_h = hist[-1] or 0.0
    bw_pctile = _percentile_rank(bb_bw, 120)

    # Bar amplitude percentile (proxy for activity/volatility surge)
    amps: list[float | None] = [((b["h"] - b["l"]) / b["c"] * 100.0) for b in work]
    amp_pctile = _percentile_rank(amps, 120)

    dc20_hi = max(b["h"] for b in work[-21:-1])
    dc20_lo = min(b["l"] for b in work[-21:-1])

    # Funding metrics
    fr_cur = funding[-1]["r"] if funding else 0.0
    fr_apr = fr_cur * 3.0 * 365.0 * 100.0
    fr_7d = [f["r"] for f in funding[-21:]] if funding else [0.0]
    fr_7d_apr = (sum(fr_7d) / len(fr_7d)) * 3.0 * 365.0 * 100.0
    fr_prev = funding[-4]["r"] if len(funding) >= 4 else fr_cur
    if fr_cur < 0 and fr_prev >= 0:
        fr_trend = "轉負"
    elif abs(fr_cur) > abs(fr_prev) * 1.35 and abs(fr_cur) > 0.0001:
        fr_trend = "加速"
    elif fr_cur > fr_prev + 0.00003:
        fr_trend = "回升"
    else:
        fr_trend = "平穩"

    # Crowding scores (0-100): combine funding APR + RSI + extension
    long_crowd = max(0.0, min(100.0, 32.0 + max(0.0, fr_apr) * 1.35 + max(0.0, rsi_v - 50.0) * 0.9 + max(0.0, ext_atr) * 8.0))
    short_crowd = max(0.0, min(100.0, 32.0 + max(0.0, -fr_apr) * 1.65 + max(0.0, 50.0 - rsi_v) * 0.9 + max(0.0, -ext_atr) * 8.0))

    if price >= dc20_hi * 0.992:
        regime = "突破前高"
    elif bw_pctile <= 30.0:
        regime = "波動壓縮"
    elif e20_v > e50_v and price > e20_v:
        regime = "多頭排列"
    elif e20_v < e50_v and price < e20_v:
        regime = "空頭排列"
    else:
        regime = "區間盤整"

    risk_flags: list[str] = []
    if abs(fr_apr) >= 25.0:
        risk_flags.append("資金費率極端，單邊擁擠")
    if abs(ext_atr) >= 2.6:
        risk_flags.append("乖離均線過大，追價風險偏高")
    if atr_pct >= 3.5:
        risk_flags.append("4H 波動率偏高，強平距離縮窄")

    matched: list[str] = []
    if chg_24h >= 1.5 and chg_4h >= 0.0 and rsi_v >= 52.0:
        matched.append("strongVolumePrice")
    if amp_pctile >= 60.0 and abs(ext_atr) <= 1.8:
        matched.append("activeNotUp")
    if range_pos_24h <= 35.0 and rsi_v <= 46.0:
        matched.append("bearSetup")
    if fr_apr >= 10.0 and rsi_v >= 55.0:
        matched.append("fundingHot")
    if bw_pctile <= 35.0 and abs(chg_4h) <= 2.0:
        matched.append("volatilitySqueeze")
    if fr_cur < 0.0:
        matched.append("negativeFunding")
    if chg_7d > 0.0 and ext_atr <= 2.0 and fr_apr <= 18.0:
        matched.append("earlyAccumulation")
    if e20_v > e50_v and macd_h > 0.0 and rsi_v >= 50.0:
        matched.append("bullConfluence")
    if rsi_v <= 38.0:
        matched.append("oversoldRebound")
    if fr_7d_apr >= 6.0:
        matched.append("carryCandidate")
    if price >= dc20_hi * 0.99:
        matched.append("breakout20")

    return {
        "symbol": sym,
        "base": sym.split("-")[0],
        "price": round(price, 6),
        "change_4h_pct": round(chg_4h, 2),
        "change_24h_pct": round(chg_24h, 2),
        "change_7d_pct": round(chg_7d, 2),
        "change_30d_pct": round(chg_30d, 2),
        "rsi_4h": round(rsi_v, 1),
        "atr_pct_4h": round(atr_pct, 2),
        "range_pos_24h": round(range_pos_24h, 1),
        "extension_atr": round(ext_atr, 2),
        "bb_bw_percentile": bw_pctile,
        "amp_percentile": amp_pctile,
        "funding_rate_pct": round(fr_cur * 100.0, 4),
        "funding_apr_pct": round(fr_apr, 2),
        "funding_7d_avg_apr_pct": round(fr_7d_apr, 2),
        "funding_trend": fr_trend,
        "crowding_long": round(long_crowd, 0),
        "crowding_short": round(short_crowd, 0),
        "regime": regime,
        "dc20_high": round(dc20_hi, 6),
        "dc20_low": round(dc20_lo, 6),
        "ema20": round(e20_v, 6),
        "ema50": round(e50_v, 6),
        "ema200": round(e200_v, 6),
        "risk_flags": risk_flags,
        "matched_templates": matched,
        "as_of_ms": int(last["t"]),
    }


def build_radar_payload(data_root: Path, template: str = "all") -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for sym in RESEARCH_PAIRS:
        if not sym.endswith("-SWAP"):
            continue
        item = _evaluate_radar_row(data_root, sym)
        if item:
            rows.append(item)

    if template and template != "all":
        filtered = [r for r in rows if template in r["matched_templates"]]
    else:
        filtered = rows

    template_counts = {
        tpl["id"]: sum(1 for r in rows if tpl["id"] in r["matched_templates"])
        for tpl in RADAR_TEMPLATES
    }
    return {
        "source": "okx_local_authorized_archive",
        "universe_count": len(rows),
        "active_template": template,
        "templates": [{**tpl, "hits": template_counts[tpl["id"]]} for tpl in RADAR_TEMPLATES],
        "rows": filtered,
        "all_rows": rows,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def build_smc_analysis(data_root: Path, symbol: str, interval: str = "4H") -> dict[str, Any]:
    candles = load_candles(data_root, symbol, interval)
    if len(candles) < 60:
        raise HTTPException(404, f"dataset_not_found:{symbol}:{interval}")
    funding = load_funding(data_root, symbol)

    work = candles[-260:]
    closes = [b["c"] for b in work]
    e20 = _ema_series(closes, 20)
    e50 = _ema_series(closes, 50)
    e200 = _ema_series(closes, 200)
    rsi = _rsi_series(closes, 14)
    atr = _atr_series(work, 14)
    _, _, macd_h = _macd_series(closes)
    bb_up, bb_mid, bb_lo, bb_bw = _bollinger(closes, 20, 2.0)

    price = work[-1]["c"]
    e20_v = e20[-1] or price
    e50_v = e50[-1] or price
    e200_v = e200[-1] or e50_v
    rsi_v = rsi[-1] or 50.0
    atr_v = atr[-1] or (price * 0.018)
    atr_pct = atr_v / price * 100.0
    mh_v = macd_h[-1] or 0.0
    mh_prev = macd_h[-2] if len(macd_h) >= 2 and macd_h[-2] is not None else mh_v
    adx_v = _adx_latest(work, 14)
    bw_pctile = _percentile_rank(bb_bw, 120)
    atr_pctile = _percentile_rank(atr, 120)
    bb_pos = ((price - (bb_lo[-1] or price)) / max((bb_up[-1] or price) - (bb_lo[-1] or price), 1e-9))

    # StochRSI
    valid_rsi = [r for r in rsi[-20:] if r is not None]
    r_lo, r_hi = (min(valid_rsi), max(valid_rsi)) if valid_rsi else (30.0, 70.0)
    stoch_k = ((rsi_v - r_lo) / max(r_hi - r_lo, 1e-6)) * 100.0

    # Swings & BOS detection
    swings = _detect_swings(work[-120:], 3, 3)
    swing_highs = [s for s in swings if s["kind"] == "high"]
    swing_lows = [s for s in swings if s["kind"] == "low"]
    last_sh = swing_highs[-1]["price"] if swing_highs else max(b["h"] for b in work[-30:])
    last_sl = swing_lows[-1]["price"] if swing_lows else min(b["l"] for b in work[-30:])
    prev_sh = swing_highs[-2]["price"] if len(swing_highs) >= 2 else last_sh
    prev_sl = swing_lows[-2]["price"] if len(swing_lows) >= 2 else last_sl

    bos_up = price > prev_sh and last_sl >= prev_sl * 0.995
    bos_down = price < prev_sl and last_sh <= prev_sh * 1.005

    # Higher-timeframe bias (EMA200 + EMA50)
    htf_bull = price > e200_v and e50_v >= e200_v
    htf_bear = price < e200_v and e50_v <= e200_v

    # 6 Confluence dimensions (0-10 each)
    c_htf = 8 if htf_bull else (2 if htf_bear else 5)
    c_struct = 9 if bos_up else (2 if bos_down else (7 if price > e20_v else 4))
    # Liquidity sweep check
    recent_lo = min(b["l"] for b in work[-10:])
    recent_hi = max(b["h"] for b in work[-10:])
    swept_low = recent_lo < prev_sl and price > prev_sl
    swept_high = recent_hi > prev_sh and price < prev_sh
    c_liq = 8 if swept_low else (3 if swept_high else 6)
    # Premium/Discount zone within 60-bar range
    rng_hi = max(b["h"] for b in work[-60:])
    rng_lo = min(b["l"] for b in work[-60:])
    eq_mid = (rng_hi + rng_lo) / 2.0
    in_discount = price <= eq_mid
    c_zone = 7 if in_discount else 4
    c_ind = 8 if (rsi_v >= 52 and mh_v > 0) else (3 if (rsi_v <= 48 and mh_v < 0) else 5)
    dist_ema_atr = abs(price - e20_v) / max(atr_v, 1e-9)
    c_entry = 8 if dist_ema_atr <= 0.8 else (6 if dist_ema_atr <= 1.6 else 3)

    bull_votes = sum(1 for s in (c_htf, c_struct, c_liq, c_zone, c_ind, c_entry) if s >= 6)
    side = "long" if (c_struct + c_ind + c_htf) >= 17 else "short"

    # Flip dimension scores if short so score measures alignment with chosen direction
    def align(score: int) -> int:
        return score if side == "long" else (10 - score)

    c_scores = [
        {"name": "大週期方向", "score": align(c_htf), "max": 10, "detail": f"現價 {'高於' if price > e200_v else '低於'} EMA200 ({e200_v:.2f})，大週期{'偏多' if htf_bull else ('偏空' if htf_bear else '中性')}"},
        {"name": "市場結構", "score": align(c_struct), "max": 10, "detail": f"{'近期向上 BOS' if bos_up else ('近期向下 BOS' if bos_down else '區間震盪未破前高/前低')}（前高 {prev_sh:.2f} / 前低 {prev_sl:.2f}）"},
        {"name": "流動性掃除", "score": align(c_liq), "max": 10, "detail": "下方掃流動性後收回" if swept_low else ("上方掃流動性後回落" if swept_high else "近期無顯著反向掃流動性")},
        {"name": "溢價／折價與區間", "score": align(c_zone), "max": 10, "detail": f"位於近 60 根區間{'折價區' if in_discount else '溢價區'}（中軸 {eq_mid:.2f}）"},
        {"name": "指標匯流", "score": align(c_ind), "max": 10, "detail": f"RSI {rsi_v:.1f}，MACD 柱體{'零軸上' if mh_v >= 0 else '零軸下'}且{'擴張' if abs(mh_v) >= abs(mh_prev) else '收斂'}"},
        {"name": "入場位置", "score": c_entry, "max": 10, "detail": f"距 EMA20 約 {dist_ema_atr:.2f} 倍 ATR"},
    ]
    total_score = round(sum(x["score"] for x in c_scores) / 60.0 * 100.0)
    conviction = "匯流偏強" if total_score >= 68 else ("匯流偏弱" if total_score < 52 else "匯流中性")

    # Entry zone, SL, TP1, TP2
    if side == "long":
        entry_low = round(min(price, e20_v) - 0.25 * atr_v, 4)
        entry_high = round(min(price, e20_v + 0.15 * atr_v), 4)
        if entry_high < entry_low:
            entry_low, entry_high = round(price - 0.4 * atr_v, 4), round(price, 4)
        entry_mid = (entry_low + entry_high) / 2.0
        sl = round(min(last_sl, entry_low) - 0.6 * atr_v, 4)
        risk = max(entry_mid - sl, atr_v * 0.8)
        tp1 = round(entry_mid + risk * 1.8, 4)
        tp2 = round(entry_mid + risk * 3.0, 4)
    else:
        entry_low = round(max(price, e20_v - 0.15 * atr_v), 4)
        entry_high = round(max(price, e20_v) + 0.25 * atr_v, 4)
        if entry_high < entry_low:
            entry_low, entry_high = round(price, 4), round(price + 0.4 * atr_v, 4)
        entry_mid = (entry_low + entry_high) / 2.0
        sl = round(max(last_sh, entry_high) + 0.6 * atr_v, 4)
        risk = max(sl - entry_mid, atr_v * 0.8)
        tp1 = round(entry_mid - risk * 1.8, 4)
        tp2 = round(entry_mid - risk * 3.0, 4)

    patterns = []
    if bos_up:
        patterns.append({"name": "結構突破 BOS（向上）", "category": "聰明錢"})
    elif bos_down:
        patterns.append({"name": "結構跌破 BOS（向下）", "category": "聰明錢"})
    if bw_pctile <= 30.0:
        patterns.append({"name": "布林帶寬收窄壓縮", "category": "圖表型態"})
    if abs(price - last_sh) / price <= 0.015:
        patterns.append({"name": "測試前高壓力區", "category": "關鍵價位"})
    if abs(price - last_sl) / price <= 0.015:
        patterns.append({"name": "回測前低支撐區", "category": "關鍵價位"})
    if not patterns:
        patterns.append({"name": "均線動態支撐／壓力跟隨", "category": "關鍵價位"})

    fr_cur = funding[-1]["r"] if funding else 0.0
    fr_apr = fr_cur * 3.0 * 365.0 * 100.0
    fr_hist = [f["r"] for f in funding[-90:]] if funding else [0.0]
    fr_pctile = round(sum(1 for x in fr_hist if x <= fr_cur) / max(len(fr_hist), 1) * 100.0, 1)

    technicals = [
        {"name": "EMA 排列 (20/50/200)", "value": "多頭排列" if (e20_v > e50_v > e200_v) else ("空頭排列" if (e20_v < e50_v < e200_v) else "均線糾結"), "bias": "偏多" if e20_v > e50_v else ("偏空" if e20_v < e50_v else "中性"), "note": f"EMA20 {e20_v:.2f} · EMA50 {e50_v:.2f} · EMA200 {e200_v:.2f}"},
        {"name": "RSI (14)", "value": f"{rsi_v:.1f}", "bias": "偏多" if rsi_v >= 55 else ("偏空" if rsi_v <= 45 else "中性"), "note": "50 以上偏強，70 以上防超買、30 以下防超賣"},
        {"name": "MACD 柱體", "value": f"{mh_v:+.4f}", "bias": "偏多" if mh_v > 0 else ("偏空" if mh_v < 0 else "中性"), "note": f"柱體{'擴張' if abs(mh_v) >= abs(mh_prev) else '收斂'}"},
        {"name": "布林通道", "value": f"%B {bb_pos:.2f} · 帶寬 {bw_pctile:.0f} 分位", "bias": "中性", "note": "帶寬處近 120 根低分位時留意變盤"},
        {"name": "ADX 趨勢強度", "value": f"{adx_v:.1f}", "bias": "偏多" if (adx_v >= 25 and e20_v > e50_v) else ("偏空" if (adx_v >= 25 and e20_v < e50_v) else "中性"), "note": "ADX < 20 屬無明確趨勢盤整"},
        {"name": "隨機 RSI (StochRSI)", "value": f"K {stoch_k:.1f}", "bias": "偏多" if stoch_k > 60 else ("偏空" if stoch_k < 40 else "中性"), "note": "短線擺盪動能指標"},
        {"name": "ATR 波動率", "value": f"{atr_pct:.2f}% · {atr_pctile:.0f} 分位", "bias": "中性", "note": "僅衡量波幅大小，作為止損距離基準"},
        {"name": "資金費率（OKX 真實歷史）", "value": f"{fr_cur * 100:+.4f}% / 8h (年化 {fr_apr:+.1f}%)", "bias": "偏空" if fr_apr >= 20 else ("偏多" if fr_apr < 0 else "中性"), "note": f"位於近 90 期第 {fr_pctile:.0f} 百分位"},
    ]

    risk_warnings: list[str] = []
    if (side == "long" and htf_bear) or (side == "short" and htf_bull):
        risk_warnings.append("大週期均線與本計畫方向相反，僅適合短波段嚴控止損")
    if dist_ema_atr > 1.8:
        risk_warnings.append(f"現價已偏離 EMA20 達 {dist_ema_atr:.1f} 倍 ATR，直接追單風報比欠佳")
    if abs(fr_apr) >= 20:
        risk_warnings.append(f"資金費率年化 {fr_apr:+.1f}%，單邊槓桿擁擠需警惕反向擠壓")
    if not risk_warnings:
        risk_warnings.append("注意本機資料為已收盤歷史切面，執行前仍須核對即時盤口與風控上限")

    side_zh = "做多" if side == "long" else "做空"
    return {
        "symbol": symbol.upper(),
        "interval": interval,
        "source": "okx_local_authorized_archive",
        "as_of_ms": int(work[-1]["t"]),
        "price": round(price, 4),
        "side": side,
        "side_zh": side_zh,
        "score": total_score,
        "conviction": conviction,
        "plan": {
            "entry_low": entry_low,
            "entry_high": entry_high,
            "tp1": tp1,
            "tp2": tp2,
            "stop_loss": sl,
            "rr1": 1.8,
            "rr2": 3.0,
            "horizon": "1–5 天" if interval.upper() == "4H" else "4–24 小時",
            "summary": f"{'偏多' if side == 'long' else '偏空'}：等待回測 {entry_low}–{entry_high} 尋求{side_zh}，止損 {sl}，目標 {tp1} / {tp2}",
        },
        "patterns": patterns,
        "confluence": {
            "aligned_count": sum(1 for x in c_scores if x["score"] >= 6),
            "total": 6,
            "bull_votes": bull_votes,
            "items": c_scores,
        },
        "technicals": technicals,
        "scenarios": {
            "primary": f"維持{side_zh}結構，等待價格測試 {entry_low}–{entry_high} 企穩後看目標一 {tp1}、延伸 {tp2}。",
            "invalidation": f"收盤{'跌破' if side == 'long' else '站上'} {sl} 則本結構計畫失效。",
            "alternative": f"若有效突破失效位 {sl}，轉為觀察反向結構目標 {round(sl - risk if side == 'long' else sl + risk, 4)}。",
        },
        "risk_warnings": risk_warnings,
        "narrative": f"{symbol.upper()} {interval} 目前收盤 {price:.4f}，六項匯流評分 {total_score}/100（{conviction}）。結構偏向{side_zh}，關鍵參考止損設於 {sl}，目標一 {tp1}（1.8R）、目標二 {tp2}（3.0R）。評分衡量條件匯流度，非勝率保證。",
    }


class PlanScoreRequest(BaseModel):
    symbol: str = "BTC-USDT-SWAP"
    side: str = Field("long", pattern="^(long|short)$")
    entry: float = Field(..., gt=0)
    stop_loss: float = Field(..., gt=0)
    take_profits: list[float] = Field(..., min_length=1)
    leverage: float = Field(5.0, ge=1.0, le=125.0)
    margin_usdt: float = Field(500.0, gt=0)
    fee_bps: float = Field(5.0, ge=0.0, le=50.0)


def evaluate_trade_plan(data_root: Path, req: PlanScoreRequest) -> dict[str, Any]:
    candles = load_candles(data_root, req.symbol, "4H")
    if len(candles) < 60:
        raise HTTPException(404, f"dataset_not_found:{req.symbol}")
    funding = load_funding(data_root, req.symbol)
    work = candles[-220:]
    closes = [b["c"] for b in work]
    e20 = _ema_series(closes, 20)[-1] or work[-1]["c"]
    e50 = _ema_series(closes, 50)[-1] or work[-1]["c"]
    e200 = _ema_series(closes, 200)[-1] or e50
    rsi_v = _rsi_series(closes, 14)[-1] or 50.0
    atr_v = _atr_series(work, 14)[-1] or (work[-1]["c"] * 0.02)
    daily_atr = atr_v * math.sqrt(6.0)

    is_long = req.side == "long"
    tp_main = req.take_profits[0]
    if is_long and (req.stop_loss >= req.entry or tp_main <= req.entry):
        raise HTTPException(422, "invalid_long_levels_require_sl_lt_entry_lt_tp")
    if not is_long and (req.stop_loss <= req.entry or tp_main >= req.entry):
        raise HTTPException(422, "invalid_short_levels_require_tp_lt_entry_lt_sl")

    notional = req.margin_usdt * req.leverage
    qty = notional / req.entry
    sl_dist_pct = abs(req.entry - req.stop_loss) / req.entry
    tp_dist_pct = abs(tp_main - req.entry) / req.entry
    roundtrip_fee = notional * (req.fee_bps / 10000.0) * 2.0

    gross_tp = qty * abs(tp_main - req.entry)
    gross_sl = qty * abs(req.entry - req.stop_loss)
    net_tp = gross_tp - roundtrip_fee
    net_sl = gross_sl + roundtrip_fee
    gross_rr = gross_tp / max(gross_sl, 1e-9)
    net_rr = net_tp / max(net_sl, 1e-9)
    breakeven_wr = (1.0 / (1.0 + max(net_rr, 0.01))) * 100.0

    mmr = 0.005
    liq_dist_pct = max(0.002, (1.0 / req.leverage) - mmr)
    liq_price = req.entry * (1.0 - liq_dist_pct) if is_long else req.entry * (1.0 + liq_dist_pct)
    liq_to_sl_ratio = liq_dist_pct / max(sl_dist_pct, 1e-6)
    sl_margin_loss_pct = (net_sl / req.margin_usdt) * 100.0

    # 1. Trend direction (20%)
    aligned_emas = sum(
        1
        for cond in (
            (req.entry > e20) if is_long else (req.entry < e20),
            (e20 > e50) if is_long else (e20 < e50),
            (e50 > e200) if is_long else (e50 < e200),
        )
        if cond
    )
    s_trend = [25, 55, 78, 95][aligned_emas]

    # 2. Momentum RSI (10%)
    if is_long:
        s_mom = 82 if 50 <= rsi_v <= 68 else (60 if 40 <= rsi_v < 50 else (45 if rsi_v > 72 else 35))
    else:
        s_mom = 82 if 32 <= rsi_v <= 50 else (60 if 50 < rsi_v <= 60 else (45 if rsi_v < 28 else 35))

    # 3. Structure obstacles between entry and TP (15%)
    swings = _detect_swings(work[-100:], 3, 3)
    if is_long:
        obstacles = sorted({round(s["price"], 2) for s in swings if s["kind"] == "high" and req.entry < s["price"] < tp_main})
        protections = sorted({round(s["price"], 2) for s in swings if s["kind"] == "low" and req.stop_loss < s["price"] < req.entry}, reverse=True)
    else:
        obstacles = sorted({round(s["price"], 2) for s in swings if s["kind"] == "low" and tp_main < s["price"] < req.entry}, reverse=True)
        protections = sorted({round(s["price"], 2) for s in swings if s["kind"] == "high" and req.entry < s["price"] < req.stop_loss})
    s_struct = max(25, 92 - len(obstacles) * 16 + (8 if protections else 0))
    s_struct = min(98, s_struct)

    # 4. Volatility reasonableness (10%)
    sl_atr_mult = abs(req.entry - req.stop_loss) / max(daily_atr, 1e-9)
    tp_atr_mult = abs(tp_main - req.entry) / max(daily_atr, 1e-9)
    if 0.25 <= sl_atr_mult <= 1.2:
        s_vol = 84
    elif sl_atr_mult < 0.25:
        s_vol = 42
    else:
        s_vol = 64

    # 5. Risk/Reward & Fees (15%)
    if net_rr >= 2.5:
        s_rr = 94
    elif net_rr >= 1.8:
        s_rr = 80
    elif net_rr >= 1.2:
        s_rr = 64
    elif net_rr >= 0.8:
        s_rr = 42
    else:
        s_rr = 20

    # 6. Leverage safety (15%)
    if liq_to_sl_ratio >= 3.5 and sl_margin_loss_pct <= 20:
        s_lev = 94
    elif liq_to_sl_ratio >= 2.0 and sl_margin_loss_pct <= 35:
        s_lev = 74
    elif liq_to_sl_ratio >= 1.2:
        s_lev = 46
    else:
        s_lev = 15

    # 7. Funding crowding (8%)
    fr_cur = funding[-1]["r"] if funding else 0.0
    fr_apr = fr_cur * 3.0 * 365.0 * 100.0
    crowded_same = (is_long and fr_apr > 18) or ((not is_long) and fr_apr < -12)
    favorable_crowd = (is_long and fr_apr < 0) or ((not is_long) and fr_apr > 15)
    s_crowd = 36 if crowded_same else (84 if favorable_crowd else 62)

    # 8. Recent flow / bar momentum (7%)
    chg24 = (work[-1]["c"] / work[-7]["c"] - 1.0) * 100.0
    same_24h = (chg24 > 0) == is_long
    if same_24h and abs(chg24) <= 5.0:
        s_flow = 76
    elif same_24h and abs(chg24) > 5.0:
        s_flow = 44  # chasing
    else:
        s_flow = 56

    factors = [
        {"id": "trend", "name": "趨勢方向", "weight": 20, "score": s_trend, "note": f"3 條關鍵均線中 {aligned_emas} 條與{'做多' if is_long else '做空'}方向一致"},
        {"id": "momentum", "name": "動能", "weight": 10, "score": s_mom, "note": f"4H RSI {rsi_v:.1f}"},
        {"id": "structure", "name": "結構位置", "weight": 15, "score": s_struct, "note": f"到止盈前有 {len(obstacles)} 道歷史轉折價位" + (f"（第一道 {obstacles[0]}）" if obstacles else "（上方無近期阻礙）")},
        {"id": "volatility", "name": "波動合理性", "weight": 10, "score": s_vol, "note": f"止損為 {sl_atr_mult:.2f} 倍日均波幅、止盈為 {tp_atr_mult:.2f} 倍日均波幅"},
        {"id": "rr_fee", "name": "風報比與手續費", "weight": 15, "score": s_rr, "note": f"扣手續費後淨風報比 {net_rr:.2f} : 1（損益平衡勝率 {breakeven_wr:.1f}%）"},
        {"id": "leverage", "name": "槓桿安全", "weight": 15, "score": s_lev, "note": f"強平距離為止損的 {liq_to_sl_ratio:.1f} 倍，觸及止損虧保證金 {sl_margin_loss_pct:.1f}%"},
        {"id": "crowding", "name": "費率擁擠度", "weight": 8, "score": s_crowd, "note": f"年化資金費率 {fr_apr:+.1f}%（{'同向偏擠' if crowded_same else ('有利反擠' if favorable_crowd else '中性')}）"},
        {"id": "flow", "name": "短線追價檢核", "weight": 7, "score": s_flow, "note": f"近 24H 漲跌 {chg24:+.2f}%{'，留意追價風險' if same_24h and abs(chg24) > 5 else ''}"},
    ]
    total_score = round(sum(f["score"] * f["weight"] for f in factors) / 100.0)
    grade = "優秀" if total_score >= 78 else ("良好" if total_score >= 66 else ("普通" if total_score >= 52 else "高風險"))

    weakest = min(factors, key=lambda x: x["score"])
    half_lev = max(1.0, round(req.leverage / 2.0, 1))
    half_sl_loss = req.margin_usdt * half_lev * sl_dist_pct + (req.margin_usdt * half_lev * (req.fee_bps / 10000.0) * 2.0)
    half_tp_gain = req.margin_usdt * half_lev * tp_dist_pct - (req.margin_usdt * half_lev * (req.fee_bps / 10000.0) * 2.0)
    half_liq_ratio = max(0.002, (1.0 / half_lev) - mmr) / max(sl_dist_pct, 1e-6)

    review_sections = [
        {"title": "結論", "body": f"綜合評分 {total_score}/100（{grade}）。最弱環節為「{weakest['name']}」（{weakest['score']} 分）：{weakest['note']}。"},
        {"title": "最大風險", "body": f"若觸及止損 {req.stop_loss}，含來回手續費共虧損 {net_sl:.2f} USDT（占保證金 {sl_margin_loss_pct:.1f}%）。{'強平距離過近，存在針腳穿倉風險！' if liq_to_sl_ratio < 1.8 else '強平距離具安全緩衝。'}"},
        {"title": "價位檢查", "body": (f"止損外側有 {protections[0]} 結構護盾；" if protections else "止損前未見明顯近期結構支撐；") + (f"止盈 {tp_main} 之前需先消化 {', '.join(str(x) for x in obstacles[:3])}。" if obstacles else f"至止盈 {tp_main} 之間無近期明顯結構壓力。")},
        {"title": "槓桿與倉位", "body": f"目前 {req.leverage:g}x 對應名義倉位 {notional:,.2f} USDT、強平價 {liq_price:,.4f}。若降槓桿至 {half_lev:g}x：止損虧損降為 {half_sl_loss:.2f} USDT（保證金 {half_sl_loss / req.margin_usdt * 100:.1f}%），強平距離拉長為止損的 {half_liq_ratio:.1f} 倍，止盈淨賺 {half_tp_gain:.2f} USDT。"},
        {"title": "計畫失效", "body": f"若 4H 收盤有效{'跌破' if is_long else '突破'} {req.stop_loss}，本筆計畫前提失效，依紀律嚴格止損不攤平。"},
    ]

    return {
        "symbol": req.symbol.upper(),
        "side": req.side,
        "score": total_score,
        "grade": grade,
        "metrics": {
            "notional_usdt": round(notional, 2),
            "liq_price": round(liq_price, 4),
            "liq_to_sl_ratio": round(liq_to_sl_ratio, 2),
            "gross_rr": round(gross_rr, 2),
            "net_rr": round(net_rr, 2),
            "net_tp_usdt": round(net_tp, 2),
            "net_sl_usdt": round(-net_sl, 2),
            "roundtrip_fee_usdt": round(roundtrip_fee, 2),
            "breakeven_win_rate_pct": round(breakeven_wr, 1),
            "sl_margin_loss_pct": round(sl_margin_loss_pct, 1),
        },
        "factors": factors,
        "review_sections": review_sections,
        "disclaimer": "評分依本機真實 OKX 歷史切面與算術公式計算，不是勝率預測，亦不構成投資建議。",
    }


class BotSimulateRequest(BaseModel):
    bot_type: str = Field("GRID", pattern="^(GRID|DCA|NEUTRAL)$")
    symbol: str = "BTC-USDT-SWAP"
    investment_usdt: float = Field(1000.0, ge=10.0, le=1_000_000.0)
    leverage: float = Field(2.0, ge=1.0, le=20.0)
    days: int = Field(30, ge=7, le=365)
    # GRID options
    lower: float | None = None
    upper: float | None = None
    grids: int = Field(18, ge=4, le=80)
    spacing: str = Field("GEO", pattern="^(GEO|ARITH)$")
    # DCA options
    safety_orders: int = Field(6, ge=1, le=12)
    step_pct: float = Field(1.5, ge=0.3, le=15.0)
    tp_pct: float = Field(1.2, ge=0.3, le=20.0)
    volume_scale: float = Field(1.5, ge=1.0, le=2.5)


def simulate_bot(data_root: Path, req: BotSimulateRequest) -> dict[str, Any]:
    candles = load_candles(data_root, req.symbol, "4H")
    if len(candles) < 60:
        raise HTTPException(404, f"dataset_not_found:{req.symbol}")
    bars_needed = min(len(candles), max(42, req.days * 6))
    win = candles[-bars_needed:]
    cur_price = win[-1]["c"]
    fee_rate = 0.0005

    if req.bot_type == "GRID":
        lo = req.lower if (req.lower and req.lower > 0) else round(cur_price * 0.90, 4)
        hi = req.upper if (req.upper and req.upper > lo) else round(cur_price * 1.10, 4)
        n = req.grids
        if req.spacing == "GEO":
            ratio = (hi / lo) ** (1.0 / n)
            levels = [lo * (ratio**i) for i in range(n + 1)]
        else:
            step = (hi - lo) / n
            levels = [lo + step * i for i in range(n + 1)]

        notional = req.investment_usdt * req.leverage
        per_grid_usdt = notional / n
        ladder = [
            {
                "level": i + 1,
                "price": round(p, 4),
                "side": "SELL" if p > cur_price * 1.001 else ("BUY" if p < cur_price * 0.999 else "CURRENT"),
                "order_usdt": round(per_grid_usdt, 2),
            }
            for i, p in enumerate(reversed(levels))
        ]

        # Real bar-by-bar crossing simulation on win[]
        realized = 0.0
        trades = 0
        cycles = 0
        # Track active grid index nearest start open
        start_p = win[0]["o"]
        cur_idx = min(range(len(levels)), key=lambda i: abs(levels[i] - start_p))
        inventory_qty = 0.0
        avg_cost = start_p
        peak_eq = req.investment_usdt
        max_dd = 0.0
        curve: list[dict[str, Any]] = []

        for bar in win:
            for target_p in (bar["l"], bar["h"], bar["c"]):
                # Price moved down -> buy grids crossed
                while cur_idx > 0 and target_p <= levels[cur_idx - 1]:
                    cur_idx -= 1
                    fill_p = levels[cur_idx]
                    qty = per_grid_usdt / fill_p
                    new_qty = inventory_qty + qty
                    avg_cost = (avg_cost * inventory_qty + fill_p * qty) / max(new_qty, 1e-12) if inventory_qty >= 0 else fill_p
                    inventory_qty = new_qty
                    realized -= per_grid_usdt * fee_rate
                    trades += 1
                # Price moved up -> sell grids crossed
                while cur_idx < len(levels) - 1 and target_p >= levels[cur_idx + 1]:
                    cur_idx += 1
                    fill_p = levels[cur_idx]
                    qty = per_grid_usdt / fill_p
                    if inventory_qty > 0:
                        close_qty = min(inventory_qty, qty)
                        realized += close_qty * (fill_p - avg_cost)
                        inventory_qty -= close_qty
                        cycles += 1
                    realized -= per_grid_usdt * fee_rate
                    trades += 1
            unreal = inventory_qty * (bar["c"] - avg_cost) if inventory_qty > 0 else 0.0
            eq = max(0.0, req.investment_usdt + realized + unreal)
            peak_eq = max(peak_eq, eq)
            dd = ((peak_eq - eq) / peak_eq * 100.0) if peak_eq > 0 else 0.0
            max_dd = max(max_dd, dd)
            curve.append({"t": int(bar["t"]), "equity": round(eq, 2)})

        final_eq = curve[-1]["equity"] if curve else req.investment_usdt
        pnl = final_eq - req.investment_usdt
        pnl_pct = (pnl / req.investment_usdt) * 100.0
        apr_pct = pnl_pct * (365.0 / max(req.days, 1))
        est_liq = round(max(0.0, lo * (1.0 - (1.0 / req.leverage) * 0.72)), 4)
        return {
            "bot_type": "GRID",
            "symbol": req.symbol.upper(),
            "days": req.days,
            "current_price": round(cur_price, 4),
            "preview": {
                "lower": round(lo, 4),
                "upper": round(hi, 4),
                "grids": n,
                "required_margin_usdt": round(req.investment_usdt, 2),
                "per_grid_usdt": round(per_grid_usdt, 2),
                "est_liq_price": est_liq,
                "ladder": ladder,
            },
            "backtest": {
                "pnl_usdt": round(pnl, 2),
                "pnl_pct": round(pnl_pct, 2),
                "apr_pct": round(apr_pct, 1),
                "max_drawdown_pct": round(-max_dd, 2),
                "trades": trades,
                "cycles": cycles,
                "equity": curve[:: max(1, len(curve) // 90)],
            },
            "source": "okx_local_authorized_archive",
        }

    if req.bot_type == "DCA":
        # Build base + safety orders preview ladder
        weights = [1.0] + [req.volume_scale**i for i in range(req.safety_orders)]
        total_w = sum(weights)
        total_notional = req.investment_usdt * req.leverage
        layers = []
        cum_usdt = 0.0
        cum_qty = 0.0
        step_factor = 1.0
        cur_trigger = cur_price
        for idx, w in enumerate(weights):
            if idx > 0:
                cur_trigger = cur_trigger * (1.0 - (req.step_pct / 100.0) * step_factor)
                step_factor *= 1.15
            amt = total_notional * (w / total_w)
            qty = amt / cur_trigger
            cum_usdt += amt
            cum_qty += qty
            layers.append(
                {
                    "layer": "首單" if idx == 0 else f"#{idx}",
                    "trigger_price": round(cur_trigger, 4),
                    "order_usdt": round(amt, 2),
                    "avg_entry": round(cum_usdt / cum_qty, 4),
                }
            )
        avg_full = cum_usdt / cum_qty
        est_liq = round(max(0.0, avg_full * (1.0 - max(0.05, (1.0 / req.leverage) - 0.005))), 4)

        # Historical DCA simulation
        realized = 0.0
        cycles = 0
        trades = 0
        pos_qty = 0.0
        pos_cost = 0.0
        filled_layers = 0
        cycle_triggers: list[tuple[float, float]] = []
        peak_eq = req.investment_usdt
        max_dd = 0.0
        curve = []

        for bar in win:
            if pos_qty == 0:
                base_amt = total_notional * (weights[0] / total_w)
                pos_qty = base_amt / bar["o"]
                pos_cost = bar["o"]
                filled_layers = 1
                realized -= base_amt * fee_rate
                trades += 1
                # Compute safety levels relative to cycle entry
                cycle_triggers = []
                tp_p = bar["o"]
                sf = 1.0
                for j in range(1, len(weights)):
                    tp_p = tp_p * (1.0 - (req.step_pct / 100.0) * sf)
                    sf *= 1.15
                    cycle_triggers.append((tp_p, total_notional * (weights[j] / total_w)))

            # Check safety orders on bar low
            while filled_layers <= req.safety_orders:
                trig_p, amt = cycle_triggers[filled_layers - 1]
                if bar["l"] <= trig_p:
                    add_qty = amt / trig_p
                    pos_cost = (pos_cost * pos_qty + amt) / (pos_qty + add_qty)
                    pos_qty += add_qty
                    filled_layers += 1
                    realized -= amt * fee_rate
                    trades += 1
                else:
                    break

            # Check take-profit on bar high
            tp_target = pos_cost * (1.0 + req.tp_pct / 100.0)
            if pos_qty > 0 and bar["h"] >= tp_target:
                realized += pos_qty * (tp_target - pos_cost) - (pos_qty * tp_target * fee_rate)
                pos_qty = 0.0
                pos_cost = 0.0
                filled_layers = 0
                cycles += 1
                trades += 1

            unreal = pos_qty * (bar["c"] - pos_cost) if pos_qty > 0 else 0.0
            eq = max(0.0, req.investment_usdt + realized + unreal)
            peak_eq = max(peak_eq, eq)
            dd = ((peak_eq - eq) / peak_eq * 100.0) if peak_eq > 0 else 0.0
            max_dd = max(max_dd, dd)
            curve.append({"t": int(bar["t"]), "equity": round(eq, 2)})

        final_eq = curve[-1]["equity"] if curve else req.investment_usdt
        pnl = final_eq - req.investment_usdt
        pnl_pct = (pnl / req.investment_usdt) * 100.0
        apr_pct = pnl_pct * (365.0 / max(req.days, 1))
        return {
            "bot_type": "DCA",
            "symbol": req.symbol.upper(),
            "days": req.days,
            "current_price": round(cur_price, 4),
            "preview": {
                "required_margin_usdt": round(req.investment_usdt, 2),
                "base_order_usdt": layers[0]["order_usdt"],
                "est_liq_price": est_liq,
                "layers": layers,
            },
            "backtest": {
                "pnl_usdt": round(pnl, 2),
                "pnl_pct": round(pnl_pct, 2),
                "apr_pct": round(apr_pct, 1),
                "max_drawdown_pct": round(-max_dd, 2),
                "trades": trades,
                "cycles": cycles,
                "equity": curve[:: max(1, len(curve) // 90)],
            },
            "source": "okx_local_authorized_archive",
        }

    # NEUTRAL: Spot + Perp Funding Rate Carry simulation using real funding_full.csv
    funding = load_funding(data_root, req.symbol)
    if not funding:
        raise HTTPException(404, f"funding_not_found:{req.symbol}")
    periods_needed = min(len(funding), max(21, req.days * 3))
    f_win = funding[-periods_needed:]
    # Per leg notional: spot 1x + perp short 1x -> split capital 50/50 at 1x, or scaled conservatively
    leg_notional = req.investment_usdt * (req.leverage / (1.0 + req.leverage))
    open_close_fee = leg_notional * 0.0010  # 10 bps roundtrip conservative spot+perp entry/exit
    eq = req.investment_usdt - open_close_fee
    peak_eq = req.investment_usdt
    max_dd = 0.0
    pos_periods = 0
    curve = []
    for f in f_win:
        if f["r"] > 0:
            pos_periods += 1
        eq += leg_notional * f["r"]
        peak_eq = max(peak_eq, eq)
        dd = ((peak_eq - eq) / peak_eq * 100.0) if peak_eq > 0 else 0.0
        max_dd = max(max_dd, dd)
        curve.append({"t": int(f["t"]), "equity": round(eq, 2)})

    pnl = eq - req.investment_usdt
    pnl_pct = (pnl / req.investment_usdt) * 100.0
    actual_days = max(1.0, len(f_win) / 3.0)
    apr_pct = pnl_pct * (365.0 / actual_days)

    # Cross-symbol carry leaderboard from real 30d funding
    leaderboard = []
    for sym in RESEARCH_PAIRS:
        if not sym.endswith("-SWAP"):
            continue
        fl = load_funding(data_root, sym)
        if len(fl) < 30:
            continue
        r30 = [x["r"] for x in fl[-90:]]
        avg_apr = (sum(r30) / len(r30)) * 3.0 * 365.0 * 100.0
        pos_ratio = sum(1 for x in r30 if x > 0) / len(r30) * 100.0
        leaderboard.append(
            {
                "symbol": sym,
                "base": sym.split("-")[0],
                "apr_30d_pct": round(avg_apr, 2),
                "positive_ratio_pct": round(pos_ratio, 1),
                "latest_rate_pct": round(fl[-1]["r"] * 100.0, 4),
            }
        )
    leaderboard.sort(key=lambda x: x["apr_30d_pct"], reverse=True)

    return {
        "bot_type": "NEUTRAL",
        "symbol": req.symbol.upper(),
        "days": round(actual_days),
        "current_price": round(cur_price, 4),
        "preview": {
            "required_margin_usdt": round(req.investment_usdt, 2),
            "per_leg_notional_usdt": round(leg_notional, 2),
            "est_roundtrip_fee_usdt": round(open_close_fee, 2),
            "positive_periods_pct": round(pos_periods / max(len(f_win), 1) * 100.0, 1),
            "leaderboard": leaderboard,
        },
        "backtest": {
            "pnl_usdt": round(pnl, 2),
            "pnl_pct": round(pnl_pct, 2),
            "apr_pct": round(apr_pct, 2),
            "max_drawdown_pct": round(-max_dd, 2),
            "trades": 2,
            "cycles": len(f_win),
            "equity": curve[:: max(1, len(curve) // 90)],
        },
        "source": "okx_local_authorized_archive",
    }


def build_leverage_lab(data_root: Path, symbol: str = "BTC-USDT-SWAP", days: int = 365) -> dict[str, Any]:
    # Prefer 1H if available (BTC has 3Y 1H), else 4H
    iv = "1H" if _resolve_candle_path(data_root, symbol, "1H") is not None else "4H"
    candles = load_candles(data_root, symbol, iv)
    if len(candles) < 100:
        raise HTTPException(404, f"dataset_not_found:{symbol}")
    bars_per_day = 24 if iv == "1H" else 6
    bars_per_year = bars_per_day * 365
    win = candles[-(days * bars_per_day) :]

    rets = [(win[i]["c"] / win[i - 1]["c"] - 1.0) * 100.0 for i in range(1, len(win))]
    n = len(rets)
    mean = sum(rets) / n
    var = sum((r - mean) ** 2 for r in rets) / max(n - 1, 1)
    sd = math.sqrt(max(var, 1e-12))
    skew = sum(((r - mean) / sd) ** 3 for r in rets) / n
    excess_kurt = sum(((r - mean) / sd) ** 4 for r in rets) / n - 3.0
    student_t_df = round(6.0 / max(excess_kurt, 0.25) + 4.0, 2)
    ann_vol = sd * math.sqrt(bars_per_year)

    sorted_rets = sorted(rets)
    quantiles = [
        {"q": q, "pct": round(_quantile(sorted_rets, q), 4)}
        for q in (0.001, 0.01, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99, 0.999)
    ]
    worst_bar = min(rets)
    best_bar = max(rets)
    worst_wick = min((b["l"] / b["o"] - 1.0) * 100.0 for b in win)

    # Historical 7-day rolling entry liquidation replay (Sentrix methodology)
    hold_bars = 7 * bars_per_day
    mmr = 0.005
    leverages = [2, 3, 5, 10, 15, 20, 30, 50]
    step = max(1, len(win) // 900)  # dense representative rolling entries
    # Precompute worst 7-day excursion for each entry once: O(N * hold) fast in Python
    long_excursions: list[float] = []
    short_excursions: list[float] = []
    max_start = len(win) - hold_bars
    for i in range(0, max(1, max_start), step):
        entry = win[i]["c"]
        sub = win[i + 1 : i + 1 + hold_bars]
        if not sub:
            continue
        min_l = min(b["l"] for b in sub)
        max_h = max(b["h"] for b in sub)
        long_excursions.append((entry - min_l) / entry)
        short_excursions.append((max_h - entry) / entry)

    trials = max(len(long_excursions), 1)
    survival_rows = []
    for lev in leverages:
        liq_dist = max(0.002, (1.0 / lev) - mmr)
        long_liqs = sum(1 for ex in long_excursions if ex >= liq_dist)
        short_liqs = sum(1 for ex in short_excursions if ex >= liq_dist)
        survival_rows.append(
            {
                "leverage": lev,
                "liq_distance_pct": round(liq_dist * 100.0, 2),
                "long_liq_pct": round(long_liqs / trials * 100.0, 1),
                "long_survival_pct": round((1.0 - long_liqs / trials) * 100.0, 1),
                "short_liq_pct": round(short_liqs / trials * 100.0, 1),
                "short_survival_pct": round((1.0 - short_liqs / trials) * 100.0, 1),
            }
        )

    return {
        "symbol": symbol.upper(),
        "interval": iv,
        "days": days,
        "bars": len(win),
        "trials_7d": len(long_excursions),
        "distribution": {
            "mean_pct": round(mean, 4),
            "vol_pct": round(sd, 4),
            "annualized_vol_pct": round(ann_vol, 2),
            "skew": round(skew, 3),
            "excess_kurtosis": round(excess_kurt, 2),
            "student_t_df": student_t_df,
            "best_bar_pct": round(best_bar, 2),
            "worst_bar_pct": round(worst_bar, 2),
            "worst_wick_pct": round(worst_wick, 2),
            "quantiles": quantiles,
        },
        "survival": survival_rows,
        "methodology": f"基於本機授權 OKX {symbol.upper()} {iv} 真實歷史 K 線：以收盤報酬估算肥尾自由度 ν = 6 / 超額峰度 + 4，並對近 {days} 天每期進場持有 7 天進行盤中高低點真實強平回放（維持保證金 0.5%，不計手續費與資金費）。歷史統計僅供風險教育。",
    }


def build_research_suite(
    data_root: Path,
    symbols: list[str],
    days: int = 180,
    heatmap_symbol: str = "BTC-USDT-SWAP",
) -> dict[str, Any]:
    # 1. Monthly returns heatmap for heatmap_symbol
    hm_candles = load_candles(data_root, heatmap_symbol, "4H")
    if not hm_candles:
        raise HTTPException(404, f"dataset_not_found:{heatmap_symbol}")

    by_ym: dict[tuple[int, int], list[dict[str, float]]] = {}
    daily_closes: dict[str, float] = {}
    for b in hm_candles:
        dt = datetime.fromtimestamp(b["t"] / 1000.0, tz=timezone.utc)
        by_ym.setdefault((dt.year, dt.month), []).append(b)
        daily_closes[dt.strftime("%Y-%m-%d")] = b["c"]

    years = sorted({y for y, _ in by_ym.keys()}, reverse=True)
    heatmap_rows = []
    month_buckets: dict[int, list[float]] = {m: [] for m in range(1, 13)}
    for y in years:
        months_map: dict[str, float | None] = {}
        y_first = None
        y_last = None
        for m in range(1, 13):
            bars = by_ym.get((y, m))
            if not bars:
                months_map[str(m)] = None
                continue
            ret = (bars[-1]["c"] / bars[0]["o"] - 1.0) * 100.0
            months_map[str(m)] = round(ret, 2)
            month_buckets[m].append(ret)
            if y_first is None:
                y_first = bars[0]["o"]
            y_last = bars[-1]["c"]
        y_ret = round((y_last / y_first - 1.0) * 100.0, 2) if (y_first and y_last) else None
        heatmap_rows.append({"year": y, "months": months_map, "annual_pct": y_ret})

    month_stats = {}
    for m in range(1, 13):
        vals = sorted(month_buckets[m])
        if not vals:
            month_stats[str(m)] = {"avg": None, "median": None, "win_rate": None}
        else:
            month_stats[str(m)] = {
                "avg": round(sum(vals) / len(vals), 2),
                "median": round(_quantile(vals, 0.5), 2),
                "win_rate": round(sum(1 for v in vals if v > 0) / len(vals) * 100.0, 0),
            }

    last_close = hm_candles[-1]["c"]
    profitable_days = sum(1 for c in daily_closes.values() if c <= last_close)
    profitable_days_pct = round(profitable_days / max(len(daily_closes), 1) * 100.0, 1)

    # 2. Multi-symbol normalized comparison + correlation matrix
    clean_syms = [s.strip().upper() for s in symbols if s.strip()][:6]
    if not clean_syms:
        clean_syms = ["BTC-USDT-SWAP", "ETH-USDT-SWAP", "SOL-USDT-SWAP"]

    bars_needed = days * 6
    series_map: dict[str, dict[int, float]] = {}
    all_ts: set[int] = set()
    for s in clean_syms:
        cs = load_candles(data_root, s, "4H")[-bars_needed:]
        if not cs:
            continue
        m = {int(b["t"]): b["c"] for b in cs}
        series_map[s] = m
        all_ts.update(m.keys())

    common_ts = sorted(ts for ts in all_ts if all(ts in m for m in series_map.values()))
    valid_syms = list(series_map.keys())
    compare_points: list[dict[str, Any]] = []
    if common_ts:
        step = max(1, len(common_ts) // 100)
        bases = {s: series_map[s][common_ts[0]] for s in valid_syms}
        for ts in common_ts[::step]:
            pt: dict[str, Any] = {"t": ts}
            for s in valid_syms:
                pt[s] = round(series_map[s][ts] / bases[s] * 100.0, 2)
            compare_points.append(pt)

    # Pairwise Pearson correlation on 4H log returns
    ret_vectors: dict[str, list[float]] = {}
    for s in valid_syms:
        prices = [series_map[s][ts] for ts in common_ts]
        ret_vectors[s] = [math.log(prices[i] / prices[i - 1]) for i in range(1, len(prices)) if prices[i - 1] > 0]

    corr_matrix: dict[str, dict[str, float]] = {}
    for s1 in valid_syms:
        corr_matrix[s1] = {}
        v1 = ret_vectors.get(s1, [])
        m1 = sum(v1) / len(v1) if v1 else 0.0
        for s2 in valid_syms:
            if s1 == s2:
                corr_matrix[s1][s2] = 1.0
                continue
            v2 = ret_vectors.get(s2, [])
            m2 = sum(v2) / len(v2) if v2 else 0.0
            k = min(len(v1), len(v2))
            if k < 5:
                corr_matrix[s1][s2] = 0.0
                continue
            cov = sum((v1[i] - m1) * (v2[i] - m2) for i in range(k))
            d1 = math.sqrt(sum((v1[i] - m1) ** 2 for i in range(k)))
            d2 = math.sqrt(sum((v2[i] - m2) ** 2 for i in range(k)))
            corr_matrix[s1][s2] = round(cov / (d1 * d2), 2) if (d1 > 0 and d2 > 0) else 0.0

    # 3. Historical extreme stress / crash events from BTC 4H 5-year history
    btc = load_candles(data_root, "BTC-USDT-SWAP", "4H")
    btc_fr = load_funding(data_root, "BTC-USDT-SWAP")
    fr_by_day: dict[str, float] = {}
    for f in btc_fr:
        day_k = datetime.fromtimestamp(f["t"] / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
        fr_by_day[day_k] = f["r"]

    by_day: dict[str, list[dict[str, float]]] = {}
    for b in btc:
        day_k = datetime.fromtimestamp(b["t"] / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
        by_day.setdefault(day_k, []).append(b)

    stress_events = []
    for day_k, bars in by_day.items():
        o = bars[0]["o"]
        c = bars[-1]["c"]
        h = max(x["h"] for x in bars)
        l = min(x["l"] for x in bars)
        ret_pct = (c / o - 1.0) * 100.0
        amp_pct = (h / l - 1.0) * 100.0
        if amp_pct >= 9.0 or abs(ret_pct) >= 7.0:
            stress_events.append(
                {
                    "date": day_k,
                    "open": round(o, 1),
                    "high": round(h, 1),
                    "low": round(l, 1),
                    "close": round(c, 1),
                    "change_pct": round(ret_pct, 2),
                    "amplitude_pct": round(amp_pct, 2),
                    "funding_rate_pct": round(fr_by_day.get(day_k, 0.0) * 100.0, 4),
                    "direction": "急殺清算" if ret_pct < 0 else "暴力軋空",
                }
            )
    stress_events.sort(key=lambda x: x["amplitude_pct"], reverse=True)

    return {
        "source": "okx_local_authorized_archive",
        "heatmap": {
            "symbol": heatmap_symbol.upper(),
            "rows": heatmap_rows,
            "month_stats": month_stats,
            "profitable_days": profitable_days,
            "total_days": len(daily_closes),
            "profitable_days_pct": profitable_days_pct,
        },
        "compare": {
            "symbols": valid_syms,
            "days": days,
            "points": compare_points,
            "correlation": corr_matrix,
        },
        "stress_events": stress_events[:15],
    }


def mount_pro_analytics(app, *, data_root: Path | None = None):
    root = Path(data_root) if data_root is not None else DEFAULT_DATA_ROOT

    @app.get("/api/pro/catalog")
    def pro_catalog():
        return build_catalog(root)

    @app.get("/api/pro/candles")
    def pro_candles(
        symbol: str = Query("BTC-USDT-SWAP"),
        interval: str = Query("4H"),
        limit: int = Query(320, ge=30, le=1200),
    ):
        return build_candles_payload(root, symbol=symbol, interval=interval, limit=limit)

    @app.get("/api/pro/radar")
    def pro_radar(template: str = Query("all")):
        return build_radar_payload(root, template=template)

    @app.get("/api/pro/smc-analysis")
    def pro_smc_analysis(
        symbol: str = Query("BTC-USDT-SWAP"),
        interval: str = Query("4H"),
    ):
        return build_smc_analysis(root, symbol=symbol, interval=interval)

    @app.post("/api/pro/plan-score")
    def pro_plan_score(req: PlanScoreRequest):
        return evaluate_trade_plan(root, req)

    @app.post("/api/pro/bot-simulate")
    def pro_bot_simulate(req: BotSimulateRequest):
        return simulate_bot(root, req)

    @app.get("/api/pro/leverage-lab")
    def pro_leverage_lab(
        symbol: str = Query("BTC-USDT-SWAP"),
        days: int = Query(365, ge=30, le=1095),
    ):
        return build_leverage_lab(root, symbol=symbol, days=days)

    @app.get("/api/pro/research-suite")
    def pro_research_suite(
        symbols: str = Query("BTC-USDT-SWAP,ETH-USDT-SWAP,SOL-USDT-SWAP"),
        days: int = Query(180, ge=30, le=1095),
        heatmap_symbol: str = Query("BTC-USDT-SWAP"),
    ):
        sym_list = [s.strip() for s in symbols.split(",") if s.strip()]
        return build_research_suite(root, symbols=sym_list, days=days, heatmap_symbol=heatmap_symbol)

    return app
