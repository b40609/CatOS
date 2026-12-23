"""期交所每日行情解析（一般時段），輸出快取：futures.pkl、txo.pkl。"""

from __future__ import annotations

import io
import sys
import zipfile
from concurrent.futures import ProcessPoolExecutor

import pandas as pd

from tools.low_risk_study.lib import DATA

T = DATA / "taifex"
COL = {"交易日期": "date", "契約": "code", "到期月份(週別)": "month", "履約價": "k", "買賣權": "cp", "收盤價": "close",
       "成交量": "vol", "結算價": "settle", "未沖銷契約數": "oi", "最後最佳買價": "bid", "最後最佳賣價": "ask",
       "交易時段": "sess", "最低價": "low", "最高價": "high", "開盤價": "open"}


def parse(raw: bytes, kind: str) -> pd.DataFrame:
    txt = raw.decode("big5", errors="replace")
    head = [c.strip() for c in txt.split("\n", 1)[0].strip().rstrip(",").split(",")]
    df = pd.read_csv(io.StringIO(txt), skiprows=1, header=None, dtype=str, names=[*head, *[f"x{i}" for i in range(4)]],
                     index_col=False)
    df = df[[c for c in COL if c in df.columns]].rename(columns=COL)
    if "sess" in df:
        df = df[df["sess"].fillna("一般").str.strip() == "一般"].drop(columns="sess")
    df["code"], df["month"] = df["code"].str.strip(), df["month"].str.strip()
    df = df[~df["month"].str.contains("/", na=True)]
    if kind == "opt":
        df = df[df["code"] == "TXO"]
        df["cp"] = df["cp"].str.strip().map({"買權": "C", "賣權": "P"})
    df["date"] = pd.to_datetime(df["date"].str.strip(), format="%Y/%m/%d")
    for c in ("k", "open", "high", "low", "close", "vol", "settle", "oi", "bid", "ask"):
        if c in df:
            df[c] = pd.to_numeric(df[c].str.strip().str.replace(",", ""), errors="coerce")
    return df


def job(a):
    path, kind = a
    if path.suffix == ".csv":
        return parse(path.read_bytes(), kind)
    with zipfile.ZipFile(path) as z:
        return pd.concat([parse(z.read(n), kind) for n in z.namelist() if n.lower().endswith(".csv")])


def build(kind: str) -> pd.DataFrame:
    out = DATA / f"{'futures' if kind == 'fut' else 'txo'}.pkl"
    if out.exists():
        return pd.read_pickle(out)
    files = sorted((T / kind).glob("*.*"))
    with ProcessPoolExecutor(6) as ex:
        df = pd.concat(list(ex.map(job, [(f, kind) for f in files])), ignore_index=True)
    df = df.drop_duplicates(["date", "code", "month"] + (["k", "cp"] if kind == "opt" else []))
    if kind == "opt":  # 只留有報價或成交的列，縮小體積
        df = df[(df["bid"] > 0) | (df["ask"] > 0) | (df["vol"] > 0)]
    df = df.sort_values(["date", "code", "month"]).reset_index(drop=True)
    df.to_pickle(out)
    return df


if __name__ == "__main__":
    for kind in sys.argv[1:]:
        d = build(kind)
        print(kind, d.shape, d["date"].min().date(), d["date"].max().date(), flush=True)
