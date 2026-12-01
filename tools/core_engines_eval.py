"""Offline 5-year OKX 4H Decimal evaluation of CatOS core starter strategy engines.

Evaluates four pre-registered engine families on data/okx/btcdom-research/ (zero
core catos/ modifications, strict Decimal accounting with FloatOperation trapped):
  - Engine 1 (Layer 1 — Multi-coin independent single-contract Bots):
      Preregistered TimeSeriesMomentum & DonchianEnsemble from catos/research_daily.py
      evaluated via catos.research.backtest with full 5-year real OKX funding history.
  - Engine 2 (Layer 2 — Spot+Perp Delta-Neutral Carry):
      Long BTC-USDT spot + equal-notional short BTC-USDT-SWAP with real spot/perp
      mark-to-market basis, OKX 0.98 collateral haircut, USDT debt interest, and
      optional negative-funding gate.
  - Engine 3 (Layer 2 — Cross-Sectional Momentum Long-Short):
      10-coin USDT-SWAP weekly long Top-2 / short Bottom-2 (inverse-vol weighted,
      total gross leverage 1.0x matching CatOS risk default).
  - Engine 4 (Layer 2 — BTCDOM O4 Cash-Safe Weekly):
      Refined BTCDOM with weekly rebalance + 30D altseason regime switch flattening
      BOTH legs to 100% USDT cash when triggered (fixing the 2022 naked-BTC crash).

Each engine runs baseline (5 bps fee + 2 bps slip), 2x cost stress (10 bps + 4 bps),
and 1-bar execution delay (t close -> t+2 open), plus common 4Y (2023-2026) daily
return correlation matrix and independent-bucket starter portfolio combinations.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Context, Decimal, FloatOperation, ROUND_HALF_EVEN, localcontext
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from catos import research, research_daily, research_robustness  # noqa: E402
from tools import btcdom_backtest as bb  # noqa: E402

D = Decimal
ZERO = D("0")
ONE = D("1")
TWO = D("2")
HUNDRED = D("100")
BPS = D("10000")
BAR_MS = 14_400_000  # 4H
DAY_MS = 86_400_000
BARS_PER_DAY = D("6")
DAYS_PER_YEAR = D("365")
INITIAL_BALANCE = D("10000")

BASE_FEE = D("0.0005")
BASE_SLIP = D("2")
STRESS_FEE = D("0.0010")
STRESS_SLIP = D("4")
MAKER_FEE = D("0.0002")
MAKER_SLIP = D("0.5")

COMMON_START_MS = int(datetime(2023, 1, 1, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)
FULL_START_MS = int(datetime(2022, 4, 1, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)

MAJORS_4 = ("BTC-USDT-SWAP", "ETH-USDT-SWAP", "SOL-USDT-SWAP", "XRP-USDT-SWAP")
FULL_9_SWAPS = (
    "BTC-USDT-SWAP",
    "ETH-USDT-SWAP",
    "SOL-USDT-SWAP",
    "XRP-USDT-SWAP",
    "DOGE-USDT-SWAP",
    "ADA-USDT-SWAP",
    "LINK-USDT-SWAP",
    "AVAX-USDT-SWAP",
    "TRX-USDT-SWAP",
)
ALL_10_SWAPS = FULL_9_SWAPS + ("BNB-USDT-SWAP",)

ACCOUNTING_CTX = Context(prec=50, rounding=ROUND_HALF_EVEN, Emin=-99, Emax=99)
ACCOUNTING_CTX.traps[FloatOperation] = True


def _utc_day(ms: int) -> int:
    return ms // DAY_MS


def _day_to_iso(day: int) -> str:
    return datetime.fromtimestamp(day * 86400, tz=timezone.utc).strftime("%Y-%m-%d")


def _year_of_day(day: int) -> int:
    return datetime.fromtimestamp(day * 86400, tz=timezone.utc).year


def _max_drawdown(equities: list[Decimal]) -> Decimal:
    peak = ZERO
    mdd = ZERO
    for eq in equities:
        if eq > peak:
            peak = eq
        if peak > ZERO:
            dd = (peak - eq) / peak * HUNDRED
            if dd > mdd:
                mdd = dd
    return mdd


def summarize_daily_curve(
    day_equity: dict[int, Decimal],
    *,
    trades: int = 0,
    fees: Decimal = ZERO,
    funding_net: Decimal = ZERO,
    margin_interest: Decimal = ZERO,
    turnover: Decimal = ZERO,
    liquidated: bool = False,
) -> dict:
    """Compute exact Decimal return, CAGR, MDD, Sharpe, Sortino, Calmar & per-year breakdown."""
    with localcontext(ACCOUNTING_CTX):
        days = sorted(day_equity)
        if len(days) < 2:
            return {"days": len(days), "total_return_pct": "0.00"}
        equities = [day_equity[d] for d in days]
        start_eq = equities[0]
        end_eq = equities[-1]
        total_ret = ((end_eq / start_eq) - ONE) * HUNDRED if start_eq > ZERO else -HUNDRED
        elapsed_days = D(max(1, days[-1] - days[0]))
        years = elapsed_days / DAYS_PER_YEAR
        if end_eq > ZERO and start_eq > ZERO and years > ZERO:
            cagr = (((end_eq / start_eq).ln() / years).exp() - ONE) * HUNDRED
        else:
            cagr = -HUNDRED

        daily_rets: list[Decimal] = []
        for d0, d1 in zip(days, days[1:]):
            if day_equity[d0] > ZERO:
                daily_rets.append(day_equity[d1] / day_equity[d0] - ONE)

        sharpe = ZERO
        sortino = ZERO
        ann_vol = ZERO
        pos_days = 0
        if len(daily_rets) >= 2:
            pos_days = sum(1 for r in daily_rets if r > ZERO)
            n_d = D(len(daily_rets))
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
        calmar = (cagr / mdd) if mdd > ZERO else ZERO

        # Per UTC year return & MDD (year starts from prior year's final day or first day of run)
        yearly: dict[str, dict[str, str]] = {}
        years_present = sorted({_year_of_day(d) for d in days})
        prev_eq = start_eq
        for yr in years_present:
            yr_days = [d for d in days if _year_of_day(d) == yr]
            if not yr_days:
                continue
            yr_eqs = [prev_eq] + [day_equity[d] for d in yr_days]
            yr_end = yr_eqs[-1]
            yr_ret = ((yr_end / prev_eq) - ONE) * HUNDRED if prev_eq > ZERO else -HUNDRED
            yr_mdd = _max_drawdown(yr_eqs)
            yearly[str(yr)] = {
                "return_pct": str(round(yr_ret, 2)),
                "max_drawdown_pct": str(round(yr_mdd, 2)),
            }
            prev_eq = yr_end

        # Monthly win rate
        month_last: dict[tuple[int, int], Decimal] = {}
        for d in days:
            dt = datetime.fromtimestamp(d * 86400, tz=timezone.utc)
            month_last[(dt.year, dt.month)] = day_equity[d]
        months_sorted = sorted(month_last)
        monthly_rets: list[Decimal] = []
        m_prev = start_eq
        for ym in months_sorted:
            cur = month_last[ym]
            if m_prev > ZERO:
                monthly_rets.append((cur / m_prev - ONE) * HUNDRED)
            m_prev = cur
        pos_months = sum(1 for r in monthly_rets if r > ZERO)
        worst_month = min(monthly_rets) if monthly_rets else ZERO

        return {
            "start_utc": _day_to_iso(days[0]),
            "end_utc": _day_to_iso(days[-1]),
            "days": len(days),
            "start_equity": str(round(start_eq, 2)),
            "end_equity": str(round(end_eq, 2)),
            "total_return_pct": str(round(total_ret, 2)),
            "cagr_pct": str(round(cagr, 2)),
            "max_drawdown_pct": str(round(mdd, 2)),
            "ann_vol_pct": str(round(ann_vol, 2)),
            "sharpe": str(round(sharpe, 3)),
            "sortino": str(round(sortino, 3)),
            "calmar": str(round(calmar, 3)),
            "positive_months": f"{pos_months}/{len(monthly_rets)}",
            "worst_month_pct": str(round(worst_month, 2)),
            "trades": trades,
            "fees_paid": str(round(fees, 2)),
            "funding_net_pnl": str(round(funding_net, 2)),
            "margin_interest_paid": str(round(margin_interest, 2)),
            "turnover_notional": str(round(turnover, 2)),
            "liquidated": liquidated,
            "yearly": yearly,
        }


def load_contract_spec(
    data_dir: Path,
    inst_id: str,
    bars: list[research.Candle] | None = None,
) -> research.ContractSpec:
    raw = json.loads((data_dir / inst_id / "instrument.json").read_text(encoding="utf-8"))
    ct_val = D(raw["ctVal"])
    ct_mult = D(raw.get("ctMult") or "1")
    tick_sz = D(raw["tickSz"])
    if bars:
        # OKX periodically coarsened historical tickSz (e.g., SOL 0.001 -> 0.01).
        # Preserve exact historical OHLC without altering prices by adopting the
        # finest decimal grid observed across the candles when finer than current tickSz.
        min_exp = tick_sz.normalize().as_tuple().exponent
        for b in bars:
            for v in (b.open, b.high, b.low, b.close):
                exp = v.normalize().as_tuple().exponent
                if exp < min_exp:
                    min_exp = exp
        hist_tick = D(1).scaleb(min_exp)
        if hist_tick < tick_sz:
            tick_sz = hist_tick
    return research.ContractSpec(
        inst_id=inst_id,
        base_per_contract=ct_val * ct_mult,
        tick_size=tick_sz,
        lot_size=D(raw["lotSz"]),
        min_size=D(raw["minSz"]),
    )


def load_catos_candles_and_funding(
    data_dir: Path,
    inst_id: str,
) -> tuple[list[research.Candle], tuple[research.FundingEvent, ...]]:
    """Load 4H candles & strictly-ordered FundingEvents matching catos.research.backtest contract."""
    bar_map = bb.load_candles_csv(data_dir / inst_id / "candles_4h.csv")
    times = sorted(bar_map)
    bars = [
        research.Candle(
            open_time_ms=ms,
            open=bar_map[ms].open,
            high=bar_map[ms].high,
            low=bar_map[ms].low,
            close=bar_map[ms].close,
            closed=True,
        )
        for ms in times
    ]
    if not bars:
        return bars, ()

    start_ms = bars[0].open_time_ms
    end_ms = bars[-1].open_time_ms + BAR_MS

    # Load raw funding_full.csv preserving exact timestamps; mark_price comes strictly from
    # the bar open at or before the funding timestamp (never future close).
    import csv

    events: list[research.FundingEvent] = []
    seen_ms: set[int] = set()
    fpath = data_dir / inst_id / "funding_full.csv"
    if fpath.is_file():
        raw_rows: list[tuple[int, Decimal]] = []
        with fpath.open("r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                t_ms = int(row["funding_time_ms"])
                if start_ms <= t_ms <= end_ms and t_ms not in seen_ms:
                    seen_ms.add(t_ms)
                    raw_rows.append((t_ms, D(row["funding_rate"])))
        raw_rows.sort(key=lambda x: x[0])
        for t_ms, rate in raw_rows:
            bar_open_ms = (t_ms // BAR_MS) * BAR_MS
            ref_bar = bar_map.get(bar_open_ms)
            if ref_bar is None:
                # Boundary end_ms falls on last bar close
                ref_bar = bar_map.get(bar_open_ms - BAR_MS)
            if ref_bar is None:
                continue
            mark = ref_bar.open if bar_open_ms in bar_map else ref_bar.close
            if mark > ZERO:
                events.append(research.FundingEvent(time_ms=t_ms, rate=rate, mark_price=mark))
    return bars, tuple(events)


# ---------------------------------------------------------------------------
# Engine 1 (Layer 1): Multi-coin independent single-contract Trend Bots
# ---------------------------------------------------------------------------

def run_engine1_single_coin(
    bars: list[research.Candle],
    funding_events: tuple[research.FundingEvent, ...],
    contract: research.ContractSpec,
    strategy_kind: str,
    *,
    eval_start_ms: int = COMMON_START_MS,
    initial_balance: Decimal = INITIAL_BALANCE,
    fee_rate: Decimal = BASE_FEE,
    slippage_bps: Decimal = BASE_SLIP,
    delay_1bar: bool = False,
) -> tuple[dict[int, Decimal], dict]:
    """Run exact preregistered TimeSeriesMomentum or DonchianEnsemble on one contract."""
    warmup_bars = 0
    for i, bar in enumerate(bars):
        if bar.open_time_ms >= eval_start_ms:
            warmup_bars = i
            break
    else:
        raise ValueError(f"eval_start_ms {eval_start_ms} past end of {contract.inst_id}")

    # Large contract cap so low-price coins (DOGE/TRX/ADA) are never artificially capped below vol target
    cap = D("100000000")

    def factory() -> research.Strategy:
        if strategy_kind == "tsmom":
            inner: research.Strategy = research_daily.TimeSeriesMomentum(1, cap, contract)
        elif strategy_kind == "donchian_ensemble":
            inner = research_daily.DonchianEnsemble(1, cap, contract)
        else:
            raise ValueError(f"unknown strategy_kind: {strategy_kind}")
        return research_robustness.Delayed(inner) if delay_1bar else inner

    cfg = research.BacktestConfig(
        contract=contract,
        timeframe_ms=BAR_MS,
        initial_balance=initial_balance,
        fee_rate=fee_rate,
        slippage_bps=slippage_bps,
        funding_events=funding_events,
    )
    res = research.backtest(strategy=factory, candles=bars, config=cfg, warmup_bars=warmup_bars)

    day_equity: dict[int, Decimal] = {}
    for pt in res.equity_curve:
        # Equity point at close_time belongs to that UTC day (pt.time_ms - 1 for exact midnight closes)
        d = _utc_day(pt.time_ms - 1) if pt.time_ms > res.evaluation_start_ms else _utc_day(pt.time_ms)
        day_equity[d] = pt.equity

    wiped = research_robustness.wiped_out(res) is not None
    # Note: in catos.research, funding_paid > 0 means trader paid funding -> funding_net_pnl = -funding_paid
    turnover = sum((abs(tr.quantity) * contract.base_per_contract * tr.price for tr in res.trades), ZERO)
    summary = summarize_daily_curve(
        day_equity,
        trades=len(res.trades),
        fees=res.performance.fees,
        funding_net=-res.performance.funding_paid,
        turnover=turnover,
        liquidated=wiped,
    )
    return day_equity, summary


def combine_independent_buckets(
    curves: dict[str, dict[int, Decimal]],
    weights: dict[str, Decimal],
    *,
    meta_list: list[dict] | None = None,
    initial_balance: Decimal = INITIAL_BALANCE,
) -> tuple[dict[int, Decimal], dict]:
    """Combine independent non-rebalanced sub-accounts (true Layer-1 multi-bot accounting)."""
    with localcontext(ACCOUNTING_CTX):
        common_days = sorted(set.intersection(*(set(curves[k]) for k in weights)))
        if len(common_days) < 2:
            raise ValueError("insufficient overlapping days to combine buckets")
        combined: dict[int, Decimal] = {}
        # Scale each sub-account from its initial day value to initial_balance * weight
        scales = {}
        for k, w in weights.items():
            s0 = curves[k][common_days[0]]
            scales[k] = (initial_balance * w) / s0 if s0 > ZERO else ZERO
        for d in common_days:
            combined[d] = sum((curves[k][d] * scales[k] for k in weights), ZERO)

        trades = sum((m["trades"] for m in meta_list), 0) if meta_list else 0
        fees = ZERO
        funding_net = ZERO
        interest = ZERO
        turnover = ZERO
        liq = False
        if meta_list:
            for m, (_, w) in zip(meta_list, weights.items()):
                fees += D(m["fees_paid"]) * w
                funding_net += D(m["funding_net_pnl"]) * w
                interest += D(m["margin_interest_paid"]) * w
                turnover += D(m["turnover_notional"]) * w
                liq = liq or bool(m["liquidated"])
        summary = summarize_daily_curve(
            combined,
            trades=trades,
            fees=fees,
            funding_net=funding_net,
            margin_interest=interest,
            turnover=turnover,
            liquidated=liq,
        )
        return combined, summary


# ---------------------------------------------------------------------------
# Generic Multi-Asset Decimal Engine (shared by Engines 2, 3, 4)
# Supports: Spot + SWAP, real funding, OKX 0.98 collateral haircut & USDT debt
# interest, intra-bar adverse liquidation check, and optional 1-bar fill delay.
# ---------------------------------------------------------------------------

def _run_multi_asset_engine(
    bundle: dict,
    *,
    eval_start_ms: int,
    initial_balance: Decimal,
    fee_rate: Decimal,
    slippage_bps: Decimal,
    delay_bars: int,
    apply_spot_margin_costs: bool,
    decide_fn,
) -> tuple[dict[int, Decimal], dict]:
    """Execute strict causal 4H multi-asset backtest.

    decide_fn(idx, ms, close_equity, positions, state) -> dict[str, Decimal] | None
      Returns desired symbol->notional mapping (positive long, negative short),
      or None to keep current positions unchanged.
    """
    with localcontext(ACCOUNTING_CTX):
        timeline: list[int] = bundle["timeline"]
        candles: dict[str, dict[int, bb.Bar]] = bundle["candles"]
        funding: dict[str, dict[int, Decimal]] = bundle["funding"]

        eval_start_idx = 0
        for i, ms in enumerate(timeline):
            if ms >= eval_start_ms:
                eval_start_idx = i
                break
        else:
            raise ValueError(f"eval_start_ms {eval_start_ms} past end of timeline")

        slip_frac = slippage_bps / BPS
        positions: dict[str, Decimal] = {}
        cash_usdt = initial_balance
        # Queue of (execute_at_idx, desired_notionals)
        pending_queue: list[tuple[int, dict[str, Decimal]]] = []

        fees_total = ZERO
        funding_total = ZERO
        interest_total = ZERO
        turnover_total = ZERO
        trades_count = 0
        liquidated = False

        day_equity: dict[int, Decimal] = {}
        state: dict = {"eval_start_idx": eval_start_idx}

        # Seed initial day equity at eval start open
        day_equity[_utc_day(timeline[eval_start_idx])] = initial_balance

        for idx in range(eval_start_idx, len(timeline)):
            ms = timeline[idx]

            # 1. Funding settlements at bar open (for non-spot legs)
            if not liquidated and positions:
                for sym, qty in list(positions.items()):
                    if qty == ZERO or sym == "BTC-USDT":
                        continue
                    fr = funding.get(sym, {}).get(ms)
                    if fr is not None:
                        sbar = candles[sym].get(ms)
                        mark = sbar.open if sbar is not None else candles[sym][timeline[idx - 1]].close
                        pnl_f = -qty * mark * fr
                        cash_usdt += pnl_f
                        funding_total += pnl_f

            # 2. Intra-bar adverse liquidation check
            if not liquidated and positions:
                spot_qty = positions.get("BTC-USDT", ZERO)
                btc_spot_bar = candles["BTC-USDT"][ms]
                worst_spot = spot_qty * btc_spot_bar.low if spot_qty > ZERO else ZERO
                worst_perp = ZERO
                gross_worst = worst_spot
                for sym, qty in positions.items():
                    if sym == "BTC-USDT" or qty == ZERO:
                        continue
                    sbar = candles[sym].get(ms)
                    if sbar is None:
                        continue
                    adverse_px = sbar.low if qty > ZERO else sbar.high
                    worst_perp += qty * adverse_px
                    gross_worst += abs(qty) * adverse_px
                discount = bb.OKX_BTC_DISCOUNT if (apply_spot_margin_costs and spot_qty > ZERO) else ONE
                worst_eq = cash_usdt + worst_spot * discount + worst_perp
                if worst_eq <= gross_worst * bb.PERP_MMR:
                    liquidated = True
                    cash_usdt = ZERO
                    positions.clear()
                    pending_queue.clear()

            # 3. OKX cross-currency USDT debt daily interest (when spot > equity)
            if not liquidated and apply_spot_margin_costs and positions.get("BTC-USDT", ZERO) > ZERO:
                spot_val = positions["BTC-USDT"] * candles["BTC-USDT"][ms].open
                open_eq = cash_usdt + spot_val + sum(
                    (q * candles[s][ms].open for s, q in positions.items() if s != "BTC-USDT" and ms in candles[s]),
                    ZERO,
                )
                usdt_debt = max(ZERO, spot_val - open_eq)
                if usdt_debt > ZERO:
                    bar_int = usdt_debt * (bb.OKX_USDT_DAILY_INTEREST / BARS_PER_DAY)
                    cash_usdt -= bar_int
                    interest_total += bar_int

            # 4. Execute any pending target scheduled for this bar open
            if not liquidated and pending_queue and pending_queue[0][0] <= idx:
                _, target_notionals = pending_queue.pop(0)
                # Keep only the most recent queued target if multiple arrived for same bar
                while pending_queue and pending_queue[0][0] <= idx:
                    _, target_notionals = pending_queue.pop(0)
                all_syms = set(positions) | set(target_notionals)
                for sym in sorted(all_syms):
                    sbar = candles[sym].get(ms)
                    if sbar is None or sbar.open <= ZERO:
                        continue
                    tgt_notional = target_notionals.get(sym, ZERO)
                    tgt_qty = tgt_notional / sbar.open
                    cur_qty = positions.get(sym, ZERO)
                    dq = tgt_qty - cur_qty
                    if abs(dq) * sbar.open < ONE:
                        continue
                    fill_px = sbar.open * (ONE + slip_frac) if dq > ZERO else sbar.open * (ONE - slip_frac)
                    trade_notional = abs(dq) * fill_px
                    fee = trade_notional * fee_rate
                    cash_usdt -= dq * fill_px + fee
                    positions[sym] = tgt_qty
                    if abs(positions[sym]) * sbar.open < D("0.01"):
                        positions.pop(sym, None)
                    fees_total += fee
                    turnover_total += trade_notional
                    trades_count += 1

            # 5. Mark-to-market equity at bar close
            if liquidated:
                close_eq = ZERO
            else:
                close_eq = cash_usdt
                for sym, qty in positions.items():
                    sbar = candles[sym].get(ms)
                    px = sbar.close if sbar is not None else candles[sym][timeline[idx - 1]].close
                    close_eq += qty * px

            day_equity[_utc_day(ms)] = close_eq

            if liquidated or close_eq <= ZERO or idx == len(timeline) - 1:
                continue

            # 6. Decision at bar close -> scheduled for idx + 1 + delay_bars open
            desired = decide_fn(idx, ms, close_eq, positions, state)
            if desired is not None:
                exec_idx = idx + 1 + delay_bars
                if exec_idx < len(timeline):
                    pending_queue.append((exec_idx, desired))

        summary = summarize_daily_curve(
            day_equity,
            trades=trades_count,
            fees=fees_total,
            funding_net=funding_total,
            margin_interest=interest_total,
            turnover=turnover_total,
            liquidated=liquidated,
        )
        return day_equity, summary


# ---------------------------------------------------------------------------
# Engine 2 (Layer 2): BTC Spot + Perp Delta-Neutral Funding Carry
# ---------------------------------------------------------------------------

def run_engine2_btc_carry(
    bundle: dict,
    *,
    gated: bool,
    eval_start_ms: int = COMMON_START_MS,
    initial_balance: Decimal = INITIAL_BALANCE,
    fee_rate: Decimal = BASE_FEE,
    slippage_bps: Decimal = BASE_SLIP,
    delay_bars: int = 0,
    lookback_events: int = 21,  # 7 days of 8h funding
    entry_ann_threshold: Decimal = D("0.03"),  # re-enter when 7d avg ann funding >= 3%
    exit_ann_threshold: Decimal = ZERO,  # exit when 7d avg ann funding < 0%
    rebalance_drift: Decimal = D("0.05"),
) -> tuple[dict[int, Decimal], dict]:
    """Delta-neutral BTC-USDT spot + short BTC-USDT-SWAP carry with real basis MTM."""
    timeline = bundle["timeline"]
    candles = bundle["candles"]
    funding_btc = bundle["funding"].get("BTC-USDT-SWAP", {})

    # Pre-build funding stream strictly causal up to each bar
    ev_history: list[Decimal] = []
    # Seed funding events strictly before eval_start_ms
    for ms in timeline:
        if ms >= eval_start_ms:
            break
        fr = funding_btc.get(ms)
        if fr is not None:
            ev_history.append(fr)

    # 3 * 365 = 1095 eight-hour periods per year
    ann_mult = D("1095")

    def decide(idx: int, ms: int, close_eq: Decimal, positions: dict[str, Decimal], state: dict):
        fr = funding_btc.get(ms)
        if fr is not None:
            ev_history.append(fr)

        active = state.get("carry_active", not gated)
        if gated and len(ev_history) >= lookback_events:
            avg_fr = sum(ev_history[-lookback_events:], ZERO) / D(lookback_events)
            ann_fr = avg_fr * ann_mult
            if active and ann_fr < exit_ann_threshold:
                active = False
            elif not active and ann_fr >= entry_ann_threshold:
                active = True
        state["carry_active"] = active

        if not active:
            if positions:
                return {}
            return None

        # Active: target 1.0x BTC-USDT long + 1.0x BTC-USDT-SWAP short
        target = {"BTC-USDT": close_eq, "BTC-USDT-SWAP": -close_eq}
        if not positions:
            return target

        # Rebalance weekly only if net delta or notional drifted > rebalance_drift
        if (idx - state["eval_start_idx"]) % 42 != 0:
            return None
        spot_n = positions.get("BTC-USDT", ZERO) * candles["BTC-USDT"][ms].close
        perp_n = positions.get("BTC-USDT-SWAP", ZERO) * candles["BTC-USDT-SWAP"][ms].close
        if (
            abs(spot_n - close_eq) / close_eq > rebalance_drift
            or abs(perp_n + close_eq) / close_eq > rebalance_drift
        ):
            return target
        return None

    return _run_multi_asset_engine(
        bundle,
        eval_start_ms=eval_start_ms,
        initial_balance=initial_balance,
        fee_rate=fee_rate,
        slippage_bps=slippage_bps,
        delay_bars=delay_bars,
        apply_spot_margin_costs=True,
        decide_fn=decide,
    )


# ---------------------------------------------------------------------------
# Engine 3 (Layer 2): 10-Coin Cross-Sectional Momentum Long-Short
# ---------------------------------------------------------------------------

def run_engine3_xsmom(
    bundle: dict,
    *,
    mom_bars: int = 168,  # 28 days on 4H
    vol_bars: int = 180,  # 30 days on 4H
    top_k: int = 2,
    bot_k: int = 2,
    gross_leverage: Decimal = ONE,  # 0.5x long + 0.5x short = 1.0x total
    eval_start_ms: int = COMMON_START_MS,
    initial_balance: Decimal = INITIAL_BALANCE,
    fee_rate: Decimal = BASE_FEE,
    slippage_bps: Decimal = BASE_SLIP,
    delay_bars: int = 0,
) -> tuple[dict[int, Decimal], dict]:
    """Weekly cross-sectional momentum: Long Top-K / Short Bottom-K inverse-vol weighted."""
    timeline = bundle["timeline"]
    candles = bundle["candles"]
    pool = ALL_10_SWAPS

    # Precompute exact Decimal O(1) prefix stats against BTC solely for fast 30D vol lookup
    with localcontext(ACCOUNTING_CTX):
        vol_prefix = {
            sym: bb._build_return_prefix_stats(timeline, candles["BTC-USDT-SWAP"], candles[sym])
            for sym in pool
        }

    def decide(idx: int, ms: int, close_eq: Decimal, positions: dict[str, Decimal], state: dict):
        # Weekly rebalance every 42 bars (7 days)
        if (idx - state["eval_start_idx"]) % 42 != 0:
            return None
        if idx < mom_bars:
            return None

        past_ms = timeline[idx - mom_bars]
        w_start = max(0, idx - vol_bars)
        scored: list[tuple[Decimal, str, Decimal]] = []
        for sym in pool:
            cur_bar = candles[sym].get(ms)
            past_bar = candles[sym].get(past_ms)
            if cur_bar is None or past_bar is None or past_bar.close <= ZERO:
                continue
            pstat = vol_prefix[sym]
            if (pstat.cnt[idx + 1] - pstat.cnt[w_start + 1]) < 29:
                continue
            vol_a, _ = pstat.query(w_start, idx)
            if vol_a <= ZERO:
                continue
            mom = cur_bar.close / past_bar.close - ONE
            scored.append((mom, sym, vol_a))

        if len(scored) < top_k + bot_k:
            return None

        scored.sort(key=lambda x: (x[0], x[1]))
        shorts = scored[:bot_k]
        longs = scored[-top_k:]

        half_gross = close_eq * gross_leverage / TWO
        long_raw = {sym: ONE / vol for _, sym, vol in longs}
        short_raw = {sym: ONE / vol for _, sym, vol in shorts}
        long_w = bb._normalize_with_cap(long_raw, None)
        short_w = bb._normalize_with_cap(short_raw, None)

        desired: dict[str, Decimal] = {}
        for sym, w in long_w.items():
            desired[sym] = half_gross * w
        for sym, w in short_w.items():
            desired[sym] = -(half_gross * w)
        return desired

    return _run_multi_asset_engine(
        bundle,
        eval_start_ms=eval_start_ms,
        initial_balance=initial_balance,
        fee_rate=fee_rate,
        slippage_bps=slippage_bps,
        delay_bars=delay_bars,
        apply_spot_margin_costs=False,
        decide_fn=decide,
    )


# ---------------------------------------------------------------------------
# Engine 4 (Layer 2): BTCDOM O4 Refined (Weekly + Both Legs Flatten to Cash)
# ---------------------------------------------------------------------------

def run_engine4_btcdom_cash_weekly(
    bundle: dict,
    *,
    weight_mode: str = "beta_neutral",  # "beta_neutral" | "inv_vol"
    eval_start_ms: int = COMMON_START_MS,
    initial_balance: Decimal = INITIAL_BALANCE,
    fee_rate: Decimal = BASE_FEE,
    slippage_bps: Decimal = BASE_SLIP,
    delay_bars: int = 0,
    regime_ma_bars: int = 180,
    regime_band: Decimal = D("0.03"),
    vol_lookback_bars: int = 540,
) -> tuple[dict[int, Decimal], dict]:
    """Refined BTCDOM O4: weekly rebalance + altseason switch flattens BOTH legs to USDT cash."""
    timeline = bundle["timeline"]
    candles = bundle["candles"]
    alt_pool = bb.CORE_7_ALTS

    with localcontext(ACCOUNTING_CTX):
        prefix_stats = {
            alt: bb._build_return_prefix_stats(timeline, candles["BTC-USDT"], candles[alt])
            for alt in alt_pool
        }

    # Pre-seed alt/btc ratio stream strictly prior to eval_start_ms
    ratios_stream: list[Decimal] = []
    for ms in timeline:
        if ms >= eval_start_ms:
            break
        bclose = candles["BTC-USDT"][ms].close
        rs = [candles[a][ms].close / bclose for a in alt_pool if ms in candles[a] and bclose > ZERO]
        if rs:
            ratios_stream.append(sum(rs, ZERO) / D(len(rs)))

    def decide(idx: int, ms: int, close_eq: Decimal, positions: dict[str, Decimal], state: dict):
        bclose = candles["BTC-USDT"][ms].close
        active_alts = [a for a in alt_pool if ms in candles[a]]
        if not active_alts or bclose <= ZERO:
            return None

        rs = [candles[a][ms].close / bclose for a in active_alts]
        ratios_stream.append(sum(rs, ZERO) / D(len(rs)))

        prev_regime = state.get("regime_active", True)
        regime_active = prev_regime
        if len(ratios_stream) >= regime_ma_bars:
            ma = sum(ratios_stream[-regime_ma_bars:], ZERO) / D(regime_ma_bars)
            cur = ratios_stream[-1]
            if regime_active and cur > ma * (ONE + regime_band):
                regime_active = False
            elif not regime_active and cur < ma * (ONE - regime_band):
                regime_active = True
        state["regime_active"] = regime_active

        flipped = (regime_active != prev_regime) or (idx == state["eval_start_idx"])
        weekly_due = ((idx - state["eval_start_idx"]) % 42 == 0)

        if not regime_active:
            # Key fix over legacy O4: flatten BOTH BTC spot and alt shorts to 100% USDT cash!
            if positions:
                return {}
            return None

        if not (flipped or weekly_due):
            return None

        w_start = max(0, idx - vol_lookback_bars)
        raw_weights: dict[str, Decimal] = {}
        betas: dict[str, Decimal] = {}
        for alt in active_alts:
            pstat = prefix_stats[alt]
            if (pstat.cnt[idx + 1] - pstat.cnt[w_start + 1]) < 29:
                continue
            vol_a, beta_a = pstat.query(w_start, idx)
            if vol_a <= ZERO:
                continue
            raw_weights[alt] = ONE / vol_a
            betas[alt] = beta_a

        weights = bb._normalize_with_cap(raw_weights, D("0.20"))
        if not weights:
            return None

        long_notional = close_eq
        if weight_mode == "beta_neutral":
            basket_beta = sum((weights[a] * betas[a] for a in weights), ZERO)
            short_ratio = min(ONE, max(D("0.4"), ONE / basket_beta)) if basket_beta > ZERO else ONE
            short_notional = long_notional * short_ratio
        else:
            short_notional = long_notional

        desired: dict[str, Decimal] = {"BTC-USDT": long_notional}
        for alt, w in weights.items():
            desired[alt] = -(short_notional * w)
        return desired

    return _run_multi_asset_engine(
        bundle,
        eval_start_ms=eval_start_ms,
        initial_balance=initial_balance,
        fee_rate=fee_rate,
        slippage_bps=slippage_bps,
        delay_bars=delay_bars,
        apply_spot_margin_costs=True,
        decide_fn=decide,
    )


# ---------------------------------------------------------------------------
# Correlation Matrix (exact Decimal Pearson over aligned daily returns)
# ---------------------------------------------------------------------------

def daily_return_series(day_equity: dict[int, Decimal]) -> dict[int, Decimal]:
    days = sorted(day_equity)
    out: dict[int, Decimal] = {}
    for d0, d1 in zip(days, days[1:]):
        if day_equity[d0] > ZERO:
            out[d1] = day_equity[d1] / day_equity[d0] - ONE
    return out


def compute_correlation_matrix(curves: dict[str, dict[int, Decimal]]) -> dict[str, dict[str, str]]:
    with localcontext(ACCOUNTING_CTX):
        rets = {k: daily_return_series(v) for k, v in curves.items()}
        keys = list(curves)
        matrix: dict[str, dict[str, str]] = {k: {} for k in keys}
        for a in keys:
            for b in keys:
                if a == b:
                    matrix[a][b] = "1.000"
                    continue
                common = sorted(set(rets[a]) & set(rets[b]))
                if len(common) < 10:
                    matrix[a][b] = "N/A"
                    continue
                xs = [rets[a][d] for d in common]
                ys = [rets[b][d] for d in common]
                n = D(len(common))
                mx = sum(xs, ZERO) / n
                my = sum(ys, ZERO) / n
                vx = sum(((x - mx) ** 2 for x in xs), ZERO)
                vy = sum(((y - my) ** 2 for y in ys), ZERO)
                if vx <= ZERO or vy <= ZERO:
                    matrix[a][b] = "0.000"
                else:
                    cov = sum(((x - mx) * (y - my) for x, y in zip(xs, ys)), ZERO)
                    corr = cov / (vx * vy).sqrt()
                    matrix[a][b] = str(round(corr, 3))
        return matrix


def run_btc_buy_and_hold(
    bundle: dict,
    *,
    eval_start_ms: int = COMMON_START_MS,
    initial_balance: Decimal = INITIAL_BALANCE,
) -> tuple[dict[int, Decimal], dict]:
    """1.0x BTC-USDT spot buy-and-hold reference benchmark (with entry fee/slippage)."""
    def decide(idx: int, ms: int, close_eq: Decimal, positions: dict[str, Decimal], state: dict):
        if idx == state["eval_start_idx"] and not positions:
            return {"BTC-USDT": close_eq}
        return None

    return _run_multi_asset_engine(
        bundle,
        eval_start_ms=eval_start_ms,
        initial_balance=initial_balance,
        fee_rate=BASE_FEE,
        slippage_bps=BASE_SLIP,
        delay_bars=0,
        apply_spot_margin_costs=False,
        decide_fn=decide,
    )


def run_full_suite(data_dir: Path) -> dict:
    bundle = bb.load_research_bundle(data_dir)
    catos_series = {sym: load_catos_candles_and_funding(data_dir, sym) for sym in ALL_10_SWAPS}
    specs = {sym: load_contract_spec(data_dir, sym, catos_series[sym][0]) for sym in ALL_10_SWAPS}

    common_curves: dict[str, dict[int, Decimal]] = {}
    engines_report: dict[str, dict] = {}

    # Benchmark: BTC 1x Buy & Hold
    bh_curve, bh_sum = run_btc_buy_and_hold(bundle, eval_start_ms=COMMON_START_MS)
    _, bh_full_sum = run_btc_buy_and_hold(bundle, eval_start_ms=FULL_START_MS)
    common_curves["BM_btc_hold_1x"] = bh_curve
    engines_report["BM_btc_hold_1x"] = {
        "layer": "benchmark",
        "title": "基準：BTC 現貨 1x 買進持有",
        "common_4y": bh_sum,
        "full_4_67y": bh_full_sum,
    }

    # --- Engine 1 (Layer 1): TSMOM & Donchian Ensemble across single / 4-majors / 9-coins ---
    def eval_e1_group(
        key: str,
        title: str,
        kind: str,
        coins: tuple[str, ...],
    ) -> dict[int, Decimal]:
        w = {c: ONE / D(len(coins)) for c in coins}
        per_coin_base: dict[str, dict] = {}
        curves_base: dict[str, dict[int, Decimal]] = {}
        curves_2x: dict[str, dict[int, Decimal]] = {}
        curves_delay: dict[str, dict[int, Decimal]] = {}
        metas_base: list[dict] = []
        metas_2x: list[dict] = []
        metas_delay: list[dict] = []

        for sym in coins:
            bars, fevents = catos_series[sym]
            cb, sb = run_engine1_single_coin(
                bars, fevents, specs[sym], kind,
                eval_start_ms=COMMON_START_MS, fee_rate=BASE_FEE, slippage_bps=BASE_SLIP, delay_1bar=False,
            )
            c2, s2 = run_engine1_single_coin(
                bars, fevents, specs[sym], kind,
                eval_start_ms=COMMON_START_MS, fee_rate=STRESS_FEE, slippage_bps=STRESS_SLIP, delay_1bar=False,
            )
            cd, sd = run_engine1_single_coin(
                bars, fevents, specs[sym], kind,
                eval_start_ms=COMMON_START_MS, fee_rate=BASE_FEE, slippage_bps=BASE_SLIP, delay_1bar=True,
            )
            curves_base[sym] = cb
            curves_2x[sym] = c2
            curves_delay[sym] = cd
            metas_base.append(sb)
            metas_2x.append(s2)
            metas_delay.append(sd)
            per_coin_base[sym] = {
                "total_return_pct": sb["total_return_pct"],
                "cagr_pct": sb["cagr_pct"],
                "max_drawdown_pct": sb["max_drawdown_pct"],
                "sharpe": sb["sharpe"],
                "funding_net_pnl": sb["funding_net_pnl"],
                "trades": sb["trades"],
            }

        comb_base, sum_base = combine_independent_buckets(curves_base, w, meta_list=metas_base)
        _, sum_2x = combine_independent_buckets(curves_2x, w, meta_list=metas_2x)
        _, sum_delay = combine_independent_buckets(curves_delay, w, meta_list=metas_delay)

        engines_report[key] = {
            "layer": "layer1_multi_bot",
            "title": title,
            "common_4y": sum_base,
            "stress_cost_2x": {
                "total_return_pct": sum_2x["total_return_pct"],
                "cagr_pct": sum_2x["cagr_pct"],
                "max_drawdown_pct": sum_2x["max_drawdown_pct"],
                "sharpe": sum_2x["sharpe"],
            },
            "stress_delay_1bar": {
                "total_return_pct": sum_delay["total_return_pct"],
                "cagr_pct": sum_delay["cagr_pct"],
                "max_drawdown_pct": sum_delay["max_drawdown_pct"],
                "sharpe": sum_delay["sharpe"],
            },
            "per_coin": per_coin_base,
        }
        return comb_base

    common_curves["E1a_tsmom_btc"] = eval_e1_group(
        "E1a_tsmom_btc", "引擎1a【層級1】：BTC 單幣 TSMOM（25%波動目標＋真實資金費）", "tsmom", ("BTC-USDT-SWAP",)
    )
    common_curves["E1b_tsmom_4majors"] = eval_e1_group(
        "E1b_tsmom_4majors", "引擎1b【層級1】：4大幣(BTC/ETH/SOL/XRP) 獨立 TSMOM Bot 組合", "tsmom", MAJORS_4
    )
    common_curves["E1c_tsmom_9coins"] = eval_e1_group(
        "E1c_tsmom_9coins", "引擎1c【層級1】：9幣獨立 TSMOM Bot 組合", "tsmom", FULL_9_SWAPS
    )
    common_curves["E1d_donchian_btc"] = eval_e1_group(
        "E1d_donchian_btc", "引擎1d【層級1】：BTC 單幣 Donchian 9週期集成（只做多＋真實資金費）", "donchian_ensemble", ("BTC-USDT-SWAP",)
    )
    common_curves["E1e_donchian_4majors"] = eval_e1_group(
        "E1e_donchian_4majors", "引擎1e【層級1】：4大幣獨立 Donchian 集成 Bot 組合", "donchian_ensemble", MAJORS_4
    )
    common_curves["E1f_donchian_9coins"] = eval_e1_group(
        "E1f_donchian_9coins", "引擎1f【層級1】：9幣獨立 Donchian 集成 Bot 組合", "donchian_ensemble", FULL_9_SWAPS
    )

    # Helper for Engines 2, 3, 4 (with common 4Y, full 4.67Y incl. 2022 bear, 2x cost, 1-bar delay)
    def eval_multi_engine(key: str, layer: str, title: str, runner, **kwargs) -> dict[int, Decimal]:
        c_base, s_base = runner(bundle, eval_start_ms=COMMON_START_MS, fee_rate=BASE_FEE, slippage_bps=BASE_SLIP, delay_bars=0, **kwargs)
        _, s_full = runner(bundle, eval_start_ms=FULL_START_MS, fee_rate=BASE_FEE, slippage_bps=BASE_SLIP, delay_bars=0, **kwargs)
        _, s_2x = runner(bundle, eval_start_ms=COMMON_START_MS, fee_rate=STRESS_FEE, slippage_bps=STRESS_SLIP, delay_bars=0, **kwargs)
        _, s_delay = runner(bundle, eval_start_ms=COMMON_START_MS, fee_rate=BASE_FEE, slippage_bps=BASE_SLIP, delay_bars=1, **kwargs)
        engines_report[key] = {
            "layer": layer,
            "title": title,
            "common_4y": s_base,
            "full_4_67y": s_full,
            "stress_cost_2x": {
                "total_return_pct": s_2x["total_return_pct"],
                "cagr_pct": s_2x["cagr_pct"],
                "max_drawdown_pct": s_2x["max_drawdown_pct"],
                "sharpe": s_2x["sharpe"],
            },
            "stress_delay_1bar": {
                "total_return_pct": s_delay["total_return_pct"],
                "cagr_pct": s_delay["cagr_pct"],
                "max_drawdown_pct": s_delay["max_drawdown_pct"],
                "sharpe": s_delay["sharpe"],
            },
        }
        return c_base

    # --- Engine 2 (Layer 2): Spot + Perp Delta-Neutral Carry ---
    common_curves["E2a_btc_carry_always_on"] = eval_multi_engine(
        "E2a_btc_carry_always_on",
        "layer2_spot_perp",
        "引擎2a【層級2】：BTC 現貨+永續長駐資金費套利（1x Delta中性）",
        run_engine2_btc_carry,
        gated=False,
    )
    common_curves["E2b_btc_carry_gated"] = eval_multi_engine(
        "E2b_btc_carry_gated",
        "layer2_spot_perp",
        "引擎2b【層級2】：BTC 現貨+永續帶負費率停機開關（Taker 5+2bps）",
        run_engine2_btc_carry,
        gated=True,
    )
    # Maker fee reference for gated carry (clearly labeled as Maker assumption)
    _, s_maker_4y = run_engine2_btc_carry(
        bundle, gated=True, eval_start_ms=COMMON_START_MS, fee_rate=MAKER_FEE, slippage_bps=MAKER_SLIP, delay_bars=0
    )
    _, s_maker_full = run_engine2_btc_carry(
        bundle, gated=True, eval_start_ms=FULL_START_MS, fee_rate=MAKER_FEE, slippage_bps=MAKER_SLIP, delay_bars=0
    )
    engines_report["E2c_btc_carry_gated_maker_ref"] = {
        "layer": "layer2_spot_perp_ref",
        "title": "引擎2c（參考假設）：同 E2b 改 Maker 掛單費率（2bps+0.5bps 滑價）",
        "common_4y": s_maker_4y,
        "full_4_67y": s_maker_full,
    }

    # --- Engine 3 (Layer 2): 10-Coin Cross-Sectional Momentum ---
    common_curves["E3a_xsmom_28d_top2_bot2"] = eval_multi_engine(
        "E3a_xsmom_28d_top2_bot2",
        "layer2_multi_swap",
        "引擎3a【層級2】：10幣跨截面動能（28D、週調、多最強2/空最弱2、1x）",
        run_engine3_xsmom,
        mom_bars=168,
    )
    common_curves["E3b_xsmom_14d_top2_bot2"] = eval_multi_engine(
        "E3b_xsmom_14d_top2_bot2",
        "layer2_multi_swap",
        "引擎3b【層級2】：10幣跨截面動能（14D、週調、多最強2/空最弱2、1x）",
        run_engine3_xsmom,
        mom_bars=84,
    )

    # --- Engine 4 (Layer 2): BTCDOM O4 Cash-Safe Weekly ---
    common_curves["E4a_btcdom_o4_beta_cash"] = eval_multi_engine(
        "E4a_btcdom_o4_beta_cash",
        "layer2_spot_perp_basket",
        "引擎4a【層級2】：BTCDOM O4 改良版（Beta中性＋週調＋山寨季雙腿退現金）",
        run_engine4_btcdom_cash_weekly,
        weight_mode="beta_neutral",
    )
    common_curves["E4b_btcdom_o4_invvol_cash"] = eval_multi_engine(
        "E4b_btcdom_o4_invvol_cash",
        "layer2_spot_perp_basket",
        "引擎4b【層級2】：BTCDOM O4 改良版（逆波動＋週調＋山寨季雙腿退現金）",
        run_engine4_btcdom_cash_weekly,
        weight_mode="inv_vol",
    )

    # --- Correlation Matrix across primary candidates (Common 4Y) ---
    corr_keys = [
        "BM_btc_hold_1x",
        "E1a_tsmom_btc",
        "E1b_tsmom_4majors",
        "E1c_tsmom_9coins",
        "E1e_donchian_4majors",
        "E2a_btc_carry_always_on",
        "E2b_btc_carry_gated",
        "E3a_xsmom_28d_top2_bot2",
        "E4a_btcdom_o4_beta_cash",
    ]
    corr_matrix = compute_correlation_matrix({k: common_curves[k] for k in corr_keys})

    # --- Starter Core Portfolio Combinations (independent non-rebalanced buckets, Common 4Y) ---
    portfolios: dict[str, dict] = {}
    portfolio_specs = [
        (
            "P1_layer1_only_trend_combo",
            "套餐P1【純層級1最快落地】：50% 4大幣 TSMOM + 50% 4大幣 Donchian 集成",
            {"E1b_tsmom_4majors": D("0.50"), "E1e_donchian_4majors": D("0.50")},
        ),
        (
            "P2_carry_plus_tsmom_4majors",
            "套餐P2【收租＋趨勢雙核心】：50% BTC資金費套利(長駐) + 50% 4大幣 TSMOM",
            {"E2a_btc_carry_always_on": D("0.50"), "E1b_tsmom_4majors": D("0.50")},
        ),
        (
            "P3_carry_plus_tsmom_9coins",
            "套餐P3【收租＋9幣分散趨勢】：50% BTC資金費套利(長駐) + 50% 9幣 TSMOM",
            {"E2a_btc_carry_always_on": D("0.50"), "E1c_tsmom_9coins": D("0.50")},
        ),
        (
            "P4_all_weather_3engine",
            "套餐P4【三引擎全週期】：40% 資金費套利 + 40% 9幣 TSMOM + 20% 28D跨截面動能",
            {
                "E2a_btc_carry_always_on": D("0.40"),
                "E1c_tsmom_9coins": D("0.40"),
                "E3a_xsmom_28d_top2_bot2": D("0.20"),
            },
        ),
        (
            "P5_carry_tsmom_btcdom_o4",
            "套餐P5【收租＋趨勢＋O4改良】：40% 資金費套利 + 40% 9幣 TSMOM + 20% BTCDOM O4退現金",
            {
                "E2a_btc_carry_always_on": D("0.40"),
                "E1c_tsmom_9coins": D("0.40"),
                "E4a_btcdom_o4_beta_cash": D("0.20"),
            },
        ),
        (
            "P6_carry_plus_btc_tsmom",
            "套餐P6【極簡BTC雙核心】：50% BTC資金費套利(長駐) + 50% BTC TSMOM",
            {
                "E2a_btc_carry_always_on": D("0.50"),
                "E1a_tsmom_btc": D("0.50"),
            },
        ),
        (
            "P7_carry_tsmom_donchian9",
            "套餐P7【三核穩健旗艦】：40% BTC資金費套利 + 30% 9幣 TSMOM + 30% 9幣 Donchian集成",
            {
                "E2a_btc_carry_always_on": D("0.40"),
                "E1c_tsmom_9coins": D("0.30"),
                "E1f_donchian_9coins": D("0.30"),
            },
        ),
    ]
    for pkey, ptitle, pweights in portfolio_specs:
        _, psum = combine_independent_buckets(
            common_curves,
            pweights,
            meta_list=[engines_report[k]["common_4y"] for k in pweights],
        )
        portfolios[pkey] = {
            "title": ptitle,
            "weights": {k: str(v) for k, v in pweights.items()},
            "common_4y": psum,
        }

    return {
        "data_dir": str(data_dir),
        "common_window_start_utc": "2023-01-01",
        "full_window_start_utc": "2022-04-01",
        "end_utc": "2026-12-01",
        "engines": engines_report,
        "correlation_matrix_common_4y": corr_matrix,
        "portfolios_common_4y": portfolios,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate 4 CatOS starter core strategy engines on 5Y OKX 4H data.")
    parser.add_argument("--data-dir", default="data/okx/btcdom-research")
    parser.add_argument("--out-json", default=None)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    result = run_full_suite(Path(args.data_dir))
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out_json:
        out_path = Path(args.out_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text + "\n", encoding="utf-8", newline="\n")
    if args.quiet:
        print(f"DONE engines={len(result['engines'])} portfolios={len(result['portfolios_common_4y'])}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
