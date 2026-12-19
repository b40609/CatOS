"""Altcoin-short tail-risk three-layer hard defenses (2026-12-10 spec 2.2, post-1218 rollout).

Protects against extreme altcoin short squeezes (e.g. +101.7% single-day XRP / +111% in 72h):
  1. Single-coin altcoin net directional short cap (8-10% NAV, default 10.0%; BTC/ETH & 1:1 carry
     hedged shorts are excluded). Never bypassed by the directional multiplier slider.
  2. Delisting / settlement-interval shortening (< 8h) / extreme negative funding detection
     (``TAIL_RESTRICTED``): blocks any new short and queues existing directional short for exit.
  3. 4H closed-bar stop-loss for held altcoin directional shorts (never waits for next 08:05 daily bar).
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import ROUND_DOWN, Decimal, localcontext
from typing import Any

from .config import ACCOUNTING_CTX, DIRECTIONAL_STRATEGY_IDS

D = Decimal
ZERO = D("0")
ONE = D("1")
HUNDRED = D("100")
CENT = D("0.01")
FOUR_HOURS_MS = 4 * 3_600_000

MAJOR_SWAP_INSTS: frozenset[str] = frozenset({"BTC-USDT-SWAP", "ETH-USDT-SWAP"})
ALT_SHORT_ENTRIES_KV = "alt_short_entries_v1"
TAIL_GUARD_STATUS_KV = "tail_guard_status_v1"
STANDARD_FUNDING_INTERVAL_HOURS = D("8")


def _d(val: Any, default: Decimal = ZERO) -> Decimal:
    try:
        if val is None or val == "":
            return default
        out = D(str(val))
        return out if out.is_finite() else default
    except (ArithmeticError, ValueError, TypeError):
        return default


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_alt_swap(inst_id: str) -> bool:
    """True for non-BTC/ETH USDT perpetual swaps."""
    return isinstance(inst_id, str) and inst_id.endswith("-USDT-SWAP") and inst_id not in MAJOR_SWAP_INSTS


def apply_alt_short_cap(
    virtual: dict[str, dict[str, Decimal]],
    cap_usdt: Decimal,
    *,
    scalable: set[str] | frozenset[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Cap each altcoin's merged directional net short at ``cap_usdt`` (carry excluded).

    Only altcoin swaps whose merged directional net is strictly below ``-cap_usdt`` are touched.
    Inside each breached coin, only negative legs belonging to ``scalable`` strategies shrink (truncated
    toward zero to the cent, never flipping or expanding, never moving frozen or long legs).

    Returns ``(capped_inst_ids, unavoidable_breach_inst_ids)``.
    """
    with localcontext(ACCOUNTING_CTX):
        if cap_usdt <= ZERO:
            return [], []
        sids = [sid for sid in DIRECTIONAL_STRATEGY_IDS if sid in virtual]
        can = [sid for sid in sids if scalable is None or sid in scalable]
        alt_syms = sorted(
            {sym for sid in sids for sym in virtual[sid] if is_alt_swap(sym)}
        )
        capped: list[str] = []
        unavoidable: list[str] = []
        for sym in alt_syms:
            net = sum((virtual[sid].get(sym, ZERO) for sid in sids), ZERO)
            if net >= -cap_usdt:
                continue
            movable = sum((v for sid in can if (v := virtual[sid].get(sym, ZERO)) < ZERO), ZERO)
            if movable == ZERO:
                unavoidable.append(sym)
                continue
            # fixed_part + k * movable >= -cap_usdt  =>  k * (-movable) <= cap_usdt + fixed_part
            fixed_part = net - movable
            budget = cap_usdt + fixed_part
            if budget <= ZERO:
                k = ZERO
            else:
                k = min(ONE, budget / (-movable))
            for sid in can:
                v = virtual[sid].get(sym)
                if v is not None and v < ZERO:
                    q = (v * k).quantize(CENT, rounding=ROUND_DOWN)
                    virtual[sid][sym] = abs(q) if q == ZERO else q
            capped.append(sym)
            new_net = sum((virtual[sid].get(sym, ZERO) for sid in sids), ZERO)
            if new_net < -cap_usdt:
                unavoidable.append(sym)
        return capped, unavoidable


def check_instrument_tail_restriction(
    inst_id: str,
    spec: Any | None,
    funding_info: dict[str, Any] | None,
    *,
    neg_funding_alert_pct: Decimal = D("-0.30"),  # noqa: B008
) -> tuple[bool, list[str]]:
    """Detect whether an altcoin swap must be marked ``TAIL_RESTRICTED``.

    Triggers on:
      (a) non-live instrument state (e.g. suspend/preopen/test) or non-empty delist ``exp_time``;
      (b) funding settlement interval shortened below 8 hours (e.g. 4h/2h/1h squeeze throttle);
      (c) current funding rate <= ``neg_funding_alert_pct`` (e.g. <= -0.30% per settlement).
    """
    if not is_alt_swap(inst_id):
        return False, []
    reasons: list[str] = []
    if spec is not None:
        state = str(getattr(spec, "state", "live") or "live").strip().lower()
        exp_time = str(getattr(spec, "exp_time", "") or "").strip()
        if state != "live":
            reasons.append(f"instrument_state:{state}")
        if exp_time and exp_time != "0":
            reasons.append(f"delist_exp_time:{exp_time}")
    if isinstance(funding_info, dict):
        interval_h = funding_info.get("interval_hours")
        if interval_h is not None:
            iv = _d(interval_h, STANDARD_FUNDING_INTERVAL_HOURS)
            if ZERO < iv < STANDARD_FUNDING_INTERVAL_HOURS:
                reasons.append(f"funding_interval_shortened:{iv}h")
        rate_pct = funding_info.get("funding_rate_pct")
        if rate_pct is not None:
            rp = _d(rate_pct, ZERO)
            if rp <= neg_funding_alert_pct:
                reasons.append(f"extreme_negative_funding:{round(rp, 4)}%")
    return bool(reasons), reasons


def directional_alt_short_qty(
    instances: dict[str, dict[str, Any]],
    owned_qty: dict[str, Decimal],
) -> dict[str, Decimal]:
    """Held directional altcoin short quantities (signed negative), excluding carry hedged shorts.

    For each altcoin swap, sums ``last_qty`` across directional strategies only (never carry), and
    caps magnitude at the same-side engine-owned exchange quantity so we never over-close.
    """
    out: dict[str, Decimal] = {}
    with localcontext(ACCOUNTING_CTX):
        dir_sums: dict[str, Decimal] = {}
        for sid in DIRECTIONAL_STRATEGY_IDS:
            rec = instances.get(sid) or {}
            for inst_id, qty_s in (rec.get("last_qty") or {}).items():
                if not is_alt_swap(inst_id):
                    continue
                q = _d(qty_s)
                if q != ZERO:
                    dir_sums[inst_id] = dir_sums.get(inst_id, ZERO) + q
        for inst_id, dir_q in sorted(dir_sums.items()):
            if dir_q >= ZERO:
                continue
            own_q = _d(owned_qty.get(inst_id))
            if own_q >= ZERO:
                continue
            # Also exclude carry short hedge if any carry spot sits on this coin.
            spot_q = _d(owned_qty.get(inst_id[: -len("-SWAP")]))
            avail_dir_short = min(ZERO, own_q + max(ZERO, spot_q))
            if avail_dir_short >= ZERO:
                continue
            capped_q = max(dir_q, avail_dir_short)  # both negative: pick smaller |qty|
            if capped_q < ZERO:
                out[inst_id] = capped_q
    return out


def sync_alt_short_entries(
    existing: dict[str, Any] | None,
    dir_alt_shorts: dict[str, Decimal],
    *,
    avg_prices: dict[str, Decimal],
    mark_prices: dict[str, Decimal],
    now_utc: datetime | None = None,
) -> dict[str, dict[str, Any]]:
    """Maintain persisted entry reference prices for held directional altcoin shorts."""
    now_s = _iso(now_utc or datetime.now(UTC))
    prev = existing if isinstance(existing, dict) else {}
    out: dict[str, dict[str, Any]] = {}
    for inst_id, qty in sorted(dir_alt_shorts.items()):
        if qty >= ZERO:
            continue
        cur = prev.get(inst_id)
        if isinstance(cur, dict) and _d(cur.get("entry_px")) > ZERO:
            rec = dict(cur)
            rec["qty"] = str(qty)
            rec["updated_at"] = now_s
            out[inst_id] = rec
            continue
        avg_px = _d(avg_prices.get(inst_id))
        mark_px = _d(mark_prices.get(inst_id))
        if avg_px > ZERO:
            ref_px, source = avg_px, "seeded_from_avg_px"
        elif mark_px > ZERO:
            ref_px, source = mark_px, "seeded_from_mark_px"
        else:
            continue
        out[inst_id] = {
            "entry_px": str(ref_px),
            "source": source,
            "qty": str(qty),
            "opened_at": now_s,
            "updated_at": now_s,
            "last_checked_bar_ms": None,
            "last_stopped_bar_ms": None,
        }
    return out


def evaluate_alt_short_4h_stops(
    dir_alt_shorts: dict[str, Decimal],
    entry_state: dict[str, Any] | None,
    closed_4h_bars: dict[str, list[dict[str, Any]]],
    *,
    stop_pct: Decimal = D("15.0"),  # noqa: B008
) -> list[dict[str, Any]]:
    """Check latest closed 4H bar for each held directional altcoin short against ``stop_pct``."""
    entries = entry_state if isinstance(entry_state, dict) else {}
    triggers: list[dict[str, Any]] = []
    with localcontext(ACCOUNTING_CTX):
        for inst_id, qty in sorted(dir_alt_shorts.items()):
            if qty >= ZERO or not is_alt_swap(inst_id):
                continue
            ent = entries.get(inst_id) or {}
            entry_px = _d(ent.get("entry_px"))
            if entry_px <= ZERO:
                continue
            bars = closed_4h_bars.get(inst_id) or []
            if not bars:
                continue
            # Use the newest confirmed closed 4H bar.
            latest = max(bars, key=lambda b: int(b.get("open_time_ms") or 0))
            bar_ms = int(latest.get("open_time_ms") or 0)
            close_px = _d(latest.get("close"))
            if bar_ms <= 0 or close_px <= ZERO:
                continue
            if ent.get("last_stopped_bar_ms") is not None and int(ent["last_stopped_bar_ms"]) >= bar_ms:
                continue
            adverse_pct = ((close_px - entry_px) / entry_px) * HUNDRED
            if adverse_pct >= stop_pct:
                triggers.append(
                    {
                        "inst_id": inst_id,
                        "close_qty": abs(qty),
                        "entry_px": str(entry_px),
                        "close_px": str(close_px),
                        "bar_ms": bar_ms,
                        "adverse_pct": str(round(adverse_pct, 2)),
                        "stop_pct": str(stop_pct),
                    }
                )
    return triggers


def latest_closed_4h_boundary_ms(now_utc: datetime) -> int:
    """UTC epoch ms of the most recently closed 4H bar open timestamp."""
    now_ms = int(now_utc.timestamp() * 1000)
    return ((now_ms // FOUR_HOURS_MS) - 1) * FOUR_HOURS_MS
