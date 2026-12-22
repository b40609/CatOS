"""T2 台指期趨勢、T3 台指選擇權有限風險賣方、T4 期貨對合成期貨平價套利（收盤最後買賣價）。"""

from __future__ import annotations

import argparse
import itertools
import json
import math
from functools import lru_cache

import numpy as np
import pandas as pd
from scipy.optimize import brentq
from scipy.stats import norm

from tools.low_risk_study import lib

IDLE_D = 0.010 / 252
OPT_FEE_PT, MTX_FEE_PT = 25 / 50, 30 / 50  # 換算成點（TXO、小台每點 50 元）
OPT_TAX, FUT_TAX = 0.001, 0.00002


@lru_cache(maxsize=None)
def tx() -> pd.DataFrame:
    d = pd.read_pickle(lib.DATA / "futures.pkl")
    return d[(d["code"] == "TX") & d["month"].str.fullmatch(r"\d{6}")].set_index("date")


@lru_cache(maxsize=None)
def expiries() -> pd.Series:
    d = tx()
    e = d.reset_index().groupby("month")["date"].max()
    return e[e.index <= "202612"]


@lru_cache(maxsize=None)
def continuous() -> pd.DataFrame:
    """近月連續（到期前一天收盤轉次月），用同日收盤算報酬，不含跨月跳空。"""
    d, e = tx(), expiries()
    q = d.set_index("month", append=True)
    rows = []
    days = d.index.unique().sort_values()
    held = None
    for i, t in enumerate(days):
        m = held
        if m is None:
            m = min(x for x in e.index if e[x] > t)
        r = q.loc[(t, m)]
        prev = rows[-1]["close_raw"] if rows and rows[-1]["next"] == m else np.nan
        base = rows[-1]["next_close"] if rows else np.nan
        nxt = m
        if i + 1 < len(days) and m in e.index and days[i + 1] >= e[m]:
            nxt = (pd.Period(m, "M") + 1).strftime("%Y%m")
        c = r["close"] if r["close"] > 0 else r["settle"]
        n = q.loc[(t, nxt)]
        rows.append({"date": t, "m": m, "open_raw": r["open"], "close_raw": c, "low_raw": r["low"], "high_raw": r["high"],
                     "prev": base if base == base else prev, "next": nxt,
                     "next_close": n["close"] if n["close"] > 0 else n["settle"]})
        held = nxt
    x = pd.DataFrame(rows).set_index("date")
    x["r_on"] = x["open_raw"] / x["prev"] - 1       # 前收→今開
    x["r_id"] = x["close_raw"] / x["open_raw"] - 1  # 今開→今收
    x["r"] = (1 + x["r_on"]) * (1 + x["r_id"]) - 1
    adj = (1 + x["r"].fillna(0)).cumprod()
    x["c"], x["h"], x["l"] = adj, adj * x["high_raw"] / x["close_raw"], adj * x["low_raw"] / x["close_raw"]
    return x


CH = ((10, 5), (20, 10), (30, 15), (50, 25), (60, 30), (90, 45), (120, 60), (180, 90), (240, 120))


def run_t2(p, start, end, cost=1.0):
    """沿用既有參數；日曆天換成交易日（30／91／365 → 21／63／252）。收盤決策、次日開盤成交。"""
    x = continuous()
    c = x["c"]
    vol = x["r"].rolling(60).std() * math.sqrt(252)
    if p["rule"] == "tsmom":
        sig = sum(np.sign(c / c.shift(n) - 1) for n in (21, 63, 252)) / 3
    else:
        act = np.zeros(len(c))
        for a, b in CH:
            hi, lo = x["h"].rolling(a).max().shift(1), x["l"].rolling(b).min().shift(1)
            on, s = False, np.zeros(len(c))
            for i in range(len(c)):
                on = (c.iloc[i] > hi.iloc[i]) if not on else not (c.iloc[i] < lo.iloc[i])
                s[i] = on
            act += s
        sig = pd.Series(act / len(CH), index=c.index)
    tgt = (sig * np.minimum(0.45, 0.25 / vol)).where(vol.notna())
    pos, w, eq, trades = 0.0, 1.0, [], 0
    idx = c.loc[start:end].index
    loc = c.index.get_indexer(idx)
    for i, _t in zip(loc, idx, strict=True):
        w0 = w
        w += w0 * pos * (x["r_on"].iat[i] if x["r_on"].iat[i] == x["r_on"].iat[i] else 0)
        want = tgt.iat[i - 1]
        if want == want and (pos == 0 or want * pos <= 0 or abs(want - pos) > 0.2 * abs(pos)) and want != pos:
            w -= w * abs(want - pos) * cost * 2e-4  # 微台：手續費＋稅＋一檔滑價，約 2 bps
            pos = want
            trades += 1
        w += w0 * pos * x["r_id"].iat[i] + w0 * 0.9 * IDLE_D
        if x["next"].iat[i] != x["m"].iat[i]:
            w -= w * abs(pos) * cost * 2 * 2e-4
        eq.append(w)
    return pd.Series(eq, index=idx), {"trades": trades}


def black(f, k, t, v, cp):
    if v <= 0 or t <= 0:
        return max(0.0, f - k if cp == "C" else k - f)
    d1 = (math.log(f / k) + v * v * t / 2) / (v * math.sqrt(t))
    d2 = d1 - v * math.sqrt(t)
    return f * norm.cdf(d1) - k * norm.cdf(d2) if cp == "C" else k * norm.cdf(-d2) - f * norm.cdf(-d1)


def delta(f, k, t, px, cp):
    try:
        v = brentq(lambda s: black(f, k, t, s, cp) - px, 0.01, 3.0)
    except ValueError:
        return np.nan
    d1 = (math.log(f / k) + v * v * t / 2) / (v * math.sqrt(t))
    return abs(norm.cdf(d1) if cp == "C" else norm.cdf(d1) - 1)


@lru_cache(maxsize=None)
def txo() -> pd.DataFrame:
    o = pd.read_pickle(lib.DATA / "txo.pkl")
    o = o[o["month"].str.fullmatch(r"\d{6}")]
    return o.set_index(["month", "cp", "k", "date"]).sort_index()


def run_t3(p, start, end, cost=1.0, risk=0.10, trend_filter=False):
    """每月結算後第一個交易日收盤賣出下一個月合約，抱到期。risk＝單筆最大損失占資金比例。"""
    o, d, e = txo(), tx().set_index("month", append=True), expiries()
    cont = continuous()["c"]
    ma = cont.rolling(200).mean()
    days = tx().index.unique().sort_values()
    w, eq, wins, n, skip = 1.0, {}, 0, 0, 0
    es = e[(e >= start) & (e <= end)]
    for m0, x0 in es.items():
        m = (pd.Period(m0, "M") + 1).strftime("%Y%m")
        i0 = int(np.searchsorted(days, x0, side="right"))
        if m not in e.index or i0 >= len(days) or e[m] > pd.Timestamp(end):
            continue
        t0, x1 = days[i0], e[m]
        f = d.loc[(t0, m), "settle"]
        T = (x1 - t0).days / 365
        legs = []  # (方向, cp, k, 進場價)
        sides = ["P"] if p["type"] == "put" else ["P", "C"]
        if trend_filter and cont[t0] < ma[t0]:
            sides = [s for s in sides if s != "P"]
        for cp in sides:
            q = o.loc[(m, cp)].xs(t0, level="date")
            q = q[(q["bid"] > 0) & (q["ask"] > 0) & (q["settle"] > 0)]
            q = q[q.index < f] if cp == "P" else q[q.index > f]
            if len(q) < 4:
                continue
            dl = pd.Series({k: delta(f, k, T, r["settle"], cp) for k, r in q.iterrows()}).dropna()
            ks = (dl - p["delta"]).abs().idxmin()
            tgt = ks - p["wing"] * f if cp == "P" else ks + p["wing"] * f
            cand = [k for k in q.index if (k < ks if cp == "P" else k > ks)]
            if not cand:
                continue
            kl = min(cand, key=lambda k: abs(k - tgt))
            legs += [(-1, cp, ks, q.at[ks, "bid"]), (1, cp, kl, q.at[kl, "ask"])]
        hold = [t for t in days[i0:] if t <= x1]
        if not legs:
            skip += 1
            for t in hold[1:]:
                w *= 1 + IDLE_D
                eq[t] = w
            continue
        credit = -sum(s * px for s, _, _, px in legs)
        fee = cost * sum(OPT_FEE_PT + px * OPT_TAX for _, _, _, px in legs)
        width = max(abs(a[2] - b[2]) for a, b in zip(legs[::2], legs[1::2], strict=True))
        ml = width - credit + fee
        if credit - fee <= 0 or ml <= 0:
            skip += 1
            continue
        units = risk * w / ml  # 每點 1 元的虛擬口數
        w0, n = w, n + 1
        fs = d.loc[(x1, m), "close"]
        for t in hold:
            if t == x1:
                val = sum(s * max(0.0, fs - k if cp == "C" else k - fs) for s, cp, k, _ in legs)
                fee += cost * sum((OPT_FEE_PT + fs * FUT_TAX) for s, cp, k, _ in legs
                                  if (fs > k if cp == "C" else fs < k))
            else:
                val = 0.0
                for s, cp, k, px in legs:
                    try:
                        v = o.at[(m, cp, k, t), "settle"]
                    except KeyError:
                        v = np.nan
                    val += s * (v if v == v and v > 0 else px)
            w = w0 + units * (credit + val - fee) + w0 * IDLE_D * (hold.index(t))
            eq[t] = w
        wins += w > w0
    s = pd.Series(eq).sort_index()
    return s, {"trades": n, "win_pct": round(wins / max(n, 1) * 100, 1), "skip": skip}


def run_t4(start, end, cost=1.0, min_vol=50) -> pd.DataFrame:
    o = pd.read_pickle(lib.DATA / "txo.pkl")
    o = o[(o["date"] >= start) & (o["date"] <= end) & o["month"].str.fullmatch(r"\d{6}")]
    q = o.pivot_table(index=["date", "month", "k"], columns="cp", values=["bid", "ask", "vol"], aggfunc="last")
    q.columns = [f"{a}_{b}" for a, b in q.columns]
    f = tx().reset_index()[["date", "month", "bid", "ask"]].rename(columns={"bid": "fb", "ask": "fa"})
    q = q.reset_index().merge(f, on=["date", "month"])
    q["dte"] = (q["month"].map(expiries()) - q["date"]).dt.days
    q = q[(q["dte"] > 0) & (q["fb"] > 0) & (q["fa"] > 0)]
    conv = q["k"] - q["fa"] + q["bid_C"].where(q["bid_C"] > 0) - q["ask_P"].where(q["ask_P"] > 0)
    rev = q["fb"] - q["k"] - q["ask_C"].where(q["ask_C"] > 0) + q["bid_P"].where(q["bid_P"] > 0)
    c = cost * (2 * OPT_FEE_PT + MTX_FEE_PT + OPT_FEE_PT + MTX_FEE_PT + 3 * FUT_TAX * q["fa"])
    tax_c = cost * OPT_TAX * (q["bid_C"].fillna(0) + q["ask_P"].fillna(0))
    tax_r = cost * OPT_TAX * (q["ask_C"].fillna(0) + q["bid_P"].fillna(0))
    q["net_c"], q["net_r"] = conv - c - tax_c, rev - c - tax_r
    q["net"] = q[["net_c", "net_r"]].max(axis=1)
    q["liq"] = (q["vol_C"] >= min_vol) & (q["vol_P"] >= min_vol)
    return q


GRID = {
    "T2": [{"rule": "tsmom"}, {"rule": "donchian"}],
    "T3": [{"type": t, "delta": d, "wing": w} for t, d, w in itertools.product(("put", "condor"), (0.10, 0.20),
                                                                                (0.03, 0.06))],
}


def report(cand, p, phase, e, x):
    m = lib.metrics(e, None, per_year=252) | x
    m["excess_pct"] = round(m["ann_pct"] - 1.7, 3)
    lib.log_trial(cand, p, phase, m)
    print(cand, json.dumps(p), {k: float(m[k]) for k in ("ann_pct", "excess_pct", "mdd_pct", "vol_pct", "sharpe_excess",
                                                         "worst_day_pct")}, x, flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cand", choices=["T2", "T3", "T4"])
    ap.add_argument("--phase", default="dev", choices=["dev", "val", "holdout"])
    ap.add_argument("--only", type=int)
    ap.add_argument("--control", choices=["risk3", "trend"])
    a = ap.parse_args()
    s, e = lib.PHASES["taiex"][a.phase]
    if a.cand == "T4":
        for liq in (True, False):
            q = run_t4(s, e)
            q = q[q["liq"]] if liq else q
            hit = q[q["net"] > 0]
            m = {"liquid_only": liq, "quotes": len(q), "hits": len(hit), "hit_pct": round(len(hit) / len(q) * 100, 4),
                 "hit_days": int(hit["date"].nunique()), "days": int(q["date"].nunique()),
                 "median_pt": round(float(hit["net"].median()), 2) if len(hit) else 0,
                 "p95_pt": round(float(hit["net"].quantile(0.95)), 2) if len(hit) else 0,
                 "best_net_median_pt": round(float(q.groupby("date")["net"].max().median()), 2)}
            lib.log_trial("T4", {"min_vol": 50 if liq else 0}, a.phase, m)
            print(m)
        return
    if a.phase != "dev" and a.only is None and a.cand != "T2":
        raise SystemExit("驗證期與保留期只准跑開發期選出的那一組，請給 --only")
    for i, p in enumerate(GRID[a.cand]):
        if a.only is not None and i != a.only:
            continue
        kw = {"risk3": {"risk": 0.03}, "trend": {"trend_filter": True}}.get(a.control, {}) if a.cand == "T3" else {}
        eq, x = (run_t2 if a.cand == "T2" else run_t3)(p, s, e, **kw)
        report(a.cand, p | ({"control": a.control} if a.control else {}), a.phase, eq, x)


if __name__ == "__main__":
    main()
