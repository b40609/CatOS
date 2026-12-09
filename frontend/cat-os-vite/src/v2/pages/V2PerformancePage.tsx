import { useEffect, useMemo, useState } from "react";
import {
  ArrowLeft,
  CalendarDays,
  ChevronLeft,
  ChevronRight,
  Clock,
  Info,
  TrendingDown,
} from "lucide-react";
import { useRouter } from "@/lib/router";
import { useCatStore } from "@/state/catStore";
import { StateAdapter } from "@/state/stateAdapter";
import { usePortfolioDashboard } from "@/state/dashboardData";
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
import { useV2ThemeStore } from "@/v2/store/v2ThemeStore";
import { useV2WorkspaceStore } from "@/v2/store/v2WorkspaceStore";
import { useV2BotRosterStore } from "@/v2/store/v2BotRosterStore";
import { BotAvatarBadge } from "@/v2/components/BotAvatarBadge";
import { V2EnvDataScope } from "@/v2/components/V2EnvDataScope";
import { V2Tooltip } from "@/v2/components/V2Tooltip";
import {
  buildDailyPerformance,
  normalizeDemoOrders,
  toTaipeiParts,
  type DailyPerformanceRow,
  type EquitySample,
  type NormalizedOrder,
} from "@/v2/lib/v2PerformanceMath";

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
  // 0=Mon .. 6=Sun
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
  const { navigate } = useRouter();
  const pf = usePortfolioDashboard();
  const pfData = pf?.data ?? null;
  const fig = useMemo(() => (pfData ? portfolioFigures(pfData) : null), [pfData]);

  const summary = useCatStore((s) => s.summary);
  const bots = useCatStore((s) => s.bots);
  const events = useCatStore((s) => s.events);
  const rosterBots = useV2BotRosterStore((s) => s.bots);
  const isZh = useV2ThemeStore((s) => s.config.language) !== "en";
  const masked = useV2WorkspaceStore((s) => s.privacyMasked);
  const colorConvention = useV2ThemeStore((s) => s.config.colorConvention);
  const maskUsdt = (val: string | null | undefined) => (masked ? "••••" : val ?? "—");
  const fmtMobileDayPnl = (pnl: number) => {
    if (masked) return "••";
    const sign = pnl >= 0 ? "+" : "-";
    const abs = Math.abs(pnl);
    if (abs >= 10000) return `${sign}${(abs / 1000).toFixed(0)}k`;
    if (abs >= 1000) return `${sign}${(abs / 1000).toFixed(1)}k`;
    return `${sign}${Math.round(abs)}`;
  };
  const isTw = colorConvention === "tw";
  const upRgb = isTw ? "240, 90, 103" : "36, 201, 139";
  const downRgb = isTw ? "36, 201, 139" : "240, 90, 103";
  const upTintText = isTw ? "#F3A3AC" : "#8EE4BC";
  const downTintText = isTw ? "#8EE4BC" : "#F3A3AC";

  const [heatMode, setHeatMode] = useState<"pnl" | "fills">("pnl");

  // 1. 統一轉出真實權益樣本與真實委託流水（絕不造假）
  const { samples, orders } = useMemo<{
    samples: EquitySample[];
    orders: NormalizedOrder[];
  }>(() => {
    if (pf) {
      if (!pfData) return { samples: [], orders: [] };
      const pts = portfolioEquityCurve(pfData)
        .map((p) => ({ t: p.time_ms, equity: toPlotNumber(p.equity) }))
        .filter((p) => Number.isFinite(p.t) && Number.isFinite(p.equity));
      return {
        samples: pts,
        orders: normalizeDemoOrders(pfData.recent_orders ?? []),
      };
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
  }, [pf, pfData, bots, events]);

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

  // 切換環境或資料首次載入時，自動對焦至最新有資料的年月與日期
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

  const botByStrategy = useMemo(() => {
    const m = new Map<string, (typeof rosterBots)[number]>();
    for (const b of rosterBots) {
      if (b.strategyId) m.set(b.strategyId, b);
    }
    return m;
  }, [rosterBots]);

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

  const feesTotal = pf ? fig?.fees ?? null : summary?.fees ? toPlotNumber(summary.fees) : null;
  const fundingTotal = pf ? fig?.funding ?? null : null;

  const { metrics } = perf;
  const enoughForAnnual = metrics.sampleDays >= metrics.minDaysForAnnualized;

  return (
    <div
      data-testid="v2-performance-page"
      className="v2-scroll h-full w-full overflow-y-auto px-4 py-4 sm:px-6 sm:py-5"
    >
      <div className="mx-auto max-w-[1680px] space-y-5">
        {/* 頂部頁首 */}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3 min-w-0">
            <button
              type="button"
              onClick={() => navigate("/")}
              className="inline-flex shrink-0 whitespace-nowrap items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-t2 text-muted-foreground hover:text-foreground transition-colors cursor-pointer"
              style={{
                background: "var(--v2-surface)",
                border: "1px solid var(--v2-border)",
              }}
            >
              <ArrowLeft className="size-3.5 shrink-0" />
              <span>
                {isZh ? (
                  <>
                    <span className="hidden sm:inline">返回帳戶</span>總覽
                  </>
                ) : (
                  "Overview"
                )}
              </span>
            </button>
            <div className="min-w-0">
              <h1 className="text-t5 font-semibold tracking-tight text-foreground truncate">
                {isZh ? "交易績效" : "Performance & PnL Calendar"}
              </h1>
              <p className="text-t1 text-muted-foreground">
                {pf ? pf.envLabel : "本機模擬帳本"} · 台北時區 (UTC+8) · 觀測樣本{" "}
                <span className="v2-num text-foreground">{metrics.sampleDays}</span> 天
              </p>
            </div>
          </div>

          {!enoughForAnnual && (
            <div
              className="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-t1 text-muted-foreground"
              style={{
                background: "var(--v2-surface)",
                border: "1px solid var(--v2-border)",
              }}
            >
              <Info className="size-3.5 shrink-0" style={{ color: "var(--v2-accent)" }} />
              <span>
                累積滿 {metrics.minDaysForAnnualized} 個交易日後自動解鎖年化 Sharpe / Sortino / Calmar（目前{" "}
                {metrics.sampleDays} 天，不虛構推估）
              </span>
            </div>
          )}
        </div>

        {/* 1. 機構級量化體檢條（QuantStats 標準 8 格） */}
        <section aria-label="機構級量化體檢指標" className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          {/* 1. 區間累計損益 */}
          <div className="v2-card px-4 py-3">
            <div className="text-t1 text-muted-foreground">觀測期淨損益</div>
            <div
              className="v2-num mt-1 text-t5 font-semibold"
              style={{
                color:
                  metrics.totalPnl === null
                    ? "var(--v2-fg)"
                    : metrics.totalPnl >= 0
                    ? "var(--v2-up)"
                    : "var(--v2-down)",
              }}
            >
              {maskUsdt(fmtUsdt(metrics.totalPnl, { sign: true }))}
            </div>
            <div className="mt-0.5 text-t1 text-muted-foreground">
              報酬率 <span className="v2-num">{fmtPct(metrics.totalReturnPct, { sign: true }) ?? "—"}</span>
            </div>
          </div>

          {/* 2. 最大回撤 */}
          <div className="v2-card px-4 py-3">
            <div className="text-t1 text-muted-foreground">最大回撤 (MaxDD)</div>
            <div
              className="v2-num mt-1 text-t5 font-semibold"
              style={{
                color:
                  metrics.maxDrawdownPct !== null && metrics.maxDrawdownPct < 0
                    ? "var(--v2-down)"
                    : "var(--v2-fg)",
              }}
            >
              {metrics.maxDrawdownPct !== null ? `${metrics.maxDrawdownPct.toFixed(2)}%` : "—"}
            </div>
            <div className="mt-0.5 text-t1 text-muted-foreground">
              最長水下 <span className="v2-num">{metrics.maxUnderwaterDays}</span> 天
            </div>
          </div>

          {/* 3. 日勝率 */}
          <div className="v2-card px-4 py-3">
            <div className="text-t1 text-muted-foreground">日勝率 (Win Rate)</div>
            <div className="v2-num mt-1 text-t5 font-semibold text-foreground">
              {metrics.winRatePct !== null ? `${metrics.winRatePct.toFixed(1)}%` : "—"}
            </div>
            <div className="mt-0.5 text-t1 text-muted-foreground">
              <span style={{ color: "var(--v2-up)" }}>
                <span className="v2-num">{metrics.winDays}</span> 勝
              </span>{" "}
              ·{" "}
              <span style={{ color: "var(--v2-down)" }}>
                <span className="v2-num">{metrics.lossDays}</span> 負
              </span>
              {metrics.flatDays > 0 ? (
                <>
                  {" "}
                  · <span className="v2-num">{metrics.flatDays}</span> 平
                </>
              ) : null}
            </div>
          </div>

          {/* 4. 盈虧比 Profit Factor */}
          <div className="v2-card px-4 py-3">
            <div className="text-t1 text-muted-foreground">Profit Factor</div>
            <div className="v2-num mt-1 text-t5 font-semibold text-foreground">
              {metrics.profitFactor === null
                ? "—"
                : Number.isFinite(metrics.profitFactor)
                ? metrics.profitFactor.toFixed(2)
                : "∞"}
            </div>
            <div className="mt-0.5 text-t1 text-muted-foreground">
              平均盈虧比{" "}
              <span className="v2-num">
                {metrics.payoffRatio !== null ? `${metrics.payoffRatio.toFixed(2)} : 1` : "—"}
              </span>
            </div>
          </div>

          {/* 5. 每日期望值 */}
          <div className="v2-card px-4 py-3">
            <div className="text-t1 text-muted-foreground">每日期望值 (Expectancy)</div>
            <div
              className="v2-num mt-1 text-t5 font-semibold"
              style={{
                color:
                  metrics.expectancyUsdt === null
                    ? "var(--v2-fg)"
                    : metrics.expectancyUsdt >= 0
                    ? "var(--v2-up)"
                    : "var(--v2-down)",
              }}
            >
              {maskUsdt(fmtUsdt(metrics.expectancyUsdt, { sign: true }))}
            </div>
            <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-t1 text-muted-foreground leading-snug">
              <span className="whitespace-nowrap">
                最佳 <span className="v2-num">{maskUsdt(fmtUsdt(metrics.bestDay?.dayPnl ?? null, { sign: true, digits: 0 }))}</span>
              </span>
              <span className="whitespace-nowrap">
                最差 <span className="v2-num">{maskUsdt(fmtUsdt(metrics.worstDay?.dayPnl ?? null, { sign: true, digits: 0 }))}</span>
              </span>
            </div>
          </div>

          {/* 6. 年化 Sharpe / Sortino */}
          <div className="v2-card px-4 py-3">
            <div className="text-t1 text-muted-foreground">年化 Sharpe / Sortino</div>
            <div className={`mt-1 text-t5 font-semibold text-foreground ${enoughForAnnual ? "v2-num" : ""}`}>
              {enoughForAnnual
                ? `${metrics.sharpeAnnualized?.toFixed(2) ?? "—"} / ${
                    metrics.sortinoAnnualized?.toFixed(2) ?? "—"
                  }`
                : "樣本不足"}
            </div>
            <div className="mt-0.5 text-t1 text-muted-foreground">
              {enoughForAnnual ? (
                <>
                  Calmar <span className="v2-num">{metrics.calmarRatio?.toFixed(2) ?? "—"}</span>
                </>
              ) : (
                <>
                  已累計 <span className="v2-num">{metrics.sampleDays} / {metrics.minDaysForAnnualized}</span> 天
                </>
              )}
            </div>
          </div>

          {/* 7. 手續費與資金費 */}
          <div className="v2-card px-4 py-3">
            <div className="text-t1 text-muted-foreground">累計手續費 / 資金費</div>
            <div className="v2-num mt-1 text-t5 font-semibold text-foreground">
              {maskUsdt(fmtUsdt(feesTotal))}
            </div>
            <div className="mt-0.5 text-t1 text-muted-foreground">
              資金費淨額 <span className="v2-num">{maskUsdt(fmtUsdt(fundingTotal, { sign: true }))}</span>
            </div>
          </div>

          {/* 8. 執行成交筆數 */}
          <div className="v2-card px-4 py-3">
            <div className="text-t1 text-muted-foreground">觀測期委託執行</div>
            <div className="mt-1 text-t5 font-semibold text-foreground">
              <span className="v2-num">
                {pf && fig?.ordersCount !== null && fig?.ordersCount !== undefined
                  ? fig.ordersCount
                  : metrics.totalFills}
              </span>{" "}
              筆
            </div>
            <div className="mt-0.5 text-t1 text-muted-foreground">
              近期明細已載入 <span className="v2-num">{orders.length}</span> 筆
            </div>
          </div>
        </section>

        {/* 2. 主角：月曆式損益日曆 (左 8) ＋ 點擊單日下鑽明細 (右 4) */}
        <section className="grid grid-cols-1 gap-4 xl:grid-cols-12">
          {/* 損益日曆 */}
          <div className="v2-card xl:col-span-8 flex flex-col overflow-hidden">
            <div
              className="flex flex-wrap items-center justify-between gap-2 px-4 py-3"
              style={{ borderBottom: "1px solid var(--v2-border)" }}
            >
              <div className="flex items-center gap-2">
                <CalendarDays className="size-4" style={{ color: "var(--v2-accent)" }} />
                <h2 className="text-t4 font-semibold text-foreground">月曆式損益日曆</h2>
                <span className="text-t1 text-muted-foreground">
                  <span className="v2-num">{calYear}</span> 年 <span className="v2-num">{calMonth}</span> 月
                </span>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <div className="flex items-center gap-2 text-t1">
                  <span className="text-muted-foreground">本月合計</span>
                  <span
                    className={`font-semibold ${monthSummary.count > 0 ? "v2-num" : ""}`}
                    style={{
                      color:
                        monthSummary.count === 0
                          ? "var(--v2-muted)"
                          : monthSummary.pnl >= 0
                          ? "var(--v2-up)"
                          : "var(--v2-down)",
                    }}
                  >
                    {monthSummary.count > 0
                      ? `${maskUsdt(fmtUsdt(monthSummary.pnl, { sign: true }))} (${
                          fmtPct(monthSummary.retPct, { sign: true }) ?? "—"
                        })`
                      : "無紀錄"}
                  </span>
                </div>

                <div
                  className="inline-flex items-center rounded-lg p-0.5"
                  style={{ border: "1px solid var(--v2-border)" }}
                >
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

            {/* 日曆格子區：桌機 8 欄（一～日 + 週總結）；手機 7 欄防橫向溢出 */}
            <div className="p-3 sm:p-4 space-y-1.5">
              <div className="grid grid-cols-7 sm:grid-cols-8 gap-1.5 text-center text-t1 text-muted-foreground">
                {WEEKDAY_LABELS.map((w) => (
                  <div key={w} className="py-1 font-medium">
                    週{w}
                  </div>
                ))}
                <div className="hidden sm:block py-1 font-medium" style={{ color: "var(--v2-accent)" }}>
                  週總結
                </div>
              </div>

              <div className="space-y-1.5">
                {weeks.map((wk) => (
                  <div key={wk.weekIndex} className="grid grid-cols-7 sm:grid-cols-8 gap-1.5">
                    {wk.cells.map((cell, idx) => {
                      if (!cell.dateKey || cell.day === null) {
                        return (
                          <div
                            key={`empty-${wk.weekIndex}-${idx}`}
                            className="min-h-[68px] sm:min-h-[78px] rounded-lg"
                            style={{ background: "rgba(244,236,220,0.015)" }}
                          />
                        );
                      }
                      const row = cell.row;
                      const isSelected = selectedDateKey === cell.dateKey;
                      const isPos = row ? row.dayPnl >= 0 : false;
                      const bg = !row
                        ? "rgba(244,236,220,0.025)"
                        : isPos
                        ? `rgba(${upRgb}, 0.11)`
                        : `rgba(${downRgb}, 0.12)`;
                      const border = isSelected
                        ? "1px solid var(--v2-accent)"
                        : !row
                        ? "1px solid var(--v2-border)"
                        : isPos
                        ? `1px solid rgba(${upRgb}, 0.28)`
                        : `1px solid rgba(${downRgb}, 0.28)`;

                      return (
                        <button
                          key={cell.dateKey}
                          type="button"
                          data-date-key={cell.dateKey}
                          disabled={!row}
                          onClick={() => row && setSelectedDateKey(cell.dateKey)}
                          className={`flex min-h-[68px] sm:min-h-[78px] flex-col justify-between rounded-lg p-1.5 sm:p-2 text-left transition-colors ${
                            row ? "cursor-pointer hover:brightness-110" : "cursor-default opacity-60"
                          }`}
                          style={{ background: bg, border }}
                        >
                          <div className="flex items-center justify-between gap-1 w-full">
                            <span className="v2-num text-t1 text-muted-foreground">{cell.day}</span>
                            {row && row.fillsCount > 0 && (
                              <span
                                className="hidden sm:inline-block rounded px-1 text-t1 whitespace-nowrap"
                                style={{
                                  background: "rgba(0,0,0,0.35)",
                                  color: "var(--v2-muted)",
                                }}
                              >
                                <span className="v2-num">{row.fillsCount}</span>筆
                              </span>
                            )}
                          </div>

                          {row ? (
                            <div className="v2-num leading-tight min-w-0">
                              <div
                                className="hidden sm:block text-t2 font-semibold truncate"
                                style={{ color: isPos ? "var(--v2-up)" : "var(--v2-down)" }}
                              >
                                {maskUsdt(fmtUsdt(row.dayPnl, { sign: true, digits: 0 }))}
                              </div>
                              <div
                                className="sm:hidden text-t1 font-semibold whitespace-nowrap truncate"
                                style={{ color: isPos ? "var(--v2-up)" : "var(--v2-down)" }}
                              >
                                {fmtMobileDayPnl(row.dayPnl)}
                              </div>
                              <div className="hidden sm:block text-t1 text-muted-foreground truncate">
                                {fmtPct(row.dayReturnPct, { sign: true, digits: 2 })}
                              </div>
                            </div>
                          ) : (
                            <div className="v2-num text-t1 text-muted-foreground/30">—</div>
                          )}
                        </button>
                      );
                    })}

                    {/* 桌機第 8 欄：週總結 */}
                    <div
                      className="hidden sm:flex min-h-[78px] flex-col justify-between rounded-lg p-2"
                      style={{
                        background: wk.hasData ? "rgba(200, 169, 110, 0.05)" : "rgba(244,236,220,0.015)",
                        border: "1px solid var(--v2-border)",
                      }}
                    >
                      <span className="text-t1 text-muted-foreground">W{wk.weekIndex}</span>
                      {wk.hasData ? (
                        <div className="leading-tight">
                          <div
                            className="v2-num text-t2 font-semibold truncate"
                            style={{
                              color: wk.weekPnl >= 0 ? "var(--v2-up)" : "var(--v2-down)",
                            }}
                          >
                            {maskUsdt(fmtUsdt(wk.weekPnl, { sign: true, digits: 0 }))}
                          </div>
                          <div className="text-t1 text-muted-foreground">
                            <span className="v2-num">{wk.weekFills}</span> 筆
                          </div>
                        </div>
                      ) : (
                        <span className="v2-num text-t1 text-muted-foreground/30">—</span>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>

          {/* 單日下鑽明細卡 */}
          <div className="v2-card xl:col-span-4 flex flex-col overflow-hidden">
            <div
              className="flex items-center justify-between gap-2 px-4 py-3"
              style={{ borderBottom: "1px solid var(--v2-border)" }}
            >
              <h2 className="text-t4 font-semibold text-foreground">
                {selectedDay ? `${selectedDay.dateKey} 單日明細` : "單日下鑽明細"}
              </h2>
              {selectedDay && (
                <span
                  className="v2-num rounded px-2 py-0.5 text-t1 font-semibold"
                  style={{
                    background:
                      selectedDay.dayPnl >= 0
                        ? "var(--v2-up-soft)"
                        : "var(--v2-down-soft)",
                    color: selectedDay.dayPnl >= 0 ? "var(--v2-up)" : "var(--v2-down)",
                  }}
                >
                  {maskUsdt(fmtUsdt(selectedDay.dayPnl, { sign: true }))} (
                  {fmtPct(selectedDay.dayReturnPct, { sign: true })})
                </span>
              )}
            </div>

            {selectedDay ? (
              <div className="flex flex-1 flex-col min-h-0 p-4 space-y-4">
                <div className="grid grid-cols-2 gap-2.5 text-t1">
                  <div
                    className="rounded-lg p-2.5"
                    style={{ background: "rgba(244,236,220,0.03)", border: "1px solid var(--v2-border)" }}
                  >
                    <div className="text-muted-foreground">開盤 → 收盤權益</div>
                    <div className="v2-num mt-1 text-t2 text-foreground">
                      {maskUsdt(fmtUsdt(selectedDay.openEquity, { digits: 0 }))} →{" "}
                      {maskUsdt(fmtUsdt(selectedDay.closeEquity, { digits: 0 }))}
                    </div>
                  </div>
                  <div
                    className="rounded-lg p-2.5"
                    style={{ background: "rgba(244,236,220,0.03)", border: "1px solid var(--v2-border)" }}
                  >
                    <div className="text-muted-foreground">日內高 / 低點</div>
                    <div className="v2-num mt-1 text-t2 text-foreground">
                      {maskUsdt(fmtUsdt(selectedDay.highEquity, { digits: 0 }))} /{" "}
                      {maskUsdt(fmtUsdt(selectedDay.lowEquity, { digits: 0 }))}
                    </div>
                  </div>
                  <div
                    className="rounded-lg p-2.5"
                    style={{ background: "rgba(244,236,220,0.03)", border: "1px solid var(--v2-border)" }}
                  >
                    <div className="text-muted-foreground">當日成交 / 手續費</div>
                    <div className="mt-1 text-t2 text-foreground">
                      <span className="v2-num">{selectedDay.fillsCount}</span> 筆 ·{" "}
                      <span className="v2-num">{maskUsdt(fmtUsdt(selectedDay.feesUsdt))}</span>
                    </div>
                  </div>
                  <div
                    className="rounded-lg p-2.5"
                    style={{ background: "rgba(244,236,220,0.03)", border: "1px solid var(--v2-border)" }}
                  >
                    <div className="text-muted-foreground">收盤水下回撤</div>
                    <div
                      className="v2-num mt-1 text-t2"
                      style={{
                        color: selectedDay.drawdownPct < 0 ? "var(--v2-down)" : "var(--v2-up)",
                      }}
                    >
                      {selectedDay.drawdownPct.toFixed(2)}%
                    </div>
                  </div>
                </div>

                <div className="flex flex-1 flex-col min-h-0">
                  <div className="mb-2 flex items-center justify-between text-t1 text-muted-foreground">
                    <span>當日委託與成交流水</span>
                    <span><span className="v2-num">{selectedDay.orders.length}</span> 筆</span>
                  </div>
                  <div className="v2-scroll max-h-[300px] flex-1 space-y-1.5 overflow-y-auto pr-1">
                    {selectedDay.orders.length === 0 ? (
                      <div className="rounded-lg py-8 text-center text-t2 text-muted-foreground">
                        當日無委託異動（純持倉浮動損益）
                      </div>
                    ) : (
                      selectedDay.orders.map((ord) => {
                        const isBuy = ord.side.toLowerCase().includes("buy") || ord.side.toLowerCase().includes("long");
                        return (
                          <div
                            key={ord.id}
                            className="flex items-center justify-between gap-2 rounded-lg px-3 py-2 text-t1"
                            style={{
                              background: "rgba(244,236,220,0.025)",
                              border: "1px solid var(--v2-border)",
                            }}
                          >
                            <div className="min-w-0">
                              <div className="flex items-center gap-1.5">
                                <span
                                  className="v2-num rounded px-1 py-0.5 font-semibold"
                                  style={{
                                    background: isBuy
                                      ? "var(--v2-up-soft)"
                                      : "var(--v2-down-soft)",
                                    color: isBuy ? "var(--v2-up)" : "var(--v2-down)",
                                  }}
                                >
                                  {isBuy ? "BUY" : "SELL"}
                                </span>
                                <span className="font-medium text-foreground truncate">
                                  {coinOf(ord.instId)}
                                </span>
                                <span className="v2-num text-muted-foreground">{ord.timeText}</span>
                              </div>
                              <div className="mt-0.5 text-muted-foreground truncate">
                                {ord.reason || ord.state}
                              </div>
                            </div>
                            <div className="text-right shrink-0">
                              <div className="v2-num text-foreground">
                                {ord.qty} @ {ord.avgPx || "—"}
                              </div>
                              <div className="text-muted-foreground">
                                費 <span className="v2-num">{maskUsdt(fmtUsdt(ord.feeUsdt))}</span>
                              </div>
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

        {/* 3. Bot 交易員歸因對比表 */}
        {pfData && pfData.instances.length > 0 && (
          <section className="v2-card overflow-hidden">
            <div
              className="flex flex-wrap items-center justify-between gap-2 px-4 py-3"
              style={{ borderBottom: "1px solid var(--v2-border)" }}
            >
              <h2 className="text-t4 font-semibold text-foreground">Bot 交易員績效歸因對比</h2>
              <span className="text-t1 text-muted-foreground">
                實盤帳本累計損益對照歷史回測基線
              </span>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[680px] text-left text-t2">
                <thead>
                  <tr
                    className="text-t1 text-muted-foreground"
                    style={{ borderBottom: "1px solid var(--v2-border)" }}
                  >
                    <th className="px-4 py-2.5 font-medium">Bot 交易員</th>
                    <th className="px-3 py-2.5 font-medium">配置策略</th>
                    <th className="px-3 py-2.5 font-medium">狀態</th>
                    <th className="px-3 py-2.5 font-medium text-right">資金配比 / 倍率</th>
                    <th className="px-3 py-2.5 font-medium text-right">近期調倉次數</th>
                    <th className="px-3 py-2.5 font-medium text-right">帳本累計損益</th>
                    <th className="px-4 py-2.5 font-medium text-right">回測基線 (CAGR / MDD / Sharpe)</th>
                  </tr>
                </thead>
                <tbody>
                  {pfData.instances.map((inst) => {
                    const bot = botByStrategy.get(inst.strategy_id);
                    const pnl = toPlotNumber(inst.pnl_usdt);
                    const hc = inst.history_card;
                    return (
                      <tr
                        key={inst.strategy_id}
                        style={{ borderBottom: "1px solid var(--v2-border)" }}
                        className="hover:bg-white/[0.02] transition-colors"
                      >
                        <td className="px-4 py-3">
                          <div className="flex items-center gap-2.5">
                            <BotAvatarBadge
                              icon={bot?.icon ?? "compass"}
                              color={bot?.color ?? "#C8A96E"}
                              size="sm"
                            />
                            <div className="min-w-0">
                              <div className="font-medium text-foreground truncate">
                                {bot?.name ?? STRATEGY_SHORT_NAME[inst.strategy_id] ?? inst.label}
                              </div>
                              <div className="text-t1 text-muted-foreground truncate">
                                {bot?.role ?? inst.strategy_id}
                              </div>
                            </div>
                          </div>
                        </td>
                        <td className="px-3 py-3 text-muted-foreground">
                          {STRATEGY_SHORT_NAME[inst.strategy_id] ?? inst.label}
                        </td>
                        <td className="px-3 py-3">
                          <span
                            className="inline-flex rounded px-1.5 py-0.5 text-t1 font-medium"
                            style={{
                              background:
                                inst.state === "running"
                                  ? "rgba(36, 201, 139, 0.14)"
                                  : "rgba(244, 236, 220, 0.08)",
                              color:
                                inst.state === "running" ? "var(--ok)" : "var(--v2-muted)",
                            }}
                          >
                            {INSTANCE_STATE_LABEL[inst.state] ?? inst.state}
                          </span>
                        </td>
                        <td className="px-3 py-3 text-right v2-num text-foreground">
                          {inst.alloc_pct}% · {inst.multiplier}x
                        </td>
                        <td className="px-3 py-3 text-right text-muted-foreground">
                          <span className="v2-num">{inst.runs.length}</span> 次
                        </td>
                        <td
                          className="px-3 py-3 text-right v2-num font-semibold"
                          style={{
                            color:
                              !Number.isFinite(pnl) || pnl === 0
                                ? "var(--v2-fg)"
                                : pnl > 0
                                ? "var(--v2-up)"
                                : "var(--v2-down)",
                          }}
                        >
                          {Number.isFinite(pnl) ? maskUsdt(fmtUsdt(pnl, { sign: true })) : "—"}
                        </td>
                        <td className="px-4 py-3 text-right v2-num text-t1 text-muted-foreground whitespace-nowrap">
                          <V2Tooltip label={hc?.cagr_4y ?? ""} disabled={!hc?.cagr_4y} side="top">
                            <span>
                              {hc
                                ? `${(hc.cagr_4y ?? "—").split(/[（(]/)[0].trim()} / ${hc.mdd ?? "—"} / ${hc.sharpe ?? "—"}`
                                : "—"}
                            </span>
                          </V2Tooltip>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>
        )}

        {/* 4. 雙欄深度體檢：月度報酬熱力矩陣 + Top-5 最糟回撤 ｜ 時段熱力圖 */}
        <section className="grid grid-cols-1 gap-4 xl:grid-cols-12">
          {/* 左 7 欄：月度報酬熱力矩陣 ＋ Top-5 最糟回撤 */}
          <div className="xl:col-span-7 space-y-4">
            {/* 月度報酬矩陣 */}
            <div className="v2-card overflow-hidden">
              <div
                className="flex items-center justify-between px-4 py-3"
                style={{ borderBottom: "1px solid var(--v2-border)" }}
              >
                <h2 className="text-t4 font-semibold text-foreground">月度報酬熱力矩陣</h2>
                <span className="text-t1 text-muted-foreground">單位：%（依台北日曆月）</span>
              </div>
              <div className="overflow-x-auto p-3">
                {perf.monthlyGrid.length === 0 ? (
                  <p className="py-6 text-center text-t2 text-muted-foreground">尚無月度權益資料</p>
                ) : (
                  <table className="w-full min-w-[620px] text-center text-t1">
                    <thead>
                      <tr className="text-muted-foreground">
                        <th className="py-1.5 px-2 text-left font-medium">年份</th>
                        {MONTH_LABELS.map((m) => (
                          <th key={m} className="py-1.5 px-1 font-medium">
                            {m}
                          </th>
                        ))}
                        <th className="py-1.5 px-2 font-medium" style={{ color: "var(--v2-accent)" }}>
                          YTD
                        </th>
                      </tr>
                    </thead>
                    <tbody className="v2-num">
                      {perf.monthlyGrid.map((row) => (
                        <tr key={row.year} style={{ borderTop: "1px solid var(--v2-border)" }}>
                          <td className="py-2 px-2 text-left font-semibold text-foreground">
                            {row.year}
                          </td>
                          {row.months.map((val, idx) => {
                            if (val === null) {
                              return (
                                <td key={idx} className="py-2 px-1 text-muted-foreground/30">
                                  —
                                </td>
                              );
                            }
                            const alpha = Math.min(0.45, Math.max(0.08, Math.abs(val) / 8));
                            const bg =
                              val >= 0
                                ? `rgba(${upRgb}, ${alpha.toFixed(2)})`
                                : `rgba(${downRgb}, ${alpha.toFixed(2)})`;
                            return (
                              <td key={idx} className="p-1">
                                <div
                                  className="rounded py-1 font-medium"
                                  style={{
                                    background: bg,
                                    color: val >= 0 ? upTintText : downTintText,
                                  }}
                                >
                                  {val >= 0 ? "+" : ""}
                                  {val.toFixed(2)}%
                                </div>
                              </td>
                            );
                          })}
                          <td
                            className="py-2 px-2 font-semibold"
                            style={{
                              color:
                                row.ytdPct === null
                                  ? "var(--v2-muted)"
                                  : row.ytdPct >= 0
                                  ? "var(--v2-up)"
                                  : "var(--v2-down)",
                            }}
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

            {/* Top-5 最糟回撤表 */}
            <div className="v2-card overflow-hidden">
              <div
                className="flex items-center justify-between px-4 py-3"
                style={{ borderBottom: "1px solid var(--v2-border)" }}
              >
                <div className="flex items-center gap-2">
                  <TrendingDown className="size-4" style={{ color: "var(--v2-down)" }} />
                  <h2 className="text-t4 font-semibold text-foreground">Top-5 最糟回撤紀錄</h2>
                </div>
                <span className="text-t1 text-muted-foreground">高頻權益波峰至谷底</span>
              </div>
              <div className="overflow-x-auto">
                {perf.drawdowns.length === 0 ? (
                  <p className="py-6 text-center text-t2 text-muted-foreground">
                    觀測期尚無顯著回撤區間
                  </p>
                ) : (
                  <table className="w-full min-w-[520px] text-left text-t2">
                    <thead>
                      <tr
                        className="text-t1 text-muted-foreground"
                        style={{ borderBottom: "1px solid var(--v2-border)" }}
                      >
                        <th className="px-4 py-2 font-medium">#</th>
                        <th className="px-3 py-2 font-medium">波峰日</th>
                        <th className="px-3 py-2 font-medium">谷底日</th>
                        <th className="px-3 py-2 font-medium">恢復日</th>
                        <th className="px-3 py-2 font-medium text-right">最大深度</th>
                        <th className="px-4 py-2 font-medium text-right">持續</th>
                      </tr>
                    </thead>
                    <tbody>
                      {perf.drawdowns.map((dd) => (
                        <tr
                          key={`${dd.rank}-${dd.peakDate}-${dd.troughDate}`}
                          style={{ borderBottom: "1px solid var(--v2-border)" }}
                        >
                          <td className="v2-num px-4 py-2.5 text-muted-foreground">{dd.rank}</td>
                          <td className="v2-num px-3 py-2.5 text-foreground">{dd.peakDate}</td>
                          <td className="v2-num px-3 py-2.5 text-foreground">{dd.troughDate}</td>
                          <td className="px-3 py-2.5">
                            {dd.recoveryDate ? (
                              <span className="v2-num text-muted-foreground">{dd.recoveryDate}</span>
                            ) : (
                              <span
                                className="rounded px-1.5 py-0.5 text-t1"
                                style={{
                                  background: "var(--v2-down-soft)",
                                  color: "var(--v2-down)",
                                }}
                              >
                                水下中
                              </span>
                            )}
                          </td>
                          <td
                            className="v2-num px-3 py-2.5 text-right font-semibold"
                            style={{ color: "var(--v2-down)" }}
                          >
                            {dd.depthPct.toFixed(2)}%
                          </td>
                          <td className="px-4 py-2.5 text-right text-muted-foreground">
                            <span className="v2-num">{dd.durationDays}</span> 天
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            </div>
          </div>

          {/* 右 5 欄：時段熱力圖（星期 × 台北 4H 區段） */}
          <div className="v2-card xl:col-span-5 flex flex-col overflow-hidden">
            <div
              className="flex flex-wrap items-center justify-between gap-2 px-4 py-3"
              style={{ borderBottom: "1px solid var(--v2-border)" }}
            >
              <div className="flex items-center gap-2">
                <Clock className="size-4" style={{ color: "var(--v2-accent)" }} />
                <h2 className="text-t4 font-semibold text-foreground">時段熱力圖 (UTC+8)</h2>
              </div>
              <div className="v2-seg" role="tablist" aria-label="時段熱力圖模式">
                <button
                  type="button"
                  role="tab"
                  aria-selected={heatMode === "pnl"}
                  data-active={heatMode === "pnl"}
                  onClick={() => setHeatMode("pnl")}
                  className="v2-seg-btn"
                >
                  損益變化
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={heatMode === "fills"}
                  data-active={heatMode === "fills"}
                  onClick={() => setHeatMode("fills")}
                  className="v2-seg-btn"
                >
                  調倉活躍度
                </button>
              </div>
            </div>

            <div className="flex flex-1 flex-col justify-between p-4 space-y-3">
              <div className="grid grid-cols-7 gap-1.5 text-center text-t1">
                <div />
                {SESSION_BUCKETS.map((b) => (
                  <div key={b} className="v2-num text-muted-foreground py-1">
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

                      let bg = "rgba(244,236,220,0.025)";
                      if (hasVal && cell) {
                        if (heatMode === "pnl") {
                          const alpha = (0.1 + intensity * 0.45).toFixed(2);
                          bg =
                            cell.pnlDelta >= 0
                              ? `rgba(${upRgb}, ${alpha})`
                              : `rgba(${downRgb}, ${alpha})`;
                        } else {
                          const alpha = (0.14 + intensity * 0.5).toFixed(2);
                          bg = `rgba(200, 169, 110, ${alpha})`;
                        }
                      }

                      return (
                        <V2Tooltip
                          key={`${wIdx}-${bIdx}`}
                          label={cell ? `週${wLabel} ${bLabel}` : ""}
                          desc={
                            cell
                              ? `損益 ${maskUsdt(fmtUsdt(cell.pnlDelta, { sign: true }) ?? "$0")} · 委託 ${cell.fills} 筆`
                              : undefined
                          }
                          disabled={!cell}
                          side="top"
                        >
                          <div
                            className="v2-num flex h-10 items-center justify-center rounded-md text-t1 transition-colors"
                            style={{
                              background: bg,
                              border: "1px solid var(--v2-border)",
                              color: hasVal ? "var(--v2-fg)" : "var(--v2-dim)",
                            }}
                          >
                            {!hasVal || !cell
                              ? "·"
                              : heatMode === "pnl"
                              ? maskUsdt(fmtUsdt(cell.pnlDelta, { sign: true, digits: 0 }))
                              : `${cell.fills}`}
                          </div>
                        </V2Tooltip>
                      );
                    })}
                  </div>
                ))}
              </div>

              <div className="flex items-center justify-between text-t1 text-muted-foreground pt-2" style={{ borderTop: "1px solid var(--v2-border)" }}>
                <span>08-16 亞洲盤 · 16-20 歐盤 · 20-04 美盤</span>
              </div>
            </div>
          </div>
        </section>
      </div>
    </div>
  );
}

export function V2PerformancePage() {
  return (
    <V2EnvDataScope>
      <PerformanceInner />
    </V2EnvDataScope>
  );
}

export default V2PerformancePage;
