import { useMemo, useState } from "react";
import {
  ResponsiveContainer,
  AreaChart,
  Area,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid,
} from "recharts";
import { TrendingUp, AlertTriangle, Calendar, CandlestickChart, HelpCircle, X } from "lucide-react";
import { cn } from "@/lib/utils";
import { formatDateTime, formatDecimal, formatDrawdownPct } from "@/lib/format";
import { computeMonthlyReturns } from "@/lib/analytics-math";
import { StrategyKlineChart } from "@/components/catos/strategy-kline-chart";
import type { TradeItem } from "@/adapters/research-api-adapter";
import { V2Tooltip } from "@/v2/components/V2Tooltip";

// Real curve interfaces and empty state support

export interface BacktestUnderwaterChartProps {
  equityCurve?: { time_ms: number; equity: string }[];
  drawdownCurve?: { time_ms: number; drawdown_pct: string }[];
  trades?: TradeItem[];
  initialEquity?: string;
  symbolLabel?: string;
  currentEquity?: string;
  returnPct?: string;
  maxDrawdownPct?: string;
  dataNotice?: string;
  sampling?: { total_points: number; returned_points: number };
  loading?: boolean;
}

function heatCellStyle(val: number | null): React.CSSProperties | undefined {
  if (val === null || !Number.isFinite(val)) return undefined;
  const intensity = Math.min(34, Math.max(8, Math.round(Math.abs(val) * 3.2)));
  const colorVar = val >= 0 ? "var(--color-up)" : "var(--color-down)";
  return {
    backgroundColor: `color-mix(in oklab, ${colorVar} ${intensity}%, transparent)`,
  };
}

function fmtPct(v: number | null): string {
  if (v === null || !Number.isFinite(v)) return "--";
  const sign = v > 0 ? "+" : "";
  return `${sign}${v.toFixed(2)}%`;
}

export function BacktestUnderwaterChart({
  equityCurve,
  drawdownCurve,
  trades = [],
  initialEquity,
  symbolLabel,
  currentEquity,
  returnPct,
  maxDrawdownPct,
  dataNotice,
  sampling,
  loading = false,
}: BacktestUnderwaterChartProps = {}) {
  const [activeTab, setActiveTab] = useState<"curve" | "heatmap" | "kline">("curve");
  const [showMethod, setShowMethod] = useState(false);
  const [selectedMonth, setSelectedMonth] = useState<{ year: number; month: number } | null>(null);

  const hasData = Array.isArray(equityCurve) && equityCurve.length > 0;
  const monthly = useMemo(() => computeMonthlyReturns(equityCurve), [equityCurve]);

  // 點擊月報格子鑽取當月逐筆明細（對標 Sentrix /research/returns/cell，前端零延遲計算）
  const monthDrilldown = useMemo(() => {
    if (!selectedMonth || !hasData) return null;
    const { year, month } = selectedMonth;
    const inMonth = (ms: number) => {
      const d = new Date(ms);
      return d.getUTCFullYear() === year && d.getUTCMonth() + 1 === month;
    };
    const pts = equityCurve.filter((p) => inMonth(p.time_ms));
    const monthTrades = trades.filter((t) => inMonth(t.time_ms));
    let peak = -Infinity;
    let maxDd = 0;
    for (const p of pts) {
      const v = parseFloat(p.equity);
      if (!Number.isFinite(v)) continue;
      if (v > peak) peak = v;
      if (peak > 0) {
        const dd = ((peak - v) / peak) * 100;
        if (dd > maxDd) maxDd = dd;
      }
    }
    const row = monthly.rows.find((r) => r.year === year);
    const cell = row?.months.find((m) => m.month === month) ?? null;
    return {
      year,
      month,
      cell,
      startEquity: pts[0]?.equity ?? null,
      endEquity: pts[pts.length - 1]?.equity ?? null,
      maxDdPct: maxDd,
      trades: monthTrades,
    };
  }, [selectedMonth, hasData, equityCurve, trades, monthly.rows]);
  // Multi-day runs label the axis by UTC date; a single day keeps HH:MM.
  const multiDay = hasData && equityCurve[equityCurve.length - 1].time_ms - equityCurve[0].time_ms > 86_400_000;

  // Plot numbers are geometry only; the tooltip shows the original Decimal string.
  const chartData = hasData
    ? equityCurve.map((point, index) => {
        const ddPoint = drawdownCurve && drawdownCurve[index];
        const ddVal = ddPoint ? -Math.abs(parseFloat(ddPoint.drawdown_pct) || 0) : 0;
        const d = new Date(point.time_ms);
        const pad = (n: number) => String(n).padStart(2, '0');
        const timeLabel = isNaN(d.getTime())
          ? `#${index + 1}`
          : multiDay
            ? `${pad(d.getUTCMonth() + 1)}/${pad(d.getUTCDate())}`
            : `${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`;
        return {
          date: timeLabel,
          equity: parseFloat(point.equity) || 0,
          equityText: point.equity,
          dd: ddVal,
        };
      })
    : [];

  const displayEquity = currentEquity || "--";
  const displayReturn = formatDecimal(returnPct, { digits: 2, sign: true, suffix: "%" }, "--");
  const displayMaxDd = formatDrawdownPct(maxDrawdownPct);

  const minDd = chartData.reduce((m, p) => Math.min(m, p.dd), 0);
  const ddDigits = Math.abs(minDd) > 0 && Math.abs(minDd) < 1 ? 2 : 1;
  const formatDdTick = (v: number): string => {
    const eps = ddDigits >= 2 ? 0.005 : 0.05;
    const clean = Math.abs(v) < eps ? 0 : v;
    return `${clean.toFixed(ddDigits)}%`;
  };

  return (
    <div className="rounded-xl border border-border/80 bg-surface/90 overflow-hidden shadow-xs backdrop-blur-md">
      {/* 標頭與模式切換 */}
      <div className="flex items-center justify-between border-b border-border/80 px-3.5 py-2 bg-secondary/30">
        <div className="flex items-center gap-2">
          <TrendingUp className="size-3.5 text-primary" />
          <span className="text-xs font-semibold text-foreground">
            權益與水下回撤
          </span>
          <span className="text-t2 font-mono text-muted-foreground hidden sm:inline">
            · Decimal 核心精確曲線
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-1 bg-background/60 border border-border/60 rounded p-0.5">
          <button
            type="button"
            onClick={() => setActiveTab("curve")}
            className={cn(
              "px-2 py-0.5 text-t2 font-mono rounded transition-colors cursor-pointer",
              activeTab === "curve"
                ? "bg-secondary text-primary font-bold shadow-xs"
                : "text-muted-foreground hover:text-foreground"
            )}
          >
            雙層淨值與回撤曲線
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("heatmap")}
            className={cn(
              "px-2 py-0.5 text-t2 font-mono rounded transition-colors cursor-pointer flex items-center gap-1",
              activeTab === "heatmap"
                ? "bg-secondary text-primary font-bold shadow-xs"
                : "text-muted-foreground hover:text-foreground"
            )}
          >
            <Calendar className="size-3" />
            月度收益熱力矩陣
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("kline")}
            className={cn(
              "px-2 py-0.5 text-t2 font-mono rounded transition-colors cursor-pointer flex items-center gap-1",
              activeTab === "kline"
                ? "bg-secondary text-primary font-bold shadow-xs"
                : "text-muted-foreground hover:text-foreground"
            )}
          >
            <CandlestickChart className="size-3" />
            KLineChart 互動視圖
          </button>
        </div>
      </div>

      {loading ? (
        <div className="p-8 text-center text-xs font-mono text-muted-foreground flex flex-col items-center justify-center gap-2">
          <div className="size-4 rounded-full border-2 border-primary border-t-transparent animate-spin" />
          <span>回測數據計算中 / 載入中...</span>
        </div>
      ) : !hasData ? (
        <div className="p-8 text-center text-xs font-mono text-muted-foreground flex flex-col items-center justify-center gap-1.5">
          <TrendingUp className="size-5 text-muted-foreground/40" />
          <span className="text-foreground font-medium">暫無回測曲線數據</span>
          <span className="text-t3 text-muted-foreground">
            請點擊右上角「發起新回測」或於左側歷史清單選取已完成任務
          </span>
        </div>
      ) : activeTab === "curve" ? (
        <div className="p-3 space-y-2">
          {/* 上半部：累積淨值曲線 (Equity Curve) */}
          <div>
            <div className="flex items-center justify-between text-t3 font-mono text-muted-foreground mb-1">
              <span className="flex items-center gap-1.5">
                <span className="size-2 rounded-full bg-emerald-400" />
                累積帳戶權益 (Cumulative Equity, USDT)
                {dataNotice && (
                  <span className="text-t2 text-amber-400/80 font-normal">
                    · {dataNotice}
                  </span>
                )}
                {sampling && (
                  <V2Tooltip label="每段保留回撤最深的一點；績效數字以全部 K 線計算" side="bottom">
                    <span className="text-t2 font-normal">
                      · 圖表取樣 {sampling.returned_points.toLocaleString()} / {sampling.total_points.toLocaleString()} 點
                    </span>
                  </V2Tooltip>
                )}
              </span>
              <span className="text-up font-bold">當前 {displayEquity} ({displayReturn})</span>
            </div>
            <div className="h-[165px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={chartData} margin={{ top: 5, right: 10, left: -20, bottom: 0 }}>
                  <defs>
                    <linearGradient id="equityGrad" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor="var(--color-up)" stopOpacity={0.35} />
                      <stop offset="95%" stopColor="var(--color-up)" stopOpacity={0.0} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--color-border)" opacity={0.25} />
                  <XAxis dataKey="date" hide />
                  <YAxis domain={["dataMin - 10", "dataMax + 10"]} tick={{ fontSize: 9, fill: "var(--color-muted-foreground)" }}
                         tickFormatter={(v: number) => v.toFixed(0)} />
                  <Tooltip
                    contentStyle={{ backgroundColor: "var(--color-surface)", borderColor: "var(--color-border)", fontSize: "11px", fontFamily: "var(--font-mono)" }}
                    formatter={(_v: number, _name: string, item: { payload?: { equityText?: string } }) =>
                      [formatDecimal(item.payload?.equityText, { prefix: "$", suffix: " USDT" }, "--"), "權益"]}
                  />
                  <Area type="monotone" dataKey="equity" stroke="var(--color-up)" strokeWidth={1.85} fill="url(#equityGrad)" isAnimationActive={false} />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          </div>

          {/* 下半部：水下載回撤曲線 (Underwater Drawdown) */}
          <div className="pt-2 border-t border-white/[0.06]">
            <div className="flex items-center justify-between text-t3 font-mono text-muted-foreground mb-1">
              <span className="flex items-center gap-1.5 text-down">
                <AlertTriangle className="size-3" />
                水下載歷史回撤 (Underwater Drawdown %)
              </span>
              <span className="text-down font-bold">最大回撤 {displayMaxDd}</span>
            </div>
            <div className="h-[92px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={chartData} margin={{ top: 2, right: 10, left: -12, bottom: 0 }}>
                  <defs>
                    <linearGradient id="underwaterGrad" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor="var(--color-down)" stopOpacity={0.0} />
                      <stop offset="95%" stopColor="var(--color-down)" stopOpacity={0.4} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--color-border)" opacity={0.25} />
                  <XAxis dataKey="date" tick={{ fontSize: 9, fill: "var(--color-muted-foreground)" }} />
                  <YAxis domain={["dataMin", 0]} tick={{ fontSize: 9, fill: "var(--color-muted-foreground)" }} tickFormatter={formatDdTick} />
                  <Tooltip
                    contentStyle={{ backgroundColor: "var(--color-surface)", borderColor: "var(--color-border)", fontSize: "11px", fontFamily: "var(--font-mono)" }}
                    formatter={(v: number) => {
                      const clean = Math.abs(v) < 0.005 ? 0 : v;
                      return [`${clean.toFixed(2)}%`, "距峰頂回撤"];
                    }}
                  />
                  <Area type="monotone" dataKey="dd" stroke="var(--color-down)" strokeWidth={1.5} fill="url(#underwaterGrad)" isAnimationActive={false} />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          </div>
        </div>
      ) : activeTab === "heatmap" ? (
        /* 月度收益熱力矩陣 (Monthly Heatmap) */
        <div className="p-3 space-y-2.5" data-testid="monthly-returns-heatmap">
          <div className="flex flex-wrap items-center justify-between gap-2 text-t2 font-mono">
            <div className="flex flex-wrap items-center gap-3 text-muted-foreground">
              <span>
                完整月樣本 <strong className="text-foreground">{monthly.totalCompleteMonths}</strong>
                {monthly.totalIncompleteMonths > 0 && (
                  <span className="ml-1.5 text-t1">（另有 {monthly.totalIncompleteMonths} 個不完整首尾月，以虛線標記且不納入均值）</span>
                )}
              </span>
              {monthly.overallWinRatePct !== null && (
                <span>
                  月收漲率 <strong className="text-up">{monthly.overallWinRatePct.toFixed(1)}%</strong>
                </span>
              )}
              {monthly.overallAvgPct !== null && (
                <span>
                  完整月均報酬{" "}
                  <strong className={monthly.overallAvgPct >= 0 ? "text-up" : "text-down"}>
                    {fmtPct(monthly.overallAvgPct)}
                  </strong>
                </span>
              )}
            </div>
            <button
              type="button"
              onClick={() => setShowMethod((v) => !v)}
              className="inline-flex items-center gap-1 rounded border border-border/70 bg-background/60 px-2 py-0.5 text-t1 text-muted-foreground hover:text-foreground cursor-pointer"
            >
              <HelpCircle className="size-3" />
              <span>{showMethod ? "收合算法" : "怎麼算"}</span>
            </button>
          </div>

          {showMethod && (
            <div className="rounded border border-border/70 bg-background/60 px-3 py-2 text-t2 font-mono text-muted-foreground space-y-1">
              <p>
                公式：單月報酬 % = (月末權益 - 月初基準權益) / 月初基準權益 × 100（以 UTC 日曆月分組，承接上月末權益避免跨月缺口）。
              </p>
              <p>
                樣本篩選：若首月起點晚於該月 3 日或末月終點早於該月 26 日，視為不完整月（虛線邊框），不納入底部平均、中位數與收漲率計算。
              </p>
            </div>
          )}

          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-right font-mono text-t2">
              <thead>
                <tr className="border-b border-border/70 text-t1 text-muted-foreground">
                  <th className="py-1.5 px-2 text-left font-medium">年份</th>
                  {Array.from({ length: 12 }, (_, i) => (
                    <th key={i} className="py-1.5 px-1.5 font-medium whitespace-nowrap">
                      {i + 1}月
                    </th>
                  ))}
                  <th className="py-1.5 px-2 font-semibold text-foreground whitespace-nowrap">全年</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/40">
                {monthly.rows.map((row) => (
                  <tr key={row.year}>
                    <td className="py-1.5 px-2 text-left font-semibold text-foreground">{row.year}</td>
                    {row.months.map((cell) => {
                      const clickable = cell.returnPct !== null;
                      const isSelected =
                        selectedMonth?.year === row.year && selectedMonth?.month === cell.month;
                      return (
                        <td
                          key={cell.month}
                          style={heatCellStyle(cell.returnPct)}
                          onClick={
                            clickable
                              ? () =>
                                  setSelectedMonth((prev) =>
                                    prev?.year === row.year && prev?.month === cell.month
                                      ? null
                                      : { year: row.year, month: cell.month }
                                  )
                              : undefined
                          }
                          title={
                            clickable
                              ? `${row.year}-${String(cell.month).padStart(2, "0")}：${fmtPct(cell.returnPct)}（${cell.points} 點${cell.incomplete ? " · 不完整月" : ""}）· 點擊展開當月明細`
                              : "無資料"
                          }
                          className={cn(
                            "py-1.5 px-1.5 whitespace-nowrap num transition-shadow",
                            clickable && "cursor-pointer hover:ring-1 hover:ring-inset hover:ring-primary/70",
                            isSelected && "ring-2 ring-inset ring-primary",
                            cell.incomplete && "border border-dashed border-border",
                            cell.returnPct === null
                              ? "text-muted-foreground/40"
                              : cell.returnPct >= 0
                                ? "text-up font-medium"
                                : "text-down font-medium",
                          )}
                        >
                          {cell.returnPct === null ? "—" : fmtPct(cell.returnPct)}
                        </td>
                      );
                    })}
                    <td
                      className={cn(
                        "py-1.5 px-2 font-bold whitespace-nowrap num border-l border-border/60",
                        row.ytdPct === null
                          ? "text-muted-foreground/40"
                          : row.ytdPct >= 0
                            ? "text-up"
                            : "text-down",
                      )}
                    >
                      {fmtPct(row.ytdPct)}
                    </td>
                  </tr>
                ))}

                {/* 底部彙總列（排除不完整月份） */}
                <tr className="border-t-2 border-border bg-secondary/20 text-t1">
                  <td className="py-1.5 px-2 text-left text-muted-foreground">平均</td>
                  {monthly.summary.map((s) => (
                    <td
                      key={`avg-${s.month}`}
                      className={cn(
                        "py-1.5 px-1.5 whitespace-nowrap num",
                        s.avgPct === null ? "text-muted-foreground/40" : s.avgPct >= 0 ? "text-up" : "text-down",
                      )}
                    >
                      {s.avgPct === null ? "—" : fmtPct(s.avgPct)}
                    </td>
                  ))}
                  <td className="py-1.5 px-2 border-l border-border/60 text-muted-foreground">
                    {fmtPct(monthly.overallAvgPct)}
                  </td>
                </tr>
                <tr className="bg-secondary/10 text-t1">
                  <td className="py-1.5 px-2 text-left text-muted-foreground">中位</td>
                  {monthly.summary.map((s) => (
                    <td
                      key={`med-${s.month}`}
                      className={cn(
                        "py-1.5 px-1.5 whitespace-nowrap num",
                        s.medianPct === null ? "text-muted-foreground/40" : s.medianPct >= 0 ? "text-up" : "text-down",
                      )}
                    >
                      {s.medianPct === null ? "—" : fmtPct(s.medianPct)}
                    </td>
                  ))}
                  <td className="py-1.5 px-2 border-l border-border/60 text-muted-foreground">—</td>
                </tr>
                <tr className="bg-secondary/10 text-t1">
                  <td className="py-1.5 px-2 text-left text-muted-foreground">收漲率</td>
                  {monthly.summary.map((s) => (
                    <td key={`win-${s.month}`} className="py-1.5 px-1.5 whitespace-nowrap num text-muted-foreground">
                      {s.winRatePct === null ? "—" : `${Math.round(s.winRatePct)}%`}
                    </td>
                  ))}
                  <td className="py-1.5 px-2 border-l border-border/60 text-foreground font-semibold">
                    {monthly.overallWinRatePct === null ? "—" : `${Math.round(monthly.overallWinRatePct)}%`}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          <div className="flex items-center justify-between text-t1 font-sans text-muted-foreground/80">
            <span>點擊任一有數據的月份格子，即可即時展開當月逐筆成交與最大回撤明細。</span>
          </div>

          {/* 選中月份鑽取明細面板（零延遲前端篩選） */}
          {monthDrilldown && (
            <div
              data-testid="monthly-drilldown-panel"
              className="rounded-xl border border-white/[0.08] bg-white/[0.025] p-3 space-y-2.5"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-3 text-t2">
                  <span className="font-sans font-semibold text-foreground">
                    {monthDrilldown.year} 年 {monthDrilldown.month} 月明細
                  </span>
                  {monthDrilldown.cell && (
                    <span
                      className={cn(
                        "font-mono font-semibold tabular-nums",
                        (monthDrilldown.cell.returnPct ?? 0) >= 0 ? "text-up" : "text-down"
                      )}
                    >
                      月報酬 {fmtPct(monthDrilldown.cell.returnPct)}
                    </span>
                  )}
                  <span className="font-mono text-t1 text-muted-foreground tabular-nums">
                    起訖 {formatDecimal(monthDrilldown.startEquity, { prefix: "$" })} →{" "}
                    {formatDecimal(monthDrilldown.endEquity, { prefix: "$" })}
                  </span>
                  <span className="font-mono text-t1 text-down tabular-nums">
                    當月回撤 -{monthDrilldown.maxDdPct.toFixed(2)}%
                  </span>
                </div>
                <button
                  type="button"
                  onClick={() => setSelectedMonth(null)}
                  aria-label="關閉當月明細"
                  className="grid size-6 place-items-center rounded-lg text-muted-foreground hover:bg-white/[0.08] hover:text-foreground cursor-pointer"
                >
                  <X className="size-3.5" />
                </button>
              </div>

              {monthDrilldown.trades.length === 0 ? (
                <p className="font-sans text-t2 text-muted-foreground py-2">
                  該月份無新增成交（持倉浮動損益或空手觀望）。
                </p>
              ) : (
                <div className="overflow-x-auto max-h-44 custom-scrollbar">
                  <table className="w-full text-left text-t2">
                    <thead className="border-b border-white/[0.06] font-sans text-t1 text-muted-foreground">
                      <tr>
                        <th className="py-1.5 px-2 font-medium">時間</th>
                        <th className="py-1.5 px-2 font-medium">方向 / 合約數量</th>
                        <th className="py-1.5 px-2 text-right font-medium">成交價</th>
                        <th className="py-1.5 px-2 text-right font-medium">手續費</th>
                        <th className="py-1.5 px-2 text-right font-medium">已實現 PnL</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-white/[0.04] font-mono tabular-nums">
                      {monthDrilldown.trades.map((tr, i) => {
                        const qtyNum = parseFloat(tr.quantity);
                        const isBuy = qtyNum > 0;
                        const rp = parseFloat(tr.realized_pnl);
                        return (
                          <tr key={`${tr.time_ms}-${i}`} className="hover:bg-white/[0.02]">
                            <td className="py-1.5 px-2 text-muted-foreground whitespace-nowrap">
                              {formatDateTime(tr.time_ms)}
                            </td>
                            <td className="py-1.5 px-2 whitespace-nowrap">
                              <span
                                className={cn(
                                  "rounded-full px-2 py-0.5 font-sans text-t1 font-medium",
                                  isBuy ? "bg-up/14 text-up" : "bg-down/14 text-down"
                                )}
                              >
                                {isBuy ? "買入" : "賣出"} {Math.abs(qtyNum)}
                              </span>
                            </td>
                            <td className="py-1.5 px-2 text-right text-foreground">
                              {formatDecimal(tr.price, { prefix: "$" })}
                            </td>
                            <td className="py-1.5 px-2 text-right text-muted-foreground">
                              {formatDecimal(tr.fee, { prefix: "$", digits: 4 })}
                            </td>
                            <td
                              className={cn(
                                "py-1.5 px-2 text-right font-medium",
                                rp > 0 ? "text-up" : rp < 0 ? "text-down" : "text-muted-foreground"
                              )}
                            >
                              {formatDecimal(tr.realized_pnl, { sign: true, prefix: "$" })}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}
        </div>
      ) : (
        /* KLineChart v10 互動視圖 */
        <StrategyKlineChart
          equityCurve={equityCurve ?? []}
          trades={trades}
          initialEquity={initialEquity}
          symbol={symbolLabel}
        />
      )}
    </div>
  );
}
