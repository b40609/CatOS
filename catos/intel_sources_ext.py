"""Mountain Capital (山頂資本) public sources rebuilt from their upstreams, read-only.

1. Hyperliquid PnL / size cohorts long-short sentiment: public leaderboard
   (`stats-data.hyperliquid.xyz/Mainnet/leaderboard`) + `clearinghouseState` per sampled address
   (`api.hyperliquid.xyz/info`). Combined with the existing market snapshot of
   `catos.live_intel.fetch_hyperliquid_live` by the API layer.
2. BGeometrics BTC shark (100-1K) / whale (1K-10K) / humpback (10K+) holdings and their 30-day net
   change (`bitcoin-data.com/v1/coins-addr-*`, free tier: 10 requests/hour, 15/day, so results are
   cached in the radar SQLite and refreshed at most once per 20 hours).
3. Daily BTC / ETH spot ETF net flows (Farside public all-data tables, US$ millions).

Every source degrades on its own (status ok / partial / degraded with error codes) and checks its
response contract before use. No credentials, no orders, nothing written outside the radar SQLite.
"""

from __future__ import annotations

import html
import json
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

from catos.intel_radar import RadarStore
from catos.live_intel import FetcherFn, _fetch_json, _safe_float, default_http_fetch

HL_LEADERBOARD = "https://stats-data.hyperliquid.xyz/Mainnet/leaderboard"
HL_INFO = "https://api.hyperliquid.xyz/info"
BG_BASE = "https://bitcoin-data.com/v1/"
BG_SERIES = {
    "sharks_100_1k": "coins-addr-1K-100-BTC",
    "whales_1k_10k": "coins-addr-10K-1K-BTC",
    "humpbacks_10k_plus": "coins-addr-10K-BTC",
}
FARSIDE = {
    "BTC": "https://farside.co.uk/bitcoin-etf-flow-all-data/",
    "ETH": "https://farside.co.uk/ethereum-etf-flow-all-data/",
}

HL_COHORT_EVERY_S = 4 * 3600  # the public leaderboard is ~39 MB per download; cohorts move slowly
PNL_COHORTS = (
    ("money_printer", "印鈔機", 1_000_000, float("inf")),
    ("smart_money", "聰明錢", 100_000, 1_000_000),
    ("grinder", "穩定獲利", 10_000, 100_000),
    ("small_loser", "小虧", -100_000, 0),
    ("rekt", "重虧", -1_000_000, -100_000),
    ("giga_rekt", "巨虧", float("-inf"), -1_000_000),
)
SIZE_COHORTS = (
    ("mega_whale", "巨鯨（帳戶 >= 1,000 萬美元）", 10_000_000, float("inf")),
    ("whale", "鯨魚（100 萬–1,000 萬）", 1_000_000, 10_000_000),
    ("dolphin", "海豚（10 萬–100 萬）", 100_000, 1_000_000),
)


# ============================================================================
# 1. Hyperliquid cohorts
# ============================================================================

def _perf(row: dict[str, Any], window: str) -> float:
    for item in row.get("windowPerformances") or []:
        if isinstance(item, list) and len(item) == 2 and item[0] == window:
            return _safe_float((item[1] or {}).get("pnl"))
    return 0.0


def assign_cohorts(rows: list[dict[str, Any]], *, per_cohort: int = 12, min_account: float = 10_000.0) -> dict[str, list[str]]:
    """Pick the `per_cohort` largest accounts in each PnL and size cohort (sample, not census)."""
    picked: dict[str, list[str]] = {}
    clean = [r for r in rows if isinstance(r, dict) and str(r.get("ethAddress", "")).startswith("0x")
             and _safe_float(r.get("accountValue")) >= min_account]
    for key, _label, lo, hi in PNL_COHORTS:
        members = [r for r in clean if lo <= _perf(r, "allTime") < hi]
        members.sort(key=lambda r: -_safe_float(r.get("accountValue")))
        picked[key] = [r["ethAddress"] for r in members[:per_cohort]]
    for key, _label, lo, hi in SIZE_COHORTS:
        members = [r for r in clean if lo <= _safe_float(r.get("accountValue")) < hi]
        members.sort(key=lambda r: -abs(_perf(r, "month")))
        picked[key] = [r["ethAddress"] for r in members[:per_cohort]]
    return picked


def compute_hl_cohorts(picked: dict[str, list[str]], states: dict[str, dict[str, Any]], *,
                       population: dict[str, int] | None = None, errors: list[str] | None = None) -> dict[str, Any]:
    labels = {k: lab for k, lab, _, _ in PNL_COHORTS + SIZE_COHORTS}
    out = []
    for key, addrs in picked.items():
        agg = {"long": 0.0, "short": 0.0, "btc_long": 0.0, "btc_short": 0.0, "eth_long": 0.0, "eth_short": 0.0}
        seen = 0
        for a in addrs:
            st = states.get(a)
            if not isinstance(st, dict):
                continue
            seen += 1
            for ap in st.get("assetPositions") or []:
                pos = (ap or {}).get("position") or {}
                szi = _safe_float(pos.get("szi"))
                val = abs(_safe_float(pos.get("positionValue")))
                side = "long" if szi > 0 else "short" if szi < 0 else None
                if side is None:
                    continue
                agg[side] += val
                coin = str(pos.get("coin") or "").upper()
                if coin in ("BTC", "ETH"):
                    agg[f"{coin.lower()}_{side}"] += val
        tot = agg["long"] + agg["short"]

        def ratio(lk, sk, a=agg):
            t = a[lk] + a[sk]
            return round(a[lk] / t * 100, 1) if t > 0 else None

        out.append({
            "cohort": key, "label": labels.get(key, key), "sampled": seen, "population": (population or {}).get(key),
            "long_usd": round(agg["long"]), "short_usd": round(agg["short"]),
            "long_pct": round(agg["long"] / tot * 100, 1) if tot > 0 else None,
            "net_usd": round(agg["long"] - agg["short"]),
            "btc_long_pct": ratio("btc_long", "btc_short"), "eth_long_pct": ratio("eth_long", "eth_short"),
            "bias": None if tot <= 0 else ("偏多" if agg["long"] / tot >= 0.6 else "偏空" if agg["long"] / tot <= 0.4 else "中性"),
        })
    return {"status": "ok" if out and not errors else ("partial" if out else "degraded"), "cohorts": out,
            "errors": errors or [], "fetched_at": datetime.now(UTC).isoformat(),
            "method": ("依 Hyperliquid 公開排行榜的歷史總盈虧與帳戶規模分群，每群取帳戶最大的樣本讀公開 clearinghouseState，"
                       "合計多空名義值；是樣本不是全體普查。")}


def fetch_hl_cohorts(*, fetcher: FetcherFn = default_http_fetch, per_cohort: int = 12) -> dict[str, Any]:
    errors: list[str] = []
    try:
        lb = _fetch_json(fetcher, HL_LEADERBOARD, timeout=60.0)
    except Exception as exc:  # noqa: BLE001
        return compute_hl_cohorts({}, {}, errors=[f"hl_leaderboard:{type(exc).__name__}"])
    rows = (lb or {}).get("leaderboardRows") if isinstance(lb, dict) else None
    if not isinstance(rows, list):
        return compute_hl_cohorts({}, {}, errors=["hl_leaderboard:contract_changed"])
    picked = assign_cohorts(rows, per_cohort=per_cohort)
    population = {}
    for key, _l, lo, hi in PNL_COHORTS:
        population[key] = sum(1 for r in rows if _safe_float(r.get("accountValue")) >= 10_000 and lo <= _perf(r, "allTime") < hi)
    for key, _l, lo, hi in SIZE_COHORTS:
        population[key] = sum(1 for r in rows if lo <= _safe_float(r.get("accountValue")) < hi)
    addrs = sorted({a for v in picked.values() for a in v})
    states: dict[str, dict[str, Any]] = {}

    def one(a):
        body = json.dumps({"type": "clearinghouseState", "user": a}).encode()
        time.sleep(0.05)
        return a, _fetch_json(fetcher, HL_INFO, method="POST", body=body, headers={"Content-Type": "application/json"}, timeout=10.0)

    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(one, a) for a in addrs]
        for f in futs:
            try:
                a, st = f.result()
                states[a] = st
            except Exception as exc:  # noqa: BLE001
                errors.append(f"hl_state:{type(exc).__name__}")
    out = compute_hl_cohorts(picked, states, population=population, errors=sorted(set(errors)))
    out["leaderboard_accounts"] = len(rows)
    out["sampled_addresses"] = len(addrs)
    return out


# ============================================================================
# 2. BGeometrics BTC holder cohorts (30D net position)
# ============================================================================

def compute_bg_cohort(name: str, rows: Any) -> dict[str, Any]:
    if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) and "d" in r for r in rows):
        return {"cohort": name, "status": "degraded", "error": "contract_changed_or_empty"}
    key = next((k for k in rows[-1] if k.startswith("coinsAddr")), None)
    if key is None:
        return {"cohort": name, "status": "degraded", "error": "missing_coins_field"}
    series = [(r["d"], _safe_float(r.get(key), default=float("nan"))) for r in rows]
    series = [(d, v) for d, v in series if not math.isnan(v) and v > 0]
    if len(series) < 2:
        return {"cohort": name, "status": "degraded", "error": "too_few_points"}
    last_d, last_v = series[-1]
    target = (datetime.fromisoformat(last_d) - timedelta(days=30)).date().isoformat()
    base = next(((d, v) for d, v in series if d >= target), series[0])
    chg = last_v - base[1]
    return {"cohort": name, "status": "ok" if base[0] == target else "partial", "as_of": last_d, "btc": round(last_v, 2),
            "base_date": base[0], "net_30d_btc": round(chg, 2), "net_30d_pct": round(chg / base[1] * 100, 3),
            "series": [{"d": d, "btc": round(v, 2)} for d, v in series[-45:]]}


def fetch_bgeometrics(store: RadarStore | None = None, *, fetcher: FetcherFn = default_http_fetch,
                      force: bool = False, max_age_h: float = 20.0) -> dict[str, Any]:
    if store is not None and not force:
        cached = store.latest_ext("bgeometrics")
        if cached and time.time() * 1000 - cached.get("stored_at_ms", 0) < max_age_h * 3600000:
            cached["cache"] = "hit"
            return cached
    start = (datetime.now(UTC) - timedelta(days=40)).date().isoformat()
    cohorts, errors = [], []
    for name, path in BG_SERIES.items():
        try:
            rows = _fetch_json(fetcher, f"{BG_BASE}{path}?startday={start}", timeout=20.0)
            cohorts.append(compute_bg_cohort(name, rows))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"bgeometrics_{name}:{type(exc).__name__}")
            cohorts.append({"cohort": name, "status": "degraded", "error": type(exc).__name__})
    ok = [c for c in cohorts if c.get("status") in ("ok", "partial")]
    out = {"status": "ok" if len(ok) == len(cohorts) else ("partial" if ok else "degraded"), "cohorts": cohorts,
           "errors": errors, "fetched_at": datetime.now(UTC).isoformat(),
           "labels": {"sharks_100_1k": "鯊魚 100–1K BTC", "whales_1k_10k": "鯨魚 1K–10K BTC", "humpbacks_10k_plus": "座頭鯨 10K+ BTC"},
           "rate_limit": "BGeometrics 免費層每小時 10 次、每天 15 次；本機最多每 20 小時重抓一次"}
    if store is not None and ok:
        store.save_ext("bgeometrics", out, ts_ms=int(time.time() * 1000))
    return out


# ============================================================================
# 3. Spot ETF daily net flows (Farside public tables)
# ============================================================================

_DATE_RE = re.compile(r"^\d{1,2} [A-Z][a-z]{2} \d{4}$")


def _flow_num(cell: str) -> float | None:
    c = cell.replace(",", "").strip()
    if c in ("", "-", "–"):
        return None
    neg = c.startswith("(") and c.endswith(")")
    try:
        v = float(c.strip("()"))
    except ValueError:
        return None
    return -v if neg else v


def parse_farside(raw_html: str) -> dict[str, Any]:
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", raw_html, re.DOTALL)
    header: list[str] | None = None
    days = []
    for r in rows:
        cells = [html.unescape(re.sub(r"<[^>]+>", "", c)).strip() for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", r, re.DOTALL)]
        if not cells:
            continue
        if cells[0] in ("Date", "") and cells[-1] == "Total" and len(cells) >= 3:  # ETH page leaves the first header cell empty
            header = cells
            continue
        if header and _DATE_RE.match(cells[0]) and len(cells) == len(header):
            d = datetime.strptime(cells[0], "%d %b %Y").date().isoformat()
            vals = {h: _flow_num(c) for h, c in zip(header[1:], cells[1:], strict=True)}
            days.append({"date": d, "total": vals.pop("Total", None), "by_fund": vals})
    return {"header": header, "days": days}


def compute_etf(asset: str, parsed: dict[str, Any]) -> dict[str, Any]:
    days = [d for d in parsed.get("days") or [] if d.get("total") is not None]
    if not parsed.get("header") or not days:
        return {"asset": asset, "status": "degraded", "error": "contract_changed_or_empty"}
    days.sort(key=lambda d: d["date"])
    last = days[-1]
    def s(n):
        return round(sum(d["total"] for d in days[-n:]), 1)
    return {"asset": asset, "status": "ok", "unit": "US$m", "latest_date": last["date"], "latest_total": last["total"],
            "sum_5d": s(5), "sum_20d": s(20), "cumulative": round(sum(d["total"] for d in days), 1),
            "latest_by_fund": {k: v for k, v in last["by_fund"].items() if v is not None},
            "series": [{"date": d["date"], "total": d["total"]} for d in days[-30:]]}


def fetch_etf_flows(*, fetcher: FetcherFn = default_http_fetch) -> dict[str, Any]:
    out, errors = {}, []
    for asset, url in FARSIDE.items():
        try:
            raw = fetcher(url, "GET", None, {"Accept": "text/html"}, 20.0)
            out[asset] = compute_etf(asset, parse_farside(raw.decode("utf-8", errors="replace")))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"farside_{asset.lower()}:{type(exc).__name__}")
            out[asset] = {"asset": asset, "status": "degraded", "error": type(exc).__name__}
    ok = [v for v in out.values() if v.get("status") == "ok"]
    return {"status": "ok" if len(ok) == len(out) else ("partial" if ok else "degraded"), "assets": out,
            "errors": errors, "source": "Farside Investors 公開 ETF 流量表（美元百萬）", "fetched_at": datetime.now(UTC).isoformat()}


# ============================================================================
# Collector (called by `python -m catos.intel_radar scan`, never by the :8770 process)
# ============================================================================

def _due(store: RadarStore, key: str, every_s: float) -> bool:
    last = float(store.kv_get(f"due:{key}") or 0)
    return time.time() - last >= every_s


def _mark(store: RadarStore, key: str) -> None:
    store.kv_set(f"due:{key}", str(time.time()))


def collect_ext(store: RadarStore, *, fetcher: FetcherFn = default_http_fetch, force: bool = False) -> dict[str, dict[str, Any]]:
    from catos.options_lab import fetch_options_lab

    results: dict[str, dict[str, Any]] = {}
    now_ms = int(time.time() * 1000)
    if force or _due(store, "options", 15 * 60):
        for cur in ("BTC", "ETH"):
            payload, rows = fetch_options_lab(cur, fetcher=fetcher)
            results[f"options_{cur}"] = payload
            if payload.get("status") != "degraded":
                store.save_ext(f"options_{cur}", payload, ts_ms=now_ms)
                store.save_ext(f"options_report_{cur}", payload["report"], ts_ms=now_ms, bucket=payload["report"]["bucket"])
                hour = datetime.fromtimestamp(now_ms / 1000, UTC).strftime("%Y-%m-%dT%H")
                store.save_ext(f"options_hist_{cur}", {"cards": payload["cards"], "constant_maturity": payload["constant_maturity"]},
                               ts_ms=now_ms, bucket=hour)
                store.kv_set(f"options_chain_{cur}", json.dumps(rows))
        _mark(store, "options")
    if force or _due(store, "hl_cohorts", HL_COHORT_EVERY_S):
        hl = fetch_hl_cohorts(fetcher=fetcher)
        results["hl_cohorts"] = hl
        if hl.get("status") != "degraded":
            store.save_ext("hl_cohorts", hl, ts_ms=now_ms)
        _mark(store, "hl_cohorts")
    results["bgeometrics"] = fetch_bgeometrics(store, fetcher=fetcher, force=False)
    if force or _due(store, "etf", 6 * 3600):
        etf = fetch_etf_flows(fetcher=fetcher)
        results["etf"] = etf
        if etf.get("status") != "degraded":
            store.save_ext("etf", etf, ts_ms=now_ms)
        _mark(store, "etf")
    return results
