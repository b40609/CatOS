"""C7：用即時報價快照檢查幣本位期權的平價與盒式價差，有沒有扣吃單成本後仍可成交的無風險價差。"""

from __future__ import annotations

import gzip
import json
import re

import numpy as np
import pandas as pd

from tools.low_risk_study import lib

OPT_FEE, OPT_CAP, FUT_FEE = 0.0003, 0.125, 0.0005  # 期權吃單：名目 0.03%，上限權利金 12.5%；期貨吃單 0.05%
MONTHS = {m: i + 1 for i, m in enumerate("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split())}


def num(x) -> float:
    return float(x) if x not in (None, "", "0", 0) else np.nan


def parse(name: str):
    if m := re.match(r"(BTC|ETH)-USD-(\d{6})(?:-(\d+)-([CP]))?$", name):
        exp = pd.to_datetime(m[2], format="%y%m%d", utc=True)
    elif m := re.match(r"(BTC|ETH)-(\d{1,2}[A-Z]{3}\d{2})(?:-(\d+)-([CP]))?$", name):
        d = re.match(r"(\d+)([A-Z]{3})(\d\d)", m[2])
        exp = pd.Timestamp(2000 + int(d[3]), MONTHS[d[2]], int(d[1]), tz="UTC")
    else:
        return None
    return m[1], exp + pd.Timedelta(hours=8), float(m[3]) if m[3] else None, m[4]


def books(snap: dict, venue: str, ccy: str):
    """回傳（期權寬表：index=(到期,履約價)，欄 Cb Ca Pb Pa 與掛單量；期貨 {到期:(買,賣)}）。"""
    if venue == "okx":
        opt = [(r["instId"], num(r["bidPx"]), num(r["askPx"]), num(r["bidSz"]), num(r["askSz"])) for r in
               snap[f"okx_opt_{ccy}"]]
        fut = [(r["instId"], num(r["bidPx"]), num(r["askPx"])) for r in snap["okx_FUTURES"]]
    else:
        opt = [(r["instrument_name"], num(r["bid_price"]), num(r["ask_price"]), np.nan, np.nan) for r in
               snap[f"drb_opt_{ccy}"]]
        fut = [(r["instrument_name"], num(r["bid_price"]), num(r["ask_price"])) for r in snap[f"drb_fut_{ccy}"]]
    rows: dict = {}
    for n, b, a, bs, az in opt:
        if (p := parse(n)) and p[3]:
            rows.setdefault((p[1], p[2]), {}).update({p[3] + "b": b, p[3] + "a": a, p[3] + "bs": bs, p[3] + "as": az})
    futs = {p[1]: (b, a) for n, b, a in fut if (p := parse(n)) and p[0] == ccy and p[3] is None}
    return pd.DataFrame.from_dict(rows, orient="index").sort_index(), futs


def fee(px):
    return np.minimum(OPT_FEE, OPT_CAP * px)


def parity(d: pd.DataFrame, futs: dict) -> pd.DataFrame:
    """每 1 枚名目的鎖定利潤（幣計）。A：買 C 賣 P 空期貨；B：賣 C 買 P 多期貨。"""
    out = []
    for exp, g in d.groupby(level=0):
        if exp not in futs:
            continue
        fb, fa = futs[exp]
        k = g.index.get_level_values(1).to_numpy(float)
        a = 1 - k / fb - (g["Ca"] - g["Pb"]) - fee(g["Ca"]) - fee(g["Pb"]) - FUT_FEE * k / fb
        b = k / fa - 1 + (g["Cb"] - g["Pa"]) - fee(g["Cb"]) - fee(g["Pa"]) - FUT_FEE * k / fa
        out += [pd.DataFrame({"exp": exp, "k": k, "side": s, "edge": v.to_numpy()}) for s, v in (("A", a), ("B", b))]
    return pd.concat(out, ignore_index=True).dropna() if out else pd.DataFrame(columns=["exp", "k", "side", "edge"])


def boxes(d: pd.DataFrame, spot: float, now: pd.Timestamp) -> pd.DataFrame:
    """買盒（借出美元）與賣盒（借入美元）的年化利率，含四腿吃單費與到期價內腿交割費。"""
    out = []
    for exp, g in d.groupby(level=0):
        t = (exp - now).total_seconds() / 86400 / 365
        g = g.dropna(subset=["Ca", "Cb", "Pa", "Pb"])
        k = g.index.get_level_values(1).to_numpy(float)
        if t < 7 / 365 or len(k) < 2:
            continue
        i, j = np.triu_indices(len(k), 1)
        x = {c: g[c].to_numpy() for c in ("Ca", "Cb", "Pa", "Pb")}
        w = k[j] - k[i]
        ok = w >= 0.10 * spot
        i, j, w = i[ok], j[ok], w[ok]
        buy = x["Ca"][i] - x["Cb"][j] + x["Pa"][j] - x["Pb"][i]
        buy = buy + fee(x["Ca"][i]) + fee(x["Cb"][j]) + fee(x["Pa"][j]) + fee(x["Pb"][i])
        sell = x["Cb"][i] - x["Ca"][j] + x["Pb"][j] - x["Pa"][i]
        sell = sell - fee(x["Cb"][i]) - fee(x["Ca"][j]) - fee(x["Pb"][j]) - fee(x["Pa"][i])
        settle = 2 * 0.0002 * spot  # 到期最多兩腿價內
        with np.errstate(invalid="ignore", divide="ignore"):
            lend = ((w - settle) / (buy * spot) - 1) / t
            borrow = ((w + settle) / (sell * spot) - 1) / t
        out.append(pd.DataFrame({"exp": exp, "k1": k[i], "k2": k[j], "lend": lend, "borrow": borrow}))
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame()


def main() -> None:
    files = sorted((lib.DATA / "snapshots").glob("*.json.gz"))
    res: dict = {"snapshots": len(files), "rows": {}}
    acc: dict = {}
    for f in files:
        s = json.loads(gzip.decompress(f.read_bytes()))
        now = pd.to_datetime(s["ts"], unit="ms", utc=True)
        res.setdefault("first", str(now)[:16])
        res["last"] = str(now)[:16]
        for ccy in ("BTC", "ETH"):
            spot = next(float(r["askPx"]) for r in s["okx_SPOT"] if r["instId"] == f"{ccy}-USDC")
            for v in ("okx", "drb"):
                d, fu = books(s, v, ccy)
                a = acc.setdefault(f"{v}_{ccy}", {"n_par": 0, "pos": 0, "best": -9.0, "lend": [], "borrow": []})
                p = parity(d, fu)
                a["n_par"] += len(p)
                a["pos"] += int((p["edge"] > 0).sum())
                if len(p):
                    a["best"] = max(a["best"], float(p["edge"].max()))
                b = boxes(d, spot, now)
                for q, h in b.groupby("exp") if len(b) else []:
                    days = (q - now).days
                    a["lend"].append((days, float(h["lend"].replace([np.inf, -np.inf], np.nan).max())))
                    good = h.loc[h["borrow"] > -1, "borrow"]
                    a["borrow"].append((days, float(good.min()) if len(good) else np.nan))
    for k, a in acc.items():
        le = pd.DataFrame(a["lend"], columns=["days", "r"]).groupby("days")["r"].median()
        bo = pd.DataFrame(a["borrow"], columns=["days", "r"]).groupby("days")["r"].median()
        res["rows"][k] = {"parity_quotes": a["n_par"], "parity_positive": a["pos"],
                          "parity_best_bps": round(a["best"] * 1e4, 2),
                          "box_best_lend_pct_by_dte": {int(x): round(y * 100, 2) for x, y in le.items()},
                          "box_best_borrow_pct_by_dte": {int(x): round(y * 100, 2) for x, y in bo.items()}}
        print(k, json.dumps(res["rows"][k], ensure_ascii=False))
    (lib.RESULTS / "c7_options.json").write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n",
                                                encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
