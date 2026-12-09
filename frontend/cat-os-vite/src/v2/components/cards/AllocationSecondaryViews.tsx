import { fmtUsdt } from "@/lib/portfolio-dashboard";
import { V2Tooltip } from "@/v2/components/V2Tooltip";
import type {
  BotExposureRow,
  CoinExposureRow,
  CrossMatrixData,
} from "./AllocationChartViews";

function sideColorVar(side: "long" | "short"): string {
  return side === "long" ? "var(--v2-up)" : "var(--v2-down)";
}

/**
 * 視圖 2：雙向多空曝險軸（Bloomberg PORT / Aladdin 風格）
 */
export function DivergingExposureView({
  coins,
  capPct,
  longNotional,
  shortNotional,
  masked = false,
  activeId,
  onHover,
  onSelect,
}: {
  coins: CoinExposureRow[];
  capPct: number | null;
  longNotional: number;
  shortNotional: number;
  masked?: boolean;
  activeId: string | null;
  onHover: (id: string | null) => void;
  onSelect: (id: string) => void;
}) {
  if (coins.length === 0) {
    return <p className="text-t2 text-muted-foreground text-center py-6">目前無永續多空部位</p>;
  }
  const effectiveCap = capPct !== null && capPct > 0 ? capPct : null;
  const maxAbs = Math.max(
    ...coins.map((c) => (effectiveCap ? c.eqPct ?? 0 : c.sharePct)),
    effectiveCap ? effectiveCap * 1.2 : 50
  );
  const scaleMax = effectiveCap
    ? Math.max(effectiveCap * 1.25, maxAbs * 1.08)
    : Math.max(50, maxAbs * 1.1);
  const capOffsetPct = effectiveCap ? Math.min(46, (effectiveCap / scaleMax) * 50) : null;
  const leftCap = capOffsetPct !== null ? 50 - capOffsetPct : null;
  const rightCap = capOffsetPct !== null ? 50 + capOffsetPct : null;
  const tot = longNotional + shortNotional;
  const longPct = tot > 0 ? Math.round((longNotional / tot) * 100) : 0;
  const shortPct = tot > 0 ? 100 - longPct : 0;

  return (
    <div data-testid="v2-allocation-diverging" className="w-full flex-1 min-h-0 flex flex-col justify-between gap-2">
      <div className="grid grid-cols-[44px_1fr_76px] items-center gap-2 px-1 text-t1 text-muted-foreground">
        <span>幣種</span>
        <div className="relative h-4">
          {leftCap !== null && effectiveCap !== null && (
            <span
              className="v2-num absolute top-0 -translate-x-1/2 whitespace-nowrap"
              style={{ left: `${leftCap.toFixed(2)}%`, color: "var(--v2-warn)" }}
            >
              -{effectiveCap.toFixed(0)}%
            </span>
          )}
          <span className="v2-num absolute top-0 -translate-x-1/2" style={{ left: "50%" }}>
            0
          </span>
          {rightCap !== null && effectiveCap !== null && (
            <span
              className="v2-num absolute top-0 -translate-x-1/2 whitespace-nowrap"
              style={{ left: `${rightCap.toFixed(2)}%`, color: "var(--v2-warn)" }}
            >
              +{effectiveCap.toFixed(0)}%
            </span>
          )}
        </div>
        <span className="text-right">佔權益 / 名目</span>
      </div>

      <div className="flex-1 flex flex-col justify-evenly gap-1">
        {coins.slice(0, 6).map((c) => {
          const val = effectiveCap ? c.eqPct ?? 0 : c.sharePct;
          const halfW = scaleMax > 0 ? Math.min(50, (val / scaleMax) * 50) : 0;
          const isShort = c.side === "short";
          const isActive = activeId === c.id;
          const isDimmed = Boolean(activeId && !isActive);
          const signedPct =
            c.signedEqPct !== null
              ? `${c.signedEqPct > 0 ? "+" : ""}${c.signedEqPct.toFixed(1)}%`
              : `${isShort ? "-" : "+"}${Math.round(c.sharePct)}%`;
          return (
            <V2Tooltip
              key={c.id}
              label={`${c.coin} ${isShort ? "空頭" : "多頭"} · ${masked ? "••••" : fmtUsdt(c.notional) ?? "$0"} (${signedPct})`}
              side="top"
            >
              <button
                type="button"
                onMouseEnter={() => onHover(c.id)}
                onMouseLeave={() => onHover(null)}
                onClick={() => onSelect(c.id)}
                className="grid w-full grid-cols-[44px_1fr_76px] items-center gap-2 rounded-md px-1 py-1 text-left transition-all duration-150 cursor-pointer hover:bg-white/[0.03]"
                style={{
                  background: isActive ? "rgba(255, 255, 255, 0.05)" : undefined,
                  opacity: isDimmed ? 0.35 : 1,
                }}
              >
                <span className="text-t2 font-semibold text-foreground truncate">{c.coin}</span>

                <div
                  className="relative h-3.5 rounded-sm"
                  style={{ background: "rgba(255, 255, 255, 0.025)" }}
                >
                  {leftCap !== null && (
                    <div
                      aria-hidden="true"
                      className="absolute -top-0.5 -bottom-0.5"
                      style={{
                        left: `${leftCap.toFixed(2)}%`,
                        borderLeft: "1px dashed rgba(235, 176, 82, 0.44)",
                      }}
                    />
                  )}
                  {rightCap !== null && (
                    <div
                      aria-hidden="true"
                      className="absolute -top-0.5 -bottom-0.5"
                      style={{
                        left: `${rightCap.toFixed(2)}%`,
                        borderLeft: "1px dashed rgba(235, 176, 82, 0.44)",
                      }}
                    />
                  )}
                  <div
                    aria-hidden="true"
                    className="absolute -top-0.5 -bottom-0.5"
                    style={{
                      left: "50%",
                      width: 1,
                      background: "rgba(255, 255, 255, 0.22)",
                    }}
                  />
                  <div
                    className="absolute top-1 h-1.5 transition-all duration-200"
                    style={
                      isShort
                        ? {
                            right: "50%",
                            width: `${halfW.toFixed(2)}%`,
                            background: c.overLimit ? "var(--v2-warn)" : "var(--v2-down)",
                            opacity: 0.88,
                            borderRadius: "2px 0 0 2px",
                          }
                        : {
                            left: "50%",
                            width: `${halfW.toFixed(2)}%`,
                            background: c.overLimit ? "var(--v2-warn)" : "var(--v2-up)",
                            opacity: 0.88,
                            borderRadius: "0 2px 2px 0",
                          }
                    }
                  />
                </div>

                <div className="text-right leading-tight">
                  <div
                    className="v2-num text-t2 font-semibold"
                    style={{
                      color: c.overLimit ? "var(--v2-warn)" : sideColorVar(c.side),
                    }}
                  >
                    {signedPct}
                  </div>
                  <div className="v2-num text-t1 text-muted-foreground">
                    {masked ? "••••" : fmtUsdt(c.notional, { digits: 0 }) ?? "$0"}
                  </div>
                </div>
              </button>
            </V2Tooltip>
          );
        })}
      </div>

      <div
        className="flex items-center justify-between gap-2 pt-1.5 text-t1 text-muted-foreground"
        style={{ borderTop: "1px solid rgba(255, 255, 255, 0.045)" }}
      >
        <span>
          空 <span className="v2-num" style={{ color: "var(--v2-down)" }}>{shortPct}%</span> · 多{" "}
          <span className="v2-num" style={{ color: "var(--v2-up)" }}>{longPct}%</span>
        </span>
        {effectiveCap !== null && (
          <span>
            虛線＝<span className="v2-num" style={{ color: "var(--v2-warn)" }}>±{effectiveCap.toFixed(0)}%</span> 單幣上限
          </span>
        )}
      </div>
    </div>
  );
}

/**
 * 視圖 3：權重 × 盈虧矩形圖（Finviz / Perspective Treemap）
 */
export function TreemapExposureView({
  mode,
  coins,
  bots,
  longNotional,
  shortNotional,
  masked = false,
  activeId,
  onHover,
  onSelect,
}: {
  mode: "coin" | "bot";
  coins: CoinExposureRow[];
  bots: BotExposureRow[];
  longNotional: number;
  shortNotional: number;
  masked?: boolean;
  activeId: string | null;
  onHover: (id: string | null) => void;
  onSelect: (id: string, strategyId?: string) => void;
}) {
  if (mode === "bot") {
    const activeBots = bots.filter((b) => b.notional > 0);
    if (activeBots.length === 0) {
      return <p className="text-t2 text-muted-foreground text-center py-6">目前無運行中持倉策略</p>;
    }
    const tot = activeBots.reduce((a, b) => a + b.notional, 0);
    const cols = activeBots
      .map((b) => `${Math.max(18, (b.notional / tot) * 100).toFixed(1)}fr`)
      .join(" ");
    const idleBots = bots.filter((b) => b.notional <= 0);

    return (
      <div data-testid="v2-allocation-treemap" className="w-full flex-1 min-h-0 flex flex-col justify-between gap-2">
        <div
          className="grid flex-1 gap-1.5 w-full"
          style={{ gridTemplateColumns: cols, minHeight: 158 }}
        >
          {activeBots.map((b) => {
            const isActive = activeId === b.strategyId;
            return (
              <div
                key={b.strategyId}
                onMouseEnter={() => onHover(b.strategyId)}
                onMouseLeave={() => onHover(null)}
                onClick={() => onSelect(b.strategyId, b.strategyId)}
                className="flex flex-col rounded-md p-2 transition-colors cursor-pointer"
                style={{
                  background: "rgba(255, 255, 255, 0.025)",
                  border: `1px solid ${isActive ? "var(--v2-accent-ring)" : "rgba(255, 255, 255, 0.08)"}`,
                }}
              >
                <div className="flex items-baseline justify-between gap-1 mb-1.5">
                  <span className="text-t2 font-semibold text-foreground truncate">{b.shortLabel}</span>
                  <span className="v2-num text-t1 text-muted-foreground shrink-0">
                    {Math.round(b.sharePct)}%
                  </span>
                </div>
                <div
                  className="grid flex-1 gap-1"
                  style={{
                    gridTemplateColumns: b.legs.length >= 2 ? "repeat(2, minmax(0, 1fr))" : "1fr",
                  }}
                >
                  {b.legs.slice(0, 6).map((leg) => (
                    <div
                      key={leg.instId}
                      className="flex flex-col justify-between rounded px-1.5 py-1"
                      style={{
                        background:
                          leg.side === "long"
                            ? "rgba(36, 201, 139, 0.1)"
                            : "rgba(240, 90, 103, 0.1)",
                        border: "1px solid rgba(255, 255, 255, 0.055)",
                      }}
                    >
                      <div className="flex items-baseline justify-between gap-1">
                        <span className="text-t1 font-semibold text-foreground">{leg.coin}</span>
                        <span className="text-t1" style={{ color: sideColorVar(leg.side) }}>
                          {leg.side === "long" ? "多" : "空"}
                        </span>
                      </div>
                      <span className="v2-num text-t1 text-muted-foreground">
                        {masked ? "••••" : fmtUsdt(leg.notional, { digits: 0 }) ?? "$0"}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            );
          })}
        </div>

        {idleBots.length > 0 && (
          <div className="flex flex-wrap items-center justify-between gap-2 text-t1 text-muted-foreground">
            <span>
              未持倉：{idleBots.map((b) => `${b.shortLabel}(${b.rowState === "idle" ? "待機" : "停用"})`).join(" · ")}
            </span>
            <span className="v2-num">{masked ? "••••" : fmtUsdt(tot, { digits: 0 }) ?? "$0"}</span>
          </div>
        )}
      </div>
    );
  }

  if (coins.length === 0) {
    return <p className="text-t2 text-muted-foreground text-center py-6">目前無持倉曝險</p>;
  }
  const top = coins.slice(0, 6);
  const first = top[0];
  const rest = top.slice(1);
  const totalV = top.reduce((a, b) => a + b.notional, 0);
  const firstRatio = totalV > 0 ? Math.max(26, Math.min(68, (first.notional / totalV) * 100)) : 100;
  const totalUpl = coins.some((c) => c.uplUsdt !== null)
    ? coins.reduce((a, c) => a + (c.uplUsdt ?? 0), 0)
    : null;
  const lsTot = longNotional + shortNotional;
  const shortPct = lsTot > 0 ? (shortNotional / lsTot) * 100 : 0;
  const longPct = lsTot > 0 ? 100 - shortPct : 0;

  const renderTile = (c: CoinExposureRow, large: boolean) => {
    const isActive = activeId === c.id;
    const isDimmed = Boolean(activeId && !isActive);
    const upl = c.uplUsdt;
    let bg = "rgba(255, 255, 255, 0.03)";
    if (upl !== null) {
      const intensity = Math.min(0.24, Math.max(0.08, Math.abs(c.uplRatio ?? 0) * 0.65));
      bg =
        upl >= 0
          ? `rgba(36, 201, 139, ${intensity.toFixed(2)})`
          : `rgba(240, 90, 103, ${intensity.toFixed(2)})`;
    }
    return (
      <V2Tooltip
        key={c.id}
        label={`${c.coin} ${c.side === "long" ? "多頭" : "空頭"} · ${masked ? "••••" : fmtUsdt(c.notional) ?? "$0"}${
          upl !== null ? ` · 浮盈 ${masked ? "••••" : fmtUsdt(upl, { sign: true }) ?? ""}` : ""
        }`}
        side="top"
      >
        <button
          type="button"
          onMouseEnter={() => onHover(c.id)}
          onMouseLeave={() => onHover(null)}
          onClick={() => onSelect(c.id)}
          className="flex flex-col justify-between rounded-md p-2 text-left transition-all duration-150 cursor-pointer overflow-hidden"
          style={{
            background: bg,
            border: `1px solid ${
              isActive
                ? "var(--v2-accent-ring)"
                : c.overLimit
                ? "rgba(235, 176, 82, 0.45)"
                : "rgba(255, 255, 255, 0.08)"
            }`,
            opacity: isDimmed ? 0.35 : 1,
          }}
        >
          <div className="flex items-baseline justify-between gap-1 w-full">
            <div className="flex items-baseline gap-1 min-w-0">
              <span className={`${large ? "text-t3" : "text-t2"} font-semibold text-foreground`}>
                {c.coin}
              </span>
              <span className="text-t1 font-medium" style={{ color: sideColorVar(c.side) }}>
                {c.side === "long" ? "多" : "空"}
              </span>
            </div>
            <span
              className="v2-num text-t1 font-semibold shrink-0"
              style={{ color: c.overLimit ? "var(--v2-warn)" : "var(--v2-muted)" }}
            >
              {c.eqPct !== null ? `${c.eqPct.toFixed(1)}%` : `${Math.round(c.sharePct)}%`}
            </span>
          </div>

          <div className="mt-2">
            <div className="v2-num text-t2 font-semibold text-foreground">
              {masked ? "••••" : fmtUsdt(c.notional, { digits: 0 }) ?? "$0"}
            </div>
            <div
              className="v2-num text-t1"
              style={{
                color:
                  upl === null
                    ? "var(--v2-dim)"
                    : upl >= 0
                    ? "var(--v2-up)"
                    : "var(--v2-down)",
              }}
            >
              {upl !== null ? (masked ? "••••" : fmtUsdt(upl, { sign: true, digits: 0 })) : "—"}
            </div>
          </div>
        </button>
      </V2Tooltip>
    );
  };

  return (
    <div data-testid="v2-allocation-treemap" className="w-full flex-1 min-h-0 flex flex-col justify-between gap-2">
      {rest.length === 0 ? (
        <div className="grid flex-1 w-full" style={{ minHeight: 146 }}>
          {renderTile(first, true)}
        </div>
      ) : (
        <div
          className="grid flex-1 gap-1 w-full"
          style={{
            gridTemplateColumns: `${firstRatio.toFixed(1)}fr ${(100 - firstRatio).toFixed(1)}fr`,
            minHeight: 148,
          }}
        >
          {renderTile(first, true)}
          <div className="grid gap-1" style={{ gridTemplateRows: rest.length > 1 ? "1fr 1fr" : "1fr" }}>
            {renderTile(rest[0], false)}
            {rest.length > 1 && (
              <div
                className="grid gap-1"
                style={{
                  gridTemplateColumns: rest
                    .slice(1)
                    .map((r) => `${Math.max(1, r.notional).toFixed(0)}fr`)
                    .join(" "),
                }}
              >
                {rest.slice(1).map((r) => renderTile(r, false))}
              </div>
            )}
          </div>
        </div>
      )}

      <div className="flex items-center gap-2 text-t1 text-muted-foreground">
        <span className="shrink-0 whitespace-nowrap" style={{ color: "var(--v2-down)" }}>
          空 <span className="v2-num">{Math.round(shortPct)}%</span>
        </span>
        <div
          className="flex flex-1 overflow-hidden rounded-full gap-0.5"
          style={{ height: 4, background: "rgba(255, 255, 255, 0.05)" }}
        >
          {shortPct > 0 && (
            <div style={{ width: `${shortPct.toFixed(1)}%`, background: "var(--v2-down)", opacity: 0.85 }} />
          )}
          {longPct > 0 && (
            <div style={{ width: `${longPct.toFixed(1)}%`, background: "var(--v2-up)", opacity: 0.85 }} />
          )}
        </div>
        <span className="shrink-0 whitespace-nowrap" style={{ color: "var(--v2-up)" }}>
          多 <span className="v2-num">{Math.round(longPct)}%</span>
        </span>
        {totalUpl !== null && (
          <span
            className="font-semibold shrink-0 whitespace-nowrap ml-1"
            style={{ color: totalUpl >= 0 ? "var(--v2-up)" : "var(--v2-down)" }}
          >
            浮盈 <span className="v2-num">{masked ? "••••" : fmtUsdt(totalUpl, { sign: true, digits: 0 })}</span>
          </span>
        )}
      </div>
    </div>
  );
}

/**
 * 視圖 4：策略 × 幣種 交叉曝險矩陣（sPortfolio / 對沖基金 PM 台）
 */
export function CrossExposureMatrixView({
  matrix,
  masked = false,
  onSelectBot,
}: {
  matrix: CrossMatrixData;
  masked?: boolean;
  onSelectBot: (strategyId: string) => void;
}) {
  if (matrix.rows.length === 0 || matrix.bots.length === 0) {
    return <p className="text-t2 text-muted-foreground text-center py-6">目前無策略持倉交叉曝險</p>;
  }

  return (
    <div data-testid="v2-allocation-matrix" className="w-full flex-1 min-h-0 flex flex-col justify-between gap-2">
      <div className="my-auto w-full overflow-x-auto">
        <table className="w-full border-separate" style={{ borderSpacing: "3px" }}>
          <thead>
            <tr className="text-t1 text-muted-foreground">
              <th className="text-left font-medium pb-1 pl-0.5">幣種</th>
              {matrix.bots.map((b) => (
                <th key={b.strategyId} className="text-center font-medium pb-1 px-1">
                  <button
                    type="button"
                    onClick={() => onSelectBot(b.strategyId)}
                    className="hover:text-foreground transition-colors cursor-pointer truncate max-w-[68px]"
                  >
                    {b.shortLabel}
                  </button>
                </th>
              ))}
              <th className="text-right font-medium pb-1 pr-0.5 whitespace-nowrap">
                合計{matrix.capPct !== null ? ` / ${matrix.capPct.toFixed(0)}%` : ""}
              </th>
            </tr>
          </thead>
          <tbody>
            {matrix.rows.slice(0, 6).map((row) => (
              <tr key={row.coin}>
                <td className="text-t2 font-semibold text-foreground pl-0.5 py-1 whitespace-nowrap">
                  {row.coin}
                </td>
                {row.cells.map((cell) => {
                  const pct = cell.signedEqPct;
                  const hasVal = Math.abs(cell.signedNotional) > 0;
                  let bg = "rgba(255, 255, 255, 0.018)";
                  let fg = "var(--v2-dim)";
                  if (hasVal) {
                    const absP = Math.abs(pct ?? 0);
                    const alpha = Math.min(0.24, Math.max(0.1, absP * 0.014));
                    if (cell.signedNotional > 0) {
                      bg = `rgba(36, 201, 139, ${alpha.toFixed(2)})`;
                      fg = "var(--v2-up)";
                    } else {
                      bg = `rgba(240, 90, 103, ${alpha.toFixed(2)})`;
                      fg = "var(--v2-down)";
                    }
                  }
                  const txt = !hasVal
                    ? "—"
                    : pct !== null
                    ? `${pct > 0 ? "+" : ""}${pct.toFixed(1)}%`
                    : masked
                    ? "••••"
                    : fmtUsdt(cell.signedNotional, { sign: true, digits: 0 }) ?? "—";
                  return (
                    <td
                      key={cell.strategyId}
                      className="v2-num rounded text-center text-t1 font-semibold px-1 py-1.5 whitespace-nowrap"
                      style={{ background: bg, color: fg }}
                    >
                      {txt}
                    </td>
                  );
                })}
                <td
                  className="v2-num rounded text-right text-t1 font-semibold px-1.5 py-1.5 whitespace-nowrap"
                  style={
                    row.overLimit
                      ? {
                          background: "rgba(235, 176, 82, 0.14)",
                          border: "1px solid rgba(235, 176, 82, 0.4)",
                          color: "var(--v2-warn)",
                        }
                      : {
                          background: "rgba(255, 255, 255, 0.028)",
                          color:
                            row.totalSignedNotional > 0
                              ? "var(--v2-up)"
                              : row.totalSignedNotional < 0
                              ? "var(--v2-down)"
                              : "var(--v2-muted)",
                        }
                  }
                >
                  {row.totalSignedEqPct !== null
                    ? `${row.totalSignedEqPct > 0 ? "+" : ""}${row.totalSignedEqPct.toFixed(1)}%${
                        row.overLimit ? " ▲" : ""
                      }`
                    : masked
                    ? "••••"
                    : fmtUsdt(row.totalSignedNotional, { sign: true, digits: 0 }) ?? "—"}
                </td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr className="text-t1 text-muted-foreground">
              <td className="pt-1.5 pl-0.5" style={{ borderTop: "1px solid rgba(255,255,255,0.06)" }}>
                淨向 / 額度
              </td>
              {matrix.bots.map((b) => (
                <td
                  key={b.strategyId}
                  className="pt-1.5 text-center leading-tight"
                  style={{ borderTop: "1px solid rgba(255,255,255,0.06)" }}
                >
                  {b.rowState === "active" ? (
                    <>
                      <div
                        className="v2-num"
                        style={{ color: b.netNotional >= 0 ? "var(--v2-up)" : "var(--v2-down)" }}
                      >
                        {b.netEqPct !== null
                          ? `${b.netEqPct >= 0 ? "+" : ""}${b.netEqPct.toFixed(0)}%`
                          : "—"}
                      </div>
                      <div className="text-muted-foreground">
                        用<span className="v2-num">{b.utilPct !== null ? `${Math.round(b.utilPct)}%` : "—"}</span>
                      </div>
                    </>
                  ) : (
                    <span className="text-muted-foreground">待機</span>
                  )}
                </td>
              ))}
              <td
                className="pt-1.5 pr-0.5 text-right leading-tight"
                style={{ borderTop: "1px solid rgba(255,255,255,0.06)" }}
              >
                {matrix.rows.some((r) => r.overLimit) ? (
                  <span style={{ color: "var(--v2-warn)" }}>
                    <span className="v2-num">{matrix.rows.filter((r) => r.overLimit).length}</span> 幣逾限
                  </span>
                ) : (
                  <span className="text-muted-foreground">合規</span>
                )}
              </td>
            </tr>
          </tfoot>
        </table>
      </div>

      {matrix.stoppedBots.length > 0 && (
        <div className="flex items-center justify-between text-t1 text-muted-foreground">
          <span>已停用：{matrix.stoppedBots.map((b) => b.shortLabel).join(" · ")}</span>
          <span>點策略名可聚焦</span>
        </div>
      )}
    </div>
  );
}

/** 供 V2AllocationCard 單一 lazy chunk 渲染非首屏預設視圖（雙向多空軸 / Treemap / 矩陣） */
export default function AllocationSecondaryViews(props: {
  view: "diverging" | "treemap" | "matrix";
  dim: "coin" | "bot" | "direction" | "matrix";
  coins: CoinExposureRow[];
  bots: BotExposureRow[];
  matrix: CrossMatrixData;
  capPct: number | null;
  longNotional: number;
  shortNotional: number;
  masked?: boolean;
  activeId: string | null;
  onHover: (id: string | null) => void;
  onSelect: (id: string, strategyId?: string) => void;
}) {
  if (props.view === "diverging") {
    return (
      <DivergingExposureView
        coins={props.coins}
        capPct={props.capPct}
        longNotional={props.longNotional}
        shortNotional={props.shortNotional}
        masked={props.masked}
        activeId={props.activeId}
        onHover={props.onHover}
        onSelect={(id) => props.onSelect(id)}
      />
    );
  }
  if (props.view === "treemap") {
    return (
      <TreemapExposureView
        mode={props.dim === "bot" ? "bot" : "coin"}
        coins={props.coins}
        bots={props.bots}
        longNotional={props.longNotional}
        shortNotional={props.shortNotional}
        masked={props.masked}
        activeId={props.activeId}
        onHover={props.onHover}
        onSelect={props.onSelect}
      />
    );
  }
  return (
    <CrossExposureMatrixView
      matrix={props.matrix}
      masked={props.masked}
      onSelectBot={(strategyId) => props.onSelect(strategyId, strategyId)}
    />
  );
}
