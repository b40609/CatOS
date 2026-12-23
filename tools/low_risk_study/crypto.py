"""加密候選 C1–C6。用法：python -m tools.low_risk_study.crypto C1 --phase dev"""

from __future__ import annotations

import argparse
import itertools
import re
from functools import lru_cache

import numpy as np
import pandas as pd

from tools.low_risk_study import lib

BPS = 1e-4
SPOT_FEE, PERP_FEE, DELIV_FEE = 10 * BPS, 5 * BPS, 1 * BPS
SLIP = {"BTC": 2 * BPS, "ETH": 2 * BPS}
SLIP_ALT, SLIP_TAIL = 5 * BPS, 15 * BPS
Y = 365.0


def slip(c: str) -> float:
    return SLIP.get(c, SLIP_ALT)


# ---------- C1／C3：同所現貨＋永續（正向收租、反向借幣） ----------
@lru_cache(maxsize=None)
def pair(c: str) -> pd.DataFrame:
    s, p = lib.okx_4h(f"{c}-USDT"), lib.okx_4h(f"{c}-USDT-SWAP")
    f = lib.okx_funding(f"{c}-USDT-SWAP")
    d = pd.DataFrame({"s": s["close"], "p": p["close"], "ph": p["high"], "pl": p["low"]}).dropna()
    d.index = d.index + pd.Timedelta(hours=4)  # 改成收盤時間
    # 資金費歸到「結算時間所在的 4H 格」：持倉要跨過結算點才收得到
    d["f"] = f.groupby(f.index.ceil("4h")).sum().reindex(d.index).fillna(0.0)
    d["idle"] = lib.idle_step(d.index)
    return d


def carry_leg(c: str, start, end, *, n_days, hurdle, lev=0.60, cost=1.0, band=0.25, always=False, idle_on=0.0):
    """單幣正向收租 vs 活期。每天 00:00 UTC 決策，用當下已結算的資金費；成本於決策收盤價成交。"""
    d = pair(c)
    tr = d["f"].rolling(f"{n_days}D").sum() / n_days * Y * lev  # 換算成整筆資金的年化
    idle_ann = lib.lending("USDT")["lend_rate"].astype(float).rolling("7D").mean().reindex(d.index, method="ffill")
    d = d.assign(sig=tr, ia=idle_ann).loc[start:end]
    fee = cost * ((SPOT_FEE + slip(c)) + (PERP_FEE + slip(c)))
    w, q, ref, on, liq = 1.0, 0.0, 0.0, False, 0
    eq, trades, onbars = [], 0, 0
    ps = pp = None
    for t, s, p, ph, f, idle, sig, ia in zip(d.index, d.s, d.p, d.ph, d.f, d.idle, d.sig, d.ia, strict=True):
        if on:
            stop = ref * (1 + (1 - lev) / lev * 0.9)  # 空單只有自己的 USDT 保證金（acctLv=2），現貨不能抵
            if ph >= stop:  # 強平：空單平在強平價、剩下一成保證金沒收，現貨當根收盤賣掉，等下次決策再進
                w += q * (s - ps) - q * (stop - pp) - q * ref * (1 - lev) / lev * 0.1
                w -= q * s * cost * (SPOT_FEE + slip(c))
                q, on = 0.0, False
                liq += 1
                trades += 1
            else:
                w += q * (s - ps) - q * (p - pp) + q * p * f + w * idle * idle_on
            if on and abs(p / ref - 1) > band:  # 價格走遠就把兩腿一起調回目標，避免保證金耗盡
                nq = lev * w / s
                w -= abs(nq - q) * s * fee
                q, ref = nq, p
                trades += 1
            onbars += 1
        else:
            w *= 1 + idle
        if t.hour == 0 and not np.isnan(sig):
            want = always or (sig > ia + hurdle if not on else sig > ia + hurdle - 0.02)
            if want and not on:
                w -= lev * w * fee
                q, ref, on = lev * w / s, p, True
                trades += 1
            elif on and not want:
                w -= q * s * fee
                q, on = 0.0, False
                trades += 1
        ps, pp = s, p
        eq.append(w)
    e = pd.Series(eq, index=d.index)
    return e, {"trades": trades, "on_pct": round(onbars / len(d) * 100, 1), "liquidations": liq}


def idle_eq(index) -> pd.Series:
    return pd.Series(np.cumprod(1 + lib.idle_step(index)), index=index)


def daily(e: pd.Series) -> pd.Series:
    return e[e.index.hour == 0]


def summarize(e: pd.Series, extra: dict) -> dict:
    """報酬用日頻；回撤另列逐根（4H 或 1H），過關標準以逐根為準。"""
    d = daily(e)
    m = lib.metrics(d, daily(idle_eq(e.index)))
    return m | {"mdd_bar_pct": lib.max_dd_pct(e)} | extra


def run_c1(p, start, end, **kw):
    coins = p.get("coins", ["BTC", "DOGE", "LINK"])
    es, xs = [], []
    for c in coins:
        e, x = carry_leg(c, start, end, n_days=p["n"], hurdle=p["h"], always=p.get("always", False), **kw)
        es.append(e)
        xs.append(x)
    e = pd.concat(es, axis=1).mean(axis=1)
    return e, {"on_pct": round(float(np.mean([x["on_pct"] for x in xs])), 1),
               "trades": sum(x["trades"] for x in xs), "liquidations": sum(x["liquidations"] for x in xs)}


def run_c3(p, start, end, cost=1.0, lev=0.60):
    """反向：借幣賣現貨、多永續。只在負資金費年化 > 借幣利率 + T 時開；賣幣所得不計息。"""
    es, on_tot, tr = [], [], 0
    for c in ["BTC", "ETH", "XRP", "DOGE", "LINK"]:
        d = pair(c)
        br = lib.lending(c)["borrow_rate"].astype(float).reindex(d.index, method="ffill").bfill()
        sig = -d["f"].rolling(f"{p['n']}D").sum() / p["n"] * Y - br
        d = d.assign(sig=sig, br=br).loc[start:end]
        fee = cost * ((SPOT_FEE + slip(c)) + (PERP_FEE + slip(c)))
        w, q, on, eq, n_on = 1.0, 0.0, False, [], 0
        ps = pp = None
        for t, s, px, f, idle, sg, b in zip(d.index, d.s, d.p, d.f, d.idle, d.sig, d.br, strict=True):
            if on:
                w += -q * (s - ps) + q * (px - pp) - q * px * f - q * s * b * 4 / 8760
                n_on += 1
            else:
                w *= 1 + idle
            if t.hour % 8 == 0 and not np.isnan(sg):
                if not on and sg > p["t"]:
                    w -= lev * w * fee
                    q, on = lev * w / s, True
                    tr += 1
                elif on and sg < 0:
                    w -= q * s * fee
                    q, on = 0.0, False
                    tr += 1
            ps, pp = s, px
            eq.append(w)
        es.append(pd.Series(eq, index=d.index))
        on_tot.append(n_on / len(d) * 100)
    return pd.concat(es, axis=1).mean(axis=1), {"on_pct": round(float(np.mean(on_tot)), 2), "trades": tr}


# ---------- C4／C5：季度交割合約（Binance 到期合約，含已到期） ----------
@lru_cache(maxsize=None)
def dated_okx(mkt: str, c: str) -> dict[pd.Timestamp, pd.Series]:
    """OKX 交割合約（cm 幣本位、um USDT 本位），含當月尾段。月檔在 2023-08 以前合約名稱錯置（用匯出當天的系列名回填），只取 2023-08-20 之後。"""
    fam = f"{c}-USD" + ("T" if mkt == "um" else "")
    d = pd.concat([pd.read_csv(f) for f in sorted((lib.DATA / "okx_futures" / fam).glob("*.csv"))])
    d["t"] = pd.to_datetime(d["ts"], unit="ms", utc=True) + pd.Timedelta(hours=4)
    d = d[(d["t"] >= "2023-08-21") & (d["vol"] > 0)]
    out = {}
    for inst, g in d.groupby("inst"):
        exp = pd.to_datetime(inst[-6:], format="%y%m%d", utc=True) + pd.Timedelta(hours=8)
        k = g.drop_duplicates("t").set_index("t")["close"].sort_index()
        out[exp] = k[k.index <= exp]
    return dict(sorted(out.items()))


@lru_cache(maxsize=None)
def dated(mkt: str, c: str) -> dict[pd.Timestamp, pd.Series]:
    base = f"{mkt}_{c}USD" + ("T" if mkt == "um" else "")
    out = {}
    for name in {f.stem for d in ("dated", "dated_tail") for f in (lib.DATA / "binance" / d).glob(f"{base}_*.csv")}:
        m = re.search(r"_(\d{6})$", name)
        if not m:
            continue
        exp = pd.to_datetime(m.group(1), format="%y%m%d", utc=True) + pd.Timedelta(hours=8)
        k = lib.bn_4h(name)
        k = k[k["quote_vol"] > 0]["close"]
        k.index = k.index + pd.Timedelta(hours=4)
        if len(k):
            out[exp] = k[k.index <= exp]
    return dict(sorted(out.items()))


@lru_cache(maxsize=None)
def spot_close(c: str) -> pd.Series:
    s = lib.bn_4h(f"spot_{c}USDT")["close"]
    s.index = s.index + pd.Timedelta(hours=4)
    return s


def run_c4(p, start, end, cost=1.0, coins=("BTC", "ETH"), venue="binance", confirm=False):
    """買現貨＋空季度。cm：1 倍幣本位，整筆資金都是部位；um：60% 部位。抱到期，每天 08:00 UTC 決策。

    confirm：冷門合約的收盤是最後一筆成交，可能和現貨差好幾分鐘，會出現成交不到的假價差。
    開啟後，前一根和這一根都要過門檻，並用兩者較低的價差成交。
    """
    mode, h = p["mode"], p["h"]
    lev = 0.98 if mode == "cm" else 0.60
    es, tr, on_pct, log, still, stale = [], 0, [], [], [], 0
    for c in coins:
        if venue == "okx":
            S = lib.okx_4h(f"{c}-USDT")["close"]
            S.index = S.index + pd.Timedelta(hours=4)
            S, ks = S.loc[start:end], dated_okx(mode, c)
        else:
            S, ks = spot_close(c).loc[start:end], dated(mode, c)
        idle = lib.idle_step(S.index)
        ia = lib.lending("USDT")["lend_rate"].astype(float).rolling("7D").mean().reindex(S.index, method="ffill")
        fs, ff = cost * (SPOT_FEE + slip(c)), cost * (PERP_FEE + slip(c))
        fd = cost * DELIV_FEE
        w = 1.0
        pos = None
        eq, n_on = [], 0
        for i, (t, s) in enumerate(S.items()):
            if pos:
                k = pos["k"]
                f = k.get(t, np.nan)
                if np.isnan(f):
                    stale += t < pos["exp"]
                    f = pos["lf"] + (s - pos["ls"])  # 缺格：沿用上一格基差
                if t >= pos["exp"]:
                    f = s
                # 幣本位 1 倍：q×F0/F_t 枚幣；U 本位：q 枚現貨＋等量空單
                val = pos["q"] * pos["f0"] * s / f if mode == "cm" else pos["q"] * (s - f + pos["f0"])
                w = pos["cash"] + val
                pos["lf"], pos["ls"] = f, s
                n_on += 1
                if mode == "um" and f / pos["ref"] - 1 > 0.40:
                    nq = lev * w / s
                    w -= abs(pos["q"] - nq) * s * (fs + ff)
                    pos.update(q=nq, f0=f, ref=f, cash=w - nq * f)
                    # 重設後以現價重新對齊：價值 = q*(s-f+f0)，此時等於 q*s
                    pos["cash"] = w - nq * s
                    tr += 1
                if t >= pos["exp"]:
                    # 幣本位：到期手上剩 q×F0/S 枚幣，市值固定是 q×F0，不是 q×S
                    out = pos["q"] * (pos["f0"] if mode == "cm" else s)
                    w -= out * fd
                    log.append((c, pos["t0"], pos["exp"], pos["net_ann"]))
                    pos = {"done": True, "out": out}
            else:
                w *= 1 + idle[i]
            if (pos is None or pos.get("done")) and t.hour == 8:
                best = None
                rolled = bool(pos)
                for exp, k in ks.items():
                    dte = (exp - t).total_seconds() / 86400
                    if 14 <= dte <= 200 and t in k.index:
                        f = k[t]
                        if confirm:
                            t0 = t - pd.Timedelta(hours=4)
                            if t0 not in k.index or t0 not in S.index:
                                continue
                            f = min(f, k[t0] / S[t0] * s)
                        c_all = (0 if rolled else fs) + ff + fs + fd
                        net = ((f / s - 1) - c_all) * lev * Y / dte
                        if best is None or net > best[0]:
                            best = (net, exp, k, f)
                if best and best[0] > ia[t] + h:
                    # 新倉買足現貨；續倉只補買或賣掉差額
                    w -= lev * w * ff + (abs(lev * w - pos["out"]) if rolled else lev * w) * fs
                    q = lev * w / s
                    pos = {"q": q, "f0": best[3], "ref": best[3], "exp": best[1], "k": best[2], "lf": best[3], "ls": s,
                           "cash": w - q * s, "t0": t, "net_ann": round(best[0] * 100, 2)}
                    tr += 1
                elif rolled:
                    w -= pos["out"] * fs
                    pos = None
            elif pos and pos.get("done"):
                w -= pos["out"] * fs
                pos = None
            eq.append(w)
        if pos:
            still.append((c, str(pos["t0"].date()), str(pos["exp"].date()), pos["net_ann"],
                          round((pos["lf"] / pos["ls"] - 1) * 100, 2)))
        es.append(pd.Series(eq, index=S.index))
        on_pct.append(n_on / len(S) * 100)
    e = pd.concat(es, axis=1).ffill().mean(axis=1)
    return e, {"on_pct": round(float(np.mean(on_pct)), 1), "trades": tr, "stale_bars": stale, "last": str(e.index[-1])[:16],
               "open": still,
               "entries": [(a, str(b.date()), str(x.date()), n) for a, b, x, n in log]}


def run_c5(p, start, end, cost=1.0, coins=("BTC", "ETH")):
    """永續對季度（都用 USDT 保證金、名目 1 倍）。近 30 天資金費年化 − 季度基差年化 的差距超過 X 才做。"""
    es, tr, on_pct = [], 0, []
    for c in coins:
        P = lib.bn_4h(f"um_{c}USDT")["close"]
        P.index = P.index + pd.Timedelta(hours=4)
        fr = pd.read_csv(lib.DATA / "binance" / "funding" / f"{c}USDT.csv")
        fr.index = pd.to_datetime(fr["ts"], unit="ms", utc=True).dt.round("1h")
        f8 = fr["rate"].groupby(fr.index.ceil("4h")).sum()
        fann = f8.rolling("30D").sum() / 30 * Y
        P = P.loc[start:end]
        idle = lib.idle_step(P.index)
        ks = dated("um", c)
        fee = cost * 2 * (PERP_FEE + slip(c))
        w, pos, eq, n_on = 1.0, None, [], 0
        lp = None
        for i, (t, px) in enumerate(P.items()):
            fnow = f8.get(t, 0.0)
            if pos:
                d = pos["k"].get(t, np.nan)
                d = pos["ld"] + (px - lp) if np.isnan(d) else d
                # side=+1：空永續、多季度
                w += pos["side"] * pos["q"] * ((d - pos["ld"]) - (px - lp) + px * fnow)
                pos["ld"] = d
                n_on += 1
            else:
                w *= 1 + idle[i]
            lp = px
            if t.hour == 0:
                fa = fann.asof(t)
                if pos:
                    dte = (pos["exp"] - t).total_seconds() / 86400
                    gap = fa - (pos["ld"] / px - 1) * Y / max(dte, 1)
                    if dte <= 7 or gap * pos["side"] < 0:
                        w -= pos["q"] * px * fee
                        pos = None
                        tr += 1
                if not pos:
                    for exp, k in ks.items():
                        dte = (exp - t).total_seconds() / 86400
                        if 45 <= dte <= 200 and t in k.index:
                            gap = fa - (k[t] / px - 1) * Y / dte
                            if abs(gap) > p["x"]:
                                w -= w * fee
                                pos = {"side": 1 if gap > 0 else -1, "q": w / px, "k": k, "exp": exp, "ld": k[t]}
                                tr += 1
                            break
            eq.append(w)
        es.append(pd.Series(eq, index=P.index))
        on_pct.append(n_on / len(P) * 100)
    return pd.concat(es, axis=1).ffill().mean(axis=1), {"on_pct": round(float(np.mean(on_pct)), 1), "trades": tr}


# ---------- C6：USDC 脫鉤回歸 ----------
def run_c6(p, start, end, cost=1.0, fee=SPOT_FEE):
    k = lib._idx(pd.read_csv(lib.DATA / "okx" / "candles_USDC-USDT_1H.csv"))["close"]
    k.index = k.index + pd.Timedelta(hours=1)
    k = k.loc[start:end]
    idle = lib.idle_step(k.index)
    w, on, eq, tr, n_on, lp = 1.0, False, [], 0, 0, None
    for i, (_, x) in enumerate(k.items()):
        if on:
            w *= x / lp
            n_on += 1
        else:
            w *= 1 + idle[i]
        if not on and x <= 1 - p["d"] * BPS:
            w *= 1 - cost * fee
            on, tr = True, tr + 1
        elif on and x >= 1 - p["e"] * BPS:
            w *= 1 - cost * fee
            on, tr = False, tr + 1
        lp = x
        eq.append(w)
    return pd.Series(eq, index=k.index), {"on_pct": round(n_on / len(k) * 100, 1), "trades": tr}


GRID = {
    "C1": [{"n": n, "h": h} for n, h in itertools.product((7, 14, 30), (0.0, 0.02, 0.04))],
    "C3": [{"n": n, "t": t} for n, t in itertools.product((3, 7), (0.10, 0.30))],
    "C4": [{"mode": m, "h": h} for m, h in itertools.product(("um", "cm"), (0.0, 0.02, 0.04))],
    "C5": [{"x": x} for x in (0.04, 0.08)],
    "C6": [{"d": d, "e": e} for d, e in itertools.product((10, 20, 50), (0, 5))],
}
RUN = {"C1": run_c1, "C3": run_c3, "C4": run_c4, "C5": run_c5, "C6": run_c6}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cand", choices=list(GRID))
    ap.add_argument("--phase", default="dev", choices=["dev", "val", "holdout"])
    ap.add_argument("--only", type=int, help="只跑第幾組（驗證期／保留期必填）")
    ap.add_argument("--venue", default="binance", choices=["binance", "okx"], help="C4 用哪一家的交割合約")
    ap.add_argument("--cost", type=float, default=1.0)
    ap.add_argument("--zero-fee", action="store_true", help="C6 的 USDC-USDT 零手續費情境")
    ap.add_argument("--confirm", action="store_true", help="C4 保守成交：連兩根過門檻、用較低價差")
    a = ap.parse_args()
    if a.phase != "dev" and a.only is None:
        raise SystemExit("驗證期與保留期只准跑開發期選出的那一組，請給 --only")
    start, end = lib.PHASES["crypto"][a.phase]
    for i, p in enumerate(GRID[a.cand]):
        if a.only is not None and i != a.only:
            continue
        kw = {"venue": a.venue, "confirm": a.confirm} if a.cand == "C4" else {"fee": 0.0} if a.zero_fee and a.cand == "C6" else {}
        if a.venue == "okx":
            start = max(start, "2023-08-22")
        e, x = RUN[a.cand](p, start, end, cost=a.cost, **kw)
        ent = x.pop("entries", None)
        p = p | kw | {"cost": a.cost}
        m = summarize(e, x)
        lib.log_trial(a.cand, p, a.phase, m)
        print(i, p, {k: float(m[k]) for k in ("ann_pct", "idle_pct", "excess_pct", "mdd_pct", "mdd_bar_pct",
                                              "sharpe_excess")}, x)
        for r in ent or []:
            print("   ", *r)


if __name__ == "__main__":
    main()
