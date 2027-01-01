"""First use of the existing public 4H archive downloader, with a separate offline transport."""
import json
import time
from http.client import HTTPSConnection
from urllib.parse import parse_qs, urlsplit

from tools import fetch_okx_multi_research as history
from catos_lite.ledger import MarketSeriesStore
from catos_lite.api import _csv_funding_days, _funding_ok, _market_activation_error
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


def prepare(runtime, offline):
    root = runtime.work_dir.parent / "history"
    end = int(time.time()) // 86400 * history.DAY_MS
    symbols = (*ALL_10_SWAPS, *(coin + "-USDT" for coin in CARRY_3_COINS))
    # BTC alone can supply 390 dates, but a snapshot needs every market.
    if all((root / symbol / "candles_4h.csv").is_file() for symbol in symbols):
        store = MarketSeriesStore(root)
        if store.source == "okx_local_archive" and not _market_activation_error(store):
            runtime.ctx()["market_store"] = store
            return
    client = history.PacedClient(opener=fake_get, sleep=lambda _: None) if offline else history.PacedClient(opener=public_get)
    start = end - 390 * history.DAY_MS
    days = list(range(start, end, history.DAY_MS))
    for index, symbol in enumerate(symbols, 1):
        print(f"正在核對或下載行情 {index}/{len(symbols)}  {symbol}", flush=True)
        swap = symbol.endswith("-SWAP")
        # R2 could save a valid manifest for incomplete funding. Only reuse
        # swaps whose funding passes the same check as strategy activation.
        resume = not swap or _funding_ok(_csv_funding_days(root / symbol / "funding_full.csv"), days)
        history.fetch_one_instrument(client, inst_id=symbol, inst_type="SWAP" if swap else "SPOT",
                                     bar="4H", start_ms=start, end_ms=end, out_dir=root, resume=resume,
                                     checkpoint_pages=1)
    store = MarketSeriesStore(root)
    if _market_activation_error(store):
        raise ValueError("Incomplete market history")
    runtime.ctx()["market_store"] = store
