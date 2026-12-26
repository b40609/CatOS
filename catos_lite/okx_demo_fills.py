"""OKX Demo REST fill recovery shared by ambiguous and not-found order queries."""

from __future__ import annotations

from decimal import Decimal, localcontext
from typing import TYPE_CHECKING, NamedTuple

from .broker import OrderResult
from .okx_demo_types import ACCOUNTING_CTX, ZERO, InstrumentSpec, _dec, _fmt_dec

if TYPE_CHECKING:
    from .okx_demo_client import OkxDemoBroker

MAX_FILL_PAGES = 10


class _Fill(NamedTuple):
    order_id: str
    qty: Decimal
    price: Decimal
    fee: Decimal
    currency: str


def _scan(
    broker: OkxDemoBroker, spec: InstrumentSpec, cid: str, side: str, requested: Decimal, limit: int, expected_oid: str
) -> dict[tuple[str, str], _Fill] | None:
    """OKX orders channel scopes tradeId to instId. REST uses billId only for pagination."""
    iid = spec.inst_id
    params = {"instType": spec.inst_type, "instId": iid, "limit": str(limit)}
    seen: dict[tuple[str, str], _Fill] = {}
    order_id = expected_oid or None
    if expected_oid:
        params["ordId"] = expected_oid
    size = ZERO
    for _ in range(MAX_FILL_PAGES):
        page = broker._request("GET", "/api/v5/trade/fills", params=params)
        if not page and "after" in params:
            return None  # A lost page cannot prove cancellation.
        for row in page:
            if row.get("clOrdId") != cid or row.get("instId") != iid:
                continue
            trade = str(row.get("tradeId") or "").strip()
            oid = str(row.get("ordId") or "").strip()
            if not trade or not oid or row.get("side") != side or order_id not in (None, oid):
                return None
            order_id = oid
            qty = _dec(row.get("fillSz")) * spec.ct_val
            price = _dec(row.get("fillPx"))
            currency = str(row.get("feeCcy") or "")
            if qty <= ZERO or price <= ZERO or not currency or row.get("fee") in (None, ""):
                return None
            if currency not in ({"USDT", iid.split("-")[0]} if spec.inst_type == "SPOT" else {"USDT"}):
                return None
            key = (iid, trade)
            value = _Fill(oid, qty, price, _dec(row["fee"]), currency)
            if key in seen:
                if seen[key] != value:
                    return None
                continue
            seen[key] = value
            size += qty
        if size > requested:
            return None
        if (size and size == requested) or len(page) < limit:
            return seen
        # Use the oldest numeric bill, not the last row of a possibly shuffled page.
        ids = [str(r.get("billId") or "") for r in page]
        if not all(b.isdecimal() and len(b) <= 40 for b in ids):
            return None
        oldest = min(ids, key=int)
        if "after" in params and int(oldest) >= int(params["after"]):
            return None
        params["after"] = oldest
    return None


def reconcile_fill_history(
    broker: OkxDemoBroker,
    spec: InstrumentSpec,
    cid: str,
    side: str,
    order_type: str,
    requested: Decimal,
    *,
    page_limit: int,
    expected_oid: str = "",
    order_state: str = "",
) -> OrderResult | None:
    """Only executions establish quantity and fees. Absence never establishes a cancellation."""
    if requested < ZERO or (requested == ZERO and order_state != "CANCELED"):
        return None
    with localcontext(ACCOUNTING_CTX):
        fills = _scan(broker, spec, cid, side, requested, page_limit, expected_oid)
        if fills is None or (not fills and requested > ZERO):
            return None
        qty = sum((f.qty for f in fills.values()), ZERO)
        if order_state and qty != requested:
            return None
        state = order_state or ("FILLED" if qty == requested else "PARTIAL")
        proof = tuple(sorted(
            (trade, f.order_id, _fmt_dec(f.qty), _fmt_dec(f.price), _fmt_dec(f.fee), f.currency)
            for (_, trade), f in fills.items()
        ))
        notional = sum((f.qty * f.price for f in fills.values()), ZERO)
        fees = sum((-f.fee if f.currency == "USDT" else -f.fee * f.price for f in fills.values()), ZERO)
        base = spec.inst_id.split("-")[0]
        base_fee = sum((f.fee for f in fills.values() if spec.inst_type == "SPOT" and f.currency == base), ZERO)
        return OrderResult(
            cid,
            spec.inst_id,
            side,
            order_type,
            requested,
            qty,
            notional / qty if qty else ZERO,
            fees,
            state,
            reason="confirmed_by_fills",
            fill_proof=proof,
            base_fee_delta=base_fee,
        )
