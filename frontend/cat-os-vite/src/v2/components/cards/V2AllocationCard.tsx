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

type Dimension = "strategy" | "coin" | "direction" | "pnl" | "margin";

interface SliceItem {
  id: string;
  label: string;
  sub: string;
  value: number;
  displayValue: string;
  color: string;
  strategyId?: string;
}

const SWISS_PALETTE = ["#C8A96E", "#6E9EC9", "#8E8AD8", "#35B37E", "#C98556", "#D95360", "#7D8590"];

/**
 * 需求 3：資產結構比例尺 + 持倉額度互動式圓餅圖（多維度切換＋點選聯動）
 */
export function V2AllocationCard() {
  const pf = usePortfolioDashboard();
  const pfData = pf?.data ?? null;
  const fig = useMemo(() => (pfData ? portfolioFigures(pfData) : null), [pfData]);

  const summary = useCatStore((s) => s.summary);
  const positions = useCatStore((s) => s.positions);

  const focusedStrategyId = useV2WorkspaceStore((s) => s.focusedStrategyId);
  const setFocusedStrategyId = useV2WorkspaceStore((s) => s.setFocusedStrategyId);
  const lang = useV2ThemeStore((s) => s.config.language);
  const isZh = lang !== "en";

  const [dim, setDim] = useState<Dimension>("strategy");
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [hoveredScale, setHoveredScale] = useState<string | null>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const [bodyW, setBodyW] = useState(360);

  useEffect(() => {
    const el = bodyRef.current;
    if (!el) return;
    const ro = new ResizeObserver((entries) => {
      for (const e of entries) setBodyW(e.contentRect.width);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const sideBySide = bodyW >= 460;

  // 1. 資產結構比例尺分段（保證金占用 / 浮動盈虧或預留 / 可用資金）
  const structureSegments = useMemo(() => {
    if (pf && fig && fig.equity && fig.equity > 0) {
      const imr = Math.max(0, fig.imr ?? 0);
      const avail = Math.max(0, fig.availUsdt ?? 0);
      const other = Math.max(0, fig.equity - imr - avail);
      const total = Math.max(1e-6, imr + avail + other);
      return [
        { id: "imr", label: "保證金占用", value: imr, pct: (imr / total) * 100, color: "#C8A96E" },
        { id: "other", label: "結算／緩衝", value: other, pct: (other / total) * 100, color: "#6E9EC9" },
        { id: "avail", label: "可用餘額", value: avail, pct: (avail / total) * 100, color: "rgba(244,236,220,0.22)" },
      ];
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
      { id: "used", label: "持倉占用", value: used, pct: eq > 0 ? (used / total) * 100 : 0, color: "#C8A96E" },
      { id: "avail", label: "可用餘額", value: avail, pct: eq > 0 ? (avail / total) * 100 : 100, color: "rgba(244,236,220,0.22)" },
    ];
  }, [pf, fig, summary, positions]);

  // 2. 多維度圓餅切片計算
  const { slices, totalDisplay, centerCaption } = useMemo<{
    slices: SliceItem[];
    totalDisplay: string;
    centerCaption: string;
  }>(() => {
    if (pf && pfData) {
      const marks = pfData.account?.marks;
      if (dim === "strategy") {
        const rawList = pfData.instances.map((inst, idx) => {
          const notional = strategyNotional(inst, marks) ?? 0;
          const alloc = toPlotNumber(inst.alloc_pct);
          return { inst, idx, notional, alloc: Number.isFinite(alloc) ? alloc : 0 };
        });
        const anyNotional = rawList.some((x) => x.notional > 0);
        const rows: SliceItem[] = rawList
          .map(({ inst, idx, notional, alloc }) => ({
            id: inst.strategy_id,
            strategyId: inst.strategy_id,
            label: STRATEGY_SHORT_NAME[inst.strategy_id] ?? inst.label,
            sub: `配比 ${alloc.toFixed(0)}%`,
            value: anyNotional ? notional : alloc,
            displayValue: anyNotional ? fmtUsdt(notional) ?? "$0.00" : `${alloc.toFixed(0)}%`,
            color: STRATEGY_COLOR[inst.strategy_id] ?? SWISS_PALETTE[idx % SWISS_PALETTE.length],
          }))
          .sort((a, b) => b.value - a.value);
        const sumNotional = rawList.reduce((a, b) => a + b.notional, 0);
        return {
          slices: rows,
          totalDisplay: fig?.grossNotional ? fmtUsdt(fig.grossNotional) ?? "—" : fmtUsdt(sumNotional) ?? "—",
          centerCaption: anyNotional ? "策略名目曝險" : "策略目標配比",
        };
      }

      if (dim === "coin") {
        const held = heldRows(pfData);
        const rows: SliceItem[] = held
          .map((r, idx) => {
            const v = Math.abs(toPlotNumber(r.position?.notional_usdt ?? "0"));
            const c = coinOf(r.inst_id);
            return {
              id: r.inst_id,
              label: c,
              sub: toPlotNumber(r.qty) >= 0 ? "多頭永續" : "空頭永續",
              value: v,
              displayValue: fmtUsdt(v) ?? "—",
              color: SWISS_PALETTE[idx % SWISS_PALETTE.length],
            };
          })
          .filter((x) => x.value > 0)
          .sort((a, b) => b.value - a.value);
        return {
          slices: rows,
          totalDisplay: fmtUsdt(rows.reduce((a, b) => a + b.value, 0)) ?? "—",
          centerCaption: "幣種持倉分佈",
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
          { id: "long", label: "多頭敞口", sub: "Long Notional", value: longV, displayValue: fmtUsdt(longV) ?? "$0", color: "var(--v2-up)" },
          { id: "short", label: "空頭敞口", sub: "Short Notional", value: shortV, displayValue: fmtUsdt(shortV) ?? "$0", color: "var(--v2-down)" },
        ].filter((x) => x.value > 0);
        return {
          slices: rows,
          totalDisplay: fmtUsdt(longV - shortV, { sign: true }) ?? "$0",
          centerCaption: "淨多空曝險",
        };
      }

      if (dim === "pnl") {
        const rows: SliceItem[] = pfData.instances
          .map((inst) => {
            const pnl = toPlotNumber(inst.pnl_usdt);
            return {
              id: inst.strategy_id,
              strategyId: inst.strategy_id,
              label: STRATEGY_SHORT_NAME[inst.strategy_id] ?? inst.label,
              sub: pnl >= 0 ? "正貢獻" : "回撤中",
              value: Math.abs(pnl),
              displayValue: fmtUsdt(pnl, { sign: true }) ?? "$0",
              color: pnl >= 0 ? "var(--v2-up)" : "var(--v2-down)",
            };
          })
          .filter((x) => x.value > 0);
        const totalPnl = pfData.instances.reduce((a, i) => a + (toPlotNumber(i.pnl_usdt) || 0), 0);
        return {
          slices: rows,
          totalDisplay: fmtUsdt(totalPnl, { sign: true }) ?? "$0",
          centerCaption: "策略損益結構",
        };
      }

      // margin
      const imr = Math.max(0, fig?.imr ?? 0);
      const avail = Math.max(0, fig?.availUsdt ?? 0);
      const rows: SliceItem[] = [
        { id: "imr", label: "已用保證金", sub: "IMR", value: imr, displayValue: fmtUsdt(imr) ?? "$0", color: "#C8A96E" },
        { id: "avail", label: "可用保證金", sub: "Available", value: avail, displayValue: fmtUsdt(avail) ?? "$0", color: "#3B4252" },
      ].filter((x) => x.value > 0);
      return {
        slices: rows,
        totalDisplay: fig?.marginUsagePct !== null && fig?.marginUsagePct !== undefined ? `${fig.marginUsagePct.toFixed(1)}%` : "—",
        centerCaption: "保證金使用率",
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
    return {
      slices: localRows,
      totalDisplay: fmtUsdt(localRows.reduce((a, b) => a + b.value, 0)) ?? "$0.00",
      centerCaption: "模擬持倉價值",
    };
  }, [pf, pfData, fig, dim, positions]);

  const totalSliceVal = useMemo(() => slices.reduce((a, s) => a + s.value, 0), [slices]);

  // 圓餅幾何
  const R = 64;
  const C = 2 * Math.PI * R;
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

  const activeSlice =
    arcData.find((a) => a.id === hoveredId) ??
    arcData.find((a) => a.strategyId && a.strategyId === focusedStrategyId) ??
    null;

  const activeScaleSeg = structureSegments.find((s) => s.id === hoveredScale) ?? null;

  return (
    <div className="flex h-full min-h-0 flex-col">
      {/* 標頭 + 多維度切換（拖曳空白標題列可即時換位／分裂） */}
      <div
        className="flex shrink-0 items-center justify-between gap-2 px-4 py-2.5 cursor-grab active:cursor-grabbing select-none"
        style={{ borderBottom: "1px solid var(--v2-border)" }}
      >
        <h3 className="text-t4 font-semibold text-foreground truncate">
          {isZh ? "資產結構與持倉額度" : "Structure & Exposure"}
        </h3>
        <div className="flex items-center gap-0.5" role="tablist">
          {(
            [
              { id: "strategy", label: "策略" },
              { id: "coin", label: "幣種" },
              { id: "direction", label: "多空" },
              { id: "pnl", label: "損益" },
              { id: "margin", label: "保證金" },
            ] as const
          ).map((t) => {
            const on = dim === t.id;
            return (
              <button
                key={t.id}
                type="button"
                role="tab"
                aria-selected={on}
                onClick={() => setDim(t.id)}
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
        className="v2-scroll flex flex-1 min-h-0 flex-col justify-between overflow-y-auto p-4 gap-3"
      >
        {/* 上方：資產結構比例尺 */}
        <div className="space-y-1.5">
          <div className="flex items-center justify-between text-t1">
            <span className="text-muted-foreground">
              {activeScaleSeg ? activeScaleSeg.label : "資產結構比例尺"}
            </span>
            <span className="v2-num text-foreground">
              {activeScaleSeg
                ? `${fmtUsdt(activeScaleSeg.value) ?? "—"} (${activeScaleSeg.pct.toFixed(1)}%)`
                : `已配比 ${fig?.allocUsedPct !== null && fig?.allocUsedPct !== undefined ? `${fig.allocUsedPct.toFixed(0)}%` : "—"}`}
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
                <span className="text-foreground/80">{seg.pct.toFixed(0)}%</span>
              </span>
            ))}
          </div>
        </div>

        {/* 下方：互動式圓餅圖 + 列表圖例（依實測寬度決定上下或左右排，永不裁字） */}
        <div
          className={`flex flex-1 min-h-0 items-center gap-3 ${sideBySide ? "flex-row" : "flex-col"}`}
        >
          <div className={`relative shrink-0 ${sideBySide ? "size-[152px]" : "size-[136px]"}`}>
            <svg viewBox="0 0 160 160" className="size-full -rotate-90">
              <circle
                cx="80"
                cy="80"
                r={R}
                fill="none"
                stroke="rgba(244,236,220,0.07)"
                strokeWidth="12"
              />
              {arcData.map((arc) => {
                const isActive =
                  hoveredId === arc.id || (arc.strategyId && focusedStrategyId === arc.strategyId);
                return (
                  <circle
                    key={arc.id}
                    cx="80"
                    cy="80"
                    r={R}
                    fill="none"
                    stroke={arc.color}
                    strokeWidth={isActive ? 15 : 12}
                    strokeDasharray={`${arc.len} ${C}`}
                    strokeDashoffset={arc.offset}
                    strokeLinecap="butt"
                    className="transition-all duration-150 cursor-pointer"
                    opacity={hoveredId && hoveredId !== arc.id ? 0.35 : 1}
                    onMouseEnter={() => setHoveredId(arc.id)}
                    onMouseLeave={() => setHoveredId(null)}
                    onClick={() => {
                      if (arc.strategyId) {
                        setFocusedStrategyId(focusedStrategyId === arc.strategyId ? null : arc.strategyId);
                      }
                    }}
                  />
                );
              })}
            </svg>

            {/* 中央動態 HUD */}
            <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center px-4 text-center">
              <span className="text-t1 text-muted-foreground truncate max-w-full">
                {activeSlice ? activeSlice.label : centerCaption}
              </span>
              <span className="v2-num mt-0.5 text-sm font-semibold text-foreground">
                {activeSlice ? activeSlice.displayValue : totalDisplay}
              </span>
              <span className="v2-num text-t1" style={{ color: "var(--v2-accent)" }}>
                {activeSlice ? `${(activeSlice.share * 100).toFixed(1)}%` : `${slices.length} 項`}
              </span>
            </div>
          </div>

          {/* 精簡互動圖例清單 */}
          <div className="flex-1 min-w-0 w-full space-y-1">
            {arcData.length === 0 ? (
              <p className="text-t2 text-muted-foreground text-center py-4">目前無持倉曝險</p>
            ) : (
              arcData.slice(0, 6).map((arc) => {
                const isActive =
                  hoveredId === arc.id || (arc.strategyId && focusedStrategyId === arc.strategyId);
                return (
                  <button
                    key={arc.id}
                    type="button"
                    onMouseEnter={() => setHoveredId(arc.id)}
                    onMouseLeave={() => setHoveredId(null)}
                    onClick={() => {
                      if (arc.strategyId) {
                        setFocusedStrategyId(focusedStrategyId === arc.strategyId ? null : arc.strategyId);
                      }
                    }}
                    className="flex w-full items-center justify-between gap-2 rounded px-2 py-1 text-left transition-colors cursor-pointer"
                    style={{
                      background: isActive ? "rgba(244,236,220,0.06)" : "transparent",
                    }}
                  >
                    <div className="flex items-center gap-2 min-w-0">
                      <span className="size-2 rounded-full shrink-0" style={{ background: arc.color }} />
                      <span className="text-t2 text-foreground truncate">{arc.label}</span>
                    </div>
                    <div className="flex items-center gap-2 shrink-0 v2-num">
                      <span className="text-t2 text-foreground/90">{arc.displayValue}</span>
                      <span className="w-10 text-right text-t1 text-muted-foreground">
                        {(arc.share * 100).toFixed(0)}%
                      </span>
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
