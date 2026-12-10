/**
 * OKX Demo Bot workspace DTOs (catos/demo_bot_view.py + catos/demo_bot_control.py).
 */
import type { DecimalString } from './decimal';

export interface DemoBotRunSummaryDTO {
  run_id: string;
  created_at_ms: number | null;
  state: 'starting' | 'running' | 'stopped' | 'failed' | 'unknown' | string;
  /** Status says running, but nothing was written for over two bars: the process likely died. */
  stale: boolean;
  /** Running and holding a position with no confirmed disaster stop on OKX for over three minutes. */
  unprotected?: boolean;
  unprotected_why?: 'ratio_zero' | 'unconfirmed' | 'no_stop_recorded' | 'stop_removed' | string | null;
  stop_reason: string | null;
  bars: number;
  fills: number;
  position: DecimalString | null;
  last_bar_open_ms?: number | null;
  next_decision_at_ms?: number | null;
  updated_at_ms: number | null;
  finished_at_ms: number | null;
  strategy_id: string | null;
  version: string | null;
  parameters: Record<string, number> | null;
  timeframe_ms: number | null;
  quantity: DecimalString | null;
  inst_id: string | null;
  disaster_stop: DecimalString | null;
  approval_id: string | null;
  starting_equity: DecimalString | null;
  resumes: number;
}

export interface DemoBotFillDTO {
  time_ms: number | null;
  leg: string | null;
  cl_ord_id: string | null;
  state: string | null;
  quantity: DecimalString | null;
  side: 'buy' | 'sell';
  prices: DecimalString[];
  fees: DecimalString[];
}

export interface DemoBotEventDTO {
  time_ms: number | null;
  kind: string;
  [field: string]: unknown;
}

export interface DemoBotRunDetailDTO extends DemoBotRunSummaryDTO {
  last_bar: {
    open_time_ms: number | null;
    close: DecimalString | null;
    mark: DecimalString | null;
    equity: DecimalString | null;
    disposition: string | null;
    reason: string | null;
    target: DecimalString | null;
    risk_reasons: string[];
    time_ms: number | null;
  } | null;
  /** Last confirmed disaster stop on OKX; null when none is placed. */
  protection: { price: DecimalString; side: 'buy' | 'sell' | null; algo_id: string | null; since_ms: number | null } | null;
  fill_rows: DemoBotFillDTO[];
  events: DemoBotEventDTO[];
  stop_hint: string | null;
}

/** What a scheduled task last wrote; `stale` when it never ran here or has been silent for over 15 minutes. */
export interface DemoBotTaskDTO {
  checked_at_ms: number | null;
  stale: boolean;
}

export interface DemoBotWatchDTO {
  /** The Guardian: the outside check that tells the owner when the Bot stops or a position has no stop. */
  guardian: DemoBotTaskDTO & { verdict?: string | null; findings: { problem: string | null; message: string | null }[] };
  /** The autostart gate: continues the Bot after an interruption, never after a risk stop. */
  autostart: DemoBotTaskDTO & { action?: string | null; reason?: string | null; disabled: boolean };
}

export interface DemoBotOverviewDTO {
  contract: 'catos.demo-bot.v1';
  runs: DemoBotRunSummaryDTO[];
  current: DemoBotRunDetailDTO | null;
  watch?: DemoBotWatchDTO;
  observed_at_ms: number;
}

export interface DeploymentProfileDTO {
  schema: 'catos.strategy-deployment';
  schema_version: 1;
  strategy_id: string;
  version: string;
  parameters: Record<string, number>;
  quantity: DecimalString;
  inst_id: string;
  timeframe_ms: number;
  warmup_bars: number;
  initial_balance: DecimalString;
  fee_rate: DecimalString;
  slippage_bps: DecimalString;
}

export interface DeployablePresetDTO {
  id: string;
  label: string;
  profile: DeploymentProfileDTO;
}

export interface DeployableStrategyDTO {
  strategy_id: string;
  version: string;
  name: string;
  description: string;
  what_it_does: string;
  exit_rule: string;
  origin: 'builtin' | 'folder' | string;
  source_sha256: string;
  manifest_sha256: string;
  lookback_param: string;
  warmup_limit: number;
  parameters: { name: string; min: number; max: number }[];
  constraints: [string, '<' | '<=', string][];
  presets: DeployablePresetDTO[];
  active_approvals: { approval_id: string; created_at: string; profile: DeploymentProfileDTO }[];
}

export interface DemoBotActiveRunBriefDTO {
  run_id: string;
  verdict: string;
  problem: string | null;
  state: string;
  position: DecimalString | null;
  bars: number;
  strategy_id: string | null;
  version: string | null;
  timeframe_ms: number | null;
  profile: DeploymentProfileDTO | Record<string, unknown>;
}

export interface DemoBotDeployableDTO {
  contract: 'catos.demo-bot.v1';
  instance_id: string;
  build_id: string;
  restart_required: boolean;
  confirm_word: string;
  revoke_word: string;
  approvals_state: 'available' | 'unavailable';
  authorized_instruments: string[];
  allowed_timeframes_ms: number[];
  risk_defaults: {
    leverage_limit: DecimalString;
    single_coin_share: DecimalString;
    single_coin_leverage: DecimalString;
    soft_loss_pct: DecimalString;
    hard_loss_pct: DecimalString;
    default_disaster_stop_pct: DecimalString;
  };
  autostart_profile_name: string;
  active_run: DemoBotActiveRunBriefDTO | null;
  strategies: DeployableStrategyDTO[];
  folder_errors: { strategy_id: string; error: string }[];
  observed_at_ms: number;
}

export interface DemoBotPreflightCheckDTO {
  id: string;
  label: string;
  status: 'pass' | 'warn' | 'block';
  code: string | null;
  detail: string;
  hint: string | null;
}

export interface DemoBotPreflightDTO {
  contract: 'catos.demo-bot.v1';
  ready: boolean;
  preflight_token: string | null;
  expires_at_ms: number | null;
  confirm_word: string;
  blocking_run_id: string | null;
  checks: DemoBotPreflightCheckDTO[];
  blockers: DemoBotPreflightCheckDTO[];
  account: {
    connected: boolean;
    note: string | null;
    equity_usdt: DecimalString | null;
    mark_price: DecimalString | null;
    contract_value_btc: DecimalString | null;
    estimated_max_notional_usdt: DecimalString | null;
    estimated_leverage_ratio: DecimalString | null;
    position: DecimalString | null;
    pending_orders: number | null;
    pending_algos: number | null;
    other_instruments: string[];
    soft_latched: boolean;
  };
  plan: {
    strategy_id: string;
    strategy_name: string;
    version: string;
    what_it_does: string;
    exit_rule: string;
    inst_id: string;
    timeframe_ms: number;
    timeframe_label: string;
    quantity: DecimalString;
    warmup_bars: number;
    initial_balance: DecimalString;
    parameters: Record<string, number>;
    disaster_stop_pct: DecimalString;
    disaster_stop_ratio: DecimalString;
    next_decision_at_ms: number;
    approval_needed: boolean;
    existing_approval_id: string | null;
    holding_branch_untested?: boolean;
    start_mode: 'new' | 'resume';
    resume_run_id: string | null;
    source_sha256: string;
    manifest_sha256: string;
    cli_approve_cmd: string;
    cli_start_cmd: string;
  };
  observed_at_ms: number;
}

export interface DemoBotStartResponseDTO {
  contract: 'catos.demo-bot.v1';
  status: 'started';
  approval_id: string;
  approval_created: boolean;
  run_id: string | null;
  run_state: string;
  position: DecimalString;
  bars: number;
  fills: number;
  strategy_id: string;
  version: string;
  inst_id: string;
  timeframe_ms: number;
  disaster_stop_pct: DecimalString;
  next_decision_at_ms: number;
  pid: number | null;
  observed_at_ms: number;
}

export interface DemoBotStopResponseDTO {
  contract: 'catos.demo-bot.v1';
  status: 'stopped' | 'stop_requested' | 'already_stopped';
  run_id: string;
  run_state: string;
  stop_reason: string | null;
  position: DecimalString | null;
}

export interface DemoBotRevokeResponseDTO {
  contract: 'catos.demo-bot.v1';
  status: 'revoked';
  approval_id: string;
  record_id: string;
}
