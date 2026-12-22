"""T1 個股／ETF 期貨收租：抱現股、空近月期貨，每月到期前一交易日用收盤最後買賣價轉倉。

轉倉價差 = 次月最後買價 / 近月最後賣價 − 1（同一時間 13:45 的報價，沒有現股 13:30 收盤的時差問題）。
現金股利由期交所調整買賣雙方權益數，對沖後中性；另扣股利稅負 0.15%/年。
"""

from __future__ import annotations

import argparse
import html
import json
import re

import numpy as np
import pandas as pd

from tools.low_risk_study import lib

NON_STOCK = {"XIF", "T5F", "GTF", "E4F", "BTF", "SOF", "UDF", "UNF", "SPF", "F1F", "SXF", "SHF", "TJF", "RHF", "RTF",
             "XEF", "XJF", "XBF", "XAF", "GDF", "TGF", "BRF", "TMF", "I5F", "G2F", "M1F", "ZEF", "ZFF", "CPF", "GBF",
             "MSF", "ZGF"}
FEE_STOCK, TAX_STOCK, TAX_ETF, FUT_TAX = 0.001425, 0.003, 0.001, 0.00002
CAP = 1.30  # 每 1 元現股另備 20% 期貨保證金＋10% 追繳緩衝
DIV_DRAG = 0.0015 / 12
IDLE = 0.010
YEAR = 12.0


def meta() -> dict[str, dict]:
    """期交所現行股票期貨清單：代碼根 → 證券代號、名稱、股數、是否 ETF。"""
    p = lib.DATA / "ssf_list.html"
    if not p.exists():
        from tools.low_risk_study.fetch import get, write
        write(p, get("https://www.taifex.com.tw/cht/2/stockLists").content)
    t = p.read_text(encoding="utf-8", errors="replace")
    out = {}
    for r in re.findall(r"<tr[^>]*>(.*?)</tr>", t, flags=re.S):
        c = [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", x))).strip()
             for x in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", r, flags=re.S)]
        if len(c) >= 12 and re.fullmatch(r"[A-Z]{2}", c[0]):
            out[c[0]] = {"id": c[2], "name": c[3], "etf": bool(c[9] or c[10]), "unit": int(c[11].replace(",", ""))}
    return out


def rolls() -> pd.DataFrame:
    """每個代碼、每個月的轉倉報價。"""
    cache = lib.DATA / "ssf_rolls.pkl"
    if cache.exists():
        return pd.read_pickle(cache)
    d = pd.read_pickle(lib.DATA / "futures.pkl")
    d = d[d["code"].str.fullmatch(r"[A-Z]{2}F") & ~d["code"].isin(NON_STOCK) & d["month"].str.fullmatch(r"\d{6}")]
    exp = d.groupby("month")["date"].max()  # 該月份合約最後出現日＝最後交易日
    exp = exp[exp.index <= "202612"]
    days = np.array(sorted(d["date"].unique()))
    vol20 = d.groupby(["code", "date"])["vol"].sum()
    out = []
    for m, e in exp.items():
        i = int(np.searchsorted(days, e))
        if i == 0:
            continue
        t = days[i - 1]
        nxt = (pd.Period(m, "M") + 1).strftime("%Y%m")
        x = d[d["date"] == t].set_index("code")
        a, b = x[x["month"] == m], x[x["month"] == nxt]
        j = a.join(b, suffixes=("_n", "_x"), how="inner")
        v = vol20[vol20.index.get_level_values(1).isin(days[max(0, i - 21): i - 1])].groupby(level=0).mean()
        j = j.assign(date=t, exp=e, vol20=v.reindex(j.index))
        out.append(j.reset_index()[["code", "date", "exp", "bid_x", "ask_x", "bid_n", "ask_n", "close_n", "close_x",
                                    "settle_n", "settle_x", "vol_x", "oi_x", "vol20"]])
    r = pd.concat(out, ignore_index=True)
    ok = (r["bid_x"] > 0) & (r["ask_n"] > 0) & (r["ask_n"] < r["bid_n"] * 1.03) & (r["ask_x"] < r["bid_x"] * 1.03)
    r["yld"] = np.where(ok, r["bid_x"] / r["ask_n"] - 1, np.nan)
    r["mid"] = np.where(ok, (r["bid_x"] + r["ask_x"]) / (r["bid_n"] + r["ask_n"]) - 1, np.nan)
    r.to_pickle(cache)
    return r


def run(p, start, end, cost=1.0, detail=False):
    r, mt = rolls(), meta()
    Y = r.pivot(index="date", columns="code", values="yld").sort_index()
    V = r.pivot(index="date", columns="code", values="vol20").sort_index()
    PX = r.pivot(index="date", columns="code", values="ask_n").sort_index()
    look = p.get("n", 3)
    sig = Y.rolling(look, min_periods=look).mean().shift(1)  # 只用這次轉倉日之前的資料
    etf = {c: mt.get(c[:2], {}).get("etf", c in ("NYF", "NZF", "OAF", "OBF", "OCF", "ODF", "OEF")) for c in Y.columns}
    fixed = p.get("fixed")
    k = len(fixed) if fixed else p["k"]
    dates = Y.loc[start:end].index
    w, hold, eq, log, sw, cap = 1.0, [], [(dates[0], 1.0)], [], 0, []
    for i, t in enumerate(dates):
        if fixed:
            new = [c for c in fixed if c in Y.columns and not np.isnan(Y.at[t, c])]
        else:
            g = sig.loc[t]
            g = g[(V.loc[t] >= 200) & Y.loc[t].notna() & g.notna()].sort_values(ascending=False, kind="stable")
            # 換股要付 0.6% 左右，新標的要在一年內補得回來才換
            keep = [c for c in hold if c in g.index and g[c] > 0]
            rest = [c for c in g.index if c not in keep and g[c] * YEAR * 1 > 0.01 * CAP]
            new = keep + rest[: k - len(keep)]
            if len(keep) == k and rest:
                worst = min(keep, key=lambda c: g[c])
                rt = 2 * FEE_STOCK + (TAX_ETF if etf[worst] else TAX_STOCK)
                if (g[rest[0]] - g[worst]) * YEAR > rt * 1.5:
                    new = [c for c in keep if c != worst] + [rest[0]]
        ret = 0.0
        for c in set(hold) | set(new):
            px = PX.at[t, c] if c in PX.columns else np.nan
            unit = mt.get(c[:2], {}).get("unit", 2000)
            ffee = (10 if unit <= 1000 else 50) / (unit * px) if px == px else 0.001
            if c not in hold:
                ret -= cost * FEE_STOCK / k / CAP
                sw += 1
            if c in new:
                # 首次進場只空次月一邊；近月到期前一天的賣價當作買現股的價格。之後每月轉倉是兩邊
                legs = 2 if c in hold else 1
                ret += (Y.at[t, c] - cost * legs * (ffee + FUT_TAX) - DIV_DRAG) / k / CAP
                log.append((t, c, Y.at[t, c]))
            else:
                y = Y.at[t, c] if t in Y.index and c in Y.columns else np.nan
                ret -= cost * (FEE_STOCK + (TAX_ETF if etf[c] else TAX_STOCK) + ffee + FUT_TAX) / k / CAP
                ret -= (0.005 if y != y else 0.0) / k / CAP  # 標的消失或報價斷掉，多扣 0.5%
        cap.append(sum(mt.get(c[:2], {}).get("unit", 2000) * PX.at[t, c] for c in new) * CAP)
        ret += IDLE / YEAR * (1 - len(new) / k)
        hold = new
        nd = dates[i + 1] if i + 1 < len(dates) else t + pd.Timedelta(days=30)
        w *= 1 + ret
        eq.append((nd, w))
    e = pd.Series(dict(eq))
    x = {"rolls": len(dates), "switch": sw, "cap_twd_median": int(np.median(cap)) if cap else 0}
    return (e, x, log) if detail else (e, x)


GRID = [{"fixed": ["CDF"]}, {"fixed": ["NYF"]}, {"k": 5, "n": 3}, {"k": 5, "n": 6}, {"k": 10, "n": 3}, {"k": 10, "n": 6}]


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
        s, e = lib.PHASES["ssf"][a.phase]
        if p.get("fixed") == ["NYF"] and a.phase == "dev":
            s = "2014-11-01"  # 0050 期貨 2014-10 才上市
        eq, x = run(p, s, e)
        m = lib.metrics(eq, lib.flat_bench(eq.index, 0.017), per_year=12) | x
        lib.log_trial("T1", p, a.phase, m)
        print(i, json.dumps(p), {k: float(m[k]) for k in ("ann_pct", "excess_pct", "mdd_pct", "vol_pct")}, x, flush=True)


if __name__ == "__main__":
    main()
