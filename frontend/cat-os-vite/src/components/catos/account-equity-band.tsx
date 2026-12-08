import React, { memo, useCallback, useMemo, useRef, useState } from "react";
import { cn } from "@/lib/utils";
import { CardHeaderTitle } from "./card-header-title";
import { V2Tooltip } from "@/v2/components/V2Tooltip";
import { useCatStore } from "@/state/catStore";
import { StateAdapter } from "@/state/stateAdapter";
import { useStableSize } from "@/lib/sidebar-motion";
import {
  formatClock,
  formatDateTime,
  formatDecimal,
  formatRatioPct,
  toPlotNumber,
  toneOf,
  shortId,
} from "@/lib/format";
import { deriveCushionStatus } from "@/lib/status-truth";
import { usePortfolioDashboard } from "@/state/dashboardData";
import {
  TEXT_NOT_FETCHED,
  fmtPct,
  fmtUsdt,
  portfolioEquityCurve,
  portfolioFigures,
} from "@/lib/portfolio-dashboard";

interface AccountEquityBandProps {
  className?: string;
  showHeader?: boolean;
}

const STATE_LABEL: Record<string, string> = {
  starting: "啟動中",
  running: "運行中",
  stopping: "停止中",
  completed: "已完成",
  stopped: "已停止",
  failed: "失敗",
  recovery_required: "待恢復",
};

function formatShortAxisDate(ms: number | null | undefined, multiDay: boolean): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms)) return "不適用";
  if (!multiDay) return formatClock(ms, false);
  const full = formatDateTime(ms); // "MM/DD HH:mm"
  return full.split(" ")[0] || full;
}

function formatLimitPctLabel(pct: number): string {
  const rounded = Math.round(pct * 10) / 10;
  return Number.isInteger(rounded) ? `${rounded}%` : `${rounded.toFixed(1)}%`;
}

function fmtSignedPct(v: number, digits = 2): string {
  if (!Number.isFinite(v)) return "不適用";
  const rounded = Number(v.toFixed(digits));
  if (rounded === 0) return `${(0).toFixed(digits)}%`;
  return `${rounded > 0 ? "+" : ""}${rounded.toFixed(digits)}%`;
}

function fmtDrawdownNum(v: number, digits = 1): string {
  if (!Number.isFinite(v)) return "不適用";
  const rounded = Number(v.toFixed(digits));
  if (rounded === 0) return `${(0).toFixed(digits)}%`;
  return `${rounded.toFixed(digits)}%`;
}

/**
 * 帳戶權益與損益 (AccountEquityBand)
 * 採用定案「方案 1：雙欄髮絲帳本」：
 * - 左欄無嵌套小方盒、無光暈動畫，純 1px 髮絲線排版：
 *   頂部總權益＋右對齊日切損益 → 中段裸尺日損風控安全墊 → 底部 4 行純線帳本
 * - 右欄走勢圖：調亮水平格線與 0% 基準線，頂部顯示真實區間統計（累計／最高／回撤），懸停切回該點明細
 * - 依卡片寬高比自動切換直式堆疊／矮卡緊湊／標準與寬卡雙欄
 */
interface EquityPlotProps {
  curve: Array<{ time_ms: number | null; equity: string }>;
  points: number[];
  isMultiDay: boolean;
  isNarrow: boolean;
  lastValidIdx: number;
  emptyReason: string | null;
}

/**
 * 獨立的 120fps 權益曲線畫布：
 * - 靜態網格、軸標籤與折線經 useMemo 快取，滑鼠移動十字線時完全不重算路徑與父層帳本。
 * - pointerenter 時快取一次 getBoundingClientRect，pointermove 過程零同步 Layout Reflow。
 * - 浮動工具卡使用 transform: translate3d(...) GPU 合成位移，移除昂貴的跟隨式 backdrop-blur。
 */
const EquityInteractivePlot = memo(function EquityInteractivePlot({
  curve,
  points,
  isMultiDay,
  isNarrow,
  lastValidIdx,
  emptyReason,
}: EquityPlotProps) {
  const chartContainerRef = useRef<HTMLDivElement>(null);
  const rectCacheRef = useRef<{ left: number; width: number } | null>(null);
  const rafRef = useRef<number | null>(null);
  const { width: chartWidth, height: chartHeight } = useStableSize(
    chartContainerRef,
    { width: 500, height: 200 },
    2,
  );
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);

  const n = points.length;
  const height = Math.max(68, chartHeight);
  const axisW = chartWidth < 260 ? 42 : isNarrow ? 50 : 58;
  const xAxisH = height < 100 ? 16 : 22;
  const plotW = Math.max(1, chartWidth - axisW);
  const plotH = Math.max(1, height - xAxisH);

  const yBounds = useMemo(() => {
    const pts = points.filter((v) => !Number.isNaN(v));
    let lo = Math.min(0, ...pts);
    let hi = Math.max(0, ...pts);
    const span = hi - lo || 0.01;
    hi += span * 0.16;
    lo -= span * 0.16;
    const raw = (hi - lo) / (plotH < 100 ? 2 : 3);
    const mag = 10 ** Math.floor(Math.log10(raw || 1));
    const stepN = raw / mag;
    const step = (stepN < 1.5 ? 1 : stepN < 3 ? 2 : stepN < 7 ? 5 : 10) * mag;
    const ticks: number[] = [];
    for (let t = Math.ceil(lo / step) * step; t <= hi; t += step) ticks.push(Number(t.toFixed(6)));
    return { lo, hi, ticks };
  }, [points, plotH]);

  const getX = useCallback((k: number) => (n > 1 ? (k / (n - 1)) * plotW : plotW / 2), [n, plotW]);
  const getY = useCallback(
    (v: number) => 8 + ((yBounds.hi - v) / (yBounds.hi - yBounds.lo)) * Math.max(10, plotH - 18),
    [yBounds, plotH],
  );

  const { line, areaPath, xTicks } = useMemo(() => {
    let d = "";
    let pen = false;
    points.forEach((v, k) => {
      if (Number.isNaN(v)) {
        pen = false;
        return;
      }
      d += `${pen ? "L" : "M"}${getX(k).toFixed(1)},${getY(v).toFixed(1)}`;
      pen = true;
    });
    const firstK = points.findIndex((v) => !Number.isNaN(v));
    let area = "";
    if (firstK >= 0 && d) {
      const zeroY = Math.min(plotH - 6, Math.max(6, getY(0)));
      area = `${d}L${getX(n - 1).toFixed(1)},${zeroY.toFixed(1)}L${getX(firstK).toFixed(1)},${zeroY.toFixed(1)}Z`;
    }
    const fractions = plotW < 240 ? [0, 1] : plotW < 420 ? [0, 0.5, 1] : [0, 0.25, 0.5, 0.75, 1];
    const xt = n === 0 ? [] : [...new Set(fractions.map((f) => Math.round(f * (n - 1))))];
    return { line: d, areaPath: area, xTicks: xt };
  }, [points, n, plotW, plotH, getX, getY]);

  // 靜態背景層 memo：十字線移動時完全跳過所有格線、標籤與折線的 React reconciliation
  const staticSvgLayer = useMemo(
    () => (
      <>
        <defs>
          <linearGradient id="v0EqGradReact2" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="var(--primary)" stopOpacity={0.26} />
            <stop offset="85%" stopColor="var(--primary)" stopOpacity={0.03} />
            <stop offset="100%" stopColor="var(--primary)" stopOpacity={0.0} />
          </linearGradient>
        </defs>

        {yBounds.ticks.map((t) => (
          <g key={t}>
            <line
              x1={0}
              x2={plotW}
              y1={getY(t)}
              y2={getY(t)}
              stroke={t === 0 ? "var(--primary)" : "currentColor"}
              strokeOpacity={t === 0 ? 0.32 : undefined}
              className={t === 0 ? undefined : "text-white/[0.08]"}
              strokeDasharray={t === 0 ? "4 4" : "2 4"}
              strokeWidth={t === 0 ? 1 : 0.8}
            />
            <text
              x={plotW + 6}
              y={getY(t) + 3}
              fill="currentColor"
              className={cn(
                "text-t1 font-mono",
                t === 0 ? "text-primary/90 font-medium" : "text-muted-foreground/75"
              )}
            >
              {Math.abs(t) < 0.05 ? "0.0%" : t > 0 ? `+${t.toFixed(1)}%` : `${t.toFixed(1)}%`}
            </text>
          </g>
        ))}

        {xTicks.map((idx) => (
          <text
            key={idx}
            x={getX(idx)}
            y={plotH + (xAxisH - 4)}
            textAnchor={idx === 0 ? "start" : idx === n - 1 ? "end" : "middle"}
            fill="currentColor"
            className="text-t1 font-mono text-muted-foreground/70"
          >
            {formatShortAxisDate(curve[idx]?.time_ms, isMultiDay)}
          </text>
        ))}

        {areaPath && <path d={areaPath} fill="url(#v0EqGradReact2)" />}
        {line && (
          <path
            d={line}
            fill="none"
            stroke="var(--primary)"
            strokeWidth={2}
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        )}
      </>
    ),
    [yBounds, plotW, plotH, xAxisH, xTicks, n, curve, isMultiDay, areaPath, line, getX, getY],
  );

  const handlePointerEnter = () => {
    const el = chartContainerRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    rectCacheRef.current = { left: rect.left, width: rect.width };
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (n === 0) return;
    if (!rectCacheRef.current && chartContainerRef.current) {
      const rect = chartContainerRef.current.getBoundingClientRect();
      rectCacheRef.current = { left: rect.left, width: rect.width };
    }
    const left = rectCacheRef.current?.left ?? 0;
    const px = e.clientX - left;
    const nextIdx =
      px > plotW || px < 0
        ? null
        : Math.max(0, Math.min(n - 1, Math.round((px / plotW) * (n - 1))));
    if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
    rafRef.current = requestAnimationFrame(() => {
      rafRef.current = null;
      setHoverIdx((prev) => (prev === nextIdx ? prev : nextIdx));
    });
  };

  const handlePointerLeave = () => {
    if (rafRef.current !== null) {
      cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }
    rectCacheRef.current = null;
    setHoverIdx(null);
  };

  const hover = hoverIdx !== null && curve[hoverIdx] ? curve[hoverIdx] : null;
  const hoverPct = hoverIdx !== null ? points[hoverIdx] : Number.NaN;
  const tooltipX =
    hoverIdx !== null
      ? (() => {
          const x = getX(hoverIdx);
          return x > plotW * 0.62 ? Math.max(8, x - 168) : Math.min(Math.max(8, plotW - 168), x + 12);
        })()
      : 0;

  return (
    <div
      ref={chartContainerRef}
      className="flex-1 w-full relative min-h-0 cursor-crosshair mt-1.5"
      onPointerEnter={handlePointerEnter}
      onPointerMove={handlePointerMove}
      onPointerLeave={handlePointerLeave}
    >
      {/* 跟隨游標的純淨微浮工具卡（GPU transform 位移、零背景模糊重繪） */}
      {hover && !emptyReason && (
        <div
          style={{ transform: `translate3d(${Math.round(tooltipX)}px, 10px, 0)` }}
          className="pointer-events-none absolute left-0 top-0 z-20 w-[160px] rounded-xl border border-white/[0.14] bg-popover/96 px-2.5 py-2 shadow-[0_10px_28px_rgba(0,0,0,0.72)] will-change-transform"
        >
          <div className="text-t1 font-mono text-muted-foreground tabular-nums">
            {formatDateTime(hover.time_ms)}
          </div>
          <div className="mt-0.5 flex items-baseline justify-between gap-2">
            <span className="font-mono text-t3 font-semibold text-foreground tabular-nums">
              {formatDecimal(hover.equity, { prefix: "$" })}
            </span>
            <span
              className={cn(
                "font-mono text-t1 font-semibold tabular-nums",
                hoverPct > 0 ? "text-up" : hoverPct < 0 ? "text-down" : "text-muted-foreground"
              )}
            >
              {fmtSignedPct(hoverPct)}
            </span>
          </div>
        </div>
      )}

      {emptyReason ? (
        <div className="absolute inset-0 flex items-center justify-center text-t3 font-sans text-muted-foreground">
          {emptyReason}
        </div>
      ) : (
        chartWidth > 0 &&
        chartHeight > 0 && (
          <svg width={chartWidth} height={height} className="w-full h-full overflow-visible">
            {staticSvgLayer}
            {lastValidIdx >= 0 && hoverIdx === null && (
              <circle
                cx={getX(lastValidIdx)}
                cy={getY(points[lastValidIdx])}
                r={3.5}
                fill="var(--primary)"
                stroke="var(--surface)"
                strokeWidth={2}
              />
            )}
            {hoverIdx !== null && (
              <g>
                <line
                  x1={getX(hoverIdx)}
                  x2={getX(hoverIdx)}
                  y1={6}
                  y2={plotH}
                  stroke="var(--primary)"
                  strokeWidth={1}
                  strokeDasharray="3 3"
                  opacity={0.7}
                />
                <circle
                  cx={getX(hoverIdx)}
                  cy={getY(points[hoverIdx] ?? 0)}
                  r={4}
                  fill="var(--primary)"
                  stroke="var(--surface)"
                  strokeWidth={2}
                />
              </g>
            )}
          </svg>
        )
      )}
    </div>
  );
});

export const AccountEquityBand = memo(function AccountEquityBand({ className, showHeader = true }: AccountEquityBandProps) {
  const summary = useCatStore((s) => s.summary);
  const risk = useCatStore((s) => s.risk);
  const killSwitch = useCatStore((s) => s.killSwitch);
  const bots = useCatStore((s) => s.bots);
  const events = useCatStore((s) => s.events);
  const connStatus = useCatStore((s) => s.connection.status);
  const connDetail = useCatStore((s) => s.connection.detail);

  const bandRef = useRef<HTMLDivElement>(null);
  const bandDimensions = useStableSize(bandRef, { width: 640, height: 260 }, 2);

  // 總覽：四大策略 OKX 模擬盤帳本；其他頁（無 Provider）沿用 local-sim catStore
  const pf = usePortfolioDashboard();
  const pfData = pf?.data ?? null;
  const fig = useMemo(() => (pfData ? portfolioFigures(pfData) : null), [pfData]);

  const bot = bots[0] ?? null;
  const runId = bot?.current_run_id ?? null;
  const curve = useMemo(
    () => (pf ? (pfData ? portfolioEquityCurve(pfData) : []) : StateAdapter.equityCurve(events, runId)),
    [pf, pfData, events, runId]
  );

  const { width: cardW, height: cardH } = bandDimensions;
  const isStacked =
    (cardW < 480 && cardH >= 260) || (cardH > 340 && cardH / Math.max(1, cardW) >= 0.78);
  const isShort = !isStacked && cardH < 260;
  const isNarrow = !isStacked && cardW < 560;
  const isWide = !isStacked && cardW >= 780;
  const approxChartWidth = isStacked ? Math.max(180, cardW - 32) : Math.max(180, cardW - (isNarrow ? 240 : isWide ? 316 : 296));

  const points = useMemo(() => {
    const values = curve.map((p) => toPlotNumber(p.equity));
    const base = values.find((v) => !Number.isNaN(v));
    if (base === undefined || base === 0) return values.map(() => Number.NaN);
    return values.map((v) => (Number.isNaN(v) ? Number.NaN : (v / base - 1) * 100));
  }, [curve]);

  const isMultiDay = useMemo(() => {
    if (curve.length < 2) return false;
    const span = (curve[curve.length - 1]?.time_ms ?? 0) - (curve[0]?.time_ms ?? 0);
    return span > 36 * 3600 * 1000;
  }, [curve]);

  const lastValidIdx = useMemo(() => {
    for (let i = points.length - 1; i >= 0; i--) {
      if (!Number.isNaN(points[i])) return i;
    }
    return -1;
  }, [points]);

  // 由真實 curve / points 計算的區間統計（累計 / 最高 / 最大回撤）
  const curveStats = useMemo(() => {
    if (lastValidIdx < 0) return null;
    let peakPct = -Infinity;
    let runningPeakEq = -Infinity;
    let maxDrawdownPct = 0;
    for (let i = 0; i < curve.length; i++) {
      const pct = points[i];
      const eq = toPlotNumber(curve[i]?.equity);
      if (Number.isNaN(pct) || Number.isNaN(eq)) continue;
      if (pct > peakPct) peakPct = pct;
      if (eq > runningPeakEq) runningPeakEq = eq;
      if (runningPeakEq > 0) {
        const dd = ((eq - runningPeakEq) / runningPeakEq) * 100;
        if (dd < maxDrawdownPct) maxDrawdownPct = dd;
      }
    }
    const totalPct = points[lastValidIdx];
    if (!Number.isFinite(totalPct) || !Number.isFinite(peakPct)) return null;
    return { totalPct, peakPct, maxDrawdownPct };
  }, [curve, points, lastValidIdx]);

  // 日損風控安全墊：讀真實 summary.period_pnl_ratio 與 risk.limits / killSwitch.default_limits
  const cushion = useMemo(() => {
    if (pf) {
      // 組合帳戶只有一道帳戶級門檻：災難日損（觸發後禁止新開倉並告警），沒有 Soft
      const hardPct = fig?.disasterPct ?? null;
      const currentPct = fig?.dayPct ?? null;
      const maxAbs = hardPct ?? 20;
      const toPos = (v: number) => Math.max(0, Math.min(100, ((v + maxAbs) / (2 * maxAbs)) * 100));
      const killEngaged = Boolean(pfData?.kill_switch_engaged);
      const latched = Boolean(pfData?.disaster_latched);
      let statusText: string;
      let statusTone = "text-emerald-400";
      let pinTone = "bg-emerald-400";
      let fillTone = "bg-emerald-400/35";
      if (killEngaged) {
        statusText = "緊急停止交易中";
        statusTone = "text-rose-400"; pinTone = "bg-rose-400"; fillTone = "bg-rose-500/45";
      } else if (latched) {
        statusText = "已達災難門檻，禁止新開倉";
        statusTone = "text-rose-400"; pinTone = "bg-rose-400"; fillTone = "bg-rose-500/45";
      } else if (!fig || fig.equity === null) {
        statusText = TEXT_NOT_FETCHED;
        statusTone = "text-muted-foreground"; pinTone = "bg-zinc-500"; fillTone = "bg-zinc-500/30";
      } else if (currentPct === null) {
        statusText = "今日基準未建立";
        statusTone = "text-amber-400"; pinTone = "bg-amber-400"; fillTone = "bg-amber-400/35";
      } else if (hardPct !== null) {
        const dist = currentPct + hardPct;
        statusText = `距災難門檻 ${dist.toFixed(2)} 個百分點`;
        if (currentPct < 0 && dist <= hardPct * 0.5) {
          statusTone = "text-amber-400"; pinTone = "bg-amber-400"; fillTone = "bg-amber-400/35";
        }
      } else {
        statusText = "門檻未取得";
        statusTone = "text-muted-foreground";
      }
      const hardLabel = hardPct !== null ? formatLimitPctLabel(hardPct) : null;
      return {
        currentPct,
        softTickPos: 25,
        zeroPos: 50,
        pinPos: currentPct !== null ? toPos(currentPct) : null,
        statusText,
        statusTone,
        pinTone,
        fillTone,
        hardLabel,
        softLabel: null as string | null,
        tooltip:
          currentPct !== null && hardLabel
            ? `今日 ${fmtPct(currentPct, { sign: true })}（台北日 ${fig?.taipeiDay ?? "?"} 首次觀測起算）· 災難日損門檻 -${hardLabel}：觸發後禁止新開倉並告警，不自動清倉`
            : "今日基準尚未建立：後端還沒寫入本日首次帳戶觀測",
      };
    }
    const limits = risk?.limits ?? killSwitch?.default_limits ?? null;
    const softRaw = toPlotNumber(limits?.soft_loss);
    const hardRaw = toPlotNumber(limits?.hard_loss);
    const softPct = Number.isFinite(softRaw) && softRaw > 0 ? softRaw * 100 : null;
    const hardPct = Number.isFinite(hardRaw) && hardRaw > 0 ? hardRaw * 100 : null;

    const ratioStr = summary?.period_pnl_ratio ?? risk?.derived.period_pnl_ratio ?? null;
    const ratioRaw = toPlotNumber(ratioStr);
    const currentPct = Number.isFinite(ratioRaw) ? ratioRaw * 100 : null;

    const maxAbs = hardPct ?? (softPct ? softPct * 2 : 10);
    const toPos = (v: number) => Math.max(0, Math.min(100, ((v + maxAbs) / (2 * maxAbs)) * 100));

    const softTickPos = softPct !== null ? toPos(-softPct) : 25;
    const zeroPos = 50;
    const pinPos = currentPct !== null ? toPos(currentPct) : null;

    const { statusText, statusTone, pinTone, fillTone } = deriveCushionStatus({
      currentPct,
      softPct,
      hardPct,
      riskStatus: risk?.derived.status ?? null,
      riskMode: risk?.mode ?? null,
      killEngaged: Boolean(killSwitch?.engaged),
    });

    const hardLabel = hardPct !== null ? formatLimitPctLabel(hardPct) : null;
    const softLabel = softPct !== null ? formatLimitPctLabel(softPct) : null;
    const currentLabel = ratioStr !== null ? formatRatioPct(ratioStr) : "不適用";

    const tooltip =
      currentPct !== null && softLabel && hardLabel
        ? `本期報酬率 ${currentLabel} · Soft -${softLabel} / Hard -${hardLabel}`
        : "尚無日損風控安全墊資料";

    return {
      currentPct,
      softTickPos,
      zeroPos,
      pinPos,
      statusText,
      statusTone,
      pinTone,
      fillTone,
      hardLabel,
      softLabel,
      tooltip,
    };
  }, [pf, pfData, fig, risk, killSwitch, summary]);

  const emptyReason = pf
    ? pf.error
      ? `讀不到 OKX 模擬盤帳本：${pf.error}`
      : !pfData
      ? "讀取四大策略帳本中…"
      : curve.length === 0
      ? "尚無帳戶權益紀錄（啟用策略或更新帳戶後開始累積）"
      : null
    : connStatus === "mode_not_open"
      ? "此模式未開放（demo/live 不在 v1 範圍）"
      : connStatus === "unavailable"
      ? `模擬服務不可用：${connDetail ?? "unknown"}`
      : connStatus === "error"
      ? `無法連線：${connDetail ?? "network_error"}`
      : !bot
      ? "等待模擬服務…"
      : !runId
      ? "尚未啟動模擬 run"
      : curve.length === 0
      ? "本次 run 尚無已收盤 K 線觀測"
      : null;

  const periodRatioStr = summary?.period_pnl_ratio ?? null;
  const pfLedgerRows = pf
    ? [
        {
          label: "未實現 PnL",
          value: (fig ? fmtUsdt(fig.upl, { sign: true }) : null) ?? TEXT_NOT_FETCHED,
          tone: !fig || fig.upl === null ? "text-muted-foreground" : fig.upl > 0 ? "text-up" : fig.upl < 0 ? "text-down" : "text-foreground",
          title: "OKX 模擬盤帳戶回報的未實現損益（永續＋現貨）",
        },
        {
          label: "今日基準",
          value: (fig ? fmtUsdt(fig.baseline) : null) ?? TEXT_NOT_FETCHED,
          tone: fig && fig.baseline !== null ? "text-foreground font-semibold" : "text-muted-foreground",
          title: fig?.baselineKnown
            ? `台北日 ${fig.taipeiDay ?? "?"} 首次帳戶觀測的權益`
            : "後端還沒寫入今天的基準，不拿目前權益充當基準",
        },
        {
          label: "手續費累計",
          value: (fig ? fmtUsdt(fig.fees, { digits: 4 }) : null) ?? TEXT_NOT_FETCHED,
          tone: fig && fig.fees !== null ? "text-foreground/80 font-medium" : "text-muted-foreground",
          title: fig && fig.ordersCount !== null ? `帳本全部 ${fig.ordersCount} 筆委託的手續費合計` : "帳本沒有回報手續費合計",
        },
        {
          label: "資金費累計",
          value: (fig ? fmtUsdt(fig.funding, { sign: true, digits: 4 }) : null) ?? TEXT_NOT_FETCHED,
          tone: !fig || fig.funding === null ? "text-muted-foreground" : fig.funding > 0 ? "text-up" : fig.funding < 0 ? "text-down" : "text-foreground",
          title: "已和 OKX 資金費帳單對帳的合計（不分策略）",
        },
      ]
    : null;
  const ledgerRows = pfLedgerRows ?? [
    {
      label: "已實現 PnL",
      value: formatDecimal(summary?.realized_pnl, { sign: true, prefix: "$" }, "未啟動"),
      tone: summary ? toneOf(summary.realized_pnl) : "text-muted-foreground",
      title: "OKX 模擬子帳戶已實現 PnL",
    },
    {
      label: "未實現 PnL",
      value: formatDecimal(summary?.unrealized_pnl, { sign: true, prefix: "$" }, "未啟動"),
      tone: summary ? toneOf(summary.unrealized_pnl) : "text-muted-foreground",
      title: risk?.snapshot ? `標記價 $${formatDecimal(risk.snapshot.mark)}` : "尚無標記價",
    },
    {
      label: "風控基準",
      value: summary?.basis_equity ? formatDecimal(summary.basis_equity, { prefix: "$" }) : "不適用",
      tone: summary?.basis_equity ? "text-foreground font-semibold" : "text-muted-foreground",
      title: summary?.period_start_ms
        ? `${formatDateTime(summary.period_start_ms)} 起算`
        : "尚無風控期間基準",
    },
    {
      label: "手續費累計",
      value: formatDecimal(summary?.fees, { prefix: "$", digits: 4 }, "未啟動"),
      tone: summary ? "text-foreground/80 font-medium" : "text-muted-foreground",
      title: summary
        ? `有效槓桿上限 ${formatDecimal(summary.leverage_limit, { digits: 1 })}x`
        : "尚未啟動",
    },
  ];

  return (
    <div
      ref={bandRef}
      className={cn(
        "flex flex-col h-full w-full select-none overflow-hidden bg-surface [contain:layout_style]",
        className
      )}
    >
      {showHeader && (
        <div className="flex items-center justify-between px-4 h-10 border-b border-white/[0.06] shrink-0 gap-2">
          <CardHeaderTitle
            cardId="equity"
            title="帳戶權益"
            subtext={
              cardW >= 380 ? (
                <span className="inline-flex items-center gap-1.5 text-t1 text-muted-foreground leading-none shrink-0 whitespace-nowrap">
                  <span
                    className={cn(
                      "size-1.5 rounded-full shrink-0",
                      pf ? (pf.error ? "bg-warn" : pf.showcase ? "bg-zinc-500" : "bg-up") : connStatus === "ok" ? "bg-up" : "bg-warn"
                    )}
                  />
                  <span className={pf ? "font-sans" : "font-mono"}>
                    {pf ? pf.envLabel : connStatus === "ok" ? "local-sim" : connStatus}
                  </span>
                </span>
              ) : undefined
            }
          />
          {pf ? (
            <div className="flex items-center gap-1.5 text-t2 text-muted-foreground shrink-0 whitespace-nowrap">
              <span className="font-sans font-medium text-foreground/90">
                {fig ? `${fig.runningCount}/${pfData?.instances.length ?? 0} 運行中` : "讀取中"}
              </span>
              {cardW >= 340 && fig?.accountTs && (
                <>
                  <span className="opacity-40">·</span>
                  <V2Tooltip label={`帳戶快照 ${fig.accountTs}`} side="bottom">
                    <span className="font-mono">
                      快照 {formatClock(Date.parse(fig.accountTs), false)}
                    </span>
                  </V2Tooltip>
                </>
              )}
            </div>
          ) : (
          <div className="flex items-center gap-1.5 text-t2 text-muted-foreground shrink-0">
            <span className="font-mono font-medium text-foreground/90">{bot ? bot.bot_id : "sim"}</span>
            {cardW >= 340 && (
              <>
                <span className="opacity-40">·</span>
                <span className="font-mono whitespace-nowrap">
                  {runId
                    ? `${shortId(runId)} · ${STATE_LABEL[bot?.state ?? ""] ?? bot?.state}`
                    : "尚未啟動"}
                </span>
              </>
            )}
          </div>
          )}
        </div>
      )}

      {/* Sentrix 級別雙欄髮絲帳本：左欄焦點資產＋白話安全墊＋四行靜態帳本；右欄大氣曲線＋浮動十字卡 */}
      <div
        className={cn(
          "flex flex-1 min-h-0 overflow-hidden relative",
          isStacked ? "flex-col" : "flex-row"
        )}
      >
        {/* 左欄：純 1px 微髮絲線排版（零嵌套小方盒、零彩虹噪音） */}
        <div
          className={cn(
            "shrink-0 overflow-y-auto custom-scrollbar flex flex-col justify-between",
            isStacked
              ? "w-full border-b border-white/[0.06] px-4 py-3 gap-2.5"
              : isShort
              ? "w-[244px] border-r border-white/[0.06] px-4 py-2 gap-1.5"
              : isWide
              ? "w-[284px] border-r border-white/[0.06] px-5 py-3.5 gap-3"
              : isNarrow
              ? "w-[208px] border-r border-white/[0.06] px-3 py-2 gap-1.5"
              : "w-[264px] border-r border-white/[0.06] px-4 py-3 gap-2.5"
          )}
        >
          {/* 頂部：視覺焦點 #1 — Hero 總資產數字 ＋ 柔和日切膠囊 */}
          <div className="flex flex-col gap-1 min-w-0">
            <div className="flex items-center justify-between gap-2">
              <span className="text-t2 text-muted-foreground font-sans">帳戶總權益</span>
              {pf ? (
                fig?.dayPct != null && (
                  <span
                    className={cn(
                      "inline-flex items-center rounded-full px-2 py-0.5 font-mono text-t1 font-semibold tabular-nums leading-none",
                      fig.dayPct > 0 ? "bg-up/12 text-up" : fig.dayPct < 0 ? "bg-down/12 text-down" : "bg-white/[0.06] text-muted-foreground"
                    )}
                    title={cushion.tooltip}
                  >
                    今日 {fmtPct(fig.dayPct, { sign: true })}
                  </span>
                )
              ) : periodRatioStr != null && (
                <span
                  className={cn(
                    "inline-flex items-center rounded-full px-2 py-0.5 font-mono text-t1 font-semibold tabular-nums leading-none",
                    toneOf(periodRatioStr).includes("up") || toneOf(periodRatioStr).includes("emerald")
                      ? "bg-up/12 text-up"
                      : toneOf(periodRatioStr).includes("down") || toneOf(periodRatioStr).includes("rose")
                      ? "bg-down/12 text-down"
                      : "bg-white/[0.06] text-muted-foreground"
                  )}
                >
                  本期報酬率 {formatRatioPct(periodRatioStr)}
                </span>
              )}
            </div>

            <div
              className={cn(
                "flex items-center justify-between gap-2 min-w-0",
                isShort || isNarrow ? "min-h-5" : isWide ? "min-h-[30px]" : "min-h-6"
              )}
            >
              <div
                className={cn(
                  "font-sans font-semibold text-foreground tracking-tight tabular-nums leading-none truncate",
                  isShort
                    ? "text-xl"
                    : isWide
                    ? "text-3xl"
                    : isNarrow
                    ? "text-xl"
                    : "text-2xl"
                )}
              >
                {pf ? (
                  fmtUsdt(fig?.equity ?? null) ?? (
                    <span className="text-muted-foreground text-base font-medium">{TEXT_NOT_FETCHED}</span>
                  )
                ) : summary ? (
                  formatDecimal(summary.equity, { prefix: "$" })
                ) : (
                  <span className="text-muted-foreground text-base font-medium">未啟動</span>
                )}
              </div>
              {pf ? (
                fig?.dayPnl != null && (
                  <span
                    className={cn(
                      "font-mono text-t3 font-semibold tabular-nums shrink-0",
                      fig.dayPnl > 0 ? "text-up" : fig.dayPnl < 0 ? "text-down" : "text-foreground"
                    )}
                  >
                    {fmtUsdt(fig.dayPnl, { sign: true })}
                  </span>
                )
              ) : summary?.period_pnl != null && (
                <span
                  className={cn(
                    "font-mono text-t3 font-semibold tabular-nums shrink-0",
                    toneOf(summary.period_pnl)
                  )}
                >
                  {formatDecimal(summary.period_pnl, { sign: true, prefix: "$" })}
                </span>
              )}
            </div>
          </div>

          {/* 中段：極簡克制「日損風控安全墊」（去彩虹色塊，聚焦單一結論） */}
          <V2Tooltip label={cushion.tooltip ?? ""} disabled={!cushion.tooltip} side="top">
            <div className="flex flex-col gap-1.5">
            <div className="flex items-center justify-between gap-1.5 text-t1 leading-tight">
              <span className="text-muted-foreground font-sans truncate">日損風控緩衝</span>
              <span
                className={cn(
                  "font-mono font-semibold tabular-nums whitespace-nowrap shrink-0",
                  cushion.statusTone
                )}
              >
                {cushion.statusText}
              </span>
            </div>
            <div className="relative h-1.5 rounded-full bg-white/[0.08] overflow-visible">
              {/* Soft 警戒界線（極簡細微標記） */}
              {cushion.softLabel && (
                <span
                  className="absolute -top-0.5 -bottom-0.5 w-px bg-warn/55"
                  style={{ left: `${cushion.softTickPos}%` }}
                />
              )}
              {/* 0% 中線 */}
              <span
                className="absolute -top-0.5 -bottom-0.5 w-px bg-white/35"
                style={{ left: `${cushion.zeroPos}%` }}
              />
              {/* 目前日切損益區段填色 */}
              {cushion.pinPos !== null && cushion.currentPct !== null && (
                <span
                  className={cn("absolute top-0 bottom-0 rounded-full", cushion.fillTone)}
                  style={
                    cushion.currentPct >= 0
                      ? {
                          left: `${cushion.zeroPos}%`,
                          width: `${Math.max(0, cushion.pinPos - cushion.zeroPos)}%`,
                        }
                      : {
                          left: `${cushion.pinPos}%`,
                          width: `${Math.max(0, cushion.zeroPos - cushion.pinPos)}%`,
                        }
                  }
                />
              )}
              {/* 目前位置指標圓點（靜態） */}
              {cushion.pinPos !== null && (
                <span
                  className={cn(
                    "absolute top-1/2 size-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full ring-2 ring-surface",
                    cushion.pinTone
                  )}
                  style={{ left: `${cushion.pinPos}%` }}
                />
              )}
            </div>
            <div className="flex items-center justify-between font-mono text-t1 leading-none text-muted-foreground/75 tabular-nums">
              <span>
                {cushion.hardLabel ? `${pf ? "災難 " : ""}-${cushion.hardLabel}` : pf ? "門檻未取得" : "Hard 不適用"}
              </span>
              {cushion.softLabel && (
                <span className="text-warn/85">
                  Soft -{cushion.softLabel}
                </span>
              )}
              <span>0%</span>
              <span>
                {cushion.hardLabel ? `+${cushion.hardLabel}` : "不適用"}
              </span>
            </div>
            </div>
          </V2Tooltip>

          {/* 底部：4 行純 1px 細線對齊帳本 */}
          <div
            className={cn(
              "border-t border-white/[0.06] pt-1",
              isStacked && cardW >= 400
                ? "grid grid-cols-2 gap-x-5"
                : "flex flex-col"
            )}
          >
            {ledgerRows.map((row, idx) => (
              <V2Tooltip key={row.label} label={row.title ?? ""} disabled={!row.title} side="top">
                <div
                  className={cn(
                    "flex items-baseline justify-between gap-2 min-w-0 leading-tight",
                    isShort ? "py-1" : "py-1.5",
                    isStacked && cardW >= 400
                      ? idx < 2
                        ? "border-b border-white/[0.04]"
                        : ""
                      : idx < ledgerRows.length - 1
                      ? "border-b border-white/[0.04]"
                      : "pb-0"
                  )}
                >
                  <span className="text-t2 text-muted-foreground font-sans whitespace-nowrap truncate leading-tight">
                    {row.label}
                  </span>
                  <span
                    className={cn(
                      "font-mono text-t3 tabular-nums whitespace-nowrap shrink-0 leading-tight",
                      row.tone
                    )}
                  >
                    {row.value}
                  </span>
                </div>
              </V2Tooltip>
            ))}
          </div>
        </div>

        {/* 右欄：平滑大氣權益曲線 ＋ 跟隨游標毛玻璃浮動卡 */}
        <div
          className={cn(
            "flex-1 flex flex-col min-w-0 min-h-0",
            isShort ? "px-3 py-2" : "px-4 py-3"
          )}
        >
          <div className="flex items-center justify-between gap-2 text-t2 text-muted-foreground h-5 shrink-0 min-w-0">
            <div className="flex items-center gap-2 shrink-0 whitespace-nowrap font-sans">
              <span className="w-3 h-[2px] bg-primary inline-block rounded-full" />
              <span>
                {approxChartWidth < 360 ? `權益走勢 · ${curve.length}` : `策略權益走勢 · ${curve.length} 點`}
              </span>
            </div>
            <div className="min-w-0 truncate text-right">
              {curveStats ? (
                <span className="inline-flex items-center gap-3 text-t2 whitespace-nowrap tabular-nums">
                  <span className="font-sans">
                    累計{" "}
                    <strong
                      className={cn(
                        "font-mono font-semibold",
                        Number(curveStats.totalPct.toFixed(2)) > 0
                          ? "text-up"
                          : Number(curveStats.totalPct.toFixed(2)) < 0
                          ? "text-down"
                          : "text-foreground"
                      )}
                    >
                      {fmtSignedPct(curveStats.totalPct)}
                    </strong>
                  </span>
                  {approxChartWidth >= 345 && (
                    <span className="font-sans">
                      峰值{" "}
                      <strong className="font-mono font-semibold text-foreground/90">
                        {fmtSignedPct(curveStats.peakPct, 1)}
                      </strong>
                    </span>
                  )}
                  {approxChartWidth >= 230 && (
                    <span className="font-sans">
                      回撤{" "}
                      <strong
                        className={cn(
                          "font-mono font-semibold",
                          Number(curveStats.maxDrawdownPct.toFixed(1)) < 0
                            ? "text-down"
                            : "text-muted-foreground"
                        )}
                      >
                        {fmtDrawdownNum(curveStats.maxDrawdownPct, 1)}
                      </strong>
                    </span>
                  )}
                </span>
              ) : (
                <span className="text-muted-foreground text-t1 whitespace-nowrap font-sans">尚無曲線</span>
              )}
            </div>
          </div>

          <EquityInteractivePlot
            curve={curve}
            points={points}
            isMultiDay={isMultiDay}
            isNarrow={isNarrow}
            lastValidIdx={lastValidIdx}
            emptyReason={emptyReason}
          />
        </div>
      </div>
    </div>
  );
});
