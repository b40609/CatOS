/**
 * Read-only adapter for CatOS intel-v2 engine (`/api/intel-v2/*`).
 *
 * Dynamically imported by V2IntelEnginePage so the initial dashboard bundle pays 0 KB.
 * Uses SWR in-memory cache with graceful handling of `no_snapshot` / `not_mounted` / error states.
 */
import { getCached, swrFetch } from "@/lib/swr-cache";

export interface IntelV2NoSnapshot {
  state: "no_snapshot";
  section: string;
  hint: string;
}

export function isNoSnapshot(v: unknown): v is IntelV2NoSnapshot {
  return Boolean(v && typeof v === "object" && (v as { state?: string }).state === "no_snapshot");
}

export interface IntelV2StatusDto {
  contract: string;
  db: string;
  last_scan: {
    ts_ms: number;
    universe_n: number;
    deep_n: number;
    latency_ms: number;
    errors: unknown[];
    age_s: number;
  } | null;
  ext_last_ms: Record<string, number>;
  scanner: string;
  observed_at: string;
}

export interface IntelV2RegimeBucket {
  bucket_ms: number;
  major: number;
  alt: number;
  context: number;
  state: string;
}

export interface IntelV2RegimeSegment {
  state: string;
  start_ms: number;
  end_ms: number;
  buckets: number;
}

export interface IntelV2RegimeResponse {
  hours: number;
  buckets: IntelV2RegimeBucket[];
  segments: IntelV2RegimeSegment[];
  states: string[];
}

export interface IntelV2FundingRow {
  symbol: string;
  funding_apr: number;
  interval_h: number;
  apr_7d: number | null;
  apr_7d_source?: string | null;
  chg24h_pct: number | null;
  oi_usd: number | null;
}

export interface IntelV2OiWaterRow {
  symbol: string;
  oi_mcap_pct: number;
  oi_usd: number;
  mcap_usd: number;
  above_p90: boolean;
  oi_7d_chg_pct: number | null;
  price_7d_chg_pct: number | null;
  funding_apr: number | null;
  tags: string[];
}

export interface IntelV2MatrixRow {
  symbol: string;
  price: number;
  chg24h_pct: number;
  funding_apr: number;
  smf: number;
  grade: string;
  patterns: string[];
  lights: string[];
  resonance: number;
  trend: {
    "15m"?: number;
    "1h"?: number;
    "4h"?: number;
    "1d"?: number;
  };
  vs_btc?: {
    rs_24h_pp: number | null;
    corr_1h_7d: number | null;
    desync_tfs: string[];
    independent: string;
  };
  key_levels?: {
    nearest?: {
      level: string;
      dist_pct: number;
      within: boolean;
    };
  };
  atr_pct: number | null;
  anomaly_z?: {
    price?: number;
    volume_x?: number;
    flow?: number;
    oi?: number;
  };
}

export interface IntelV2RadarPayload {
  status: string;
  scanned_at: string;
  bucket_ms: number;
  universe_n: number;
  deep_n: number;
  regime: {
    now: IntelV2RegimeBucket | null;
    segments_24h: IntelV2RegimeSegment[];
  };
  fear_greed: Array<{ value: number; label: string; ts: number }>;
  funding: {
    count: number;
    positive: number;
    zero: number;
    negative: number;
    extreme_count: number;
    extreme_rule: string;
    majors_avg_apr: number | null;
    by_interval: Record<string, number>;
    histogram_apr: Array<{ lo: number; hi: number; count: number }>;
    extreme: IntelV2FundingRow[];
    table: IntelV2FundingRow[];
  };
  oi_water: {
    count: number;
    median_pct: number | null;
    p90_pct: number | null;
    rows: IntelV2OiWaterRow[];
    rule: string;
  };
  matrix: IntelV2MatrixRow[];
  desync: Array<{
    symbol: string;
    rs_24h_pp: number | null;
    corr_1h_7d: number | null;
    desync_tfs: string[];
    independent: string;
  }>;
  cards: { opened: number; upgraded: number; closed: number };
  latency_ms?: Record<string, number>;
  errors?: unknown[];
  methodology?: Record<string, string>;
}

export interface IntelV2SignalCard {
  card_id: number;
  symbol: string;
  direction: number;
  stage: string;
  opened_ms: number;
  open_price: number;
  best_price: number | null;
  worst_price: number | null;
  last_price: number | null;
  last_ms: number | null;
  closed_ms: number | null;
  close_price: number | null;
  close_reason: string | null;
  atr_pct: number | null;
  ret_1h: number | null;
  ret_4h: number | null;
  ret_24h: number | null;
  ret_7d: number | null;
  mfe_pct: number | null;
  mae_pct: number | null;
  signals?: {
    grade?: string;
    patterns?: string[];
    probe?: {
      hits?: number;
      z?: { price?: number; volume_x?: number; flow?: number; oi?: number };
    };
  };
}

export interface IntelV2CardsPayload {
  state: "open" | "closed";
  items: IntelV2SignalCard[];
}

export interface IntelV2ProofPayload {
  lookback_days: number;
  move_pct: number;
  cards_total: number;
  resolved: number;
  unresolved_no_price: number;
  pending: number;
  up_rate_pct: number | null;
  down_rate_pct: number | null;
  baseline_up_pct: number | null;
  baseline_down_pct: number | null;
  up_multiple: number | null;
  down_multiple: number | null;
  up_pp_vs_vol_matched: number | null;
  down_pp_vs_vol_matched: number | null;
  daily: Array<{
    day: string;
    cards: number;
    resolved: number;
    up: number;
    down: number;
    exp_up: number;
    exp_dn: number;
  }>;
  method: string;
}

export interface IntelV2OptionsReport {
  bucket: string;
  currency: string;
  plain: string[];
  advanced: string[];
  generated_at: string;
  deterministic: boolean;
}

export interface IntelV2OptionsPayload {
  status: string;
  currency: "BTC" | "ETH";
  fetched_at: string;
  stored_at_ms?: number;
  contracts: number;
  cards: {
    spot: number | null;
    gamma_flip: number | null;
    net_gex_m: number | null;
    atm_iv_1w: number | null;
    rv_7d: number | null;
    iv_minus_rv: number | null;
    rr25_1w: number | null;
    fly25_1w: number | null;
    pc_oi_ratio: number | null;
    dvol: number | null;
    dvol_change_24h: number | null;
    volume_24h_usd: number | null;
    max_pain_nearest: number | null;
  };
  levels: {
    flip: number | null;
    max_positive_gamma_strike: number | null;
    max_negative_gamma_strike: number | null;
    max_pain: number | null;
  };
  gamma_profile: Array<{ price: number; net_gex_m: number }>;
  expiries: Array<{
    expiry: string;
    dte: number;
    forward: number;
    atm_iv: number | null;
    iv_25c: number | null;
    iv_25p: number | null;
    rr_25: number | null;
    fly_25: number | null;
    strikes: number;
  }>;
  constant_maturity: Array<{
    tenor: string;
    days: number;
    atm_iv: number | null;
    rr_25: number | null;
    fly_25: number | null;
    extrapolated: boolean;
  }>;
  sabr?: Array<{
    ok: boolean;
    expiry: string;
    dte: number;
    alpha: number;
    beta: number;
    rho: number;
    nu: number;
    rmse_vol_pts: number;
    points: number;
  }>;
  report?: IntelV2OptionsReport | null;
  methodology?: string;
  errors?: unknown[];
}

export type OptionGreekKind = "gamma" | "delta" | "vanna" | "charm" | "volga";

export interface IntelV2OptionsSurfacePayload {
  greek: OptionGreekKind;
  unit: string;
  iv_shift_pts: number;
  spot: number;
  price_pcts: number[];
  prices: number[];
  rows: Array<{ days_forward: number; values_m: number[] }>;
}

export interface IntelV2OptionsPayoffPayload {
  currency: string;
  spot: number;
  legs: Array<{ type: string; strike: number; qty: number; premium: number }>;
  payoff: Array<{ price: number; pnl: number }>;
  hedge: {
    net_delta: number;
    hedge_perp_qty: number;
    net_gamma: number;
    net_vega_usd_per_pt: number;
  };
}

export interface IntelV2LiqPayload {
  market_stretch: number | null;
  market_bar_ms: number | null;
  rows: Array<{ symbol: string; stretch: number; state: string; bar_ms: number }>;
  recent_signals: Array<{ symbol: string; kind: string; bar_ms: number; close: number; stretch: number }>;
  definition: string;
  evidence: string;
  stored_at_ms?: number;
}

export interface IntelV2EtfAsset {
  asset: string;
  status: string;
  unit: string;
  latest_date: string | null;
  latest_total: number | null;
  sum_5d: number | null;
  sum_20d: number | null;
  cumulative: number | null;
  series: Array<{ date: string; total: number }>;
}

export interface IntelV2EtfPayload {
  status: string;
  assets: Record<string, IntelV2EtfAsset>;
  errors: unknown[];
  source: string;
  fetched_at: string;
  stored_at_ms?: number;
}

export interface IntelV2WhalesPayload {
  status: string;
  cohorts: Array<{
    cohort: string;
    status: string;
    as_of: string;
    btc: number;
    base_date: string;
    net_30d_btc: number;
    net_30d_pct: number;
    series: Array<{ d: string; btc: number }>;
  }>;
  labels: Record<string, string>;
  rate_limit: string;
  fetched_at: string;
  stored_at_ms?: number;
  errors: unknown[];
}

export interface IntelV2HlCohortsPayload {
  cohorts:
    | {
        status: string;
        cohorts: Array<{
          cohort: string;
          label: string;
          sampled: number;
          population: number;
          long_usd: number;
          short_usd: number;
          long_pct: number;
          net_usd: number;
          btc_long_pct: number | null;
          eth_long_pct: number | null;
          bias: string;
        }>;
        method: string;
        leaderboard_accounts: number;
        sampled_addresses: number;
        fetched_at: string;
        errors: unknown[];
      }
    | IntelV2NoSnapshot;
  market: unknown;
}

export interface IntelV2DepthPayload {
  status: string;
  base: string;
  pct: number;
  rows: Array<{
    ok: boolean;
    exchange: string;
    mid?: number;
    bid_usd?: number;
    ask_usd?: number;
    bid_ask_ratio?: number;
    spread_bps?: number;
    truncated?: boolean;
    latency_ms?: number;
    error?: string;
  }>;
  total_bid_usd: number;
  total_ask_usd: number;
  total_ratio: number | null;
  errors: unknown[];
  note: string;
}

export interface IntelV2PositioningPayload {
  status: string;
  symbol: string;
  rings: Record<
    string,
    {
      long_pct: number;
      short_pct: number;
      ratio: number;
      series: Array<{ t: number; ratio: number }>;
    }
  >;
  cvd: Array<{ t: number; close: number; delta_usd: number; cvd_usd: number }>;
  labels: Record<string, string>;
  errors: unknown[];
}

async function fetchJson<T>(url: string, signal?: AbortSignal): Promise<T> {
  const res = await fetch(url, {
    headers: { Accept: "application/json" },
    signal,
  });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = await res.json();
      if (body && typeof body.detail === "string") detail = body.detail;
    } catch {}
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export function getCachedIntelV2Status(): IntelV2StatusDto | undefined {
  return getCached<IntelV2StatusDto>("intel-v2:status");
}

export function fetchIntelV2StatusData(force = false): Promise<IntelV2StatusDto> {
  return swrFetch("intel-v2:status", () => fetchJson<IntelV2StatusDto>("/api/intel-v2/status"), {
    ttlMs: 30_000,
    force,
  });
}

export function getCachedIntelV2Radar(): IntelV2RadarPayload | IntelV2NoSnapshot | undefined {
  return getCached<IntelV2RadarPayload | IntelV2NoSnapshot>("intel-v2:radar");
}

export function fetchIntelV2Radar(force = false): Promise<IntelV2RadarPayload | IntelV2NoSnapshot> {
  return swrFetch(
    "intel-v2:radar",
    () => fetchJson<IntelV2RadarPayload | IntelV2NoSnapshot>("/api/intel-v2/radar"),
    { ttlMs: 45_000, force },
  );
}

export function fetchIntelV2Regime(hours = 48, force = false): Promise<IntelV2RegimeResponse> {
  return swrFetch(
    `intel-v2:regime:${hours}`,
    () => fetchJson<IntelV2RegimeResponse>(`/api/intel-v2/regime?hours=${hours}`),
    { ttlMs: 60_000, force },
  );
}

export function fetchIntelV2CardsData(
  state: "open" | "closed" = "open",
  limit = 100,
  force = false,
): Promise<IntelV2CardsPayload> {
  return swrFetch(
    `intel-v2:cards:${state}:${limit}`,
    () => fetchJson<IntelV2CardsPayload>(`/api/intel-v2/cards?state=${state}&limit=${limit}`),
    { ttlMs: 30_000, force },
  );
}

export function fetchIntelV2Proof(
  days = 90,
  movePct = 20,
  force = false,
): Promise<IntelV2ProofPayload> {
  return swrFetch(
    `intel-v2:proof:${days}:${movePct}`,
    () => fetchJson<IntelV2ProofPayload>(`/api/intel-v2/proof?days=${days}&move_pct=${movePct}`),
    { ttlMs: 60_000, force },
  );
}

export function fetchIntelV2Options(
  currency: "BTC" | "ETH",
  live = false,
  force = false,
): Promise<IntelV2OptionsPayload | IntelV2NoSnapshot> {
  const qs = live ? "?live=true" : "";
  return swrFetch(
    `intel-v2:options:${currency}:${live ? "live" : "snap"}`,
    () => fetchJson<IntelV2OptionsPayload | IntelV2NoSnapshot>(`/api/intel-v2/options/${currency}${qs}`),
    { ttlMs: live ? 60_000 : 45_000, force: force || live },
  );
}

export function fetchIntelV2OptionsSurface(
  currency: "BTC" | "ETH",
  greek: OptionGreekKind,
  ivShift = 0,
): Promise<IntelV2OptionsSurfacePayload> {
  const qs = new URLSearchParams({ greek, iv_shift: String(ivShift) });
  return swrFetch(
    `intel-v2:surface:${currency}:${greek}:${ivShift}`,
    () => fetchJson<IntelV2OptionsSurfacePayload>(`/api/intel-v2/options/${currency}/surface?${qs.toString()}`),
    { ttlMs: 60_000 },
  );
}

export function fetchIntelV2OptionsReports(
  currency: "BTC" | "ETH",
  limit = 9,
): Promise<{ currency: string; items: IntelV2OptionsReport[] }> {
  return swrFetch(
    `intel-v2:opt-reports:${currency}:${limit}`,
    () => fetchJson<{ currency: string; items: IntelV2OptionsReport[] }>(`/api/intel-v2/options/${currency}/reports?limit=${limit}`),
    { ttlMs: 90_000 },
  );
}

export function fetchIntelV2OptionsPayoff(params: {
  currency: "BTC" | "ETH";
  legs: string;
  iv: number;
  days: number;
  spanPct?: number;
}): Promise<IntelV2OptionsPayoffPayload> {
  const qs = new URLSearchParams({
    legs: params.legs,
    iv: String(params.iv),
    days: String(params.days),
    span_pct: String(params.spanPct ?? 20),
  });
  return fetchJson<IntelV2OptionsPayoffPayload>(`/api/intel-v2/options/${params.currency}/payoff?${qs.toString()}`);
}

export function fetchIntelV2Liq(force = false): Promise<IntelV2LiqPayload | IntelV2NoSnapshot> {
  return swrFetch(
    "intel-v2:liq",
    () => fetchJson<IntelV2LiqPayload | IntelV2NoSnapshot>("/api/intel-v2/liq"),
    { ttlMs: 60_000, force },
  );
}

export function fetchIntelV2Etf(force = false): Promise<IntelV2EtfPayload | IntelV2NoSnapshot> {
  return swrFetch(
    "intel-v2:etf",
    () => fetchJson<IntelV2EtfPayload | IntelV2NoSnapshot>("/api/intel-v2/etf"),
    { ttlMs: 120_000, force },
  );
}

export function fetchIntelV2Whales(force = false): Promise<IntelV2WhalesPayload | IntelV2NoSnapshot> {
  return swrFetch(
    "intel-v2:whales",
    () => fetchJson<IntelV2WhalesPayload | IntelV2NoSnapshot>("/api/intel-v2/whales"),
    { ttlMs: 120_000, force },
  );
}

export function fetchIntelV2Hyperliquid(force = false): Promise<IntelV2HlCohortsPayload> {
  return swrFetch(
    "intel-v2:hl-cohorts",
    () => fetchJson<IntelV2HlCohortsPayload>("/api/intel-v2/hyperliquid?market=false"),
    { ttlMs: 90_000, force },
  );
}

export function fetchIntelV2Depth(base: string, pct = 2, force = false): Promise<IntelV2DepthPayload> {
  const clean = base.trim().toUpperCase();
  return swrFetch(
    `intel-v2:depth:${clean}:${pct}`,
    () => fetchJson<IntelV2DepthPayload>(`/api/intel-v2/depth/${encodeURIComponent(clean)}?pct=${pct}`),
    { ttlMs: 30_000, force },
  );
}

export function fetchIntelV2Positioning(
  base: string,
  period = "1h",
  interval = "5m",
  force = false,
): Promise<IntelV2PositioningPayload> {
  const clean = base.trim().toUpperCase();
  return swrFetch(
    `intel-v2:pos:${clean}:${period}:${interval}`,
    () =>
      fetchJson<IntelV2PositioningPayload>(
        `/api/intel-v2/positioning/${encodeURIComponent(clean)}?period=${encodeURIComponent(period)}&interval=${encodeURIComponent(interval)}`,
      ),
    { ttlMs: 45_000, force },
  );
}
