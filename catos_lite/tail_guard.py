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


def _parse_iso_ms(ts: Any) -> int | None:
    if not ts:
        return None
    try:
        s = str(ts).strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return int(dt.timestamp() * 1000)
    except (TypeError, ValueError):
        return None


def is_valid_instrument_spec(spec: Any | None) -> bool:
    """True only when instrument spec exists and carries an explicit non-empty ``state`` (F06)."""
    if spec is None:
        return False
    return bool(str(getattr(spec, "state", "") or "").strip())


def is_valid_funding_info(funding_info: dict[str, Any] | None) -> bool:
    """True only when funding-rate response contains usable interval and rate fields."""
    if not isinstance(funding_info, dict):
        return False
    iv_raw = funding_info.get("interval_hours")
    rp_raw = funding_info.get("funding_rate_pct")
    if iv_raw in (None, "") or rp_raw in (None, ""):
        return False
    return _d(iv_raw, ZERO) > ZERO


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
    """Maintain persisted entry reference prices for held directional altcoin shorts.

    Provisional mark-price seeds are ALWAYS upgraded once a trustworthy exchange ``avg_px`` arrives
    (preserving ``opened_at`` when position size is unchanged), and size changes refresh ``entry_px``
    from ``avg_px``. Missing ``avg_px`` is explicitly marked ``is_provisional=True`` / ``degraded=True``.
    """
    now_s = _iso(now_utc or datetime.now(UTC))
    prev = existing if isinstance(existing, dict) else {}
    out: dict[str, dict[str, Any]] = {}
    for inst_id, qty in sorted(dir_alt_shorts.items()):
        if qty >= ZERO:
            continue
        cur = prev.get(inst_id)
        avg_px = _d(avg_prices.get(inst_id))
        mark_px = _d(mark_prices.get(inst_id))
        if isinstance(cur, dict) and _d(cur.get("entry_px")) > ZERO:
            rec = dict(cur)
            prev_src = str(cur.get("source") or "")
            prev_qty = _d(cur.get("qty"))
            qty_changed = prev_qty != qty
            is_prov = bool(cur.get("is_provisional")) or prev_src == "seeded_from_mark_px"
            if avg_px > ZERO and (is_prov or qty_changed):
                rec["entry_px"] = str(avg_px)
                rec["source"] = "seeded_from_avg_px"
                rec["is_provisional"] = False
                rec["degraded"] = False
            elif avg_px <= ZERO and (is_prov or qty_changed):
                # F08: quantity changed while avg_px is temporarily missing -> mark provisional until avg_px recovers.
                rec["is_provisional"] = True
                rec["degraded"] = True
            else:
                rec.setdefault("is_provisional", False)
                rec.setdefault("degraded", False)
            rec["qty"] = str(qty)
            rec["updated_at"] = now_s
            out[inst_id] = rec
            continue
        if avg_px > ZERO:
            ref_px, source, is_prov = avg_px, "seeded_from_avg_px", False
        elif mark_px > ZERO:
            ref_px, source, is_prov = mark_px, "seeded_from_mark_px", True
        else:
            continue
        out[inst_id] = {
            "entry_px": str(ref_px),
            "source": source,
            "is_provisional": is_prov,
            "degraded": is_prov,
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
    expected_boundary_ms: int | None = None,
) -> list[dict[str, Any]]:
    """Check latest eligible closed 4H bar for each held directional altcoin short against ``stop_pct``.

    A bar whose close timestamp (``open_time_ms + 4H``) is at or before the position's ``opened_at``
    is ignored so a newly opened short is never stopped out by a candle that closed prior to entry.
    """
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
            opened_ms = _parse_iso_ms(ent.get("opened_at"))
            bars = closed_4h_bars.get(inst_id) or []
            if not bars:
                continue
            eligible: list[dict[str, Any]] = []
            for b in bars:
                bar_ms = int(b.get("open_time_ms") or 0)
                close_px = _d(b.get("close"))
                if bar_ms <= 0 or close_px <= ZERO:
                    continue
                if expected_boundary_ms is not None and bar_ms != expected_boundary_ms:
                    continue
                if opened_ms is not None and (bar_ms + FOUR_HOURS_MS) <= opened_ms:
                    continue
                eligible.append(b)
            if not eligible:
                continue
            latest = max(eligible, key=lambda b: int(b.get("open_time_ms") or 0))
            bar_ms = int(latest.get("open_time_ms") or 0)
            close_px = _d(latest.get("close"))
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


def parse_funding_rate_info(inst_id: str, rows: list[dict[str, Any]] | None, *, dec_fn: Any = _d) -> dict[str, Any]:
    """Parse OKX GET /api/v5/public/funding-rate payload into rate % and settlement interval hours."""
    if not rows:
        return {"inst_id": inst_id, "funding_rate_pct": None, "interval_hours": None}
    r = rows[0]
    raw_rate = dec_fn(r.get("fundingRate"), ZERO) if r.get("fundingRate") not in (None, "") else None
    ft = int(r.get("fundingTime") or 0)
    nft = int(r.get("nextFundingTime") or 0)
    interval_h: Decimal | None = None
    if ft > 0 and nft > ft:
        with localcontext(ACCOUNTING_CTX):
            interval_h = round(D(nft - ft) / D("3600000"), 2)
    with localcontext(ACCOUNTING_CTX):
        rate_pct = round(raw_rate * HUNDRED, 6) if raw_rate is not None else None
    return {
        "inst_id": inst_id,
        "funding_rate_pct": str(rate_pct) if rate_pct is not None else None,
        "funding_time_ms": ft or None,
        "next_funding_time_ms": nft or None,
        "interval_hours": str(interval_h) if interval_h is not None else None,
    }


def parse_closed_4h_bars(rows: list[Any] | None, *, dec_fn: Any = _d) -> list[dict[str, Any]]:
    """Parse OKX GET /api/v5/market/candles (4H) keeping strictly confirmed closed bars (confirm == '1')."""
    out: list[dict[str, Any]] = []
    for r in rows or []:
        if not r or len(r) < 9 or str(r[8]) != "1":
            continue
        out.append(
            {
                "open_time_ms": int(r[0]),
                "open": str(dec_fn(r[1])),
                "high": str(dec_fn(r[2])),
                "low": str(dec_fn(r[3])),
                "close": str(dec_fn(r[4])),
            }
        )
    out.sort(key=lambda b: b["open_time_ms"])
    return out


TERMINAL_ORDER_STATES: frozenset[str] = frozenset({"FILLED", "CANCELED", "REJECTED"})


def live_check_tail_restrictions(
    broker: Any,
    store: Any,
    *,
    specs: dict[str, Any],
    alt_short_candidates: set[str],
    blocked_short_insts: set[str],
    alt_short_cap_info: dict[str, Any],
    neg_funding_alert_pct: Decimal,
    dry_run: bool,
    err_types: tuple[type[BaseException], ...],
) -> None:
    """Live-check TAIL_RESTRICTED on candidate new altcoin shorts and previously restricted altcoins."""
    prev_tg = store.kv_get(TAIL_GUARD_STATUS_KV) or {}
    prev_tg_reasons: dict[str, list[str]] = (
        {str(k): list(v) for k, v in (prev_tg.get("restricted_reasons") or {}).items() if is_alt_swap(str(k)) and v}
        if isinstance(prev_tg, dict)
        else {}
    )
    live_check_insts = sorted(alt_short_candidates | set(prev_tg_reasons))
    if not live_check_insts or not callable(getattr(broker, "get_funding_rate_info", None)):
        return
    new_tg_reasons: dict[str, list[str]] = {}
    stale_tg_insts: list[str] = []
    tg_check_errors: dict[str, str] = {}
    for iid in live_check_insts:
        spec = specs.get(iid)
        finfo: dict[str, Any] | None = None
        err_msg: str | None = None
        try:
            finfo = broker.get_funding_rate_info(iid)
        except err_types as exc:
            err_msg = str(exc) or type(exc).__name__
        is_res, r_list = check_instrument_tail_restriction(
            iid, spec, finfo, neg_funding_alert_pct=neg_funding_alert_pct
        )
        valid_clear = (
            is_valid_instrument_spec(spec)
            and err_msg is None
            and is_valid_funding_info(finfo)
            and not is_res
        )
        if is_res:
            new_tg_reasons[iid] = r_list
            blocked_short_insts.add(iid)
        elif valid_clear:
            blocked_short_insts.discard(iid)
        else:
            if iid in prev_tg_reasons:
                new_tg_reasons[iid] = list(prev_tg_reasons[iid])
                stale_tg_insts.append(iid)
                blocked_short_insts.add(iid)
            if iid in alt_short_candidates:
                tg_check_errors[iid] = err_msg or "missing_spec_or_funding_fields"
                blocked_short_insts.add(iid)
    blocked_short_insts.update(alt_short_cap_info.get("breach_insts") or ())
    if new_tg_reasons:
        alt_short_cap_info["tail_restricted_live"] = new_tg_reasons
    if tg_check_errors:
        alt_short_cap_info["tail_check_errors"] = tg_check_errors
    if stale_tg_insts:
        alt_short_cap_info["tail_stale_restricted"] = stale_tg_insts
    if not dry_run and (new_tg_reasons != prev_tg_reasons or stale_tg_insts or tg_check_errors):
        merged_tg = dict(prev_tg) if isinstance(prev_tg, dict) else {}
        merged_tg["restricted_insts"] = sorted(new_tg_reasons)
        merged_tg["restricted_reasons"] = new_tg_reasons
        if stale_tg_insts:
            merged_tg["stale_insts"] = stale_tg_insts
        else:
            merged_tg.pop("stale_insts", None)
        if tg_check_errors:
            merged_tg["check_errors"] = tg_check_errors
        else:
            merged_tg.pop("check_errors", None)
        store.kv_set(TAIL_GUARD_STATUS_KV, merged_tg)


def collect_incomplete_cap_reduces(
    planned_orders: list[Any],
    executed_orders: list[Any],
    *,
    forced: frozenset[str],
    specs: dict[str, Any],
    after_marks: dict[str, Decimal],
    fallback_marks: dict[str, Decimal],
    quantize_fn: Any,
) -> list[str]:
    """Verify every required cap reduction reached a terminal state and filled its quantized tradable qty."""
    seen_exec: dict[str, tuple[str, str, Decimal, str]] = {}
    for o in executed_orders:
        prev_row = seen_exec.get(o.cl_ord_id)
        eff_fq = max(prev_row[2], o.filled_qty) if prev_row is not None else o.filled_qty
        seen_exec[o.cl_ord_id] = (o.inst_id, o.side, eff_fq, o.state)
    filled_by_inst_side: dict[tuple[str, str], Decimal] = {}
    non_terminal_insts: set[str] = set()
    for iid, side, fq, st in seen_exec.values():
        filled_by_inst_side[(iid, side)] = filled_by_inst_side.get((iid, side), ZERO) + fq
        if st not in TERMINAL_ORDER_STATES:
            non_terminal_insts.add(iid)
    failed: list[str] = []
    for po in planned_orders:
        if not po.is_reduce or po.inst_id not in forced:
            continue
        filled = filled_by_inst_side.get((po.inst_id, po.side), ZERO)
        spec = specs.get(po.inst_id)
        if spec is not None:
            px_ref = after_marks.get(po.inst_id) or fallback_marks.get(po.inst_id) or ONE
            q_exp = quantize_fn(spec, po.qty, px_ref)
            expected_qty = q_exp.base_qty if q_exp.feasible else ZERO
            step = spec.lot_sz * spec.ct_val if spec.inst_type == "SWAP" else spec.lot_sz
            tol_qty = max(D("1e-12"), step * D("0.01"))
        else:
            expected_qty = po.qty
            tol_qty = D("1e-8")
        if po.inst_id in non_terminal_insts or (filled + tol_qty) < expected_qty:
            failed.append(f"{po.inst_id}:reduce_incomplete({round(filled, 8)}/{round(expected_qty, 8)})")
    return failed
