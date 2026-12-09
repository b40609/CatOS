import { fmtUsdt } from "@/lib/portfolio-dashboard";
import { V2Tooltip } from "@/v2/components/V2Tooltip";
import type { AllocationIdleMode } from "@/v2/lib/allocation-style";

export interface CoinExposureRow {
  id: string;
  coin: string;
  side: "long" | "short";
  notional: number;
  signedNotional: number;
  eqPct: number | null;
  signedEqPct: number | null;
  sharePct: number;
  uplUsdt: number | null;
  uplRatio: number | null;
  nearLimit: boolean;
  overLimit: boolean;
  color: string;
}

export interface BotLegExposure {
  instId: string;
  coin: string;
  side: "long" | "short";
  notional: number;
  signedNotional: number;
}

export interface BotExposureRow {
  strategyId: string;
  label: string;
  shortLabel: string;
  state: "running" | "paused" | "stopped";
  rowState: "active" | "idle" | "stopped";
  allocPct: number;
  multiplier: number;
  notional: number;
  capNotional: number | null;
  utilPct: number | null;
  netNotional: number;
  netEqPct: number | null;
  sharePct: number;
  legs: BotLegExposure[];
  color: string;
}

export interface CrossMatrixData {
  bots: BotExposureRow[];
  stoppedBots: BotExposureRow[];
  rows: Array<{
    coin: string;
    cells: Array<{ strategyId: string; signedEqPct: number | null; signedNotional: number }>;
    totalSignedEqPct: number | null;
    totalSignedNotional: number;
    overLimit: boolean;
    nearLimit: boolean;
  }>;
  capPct: number | null;
}

/** 方向純文字色（不掛彩底藥丸，維持瑞士私行低飽和克制，同時隨紅漲綠跌主題同步切換） */
function sideColorVar(side: "long" | "short"): string {
  return side === "long" ? "var(--v2-up)" : "var(--v2-down)";
}

/**
 * 視圖 1：風控子彈儀錶列（Stephen Few Bullet Graph）
 * - 幣種模式：三段暗灰背景帶（安全 / 注意 / 警戒）＋ 銳利單幣硬上限靶線
 * - Bot 模式：靶線為 100% 策略核定額度（配比 × 槓桿），無持倉策略依定案收至待機列
 */
export function BulletExposureView({
  mode,
  coins,
  bots,
  capPct,
  idleMode,
  isCompact,
  masked = false,
  activeId,
  onHover,
  onSelect,
}: {
  mode: "coin" | "bot";
  coins: CoinExposureRow[];
  bots: BotExposureRow[];
  capPct: number | null;
  idleMode: AllocationIdleMode;
  isCompact: boolean;
  masked?: boolean;
  activeId: string | null;
  onHover: (id: string | null) => void;
  onSelect: (id: string, strategyId?: string) => void;
}) {
  if (mode === "coin") {
    if (coins.length === 0) {
      return <p className="text-t2 text-muted-foreground text-center py-6">目前無持倉曝險</p>;
    }
    const effectiveCap = capPct !== null && capPct > 0 ? capPct : null;
    const maxVal = Math.max(
      ...coins.map((c) => (effectiveCap ? c.eqPct ?? 0 : c.sharePct)),
      effectiveCap ? effectiveCap * 1.25 : 100
    );
    const axisMax = effectiveCap ? Math.max(effectiveCap * 1.25, maxVal * 1.06) : 100;
    const capPos = effectiveCap ? Math.min(94, (effectiveCap / axisMax) * 100) : null;
    const z1 = capPos ? capPos * 0.6 : 55;
    const z2 = capPos ? capPos * 0.2 : 25;
    const z3 = Math.max(0, 100 - z1 - z2);
    const overCount = coins.filter((c) => c.overLimit).length;

    const stretchRows = !isCompact && coins.length <= 5;

    return (
      <div
        data-testid="v2-allocation-bullet"
        className="w-full flex-1 min-h-0 flex flex-col justify-between gap-2"
      >
        <div
          className={
            stretchRows
              ? "flex-1 flex flex-col justify-evenly gap-1"
              : isCompact
              ? "space-y-2"
              : "space-y-2.5"
          }
        >
          {coins.slice(0, 6).map((c) => {
            const metric = effectiveCap ? c.eqPct ?? 0 : c.sharePct;
            const fillW = axisMax > 0 ? Math.min(100, (metric / axisMax) * 100) : 0;
            const isActive = activeId === c.id;
            const isDimmed = Boolean(activeId && !isActive);
            const barColor = c.overLimit
              ? "var(--v2-warn)"
              : sideColorVar(c.side);
            const tip = `${c.coin} ${c.side === "long" ? "多頭" : "空頭"} · ${
              masked ? "••••" : fmtUsdt(c.notional) ?? "$0"
            }${c.eqPct !== null ? ` · 佔權益 ${c.eqPct.toFixed(1)}%` : ""}${
              c.uplUsdt !== null ? ` · 浮盈 ${masked ? "••••" : fmtUsdt(c.uplUsdt, { sign: true }) ?? ""}` : ""
            }`;
            return (
              <V2Tooltip key={c.id} label={tip} side="top">
                <button
                  type="button"
                  onMouseEnter={() => onHover(c.id)}
                  onMouseLeave={() => onHover(null)}
                  onClick={() => onSelect(c.id)}
                  className="@container w-full text-left rounded-md px-1.5 py-1 transition-all duration-150 cursor-pointer hover:bg-white/[0.03]"
                  style={{
                    background: isActive ? "rgba(255, 255, 255, 0.05)" : undefined,
                    opacity: isDimmed ? 0.36 : 1,
                  }}
                >
                  <div className="flex items-baseline justify-between gap-2 mb-1 min-w-0">
                    <div className="flex items-baseline gap-1.5 min-w-0 overflow-hidden">
                      <span className="text-t2 font-semibold text-foreground shrink-0">{c.coin}</span>
                      <span
                        className="text-t1 font-medium shrink-0 whitespace-nowrap"
                        style={{ color: sideColorVar(c.side), opacity: 0.85 }}
                      >
                        {c.side === "long" ? "多" : "空"}
                      </span>
                      {c.overLimit && (
                        <span
                          className="text-t1 font-medium shrink-0 whitespace-nowrap"
                          style={{ color: "var(--v2-warn)" }}
                        >
                          逾上限
                        </span>
                      )}
                    </div>
                    <div className="flex items-baseline gap-1.5 shrink-0 whitespace-nowrap">
                      <span
                        className="v2-num text-t2 font-semibold"
                        style={{
                          color: c.overLimit || c.nearLimit ? "var(--v2-warn)" : "var(--v2-fg)",
                        }}
                      >
                        {c.eqPct !== null ? `${c.eqPct.toFixed(1)}%` : `${Math.round(c.sharePct)}%`}
                      </span>
                      {effectiveCap !== null && (
                        <span className="hidden @[260px]:inline v2-num text-t1 text-muted-foreground">
                          / {effectiveCap.toFixed(0)}%
                        </span>
                      )}
                      <span className="v2-num text-t1 text-muted-foreground">
                        · {masked ? "••••" : fmtUsdt(c.notional, { digits: 0 }) ?? "$0"}
                      </span>
                    </div>
                  </div>
                  <div
                    className="relative flex w-full overflow-hidden rounded-sm"
                    style={{ height: 9, background: "rgba(255, 255, 255, 0.02)" }}
                  >
                    <div style={{ width: `${z1}%`, background: "rgba(255, 255, 255, 0.025)" }} />
                    <div style={{ width: `${z2}%`, background: "rgba(255, 255, 255, 0.055)" }} />
                    <div
                      style={{
                        width: `${z3}%`,
                        background: effectiveCap ? "rgba(235, 176, 82, 0.08)" : "rgba(255, 255, 255, 0.03)",
                      }}
                    />
                    <div
                      className="absolute left-0 rounded-r-sm transition-all duration-200"
                      style={{
                        top: 2.5,
                        height: 4,
                        width: `${fillW.toFixed(1)}%`,
                        background: barColor,
                        opacity: 0.88,
                      }}
                    />
                    {capPos !== null && (
                      <div
                        aria-hidden="true"
                        className="absolute top-0 bottom-0"
                        style={{
                          left: `${capPos.toFixed(2)}%`,
                          width: 1.5,
                          background: "rgba(245, 247, 250, 0.78)",
                        }}
                      />
                    )}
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
            {effectiveCap !== null ? (
              <>
                白線＝<span className="v2-num">{effectiveCap.toFixed(0)}%</span> 單幣上限 · 灰帶＝安全 / 注意 / 紅區
              </>
            ) : (
              "上限未知 · 以持倉佔比呈現"
            )}
          </span>
          {overCount > 0 && (
            <span className="font-medium shrink-0 whitespace-nowrap" style={{ color: "var(--v2-warn)" }}>
              <span className="v2-num">{overCount}</span> 幣逾限
            </span>
          )}
        </div>
      </div>
    );
  }

  // Bot 額度利用率子彈列
  const activeBots = bots.filter((b) => b.rowState === "active");
  const inactiveBots = bots.filter((b) => b.rowState !== "active");
  const showTray = idleMode === "tray" && activeBots.length > 0 && inactiveBots.length > 0;
  const primaryBots = showTray ? activeBots : bots;
  const maxUtil = Math.max(...bots.map((b) => b.utilPct ?? 0), 115);
  const targetPos = (100 / maxUtil) * 100;

  const stretchBotRows = !isCompact && primaryBots.length <= 4;

  return (
    <div
      data-testid="v2-allocation-bullet"
      className="w-full flex-1 min-h-0 flex flex-col justify-between gap-2"
    >
      <div
        className={
          stretchBotRows
            ? "flex-1 flex flex-col justify-evenly gap-1"
            : isCompact
            ? "space-y-2"
            : "space-y-2.5"
        }
      >
        {primaryBots.map((b) => {
          const util = b.utilPct ?? 0;
          const fillW = maxUtil > 0 ? Math.min(100, (util / maxUtil) * 100) : 0;
          const isStopped = b.rowState === "stopped";
          const isIdle = b.rowState === "idle";
          const isActive = activeId === b.strategyId;
          const isDimmed = Boolean(activeId && !isActive);
          return (
            <V2Tooltip
              key={b.strategyId}
              label={`${b.label} · 實倉 ${masked ? "••••" : fmtUsdt(b.notional) ?? "$0"}${
                b.capNotional ? ` / 額度 ${masked ? "••••" : fmtUsdt(b.capNotional, { digits: 0 }) ?? ""}` : ""
              }`}
              side="top"
            >
              <button
                type="button"
                onMouseEnter={() => onHover(b.strategyId)}
                onMouseLeave={() => onHover(null)}
                onClick={() => onSelect(b.strategyId, b.strategyId)}
                className="w-full text-left rounded-md px-1.5 py-1 transition-all duration-150 cursor-pointer hover:bg-white/[0.03]"
                style={{
                  background: isActive ? "rgba(255, 255, 255, 0.05)" : undefined,
                  opacity: isDimmed ? 0.35 : isStopped ? 0.45 : isIdle ? 0.68 : 1,
                }}
              >
                <div className="flex items-baseline justify-between gap-2 mb-1">
                  <div className="flex items-baseline gap-1.5 min-w-0">
                    <span className="text-t2 font-semibold text-foreground truncate">
                      {b.shortLabel}
                    </span>
                    <span className="v2-num text-t1 text-muted-foreground shrink-0">
                      {b.allocPct.toFixed(0)}% · {b.multiplier}x
                    </span>
                    {isIdle && <span className="text-t1 text-muted-foreground">待機空倉</span>}
                    {isStopped && <span className="text-t1 text-muted-foreground">已停用</span>}
                  </div>
                  <div className="flex items-baseline gap-1.5 shrink-0 whitespace-nowrap">
                    <span
                      className="v2-num text-t2 font-semibold"
                      style={{
                        color: util >= 90 ? "var(--v2-accent)" : "var(--v2-fg)",
                      }}
                    >
                      {b.utilPct !== null ? `${Math.round(util)}%` : "—"}
                    </span>
                    <span className="v2-num text-t1 text-muted-foreground">
                      · {masked ? "••••" : fmtUsdt(b.notional, { digits: 0 }) ?? "$0"}
                    </span>
                  </div>
                </div>
                <div
                  className="relative flex w-full overflow-hidden rounded-sm"
                  style={{ height: 9, background: "rgba(255, 255, 255, 0.02)" }}
                >
                  <div style={{ width: `${targetPos * 0.6}%`, background: "rgba(255, 255, 255, 0.025)" }} />
                  <div style={{ width: `${targetPos * 0.25}%`, background: "rgba(255, 255, 255, 0.055)" }} />
                  <div style={{ flex: 1, background: "rgba(212, 178, 114, 0.075)" }} />
                  {util > 0 && (
                    <div
                      className="absolute left-0 rounded-r-sm transition-all duration-200"
                      style={{
                        top: 2.5,
                        height: 4,
                        width: `${fillW.toFixed(1)}%`,
                        background: util >= 90 ? "var(--v2-accent)" : b.color,
                        opacity: 0.9,
                      }}
                    />
                  )}
                  <div
                    aria-hidden="true"
                    className="absolute top-0 bottom-0"
                    style={{
                      left: `${Math.min(96, targetPos).toFixed(2)}%`,
                      width: 1.5,
                      background: "rgba(245, 247, 250, 0.72)",
                    }}
                  />
                </div>
              </button>
            </V2Tooltip>
          );
        })}
      </div>

      {showTray && (
        <div
          data-testid="v2-allocation-idle-tray"
          className="flex flex-wrap items-center gap-x-4 gap-y-1 pt-2 text-t1 text-muted-foreground"
          style={{ borderTop: "1px dashed rgba(255, 255, 255, 0.08)" }}
        >
          {inactiveBots.map((b) => (
            <button
              key={b.strategyId}
              type="button"
              onClick={() => onSelect(b.strategyId, b.strategyId)}
              className="inline-flex items-center gap-1.5 rounded px-1 py-0.5 hover:bg-white/[0.04] cursor-pointer"
              style={{ opacity: b.rowState === "stopped" ? 0.55 : 0.85 }}
            >
              <span
                className="size-1.5 rounded-full shrink-0"
                style={
                  b.rowState === "idle"
                    ? { border: `1.2px solid ${b.color}` }
                    : { background: "rgba(255, 255, 255, 0.25)" }
                }
              />
              <span>{b.shortLabel}</span>
              <span>{b.rowState === "idle" ? "待機空倉" : "已停用"}</span>
            </button>
          ))}
        </div>
      )}

      <div
        className="flex items-center justify-between gap-2 pt-1 text-t1 text-muted-foreground"
        style={{ borderTop: "1px solid rgba(255, 255, 255, 0.045)" }}
      >
        <span>白線＝<span className="v2-num">100%</span> 策略核定額度（配比 × 倍率）</span>
        <span className="shrink-0 whitespace-nowrap">
          <span className="v2-num">{activeBots.length}/{bots.length}</span> 持倉
        </span>
      </div>
    </div>
  );
}
