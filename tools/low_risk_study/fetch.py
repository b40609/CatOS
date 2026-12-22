"""公開行情下載器（可續傳、已存在就跳過）。

全部是免金鑰的公開端點，輸出只寫到 data/lowrisk/（git 忽略）。
用法：python -m tools.low_risk_study.fetch <來源> [...]
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import re
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data" / "lowrisk"
UA = {"User-Agent": "Mozilla/5.0 (offline-research)"}
OKX = "https://www.okx.com"
BINANCE_S3 = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
BINANCE_DL = "https://data.binance.vision"
UTC = dt.timezone.utc
START = dt.datetime(2021, 12, 1, tzinfo=UTC)
END = dt.datetime(2026, 12, 22, tzinfo=UTC)
_local = threading.local()


def session() -> requests.Session:
    if not hasattr(_local, "s"):
        _local.s = requests.Session()
        _local.s.headers.update(UA)
    return _local.s


class Pace:
    """同一主機的請求節流（全執行緒共用）。"""

    def __init__(self, gap: float):
        self.gap, self.lock, self.next = gap, threading.Lock(), 0.0

    def wait(self) -> None:
        with self.lock:
            now = time.monotonic()
            delay = max(0.0, self.next - now)
            self.next = max(now, self.next) + self.gap
        if delay:
            time.sleep(delay)


def get(url: str, pace: Pace | None = None, *, method="GET", tries=5, ok404=False, **kw):
    last = None
    for i in range(tries):
        if pace:
            pace.wait()
        try:
            r = session().request(method, url, timeout=60, **kw)
            if r.status_code == 404 and ok404:
                return None
            if r.status_code == 200:
                return r
            last = f"HTTP {r.status_code}"
        except requests.RequestException as e:
            last = repr(e)
        time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"{url}: {last}")


def write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_bytes(data)
    tmp.replace(path)


def ms(d: dt.datetime) -> int:
    return int(d.timestamp() * 1000)


# ---------- OKX ----------
OKX_PACE = Pace(0.25)


def okx_candles(inst: str, bar: str, start: int, end: int, tail: bool = False) -> None:
    path = OUT / "okx" / f"{'tail' if tail else 'candles'}_{inst}_{bar}.csv"
    if path.exists():
        return
    rows, after = {}, end
    while after > start:
        r = get(f"{OKX}/api/v5/market/history-candles", OKX_PACE,
                params={"instId": inst, "bar": bar, "after": after, "limit": 100}).json()
        page = r.get("data") or []
        if not page:
            break
        for k in page:
            rows[int(k[0])] = k[:6] + [k[8]]
        after = int(page[-1][0])
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["ts", "open", "high", "low", "close", "vol", "confirm"])
    w.writerows(rows[t] for t in sorted(rows) if t >= start and rows[t][6] == "1")
    write(path, buf.getvalue().encode())
    print("candles", inst, bar, len(rows), flush=True)


def okx_lending(ccy: str) -> None:
    """OKX 簡單賺幣歷史利率：rate=借方利率、lendingRate=出借人實得（年化）。"""
    path = OUT / "okx" / f"lending_{ccy}.csv"
    if path.exists():
        return
    rows, after, start = {}, ms(END), ms(START)
    while after > start:
        r = get(f"{OKX}/api/v5/finance/savings/lending-rate-history", OKX_PACE,
                params={"ccy": ccy, "after": after, "limit": 100}).json()
        page = r.get("data") or []
        if not page:
            break
        for k in page:
            rows[int(k["ts"])] = (k["rate"], k["lendingRate"])
        after = min(int(k["ts"]) for k in page)
    buf = "ts,borrow_rate,lend_rate\n" + "".join(f"{t},{a},{b}\n" for t, (a, b) in sorted(rows.items()))
    write(path, buf.encode())
    print("lending", ccy, len(rows), flush=True)


def okx_archive(module: int, inst_type: str, family: str, sink) -> None:
    """market-data-history 月檔；sink(yyyymm, zip bytes) 負責存檔。"""
    cur = START - dt.timedelta(days=60)
    urls = {}
    while cur < END:
        nxt = min(cur + dt.timedelta(days=240), END)
        r = get(f"{OKX}/api/v5/public/market-data-history", OKX_PACE, params={
            "module": module, "instType": inst_type, "instFamilyList": family,
            "dateAggrType": "monthly", "begin": ms(cur), "end": ms(nxt)}).json()
        for d in r.get("data") or []:
            for det in d["details"]:
                for g in det["groupDetails"]:
                    urls[g["filename"]] = g["url"]
        cur = nxt
    for name, url in sorted(urls.items()):
        sink(name, url)


def okx_futures(family: str) -> None:
    """到期交割合約 1m K 線月檔 → 只留 4H 收盤（含到期合約，無倖存者偏差）。"""
    d = OUT / "okx_futures" / family

    def sink(name, url):
        path = d / (name[:-4] + ".4h.csv")
        if path.exists():
            return
        raw = get(url, OKX_PACE).content
        out: dict[tuple[str, int], list] = {}
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            for n in z.namelist():
                rd = csv.DictReader(io.TextIOWrapper(z.open(n), "utf-8-sig"))
                for row in rd:
                    t = int(row["open_time"]) // 14_400_000 * 14_400_000
                    k = (row["instrument_name"], t)
                    o, h, lo, c, v = (float(row[x]) for x in ("open", "high", "low", "close", "vol"))
                    b = out.get(k)
                    if b is None:
                        out[k] = [o, h, lo, c, v, int(row["open_time"])]
                    else:
                        b[1], b[2], b[4] = max(b[1], h), min(b[2], lo), b[4] + v
                        if int(row["open_time"]) >= b[5]:
                            b[3], b[5] = c, int(row["open_time"])
        s = "inst,ts,open,high,low,close,vol\n" + "".join(
            f"{i},{t},{b[0]},{b[1]},{b[2]},{b[3]},{b[4]}\n" for (i, t), b in sorted(out.items()))
        write(path, s.encode())
        print("fut", name, len(out), flush=True)

    okx_archive(2, "FUTURES", family, sink)


def okx_futures_tail(family: str, since: dt.datetime) -> None:
    """當月月檔還沒出，用 history-candles 補現存交割合約的 4H 尾段（當月已到期的週合約補不到）。"""
    path = OUT / "okx_futures" / family / f"tail-{since:%Y-%m}.4h.csv"
    if path.exists():
        return
    lines, n = [], 0
    for r in get(f"{OKX}/api/v5/public/instruments", OKX_PACE,
                 params={"instType": "FUTURES", "instFamily": family}).json()["data"]:
        inst, after = r["instId"], ms(END)
        while after > ms(since):
            page = get(f"{OKX}/api/v5/market/history-candles", OKX_PACE, params={
                "instId": inst, "bar": "4H", "after": after, "limit": 100}).json().get("data") or []
            if not page:
                break
            lines += [(inst, int(k[0]), *k[1:6]) for k in page if k[8] == "1" and int(k[0]) >= ms(since)]
            after = int(page[-1][0])
        n += 1
    write(path, ("inst,ts,open,high,low,close,vol\n" + "".join(
        ",".join(map(str, x)) + "\n" for x in sorted(set(lines)))).encode())
    print("futtail", family, n, len(lines), flush=True)


def okx_funding(inst_family: str) -> None:
    path = OUT / "okx" / f"funding_{inst_family}-SWAP.csv"
    if path.exists():
        return
    rows: dict[int, str] = {}

    def sink(name, url):
        with zipfile.ZipFile(io.BytesIO(get(url, OKX_PACE).content)) as z:
            for n in z.namelist():
                for row in csv.reader(io.TextIOWrapper(z.open(n), "utf-8-sig")):
                    if len(row) >= 3 and row[-1].isdigit():
                        rows[int(row[-1])] = row[-2]

    okx_archive(3, "SWAP", inst_family, sink)
    after = ms(END)
    while True:
        page = get(f"{OKX}/api/v5/public/funding-rate-history", OKX_PACE, params={
            "instId": f"{inst_family}-SWAP", "after": after, "limit": 100}).json().get("data") or []
        if not page:
            break
        for k in page:
            rows[int(k["fundingTime"])] = k["realizedRate"]
        after = int(page[-1]["fundingTime"])
    write(path, ("ts,rate\n" + "".join(f"{t},{r}\n" for t, r in sorted(rows.items()))).encode())
    print("funding", inst_family, len(rows), flush=True)


# ---------- Binance 公開封存（含已下架） ----------
def s3_list(prefix: str, delimiter: str = "/") -> tuple[list[str], list[str]]:
    keys, prefixes, marker = [], [], ""
    while True:
        t = get(BINANCE_S3, params={"delimiter": delimiter, "prefix": prefix, "marker": marker}).text
        keys += re.findall(r"<Key>([^<]+)</Key>", t)
        prefixes += re.findall(r"<CommonPrefixes><Prefix>([^<]+)</Prefix>", t)
        if "<IsTruncated>true" not in t:
            return keys, prefixes
        m = re.search(r"<NextMarker>([^<]+)</NextMarker>", t)
        marker = m.group(1) if m else (keys or prefixes)[-1]


def binance(kind: str, workers: int = 16) -> None:
    """kind: funding | um1d | spot1d。每個幣合併成一個 csv。"""
    base = {"funding": "data/futures/um/monthly/fundingRate/",
            "um1d": "data/futures/um/monthly/klines/",
            "spot1d": "data/spot/monthly/klines/"}[kind]
    _, pre = s3_list(base)
    syms = [p[len(base):-1] for p in pre]
    syms = [s for s in syms if s.endswith("USDT") and re.fullmatch(r"[0-9A-Z]+", s)]
    if kind == "spot1d":
        um = {p.stem for p in (OUT / "binance" / "funding").glob("*.csv")}
        strip = re.compile(r"^(1000000|1000|1M)")
        want = um | {strip.sub("", s) for s in um}
        syms = [s for s in syms if s in want or s in ("USDCUSDT", "TUSDUSDT", "FDUSDUSDT", "BUSDUSDT", "USTCUSDT",
                                                      "USTUSDT", "DAIUSDT", "USDPUSDT")]
    print(kind, len(syms), "symbols", flush=True)

    def one(sym: str) -> None:
        path = OUT / "binance" / kind / f"{sym}.csv"
        if path.exists():
            return
        sub = f"{base}{sym}/" + ("" if kind == "funding" else "1d/")
        keys = [k for k in s3_list(sub)[0] if k.endswith(".zip")]
        lines = []
        for k in keys:
            if (m := re.search(r"(\d{4})-(\d{2})\.zip$", k)) and int(m.group(1)) < 2021:
                continue
            r = get(f"{BINANCE_DL}/{k}", ok404=True)
            if r is None:
                continue
            with zipfile.ZipFile(io.BytesIO(r.content)) as z:
                for ln in z.read(z.namelist()[0]).decode().splitlines():
                    if ln and ln[0].isdigit():
                        c = ln.split(",")
                        lines.append((int(c[0]), f"{c[0]},{c[-1]}" if kind == "funding"
                                      else ",".join([c[0], c[1], c[2], c[3], c[4], c[7]])))
        head = "ts,rate\n" if kind == "funding" else "ts,open,high,low,close,quote_vol\n"
        write(path, (head + "\n".join(x for _, x in sorted(lines)) + "\n").encode())

    with ThreadPoolExecutor(workers) as ex:
        for i, _ in enumerate(ex.map(one, syms), 1):
            if i % 100 == 0:
                print(kind, i, "/", len(syms), flush=True)
    print(kind, "done", flush=True)


def binance_dated(workers: int = 12) -> None:
    """季度交割合約（含已到期）、對應現貨與永續的 4H K 線，以及幣本位資金費。"""
    jobs = []
    for mkt in ("um", "cm"):
        base = f"data/futures/{mkt}/monthly/klines/"
        for p in s3_list(base)[1]:
            sym = p[len(base):-1]
            if re.fullmatch(r"(BTC|ETH|SOL|XRP|BNB|DOGE|ADA|LINK)USDT?_\d{6}", sym) or \
                    sym in ("BTCUSDT", "ETHUSDT", "BTCUSD_PERP", "ETHUSD_PERP", "SOLUSD_PERP", "XRPUSD_PERP",
                            "BNBUSD_PERP", "DOGEUSD_PERP", "ADAUSD_PERP", "LINKUSD_PERP"):
                jobs.append((f"{base}{sym}/4h/", OUT / "binance" / "dated" / f"{mkt}_{sym}.csv", True))
    for c in ("BTC", "ETH", "SOL", "XRP", "BNB", "DOGE", "ADA", "LINK"):
        jobs.append((f"data/spot/monthly/klines/{c}USDT/4h/", OUT / "binance" / "dated" / f"spot_{c}USDT.csv", True))
        jobs.append((f"data/futures/cm/monthly/fundingRate/{c}USD_PERP/",
                     OUT / "binance" / "dated" / f"cmfund_{c}USD_PERP.csv", False))

    def one(job):
        prefix, path, kline = job
        if path.exists():
            return
        rows = {}
        for k in s3_list(prefix)[0]:
            m = re.search(r"(\d{4})-(\d{2})\.zip$", k)
            if not m or int(m.group(1)) < 2021:
                continue
            r = get(f"{BINANCE_DL}/{k}", ok404=True)
            if r is None:
                continue
            with zipfile.ZipFile(io.BytesIO(r.content)) as z:
                for ln in z.read(z.namelist()[0]).decode().splitlines():
                    if ln and ln[0].isdigit():
                        c = ln.split(",")
                        t = int(c[0]) // (1000 if len(c[0]) > 13 else 1)
                        rows[t] = ",".join([str(t), c[1], c[2], c[3], c[4], c[7]]) if kline else f"{t},{c[-1]}"
        head = "ts,open,high,low,close,quote_vol\n" if kline else "ts,rate\n"
        write(path, (head + "".join(rows[t] + "\n" for t in sorted(rows))).encode())

    with ThreadPoolExecutor(workers) as ex:
        list(ex.map(one, jobs))
    print("dated", len(jobs), "done", flush=True)


def binance_dated_tail(since: dt.date, last: dt.date) -> None:
    """當月月檔還沒出，用日檔補 BTC／ETH 現貨、永續與交割合約的 4H 尾段。"""
    jobs = [(f"data/spot/daily/klines/{c}USDT/4h/{c}USDT", f"spot_{c}USDT") for c in ("BTC", "ETH")]
    for mkt in ("um", "cm"):
        base = f"data/futures/{mkt}/daily/klines/"
        for p in s3_list(base)[1]:
            sym = p[len(base):-1]
            m = re.fullmatch(r"(BTC|ETH)USDT?_(\d{6})", sym)
            if (m and m.group(2) >= f"{since:%y%m%d}") or (mkt == "um" and sym in ("BTCUSDT", "ETHUSDT")):
                jobs.append((f"{base}{sym}/4h/{sym}", f"{mkt}_{sym}"))
    for prefix, name in jobs:
        path = OUT / "binance" / "dated_tail" / f"{name}.csv"
        if path.exists():
            continue
        rows, d = {}, since
        while d <= last:
            r = get(f"{BINANCE_DL}/{prefix}-4h-{d:%Y-%m-%d}.zip", ok404=True)
            d += dt.timedelta(days=1)
            if r is None:
                continue
            with zipfile.ZipFile(io.BytesIO(r.content)) as z:
                for ln in z.read(z.namelist()[0]).decode().splitlines():
                    if ln and ln[0].isdigit():
                        c = ln.split(",")
                        t = int(c[0]) // (1000 if len(c[0]) > 13 else 1)
                        rows[t] = ",".join([str(t), c[1], c[2], c[3], c[4], c[7]])
        if rows:
            write(path, ("ts,open,high,low,close,quote_vol\n" + "".join(rows[t] + "\n" for t in sorted(rows))).encode())
        print("datedtail", name, len(rows), flush=True)


# ---------- 台灣期交所／證交所／櫃買 ----------
TAIFEX_PACE, TWSE_PACE, TPEX_PACE = Pace(1.0), Pace(2.2), Pace(1.5)


def taifex(kind: str, years: list[int]) -> None:
    url = f"https://www.taifex.com.tw/cht/3/{kind}DataDown"
    for y in years:
        d = OUT / "taifex" / kind
        if y < 2026:
            p = d / f"{y}.zip"
            if not p.exists():
                b = get(url, TAIFEX_PACE, method="POST", data={"down_type": "2", "his_year": str(y)}).content
                zipfile.ZipFile(io.BytesIO(b)).testzip()
                write(p, b)
                print(kind, y, len(b), flush=True)
            continue
        for m in range(1, 13):
            a = dt.date(y, m, 1)
            z = min((a + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1), dt.date(2026, 12, 21))
            # 期交所單次上限一個月；選擇權資料量大，拆半月
            cuts = [(a, z)] if kind == "fut" else [(a, a.replace(day=15)), (a.replace(day=16), z)]
            for i, (s, e) in enumerate(cuts):
                p = d / f"{y}{m:02d}_{i}.csv"
                if p.exists():
                    continue
                b = get(url, TAIFEX_PACE, method="POST", data={
                    "down_type": "1", "commodity_id": "all" if kind == "fut" else "TXO", "commodity_id2": "",
                    "queryStartDate": s.strftime("%Y/%m/%d"), "queryEndDate": e.strftime("%Y/%m/%d")}).content
                write(p, b)
                print(kind, y, m, i, len(b), flush=True)


def _num(x: str) -> str:
    return re.sub(r"<[^>]+>|,", "", x).strip()


def tw_daily(start: int, end: int) -> None:
    """每日全市場收盤（上市＋上櫃，含已下市），只留代號、收盤、成交金額。"""
    day = dt.date(start, 1, 1)
    days = []
    while day <= min(dt.date(end, 12, 31), dt.date(2026, 12, 21)):
        if day.weekday() < 5:
            days.append(day)
        day += dt.timedelta(days=1)

    def twse(x: dt.date):
        p = OUT / "twse" / f"{x:%Y%m%d}.csv"
        if p.exists():
            return
        j = get("https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX", TWSE_PACE,
                params={"date": f"{x:%Y%m%d}", "type": "ALLBUT0999", "response": "json"}).json()
        rows, taiex = [], ""
        for t in j.get("tables") or []:
            f = t.get("fields") or []
            if "證券代號" in f and "收盤價" in f:
                a, b, c = f.index("證券代號"), f.index("收盤價"), f.index("成交金額")
                rows = [(r[a].strip(), _num(r[b]), _num(r[c])) for r in t["data"]]
            elif f[:1] == ["指數"] and not taiex:
                for r in t["data"]:
                    if r[0] == "發行量加權股價指數":
                        taiex = _num(r[1])
            elif f[:1] == ["報酬指數"]:
                for r in t["data"]:
                    if r[0] == "發行量加權股價報酬指數":
                        rows.append(("TAIEX_TR", _num(r[1]), "0"))
        if taiex:
            rows.append(("TAIEX", taiex, "0"))
        write(p, ("id,close,value\n" + "".join(",".join(r) + "\n" for r in rows)).encode())

    def tpex(x: dt.date):
        p = OUT / "tpex" / f"{x:%Y%m%d}.csv"
        if p.exists():
            return
        j = get("https://www.tpex.org.tw/www/zh-tw/afterTrading/otc", TPEX_PACE,
                params={"date": f"{x:%Y/%m/%d}", "type": "EW", "response": "json"}).json()
        rows = []
        for t in j.get("tables") or []:
            f = [c.strip() for c in t.get("fields") or []]
            if "代號" in f and "收盤" in f:
                a, b = f.index("代號"), f.index("收盤")
                c = next((i for i, n in enumerate(f) if n.startswith("成交金額")), b)
                rows = [(r[a].strip(), _num(r[b]), _num(r[c])) for r in t["data"]]
        write(p, ("id,close,value\n" + "".join(",".join(r) + "\n" for r in rows)).encode())

    def loop(fn, name):
        for i, x in enumerate(days, 1):
            fn(x)
            if i % 200 == 0:
                print(name, i, "/", len(days), flush=True)

    with ThreadPoolExecutor(2) as ex:
        list(ex.map(lambda a: loop(*a), [(twse, "twse"), (tpex, "tpex")]))
    print("tw_daily done", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("job", choices=["okx", "lending", "futures", "futtail", "funding", "binance", "taifex", "tw"])
    ap.add_argument("args", nargs="*")
    a = ap.parse_args()
    s, e = ms(START), ms(END)
    if a.job == "okx":
        for x in a.args:
            inst, bar, *since = x.split(":")
            if since:  # 只補尾段；主段沿用環境變數 CATOS_BASE_OKX 指到的既有行情（唯讀）
                okx_candles(inst, bar, ms(dt.datetime.fromisoformat(since[0]).replace(tzinfo=UTC)), e, True)
            else:
                okx_candles(inst, bar, s, e)
    elif a.job == "lending":
        for c in a.args:
            okx_lending(c)
    elif a.job == "futures":
        for f in a.args:
            okx_futures(f)
    elif a.job == "futtail":
        for f in a.args:
            okx_futures_tail(f, dt.datetime(2026, 12, 1, tzinfo=UTC))
    elif a.job == "funding":
        for f in a.args:
            okx_funding(f)
    elif a.job == "binance":
        for k in a.args:
            if k == "datedtail":
                binance_dated_tail(dt.date(2026, 12, 1), dt.date(2026, 12, 21))
            elif k == "dated":
                binance_dated()
            else:
                binance(k)
    elif a.job == "taifex":
        kind, y0, y1 = a.args
        taifex(kind, list(range(int(y0), int(y1) + 1)))
    elif a.job == "tw":
        tw_daily(int(a.args[0]), int(a.args[1]))
    print(json.dumps({"job": a.job, "args": a.args, "status": "done"}), flush=True)


if __name__ == "__main__":
    main()
