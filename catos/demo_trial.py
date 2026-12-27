"""Single writer for the dedicated, net-mode OKX simulated account."""
from decimal import Decimal as D, ROUND_DOWN

from catos_lite.config import DIRECTIONAL_STRATEGY_IDS as IDS


class Blocked(Exception):
    """Only fixed, user-facing messages. Never forward HTTP exceptions or credentials."""


def require(ok, message="回報缺漏或矛盾，已停單，請到 OKX 模擬盤核對"):
    if not ok:
        raise Blocked(message)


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
