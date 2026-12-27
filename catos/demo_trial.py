"""Single writer for the dedicated, net-mode OKX simulated account."""
import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import ROUND_CEILING, ROUND_DOWN
from decimal import Decimal as D
from threading import Event, Lock
from time import monotonic, monotonic_ns
from uuid import uuid4

from fastapi import HTTPException, Request

from catos.risk import TAIPEI_OFFSET_MS, Limits, taipei_day
from catos_lite.config import DIRECTIONAL_STRATEGY_IDS as IDS
from catos_lite.config import STRATEGY_LABELS, LitePortfolioConfig
from catos_lite.risk import compute_virtual_and_net_targets, evaluate_config_and_stress


class Blocked(Exception):
    """Only fixed, user-facing messages. Never forward HTTP exceptions or credentials."""


def require(ok, message="回報缺漏或矛盾，已停單，請到 OKX 模擬盤核對"):
    if not ok:
        raise Blocked(message)


def safe_error(exc):
    from catos.okx_demo import DemoError, OkxApiError
    if isinstance(exc, Blocked):
        return str(exc)
    if isinstance(exc, OkxApiError):
        messages = {
            "50102": "請求時間過期，請同步 Windows 日期和時間後重新核對",
            "50101": "金鑰環境不符，請使用模擬交易 API",
            "50120": "權限不足，請檢查模擬 API 讀取與交易權限",
            "50110": "請檢查模擬 API 允許的 IP",
            "50011": "請求過於頻繁，請稍後重新核對",
            "51121": "委託張數不符合合約步長，請核對最新張數規格",
            "51020": "張數低於合約最低委託量，請核對最小張數",
            "51010": "目前帳戶模式不支援此委託，請核對模擬帳戶設定",
            "51008": "可用保證金不足，請核對帳戶和持倉",
            "50036": "請求超過有效時間，請重新核對",
            "51603": "暫時查不到原單，結果未知，請稍後重新核對",
        }
        if exc.code.isascii() and exc.code.isdecimal() and len(exc.code) == 5:
            return f'OKX {exc.code} · ' + messages.get(exc.code, "請檢查模擬 API 資料、權限及帳戶狀態")
    if isinstance(exc, (DemoError, OSError)):
        return "無法確認 OKX 回應，請檢查網路、電腦時間及模擬 API 資料，再重新核對"
    return "查詢或送單結果未知，請重新核對，未重送"


def lots(legs, spec):
    """All legs in base coins. Round once after internal crossing."""
    value, step, minimum = map(D, spec)
    require(min(value, step, minimum) > 0)
    raw = sum(map(D, legs), D(0)) / value
    rounded = (raw / step).to_integral_value(rounding=ROUND_DOWN) * step
    return raw, rounded if abs(rounded) >= minimum else D(0)


def difference(target, actual, minimum, reduce_only=False):
    """One leg per observation. No reversal through zero, including during a soft lock."""
    delta = target - actual
    closing = actual * delta < 0
    if closing and abs(delta) > abs(actual):
        delta = -actual
    if (reduce_only and not closing) or (abs(delta) < minimum and delta != -actual):
        return D(0)
    return delta


def targets(book):
    return {sym: lots([book["legs"][sid].get(sym, "0") for sid in IDS], spec)
            for sym, spec in book["specs"].items()}


def initial(uid):
    return dict(uid=uid, status="stopped", version=uuid4().hex, pending=None, fills={}, orders=[],
                legs={sid: {} for sid in IDS}, cash={sid: "0" for sid in IDS}, specs={}, tranches=[],
                disabled=[], day=None, soft=False, hard=False, basis=None, closing=False, last=None, foreign=False, balance_time=0, price_gap=False)


def own_positions(b):
    net = {}
    for f in b["fills"].values():
        sym = f["instId"]
        net[sym] = net.get(sym, D(0)) + D(f["fillSz"]) * (1 if f["side"] == "buy" else -1)
    return {s: q for s, q in net.items() if q}


def mark_legs(b, legs, prices):
    # Self-financing virtual legs at the common decision mark, before costs.
    for sid in IDS:
        old, new = b["legs"][sid], legs[sid]
        for sym in old.keys() | new.keys():
            delta = D(new.get(sym, 0)) - D(old.get(sym, 0))
            b["cash"][sid] = str(D(b["cash"][sid]) - delta * prices[sym])
        b["legs"][sid] = {sym: str(q) for sym, q in new.items()}


def rebalance(b, market, specs, prices, eq, day):
    cfg = LitePortfolioConfig()
    require(not b["specs"] or specs == b["specs"], "合約規格變更，請核對")
    tranches = [{s: D(v) for s, v in tr.items()} for tr in b["tranches"]]
    virtual, _, _, new, _ = compute_virtual_and_net_targets(
        cfg, market, total_equity_usdt=eq, prev_xsmom_tranches=tranches)
    # Stopping a strategy never redistributes its budget to the other strategies.
    legs = {sid: {} if sid in b["disabled"] else {s: v / prices[s] for s, v in virtual[sid].items()}
            for sid in IDS}
    mark_legs(b, legs, prices)
    b.update(specs=specs, day=day, tranches=[{s: str(v) for s, v in tr.items()} for tr in new])


def allowed(b, actual, sym, delta, prices, eq, ratio):
    cfg = LitePortfolioConfig()
    if b["soft"] or eq < 100 or (actual and (ratio is None or ratio < cfg.min_stress_mgn_ratio)):
        return False
    projected = dict(actual)
    projected[sym] = projected.get(sym, D(0)) + delta
    notionals = {s: q * D(b["specs"][s][0]) * prices[s] for s, q in projected.items()}
    return (sum(map(abs, notionals.values())) <= eq * Limits().leverage
            and abs(notionals[sym]) <= eq * cfg.single_coin_dir_cap_pct / 100
            and sum(-n for n in notionals.values() if n < 0) <= eq * cfg.max_total_short_pct / 100
            and evaluate_config_and_stress(cfg, {}, total_equity_usdt=eq,
                                           forced_virtual_targets={IDS[0]: notionals}).approved)


class Supervisor:
    """Serialize submissions. Only exits can proceed around unresolved orders on other contracts."""
    def __init__(self, engine):
        self.engine = engine
        self.gate, self.halt = Lock(), Event()
        self.client = self.actual = self.equity = self.updated = None
        self.exits = []
        self.preview = None
        self.prices = {}
        self.error = ""
        self.failed = False
        self.checked = 0
        with engine._connect() as conn:
            self.b = engine._kv_get(conn, "demo")
        require(self.b and self.b["status"] in ("new", "running", "stopped"))
        if self.b["status"] != "new":
            self.stop()

    def save(self):
        require(not self.failed, "寫入失敗，停止狀態未知")
        try:
            with self.engine._connect() as conn:
                self.engine._kv_set(conn, "demo", self.b)
        except Exception:
            self.failed = True
            self.halt.set()
            raise Blocked("寫入失敗，停止狀態未知，請到 OKX 核對") from None

    def stop(self):
        self.b.update(status="stopped", version=uuid4().hex)
        self.save()

    def check_uid(self):
        require(self.client.identity() == self.b["uid"], "帳戶 UID 已變更，禁止交易")

    def unverified_refusals(self):
        settled = {o["payload"]["clOrdId"] for o in self.b["orders"]}
        return {r["payload"]["clOrdId"]: r for r in self.b.get("rejections", [])
                if r["payload"]["clOrdId"] not in settled}

    def recover_refusal(self, original, oid=None):
        p = original["payload"]
        t = dict(payload=p, id=oid, mark=original.get("mark"), time=0, cum="0", seen={}, refused=True)
        if original.get("spec"):
            # A new trial preview may already have loaded a different contract face value.
            self.b["specs"][p["instId"]] = original["spec"]
        self.b.setdefault("unresolved", []).append(t)
        return t

    def settle_orders(self, closing, cancel, tickets):
        b = self.b
        require(len({t["payload"]["clOrdId"] for t in tickets}) == len(tickets))
        for t in tickets:
            sym = t["payload"]["instId"]
            try:
                fills = self.client.lookup(t, self.save, cancel)
            except Exception as exc:
                message = "原單待核對，" + safe_error(exc)
                if not closing or self.failed:
                    raise Blocked(f"{sym} {message}") from None
                self.issues[sym] = message
                continue
            finally:
                if t.get("refused") and t["id"]:
                    b["conflict"] = sym + " 拒單後仍出現委託或成交，已鎖住新增委託，請核對後全平"
                    self.save()
            require(not (fills.keys() & b["fills"].keys()) and all(o["id"] != t["id"] for o in b["orders"]))
            b.setdefault("prior", {})[sym] = str(own_positions(b).get(sym, 0))
            b["fills"].update(fills)
            b["orders"].append({k: t[k] for k in ("payload", "id", "time", "cum", "mark")})
            b.update(pending=None, unresolved=[item for item in b.get("unresolved", []) if item is not t])
            if b.get("testing"):
                leg = "平倉" if t["payload"]["reduceOnly"] else "開倉"
                b["probe"].append(f"{leg}已成交 {t['cum']} 張" if fills else f"{leg}零成交")
            if not fills and closing and t["payload"]["reduceOnly"]:
                self.issues[sym] = b.setdefault("exit_failures", {})[sym] = "平倉單零成交"
            self.save()
            require(fills or closing, "委託零成交，已停止，請核對後再決定是否啟動")

    def distrust(self, sym, reason):
        self.b["foreign"] = True
        self.b["foreign_symbols"][sym or "?"] = reason
        self.save()
        require(sym and self.b["closing"], f"{sym or '未知合約'} {reason}，請至 OKX 核對")

    def read_positions(self):
        retained = {}
        positions = self.client.positions_net(retained)
        self.retained = retained
        for sym, (qty, reason) in retained.items():
            if self.b["foreign_symbols"].get(sym) != reason:
                self.distrust(sym, reason)
            self.exit_issue(sym, reason, qty)
        return positions

    def reconcile(self, now):
        from catos.demo_sync import DAY, parse_fills
        c, b = self.client, self.b
        self.check_uid()
        closing = b["closing"]
        foreign = b.setdefault("foreign_symbols", {})
        require(not b["foreign"] or (closing and foreign and "?" not in foreign),
                "曾發現陌生交易，已鎖住此帳戶，請至 OKX 核對")
        outstanding = b["pending"] or b.get("unresolved")
        require(not (b["orders"] or outstanding or b["fills"]) or b["basis"], "風控基準遺失，請至 OKX 核對")
        start = now - 3 * DAY + 60_000
        require(not b["last"] or not (own_positions(b) or outstanding) or start <= b["last"] <= now,
                "離線超出成交核對窗口，請到 OKX 核對")
        self.issues = dict(b.get("exit_failures", {})) if closing else {}
        cancel = (lambda: not self.halt.is_set()) if closing and b["status"] == "running" else None
        tickets = list(b.get("unresolved", []))
        if b["pending"]:
            tickets.append(b["pending"])
        if closing:
            b.update(unresolved=tickets, pending=None)
        self.settle_orders(closing, cancel, tickets)
        # A refusal is evidence, not permission to forget the original client ID.
        waiting = {t["payload"]["clOrdId"]: t for t in b.get("unresolved", [])}
        refused = self.unverified_refusals()
        recovered = []

        def ticket_for(row):
            cid = row.get("clOrdId")
            t = waiting.get(cid)
            if not t and cid in refused:
                original = refused[cid]
                p = original["payload"]
                if (row.get("instId") != p["instId"] or row.get("side") != p["side"]
                        or row.get("tag", p["tag"]) != p["tag"] or not str(row.get("ordId", "")).isdigit()):
                    return None
                t = waiting[cid] = self.recover_refusal(original, row["ordId"])
                recovered.append(t)
                self.save()
            if t and row.get("instId") == t["payload"]["instId"] and (not t["id"] or row.get("ordId") == t["id"]):
                return t
            return None

        for row in c.open_orders():
            if not ticket_for(row):
                self.distrust(row.get("instId"), "陌生未結委託")
        rows = []
        for row in c.fill_rows(begin=str(start)):
            sym = row.get("instId")
            t = ticket_for(row)
            if t:
                # Preserve account-stream evidence until terminal order lookup corroborates it.
                try:
                    seen = parse_fills([row])
                    require(row["side"] == t["payload"]["side"] and
                            all(k not in t["seen"] or t["seen"][k] == f for k, f in seen.items()))
                except (Blocked, KeyError, TypeError, ValueError):
                    self.distrust(sym, "原單成交證據矛盾")
                    continue
                t["seen"].update(seen)
                if t in recovered:
                    rows.append(row)
                continue
            key = str(sym) + "/" + str(row.get("tradeId"))
            known = b["fills"].get(key)
            if not known or any(row.get(k) != known[k] for k in ("ordId", "clOrdId", "side")):
                self.distrust(sym, "發現陌生成交")
                continue
            rows.append(row)
        if recovered:
            self.save()
            self.settle_orders(closing, None, recovered)
        waiting_symbols = {t["payload"]["instId"] for t in b.get("unresolved", [])}
        recent = parse_fills(rows)
        for k, f in b["fills"].items():
            if "ts" not in f:
                require(k in recent and all(recent[k].get(field) == v for field, v in f.items()),
                        "舊成交缺少入帳時間，無法核對，請至 OKX 檢查")
                f.update(recent[k])
            if int(f["ts"]) >= start and recent.get(k) != f:
                self.issues[f["instId"]] = "成交明細缺漏或矛盾"
        actual, own = self.read_positions(), own_positions(b)
        for sym in actual.keys() | own.keys():
            after, qty = own.get(sym, D(0)), actual.get(sym, D(0))
            if sym in self.retained or sym in waiting_symbols or qty == after:
                continue
            if sym not in actual:
                self.issues[sym] = self.missing_position(after)
                continue
            before = D(b.get("prior", {}).get(sym, after))
            reason = f"部位與自家成交不符，OKX 回報 {qty} 張"
            if min(before, after) <= qty <= max(before, after):
                # An exact pre-close snapshot after a verified exit may be stale account-wide.
                require(closing and not (after == 0 and qty == before), f"{sym} {reason}，請等回報更新，按「重新核對」後再確認全平")
                self.issues[sym] = reason + "，等候更新"
            else:
                self.distrust(sym, reason)
        self.issues.update(foreign)
        if not self.issues:
            b["prior"] = {}
            b["last"] = now
        self.actual = actual
        if b.get("conflict") and not closing:
            raise Blocked(b["conflict"])
        if closing:
            self.exit_snapshot()
        if self.issues and not cancel:
            raise Blocked(self.exit_error())

    @staticmethod
    def missing_position(expected):
        stamp = datetime.now(UTC).isoformat(timespec="seconds")
        return f"{stamp} OKX 未回報部位，自家成交為 {expected} 張，請重新核對"

    def exit_snapshot(self):
        b, actual = self.b, self.actual
        symbols = set(b.get("exit_symbols", [])) | actual.keys() | self.issues.keys()
        b["exit_symbols"] = sorted(symbols)
        own = own_positions(b)
        self.exits = [dict(sym=s, qty=self.retained[s][0] if s in self.retained else
                           str(actual.get(s, "未知" if s in own else 0)),
                           reason=self.issues.get(s, "待平倉" if s in actual else "已核實空倉"))
                      for s in b["exit_symbols"]]

    def exit_error(self):
        return "、".join(f"{s} {reason}" for s, reason in self.issues.items()) + "，請至 OKX 核對"

    def observe(self, now, active):
        a, b = self.client.account_snapshot(), self.b
        eq = a["usdt_eq"]
        self.equity = str(eq)
        require(a["u_time"] >= max(b["balance_time"], max((int(f["fillTime"]) for f in b["fills"].values()), default=0)),
                "餘額回報早於成交或前次核對，已停止")
        require(a["u_time"] > 0, "無法確認餘額更新時間")
        b["balance_time"] = a["u_time"]
        # A stop suspends submissions, not loss detection. A pristine check has no risk period.
        if active or b["basis"]:
            basis = b["basis"]
            if not basis or taipei_day(now) != taipei_day(basis["time"]):
                require(not basis or now > basis["time"])
                require(eq > 0)
                basis = b["basis"] = dict(time=now, equity=str(eq))
            limits = Limits()
            if eq <= D(basis["equity"]) * (1 - limits.soft_loss):
                b["soft"] = True
            if eq <= D(basis["equity"]) * (1 - limits.hard_loss):
                b["hard"] = True
                if active:
                    b["closing"] = True
            self.save()
        return eq, a["mgn_ratio"]

    def cycle(self):
        from catos.demo_sync import DAY
        from catos_lite.strategies import ALL_10_SWAPS
        c, b = self.client, self.b
        active = b["status"] == "running"
        self.exits = []
        now = c.server_time_ms()
        self.actual = self.updated = None
        self.reconcile(now)
        if active and b["closing"]:
            eq, ratio, self.equity = None, None, None
        else:
            eq, ratio = self.observe(now, active)
        day = now // DAY
        refresh = active and not b["closing"] and day != b["day"]
        if refresh:
            require(b["day"] is None or day > b["day"])
            market, specs = c.market(day)
        symbols = ALL_10_SWAPS if refresh else b["specs"]
        try:
            prices = c.quotes(symbols, c.server_time_ms()) if symbols else {}
        except Exception:
            if not (active and b["closing"]):
                raise
            prices = {}
            b["price_gap"] = True
        self.prices = prices
        if refresh:
            # Slow history fetch must not authorize a trade on the earlier account snapshot.
            now = c.server_time_ms()
            if day != now // DAY:
                self.actual = None
                return
            self.reconcile(now)
            eq, ratio = self.observe(now, active)
            if not b["closing"]:
                rebalance(b, market, specs, prices, eq, day)
        elif active and not b["closing"] and b["disabled"]:
            legs = {sid: {} if sid in b["disabled"] else leg for sid, leg in b["legs"].items()}
            if legs != b["legs"]:
                mark_legs(b, legs, prices)
        self.updated = datetime.now(UTC).isoformat()
        self.error = "新增部位至少需要 100 USDT 權益" if eq is not None and eq < 100 else ""
        if not active:
            self.save()
            return
        if b["closing"]:
            if not self.exits:
                self.exit_snapshot()  # A hard loss can initiate closing after reconciliation.
            if prices:
                mark_legs(b, {sid: {} for sid in IDS}, prices)
            else:
                b["legs"] = {sid: {} for sid in IDS}
        self.save()
        self.trade(eq, ratio)

    def minimum_trial(self, send):
        from catos.demo_sync import DAY
        b, c = self.b, self.client
        sym = "BTC-USDT-SWAP"
        require(b["status"] == "stopped" and not b["closing"] and not b["pending"]
                and not any(b["legs"].values()), "請先停止並全平，再試最小一筆")
        approved, self.preview = self.preview, None
        require(not send or approved, "請先預覽最小一筆")
        self.actual = self.updated = None
        spec = c.spec(sym)
        value, step, minimum = map(D, spec)
        qty = (minimum / step).to_integral_value(rounding=ROUND_CEILING) * step
        self.reconcile(c.server_time_ms())
        require(not self.actual, "請先確認帳戶空倉")
        prices = c.quotes([sym], c.server_time_ms())
        now = c.server_time_ms()
        eq, ratio = self.observe(now, send)
        require(not b["hard"] and not b["soft"] and eq >= 100, "需無日損鎖且權益至少 100 USDT")
        require(allowed(dict(b, specs={sym: spec}), {}, sym, qty, prices, eq, ratio),
                "最小一筆超過目前帳戶的風控上限")
        estimate = qty * value * prices[sym]
        b["version"] = uuid4().hex
        if not send:
            self.preview = (spec, estimate, now, dict(sym=sym, qty=str(qty), usdt=f"{estimate:.2f}"))
            self.save()
            return
        require(spec == approved[0] and 0 <= now - approved[2] <= 60_000 and
                abs(estimate - approved[1]) <= approved[1] / 100, "規格、時間或價格已變更，請重新預覽")
        self.prices = prices
        self.error = ""
        # Persist exit-only mode before submitting. Neither recovery nor a tick may open a second leg.
        b.update(status="running", closing=True, testing=True, probe=[f"{sym} 買入 {qty} 張"],
                 prior_specs=b["specs"], specs={sym: spec})
        self.save()
        try:
            self.trade(eq, ratio, trial=(sym, qty, now // DAY))
        except Exception as exc:
            self.error = safe_error(exc)
            self.stop()

    def exit_issue(self, sym, reason, qty=None):
        self.issues[sym] = reason
        for row in self.exits:
            if row["sym"] == sym:
                row["reason"] = reason
                if qty is not None:
                    row["qty"] = str(qty)

    def trade(self, eq, ratio, trial=None):
        from catos.demo_sync import DAY
        from catos.okx_demo import TAG, NotSubmitted, OkxApiError
        c, b = self.client, self.b
        closing = b["closing"] and not trial
        require(b["status"] == "running" and not b["pending"])
        require(closing or (not b.get("conflict") and not b.get("unresolved") and self.actual == own_positions(b)))
        if closing:
            plans = [(False, sym, -qty) for sym, qty in self.actual.items() if sym not in self.issues]
        elif trial:
            plans = [(True, trial[0], trial[1])]
        else:
            plans = []
            for sym, (_, target) in targets(b).items():
                actual = self.actual.get(sym, D(0))
                delta = difference(target, actual, D(b["specs"][sym][2]), b["soft"])
                if delta:
                    plans.append((actual * delta >= 0, sym, delta))
        for opening, sym, delta in sorted(plans):
            if opening and not allowed(b, self.actual, sym, delta, self.prices, eq, ratio):
                self.error = self.error or "已擋下超過曝險、保證金或壓力測試上限的增倉"
                continue
            if opening:
                # Empty account snapshots cannot disprove acceptance. Persist the original
                # client IDs before GET so a crash or 51603 cannot authorize a retry.
                originals = [self.recover_refusal(r) for r in self.unverified_refusals().values()
                             if r["payload"]["instId"] == sym]
                if originals:
                    self.actual = self.updated = None
                    self.save()
                    self.settle_orders(False, None, originals)
                    raise Blocked(b["conflict"])
            if closing:
                try:
                    face, step, minimum = map(D, c.spec(sym))
                    require(sym in b["specs"] and face == D(b["specs"][sym][0]), "合約面額變更或缺少原規格，請核對")
                    delta = -(self.actual[sym] // step) * step
                    require(abs(delta) >= minimum, f"剩 {self.actual[sym]} 張，步長 {step}、最低 {minimum} 張，無法安全平倉")
                except Exception as exc:
                    reason = safe_error(exc)
                    b.setdefault("exit_failures", {})[sym] = reason
                    self.exit_issue(sym, reason)
                    continue
                position = self.read_positions().get(sym)
                if sym in self.issues:
                    continue
                if position is None:
                    self.exit_issue(sym, self.missing_position(self.actual[sym]), "未知")
                    continue
                if position != self.actual[sym] or position != own_positions(b)[sym]:
                    reason = f"送單前部位變更，OKX 回報 {position} 張"
                    self.distrust(sym, reason)
                    self.exit_issue(sym, reason, position)
                    continue
                for row in self.exits:
                    if row["sym"] == sym:
                        row["reason"] = "平倉單待核對"
            self.check_uid()
            # Cap the order at both UTC signal expiry and the Taipei risk-period boundary.
            # Measure elapsed time from BEFORE the server clock query, including throttle waits.
            deadline = None
            if trial or not b["closing"]:
                signal_day = trial[2] if trial else b["day"]
                started = monotonic_ns()
                now = c.server_time_ms()
                risk_end = (taipei_day(b["basis"]["time"]) + 1) * DAY - TAIPEI_OFFSET_MS
                deadline = min((signal_day + 1) * DAY, risk_end) - 1
                if now // DAY != signal_day or taipei_day(now) != taipei_day(b["basis"]["time"]):
                    return

            def still_valid():
                return not self.halt.is_set() and (deadline is None or
                    now + (monotonic_ns() - started) // 1_000_000 <= deadline)

            p = dict(instId=sym, side="buy" if delta > 0 else "sell", sz=format(abs(delta), "f"),
                     ordType="market", tdMode="cross", posSide="net", reduceOnly=not opening,
                     tag=TAG, clOrdId=uuid4().hex)
            if self.halt.is_set():
                return
            t = b["pending"] = dict(payload=p, id=None, cum="0", time=0, seen={}, mark=str(self.prices[sym]) if sym in self.prices else None)
            self.save()
            self.actual = self.updated = None
            try:
                c.post(t, before_send=still_valid, deadline=deadline)
                if b.get("testing"):
                    b["probe"].append("開倉已送出" if opening else "平倉已送出，只減倉")
            except NotSubmitted:
                b["pending"] = None
                self.save()
                return
            except Exception as exc:
                if isinstance(exc, OkxApiError) and exc.rejected:
                    if b.get("testing"):
                        b["probe"].append("委託遭拒 " + exc.code)
                    b.setdefault("rejections", []).append(dict(payload=p, code=exc.code, mark=t["mark"],
                                                               spec=b["specs"][sym]))
                    b["pending"] = None
                    if closing:
                        reason = "平倉遭拒，" + safe_error(exc)
                        b.setdefault("exit_failures", {})[sym] = reason
                        self.exit_issue(sym, reason)
                        self.error = self.exit_error()
                        self.save()
                        return
                    self.save()
                    raise Blocked("委託未受理，已停單。" + safe_error(exc)) from None
                if not closing:
                    raise Blocked(f"{sym} 送單結果未知，保留原單待查。{safe_error(exc)}") from None
                # POST may have reached OKX. Keep the ticket and resolve it on the next tick.
                self.exit_issue(sym, "平倉結果未知，" + safe_error(exc))
                self.error = self.exit_error()
            self.save()
            return
        if closing:
            require(not self.issues, self.exit_error())
            require(not self.actual and not b.get("unresolved"), "仍有無法平掉的部位，請至 OKX 核對")
            if b.get("testing"):
                b["probe"].append("對帳完成，未結委託與部位均為零")
                b.update(testing=False, specs=b["prior_specs"])
            b.update(closing=False, day=None, exit_symbols=[], exit_failures={})
            self.stop()

    def run_once(self):
        try:
            self.cycle()
        except Exception as exc:
            self.actual = self.updated = None
            self.error = safe_error(exc)
            self.stop()
        finally:
            self.checked = monotonic()

    def command(self, action, body, client=None):
        b = self.b
        if action == "stop":
            self.preview = None
            require(b["status"] != "new")
            self.stop()
            # Only the stop command can acknowledge its interrupt, after durable stop.
            self.halt.clear()
            return
        if action == "connect":
            self.preview = None
            require(b["status"] != "running", "請先停止")
            self.exits = []
            self.client = self.actual = self.equity = self.updated = None
            try:
                uid = client.identity()
            except Exception as exc:
                raise Blocked(safe_error(exc)) from None
            if b["status"] == "new":
                self.b = initial(uid)
            else:
                require(uid == b["uid"], "此安裝已綁定其他 UID")
            self.client = client
            self.run_once()
            if b["status"] == "new" and self.actual is None:
                self.client = None
                self.b = b
                self.save()
                raise Blocked(self.error)
            if self.actual is not None:
                self.stop()
            return
        require(self.client is not None, "請先連線檢查")
        if action == "refresh":
            require(b["status"] == "stopped")
            self.run_once()
            return
        if b.get("conflict") and action != "flatten":
            raise Blocked(b["conflict"])
        require(body.get("version") == b["version"] and body.get("uid") == b["uid"],
                "帳戶或停止狀態已變更，請重新整理")
        if action in ("preview", "probe"):
            require(action == "preview" or body.get("confirm") == "只試最小一筆")
            try:
                self.minimum_trial(action == "probe")
            except Exception as exc:
                self.actual = self.updated = None
                raise Blocked(safe_error(exc)) from None
            return
        self.preview = None
        if action == "disable":
            sid = body.get("strategy")
            require(b["status"] == "running" and not b["closing"] and sid in IDS and
                    body.get("confirm") == "停用策略" and sid not in b["disabled"])
            b["disabled"].append(sid)
            b["closing"] = len(b["disabled"]) == len(IDS)
        elif action == "start":
            require(b["status"] == "stopped" and not b["hard"] and not b["closing"]
                    and self.actual is not None and body.get("confirm") == "啟動模擬盤")
            if b["disabled"]:
                b.update(disabled=[], day=None)
        elif action == "flatten":
            require(body.get("confirm") == "全平模擬盤")
            if b["status"] == "running" and b["closing"]:
                return
            b.update(closing=True, exit_failures={})
        else:
            raise Blocked("不支援此操作")
        b.update(status="running", version=uuid4().hex)
        self.save()
        self.run_once()

    def view(self):
        b = self.b
        if b["status"] == "new":
            return {"connected": False, "status": "new"}
        pending = bool(b["pending"] or b.get("unresolved"))
        actual = self.actual if not self.failed and not pending else None
        rows, strategies = [], []
        for sid in IDS:
            pnl = None
            if actual is not None and not b["price_gap"]:
                pnl = D(b["cash"][sid]) + sum(D(q) * self.prices[s] for s, q in b["legs"][sid].items())
            strategies.append(dict(id=sid, name=STRATEGY_LABELS[sid], enabled=sid not in b["disabled"],
                                   pnl=None if pnl is None else f"{pnl:.4f}"))
        for sym, (raw, target) in targets(b).items():
            value = D(b["specs"][sym][0])
            legs = [f"{D(b['legs'][sid].get(sym, 0)) / value:.6f}" for sid in IDS]
            qty = None if actual is None else actual.get(sym, D(0))
            rows.append(dict(sym=sym, legs=legs, raw=f"{raw:.6f}", target=str(target),
                             actual=None if qty is None else str(qty), gap=None if qty is None else str(target - qty),
                             rounding=f"{raw - target:.6f}"))
        tickets = {o["id"]: o for o in b["orders"]}
        fills = []
        for f in list(b["fills"].values())[-60:]:
            mark = tickets[f["ordId"]]["mark"]
            slip = (D(f["fillPx"]) - D(mark)) * (1 if f["side"] == "buy" else -1) if mark else "未知"
            fills.append({**f, "slip": str(slip)})
        basis = b["basis"]
        return dict(status=b["status"], uid=b["uid"], version=b["version"], connected=self.client is not None,
                    error=self.error or b.get("conflict", ""), conflict=bool(b.get("conflict")), updated=self.updated, equity=self.equity if actual is not None else None,
                    preview=self.preview[3] if self.preview else None, probe=b.get("probe", []),
                    testing=b.get("testing", False), pending=pending, exits=self.exits, closing=b["closing"], soft=b["soft"], hard=b["hard"],
                    strategies=strategies, rows=rows, fills=fills[::-1], basis=basis, day=b["day"],
                    period=None if not basis or actual is None or self.equity is None else str(D(self.equity) - D(basis["equity"])))


def mount_demo(app, root):
    # No creation of the sync account or loading any credential until explicit connection.
    instance = None
    init_lock = Lock()
    shutdown = Event()
    previous = app.router.lifespan_context

    def current(create=False):
        nonlocal instance
        with init_lock:
            if instance is None and (create or root.exists()):
                from catos.trial import Trial, check_path
                check_path(root)
                instance = Supervisor(Trial(root).engine)
            return instance

    def tick():
        obj = instance
        if obj and obj.client and obj.gate.acquire(blocking=False):
            try:
                if shutdown.is_set() or obj.failed or (obj.b["foreign"] and not obj.b["closing"]):
                    return
                if obj.b["status"] == "running":
                    if not obj.halt.is_set():
                        obj.run_once()
                elif monotonic() - obj.checked >= 15:
                    obj.run_once()  # Stopped sessions refresh evidence only, never trade.
            finally:
                obj.gate.release()

    @asynccontextmanager
    async def lifespan(application):
        async def runner():
            while not shutdown.is_set():
                await asyncio.sleep(2)
                await asyncio.to_thread(tick)
        async with previous(application):
            task = asyncio.create_task(runner())
            try:
                yield
            finally:
                shutdown.set()
                if instance:
                    instance.halt.set()
                await task

    app.router.lifespan_context = lifespan

    def execute(action, body):
        try:
            obj = current(action == "connect")
            if not obj:
                require(action == "view", "請先連線檢查")
                return {"connected": False, "status": "new"}
            if action == "stop":
                obj.halt.set()
            with obj.gate:
                require(not shutdown.is_set() and not obj.failed, "停止狀態未知，請核對帳戶")
                if action != "view":
                    client = None
                    if action == "connect":
                        from catos.demo_sync import SyncClient
                        from catos.okx_demo import Credentials
                        try:
                            client = SyncClient(Credentials(body["key"], body["secret"], body["passphrase"]))
                        except Exception:
                            raise Blocked("請完整輸入模擬 API 三個欄位，不要包含空白") from None
                    obj.command(action, body, client)
                return obj.view()
        except Blocked as exc:
            raise HTTPException(409, str(exc)) from None
        except Exception:
            raise HTTPException(503, "無法確認帳戶或停止狀態，請檢查模擬金鑰、連線及本機資料") from None

    @app.get("/api/demo")
    def demo():
        return execute("view", {})

    @app.post("/api/demo/{action}")
    async def command(request: Request, action: str):
        if request.headers.get("origin") != str(request.base_url).rstrip("/"):
            raise HTTPException(403)
        if request.headers.get("content-type") != "application/json":
            raise HTTPException(415)
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            raise HTTPException(422, "請檢查輸入") from None
        return await asyncio.to_thread(execute, action, body)
