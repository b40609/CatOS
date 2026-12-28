"""Exchange evidence for the combined beta. No credential discovery, retry or live mode."""
import json
import re
from decimal import Decimal as D
from hashlib import sha256

from catos.demo_trial import Blocked, require
from catos.okx_demo import TAG, DemoClient, HttpsSender, account_issues
from catos_lite.strategies import ALL_10_SWAPS, DailyBar

CANCEL = "/api/v5/trade/cancel-order"
ORDER = "/api/v5/trade/order"
FILLS = "/api/v5/trade/fills"
DAY = 86_400_000
READS = {ORDER, FILLS, "/api/v5/account/config", "/api/v5/account/balance",
         "/api/v5/account/positions", "/api/v5/trade/orders-pending", "/api/v5/trade/orders-algo-pending",
         "/api/v5/public/time", "/api/v5/public/instruments", "/api/v5/public/mark-price", "/api/v5/market/candles"}


def one(rows):
    require(len(rows) == 1)
    return rows[0]


def num(row, key, positive=False):
    raw = row[key]
    require(isinstance(raw, str) and re.fullmatch(r"-?[0-9]{1,30}(?:[.][0-9]{1,30})?", raw))
    value = D(raw)
    require(not positive or value > 0)
    return value


def swap(sym):
    return isinstance(sym, str) and re.fullmatch(r"[A-Z0-9]{1,16}-USDT-SWAP", sym)


def check(method, path):
    require((method == "GET" and path in READS) or (method == "POST" and path in (ORDER, CANCEL)))


class DemoWire(HttpsSender):
    def send(self, method, target, headers, body):
        check(method, target.partition("?")[0])
        if method == "POST" and target == CANCEL:
            p = json.loads(body)
            require(set(p) == {"instId", "ordId"} and swap(p["instId"])
                    and re.fullmatch("[0-9]+", p["ordId"]))
        elif method == "POST":
            p = json.loads(body)
            require(target == ORDER and p["tag"] == TAG and swap(p["instId"])
                    and p["tdMode"] in ("cross", "isolated")
                    and (p["reduceOnly"] is True or (p["tdMode"] == "cross" and p["instId"] in ALL_10_SWAPS)) and p["ordType"] == "market" and p["posSide"] == "net"
                    and p["side"] in ("buy", "sell") and type(p["reduceOnly"]) is bool
                    and re.fullmatch("[0-9a-f]{32}", p["clOrdId"]) and num(p, "sz", True))
        return self._exchange(method, target, headers, body)


class SyncClient(DemoClient):
    def __init__(self, credentials, sender=None, **kwargs):
        super().__init__(credentials, sender or DemoWire(), **kwargs)

    def _check_request(self, method, path):
        check(method, path)

    def get(self, path, **params):
        return self._request("GET", path, params)

    def identity(self):
        row = one(self.get("/api/v5/account/config"))
        uid = row["uid"]
        require(isinstance(uid, str) and uid.isascii() and uid.isdecimal(), "無法辨認模擬帳戶 UID")
        require(row["acctLv"] == "2" and not account_issues(
            dict(acct_lv=row["acctLv"], pos_mode=row["posMode"], perm=row["perm"])),
            "請選單幣保證金、單向持倉，開啟讀取與交易權限，勿開提幣")
        return sha256(uid.encode()).hexdigest()

    def quotes(self, symbols, now):
        rows = self.get("/api/v5/public/mark-price", instType="SWAP")
        result = {}
        for row in rows:
            sym = row["instId"]
            if sym in symbols:
                require(sym not in result and abs(int(row["ts"]) - now) <= 30_000, "標記價重複或過期")
                result[sym] = num(row, "markPx", True)
        require(set(result) == set(symbols), "標記價不完整")
        return result

    def market(self, day):
        bars, specs = {}, {}
        for sym in ALL_10_SWAPS:
            rows = self.closed_candles(sym, DAY, 366)
            require(len(rows) == 366, "日線不足 366 根")
            bars[sym] = [DailyBar(**r) for r in rows]
            for i, bar in enumerate(bars[sym]):
                require(bar.open_time_ms == (day - 366 + i) * DAY and
                        0 < bar.low <= min(bar.open, bar.close) <= max(bar.open, bar.close) <= bar.high,
                        "日線缺漏、過期或價格錯誤")
            specs[sym] = self.spec(sym)
        return dict(daily_bars=bars, daily_closes={s: [b.close for b in bs] for s, bs in bars.items()},
                    day_slot=(day - 1) % 7), specs

    def spec(self, sym):
        row = one(self.get("/api/v5/public/instruments", instType="SWAP", instId=sym))
        require(row["instId"] == sym and row["state"] == "live" and row["ctType"] == "linear"
                and row["ctValCcy"] == sym.split("-")[0] and row["settleCcy"] == "USDT"
                and num(row, "ctMult", True) == 1)
        return [str(num(row, key, True)) for key in ("ctVal", "lotSz", "minSz")]

    def positions_net(self, retained):
        """Keep isolated and cross positions separate, including on the same swap."""
        groups, positions = {}, {}
        for row in self.get("/api/v5/account/positions"):
            sym = row.get("instId")
            require(isinstance(sym, str) and sym.strip() == sym and sym, "部位缺少合約識別，暫停全部送單")
            try:
                qty = num(row, "pos")
            except (KeyError, ValueError, Blocked):
                qty = None
            if qty != 0:
                key = sym + " 逐倉" if row.get("mgnMode") == "isolated" and row.get("posSide") == "net" else sym
                groups.setdefault(key, []).append((row, qty))
        for sym, entries in groups.items():
            row, qty = entries[0]
            if len(entries) > 1:
                reason = "同合約混合模式或重複部位，整個合約保留"
            elif qty is None:
                reason = "部位張數無法辨認"
            elif not swap(row["instId"]) or row.get("mgnMode") not in ("cross", "isolated") or row.get("posSide") != "net":
                reason = "非單向 USDT 永續合約，請至 OKX 模擬盤處理"
            else:
                positions[sym] = qty
                continue
            retained[sym] = ("、".join(str(q) if q is not None else "未知" for _, q in entries), reason)
        return positions

    def open_orders(self):
        for kind in (None, *self.ALGO_TYPES, "iceberg", "twap", "chase", "smart_iceberg"):
            rows = (self.get("/api/v5/trade/orders-algo-pending", ordType=kind) if kind
                    else self.get("/api/v5/trade/orders-pending"))
            yield from rows
            require(len(rows) < 100, "未結委託可能不完整，請到 OKX 核對")

    def post(self, ticket, *, before_send, deadline):
        row = one(self._request("POST", ORDER, payload=ticket["payload"],
                                exp_time_ms=deadline, before_send=before_send))
        require(row["clOrdId"] == ticket["payload"]["clOrdId"] and row["sCode"] == "0"
                and row["tag"] == TAG and row["ordId"].isdecimal())
        ticket["id"] = row["ordId"]

    def fill_rows(self, **params):
        cursor = None
        for _ in range(100):
            page = self.get(FILLS, limit="100", **params)
            require(len(page) <= 100)
            for row in page:
                yield row
                bill = row["billId"]
                require(bill.isascii() and bill.isdecimal() and (cursor is None or int(bill) < cursor),
                        "成交分頁未前進，已停止核對")
            if len(page) < 100:
                return
            cursor = int(page[-1]["billId"])
            require(all(int(r["billId"]) >= cursor for r in page), "成交分頁順序異常")
            params["after"] = str(cursor)
        require(False, "成交頁數過多，無法確認完整性")

    def lookup(self, t, save, cancel_guard=None):
        p = t["payload"]
        key = {"ordId": t["id"]} if t["id"] else {"clOrdId": p["clOrdId"]}
        r = one(self.get(ORDER, instId=p["instId"], **key))
        oid = r["ordId"]
        require(oid.isdecimal() and (not t["id"] or oid == t["id"]) and
                all(r[k] == p[k] for k in ("clOrdId", "tag", "instId", "tdMode", "posSide", "ordType", "side"))
                and str(r["reduceOnly"]).lower() == str(p["reduceOnly"]).lower())
        t["id"] = oid
        qty, size, stamp = num(r, "accFillSz"), num(r, "sz", True), int(r["uTime"])
        require(D(t["cum"]) <= qty <= size <= D(p["sz"]) and stamp >= t["time"],
                "委託回報倒退或數量不符，維持未知")
        t.update(cum=str(qty), time=stamp)
        save()
        if cancel_guard and r["state"] in ("live", "partially_filled"):
            # A cancellation acknowledgement is not a terminal state. Read the order again.
            ack = one(self._request("POST", CANCEL, payload={"instId": p["instId"], "ordId": oid},
                                    before_send=cancel_guard))
            require(ack["sCode"] == "0" and ack["ordId"] == oid and ack["clOrdId"] == p["clOrdId"])
            return self.lookup(t, save)
        fills = parse_fills(self.fill_rows(instId=p["instId"], ordId=oid))
        require(all(f["ordId"] == oid and all(f[k] == p[k] for k in ("clOrdId", "instId", "side"))
                    for f in fills.values()))
        require(all(fills.get(k) == f for k, f in t["seen"].items()))
        t["seen"] = fills
        save()
        require(sum((D(f["fillSz"]) for f in fills.values()), D(0)) == qty, "逐筆成交未齊，維持未知")
        require(r["state"] in ("filled", "canceled", "mmp_canceled") and
                (r["state"] != "filled" or qty == size), "委託尚未結束，等待核對")
        return fills


def parse_fills(rows):
    bills = {}
    result = {}
    for row in rows:
        require(row["feeCcy"] == "USDT" and row["side"] in ("buy", "sell") and swap(row["instId"]))
        key = row["instId"] + "/" + row["tradeId"]
        require(row["tradeId"].isdecimal() and row["ordId"].isdecimal() and row["clOrdId"]
                and row["fillTime"].isdecimal() and row["ts"].isdecimal())
        bill = row["billId"]
        require(bill not in bills or bills[bill] == key)
        bills[bill] = key
        item = {k: row[k] for k in ("instId", "ordId", "clOrdId", "side", "fillTime", "ts", "billId")}
        item.update({k: str(num(row, k, k != "fee")) for k in ("fillSz", "fillPx", "fee")})
        require(key not in result or result[key] == item)
        result[key] = item
    return result
