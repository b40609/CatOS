"""CatOS V2 Top-Tier Quantitative Backtest OS:
  1. Declarative No-Code Backtest Spec Engine (with Deterministic Canonical Spec Echo & SHA-256)
  2. Unified Multi-Coin Multi-Strategy Portfolio Backtest Workbench (Cross-Margin Netting, Real Funding,
     Intraday Adverse Margin/Liquidation Check, Carver IDM Risk Budgeting & MCPT/DSR/PBO/Lag Gates)

Strictly enforces the 2026-12-07 project boundary: only whitelisted crypto `USDT-SWAP` contracts are
accepted; US stocks/ETFs/13F and unisolated X-Perps are rejected at the schema layer.
Zero network calls, zero touches to live/demo ledgers or port 8770.
"""

from __future__ import annotations

import copy
import hashlib
import itertools
import json
import math
from typing import Any

from catos import research_overfit as overfit
from catos.v2_strategies import (
    V2Dataset,
    build_carver_ewmac_weights,
    build_funding_reversion_weights,
    build_ibs_4h_eod_weights,
    build_ibs_reversion_weights,
    build_xsmom_fip_weights,
    combine_strategies_carver_idm,
    load_v2_dataset,
)
from catos_lite.strategies import ALL_10_SWAPS, TREND_9_SWAPS
from tools.strategy_robustness_audit import (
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

DECLARATIVE_SPEC_VERSION = "catos.declarative_backtest.v1"
PORTFOLIO_SPEC_VERSION = "catos.portfolio_workbench.v1"
ALLOWED_CRYPTO_SWAPS: frozenset[str] = frozenset(ALL_10_SWAPS)
UNIVERSE_MACROS: dict[str, tuple[str, ...]] = {
    "BTC_ONLY": ("BTC-USDT-SWAP",),
    "BTC_ETH": ("BTC-USDT-SWAP", "ETH-USDT-SWAP"),
    "TREND_9_SWAPS": TREND_9_SWAPS,
    "ALL_10_SWAPS": ALL_10_SWAPS,
}

# Explicit 12-07 project boundary blocklist keywords (US equities / ETFs / unisolated TradFi perps)
FORBIDDEN_TRADFI_TICKERS: frozenset[str] = frozenset(
    {
        "SPY", "QQQ", "IWM", "DIA", "TLT", "GLD", "IBIT", "FBTC", "MSTR", "COIN",
        "NVDA", "AAPL", "MSFT", "TSLA", "AMZN", "GOOG", "GOOGL", "META", "AMD", "SMCI",
    }
)

MAX_GRID_TRIALS = 128
MAX_MCPT_PERMS = 5000

SUPPORTED_SIGNAL_FAMILIES: dict[str, dict[str, Any]] = {
    "tsmom": {
        "description": "時間序列多週期動量符號投票（如 30/91/365D）",
        "defaults": {"horizons": [30, 91, 365]},
    },
    "donchian": {
        "description": "多通道唐奇安突破集成（純多，無前視高低點突破）",
        "defaults": {
            "channels": [[10, 5], [20, 10], [30, 15], [40, 20], [60, 30], [90, 45], [120, 60], [180, 90], [240, 120]],
            "stateless_window": 260,
        },
    },
    "xsmom": {
        "description": "截面強多弱空動量（支援多相位每日輪動 Stagger）",
        "defaults": {"mom_days": 14, "vol_days": 30, "top_k": 2, "stagger_tranches": 7},
    },
    "xsmom_fip": {
        "description": "Alpha Architect 兩階段 FIP（溫水煮青蛙資訊離散度）截面動量濾網",
        "defaults": {
            "mom_days": 14,
            "vol_days": 30,
            "cand_k": 4,
            "top_k": 2,
            "bot_k": 2,
            "long_id_cap": 0.05,
            "short_id_cap": 0.00,
            "subbar": "1d",
            "require_trend_sign": True,
            "short_crash_vol_ratio_cap": 2.2,
            "stagger_tranches": 7,
        },
    },
    "carver_ewmac": {
        "description": "Rob Carver 連續多速 EWMAC [-20,+20] + 混合波動率 + FDM/IDM + SPRING 防洗盤確認",
        "defaults": {
            "speeds": [[4, 16], [8, 32], [16, 64], [32, 128]],
            "fdm": 1.26,
            "forecast_cap": 20.0,
            "long_only": True,
            "spring_confirm_days": 3,
            "spring_deadband": 1.0,
            "use_idm": True,
            "idm_lookback": 120,
            "max_idm": 1.60,
        },
    },
    "ibs_reversion": {
        "description": "Quantitativo 上升體制 IBS 超跌均值回歸（支援 1D 與 4H）",
        "defaults": {
            "ibs_entry": 0.15,
            "ibs_exit": 0.70,
            "regime_sma": 200,
            "max_hold_days": 5,
            "bar_mode": "1d",
        },
    },
    "funding_reversion": {
        "description": "真實資金費率滾動 Z-Score 極值反向均值回歸",
        "defaults": {
            "lookback_days": 60,
            "smooth_days": 2,
            "z_entry": 1.75,
            "z_exit": 0.40,
            "max_hold_days": 7,
            "mode": "panic_long",
        },
    },
}

BUILTIN_STRATEGY_PRESETS: dict[str, dict[str, Any]] = {
    "core_tsmom_1d": {
        "name": "core_tsmom_1d",
        "universe": "BTC_ONLY",
        "signal": {"family": "tsmom", "horizons": [30, 91, 365]},
        "sizing": {"target_ann_vol": 0.25, "vol_lookback": 60, "max_coin_leverage": 0.45, "max_gross_leverage": 0.45},
        "execution": {"fee_bps": 5.0, "rebalance_buffer": 0.12, "warmup_days": 366},
    },
    "donchian_ens_9": {
        "name": "donchian_ens_9",
        "universe": "TREND_9_SWAPS",
        "signal": {
            "family": "donchian",
            "channels": [[10, 5], [20, 10], [30, 15], [40, 20], [60, 30], [90, 45], [120, 60], [180, 90], [240, 120]],
            "stateless_window": 260,
        },
        "sizing": {"target_ann_vol": 0.25, "vol_lookback": 60, "max_coin_leverage": 0.50, "max_gross_leverage": 1.50},
        "execution": {"fee_bps": 7.0, "rebalance_buffer": 0.12, "warmup_days": 366},
    },
    "xsmom_14d_stagger7": {
        "name": "xsmom_14d_stagger7",
        "universe": "ALL_10_SWAPS",
        "signal": {"family": "xsmom", "mom_days": 14, "vol_days": 30, "top_k": 2, "stagger_tranches": 7},
        "sizing": {"target_ann_vol": 0.25, "vol_lookback": 30, "max_coin_leverage": 0.50, "max_gross_leverage": 1.00},
        "execution": {"fee_bps": 5.0, "rebalance_buffer": 0.12, "warmup_days": 366},
    },
    "xsmom_fip_14d_1d": {
        "name": "xsmom_fip_14d_1d",
        "universe": "ALL_10_SWAPS",
        "signal": {
            "family": "xsmom_fip",
            "mom_days": 14,
            "vol_days": 30,
            "cand_k": 4,
            "top_k": 2,
            "bot_k": 2,
            "long_id_cap": 0.05,
            "short_id_cap": 0.00,
            "subbar": "1d",
            "require_trend_sign": True,
            "short_crash_vol_ratio_cap": 2.2,
            "stagger_tranches": 7,
        },
        "sizing": {"target_ann_vol": 0.25, "vol_lookback": 30, "max_coin_leverage": 0.50, "max_gross_leverage": 1.00},
        "execution": {"fee_bps": 5.0, "rebalance_buffer": 0.12, "warmup_days": 366},
    },
    "carver_ewmac_9_fast_idm_spring3d": {
        "name": "carver_ewmac_9_fast_idm_spring3d",
        "universe": "TREND_9_SWAPS",
        "signal": {
            "family": "carver_ewmac",
            "speeds": [[4, 16], [8, 32], [16, 64], [32, 128]],
            "fdm": 1.26,
            "forecast_cap": 20.0,
            "long_only": True,
            "spring_confirm_days": 3,
            "spring_deadband": 1.0,
            "use_idm": True,
            "idm_lookback": 120,
            "max_idm": 1.60,
        },
        "sizing": {"target_ann_vol": 0.25, "vol_lookback": 60, "max_coin_leverage": 0.50, "max_gross_leverage": 1.50},
        "execution": {"fee_bps": 7.0, "rebalance_buffer": 0.12, "warmup_days": 366},
    },
    "funding_rev_panic_long": {
        "name": "funding_rev_panic_long",
        "universe": "ALL_10_SWAPS",
        "signal": {
            "family": "funding_reversion",
            "lookback_days": 60,
            "smooth_days": 2,
            "z_entry": 1.75,
            "z_exit": 0.40,
            "max_hold_days": 7,
            "mode": "panic_long",
        },
        "sizing": {"target_ann_vol": 0.20, "vol_lookback": 30, "max_coin_leverage": 0.25, "max_gross_leverage": 0.80},
        "execution": {"fee_bps": 5.0, "rebalance_buffer": 0.12, "warmup_days": 366},
    },
}


class SpecValidationError(ValueError):
    """Raised when a declarative backtest or portfolio spec violates schema or 12-07 boundary rules."""


def _num(val: Any, field: str, *, lo: float | None = None, hi: float | None = None) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise SpecValidationError(f"{field} 必須為數值")
    f = float(val)
    if not math.isfinite(f):
        raise SpecValidationError(f"{field} 不可為 NaN 或 Inf")
    if lo is not None and f < lo:
        raise SpecValidationError(f"{field} ({f}) 不可小於 {lo}")
    if hi is not None and f > hi:
        raise SpecValidationError(f"{field} ({f}) 不可大於 {hi}")
    return f


def _int(val: Any, field: str, *, lo: int | None = None, hi: int | None = None) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise SpecValidationError(f"{field} 必須為整數")
    if lo is not None and val < lo:
        raise SpecValidationError(f"{field} ({val}) 不可小於 {lo}")
    if hi is not None and val > hi:
        raise SpecValidationError(f"{field} ({val}) 不可大於 {hi}")
    return val


def resolve_universe(universe: Any, *, available_swaps: tuple[str, ...] | None = None) -> list[str]:
    """Validate and expand universe while strictly enforcing the 2026-12-07 project boundary."""
    if isinstance(universe, str):
        key = universe.strip().upper()
        if key in UNIVERSE_MACROS:
            syms = list(UNIVERSE_MACROS[key])
        else:
            syms = [key]
    elif isinstance(universe, (list, tuple)) and universe:
        syms = [str(s).strip().upper() for s in universe]
    else:
        raise SpecValidationError("universe 必須為巨集名稱或非空合約陣列")

    allowed = set(available_swaps) if available_swaps is not None else set(ALLOWED_CRYPTO_SWAPS)
    resolved: list[str] = []
    seen: set[str] = set()
    for sym in syms:
        base = sym.split("-")[0]
        if sym in FORBIDDEN_TRADFI_TICKERS or base in FORBIDDEN_TRADFI_TICKERS or "X-PERP" in sym:
            raise SpecValidationError(
                f"違反 12-07 專案邊界：{sym} 屬於美股正股／ETF（歸 UAnalyze）或未滿足三道硬隔離之美股永續，嚴禁接入 CatOS"
            )
        if not sym.endswith("-USDT-SWAP") or (sym not in ALLOWED_CRYPTO_SWAPS and sym not in allowed):
            raise SpecValidationError(f"不支援或未授權的合約代碼：{sym}（僅限本機已認證加密 USDT-SWAP）")
        if sym not in seen:
            seen.add(sym)
            resolved.append(sym)
    if not resolved:
        raise SpecValidationError("universe 解析後不可為空")
    return sorted(resolved)


def _canonical_json_and_hash(obj: dict[str, Any]) -> tuple[str, str]:
    text = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return text, digest


def normalize_and_echo_spec(
    raw_spec: dict[str, Any],
    *,
    available_swaps: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Validate a declarative backtest spec and return deterministic Canonical Spec Echo + SHA-256."""
    if not isinstance(raw_spec, dict):
        raise SpecValidationError("規格必須為 JSON 物件")

    allowed_top = {"spec_version", "name", "description", "universe", "signal", "sizing", "execution", "param_grid", "gates"}
    unknown_top = set(raw_spec.keys()) - allowed_top
    if unknown_top:
        raise SpecValidationError(f"未知的頂層規格欄位：{sorted(unknown_top)}")

    ver = str(raw_spec.get("spec_version", DECLARATIVE_SPEC_VERSION))
    if ver != DECLARATIVE_SPEC_VERSION:
        raise SpecValidationError(f"不支援的 spec_version：{ver}（預期 {DECLARATIVE_SPEC_VERSION}）")

    name = str(raw_spec.get("name") or "unnamed_declarative_strategy").strip()
    if not name or len(name) > 80:
        raise SpecValidationError("name 長度須介於 1 到 80 字元")
    desc = str(raw_spec.get("description") or "").strip()

    resolved_syms = resolve_universe(raw_spec.get("universe", "TREND_9_SWAPS"), available_swaps=available_swaps)

    sig_in = raw_spec.get("signal")
    if not isinstance(sig_in, dict) or "family" not in sig_in:
        raise SpecValidationError("signal 必須為包含 family 欄位的物件")
    family = str(sig_in["family"]).strip().lower()
    if family not in SUPPORTED_SIGNAL_FAMILIES:
        raise SpecValidationError(f"不支援的 signal.family：{family}（可用：{sorted(SUPPORTED_SIGNAL_FAMILIES)}）")

    defaults = copy.deepcopy(SUPPORTED_SIGNAL_FAMILIES[family]["defaults"])
    allowed_sig_keys = {"family"} | set(defaults.keys())
    extra_sig = set(sig_in.keys()) - allowed_sig_keys
    if extra_sig:
        raise SpecValidationError(f"signal ({family}) 含未知參數：{sorted(extra_sig)}")

    norm_sig: dict[str, Any] = {"family": family}
    for k, dv in defaults.items():
        norm_sig[k] = copy.deepcopy(sig_in.get(k, dv))
    _validate_signal_params(norm_sig)

    sz_in = raw_spec.get("sizing") or {}
    if not isinstance(sz_in, dict):
        raise SpecValidationError("sizing 必須為物件")
    extra_sz = set(sz_in.keys()) - {"target_ann_vol", "vol_lookback", "max_coin_leverage", "max_gross_leverage"}
    if extra_sz:
        raise SpecValidationError(f"sizing 含未知欄位：{sorted(extra_sz)}")
    norm_sizing = {
        "target_ann_vol": round(_num(sz_in.get("target_ann_vol", 0.25), "sizing.target_ann_vol", lo=0.01, hi=2.0), 4),
        "vol_lookback": _int(sz_in.get("vol_lookback", 60), "sizing.vol_lookback", lo=5, hi=365),
        "max_coin_leverage": round(_num(sz_in.get("max_coin_leverage", 0.50), "sizing.max_coin_leverage", lo=0.01, hi=3.0), 4),
        "max_gross_leverage": round(_num(sz_in.get("max_gross_leverage", 1.50), "sizing.max_gross_leverage", lo=0.01, hi=3.0), 4),
    }

    ex_in = raw_spec.get("execution") or {}
    if not isinstance(ex_in, dict):
        raise SpecValidationError("execution 必須為物件")
    extra_ex = set(ex_in.keys()) - {"fee_bps", "rebalance_buffer", "warmup_days", "maintenance_margin_rate"}
    if extra_ex:
        raise SpecValidationError(f"execution 含未知欄位：{sorted(extra_ex)}")
    norm_exec = {
        "fee_bps": round(_num(ex_in.get("fee_bps", 5.0), "execution.fee_bps", lo=0.0, hi=100.0), 4),
        "rebalance_buffer": round(_num(ex_in.get("rebalance_buffer", 0.12), "execution.rebalance_buffer", lo=0.0, hi=0.50), 4),
        "warmup_days": _int(ex_in.get("warmup_days", 366), "execution.warmup_days", lo=30, hi=1000),
        "maintenance_margin_rate": round(_num(ex_in.get("maintenance_margin_rate", 0.02), "execution.maintenance_margin_rate", lo=0.004, hi=0.50), 4),
    }

    pg_in = raw_spec.get("param_grid") or {}
    if not isinstance(pg_in, dict):
        raise SpecValidationError("param_grid 必須為物件")
    norm_grid: dict[str, list[Any]] = {}
    trial_count = 1
    for path_key in sorted(pg_in.keys()):
        vals = pg_in[path_key]
        if not isinstance(vals, list) or len(vals) == 0:
            raise SpecValidationError(f"param_grid[{path_key}] 必須為非空陣列")
        parts = path_key.split(".")
        if len(parts) != 2 or parts[0] not in ("signal", "sizing"):
            raise SpecValidationError(f"param_grid 鍵 {path_key} 必須為 signal.<param> 或 sizing.<param>")
        target_dict = norm_sig if parts[0] == "signal" else norm_sizing
        if parts[1] not in target_dict or parts[1] == "family":
            raise SpecValidationError(f"param_grid 鍵 {path_key} 不存在於 {parts[0]} 參數中")
        norm_grid[path_key] = list(vals)
        trial_count *= len(vals)

    if trial_count > MAX_GRID_TRIALS:
        raise SpecValidationError(f"param_grid 展開試驗數 ({trial_count}) 超過單次上限 {MAX_GRID_TRIALS}")

    gt_in = raw_spec.get("gates") or {}
    if not isinstance(gt_in, dict):
        raise SpecValidationError("gates 必須為物件")
    extra_gt = set(gt_in.keys()) - {"mcpt_perms", "mcpt_seed", "mcpt_max_p", "pbo_max", "min_lag_24h_retention_pct", "dsr_trials_ref"}
    if extra_gt:
        raise SpecValidationError(f"gates 含未知欄位：{sorted(extra_gt)}")

    raw_pbo_max = gt_in.get("pbo_max")
    if trial_count < 2:
        if raw_pbo_max is not None:
            raise SpecValidationError(
                "未提供 param_grid（展開試驗數 < 2）時無法計算 CSCV PBO；請提供至少 2 組 param_grid 或省略 gates.pbo_max"
            )
        resolved_pbo_max: float | None = None
    else:
        eff_pbo = 0.30 if raw_pbo_max is None else raw_pbo_max
        resolved_pbo_max = round(_num(eff_pbo, "gates.pbo_max", lo=0.01, hi=1.0), 4)

    norm_gates = {
        "mcpt_perms": _int(gt_in.get("mcpt_perms", 1000), "gates.mcpt_perms", lo=50, hi=MAX_MCPT_PERMS),
        "mcpt_seed": _int(gt_in.get("mcpt_seed", 42), "gates.mcpt_seed", lo=0, hi=1_000_000),
        "mcpt_max_p": round(_num(gt_in.get("mcpt_max_p", 0.05), "gates.mcpt_max_p", lo=0.001, hi=0.50), 4),
        "pbo_max": resolved_pbo_max,
        "min_lag_24h_retention_pct": round(_num(gt_in.get("min_lag_24h_retention_pct", 70.0), "gates.min_lag_24h_retention_pct", lo=0.0, hi=100.0), 2),
        "dsr_trials_ref": _int(gt_in.get("dsr_trials_ref", 30), "gates.dsr_trials_ref", lo=2, hi=5000),
    }

    canonical = {
        "spec_version": DECLARATIVE_SPEC_VERSION,
        "name": name,
        "description": desc,
        "resolved_universe": resolved_syms,
        "signal": norm_sig,
        "sizing": norm_sizing,
        "execution": norm_exec,
        "param_grid": norm_grid,
        "gates": norm_gates,
    }
    # Validate every expanded grid combination up-front so Spec Echo is 100% deterministic and fail-fast
    expanded_specs = _expand_grid_specs(canonical)
    canon_json, sha = _canonical_json_and_hash(canonical)

    return {
        "canonical_spec": canonical,
        "spec_sha256": sha,
        "canonical_json": canon_json,
        "expanded_trial_count": len(expanded_specs),
    }


def _validate_signal_params(sig: dict[str, Any]) -> None:
    fam = sig["family"]
    if fam == "tsmom":
        hz = sig["horizons"]
        if not isinstance(hz, list) or not hz or len(hz) > 12:
            raise SpecValidationError("tsmom.horizons 必須為 1..12 個正整數陣列")
        sig["horizons"] = [_int(h, "tsmom.horizon", lo=2, hi=730) for h in hz]
    elif fam == "donchian":
        chs = sig["channels"]
        if not isinstance(chs, list) or not chs or len(chs) > 20:
            raise SpecValidationError("donchian.channels 必須為 1..20 組 [entry, exit] 陣列")
        clean_chs: list[list[int]] = []
        for pair in chs:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                raise SpecValidationError("donchian channel 必須為 [entry, exit]")
            en = _int(pair[0], "donchian.entry", lo=3, hi=500)
            ex = _int(pair[1], "donchian.exit", lo=2, hi=499)
            if ex >= en:
                raise SpecValidationError(f"donchian exit ({ex}) 必須嚴格小於 entry ({en})")
            clean_chs.append([en, ex])
        sig["channels"] = clean_chs
        sw = sig["stateless_window"]
        sig["stateless_window"] = None if sw is None else _int(sw, "donchian.stateless_window", lo=30, hi=2000)
    elif fam == "xsmom":
        sig["mom_days"] = _int(sig["mom_days"], "xsmom.mom_days", lo=2, hi=365)
        sig["vol_days"] = _int(sig["vol_days"], "xsmom.vol_days", lo=5, hi=365)
        sig["top_k"] = _int(sig["top_k"], "xsmom.top_k", lo=1, hi=5)
        sig["stagger_tranches"] = _int(sig["stagger_tranches"], "xsmom.stagger_tranches", lo=1, hi=30)
    elif fam == "xsmom_fip":
        sig["mom_days"] = _int(sig["mom_days"], "xsmom_fip.mom_days", lo=3, hi=365)
        sig["vol_days"] = _int(sig["vol_days"], "xsmom_fip.vol_days", lo=5, hi=365)
        sig["cand_k"] = _int(sig["cand_k"], "xsmom_fip.cand_k", lo=1, hi=5)
        sig["top_k"] = _int(sig["top_k"], "xsmom_fip.top_k", lo=1, hi=5)
        sig["bot_k"] = _int(sig["bot_k"], "xsmom_fip.bot_k", lo=1, hi=5)
        sig["long_id_cap"] = round(_num(sig["long_id_cap"], "xsmom_fip.long_id_cap", lo=-1.0, hi=1.0), 4)
        sig["short_id_cap"] = round(_num(sig["short_id_cap"], "xsmom_fip.short_id_cap", lo=-1.0, hi=1.0), 4)
        if sig["subbar"] not in ("1d", "4h"):
            raise SpecValidationError("xsmom_fip.subbar 僅支援 '1d' 或 '4h'")
        if not isinstance(sig["require_trend_sign"], bool):
            raise SpecValidationError("xsmom_fip.require_trend_sign 必須為布林值")
        sig["short_crash_vol_ratio_cap"] = round(_num(sig["short_crash_vol_ratio_cap"], "xsmom_fip.short_crash_vol_ratio_cap", lo=0.5, hi=10.0), 4)
        sig["stagger_tranches"] = _int(sig["stagger_tranches"], "xsmom_fip.stagger_tranches", lo=1, hi=30)
    elif fam == "carver_ewmac":
        sps = sig["speeds"]
        if not isinstance(sps, list) or not sps or len(sps) > 8:
            raise SpecValidationError("carver_ewmac.speeds 必須為 1..8 組 [fast, slow]")
        clean_sps: list[list[int]] = []
        for pair in sps:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                raise SpecValidationError("carver_ewmac speed 必須為 [fast, slow]")
            f = _int(pair[0], "carver_ewmac.fast", lo=2, hi=250)
            s = _int(pair[1], "carver_ewmac.slow", lo=4, hi=500)
            if f >= s:
                raise SpecValidationError(f"carver_ewmac fast ({f}) 必須小於 slow ({s})")
            clean_sps.append([f, s])
        sig["speeds"] = clean_sps
        sig["fdm"] = round(_num(sig["fdm"], "carver_ewmac.fdm", lo=0.5, hi=2.5), 4)
        sig["forecast_cap"] = round(_num(sig["forecast_cap"], "carver_ewmac.forecast_cap", lo=5.0, hi=50.0), 4)
        if not isinstance(sig["long_only"], bool) or not isinstance(sig["use_idm"], bool):
            raise SpecValidationError("carver_ewmac.long_only 與 use_idm 必須為布林值")
        sig["spring_confirm_days"] = _int(sig["spring_confirm_days"], "carver_ewmac.spring_confirm_days", lo=0, hi=15)
        sig["spring_deadband"] = round(_num(sig["spring_deadband"], "carver_ewmac.spring_deadband", lo=0.0, hi=10.0), 4)
        sig["idm_lookback"] = _int(sig["idm_lookback"], "carver_ewmac.idm_lookback", lo=20, hi=365)
        sig["max_idm"] = round(_num(sig["max_idm"], "carver_ewmac.max_idm", lo=1.0, hi=2.5), 4)
    elif fam == "ibs_reversion":
        sig["ibs_entry"] = round(_num(sig["ibs_entry"], "ibs_reversion.ibs_entry", lo=0.01, hi=0.50), 4)
        sig["ibs_exit"] = round(_num(sig["ibs_exit"], "ibs_reversion.ibs_exit", lo=0.30, hi=0.99), 4)
        if sig["ibs_exit"] <= sig["ibs_entry"]:
            raise SpecValidationError("ibs_reversion.ibs_exit 必須大於 ibs_entry")
        sig["regime_sma"] = _int(sig["regime_sma"], "ibs_reversion.regime_sma", lo=10, hi=400)
        sig["max_hold_days"] = _int(sig["max_hold_days"], "ibs_reversion.max_hold_days", lo=1, hi=30)
        if sig["bar_mode"] not in ("1d", "4h"):
            raise SpecValidationError("ibs_reversion.bar_mode 僅支援 '1d' 或 '4h'")
    elif fam == "funding_reversion":
        sig["lookback_days"] = _int(sig["lookback_days"], "funding_reversion.lookback_days", lo=10, hi=365)
        sig["smooth_days"] = _int(sig["smooth_days"], "funding_reversion.smooth_days", lo=1, hi=14)
        sig["z_entry"] = round(_num(sig["z_entry"], "funding_reversion.z_entry", lo=0.5, hi=5.0), 4)
        sig["z_exit"] = round(_num(sig["z_exit"], "funding_reversion.z_exit", lo=0.0, hi=3.0), 4)
        if sig["z_exit"] >= sig["z_entry"]:
            raise SpecValidationError("funding_reversion.z_exit 必須小於 z_entry")
        sig["max_hold_days"] = _int(sig["max_hold_days"], "funding_reversion.max_hold_days", lo=1, hi=30)
        if sig["mode"] not in ("panic_long", "symmetric", "short_overheat_only"):
            raise SpecValidationError("funding_reversion.mode 不合法")


def _expand_grid_specs(canonical: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    grid = canonical["param_grid"]
    if not grid:
        return [({}, copy.deepcopy(canonical))]
    keys = sorted(grid.keys())
    combos = list(itertools.product(*(grid[k] for k in keys)))
    out: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for values in combos:
        inst = copy.deepcopy(canonical)
        override_map: dict[str, Any] = {}
        for k, val in zip(keys, values):
            sec, param = k.split(".")
            inst[sec][param] = copy.deepcopy(val)
            override_map[k] = val
        _validate_signal_params(inst["signal"])
        out.append((override_map, inst))
    return out


def build_weights_from_canonical_spec(
    v2: V2Dataset,
    canonical: dict[str, Any],
    *,
    start_idx: int,
    end_idx: int,
) -> list[dict[str, float]]:
    """Compile a canonical declarative spec into daily target exposure weights (zero eval/exec)."""
    ds = v2.audit_ds
    store = v2.store
    coins = tuple(canonical["resolved_universe"])
    sig = canonical["signal"]
    sz = canonical["sizing"]
    fam = sig["family"]

    if fam == "tsmom":
        horizons = tuple(sig["horizons"])
        if coins == ("BTC-USDT-SWAP",):
            use_exact = horizons == (30, 91, 365) and sz["vol_lookback"] == 60
            return build_tsmom_weights(
                store,
                start_idx=start_idx,
                end_idx=end_idx,
                horizons=horizons,
                target_ann_vol=sz["target_ann_vol"],
                max_leverage=sz["max_coin_leverage"],
                vol_lookback=sz["vol_lookback"],
                use_exact_decimal=use_exact,
            )
        # Multi-coin TSMOM generalization
        n_c = float(len(coins))
        out: list[dict[str, float]] = []
        for idx in range(start_idx, end_idx):
            dw: dict[str, float] = {}
            for sym in coins:
                closes = ds.daily_close.get(sym, [])
                if not closes or idx < max(max(horizons), sz["vol_lookback"]) or closes[idx] <= 0.0:
                    continue
                if any(closes[idx - h] <= 0.0 for h in horizons):
                    continue
                signs = [1.0 if closes[idx] > closes[idx - h] else (-1.0 if closes[idx] < closes[idx - h] else 0.0) for h in horizons]
                s_val = sum(signs) / float(len(horizons))
                rets = [(closes[j] / closes[j - 1]) - 1.0 for j in range(idx - sz["vol_lookback"] + 1, idx + 1) if closes[j - 1] > 0]
                if len(rets) < 2:
                    continue
                mu = sum(rets) / len(rets)
                sd = math.sqrt(max(1e-16, sum((x - mu) ** 2 for x in rets) / (len(rets) - 1)))
                raw = (sz["target_ann_vol"] / (sd * SQRT_365)) * s_val / n_c
                w = max(-sz["max_coin_leverage"], min(sz["max_coin_leverage"], raw))
                if abs(w) > 1e-6:
                    dw[sym] = w
            gross = sum(abs(v) for v in dw.values())
            if gross > sz["max_gross_leverage"] and gross > 0:
                sc = sz["max_gross_leverage"] / gross
                dw = {k: v * sc for k, v in dw.items()}
            out.append(dw)
        return out

    if fam == "donchian":
        channels = tuple((int(a), int(b)) for a, b in sig["channels"])
        return build_donchian_weights(
            ds,
            channels=channels,
            coins=coins,
            start_idx=start_idx,
            end_idx=end_idx,
            target_ann_vol=sz["target_ann_vol"],
            max_coin_leverage=sz["max_coin_leverage"],
            vol_lookback=sz["vol_lookback"],
            stateless_window=sig["stateless_window"],
        )

    if fam == "xsmom":
        return build_xsmom_weights(
            store,
            start_idx=start_idx,
            end_idx=end_idx,
            mom_days=sig["mom_days"],
            vol_days=sig["vol_days"],
            top_k=sig["top_k"],
            stagger_tranches=sig["stagger_tranches"],
        )

    if fam == "xsmom_fip":
        return build_xsmom_fip_weights(
            v2,
            start_idx=start_idx,
            end_idx=end_idx,
            coins=coins,
            mom_days=sig["mom_days"],
            vol_days=sig["vol_days"],
            cand_k=sig["cand_k"],
            top_k=sig["top_k"],
            bot_k=sig["bot_k"],
            long_id_cap=sig["long_id_cap"],
            short_id_cap=sig["short_id_cap"],
            subbar=sig["subbar"],
            require_trend_sign=sig["require_trend_sign"],
            short_crash_vol_ratio_cap=sig["short_crash_vol_ratio_cap"],
            stagger_tranches=sig["stagger_tranches"],
            gross_leverage=sz["max_gross_leverage"],
        )

    if fam == "carver_ewmac":
        speeds = tuple((int(a), int(b)) for a, b in sig["speeds"])
        return build_carver_ewmac_weights(
            ds,
            start_idx=start_idx,
            end_idx=end_idx,
            coins=coins,
            speeds=speeds,
            fdm=sig["fdm"],
            forecast_cap=sig["forecast_cap"],
            target_ann_vol=sz["target_ann_vol"],
            max_coin_leverage=sz["max_coin_leverage"],
            max_gross_leverage=sz["max_gross_leverage"],
            long_only=sig["long_only"],
            spring_confirm_days=sig["spring_confirm_days"],
            spring_deadband=sig["spring_deadband"],
            use_idm=sig["use_idm"],
            idm_lookback=sig["idm_lookback"],
            max_idm=sig["max_idm"],
        )

    if fam == "ibs_reversion":
        if sig["bar_mode"] == "4h":
            return build_ibs_4h_eod_weights(
                v2,
                start_idx=start_idx,
                end_idx=end_idx,
                coins=coins,
                ibs_entry=sig["ibs_entry"],
                ibs_exit=sig["ibs_exit"],
                regime_ema_bars=sig["regime_sma"] * 6,
                max_hold_bars=sig["max_hold_days"] * 2,
                target_ann_vol=sz["target_ann_vol"],
                vol_lookback_bars=sz["vol_lookback"] * 6,
                max_coin_leverage=sz["max_coin_leverage"],
                max_gross_leverage=sz["max_gross_leverage"],
            )
        return build_ibs_reversion_weights(
            ds,
            start_idx=start_idx,
            end_idx=end_idx,
            coins=coins,
            ibs_entry=sig["ibs_entry"],
            ibs_exit=sig["ibs_exit"],
            regime_sma=sig["regime_sma"],
            max_hold_days=sig["max_hold_days"],
            target_ann_vol=sz["target_ann_vol"],
            max_coin_leverage=sz["max_coin_leverage"],
            max_gross_leverage=sz["max_gross_leverage"],
            vol_lookback=sz["vol_lookback"],
        )

    if fam == "funding_reversion":
        return build_funding_reversion_weights(
            ds,
            start_idx=start_idx,
            end_idx=end_idx,
            coins=coins,
            lookback_days=sig["lookback_days"],
            smooth_days=sig["smooth_days"],
            z_entry=sig["z_entry"],
            z_exit=sig["z_exit"],
            max_hold_days=sig["max_hold_days"],
            mode=sig["mode"],
            target_ann_vol=sz["target_ann_vol"],
            max_coin_leverage=sz["max_coin_leverage"],
            max_gross_leverage=sz["max_gross_leverage"],
            vol_lookback=sz["vol_lookback"],
        )

    raise SpecValidationError(f"未實作的訊號家族：{fam}")


def evaluate_margin_and_exposure(
    ds,
    weights: list[dict[str, float]],
    *,
    start_idx: int,
    fee_bps: float = 5.0,
    rebalance_buffer: float = 0.12,
    maintenance_margin_rate: float = 0.02,
) -> dict[str, Any]:
    """Cross-margin leverage, single-coin concentration, and worst-case intrabar adverse-extreme liquidation check."""
    fee_rate = fee_bps / 10_000.0
    held: dict[str, float] = {}
    max_gross = 0.0
    sum_gross = 0.0
    max_single_coin = 0.0
    min_margin_buffer = 1.0
    liquidated = False
    liquidation_day_idx: int | None = None

    for step, target in enumerate(weights):
        idx = start_idx + step
        next_held: dict[str, float] = {}
        turnover = 0.0
        for sym in set(held) | set(target):
            w0 = held.get(sym, 0.0)
            w1 = target.get(sym, 0.0)
            diff = w1 - w0
            same_dir = (w0 > 0.0 and w1 > 0.0) or (w0 < 0.0 and w1 < 0.0)
            if abs(diff) < 1e-6 or (same_dir and abs(diff) < abs(w0) * rebalance_buffer):
                if abs(w0) > 1e-9:
                    next_held[sym] = w0
            else:
                if abs(w1) > 1e-9:
                    next_held[sym] = w1
                turnover += abs(diff)

        held = next_held
        gross = sum(abs(w) for w in held.values())
        max_gross = max(max_gross, gross)
        sum_gross += gross
        if held:
            max_single_coin = max(max_single_coin, max(abs(w) for w in held.values()))

        # Conservative intrabar adverse-extreme check on bar (idx + 1): all longs hit bar low, all shorts hit bar high simultaneously
        adverse_pnl = -turnover * fee_rate
        for sym, w in held.items():
            p0 = ds.daily_close[sym][idx]
            if p0 <= 0.0:
                continue
            if w > 0.0:
                p_adv = ds.daily_low[sym][idx + 1]
            else:
                p_adv = ds.daily_high[sym][idx + 1]
            if p_adv > 0.0:
                adverse_pnl += w * ((p_adv / p0) - 1.0) - w * ds.daily_funding[sym][idx + 1]

        equity_ratio_at_extreme = 1.0 + adverse_pnl
        req_mmr_plus_liq_fee = gross * (maintenance_margin_rate + fee_rate)
        buffer_ratio = equity_ratio_at_extreme - req_mmr_plus_liq_fee
        min_margin_buffer = min(min_margin_buffer, buffer_ratio)
        if buffer_ratio <= 0.0 and not liquidated:
            liquidated = True
            liquidation_day_idx = idx + 1

    n = max(1, len(weights))
    return {
        "avg_gross_leverage": round(sum_gross / n, 4),
        "max_gross_leverage": round(max_gross, 4),
        "max_single_coin_leverage": round(max_single_coin, 4),
        "maintenance_margin_rate": maintenance_margin_rate,
        "min_intrabar_margin_buffer_pct": round(min_margin_buffer * 100.0, 2),
        "liquidated": liquidated,
        "liquidation_date": ds.dates[liquidation_day_idx] if (liquidated and liquidation_day_idx is not None) else None,
    }


def _evaluate_gates(
    *,
    sharpe: float,
    liquidated: bool,
    mcpt: dict[str, Any],
    pbo_info: dict[str, Any] | None,
    lag: dict[str, Any],
    gates_cfg: dict[str, Any],
) -> dict[str, Any]:
    reasons: list[str] = []
    passed = True
    inconclusive = False
    pbo_gate_active = gates_cfg.get("pbo_max") is not None

    if liquidated:
        passed = False
        reasons.append("盤中最不利極端價觸發全倉維持保證金強平線")
    if sharpe <= 0.0:
        passed = False
        reasons.append(f"扣費與真實資金費後年化 Sharpe ({sharpe:.3f}) <= 0")

    cp = mcpt["circular_shift"]["p_value_sharpe"]
    bp = mcpt["block_permutation"]["p_value_sharpe"]
    max_p = gates_cfg["mcpt_max_p"]
    if cp >= max_p or bp >= max_p:
        passed = False
        reasons.append(f"MCPT 未雙過 p < {max_p}（Circular={cp:.4f}, 5D-Block={bp:.4f}）")

    if pbo_gate_active:
        if pbo_info is None or pbo_info.get("pbo") is None:
            passed = False
            inconclusive = True
            reasons.append("樣本長度或候選組不足以計算 CSCV PBO，無法驗證 pbo_max 門檻")
        elif pbo_info["pbo"] > gates_cfg["pbo_max"]:
            passed = False
            reasons.append(f"CSCV PBO ({pbo_info['pbo']:.4f}) > 上限 {gates_cfg['pbo_max']}")

    ret24 = lag["intraday_4h_delay"]["24h"]["sharpe_retention_pct"]
    if ret24 < gates_cfg["min_lag_24h_retention_pct"]:
        passed = False
        reasons.append(f"24H 延遲執行 Sharpe 保留率 ({ret24:.1f}%) < 下限 {gates_cfg['min_lag_24h_retention_pct']}%")

    checked = ["liquidation", "positive_sharpe", "mcpt_dual", "lag_24h"]
    skipped: list[str] = []
    if pbo_gate_active and pbo_info is not None and pbo_info.get("pbo") is not None:
        checked.insert(3, "cscv_pbo")
    else:
        skipped.append("cscv_pbo")

    if passed:
        if "cscv_pbo" in checked:
            verdict = "PASS"
            ok_msg = "全數通過零強平、正夏普、MCPT 雙檢定、CSCV PBO 與 24H 延遲壓測閘門（DSR 僅列報供判讀，未設硬門檻）"
        else:
            verdict = "PASS_WITHOUT_PBO"
            ok_msg = "通過零強平、正夏普、MCPT 雙檢定與 24H 延遲壓測閘門（無參數／權重網格，CSCV PBO 未計算；DSR 僅列報供判讀，未設硬門檻）"
        reasons = [ok_msg]
    else:
        verdict = "INCONCLUSIVE_PBO_UNAVAILABLE" if (inconclusive and len(reasons) == 1) else "FAIL"

    return {
        "verdict": verdict,
        "passed": passed,
        "checked_gates": checked,
        "skipped_gates": skipped,
        "reasons": reasons,
    }


def _yearly_stats(dates: list[str], rets: list[float]) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    for yr in sorted({d[:4] for d in dates}):
        sub = [r for d, r in zip(dates, rets) if d.startswith(yr)]
        if len(sub) >= 10:
            out[yr] = summarize_returns(sub)
    sub_2526 = [r for d, r in zip(dates, rets) if d >= "2025-01-01"]
    if len(sub_2526) >= 10:
        out["2025_2026_chop"] = summarize_returns(sub_2526)
    return out


def run_declarative_backtest(
    raw_spec: dict[str, Any],
    *,
    dataset: V2Dataset | None = None,
) -> dict[str, Any]:
    """Execute a no-code declarative backtest with deterministic Spec Echo, MCPT, DSR, CSCV PBO & Lag Stress."""
    v2 = dataset if dataset is not None else load_v2_dataset()
    ds = v2.audit_ds
    echo = normalize_and_echo_spec(raw_spec, available_swaps=ds.swaps)
    canon = echo["canonical_spec"]

    start_idx = canon["execution"]["warmup_days"]
    end_idx = len(ds.common_days) - 1
    if end_idx <= start_idx + 60:
        raise SpecValidationError(f"評估交易日不足（總日數={len(ds.common_days)}, warmup_days={start_idx}）")

    eval_dates = ds.dates[start_idx:end_idx]
    fee_bps = canon["execution"]["fee_bps"]
    reb_buf = canon["execution"]["rebalance_buffer"]
    mmr = canon["execution"]["maintenance_margin_rate"]
    gates = canon["gates"]

    # Primary canonical weights & simulation
    w_primary = build_weights_from_canonical_spec(v2, canon, start_idx=start_idx, end_idx=end_idx)
    rets_primary = simulate_weights_returns(
        ds, w_primary, start_idx=start_idx, fee_bps=fee_bps, rebalance_buffer=reb_buf
    )
    perf = summarize_returns(rets_primary)
    moms = overfit.moments(rets_primary)
    margin_rep = evaluate_margin_and_exposure(
        ds, w_primary, start_idx=start_idx, fee_bps=fee_bps, rebalance_buffer=reb_buf, maintenance_margin_rate=mmr
    )

    # Expand param_grid (if provided) to compute cross-trial variance for DSR & CSCV PBO
    expanded = _expand_grid_specs(canon)
    grid_trials_out: list[dict[str, Any]] = []
    grid_series: list[list[float]] = []
    trial_per_bar_srs: list[float] = []

    if len(expanded) >= 2:
        for overrides, inst_spec in expanded:
            w_g = build_weights_from_canonical_spec(v2, inst_spec, start_idx=start_idx, end_idx=end_idx)
            r_g = simulate_weights_returns(ds, w_g, start_idx=start_idx, fee_bps=fee_bps, rebalance_buffer=reb_buf)
            st_g = summarize_returns(r_g)
            grid_series.append(r_g)
            trial_per_bar_srs.append(overfit.sharpe(r_g))
            grid_trials_out.append({"overrides": overrides, "sharpe": st_g["sharpe"], "cagr_pct": st_g["cagr_pct"], "max_drawdown_pct": st_g["max_drawdown_pct"]})
        raw_pbo = overfit.pbo_cscv(grid_series, blocks=8)
        pbo_summary = (
            {
                "pbo": round(raw_pbo["pbo"], 4),
                "prob_oos_loss": round(raw_pbo["prob_oos_loss"], 4),
                "logit_median": round(raw_pbo["logit_median"], 4),
                "splits": raw_pbo["splits"],
                "blocks": raw_pbo["blocks"],
                "bars_per_block": raw_pbo["bars_per_block"],
            }
            if raw_pbo is not None
            else None
        )
    else:
        trial_per_bar_srs = [overfit.sharpe(rets_primary)]
        pbo_summary = None

    n_grid_for_dsr = tuple(sorted({10, 30, 100, max(2, gates["dsr_trials_ref"]), max(2, len(expanded))}))
    dsr_rep = compute_dsr_report(rets_primary, empirical_trial_sharpes=trial_per_bar_srs, n_grid=n_grid_for_dsr)
    mcpt_rep = run_mcpt(
        ds,
        w_primary,
        start_idx=start_idx,
        fee_bps=fee_bps,
        n_perms=gates["mcpt_perms"],
        seed=gates["mcpt_seed"],
    )
    lag_rep = run_lag_stress_test(ds, w_primary, start_idx=start_idx, fee_bps=fee_bps)
    verdict = _evaluate_gates(
        sharpe=perf["sharpe"],
        liquidated=margin_rep["liquidated"],
        mcpt=mcpt_rep,
        pbo_info=pbo_summary,
        lag=lag_rep,
        gates_cfg=gates,
    )

    return {
        "schema": "catos.declarative_backtest_result.v1",
        "spec_echo": {
            "spec_sha256": echo["spec_sha256"],
            "expanded_trial_count": echo["expanded_trial_count"],
            "canonical_spec": canon,
            "eval_window": {
                "start_date": eval_dates[0],
                "end_date": eval_dates[-1],
                "eval_days": len(eval_dates),
                "warmup_days": start_idx,
            },
        },
        "performance": {
            **perf,
            "skewness": round(moms.skew, 3),
            "kurtosis": round(moms.kurtosis, 3),
        },
        "margin_and_exposure": margin_rep,
        "yearly_breakdown": _yearly_stats(eval_dates, rets_primary),
        "statistical_gates": {
            "mcpt": mcpt_rep,
            "dsr": dsr_rep,
            "cscv_pbo": pbo_summary,
            "lag_stress": lag_rep,
            "verdict": verdict,
        },
        "grid_trials": grid_trials_out,
    }


# ============================================================================
# Unified Multi-Coin Multi-Strategy Portfolio Backtest Workbench
# ============================================================================

def normalize_and_echo_portfolio_spec(
    raw_req: dict[str, Any],
    *,
    available_swaps: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Validate unified multi-strategy portfolio workbench request and emit deterministic Spec Echo + SHA-256."""
    if not isinstance(raw_req, dict):
        raise SpecValidationError("組合回測請求必須為 JSON 物件")

    allowed_top = {
        "spec_version", "name", "allocation_mode", "portfolio_leverage", "target_portfolio_vol",
        "max_portfolio_gross_leverage", "max_coin_net_leverage", "rebalance_buffer",
        "maintenance_margin_rate", "warmup_days", "strategies", "weight_grid", "gates",
    }
    extra = set(raw_req.keys()) - allowed_top
    if extra:
        raise SpecValidationError(f"未知的組合規格欄位：{sorted(extra)}")

    ver = str(raw_req.get("spec_version", PORTFOLIO_SPEC_VERSION))
    if ver != PORTFOLIO_SPEC_VERSION:
        raise SpecValidationError(f"不支援的 spec_version：{ver}（預期 {PORTFOLIO_SPEC_VERSION}）")

    name = str(raw_req.get("name") or "catos_multi_strategy_portfolio").strip()
    alloc_mode = str(raw_req.get("allocation_mode", "fixed_weights")).strip().lower()
    if alloc_mode not in ("fixed_weights", "carver_idm"):
        raise SpecValidationError("allocation_mode 僅支援 'fixed_weights' 或 'carver_idm'")

    port_lev = round(_num(raw_req.get("portfolio_leverage", 1.0), "portfolio_leverage", lo=0.1, hi=3.0), 4)
    tgt_vol = round(_num(raw_req.get("target_portfolio_vol", 0.13), "target_portfolio_vol", lo=0.02, hi=1.0), 4)
    max_gross = round(_num(raw_req.get("max_portfolio_gross_leverage", 2.0), "max_portfolio_gross_leverage", lo=0.1, hi=3.0), 4)
    max_coin_net = round(_num(raw_req.get("max_coin_net_leverage", 0.60), "max_coin_net_leverage", lo=0.05, hi=2.0), 4)
    reb_buf = round(_num(raw_req.get("rebalance_buffer", 0.12), "rebalance_buffer", lo=0.0, hi=0.50), 4)
    mmr = round(_num(raw_req.get("maintenance_margin_rate", 0.02), "maintenance_margin_rate", lo=0.004, hi=0.50), 4)
    warmup = _int(raw_req.get("warmup_days", 366), "warmup_days", lo=30, hi=1000)

    strats_in = raw_req.get("strategies")
    if not isinstance(strats_in, list) or len(strats_in) < 1 or len(strats_in) > 12:
        raise SpecValidationError("strategies 必須為 1..12 支子策略陣列")

    norm_strats: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    total_w = 0.0
    for idx_s, item in enumerate(strats_in):
        if not isinstance(item, dict):
            raise SpecValidationError(f"strategies[{idx_s}] 必須為物件")
        w = round(_num(item.get("weight", 1.0), f"strategies[{idx_s}].weight", lo=0.0, hi=100.0), 6)
        if w <= 0.0:
            continue
        preset_id = item.get("preset_id")
        inline_spec = item.get("declarative_spec")
        if bool(preset_id) == bool(inline_spec):
            raise SpecValidationError(f"strategies[{idx_s}] 必須二擇一提供 preset_id 或 declarative_spec")

        if preset_id:
            pid = str(preset_id).strip()
            if pid not in BUILTIN_STRATEGY_PRESETS:
                raise SpecValidationError(f"未知的內建策略 preset_id：{pid}（可用：{sorted(BUILTIN_STRATEGY_PRESETS)}）")
            base_spec = copy.deepcopy(BUILTIN_STRATEGY_PRESETS[pid])
        else:
            base_spec = copy.deepcopy(inline_spec)

        base_spec.setdefault("execution", {})["warmup_days"] = warmup
        sub_echo = normalize_and_echo_spec(base_spec, available_swaps=available_swaps)
        sid = str(item.get("id") or sub_echo["canonical_spec"]["name"]).strip()
        if sid in seen_ids:
            raise SpecValidationError(f"重複的子策略 id：{sid}")
        seen_ids.add(sid)
        total_w += w
        norm_strats.append(
            {
                "id": sid,
                "weight": w,
                "spec_sha256": sub_echo["spec_sha256"],
                "canonical_spec": sub_echo["canonical_spec"],
            }
        )

    if not norm_strats or total_w <= 0.0:
        raise SpecValidationError("至少需有一支正權重子策略")

    for entry in norm_strats:
        entry["normalized_weight"] = round(entry["weight"] / total_w, 6)

    wg_in = raw_req.get("weight_grid") or []
    if not isinstance(wg_in, list):
        raise SpecValidationError("weight_grid 必須為候選權重物件陣列")
    if len(wg_in) == 1:
        raise SpecValidationError("weight_grid 若提供，至少須含 2 組候選權重配置以計算 CSCV PBO")
    if len(wg_in) > MAX_GRID_TRIALS:
        raise SpecValidationError(f"weight_grid 組數 ({len(wg_in)}) 超過上限 {MAX_GRID_TRIALS}")

    norm_weight_grid: list[dict[str, float]] = []
    strat_id_order = [e["id"] for e in norm_strats]
    for g_idx, g_map in enumerate(wg_in):
        if not isinstance(g_map, dict):
            raise SpecValidationError(f"weight_grid[{g_idx}] 必須為 {{strategy_id: weight}} 物件")
        unknown_sids = set(g_map.keys()) - seen_ids
        if unknown_sids:
            raise SpecValidationError(f"weight_grid[{g_idx}] 含未知子策略 id：{sorted(unknown_sids)}")
        g_clean: dict[str, float] = {}
        g_sum = 0.0
        for sid in strat_id_order:
            wv = round(_num(g_map.get(sid, 0.0), f"weight_grid[{g_idx}].{sid}", lo=0.0, hi=100.0), 6)
            g_clean[sid] = wv
            g_sum += wv
        if g_sum <= 0.0:
            raise SpecValidationError(f"weight_grid[{g_idx}] 權重總和必須 > 0")
        norm_weight_grid.append({sid: round(g_clean[sid] / g_sum, 6) for sid in strat_id_order})

    gt_in = raw_req.get("gates") or {}
    if not isinstance(gt_in, dict):
        raise SpecValidationError("gates 必須為物件")
    extra_gt = set(gt_in.keys()) - {"mcpt_perms", "mcpt_seed", "mcpt_max_p", "pbo_max", "min_lag_24h_retention_pct", "dsr_trials_ref"}
    if extra_gt:
        raise SpecValidationError(f"gates 含未知欄位：{sorted(extra_gt)}")

    raw_pbo_max = gt_in.get("pbo_max")
    if len(norm_weight_grid) < 2:
        if raw_pbo_max is not None:
            raise SpecValidationError(
                "單一組合未提供 weight_grid（需 >= 2 組候選配置）時無法計算 CSCV PBO；請提供 weight_grid 或省略 gates.pbo_max"
            )
        resolved_port_pbo_max: float | None = None
    else:
        eff_pbo = 0.30 if raw_pbo_max is None else raw_pbo_max
        resolved_port_pbo_max = round(_num(eff_pbo, "gates.pbo_max", lo=0.01, hi=1.0), 4)

    norm_gates = {
        "mcpt_perms": _int(gt_in.get("mcpt_perms", 1000), "gates.mcpt_perms", lo=50, hi=MAX_MCPT_PERMS),
        "mcpt_seed": _int(gt_in.get("mcpt_seed", 42), "gates.mcpt_seed", lo=0, hi=1_000_000),
        "mcpt_max_p": round(_num(gt_in.get("mcpt_max_p", 0.05), "gates.mcpt_max_p", lo=0.001, hi=0.50), 4),
        "pbo_max": resolved_port_pbo_max,
        "min_lag_24h_retention_pct": round(_num(gt_in.get("min_lag_24h_retention_pct", 70.0), "gates.min_lag_24h_retention_pct", lo=0.0, hi=100.0), 2),
        "dsr_trials_ref": _int(gt_in.get("dsr_trials_ref", 30), "gates.dsr_trials_ref", lo=2, hi=5000),
    }

    canonical_port = {
        "spec_version": PORTFOLIO_SPEC_VERSION,
        "name": name,
        "allocation_mode": alloc_mode,
        "portfolio_leverage": port_lev,
        "target_portfolio_vol": tgt_vol,
        "max_portfolio_gross_leverage": max_gross,
        "max_coin_net_leverage": max_coin_net,
        "rebalance_buffer": reb_buf,
        "maintenance_margin_rate": mmr,
        "warmup_days": warmup,
        "strategies": norm_strats,
        "weight_grid": norm_weight_grid,
        "gates": norm_gates,
    }
    canon_json, sha = _canonical_json_and_hash(canonical_port)
    return {
        "canonical_portfolio_spec": canonical_port,
        "portfolio_spec_sha256": sha,
        "canonical_json": canon_json,
    }


def _corr_pair(a: list[float], b: list[float]) -> float:
    n = min(len(a), len(b))
    if n < 3:
        return 0.0
    xa, xb = a[:n], b[:n]
    ma, mb = sum(xa) / n, sum(xb) / n
    sa = math.sqrt(sum((x - ma) ** 2 for x in xa))
    sb = math.sqrt(sum((x - mb) ** 2 for x in xb))
    return round(sum((va - ma) * (vb - mb) for va, vb in zip(xa, xb)) / (sa * sb), 3) if (sa > 1e-14 and sb > 1e-14) else 0.0


def run_portfolio_workbench(
    raw_req: dict[str, Any],
    *,
    dataset: V2Dataset | None = None,
) -> dict[str, Any]:
    """Unified Multi-Coin Multi-Strategy Joint Portfolio Backtest Workbench."""
    v2 = dataset if dataset is not None else load_v2_dataset()
    ds = v2.audit_ds
    echo = normalize_and_echo_portfolio_spec(raw_req, available_swaps=ds.swaps)
    pcanon = echo["canonical_portfolio_spec"]

    start_idx = pcanon["warmup_days"]
    end_idx = len(ds.common_days) - 1
    if end_idx <= start_idx + 60:
        raise SpecValidationError(f"評估交易日不足（總日數={len(ds.common_days)}, warmup_days={start_idx}）")

    eval_dates = ds.dates[start_idx:end_idx]
    per_strat_weights: dict[str, list[dict[str, float]]] = {}
    per_strat_rets: dict[str, list[float]] = {}
    per_strat_metrics: dict[str, Any] = {}
    alloc_map: dict[str, float] = {}
    blended_fee_bps = 0.0
    member_per_bar_srs: list[float] = []

    for entry in pcanon["strategies"]:
        sid = entry["id"]
        nw = entry["normalized_weight"]
        scanon = entry["canonical_spec"]
        sfee = scanon["execution"]["fee_bps"]
        sbuf = scanon["execution"]["rebalance_buffer"]

        w_s = build_weights_from_canonical_spec(v2, scanon, start_idx=start_idx, end_idx=end_idx)
        r_s = simulate_weights_returns(ds, w_s, start_idx=start_idx, fee_bps=sfee, rebalance_buffer=sbuf)
        m_s = overfit.moments(r_s)

        per_strat_weights[sid] = w_s
        per_strat_rets[sid] = r_s
        alloc_map[sid] = nw
        blended_fee_bps += nw * sfee
        member_per_bar_srs.append(overfit.sharpe(r_s))
        per_strat_metrics[sid] = {
            "normalized_weight": nw,
            "fee_bps": sfee,
            "spec_sha256": entry["spec_sha256"],
            "performance": {
                **summarize_returns(r_s),
                "skewness": round(m_s.skew, 3),
                "kurtosis": round(m_s.kurtosis, 3),
            },
            "yearly": _yearly_stats(eval_dates, r_s),
        }

    def _build_capped_portfolio_weights(weights_alloc: dict[str, float]) -> tuple[list[dict[str, float]], float]:
        b_fee = round(
            sum(weights_alloc.get(e["id"], 0.0) * e["canonical_spec"]["execution"]["fee_bps"] for e in pcanon["strategies"]),
            4,
        )
        if pcanon["allocation_mode"] == "carver_idm":
            comb = combine_strategies_carver_idm(
                per_strat_weights,
                per_strat_rets,
                weights_alloc,
                target_portfolio_vol=pcanon["target_portfolio_vol"],
                max_gross_leverage=pcanon["max_portfolio_gross_leverage"],
            )
            if abs(pcanon["portfolio_leverage"] - 1.0) > 1e-6:
                lev = pcanon["portfolio_leverage"]
                comb = [{k: v * lev for k, v in row.items()} for row in comb]
        else:
            comb = _combine_weights(per_strat_weights, weights_alloc, leverage=pcanon["portfolio_leverage"])

        max_c_net = pcanon["max_coin_net_leverage"]
        max_p_gross = pcanon["max_portfolio_gross_leverage"]
        out_w: list[dict[str, float]] = []
        for row in comb:
            clipped = {sym: max(-max_c_net, min(max_c_net, w)) for sym, w in row.items() if abs(w) > 1e-7}
            gross = sum(abs(w) for w in clipped.values())
            if gross > max_p_gross and gross > 0.0:
                sc = max_p_gross / gross
                clipped = {sym: w * sc for sym, w in clipped.items()}
            out_w.append(clipped)
        return out_w, b_fee

    capped_weights, blended_fee_bps = _build_capped_portfolio_weights(alloc_map)

    reb_buf = pcanon["rebalance_buffer"]
    mmr = pcanon["maintenance_margin_rate"]
    gates = pcanon["gates"]

    port_rets = simulate_weights_returns(
        ds, capped_weights, start_idx=start_idx, fee_bps=blended_fee_bps, rebalance_buffer=reb_buf
    )
    port_perf = summarize_returns(port_rets)
    port_moms = overfit.moments(port_rets)
    margin_rep = evaluate_margin_and_exposure(
        ds, capped_weights, start_idx=start_idx, fee_bps=blended_fee_bps, rebalance_buffer=reb_buf, maintenance_margin_rate=mmr
    )

    port_pbo_summary: dict[str, Any] | None = None
    weight_grid_trials_out: list[dict[str, Any]] = []
    dsr_trial_sharpes = list(member_per_bar_srs)
    if len(pcanon["weight_grid"]) >= 2:
        grid_ret_series: list[list[float]] = []
        grid_srs: list[float] = []
        for wg_map in pcanon["weight_grid"]:
            gw, gfee = _build_capped_portfolio_weights(wg_map)
            gr = simulate_weights_returns(ds, gw, start_idx=start_idx, fee_bps=gfee, rebalance_buffer=reb_buf)
            gst = summarize_returns(gr)
            grid_ret_series.append(gr)
            grid_srs.append(overfit.sharpe(gr))
            weight_grid_trials_out.append({"weights": wg_map, "sharpe": gst["sharpe"], "cagr_pct": gst["cagr_pct"], "max_drawdown_pct": gst["max_drawdown_pct"]})
        dsr_trial_sharpes = grid_srs
        raw_port_pbo = overfit.pbo_cscv(grid_ret_series, blocks=8)
        if raw_port_pbo is not None:
            port_pbo_summary = {
                "pbo": round(raw_port_pbo["pbo"], 4),
                "prob_oos_loss": round(raw_port_pbo["prob_oos_loss"], 4),
                "logit_median": round(raw_port_pbo["logit_median"], 4),
                "splits": raw_port_pbo["splits"],
                "blocks": raw_port_pbo["blocks"],
                "bars_per_block": raw_port_pbo["bars_per_block"],
            }

    sids = [e["id"] for e in pcanon["strategies"]]
    corr_full = {a: {b: _corr_pair(per_strat_rets[a], per_strat_rets[b]) for b in sids} for a in sids}
    chop_offset = next((i for i, d in enumerate(eval_dates) if d >= "2025-01-01"), 0)
    corr_2526 = (
        {a: {b: _corr_pair(per_strat_rets[a][chop_offset:], per_strat_rets[b][chop_offset:]) for b in sids} for a in sids}
        if len(eval_dates) - chop_offset >= 15
        else {}
    )

    mcpt_rep = run_mcpt(
        ds, capped_weights, start_idx=start_idx, fee_bps=blended_fee_bps, n_perms=gates["mcpt_perms"], seed=gates["mcpt_seed"]
    )
    dsr_rep = compute_dsr_report(
        port_rets,
        empirical_trial_sharpes=dsr_trial_sharpes,
        n_grid=tuple(sorted({10, 30, 100, max(2, gates["dsr_trials_ref"]), max(2, len(pcanon["weight_grid"]))})),
    )
    lag_rep = run_lag_stress_test(ds, capped_weights, start_idx=start_idx, fee_bps=blended_fee_bps)
    verdict = _evaluate_gates(
        sharpe=port_perf["sharpe"],
        liquidated=margin_rep["liquidated"],
        mcpt=mcpt_rep,
        pbo_info=port_pbo_summary,
        lag=lag_rep,
        gates_cfg=gates,
    )

    return {
        "schema": "catos.portfolio_workbench_result.v1",
        "spec_echo": {
            "portfolio_spec_sha256": echo["portfolio_spec_sha256"],
            "blended_fee_bps": blended_fee_bps,
            "canonical_portfolio_spec": pcanon,
            "eval_window": {
                "start_date": eval_dates[0],
                "end_date": eval_dates[-1],
                "eval_days": len(eval_dates),
                "warmup_days": start_idx,
            },
        },
        "portfolio_performance": {
            **port_perf,
            "skewness": round(port_moms.skew, 3),
            "kurtosis": round(port_moms.kurtosis, 3),
        },
        "margin_and_exposure": margin_rep,
        "yearly_breakdown": _yearly_stats(eval_dates, port_rets),
        "per_strategy": per_strat_metrics,
        "correlation_matrix": corr_full,
        "correlation_matrix_2025_2026": corr_2526,
        "statistical_gates": {
            "mcpt": mcpt_rep,
            "dsr": dsr_rep,
            "cscv_pbo": port_pbo_summary,
            "lag_stress": lag_rep,
            "verdict": verdict,
        },
        "weight_grid_trials": weight_grid_trials_out,
    }


def backtest_os_catalog() -> dict[str, Any]:
    """Metadata catalog for UI / AI Agent discovery of Declarative Backtest & Portfolio Workbench."""
    return {
        "contract": "catos.backtest_os.v1",
        "declarative_spec_version": DECLARATIVE_SPEC_VERSION,
        "portfolio_spec_version": PORTFOLIO_SPEC_VERSION,
        "allowed_crypto_swaps": sorted(ALLOWED_CRYPTO_SWAPS),
        "universe_macros": {k: list(v) for k, v in UNIVERSE_MACROS.items()},
        "signal_families": SUPPORTED_SIGNAL_FAMILIES,
        "builtin_strategy_presets": list(BUILTIN_STRATEGY_PRESETS.keys()),
        "allocation_modes": ["fixed_weights", "carver_idm"],
        "boundary_policy": "嚴守 2026-12-07 專案邊界：僅接受白名單加密 USDT-SWAP；美股正股／ETF（歸 UAnalyze）與未硬隔離美股永續一律於規格層拒絕。",
    }
