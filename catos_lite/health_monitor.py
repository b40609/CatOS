"""Three-tier strategy/portfolio health monitor (2026-12-10 spec 2.1, post-1218 rollout).

Replaces the naive "6-month Sharpe < 0 stops strategy" rule (90-98% false-kill rate per w2-portfolio)
with a deterministic pure-Decimal four-state machine:
  - green      : 6M rolling return >= 0 (or insufficient history) and drawdown <= 1.5x baseline MDD
  - yellow     : 6M rolling return < 0 (alert/tag only; NEVER stops trading or shrinks size)
  - review_12m : 12M rolling return < 0 (review tag only; still keeps executing until human review)
  - red        : drawdown > 1.5x immutable baseline MDD (latched; blocks new risk, reductions stay open,
                 manual clear required — never auto-clears on rebound, restart, or midnight rollover)

The baseline MDD is written once when tracking starts (or explicitly reset on manual clear / baseline
re-anchor) and is never retroactively inflated.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext
from typing import Any

from .config import ACCOUNTING_CTX

D = Decimal
ZERO = D("0")
ONE = D("1")
HUNDRED = D("100")

HEALTH_MONITOR_KV = "health_monitor_v1"
ROLLING_6M_DAYS = 180
ROLLING_12M_DAYS = 365
DEFAULT_RED_MDD_FACTOR = D("1.5")
CLEAR_CONFIRM_TEXT = "解除紅燈煞車"

# Empirical baseline MDD anchors from 2026-12-06 robustness audit (1.0x) and catos_lite/config.py (2.0x-4.0x).
BASELINE_MDD_ANCHORS: tuple[tuple[Decimal, Decimal], ...] = (
    (D("1.0"), D("9.33")),
    (D("2.0"), D("22.83")),
    (D("3.0"), D("33.66")),
    (D("4.0"), D("43.21")),
)


def _d(val: Any, default: Decimal = ZERO) -> Decimal:
    try:
        if val is None or val == "":
            return default
        out = D(str(val))
        return out if out.is_finite() else default
    except (ArithmeticError, ValueError, TypeError):
        return default


def _parse_iso(ts: Any) -> datetime | None:
    if not ts:
        return None
    try:
        s = str(ts).strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    except (TypeError, ValueError):
        return None


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def estimate_baseline_mdd_pct(multiplier: Decimal) -> Decimal:
    """Return conservative baseline MDD % for a directional multiplier (linear interpolation between anchors)."""
    with localcontext(ACCOUNTING_CTX):
        m = max(D("0.5"), _d(multiplier, ONE))
        first_m, first_mdd = BASELINE_MDD_ANCHORS[0]
        if m <= first_m:
            return first_mdd
        for (m0, y0), (m1, y1) in zip(BASELINE_MDD_ANCHORS, BASELINE_MDD_ANCHORS[1:]):
            if m <= m1:
                ratio = (m - m0) / (m1 - m0)
                return round(y0 + ratio * (y1 - y0), 2)
        last_m, last_mdd = BASELINE_MDD_ANCHORS[-1]
        prev_m, prev_mdd = BASELINE_MDD_ANCHORS[-2]
        slope = (last_mdd - prev_mdd) / (last_m - prev_m)
        return min(D("95.00"), round(last_mdd + (m - last_m) * slope, 2))


def _rolling_return_pct(
    parsed_curve: list[tuple[datetime, Decimal]],
    *,
    current_equity: Decimal,
    now: datetime,
    days: int,
) -> Decimal | None:
    """Return % return over the trailing ``days`` window, or None when history does not reach back that far."""
    if not parsed_curve or current_equity <= ZERO:
        return None
    target_dt = now - timedelta(days=days)
    # Require the oldest point to be at or before target_dt (no fabricated partial-window rolling returns).
    if parsed_curve[0][0] > target_dt:
        return None
    ref_eq: Decimal | None = None
    for ts, eq in parsed_curve:
        if ts <= target_dt and eq > ZERO:
            ref_eq = eq
        elif ts > target_dt:
            break
    if ref_eq is None or ref_eq <= ZERO:
        return None
    with localcontext(ACCOUNTING_CTX):
        return round((current_equity - ref_eq) / ref_eq * HUNDRED, 2)


def compute_health_status(
    equity_curve: list[Any],
    *,
    current_equity: Decimal,
    existing_state: dict[str, Any] | None = None,
    multiplier: Decimal = D("1.5"),  # noqa: B008
    red_mdd_factor: Decimal = DEFAULT_RED_MDD_FACTOR,  # noqa: B008
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Evaluate portfolio health state cleanly (pure function, zero side effects)."""
    now = now_utc or datetime.now(UTC)
    prev = dict(existing_state) if isinstance(existing_state, dict) else {}

    with localcontext(ACCOUNTING_CTX):
        cur_eq = _d(current_equity, ZERO)
        # Immutable baseline MDD anchor once recorded (never loosened automatically).
        if prev.get("baseline_mdd_pct") not in (None, ""):
            baseline_mdd = _d(prev["baseline_mdd_pct"], estimate_baseline_mdd_pct(multiplier))
            baseline_set_at = str(prev.get("baseline_set_at") or _iso(now))
            baseline_mult = str(prev.get("baseline_multiplier") or multiplier)
        else:
            baseline_mdd = estimate_baseline_mdd_pct(multiplier)
            baseline_set_at = _iso(now)
            baseline_mult = str(multiplier)

        factor = _d(red_mdd_factor, DEFAULT_RED_MDD_FACTOR)
        red_line_pct = round(baseline_mdd * factor, 2)

        parsed: list[tuple[datetime, Decimal]] = []
        for item in equity_curve or []:
            if not isinstance(item, (list, tuple)) or len(item) < 2:
                continue
            dt = _parse_iso(item[0])
            eq = _d(item[1], ZERO)
            if dt is not None and eq > ZERO:
                parsed.append((dt, eq))
        parsed.sort(key=lambda pair: pair[0])

        # High-water mark is tracked from persisted HWM (never lowered without explicit manual clear)
        # and also respects post-clear epoch so a cleared post-drawdown anchor isn't immediately re-tripped
        # by pre-clear points.
        clear_epoch = _parse_iso(prev.get("hwm_epoch_at"))
        curve_for_hwm = [eq for ts, eq in parsed if clear_epoch is None or ts >= clear_epoch]
        prev_hwm = _d(prev.get("hwm_equity"), ZERO)
        hwm_candidates = [prev_hwm, cur_eq, *curve_for_hwm]
        hwm = max((v for v in hwm_candidates if v > ZERO), default=ZERO)
        dd_pct = round(((hwm - cur_eq) / hwm) * HUNDRED, 2) if (hwm > ZERO and cur_eq > ZERO) else ZERO
        if dd_pct < ZERO:
            dd_pct = ZERO

        ret_6m = _rolling_return_pct(parsed, current_equity=cur_eq, now=now, days=ROLLING_6M_DAYS)
        ret_12m = _rolling_return_pct(parsed, current_equity=cur_eq, now=now, days=ROLLING_12M_DAYS)

        prev_red_latched = bool(prev.get("red_latched", False))
        newly_red_latched = False
        if cur_eq > ZERO and hwm > ZERO and dd_pct > red_line_pct:
            red_latched = True
            if not prev_red_latched:
                newly_red_latched = True
        else:
            red_latched = prev_red_latched

        if red_latched:
            tier = "red"
            action = "block_new_risk"
            reason = (
                f"累積回撤 {dd_pct}% 已超過紅燈煞車線 {red_line_pct}%"
                f"（基線 MDD {baseline_mdd}% x {factor}），已鎖定停開新倉（減倉照常），須人工解除。"
                if cur_eq > ZERO and dd_pct > red_line_pct
                else f"紅燈煞車已鎖存（紅燈線 {red_line_pct}%，目前回撤 {dd_pct}%），須人工覆核解除。"
            )
        elif ret_12m is not None and ret_12m < ZERO:
            tier = "review_12m"
            action = "human_review_keep_running"
            reason = f"連續 12 個月滾動報酬 {ret_12m}% 為負，進入人工檢討期（維持執行，不自動停策略）。"
        elif ret_6m is not None and ret_6m < ZERO:
            tier = "yellow"
            action = "watch_only_keep_running"
            reason = f"6 個月滾動報酬 {ret_6m}% 為負，亮黃燈觀察（嚴禁自動停策略或縮倉）。"
        else:
            tier = "green"
            action = "normal"
            reason = "健康正常。"

        prev_tier = str(prev.get("tier") or "green")
        out: dict[str, Any] = {
            "tier": tier,
            "prev_tier": prev_tier,
            "tier_changed": tier != prev_tier,
            "action": action,
            "reason": reason,
            "block_increase": red_latched,
            "red_latched": red_latched,
            "newly_red_latched": newly_red_latched,
            "red_latched_at": (
                _iso(now) if newly_red_latched else prev.get("red_latched_at") if red_latched else None
            ),
            "baseline_mdd_pct": str(baseline_mdd),
            "baseline_multiplier": baseline_mult,
            "baseline_set_at": baseline_set_at,
            "red_mdd_factor": str(factor),
            "red_line_pct": str(red_line_pct),
            "hwm_equity": str(round(hwm, 2)),
            "hwm_epoch_at": prev.get("hwm_epoch_at"),
            "current_equity": str(round(cur_eq, 2)),
            "current_dd_pct": str(dd_pct),
            "rolling_6m_return_pct": str(ret_6m) if ret_6m is not None else None,
            "rolling_6m_known": ret_6m is not None,
            "rolling_12m_return_pct": str(ret_12m) if ret_12m is not None else None,
            "rolling_12m_known": ret_12m is not None,
            "updated_at": _iso(now),
            "cleared_at": prev.get("cleared_at"),
            "cleared_reason": prev.get("cleared_reason"),
            "clear_history": list(prev.get("clear_history") or [])[-20:],
        }
        return out


def clear_health_red_latch(
    existing_state: dict[str, Any] | None,
    *,
    current_equity: Decimal,
    multiplier: Decimal,
    reason: str,
    red_mdd_factor: Decimal = DEFAULT_RED_MDD_FACTOR,  # noqa: B008
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Manually clear a latched red health brake after operator review.

    Keeps the immutable ``baseline_mdd_pct`` record. When current drawdown is still above the red line,
    re-anchors ``hwm_equity`` to ``current_equity`` at ``hwm_epoch_at = now`` so the next 5-minute monitor
    does not immediately re-latch, while recording the full re-anchor event in ``clear_history``.
    """
    now = now_utc or datetime.now(UTC)
    prev = dict(existing_state) if isinstance(existing_state, dict) else {}
    cur_eq = _d(current_equity, ZERO)
    if cur_eq <= ZERO:
        raise ValueError("目前權益無效（<= 0），無法解除紅燈煞車。")
    clean_reason = (reason or "").strip()[:300]
    if not clean_reason:
        raise ValueError("請填寫解除紅燈煞車的原因。")

    baseline_mdd = (
        _d(prev["baseline_mdd_pct"], estimate_baseline_mdd_pct(multiplier))
        if prev.get("baseline_mdd_pct") not in (None, "")
        else estimate_baseline_mdd_pct(multiplier)
    )
    factor = _d(red_mdd_factor, DEFAULT_RED_MDD_FACTOR)
    red_line = round(baseline_mdd * factor, 2)
    old_hwm = _d(prev.get("hwm_equity"), cur_eq)
    with localcontext(ACCOUNTING_CTX):
        old_dd = round(((old_hwm - cur_eq) / old_hwm) * HUNDRED, 2) if old_hwm > ZERO else ZERO
    reanchored = old_dd > red_line

    history = list(prev.get("clear_history") or [])
    history.append(
        {
            "at": _iso(now),
            "reason": clean_reason,
            "equity_usdt": str(round(cur_eq, 2)),
            "prev_hwm_usdt": str(round(old_hwm, 2)),
            "prev_dd_pct": str(max(ZERO, old_dd)),
            "reanchored_hwm": reanchored,
        }
    )

    updated = dict(prev)
    updated["red_latched"] = False
    updated["newly_red_latched"] = False
    updated["red_latched_at"] = None
    updated["block_increase"] = False
    updated["tier"] = "green"
    updated["action"] = "normal"
    updated["reason"] = f"已由人工解除紅燈煞車（{clean_reason}）。"
    updated["baseline_mdd_pct"] = str(baseline_mdd)
    updated["red_mdd_factor"] = str(factor)
    updated["red_line_pct"] = str(red_line)
    if reanchored:
        updated["hwm_equity"] = str(round(cur_eq, 2))
        updated["hwm_epoch_at"] = _iso(now)
    updated["cleared_at"] = _iso(now)
    updated["cleared_reason"] = clean_reason
    updated["clear_history"] = history[-20:]
    updated["updated_at"] = _iso(now)
    return updated
