// 純函式量化分析與報表運算工具（無 DOM 依賴，可直接由 Node 單元測試驗證）

export interface EquityPoint {
  time_ms: number;
  equity: string;
}

export interface MonthlyCell {
  month: number; // 1..12
  returnPct: number | null;
  startEquity: number | null;
  endEquity: number | null;
  points: number;
  incomplete: boolean;
}

export interface MonthlyYearRow {
  year: number;
  months: MonthlyCell[]; // length 12 (1..12)
  ytdPct: number | null;
}

export interface MonthlySummaryColumn {
  month: number; // 1..12
  avgPct: number | null;
  medianPct: number | null;
  winRatePct: number | null;
  sampleCount: number;
}

export interface MonthlyReturnsMatrix {
  rows: MonthlyYearRow[];
  summary: MonthlySummaryColumn[];
  overallWinRatePct: number | null;
  overallAvgPct: number | null;
  totalCompleteMonths: number;
  totalIncompleteMonths: number;
}

function medianOf(values: number[]): number | null {
  if (values.length === 0) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 1 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

/**
 * 依真實權益曲線計算年 × 月報酬熱力矩陣。
 * - 首月起點若晚於該月 3 號，或末月終點若早於該月 26 號，標記 incomplete = true。
 * - 底部平均／中位／收漲率列排除不完整月份，避免短天期樣本拉偏統計。
 */
export function computeMonthlyReturns(
  equityCurve: EquityPoint[] | undefined | null,
): MonthlyReturnsMatrix {
  if (!Array.isArray(equityCurve) || equityCurve.length === 0) {
    return {
      rows: [],
      summary: Array.from({ length: 12 }, (_, i) => ({
        month: i + 1,
        avgPct: null,
        medianPct: null,
        winRatePct: null,
        sampleCount: 0,
      })),
      overallWinRatePct: null,
      overallAvgPct: null,
      totalCompleteMonths: 0,
      totalIncompleteMonths: 0,
    };
  }

  const parsed = equityCurve
    .map((pt) => ({
      time_ms: Number(pt.time_ms),
      equity: Number(pt.equity),
    }))
    .filter((pt) => Number.isFinite(pt.time_ms) && Number.isFinite(pt.equity))
    .sort((a, b) => a.time_ms - b.time_ms);

  if (parsed.length === 0) {
    return computeMonthlyReturns([]);
  }

  interface MonthBucket {
    year: number;
    month: number;
    firstTime: number;
    lastTime: number;
    firstEquity: number;
    lastEquity: number;
    points: number;
  }

  const buckets = new Map<string, MonthBucket>();
  const orderedKeys: string[] = [];

  for (const pt of parsed) {
    const d = new Date(pt.time_ms);
    const year = d.getUTCFullYear();
    const month = d.getUTCMonth() + 1;
    const key = `${year}-${String(month).padStart(2, "0")}`;
    const existing = buckets.get(key);
    if (!existing) {
      buckets.set(key, {
        year,
        month,
        firstTime: pt.time_ms,
        lastTime: pt.time_ms,
        firstEquity: pt.equity,
        lastEquity: pt.equity,
        points: 1,
      });
      orderedKeys.push(key);
    } else {
      existing.lastTime = pt.time_ms;
      existing.lastEquity = pt.equity;
      existing.points += 1;
    }
  }

  const firstKey = orderedKeys[0];
  const lastKey = orderedKeys[orderedKeys.length - 1];

  const yearMap = new Map<number, Map<number, MonthlyCell>>();
  let prevEndEquity: number | null = null;
  let totalCompleteMonths = 0;
  let totalIncompleteMonths = 0;

  for (const key of orderedKeys) {
    const b = buckets.get(key)!;
    const startEq = prevEndEquity !== null ? prevEndEquity : b.firstEquity;
    const endEq = b.lastEquity;
    const returnPct = startEq > 0 ? ((endEq - startEq) / startEq) * 100 : null;

    const firstDay = new Date(b.firstTime).getUTCDate();
    const lastDay = new Date(b.lastTime).getUTCDate();
    const isFirstPartial = key === firstKey && firstDay > 3;
    const isLastPartial = key === lastKey && lastDay < 26;
    const incomplete = isFirstPartial || isLastPartial;

    if (incomplete) totalIncompleteMonths += 1;
    else totalCompleteMonths += 1;

    if (!yearMap.has(b.year)) yearMap.set(b.year, new Map());
    yearMap.get(b.year)!.set(b.month, {
      month: b.month,
      returnPct,
      startEquity: startEq,
      endEquity: endEq,
      points: b.points,
      incomplete,
    });

    prevEndEquity = endEq;
  }

  const years = [...yearMap.keys()].sort((a, b) => b - a);
  const rows: MonthlyYearRow[] = years.map((year) => {
    const mMap = yearMap.get(year)!;
    const months: MonthlyCell[] = Array.from({ length: 12 }, (_, idx) => {
      const m = idx + 1;
      return (
        mMap.get(m) ?? {
          month: m,
          returnPct: null,
          startEquity: null,
          endEquity: null,
          points: 0,
          incomplete: false,
        }
      );
    });

    const present = months.filter((c) => c.startEquity !== null && c.endEquity !== null);
    let ytdPct: number | null = null;
    if (present.length > 0) {
      const yStart = present[0].startEquity!;
      const yEnd = present[present.length - 1].endEquity!;
      if (yStart > 0) {
        ytdPct = ((yEnd - yStart) / yStart) * 100;
      }
    }

    return { year, months, ytdPct };
  });

  const completeAll: number[] = [];
  const summary: MonthlySummaryColumn[] = Array.from({ length: 12 }, (_, idx) => {
    const m = idx + 1;
    const vals: number[] = [];
    for (const row of rows) {
      const cell = row.months[m - 1];
      if (cell.returnPct !== null && !cell.incomplete) {
        vals.push(cell.returnPct);
        completeAll.push(cell.returnPct);
      }
    }
    if (vals.length === 0) {
      return { month: m, avgPct: null, medianPct: null, winRatePct: null, sampleCount: 0 };
    }
    const avgPct = vals.reduce((acc, v) => acc + v, 0) / vals.length;
    const wins = vals.filter((v) => v > 0).length;
    return {
      month: m,
      avgPct,
      medianPct: medianOf(vals),
      winRatePct: (wins / vals.length) * 100,
      sampleCount: vals.length,
    };
  });

  const overallAvgPct =
    completeAll.length > 0 ? completeAll.reduce((a, b) => a + b, 0) / completeAll.length : null;
  const overallWinRatePct =
    completeAll.length > 0
      ? (completeAll.filter((v) => v > 0).length / completeAll.length) * 100
      : null;

  return {
    rows,
    summary,
    overallWinRatePct,
    overallAvgPct,
    totalCompleteMonths,
    totalIncompleteMonths,
  };
}

export interface KellyPlanInput {
  capital: number;
  winRatePct: number;
  payoffRatio: number;
  entryPrice: number;
  stopPrice: number;
  roundTripCostBps: number;
  maxRiskPerTradePct?: number;
}

export interface ConsecutiveLossRow {
  streak: number;
  remainingAt1Pct: number;
  remainingAt2Pct: number;
  remainingAtPlanRisk: number;
  recoveryNeededForPlanPct: number;
}

export interface KellyPlanResult {
  fullKellyPct: number;
  halfKellyPct: number;
  thirdKellyPct: number;
  quarterKellyPct: number;
  rawBreakEvenWinRatePct: number;
  effectivePayoffRatio: number;
  effectiveBreakEvenWinRatePct: number;
  expectancyR: number;
  stopDistancePct: number;
  feeDragR: number;
  planRiskPct: number;
  planRiskAmount: number;
  suggestedNotional: number;
  suggestedLeverage: number;
  stressTable: ConsecutiveLossRow[];
}

/**
 * 五合一量化風險與凱利倉位算術（純確定性算術，不做任何行情預測）。
 */
export function computeKellyAndPlanMath(input: KellyPlanInput): KellyPlanResult {
  const capital = Math.max(0, Number.isFinite(input.capital) ? input.capital : 0);
  const p = Math.min(0.999, Math.max(0.001, (Number.isFinite(input.winRatePct) ? input.winRatePct : 50) / 100));
  const q = 1 - p;
  const b = Math.max(0.05, Number.isFinite(input.payoffRatio) ? input.payoffRatio : 1);
  const entry = Math.max(0, Number.isFinite(input.entryPrice) ? input.entryPrice : 0);
  const stop = Math.max(0, Number.isFinite(input.stopPrice) ? input.stopPrice : 0);
  const costBps = Math.max(0, Number.isFinite(input.roundTripCostBps) ? input.roundTripCostBps : 0);

  const stopDistancePct = entry > 0 ? (Math.abs(entry - stop) / entry) * 100 : 0;
  const roundTripCostPct = costBps / 100; // 10 bps = 0.10%
  const feeDragR = stopDistancePct > 0 ? roundTripCostPct / stopDistancePct : 0;

  // 扣費後的實質盈虧比：賺時少 feeDragR，虧時多 feeDragR
  const effectivePayoffRatio = Math.max(0.01, (b - feeDragR) / (1 + feeDragR));

  const rawBreakEvenWinRatePct = (1 / (1 + b)) * 100;
  const effectiveBreakEvenWinRatePct = (1 / (1 + effectivePayoffRatio)) * 100;
  const expectancyR = p * effectivePayoffRatio - q;

  const rawKelly = p - q / effectivePayoffRatio;
  const fullKellyPct = Math.max(0, rawKelly * 100);
  const halfKellyPct = fullKellyPct / 2;
  const thirdKellyPct = fullKellyPct / 3;
  const quarterKellyPct = fullKellyPct / 4;

  // 實務單筆風險上限：預設取使用者指定上限與半凱利（若正期望）間較保守值
  const capPct = Math.max(0.1, Math.min(10, input.maxRiskPerTradePct ?? 2));
  const planRiskPct = halfKellyPct > 0 ? Math.min(capPct, halfKellyPct) : Math.min(capPct, 0.5);
  const planRiskAmount = (capital * planRiskPct) / 100;
  const suggestedNotional = stopDistancePct > 0 ? planRiskAmount / (stopDistancePct / 100) : 0;
  const suggestedLeverage = capital > 0 ? suggestedNotional / capital : 0;

  const streaks = [3, 5, 8, 10];
  const stressTable: ConsecutiveLossRow[] = streaks.map((streak) => {
    const rem1 = Math.pow(1 - 0.01, streak) * 100;
    const rem2 = Math.pow(1 - 0.02, streak) * 100;
    const remPlan = Math.pow(1 - planRiskPct / 100, streak) * 100;
    const recoveryNeededForPlanPct = remPlan > 0 ? (100 / remPlan - 1) * 100 : 999;
    return {
      streak,
      remainingAt1Pct: rem1,
      remainingAt2Pct: rem2,
      remainingAtPlanRisk: remPlan,
      recoveryNeededForPlanPct,
    };
  });

  return {
    fullKellyPct,
    halfKellyPct,
    thirdKellyPct,
    quarterKellyPct,
    rawBreakEvenWinRatePct,
    effectivePayoffRatio,
    effectiveBreakEvenWinRatePct,
    expectancyR,
    stopDistancePct,
    feeDragR,
    planRiskPct,
    planRiskAmount,
    suggestedNotional,
    suggestedLeverage,
    stressTable,
  };
}

export interface PriceLadderLevel {
  id: string;
  label: string;
  price: number;
  distancePct: number;
  kind: "current" | "reference" | "protection" | "theoretical";
  detail?: string;
}

export function buildDemoBotPriceLadder(input: {
  markPrice?: string | null;
  closePrice?: string | null;
  position?: string | null;
  protectionPrice?: string | null;
  protectionSide?: string | null;
  disasterStopRatio?: string | null;
}): PriceLadderLevel[] {
  const mark = input.markPrice ? Number(input.markPrice) : NaN;
  const close = input.closePrice ? Number(input.closePrice) : NaN;
  const anchor = Number.isFinite(mark) && mark > 0 ? mark : Number.isFinite(close) && close > 0 ? close : NaN;
  if (!Number.isFinite(anchor) || anchor <= 0) return [];

  const levels: PriceLadderLevel[] = [];
  const dist = (p: number) => ((p - anchor) / anchor) * 100;

  if (Number.isFinite(mark) && mark > 0) {
    levels.push({
      id: "mark",
      label: "標記價格 (Mark)",
      price: mark,
      distancePct: 0,
      kind: "current",
      detail: "OKX 條件單觸發基準",
    });
  }

  if (Number.isFinite(close) && close > 0 && (!Number.isFinite(mark) || Math.abs(close - mark) / anchor > 0.0001)) {
    levels.push({
      id: "close",
      label: "最新收盤價 (Close)",
      price: close,
      distancePct: dist(close),
      kind: Number.isFinite(mark) ? "reference" : "current",
      detail: "已收盤 K 線價格",
    });
  }

  const posNum = input.position ? Number(input.position) : 0;
  const protPrice = input.protectionPrice ? Number(input.protectionPrice) : NaN;
  if (Number.isFinite(protPrice) && protPrice > 0) {
    levels.push({
      id: "protection",
      label: `OKX 保底停損（${input.protectionSide === "sell" ? "賣平" : "買平"}）`,
      price: protPrice,
      distancePct: dist(protPrice),
      kind: "protection",
      detail: "交易所端已確認條件單",
    });
  } else if (Number.isFinite(posNum) && posNum !== 0 && input.disasterStopRatio) {
    const ratio = Number(input.disasterStopRatio);
    if (Number.isFinite(ratio) && ratio > 0) {
      const theory = posNum > 0 ? anchor * (1 - ratio) : anchor * (1 + ratio);
      levels.push({
        id: "theoretical-stop",
        label: `參考保底位置 (${(ratio * 100).toFixed(1)}%)`,
        price: theory,
        distancePct: dist(theory),
        kind: "theoretical",
        detail: "尚未確認交易所端掛單，僅為比例參考",
      });
    }
  } else if (input.disasterStopRatio) {
    const ratio = Number(input.disasterStopRatio);
    if (Number.isFinite(ratio) && ratio > 0) {
      levels.push({
        id: "band-up",
        label: `空單觸發距離 (+${(ratio * 100).toFixed(1)}%)`,
        price: anchor * (1 + ratio),
        distancePct: ratio * 100,
        kind: "theoretical",
        detail: "空倉參考：若開空後的保底距離",
      });
      levels.push({
        id: "band-down",
        label: `多單觸發距離 (-${(ratio * 100).toFixed(1)}%)`,
        price: anchor * (1 - ratio),
        distancePct: -ratio * 100,
        kind: "theoretical",
        detail: "空倉參考：若開多後的保底距離",
      });
    }
  }

  return levels.sort((a, b) => b.price - a.price);
}

export interface ActivityCalendarDay {
  dateKey: string; // YYYY-MM-DD (UTC+8 Taipei)
  fills: number;
  feesTotal: number;
  events: number;
  alerts: number;
}

export interface ActivityCalendarSummary {
  days: ActivityCalendarDay[];
  activeFillDays: number;
  totalDaysObserved: number;
  totalFills: number;
  totalAlerts: number;
}

const ALERT_EVENT_KINDS = new Set([
  "protection_alert",
  "protection_altered",
  "flatten_failed",
  "kill_switch",
  "hard_kill_switch",
  "soft_latched",
  "protection_left",
  "previous_run_unsettled",
]);

function taipeiDateKey(ms: number): string {
  const shifted = new Date(ms + 8 * 3600 * 1000);
  const y = shifted.getUTCFullYear();
  const m = String(shifted.getUTCMonth() + 1).padStart(2, "0");
  const d = String(shifted.getUTCDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

export function buildDemoBotCalendar(
  fillRows: Array<{ time_ms: number | null; fees: string[] }> | undefined | null,
  events: Array<{ time_ms?: number | null; kind: string }> | undefined | null,
): ActivityCalendarSummary {
  const map = new Map<string, ActivityCalendarDay>();

  const touch = (dateKey: string): ActivityCalendarDay => {
    let entry = map.get(dateKey);
    if (!entry) {
      entry = { dateKey, fills: 0, feesTotal: 0, events: 0, alerts: 0 };
      map.set(dateKey, entry);
    }
    return entry;
  };

  let totalFills = 0;
  let totalAlerts = 0;

  if (Array.isArray(fillRows)) {
    for (const f of fillRows) {
      if (f.time_ms === null || !Number.isFinite(f.time_ms)) continue;
      const entry = touch(taipeiDateKey(f.time_ms));
      entry.fills += 1;
      totalFills += 1;
      for (const feeStr of f.fees ?? []) {
        const fee = Number(feeStr);
        if (Number.isFinite(fee)) entry.feesTotal += Math.abs(fee);
      }
    }
  }

  if (Array.isArray(events)) {
    for (const e of events) {
      if (typeof e.time_ms !== "number" || !Number.isFinite(e.time_ms)) continue;
      const entry = touch(taipeiDateKey(e.time_ms));
      entry.events += 1;
      if (ALERT_EVENT_KINDS.has(e.kind)) {
        entry.alerts += 1;
        totalAlerts += 1;
      }
    }
  }

  const days = [...map.values()].sort((a, b) => b.dateKey.localeCompare(a.dateKey));
  const activeFillDays = days.filter((d) => d.fills > 0).length;

  return {
    days,
    activeFillDays,
    totalDaysObserved: days.length,
    totalFills,
    totalAlerts,
  };
}
