import { useEffect, useMemo, useRef, useState } from "react";
import { Crosshair, Eye, EyeOff, Shield } from "lucide-react";
import { useCatStore } from "@/state/catStore";
import { StateAdapter } from "@/state/stateAdapter";
import { usePortfolioDashboard } from "@/state/dashboardData";
import {
  STRATEGY_SHORT_NAME,
  fmtPct,
  fmtUsdt,
  portfolioEquityCurve,
  portfolioFigures,
} from "@/lib/portfolio-dashboard";
import { STRATEGY_COLOR } from "@/adapters/strategy-instances-adapter";
import { fetchLiveCandles, type ProCandleBar } from "@/adapters/pro-analytics-adapter";
import { formatClock, formatDateTime, toPlotNumber } from "@/lib/format";
import { useV2WorkspaceStore } from "@/v2/store/v2WorkspaceStore";
import { useV2ThemeStore } from "@/v2/store/v2ThemeStore";

type RangeKey = "24H" | "7D" | "30D" | "ALL";
type BenchmarkSym = "BTC" | "ETH" | "SOL";

const BENCHMARK_META: Record<BenchmarkSym, { pair: string; color: string }> = {
  BTC: { pair: "BTC-USDT-SWAP", color: "#E6A94B" },
  ETH: { pair: "ETH-USDT-SWAP", color: "#7AAAE0" },
  SOL: { pair: "SOL-USDT-SWAP", color: "#9C8CF0" },
};

const RANGE_MS: Record<RangeKey, number | null> = {
  "24H": 24 * 3600 * 1000,
  "7D": 7 * 24 * 3600 * 1000,
  "30D": 30 * 24 * 3600 * 1000,
  ALL: null,
};

interface PlotPoint {
  t: number;
  v: number;
}

function alignSeriesPct(baseTimes: number[], raw: PlotPoint[]): Array<number | null> {
  if (raw.length < 2 || baseTimes.length === 0) return baseTimes.map(() => null);
  const sorted = [...raw].sort((a, b) => a.t - b.t);
  let ptr = 0;
  let baseVal: number | null = null;
  const out: Array<number | null> = [];
  for (const t of baseTimes) {
    while (ptr + 1 < sorted.length && sorted[ptr + 1].t <= t) ptr++;
    const cur = sorted[ptr];
    const next = sorted[ptr + 1];
    let val = cur.v;
    if (next && next.t > cur.t && t >= cur.t && t <= next.t) {
      const ratio = (t - cur.t) / (next.t - cur.t);
      val = cur.v + (next.v - cur.v) * ratio;
    }
    if (baseVal === null) {
      if (Math.abs(val) > 1e-9) baseVal = val;
      out.push(0);
    } else {
      out.push(((val - baseVal) / Math.abs(baseVal)) * 100);
    }
  }
  return out;
}

/**
 * 需求 4：帳戶權益進階卡片
 * - 週期切換（24H / 7D / 30D / ALL）
 * - 疊加其他商品走勢（BTC / ETH / SOL 真實 OKX 公開 K 線，自動 0% 正規化對比）
 * - 可視化風控圖（日損基準 / Soft -5% / Hard -10% 安全線與左欄安全墊尺）
 * - 多策略聚焦或同步疊加顯示（可由圖例或策略持倉卡聯動）
 */
export function V2EquityCard() {
  const pf = usePortfolioDashboard();
  const pfData = pf?.data ?? null;
  const fig = useMemo(() => (pfData ? portfolioFigures(pfData) : null), [pfData]);

  const summary = useCatStore((s) => s.summary);
  const risk = useCatStore((s) => s.risk);
  const bots = useCatStore((s) => s.bots);
  const events = useCatStore((s) => s.events);

  const focusedStrategyId = useV2WorkspaceStore((s) => s.focusedStrategyId);
  const setFocusedStrategyId = useV2WorkspaceStore((s) => s.setFocusedStrategyId);
  const lang = useV2ThemeStore((s) => s.config.language);
  const isZh = lang !== "en";

  const [range, setRange] = useState<RangeKey>("ALL");
  const [overlays, setOverlays] = useState<BenchmarkSym[]>([]);
  const [strategyOverlays, setStrategyOverlays] = useState<string[]>([]);
  const [showRiskLines, setShowRiskLines] = useState(true);
  const [masked, setMasked] = useState(false);
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  const [benchBars, setBenchBars] = useState<Partial<Record<BenchmarkSym, ProCandleBar[]>>>({});

  const wrapRef = useRef<HTMLDivElement>(null);
  const [cardW, setCardW] = useState(720);

  useEffect(() => {
    const el = wrapRef.current;
    if (!el) return;
    const ro = new ResizeObserver((entries) => {
      for (const e of entries) setCardW(e.contentRect.width);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // 拉取已勾選疊加商品的真實 OKX 公開 K 線
  useEffect(() => {
    let alive = true;
    const interval = range === "24H" ? "15m" : range === "7D" ? "1H" : "4H";
    for (const sym of overlays) {
      void fetchLiveCandles(BENCHMARK_META[sym].pair, interval, 220)
        .then((res) => {
          if (!alive) return;
          if (res?.bars?.length) {
            setBenchBars((prev) => ({ ...prev, [sym]: res.bars }));
          }
        })
        .catch(() => {});
    }
    return () => {
      alive = false;
    };
  }, [overlays, range]);

  // 1. 帳戶主曲線（OKX 模擬盤 or 本機虛擬模擬）
  const rawAccountCurve: PlotPoint[] = useMemo(() => {
    if (pf) {
      if (!pfData) return [];
      return portfolioEquityCurve(pfData)
        .map((p) => ({ t: p.time_ms, v: toPlotNumber(p.equity) }))
        .filter((p) => Number.isFinite(p.t) && Number.isFinite(p.v));
    }
    const runId = bots[0]?.current_run_id ?? null;
    return StateAdapter.equityCurve(events, runId)
      .filter((p): p is typeof p & { time_ms: number } => typeof p.time_ms === "number" && Number.isFinite(p.time_ms))
      .map((p) => ({ t: p.time_ms, v: toPlotNumber(p.equity) }))
      .filter((p) => Number.isFinite(p.t) && Number.isFinite(p.v));
  }, [pf, pfData, bots, events]);

  // 2. 聚焦單一策略的獨立曲線（若有選中）
  const focusedInstance = useMemo(() => {
    if (!pfData || !focusedStrategyId) return null;
    return pfData.instances.find((i) => i.strategy_id === focusedStrategyId) ?? null;
  }, [pfData, focusedStrategyId]);

  const rawPrimaryCurve: PlotPoint[] = useMemo(() => {
    if (focusedInstance && focusedInstance.pnl_curve?.length >= 2) {
      return focusedInstance.pnl_curve
        .map(([ts, val]) => ({ t: Date.parse(ts), v: toPlotNumber(val) }))
        .filter((p) => Number.isFinite(p.t) && Number.isFinite(p.v));
    }
    return rawAccountCurve;
  }, [focusedInstance, rawAccountCurve]);

  // 3. 套用週期篩選
  const primaryCurve = useMemo(() => {
    if (rawPrimaryCurve.length < 2) return rawPrimaryCurve;
    const span = RANGE_MS[range];
    if (!span) return rawPrimaryCurve;
    const lastT = rawPrimaryCurve[rawPrimaryCurve.length - 1].t;
    const filtered = rawPrimaryCurve.filter((p) => p.t >= lastT - span);
    return filtered.length >= 2 ? filtered : rawPrimaryCurve;
  }, [rawPrimaryCurve, range]);

  // 是否為百分比正規化比較模式（開啟商品疊加或多策略同步疊加時）
  const compareMode = overlays.length > 0 || (strategyOverlays.length > 0 && !focusedInstance);

  // 帳戶數值摘要
  const headlineEquity = useMemo(() => {
    if (focusedInstance) return toPlotNumber(focusedInstance.pnl_usdt);
    if (pf) return fig?.equity ?? null;
    const eq = summary?.equity ? toPlotNumber(summary.equity) : NaN;
    return Number.isFinite(eq) ? eq : null;
  }, [focusedInstance, pf, fig, summary]);

  const dayPct = useMemo(() => {
    if (pf) return fig?.dayPct ?? null;
    const raw = risk?.derived?.period_pnl_ratio ?? summary?.period_pnl_ratio;
    const num = raw ? toPlotNumber(raw) : NaN;
    const v = Number.isFinite(num) ? (Math.abs(num) <= 1 ? num * 100 : num) : NaN;
    return Number.isFinite(v) ? v : null;
  }, [pf, fig, risk, summary]);

  const dayPnl = useMemo(() => {
    if (pf) return fig?.dayPnl ?? null;
    const raw = risk?.derived?.period_pnl ?? summary?.period_pnl;
    const v = raw ? toPlotNumber(raw) : NaN;
    return Number.isFinite(v) ? v : null;
  }, [pf, fig, risk, summary]);

  const dayBaseline = useMemo(() => {
    if (pf) return fig?.baseline ?? null;
    const raw = risk?.basis?.equity ?? summary?.basis_equity;
    const v = raw ? toPlotNumber(raw) : NaN;
    return Number.isFinite(v) ? v : null;
  }, [pf, fig, risk, summary]);

  const softLimitPct = 5;
  const hardLimitPct = fig?.disasterPct && fig.disasterPct > 0 ? fig.disasterPct : 10;

  // 準備繪圖序列
  const times = useMemo(() => primaryCurve.map((p) => p.t), [primaryCurve]);
  const primaryValues = useMemo(() => {
    if (primaryCurve.length === 0) return [];
    if (!compareMode) return primaryCurve.map((p) => p.v);
    const base = primaryCurve[0].v;
    const denom = Math.abs(base) > 1e-6 ? Math.abs(base) : Math.max(1, fig?.equity ?? 10000);
    return primaryCurve.map((p) => ((p.v - base) / denom) * 100);
  }, [primaryCurve, compareMode, fig]);

  const benchmarkSeries = useMemo(() => {
    if (!compareMode || times.length < 2) return [];
    return overlays
      .map((sym) => {
        const bars = benchBars[sym];
        if (!bars?.length) return null;
        const pts = bars.map((b) => ({ t: b.t, v: b.c }));
        return {
          id: sym,
          label: sym,
          color: BENCHMARK_META[sym].color,
          values: alignSeriesPct(times, pts),
        };
      })
      .filter((x): x is NonNullable<typeof x> => x !== null);
  }, [compareMode, overlays, benchBars, times]);

  const strategySeries = useMemo(() => {
    if (!compareMode || !pfData || times.length < 2) return [];
    const acctBase = fig?.equity && fig.equity > 0 ? fig.equity : 10000;
    return strategyOverlays
      .map((sid) => {
        const inst = pfData.instances.find((x) => x.strategy_id === sid);
        if (!inst || !inst.pnl_curve?.length) return null;
        const pts = inst.pnl_curve
          .map(([ts, v]) => ({ t: Date.parse(ts), v: toPlotNumber(v) }))
          .filter((p) => Number.isFinite(p.t) && Number.isFinite(p.v));
        if (pts.length < 2) return null;
        // 策略貢獻以相對初始點損益 / 帳戶權益 (%) 表示，能與總權益同框對比
        const sorted = [...pts].sort((a, b) => a.t - b.t);
        const firstVal = sorted[0].v;
        let ptr = 0;
        const vals = times.map((t) => {
          while (ptr + 1 < sorted.length && sorted[ptr + 1].t <= t) ptr++;
          return ((sorted[ptr].v - firstVal) / acctBase) * 100;
        });
        return {
          id: sid,
          label: STRATEGY_SHORT_NAME[sid] ?? inst.label,
          color: STRATEGY_COLOR[sid] ?? "#989286",
          values: vals,
        };
      })
      .filter((x): x is NonNullable<typeof x> => x !== null);
  }, [compareMode, pfData, strategyOverlays, times, fig]);

  // 計算 Y 軸上下界（若有開風控線，適度納入日切基準與 Soft 線參考）
  const { yMin, yMax, riskLines } = useMemo(() => {
    const allVals: number[] = [...primaryValues];
    for (const s of benchmarkSeries) {
      for (const v of s.values) if (v !== null && Number.isFinite(v)) allVals.push(v);
    }
    for (const s of strategySeries) {
      for (const v of s.values) if (v !== null && Number.isFinite(v)) allVals.push(v);
    }

    const rLines: Array<{ label: string; yVal: number; color: string; dashed?: boolean }> = [];
    if (showRiskLines && !focusedInstance) {
      if (compareMode) {
        rLines.push({ label: "0% 基準", yVal: 0, color: "rgba(244,236,220,0.3)", dashed: true });
        rLines.push({ label: `Soft -${softLimitPct}%`, yVal: -softLimitPct, color: "#E0A84B", dashed: true });
        // 比較模式只有在實際逼近深回撤時才納入 Hard 紅線，避免壓扁正常對比走勢
        const minPrimary = allVals.length ? Math.min(...allVals) : 0;
        if (minPrimary <= -(hardLimitPct * 0.5)) {
          rLines.push({ label: `Hard -${hardLimitPct}%`, yVal: -hardLimitPct, color: "#D95360", dashed: false });
        }
      } else if (dayBaseline && dayBaseline > 0) {
        rLines.push({ label: "日切基準", yVal: dayBaseline, color: "rgba(244,236,220,0.32)", dashed: true });
        const softVal = dayBaseline * (1 - softLimitPct / 100);
        const hardVal = dayBaseline * (1 - hardLimitPct / 100);
        rLines.push({ label: `Soft -${softLimitPct}%`, yVal: softVal, color: "#E0A84B", dashed: true });
        rLines.push({ label: `Hard -${hardLimitPct}%`, yVal: hardVal, color: "#D95360", dashed: false });
      }
    }

    if (allVals.length === 0) {
      return { yMin: 0, yMax: 1, riskLines: rLines };
    }
    let lo = Math.min(...allVals);
    let hi = Math.max(...allVals);
    // 若開啟風控線，只把離目前曲線在合理倍距內的基準/警戒線納入，避免把正常走勢壓扁成一條線
    const spanRaw = Math.max(hi - lo, Math.abs(hi) * 0.004, compareMode ? 0.5 : 20);
    for (const rl of rLines) {
      if (rl.yVal >= lo - spanRaw * 2.4 && rl.yVal <= hi + spanRaw * 2.4) {
        lo = Math.min(lo, rl.yVal);
        hi = Math.max(hi, rl.yVal);
      }
    }
    const pad = Math.max((hi - lo) * 0.12, compareMode ? 0.25 : 10);
    return { yMin: lo - pad, yMax: hi + pad, riskLines: rLines };
  }, [primaryValues, benchmarkSeries, strategySeries, showRiskLines, focusedInstance, compareMode, dayBaseline, softLimitPct, hardLimitPct]);

  // SVG 幾何座標
  const vbW = 600;
  const vbH = 210;
  const padL = 8;
  const padR = 56;
  const padT = 14;
  const padB = 22;
  const plotW = vbW - padL - padR;
  const plotH = vbH - padT - padB;

  const toX = (i: number) => (primaryValues.length <= 1 ? padL : padL + (i / (primaryValues.length - 1)) * plotW);
  const toY = (v: number) => padT + (1 - (v - yMin) / Math.max(1e-9, yMax - yMin)) * plotH;

  const buildPath = (vals: Array<number | null>) => {
    let d = "";
    let started = false;
    for (let i = 0; i < vals.length; i++) {
      const v = vals[i];
      if (v === null || !Number.isFinite(v)) {
        started = false;
        continue;
      }
      d += `${started ? "L" : "M"}${toX(i).toFixed(1)} ${toY(v).toFixed(1)}`;
      started = true;
    }
    return d;
  };

  const mainLineD = buildPath(primaryValues);
  const mainAreaD =
    !compareMode && primaryValues.length >= 2
      ? `${mainLineD} L${toX(primaryValues.length - 1).toFixed(1)} ${(padT + plotH).toFixed(1)} L${toX(0).toFixed(1)} ${(padT + plotH).toFixed(1)} Z`
      : "";

  const firstVal = primaryValues.length ? primaryValues[0] : null;
  const lastVal = primaryValues.length ? primaryValues[primaryValues.length - 1] : null;
  const isPositiveTrend = firstVal !== null && lastVal !== null ? lastVal >= firstVal : true;
  const mainStroke = focusedInstance
    ? STRATEGY_COLOR[focusedInstance.strategy_id] ?? "var(--v2-accent)"
    : isPositiveTrend
    ? "var(--v2-accent)"
    : "var(--v2-down)";

  const activeIdx = hoverIdx !== null && hoverIdx >= 0 && hoverIdx < primaryCurve.length ? hoverIdx : null;
  const activePoint = activeIdx !== null ? primaryCurve[activeIdx] : null;

  const toggleOverlay = (sym: BenchmarkSym) => {
    setOverlays((prev) => (prev.includes(sym) ? prev.filter((x) => x !== sym) : [...prev, sym]));
  };

  const toggleStrategyOverlay = (sid: string) => {
    if (focusedStrategyId === sid) {
      setFocusedStrategyId(null);
      return;
    }
    setStrategyOverlays((prev) => (prev.includes(sid) ? prev.filter((x) => x !== sid) : [...prev, sid]));
  };

  const maskMoney = (v: number | null, sign = false) =>
    masked ? "••••••" : fmtUsdt(v, { sign }) ?? "未取得";

  const isWide = cardW >= 520;
  const multiDay = times.length >= 2 && times[times.length - 1] - times[0] > 36 * 3600 * 1000;
  const lossUsedRatio =
    dayPct !== null && dayPct < 0 ? Math.min(100, (Math.abs(dayPct) / hardLimitPct) * 100) : 0;

  return (
    <div ref={wrapRef} className="flex h-full min-h-0 flex-col">
      {/* 卡片標頭：支援直接拖曳頂部 44px 換位／分裂（按鈕自動忽略拖曳） */}
      <div
        className="flex shrink-0 flex-wrap items-center justify-between gap-2 px-4 py-2.5 cursor-grab active:cursor-grabbing select-none"
        style={{ borderBottom: "1px solid var(--v2-border)" }}
      >
        <div className="flex items-center gap-2 min-w-0">
          <h3 className="text-t4 font-semibold text-foreground truncate">
            {focusedInstance
              ? `${STRATEGY_SHORT_NAME[focusedInstance.strategy_id] ?? focusedInstance.label} · 聚焦曲線`
              : isZh
              ? "帳戶權益與走勢"
              : "Account Equity"}
          </h3>
          {focusedInstance && (
            <button
              type="button"
              onClick={() => setFocusedStrategyId(null)}
              className="rounded px-1.5 py-0.5 text-t1 font-medium cursor-pointer"
              style={{ background: "var(--v2-accent-soft)", color: "var(--v2-accent)" }}
            >
              返回全帳戶
            </button>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* 週期底線切換 */}
          <div className="flex items-center gap-1" role="tablist" aria-label="權益週期">
            {(["24H", "7D", "30D", "ALL"] as RangeKey[]).map((r) => {
              const on = range === r;
              return (
                <button
                  key={r}
                  type="button"
                  onClick={() => setRange(r)}
                  className="v2-num relative px-1.5 py-1 text-t1 font-medium transition-colors cursor-pointer"
                  style={{ color: on ? "var(--v2-fg)" : "var(--v2-muted)" }}
                >
                  {r}
                  {on && (
                    <span
                      className="absolute right-1 bottom-0 left-1 h-[1.5px] rounded-full"
                      style={{ background: "var(--v2-accent)" }}
                    />
                  )}
                </button>
              );
            })}
          </div>

          <span className="h-3.5 w-[1px]" style={{ background: "var(--v2-border-strong)" }} />

          {/* 疊加基準商品 */}
          <div className="flex items-center gap-1">
            {(["BTC", "ETH", "SOL"] as BenchmarkSym[]).map((sym) => {
              const on = overlays.includes(sym);
              return (
                <button
                  key={sym}
                  type="button"
                  onClick={() => toggleOverlay(sym)}
                  title={`疊加 ${sym} 走勢對比（自動切換 0% 相對報酬）`}
                  className="v2-num inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-t1 transition-colors cursor-pointer"
                  style={{
                    border: on ? `1px solid ${BENCHMARK_META[sym].color}` : "1px solid var(--v2-border)",
                    background: on ? `${BENCHMARK_META[sym].color}22` : "transparent",
                    color: on ? BENCHMARK_META[sym].color : "var(--v2-muted)",
                  }}
                >
                  <span className="size-1.5 rounded-full" style={{ background: BENCHMARK_META[sym].color }} />
                  {sym}
                </button>
              );
            })}
          </div>

          {/* 風控安全線切換 */}
          <button
            type="button"
            onClick={() => setShowRiskLines((v) => !v)}
            title="切換可視化風控安全線（日切基準 / Soft -5% / Hard -10%）"
            className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-t1 transition-colors cursor-pointer"
            style={{
              border: showRiskLines ? "1px solid var(--v2-accent-ring)" : "1px solid var(--v2-border)",
              background: showRiskLines ? "var(--v2-accent-soft)" : "transparent",
              color: showRiskLines ? "var(--v2-accent)" : "var(--v2-muted)",
            }}
          >
            <Shield className="size-3" />
            <span>風控線</span>
          </button>
        </div>
      </div>

      {/* 主體：寬卡雙欄（左髮絲帳本 + 右互動圖表），窄卡直式堆疊 */}
      <div
        className={`flex-1 min-h-0 grid ${isWide ? "grid-cols-12" : "grid-cols-1 overflow-y-auto v2-scroll"}`}
      >
        {/* 左欄：瑞士私行純線帳本 + 日損風控安全墊 */}
        <div
          className={`${isWide ? "col-span-4 flex flex-col justify-between" : ""} p-4 space-y-3`}
          style={isWide ? { borderRight: "1px solid var(--v2-border)" } : { borderBottom: "1px solid var(--v2-border)" }}
        >
          <div>
            <div className="flex items-center justify-between gap-2">
              <span className="text-t2 text-muted-foreground">
                {focusedInstance
                  ? "策略累計損益"
                  : pf?.showcase
                  ? "OKX 實盤預覽（示範假資料）"
                  : pf
                  ? "模擬盤總權益（USDT）"
                  : "本機模擬權益（USDT）"}
              </span>
              <button
                type="button"
                onClick={() => setMasked((v) => !v)}
                aria-label="隱藏或顯示金額"
                className="text-muted-foreground hover:text-foreground cursor-pointer"
              >
                {masked ? <EyeOff className="size-3.5" /> : <Eye className="size-3.5" />}
              </button>
            </div>

            <div className="v2-num v2-display mt-1 text-2xl font-semibold tracking-tight text-foreground">
              {maskMoney(headlineEquity, Boolean(focusedInstance))}
            </div>

            <div className="mt-1 flex items-center gap-2 text-t2">
              <span className="text-muted-foreground">{isZh ? "今日損益" : "Today"}</span>
              <span
                className="v2-num font-semibold"
                style={{
                  color:
                    dayPnl === null ? "var(--v2-muted)" : dayPnl >= 0 ? "var(--v2-up)" : "var(--v2-down)",
                }}
              >
                {maskMoney(dayPnl, true)} ({fmtPct(dayPct, { sign: true }) ?? "—"})
              </span>
            </div>
          </div>

          {/* 可視化日損風控安全墊刻度尺 */}
          <div className="space-y-1.5 pt-2" style={{ borderTop: "1px solid var(--v2-border)" }}>
            <div className="flex items-center justify-between text-t1">
              <span className="text-muted-foreground">日損風控安全墊</span>
              <span className="v2-num text-muted-foreground">
                Soft -{softLimitPct}% · Hard -{hardLimitPct}%
              </span>
            </div>
            <div
              className="relative h-2 w-full rounded-full overflow-hidden"
              style={{ background: "rgba(244,236,220,0.08)" }}
            >
              {/* Soft 標記線（50% 處 = -5%） */}
              <span
                className="absolute top-0 bottom-0 w-[1px] z-10"
                style={{ left: `${(softLimitPct / hardLimitPct) * 100}%`, background: "#E0A84B" }}
              />
              <div
                className="h-full rounded-full transition-all duration-300"
                style={{
                  width: `${Math.max(lossUsedRatio, dayPct !== null && dayPct < 0 ? 4 : 0)}%`,
                  background:
                    lossUsedRatio >= 85 ? "var(--v2-down)" : lossUsedRatio >= 50 ? "var(--v2-warn)" : "var(--v2-up)",
                }}
              />
            </div>
            <div className="flex items-center justify-between text-t1 text-muted-foreground v2-num">
              <span>{dayPct !== null && dayPct >= 0 ? "今日正收益 · 安全" : `已消耗 ${lossUsedRatio.toFixed(0)}%`}</span>
              <span>基準 {maskMoney(dayBaseline)}</span>
            </div>
          </div>

          {/* 4 行極簡髮絲帳本 */}
          <div className="space-y-1.5 pt-2 text-t2" style={{ borderTop: "1px solid var(--v2-border)" }}>
            <div className="flex justify-between">
              <span className="text-muted-foreground">未實現盈虧</span>
              <span
                className="v2-num font-medium"
                style={{
                  color:
                    (fig?.upl ?? 0) > 0
                      ? "var(--v2-up)"
                      : (fig?.upl ?? 0) < 0
                      ? "var(--v2-down)"
                      : "var(--v2-fg)",
                }}
              >
                {pf ? maskMoney(fig?.upl ?? null, true) : maskMoney(summary?.unrealized_pnl ? toPlotNumber(summary.unrealized_pnl) : null, true)}
              </span>
            </div>
            <div className="flex justify-between">
              <span className="text-muted-foreground">{pf ? "可用保證金" : "已實現損益"}</span>
              <span className="v2-num text-foreground">
                {pf
                  ? maskMoney(fig?.availUsdt ?? null)
                  : maskMoney(summary?.realized_pnl ? toPlotNumber(summary.realized_pnl) : null, true)}
              </span>
            </div>
            <div className="flex justify-between">
              <span className="text-muted-foreground">有效槓桿</span>
              <span className="v2-num text-foreground">
                {fig?.effectiveLeverage !== null && fig?.effectiveLeverage !== undefined
                  ? `${fig.effectiveLeverage.toFixed(2)}x`
                  : "—"}
              </span>
            </div>
            <div className="flex justify-between">
              <span className="text-muted-foreground">累計手續費 / 費率</span>
              <span className="v2-num text-muted-foreground">
                {maskMoney(fig?.fees ?? null)} / {maskMoney(fig?.funding ?? null, true)}
              </span>
            </div>
          </div>
        </div>

        {/* 右欄：互動 SVG 走勢圖 + 多策略聚焦/疊加列 */}
        <div className={`${isWide ? "col-span-8" : ""} flex min-h-0 flex-col p-3.5`}>
          {/* 頂部即時讀值列（懸停顯示當點明細，含疊加商品與超額報酬） */}
          <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2 text-t1">
            <div className="flex flex-wrap items-center gap-2.5">
              <span className="v2-num text-muted-foreground">
                {activePoint
                  ? formatDateTime(activePoint.t)
                  : compareMode
                  ? "相對報酬比較（起點 0%）"
                  : `${primaryCurve.length} 筆快照`}
              </span>
              {!activePoint && firstVal !== null && lastVal !== null && !compareMode && Math.abs(firstVal) > 1e-6 && (
                <span
                  className="v2-num font-medium"
                  style={{ color: isPositiveTrend ? "var(--v2-up)" : "var(--v2-down)" }}
                >
                  區間 {((lastVal - firstVal) / Math.abs(firstVal)) * 100 >= 0 ? "+" : ""}
                  {(((lastVal - firstVal) / Math.abs(firstVal)) * 100).toFixed(2)}%
                </span>
              )}
              {activeIdx !== null && primaryValues[activeIdx] !== undefined && (
                <span className="v2-num font-semibold" style={{ color: mainStroke }}>
                  {compareMode
                    ? `帳戶 ${primaryValues[activeIdx] >= 0 ? "+" : ""}${primaryValues[activeIdx].toFixed(2)}%`
                    : maskMoney(primaryValues[activeIdx])}
                </span>
              )}
              {activeIdx !== null &&
                benchmarkSeries.map((bs) => {
                  const bv = bs.values[activeIdx];
                  if (bv === null || bv === undefined) return null;
                  return (
                    <span key={bs.id} className="v2-num font-medium" style={{ color: bs.color }}>
                      {bs.label} {bv >= 0 ? "+" : ""}
                      {bv.toFixed(2)}%
                    </span>
                  );
                })}
              {activeIdx !== null &&
                strategySeries.map((ss) => {
                  const sv = ss.values[activeIdx];
                  if (sv === null || sv === undefined) return null;
                  return (
                    <span key={ss.id} className="v2-num font-medium" style={{ color: ss.color }}>
                      {ss.label} {sv >= 0 ? "+" : ""}
                      {sv.toFixed(2)}%
                    </span>
                  );
                })}
            </div>
            {compareMode && (
              <span className="v2-num text-t1 text-muted-foreground">Y 軸已自動正規化 (%)</span>
            )}
          </div>

          {/* 圖表本體 */}
          <div className="relative flex-1 min-h-[160px] w-full">
            {primaryCurve.length < 2 ? (
              <div className="grid h-full place-items-center text-t2 text-muted-foreground">
                {pf?.loading ? "正在載入權益曲線…" : "目前區間尚無足夠權益快照點"}
              </div>
            ) : (
              <svg
                viewBox={`0 0 ${vbW} ${vbH}`}
                preserveAspectRatio="none"
                className="h-full w-full overflow-visible select-none"
                onMouseMove={(e) => {
                  const rect = e.currentTarget.getBoundingClientRect();
                  const rx = Math.max(0, Math.min(1, (e.clientX - rect.left - (padL / vbW) * rect.width) / ((plotW / vbW) * rect.width)));
                  setHoverIdx(Math.round(rx * (primaryCurve.length - 1)));
                }}
                onMouseLeave={() => setHoverIdx(null)}
              >
                <defs>
                  <linearGradient id="v2EqGrad" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor={mainStroke} stopOpacity="0.22" />
                    <stop offset="100%" stopColor={mainStroke} stopOpacity="0.0" />
                  </linearGradient>
                </defs>

                {/* 水平極淡格線 + 右側 Y 軸刻度 */}
                {[0, 0.25, 0.5, 0.75, 1].map((frac) => {
                  const val = yMax - frac * (yMax - yMin);
                  const y = padT + frac * plotH;
                  return (
                    <g key={frac}>
                      <line
                        x1={padL}
                        x2={padL + plotW}
                        y1={y}
                        y2={y}
                        stroke="rgba(244,236,220,0.06)"
                        strokeWidth="1"
                      />
                      <text
                        x={padL + plotW + 6}
                        y={y + 3.5}
                        fill="var(--v2-dim)"
                        fontSize="10"
                        fontFamily="var(--v2-font-mono)"
                      >
                        {compareMode
                          ? `${val >= 0 ? "+" : ""}${val.toFixed(1)}%`
                          : masked
                          ? "•••"
                          : Math.round(val).toLocaleString("en-US")}
                      </text>
                    </g>
                  );
                })}

                {/* 可視化風控安全線（日切基準 / Soft / Hard） */}
                {riskLines.map((rl) => {
                  if (rl.yVal < yMin || rl.yVal > yMax) return null;
                  const y = toY(rl.yVal);
                  return (
                    <g key={rl.label}>
                      <line
                        x1={padL}
                        x2={padL + plotW}
                        y1={y}
                        y2={y}
                        stroke={rl.color}
                        strokeWidth="1"
                        strokeDasharray={rl.dashed ? "4 3" : undefined}
                        opacity="0.78"
                      />
                      <text
                        x={padL + 4}
                        y={y - 3}
                        fill={rl.color}
                        fontSize="9.5"
                        fontFamily="var(--v2-font-mono)"
                      >
                        {rl.label}
                      </text>
                    </g>
                  );
                })}

                {/* 主面積填充（非比較模式） */}
                {mainAreaD && <path d={mainAreaD} fill="url(#v2EqGrad)" />}

                {/* 疊加基準商品線 */}
                {benchmarkSeries.map((bs) => (
                  <path
                    key={bs.id}
                    d={buildPath(bs.values)}
                    fill="none"
                    stroke={bs.color}
                    strokeWidth="1.4"
                    strokeDasharray="3 2"
                    vectorEffect="non-scaling-stroke"
                    opacity="0.88"
                  />
                ))}

                {/* 同步疊加策略線 */}
                {strategySeries.map((ss) => (
                  <path
                    key={ss.id}
                    d={buildPath(ss.values)}
                    fill="none"
                    stroke={ss.color}
                    strokeWidth="1.5"
                    vectorEffect="non-scaling-stroke"
                    opacity="0.9"
                  />
                ))}

                {/* 主曲線 */}
                <path
                  d={mainLineD}
                  fill="none"
                  stroke={mainStroke}
                  strokeWidth="2"
                  vectorEffect="non-scaling-stroke"
                />

                {/* 懸停準星 */}
                {activeIdx !== null && primaryValues[activeIdx] !== undefined && (
                  <g>
                    <line
                      x1={toX(activeIdx)}
                      x2={toX(activeIdx)}
                      y1={padT}
                      y2={padT + plotH}
                      stroke="rgba(244,236,220,0.28)"
                      strokeWidth="1"
                      strokeDasharray="2 2"
                    />
                    <circle
                      cx={toX(activeIdx)}
                      cy={toY(primaryValues[activeIdx])}
                      r="3.8"
                      fill="var(--v2-bg)"
                      stroke={mainStroke}
                      strokeWidth="2"
                    />
                  </g>
                )}

                {/* X 軸起訖時間 */}
                <text
                  x={padL}
                  y={vbH - 4}
                  fill="var(--v2-dim)"
                  fontSize="10"
                  fontFamily="var(--v2-font-mono)"
                >
                  {multiDay ? formatDateTime(times[0]).split(" ")[0] : formatClock(times[0], false)}
                </text>
                <text
                  x={padL + plotW}
                  y={vbH - 4}
                  textAnchor="end"
                  fill="var(--v2-dim)"
                  fontSize="10"
                  fontFamily="var(--v2-font-mono)"
                >
                  {multiDay
                    ? formatDateTime(times[times.length - 1]).split(" ")[0]
                    : formatClock(times[times.length - 1], false)}
                </text>
              </svg>
            )}
          </div>

          {/* 底部：多策略同步顯示 / 聚焦控制列 */}
          {pfData && pfData.instances.length > 0 && (
            <div
              className="mt-2 flex flex-wrap items-center gap-1.5 pt-2"
              style={{ borderTop: "1px solid var(--v2-border)" }}
            >
              <span className="text-t1 text-muted-foreground mr-1">策略曲線：</span>
              {pfData.instances.map((inst) => {
                const sid = inst.strategy_id;
                const color = STRATEGY_COLOR[sid] ?? "#989286";
                const overlaid = strategyOverlays.includes(sid);
                const focused = focusedStrategyId === sid;
                return (
                  <div
                    key={sid}
                    className="inline-flex items-center rounded overflow-hidden"
                    style={{
                      border: focused
                        ? `1px solid ${color}`
                        : overlaid
                        ? `1px solid ${color}88`
                        : "1px solid var(--v2-border)",
                      background: focused ? `${color}24` : overlaid ? `${color}12` : "transparent",
                    }}
                  >
                    <button
                      type="button"
                      onClick={() => toggleStrategyOverlay(sid)}
                      title="單擊：同步疊加至主圖表"
                      className="inline-flex items-center gap-1.5 px-2 py-0.5 text-t1 transition-colors cursor-pointer"
                      style={{ color: focused || overlaid ? "var(--v2-fg)" : "var(--v2-muted)" }}
                    >
                      <span className="size-1.5 rounded-full" style={{ background: color }} />
                      <span>{STRATEGY_SHORT_NAME[sid] ?? inst.label}</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => setFocusedStrategyId(focused ? null : sid)}
                      title={focused ? "取消單獨聚焦" : "單獨聚焦此策略曲線"}
                      aria-label={`聚焦 ${STRATEGY_SHORT_NAME[sid] ?? inst.label}`}
                      className="px-1.5 py-0.5 text-muted-foreground hover:text-foreground cursor-pointer"
                      style={{ borderLeft: "1px solid var(--v2-border)" }}
                    >
                      <Crosshair className="size-3" style={{ color: focused ? color : undefined }} />
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
