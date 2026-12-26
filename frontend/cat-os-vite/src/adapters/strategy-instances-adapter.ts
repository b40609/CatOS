/**
 * Independent strategy instances on the OKX Demo portfolio (/api/portfolio/instances*, 2026-12-03).
 * Each strategy starts once and keeps running on its own daily schedule until stopped.
 */

export type InstanceState = "running" | "paused" | "stopped";
export type StopMode = "flatten" | "keep";

export interface InstanceRun {
  ts: string;
  trigger: string;
  ok: boolean;
  error?: string;
  halt_reason?: string | null;
  planned?: number;
  executed?: number;
  rejected?: number;
  stress_scaled_factor?: string | null;
  stress_reduce_only?: boolean;
}

export interface HistoryCard {
  strategy_id: string;
  title: string;
  period?: string;
  return_4y?: string;
  cagr_4y?: string;
  mdd?: string;
  sharpe?: string;
  oos_note?: string;
  [k: string]: unknown;
}

export interface StrategyInstance {
  strategy_id: string;
  label: string;
  meta: { name?: string; summary?: string; coins?: string[]; schedule?: string; kind?: string };
  state: InstanceState;
  stop_mode: StopMode;
  pending_run?: boolean;
  alloc_pct: string;
  multiplier: string;
  started_at: string | null;
  stopped_at: string | null;
  updated_at: string | null;
  last_qty: Record<string, string>;
  last_marks: Record<string, string>;
  pnl_usdt: string;
  pnl_curve: Array<[string, string]>;
  runs: InstanceRun[];
  last_run: InstanceRun | null;
  sessions?: Array<{ started_at: string | null; stopped_at: string; pnl_usdt: string; mode: StopMode }>;
  migrated_from_combined?: boolean;
  history_card?: HistoryCard | null;
}

export interface SchedulerStatus {
  enabled: boolean;
  thread_alive: boolean;
  mode?: "embedded" | "external";
  daemon_alive?: boolean;
  daily_run_time_taipei: string;
  next_run_at: string | null;
  last_auto_run_day?: string | null;
  last_result?: { ts: string; trigger: string; ok: boolean; planned?: number; executed?: number; error?: string; halt_reason?: string | null } | null;
  error?: string | null;
  attempts_today?: number;
  max_attempts?: number;
  last_monitor_at?: string | null;
  monitor_error?: string | null;
}

export interface AccountPosition {
  inst_id: string;
  contracts: string;
  qty: string;
  avg_px: string;
  mark_px: string;
  notional_usdt: string;
  upl_usdt: string;
  upl_ratio: string;
  imr_usdt: string;
  liq_px: string;
  lever: string;
  mgn_mode: string;
}

export interface AccountView {
  ts: string;
  equity_usdt: string;
  avail_usdt: string;
  imr_usdt: string;
  mmr_usdt: string;
  upl_usdt: string;
  mgn_ratio: string;
  margin_usage_pct: string;
  positions: AccountPosition[];
  spot: Array<{ ccy: string; qty: string; eq_usd: string }>;
  pending_orders: Array<{ inst_id: string; side: string; ord_type: string; sz: string; px: string; filled: string; cl_ord_id: string; c_time: string }>;
  algo_orders: Array<{ inst_id: string; ord_type: string; side: string; trigger_px: string; sz: string; close_fraction: string; algo_cl_ord_id: string }>;
  marks: Record<string, string>;
}

export interface Attribution {
  inst_id: string;
  qty: string;
  position: AccountPosition | null;
  shares: Array<{ strategy_id: string; qty: string }>;
  other_qty: string;
}

export interface DemoOrderRow {
  cl_ord_id: string;
  ts_utc: string;
  inst_id: string;
  side: string;
  order_type: string;
  requested_qty: string;
  filled_qty: string;
  avg_px: string;
  fee_usdt: string;
  state: string;
  reason: string;
  tag?: string;
}

export interface DemoEventRow {
  id: number;
  ts_utc: string;
  level: string;
  title: string;
  detail: Record<string, unknown>;
}

export interface InstancesResponse {
  instances: StrategyInstance[];
  scheduler: SchedulerStatus;
  account: AccountView | null;
  equity_curve: Array<[string, string]>;
  attribution: Attribution[];
  recent_orders: DemoOrderRow[];
  events: DemoEventRow[];
  funding_total_usdt: string;
  spot_permission_missing: boolean;
  alloc_used_pct: string;
  kill_switch_engaged: boolean;
  disaster_latched: boolean;
  hard_latched?: boolean;
  day_baseline_usdt: string;
  /** 2026-12-04：今天的基準是否真的已寫入；false 時 day_baseline_usdt 只是目前權益，不能當基準 */
  day_baseline_known?: boolean;
  taipei_day?: string | null;
  day_dd_pct?: string | null;
  disaster_daily_loss_pct?: string;
  hard_daily_loss_pct?: string;
  fees_total_usdt?: string;
  orders_total_count?: number;
  contract_leverage: string;
  single_coin_dir_cap_pct: string;
  live_locked: boolean;
}

export interface InstancePreview {
  strategy_id: string;
  alloc_pct: string;
  multiplier: string;
  equity_usdt: string;
  equity_source: string;
  capital_usdt: string;
  legs: Array<{ inst_id: string; notional_usdt: string; side: "long" | "short" }>;
  gross_usdt: string | null;
  est_margin_usdt: string | null;
  signal_as_of_utc: string | null;
  data_source?: string | null;
  data_source_label?: string | null;
  can_enable?: boolean;
  errors: string[];
  spot_permission_missing: boolean;
  alloc_used_by_others_pct: string;
  history_card?: HistoryCard | null;
}

export interface InstanceActionResult {
  ok: boolean;
  error?: string;
  queued_for_daemon?: boolean;
  daemon_alive?: boolean;
  note?: string;
  warning?: string;
  instance?: StrategyInstance;
  rebalance?: { ok: boolean; planned_orders?: unknown[]; executed_orders?: Array<{ state: string; inst_id: string; reason?: string }>; halt_reason?: string | null };
}

export function instanceActionFeedback(
  res: InstanceActionResult,
  okText: string,
  failText: string,
): { kind: "success" | "warning" | "error"; text: string } {
  if (res.ok && res.queued_for_daemon) {
    if (res.daemon_alive === false) {
      return {
        kind: "warning",
        text: res.warning?.trim() || "已排入佇列，但背景排程目前沒有心跳；排程啟動後會自動執行",
      };
    }
    return {
      kind: "success",
      text: "已排入佇列；背景排程數秒內執行，結果請看執行紀錄",
    };
  }
  if (res.ok) return { kind: "success", text: okText };
  return { kind: "error", text: failText };
}

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, { ...init, headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) } });
  const text = await res.text();
  const data = text ? JSON.parse(text) : {};
  if (!res.ok) {
    const msg = (typeof data?.detail === "string" && data.detail) || `HTTP ${res.status}`;
    throw new Error(msg);
  }
  return data as T;
}

const BASE = "/api/portfolio";

let lastInstancesEtag: string | null = null;
let lastInstancesPayload: InstancesResponse | null = null;

export function resetInstancesEtag(): void {
  lastInstancesEtag = null;
  lastInstancesPayload = null;
}

async function fetchInstancesWithEtag(signal?: AbortSignal): Promise<InstancesResponse> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (lastInstancesEtag && lastInstancesPayload) {
    headers["If-None-Match"] = lastInstancesEtag;
  }
  let res = await fetch(`${BASE}/instances`, { signal, headers });
  if (res.status === 304) {
    if (lastInstancesPayload) {
      return lastInstancesPayload;
    }
    lastInstancesEtag = null;
    res = await fetch(`${BASE}/instances`, { signal, headers: { Accept: "application/json" } });
  }
  const text = await res.text();
  const data = text ? JSON.parse(text) : {};
  if (!res.ok) {
    const msg = (typeof data?.detail === "string" && data.detail) || `HTTP ${res.status}`;
    throw new Error(msg);
  }
  const etag = res.headers.get("etag");
  if (etag) {
    lastInstancesEtag = etag;
    lastInstancesPayload = data as InstancesResponse;
  }
  return data as InstancesResponse;
}

export const instancesApi = {
  list: (signal?: AbortSignal) => fetchInstancesWithEtag(signal),
  detail: (sid: string, signal?: AbortSignal) =>
    req<{ instance: StrategyInstance; scheduler: SchedulerStatus; attribution: Attribution[] }>(`${BASE}/instances/${sid}`, { signal }),
  preview: (sid: string, alloc_pct: string, multiplier: string) =>
    req<InstancePreview>(`${BASE}/instances/${sid}/preview`, { method: "POST", body: JSON.stringify({ alloc_pct, multiplier }) }),
  start: (sid: string, alloc_pct: string, multiplier: string) =>
    req<InstanceActionResult>(`${BASE}/instances/${sid}/start`, { method: "POST", body: JSON.stringify({ alloc_pct, multiplier }) }),
  pause: (sid: string) => req<InstanceActionResult>(`${BASE}/instances/${sid}/pause`, { method: "POST" }),
  resume: (sid: string) => req<InstanceActionResult>(`${BASE}/instances/${sid}/resume`, { method: "POST" }),
  stop: (sid: string, mode: StopMode) =>
    req<InstanceActionResult>(`${BASE}/instances/${sid}/stop`, { method: "POST", body: JSON.stringify({ mode }) }),
  params: (sid: string, alloc_pct: string, multiplier: string) =>
    req<InstanceActionResult>(`${BASE}/instances/${sid}/params`, { method: "POST", body: JSON.stringify({ alloc_pct, multiplier }) }),
  refreshAccount: () => req<{ account: AccountView }>(`${BASE}/account/refresh`, { method: "POST" }),
};

export const STRATEGY_SHORT: Record<string, string> = {
  core_tsmom_1d: "BTC 日線動能",
  donchian_ens_9: "九幣唐奇安",
  xsmom_14d_stagger7: "十幣跨截面動能",
  carry_3_spot_swap: "三幣收租",
};

export const STRATEGY_COLOR: Record<string, string> = {
  core_tsmom_1d: "#C8A96E",
  donchian_ens_9: "#6EA8E5",
  xsmom_14d_stagger7: "#DF9452",
  carry_3_spot_swap: "#35B37E",
  other: "#71717a",
};

export const STATE_LABEL: Record<InstanceState, string> = {
  running: "運行中",
  paused: "已暫停",
  stopped: "已停止",
};

export function isoMs(iso: string | null | undefined): number | null {
  if (!iso) return null;
  const t = Date.parse(iso);
  return Number.isFinite(t) ? t : null;
}

/** "運行中 / 已暫停 / 已停止 / 異常 / 部位留著" for a badge. */
export function instanceStatus(i: StrategyInstance): { label: string; tone: "ok" | "warn" | "bad" | "muted" } {
  if (i.state === "running" && i.last_run && !i.last_run.ok) return { label: "異常", tone: "bad" };
  if (i.pending_run && i.last_run && !i.last_run.ok) return { label: "異常", tone: "bad" };
  if (i.state === "running") return { label: "運行中", tone: "ok" };
  if (i.state === "paused") return { label: "已暫停", tone: "warn" };
  if (i.stop_mode === "keep" && Object.keys(i.last_qty ?? {}).length > 0) return { label: "已停止 · 部位留著", tone: "warn" };
  return { label: "已停止", tone: "muted" };
}
