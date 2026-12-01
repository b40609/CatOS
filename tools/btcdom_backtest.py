"""Offline multi-asset Decimal backtest engine for BTCDOM synthetic replication & 5-axis optimization.

Strictly uses Python standard library + Decimal (FloatOperation trapped in accounting core).
Reads fetched datasets from data/okx/btcdom-research/ (produced by tools/fetch_okx_multi_research.py).
Does not alter CatOS core research/execution modules.
"""

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Context, Decimal, FloatOperation, ROUND_HALF_EVEN, localcontext
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

ZERO = Decimal("0")
ONE = Decimal("1")
TWO = Decimal("2")
HUNDRED = Decimal("100")
BPS = Decimal("10000")
BAR_MS = 14_400_000  # 4H
BARS_PER_DAY = Decimal("6")
DAYS_PER_YEAR = Decimal("365")
BARS_PER_YEAR = BARS_PER_DAY * DAYS_PER_YEAR  # 2190

OKX_BTC_DISCOUNT = Decimal("0.98")
OKX_USDT_DAILY_INTEREST = Decimal("0.000096")
PERP_MMR = Decimal("0.02")  # conservative cross-margin maintenance rate proxy for 1x-2x basket stress
SPOT_MAINT_RATE = Decimal("0.02")

CORE_7_ALTS = (
    "ETH-USDT-SWAP",
    "SOL-USDT-SWAP",
    "XRP-USDT-SWAP",
    "DOGE-USDT-SWAP",
    "ADA-USDT-SWAP",
    "LINK-USDT-SWAP",
    "AVAX-USDT-SWAP",
)
ALL_9_ALTS = CORE_7_ALTS + ("BNB-USDT-SWAP", "TRX-USDT-SWAP")

# Empirical Binance BTCDOMUSDT weights snapshot (2026-12-02) mapped onto our 9-alt pool
BTCDOM_9_RAW_WEIGHTS = {
    "ETH-USDT-SWAP": Decimal("0.4403"),
    "BNB-USDT-SWAP": Decimal("0.1550"),
    "XRP-USDT-SWAP": Decimal("0.1267"),
    "SOL-USDT-SWAP": Decimal("0.0887"),
    "TRX-USDT-SWAP": Decimal("0.0614"),
    "DOGE-USDT-SWAP": Decimal("0.0320"),
    "LINK-USDT-SWAP": Decimal("0.0320"),
    "ADA-USDT-SWAP": Decimal("0.0320"),
    "AVAX-USDT-SWAP": Decimal("0.0319"),
}
BTCDOM_7_RAW_WEIGHTS = {k: v for k, v in BTCDOM_9_RAW_WEIGHTS.items() if k in CORE_7_ALTS}

ACCOUNTING_CTX = Context(prec=50, rounding=ROUND_HALF_EVEN, Emin=-99, Emax=99)
ACCOUNTING_CTX.traps[FloatOperation] = True


@dataclass(frozen=True)
class Bar:
    open_time_ms: int
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal


@dataclass(frozen=True)
class StrategyConfig:
    name: str
    description: str
    alt_pool: tuple[str, ...]
    weight_mode: str  # "cap_9" | "cap_7" | "equal" | "inv_vol" | "beta_neutral"
    single_cap: Decimal | None  # e.g. Decimal("0.20")
    leverage: Decimal  # e.g. Decimal("1") or Decimal("2")
    rebalance_mode: str  # "weekly" | "band"
    rebalance_band: Decimal  # e.g. Decimal("0.20")
    regime_switch: bool = False
    regime_ma_bars: int = 180  # 30 days on 4H
    regime_band: Decimal = Decimal("0.03")  # +-3% hysteresis buffer
    funding_filter: bool = False
    funding_lookback_events: int = 21  # 7 days (21 * 8h)
    funding_cooldown_bars: int = 18  # 3 days (18 * 4h)
    long_leg_type: str = "spot"  # "spot" | "swap"
    apply_spot_margin_costs: bool = False
    fee_rate: Decimal = Decimal("0.0005")
    slippage_bps: Decimal = Decimal("2")
    vol_lookback_bars: int = 540  # 90 days on 4H


def load_candles_csv(path: Path) -> dict[int, Bar]:
    out: dict[int, Bar] = {}
    with path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            ms = int(row["open_time_ms"])
            out[ms] = Bar(
                open_time_ms=ms,
                open=Decimal(row["open"]),
                high=Decimal(row["high"]),
                low=Decimal(row["low"]),
                close=Decimal(row["close"]),
            )
    return out


def load_funding_csv(path: Path) -> dict[int, Decimal]:
    out: dict[int, Decimal] = {}
    if not path.is_file():
        return out
    with path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            ms = int(row["funding_time_ms"])
            # Bucket 1H/2H settlements onto the next 4H bar open boundary so none are skipped.
            aligned_ms = ((ms + BAR_MS - 1) // BAR_MS) * BAR_MS
            out[aligned_ms] = out.get(aligned_ms, ZERO) + Decimal(row["funding_rate"])
    return out


def load_research_bundle(data_dir: Path) -> dict:
    btc_spot_id = "BTC-USDT"
    btc_swap_id = "BTC-USDT-SWAP"
    candles: dict[str, dict[int, Bar]] = {}
    funding: dict[str, dict[int, Decimal]] = {}
    manifests: dict[str, dict] = {}

    for inst_id in (btc_spot_id, btc_swap_id, *ALL_9_ALTS):
        idir = data_dir / inst_id
        manifest = json.loads((idir / "manifest.json").read_text(encoding="utf-8"))
        manifests[inst_id] = manifest
        candles[inst_id] = load_candles_csv(idir / "candles_4h.csv")
        if inst_id != btc_spot_id:
            funding[inst_id] = load_funding_csv(idir / "funding_full.csv")

    timeline = sorted(set(candles[btc_spot_id]) & set(candles[btc_swap_id]))
    return {
        "timeline": timeline,
        "candles": candles,
        "funding": funding,
        "manifests": manifests,
    }


def _normalize_with_cap(raw_weights: dict[str, Decimal], cap: Decimal | None) -> dict[str, Decimal]:
    pos = {k: max(ZERO, v) for k, v in raw_weights.items() if v > ZERO}
    if not pos:
        return {}
    total = sum(pos.values(), ZERO)
    weights = {k: v / total for k, v in pos.items()}
    if cap is None or cap >= ONE:
        return weights
    # Iterative water-filling cap so all capped weights sum to 1 (or max feasible if N*cap < 1)
    if Decimal(len(weights)) * cap <= ONE:
        return {k: cap for k in weights}
    fixed: dict[str, Decimal] = {}
    remaining = dict(weights)
    budget = ONE
    for _ in range(len(weights) + 1):
        rem_sum = sum(remaining.values(), ZERO)
        if rem_sum <= ZERO or not remaining:
            break
        over = [k for k, v in remaining.items() if (v / rem_sum) * budget > cap]
        if not over:
            for k, v in remaining.items():
                fixed[k] = (v / rem_sum) * budget
            break
        for k in over:
            fixed[k] = cap
            budget -= cap
            del remaining[k]
    return fixed


def _estimate_vol_and_beta(
    btc_closes: list[Decimal],
    alt_closes: list[Decimal],
) -> tuple[Decimal, Decimal]:
    """Return (4h_vol, shrunk_beta_to_btc) over aligned close series."""
    if len(btc_closes) < 30 or len(alt_closes) != len(btc_closes):
        return Decimal("0.02"), ONE
    btc_rets: list[Decimal] = []
    alt_rets: list[Decimal] = []
    for i in range(1, len(btc_closes)):
        if btc_closes[i - 1] > ZERO and alt_closes[i - 1] > ZERO:
            btc_rets.append(btc_closes[i] / btc_closes[i - 1] - ONE)
            alt_rets.append(alt_closes[i] / alt_closes[i - 1] - ONE)
    n = len(alt_rets)
    if n < 20:
        return Decimal("0.02"), ONE
    n_dec = Decimal(n)
    mean_b = sum(btc_rets, ZERO) / n_dec
    mean_a = sum(alt_rets, ZERO) / n_dec
    var_b = sum(((r - mean_b) ** 2 for r in btc_rets), ZERO) / (n_dec - ONE)
    var_a = sum(((r - mean_a) ** 2 for r in alt_rets), ZERO) / (n_dec - ONE)
    cov_ab = sum(((a - mean_a) * (b - mean_b) for a, b in zip(alt_rets, btc_rets)), ZERO) / (n_dec - ONE)
    vol_a = var_a.sqrt() if var_a > ZERO else Decimal("0.01")
    raw_beta = (cov_ab / var_b) if var_b > ZERO else ONE
    # Clamp extreme beta estimates then apply 1/3 Blume shrinkage toward 1.25 prior
    raw_beta = max(Decimal("0.3"), min(Decimal("3.0"), raw_beta))
    shrunk_beta = (TWO / Decimal("3")) * raw_beta + (ONE / Decimal("3")) * Decimal("1.25")
    return vol_a, shrunk_beta


@dataclass(frozen=True)
class _ReturnPrefixStats:
    """O(1) exact Decimal rolling vol/beta lookup over contiguous aligned timeline bars."""
    has_internal_gap: bool
    cnt: list[int]
    sb: list[Decimal]
    sa: list[Decimal]
    sb2: list[Decimal]
    sa2: list[Decimal]
    sab: list[Decimal]

    def query(self, w_start: int, idx: int) -> tuple[Decimal, Decimal]:
        lo = w_start + 1
        hi = idx + 1
        n = self.cnt[hi] - self.cnt[lo]
        if n < 29:
            return Decimal("0.02"), ONE
        n_dec = Decimal(n)
        denom = n_dec - ONE
        sb = self.sb[hi] - self.sb[lo]
        sa = self.sa[hi] - self.sa[lo]
        sb2 = self.sb2[hi] - self.sb2[lo]
        sa2 = self.sa2[hi] - self.sa2[lo]
        sab = self.sab[hi] - self.sab[lo]
        var_b = (sb2 - (sb * sb) / n_dec) / denom
        var_a = (sa2 - (sa * sa) / n_dec) / denom
        cov_ab = (sab - (sa * sb) / n_dec) / denom
        vol_a = var_a.sqrt() if var_a > ZERO else Decimal("0.01")
        raw_beta = (cov_ab / var_b) if var_b > ZERO else ONE
        raw_beta = max(Decimal("0.3"), min(Decimal("3.0"), raw_beta))
        shrunk_beta = (TWO / Decimal("3")) * raw_beta + (ONE / Decimal("3")) * Decimal("1.25")
        return vol_a, shrunk_beta


def _build_return_prefix_stats(
    timeline: list[int],
    btc_bars: dict[int, Bar],
    alt_bars: dict[int, Bar],
) -> _ReturnPrefixStats:
    n_tot = len(timeline)
    cnt = [0] * (n_tot + 1)
    sb = [ZERO] * (n_tot + 1)
    sa = [ZERO] * (n_tot + 1)
    sb2 = [ZERO] * (n_tot + 1)
    sa2 = [ZERO] * (n_tot + 1)
    sab = [ZERO] * (n_tot + 1)
    seen_alt = False
    has_internal_gap = False
    for k in range(n_tot):
        ms = timeline[k]
        abar = alt_bars.get(ms)
        if abar is not None:
            seen_alt = True
        elif seen_alt:
            has_internal_gap = True
        cnt[k + 1] = cnt[k]
        sb[k + 1] = sb[k]
        sa[k + 1] = sa[k]
        sb2[k + 1] = sb2[k]
        sa2[k + 1] = sa2[k]
        sab[k + 1] = sab[k]
        if k > 0 and abar is not None:
            prev_ms = timeline[k - 1]
            p_abar = alt_bars.get(prev_ms)
            if p_abar is not None and p_abar.close > ZERO:
                bbar = btc_bars[ms]
                p_bbar = btc_bars[prev_ms]
                if p_bbar.close > ZERO:
                    rb = bbar.close / p_bbar.close - ONE
                    ra = abar.close / p_abar.close - ONE
                    cnt[k + 1] += 1
                    sb[k + 1] += rb
                    sa[k + 1] += ra
                    sb2[k + 1] += rb * rb
                    sa2[k + 1] += ra * ra
                    sab[k + 1] += ra * rb
    return _ReturnPrefixStats(has_internal_gap, cnt, sb, sa, sb2, sa2, sab)


def _max_drawdown(curve: list[Decimal]) -> Decimal:
    peak = ZERO
    max_dd = ZERO
    for eq in curve:
        if eq > peak:
            peak = eq
        if peak > ZERO:
            dd = (peak - eq) / peak * HUNDRED
            if dd > max_dd:
                max_dd = dd
    return max_dd


def _utc_day(ms: int) -> int:
    return ms // 86_400_000


def _summarize_period(
    times: list[int],
    equities: list[Decimal],
    trades_count: int,
    fees_total: Decimal,
    funding_total: Decimal,
    interest_total: Decimal,
    turnover_notional: Decimal,
    liquidated: bool,
    liquidated_at_ms: int | None,
) -> dict:
    if len(equities) < 2:
        return {"bars": len(equities), "return_pct": "0"}
    start_eq = equities[0]
    end_eq = equities[-1]
    ret_pct = ((end_eq / start_eq) - ONE) * HUNDRED if start_eq > ZERO else -HUNDRED
    elapsed_days = Decimal(max(1, times[-1] - times[0])) / Decimal(86_400_000)
    years = elapsed_days / DAYS_PER_YEAR
    # Geometric CAGR approximated via Decimal pow on float-free log? Compute simple + daily Sharpe & Calmar safely
    # Exact geometric CAGR in Decimal is tricky without ln/exp for fractional years; compute via integer/Decimal root or report both exact total return and daily annualized geometric/arithmetic!
    # Wait: Decimal.ln() and Decimal.exp() ARE built-in pure Decimal operations in Python stdlib!
    if end_eq > ZERO and start_eq > ZERO and years > ZERO:
        cagr_dec = (((end_eq / start_eq).ln() / years).exp() - ONE) * HUNDRED
    else:
        cagr_dec = -HUNDRED

    # Daily returns for Sharpe / Sortino
    day_eq: dict[int, Decimal] = {}
    for ms, eq in zip(times, equities):
        day_eq[_utc_day(ms)] = eq
    days_sorted = sorted(day_eq)
    daily_rets: list[Decimal] = []
    for d0, d1 in zip(days_sorted, days_sorted[1:]):
        if day_eq[d0] > ZERO:
            daily_rets.append(day_eq[d1] / day_eq[d0] - ONE)
    sharpe = ZERO
    sortino = ZERO
    ann_vol = ZERO
    if len(daily_rets) >= 2:
        n_d = Decimal(len(daily_rets))
        mean_d = sum(daily_rets, ZERO) / n_d
        var_d = sum(((r - mean_d) ** 2 for r in daily_rets), ZERO) / (n_d - ONE)
        std_d = var_d.sqrt() if var_d > ZERO else ZERO
        ann_vol = std_d * DAYS_PER_YEAR.sqrt() * HUNDRED
        if std_d > ZERO:
            sharpe = (mean_d / std_d) * DAYS_PER_YEAR.sqrt()
        downside_sq = sum(((min(ZERO, r)) ** 2 for r in daily_rets), ZERO) / n_d
        down_std = downside_sq.sqrt() if downside_sq > ZERO else ZERO
        if down_std > ZERO:
            sortino = (mean_d / down_std) * DAYS_PER_YEAR.sqrt()

    mdd = _max_drawdown(equities)
    calmar = (cagr_dec / mdd) if mdd > ZERO else ZERO
    return {
        "start_utc": datetime.fromtimestamp(times[0] / 1000, tz=timezone.utc).strftime("%Y-%m-%d"),
        "end_utc": datetime.fromtimestamp(times[-1] / 1000, tz=timezone.utc).strftime("%Y-%m-%d"),
        "bars": len(equities),
        "start_equity": str(round(start_eq, 2)),
        "end_equity": str(round(end_eq, 2)),
        "total_return_pct": str(round(ret_pct, 2)),
        "cagr_pct": str(round(cagr_dec, 2)),
        "max_drawdown_pct": str(round(mdd, 2)),
        "ann_vol_pct": str(round(ann_vol, 2)),
        "sharpe": str(round(sharpe, 3)),
        "sortino": str(round(sortino, 3)),
        "calmar": str(round(calmar, 3)),
        "trades": trades_count,
        "fees_paid": str(round(fees_total, 2)),
        "funding_net_pnl": str(round(funding_total, 2)),
        "margin_interest_paid": str(round(interest_total, 2)),
        "turnover_notional": str(round(turnover_notional, 2)),
        "liquidated": liquidated,
        "liquidated_utc": (
            datetime.fromtimestamp(liquidated_at_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")
            if liquidated_at_ms is not None
            else None
        ),
    }


def run_backtest(
    bundle: dict,
    cfg: StrategyConfig,
    *,
    initial_balance: Decimal = Decimal("10000"),
    eval_start_idx: int = 720,
    eval_end_idx: int | None = None,
) -> dict:
    """Execute strict non-lookahead 4H Decimal backtest with optional funding & cross-margin checks."""
    with localcontext(ACCOUNTING_CTX):
        timeline: list[int] = bundle["timeline"]
        candles: dict[str, dict[int, Bar]] = bundle["candles"]
        funding: dict[str, dict[int, Decimal]] = bundle["funding"]

        long_id = "BTC-USDT" if cfg.long_leg_type == "spot" else "BTC-USDT-SWAP"
        end_idx = len(timeline) if eval_end_idx is None else min(len(timeline), eval_end_idx)
        if eval_start_idx >= end_idx - 10:
            raise ValueError("evaluation slice too short")

        slippage_frac = cfg.slippage_bps / BPS
        positions: dict[str, Decimal] = {}  # base asset qty (+ long, - short)
        cash_usdt = initial_balance
        pending_target_notionals: dict[str, Decimal] | None = None

        fees_total = ZERO
        funding_total = ZERO
        interest_total = ZERO
        turnover_total = ZERO
        trades_count = 0
        liquidated = False
        liquidated_at_ms: int | None = None

        # Regime & funding cooldown state
        regime_active = True  # True = short alt leg ON; False = altseason short suppressed
        alt_btc_ratios: list[Decimal] = []
        cooldown_until_idx: dict[str, int] = {}
        funding_history: dict[str, list[Decimal]] = {alt: [] for alt in cfg.alt_pool}

        eval_times: list[int] = []
        eval_equities: list[Decimal] = []

        # Pre-seed ratio & funding history strictly up to eval_start_idx - 1
        for idx in range(max(0, eval_start_idx - max(cfg.regime_ma_bars, cfg.vol_lookback_bars)), eval_start_idx):
            ms = timeline[idx]
            btc_bar = candles[long_id][ms]
            ratios = []
            for alt in cfg.alt_pool:
                abar = candles[alt].get(ms)
                if abar is not None and btc_bar.close > ZERO:
                    ratios.append(abar.close / btc_bar.close)
                fr = funding.get(alt, {}).get(ms)
                if fr is not None:
                    funding_history[alt].append(fr)
            if ratios:
                alt_btc_ratios.append(sum(ratios, ZERO) / Decimal(len(ratios)))

        # Precompute exact Decimal O(1) return prefix sums when vol/beta weighting is enabled
        prefix_stats: dict[str, _ReturnPrefixStats] = {}
        if cfg.weight_mode in ("inv_vol", "beta_neutral"):
            for alt in cfg.alt_pool:
                prefix_stats[alt] = _build_return_prefix_stats(timeline, candles[long_id], candles[alt])

        # Sub-period tracking (year -> (start_idx_in_eval, ...))
        equity_series_with_ms: list[tuple[int, Decimal]] = []

        for idx in range(eval_start_idx, end_idx):
            ms = timeline[idx]
            btc_bar = candles[long_id][ms]

            # 1. Funding settlements at bar open (before trades at bar open)
            if not liquidated:
                for sym, qty in list(positions.items()):
                    if qty == ZERO or sym == "BTC-USDT":
                        continue
                    fr = funding.get(sym, {}).get(ms)
                    if fr is not None:
                        sbar = candles[sym].get(ms)
                        mark = sbar.open if sbar is not None else candles[sym][timeline[idx - 1]].close
                        # Long (qty > 0) pays positive funding; Short (qty < 0) receives positive funding
                        pnl_f = -qty * mark * fr
                        cash_usdt += pnl_f
                        funding_total += pnl_f

            # Update funding observation stream for filter
            for alt in cfg.alt_pool:
                fr = funding.get(alt, {}).get(ms)
                if fr is not None:
                    funding_history[alt].append(fr)

            # 2. Margin interest & adverse intra-bar liquidation check (Unified Account / leverage stress)
            if not liquidated and positions:
                # Spot BTC + Short Alt USDT debt check:
                # Spot BTC uses USDT cash; short perp legs' mark-to-market unrealized PnL & fees affect USDT balance.
                spot_qty = positions.get("BTC-USDT", ZERO)
                # Check intra-bar worst case: BTC at low, alts at high
                worst_spot_val = spot_qty * btc_bar.low if spot_qty > ZERO else ZERO
                worst_perp_val = ZERO
                gross_notional_worst = worst_spot_val
                for sym, qty in positions.items():
                    if sym == "BTC-USDT" or qty == ZERO:
                        continue
                    sbar = candles[sym].get(ms)
                    if sbar is None:
                        continue
                    adverse_px = sbar.low if qty > ZERO else sbar.high
                    worst_perp_val += qty * adverse_px
                    gross_notional_worst += abs(qty) * adverse_px

                discount = OKX_BTC_DISCOUNT if (cfg.long_leg_type == "spot" and cfg.apply_spot_margin_costs) else ONE
                discounted_spot = worst_spot_val * discount
                # Note: cash_usdt already reflects purchase of spot_qty (so cash_usdt ~ 0 if 100% in BTC spot)
                worst_equity = cash_usdt + discounted_spot + worst_perp_val
                maint_req = gross_notional_worst * PERP_MMR
                if worst_equity <= maint_req:
                    liquidated = True
                    liquidated_at_ms = ms
                    cash_usdt = ZERO
                    positions.clear()
                    pending_target_notionals = None

            # 3. Apply spot-margin USDT borrowing interest (when USDT cash_usdt < 0 due to short losses/fees)
            if not liquidated and cfg.long_leg_type == "spot" and cfg.apply_spot_margin_costs:
                # Approximate available USDT margin cash as (cash_usdt + sum of short perp unrealized & realized USDT cash)
                # Under cash accounting: cash_usdt starts at initial_balance; buying spot spends spot_cost; opening short credits cash!
                # Exact perp-only USDT liability = max(0, -(equity - spot_market_val)) = max(0, spot_market_val - equity)
                spot_qty = positions.get("BTC-USDT", ZERO)
                spot_val_open = spot_qty * btc_bar.open
                open_eq = cash_usdt + spot_val_open + sum(
                    (qty * candles[sym][ms].open for sym, qty in positions.items() if sym != "BTC-USDT" and ms in candles[sym]),
                    ZERO,
                )
                usdt_debt = max(ZERO, spot_val_open - open_eq)
                if usdt_debt > ZERO:
                    bar_interest = usdt_debt * (OKX_USDT_DAILY_INTEREST / BARS_PER_DAY)
                    cash_usdt -= bar_interest
                    interest_total += bar_interest

            # 4. Execute pending trades decided at previous bar close, at current bar open + slippage
            if not liquidated and pending_target_notionals is not None:
                all_syms = set(positions) | set(pending_target_notionals)
                for sym in sorted(all_syms):
                    sbar = candles[sym].get(ms)
                    if sbar is None:
                        continue
                    target_notional = pending_target_notionals.get(sym, ZERO)
                    target_qty = target_notional / sbar.open if sbar.open > ZERO else ZERO
                    cur_qty = positions.get(sym, ZERO)
                    dq = target_qty - cur_qty
                    if abs(dq) * sbar.open < Decimal("1"):
                        continue
                    fill_px = sbar.open * (ONE + slippage_frac) if dq > ZERO else sbar.open * (ONE - slippage_frac)
                    trade_notional = abs(dq) * fill_px
                    fee = trade_notional * cfg.fee_rate
                    cash_usdt -= dq * fill_px + fee
                    positions[sym] = target_qty
                    if abs(positions[sym]) * sbar.open < Decimal("0.01"):
                        positions.pop(sym, None)
                    fees_total += fee
                    turnover_total += trade_notional
                    trades_count += 1
                pending_target_notionals = None

            # 5. Mark-to-market equity at bar close
            if liquidated:
                close_equity = ZERO
            else:
                close_equity = cash_usdt
                for sym, qty in positions.items():
                    sbar = candles[sym].get(ms)
                    px = sbar.close if sbar is not None else candles[sym][timeline[idx - 1]].close
                    close_equity += qty * px

            eval_times.append(ms)
            eval_equities.append(close_equity)
            equity_series_with_ms.append((ms, close_equity))

            if liquidated or close_equity <= ZERO or idx == end_idx - 1:
                continue

            # 6. Decision at bar close (to be filled at idx + 1 open)
            active_alts = [alt for alt in cfg.alt_pool if ms in candles[alt]]
            if not active_alts:
                continue

            # Update alt/btc ratio stream for regime filter
            ratios_now = [candles[alt][ms].close / btc_bar.close for alt in active_alts if btc_bar.close > ZERO]
            if ratios_now:
                alt_btc_ratios.append(sum(ratios_now, ZERO) / Decimal(len(ratios_now)))

            if cfg.regime_switch and len(alt_btc_ratios) >= cfg.regime_ma_bars:
                ma = sum(alt_btc_ratios[-cfg.regime_ma_bars :], ZERO) / Decimal(cfg.regime_ma_bars)
                cur_ratio = alt_btc_ratios[-1]
                # Altseason breakout: ratio rises above MA * (1 + band) -> suppress alt shorts
                if regime_active and cur_ratio > ma * (ONE + cfg.regime_band):
                    regime_active = False
                elif not regime_active and cur_ratio < ma * (ONE - cfg.regime_band):
                    regime_active = True

            # Determine current exposure drift & rebalance trigger
            need_rebalance = False
            if cfg.rebalance_mode == "weekly":
                # Rebalance every 42 bars (7 days = 7 * 6) or on initial entry
                need_rebalance = ((idx - eval_start_idx) % 42 == 0)
                if not need_rebalance:
                    continue
            else:
                # Threshold band: trigger on entry or when any leg notional weight drifts > band
                if not positions:
                    need_rebalance = True
                else:
                    # Also trigger if regime flips or a newly eligible alt (like BNB listing) joins or funding filter shifts
                    need_rebalance = False
                    # Check drift against target later after computing targets

            # Compute desired normalized short weights
            raw_weights: dict[str, Decimal] = {}
            betas: dict[str, Decimal] = {}
            w_start = max(0, idx - cfg.vol_lookback_bars)
            btc_hist: list[Decimal] | None = None

            for alt in active_alts:
                # Funding filter cooldown check
                if cfg.funding_filter:
                    if idx < cooldown_until_idx.get(alt, -1):
                        continue
                    fh = funding_history.get(alt, [])
                    if len(fh) >= cfg.funding_lookback_events:
                        avg_fr = sum(fh[-cfg.funding_lookback_events :], ZERO) / Decimal(cfg.funding_lookback_events)
                        if avg_fr < ZERO:
                            cooldown_until_idx[alt] = idx + cfg.funding_cooldown_bars
                            continue

                if cfg.weight_mode == "cap_9":
                    raw_weights[alt] = BTCDOM_9_RAW_WEIGHTS[alt]
                elif cfg.weight_mode == "cap_7":
                    raw_weights[alt] = BTCDOM_7_RAW_WEIGHTS[alt]
                elif cfg.weight_mode == "equal":
                    raw_weights[alt] = ONE
                else:
                    pstat = prefix_stats.get(alt)
                    if pstat is not None and not pstat.has_internal_gap:
                        if (pstat.cnt[idx + 1] - pstat.cnt[w_start + 1]) < 29:
                            continue
                        vol_a, beta_a = pstat.query(w_start, idx)
                    else:
                        if btc_hist is None:
                            btc_hist = [candles[long_id][timeline[k]].close for k in range(w_start, idx + 1)]
                        alt_hist = [candles[alt][timeline[k]].close for k in range(w_start, idx + 1) if timeline[k] in candles[alt]]
                        if len(alt_hist) < 30:
                            continue
                        aligned_btc = btc_hist[-len(alt_hist) :]
                        vol_a, beta_a = _estimate_vol_and_beta(aligned_btc, alt_hist)
                    betas[alt] = beta_a
                    if cfg.weight_mode == "inv_vol":
                        raw_weights[alt] = ONE / vol_a if vol_a > ZERO else ZERO
                    elif cfg.weight_mode == "beta_neutral":
                        raw_weights[alt] = ONE / vol_a if vol_a > ZERO else ZERO

            weights = _normalize_with_cap(raw_weights, cfg.single_cap)

            # Long notional vs Short notional sizing
            long_notional = close_equity * cfg.leverage
            if cfg.regime_switch and not regime_active:
                short_total_notional = ZERO
            elif cfg.weight_mode == "beta_neutral" and weights and betas:
                # Portfolio alt beta = sum(w_i * beta_i); scale short notional so portfolio beta ~= 1.0 - short_scale * basket_beta = 0
                basket_beta = sum((weights[a] * betas[a] for a in weights), ZERO)
                # Bound short ratio to [0.4, 1.0] * long_notional to prevent extreme de-levering or hyper-shorting
                short_ratio = min(ONE, max(Decimal("0.4"), ONE / basket_beta)) if basket_beta > ZERO else ONE
                short_total_notional = long_notional * short_ratio
            else:
                short_total_notional = long_notional

            desired_notionals: dict[str, Decimal] = {long_id: long_notional}
            for alt, w in weights.items():
                if short_total_notional > ZERO:
                    desired_notionals[alt] = -(short_total_notional * w)

            if cfg.rebalance_mode == "band" and positions:
                # Compute current notionals at bar close
                current_notionals: dict[str, Decimal] = {}
                for sym, qty in positions.items():
                    sbar = candles[sym].get(ms)
                    if sbar is not None:
                        current_notionals[sym] = qty * sbar.close
                # Check if any active target drifted > cfg.rebalance_band of total long notional (or sign flipped / regime flipped)
                ref_scale = max(close_equity * cfg.leverage, ONE)
                drift_hit = False
                for sym in set(current_notionals) | set(desired_notionals):
                    cur_n = current_notionals.get(sym, ZERO)
                    tgt_n = desired_notionals.get(sym, ZERO)
                    if (cur_n == ZERO) != (tgt_n == ZERO):
                        drift_hit = True
                        break
                    if tgt_n != ZERO and abs(cur_n - tgt_n) / abs(tgt_n) > cfg.rebalance_band:
                        drift_hit = True
                        break
                    if abs(cur_n - tgt_n) / ref_scale > cfg.rebalance_band * Decimal("0.25"):
                        drift_hit = True
                        break
                need_rebalance = drift_hit

            if need_rebalance:
                pending_target_notionals = desired_notionals

        overall = _summarize_period(
            eval_times,
            eval_equities,
            trades_count,
            fees_total,
            funding_total,
            interest_total,
            turnover_total,
            liquidated,
            liquidated_at_ms,
        )

        # Sub-period slicing by UTC year & OOS (2024-01-01 onward) & altseason windows
        def slice_summary(start_str: str, end_str: str) -> dict | None:
            s_ms = int(datetime.strptime(start_str, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000)
            e_ms = int(datetime.strptime(end_str, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000)
            sub = [(t, e) for t, e in equity_series_with_ms if s_ms <= t < e_ms]
            if len(sub) < 12:
                return None
            sub_t, sub_e = zip(*sub)
            return {
                "start_utc": datetime.fromtimestamp(sub_t[0] / 1000, tz=timezone.utc).strftime("%Y-%m-%d"),
                "end_utc": datetime.fromtimestamp(sub_t[-1] / 1000, tz=timezone.utc).strftime("%Y-%m-%d"),
                "return_pct": str(round(((sub_e[-1] / sub_e[0]) - ONE) * HUNDRED if sub_e[0] > ZERO else -HUNDRED, 2)),
                "max_drawdown_pct": str(round(_max_drawdown(list(sub_e)), 2)),
            }

        sub_periods = {
            "2022_bear": slice_summary("2022-04-01", "2023-01-01"),
            "2023_recovery": slice_summary("2023-01-01", "2024-01-01"),
            "2024_bull_alts": slice_summary("2024-01-01", "2025-01-01"),
            "2025_2026_btcdom": slice_summary("2025-01-01", "2026-12-31"),
            "altseason_2024q4": slice_summary("2024-10-15", "2024-12-15"),
            "oos_2024_2026": slice_summary("2024-01-01", "2026-12-31"),
        }

        return {
            "name": cfg.name,
            "description": cfg.description,
            "overall": overall,
            "sub_periods": sub_periods,
        }


def build_experiments() -> list[StrategyConfig]:
    return [
        StrategyConfig(
            name="B0_9alt_cap_like_btcdom",
            description="對照基準：多 BTC 現貨 + 空 9 山寨(含 BNB/TRX) 類 BTCDOM 集中權重、週調倉",
            alt_pool=ALL_9_ALTS,
            weight_mode="cap_9",
            single_cap=None,
            leverage=ONE,
            rebalance_mode="weekly",
            rebalance_band=Decimal("0.20"),
        ),
        StrategyConfig(
            name="B1_7alt_eq_no_bnb_trx",
            description="影片平替等權：多 BTC 現貨 + 空 7 主流山寨(踢 BNB/TRX) 等權、週調倉",
            alt_pool=CORE_7_ALTS,
            weight_mode="equal",
            single_cap=None,
            leverage=ONE,
            rebalance_mode="weekly",
            rebalance_band=Decimal("0.20"),
        ),
        StrategyConfig(
            name="B2_7alt_cap_no_bnb_trx",
            description="影片平替類市值：多 BTC 現貨 + 空 7 主流山寨(踢 BNB/TRX) 重歸一類市值權重",
            alt_pool=CORE_7_ALTS,
            weight_mode="cap_7",
            single_cap=None,
            leverage=ONE,
            rebalance_mode="weekly",
            rebalance_band=Decimal("0.20"),
        ),
        StrategyConfig(
            name="O1_inv_vol_cap20_weekly",
            description="軸1+2：90D 波動率倒數加權 + 單幣上限 20% + 1x + 週調倉",
            alt_pool=CORE_7_ALTS,
            weight_mode="inv_vol",
            single_cap=Decimal("0.20"),
            leverage=ONE,
            rebalance_mode="weekly",
            rebalance_band=Decimal("0.20"),
        ),
        StrategyConfig(
            name="O2_beta_neutral_cap20_weekly",
            description="軸1+2：90D Blume 收縮 Beta 中性 + 單幣上限 20% + 1x + 週調倉",
            alt_pool=CORE_7_ALTS,
            weight_mode="beta_neutral",
            single_cap=Decimal("0.20"),
            leverage=ONE,
            rebalance_mode="weekly",
            rebalance_band=Decimal("0.20"),
        ),
        StrategyConfig(
            name="O3_inv_vol_cap20_band20",
            description="軸3：波動率倒數 + 單幣上限 20% + 20% 漂移門檻再平衡",
            alt_pool=CORE_7_ALTS,
            weight_mode="inv_vol",
            single_cap=Decimal("0.20"),
            leverage=ONE,
            rebalance_mode="band",
            rebalance_band=Decimal("0.20"),
        ),
        StrategyConfig(
            name="O4_beta_cap20_band20_regime",
            description="軸4：Beta 中性 + 20% 上限 + 20% 門檻 + 30D 山寨季體制開關(+-3% 緩衝帶)",
            alt_pool=CORE_7_ALTS,
            weight_mode="beta_neutral",
            single_cap=Decimal("0.20"),
            leverage=ONE,
            rebalance_mode="band",
            rebalance_band=Decimal("0.20"),
            regime_switch=True,
        ),
        StrategyConfig(
            name="O5_funding_filter_vs_hold",
            description="軸5a：在 O3 上加「近 7D 負費率剔除冷卻 3D」，檢驗進出摩擦反噬",
            alt_pool=CORE_7_ALTS,
            weight_mode="inv_vol",
            single_cap=Decimal("0.20"),
            leverage=ONE,
            rebalance_mode="band",
            rebalance_band=Decimal("0.20"),
            funding_filter=True,
        ),
        StrategyConfig(
            name="O6_spot_with_okx_margin_costs",
            description="軸5b(對照1)：O3 現貨腿納入 OKX 0.98 折算率 + USDT 負債日息 0.000096",
            alt_pool=CORE_7_ALTS,
            weight_mode="inv_vol",
            single_cap=Decimal("0.20"),
            leverage=ONE,
            rebalance_mode="band",
            rebalance_band=Decimal("0.20"),
            long_leg_type="spot",
            apply_spot_margin_costs=True,
        ),
        StrategyConfig(
            name="O6_all_swap_vs_spot",
            description="軸5b(對照2)：全 USDT-M SWAP 雙邊(多 BTC-USDT-SWAP + 空山寨永續)",
            alt_pool=CORE_7_ALTS,
            weight_mode="inv_vol",
            single_cap=Decimal("0.20"),
            leverage=ONE,
            rebalance_mode="band",
            rebalance_band=Decimal("0.20"),
            long_leg_type="swap",
            apply_spot_margin_costs=False,
        ),
        StrategyConfig(
            name="S_leverage_2x_stress",
            description="壓力測試：B1 等權 7 幣開 2.0x 槓桿(含跨幣折算率與強平檢查)",
            alt_pool=CORE_7_ALTS,
            weight_mode="equal",
            single_cap=None,
            leverage=TWO,
            rebalance_mode="weekly",
            rebalance_band=Decimal("0.20"),
            apply_spot_margin_costs=True,
        ),
    ]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Run 5-axis offline Decimal BTCDOM replication backtest suite.")
    parser.add_argument("--data-dir", default="data/okx/btcdom-research")
    parser.add_argument("--out-json", default=None)
    parser.add_argument("--eval-start-idx", type=int, default=720)
    args = parser.parse_args(argv)

    data_dir = Path(args.data_dir)
    bundle = load_research_bundle(data_dir)
    results = [run_backtest(bundle, cfg, eval_start_idx=args.eval_start_idx) for cfg in build_experiments()]
    payload = {
        "data_dir": str(data_dir),
        "timeline_bars": len(bundle["timeline"]),
        "eval_start_idx": args.eval_start_idx,
        "experiments": results,
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.out_json:
        out_path = Path(args.out_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text + "\n", encoding="utf-8", newline="\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
