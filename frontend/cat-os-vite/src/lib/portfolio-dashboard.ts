/**
 * 總覽 8888 卡片的四大策略真資料投影（2026-12-04）。
 *
 * 只讀 `/api/portfolio/instances`（OKX 模擬盤組合帳本），不另造數字：
 * - 後端沒有的值回傳 null，畫面顯示「未取得」，不補 0、不補綠燈。
 * - 當日基準只在 `day_baseline_known` 為真時使用；否則後端回的是「目前權益」，不能當基準。
 * - 這裡的加總與比例只供畫面顯示（toPlotNumber），不回流為帳務或風控依據。
 */
import type { EventDTO } from '@/contracts';
import type { DemoOrderRow, InstancesResponse, StrategyInstance } from '@/adapters/strategy-instances-adapter';
import { toPlotNumber } from '@/lib/format';

export const PORTFOLIO_ENV_LABEL = 'OKX 模擬盤 · 四大策略';
export const TEXT_NOT_FETCHED = '未取得';

export const STRATEGY_SHORT_NAME: Record<string, string> = {
  core_tsmom_1d: 'BTC 日線動能',
  donchian_ens_9: '九幣唐奇安',
  xsmom_14d_stagger7: '十幣跨截面',
  carry_3_spot_swap: '三幣收租',
};

export const INSTANCE_STATE_LABEL: Record<string, string> = {
  running: '運行中',
  paused: '已暫停',
  stopped: '已停止',
};

function finite(n: number): number | null {
  return Number.isFinite(n) ? n : null;
}

function num(value: string | null | undefined): number | null {
  if (value === null || value === undefined || value === '') return null;
  return finite(toPlotNumber(value));
}

export function coinOf(instId: string): string {
  return instId.replace(/-USDT-SWAP$/, '').replace(/-USDT$/, '').replace(/-USD-SWAP$/, '');
}

/** 金額顯示：固定兩位小數、千分位；拿不到就回 null 讓呼叫端顯示「未取得」。 */
export function fmtUsdt(value: number | null, opts: { sign?: boolean; digits?: number } = {}): string | null {
  if (value === null || !Number.isFinite(value)) return null;
  const digits = opts.digits ?? 2;
  const abs = Math.abs(value).toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
  const sign = value < 0 ? '-' : opts.sign && value > 0 ? '+' : '';
  return `${sign}$${abs}`;
}

export function fmtPct(value: number | null, opts: { sign?: boolean; digits?: number } = {}): string | null {
  if (value === null || !Number.isFinite(value)) return null;
  const digits = opts.digits ?? 2;
  const rounded = Number(value.toFixed(digits));
  const sign = rounded > 0 && opts.sign ? '+' : '';
  return `${sign}${rounded.toFixed(digits)}%`;
}

export interface PortfolioFigures {
  /** 帳戶快照時間（ISO）；null 表示還沒有帳戶快照 */
  accountTs: string | null;
  equity: number | null;
  upl: number | null;
  availUsdt: number | null;
  baselineKnown: boolean;
  baseline: number | null;
  dayPnl: number | null;
  dayPct: number | null;
  taipeiDay: string | null;
  /** 帳戶級災難日損門檻（%），觸發後禁止新開倉並告警 */
  disasterPct: number | null;
  fees: number | null;
  funding: number | null;
  ordersCount: number | null;
  grossNotional: number | null;
  effectiveLeverage: number | null;
  marginUsagePct: number | null;
  mgnRatio: number | null;
  imr: number | null;
  mmr: number | null;
  singleCoinCapPct: number | null;
  contractLeverage: number | null;
  allocUsedPct: number | null;
  runningCount: number;
  pausedCount: number;
  stoppedCount: number;
  openPositionCount: number;
  pendingOrderCount: number | null;
  algoOrderCount: number | null;
}

export function portfolioFigures(data: InstancesResponse): PortfolioFigures {
  const acc = data.account;
  const equity = num(acc?.equity_usdt);
  const baselineKnown = Boolean(data.day_baseline_known) && acc !== null;
  const baseline = baselineKnown ? num(data.day_baseline_usdt) : null;
  const dayPnl = equity !== null && baseline !== null && baseline > 0 ? equity - baseline : null;
  const dayPct = dayPnl !== null && baseline ? (dayPnl / baseline) * 100 : null;

  let gross: number | null = null;
  if (acc) {
    gross = 0;
    for (const p of acc.positions ?? []) {
      const n = num(p.notional_usdt);
      if (n !== null) gross += Math.abs(n);
    }
    for (const s of acc.spot ?? []) {
      if (s.ccy === 'USDT') continue;
      const n = num(s.eq_usd);
      if (n !== null) gross += Math.abs(n);
    }
  }

  return {
    accountTs: acc?.ts ?? null,
    equity,
    upl: num(acc?.upl_usdt),
    availUsdt: num(acc?.avail_usdt),
    baselineKnown,
    baseline,
    dayPnl,
    dayPct,
    taipeiDay: data.taipei_day ?? null,
    disasterPct: num(data.disaster_daily_loss_pct),
    fees: num(data.fees_total_usdt),
    funding: num(data.funding_total_usdt),
    ordersCount: typeof data.orders_total_count === 'number' ? data.orders_total_count : null,
    grossNotional: gross,
    effectiveLeverage: gross !== null && equity !== null && equity > 0 ? gross / equity : null,
    marginUsagePct: num(acc?.margin_usage_pct),
    mgnRatio: num(acc?.mgn_ratio),
    imr: num(acc?.imr_usdt),
    mmr: num(acc?.mmr_usdt),
    singleCoinCapPct: num(data.single_coin_dir_cap_pct),
    contractLeverage: num(data.contract_leverage),
    allocUsedPct: num(data.alloc_used_pct),
    runningCount: data.instances.filter((i) => i.state === 'running').length,
    pausedCount: data.instances.filter((i) => i.state === 'paused').length,
    stoppedCount: data.instances.filter((i) => i.state === 'stopped').length,
    openPositionCount: heldRows(data).length,
    pendingOrderCount: acc ? acc.pending_orders.length : null,
    algoOrderCount: acc ? acc.algo_orders.length : null,
  };
}

/** 有部位的持倉列（永續＋現貨），與持倉卡同一份清單，數量才會一致 */
export function heldRows(data: InstancesResponse) {
  return data.attribution.filter((row) => row.position && toPlotNumber(row.qty) !== 0);
}

export interface CurvePoint {
  time_ms: number;
  equity: string;
}

export function portfolioEquityCurve(data: InstancesResponse): CurvePoint[] {
  const out: CurvePoint[] = [];
  for (const [ts, eq] of data.equity_curve ?? []) {
    const ms = Date.parse(ts);
    if (Number.isFinite(ms) && eq) out.push({ time_ms: ms, equity: eq });
  }
  return out;
}

export interface StrategyLeg {
  instId: string;
  coin: string;
  qty: number;
  notional: number | null;
  side: 'long' | 'short';
}

/** 單一策略在各合約的帳本份額（策略自己的部位，與 OKX 合併部位不同） */
export function strategyLegs(inst: StrategyInstance, marks?: Record<string, string>): StrategyLeg[] {
  const legs: StrategyLeg[] = [];
  for (const [instId, qStr] of Object.entries(inst.last_qty ?? {})) {
    const qty = num(qStr);
    if (qty === null || qty === 0) continue;
    const px = num(marks?.[instId] ?? inst.last_marks?.[instId] ?? null);
    legs.push({
      instId,
      coin: coinOf(instId),
      qty,
      notional: px !== null ? Math.abs(qty * px) : null,
      side: qty > 0 ? 'long' : 'short',
    });
  }
  return legs.sort((a, b) => (b.notional ?? 0) - (a.notional ?? 0));
}

export function strategyNotional(inst: StrategyInstance, marks?: Record<string, string>): number | null {
  const legs = strategyLegs(inst, marks);
  if (legs.some((l) => l.notional === null)) return null;
  return legs.reduce((acc, l) => acc + (l.notional ?? 0), 0);
}

/** 策略分到的資金（權益 × 占比）；帳戶權益未取得或策略已停止時回 null */
export function strategyCapital(inst: StrategyInstance, equity: number | null): number | null {
  if (equity === null || inst.state === 'stopped') return null;
  const alloc = num(inst.alloc_pct);
  return alloc === null ? null : (equity * alloc) / 100;
}

export function strategyPnlCurve(inst: StrategyInstance): number[] {
  return (inst.pnl_curve ?? []).map(([, v]) => toPlotNumber(v)).filter((v) => Number.isFinite(v));
}

/* ------------------------------------------------------------------
 * 待處理事項：只從後端有的事實推導，不做樂觀推測
 * ------------------------------------------------------------------ */

export interface PortfolioActionItem {
  id: string;
  sev: 'p0' | 'p1' | 'p2' | 'p3';
  code: string;
  tone: 'info' | 'warn' | 'up' | 'down' | 'pri' | 'muted';
  alert: boolean;
  timeIso: string | null;
  tag: string;
  title: string;
  symbol?: string;
  brief: string;
  hero?: { value: string; tone?: 'default' | 'warn' | 'up' | 'down' | 'blue' | 'teal' | 'muted' };
  fact: string;
  metrics: Array<{ label: string; value: string; tone?: 'default' | 'warn' | 'up' | 'down' | 'blue' | 'teal' | 'muted' }>;
  route?: string;
  routeLabel?: string;
}

export function portfolioActionItems(data: InstancesResponse, nowMs = Date.now()): PortfolioActionItem[] {
  const list: PortfolioActionItem[] = [];
  const fig = portfolioFigures(data);

  if (data.kill_switch_engaged) {
    list.push({
      id: 'pf-kill',
      sev: 'p0',
      code: 'KILL',
      tone: 'down',
      alert: true,
      timeIso: null,
      tag: '總開關觸發',
      title: 'Kill-Switch 已鎖存',
      symbol: '四大策略 · 停止調倉',
      brief: '共用總開關鎖住，排程不會下新單',
      hero: { value: '已鎖存', tone: 'down' },
      fact: '共用 Kill-Switch 已觸發，四大策略的每日調倉全部暫停，需使用者在風控頁確認原因後解除',
      metrics: [{ label: '解除方式', value: '風控頁人工解除' }],
      route: '/risk',
      routeLabel: '前往風控',
    });
  }

  if (data.disaster_latched) {
    list.push({
      id: 'pf-disaster',
      sev: 'p0',
      code: 'LATCH',
      tone: 'down',
      alert: true,
      timeIso: null,
      tag: '災難日損',
      title: `當日虧損達 ${fmtPct(fig.disasterPct, { digits: 0 }) ?? TEXT_NOT_FETCHED} 門檻`,
      symbol: '帳戶 · 禁止新開倉',
      brief: '已鎖住新開倉，只允許減倉',
      hero: { value: fmtPct(fig.dayPct, { sign: true }) ?? TEXT_NOT_FETCHED, tone: 'down' },
      fact: '災難日損保護已鎖存：禁止新開倉、合法減倉仍允許；換日或權益回升後由使用者解除',
      metrics: [
        { label: '門檻', value: fmtPct(fig.disasterPct, { digits: 0 }) ?? TEXT_NOT_FETCHED },
        { label: '當日', value: fmtPct(fig.dayPct, { sign: true }) ?? TEXT_NOT_FETCHED, tone: 'down' },
      ],
      route: '/demo-bot',
      routeLabel: '前往模擬盤',
    });
  }

  const sched = data.scheduler;
  if (sched && (!sched.enabled || !sched.thread_alive) && data.instances.some((i) => i.state === 'running')) {
    list.push({
      id: 'pf-scheduler',
      sev: 'p1',
      code: 'SCHED',
      tone: 'warn',
      alert: true,
      timeIso: null,
      tag: '排程未運作',
      title: '每日調倉排程沒有在跑',
      symbol: `每天 ${sched.daily_run_time_taipei}（台北）`,
      brief: sched.error ? `排程錯誤：${sched.error}` : '有運行中的策略，但排程執行緒未啟動',
      hero: { value: '未運作', tone: 'warn' },
      fact: '運行中的策略需要後端排程每天調倉；排程停止時部位不會依訊號更新',
      metrics: [
        { label: '排程啟用', value: sched.enabled ? '是' : '否' },
        { label: '執行緒', value: sched.thread_alive ? '存活' : '未啟動', tone: sched.thread_alive ? 'default' : 'warn' },
      ],
      route: '/demo-bot',
      routeLabel: '前往模擬盤',
    });
  }

  for (const inst of data.instances) {
    const run = inst.last_run;
    if (inst.state !== 'stopped' && run && !run.ok) {
      const reason = run.halt_reason || run.error || '調倉未完成';
      list.push({
        id: `pf-run-fail-${inst.strategy_id}`,
        sev: 'p1',
        code: 'RUN',
        tone: 'warn',
        alert: true,
        timeIso: run.ts,
        tag: '調倉失敗',
        title: inst.meta?.name ?? inst.label,
        symbol: inst.strategy_id,
        brief: reason,
        hero: { value: '失敗', tone: 'warn' },
        fact: `上次調倉（${run.trigger}）沒有完成：${reason}`,
        metrics: [
          { label: '觸發', value: run.trigger },
          { label: '原因', value: reason, tone: 'warn' },
        ],
        route: `/strategy/${inst.strategy_id}`,
        routeLabel: '檢視策略',
      });
    }
    if (inst.pending_run) {
      list.push({
        id: `pf-pending-${inst.strategy_id}`,
        sev: 'p2',
        code: 'RETRY',
        tone: 'pri',
        alert: false,
        timeIso: inst.updated_at,
        tag: '待補跑',
        title: inst.meta?.name ?? inst.label,
        symbol: inst.strategy_id,
        brief: '上次調倉未完成，排程會自動重試',
        fact: '策略狀態已改，但部位還沒調到目標；排程會在下一次檢查時補跑',
        metrics: [{ label: '狀態', value: INSTANCE_STATE_LABEL[inst.state] ?? inst.state }],
        route: `/strategy/${inst.strategy_id}`,
        routeLabel: '檢視策略',
      });
    }
    if (inst.state === 'paused') {
      list.push({
        id: `pf-paused-${inst.strategy_id}`,
        sev: 'p3',
        code: 'PAUSE',
        tone: 'muted',
        alert: false,
        timeIso: inst.updated_at,
        tag: '已暫停',
        title: inst.meta?.name ?? inst.label,
        symbol: inst.strategy_id,
        brief: '部位保留、跳過每日調倉，按「繼續」恢復',
        fact: '暫停中：保留目前部位，排程不調倉，直到使用者按「繼續」',
        metrics: [{ label: '資金設定', value: `${inst.alloc_pct}% · ${inst.multiplier}x` }],
        route: `/strategy/${inst.strategy_id}`,
        routeLabel: '檢視策略',
      });
    }
  }

  if (data.spot_permission_missing) {
    list.push({
      id: 'pf-spot-permission',
      sev: 'p2',
      code: 'PERM',
      tone: 'warn',
      alert: false,
      timeIso: null,
      tag: '權限不足',
      title: '金鑰沒有現貨交易權限',
      symbol: 'carry_3_spot_swap',
      brief: '三幣收租需要現貨權限（OKX 50124）',
      fact: '目前的模擬盤金鑰不能下現貨單，三幣收租無法啟用；其他策略不受影響',
      metrics: [{ label: '影響', value: '只影響三幣收租' }],
      route: '/strategy/carry_3_spot_swap',
      routeLabel: '檢視策略',
    });
  }

  if (data.account) {
    const ageMs = nowMs - Date.parse(data.account.ts);
    if (Number.isFinite(ageMs) && ageMs > 30 * 60 * 1000) {
      list.push({
        id: 'pf-account-stale',
        sev: 'p2',
        code: 'STALE',
        tone: 'warn',
        alert: false,
        timeIso: data.account.ts,
        tag: '帳戶快照過期',
        title: `帳戶快照已 ${Math.round(ageMs / 60000)} 分鐘未更新`,
        symbol: 'OKX 模擬盤',
        brief: '權益與持倉可能不是最新，到模擬盤頁按「更新帳戶」',
        fact: '後端每 5 分鐘監看一次帳戶；超過 30 分鐘沒有新快照，表示監看沒在跑或讀不到 OKX',
        metrics: [{ label: '快照時間', value: data.account.ts }],
        route: '/demo-bot',
        routeLabel: '前往模擬盤',
      });
    }
  } else {
    list.push({
      id: 'pf-account-missing',
      sev: 'p2',
      code: 'ACCT',
      tone: 'muted',
      alert: false,
      timeIso: null,
      tag: '尚無帳戶快照',
      title: '還沒讀到 OKX 模擬盤帳戶',
      symbol: 'OKX 模擬盤',
      brief: '權益、持倉與保證金都顯示「未取得」',
      fact: '這個資料根還沒有帳戶快照；啟用策略或到模擬盤頁按「更新帳戶」後才會有數字',
      metrics: [],
      route: '/demo-bot',
      routeLabel: '前往模擬盤',
    });
  }

  const order: Record<PortfolioActionItem['sev'], number> = { p0: 0, p1: 1, p2: 2, p3: 3 };
  return list.sort((a, b) => order[a.sev] - order[b.sev]);
}

/* ------------------------------------------------------------------
 * 事件審計流水：帳本的委託與事件 → 卡片共用的 EventDTO
 * ------------------------------------------------------------------ */

const ORDER_STATE_LABEL: Record<string, string> = {
  REJECTED: '被拒',
  FAILED: '失敗',
  UNKNOWN: '狀態未知',
  SUBMITTING: '送出中',
  CANCELED: '已撤單',
  CANCELLED: '已撤單',
  PARTIALLY_FILLED: '部分成交',
};

function trimQty(text: string): string {
  return text.includes('.') ? text.replace(/0+$/, '').replace(/\.$/, '') : text;
}

function orderTitle(o: DemoOrderRow): string {
  const verb = o.side === 'sell' ? '賣出' : '買入';
  const filled = Number(o.filled_qty) > 0;
  const qty = filled ? o.filled_qty : o.requested_qty;
  const px = filled && Number(o.avg_px) > 0 ? ` @ $${trimQty(o.avg_px)}` : '';
  const state = o.state === 'FILLED' ? '' : ` · ${ORDER_STATE_LABEL[o.state] ?? o.state}`;
  return `${o.inst_id} ${verb} ${trimQty(qty)}${px}${state}`;
}

export function portfolioEvents(data: InstancesResponse): EventDTO[] {
  const raw: Array<{ ms: number; ev: Omit<EventDTO, 'seq'> }> = [];
  for (const o of data.recent_orders ?? []) {
    const ms = Date.parse(o.ts_utc);
    if (!Number.isFinite(ms)) continue;
    const failed = o.state === 'REJECTED' || o.state === 'FAILED';
    const unknown = o.state === 'UNKNOWN' || o.state === 'SUBMITTING';
    raw.push({
      ms,
      ev: {
        run_id: 'portfolio',
        bot_id: o.inst_id,
        kind: 'fill',
        wall_time_ms: ms,
        synthetic_time_ms: null,
        level: failed ? 'ERROR' : unknown ? 'WARN' : 'INFO',
        category: 'ORDER',
        payload: {
          portfolio_order: true,
          inst_id: o.inst_id,
          state: o.state,
          reason: o.reason,
          request: { side: o.side, tag: o.tag ?? null, qty: o.requested_qty, order_type: o.order_type },
          fill: { price: o.avg_px, quantity: o.filled_qty, fee: o.fee_usdt },
          title: orderTitle(o),
        },
      },
    });
  }
  for (const e of data.events ?? []) {
    const ms = Date.parse(e.ts_utc);
    if (!Number.isFinite(ms)) continue;
    const level = e.level === 'error' ? 'ERROR' : e.level === 'warn' || e.level === 'warning' ? 'WARN' : 'INFO';
    raw.push({
      ms,
      ev: {
        run_id: 'portfolio',
        bot_id: 'portfolio',
        kind: 'portfolio_event',
        wall_time_ms: ms,
        synthetic_time_ms: null,
        level,
        category: level === 'INFO' ? 'SYSTEM' : 'RISK',
        payload: { title: e.title, detail: e.detail, id: e.id },
      },
    });
  }
  raw.sort((a, b) => a.ms - b.ms);
  return raw.map((r, i) => ({ ...r.ev, seq: i + 1 }) as EventDTO);
}
