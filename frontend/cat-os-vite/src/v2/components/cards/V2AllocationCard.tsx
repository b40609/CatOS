import { useEffect, useMemo, useRef, useState } from "react";
import { useCatStore } from "@/state/catStore";
import { usePortfolioDashboard } from "@/state/dashboardData";
import {
  STRATEGY_SHORT_NAME,
  coinOf,
  fmtUsdt,
  heldRows,
  portfolioFigures,
  strategyNotional,
} from "@/lib/portfolio-dashboard";
import { STRATEGY_COLOR } from "@/adapters/strategy-instances-adapter";
import { toPlotNumber } from "@/lib/format";
import { useV2WorkspaceStore } from "@/v2/store/v2WorkspaceStore";
import { useV2ThemeStore } from "@/v2/store/v2ThemeStore";
import { useV2BotRosterStore } from "@/v2/store/v2BotRosterStore";
import { useV2LayoutLabStore } from "@/v2/store/v2LayoutLabStore";

/** 高純度即時風控三維度（損益歸因移交專屬 /performance 頁面，資金結構條歸位左卡總權益下方） */
type Dimension = "bot" | "coin" | "direction";
type HudUnit = "pct" | "leverage" | "money";

interface SliceItem {
  id: string;
  label: string;
  sub: string;
  value: number;
  displayValue: string;
  color: string;
  strategyId?: string;
  isLoss?: boolean;
  nearLimit?: boolean;
}

const SWISS_PALETTE = [
  "#C8A96E",
  "#6E9EC9",
  "#8E8AD8",
  "#35B37E",
  "#C98556",
  "#D95360",
  "#7D8590",
];

function nextHudUnit(u: HudUnit): HudUnit {
  return u === "pct" ? "leverage" : u === "leverage" ? "money" : "pct";
}

/** 依圓心內圈可用寬度動態計算字級（考量等寬字體與負數／小數），確保長數值（如 -$2,285.81、+$123,456）永不撞擊圓環 */
function calcDonutHudFontSize(text: string, innerPx: number, maxPx: number, minPx = 10): number {
  let units = 0;
  for (const ch of text) {
    if (/[\u3000-\u9fff\uff00-\uffef]/.test(ch)) units += 1.05;
    else units += 0.65;
  }
  if (units <= 0) return maxPx;
  const safeW = innerPx * 0.76;
  return Math.max(minPx, Math.min(maxPx, Math.floor(safeW / units)));
}

/**
 * 需求 3（方案 A + 1A）：
 * - 資金結構比例尺已歸位至左卡「帳戶權益」總權益正下方，本卡 100% 聚焦即時曝險與配置
 * - 精簡為 3 個高純度即時風控維度（Bot 交易員 / 幣種 / 多空），損益歸因移交專屬 /performance 頁
 * - 圓餅圖依卡片寬高自適應放大至 200~240px，維持「上小標 → 正圓心主數值 → 下 %·x·$」零撞環、圓環僅點擊不閃爍、右側長條維持 hover
 */
export function V2AllocationCard() {
  const pf = usePortfolioDashboard();
  const pfData = pf?.data ?? null;
  const fig = useMemo(() => (pfData ? portfolioFigures(pfData) : null), [pfData]);

  const summary = useCatStore((s) => s.summary);
  const positions = useCatStore((s) => s.positions);
  const rosterBots = useV2BotRosterStore((s) => s.bots);

  const focusedStrategyId = useV2WorkspaceStore((s) => s.focusedStrategyId);
  const setFocusedStrategyId = useV2WorkspaceStore((s) => s.setFocusedStrategyId);
  const lang = useV2ThemeStore((s) => s.config.language);
  const scaleAxis = useV2LayoutLabStore((s) => s.scaleAxis);
  const isZh = lang !== "en";

  const [dim, setDim] = useState<Dimension>("bot");
  const [hudUnit, setHudUnit] = useState<HudUnit>("pct");
  /** 僅由右側長條清單 hover 觸發（滑過左邊圓環絕不改動，杜絕進圓心閃爍） */
  const [barHoveredId, setBarHoveredId] = useState<string | null>(null);
  /** 僅由點擊圓環弧段或長條鎖定（再點一次解除） */
  const [pinnedSliceId, setPinnedSliceId] = useState<string | null>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const [bodySize, setBodySize] = useState({ w: 480, h: 320 });

  useEffect(() => {
    const el = bodyRef.current;
    if (!el) return;
    const ro = new ResizeObserver((entries) => {
      for (const e of entries) {
        const w = Math.floor(e.contentRect.width);
        const h = Math.floor(e.contentRect.height);
        setBodySize((prev) => (prev.w === w && prev.h === h ? prev : { w, h }));
      }
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const isAdaptive2A = scaleAxis === "2A";
  const isCompactH = isAdaptive2A && bodySize.h < 220;
  const isMicroH = isAdaptive2A && bodySize.h < 148;
  const sideBySide = isMicroH ? bodySize.w >= 280 : bodySize.w >= 360;

  const botByStrategy = useMemo(() => {
    const m = new Map<string, (typeof rosterBots)[number]>();
    for (const b of rosterBots) {
      if (b.strategyId) m.set(b.strategyId, b);
    }
    return m;
  }, [rosterBots]);

  // 三維度圓餅切片與中心三單位（% / x / $）讀值計算
  const { slices, hudValue, hudSub, hudColor, canToggleUnit } = useMemo<{
    slices: SliceItem[];
    hudValue: string;
    hudSub: string;
    hudColor: string;
    canToggleUnit: boolean;
  }>(() => {
    const lev = fig?.effectiveLeverage ?? null;
    const levText = lev !== null ? `${lev.toFixed(2)}x` : "—";
    const equity = fig?.equity ?? null;
    const gross = fig?.grossNotional ?? null;
    const capPct = fig?.singleCoinCapPct ?? null;
    const coinCap = equity !== null && capPct !== null ? (equity * capPct) / 100 : null;

    if (pf && pfData) {
      const marks = pfData.account?.marks;

      if (dim === "bot") {
        const rawList = pfData.instances.map((inst, idx) => {
          const notional = strategyNotional(inst, marks) ?? 0;
          const alloc = toPlotNumber(inst.alloc_pct);
          const bot = botByStrategy.get(inst.strategy_id);
          return {
            inst,
            idx,
            notional,
            alloc: Number.isFinite(alloc) ? alloc : 0,
            bot,
          };
        });
        const anyNotional = rawList.some((x) => x.notional > 0);
        const rows: SliceItem[] = rawList
          .map(({ inst, idx, notional, alloc, bot }) => ({
            id: inst.strategy_id,
            strategyId: inst.strategy_id,
            label: bot?.name ?? STRATEGY_SHORT_NAME[inst.strategy_id] ?? inst.label,
            sub: `配比 ${alloc.toFixed(0)}% · ${inst.multiplier}x`,
            value: anyNotional ? notional : alloc,
            displayValue: anyNotional ? fmtUsdt(notional) ?? "$0.00" : `${alloc.toFixed(0)}%`,
            color:
              bot?.color ??
              STRATEGY_COLOR[inst.strategy_id] ??
              SWISS_PALETTE[idx % SWISS_PALETTE.length],
          }))
          .sort((a, b) => b.value - a.value);

        const sumNotional = rawList.reduce((a, b) => a + b.notional, 0);
        const vGross = gross ?? sumNotional;
        let val = "—";
        let sub = "";
        if (hudUnit === "pct") {
          val =
            fig?.allocUsedPct !== null && fig?.allocUsedPct !== undefined
              ? `${Math.round(fig.allocUsedPct)}%`
              : `${rows.length} Bot`;
          sub = "資金已配比";
        } else if (hudUnit === "leverage") {
          val = levText;
          sub = "有效槓桿";
        } else {
          val = fmtUsdt(vGross, { digits: 0 }) ?? "$0";
          sub = "Bot 總名目";
        }
        return {
          slices: rows,
          hudValue: val,
          hudSub: sub,
          hudColor: "var(--v2-fg)",
          canToggleUnit: true,
        };
      }

      if (dim === "coin") {
        const held = heldRows(pfData);
        const rows: SliceItem[] = held
          .map((r, idx) => {
            const v = Math.abs(toPlotNumber(r.position?.notional_usdt ?? "0"));
            const c = coinOf(r.inst_id);
            const shareOfCap = coinCap && coinCap > 0 ? (v / coinCap) * 100 : 0;
            return {
              id: r.inst_id,
              label: c,
              sub: toPlotNumber(r.qty) >= 0 ? "多頭永續" : "空頭永續",
              value: v,
              displayValue: fmtUsdt(v) ?? "—",
              color: SWISS_PALETTE[idx % SWISS_PALETTE.length],
              nearLimit: shareOfCap >= 80,
            };
          })
          .filter((x) => x.value > 0)
          .sort((a, b) => b.value - a.value);

        const totalCoinV = rows.reduce((a, b) => a + b.value, 0);
        const topCoin = rows[0];
        const maxCapShare = coinCap && topCoin ? (topCoin.value / coinCap) * 100 : null;
        let val = "—";
        let sub = "";
        if (hudUnit === "pct") {
          val = maxCapShare !== null ? `${Math.round(maxCapShare)}%` : `${rows.length} 幣`;
          sub = "最大單幣集中";
        } else if (hudUnit === "leverage") {
          val = levText;
          sub = "有效槓桿";
        } else {
          val = fmtUsdt(totalCoinV, { digits: 0 }) ?? "$0";
          sub = "幣種總持倉";
        }
        return {
          slices: rows,
          hudValue: val,
          hudSub: sub,
          hudColor: maxCapShare !== null && maxCapShare >= 80 ? "var(--v2-warn)" : "var(--v2-fg)",
          canToggleUnit: true,
        };
      }

      if (dim === "direction") {
        let longV = 0;
        let shortV = 0;
        for (const r of heldRows(pfData)) {
          const n = Math.abs(toPlotNumber(r.position?.notional_usdt ?? "0"));
          if (toPlotNumber(r.qty) >= 0) longV += n;
          else shortV += n;
        }
        const rows: SliceItem[] = [
          {
            id: "long",
            label: "多頭敞口",
            sub: "Long Notional",
            value: longV,
            displayValue: fmtUsdt(longV) ?? "$0",
            color: "var(--v2-up)",
          },
          {
            id: "short",
            label: "空頭敞口",
            sub: "Short Notional",
            value: shortV,
            displayValue: fmtUsdt(shortV) ?? "$0",
            color: "var(--v2-down)",
            isLoss: true,
          },
        ].filter((x) => x.value > 0);

        const tot = longV + shortV;
        const longDom = longV >= shortV;
        let val = "空倉";
        let sub = "無永續部位";
        let color = "var(--v2-muted)";
        if (tot > 0) {
          color = longDom ? "var(--v2-up)" : "var(--v2-down)";
          if (hudUnit === "pct") {
            val = `${Math.round((Math.max(longV, shortV) / tot) * 100)}% ${longDom ? "多" : "空"}`;
            sub = "多空方向占比";
          } else if (hudUnit === "leverage") {
            val = levText;
            sub = longDom ? "偏多有效槓桿" : "偏空有效槓桿";
          } else {
            val = fmtUsdt(longV - shortV, { sign: true, digits: 0 }) ?? "$0";
            sub = "淨多空曝險";
          }
        }
        return {
          slices: rows,
          hudValue: val,
          hudSub: sub,
          hudColor: color,
          canToggleUnit: true,
        };
      }
    }

    // 本機虛擬模擬 fallback
    const localRows: SliceItem[] = positions
      .map((p, idx) => {
        const qty = Math.abs(toPlotNumber(p.position));
        const px = toPlotNumber(p.mark ?? p.average_entry ?? "0");
        const notional = p.notional ? Math.abs(toPlotNumber(p.notional)) : qty * px;
        return {
          id: p.bot_id,
          label: p.symbol ?? p.inst_id ?? p.bot_id,
          sub: toPlotNumber(p.position) >= 0 ? "多頭模擬" : "空頭模擬",
          value: Number.isFinite(notional) ? notional : 0,
          displayValue: fmtUsdt(notional) ?? "$0",
          color: SWISS_PALETTE[idx % SWISS_PALETTE.length],
        };
      })
      .filter((x) => x.value > 0);
    const localTotal = localRows.reduce((a, b) => a + b.value, 0);
    const localLev = summary?.effective_leverage
      ? `${toPlotNumber(summary.effective_leverage).toFixed(2)}x`
      : "0.00x";
    const localEq = summary?.equity ? toPlotNumber(summary.equity) : 0;
    let val = "$0";
    let sub = "模擬持倉價值";
    if (hudUnit === "pct") {
      val = localEq > 0 ? `${Math.round((localTotal / localEq) * 100)}%` : "0%";
      sub = "模擬持倉占比";
    } else if (hudUnit === "leverage") {
      val = localLev;
      sub = "模擬有效槓桿";
    } else {
      val = fmtUsdt(localTotal, { digits: 0 }) ?? "$0";
      sub = "模擬持倉總值";
    }
    return {
      slices: localRows,
      hudValue: val,
      hudSub: sub,
      hudColor: "var(--v2-fg)",
      canToggleUnit: true,
    };
  }, [pf, pfData, fig, dim, hudUnit, positions, summary, botByStrategy]);

  const totalSliceVal = useMemo(() => slices.reduce((a, s) => a + s.value, 0), [slices]);

  // 圓餅二維自適應幾何：徹底解除 196px / 210px 硬鎖，確保壓矮至 175px 甚至更低時絕不削頭
  const R = 72;
  const C = 2 * Math.PI * R;
  const verticalPad = isMicroH ? 10 : isCompactH ? 14 : 22;
  const donutPx = isAdaptive2A
    ? sideBySide
      ? Math.max(
          76,
          Math.min(240, Math.floor(Math.min(Math.max(76, bodySize.h - verticalPad), bodySize.w * 0.42)))
        )
      : Math.max(
          84,
          Math.min(184, Math.floor(Math.min(Math.max(84, bodySize.h * 0.52), bodySize.w * 0.52)))
        )
    : sideBySide
    ? Math.max(
        96,
        Math.min(240, Math.floor(Math.min(Math.max(96, bodySize.h - 18), bodySize.w * 0.44)))
      )
    : Math.max(96, Math.min(190, Math.floor(bodySize.w * 0.54)));
  const innerCirclePx = (130 / 180) * donutPx;
  const isTinyDonut = donutPx < 112;
  const isMidDonut = donutPx < 152;
  const hudValueFontPx = calcDonutHudFontSize(
    hudValue,
    innerCirclePx,
    isTinyDonut ? 16 : isMidDonut ? 21 : sideBySide ? 28 : 22,
    10
  );
  const arcData = useMemo(() => {
    let acc = 0;
    return slices.map((s) => {
      const share = totalSliceVal > 0 ? s.value / totalSliceVal : 0;
      const len = Math.max(0, share * C - (slices.length > 1 ? 3 : 0));
      const offset = -acc * C;
      acc += share;
      return { ...s, share, len, offset };
    });
  }, [slices, totalSliceVal, C]);

  // 優先序：右側長條即時 hover > 點擊圓環鎖定的切片 > 跨卡片策略聚焦 > 預設總覽（帶 %·x·$ 切換）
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

  return (
    <div className="flex h-full min-h-0 flex-col">
      {/* 標頭 + 純三維度切換（拖曳空白標題列可即時換位／分裂） */}
      <div
        className={`flex shrink-0 items-center justify-between gap-2 cursor-grab active:cursor-grabbing select-none ${
          isCompactH ? "px-3 py-1.5" : "px-4 py-2.5"
        }`}
        style={{ borderBottom: "1px solid var(--v2-inner-border, var(--v2-border))" }}
      >
        <h3 className="text-t4 font-semibold text-foreground truncate">
          {isZh ? "曝險與配置" : "Exposure & Allocation"}
        </h3>
        <div className="flex items-center gap-0.5 shrink-0" role="tablist" data-no-drag>
          {(
            [
              { id: "bot", label: "Bot 交易員" },
              { id: "coin", label: "幣種" },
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
                onClick={() => {
                  setDim(t.id);
                  setPinnedSliceId(null);
                  setBarHoveredId(null);
                }}
                className="relative px-2 py-1 text-t1 font-medium transition-colors cursor-pointer"
                style={{ color: on ? "var(--v2-fg)" : "var(--v2-muted)" }}
              >
                {t.label}
                {on && (
                  <span
                    className="absolute right-1.5 bottom-0 left-1.5 h-[1.5px] rounded-full"
                    style={{ background: "var(--v2-accent)" }}
                  />
                )}
              </button>
            );
          })}
        </div>
      </div>

      {/* 內容：使用 my-auto 取代 justify-center，徹底根治 overflow-y-auto 下矮卡頂部被推出裁切的 CSS 削頭坑 */}
      <div
        ref={bodyRef}
        data-scale-tier={isMicroH ? "micro" : isCompactH ? "compact" : "full"}
        className={`v2-scroll flex flex-1 min-h-0 flex-col overflow-y-auto ${
          isMicroH ? "px-3 py-1" : isCompactH ? "px-3 py-1.5" : "px-4 py-3"
        }`}
      >
        <div
          className={`my-auto flex w-full items-center ${
            sideBySide
              ? isMicroH
                ? "flex-row gap-3"
                : isCompactH
                ? "flex-row gap-4"
                : "flex-row gap-5"
              : "flex-col gap-2.5"
          }`}
          data-no-drag
        >
          <div
            data-testid="v2-allocation-donut"
            className="relative shrink-0"
            style={{ width: donutPx, height: donutPx }}
          >
            <svg viewBox="0 0 180 180" className="size-full -rotate-90">
              <circle
                cx="90"
                cy="90"
                r={R}
                fill="none"
                stroke="rgba(244,236,220,0.07)"
                strokeWidth="11"
              />
              {arcData.map((arc) => {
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
                    strokeWidth={isActive ? 14 : 11}
                    strokeDasharray={`${arc.len} ${C}`}
                    strokeDashoffset={arc.offset}
                    strokeLinecap="butt"
                    className="transition-all duration-150 cursor-pointer"
                    opacity={dimmed ? 0.28 : 0.94}
                    // 僅點擊觸發鎖定／取消，不綁 onMouseEnter，滑鼠進入中心點 %·x·$ 絕不閃爍
                    onClick={(e) => {
                      e.stopPropagation();
                      handleSliceClick(arc);
                    }}
                  />
                );
              })}
            </svg>

            {/* 中心圓互動 HUD：遵循圓形幾何（上小標 → 正圓心最寬處放主數值 → 下單位切換／輔值），不撞環、不跳動 */}
            <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center text-center">
              {activeSlice ? (
                <button
                  type="button"
                  onClick={() => {
                    setPinnedSliceId(null);
                    if (activeSlice.strategyId && focusedStrategyId === activeSlice.strategyId) {
                      setFocusedStrategyId(null);
                    }
                  }}
                  title="點擊解除鎖定，返回總覽"
                  style={{ maxWidth: Math.round(innerCirclePx * 0.88) }}
                  className={`pointer-events-auto flex flex-col items-center justify-center rounded-full px-1 cursor-pointer focus:outline-none focus-visible:ring-1 focus-visible:ring-[var(--v2-accent)] ${
                    isTinyDonut ? "gap-0.5 py-0" : "gap-1 py-1"
                  }`}
                >
                  {!isTinyDonut && (
                    <span
                      className="text-t1 leading-none text-muted-foreground truncate"
                      style={{ maxWidth: Math.round(innerCirclePx * 0.72) }}
                    >
                      {activeSlice.label}
                    </span>
                  )}
                  <span
                    className="v2-num font-bold text-foreground leading-none tracking-tight whitespace-nowrap"
                    style={{
                      fontSize: calcDonutHudFontSize(
                        `${Math.round(activeSlice.share * 100)}%`,
                        innerCirclePx,
                        isTinyDonut ? 16 : isMidDonut ? 21 : sideBySide ? 28 : 22,
                        10
                      ),
                    }}
                  >
                    {(activeSlice.share * 100).toFixed(0)}%
                  </span>
                  <span
                    className="v2-num text-t1 leading-none text-muted-foreground whitespace-nowrap truncate"
                    style={{ maxWidth: Math.round(innerCirclePx * 0.78) }}
                  >
                    {isTinyDonut ? activeSlice.label : activeSlice.displayValue}
                  </span>
                </button>
              ) : (
                <div
                  style={{ maxWidth: Math.round(innerCirclePx * 0.88) }}
                  className="pointer-events-auto flex flex-col items-center justify-center"
                >
                  <button
                    type="button"
                    disabled={!canToggleUnit}
                    onClick={() => canToggleUnit && setHudUnit((u) => nextHudUnit(u))}
                    title={canToggleUnit ? "點擊切換顯示單位（% → x → $）" : undefined}
                    className={`flex flex-col items-center justify-center rounded-md px-1 focus:outline-none focus-visible:ring-1 focus-visible:ring-[var(--v2-accent)] ${
                      isTinyDonut ? "gap-0.5" : "gap-1"
                    } ${canToggleUnit ? "cursor-pointer" : "cursor-default"}`}
                  >
                    {!isTinyDonut && (
                      <span
                        className="text-t1 leading-none text-muted-foreground truncate"
                        style={{ maxWidth: Math.round(innerCirclePx * 0.72) }}
                      >
                        {hudSub}
                      </span>
                    )}
                    <span
                      className="v2-num font-bold leading-none whitespace-nowrap"
                      style={{ color: hudColor, fontSize: hudValueFontPx, letterSpacing: "-0.02em" }}
                    >
                      {hudValue}
                    </span>
                  </button>

                  {canToggleUnit && !isTinyDonut && (
                    <div
                      className={`v2-num inline-flex items-center gap-1 text-t1 leading-none ${
                        isMidDonut ? "mt-0.5" : "mt-1.5"
                      }`}
                      role="group"
                      aria-label="切換圓餅中心單位"
                    >
                      {(
                        [
                          { id: "pct", label: "%" },
                          { id: "leverage", label: "x" },
                          { id: "money", label: "$" },
                        ] as const
                      ).map((u, i) => {
                        const on = hudUnit === u.id;
                        return (
                          <span key={u.id} className="inline-flex items-center gap-1">
                            {i > 0 && <span className="text-muted-foreground/35 select-none">·</span>}
                            <button
                              type="button"
                              onClick={() => setHudUnit(u.id)}
                              aria-pressed={on}
                              className="rounded-sm px-0.5 py-0.5 leading-none transition-colors cursor-pointer focus:outline-none focus-visible:ring-1 focus-visible:ring-[var(--v2-accent)]"
                              style={{
                                color: on ? "var(--v2-accent)" : "var(--v2-dim)",
                                fontWeight: on ? 700 : 500,
                              }}
                            >
                              {u.label}
                            </button>
                          </span>
                        );
                      })}
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>

          {/* 右側／下方水平進度長條圖（2A 極矮自動切 2 欄高密排列，避免溢出；維持 hover 即時預覽） */}
          <div
            className={`flex-1 min-w-0 w-full ${
              isMicroH && sideBySide && bodySize.w >= 420
                ? "grid grid-cols-2 gap-x-2.5 gap-y-1"
                : isCompactH
                ? "space-y-0.5"
                : "space-y-1"
            }`}
          >
            {arcData.length === 0 ? (
              <p className="text-t2 text-muted-foreground text-center py-4 col-span-2">目前無持倉曝險</p>
            ) : (
              arcData.slice(0, 6).map((arc) => {
                const isActive = activeSlice?.id === arc.id;
                const barPct = Math.max(0, Math.min(100, arc.share * 100));
                return (
                  <button
                    key={arc.id}
                    type="button"
                    onMouseEnter={() => setBarHoveredId(arc.id)}
                    onMouseLeave={() => setBarHoveredId(null)}
                    onClick={() => handleSliceClick(arc)}
                    className={`flex w-full flex-col gap-0.5 rounded-md text-left transition-colors cursor-pointer ${
                      isMicroH ? "px-1.5 py-0.5" : isCompactH ? "px-1.5 py-0.5" : "px-2 py-1"
                    }`}
                    style={{
                      background: isActive ? "rgba(244,236,220,0.065)" : "transparent",
                    }}
                  >
                    <div className="flex w-full items-center justify-between gap-1.5">
                      <div className="flex items-center gap-1.5 min-w-0">
                        <span
                          className="size-2 rounded-full shrink-0"
                          style={{ background: arc.color }}
                        />
                        <span
                          className={`${
                            isMicroH ? "text-t1" : "text-t2"
                          } font-medium text-foreground truncate`}
                        >
                          {arc.label}
                        </span>
                      </div>
                      <div className="flex items-center gap-1.5 shrink-0 v2-num">
                        {!isMicroH && (
                          <span
                            className="text-t2"
                            style={{
                              color: arc.isLoss ? "var(--v2-down)" : "var(--v2-fg)",
                            }}
                          >
                            {arc.displayValue}
                          </span>
                        )}
                        <span
                          className={`${isMicroH ? "w-8" : "w-9"} text-right text-t1 font-semibold`}
                          style={{
                            color: arc.nearLimit ? "var(--v2-warn)" : "var(--v2-muted)",
                          }}
                        >
                          {Math.round(barPct)}%
                        </span>
                      </div>
                    </div>
                    <div
                      className="h-1 w-full overflow-hidden rounded-full"
                      style={{ background: "rgba(244,236,220,0.08)" }}
                    >
                      <div
                        className="h-full rounded-full transition-all duration-200"
                        style={{
                          width: `${barPct}%`,
                          background: arc.color,
                          opacity: activeSlice && !isActive ? 0.35 : 0.92,
                        }}
                      />
                    </div>
                  </button>
                );
              })
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
