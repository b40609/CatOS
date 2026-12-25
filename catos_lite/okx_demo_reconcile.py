"""Ownership audit, ADL bill reconciliation, unresolved order recovery, and Demo account preflight."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal, localcontext
from pathlib import Path
from typing import Any

from .broker import AccountSnapshot, OrderResult, assert_mode_authorized, make_cl_ord_id
from .config import LitePortfolioConfig
from .okx_demo_client import OkxDemoBroker
from .okx_demo_store import DemoExecutionStore
from .okx_demo_types import (
    ACCOUNTING_CTX,
    ADL_SUBTYPE_SIDE,
    FILLS_CONFIRM_MIN_AGE_S,
    FILLS_PAGE_LIMIT,
    HUNDRED,
    ONE,
    ORDER_NOT_FOUND_CODE,
    PERMISSION_REJECT_CODE,
    SUBMITTING_NOT_FOUND_MIN_AGE_S,
    ZERO,
    D,
    DemoBrokerError,
    InstrumentSpec,
    OkxDemoApiError,
    _dec,
    _fmt_dec,
    _main_bot_lock_held,
    _next_run_key,
    _taipei_today,
    align_carry_pair_orders,
    resolve_main_bot_accounts_dir,
)
from .risk_gate import DemoEntryRiskGate
from .strategies import ALL_10_SWAPS, CARRY_3_COINS


def audit_demo_ownership(
    *,
    snap: AccountSnapshot,
    pending_orders: list[dict[str, Any]],
    algo_orders: list[dict[str, Any]],
    specs: dict[str, InstrumentSpec],
    store: DemoExecutionStore | None,
    owned_extra: dict[str, Decimal] | None = None,
) -> dict[str, Any]:
    """Strictly verify every open order, algo order, SWAP position & carry SPOT balance belongs to this engine.

    ``owned_extra`` (2026-12-07 Phase A, P1-3) adds verified-but-not-yet-recorded ADL reductions so a
    read-only preflight shows the same verdict a real run will reach after recording them.
    """
    with localcontext(ACCOUNTING_CTX):
        owned = dict(store.get_owned_positions_qty()) if store is not None else {}
        for k, v in (owned_extra or {}).items():
            owned[k] = owned.get(k, ZERO) + v
        blockers: list[str] = []
        swap_gap_blockers: list[str] = []
        foreign_orders: list[str] = []
        foreign_algos: list[str] = []
        foreign_swaps: list[str] = []
        foreign_spots: list[str] = []

        for p in pending_orders:
            cid = str(p.get("clOrdId", ""))
            iid = str(p.get("instId", ""))
            oid = str(p.get("ordId", ""))
            if store is None or not store.owns_order(cid):
                foreign_orders.append(f"{iid}:{cid or oid or 'unknown'}")
        if foreign_orders:
            blockers.append(
                f"偵測到帳戶內有非本組合引擎建立之未成交掛單（{', '.join(foreign_orders)}）；依 INVARIANTS 禁止接管或處置外部掛單。"
            )

        for a in algo_orders:
            iid = str(a.get("instId", ""))
            aid = str(a.get("algoId", ""))
            foreign_algos.append(f"{iid}:{aid or 'algo'}")
        if foreign_algos:
            blockers.append(
                f"偵測到帳戶內有未結條件委託／停損單（{', '.join(foreign_algos)}）；請確認沒有其他單幣 Bot 共用同一帳戶。"
            )

        swap_syms = sorted(
            {k for k in snap.positions_qty if k.endswith("-SWAP")}
            | {k for k in owned if k.endswith("-SWAP")}
        )
        for iid in swap_syms:
            act_q = snap.positions_qty.get(iid, ZERO)
            own_q = owned.get(iid, ZERO)
            spec = specs.get(iid)
            tol = (spec.lot_sz * spec.ct_val * D("0.01")) if spec is not None else D("1e-8")
            if abs(act_q - own_q) > tol:
                foreign_swaps.append(iid)
                msg = (
                    f"偵測到非本組合引擎歸屬或張數不符之永續部位 {iid}（帳戶實倉 {_fmt_dec(act_q)} vs 本引擎歸屬帳 {_fmt_dec(own_q)}）；"
                    "依 INVARIANTS 禁止自動歸因、接管或平掉外部倉位（請使用獨立模擬盤子帳戶或先停妥單幣 Bot）。"
                )
                blockers.append(msg)
                swap_gap_blockers.append(msg)

        for coin in CARRY_3_COINS:
            sp_id = f"{coin}-USDT"
            act_sp = snap.positions_qty.get(sp_id, ZERO)
            own_sp = max(ZERO, owned.get(sp_id, ZERO))
            spec = specs.get(sp_id)
            min_step = spec.min_sz if spec is not None else D("0.0001")
            if own_sp == ZERO and act_sp > ZERO:
                foreign_spots.append(sp_id)
                blockers.append(
                    f"偵測到帳戶內已有非本組合引擎買入之現貨餘額 {sp_id}（實倉 {_fmt_dec(act_sp)} vs 歸屬帳 0）；"
                    "依 INVARIANTS 禁止接管或賣出外部現貨。"
                )
            elif own_sp > ZERO and (
                act_sp > own_sp + max(min_step, own_sp * D("0.005"))
                or act_sp < own_sp * D("0.98") - min_step
            ):
                foreign_spots.append(sp_id)
                blockers.append(
                    f"偵測到現貨部位 {sp_id} 實倉與本引擎歸屬帳不符（實倉 {_fmt_dec(act_sp)} vs 歸屬帳 {_fmt_dec(own_sp)}），已阻斷自動調倉。"
                )

        return {
            "owned_positions": {k: _fmt_dec(v) for k, v in sorted(owned.items())},
            "foreign_orders": foreign_orders,
            "foreign_algos": foreign_algos,
            "foreign_swaps": foreign_swaps,
            "foreign_spots": foreign_spots,
            "blockers": blockers,
            "swap_gap_blockers": swap_gap_blockers,
        }


def sync_position_adjustments(
    broker: OkxDemoBroker,
    store: DemoExecutionStore | None,
    *,
    snap: AccountSnapshot,
    specs: dict[str, InstrumentSpec],
    record: bool,
    owned_base_extra: dict[str, Decimal] | None = None,
    position_starts_override: dict[str, int] | None = None,
) -> dict[str, Any]:
    """P1-3 (2026-12-07): reconcile OKX ADL bills (type=9) into the engine ledger, idempotently by billId.

    A new bill is accepted only when it explains the observed gap exactly: the engine holds the instrument,
    the exchange position is smaller in size on the same side (ADL only reduces), and
    ``owned + sum(new bills) == actual`` within 1% of a lot. Then each bill is recorded ``applied`` (it
    enters ``get_owned_positions_qty`` and later reduces the strategies' shares). When the ledger already
    equals the exchange (e.g. repaired by hand) the bills are recorded ``no_gap`` with no quantity effect.
    Anything else stays unexplained: nothing is recorded and the instrument keeps blocking as foreign.
    With ``record=False`` nothing is written; ``owned_extra`` previews what recording would add.

    2026-12-08 R1 B5/B11: a bill may only explain the gap of the position it can have hit. Bills older than
    the start of the current continuous holding (``position_starts_ms``) are ignored (never recorded), and
    the bill's own direction (``ADL_SUBTYPE_SIDE``) must be the one that shrinks our position; an unknown
    subType cannot be bound and explains nothing. When the bill read was truncated at its page cap and the
    oldest bill read is not older than the position start, the read cannot be proven complete for that
    instrument: nothing is applied and it stays isolated (``truncated`` entry, error event when recording).
    ``applied_rows`` lists the would-be ledger rows so a dry run can project them without writing.

    2026-12-08 R2-B2: ``owned_base_extra`` (dry runs) adds the projected fills of our unresolved orders that a
    real run would have recorded first, so the gap is measured against the same ownership a real run sees.
    """
    out: dict[str, Any] = {
        "applied": [], "no_gap": [], "unexplained": [], "owned_extra": {}, "error": None,
        "applied_rows": [], "truncated": False, "ignored_pre_position": [],
    }
    if store is None:
        return out
    try:
        bills = broker.get_position_adjustment_bills()
    except DemoBrokerError as exc:
        out["error"] = str(exc)[:300]
        return out
    truncated = bool(getattr(bills, "truncated", False))
    oldest_read = getattr(bills, "oldest_ts_ms", None)
    out["truncated"] = truncated
    known = store.known_adjustment_bill_ids()
    starts = position_starts_override if position_starts_override is not None else store.position_starts_ms()
    fresh: list[dict[str, Any]] = []
    for b in bills:
        if b["bill_id"] in known or not b["inst_id"].endswith("-SWAP"):
            continue
        start = starts.get(b["inst_id"])
        if start is not None and int(b.get("ts_ms") or 0) < start:
            out["ignored_pre_position"].append(b["bill_id"])
            continue
        fresh.append(b)
    with localcontext(ACCOUNTING_CTX):
        owned = store.get_owned_positions_qty()
        for k, v in (owned_base_extra or {}).items():
            owned[k] = owned.get(k, ZERO) + v
        if truncated:
            # Instruments with a gap whose lifetime the truncated read does not reach back to stay isolated,
            # even when no visible bill mentions them (the explaining bill may be on an unread page).
            for inst, own_q in sorted(owned.items()):
                if not inst.endswith("-SWAP"):
                    continue
                start = starts.get(inst)
                covered = oldest_read is not None and start is not None and oldest_read < start
                if covered:
                    continue
                act_q = snap.positions_qty.get(inst, ZERO)
                if act_q != own_q and not any(b["inst_id"] == inst for b in fresh):
                    out["unexplained"].append(
                        {"inst_id": inst, "bill_ids": [], "gap_base": _fmt_dec(act_q - own_q), "why": "adl_bills_truncated"}
                    )
        if not fresh:
            if record:
                for u in out["unexplained"]:
                    store.log_event(
                        "error",
                        f"OKX ADL 帳單讀取被截斷，無法證明已涵蓋 {u['inst_id']} 整段持倉，維持隔離該合約",
                        {"kind": "adl_truncated", **u},
                    )
            return out
        by_inst: dict[str, list[dict[str, Any]]] = {}
        for b in fresh:
            by_inst.setdefault(b["inst_id"], []).append(b)
        rows: list[dict[str, Any]] = []
        for inst, items in sorted(by_inst.items()):
            items.sort(key=lambda b: (b["ts_ms"], b["bill_id"]))
            spec = specs.get(inst)
            if spec is None:
                try:
                    spec = broker.get_spec(inst)
                except DemoBrokerError:
                    out["unexplained"].append({"inst_id": inst, "bill_ids": [b["bill_id"] for b in items], "why": "no_spec"})
                    continue
            ct_val = spec.ct_val if spec.inst_type == "SWAP" else ONE
            tol = spec.lot_sz * ct_val * D("0.01")
            act = snap.positions_qty.get(inst, ZERO)
            own = owned.get(inst, ZERO)
            gap = act - own
            base_each = [abs(_dec(b["sz"], ZERO)) * ct_val for b in items]
            if abs(gap) <= tol:
                for b, q in zip(items, base_each):
                    rows.append({**b, "side": "", "base_qty": _fmt_dec(q), "status": "no_gap", "raw": b})
                out["no_gap"].append({"inst_id": inst, "bill_ids": [b["bill_id"] for b in items]})
                continue
            reduces_only = own != ZERO and abs(act) < abs(own) and (act == ZERO or (act > ZERO) == (own > ZERO))
            side = "buy" if own < ZERO else "sell"
            total = sum(base_each, ZERO)
            signed_total = total if side == "buy" else -total
            start = starts.get(inst)
            covered = (not truncated) or (oldest_read is not None and start is not None and oldest_read < start)
            if not covered:
                out["unexplained"].append(
                    {
                        "inst_id": inst,
                        "bill_ids": [b["bill_id"] for b in items],
                        "gap_base": _fmt_dec(gap),
                        "bills_base": _fmt_dec(signed_total),
                        "why": "adl_bills_truncated",
                    }
                )
                continue
            bill_sides = {ADL_SUBTYPE_SIDE.get(str(b.get("sub_type") or "")) for b in items}
            if bill_sides != {side}:
                out["unexplained"].append(
                    {
                        "inst_id": inst,
                        "bill_ids": [b["bill_id"] for b in items],
                        "gap_base": _fmt_dec(gap),
                        "bills_base": _fmt_dec(signed_total),
                        "why": "adl_bill_direction_unbound",
                    }
                )
                continue
            if not reduces_only or total <= ZERO or abs(gap - signed_total) > tol:
                out["unexplained"].append(
                    {
                        "inst_id": inst,
                        "bill_ids": [b["bill_id"] for b in items],
                        "gap_base": _fmt_dec(gap),
                        "bills_base": _fmt_dec(signed_total),
                        "why": "gap_not_explained_by_adl_bills",
                    }
                )
                continue
            for b, q in zip(items, base_each):
                row = {**b, "side": side, "base_qty": _fmt_dec(q), "status": "applied", "raw": b}
                rows.append(row)
                out["applied_rows"].append({k: v for k, v in row.items() if k != "raw"})
            out["applied"].append(
                {"inst_id": inst, "side": side, "base_qty": _fmt_dec(total), "bill_ids": [b["bill_id"] for b in items]}
            )
            out["owned_extra"][inst] = signed_total
        if record and rows:
            store.record_external_adjustments(rows)
            for a in out["applied"]:
                store.log_event(
                    "error",
                    f"OKX 自動減倉（ADL）已對帳入帳：{a['inst_id']} {a['side']} {a['base_qty']}（帳單 {', '.join(a['bill_ids'])}）",
                    {"kind": "adl_reconciled", **a},
                )
            for g in out["no_gap"]:
                store.log_event(
                    "warn",
                    f"OKX ADL 帳單 {', '.join(g['bill_ids'])} 已記錄（{g['inst_id']} 歸屬帳與實倉本來就一致，不調整數量）",
                    {"kind": "adl_no_gap", **g},
                )
        if record:
            for u in out["unexplained"]:
                store.log_event(
                    "error",
                    (
                        f"OKX ADL 帳單讀取被截斷，無法證明已涵蓋 {u['inst_id']} 整段持倉，維持隔離該合約"
                        if u.get("why") == "adl_bills_truncated"
                        else f"OKX ADL 帳單無法解釋 {u['inst_id']} 的倉差，維持隔離該合約（不新開倉、不自動歸因）"
                    ),
                    {"kind": "adl_truncated" if u.get("why") == "adl_bills_truncated" else "adl_unexplained", **u},
                )
        if record:
            out["owned_extra"] = {}  # now part of store.get_owned_positions_qty()
    return out


def _is_order_not_found_error(exc: OkxDemoApiError) -> bool:
    """True when OKX answers HTTP 200 with 51603 ('Order does not exist') on GET /api/v5/trade/order."""
    return exc.http_status == 200 and ORDER_NOT_FOUND_CODE in (exc.code, exc.s_code, exc.outer_code)


def _resolve_not_found_order(
    broker: OkxDemoBroker,
    item: dict[str, str],
    *,
    min_age_s: float,
    not_found_reason: str,
    cancel_resting: bool = False,
    record: bool = True,
    canceled_out: list[OrderResult] | None = None,
) -> OrderResult | None:
    """RT-2 / P2-1: deterministically close out a SUBMITTING/UNKNOWN/LIVE order after OKX reports not-found.

    PARTIAL orders are intentionally excluded by callers so known partial fills on expired history are never
    auto-closed without operator review. Double-checks /trade/orders-pending and /trade/fills so an
    eventual-consistency lag on /trade/order can never drop a resting order or an already executed fill.
    Requires ``age_s >= min_age_s`` before declaring zero-fill cancelation (in-flight wire / fill propagation
    grace), without a 2-day upper ceiling because /trade/order itself answered HTTP 200 not-found rather than
    50013 busy.
    """
    iid = item["inst_id"]
    cid = item["cl_ord_id"]
    side = item.get("side", "")
    order_type = item.get("order_type", "")
    requested_qty = _dec(item.get("requested_qty"), ZERO)
    try:
        submitted = datetime.strptime(item.get("ts_utc", ""), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        age_s = (datetime.now(UTC) - submitted).total_seconds()
        with localcontext(ACCOUNTING_CTX):
            spec = broker.get_spec(iid)
            inst_type = "SWAP" if spec.inst_type == "SWAP" else "SPOT"
            pending = broker._request("GET", "/api/v5/trade/orders-pending", params={"instType": inst_type, "instId": iid})
            if any(str(p.get("clOrdId", "")) == cid for p in pending):
                if cancel_resting and record:
                    c_res = broker.cancel_order(inst_id=iid, cl_ord_id=cid)
                    if c_res.state in ("FILLED", "CANCELED", "REJECTED"):
                        if canceled_out is not None:
                            canceled_out.append(c_res)
                        return c_res
                return None
            if len(pending) >= FILLS_PAGE_LIMIT:
                return None
            fills = broker._request(
                "GET", "/api/v5/trade/fills", params={"instType": inst_type, "instId": iid, "limit": str(FILLS_PAGE_LIMIT)}
            )
            mine = [f for f in fills if str(f.get("clOrdId", "")) == cid]
            size = ZERO
            notional = ZERO
            fee_usdt = ZERO
            for f in mine:
                sz = _dec(f.get("fillSz"), ZERO)
                sz_base = sz * spec.ct_val if spec.inst_type == "SWAP" else sz
                px = _dec(f.get("fillPx"), ZERO)
                fee = abs(_dec(f.get("fee"), ZERO))
                fee_usdt += fee if str(f.get("feeCcy", "USDT")) == "USDT" else fee * px
                size += sz_base
                notional += sz_base * px
            avg_px = notional / size if size > ZERO else ZERO
            fill_side = str(mine[0].get("side", side)) if mine else side
            if requested_qty > ZERO and size >= requested_qty:
                return OrderResult(
                    cid, iid, fill_side, order_type, requested_qty, size, avg_px, round(fee_usdt, 6), "FILLED",
                    reason="confirmed_by_fills",
                )
            if age_s < min_age_s:
                return None
            if len(fills) >= FILLS_PAGE_LIMIT and item.get("state") in ("UNKNOWN", "LIVE"):
                return None
            return OrderResult(
                cid,
                iid,
                fill_side,
                order_type,
                requested_qty,
                size,
                avg_px,
                round(fee_usdt, 6),
                "CANCELED",
                reason="confirmed_by_fills_not_pending" if size > ZERO else not_found_reason,
            )
    except (DemoBrokerError, ValueError):
        return None


def _record_from_fills(
    broker: OkxDemoBroker,
    store: DemoExecutionStore,
    item: dict[str, str],
    *,
    record: bool = True,
    projected: list[OrderResult] | None = None,
) -> bool:
    """Resolve an UNKNOWN order from fills + pending list when the order query cannot answer; True if recorded.

    ``record=False`` (R2-B2 dry runs): the result goes to ``projected`` instead of the ledger."""
    if item.get("state") != "UNKNOWN":
        return False
    try:
        submitted = datetime.strptime(item.get("ts_utc", ""), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        age_s = (datetime.now(UTC) - submitted).total_seconds()
        res = broker.confirm_order_from_fills(
            inst_id=item["inst_id"],
            cl_ord_id=item["cl_ord_id"],
            side=item.get("side", ""),
            order_type=item.get("order_type", ""),
            requested_qty=_dec(item.get("requested_qty"), ZERO),
            age_s=age_s,
        )
    except (DemoBrokerError, ValueError):
        return False
    if res is None:
        return False
    if record:
        store.record_order(res)
    elif projected is not None:
        projected.append(res)
    return True


def reconcile_unresolved_demo_orders(
    broker: OkxDemoBroker,
    store: DemoExecutionStore | None,
    *,
    record: bool = True,
    projected: list[OrderResult] | None = None,
    cancel_resting: bool = False,
) -> list[str]:
    """Re-query any SUBMITTING/UNKNOWN/LIVE/PARTIAL own orders by clOrdId before ownership checks.

    2026-12-08 R2-B2: ``record=False`` (dry runs) runs the same OKX GETs and returns the same unresolved
    list, but writes nothing: every result a real run would record is appended to ``projected`` (project
    its fills with ``DemoExecutionStore.projected_fill_delta``).
    RT-1: ``cancel_resting=True`` (real rebalances) actively cancels any lingering LIVE/PARTIAL own order
    orphaned by an aborted earlier run and confirms its terminal state before trading."""
    if store is None:
        return []
    still_unresolved: list[str] = []

    def _rec(res: OrderResult) -> None:
        if record:
            store.record_order(res)
        elif projected is not None:
            projected.append(res)

    def _log_orphan_canceled(iid: str, cid: str, c_res: OrderResult, floor_qty: Decimal = ZERO) -> None:
        if not record:
            return
        eff_qty = max(floor_qty, c_res.filled_qty)
        with store._connect() as conn:
            row = conn.execute("SELECT filled_qty FROM demo_orders WHERE cl_ord_id = ?", (cid,)).fetchone()
            if row is not None:
                eff_qty = max(eff_qty, _dec(row["filled_qty"], ZERO))
        store.log_event(
            "warn",
            f"預檢自動撤銷殘留掛單：{iid}:{cid} -> {c_res.state}",
            {
                "kind": "orphan_order_canceled",
                "inst_id": iid,
                "cl_ord_id": cid,
                "terminal_state": c_res.state,
                "filled_qty": _fmt_dec(eff_qty),
            },
        )

    for item in store.get_unresolved_orders():
        cid = item["cl_ord_id"]
        iid = item["inst_id"]
        permission_rejected = item["state"] == "UNKNOWN" and str(item.get("reason") or "").startswith(
            f"ambiguous_submit:{PERMISSION_REJECT_CODE}:"
        )
        try:
            q_res = broker.get_order(inst_id=iid, cl_ord_id=cid)
        except OkxDemoApiError as exc:
            if permission_rejected and _is_order_not_found_error(exc):
                # OKX refused with 50124 and confirms the order does not exist (51603)
                _rec(
                    OrderResult(cid, iid, "", "", ZERO, ZERO, ZERO, ZERO, "REJECTED", reason=str(item["reason"]))
                )
                continue
            if _is_order_not_found_error(exc) and item["state"] in ("SUBMITTING", "UNKNOWN", "LIVE"):
                min_age = SUBMITTING_NOT_FOUND_MIN_AGE_S if item["state"] == "SUBMITTING" else FILLS_CONFIRM_MIN_AGE_S
                nf_reason = "intent_never_landed" if item["state"] == "SUBMITTING" else "not_pending_no_fills"
                canceled_out: list[OrderResult] = []
                resolved = _resolve_not_found_order(
                    broker,
                    item,
                    min_age_s=min_age,
                    not_found_reason=nf_reason,
                    cancel_resting=cancel_resting,
                    record=record,
                    canceled_out=canceled_out,
                )
                if resolved is not None:
                    _rec(resolved)
                    if canceled_out:
                        _log_orphan_canceled(iid, cid, resolved)
                    continue
                still_unresolved.append(f"{iid}:{cid}")
                continue
            if cancel_resting and record and item["state"] in ("LIVE", "PARTIAL"):
                c_res = broker.cancel_order(inst_id=iid, cl_ord_id=cid)
                if c_res.state in ("FILLED", "CANCELED", "REJECTED"):
                    _rec(c_res)
                    _log_orphan_canceled(iid, cid, c_res)
                    continue
            if _record_from_fills(broker, store, item, record=record, projected=projected):
                continue
            still_unresolved.append(f"{iid}:{cid}")
            continue
        except DemoBrokerError:
            if cancel_resting and record and item["state"] in ("LIVE", "PARTIAL"):
                c_res = broker.cancel_order(inst_id=iid, cl_ord_id=cid)
                if c_res.state in ("FILLED", "CANCELED", "REJECTED"):
                    _rec(c_res)
                    _log_orphan_canceled(iid, cid, c_res)
                    continue
            if _record_from_fills(broker, store, item, record=record, projected=projected):
                continue
            still_unresolved.append(f"{iid}:{cid}")
            continue
        if not isinstance(q_res, OrderResult) or not isinstance(q_res.state, str):
            still_unresolved.append(f"{iid}:{cid}({item['state']})")
            continue
        if q_res.reason == "order_not_found":
            if permission_rejected:
                # OKX refused with 50124 (no permission for this market) and has no record of the order
                _rec(
                    OrderResult(cid, iid, q_res.side, q_res.order_type, ZERO, ZERO, ZERO, ZERO, "REJECTED", reason=str(item["reason"]))
                )
                continue
            if item["state"] in ("SUBMITTING", "UNKNOWN", "LIVE"):
                # Keep 0s min_age for empty-list SUBMITTING (FakeOkxDemoSender / R2-B2 dry-run probe contract),
                # while enforcing FILLS_CONFIRM_MIN_AGE_S for UNKNOWN and LIVE.
                min_age = 0.0 if item["state"] == "SUBMITTING" else FILLS_CONFIRM_MIN_AGE_S
                nf_reason = "intent_never_landed" if item["state"] == "SUBMITTING" else "not_pending_no_fills"
                canceled_out_nf: list[OrderResult] = []
                resolved_nf = _resolve_not_found_order(
                    broker,
                    item,
                    min_age_s=min_age,
                    not_found_reason=nf_reason,
                    cancel_resting=cancel_resting,
                    record=record,
                    canceled_out=canceled_out_nf,
                )
                if resolved_nf is not None:
                    _rec(resolved_nf)
                    if canceled_out_nf:
                        _log_orphan_canceled(iid, cid, resolved_nf)
                    continue
                still_unresolved.append(f"{iid}:{cid}({item['state']})")
                continue
            if cancel_resting and record and item["state"] == "PARTIAL":
                c_res = broker.cancel_order(inst_id=iid, cl_ord_id=cid)
                if c_res.state in ("FILLED", "CANCELED", "REJECTED"):
                    _rec(c_res)
                    _log_orphan_canceled(iid, cid, c_res)
                    continue
            still_unresolved.append(f"{iid}:{cid}({item['state']})")
            continue
        _rec(q_res)
        if q_res.state not in ("FILLED", "CANCELED", "REJECTED"):
            if cancel_resting and record and q_res.state in ("LIVE", "PARTIAL"):
                c_res = broker.cancel_order(inst_id=iid, cl_ord_id=cid)
                if c_res.state in ("FILLED", "CANCELED", "REJECTED"):
                    _rec(c_res)
                    _log_orphan_canceled(iid, cid, c_res, floor_qty=q_res.filled_qty)
                    continue
            still_unresolved.append(f"{iid}:{cid}({q_res.state})")
    return still_unresolved


def _sum_qty_maps(*maps: dict[str, Decimal]) -> dict[str, Decimal]:
    out: dict[str, Decimal] = {}
    with localcontext(ACCOUNTING_CTX):
        for m in maps:
            for k, v in m.items():
                out[k] = out.get(k, ZERO) + v
    return {k: v for k, v in out.items() if v != ZERO}


def preflight_demo_account(
    broker: OkxDemoBroker,
    config: LitePortfolioConfig,
    *,
    store: DemoExecutionStore | None = None,
    main_bot_accounts_dir: Path | None = None,
    sync_adjustments: bool = False,
    dry_run: bool = False,
    cancel_resting: bool = False,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Read-mostly account preflight. ``sync_adjustments=True`` (real runs) records verified ADL bills;
    the read-only status view only previews them (``owned_extra``) and writes nothing new.

    2026-12-08 R2-B2: ``dry_run=True`` writes NOTHING (no ``demo_orders`` update, no revision bump, no ADL
    row, no event): our unresolved orders are re-queried the same way, but their would-be ledger updates
    are projected in memory (``projected_owned_delta``) and fed to the ADL gap check and the ownership
    audit, so the dry verdict equals the one a real run reaches after recording them."""
    with localcontext(ACCOUNTING_CTX):
        projected_orders: list[OrderResult] = []
        unresolved_own = reconcile_unresolved_demo_orders(
            broker,
            store,
            record=not dry_run,
            projected=projected_orders,
            cancel_resting=cancel_resting and not dry_run,
        )
        order_extra: dict[str, Decimal] = (
            store.projected_fill_delta(projected_orders) if dry_run and store is not None and projected_orders else {}
        )
        acct_cfg = broker.get_account_config()
        snap = broker.get_snapshot()
        pending = broker.get_pending_orders()
        algos = broker.get_pending_algo_orders()
        raw_pos = broker.get_raw_positions()
        specs = broker.load_instruments(list(ALL_10_SWAPS) + [f"{c}-USDT" for c in CARRY_3_COINS])
        bills = broker.get_funding_bills(limit=100, max_pages=3)
        projected_starts = (
            store.position_starts_ms(projected_orders=projected_orders)
            if dry_run and store is not None and projected_orders
            else None
        )
        adl = sync_position_adjustments(
            broker, store, snap=snap, specs=specs, record=sync_adjustments and not dry_run,
            owned_base_extra=order_extra or None,
            position_starts_override=projected_starts,
        )

        blockers: list[str] = []
        warnings: list[str] = []
        if adl.get("error"):
            warnings.append(f"讀不到 OKX ADL 帳單（{adl['error']}），本次無法自動對帳交易所端減倉。")

        # Hard isolation check against main single-coin Demo Bot account uid!
        uid_digest = str(acct_cfg.get("uid_digest", ""))
        if not uid_digest:
            blockers.append("OKX account/config 未回傳帳戶 uid，依 fail-closed 原則無法驗證子帳戶隔離，拒絕操作。")
        else:
            m_dir = resolve_main_bot_accounts_dir(main_bot_accounts_dir)
            if _main_bot_lock_held(m_dir / f"{uid_digest}.lock"):
                blockers.append(
                    "主線單幣模擬盤 Bot 正在這個 OKX Demo 帳戶上執行，兩套引擎不能同時用同一帳戶；請先在介面停止主線 Bot 再預檢。"
                )
            elif (m_dir / f"{uid_digest}.json").exists() or (m_dir / f"{uid_digest}.lock").exists():
                warnings.append(
                    "這個 OKX Demo 帳戶與主線單幣 Bot 共用（2026-12-03 測試用）。主線 Bot 目前沒在跑；組合有部位時重開主線 Bot，它會把組合部位視為陌生部位而禁止加倉。"
                )

        if unresolved_own:
            blockers.append(
                f"本組合引擎尚有未確認終態之委託（{', '.join(unresolved_own)}），為防重複下單已暫停新增調倉；請稍後重試預檢自動補查或於 OKX 確認。"
            )

        if acct_cfg["acctLv"] != "2":
            blockers.append(f"OKX 帳戶模式為 acctLv={acct_cfg['acctLv']}，CatOS-Lite 需要 acctLv=2（單幣種保證金模式）。")
        if acct_cfg["posMode"] != "net_mode":
            blockers.append(f"OKX 持倉模式為 {acct_cfg['posMode']}，須為單向持倉 net_mode。")
        if "withdraw" in acct_cfg["perm"].lower():
            blockers.append("偵測到金鑰含提幣權限（withdraw），依資安底線拒絕使用，請移除提幣權限。")
        if "trade" not in acct_cfg["perm"].lower():
            blockers.append(f"金鑰權限為 {acct_cfg['perm'] or '空'}，缺少交易權限 trade。")
        snap_known = bool(getattr(snap, "equity_known", True))
        if not snap_known:
            blockers.append("OKX account/balance 未回傳有效總權益（totalEq 缺失），依 fail-closed 原則拒絕下單。")
        elif snap.equity_usdt < D("100"):
            blockers.append(f"OKX Demo 帳戶總權益僅 {round(snap.equity_usdt, 2)} U（低於 100 U 最低運行門檻）。")

        for rp in raw_pos:
            if _dec(rp.get("pos"), ZERO) == ZERO:
                continue
            rp_iid = str(rp.get("instId", ""))
            rp_mgn = str(rp.get("mgnMode", "cross")).lower()
            rp_side = str(rp.get("posSide", "net")).lower()
            if config.td_mode == "cross" and rp_mgn not in ("cross", ""):
                blockers.append(f"偵測到非全倉模式部位 {rp_iid}（mgnMode={rp_mgn}），禁止在混有逐倉部位之帳戶調倉。")
            if rp_side not in ("net", ""):
                blockers.append(f"偵測到雙向持倉部位 {rp_iid}（posSide={rp_side}），本引擎僅支援單向 net_mode。")

        ownership = audit_demo_ownership(
            snap=snap,
            pending_orders=pending,
            algo_orders=algos,
            specs=specs,
            store=store,
            owned_extra=_sum_qty_maps(order_extra, adl.get("owned_extra") or {}) or None,
        )
        blockers.extend(ownership["blockers"])
        foreign_spots = ownership["foreign_spots"]
        foreign_swaps = ownership["foreign_swaps"]

        risk_preview = (
            store.peek_risk_state(
                snap.equity_usdt if snap_known else None,
                disaster_daily_loss_pct=config.disaster_daily_loss_pct,
                hard_daily_loss_pct=config.hard_daily_loss_pct,
                now_utc=now_utc,
            )
            if store is not None
            else {
                "taipei_day": _taipei_today(now_utc),
                "day_baseline_equity": snap.equity_usdt if snap_known else ZERO,
                "dd_pct": ZERO if snap_known else None,
                "disaster_latched": False,
                "hard_latched": False,
            }
        )

        feasibility: list[dict[str, Any]] = []
        carry_per_coin = (snap.equity_usdt * (config.carry_spot_pct / HUNDRED)) / D(max(1, len(config.carry_coins)))
        for coin in config.carry_coins:
            sp_id = f"{coin}-USDT"
            sw_id = f"{coin}-USDT-SWAP"
            if sp_id in specs and sw_id in specs and sp_id in snap.mark_prices and sw_id in snap.mark_prices:
                q_sp, q_sw, ok_pair, reason = align_carry_pair_orders(
                    specs[sp_id],
                    specs[sw_id],
                    target_notional_usdt=carry_per_coin,
                    spot_px=snap.mark_prices[sp_id],
                    swap_px=snap.mark_prices[sw_id],
                )
                feasibility.append(
                    {
                        "pair": f"{coin} 現貨+永續套利",
                        "target_usdt": str(round(carry_per_coin, 2)),
                        "spot_qty": _fmt_dec(q_sp.okx_sz),
                        "swap_contracts": _fmt_dec(q_sw.okx_sz),
                        "actual_notional_usdt": str(q_sw.notional_usdt),
                        "feasible": ok_pair,
                        "note": "可雙腿成對下單" if ok_pair else reason,
                    }
                )
                if not ok_pair:
                    warnings.append(f"{coin} 套利以目前權益 {round(snap.equity_usdt, 2)} U 無法滿足雙腿最小張數：{reason}")

        open_positions = [
            {
                "inst_id": iid,
                "base_qty": _fmt_dec(qty),
                "mark_px": str(round(snap.mark_prices.get(iid, ZERO), 4)),
                "notional_usdt": str(round(qty * snap.mark_prices.get(iid, ZERO), 2)),
            }
            for iid, qty in sorted(snap.positions_qty.items())
            if qty != ZERO
        ]

        gap_only = bool(ownership["foreign_swaps"]) and all(b in ownership["swap_gap_blockers"] for b in blockers)
        return {
            "ready_to_trade": len(blockers) == 0,
            "blockers": blockers,
            "warnings": warnings,
            # P1-3: True when the only blockers are unexplained SWAP position gaps -> a real run isolates
            # those instruments and runs reduce-only on the rest instead of freezing the whole book.
            "isolatable_position_gap": gap_only,
            "position_adjustments": {k: v for k, v in adl.items() if k != "owned_extra"},
            # R2-B2: dry runs only: fills of our unresolved orders a real run would record first (not written).
            "projected_owned_delta": {k: _fmt_dec(v) for k, v in order_extra.items()},
            "foreign_spots": foreign_spots,
            "foreign_swaps": foreign_swaps,
            "foreign_orders": ownership["foreign_orders"],
            "foreign_algos": ownership["foreign_algos"],
            "owned_positions": ownership["owned_positions"],
            "disaster_latched": bool(risk_preview["disaster_latched"]),
            "hard_latched": bool(risk_preview.get("hard_latched", False)),
            "taipei_day": risk_preview["taipei_day"],
            "day_baseline_equity_usdt": str(round(risk_preview["day_baseline_equity"], 2)),
            "account_config": acct_cfg,
            "equity_usdt": str(round(snap.equity_usdt, 2)),
            "equity_usdt_exact": _fmt_dec(snap.equity_usdt) if snap_known else "",
            "equity_known": snap_known,
            "usdt_avail": str(round(snap.cash_usdt, 2)),
            "open_positions_count": len(open_positions),
            "open_positions": open_positions,
            "pending_orders_count": len(pending),
            "pending_algo_orders_count": len(algos),
            "raw_swap_positions_count": sum(1 for r in raw_pos if _dec(r.get("pos"), ZERO) != ZERO),
            "carry_feasibility": feasibility,
            "recent_funding_bills": bills[:30],
            "all_fetched_funding_bills": bills,
            "checked_at_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }


def run_demo_min_roundtrip_test(
    broker: OkxDemoBroker,
    store: DemoExecutionStore,
    *,
    inst_id: str = "DOGE-USDT-SWAP",
    kill_switch_path: Path | None = None,
    main_bot_accounts_dir: Path | None = None,
    config: LitePortfolioConfig | None = None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    assert_mode_authorized(broker.mode)
    eff_cfg = config if config is not None else LitePortfolioConfig()
    run_key = _next_run_key("rt")
    health_state = store.kv_get("health_monitor_v1") or {}
    extra_blocks: tuple[str, ...] = (
        ("health_red_latched",) if isinstance(health_state, dict) and bool(health_state.get("red_latched", False)) else ()
    )
    gate = DemoEntryRiskGate(
        store=store,
        config=eff_cfg,
        kill_switch_path=kill_switch_path,
        dry_run=False,
        now_utc=now_utc,
        run_key=run_key,
        extra_block_reasons=extra_blocks,
    )
    pre_dec = gate.check(stage="roundtrip_pre")
    if pre_dec.kill_switch_engaged:
        raise DemoBrokerError("偵測到外部共用總開關已觸發，拒絕執行 Demo 實機測試單。")
    if not pre_dec.allow_increase:
        raise DemoBrokerError(f"風控關卡已鎖定禁止新增曝險（{', '.join(pre_dec.reasons)}），拒絕執行 Demo 實機測試單。")

    broker.bind_store(store)
    pf = preflight_demo_account(
        broker, eff_cfg, store=store, main_bot_accounts_dir=main_bot_accounts_dir,
        # R2-B3: the connectivity test never records ADL (it cannot split the strategies' shares); the
        # ADL stays a previewed ``owned_extra`` here and is recorded + split by the next real rebalance.
        sync_adjustments=False,
        now_utc=now_utc,
    )
    pf_known = bool(pf.get("equity_known", True))
    pf_eq = _dec(pf.get("equity_usdt_exact") or pf.get("equity_usdt"), ZERO) if pf_known else None
    pf_dec = gate.check(pf_eq, equity_known=pf_known, stage="roundtrip_preflight")
    if not pf_dec.allow_increase:
        raise DemoBrokerError(f"最新權益觸及風控關卡（{', '.join(pf_dec.reasons)}），已鎖定並拒絕送出測試開倉單。")
    if not pf["ready_to_trade"]:
        raise DemoBrokerError("OKX Demo 帳戶預檢未過，拒絕送出測試單：" + "；".join(pf["blockers"]))

    spec = broker.get_spec(inst_id)
    bbo = broker.get_bbo(inst_id)
    min_base_qty = spec.min_sz * spec.ct_val if spec.inst_type == "SWAP" else spec.min_sz

    cl_open = make_cl_ord_id("dmo", inst_id, run_key, "open")
    open_res = broker.place_market(inst_id=inst_id, side="buy", qty=min_base_qty, cl_ord_id=cl_open, reduce_only=False)
    store.record_order(open_res)
    if open_res.state != "FILLED" or open_res.filled_qty <= ZERO:
        store.log_event("error", f"Demo 最小實機開倉失敗（{inst_id}）", {"state": open_res.state, "reason": open_res.reason})
        raise DemoBrokerError(f"Demo 最小開倉未完全成交：{open_res.state} ({open_res.reason})")

    try:
        snap_mid, _ = gate.check_live(broker, stage="roundtrip_after_open")
        mid_pos = snap_mid.positions_qty.get(inst_id, ZERO)
    finally:
        # Even a failed observation must not strand the confirmed test fill.
        close_res = broker.place_market(
            inst_id=inst_id, side="sell", qty=open_res.filled_qty,
            cl_ord_id=make_cl_ord_id("dmc", inst_id, run_key, "close"),
            reduce_only=(spec.inst_type == "SWAP"),
        )
        store.record_order(close_res)
    snap_after, _ = gate.check_live(broker, stage="roundtrip_post")
    after_pos = snap_after.positions_qty.get(inst_id, ZERO)

    ok = close_res.state == "FILLED" and after_pos == ZERO
    store.log_event(
        "info" if ok else "error",
        f"OKX Demo 最小單開平實機驗證（{inst_id}：開 {open_res.filled_qty} → 平 {close_res.filled_qty} → 餘倉 {after_pos}）",
        {
            "open_cl_ord_id": open_res.cl_ord_id,
            "close_cl_ord_id": close_res.cl_ord_id,
            "open_px": str(open_res.avg_fill_px),
            "close_px": str(close_res.avg_fill_px),
            "mid_pos": str(mid_pos),
            "after_pos": str(after_pos),
        },
    )
    return {
        "ok": ok,
        "inst_id": inst_id,
        "bbo_mid": str(bbo.mid),
        "open_order": {
            "cl_ord_id": open_res.cl_ord_id,
            "filled_qty": str(open_res.filled_qty),
            "avg_px": str(open_res.avg_fill_px),
            "fee_usdt": str(open_res.fee_usdt),
            "state": open_res.state,
            "tag": open_res.tag,
        },
        "close_order": {
            "cl_ord_id": close_res.cl_ord_id,
            "filled_qty": str(close_res.filled_qty),
            "avg_px": str(close_res.avg_fill_px),
            "fee_usdt": str(close_res.fee_usdt),
            "state": close_res.state,
            "tag": close_res.tag,
        },
        "mid_position_base": str(mid_pos),
        "final_position_base": str(after_pos),
        "final_equity_usdt": str(round(snap_after.equity_usdt, 2)),
    }


def record_flatten_snapshot(
    max_seen: dict[str, Decimal],
    *,
    owned_before: dict[str, Decimal],
    confirmed_delta: dict[str, Decimal],
    snap: AccountSnapshot | None,
    foreign: dict[str, Decimal] | None = None,
) -> None:
    """Update per-instrument max pre-flatten equivalent qty seen across every snapshot in the run."""
    if snap is None:
        return
    with localcontext(ACCOUNTING_CTX):
        for iid, own0 in owned_before.items():
            if own0 == ZERO:
                continue
            act = snap.positions_qty.get(iid, ZERO)
            if act == ZERO:
                continue
            own_cur = own0 + confirmed_delta.get(iid, ZERO)
            if own_cur == ZERO or (own_cur > ZERO) != (own0 > ZERO):
                continue
            f_q = (foreign or {}).get(iid, ZERO)
            vis_cur = (act - f_q) if (foreign is not None and f_q != ZERO) else act
            if vis_cur == ZERO or (vis_cur > ZERO) != (own0 > ZERO):
                continue
            equiv0 = min(vis_cur, own_cur, key=abs) - confirmed_delta.get(iid, ZERO)
            if (equiv0 > ZERO) == (own0 > ZERO) and abs(equiv0) > abs(max_seen.get(iid, ZERO)):
                max_seen[iid] = min(equiv0, own0, key=abs)


def reconcile_flatten_remaining(
    *,
    owned_before: dict[str, Decimal],
    owned_after: dict[str, Decimal],
    visible_before: dict[str, Decimal],
    foreign: dict[str, Decimal],
    confirmed_delta: dict[str, Decimal],
    snap_after: AccountSnapshot,
    pre_equity_known: bool = True,
    hedge_spot_held: dict[str, str] | None = None,
    unresolved: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, str], list[str], str | None]:
    """Single source of truth for post-flatten remaining owned positions and halt status."""
    rem_owned: dict[str, str] = {}
    with localcontext(ACCOUNTING_CTX):
        for iid in sorted(set(owned_before) | set(owned_after)):
            act_after = snap_after.positions_qty.get(iid, ZERO)
            own_after = owned_after.get(iid, ZERO)
            f_q = foreign.get(iid, ZERO)
            actual_rem = (act_after - f_q) if act_after != ZERO else ZERO
            if actual_rem == ZERO and act_after != ZERO and own_after != ZERO and (act_after > ZERO) == (own_after > ZERO):
                actual_rem = min(act_after, own_after, key=abs)
            vis_rem = visible_before.get(iid, ZERO) + confirmed_delta.get(iid, ZERO)
            if actual_rem != ZERO:
                rem_owned[iid] = _fmt_dec(actual_rem)
            elif vis_rem != ZERO:
                rem_owned[iid] = _fmt_dec(vis_rem)
        for sp_sym in hedge_spot_held or ():
            sw_sym = f"{sp_sym}-SWAP"
            if sw_sym not in rem_owned and owned_after.get(sw_sym, ZERO) < ZERO:
                rem_owned[sw_sym] = _fmt_dec(owned_after[sw_sym])
    extra_stuck = set()
    if not pre_equity_known or not getattr(snap_after, "equity_known", True):
        extra_stuck.add("snapshot_incomplete")
    stuck = sorted(set(rem_owned) | {u["inst_id"] for u in (unresolved or ())} | extra_stuck)
    halt_reason = "flatten_incomplete:" + ",".join(stuck) if stuck else None
    return rem_owned, stuck, halt_reason


def finalize_flatten_remaining(
    broker: OkxDemoBroker,
    store: DemoExecutionStore,
    *,
    owned_before: dict[str, Decimal],
    visible_before: dict[str, Decimal],
    foreign: dict[str, Decimal],
    confirmed_delta: dict[str, Decimal],
    snap_after: AccountSnapshot,
    pre_equity_known: bool,
    hedge_spot_held: dict[str, str],
    unresolved_before: list[dict[str, Any]],
    empty_confirm_reads: int = 2,
) -> tuple[AccountSnapshot, dict[str, str], list[str], str | None]:
    """Evaluate remaining positions and require consecutive empty confirmations when ledger still has residue."""
    owned_after = store.get_owned_positions_qty()
    cur_snap = snap_after
    for attempt in range(empty_confirm_reads + 1):
        if attempt > 0:
            cur_snap = broker.get_snapshot()
        record_flatten_snapshot(
            visible_before, owned_before=owned_before, confirmed_delta=confirmed_delta, snap=cur_snap, foreign=foreign,
        )
        rem_owned, stuck, halt_reason = reconcile_flatten_remaining(
            owned_before=owned_before, owned_after=owned_after, visible_before=visible_before, foreign=foreign,
            confirmed_delta=confirmed_delta, snap_after=cur_snap, pre_equity_known=pre_equity_known,
            hedge_spot_held=hedge_spot_held, unresolved=unresolved_before + store.get_unresolved_orders(),
        )
        if stuck or not owned_after:
            break
    return cur_snap, rem_owned, stuck, halt_reason


def reverify_flatten_with_snapshot(
    fl: dict[str, Any],
    *,
    snap_after: AccountSnapshot,
    store: DemoExecutionStore,
    audit: dict[str, Any],
) -> None:
    """Monotonically re-verify a flatten result against a newer snapshot using the shared remaining check."""
    if not audit:
        return
    vis_copy = dict(audit["visible_before"])
    record_flatten_snapshot(
        vis_copy, owned_before=audit["owned_before"], confirmed_delta=audit["confirmed_delta"],
        snap=snap_after, foreign=audit["foreign"],
    )
    rem_final, stuck_final, _ = reconcile_flatten_remaining(
        owned_before=audit["owned_before"],
        owned_after=store.get_owned_positions_qty(),
        visible_before=vis_copy,
        foreign=audit["foreign"],
        confirmed_delta=audit["confirmed_delta"],
        snap_after=snap_after,
        pre_equity_known=bool(audit.get("pre_equity_known", True)),
        hedge_spot_held=fl.get("hedge_spot_held"),
        unresolved=list(audit.get("unresolved_before") or ()) + store.get_unresolved_orders(),
    )
    prev_rem = dict(fl.get("remaining_positions") or {})
    merged_rem = {**prev_rem, **rem_final}
    fl["remaining_positions"] = merged_rem
    fl["equity_after_usdt"] = str(round(snap_after.equity_usdt, 2))
    if not stuck_final:
        return
    was_ok = bool(fl.get("ok"))
    fl["ok"] = False
    prev_hr = str(fl.get("halt_reason") or "")
    if not prev_hr or prev_hr.startswith("flatten_incomplete:"):
        prev_stuck = prev_hr.removeprefix("flatten_incomplete:").split(",") if prev_hr else []
        all_stuck = sorted({s for s in prev_stuck if s} | set(stuck_final))
        fl["halt_reason"] = "flatten_incomplete:" + ",".join(all_stuck)
    if was_ok:
        store.log_event(
            "error",
            f"OKX Demo 平倉複核發現剩餘部位（{', '.join(stuck_final)}）",
            {"kind": "flatten_incomplete", "reason": fl.get("reason"), "remaining_owned": merged_rem},
        )
