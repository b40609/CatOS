/**
 * Typed localhost API adapter for CatOS out-of-the-box 4-engine v3 cross-margin portfolio
 * mounted under /api/portfolio/* on 127.0.0.1:8770.
 */

export interface PresetProfile {
  id: "demo_first_1x" | "demo_step_1_5x" | "steady" | "recommended" | "aggressive" | string;
  label: string;
  summary: string;
  td_mode: "cross" | "isolated" | string;
  carry_spot_pct: string;
  reserve_pct: string;
  directional_multiplier: string;
  single_coin_dir_cap_pct: string;
  contract_leverage: string;
  disaster_daily_loss_pct: string;
  hard_daily_loss_pct?: string;
}

export interface CorePortfolioConfig {
  total_capital_usdt: string;
  preset_id: string;
  carry_spot_pct: string;
  reserve_pct: string;
  usdt_pool_pct: string;
  carry_budget_usdt: string;
  directional_budget_usdt: string;
  reserve_budget_usdt: string;
  carry_coins: string[];
  carry_rebalance_drift_pct: string;
  carry_jump_reduce_pct: string;
  acct_lv: number;
  td_mode: "cross" | "isolated" | string;
  contract_leverage: string;
  directional_multiplier: string;
  red_zone_multiplier: string;
  max_directional_multiplier: string;
  single_coin_dir_cap_pct: string;
  pause_new_entries: boolean;
  directional_weights: Record<string, string>;
  strategy_enabled: Record<string, boolean>;
  disaster_daily_loss_pct: string;
  hard_daily_loss_pct?: string;
  min_stress_mgn_ratio: string;
  rebalance_buffer_pct: string;
  min_trade_usdt: string;
}

export interface ReconcileStatus {
  reconciled: boolean;
  checked_at_utc: string;
  max_qty_drift: string;
  fee_drift_usdt: string;
  funding_drift_usdt: string;
  mismatches: Array<{
    inst_id: string;
    virtual_sum_qty: string;
    exchange_qty: string;
    drift: string;
  }>;
}

export interface CorePortfolioOverview {
  mode: string;
  zero_key_ready: boolean;
  run_state: "ready" | "running" | "paused" | "killed";
  step_count: number;
  as_of_utc: string;
  bar_index: number;
  max_bar_index: number;
  can_step_forward: boolean;
  data_source: string;
  data_source_label: string;
  account: {
    acct_lv: number;
    td_mode: string;
    preset_id: string;
    total_equity_usdt: string;
    initial_capital_usdt: string;
    total_pnl_usdt: string;
    total_pnl_pct: string;
    day_baseline_usdt: string;
    day_pnl_usdt: string;
    day_pnl_pct: string;
    soft_daily_loss_pct: string;
    hard_daily_loss_pct: string;
    disaster_daily_loss_pct: string;
    soft_latched: boolean;
    hard_latched: boolean;
    disaster_latched: boolean;
    killed: boolean;
    external_kill_switch_engaged: boolean;
    pause_new_entries: boolean;
    contract_leverage: string;
    directional_multiplier: string;
    single_coin_dir_cap_pct: string;
  };
  pools: {
    carry_spot_pct: string;
    reserve_pct: string;
    usdt_pool_pct: string;
    carry_equity_usdt: string;
    carry_budget_usdt: string;
    carry_free_cash_usdt: string;
    carry_spot_value_usdt: string;
    carry_swap_margin_usdt: string;
    directional_equity_usdt: string;
    directional_budget_usdt: string;
    directional_free_cash_usdt: string;
    directional_swap_margin_usdt: string;
    reserve_cash_usdt: string;
    reserve_budget_usdt: string;
  };
  reconcile: ReconcileStatus;
  strategies: Array<{
    strategy_id: string;
    label: string;
    pool: string;
    enabled: boolean;
    open_legs: number;
    gross_notional_usdt: string;
    unrealized_pnl_usdt: string;
    realized_pnl_usdt: string;
    funding_pnl_usdt: string;
    fees_paid_usdt: string;
    net_pnl_usdt: string;
  }>;
  equity_curve: Array<{
    as_of_date: string;
    total_equity: number;
    carry_equity: number;
    directional_equity: number;
    reserve_cash: number;
    reconciled: boolean;
  }>;
  recent_events: Array<{
    id: number;
    ts_utc: string;
    level: string;
    category: string;
    title: string;
  }>;
}

export interface StrategyHistoryCard {
  strategy_id: string;
  title: string;
  pool: string;
  exec_mode: string;
  period: string;
  backtest_capital: string;
  cost_model: string;
  return_4y: string;
  cagr_4y: string;
  mdd: string;
  sharpe: string;
  oos_note: string;
  risk_note: string;
  source: string;
}

export interface ConfigPreviewResponse {
  approved: boolean;
  applied?: boolean;
  zone: "zero" | "safe" | "red";
  reject_reasons: string[];
  warnings: string[];
  candidate_config: CorePortfolioConfig;
  summary: {
    td_mode: string;
    total_capital_usdt: string;
    carry_equity_usdt: string;
    directional_equity_usdt: string;
    reserve_cash_usdt: string;
    carry_spot_notional_usdt: string;
    carry_swap_notional_usdt: string;
    carry_init_margin_usdt: string;
    carry_free_buffer_usdt: string;
    directional_virtual_gross_usdt: string;
    directional_merged_abs_usdt: string;
    directional_signed_net_usdt: string;
    total_swap_net_abs_usdt: string;
    directional_init_margin_usdt: string;
    directional_worst_fee_usdt: string;
    directional_free_cash_usdt: string;
    directional_free_cash_pct: string;
    directional_gross_cap_usdt: string;
    market_30_worst_loss_usdt: string;
    post_30_mgn_ratio_x: string;
    post_40_mgn_ratio_x: string;
    post_100_squeeze_mgn_ratio_x: string;
    single_50_gap_max_loss_usdt: string;
    worst_squeeze_symbol: string;
    reserve_impact_on_50_gap: string;
    stress_30_pass: boolean;
    stress_40_pass: boolean;
    cash_floor_20_pass: boolean;
    gross_cap_2x_pass: boolean;
  };
  as_of_utc: string;
  current_total_equity_usdt: string;
}

export interface PortfolioStrategiesResponse {
  config: CorePortfolioConfig;
  preview: ConfigPreviewResponse;
  presets: PresetProfile[];
  history_cards: StrategyHistoryCard[];
}

export interface PortfolioTradingResponse {
  as_of_utc: string;
  run_state: "ready" | "running" | "paused" | "killed";
  pause_new_entries: boolean;
  killed: boolean;
  open_orders_count: number;
  reconcile: ReconcileStatus;
  reconcile_rows: Array<{
    inst_id: string;
    is_swap: boolean;
    mark_px: string;
    exchange_qty: string;
    exchange_notional_usdt: string;
    isolated_margin_usdt: string;
    virtual_sum_qty: string;
    drift_qty: string;
    matched: boolean;
    virtual_legs: Array<{
      strategy_id: string;
      label: string;
      qty: string;
      notional_usdt: string;
      avg_entry_px: string;
      unrealized_pnl_usdt: string;
      funding_pnl_usdt: string;
      fees_paid_usdt: string;
    }>;
  }>;
  carry_pairs: Array<{
    coin: string;
    spot_qty: string;
    spot_notional_usdt: string;
    swap_qty: string;
    swap_notional_usdt: string;
    imbalance_usdt: string;
    hedged: boolean;
    short_jump_pct: string;
    reduce_trigger_pct: string;
    funding_30d_pct: string;
  }>;
  strategy_enabled: Record<string, boolean>;
  orders: Array<{
    cl_ord_id: string;
    ts_utc: string;
    inst_id: string;
    side: string;
    order_type: string;
    reduce_only: number;
    requested_qty: string;
    filled_qty: string;
    avg_px: string;
    fee_usdt: string;
    state: string;
    strategy_id: string;
    reason: string;
    tag: string;
  }>;
}

export interface PortfolioBacktestResponse {
  strategy_id: string;
  strategy_label: string;
  data_source: string;
  data_source_label: string;
  period: string;
  params: {
    initial_capital_usdt: string;
    multiplier: string;
    lookback_days: number;
    fee_bps: string;
    top_k: number;
    target_ann_vol_pct: string;
  };
  metrics: {
    final_equity_usdt: string;
    total_return_pct: string;
    cagr_pct: string;
    max_drawdown_pct: string;
    sharpe: string;
    win_day_rate_pct: string;
    trades_count: number;
    total_fees_usdt: string;
    total_funding_usdt: string;
    in_sample_return_pct: string;
    out_of_sample_return_pct: string;
  };
  curve: Array<{
    date: string;
    equity: number;
    drawdown_pct: number;
    segment: "is" | "oos";
  }>;
}

export interface OptimizeCell {
  xi: number;
  yi: number;
  x_val: string;
  y_val: string;
  total_return_pct: string;
  cagr_pct: string;
  max_drawdown_pct: string;
  sharpe: string;
  plateau_sharpe: string;
  in_sample_return_pct: string;
  out_of_sample_return_pct: string;
  trades_count: number;
  is_spike: boolean;
  oos_pass: boolean;
  qualified: boolean;
}

export interface PortfolioOptimizeResponse {
  strategy_id: string;
  strategy_label: string;
  data_source: string;
  data_source_label: string;
  lookback_days: number;
  x_param: string;
  x_values: string[];
  y_param: string;
  y_values: string[];
  qualified_count: number;
  total_cells: number;
  verdict_note: string;
  best_cell: OptimizeCell;
  draft_patch: Record<string, string>;
  cells: OptimizeCell[];
}

export interface FolderStrategyItem {
  folder: string;
  strategy_id: string;
  version: string;
  description: string;
  manifest_sha256: string;
  source_sha256: string;
  static_ok: boolean;
  approved: boolean;
  approval_id: string;
  hash_changed: boolean;
  status_note: string;
}

export interface StrategyVerifyResponse {
  folder: string;
  strategy_id: string;
  version: string;
  manifest_sha256: string;
  source_sha256: string;
  static_ok: boolean;
  restart_consistent: boolean;
  verifiable: boolean;
  lookback_bars?: number;
  bars_compared: number;
  mismatch_count: number;
  sample_signals?: string[];
  issues: string[];
  verified_at_utc?: string;
}

export interface PortfolioDemoHistory {
  orders: Array<{
    cl_ord_id: string;
    ts_utc: string;
    inst_id: string;
    side: string;
    order_type: string;
    filled_qty: string;
    avg_px: string;
    fee_usdt: string;
    state: string;
    reason: string;
    tag: string;
  }>;
  funding_bills: Array<{
    bill_id: string;
    ts_ms: number;
    inst_id: string;
    ccy: string;
    pnl: string;
    bal_chg: string;
    fee: string;
  }>;
  total_funding_reconciled_usdt: string;
  events: Array<{
    id: number;
    ts_utc: string;
    level: string;
    title: string;
  }>;
}

export interface PortfolioDemoStatusResponse {
  connected: boolean;
  detail?: string;
  connection?: {
    credentials_file: string;
    sets_found: number;
    selected_set: number;
    note: string;
    account_config: {
      label: string;
      acctLv: string;
      posMode: string;
      perm: string;
      uid: string;
    };
  };
  preflight?: {
    ready_to_trade: boolean;
    blockers: string[];
    warnings: string[];
    equity_usdt: string;
    usdt_avail: string;
    open_positions_count: number;
    open_positions: Array<{
      inst_id: string;
      base_qty: string;
      mark_px: string;
      notional_usdt: string;
    }>;
    pending_orders_count: number;
    carry_feasibility: Array<{
      pair: string;
      target_usdt: string;
      spot_qty: string;
      swap_contracts: string;
      actual_notional_usdt: string;
      feasible: boolean;
      note: string;
    }>;
    disaster_latched?: boolean;
    taipei_day?: string;
    day_baseline_equity_usdt?: string;
    day_baseline_usdt?: string;
    day_loss_pct?: string;
    signal_source?: string;
    signal_as_of_utc?: string;
    signal_fresh?: boolean;
    signal_fresh_note?: string;
    checked_at_utc: string;
  };
  history: PortfolioDemoHistory;
}

export interface PortfolioExtensionsResponse {
  environments: Array<{
    id: "paper" | "demo" | "live";
    name: string;
    status: "active" | "ready" | "needs_key" | "disabled_cut2" | "hard_locked";
    needs_api_key: boolean;
    private_requests_allowed: boolean;
    summary?: string;
    disabled_reason?: string;
  }>;
  demo_48h_checklist: Array<{
    id: string;
    title: string;
    detail: string;
    status: "paper_verified" | "cut2_ready" | "pending_cut2";
  }>;
  demo_history?: PortfolioDemoHistory;
  folder_strategies: FolderStrategyItem[];
  approval_chain_ok?: boolean;
  agent_mcp: {
    strategies_dir: string;
    stdio_command: string;
    verify_cli_command?: string;
    approval_gate_status: string;
    approval_gate_note: string;
    mcp_config_snippet: string;
  };
}

export interface RebalanceOrderPlan {
  inst_id: string;
  side: string;
  order_type?: string;
  exec_mode?: string;
  delta_notional_usdt?: string;
  quantized_sz?: string;
  qty?: string;
  delta_usdt?: string;
  state?: string;
  note?: string;
}

export interface PortfolioDemoLedger {
  orders: Array<{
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
    reason?: string;
  }>;
  total_funding_reconciled_usdt: string;
  owned_positions?: Record<string, string>;
}

export interface PortfolioDemoRebalanceResult {
  ok?: boolean;
  dry_run: boolean;
  as_of_utc?: string;
  equity_usdt?: string;
  day_baseline_usdt?: string;
  day_pnl_pct?: string;
  disaster_latched?: boolean;
  stress_scale?: string;
  reduce_only_mode?: boolean;
  planned_orders?: RebalanceOrderPlan[];
  submitted_orders?: Array<Record<string, unknown>>;
  executed_orders?: Array<{ cl_ord_id: string; inst_id: string; side: string; order_type: string; filled_qty: string; avg_px: string; fee_usdt: string; state: string; reason?: string }>;
  skipped?: Array<Record<string, unknown>>;
  blockers?: string[];
  warnings?: string[];
}

async function requestPortfolioJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  });
  const text = await res.text();
  const data = text ? JSON.parse(text) : {};
  if (!res.ok) {
    const msg =
      (typeof data?.detail === "string" && data.detail) ||
      (typeof data?.message === "string" && data.message) ||
      (Array.isArray(data?.reject_reasons) && data.reject_reasons.join("；")) ||
      `HTTP ${res.status}`;
    const err = new Error(msg) as Error & { payload?: unknown; status?: number };
    err.payload = data;
    err.status = res.status;
    throw err;
  }
  return data as T;
}

const BASE = "/api/portfolio";

/** catos_lite/okx_demo_execution.py flatten_demo_account 的回傳；ok 為 false 時仍是 HTTP 200。 */
export interface PortfolioFlattenResult {
  account_verified?: boolean;
  ok: boolean;
  halt_reason?: string | null;
  remaining_positions?: Record<string, string>;
  unverified_positions?: Record<string, string>;
  unconfirmed_cancels?: string[];
  skipped_foreign_positions?: Record<string, string>;
  skipped_foreign_orders?: string[];
  hedge_spot_held?: Record<string, string>;
  unresolved_orders?: string[];
}

export function folderVerifyCacheKey(
  folder: string,
  sourceSha256: string | null | undefined,
  manifestSha256: string | null | undefined,
): string {
  const src = (sourceSha256 ?? "").trim().toLowerCase();
  const man = (manifestSha256 ?? "").trim().toLowerCase();
  if (!folder || src.length !== 64 || man.length !== 64) {
    return "";
  }
  return `${folder}:${src}:${man}`;
}

export function pruneFolderVerifyCache<T>(
  cache: Record<string, T>,
  folder: string,
): Record<string, T> {
  const prefix = `${folder}:`;
  const next: Record<string, T> = {};
  for (const [k, v] of Object.entries(cache)) {
    if (!k.startsWith(prefix)) {
      next[k] = v;
    }
  }
  return next;
}

export const corePortfolioApi = {
  overview: (signal?: AbortSignal) =>
    requestPortfolioJson<CorePortfolioOverview>(`${BASE}/overview`, { signal }),
  demoHistory: () => requestPortfolioJson<PortfolioDemoLedger>(`${BASE}/demo/history`),
  strategies: (signal?: AbortSignal) =>
    requestPortfolioJson<PortfolioStrategiesResponse>(`${BASE}/strategies`, { signal }),
  previewConfig: (patch: Record<string, unknown>, signal?: AbortSignal) =>
    requestPortfolioJson<ConfigPreviewResponse>(`${BASE}/config/preview`, {
      method: "POST",
      body: JSON.stringify({ patch }),
      signal,
    }),
  applyConfig: (patch: Record<string, unknown>) =>
    requestPortfolioJson<ConfigPreviewResponse>(`${BASE}/config/apply`, {
      method: "POST",
      body: JSON.stringify({ patch }),
    }),
  paperStep: (advance_days: number) =>
    requestPortfolioJson<{ step: Record<string, unknown>; overview: CorePortfolioOverview }>(
      `${BASE}/paper/step`,
      {
        method: "POST",
        body: JSON.stringify({ advance_days }),
      },
    ),
  paperReset: (total_capital_usdt = "1000", preset_id?: string) =>
    requestPortfolioJson<{ reset: Record<string, unknown>; overview: CorePortfolioOverview }>(
      `${BASE}/paper/reset`,
      {
        method: "POST",
        body: JSON.stringify({ total_capital_usdt, ...(preset_id ? { preset_id } : {}) }),
      },
    ),
  trading: (signal?: AbortSignal) =>
    requestPortfolioJson<PortfolioTradingResponse>(`${BASE}/trading`, { signal }),
  pause: (paused: boolean) =>
    requestPortfolioJson<{ action: Record<string, unknown>; trading: PortfolioTradingResponse }>(
      `${BASE}/actions/pause`,
      {
        method: "POST",
        body: JSON.stringify({ paused }),
      },
    ),
  cancelOrders: () =>
    requestPortfolioJson<{ action: Record<string, unknown>; trading: PortfolioTradingResponse }>(
      `${BASE}/actions/cancel-orders`,
      {
        method: "POST",
        body: JSON.stringify({}),
      },
    ),
  exitStrategy: (strategy_id: string) =>
    requestPortfolioJson<{ action: Record<string, unknown>; trading: PortfolioTradingResponse }>(
      `${BASE}/actions/exit-strategy`,
      {
        method: "POST",
        body: JSON.stringify({ strategy_id }),
      },
    ),
  flattenAll: (confirm_text: string, reason = "operator_ui_flatten") =>
    requestPortfolioJson<{ action: Record<string, unknown>; trading: PortfolioTradingResponse }>(
      `${BASE}/actions/flatten-all`,
      {
        method: "POST",
        body: JSON.stringify({ confirm_text, reason }),
      },
    ),
  runBacktest: (body: {
    strategy_id: string;
    initial_capital_usdt: string;
    multiplier: string;
    lookback_days: number;
    fee_bps: string;
    top_k: number;
    target_ann_vol_pct: string;
  }) =>
    requestPortfolioJson<PortfolioBacktestResponse>(`${BASE}/backtest/run`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  runOptimize: (body: {
    strategy_id: string;
    initial_capital_usdt: string;
    lookback_days: number;
    fee_bps: string;
  }) =>
    requestPortfolioJson<PortfolioOptimizeResponse>(`${BASE}/backtest/optimize`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  verifyFolderStrategy: (folder: string) =>
    requestPortfolioJson<StrategyVerifyResponse>(
      `${BASE}/strategies/folder/${encodeURIComponent(folder)}/verify`,
      {
        method: "POST",
        body: JSON.stringify({}),
      },
    ),
  approveFolderStrategy: (
    folder: string,
    confirm_text: string,
    operator_note: string,
    expected_source_sha256: string,
    expected_manifest_sha256: string,
  ) =>
    requestPortfolioJson<{
      ok: boolean;
      approval: Record<string, unknown>;
      folder_strategies: FolderStrategyItem[];
      folder_strategies_refreshed?: boolean;
      scan_warning?: string;
    }>(`${BASE}/strategies/folder/${encodeURIComponent(folder)}/approve`, {
      method: "POST",
      body: JSON.stringify({
        confirm_text,
        operator_note,
        expected_source_sha256,
        expected_manifest_sha256,
      }),
    }),
  revokeFolderStrategy: (approval_id: string, confirm_text: string, reason = "operator_ui_revoke") =>
    requestPortfolioJson<{
      ok: boolean;
      folder_strategies: FolderStrategyItem[];
      folder_strategies_refreshed?: boolean;
      scan_warning?: string;
    }>(
      `${BASE}/strategies/folder/${encodeURIComponent(approval_id)}/revoke`,
      {
        method: "POST",
        body: JSON.stringify({ confirm_text, reason }),
      },
    ),
  demoStatus: (signal?: AbortSignal) =>
    requestPortfolioJson<PortfolioDemoStatusResponse>(`${BASE}/demo/status`, { signal }),
  demoTestRoundtrip: (inst_id = "DOGE-USDT-SWAP", confirm_text = "") =>
    requestPortfolioJson<{ result: Record<string, unknown>; history: PortfolioDemoHistory }>(
      `${BASE}/demo/test-roundtrip`,
      {
        method: "POST",
        body: JSON.stringify({ inst_id, confirm_text }),
      },
    ),
  demoRebalance: (dry_run: boolean, confirm_text = "") =>
    requestPortfolioJson<{ rebalance: PortfolioDemoRebalanceResult; history: PortfolioDemoHistory }>(
      `${BASE}/demo/rebalance`,
      {
        method: "POST",
        body: JSON.stringify({ dry_run, confirm_text }),
      },
    ),
  demoFlatten: (confirm_text: string, reason = "operator_demo_flatten") =>
    requestPortfolioJson<{ flatten: PortfolioFlattenResult; history: PortfolioDemoHistory }>(
      `${BASE}/demo/flatten`,
      {
        method: "POST",
        body: JSON.stringify({ confirm_text, reason }),
      },
    ),
  demoRearm: (confirm_text: string, reason = "operator_demo_rearm") =>
    requestPortfolioJson<{
      ok: boolean;
      day_baseline_usdt?: string;
      new_day_baseline_usdt: string;
      current_dd_pct?: string;
      disaster_latched: boolean;
      history: PortfolioDemoHistory;
    }>(`${BASE}/demo/rearm`, {
      method: "POST",
      body: JSON.stringify({ confirm_text, reason }),
    }),
  extensions: (signal?: AbortSignal) =>
    requestPortfolioJson<PortfolioExtensionsResponse>(`${BASE}/extensions`, { signal }),
};
