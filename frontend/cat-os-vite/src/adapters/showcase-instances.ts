/**
 * 預覽資料模式（?preview=pick / ?showcase=1）專用的四大策略組合假資料。
 *
 * 只在預覽模式由 useInstances 回傳，畫面上會標「預覽資料」；
 * 預覽模式下所有非 GET 的 /api 請求都會被 showcase-write-guard 擋下，按鈕不會打到真後端。
 * 數字與 preview-pick-fixture 對齊（權益 11,482.50 USDT）。
 */
import type { InstancesResponse, StrategyInstance } from './strategy-instances-adapter';

const NOW = Date.parse('2026-12-03T00:05:00Z');
const DAY = 86_400_000;

function iso(ms: number): string {
  return new Date(ms).toISOString().replace(/\.\d{3}Z$/, 'Z');
}

function curve(final: number, days = 30): Array<[string, string]> {
  const out: Array<[string, string]> = [];
  for (let i = 0; i < days; i++) {
    const t = i / (days - 1);
    const wobble = Math.sin(i * 1.7) * Math.abs(final) * 0.06;
    out.push([iso(NOW - (days - 1 - i) * DAY), (final * t + wobble * (1 - t)).toFixed(2)]);
  }
  return out;
}

function instance(
  strategy_id: string,
  name: string,
  coins: string[],
  state: StrategyInstance['state'],
  alloc_pct: string,
  last_qty: Record<string, string>,
  last_marks: Record<string, string>,
  pnl: number,
): StrategyInstance {
  return {
    strategy_id,
    label: name,
    meta: { name, summary: name, coins, schedule: '每天 08:05（台北）' },
    state,
    stop_mode: 'flatten',
    pending_run: false,
    alloc_pct,
    multiplier: '1',
    started_at: state === 'stopped' ? null : iso(NOW - 29 * DAY),
    stopped_at: null,
    updated_at: iso(NOW),
    last_qty,
    last_marks,
    pnl_usdt: pnl.toFixed(2),
    pnl_curve: state === 'stopped' ? [] : curve(pnl),
    runs: state === 'stopped' ? [] : [{ ts: iso(NOW), trigger: 'daily', ok: true, planned: 1, executed: 1, rejected: 0 }],
    last_run: state === 'stopped' ? null : { ts: iso(NOW), trigger: 'daily', ok: true, planned: 1, executed: 1, rejected: 0 },
    history_card: null,
  };
}

export function buildShowcaseInstances(): InstancesResponse {
  const marks = { 'BTC-USDT-SWAP': '97500.0', 'SOL-USDT-SWAP': '206.7', 'AVAX-USDT-SWAP': '0.38' };
  const instances: StrategyInstance[] = [
    instance('core_tsmom_1d', 'BTC 日線多尺度動能 (TSMOM)', ['BTC'], 'running', '30', { 'BTC-USDT-SWAP': '0.032' }, marks, 528.4),
    instance('donchian_ens_9', '九幣日線唐奇安集成 (Donchian)', ['SOL'], 'running', '30', { 'SOL-USDT-SWAP': '6' }, marks, 386.1),
    instance('xsmom_14d_stagger7', '十幣 14D 七相位跨截面動能', ['AVAX'], 'running', '25', { 'AVAX-USDT-SWAP': '-2150' }, marks, 412.6),
    instance('carry_3_spot_swap', '三幣資金費收租 (BTC/DOGE/LINK)', ['BTC', 'DOGE', 'LINK'], 'stopped', '10', {}, {}, 0),
  ];
  const positions = [
    { inst_id: 'BTC-USDT-SWAP', contracts: '3.2', qty: '0.032', avg_px: '84500.0', mark_px: '97500.0', notional_usdt: '3120.00', upl_usdt: '416.00', upl_ratio: '0.15', imr_usdt: '1040.00', liq_px: '', lever: '3', mgn_mode: 'cross' },
    { inst_id: 'SOL-USDT-SWAP', contracts: '6', qty: '6', avg_px: '182.5', mark_px: '206.7', notional_usdt: '1240.20', upl_usdt: '145.20', upl_ratio: '0.13', imr_usdt: '413.40', liq_px: '', lever: '3', mgn_mode: 'cross' },
    { inst_id: 'AVAX-USDT-SWAP', contracts: '-215', qty: '-2150', avg_px: '0.42', mark_px: '0.38', notional_usdt: '817.00', upl_usdt: '86.00', upl_ratio: '0.10', imr_usdt: '272.33', liq_px: '', lever: '3', mgn_mode: 'cross' },
  ];
  return {
    instances,
    scheduler: { enabled: true, thread_alive: true, daily_run_time_taipei: '08:05', next_run_at: iso(NOW + DAY), last_auto_run_day: '2026-12-03' },
    account: {
      ts: iso(NOW),
      equity_usdt: '11482.50',
      avail_usdt: '9756.77',
      imr_usdt: '1725.73',
      mmr_usdt: '86.29',
      upl_usdt: '647.20',
      mgn_ratio: '133.07',
      margin_usage_pct: '15.03',
      positions,
      spot: [],
      pending_orders: [],
      algo_orders: [],
      marks,
    },
    equity_curve: curve(11482.5 - 10000).map(([t, v]) => [t, (10000 + Number(v)).toFixed(2)]),
    attribution: positions.map((p) => ({
      inst_id: p.inst_id,
      qty: p.qty,
      position: p,
      shares: instances.filter((i) => i.last_qty[p.inst_id]).map((i) => ({ strategy_id: i.strategy_id, qty: i.last_qty[p.inst_id] })),
      other_qty: '0',
    })),
    recent_orders: [
      { cl_ord_id: 'preview001', ts_utc: iso(NOW), inst_id: 'BTC-USDT-SWAP', side: 'buy', order_type: 'market', requested_qty: '0.004', filled_qty: '0.004', avg_px: '97480.0', fee_usdt: '0.194960', state: 'FILLED', reason: 'filled' },
    ],
    events: [
      { id: 1, ts_utc: iso(NOW), level: 'info', title: '預覽資料：每日調倉完成（3 筆送出）', detail: {} },
    ],
    funding_total_usdt: '-4.12',
    spot_permission_missing: false,
    alloc_used_pct: '85',
    kill_switch_engaged: false,
    disaster_latched: false,
    hard_latched: false,
    day_baseline_usdt: '11318.30',
    day_baseline_known: true,
    taipei_day: '2026-12-03',
    day_dd_pct: '-1.4507',
    disaster_daily_loss_pct: '20',
    hard_daily_loss_pct: '30',
    fees_total_usdt: '5.81',
    orders_total_count: 42,
    contract_leverage: '3',
    single_coin_dir_cap_pct: '20',
    live_locked: true,
  };
}
