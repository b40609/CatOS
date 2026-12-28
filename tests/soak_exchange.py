"""Loopback-only transport and fault injection for the combined trial's existing REST double."""
import json
import secrets
import sqlite3
import threading
import time
from collections import Counter
from contextlib import contextmanager
from decimal import Decimal as D
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

from catos.demo_sync import FILLS, ORDER, DemoWire
from tests.test_demo_trial import Exchange

HOST = "127.0.0.1"


def read_book(path):
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        return json.loads(conn.execute("SELECT v FROM kv_state WHERE k='demo'").fetchone()[0])
    finally:
        conn.close()


class LocalWire(DemoWire):
    """Keep DemoWire.send's checks. Replace only the final TLS exchange, never forward auth."""

    def __init__(self, port, token):
        self.http = HTTPConnection(HOST, port, timeout=10)
        self.token = token
        self.timeout_post = False

    def _exchange(self, method, target, headers, body):
        try:
            if self.http.sock is None:
                self.http.connect()
            self.http.sock.settimeout(0.1 if self.timeout_post and method == "POST" and target == ORDER else 10)
            self.http.request(method, target, body, {
                "x-simulated-trading": headers["x-simulated-trading"], "X-Soak": self.token,
            })
            response = self.http.getresponse()
            return response.status, response.read()
        except OSError:
            self.http.close()
            raise


class Market(Exchange):
    def __init__(self):
        super().__init__()
        self.counts = Counter()
        self.seen_ids = set()
        self.frozen = set()
        self.manual = {}
        self.isolated = {}
        self.dust = set()
        self.delay = ""
        self.inject = ""
        self.error = None
        self.posts = []
        self.violations = []
        self.intents = set()
        self.last_id = {}

    def prepare(self, step):
        self.now += step.get("advance", 1000)
        self.mark = step.get("mark", self.mark)
        self.posts, self.violations = [], []
        self.inject = step.get("fault", "")
        if "lot" in step:
            self.step, self.minimum = step["lot"]
        if self.delay == "refused_late" and self.held["clOrdId"] not in self.orders:
            super().route(ORDER, {}, self.held)
        if step.get("release"):
            if self.delay == "late":
                super().route(ORDER, {}, self.held)
            if self.delay:
                self.frozen.discard(self.held["instId"])
            self.delay = ""
        for sym, qty in step.get("manual", {}).items():
            self.manual[sym] = D(qty)
            self.pos[sym] = self.pos.get(sym, 0) + D(qty)
        self.isolated.update(step.get("isolated", {}))
        self.dust.update(step.get("dust", []))
        self.frozen.update(self.manual.keys() | self.isolated.keys() | self.dust)

    def submit(self, p):
        cid, sym = p["clOrdId"], p["instId"]
        size = D(p["sz"])
        old = self.pos.get(sym, 0)
        delta = size if p["side"] == "buy" else -size
        # No new intent for the same delta before evidence of the previous execution.
        book = read_book(self.db)
        prior = [o for o in book["orders"] if o["payload"]["instId"] == sym]
        key = (sym, len(prior), delta, p["reduceOnly"])
        if sym in self.last_id and (not prior or prior[-1]["payload"]["clOrdId"] != self.last_id[sym]):
            self.violations.append("unsettled_post")
        if not book["pending"] or book["pending"]["payload"] != p:
            self.violations.append("missing_durable_intent")
        self.last_id[sym] = cid
        self.posts.append(p)
        self.counts["requests"] += 1
        if cid in self.seen_ids or key in self.intents:
            self.violations.append("duplicate_intent")
        if sym in self.frozen:
            self.violations.append("frozen_post")
        if size < D(self.minimum) or size % D(self.step) or sym in self.dust:
            self.violations.append("invalid_lot")
        if p["reduceOnly"] and (old * delta >= 0 or size > abs(old)):
            self.violations.append("unsafe_reduction")
        if book.get("legs") and not book.get("testing"):
            target = 0 if book["closing"] else target_lots(book, sym)
            wanted = -old if old * target < 0 else target - old
            if not wanted:
                self.violations.append("duplicate_intent")
            elif delta != wanted or p["reduceOnly"] != (old * wanted < 0):
                self.violations.append("wrong_delta")
        if self.violations:
            return 400, b'{"code":"1","data":[]}'
        self.intents.add(key)
        self.seen_ids.add(cid)
        mode, self.inject = self.inject, ""
        self.counts[mode or "normal"] += 1
        self.counts["reduce" if p["reduceOnly"] else "open"] += 1
        if mode in ("late", "refused_fill", "refused_late", "position_first", "fill_first", "duplicate", "refused"):
            self.before = dict(self.pos)
            self.held = p
            self.delay = mode
            self.frozen.add(sym)
        if mode not in ("late", "refused", "refused_late"):
            self.fault = "partial" if mode == "partial" else ""
            rows = super().route(ORDER, {}, p)
            self.fault = ""
        if mode in ("refused_fill", "refused_late", "refused"):
            row = dict(clOrdId=cid, ordId="", tag=p["tag"], sCode="51121")
            return 200, json.dumps(dict(code="1", data=[row])).encode()
        if mode == "timeout":
            return mode, json.dumps(dict(code="0", data=rows)).encode()
        if mode in ("disconnect", "late"):
            return mode, b""
        return 200, json.dumps(dict(code="0", data=rows * (2 if mode == "duplicate" else 1))).encode()

    def send(self, method, target, headers, body):
        self.counts["http"] += 1
        if method == "POST" and target == ORDER:
            return self.submit(json.loads(body))
        if method == "GET" and target.partition("?")[0] == ORDER:
            if (self.delay in ("refused_fill", "refused_late", "refused", "late")
                    and parse_qs(target.partition("?")[2]).get("instId") == [self.held["instId"]]):
                self.counts["not_found"] += 1
                return 200, b'{"code":"51603","data":[]}'
        return super().send(method, target, headers, body)

    def route(self, path, params, p):
        rows = super().route(path, params, p)
        if path.endswith("/positions"):
            if self.delay in ("fill_first", "refused_fill", "refused_late"):
                rows = [dict(instId=s, pos=str(q), posSide="net", mgnMode="cross")
                        for s, q in self.before.items() if q]
            rows.extend(dict(instId=s, pos=q, posSide="net", mgnMode="isolated")
                        for s, q in self.isolated.items())
        if path.endswith("/instruments") and params["instId"] in self.dust:
            rows[0].update(minSz="100000", lotSz="100000")
        if path == FILLS:
            if self.delay in ("position_first", "refused_fill", "refused_late"):
                rows = [r for r in rows if r["clOrdId"] != self.held["clOrdId"]]
            if self.delay == "duplicate":
                rows += rows[:1]
        return rows


def target_lots(book, sym):
    # Independent oracle for the strategy fixture's 0.01 face value and one-contract lots.
    return int(sum(D(leg.get(sym, "0")) for leg in book["legs"].values()) * 100)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.headers.get("X-Soak") != self.server.token:
            self.send_error(403)
            return
        ex = self.server.market
        try:
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            status, data = ex.send(self.command, self.path, self.headers, body)
        except Exception as exc:
            ex.error = exc
            self.close_connection = True
            return
        if status in ("disconnect", "late"):
            self.close_connection = True
            return
        late = status == "timeout"
        if late:
            time.sleep(0.25)
            status = 200
        try:
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except OSError:
            if not late:
                raise
            self.close_connection = True

    do_POST = do_GET


@contextmanager
def serve(ex):
    with ThreadingHTTPServer((HOST, 0), Handler) as server:
        server.market, server.token = ex, secrets.token_hex(16)
        thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            yield server.server_port, server.token
        finally:
            server.shutdown()
            thread.join()
