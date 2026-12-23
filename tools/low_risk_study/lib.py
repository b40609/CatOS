"""共用：期間切分、保留期鎖、試驗登錄、績效指標、行情載入。研究用 float，不進帳務。"""

from __future__ import annotations

import json
import math
import os
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data" / "lowrisk"
# 既有 OKX 主段行情（唯讀）；沒有這個資料夾時改讀 fetch.py 抓的完整檔
BASE_OKX = Path(os.environ.get("CATOS_BASE_OKX", ROOT / "data" / "okx" / "btcdom-research"))
RESULTS = ROOT / "docs" / "research" / "low-risk-20261222"
TRIALS = RESULTS / "trials.jsonl"
REV = 2  # 計算口徑版本；2＝2026-12-23 獨立驗算後修正

PHASES = {
    "crypto": {"dev": ("2022-01-17", "2024-06-30"), "val": ("2024-07-01", "2025-09-30"),
               "holdout": ("2025-10-01", "2026-12-21")},
    "ssf": {"dev": ("2012-01-01", "2019-12-31"), "val": ("2020-01-01", "2022-12-31"),
            "holdout": ("2023-01-01", "2026-12-21")},
    "taiex": {"dev": ("2010-01-01", "2019-12-31"), "val": ("2020-01-01", "2023-12-31"),
              "holdout": ("2024-01-01", "2026-12-21")},
}
STRESS = {
    "2022-05 LUNA": ("2022-05-05", "2022-05-31"), "2022-09 ETH合併": ("2022-08-15", "2022-09-20"),
    "2022-11 FTX": ("2022-11-06", "2022-11-30"), "2023-03 USDC脫鉤": ("2023-03-09", "2023-03-20"),
    "2024-08-05": ("2024-08-01", "2024-08-12"), "2025-04-07": ("2025-04-01", "2025-04-14"),
    "2025-10-10大清算": ("2025-10-09", "2025-10-17"),
}
STRESS_TW = {
    "2011-08": ("2011-08-01", "2011-08-31"), "2015-08": ("2015-08-10", "2015-08-31"),
    "2018-02-06": ("2018-02-01", "2018-02-14"), "2020-03": ("2020-02-24", "2020-03-31"),
    "2021-05": ("2021-05-03", "2021-05-31"), "2022全年": ("2022-01-01", "2022-10-31"),
    "2024-08-05": ("2024-08-01", "2024-08-12"), "2025-04-07": ("2025-04-01", "2025-04-14"),
}


def phase_slice(s, market: str, phase: str):
    a, b = PHASES[market][phase]
    return s.loc[a:b]


def head_commit() -> str:
    return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                          check=False).stdout.strip()


def log_trial(cand: str, params: dict, phase: str, metrics: dict) -> None:
    TRIALS.parent.mkdir(parents=True, exist_ok=True)
    rec = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "commit": head_commit(), "rev": REV, "cand": cand,
           "phase": phase,
           "params": params, "metrics": metrics}
    with _lock(), TRIALS.open("a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


@contextmanager
def _lock():
    """Windows 的附加寫入不是原子的，多個候選同時跑會互相蓋掉，所以寫入前先鎖檔。"""
    DATA.mkdir(parents=True, exist_ok=True)
    with (DATA / "trials.lock").open("a+b") as f:
        f.seek(0)
        if os.name == "nt":
            import msvcrt
            while True:
                try:
                    msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
                    break
                except OSError:
                    time.sleep(0.1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def metrics(eq: pd.Series, idle: pd.Series | None = None, per_year: float = 365.0) -> dict:
    """eq：淨值（日頻）；idle：同期活期淨值（同索引）。"""
    eq = eq.dropna()
    r = eq.pct_change().dropna()
    yrs = max((eq.index[-1] - eq.index[0]).days / 365.25, 1e-9)
    ann = (eq.iloc[-1] / eq.iloc[0]) ** (1 / yrs) - 1
    dd = (eq / eq.cummax() - 1).min()
    out = {"years": round(yrs, 2), "ann_pct": round(ann * 100, 3), "mdd_pct": round(-dd * 100, 3),
           "vol_pct": round(r.std() * math.sqrt(per_year) * 100, 3), "worst_day_pct": round(r.min() * 100, 3)}
    x = r
    if idle is not None:
        i = idle.reindex(eq.index).ffill()
        ann_i = (i.iloc[-1] / i.iloc[0]) ** (1 / yrs) - 1
        out["idle_pct"] = round(ann_i * 100, 3)
        out["excess_pct"] = round((ann - ann_i) * 100, 3)
        x = r - i.pct_change().reindex(r.index).fillna(0)
    sd = x.std()
    out["sharpe_excess"] = round(float(x.mean() / sd * math.sqrt(per_year)), 3) if sd > 1e-12 else 0.0
    return out


def flat_bench(index: pd.DatetimeIndex, rate: float) -> pd.Series:
    """固定年息的基準淨值線（台幣一年定存 1.7%）。"""
    days = (index - index[0]).days.to_numpy()
    return pd.Series((1 + rate) ** (days / 365.25), index=index)


def max_dd_pct(eq: pd.Series) -> float:
    eq = eq.dropna()
    return round(float(-(eq / eq.cummax() - 1).min()) * 100, 3)


def stress(eq: pd.Series, windows: dict) -> dict:
    out = {}
    for k, (a, b) in windows.items():
        s = eq.loc[a:b]
        if len(s) > 2 and s.index[0] <= pd.Timestamp(a, tz=s.index.tz) + pd.Timedelta(days=10):
            prev = eq.loc[:a]
            base = prev.iloc[-1] if len(prev) else s.iloc[0]
            path = pd.concat([pd.Series([base]), s])
            out[k] = {"ret_pct": round((s.iloc[-1] / base - 1) * 100, 3),
                      "dd_pct": round(-(path / path.cummax() - 1).min() * 100, 3)}
    return out


def deflated_sharpe(r: pd.Series, n_trials: int, trial_sr_sd_ann: float, per_year: float = 365.0) -> float:
    """Bailey–López de Prado DSR；trial_sr_sd_ann 為各試驗年化 Sharpe 的標準差。"""
    from scipy.stats import kurtosis, norm, skew
    r = r.dropna()
    sr = r.mean() / r.std()
    sd = trial_sr_sd_ann / math.sqrt(per_year)
    g = 0.5772156649
    sr0 = sd * ((1 - g) * norm.ppf(1 - 1 / n_trials) + g * norm.ppf(1 - 1 / (n_trials * math.e)))
    den = math.sqrt(max(1e-12, 1 - skew(r) * sr + (kurtosis(r, fisher=False) - 1) / 4 * sr * sr))
    return round(float(norm.cdf((sr - sr0) * math.sqrt(len(r) - 1) / den)), 4)


# ---------- 載入 ----------
def _idx(df: pd.DataFrame) -> pd.DataFrame:
    df.index = pd.to_datetime(df.pop("ts").astype("int64"), unit="ms", utc=True)
    return df[~df.index.duplicated()].sort_index()


def okx_4h(inst: str) -> pd.DataFrame:
    p = BASE_OKX / inst / "candles_4h.csv"
    a = pd.read_csv(p if p.exists() else DATA / "okx" / f"candles_{inst}_4H.csv").rename(columns={"open_time_ms": "ts"})
    p = DATA / "okx" / f"tail_{inst}_4H.csv"
    b = pd.read_csv(p)[["ts", "open", "high", "low", "close"]] if p.exists() else a.iloc[:0]
    return _idx(pd.concat([a[["ts", "open", "high", "low", "close"]], b], ignore_index=True))


def okx_funding(inst: str) -> pd.Series:
    p = BASE_OKX / inst / "funding_full.csv"
    a = pd.read_csv(p if p.exists() else DATA / "okx" / f"funding_{inst}.csv").rename(
        columns={"funding_time_ms": "ts", "funding_rate": "rate"})[["ts", "rate"]]
    p = DATA / "okx" / f"ftail_{inst}.csv"
    if p.exists():
        a = pd.concat([a, pd.read_csv(p)], ignore_index=True)
    s = _idx(a)["rate"]
    s.index = s.index.round("1h")
    return s[~s.index.duplicated()]


FLAT_IDLE: float | None = None  # 情境：閒錢固定年息（例如 USDG 3.5%）；None＝用 OKX 活期歷史


def lending(ccy: str) -> pd.DataFrame:
    if ccy == "USDT" and FLAT_IDLE is not None:
        d = _idx(pd.read_csv(DATA / "okx" / "lending_USDT.csv"))
        return d.assign(lend_rate=FLAT_IDLE)
    return _idx(pd.read_csv(DATA / "okx" / f"lending_{ccy}.csv"))


def bn_4h(name: str) -> pd.DataFrame:
    """月檔＋當月日檔尾段；當月才上市的合約只有尾段。"""
    ps = [DATA / "binance" / d / f"{name}.csv" for d in ("dated", "dated_tail")]
    return _idx(pd.concat([pd.read_csv(p) for p in ps if p.exists()], ignore_index=True))


def bn_rate(name: str) -> pd.Series:
    s = _idx(pd.read_csv(DATA / "binance" / "dated" / f"{name}.csv"))["rate"]
    s.index = s.index.round("1h")
    return s[~s.index.duplicated()]


def idle_step(index: pd.DatetimeIndex) -> np.ndarray:
    """每一格時間內 USDT 活期利息（出借人實得，逐時加總）。"""
    lr = lending("USDT")["lend_rate"].astype(float) / 8760
    cum = lr.cumsum()
    c = cum.reindex(index, method="ffill").bfill().to_numpy()
    return np.diff(c, prepend=c[0])
