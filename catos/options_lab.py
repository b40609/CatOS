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
                   "max_negative_gamma_strike": gp["max_negative_gamma_strike"], "max_pain": mp},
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
