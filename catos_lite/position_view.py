"""OKX Demo contract units shared by account views and execution."""
from decimal import Decimal, localcontext
from typing import Any

from catos.okx_shared import demo_swap_units

from .okx_demo_types import ACCOUNTING_CTX, DemoBrokerError, InstrumentSpec, ONE, ZERO, _dec


def parse_instrument(kind: str, row: dict[str, Any]) -> InstrumentSpec:
    """Only linear USDT contracts quoted in the underlying with unit multiplier are supported."""
    iid = row["instId"]
    if kind == "SPOT":
        value = ONE  # Spot size is already expressed in base units.
        lot, minimum, tick = (_dec(row.get(field)) for field in ("lotSz", "minSz", "tickSz"))
        if min(lot, minimum, tick) <= ZERO:
            raise DemoBrokerError("現貨數量或價格精度缺失。")
    else:
        try:
            value, lot, minimum, tick = demo_swap_units(iid, row)
        except ValueError as exc:
            raise DemoBrokerError(str(exc)) from None
    return InstrumentSpec(iid, kind, value, lot, minimum, tick,
                          state=str(row.get("state") or "").strip().lower(),
                          exp_time=str(row.get("expTime") or "").strip())


def position_values(broker, iid: str, contracts: Decimal, mark: Decimal) -> tuple[str | None, str | None]:
    try:
        spec = broker.get_spec(iid)
        if (spec.inst_id != iid or spec.inst_type != "SWAP" or not iid.endswith("-USDT-SWAP")
                or not spec.ct_val.is_finite() or spec.ct_val <= ZERO):
            return None, None
        with localcontext(ACCOUNTING_CTX):
            qty = contracts * spec.ct_val
            notional = str(round(abs(qty * mark), 2)) if mark.is_finite() and mark > ZERO else None
            return str(qty), notional
    except (DemoBrokerError, OSError, ArithmeticError, AttributeError, TypeError, ValueError):
        return None, None
