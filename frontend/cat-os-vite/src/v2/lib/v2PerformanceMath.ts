import type { DemoOrderRow } from "@/adapters/strategy-instances-adapter";
import { toPlotNumber } from "@/lib/format";

export interface EquitySample {
  t: number;
  equity: number;
}

export interface NormalizedOrder {
  id: string;
  tsMs: number;
  dateKey: string;
  timeText: string;
  instId: string;
  side: string;
  qty: string;
  avgPx: string;
  feeUsdt: number;
  state: string;
  reason: string;
}

export interface DailyPerformanceRow {
  dateKey: string; // YYYY-MM-DD (Asia/Taipei)
  year: number;
  month: number; // 1-12
  day: number; // 1-31
  weekday: number; // 0=Mon .. 6=Sun
  openEquity: number;
  closeEquity: number;
  highEquity: number;
  lowEquity: number;
  dayPnl: number;
  dayReturnPct: number;
  cumReturnPct: number;
  drawdownPct: number;
  fillsCount: number;
  feesUsdt: number;
  orders: NormalizedOrder[];
}

export interface DrawdownEpisode {
  rank: number;
  peakDate: string;
  troughDate: string;
  recoveryDate: string | null; // null = 尚未恢復（水下中）
  depthPct: number; // <= 0
  durationDays: number;
  peakEquity: number;
  troughEquity: number;
}

export interface QuantMetricsSummary {
  sampleDays: number;
  minDaysForAnnualized: number;
  startEquity: number | null;
  endEquity: number | null;
  totalPnl: number | null;
  totalReturnPct: number | null;
  winDays: number;
  lossDays: number;
  flatDays: number;
  winRatePct: number | null;
  profitFactor: number | null;
  payoffRatio: number | null;
  expectancyUsdt: number | null;
  bestDay: DailyPerformanceRow | null;
  worstDay: DailyPerformanceRow | null;
  maxDrawdownPct: number | null;
  maxUnderwaterDays: number;
  sharpeAnnualized: number | null;
  sortinoAnnualized: number | null;
  calmarRatio: number | null;
  totalFills: number;
}

export interface SessionHeatCell {
  weekday: number; // 0=Mon .. 6=Sun
  bucket: number; // 0..5 (00-04, 04-08, 08-12, 12-16, 16-20, 20-24 Taipei)
  pnlDelta: number;
  fills: number;
  samples: number;
}

const TAIPEI_OFFSET_MS = 8 * 3600 * 1000;

export function toTaipeiParts(ms: number) {
  const d = new Date(ms + TAIPEI_OFFSET_MS);
  const year = d.getUTCFullYear();
  const month = d.getUTCMonth() + 1;
  const day = d.getUTCDate();
  const hour = d.getUTCHours();
  const minute = d.getUTCMinutes();
  const second = d.getUTCSeconds();
  // 0=Mon .. 6=Sun
  const weekday = (d.getUTCDay() + 6) % 7;
  const pad = (n: number) => String(n).padStart(2, "0");
  return {
    year,
    month,
    day,
    hour,
    weekday,
    dateKey: `${year}-${pad(month)}-${pad(day)}`,
    timeText: `${pad(hour)}:${pad(minute)}:${pad(second)}`,
  };
}

export function normalizeDemoOrders(orders: DemoOrderRow[]): NormalizedOrder[] {
  const out: NormalizedOrder[] = [];
  for (const o of orders ?? []) {
    const ms = Date.parse(o.ts_utc);
    if (!Number.isFinite(ms)) continue;
    const p = toTaipeiParts(ms);
    const fee = toPlotNumber(o.fee_usdt);
    out.push({
      id: o.cl_ord_id || `${ms}-${o.inst_id}`,
      tsMs: ms,
      dateKey: p.dateKey,
      timeText: p.timeText,
      instId: o.inst_id,
      side: o.side,
      qty: o.filled_qty && o.filled_qty !== "0" ? o.filled_qty : o.requested_qty,
      avgPx: o.avg_px,
      feeUsdt: Number.isFinite(fee) ? Math.abs(fee) : 0,
      state: o.state,
      reason: o.reason,
    });
  }
  return out.sort((a, b) => b.tsMs - a.tsMs);
}

export function buildDailyPerformance(
  rawSamples: EquitySample[],
  orders: NormalizedOrder[]
): {
  days: DailyPerformanceRow[];
  metrics: QuantMetricsSummary;
  drawdowns: DrawdownEpisode[];
  monthlyGrid: Array<{
    year: number;
    months: Array<number | null>; // 12 entries (pct)
    ytdPct: number | null;
  }>;
  sessionHeatmap: SessionHeatCell[];
} {
  const samples = [...rawSamples]
    .filter((s) => Number.isFinite(s.t) && Number.isFinite(s.equity) && s.equity > 0)
    .sort((a, b) => a.t - b.t);

  const ordersByDay = new Map<string, NormalizedOrder[]>();
  for (const o of orders) {
    const arr = ordersByDay.get(o.dateKey) ?? [];
    arr.push(o);
    ordersByDay.set(o.dateKey, arr);
  }

  // 1. 按台北日曆日聚合權益樣本
  const dayBuckets = new Map<
    string,
    {
      year: number;
      month: number;
      day: number;
      weekday: number;
      firstEq: number;
      lastEq: number;
      highEq: number;
      lowEq: number;
    }
  >();

  for (const s of samples) {
    const p = toTaipeiParts(s.t);
    const cur = dayBuckets.get(p.dateKey);
    if (!cur) {
      dayBuckets.set(p.dateKey, {
        year: p.year,
        month: p.month,
        day: p.day,
        weekday: p.weekday,
        firstEq: s.equity,
        lastEq: s.equity,
        highEq: s.equity,
        lowEq: s.equity,
      });
    } else {
      cur.lastEq = s.equity;
      if (s.equity > cur.highEq) cur.highEq = s.equity;
      if (s.equity < cur.lowEq) cur.lowEq = s.equity;
    }
  }

  // 若有委託日沒有權益點（極少見），不偽造權益，僅保留有權益點的日曆；但把訂單統計對齊
  const sortedKeys = Array.from(dayBuckets.keys()).sort();
  const firstOpen = sortedKeys.length > 0 ? dayBuckets.get(sortedKeys[0])!.firstEq : 0;

  let prevClose: number | null = null;
  let runningPeak = 0;
  const days: DailyPerformanceRow[] = [];

  for (const key of sortedKeys) {
    const b = dayBuckets.get(key)!;
    const openEquity = prevClose ?? b.firstEq;
    const closeEquity = b.lastEq;
    const dayPnl = closeEquity - openEquity;
    const dayReturnPct = openEquity > 0 ? (dayPnl / openEquity) * 100 : 0;
    const cumReturnPct = firstOpen > 0 ? ((closeEquity - firstOpen) / firstOpen) * 100 : 0;
    runningPeak = Math.max(runningPeak, openEquity, closeEquity, b.highEq);
    const drawdownPct = runningPeak > 0 ? ((closeEquity - runningPeak) / runningPeak) * 100 : 0;
    const dayOrders = ordersByDay.get(key) ?? [];
    const filledOrders = dayOrders.filter((o) => o.state.toLowerCase() !== "rejected");
    const feesUsdt = dayOrders.reduce((acc, o) => acc + o.feeUsdt, 0);

    days.push({
      dateKey: key,
      year: b.year,
      month: b.month,
      day: b.day,
      weekday: b.weekday,
      openEquity,
      closeEquity,
      highEquity: b.highEq,
      lowEquity: b.lowEq,
      dayPnl,
      dayReturnPct,
      cumReturnPct,
      drawdownPct,
      fillsCount: filledOrders.length,
      feesUsdt,
      orders: dayOrders,
    });
    prevClose = closeEquity;
  }

  // 2. 高頻樣本級最大回撤與 Top-5 回撤事件（比純日收盤更精確捕捉日內回撤）
  const drawdowns: DrawdownEpisode[] = [];
  let maxDdPct: number | null = null;
  let maxUnderwaterDays = 0;

  if (samples.length >= 2) {
    let peakEq = samples[0].equity;
    let peakT = samples[0].t;
    let inDd = false;
    let troughEq = peakEq;
    let troughT = peakT;
    let worstDd = 0;

    for (let i = 1; i < samples.length; i++) {
      const s = samples[i];
      if (s.equity >= peakEq) {
        if (inDd && troughEq < peakEq) {
          const depth = ((troughEq - peakEq) / peakEq) * 100;
          const durDays = Math.max(0.01, (s.t - peakT) / (24 * 3600 * 1000));
          drawdowns.push({
            rank: 0,
            peakDate: toTaipeiParts(peakT).dateKey,
            troughDate: toTaipeiParts(troughT).dateKey,
            recoveryDate: toTaipeiParts(s.t).dateKey,
            depthPct: depth,
            durationDays: Math.max(1, Math.round(durDays)),
            peakEquity: peakEq,
            troughEquity: troughEq,
          });
          maxUnderwaterDays = Math.max(maxUnderwaterDays, Math.ceil(durDays));
        }
        peakEq = s.equity;
        peakT = s.t;
        troughEq = peakEq;
        troughT = peakT;
        inDd = false;
      } else {
        const dd = ((s.equity - peakEq) / peakEq) * 100;
        if (dd < worstDd) worstDd = dd;
        if (dd < -0.005) {
          inDd = true;
          if (s.equity < troughEq) {
            troughEq = s.equity;
            troughT = s.t;
          }
        }
      }
    }
    if (inDd && troughEq < peakEq) {
      const lastT = samples[samples.length - 1].t;
      const depth = ((troughEq - peakEq) / peakEq) * 100;
      const durDays = Math.max(0.01, (lastT - peakT) / (24 * 3600 * 1000));
      drawdowns.push({
        rank: 0,
        peakDate: toTaipeiParts(peakT).dateKey,
        troughDate: toTaipeiParts(troughT).dateKey,
        recoveryDate: null,
        depthPct: depth,
        durationDays: Math.max(1, Math.round(durDays)),
        peakEquity: peakEq,
        troughEquity: troughEq,
      });
      maxUnderwaterDays = Math.max(maxUnderwaterDays, Math.ceil(durDays));
    }
    maxDdPct = worstDd;
  }

  const topDrawdowns = drawdowns
    .filter((d) => d.depthPct < -0.01)
    .sort((a, b) => a.depthPct - b.depthPct)
    .slice(0, 5)
    .map((d, idx) => ({ ...d, rank: idx + 1 }));

  // 3. 量化體檢指標（樣本不足 14 天不虛構年化 Sharpe / Sortino / Calmar）
  const MIN_DAYS_ANNUALIZED = 14;
  const sampleDays = days.length;
  const startEquity = samples.length > 0 ? samples[0].equity : null;
  const endEquity = samples.length > 0 ? samples[samples.length - 1].equity : null;
  const totalPnl = startEquity !== null && endEquity !== null ? endEquity - startEquity : null;
  const totalReturnPct =
    startEquity !== null && endEquity !== null && startEquity > 0
      ? ((endEquity - startEquity) / startEquity) * 100
      : null;

  let winDays = 0;
  let lossDays = 0;
  let flatDays = 0;
  let grossWin = 0;
  let grossLossAbs = 0;
  for (const d of days) {
    if (d.dayPnl > 0.01) {
      winDays++;
      grossWin += d.dayPnl;
    } else if (d.dayPnl < -0.01) {
      lossDays++;
      grossLossAbs += Math.abs(d.dayPnl);
    } else {
      flatDays++;
    }
  }
  const activeDays = winDays + lossDays;
  const winRatePct = activeDays > 0 ? (winDays / activeDays) * 100 : null;
  const profitFactor = grossLossAbs > 0 ? grossWin / grossLossAbs : grossWin > 0 ? Infinity : null;
  const avgWin = winDays > 0 ? grossWin / winDays : null;
  const avgLoss = lossDays > 0 ? grossLossAbs / lossDays : null;
  const payoffRatio = avgWin !== null && avgLoss !== null && avgLoss > 0 ? avgWin / avgLoss : null;
  const expectancyUsdt = sampleDays > 0 ? days.reduce((a, d) => a + d.dayPnl, 0) / sampleDays : null;

  const bestDay =
    days.length > 0 ? days.reduce((best, d) => (d.dayPnl > best.dayPnl ? d : best), days[0]) : null;
  const worstDay =
    days.length > 0 ? days.reduce((worst, d) => (d.dayPnl < worst.dayPnl ? d : worst), days[0]) : null;

  let sharpeAnnualized: number | null = null;
  let sortinoAnnualized: number | null = null;
  let calmarRatio: number | null = null;

  if (sampleDays >= MIN_DAYS_ANNUALIZED) {
    const rets = days.map((d) => d.dayReturnPct / 100);
    const mean = rets.reduce((a, b) => a + b, 0) / rets.length;
    const variance = rets.reduce((a, r) => a + (r - mean) ** 2, 0) / Math.max(1, rets.length - 1);
    const std = Math.sqrt(variance);
    if (std > 1e-9) sharpeAnnualized = (mean / std) * Math.sqrt(365);

    const negSq = rets.filter((r) => r < 0).reduce((a, r) => a + r * r, 0);
    const downStd = Math.sqrt(negSq / rets.length);
    if (downStd > 1e-9) sortinoAnnualized = (mean / downStd) * Math.sqrt(365);

    if (totalReturnPct !== null && maxDdPct !== null && maxDdPct < -0.05) {
      const cagr = ((1 + totalReturnPct / 100) ** (365 / sampleDays) - 1) * 100;
      calmarRatio = cagr / Math.abs(maxDdPct);
    }
  }

  // 4. 月度報酬熱力矩陣（年 × 12 月）
  const yearMap = new Map<number, Map<number, { open: number; close: number }>>();
  for (const d of days) {
    let mMap = yearMap.get(d.year);
    if (!mMap) {
      mMap = new Map();
      yearMap.set(d.year, mMap);
    }
    const existing = mMap.get(d.month);
    if (!existing) mMap.set(d.month, { open: d.openEquity, close: d.closeEquity });
    else existing.close = d.closeEquity;
  }

  const monthlyGrid = Array.from(yearMap.entries())
    .sort((a, b) => b[0] - a[0])
    .map(([year, mMap]) => {
      const months: Array<number | null> = Array.from({ length: 12 }, (_, idx) => {
        const rec = mMap.get(idx + 1);
        if (!rec || rec.open <= 0) return null;
        return ((rec.close - rec.open) / rec.open) * 100;
      });
      const activeMonths = Array.from(mMap.entries()).sort((a, b) => a[0] - b[0]);
      const ytdOpen = activeMonths[0]?.[1].open ?? 0;
      const ytdClose = activeMonths[activeMonths.length - 1]?.[1].close ?? 0;
      const ytdPct = ytdOpen > 0 ? ((ytdClose - ytdOpen) / ytdOpen) * 100 : null;
      return { year, months, ytdPct };
    });

  // 5. 時段熱力圖（星期一～日 × 6 個 4H 台北區段）
  const heatMap = new Map<string, SessionHeatCell>();
  for (let w = 0; w < 7; w++) {
    for (let b = 0; b < 6; b++) {
      heatMap.set(`${w}:${b}`, { weekday: w, bucket: b, pnlDelta: 0, fills: 0, samples: 0 });
    }
  }
  for (let i = 1; i < samples.length; i++) {
    const cur = samples[i];
    const prev = samples[i - 1];
    const p = toTaipeiParts(cur.t);
    const cell = heatMap.get(`${p.weekday}:${Math.floor(p.hour / 4)}`);
    if (cell) {
      cell.pnlDelta += cur.equity - prev.equity;
      cell.samples += 1;
    }
  }
  for (const o of orders) {
    const p = toTaipeiParts(o.tsMs);
    const cell = heatMap.get(`${p.weekday}:${Math.floor(p.hour / 4)}`);
    if (cell) cell.fills += 1;
  }

  return {
    days,
    metrics: {
      sampleDays,
      minDaysForAnnualized: MIN_DAYS_ANNUALIZED,
      startEquity,
      endEquity,
      totalPnl,
      totalReturnPct,
      winDays,
      lossDays,
      flatDays,
      winRatePct,
      profitFactor,
      payoffRatio,
      expectancyUsdt,
      bestDay,
      worstDay,
      maxDrawdownPct: maxDdPct,
      maxUnderwaterDays,
      sharpeAnnualized,
      sortinoAnnualized,
      calmarRatio,
      totalFills: orders.filter((o) => o.state.toLowerCase() !== "rejected").length,
    },
    drawdowns: topDrawdowns,
    monthlyGrid,
    sessionHeatmap: Array.from(heatMap.values()),
  };
}
