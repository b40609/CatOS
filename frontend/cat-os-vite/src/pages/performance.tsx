import { createFileRoute } from "@tanstack/react-router";
import { useEffect, useMemo, useState } from "react";
import {
  CalendarDays,
  ChevronLeft,
  ChevronRight,
  Clock,
  Info,
  TrendingDown,
} from "lucide-react";
import { AppShell, PageHead } from "@/components/catos/shell";
import { PortfolioDashboardProvider, usePortfolioDashboard } from "@/state/dashboardData";
import { useCatStore } from "@/state/catStore";
import { StateAdapter } from "@/state/stateAdapter";
import {
  INSTANCE_STATE_LABEL,
  STRATEGY_SHORT_NAME,
  coinOf,
  fmtPct,
  fmtUsdt,
  portfolioEquityCurve,
  portfolioFigures,
} from "@/lib/portfolio-dashboard";
import { toPlotNumber } from "@/lib/format";
import {
  buildDailyPerformance,
  normalizeDemoOrders,
  toTaipeiParts,
  type DailyPerformanceRow,
  type EquitySample,
  type NormalizedOrder,
} from "@/lib/performance-math";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/performance")({
  head: () => ({
    meta: [
      { title: "交易績效 — catOS" },
      { name: "description", content: "catOS 交易績效：損益日曆、月度報酬熱力矩陣、策略歸因與時段表現。" },
    ],
  }),
  component: PerformancePage,
});

const WEEKDAY_LABELS = ["一", "二", "三", "四", "五", "六", "日"];
const SESSION_BUCKETS = ["00-04", "04-08", "08-12", "12-16", "16-20", "20-24"];
const MONTH_LABELS = ["1月", "2月", "3月", "4月", "5月", "6月", "7月", "8月", "9月", "10月", "11月", "12月"];

function pad2(n: number) {
  return String(n).padStart(2, "0");
}

function buildMonthCalendarWeeks(
  year: number,
  month: number,
  dayMap: Map<string, DailyPerformanceRow>
) {
  const firstDayUtc = Date.UTC(year, month - 1, 1);
  const daysInMonth = new Date(Date.UTC(year, month, 0)).getUTCDate();
  const startOffset = (new Date(firstDayUtc).getUTCDay() + 6) % 7;

  const cells: Array<{ dateKey: string | null; day: number | null; row: DailyPerformanceRow | null }> = [];
  for (let i = 0; i < startOffset; i++) {
    cells.push({ dateKey: null, day: null, row: null });
  }
  for (let d = 1; d <= daysInMonth; d++) {
    const key = `${year}-${pad2(month)}-${pad2(d)}`;
    cells.push({ dateKey: key, day: d, row: dayMap.get(key) ?? null });
  }
  while (cells.length % 7 !== 0) {
    cells.push({ dateKey: null, day: null, row: null });
  }

  const weeks: Array<{
    weekIndex: number;
    cells: typeof cells;
    weekPnl: number;
    weekFills: number;
    hasData: boolean;
  }> = [];

  for (let i = 0; i < cells.length; i += 7) {
    const slice = cells.slice(i, i + 7);
    let weekPnl = 0;
    let weekFills = 0;
    let hasData = false;
    for (const c of slice) {
      if (c.row) {
        weekPnl += c.row.dayPnl;
        weekFills += c.row.fillsCount;
        hasData = true;
      }
    }
    weeks.push({
      weekIndex: i / 7 + 1,
      cells: slice,
      weekPnl,
      weekFills,
      hasData,
    });
  }
  return weeks;
}

function PerformanceInner() {
  const pf = usePortfolioDashboard();
  const pfData = pf?.data ?? null;
  const fig = useMemo(() => (pfData ? portfolioFigures(pfData) : null), [pfData]);

  const summary = useCatStore((s) => s.summary);
  const bots = useCatStore((s) => s.bots);
  const events = useCatStore((s) => s.events);

  const [heatMode, setHeatMode] = useState<"pnl" | "fills">("pnl");

  const { samples, orders } = useMemo<{
    samples: EquitySample[];
    orders: NormalizedOrder[];
  }>(() => {
    if (pfData) {
      const pts = portfolioEquityCurve(pfData)
        .map((p) => ({ t: p.time_ms, equity: toPlotNumber(p.equity) }))
        .filter((p) => Number.isFinite(p.t) && Number.isFinite(p.equity));
      if (pts.length > 0 || (pfData.recent_orders?.length ?? 0) > 0) {
        return {
          samples: pts,
          orders: normalizeDemoOrders(pfData.recent_orders ?? []),
        };
      }
    }

    const runId = bots[0]?.current_run_id ?? null;
    const pts = StateAdapter.equityCurve(events, runId)
      .filter(
        (p): p is typeof p & { time_ms: number } =>
          typeof p.time_ms === "number" && Number.isFinite(p.time_ms)
      )
      .map((p) => ({ t: p.time_ms, equity: toPlotNumber(p.equity) }))
      .filter((p) => Number.isFinite(p.t) && Number.isFinite(p.equity));

    const localOrders: NormalizedOrder[] = [];
    for (const ev of events) {
      if (ev.kind !== "fill") continue;
      const ms = ev.synthetic_time_ms ?? ev.wall_time_ms ?? NaN;
      if (!Number.isFinite(ms)) continue;
      const tp = toTaipeiParts(ms);
      const payload = (ev.payload ?? {}) as Record<string, unknown>;
      const fee = toPlotNumber(String(payload.fee ?? "0"));
      localOrders.push({
        id: `ev-${ev.seq ?? ms}`,
        tsMs: ms,
        dateKey: tp.dateKey,
        timeText: tp.timeText,
        instId: String(payload.symbol ?? "LOCAL-SIM"),
        side: String(payload.side ?? "fill"),
        qty: String(payload.qty ?? payload.size ?? "—"),
        avgPx: String(payload.price ?? "—"),
        feeUsdt: Number.isFinite(fee) ? Math.abs(fee) : 0,
        state: "filled",
        reason: "本機模擬成交",
      });
    }
    return { samples: pts, orders: localOrders.sort((a, b) => b.tsMs - a.tsMs) };
  }, [pfData, bots, events]);

  const perf = useMemo(() => buildDailyPerformance(samples, orders), [samples, orders]);

  const dayMap = useMemo(() => {
    const m = new Map<string, DailyPerformanceRow>();
    for (const d of perf.days) m.set(d.dateKey, d);
    return m;
  }, [perf.days]);

  const latestDay = perf.days.length > 0 ? perf.days[perf.days.length - 1] : null;
  const nowTaipei = toTaipeiParts(Date.now());

  const [calYear, setCalYear] = useState<number>(() => latestDay?.year ?? nowTaipei.year);
  const [calMonth, setCalMonth] = useState<number>(() => latestDay?.month ?? nowTaipei.month);
  const [selectedDateKey, setSelectedDateKey] = useState<string | null>(() => latestDay?.dateKey ?? null);

  useEffect(() => {
    if (latestDay) {
      setCalYear(latestDay.year);
      setCalMonth(latestDay.month);
      setSelectedDateKey((prev) => (prev && dayMap.has(prev) ? prev : latestDay.dateKey));
    }
  }, [latestDay?.dateKey, dayMap]);

  const weeks = useMemo(
    () => buildMonthCalendarWeeks(calYear, calMonth, dayMap),
    [calYear, calMonth, dayMap]
  );

  const monthSummary = useMemo(() => {
    const mDays = perf.days.filter((d) => d.year === calYear && d.month === calMonth);
    const pnl = mDays.reduce((a, d) => a + d.dayPnl, 0);
    const openEq = mDays[0]?.openEquity ?? 0;
    const retPct = openEq > 0 ? (pnl / openEq) * 100 : null;
    const wins = mDays.filter((d) => d.dayPnl > 0.01).length;
    const losses = mDays.filter((d) => d.dayPnl < -0.01).length;
    const fills = mDays.reduce((a, d) => a + d.fillsCount, 0);
    return { count: mDays.length, pnl, retPct, wins, losses, fills };
  }, [perf.days, calYear, calMonth]);

  const selectedDay = selectedDateKey ? dayMap.get(selectedDateKey) ?? null : null;

  const shiftMonth = (delta: number) => {
    const d = new Date(Date.UTC(calYear, calMonth - 1 + delta, 1));
    setCalYear(d.getUTCFullYear());
    setCalMonth(d.getUTCMonth() + 1);
  };

  const maxAbsHeat = useMemo(() => {
    let m = 0;
    for (const c of perf.sessionHeatmap) {
      const v = heatMode === "pnl" ? Math.abs(c.pnlDelta) : c.fills;
      if (v > m) m = v;
    }
    return Math.max(m, 1e-6);
  }, [perf.sessionHeatmap, heatMode]);

  const feesTotal = pfData ? fig?.fees ?? null : summary?.fees ? toPlotNumber(summary.fees) : null;
  const fundingTotal = pfData ? fig?.funding ?? null : null;

  const { metrics } = perf;
  const enoughForAnnual = metrics.sampleDays >= metrics.minDaysForAnnualized;

  return (
    <div className="mx-auto w-full max-w-[1640px] space-y-4" data-testid="performance-page">
      <PageHead
        code="PERFORMANCE"
        title="交易績效"
        desc={`${pfData ? pf?.envLabel ?? "OKX 模擬盤" : "本機模擬帳本"} · 台北時區 (UTC+8) · 觀測樣本 ${metrics.sampleDays} 天`}
        right={
          !enoughForAnnual ? (
            <span className="inline-flex items-center gap-1.5 rounded-md border border-white/[0.08] bg-white/[0.03] px-2.5 py-1 text-t1 text-muted-foreground">
              <Info className="size-3.5 shrink-0 text-primary" />
              <span>
                滿 {metrics.minDaysForAnnualized} 個交易日解鎖年化比率（目前 {metrics.sampleDays} 天）
              </span>
            </span>
          ) : undefined
        }
      />

      {/* 1. 量化體檢條（8 格） */}
      <section aria-label="交易績效體檢指標" className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <div className="panel px-4 py-3">
          <div className="text-t1 text-muted-foreground">觀測期淨損益</div>
          <div
            className={cn(
              "num mt-1 text-lg font-semibold",
              metrics.totalPnl === null ? "text-foreground" : metrics.totalPnl >= 0 ? "text-up" : "text-down"
            )}
          >
            {fmtUsdt(metrics.totalPnl, { sign: true }) ?? "—"}
          </div>
          <div className="num mt-0.5 text-t1 text-muted-foreground">
            報酬率 {fmtPct(metrics.totalReturnPct, { sign: true }) ?? "—"}
          </div>
        </div>

        <div className="panel px-4 py-3">
          <div className="text-t1 text-muted-foreground">最大回撤 (MaxDD)</div>
          <div
            className={cn(
              "num mt-1 text-lg font-semibold",
              metrics.maxDrawdownPct !== null && metrics.maxDrawdownPct < 0 ? "text-down" : "text-foreground"
            )}
          >
            {metrics.maxDrawdownPct !== null ? `${metrics.maxDrawdownPct.toFixed(2)}%` : "—"}
          </div>
          <div className="num mt-0.5 text-t1 text-muted-foreground">
            最長水下 {metrics.maxUnderwaterDays} 天
          </div>
        </div>

        <div className="panel px-4 py-3">
          <div className="text-t1 text-muted-foreground">日勝率 (Win Rate)</div>
          <div className="num mt-1 text-lg font-semibold text-foreground">
            {metrics.winRatePct !== null ? `${metrics.winRatePct.toFixed(1)}%` : "—"}
          </div>
          <div className="num mt-0.5 text-t1 text-muted-foreground">
            <span className="text-up">{metrics.winDays} 勝</span> ·{" "}
            <span className="text-down">{metrics.lossDays} 負</span>
            {metrics.flatDays > 0 ? ` · ${metrics.flatDays} 平` : ""}
          </div>
        </div>

        <div className="panel px-4 py-3">
          <div className="text-t1 text-muted-foreground">Profit Factor</div>
          <div className="num mt-1 text-lg font-semibold text-foreground">
            {metrics.profitFactor === null
              ? "—"
              : Number.isFinite(metrics.profitFactor)
              ? metrics.profitFactor.toFixed(2)
              : "∞"}
          </div>
          <div className="num mt-0.5 text-t1 text-muted-foreground">
            平均盈虧比 {metrics.payoffRatio !== null ? `${metrics.payoffRatio.toFixed(2)} : 1` : "—"}
          </div>
        </div>

        <div className="panel px-4 py-3">
          <div className="text-t1 text-muted-foreground">每日期望值 (Expectancy)</div>
          <div
            className={cn(
              "num mt-1 text-lg font-semibold",
              metrics.expectancyUsdt === null
                ? "text-foreground"
                : metrics.expectancyUsdt >= 0
                ? "text-up"
                : "text-down"
            )}
          >
            {fmtUsdt(metrics.expectancyUsdt, { sign: true }) ?? "—"}
          </div>
          <div className="num mt-0.5 text-t1 text-muted-foreground truncate">
            最佳 {fmtUsdt(metrics.bestDay?.dayPnl ?? null, { sign: true, digits: 0 }) ?? "—"} / 最差{" "}
            {fmtUsdt(metrics.worstDay?.dayPnl ?? null, { sign: true, digits: 0 }) ?? "—"}
          </div>
        </div>

        <div className="panel px-4 py-3">
          <div className="text-t1 text-muted-foreground">年化 Sharpe / Sortino</div>
          <div className="num mt-1 text-lg font-semibold text-foreground">
            {enoughForAnnual
              ? `${metrics.sharpeAnnualized?.toFixed(2) ?? "—"} / ${metrics.sortinoAnnualized?.toFixed(2) ?? "—"}`
              : "樣本不足"}
          </div>
          <div className="num mt-0.5 text-t1 text-muted-foreground">
            {enoughForAnnual
              ? `Calmar ${metrics.calmarRatio?.toFixed(2) ?? "—"}`
              : `已累計 ${metrics.sampleDays} / ${metrics.minDaysForAnnualized} 天`}
          </div>
        </div>

        <div className="panel px-4 py-3">
          <div className="text-t1 text-muted-foreground">累計手續費 / 資金費</div>
          <div className="num mt-1 text-lg font-semibold text-foreground">
            {fmtUsdt(feesTotal) ?? "—"}
          </div>
          <div className="num mt-0.5 text-t1 text-muted-foreground">
            資金費淨額 {fmtUsdt(fundingTotal, { sign: true }) ?? "—"}
          </div>
        </div>

        <div className="panel px-4 py-3">
          <div className="text-t1 text-muted-foreground">觀測期委託執行</div>
          <div className="num mt-1 text-lg font-semibold text-foreground">
            {pfData && fig?.ordersCount !== null && fig?.ordersCount !== undefined
              ? `${fig.ordersCount} 筆`
              : `${metrics.totalFills} 筆`}
          </div>
          <div className="num mt-0.5 text-t1 text-muted-foreground">
            近期明細已載入 {orders.length} 筆
          </div>
        </div>
      </section>

      {/* 2. 月曆式損益日曆 (左 8) ＋ 單日下鑽明細 (右 4) */}
      <section className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <div className="panel xl:col-span-8 flex flex-col overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.06] px-4 py-3">
            <div className="flex items-center gap-2">
              <CalendarDays className="size-4 text-primary" />
              <h2 className="text-t4 font-semibold text-foreground">損益日曆</h2>
              <span className="num text-t1 text-muted-foreground">
                {calYear} 年 {calMonth} 月
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <div className="num flex items-center gap-2 text-t1">
                <span className="text-muted-foreground">本月合計</span>
                <span
                  className={cn(
                    "font-semibold",
                    monthSummary.count === 0
                      ? "text-muted-foreground"
                      : monthSummary.pnl >= 0
                      ? "text-up"
                      : "text-down"
                  )}
                >
                  {monthSummary.count > 0
                    ? `${fmtUsdt(monthSummary.pnl, { sign: true }) ?? "—"} (${
                        fmtPct(monthSummary.retPct, { sign: true }) ?? "—"
                      })`
                    : "無紀錄"}
                </span>
              </div>

              <div className="inline-flex items-center rounded-lg border border-white/[0.08] p-0.5">
                <button
                  type="button"
                  aria-label="上個月"
                  onClick={() => shiftMonth(-1)}
                  className="grid size-7 place-items-center rounded text-muted-foreground hover:text-foreground cursor-pointer"
                >
                  <ChevronLeft className="size-4" />
                </button>
                <button
                  type="button"
                  onClick={() => {
                    if (latestDay) {
                      setCalYear(latestDay.year);
                      setCalMonth(latestDay.month);
                      setSelectedDateKey(latestDay.dateKey);
                    }
                  }}
                  className="px-2 py-1 text-t1 font-medium text-muted-foreground hover:text-foreground cursor-pointer"
                >
                  最新
                </button>
                <button
                  type="button"
                  aria-label="下個月"
                  onClick={() => shiftMonth(1)}
                  className="grid size-7 place-items-center rounded text-muted-foreground hover:text-foreground cursor-pointer"
                >
                  <ChevronRight className="size-4" />
                </button>
              </div>
            </div>
          </div>

          <div className="p-3 sm:p-4 space-y-1.5">
            <div className="grid grid-cols-7 sm:grid-cols-8 gap-1.5 text-center text-t1 text-muted-foreground">
              {WEEKDAY_LABELS.map((w) => (
                <div key={w} className="py-1 font-medium">
                  週{w}
                </div>
              ))}
              <div className="hidden sm:block py-1 font-medium text-primary">週總結</div>
            </div>

            <div className="space-y-1.5">
              {weeks.map((wk) => (
                <div key={wk.weekIndex} className="grid grid-cols-7 sm:grid-cols-8 gap-1.5">
                  {wk.cells.map((cell, idx) => {
                    if (!cell.dateKey || cell.day === null) {
                      return (
                        <div
                          key={`empty-${wk.weekIndex}-${idx}`}
                          className="min-h-[64px] sm:min-h-[76px] rounded-lg bg-white/[0.015]"
                        />
                      );
                    }
                    const row = cell.row;
                    const isSelected = selectedDateKey === cell.dateKey;
                    const isPos = row ? row.dayPnl >= 0 : false;

                    return (
                      <button
                        key={cell.dateKey}
                        type="button"
                        data-date-key={cell.dateKey}
                        disabled={!row}
                        onClick={() => row && setSelectedDateKey(cell.dateKey)}
                        className={cn(
                          "flex min-h-[64px] sm:min-h-[76px] flex-col justify-between rounded-lg border p-1.5 sm:p-2 text-left transition-colors",
                          row ? "cursor-pointer hover:brightness-110" : "cursor-default opacity-55",
                          !row
                            ? "border-white/[0.06] bg-white/[0.02]"
                            : isPos
                            ? "border-up/30 bg-up/10"
                            : "border-down/30 bg-down/10",
                          isSelected && "ring-1 ring-primary border-primary"
                        )}
                      >
                        <div className="flex items-center justify-between gap-1 w-full">
                          <span className="num text-t1 text-muted-foreground">{cell.day}</span>
                          {row && row.fillsCount > 0 && (
                            <span className="hidden sm:inline-block num rounded bg-black/35 px-1 text-t1 text-muted-foreground whitespace-nowrap">
                              {row.fillsCount}筆
                            </span>
                          )}
                        </div>

                        {row ? (
                          <div className="num leading-tight min-w-0">
                            <div
                              className={cn(
                                "hidden sm:block text-t2 font-semibold truncate",
                                isPos ? "text-up" : "text-down"
                              )}
                            >
                              {fmtUsdt(row.dayPnl, { sign: true, digits: 0 })}
                            </div>
                            <div
                              className={cn(
                                "sm:hidden text-t1 font-semibold whitespace-nowrap",
                                isPos ? "text-up" : "text-down"
                              )}
                            >
                              {row.dayPnl >= 0 ? "+" : "-"}
                              {Math.abs(Math.round(row.dayPnl))}
                            </div>
                            <div className="hidden sm:block text-t1 text-muted-foreground truncate">
                              {fmtPct(row.dayReturnPct, { sign: true, digits: 2 })}
                            </div>
                          </div>
                        ) : (
                          <div className="num text-t1 text-muted-foreground/30">—</div>
                        )}
                      </button>
                    );
                  })}

                  <div
                    className={cn(
                      "hidden sm:flex min-h-[76px] flex-col justify-between rounded-lg border border-white/[0.07] p-2",
                      wk.hasData ? "bg-primary/[0.05]" : "bg-white/[0.015]"
                    )}
                  >
                    <span className="text-t1 text-muted-foreground">W{wk.weekIndex}</span>
                    {wk.hasData ? (
                      <div className="num leading-tight">
                        <div
                          className={cn(
                            "text-t2 font-semibold truncate",
                            wk.weekPnl >= 0 ? "text-up" : "text-down"
                          )}
                        >
                          {fmtUsdt(wk.weekPnl, { sign: true, digits: 0 })}
                        </div>
                        <div className="text-t1 text-muted-foreground">{wk.weekFills} 筆</div>
                      </div>
                    ) : (
                      <span className="num text-t1 text-muted-foreground/30">—</span>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>

        {/* 單日下鑽明細卡 */}
        <div className="panel xl:col-span-4 flex flex-col overflow-hidden">
          <div className="flex items-center justify-between gap-2 border-b border-white/[0.06] px-4 py-3">
            <h2 className="text-t4 font-semibold text-foreground">
              {selectedDay ? `${selectedDay.dateKey} 單日明細` : "單日下鑽明細"}
            </h2>
            {selectedDay && (
              <span
                className={cn(
                  "num rounded px-2 py-0.5 text-t1 font-semibold",
                  selectedDay.dayPnl >= 0 ? "bg-up/14 text-up" : "bg-down/14 text-down"
                )}
              >
                {fmtUsdt(selectedDay.dayPnl, { sign: true })} ({fmtPct(selectedDay.dayReturnPct, { sign: true })})
              </span>
            )}
          </div>

          {selectedDay ? (
            <div className="flex flex-1 flex-col min-h-0 p-4 space-y-4">
              <div className="grid grid-cols-2 gap-2.5 text-t1 num">
                <div className="rounded-lg border border-white/[0.07] bg-white/[0.025] p-2.5">
                  <div className="text-muted-foreground">開盤 → 收盤權益</div>
                  <div className="mt-1 text-t2 text-foreground">
                    {fmtUsdt(selectedDay.openEquity, { digits: 0 })} →{" "}
                    {fmtUsdt(selectedDay.closeEquity, { digits: 0 })}
                  </div>
                </div>
                <div className="rounded-lg border border-white/[0.07] bg-white/[0.025] p-2.5">
                  <div className="text-muted-foreground">日內高 / 低點</div>
                  <div className="mt-1 text-t2 text-foreground">
                    {fmtUsdt(selectedDay.highEquity, { digits: 0 })} /{" "}
                    {fmtUsdt(selectedDay.lowEquity, { digits: 0 })}
                  </div>
                </div>
                <div className="rounded-lg border border-white/[0.07] bg-white/[0.025] p-2.5">
                  <div className="text-muted-foreground">當日成交 / 手續費</div>
                  <div className="mt-1 text-t2 text-foreground">
                    {selectedDay.fillsCount} 筆 · {fmtUsdt(selectedDay.feesUsdt)}
                  </div>
                </div>
                <div className="rounded-lg border border-white/[0.07] bg-white/[0.025] p-2.5">
                  <div className="text-muted-foreground">收盤水下回撤</div>
                  <div className={cn("mt-1 text-t2", selectedDay.drawdownPct < 0 ? "text-down" : "text-up")}>
                    {selectedDay.drawdownPct.toFixed(2)}%
                  </div>
                </div>
              </div>

              <div className="flex flex-1 flex-col min-h-0">
                <div className="mb-2 flex items-center justify-between text-t1 text-muted-foreground">
                  <span>當日成交流水</span>
                  <span className="num">{selectedDay.orders.length} 筆</span>
                </div>
                <div
                  tabIndex={0}
                  aria-label="當日成交流水"
                  className="max-h-[300px] flex-1 space-y-1.5 overflow-y-auto custom-scrollbar pr-1 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-primary/60 rounded"
                >
                  {selectedDay.orders.length === 0 ? (
                    <div className="rounded-lg py-8 text-center text-t2 text-muted-foreground">
                      當日無委託異動（純持倉浮動損益）
                    </div>
                  ) : (
                    selectedDay.orders.map((ord) => {
                      const isBuy =
                        ord.side.toLowerCase().includes("buy") || ord.side.toLowerCase().includes("long");
                      return (
                        <div
                          key={ord.id}
                          className="flex items-center justify-between gap-2 rounded-lg border border-white/[0.07] bg-white/[0.025] px-3 py-2 text-t1"
                        >
                          <div className="min-w-0">
                            <div className="flex items-center gap-1.5">
                              <span
                                className={cn(
                                  "num rounded px-1 py-0.5 font-semibold",
                                  isBuy ? "bg-up/14 text-up" : "bg-down/14 text-down"
                                )}
                              >
                                {isBuy ? "BUY" : "SELL"}
                              </span>
                              <span className="font-medium text-foreground truncate">{coinOf(ord.instId)}</span>
                              <span className="num text-muted-foreground">{ord.timeText}</span>
                            </div>
                            <div className="mt-0.5 text-muted-foreground truncate">{ord.reason || ord.state}</div>
                          </div>
                          <div className="num text-right shrink-0">
                            <div className="text-foreground">
                              {ord.qty} @ {ord.avgPx || "—"}
                            </div>
                            <div className="text-muted-foreground">費 {fmtUsdt(ord.feeUsdt)}</div>
                          </div>
                        </div>
                      );
                    })
                  )}
                </div>
              </div>
            </div>
          ) : (
            <div className="grid flex-1 place-items-center p-8 text-center text-t2 text-muted-foreground">
              點擊左側日曆任一有數據的交易日，即可下鑽檢視當日權益區間與逐筆成交紀錄。
            </div>
          )}
        </div>
      </section>

      {/* 3. Bot 策略歸因對比表 */}
      {pfData && pfData.instances.length > 0 && (
        <section className="panel overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.06] px-4 py-3">
            <h2 className="text-t4 font-semibold text-foreground">Bot 策略績效歸因對比</h2>
            <span className="text-t1 text-muted-foreground">帳本累計損益對照歷史回測基線</span>
          </div>
          <div className="overflow-x-auto custom-scrollbar">
            <table className="w-full min-w-[680px] text-left text-t2">
              <thead>
                <tr className="border-b border-white/[0.06] text-t1 text-muted-foreground">
                  <th className="px-4 py-2.5 font-medium">策略名稱</th>
                  <th className="px-3 py-2.5 font-medium">代碼</th>
                  <th className="px-3 py-2.5 font-medium">狀態</th>
                  <th className="px-3 py-2.5 font-medium text-right">資金配比 / 倍率</th>
                  <th className="px-3 py-2.5 font-medium text-right">近期調倉次數</th>
                  <th className="px-3 py-2.5 font-medium text-right">帳本累計損益</th>
                  <th className="px-4 py-2.5 font-medium text-right">回測基線 (CAGR / MDD / Sharpe)</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/[0.05]">
                {pfData.instances.map((inst) => {
                  const pnl = toPlotNumber(inst.pnl_usdt);
                  const hc = inst.history_card;
                  return (
                    <tr key={inst.strategy_id} className="hover:bg-white/[0.02] transition-colors">
                      <td className="px-4 py-3 font-medium text-foreground">
                        {STRATEGY_SHORT_NAME[inst.strategy_id] ?? inst.label}
                      </td>
                      <td className="px-3 py-3 font-mono text-t1 text-muted-foreground">{inst.strategy_id}</td>
                      <td className="px-3 py-3">
                        <span
                          className={cn(
                            "inline-flex rounded px-1.5 py-0.5 text-t1 font-medium",
                            inst.state === "running"
                              ? "bg-up/14 text-up"
                              : "bg-white/[0.07] text-muted-foreground"
                          )}
                        >
                          {INSTANCE_STATE_LABEL[inst.state] ?? inst.state}
                        </span>
                      </td>
                      <td className="px-3 py-3 text-right num text-foreground">
                        {inst.alloc_pct}% · {inst.multiplier}x
                      </td>
                      <td className="px-3 py-3 text-right num text-muted-foreground">{inst.runs.length} 次</td>
                      <td
                        className={cn(
                          "px-3 py-3 text-right num font-semibold",
                          !Number.isFinite(pnl) || pnl === 0
                            ? "text-foreground"
                            : pnl > 0
                            ? "text-up"
                            : "text-down"
                        )}
                      >
                        {Number.isFinite(pnl) ? fmtUsdt(pnl, { sign: true }) : "—"}
                      </td>
                      <td
                        className="px-4 py-3 text-right num text-t1 text-muted-foreground whitespace-nowrap"
                        title={hc?.cagr_4y ?? undefined}
                      >
                        {hc
                          ? `${(hc.cagr_4y ?? "—").split(/[（(]/)[0].trim()} / ${hc.mdd ?? "—"} / ${hc.sharpe ?? "—"}`
                          : "—"}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* 4. 月度報酬熱力矩陣 + Top-5 最糟回撤 ｜ 時段熱力圖 */}
      <section className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <div className="xl:col-span-7 space-y-4">
          <div className="panel overflow-hidden">
            <div className="flex items-center justify-between border-b border-white/[0.06] px-4 py-3">
              <h2 className="text-t4 font-semibold text-foreground">月度報酬熱力矩陣</h2>
              <span className="text-t1 text-muted-foreground">單位：%（台北日曆月）</span>
            </div>
            <div className="overflow-x-auto custom-scrollbar p-3">
              {perf.monthlyGrid.length === 0 ? (
                <p className="py-6 text-center text-t2 text-muted-foreground">尚無月度權益資料</p>
              ) : (
                <table className="w-full min-w-[620px] text-center text-t1 num">
                  <thead>
                    <tr className="text-muted-foreground">
                      <th className="py-1.5 px-2 text-left font-medium">年份</th>
                      {MONTH_LABELS.map((m) => (
                        <th key={m} className="py-1.5 px-1 font-medium">
                          {m}
                        </th>
                      ))}
                      <th className="py-1.5 px-2 font-medium text-primary">YTD</th>
                    </tr>
                  </thead>
                  <tbody>
                    {perf.monthlyGrid.map((row) => (
                      <tr key={row.year} className="border-t border-white/[0.06]">
                        <td className="py-2 px-2 text-left font-semibold text-foreground">{row.year}</td>
                        {row.months.map((val, idx) => {
                          if (val === null) {
                            return (
                              <td key={idx} className="py-2 px-1 text-muted-foreground/30">
                                —
                              </td>
                            );
                          }
                          return (
                            <td key={idx} className="p-1">
                              <div
                                className={cn(
                                  "rounded py-1 font-medium",
                                  val >= 0 ? "bg-up/18 text-up" : "bg-down/18 text-down"
                                )}
                              >
                                {val >= 0 ? "+" : ""}
                                {val.toFixed(2)}%
                              </div>
                            </td>
                          );
                        })}
                        <td
                          className={cn(
                            "py-2 px-2 font-semibold",
                            row.ytdPct === null
                              ? "text-muted-foreground"
                              : row.ytdPct >= 0
                              ? "text-up"
                              : "text-down"
                          )}
                        >
                          {fmtPct(row.ytdPct, { sign: true }) ?? "—"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </div>

          <div className="panel overflow-hidden">
            <div className="flex items-center justify-between border-b border-white/[0.06] px-4 py-3">
              <div className="flex items-center gap-2">
                <TrendingDown className="size-4 text-down" />
                <h2 className="text-t4 font-semibold text-foreground">Top-5 最糟回撤紀錄</h2>
              </div>
              <span className="text-t1 text-muted-foreground">高頻權益波峰至谷底</span>
            </div>
            <div className="overflow-x-auto custom-scrollbar">
              {perf.drawdowns.length === 0 ? (
                <p className="py-6 text-center text-t2 text-muted-foreground">觀測期尚無顯著回撤區間</p>
              ) : (
                <table className="w-full min-w-[520px] text-left text-t2 num">
                  <thead>
                    <tr className="border-b border-white/[0.06] text-t1 text-muted-foreground">
                      <th className="px-4 py-2 font-medium">#</th>
                      <th className="px-3 py-2 font-medium">波峰日</th>
                      <th className="px-3 py-2 font-medium">谷底日</th>
                      <th className="px-3 py-2 font-medium">恢復日</th>
                      <th className="px-3 py-2 font-medium text-right">最大深度</th>
                      <th className="px-4 py-2 font-medium text-right">持續</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-white/[0.05]">
                    {perf.drawdowns.map((dd) => (
                      <tr key={`${dd.rank}-${dd.peakDate}-${dd.troughDate}`}>
                        <td className="px-4 py-2.5 text-muted-foreground">{dd.rank}</td>
                        <td className="px-3 py-2.5 text-foreground">{dd.peakDate}</td>
                        <td className="px-3 py-2.5 text-foreground">{dd.troughDate}</td>
                        <td className="px-3 py-2.5">
                          {dd.recoveryDate ? (
                            <span className="text-muted-foreground">{dd.recoveryDate}</span>
                          ) : (
                            <span className="rounded bg-down/14 px-1.5 py-0.5 text-t1 text-down">水下中</span>
                          )}
                        </td>
                        <td className="px-3 py-2.5 text-right font-semibold text-down">
                          {dd.depthPct.toFixed(2)}%
                        </td>
                        <td className="px-4 py-2.5 text-right text-muted-foreground">{dd.durationDays} 天</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </div>
        </div>

        {/* 時段熱力圖 */}
        <div className="panel xl:col-span-5 flex flex-col overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.06] px-4 py-3">
            <div className="flex items-center gap-2">
              <Clock className="size-4 text-primary" />
              <h2 className="text-t4 font-semibold text-foreground">時段熱力圖 (UTC+8)</h2>
            </div>
            <div className="inline-flex rounded-lg border border-white/[0.08] p-0.5 text-t1">
              <button
                type="button"
                onClick={() => setHeatMode("pnl")}
                className={cn(
                  "rounded px-2 py-0.5 cursor-pointer transition-colors",
                  heatMode === "pnl"
                    ? "bg-primary/18 text-primary font-semibold"
                    : "text-muted-foreground hover:text-foreground"
                )}
              >
                損益變化
              </button>
              <button
                type="button"
                onClick={() => setHeatMode("fills")}
                className={cn(
                  "rounded px-2 py-0.5 cursor-pointer transition-colors",
                  heatMode === "fills"
                    ? "bg-primary/18 text-primary font-semibold"
                    : "text-muted-foreground hover:text-foreground"
                )}
              >
                調倉活躍度
              </button>
            </div>
          </div>

          <div className="flex flex-1 flex-col justify-between p-4 space-y-3">
            <div className="grid grid-cols-7 gap-1.5 text-center text-t1 num">
              <div />
              {SESSION_BUCKETS.map((b) => (
                <div key={b} className="text-muted-foreground py-1">
                  {b}
                </div>
              ))}

              {WEEKDAY_LABELS.map((wLabel, wIdx) => (
                <div key={wLabel} className="contents">
                  <div className="flex items-center justify-center text-muted-foreground font-medium">
                    週{wLabel}
                  </div>
                  {SESSION_BUCKETS.map((bLabel, bIdx) => {
                    const cell = perf.sessionHeatmap.find(
                      (c) => c.weekday === wIdx && c.bucket === bIdx
                    );
                    const hasVal =
                      cell && (heatMode === "pnl" ? cell.samples > 0 : cell.fills > 0);
                    const intensity = !cell
                      ? 0
                      : heatMode === "pnl"
                      ? Math.min(1, Math.abs(cell.pnlDelta) / maxAbsHeat)
                      : Math.min(1, cell.fills / maxAbsHeat);

                    return (
                      <div
                        key={`${wIdx}-${bIdx}`}
                        title={
                          cell
                            ? `週${wLabel} ${bLabel}｜損益 ${fmtUsdt(cell.pnlDelta, { sign: true }) ?? "$0"}｜委託 ${cell.fills} 筆`
                            : undefined
                        }
                        className={cn(
                          "flex h-10 items-center justify-center rounded-md border border-white/[0.07] text-t1 transition-colors",
                          !hasVal || !cell
                            ? "bg-white/[0.02] text-muted-foreground/35"
                            : heatMode === "pnl"
                            ? cell.pnlDelta >= 0
                              ? intensity > 0.5
                                ? "bg-up/30 text-foreground font-medium"
                                : "bg-up/15 text-foreground"
                              : intensity > 0.5
                              ? "bg-down/30 text-foreground font-medium"
                              : "bg-down/15 text-foreground"
                            : intensity > 0.5
                            ? "bg-primary/35 text-foreground font-medium"
                            : "bg-primary/15 text-foreground"
                        )}
                      >
                        {!hasVal || !cell
                          ? "·"
                          : heatMode === "pnl"
                          ? fmtUsdt(cell.pnlDelta, { sign: true, digits: 0 })
                          : `${cell.fills}`}
                      </div>
                    );
                  })}
                </div>
              ))}
            </div>

            <div className="flex items-center justify-between border-t border-white/[0.06] pt-2 text-t1 text-muted-foreground">
              <span>08-16 亞洲盤 · 16-20 歐盤 · 20-04 美盤</span>
              <span>滑過格塊看完整數值</span>
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}

export function PerformancePage() {
  return (
    <PortfolioDashboardProvider>
      <AppShell>
        <PerformanceInner />
      </AppShell>
    </PortfolioDashboardProvider>
  );
}

export default PerformancePage;
