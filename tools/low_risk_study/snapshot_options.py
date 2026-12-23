"""每 10 分鐘抓一次 OKX／Deribit BTC、ETH 期權與期貨買賣價（公開端點），供平價套利可行性檢查。"""

from __future__ import annotations

import gzip
import json
import sys
import time

from tools.low_risk_study.fetch import OKX, OUT, Pace, get

PACE = Pace(0.5)


def snap() -> dict:
    out: dict = {"ts": int(time.time() * 1000)}
    for ccy in ("BTC", "ETH"):
        out[f"okx_opt_{ccy}"] = get(f"{OKX}/api/v5/market/tickers", PACE,
                                    params={"instType": "OPTION", "instFamily": f"{ccy}-USD"}).json()["data"]
        out[f"drb_opt_{ccy}"] = get("https://www.deribit.com/api/v2/public/get_book_summary_by_currency", PACE,
                                    params={"currency": ccy, "kind": "option"}).json()["result"]
        out[f"drb_fut_{ccy}"] = get("https://www.deribit.com/api/v2/public/get_book_summary_by_currency", PACE,
                                    params={"currency": ccy, "kind": "future"}).json()["result"]
    for t in ("FUTURES", "SWAP", "SPOT"):
        rows = get(f"{OKX}/api/v5/market/tickers", PACE, params={"instType": t}).json()["data"]
        out[f"okx_{t}"] = [r for r in rows if t == "SWAP" or r["instId"].startswith(("BTC-", "ETH-", "USDC-"))]
    return out


def main() -> None:
    n, gap = int(sys.argv[1]), float(sys.argv[2])
    d = OUT / "snapshots"
    d.mkdir(parents=True, exist_ok=True)
    for i in range(n):
        s = snap()
        (d / f"{s['ts']}.json.gz").write_bytes(gzip.compress(json.dumps(s).encode()))
        print(i, s["ts"], len(s["okx_opt_BTC"]), len(s["drb_opt_BTC"]), flush=True)
        if i + 1 < n:
            time.sleep(gap)


if __name__ == "__main__":
    main()
