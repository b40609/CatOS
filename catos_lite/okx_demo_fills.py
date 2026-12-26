"""OKX Demo REST fill recovery shared by ambiguous and not-found order queries."""

from __future__ import annotations

from decimal import Decimal, localcontext
from typing import TYPE_CHECKING, NamedTuple

from .broker import OrderResult
from .okx_demo_types import ACCOUNTING_CTX, ZERO, InstrumentSpec, _dec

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
    broker: OkxDemoBroker, spec: InstrumentSpec, cid: str, side: str, requested: Decimal, limit: int
) -> dict[tuple[str, str], _Fill] | None:
    """OKX orders channel scopes tradeId to instId. REST uses billId only for pagination."""
    iid = spec.inst_id
    params = {"instType": spec.inst_type, "instId": iid, "limit": str(limit)}
    seen: dict[tuple[str, str], _Fill] = {}
    order_id = None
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
        if size == requested or len(page) < limit:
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
    allow_cancel: bool,
    empty_reason: str,
    page_limit: int,
) -> OrderResult | None:
    """Return a cumulative snapshot, never a delta to add to another poll or a persisted fill."""
    if requested <= ZERO:
        return None
    with localcontext(ACCOUNTING_CTX):
        fills = _scan(broker, spec, cid, side, requested, page_limit)
        if fills is None:
            return None
        qty = sum((f.qty for f in fills.values()), ZERO)
        if qty == requested:
            state, reason = "FILLED", "confirmed_by_fills"
        else:
            # A short answer can also be a transient omission. Shift page boundaries and
            # compare identities and amounts before treating a partial/empty result as final.
            if not allow_cancel or _scan(broker, spec, cid, side, requested, max(1, page_limit - 1)) != fills:
                return None
            state = "CANCELED"
            reason = "confirmed_by_fills_not_pending" if qty else empty_reason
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
            reason=reason,
            base_fee_delta=base_fee,
        )
