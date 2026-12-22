"""C4 凍結參數的穩健性，以及既有長駐收租對活期的基準線。只重算、不選參數。"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from tools.low_risk_study import lib
from tools.low_risk_study import crypto as C

P4 = {"mode": "cm", "h": 0.02}
FULL = ("2022-01-17", "2026-12-21")
OKX = ("2023-08-22", "2026-12-21")
OUT: dict = {}


def yearly(e: pd.Series, i: pd.Series) -> dict:
    e, i = C.daily(e), C.daily(i)
    return {str(y): [round(float((g.iloc[-1] / e[: g.index[0]].iloc[-1] - 1) * 100), 2),
                     round(float((i[g.index].iloc[-1] / i[: g.index[0]].iloc[-1] - 1) * 100), 2)]
            for y, g in e.groupby(e.index.year)}


def rec(name: str, e: pd.Series, x: dict) -> pd.Series:
    ent, opn = x.pop("entries", None), x.pop("open", None)
    i = C.idle_eq(e.index)
    m = {k: (float(v) if not isinstance(v, str) else v) for k, v in C.summarize(e, x).items()}
    OUT[name] = m | {"yearly_vs_idle": yearly(e, i), "stress": lib.stress(e, lib.STRESS),
                     "entries": [list(map(str, r)) for r in ent or []], "open": [list(map(str, r)) for r in opn or []]}
    print(f"{name:34s} 年化 {m['ann_pct']:6.2f}  活期 {m['idle_pct']:5.2f}  超額 {m['excess_pct']:6.2f}  "
          f"MDD {m['mdd_pct']:5.2f}／逐根 {m['mdd_bar_pct']:5.2f}  強平 {m.get('liquidations', 0):.0f}  年度 {OUT[name]['yearly_vs_idle']}", flush=True)
    return e


def main() -> None:
    base = rec("C4 Binance 全期", *C.run_c4(P4, *FULL))
    rec("C4 Binance 成本x2", *C.run_c4(P4, *FULL, cost=2.0))
    okx = rec("C4 OKX 2023-08起", *C.run_c4(P4, *OKX, venue="okx"))
    rec("C4 OKX 成本x2", *C.run_c4(P4, *OKX, venue="okx", cost=2.0))
    hold = lib.PHASES["crypto"]["holdout"]
    rec("C4 OKX 保守成交", *C.run_c4(P4, *OKX, venue="okx", confirm=True))
    rec("C4 OKX 保守成交 成本x2", *C.run_c4(P4, *OKX, venue="okx", confirm=True, cost=2.0))
    rec("C4 OKX 保守成交 保留期", *C.run_c4(P4, *hold, venue="okx", confirm=True))
    rec("C4 OKX 保守成交 保留期 成本x2", *C.run_c4(P4, *hold, venue="okx", confirm=True, cost=2.0))
    rec("C4 Binance 保守成交", *C.run_c4(P4, *FULL, confirm=True))
    for h in (0.0, 0.01, 0.03, 0.04):
        rec(f"C4 OKX H={h:.0%}", *C.run_c4({"mode": "cm", "h": h}, *OKX, venue="okx", confirm=True))
    for c in ("BTC", "ETH"):
        rec(f"C4 OKX 只做{c}", *C.run_c4(P4, *OKX, venue="okx", confirm=True, coins=(c,)))
    lib.FLAT_IDLE = 0.035
    rec("C4 OKX 閒錢固定3.5%", *C.run_c4(P4, *OKX, venue="okx", confirm=True))
    rec("C4 OKX 保留期 閒錢固定3.5%", *C.run_c4(P4, *hold, venue="okx", confirm=True))
    lib.FLAT_IDLE = None
    # 起始日敏感度：每次晚一個月開始，看超額分布（進場次數少，結果會不會靠一兩次運氣）
    xs = []
    for d in pd.date_range("2023-08-22", "2025-12-01", freq="30D"):
        e, x = C.run_c4(P4, str(d.date()), OKX[1], venue="okx", confirm=True)
        xs.append(C.summarize(e, {})["excess_pct"])
    OUT["C4 OKX 起始日敏感度"] = {"n": len(xs), "min": float(min(xs)), "median": float(np.median(xs)),
                             "max": float(max(xs)), "neg": int(sum(v < 0 for v in xs))}
    print("起始日敏感度", OUT["C4 OKX 起始日敏感度"])
    always = {"n": 7, "h": 0.0, "always": True}
    for lev, on, name in ((0.60, 0.0, "三幣長駐收租 60%部位"), (0.90, 0.0, "三幣長駐收租 90%部位（單幣保證金，含強平）"),
                          (0.60, 0.4, "三幣長駐 60%＋保證金也生息")):
        rec(name, *C.run_c1(always, *FULL, lev=lev, idle_on=on))
    # DSR：以日頻超額計；試驗的 Sharpe 離散度取自 trials.jsonl 的開發期紀錄
    tr = [json.loads(x) for x in lib.TRIALS.read_text(encoding="utf-8").splitlines()]
    dev = {(t["cand"], json.dumps(t["params"], sort_keys=True)): t["metrics"].get("sharpe_excess") for t in tr
           if t["phase"] == "dev" and t.get("rev") == lib.REV}
    srs = [float(v) for v in dev.values() if v is not None]
    sd = float(np.std(srs))
    OUT["DSR 設定"] = {"dev_trials": len(srs), "sharpe_sd": round(sd, 3)}
    for name, e in (("C4 Binance 全期", base), ("C4 OKX 2023-08起", okx)):
        d = C.daily(e)
        r = d.pct_change() - C.daily(C.idle_eq(e.index)).pct_change()
        OUT[name]["dsr_n57"] = lib.deflated_sharpe(r, 57, sd)
        OUT[name]["dsr_n2708"] = lib.deflated_sharpe(r, 2708, sd)
        OUT[name]["psr_vs_0"] = lib.deflated_sharpe(r, 2, 1e-9)
        print(name, {k: OUT[name][k] for k in ("psr_vs_0", "dsr_n57", "dsr_n2708")}, "開發試驗數", len(srs),
              "Sharpe 離散", round(sd, 2))
    lib.RESULTS.mkdir(parents=True, exist_ok=True)
    (lib.RESULTS / "c4_robustness.json").write_text(json.dumps(OUT, ensure_ascii=False, indent=1) + "\n",
                                                   encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
