"""LIQ 4H stretch-oscillator + 7D funding-extreme research (offline evidence for the Yaozi teardown).

Two sub-commands:

  fetch  Download Binance USD-M public 4H klines (with taker-buy volume) and funding history for the
         top-N USDT perpetuals by 24h quote volume that were listed before --start, into --cache-dir
         (CSV). Public GET endpoints only, no credentials, >= 0.25 s between requests.
  run    Pre-registered event study on the cached data: LIQ buy (primary) signals, 7-day hold, excess
         return versus the cross-sectional median, in-sample / out-of-sample halves, cost stress, a
         same-timestamp symbol-shuffle permutation test (MCPT) and the 7D funding-extreme factor.

Nothing here places orders or touches CatOS ledgers. Survivorship: the universe is the set of symbols
listed today, so delisted coins are missing (documented in the report as a limitation).
"""

from __future__ import annotations

import argparse
import bisect
import csv
import json
import math
import random
import statistics
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

FAPI = "https://fapi.binance.com"
UA = {"User-Agent": "Mozilla/5.0 CatOS-LiqResearch/1.0"}
BAR_MS = 4 * 3600 * 1000
HOLD_BARS = 42  # 7 days of 4H bars
EXCLUDE = {"USDCUSDT", "FDUSDUSDT", "TUSDUSDT", "BUSDUSDT", "USDPUSDT", "EURUSDT", "BTCDOMUSDT"}


def _get(url: str, *, pause: float = 0.26) -> object:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as resp:
        out = json.loads(resp.read().decode("utf-8"))
    time.sleep(pause)
    return out


def fetch(cache: Path, *, top: int, start_ms: int, end_ms: int) -> dict:
    cache.mkdir(parents=True, exist_ok=True)
    info = _get(f"{FAPI}/fapi/v1/exchangeInfo")
    listed = {
        s["symbol"]: int(s.get("onboardDate") or 0)
        for s in info["symbols"]
        if s.get("contractType") == "PERPETUAL" and s.get("quoteAsset") == "USDT" and s.get("status") == "TRADING"
    }
    tickers = _get(f"{FAPI}/fapi/v1/ticker/24hr")
    ranked = sorted(
        (t for t in tickers if t["symbol"] in listed and listed[t["symbol"]] and listed[t["symbol"]] < start_ms
         and t["symbol"] not in EXCLUDE),
        key=lambda t: float(t["quoteVolume"]),
        reverse=True,
    )
    universe = [t["symbol"] for t in ranked[:top]]
    requests = 2
    for sym in universe:
        kpath = cache / f"{sym}_4h.csv"
        if not kpath.exists():
            rows: list[list] = []
            cursor = start_ms
            while cursor < end_ms:
                part = _get(f"{FAPI}/fapi/v1/klines?symbol={sym}&interval=4h&startTime={cursor}&endTime={end_ms - 1}&limit=1500")
                requests += 1
                if not part:
                    break
                rows.extend(part)
                cursor = int(part[-1][0]) + BAR_MS
                if len(part) < 1500:
                    break
            with kpath.open("w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["open_time_ms", "open", "high", "low", "close", "volume", "quote_volume", "taker_buy_quote"])
                for r in rows:
                    w.writerow([r[0], r[1], r[2], r[3], r[4], r[5], r[7], r[10]])
        fpath = cache / f"{sym}_funding.csv"
        if not fpath.exists():
            frows: list[dict] = []
            cursor = start_ms - 8 * 86400000
            while cursor < end_ms:
                part = _get(f"{FAPI}/fapi/v1/fundingRate?symbol={sym}&startTime={cursor}&endTime={end_ms - 1}&limit=1000")
                requests += 1
                if not part:
                    break
                frows.extend(part)
                cursor = int(part[-1]["fundingTime"]) + 1
                if len(part) < 1000:
                    break
            with fpath.open("w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["funding_time_ms", "funding_rate"])
                for r in frows:
                    w.writerow([r["fundingTime"], r["fundingRate"]])
    manifest = {"source": "binance_usdm_public", "universe": universe, "start_ms": start_ms, "end_ms": end_ms,
                "requests": requests, "fetched_at_ms": int(time.time() * 1000),
                "survivorship_note": "only symbols listed today and onboarded before start_ms"}
    (cache / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def _load(cache: Path) -> tuple[list[str], dict[str, dict]]:
    manifest = json.loads((cache / "manifest.json").read_text(encoding="utf-8"))
    data: dict[str, dict] = {}
    for sym in manifest["universe"]:
        bars = []
        with (cache / f"{sym}_4h.csv").open(encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                bars.append({
                    "t": int(r["open_time_ms"]), "o": float(r["open"]), "h": float(r["high"]),
                    "l": float(r["low"]), "c": float(r["close"]), "qv": float(r["quote_volume"]),
                    "tbq": float(r["taker_buy_quote"]),
                })
        funding = []
        fpath = cache / f"{sym}_funding.csv"
        if fpath.exists():
            with fpath.open(encoding="utf-8") as fh:
                funding = [(int(r["funding_time_ms"]), float(r["funding_rate"])) for r in csv.DictReader(fh)]
        data[sym] = {"bars": bars, "funding": _funding_index(funding)}
    return manifest["universe"], data


def _market_stretch(universe: list[str], data: dict[str, dict]) -> dict[int, float]:
    """Market LIQ = cross-sectional median of every symbol's stretch value at each bar time."""
    by_t: dict[int, list[float]] = {}
    for sym in universe:
        bars = data[sym]["bars"]
        for b, s in zip(bars, data[sym]["stretch"]):
            if s is not None:
                by_t.setdefault(b["t"], []).append(s)
    return {t: statistics.median(v) for t, v in by_t.items() if len(v) >= 5}


def _forward_returns(universe: list[str], data: dict[str, dict]) -> dict[int, dict[str, float]]:
    """Return per entry-time t (open of bar t) the 7-day open-to-open return of every symbol."""
    out: dict[int, dict[str, float]] = {}
    for sym in universe:
        bars = data[sym]["bars"]
        idx = {b["t"]: i for i, b in enumerate(bars)}
        data[sym]["idx"] = idx
        for i in range(len(bars) - HOLD_BARS):
            entry = bars[i]["o"]
            exit_ = bars[i + HOLD_BARS]["o"]
            if entry > 0 and bars[i + HOLD_BARS]["t"] - bars[i]["t"] == HOLD_BARS * BAR_MS:
                out.setdefault(bars[i]["t"], {})[sym] = exit_ / entry - 1.0
    return out


def _funding_7d_apr(funding, t_ms: int) -> float | None:
    """Sum of settled rates in [t-7d, t), annualised (covers 1h/4h/8h intervals uniformly).
    `funding` is either the raw list or the (times, prefix) index built by _funding_index."""
    if isinstance(funding, list):
        funding = _funding_index(funding)
    times, prefix = funding
    lo = bisect.bisect_left(times, t_ms - 7 * 86400000)
    hi = bisect.bisect_left(times, t_ms)
    if hi - lo < 3:
        return None
    return (prefix[hi] - prefix[lo]) * (365.0 / 7.0) * 100.0


def _funding_index(funding: list[tuple[int, float]]):
    rows = sorted(funding)
    prefix = [0.0]
    for _, r in rows:
        prefix.append(prefix[-1] + r)
    return [t for t, _ in rows], prefix


def _events(universe, data, fwd, *, direction: str, split_t: int, funding_filter: bool = False):
    events = []
    for sym in universe:
        sigs = data[sym]["signals"]
        bars = data[sym]["bars"]
        last_i = -10**9
        for i in sigs.get(direction, []):
            if i - last_i < HOLD_BARS:  # no overlapping holds on the same symbol
                continue
            if i + 1 >= len(bars):
                continue
            t_entry = bars[i + 1]["t"]
            row = fwd.get(t_entry)
            if not row or sym not in row or len(row) < 10:
                continue
            if funding_filter:
                f7 = _funding_7d_apr(data[sym]["funding"], t_entry)
                if f7 is None or f7 > data[sym].get("funding_cut", {}).get(t_entry, float("inf")):
                    continue
            med = statistics.median(row.values())
            events.append({"sym": sym, "t": t_entry, "ret": row[sym], "excess": row[sym] - med,
                           "oos": t_entry >= split_t})
            last_i = i
    return events


def _summary(events, cost: float, sign: float) -> dict:
    if not events:
        return {"n": 0}
    ex = [sign * e["excess"] - cost for e in events]
    wins = sum(1 for v in ex if v > 0)
    weeks: dict[int, list[float]] = {}
    for e, v in zip(events, ex):
        weeks.setdefault(e["t"] // (7 * 86400000), []).append(v)
    wk = [statistics.fmean(v) for v in weeks.values()]
    t_cluster = (statistics.fmean(wk) / (statistics.stdev(wk) / math.sqrt(len(wk)))) if len(wk) > 2 and statistics.stdev(wk) > 0 else None
    return {
        "n": len(events), "symbols": len({e["sym"] for e in events}), "weeks": len(wk),
        "mean_excess_pct": round(statistics.fmean(ex) * 100, 3),
        "median_excess_pct": round(statistics.median(ex) * 100, 3),
        "beat_market_pct": round(100.0 * wins / len(ex), 1),
        "cluster_t": round(t_cluster, 2) if t_cluster is not None else None,
    }


def _mcpt(events, fwd, *, sign: float, n_perm: int, seed: int) -> dict:
    """Same-timestamp symbol shuffle: replace each event's symbol with a random symbol tradable at that
    entry time. Answers 'does LIQ pick better than a random coin at the same moment?' and removes the
    mean-vs-median skew bias of the excess definition."""
    if not events:
        return {"p_mean": None, "p_median": None}
    rng = random.Random(seed)
    obs_mean = statistics.fmean(sign * e["excess"] for e in events)
    obs_med = statistics.median(sign * e["excess"] for e in events)
    pools = {}
    for e in events:
        if e["t"] not in pools:
            row = fwd[e["t"]]
            med = statistics.median(row.values())
            pools[e["t"]] = [sign * (v - med) for v in row.values()]
    ge_mean = ge_med = 0
    null_means = []
    for _ in range(n_perm):
        draw = [rng.choice(pools[e["t"]]) for e in events]
        m = statistics.fmean(draw)
        null_means.append(m)
        if m >= obs_mean:
            ge_mean += 1
        if statistics.median(draw) >= obs_med:
            ge_med += 1
    return {
        "n_perm": n_perm,
        "obs_mean_pct": round(obs_mean * 100, 3),
        "null_mean_pct": round(statistics.fmean(null_means) * 100, 3),
        "p_mean": round((ge_mean + 1) / (n_perm + 1), 4),
        "obs_median_pct": round(obs_med * 100, 3),
        "p_median": round((ge_med + 1) / (n_perm + 1), 4),
    }


def _funding_factor(universe, data, fwd, *, split_t: int, n_perm: int, seed: int) -> dict:
    """Weekly rebalance: bottom-decile 7D funding (crowded shorts) long vs median, top-decile short."""
    times = sorted(t for t in fwd if (t // BAR_MS) % HOLD_BARS == 0)
    picks = {"low": [], "high": []}
    for t in times:
        row = fwd[t]
        f7 = {s: _funding_7d_apr(data[s]["funding"], t) for s in row}
        f7 = {s: v for s, v in f7.items() if v is not None}
        if len(f7) < 20:
            continue
        ordered = sorted(f7, key=f7.get)
        k = max(1, len(ordered) // 10)
        med = statistics.median(row.values())
        for s in ordered[:k]:
            picks["low"].append({"sym": s, "t": t, "excess": row[s] - med, "ret": row[s], "oos": t >= split_t})
        for s in ordered[-k:]:
            picks["high"].append({"sym": s, "t": t, "excess": row[s] - med, "ret": row[s], "oos": t >= split_t})
    out = {}
    for name, sign in (("low", 1.0), ("high", -1.0)):
        ev = picks[name]
        out[name] = {
            "side": "long bottom decile" if name == "low" else "short top decile",
            "is": _summary([e for e in ev if not e["oos"]], 0.0, sign),
            "oos": _summary([e for e in ev if e["oos"]], 0.0, sign),
            "oos_mcpt": _mcpt([e for e in ev if e["oos"]], fwd, sign=sign, n_perm=n_perm, seed=seed),
        }
    return out


def run(cache: Path, *, n_perm: int, seed: int, out_path: Path | None) -> dict:
    from catos.intel_radar import liq_signals, liq_stretch_series

    universe, data = _load(cache)
    for sym in universe:
        bars = data[sym]["bars"]
        data[sym]["stretch"] = liq_stretch_series(bars)
    mkt = _market_stretch(universe, data)
    for sym in universe:
        bars = data[sym]["bars"]
        data[sym]["signals"] = liq_signals(bars, data[sym]["stretch"], [mkt.get(b["t"]) for b in bars])
    fwd = _forward_returns(universe, data)
    all_t = sorted(fwd)
    split_t = all_t[len(all_t) // 2]
    # Funding cut for the combo filter: drop LIQ buys whose 7D funding is in the top decile at that time.
    for t in all_t[:: max(1, HOLD_BARS // 6)]:
        vals = [(_funding_7d_apr(data[s]["funding"], t), s) for s in fwd[t]]
        vals = sorted(v for v, _ in vals if v is not None)
        if len(vals) >= 20:
            cut = vals[int(len(vals) * 0.9)]
            for s in universe:
                data[s].setdefault("funding_cut", {})
                for dt in range(max(1, HOLD_BARS // 6)):
                    data[s]["funding_cut"][t + dt * BAR_MS] = cut
    costs = {"base_0.30pct": 0.0030, "stress_0.60pct": 0.0060, "stress_1.00pct": 0.0100}
    result = {"universe_n": len(universe), "bars_per_symbol_max": max(len(data[s]["bars"]) for s in universe),
              "split_utc_ms": split_t, "hold_bars": HOLD_BARS, "tests": {}}
    for label, direction, sign, ffilter in (
        ("LIQ_buy_primary", "buy", 1.0, False),
        ("LIQ_sell_primary", "sell", -1.0, False),
        ("LIQ_buy_x_funding_filter", "buy", 1.0, True),
    ):
        ev = _events(universe, data, fwd, direction=direction, split_t=split_t, funding_filter=ffilter)
        block = {"is": {}, "oos": {}}
        for cname, c in costs.items():
            block["is"][cname] = _summary([e for e in ev if not e["oos"]], c, sign)
            block["oos"][cname] = _summary([e for e in ev if e["oos"]], c, sign)
        block["oos_mcpt_gross"] = _mcpt([e for e in ev if e["oos"]], fwd, sign=sign, n_perm=n_perm, seed=seed)
        block["full_mcpt_gross"] = _mcpt(ev, fwd, sign=sign, n_perm=n_perm, seed=seed + 1)
        years: dict[int, list] = {}
        for e in ev:
            years.setdefault(time.gmtime(e["t"] / 1000).tm_year, []).append(e)
        block["by_year_base"] = {y: _summary(v, costs["base_0.30pct"], sign) for y, v in sorted(years.items())}
        result["tests"][label] = block
    result["tests"]["funding_7d_extreme_factor"] = _funding_factor(universe, data, fwd, split_t=split_t,
                                                                   n_perm=n_perm, seed=seed + 7)
    if out_path:
        out_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return result


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--cache-dir", required=True)
    f.add_argument("--top", type=int, default=60)
    f.add_argument("--start", default="2023-12-01")
    f.add_argument("--end", default="2026-12-01")
    r = sub.add_parser("run")
    r.add_argument("--cache-dir", required=True)
    r.add_argument("--perm", type=int, default=1000)
    r.add_argument("--seed", type=int, default=20261207)
    r.add_argument("--out")
    args = ap.parse_args(argv)
    if args.cmd == "fetch":
        import datetime as dt
        s = int(dt.datetime.fromisoformat(args.start).replace(tzinfo=dt.UTC).timestamp() * 1000)
        e = int(dt.datetime.fromisoformat(args.end).replace(tzinfo=dt.UTC).timestamp() * 1000)
        print(json.dumps(fetch(Path(args.cache_dir), top=args.top, start_ms=s, end_ms=e), indent=2))
    else:
        res = run(Path(args.cache_dir), n_perm=args.perm, seed=args.seed, out_path=Path(args.out) if args.out else None)
        print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
