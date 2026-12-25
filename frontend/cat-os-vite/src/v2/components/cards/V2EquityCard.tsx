import { memo, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, Eye, EyeOff, RefreshCw, WifiOff, X } from "lucide-react";
import { useCatStore } from "@/state/catStore";
import { StateAdapter } from "@/state/stateAdapter";
import { usePortfolioDashboard } from "@/state/dashboardData";
import { useNow } from "@/state/instancesStore";
import {
  STRATEGY_SHORT_NAME,
  coinOf,
  derivePortfolioFreshness,
  fmtLimitPct,
  fmtPct,
  fmtUsdt,
  portfolioEquityCurve,
  portfolioFigures,
} from "@/lib/portfolio-dashboard";
import { STRATEGY_COLOR } from "@/adapters/strategy-instances-adapter";
import type { ProCandleBar } from "@/adapters/pro-analytics-adapter";
import { isSidebarAnimating, onSidebarSettled, useStableSize } from "@/lib/sidebar-motion";
import { formatClock, formatDateTime, toPlotNumber } from "@/lib/format";
import { useV2WorkspaceStore } from "@/v2/store/v2WorkspaceStore";
import { useV2ThemeStore } from "@/v2/store/v2ThemeStore";
import { useV2BotRosterStore } from "@/v2/store/v2BotRosterStore";
import { pickColorForOverlay, type OverlaySymbolItem } from "@/v2/lib/overlay-palette";
import { ChartLayersTrigger, type ChartLayerFlags } from "./ChartLayersTrigger";
import { V2CardHeader } from "./V2CardShell";
import { V2Tooltip } from "@/v2/components/V2Tooltip";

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

interface FillDot {
  id: string;
  idx: number;
  t: number;
  side: "buy" | "sell";
  label: string;
  priceText: string;
}

/** 依主曲線實際涵蓋時間跨度選擇 OKX 最高解析度 K 線週期 */
function pickOptimalInterval(spanMs: number): "5m" | "15m" | "1H" | "4H" | "1D" {
  const hours = spanMs / 3600_000;
  if (hours <= 24) return "5m";
  if (hours <= 74) return "15m";
  if (hours <= 295) return "1H";
  if (hours <= 1180) return "4H";
  return "1D";
}

/** 精準時間軸內插並以主曲線起點 t[0] 處插值價作為 0.00% 基準 */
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

/** 對過密點列做保峰谷抽稀 */
function downsamplePreservingExtrema<T extends { t: number; v: number }>(
  pts: T[],
  maxPts: number
): T[] {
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
  const sorted = [...tags]
    .sort((a, b) => a.y - b.y)
    .map((t) => ({ ...t, py: Math.max(minY, Math.min(maxY, t.y)) }));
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

function findNearestIndex(times: number[], targetT: number): number {
  let lo = 0;
  let hi = times.length - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (times[mid] < targetT) lo = mid + 1;
    else hi = mid;
  }
  if (lo > 0 && Math.abs(times[lo - 1] - targetT) < Math.abs(times[lo] - targetT)) {
    return lo - 1;
  }
  return lo;
}

const DEFAULT_LAYER_FLAGS: ChartLayerFlags = {
  showRiskLines: true,
  showDrawdown: false,
  showHwm: false,
  showFills: false,
  showAlpha: false,
  logScale: false,
};

/** 最大餘數法：確保資金結構整數百分比恆加總為 100% */
export function largestRemainderPcts<T extends { value: number }>(
  items: T[]
): Array<T & { pct: number; pctInt: number }> {
  if (items.length === 0) return [];
  const total = items.reduce((acc, it) => acc + Math.max(0, it.value), 0);
  if (total <= 1e-9) {
    return items.map((it, idx) => ({
      ...it,
      pct: idx === items.length - 1 ? 100 : 0,
      pctInt: idx === items.length - 1 ? 100 : 0,
    }));
  }
  const raw = items.map((it) => {
    const exact = (Math.max(0, it.value) / total) * 100;
    const floor = Math.floor(exact);
    return { ...it, pct: exact, pctInt: floor, rem: exact - floor };
  });
  let rest = 100 - raw.reduce((acc, it) => acc + it.pctInt, 0);
  const order = raw
    .map((it, idx) => ({ idx, rem: it.rem }))
    .sort((a, b) => b.rem - a.rem);
  for (let i = 0; i < rest && i < order.length; i++) {
    raw[order[i].idx].pctInt += 1;
  }
  return raw.map(({ rem: _rem, ...restItem }) => restItem as T & { pct: number; pctInt: number });
}

/** 金融級 Nice Numbers Y 軸刻度計算（避免生硬四等分與上下大片留白） */
export function computeNiceYAxis(
  minVal: number,
  maxVal: number,
  desiredTicks = 5,
  isPct = false
): { yMin: number; yMax: number; ticks: number[]; step: number } {
  const minSpan = isPct ? 0.4 : Math.max(20, Math.abs(maxVal) * 0.0025);
  const rawSpan = Math.max(maxVal - minVal, minSpan);
  const pad = Math.max(rawSpan * 0.11, isPct ? 0.15 : 8);
  const lo = minVal - pad;
  const hi = maxVal + pad;
  const roughStep = (hi - lo) / Math.max(2, desiredTicks - 1);
  const mag = Math.pow(10, Math.floor(Math.log10(Math.max(1e-9, roughStep))));
  const norm = roughStep / mag;
  const niceNorm =
    norm <= 1.15 ? 1 : norm <= 2.3 ? 2 : norm <= 3.2 ? 2.5 : norm <= 5.5 ? 5 : 10;
  const step = niceNorm * mag;
  const yMin = Math.floor(lo / step) * step;
  const yMax = Math.ceil(hi / step) * step;
  const ticks: number[] = [];
  const guard = Math.min(12, Math.round((yMax - yMin) / step) + 2);
  for (let i = 0; i < guard; i++) {
    const v = yMax - i * step;
    if (v < yMin - step * 0.01) break;
    const clean = Math.abs(v) < 1e-9 ? 0 : Math.round(v * 1e6) / 1e6;
    ticks.push(clean);
  }
  return { yMin, yMax, ticks, step };
}

/** 金融級整點 X 軸刻度計算（台北時區 UTC+8，過短合成跨度自動優雅回退） */
export function computeCleanXTicks(
  minT: number,
  maxT: number,
  maxCount: number,
  multiDay: boolean
): Array<{ t: number; text: string }> {
  const spanMs = maxT - minT;
  if (!Number.isFinite(spanMs) || spanMs <= 0) return [];
  const tzOffsetMs = 8 * 3600 * 1000;
  const spanHrs = spanMs / 3600_000;

  // 極短合成資料（< 90 分鐘）：以乾淨分鐘刻度呈現
  if (spanHrs < 1.5) {
    const count = Math.max(3, Math.min(maxCount, 5));
    const out: Array<{ t: number; text: string }> = [];
    for (let k = 0; k < count; k++) {
      const t = minT + (k / (count - 1)) * spanMs;
      out.push({ t, text: formatClock(t, false) });
    }
    return out;
  }

  const candidateHrs =
    spanHrs <= 8
      ? [1, 2]
      : spanHrs <= 26
      ? [3, 4, 6]
      : spanHrs <= 78
      ? [6, 12, 24]
      : spanHrs <= 240
      ? [24, 48]
      : [24 * 3, 24 * 5, 24 * 7, 24 * 14];

  let picked: Array<{ t: number; text: string }> = [];
  for (const stepHrs of candidateHrs) {
    const stepMs = stepHrs * 3600_000;
    const firstLocal = Math.ceil((minT + tzOffsetMs) / stepMs) * stepMs;
    const list: Array<{ t: number; text: string }> = [];
    for (let lt = firstLocal; lt <= maxT + tzOffsetMs; lt += stepMs) {
      const utcT = lt - tzOffsetMs;
      const d = new Date(lt);
      const mm = String(d.getUTCMonth() + 1).padStart(2, "0");
      const dd = String(d.getUTCDate()).padStart(2, "0");
      const hh = String(d.getUTCHours()).padStart(2, "0");
      const text = !multiDay
        ? `${hh}:00`
        : hh === "00" || stepHrs >= 24
        ? `${mm}/${dd}`
        : `${mm}/${dd} ${hh}:00`;
      list.push({ t: utcT, text });
    }
    picked = list;
    if (list.length <= maxCount) break;
  }

  if (picked.length < 2) {
    const count = Math.max(3, Math.min(maxCount, 4));
    const out: Array<{ t: number; text: string }> = [];
    for (let k = 0; k < count; k++) {
      const t = minT + (k / (count - 1)) * spanMs;
      const dt = formatDateTime(t);
      out.push({ t, text: multiDay ? dt.slice(0, 11) : formatClock(t, false) });
    }
    return out;
  }

  if (picked.length > maxCount) {
    const stride = Math.ceil(picked.length / maxCount);
    return picked.filter((_, idx) => idx % stride === 0);
  }
  return picked;
}

/**
 * 9 階連續無斷崖高度分級（0..8），消滅正常態與極微態之間 180px 大斷層（杜絕一縮就裁切、再縮變大空白）：
 * - L0 (<138):  極微單行（總權益同行 + 資金純色條 + 槓桿/日損耗）
 * - L1 (138+):  微縮雙摘要（單行總權益 + 資金條含圖例 + 槓桿/日損耗 + 未實現/掛單）
 * - L2 (192+):  緊湊核心（雙行總權益 + 資金條 + 精簡安全墊無基準行 + 上排2格未實現/槓桿）
 * - L3 (252+):  緊湊全量（雙行總權益 + 資金條 + 完整安全墊含日切基準 + 完整2×2四格帳本）
 * - L4 (312+):  標準舒展（大字總權益 + 完整安全墊 + 舒展2×2四格帳本）
 * - L5 (368+):  ＋剩餘停機緩衝
 * - L6 (438+):  ＋底部沉底區間高/低點與最大回撤
 * - L7 (525+):  ＋資金條展開3行精確金額明細
 * - L8 (645+):  ＋組合執行與持倉概況（滿版全量）
 */
export function computeEquityLayoutLevel(
  leftClientH: number,
  fontScale: number,
  hasRiskBar: boolean
): 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 {
  const normalized =
    Number.isFinite(fontScale) && fontScale > 0
      ? fontScale > 10
        ? fontScale / 100
        : fontScale
      : 1;
  const scale = Math.max(0.85, normalized);
  const riskBarReserve = hasRiskBar ? 16 : 0;
  const normH = (leftClientH - riskBarReserve) / scale;
  if (normH >= 645) return 8;
  if (normH >= 525) return 7;
  if (normH >= 438) return 6;
  if (normH >= 368) return 5;
  if (normH >= 312) return 4;
  if (normH >= 252) return 3;
  if (normH >= 184) return 2;
  if (normH >= 134) return 1;
  return 0;
}

/** 向下相容別名：將 9 階對映為放大詳情層級 0..4 */
export function computeLeftDetailTier(
  leftClientH: number,
  fontScale: number,
  hasRiskBar: boolean
): 0 | 1 | 2 | 3 | 4 {
  const lv = computeEquityLayoutLevel(leftClientH, fontScale, hasRiskBar);
  return Math.max(0, lv - 4) as 0 | 1 | 2 | 3 | 4;
}

/**
 * 需求 4（2A）：帳戶權益進階卡片（方案 A 靜謐雙欄精修 + 放大漸進細節 + 圖層選單 + 水下回撤副圖 + HWM + 成交打點 + Alpha）
 */
function formatLimitPctClean(pct: number): string {
  return fmtLimitPct(pct) ?? `${pct}%`;
}

export interface EquityRiskMetrics {
  softLimitPct: number | null;
  hardLimitPct: number | null;
  effectiveMaxLimitPct: number | null;
  lossUsedRatio: number | null;
  remainingLossBufferUsd: number | null;
  remainingLossBufferPct: number | null;
}

/**
 * 計算帳戶權益卡的日損雙線指標（軟線停新增 / 硬線全平）：
 * - 組合帳戶獨立解析 `disasterPct`（軟線）與 `hardPct`（硬線），絕不以軟線冒充硬線。
 * - `lossUsedRatio` 與 `remainingLossBufferUsd` 以硬線為上限（缺硬線時才退至軟線），單獨改硬停值即時同步更新。
 */
export function computeEquityRiskMetrics(input: {
  softLimitPct: number | null;
  hardLimitPct: number | null;
  baselineKnown: boolean;
  dayBaseline: number | null;
  headlineEquity: number | null;
  dayPct: number | null;
  focusedInstance: boolean;
}): EquityRiskMetrics {
  const softLimitPct =
    input.softLimitPct !== null && Number.isFinite(input.softLimitPct) && input.softLimitPct > 0
      ? input.softLimitPct
      : null;
  const hardLimitPct =
    input.hardLimitPct !== null && Number.isFinite(input.hardLimitPct) && input.hardLimitPct > 0
      ? input.hardLimitPct
      : null;
  const effectiveMaxLimitPct = hardLimitPct ?? softLimitPct;
  const lossUsedRatio =
    input.baselineKnown &&
    effectiveMaxLimitPct !== null &&
    effectiveMaxLimitPct > 0 &&
    input.dayPct !== null &&
    input.dayPct < 0
      ? Math.min(100, (Math.abs(input.dayPct) / effectiveMaxLimitPct) * 100)
      : null;
  const remainingLossBufferUsd =
    input.baselineKnown &&
    input.dayBaseline !== null &&
    input.dayBaseline > 0 &&
    effectiveMaxLimitPct !== null &&
    input.headlineEquity !== null &&
    !input.focusedInstance
      ? Math.max(0, input.headlineEquity - input.dayBaseline * (1 - effectiveMaxLimitPct / 100))
      : null;
  const remainingLossBufferPct =
    effectiveMaxLimitPct !== null && input.dayPct !== null
      ? Math.max(0, effectiveMaxLimitPct + input.dayPct)
      : null;
  return {
    softLimitPct,
    hardLimitPct,
    effectiveMaxLimitPct,
    lossUsedRatio,
    remainingLossBufferUsd,
    remainingLossBufferPct,
  };
}

export interface V2EquityCardProps {
  /** 可選初始容器尺寸（供 SSR / 測試指定視口，未傳時維持 720×380 預設值） */
  initialCardSize?: { width: number; height: number };
}

export const V2EquityCard = memo(function V2EquityCard({ initialCardSize }: V2EquityCardProps = {}) {
  const pf = usePortfolioDashboard();
  const pfData = pf?.data ?? null;
  const fig = useMemo(() => (pfData ? portfolioFigures(pfData) : null), [pfData]);
  const nowMs = useNow(5_000);
  const freshness = useMemo(
    () =>
      pf
        ? derivePortfolioFreshness({
            fetchedAt: pf.fetchedAt,
            error: pf.error,
            loading: pf.loading,
            showcase: pf.showcase,
            hydratedFromCache: pf.hydratedFromCache,
            pollMs: pf.pollMs,
            nowMs,
            hasData: Boolean(pfData),
          })
        : null,
    [pf, pfData, nowMs]
  );

  const summary = useCatStore((s) => s.summary);
  const risk = useCatStore((s) => s.risk);
  const killSwitch = useCatStore((s) => s.killSwitch);
  const bots = useCatStore((s) => s.bots);
  const positions = useCatStore((s) => s.positions);
  const events = useCatStore((s) => s.events);
  const rosterBots = useV2BotRosterStore((s) => s.bots);

  const focusedStrategyId = useV2WorkspaceStore((s) => s.focusedStrategyId);
  const setFocusedStrategyId = useV2WorkspaceStore((s) => s.setFocusedStrategyId);
  const lang = useV2ThemeStore((s) => s.config.language);
  const colorConvention = useV2ThemeStore((s) => s.config.colorConvention);
  const rawFontScale = useV2ThemeStore((s) => s.config.fontScale);
  const fontScale =
    Number.isFinite(rawFontScale) && rawFontScale > 0
      ? rawFontScale > 10
        ? rawFontScale / 100
        : rawFontScale
      : 1;
  const isZh = lang !== "en";
  const isTw = colorConvention === "tw";
  const upHex = isTw ? "#F05A67" : "#24C98B";
  const downHex = isTw ? "#24C98B" : "#F05A67";

  const [range, setRange] = useState<RangeKey>("ALL");
  const [overlays, setOverlays] = useState<OverlaySymbolItem[]>([]);
  const [strategyOverlays, setStrategyOverlays] = useState<string[]>([]);
  const [flags, setFlags] = useState<ChartLayerFlags>(DEFAULT_LAYER_FLAGS);
  const [hiddenLayerIds, setHiddenLayerIds] = useState<Set<string>>(new Set());
  const [isolatedLayerId, setIsolatedLayerId] = useState<string | null>(null);
  const masked = useV2WorkspaceStore((s) => s.privacyMasked);
  const togglePrivacyMasked = useV2WorkspaceStore((s) => s.togglePrivacyMasked);
  const [hoveredScale, setHoveredScale] = useState<string | null>(null);

  // 帳戶資金結構細條（沉靜瑞士色階 + 最大餘數 100% 整數化，歸位至總權益正下方）
  const structureSegments = useMemo(() => {
    if (pf && pfData?.account && fig && fig.equity && fig.equity > 0) {
      const equity = fig.equity;
      const imr = Math.max(0, Math.min(equity, fig.imr ?? 0));
      const spotNonUsdt = (pfData.account.spot ?? []).reduce((acc, s) => {
        if (s.ccy === "USDT") return acc;
        const usd = toPlotNumber(s.eq_usd);
        return acc + (Number.isFinite(usd) && usd > 0 ? usd : 0);
      }, 0);
      const spotClamped = Math.max(0, Math.min(equity - imr, spotNonUsdt));
      const availClamped = Math.max(0, Math.min(equity - imr - spotClamped, fig.availUsdt ?? 0));
      const reserved = Math.max(0, equity - imr - spotClamped - availClamped);

      const segs: Array<{ id: string; label: string; value: number; color: string }> = [];
      if (imr > 0.01) {
        segs.push({ id: "imr", label: "保證金", value: imr, color: "#d4b272" });
      }
      if (spotClamped > 0.01) {
        segs.push({ id: "spot", label: "現貨", value: spotClamped, color: "#7c93ab" });
      }
      if (reserved > 1) {
        segs.push({ id: "reserved", label: "凍結", value: reserved, color: "#bfa16b" });
      }
      segs.push({
        id: "avail",
        label: "可用",
        value: availClamped,
        color: "rgba(245,247,250,0.18)",
      });
      return largestRemainderPcts(segs);
    }

    const eq = summary?.equity ? toPlotNumber(summary.equity) : 0;
    const notionalUsed = positions.reduce(
      (acc, p) => acc + Math.abs(toPlotNumber(p.notional ?? "0") || 0),
      0
    );
    const used = Math.min(eq, Math.max(0, notionalUsed));
    const avail = Math.max(0, eq - used);
    return largestRemainderPcts([
      { id: "used", label: "占用", value: used, color: "#bfa16b" },
      { id: "avail", label: "可用", value: avail, color: "rgba(245,247,250,0.18)" },
    ]);
  }, [pf, pfData, fig, summary, positions]);
  const activeScaleSeg = structureSegments.find((s) => s.id === hoveredScale) ?? null;

  // 高精度滑鼠十字準星狀態
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  const [hoverClient, setHoverClient] = useState<{ x: number; y: number } | null>(null);

  // K 線快取（key = `${instId}:${interval}`）
  const [candleCache, setCandleCache] = useState<Record<string, ProCandleBar[]>>({});
  const [loadingIds, setLoadingIds] = useState<Set<string>>(new Set());
  const [errorByInst, setErrorByInst] = useState<Record<string, string>>({});

  const wrapRef = useRef<HTMLDivElement>(null);
  const leftBoxRef = useRef<HTMLDivElement>(null);
  const chartBoxRef = useRef<HTMLDivElement>(null);
  const stableCardSize = useStableSize(wrapRef, initialCardSize ?? { width: 720, height: 380 }, 2);
  const stableChartSize = useStableSize(chartBoxRef, { width: 540, height: 250 }, 2);
  // 左欄高度直接用 useLayoutEffect + ResizeObserver 同步首測（首幀前完成分級，杜絕冷開 CLS 跳動，拖拉分割條每一幀跟手防裁切）
  const [leftLiveH, setLeftLiveH] = useState(300);

  useLayoutEffect(() => {
    const el = leftBoxRef.current;
    if (!el) return;
    const sync = () => {
      if (isSidebarAnimating()) return;
      const h = Math.round(el.clientHeight);
      if (h > 0) {
        setLeftLiveH((prev) => (Math.abs(prev - h) >= 2 ? h : prev));
      }
    };
    sync();
    const unsub = onSidebarSettled(sync);
    if (typeof ResizeObserver === "undefined") return unsub;
    const ro = new ResizeObserver(sync);
    ro.observe(el);
    return () => {
      unsub();
      ro.disconnect();
    };
  }, []);

  const cardW = stableCardSize.width;
  const chartSize = {
    w: Math.max(200, stableChartSize.width),
    h: Math.max(72, stableChartSize.height),
  };

  const botByStrategy = useMemo(() => {
    const m = new Map<string, (typeof rosterBots)[number]>();
    for (const b of rosterBots) {
      if (b.strategyId) m.set(b.strategyId, b);
    }
    return m;
  }, [rosterBots]);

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
      .filter(
        (p): p is typeof p & { time_ms: number } =>
          typeof p.time_ms === "number" && Number.isFinite(p.time_ms)
      )
      .map((p) => ({ t: p.time_ms, v: toPlotNumber(p.equity) }))
      .filter((p) => Number.isFinite(p.t) && Number.isFinite(p.v));
  }, [pf, pfData, bots, events]);

  // 2. 單策略 / Bot 聚焦曲線
  const focusedInstance = useMemo(() => {
    if (!pfData || !focusedStrategyId) return null;
    return pfData.instances.find((i) => i.strategy_id === focusedStrategyId) ?? null;
  }, [pfData, focusedStrategyId]);

  const focusedBot = focusedInstance ? botByStrategy.get(focusedInstance.strategy_id) ?? null : null;

  const rawPrimaryCurve: PlotPoint[] = useMemo(() => {
    if (focusedInstance && focusedInstance.pnl_curve?.length >= 2) {
      return focusedInstance.pnl_curve
        .map(([ts, val]) => ({ t: Date.parse(ts), v: toPlotNumber(val) }))
        .filter((p) => Number.isFinite(p.t) && Number.isFinite(p.v));
    }
    return rawAccountCurve;
  }, [focusedInstance, rawAccountCurve]);

  // 3. 週期篩選 + 保極值抽稀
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
    primaryCurve.length >= 2
      ? primaryCurve[primaryCurve.length - 1].t - primaryCurve[0].t
      : 24 * 3600_000;
  const optimalInterval = pickOptimalInterval(actualSpanMs);

  // 依曲線實際時間跨度自動抓取最高解析度 K 線（動態 import 避免首屏載入 pro-analytics-adapter）
  useEffect(() => {
    if (overlays.length === 0) return;
    let alive = true;
    const missing = overlays.filter((item) => !candleCache[`${item.instId}:${optimalInterval}`]);
    if (missing.length === 0) return;

    void import("@/adapters/pro-analytics-adapter").then(({ fetchLiveCandles }) => {
      if (!alive) return;
      for (const item of missing) {
        const cacheKey = `${item.instId}:${optimalInterval}`;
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
    });
    return () => {
      alive = false;
    };
  }, [overlays, optimalInterval, candleCache]);

  const visibleOverlays = useMemo(
    () => overlays.filter((o) => !hiddenLayerIds.has(o.instId)),
    [overlays, hiddenLayerIds]
  );
  const visibleStrategyOverlays = useMemo(
    () => strategyOverlays.filter((sid) => !hiddenLayerIds.has(`bot:${sid}`)),
    [strategyOverlays, hiddenLayerIds]
  );

  const compareMode =
    visibleOverlays.length > 0 || (visibleStrategyOverlays.length > 0 && !focusedInstance);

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

  const baselineKnown = pf
    ? Boolean(fig?.baselineKnown)
    : dayBaseline !== null && dayBaseline > 0;

  // 組合帳戶採雙層日損防線：軟線 disaster_daily_loss_pct（停新增）＋ 硬線 hard_daily_loss_pct（全平）
  // 兩條線各自獨立解析，缺值維持 null（顯示「門檻未知」），絕不以軟線冒充硬線或退回假預設值
  const { softLimitPct, hardLimitPct } = useMemo(() => {
    if (pf) {
      const s = fig?.disasterPct;
      const h = fig?.hardPct;
      return {
        softLimitPct: s !== null && s !== undefined && Number.isFinite(s) && s > 0 ? s : null,
        hardLimitPct: h !== null && h !== undefined && Number.isFinite(h) && h > 0 ? h : null,
      };
    }
    const limits = risk?.limits ?? killSwitch?.default_limits ?? null;
    const sRaw = limits?.soft_loss ? toPlotNumber(limits.soft_loss) : NaN;
    const hRaw = limits?.hard_loss ? toPlotNumber(limits.hard_loss) : NaN;
    const sPct =
      Number.isFinite(sRaw) && sRaw > 0 ? (sRaw <= 1 ? sRaw * 100 : sRaw) : null;
    const hPct =
      Number.isFinite(hRaw) && hRaw > 0 ? (hRaw <= 1 ? hRaw * 100 : hRaw) : null;
    return { softLimitPct: sPct, hardLimitPct: hPct };
  }, [pf, fig?.disasterPct, fig?.hardPct, risk?.limits, killSwitch?.default_limits]);

  const effectiveMaxLimitPct = hardLimitPct ?? softLimitPct;

  // 時間軸與繪圖序列
  const times = useMemo(() => primaryCurve.map((p) => p.t), [primaryCurve]);

  const primaryValues = useMemo(() => {
    if (primaryCurve.length === 0) return [];
    if (!compareMode) return primaryCurve.map((p) => p.v);
    const base = primaryCurve[0].v;
    const denom = Math.abs(base) > 1e-6 ? Math.abs(base) : Math.max(1, fig?.equity ?? 10000);
    return primaryCurve.map((p) => ((p.v - base) / denom) * 100);
  }, [primaryCurve, compareMode, fig]);

  // 水下回撤序列（% <= 0）＋ MaxDD 位置
  const { drawdownValues, maxDdPct, maxDdIdx } = useMemo(() => {
    if (primaryCurve.length < 2) {
      return { drawdownValues: [] as number[], maxDdPct: 0, maxDdIdx: 0 };
    }
    const baseCapital = Math.max(1, fig?.equity ?? Math.abs(primaryCurve[0].v) ?? 10000);
    let peak = primaryCurve[0].v;
    let worst = 0;
    let worstIdx = 0;
    const dds = primaryCurve.map((pt, idx) => {
      if (pt.v > peak) peak = pt.v;
      const denom = focusedInstance ? baseCapital : Math.max(1, Math.abs(peak));
      const dd = ((pt.v - peak) / denom) * 100;
      const clamped = Math.min(0, Number.isFinite(dd) ? dd : 0);
      if (clamped < worst) {
        worst = clamped;
        worstIdx = idx;
      }
      return clamped;
    });
    return { drawdownValues: dds, maxDdPct: worst, maxDdIdx: worstIdx };
  }, [primaryCurve, fig, focusedInstance]);

  // 歷史高點線（HWM）序列
  const hwmValues = useMemo(() => {
    if (!flags.showHwm || hiddenLayerIds.has("layer:hwm") || primaryValues.length < 2) return [];
    let peak = -Infinity;
    return primaryValues.map((v) => {
      if (v > peak) peak = v;
      return peak;
    });
  }, [flags.showHwm, hiddenLayerIds, primaryValues]);

  // 市場基準疊加序列
  const benchmarkSeries = useMemo(() => {
    if (!compareMode || times.length < 2) return [];
    return visibleOverlays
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
  }, [compareMode, visibleOverlays, candleCache, optimalInterval, times]);

  // Bot / 策略曲線疊加序列
  const strategySeries = useMemo(() => {
    if (!compareMode || !pfData || times.length < 2) return [];
    const acctBase = fig?.equity && fig.equity > 0 ? fig.equity : 10000;
    return visibleStrategyOverlays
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
        const bot = botByStrategy.get(sid);
        return {
          id: `bot:${sid}`,
          sid,
          label: bot?.name ?? STRATEGY_SHORT_NAME[sid] ?? inst.label,
          color: bot?.color ?? STRATEGY_COLOR[sid] ?? "#989286",
          values: vals,
        };
      })
      .filter((x): x is NonNullable<typeof x> => x !== null);
  }, [compareMode, pfData, visibleStrategyOverlays, times, fig, botByStrategy]);

  // 超額報酬線（Alpha = 帳戶報酬% - 第一個市場基準報酬%）
  const alphaSeries = useMemo(() => {
    if (
      !flags.showAlpha ||
      hiddenLayerIds.has("layer:alpha") ||
      !compareMode ||
      benchmarkSeries.length === 0
    ) {
      return null;
    }
    const bench = benchmarkSeries[0];
    const vals = primaryValues.map((pv, i) => {
      const bv = bench.values[i];
      if (bv === null || bv === undefined || !Number.isFinite(bv)) return null;
      return pv - bv;
    });
    return {
      id: "layer:alpha",
      label: `Alpha vs ${bench.label}`,
      color: "#4CC3D1",
      values: vals,
    };
  }, [flags.showAlpha, hiddenLayerIds, compareMode, benchmarkSeries, primaryValues]);

  // 真實買賣成交打點（Fill Markers）
  const fillDots = useMemo<FillDot[]>(() => {
    if (!flags.showFills || hiddenLayerIds.has("layer:fills") || times.length < 2) return [];
    const minT = times[0];
    const maxT = times[times.length - 1];
    const out: FillDot[] = [];

    if (pf && pfData?.recent_orders?.length) {
      for (const ord of pfData.recent_orders) {
        const st = (ord.state ?? "").toLowerCase();
        if (st && !st.includes("fill")) continue;
        const t = Date.parse(ord.ts_utc);
        if (!Number.isFinite(t) || t < minT || t > maxT) continue;
        const sideLower = (ord.side ?? "").toLowerCase();
        const side: "buy" | "sell" =
          sideLower.includes("sell") || sideLower.includes("short") ? "sell" : "buy";
        out.push({
          id: ord.cl_ord_id || `${t}-${ord.inst_id}`,
          idx: findNearestIndex(times, t),
          t,
          side,
          label: `${side === "buy" ? "買入" : "賣出"} ${coinOf(ord.inst_id)}`,
          priceText: ord.avg_px ? `@ ${ord.avg_px}` : "",
        });
      }
    } else if (!pf && events.length > 0) {
      for (const ev of events) {
        if (ev.kind !== "fill") continue;
        const t = ev.synthetic_time_ms ?? ev.wall_time_ms ?? NaN;
        if (!Number.isFinite(t) || t < minT || t > maxT) continue;
        const payload = (ev.payload ?? {}) as Record<string, unknown>;
        const sideLower = String(payload.side ?? "").toLowerCase();
        const side: "buy" | "sell" = sideLower.includes("sell") ? "sell" : "buy";
        out.push({
          id: `ev-${ev.seq ?? t}`,
          idx: findNearestIndex(times, t),
          t,
          side,
          label: `${side === "buy" ? "買入" : "賣出"} ${String(payload.symbol ?? "合約")}`,
          priceText: payload.price ? `@ ${String(payload.price)}` : "",
        });
      }
    }
    return out.slice(-48);
  }, [flags.showFills, hiddenLayerIds, times, pf, pfData, events]);

  // 1:1 像素級雙窗格幾何（前置於 Y 軸計算，讓 Nice Numbers 依實際高度決定最佳刻度密度）
  const showDdPane =
    flags.showDrawdown && !hiddenLayerIds.has("layer:dd") && drawdownValues.length >= 2 && chartSize.h >= 125;
  const W = chartSize.w;
  const H = chartSize.h;
  const padL = 6;
  const padR = compareMode ? 78 : 66;
  const padT = H < 140 ? 11 : 14;
  const padB = H < 140 ? 16 : 22;
  const plotW = Math.max(80, W - padL - padR);
  const availH = Math.max(42, H - padT - padB);
  const paneGap = showDdPane ? 10 : 0;
  const ddH = showDdPane ? Math.max(32, Math.round((availH - paneGap) * 0.3)) : 0;
  const plotH = Math.max(36, availH - ddH - paneGap);
  const ddTop = padT + plotH + paneGap;

  const minT = times.length >= 2 ? times[0] : 0;
  const maxT = times.length >= 2 ? times[times.length - 1] : 0;
  const timeSpanMs = maxT - minT;
  const multiDay = times.length >= 2 && timeSpanMs > 36 * 3600 * 1000;

  // 區間極值與淨變動（放大態提供區間高/低點、振幅與圖內極值標記，全部同源於真實曲線）
  const curveStats = useMemo(() => {
    if (primaryValues.length < 2) return null;
    let hiVal = -Infinity;
    let hiIdx = 0;
    let loVal = Infinity;
    let loIdx = 0;
    for (let i = 0; i < primaryValues.length; i++) {
      const v = primaryValues[i];
      if (!Number.isFinite(v)) continue;
      if (v > hiVal) {
        hiVal = v;
        hiIdx = i;
      }
      if (v < loVal) {
        loVal = v;
        loIdx = i;
      }
    }
    if (!Number.isFinite(hiVal) || !Number.isFinite(loVal)) return null;
    const first = primaryValues[0];
    const last = primaryValues[primaryValues.length - 1];
    const netDelta = last - first;
    const rangePct = Math.abs(first) > 1e-6 ? (netDelta / Math.abs(first)) * 100 : 0;
    const ampPct = !compareMode && loVal > 1e-6 ? ((hiVal - loVal) / loVal) * 100 : null;
    return { hiVal, hiIdx, loVal, loIdx, netDelta, rangePct, ampPct };
  }, [primaryValues, compareMode]);

  // 計算 Y 軸上下界（線性座標採金融級 Nice Numbers 整數刻度，對數座標維持平滑對數刻度）
  const { yMin, yMax, riskLines, useLogY, niceYTicks } = useMemo(() => {
    const allVals: number[] = [...primaryValues];
    for (const s of benchmarkSeries) {
      for (const v of s.values) if (v !== null && Number.isFinite(v)) allVals.push(v);
    }
    for (const s of strategySeries) {
      for (const v of s.values) if (v !== null && Number.isFinite(v)) allVals.push(v);
    }
    if (alphaSeries) {
      for (const v of alphaSeries.values) if (v !== null && Number.isFinite(v)) allVals.push(v);
    }

    const rLines: Array<{ label: string; yVal: number; color: string; dashed?: boolean }> = [];
    const softLinePrefix = pf ? "停新增" : "Soft";
    const hardLinePrefix = pf ? "全平" : "Hard";
    const linesOverlap =
      softLimitPct !== null &&
      hardLimitPct !== null &&
      Math.abs(softLimitPct - hardLimitPct) < 1e-9;
    if (flags.showRiskLines && !hiddenLayerIds.has("layer:risk") && !focusedInstance) {
      if (compareMode) {
        rLines.push({ label: "0%", yVal: 0, color: "rgba(244,236,220,0.28)", dashed: true });
        const minPrimary = allVals.length ? Math.min(...allVals) : 0;
        if (softLimitPct !== null && !linesOverlap && minPrimary <= -(softLimitPct * 0.5)) {
          rLines.push({
            label: `${softLinePrefix} -${formatLimitPctClean(softLimitPct)}`,
            yVal: -softLimitPct,
            color: "#E0A84B",
            dashed: true,
          });
        }
        if (hardLimitPct !== null && minPrimary <= -(hardLimitPct * 0.55)) {
          rLines.push({
            label: `${linesOverlap ? `${softLinePrefix}/${hardLinePrefix}` : hardLinePrefix} -${formatLimitPctClean(hardLimitPct)}`,
            yVal: -hardLimitPct,
            color: downHex,
            dashed: false,
          });
        }
      } else {
        // 多日視圖（ALL/7D/30D）基準改對照區間期初點，避免將「今日日切」橫切前幾天曲線；24H 則標示今日日切基準
        if (multiDay && primaryValues.length >= 2 && Number.isFinite(primaryValues[0])) {
          const openVal = primaryValues[0];
          rLines.push({
            label: masked ? "期初 •••" : `期初 $${Math.round(openVal).toLocaleString("en-US")}`,
            yVal: openVal,
            color: "rgba(244,236,220,0.22)",
            dashed: true,
          });
        } else if (dayBaseline && dayBaseline > 0) {
          rLines.push({
            label: "日切基準",
            yVal: dayBaseline,
            color: "rgba(244,236,220,0.32)",
            dashed: true,
          });
        }
        if (dayBaseline && dayBaseline > 0) {
          if (softLimitPct !== null && !linesOverlap) {
            rLines.push({
              label: `${softLinePrefix} -${formatLimitPctClean(softLimitPct)}`,
              yVal: dayBaseline * (1 - softLimitPct / 100),
              color: "#E0A84B",
              dashed: true,
            });
          }
          if (hardLimitPct !== null) {
            rLines.push({
              label: `${linesOverlap ? `${softLinePrefix}/${hardLinePrefix}` : hardLinePrefix} -${formatLimitPctClean(hardLimitPct)}`,
              yVal: dayBaseline * (1 - hardLimitPct / 100),
              color: "var(--bad)",
              dashed: false,
            });
          }
        }
      }
    }

    if (allVals.length === 0) {
      return { yMin: 0, yMax: 1, riskLines: rLines, useLogY: false, niceYTicks: [1, 0.5, 0] };
    }
    let lo = Math.min(...allVals);
    let hi = Math.max(...allVals);
    const spanRaw = Math.max(hi - lo, Math.abs(hi) * 0.004, compareMode ? 0.4 : 20);
    for (const rl of rLines) {
      if (rl.yVal >= lo - spanRaw * 1.8 && rl.yVal <= hi + spanRaw * 1.8) {
        lo = Math.min(lo, rl.yVal);
        hi = Math.max(hi, rl.yVal);
      }
    }

    const canLog = flags.logScale && !compareMode && lo > 0 && hi > lo;
    if (canLog) {
      const pad = Math.max((hi - lo) * 0.14, 10);
      const finLo = Math.max(1e-6, lo - pad);
      const finHi = hi + pad;
      const fracs = plotH < 105 ? [0, 0.5, 1] : [0, 0.25, 0.5, 0.75, 1];
      const logMin = Math.log(finLo);
      const logMax = Math.log(finHi);
      const ticks = fracs.map((f) => Math.exp(logMax - f * (logMax - logMin)));
      return { yMin: finLo, yMax: finHi, riskLines: rLines, useLogY: true, niceYTicks: ticks };
    }

    const desiredTicks = plotH < 115 ? 3 : plotH < 215 ? 5 : plotH < 320 ? 6 : 7;
    const nice = computeNiceYAxis(lo, hi, desiredTicks, compareMode);
    return {
      yMin: nice.yMin,
      yMax: nice.yMax,
      riskLines: rLines,
      useLogY: false,
      niceYTicks: nice.ticks,
    };
  }, [
    primaryValues,
    benchmarkSeries,
    strategySeries,
    alphaSeries,
    flags.showRiskLines,
    flags.logScale,
    hiddenLayerIds,
    focusedInstance,
    compareMode,
    dayBaseline,
    multiDay,
    masked,
    pf,
    softLimitPct,
    hardLimitPct,
    plotH,
    downHex,
  ]);

  const toXByTime = (t: number) =>
    timeSpanMs > 0 ? padL + ((t - minT) / timeSpanMs) * plotW : padL;

  const toX = (i: number) => {
    if (primaryValues.length <= 1) return padL;
    if (timeSpanMs > 0 && times[i] !== undefined) return toXByTime(times[i]);
    return padL + (i / (primaryValues.length - 1)) * plotW;
  };

  const toY = (v: number) => {
    if (useLogY && v > 0) {
      const logMin = Math.log(yMin);
      const logMax = Math.log(yMax);
      return padT + (1 - (Math.log(v) - logMin) / Math.max(1e-9, logMax - logMin)) * plotH;
    }
    return padT + (1 - (v - yMin) / Math.max(1e-9, yMax - yMin)) * plotH;
  };

  const ddFloor = Math.min(-0.5, maxDdPct * 1.25);
  const toDdY = (ddVal: number) => {
    const ratio = Math.max(0, Math.min(1, ddVal / ddFloor));
    return ddTop + ratio * ddH;
  };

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

  const hwmPathD = hwmValues.length >= 2 ? buildPath(hwmValues) : "";

  const ddLineD = useMemo(() => {
    if (!showDdPane) return "";
    let d = "";
    for (let i = 0; i < drawdownValues.length; i++) {
      d += `${i === 0 ? "M" : "L"}${toX(i).toFixed(2)} ${toDdY(drawdownValues[i]).toFixed(2)}`;
    }
    return d;
  }, [showDdPane, drawdownValues, plotW, ddTop, ddH, ddFloor]);

  const ddAreaD =
    showDdPane && ddLineD
      ? `${ddLineD} L${toX(drawdownValues.length - 1).toFixed(2)} ${ddTop.toFixed(2)} L${toX(0).toFixed(2)} ${ddTop.toFixed(2)} Z`
      : "";

  const firstVal = primaryValues.length ? primaryValues[0] : null;
  const lastVal = primaryValues.length ? primaryValues[primaryValues.length - 1] : null;
  const isPositiveTrend = firstVal !== null && lastVal !== null ? lastVal >= firstVal : true;
  const mainStroke = focusedBot
    ? focusedBot.color
    : focusedInstance
    ? STRATEGY_COLOR[focusedInstance.strategy_id] ?? "var(--v2-accent)"
    : isPositiveTrend
    ? "var(--v2-accent)"
    : "var(--v2-down)";

  // 目前實際存在且可見、具備視覺圖元可高亮的圖層集合（防刪除／隱藏後孤兒 ID 卡死反灰）
  const isolatableLayerIds = useMemo(() => {
    const set = new Set<string>(["__main__"]);
    for (const o of overlays) {
      if (!hiddenLayerIds.has(o.instId)) set.add(o.instId);
    }
    for (const sid of strategyOverlays) {
      const id = `bot:${sid}`;
      if (!hiddenLayerIds.has(id)) set.add(id);
    }
    if (showDdPane) set.add("layer:dd");
    if (flags.showHwm && !hiddenLayerIds.has("layer:hwm")) set.add("layer:hwm");
    if (flags.showFills && !hiddenLayerIds.has("layer:fills")) set.add("layer:fills");
    if (flags.showAlpha && overlays.length > 0 && !hiddenLayerIds.has("layer:alpha")) {
      set.add("layer:alpha");
    }
    return set;
  }, [
    overlays,
    strategyOverlays,
    hiddenLayerIds,
    showDdPane,
    flags.showHwm,
    flags.showFills,
    flags.showAlpha,
  ]);

  const effectiveIsolatedLayerId =
    isolatedLayerId && isolatableLayerIds.has(isolatedLayerId) ? isolatedLayerId : null;

  useEffect(() => {
    if (isolatedLayerId && !isolatableLayerIds.has(isolatedLayerId)) {
      setIsolatedLayerId(null);
    }
  }, [isolatedLayerId, isolatableLayerIds]);

  // 懸停圖層膠囊獨立高亮（Isolate）透明度計算
  const seriesOpacity = (layerId: string, baseOpacity = 1) => {
    if (!effectiveIsolatedLayerId) return baseOpacity;
    return effectiveIsolatedLayerId === layerId ? 1 : 0.16;
  };

  // 右側末端防撞標籤
  const endTags = useMemo(() => {
    if (primaryValues.length < 2) return [];
    const list: Array<{ id: string; label: string; valueText: string; y: number; color: string }> =
      [];
    const lastMain = primaryValues[primaryValues.length - 1];
    if (Number.isFinite(lastMain)) {
      list.push({
        id: "__main__",
        label: focusedBot?.name ?? (focusedInstance ? "策略" : "帳戶"),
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
            label: ss.label.slice(0, 4),
            valueText: `${lv >= 0 ? "+" : ""}${lv.toFixed(1)}%`,
            y: toY(lv),
            color: ss.color,
          });
        }
      }
      if (alphaSeries) {
        const lv = alphaSeries.values[alphaSeries.values.length - 1];
        if (lv !== null && lv !== undefined && Number.isFinite(lv)) {
          list.push({
            id: alphaSeries.id,
            label: "α",
            valueText: `${lv >= 0 ? "+" : ""}${lv.toFixed(1)}%`,
            y: toY(lv),
            color: alphaSeries.color,
          });
        }
      }
    }
    return resolveTagCollisions(list, padT + 8, padT + plotH - 8, 18);
  }, [
    primaryValues,
    benchmarkSeries,
    strategySeries,
    alphaSeries,
    compareMode,
    focusedBot,
    focusedInstance,
    masked,
    mainStroke,
    yMin,
    yMax,
    plotH,
    useLogY,
  ]);

  const activeIdx =
    hoverIdx !== null && hoverIdx >= 0 && hoverIdx < primaryCurve.length ? hoverIdx : null;
  const activePoint = activeIdx !== null ? primaryCurve[activeIdx] : null;
  const nearbyFills = useMemo(() => {
    if (activeIdx === null || fillDots.length === 0) return [];
    return fillDots.filter((f) => Math.abs(f.idx - activeIdx) <= 2);
  }, [activeIdx, fillDots]);

  const clearLayerUiState = (layerId: string) => {
    setIsolatedLayerId((cur) => (cur === layerId ? null : cur));
    setHiddenLayerIds((prev) => {
      if (!prev.has(layerId)) return prev;
      const next = new Set(prev);
      next.delete(layerId);
      return next;
    });
  };

  const handleUpdateFlags = (patch: Partial<ChartLayerFlags>) => {
    setFlags((prev) => ({ ...prev, ...patch }));
    if (patch.showDrawdown === false) clearLayerUiState("layer:dd");
    if (patch.showHwm === false) clearLayerUiState("layer:hwm");
    if (patch.showFills === false) clearLayerUiState("layer:fills");
    if (patch.showAlpha === false) clearLayerUiState("layer:alpha");
    if (patch.logScale === false) clearLayerUiState("layer:log");
  };

  const handleToggleOverlay = (instId: string, base: string) => {
    setOverlays((prev) => {
      if (prev.some((x) => x.instId === instId)) {
        clearLayerUiState(instId);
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
    setStrategyOverlays((prev) => {
      if (prev.includes(sid)) {
        clearLayerUiState(`bot:${sid}`);
        return prev.filter((x) => x !== sid);
      }
      return [...prev, sid];
    });
  };

  const toggleHideLayer = (id: string) => {
    setHiddenLayerIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) {
        next.delete(id);
      } else {
        next.add(id);
        setIsolatedLayerId((cur) => (cur === id ? null : cur));
      }
      return next;
    });
  };

  const handleResetLayers = () => {
    setOverlays([]);
    setStrategyOverlays([]);
    setFocusedStrategyId(null);
    setFlags(DEFAULT_LAYER_FLAGS);
    setHiddenLayerIds(new Set());
    setIsolatedLayerId(null);
  };

  // 圖層計數（給統一「圖層」按鈕顯示）
  const activeLayerCount =
    overlays.length +
    strategyOverlays.length +
    (flags.showRiskLines ? 1 : 0) +
    (flags.showDrawdown ? 1 : 0) +
    (flags.showHwm ? 1 : 0) +
    (flags.showFills ? 1 : 0) +
    (flags.showAlpha && overlays.length > 0 ? 1 : 0) +
    (flags.logScale ? 1 : 0);

  // On-Chart Layer HUD 膠囊清單
  const hudLayers = useMemo(() => {
    const items: Array<{
      id: string;
      label: string;
      color: string;
      valueText?: string;
      loading?: boolean;
      error?: string;
      isolatable?: boolean;
      onRemove: () => void;
    }> = [];

    for (const o of overlays) {
      const bs = benchmarkSeries.find((x) => x.id === o.instId);
      const lv = bs?.values[bs.values.length - 1];
      items.push({
        id: o.instId,
        label: o.base,
        color: o.color,
        valueText:
          lv !== null && lv !== undefined ? `${lv >= 0 ? "+" : ""}${lv.toFixed(1)}%` : undefined,
        loading: loadingIds.has(o.instId),
        error: errorByInst[o.instId],
        onRemove: () => handleToggleOverlay(o.instId, o.base),
      });
    }

    for (const sid of strategyOverlays) {
      const bot = botByStrategy.get(sid);
      const ss = strategySeries.find((x) => x.sid === sid);
      const lv = ss?.values[ss.values.length - 1];
      items.push({
        id: `bot:${sid}`,
        label: bot?.name ?? STRATEGY_SHORT_NAME[sid] ?? sid,
        color: bot?.color ?? STRATEGY_COLOR[sid] ?? "#989286",
        valueText:
          lv !== null && lv !== undefined ? `${lv >= 0 ? "+" : ""}${lv.toFixed(1)}%` : undefined,
        onRemove: () => toggleStrategyOverlay(sid),
      });
    }

    if (flags.showDrawdown) {
      items.push({
        id: "layer:dd",
        label: "回撤",
        color: downHex,
        valueText: `${maxDdPct.toFixed(2)}%`,
        isolatable: showDdPane,
        onRemove: () => handleUpdateFlags({ showDrawdown: false }),
      });
    }

    if (flags.showHwm) {
      items.push({
        id: "layer:hwm",
        label: "HWM",
        color: "#C8A96E",
        onRemove: () => handleUpdateFlags({ showHwm: false }),
      });
    }

    if (flags.showFills) {
      items.push({
        id: "layer:fills",
        label: "成交",
        color: upHex,
        valueText: `${fillDots.length}`,
        onRemove: () => handleUpdateFlags({ showFills: false }),
      });
    }

    if (flags.showAlpha && overlays.length > 0) {
      const lv = alphaSeries?.values[alphaSeries.values.length - 1];
      items.push({
        id: "layer:alpha",
        label: `Alpha vs ${overlays[0].base}`,
        color: "#4CC3D1",
        valueText:
          lv !== null && lv !== undefined ? `${lv >= 0 ? "+" : ""}${lv.toFixed(1)}%` : undefined,
        onRemove: () => handleUpdateFlags({ showAlpha: false }),
      });
    }

    if (flags.logScale && !compareMode) {
      items.push({
        id: "layer:log",
        label: "對數軸",
        color: "#B9C2CF",
        isolatable: false,
        onRemove: () => handleUpdateFlags({ logScale: false }),
      });
    }

    return items;
  }, [
    overlays,
    benchmarkSeries,
    loadingIds,
    errorByInst,
    strategyOverlays,
    botByStrategy,
    strategySeries,
    flags,
    maxDdPct,
    fillDots.length,
    alphaSeries,
    compareMode,
    upHex,
    downHex,
  ]);

  const maskMoney = (v: number | null, sign = false) =>
    masked ? "••••••" : fmtUsdt(v, { sign }) ?? "未取得";

  const isWide = cardW >= 520;
  const isTightWide = isWide && cardW < 680;
  const isNarrowLeftCol = isWide && cardW < 760;
  const riskMetrics = useMemo(
    () =>
      computeEquityRiskMetrics({
        softLimitPct,
        hardLimitPct,
        baselineKnown,
        dayBaseline,
        headlineEquity,
        dayPct,
        focusedInstance: Boolean(focusedInstance),
      }),
    [softLimitPct, hardLimitPct, baselineKnown, dayBaseline, headlineEquity, dayPct, focusedInstance],
  );
  const { lossUsedRatio, remainingLossBufferUsd } = riskMetrics;

  const showRiskProgressBar =
    (!pf && softLimitPct !== null) ||
    Boolean(pf && (pfData?.kill_switch_engaged || pfData?.hard_latched || pfData?.disaster_latched)) ||
    (baselineKnown && dayPct !== null && dayPct < 0);

  // 統一 9 階連續高度引擎（0..8）：每降 1 階僅平緩收斂 ~45px 內容，零大斷崖空白；並以 useLayoutEffect 實測溢位逐階精準微調，零裁切
  // 冷開尚未取得首筆組合帳本前先預留日損進度槽高度，避免資料到達時 L4->L3 切換觸發整卡 padding 跳動（CLS）
  const [levelClamp, setLevelClamp] = useState(0);
  const reserveRiskBar = showRiskProgressBar || Boolean(pf && !pfData && !focusedInstance);
  const rawLayoutLevel: 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 = !isWide
    ? 6
    : computeEquityLayoutLevel(leftLiveH, fontScale, reserveRiskBar);

  useEffect(() => {
    setLevelClamp(0);
  }, [leftLiveH, cardW, reserveRiskBar, fontScale, isWide, Boolean(freshness?.alertMessage)]);

  const effectiveLevel = Math.max(0, rawLayoutLevel - levelClamp) as 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8;

  const useSafeLayoutEffect = typeof window !== "undefined" ? useLayoutEffect : useEffect;
  useSafeLayoutEffect(() => {
    if (!isWide || isSidebarAnimating()) return;
    const el = leftBoxRef.current;
    if (!el || el.clientHeight <= 0) return;
    if (el.scrollHeight > el.clientHeight + 1 && effectiveLevel > 0) {
      setLevelClamp((c) => c + 1);
    }
  });

  // 由單一 effectiveLevel (0..8) 推導全部漸進呈現旗標，徹底杜絕雙系統打架
  const isMicroH = effectiveLevel <= 1;
  const isCompactH = effectiveLevel <= 3;
  const isExpandedH = effectiveLevel >= 7;
  const showStructureLegend = effectiveLevel >= 1;
  const showMicroSecondRow = effectiveLevel === 1;
  const showRiskBaselineRow = effectiveLevel >= 3;
  const showSecondLedgerRow = effectiveLevel >= 3;
  const showRiskBuffer = effectiveLevel >= 5;
  const showRangeStats = effectiveLevel >= 6;
  const showStructureDetails = effectiveLevel >= 7;
  const showPortfolioBrief = effectiveLevel >= 8;
  const isSpacious = effectiveLevel >= 6;
  const isTallExpanded = effectiveLevel >= 8;
  const effectiveDetailTier = Math.max(0, effectiveLevel - 4) as 0 | 1 | 2 | 3 | 4;
  const scaleTierLabel =
    effectiveLevel <= 1
      ? "micro"
      : effectiveLevel <= 3
      ? "compact"
      : effectiveLevel <= 6
      ? "full"
      : "expanded";

  // 日損風控狀態語意色（系統安全／鎖定採固定 --ok / --bad，絕不隨台股紅漲綠跌反轉）
  const riskTone = useMemo(() => {
    const isLocked = Boolean(
      pf && (pfData?.kill_switch_engaged || pfData?.hard_latched || pfData?.disaster_latched),
    );
    const hitSoft =
      softLimitPct !== null && dayPct !== null && dayPct < 0 && Math.abs(dayPct) >= softLimitPct;
    if (isLocked || hitSoft || (lossUsedRatio !== null && lossUsedRatio >= 85)) {
      return { dot: "var(--bad)", text: "var(--bad)", bar: "var(--bad)" };
    }
    if (lossUsedRatio !== null && lossUsedRatio >= 50) {
      return { dot: "var(--v2-warn)", text: "var(--v2-warn)", bar: "var(--v2-warn)" };
    }
    if (lossUsedRatio !== null && dayPct !== null && dayPct < 0) {
      return { dot: "var(--v2-accent)", text: "var(--v2-fg)", bar: "var(--v2-accent)" };
    }
    if (effectiveMaxLimitPct !== null && baselineKnown && dayPct !== null && dayPct >= 0) {
      return { dot: "var(--ok)", text: "var(--ok)", bar: "var(--ok)" };
    }
    return { dot: "var(--v2-dim)", text: "var(--v2-muted)", bar: "var(--v2-dim)" };
  }, [
    pf,
    pfData?.kill_switch_engaged,
    pfData?.hard_latched,
    pfData?.disaster_latched,
    lossUsedRatio,
    dayPct,
    softLimitPct,
    effectiveMaxLimitPct,
    baselineKnown,
  ]);

  // X 軸金融整點刻度（依圖表寬度自適應 3–7 格，放大時自然展開更多時間標尺）
  const xTicks = useMemo(() => {
    if (times.length < 2) return [];
    const maxCount = plotW >= 720 ? 7 : plotW >= 520 ? 6 : plotW >= 360 ? 5 : 3;
    if (timeSpanMs > 0) {
      return computeCleanXTicks(minT, maxT, maxCount, multiDay).map((tk) => {
        const x = toXByTime(tk.t);
        const anchor: "start" | "middle" | "end" =
          x < padL + 36 ? "start" : x > padL + plotW - 36 ? "end" : "middle";
        return { x, text: tk.text, anchor };
      });
    }
    const count = Math.min(maxCount, times.length);
    const out: Array<{ x: number; text: string; anchor: "start" | "middle" | "end" }> = [];
    for (let k = 0; k < count; k++) {
      const idx = Math.round((k / Math.max(1, count - 1)) * (times.length - 1));
      const t = times[idx];
      const text = multiDay ? formatDateTime(t).slice(0, 11) : formatClock(t, false);
      out.push({
        x: toX(idx),
        text,
        anchor: k === 0 ? "start" : k === count - 1 ? "end" : "middle",
      });
    }
    return out;
  }, [times, minT, maxT, timeSpanMs, plotW, multiDay]);

  // 主圖 Y 軸刻度（來自 Nice Numbers / 對數座標）
  const yTickValues = useMemo(
    () =>
      niceYTicks.map((val) => ({
        val,
        y: Math.round(toY(val)) + 0.5,
      })),
    [niceYTicks, yMin, yMax, useLogY, plotH, padT]
  );

  // 環境副標籤（正常態精簡整合進標題列去重複行；斷線／過期舊快照時顯示完整警語防誤判為即時）
  const headerSubLabel = focusedInstance
    ? isZh
      ? "策略累計損益"
      : "Bot PnL"
    : pf?.showcase
    ? "OKX 實盤預覽 · 示範"
    : pf
    ? freshness?.isOffline || freshness?.isStale
      ? "模擬盤總權益（USDT · 舊快照）"
      : "模擬盤 · USDT"
    : "本機模擬 · USDT";

  return (
    <div
      ref={wrapRef}
      data-testid="v2-equity-card"
      data-scale-tier={scaleTierLabel}
      data-layout-level={effectiveLevel}
      className="flex h-full min-h-0 flex-col"
    >
      {/* 卡片標頭：統一 V2CardHeader（44px 單行無硬底線、窄卡隱藏副標防折行） */}
      <V2CardHeader
        compact={stableCardSize.height < 280}
        keepTitleInTabs={Boolean(focusedInstance)}
        title={
          focusedInstance
            ? `${focusedBot?.name ?? STRATEGY_SHORT_NAME[focusedInstance.strategy_id] ?? focusedInstance.label} · 聚焦曲線`
            : isZh
            ? "帳戶權益"
            : "Account Equity"
        }
        subtitle={!focusedInstance && cardW >= 420 ? headerSubLabel : undefined}
        leftExtra={
          <>
            {focusedInstance && (
              <button
                type="button"
                data-no-drag
                onClick={() => setFocusedStrategyId(null)}
                className="rounded-md px-2 py-0.5 text-t1 font-medium cursor-pointer shrink-0 whitespace-nowrap"
                style={{ background: "var(--v2-accent-soft)", color: "var(--v2-accent)" }}
              >
                返回全帳戶
              </button>
            )}
            {freshness && (freshness.isOffline || freshness.isStale) && freshness.badgeLabel && (
              <button
                type="button"
                data-no-drag
                data-testid="v2-equity-freshness-badge"
                onClick={() => pf?.reload()}
                title={freshness.alertMessage ?? freshness.badgeLabel}
                className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-t1 font-medium cursor-pointer shrink-0 transition-opacity hover:opacity-90"
                style={{
                  background: freshness.isOffline ? "var(--bad-soft)" : "var(--v2-warn-soft, rgba(224,168,75,0.16))",
                  border: `1px solid ${freshness.isOffline ? "rgba(240,90,103,0.4)" : "rgba(224,168,75,0.4)"}`,
                  color: freshness.isOffline ? "var(--bad)" : "var(--v2-warn)",
                }}
              >
                {freshness.isOffline ? <WifiOff className="size-3 shrink-0" /> : <AlertTriangle className="size-3 shrink-0" />}
                <span>{freshness.badgeLabel}</span>
              </button>
            )}
          </>
        }
        right={
          <>
            <div className="v2-seg shrink-0" role="tablist" aria-label="權益週期">
              {(["24H", "7D", "30D", "ALL"] as RangeKey[]).map((r) => {
                const on = range === r;
                return (
                  <button
                    key={r}
                    type="button"
                    role="tab"
                    aria-selected={on}
                    data-active={on}
                    onClick={() => setRange(r)}
                    className={`v2-seg-btn v2-num ${cardW < 340 ? "!px-1.5" : ""}`}
                  >
                    {r}
                  </button>
                );
              })}
            </div>

            <ChartLayersTrigger
              overlays={overlays}
              onToggleOverlay={handleToggleOverlay}
              instances={pfData?.instances ?? []}
              strategyOverlays={strategyOverlays}
              focusedStrategyId={focusedStrategyId}
              onToggleStrategyOverlay={toggleStrategyOverlay}
              onFocusStrategy={setFocusedStrategyId}
              flags={flags}
              onUpdateFlags={handleUpdateFlags}
              onResetAll={handleResetLayers}
              activeCount={activeLayerCount}
              isPortfolio={Boolean(pf)}
            />
          </>
        }
      />

      {/* 後端斷線或超過 2 個輪詢週期未更新警示橫幅（即使 sessionStorage 有舊快照也強制提示，絕不偽裝即時） */}
      {freshness?.alertMessage && (
        <div
          role={freshness.isOffline ? "alert" : "status"}
          data-testid="v2-equity-error-alert"
          className="mx-4 mt-2 flex shrink-0 flex-wrap items-center justify-between gap-2 rounded-md px-2.5 py-1.5 text-t1"
          style={{
            background: freshness.isOffline ? "var(--bad-soft)" : "rgba(224, 168, 75, 0.12)",
            border: `1px solid ${freshness.isOffline ? "rgba(240, 90, 103, 0.35)" : "rgba(224, 168, 75, 0.35)"}`,
            color: freshness.isOffline ? "var(--bad)" : "var(--v2-warn)",
          }}
        >
          <span className="inline-flex items-center gap-1.5 min-w-0">
            {freshness.isOffline ? <WifiOff className="size-3.5 shrink-0" /> : <AlertTriangle className="size-3.5 shrink-0" />}
            <span>{freshness.alertMessage}</span>
          </span>
          {pf && !pf.showcase && (
            <button
              type="button"
              onClick={() => pf.reload()}
              className="inline-flex items-center gap-1 rounded px-2 py-0.5 text-t1 font-medium cursor-pointer shrink-0 hover:bg-white/[0.08]"
              style={{ border: "1px solid currentColor" }}
            >
              <RefreshCw className="size-3" />
              <span>重新同步</span>
            </button>
          )}
        </div>
      )}

      {/* 主體：靜謐雙欄精修（左欄彈性上下限 clamp(248px, 28%, 356px) 配 1px 收束縱線，放大不空洞不拉散） */}
      <div
        className={`flex-1 min-h-0 grid ${
          isWide ? "overflow-hidden" : "grid-cols-1 overflow-y-auto v2-scroll"
        }`}
        style={
          isWide
            ? {
                gridTemplateColumns: isTightWide
                  ? "minmax(212px, 40%) minmax(0, 1fr)"
                  : "clamp(248px, 28%, 356px) minmax(0, 1fr)",
              }
            : undefined
        }
      >
        {/* 左欄：總權益與沉靜資金條 → 9階平滑漸進細節（每縮一階僅收斂~45px，杜絕裁切與大空白） */}
        <div
          ref={leftBoxRef}
          data-testid="v2-equity-left"
          data-detail-tier={effectiveDetailTier}
          data-layout-level={effectiveLevel}
          className={`${
            isWide
              ? "flex min-h-0 flex-col overflow-hidden border-r border-white/[0.055]"
              : "border-b border-white/[0.055]"
          } ${
            effectiveLevel <= 1
              ? "px-4 py-2 gap-2"
              : effectiveLevel <= 3
              ? "px-4 py-2 gap-2"
              : isTallExpanded
              ? "px-5 py-5 gap-4"
              : isExpandedH
              ? "px-5 py-4 gap-3.5"
              : "px-5 py-3.5 gap-3"
          }`}
        >
          {/* 1. 總權益與今日損益（金額同行右側接隱私小眼睛，零多餘重複小標） */}
          <div>
            {isMicroH ? (
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-baseline gap-2 flex-wrap min-w-0">
                  <span className="v2-num v2-display text-lg font-bold tracking-tight text-foreground leading-none">
                    {maskMoney(headlineEquity, Boolean(focusedInstance))}
                  </span>
                  <span
                    className="v2-num text-t1 font-semibold leading-none"
                    style={{
                      color:
                        dayPnl === null
                          ? "var(--v2-muted)"
                          : dayPnl >= 0
                          ? "var(--v2-up)"
                          : "var(--v2-down)",
                    }}
                  >
                    {maskMoney(dayPnl, true)} ({fmtPct(dayPct, { sign: true }) ?? "—"})
                  </span>
                </div>
                <V2Tooltip label={masked ? "顯示全站金額" : "隱藏全站金額"} side="left">
                  <button
                    type="button"
                    onClick={togglePrivacyMasked}
                    aria-label="隱藏或顯示金額"
                    className="touch-hit rounded-md p-1 -mr-1 text-muted-foreground/70 hover:text-foreground hover:bg-white/[0.06] transition-colors cursor-pointer shrink-0"
                  >
                    {masked ? <EyeOff className="size-3.5" /> : <Eye className="size-3.5" />}
                  </button>
                </V2Tooltip>
              </div>
            ) : (
              <>
                <div className="flex items-center justify-between gap-2">
                  <div
                    className={`v2-num v2-display font-bold tracking-tight text-foreground leading-none truncate ${
                      isCompactH
                        ? "text-xl"
                        : isExpandedH || cardW >= 1020
                        ? "text-3xl"
                        : "text-2xl"
                    }`}
                  >
                    {maskMoney(headlineEquity, Boolean(focusedInstance))}
                  </div>
                  <V2Tooltip label={masked ? "顯示全站金額" : "隱藏全站金額"} side="left">
                    <button
                      type="button"
                      onClick={togglePrivacyMasked}
                      aria-label="隱藏或顯示金額"
                      className="touch-hit rounded-md p-1 -mr-1 text-muted-foreground/70 hover:text-foreground hover:bg-white/[0.06] transition-colors cursor-pointer shrink-0"
                    >
                      {masked ? <EyeOff className="size-3.5" /> : <Eye className="size-3.5" />}
                    </button>
                  </V2Tooltip>
                </div>

                <div className={`${isCompactH ? "mt-1.5" : "mt-2"} flex items-baseline gap-1.5 flex-wrap`}>
                  <span
                    className={`v2-num inline-flex items-center gap-1 font-semibold whitespace-nowrap ${
                      isSpacious ? "text-t3" : "text-t2"
                    }`}
                    style={{
                      color:
                        dayPnl === null
                          ? "var(--v2-muted)"
                          : dayPnl >= 0
                          ? "var(--v2-up)"
                          : "var(--v2-down)",
                    }}
                  >
                    <span>{maskMoney(dayPnl, true)}</span>
                    <span>({fmtPct(dayPct, { sign: true }) ?? "—"})</span>
                  </span>
                  {!(isCompactH && isNarrowLeftCol) && (
                    <span className="text-t1 text-muted-foreground/80 whitespace-nowrap">
                      {isZh ? "今日" : "Today"}
                    </span>
                  )}
                </div>
              </>
            )}

            {/* 沉靜瑞士色階 100% 資金結構條（L0 僅純色條、L1-L6 含圖例、L7+ 展開 3 行金額明細；冷開載入前保留等高骨架防 CLS） */}
            {!focusedInstance && (structureSegments.length > 0 || (pf && !pfData)) && (
              <div
                className={`${isMicroH ? "mt-1.5 space-y-1" : isCompactH ? "mt-1.5 space-y-1" : "mt-2.5 space-y-1.5"}`}
                data-testid="v2-equity-structure-bar"
              >
                <div className="flex h-1.5 w-full overflow-hidden rounded-full gap-[2px] bg-white/[0.05]">
                  {structureSegments.map((seg) => (
                    <V2Tooltip
                      key={seg.id}
                      label={`${seg.label}: ${masked ? "••••" : fmtUsdt(seg.value) ?? "—"} (${seg.pct.toFixed(1)}%)`}
                      side="top"
                    >
                      <div
                        onMouseEnter={() => setHoveredScale(seg.id)}
                        onMouseLeave={() => setHoveredScale(null)}
                        style={{
                          width: `${Math.max(seg.pct, seg.value > 0 ? 2 : 0)}%`,
                          background: seg.color,
                          opacity: hoveredScale && hoveredScale !== seg.id ? 0.3 : 0.96,
                        }}
                        className="h-full rounded-full transition-opacity cursor-pointer"
                      />
                    </V2Tooltip>
                  ))}
                </div>

                {structureSegments.length === 0 ? (
                  showStructureLegend && (
                    <div className="flex items-center gap-3 text-t1 text-muted-foreground/40 select-none" aria-hidden="true">
                      <span>現貨 —</span>
                      <span>凍結 —</span>
                      <span>可用 —</span>
                    </div>
                  )
                ) : showStructureDetails ? (
                  <div className="pt-1 space-y-1" data-testid="v2-equity-structure-details">
                    {structureSegments.map((seg) => {
                      const active = hoveredScale === seg.id;
                      return (
                        <div
                          key={seg.id}
                          onMouseEnter={() => setHoveredScale(seg.id)}
                          onMouseLeave={() => setHoveredScale(null)}
                          className="flex items-center justify-between gap-2 text-t1 transition-opacity cursor-pointer"
                          style={{ opacity: hoveredScale && !active ? 0.45 : 1 }}
                        >
                          <span className="inline-flex items-center gap-1.5 text-muted-foreground min-w-0 truncate">
                            <span
                              className="size-1.5 rounded-full shrink-0"
                              style={{ background: seg.color }}
                            />
                            <span className={active ? "text-foreground" : undefined}>{seg.label}</span>
                          </span>
                          <span className="v2-num text-foreground/90 whitespace-nowrap shrink-0">
                            {masked ? "••••" : fmtUsdt(seg.value, { digits: 0 }) ?? "—"}
                            <span className="ml-1.5 text-muted-foreground">{seg.pctInt}%</span>
                          </span>
                        </div>
                      );
                    })}
                  </div>
                ) : showStructureLegend ? (
                  <div className="flex items-center justify-between gap-2 text-t1 text-muted-foreground">
                    {activeScaleSeg ? (
                      <>
                        <span className="inline-flex items-center gap-1.5 text-foreground">
                          <span
                            className="size-1.5 rounded-full shrink-0"
                            style={{ background: activeScaleSeg.color }}
                          />
                          <span>{activeScaleSeg.label}</span>
                        </span>
                        <span className="v2-num text-foreground">
                          {masked ? "••••" : fmtUsdt(activeScaleSeg.value, { digits: 0 }) ?? "—"} (
                          {activeScaleSeg.pct.toFixed(1)}%)
                        </span>
                      </>
                    ) : (
                      <div
                        className={`flex items-center w-full ${
                          isCompactH && isNarrowLeftCol
                            ? "flex-nowrap gap-x-2 overflow-hidden"
                            : "flex-wrap gap-x-3 gap-y-0.5"
                        }`}
                      >
                        {structureSegments
                          .slice(0, isMicroH || (isCompactH && isNarrowLeftCol) ? 3 : 4)
                          .map((seg) => (
                            <span
                              key={seg.id}
                              onMouseEnter={() => setHoveredScale(seg.id)}
                              onMouseLeave={() => setHoveredScale(null)}
                              className="inline-flex items-center gap-1 whitespace-nowrap shrink-0 cursor-pointer hover:text-foreground transition-colors"
                            >
                              <span
                                className="size-1.5 rounded-full shrink-0"
                                style={{ background: seg.color }}
                              />
                              <span>{seg.label}</span>
                              <span className="v2-num text-foreground/85">{seg.pctInt}%</span>
                            </span>
                          ))}
                      </div>
                    )}
                  </div>
                ) : null}
              </div>
            )}
          </div>

          {/* 微型態（L0 單行 / L1 雙行緊湊摘要，統一 riskTone 語意色不再微虧亮綠） */}
          {isMicroH ? (
            <div className="pt-1.5 border-t border-white/[0.055] space-y-1.5 text-t1">
              <div className="flex items-center justify-between gap-2">
                <span className="text-muted-foreground truncate">
                  槓桿{" "}
                  <strong className="v2-num text-foreground font-semibold">
                    {pf
                      ? fig?.effectiveLeverage !== null && fig?.effectiveLeverage !== undefined
                        ? `${fig.effectiveLeverage.toFixed(2)}x`
                        : "—"
                      : summary?.effective_leverage
                      ? `${toPlotNumber(summary.effective_leverage).toFixed(2)}x`
                      : "—"}
                  </strong>
                </span>
                <div className="inline-flex items-center gap-1.5 shrink-0">
                  <span className="size-1.5 rounded-full shrink-0" style={{ background: riskTone.dot }} />
                  <span
                    data-testid="v2-equity-loss-usage-micro"
                    className="font-medium"
                    style={{ color: riskTone.text }}
                  >
                    {pf && pfData?.kill_switch_engaged && pfData?.hard_latched ? (
                      "總開關 + 硬日損鎖定"
                    ) : pf && pfData?.kill_switch_engaged && pfData?.disaster_latched ? (
                      "總開關 + 停新增鎖定"
                    ) : pf && pfData?.kill_switch_engaged ? (
                      "Kill-Switch 鎖定"
                    ) : pf && pfData?.hard_latched ? (
                      "硬日損鎖定"
                    ) : pf && pfData?.disaster_latched ? (
                      "停新增鎖定"
                    ) : effectiveMaxLimitPct === null ? (
                      "門檻未知"
                    ) : !baselineKnown || dayPct === null ? (
                      <>
                        日損耗 <data className="v2-num">—</data>
                      </>
                    ) : dayPct >= 0 ? (
                      "風控安全"
                    ) : lossUsedRatio !== null ? (
                      <>
                        日損耗{" "}
                        <data className="v2-num">
                          {lossUsedRatio > 0 && lossUsedRatio < 1
                            ? "<1%"
                            : `${lossUsedRatio.toFixed(0)}%`}
                        </data>
                      </>
                    ) : (
                      <>
                        日損耗 <data className="v2-num">—</data>
                      </>
                    )}
                  </span>
                </div>
              </div>

              {showMicroSecondRow && (
                <div className="flex items-center justify-between gap-2">
                  <span className="text-muted-foreground truncate">
                    未實現{" "}
                    <strong
                      className="v2-num font-semibold"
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
                        : maskMoney(
                            summary?.unrealized_pnl ? toPlotNumber(summary.unrealized_pnl) : null,
                            true
                          )}
                    </strong>
                  </span>
                  {pf && (
                    <span className="text-muted-foreground whitespace-nowrap shrink-0">
                      掛單{" "}
                      <strong className="v2-num text-foreground font-semibold">
                        {fig?.pendingOrderCount !== null && fig?.pendingOrderCount !== undefined
                          ? `${fig.pendingOrderCount} / ${fig.algoOrderCount ?? 0}`
                          : "—"}
                      </strong>
                    </span>
                  )}
                </div>
              )}
            </div>
          ) : (
            <>
              {/* 2. 日損風控安全墊（L2 精簡無基準行；L3+ 含日切基準；L5+ 顯示剩餘停機緩衝） */}
              <div
                className={`border-t border-white/[0.055] ${
                  isCompactH ? "pt-1.5 space-y-1" : "pt-2.5 space-y-1.5"
                }`}
              >
                <div className="flex items-center justify-between gap-2 text-t1 min-w-0">
                  <div className="inline-flex items-center gap-1.5 min-w-0">
                    <span
                      className="size-1.5 rounded-full shrink-0"
                      style={{ background: riskTone.dot }}
                    />
                    <span
                      data-testid="v2-equity-loss-usage"
                      className="font-medium whitespace-nowrap truncate"
                      style={{ color: riskTone.text }}
                    >
                      {pf && pfData?.kill_switch_engaged && pfData?.hard_latched ? (
                        isNarrowLeftCol ? "總開關 + 硬日損鎖定" : "Kill-Switch + 硬日損已鎖定"
                      ) : pf && pfData?.kill_switch_engaged && pfData?.disaster_latched ? (
                        isNarrowLeftCol ? "總開關 + 停新增鎖定" : "Kill-Switch + 停新增已鎖定"
                      ) : pf && pfData?.kill_switch_engaged ? (
                        "Kill-Switch 已鎖定"
                      ) : pf && pfData?.hard_latched ? (
                        "硬日損已鎖定"
                      ) : pf && pfData?.disaster_latched ? (
                        "停新增已鎖定"
                      ) : effectiveMaxLimitPct === null ? (
                        "門檻未知"
                      ) : !baselineKnown || dayPct === null ? (
                        <>
                          基準未知 · 已消耗 <data className="v2-num">—</data>
                        </>
                      ) : dayPct >= 0 ? (
                        isNarrowLeftCol ? "正收益 · 安全" : "今日正收益 · 安全"
                      ) : lossUsedRatio !== null ? (
                        <>
                          已消耗{" "}
                          <data className="v2-num">
                            {lossUsedRatio > 0 && lossUsedRatio < 1
                              ? "<1%"
                              : `${lossUsedRatio.toFixed(0)}%`}
                          </data>
                        </>
                      ) : (
                        <>
                          已消耗 <data className="v2-num">—</data>
                        </>
                      )}
                    </span>
                  </div>

                  <span
                    data-testid="v2-equity-risk-limit"
                    className="text-muted-foreground whitespace-nowrap shrink-0"
                  >
                    {softLimitPct === null && hardLimitPct === null ? (
                      "門檻未知"
                    ) : softLimitPct !== null && hardLimitPct !== null ? (
                      isNarrowLeftCol ? (
                        pf ? (
                          <>
                            停 <data className="v2-num">-{formatLimitPctClean(softLimitPct)}</data> / 平{" "}
                            <data className="v2-num">-{formatLimitPctClean(hardLimitPct)}</data>
                          </>
                        ) : (
                          <data className="v2-num">
                            -{formatLimitPctClean(softLimitPct)} / -{formatLimitPctClean(hardLimitPct)}
                          </data>
                        )
                      ) : pf ? (
                        <>
                          停新增 <data className="v2-num">-{formatLimitPctClean(softLimitPct)}</data> · 全平{" "}
                          <data className="v2-num">-{formatLimitPctClean(hardLimitPct)}</data>
                        </>
                      ) : (
                        <>
                          Soft <data className="v2-num">-{formatLimitPctClean(softLimitPct)}</data> · Hard{" "}
                          <data className="v2-num">-{formatLimitPctClean(hardLimitPct)}</data>
                        </>
                      )
                    ) : softLimitPct !== null ? (
                      <>
                        {pf ? "停新增 " : "Soft "}
                        <data className="v2-num">-{formatLimitPctClean(softLimitPct)}</data>
                      </>
                    ) : (
                      <>
                        {pf ? "全平 " : "Hard "}
                        <data className="v2-num">-{formatLimitPctClean(hardLimitPct!)}</data>
                      </>
                    )}
                  </span>
                </div>

                {showRiskProgressBar && (
                  <div
                    data-testid="v2-equity-risk-bar"
                    className="relative h-1.5 w-full rounded-full overflow-hidden"
                    style={{ background: "rgba(255,255,255,0.08)" }}
                  >
                    {softLimitPct !== null &&
                      hardLimitPct !== null &&
                      hardLimitPct > 0 &&
                      softLimitPct < hardLimitPct && (
                        <span
                          data-testid="v2-equity-soft-tick"
                          className="absolute top-0 bottom-0 w-[1.5px] z-10"
                          style={{
                            left: `${(softLimitPct / hardLimitPct) * 100}%`,
                            background: "var(--v2-warn)",
                          }}
                        />
                      )}
                    <div
                      className="h-full rounded-full transition-all duration-300"
                      style={{
                        width: `${
                          pf && (pfData?.kill_switch_engaged || pfData?.hard_latched)
                            ? 100
                            : pf && pfData?.disaster_latched
                            ? lossUsedRatio !== null
                              ? Math.max(
                                  lossUsedRatio,
                                  softLimitPct !== null && hardLimitPct !== null && hardLimitPct > 0
                                    ? Math.min(100, (softLimitPct / hardLimitPct) * 100)
                                    : 100,
                                )
                              : 100
                            : lossUsedRatio !== null
                            ? Math.max(lossUsedRatio, dayPct !== null && dayPct < 0 ? 2 : 0)
                            : 0
                        }%`,
                        background: riskTone.bar,
                      }}
                    />
                  </div>
                )}

                {showRiskBaselineRow && (
                  <div className="flex items-center justify-between gap-2 text-t1 text-muted-foreground/80 min-w-0">
                    <span className="truncate">日切基準 </span>
                    <span className="v2-num text-muted-foreground whitespace-nowrap shrink-0">
                      {maskMoney(dayBaseline)}
                    </span>
                  </div>
                )}

                {showRiskBuffer && remainingLossBufferUsd !== null && effectiveMaxLimitPct !== null && (
                  <div
                    data-testid="v2-equity-risk-buffer"
                    className="flex items-center justify-between gap-2 text-t1 text-muted-foreground/75 min-w-0"
                  >
                    <span className="truncate">
                      {pf
                        ? hardLimitPct !== null
                          ? "剩餘全平緩衝"
                          : "剩餘停新增緩衝"
                        : "剩餘停機緩衝"}
                    </span>
                    <span className="v2-num text-muted-foreground whitespace-nowrap shrink-0">
                      {masked ? "••••" : fmtUsdt(remainingLossBufferUsd, { digits: 0 }) ?? "—"}
                      {dayPct !== null && (
                        <span className="ml-1 text-muted-foreground/70">
                          ({Math.max(0, effectiveMaxLimitPct + dayPct).toFixed(1)}%)
                        </span>
                      )}
                    </span>
                  </div>
                )}
              </div>

              {/* 3. 核心帳務網格（L2 僅保留上排核心2格防裁切；L3+ 完整 2×2 四格） */}
              <div
                className={`grid grid-cols-[minmax(0,0.86fr)_minmax(0,1.14fr)] border-t border-white/[0.055] ${
                  isCompactH ? "pt-1.5 gap-x-3 gap-y-1.5" : isExpandedH ? "pt-3.5 gap-x-4 gap-y-3" : "pt-2.5 gap-x-3.5 gap-y-2.5"
                }`}
              >
                <div className="min-w-0">
                  <div className="text-t1 text-muted-foreground truncate">未實現盈虧</div>
                  <div
                    data-testid="v2-equity-upl"
                    className="v2-num mt-0.5 text-t3 font-semibold truncate"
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
                      : maskMoney(
                          summary?.unrealized_pnl ? toPlotNumber(summary.unrealized_pnl) : null,
                          true
                        )}
                  </div>
                </div>

                <div className="min-w-0">
                  <div className="text-t1 text-muted-foreground truncate">
                    {pf ? "有效槓桿" : "已實現損益"}
                  </div>
                  <div
                    data-testid="v2-equity-leverage"
                    className="v2-num mt-0.5 text-t3 font-semibold text-foreground truncate"
                  >
                    {pf
                      ? fig?.effectiveLeverage !== null && fig?.effectiveLeverage !== undefined
                        ? `${fig.effectiveLeverage.toFixed(2)}x`
                        : "—"
                      : maskMoney(
                          summary?.realized_pnl ? toPlotNumber(summary.realized_pnl) : null,
                          true
                        )}
                  </div>
                </div>

                {showSecondLedgerRow && (
                  <>
                    <div className="min-w-0">
                      <div className="text-t1 text-muted-foreground truncate">
                        {pf ? "掛單 / 保護單" : "有效槓桿"}
                      </div>
                      <V2Tooltip
                        label={
                          pf
                            ? fig?.pendingOrderCount !== null && fig?.pendingOrderCount !== undefined
                              ? `現行掛單 ${fig.pendingOrderCount} 筆 · 保護單 ${fig.algoOrderCount ?? 0} 筆${
                                  fig.ordersCount !== null ? `（累計委託 ${fig.ordersCount} 筆）` : ""
                                }`
                              : "尚未取得帳戶掛單與保護單快照"
                            : ""
                        }
                        disabled={!pf}
                        side="top"
                      >
                        <div
                          data-testid="v2-equity-pending-orders"
                          className="v2-num mt-0.5 text-t3 font-semibold text-foreground whitespace-nowrap"
                        >
                          {pf ? (
                            fig?.pendingOrderCount !== null && fig?.pendingOrderCount !== undefined ? (
                              <>
                                <span>{fig.pendingOrderCount}</span>
                                <span className="mx-1 text-muted-foreground/40 font-normal">/</span>
                                <span>{fig.algoOrderCount ?? 0}</span>
                              </>
                            ) : (
                              <span className="text-muted-foreground font-normal">—</span>
                            )
                          ) : summary?.effective_leverage ? (
                            `${toPlotNumber(summary.effective_leverage).toFixed(2)}x`
                          ) : (
                            "—"
                          )}
                        </div>
                      </V2Tooltip>
                    </div>

                    <div className="min-w-0">
                      <div className="text-t1 text-muted-foreground truncate">累計費 / 資費</div>
                      <V2Tooltip
                        label={`手續費 ${maskMoney(fig?.fees ?? null)} · 資金費 ${maskMoney(
                          fig?.funding ?? null,
                          true
                        )}`}
                        side="top"
                      >
                        <div
                          className={`v2-num mt-0.5 flex items-baseline gap-x-1 font-semibold text-foreground/90 leading-snug whitespace-nowrap ${
                            cardW < 960 ? "text-t2" : "text-t3"
                          }`}
                        >
                          <span className="whitespace-nowrap">{maskMoney(fig?.fees ?? null)}</span>
                          <span className="text-muted-foreground/40 font-normal">/</span>
                          <span
                            className="whitespace-nowrap"
                            style={{
                              color:
                                (fig?.funding ?? 0) > 0
                                  ? "var(--v2-up)"
                                  : (fig?.funding ?? 0) < 0
                                  ? "var(--v2-down)"
                                  : "var(--v2-muted)",
                            }}
                          >
                            {maskMoney(fig?.funding ?? null, true)}
                          </span>
                        </div>
                      </V2Tooltip>
                    </div>
                  </>
                )}
              </div>

              {/* 4. 超高滿版態（tier 4）專屬：組合執行與持倉概況（全讀既有真實帳本，零額外請求、讓滿屏左欄自然飽滿） */}
              {showPortfolioBrief && pf && fig && !focusedInstance && (
                <div
                  data-testid="v2-equity-portfolio-brief"
                  className="border-t border-white/[0.055] pt-4 space-y-2 text-t1"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-muted-foreground">運行中策略</span>
                    <span className="v2-num font-medium text-foreground/90">
                      {fig.runningCount} / {pfData?.instances?.length ?? fig.runningCount}
                    </span>
                  </div>
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-muted-foreground">現行持倉 / 總估值</span>
                    <span className="font-medium text-foreground/90 whitespace-nowrap">
                      <span className="v2-num">{fig.openPositionCount}</span> 檔 ·{" "}
                      <span className="v2-num">
                        {masked ? "••••" : fmtUsdt(fig.grossNotional, { digits: 0 }) ?? "—"}
                      </span>
                    </span>
                  </div>
                  {fig.ordersCount !== null && (
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-muted-foreground">累計委託紀錄</span>
                      <span className="font-medium text-foreground/90 whitespace-nowrap">
                        <span className="v2-num">{fig.ordersCount}</span> 筆
                      </span>
                    </div>
                  )}
                  {fig.taipeiDay && (
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-muted-foreground">台北日結帳務日</span>
                      <span className="v2-num text-muted-foreground">{fig.taipeiDay}</span>
                    </div>
                  )}
                </div>
              )}

              {/* 5. 放大態（tier >= 2）專屬：區間高/低點與最大回撤摘要（不設 mt-auto 避免高卡中間裂開 200px 死白，且數字獨立換行不截斷） */}
              {showRangeStats && curveStats && (
                <div
                  data-testid="v2-equity-range-stats"
                  className="border-t border-white/[0.055] pt-3 grid grid-cols-2 gap-x-3.5 gap-y-2"
                >
                  <div className="min-w-0">
                    <div className="text-t1 text-muted-foreground truncate">{range} 高 / 低點</div>
                    <div className="v2-num mt-0.5 text-t1 font-medium text-foreground/90 leading-snug">
                      {compareMode ? (
                        <div className="flex flex-wrap items-baseline gap-x-1">
                          <span>
                            {curveStats.hiVal >= 0 ? "+" : ""}
                            {curveStats.hiVal.toFixed(1)}%
                          </span>
                          <span className="text-muted-foreground/40">/</span>
                          <span className="text-muted-foreground">
                            {curveStats.loVal >= 0 ? "+" : ""}
                            {curveStats.loVal.toFixed(1)}%
                          </span>
                        </div>
                      ) : masked ? (
                        "•••• / ••••"
                      ) : (
                        <div className="flex flex-wrap items-baseline gap-x-1">
                          <span>${Math.round(curveStats.hiVal).toLocaleString("en-US")}</span>
                          <span className="text-muted-foreground/40">/</span>
                          <span className="text-muted-foreground">
                            ${Math.round(curveStats.loVal).toLocaleString("en-US")}
                          </span>
                        </div>
                      )}
                    </div>
                  </div>
                  <div className="min-w-0">
                    <div className="text-t1 text-muted-foreground truncate">{range} 最大回撤</div>
                    <div
                      className="v2-num mt-0.5 text-t2 font-semibold truncate"
                      style={{
                        color: maxDdPct < -0.05 ? "var(--v2-down)" : "var(--v2-muted)",
                      }}
                    >
                      {maxDdPct.toFixed(2)}%
                    </div>
                  </div>
                </div>
              )}
            </>
          )}
        </div>

        {/* 右欄：On-Chart Layer HUD + 1:1 雙窗格高精度 SVG 圖表（單欄窄卡保留 min-h-[190px] 防走勢圖被壓沒） */}
        <div
          className={`flex min-h-0 flex-col ${!isWide ? "min-h-[190px]" : ""} ${
            isMicroH ? "px-3 py-1.5" : isCompactH ? "px-3.5 py-2" : "px-4 py-3"
          }`}
        >
          {/* On-Chart Layer HUD（微型態隱藏膠囊列，把 100% 高度讓給走勢曲線） */}
          {!isMicroH && (
            <div
              onMouseLeave={() => setIsolatedLayerId(null)}
              className={`${isCompactH ? "mb-1" : "mb-1.5"} flex flex-wrap items-center justify-between gap-1.5 min-h-[22px] text-t1`}
              data-no-drag
            >
              <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                {/* 主曲線狀態膠囊（標明週期口徑如 ALL 區間，中文無襯線＋數值等寬） */}
                <span
                  onMouseEnter={() => hudLayers.length > 0 && setIsolatedLayerId("__main__")}
                  onMouseLeave={() => setIsolatedLayerId(null)}
                  className="inline-flex items-center gap-1.5 rounded px-2 py-0.5 cursor-default transition-opacity"
                  style={{
                    border: `1px solid ${mainStroke}4d`,
                    background: `${mainStroke}12`,
                    color: "var(--v2-fg)",
                    opacity:
                      effectiveIsolatedLayerId && effectiveIsolatedLayerId !== "__main__" ? 0.45 : 1,
                  }}
                >
                  <span className="h-[2px] w-2.5 rounded-full" style={{ background: mainStroke }} />
                  <span>
                    {focusedBot?.name ??
                      (focusedInstance ? "聚焦策略" : isZh ? `${range} 區間` : `${range} Range`)}
                  </span>
                  {!compareMode && firstVal !== null && lastVal !== null && Math.abs(firstVal) > 1e-6 && (
                    <span
                      className="v2-num font-semibold"
                      style={{ color: isPositiveTrend ? "var(--v2-up)" : "var(--v2-down)" }}
                    >
                      {((lastVal - firstVal) / Math.abs(firstVal)) * 100 >= 0 ? "+" : ""}
                      {(((lastVal - firstVal) / Math.abs(firstVal)) * 100).toFixed(2)}%
                    </span>
                  )}
                  {compareMode && lastVal !== null && (
                    <span
                      className="v2-num font-semibold"
                      style={{ color: lastVal >= 0 ? "var(--v2-up)" : "var(--v2-down)" }}
                    >
                      {lastVal >= 0 ? "+" : ""}
                      {lastVal.toFixed(2)}%
                    </span>
                  )}
                </span>

                {/* 各啟用圖層膠囊（懸停獨立高亮、單擊眼眸暫隱、× 移除） */}
                {hudLayers.map((layer) => {
                  const hidden = hiddenLayerIds.has(layer.id);
                  const canIsolate = !hidden && layer.isolatable !== false;
                  return (
                    <V2Tooltip
                      key={layer.id}
                      label={
                        layer.error
                          ? `載入異常：${layer.error}`
                          : canIsolate
                          ? `${layer.label}（懸停獨立高亮）`
                          : layer.label
                      }
                      side="bottom"
                    >
                      <span
                        onMouseEnter={() => canIsolate && setIsolatedLayerId(layer.id)}
                        onMouseLeave={() => setIsolatedLayerId(null)}
                        className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 transition-opacity"
                        style={{
                          border: `1px solid ${layer.error ? "var(--v2-down)" : `${layer.color}66`}`,
                          background: layer.error ? "var(--v2-down-soft)" : `${layer.color}16`,
                          color: layer.error ? "var(--v2-down)" : layer.color,
                          opacity: hidden ? 0.4 : 1,
                        }}
                      >
                        <span
                          className={`size-1.5 rounded-full ${layer.loading ? "animate-pulse" : ""}`}
                          style={{ background: layer.error ? "var(--v2-down)" : layer.color }}
                        />
                        <span className={hidden ? "line-through" : ""}>{layer.label}</span>
                        {layer.valueText && !hidden && (
                          <span className="v2-num opacity-90">{layer.valueText}</span>
                        )}
                        <button
                          type="button"
                          onClick={() => toggleHideLayer(layer.id)}
                          aria-label={hidden ? `顯示 ${layer.label}` : `暫時隱藏 ${layer.label}`}
                          className="ml-0.5 opacity-70 hover:opacity-100 cursor-pointer"
                        >
                          {hidden ? <EyeOff className="size-2.5" /> : <Eye className="size-2.5" />}
                        </button>
                        <button
                          type="button"
                          onClick={layer.onRemove}
                          aria-label={`移除圖層 ${layer.label}`}
                          className="opacity-70 hover:opacity-100 cursor-pointer"
                        >
                          <X className="size-2.5" />
                        </button>
                      </span>
                    </V2Tooltip>
                  );
                })}
              </div>

              {/* 寬圖右側靜謐區間淨變動與振幅（讓放大後的圖表頂欄視覺均衡） */}
              {!compareMode && hudLayers.length === 0 && plotW >= 460 && curveStats && (
                <div className="flex items-center gap-2.5 text-t1 text-muted-foreground/80 shrink-0">
                  <span>
                    淨變動{" "}
                    <span
                      className="v2-num font-medium"
                      style={{
                        color: curveStats.netDelta >= 0 ? "var(--v2-up)" : "var(--v2-down)",
                      }}
                    >
                      {maskMoney(curveStats.netDelta, true)}
                    </span>
                  </span>
                  {curveStats.ampPct !== null && (
                    <>
                      <span className="text-muted-foreground/35">·</span>
                      <span>
                        振幅 <span className="v2-num text-muted-foreground">{curveStats.ampPct.toFixed(2)}%</span>
                      </span>
                    </>
                  )}
                </div>
              )}
            </div>
          )}

          {/* 像素級雙窗格 SVG 畫布容器（桌機隨容器高度完整縮放；行動端單欄給予完整可視高度，矮單欄防裁切） */}
          <div
            ref={chartBoxRef}
            data-testid="v2-equity-chart-box"
            className={`relative flex-1 w-full overflow-hidden ${
              isWide ? "min-h-0" : isMicroH ? "min-h-[120px]" : "min-h-[200px]"
            }`}
          >
            {primaryCurve.length < 2 ? (
              <div className="grid h-full place-items-center text-t2 text-muted-foreground px-4 text-center">
                {pf?.loading
                  ? "正在載入權益曲線…"
                  : pf?.error
                  ? `連線中斷：${pf.error}`
                  : "目前區間尚無足夠權益快照點"}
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
                    if (timeSpanMs > 0) {
                      const targetT = minT + rx * timeSpanMs;
                      setHoverIdx(findNearestIndex(times, targetT));
                    } else {
                      setHoverIdx(Math.round(rx * (primaryCurve.length - 1)));
                    }
                    setHoverClient({ x: mx, y: my });
                  }}
                  onMouseLeave={() => {
                    setHoverIdx(null);
                    setHoverClient(null);
                  }}
                >
                  <defs>
                    <linearGradient id="v2EqGradSharp" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor={mainStroke} stopOpacity="0.25" />
                      <stop offset="68%" stopColor={mainStroke} stopOpacity="0.045" />
                      <stop offset="100%" stopColor={mainStroke} stopOpacity="0.0" />
                    </linearGradient>
                    <linearGradient id="v2DdGrad" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor={downHex} stopOpacity="0.06" />
                      <stop offset="100%" stopColor={downHex} stopOpacity="0.34" />
                    </linearGradient>
                  </defs>

                  {/* 主圖水平細格線 + 金融級 Nice Y 軸整數刻度（自動隱藏與右側現價藥丸碰撞 < 18px 之刻度文字） */}
                  {yTickValues.map(({ val, y }) => {
                    if (y < padT - 2 || y > padT + plotH + 2) return null;
                    const overlapsEndTag = endTags.some((tg) => Math.abs(tg.py - y) < 18);
                    return (
                      <g key={val}>
                        <line
                          x1={padL}
                          x2={padL + plotW}
                          y1={y}
                          y2={y}
                          stroke="rgba(244,236,220,0.055)"
                          strokeWidth="1"
                        />
                        {!overlapsEndTag && (
                          <text
                            x={padL + plotW + 8}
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
                        )}
                      </g>
                    );
                  })}

                  {/* 垂直時間參考線（貫穿主圖＋回撤副圖）+ 底部 X 軸整點時間刻度 */}
                  {xTicks.map((tk, idx) => (
                    <g key={`${tk.text}-${idx}`}>
                      <line
                        x1={Math.round(tk.x) + 0.5}
                        x2={Math.round(tk.x) + 0.5}
                        y1={padT}
                        y2={showDdPane ? ddTop + ddH : padT + plotH}
                        stroke="rgba(244,236,220,0.032)"
                        strokeWidth="1"
                      />
                      <text
                        x={tk.x}
                        y={H - 5}
                        textAnchor={tk.anchor}
                        fill="var(--v2-dim)"
                        fontSize="10"
                        fontFamily="var(--v2-font-mono)"
                      >
                        {tk.text}
                      </text>
                    </g>
                  ))}

                  {/* 風控與 0% 基準參考線（底層只畫線條，標籤移至主曲線之上加暗底墊防壓線） */}
                  {riskLines.map((rl) => {
                    if (rl.yVal < yMin || rl.yVal > yMax) return null;
                    const y = Math.round(toY(rl.yVal)) + 0.5;
                    return (
                      <line
                        key={rl.label}
                        x1={padL}
                        x2={padL + plotW}
                        y1={y}
                        y2={y}
                        stroke={rl.color}
                        strokeWidth="1"
                        strokeDasharray={rl.dashed ? "4 4" : undefined}
                      />
                    );
                  })}

                  {/* 非比較模式下的柔和漸層底色 */}
                  {mainAreaD && (
                    <path
                      d={mainAreaD}
                      fill="url(#v2EqGradSharp)"
                      opacity={seriesOpacity("__main__", 1)}
                    />
                  )}

                  {/* 歷史高點線（High-Water Mark） */}
                  {hwmPathD && (
                    <path
                      d={hwmPathD}
                      fill="none"
                      stroke="#C8A96E"
                      strokeWidth="1.2"
                      strokeDasharray="3 3"
                      opacity={seriesOpacity("layer:hwm", 0.65)}
                    />
                  )}

                  {/* 疊加幣種（高解析度乾淨實線） */}
                  {benchmarkSeries.map((bs) => (
                    <path
                      key={bs.id}
                      d={buildPath(bs.values)}
                      fill="none"
                      stroke={bs.color}
                      strokeWidth={effectiveIsolatedLayerId === bs.id ? 2.2 : 1.6}
                      strokeLinejoin="round"
                      strokeLinecap="round"
                      opacity={seriesOpacity(bs.id, 0.92)}
                    />
                  ))}

                  {/* 疊加 Bot / 策略曲線 */}
                  {strategySeries.map((ss) => (
                    <path
                      key={ss.id}
                      d={buildPath(ss.values)}
                      fill="none"
                      stroke={ss.color}
                      strokeWidth={effectiveIsolatedLayerId === ss.id ? 2.1 : 1.5}
                      strokeLinejoin="round"
                      strokeLinecap="round"
                      opacity={seriesOpacity(ss.id, 0.88)}
                    />
                  ))}

                  {/* 超額報酬線（Alpha Spread） */}
                  {alphaSeries && (
                    <path
                      d={buildPath(alphaSeries.values)}
                      fill="none"
                      stroke={alphaSeries.color}
                      strokeWidth={effectiveIsolatedLayerId === alphaSeries.id ? 2.1 : 1.5}
                      strokeDasharray="5 3"
                      strokeLinejoin="round"
                      strokeLinecap="round"
                      opacity={seriesOpacity(alphaSeries.id, 0.92)}
                    />
                  )}

                  {/* 主曲線（帳戶權益 / 聚焦 Bot） */}
                  <path
                    d={mainLineD}
                    fill="none"
                    stroke={mainStroke}
                    strokeWidth={effectiveIsolatedLayerId === "__main__" ? 2.5 : 2}
                    strokeLinejoin="round"
                    strokeLinecap="round"
                    opacity={seriesOpacity("__main__", 1)}
                  />

                  {/* 買賣成交打點（Fill Markers） */}
                  {fillDots.map((dot) => {
                    const v = primaryValues[dot.idx];
                    if (v === undefined || !Number.isFinite(v)) return null;
                    const cx = toX(dot.idx);
                    const cy = toY(v);
                    const isBuy = dot.side === "buy";
                    const pts = isBuy
                      ? `${cx},${cy - 6} ${cx - 4.5},${cy + 2} ${cx + 4.5},${cy + 2}`
                      : `${cx},${cy + 6} ${cx - 4.5},${cy - 2} ${cx + 4.5},${cy - 2}`;
                    return (
                      <polygon
                        key={dot.id}
                        points={pts}
                        fill={isBuy ? upHex : downHex}
                        stroke="#090A0D"
                        strokeWidth="1"
                        opacity={seriesOpacity("layer:fills", 0.95)}
                      />
                    );
                  })}

                  {/* 放大態圖內高低極值微標記（採精準 2D 碰撞避讓：檢查與基準線膠囊矩形是否重疊，不再誤砍左側谷底） */}
                  {!compareMode &&
                    plotW >= 540 &&
                    plotH >= 220 &&
                    curveStats &&
                    curveStats.hiVal > curveStats.loVal &&
                    !masked && (() => {
                      // 預先算出每條基準/風控線標籤膠囊的 2D 邊界框供碰撞檢測
                      const pillBoxes = riskLines
                        .filter((rl) => rl.yVal >= yMin && rl.yVal <= yMax)
                        .map((rl) => {
                          const ry = Math.round(toY(rl.yVal)) + 0.5;
                          const pillH = 15;
                          const pillW =
                            Math.ceil(
                              Array.from(rl.label).reduce(
                                (acc, ch) => acc + (ch.charCodeAt(0) > 127 ? 9.6 : 5.8),
                                0
                              )
                            ) + 12;
                          const pillY = ry - pillH - 2 < padT ? ry + 3 : ry - pillH - 2;
                          return { x1: padL + 2, y1: pillY - 2, x2: padL + 6 + pillW, y2: pillY + pillH + 2 };
                        });

                      const markers = [
                        {
                          key: "hi",
                          idx: curveStats.hiIdx,
                          val: curveStats.hiVal,
                          prefix: "H ",
                          above: true,
                        },
                        {
                          key: "lo",
                          idx: curveStats.loIdx,
                          val: curveStats.loVal,
                          prefix: "L ",
                          above: false,
                        },
                      ];
                      return markers.map((mk) => {
                        const cx = toX(mk.idx);
                        const cy = toY(mk.val);
                        const textStr = `${mk.prefix}$${Math.round(mk.val).toLocaleString("en-US")}`;
                        const estHalfW = textStr.length * 3.1;
                        // 僅避開右側現價端點過近處；左側自動改 start 對齊防出界
                        if (cx > padL + plotW - 44) return null;
                        const anchor: "start" | "middle" | "end" =
                          cx - estHalfW < padL + 4
                            ? "start"
                            : cx + estHalfW > padL + plotW - 4
                            ? "end"
                            : "middle";
                        const lx1 = anchor === "start" ? cx : anchor === "end" ? cx - estHalfW * 2 : cx - estHalfW;
                        const lx2 = anchor === "start" ? cx + estHalfW * 2 : anchor === "end" ? cx : cx + estHalfW;
                        let labelY = mk.above
                          ? Math.max(padT + 10, cy - 8)
                          : Math.min(padT + plotH - 4, cy + 14);
                        const collides = (ly: number) =>
                          pillBoxes.some(
                            (b) => lx1 < b.x2 && lx2 > b.x1 && ly - 10 < b.y2 && ly + 2 > b.y1
                          );
                        if (collides(labelY)) {
                          const altY = mk.above
                            ? Math.min(padT + plotH - 4, cy + 14)
                            : Math.max(padT + 10, cy - 8);
                          if (collides(altY)) return null;
                          labelY = altY;
                        }
                        return (
                          <g key={mk.key} opacity={seriesOpacity("__main__", 0.8)}>
                            <circle
                              cx={cx}
                              cy={cy}
                              r="2.5"
                              fill="var(--v2-leaf-bg-solid, var(--v2-surface))"
                              stroke={mainStroke}
                              strokeWidth="1.4"
                            />
                            <text
                              x={cx}
                              y={labelY}
                              textAnchor={anchor}
                              fill="var(--v2-muted)"
                              fontSize="9.5"
                              fontFamily="var(--v2-font-mono)"
                            >
                              {textStr}
                            </text>
                          </g>
                        );
                      });
                    })()}

                  {/* 風控與基準線標籤膠囊（置於主曲線之上並加半透明深黑底墊，中文改無襯線字體） */}
                  {riskLines.map((rl) => {
                    if (rl.yVal < yMin || rl.yVal > yMax) return null;
                    const y = Math.round(toY(rl.yVal)) + 0.5;
                    const pillH = 15;
                    const pillW =
                      Math.ceil(
                        Array.from(rl.label).reduce(
                          (acc, ch) => acc + (ch.charCodeAt(0) > 127 ? 9.6 : 5.8),
                          0
                        )
                      ) + 12;
                    const pillY = y - pillH - 2 < padT ? y + 3 : y - pillH - 2;
                    const textFill = rl.color.startsWith("rgba(")
                      ? "rgba(245,247,250,0.74)"
                      : rl.color;
                    return (
                      <g key={`lbl-${rl.label}`}>
                        <rect
                          x={padL + 4}
                          y={pillY}
                          width={pillW}
                          height={pillH}
                          rx="3.5"
                          fill="rgba(7, 9, 13, 0.88)"
                          stroke={rl.color}
                          strokeOpacity="0.32"
                          strokeWidth="0.75"
                        />
                        <text
                          x={padL + 10}
                          y={pillY + 10.5}
                          fill={textFill}
                          fontSize="9.5"
                          fontFamily="var(--v2-font-sans)"
                          style={{ fontVariantNumeric: "tabular-nums" }}
                        >
                          {rl.label}
                        </text>
                      </g>
                    );
                  })}

                  {/* 右側末端防撞標籤＋發光端點光暈 */}
                  {endTags.map((tg) => (
                    <g key={tg.id} opacity={seriesOpacity(tg.id, 1)}>
                      <circle cx={toX(primaryValues.length - 1)} cy={tg.y} r="6" fill={tg.color} opacity="0.24" />
                      <circle cx={toX(primaryValues.length - 1)} cy={tg.y} r="3" fill={tg.color} />
                      <rect
                        x={padL + plotW + 5}
                        y={tg.py - 9}
                        width={padR - 7}
                        height={18}
                        rx="5"
                        fill={tg.color}
                        opacity={tg.id === "__main__" ? 0.96 : 0.22}
                      />
                      <text
                        x={padL + plotW + 9}
                        y={tg.py + 3.5}
                        fill={tg.id === "__main__" ? "#090A0D" : tg.color}
                        fontSize="10"
                        fontWeight="700"
                        fontFamily="var(--v2-font-mono)"
                      >
                        {tg.valueText}
                      </text>
                    </g>
                  ))}

                  {/* 水下回撤副圖（Underwater Drawdown Sub-pane） */}
                  {showDdPane && (
                    <g opacity={seriesOpacity("layer:dd", 1)}>
                      <line
                        x1={padL}
                        x2={padL + plotW}
                        y1={Math.round(ddTop) + 0.5}
                        y2={Math.round(ddTop) + 0.5}
                        stroke="rgba(244,236,220,0.14)"
                        strokeWidth="1"
                      />
                      <line
                        x1={padL}
                        x2={padL + plotW}
                        y1={Math.round(ddTop + ddH) + 0.5}
                        y2={Math.round(ddTop + ddH) + 0.5}
                        stroke="rgba(244,236,220,0.06)"
                        strokeWidth="1"
                      />
                      <text
                        x={padL + 2}
                        y={ddTop - 3}
                        fill="var(--v2-dim)"
                        fontSize="9.5"
                        fontFamily="var(--v2-font-mono)"
                      >
                        DRAWDOWN · MaxDD {maxDdPct.toFixed(2)}%
                      </text>
                      <text
                        x={padL + plotW + 8}
                        y={ddTop + 8}
                        fill="var(--v2-dim)"
                        fontSize="9.5"
                        fontFamily="var(--v2-font-mono)"
                      >
                        0%
                      </text>
                      <text
                        x={padL + plotW + 8}
                        y={ddTop + ddH}
                        fill={downHex}
                        fontSize="9.5"
                        fontFamily="var(--v2-font-mono)"
                      >
                        {ddFloor.toFixed(1)}%
                      </text>
                      {ddAreaD && <path d={ddAreaD} fill="url(#v2DdGrad)" />}
                      {ddLineD && (
                        <path
                          d={ddLineD}
                          fill="none"
                          stroke={downHex}
                          strokeWidth="1.35"
                          strokeLinejoin="round"
                        />
                      )}
                      {maxDdPct < -0.05 && (
                        <circle
                          cx={toX(maxDdIdx)}
                          cy={toDdY(maxDdPct)}
                          r="3"
                          fill={downHex}
                          stroke="#090A0D"
                          strokeWidth="1"
                        />
                      )}
                    </g>
                  )}

                  {/* TradingView 貫穿式雙向十字準星 + 交點高亮 */}
                  {activeIdx !== null && activePoint && primaryValues[activeIdx] !== undefined && (
                    <g>
                      <line
                        x1={Math.round(toX(activeIdx)) + 0.5}
                        x2={Math.round(toX(activeIdx)) + 0.5}
                        y1={padT}
                        y2={showDdPane ? ddTop + ddH : padT + plotH}
                        stroke="rgba(244,236,220,0.3)"
                        strokeWidth="1"
                        strokeDasharray="3 3"
                      />
                      <line
                        x1={padL}
                        x2={padL + plotW}
                        y1={Math.round(toY(primaryValues[activeIdx])) + 0.5}
                        y2={Math.round(toY(primaryValues[activeIdx])) + 0.5}
                        stroke="rgba(244,236,220,0.18)"
                        strokeWidth="1"
                        strokeDasharray="3 3"
                      />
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
                      {showDdPane && drawdownValues[activeIdx] !== undefined && (
                        <circle
                          cx={toX(activeIdx)}
                          cy={toDdY(drawdownValues[activeIdx])}
                          r="3.2"
                          fill="var(--v2-bg)"
                          stroke={downHex}
                          strokeWidth="2"
                        />
                      )}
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
                              y={H - 16}
                              width={88}
                              height={15}
                              rx="3"
                              fill="var(--v2-surface-raised)"
                              stroke="var(--v2-border-strong)"
                              strokeWidth="1"
                            />
                            <text
                              x={tx}
                              y={H - 5}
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

                {/* 浮動 Glass Tooltip（依實際行數動態估算高度並鉗位，杜絕多圖層時底部裁切） */}
                {activeIdx !== null &&
                  activePoint &&
                  hoverClient &&
                  primaryValues[activeIdx] !== undefined && (() => {
                    const rowCount =
                      1 +
                      (!compareMode && firstVal !== null && Math.abs(firstVal) > 1e-6 ? 1 : 0) +
                      (showDdPane && drawdownValues[activeIdx] !== undefined ? 1 : 0) +
                      benchmarkSeries.filter((bs) => bs.values[activeIdx] !== null && bs.values[activeIdx] !== undefined).length +
                      strategySeries.filter((ss) => ss.values[activeIdx] !== null && ss.values[activeIdx] !== undefined).length +
                      Math.min(3, nearbyFills.length);
                    const estTipH = Math.min(H - 12, 44 + rowCount * 20 + (nearbyFills.length > 0 ? 10 : 0));
                    const tipTop = Math.max(4, Math.min(Math.max(4, H - estTipH - 6), hoverClient.y - 16));
                    return (
                    <div
                      className="pointer-events-none absolute z-20 min-w-[184px] max-h-[calc(100%-8px)] overflow-hidden rounded-md px-3 py-2 text-t1"
                      style={{
                        top: `${tipTop}px`,
                        left:
                          hoverClient.x > plotW * 0.55
                            ? `${Math.max(8, hoverClient.x - 208)}px`
                            : `${Math.min(plotW - 190, hoverClient.x + 14)}px`,
                        background: "color-mix(in srgb, var(--v2-popover) 95%, transparent)",
                        backdropFilter: "blur(14px)",
                        WebkitBackdropFilter: "blur(14px)",
                        border: "1px solid var(--v2-border-strong)",
                        boxShadow: "0 8px 28px rgba(0,0,0,0.68)",
                      }}
                    >
                      <div
                        className="v2-num text-muted-foreground mb-1 pb-1"
                        style={{ borderBottom: "1px solid var(--v2-border)" }}
                      >
                        {formatDateTime(activePoint.t)}
                      </div>
                      <div className="space-y-1">
                        <div className="flex items-center justify-between gap-3">
                          <span className="inline-flex items-center gap-1.5 text-foreground">
                            <span className="size-1.5 rounded-full" style={{ background: mainStroke }} />
                            <span>{focusedBot?.name ?? (focusedInstance ? "聚焦策略" : "帳戶權益")}</span>
                          </span>
                          <span className="v2-num font-semibold text-foreground">
                            {compareMode
                              ? `${primaryValues[activeIdx] >= 0 ? "+" : ""}${primaryValues[activeIdx].toFixed(2)}%`
                              : maskMoney(primaryValues[activeIdx])}
                          </span>
                        </div>

                        {!compareMode && firstVal !== null && Math.abs(firstVal) > 1e-6 && (
                          <div className="flex items-center justify-between gap-3">
                            <span className="text-muted-foreground">{range} 變化</span>
                            {(() => {
                              const dVal = primaryValues[activeIdx] - firstVal;
                              const dPct = (dVal / Math.abs(firstVal)) * 100;
                              return (
                                <span
                                  className="v2-num font-medium"
                                  style={{ color: dVal >= 0 ? "var(--v2-up)" : "var(--v2-down)" }}
                                >
                                  {maskMoney(dVal, true)} ({dPct >= 0 ? "+" : ""}
                                  {dPct.toFixed(2)}%)
                                </span>
                              );
                            })()}
                          </div>
                        )}

                        {showDdPane && drawdownValues[activeIdx] !== undefined && (
                          <div className="flex items-center justify-between gap-3">
                            <span className="inline-flex items-center gap-1.5" style={{ color: downHex }}>
                              <span className="size-1.5 rounded-full" style={{ background: downHex }} />
                              <span>當下回撤</span>
                            </span>
                            <span className="v2-num" style={{ color: downHex }}>
                              {drawdownValues[activeIdx].toFixed(2)}%
                            </span>
                          </div>
                        )}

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
                              <span className="v2-num" style={{ color: bs.color }}>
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
                              <span className="v2-num" style={{ color: ss.color }}>
                                {sv >= 0 ? "+" : ""}
                                {sv.toFixed(2)}%
                              </span>
                            </div>
                          );
                        })}

                        {nearbyFills.length > 0 && (
                          <div
                            className="mt-1 pt-1 space-y-0.5"
                            style={{ borderTop: "1px solid var(--v2-border)" }}
                          >
                            {nearbyFills.slice(0, 3).map((f) => (
                              <div
                                key={f.id}
                                className="flex items-center justify-between gap-2"
                                style={{ color: f.side === "buy" ? "var(--v2-up)" : "var(--v2-down)" }}
                              >
                                <span>
                                  {f.side === "buy" ? "▲" : "▼"} {f.label}
                                </span>
                                <span className="v2-num text-muted-foreground">{f.priceText}</span>
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    </div>
                    );
                  })()}
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  );
});
