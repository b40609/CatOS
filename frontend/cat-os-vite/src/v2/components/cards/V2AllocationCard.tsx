import { lazy, memo, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useCatStore } from "@/state/catStore";
import { usePortfolioDashboard } from "@/state/dashboardData";
import { useStableSize } from "@/lib/sidebar-motion";
import {
  STRATEGY_SHORT_NAME,
  coinOf,
  fmtUsdt,
  heldRows,
  portfolioFigures,
  strategyLegs,
  strategyNotional,
} from "@/lib/portfolio-dashboard";
import { STRATEGY_COLOR } from "@/adapters/strategy-instances-adapter";
import { toPlotNumber } from "@/lib/format";
import { useV2WorkspaceStore } from "@/v2/store/v2WorkspaceStore";
import { useV2ThemeStore } from "@/v2/store/v2ThemeStore";
import { useV2BotRosterStore } from "@/v2/store/v2BotRosterStore";
import { V2Tooltip } from "@/v2/components/V2Tooltip";
import {
  DEFAULT_ALLOCATION_STYLE,
  DEFAULT_DIMENSION_VIEWS,
  getViewForDimension,
  loadAllocationStyle,
  saveAllocationStyle,
  type AllocationDimension,
  type AllocationDualVariant,
  type AllocationStyleConfig,
  type AllocationViewMode,
} from "@/v2/lib/allocation-style";
import { AllocationStylePopover } from "./AllocationStylePopover";
import { V2CardHeader } from "./V2CardShell";
import {
  BulletExposureView,
  type BotExposureRow,
  type CoinExposureRow,
  type CrossMatrixData,
} from "./AllocationChartViews";

const LazySecondaryViews = lazy(() => import("./AllocationSecondaryViews"));

type HudUnit = "money" | "leverage" | "pct";
type RowState = "active" | "idle" | "stopped";

interface TextRun {
  text: string;
  num?: boolean;
  tone?: "up" | "down" | "warn" | "muted";
}

interface SliceItem {
  id: string;
  label: string;
  shortLabel: string;
  subRuns: TextRun[];
  value: number;
  displayValue: string;
  exactValue?: string;
  pctDisplay?: string;
  color: string;
  strategyId?: string;
  rowState: RowState;
  statusText?: string;
  statusTone?: "idle" | "stopped" | "warn";
  isLoss?: boolean;
  nearLimit?: boolean;
  side?: "long" | "short";
}

interface ArcSegment {
  id: string;
  startDeg: number;
  endDeg: number;
  color: string;
  opacity?: number;
  sliceId?: string;
}

interface AccountRiskSummary {
  grossNotional: number;
  effectiveLeverage: number | null;
  contractLeverage: number | null;
  allocUsedPct: number | null;
  longNotional: number;
  shortNotional: number;
  netExposure: number;
  hasPositions: boolean;
  activeBotCount: number;
  totalBotCount: number;
}

/** 瑞士私行單色金階＋冷鈦灰階色盤（首順位溫潤香檳金，無突兀亮紫） */
const SWISS_PALETTE = [
  "#C8A96E",
  "#AEB6C2",
  "#6C7482",
  "#444C59",
  "#373E49",
  "#2C323B",
];

const HUD_CYCLE_ORDER: readonly HudUnit[] = ["money", "leverage", "pct"];

function nextHudUnit(u: HudUnit): HudUnit {
  const idx = HUD_CYCLE_ORDER.indexOf(u);
  return HUD_CYCLE_ORDER[(idx + 1) % HUD_CYCLE_ORDER.length];
}

function shortTitleOf(label: string): string {
  const parts = label.split("·");
  return parts[0].trim() || label;
}

function polarPt(cx: number, cy: number, r: number, deg: number): { x: number; y: number } {
  const rad = ((deg - 90) * Math.PI) / 180;
  return { x: cx + r * Math.cos(rad), y: cy + r * Math.sin(rad) };
}

function arcPath(cx: number, cy: number, r: number, startDeg: number, endDeg: number): string {
  const span = endDeg - startDeg;
  if (span <= 0.1) return "";
  const clampedEnd = span >= 359.6 ? startDeg + 359.6 : endDeg;
  const s = polarPt(cx, cy, r, startDeg);
  const e = polarPt(cx, cy, r, clampedEnd);
  const large = clampedEnd - startDeg > 180 ? 1 : 0;
  return `M ${s.x.toFixed(2)} ${s.y.toFixed(2)} A ${r} ${r} 0 ${large} 1 ${e.x.toFixed(2)} ${e.y.toFixed(2)}`;
}

/** 依圓心內圈可用寬度動態計算字級（考量等寬字體與負數／小數），確保長數值永不撞擊圓環 */
function calcDonutHudFontSize(text: string, innerPx: number, maxPx: number, minPx = 10): number {
  let units = 0;
  for (const ch of text) {
    if (/[\u3000-\u9fff\uff00-\uffef]/.test(ch)) units += 1.05;
    else units += 0.65;
  }
  if (units <= 0) return maxPx;
  const safeW = innerPx * 0.78;
  return Math.max(minPx, Math.min(maxPx, Math.floor(safeW / units)));
}

function renderRuns(runs: TextRun[]) {
  return runs.map((r, i) => {
    const color =
      r.tone === "up"
        ? "var(--v2-up)"
        : r.tone === "down"
        ? "var(--v2-down)"
        : r.tone === "warn"
        ? "var(--v2-warn)"
        : undefined;
    return (
      <span key={i} className={r.num ? "v2-num" : undefined} style={color ? { color } : undefined}>
        {r.text}
      </span>
    );
  });
}

/**
 * 曝險與配置卡片（方案 A · 語意驅動多視圖 ＋ 機構級雙環）
 * - 幣種：預設風控子彈列（Bullet），可切機構雙環（D1/D2/D3）或權重×盈虧矩形圖（Treemap）
 * - Bot：預設目標×實倉雙環（D2）＋已定案頂部 KPI／髮絲底軌／待機列，可切額度子彈列或巢狀矩形圖
 * - 多空：預設雙向多空曝險軸（Bloomberg PORT 風格），可切父子多空雙環
 * - 矩陣：策略 × 幣種交叉曝險矩陣，一眼抓出多 Bot 同幣疊加超限
 */
export const V2AllocationCard = memo(function V2AllocationCard() {
  const pf = usePortfolioDashboard();
  const pfData = pf?.data ?? null;
  const fig = useMemo(() => (pfData ? portfolioFigures(pfData) : null), [pfData]);

  const summary = useCatStore((s) => s.summary);
  const positions = useCatStore((s) => s.positions);
  const rosterBots = useV2BotRosterStore((s) => s.bots);

  const focusedStrategyId = useV2WorkspaceStore((s) => s.focusedStrategyId);
  const setFocusedStrategyId = useV2WorkspaceStore((s) => s.setFocusedStrategyId);
  const masked = useV2WorkspaceStore((s) => s.privacyMasked);
  const lang = useV2ThemeStore((s) => s.config.language);
  const isZh = lang !== "en";

  const [dim, setDim] = useState<AllocationDimension>("coin");
  const [styleCfg, setStyleCfg] = useState<AllocationStyleConfig>(() => loadAllocationStyle());
  const [hudUnit, setHudUnit] = useState<HudUnit>("money");
  const [barHoveredId, setBarHoveredId] = useState<string | null>(null);
  const [pinnedSliceId, setPinnedSliceId] = useState<string | null>(null);

  const cardRef = useRef<HTMLDivElement>(null);
  const stableSize = useStableSize(cardRef, { width: 490, height: 360 }, 2);
  const cardSize = { w: stableSize.width, h: stableSize.height };
  const [heightTier, setHeightTier] = useState<"micro" | "compact" | "full">("full");
  const [sideBySide, setSideBySide] = useState(true);

  const activeView = getViewForDimension(styleCfg, dim);
  const effectiveDualVariant: AllocationDualVariant =
    dim === "direction" ? "nested" : styleCfg.dualVariant;

  const applyStyle = useCallback((next: AllocationStyleConfig) => {
    setStyleCfg(next);
    saveAllocationStyle(next);
  }, []);

  const handleSelectView = useCallback((targetDim: AllocationDimension, view: AllocationViewMode) => {
    setStyleCfg((prev) => {
      const next: AllocationStyleConfig = {
        ...prev,
        views: { ...prev.views, [targetDim]: view },
      };
      saveAllocationStyle(next);
      return next;
    });
  }, []);

  const handleUpdateStyle = useCallback((patch: Partial<AllocationStyleConfig>) => {
    setStyleCfg((prev) => {
      const next: AllocationStyleConfig = {
        ...prev,
        ...patch,
        views: patch.views ? { ...prev.views, ...patch.views } : prev.views,
      };
      saveAllocationStyle(next);
      return next;
    });
  }, []);

  const handleResetStyle = useCallback(() => {
    applyStyle({
      ...DEFAULT_ALLOCATION_STYLE,
      views: { ...DEFAULT_DIMENSION_VIEWS },
    });
    setHudUnit("money");
  }, [applyStyle]);

  useEffect(() => {
    const w = stableSize.width;
    const h = stableSize.height;
    if (w <= 0 || h <= 0) return;
    // 遲滯區間（±14px）：防止臨界尺寸抖動
    setHeightTier((prev) => {
      if (prev === "micro") {
        if (h >= 294) return "full";
        if (h >= 210) return "compact";
        return "micro";
      }
      if (prev === "compact") {
        if (h < 196) return "micro";
        if (h >= 294) return "full";
        return "compact";
      }
      if (h < 196) return "micro";
      if (h < 278) return "compact";
      return "full";
    });
    setSideBySide((prev) => {
      const micro = h < 204;
      const enterW = micro ? 324 : 420;
      const leaveW = micro ? 304 : 400;
      if (prev) return w >= leaveW;
      return w >= enterW;
    });
  }, [stableSize.width, stableSize.height]);

  const isMicroH = heightTier === "micro";
  const isCompactH = heightTier === "compact" || isMicroH;

  const botByStrategy = useMemo(() => {
    const m = new Map<string, (typeof rosterBots)[number]>();
    for (const b of rosterBots) {
      if (b.strategyId) m.set(b.strategyId, b);
    }
    return m;
  }, [rosterBots]);

  // 1. 全帳戶風險摘要
  const riskSummary = useMemo<AccountRiskSummary>(() => {
    if (pf && pfData) {
      let longV = 0;
      let shortV = 0;
      for (const r of heldRows(pfData)) {
        const n = Math.abs(toPlotNumber(r.position?.notional_usdt ?? "0"));
        if (toPlotNumber(r.qty) >= 0) longV += n;
        else shortV += n;
      }
      const marks = pfData.account?.marks;
      let activeBotCount = 0;
      let botGross = 0;
      for (const inst of pfData.instances) {
        const n = strategyNotional(inst, marks) ?? 0;
        if (n > 0) {
          activeBotCount += 1;
          botGross += n;
        }
      }
      const heldGross = longV + shortV;
      const gross = heldGross > 0 ? heldGross : botGross > 0 ? botGross : fig?.grossNotional ?? 0;
      return {
        grossNotional: gross,
        effectiveLeverage: fig?.effectiveLeverage ?? null,
        contractLeverage: fig?.contractLeverage ?? null,
        allocUsedPct: fig?.allocUsedPct ?? null,
        longNotional: longV,
        shortNotional: shortV,
        netExposure: longV - shortV,
        hasPositions: longV + shortV > 0,
        activeBotCount,
        totalBotCount: pfData.instances.length,
      };
    }

    let longV = 0;
    let shortV = 0;
    for (const p of positions) {
      const qty = toPlotNumber(p.position);
      const px = toPlotNumber(p.mark ?? p.average_entry ?? "0");
      const n = p.notional ? Math.abs(toPlotNumber(p.notional)) : Math.abs(qty) * px;
      if (!Number.isFinite(n) || n <= 0) continue;
      if (qty >= 0) longV += n;
      else shortV += n;
    }
    const gross = longV + shortV;
    const eq = summary?.equity ? toPlotNumber(summary.equity) : null;
    const lev = summary?.effective_leverage
      ? toPlotNumber(summary.effective_leverage)
      : eq && eq > 0
      ? gross / eq
      : null;
    return {
      grossNotional: gross,
      effectiveLeverage: lev !== null && Number.isFinite(lev) ? lev : null,
      contractLeverage: null,
      allocUsedPct: eq && eq > 0 ? Math.min(100, (gross / eq) * 100) : null,
      longNotional: longV,
      shortNotional: shortV,
      netExposure: longV - shortV,
      hasPositions: gross > 0,
      activeBotCount: positions.filter((p) => Math.abs(toPlotNumber(p.position)) > 0).length,
      totalBotCount: positions.length,
    };
  }, [pf, pfData, fig, positions, summary]);

  const equity = fig?.equity ?? (summary?.equity ? toPlotNumber(summary.equity) : null);
  const capPct = fig?.singleCoinCapPct ?? null;

  // 2. 標準化幣種曝險列表（供子彈列 / 雙向多空軸 / Treemap / 雙環共用）
  const coinRows = useMemo<CoinExposureRow[]>(() => {
    const raw: Array<Omit<CoinExposureRow, "sharePct" | "color">> = [];
    if (pf && pfData) {
      for (const r of heldRows(pfData)) {
        const notional = Math.abs(toPlotNumber(r.position?.notional_usdt ?? "0"));
        if (!Number.isFinite(notional) || notional <= 0) continue;
        const isLong = toPlotNumber(r.qty) >= 0;
        const eqPct = equity && equity > 0 ? (notional / equity) * 100 : null;
        const signedEqPct = eqPct !== null ? (isLong ? eqPct : -eqPct) : null;
        const capRatio = capPct && capPct > 0 && eqPct !== null ? (eqPct / capPct) * 100 : 0;
        const uplRaw = r.position?.upl_usdt;
        const uplNum = uplRaw !== undefined && uplRaw !== null && uplRaw !== "" ? toPlotNumber(uplRaw) : NaN;
        const uplRatioRaw = r.position?.upl_ratio;
        const uplRatioNum =
          uplRatioRaw !== undefined && uplRatioRaw !== null && uplRatioRaw !== ""
            ? toPlotNumber(uplRatioRaw)
            : NaN;
        raw.push({
          id: r.inst_id,
          coin: coinOf(r.inst_id),
          side: isLong ? "long" : "short",
          notional,
          signedNotional: isLong ? notional : -notional,
          eqPct,
          signedEqPct,
          uplUsdt: Number.isFinite(uplNum) ? uplNum : null,
          uplRatio: Number.isFinite(uplRatioNum) ? uplRatioNum : null,
          nearLimit: capRatio >= 80,
          overLimit: capRatio >= 100,
        });
      }
    } else {
      for (const p of positions) {
        const qty = toPlotNumber(p.position);
        const px = toPlotNumber(p.mark ?? p.average_entry ?? "0");
        const notional = p.notional ? Math.abs(toPlotNumber(p.notional)) : Math.abs(qty) * px;
        if (!Number.isFinite(notional) || notional <= 0) continue;
        const isLong = qty >= 0;
        const eqPct = equity && equity > 0 ? (notional / equity) * 100 : null;
        const uplNum = p.unrealized_pnl ? toPlotNumber(p.unrealized_pnl) : NaN;
        raw.push({
          id: p.bot_id,
          coin: coinOf(p.symbol ?? p.inst_id ?? p.bot_id),
          side: isLong ? "long" : "short",
          notional,
          signedNotional: isLong ? notional : -notional,
          eqPct,
          signedEqPct: eqPct !== null ? (isLong ? eqPct : -eqPct) : null,
          uplUsdt: Number.isFinite(uplNum) ? uplNum : null,
          uplRatio: null,
          nearLimit: false,
          overLimit: false,
        });
      }
    }

    const total = raw.reduce((a, b) => a + b.notional, 0);
    return raw
      .sort((a, b) => b.notional - a.notional)
      .map((item, rank) => ({
        ...item,
        sharePct: total > 0 ? (item.notional / total) * 100 : 0,
        color: SWISS_PALETTE[rank % SWISS_PALETTE.length],
      }));
  }, [pf, pfData, positions, equity, capPct]);

  // 3. 標準化 Bot 曝險列表（含核定額度利用率與各持倉腿）
  const botRows = useMemo<BotExposureRow[]>(() => {
    if (!pf || !pfData) return [];
    const marks = pfData.account?.marks;
    const stateRank: Record<RowState, number> = { active: 0, idle: 1, stopped: 2 };
    const list = pfData.instances.map((inst, idx) => {
      const rawLegs = strategyLegs(inst, marks);
      const legs = rawLegs
        .filter((l) => l.notional !== null && l.notional > 0)
        .map((l) => ({
          instId: l.instId,
          coin: l.coin,
          side: l.side,
          notional: l.notional ?? 0,
          signedNotional: l.side === "long" ? l.notional ?? 0 : -(l.notional ?? 0),
        }));
      const notional = strategyNotional(inst, marks) ?? 0;
      const netNotional = legs.reduce((a, l) => a + l.signedNotional, 0);
      const alloc = toPlotNumber(inst.alloc_pct);
      const allocPct = Number.isFinite(alloc) ? alloc : 0;
      const mult = toPlotNumber(String(inst.multiplier));
      const multiplier = Number.isFinite(mult) && mult > 0 ? mult : 1;
      const isStopped = inst.state === "stopped";
      const rowState: RowState = notional > 0 ? "active" : isStopped ? "stopped" : "idle";
      const capNotional =
        equity !== null && equity > 0 && allocPct > 0 && !isStopped
          ? (equity * (allocPct / 100)) * multiplier
          : null;
      const utilPct = capNotional && capNotional > 0 ? (notional / capNotional) * 100 : rowState === "idle" ? 0 : null;
      const bot = botByStrategy.get(inst.strategy_id);
      const label = bot?.name ?? STRATEGY_SHORT_NAME[inst.strategy_id] ?? inst.label;
      return {
        strategyId: inst.strategy_id,
        label,
        shortLabel: shortTitleOf(label),
        state: inst.state,
        rowState,
        allocPct,
        multiplier,
        notional,
        capNotional,
        utilPct,
        netNotional,
        netEqPct: equity && equity > 0 ? (netNotional / equity) * 100 : null,
        sharePct: 0,
        legs,
        color:
          bot?.color ??
          STRATEGY_COLOR[inst.strategy_id] ??
          SWISS_PALETTE[idx % SWISS_PALETTE.length],
      };
    });

    const totalBotNotional = list.reduce((a, b) => a + b.notional, 0);
    return list
      .map((b) => ({
        ...b,
        sharePct: totalBotNotional > 0 ? (b.notional / totalBotNotional) * 100 : 0,
      }))
      .sort((a, b) => {
        if (b.notional !== a.notional) return b.notional - a.notional;
        return stateRank[a.rowState] - stateRank[b.rowState];
      });
  }, [pf, pfData, equity, botByStrategy]);

  // 4. 策略 × 幣種 交叉曝險矩陣資料
  const crossMatrix = useMemo<CrossMatrixData>(() => {
    const runningBots = botRows.filter((b) => b.state !== "stopped");
    const stoppedBots = botRows.filter((b) => b.state === "stopped");
    const coinMap = new Map<string, Map<string, number>>();
    for (const b of runningBots) {
      for (const leg of b.legs) {
        if (!coinMap.has(leg.coin)) coinMap.set(leg.coin, new Map());
        const m = coinMap.get(leg.coin)!;
        m.set(b.strategyId, (m.get(b.strategyId) ?? 0) + leg.signedNotional);
      }
    }
    const rows = Array.from(coinMap.entries())
      .map(([coin, perBot]) => {
        let totalSignedNotional = 0;
        const cells = runningBots.map((b) => {
          const signedNotional = perBot.get(b.strategyId) ?? 0;
          totalSignedNotional += signedNotional;
          return {
            strategyId: b.strategyId,
            signedNotional,
            signedEqPct: equity && equity > 0 ? (signedNotional / equity) * 100 : null,
          };
        });
        const totalSignedEqPct = equity && equity > 0 ? (totalSignedNotional / equity) * 100 : null;
        const absEq = totalSignedEqPct !== null ? Math.abs(totalSignedEqPct) : 0;
        const capRatio = capPct && capPct > 0 ? (absEq / capPct) * 100 : 0;
        return {
          coin,
          cells,
          totalSignedNotional,
          totalSignedEqPct,
          overLimit: capRatio >= 100,
          nearLimit: capRatio >= 80,
        };
      })
      .sort((a, b) => Math.abs(b.totalSignedNotional) - Math.abs(a.totalSignedNotional));

    return { bots: runningBots, stoppedBots, rows, capPct };
  }, [botRows, equity, capPct]);

  // 5. 雙環視圖之列表資料、內外雙環弧段幾何與中心 HUD
  const dualModel = useMemo(() => {
    const lev = riskSummary.effectiveLeverage;
    const levText = lev !== null ? `${lev.toFixed(2)}x` : "—";
    const allocPct = riskSummary.allocUsedPct;
    const allocText = allocPct !== null ? `${Math.round(allocPct)}%` : "—";

    const buildCoinDual = (forceNested: boolean) => {
      const variant: AllocationDualVariant = forceNested ? "nested" : effectiveDualVariant;
      // D1 父子雙環：依空頭群降冪 → 多頭群降冪對齊內環
      const orderedCoins =
        variant === "nested"
          ? [
              ...coinRows.filter((c) => c.side === "short"),
              ...coinRows.filter((c) => c.side === "long"),
            ]
          : coinRows;

      const totalV = orderedCoins.reduce((a, c) => a + c.notional, 0);
      const shortCount = orderedCoins.filter((c) => c.side === "short").length;
      const longCount = orderedCoins.filter((c) => c.side === "long").length;

      let shortIdx = 0;
      let longIdx = 0;
      const slices: SliceItem[] = orderedCoins.map((c) => {
        let color = c.color;
        if (variant === "nested") {
          if (c.side === "short") {
            const op = shortCount <= 1 ? 0.92 : Math.max(0.55, 0.92 - shortIdx * 0.22);
            color = `color-mix(in srgb, var(--v2-down) ${Math.round(op * 100)}%, #14171f)`;
            shortIdx += 1;
          } else {
            const op = longCount <= 1 ? 0.92 : Math.max(0.55, 0.92 - longIdx * 0.22);
            color = `color-mix(in srgb, var(--v2-up) ${Math.round(op * 100)}%, #14171f)`;
            longIdx += 1;
          }
        }
        return {
          id: c.id,
          label: c.coin,
          shortLabel: c.coin,
          subRuns: [
            { text: c.side === "long" ? "多" : "空", tone: c.side === "long" ? "up" : "down" },
            ...(c.eqPct !== null
              ? [{ text: " · 佔權益 " }, { text: `${c.eqPct.toFixed(1)}%`, num: true, tone: c.overLimit ? ("warn" as const) : undefined }]
              : []),
          ],
          value: c.notional,
          displayValue: fmtUsdt(c.notional, { digits: 0 }) ?? "$0",
          exactValue: fmtUsdt(c.notional) ?? "$0.00",
          pctDisplay: c.eqPct !== null ? `${c.eqPct.toFixed(1)}%` : `${Math.round(c.sharePct)}%`,
          color,
          rowState: "active",
          statusText: c.overLimit ? "逾上限" : c.nearLimit ? "近上限" : undefined,
          statusTone: c.overLimit || c.nearLimit ? "warn" : undefined,
          nearLimit: c.overLimit || c.nearLimit,
          side: c.side,
        };
      });

      const outerArcs: ArcSegment[] = [];
      const innerArcs: ArcSegment[] = [];
      let acc = 0;

      if (variant === "nested" && totalV > 0) {
        const shortTotal = orderedCoins
          .filter((c) => c.side === "short")
          .reduce((a, c) => a + c.notional, 0);
        const longTotal = totalV - shortTotal;
        const shortDeg = (shortTotal / totalV) * 360;
        const longDeg = 360 - shortDeg;
        if (shortTotal > 0) {
          innerArcs.push({
            id: "grp-short",
            startDeg: shortTotal < totalV ? 1.8 : 0,
            endDeg: shortDeg - (shortTotal < totalV ? 1.8 : 0),
            color: "var(--v2-down)",
            opacity: 0.52,
          });
        }
        if (longTotal > 0) {
          innerArcs.push({
            id: "grp-long",
            startDeg: shortDeg + (longTotal < totalV ? 1.8 : 0),
            endDeg: shortDeg + longDeg - (longTotal < totalV ? 1.8 : 0),
            color: "var(--v2-up)",
            opacity: 0.52,
          });
        }
        for (const s of slices) {
          const span = (s.value / totalV) * 360;
          const gap = slices.length > 1 ? 1.4 : 0;
          outerArcs.push({
            id: s.id,
            sliceId: s.id,
            startDeg: acc + gap / 2,
            endDeg: acc + span - gap / 2,
            color: s.color,
          });
          acc += span;
        }
      } else if (variant === "target" && totalV > 0) {
        // D2（幣種）：外環佔總倉（滿圈）、內環佔總權益（未動用緩衝留空軌）
        let accIn = 0;
        const eqDenom = equity && equity > 0 ? equity : totalV;
        for (const s of slices) {
          const spanOut = (s.value / totalV) * 360;
          const gap = slices.length > 1 ? 1.4 : 0;
          outerArcs.push({
            id: s.id,
            sliceId: s.id,
            startDeg: acc + gap / 2,
            endDeg: acc + spanOut - gap / 2,
            color: s.color,
          });
          acc += spanOut;

          const spanIn = Math.min(358 - accIn, (s.value / eqDenom) * 360);
          if (spanIn > 1) {
            innerArcs.push({
              id: `in-${s.id}`,
              sliceId: s.id,
              startDeg: accIn + 0.8,
              endDeg: accIn + spanIn - 0.8,
              color: s.nearLimit ? "var(--v2-warn)" : s.color,
              opacity: 0.58,
            });
            accIn += spanIn;
          }
        }
      } else if (totalV > 0) {
        // D3 光學切面襯環：外主環＋內同角度 24% 低透明襯環
        for (const s of slices) {
          const span = (s.value / totalV) * 360;
          const gap = slices.length > 1 ? 1.4 : 0;
          outerArcs.push({
            id: s.id,
            sliceId: s.id,
            startDeg: acc + gap / 2,
            endDeg: acc + span - gap / 2,
            color: s.color,
          });
          innerArcs.push({
            id: `bezel-${s.id}`,
            sliceId: s.id,
            startDeg: acc + gap / 2,
            endDeg: acc + span - gap / 2,
            color: s.color,
            opacity: 0.24,
          });
          acc += span;
        }
      }

      const totText = fmtUsdt(totalV, { digits: 0 }) ?? "$0";
      const usedEqPct = equity && equity > 0 ? (totalV / equity) * 100 : null;
      const longPct = totalV > 0 ? Math.round((riskSummary.longNotional / totalV) * 100) : 0;
      const shortPct = totalV > 0 ? 100 - longPct : 0;

      const topCoin = coinRows[0];
      const topSummaryActive = styleCfg.summaryBand === "top";

      let hudLabel =
        variant === "nested"
          ? "內多空 · 外幣種"
          : topSummaryActive && topCoin?.eqPct !== null && topCoin?.eqPct !== undefined
          ? "最大單幣"
          : styleCfg.summaryBand === "footer"
          ? "實倉名目"
          : variant === "target"
          ? "內佔權益 · 外佔倉"
          : "持倉總名目";
      let hudValue =
        variant === "nested"
          ? totText
          : topSummaryActive && topCoin?.eqPct !== null && topCoin?.eqPct !== undefined
          ? `${topCoin.eqPct.toFixed(1)}%`
          : styleCfg.summaryBand === "footer"
          ? totText
          : variant === "target" && usedEqPct !== null
          ? `${usedEqPct.toFixed(1)}%`
          : totText;
      let hudSubRuns: TextRun[] =
        variant === "nested"
          ? [
              { text: `空 ${shortPct}`, num: true, tone: "down" },
              { text: " · " },
              { text: `多 ${longPct}`, num: true, tone: "up" },
            ]
          : topSummaryActive && topCoin?.eqPct !== null && topCoin?.eqPct !== undefined
          ? [
              { text: topCoin.coin },
              ...(capPct !== null ? [{ text: " · 上限 " }, { text: `${capPct.toFixed(0)}%`, num: true }] : []),
            ]
          : styleCfg.summaryBand === "footer"
          ? [{ text: `${slices.length}`, num: true }, { text: " 幣 · " }, { text: levText, num: true }]
          : variant === "target" && usedEqPct !== null
          ? [{ text: "緩衝 " }, { text: `${Math.max(0, 100 - usedEqPct).toFixed(1)}%`, num: true }]
          : [{ text: `${slices.length}`, num: true }, { text: " 幣 · " }, { text: levText, num: true }];
      let hudColor =
        variant !== "nested" && topSummaryActive && (topCoin?.overLimit || topCoin?.nearLimit)
          ? "var(--v2-warn)"
          : "var(--v2-fg)";

      if (hudUnit === "leverage") {
        hudLabel = "有效槓桿";
        hudValue = levText;
        hudSubRuns = [{ text: totText, num: true }];
      } else if (hudUnit === "pct") {
        const top = coinRows[0];
        hudLabel = top ? `${top.coin} 佔權益` : "最大單幣";
        hudValue = top?.eqPct !== null && top?.eqPct !== undefined ? `${top.eqPct.toFixed(1)}%` : "—";
        hudSubRuns = capPct !== null ? [{ text: "上限 " }, { text: `${capPct.toFixed(0)}%`, num: true }] : [];
        hudColor = top?.overLimit || top?.nearLimit ? "var(--v2-warn)" : "var(--v2-fg)";
      }

      return {
        variant,
        slices,
        outerArcs,
        innerArcs,
        hudLabel,
        hudValue,
        hudSubRuns,
        hudColor,
        totalVal: totalV,
      };
    };

    if (dim === "bot" && pf && pfData) {
      const variant = effectiveDualVariant;
      const totalBotV = botRows.reduce((a, b) => a + b.notional, 0);
      const anyNotional = totalBotV > 0;
      const slices: SliceItem[] = botRows.map((b) => ({
        id: b.strategyId,
        strategyId: b.strategyId,
        label: b.label,
        shortLabel: b.shortLabel,
        subRuns:
          b.rowState === "stopped"
            ? []
            : [
                { text: `${b.allocPct.toFixed(0)}%`, num: true },
                { text: " · " },
                { text: `${b.multiplier}x`, num: true },
                ...(b.legs.length > 0
                  ? [{ text: " · " }, { text: String(b.legs.length), num: true }, { text: " 倉" }]
                  : []),
              ],
        value: anyNotional ? b.notional : b.rowState === "stopped" ? 0 : b.allocPct,
        displayValue: anyNotional
          ? fmtUsdt(b.notional, { digits: 0 }) ?? "$0"
          : b.rowState === "stopped"
          ? "$0"
          : `${b.allocPct.toFixed(0)}%`,
        exactValue: anyNotional ? fmtUsdt(b.notional) ?? "$0.00" : `${b.allocPct.toFixed(0)}%`,
        color: b.color,
        rowState: b.rowState,
        statusText:
          b.rowState === "idle"
            ? b.state === "paused"
              ? "已暫停"
              : "待機空倉"
            : b.rowState === "stopped"
            ? "已停用"
            : undefined,
        statusTone: b.rowState === "idle" ? "idle" : b.rowState === "stopped" ? "stopped" : undefined,
      }));

      const outerArcs: ArcSegment[] = [];
      const innerArcs: ArcSegment[] = [];
      const activeBots = botRows.filter((b) => b.notional > 0);
      const chartDenom = anyNotional
        ? totalBotV
        : botRows.filter((b) => b.state !== "stopped").reduce((a, b) => a + b.allocPct, 0);

      if (variant === "nested" && anyNotional) {
        // D1（Bot 頁）：內環為各活躍 Bot，外環嚴格角度對齊展開各 Bot 持倉腿
        let acc = 0;
        for (const b of activeBots) {
          const botSpan = (b.notional / totalBotV) * 360;
          const gap = activeBots.length > 1 ? 1.8 : 0;
          innerArcs.push({
            id: `in-${b.strategyId}`,
            sliceId: b.strategyId,
            startDeg: acc + gap / 2,
            endDeg: acc + botSpan - gap / 2,
            color: b.color,
            opacity: 0.62,
          });
          let legAcc = acc;
          const legSum = b.legs.reduce((a, l) => a + l.notional, 0) || b.notional;
          b.legs.forEach((leg, lIdx) => {
            const legSpan = (leg.notional / legSum) * botSpan;
            const op = Math.max(0.45, 0.96 - lIdx * 0.14);
            outerArcs.push({
              id: `${b.strategyId}-${leg.instId}`,
              sliceId: b.strategyId,
              startDeg: legAcc + 0.8,
              endDeg: legAcc + legSpan - 0.8,
              color: b.color,
              opacity: op,
            });
            legAcc += legSpan;
          });
          acc += botSpan;
        }
      } else if (variant === "target" && chartDenom > 0) {
        // D2（Bot 頁預設）：內環＝核定配比（總和 <= 100%，未配比自然留空軌），外環＝實際持倉佔比
        let accOut = 0;
        for (const s of slices) {
          if (s.value <= 0) continue;
          const span = (s.value / chartDenom) * 360;
          const gap = slices.filter((x) => x.value > 0).length > 1 ? 1.6 : 0;
          outerArcs.push({
            id: s.id,
            sliceId: s.id,
            startDeg: accOut + gap / 2,
            endDeg: accOut + span - gap / 2,
            color: s.color,
          });
          accOut += span;
        }
        let accIn = 0;
        const targetBots = botRows.filter((b) => b.state !== "stopped" && b.allocPct > 0);
        for (const b of targetBots) {
          const span = Math.min(360 - accIn, (b.allocPct / 100) * 360);
          if (span > 1) {
            innerArcs.push({
              id: `tgt-${b.strategyId}`,
              sliceId: b.strategyId,
              startDeg: accIn + 1.0,
              endDeg: accIn + span - 1.0,
              color: b.rowState === "idle" ? "#6C7482" : b.color,
              opacity: b.rowState === "idle" ? 0.36 : 0.48,
            });
            accIn += span;
          }
        }
      } else if (chartDenom > 0) {
        // D3 光學切面襯環
        let acc = 0;
        for (const s of slices) {
          if (s.value <= 0) continue;
          const span = (s.value / chartDenom) * 360;
          const gap = slices.filter((x) => x.value > 0).length > 1 ? 1.6 : 0;
          outerArcs.push({
            id: s.id,
            sliceId: s.id,
            startDeg: acc + gap / 2,
            endDeg: acc + span - gap / 2,
            color: s.color,
          });
          innerArcs.push({
            id: `bezel-${s.id}`,
            sliceId: s.id,
            startDeg: acc + gap / 2,
            endDeg: acc + span - gap / 2,
            color: s.color,
            opacity: 0.24,
          });
          acc += span;
        }
      }

      const grossText = fmtUsdt(anyNotional ? totalBotV : riskSummary.grossNotional, { digits: 0 }) ?? "$0";
      const topSummaryActive = styleCfg.summaryBand === "top";
      let hudLabel =
        variant === "target"
          ? topSummaryActive
            ? "持倉策略"
            : "內核定 · 外實倉"
          : variant === "nested"
          ? "內 Bot · 外各倉"
          : "策略實倉";
      let hudValue =
        variant === "target"
          ? topSummaryActive
            ? `${riskSummary.activeBotCount}/${riskSummary.totalBotCount}`
            : grossText
          : grossText;
      let hudSubRuns: TextRun[] =
        variant === "target"
          ? topSummaryActive
            ? [{ text: "槓桿 " }, { text: levText, num: true }]
            : [{ text: levText, num: true }, { text: " · " }, { text: allocText, num: true }]
          : [{ text: `${riskSummary.activeBotCount}/${riskSummary.totalBotCount}`, num: true }, { text: " 運行" }];
      let hudColor = "var(--v2-fg)";

      if (hudUnit === "money") {
        if (topSummaryActive && variant === "target") {
          hudLabel = "持倉策略";
          hudValue = `${riskSummary.activeBotCount}/${riskSummary.totalBotCount}`;
          hudSubRuns = [{ text: "槓桿 " }, { text: levText, num: true }];
        } else {
          hudLabel = variant === "target" ? "內核定 · 外實倉" : "策略實倉";
          hudValue = grossText;
          hudSubRuns = [{ text: levText, num: true }, { text: " · " }, { text: allocText, num: true }];
        }
      } else if (hudUnit === "pct") {
        hudLabel = "資金已配比";
        hudValue = allocText;
        hudSubRuns = [
          { text: "持倉 " },
          { text: `${riskSummary.activeBotCount}/${riskSummary.totalBotCount}`, num: true },
        ];
        hudColor = "var(--v2-fg)";
      } else if (hudUnit === "leverage") {
        hudLabel = "有效槓桿";
        hudValue = levText;
        hudSubRuns = [{ text: grossText, num: true }];
      }

      return {
        variant,
        slices,
        outerArcs,
        innerArcs,
        hudLabel,
        hudValue,
        hudSubRuns,
        hudColor,
        totalVal: chartDenom,
      };
    }

    return buildCoinDual(dim === "direction");
  }, [
    dim,
    pf,
    pfData,
    coinRows,
    botRows,
    effectiveDualVariant,
    riskSummary,
    equity,
    capPct,
    hudUnit,
    styleCfg.summaryBand,
  ]);

  const showTopBand = styleCfg.summaryBand === "top" && !isMicroH;
  const showFooterBand = styleCfg.summaryBand === "footer" && !isMicroH;
  const showTopBottomRail = showTopBand && activeView === "dual" && !isCompactH;
  const isCompactArchBand = cardSize.w < 430;
  const isTightArchBand = cardSize.w < 530;
  const bandOverhead = showTopBand
    ? (isCompactArchBand ? 52 : 58) + (showTopBottomRail ? 28 : 0)
    : showFooterBand
    ? isCompactArchBand
      ? 52
      : 58
    : 0;

  const estBodyH = Math.max(76, cardSize.h - (isMicroH ? 50 : isCompactH ? 60 : 70) - bandOverhead);
  const estBodyW = Math.max(120, cardSize.w - (isMicroH ? 28 : isCompactH ? 32 : 40));
  const maxDonutSide = isMicroH ? 116 : showTopBand ? 204 : 224;
  const donutPx = sideBySide
    ? Math.max(
        84,
        Math.min(maxDonutSide, Math.floor(Math.min(estBodyH * 0.92, estBodyW * 0.4)))
      )
    : Math.max(104, Math.min(184, Math.floor(Math.min(estBodyH * 0.56, estBodyW * 0.5))));
  const innerCirclePx = (104 / 180) * donutPx;
  const hudCirclePx = Math.max(48, Math.round(innerCirclePx * 0.94));
  const isTinyDonut = donutPx < 114;
  const isMidDonut = donutPx < 156;

  const showInlineMicroBar = styleCfg.listStyle === "micro" && !isMicroH && cardSize.w >= 580;
  const showSubMicroBar = styleCfg.listStyle === "micro" && !isMicroH && !showInlineMicroBar;

  const hudValueFontPx = calcDonutHudFontSize(
    dualModel.hudValue,
    innerCirclePx,
    isTinyDonut ? 14 : isMidDonut ? 18 : sideBySide ? 21 : 19,
    10
  );

  // 動靜分層待機列（定案：tray 模式將無持倉 Bot 收進底部虛線列）
  const { primaryRows, trayRows } = useMemo(() => {
    const limited = dualModel.slices.slice(0, 6);
    if (styleCfg.idleMode !== "tray" || dim !== "bot") {
      return { primaryRows: limited, trayRows: [] as SliceItem[] };
    }
    const held = limited.filter((a) => a.rowState === "active");
    const idle = limited.filter((a) => a.rowState !== "active");
    if (held.length === 0 || idle.length === 0) {
      return { primaryRows: limited, trayRows: [] as SliceItem[] };
    }
    return { primaryRows: held, trayRows: idle };
  }, [dualModel.slices, styleCfg.idleMode, dim]);

  const activeSlice =
    dualModel.slices.find((a) => a.id === barHoveredId) ??
    dualModel.slices.find((a) => a.id === pinnedSliceId) ??
    dualModel.slices.find((a) => a.strategyId && a.strategyId === focusedStrategyId) ??
    null;

  const activeIdForViews = barHoveredId ?? pinnedSliceId ?? focusedStrategyId ?? null;

  // 當其他卡片（例如帳戶權益卡點擊「返回全帳戶」）清空全域策略聚焦時，同步解除本地 pinnedSliceId 避免甜甜圈死鎖
  const prevFocusedRef = useRef<string | null>(focusedStrategyId);
  useEffect(() => {
    const prev = prevFocusedRef.current;
    prevFocusedRef.current = focusedStrategyId;
    if (prev && !focusedStrategyId) {
      setPinnedSliceId(null);
    }
  }, [focusedStrategyId]);

  const handleSelectItem = useCallback(
    (id: string, strategyId?: string) => {
      setPinnedSliceId((prev) => (prev === id ? null : id));
      if (strategyId) {
        setFocusedStrategyId(focusedStrategyId === strategyId ? null : strategyId);
      }
    },
    [focusedStrategyId, setFocusedStrategyId]
  );

  // 頂部 / 底部 KPI 摘要文字（零尾差對齊）
  const alignedGross =
    dim === "bot" && riskSummary.activeBotCount > 0 && dualModel.totalVal > 0
      ? dualModel.totalVal
      : riskSummary.grossNotional;
  const summaryGrossText = masked ? "••••" : fmtUsdt(alignedGross, { digits: 0 }) ?? "$0";
  const summaryLevText =
    riskSummary.effectiveLeverage !== null ? `${riskSummary.effectiveLeverage.toFixed(2)}x` : "—";
  const summaryCapLevText =
    riskSummary.contractLeverage !== null ? `${riskSummary.contractLeverage.toFixed(1)}x` : null;
  const summaryAllocText =
    riskSummary.allocUsedPct !== null ? `${Math.round(riskSummary.allocUsedPct)}%` : "—";
  const summaryNetText = masked
    ? "••••"
    : riskSummary.hasPositions
    ? fmtUsdt(riskSummary.netExposure, { sign: true, digits: 0 }) ?? "$0"
    : "$0";
  const summaryNetColor = !riskSummary.hasPositions
    ? "var(--v2-muted)"
    : riskSummary.netExposure >= 0
    ? "var(--v2-up)"
    : "var(--v2-down)";
  const grossEqPct = equity && equity > 0 ? (alignedGross / equity) * 100 : null;
  const grossEqPctText = grossEqPct !== null ? `${grossEqPct.toFixed(1)}%` : null;
  const grossEqIntText = grossEqPct !== null ? `${Math.round(grossEqPct)}%` : null;
  const allocRemainPct =
    riskSummary.allocUsedPct !== null ? Math.max(0, Math.round(100 - riskSummary.allocUsedPct)) : null;
  const longShortTotal = riskSummary.longNotional + riskSummary.shortNotional;
  const longRatioPct =
    longShortTotal > 0 ? Math.round((riskSummary.longNotional / longShortTotal) * 100) : 0;
  const shortRatioPct = longShortTotal > 0 ? 100 - longRatioPct : 0;
  const netEqPct =
    equity && equity > 0 && riskSummary.hasPositions
      ? (riskSummary.netExposure / equity) * 100
      : null;
  const overLimitCount = coinRows.filter((c) => c.overLimit).length;
  const longText = masked ? "••••" : fmtUsdt(riskSummary.longNotional, { digits: 0 }) ?? "$0";
  const shortText = masked ? "••••" : fmtUsdt(riskSummary.shortNotional, { digits: 0 }) ?? "$0";

  const renderStateDot = (s: SliceItem) => {
    if (s.rowState === "idle") {
      return (
        <span
          className="size-1.5 rounded-full shrink-0"
          style={{ background: "transparent", border: `1.5px solid ${s.color}` }}
        />
      );
    }
    if (s.rowState === "stopped") {
      return (
        <span
          className="size-1.5 rounded-full shrink-0"
          style={{ background: "rgba(255, 255, 255, 0.22)" }}
        />
      );
    }
    return <span className="size-1.5 rounded-full shrink-0" style={{ background: s.color }} />;
  };

  // 雙環線寬與半徑規格（依 D1 / D2 / D3 調研規範）
  const dualGeom =
    dualModel.variant === "nested"
      ? { outR: 74, outSw: 8, inR: 59, inSw: 5, showInTrack: false, showInnerHairline: false }
      : dualModel.variant === "target"
      ? { outR: 74, outSw: 7, inR: 60, inSw: 4.5, showInTrack: true, showInnerHairline: false }
      : { outR: 75, outSw: 6.5, inR: 66.5, inSw: 3.5, showInTrack: false, showInnerHairline: true };

  return (
    <div
      ref={cardRef}
      data-allocation-view={activeView}
      data-allocation-dual={effectiveDualVariant}
      data-allocation-list={styleCfg.listStyle}
      data-allocation-idle={styleCfg.idleMode}
      data-allocation-band={styleCfg.summaryBand}
      className="flex h-full min-h-0 flex-col"
    >
      {/* 標頭：統一 V2CardHeader（44px 單行無硬底線、窄卡保標題並自動緊湊分頁與視圖鈕） */}
      <V2CardHeader
        compact={isCompactH}
        title={isZh ? "曝險與配置" : "Exposure & Allocation"}
        right={
          <>
            <div className="v2-seg shrink-0" role="tablist">
              {(
                [
                  { id: "coin", label: "幣種" },
                  { id: "bot", label: "Bot" },
                  { id: "direction", label: "多空" },
                  { id: "matrix", label: "矩陣" },
                ] as const
              ).map((t) => {
                const on = dim === t.id;
                return (
                  <button
                    key={t.id}
                    type="button"
                    role="tab"
                    aria-selected={on}
                    data-active={on}
                    onClick={() => {
                      setDim(t.id);
                      setPinnedSliceId(null);
                      setBarHoveredId(null);
                    }}
                    className={`v2-seg-btn ${cardSize.w < 340 ? "!px-1.5" : ""}`}
                  >
                    {t.label}
                  </button>
                );
              })}
            </div>

            <AllocationStylePopover
              dim={dim}
              styleCfg={styleCfg}
              onSelectView={handleSelectView}
              onUpdateStyle={handleUpdateStyle}
              onReset={handleResetStyle}
              isZh={isZh}
              compact={cardSize.w < 410}
            />
          </>
        }
      />

      {/* 方案 2（卡片上）：純文字 3 欄瑞士建築格線（零進度長條、滿高細縱線、零主題跳色） */}
      {showTopBand && (
        <div
          data-testid="v2-allocation-top-band"
          data-no-drag
          className={`grid shrink-0 grid-cols-3 ${
            isCompactH ? "mx-4 py-1.5" : "mx-5 py-2"
          }`}
          style={{
            borderTop: "1px solid rgba(255, 255, 255, 0.055)",
            borderBottom: "1px solid rgba(255, 255, 255, 0.06)",
          }}
        >
          <div className={`min-w-0 flex flex-col gap-0.5 ${isCompactArchBand ? "pr-2" : "pr-3"}`}>
            <div className="flex items-baseline justify-between gap-1 text-t1 text-muted-foreground min-w-0">
              <span className="truncate">實倉名目</span>
              {!isCompactArchBand && (
                <span className="text-muted-foreground/65 shrink-0 whitespace-nowrap">
                  {grossEqIntText ? (
                    <>
                      <span className="v2-num">{grossEqIntText}</span> 權益
                    </>
                  ) : null}
                  {grossEqIntText && riskSummary.effectiveLeverage !== null ? " · " : ""}
                  {riskSummary.effectiveLeverage !== null ? (
                    <span className="v2-num">{summaryLevText}</span>
                  ) : null}
                </span>
              )}
            </div>
            <div
              className={`v2-num font-semibold text-foreground leading-tight tracking-tight truncate ${
                isCompactArchBand ? "text-t4" : "text-t5"
              }`}
            >
              {summaryGrossText}
            </div>
          </div>

          <div
            className={`min-w-0 flex flex-col gap-0.5 ${isCompactArchBand ? "px-2" : "px-3.5"}`}
            style={{ borderLeft: "1px solid rgba(255, 255, 255, 0.06)" }}
          >
            <div className="flex items-baseline justify-between gap-1 text-t1 text-muted-foreground min-w-0">
              <span className="truncate">資金配比</span>
              {!isCompactArchBand && (
                <span className="text-muted-foreground/65 shrink-0 whitespace-nowrap">
                  {!isTightArchBand && riskSummary.totalBotCount > 0 ? (
                    <>
                      <span className="v2-num">
                        {riskSummary.activeBotCount}/{riskSummary.totalBotCount}
                      </span>{" "}
                      Bot
                    </>
                  ) : null}
                  {!isTightArchBand && riskSummary.totalBotCount > 0 && allocRemainPct !== null
                    ? " · "
                    : ""}
                  {allocRemainPct !== null ? (
                    allocRemainPct > 0 ? (
                      <>
                        餘 <span className="v2-num">{allocRemainPct}%</span>
                      </>
                    ) : (
                      "已滿"
                    )
                  ) : null}
                </span>
              )}
            </div>
            <div
              className={`v2-num font-semibold text-foreground leading-tight tracking-tight truncate ${
                isCompactArchBand ? "text-t4" : "text-t5"
              }`}
            >
              {summaryAllocText}
            </div>
          </div>

          <div
            className={`min-w-0 flex flex-col gap-0.5 ${isCompactArchBand ? "pl-2" : "pl-3.5"}`}
            style={{ borderLeft: "1px solid rgba(255, 255, 255, 0.06)" }}
          >
            <div className="flex items-baseline justify-between gap-1 text-t1 text-muted-foreground min-w-0">
              <span className="truncate">{isTightArchBand ? "淨敞口" : "多空淨敞口"}</span>
              {!isCompactArchBand && longShortTotal > 0 && (
                <span className="text-muted-foreground/65 shrink-0 whitespace-nowrap">
                  多 <span className="v2-num">{longRatioPct}%</span> / 空{" "}
                  <span className="v2-num">{shortRatioPct}%</span>
                </span>
              )}
            </div>
            <div
              className={`v2-num font-semibold leading-tight tracking-tight truncate ${
                isCompactArchBand ? "text-t4" : "text-t5"
              }`}
              style={{ color: summaryNetColor }}
            >
              {summaryNetText}
            </div>
          </div>
        </div>
      )}

      {/* 主內容區（依當前分頁語意視圖分流渲染；雙環解鎖尺寸＋列表等高舒展，子彈列彈性撐滿） */}
      <div
        data-scale-tier={heightTier}
        className={`v2-scroll flex flex-1 min-h-0 flex-col overflow-y-auto ${
          isMicroH ? "px-3.5 py-1.5" : isCompactH ? "px-4 py-2" : "px-5 pt-2 pb-2"
        }`}
      >
        <div
          className={
            activeView === "dual"
              ? "my-auto w-full"
              : "flex flex-1 min-h-0 flex-col w-full"
          }
          data-no-drag
        >
          {activeView === "bullet" && (
            <BulletExposureView
              mode={dim === "bot" ? "bot" : "coin"}
              coins={coinRows}
              bots={botRows}
              capPct={capPct}
              idleMode={styleCfg.idleMode}
              isCompact={isCompactH}
              masked={masked}
              activeId={activeIdForViews}
              onHover={setBarHoveredId}
              onSelect={handleSelectItem}
            />
          )}

          {(activeView === "diverging" || activeView === "treemap" || activeView === "matrix") && (
            <Suspense fallback={null}>
              <LazySecondaryViews
                view={activeView}
                dim={dim}
                coins={coinRows}
                bots={botRows}
                matrix={crossMatrix}
                capPct={capPct}
                longNotional={riskSummary.longNotional}
                shortNotional={riskSummary.shortNotional}
                masked={masked}
                activeId={activeIdForViews}
                onHover={setBarHoveredId}
                onSelect={handleSelectItem}
              />
            </Suspense>
          )}

          {activeView === "dual" && (
            <div
              className={`flex w-full items-center ${
                sideBySide
                  ? isMicroH
                    ? "flex-row gap-3"
                    : isCompactH || cardSize.w < 540
                    ? "flex-row gap-4"
                    : "flex-row gap-6"
                  : "flex-col gap-3.5"
              }`}
            >
              {/* 左側：機構雙環 SVG（D1 父子對齊 / D2 目標×實倉 / D3 光學切面） */}
              <div
                data-testid="v2-allocation-donut"
                className="relative shrink-0"
                style={{ width: donutPx, height: donutPx }}
              >
                <svg viewBox="0 0 180 180" className="size-full">
                  {/* 外環底軌 */}
                  <circle
                    cx="90"
                    cy="90"
                    r={dualGeom.outR}
                    fill="none"
                    stroke="rgba(255,255,255,0.05)"
                    strokeWidth={dualGeom.outSw}
                  />
                  {/* D2 內環參考空軌（自然表現未配比或現金緩衝） */}
                  {dualGeom.showInTrack && (
                    <circle
                      cx="90"
                      cy="90"
                      r={dualGeom.inR}
                      fill="none"
                      stroke="rgba(255,255,255,0.055)"
                      strokeWidth={dualGeom.inSw}
                    />
                  )}
                  {/* D3 內細框線 */}
                  {dualGeom.showInnerHairline && (
                    <circle
                      cx="90"
                      cy="90"
                      r={58.5}
                      fill="none"
                      stroke="rgba(255,255,255,0.06)"
                      strokeWidth={0.75}
                    />
                  )}

                  {/* 內環弧段 */}
                  {dualModel.innerArcs.map((seg) => {
                    const d = arcPath(90, 90, dualGeom.inR, seg.startDeg, seg.endDeg);
                    if (!d) return null;
                    const dimmed = Boolean(
                      activeSlice && seg.sliceId && seg.sliceId !== activeSlice.id
                    );
                    return (
                      <path
                        key={seg.id}
                        d={d}
                        fill="none"
                        stroke={seg.color}
                        strokeWidth={dualGeom.inSw}
                        strokeLinecap="butt"
                        opacity={dimmed ? 0.16 : seg.opacity ?? 0.55}
                        className="transition-opacity duration-150"
                      />
                    );
                  })}

                  {/* 外環主配置弧段 */}
                  {dualModel.outerArcs.map((seg) => {
                    const d = arcPath(90, 90, dualGeom.outR, seg.startDeg, seg.endDeg);
                    if (!d) return null;
                    const targetSlice = dualModel.slices.find((s) => s.id === seg.sliceId);
                    const isActive = Boolean(activeSlice && seg.sliceId === activeSlice.id);
                    const dimmed = Boolean(activeSlice && seg.sliceId !== activeSlice.id);
                    return (
                      <path
                        key={seg.id}
                        d={d}
                        fill="none"
                        stroke={seg.color}
                        strokeWidth={isActive ? dualGeom.outSw + 2 : dualGeom.outSw}
                        strokeLinecap="butt"
                        opacity={dimmed ? 0.22 : seg.opacity ?? 0.96}
                        className="transition-all duration-150 cursor-pointer"
                        onClick={(e) => {
                          e.stopPropagation();
                          if (targetSlice) {
                            handleSelectItem(targetSlice.id, targetSlice.strategyId);
                          }
                        }}
                      />
                    );
                  })}
                </svg>

                {/* 等寬高正圓心 HUD */}
                <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center text-center">
                  {activeSlice ? (
                    <V2Tooltip label="點擊解除鎖定，返回總覽" side="top">
                      <button
                        type="button"
                        onClick={() => {
                          setPinnedSliceId(null);
                          if (
                            activeSlice.strategyId &&
                            focusedStrategyId === activeSlice.strategyId
                          ) {
                            setFocusedStrategyId(null);
                          }
                        }}
                        style={{ width: hudCirclePx, height: hudCirclePx }}
                        className={`pointer-events-auto flex flex-col items-center justify-center rounded-full px-1.5 cursor-pointer focus:outline-none focus-visible:ring-1 focus-visible:ring-[var(--v2-accent)] ${
                          isTinyDonut ? "gap-0.5 py-0" : "gap-1 py-1"
                        }`}
                      >
                        {!isTinyDonut && (
                          <span
                            className="text-t1 leading-none text-muted-foreground truncate"
                            style={{ maxWidth: Math.round(innerCirclePx * 0.82) }}
                          >
                            {activeSlice.shortLabel}
                          </span>
                        )}
                        <span
                          className="v2-num font-bold text-foreground leading-none tracking-tight whitespace-nowrap"
                          style={{
                            fontSize: calcDonutHudFontSize(
                              dualModel.totalVal > 0
                                ? `${Math.round((activeSlice.value / dualModel.totalVal) * 100)}%`
                                : "0%",
                              innerCirclePx,
                              isTinyDonut ? 14 : isMidDonut ? 18 : 21,
                              10
                            ),
                          }}
                        >
                          {dualModel.totalVal > 0
                            ? `${Math.round((activeSlice.value / dualModel.totalVal) * 100)}%`
                            : "0%"}
                        </span>
                        <span
                          className="v2-num text-t1 leading-none text-muted-foreground whitespace-nowrap truncate"
                          style={{ maxWidth: Math.round(innerCirclePx * 0.84) }}
                        >
                          {isTinyDonut
                            ? activeSlice.shortLabel
                            : masked && activeSlice.displayValue.includes("$")
                            ? "••••"
                            : activeSlice.displayValue}
                        </span>
                      </button>
                    </V2Tooltip>
                  ) : (
                    <V2Tooltip label="點擊切換中心指標（名目 / 槓桿 / 配比）" side="top">
                      <button
                        type="button"
                        data-testid="v2-allocation-hud-toggle"
                        onClick={() => setHudUnit((u) => nextHudUnit(u))}
                        style={{ width: hudCirclePx, height: hudCirclePx }}
                        className={`pointer-events-auto flex flex-col items-center justify-center rounded-full px-1.5 py-1 transition-colors cursor-pointer hover:bg-white/[0.04] focus:outline-none focus-visible:ring-1 focus-visible:ring-[var(--v2-accent)] ${
                          isTinyDonut ? "gap-0.5" : "gap-1"
                        }`}
                      >
                        {!isTinyDonut && (
                          <span
                            className="text-t1 leading-none text-muted-foreground truncate"
                            style={{ maxWidth: Math.round(innerCirclePx * 0.84) }}
                          >
                            {dualModel.hudLabel}
                          </span>
                        )}
                        <span
                          className="v2-num font-bold leading-none whitespace-nowrap"
                          style={{
                            color: dualModel.hudColor,
                            fontSize: hudValueFontPx,
                            letterSpacing: "-0.025em",
                          }}
                        >
                          {masked && dualModel.hudValue.includes("$") ? "••••" : dualModel.hudValue}
                        </span>
                        {!isTinyDonut && dualModel.hudSubRuns.length > 0 && (
                          <span
                            className="text-t1 leading-none text-muted-foreground/90 whitespace-nowrap truncate"
                            style={{ maxWidth: Math.round(innerCirclePx * 0.86) }}
                          >
                            {renderRuns(dualModel.hudSubRuns)}
                          </span>
                        )}
                      </button>
                    </V2Tooltip>
                  )}
                </div>
              </div>

              {/* 右側：定案髮絲底軌列表（與雙環上下緣精準齊平，消除上下浮空黑洞）＋ 動靜待機列 */}
              <div
                className="flex-1 min-w-0 w-full flex flex-col justify-between"
                style={
                  sideBySide && !isMicroH && dualModel.slices.length > 0
                    ? { minHeight: donutPx }
                    : undefined
                }
              >
                {dualModel.slices.length === 0 ? (
                  <p className="text-t2 text-muted-foreground text-center py-4">目前無持倉曝險</p>
                ) : (
                  <>
                    <div
                      className={
                        isMicroH && sideBySide && cardSize.w >= 468
                          ? "grid grid-cols-2 gap-x-2.5 gap-y-0.5"
                          : sideBySide &&
                            !isMicroH &&
                            primaryRows.length >= 3 &&
                            primaryRows.length <= 5 &&
                            trayRows.length === 0
                          ? "flex flex-1 flex-col justify-between gap-1"
                          : sideBySide && !isMicroH && primaryRows.length <= 2
                          ? "flex flex-1 flex-col justify-center gap-3"
                          : styleCfg.listStyle === "hairline"
                          ? "space-y-1.5"
                          : styleCfg.listStyle === "micro"
                          ? "space-y-0.5"
                          : "flex flex-col"
                      }
                    >
                      {primaryRows.map((s, idx) => {
                        const share = dualModel.totalVal > 0 ? s.value / dualModel.totalVal : 0;
                        const barPct = Math.max(0, Math.min(100, share * 100));
                        const isActive = activeSlice?.id === s.id;
                        const isDimmed = Boolean(activeSlice && !isActive);
                        const isStopped = s.rowState === "stopped";
                        const showDivider =
                          styleCfg.listStyle === "clean" &&
                          idx < primaryRows.length - 1 &&
                          !(isMicroH && sideBySide && cardSize.w >= 468);

                        return (
                          <V2Tooltip
                            key={s.id}
                            label={`${s.label} · ${s.exactValue ?? s.displayValue} (${Math.round(barPct)}%)`}
                            side="left"
                          >
                            <button
                              type="button"
                              onMouseEnter={() => setBarHoveredId(s.id)}
                              onMouseLeave={() => setBarHoveredId(null)}
                              onClick={() => handleSelectItem(s.id, s.strategyId)}
                              className={`group flex w-full flex-col rounded-lg text-left transition-all duration-150 cursor-pointer ${
                                styleCfg.listStyle === "hairline"
                                  ? isMicroH
                                    ? "gap-1 px-2 py-1"
                                    : "gap-1.5 px-2 py-1.5"
                                  : isMicroH
                                  ? "px-1.5 py-1"
                                  : "px-2 py-1.5"
                              }`}
                              style={{
                                background: isActive ? "rgba(255, 255, 255, 0.05)" : "transparent",
                                borderBottom: showDivider
                                  ? "1px solid rgba(255, 255, 255, 0.045)"
                                  : undefined,
                                borderBottomLeftRadius: showDivider && !isActive ? 0 : undefined,
                                borderBottomRightRadius: showDivider && !isActive ? 0 : undefined,
                                opacity: isDimmed ? 0.34 : isStopped ? 0.45 : 1,
                              }}
                            >
                              <div className="flex w-full items-center justify-between gap-2">
                                <div className="flex items-center gap-2 min-w-0 flex-1">
                                  {renderStateDot(s)}
                                  <div className="min-w-0 flex-1">
                                    <div className="flex items-baseline gap-1.5 min-w-0">
                                      <span
                                        className={`${
                                          isMicroH ? "text-t1" : "text-t2"
                                        } font-semibold text-foreground truncate`}
                                      >
                                        {s.label}
                                      </span>
                                      {s.statusText && (
                                        <span
                                          className="text-t1 shrink-0"
                                          style={{
                                            color:
                                              s.statusTone === "warn"
                                                ? "var(--v2-warn)"
                                                : "var(--v2-muted)",
                                          }}
                                        >
                                          {s.statusText}
                                        </span>
                                      )}
                                    </div>
                                    {!isMicroH && (s.subRuns.length > 0 || (showSubMicroBar && s.value > 0)) && (
                                      <div className="mt-0.5 flex items-center gap-1.5 min-w-0">
                                        {s.subRuns.length > 0 && (
                                          <span className="text-t1 leading-tight text-muted-foreground/85 truncate">
                                            {renderRuns(s.subRuns)}
                                          </span>
                                        )}
                                        {showSubMicroBar && s.value > 0 && (
                                          <span
                                            className="ml-auto w-9 shrink-0 overflow-hidden rounded-full"
                                            style={{ height: 2.5, background: "rgba(255, 255, 255, 0.07)" }}
                                            aria-hidden="true"
                                          >
                                            <span
                                              className="block h-full rounded-full"
                                              style={{ width: `${barPct}%`, background: s.color }}
                                            />
                                          </span>
                                        )}
                                      </div>
                                    )}
                                  </div>
                                </div>

                                {showInlineMicroBar && (
                                  <div
                                    className="w-11 shrink-0 overflow-hidden rounded-full"
                                    style={{ height: 2.5, background: "rgba(255, 255, 255, 0.07)" }}
                                    aria-hidden="true"
                                  >
                                    <div
                                      className="h-full rounded-full"
                                      style={{ width: `${barPct}%`, background: s.color }}
                                    />
                                  </div>
                                )}

                                <div className="flex items-baseline gap-2.5 shrink-0">
                                  {!isMicroH && (
                                    <span
                                      className="v2-num text-t2 font-semibold text-right min-w-[58px]"
                                      style={{
                                        color: s.value <= 0 ? "var(--v2-dim)" : "var(--v2-fg)",
                                      }}
                                    >
                                      {masked && s.displayValue.includes("$") ? "••••" : s.displayValue}
                                    </span>
                                  )}
                                  <span
                                    className="v2-num text-t1 font-semibold text-right min-w-[38px]"
                                    style={{
                                      color: s.nearLimit
                                        ? "var(--v2-warn)"
                                        : s.value <= 0
                                        ? "var(--v2-dim)"
                                        : "var(--v2-muted)",
                                    }}
                                  >
                                    {s.pctDisplay ?? `${Math.round(barPct)}%`}
                                  </span>
                                </div>
                              </div>

                              {/* 已定案：極細髮絲底軌 */}
                              {styleCfg.listStyle === "hairline" && (
                                <div
                                  className="w-full overflow-hidden rounded-full"
                                  style={{ height: 1.5, background: "rgba(255, 255, 255, 0.06)" }}
                                  aria-hidden="true"
                                >
                                  <div
                                    className="h-full rounded-full transition-all duration-200"
                                    style={{ width: `${barPct}%`, background: s.color }}
                                  />
                                </div>
                              )}
                            </button>
                          </V2Tooltip>
                        );
                      })}
                    </div>

                    {/* 已定案：無持倉 Bot 收至待機列 */}
                    {trayRows.length > 0 && (
                      <div
                        data-testid="v2-allocation-idle-tray"
                        className="mt-auto flex flex-wrap items-center gap-x-4 gap-y-1 px-2 pt-2"
                        style={{ borderTop: "1px dashed rgba(255, 255, 255, 0.08)" }}
                      >
                        {trayRows.map((s) => {
                          const isActive = activeSlice?.id === s.id;
                          const isStopped = s.rowState === "stopped";
                          return (
                            <button
                              key={s.id}
                              type="button"
                              onMouseEnter={() => setBarHoveredId(s.id)}
                              onMouseLeave={() => setBarHoveredId(null)}
                              onClick={() => handleSelectItem(s.id, s.strategyId)}
                              className="inline-flex items-center gap-1.5 rounded-md px-1.5 py-0.5 text-t1 transition-colors hover:bg-white/[0.045] cursor-pointer"
                              style={{
                                background: isActive ? "rgba(255, 255, 255, 0.06)" : undefined,
                                color: isStopped ? "var(--v2-dim)" : "var(--v2-muted)",
                              }}
                            >
                              {renderStateDot(s)}
                              <span className="font-medium">{s.shortLabel}</span>
                              {s.statusText && <span>{s.statusText}</span>}
                            </button>
                          );
                        })}
                      </div>
                    )}
                  </>
                )}
              </div>
            </div>
          )}
        </div>
      </div>

      {/* 方案 2 貼底極簡 1 行封口線（僅雙環視圖顯示，避免與子彈列／多空軸既有底列重複） */}
      {showTopBottomRail && (
        <div
          data-testid="v2-allocation-bottom-rail"
          data-no-drag
          className="mx-5 flex shrink-0 items-center justify-between gap-2 pb-2.5 pt-2 text-t1 text-muted-foreground"
          style={{ borderTop: "1px solid rgba(255, 255, 255, 0.055)" }}
        >
          <span className="truncate">
            多{" "}
            <span className="v2-num" style={{ color: "var(--v2-up)" }}>
              {longText}
            </span>{" "}
            · 空{" "}
            <span className="v2-num" style={{ color: "var(--v2-down)" }}>
              {shortText}
            </span>
            {cardSize.w >= 520 && effectiveDualVariant === "target" && dim === "coin" && (
              <span className="text-muted-foreground/75"> · 內環佔權益 / 外環佔實倉</span>
            )}
          </span>
          <span className="shrink-0 whitespace-nowrap">
            {overLimitCount > 0 ? (
              <span className="font-medium" style={{ color: "var(--v2-warn)" }}>
                <span className="v2-num">{overLimitCount}</span> 幣逾單幣上限
              </span>
            ) : riskSummary.totalBotCount > 0 ? (
              <>
                <span className="v2-num">
                  {riskSummary.activeBotCount}/{riskSummary.totalBotCount}
                </span>{" "}
                Bot 持倉中
              </>
            ) : null}
          </span>
        </div>
      )}

      {/* 方案 1（卡片下）：貼底 3 欄純文字建築底座（零額外長條、滿高細縱線、零主題跳色） */}
      {showFooterBand && (
        <div
          data-testid="v2-allocation-footer-band"
          data-no-drag
          className={`grid shrink-0 grid-cols-3 ${
            isCompactH ? "mx-4 pt-2 pb-2" : "mx-5 pt-2.5 pb-3"
          }`}
          style={{ borderTop: "1px solid rgba(255, 255, 255, 0.065)" }}
        >
          <div className={`min-w-0 flex flex-col gap-0.5 ${isCompactArchBand ? "pr-2" : "pr-3"}`}>
            <div className="flex items-baseline justify-between gap-1 text-t1 text-muted-foreground min-w-0">
              <span className="truncate">{grossEqPctText ? "實倉佔權益" : "實倉名目"}</span>
              {!isCompactArchBand && summaryCapLevText && (
                <span className="text-muted-foreground/65 shrink-0 whitespace-nowrap">
                  上限 <span className="v2-num">{summaryCapLevText}</span>
                </span>
              )}
            </div>
            <div className="flex items-baseline gap-1.5 min-w-0">
              <span
                className={`v2-num font-semibold text-foreground leading-tight tracking-tight truncate ${
                  isCompactArchBand ? "text-t4" : "text-t5"
                }`}
              >
                {grossEqPctText ?? summaryGrossText}
              </span>
              {!isCompactArchBand && grossEqPctText && riskSummary.effectiveLeverage !== null && (
                <span className="v2-num text-t1 text-muted-foreground/70 shrink-0 whitespace-nowrap">
                  · {summaryLevText}
                </span>
              )}
            </div>
          </div>

          <div
            className={`min-w-0 flex flex-col gap-0.5 ${isCompactArchBand ? "px-2" : "px-3.5"}`}
            style={{ borderLeft: "1px solid rgba(255, 255, 255, 0.06)" }}
          >
            <div className="flex items-baseline justify-between gap-1 text-t1 text-muted-foreground min-w-0">
              <span className="truncate">資金配比</span>
              {!isCompactArchBand && riskSummary.totalBotCount > 0 && (
                <span className="text-muted-foreground/65 shrink-0 whitespace-nowrap">
                  <span className="v2-num">
                    {riskSummary.activeBotCount}/{riskSummary.totalBotCount}
                  </span>{" "}
                  {isTightArchBand ? "持倉" : "Bot 持倉中"}
                </span>
              )}
            </div>
            <div className="flex items-baseline gap-1.5 min-w-0">
              <span
                className={`v2-num font-semibold text-foreground leading-tight tracking-tight truncate ${
                  isCompactArchBand ? "text-t4" : "text-t5"
                }`}
              >
                {summaryAllocText}
              </span>
              {!isCompactArchBand && allocRemainPct !== null && (
                <span className="text-t1 text-muted-foreground/70 shrink-0 whitespace-nowrap">
                  {allocRemainPct > 0 ? (
                    <>
                      · 餘 <span className="v2-num">{allocRemainPct}%</span>
                    </>
                  ) : (
                    "· 已滿"
                  )}
                </span>
              )}
            </div>
          </div>

          <div
            className={`min-w-0 flex flex-col gap-0.5 ${isCompactArchBand ? "pl-2" : "pl-3.5"}`}
            style={{ borderLeft: "1px solid rgba(255, 255, 255, 0.06)" }}
          >
            <div className="flex items-baseline justify-between gap-1 text-t1 text-muted-foreground min-w-0">
              <span className="truncate">{isTightArchBand ? "淨敞口" : "多空淨敞口"}</span>
              {!isCompactArchBand && longShortTotal > 0 && (
                <span className="text-muted-foreground/65 shrink-0 whitespace-nowrap">
                  多 <span className="v2-num">{longRatioPct}%</span> / 空{" "}
                  <span className="v2-num">{shortRatioPct}%</span>
                </span>
              )}
            </div>
            <div className="flex items-baseline gap-1.5 min-w-0">
              <span
                className={`v2-num font-semibold leading-tight tracking-tight truncate ${
                  isCompactArchBand ? "text-t4" : "text-t5"
                }`}
                style={{ color: summaryNetColor }}
              >
                {summaryNetText}
              </span>
              {!isCompactArchBand && netEqPct !== null && (
                <span className="v2-num text-t1 text-muted-foreground/70 shrink-0 whitespace-nowrap">
                  ({netEqPct > 0 ? "+" : ""}
                  {Math.round(netEqPct)}%)
                </span>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
});
