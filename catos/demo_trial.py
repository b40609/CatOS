"""Single-account OKX Demo guard. Exchange reports are never accumulated into balances."""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import UTC, datetime
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

from catos import kill_switch, risk
from catos.demo_bot import AccountGuard, accounts_directory
from catos.local_sim_r4 import atomic_json
from catos.okx_demo import (DEFAULT_INST, TAG, BeforeSubmission, DemoClient, DemoError, HttpsSender,
                            OkxApiError, _dec, _inst, account_issues, load_credentials)
from catos_lite.process_lock import exec_lock_for

ORDER = "/api/v5/trade/order"
FILLS = "/api/v5/trade/fills"


def require(condition, message="交易所資料不完整或身分不符，請到 OKX 核對"):
    if not condition:
        raise DemoError(message)


def number(row, key, *, positive=False):
    require(isinstance(row.get(key), str))
    value = _dec(row, key)
    require(value is not None and (not positive or value > 0))
    return value


def one(rows):
    require(len(rows) == 1 and isinstance(rows[0], dict))
    return rows[0]


class Switch:
    """One per installation/user, including detached Bots. Missing state defaults to stopped."""

    def __init__(self, root):
        self.path = Path(root) / "trial" / "switch.json"
        self.lock = exec_lock_for(self.path.with_suffix(".lock"))

    def read(self):
        if not self.path.exists():
            return dict(stopped=True, version="initial")
        item = json.loads(self.path.read_text("utf8"))
        require(type(item["stopped"]) is bool and re.fullmatch("[a-f0-9]{32}", item["version"]))
        return item

    def change(self, stop, version=None):
        with self.lock.hold("demo-switch", timeout=15):
            if not stop:
                current = self.read()
                require(current["stopped"] and version == current["version"], "停止狀態已變更，請重新整理")
            state = dict(stopped=stop, version=uuid.uuid4().hex)
            atomic_json(self.path, state)
            return state

    def enabled(self, version):
        state = self.read()
        return not state["stopped"] and version == state["version"]


class _Wire(HttpsSender):
    """Only the guarded client uses this transport. Old CLI/portfolio senders are read-only."""

    def send(self, method, target, headers, body):
        return self._exchange(method, target, headers, body)


class TrialClient(DemoClient):
    def __init__(self, credentials, *, root, sender=None, kill_path=None, **kwargs):
        super().__init__(credentials, sender if sender is not None else _Wire(), **kwargs)
        self.root = Path(root)
        self.switch = Switch(root)
        self.version = self.switch.read()["version"]
        self.kill_path = kill_path
        self.guard = None
        self._fills = {}
        self._posting = False
        self._algo_ids = {}

    def stopped(self):
        return not self.switch.enabled(self.version)

    def account_config(self):
        config = super().account_config()
        require(config["uid"] and config["uid"] != "None" and not account_issues(config),
                "請確認模擬帳戶為單向合約模式，金鑰有交易權限且無提幣權限")
        guard = AccountGuard(self.root, config["uid"])
        require(self.guard is None or self.guard.uid_sha256 == guard.uid_sha256)
        self.guard = guard
        self.ticket = self.switch.path.parent / (guard.uid_sha256[:32] + ".order.json")
        return config

    def _request(self, method, path, params=None, payload=None, exp_time_ms=None):
        if method == "POST":
            require(self.guard is not None)
            require((path == ORDER and self._posting) or path in {
                "/api/v5/trade/order-algo", "/api/v5/trade/amend-algos", "/api/v5/trade/cancel-algos"
            }, "禁止舊交易入口或按客戶單號撤單")
        rows = super()._request(method, path, params, payload, exp_time_ms)
        if method == "POST" and path == ORDER:
            row = one(rows)
            require(row.get("clOrdId") == payload["clOrdId"] and row.get("sCode") == "0"
                    and isinstance(row.get("ordId"), str) and row["ordId"].isdecimal(),
                    "送單回報無法辨認，僅能查詢原單")
        return rows

    def mark_price(self, inst_id=DEFAULT_INST):
        row = one(self._request("GET", "/api/v5/public/mark-price",
                                {"instType": "SWAP", "instId": _inst(inst_id)}))
        require(row.get("instId") == inst_id)
        return number(row, "markPx", positive=True)

    def place_protection(self, payload):
        aid = super().place_protection(payload)
        self._algo_ids[payload["algoClOrdId"]] = aid
        ticket = self._ticket()
        require(ticket and not ticket["reduceOnly"] and ticket["ordId"])
        atomic_json(self.ticket.with_suffix(".algo"), dict(cid=payload["algoClOrdId"], aid=aid,
                                                           inst=payload["instId"], opening=ticket["ordId"]))
        return aid

    def protection_order(self, inst_id, algo_cl_ord_id):
        row = super().protection_order(inst_id, algo_cl_ord_id)
        if row:
            evidence = self.ticket.with_suffix(".algo")
            if evidence.exists():
                saved = json.loads(evidence.read_text("utf8"))
                if saved["cid"] == algo_cl_ord_id:
                    require(saved["aid"] == row["algo_id"])
            require(self._algo_ids.setdefault(algo_cl_ord_id, row["algo_id"]) == row["algo_id"])
        return row

    def amend_protection(self, payload):
        require(self.protection_order(payload["instId"], payload["algoClOrdId"]))
        super().amend_protection(payload)

    def _ticket(self):
        require(self.guard is not None)
        if not self.ticket.exists():
            return None
        ticket = json.loads(self.ticket.read_text("utf8"))
        require(ticket["uid"] == self.guard.uid_sha256 and type(ticket["pending"]) is bool)
        return ticket

    def _lookup(self, ticket):
        """Pin ordId on first sight, even if fills are still missing. Never fall back to another order."""
        query = {"instId": ticket["instId"], "clOrdId": ticket["clOrdId"]}
        if ticket["ordId"]:
            query["ordId"] = ticket["ordId"]
        row = one(self._request("GET", ORDER, query))
        oid = row.get("ordId")
        require(isinstance(oid, str) and oid.isdecimal() and
                (not ticket["ordId"] or oid == ticket["ordId"]) and row.get("tag") == TAG and
                all(row.get(k) == ticket[k] for k in ("instId", "clOrdId", "side")) and
                row.get("tdMode") == "cross" and row.get("posSide") == "net" and
                row.get("ordType") == "market" and row.get("reduceOnly") == str(ticket["reduceOnly"]).lower() and
                number(row, "sz", positive=True) == Decimal(ticket["sz"]))
        if not ticket["ordId"]:
            ticket["ordId"] = oid
            atomic_json(self.ticket, ticket)
        total = number(row, "accFillSz")
        state = row["state"]
        require(0 <= total <= Decimal(ticket["sz"]) and state in
                ("live", "partially_filled", "filled", "canceled", "mmp_canceled"))
        require(state != "filled" or total == Decimal(ticket["sz"]))
        # Query even for a zero-fill cancellation. A contradictory fill must never be dropped.
        fills = self._request("GET", FILLS, {"instType": "SWAP", "instId": ticket["instId"],
                                              "ordId": oid, "limit": "100"})
        seen = set()
        parsed = []
        for fill in fills:
            tid = fill.get("tradeId")
            require(tid and tid not in seen and fill.get("feeCcy") == "USDT" and
                    all(fill.get(k) == row[k] for k in ("instId", "ordId", "clOrdId", "side")))
            seen.add(tid)
            parsed.append(dict(trade_id=tid, fill_sz=number(fill, "fillSz", positive=True),
                               fill_px=number(fill, "fillPx", positive=True),
                               fee=number(fill, "fee"), fee_ccy="USDT"))
        require(sum((f["fill_sz"] for f in parsed), Decimal(0)) == total, "成交尚未齊全，結果未知")
        self._fills[(ticket["instId"], oid)] = parsed
        if ticket["pending"] and state in ("filled", "canceled", "mmp_canceled"):
            ticket["pending"] = False
            atomic_json(self.ticket, ticket)
        return dict(ord_id=oid, cl_ord_id=row["clOrdId"], state=state, sz=Decimal(row["sz"]),
                    acc_fill_sz=total, u_time=int(row["uTime"]), tag=TAG)

    def order_by_client_id(self, inst_id, cl_ord_id):
        ticket = self._ticket()
        require(ticket and ticket["instId"] == inst_id and ticket["clOrdId"] == cl_ord_id)
        try:
            return self._lookup(ticket)
        except OkxApiError:
            # Includes 51603, even after a deadline. No proof of rejection.
            raise DemoError("查單結果未知，未重送") from None

    def order_fills(self, inst_id, ord_id):
        return self._fills[(inst_id, ord_id)]

    def _owned(self, inst, pos):
        ticket = self._ticket()
        require(ticket and ticket["instId"] == inst, "找不到本次開倉證據，請在 OKX 核對")
        require(not ticket.get("rejected"))
        opening = ticket["opening"] if ticket["reduceOnly"] else ticket
        order = self._lookup(opening)
        remaining = order["acc_fill_sz"]
        known = {order["ord_id"]: opening["clOrdId"]}
        if ticket["reduceOnly"]:
            close = self._lookup(ticket)
            # Only whole-position reductions are allowed. Verify the remainder of the last one.
            remaining = close["sz"] - close["acc_fill_sz"]
            known.update(ticket["known"])
            known[close["ord_id"]] = close["cl_ord_id"]
        require(not ticket["pending"] and pos != 0 and abs(pos) == remaining <= order["acc_fill_sz"]
                and (pos > 0) == (opening["side"] == "buy"), "部位與本次開倉不符")
        # Require the opening to still be visible, with no subsequent foreign fills.
        recent = self._request("GET", FILLS, {"instType": "SWAP", "instId": inst, "limit": "100"})
        expected = {f["trade_id"] for f in self.order_fills(inst, order["ord_id"])}
        times = [int(f["fillTime"]) for f in recent if f.get("ordId") == order["ord_id"]]
        require(times and {f["tradeId"] for f in recent if f.get("ordId") == order["ord_id"]} == expected)
        require(all(f.get("instId") == inst and f.get("ordId") in known and
                    f.get("clOrdId") == known[f["ordId"]] for f in recent if int(f["fillTime"]) >= min(times)),
                "開倉後有其他成交，拒絕接管")
        return opening, known

    def submit_supervisor_payload(self, payload, exp_time_ms=None):
        inst = _inst(payload["instId"])
        reduce = payload["reduceOnly"]
        require(self.guard is not None and type(reduce) is bool)
        previous = self._ticket()
        if previous:
            require(previous["clOrdId"] != payload["clOrdId"], "不重送相同委託")
            if previous["pending"]:
                self._lookup(previous)
                require(not previous["pending"], "前單結果未知")
        positions = self.positions()
        require(not self.pending_orders(), "帳戶有未完成委託，不自動撤單")
        if reduce:
            row = one(positions)
            require(row["inst_id"] == inst and row["mgn_mode"] == "cross" and row["pos_side"] == "net")
            opening, known = self._owned(inst, row["pos"])
            require((row["pos"] > 0) == (payload["side"] == "sell") and
                    abs(row["pos"]) == number(payload, "sz", positive=True))
        else:
            require(not positions and not self.pending_algos(), "請使用空倉、無掛單的專用模擬帳戶")
        ticket = {k: payload[k] for k in ("instId", "side", "sz", "clOrdId", "reduceOnly")}
        ticket.update(uid=self.guard.uid_sha256, ordId=None, pending=True)
        if reduce:
            ticket.update(opening=opening, known=known)
        with self.switch.lock.hold("demo-order", timeout=15):
            if not reduce:
                if self.stopped():
                    raise BeforeSubmission("已停止，禁止新倉")
                kill_switch.require_clear(self.kill_path)
            atomic_json(self.ticket, ticket)
            self._posting = True
            try:
                oid = super().submit_supervisor_payload(payload, exp_time_ms)
            except OkxApiError as exc:
                from catos.okx_demo_exchange import _REQUEST_REJECTED
                if getattr(exc, "matched_rejection", False) and exc.code in _REQUEST_REJECTED:
                    # A rejected reduction does not supersede the opening evidence.
                    if previous:
                        atomic_json(self.ticket, previous)
                    else:
                        atomic_json(self.ticket, dict(ticket, pending=False, rejected=True))
                    raise
                # The legacy adapter maps some error codes to REJECTED. Only lookup can settle this ticket.
                raise DemoError("回報未確認，僅查原單") from None
            finally:
                self._posting = False
            require(oid.isdecimal())
            ticket["ordId"] = oid
            atomic_json(self.ticket, ticket)
            return oid

    def _market(self, inst, side, size, reduce):
        cid = uuid.uuid4().hex
        try:
            self.submit_supervisor_payload(dict(instId=inst, side=side, sz=format(size, "f"),
                                                tdMode="cross", posSide="net", ordType="market",
                                                reduceOnly=reduce, clOrdId=cid, tag=TAG))
        except DemoError:
            ticket = self._ticket()
            if not ticket or ticket["clOrdId"] != cid or ticket.get("rejected"):
                raise
        for _ in range(4):
            try:
                report = self.order_by_client_id(inst, cid)
                if report["state"] == "filled":
                    return report["ord_id"]
            except DemoError:
                pass
            self._sleep(0.35)
        raise DemoError("委託結果未知，未重送。請在 OKX 核對")

    @contextmanager
    def exclusive(self):
        self.account_config()
        guard = self.guard
        guard.acquire()
        try:
            yield guard.load()
        finally:
            guard.release()

    def snapshot(self, *, check=False):
        balance = self.usdt_balance()
        require(balance["usdt_eq"] is not None, "USDT 權益未知")
        rows = self.positions()
        positions = []
        for row in rows:
            require(row["inst_id"] and row["pos_side"] and row["mgn_mode"])
            positions.append(dict(inst=row["inst_id"], side=row["pos_side"], mode=row["mgn_mode"],
                                  size=str(row["pos"]), avg=None if row["avg_px"] is None else str(row["avg_px"])))
        result = dict(equity=str(balance["usdt_eq"]), positions=positions, fills=None, pending=None)
        if not check:
            orders = self.pending_orders()
            algos = self.pending_algos()
            result["pending"] = [dict(inst=r["inst_id"], id=r.get("ord_id") or r.get("algo_id"),
                                      side=r["side"], state=r["state"]) for r in orders + algos]
            fills = self._request("GET", FILLS, {"instType": "SWAP", "limit": "100"})
            result["fills"] = []
            for f in fills:
                require(all(f.get(k) for k in ("instId", "ordId", "tradeId", "side", "fillTime")))
                result["fills"].append(dict(inst=f["instId"], id=f["ordId"], trade=f["tradeId"],
                                            side=f["side"], time=int(f["fillTime"]),
                                            price=str(number(f, "fillPx", positive=True)),
                                            size=str(number(f, "fillSz", positive=True)),
                                            fee=None if not f.get("fee") or not f.get("feeCcy")
                                            else f'{number(f, "fee")} {f["feeCcy"]}'))
        result["updated"] = datetime.now(UTC).isoformat()
        return result

    def observe_trial_risk(self, state, eq):
        now = self._clock_ms()
        day = risk.taipei_day(now)
        if state["day"] != day:
            require(eq > 0)
            digest = hashlib.sha256(f"{DEFAULT_INST}:{now}:{eq}".encode()).hexdigest()
            state.update(day=day, basis=dict(observed_at_ms=now, equity=str(eq), digest=digest))
            self.guard.save(state)
        basis = Decimal(state["basis"]["equity"])
        limits = risk.Limits()
        if eq <= basis * (1 - limits.soft_loss):
            state.update(soft_latched=True, soft_reason="demo_trial_soft_loss")
            self.guard.save(state)
            if eq <= basis * (1 - limits.hard_loss):
                kill_switch.engage(reason="模擬試單觸發 Hard 日損", actor="demo-bot", path=self.kill_path)
            raise DemoError("已達日損限制，禁止開倉")

    def _owned_stop(self, inst):
        pending = self.pending_algos()
        if not pending:
            return None
        algo = one(pending)
        evidence = self.ticket.with_suffix(".algo")
        require(evidence.exists(), "有未識別條件單，請在 OKX 核對")
        saved = json.loads(evidence.read_text("utf8"))
        ticket = self._ticket()
        require(ticket and saved["opening"] == ticket.get("opening", ticket)["ordId"]
                and saved["inst"] == inst == algo["inst_id"] and algo["tag"] == TAG
                and algo["ord_type"] == "conditional" and algo["algo_id"] == saved["aid"]
                and algo["algo_cl_ord_id"] == saved["cid"], "條件單歸屬不明，不撤單")
        return saved

    def manual(self, trial):
        with self.exclusive() as state:
            ids = []
            if trial:
                require(not state["soft_latched"] and not self.stopped(), "目前禁止開倉")
                require(not self.pending_algos(), "有條件單，禁止試單")
                spec = self.instrument()
                size = spec["min_sz"]
                require(spec["state"] == "live" and all(spec[k] and spec[k] > 0 for k in
                        ("ct_val", "min_sz", "lot_sz", "tick_sz")) and size % spec["lot_sz"] == 0)
                balance = self.usdt_balance()
                eq = balance["usdt_eq"]
                limits = risk.Limits()
                require(eq and eq > 0 and balance["usdt_avail"] and balance["usdt_avail"] > 0 and
                        size * spec["ct_val"] * self.mark_price() <= eq * limits.leverage * limits.symbol_share)
                require(not self.positions() and not self.pending_orders(), "試單需要空倉且無掛單")
                kill_switch.require_clear(self.kill_path)
                self.observe_trial_risk(state, eq)
                ids.append(self._market(DEFAULT_INST, "buy", size, False))
            row = one(self.positions())
            inst, pos = row["inst_id"], row["pos"]
            stop = self._owned_stop(inst)
            ids.append(self._market(inst, "sell" if pos > 0 else "buy", abs(pos), True))
            require(not self.positions(), "未確認空倉，保留停損")
            if stop and self._owned_stop(inst) == stop:
                current = self.protection_order(inst, stop["cid"])
                require(current and current["algo_id"] == stop["aid"] and current["state"] == "live")
                self.cancel_protection(inst, stop["aid"])
            require(not self.positions() and not self.pending_orders() and not self.pending_algos(),
                    "尚未確認空倉，請在 OKX 核對")
            if trial:
                after = self.usdt_balance()["usdt_eq"]
                require(after is not None)
                self.observe_trial_risk(state, after)
            return ids


def connect_trial():
    return TrialClient(load_credentials(), root=accounts_directory()), "專用模擬帳戶"
