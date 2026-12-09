import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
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
  getAllocationPresetConfig,
  loadAllocationStyle,
  saveAllocationStyle,
  type AllocationPresetId,
  type AllocationStyleConfig,
} from "@/v2/lib/allocation-style";
import { AllocationStylePopover } from "./AllocationStylePopover";

/** 高純度即時風控三維度（損益歸因移交專屬 /performance 頁面，資金結構條歸位左卡總權益下方） */
type Dimension = "bot" | "coin" | "direction";
type HudUnit = "money" | "leverage" | "pct";
type RowState = "active" | "idle" | "stopped";

interface TextRun {
  text: string;
  num?: boolean;
}

interface SliceItem {
  id: string;
  label: string;
  shortLabel: string;
  subRuns: TextRun[];
  value: number;
  displayValue: string;
  exactValue?: string;
  color: string;
  strategyId?: string;
  rowState: RowState;
  tag?: { text: string; tone: "idle" | "stopped" | "warn" };
  isLoss?: boolean;
  nearLimit?: boolean;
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

const SWISS_PALETTE = [
  "#C8A96E",
  "#6EA8E5",
  "#35B37E",
  "#DF9452",
  "#4CC3D1",
  "#94A3B8",
  "#7D8590",
];

/** 60 格／12 大格精密錶盤刻度（以 2 個 dasharray 圓環取代 60 個獨立 SVG line，減省 58 個 DOM 節點且縮放 60fps） */
const CHRONO_TICK_R = 83.5;
const CHRONO_TICK_C = 2 * Math.PI * CHRONO_TICK_R;
const CHRONO_MINOR_DASH = `0.9 ${(CHRONO_TICK_C / 60 - 0.9).toFixed(3)}`;
const CHRONO_MAJOR_DASH = `1.25 ${(CHRONO_TICK_C / 12 - 1.25).toFixed(3)}`;

const HUD_CYCLE_ORDER: readonly HudUnit[] = ["money", "leverage", "pct"];

function nextHudUnit(u: HudUnit): HudUnit {
  const idx = HUD_CYCLE_ORDER.indexOf(u);
  return HUD_CYCLE_ORDER[(idx + 1) % HUD_CYCLE_ORDER.length];
}

function shortTitleOf(label: string): string {
  const parts = label.split("·");
  return parts[0].trim() || label;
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
  return runs.map((r, i) =>
    r.num ? (
      <span key={i} className="v2-num">
        {r.text}
      </span>
    ) : (
      <span key={i}>{r.text}</span>
    )
  );
}

/**
 * 曝險與配置卡片（Swiss Noir 瑞士私行甜甜圈儀錶）
 * - 支援 5 款開箱預設（精密錶盤 / 雙環同心 / 頂部 KPI＋動靜分層 / 混搭 A / 混搭 B）與 4 軸自由混搭
 * - 統一圓心與圓環數據口徑，明確區分「運行中待機空倉」與「已停用」
 * - 保留點擊鎖定、右側列表 hover 聯動與跨卡片策略聚焦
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
  const lang = useV2ThemeStore((s) => s.config.language);
  const isZh = lang !== "en";

  const [dim, setDim] = useState<Dimension>("coin");
  const [styleCfg, setStyleCfg] = useState<AllocationStyleConfig>(() => loadAllocationStyle());
  const [hudUnit, setHudUnit] = useState<HudUnit>(() =>
    loadAllocationStyle().ringStyle === "dual" ? "leverage" : "money"
  );
  /** 僅由右側長條清單 hover 觸發（滑過左邊圓環絕不改動，杜絕進圓心閃爍） */
  const [barHoveredId, setBarHoveredId] = useState<string | null>(null);
  /** 僅由點擊圓環弧段或列表列鎖定（再點一次解除） */
  const [pinnedSliceId, setPinnedSliceId] = useState<string | null>(null);

  const cardRef = useRef<HTMLDivElement>(null);
  const stableSize = useStableSize(cardRef, { width: 490, height: 360 }, 2);
  const cardSize = { w: stableSize.width, h: stableSize.height };
  const [heightTier, setHeightTier] = useState<"micro" | "compact" | "full">("full");
  const [sideBySide, setSideBySide] = useState(true);

  const applyStyle = useCallback((next: AllocationStyleConfig) => {
    setStyleCfg(next);
    saveAllocationStyle(next);
  }, []);

  const handleApplyPreset = useCallback(
    (id: AllocationPresetId) => {
      const next = getAllocationPresetConfig(id);
      applyStyle(next);
      setHudUnit(next.ringStyle === "dual" ? "leverage" : "money");
    },
    [applyStyle]
  );

  const handleUpdateStyle = useCallback(
    (patch: Partial<AllocationStyleConfig>) => {
      setStyleCfg((prev) => {
        const next = { ...prev, ...patch };
        saveAllocationStyle(next);
        if (patch.ringStyle === "dual") setHudUnit("leverage");
        else if (patch.ringStyle && prev.ringStyle === "dual") setHudUnit("money");
        return next;
      });
    },
    []
  );

  const handleResetStyle = useCallback(() => {
    applyStyle({ ...DEFAULT_ALLOCATION_STYLE });
    setHudUnit("money");
  }, [applyStyle]);

  useEffect(() => {
    const w = stableSize.width;
    const h = stableSize.height;
    if (w <= 0 || h <= 0) return;
    // 遲滯區間（Hysteresis ±14px）：防止卡片在臨界尺寸或自動撐高容器內反覆跨檻造成 60fps 閃爍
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

  // 全帳戶風險摘要（供頂部 KPI 帶、底部足列、內金環與三維度共享同一份真相）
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
      // 實倉名目嚴格對齊持倉列表加總（永續多空／策略持倉，不混入非策略帳戶閒置現貨）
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

  // 三維度圓餅切片、雙環內環進度與中心三單位讀值計算
  const {
    slices,
    hudLabel,
    hudValue,
    hudSubRuns,
    hudColor,
    innerRingRatio,
    innerRingColor,
    canToggleUnit,
  } = useMemo<{
    slices: SliceItem[];
    hudLabel: string;
    hudValue: string;
    hudSubRuns: TextRun[];
    hudColor: string;
    innerRingRatio: number;
    innerRingColor: string;
    canToggleUnit: boolean;
  }>(() => {
    const lev = riskSummary.effectiveLeverage;
    const levText = lev !== null ? `${lev.toFixed(2)}x` : "—";
    const equity = fig?.equity ?? null;
    const capPct = fig?.singleCoinCapPct ?? null;
    const coinCap = equity !== null && capPct !== null ? (equity * capPct) / 100 : null;
    const capLev = riskSummary.contractLeverage ?? 3;
    const levRatio = lev !== null && capLev > 0 ? Math.max(0, Math.min(1, lev / capLev)) : 0;

    if (pf && pfData) {
      const marks = pfData.account?.marks;

      if (dim === "bot") {
        const rawList = pfData.instances.map((inst, idx) => {
          const notional = strategyNotional(inst, marks) ?? 0;
          const legs = strategyLegs(inst, marks);
          const alloc = toPlotNumber(inst.alloc_pct);
          const bot = botByStrategy.get(inst.strategy_id);
          return {
            inst,
            idx,
            notional,
            legCount: legs.length,
            alloc: Number.isFinite(alloc) ? alloc : 0,
            bot,
          };
        });
        const anyNotional = rawList.some((x) => x.notional > 0);
        const stateRank: Record<RowState, number> = { active: 0, idle: 1, stopped: 2 };

        const rows: SliceItem[] = rawList
          .map(({ inst, idx, notional, legCount, alloc, bot }) => {
            const isStopped = inst.state === "stopped";
            const isPaused = inst.state === "paused";
            const hasPos = notional > 0;
            const rowState: RowState = hasPos ? "active" : isStopped ? "stopped" : "idle";
            const fullName = bot?.name ?? STRATEGY_SHORT_NAME[inst.strategy_id] ?? inst.label;

            let tag: SliceItem["tag"];
            if (hasPos && isStopped) {
              tag = { text: "停用殘倉", tone: "warn" };
            } else if (isPaused) {
              tag = { text: "已暫停", tone: "idle" };
            } else if (rowState === "idle") {
              tag = { text: "待機空倉", tone: "idle" };
            } else if (rowState === "stopped") {
              tag = { text: "已停用", tone: "stopped" };
            }

            const subRuns: TextRun[] = isStopped && !hasPos
              ? []
              : [
                  { text: `${alloc.toFixed(0)}%`, num: true },
                  { text: " · " },
                  { text: `${inst.multiplier}x`, num: true },
                  ...(legCount > 0
                    ? [{ text: " · " }, { text: String(legCount), num: true }, { text: " 倉" }]
                    : []),
                ];

            const valForChart = anyNotional ? notional : isStopped ? 0 : alloc;

            return {
              id: inst.strategy_id,
              strategyId: inst.strategy_id,
              label: fullName,
              shortLabel: shortTitleOf(fullName),
              subRuns,
              value: valForChart,
              displayValue: anyNotional
                ? fmtUsdt(notional, { digits: 0 }) ?? "$0"
                : isStopped
                ? "$0"
                : `${alloc.toFixed(0)}%`,
              exactValue: anyNotional
                ? fmtUsdt(notional) ?? "$0.00"
                : isStopped
                ? "$0.00"
                : `${alloc.toFixed(0)}%`,
              color:
                bot?.color ??
                STRATEGY_COLOR[inst.strategy_id] ??
                SWISS_PALETTE[idx % SWISS_PALETTE.length],
              rowState,
              tag,
            };
          })
          .sort((a, b) => {
            if (b.value !== a.value) return b.value - a.value;
            return stateRank[a.rowState] - stateRank[b.rowState];
          });

        const sumNotional = rawList.reduce((a, b) => a + b.notional, 0);
        const vGross = sumNotional > 0 ? sumNotional : riskSummary.grossNotional;
        const allocPct = riskSummary.allocUsedPct;
        const allocText = allocPct !== null ? `${Math.round(allocPct)}%` : `${rows.length} Bot`;
        const grossText = fmtUsdt(vGross, { digits: 0 }) ?? "$0";

        let label = "實倉名目";
        let val = grossText;
        let subRuns: TextRun[] = [{ text: levText, num: true }, { text: " 槓桿" }];
        let color = "var(--v2-fg)";

        if (!anyNotional) {
          if (hudUnit === "leverage") {
            label = "有效槓桿";
            val = levText;
            subRuns = [{ text: "目前空倉" }];
          } else {
            label = "資金已配比";
            val = allocText;
            subRuns = [{ text: "目前空倉" }];
            color = "var(--v2-accent)";
          }
        } else if (hudUnit === "leverage") {
          label = "有效槓桿";
          val = levText;
          subRuns = [{ text: grossText, num: true }];
        } else if (hudUnit === "pct") {
          label = "資金已配比";
          val = allocText;
          subRuns = [
            { text: "持倉 " },
            { text: `${riskSummary.activeBotCount}/${riskSummary.totalBotCount}`, num: true },
          ];
          color = "var(--v2-accent)";
        } else {
          label = "實倉名目";
          val = grossText;
          subRuns = [{ text: levText, num: true }, { text: " 槓桿" }];
        }

        const innerRatio =
          allocPct !== null ? Math.max(0, Math.min(1, allocPct / 100)) : levRatio;

        return {
          slices: rows,
          hudLabel: label,
          hudValue: val,
          hudSubRuns: subRuns,
          hudColor: color,
          innerRingRatio: innerRatio,
          innerRingColor: "var(--v2-accent)",
          canToggleUnit: true,
        };
      }

      if (dim === "coin") {
        const held = heldRows(pfData);
        const rows: SliceItem[] = held
          .map((r) => {
            const v = Math.abs(toPlotNumber(r.position?.notional_usdt ?? "0"));
            const c = coinOf(r.inst_id);
            const isLong = toPlotNumber(r.qty) >= 0;
            const eqPct = equity && equity > 0 ? (v / equity) * 100 : null;
            const shareOfCap = coinCap && coinCap > 0 ? (v / coinCap) * 100 : 0;
            const nearLimit = shareOfCap >= 80;
            const overLimit = shareOfCap >= 100;
            const subRuns: TextRun[] = [
              { text: isLong ? "多頭" : "空頭" },
              ...(eqPct !== null
                ? [{ text: " · 佔權益 " }, { text: `${eqPct.toFixed(1)}%`, num: true }]
                : [{ text: "永續" }]),
            ];
            return {
              id: r.inst_id,
              label: c,
              shortLabel: c,
              subRuns,
              value: v,
              displayValue: fmtUsdt(v, { digits: 0 }) ?? "—",
              exactValue: fmtUsdt(v) ?? "—",
              color: SWISS_PALETTE[0],
              rowState: "active" as RowState,
              nearLimit,
              tag: overLimit
                ? { text: "逾上限", tone: "warn" as const }
                : nearLimit
                ? { text: "近上限", tone: "warn" as const }
                : undefined,
            };
          })
          .filter((x) => x.value > 0)
          .sort((a, b) => b.value - a.value)
          .map((row, rank) => ({
            ...row,
            color: SWISS_PALETTE[rank % SWISS_PALETTE.length],
          }));

        const totalCoinV = rows.reduce((a, b) => a + b.value, 0);
        const topCoin = rows[0];
        const maxCapShare = coinCap && topCoin ? (topCoin.value / coinCap) * 100 : null;
        const topEqPct = equity && equity > 0 && topCoin ? (topCoin.value / equity) * 100 : null;
        const totalText = fmtUsdt(totalCoinV, { digits: 0 }) ?? "$0";

        let label = "持倉總名目";
        let val = totalText;
        let subRuns: TextRun[] = [{ text: String(rows.length), num: true }, { text: " 幣持倉" }];
        let color = "var(--v2-fg)";

        if (hudUnit === "pct") {
          label = topCoin ? `${topCoin.label} 佔權益` : "最大單幣";
          val = topEqPct !== null ? `${topEqPct.toFixed(1)}%` : `${rows.length} 幣`;
          subRuns = capPct !== null ? [{ text: "上限 " }, { text: `${capPct.toFixed(0)}%`, num: true }] : [];
          color = maxCapShare !== null && maxCapShare >= 80 ? "var(--v2-warn)" : "var(--v2-fg)";
        } else if (hudUnit === "leverage") {
          label = "有效槓桿";
          val = levText;
          subRuns = [{ text: totalText, num: true }];
        } else {
          label = "持倉總名目";
          val = totalText;
          subRuns = [{ text: String(rows.length), num: true }, { text: " 幣持倉" }];
        }

        const capRatio = maxCapShare !== null ? Math.max(0, Math.min(1, maxCapShare / 100)) : levRatio;

        return {
          slices: rows,
          hudLabel: label,
          hudValue: val,
          hudSubRuns: subRuns,
          hudColor: color,
          innerRingRatio: capRatio,
          innerRingColor:
            maxCapShare !== null && maxCapShare >= 80 ? "var(--v2-warn)" : "var(--v2-accent)",
          canToggleUnit: true,
        };
      }

      if (dim === "direction") {
        let longV = 0;
        let shortV = 0;
        const longCoins: string[] = [];
        const shortCoins: string[] = [];
        for (const r of heldRows(pfData)) {
          const n = Math.abs(toPlotNumber(r.position?.notional_usdt ?? "0"));
          if (n <= 0) continue;
          const c = coinOf(r.inst_id);
          if (toPlotNumber(r.qty) >= 0) {
            longV += n;
            longCoins.push(c);
          } else {
            shortV += n;
            shortCoins.push(c);
          }
        }
        const rows: SliceItem[] = [
          {
            id: "short",
            label: "空頭敞口",
            shortLabel: "空頭",
            subRuns: [{ text: shortCoins.length ? shortCoins.join(" · ") : "Short" }],
            value: shortV,
            displayValue: fmtUsdt(shortV, { digits: 0 }) ?? "$0",
            exactValue: fmtUsdt(shortV) ?? "$0.00",
            color: "var(--v2-down)",
            rowState: "active" as RowState,
            isLoss: true,
          },
          {
            id: "long",
            label: "多頭敞口",
            shortLabel: "多頭",
            subRuns: [{ text: longCoins.length ? longCoins.join(" · ") : "Long" }],
            value: longV,
            displayValue: fmtUsdt(longV, { digits: 0 }) ?? "$0",
            exactValue: fmtUsdt(longV) ?? "$0.00",
            color: "var(--v2-up)",
            rowState: "active" as RowState,
          },
        ]
          .filter((x) => x.value > 0)
          .sort((a, b) => b.value - a.value);

        const tot = longV + shortV;
        const longDom = longV >= shortV;
        let label = "無永續部位";
        let val = "空倉";
        let subRuns: TextRun[] = [];
        let color = "var(--v2-muted)";

        if (tot > 0) {
          const domPct = Math.round((Math.max(longV, shortV) / tot) * 100);
          const netText = fmtUsdt(longV - shortV, { sign: true, digits: 0 }) ?? "$0";
          const totText = fmtUsdt(tot, { digits: 0 }) ?? "$0";
          color = longDom ? "var(--v2-up)" : "var(--v2-down)";

          if (hudUnit === "pct") {
            label = "方向主導";
            val = `${domPct}% ${longDom ? "多" : "空"}`;
            subRuns = [{ text: "總名目 " }, { text: totText, num: true }];
          } else if (hudUnit === "leverage") {
            label = "有效槓桿";
            val = levText;
            subRuns = [{ text: longDom ? "偏多 " : "偏空 " }, { text: `${domPct}%`, num: true }];
            color = "var(--v2-fg)";
          } else {
            label = "淨多空曝險";
            val = netText;
            subRuns = [{ text: longDom ? "偏多 " : "偏空 " }, { text: `${domPct}%`, num: true }];
          }
        }

        return {
          slices: rows,
          hudLabel: label,
          hudValue: val,
          hudSubRuns: subRuns,
          hudColor: color,
          innerRingRatio: levRatio,
          innerRingColor: "var(--v2-accent)",
          canToggleUnit: true,
        };
      }
    }

    // 本機虛擬模擬 fallback
    const localRows: SliceItem[] = positions
      .map((p) => {
        const qty = Math.abs(toPlotNumber(p.position));
        const px = toPlotNumber(p.mark ?? p.average_entry ?? "0");
        const notional = p.notional ? Math.abs(toPlotNumber(p.notional)) : qty * px;
        const label = p.symbol ?? p.inst_id ?? p.bot_id;
        return {
          id: p.bot_id,
          label,
          shortLabel: shortTitleOf(label),
          subRuns: [{ text: toPlotNumber(p.position) >= 0 ? "多頭模擬" : "空頭模擬" }],
          value: Number.isFinite(notional) ? notional : 0,
          displayValue: fmtUsdt(notional, { digits: 0 }) ?? "$0",
          exactValue: fmtUsdt(notional) ?? "$0.00",
          color: SWISS_PALETTE[0],
          rowState: (notional > 0 ? "active" : "idle") as RowState,
        };
      })
      .filter((x) => x.value > 0)
      .sort((a, b) => b.value - a.value)
      .map((row, rank) => ({
        ...row,
        color: SWISS_PALETTE[rank % SWISS_PALETTE.length],
      }));

    const localTotal = localRows.reduce((a, b) => a + b.value, 0);
    const localTotalText = fmtUsdt(localTotal, { digits: 0 }) ?? "$0";
    const localEq = summary?.equity ? toPlotNumber(summary.equity) : 0;
    const localPct = localEq > 0 ? `${Math.round((localTotal / localEq) * 100)}%` : "0%";

    let label = "模擬持倉";
    let val = localTotalText;
    let subRuns: TextRun[] = [{ text: levText, num: true }, { text: " 槓桿" }];
    if (hudUnit === "pct") {
      label = "模擬持倉占比";
      val = localPct;
      subRuns = [{ text: localTotalText, num: true }];
    } else if (hudUnit === "leverage") {
      label = "模擬有效槓桿";
      val = levText;
      subRuns = [{ text: localTotalText, num: true }];
    }
    return {
      slices: localRows,
      hudLabel: label,
      hudValue: val,
      hudSubRuns: subRuns,
      hudColor: "var(--v2-fg)",
      innerRingRatio: localEq > 0 ? Math.max(0, Math.min(1, localTotal / localEq)) : 0,
      innerRingColor: "var(--v2-accent)",
      canToggleUnit: true,
    };
  }, [pf, pfData, fig, dim, hudUnit, positions, summary, botByStrategy, riskSummary]);

  const totalSliceVal = useMemo(() => slices.reduce((a, s) => a + s.value, 0), [slices]);

  // 圓環外觀幾何：依三種圓環風格精調半徑、環寬與內安全直徑
  const ringGeom = useMemo(() => {
    if (styleCfg.ringStyle === "chrono") {
      return { r: 69, sw: 8.5, activeSw: 11.5, innerRatio: 112 / 180, gapPx: 3 };
    }
    if (styleCfg.ringStyle === "dual") {
      return { r: 72, sw: 9.5, activeSw: 12.5, innerRatio: 102 / 180, gapPx: 3 };
    }
    return { r: 72, sw: 10, activeSw: 13, innerRatio: 122 / 180, gapPx: 3.5 };
  }, [styleCfg.ringStyle]);

  const R = ringGeom.r;
  const C = 2 * Math.PI * R;
  const INNER_R = 56;
  const INNER_C = 2 * Math.PI * INNER_R;

  const showTopBand = styleCfg.summaryBand === "top" && !isMicroH;
  const showFooterBand = styleCfg.summaryBand === "footer" && !isMicroH;
  const bandOverhead = showTopBand || showFooterBand ? 40 : 0;

  // 圓餅二維自適應幾何：收斂上限至精緻私行錶盤比例（不再膨脹成巨型粗泳圈）
  const estBodyH = Math.max(76, cardSize.h - (isMicroH ? 50 : isCompactH ? 62 : 76) - bandOverhead);
  const estBodyW = Math.max(120, cardSize.w - (isMicroH ? 28 : isCompactH ? 32 : 40));
  const maxDonutSide = showTopBand || showFooterBand ? 160 : cardSize.w < 540 ? 164 : 182;
  const donutPx = sideBySide
    ? Math.max(82, Math.min(maxDonutSide, Math.floor(Math.min(estBodyH, estBodyW * 0.33))))
    : Math.max(92, Math.min(168, Math.floor(Math.min(estBodyH * 0.52, estBodyW * 0.48))));
  const innerCirclePx = ringGeom.innerRatio * donutPx;
  const hudCirclePx = Math.max(44, Math.round(innerCirclePx * 0.96));
  const isTinyDonut = donutPx < 114;
  const isMidDonut = donutPx < 150;
  const showInlineMicroBar = styleCfg.listStyle === "micro" && !isMicroH && cardSize.w >= 580;
  const showSubMicroBar = styleCfg.listStyle === "micro" && !isMicroH && !showInlineMicroBar;

  const hudValueFontPx = calcDonutHudFontSize(
    hudValue,
    innerCirclePx,
    isTinyDonut ? 15 : isMidDonut ? 19 : sideBySide ? 23 : 20,
    10
  );

  const arcData = useMemo(() => {
    const positiveCount = slices.filter((s) => s.value > 0).length;
    let acc = 0;
    return slices.map((s) => {
      const share = totalSliceVal > 0 && s.value > 0 ? s.value / totalSliceVal : 0;
      const gap = positiveCount > 1 && share > 0 ? ringGeom.gapPx : 0;
      const len = Math.max(0, share * C - gap);
      const offset = -acc * C;
      acc += share;
      return { ...s, share, len, offset };
    });
  }, [slices, totalSliceVal, C, ringGeom.gapPx]);

  // 動靜分層：tray 模式將無持倉策略收進底部虛線待機托盤（有倉項目為空時保留原列不收空）
  const { primaryRows, trayRows } = useMemo(() => {
    const limited = arcData.slice(0, 6);
    if (styleCfg.idleMode !== "tray" || dim !== "bot") {
      return { primaryRows: limited, trayRows: [] as typeof limited };
    }
    const held = limited.filter((a) => a.value > 0);
    const idle = limited.filter((a) => a.value <= 0);
    if (held.length === 0 || idle.length === 0) {
      return { primaryRows: limited, trayRows: [] as typeof limited };
    }
    return { primaryRows: held, trayRows: idle };
  }, [arcData, styleCfg.idleMode, dim]);

  // 優先序：右側列即時 hover > 點擊鎖定切片 > 跨卡片策略聚焦 > 預設總覽
  const activeSlice =
    arcData.find((a) => a.id === barHoveredId) ??
    arcData.find((a) => a.id === pinnedSliceId) ??
    arcData.find((a) => a.strategyId && a.strategyId === focusedStrategyId) ??
    null;

  const handleSliceClick = (arc: (typeof arcData)[number]) => {
    setPinnedSliceId((prev) => (prev === arc.id ? null : arc.id));
    if (arc.strategyId) {
      setFocusedStrategyId(focusedStrategyId === arc.strategyId ? null : arc.strategyId);
    }
  };

  // 摘要帶共用文字（Bot 頁籤下優先對齊策略份額加總，確保頂部 KPI、圓心與各列加總零尾差）
  const alignedGross =
    dim === "bot" && riskSummary.activeBotCount > 0 && totalSliceVal > 0
      ? totalSliceVal
      : riskSummary.grossNotional;
  const summaryGrossText = fmtUsdt(alignedGross, { digits: 0 }) ?? "$0";
  const summaryLevText =
    riskSummary.effectiveLeverage !== null ? `${riskSummary.effectiveLeverage.toFixed(2)}x` : "—";
  const summaryCapLevText =
    riskSummary.contractLeverage !== null ? `${riskSummary.contractLeverage.toFixed(1)}x` : null;
  const summaryAllocText =
    riskSummary.allocUsedPct !== null ? `${Math.round(riskSummary.allocUsedPct)}%` : "—";
  const summaryNetText = riskSummary.hasPositions
    ? fmtUsdt(riskSummary.netExposure, { sign: true, digits: 0 }) ?? "$0"
    : "$0";
  const summaryNetColor = !riskSummary.hasPositions
    ? "var(--v2-muted)"
    : riskSummary.netExposure >= 0
    ? "var(--v2-up)"
    : "var(--v2-down)";

  const renderStateDot = (arc: (typeof arcData)[number]) => {
    if (arc.rowState === "idle") {
      return (
        <span
          className="size-2 rounded-full shrink-0"
          style={{
            background: "transparent",
            border: `1.5px solid ${arc.color}`,
          }}
        />
      );
    }
    if (arc.rowState === "stopped") {
      return (
        <span
          className="size-1.5 rounded-full shrink-0"
          style={{ background: "rgba(255, 255, 255, 0.24)" }}
        />
      );
    }
    return (
      <span
        className="size-2 rounded-full shrink-0"
        style={{ background: arc.color }}
      />
    );
  };

  const renderStateTag = (tag: SliceItem["tag"]) => {
    if (!tag) return null;
    const toneStyle =
      tag.tone === "warn"
        ? { background: "rgba(235, 176, 82, 0.14)", color: "var(--v2-warn)" }
        : tag.tone === "idle"
        ? { background: "rgba(110, 168, 229, 0.12)", color: "var(--v2-info)" }
        : { background: "rgba(255, 255, 255, 0.055)", color: "var(--v2-muted)" };
    return (
      <span
        className="rounded px-1.5 py-0.5 text-t1 font-medium leading-none shrink-0"
        style={toneStyle}
      >
        {tag.text}
      </span>
    );
  };

  return (
    <div
      ref={cardRef}
      data-allocation-ring={styleCfg.ringStyle}
      data-allocation-list={styleCfg.listStyle}
      data-allocation-idle={styleCfg.idleMode}
      data-allocation-band={styleCfg.summaryBand}
      className="flex h-full min-h-0 flex-col"
    >
      {/* 標頭：標題＋維度切換＋甜甜圈樣式與混搭浮層 */}
      <div
        data-card-subbar="true"
        className={`flex shrink-0 items-center justify-between gap-2 cursor-grab active:cursor-grabbing select-none ${
          isCompactH ? "px-4 pt-2 pb-1" : "px-5 pt-3.5 pb-1.5"
        }`}
      >
        <h3 data-card-title-text="true" className="text-sm font-semibold text-foreground tracking-tight truncate">
          {isZh ? "曝險與配置" : "Exposure & Allocation"}
        </h3>
        <div className="flex items-center gap-1.5 shrink-0" data-no-drag>
          <div className="v2-seg shrink-0" role="tablist">
            {(
              [
                { id: "coin", label: "幣種" },
                { id: "bot", label: "Bot" },
                { id: "direction", label: "多空" },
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
                  className="v2-seg-btn"
                >
                  {t.label}
                </button>
              );
            })}
          </div>

          <AllocationStylePopover
            styleCfg={styleCfg}
            onApplyPreset={handleApplyPreset}
            onUpdateStyle={handleUpdateStyle}
            onReset={handleResetStyle}
            isZh={isZh}
          />
        </div>
      </div>

      {/* 可選頂部精簡 KPI 帶（summaryBand === "top"） */}
      {showTopBand && (
        <div
          data-testid="v2-allocation-top-band"
          data-no-drag
          className={`flex shrink-0 flex-wrap items-center justify-between gap-x-3 gap-y-1 ${
            isCompactH ? "mx-4 pb-2 pt-0.5" : "mx-5 pb-2.5 pt-1"
          }`}
          style={{ borderBottom: "1px solid rgba(255, 255, 255, 0.055)" }}
        >
          <div className="flex items-baseline gap-1.5">
            <span className="text-t1 text-muted-foreground">實倉名目</span>
            <span className="v2-num text-t3 font-bold text-foreground">{summaryGrossText}</span>
          </div>
          <span className="hidden sm:inline-block h-3 w-px bg-white/[0.08]" aria-hidden="true" />
          <div className="flex items-baseline gap-1.5">
            <span className="text-t1 text-muted-foreground">有效槓桿</span>
            <span className="v2-num text-t3 font-bold text-foreground">{summaryLevText}</span>
          </div>
          <span className="hidden sm:inline-block h-3 w-px bg-white/[0.08]" aria-hidden="true" />
          <div className="flex items-baseline gap-1.5">
            <span className="text-t1 text-muted-foreground">資金配比</span>
            <span className="v2-num text-t3 font-bold" style={{ color: "var(--v2-accent)" }}>
              {summaryAllocText}
            </span>
          </div>
          <span className="hidden sm:inline-block h-3 w-px bg-white/[0.08]" aria-hidden="true" />
          <div className="flex items-baseline gap-1.5">
            <span className="text-t1 text-muted-foreground">淨敞口</span>
            <span className="v2-num text-t3 font-bold" style={{ color: summaryNetColor }}>
              {summaryNetText}
            </span>
          </div>
        </div>
      )}

      {/* 主內容區：使用 my-auto 取代 justify-center，避免矮卡 overflow-y-auto 削頭 */}
      <div
        data-scale-tier={heightTier}
        className={`v2-scroll flex flex-1 min-h-0 flex-col overflow-y-auto ${
          isMicroH ? "px-3.5 py-1" : isCompactH ? "px-4 py-1.5" : "px-5 pt-2 pb-3"
        }`}
      >
        <div
          className={`my-auto flex w-full items-center ${
            sideBySide
              ? isMicroH
                ? "flex-row gap-3"
                : isCompactH || cardSize.w < 540
                ? "flex-row gap-4 min-h-[188px]"
                : "flex-row gap-6 min-h-[188px]"
              : "flex-col gap-3.5"
          }`}
          data-no-drag
        >
          {/* 左側：瑞士私行甜甜圈（精密錶盤 / 雙環同心 / 極簡純環） */}
          <div
            data-testid="v2-allocation-donut"
            className="relative shrink-0"
            style={{ width: donutPx, height: donutPx }}
          >
            <svg viewBox="0 0 180 180" className="size-full">
              {/* 精密錶盤 60 格微刻度（2 圓環零重排） */}
              {styleCfg.ringStyle === "chrono" && !isTinyDonut && (
                <g transform="rotate(-90 90 90)" aria-hidden="true">
                  <circle
                    cx="90"
                    cy="90"
                    r={CHRONO_TICK_R}
                    fill="none"
                    stroke="rgba(255,255,255,0.065)"
                    strokeWidth={4}
                    strokeDasharray={CHRONO_MINOR_DASH}
                  />
                  <circle
                    cx="90"
                    cy="90"
                    r={CHRONO_TICK_R - 0.6}
                    fill="none"
                    stroke="rgba(255,255,255,0.16)"
                    strokeWidth={5.2}
                    strokeDasharray={CHRONO_MAJOR_DASH}
                  />
                </g>
              )}

              <g transform="rotate(-90 90 90)">
                {/* 主環柔霧底軌 */}
                <circle
                  cx="90"
                  cy="90"
                  r={R}
                  fill="none"
                  stroke="rgba(255,255,255,0.065)"
                  strokeWidth={ringGeom.sw}
                />

                {/* 精密錶盤極細內軌 */}
                {styleCfg.ringStyle === "chrono" && (
                  <circle
                    cx="90"
                    cy="90"
                    r={60}
                    fill="none"
                    stroke="rgba(255,255,255,0.045)"
                    strokeWidth={1}
                  />
                )}

                {/* 主配置切片弧段 */}
                {arcData.map((arc) => {
                  if (arc.len <= 0) return null;
                  const isActive = activeSlice?.id === arc.id;
                  const dimmed = Boolean(activeSlice && activeSlice.id !== arc.id);
                  return (
                    <circle
                      key={arc.id}
                      cx="90"
                      cy="90"
                      r={R}
                      fill="none"
                      stroke={arc.color}
                      strokeWidth={isActive ? ringGeom.activeSw : ringGeom.sw}
                      strokeDasharray={`${arc.len} ${C}`}
                      strokeDashoffset={arc.offset}
                      strokeLinecap="butt"
                      className="transition-all duration-150 cursor-pointer"
                      opacity={dimmed ? 0.24 : 0.96}
                      onClick={(e) => {
                        e.stopPropagation();
                        handleSliceClick(arc);
                      }}
                    />
                  );
                })}

                {/* 雙環同心內金環（資金配比 / 單幣上限 / 槓桿水位） */}
                {styleCfg.ringStyle === "dual" && (
                  <>
                    <circle
                      cx="90"
                      cy="90"
                      r={INNER_R}
                      fill="none"
                      stroke="rgba(212, 178, 114, 0.12)"
                      strokeWidth={3}
                    />
                    {innerRingRatio > 0 && (
                      <circle
                        cx="90"
                        cy="90"
                        r={INNER_R}
                        fill="none"
                        stroke={innerRingColor}
                        strokeWidth={3}
                        strokeDasharray={`${(innerRingRatio * INNER_C).toFixed(2)} ${INNER_C.toFixed(2)}`}
                        strokeLinecap="round"
                        opacity={activeSlice ? 0.28 : 0.85}
                        className="transition-all duration-200"
                      />
                    )}
                  </>
                )}
              </g>
            </svg>

            {/* 中心圓 HUD：統一口徑、點圓心無痛切換（以極簡三點替代舊版膠囊補丁） */}
            <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center text-center">
              {activeSlice ? (
                <V2Tooltip label="點擊解除鎖定，返回總覽" side="top">
                  <button
                    type="button"
                    onClick={() => {
                      setPinnedSliceId(null);
                      if (activeSlice.strategyId && focusedStrategyId === activeSlice.strategyId) {
                        setFocusedStrategyId(null);
                      }
                    }}
                    style={{ width: hudCirclePx, height: hudCirclePx }}
                    className={`pointer-events-auto flex flex-col items-center justify-center rounded-full px-1.5 transition-colors hover:bg-white/[0.04] cursor-pointer focus:outline-none focus-visible:ring-1 focus-visible:ring-[var(--v2-accent)] ${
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
                          `${Math.round(activeSlice.share * 100)}%`,
                          innerCirclePx,
                          isTinyDonut ? 15 : isMidDonut ? 19 : sideBySide ? 23 : 20,
                          10
                        ),
                      }}
                    >
                      {Math.round(activeSlice.share * 100)}%
                    </span>
                    <span
                      className="v2-num text-t1 leading-none text-muted-foreground whitespace-nowrap truncate"
                      style={{ maxWidth: Math.round(innerCirclePx * 0.84) }}
                    >
                      {isTinyDonut ? activeSlice.shortLabel : activeSlice.displayValue}
                    </span>
                  </button>
                </V2Tooltip>
              ) : (
                <V2Tooltip label="點擊切換中心指標（名目 / 槓桿 / 配比）" disabled={!canToggleUnit} side="top">
                  <button
                    type="button"
                    data-testid="v2-allocation-hud-toggle"
                    disabled={!canToggleUnit}
                    onClick={() => canToggleUnit && setHudUnit((u) => nextHudUnit(u))}
                    style={{ width: hudCirclePx, height: hudCirclePx }}
                    className={`pointer-events-auto flex flex-col items-center justify-center rounded-full px-1.5 py-1 transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-[var(--v2-accent)] ${
                      isTinyDonut ? "gap-0.5" : "gap-1"
                    } ${canToggleUnit ? "cursor-pointer hover:bg-white/[0.04]" : "cursor-default"}`}
                  >
                    {!isTinyDonut && (
                      <span
                        className="text-t1 leading-none text-muted-foreground truncate"
                        style={{ maxWidth: Math.round(innerCirclePx * 0.84) }}
                      >
                        {hudLabel}
                      </span>
                    )}
                    <span
                      className="v2-num font-bold leading-none whitespace-nowrap"
                      style={{ color: hudColor, fontSize: hudValueFontPx, letterSpacing: "-0.025em" }}
                    >
                      {hudValue}
                    </span>
                    {!isTinyDonut && hudSubRuns.length > 0 && (
                      <span
                        className="text-t1 leading-none text-muted-foreground/90 whitespace-nowrap truncate"
                        style={{ maxWidth: Math.round(innerCirclePx * 0.86) }}
                      >
                        {renderRuns(hudSubRuns)}
                      </span>
                    )}
                    {canToggleUnit && !isTinyDonut && styleCfg.summaryBand === "none" && (
                      <span
                        className="mt-0.5 inline-flex items-center gap-1"
                        aria-hidden="true"
                      >
                        {HUD_CYCLE_ORDER.map((u) => {
                          const on = hudUnit === u;
                          return (
                            <span
                              key={u}
                              className="h-1 rounded-full transition-all duration-150"
                              style={{
                                width: on ? 10 : 4,
                                background: on ? "var(--v2-accent)" : "rgba(255,255,255,0.18)",
                              }}
                            />
                          );
                        })}
                      </span>
                    )}
                  </button>
                </V2Tooltip>
              )}
            </div>
          </div>

          {/* 右側／下方：精密對齊列表（clean / micro / hairline）＋ 可選動靜分層待機托盤 */}
          <div className="flex-1 min-w-0 w-full flex flex-col">
            {arcData.length === 0 ? (
              <p className="text-t2 text-muted-foreground text-center py-4">目前無持倉曝險</p>
            ) : (
              <>
                <div
                  className={
                    isMicroH && sideBySide && cardSize.w >= 468
                      ? "grid grid-cols-2 gap-x-2.5 gap-y-0.5"
                      : styleCfg.listStyle === "hairline"
                      ? "space-y-1.5"
                      : styleCfg.listStyle === "micro"
                      ? "space-y-0.5"
                      : "flex flex-col"
                  }
                >
                  {primaryRows.map((arc, idx) => {
                    const isActive = activeSlice?.id === arc.id;
                    const isDimmed = Boolean(activeSlice && !isActive);
                    const isStopped = arc.rowState === "stopped";
                    const barPct = Math.max(0, Math.min(100, arc.share * 100));
                    const showDivider =
                      styleCfg.listStyle === "clean" &&
                      idx < primaryRows.length - 1 &&
                      !(isMicroH && sideBySide && cardSize.w >= 468);

                    const tagInFirstLine = Boolean(arc.tag && dim !== "bot" && arc.label.length <= 6);
                    const tagInSubLine = Boolean(arc.tag && !tagInFirstLine);

                    return (
                      <V2Tooltip
                        key={arc.id}
                        label={`${arc.label} · ${arc.exactValue ?? arc.displayValue} (${Math.round(barPct)}%)`}
                        side="left"
                      >
                        <button
                          type="button"
                          onMouseEnter={() => setBarHoveredId(arc.id)}
                          onMouseLeave={() => setBarHoveredId(null)}
                          onClick={() => handleSliceClick(arc)}
                          className={`group flex w-full flex-col rounded-lg text-left transition-all duration-150 cursor-pointer ${
                            styleCfg.listStyle === "hairline"
                              ? isMicroH
                                ? "gap-1 px-2 py-1"
                                : "gap-1.5 px-2.5 py-1.5"
                              : isMicroH
                              ? "px-1.5 py-1"
                              : isCompactH
                              ? "px-2 py-1.5"
                              : "px-2.5 py-2"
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
                              {renderStateDot(arc)}
                              <div className="min-w-0 flex-1">
                                <div className="flex items-center gap-1.5 min-w-0">
                                  <span
                                    className={`${
                                      isMicroH ? "text-t1" : "text-t2"
                                    } font-semibold text-foreground truncate`}
                                  >
                                    {arc.label}
                                  </span>
                                  {tagInFirstLine && renderStateTag(arc.tag)}
                                </div>
                                {!isMicroH && (arc.subRuns.length > 0 || tagInSubLine || (showSubMicroBar && arc.value > 0)) && (
                                  <div className="mt-0.5 flex items-center gap-1.5 min-w-0">
                                    {tagInSubLine && renderStateTag(arc.tag)}
                                    {arc.subRuns.length > 0 && (
                                      <span className="text-t1 leading-tight text-muted-foreground/85 truncate">
                                        {renderRuns(arc.subRuns)}
                                      </span>
                                    )}
                                    {showSubMicroBar && arc.value > 0 && (
                                      <span
                                        className="ml-auto w-9 shrink-0 overflow-hidden rounded-full"
                                        style={{ height: 3, background: "rgba(255, 255, 255, 0.07)" }}
                                        aria-hidden="true"
                                      >
                                        <span
                                          className="block h-full rounded-full transition-all duration-200"
                                          style={{
                                            width: `${barPct}%`,
                                            background: arc.color,
                                          }}
                                        />
                                      </span>
                                    )}
                                  </div>
                                )}
                              </div>
                            </div>

                            {/* 寬卡同行迷你微條（listStyle === "micro" 且寬度充裕） */}
                            {showInlineMicroBar && (
                              <div
                                className="w-11 shrink-0 overflow-hidden rounded-full"
                                style={{ height: 3, background: "rgba(255, 255, 255, 0.07)" }}
                                aria-hidden="true"
                              >
                                <div
                                  className="h-full rounded-full transition-all duration-200"
                                  style={{
                                    width: `${barPct}%`,
                                    background: arc.color,
                                  }}
                                />
                              </div>
                            )}

                            {/* 右側金額＋占比（純數字獨立等寬右對齊） */}
                            <div className="flex items-baseline gap-2 shrink-0">
                              {!isMicroH && (
                                <span
                                  className="v2-num text-t2 font-semibold text-right min-w-[54px]"
                                  style={{
                                    color:
                                      arc.value <= 0
                                        ? "var(--v2-dim)"
                                        : arc.isLoss
                                        ? "var(--v2-down)"
                                        : "var(--v2-fg)",
                                  }}
                                >
                                  {arc.displayValue}
                                </span>
                              )}
                              <span
                                className="v2-num text-t1 font-semibold text-right min-w-[28px]"
                                style={{
                                  color: arc.nearLimit
                                    ? "var(--v2-warn)"
                                    : arc.value <= 0
                                    ? "var(--v2-dim)"
                                    : "var(--v2-muted)",
                                }}
                              >
                                {Math.round(barPct)}%
                              </span>
                            </div>
                          </div>

                          {/* 2px 髮絲底軌（listStyle === "hairline"） */}
                          {styleCfg.listStyle === "hairline" && (
                            <div
                              className="w-full overflow-hidden rounded-full"
                              style={{ height: 2, background: "rgba(255, 255, 255, 0.06)" }}
                              aria-hidden="true"
                            >
                              <div
                                className="h-full rounded-full transition-all duration-200"
                                style={{
                                  width: `${barPct}%`,
                                  background: arc.color,
                                }}
                              />
                            </div>
                          )}
                        </button>
                      </V2Tooltip>
                    );
                  })}
                </div>

                {/* 動靜分層待機托盤（idleMode === "tray" 且存在無持倉策略） */}
                {trayRows.length > 0 && (
                  <div
                    data-testid="v2-allocation-idle-tray"
                    className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1.5 px-2 pt-2"
                    style={{ borderTop: "1px dashed rgba(255, 255, 255, 0.08)" }}
                  >
                    {trayRows.map((arc) => {
                      const isActive = activeSlice?.id === arc.id;
                      const isStopped = arc.rowState === "stopped";
                      return (
                        <button
                          key={arc.id}
                          type="button"
                          onMouseEnter={() => setBarHoveredId(arc.id)}
                          onMouseLeave={() => setBarHoveredId(null)}
                          onClick={() => handleSliceClick(arc)}
                          className="inline-flex items-center gap-1.5 rounded-md px-1.5 py-0.5 text-t1 transition-colors hover:bg-white/[0.045] cursor-pointer"
                          style={{
                            background: isActive ? "rgba(255, 255, 255, 0.06)" : undefined,
                            color: isStopped ? "var(--v2-dim)" : "var(--v2-muted)",
                          }}
                        >
                          {renderStateDot(arc)}
                          <span className="font-medium">{arc.label}</span>
                          {renderStateTag(arc.tag)}
                        </button>
                      );
                    })}
                  </div>
                )}
              </>
            )}
          </div>
        </div>
      </div>

      {/* 可選底部 3 欄風險足列（summaryBand === "footer"） */}
      {showFooterBand && (
        <div
          data-testid="v2-allocation-footer-band"
          data-no-drag
          className={`shrink-0 ${
            sideBySide && cardSize.w >= 480
              ? "grid grid-cols-3"
              : "flex flex-wrap items-center gap-x-4 gap-y-1"
          } ${isCompactH ? "mx-4 pt-2 pb-2" : "mx-5 pt-2.5 pb-3"}`}
          style={{ borderTop: "1px solid rgba(255, 255, 255, 0.055)" }}
        >
          <div className="flex items-baseline gap-2 pr-2 min-w-0">
            <span className="text-t1 text-muted-foreground whitespace-nowrap">資金已配比</span>
            <span className="v2-num text-t2 font-semibold whitespace-nowrap" style={{ color: "var(--v2-accent)" }}>
              {summaryAllocText}
            </span>
          </div>
          <div
            className={`flex items-baseline gap-2 min-w-0 ${sideBySide && cardSize.w >= 480 ? "px-3" : ""}`}
            style={
              sideBySide && cardSize.w >= 480
                ? { borderLeft: "1px solid rgba(255, 255, 255, 0.07)" }
                : undefined
            }
          >
            <span className="text-t1 text-muted-foreground whitespace-nowrap">有效槓桿</span>
            <span className="v2-num text-t2 font-semibold text-foreground whitespace-nowrap">
              {summaryLevText}
              {summaryCapLevText && cardSize.w >= 540 && (
                <span className="text-t1 font-normal text-muted-foreground"> / {summaryCapLevText}</span>
              )}
            </span>
          </div>
          <div
            className={`flex items-baseline gap-2 min-w-0 ${sideBySide && cardSize.w >= 480 ? "pl-3" : ""}`}
            style={
              sideBySide && cardSize.w >= 480
                ? { borderLeft: "1px solid rgba(255, 255, 255, 0.07)" }
                : undefined
            }
          >
            <span className="text-t1 text-muted-foreground whitespace-nowrap">多空淨敞口</span>
            <span className="v2-num text-t2 font-semibold whitespace-nowrap" style={{ color: summaryNetColor }}>
              {summaryNetText}
            </span>
          </div>
        </div>
      )}
    </div>
  );
});
