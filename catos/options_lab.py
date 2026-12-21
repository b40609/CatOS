"""BTC / ETH options structure lab (Phase 2 of the Yaozi replacement): pure math + public data.

Data: Deribit public option book (`get_book_summary_by_currency`), DVOL
(`get_volatility_index_data`), the perpetual's hourly chart (`get_tradingview_chart_data`) for
realised volatility, Binance / OKX / Bybit / Coinbase / Kraken public order books and Binance
public long/short ratios + taker klines. No credentials, no orders, no CatOS ledgers.

Conventions (written into every payload's `methodology`):
- Black-76 on each expiry's Deribit forward (`underlying_price`), r = 0, T in years (ACT/365).
- Dealer sign: dealers long calls (+) and short puts (-), the same convention as
  `catos.live_intel.compute_options_gex_payload`, so flip / wall levels stay comparable.
- Charm is d(delta)/d(calendar time), quoted per day. Vanna is d(delta)/d(vol) per 1 vol point.
  Volga is d(vega)/d(vol). Exposures are in USD per the unit named in each surface.
"""

from __future__ import annotations

import math
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from itertools import pairwise
from typing import Any

from catos.live_intel import (
    FetcherFn,
    _fetch_json,
    _parse_deribit_expiry,
    _safe_float,
    default_http_fetch,
)

SQRT_2PI = math.sqrt(2.0 * math.pi)
TENORS = (("1D", 1), ("1W", 7), ("2W", 14), ("1M", 30), ("2M", 60), ("3M", 90), ("6M", 180))
MIN_T = 1.0 / 365.0 / 24.0  # one hour floor keeps d1 finite at expiry


def _pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / SQRT_2PI


def _cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


# ============================================================================
# Black-76 pricing and analytic Greeks (first and second order)
# ============================================================================

def bs_price(forward: float, strike: float, t: float, sigma: float, kind: str) -> float:
    if forward <= 0 or strike <= 0:
        return 0.0
    t = max(t, MIN_T)
    if sigma <= 0:
        intrinsic = forward - strike if kind == "C" else strike - forward
        return max(intrinsic, 0.0)
    vs = sigma * math.sqrt(t)
    d1 = (math.log(forward / strike) + 0.5 * sigma * sigma * t) / vs
    d2 = d1 - vs
    if kind == "C":
        return forward * _cdf(d1) - strike * _cdf(d2)
    return strike * _cdf(-d2) - forward * _cdf(-d1)


def bs_greeks(forward: float, strike: float, t: float, sigma: float, kind: str) -> dict[str, float]:
    """Analytic Black-76 Greeks. sigma and t are decimals (0.55 = 55%, years)."""
    zero = {"delta": 0.0, "gamma": 0.0, "vega": 0.0, "vanna": 0.0, "charm": 0.0, "volga": 0.0}
    if forward <= 0 or strike <= 0 or sigma <= 1e-6:
        return zero
    t = max(t, MIN_T)
    sqrt_t = math.sqrt(t)
    vs = sigma * sqrt_t
    d1 = (math.log(forward / strike) + 0.5 * sigma * sigma * t) / vs
    d2 = d1 - vs
    n1 = _pdf(d1)
    delta = _cdf(d1) if kind == "C" else _cdf(d1) - 1.0
    gamma = n1 / (forward * vs)
    vega = forward * n1 * sqrt_t
    vanna = -n1 * d2 / sigma            # d(delta)/d(sigma), identical for calls and puts
    charm = n1 * d2 / (2.0 * t)          # d(delta)/d(calendar time) = -d(delta)/dT, per year
    volga = vega * d1 * d2 / sigma       # d(vega)/d(sigma)
    return {"delta": delta, "gamma": gamma, "vega": vega, "vanna": vanna, "charm": charm, "volga": volga}


def implied_vol(price: float, forward: float, strike: float, t: float, kind: str) -> float | None:
    lo, hi = 1e-4, 5.0
    if price <= 0 or bs_price(forward, strike, t, hi, kind) < price:
        return None
    for _ in range(100):
        mid = 0.5 * (lo + hi)
        if bs_price(forward, strike, t, mid, kind) > price:
            hi = mid
        else:
            lo = mid
        if hi - lo < 1e-7:
            break
    return 0.5 * (lo + hi)


# ============================================================================
# Chain parsing, smiles and constant-maturity term structure
# ============================================================================

def parse_chain(rows: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    chain = []
    for row in rows or []:
        parts = str(row.get("instrument_name") or "").split("-")
        if len(parts) != 4 or parts[3] not in ("C", "P"):
            continue
        exp = _parse_deribit_expiry(parts[1])
        if exp is None:
            continue
        t = (exp - now).total_seconds() / (365.0 * 86400.0)
        if t <= 0:
            continue
        strike = _safe_float(parts[2])
        iv = _safe_float(row.get("mark_iv")) / 100.0
        fwd = _safe_float(row.get("underlying_price")) or _safe_float(row.get("estimated_delivery_price"))
        if strike <= 0 or fwd <= 0:
            continue
        chain.append({
            "expiry": parts[1], "expiry_dt": exp, "t": t, "strike": strike, "type": parts[3],
            "iv": iv, "fwd": fwd, "oi": _safe_float(row.get("open_interest")),
            "volume_usd": _safe_float(row.get("volume_usd")),
        })
    return chain


def _interp(x: float, xs: list[float], ys: list[float]) -> float | None:
    pts = sorted(zip(xs, ys))
    if not pts:
        return None
    if x <= pts[0][0]:
        return pts[0][1] if len(pts) == 1 or abs(x - pts[0][0]) < 1e-12 else None
    if x >= pts[-1][0]:
        return pts[-1][1] if abs(x - pts[-1][0]) < 1e-12 else None
    for (x0, y0), (x1, y1) in pairwise(pts):
        if x0 <= x <= x1:
            return y0 if x1 == x0 else y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return None


def expiry_smile_metrics(points: list[dict[str, Any]]) -> dict[str, Any] | None:
    """ATM IV, 25-delta call/put IV, risk reversal and butterfly for one expiry (vols in %)."""
    pts = [p for p in points if p["iv"] > 0]
    if len(pts) < 3:
        return None
    fwd = statistics.median(p["fwd"] for p in pts)
    t = pts[0]["t"]
    # Out-of-the-money wing of each side carries the smile.
    otm = [p for p in pts if (p["type"] == "C" and p["strike"] >= fwd) or (p["type"] == "P" and p["strike"] <= fwd)]
    if len(otm) < 3:
        otm = pts
    k_log = [math.log(p["strike"] / fwd) for p in otm]
    atm = _interp(0.0, k_log, [p["iv"] for p in otm])
    calls = [p for p in otm if p["type"] == "C"]
    puts = [p for p in otm if p["type"] == "P"]
    c_d = [bs_greeks(fwd, p["strike"], t, p["iv"], "C")["delta"] for p in calls]
    p_d = [bs_greeks(fwd, p["strike"], t, p["iv"], "P")["delta"] for p in puts]
    iv25c = _interp(0.25, c_d, [p["iv"] for p in calls]) if len(calls) >= 2 else None
    iv25p = _interp(-0.25, p_d, [p["iv"] for p in puts]) if len(puts) >= 2 else None
    out = {
        "expiry": pts[0]["expiry"], "dte": round(t * 365.0, 3), "t": t, "forward": fwd,
        "atm_iv": round(atm * 100, 3) if atm is not None else None,
        "iv_25c": round(iv25c * 100, 3) if iv25c is not None else None,
        "iv_25p": round(iv25p * 100, 3) if iv25p is not None else None,
        "rr_25": None, "fly_25": None, "strikes": len(pts),
    }
    if iv25c is not None and iv25p is not None:
        out["rr_25"] = round((iv25c - iv25p) * 100, 3)
        if atm is not None:
            out["fly_25"] = round(((iv25c + iv25p) / 2.0 - atm) * 100, 3)
    return out


def constant_maturity(expiries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Interpolate ATM IV in total variance and RR / Fly linearly in time to fixed tenors."""
    rows = [e for e in expiries if e.get("atm_iv") is not None]
    rows.sort(key=lambda e: e["t"])
    out = []
    for label, days in TENORS:
        tt = days / 365.0
        rec: dict[str, Any] = {"tenor": label, "days": days, "atm_iv": None, "rr_25": None, "fly_25": None,
                               "extrapolated": False}
        if not rows:
            out.append(rec)
            continue
        if tt <= rows[0]["t"] or tt >= rows[-1]["t"]:
            edge = rows[0] if tt <= rows[0]["t"] else rows[-1]
            rec.update(atm_iv=edge["atm_iv"], rr_25=edge.get("rr_25"), fly_25=edge.get("fly_25"),
                       extrapolated=abs(edge["t"] - tt) > 0.5 / 365.0)
            out.append(rec)
            continue
        for a, b in pairwise(rows):
            if a["t"] <= tt <= b["t"]:
                w = (tt - a["t"]) / (b["t"] - a["t"]) if b["t"] > a["t"] else 0.0
                var = (1 - w) * (a["atm_iv"] / 100) ** 2 * a["t"] + w * (b["atm_iv"] / 100) ** 2 * b["t"]
                rec["atm_iv"] = round(math.sqrt(max(var, 0.0) / tt) * 100, 3)
                for key in ("rr_25", "fly_25"):
                    if a.get(key) is not None and b.get(key) is not None:
                        rec[key] = round((1 - w) * a[key] + w * b[key], 3)
                break
        out.append(rec)
    return out


def realized_vol(closes: list[float], *, periods_per_year: float = 24 * 365.0) -> float | None:
    rets = [math.log(b / a) for a, b in pairwise(closes) if a > 0 and b > 0]
    if len(rets) < 10:
        return None
    return statistics.pstdev(rets) * math.sqrt(periods_per_year) * 100.0


# ============================================================================
# SABR (Hagan 2002 lognormal approximation) and a dependency-free Nelder-Mead fit
# ============================================================================

def sabr_vol(forward: float, strike: float, t: float, alpha: float, beta: float, rho: float, nu: float) -> float:
    if forward <= 0 or strike <= 0 or alpha <= 0:
        return 0.0
    one_b = 1.0 - beta
    fk = forward * strike
    log_fk = math.log(forward / strike)
    fk_pow = fk ** (one_b / 2.0)
    term_t = 1.0 + t * (one_b ** 2 / 24.0 * alpha ** 2 / fk ** one_b
                        + rho * beta * nu * alpha / (4.0 * fk_pow) + (2.0 - 3.0 * rho ** 2) / 24.0 * nu ** 2)
    if abs(log_fk) < 1e-7:
        return alpha / (forward ** one_b) * term_t
    z = nu / alpha * fk_pow * log_fk
    xz = math.log((math.sqrt(1.0 - 2.0 * rho * z + z * z) + z - rho) / (1.0 - rho))
    denom = fk_pow * (1.0 + one_b ** 2 / 24.0 * log_fk ** 2 + one_b ** 4 / 1920.0 * log_fk ** 4)
    return alpha / denom * (z / xz) * term_t


def _nelder_mead(fn, x0: list[float], *, step: float = 0.2, iters: int = 400, tol: float = 1e-10) -> list[float]:
    n = len(x0)
    simplex = [list(x0)] + [[x0[j] + (step if j == i else 0.0) for j in range(n)] for i in range(n)]
    vals = [fn(p) for p in simplex]
    for _ in range(iters):
        order = sorted(range(n + 1), key=lambda i: vals[i])
        simplex = [simplex[i] for i in order]
        vals = [vals[i] for i in order]
        if abs(vals[-1] - vals[0]) < tol:
            break
        centroid = [sum(p[j] for p in simplex[:-1]) / n for j in range(n)]
        refl = [centroid[j] + (centroid[j] - simplex[-1][j]) for j in range(n)]
        fr = fn(refl)
        if fr < vals[0]:
            exp_ = [centroid[j] + 2.0 * (centroid[j] - simplex[-1][j]) for j in range(n)]
            fe = fn(exp_)
            simplex[-1], vals[-1] = (exp_, fe) if fe < fr else (refl, fr)
        elif fr < vals[-2]:
            simplex[-1], vals[-1] = refl, fr
        else:
            con = [centroid[j] + 0.5 * (simplex[-1][j] - centroid[j]) for j in range(n)]
            fc = fn(con)
            if fc < vals[-1]:
                simplex[-1], vals[-1] = con, fc
            else:
                best = simplex[0]
                simplex = [best] + [[best[j] + 0.5 * (p[j] - best[j]) for j in range(n)] for p in simplex[1:]]
                vals = [vals[0]] + [fn(p) for p in simplex[1:]]
    return simplex[min(range(n + 1), key=lambda i: vals[i])]


def fit_sabr(forward: float, t: float, strikes: list[float], ivs: list[float], *, beta: float = 1.0) -> dict[str, Any]:
    """Fit alpha, rho, nu (beta fixed) to market vols (decimals). Returns params and RMSE in vol points."""
    pairs = [(k, v) for k, v in zip(strikes, ivs) if k > 0 and v > 0]
    if len(pairs) < 4 or forward <= 0 or t <= 0:
        return {"ok": False, "reason": "insufficient_points"}
    atm = min(pairs, key=lambda kv: abs(math.log(kv[0] / forward)))[1]

    def unpack(x):
        alpha = math.exp(x[0])
        rho = math.tanh(x[1]) * 0.999
        nu = math.exp(x[2])
        return alpha, rho, nu

    def loss(x):
        alpha, rho, nu = unpack(x)
        err = 0.0
        for k, v in pairs:
            try:
                m = sabr_vol(forward, k, t, alpha, beta, rho, nu)
            except (ValueError, ZeroDivisionError, OverflowError):
                return 1e9
            err += (m - v) ** 2
        return err / len(pairs)

    x0 = [math.log(atm * forward ** (1.0 - beta)), -0.1, math.log(0.8)]
    best = _nelder_mead(loss, x0)
    best = _nelder_mead(loss, best, step=0.05)
    alpha, rho, nu = unpack(best)
    return {"ok": True, "alpha": alpha, "beta": beta, "rho": rho, "nu": nu,
            "rmse_vol_pts": math.sqrt(loss(best)) * 100.0, "points": len(pairs)}


def skew_outliers(expiry_rows: list[dict[str, Any]], *, z_cut: float = 2.0) -> list[dict[str, Any]]:
    """Cross-sectional z-score of RR and Fly across listed expiries (term-structure outliers)."""
    out = []
    for key in ("rr_25", "fly_25", "atm_iv"):
        vals = [(e["expiry"], e[key]) for e in expiry_rows if e.get(key) is not None]
        if len(vals) < 4:
            continue
        mu = statistics.fmean(v for _, v in vals)
        sd = statistics.pstdev(v for _, v in vals)
        for exp, v in vals:
            z = (v - mu) / sd if sd > 1e-9 else 0.0
            if abs(z) >= z_cut:
                out.append({"expiry": exp, "metric": key, "value": v, "z": round(z, 2),
                            "cross_section_mean": round(mu, 3)})
    return sorted(out, key=lambda r: -abs(r["z"]))


# ============================================================================
# Dealer exposure surfaces, gamma profile, max pain
# ============================================================================

_SURFACE_UNITS = {
    "delta": "USD 名義 delta（造市商）",
    "gamma": "USD／現價每變動 1%（GEX）",
    "vanna": "USD delta 變化／IV 每 +1 點",
    "charm": "USD delta 變化／每過 1 天",
    "volga": "USD vega 變化／IV 每 +1 點（每 1 點 vega）",
}


def _exposure(chain, spot: float, *, days_forward: float = 0.0, iv_shift_pts: float = 0.0) -> dict[str, float]:
    tot = dict.fromkeys(_SURFACE_UNITS, 0.0)
    for o in chain:
        if o["oi"] <= 0 or o["iv"] <= 0:
            continue
        t = o["t"] - days_forward / 365.0
        if t <= 0:
            continue
        sigma = max(o["iv"] + iv_shift_pts / 100.0, 0.01)
        fwd = spot * (o["fwd"] / o["spot_ref"]) if o.get("spot_ref") else spot
        g = bs_greeks(fwd, o["strike"], t, sigma, o["type"])
        sign = 1.0 if o["type"] == "C" else -1.0
        q = sign * o["oi"]
        tot["delta"] += q * g["delta"] * spot
        tot["gamma"] += q * g["gamma"] * spot * spot * 0.01
        tot["vanna"] += q * g["vanna"] * spot * 0.01
        tot["charm"] += q * g["charm"] / 365.0 * spot
        tot["volga"] += q * g["volga"] * 0.01 * 0.01
    return tot


def greeks_surface(chain, spot: float, *, greek: str = "gamma", price_pcts=None, day_offsets=None,
                   iv_shift_pts: float = 0.0) -> dict[str, Any]:
    if greek not in _SURFACE_UNITS:
        greek = "gamma"
    price_pcts = list(price_pcts or [-10, -7.5, -5, -2.5, 0, 2.5, 5, 7.5, 10])
    day_offsets = list(day_offsets or [0, 1, 3, 7])
    for o in chain:
        o.setdefault("spot_ref", spot)
    grid = []
    for d in day_offsets:
        row = []
        for pct in price_pcts:
            px = spot * (1.0 + pct / 100.0)
            row.append(round(_exposure(chain, px, days_forward=d, iv_shift_pts=iv_shift_pts)[greek] / 1e6, 4))
        grid.append({"days_forward": d, "values_m": row})
    return {"greek": greek, "unit": _SURFACE_UNITS[greek] + "（百萬）", "iv_shift_pts": iv_shift_pts,
            "price_pcts": price_pcts, "prices": [round(spot * (1 + p / 100.0), 2) for p in price_pcts],
            "rows": grid}


def gamma_profile(chain, spot: float, *, span_pct: float = 15.0, steps: int = 61) -> dict[str, Any]:
    for o in chain:
        o.setdefault("spot_ref", spot)
    xs = [spot * (1 - span_pct / 100 + 2 * span_pct / 100 * i / (steps - 1)) for i in range(steps)]
    ys = [_exposure(chain, x)["gamma"] for x in xs]
    flip = None
    for (x0, y0), (x1, y1) in zip(zip(xs, ys), zip(xs[1:], ys[1:])):
        if (y0 < 0 <= y1) or (y0 > 0 >= y1):
            cand = x0 + (x1 - x0) * (0 - y0) / (y1 - y0) if y1 != y0 else x0
            if flip is None or abs(cand - spot) < abs(flip - spot):
                flip = cand
    by_k: dict[float, float] = {}
    for o in chain:
        if o["oi"] <= 0 or o["iv"] <= 0 or abs(o["strike"] / spot - 1) > 0.3:
            continue
        fwd = spot * (o["fwd"] / o["spot_ref"]) if o.get("spot_ref") else spot
        g = bs_greeks(fwd, o["strike"], o["t"], o["iv"], o["type"])["gamma"]
        by_k[o["strike"]] = by_k.get(o["strike"], 0.0) + (1 if o["type"] == "C" else -1) * o["oi"] * g * spot * spot * 0.01
    max_pos = max(by_k.items(), key=lambda kv: kv[1]) if by_k else None
    max_neg = min(by_k.items(), key=lambda kv: kv[1]) if by_k else None
    return {
        "flip": round(flip, 2) if flip is not None else None,
        "net_gex_at_spot_m": round(_exposure(chain, spot)["gamma"] / 1e6, 3),
        "max_positive_gamma_strike": max_pos[0] if max_pos and max_pos[1] > 0 else None,
        "max_negative_gamma_strike": max_neg[0] if max_neg and max_neg[1] < 0 else None,
        "profile": [{"price": round(x, 2), "net_gex_m": round(y / 1e6, 3)} for x, y in zip(xs, ys)][:: max(1, steps // 31)],
    }


# ============================================================================
# White-box FutureMap spatial layer (KB negative-gamma zones, WB/SQ walls, freshness state machine)
# ============================================================================

def extract_option_walls(chain: list[dict[str, Any]], spot: float, *, window_pct: float = 30.0) -> dict[str, Any]:
    """Extract Call Wall (SQ), Put Wall (WB), and spot Charm exposure from parsed Deribit option chain."""
    if not chain or spot <= 0:
        return {
            "put_wall": None,
            "put_wall_oi": 0.0,
            "put_wall_gex_m": 0.0,
            "call_wall": None,
            "call_wall_oi": 0.0,
            "call_wall_gex_m": 0.0,
            "net_charm_usd_per_day": 0.0,
        }
    for o in chain:
        o.setdefault("spot_ref", spot)

    lo_k = spot * (1.0 - window_pct / 100.0)
    hi_k = spot * (1.0 + window_pct / 100.0)
    scoped = [o for o in chain if o["oi"] > 0 and o["iv"] > 0 and lo_k <= o["strike"] <= hi_k]
    if not scoped:
        scoped = [o for o in chain if o["oi"] > 0 and o["iv"] > 0]

    by_strike: dict[float, dict[str, float]] = {}
    for o in scoped:
        fwd = spot * (o["fwd"] / o["spot_ref"]) if o.get("spot_ref") else spot
        g = bs_greeks(fwd, o["strike"], o["t"], o["iv"], o["type"])
        gex_usd = g["gamma"] * o["oi"] * spot * spot * 0.01
        b = by_strike.setdefault(
            o["strike"],
            {"call_oi": 0.0, "put_oi": 0.0, "call_gex": 0.0, "put_gex": 0.0},
        )
        if o["type"] == "C":
            b["call_oi"] += o["oi"]
            b["call_gex"] += gex_usd
        else:
            b["put_oi"] += o["oi"]
            b["put_gex"] -= gex_usd  # negative dealer gamma on short puts

    call_cands = [(k, v) for k, v in by_strike.items() if v["call_oi"] > 0 and k >= spot]
    if not call_cands:
        call_cands = [(k, v) for k, v in by_strike.items() if v["call_oi"] > 0]
    put_cands = [(k, v) for k, v in by_strike.items() if v["put_oi"] > 0 and k <= spot]
    if not put_cands:
        put_cands = [(k, v) for k, v in by_strike.items() if v["put_oi"] > 0]

    best_call = max(call_cands, key=lambda kv: (kv[1]["call_gex"], kv[1]["call_oi"], -abs(kv[0] - spot))) if call_cands else None
    best_put = min(put_cands, key=lambda kv: (kv[1]["put_gex"], -kv[1]["put_oi"], abs(kv[0] - spot))) if put_cands else None
    spot_exp = _exposure(chain, spot)

    return {
        "put_wall": best_put[0] if best_put else None,
        "put_wall_oi": round(best_put[1]["put_oi"], 2) if best_put else 0.0,
        "put_wall_gex_m": round(best_put[1]["put_gex"] / 1e6, 3) if best_put else 0.0,
        "call_wall": best_call[0] if best_call else None,
        "call_wall_oi": round(best_call[1]["call_oi"], 2) if best_call else 0.0,
        "call_wall_gex_m": round(best_call[1]["call_gex"] / 1e6, 3) if best_call else 0.0,
        "net_charm_usd_per_day": round(spot_exp["charm"], 2),
    }


def _bar_bounds(item: Any) -> tuple[float, float, float] | None:
    """Normalize a price scalar or OHLC mapping/sequence into (low, high, close)."""
    if isinstance(item, (int, float)):
        v = float(item)
        return (v, v, v) if math.isfinite(v) and v > 0 else None
    if isinstance(item, dict):
        c = _safe_float(item.get("close", item.get("c")))
        lo = _safe_float(item.get("low", item.get("l")), default=c)
        hi = _safe_float(item.get("high", item.get("h")), default=c)
        if c > 0 and lo > 0 and hi >= lo:
            return (lo, hi, c)
        return None
    if isinstance(item, (list, tuple)) and len(item) >= 3:
        lo, hi, c = _safe_float(item[0]), _safe_float(item[1]), _safe_float(item[2])
        if c > 0 and lo > 0 and hi >= lo:
            return (lo, hi, c)
    return None


def evaluate_level_freshness(
    level_price: float | None,
    price_history: list[Any] | None = None,
    *,
    touch_tol_pct: float = 0.35,
    exit_hysteresis_mult: float = 1.5,
    prior_state: dict[str, Any] | None = None,
    reset_shift_pct: float = 1.5,
) -> dict[str, Any] | None:
    """Deterministic freshness state machine for structural levels (`UNTESTED` vs degraded `TESTED`).

    - A level starts `UNTESTED` (`touch_count == 0`, `strength_weight == 1.0`).
    - During the very first live touch episode (`touch_count == 1` and still inside the hysteresis band,
      `completed_touches == 0`), it represents an active first test (`freshness == "UNTESTED"`,
      `touch_phase == "FIRST_TOUCH"`).
    - Once price departs the hysteresis zone (`completed_touches >= 1`) or enters the zone a second+ time
      (`touch_count >= 2`), the level permanently degrades to `TESTED` (`strength_weight` drops to 0.5 / 0.25)
      until the option wall migrates by `>= reset_shift_pct`.
    """
    if level_price is None or level_price <= 0:
        return None

    tol = max(0.01, float(touch_tol_pct)) / 100.0
    hyst = tol * max(1.05, float(exit_hysteresis_mult))
    band_low = level_price * (1.0 - tol)
    band_high = level_price * (1.0 + tol)
    exit_low = level_price * (1.0 - hyst)
    exit_high = level_price * (1.0 + hyst)

    touch_count = 0
    completed_touches = 0
    in_band = False
    state_reset = False
    prior_last_ts: int | None = None

    if isinstance(prior_state, dict):
        prev_px = _safe_float(prior_state.get("level_price"))
        if prev_px > 0 and abs(level_price - prev_px) / prev_px < (reset_shift_pct / 100.0):
            touch_count = max(0, int(prior_state.get("touch_count", 0)))
            completed_touches = max(0, int(prior_state.get("completed_touches", 0)))
            in_band = bool(prior_state.get("currently_in_band", False))
            if prior_state.get("last_ts_ms") is not None:
                prior_last_ts = int(prior_state["last_ts_ms"])
        elif prev_px > 0:
            state_reset = True

    prev_close: float | None = None
    last_ts_seen: int | None = prior_last_ts
    for raw in price_history or []:
        if isinstance(raw, dict) and raw.get("t") is not None:
            bar_ts = int(_safe_float(raw.get("t")))
            if prior_last_ts is not None and bar_ts <= prior_last_ts:
                continue
            last_ts_seen = bar_ts
        bounds = _bar_bounds(raw)
        if bounds is None:
            continue
        lo, hi, c = bounds
        overlaps_band = (lo <= band_high) and (hi >= band_low)
        gapped_across = (
            prev_close is not None
            and ((prev_close < band_low and lo > band_high) or (prev_close > band_high and hi < band_low))
        )

        if not in_band:
            if overlaps_band:
                in_band = True
                touch_count += 1
                # If the bar touched and closed outside the wider hysteresis zone on the same bar
                if c < exit_low or c > exit_high:
                    in_band = False
                    completed_touches += 1
            elif gapped_across:
                touch_count += 1
                completed_touches += 1
                in_band = False
        else:
            if hi < exit_low or lo > exit_high or c < exit_low or c > exit_high:
                in_band = False
                completed_touches += 1

        prev_close = c

    is_untested = (touch_count == 0) or (touch_count == 1 and completed_touches == 0 and in_band)
    freshness = "UNTESTED" if is_untested else "TESTED"
    if touch_count == 0:
        phase = "VIRGIN"
        weight = 1.0
    elif is_untested:
        phase = "FIRST_TOUCH"
        weight = 1.0
    elif in_band:
        phase = "RETEST_DEGRADED"
        weight = 0.5 if touch_count == 2 else 0.25
    else:
        phase = "TESTED_COOLDOWN"
        weight = 0.5 if completed_touches == 1 else 0.25

    return {
        "level_price": round(level_price, 2),
        "band_low": round(band_low, 2),
        "band_high": round(band_high, 2),
        "freshness": freshness,
        "touch_phase": phase,
        "touch_count": touch_count,
        "completed_touches": completed_touches,
        "currently_in_band": in_band,
        "strength_weight": weight,
        "state_reset": state_reset,
        "last_ts_ms": last_ts_seen,
    }


def _extract_negative_gamma_zones(
    chain: list[dict[str, Any]],
    spot: float,
    *,
    span_pct: float = 20.0,
    steps: int = 81,
) -> list[dict[str, Any]]:
    """Scan continuous net GEX curve and extract deterministic `KB` (negative-gamma kill-box) price intervals."""
    if not chain or spot <= 0 or steps < 5:
        return []
    for o in chain:
        o.setdefault("spot_ref", spot)
    xs = [spot * (1.0 - span_pct / 100.0 + 2.0 * span_pct / 100.0 * i / (steps - 1)) for i in range(steps)]
    ys = [_exposure(chain, x)["gamma"] / 1e6 for x in xs]  # in USD millions per 1% move

    zones: list[dict[str, Any]] = []
    cur_lo: float | None = None
    cur_min_gex = 0.0
    cur_min_px = 0.0

    for i, (x, y) in enumerate(zip(xs, ys)):
        if y < 0.0:
            if cur_lo is None:
                if i > 0 and ys[i - 1] >= 0.0 and ys[i - 1] != y:
                    # Linear zero-crossing interpolation
                    x_prev, y_prev = xs[i - 1], ys[i - 1]
                    cur_lo = x_prev + (x - x_prev) * (0.0 - y_prev) / (y - y_prev)
                else:
                    cur_lo = x
                cur_min_gex = y
                cur_min_px = x
            else:
                if y < cur_min_gex:
                    cur_min_gex = y
                    cur_min_px = x
        else:
            if cur_lo is not None:
                x_prev, y_prev = xs[i - 1], ys[i - 1]
                hi = x_prev + (x - x_prev) * (0.0 - y_prev) / (y - y_prev) if y != y_prev else x
                zones.append(
                    {
                        "zone_code": "KB",
                        "label": "負 Gamma 絞肉降倉／禁開新倉區",
                        "price_low": round(cur_lo, 2),
                        "price_high": round(hi, 2),
                        "peak_negative_gex_price": round(cur_min_px, 2),
                        "min_net_gex_m": round(cur_min_gex, 3),
                        "contains_spot": bool(cur_lo <= spot <= hi),
                        "risk_posture": "REDUCE_OR_NO_NEW_ENTRY",
                    }
                )
                cur_lo = None

    if cur_lo is not None:
        hi = xs[-1]
        zones.append(
            {
                "zone_code": "KB",
                "label": "負 Gamma 絞肉降倉／禁開新倉區",
                "price_low": round(cur_lo, 2),
                "price_high": round(hi, 2),
                "peak_negative_gex_price": round(cur_min_px, 2),
                "min_net_gex_m": round(cur_min_gex, 3),
                "contains_spot": bool(cur_lo <= spot <= hi),
                "risk_posture": "REDUCE_OR_NO_NEW_ENTRY",
            }
        )
    return zones


def build_future_map(
    chain: list[dict[str, Any]],
    spot: float,
    *,
    price_history: list[Any] | None = None,
    touch_tol_pct: float = 0.35,
    prior_levels_state: dict[str, dict[str, Any]] | None = None,
    span_pct: float = 20.0,
    steps: int = 81,
) -> dict[str, Any]:
    """Build deterministic white-box FutureMap layer on top of Deribit options GEX, Walls and Charm."""
    if not chain or spot <= 0:
        return {
            "schema": "catos.future_map.v1",
            "status": "degraded",
            "spot": round(spot, 2) if spot > 0 else 0.0,
            "spot_regime": None,
            "kill_box_zones": [],
            "spatial_levels": [],
            "levels_state": {},
        }

    gp = gamma_profile(chain, spot, span_pct=span_pct, steps=steps)
    walls = extract_option_walls(chain, spot)
    kb_zones = _extract_negative_gamma_zones(chain, spot, span_pct=span_pct, steps=steps)

    net_gex_spot = gp["net_gex_at_spot_m"]
    in_kb = net_gex_spot < 0.0 or any(z["contains_spot"] for z in kb_zones)
    for z in kb_zones:
        if z["price_low"] <= spot <= z["price_high"]:
            z["contains_spot"] = in_kb

    charm_day = walls["net_charm_usd_per_day"]
    if charm_day > 500_000:
        charm_note = "造市商每日 Charm 為正（隨時間流逝需被動回補／降低多頭對沖）"
    elif charm_day < -500_000:
        charm_note = "造市商每日 Charm 為負（隨時間流逝需被動調整空方對沖流）"
    else:
        charm_note = "造市商每日 Charm 時間衰減對沖流中性"

    history_seq = list(price_history) if price_history else [spot]
    prior = prior_levels_state or {}

    level_specs = [
        ("WB", "put_wall", walls["put_wall"], "Put Wall 賣權結構牆（WB）", walls["put_wall_gex_m"], walls["put_wall_oi"]),
        ("ZG", "zero_gamma", gp["flip"], "Zero Gamma 波動翻轉軸（ZG）", 0.0, 0.0),
        ("SQ", "call_wall", walls["call_wall"], "Call Wall 買權擠壓／磁吸牆（SQ）", walls["call_wall_gex_m"], walls["call_wall_oi"]),
    ]

    spatial_levels: list[dict[str, Any]] = []
    next_state: dict[str, dict[str, Any]] = {}

    for code, metric_key, px, role_label, gex_m, wall_oi in level_specs:
        if px is None or px <= 0:
            continue
        fr = evaluate_level_freshness(
            px,
            history_seq,
            touch_tol_pct=touch_tol_pct,
            prior_state=prior.get(code),
        )
        if fr is None:
            continue
        next_state[code] = fr
        dist_pct = ((px / spot) - 1.0) * 100.0
        spatial_levels.append(
            {
                "code": code,
                "source_metric": metric_key,
                "label": role_label,
                "price": fr["level_price"],
                "distance_from_spot_pct": round(dist_pct, 2),
                "band_low": fr["band_low"],
                "band_high": fr["band_high"],
                "gex_m": gex_m,
                "open_interest": wall_oi,
                "freshness": fr["freshness"],
                "touch_phase": fr["touch_phase"],
                "touch_count": fr["touch_count"],
                "completed_touches": fr["completed_touches"],
                "currently_in_band": fr["currently_in_band"],
                "strength_weight": fr["strength_weight"],
            }
        )

    spatial_levels.sort(key=lambda r: r["price"])

    return {
        "schema": "catos.future_map.v1",
        "status": "ok",
        "deterministic": True,
        "spot": round(spot, 2),
        "touch_tol_pct": touch_tol_pct,
        "spot_regime": {
            "zone_code": "KB" if in_kb else "PG",
            "in_kill_box": in_kb,
            "net_gex_at_spot_m": net_gex_spot,
            "zero_gamma": gp["flip"],
            "put_wall_wb": walls["put_wall"],
            "call_wall_sq": walls["call_wall"],
            "net_charm_usd_per_day": charm_day,
            "charm_structure_note": charm_note,
            "risk_posture": "REDUCE_OR_NO_NEW_ENTRY" if in_kb else "NORMAL_RISK_BUDGET",
            "posture_label": "負 Gamma 絞肉降倉／禁開新倉區（KB）" if in_kb else "正 Gamma 波動抑制穩定區（PG）",
            "recommended_exposure_cap_mult": 0.50 if in_kb else 1.00,
        },
        "kill_box_zones": kb_zones,
        "spatial_levels": spatial_levels,
        "levels_state": next_state,
        "methodology": (
            "白盒 FutureMap：由 Black-76 全鏈淨 GEX 連續剖面切出 net_gex < 0 的 KB（絞肉降倉／禁開新倉區）；"
            "Put Wall 對應 WB、Call Wall 對應 SQ、Gamma Flip 對應 ZG；價位新鮮度首次觸碰前與首測當下為 UNTESTED（權重 1.0），"
            "離開遲滯帶後或二次以上觸碰自動降級為 TESTED（權重 0.5 / 0.25）。純風控空間定位，非交易指令。"
        ),
    }


def max_pain(points: list[dict[str, Any]]) -> float | None:
    strikes = sorted({p["strike"] for p in points if p["oi"] > 0})
    if not strikes:
        return None
    best, best_k = float("inf"), None
    for k_test in strikes:
        pay = sum((k_test - p["strike"]) * p["oi"] for p in points if p["type"] == "C" and k_test > p["strike"])
        pay += sum((p["strike"] - k_test) * p["oi"] for p in points if p["type"] == "P" and k_test < p["strike"])
        if pay < best:
            best, best_k = pay, k_test
    return best_k


# ============================================================================
# Multi-leg payoff, delta hedge
# ============================================================================

def parse_legs(spec: str) -> list[dict[str, Any]]:
    """`C:100000:1:2500,P:90000:-1:1800,F:0:0.5:95000` -> type:strike:qty:premium_or_entry (USD)."""
    legs = []
    for part in (spec or "").split(","):
        bits = part.strip().split(":")
        if len(bits) != 4 or bits[0].upper() not in ("C", "P", "F"):
            continue
        try:
            legs.append({"type": bits[0].upper(), "strike": float(bits[1]), "qty": float(bits[2]),
                         "premium": float(bits[3])})
        except ValueError:
            continue
    return legs


def payoff_at_expiry(legs: list[dict[str, Any]], prices: list[float]) -> list[dict[str, float]]:
    out = []
    for s in prices:
        pnl = 0.0
        for leg in legs:
            if leg["type"] == "C":
                pnl += leg["qty"] * (max(s - leg["strike"], 0.0) - leg["premium"])
            elif leg["type"] == "P":
                pnl += leg["qty"] * (max(leg["strike"] - s, 0.0) - leg["premium"])
            else:  # linear future / perp: premium field is the entry price
                pnl += leg["qty"] * (s - leg["premium"])
        out.append({"price": round(s, 2), "pnl": round(pnl, 2)})
    return out


def delta_hedge(legs: list[dict[str, Any]], spot: float, t: float, sigma: float) -> dict[str, float]:
    tot = {"delta": 0.0, "gamma": 0.0, "vega": 0.0}
    for leg in legs:
        if leg["type"] == "F":
            tot["delta"] += leg["qty"]
            continue
        g = bs_greeks(spot, leg["strike"], t, sigma, leg["type"])
        for k in tot:
            tot[k] += leg["qty"] * g[k]
    return {"net_delta": round(tot["delta"], 6), "hedge_perp_qty": round(-tot["delta"], 6),
            "net_gamma": round(tot["gamma"], 10), "net_vega_usd_per_pt": round(tot["vega"] * 0.01, 4)}


# ============================================================================
# Deterministic 8-hour structure report (plain + advanced)
# ============================================================================

def report_bucket(now: datetime) -> str:
    return now.strftime("%Y-%m-%d") + f"T{(now.hour // 8) * 8:02d}"


def structure_report(m: dict[str, Any], *, now: datetime) -> dict[str, Any]:
    cur = m.get("currency", "BTC")
    spot = m.get("spot")
    flip = m.get("flip")
    lines_plain = []
    lines_adv = []
    if spot and flip:
        side = "上方" if spot >= flip else "下方"
        zone = "正 Gamma 區，造市商對沖偏向抑制波動" if spot >= flip else "負 Gamma 區，造市商對沖容易放大單邊波動"
        lines_plain.append(f"{cur} 現價 {spot:,.0f}，在翻轉線 {flip:,.0f} {side}，屬{zone}。")
    elif spot:
        lines_plain.append(f"{cur} 現價 {spot:,.0f}，觀測範圍內沒有 Gamma 翻轉線。")
    if m.get("max_pos_gamma"):
        lines_plain.append(f"最大正 Gamma 履約價 {m['max_pos_gamma']:,.0f}（價格容易被吸住）。")
    if m.get("max_neg_gamma"):
        lines_plain.append(f"最大負 Gamma 履約價 {m['max_neg_gamma']:,.0f}（穿越時波動可能加速）。")
    if m.get("max_pain"):
        lines_plain.append(f"最近到期 Max Pain {m['max_pain']:,.0f}。")
    iv, rv = m.get("iv_1w"), m.get("rv_7d")
    if iv is not None and rv is not None:
        diff = iv - rv
        tone = "期權偏貴（隱含高於實際）" if diff > 0 else "期權偏便宜（隱含低於實際）"
        lines_plain.append(f"1 週隱含波動 {iv:.1f}%，過去 7 天實際波動 {rv:.1f}%，差 {diff:+.1f} 點，{tone}。")
    rr = m.get("rr_1w")
    if rr is not None:
        lean = "下跌保護較貴，市場偏防跌" if rr < 0 else "上漲買權較貴，市場偏追漲"
        lines_plain.append(f"1 週 25Δ RR {rr:+.2f} 點：{lean}。")
    lines_adv.append(
        "spot={s} flip={f} netGEX@spot={g}M maxPosΓ={p} maxNegΓ={n} maxPain={mp}".format(
            s=spot, f=flip, g=m.get("net_gex_m"), p=m.get("max_pos_gamma"), n=m.get("max_neg_gamma"), mp=m.get("max_pain")))
    lines_adv.append(
        "DVOL={d} ATM1W={a} RV7D={r} IV-RV={v} RR25_1W={rr} FLY25_1W={fly} ATM1M-1W={ts}".format(
            d=m.get("dvol"), a=iv, r=rv, v=(round(iv - rv, 2) if iv is not None and rv is not None else None),
            rr=rr, fly=m.get("fly_1w"), ts=m.get("term_slope")))
    return {"bucket": report_bucket(now), "currency": cur, "plain": lines_plain, "advanced": lines_adv,
            "generated_at": now.isoformat(), "deterministic": True}


# ============================================================================
# Order-book depth (±2%), Binance positioning rings, CVD
# ============================================================================

def depth_within(bids: list[tuple[float, float]], asks: list[tuple[float, float]], *, pct: float = 2.0) -> dict[str, Any]:
    if not bids or not asks:
        return {"ok": False}
    best_bid = max(p for p, _ in bids)
    best_ask = min(p for p, _ in asks)
    mid = (best_bid + best_ask) / 2.0
    lo, hi = mid * (1 - pct / 100), mid * (1 + pct / 100)
    bid_usd = sum(p * q for p, q in bids if p >= lo)
    ask_usd = sum(p * q for p, q in asks if p <= hi)
    truncated = min(p for p, _ in bids) > lo or max(p for p, _ in asks) < hi
    return {"ok": True, "mid": round(mid, 6), "bid_usd": round(bid_usd, 0), "ask_usd": round(ask_usd, 0),
            "bid_ask_ratio": round(bid_usd / ask_usd, 3) if ask_usd > 0 else None,
            "spread_bps": round((best_ask - best_bid) / mid * 1e4, 2), "truncated": truncated}


def _pairs(levels) -> list[tuple[float, float]]:
    out = []
    for lv in levels or []:
        p, q = (lv[0], lv[1]) if isinstance(lv, (list, tuple)) else (lv.get("price"), lv.get("size"))
        p, q = _safe_float(p), _safe_float(q)
        if p > 0 and q > 0:
            out.append((p, q))
    return out


DEPTH_SOURCES = {
    "binance_spot": ("https://api.binance.com/api/v3/depth?symbol={b}USDT&limit=1000",
                     lambda d: (_pairs(d.get("bids")), _pairs(d.get("asks")))),
    "binance_perp": ("https://fapi.binance.com/fapi/v1/depth?symbol={b}USDT&limit=1000",
                     lambda d: (_pairs(d.get("bids")), _pairs(d.get("asks")))),
    "okx_spot": ("https://www.okx.com/api/v5/market/books-full?instId={b}-USDT&sz=5000",
                 lambda d: (_pairs((d.get("data") or [{}])[0].get("bids")), _pairs((d.get("data") or [{}])[0].get("asks")))),
    "bybit_spot": ("https://api.bybit.com/v5/market/orderbook?category=spot&symbol={b}USDT&limit=200",
                   lambda d: (_pairs((d.get("result") or {}).get("b")), _pairs((d.get("result") or {}).get("a")))),
    "coinbase_spot": ("https://api.exchange.coinbase.com/products/{b}-USD/book?level=2",
                      lambda d: (_pairs(d.get("bids")), _pairs(d.get("asks")))),
    "kraken_spot": ("https://api.kraken.com/0/public/Depth?pair={k}USD&count=500",
                    lambda d: next(((_pairs(v.get("bids")), _pairs(v.get("asks"))) for v in (d.get("result") or {}).values()), ([], []))),
}


def fetch_depth_table(base: str, *, fetcher: FetcherFn = default_http_fetch, pct: float = 2.0) -> dict[str, Any]:
    base = base.upper()
    rows, errors = [], []

    def one(name):
        url, parse = DEPTH_SOURCES[name]
        t0 = time.monotonic()
        data = _fetch_json(fetcher, url.format(b=base, k="XBT" if base == "BTC" else base), timeout=10.0)
        bids, asks = parse(data)
        d = depth_within(bids, asks, pct=pct)
        d.update(exchange=name, latency_ms=round((time.monotonic() - t0) * 1000))
        return d

    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = {name: pool.submit(one, name) for name in DEPTH_SOURCES}
        for name, fut in futs.items():
            try:
                r = fut.result()
                (rows if r.get("ok") else errors).append(r if r.get("ok") else f"{name}:empty_book")
            except Exception as exc:  # noqa: BLE001 - one venue failing must not sink the table
                errors.append(f"{name}:{type(exc).__name__}")
    tot_b = sum(r["bid_usd"] for r in rows)
    tot_a = sum(r["ask_usd"] for r in rows)
    return {"status": "ok" if rows and not errors else ("partial" if rows else "degraded"), "base": base,
            "pct": pct, "rows": sorted(rows, key=lambda r: -(r["bid_usd"] + r["ask_usd"])),
            "total_bid_usd": round(tot_b), "total_ask_usd": round(tot_a),
            "total_ratio": round(tot_b / tot_a, 3) if tot_a else None, "errors": errors,
            "note": "truncated=true 表示該所公開簿深度未覆蓋到 ±2%，數值為下限。"}


def cvd_from_klines(klines: list[list[Any]]) -> list[dict[str, float]]:
    """Binance kline rows -> cumulative (taker buy - taker sell) quote volume."""
    cum = 0.0
    out = []
    for k in klines or []:
        qv = _safe_float(k[7])
        tbq = _safe_float(k[10])
        delta = 2.0 * tbq - qv
        cum += delta
        out.append({"t": int(k[0]), "close": _safe_float(k[4]), "delta_usd": round(delta, 2), "cvd_usd": round(cum, 2)})
    return out


def fetch_positioning(base: str, *, fetcher: FetcherFn = default_http_fetch, period: str = "1h",
                      interval: str = "5m", limit: int = 288) -> dict[str, Any]:
    sym = base.upper() + "USDT"
    period = period if period in ("5m", "15m", "30m", "1h", "2h", "4h", "6h", "12h", "1d") else "1h"
    urls = {
        "global_account": f"https://fapi.binance.com/futures/data/globalLongShortAccountRatio?symbol={sym}&period={period}&limit=30",
        "top_position": f"https://fapi.binance.com/futures/data/topLongShortPositionRatio?symbol={sym}&period={period}&limit=30",
        "top_account": f"https://fapi.binance.com/futures/data/topLongShortAccountRatio?symbol={sym}&period={period}&limit=30",
        "klines": f"https://fapi.binance.com/fapi/v1/klines?symbol={sym}&interval={interval}&limit={min(max(limit, 10), 1000)}",
    }
    res, errors = {}, []
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = {k: pool.submit(_fetch_json, fetcher, u, timeout=10.0) for k, u in urls.items()}
        for k, f in futs.items():
            try:
                res[k] = f.result()
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{k}:{type(exc).__name__}")
    rings = {}
    for k in ("global_account", "top_position", "top_account"):
        rows = res.get(k) if isinstance(res.get(k), list) else []
        if rows:
            last = rows[-1]
            rings[k] = {"long_pct": round(_safe_float(last.get("longAccount", last.get("longPosition"))) * 100, 2),
                        "short_pct": round(_safe_float(last.get("shortAccount", last.get("shortPosition"))) * 100, 2),
                        "ratio": _safe_float(last.get("longShortRatio")),
                        "series": [{"t": int(r.get("timestamp", 0)), "ratio": _safe_float(r.get("longShortRatio"))} for r in rows]}
    cvd = cvd_from_klines(res.get("klines") if isinstance(res.get("klines"), list) else [])
    return {"status": "ok" if not errors else ("partial" if rings or cvd else "degraded"), "symbol": sym,
            "rings": rings, "cvd": cvd[-300:], "errors": errors,
            "labels": {"global_account": "全體帳戶多單比", "top_position": "大戶持倉多單比", "top_account": "大戶帳戶多單比"}}


# ============================================================================
# Orchestration
# ============================================================================

def compute_options_lab(currency: str, deribit_rows: list[dict[str, Any]], *, perp_closes: list[float] | None = None,
                        dvol_rows: list[list[float]] | None = None, now: datetime | None = None,
                        errors: list[str] | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    cur = currency.upper()
    chain = parse_chain(deribit_rows, now)
    if not chain:
        return {"status": "degraded", "currency": cur, "errors": (errors or []) + ["no_option_contracts"],
                "fetched_at": now.isoformat()}
    by_exp: dict[str, list] = {}
    for o in chain:
        by_exp.setdefault(o["expiry"], []).append(o)
    expiries = sorted(by_exp.values(), key=lambda v: v[0]["t"])
    spot = statistics.median(o["fwd"] for o in expiries[0])
    for o in chain:
        o["spot_ref"] = spot
    exp_rows = [m for m in (expiry_smile_metrics(v) for v in expiries) if m]
    cm = constant_maturity(exp_rows)
    rv_7d = realized_vol((perp_closes or [])[-169:])
    dvol = dvol_rows[-1][4] if dvol_rows and len(dvol_rows[-1]) >= 5 else None
    dvol_24h_ago = dvol_rows[-25][4] if dvol_rows and len(dvol_rows) >= 25 and len(dvol_rows[-25]) >= 5 else None
    one_w = next((r for r in cm if r["tenor"] == "1W"), {})
    one_m = next((r for r in cm if r["tenor"] == "1M"), {})
    gp = gamma_profile(chain, spot)
    mp = max_pain(expiries[0])
    fmap = build_future_map(chain, spot, price_history=perp_closes)
    sabr = []
    for v in expiries[:8]:
        fwd = statistics.median(o["fwd"] for o in v)
        otm = [o for o in v if o["iv"] > 0 and ((o["type"] == "C" and o["strike"] >= fwd) or (o["type"] == "P" and o["strike"] <= fwd))
               and abs(math.log(o["strike"] / fwd)) < 0.5]
        fit = fit_sabr(fwd, v[0]["t"], [o["strike"] for o in otm], [o["iv"] for o in otm])
        if fit.get("ok"):
            resid = []
            for o in otm:
                r = (o["iv"] - sabr_vol(fwd, o["strike"], v[0]["t"], fit["alpha"], fit["beta"], fit["rho"], fit["nu"])) * 100
                resid.append((o, r))
            sd = statistics.pstdev([r for _, r in resid]) or 1e-9
            fit["outlier_strikes"] = [{"strike": o["strike"], "type": o["type"], "resid_vol_pts": round(r, 2), "z": round(r / sd, 2)}
                                      for o, r in resid if abs(r / sd) >= 2.5][:6]
            fit["smile"] = [{"strike": o["strike"], "market_iv": round(o["iv"] * 100, 2),
                             "sabr_iv": round((o["iv"] * 100) - r, 2)} for o, r in sorted(resid, key=lambda x: x[0]["strike"])]
        fit.update(expiry=v[0]["expiry"], dte=round(v[0]["t"] * 365, 2))
        for key in ("alpha", "rho", "nu", "rmse_vol_pts"):
            if key in fit:
                fit[key] = round(fit[key], 5)
        sabr.append(fit)
    iv_1w = one_w.get("atm_iv")
    metrics = {
        "currency": cur, "spot": round(spot, 2), "flip": gp["flip"], "net_gex_m": gp["net_gex_at_spot_m"],
        "max_pos_gamma": gp["max_positive_gamma_strike"], "max_neg_gamma": gp["max_negative_gamma_strike"],
        "max_pain": mp, "iv_1w": iv_1w, "rv_7d": round(rv_7d, 2) if rv_7d is not None else None,
        "rr_1w": one_w.get("rr_25"), "fly_1w": one_w.get("fly_25"), "dvol": dvol,
        "term_slope": round(one_m["atm_iv"] - iv_1w, 2) if one_m.get("atm_iv") is not None and iv_1w is not None else None,
    }
    call_oi = sum(o["oi"] for o in chain if o["type"] == "C")
    put_oi = sum(o["oi"] for o in chain if o["type"] == "P")
    return {
        "status": "ok" if not errors else "partial", "currency": cur, "fetched_at": now.isoformat(),
        "cards": {
            "spot": metrics["spot"], "gamma_flip": gp["flip"], "net_gex_m": gp["net_gex_at_spot_m"],
            "atm_iv_1w": iv_1w, "rv_7d": metrics["rv_7d"],
            "iv_minus_rv": round(iv_1w - rv_7d, 2) if iv_1w is not None and rv_7d is not None else None,
            "rr25_1w": one_w.get("rr_25"), "fly25_1w": one_w.get("fly_25"),
            "pc_oi_ratio": round(put_oi / call_oi, 3) if call_oi else None,
            "dvol": dvol, "dvol_change_24h": round(dvol - dvol_24h_ago, 2) if dvol is not None and dvol_24h_ago is not None else None,
            "volume_24h_usd": round(sum(o["volume_usd"] for o in chain)),
            "max_pain_nearest": mp,
        },
        "levels": {"flip": gp["flip"], "max_positive_gamma_strike": gp["max_positive_gamma_strike"],
                   "max_negative_gamma_strike": gp["max_negative_gamma_strike"], "max_pain": mp,
                   "put_wall": fmap["spot_regime"]["put_wall_wb"] if fmap.get("spot_regime") else None,
                   "call_wall": fmap["spot_regime"]["call_wall_sq"] if fmap.get("spot_regime") else None},
        "future_map": fmap,
        "gamma_profile": gp["profile"],
        "expiries": [{k: v for k, v in r.items() if k != "t"} for r in exp_rows],
        "constant_maturity": cm,
        "skew_outliers": skew_outliers(exp_rows),
        "sabr": sabr,
        "report": structure_report(metrics, now=now),
        "metrics": metrics,
        "contracts": len(chain),
        "errors": errors or [],
        "methodology": ("Black-76（各到期 Deribit 遠期價，r=0），造市商 Call 多(+)／Put 空(-)；ATM IV 以 log-moneyness 內插，"
                        "25Δ 以各履約價自身 IV 算 delta 再內插；恆定期限 ATM 以總變異數 σ²T 線性內插、RR/Fly 以時間線性內插，"
                        "超出已上市到期範圍以最近到期平推並標 extrapolated；RV 為永續 1H 對數報酬 168 根年化；SABR β=1 Hagan 近似。"),
    }


def fetch_options_lab(currency: str = "BTC", *, fetcher: FetcherFn = default_http_fetch) -> tuple[dict[str, Any], list]:
    """Return (payload, raw_chain_rows). raw rows are kept so callers can run surface / hedge tools offline."""
    cur = currency.upper() if currency.upper() in ("BTC", "ETH") else "BTC"
    now_ms = int(time.time() * 1000)
    urls = {
        "book": f"https://www.deribit.com/api/v2/public/get_book_summary_by_currency?currency={cur}&kind=option",
        "dvol": (f"https://www.deribit.com/api/v2/public/get_volatility_index_data?currency={cur}"
                 f"&start_timestamp={now_ms - 2 * 86400000}&end_timestamp={now_ms}&resolution=3600"),
        "perp": (f"https://www.deribit.com/api/v2/public/get_tradingview_chart_data?instrument_name={cur}-PERPETUAL"
                 f"&start_timestamp={now_ms - 8 * 86400000}&end_timestamp={now_ms}&resolution=60"),
    }
    res, errors = {}, []
    with ThreadPoolExecutor(max_workers=3) as pool:
        futs = {k: pool.submit(_fetch_json, fetcher, u, timeout=15.0) for k, u in urls.items()}
        for k, f in futs.items():
            try:
                res[k] = f.result()
            except Exception as exc:  # noqa: BLE001
                errors.append(f"deribit_{k}:{type(exc).__name__}")
    rows = (res.get("book") or {}).get("result") or []
    dvol_rows = ((res.get("dvol") or {}).get("result") or {}).get("data") or []
    closes = [_safe_float(c) for c in ((res.get("perp") or {}).get("result") or {}).get("close") or []]
    if not dvol_rows and "dvol" in res:
        errors.append("deribit_dvol:empty")
    if not closes and "perp" in res:
        errors.append("deribit_perp:empty")
    return compute_options_lab(cur, rows, perp_closes=closes, dvol_rows=dvol_rows, errors=errors), rows
