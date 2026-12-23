"""C2 廣池收租：Binance 全部 USDT 永續（含已下架）＋同名現貨，每週一 00:00 UTC 換倉。"""

from __future__ import annotations

import argparse
import itertools
import re

import numpy as np
import pandas as pd

from tools.low_risk_study import lib
from tools.low_risk_study.crypto import PERP_FEE, SLIP, SLIP_TAIL, SPOT_FEE, idle_eq

CACHE = lib.DATA / "cache_wide.pkl"
MULT = re.compile(r"^(1000000|1000|1M)(?=[A-Z])")
STABLE = {"USDC", "BUSD", "TUSD", "FDUSD", "USDP", "DAI", "USTC", "UST", "EUR", "GBP", "AEUR", "USDE", "USD1", "XUSD",
          "BTCDOM", "DEFI", "FOOTBALL", "BLUEBIRD", "PAXG", "XAUT"}


def panel() -> dict[str, pd.DataFrame]:
    if CACHE.exists():
        return pd.read_pickle(CACHE)
    d = lib.DATA / "binance"
    cols = {k: {} for k in ("s", "p", "ph", "vs", "vp", "f")}
    for fp in sorted((d / "um1d").glob("*.csv")):
        sym = fp.stem
        base = sym[:-4]
        spot = d / "spot1d" / f"{sym}.csv"
        if not spot.exists():
            spot = d / "spot1d" / f"{MULT.sub('', base)}USDT.csv"
        fund = d / "funding" / f"{sym}.csv"
        if MULT.sub("", base) in STABLE or not spot.exists() or not fund.exists():
            continue
        p, s, f = pd.read_csv(fp), pd.read_csv(spot), pd.read_csv(fund)
        if min(len(p), len(s), len(f)) < 100:
            continue
        for x in (p, s):  # 2025 起現貨檔時間戳改為微秒
            x["ts"] = np.where(x["ts"] > 10**14, x["ts"] // 1000, x["ts"])
            x.index = pd.to_datetime(x["ts"], unit="ms", utc=True)
        p, s = p[(p["quote_vol"] > 0) & ~p.index.duplicated()], s[(s["quote_vol"] > 0) & ~s.index.duplicated()]
        fi = pd.to_datetime(f["ts"], unit="ms", utc=True).dt.round("1h")
        fd = f["rate"].groupby((fi.dt.ceil("1D") - pd.Timedelta(days=1)).values).sum()
        fd.index = pd.DatetimeIndex(fd.index).tz_localize("UTC") if fd.index.tz is None else fd.index
        cols["s"][base], cols["p"][base], cols["ph"][base] = s["close"], p["close"], p["high"]
        cols["vs"][base], cols["vp"][base], cols["f"][base] = s["quote_vol"], p["quote_vol"], fd
    out = {k: pd.DataFrame(v).sort_index() for k, v in cols.items()}
    ix = out["p"].index
    out = {k: v.reindex(ix) for k, v in out.items()}
    pd.to_pickle(out, CACHE)
    return out


def run(p, start, end, cost=1.0, lev=0.60, delist_penalty=0.02):
    D = panel()
    S, P, PH, F = D["s"], D["p"], D["ph"], D["f"].fillna(0.0)
    vol = pd.concat([D["vs"], D["vp"]]).groupby(level=0).min().rolling(30, min_periods=30).median()
    age = P.notna().cumsum().where(S.notna())
    sig = F.rolling(p["n"]).mean() * 365 * lev
    ia = lib.lending("USDT")["lend_rate"].astype(float).rolling("7D").mean()
    days = P.loc[start:end].index
    allix = P.index
    idle = lib.idle_step(days + pd.Timedelta(days=1))
    w, hold, eq = 1.0, {}, []
    turn, liq, n_on, worst_jump, delist, names = 0.0, 0, 0.0, 0.0, 0, {}
    for i, d in enumerate(days):
        j = allix.get_loc(d)
        # 1) 這一天的損益（部位是昨天收盤後換好的）
        pnl, loss_hi, gross = 0.0, 0.0, 0.0
        for c, h in list(hold.items()):
            s1, p1 = S.iat[j, h["ci"]], P.iat[j, h["ci"]]
            if np.isnan(s1) or np.isnan(p1):
                pnl -= h["n"] * delist_penalty
                delist += 1
                del hold[c]
                continue
            pnl += h["n"] * ((s1 / h["s"] - 1) - (p1 / h["p"] - 1)) + h["n"] * p1 / h["p"] * F.iat[j, h["ci"]]
            jump = PH.iat[j, h["ci"]] / h["p0"] - 1
            loss_hi += h["n0"] * jump
            worst_jump = max(worst_jump, jump)
            gross += h["n"]
            h["n"] *= p1 / h["p"]
            h["s"], h["p"] = s1, p1
        if hold and (1 - lev) * w - loss_hi < 0.05 * gross:
            liq += 1  # 全部空單同時摸到當日最高價，保證金不足（最壞假設）
        used = min(1.0, len(hold) / p["k"])
        n_on += used
        w += pnl + w * idle[i] * (1 - used)
        # 2) 週日收盤（=週一 00:00 UTC）換倉
        if d.weekday() == 6:
            v = vol.iloc[j]
            ok = (age.iloc[j] >= 90) & S.iloc[j].notna() & P.iloc[j].notna()
            top = v[ok].nlargest(p["m"]).index
            g = sig.iloc[j][top].dropna()
            g = g[g > float(ia.asof(d + pd.Timedelta(days=1)))].sort_values(ascending=False, kind="stable")
            keep = [c for c in hold if c in g.index[: 2 * p["k"]]]
            new = keep + [c for c in g.index if c not in keep]
            new = new[: p["k"]]
            tgt = lev * w / p["k"]
            for c in set(hold) | set(new):
                sl = SLIP.get(c, SLIP_TAIL)
                fee = cost * (SPOT_FEE + PERP_FEE + 2 * sl)
                cur = hold[c]["n"] if c in hold else 0.0
                t = tgt if c in new else 0.0
                if c in hold and c in new and abs(cur / tgt - 1) < 0.15:
                    continue
                w -= abs(t - cur) * fee
                turn += abs(t - cur)
                if t:
                    ci = S.columns.get_loc(c)
                    hold[c] = {"n": t, "ci": ci, "s": S.iat[j, ci], "p": P.iat[j, ci], "p0": P.iat[j, ci], "n0": t}
                    names[c] = names.get(c, 0) + 1
                elif c in hold:
                    del hold[c]
        eq.append(w)
    e = pd.Series(eq, index=days + pd.Timedelta(days=1))
    yrs = len(days) / 365
    return e, {"on_pct": round(n_on / len(days) * 100, 1), "turnover_x_yr": round(turn / yrs, 1), "liq_days": liq,
               "worst_jump_pct": round(worst_jump * 100, 1), "delist": delist,
               "top": sorted(names, key=names.get, reverse=True)[:12]}


GRID = [{"n": n, "k": k, "m": m} for n, k, m in itertools.product((7, 30), (5, 10, 20), (50, 100))]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", default="dev", choices=["dev", "val", "holdout"])
    ap.add_argument("--only", type=int)
    a = ap.parse_args()
    if a.phase != "dev" and a.only is None:
        raise SystemExit("驗證期與保留期只准跑開發期選出的那一組，請給 --only")
    for i, p in enumerate(GRID):
        if a.only is not None and i != a.only:
            continue
        e, x = run(p, *lib.PHASES["crypto"][a.phase])
        m = lib.metrics(e, idle_eq(e.index)) | x
        lib.log_trial("C2", p, a.phase, m)
        print(i, p, {k: float(m[k]) for k in ("ann_pct", "idle_pct", "excess_pct", "mdd_pct", "sharpe_excess")}, x,
              flush=True)


if __name__ == "__main__":
    main()
