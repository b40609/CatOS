/**
 * 總覽 8888 卡片的四大策略真資料投影（2026-12-04）。
 *
 * 只讀 `/api/portfolio/instances`（OKX 模擬盤組合帳本），不另造數字：
 * - 後端沒有的值回傳 null，畫面顯示「未取得」，不補 0、不補綠燈。
 * - 當日基準只在 `day_baseline_known` 為真時使用；否則後端回的是「目前權益」，不能當基準。
 * - 這裡的加總與比例只供畫面顯示（toPlotNumber），不回流為帳務或風控依據。
 */
import type { EventDTO } from '@/contracts';
import type { AccountPosition, DemoOrderRow, InstancesResponse, StrategyInstance } from '@/adapters/strategy-instances-adapter';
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

/** 金額顯示：固定兩位小數、千分位；拿不到就回 null 讓呼叫端顯示「未取得」，且正規化 -0 避免印出 -$0.00。 */
export function fmtUsdt(value: number | null, opts: { sign?: boolean; digits?: number } = {}): string | null {
  if (value === null || !Number.isFinite(value)) return null;
  const digits = opts.digits ?? 2;
  const rounded = Number(value.toFixed(digits));
  const normalized = rounded === 0 ? 0 : rounded;
  const abs = Math.abs(normalized).toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
  const sign = normalized < 0 ? '-' : opts.sign && normalized > 0 ? '+' : '';
  return `${sign}$${abs}`;
}

export function fmtPct(value: number | null, opts: { sign?: boolean; digits?: number } = {}): string | null {
  if (value === null || !Number.isFinite(value)) return null;
  const digits = opts.digits ?? 2;
  const rounded = Number(value.toFixed(digits));
  const normalized = rounded === 0 ? 0 : rounded;
  const sign = normalized > 0 && opts.sign ? '+' : '';
  return `${sign}${normalized.toFixed(digits)}%`;
}

/** 停損門檻統一格式：保留有效小數位並去尾零（如 10 -> 10%、10.25 -> 10.25%、15.45 -> 15.45%），全站跨卡片同口徑。 */
export function fmtLimitPct(value: number | null): string | null {
  if (value === null || !Number.isFinite(value)) return null;
  const fixed = Math.abs(value).toFixed(4).replace(/\.?0+$/, '');
  const normalized = fixed === '' || fixed === '-0' ? '0' : fixed;
  const sign = value < 0 && normalized !== '0' ? '-' : '';
  return `${sign}${normalized}%`;
}

/** 依價格位階智慧格式化（避免 16 位浮點炸版，低價幣仍保留足夠精度） */
export function fmtPrice(value: string | number | null | undefined): string | null {
  const n = typeof value === 'number' ? finite(value) : num(value);
  if (n === null) return null;
  const abs = Math.abs(n);
  if (abs === 0) return '$0';
  const digits = abs >= 10 ? 2 : abs >= 1 ? 3 : abs >= 0.01 ? 4 : 6;
  const formatted = abs.toLocaleString('en-US', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
  return `${n < 0 ? '-' : ''}$${formatted}`;
}

/** 數量智慧格式化：整數加千分位，小數去尾零並限制最多 4 位小數 */
export function fmtQty(value: string | number | null | undefined): string | null {
  const n = typeof value === 'number' ? finite(value) : num(value);
  if (n === null) return null;
  const abs = Math.abs(n);
  const sign = n < 0 ? '-' : '';
  if (Math.abs(abs - Math.round(abs)) < 1e-8) {
    return `${sign}${Math.round(abs).toLocaleString('en-US')}`;
  }
  const maxDigits = abs >= 100 ? 2 : 4;
  const formatted = abs.toLocaleString('en-US', {
    minimumFractionDigits: 0,
    maximumFractionDigits: maxDigits,
  });
  return `${sign}${formatted}`;
}

/** 手續費格式化：極小非零手續費保留 4 位，其餘固定 2 位 */
export function fmtFee(value: string | number | null | undefined): string | null {
  const n = typeof value === 'number' ? finite(value) : num(value);
  if (n === null) return null;
  const abs = Math.abs(n);
  if (abs === 0) return '$0.00';
  const digits = abs < 0.01 ? 4 : 2;
  return `${n < 0 ? '-' : ''}$${abs.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;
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
  /** 帳戶級日損軟線（停新增，%）；觸發後禁止新增曝險，減倉與平倉照常 */
  disasterPct: number | null;
  /** 帳戶級日損硬線（全平，%）；觸發後只減倉全平並觸發 Kill-Switch */
  hardPct: number | null;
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

type PositionWithOptionalType = AccountPosition & {
  inst_type?: string | null;
  instType?: string | null;
};

/** 判斷持倉是否屬於永續合約（SWAP）；有效槓桿僅納入永續合約，排除現貨持倉 */
export function isSwapPosition(pos: PositionWithOptionalType): boolean {
  const rawType = pos.inst_type ?? pos.instType;
  if (typeof rawType === 'string' && rawType.trim() !== '') {
    return rawType.trim().toUpperCase() === 'SWAP';
  }
  return typeof pos.inst_id === 'string' && pos.inst_id.trim().toUpperCase().endsWith('-SWAP');
}

/** 解析十進位字串（含科學記號）為整數值與小數位數，用於精確加總避免浮點誤差與 -0.00 */
function parseDecimalToScaledBigInt(raw: string): { scaled: bigint; scale: number } | null {
  const s = raw.trim();
  if (!s) return null;
  const match = /^([+-]?)(\d+)(?:\.(\d+))?(?:[eE]([+-]?\d+))?$/.exec(s);
  if (!match) return null;
  const sign = match[1] === '-' ? -1n : 1n;
  const intPart = match[2];
  const fracPart = match[3] ?? '';
  const exp = match[4] ? Number.parseInt(match[4], 10) : 0;
  if (!Number.isFinite(exp) || Math.abs(exp) > 100) return null;
  const digits = `${intPart}${fracPart}`.replace(/^0+(?=\d)/, '');
  let value = BigInt(digits || '0') * sign;
  let scale = fracPart.length - exp;
  if (scale < 0) {
    value *= 10n ** BigInt(-scale);
    scale = 0;
  }
  return { scaled: value, scale };
}

function sumDecimalStrings(values: Array<string | null | undefined>): {
  sum: number;
  hasValue: boolean;
  hasNonZero: boolean;
} {
  const parsed: Array<{ scaled: bigint; scale: number }> = [];
  let maxScale = 0;
  let fallbackSum = 0;
  let hasFallback = false;
  let hasNonZero = false;

  for (const raw of values) {
    if (raw === null || raw === undefined || raw.trim() === '') continue;
    const dec = parseDecimalToScaledBigInt(raw);
    if (dec) {
      parsed.push(dec);
      if (dec.scale > maxScale) maxScale = dec.scale;
      if (dec.scaled !== 0n) hasNonZero = true;
    } else {
      const f = num(raw);
      if (f !== null) {
        fallbackSum += f;
        hasFallback = true;
        if (Math.abs(f) >= 1e-12) hasNonZero = true;
      }
    }
  }

  if (parsed.length === 0 && !hasFallback) {
    return { sum: 0, hasValue: false, hasNonZero: false };
  }

  let totalScaled = 0n;
  for (const item of parsed) {
    const mult = 10n ** BigInt(maxScale - item.scale);
    totalScaled += item.scaled * mult;
  }

  let exactNum = 0;
  if (totalScaled !== 0n) {
    const neg = totalScaled < 0n;
    const absStr = (neg ? -totalScaled : totalScaled).toString();
    let decStr: string;
    if (maxScale === 0) {
      decStr = absStr;
    } else if (absStr.length <= maxScale) {
      decStr = `0.${'0'.repeat(maxScale - absStr.length)}${absStr}`;
    } else {
      const cut = absStr.length - maxScale;
      decStr = `${absStr.slice(0, cut)}.${absStr.slice(cut)}`;
    }
    exactNum = Number(neg ? `-${decStr}` : decStr);
  }

  const combined = hasFallback ? exactNum + fallbackSum : exactNum;
  const normalized = !Number.isFinite(combined) || Math.abs(combined) < 1e-12 ? 0 : combined;
  return { sum: normalized, hasValue: true, hasNonZero };
}

export function portfolioFigures(data: InstancesResponse): PortfolioFigures {
  const acc = data.account;
  const equity = num(acc?.equity_usdt);
  const baselineKnown = Boolean(data.day_baseline_known) && acc !== null;
  const baseline = baselineKnown ? num(data.day_baseline_usdt) : null;
  const dayPnl = equity !== null && baseline !== null && baseline > 0 ? equity - baseline : null;
  const dayPct = dayPnl !== null && baseline ? (dayPnl / baseline) * 100 : null;

  let gross: number | null = null;
  let swapNotional: number | null = null;
  let upl: number | null = null;
  if (acc) {
    gross = 0;
    swapNotional = 0;
    for (const p of acc.positions ?? []) {
      const n = num(p.notional_usdt);
      if (n !== null) {
        const absN = Math.abs(n);
        gross += absN;
        if (isSwapPosition(p)) {
          swapNotional += absN;
        }
      }
    }
    for (const s of acc.spot ?? []) {
      if (s.ccy === 'USDT') continue;
      const n = num(s.eq_usd);
      if (n !== null) gross += Math.abs(n);
    }

    const accountUpl = num(acc.upl_usdt);
    const posUpl = sumDecimalStrings((acc.positions ?? []).map((p) => p.upl_usdt));
    if (
      (accountUpl === null || Math.abs(accountUpl) < 1e-12) &&
      posUpl.hasValue &&
      (posUpl.hasNonZero || accountUpl === null)
    ) {
      upl = posUpl.sum;
    } else if (accountUpl !== null) {
      upl = Math.abs(accountUpl) < 1e-12 ? 0 : accountUpl;
    }
  }

  return {
    accountTs: acc?.ts ?? null,
    equity,
    upl,
    availUsdt: num(acc?.avail_usdt),
    baselineKnown,
    baseline,
    dayPnl,
    dayPct,
    taipeiDay: data.taipei_day ?? null,
    disasterPct: num(data.disaster_daily_loss_pct),
    hardPct: num(data.hard_daily_loss_pct),
    fees: num(data.fees_total_usdt),
    funding: num(data.funding_total_usdt),
    ordersCount: typeof data.orders_total_count === 'number' ? data.orders_total_count : null,
    grossNotional: gross,
    effectiveLeverage: swapNotional !== null && equity !== null && equity > 0 ? swapNotional / equity : null,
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

  if (data.hard_latched) {
    const openCnt = Math.max(
      fig.openPositionCount,
      (data.account?.positions?.length ?? 0) + (data.account?.spot?.length ?? 0),
    );
    const hasOpen = openCnt > 0;
    const hardLabel = fmtLimitPct(fig.hardPct) ?? TEXT_NOT_FETCHED;
    const softLabel = fmtLimitPct(fig.disasterPct) ?? TEXT_NOT_FETCHED;
    list.push({
      id: 'pf-hard-loss',
      sev: 'p0',
      code: 'HARD',
      tone: 'down',
      alert: true,
      timeIso: null,
      tag: '硬日損全平',
      title: `當日虧損達全平線 ${hardLabel}`,
      symbol: hasOpen ? '帳戶 · 尚有剩餘持倉待清空' : '帳戶 · 硬日損鎖定',
      brief: hasOpen
        ? `硬日損全平線已觸發並鎖定，尚有 ${openCnt} 筆剩餘持倉待只減倉清空`
        : '硬日損全平線已觸發並鎖定禁止開倉，須先解除總開關再人工解鎖',
      hero: { value: fmtPct(fig.dayPct, { sign: true }) ?? TEXT_NOT_FETCHED, tone: 'down' },
      fact: hasOpen
        ? '硬日損全平保護已鎖存：禁止新開倉且尚有剩餘持倉待只減倉清空，跨日或重啟不自動解除'
        : '硬日損全平保護已鎖存：禁止新開倉（以實際部位快照為準，硬鎖本身不等於已平倉），跨日或重啟不自動解除',
      metrics: [
        { label: '停新增線', value: softLabel },
        { label: '全平線', value: hardLabel, tone: 'down' },
        { label: '當日', value: fmtPct(fig.dayPct, { sign: true }) ?? TEXT_NOT_FETCHED, tone: 'down' },
      ],
      route: '/risk',
      routeLabel: '前往風控',
    });
  } else if (data.disaster_latched) {
    const softLabel = fmtLimitPct(fig.disasterPct) ?? TEXT_NOT_FETCHED;
    const hardLabel = fig.hardPct !== null ? fmtLimitPct(fig.hardPct) : null;
    list.push({
      id: 'pf-disaster',
      sev: 'p0',
      code: 'LATCH',
      tone: 'down',
      alert: true,
      timeIso: null,
      tag: '日損停新增',
      title: `當日虧損達停新增線 ${softLabel}`,
      symbol: '帳戶 · 禁止新增曝險',
      brief: '已鎖住新增部位（含反手開倉段），減倉與平倉照常',
      hero: { value: fmtPct(fig.dayPct, { sign: true }) ?? TEXT_NOT_FETCHED, tone: 'down' },
      fact: '日損停新增保護已鎖存：禁止新增曝險、合法減倉與平倉仍允許；須由使用者人工解除',
      metrics: [
        { label: '停新增線', value: softLabel },
        ...(hardLabel !== null ? [{ label: '全平線', value: hardLabel }] : []),
        { label: '當日', value: fmtPct(fig.dayPct, { sign: true }) ?? TEXT_NOT_FETCHED, tone: 'down' as const },
      ],
      route: '/risk',
      routeLabel: '前往風控',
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
 * 事件審計流水：四大策略帳本的委託與系統事件
 * ------------------------------------------------------------------ */

export type PortfolioActivityGroup = 'trade' | 'ops' | 'risk';
export type ActivityBadgeTone = 'up' | 'down' | 'warn' | 'info' | 'pri' | 'violet' | 'teal' | 'slate' | 'muted';
export type ActivityValueTone = 'default' | 'up' | 'down' | 'warn' | 'violet' | 'teal' | 'pri' | 'muted';

export interface ActivityDetailField {
  label: string;
  value: string;
  tone?: ActivityValueTone;
}

export interface PortfolioActivityRow {
  id: string;
  tsMs: number;
  dayKey: string;
  /** 台北時分（HH:mm），用於暗秒時間碼主體與極窄手機模式 */
  timeShort: string;
  /** 台北秒數（:ss），用於經典暗秒時間軸 */
  timeSec: string;
  timeFull: string;
  group: PortfolioActivityGroup;
  isCanceledNoise: boolean;
  isAlert: boolean;
  isRecent24h: boolean;
  /** 1A 等寬英文短碼：BUY / SELL / ADL / CXL / RUN / IDLE / CFG / ON / OFF / OPS / SYNC / HALT / RISK / ERR */
  code: string;
  /** 中文語意標籤（供篩選摘要或無障礙提示） */
  badge: string;
  badgeTone: ActivityBadgeTone;
  /** 靜默／無成交列採空心環光點，一眼區分實與虛 */
  hollowDot?: boolean;
  primary: string;
  secondary: string;
  chip?: string;
  isQuiet?: boolean;
  metricValue: string | null;
  metricSub?: string | null;
  metricTone?: ActivityValueTone;
  details: ActivityDetailField[];
  sourceRef: string;
  tooltip: string;
}

export interface PortfolioActivityFeed {
  rows: PortfolioActivityRow[];
  canceledNoiseCount: number;
  tradeCount: number;
  opsCount: number;
  riskCount: number;
  recentRiskCount: number;
  /** 本批歷史紀錄中實際成交筆數與累計手續費 */
  filledCount: number;
}

const TAIPEI_TZ = 'Asia/Taipei';
const TAIPEI_PARTS_FMT = new Intl.DateTimeFormat('en-GB', {
  timeZone: TAIPEI_TZ,
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  weekday: 'short',
  hour12: false,
});

const WEEKDAY_ZH: Record<string, string> = {
  Sun: '日',
  Mon: '一',
  Tue: '二',
  Wed: '三',
  Thu: '四',
  Fri: '五',
  Sat: '六',
};

function taipeiStamp(ms: number) {
  const parts = TAIPEI_PARTS_FMT.formatToParts(new Date(ms));
  const get = (t: string) => parts.find((p) => p.type === t)?.value ?? '';
  const y = get('year');
  const m = get('month');
  const d = get('day');
  const hh = get('hour');
  const mm = get('minute');
  const ss = get('second');
  const wd = WEEKDAY_ZH[get('weekday')] ?? '';
  return {
    dayKey: `${y}-${m}-${d}`,
    md: `${m}/${d}`,
    weekday: wd,
    timeShort: `${hh}:${mm}`,
    timeSec: `:${ss}`,
    timeFull: `${y}/${m}/${d} ${hh}:${mm}:${ss}`,
  };
}

/** 日期分組標題：今天／昨天直接標出，較早日期附星期幾 */
export function formatTaipeiDayHeader(dayKey: string, nowMs = Date.now()): string {
  const today = taipeiStamp(nowMs).dayKey;
  const yesterday = taipeiStamp(nowMs - 86_400_000).dayKey;
  const parsed = Date.parse(`${dayKey}T04:00:00Z`); // 台北中午 12:00，避免邊界換日
  const stamp = Number.isFinite(parsed) ? taipeiStamp(parsed) : null;
  const md = stamp ? stamp.md : dayKey.slice(5).replace('-', '/');
  if (dayKey === today) return `${md} · 今天`;
  if (dayKey === yesterday) return `${md} · 昨天`;
  return stamp?.weekday ? `${md}（${stamp.weekday}）` : md;
}

export interface PortfolioFreshnessInput {
  fetchedAt?: number | null;
  error?: string | null;
  loading?: boolean;
  showcase?: boolean;
  hydratedFromCache?: boolean;
  pollMs?: number;
  nowMs?: number;
  hasData?: boolean;
}

export interface PortfolioFreshness {
  isOffline: boolean;
  isStale: boolean;
  ageMs: number | null;
  staleThresholdMs: number;
  ageLabel: string | null;
  timestampLabel: string | null;
  badgeLabel: string | null;
  alertMessage: string | null;
}

/**
 * 判斷組合帳本快照是否斷線或超過 2 個輪詢週期未更新：
 * - `error` 有值時一律視為離線（即使 sessionStorage 有舊快照，也必須呈現錯誤並註明舊快照時間，絕不偽裝即時）。
 * - 無 `error` 但快照距今超過 `2 * pollMs`（預設 30s）時，標示為過期並附資料時間。
 */
export function derivePortfolioFreshness(input: PortfolioFreshnessInput): PortfolioFreshness {
  const pollMs = input.pollMs && input.pollMs > 0 ? input.pollMs : 15_000;
  const staleThresholdMs = pollMs * 2;
  if (input.showcase) {
    return {
      isOffline: false,
      isStale: false,
      ageMs: null,
      staleThresholdMs,
      ageLabel: null,
      timestampLabel: null,
      badgeLabel: null,
      alertMessage: null,
    };
  }

  const nowMs = input.nowMs ?? Date.now();
  const fetchedAt =
    typeof input.fetchedAt === 'number' && Number.isFinite(input.fetchedAt) && input.fetchedAt > 0
      ? input.fetchedAt
      : null;
  const ageMs = fetchedAt !== null ? Math.max(0, nowMs - fetchedAt) : null;

  let timestampLabel: string | null = null;
  if (fetchedAt !== null) {
    const snapStamp = taipeiStamp(fetchedAt);
    const nowStamp = taipeiStamp(nowMs);
    timestampLabel =
      snapStamp.dayKey === nowStamp.dayKey
        ? `${snapStamp.timeShort}${snapStamp.timeSec}`
        : `${snapStamp.md} ${snapStamp.timeShort}`;
  }

  let ageLabel: string | null = null;
  if (ageMs !== null) {
    if (ageMs < 60_000) {
      ageLabel = `${Math.max(1, Math.floor(ageMs / 1000))} 秒前`;
    } else if (ageMs < 3_600_000) {
      ageLabel = `${Math.floor(ageMs / 60_000)} 分鐘前`;
    } else {
      ageLabel = `${Math.floor(ageMs / 3_600_000)} 小時前`;
    }
  }

  const errText = typeof input.error === 'string' && input.error.trim() ? input.error.trim() : null;
  const isOffline = errText !== null;
  const isStale = ageMs !== null && ageMs > staleThresholdMs;
  const hasData = Boolean(input.hasData);

  let badgeLabel: string | null = null;
  let alertMessage: string | null = null;

  if (isOffline) {
    badgeLabel = ageLabel ? `連線中斷 · 舊快照 ${ageLabel}` : '連線中斷';
    if (hasData) {
      alertMessage = timestampLabel
        ? `連線中斷（${errText}）· 目前顯示 ${timestampLabel}（${ageLabel}）舊快照，非即時資料`
        : `連線中斷（${errText}）· 目前顯示快取舊快照，非即時資料`;
    } else {
      alertMessage = `連線中斷（${errText}）`;
    }
  } else if (isStale && hasData) {
    badgeLabel = timestampLabel ? `舊快照 · ${ageLabel}（${timestampLabel}）` : `舊快照 · ${ageLabel}`;
    alertMessage = timestampLabel
      ? `資料已超過 ${Math.round(staleThresholdMs / 1000)} 秒未更新（快照時間 ${timestampLabel}，${ageLabel}）`
      : `資料已超過 ${Math.round(staleThresholdMs / 1000)} 秒未更新（${ageLabel}）`;
  }

  return {
    isOffline,
    isStale,
    ageMs,
    staleThresholdMs,
    ageLabel,
    timestampLabel,
    badgeLabel,
    alertMessage,
  };
}

const ORDER_STATE_LABEL: Record<string, string> = {
  FILLED: '已成交',
  REJECTED: '被拒',
  FAILED: '失敗',
  UNKNOWN: '狀態未知',
  SUBMITTING: '送出中',
  CANCELED: '已撤單',
  CANCELLED: '已撤單',
  PARTIALLY_FILLED: '部分成交',
};

const ORDER_TYPE_LABEL: Record<string, string> = {
  market: '市價單',
  post_only: 'Maker 掛單',
  limit: '限價單',
  adl: '交易所自動減倉 (ADL)',
};

const SIGNAL_SOURCE_LABEL: Record<string, string> = {
  okx_live_refreshed: 'OKX 即時更新',
  okx_live: 'OKX 即時行情',
  cache: '本機快取',
  local: '本機資料',
};

const LONG_STRATEGY_NAME_SHORT: Array<[string, string]> = [
  ['BTC 日線多尺度動能 (TSMOM)', 'BTC 日線動能'],
  ['九幣日線唐奇安集成 (Donchian)', '九幣唐奇安'],
  ['十幣 14D 七相位跨截面動能', '十幣跨截面'],
  ['三幣資金費收租 (BTC/DOGE/LINK)', '三幣收租'],
];

function shortenStrategyName(text: string): string {
  let out = text.trim();
  for (const [full, short] of LONG_STRATEGY_NAME_SHORT) {
    if (out.includes(full)) out = out.replace(full, short);
  }
  return out;
}

function formatHaltReasonShort(reason: string): string {
  const trimmed = reason.trim();
  if (!trimmed) return '調倉中途停機';
  const m = /^(unknown_post_only|unknown_market_order):([^:]+):/.exec(trimmed);
  if (m) {
    const kind = m[1] === 'unknown_post_only' ? 'Maker 單狀態未知' : '市價單狀態未知';
    return `${coinOf(m[2])} ${kind}`;
  }
  return trimmed.length > 42 ? `${trimmed.slice(0, 42)}…` : trimmed;
}

function isManualStopTitle(title: string): boolean {
  return title.startsWith('停止策略：') || title.startsWith('暫停策略：');
}

function orderTitle(o: DemoOrderRow): string {
  const verb = o.side === 'sell' ? '賣出' : '買入';
  const filled = Number(o.filled_qty) > 0;
  const qty = fmtQty(filled ? o.filled_qty : o.requested_qty) ?? (filled ? o.filled_qty : o.requested_qty);
  const pxText = filled && Number(o.avg_px) > 0 ? fmtPrice(o.avg_px) : null;
  const px = pxText ? ` @ ${pxText}` : '';
  const state = o.state === 'FILLED' ? '' : ` · ${ORDER_STATE_LABEL[o.state] ?? o.state}`;
  return `${o.inst_id} ${verb} ${qty}${px}${state}`;
}

function isZeroCanceledOrder(o: DemoOrderRow): boolean {
  return (o.state === 'CANCELED' || o.state === 'CANCELLED') && (num(o.filled_qty) ?? 0) <= 0;
}

function pairCanceledPostOnlyOrders(orders: DemoOrderRow[]): {
  chasedFillIds: Set<string>;
  pairedCancelIds: Set<string>;
} {
  const chasedFillIds = new Set<string>();
  const pairedCancelIds = new Set<string>();

  const fills = orders
    .filter((o) => (o.state === 'FILLED' || o.state === 'PARTIALLY_FILLED') && (num(o.filled_qty) ?? 0) > 0)
    .map((o) => ({ o, ms: Date.parse(o.ts_utc) }))
    .filter((x) => Number.isFinite(x.ms));

  for (const cancel of orders) {
    if (!isZeroCanceledOrder(cancel) || cancel.order_type !== 'post_only') continue;
    const cancelMs = Date.parse(cancel.ts_utc);
    if (!Number.isFinite(cancelMs)) continue;
    const cancelReq = num(cancel.requested_qty);
    // 同一合約、同方向、同數量（或同批次 tag），且於撤單後 30 秒內市價成交
    const match = fills.find(({ o, ms }) => {
      if (chasedFillIds.has(o.cl_ord_id)) return false;
      if (o.inst_id !== cancel.inst_id || o.side !== cancel.side) return false;
      const dt = ms - cancelMs;
      if (dt < -2000 || dt > 30_000) return false;
      if (cancel.tag && o.tag && cancel.tag !== o.tag) return false;
      const fillReq = num(o.requested_qty);
      if (cancelReq !== null && fillReq !== null && Math.abs(cancelReq - fillReq) > 1e-6) return false;
      return true;
    });
    if (match) {
      chasedFillIds.add(match.o.cl_ord_id);
      pairedCancelIds.add(cancel.cl_ord_id);
    }
  }
  return { chasedFillIds, pairedCancelIds };
}

function buildOrderActivityRow(
  o: DemoOrderRow,
  nowMs: number,
  chasedFillIds: Set<string>,
  pairedCancelIds: Set<string>,
): PortfolioActivityRow | null {
  const ms = Date.parse(o.ts_utc);
  if (!Number.isFinite(ms)) return null;
  const stamp = taipeiStamp(ms);
  const coin = coinOf(o.inst_id);
  const isSell = o.side === 'sell';
  const verb = isSell ? '賣出' : '買入';
  const filledQty = num(o.filled_qty) ?? 0;
  const avgPx = num(o.avg_px) ?? 0;
  const feeNum = num(o.fee_usdt);
  const isFilled = filledQty > 0 && (o.state === 'FILLED' || o.state === 'PARTIALLY_FILLED');
  const isCanceledNoise = isZeroCanceledOrder(o);
  const isFailed = o.state === 'REJECTED' || o.state === 'FAILED';
  const isUnknown = o.state === 'UNKNOWN' || o.state === 'SUBMITTING';
  const isAdl = o.order_type === 'adl';
  const wasChased = chasedFillIds.has(o.cl_ord_id);
  const cancelPaired = pairedCancelIds.has(o.cl_ord_id);

  const qtyText = fmtQty(isFilled ? o.filled_qty : o.requested_qty) ?? (isFilled ? o.filled_qty : o.requested_qty);
  const pxText = isFilled && avgPx > 0 ? fmtPrice(o.avg_px) : null;
  const notional = isFilled && avgPx > 0 ? filledQty * avgPx : null;
  const notionalText = fmtUsdt(notional);
  const feeText = fmtFee(o.fee_usdt);

  let code = isSell ? 'SELL' : 'BUY';
  let badge = isSell ? '賣出' : '買入';
  let badgeTone: ActivityBadgeTone = isSell ? 'down' : 'up';
  let hollowDot = false;
  let group: PortfolioActivityGroup = 'trade';
  let isAlert = false;
  let primary = coin;
  let secondary = pxText ? `${qtyText} @ ${pxText}` : `${qtyText}`;
  let chip: string | undefined;
  let isQuiet = false;
  let metricValue: string | null = notionalText;
  let metricSub: string | null = feeNum !== null && feeNum > 0 && feeText ? `費 ${feeText}` : null;
  let metricTone: ActivityValueTone = 'default';

  if (isAdl) {
    code = 'ADL';
    badge = 'ADL';
    badgeTone = 'warn';
    primary = coin;
    secondary = `${verb}平倉 ${qtyText}${pxText ? ` @ ${pxText}` : ''}`;
    chip = '強減';
  } else if (isCanceledNoise) {
    code = 'CXL';
    badge = '撤單';
    badgeTone = 'slate';
    hollowDot = true;
    isQuiet = true;
    secondary = `${verb} ${qtyText} · Maker 未成`;
    metricValue = cancelPaired ? '已追市價' : '0 成交';
    metricSub = null;
    metricTone = 'muted';
  } else if (isFailed || isUnknown) {
    code = isFailed ? 'ERR' : 'WARN';
    badge = isFailed ? (o.state === 'REJECTED' ? '被拒' : '失敗') : '未知';
    badgeTone = isFailed ? 'down' : 'warn';
    group = 'risk';
    isAlert = true;
    secondary = `${verb} ${qtyText}${o.reason && o.reason !== 'filled' ? ` · ${o.reason}` : ''}`;
    metricValue = ORDER_STATE_LABEL[o.state] ?? o.state;
    metricSub = null;
    metricTone = isFailed ? 'down' : 'warn';
  } else {
    if (wasChased) chip = '追市價';
    else if (o.order_type === 'post_only') chip = 'Maker';
    if (o.state === 'PARTIALLY_FILLED') chip = '部分成交';
  }

  const execMode = wasChased
    ? 'Maker 未成 → 市價追單'
    : ORDER_TYPE_LABEL[o.order_type] ?? o.order_type;

  const details: ActivityDetailField[] = [
    { label: '合約標的', value: o.inst_id },
    { label: '委託方向', value: verb, tone: isSell ? 'down' : 'up' },
    { label: '成交 / 委託量', value: `${fmtQty(o.filled_qty) ?? o.filled_qty} / ${fmtQty(o.requested_qty) ?? o.requested_qty}` },
    { label: '成交均價', value: pxText ?? '—' },
    { label: '成交金額', value: notionalText ?? '—' },
    { label: '手續費', value: feeText ?? '—', tone: feeNum !== null && feeNum > 0 ? 'muted' : 'default' },
    { label: '執行方式', value: execMode },
    { label: '委託狀態', value: ORDER_STATE_LABEL[o.state] ?? o.state, tone: isFailed ? 'down' : isUnknown ? 'warn' : 'default' },
  ];
  if (o.reason && !['filled', 'canceled', 'cancelled'].includes(o.reason.toLowerCase())) {
    details.push({ label: '交易所回報', value: o.reason, tone: isFailed ? 'down' : 'muted' });
  }

  return {
    id: `ord:${o.cl_ord_id}`,
    tsMs: ms,
    dayKey: stamp.dayKey,
    timeShort: stamp.timeShort,
    timeSec: stamp.timeSec,
    timeFull: stamp.timeFull,
    group,
    isCanceledNoise,
    isAlert,
    isRecent24h: nowMs - ms <= 86_400_000,
    code,
    badge,
    badgeTone,
    hollowDot,
    primary,
    secondary,
    chip,
    isQuiet,
    metricValue,
    metricSub,
    metricTone,
    details,
    sourceRef: `委託 ${o.cl_ord_id.slice(0, 12)} · OKX 模擬盤`,
    tooltip: `${stamp.timeFull}（台北）· ${o.inst_id} ${verb} ${qtyText}${pxText ? ` @ ${pxText}` : ''}${metricValue ? ` (${metricValue})` : ''}`,
  };
}

function buildPortfolioDetailFields(detail: Record<string, unknown>): ActivityDetailField[] {
  const out: ActivityDetailField[] = [];
  const push = (label: string, value: string | null | undefined, tone?: ActivityValueTone) => {
    if (value === null || value === undefined || value === '') return;
    out.push({ label, value, tone });
  };

  if (detail.equity_after !== undefined && detail.equity_after !== null) {
    push('調倉後權益', fmtUsdt(num(String(detail.equity_after))) ?? String(detail.equity_after));
  }
  if (typeof detail.halted === 'boolean') {
    push('執行狀態', detail.halted ? '中途停機' : '正常完成', detail.halted ? 'down' : 'up');
  }
  if (typeof detail.halt_reason === 'string' && detail.halt_reason.trim()) {
    push('中止原因', detail.halt_reason.trim(), 'down');
  }
  if (typeof detail.reason === 'string' && detail.reason.trim()) {
    push('原因說明', detail.reason.trim(), 'warn');
  }
  if (typeof detail.signal_as_of_utc === 'string' && detail.signal_as_of_utc) {
    push('訊號基準日', detail.signal_as_of_utc);
  }
  if (typeof detail.signal_source === 'string' && detail.signal_source) {
    push('行情來源', SIGNAL_SOURCE_LABEL[detail.signal_source] ?? detail.signal_source);
  }
  if (typeof detail.disaster_latched === 'boolean') {
    push('災難日損鎖', detail.disaster_latched ? '已觸發' : '正常', detail.disaster_latched ? 'down' : 'muted');
  }
  if (detail.stress_reduce_only === true) {
    push('壓力只減倉', '已啟用', 'warn');
  }
  if (detail.stress_scaled_factor !== null && detail.stress_scaled_factor !== undefined && String(detail.stress_scaled_factor) !== '') {
    push('壓力縮放係數', String(detail.stress_scaled_factor), 'warn');
  }
  if (detail.alloc_pct !== undefined && detail.alloc_pct !== null) {
    push('資金占比', `${detail.alloc_pct}%`);
  }
  if (detail.multiplier !== undefined && detail.multiplier !== null) {
    push('槓桿倍率', `${detail.multiplier}x`);
  }
  if (typeof detail.mode === 'string' && detail.mode) {
    push('停止模式', detail.mode === 'flatten' ? '停止並平倉' : detail.mode === 'keep' ? '只停止、保留部位' : detail.mode);
  }
  if (detail.realized_pnl_usdt !== undefined && detail.realized_pnl_usdt !== null) {
    const pnl = num(String(detail.realized_pnl_usdt));
    push('已實現損益', fmtUsdt(pnl, { sign: true }) ?? String(detail.realized_pnl_usdt), pnl !== null && pnl > 0 ? 'up' : pnl !== null && pnl < 0 ? 'down' : 'default');
  }
  if (detail.qty_btc !== undefined && detail.qty_btc !== null) {
    push('補記數量', `${fmtQty(String(detail.qty_btc)) ?? detail.qty_btc} BTC`);
  }
  if (detail.avg_px !== undefined && detail.avg_px !== null) {
    push('補記均價', fmtPrice(String(detail.avg_px)) ?? String(detail.avg_px));
  }
  if (typeof detail.ordId === 'string' && detail.ordId) {
    push('OKX 委託 ID', detail.ordId);
  }
  if (typeof detail.billId === 'string' && detail.billId) {
    push('OKX 帳單 ID', detail.billId);
  }
  if (typeof detail.run_key === 'string' && detail.run_key) {
    push('執行編號', detail.run_key, 'muted');
  }

  // 未涵蓋的純值欄位做最後兜底，避免遺失未來新增欄位
  const handled = new Set([
    'equity_after', 'halted', 'halt_reason', 'reason', 'signal_as_of_utc', 'signal_source',
    'disaster_latched', 'stress_reduce_only', 'stress_scaled_factor', 'alloc_pct', 'multiplier',
    'mode', 'realized_pnl_usdt', 'qty_btc', 'avg_px', 'ordId', 'billId', 'run_key', 'strategy_id',
    'ts_utc', 'fee_usdt', 'backup_path', 'reconciled_at_utc',
  ]);
  for (const [k, v] of Object.entries(detail)) {
    if (handled.has(k) || v === null || v === undefined || typeof v === 'object') continue;
    push(k, String(v));
  }
  return out;
}

function buildEventActivityRow(e: InstancesResponse['events'][number], nowMs: number): PortfolioActivityRow | null {
  const ms = Date.parse(e.ts_utc);
  if (!Number.isFinite(ms)) return null;
  const stamp = taipeiStamp(ms);
  const detail = e.detail ?? {};
  const title = e.title ?? '組合事件';
  const levelLower = (e.level ?? 'info').toLowerCase();
  const halted = detail.halted === true;
  const haltReason = typeof detail.halt_reason === 'string' ? detail.halt_reason : '';
  const disasterLatched = detail.disaster_latched === true;
  const stressReduceOnly = detail.stress_reduce_only === true;
  const manualStop = isManualStopTitle(title);

  const isRiskKeyword = /(日損|Kill-Switch|總開關|風控|門禁|停機|carry_guard)/i.test(title);
  const isError = levelLower === 'error' || halted;
  const isTrueWarn = (levelLower === 'warn' || levelLower === 'warning') && !manualStop;
  const isRisk = isError || isTrueWarn || disasterLatched || stressReduceOnly || isRiskKeyword;

  const equityAfter = detail.equity_after !== undefined && detail.equity_after !== null
    ? fmtUsdt(num(String(detail.equity_after)))
    : null;

  let code = 'OPS';
  let badge = '系統';
  let badgeTone: ActivityBadgeTone = 'slate';
  let hollowDot = false;
  let group: PortfolioActivityGroup = isRisk ? 'risk' : 'ops';
  let primary = shortenStrategyName(title);
  let secondary = '';
  let chip: string | undefined;
  let isQuiet = false;
  let metricValue: string | null = equityAfter;
  let metricSub: string | null = equityAfter ? '權益' : null;
  let metricTone: ActivityValueTone = 'default';

  const rebalanceMatch = /^OKX Demo (實機調倉|試算演練)(完成|中止)（規劃 (\d+) 筆、送單 (\d+) 筆）$/.exec(title);
  if (rebalanceMatch) {
    const [, kindLabel, , plannedStr, sentStr] = rebalanceMatch;
    const planned = Number(plannedStr);
    const sent = Number(sentStr);
    if (halted || isError) {
      code = 'HALT';
      badge = '中止';
      badgeTone = 'down';
      group = 'risk';
      primary = `${kindLabel}中止`;
      secondary = haltReason ? formatHaltReasonShort(haltReason) : `規劃 ${planned} 筆 · 送單 ${sent} 筆`;
      metricTone = 'muted';
    } else if (planned === 0 && sent === 0) {
      code = 'IDLE';
      badge = '調倉';
      badgeTone = 'slate';
      hollowDot = true;
      primary = kindLabel === '試算演練' ? '試算演練' : '每日調倉';
      secondary = '無需換倉';
      isQuiet = true;
      metricTone = 'muted';
    } else {
      code = 'RUN';
      badge = '調倉';
      badgeTone = 'info';
      primary = kindLabel;
      secondary = `規劃 ${planned} 筆 · 送單 ${sent} 筆`;
    }
  } else if (title.startsWith('修改策略參數：')) {
    const body = title.replace(/^修改策略參數：/, '').replace(/（下次調倉生效）$/, '');
    code = 'CFG';
    badge = '改參';
    badgeTone = 'violet';
    primary = shortenStrategyName(body);
    secondary = '下次調倉生效';
    if (detail.alloc_pct !== undefined && detail.multiplier !== undefined) {
      metricValue = `${detail.alloc_pct}% · ${detail.multiplier}x`;
      metricSub = null;
      metricTone = 'violet';
    }
  } else if (title.startsWith('啟用策略：')) {
    code = 'ON';
    badge = '啟用';
    badgeTone = 'teal';
    primary = shortenStrategyName(title.replace(/^啟用策略：/, ''));
    secondary = '啟用策略';
    if (detail.alloc_pct !== undefined && detail.multiplier !== undefined) {
      metricValue = `${detail.alloc_pct}% · ${detail.multiplier}x`;
      metricSub = null;
      metricTone = 'teal';
    }
  } else if (title.startsWith('停止策略：')) {
    const keepPos = title.includes('部位留著');
    const flattenPos = title.includes('停止並平倉');
    const body = title.replace(/^停止策略：/, '').replace(/（[^）]*）$/, '');
    code = 'OFF';
    badge = '停止';
    badgeTone = 'slate';
    group = 'ops';
    primary = shortenStrategyName(body);
    secondary = '停止策略';
    chip = keepPos ? '保留部位' : flattenPos ? '平倉' : undefined;
  } else if (title.startsWith('暫停策略：')) {
    const body = title.replace(/^暫停策略：/, '').replace(/（[^）]*）$/, '');
    code = 'HOLD';
    badge = '暫停';
    badgeTone = 'slate';
    group = 'ops';
    primary = shortenStrategyName(body);
    secondary = '暫停調倉';
    chip = '保留部位';
  } else if (title.startsWith('繼續策略：')) {
    code = 'ON';
    badge = '恢復';
    badgeTone = 'teal';
    primary = shortenStrategyName(title.replace(/^繼續策略：/, ''));
    secondary = '恢復排程';
  } else if (title.includes('對帳')) {
    code = 'SYNC';
    badge = '對帳';
    badgeTone = 'pri';
    primary = '授權對帳';
    secondary = title.replace(/^使用者授權對帳：/, '').replace(/OKX 模擬盤\s*/, '').replace(/-USDT-SWAP/g, '');
    const pnl = detail.realized_pnl_usdt !== undefined ? num(String(detail.realized_pnl_usdt)) : null;
    if (pnl !== null) {
      metricValue = fmtUsdt(pnl, { sign: true });
      metricSub = '已實現';
      metricTone = pnl > 0 ? 'up' : pnl < 0 ? 'down' : 'pri';
    }
  } else if (isRisk) {
    code = isError ? 'ERR' : 'RISK';
    badge = isError ? '錯誤' : '風控';
    badgeTone = isError ? 'down' : 'warn';
    primary = shortenStrategyName(title);
  } else {
    code = 'OPS';
    badge = '系統';
    badgeTone = 'violet';
    primary = shortenStrategyName(title);
  }

  return {
    id: `ev:${e.id}`,
    tsMs: ms,
    dayKey: stamp.dayKey,
    timeShort: stamp.timeShort,
    timeSec: stamp.timeSec,
    timeFull: stamp.timeFull,
    group,
    isCanceledNoise: false,
    isAlert: isRisk,
    isRecent24h: nowMs - ms <= 86_400_000,
    code,
    badge,
    badgeTone,
    hollowDot,
    primary,
    secondary,
    chip,
    isQuiet,
    metricValue,
    metricSub,
    metricTone,
    details: buildPortfolioDetailFields(detail),
    sourceRef: `事件 #${e.id} · OKX 模擬盤`,
    tooltip: `${stamp.timeFull}（台北）· ${title}`,
  };
}

/** 四大策略總覽帳本活動流（去噪、智慧格式化、精準分類、按時間新到舊） */
export function portfolioActivityFeed(data: InstancesResponse, nowMs = Date.now()): PortfolioActivityFeed {
  const orders = data.recent_orders ?? [];
  const { chasedFillIds, pairedCancelIds } = pairCanceledPostOnlyOrders(orders);
  const rows: PortfolioActivityRow[] = [];

  for (const o of orders) {
    const row = buildOrderActivityRow(o, nowMs, chasedFillIds, pairedCancelIds);
    if (row) rows.push(row);
  }
  for (const e of data.events ?? []) {
    const row = buildEventActivityRow(e, nowMs);
    if (row) rows.push(row);
  }

  rows.sort((a, b) => b.tsMs - a.tsMs || b.id.localeCompare(a.id));

  let canceledNoiseCount = 0;
  let tradeCount = 0;
  let opsCount = 0;
  let riskCount = 0;
  let recentRiskCount = 0;
  let filledCount = 0;

  for (const r of rows) {
    if (r.isCanceledNoise) {
      canceledNoiseCount += 1;
      continue;
    }
    if (r.group === 'trade') {
      tradeCount += 1;
      filledCount += 1;
    } else if (r.group === 'ops') {
      opsCount += 1;
    } else if (r.group === 'risk') {
      riskCount += 1;
      if (r.isRecent24h) recentRiskCount += 1;
    }
  }

  return { rows, canceledNoiseCount, tradeCount, opsCount, riskCount, recentRiskCount, filledCount };
}

/** 舊介面相容投影（供外部或舊測試使用；同步修正價格精度與手動停止分類） */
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
    const manualStop = isManualStopTitle(e.title ?? '');
    const level = e.level === 'error' ? 'ERROR' : !manualStop && (e.level === 'warn' || e.level === 'warning') ? 'WARN' : 'INFO';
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
