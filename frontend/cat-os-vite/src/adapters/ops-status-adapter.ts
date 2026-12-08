/**
 * Read-only adapters for CatOS backend operations status, portfolio health,
 * and intel-v2 scanner / anomaly cards.
 *
 * Every fetch gracefully distinguishes:
 * - `ok`: endpoint returned valid JSON
 * - `not_mounted`: HTTP 404 (e.g. `:8770` has not been restarted yet to load new routes)
 * - `error`: network error or non-2xx error
 */

export interface OpsAlertRow {
  time: string | null;
  key: string | null;
  message: string;
  cleared: string | null;
  notified: boolean | null;
  external: boolean | null;
  external_detail: string | null;
}

export interface OpsStatusResponse {
  contract: string;
  observed_at: string;
  soak_guard: {
    last_check: {
      available: boolean;
      checked_at_utc: string | null;
      age_s: number | null;
      stale: boolean;
      status: string;
      server_healthy: boolean | null;
      taipei_day: string | null;
      soak_day: number | null;
      clean_streak_days: number | null;
      window_state: string | null;
      equity_usdt: string | null;
      invariants_passed: number | null;
      invariants_total: number | null;
      problems: string[];
    };
    attestations: {
      exists: boolean;
      empty: boolean;
      rows: number;
      unparseable_lines: number;
      chain_ok: boolean;
      latest_day: string | null;
      latest_soak_day: number | null;
      latest_all_passed: boolean | null;
      errors: string[];
    };
    dev_pause: {
      active: boolean;
      expired: boolean;
      until_utc: string | null;
      reason: string;
    };
    recent_alerts: OpsAlertRow[];
  };
  owner_alert: {
    windows_toast_available: boolean;
    configured: boolean;
    omnikeep_ready: boolean;
    status: "ready" | "not_configured" | "config_unreadable" | "omnikeep_not_found" | "omnikeep_python_not_found" | string;
    config_file_name: string;
  };
  demo_bot_watch: {
    guardian: {
      available: boolean;
      checked_at_ms: number | null;
      stale: boolean;
      verdict: string | null;
      findings: Array<{ problem: string; message: string }>;
    };
    autostart: {
      available: boolean;
      checked_at_ms: number | null;
      stale: boolean;
      action: string | null;
      reason: string | null;
      disabled: boolean;
    };
    recent_alerts: OpsAlertRow[];
  };
  intel_scanner: {
    available: boolean;
    last_scan_ts_ms: number | null;
    age_s: number | null;
    stale: boolean;
    universe_n: number | null;
    deep_n: number | null;
    latency_ms: number | null;
    error_count: number;
    open_cards_count: number;
  };
}

export interface PortfolioHealthResponse {
  status: string;
  edition: string;
  version: string;
  mode: string;
  zero_key_ready: boolean;
  demo_broker_ready: boolean;
  pro_modules_loaded: boolean;
  live_locked: boolean;
  data_source: string;
  data_source_label: string;
  days_available: number;
  ui_ready: boolean;
}

export interface IntelV2StatusResponse {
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

export interface IntelV2CardItem {
  id?: string;
  card_id?: number | string;
  symbol?: string;
  base?: string;
  direction?: number | string;
  side?: string;
  state?: string;
  timeframe?: string;
  stage?: string;
  score?: number;
  open_price?: number;
  entry_price?: number;
  last_price?: number;
  pnl_pct?: number;
  move_pct?: number;
  mfe_pct?: number;
  mae_pct?: number;
  reason?: string;
  summary?: string;
  opened_ms?: number;
  last_ms?: number;
  opened_at_ms?: number;
  updated_at_ms?: number;
  ts_ms?: number;
  signals?: {
    grade?: string;
    patterns?: string[];
    probe?: {
      open?: boolean;
      direction?: number;
      hits?: number;
      z?: {
        price?: number;
        volume_x?: number;
        flow?: number;
        oi?: number;
      };
    };
  };
  tags?: string[];
  [key: string]: unknown;
}

export interface IntelV2CardsResponse {
  state: string;
  items: IntelV2CardItem[];
}

export type OptionalApiResult<T> =
  | { status: "ok"; data: T }
  | { status: "not_mounted" }
  | { status: "error"; message: string };

async function getOptionalJson<T>(url: string, signal?: AbortSignal): Promise<OptionalApiResult<T>> {
  try {
    const res = await fetch(url, {
      headers: { Accept: "application/json" },
      signal,
    });
    if (res.status === 404) {
      return { status: "not_mounted" };
    }
    if (!res.ok) {
      let detail = `HTTP ${res.status}`;
      try {
        const body = await res.json();
        if (body && typeof body.detail === "string") detail = body.detail;
      } catch {}
      return { status: "error", message: detail };
    }
    const data = (await res.json()) as T;
    return { status: "ok", data };
  } catch (err) {
    if (err instanceof Error && err.name === "AbortError") {
      return { status: "error", message: "aborted" };
    }
    return {
      status: "error",
      message: err instanceof Error ? err.message : "無法連線後端服務",
    };
  }
}

export function fetchOpsStatus(signal?: AbortSignal): Promise<OptionalApiResult<OpsStatusResponse>> {
  return getOptionalJson<OpsStatusResponse>("/api/workspace/ops-status", signal);
}

export function fetchPortfolioHealth(signal?: AbortSignal): Promise<OptionalApiResult<PortfolioHealthResponse>> {
  return getOptionalJson<PortfolioHealthResponse>("/api/portfolio/health", signal);
}

export function fetchIntelV2Status(signal?: AbortSignal): Promise<OptionalApiResult<IntelV2StatusResponse>> {
  return getOptionalJson<IntelV2StatusResponse>("/api/intel-v2/status", signal);
}

export function fetchIntelV2Cards(
  state: "open" | "closed" = "open",
  limit = 40,
  signal?: AbortSignal,
): Promise<OptionalApiResult<IntelV2CardsResponse>> {
  const q = new URLSearchParams({ state, limit: String(limit) });
  return getOptionalJson<IntelV2CardsResponse>(`/api/intel-v2/cards?${q.toString()}`, signal);
}
