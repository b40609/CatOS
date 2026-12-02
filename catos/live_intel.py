"""CatOS Pro live public-market & macro intelligence engine (zero credentials, read-only).

All endpoints strictly query public, unauthenticated market/macro APIs authorized by the user
on 2026-12-02:
- OKX public SWAP tickers, candles, funding rates, open interest, and option OI
- Deribit public option book summary (GEX / Max Pain / PCR)
- Hyperliquid public `metaAndAssetCtxs` perpetual market snapshot
- FRED public CSV macro liquidity series (WALCL, WTREGEN, RRPONTSYD, SOFR, IORB, DGS10, DGS30)
- CFTC public CME Bitcoin TFF COT JSON
- Yahoo Finance public chart API for US indices, crypto equities, and 11 sector ETFs vs SPY

Every route enforces bounded timeouts, thread-safe in-memory TTL caching, and graceful
degradation (never writes to ledgers, never touches credentials, never executes orders).
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
from datetime import datetime, timezone
import io
import json
import math
from pathlib import Path
import ssl
import threading
import time
from typing import Any, Callable
import urllib.parse
import urllib.request

from fastapi import Query

from catos.pro_analytics import (
    DEFAULT_DATA_ROOT,
    RESEARCH_PAIRS,
    _atr_series,
    _bollinger,
    _detect_swings,
    _ema_series,
    _rsi_series,
    build_candles_payload,
)

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) CatOS-LiveIntel/1.0"
SSL_CTX = ssl.create_default_context()

CORE_SWAP_SYMBOLS = tuple(s for s in RESEARCH_PAIRS if s.endswith("-SWAP"))

OKX_BAR_MAP = {
    "5m": "5m",
    "15m": "15m",
    "1H": "1H",
    "4H": "4H",
    "1D": "1Dutc",
    "1Dutc": "1Dutc",
}

US_INDICES = (
    ("^GSPC", "標普 500 (S&P 500)"),
    ("^IXIC", "那斯達克綜合 (Nasdaq)"),
    ("^DJI", "道瓊工業 (Dow Jones)"),
    ("^NDX", "那斯達克 100 (NDX)"),
)

CRYPTO_EQUITIES = (
    ("IBIT", "貝萊德比特幣現貨 ETF"),
    ("FBTC", "富達比特幣現貨 ETF"),
    ("MSTR", "Strategy (MicroStrategy)"),
    ("COIN", "Coinbase Global"),
    ("MARA", "MARA Holdings"),
    ("RIOT", "Riot Platforms"),
    ("HOOD", "Robinhood Markets"),
)

SECTOR_ETFS = (
    ("XLK", "科技"),
    ("XLF", "金融"),
    ("XLE", "能源"),
    ("XLV", "醫療保健"),
    ("XLY", "非必需消費"),
    ("XLP", "必需消費"),
    ("XLI", "工業"),
    ("XLU", "公用事業"),
    ("XLB", "原物料"),
    ("XLRE", "房地產"),
    ("XLC", "通訊服務"),
)

FRED_SERIES = ("WALCL", "WTREGEN", "RRPONTSYD", "SOFR", "IORB", "DGS10", "DGS30")

FetcherFn = Callable[[str, str, bytes | None, dict[str, str] | None, float], bytes]


def default_http_fetch(
    url: str,
    method: str = "GET",
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 12.0,
) -> bytes:
    hdrs = {"User-Agent": USER_AGENT}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as resp:
        return resp.read()


class _TTLCache:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._store: dict[str, tuple[float, Any]] = {}

    def get(self, key: str, ttl_sec: float) -> Any | None:
        now = time.monotonic()
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return None
            ts, value = entry
            if now - ts > ttl_sec:
                return None
            return value

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            self._store[key] = (time.monotonic(), value)

    def clear(self) -> None:
        with self._lock:
            self._store.clear()


_CACHE = _TTLCache()


def clear_live_cache() -> None:
    _CACHE.clear()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_float(v: Any, default: float = 0.0) -> float:
    if v is None or v == "" or v == ".":
        return default
    try:
        out = float(v)
        return out if math.isfinite(out) else default
    except (ValueError, TypeError):
        return default


def _norm_cdf(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def _fetch_json(
    fetcher: FetcherFn,
    url: str,
    *,
    method: str = "GET",
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 12.0,
) -> Any:
    raw = fetcher(url, method, body, headers, timeout)
    return json.loads(raw.decode("utf-8", errors="replace"))


# ============================================================================
# 1. OKX Live Public Market (Tickers + OI + Funding Rates)
# ============================================================================

def fetch_okx_live_market(
    *,
    fetcher: FetcherFn = default_http_fetch,
    refresh: bool = False,
) -> dict[str, Any]:
    cache_key = "okx_live_market"
    if not refresh:
        cached = _CACHE.get(cache_key, ttl_sec=30.0)
        if cached is not None:
            return cached

    errors: list[str] = []
    tickers_map: dict[str, dict[str, Any]] = {}
    oi_map: dict[str, dict[str, Any]] = {}
    funding_map: dict[str, dict[str, Any]] = {}

    def _get_tickers() -> None:
        data = _fetch_json(fetcher, "https://www.okx.com/api/v5/market/tickers?instType=SWAP")
        for row in data.get("data", []):
            inst = row.get("instId")
            if inst:
                tickers_map[inst] = row

    def _get_oi() -> None:
        data = _fetch_json(fetcher, "https://www.okx.com/api/v5/public/open-interest?instType=SWAP")
        for row in data.get("data", []):
            inst = row.get("instId")
            if inst:
                oi_map[inst] = row

    def _get_funding(inst_id: str) -> None:
        url = f"https://www.okx.com/api/v5/public/funding-rate?instId={urllib.parse.quote(inst_id)}"
        data = _fetch_json(fetcher, url, timeout=8.0)
        rows = data.get("data", [])
        if rows:
            funding_map[inst_id] = rows[0]

    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = {
            pool.submit(_get_tickers): "okx_tickers",
            pool.submit(_get_oi): "okx_oi",
        }
        for sym in CORE_SWAP_SYMBOLS:
            futs[pool.submit(_get_funding, sym)] = f"okx_funding:{sym}"
        for fut in as_completed(futs):
            label = futs[fut]
            try:
                fut.result()
            except Exception as exc:
                errors.append(f"{label}:{type(exc).__name__}")

    now_ms = int(time.time() * 1000)

    def _build_row(inst_id: str) -> dict[str, Any]:
        t = tickers_map.get(inst_id, {})
        oi = oi_map.get(inst_id, {})
        fr = funding_map.get(inst_id, {})
        last = _safe_float(t.get("last"))
        open24 = _safe_float(t.get("open24h"))
        chg24 = ((last / open24) - 1.0) * 100.0 if open24 > 0 else 0.0
        vol_ccy = _safe_float(t.get("volCcy24h"))
        vol_usd = vol_ccy * last if last > 0 else 0.0
        fr_val = _safe_float(fr.get("fundingRate"), default=0.0) if fr else None
        next_ms = int(_safe_float(fr.get("fundingTime"), default=0.0)) if fr else None
        countdown_sec = max(0, int((next_ms - now_ms) / 1000)) if next_ms else None
        return {
            "symbol": inst_id,
            "base": inst_id.split("-")[0],
            "last": round(last, 6),
            "open_24h": round(open24, 6),
            "high_24h": round(_safe_float(t.get("high24h")), 6),
            "low_24h": round(_safe_float(t.get("low24h")), 6),
            "change_24h_pct": round(chg24, 2),
            "vol_24h_usd": round(vol_usd, 2),
            "oi_usd": round(_safe_float(oi.get("oiUsd")), 2),
            "oi_coin": round(_safe_float(oi.get("oiCcy")), 4),
            "funding_rate_pct": round(fr_val * 100.0, 5) if fr_val is not None else None,
            "funding_apr_pct": round(fr_val * 3.0 * 365.0 * 100.0, 2) if fr_val is not None else None,
            "next_funding_ms": next_ms,
            "countdown_sec": countdown_sec,
            "ts_ms": int(_safe_float(t.get("ts"), default=float(now_ms))),
        }

    core_rows = [_build_row(sym) for sym in CORE_SWAP_SYMBOLS if sym in tickers_map]

    # Top USDT-SWAP contracts by 24h USD volume
    usdt_swaps = [inst for inst in tickers_map if inst.endswith("-USDT-SWAP")]
    all_built = [_build_row(inst) for inst in usdt_swaps]
    all_built.sort(key=lambda r: r["vol_24h_usd"], reverse=True)

    status = "ok" if core_rows and not errors else ("partial" if core_rows else "degraded")
    payload = {
        "status": status,
        "source": "okx_public_live",
        "fetched_at": _now_iso(),
        "total_usdt_swaps": len(usdt_swaps),
        "core_rows": core_rows,
        "top_volume_rows": all_built[:20],
        "errors": errors,
    }
    if core_rows:
        _CACHE.set(cache_key, payload)
    return payload


# ============================================================================
# 2. OKX Live Candles (with honest local archive fallback)
# ============================================================================

def fetch_okx_live_candles(
    symbol: str,
    interval: str = "4H",
    limit: int = 300,
    *,
    data_root: Path = DEFAULT_DATA_ROOT,
    fetcher: FetcherFn = default_http_fetch,
    refresh: bool = False,
) -> dict[str, Any]:
    sym = symbol.upper().strip()
    iv_norm = interval.strip()
    okx_bar = OKX_BAR_MAP.get(iv_norm, "4H")
    lim = max(60, min(int(limit), 300))

    cache_key = f"okx_live_candles:{sym}:{okx_bar}:{lim}"
    if not refresh:
        cached = _CACHE.get(cache_key, ttl_sec=25.0)
        if cached is not None:
            return cached

    try:
        url = (
            "https://www.okx.com/api/v5/market/candles?"
            + urllib.parse.urlencode({"instId": sym, "bar": okx_bar, "limit": str(lim)})
        )
        data = _fetch_json(fetcher, url, timeout=10.0)
        raw_rows = data.get("data", [])
        if data.get("code") != "0" or not raw_rows:
            raise RuntimeError(f"okx_empty:{data.get('code')}")

        candles: list[dict[str, float]] = []
        for row in raw_rows:
            candles.append(
                {
                    "t": int(float(row[0])),
                    "o": float(row[1]),
                    "h": float(row[2]),
                    "l": float(row[3]),
                    "c": float(row[4]),
                    "v": float(row[5]) if len(row) > 5 else 0.0,
                }
            )
        candles.sort(key=lambda b: b["t"])

        closes = [b["c"] for b in candles]
        e20 = _ema_series(closes, 20)
        e50 = _ema_series(closes, 50)
        e200 = _ema_series(closes, 200)
        rsi = _rsi_series(closes, 14)
        atr = _atr_series(candles, 14)
        bb_up, bb_mid, bb_lo, _ = _bollinger(closes, 20, 2.0)

        bars_out = []
        for i, bar in enumerate(candles):
            bars_out.append(
                {
                    "t": int(bar["t"]),
                    "o": bar["o"],
                    "h": bar["h"],
                    "l": bar["l"],
                    "c": bar["c"],
                    "ema20": round(e20[i], 6) if e20[i] is not None else None,
                    "ema50": round(e50[i], 6) if e50[i] is not None else None,
                    "ema200": round(e200[i], 6) if e200[i] is not None else None,
                    "rsi14": round(rsi[i], 2) if rsi[i] is not None else None,
                    "atr14": round(atr[i], 6) if atr[i] is not None else None,
                    "bb_upper": round(bb_up[i], 6) if bb_up[i] is not None else None,
                    "bb_mid": round(bb_mid[i], 6) if bb_mid[i] is not None else None,
                    "bb_lower": round(bb_lo[i], 6) if bb_lo[i] is not None else None,
                }
            )

        swings = _detect_swings(candles, 3, 3)[-16:]
        recent_24h_bars = {"5m": 288, "15m": 96, "1H": 24, "4H": 6, "1Dutc": 2}.get(okx_bar, 6)
        win24 = candles[-recent_24h_bars:] if len(candles) >= 2 else candles
        hi24 = max(b["h"] for b in win24)
        lo24 = min(b["l"] for b in win24)
        last_c = candles[-1]["c"]
        prev_c = win24[0]["o"]
        chg24 = ((last_c / prev_c) - 1.0) * 100.0 if prev_c > 0 else 0.0

        highs = sorted({round(s["price"], 4) for s in swings if s["kind"] == "high" and s["price"] > last_c})[:3]
        lows = sorted({round(s["price"], 4) for s in swings if s["kind"] == "low" and s["price"] < last_c}, reverse=True)[:3]

        # Enrich with cached live funding + OI when available
        live_oi_usd = None
        live_vol_usd = None
        live_fr_pct = 0.0
        live_fr_apr = 0.0
        next_funding_ms = None
        countdown_sec = None

        if sym.endswith("-SWAP"):
            try:
                market = fetch_okx_live_market(fetcher=fetcher, refresh=False)
                match = next((r for r in market.get("core_rows", []) if r["symbol"] == sym), None)
                if match is None:
                    match = next((r for r in market.get("top_volume_rows", []) if r["symbol"] == sym), None)
                if match:
                    live_oi_usd = match.get("oi_usd")
                    live_vol_usd = match.get("vol_24h_usd")
                    if match.get("funding_rate_pct") is not None:
                        live_fr_pct = match["funding_rate_pct"]
                        live_fr_apr = match["funding_apr_pct"]
                        next_funding_ms = match.get("next_funding_ms")
                        countdown_sec = match.get("countdown_sec")
                    if match.get("high_24h"):
                        hi24 = match["high_24h"]
                    if match.get("low_24h"):
                        lo24 = match["low_24h"]
                    if match.get("change_24h_pct") is not None:
                        chg24 = match["change_24h_pct"]
            except Exception:
                pass

        last_atr = atr[-1]
        atr_pct = round((last_atr / last_c) * 100.0, 2) if (last_atr is not None and last_c > 0) else None
        payload = {
            "status": "ok",
            "mode": "okx_public_live",
            "symbol": sym,
            "interval": "1D" if okx_bar == "1Dutc" else okx_bar,
            "source": "okx_public_live",
            "fetched_at": _now_iso(),
            "summary": {
                "price": round(last_c, 6),
                "change_24h_pct": round(chg24, 2),
                "high_24h": round(hi24, 6),
                "low_24h": round(lo24, 6),
                "funding_rate_pct": round(live_fr_pct, 5),
                "funding_apr_pct": round(live_fr_apr, 2),
                "next_funding_ms": next_funding_ms,
                "countdown_sec": countdown_sec,
                "oi_usd": live_oi_usd,
                "vol_24h_usd": live_vol_usd,
                "rsi14": round(rsi[-1], 2) if rsi[-1] is not None else None,
                "atr_pct": atr_pct,
                "as_of_ms": int(candles[-1]["t"]),
            },
            "key_levels": {"resistances": highs, "supports": lows},
            "swings": swings,
            "bars": bars_out,
            "funding": [],
        }
        _CACHE.set(cache_key, payload)
        return payload
    except Exception as exc:
        # Honest fallback to local archive (only for intervals present locally)
        fallback_iv = "4H" if iv_norm in ("1D", "1Dutc") else iv_norm
        try:
            fb = build_candles_payload(data_root, sym, fallback_iv, lim)
            fb["status"] = "degraded"
            fb["mode"] = "local_archive_fallback"
            fb["fetched_at"] = _now_iso()
            fb["live_error"] = f"{type(exc).__name__}: {exc}"
            return fb
        except Exception:
            return {
                "status": "degraded",
                "mode": "unavailable",
                "symbol": sym,
                "interval": iv_norm,
                "source": "unavailable",
                "fetched_at": _now_iso(),
                "live_error": f"{type(exc).__name__}: {exc}",
                "bars": [],
                "swings": [],
                "funding": [],
                "key_levels": {"resistances": [], "supports": []},
                "summary": {
                    "price": 0.0,
                    "change_24h_pct": 0.0,
                    "high_24h": 0.0,
                    "low_24h": 0.0,
                    "funding_rate_pct": 0.0,
                    "funding_apr_pct": 0.0,
                    "rsi14": None,
                    "atr_pct": None,
                    "as_of_ms": 0,
                },
            }


# ============================================================================
# 3. Crypto Options GEX & Max Pain (Deribit primary + OKX OI reference)
# ============================================================================

def _parse_deribit_expiry(code: str) -> datetime | None:
    try:
        dt = datetime.strptime(code.upper(), "%d%b%y")
        return dt.replace(hour=8, minute=0, second=0, tzinfo=timezone.utc)
    except ValueError:
        return None


def _bs_gamma(forward: float, strike: float, t_years: float, iv: float) -> float:
    if forward <= 0 or strike <= 0 or iv <= 0.01 or t_years <= 0:
        return 0.0
    t_eff = max(t_years, 1.0 / 365.0)
    sqrt_t = math.sqrt(t_eff)
    vol_sqrt_t = iv * sqrt_t
    if vol_sqrt_t <= 1e-9:
        return 0.0
    d1 = (math.log(forward / strike) + 0.5 * iv * iv * t_eff) / vol_sqrt_t
    pdf = math.exp(-0.5 * d1 * d1) / math.sqrt(2.0 * math.pi)
    return pdf / (forward * vol_sqrt_t)


def compute_options_gex_payload(
    currency: str,
    deribit_rows: list[dict[str, Any]],
    *,
    okx_oi_coin: float | None = None,
    now_utc: datetime | None = None,
    errors: list[str] | None = None,
) -> dict[str, Any]:
    cur = currency.upper().strip()
    now = now_utc or datetime.now(timezone.utc)

    parsed: list[dict[str, Any]] = []
    spot_candidates: list[float] = []
    for row in deribit_rows:
        name = str(row.get("instrument_name") or "")
        parts = name.split("-")
        if len(parts) != 4:
            continue
        _, exp_code, strike_str, opt_type = parts
        if opt_type not in ("C", "P"):
            continue
        exp_dt = _parse_deribit_expiry(exp_code)
        if exp_dt is None:
            continue
        strike = _safe_float(strike_str)
        oi = _safe_float(row.get("open_interest"))
        mark_iv = _safe_float(row.get("mark_iv"))
        fwd = _safe_float(row.get("underlying_price"))
        vol_usd = _safe_float(row.get("volume_usd"))
        est_spot = _safe_float(row.get("estimated_delivery_price"))
        if est_spot > 0:
            spot_candidates.append(est_spot)
        elif fwd > 0:
            spot_candidates.append(fwd)
        parsed.append(
            {
                "name": name,
                "expiry": exp_code,
                "expiry_dt": exp_dt,
                "expiry_iso": exp_dt.strftime("%Y-%m-%d"),
                "dte": max(0.0, (exp_dt - now).total_seconds() / 86400.0),
                "strike": strike,
                "type": opt_type,
                "oi": oi,
                "iv": mark_iv,
                "fwd": fwd if fwd > 0 else est_spot,
                "vol_usd": vol_usd,
            }
        )

    if not parsed:
        return {
            "status": "degraded",
            "currency": cur,
            "source": "deribit_public_options",
            "fetched_at": _now_iso(),
            "errors": errors or ["no_option_contracts"],
            "spot_price": 0.0,
            "summary": {},
            "expiries": [],
            "gex_by_strike": [],
        }

    spot = sorted(spot_candidates)[len(spot_candidates) // 2] if spot_candidates else parsed[0]["fwd"]
    total_call_oi = sum(r["oi"] for r in parsed if r["type"] == "C")
    total_put_oi = sum(r["oi"] for r in parsed if r["type"] == "P")
    total_vol_usd = sum(r["vol_usd"] for r in parsed)
    pcr = (total_put_oi / total_call_oi) if total_call_oi > 0 else 0.0

    # Estimate ATM IV from contracts within +-5% of spot in nearest expiries
    atm_ivs = [
        r["iv"]
        for r in parsed
        if r["iv"] > 0 and r["oi"] > 0 and spot > 0 and abs(r["strike"] - spot) / spot <= 0.05 and r["dte"] <= 45
    ]
    atm_iv = round(sum(atm_ivs) / len(atm_ivs), 2) if atm_ivs else None

    # Group by expiry (upcoming only)
    by_exp: dict[str, list[dict[str, Any]]] = {}
    for r in parsed:
        if r["dte"] >= 0:
            by_exp.setdefault(r["expiry"], []).append(r)

    sorted_exps = sorted(by_exp.items(), key=lambda kv: kv[1][0]["expiry_dt"])
    nearest_4_codes = [code for code, _ in sorted_exps[:4]]

    expiries_summary: list[dict[str, Any]] = []
    for code, rows in sorted_exps[:6]:
        c_oi = sum(r["oi"] for r in rows if r["type"] == "C")
        p_oi = sum(r["oi"] for r in rows if r["type"] == "P")
        strikes_set = sorted({r["strike"] for r in rows if r["oi"] > 0})
        max_pain_strike = spot
        if strikes_set:
            call_by_k: dict[float, float] = {}
            put_by_k: dict[float, float] = {}
            for r in rows:
                if r["type"] == "C":
                    call_by_k[r["strike"]] = call_by_k.get(r["strike"], 0.0) + r["oi"]
                else:
                    put_by_k[r["strike"]] = put_by_k.get(r["strike"], 0.0) + r["oi"]
            best_payout = float("inf")
            for k_test in strikes_set:
                payout = 0.0
                for k, oi_k in call_by_k.items():
                    if k_test > k:
                        payout += (k_test - k) * oi_k
                for k, oi_k in put_by_k.items():
                    if k_test < k:
                        payout += (k - k_test) * oi_k
                if payout < best_payout:
                    best_payout = payout
                    max_pain_strike = k_test

        dist_pct = ((max_pain_strike / spot) - 1.0) * 100.0 if spot > 0 else 0.0
        expiries_summary.append(
            {
                "expiry": code,
                "expiry_date": rows[0]["expiry_iso"],
                "dte": round(rows[0]["dte"], 1),
                "call_oi": round(c_oi, 2),
                "put_oi": round(p_oi, 2),
                "total_oi_usd": round((c_oi + p_oi) * spot, 0),
                "pcr": round(p_oi / c_oi, 3) if c_oi > 0 else 0.0,
                "max_pain": round(max_pain_strike, 2),
                "max_pain_dist_pct": round(dist_pct, 2),
                "in_gex_window": code in nearest_4_codes,
            }
        )

    # Sentrix GEX convention: nearest 4 expiries, strikes within +-30% of spot
    lo_k = spot * 0.70
    hi_k = spot * 1.30
    strike_agg: dict[float, dict[str, float]] = {}
    for code in nearest_4_codes:
        for r in by_exp.get(code, []):
            k = r["strike"]
            if k < lo_k or k > hi_k or r["oi"] <= 0:
                continue
            t_years = max(r["dte"] / 365.0, 1.0 / 365.0)
            iv = r["iv"] / 100.0
            fwd = r["fwd"] if r["fwd"] > 0 else spot
            gamma = _bs_gamma(fwd, k, t_years, iv)
            gex_usd = gamma * r["oi"] * (spot * spot) * 0.01
            bucket = strike_agg.setdefault(
                k,
                {"strike": k, "call_gex": 0.0, "put_gex": 0.0, "call_oi": 0.0, "put_oi": 0.0},
            )
            if r["type"] == "C":
                bucket["call_gex"] += gex_usd
                bucket["call_oi"] += r["oi"]
            else:
                bucket["put_gex"] -= gex_usd
                bucket["put_oi"] += r["oi"]

    gex_rows = []
    for k in sorted(strike_agg.keys()):
        b = strike_agg[k]
        net = b["call_gex"] + b["put_gex"]
        gex_rows.append(
            {
                "strike": round(k, 2),
                "call_gex_m": round(b["call_gex"] / 1e6, 3),
                "put_gex_m": round(b["put_gex"] / 1e6, 3),
                "net_gex_m": round(net / 1e6, 3),
                "call_oi": round(b["call_oi"], 2),
                "put_oi": round(b["put_oi"], 2),
            }
        )

    # Keep top 28 most active strikes around spot for clean charting if too many
    if len(gex_rows) > 32:
        top_set = {
            r["strike"]
            for r in sorted(gex_rows, key=lambda x: abs(x["call_gex_m"]) + abs(x["put_gex_m"]), reverse=True)[:32]
        }
        gex_rows = [r for r in gex_rows if r["strike"] in top_set]

    net_gex_usd = sum((b["call_gex"] + b["put_gex"]) for b in strike_agg.values())
    call_wall = max(strike_agg.values(), key=lambda b: b["call_gex"])["strike"] if strike_agg else None
    put_wall = min(strike_agg.values(), key=lambda b: b["put_gex"])["strike"] if strike_agg else None

    # Estimate zero-gamma flip level via cumulative net GEX sign change near spot
    gamma_flip = None
    ordered_buckets = [strike_agg[k] for k in sorted(strike_agg.keys())]
    cum = 0.0
    prev_k = None
    prev_cum = None
    for b in ordered_buckets:
        cum += b["call_gex"] + b["put_gex"]
        if prev_cum is not None and ((prev_cum < 0 <= cum) or (prev_cum > 0 >= cum)):
            gamma_flip = round((prev_k + b["strike"]) / 2.0, 2)
        prev_k = b["strike"]
        prev_cum = cum

    regime = "positive_gamma" if net_gex_usd >= 0 else "negative_gamma"
    regime_zh = (
        "正 Gamma（造市商低買高賣，價格偏向釘住關鍵履約價、抑波震盪）"
        if net_gex_usd >= 0
        else "負 Gamma（造市商追漲殺跌對沖，跌破或突破容易放大單邊波動）"
    )
    nearest_mp = expiries_summary[0]["max_pain"] if expiries_summary else None

    return {
        "status": "ok" if not errors else "partial",
        "currency": cur,
        "source": "deribit_public_options",
        "fetched_at": _now_iso(),
        "spot_price": round(spot, 2),
        "summary": {
            "contracts_count": len(parsed),
            "total_call_oi": round(total_call_oi, 2),
            "total_put_oi": round(total_put_oi, 2),
            "total_oi_usd": round((total_call_oi + total_put_oi) * spot, 0),
            "pcr": round(pcr, 3),
            "atm_iv_pct": atm_iv,
            "volume_24h_usd": round(total_vol_usd, 0),
            "net_gex_m": round(net_gex_usd / 1e6, 3),
            "regime": regime,
            "regime_zh": regime_zh,
            "call_wall": round(call_wall, 2) if call_wall is not None else None,
            "put_wall": round(put_wall, 2) if put_wall is not None else None,
            "gamma_flip": gamma_flip,
            "nearest_expiry": expiries_summary[0]["expiry"] if expiries_summary else None,
            "nearest_max_pain": nearest_mp,
            "okx_reference_oi_coin": round(okx_oi_coin, 2) if okx_oi_coin is not None else None,
            "gex_window_expiries": nearest_4_codes,
        },
        "expiries": expiries_summary,
        "gex_by_strike": gex_rows,
        "methodology": "Deribit 公開期權簿（08:00 UTC 到期）× Black-Scholes Gamma；取最近 4 個到期日、現價上下 30% 履約價，假設造市商持有 Call 多頭(+) 與 Put 空頭(-)，GEX = Gamma × OI × Spot² × 1%。",
        "errors": errors or [],
    }


def fetch_options_live(
    currency: str = "BTC",
    *,
    fetcher: FetcherFn = default_http_fetch,
    refresh: bool = False,
) -> dict[str, Any]:
    cur = currency.upper().strip()
    if cur not in ("BTC", "ETH"):
        cur = "BTC"
    cache_key = f"options_live:{cur}"
    if not refresh:
        cached = _CACHE.get(cache_key, ttl_sec=90.0)
        if cached is not None:
            return cached

    errors: list[str] = []
    deribit_rows: list[dict[str, Any]] = []
    okx_oi_coin: float | None = None

    def _get_deribit() -> None:
        url = f"https://www.deribit.com/api/v2/public/get_book_summary_by_currency?currency={cur}&kind=option"
        data = _fetch_json(fetcher, url, timeout=14.0)
        deribit_rows.extend(data.get("result", []))

    def _get_okx_opt() -> None:
        nonlocal okx_oi_coin
        url = f"https://www.okx.com/api/v5/public/open-interest?instType=OPTION&uly={cur}-USD"
        data = _fetch_json(fetcher, url, timeout=10.0)
        rows = data.get("data", [])
        okx_oi_coin = sum(_safe_float(r.get("oiCcy")) for r in rows)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = {pool.submit(_get_deribit): "deribit_options", pool.submit(_get_okx_opt): "okx_option_oi"}
        for fut in as_completed(futs):
            label = futs[fut]
            try:
                fut.result()
            except Exception as exc:
                errors.append(f"{label}:{type(exc).__name__}")

    payload = compute_options_gex_payload(cur, deribit_rows, okx_oi_coin=okx_oi_coin, errors=errors)
    if payload["status"] != "degraded":
        _CACHE.set(cache_key, payload)
    return payload


# ============================================================================
# 4. Hyperliquid On-Chain Perpetuals + OKX vs Hyperliquid Funding Arbitrage
# ============================================================================

def compute_hyperliquid_payload(
    hl_raw: Any,
    okx_market: dict[str, Any] | None = None,
    *,
    errors: list[str] | None = None,
) -> dict[str, Any]:
    if not isinstance(hl_raw, list) or len(hl_raw) < 2:
        return {
            "status": "degraded",
            "source": "hyperliquid_public_info",
            "fetched_at": _now_iso(),
            "summary": {},
            "top_markets": [],
            "cross_exchange_arb": [],
            "errors": errors or ["invalid_hyperliquid_payload"],
        }

    universe = hl_raw[0].get("universe", [])
    ctxs = hl_raw[1]
    n = min(len(universe), len(ctxs))

    markets: list[dict[str, Any]] = []
    by_base: dict[str, dict[str, Any]] = {}
    total_oi_usd = 0.0
    total_vol_usd = 0.0
    pos_funding_cnt = 0
    neg_funding_cnt = 0

    for i in range(n):
        meta = universe[i]
        ctx = ctxs[i]
        coin = str(meta.get("name") or "")
        if not coin:
            continue
        mark_px = _safe_float(ctx.get("markPx"))
        oracle_px = _safe_float(ctx.get("oraclePx"), default=mark_px)
        prev_px = _safe_float(ctx.get("prevDayPx"))
        oi_coin = _safe_float(ctx.get("openInterest"))
        oi_usd = oi_coin * (oracle_px if oracle_px > 0 else mark_px)
        vol_usd = _safe_float(ctx.get("dayNtlVlm"))
        funding_1h = _safe_float(ctx.get("funding"))
        funding_apr = funding_1h * 24.0 * 365.0 * 100.0
        premium = _safe_float(ctx.get("premium")) * 100.0
        chg_24h = ((mark_px / prev_px) - 1.0) * 100.0 if prev_px > 0 else 0.0

        total_oi_usd += oi_usd
        total_vol_usd += vol_usd
        if funding_1h > 0:
            pos_funding_cnt += 1
        elif funding_1h < 0:
            neg_funding_cnt += 1

        row = {
            "coin": coin,
            "mark_px": round(mark_px, 6),
            "oracle_px": round(oracle_px, 6),
            "change_24h_pct": round(chg_24h, 2),
            "oi_coin": round(oi_coin, 4),
            "oi_usd": round(oi_usd, 2),
            "vol_24h_usd": round(vol_usd, 2),
            "funding_1h_pct": round(funding_1h * 100.0, 5),
            "funding_apr_pct": round(funding_apr, 2),
            "premium_pct": round(premium, 4),
            "max_leverage": int(meta.get("maxLeverage") or 0),
        }
        markets.append(row)
        by_base[coin.upper()] = row

    markets.sort(key=lambda r: r["oi_usd"], reverse=True)
    avg_apr = (
        sum(r["funding_apr_pct"] for r in markets[:30]) / min(30, len(markets))
        if markets
        else 0.0
    )

    # Cross-exchange funding arbitrage: OKX core 10 swaps vs Hyperliquid perps
    arb_rows: list[dict[str, Any]] = []
    if okx_market:
        for okx_r in okx_market.get("core_rows", []):
            base = okx_r["base"].upper()
            hl_r = by_base.get(base)
            if not hl_r or okx_r.get("funding_apr_pct") is None:
                continue
            okx_apr = float(okx_r["funding_apr_pct"])
            hl_apr = float(hl_r["funding_apr_pct"])
            spread = okx_apr - hl_apr
            if spread >= 0:
                direction = "做空 OKX / 做多 Hyperliquid"
                net_apr = spread
            else:
                direction = "做空 Hyperliquid / 做多 OKX"
                net_apr = -spread
            arb_rows.append(
                {
                    "base": base,
                    "okx_symbol": okx_r["symbol"],
                    "okx_price": okx_r["last"],
                    "hl_price": hl_r["mark_px"],
                    "price_basis_bps": round(((hl_r["mark_px"] / okx_r["last"]) - 1.0) * 10000.0, 1)
                    if okx_r["last"] > 0
                    else 0.0,
                    "okx_apr_pct": round(okx_apr, 2),
                    "hl_apr_pct": round(hl_apr, 2),
                    "spread_apr_pct": round(net_apr, 2),
                    "direction": direction,
                    "okx_oi_usd": okx_r["oi_usd"],
                    "hl_oi_usd": hl_r["oi_usd"],
                    "hl_vol_24h_usd": hl_r["vol_24h_usd"],
                }
            )
    arb_rows.sort(key=lambda r: r["spread_apr_pct"], reverse=True)

    return {
        "status": "ok" if not errors else "partial",
        "source": "hyperliquid_public_info",
        "fetched_at": _now_iso(),
        "summary": {
            "listed_perps": len(markets),
            "total_oi_usd": round(total_oi_usd, 0),
            "total_oi_double_sided_usd": round(total_oi_usd * 2.0, 0),
            "total_vol_24h_usd": round(total_vol_usd, 0),
            "top30_avg_apr_pct": round(avg_apr, 2),
            "positive_funding_count": pos_funding_cnt,
            "negative_funding_count": neg_funding_cnt,
            "oi_note": "Hyperliquid openInterest 為單邊基礎幣口徑（此處已乘上預言機價格換算單邊名義 USD；部分外部儀表板以多空雙邊合計會顯示 2 倍值）。",
        },
        "top_markets": markets[:20],
        "cross_exchange_arb": arb_rows,
        "errors": errors or [],
    }


def fetch_hyperliquid_live(
    *,
    fetcher: FetcherFn = default_http_fetch,
    refresh: bool = False,
) -> dict[str, Any]:
    cache_key = "hyperliquid_live"
    if not refresh:
        cached = _CACHE.get(cache_key, ttl_sec=45.0)
        if cached is not None:
            return cached

    errors: list[str] = []
    hl_raw: Any = None
    okx_market: dict[str, Any] | None = None

    def _get_hl() -> None:
        nonlocal hl_raw
        body = json.dumps({"type": "metaAndAssetCtxs"}).encode("utf-8")
        hl_raw = _fetch_json(
            fetcher,
            "https://api.hyperliquid.xyz/info",
            method="POST",
            body=body,
            headers={"Content-Type": "application/json"},
            timeout=12.0,
        )

    def _get_okx() -> None:
        nonlocal okx_market
        okx_market = fetch_okx_live_market(fetcher=fetcher, refresh=False)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = {pool.submit(_get_hl): "hyperliquid_info", pool.submit(_get_okx): "okx_market"}
        for fut in as_completed(futs):
            label = futs[fut]
            try:
                fut.result()
            except Exception as exc:
                errors.append(f"{label}:{type(exc).__name__}")

    payload = compute_hyperliquid_payload(hl_raw, okx_market, errors=errors)
    if payload["status"] != "degraded":
        _CACHE.set(cache_key, payload)
    return payload


# ============================================================================
# 5. Global Macro Liquidity (FRED CSV) + CFTC CME Bitcoin COT
# ============================================================================

def _parse_fred_csv(raw: bytes) -> list[tuple[str, float]]:
    text = raw.decode("utf-8", errors="replace")
    reader = csv.reader(io.StringIO(text))
    next(reader, None)  # header
    rows: list[tuple[str, float]] = []
    for r in reader:
        if len(r) < 2:
            continue
        date_s = r[0].strip()
        val_s = r[1].strip()
        if not val_s or val_s == ".":
            continue
        try:
            v = float(val_s)
            if math.isfinite(v):
                rows.append((date_s, v))
        except ValueError:
            continue
    return rows


def _latest_on_or_before(series: list[tuple[str, float]], target_date: str) -> float | None:
    lo, hi = 0, len(series) - 1
    ans = None
    while lo <= hi:
        mid = (lo + hi) // 2
        if series[mid][0] <= target_date:
            ans = series[mid][1]
            lo = mid + 1
        else:
            hi = mid - 1
    return ans


def _zscore_to_100(val: float, history: list[float], *, invert: bool = False) -> float:
    if len(history) < 5:
        return 50.0
    mean = sum(history) / len(history)
    var = sum((x - mean) ** 2 for x in history) / len(history)
    sd = math.sqrt(var)
    if sd <= 1e-9:
        return 50.0
    z = (val - mean) / sd
    if invert:
        z = -z
    return round(_norm_cdf(z) * 100.0, 1)


def compute_macro_payload(
    fred_series: dict[str, list[tuple[str, float]]],
    cot_rows: list[dict[str, Any]],
    *,
    errors: list[str] | None = None,
) -> dict[str, Any]:
    walcl = fred_series.get("WALCL", [])
    tga = fred_series.get("WTREGEN", [])
    rrp = fred_series.get("RRPONTSYD", [])
    sofr = fred_series.get("SOFR", [])
    iorb = fred_series.get("IORB", [])
    dgs10 = fred_series.get("DGS10", [])
    dgs30 = fred_series.get("DGS30", [])

    # Align weekly Fed Net Liquidity on WALCL dates (last 104 weeks ~ 2 years)
    # Verified FRED units: WALCL=Millions, WTREGEN=Millions, RRPONTSYD=Billions
    # Convert everything to Billions USD ($B)
    net_liq_series: list[dict[str, Any]] = []
    for date_s, walcl_m in walcl[-104:]:
        tga_m = _latest_on_or_before(tga, date_s)
        rrp_b = _latest_on_or_before(rrp, date_s)
        if tga_m is None or rrp_b is None:
            continue
        walcl_b = walcl_m / 1000.0
        tga_b = tga_m / 1000.0
        net_b = walcl_b - tga_b - rrp_b
        net_liq_series.append(
            {
                "date": date_s,
                "walcl_b": round(walcl_b, 2),
                "tga_b": round(tga_b, 2),
                "rrp_b": round(rrp_b, 2),
                "net_liquidity_b": round(net_b, 2),
            }
        )

    latest_nl = net_liq_series[-1] if net_liq_series else None
    chg_1w = (
        round(net_liq_series[-1]["net_liquidity_b"] - net_liq_series[-2]["net_liquidity_b"], 2)
        if len(net_liq_series) >= 2
        else None
    )
    chg_4w = (
        round(net_liq_series[-1]["net_liquidity_b"] - net_liq_series[-5]["net_liquidity_b"], 2)
        if len(net_liq_series) >= 5
        else None
    )
    chg_13w = (
        round(net_liq_series[-1]["net_liquidity_b"] - net_liq_series[-14]["net_liquidity_b"], 2)
        if len(net_liq_series) >= 14
        else None
    )

    latest_sofr = sofr[-1] if sofr else None
    latest_iorb = iorb[-1] if iorb else None
    sofr_iorb_bps = (
        round((latest_sofr[1] - latest_iorb[1]) * 100.0, 1)
        if (latest_sofr and latest_iorb)
        else None
    )

    latest_10y = dgs10[-1] if dgs10 else None
    latest_30y = dgs30[-1] if dgs30 else None
    curve_30_10_bps = (
        round((latest_30y[1] - latest_10y[1]) * 100.0, 1)
        if (latest_10y and latest_30y)
        else None
    )

    # Sentrix-style 0-100 liquidity regime score via standardized Phi(z)
    factors: list[dict[str, Any]] = []
    if len(net_liq_series) >= 20:
        nl_13w_hist = [
            net_liq_series[i]["net_liquidity_b"] - net_liq_series[i - 13]["net_liquidity_b"]
            for i in range(13, len(net_liq_series))
        ]
        s_nl = _zscore_to_100(nl_13w_hist[-1], nl_13w_hist, invert=False)
        factors.append(
            {
                "id": "net_liquidity_13w",
                "name": "Fed 淨流動性 13 週動能",
                "weight": 0.35,
                "score": s_nl,
                "value": f"{chg_13w:+.1f}B" if chg_13w is not None else "—",
                "note": "淨流動性擴張有利風險資產與加密貨幣估價",
            }
        )
        tga_4w_hist = [
            net_liq_series[i]["tga_b"] - net_liq_series[i - 4]["tga_b"]
            for i in range(4, len(net_liq_series))
        ]
        s_tga = _zscore_to_100(tga_4w_hist[-1], tga_4w_hist, invert=True)
        factors.append(
            {
                "id": "tga_drain",
                "name": "財政部 TGA 4 週變化（反向）",
                "weight": 0.20,
                "score": s_tga,
                "value": f"{tga_4w_hist[-1]:+.1f}B",
                "note": "TGA 下降代表財政部釋出美元至市場",
            }
        )

    if sofr and iorb and sofr_iorb_bps is not None:
        spread_hist: list[float] = []
        for d_s, v_sofr in sofr[-250:]:
            v_iorb = _latest_on_or_before(iorb, d_s)
            if v_iorb is not None:
                spread_hist.append((v_sofr - v_iorb) * 100.0)
        s_sofr = _zscore_to_100(sofr_iorb_bps, spread_hist, invert=True)
        factors.append(
            {
                "id": "sofr_iorb",
                "name": "銀行間短期借錢利差 (SOFR − IORB)",
                "weight": 0.25,
                "score": s_sofr,
                "value": f"{sofr_iorb_bps:+.1f} bps",
                "note": "利差越小或為負表示美元短期準備金充裕",
            }
        )

    if len(dgs10) >= 80:
        tail_10y = dgs10[-260:]
        y10_60d_hist = [tail_10y[i][1] - tail_10y[i - 60][1] for i in range(60, len(tail_10y))]
        cur_y10_chg = tail_10y[-1][1] - tail_10y[-61][1]
        s_y10 = _zscore_to_100(cur_y10_chg, y10_60d_hist, invert=True)
        factors.append(
            {
                "id": "dgs10_60d",
                "name": "10 年期美債殖利率 60 日動能（反向）",
                "weight": 0.20,
                "score": s_y10,
                "value": f"{latest_10y[1]:.2f}% ({cur_y10_chg * 100:+.0f} bps)",
                "note": "長債殖利率下行通常緩解高波動資產折現壓力",
            }
        )

    total_w = sum(f["weight"] for f in factors)
    regime_score = (
        round(sum(f["score"] * f["weight"] for f in factors) / total_w, 1)
        if total_w > 0
        else 50.0
    )
    if regime_score >= 65:
        regime_label = "寬鬆順風"
    elif regime_score >= 40:
        regime_label = "中性平衡"
    else:
        regime_label = "收緊逆風"

    # CFTC CME Bitcoin COT (each contract = 5 BTC)
    cot_clean: list[dict[str, Any]] = []
    for r in cot_rows:
        dt_s = str(r.get("report_date_as_yyyy_mm_dd") or "")[:10]
        if not dt_s:
            continue
        oi = int(_safe_float(r.get("open_interest_all")))
        am_l = int(_safe_float(r.get("asset_mgr_positions_long")))
        am_s = int(_safe_float(r.get("asset_mgr_positions_short")))
        lev_l = int(_safe_float(r.get("lev_money_positions_long")))
        lev_s = int(_safe_float(r.get("lev_money_positions_short")))
        cot_clean.append(
            {
                "date": dt_s,
                "open_interest": oi,
                "open_interest_btc": oi * 5,
                "asset_mgr_long": am_l,
                "asset_mgr_short": am_s,
                "asset_mgr_net": am_l - am_s,
                "lev_money_long": lev_l,
                "lev_money_short": lev_s,
                "lev_money_net": lev_l - lev_s,
            }
        )
    cot_clean.sort(key=lambda x: x["date"])

    cot_summary = None
    if cot_clean:
        cur_c = cot_clean[-1]
        prev_c = cot_clean[-2] if len(cot_clean) >= 2 else None
        am_nets = [x["asset_mgr_net"] for x in cot_clean]
        lev_nets = [x["lev_money_net"] for x in cot_clean]
        am_pct = round(sum(1 for v in am_nets if v <= cur_c["asset_mgr_net"]) / len(am_nets) * 100.0, 1)
        lev_pct = round(sum(1 for v in lev_nets if v <= cur_c["lev_money_net"]) / len(lev_nets) * 100.0, 1)
        cot_summary = {
            "report_date": cur_c["date"],
            "contract_size_btc": 5,
            "open_interest": cur_c["open_interest"],
            "open_interest_btc": cur_c["open_interest_btc"],
            "asset_mgr_net": cur_c["asset_mgr_net"],
            "asset_mgr_wow": cur_c["asset_mgr_net"] - prev_c["asset_mgr_net"] if prev_c else 0,
            "asset_mgr_percentile": am_pct,
            "lev_money_net": cur_c["lev_money_net"],
            "lev_money_wow": cur_c["lev_money_net"] - prev_c["lev_money_net"] if prev_c else 0,
            "lev_money_percentile": lev_pct,
            "history_weeks": len(cot_clean),
        }

    has_any = bool(net_liq_series or cot_clean or latest_10y)
    status = "ok" if (net_liq_series and cot_clean and not errors) else ("partial" if has_any else "degraded")

    return {
        "status": status,
        "source": "fred_and_cftc_public",
        "fetched_at": _now_iso(),
        "regime": {
            "score": regime_score,
            "label": regime_label,
            "factors": factors,
        },
        "liquidity": {
            "as_of": latest_nl["date"] if latest_nl else None,
            "net_liquidity_b": latest_nl["net_liquidity_b"] if latest_nl else None,
            "walcl_b": latest_nl["walcl_b"] if latest_nl else None,
            "tga_b": latest_nl["tga_b"] if latest_nl else None,
            "rrp_b": latest_nl["rrp_b"] if latest_nl else None,
            "chg_1w_b": chg_1w,
            "chg_4w_b": chg_4w,
            "chg_13w_b": chg_13w,
            "series": net_liq_series[-52:],
        },
        "rates": {
            "sofr": latest_sofr[1] if latest_sofr else None,
            "sofr_date": latest_sofr[0] if latest_sofr else None,
            "iorb": latest_iorb[1] if latest_iorb else None,
            "sofr_iorb_spread_bps": sofr_iorb_bps,
            "dgs10": latest_10y[1] if latest_10y else None,
            "dgs10_date": latest_10y[0] if latest_10y else None,
            "dgs30": latest_30y[1] if latest_30y else None,
            "curve_30_10_bps": curve_30_10_bps,
        },
        "cftc_btc_cot": {
            "summary": cot_summary,
            "series": cot_clean[-26:],
        },
        "errors": errors or [],
    }


def fetch_macro_live(
    *,
    fetcher: FetcherFn = default_http_fetch,
    refresh: bool = False,
) -> dict[str, Any]:
    cache_key = "macro_live"
    if not refresh:
        cached = _CACHE.get(cache_key, ttl_sec=600.0)
        if cached is not None:
            return cached

    errors: list[str] = []
    fred_data: dict[str, list[tuple[str, float]]] = {}
    cot_rows: list[dict[str, Any]] = []

    def _get_fred_all() -> None:
        # FRED throttles/tarpits burst parallel connections from one IP; fetch sequentially
        # with a bounded start date (cosd) and clean non-browser UA (~1s total for 7 series).
        since = f"{datetime.now(timezone.utc).year - 4}-01-01"
        for idx, sid in enumerate(FRED_SERIES):
            url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}&cosd={since}"
            try:
                raw = fetcher(
                    url,
                    "GET",
                    None,
                    {"User-Agent": "CatOS-LiveIntel/1.0 (+http://127.0.0.1:8770)"},
                    15.0,
                )
                fred_data[sid] = _parse_fred_csv(raw)
            except Exception as exc:
                errors.append(f"fred:{sid}:{type(exc).__name__}")
            if idx + 1 < len(FRED_SERIES):
                time.sleep(0.06)

    def _get_cot() -> None:
        q = urllib.parse.urlencode(
            {
                "$where": "upper(market_and_exchange_names) like 'BITCOIN - CHICAGO MERCANTILE%'",
                "$order": "report_date_as_yyyy_mm_dd DESC",
                "$limit": 156,
            }
        )
        url = f"https://publicreporting.cftc.gov/resource/gpe5-46if.json?{q}"
        rows = _fetch_json(fetcher, url, timeout=15.0)
        if isinstance(rows, list):
            cot_rows.extend(rows)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = {
            pool.submit(_get_fred_all): "fred_all",
            pool.submit(_get_cot): "cftc:cme_btc",
        }
        for fut in as_completed(futs):
            label = futs[fut]
            try:
                fut.result()
            except Exception as exc:
                errors.append(f"{label}:{type(exc).__name__}")

    payload = compute_macro_payload(fred_data, cot_rows, errors=errors)
    if payload["status"] != "degraded":
        _CACHE.set(cache_key, payload)
    return payload


# ============================================================================
# 6. US Indices, Crypto Equities & 11-Sector RRG Rotation vs SPY
# ============================================================================

def _extract_yahoo_chart(raw_json: dict[str, Any]) -> dict[str, Any] | None:
    results = raw_json.get("chart", {}).get("result") or []
    if not results:
        return None
    r0 = results[0]
    meta = r0.get("meta") or {}
    timestamps = r0.get("timestamp") or []
    quote = (r0.get("indicators", {}).get("quote") or [{}])[0]
    closes_raw = quote.get("close") or []
    pairs: list[tuple[int, float]] = []
    for ts, c in zip(timestamps, closes_raw):
        if c is not None and math.isfinite(float(c)) and float(c) > 0:
            pairs.append((int(ts), float(c)))
    if not pairs:
        return None

    price = _safe_float(meta.get("regularMarketPrice"), default=pairs[-1][1])
    # Accurate 1-day change using previous trading day close
    if len(pairs) >= 2:
        if abs(price - pairs[-1][1]) / max(price, 1e-9) < 0.0005:
            prev_close = pairs[-2][1]
        else:
            prev_close = pairs[-1][1]
    else:
        prev_close = _safe_float(meta.get("previousClose"), default=pairs[-1][1])

    chg_1d = ((price / prev_close) - 1.0) * 100.0 if prev_close > 0 else 0.0
    c_5d = pairs[-6][1] if len(pairs) >= 6 else pairs[0][1]
    chg_5d = ((price / c_5d) - 1.0) * 100.0 if c_5d > 0 else 0.0
    c_20d = pairs[-21][1] if len(pairs) >= 21 else pairs[0][1]
    chg_20d = ((price / c_20d) - 1.0) * 100.0 if c_20d > 0 else 0.0
    high_52w = _safe_float(meta.get("fiftyTwoWeekHigh"), default=max(p[1] for p in pairs))
    from_52w_high = ((price / high_52w) - 1.0) * 100.0 if high_52w > 0 else 0.0

    return {
        "price": round(price, 2),
        "change_1d_pct": round(chg_1d, 2),
        "change_5d_pct": round(chg_5d, 2),
        "change_20d_pct": round(chg_20d, 2),
        "high_52w": round(high_52w, 2),
        "from_52w_high_pct": round(from_52w_high, 2),
        "closes": [p[1] for p in pairs],
        "ts_by_day": {datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d"): c for ts, c in pairs},
    }


def compute_us_stocks_payload(
    charts_by_symbol: dict[str, dict[str, Any]],
    *,
    errors: list[str] | None = None,
) -> dict[str, Any]:
    indices = []
    for sym, name_zh in US_INDICES:
        info = charts_by_symbol.get(sym)
        if not info:
            continue
        indices.append(
            {
                "symbol": sym,
                "name": name_zh,
                "price": info["price"],
                "change_1d_pct": info["change_1d_pct"],
                "change_5d_pct": info["change_5d_pct"],
                "change_20d_pct": info["change_20d_pct"],
                "high_52w": info["high_52w"],
                "from_52w_high_pct": info["from_52w_high_pct"],
            }
        )

    crypto_eq = []
    for sym, name_zh in CRYPTO_EQUITIES:
        info = charts_by_symbol.get(sym)
        if not info:
            continue
        crypto_eq.append(
            {
                "symbol": sym,
                "name": name_zh,
                "price": info["price"],
                "change_1d_pct": info["change_1d_pct"],
                "change_5d_pct": info["change_5d_pct"],
                "change_20d_pct": info["change_20d_pct"],
                "from_52w_high_pct": info["from_52w_high_pct"],
            }
        )

    # 11-sector RS-Ratio & RS-Momentum vs SPY
    spy_info = charts_by_symbol.get("SPY")
    sectors = []
    if spy_info:
        spy_map = spy_info["ts_by_day"]
        for sym, name_zh in SECTOR_ETFS:
            info = charts_by_symbol.get(sym)
            if not info:
                continue
            sec_map = info["ts_by_day"]
            common_days = sorted(d for d in sec_map if d in spy_map and spy_map[d] > 0)
            if len(common_days) < 30:
                continue
            ratios = [sec_map[d] / spy_map[d] for d in common_days]
            w_short = min(10, len(ratios))
            w_long = min(60, len(ratios))
            ma_short = sum(ratios[-w_short:]) / w_short
            ma_long = sum(ratios[-w_long:]) / w_long
            rs_ratio = (ma_short / ma_long) * 100.0 if ma_long > 0 else 100.0

            # RS-Momentum: compare current RS-Ratio vs 10 trading days ago
            shift = 10 if len(ratios) >= 70 else min(5, len(ratios) - 20)
            if shift > 0 and len(ratios) - shift >= 20:
                prev_slice = ratios[:-shift]
                p_short = sum(prev_slice[-min(10, len(prev_slice)) :]) / min(10, len(prev_slice))
                p_long = sum(prev_slice[-min(60, len(prev_slice)) :]) / min(60, len(prev_slice))
                prev_rs_ratio = (p_short / p_long) * 100.0 if p_long > 0 else 100.0
                rs_momentum = (rs_ratio / prev_rs_ratio) * 100.0 if prev_rs_ratio > 0 else 100.0
            else:
                rs_momentum = 100.0

            if rs_ratio >= 100.0 and rs_momentum >= 100.0:
                quadrant = "leading"
                quadrant_zh = "領先"
            elif rs_ratio >= 100.0 and rs_momentum < 100.0:
                quadrant = "weakening"
                quadrant_zh = "轉弱"
            elif rs_ratio < 100.0 and rs_momentum >= 100.0:
                quadrant = "improving"
                quadrant_zh = "改善"
            else:
                quadrant = "lagging"
                quadrant_zh = "落後"

            sectors.append(
                {
                    "symbol": sym,
                    "name": name_zh,
                    "price": info["price"],
                    "change_1d_pct": info["change_1d_pct"],
                    "change_5d_pct": info["change_5d_pct"],
                    "change_20d_pct": info["change_20d_pct"],
                    "rs_ratio": round(rs_ratio, 2),
                    "rs_momentum": round(rs_momentum, 2),
                    "quadrant": quadrant,
                    "quadrant_zh": quadrant_zh,
                }
            )
    sectors.sort(key=lambda r: r["rs_ratio"], reverse=True)

    has_any = bool(indices or crypto_eq or sectors)
    status = "ok" if (indices and sectors and not errors) else ("partial" if has_any else "degraded")
    return {
        "status": status,
        "source": "yahoo_finance_public",
        "fetched_at": _now_iso(),
        "indices": indices,
        "crypto_equities": crypto_eq,
        "sector_rotation": sectors,
        "methodology": "板塊相對強度 RS-Ratio = (板塊 ETF ÷ SPY 近 10 日均值 ÷ 近 60 日均值) × 100；RS-Momentum = (當期 RS-Ratio ÷ 10 交易日前 RS-Ratio) × 100。",
        "errors": errors or [],
    }


def fetch_us_stocks_live(
    *,
    fetcher: FetcherFn = default_http_fetch,
    refresh: bool = False,
) -> dict[str, Any]:
    cache_key = "us_stocks_live"
    if not refresh:
        cached = _CACHE.get(cache_key, ttl_sec=180.0)
        if cached is not None:
            return cached

    errors: list[str] = []
    all_symbols = (
        [s for s, _ in US_INDICES]
        + [s for s, _ in CRYPTO_EQUITIES]
        + ["SPY"]
        + [s for s, _ in SECTOR_ETFS]
    )
    charts: dict[str, dict[str, Any]] = {}

    def _get_one(sym: str) -> None:
        enc = urllib.parse.quote(sym)
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{enc}?range=4mo&interval=1d"
        raw = _fetch_json(fetcher, url, timeout=10.0)
        parsed = _extract_yahoo_chart(raw)
        if parsed:
            charts[sym] = parsed

    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = {pool.submit(_get_one, sym): sym for sym in all_symbols}
        for fut in as_completed(futs):
            sym = futs[fut]
            try:
                fut.result()
            except Exception as exc:
                errors.append(f"yahoo:{sym}:{type(exc).__name__}")

    payload = compute_us_stocks_payload(charts, errors=errors)
    if payload["status"] != "degraded":
        _CACHE.set(cache_key, payload)
    return payload


# ============================================================================
# FastAPI Mount
# ============================================================================

def mount_live_intel(app, *, data_root: Path | None = None, fetcher: FetcherFn = default_http_fetch):
    root = Path(data_root) if data_root is not None else DEFAULT_DATA_ROOT

    @app.get("/api/pro/live/okx-market")
    def live_okx_market(refresh: bool = Query(False)):
        return fetch_okx_live_market(fetcher=fetcher, refresh=refresh)

    @app.get("/api/pro/live/candles")
    def live_candles(
        symbol: str = Query("BTC-USDT-SWAP"),
        interval: str = Query("4H"),
        limit: int = Query(300, ge=60, le=300),
        refresh: bool = Query(False),
    ):
        return fetch_okx_live_candles(
            symbol,
            interval,
            limit,
            data_root=root,
            fetcher=fetcher,
            refresh=refresh,
        )

    @app.get("/api/pro/live/options")
    def live_options(currency: str = Query("BTC"), refresh: bool = Query(False)):
        return fetch_options_live(currency, fetcher=fetcher, refresh=refresh)

    @app.get("/api/pro/live/hyperliquid")
    def live_hyperliquid(refresh: bool = Query(False)):
        return fetch_hyperliquid_live(fetcher=fetcher, refresh=refresh)

    @app.get("/api/pro/live/macro")
    def live_macro(refresh: bool = Query(False)):
        return fetch_macro_live(fetcher=fetcher, refresh=refresh)

    @app.get("/api/pro/live/us-stocks")
    def live_us_stocks(refresh: bool = Query(False)):
        return fetch_us_stocks_live(fetcher=fetcher, refresh=refresh)

    return app
