"""First use of the existing public 4H archive downloader, with a separate offline transport."""
import csv
import json
import time
from http.client import HTTPSConnection
from urllib.parse import parse_qs, urlsplit

from tools import fetch_okx_multi_research as history
from catos_lite.ledger import MarketSeriesStore
from catos_lite.api import _funding_ok, _market_activation_error
from catos_lite.strategies import ALL_10_SWAPS, CARRY_3_COINS


def public_get(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc not in ("www.okx.com", "static.okx.com"):
        raise ValueError("Unexpected archive host")
    # No credentials or redirects. Only the downloader's public endpoints and monthly archives.
    conn = HTTPSConnection(parts.netloc, timeout=20)
    try:
        conn.request("GET", parts.path + ("?" + parts.query if parts.query else ""),
                     headers={"User-Agent": history.USER_AGENT, "x-simulated-trading": "1"})
        response = conn.getresponse()
        return response.status, response.read()
    finally:
        conn.close()


def fake_get(url):
    parts = urlsplit(url)
    query = parse_qs(parts.query)
    cursor = int(query.get("after", ["0"])[0])
    if parts.path == history.INSTRUMENTS_PATH:
        data = [{"instId": query["instId"][0]}]
    elif parts.path == history.CANDLES_PATH:
        data = []
        for i in range(1, 101):
            ms = cursor - i * history.BAR_MS["4H"]
            price = str(10000 + ms // history.DAY_MS)
            data.append([str(ms), price, price, price, price, "0", "0", "0", "1"])
    elif parts.path == history.MDH_PATH:
        data = []
    elif parts.path == history.FUNDING_PATH:
        data = [{"fundingTime": str(cursor - i * 28800000), "fundingRate": "0.0001"} for i in range(1, 101)]
    else:
        raise ValueError("Unexpected test URL")
    return 200, json.dumps({"code": "0", "data": data}).encode()


def _complete(directory, days, end):
    """Check the same files before reuse and after download, before the store parses them."""
    if not history.verify_existing_dir(directory, end):
        return False
    try:
        with (directory / "candles_4h.csv").open(encoding="utf-8", newline="") as stream:
            expected = range(days[0], end, history.BAR_MS["4H"])
            for stamp, row in zip(expected, csv.DictReader(stream), strict=True):
                if int(row["open_time_ms"]) != stamp:
                    return False
                for key in ("open", "high", "low", "close"):
                    history._valid_price(row[key], key)
        if directory.name.endswith("-SWAP"):
            funding_days = set()
            with (directory / "funding_full.csv").open(encoding="utf-8", newline="") as stream:
                for row in csv.DictReader(stream):
                    history._valid_rate(row["funding_rate"], "funding_rate")
                    funding_days.add(int(row["funding_time_ms"]) // history.DAY_MS * history.DAY_MS)
            return _funding_ok(funding_days, days)
        return True
    except (OSError, csv.Error, KeyError, TypeError, ValueError, history.FetchError):
        return False


def prepare(runtime, offline):
    root = runtime.work_dir.parent / "history"
    end = int(time.time()) // 86400 * history.DAY_MS
    symbols = (*ALL_10_SWAPS, *(coin + "-USDT" for coin in CARRY_3_COINS))
    client = history.PacedClient(opener=fake_get, sleep=lambda _: None) if offline else history.PacedClient(opener=public_get)
    start = end - 390 * history.DAY_MS
    days = list(range(start, end, history.DAY_MS))
    for index, symbol in enumerate(symbols, 1):
        print(f"正在核對或下載行情 {index}/{len(symbols)}  {symbol}", flush=True)
        directory = root / symbol
        if _complete(directory, days, end):
            continue
        history.fetch_one_instrument(client, inst_id=symbol, inst_type="SWAP" if symbol.endswith("-SWAP") else "SPOT",
                                     bar="4H", start_ms=start, end_ms=end, out_dir=root, resume=False,
                                     checkpoint_pages=1)
        if not _complete(directory, days, end):
            raise ValueError("Incomplete market history")
    store = MarketSeriesStore(root)
    if _market_activation_error(store):
        raise ValueError("Incomplete market history")
    runtime.ctx()["market_store"] = store
