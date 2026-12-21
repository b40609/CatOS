"""CatOS V2 Stage 1 & Stage 2 5-Year Empirical Showdown on Real OKX Data.

Runs strictly read-only against the 5-year local OKX archive (`candles_4h.csv` + `funding_full.csv` across
10 USDT-SWAPs, zero network calls, zero touches to port 8770 or `C:\\dev\\CatOS`).

Every candidate strategy & upgraded portfolio runs:
  - 1,000x MCPT (Circular Time-Shift + 5D Synchronized Block Permutation)
  - DSR (via `catos.research_overfit`, empirical family variance + conservative std=0.35)
  - CSCV PBO (via `catos.research_overfit.pbo_cscv`, 8 blocks = 70 splits across parameter grid)
  - 4H / 24H execution latency stress test
  - 5-year full-cycle (including 2022 bear market where warmup permits) & aligned 4-year (1,457d) comparison
  - Yearly & 2025-2026 choppy/bear regime breakdown
"""

from __future__ import annotations

import argparse
import json
import math
import random
import statistics
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from catos import research_overfit as overfit
from catos.v2_strategies import (
    CARVER_DEFAULT_4SPEEDS,
    V2Dataset,
    build_carver_ewmac_weights,
    build_funding_reversion_weights,
    build_ibs_reversion_weights,
    build_xsmom_fip_weights,
    combine_strategies_carver_idm,
    load_v2_dataset,
    simulate_ibs_4h_daily_returns,
)
from catos_lite.ledger import DAY_MS
from catos_lite.strategies import TREND_9_SWAPS
from tools.strategy_robustness_audit import (
    DIRECTIONAL_WEIGHTS,
    FOUR_H_MS,
    SQRT_365,
    _combine_weights,
    build_donchian_weights,
    build_tsmom_weights,
    build_xsmom_weights,
    compute_dsr_report,
    run_lag_stress_test,
    run_mcpt,
    simulate_weights_returns,
    summarize_returns,
)

DEFAULT_OUT = REPO / "outputs" / "v2-empirical-20261208" / "results.json"


def _moments_dict(rets: list[float]) -> dict[str, float]:
    m = overfit.moments(rets)
    return {"skewness": round(m.skew, 3), "kurtosis": round(m.kurtosis, 3)}


def _yearly_breakdown(dates: list[str], rets: list[float]) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    years = sorted({d[:4] for d in dates})
    for yr in years:
        sub = [r for d, r in zip(dates, rets) if d.startswith(yr)]
        if len(sub) >= 10:
            out[yr] = summarize_returns(sub)
    # Also compute combined 2025-2026 choppy window explicitly
    sub_25_26 = [r for d, r in zip(dates, rets) if d >= "2025-01-01"]
    if len(sub_25_26) >= 10:
        out["2025_2026_chop"] = summarize_returns(sub_25_26)
    return out


def _corr(a: list[float], b: list[float]) -> float:
    n = min(len(a), len(b))
    if n < 3:
        return 0.0
    xa = a[:n]
    xb = b[:n]
    ma = sum(xa) / n
    mb = sum(xb) / n
    sa = math.sqrt(sum((v - ma) ** 2 for v in xa))
    sb = math.sqrt(sum((v - mb) ** 2 for v in xb))
    if sa <= 1e-14 or sb <= 1e-14:
        return 0.0
    return round(sum((va - ma) * (vb - mb) for va, vb in zip(xa, xb)) / (sa * sb), 3)


def _eval_family_pbo(series_list: list[list[float]]) -> dict[str, Any]:
    per_bar_srs = [overfit.sharpe(r) for r in series_list]
    ann_srs = [sr * SQRT_365 for sr in per_bar_srs]
    pbo = overfit.pbo_cscv(series_list, blocks=8)
    pos_cnt = sum(1 for r in series_list if summarize_returns(r)["total_return_pct"] > 0.0)
    return {
        "grid_size": len(series_list),
        "positive_trials": pos_cnt,
        "positive_ratio_pct": round(pos_cnt / len(series_list) * 100.0, 1) if series_list else 0.0,
        "median_sharpe": round(statistics.median(ann_srs), 3) if ann_srs else 0.0,
        "max_sharpe": round(max(ann_srs), 3) if ann_srs else 0.0,
        "min_sharpe": round(min(ann_srs), 3) if ann_srs else 0.0,
        "cscv_pbo": (
            {
                "pbo": round(pbo["pbo"], 4),
                "prob_oos_loss": round(pbo["prob_oos_loss"], 4),
                "logit_median": round(pbo["logit_median"], 4),
                "splits": pbo["splits"],
            }
            if pbo is not None
            else None
        ),
        "per_bar_sharpes": per_bar_srs,
    }


def run_mcpt_4h_ibs(
    v2: V2Dataset,
    *,
    start_idx: int,
    end_idx: int,
    coins: tuple[str, ...] = TREND_9_SWAPS,
    ibs_entry: float = 0.15,
    ibs_exit: float = 0.75,
    regime_ema_bars: int = 600,
    max_hold_bars: int = 9,
    fee_bps: float = 5.0,
    n_perms: int = 1000,
    seed: int = 42,
) -> dict[str, Any]:
    """Exact 4H-resolution MCPT (Circular Shift excluding +-90 bars=15d, plus 30-bar=5d Block Permutation)."""
    ds = v2.audit_ds
    active_coins = [s for s in coins if v2.bars_4h.get(s)]
    fee_rate = fee_bps / 10_000.0
    alpha = 2.0 / (regime_ema_bars + 1.0)

    state_by_sym_ct: dict[str, dict[int, float]] = {}
    bar_by_sym_ct: dict[str, dict[int, Any]] = {}
    for sym in active_coins:
        bars = v2.bars_4h[sym]
        ema = 0.0
        ema_init = False
        holding = 0
        rets_buf: list[float] = []
        s_map: dict[int, float] = {}
        b_map: dict[int, Any] = {}
        for i, b in enumerate(bars):
            b_map[b.close_time_ms] = b
            if b.close <= 0.0:
                continue
            ema = b.close if not ema_init else (ema + alpha * (b.close - ema))
            ema_init = True
            if i > 0 and bars[i - 1].close > 0.0:
                rets_buf.append((b.close / bars[i - 1].close) - 1.0)
                if len(rets_buf) > 90:
                    rets_buf.pop(0)
            if i < regime_ema_bars or len(rets_buf) < 30:
                s_map[b.close_time_ms] = 0.0
                continue
            rng = b.high - b.low
            ibs = ((b.close - b.low) / rng) if rng > 1e-12 else 0.5
            if holding > 0:
                if ibs >= ibs_exit or b.close > bars[i - 1].high or holding >= max_hold_bars or b.close < ema * 0.95:
                    holding = 0
                else:
                    holding += 1
            else:
                if b.close > ema and ibs < ibs_entry:
                    holding = 1
            if holding > 0:
                mu = sum(rets_buf) / len(rets_buf)
                var = sum((x - mu) ** 2 for x in rets_buf) / (len(rets_buf) - 1)
                ann_vol = math.sqrt(max(var, 1e-10)) * math.sqrt(365.0 * 6.0)
                s_map[b.close_time_ms] = min(0.25, 0.12 / ann_vol)
            else:
                s_map[b.close_time_ms] = 0.0
        state_by_sym_ct[sym] = s_map
        bar_by_sym_ct[sym] = b_map

    # Build 4H step arrays across [start_idx .. end_idx)
    sym_idx = {s: i for i, s in enumerate(active_coins)}
    sparse_held_4h: list[list[tuple[int, float]]] = []
    fee_4h: list[float] = []
    asset_ret_4h: list[list[float]] = []
    held: dict[str, float] = {}

    for idx in range(start_idx, end_idx):
        t0 = ds.common_days[idx] + DAY_MS
        for s4 in range(6):
            td = t0 + s4 * FOUR_H_MS
            tn = td + FOUR_H_MS
            target = {s: state_by_sym_ct[s].get(td, 0.0) for s in active_coins if state_by_sym_ct[s].get(td, 0.0) > 1e-5}
            gross = sum(target.values())
            if gross > 0.80 and gross > 0.0:
                sc = 0.80 / gross
                target = {k: v * sc for k, v in target.items()}
            turnover = sum(abs(target.get(s, 0.0) - held.get(s, 0.0)) for s in set(held) | set(target))
            fee_4h.append(turnover * fee_rate)
            held = target
            sparse_held_4h.append([(sym_idx[s], w) for s, w in held.items()])

            row: list[float] = []
            for s in active_coins:
                b0 = bar_by_sym_ct[s].get(td)
                b1 = bar_by_sym_ct[s].get(tn)
                if b0 is None or b1 is None or b0.close <= 0.0:
                    row.append(0.0)
                else:
                    fr = v2.funding_events_by_sym[s].get(tn, 0.0)
                    row.append(((b1.close / b0.close) - 1.0) - fr)
            asset_ret_4h.append(row)

    n4 = len(asset_ret_4h)
    n_days = end_idx - start_idx

    def _eval_4h_perm(p_idx: list[int]) -> tuple[float, float]:
        eq = 1.0
        s1 = 0.0
        s2 = 0.0
        for d in range(n_days):
            deq = 1.0
            base = d * 6
            for k in range(6):
                st = base + k
                row = asset_ret_4h[p_idx[st]]
                pnl = 0.0
                for si, w in sparse_held_4h[st]:
                    pnl += w * row[si]
                deq *= max(1e-6, 1.0 + pnl - fee_4h[st])
            dr = deq - 1.0
            eq = max(1e-6, eq * (1.0 + dr))
            s1 += dr
            s2 += dr * dr
        mean = s1 / n_days
        var = max(0.0, (s2 - n_days * mean * mean) / (n_days - 1))
        sh = (mean / math.sqrt(var)) * SQRT_365 if var > 1e-18 else 0.0
        return sh, (eq - 1.0) * 100.0

    real_sh, real_tot = _eval_4h_perm(list(range(n4)))
    rng = random.Random(seed)

    valid_shifts = list(range(90, max(91, n4 - 90)))
    circ_shs: list[float] = []
    c_ge_s = 0
    c_ge_r = 0
    for _ in range(n_perms):
        shf = rng.choice(valid_shifts)
        p_idx = [(i + shf) % n4 for i in range(n4)]
        sh, tot = _eval_4h_perm(p_idx)
        circ_shs.append(sh)
        if sh >= real_sh:
            c_ge_s += 1
        if tot >= real_tot:
            c_ge_r += 1

    blk_len = 30  # 30 * 4H = 5 days
    blocks = [list(range(i, min(i + blk_len, n4))) for i in range(0, n4, blk_len)]
    blk_shs: list[float] = []
    b_ge_s = 0
    b_ge_r = 0
    for _ in range(n_perms):
        order = list(range(len(blocks)))
        rng.shuffle(order)
        p_idx = [idx for bi in order for idx in blocks[bi]]
        sh, tot = _eval_4h_perm(p_idx)
        blk_shs.append(sh)
        if sh >= real_sh:
            b_ge_s += 1
        if tot >= real_tot:
            b_ge_r += 1

    pcs = (1 + c_ge_s) / (1 + n_perms)
    pcr = (1 + c_ge_r) / (1 + n_perms)
    pbs = (1 + b_ge_s) / (1 + n_perms)
    pbr = (1 + b_ge_r) / (1 + n_perms)
    return {
        "n_perms": n_perms,
        "seed": seed,
        "block_size_days": 5,
        "real_sharpe": round(real_sh, 3),
        "real_total_return_pct": round(real_tot, 2),
        "circular_shift": {
            "p_value_sharpe": round(pcs, 4),
            "p_value_return": round(pcr, 4),
            "null_median_sharpe": round(statistics.median(circ_shs), 3),
            "null_p95_sharpe": round(sorted(circ_shs)[int(0.95 * len(circ_shs))], 3),
            "significant_5pct": pcs < 0.05,
        },
        "block_permutation": {
            "p_value_sharpe": round(pbs, 4),
            "p_value_return": round(pbr, 4),
            "null_median_sharpe": round(statistics.median(blk_shs), 3),
            "null_p95_sharpe": round(sorted(blk_shs)[int(0.95 * len(blk_shs))], 3),
            "significant_5pct": pbs < 0.05,
        },
    }


def _gate_verdict(
    *,
    sharpe: float,
    mcpt_circ_p: float,
    mcpt_blk_p: float,
    pbo_val: float | None,
    lag_24h_ret_pct: float,
    is_protection_leg: bool = False,
) -> dict[str, Any]:
    """Strict honest gatekeeper verdict for V2 candidate strategies."""
    reasons: list[str] = []
    passed = True

    if sharpe <= 0.0:
        passed = False
        reasons.append(f"Sharpe={sharpe:.3f} <= 0（扣費與資金費後無正期望）")

    # Single-leg MCPT p-value gate: < 0.05 strict pass; for orthogonal low-exposure hedge leg check < 0.05
    if mcpt_circ_p >= 0.05 or mcpt_blk_p >= 0.05:
        passed = False
        reasons.append(f"MCPT 未雙過 p < 0.05（circ={mcpt_circ_p:.4f}, blk={mcpt_blk_p:.4f}）")

    if pbo_val is not None and pbo_val > 0.30:
        passed = False
        reasons.append(f"CSCV PBO={pbo_val:.4f} > 0.30（過擬合風險過高）")

    min_ret = 50.0 if is_protection_leg else 70.0
    if lag_24h_ret_pct < min_ret:
        passed = False
        reasons.append(f"24H 延遲保留率 {lag_24h_ret_pct:.1f}% < {min_ret:.0f}%（訊號衰減過快）")

    if passed:
        if pbo_val is not None:
            verdict_str = "PASS_CANDIDATE"
            ok_reasons = ["通過正 Sharpe、MCPT 雙置換 p < 0.05、家族網格 CSCV PBO <= 0.30 與 24H 延遲壓測（DSR 列報供判讀）"]
        else:
            verdict_str = "PASS_CANDIDATE_NO_PBO"
            ok_reasons = ["通過正 Sharpe、MCPT 雙置換 p < 0.05 與 24H 延遲壓測（預註冊固定組合未做權重網格選參，CSCV PBO 未於組合層計算；DSR 列報供判讀）"]
    else:
        verdict_str = "FAIL"
        ok_reasons = reasons

    return {
        "verdict": verdict_str,
        "passed": passed,
        "pbo_evaluated": pbo_val is not None,
        "reasons": ok_reasons,
    }


def evaluate_weight_candidate(
    ds,
    dates: list[str],
    sid: str,
    weights: list[dict[str, float]],
    *,
    start_idx: int,
    fee_bps: float,
    family_srs: list[float],
    family_pbo: dict[str, Any] | None,
    n_perms: int,
    seed: int,
    is_protection_leg: bool = False,
) -> tuple[list[float], dict[str, Any]]:
    rets = simulate_weights_returns(ds, weights, start_idx=start_idx, fee_bps=fee_bps)
    base = summarize_returns(rets)
    mom = _moments_dict(rets)
    mcpt = run_mcpt(ds, weights, start_idx=start_idx, fee_bps=fee_bps, n_perms=n_perms, seed=seed)
    dsr = compute_dsr_report(rets, empirical_trial_sharpes=family_srs)
    lag = run_lag_stress_test(ds, weights, start_idx=start_idx, fee_bps=fee_bps)
    yearly = _yearly_breakdown(dates, rets)
    pbo_val = family_pbo["cscv_pbo"]["pbo"] if (family_pbo and family_pbo.get("cscv_pbo")) else None
    gate = _gate_verdict(
        sharpe=base["sharpe"],
        mcpt_circ_p=mcpt["circular_shift"]["p_value_sharpe"],
        mcpt_blk_p=mcpt["block_permutation"]["p_value_sharpe"],
        pbo_val=pbo_val,
        lag_24h_ret_pct=lag["intraday_4h_delay"]["24h"]["sharpe_retention_pct"],
        is_protection_leg=is_protection_leg,
    )
    return rets, {
        "strategy_id": sid,
        "fee_bps": fee_bps,
        "baseline": {**base, **mom},
        "yearly": yearly,
        "mcpt": mcpt,
        "dsr": dsr,
        "family_pbo": {k: v for k, v in (family_pbo or {}).items() if k != "per_bar_sharpes"} if family_pbo else None,
        "lag_stress": lag,
        "gate": gate,
    }


def run_study(*, n_perms: int = 1000, seed: int = 42, out_path: Path = DEFAULT_OUT) -> dict[str, Any]:
    t0 = time.monotonic()
    v2 = load_v2_dataset()
    store, ds = v2.store, v2.audit_ds
    n_total = len(ds.common_days)

    # Primary apples-to-apples window matching 2026-12-06 baseline report (366d warmup + 1,457d eval = 5.00 yrs data)
    start_idx = 366
    end_idx = n_total - 1
    eval_dates = ds.dates[start_idx:end_idx]

    # Extended 5-year full-cycle window (65d warmup -> covers Feb 2022 LUNA/FTX bear crash through Dec 2026 = 1,758d)
    ext_start_idx = 65
    ext_dates = ds.dates[ext_start_idx:end_idx]

    print(f"[1/6] 資料載入完成: 總日數={n_total} ({ds.dates[0]} ~ {ds.dates[-1]}), 主對決視窗={eval_dates[0]}~{eval_dates[-1]} ({len(eval_dates)}d)")

    # -------------------------------------------------------------------------
    # 0. Existing Production Baselines (Exact replication check)
    # -------------------------------------------------------------------------
    w_tsmom_base = build_tsmom_weights(store, start_idx=start_idx, end_idx=end_idx)
    w_donchian_base = build_donchian_weights(ds, start_idx=start_idx, end_idx=end_idx, stateless_window=260)
    w_xsmom_base = build_xsmom_weights(store, start_idx=start_idx, end_idx=end_idx)
    w_3core_base = _combine_weights(
        {"core_tsmom_1d": w_tsmom_base, "donchian_ens_9": w_donchian_base, "xsmom_14d_stagger7": w_xsmom_base},
        DIRECTIONAL_WEIGHTS,
        leverage=1.0,
    )

    # Baseline family variances
    xsmom_base_grid_rets: list[list[float]] = []
    for md in (7, 10, 14, 21, 30):
        for tk in (1, 2, 3):
            wb = build_xsmom_weights(store, start_idx=start_idx, end_idx=end_idx, mom_days=md, top_k=tk)
            xsmom_base_grid_rets.append(simulate_weights_returns(ds, wb, start_idx=start_idx, fee_bps=5.0))
    xsmom_base_pbo = _eval_family_pbo(xsmom_base_grid_rets)

    tsmom_base_grid_rets: list[list[float]] = []
    for hz in ((15, 60, 180), (20, 60, 240), (30, 91, 365), (45, 120, 365), (14, 45, 180), (60, 180, 365)):
        for cap in (0.35, 0.45, 0.60):
            wt = build_tsmom_weights(store, start_idx=start_idx, end_idx=end_idx, horizons=hz, max_leverage=cap, use_exact_decimal=False)
            tsmom_base_grid_rets.append(simulate_weights_returns(ds, wt, start_idx=start_idx, fee_bps=5.0))
    tsmom_base_pbo = _eval_family_pbo(tsmom_base_grid_rets)

    donch_base_grid_rets: list[list[float]] = []
    for en in (10, 15, 20, 30, 40, 60, 90, 120, 180, 240):
        for ex in (5, 10, 15, 20, 30, 45, 60, 90, 120):
            if ex < en:
                wd = build_donchian_weights(ds, channels=((en, ex),), start_idx=start_idx, end_idx=end_idx)
                donch_base_grid_rets.append(simulate_weights_returns(ds, wd, start_idx=start_idx, fee_bps=7.0))
    donch_base_pbo = _eval_family_pbo(donch_base_grid_rets)

    results_map: dict[str, Any] = {}
    rets_map: dict[str, list[float]] = {}

    for i_b, (sid, w, fee, fam_pbo) in enumerate(
        [
            ("core_tsmom_1d_base", w_tsmom_base, 5.0, tsmom_base_pbo),
            ("donchian_ens_9_base", w_donchian_base, 7.0, donch_base_pbo),
            ("xsmom_14d_stagger7_base", w_xsmom_base, 5.0, xsmom_base_pbo),
        ]
    ):
        r, rep = evaluate_weight_candidate(
            ds,
            eval_dates,
            sid,
            w,
            start_idx=start_idx,
            fee_bps=fee,
            family_srs=fam_pbo["per_bar_sharpes"],
            family_pbo=fam_pbo,
            n_perms=n_perms,
            seed=seed + i_b,
        )
        rets_map[sid] = r
        results_map[sid] = rep

    r_3core, rep_3core = evaluate_weight_candidate(
        ds,
        eval_dates,
        "directional_3core_base",
        w_3core_base,
        start_idx=start_idx,
        fee_bps=5.66,
        family_srs=(
            tsmom_base_pbo["per_bar_sharpes"]
            + donch_base_pbo["per_bar_sharpes"]
            + xsmom_base_pbo["per_bar_sharpes"]
        ),
        family_pbo=None,
        n_perms=n_perms,
        seed=seed + 3,
    )
    rets_map["directional_3core_base"] = r_3core
    results_map["directional_3core_base"] = rep_3core
    print(f"[2/6] 基線復現完成: 3core Sh={rep_3core['baseline']['sharpe']} MDD={rep_3core['baseline']['max_drawdown_pct']}%")

    # -------------------------------------------------------------------------
    # Stage 1-A: Alpha Architect Two-Stage FIP XSMOM
    # -------------------------------------------------------------------------
    #Stage 1-A pure 1D FIP symmetric grid (comparable to base 15-cell 1D XSMOM grid) + 4H subbar grid
    fip_1d_grid_rets: list[list[float]] = []
    for md in (10, 14, 21, 28):
        for ck in (4, 5):
            for icap in (0.00, 0.05, 0.15):
                wf1 = build_xsmom_fip_weights(
                    v2,
                    start_idx=start_idx,
                    end_idx=end_idx,
                    mom_days=md,
                    cand_k=ck,
                    long_id_cap=icap + 0.05,
                    short_id_cap=icap,
                    subbar="1d",
                )
                fip_1d_grid_rets.append(simulate_weights_returns(ds, wf1, start_idx=start_idx, fee_bps=5.0))
    fip_1d_family_pbo = _eval_family_pbo(fip_1d_grid_rets)

    fip_4h_grid_rets: list[list[float]] = []
    for md in (10, 14, 21, 28):
        for ck in (4, 5):
            for icap in (0.00, 0.05, 0.15):
                wf4 = build_xsmom_fip_weights(
                    v2,
                    start_idx=start_idx,
                    end_idx=end_idx,
                    mom_days=md,
                    cand_k=ck,
                    long_id_cap=icap + 0.05,
                    short_id_cap=icap,
                    subbar="4h",
                )
                fip_4h_grid_rets.append(simulate_weights_returns(ds, wf4, start_idx=start_idx, fee_bps=5.0))
    fip_family_pbo = _eval_family_pbo(fip_4h_grid_rets)

    # Pre-registered canonical FIP 14D (direct 1-to-1 drop-in replacement for xsmom_14d_stagger7)
    w_xsmom_fip_14d_4h = build_xsmom_fip_weights(
        v2,
        start_idx=start_idx,
        end_idx=end_idx,
        mom_days=14,
        cand_k=4,
        long_id_cap=0.05,
        short_id_cap=0.00,
        subbar="4h",
    )
    w_xsmom_fip_14d_1d = build_xsmom_fip_weights(
        v2,
        start_idx=start_idx,
        end_idx=end_idx,
        mom_days=14,
        cand_k=4,
        long_id_cap=0.05,
        short_id_cap=0.00,
        subbar="1d",
    )
    w_xsmom_fip_21d_4h = build_xsmom_fip_weights(
        v2,
        start_idx=start_idx,
        end_idx=end_idx,
        mom_days=21,
        cand_k=4,
        long_id_cap=0.05,
        short_id_cap=0.00,
        subbar="4h",
    )

    for j, (sid, wf, fpbo) in enumerate(
        [
            ("xsmom_fip_14d_4h", w_xsmom_fip_14d_4h, fip_family_pbo),
            ("xsmom_fip_14d_1d", w_xsmom_fip_14d_1d, fip_1d_family_pbo),
            ("xsmom_fip_21d_4h", w_xsmom_fip_21d_4h, fip_family_pbo),
        ]
    ):
        r, rep = evaluate_weight_candidate(
            ds,
            eval_dates,
            sid,
            wf,
            start_idx=start_idx,
            fee_bps=5.0,
            family_srs=fpbo["per_bar_sharpes"],
            family_pbo=fpbo,
            n_perms=n_perms,
            seed=seed + 10 + j,
        )
        rets_map[sid] = r
        results_map[sid] = rep

    # Extended 4.82-year full-cycle check (including 2022 bear market crash) for XSMOM base vs FIP (1D & 4H)
    w_xsmom_base_5y = build_xsmom_weights(store, start_idx=ext_start_idx, end_idx=end_idx)
    r_xsmom_base_5y = simulate_weights_returns(ds, w_xsmom_base_5y, start_idx=ext_start_idx, fee_bps=5.0)
    w_xsmom_fip1d_5y = build_xsmom_fip_weights(
        v2, start_idx=ext_start_idx, end_idx=end_idx, mom_days=14, cand_k=4, long_id_cap=0.05, short_id_cap=0.00, subbar="1d"
    )
    r_xsmom_fip1d_5y = simulate_weights_returns(ds, w_xsmom_fip1d_5y, start_idx=ext_start_idx, fee_bps=5.0)
    w_xsmom_fip_5y = build_xsmom_fip_weights(
        v2, start_idx=ext_start_idx, end_idx=end_idx, mom_days=14, cand_k=4, long_id_cap=0.05, short_id_cap=0.00, subbar="4h"
    )
    r_xsmom_fip_5y = simulate_weights_returns(ds, w_xsmom_fip_5y, start_idx=ext_start_idx, fee_bps=5.0)
    full_5y_xsmom_compare = {
        "window": f"{ext_dates[0]} ~ {ext_dates[-1]} ({len(ext_dates)}d, 含 2022 大熊市)",
        "xsmom_14d_base": {**summarize_returns(r_xsmom_base_5y), **_moments_dict(r_xsmom_base_5y), "yearly": _yearly_breakdown(ext_dates, r_xsmom_base_5y)},
        "xsmom_fip_14d_1d": {**summarize_returns(r_xsmom_fip1d_5y), **_moments_dict(r_xsmom_fip1d_5y), "yearly": _yearly_breakdown(ext_dates, r_xsmom_fip1d_5y)},
        "xsmom_fip_14d_4h": {**summarize_returns(r_xsmom_fip_5y), **_moments_dict(r_xsmom_fip_5y), "yearly": _yearly_breakdown(ext_dates, r_xsmom_fip_5y)},
    }
    print(
        f"[3/6] Stage 1-A FIP 完成: 原版偏度={results_map['xsmom_14d_stagger7_base']['baseline']['skewness']} "
        f"-> FIP(4H) 偏度={results_map['xsmom_fip_14d_4h']['baseline']['skewness']} "
        f"Sh={results_map['xsmom_fip_14d_4h']['baseline']['sharpe']} MDD={results_map['xsmom_fip_14d_4h']['baseline']['max_drawdown_pct']}%"
    )

    # -------------------------------------------------------------------------
    # Stage 1-B: Rob Carver 4-Speed EWMAC [-20, +20] + FDM/IDM + SPRING 3D
    # -------------------------------------------------------------------------
    speed_sets = (
        ((4, 16), (8, 32), (16, 64), (32, 128)),
        ((8, 32), (16, 64), (32, 128), (64, 256)),
        ((4, 16), (16, 64), (32, 128), (64, 256)),
        ((8, 32), (16, 64), (32, 128)),
    )
    carver_9_grid_rets: list[list[float]] = []
    for sp_set in speed_sets:
        for tvol in (0.20, 0.25, 0.30):
            for spr in (0, 2, 3, 4):
                wc = build_carver_ewmac_weights(
                    ds,
                    start_idx=start_idx,
                    end_idx=end_idx,
                    coins=TREND_9_SWAPS,
                    speeds=sp_set,
                    target_ann_vol=tvol,
                    long_only=True,
                    spring_confirm_days=spr,
                    use_idm=True,
                )
                carver_9_grid_rets.append(simulate_weights_returns(ds, wc, start_idx=start_idx, fee_bps=7.0))
    carver_9_pbo = _eval_family_pbo(carver_9_grid_rets)

    carver_btc_grid_rets: list[list[float]] = []
    for sp_set in speed_sets:
        for cap in (0.35, 0.45, 0.60):
            for spr in (0, 3):
                wb_c = build_carver_ewmac_weights(
                    ds,
                    start_idx=start_idx,
                    end_idx=end_idx,
                    coins=("BTC-USDT-SWAP",),
                    speeds=sp_set,
                    target_ann_vol=0.25,
                    max_coin_leverage=cap,
                    max_gross_leverage=cap,
                    long_only=False,
                    spring_confirm_days=spr,
                    use_idm=False,
                )
                carver_btc_grid_rets.append(simulate_weights_returns(ds, wb_c, start_idx=start_idx, fee_bps=5.0))
    carver_btc_pbo = _eval_family_pbo(carver_btc_grid_rets)

    # Canonical Carver 9-coin Long-Only (vs donchian_ens_9 at identical 7.0 bps Taker cost)
    w_carver9_raw = build_carver_ewmac_weights(
        ds, start_idx=start_idx, end_idx=end_idx, coins=TREND_9_SWAPS, speeds=CARVER_DEFAULT_4SPEEDS,
        long_only=True, spring_confirm_days=0, use_idm=True,
    )
    w_carver9_spring3 = build_carver_ewmac_weights(
        ds, start_idx=start_idx, end_idx=end_idx, coins=TREND_9_SWAPS, speeds=CARVER_DEFAULT_4SPEEDS,
        long_only=True, spring_confirm_days=3, use_idm=True,
    )
    w_carver9_fast_raw = build_carver_ewmac_weights(
        ds, start_idx=start_idx, end_idx=end_idx, coins=TREND_9_SWAPS,
        speeds=((4, 16), (8, 32), (16, 64), (32, 128)),
        long_only=True, spring_confirm_days=0, use_idm=True,
    )
    w_carver9_fast_spring3 = build_carver_ewmac_weights(
        ds, start_idx=start_idx, end_idx=end_idx, coins=TREND_9_SWAPS,
        speeds=((4, 16), (8, 32), (16, 64), (32, 128)),
        long_only=True, spring_confirm_days=3, use_idm=True,
    )
    # Canonical Carver BTC Long/Short (vs core_tsmom_1d at identical 5.0 bps & 0.45x cap)
    w_carver_btc_raw = build_carver_ewmac_weights(
        ds, start_idx=start_idx, end_idx=end_idx, coins=("BTC-USDT-SWAP",), speeds=CARVER_DEFAULT_4SPEEDS,
        max_coin_leverage=0.45, max_gross_leverage=0.45, long_only=False, spring_confirm_days=0, use_idm=False,
    )
    w_carver_btc_spring3 = build_carver_ewmac_weights(
        ds, start_idx=start_idx, end_idx=end_idx, coins=("BTC-USDT-SWAP",), speeds=CARVER_DEFAULT_4SPEEDS,
        max_coin_leverage=0.45, max_gross_leverage=0.45, long_only=False, spring_confirm_days=3, use_idm=False,
    )

    for k_i, (sid, wc, fee, fam_pbo) in enumerate(
        [
            ("carver_ewmac_9_idm", w_carver9_raw, 7.0, carver_9_pbo),
            ("carver_ewmac_9_idm_spring3d", w_carver9_spring3, 7.0, carver_9_pbo),
            ("carver_ewmac_9_fast_idm", w_carver9_fast_raw, 7.0, carver_9_pbo),
            ("carver_ewmac_9_fast_idm_spring3d", w_carver9_fast_spring3, 7.0, carver_9_pbo),
            ("carver_ewmac_btc_1d", w_carver_btc_raw, 5.0, carver_btc_pbo),
            ("carver_ewmac_btc_1d_spring3d", w_carver_btc_spring3, 5.0, carver_btc_pbo),
        ]
    ):
        r, rep = evaluate_weight_candidate(
            ds,
            eval_dates,
            sid,
            wc,
            start_idx=start_idx,
            fee_bps=fee,
            family_srs=fam_pbo["per_bar_sharpes"],
            family_pbo=fam_pbo,
            n_perms=n_perms,
            seed=seed + 20 + k_i,
        )
        rets_map[sid] = r
        results_map[sid] = rep

    print(
        f"[4/6] Stage 1-B Carver EWMAC 完成: "
        f"9幣 EWMAC+IDM Sh={results_map['carver_ewmac_9_idm']['baseline']['sharpe']}, "
        f"+SPRING3D Sh={results_map['carver_ewmac_9_idm_spring3d']['baseline']['sharpe']}, "
        f"BTC EWMAC Sh={results_map['carver_ewmac_btc_1d']['baseline']['sharpe']}, "
        f"+SPRING3D Sh={results_map['carver_ewmac_btc_1d_spring3d']['baseline']['sharpe']}"
    )

    # -------------------------------------------------------------------------
    # Stage 2-A: Quantitativo Uptrend `IBS < 0.15` Mean-Reversion (1D & 4H)
    # -------------------------------------------------------------------------
    ibs_1d_grid_rets: list[list[float]] = []
    for entry_th in (0.10, 0.15, 0.20, 0.25):
        for exit_th in (0.60, 0.70, 0.80):
            for sma_n in (100, 150, 200):
                wi = build_ibs_reversion_weights(
                    ds, start_idx=start_idx, end_idx=end_idx, coins=TREND_9_SWAPS,
                    ibs_entry=entry_th, ibs_exit=exit_th, regime_sma=sma_n,
                )
                ibs_1d_grid_rets.append(simulate_weights_returns(ds, wi, start_idx=start_idx, fee_bps=5.0))
    ibs_1d_pbo = _eval_family_pbo(ibs_1d_grid_rets)

    w_ibs_1d_9 = build_ibs_reversion_weights(
        ds, start_idx=start_idx, end_idx=end_idx, coins=TREND_9_SWAPS,
        ibs_entry=0.15, ibs_exit=0.70, regime_sma=200,
    )
    w_ibs_1d_btc_eth = build_ibs_reversion_weights(
        ds, start_idx=start_idx, end_idx=end_idx, coins=("BTC-USDT-SWAP", "ETH-USDT-SWAP"),
        ibs_entry=0.15, ibs_exit=0.70, regime_sma=200, max_coin_leverage=0.45,
    )

    for m_i, (sid, wi) in enumerate([("ibs_uptrend_1d_9coins", w_ibs_1d_9), ("ibs_uptrend_1d_btc_eth", w_ibs_1d_btc_eth)]):
        r, rep = evaluate_weight_candidate(
            ds,
            eval_dates,
            sid,
            wi,
            start_idx=start_idx,
            fee_bps=5.0,
            family_srs=ibs_1d_pbo["per_bar_sharpes"],
            family_pbo=ibs_1d_pbo,
            n_perms=n_perms,
            seed=seed + 30 + m_i,
            is_protection_leg=True,
        )
        rets_map[sid] = r
        results_map[sid] = rep

    # 4H IBS family & canonical run
    ibs_4h_grid_rets: list[list[float]] = []
    for entry_th in (0.10, 0.15, 0.20):
        for exit_th in (0.65, 0.75, 0.85):
            for ema_b in (300, 600, 900):
                r4, _ = simulate_ibs_4h_daily_returns(
                    v2, start_idx=start_idx, end_idx=end_idx, coins=TREND_9_SWAPS,
                    ibs_entry=entry_th, ibs_exit=exit_th, regime_ema_bars=ema_b, fee_bps=5.0,
                )
                ibs_4h_grid_rets.append(r4)
    ibs_4h_pbo = _eval_family_pbo(ibs_4h_grid_rets)

    r_ibs_4h, _ = simulate_ibs_4h_daily_returns(
        v2, start_idx=start_idx, end_idx=end_idx, coins=TREND_9_SWAPS,
        ibs_entry=0.15, ibs_exit=0.75, regime_ema_bars=600, fee_bps=5.0, delay_4h_bars=0,
    )
    r_ibs_4h_lag4, _ = simulate_ibs_4h_daily_returns(
        v2, start_idx=start_idx, end_idx=end_idx, coins=TREND_9_SWAPS,
        ibs_entry=0.15, ibs_exit=0.75, regime_ema_bars=600, fee_bps=5.0, delay_4h_bars=1,
    )
    r_ibs_4h_lag24, _ = simulate_ibs_4h_daily_returns(
        v2, start_idx=start_idx, end_idx=end_idx, coins=TREND_9_SWAPS,
        ibs_entry=0.15, ibs_exit=0.75, regime_ema_bars=600, fee_bps=5.0, delay_4h_bars=6,
    )
    base_ibs4 = summarize_returns(r_ibs_4h)
    st_lag4 = summarize_returns(r_ibs_4h_lag4)
    st_lag24 = summarize_returns(r_ibs_4h_lag24)
    b_sh4 = base_ibs4["sharpe"]
    st_lag4["sharpe_retention_pct"] = round((st_lag4["sharpe"] / b_sh4 * 100.0), 1) if abs(b_sh4) > 1e-6 else 0.0
    st_lag24["sharpe_retention_pct"] = round((st_lag24["sharpe"] / b_sh4 * 100.0), 1) if abs(b_sh4) > 1e-6 else 0.0
    mcpt_ibs4 = run_mcpt_4h_ibs(v2, start_idx=start_idx, end_idx=end_idx, n_perms=n_perms, seed=seed + 35)
    dsr_ibs4 = compute_dsr_report(r_ibs_4h, empirical_trial_sharpes=ibs_4h_pbo["per_bar_sharpes"])
    pbo_ibs4_val = ibs_4h_pbo["cscv_pbo"]["pbo"] if ibs_4h_pbo["cscv_pbo"] else None
    rets_map["ibs_uptrend_4h_9coins"] = r_ibs_4h
    results_map["ibs_uptrend_4h_9coins"] = {
        "strategy_id": "ibs_uptrend_4h_9coins",
        "fee_bps": 5.0,
        "baseline": {**base_ibs4, **_moments_dict(r_ibs_4h)},
        "yearly": _yearly_breakdown(eval_dates, r_ibs_4h),
        "mcpt": mcpt_ibs4,
        "dsr": dsr_ibs4,
        "family_pbo": {k: v for k, v in ibs_4h_pbo.items() if k != "per_bar_sharpes"},
        "lag_stress": {"intraday_4h_delay": {"0h": base_ibs4, "4h": st_lag4, "24h": st_lag24}},
        "gate": _gate_verdict(
            sharpe=b_sh4,
            mcpt_circ_p=mcpt_ibs4["circular_shift"]["p_value_sharpe"],
            mcpt_blk_p=mcpt_ibs4["block_permutation"]["p_value_sharpe"],
            pbo_val=pbo_ibs4_val,
            lag_24h_ret_pct=st_lag24["sharpe_retention_pct"],
            is_protection_leg=True,
        ),
    }

    # -------------------------------------------------------------------------
    # Stage 2-B: Extreme Funding-Rate Contrarian Reversion
    # -------------------------------------------------------------------------
    fund_grid_rets: list[list[float]] = []
    for lb in (30, 60, 90):
        for ze in (1.5, 1.75, 2.0, 2.5):
            for md_mode in ("panic_long", "symmetric"):
                w_fg = build_funding_reversion_weights(
                    ds, start_idx=start_idx, end_idx=end_idx, lookback_days=lb, z_entry=ze, mode=md_mode
                )
                fund_grid_rets.append(simulate_weights_returns(ds, w_fg, start_idx=start_idx, fee_bps=5.0))
    fund_pbo = _eval_family_pbo(fund_grid_rets)

    w_fund_panic = build_funding_reversion_weights(
        ds, start_idx=start_idx, end_idx=end_idx, lookback_days=60, z_entry=1.75, mode="panic_long"
    )
    w_fund_sym = build_funding_reversion_weights(
        ds, start_idx=start_idx, end_idx=end_idx, lookback_days=60, z_entry=1.75, mode="symmetric"
    )

    for f_i, (sid, w_f) in enumerate([("funding_rev_panic_long", w_fund_panic), ("funding_rev_symmetric", w_fund_sym)]):
        r, rep = evaluate_weight_candidate(
            ds,
            eval_dates,
            sid,
            w_f,
            start_idx=start_idx,
            fee_bps=5.0,
            family_srs=fund_pbo["per_bar_sharpes"],
            family_pbo=fund_pbo,
            n_perms=n_perms,
            seed=seed + 40 + f_i,
            is_protection_leg=True,
        )
        rets_map[sid] = r
        results_map[sid] = rep

    print(
        f"[5/6] Stage 2 保護腿完成: "
        f"IBS_1D_9 Sh={results_map['ibs_uptrend_1d_9coins']['baseline']['sharpe']}, "
        f"IBS_1D_BTCETH Sh={results_map['ibs_uptrend_1d_btc_eth']['baseline']['sharpe']}, "
        f"IBS_4H_9 Sh={results_map['ibs_uptrend_4h_9coins']['baseline']['sharpe']}, "
        f"Fund_Panic Sh={results_map['funding_rev_panic_long']['baseline']['sharpe']}, "
        f"Fund_Sym Sh={results_map['funding_rev_symmetric']['baseline']['sharpe']}"
    )

    # Diagnostic check on IBS: 0-fee gross returns vs 5-bps net returns to distinguish microstructure failure vs fee drag
    ibs_gross_vs_net_diagnostic = {
        "ibs_1d_9coins_0bps_gross": summarize_returns(simulate_weights_returns(ds, w_ibs_1d_9, start_idx=start_idx, fee_bps=0.0)),
        "ibs_1d_9coins_5bps_net": results_map["ibs_uptrend_1d_9coins"]["baseline"],
        "ibs_1d_btc_eth_0bps_gross": summarize_returns(simulate_weights_returns(ds, w_ibs_1d_btc_eth, start_idx=start_idx, fee_bps=0.0)),
        "ibs_1d_btc_eth_5bps_net": results_map["ibs_uptrend_1d_btc_eth"]["baseline"],
    }

    # -------------------------------------------------------------------------
    # Portfolio Showdown: Clean Ablation & 4-Core Upgrades
    # -------------------------------------------------------------------------
    # A. Clean single-variable upgrade: V1 3-Core with ONLY XSMOM upgraded to 1D FIP (31/30/30)
    w_v2_ablation_fip1d = _combine_weights(
        {
            "core_tsmom_1d": w_tsmom_base,
            "donchian_ens_9": w_donchian_base,
            "xsmom_fip_14d_1d": w_xsmom_fip_14d_1d,
        },
        {"core_tsmom_1d": 31.0 / 91.0, "donchian_ens_9": 30.0 / 91.0, "xsmom_fip_14d_1d": 30.0 / 91.0},
        leverage=1.0,
    )
    # B. V2 Dual-upgraded 3-Core Fixed (TSMOM + Carver Fast 4-speed EWMAC+IDM+SPRING3D + XSMOM FIP 1D)
    w_v2_3core_fixed = _combine_weights(
        {
            "core_tsmom_1d": w_tsmom_base,
            "carver_9_fast_spring3": w_carver9_fast_spring3,
            "xsmom_fip_14d_1d": w_xsmom_fip_14d_1d,
        },
        {"core_tsmom_1d": 31.0 / 91.0, "carver_9_fast_spring3": 30.0 / 91.0, "xsmom_fip_14d_1d": 30.0 / 91.0},
        leverage=1.0,
    )
    # C. V2 Dual-upgraded 3-Core with Carver Cross-Strategy IDM Risk Budget
    w_v2_3core_idm = combine_strategies_carver_idm(
        {
            "core_tsmom_1d": w_tsmom_base,
            "carver_9_fast_spring3": w_carver9_fast_spring3,
            "xsmom_fip_14d_1d": w_xsmom_fip_14d_1d,
        },
        {
            "core_tsmom_1d": rets_map["core_tsmom_1d_base"],
            "carver_9_fast_spring3": rets_map["carver_ewmac_9_fast_idm_spring3d"],
            "xsmom_fip_14d_1d": rets_map["xsmom_fip_14d_1d"],
        },
        {"core_tsmom_1d": 0.34, "carver_9_fast_spring3": 0.33, "xsmom_fip_14d_1d": 0.33},
        target_portfolio_vol=0.13,
    )
    # D. Current V1 3-Core + IBS 1D Protection Leg (honest check showing failed leg dilutes Sharpe)
    w_v1_plus_ibs_4core = _combine_weights(
        {
            "core_tsmom_1d": w_tsmom_base,
            "donchian_ens_9": w_donchian_base,
            "xsmom_14d": w_xsmom_base,
            "ibs_1d": w_ibs_1d_9,
        },
        {"core_tsmom_1d": 0.26, "donchian_ens_9": 0.25, "xsmom_14d": 0.25, "ibs_1d": 0.24},
        leverage=1.0,
    )
    # E. Current V1 3-Core + Funding Panic Long Protection Leg (27/26/26/21)
    w_v1_plus_funding_4core = _combine_weights(
        {
            "core_tsmom_1d": w_tsmom_base,
            "donchian_ens_9": w_donchian_base,
            "xsmom_14d": w_xsmom_base,
            "fund_panic": w_fund_panic,
        },
        {"core_tsmom_1d": 0.27, "donchian_ens_9": 0.27, "xsmom_14d": 0.26, "fund_panic": 0.20},
        leverage=1.0,
    )
    # F. Full V2 4-Core (TSMOM + Carver Fast EWMAC+IDM+SPRING3D + XSMOM FIP 1D + Funding Panic Long 20%)
    w_v2_4core_funding = _combine_weights(
        {
            "core_tsmom_1d": w_tsmom_base,
            "carver_9_fast_spring3": w_carver9_fast_spring3,
            "xsmom_fip_14d_1d": w_xsmom_fip_14d_1d,
            "fund_panic": w_fund_panic,
        },
        {"core_tsmom_1d": 0.27, "carver_9_fast_spring3": 0.27, "xsmom_fip_14d_1d": 0.26, "fund_panic": 0.20},
        leverage=1.0,
    )
    # G. Full V2 4-Core with Carver Cross-Strategy IDM Risk Budget
    w_v2_4core_idm = combine_strategies_carver_idm(
        {
            "core_tsmom_1d": w_tsmom_base,
            "carver_9_fast_spring3": w_carver9_fast_spring3,
            "xsmom_fip_14d_1d": w_xsmom_fip_14d_1d,
            "fund_panic": w_fund_panic,
        },
        {
            "core_tsmom_1d": rets_map["core_tsmom_1d_base"],
            "carver_9_fast_spring3": rets_map["carver_ewmac_9_fast_idm_spring3d"],
            "xsmom_fip_14d_1d": rets_map["xsmom_fip_14d_1d"],
            "fund_panic": rets_map["funding_rev_panic_long"],
        },
        {"core_tsmom_1d": 0.28, "carver_9_fast_spring3": 0.27, "xsmom_fip_14d_1d": 0.27, "fund_panic": 0.18},
        target_portfolio_vol=0.13,
    )

    srs_ablation_fip = (
        tsmom_base_pbo["per_bar_sharpes"] + donch_base_pbo["per_bar_sharpes"] + fip_1d_family_pbo["per_bar_sharpes"]
    )
    srs_v2_3core = (
        tsmom_base_pbo["per_bar_sharpes"] + carver_9_pbo["per_bar_sharpes"] + fip_1d_family_pbo["per_bar_sharpes"]
    )
    srs_v1_ibs = (
        tsmom_base_pbo["per_bar_sharpes"] + donch_base_pbo["per_bar_sharpes"] + xsmom_base_pbo["per_bar_sharpes"] + ibs_1d_pbo["per_bar_sharpes"]
    )
    srs_v1_fund = (
        tsmom_base_pbo["per_bar_sharpes"] + donch_base_pbo["per_bar_sharpes"] + xsmom_base_pbo["per_bar_sharpes"] + fund_pbo["per_bar_sharpes"]
    )
    srs_v2_4core_fund = srs_v2_3core + fund_pbo["per_bar_sharpes"]

    for p_i, (pid, wp, pfee, fam_srs) in enumerate(
        [
            ("portfolio_v2_ablation_fip1d", w_v2_ablation_fip1d, 5.66, srs_ablation_fip),
            ("portfolio_v2_3core_fixed", w_v2_3core_fixed, 5.66, srs_v2_3core),
            ("portfolio_v2_3core_carver_idm", w_v2_3core_idm, 5.66, srs_v2_3core),
            ("portfolio_v1_plus_ibs_4core", w_v1_plus_ibs_4core, 5.50, srs_v1_ibs),
            ("portfolio_v1_plus_funding_4core", w_v1_plus_funding_4core, 5.54, srs_v1_fund),
            ("portfolio_v2_4core_funding", w_v2_4core_funding, 5.54, srs_v2_4core_fund),
            ("portfolio_v2_4core_carver_idm", w_v2_4core_idm, 5.54, srs_v2_4core_fund),
        ]
    ):
        r, rep = evaluate_weight_candidate(
            ds,
            eval_dates,
            pid,
            wp,
            start_idx=start_idx,
            fee_bps=pfee,
            family_srs=fam_srs,
            family_pbo=None,
            n_perms=n_perms,
            seed=seed + 60 + p_i,
        )
        rets_map[pid] = r
        results_map[pid] = rep

    # Full correlation matrix across old & new legs
    corr_keys = [
        "core_tsmom_1d_base",
        "donchian_ens_9_base",
        "xsmom_14d_stagger7_base",
        "directional_3core_base",
        "xsmom_fip_14d_1d",
        "xsmom_fip_14d_4h",
        "carver_ewmac_9_idm_spring3d",
        "carver_ewmac_9_fast_idm_spring3d",
        "carver_ewmac_btc_1d_spring3d",
        "ibs_uptrend_1d_9coins",
        "ibs_uptrend_4h_9coins",
        "funding_rev_panic_long",
        "funding_rev_symmetric",
    ]
    corr_matrix: dict[str, dict[str, float]] = {}
    for ka in corr_keys:
        corr_matrix[ka] = {kb: _corr(rets_map[ka], rets_map[kb]) for kb in corr_keys}

    # Also compute 2025-2026 choppy sub-period correlations with 3-core
    chop_idx = next((i for i, d in enumerate(eval_dates) if d >= "2025-01-01"), 0)
    chop_corr_with_3core = {
        k: _corr(rets_map[k][chop_idx:], rets_map["directional_3core_base"][chop_idx:])
        for k in corr_keys
    }

    payload = {
        "schema": "catos.v2_empirical_study.v1",
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "elapsed_seconds": round(time.monotonic() - t0, 2),
        "eval_window": {
            "start_date": eval_dates[0],
            "end_date": eval_dates[-1],
            "eval_days": len(eval_dates),
            "warmup_days": start_idx,
            "full_archive_span": f"{ds.dates[0]} ~ {ds.dates[-1]} ({n_total} days, 5.00 years)",
        },
        "config": {"n_perms": n_perms, "seed": seed},
        "results": results_map,
        "ibs_gross_vs_net_diagnostic": ibs_gross_vs_net_diagnostic,
        "full_5y_xsmom_including_2022_bear": full_5y_xsmom_compare,
        "correlation_matrix": corr_matrix,
        "chop_2025_2026_corr_with_v1_3core": chop_corr_with_3core,
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[6/6] 全套實證寫入 {out_path} (耗時 {payload['elapsed_seconds']}s)")
    return payload


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--perms", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args(argv)
    res = run_study(n_perms=args.perms, seed=args.seed, out_path=args.out)

    print("\n=== 關鍵實證總覽 (2022-12-05 ~ 2026-12-01, 1457d) ===")
    for k, info in res["results"].items():
        b = info["baseline"]
        mc = info["mcpt"]
        dsr30 = info["dsr"]["dsr_empirical_variance"]["N=30"]["dsr"]
        pbo = info["family_pbo"]["cscv_pbo"]["pbo"] if (info.get("family_pbo") and info["family_pbo"].get("cscv_pbo")) else "-"
        c2526 = info["yearly"].get("2025_2026_chop", {}).get("total_return_pct", 0.0)
        print(
            f"{k:34s} | CAGR={b['cagr_pct']:+6.2f}% Sh={b['sharpe']:6.3f} MDD={b['max_drawdown_pct']:5.2f}% "
            f"Skew={b['skewness']:+6.2f} Kurt={b['kurtosis']:5.1f} | 25-26={c2526:+6.2f}% "
            f"| MCPT({mc['circular_shift']['p_value_sharpe']:.4f}/{mc['block_permutation']['p_value_sharpe']:.4f}) "
            f"| DSR30={dsr30!s:6s} PBO={pbo!s:6s} | {info['gate']['verdict']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
