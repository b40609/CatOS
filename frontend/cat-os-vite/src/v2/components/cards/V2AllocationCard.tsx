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

/** MECE 四維度（移除與上方資金結構比例尺重疊的「保證金」分頁） */
type Dimension = "bot" | "coin" | "direction" | "pnl";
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
 * 需求 3（3A + 使用者精修交互）：
 * - 上方比例尺專注 100% 帳戶資金結構（保證金占用 IMR + 現貨資產 Spot + 可用 USDT）
 * - 下方互動圓餅圖：
 *   1) 恢復經典中心 `% · x · $` 單位循環切換按鈕（點中心直接切換，也可點個別單位）
 *   2) 圓環弧段改為「僅點擊鎖定／取消」（移除 hover），避免滑鼠穿過弧線進中心圈時閃爍！
 *   3) 右側／下方水平長條清單維持原有 hover 即時觸發邏輯（鼠標移上去立即預覽對應弧段與數值）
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
  const isZh = lang !== "en";

  const [dim, setDim] = useState<Dimension>("bot");
  const [hudUnit, setHudUnit] = useState<HudUnit>("pct");
  /** 僅由右側長條清單 hover 觸發（滑過左邊圓環絕不改動，杜絕進圓心閃爍） */
  const [barHoveredId, setBarHoveredId] = useState<string | null>(null);
  /** 僅由點擊圓環弧段或長條鎖定（再點一次解除） */
  const [pinnedSliceId, setPinnedSliceId] = useState<string | null>(null);
  const [hoveredScale, setHoveredScale] = useState<string | null>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const [bodyW, setBodyW] = useState(380);

  useEffect(() => {
    const el = bodyRef.current;
    if (!el) return;
    const ro = new ResizeObserver((entries) => {
      for (const e of entries) setBodyW(e.contentRect.width);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const sideBySide = bodyW >= 430;

  const botByStrategy = useMemo(() => {
    const m = new Map<string, (typeof rosterBots)[number]>();
    for (const b of rosterBots) {
      if (b.strategyId) m.set(b.strategyId, b);
    }
    return m;
  }, [rosterBots]);

  // 1. 帳戶資金結構比例尺（100% 總權益精確拆解：保證金占用 + 現貨非 USDT 資產 + 可用 USDT）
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
      const total = Math.max(1e-6, equity);

      const segs: Array<{ id: string; label: string; value: number; pct: number; color: string }> = [];
      if (imr > 0.01) {
        segs.push({
          id: "imr",
          label: "保證金占用",
          value: imr,
          pct: (imr / total) * 100,
          color: "#C8A96E",
        });
      }
      if (spotClamped > 0.01) {
        segs.push({
          id: "spot",
          label: "現貨資產",
          value: spotClamped,
          pct: (spotClamped / total) * 100,
          color: "#6E9EC9",
        });
      }
      if (reserved > 1) {
        segs.push({
          id: "reserved",
          label: "全倉／凍結",
          value: reserved,
          pct: (reserved / total) * 100,
          color: "#9E8CE8",
        });
      }
      segs.push({
        id: "avail",
        label: "可用 USDT",
        value: availClamped,
        pct: (availClamped / total) * 100,
        color: "rgba(244,236,220,0.22)",
      });
      return segs;
    }

    const eq = summary?.equity ? toPlotNumber(summary.equity) : 0;
    const notionalUsed = positions.reduce(
      (acc, p) => acc + Math.abs(toPlotNumber(p.notional ?? "0") || 0),
      0
    );
    const used = Math.min(eq, Math.max(0, notionalUsed));
    const avail = Math.max(0, eq - used);
    const total = Math.max(1e-6, eq);
    return [
      {
        id: "used",
        label: "持倉占用",
        value: used,
        pct: eq > 0 ? (used / total) * 100 : 0,
        color: "#C8A96E",
      },
      {
        id: "avail",
        label: "可用 USDT",
        value: avail,
        pct: eq > 0 ? (avail / total) * 100 : 100,
        color: "rgba(244,236,220,0.22)",
      },
    ];
  }, [pf, pfData, fig, summary, positions]);

  // 2. 四維度圓餅切片與中心三單位（% / x / $）讀值計算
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

      // pnl（各 Bot 交易員損益貢獻）
      const rows: SliceItem[] = pfData.instances
        .map((inst) => {
          const pnl = toPlotNumber(inst.pnl_usdt);
          const bot = botByStrategy.get(inst.strategy_id);
          return {
            id: inst.strategy_id,
            strategyId: inst.strategy_id,
            label: bot?.name ?? STRATEGY_SHORT_NAME[inst.strategy_id] ?? inst.label,
            sub: pnl >= 0 ? "正貢獻" : "回撤中",
            value: Math.abs(pnl),
            displayValue: fmtUsdt(pnl, { sign: true }) ?? "$0",
            color: pnl >= 0 ? "var(--v2-up)" : "var(--v2-down)",
            isLoss: pnl < 0,
          };
        })
        .filter((x) => x.value > 0);
      const totalPnl = pfData.instances.reduce((a, i) => a + (toPlotNumber(i.pnl_usdt) || 0), 0);
      return {
        slices: rows,
        hudValue: fmtUsdt(totalPnl, { sign: true }) ?? "$0",
        hudSub: "Bot 累計損益",
        hudColor: totalPnl > 0 ? "var(--v2-up)" : totalPnl < 0 ? "var(--v2-down)" : "var(--v2-fg)",
        canToggleUnit: false,
      };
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

  // 圓餅幾何（修長錶盤比例，提供更充裕的圓心安全寬度）
  const R = 72;
  const C = 2 * Math.PI * R;
  const donutPx = sideBySide ? 160 : 136;
  const innerCirclePx = (130 / 180) * donutPx;
  const hudValueFontPx = calcDonutHudFontSize(hudValue, innerCirclePx, sideBySide ? 22 : 18, 10);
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

  const activeScaleSeg = structureSegments.find((s) => s.id === hoveredScale) ?? null;

  const handleSliceClick = (arc: (typeof arcData)[number]) => {
    setPinnedSliceId((prev) => (prev === arc.id ? null : arc.id));
    if (arc.strategyId) {
      setFocusedStrategyId(focusedStrategyId === arc.strategyId ? null : arc.strategyId);
    }
  };

  return (
    <div className="flex h-full min-h-0 flex-col">
      {/* 標頭 + 四維度切換（拖曳空白標題列可即時換位／分裂） */}
      <div
        className="flex shrink-0 items-center justify-between gap-2 px-4 py-2.5 cursor-grab active:cursor-grabbing select-none"
        style={{ borderBottom: "1px solid var(--v2-border)" }}
      >
        <h3 className="text-t4 font-semibold text-foreground truncate">
          {isZh ? "資金配置總覽" : "Capital Allocation"}
        </h3>
        <div className="flex items-center gap-0.5 shrink-0" role="tablist" data-no-drag>
          {(
            [
              { id: "bot", label: "Bot 交易員" },
              { id: "coin", label: "幣種" },
              { id: "direction", label: "多空" },
              { id: "pnl", label: "損益" },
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
                className="relative px-1.5 py-1 text-t1 font-medium transition-colors cursor-pointer"
                style={{ color: on ? "var(--v2-fg)" : "var(--v2-muted)" }}
              >
                {t.label}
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
      </div>

      {/* 內容 */}
      <div
        ref={bodyRef}
        className="v2-scroll flex flex-1 min-h-0 flex-col justify-between overflow-y-auto px-4 py-3 gap-2.5"
      >
        {/* 上方：100% 帳戶資金結構比例尺（保證金 + 現貨 + 可用 USDT） */}
        <div className="space-y-1.5">
          <div className="flex items-center justify-between text-t1">
            <span className="text-muted-foreground">
              {activeScaleSeg ? activeScaleSeg.label : "資金結構比例尺"}
            </span>
            <span className="v2-num text-foreground">
              {activeScaleSeg
                ? `${fmtUsdt(activeScaleSeg.value) ?? "—"} (${activeScaleSeg.pct.toFixed(1)}%)`
                : fig?.marginUsagePct !== null && fig?.marginUsagePct !== undefined
                ? `保證金率 ${fig.marginUsagePct.toFixed(1)}%`
                : fmtUsdt(fig?.equity ?? null) ?? "—"}
            </span>
          </div>

          <div className="flex h-2.5 w-full overflow-hidden rounded-full gap-[2px]">
            {structureSegments.map((seg) => (
              <div
                key={seg.id}
                onMouseEnter={() => setHoveredScale(seg.id)}
                onMouseLeave={() => setHoveredScale(null)}
                style={{
                  width: `${Math.max(seg.pct, seg.value > 0 ? 2 : 0)}%`,
                  background: seg.color,
                  opacity: hoveredScale && hoveredScale !== seg.id ? 0.45 : 1,
                }}
                className="h-full transition-opacity cursor-pointer"
                title={`${seg.label}: ${fmtUsdt(seg.value) ?? "—"} (${seg.pct.toFixed(1)}%)`}
              />
            ))}
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 text-t1 text-muted-foreground">
            {structureSegments.map((seg) => (
              <span key={seg.id} className="inline-flex items-center gap-1.5 v2-num">
                <span className="size-1.5 rounded-full" style={{ background: seg.color }} />
                <span>{seg.label}</span>
                <span className="text-foreground/80">
                  {fmtUsdt(seg.value, { digits: 0 }) ?? "—"} ({seg.pct.toFixed(0)}%)
                </span>
              </span>
            ))}
          </div>
        </div>

        {/* 下方：互動式圓餅圖（圓環點選觸發、圓心 % · x · $ 穩穩切換） + 右側水平長條圖（維持 hover 即時觸發） */}
        <div
          className={`flex flex-1 min-h-0 items-center gap-3 ${
            sideBySide ? "flex-row" : "flex-col"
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
                  className="pointer-events-auto flex flex-col items-center justify-center gap-1 rounded-full px-1 py-1 cursor-pointer focus:outline-none focus-visible:ring-1 focus-visible:ring-[var(--v2-accent)]"
                >
                  <span
                    className="text-t1 leading-none text-muted-foreground truncate"
                    style={{ maxWidth: Math.round(innerCirclePx * 0.72) }}
                  >
                    {activeSlice.label}
                  </span>
                  <span
                    className="v2-num font-bold text-foreground leading-none tracking-tight whitespace-nowrap"
                    style={{
                      fontSize: calcDonutHudFontSize(
                        `${Math.round(activeSlice.share * 100)}%`,
                        innerCirclePx,
                        sideBySide ? 22 : 19,
                        12
                      ),
                    }}
                  >
                    {(activeSlice.share * 100).toFixed(0)}%
                  </span>
                  <span
                    className="v2-num text-t1 leading-none text-muted-foreground whitespace-nowrap truncate"
                    style={{ maxWidth: Math.round(innerCirclePx * 0.74) }}
                  >
                    {activeSlice.displayValue}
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
                    className={`flex flex-col items-center justify-center gap-1 rounded-md px-1 focus:outline-none focus-visible:ring-1 focus-visible:ring-[var(--v2-accent)] ${
                      canToggleUnit ? "cursor-pointer" : "cursor-default"
                    }`}
                  >
                    <span
                      className="text-t1 leading-none text-muted-foreground truncate"
                      style={{ maxWidth: Math.round(innerCirclePx * 0.72) }}
                    >
                      {hudSub}
                    </span>
                    <span
                      className="v2-num font-bold leading-none whitespace-nowrap"
                      style={{ color: hudColor, fontSize: hudValueFontPx, letterSpacing: "-0.02em" }}
                    >
                      {hudValue}
                    </span>
                  </button>

                  {canToggleUnit && (
                    <div
                      className="v2-num mt-1.5 inline-flex items-center gap-1 text-t1 leading-none"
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

          {/* 右側／下方水平進度長條圖（維持原有邏輯：鼠標滑過即即時觸發預覽與高亮） */}
          <div className="flex-1 min-w-0 w-full space-y-1">
            {arcData.length === 0 ? (
              <p className="text-t2 text-muted-foreground text-center py-4">目前無持倉曝險</p>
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
                    className="flex w-full flex-col gap-0.5 rounded-md px-2 py-1 text-left transition-colors cursor-pointer"
                    style={{
                      background: isActive ? "rgba(244,236,220,0.065)" : "transparent",
                    }}
                  >
                    <div className="flex w-full items-center justify-between gap-2">
                      <div className="flex items-center gap-2 min-w-0">
                        <span
                          className="size-2 rounded-full shrink-0"
                          style={{ background: arc.color }}
                        />
                        <span className="text-t2 font-medium text-foreground truncate">
                          {arc.label}
                        </span>
                      </div>
                      <div className="flex items-center gap-2 shrink-0 v2-num">
                        <span
                          className="text-t2"
                          style={{
                            color: arc.isLoss ? "var(--v2-down)" : "var(--v2-fg)",
                          }}
                        >
                          {arc.displayValue}
                        </span>
                        <span
                          className="w-9 text-right text-t1 font-semibold"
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
