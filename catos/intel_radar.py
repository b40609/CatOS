"""Full-market perpetual radar + self-audit engine (Phase 1 of the Yaozi replacement).

Independent read-only data engine with its own SQLite file (`data/intel_radar.sqlite3`, WAL). It never
imports `catos_lite`, never shares the portfolio lock and never places orders. Scans run in their own
process (`python -m catos.intel_radar scan --once|--loop`); the `/api/intel-v2/*` routes only read the
SQLite file, so a slow public API can never block the trading scheduler inside :8770.

Sources (public, unauthenticated GET only): Binance USD-M futures, Bybit linear tickers, OKX SWAP open
interest, CoinGecko markets, Alternative.me Fear & Greed. Every formula below is deterministic and
written into the payload's `methodology` so the UI can show the exact definition.

Coverage, stated honestly: funding / OI / 24h statistics cover the whole listed universe (500+
symbols, a handful of bulk calls). Klines-based matrices (key levels, multi-window flows, trend
matrix, two-axis scores, anomaly cards, LIQ) cover the top `deep_n` symbols by 24h quote volume
(default 60) because each symbol needs its own requests.
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import statistics
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from typing import Any

from catos.live_intel import FetcherFn, _fetch_json, _safe_float, default_http_fetch

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "data" / "intel_radar.sqlite3"
FAPI = "https://fapi.binance.com"
MAJORS = ("BTC", "ETH")
MAJOR_BASKET = ("BTC", "ETH", "SOL", "XRP", "BNB", "DOGE")
STABLE = {"USDC", "FDUSD", "TUSD", "BUSD", "USDP", "DAI", "USDE", "EUR", "BTCDOM"}
STATES = ("順勢漲", "漲勢衰竭", "分化", "跌勢衰竭", "順勢跌")
STAGES = ("5m", "15m", "1h", "4h")
GRADES = (("S", 50), ("A", 20), ("B", -19), ("C", -49))
PATTERNS = ("預熱", "蓄力突破", "埋伏", "FOMO", "增倉或負費率", "趨勢反轉", "派發")
BUCKET_MS = 15 * 60 * 1000
OBS_KEEP_DAYS = 10          # 15-minute whole-market observations (~1,000 rows per bucket)
SCAN_PAYLOADS_KEEP = 12     # full radar payloads kept (one hour at 5-minute scans); metadata rows kept 3 days
EXT_KEEP_DAYS = {"options_BTC": 3, "options_ETH": 3, "liq_4h": 30, "hl_cohorts": 90}
PROOF_MOVES = (10.0, 20.0, 30.0)
PROOF_TOL_MS = 45 * 60 * 1000

SCHEMA = """
CREATE TABLE IF NOT EXISTS scans(scan_id INTEGER PRIMARY KEY AUTOINCREMENT, ts_ms INTEGER NOT NULL,
  universe_n INTEGER, deep_n INTEGER, latency_ms INTEGER, errors_json TEXT, payload_json TEXT);
CREATE TABLE IF NOT EXISTS universe_obs(bucket_ms INTEGER NOT NULL, symbol TEXT NOT NULL, price REAL,
  chg24h_pct REAL, funding_apr REAL, oi_usd REAL, mcap_usd REAL, qv24h REAL, PRIMARY KEY(bucket_ms, symbol));
CREATE TABLE IF NOT EXISTS regime(bucket_ms INTEGER PRIMARY KEY, major REAL, alt REAL, context REAL, state TEXT);
CREATE TABLE IF NOT EXISTS cards(card_id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL,
  direction INTEGER NOT NULL, stage TEXT NOT NULL, opened_ms INTEGER NOT NULL, open_price REAL NOT NULL,
  best_price REAL, worst_price REAL, last_price REAL, last_ms INTEGER, stage_times_json TEXT,
  closed_ms INTEGER, close_price REAL, close_reason TEXT, atr_pct REAL, signals_json TEXT);
CREATE INDEX IF NOT EXISTS cards_open ON cards(closed_ms, symbol);
CREATE TABLE IF NOT EXISTS card_postmortem(card_id INTEGER PRIMARY KEY, ret_1h REAL, ret_4h REAL,
  ret_24h REAL, ret_7d REAL, mfe_pct REAL, mae_pct REAL, exit_ret_pct REAL, outcome TEXT);
CREATE TABLE IF NOT EXISTS ext_snapshots(source TEXT NOT NULL, ts_ms INTEGER NOT NULL, bucket TEXT,
  payload_json TEXT, PRIMARY KEY(source, ts_ms));
CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS proof_samples(card_id INTEGER PRIMARY KEY, symbol TEXT NOT NULL, opened_ms INTEGER NOT NULL,
  status TEXT NOT NULL, r24 REAL, base_json TEXT, cell_n INTEGER, resolved_ms INTEGER);
"""


# ============================================================================
# Storage: one file, one module-local lock, short connections (never the portfolio RLock)
# ============================================================================

class RadarStore:
    def __init__(self, path: Path | str = DEFAULT_DB) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._conn()) as con:
            con.executescript(SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.path, timeout=5.0)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=5000")
        con.row_factory = sqlite3.Row
        return con

    def write(self, fn):
        with self._lock, closing(self._conn()) as con, con:
            return fn(con)

    def read(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with closing(self._conn()) as con:
            return con.execute(sql, args).fetchall()

    def kv_get(self, key: str) -> str | None:
        rows = self.read("SELECT value FROM kv WHERE key=?", (key,))
        return rows[0]["value"] if rows else None

    def kv_set(self, key: str, value: str) -> None:
        self.write(lambda c: c.execute("INSERT OR REPLACE INTO kv(key, value) VALUES(?, ?)", (key, value)))

    def save_ext(self, source: str, payload: dict[str, Any], *, ts_ms: int, bucket: str | None = None) -> None:
        def _w(c):
            if bucket is not None:
                c.execute("DELETE FROM ext_snapshots WHERE source=? AND bucket=?", (source, bucket))
            c.execute("INSERT OR REPLACE INTO ext_snapshots VALUES(?, ?, ?, ?)",
                      (source, ts_ms, bucket, json.dumps(payload, ensure_ascii=False)))
        self.write(_w)

    def latest_ext(self, source: str) -> dict[str, Any] | None:
        rows = self.read("SELECT ts_ms, payload_json FROM ext_snapshots WHERE source=? ORDER BY ts_ms DESC LIMIT 1", (source,))
        if not rows:
            return None
        out = json.loads(rows[0]["payload_json"])
        out.setdefault("stored_at_ms", rows[0]["ts_ms"])
        return out

    def prune(self, now_ms: int) -> None:
        """Bound the file: old full payloads go, compact history (reports, ETF, whales, option history) stays."""
        def _w(c):
            c.execute("DELETE FROM universe_obs WHERE bucket_ms<?", (now_ms - OBS_KEEP_DAYS * 86400000,))
            c.execute("DELETE FROM scans WHERE ts_ms<?", (now_ms - 3 * 86400000,))
            c.execute("UPDATE scans SET payload_json=NULL WHERE payload_json IS NOT NULL AND scan_id NOT IN "
                      "(SELECT scan_id FROM scans WHERE payload_json IS NOT NULL ORDER BY ts_ms DESC LIMIT ?)",
                      (SCAN_PAYLOADS_KEEP,))
            for source, days in EXT_KEEP_DAYS.items():
                c.execute("DELETE FROM ext_snapshots WHERE source=? AND ts_ms<?", (source, now_ms - days * 86400000))
        self.write(_w)

    def ext_history(self, source: str, *, since_ms: int) -> list[tuple[int, dict]]:
        rows = self.read("SELECT ts_ms, payload_json FROM ext_snapshots WHERE source=? AND ts_ms>=? ORDER BY ts_ms", (source, since_ms))
        return [(r["ts_ms"], json.loads(r["payload_json"])) for r in rows]


# ============================================================================
# Small numeric helpers (float is fine here: display / research, never ledgers or risk)
# ============================================================================

def _ema(vals: list[float], n: int) -> list[float]:
    out, k, cur = [], 2.0 / (n + 1), None
    for v in vals:
        cur = v if cur is None else cur + k * (v - cur)
        out.append(cur)
    return out


def _rsi(vals: list[float], n: int = 14) -> float | None:
    if len(vals) <= n:
        return None
    gains = losses = 0.0
    for a, b in zip(vals[-n - 1:-1], vals[-n:], strict=True):
        d = b - a
        gains += max(d, 0.0)
        losses += max(-d, 0.0)
    if losses == 0:
        return 100.0
    return 100.0 - 100.0 / (1.0 + gains / losses)


def _atr(bars: list[dict[str, float]], n: int = 14) -> list[float | None]:
    out: list[float | None] = []
    atr = None
    prev_c = None
    for i, b in enumerate(bars):
        tr = b["h"] - b["l"] if prev_c is None else max(b["h"] - b["l"], abs(b["h"] - prev_c), abs(b["l"] - prev_c))
        prev_c = b["c"]
        if i < n:
            atr = tr if atr is None else atr + tr
            out.append(None if i < n - 1 else (atr / n))
            if i == n - 1:
                atr = atr / n
            continue
        atr = (atr * (n - 1) + tr) / n
        out.append(atr)
    return out


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _pct(a: float, b: float) -> float | None:
    return (a / b - 1.0) * 100.0 if b else None


def _percentile(sorted_vals: list[float], q: float) -> float | None:
    if not sorted_vals:
        return None
    idx = _clamp(q * (len(sorted_vals) - 1), 0, len(sorted_vals) - 1)
    lo = math.floor(idx)
    hi = math.ceil(idx)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (idx - lo)


def kline_bars(rows: list[list[Any]]) -> list[dict[str, float]]:
    return [{"t": int(r[0]), "o": _safe_float(r[1]), "h": _safe_float(r[2]), "l": _safe_float(r[3]),
             "c": _safe_float(r[4]), "qv": _safe_float(r[7]), "tbq": _safe_float(r[10])} for r in rows or [] if len(r) >= 11]


def aggregate(bars: list[dict[str, float]], k: int) -> list[dict[str, float]]:
    """Merge k consecutive bars (aligned on the multiple of k * bar span from epoch)."""
    if not bars or k <= 1:
        return list(bars)
    span = (bars[1]["t"] - bars[0]["t"]) if len(bars) > 1 else 0
    out: list[dict[str, float]] = []
    for b in bars:
        key = b["t"] // (span * k) if span else b["t"]
        if out and out[-1]["_k"] == key:
            o = out[-1]
            o["h"] = max(o["h"], b["h"])
            o["l"] = min(o["l"], b["l"])
            o["c"] = b["c"]
            o["qv"] += b["qv"]
            o["tbq"] += b["tbq"]
        else:
            out.append({**b, "_k": key})
    return [{k2: v for k2, v in o.items() if k2 != "_k"} for o in out]


# ============================================================================
# LIQ 4H stretch oscillator (Yaozi /guide definition, CatOS operationalisation)
# ============================================================================

LIQ_HI = 2.0          # stretch threshold in ATR units (pre-registered, not tuned)
LIQ_RUN = 2           # "連金 / 連紅": at least two consecutive extreme bars before the gray bar
LIQ_WARMUP = 200


def liq_stretch_series(bars: list[dict[str, float]]) -> list[float | None]:
    """Mean ATR-normalised distance of close from EMA20 / EMA50 / EMA200 (price stretch), plus half a
    z-scored taker-flow term when taker volume is present (主動買賣流). None during warm-up."""
    closes = [b["c"] for b in bars]
    if len(closes) < LIQ_WARMUP + 1:
        return [None] * len(closes)
    e20, e50, e200 = _ema(closes, 20), _ema(closes, 50), _ema(closes, 200)
    atr = _atr(bars, 14)
    has_flow = all(b.get("qv") is not None and b.get("tbq") is not None for b in bars) and any(b.get("qv") for b in bars)
    imb = [((2 * b["tbq"] - b["qv"]) / b["qv"]) if has_flow and b.get("qv") else 0.0 for b in bars]
    flow = _ema(imb, 5)
    out: list[float | None] = []
    for i, c in enumerate(closes):
        if i < LIQ_WARMUP or not atr[i]:
            out.append(None)
            continue
        stretch = ((c - e20[i]) + (c - e50[i]) + (c - e200[i])) / (3.0 * atr[i])
        if has_flow:
            window = flow[max(0, i - 100):i + 1]
            sd = statistics.pstdev(window) if len(window) > 10 else 0.0
            stretch += 0.5 * ((flow[i] - statistics.fmean(window)) / sd if sd > 1e-12 else 0.0)
        out.append(stretch)
    return out


def liq_state(v: float | None) -> str:
    if v is None:
        return "na"
    if v <= -LIQ_HI:
        return "gold"   # 金：向下拉伸（賣壓衰竭區）
    if v >= LIQ_HI:
        return "red"    # 紅：向上拉伸（追價過熱區）
    return "gray"


def liq_signals(bars, stretch: list[float | None], market: list[float | None]) -> dict[str, list[int]]:
    """Buy ▲ (green): gray bar after >= LIQ_RUN gold bars while the market LIQ turns up from below 0.
    Sell ▼ (purple): gray bar after >= LIQ_RUN red bars while the market LIQ turns down from above 0."""
    states = [liq_state(v) for v in stretch]
    out: dict[str, list[int]] = {"buy": [], "sell": []}
    for i in range(LIQ_RUN + 2, len(states)):
        if states[i] != "gray":
            continue
        m0, m1, m2 = market[i], market[i - 1], market[i - 2]
        if m0 is None or m1 is None or m2 is None:
            continue
        prev = states[i - LIQ_RUN:i]
        if all(s == "gold" for s in prev) and m0 > m1 and m2 < 0:
            out["buy"].append(i)
        elif all(s == "red" for s in prev) and m0 < m1 and m2 > 0:
            out["sell"].append(i)
    return out


# ============================================================================
# Universe build (whole market, bulk endpoints)
# ============================================================================

def _base_of(symbol: str) -> tuple[str, float]:
    s = symbol.upper()
    for suf in ("USDT", "-USDT-SWAP"):
        if s.endswith(suf):
            s = s[: -len(suf)]
            break
    for mult in ("1000000", "10000", "1000"):
        if s.startswith(mult) and len(s) > len(mult):
            return s[len(mult):], float(mult)
    return s, 1.0


def build_universe(raw: dict[str, Any]) -> dict[str, dict[str, Any]]:
    uni: dict[str, dict[str, Any]] = {}
    intervals = {r.get("symbol"): int(_safe_float(r.get("fundingIntervalHours"), 8) or 8)
                 for r in raw.get("binance_funding_info") or [] if isinstance(r, dict)}
    tick = {r.get("symbol"): r for r in raw.get("binance_ticker") or [] if isinstance(r, dict)}
    for r in raw.get("binance_premium") or []:
        sym = str(r.get("symbol") or "")
        if not sym.endswith("USDT"):
            continue
        base, mult = _base_of(sym)
        if base in STABLE:
            continue
        t = tick.get(sym, {})
        price = _safe_float(r.get("markPrice")) / mult
        if price <= 0:
            continue
        hours = intervals.get(sym, 8)
        rate = _safe_float(r.get("lastFundingRate"))
        uni[base] = {
            "symbol": base, "binance": sym, "mult": mult, "price": price,
            "chg24h_pct": _safe_float(t.get("priceChangePercent")), "qv24h": _safe_float(t.get("quoteVolume")),
            "funding_rate": rate, "funding_interval_h": hours, "funding_apr": rate * (24.0 / hours) * 365.0 * 100.0,
            "oi_usd_bybit": 0.0, "oi_usd_okx": 0.0, "mcap_usd": None, "venues": ["binance"],
        }
    bybit = ((raw.get("bybit_tickers") or {}).get("result") or {}).get("list") or []
    for r in bybit:
        sym = str(r.get("symbol") or "")
        if not sym.endswith("USDT"):
            continue
        base, mult = _base_of(sym)
        if base in STABLE:
            continue
        row = uni.get(base)
        if row is None:
            price = _safe_float(r.get("lastPrice")) / mult
            if price <= 0:
                continue
            rate = _safe_float(r.get("fundingRate"))
            hours = int(_safe_float(r.get("fundingIntervalHour"), 8) or 8)
            row = uni[base] = {
                "symbol": base, "binance": None, "mult": mult, "price": price,
                "chg24h_pct": _safe_float(r.get("price24hPcnt")) * 100.0, "qv24h": 0.0,
                "funding_rate": rate, "funding_interval_h": hours, "funding_apr": rate * (24.0 / hours) * 365.0 * 100.0,
                "oi_usd_bybit": 0.0, "oi_usd_okx": 0.0, "mcap_usd": None, "venues": [],
            }
        row["venues"].append("bybit")
        row["qv24h"] += _safe_float(r.get("turnover24h"))
        row["oi_usd_bybit"] += _safe_float(r.get("openInterestValue"))
    for r in (raw.get("okx_oi") or {}).get("data") or []:
        inst = str(r.get("instId") or "")
        if not inst.endswith("-USDT-SWAP"):
            continue
        base = inst[: -len("-USDT-SWAP")]
        if base in uni:
            uni[base]["oi_usd_okx"] += _safe_float(r.get("oiUsd"))
            uni[base]["venues"].append("okx")
    caps: dict[str, float] = {}
    for page in raw.get("coingecko") or []:
        for c in page or []:
            sym = str(c.get("symbol") or "").upper()
            cap = _safe_float(c.get("market_cap"))
            if sym and cap > caps.get(sym, 0.0):
                caps[sym] = cap
    for base, row in uni.items():
        row["oi_usd"] = row["oi_usd_bybit"] + row["oi_usd_okx"]
        row["mcap_usd"] = caps.get(base)
        row["oi_mcap_pct"] = (row["oi_usd"] / row["mcap_usd"] * 100.0) if row["mcap_usd"] and row["oi_usd"] > 0 else None
    return uni


def funding_spectrum(uni: dict[str, dict[str, Any]], apr_7d: dict[str, tuple[float, str]]) -> dict[str, Any]:
    rows = [r for r in uni.values() if r.get("funding_rate") is not None]
    pos = sum(1 for r in rows if r["funding_rate"] > 1e-5)
    neg = sum(1 for r in rows if r["funding_rate"] < -1e-5)
    edges = [-200, -100, -50, -20, -10, 0, 10, 20, 50, 100, 200]
    hist = [{"lo": lo, "hi": hi, "count": sum(1 for r in rows if lo <= r["funding_apr"] < hi)}
            for lo, hi in zip([-1e9, *edges], [*edges, 1e9], strict=True)]
    extreme = sorted((r for r in rows if abs(r["funding_apr"]) >= 100.0), key=lambda r: -abs(r["funding_apr"]))
    majors = [uni[m]["funding_apr"] for m in MAJOR_BASKET if m in uni]
    by_interval: dict[str, int] = {}
    for r in rows:
        by_interval[f"{r['funding_interval_h']}h"] = by_interval.get(f"{r['funding_interval_h']}h", 0) + 1

    def row_out(r):
        a7 = apr_7d.get(r["symbol"])
        return {"symbol": r["symbol"], "funding_apr": round(r["funding_apr"], 2), "interval_h": r["funding_interval_h"],
                "apr_7d": round(a7[0], 2) if a7 else None, "apr_7d_source": a7[1] if a7 else None,
                "chg24h_pct": round(r["chg24h_pct"], 2), "oi_usd": round(r.get("oi_usd") or 0)}

    table = sorted((row_out(r) for r in rows), key=lambda x: -abs(x["funding_apr"]))
    return {
        "count": len(rows), "positive": pos, "zero": len(rows) - pos - neg, "negative": neg,
        "extreme_count": len(extreme), "extreme_rule": "|年化| >= 100%（約每 8 小時 0.091%）",
        "majors_avg_apr": round(statistics.fmean(majors), 2) if majors else None,
        "by_interval": by_interval, "histogram_apr": hist, "extreme": [row_out(r) for r in extreme[:40]],
        "table": table,
    }


def oi_water(uni: dict[str, dict[str, Any]], prev_obs: dict[str, dict[str, float]]) -> dict[str, Any]:
    rows = [r for r in uni.values() if r.get("oi_mcap_pct") is not None]
    vals = sorted(r["oi_mcap_pct"] for r in rows)
    p90 = _percentile(vals, 0.9)
    med = _percentile(vals, 0.5)
    out = []
    for r in rows:
        tags = []
        prev = prev_obs.get(r["symbol"])
        oi_7d = _pct(r["oi_usd"], prev["oi_usd"]) if prev and prev.get("oi_usd") else None
        px_7d = _pct(r["price"], prev["price"]) if prev and prev.get("price") else None
        high = p90 is not None and r["oi_mcap_pct"] >= p90
        if oi_7d is not None and px_7d is not None and oi_7d >= 20 and abs(px_7d) <= 5:
            tags.append("持倉累積・價格未動")
        if high and r["funding_apr"] >= 30:
            tags.append("費率偏高・水位高")
        if high and r["funding_apr"] <= -10:
            tags.append("費率偏低・水位高")
        out.append({"symbol": r["symbol"], "oi_mcap_pct": round(r["oi_mcap_pct"], 2), "oi_usd": round(r["oi_usd"]),
                    "mcap_usd": round(r["mcap_usd"]), "above_p90": high, "oi_7d_chg_pct": round(oi_7d, 2) if oi_7d is not None else None,
                    "price_7d_chg_pct": round(px_7d, 2) if px_7d is not None else None, "funding_apr": round(r["funding_apr"], 2),
                    "tags": tags})
    out.sort(key=lambda x: -x["oi_mcap_pct"])
    return {"count": len(out), "median_pct": round(med, 2) if med is not None else None,
            "p90_pct": round(p90, 2) if p90 is not None else None, "rows": out,
            "rule": "OI = Bybit + OKX 全合約 USD 持倉；流通市值取 CoinGecko 同代號最大市值；7 日變化讀本機 SQLite 7 天前觀測"}


# ============================================================================
# Deep per-symbol matrices
# ============================================================================

def key_levels(day_bars: list[dict[str, float]], price: float, now: datetime) -> dict[str, Any]:
    if len(day_bars) < 3 or price <= 0:
        return {}
    def rng(bs):
        return {"H": max(b["h"] for b in bs), "L": min(b["l"] for b in bs), "O": bs[0]["o"]} if bs else None
    dt = [datetime.fromtimestamp(b["t"] / 1000, UTC) for b in day_bars]
    week0 = (now - timedelta(days=now.weekday())).date()
    prev_week0 = week0 - timedelta(days=7)
    month0 = now.date().replace(day=1)
    prev_month0 = (month0 - timedelta(days=1)).replace(day=1)
    groups = {
        "today": [day_bars[-1]], "prev_day": [day_bars[-2]],
        "this_week": [b for b, d in zip(day_bars, dt, strict=True) if d.date() >= week0],
        "prev_week": [b for b, d in zip(day_bars, dt, strict=True) if prev_week0 <= d.date() < week0],
        "this_month": [b for b, d in zip(day_bars, dt, strict=True) if d.date() >= month0],
        "prev_month": [b for b, d in zip(day_bars, dt, strict=True) if prev_month0 <= d.date() < month0],
    }
    out: dict[str, Any] = {}
    nearest = None
    for name, bs in groups.items():
        r = rng(bs)
        if not r:
            continue
        rec = {}
        for k, lvl in r.items():
            d = _pct(price, lvl)
            rec[k] = {"level": lvl, "dist_pct": round(d, 3) if d is not None else None}
            if d is not None and (nearest is None or abs(d) < abs(nearest[2])):
                nearest = (name, k, d)
        out[name] = rec
    if nearest:
        out["nearest"] = {"level": f"{nearest[0]}.{nearest[1]}", "dist_pct": round(nearest[2], 3),
                          "within": next((f"±{w}%" for w in (0.25, 0.5, 1.0) if abs(nearest[2]) <= w), None)}
    return out


def window_flows(m5: list[dict[str, float]], oi5: list[dict[str, Any]]) -> dict[str, Any]:
    out = {}
    oi_vals = [_safe_float(r.get("sumOpenInterestValue")) for r in oi5 or []]
    for name, n in (("5m", 1), ("15m", 3), ("1h", 12), ("4h", 48), ("24h", 288)):
        seg = m5[-n:] if len(m5) >= n else []
        rec: dict[str, Any] = {"net_taker_usd": None, "price_chg_pct": None, "oi_chg_pct": None, "quote_vol_usd": None}
        if seg:
            rec["net_taker_usd"] = round(sum(2 * b["tbq"] - b["qv"] for b in seg))
            rec["quote_vol_usd"] = round(sum(b["qv"] for b in seg))
            base = m5[-n - 1]["c"] if len(m5) > n else seg[0]["o"]
            chg = _pct(seg[-1]["c"], base)
            rec["price_chg_pct"] = round(chg, 3) if chg is not None else None
        if len(oi_vals) > n and oi_vals[-n - 1] > 0:
            rec["oi_chg_pct"] = round((oi_vals[-1] / oi_vals[-n - 1] - 1) * 100, 3)
        out[name] = rec
    return out


def trend_score(bars: list[dict[str, float]]) -> int | None:
    closes = [b["c"] for b in bars]
    if len(closes) < 60:
        return None
    e20, e50 = _ema(closes, 20), _ema(closes, 50)
    macd = [a - b for a, b in zip(_ema(closes, 12), _ema(closes, 26), strict=True)]
    hist = macd[-1] - _ema(macd, 9)[-1]
    rsi = _rsi(closes)
    s = 25 if closes[-1] > e20[-1] else -25
    s += 25 if e20[-1] > e50[-1] else -25
    s += 25 if hist > 0 else -25
    s += 25 if (rsi or 50) > 50 else -25
    return s


def _corr(a: list[float], b: list[float]) -> float | None:
    n = min(len(a), len(b))
    if n < 20:
        return None
    a, b = a[-n:], b[-n:]
    ma, mb = statistics.fmean(a), statistics.fmean(b)
    va = sum((x - ma) ** 2 for x in a)
    vb = sum((y - mb) ** 2 for y in b)
    if va <= 0 or vb <= 0:
        return None
    return sum((x - ma) * (y - mb) for x, y in zip(a, b, strict=True)) / math.sqrt(va * vb)


def grade_of(score: float) -> str:
    for g, cut in GRADES:
        if score >= cut:
            return g
    return "D"


def smf_score(flows: dict[str, Any], funding_apr: float) -> float:
    def ratio(w):
        f = flows.get(w) or {}
        q = f.get("quote_vol_usd") or 0
        return (f.get("net_taker_usd") or 0) / q if q else 0.0
    f4 = flows.get("4h") or {}
    px = f4.get("price_chg_pct") or 0.0
    oi = f4.get("oi_chg_pct") or 0.0
    raw = (0.35 * math.tanh(ratio("4h") * 8) + 0.25 * math.tanh(ratio("24h") * 8)
           + 0.25 * math.tanh(oi / 4.0) * (1 if px >= 0 else -1) + 0.15 * math.tanh(-funding_apr / 50.0))
    return round(_clamp(raw, -1, 1) * 100.0, 1)


def pattern_tags(d: dict[str, Any]) -> list[str]:
    f = d["flows"]
    tags = []
    q1 = (f["1h"].get("quote_vol_usd") or 0)
    q24 = (f["24h"].get("quote_vol_usd") or 0) / 24.0
    vr = q1 / q24 if q24 else 0.0
    px1, px24 = f["1h"].get("price_chg_pct") or 0, f["24h"].get("price_chg_pct") or 0
    oi1, oi24 = f["1h"].get("oi_chg_pct") or 0, f["24h"].get("oi_chg_pct") or 0
    fl4 = (f["4h"].get("net_taker_usd") or 0) / (f["4h"].get("quote_vol_usd") or 1)
    fl24 = (f["24h"].get("net_taker_usd") or 0) / (f["24h"].get("quote_vol_usd") or 1)
    if vr >= 2 and abs(px1) < 1.5 and oi1 > 1:
        tags.append("預熱")
    if d.get("bb_squeeze") and d.get("dist_7d_high_pct") is not None and d["dist_7d_high_pct"] >= -1:
        tags.append("蓄力突破")
    if d.get("dist_7d_low_pct") is not None and d["dist_7d_low_pct"] <= 3 and fl24 > 0.02 and oi24 > 0:
        tags.append("埋伏")
    if d["chg24h_pct"] >= 15 and d["funding_apr"] >= 50 and fl4 > 0.05:
        tags.append("FOMO")
    if (oi24 >= 10 and px24 > 0) or (d["funding_apr"] < 0 and px24 > 3):
        tags.append("增倉或負費率")
    t1, td = d["trend"].get("1h"), d["trend"].get("1d")
    if t1 is not None and td is not None and abs(t1) >= 75 and abs(td) >= 50 and (t1 > 0) != (td > 0):
        tags.append("趨勢反轉")
    if px24 > 3 and fl24 < -0.02 and oi24 < -3:
        tags.append("派發")
    d["vol_ratio_1h"] = round(vr, 2)
    return tags


def _zlast(series: list[float]) -> float:
    if len(series) < 20:
        return 0.0
    hist = series[:-1]
    sd = statistics.pstdev(hist)
    return (series[-1] - statistics.fmean(hist)) / sd if sd > 1e-12 else 0.0


def anomaly_probe(m5: list[dict[str, float]], oi5: list[dict[str, Any]]) -> dict[str, Any]:
    """Deviation of the last *closed* 5m bar versus its own trailing 24h (price, volume, flow, OI)."""
    closed = m5[:-1] if len(m5) > 2 else m5
    if len(closed) < 30:
        return {"open": False}
    rets = [b["c"] / a["c"] - 1 for a, b in pairwise(closed) if a["c"] > 0]
    vols = [b["qv"] for b in closed]
    flows = [2 * b["tbq"] - b["qv"] for b in closed]
    oi = [_safe_float(r.get("sumOpenInterestValue")) for r in oi5 or []]
    oi_chg = [b / a - 1 for a, b in pairwise(oi) if a > 0]
    med_vol = statistics.median(vols[:-1]) or 1.0
    z = {"price": _zlast(rets), "volume_x": vols[-1] / med_vol, "flow": _zlast(flows), "oi": _zlast(oi_chg) if oi_chg else 0.0}
    hits = [abs(z["price"]) >= 3, z["volume_x"] >= 4, abs(z["flow"]) >= 3, abs(z["oi"]) >= 3]
    return {"open": sum(hits) >= 3 and hits[0], "direction": 1 if z["price"] >= 0 else -1,
            "z": {k: round(v, 2) for k, v in z.items()}, "hits": sum(hits)}


def stage_check(bars: list[dict[str, float]], direction: int, *, z_cut: float = 2.0) -> bool:
    if len(bars) < 22:
        return False
    rets = [b["c"] / a["c"] - 1 for a, b in pairwise(bars) if a["c"] > 0]
    z = _zlast(rets)
    return z * direction >= z_cut


# ============================================================================
# Market short-term regime (five states)
# ============================================================================

def regime_series(m15_by_symbol: dict[str, list[dict[str, float]]]) -> list[dict[str, Any]]:
    majors = {s: b for s, b in m15_by_symbol.items() if s in MAJORS}
    alts = {s: b for s, b in m15_by_symbol.items() if s not in MAJORS}
    if not majors or len(alts) < 5:
        return []

    def zmap(group):
        out = {}
        for sym, bars in group.items():
            closes = [b["c"] for b in bars]
            r4 = {bars[i]["t"]: closes[i] / closes[i - 4] - 1 for i in range(4, len(closes)) if closes[i - 4] > 0}
            vals = list(r4.values())
            sd = statistics.pstdev(vals) if len(vals) > 10 else 0.0
            out[sym] = {t: (v / sd if sd > 1e-12 else 0.0, v) for t, v in r4.items()}
        return out

    zm, za = zmap(majors), zmap(alts)
    times = sorted(set().union(*[set(v) for v in zm.values()]))
    rows = []
    for t in times:
        mz = [v[t][0] for v in zm.values() if t in v]
        az = [v[t] for v in za.values() if t in v]
        if not mz or len(az) < 5:
            continue
        major = 100 * math.tanh(statistics.fmean(mz) / 1.5)
        breadth = 100.0 * (sum(1 for z, r in az if r > 0) - sum(1 for z, r in az if r < 0)) / len(az)
        alt = 0.5 * breadth + 0.5 * 100 * math.tanh(statistics.median(z for z, _ in az) / 1.5)
        rows.append({"bucket_ms": t, "major": round(major, 1), "alt": round(alt, 1)})
    for i, r in enumerate(rows):
        ctx = [(x["major"] + x["alt"]) / 2 for x in rows[max(0, i - 16):i]]
        r["context"] = round(statistics.fmean(ctx), 1) if ctx else 0.0
        r["state"] = classify_regime(r["major"], r["alt"], r["context"])
    return rows


def classify_regime(major: float, alt: float, context: float) -> str:
    comb = (major + alt) / 2
    if major >= 25 and alt >= 25:
        return "順勢漲"
    if major <= -25 and alt <= -25:
        return "順勢跌"
    if context >= 25 and comb < 10:
        return "漲勢衰竭"
    if context <= -25 and comb > -10:
        return "跌勢衰竭"
    return "分化"


def merge_segments(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    segs: list[dict[str, Any]] = []
    for r in rows:
        if segs and segs[-1]["state"] == r["state"]:
            segs[-1]["end_ms"] = r["bucket_ms"] + BUCKET_MS
            segs[-1]["buckets"] += 1
        else:
            segs.append({"state": r["state"], "start_ms": r["bucket_ms"], "end_ms": r["bucket_ms"] + BUCKET_MS, "buckets": 1})
    return segs


# ============================================================================
# Anomaly card state machine + exit engine + postmortem
# ============================================================================

def adaptive_stop_pct(atr_pct: float | None, *, tighten: bool) -> float:
    base = _clamp(2.0 * (atr_pct or 6.0), 8.0, 22.0)
    return round(base * (0.75 if tighten else 1.0), 2)


def card_exit_reason(card: dict[str, Any], price: float, now_ms: int, regime_state: str | None) -> str | None:
    d = card["direction"]
    open_p = card["open_price"]
    adverse = (open_p - price) / open_p * 100 * d
    if adverse >= 20.0:
        return "hard_floor_20pct"
    best = card["best_price"]
    retrace = (best - price) / best * 100 * d if best > 0 else 0.0
    tighten = (d > 0 and regime_state == "順勢跌") or (d < 0 and regime_state == "順勢漲")
    if retrace >= adaptive_stop_pct(card.get("atr_pct"), tighten=tighten):
        return "adaptive_trailing"
    last_stage_ms = max(json.loads(card.get("stage_times_json") or "{}").values() or [card["opened_ms"]])
    if now_ms - last_stage_ms >= 72 * 3600 * 1000:
        return "timeout_72h"
    return None


def advance_cards(store: RadarStore, deep: dict[str, dict[str, Any]], now_ms: int, regime_state: str | None) -> dict[str, int]:
    stats = {"opened": 0, "upgraded": 0, "closed": 0}
    open_cards = {r["symbol"]: dict(r) for r in store.read("SELECT * FROM cards WHERE closed_ms IS NULL")}
    ops = []
    for sym, d in deep.items():
        price = d.get("price") or 0
        if price <= 0:
            continue
        card = open_cards.get(sym)
        if card is None:
            probe = d.get("anomaly") or {}
            if probe.get("open"):
                times = {"5m": now_ms}
                ops.append((("INSERT INTO cards(symbol, direction, stage, opened_ms, open_price, best_price, worst_price,"
                             " last_price, last_ms, stage_times_json, atr_pct, signals_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)"),
                            (sym, probe["direction"], "5m", now_ms, price, price, price, price, now_ms, json.dumps(times),
                             d.get("atr_pct"), json.dumps({"probe": probe, "grade": d.get("grade"), "patterns": d.get("patterns")},
                                                          ensure_ascii=False))))
                stats["opened"] += 1
            continue
        dirn = card["direction"]
        hi, lo = d.get("high_since", price), d.get("low_since", price)
        best = max(card["best_price"], hi) if dirn > 0 else min(card["best_price"], lo)
        worst = min(card["worst_price"], lo) if dirn > 0 else max(card["worst_price"], hi)
        card.update(best_price=best, worst_price=worst)
        stage = card["stage"]
        times = json.loads(card["stage_times_json"] or "{}")
        nxt = STAGES[STAGES.index(stage) + 1] if stage != "4h" else None
        if nxt and d.get("stage_ok", {}).get(nxt, False) and dirn == d.get("stage_dir", dirn):
            stage = nxt
            times[nxt] = now_ms
            stats["upgraded"] += 1
        card["stage_times_json"] = json.dumps(times)
        reason = card_exit_reason(card, price, now_ms, regime_state)
        if reason:
            stats["closed"] += 1
        ops.append((("UPDATE cards SET stage=?, best_price=?, worst_price=?, last_price=?, last_ms=?, stage_times_json=?,"
                     " closed_ms=?, close_price=?, close_reason=? WHERE card_id=?"),
                    (stage, best, worst, price, now_ms, card["stage_times_json"], now_ms if reason else None,
                     price if reason else None, reason, card["card_id"])))
    if ops:
        store.write(lambda c: [c.execute(sql, args) for sql, args in ops])
    return stats


def _price_near(store: RadarStore, symbol: str, t_ms: int, tol_ms: int = 45 * 60 * 1000) -> float | None:
    rows = store.read("SELECT price, bucket_ms FROM universe_obs WHERE symbol=? AND bucket_ms BETWEEN ? AND ? "
                      "ORDER BY ABS(bucket_ms - ?) LIMIT 1", (symbol, t_ms - tol_ms, t_ms + tol_ms, t_ms))
    return rows[0]["price"] if rows else None


def update_postmortems(store: RadarStore, now_ms: int) -> int:
    cards = store.read("SELECT c.* FROM cards c LEFT JOIN card_postmortem p ON p.card_id=c.card_id "
                       "WHERE p.ret_7d IS NULL AND c.opened_ms >= ?", (now_ms - 8 * 86400000,))
    ops = []
    for c in cards:
        rets = {}
        for key, h in (("ret_1h", 1), ("ret_4h", 4), ("ret_24h", 24), ("ret_7d", 168)):
            t = c["opened_ms"] + h * 3600000
            px = _price_near(store, c["symbol"], t) if t <= now_ms else None
            rets[key] = round((px / c["open_price"] - 1) * 100, 3) if px else None
        d = c["direction"]
        mfe = (c["best_price"] / c["open_price"] - 1) * 100 * d
        mae = (c["worst_price"] / c["open_price"] - 1) * 100 * d
        exit_ret = (c["close_price"] / c["open_price"] - 1) * 100 * d if c["close_price"] else None
        outcome = None if exit_ret is None else ("win" if exit_ret > 0 else "loss")
        ops.append((c["card_id"], rets["ret_1h"], rets["ret_4h"], rets["ret_24h"], rets["ret_7d"], round(mfe, 3),
                    round(mae, 3), round(exit_ret, 3) if exit_ret is not None else None, outcome))
    if ops:
        store.write(lambda con: con.executemany("INSERT OR REPLACE INTO card_postmortem VALUES(?,?,?,?,?,?,?,?,?)", ops))
    return len(ops)


def resolve_proof_samples(store: RadarStore, now_ms: int) -> int:
    """Freeze each card's 24h outcome and its volatility-matched point-in-time baseline once 24h (+45 min
    tolerance) have passed, so `/proof` keeps its full lookback after raw observations are pruned.
    Baseline = the other symbols present in the card's opening 15-minute bucket (delisted later or not)
    whose prior-24h absolute move is closest to the card's own (nearest 10%). A card with no price 24h
    later is frozen as `unresolved` and stays in the denominator report (no survivorship)."""
    rows = store.read("SELECT c.card_id, c.symbol, c.opened_ms, c.open_price FROM cards c LEFT JOIN proof_samples s "
                      "ON s.card_id=c.card_id WHERE s.card_id IS NULL AND c.opened_ms<=?",
                      (now_ms - 24 * 3600000 - PROOF_TOL_MS,))
    pools: dict[int, list[tuple[float, float, str]]] = {}
    ops = []
    for c in rows:
        b0 = c["opened_ms"] - c["opened_ms"] % BUCKET_MS
        if b0 not in pools:
            start = store.read("SELECT symbol, price, chg24h_pct FROM universe_obs WHERE bucket_ms=?", (b0,))
            end = {r["symbol"]: r["price"] for r in store.read(
                "SELECT symbol, price FROM universe_obs WHERE bucket_ms=?", (b0 + 24 * 3600000,))}
            pools[b0] = [(abs(r["chg24h_pct"] or 0), (end[r["symbol"]] / r["price"] - 1) * 100, r["symbol"])
                         for r in start if r["price"] and r["symbol"] in end]
        pool = pools[b0]
        p24 = _price_near(store, c["symbol"], c["opened_ms"] + 24 * 3600000)
        if p24 is None or len(pool) < 20:
            ops.append((c["card_id"], c["symbol"], c["opened_ms"], "unresolved", None, None, len(pool), now_ms))
            continue
        own = next((abs(r["chg24h_pct"] or 0) for r in store.read(
            "SELECT chg24h_pct FROM universe_obs WHERE bucket_ms=? AND symbol=?", (b0, c["symbol"]))), None)
        others = [x for x in pool if x[2] != c["symbol"]]
        if own is None:
            cell = others
        else:
            k = max(1, len(others) // 10)
            cell = sorted(others, key=lambda x: (abs(x[0] - own), x[2]))[:k]
        base = {str(int(m)): [sum(1 for _, r, _s in cell if r >= m) / len(cell),
                              sum(1 for _, r, _s in cell if r <= -m) / len(cell)] for m in PROOF_MOVES}
        ops.append((c["card_id"], c["symbol"], c["opened_ms"], "resolved", (p24 / c["open_price"] - 1) * 100,
                    json.dumps(base), len(cell), now_ms))
    if ops:
        store.write(lambda con: con.executemany("INSERT OR REPLACE INTO proof_samples VALUES(?,?,?,?,?,?,?,?)", ops))
    return len(ops)


def compute_proof(store: RadarStore, now_ms: int, *, lookback_days: int = 90, move_pct: float = 20.0) -> dict[str, Any]:
    """Aggregate the frozen samples: P(24h up > move) and P(down > move) of cards versus their
    volatility-matched baselines. Read-only; samples are written by the scanner."""
    if move_pct not in PROOF_MOVES:
        raise ValueError(f"move_pct must be one of {PROOF_MOVES}")
    since = now_ms - lookback_days * 86400000
    due = store.read("SELECT COUNT(*) n FROM cards WHERE opened_ms>=? AND opened_ms<=?", (since, now_ms - 24 * 3600000))[0]["n"]
    samples = store.read("SELECT * FROM proof_samples WHERE opened_ms>=? ORDER BY opened_ms", (since,))
    key = str(int(move_pct))
    resolved = unresolved = up_hits = dn_hits = 0
    exp_up = exp_dn = 0.0
    daily: dict[str, dict[str, float]] = {}
    for smp in samples:
        day = datetime.fromtimestamp(smp["opened_ms"] / 1000, UTC).strftime("%Y-%m-%d")
        drow = daily.setdefault(day, {"cards": 0, "resolved": 0, "up": 0, "down": 0, "exp_up": 0.0, "exp_dn": 0.0})
        drow["cards"] += 1
        if smp["status"] != "resolved":
            unresolved += 1
            continue
        e_up, e_dn = json.loads(smp["base_json"])[key]
        r24 = smp["r24"]
        resolved += 1
        up_hits += r24 >= move_pct
        dn_hits += r24 <= -move_pct
        exp_up += e_up
        exp_dn += e_dn
        drow["resolved"] += 1
        drow["up"] += r24 >= move_pct
        drow["down"] += r24 <= -move_pct
        drow["exp_up"] += e_up
        drow["exp_dn"] += e_dn

    def ratio(hit, exp):
        return round(hit / exp, 2) if exp > 0 else None

    def rate(x, n):
        return round(100.0 * x / n, 2) if n else None

    return {
        "lookback_days": lookback_days, "move_pct": move_pct, "cards_total": due, "resolved": resolved,
        "unresolved_no_price": unresolved, "pending": max(0, due - resolved - unresolved),
        "up_rate_pct": rate(up_hits, resolved), "down_rate_pct": rate(dn_hits, resolved),
        "baseline_up_pct": rate(exp_up, resolved), "baseline_down_pct": rate(exp_dn, resolved),
        "up_multiple": ratio(up_hits, exp_up), "down_multiple": ratio(dn_hits, exp_dn),
        "up_pp_vs_vol_matched": round(rate(up_hits, resolved) - rate(exp_up, resolved), 2) if resolved else None,
        "down_pp_vs_vol_matched": round(rate(dn_hits, resolved) - rate(exp_dn, resolved), 2) if resolved else None,
        "daily": [{"day": d, **{k: (round(v, 3) if isinstance(v, float) else v) for k, v in r.items()}}
                  for d, r in sorted(daily.items())],
        "method": ("基準＝開卡當下 15 分鐘桶的全市場點時快照（含之後下市的幣），依開卡前 24h 絕對漲跌幅取最接近的 10% 同波動鄰居；"
                   "滿 24h 由掃描器凍結結果；24h 後無價格的卡計入 unresolved，不從分母靜默剔除；pending＝已滿 24h 但掃描器尚未凍結。"),
    }


# ============================================================================
# Scan orchestration
# ============================================================================

def _bulk_fetch(fetcher: FetcherFn) -> tuple[dict[str, Any], list[str], dict[str, int]]:
    urls = {
        "binance_premium": f"{FAPI}/fapi/v1/premiumIndex",
        "binance_ticker": f"{FAPI}/fapi/v1/ticker/24hr",
        "binance_funding_info": f"{FAPI}/fapi/v1/fundingInfo",
        "bybit_tickers": "https://api.bybit.com/v5/market/tickers?category=linear",
        "okx_oi": "https://www.okx.com/api/v5/public/open-interest?instType=SWAP",
        "cg1": "https://api.coingecko.com/api/v3/coins/markets?vs_currency=usd&order=market_cap_desc&per_page=250&page=1",
        "cg2": "https://api.coingecko.com/api/v3/coins/markets?vs_currency=usd&order=market_cap_desc&per_page=250&page=2",
        "fng": "https://api.alternative.me/fng/?limit=30",
    }
    raw: dict[str, Any] = {}
    errors: list[str] = []
    lat: dict[str, int] = {}

    def one(k, u):
        t0 = time.monotonic()
        try:
            return k, _fetch_json(fetcher, u, timeout=15.0), None, round((time.monotonic() - t0) * 1000)
        except Exception as exc:  # noqa: BLE001 - each source degrades independently
            return k, None, f"{k}:{type(exc).__name__}", round((time.monotonic() - t0) * 1000)

    with ThreadPoolExecutor(max_workers=6) as pool:
        for k, data, err, ms in pool.map(lambda kv: one(*kv), urls.items()):
            lat[k] = ms
            if err:
                errors.append(err)
            else:
                raw[k] = data
    raw["coingecko"] = [raw.pop("cg1", None) or [], raw.pop("cg2", None) or []]
    return raw, errors, lat


def _deep_fetch(fetcher: FetcherFn, sym: str, *, with_funding: bool, with_4h: bool) -> dict[str, Any]:
    q = f"{FAPI}/fapi/v1/klines?symbol={sym}&interval="
    out = {
        "m5": _fetch_json(fetcher, q + "5m&limit=336", timeout=12.0),
        "h1": _fetch_json(fetcher, q + "1h&limit=499", timeout=12.0),
        "d1": _fetch_json(fetcher, q + "1d&limit=70", timeout=12.0),
        "oi5": _fetch_json(fetcher, f"{FAPI}/futures/data/openInterestHist?symbol={sym}&period=5m&limit=300", timeout=12.0),
    }
    if with_funding:
        out["funding"] = _fetch_json(fetcher, f"{FAPI}/fapi/v1/fundingRate?symbol={sym}&limit=200", timeout=12.0)
    if with_4h:
        out["h4"] = _fetch_json(fetcher, q + "4h&limit=420", timeout=12.0)
    return out


def analyse_deep(sym: str, row: dict[str, Any], raw: dict[str, Any], now: datetime, btc: dict[str, Any] | None,
                 last_scan_ms: int | None) -> dict[str, Any]:
    m5 = kline_bars(raw.get("m5"))
    h1 = kline_bars(raw.get("h1"))
    d1 = kline_bars(raw.get("d1"))
    oi5 = raw.get("oi5") if isinstance(raw.get("oi5"), list) else []
    price = m5[-1]["c"] if m5 else row["price"]
    m15 = aggregate(m5, 3)
    h4 = aggregate(h1, 4)
    flows = window_flows(m5, oi5)
    trend = {"15m": trend_score(m15), "1h": trend_score(h1), "4h": trend_score(h4), "1d": trend_score(d1)}
    h1_rets = [b["c"] / a["c"] - 1 for a, b in zip(h1[-169:], h1[-168:], strict=False) if a["c"] > 0]
    atr = _atr(d1, 14)
    atr_pct = (atr[-1] / d1[-1]["c"] * 100) if d1 and atr and atr[-1] else None
    closes_1h = [b["c"] for b in h1]
    bb_widths = []
    for i in range(20, len(closes_1h) + 1):
        w = closes_1h[i - 20:i]
        mu = statistics.fmean(w)
        bb_widths.append(4 * statistics.pstdev(w) / mu if mu else 0)
    squeeze = bool(bb_widths) and bb_widths[-1] <= _percentile(sorted(bb_widths), 0.2)
    last7 = h1[-168:]
    d: dict[str, Any] = {
        "symbol": sym, "price": price, "chg24h_pct": row["chg24h_pct"], "funding_apr": row["funding_apr"],
        "flows": flows, "trend": trend, "atr_pct": round(atr_pct, 3) if atr_pct else None,
        "key_levels": key_levels(d1, price, now), "bb_squeeze": squeeze,
        "dist_7d_high_pct": round(_pct(price, max(b["h"] for b in last7)), 3) if last7 else None,
        "dist_7d_low_pct": round(_pct(price, min(b["l"] for b in last7)), 3) if last7 else None,
        "h1_rets": h1_rets,
    }
    since = [b for b in m5 if last_scan_ms is None or b["t"] + 300000 > last_scan_ms]
    d["high_since"] = max((b["h"] for b in since), default=price)
    d["low_since"] = min((b["l"] for b in since), default=price)
    d["anomaly"] = anomaly_probe(m5, oi5)
    direction = d["anomaly"].get("direction", 1)
    d["stage_dir"] = direction
    d["stage_ok"] = {"15m": stage_check(m15[:-1], direction), "1h": stage_check(h1[:-1], direction),
                     "4h": stage_check(h4[:-1], direction)}
    d["smf"] = smf_score(flows, row["funding_apr"])
    d["grade"] = grade_of(d["smf"])
    d["patterns"] = pattern_tags(d)
    if btc is not None and sym != "BTC":
        rs = row["chg24h_pct"] - btc["chg24h_pct"]
        corr = _corr(h1_rets, btc.get("h1_rets", []))
        desync = [tf for tf, v in trend.items() if v is not None and btc["trend"].get(tf) is not None
                  and abs(v) >= 50 and abs(btc["trend"][tf]) >= 50 and (v > 0) != (btc["trend"][tf] > 0)]
        d["vs_btc"] = {"rs_24h_pp": round(rs, 2), "corr_1h_7d": round(corr, 3) if corr is not None else None,
                       "desync_tfs": desync,
                       "independent": ("強" if rs > 3 else "弱" if rs < -3 else None) if corr is not None and corr < 0.5 else None}
    lights = {
        "funding_extreme": abs(row["funding_apr"]) >= 100,
        "oi_spike_1h": abs(flows["1h"].get("oi_chg_pct") or 0) >= 5,
        "volume_spike_1h": d.get("vol_ratio_1h", 0) >= 3,
        "taker_imbalance_1h": abs((flows["1h"].get("net_taker_usd") or 0) / (flows["1h"].get("quote_vol_usd") or 1)) >= 0.2,
        "key_level_touch": (d["key_levels"].get("nearest") or {}).get("within") in ("±0.25%", "±0.5%"),
        "desync_btc": bool((d.get("vs_btc") or {}).get("desync_tfs")),
        "high_oi_water": bool(row.get("above_p90")),
    }
    d["lights"] = [k for k, v in lights.items() if v]
    d["resonance"] = len(d["lights"])
    return d


def _apr_7d_from_history(rows: list[dict[str, Any]], now_ms: int) -> float | None:
    vals = [_safe_float(r.get("fundingRate")) for r in rows or [] if int(r.get("fundingTime", 0)) >= now_ms - 7 * 86400000]
    if len(vals) < 3:
        return None
    return sum(vals) * 365.0 / 7.0 * 100.0


def run_scan(store: RadarStore, *, fetcher: FetcherFn = default_http_fetch, deep_n: int = 60,
             now: datetime | None = None, max_workers: int = 4) -> dict[str, Any]:
    t0 = time.monotonic()
    now = now or datetime.now(UTC)
    now_ms = int(now.timestamp() * 1000)
    bucket = now_ms - now_ms % BUCKET_MS
    raw, errors, latency = _bulk_fetch(fetcher)
    uni = build_universe(raw)
    if not uni:
        payload = {"status": "degraded", "errors": errors or ["empty_universe"], "scanned_at": now.isoformat()}
        store.write(lambda c: c.execute("INSERT INTO scans(ts_ms, universe_n, deep_n, latency_ms, errors_json, payload_json)"
                                        " VALUES(?,?,?,?,?,?)", (now_ms, 0, 0, 0, json.dumps(errors), json.dumps(payload))))
        return payload
    last_scan = store.read("SELECT ts_ms FROM scans ORDER BY ts_ms DESC LIMIT 1")
    last_scan_ms = last_scan[0]["ts_ms"] if last_scan else None
    prev7 = {r["symbol"]: dict(r) for r in store.read(
        "SELECT symbol, price, oi_usd FROM universe_obs WHERE bucket_ms=(SELECT MAX(bucket_ms) FROM universe_obs WHERE bucket_ms<=?)",
        (bucket - 7 * 86400000,))}
    water = oi_water(uni, prev7)
    for r in water["rows"]:
        uni[r["symbol"]]["above_p90"] = r["above_p90"]
    deep_syms = [r for r in sorted((r for r in uni.values() if r.get("binance")), key=lambda r: -r["qv24h"])][:deep_n]
    for must in MAJOR_BASKET:
        if must in uni and uni[must].get("binance") and uni[must] not in deep_syms:
            deep_syms.append(uni[must])
    last_liq = int(store.kv_get("liq_bar_ms") or 0)
    cur_4h = now_ms - now_ms % (4 * 3600000)
    with_4h = cur_4h > last_liq
    deep_raw: dict[str, dict[str, Any]] = {}

    def fetch_one(r):
        try:
            return r["symbol"], _deep_fetch(fetcher, r["binance"], with_funding=True, with_4h=with_4h), None
        except Exception as exc:  # noqa: BLE001
            return r["symbol"], None, f"deep:{r['binance']}:{type(exc).__name__}"

    t_deep = time.monotonic()
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        for sym, data, err in pool.map(fetch_one, deep_syms):
            if err:
                errors.append(err)
            elif data:
                deep_raw[sym] = data
    latency["deep_total"] = round((time.monotonic() - t_deep) * 1000)
    apr7: dict[str, tuple[float, str]] = {}
    for sym, data in deep_raw.items():
        v = _apr_7d_from_history(data.get("funding") or [], now_ms)
        if v is not None:
            apr7[sym] = (v, "binance_history")
    hist = store.read("SELECT symbol, AVG(funding_apr) a, COUNT(*) n, MIN(bucket_ms) m FROM universe_obs "
                      "WHERE bucket_ms>=? GROUP BY symbol", (now_ms - 7 * 86400000,))
    for r in hist:
        if r["symbol"] not in apr7 and r["n"] >= 12 and r["m"] <= now_ms - 3 * 86400000:
            apr7[r["symbol"]] = (r["a"], "sqlite_snapshots")
    btc = analyse_deep("BTC", uni["BTC"], deep_raw["BTC"], now, None, last_scan_ms) if "BTC" in deep_raw else None
    deep: dict[str, dict[str, Any]] = {}
    for sym, data in deep_raw.items():
        try:
            deep[sym] = btc if sym == "BTC" and btc else analyse_deep(sym, uni[sym], data, now, btc, last_scan_ms)
        except Exception as exc:  # noqa: BLE001 - one malformed symbol must not sink the scan
            errors.append(f"analyse:{sym}:{type(exc).__name__}")
    m15 = {s: aggregate(kline_bars(deep_raw[s]["m5"]), 3)[:-1] for s in deep_raw}
    reg_rows = regime_series(m15)
    if reg_rows:
        store.write(lambda c: c.executemany("INSERT OR REPLACE INTO regime VALUES(?,?,?,?,?)",
                                            [(r["bucket_ms"], r["major"], r["alt"], r["context"], r["state"]) for r in reg_rows]))
    regime_now = reg_rows[-1]["state"] if reg_rows else None
    liq = None
    if with_4h:
        liq = compute_liq_panel({s: kline_bars(v.get("h4"))[:-1] for s, v in deep_raw.items() if v.get("h4")})
        store.save_ext("liq_4h", liq, ts_ms=now_ms)
        store.kv_set("liq_bar_ms", str(cur_4h))
    obs = [(bucket, r["symbol"], r["price"], r["chg24h_pct"], r["funding_apr"], r.get("oi_usd"), r.get("mcap_usd"), r["qv24h"])
           for r in uni.values()]
    store.write(lambda c: c.executemany("INSERT OR REPLACE INTO universe_obs VALUES(?,?,?,?,?,?,?,?)", obs))
    card_stats = advance_cards(store, deep, now_ms, regime_now)
    pm = update_postmortems(store, now_ms)
    proof_frozen = resolve_proof_samples(store, now_ms)
    fng = (raw.get("fng") or {}).get("data") or []
    matrix = []
    for sym, d in deep.items():
        matrix.append({
            "symbol": sym, "price": d["price"], "chg24h_pct": round(d["chg24h_pct"], 2), "funding_apr": round(d["funding_apr"], 2),
            "smf": d["smf"], "grade": d["grade"], "patterns": d["patterns"], "lights": d["lights"], "resonance": d["resonance"],
            "trend": d["trend"], "vs_btc": d.get("vs_btc"), "flows": d["flows"], "key_levels": d["key_levels"],
            "atr_pct": d["atr_pct"], "anomaly_z": d["anomaly"].get("z"),
        })
    matrix.sort(key=lambda r: (-r["resonance"], -abs(r["smf"])))
    payload = {
        "status": "ok" if not errors else "partial", "scanned_at": now.isoformat(), "bucket_ms": bucket,
        "universe_n": len(uni), "deep_n": len(deep),
        "regime": {"now": reg_rows[-1] if reg_rows else None, "segments_24h": merge_segments(reg_rows[-96:])},
        "fear_greed": [{"value": int(_safe_float(f.get("value"))), "label": f.get("value_classification"),
                        "ts": int(_safe_float(f.get("timestamp")))} for f in fng[:30]],
        "funding": funding_spectrum(uni, apr7),
        "oi_water": water,
        "matrix": matrix,
        "desync": [{"symbol": r["symbol"], **(r["vs_btc"] or {})} for r in matrix
                   if r.get("vs_btc") and (r["vs_btc"].get("independent") or r["vs_btc"].get("desync_tfs"))],
        "cards": card_stats, "postmortems_updated": pm, "proof_samples_frozen": proof_frozen,
        "liq_4h_updated": bool(liq),
        "latency_ms": latency, "errors": errors,
        "methodology": {
            "regime": "15 分鐘桶；主流＝BTC/ETH 1 小時報酬除以自身 28h 標準差的 tanh 分數；山寨＝漲跌廣度與中位 z 各半；context＝前 16 桶平均。",
            "smf": "SMF＝35% tanh(4h 主動淨額/成交額×8)＋25% 同 24h＋25% tanh(4h OI 變化/4)×價格方向＋15% tanh(-費率年化/50)；S>=50、A>=20、B>-20、C>-50、D 其餘。",
            "cards": "最後一根已收 5m 的價格 z>=3 且價、量(>=4 倍中位)、主動淨額 z、OI 變化 z 四項至少三項偏離即開卡；15m/1h/4h 報酬 z>=2 同向升級；"
                     "退場＝反向回撤達 clamp(2×日 ATR%, 8%, 22%)（大盤逆向時 ×0.75）、自開卡逆向 20% 硬底、72h 未升級逾時。",
            "coverage": "資金費率／OI／24h 統計涵蓋全市場；K 線類矩陣只涵蓋成交額前 deep_n 檔。",
        },
    }
    latency["total"] = round((time.monotonic() - t0) * 1000)
    store.write(lambda c: c.execute("INSERT INTO scans(ts_ms, universe_n, deep_n, latency_ms, errors_json, payload_json)"
                                    " VALUES(?,?,?,?,?,?)", (now_ms, len(uni), len(deep), latency["total"], json.dumps(errors),
                                                             json.dumps(payload, ensure_ascii=False))))
    store.prune(now_ms)
    return payload


def compute_liq_panel(h4_by_symbol: dict[str, list[dict[str, float]]]) -> dict[str, Any]:
    stretch = {s: liq_stretch_series(b) for s, b in h4_by_symbol.items()}
    by_t: dict[int, list[float]] = {}
    for s, bars in h4_by_symbol.items():
        for b, v in zip(bars, stretch[s], strict=True):
            if v is not None:
                by_t.setdefault(b["t"], []).append(v)
    mkt = {t: statistics.median(v) for t, v in by_t.items() if len(v) >= 5}
    rows, events = [], []
    for s, bars in h4_by_symbol.items():
        if not bars or stretch[s][-1] is None:
            continue
        sig = liq_signals(bars, stretch[s], [mkt.get(b["t"]) for b in bars])
        for kind in ("buy", "sell"):
            for i in sig[kind]:
                if i >= len(bars) - 12:  # last 2 days of 4H bars
                    events.append({"symbol": s, "kind": kind, "bar_ms": bars[i]["t"], "close": bars[i]["c"],
                                   "stretch": round(stretch[s][i], 3)})
        rows.append({"symbol": s, "stretch": round(stretch[s][-1], 3), "state": liq_state(stretch[s][-1]),
                     "bar_ms": bars[-1]["t"]})
    last_t = max(mkt) if mkt else None
    return {"market_stretch": round(mkt[last_t], 3) if last_t else None, "market_bar_ms": last_t,
            "rows": sorted(rows, key=lambda r: r["stretch"]), "recent_signals": sorted(events, key=lambda e: -e["bar_ms"]),
            "definition": f"拉伸＝(收盤−EMA20)+(收盤−EMA50)+(收盤−EMA200) 除以 3×ATR14，加 0.5×主動買賣流 z；<=-{LIQ_HI} 金、>=+{LIQ_HI} 紅；"
                          f"連 {LIQ_RUN} 金轉灰且大盤中位拉伸由負轉升＝▲綠，連 {LIQ_RUN} 紅轉灰且大盤由正轉降＝▼紫。",
            "evidence": "樣本外與置換檢定結論見 docs 與 status 報告；未過關前僅供觀測，不得當交易訊號。"}


# ============================================================================
# Read helpers for the API
# ============================================================================

def latest_payload(store: RadarStore) -> dict[str, Any] | None:
    rows = store.read("SELECT payload_json FROM scans WHERE payload_json IS NOT NULL ORDER BY ts_ms DESC LIMIT 1")
    return json.loads(rows[0]["payload_json"]) if rows else None


def regime_timeline(store: RadarStore, *, hours: int = 24) -> dict[str, Any]:
    rows = [dict(r) for r in store.read("SELECT * FROM regime WHERE bucket_ms>=? ORDER BY bucket_ms",
                                         (int(time.time() * 1000) - hours * 3600000,))]
    return {"hours": hours, "buckets": rows, "segments": merge_segments(rows), "states": list(STATES)}


def list_cards(store: RadarStore, *, state: str = "open", limit: int = 100) -> list[dict[str, Any]]:
    cond = "c.closed_ms IS NULL" if state == "open" else "c.closed_ms IS NOT NULL"
    rows = store.read(f"SELECT c.*, p.ret_1h, p.ret_4h, p.ret_24h, p.ret_7d, p.mfe_pct, p.mae_pct, p.exit_ret_pct, p.outcome "
                      f"FROM cards c LEFT JOIN card_postmortem p ON p.card_id=c.card_id WHERE {cond} "
                      f"ORDER BY c.opened_ms DESC LIMIT ?", (limit,))
    out = []
    for r in rows:
        d = dict(r)
        d["stage_times"] = json.loads(d.pop("stage_times_json") or "{}")
        d["signals"] = json.loads(d.pop("signals_json") or "{}")
        out.append(d)
    return out


def _emit(log_path: str | None, obj: dict[str, Any]) -> None:
    """One JSON line per event; to a size-capped file when run windowless (pythonw has no console)."""
    line = json.dumps(obj, ensure_ascii=False, default=str)
    if not log_path:
        print(line, flush=True)
        return
    path = Path(log_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.stat().st_size > 5 * 1024 * 1024:
        path.replace(path.with_name(path.name + ".1"))
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


TASK_NAME = "CatOS-IntelRadar-Scan-5m"


def build_install_task_ps(repo: Path, *, task_name: str = TASK_NAME, logon_type: str = "interactive",
                          interval_minutes: int = 5) -> str:
    """One-line PowerShell that registers the windowless scanner task (same pattern as the soak guard).
    interactive = runs while the user is logged on (no admin needed); s4u = also when logged off (needs UAC to
    register). Both run at RunLevel Limited: the repo is writable without elevation, so an elevated task would
    hand admin rights to anything that can edit these files."""
    if logon_type not in ("interactive", "s4u"):
        raise ValueError(f"unsupported logon_type: {logon_type}")
    mins = max(1, min(60, int(interval_minutes)))
    repo_s = str(Path(repo).resolve()).replace("'", "''")
    pyw = str(Path(repo).resolve() / ".venv" / "Scripts" / "pythonw.exe").replace("'", "''")
    tn = task_name.replace("'", "''")
    first = "New-ScheduledTaskTrigger -AtStartup" if logon_type == "s4u" else "New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME"
    principal = ("-LogonType S4U -RunLevel Limited" if logon_type == "s4u" else "-LogonType Interactive -RunLevel Limited")
    return (
        "$ErrorActionPreference = 'Stop'; "
        f"$a = New-ScheduledTaskAction -Execute '{pyw}' "
        rf"-Argument '-B -m catos.intel_radar scan --log outputs\intel-radar\scan.log' -WorkingDirectory '{repo_s}'; "
        f"$t1 = {first}; "
        "$t2 = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) "
        f"-RepetitionInterval (New-TimeSpan -Minutes {mins}) -RepetitionDuration (New-TimeSpan -Days 3650); "
        f"$p = New-ScheduledTaskPrincipal -UserId $env:USERNAME {principal}; "
        "$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable "
        "-MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 10); "
        f"Register-ScheduledTask -TaskName '{tn}' -Action $a -Trigger @($t1, $t2) -Principal $p -Settings $s -Force | Out-Null; "
        f"$i = Get-ScheduledTask -TaskName '{tn}'; Write-Output ($i.TaskName + '|' + $i.Principal.LogonType + '|' + $i.State)"
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="CatOS intel radar scanner (separate process; public read-only APIs)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan")
    s.add_argument("--db", default=str(DEFAULT_DB))
    s.add_argument("--deep", type=int, default=60)
    s.add_argument("--loop", action="store_true")
    s.add_argument("--interval", type=int, default=300)
    s.add_argument("--no-ext", action="store_true", help="skip options lab + Mountain Capital sources")
    s.add_argument("--log", default=None, help="append JSON lines here instead of stdout (5 MB rotation)")
    it = sub.add_parser("install-task", help="register the windowless 5-minute Windows Scheduled Task and exit")
    it.add_argument("--logon-type", choices=("interactive", "s4u"), default="interactive")
    it.add_argument("--interval-minutes", type=int, default=5)
    it.add_argument("--task-name", default=TASK_NAME)
    args = ap.parse_args(argv)
    if args.cmd == "install-task":
        import subprocess

        cmd = build_install_task_ps(ROOT, task_name=args.task_name, logon_type=args.logon_type,
                                    interval_minutes=args.interval_minutes)
        out = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", cmd],
                             capture_output=True, text=True, check=False)
        print((out.stdout or "").strip() or (out.stderr or "").strip()[-2000:])
        return out.returncode
    store = RadarStore(args.db)
    while True:
        t0 = time.monotonic()
        code = 0
        try:
            res = run_scan(store, deep_n=args.deep)
            event: dict[str, Any] = {"scanned_at": res.get("scanned_at"), "status": res.get("status"),
                                     "universe_n": res.get("universe_n"), "deep_n": res.get("deep_n"),
                                     "cards": res.get("cards"), "errors": res.get("errors", [])[:10]}
            if not args.no_ext:
                from catos.intel_sources_ext import collect_ext

                ext = collect_ext(store)
                event["ext"] = {k: v.get("status") for k, v in ext.items()}
            event["wall_s"] = round(time.monotonic() - t0, 1)
            _emit(args.log, event)
        except Exception as exc:  # noqa: BLE001 - a scheduled scan must log its failure, not vanish
            import traceback

            code = 1
            _emit(args.log, {"at": datetime.now(UTC).isoformat(), "fatal": type(exc).__name__,
                             "traceback": traceback.format_exc()[-4000:]})
        if not args.loop:
            return code
        time.sleep(max(30.0, args.interval - (time.monotonic() - t0)))


if __name__ == "__main__":
    sys.exit(main())
