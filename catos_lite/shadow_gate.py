"""Registration gate for the shadow-follow ledger: FAIL blacklist, tier caps and frozen parameters.

Everything here runs before a slot is written. The name blacklist can only recognise names: a FAIL strategy
whose folder, strategy_id and label were all renamed is not detectable by string matching. The lineage lock
covers the other half: once a slot is killed, the same strategy cannot come back under another slot id.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from decimal import Decimal
import re
from typing import Any
import unicodedata

D = Decimal
ZERO = D("0")
HUNDRED = D("100")

WEAK_SINGLE_SLOT_MAX_ALLOC_PCT = D("5.0")
WEAK_TOTAL_MAX_ALLOC_PCT = D("15.0")
# The policy roster holds exactly one 5% adapter probe; probes must not become a second WEAK budget.
PROBE_SINGLE_SLOT_MAX_ALLOC_PCT = D("5.0")
PROBE_TOTAL_MAX_ALLOC_PCT = D("5.0")
# A pass_candidate slot is a standalone 10,000 U A/B account, not a share of the portfolio NAV.
PASS_CANDIDATE_MAX_ALLOC_PCT = D("100.0")
PASS_CANDIDATE_MAX_EQUITY_USDT = D("10000")
MIN_SLOT_EQUITY_USDT = D("100")
DEFAULT_BASE_NAV_USDT = D("64750")

# The tier follows from the strategy, so relabelling a WEAK strategy cannot buy a larger cap.
TIERS_BY_KIND: dict[str, tuple[str, ...]] = {
    "v2_4core_carver_idm": ("pass_candidate",),
    "v2_funding_panic_long": ("weak",),
    "crowding_short_only": ("weak",),
    "folder_adapter": ("weak", "probe"),
}

# Signal parameters registered on 2026-12-21; the follow window allows no tuning.
FROZEN_SIGNAL_PARAMS: dict[str, dict[str, Any]] = {
    "v2_funding_panic_long": {
        "lookback_days": 60,
        "z_entry": "1.75",
        "z_exit": "0.40",
        "max_hold_days": 7,
        "mode": "panic_long",
    },
    "crowding_short_only": {
        "top_short_k": 2,
        "min_daily_funding_rate": "0.0003",
        "alt_short_cap_pct": "8.0",
    },
}

# Permanent FAIL families from the 2,855-trial audit (never eligible for shadow follow). Patterns run against
# words split at case, digit and punctuation boundaries: "TOP3S2" -> "top 3 s 2", so "liquidity" is not "liq".
_FAIL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (family, re.compile(pattern))
    for family, pattern in (
        ("liq", r"\bliq\b"),
        ("ibs", r"\bibs"),
        ("top3-s1/s2", r"\btop 3\b.*\bs [12]\b"),
        ("vb_ma5", r"\bvb ?ma 5\b|\bvb\b.*\bhi ?range\b"),
        ("dip_basket", r"\bdips?\b.*\bbasket|\bdipbasket|\bbasket\b.*\bdips?\b|大跌買"),
        ("delisting_short", r"\bde ?list(ed|ing)?\b.*\bshort|\bshort\b.*\bde ?list|下架.*空"),
        ("listing_short", r"list(ed|ing)s?\b.*\bshort|\bshort\b.*\blist(ed|ing)|listingshort|上新幣.*空"),
        ("kol_distill", r"\bkol\b.*(\bdistill|蒸餾)|\bdistill\w*\b.*\bkol\b|\bkoldistill"),
    )
)
FAIL_BLACKLIST_TOKENS: tuple[str, ...] = tuple(family for family, _ in _FAIL_PATTERNS)


def normalize_name(text: str) -> str:
    folded = unicodedata.normalize("NFKC", str(text))
    folded = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", folded)
    return " ".join(re.findall(r"[a-z]+|[0-9]+|[^\W\d_a-z]+", folded.lower()))


def assert_not_fail_blacklisted(slot_id: str, label: str = "", *names: str) -> None:
    """Block permanently closed FAIL families by any name a slot carries (id, label, folder, strategy_id)."""
    hay = normalize_name(" ".join((slot_id, label, *names)))
    for family, pattern in _FAIL_PATTERNS:
        if pattern.search(hay):
            raise ValueError(
                f"策略 '{slot_id}' 命中 2,855 次審計 FAIL 永久結案黑名單（{family}），禁止進入跟跑或調參復活。"
            )


def frozen_params(kind: str, params: Mapping[str, Any]) -> dict[str, Any]:
    """Fill in the pre-registered signal parameters and reject any attempt to change them."""
    frozen = FROZEN_SIGNAL_PARAMS.get(kind, {})
    for key, want in frozen.items():
        if key in params and _canonical(params[key]) != _canonical(want):
            raise ValueError(f"{kind} 的參數已凍結：{key} 必須是 {want}（收到 {params[key]}）。")
    return {**frozen, **params}


def _canonical(value: Any) -> Any:
    try:
        return D(str(value))
    except ArithmeticError:
        return str(value)


def require_base_nav(base_nav_usdt: Decimal) -> Decimal:
    if not base_nav_usdt.is_finite() or base_nav_usdt <= ZERO:
        raise ValueError("base_nav_usdt 必須是大於 0 的有限數值。")
    return base_nav_usdt


def validate_allocation(
    *,
    strategy_kind: str,
    gate_tier: str,
    alloc_pct: Decimal,
    initial_equity_usdt: Decimal,
    base_nav_usdt: Decimal,
    other_running: Iterable[tuple[str, Decimal]],
) -> None:
    """Enforce tier eligibility and caps. ``other_running`` is ``(gate_tier, alloc_pct)`` of the other running slots."""
    allowed = TIERS_BY_KIND.get(strategy_kind)
    if allowed is None:
        raise ValueError(f"不支援的策略類型：{strategy_kind}")
    if gate_tier not in allowed:
        raise ValueError(f"{strategy_kind} 只能登記為 {'/'.join(allowed)}（收到 {gate_tier}）；FAIL 級嚴禁入選。")
    if not alloc_pct.is_finite() or alloc_pct <= ZERO:
        raise ValueError(f"資金占比必須大於 0（收到 {alloc_pct}）。")
    if not initial_equity_usdt.is_finite() or initial_equity_usdt < MIN_SLOT_EQUITY_USDT:
        raise ValueError(f"模擬盤影子帳戶初始本金不得低於 {MIN_SLOT_EQUITY_USDT} USDT。")
    nav = require_base_nav(base_nav_usdt)

    if gate_tier == "pass_candidate":
        if alloc_pct > PASS_CANDIDATE_MAX_ALLOC_PCT or initial_equity_usdt > PASS_CANDIDATE_MAX_EQUITY_USDT:
            raise ValueError(
                f"pass_candidate 是獨立 A/B 帳戶，上限 {PASS_CANDIDATE_MAX_ALLOC_PCT}%、"
                f"{PASS_CANDIDATE_MAX_EQUITY_USDT} U（收到 {alloc_pct}%、{initial_equity_usdt} U）。"
            )
        return

    single, total, name = (
        (WEAK_SINGLE_SLOT_MAX_ALLOC_PCT, WEAK_TOTAL_MAX_ALLOC_PCT, "WEAK")
        if gate_tier == "weak"
        else (PROBE_SINGLE_SLOT_MAX_ALLOC_PCT, PROBE_TOTAL_MAX_ALLOC_PCT, "probe")
    )
    if alloc_pct > single:
        raise ValueError(f"{name} 策略單一槽位資金占比上限為 {single}%（收到 {alloc_pct}%）。")
    used = sum((max(ZERO, pct) for tier, pct in other_running if tier == gate_tier), ZERO)
    if used + alloc_pct > total:
        raise ValueError(f"{name} 總資金占比上限為 {total}%（已用 {used}%，新申請 {alloc_pct}%）。")
    budget = nav * alloc_pct / HUNDRED
    if initial_equity_usdt > budget + D("0.01"):
        raise ValueError(
            f"初始本金 {initial_equity_usdt} U 超過 {alloc_pct}% × NAV {nav} U = {round(budget, 2)} U。"
        )


def lineage_keys(strategy_kind: str, params: Mapping[str, Any]) -> set[str]:
    """Identity of the strategy behind a slot, independent of slot id, label and parameters."""
    if strategy_kind != "folder_adapter":
        return {f"kind:{strategy_kind}"}
    keys = {
        "folder": params.get("folder"),
        "strategy_id": params.get("strategy_id"),
        "source": params.get("pinned_source_sha256"),
    }
    # folder and strategy_id share one namespace: either name coming back is the same strategy.
    return {("source:" if k == "source" else "name:") + str(v) for k, v in keys.items() if v}


def assert_lineage_not_killed(
    strategy_kind: str, params: Mapping[str, Any], killed: Iterable[tuple[str, str, Mapping[str, Any]]]
) -> None:
    """``killed`` is ``(slot_id, strategy_kind, params)`` of every killed slot in the ledger."""
    mine = lineage_keys(strategy_kind, params)
    for slot_id, kind, other in killed:
        if mine & lineage_keys(kind, other):
            raise ValueError(f"同一策略已在槽位 '{slot_id}' 被淘汰，不得換 slot_id 或改參數重新跟跑。")
