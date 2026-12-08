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
import {
  CompareSymbolPicker,
  pickColorForOverlay,
  type OverlaySymbolItem,
} from "./CompareSymbolPicker";

type RangeKey = "24H" | "7D" | "30D" | "ALL";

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

/** 依主曲線實際涵蓋時間跨度選擇 OKX 最高解析度 K 線週期，徹底避免 4H 粗糙鋸齒 */
function pickOptimalInterval(spanMs: number): "5m" | "15m" | "1H" | "4H" | "1D" {
  const hours = spanMs / 3600_000;
  if (hours <= 24) return "5m"; // 300 根 = 25 小時
  if (hours <= 74) return "15m"; // 300 根 = 75 小時（完美涵蓋 2~3 天高精度曲線）
  if (hours <= 295) return "1H"; // 300 根 = 12.5 天
  if (hours <= 1180) return "4H"; // 300 根 = 50 天
  return "1D";
}

/** 精準時間軸內插並以主曲線起點 t[0] 處插值價作為 0.00% 基準，零斷層零鋸齒 */
function interpolateSeriesPct(baseTimes: number[], raw: PlotPoint[]): Array<number | null> {
  if (raw.length < 2 || baseTimes.length === 0) return baseTimes.map(() => null);
  const sorted = [...raw].sort((a, b) => a.t - b.t);
  const minT = sorted[0].t;
  const maxT = sorted[sorted.length - 1].t;

  const valueAt = (t: number): number | null => {
    if (t <= minT) return sorted[0].v;
    if (t >= maxT) return sorted[sorted.length - 1].v;
    let lo = 0;
    let hi = sorted.length - 1;
    while (lo + 1 < hi) {
      const mid = (lo + hi) >> 1;
      if (sorted[mid].t <= t) lo = mid;
      else hi = mid;
    }
    const a = sorted[lo];
    const b = sorted[hi];
    if (b.t <= a.t) return a.v;
    const ratio = (t - a.t) / (b.t - a.t);
    return a.v + (b.v - a.v) * ratio;
  };

  const baseVal = valueAt(baseTimes[0]);
  if (baseVal === null || Math.abs(baseVal) < 1e-12) return baseTimes.map(() => null);

  return baseTimes.map((t) => {
    const v = valueAt(t);
    if (v === null) return null;
    return ((v - baseVal) / Math.abs(baseVal)) * 100;
  });
}

/** 對過密點列做保峰谷抽稀，保持圖形極度銳利流暢 */
function downsamplePreservingExtrema<T extends { t: number; v: number }>(pts: T[], maxPts: number): T[] {
  if (pts.length <= maxPts) return pts;
  const step = pts.length / (maxPts / 2);
  const out: T[] = [pts[0]];
  for (let i = 1; i < pts.length - 1; i += step) {
    const start = Math.floor(i);
    const end = Math.min(pts.length - 1, Math.floor(i + step));
    let minPt = pts[start];
    let maxPt = pts[start];
    for (let k = start; k < end; k++) {
      if (pts[k].v < minPt.v) minPt = pts[k];
      if (pts[k].v > maxPt.v) maxPt = pts[k];
    }
    if (minPt.t <= maxPt.t) {
      out.push(minPt);
      if (maxPt !== minPt) out.push(maxPt);
    } else {
      out.push(maxPt);
      if (minPt !== maxPt) out.push(minPt);
    }
  }
  out.push(pts[pts.length - 1]);
  return out;
}

/** 右側末端標籤防碰撞避讓演算法 */
function resolveTagCollisions(
  tags: Array<{ id: string; label: string; valueText: string; y: number; color: string }>,
  minY: number,
  maxY: number,
  gap = 18
) {
  const sorted = [...tags].sort((a, b) => a.y - b.y).map((t) => ({ ...t, py: Math.max(minY, Math.min(maxY, t.y)) }));
  for (let i = 1; i < sorted.length; i++) {
    if (sorted[i].py - sorted[i - 1].py < gap) {
      sorted[i].py = sorted[i - 1].py + gap;
    }
  }
  for (let i = sorted.length - 1; i >= 0; i--) {
    if (sorted[i].py > maxY) {
      sorted[i].py = maxY;
      for (let j = i - 1; j >= 0; j--) {
        if (sorted[j + 1].py - sorted[j].py < gap) {
          sorted[j].py = Math.max(minY, sorted[j + 1].py - gap);
        }
      }
    }
  }
  return sorted;
}

/**
 * 需求 4：帳戶權益進階卡片（像素級 1:1 高精密對比引擎）
 * - 1:1 真實像素繪圖（徹底淘汰 preserveAspectRatio="none" 拉伸變形）
 * - 全幣種可搜尋疊加選單（支援 OKX 全 500+ 幣種 + 依曲線跨度自動抓 5m/15m/1H 細膩 K 線）
 * - TradingView 風格雙向十字準星、Y/X 軸浮動讀值膠囊、防重疊右側末端標籤與毛玻璃懸停明細卡
 * - 可視化風控安全線（日切基準 / Soft / Hard）＋ 多策略同步疊加／單獨聚焦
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
  const [overlays, setOverlays] = useState<OverlaySymbolItem[]>([]);
  const [strategyOverlays, setStrategyOverlays] = useState<string[]>([]);
  const [showRiskLines, setShowRiskLines] = useState(true);
  const [masked, setMasked] = useState(false);

  // 高精度滑鼠十字準星狀態
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  const [hoverClient, setHoverClient] = useState<{ x: number; y: number } | null>(null);

  // K 線快取（key = `${instId}:${interval}`）
  const [candleCache, setCandleCache] = useState<Record<string, ProCandleBar[]>>({});
  const [loadingIds, setLoadingIds] = useState<Set<string>>(new Set());
  const [errorByInst, setErrorByInst] = useState<Record<string, string>>({});

  const wrapRef = useRef<HTMLDivElement>(null);
  const chartBoxRef = useRef<HTMLDivElement>(null);
  const [cardW, setCardW] = useState(720);
  const [chartSize, setChartSize] = useState({ w: 540, h: 220 });

  useEffect(() => {
    const el = wrapRef.current;
    if (!el) return;
    const ro = new ResizeObserver((entries) => {
      for (const e of entries) setCardW(e.contentRect.width);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  useEffect(() => {
    const el = chartBoxRef.current;
    if (!el) return;
    const ro = new ResizeObserver((entries) => {
      for (const e of entries) {
        const w = Math.max(240, Math.floor(e.contentRect.width));
        const h = Math.max(150, Math.floor(e.contentRect.height));
        setChartSize((prev) => (prev.w === w && prev.h === h ? prev : { w, h }));
      }
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // 1. 帳戶主曲線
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

  // 2. 單策略聚焦曲線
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

  // 3. 週期篩選 + 保極值抽稀（點數上限 320，既保留細節又絲滑流暢）
  const primaryCurve = useMemo(() => {
    if (rawPrimaryCurve.length < 2) return rawPrimaryCurve;
    const span = RANGE_MS[range];
    let list = rawPrimaryCurve;
    if (span) {
      const lastT = rawPrimaryCurve[rawPrimaryCurve.length - 1].t;
      const filtered = rawPrimaryCurve.filter((p) => p.t >= lastT - span);
      if (filtered.length >= 2) list = filtered;
    }
    return downsamplePreservingExtrema(list, 320);
  }, [rawPrimaryCurve, range]);

  const actualSpanMs =
    primaryCurve.length >= 2 ? primaryCurve[primaryCurve.length - 1].t - primaryCurve[0].t : 24 * 3600_000;
  const optimalInterval = pickOptimalInterval(actualSpanMs);

  // 依「實際曲線時間跨度」自動抓取最高精細度 K 線（例如 2 天自動抓 15m，24H 自動抓 5m！）
  useEffect(() => {
    let alive = true;
    for (const item of overlays) {
      const cacheKey = `${item.instId}:${optimalInterval}`;
      if (candleCache[cacheKey]) continue;
      setLoadingIds((prev) => new Set(prev).add(item.instId));
      void fetchLiveCandles(item.instId, optimalInterval, 300)
        .then((res) => {
          if (!alive) return;
          if (res?.bars?.length >= 2) {
            setCandleCache((prev) => ({ ...prev, [cacheKey]: res.bars }));
            setErrorByInst((prev) => {
              if (!prev[item.instId]) return prev;
              const cp = { ...prev };
              delete cp[item.instId];
              return cp;
            });
          } else {
            setErrorByInst((prev) => ({ ...prev, [item.instId]: "無此幣種 K 線資料" }));
          }
        })
        .catch((err) => {
          if (!alive) return;
          setErrorByInst((prev) => ({ ...prev, [item.instId]: String(err?.message ?? "讀取失敗") }));
        })
        .finally(() => {
          if (!alive) return;
          setLoadingIds((prev) => {
            const next = new Set(prev);
            next.delete(item.instId);
            return next;
          });
        });
    }
    return () => {
      alive = false;
    };
  }, [overlays, optimalInterval, candleCache]);

  const compareMode = overlays.length > 0 || (strategyOverlays.length > 0 && !focusedInstance);

  // 帳本摘要數值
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

  // 時間軸與繪圖序列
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
      .map((item) => {
        const bars = candleCache[`${item.instId}:${optimalInterval}`];
        if (!bars?.length) return null;
        const pts = bars.map((b) => ({ t: b.t, v: b.c }));
        return {
          id: item.instId,
          label: item.base,
          color: item.color,
          values: interpolateSeriesPct(times, pts),
        };
      })
      .filter((x): x is NonNullable<typeof x> => x !== null);
  }, [compareMode, overlays, candleCache, optimalInterval, times]);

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

  // 計算 Y 軸上下界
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
        rLines.push({ label: "0%", yVal: 0, color: "rgba(244,236,220,0.28)", dashed: true });
        const minPrimary = allVals.length ? Math.min(...allVals) : 0;
        if (minPrimary <= -2.5) {
          rLines.push({ label: `Soft -${softLimitPct}%`, yVal: -softLimitPct, color: "#E0A84B", dashed: true });
        }
        if (minPrimary <= -(hardLimitPct * 0.55)) {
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

    if (allVals.length === 0) return { yMin: 0, yMax: 1, riskLines: rLines };
    let lo = Math.min(...allVals);
    let hi = Math.max(...allVals);
    const spanRaw = Math.max(hi - lo, Math.abs(hi) * 0.004, compareMode ? 0.4 : 20);
    for (const rl of rLines) {
      if (rl.yVal >= lo - spanRaw * 1.8 && rl.yVal <= hi + spanRaw * 1.8) {
        lo = Math.min(lo, rl.yVal);
        hi = Math.max(hi, rl.yVal);
      }
    }
    const pad = Math.max((hi - lo) * 0.14, compareMode ? 0.2 : 10);
    return { yMin: lo - pad, yMax: hi + pad, riskLines: rLines };
  }, [
    primaryValues,
    benchmarkSeries,
    strategySeries,
    showRiskLines,
    focusedInstance,
    compareMode,
    dayBaseline,
    softLimitPct,
    hardLimitPct,
  ]);

  // 1:1 像素級座標系統（完全不拉伸！）
  const W = chartSize.w;
  const H = chartSize.h;
  const padL = 6;
  const padR = compareMode ? 78 : 62;
  const padT = 12;
  const padB = 22;
  const plotW = Math.max(80, W - padL - padR);
  const plotH = Math.max(80, H - padT - padB);

  const toX = (i: number) =>
    primaryValues.length <= 1 ? padL : padL + (i / (primaryValues.length - 1)) * plotW;
  const toY = (v: number) =>
    padT + (1 - (v - yMin) / Math.max(1e-9, yMax - yMin)) * plotH;

  const buildPath = (vals: Array<number | null>) => {
    let d = "";
    let started = false;
    for (let i = 0; i < vals.length; i++) {
      const v = vals[i];
      if (v === null || !Number.isFinite(v)) {
        started = false;
        continue;
      }
      d += `${started ? "L" : "M"}${toX(i).toFixed(2)} ${toY(v).toFixed(2)}`;
      started = true;
    }
    return d;
  };

  const mainLineD = buildPath(primaryValues);
  const mainAreaD =
    !compareMode && primaryValues.length >= 2
      ? `${mainLineD} L${toX(primaryValues.length - 1).toFixed(2)} ${(padT + plotH).toFixed(2)} L${toX(0).toFixed(2)} ${(padT + plotH).toFixed(2)} Z`
      : "";

  const firstVal = primaryValues.length ? primaryValues[0] : null;
  const lastVal = primaryValues.length ? primaryValues[primaryValues.length - 1] : null;
  const isPositiveTrend = firstVal !== null && lastVal !== null ? lastVal >= firstVal : true;
  const mainStroke = focusedInstance
    ? STRATEGY_COLOR[focusedInstance.strategy_id] ?? "var(--v2-accent)"
    : isPositiveTrend
    ? "var(--v2-accent)"
    : "var(--v2-down)";

  // 右側末端即時標籤（含防碰撞自動排距）
  const endTags = useMemo(() => {
    if (primaryValues.length < 2) return [];
    const list: Array<{ id: string; label: string; valueText: string; y: number; color: string }> = [];
    const lastMain = primaryValues[primaryValues.length - 1];
    if (Number.isFinite(lastMain)) {
      list.push({
        id: "__main__",
        label: focusedInstance ? "策略" : "帳戶",
        valueText: compareMode
          ? `${lastMain >= 0 ? "+" : ""}${lastMain.toFixed(2)}%`
          : masked
          ? "•••"
          : `$${Math.round(lastMain).toLocaleString("en-US")}`,
        y: toY(lastMain),
        color: mainStroke,
      });
    }
    if (compareMode) {
      for (const bs of benchmarkSeries) {
        const lv = bs.values[bs.values.length - 1];
        if (lv !== null && lv !== undefined && Number.isFinite(lv)) {
          list.push({
            id: bs.id,
            label: bs.label,
            valueText: `${lv >= 0 ? "+" : ""}${lv.toFixed(1)}%`,
            y: toY(lv),
            color: bs.color,
          });
        }
      }
      for (const ss of strategySeries) {
        const lv = ss.values[ss.values.length - 1];
        if (lv !== null && lv !== undefined && Number.isFinite(lv)) {
          list.push({
            id: ss.id,
            label: ss.label.slice(0, 3),
            valueText: `${lv >= 0 ? "+" : ""}${lv.toFixed(1)}%`,
            y: toY(lv),
            color: ss.color,
          });
        }
      }
    }
    return resolveTagCollisions(list, padT + 8, padT + plotH - 8, 18);
  }, [primaryValues, benchmarkSeries, strategySeries, compareMode, focusedInstance, masked, mainStroke, yMin, yMax, plotH]);

  const activeIdx = hoverIdx !== null && hoverIdx >= 0 && hoverIdx < primaryCurve.length ? hoverIdx : null;
  const activePoint = activeIdx !== null ? primaryCurve[activeIdx] : null;

  const handleToggleOverlay = (instId: string, base: string) => {
    setOverlays((prev) => {
      if (prev.some((x) => x.instId === instId)) {
        return prev.filter((x) => x.instId !== instId);
      }
      return [...prev, { instId, base, color: pickColorForOverlay(prev) }];
    });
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

  // X 軸等距 5 個刻度
  const xTicks = useMemo(() => {
    if (times.length < 2) return [];
    const count = plotW >= 420 ? 5 : 3;
    const out: Array<{ idx: number; x: number; text: string }> = [];
    for (let k = 0; k < count; k++) {
      const idx = Math.round((k / (count - 1)) * (times.length - 1));
      const t = times[idx];
      const text = multiDay ? formatDateTime(t) : formatClock(t, false);
      out.push({ idx, x: toX(idx), text: multiDay ? text.slice(0, 11) : text });
    }
    return out;
  }, [times, plotW, multiDay]);

  return (
    <div ref={wrapRef} className="flex h-full min-h-0 flex-col">
      {/* 卡片標頭（拖曳空白區換位分裂；按鈕均不觸發拖曳） */}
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

          {/* 全幣種可搜尋疊加選單 */}
          <CompareSymbolPicker
            selected={overlays}
            loadingIds={loadingIds}
            errorByInst={errorByInst}
            onToggle={handleToggleOverlay}
            onClearAll={() => setOverlays([])}
          />

          {/* 風控安全線切換 */}
          <button
            type="button"
            onClick={() => setShowRiskLines((v) => !v)}
            title="切換可視化風控安全線（日切基準 / Soft / Hard）"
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

      {/* 主體 */}
      <div
        className={`flex-1 min-h-0 grid ${isWide ? "grid-cols-12" : "grid-cols-1 overflow-y-auto v2-scroll"}`}
      >
        {/* 左欄：瑞士私行純線帳本 */}
        <div
          className={`${isWide ? "col-span-4 flex flex-col justify-between" : ""} p-4 space-y-3`}
          style={
            isWide
              ? { borderRight: "1px solid var(--v2-border)" }
              : { borderBottom: "1px solid var(--v2-border)" }
          }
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

          {/* 日損風控安全墊 */}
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
                {pf
                  ? maskMoney(fig?.upl ?? null, true)
                  : maskMoney(summary?.unrealized_pnl ? toPlotNumber(summary.unrealized_pnl) : null, true)}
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

        {/* 右欄：1:1 真實像素高精密互動圖表 */}
        <div className={`${isWide ? "col-span-8" : ""} flex min-h-0 flex-col p-3.5`}>
          {/* 精簡圖例列（零廢話，只顯示有效數據） */}
          <div className="mb-1 flex flex-wrap items-center justify-between gap-2 text-t1 min-h-[18px]">
            <div className="flex flex-wrap items-center gap-3 v2-num">
              {!compareMode && firstVal !== null && lastVal !== null && Math.abs(firstVal) > 1e-6 && (
                <span style={{ color: isPositiveTrend ? "var(--v2-up)" : "var(--v2-down)" }}>
                  {range} {((lastVal - firstVal) / Math.abs(firstVal)) * 100 >= 0 ? "+" : ""}
                  {(((lastVal - firstVal) / Math.abs(firstVal)) * 100).toFixed(2)}%
                </span>
              )}
              {compareMode && (
                <>
                  <span className="inline-flex items-center gap-1.5 text-foreground">
                    <span className="h-[2px] w-3 rounded-full" style={{ background: mainStroke }} />
                    <span>帳戶</span>
                    {lastVal !== null && (
                      <span style={{ color: lastVal >= 0 ? "var(--v2-up)" : "var(--v2-down)" }}>
                        {lastVal >= 0 ? "+" : ""}
                        {lastVal.toFixed(2)}%
                      </span>
                    )}
                  </span>
                  {benchmarkSeries.map((bs) => {
                    const lv = bs.values[bs.values.length - 1];
                    return (
                      <span key={bs.id} className="inline-flex items-center gap-1.5" style={{ color: bs.color }}>
                        <span className="h-[2px] w-3 rounded-full" style={{ background: bs.color }} />
                        <span>{bs.label}</span>
                        {lv !== null && lv !== undefined && (
                          <span>
                            {lv >= 0 ? "+" : ""}
                            {lv.toFixed(2)}%
                          </span>
                        )}
                      </span>
                    );
                  })}
                  {strategySeries.map((ss) => {
                    const lv = ss.values[ss.values.length - 1];
                    return (
                      <span key={ss.id} className="inline-flex items-center gap-1.5" style={{ color: ss.color }}>
                        <span className="h-[2px] w-3 rounded-full" style={{ background: ss.color }} />
                        <span>{ss.label}</span>
                        {lv !== null && lv !== undefined && (
                          <span>
                            {lv >= 0 ? "+" : ""}
                            {lv.toFixed(2)}%
                          </span>
                        )}
                      </span>
                    );
                  })}
                </>
              )}
            </div>
          </div>

          {/* 像素級 SVG 畫布容器 */}
          <div ref={chartBoxRef} className="relative flex-1 min-h-[175px] w-full overflow-hidden">
            {primaryCurve.length < 2 ? (
              <div className="grid h-full place-items-center text-t2 text-muted-foreground">
                {pf?.loading ? "正在載入權益曲線…" : "目前區間尚無足夠權益快照點"}
              </div>
            ) : (
              <>
                <svg
                  width={W}
                  height={H}
                  viewBox={`0 0 ${W} ${H}`}
                  className="block select-none cursor-crosshair"
                  onMouseMove={(e) => {
                    const rect = e.currentTarget.getBoundingClientRect();
                    const mx = e.clientX - rect.left;
                    const my = e.clientY - rect.top;
                    const rx = Math.max(0, Math.min(1, (mx - padL) / plotW));
                    setHoverIdx(Math.round(rx * (primaryCurve.length - 1)));
                    setHoverClient({ x: mx, y: my });
                  }}
                  onMouseLeave={() => {
                    setHoverIdx(null);
                    setHoverClient(null);
                  }}
                >
                  <defs>
                    <linearGradient id="v2EqGradSharp" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor={mainStroke} stopOpacity="0.22" />
                      <stop offset="85%" stopColor={mainStroke} stopOpacity="0.02" />
                      <stop offset="100%" stopColor={mainStroke} stopOpacity="0.0" />
                    </linearGradient>
                  </defs>

                  {/* 水平細格線 + 1:1 銳利 Y 軸刻度 */}
                  {[0, 0.25, 0.5, 0.75, 1].map((frac) => {
                    const val = yMax - frac * (yMax - yMin);
                    const y = Math.round(padT + frac * plotH) + 0.5;
                    return (
                      <g key={frac}>
                        <line
                          x1={padL}
                          x2={padL + plotW}
                          y1={y}
                          y2={y}
                          stroke="rgba(244,236,220,0.055)"
                          strokeWidth="1"
                        />
                        <text
                          x={padL + plotW + 8}
                          y={y + 3.5}
                          fill="var(--v2-dim)"
                          fontSize="10.5"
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

                  {/* 垂直極淡時間參考線 + X 軸等距時間標籤 */}
                  {xTicks.map((tk, idx) => (
                    <g key={idx}>
                      {idx > 0 && idx < xTicks.length - 1 && (
                        <line
                          x1={Math.round(tk.x) + 0.5}
                          x2={Math.round(tk.x) + 0.5}
                          y1={padT}
                          y2={padT + plotH}
                          stroke="rgba(244,236,220,0.035)"
                          strokeWidth="1"
                        />
                      )}
                      <text
                        x={tk.x}
                        y={H - 5}
                        textAnchor={idx === 0 ? "start" : idx === xTicks.length - 1 ? "end" : "middle"}
                        fill="var(--v2-dim)"
                        fontSize="10"
                        fontFamily="var(--v2-font-mono)"
                      >
                        {tk.text}
                      </text>
                    </g>
                  ))}

                  {/* 風控與 0% 基準參考線 */}
                  {riskLines.map((rl) => {
                    if (rl.yVal < yMin || rl.yVal > yMax) return null;
                    const y = Math.round(toY(rl.yVal)) + 0.5;
                    return (
                      <g key={rl.label}>
                        <line
                          x1={padL}
                          x2={padL + plotW}
                          y1={y}
                          y2={y}
                          stroke={rl.color}
                          strokeWidth="1"
                          strokeDasharray={rl.dashed ? "4 4" : undefined}
                        />
                        <text
                          x={padL + 6}
                          y={y - 4}
                          fill={rl.color}
                          fontSize="10"
                          fontFamily="var(--v2-font-mono)"
                        >
                          {rl.label}
                        </text>
                      </g>
                    );
                  })}

                  {/* 非比較模式下的柔和漸層底色 */}
                  {mainAreaD && <path d={mainAreaD} fill="url(#v2EqGradSharp)" />}

                  {/* 疊加幣種（乾淨實線，高辨識度無粗糙虛線） */}
                  {benchmarkSeries.map((bs) => (
                    <path
                      key={bs.id}
                      d={buildPath(bs.values)}
                      fill="none"
                      stroke={bs.color}
                      strokeWidth="1.6"
                      strokeLinejoin="round"
                      strokeLinecap="round"
                      opacity="0.92"
                    />
                  ))}

                  {/* 疊加策略曲線 */}
                  {strategySeries.map((ss) => (
                    <path
                      key={ss.id}
                      d={buildPath(ss.values)}
                      fill="none"
                      stroke={ss.color}
                      strokeWidth="1.45"
                      strokeLinejoin="round"
                      strokeLinecap="round"
                      opacity="0.88"
                    />
                  ))}

                  {/* 主曲線（帳戶權益 / 聚焦策略） */}
                  <path
                    d={mainLineD}
                    fill="none"
                    stroke={mainStroke}
                    strokeWidth="2"
                    strokeLinejoin="round"
                    strokeLinecap="round"
                  />

                  {/* 右側末端色點與防撞現值膠囊（TradingView 同款即時定位） */}
                  {endTags.map((tg) => (
                    <g key={tg.id}>
                      <circle
                        cx={toX(primaryValues.length - 1)}
                        cy={tg.y}
                        r="3"
                        fill={tg.color}
                      />
                      <rect
                        x={padL + plotW + 4}
                        y={tg.py - 8}
                        width={padR - 6}
                        height={16}
                        rx="3"
                        fill={tg.color}
                        opacity={tg.id === "__main__" ? 0.95 : 0.22}
                      />
                      <text
                        x={padL + plotW + 8}
                        y={tg.py + 3.5}
                        fill={tg.id === "__main__" ? "#090A0D" : tg.color}
                        fontSize="10"
                        fontWeight="600"
                        fontFamily="var(--v2-font-mono)"
                      >
                        {tg.valueText}
                      </text>
                    </g>
                  ))}

                  {/* TradingView 雙向十字準星 + 曲線交點光點 + 座標軸膠囊 */}
                  {activeIdx !== null && activePoint && primaryValues[activeIdx] !== undefined && (
                    <g>
                      {/* 垂直準星 */}
                      <line
                        x1={Math.round(toX(activeIdx)) + 0.5}
                        x2={Math.round(toX(activeIdx)) + 0.5}
                        y1={padT}
                        y2={padT + plotH}
                        stroke="rgba(244,236,220,0.3)"
                        strokeWidth="1"
                        strokeDasharray="3 3"
                      />
                      {/* 水平準星（鎖定在主曲線當前數值高度） */}
                      <line
                        x1={padL}
                        x2={padL + plotW}
                        y1={Math.round(toY(primaryValues[activeIdx])) + 0.5}
                        y2={Math.round(toY(primaryValues[activeIdx])) + 0.5}
                        stroke="rgba(244,236,220,0.18)"
                        strokeWidth="1"
                        strokeDasharray="3 3"
                      />
                      {/* 各疊加曲線上的即時高亮點 */}
                      {benchmarkSeries.map((bs) => {
                        const bv = bs.values[activeIdx];
                        if (bv === null || bv === undefined) return null;
                        return (
                          <circle
                            key={bs.id}
                            cx={toX(activeIdx)}
                            cy={toY(bv)}
                            r="3.5"
                            fill="var(--v2-bg)"
                            stroke={bs.color}
                            strokeWidth="2"
                          />
                        );
                      })}
                      {strategySeries.map((ss) => {
                        const sv = ss.values[activeIdx];
                        if (sv === null || sv === undefined) return null;
                        return (
                          <circle
                            key={ss.id}
                            cx={toX(activeIdx)}
                            cy={toY(sv)}
                            r="3.2"
                            fill="var(--v2-bg)"
                            stroke={ss.color}
                            strokeWidth="2"
                          />
                        );
                      })}
                      {/* 主曲線即時高亮點 */}
                      <circle
                        cx={toX(activeIdx)}
                        cy={toY(primaryValues[activeIdx])}
                        r="4.2"
                        fill="var(--v2-bg)"
                        stroke={mainStroke}
                        strokeWidth="2.2"
                      />
                      {/* X 軸即時時間膠囊 */}
                      {(() => {
                        const tx = Math.max(46, Math.min(padL + plotW - 46, toX(activeIdx)));
                        return (
                          <g>
                            <rect
                              x={tx - 44}
                              y={H - 17}
                              width={88}
                              height={15}
                              rx="3"
                              fill="var(--v2-surface-raised)"
                              stroke="var(--v2-border-strong)"
                              strokeWidth="1"
                            />
                            <text
                              x={tx}
                              y={H - 6}
                              textAnchor="middle"
                              fill="var(--v2-fg)"
                              fontSize="9.5"
                              fontFamily="var(--v2-font-mono)"
                            >
                              {formatDateTime(activePoint.t)}
                            </text>
                          </g>
                        );
                      })()}
                    </g>
                  )}
                </svg>

                {/* 智慧防撞浮動 Glass Tooltip（懸停時同框顯示帳戶、疊加幣種與超額 Alpha） */}
                {activeIdx !== null && activePoint && hoverClient && primaryValues[activeIdx] !== undefined && (
                  <div
                    className="pointer-events-none absolute z-20 min-w-[172px] rounded-md px-3 py-2 text-t1"
                    style={{
                      top: `${Math.max(6, Math.min(H - 110, hoverClient.y - 16))}px`,
                      left:
                        hoverClient.x > plotW * 0.56
                          ? `${Math.max(8, hoverClient.x - 196)}px`
                          : `${Math.min(plotW - 180, hoverClient.x + 14)}px`,
                      background: "color-mix(in srgb, var(--v2-popover) 92%, transparent)",
                      backdropFilter: "blur(14px)",
                      WebkitBackdropFilter: "blur(14px)",
                      border: "1px solid var(--v2-border-strong)",
                      boxShadow: "0 8px 28px rgba(0,0,0,0.68)",
                    }}
                  >
                    <div className="v2-num text-muted-foreground mb-1 pb-1" style={{ borderBottom: "1px solid var(--v2-border)" }}>
                      {formatDateTime(activePoint.t)}
                    </div>
                    <div className="space-y-1 v2-num">
                      <div className="flex items-center justify-between gap-3">
                        <span className="inline-flex items-center gap-1.5 text-foreground">
                          <span className="size-1.5 rounded-full" style={{ background: mainStroke }} />
                          <span>{focusedInstance ? "聚焦策略" : "帳戶權益"}</span>
                        </span>
                        <span className="font-semibold text-foreground">
                          {compareMode
                            ? `${primaryValues[activeIdx] >= 0 ? "+" : ""}${primaryValues[activeIdx].toFixed(2)}%`
                            : maskMoney(primaryValues[activeIdx])}
                        </span>
                      </div>
                      {benchmarkSeries.map((bs) => {
                        const bv = bs.values[activeIdx];
                        if (bv === null || bv === undefined) return null;
                        const alpha = primaryValues[activeIdx] - bv;
                        return (
                          <div key={bs.id} className="flex items-center justify-between gap-3">
                            <span className="inline-flex items-center gap-1.5" style={{ color: bs.color }}>
                              <span className="size-1.5 rounded-full" style={{ background: bs.color }} />
                              <span>{bs.label}</span>
                            </span>
                            <span style={{ color: bs.color }}>
                              {bv >= 0 ? "+" : ""}
                              {bv.toFixed(2)}%
                              <span className="ml-1 text-muted-foreground">
                                (α{alpha >= 0 ? "+" : ""}
                                {alpha.toFixed(1)}%)
                              </span>
                            </span>
                          </div>
                        );
                      })}
                      {strategySeries.map((ss) => {
                        const sv = ss.values[activeIdx];
                        if (sv === null || sv === undefined) return null;
                        return (
                          <div key={ss.id} className="flex items-center justify-between gap-3">
                            <span className="inline-flex items-center gap-1.5" style={{ color: ss.color }}>
                              <span className="size-1.5 rounded-full" style={{ background: ss.color }} />
                              <span>{ss.label}</span>
                            </span>
                            <span style={{ color: ss.color }}>
                              {sv >= 0 ? "+" : ""}
                              {sv.toFixed(2)}%
                            </span>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}
              </>
            )}
          </div>

          {/* 底部：多策略同步顯示 / 聚焦控制列 */}
          {pfData && pfData.instances.length > 0 && (
            <div
              className="mt-1.5 flex flex-wrap items-center gap-1.5 pt-2"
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
