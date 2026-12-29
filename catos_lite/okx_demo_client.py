"""OKX Demo REST v5 broker client, 1Dutc candle backfill, and market signal freshness gate."""

from __future__ import annotations

import hashlib
import itertools
import json
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

from .broker import (
    BBO,
    CATOS_ORDER_TAG,
    AccountSnapshot,
    OrderResult,
    assert_mode_authorized,
)
from .ledger import DAY_MS, MarketSeriesStore
from .okx_demo_types import (
    _CL_ORD_RE, _GET_PATHS, _INST_RE,
    _POST_PATHS, _PUBLIC_PREFIXES, ACCOUNTING_CTX,
    ALGO_ORDER_TYPES, CANDLE_FIRST_PAGE_LIMIT, CANDLE_NEXT_PAGE_LIMIT,
    DEFAULT_POST_ONLY_ROUNDS, DEFAULT_POST_ONLY_WAIT_S, FILLS_CONFIRM_MAX_AGE_S,
    FILLS_CONFIRM_MIN_AGE_S, FILLS_PAGE_LIMIT, HUNDRED,
    MAX_CANDLE_BACKFILL_PAGES, MAX_SIGNAL_LOOKBACK_DAYS, MIN_CONTIGUOUS_SIGNAL_DAYS,
    MIN_INTERVAL_S, ONE, POSITION_ADJUSTMENT_BILL_TYPES,
    SIMULATED_HEADER, SUBMIT_FILLS_CHECKS, SUBMIT_FILLS_WAIT_S,
    ZERO, BillList, D,
    DemoBrokerError, DemoCredentials, DirectHttpsSender,
    HttpSender, InstrumentSpec, OkxDemoApiError,
    _dec, _fmt_dec, demo_fee,
    sum_demo_fills, _iso_stamp, _sign_okx,
    align_price_to_tick, load_demo_credential_sets, quantize_single_order,
)
from .strategies import ALL_10_SWAPS, CARRY_3_COINS, DailyBar
from .tail_guard import parse_closed_4h_bars, parse_funding_rate_info

if TYPE_CHECKING:
    from .okx_demo_store import DemoExecutionStore


class OkxDemoBroker:
    """Live-locked OKX Demo REST v5 broker implementing BrokerAdapter + real bills reconciliation."""

    mode = "demo"

    def __init__(
        self,
        credentials: DemoCredentials,
        *,
        memory_session: bool = False,
        trial_swaps: bool = False,
        td_mode: str = "cross",
        contract_leverage: Decimal = D("3"),  # noqa: B008
        sender: HttpSender | None = None,
        clock_ms: Callable[[], int] | None = None,
        sleep: Callable[[float], None] | None = None,
        monotonic: Callable[[], float] | None = None,
        post_only_wait_s: float = DEFAULT_POST_ONLY_WAIT_S,
        post_only_rounds: int = DEFAULT_POST_ONLY_ROUNDS,
    ):
        assert_mode_authorized(self.mode)
        if td_mode not in ("cross", "isolated"):
            raise DemoBrokerError(f"不支援的保證金模式：{td_mode}")
        self._credentials = credentials
        self._memory_session = memory_session
        self._trial_swaps = trial_swaps
        self.td_mode = td_mode
        self.contract_leverage = contract_leverage
        self._sender = sender if sender is not None else DirectHttpsSender()
        self._clock_ms = clock_ms or (lambda: time.time_ns() // 1_000_000)
        self._sleep = sleep or time.sleep
        self._monotonic = monotonic or time.monotonic
        self._post_only_wait_s = max(0.0, float(post_only_wait_s))
        # Read by reconciler._execute_maker_chase (segmented BBO follow) and its ref_px plumbing.
        self.post_only_rounds = max(1, int(post_only_rounds))
        self.accepts_ref_px = True
        self._gate = threading.Lock()
        self._last_req: float | None = None
        self._specs: dict[str, InstrumentSpec] = {}
        self._leverage_set: set[tuple[str, str, str]] = set()
        self._bound_store: DemoExecutionStore | None = None
        # Called before every GET while set; raises to abandon a long read-only scan (Kill-Switch preemption).
        # Never consulted for POST: an order that is about to be sent is not the place to bail out.
        self.read_preempt: Callable[[], None] | None = None

    def bind_store(self, store: DemoExecutionStore | None) -> None:
        """Bind execution ledger so write-ahead order intents & fills are tracked atomically."""
        self._bound_store = store

    def __repr__(self) -> str:
        return f"OkxDemoBroker(mode=demo, td_mode={self.td_mode})"

    @property
    def post_only_wait_s(self) -> float:
        return self._post_only_wait_s

    def wait_post_only(self) -> None:
        """One resting period for a post-only order that is still the best quote (segmented BBO follow)."""
        if self._post_only_wait_s > 0:
            self._sleep(self._post_only_wait_s)

    def _request(
        self, method: str, path: str, params: dict[str, str] | None = None, payload: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        if self._memory_session and method != "GET":
            if not self._trial_swaps or not payload or payload.get("instId") not in ALL_10_SWAPS:
                raise DemoBrokerError("V2 模擬盤僅可讀取，請回 OKX 操作。")
            if path == "/api/v5/trade/order" and (
                payload.get("tag") != CATOS_ORDER_TAG or payload.get("tdMode") != "cross"
            ):
                raise DemoBrokerError("模擬委託標籤或保證金模式不符。")
        allowed = _GET_PATHS if method == "GET" else _POST_PATHS if method == "POST" else frozenset()
        if path not in allowed:
            raise DemoBrokerError(f"端點不在白名單：{method} {path}")
        if method == "GET" and self.read_preempt is not None:
            self.read_preempt()
        target = path + ("?" + urlencode(params) if params else "")
        body = json.dumps(payload, separators=(",", ":")) if payload is not None else ""
        # HARD INVARIANT: x-simulated-trading: 1 is unconditionally set on every request!
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            SIMULATED_HEADER[0]: SIMULATED_HEADER[1],
        }
        is_private = not path.startswith(_PUBLIC_PREFIXES)
        with self._gate:
            if self._last_req is not None:
                wait = MIN_INTERVAL_S - (self._monotonic() - self._last_req)
                if wait > 0:
                    self._sleep(wait)
            if is_private:
                stamp = _iso_stamp(self._clock_ms())
                headers.update(
                    {
                        "OK-ACCESS-KEY": self._credentials.api_key,
                        "OK-ACCESS-PASSPHRASE": self._credentials.passphrase,
                        "OK-ACCESS-TIMESTAMP": stamp,
                        "OK-ACCESS-SIGN": _sign_okx(self._credentials.secret, stamp, method, target, body),
                    }
                )
            try:
                status, raw = self._sender.send(method, target, headers, body.encode("utf-8"))
            except DemoBrokerError:
                if self._memory_session:
                    raise DemoBrokerError("OKX Demo 傳輸失敗，請核對委託狀態。") from None
                raise
            except Exception as exc:  # noqa: BLE001 - security boundary: strip raw transport message
                raise DemoBrokerError(f"OKX Demo 請求失敗（{type(exc).__name__}）") from None
            finally:
                self._last_req = self._monotonic()

        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception:  # noqa: BLE001
            raise DemoBrokerError(f"OKX Demo 回應非有效 JSON（HTTP {status}）") from None
        if not isinstance(parsed, dict):
            raise DemoBrokerError("OKX Demo 回應結構異常")
        if self._memory_session:
            self._credentials.reject_echo(parsed)
        outer_code = str(parsed.get("code", ""))
        if status >= 400 or outer_code != "0":
            msg = str(parsed.get("msg", ""))
            s_code = ""
            s_msg = ""
            data_list = parsed.get("data")
            if isinstance(data_list, list) and data_list and isinstance(data_list[0], dict):
                s_code = str(data_list[0].get("sCode", ""))
                s_msg = str(data_list[0].get("sMsg", ""))
            if s_code and s_code != "0":
                raise OkxDemoApiError(s_code, s_msg or msg, http_status=status, outer_code=outer_code, s_code=s_code)
            raise OkxDemoApiError(outer_code or str(status), msg, http_status=status, outer_code=outer_code, s_code="")
        data = parsed.get("data")
        # Candles use arrays. Only account snapshots require object rows.
        snapshot = path in {
            "/api/v5/account/config", "/api/v5/account/balance", "/api/v5/account/positions",
            "/api/v5/trade/orders-pending", "/api/v5/trade/orders-algo-pending",
        }
        if snapshot and (not isinstance(data, list) or any(not isinstance(row, dict) or not row for row in data)):
            raise DemoBrokerError("OKX 模擬盤資料不完整，持倉未知。")
        return data if isinstance(data, list) else []

    def get_account_config(self) -> dict[str, Any]:
        rows = self._request("GET", "/api/v5/account/config")
        if not rows:
            raise DemoBrokerError("OKX account/config 回應為空")
        row = rows[0]
        raw_uid = str(row.get("uid", "")).strip()
        if self._memory_session and not (raw_uid.isascii() and raw_uid.isdigit() and raw_uid.strip("0")):
            raise DemoBrokerError("無法核對模擬帳戶識別碼。")
        uid_digest = hashlib.sha256(("okx-demo:" + raw_uid).encode("utf-8")).hexdigest()[:32] if raw_uid else ""
        return {
            "label": str(row.get("label", "")),
            "acctLv": str(row.get("acctLv", "")),
            "posMode": str(row.get("posMode", "")),
            "perm": str(row.get("perm", "")),
            "uid": raw_uid[-4:],
            "uid_digest": uid_digest,
            "level": str(row.get("level", "")),
        }

    def load_instruments(self, inst_ids: list[str] | None = None) -> dict[str, InstrumentSpec]:
        want = set(inst_ids or (list(ALL_10_SWAPS) + [f"{c}-USDT" for c in CARRY_3_COINS]))
        need_types = set()
        for sym in want:
            if sym not in self._specs:
                need_types.add("SWAP" if sym.endswith("-SWAP") else "SPOT")
        for itype in sorted(need_types):
            rows = self._request("GET", "/api/v5/public/instruments", params={"instType": itype})
            for r in rows:
                iid = str(r.get("instId", ""))
                if iid not in want:
                    continue
                if self._trial_swaps is True and itype == "SWAP":
                    for field in ("ctVal", "lotSz", "minSz", "tickSz"):
                        value = _dec(r.get(field), ZERO)
                        if not value.is_finite() or value <= ZERO:
                            raise DemoBrokerError("合約規格缺失，禁止以預設張數交易。")
                    if r.get("ctValCcy") != iid.split("-")[0]:
                        raise DemoBrokerError("合約面值單位不符。")
                self._specs[iid] = InstrumentSpec(
                    inst_id=iid,
                    inst_type=itype,
                    ct_val=ONE if itype == "SPOT" else _dec(r.get("ctVal"), ONE),
                    lot_sz=_dec(r.get("lotSz"), D("0.0001")),
                    min_sz=_dec(r.get("minSz"), D("0.0001")),
                    tick_sz=_dec(r.get("tickSz"), D("0.0001")),
                    state=str(r.get("state") or "").strip().lower(), exp_time=str(r.get("expTime") or "").strip(),
                )
        return {k: self._specs[k] for k in sorted(want) if k in self._specs}

    def get_funding_rate_info(self, inst_id: str) -> dict[str, Any]:
        return parse_funding_rate_info(inst_id, self._request("GET", "/api/v5/public/funding-rate", params={"instId": inst_id}), dec_fn=_dec)

    def get_closed_4h_bars(self, inst_id: str, limit: int = 6) -> list[dict[str, Any]]:
        return parse_closed_4h_bars(self._request("GET", "/api/v5/market/candles", params={"instId": inst_id, "bar": "4H", "limit": str(max(1, min(100, int(limit))))}), dec_fn=_dec)

    def get_spec(self, inst_id: str) -> InstrumentSpec:
        if inst_id not in self._specs:
            self.load_instruments([inst_id])
        if inst_id not in self._specs:
            raise DemoBrokerError(f"找不到 OKX 商品規格：{inst_id}")
        return self._specs[inst_id]

    def ensure_leverage(self, inst_id: str) -> None:
        if not inst_id.endswith("-SWAP"):
            return
        lev_str = _fmt_dec(self.contract_leverage)
        key = (inst_id, self.td_mode, lev_str)
        if key in self._leverage_set:
            return
        self._request(
            "POST",
            "/api/v5/account/set-leverage",
            payload={"instId": inst_id, "lever": lev_str, "mgnMode": self.td_mode},
        )
        self._leverage_set.add(key)

    def get_balance_summary(self) -> dict[str, Any]:
        rows = self._request("GET", "/api/v5/account/balance")
        if not rows:
            raise DemoBrokerError("OKX account/balance 回應為空")
        top = rows[0]
        raw_eq = top.get("totalEq")
        equity_known, total_eq = False, ZERO
        if raw_eq not in (None, ""):
            try:
                parsed_eq = D(str(raw_eq).strip())
                if parsed_eq.is_finite():
                    equity_known, total_eq = True, parsed_eq
            except (InvalidOperation, ValueError):
                pass
        details: dict[str, dict[str, Decimal]] = {}
        for d in top.get("details", []) or []:
            ccy = str(d.get("ccy", ""))
            if not ccy:
                continue
            details[ccy] = {
                "eq": _dec(d.get("eq"), ZERO), "cash_bal": _dec(d.get("cashBal"), ZERO),
                "avail_bal": _dec(d.get("availBal"), ZERO), "avail_eq": _dec(d.get("availEq"), ZERO),
                "eq_usd": _dec(d.get("eqUsd"), ZERO), "frozen_bal": _dec(d.get("frozenBal"), ZERO),
            }
        usdt = details.get("USDT", {"eq": ZERO, "cash_bal": ZERO, "avail_bal": ZERO, "avail_eq": ZERO, "eq_usd": ZERO, "frozen_bal": ZERO})
        return {
            "total_eq_usd": total_eq, "equity_known": equity_known,
            "usdt_eq": usdt["eq"], "usdt_avail": usdt["avail_bal"],
            "usdt_cash_bal": usdt["cash_bal"], "details": details,
        }

    def get_raw_positions(self) -> list[dict[str, Any]]:
        return self._request("GET", "/api/v5/account/positions", params={"instType": "SWAP"})

    def get_pending_orders(self) -> list[dict[str, Any]]:
        return self._request("GET", "/api/v5/trade/orders-pending")

    def get_pending_algo_orders(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for ord_type in ALGO_ORDER_TYPES:
            rows = self._request("GET", "/api/v5/trade/orders-algo-pending", params={"instType": "SWAP", "ordType": ord_type})
            out.extend(rows)
        return out

    def get_funding_bills(self, limit: int = 100, max_pages: int = 3) -> list[dict[str, Any]]:
        """Paginated real OKX funding fee settlement bills (type=8) up to max_pages * 100 rows."""
        page_size = max(1, min(100, int(limit)))
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        after_id: str | None = None

        for _ in range(max(1, int(max_pages))):
            params = {"instType": "SWAP", "type": "8", "limit": str(page_size)}
            if after_id:
                params["after"] = after_id
            rows = self._request("GET", "/api/v5/account/bills", params=params)
            if not rows:
                break
            added_this_page = 0
            for r in rows:
                bid = str(r.get("billId", ""))
                if not bid or bid in seen:
                    continue
                seen.add(bid)
                added_this_page += 1
                out.append(
                    {
                        "bill_id": bid,
                        "ts_ms": int(r.get("ts", "0") or "0"),
                        "inst_id": str(r.get("instId", "")),
                        "ccy": str(r.get("ccy", "USDT")),
                        "pnl": str(_dec(r.get("pnl"), ZERO)),
                        "bal_chg": str(_dec(r.get("balChg"), ZERO)),
                        "fee": str(_dec(r.get("fee"), ZERO)),
                        "sub_type": str(r.get("subType", "")),
                    }
                )
            if len(rows) < page_size or added_this_page == 0:
                break
            after_id = str(rows[-1].get("billId", "")) or None
            if not after_id:
                break
        return out

    def get_position_adjustment_bills(
        self, *, bill_types: tuple[str, ...] = POSITION_ADJUSTMENT_BILL_TYPES, limit: int = 100, max_pages: int = 3
    ) -> BillList:
        """Paginated ADL (type=9) bills for SWAP. Only rows whose own ``type`` echoes the request are kept.

        2026-12-08 R1 B11: returns a ``BillList`` (a plain list for old callers) whose ``truncated`` is True
        when a bill type still had a full page after ``max_pages`` (older bills may exist that were not
        read) and whose ``oldest_ts_ms`` is the oldest bill time actually read for such a type, so the caller
        can prove whether the read covers a position's whole lifetime."""
        page_size = max(1, min(100, int(limit)))
        out = BillList()
        seen: set[str] = set()
        for bill_type in bill_types:
            after_id: str | None = None
            pages = max(1, int(max_pages))
            exhausted = False
            oldest: int | None = None
            for _ in range(pages):
                params = {"instType": "SWAP", "type": bill_type, "limit": str(page_size)}
                if after_id:
                    params["after"] = after_id
                rows = self._request("GET", "/api/v5/account/bills", params=params)
                if not rows:
                    exhausted = True
                    break
                added = 0
                for r in rows:
                    bid = str(r.get("billId", ""))
                    if not bid or bid in seen or str(r.get("type", "")) != bill_type:
                        continue
                    seen.add(bid)
                    added += 1
                    out.append(
                        {
                            "bill_id": bid,
                            "bill_type": bill_type,
                            "sub_type": str(r.get("subType", "")),
                            "ts_ms": int(r.get("ts", "0") or "0"),
                            "inst_id": str(r.get("instId", "")),
                            "sz": str(_dec(r.get("sz"), ZERO)),
                            "px": str(_dec(r.get("px"), ZERO)),
                            "bal_chg": str(_dec(r.get("balChg"), ZERO)),
                            "pnl": str(_dec(r.get("pnl"), ZERO)),
                            "fee": str(_dec(r.get("fee"), ZERO)),
                        }
                    )
                for r in rows:
                    try:
                        ts_r = int(r.get("ts", "0") or "0")
                    except (TypeError, ValueError):
                        continue
                    oldest = ts_r if oldest is None else min(oldest, ts_r)
                if len(rows) < page_size or added == 0:
                    exhausted = True
                    break
                after_id = str(rows[-1].get("billId", "")) or None
                if not after_id:
                    exhausted = True
                    break
            else:
                exhausted = False
            if not exhausted:
                out.truncated = True
                if oldest is not None:
                    out.oldest_ts_ms = oldest if out.oldest_ts_ms is None else max(out.oldest_ts_ms, oldest)
        return out

    def get_bbo(self, inst_id: str) -> BBO:
        if not _INST_RE.match(inst_id):
            raise DemoBrokerError(f"不合法商品代碼：{inst_id}")
        rows = self._request("GET", "/api/v5/market/ticker", params={"instId": inst_id})
        if not rows:
            raise DemoBrokerError(f"讀不到 {inst_id} 盤口報價")
        r = rows[0]
        bid = _dec(r.get("bidPx"), ZERO)
        ask = _dec(r.get("askPx"), ZERO)
        last = _dec(r.get("last"), ZERO)
        if bid <= ZERO:
            bid = last
        if ask <= ZERO:
            ask = last
        if bid <= ZERO or ask <= ZERO:
            raise DemoBrokerError(f"{inst_id} 盤口報價異常")
        return BBO(inst_id=inst_id, bid=bid, ask=ask)

    def get_snapshot(self) -> AccountSnapshot:
        with localcontext(ACCOUNTING_CTX):
            bal = self.get_balance_summary()
            raw_pos = self.get_raw_positions()
            all_want = list(ALL_10_SWAPS) + [f"{c}-USDT" for c in CARRY_3_COINS]
            specs = self.load_instruments(all_want)

            positions_qty: dict[str, Decimal] = {}
            mark_prices: dict[str, Decimal] = {}

            for p in raw_pos:
                iid = str(p.get("instId", ""))
                pos_contracts = _dec(p.get("pos"), ZERO)
                if pos_contracts == ZERO:
                    continue
                spec = specs.get(iid) or self.get_spec(iid)
                positions_qty[iid] = positions_qty.get(iid, ZERO) + (pos_contracts * spec.ct_val)
                mpx = _dec(p.get("markPx"), ZERO)
                if mpx > ZERO:
                    mark_prices[iid] = mpx

            for coin in CARRY_3_COINS:
                det = bal["details"].get(coin)
                if det and det["cash_bal"] > ZERO and det["eq_usd"] >= ONE:
                    positions_qty[f"{coin}-USDT"] = det["cash_bal"]

            for itype in ("SWAP", "SPOT"):
                trows = self._request("GET", "/api/v5/market/tickers", params={"instType": itype})
                for tr in trows:
                    iid = str(tr.get("instId", ""))
                    if iid in all_want or iid in positions_qty:
                        px = _dec(tr.get("last"), ZERO)
                        if px > ZERO:
                            mark_prices[iid] = px

            return AccountSnapshot(
                equity_usdt=bal["total_eq_usd"], cash_usdt=bal["usdt_avail"],
                positions_qty=positions_qty, mark_prices=mark_prices,
                equity_known=bool(bal.get("equity_known", True)),
            )

    def _query_order_result(
        self,
        inst_id: str,
        cl_ord_id: str,
        fallback_side: str,
        fallback_type: str,
        req_base_qty: Decimal,
    ) -> OrderResult:
        rows = self._request("GET", "/api/v5/trade/order", params={"instId": inst_id, "clOrdId": cl_ord_id})
        if not rows:
            return OrderResult(
                cl_ord_id, inst_id, fallback_side, fallback_type, req_base_qty, ZERO, ZERO, ZERO, "UNKNOWN", reason="order_not_found"
            )
        r = rows[0]
        spec = self.get_spec(inst_id)
        # Keep LIVE distinct from PARTIAL so cancel_order verifies terminal state before chase!
        st_map = {
            "filled": "FILLED",
            "partially_filled": "PARTIAL",
            "canceled": "CANCELED",
            "mmp_canceled": "CANCELED",
            "live": "LIVE",
        }
        okx_state = str(r.get("state", "")).lower()
        state = st_map.get(okx_state, "UNKNOWN")
        acc_sz = _dec(r.get("accFillSz"), ZERO)
        filled_base = acc_sz * spec.ct_val if spec.inst_type == "SWAP" else acc_sz
        avg_px = _dec(r.get("avgPx"), ZERO)
        fee_usdt, base_fee = demo_fee(r, inst_id, avg_px, filled_base)
        return OrderResult(
            cl_ord_id=cl_ord_id,
            inst_id=inst_id,
            side=str(r.get("side", fallback_side)),
            order_type=fallback_type,
            requested_qty=req_base_qty,
            filled_qty=filled_base,
            avg_fill_px=avg_px,
            fee_usdt=round(fee_usdt, 6),
            state=state,
            tag=CATOS_ORDER_TAG,
            reason=okx_state, base_fee_delta=base_fee,
        )

    def _resolve_ambiguous_submit(
        self,
        *,
        inst_id: str,
        cl_ord_id: str,
        side: str,
        order_type: str,
        req_base_qty: Decimal,
        err_note: str,
    ) -> OrderResult:
        """For 50xxx / HTTP 5xx / timeout errors, ALWAYS query clOrdId; if unresolved return UNKNOWN (never resend!)."""
        try:
            queried = self._query_order_result(inst_id, cl_ord_id, side, order_type, req_base_qty)
            if queried.state in ("FILLED", "PARTIAL", "LIVE", "CANCELED"):
                return queried
        except DemoBrokerError:
            pass
        # 2026-12-03 Demo: order submit and order query both answered 50013 while the order had filled.
        # Fills only ever grow, so a full-size match is conclusive right away; anything less stays UNKNOWN.
        for attempt in range(SUBMIT_FILLS_CHECKS):
            if attempt:
                self._sleep(SUBMIT_FILLS_WAIT_S)
            try:
                confirmed = self.confirm_order_from_fills(
                    inst_id=inst_id, cl_ord_id=cl_ord_id, side=side, order_type=order_type,
                    requested_qty=req_base_qty, age_s=0.0,
                )
            except DemoBrokerError:
                continue
            if confirmed is not None and confirmed.state == "FILLED":
                return confirmed
        return OrderResult(
            cl_ord_id,
            inst_id,
            side,
            order_type,
            req_base_qty,
            ZERO,
            ZERO,
            ZERO,
            "UNKNOWN",
            reason=f"ambiguous_submit:{err_note}",
        )

    def place_post_only(
        self,
        *,
        inst_id: str,
        side: str,
        qty: Decimal,
        price: Decimal,
        cl_ord_id: str,
        reduce_only: bool = False,
        ref_px: Decimal | None = None,
    ) -> OrderResult:
        assert_mode_authorized(self.mode)
        if not _INST_RE.match(inst_id) or not _CL_ORD_RE.match(cl_ord_id):
            raise DemoBrokerError("非法商品代碼或委託編號")
        spec = self.get_spec(inst_id)
        q = quantize_single_order(spec, qty, price)
        if not q.feasible:
            return OrderResult(cl_ord_id, inst_id, side, "post_only", qty, ZERO, ZERO, ZERO, "REJECTED", reason=q.reason)

        aligned_px = align_price_to_tick(price, spec.tick_sz, side)
        if spec.inst_type == "SWAP":
            self.ensure_leverage(inst_id)

        payload: dict[str, Any] = {
            "instId": inst_id,
            "tdMode": self.td_mode if spec.inst_type == "SWAP" else "cash",
            "side": side,
            "ordType": "post_only",
            "sz": _fmt_dec(q.okx_sz),
            "px": _fmt_dec(aligned_px),
            "clOrdId": cl_ord_id,
            "tag": CATOS_ORDER_TAG,
        }
        if reduce_only and spec.inst_type == "SWAP":
            payload["reduceOnly"] = True

        if self._bound_store is not None:
            self._bound_store.register_order_intent(
                cl_ord_id, inst_id, side, "post_only", q.base_qty, ref_px=ref_px if ref_px is not None else price
            )

        try:
            self._request("POST", "/api/v5/trade/order", payload=payload)
        except OkxDemoApiError as exc:
            # P1-2 FIX: ONLY explicit HTTP 200 + 51xxx business rejects are safe CANCELED!
            # Any 50xxx / HTTP 5xx / timeout MUST be queried first or treated as UNKNOWN halt!
            if exc.is_definite_business_reject:
                res_rej = OrderResult(
                    cl_ord_id, inst_id, side, "post_only", q.base_qty, ZERO, ZERO, ZERO, "CANCELED", reason=f"{exc.code}:{exc.msg}"
                )
                if self._bound_store is not None:
                    self._bound_store.record_order(res_rej)
                return res_rej
            res_amb = self._resolve_ambiguous_submit(
                inst_id=inst_id,
                cl_ord_id=cl_ord_id,
                side=side,
                order_type="post_only",
                req_base_qty=q.base_qty,
                err_note=f"{exc.code}:{exc.msg}",
            )
            if self._bound_store is not None:
                self._bound_store.record_order(res_amb)
            return res_amb
        except DemoBrokerError as exc:
            res_amb2 = self._resolve_ambiguous_submit(
                inst_id=inst_id,
                cl_ord_id=cl_ord_id,
                side=side,
                order_type="post_only",
                req_base_qty=q.base_qty,
                err_note=str(exc),
            )
            if self._bound_store is not None:
                self._bound_store.record_order(res_amb2)
            return res_amb2

        if self._post_only_wait_s > 0:
            self._sleep(self._post_only_wait_s)
        try:
            res_ok = self._query_order_result(inst_id, cl_ord_id, side, "post_only", q.base_qty)
        except DemoBrokerError as exc:
            # RT-1 FIX: POST succeeded so the order may be resting on OKX; attempt immediate cancel before returning UNKNOWN.
            c_res = self.cancel_order(inst_id=inst_id, cl_ord_id=cl_ord_id)
            if c_res.state in ("FILLED", "CANCELED", "REJECTED"):
                res_ok = OrderResult(
                    cl_ord_id=cl_ord_id,
                    inst_id=inst_id,
                    side=c_res.side or side,
                    order_type="post_only",
                    requested_qty=q.base_qty,
                    filled_qty=c_res.filled_qty,
                    avg_fill_px=c_res.avg_fill_px,
                    fee_usdt=c_res.fee_usdt, base_fee_delta=c_res.base_fee_delta,
                    state=c_res.state,
                    tag=c_res.tag,
                    reason=c_res.reason,
                )
            else:
                res_ok = OrderResult(cl_ord_id, inst_id, side, "post_only", q.base_qty, ZERO, ZERO, ZERO, "UNKNOWN", reason=str(exc))
        if self._bound_store is not None:
            self._bound_store.record_order(res_ok)
        return res_ok

    def place_market(
        self,
        *,
        inst_id: str,
        side: str,
        qty: Decimal,
        cl_ord_id: str,
        reduce_only: bool = False,
        ref_px: Decimal | None = None,
    ) -> OrderResult:
        assert_mode_authorized(self.mode)
        if not _INST_RE.match(inst_id) or not _CL_ORD_RE.match(cl_ord_id):
            raise DemoBrokerError("非法商品代碼或委託編號")
        spec = self.get_spec(inst_id)
        bbo = self.get_bbo(inst_id)
        q = quantize_single_order(spec, qty, bbo.mid)
        if not q.feasible:
            return OrderResult(cl_ord_id, inst_id, side, "market", qty, ZERO, ZERO, ZERO, "REJECTED", reason=q.reason)

        if spec.inst_type == "SWAP":
            self.ensure_leverage(inst_id)

        payload: dict[str, Any] = {
            "instId": inst_id,
            "tdMode": self.td_mode if spec.inst_type == "SWAP" else "cash",
            "side": side,
            "ordType": "market",
            "sz": _fmt_dec(q.okx_sz),
            "clOrdId": cl_ord_id,
            "tag": CATOS_ORDER_TAG,
        }
        if spec.inst_type == "SPOT":
            payload["tgtCcy"] = "base_ccy"
        if reduce_only and spec.inst_type == "SWAP":
            payload["reduceOnly"] = True

        if self._bound_store is not None:
            # ref_px = decision-time BBO mid (a chase keeps the mid seen when its maker leg was decided).
            self._bound_store.register_order_intent(
                cl_ord_id, inst_id, side, "market", q.base_qty, ref_px=ref_px if ref_px is not None else bbo.mid
            )

        try:
            self._request("POST", "/api/v5/trade/order", payload=payload)
        except OkxDemoApiError as exc:
            if exc.is_definite_business_reject:
                res_mrej = OrderResult(
                    cl_ord_id, inst_id, side, "market", q.base_qty, ZERO, ZERO, ZERO, "REJECTED", reason=f"{exc.code}:{exc.msg}"
                )
                if self._bound_store is not None:
                    self._bound_store.record_order(res_mrej)
                return res_mrej
            res_mamb = self._resolve_ambiguous_submit(
                inst_id=inst_id,
                cl_ord_id=cl_ord_id,
                side=side,
                order_type="market",
                req_base_qty=q.base_qty,
                err_note=f"{exc.code}:{exc.msg}",
            )
            if self._bound_store is not None:
                self._bound_store.record_order(res_mamb)
            return res_mamb
        except DemoBrokerError as exc:
            res_mamb2 = self._resolve_ambiguous_submit(
                inst_id=inst_id,
                cl_ord_id=cl_ord_id,
                side=side,
                order_type="market",
                req_base_qty=q.base_qty,
                err_note=str(exc),
            )
            if self._bound_store is not None:
                self._bound_store.record_order(res_mamb2)
            return res_mamb2

        try:
            res = self._query_order_result(inst_id, cl_ord_id, side, "market", q.base_qty)
            if res.state != "FILLED":
                self._sleep(0.5)
                res = self._query_order_result(inst_id, cl_ord_id, side, "market", q.base_qty)
        except DemoBrokerError as exc:
            res = OrderResult(cl_ord_id, inst_id, side, "market", q.base_qty, ZERO, ZERO, ZERO, "UNKNOWN", reason=str(exc))
        if self._bound_store is not None:
            self._bound_store.record_order(res)
        return res

    def confirm_order_from_fills(
        self,
        *,
        inst_id: str,
        cl_ord_id: str,
        side: str,
        order_type: str,
        requested_qty: Decimal,
        age_s: float,
    ) -> OrderResult | None:
        """Fallback when /trade/order cannot answer (2026-12-03 Demo: 50013 on query while the order had filled).

        Uses the pending list plus /trade/fills for this clOrdId. Returns None (stay UNKNOWN) unless:
        - fills cover the whole requested size -> FILLED (any age; fills only ever grow), or
        - the order is not pending, the fills page is not full and
          FILLS_CONFIRM_MIN_AGE_S <= age <= FILLS_CONFIRM_MAX_AGE_S -> CANCELED keeping the filled size (0 = never traded).
        """
        with localcontext(ACCOUNTING_CTX):
            spec = self.get_spec(inst_id)
            inst_type = "SWAP" if spec.inst_type == "SWAP" else "SPOT"
            pending = self._request("GET", "/api/v5/trade/orders-pending", params={"instType": inst_type, "instId": inst_id})
            if len(pending) >= FILLS_PAGE_LIMIT or any(str(p.get("clOrdId", "")) == cl_ord_id for p in pending):
                return None
            fills = self._request(
                "GET", "/api/v5/trade/fills", params={"instType": inst_type, "instId": inst_id, "limit": str(FILLS_PAGE_LIMIT)}
            )
            mine = [f for f in fills if str(f.get("clOrdId", "")) == cl_ord_id]
            size, avg_px, fee_usdt, base_fee = sum_demo_fills(mine, inst_id, spec)
            fill_side = str(mine[0].get("side", side)) if mine else side
            if requested_qty > ZERO and size >= requested_qty:
                return OrderResult(
                    cl_ord_id, inst_id, fill_side, order_type, requested_qty, size, avg_px, round(fee_usdt, 6), "FILLED",
                    reason="confirmed_by_fills", base_fee_delta=base_fee,
                )
            # A partial or empty answer is conclusive only when the page is not full and the age window is safe.
            if len(fills) >= FILLS_PAGE_LIMIT or not (FILLS_CONFIRM_MIN_AGE_S <= age_s <= FILLS_CONFIRM_MAX_AGE_S):
                return None
            return OrderResult(
                cl_ord_id, inst_id, fill_side, order_type, requested_qty, size, avg_px, round(fee_usdt, 6), "CANCELED",
                base_fee_delta=base_fee, reason="confirmed_by_fills_not_pending" if size > ZERO else "not_pending_no_fills",
            )

    def get_order(self, *, inst_id: str, cl_ord_id: str) -> OrderResult:
        return self._query_order_result(inst_id, cl_ord_id, "buy", "post_only", ZERO)

    def cancel_order(self, *, inst_id: str, cl_ord_id: str) -> OrderResult:
        """Cancel and strictly confirm terminal state; still-LIVE returns UNKNOWN so chase never double-fills."""
        try:
            self._request("POST", "/api/v5/trade/cancel-order", payload={"instId": inst_id, "clOrdId": cl_ord_id})
        except OkxDemoApiError:
            pass
        except DemoBrokerError as exc:
            return OrderResult(cl_ord_id, inst_id, "buy", "post_only", ZERO, ZERO, ZERO, ZERO, "UNKNOWN", reason=str(exc))

        for attempt in range(3):
            try:
                res = self._query_order_result(inst_id, cl_ord_id, "buy", "post_only", ZERO)
            except DemoBrokerError as exc:
                return OrderResult(cl_ord_id, inst_id, "buy", "post_only", ZERO, ZERO, ZERO, ZERO, "UNKNOWN", reason=str(exc))
            if res.state in ("FILLED", "CANCELED", "REJECTED"):
                if self._bound_store is not None and self._bound_store.owns_order(cl_ord_id):
                    self._bound_store.record_order(res)
                return res
            if attempt < 2:
                self._sleep(0.3)

        # P2-2 FIX: Order still LIVE/PARTIAL after cancel retries -> return UNKNOWN so reconciler halts cleanly!
        return OrderResult(
            cl_ord_id, inst_id, "buy", "post_only", ZERO, ZERO, ZERO, ZERO, "UNKNOWN", reason="cancel_not_confirmed_terminal"
        )


def _trailing_contiguous_days(day_ms_iter: Any) -> list[int]:
    """Return the longest strictly contiguous (step == DAY_MS) trailing suffix of UTC day open timestamps."""
    s = sorted(set(day_ms_iter))
    if not s:
        return []
    cut = len(s) - 1
    while cut > 0 and s[cut] - s[cut - 1] == DAY_MS:
        cut -= 1
    return s[cut:]


def _fmt_day_ms(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=UTC).strftime("%Y-%m-%d")


def _backfill_closed_daily_bars(
    broker: OkxDemoBroker,
    inst_id: str,
    dmap: dict[int, DailyBar],
) -> None:
    """Paginate backwards on /api/v5/market/candles (1Dutc) until closed bars join the local archive contiguously."""
    archive_max = max(dmap) if dmap else None
    archive_tail_len = len(_trailing_contiguous_days(dmap.keys()))
    target_tail_len = max(MIN_CONTIGUOUS_SIGNAL_DAYS, min(archive_tail_len, MAX_SIGNAL_LOOKBACK_DAYS))
    after_ms: int | None = None

    for page in range(MAX_CANDLE_BACKFILL_PAGES):
        limit = CANDLE_FIRST_PAGE_LIMIT if page == 0 else CANDLE_NEXT_PAGE_LIMIT
        params: dict[str, str] = {"instId": inst_id, "bar": "1Dutc", "limit": str(limit)}
        if after_ms is not None:
            params["after"] = str(after_ms)
        rows = broker._request("GET", "/api/v5/market/candles", params=params)
        if not rows:
            break
        page_oldest_ms: int | None = None
        for r in rows:
            if not r:
                continue
            try:
                raw_ts = int(r[0])
            except (TypeError, ValueError):
                continue
            ms = (raw_ts // DAY_MS) * DAY_MS
            if page_oldest_ms is None or ms < page_oldest_ms:
                page_oldest_ms = ms
            if len(r) < 9 or str(r[8]) != "1":  # strictly closed 1D UTC candles only!
                continue
            dmap[ms] = DailyBar(ms, _dec(r[1]), _dec(r[2]), _dec(r[3]), _dec(r[4]))
        if page_oldest_ms is None or (after_ms is not None and page_oldest_ms >= after_ms):
            break
        tail = _trailing_contiguous_days(dmap.keys())
        joined_archive = archive_max is not None and page_oldest_ms <= archive_max + DAY_MS and len(tail) >= target_tail_len
        if joined_archive or len(tail) >= MAX_SIGNAL_LOOKBACK_DAYS:
            break
        after_ms = page_oldest_ms


def check_market_signal_freshness(
    market_snap: dict[str, Any],
    *,
    now_utc: datetime | None = None,
    max_stale_days: int = 2,
) -> tuple[bool, str]:
    """P1-4 + RT-3 hard gate: reject synthetic fallback, stale offline data, or non-contiguous daily series."""
    src = str(market_snap.get("source", ""))
    as_of = str(market_snap.get("as_of_utc", ""))
    if src == "synthetic_fallback" or src not in ("okx_local_archive", "okx_live_refreshed"):
        return (
            False,
            f"禁止以非真實行情（source={src or 'unknown'}）送出 OKX Demo 委託；請連線更新 OKX 真實歷史 K 線。",
        )
    if not as_of:
        return False, "缺少行情日期（as_of_utc），無法確認訊號新鮮度。"
    try:
        bar_date = datetime.strptime(as_of[:10], "%Y-%m-%d").replace(tzinfo=UTC)
    except ValueError:
        return False, f"無效行情日期格式：{as_of}"
    now = now_utc or datetime.now(UTC)
    age_days = (now.date() - bar_date.date()).days
    if age_days > max_stale_days:
        return (
            False,
            f"行情訊號已過期（最後完整日線 {as_of} 距今已 {age_days} 天，上限 {max_stale_days} 天）；請先刷新 OKX 日線後再調倉。",
        )
    daily_bars = market_snap.get("daily_bars")
    if isinstance(daily_bars, dict) and daily_bars:
        for sym in sorted(daily_bars):
            bars = daily_bars[sym] or []
            if len(bars) < 366:
                return (
                    False,
                    f"行情完整日線長度不足（{sym} 僅 {len(bars)} 根，至少需 366 根）；請重新同步完整歷史 K 線。",
                )
            window = bars[-MAX_SIGNAL_LOOKBACK_DAYS:]
            for prev_b, cur_b in itertools.pairwise(window):
                if cur_b.open_time_ms - prev_b.open_time_ms != DAY_MS:
                    msg = (
                        f"行情日線序列存在缺口（{sym}：{_fmt_day_ms(prev_b.open_time_ms)} -> {_fmt_day_ms(cur_b.open_time_ms)}），"
                        "為防趨勢訊號失真已拒絕交易；請重新同步完整歷史 K 線。"
                    )
                    return False, msg
    return True, "ok"


def refresh_market_snapshot_from_okx(
    broker: OkxDemoBroker,
    base_store: MarketSeriesStore,
) -> dict[str, Any]:
    """Append latest closed OKX 1Dutc candles (confirm='1') & 30d funding onto real archive."""
    if base_store.source != "okx_local_archive":
        # Without >= 366 days of real base history, TSMOM cannot warm up honestly on public 100-bar endpoint
        return base_store.snapshot_at(len(base_store.common_days) - 1)

    with localcontext(ACCOUNTING_CTX):
        # Copy existing bars per symbol indexed by open_time_ms
        bars_by_sym: dict[str, dict[int, DailyBar]] = {
            sym: {b.open_time_ms: b for b in bars}
            for sym, bars in base_store.daily_bars.items()
        }
        funding_by_coin: dict[str, dict[int, Decimal]] = {
            c: dict(fmap) for c, fmap in base_store.daily_funding_by_coin.items()
        }
        spot_by_sym: dict[str, dict[int, Decimal]] = {
            sp: dict(smap) for sp, smap in base_store.spot_closes.items()
        }

        for sym in ALL_10_SWAPS:
            dmap = bars_by_sym.setdefault(sym, {})
            _backfill_closed_daily_bars(broker, sym, dmap)

        for coin in CARRY_3_COINS:
            sp = f"{coin}-USDT"
            rows = broker._request("GET", "/api/v5/market/candles", params={"instId": sp, "bar": "1Dutc", "limit": "30"})
            smap = spot_by_sym.setdefault(sp, {})
            for r in rows:
                if len(r) < 9 or str(r[8]) != "1":
                    continue
                ms = (int(r[0]) // DAY_MS) * DAY_MS
                smap[ms] = _dec(r[4])

            frows = broker._request(
                "GET", "/api/v5/public/funding-rate-history", params={"instId": f"{coin}-USDT-SWAP", "limit": "100"}
            )
            fmap = funding_by_coin.setdefault(coin, {})
            day_acc: dict[int, Decimal] = {}
            for fr in frows:
                ms = (int(fr.get("fundingTime", "0") or "0") // DAY_MS) * DAY_MS
                if ms > 0:
                    day_acc[ms] = day_acc.get(ms, ZERO) + _dec(fr.get("realizedRate") or fr.get("fundingRate"), ZERO)
            fmap.update(day_acc)

        common = set(bars_by_sym.get("BTC-USDT-SWAP", {}).keys())
        for sym in ALL_10_SWAPS:
            common &= set(bars_by_sym.get(sym, {}).keys())
        all_sorted = sorted(common)
        sorted_days = _trailing_contiguous_days(all_sorted)[-1600:]
        if len(sorted_days) < MIN_CONTIGUOUS_SIGNAL_DAYS:
            if len(all_sorted) > len(sorted_days) and sorted_days:
                gap_idx = len(all_sorted) - len(sorted_days) - 1
                d_before = _fmt_day_ms(all_sorted[gap_idx])
                d_after = _fmt_day_ms(all_sorted[gap_idx + 1])
                raise DemoBrokerError(
                    f"OKX 日線序列存在無法回補的缺口（{d_before} -> {d_after}，最新連續完整日線僅 {len(sorted_days)} 根，"
                    f"低於 {MIN_CONTIGUOUS_SIGNAL_DAYS} 根安全門檻），拒絕以失真行情產生訊號。"
                )
            raise DemoBrokerError(
                f"OKX 共同連續完整日線不足（僅 {len(sorted_days)} 根，至少需 {MIN_CONTIGUOUS_SIGNAL_DAYS} 根），拒絕產生交易訊號。"
            )

        latest_day_ms = sorted_days[-1]
        as_of_utc = datetime.fromtimestamp((latest_day_ms + DAY_MS) / 1000, tz=UTC).strftime("%Y-%m-%d")

        daily_bars: dict[str, list[DailyBar]] = {}
        daily_closes: dict[str, list[Decimal]] = {}
        latest_prices: dict[str, Decimal] = {}
        funding_30d_pct: dict[str, Decimal] = {}
        daily_funding_rate: dict[str, Decimal] = {}

        for sym in ALL_10_SWAPS:
            seq = [bars_by_sym[sym][d] for d in sorted_days]
            daily_bars[sym] = seq
            daily_closes[sym] = [b.close for b in seq]
            latest_prices[sym] = seq[-1].close
            coin = sym.split("-")[0]
            fmap = funding_by_coin.get(coin, {})
            daily_funding_rate[coin] = fmap.get(latest_day_ms, ZERO)
            trailing = sum((fmap.get(d, ZERO) for d in sorted_days[-30:]), ZERO)
            funding_30d_pct[coin] = round(trailing * HUNDRED, 3)

        for coin in CARRY_3_COINS:
            sp = f"{coin}-USDT"
            sw = f"{coin}-USDT-SWAP"
            sp_px = spot_by_sym.get(sp, {}).get(latest_day_ms)
            latest_prices[sp] = sp_px if (sp_px and sp_px > ZERO) else latest_prices[sw]

        return {
            "bar_index": len(sorted_days) - 1,
            "max_bar_index": len(sorted_days) - 1,
            "day_ms": latest_day_ms,
            "as_of_utc": as_of_utc,
            "day_slot": int(latest_day_ms // DAY_MS) % 7,
            "source": "okx_live_refreshed",
            "source_label": "OKX 即時公開 1Dutc 已收盤 K 線＋本機歷史歸檔",
            "daily_bars": daily_bars,
            "daily_closes": daily_closes,
            "latest_prices": latest_prices,
            "funding_30d_pct": funding_30d_pct,
            "daily_funding_rate": daily_funding_rate,
        }


def connect_okx_demo(
    *,
    path: Path | None = None,
    credentials: DemoCredentials | None = None,
    trial_swaps: bool = False,
    td_mode: str = "cross",
    contract_leverage: Decimal = D("3"),  # noqa: B008
    sender: HttpSender | None = None,
    post_only_wait_s: float = DEFAULT_POST_ONLY_WAIT_S,
    post_only_rounds: int = DEFAULT_POST_ONLY_ROUNDS,
) -> tuple[OkxDemoBroker, dict[str, Any]]:
    if credentials is None:
        cred_sets, resolved_path = load_demo_credential_sets(path)
    else:
        cred_sets, resolved_path = [credentials], None
    usable: list[tuple[int, OkxDemoBroker, dict[str, Any]]] = []
    failures: list[str] = []
    for idx, creds in enumerate(cred_sets, 1):
        cand = OkxDemoBroker(
            creds,
            memory_session=credentials is not None,
            trial_swaps=trial_swaps,
            td_mode=td_mode,
            contract_leverage=contract_leverage,
            sender=sender,
            post_only_wait_s=post_only_wait_s,
            post_only_rounds=post_only_rounds,
        )
        try:
            acct_cfg = cand.get_account_config()
            usable.append((idx, cand, acct_cfg))
        except OkxDemoApiError as exc:
            if len(cred_sets) == 1:
                raise
            failures.append(f"第 {idx} 組不可用({exc.code})")
    if len(usable) != 1:
        raise DemoBrokerError(
            f"金鑰檔內共有 {len(cred_sets)} 組，OKX Demo 可用組數為 {len(usable)}（{'、'.join(failures) or '多組同時可用'}），請確認唯一可用金鑰組"
        )
    idx, broker, acct_cfg = usable[0]
    return broker, {
        "credentials_file": resolved_path.name if resolved_path else "本次連線",
        "sets_found": len(cred_sets),
        "selected_set": idx,
        "account_config": acct_cfg,
        "note": (f"已驗證唯一金鑰組（OKX 標籤 {acct_cfg['label'] or '未命名'}）" if len(cred_sets) == 1 else
                 f"共 {len(cred_sets)} 組金鑰，自動選定第 {idx} 組（標籤 {acct_cfg['label'] or '未命名'}；{'、'.join(failures)}）"),
    }
