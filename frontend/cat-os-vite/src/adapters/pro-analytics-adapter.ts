/**
 * Typed HTTP adapter for CatOS Pro read-only analytics & simulation endpoints (/api/pro/*).
 * Powered strictly by authorized local OKX historical datasets under data/okx/.
 */

export interface ProSymbolMeta {
  symbol: string;
  base: string;
  kind: "swap" | "spot";
  intervals: string[];
  bars_4h: number;
  funding_points: number;
  from_ms: number | null;
  to_ms: number | null;
  last_close: number | null;
  change_24h_pct: number;
  latest_funding_rate: number | null;
}

export interface ProRadarTemplate {
  id: string;
  name: string;
  description: string;
  logic: string;
  conditions: string[];
  hits?: number;
}

export interface ProCatalogResponse {
  source: string;
  symbols: ProSymbolMeta[];
  templates: ProRadarTemplate[];
  generated_at: string;
}

export interface ProCandleBar {
  t: number;
  o: number;
  h: number;
  l: number;
  c: number;
  ema20: number | null;
  ema50: number | null;
  ema200: number | null;
  rsi14: number | null;
  atr14: number | null;
  bb_upper: number | null;
  bb_mid: number | null;
  bb_lower: number | null;
}

export interface ProCandlesResponse {
  symbol: string;
  interval: string;
  source: string;
  summary: {
    price: number;
    change_24h_pct: number;
    high_24h: number;
    low_24h: number;
    funding_rate_pct: number;
    funding_apr_pct: number;
    rsi14: number | null;
    atr_pct: number | null;
    as_of_ms: number;
  };
  key_levels: {
    resistances: number[];
    supports: number[];
  };
  swings: { index: number; t: number; kind: "high" | "low"; price: number }[];
  bars: ProCandleBar[];
  funding: { t: number; rate_pct: number; apr_pct: number }[];
}

export interface ProRadarRow {
  symbol: string;
  base: string;
  price: number;
  change_4h_pct: number;
  change_24h_pct: number;
  change_7d_pct: number;
  change_30d_pct: number;
  rsi_4h: number;
  atr_pct_4h: number;
  range_pos_24h: number;
  extension_atr: number;
  bb_bw_percentile: number;
  amp_percentile: number;
  funding_rate_pct: number;
  funding_apr_pct: number;
  funding_7d_avg_apr_pct: number;
  funding_trend: string;
  crowding_long: number;
  crowding_short: number;
  regime: string;
  dc20_high: number;
  dc20_low: number;
  ema20: number;
  ema50: number;
  ema200: number;
  risk_flags: string[];
  matched_templates: string[];
  as_of_ms: number;
}

export interface ProRadarResponse {
  source: string;
  universe_count: number;
  active_template: string;
  templates: ProRadarTemplate[];
  rows: ProRadarRow[];
  all_rows: ProRadarRow[];
  generated_at: string;
}

export interface ProSmcResponse {
  symbol: string;
  interval: string;
  source: string;
  as_of_ms: number;
  price: number;
  side: "long" | "short";
  side_zh: string;
  score: number;
  conviction: string;
  plan: {
    entry_low: number;
    entry_high: number;
    tp1: number;
    tp2: number;
    stop_loss: number;
    rr1: number;
    rr2: number;
    horizon: string;
    summary: string;
  };
  patterns: { name: string; category: string }[];
  confluence: {
    aligned_count: number;
    total: number;
    bull_votes: number;
    items: { name: string; score: number; max: number; detail: string }[];
  };
  technicals: { name: string; value: string; bias: string; note: string }[];
  scenarios: {
    primary: string;
    invalidation: string;
    alternative: string;
  };
  risk_warnings: string[];
  narrative: string;
}

export interface ProPlanScoreRequest {
  symbol: string;
  side: "long" | "short";
  entry: number;
  stop_loss: number;
  take_profits: number[];
  leverage: number;
  margin_usdt: number;
  fee_bps?: number;
}

export interface ProPlanScoreResponse {
  symbol: string;
  side: "long" | "short";
  score: number;
  grade: string;
  metrics: {
    notional_usdt: number;
    liq_price: number;
    liq_to_sl_ratio: number;
    gross_rr: number;
    net_rr: number;
    net_tp_usdt: number;
    net_sl_usdt: number;
    roundtrip_fee_usdt: number;
    breakeven_win_rate_pct: number;
    sl_margin_loss_pct: number;
  };
  factors: { id: string; name: string; weight: number; score: number; note: string }[];
  review_sections: { title: string; body: string }[];
  disclaimer: string;
}

export interface ProBotSimulateRequest {
  bot_type: "GRID" | "DCA" | "NEUTRAL";
  symbol: string;
  investment_usdt: number;
  leverage: number;
  days: number;
  lower?: number;
  upper?: number;
  grids?: number;
  spacing?: "GEO" | "ARITH";
  safety_orders?: number;
  step_pct?: number;
  tp_pct?: number;
  volume_scale?: number;
}

export interface ProBotSimulateResponse {
  bot_type: "GRID" | "DCA" | "NEUTRAL";
  symbol: string;
  days: number;
  current_price: number;
  preview: Record<string, unknown>;
  backtest: {
    pnl_usdt: number;
    pnl_pct: number;
    apr_pct: number;
    max_drawdown_pct: number;
    trades: number;
    cycles: number;
    equity: { t: number; equity: number }[];
  };
  source: string;
}

export interface ProLeverageLabResponse {
  symbol: string;
  interval: string;
  days: number;
  bars: number;
  trials_7d: number;
  distribution: {
    mean_pct: number;
    vol_pct: number;
    annualized_vol_pct: number;
    skew: number;
    excess_kurtosis: number;
    student_t_df: number;
    best_bar_pct: number;
    worst_bar_pct: number;
    worst_wick_pct: number;
    quantiles: { q: number; pct: number }[];
  };
  survival: {
    leverage: number;
    liq_distance_pct: number;
    long_liq_pct: number;
    long_survival_pct: number;
    short_liq_pct: number;
    short_survival_pct: number;
  }[];
  methodology: string;
}

export interface ProResearchSuiteResponse {
  source: string;
  heatmap: {
    symbol: string;
    rows: { year: number; months: Record<string, number | null>; annual_pct: number | null }[];
    month_stats: Record<string, { avg: number | null; median: number | null; win_rate: number | null }>;
    profitable_days: number;
    total_days: number;
    profitable_days_pct: number;
  };
  compare: {
    symbols: string[];
    days: number;
    points: Record<string, number>[];
    correlation: Record<string, Record<string, number>>;
  };
  stress_events: {
    date: string;
    open: number;
    high: number;
    low: number;
    close: number;
    change_pct: number;
    amplitude_pct: number;
    funding_rate_pct: number;
    direction: string;
  }[];
}

async function reqJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = (await res.json()) as { detail?: string };
      if (body?.detail) detail = body.detail;
    } catch {
      // ignore json parse failure
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export function fetchProCatalog(): Promise<ProCatalogResponse> {
  return reqJson<ProCatalogResponse>("/api/pro/catalog");
}

export function fetchProCandles(
  symbol: string,
  interval = "4H",
  limit = 360
): Promise<ProCandlesResponse> {
  const q = new URLSearchParams({ symbol, interval, limit: String(limit) });
  return reqJson<ProCandlesResponse>(`/api/pro/candles?${q.toString()}`);
}

export function fetchProRadar(template = "all"): Promise<ProRadarResponse> {
  const q = new URLSearchParams({ template });
  return reqJson<ProRadarResponse>(`/api/pro/radar?${q.toString()}`);
}

export function fetchProSmcAnalysis(
  symbol: string,
  interval = "4H"
): Promise<ProSmcResponse> {
  const q = new URLSearchParams({ symbol, interval });
  return reqJson<ProSmcResponse>(`/api/pro/smc-analysis?${q.toString()}`);
}

export function postProPlanScore(body: ProPlanScoreRequest): Promise<ProPlanScoreResponse> {
  return reqJson<ProPlanScoreResponse>("/api/pro/plan-score", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function postProBotSimulate(body: ProBotSimulateRequest): Promise<ProBotSimulateResponse> {
  return reqJson<ProBotSimulateResponse>("/api/pro/bot-simulate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function fetchProLeverageLab(
  symbol: string,
  days = 365
): Promise<ProLeverageLabResponse> {
  const q = new URLSearchParams({ symbol, days: String(days) });
  return reqJson<ProLeverageLabResponse>(`/api/pro/leverage-lab?${q.toString()}`);
}

export function fetchProResearchSuite(
  symbols: string[],
  days = 180,
  heatmapSymbol = "BTC-USDT-SWAP"
): Promise<ProResearchSuiteResponse> {
  const q = new URLSearchParams({
    symbols: symbols.join(","),
    days: String(days),
    heatmap_symbol: heatmapSymbol,
  });
  return reqJson<ProResearchSuiteResponse>(`/api/pro/research-suite?${q.toString()}`);
}
