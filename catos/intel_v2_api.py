"""`/api/intel-v2/*` read-only routes for the radar, options lab and Mountain Capital sources.

Radar / cards / proof / LIQ / stored option snapshots are read from the radar's own SQLite file,
written by the separate scanner process (`python -m catos.intel_radar scan --loop`). A few
on-demand tools (order-book depth, Binance positioning, live option recompute, payoff) call public
APIs with a short TTL cache. Nothing here imports `catos_lite` or touches its lock.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Query

from catos.intel_radar import (
    DEFAULT_DB,
    RadarStore,
    compute_proof,
    latest_payload,
    list_cards,
    regime_timeline,
)
from catos.live_intel import FetcherFn, default_http_fetch, fetch_hyperliquid_live
from catos.options_lab import (
    build_future_map,
    delta_hedge,
    fetch_depth_table,
    fetch_options_lab,
    fetch_positioning,
    greeks_surface,
    parse_chain,
    parse_legs,
    payoff_at_expiry,
)

SCANNER_HINT = "python -m catos.intel_radar scan --once（或 --loop）"


class _Ttl:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._d: dict[str, tuple[float, Any]] = {}

    def get(self, key: str, ttl: float) -> Any | None:
        with self._lock:
            hit = self._d.get(key)
        return hit[1] if hit and time.monotonic() - hit[0] <= ttl else None

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            self._d[key] = (time.monotonic(), value)


def _cur(currency: str) -> str:
    c = currency.upper()
    if c not in ("BTC", "ETH"):
        raise HTTPException(422, "currency_must_be_BTC_or_ETH")
    return c


def mount_intel_v2(app, *, db_path: Path | str | None = None, fetcher: FetcherFn = default_http_fetch):
    store_holder: dict[str, RadarStore] = {}
    cache = _Ttl()
    path = Path(db_path) if db_path is not None else DEFAULT_DB

    def store() -> RadarStore:
        if "s" not in store_holder:
            store_holder["s"] = RadarStore(path)
        return store_holder["s"]

    def no_snapshot(name: str) -> dict[str, Any]:
        return {"state": "no_snapshot", "section": name, "hint": SCANNER_HINT}

    @app.get("/api/intel-v2/status")
    def status():
        rows = store().read("SELECT ts_ms, universe_n, deep_n, latency_ms, errors_json FROM scans ORDER BY ts_ms DESC LIMIT 1")
        ext = {r["source"]: r["ts"] for r in store().read("SELECT source, MAX(ts_ms) ts FROM ext_snapshots GROUP BY source")}
        last = dict(rows[0]) if rows else None
        if last:
            last["errors"] = json.loads(last.pop("errors_json") or "[]")
            last["age_s"] = round(time.time() - last["ts_ms"] / 1000)
        return {"contract": "catos.intel-v2.v1", "db": str(path), "last_scan": last, "ext_last_ms": ext,
                "scanner": SCANNER_HINT, "observed_at": datetime.now(UTC).isoformat()}

    @app.get("/api/intel-v2/radar")
    def radar(section: str | None = Query(None)):
        p = latest_payload(store())
        if p is None:
            return no_snapshot("radar")
        if section:
            if section not in p:
                raise HTTPException(404, "unknown_section")
            return {"scanned_at": p.get("scanned_at"), section: p[section]}
        return p

    @app.get("/api/intel-v2/regime")
    def regime(hours: int = Query(24, ge=1, le=24 * 14)):
        return regime_timeline(store(), hours=hours)

    @app.get("/api/intel-v2/cards")
    def cards(state: str = Query("open", pattern="^(open|closed)$"), limit: int = Query(100, ge=1, le=500)):
        return {"state": state, "items": list_cards(store(), state=state, limit=limit)}

    @app.get("/api/intel-v2/proof")
    def proof(days: int = Query(90, ge=1, le=365), move_pct: float = Query(20.0)):
        try:
            return compute_proof(store(), int(time.time() * 1000), lookback_days=days, move_pct=move_pct)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @app.get("/api/intel-v2/liq")
    def liq():
        return store().latest_ext("liq_4h") or no_snapshot("liq_4h")

    @app.get("/api/intel-v2/options/{currency}")
    def options(currency: str, live: bool = Query(False)):
        cur = _cur(currency)
        if live:
            hit = cache.get(f"opt:{cur}", 90.0)
            if hit is None:
                hit, rows = fetch_options_lab(cur, fetcher=fetcher)
                cache.set(f"opt:{cur}", hit)
                cache.set(f"chain:{cur}", rows)
            return hit
        return store().latest_ext(f"options_{cur}") or no_snapshot(f"options_{cur}")

    @app.get("/api/intel-v2/options/{currency}/history")
    def option_history(currency: str, days: int = Query(30, ge=1, le=400)):
        cur = _cur(currency)
        rows = store().ext_history(f"options_hist_{cur}", since_ms=int(time.time() * 1000) - days * 86400000)
        return {"currency": cur, "days": days, "items": [{"ts_ms": ts, **p} for ts, p in rows]}

    @app.get("/api/intel-v2/options/{currency}/reports")
    def option_reports(currency: str, limit: int = Query(9, ge=1, le=90)):
        cur = _cur(currency)
        rows = store().read("SELECT payload_json FROM ext_snapshots WHERE source=? ORDER BY ts_ms DESC LIMIT ?",
                            (f"options_report_{cur}", limit))
        return {"currency": cur, "items": [json.loads(r["payload_json"]) for r in rows]}

    def _chain(cur: str):
        rows = cache.get(f"chain:{cur}", 900.0)
        if rows is None:
            raw = store().kv_get(f"options_chain_{cur}")
            rows = json.loads(raw) if raw else None
        if not rows:
            raise HTTPException(409, "no_chain_snapshot: run the scanner or call /options/{currency}?live=true first")
        chain = parse_chain(rows, datetime.now(UTC))
        if not chain:
            raise HTTPException(409, "chain_expired")
        spot = sorted(o["fwd"] for o in chain if o["t"] == min(x["t"] for x in chain))
        return chain, spot[len(spot) // 2]

    @app.get("/api/intel-v2/options/{currency}/surface")
    def surface(currency: str, greek: str = Query("gamma", pattern="^(delta|gamma|vanna|charm|volga)$"),
                iv_shift: float = Query(0.0, ge=-2.0, le=2.0)):
        chain, spot = _chain(_cur(currency))
        out = greeks_surface(chain, spot, greek=greek, iv_shift_pts=iv_shift)
        out["spot"] = round(spot, 2)
        return out

    @app.get("/api/intel-v2/options/{currency}/stress")
    def stress(currency: str, greek: str = Query("gamma", pattern="^(delta|gamma|vanna|charm|volga)$")):
        chain, spot = _chain(_cur(currency))
        return {"spot": round(spot, 2), "greek": greek,
                "shifts": [greeks_surface(chain, spot, greek=greek, iv_shift_pts=s, day_offsets=[0]) | {"iv_shift_pts": s}
                           for s in (-2.0, -1.0, 0.0, 1.0, 2.0)]}

    @app.get("/api/intel-v2/options/{currency}/future-map")
    def future_map(
        currency: str,
        live: bool = Query(False),
        touch_tol_pct: float = Query(0.35, gt=0.01, le=5.0),
    ):
        cur = _cur(currency)
        if live:
            hit = cache.get(f"opt:{cur}", 90.0)
            if hit is None:
                hit, rows = fetch_options_lab(cur, fetcher=fetcher)
                cache.set(f"opt:{cur}", hit)
                cache.set(f"chain:{cur}", rows)
            if abs(touch_tol_pct - 0.35) < 1e-9 and isinstance(hit.get("future_map"), dict):
                return {"currency": cur, **hit["future_map"]}
        snap = store().latest_ext(f"options_{cur}") if not live else None
        if snap and abs(touch_tol_pct - 0.35) < 1e-9 and isinstance(snap.get("future_map"), dict):
            return {"currency": cur, **snap["future_map"]}
        chain, spot = _chain(cur)
        obs_rows = store().read(
            "SELECT price FROM universe_obs WHERE symbol=? AND price>0 ORDER BY bucket_ms DESC LIMIT 672",
            (cur,),
        )
        price_hist = [float(r["price"]) for r in reversed(obs_rows)] if obs_rows else [spot]
        fmap = build_future_map(chain, spot, price_history=price_hist, touch_tol_pct=touch_tol_pct)
        return {"currency": cur, **fmap}

    @app.get("/api/intel-v2/options/{currency}/payoff")
    def payoff(currency: str, legs: str = Query(..., max_length=400), iv: float = Query(55.0, gt=1, lt=400),
               days: float = Query(7.0, gt=0, le=730), span_pct: float = Query(20.0, gt=1, le=80)):
        cur = _cur(currency)
        parsed = parse_legs(legs)
        if not parsed:
            raise HTTPException(422, "legs_format: C|P|F:strike:qty:premium, comma separated")
        try:
            _chain_rows, spot = _chain(cur)
        except HTTPException:
            spot = next((leg["strike"] for leg in parsed if leg["type"] != "F" and leg["strike"] > 0), parsed[0]["premium"])
        grid = [spot * (1 - span_pct / 100 + 2 * span_pct / 100 * i / 40) for i in range(41)]
        return {"currency": cur, "spot": round(spot, 2), "legs": parsed, "payoff": payoff_at_expiry(parsed, grid),
                "hedge": delta_hedge(parsed, spot, days / 365.0, iv / 100.0)}

    @app.get("/api/intel-v2/depth/{base}")
    def depth(base: str, pct: float = Query(2.0, gt=0.1, le=5.0)):
        b = base.upper()
        if not b.isalnum() or len(b) > 12:
            raise HTTPException(422, "bad_base")
        key = f"depth:{b}:{pct}"
        hit = cache.get(key, 30.0)
        if hit is None:
            hit = fetch_depth_table(b, fetcher=fetcher, pct=pct)
            cache.set(key, hit)
        return hit

    @app.get("/api/intel-v2/positioning/{base}")
    def positioning(base: str, period: str = Query("1h"), interval: str = Query("5m", pattern="^(1m|5m|15m|1h|4h)$")):
        b = base.upper()
        if not b.isalnum() or len(b) > 12:
            raise HTTPException(422, "bad_base")
        key = f"pos:{b}:{period}:{interval}"
        hit = cache.get(key, 60.0)
        if hit is None:
            hit = fetch_positioning(b, fetcher=fetcher, period=period, interval=interval)
            cache.set(key, hit)
        return hit

    @app.get("/api/intel-v2/hyperliquid")
    def hyperliquid(market: bool = Query(True)):
        return {"cohorts": store().latest_ext("hl_cohorts") or no_snapshot("hl_cohorts"),
                "market": fetch_hyperliquid_live(fetcher=fetcher) if market else None}

    @app.get("/api/intel-v2/whales")
    def whales():
        return store().latest_ext("bgeometrics") or no_snapshot("bgeometrics")

    @app.get("/api/intel-v2/etf")
    def etf():
        return store().latest_ext("etf") or no_snapshot("etf")

    return app
