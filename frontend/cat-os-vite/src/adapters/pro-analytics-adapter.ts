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
    next_funding_ms?: number | null;
    countdown_sec?: number | null;
    oi_usd?: number | null;
    vol_24h_usd?: number | null;
    rsi14: number | null;
    atr_pct: number | null;
    as_of_ms: number;
  };
  status?: "ok" | "partial" | "degraded";
  mode?: "okx_public_live" | "local_archive_fallback" | "unavailable";
  fetched_at?: string;
  live_error?: string;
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

import { getCached, swrFetch } from "@/lib/swr-cache";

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

export function getCachedProCatalog(): ProCatalogResponse | undefined {
  return getCached<ProCatalogResponse>("pro:catalog", undefined, "pro:catalog");
}

export function fetchProCatalog(force = false): Promise<ProCatalogResponse> {
  return swrFetch("pro:catalog", () => reqJson<ProCatalogResponse>("/api/pro/catalog"), {
    ttlMs: 300_000,
    force,
    persistKey: "pro:catalog",
  });
}

export function getCachedProCandles(symbol: string, interval = "4H", limit = 360): ProCandlesResponse | undefined {
  return getCached<ProCandlesResponse>(`pro:candles:${symbol}:${interval}:${limit}`);
}

export function fetchProCandles(
  symbol: string,
  interval = "4H",
  limit = 360,
  force = false
): Promise<ProCandlesResponse> {
  const q = new URLSearchParams({ symbol, interval, limit: String(limit) });
  return swrFetch(
    `pro:candles:${symbol}:${interval}:${limit}`,
    () => reqJson<ProCandlesResponse>(`/api/pro/candles?${q.toString()}`),
    { ttlMs: 60_000, force }
  );
}

export function getCachedProRadar(template = "all"): ProRadarResponse | undefined {
  const key = `pro:radar:${template}`;
  return getCached<ProRadarResponse>(key, undefined, key);
}

export function fetchProRadar(template = "all", force = false): Promise<ProRadarResponse> {
  const q = new URLSearchParams({ template });
  const key = `pro:radar:${template}`;
  return swrFetch(
    key,
    () => reqJson<ProRadarResponse>(`/api/pro/radar?${q.toString()}`),
    { ttlMs: 30_000, force, persistKey: key }
  );
}

export function getCachedProSmcAnalysis(symbol: string, interval = "4H"): ProSmcResponse | undefined {
  return getCached<ProSmcResponse>(`pro:smc:${symbol}:${interval}`);
}

export function fetchProSmcAnalysis(
  symbol: string,
  interval = "4H",
  force = false
): Promise<ProSmcResponse> {
  const q = new URLSearchParams({ symbol, interval });
  return swrFetch(
    `pro:smc:${symbol}:${interval}`,
    () => reqJson<ProSmcResponse>(`/api/pro/smc-analysis?${q.toString()}`),
    { ttlMs: 60_000, force }
  );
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
  days = 365,
  force = false
): Promise<ProLeverageLabResponse> {
  const q = new URLSearchParams({ symbol, days: String(days) });
  return swrFetch(
    `pro:leverage:${symbol}:${days}`,
    () => reqJson<ProLeverageLabResponse>(`/api/pro/leverage-lab?${q.toString()}`),
    { ttlMs: 300_000, force }
  );
}

export function fetchProResearchSuite(
  symbols: string[],
  days = 180,
  heatmapSymbol = "BTC-USDT-SWAP",
  force = false
): Promise<ProResearchSuiteResponse> {
  const key = `pro:suite:${symbols.join(",")}:${days}:${heatmapSymbol}`;
  const q = new URLSearchParams({
    symbols: symbols.join(","),
    days: String(days),
    heatmap_symbol: heatmapSymbol,
  });
  return swrFetch(
    key,
    () => reqJson<ProResearchSuiteResponse>(`/api/pro/research-suite?${q.toString()}`),
    { ttlMs: 300_000, force }
  );
}

// ============================================================================
// Live Public Market & Macro Intelligence (/api/pro/live/*)
// ============================================================================

export interface LiveOkxTickerRow {
  symbol: string;
  base: string;
  last: number;
  open_24h: number;
  high_24h: number;
  low_24h: number;
  change_24h_pct: number;
  vol_24h_usd: number;
  oi_usd: number;
  oi_coin: number;
  funding_rate_pct: number | null;
  funding_apr_pct: number | null;
  next_funding_ms: number | null;
  countdown_sec: number | null;
  ts_ms: number;
}

export interface LiveOkxMarketResponse {
  status: "ok" | "partial" | "degraded";
  source: string;
  fetched_at: string;
  total_usdt_swaps: number;
  core_rows: LiveOkxTickerRow[];
  top_volume_rows: LiveOkxTickerRow[];
  errors: string[];
}

export interface LiveOptionsExpiryRow {
  expiry: string;
  expiry_date: string;
  dte: number;
  call_oi: number;
  put_oi: number;
  total_oi_usd: number;
  pcr: number;
  max_pain: number;
  max_pain_dist_pct: number;
  in_gex_window: boolean;
}

export interface LiveOptionsGexStrike {
  strike: number;
  call_gex_m: number;
  put_gex_m: number;
  net_gex_m: number;
  call_oi: number;
  put_oi: number;
}

export interface LiveOptionsResponse {
  status: "ok" | "partial" | "degraded";
  currency: string;
  source: string;
  fetched_at: string;
  spot_price: number;
  summary: {
    contracts_count?: number;
    total_call_oi?: number;
    total_put_oi?: number;
    total_oi_usd?: number;
    pcr?: number;
    atm_iv_pct?: number | null;
    volume_24h_usd?: number;
    net_gex_m?: number;
    regime?: "positive_gamma" | "negative_gamma";
    regime_zh?: string;
    call_wall?: number | null;
    put_wall?: number | null;
    gamma_flip?: number | null;
    nearest_expiry?: string | null;
    nearest_max_pain?: number | null;
    okx_reference_oi_coin?: number | null;
    gex_window_expiries?: string[];
  };
  expiries: LiveOptionsExpiryRow[];
  gex_by_strike: LiveOptionsGexStrike[];
  methodology?: string;
  errors: string[];
}

export interface LiveHyperliquidMarketRow {
  coin: string;
  mark_px: number;
  oracle_px: number;
  change_24h_pct: number;
  oi_coin: number;
  oi_usd: number;
  vol_24h_usd: number;
  funding_1h_pct: number;
  funding_apr_pct: number;
  premium_pct: number;
  max_leverage: number;
}

export interface LiveCrossExchangeArbRow {
  base: string;
  okx_symbol: string;
  okx_price: number;
  hl_price: number;
  price_basis_bps: number;
  okx_apr_pct: number;
  hl_apr_pct: number;
  spread_apr_pct: number;
  direction: string;
  okx_oi_usd: number;
  hl_oi_usd: number;
  hl_vol_24h_usd: number;
}

export interface LiveHyperliquidResponse {
  status: "ok" | "partial" | "degraded";
  source: string;
  fetched_at: string;
  summary: {
    listed_perps?: number;
    total_oi_usd?: number;
    total_oi_double_sided_usd?: number;
    total_vol_24h_usd?: number;
    top30_avg_apr_pct?: number;
    positive_funding_count?: number;
    negative_funding_count?: number;
    oi_note?: string;
  };
  top_markets: LiveHyperliquidMarketRow[];
  cross_exchange_arb: LiveCrossExchangeArbRow[];
  errors: string[];
}

export interface LiveMacroResponse {
  status: "ok" | "partial" | "degraded";
  source: string;
  fetched_at: string;
  regime: {
    score: number;
    label: string;
    factors: {
      id: string;
      name: string;
      weight: number;
      score: number;
      value: string;
      note: string;
    }[];
  };
  liquidity: {
    as_of: string | null;
    net_liquidity_b: number | null;
    walcl_b: number | null;
    tga_b: number | null;
    rrp_b: number | null;
    chg_1w_b: number | null;
    chg_4w_b: number | null;
    chg_13w_b: number | null;
    series: {
      date: string;
      walcl_b: number;
      tga_b: number;
      rrp_b: number;
      net_liquidity_b: number;
    }[];
  };
  rates: {
    sofr: number | null;
    sofr_date: string | null;
    iorb: number | null;
    sofr_iorb_spread_bps: number | null;
    dgs10: number | null;
    dgs10_date: string | null;
    dgs30: number | null;
    curve_30_10_bps: number | null;
  };
  cftc_btc_cot: {
    summary: {
      report_date: string;
      contract_size_btc: number;
      open_interest: number;
      open_interest_btc: number;
      asset_mgr_net: number;
      asset_mgr_wow: number;
      asset_mgr_percentile: number;
      lev_money_net: number;
      lev_money_wow: number;
      lev_money_percentile: number;
      history_weeks: number;
    } | null;
    series: {
      date: string;
      open_interest: number;
      open_interest_btc: number;
      asset_mgr_net: number;
      lev_money_net: number;
    }[];
  };
  errors: string[];
}

export interface LiveUsStocksResponse {
  status: "ok" | "partial" | "degraded";
  source: string;
  fetched_at: string;
  indices: {
    symbol: string;
    name: string;
    price: number;
    change_1d_pct: number;
    change_5d_pct: number;
    change_20d_pct: number;
    high_52w: number;
    from_52w_high_pct: number;
  }[];
  crypto_equities: {
    symbol: string;
    name: string;
    price: number;
    change_1d_pct: number;
    change_5d_pct: number;
    change_20d_pct: number;
    from_52w_high_pct: number;
  }[];
  sector_rotation: {
    symbol: string;
    name: string;
    price: number;
    change_1d_pct: number;
    change_5d_pct: number;
    change_20d_pct: number;
    rs_ratio: number;
    rs_momentum: number;
    quadrant: "leading" | "weakening" | "improving" | "lagging";
    quadrant_zh: string;
  }[];
  methodology?: string;
  errors: string[];
}

export function getCachedLiveOkxMarket(): LiveOkxMarketResponse | undefined {
  return getCached<LiveOkxMarketResponse>("pro:live:okx-market");
}

export function fetchLiveOkxMarket(refresh = false): Promise<LiveOkxMarketResponse> {
  const q = refresh ? "?refresh=true" : "";
  return swrFetch(
    "pro:live:okx-market",
    () => reqJson<LiveOkxMarketResponse>(`/api/pro/live/okx-market${q}`),
    { ttlMs: 15_000, force: refresh }
  );
}

export function getCachedLiveCandles(
  symbol: string,
  interval = "4H",
  limit = 300
): ProCandlesResponse | undefined {
  return getCached<ProCandlesResponse>(`pro:live:candles:${symbol}:${interval}:${limit}`);
}

export function fetchLiveCandles(
  symbol: string,
  interval = "4H",
  limit = 300,
  refresh = false
): Promise<ProCandlesResponse> {
  const q = new URLSearchParams({
    symbol,
    interval,
    limit: String(limit),
    refresh: String(refresh),
  });
  return swrFetch(
    `pro:live:candles:${symbol}:${interval}:${limit}`,
    () => reqJson<ProCandlesResponse>(`/api/pro/live/candles?${q.toString()}`),
    { ttlMs: 15_000, force: refresh }
  );
}

export function getCachedLiveOptions(currency: "BTC" | "ETH" = "BTC"): LiveOptionsResponse | undefined {
  return getCached<LiveOptionsResponse>(`pro:live:options:${currency}`);
}

export function fetchLiveOptions(
  currency: "BTC" | "ETH" = "BTC",
  refresh = false
): Promise<LiveOptionsResponse> {
  const q = new URLSearchParams({ currency, refresh: String(refresh) });
  return swrFetch(
    `pro:live:options:${currency}`,
    () => reqJson<LiveOptionsResponse>(`/api/pro/live/options?${q.toString()}`),
    { ttlMs: 60_000, force: refresh }
  );
}

export function getCachedLiveHyperliquid(): LiveHyperliquidResponse | undefined {
  return getCached<LiveHyperliquidResponse>("pro:live:hyperliquid");
}

export function fetchLiveHyperliquid(refresh = false): Promise<LiveHyperliquidResponse> {
  const q = refresh ? "?refresh=true" : "";
  return swrFetch(
    "pro:live:hyperliquid",
    () => reqJson<LiveHyperliquidResponse>(`/api/pro/live/hyperliquid${q}`),
    { ttlMs: 30_000, force: refresh }
  );
}

export function getCachedLiveMacro(): LiveMacroResponse | undefined {
  return getCached<LiveMacroResponse>("pro:live:macro");
}

export function fetchLiveMacro(refresh = false): Promise<LiveMacroResponse> {
  const q = refresh ? "?refresh=true" : "";
  return swrFetch(
    "pro:live:macro",
    () => reqJson<LiveMacroResponse>(`/api/pro/live/macro${q}`),
    { ttlMs: 300_000, force: refresh }
  );
}

export function getCachedLiveUsStocks(): LiveUsStocksResponse | undefined {
  return getCached<LiveUsStocksResponse>("pro:live:us-stocks");
}

export function fetchLiveUsStocks(refresh = false): Promise<LiveUsStocksResponse> {
  const q = refresh ? "?refresh=true" : "";
  return swrFetch(
    "pro:live:us-stocks",
    () => reqJson<LiveUsStocksResponse>(`/api/pro/live/us-stocks${q}`),
    { ttlMs: 60_000, force: refresh }
  );
}
