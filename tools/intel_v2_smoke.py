"""One-shot live smoke test of the intel-v2 engine against real public APIs, into an isolated SQLite.

    python tools/intel_v2_smoke.py --db <scratch>/smoke.sqlite3 [--deep 40]

Prints counts, latencies, option metrics and every degraded source. Never touches the production
`data/intel_radar.sqlite3`, the :8770 service, catos_lite, credentials or *.yalgo.io.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main(argv=None) -> int:
    from catos.intel_radar import DEFAULT_DB, RadarStore, list_cards, run_scan
    from catos.intel_sources_ext import collect_ext
    from catos.options_lab import fetch_depth_table, fetch_positioning

    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--deep", type=int, default=40)
    args = ap.parse_args(argv)
    db = Path(args.db).resolve()
    if db == DEFAULT_DB.resolve():
        raise SystemExit("refusing to write the production radar DB in a smoke test")
    store = RadarStore(db)
    report: dict = {"db": str(db)}
    t0 = time.monotonic()
    scan = run_scan(store, deep_n=args.deep)
    report["scan"] = {
        "status": scan.get("status"), "universe_n": scan.get("universe_n"), "deep_n": scan.get("deep_n"),
        "latency_ms": scan.get("latency_ms"), "errors": scan.get("errors"),
        "regime_now": (scan.get("regime") or {}).get("now"),
        "funding": {k: (scan.get("funding") or {}).get(k) for k in ("count", "positive", "zero", "negative", "extreme_count", "majors_avg_apr", "by_interval")},
        "oi_water": {k: (scan.get("oi_water") or {}).get(k) for k in ("count", "median_pct", "p90_pct")},
        "top_matrix": [{k: r[k] for k in ("symbol", "grade", "smf", "patterns", "lights", "resonance")} for r in (scan.get("matrix") or [])[:5]],
        "desync_n": len(scan.get("desync") or []), "cards": scan.get("cards"), "liq_4h_updated": scan.get("liq_4h_updated"),
        "fear_greed_now": (scan.get("fear_greed") or [{}])[0],
        "wall_s": round(time.monotonic() - t0, 1),
    }
    report["open_cards"] = [{k: c[k] for k in ("symbol", "direction", "stage", "open_price")} for c in list_cards(store)][:10]
    liq = store.latest_ext("liq_4h") or {}
    report["liq_4h"] = {"market_stretch": liq.get("market_stretch"), "rows": len(liq.get("rows") or []),
                        "recent_signals": (liq.get("recent_signals") or [])[:5]}
    t1 = time.monotonic()
    ext = collect_ext(store, force=True)
    report["ext_wall_s"] = round(time.monotonic() - t1, 1)
    for cur in ("BTC", "ETH"):
        p = ext.get(f"options_{cur}") or {}
        report[f"options_{cur}"] = {"status": p.get("status"), "contracts": p.get("contracts"), "cards": p.get("cards"),
                                    "constant_maturity": p.get("constant_maturity"), "skew_outliers": (p.get("skew_outliers") or [])[:3],
                                    "sabr_first": {k: (p.get("sabr") or [{}])[0].get(k) for k in ("expiry", "ok", "alpha", "rho", "nu", "rmse_vol_pts")},
                                    "report_plain": (p.get("report") or {}).get("plain"), "errors": p.get("errors")}
    hl = ext.get("hl_cohorts") or {}
    report["hl_cohorts"] = {"status": hl.get("status"), "leaderboard_accounts": hl.get("leaderboard_accounts"),
                            "sampled": hl.get("sampled_addresses"),
                            "cohorts": [{k: c[k] for k in ("cohort", "sampled", "long_pct", "btc_long_pct", "bias")} for c in hl.get("cohorts") or []],
                            "errors": (hl.get("errors") or [])[:5]}
    bg = ext.get("bgeometrics") or {}
    report["bgeometrics"] = {"status": bg.get("status"), "cache": bg.get("cache"), "errors": bg.get("errors"),
                             "cohorts": [{k: c.get(k) for k in ("cohort", "status", "as_of", "btc", "net_30d_btc", "net_30d_pct", "error")}
                                         for c in bg.get("cohorts") or []]}
    etf = ext.get("etf") or {}
    report["etf"] = {"status": etf.get("status"), "errors": etf.get("errors"),
                     "assets": {a: {k: v.get(k) for k in ("status", "latest_date", "latest_total", "sum_5d", "sum_20d", "error")}
                                for a, v in (etf.get("assets") or {}).items()}}
    t2 = time.monotonic()
    depth = fetch_depth_table("BTC")
    report["depth_btc"] = {"status": depth["status"], "errors": depth["errors"], "total_ratio": depth["total_ratio"],
                           "rows": [{k: r[k] for k in ("exchange", "bid_usd", "ask_usd", "bid_ask_ratio", "truncated", "latency_ms")} for r in depth["rows"]],
                           "wall_s": round(time.monotonic() - t2, 1)}
    pos = fetch_positioning("BTC")
    report["positioning_btc"] = {"status": pos["status"], "errors": pos["errors"],
                                 "rings": {k: {kk: v[kk] for kk in ("long_pct", "short_pct", "ratio")} for k, v in pos["rings"].items()},
                                 "cvd_points": len(pos["cvd"]), "cvd_last": pos["cvd"][-1] if pos["cvd"] else None}
    rows = store.read("SELECT (SELECT COUNT(*) FROM universe_obs) obs, (SELECT COUNT(*) FROM regime) reg, "
                      "(SELECT COUNT(*) FROM cards) cards, (SELECT COUNT(*) FROM ext_snapshots) ext, (SELECT COUNT(*) FROM scans) scans")
    report["sqlite_rows"] = dict(rows[0])
    print(json.dumps(report, indent=2, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
