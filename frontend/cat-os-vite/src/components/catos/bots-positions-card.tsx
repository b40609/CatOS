import { positionValueUsdt } from "@/lib/format";
import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { ArrowUpRight, ChevronDown, ChevronRight } from "lucide-react";
import { cn } from "@/lib/utils";
import { CardHeaderTitle } from "./card-header-title";
import { CardHeaderTabs } from "./card-header-tabs";
import { V2Tooltip } from "@/v2/components/V2Tooltip";
import {
  ACCOUNT_SOURCE_LABEL,
  BOT_STATE_LABEL,
  RISK_STATUS_META,
  useBotControls,
} from "./v0-bot-table";
import { useCatStore } from "@/state/catStore";
import { useInspectorStore } from "@/state/inspectorStore";
import { StateAdapter } from "@/state/stateAdapter";
import { ACTIVE_STATES, type BotViewDTO, type PositionDTO } from "@/contracts";
import { formatDecimal, formatRatioPct, formatTimeframe, shortId, signOf, toPlotNumber, toneOf } from "@/lib/format";
import { useRouter } from "@/lib/router";
import { usePortfolioDashboard } from "@/state/dashboardData";
import { PortfolioBotsPositionsCard } from "./portfolio-bots-positions";

export type BotsPositionsFilter = "all" | "open" | "orders";

interface BotsPositionsCardProps {
  className?: string;
  showHeader?: boolean;
}


function shortTimeframe(ms: number | null | undefined): string {
  if (ms === 86_400_000) return "1D";
  return formatTimeframe(ms);
}

function settlementLabel(settlement: string | undefined): string {
  if (!settlement) return "不適用";
  if (settlement === "cross_net_mode") return "cross + net_mode";
  return settlement;
}

/**
 * 策略實例與持倉合一卡片 (4A 定案 · 比例驅動全形態自適應)
 * - 窄卡 (< 480px)：自動切換為卡片堆疊清單態（免橫捲、不切字，點擊一樣展開 6 格詳情）
 * - 標準／寬卡：依容器實測寬度階梯解鎖欄位（風控/P6 → 均價/標記 → 微型走勢線）
 * - 扁卡 (< 210px)：自動收緊列高與底欄
 */
export function BotsPositionsCard(props: BotsPositionsCardProps) {
  // 總覽包了 PortfolioDashboardProvider：讀四大策略帳本；其他地方沿用 local-sim
  const pf = usePortfolioDashboard();
  return pf ? <PortfolioBotsPositionsCard pf={pf} {...props} /> : <LocalSimBotsPositionsCard {...props} />;
}

function LocalSimBotsPositionsCard({ className, showHeader = true }: BotsPositionsCardProps) {
  const bots = useCatStore((s) => s.bots);
  const positions = useCatStore((s) => s.positions);
  const risk = useCatStore((s) => s.risk);
  const summary = useCatStore((s) => s.summary);
  const events = useCatStore((s) => s.events);
  const connection = useCatStore((s) => s.connection);
  const { selectedBotId, selectBot } = useInspectorStore();
  const { navigate } = useRouter();
  const controls = useBotControls();

  const [filter, setFilter] = useState<BotsPositionsFilter>("all");
  /** undefined：使用者未手動切換，預設展開首列詳情（2026-11-25 定案）；null：全部收合 */
  const [expandedId, setExpandedId] = useState<string | null | undefined>(undefined);
  const cardRef = useRef<HTMLDivElement>(null);
  const [dims, setDims] = useState({ width: 760, height: 280 });

  useEffect(() => {
    const el = cardRef.current;
    if (!el) return;
    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        setDims({ width: entry.contentRect.width, height: entry.contentRect.height });
      }
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const isCardMode = dims.width < 480;
  const isFlat = dims.height < 210;
  const showRiskCol = dims.width >= 580;
  const showPriceCol = dims.width >= 740;
  const showSpark = dims.width >= 860;
  const colSpan = 4 + (showPriceCol ? 1 : 0) + (showRiskCol ? 1 : 0);

  const posByBot = useMemo(() => {
    const map = new Map<string, PositionDTO>();
    for (const p of positions) map.set(p.bot_id, p);
    return map;
  }, [positions]);

  const isOpenPos = (bot: BotViewDTO): boolean => {
    const p = posByBot.get(bot.bot_id);
    const val = p ? p.position : bot.position;
    if (!val) return false;
    const s = signOf(val);
    return s === "positive" || s === "negative";
  };

  const openCount = bots.filter(isOpenPos).length;
  const rows = filter === "open" ? bots.filter(isOpenPos) : bots;
  const activeExpandedId = expandedId === undefined ? rows[0]?.bot_id ?? null : expandedId;
  const toggleExpanded = (botId: string) => {
    setExpandedId(activeExpandedId === botId ? null : botId);
  };

  const sparkFor = useMemo(() => {
    const cache = new Map<string, { path: string; isGain: boolean }>();
    return (bot: BotViewDTO) => {
      const key = bot.current_run_id ?? "none";
      const cached = cache.get(key);
      if (cached) return cached;
      const pts = StateAdapter.equityCurve(events, bot.current_run_id)
        .map((p) => toPlotNumber(p.equity))
        .filter((v) => !Number.isNaN(v));
      if (pts.length < 2) {
        const empty = { path: "", isGain: true };
        cache.set(key, empty);
        return empty;
      }
      const lo = Math.min(...pts);
      const hi = Math.max(...pts);
      const span = hi - lo || 1;
      const w = 48;
      const h = 16;
      const n = pts.length;
      let d = "";
      pts.forEach((pt, k) => {
        const x = (k / (n - 1)) * w;
        const y = 2 + ((hi - pt) / span) * (h - 4);
        d += `${k === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
      });
      const value = { path: d, isGain: pts[pts.length - 1] >= pts[0] };
      cache.set(key, value);
      return value;
    };
  }, [events]);

  const emptyText =
    connection.status === "mode_not_open" ? "此模式未開放（demo/live 不在 v1 範圍）"
    : connection.status === "unavailable" ? `模擬服務不可用：${connection.detail ?? "unknown"}`
    : connection.status === "error" ? `無法連線：${connection.detail ?? "network_error"}`
    : bots.length === 0 ? "等待模擬服務…"
    : filter === "open" ? "目前無未平倉部位"
    : "無符合條件的實例";

  const renderExpandedGrid = (bot: BotViewDTO, hasPos: boolean, avgPx: string | null, markPx: string | null, botRisk: typeof risk) => (
    <div className={cn("grid gap-2 font-mono text-t1", isCardMode ? "grid-cols-2" : "grid-cols-3 lg:grid-cols-6")}>
      <div>
        <span className="text-muted-foreground block font-sans">均價 / 標記價</span>
        <span className="text-foreground font-semibold tabular-nums">
          {hasPos ? formatDecimal(avgPx, { prefix: "$" }) : "空手"} / {formatDecimal(markPx, { prefix: "$" })}
        </span>
      </div>
      <div>
        <span className="text-muted-foreground block font-sans">已實現 PnL</span>
        <span className={cn("font-semibold tabular-nums", toneOf(bot.realized_pnl))}>
          {formatDecimal(bot.realized_pnl, { sign: true, prefix: "$" })}
        </span>
      </div>
      <div>
        <span className="text-muted-foreground block font-sans">手續費累計</span>
        <span className="text-rose-400 font-semibold tabular-nums">
          {formatDecimal(bot.fees, { prefix: "$", digits: 4 })}
        </span>
      </div>
      <div>
        <span className="text-muted-foreground block font-sans">風控期間損益</span>
        <span className={cn("font-semibold tabular-nums", toneOf(botRisk?.derived.period_pnl))}>
          {botRisk
            ? `${formatDecimal(botRisk.derived.period_pnl, { sign: true, prefix: "$" })} (${formatRatioPct(botRisk.derived.period_pnl_ratio)})`
            : "不適用"}
        </span>
      </div>
      <div>
        <span className="text-muted-foreground block font-sans">資金費 / 強平墊</span>
        <span className="text-muted-foreground">合成 funding=0 · 無模型</span>
      </div>
      <div>
        <span className="text-muted-foreground block font-sans">帳戶來源 / run</span>
        <span className="text-foreground">
          {bot.account_source ? ACCOUNT_SOURCE_LABEL[bot.account_source] : "無觀測"} · {shortId(bot.current_run_id)}
        </span>
      </div>
    </div>
  );

  return (
    <div ref={cardRef} className={cn("flex flex-col h-full w-full select-none overflow-hidden bg-surface", className)}>
      {showHeader && (
        <div className="flex items-center justify-between px-4 h-10 border-b border-white/[0.06] shrink-0 gap-2">
          <CardHeaderTitle
            cardId="bots"
            title="Bot策略持倉"
            subtext={
              dims.width >= 390 ? (
                <span className="text-t1 font-mono text-muted-foreground leading-none tabular-nums">
                  {openCount}/{bots.length} 持倉
                </span>
              ) : undefined
            }
          />
          <CardHeaderTabs<BotsPositionsFilter>
            items={[
              { id: "all", label: dims.width < 360 ? "全" : "全部", count: bots.length },
              { id: "open", label: dims.width < 360 ? "倉" : "持倉中", count: openCount },
              { id: "orders", label: dims.width < 360 ? "掛" : "掛單", count: 0 },
            ]}
            value={filter}
            onChange={setFilter}
          />
        </div>
      )}

      <div className="flex-1 min-h-0 flex flex-col overflow-hidden">
        <div className="flex-1 min-h-0 overflow-y-auto overflow-x-hidden custom-scrollbar">
          {filter === "orders" ? (
            <div className="h-full flex flex-col items-center justify-center py-6 text-center text-muted-foreground px-4 font-sans">
              <span className="text-t3 font-medium text-foreground/85">v1 沒有在途掛單</span>
              <span className="text-t2 text-muted-foreground/75 mt-1">已收盤 K 線市價執行，無掛單簿</span>
            </div>
          ) : isCardMode ? (
            /* 窄卡直式堆疊清單態 (< 480px)：免橫捲、完整不切邊 */
            rows.length === 0 ? (
              <div className="py-8 text-center text-muted-foreground font-sans text-t3">{emptyText}</div>
            ) : (
              <div className="divide-y divide-white/[0.05]">
                {rows.map((bot) => {
                  const pos = posByBot.get(bot.bot_id) ?? null;
                  const posVal = pos?.position ?? bot.position;
                  const posSign = signOf(posVal);
                  const hasPos = posSign === "positive" || posSign === "negative";
                  const isShort = posSign === "negative";
                  const isActive = ACTIVE_STATES.has(bot.state);
                  const isExpanded = activeExpandedId === bot.bot_id;
                  const botRisk = risk && risk.bot_id === bot.bot_id ? risk : null;
                  const avgPx = pos?.average_entry ?? bot.average_entry;
                  const markPx = pos?.mark ?? bot.mark;
                  const unrealized = pos?.unrealized_pnl ?? bot.unrealized_pnl;
                  const notional = pos?.notional ?? null;
                  const shortInst = (bot.inst_id ?? "不適用").replace("-USDT-SWAP", "");
                  const busyKey = controls.busy;

                  return (
                    <div key={bot.bot_id} className={cn("transition-colors", isExpanded && "bg-white/[0.025]")}>
                      <div
                        onClick={() => {
                          selectBot(bot.bot_id);
                          toggleExpanded(bot.bot_id);
                        }}
                        className="px-3.5 py-2.5 cursor-pointer hover:bg-white/[0.03] flex flex-col gap-1.5"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex items-center gap-1.5 min-w-0">
                            {isExpanded ? <ChevronDown className="size-3.5 text-primary shrink-0" /> : <ChevronRight className="size-3.5 text-muted-foreground/60 shrink-0" />}
                            <span className={cn("size-1.5 rounded-full shrink-0", isActive ? "bg-up" : "bg-muted-foreground/50")} />
                            <span className="text-t4 font-semibold font-mono text-foreground truncate">{bot.bot_id}</span>
                            <span className="text-t1 font-mono text-primary font-medium shrink-0">{shortInst}</span>
                            <span className="text-t1 font-mono text-muted-foreground shrink-0">{shortTimeframe(bot.timeframe_ms)}</span>
                          </div>
                          <span className={cn("text-t4 font-semibold font-mono tabular-nums shrink-0", toneOf(unrealized))}>
                            {formatDecimal(unrealized, { sign: true, prefix: "$" })}
                          </span>
                        </div>

                        <div className="flex items-center justify-between gap-2 pl-5">
                          <div className="flex items-center gap-2 min-w-0 text-t1">
                            {hasPos && posVal ? (
                              <>
                                <span className={cn(
                                  "px-2 py-0.5 rounded-full font-mono font-semibold leading-none whitespace-nowrap",
                                  isShort ? "bg-down/14 text-down" : "bg-up/14 text-up"
                                )}>
                                  {isShort ? "Short" : "Long"}
                                </span>
                                <span className="font-mono text-muted-foreground truncate tabular-nums">
                                  {positionValueUsdt(notional)}
                                </span>
                                <span className="text-muted-foreground whitespace-nowrap">{pos?.verified ? "已對帳" : "未對帳"}</span>
                              </>
                            ) : (
                              <span className="text-muted-foreground truncate font-sans">{posSign === "zero" ? "空手" : "尚無持倉資料"} · {bot.strategy_name}</span>
                            )}
                          </div>

                          <div className="flex items-center gap-1 shrink-0">
                            {isActive ? (
                              <button
                                type="button"
                                disabled={!controls.canStop || busyKey !== null}
                                onClick={(e) => { e.stopPropagation(); void controls.stop(bot); }}
                                className="px-2 py-1 rounded-lg text-t1 font-sans font-medium bg-white/[0.05] text-muted-foreground hover:bg-white/[0.1] hover:text-foreground disabled:opacity-40 cursor-pointer transition-colors"
                              >
                                暫停
                              </button>
                            ) : (
                              <button
                                type="button"
                                disabled={!controls.canStart || busyKey !== null}
                                onClick={(e) => { e.stopPropagation(); void controls.start(bot); }}
                                className="px-2 py-1 rounded-lg text-t1 font-sans font-medium bg-up/14 text-up hover:bg-up/22 disabled:opacity-40 cursor-pointer transition-colors"
                              >
                                恢復
                              </button>
                            )}
                            <button
                              type="button"
                              onClick={(e) => { e.stopPropagation(); selectBot(bot.bot_id); navigate("/bots"); }}
                              className="px-2 py-1 rounded-lg text-t1 font-sans font-medium bg-white/[0.05] text-foreground/85 hover:bg-primary hover:text-primary-foreground inline-flex items-center gap-0.5 cursor-pointer transition-colors"
                            >
                              詳情<ArrowUpRight className="size-3" />
                            </button>
                          </div>
                        </div>
                      </div>

                      {isExpanded && (
                        <div className="px-4 py-2.5 bg-white/[0.02] border-t border-white/[0.05]">
                          {renderExpandedGrid(bot, hasPos, avgPx, markPx, botRisk)}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )
          ) : (
            /* 寬表模式 (>= 480px)：去灰底與硬框線、無襯線表頭、舒展行高 */
            <table className="w-full text-left border-collapse">
              <thead className="border-b border-white/[0.06] bg-surface/95 text-t1 font-sans text-muted-foreground/85 sticky top-0 z-10 backdrop-blur-sm">
                <tr>
                  <th className="py-2 pl-4 pr-2 font-medium whitespace-nowrap">實例 / 標的</th>
                  <th className="px-2 font-medium whitespace-nowrap">持倉 / 價值</th>
                  {showPriceCol && <th className="px-2 text-right font-medium whitespace-nowrap">均價 / 標記</th>}
                  <th className="px-2 text-right font-medium whitespace-nowrap">未實現 PnL / 權益</th>
                  {showRiskCol && <th className="px-2 text-right font-medium whitespace-nowrap">風控 / 保底</th>}
                  <th className="py-2 pr-4 pl-2 text-right font-medium whitespace-nowrap">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/[0.05] text-xs">
                {rows.length === 0 ? (
                  <tr>
                    <td colSpan={colSpan} className="py-8 text-center text-muted-foreground font-sans text-t3">
                      {emptyText}
                    </td>
                  </tr>
                ) : (
                  rows.map((bot) => {
                    const pos = posByBot.get(bot.bot_id) ?? null;
                    const posVal = pos?.position ?? bot.position;
                    const posSign = signOf(posVal);
                    const hasPos = posSign === "positive" || posSign === "negative";
                    const isShort = posSign === "negative";
                    const isActive = ACTIVE_STATES.has(bot.state);
                    const isSelected = selectedBotId === bot.bot_id;
                    const isExpanded = activeExpandedId === bot.bot_id;
                    const botRisk = risk && risk.bot_id === bot.bot_id ? risk : null;
                    const statusMeta = botRisk ? RISK_STATUS_META[botRisk.derived.status] : null;
                    const spark = sparkFor(bot);
                    const avgPx = pos?.average_entry ?? bot.average_entry;
                    const markPx = pos?.mark ?? bot.mark;
                    const unrealized = pos?.unrealized_pnl ?? bot.unrealized_pnl;
                    const notional = pos?.notional ?? null;
                    const busyKey = controls.busy;
                    const shortInst = (bot.inst_id ?? "不適用").replace("-USDT-SWAP", "");
                    const rowPy = isFlat ? "py-2" : "py-3";

                    return (
                      <Fragment key={bot.bot_id}>
                        <tr
                          onClick={() => {
                            selectBot(bot.bot_id);
                            toggleExpanded(bot.bot_id);
                          }}
                          className={cn(
                            "hover:bg-white/[0.03] transition-colors group cursor-pointer",
                            (isSelected || isExpanded) && "bg-white/[0.035]",
                            !isActive && "opacity-80"
                          )}
                          title="點擊展開均價、手續費、資金費率與交易所風控詳情"
                        >
                          <td className={cn(rowPy, "pl-4 pr-2 max-w-[230px]")}>
                            <div className="flex items-center gap-2 min-w-0">
                              <span className="text-muted-foreground/55 shrink-0">
                                {isExpanded ? <ChevronDown className="size-3.5 text-primary" /> : <ChevronRight className="size-3.5" />}
                              </span>
                              <span
                                className={cn(
                                  "size-1.5 rounded-full shrink-0",
                                  isActive
                                    ? "bg-up"
                                    : bot.state === "failed" || bot.state === "recovery_required"
                                    ? "bg-down"
                                    : "bg-muted-foreground/50"
                                )}
                              />
                              <div className="flex flex-col min-w-0">
                                <div className="flex items-center gap-1.5 min-w-0">
                                  <span className="text-t4 font-semibold font-mono text-foreground leading-tight group-hover:text-primary transition-colors whitespace-nowrap">
                                    {bot.bot_id}
                                  </span>
                                  <span className="text-t1 font-sans text-muted-foreground whitespace-nowrap">
                                    {shortTimeframe(bot.timeframe_ms)} · {BOT_STATE_LABEL[bot.state] ?? bot.state}
                                  </span>
                                </div>
                                <div className="text-t1 text-muted-foreground leading-tight truncate mt-0.5">
                                  <span className="text-primary/90 font-mono font-medium">{shortInst}</span>
                                  <span className="mx-1 opacity-40">·</span>
                                  <span className="font-sans">{bot.strategy_name}</span>
                                </div>
                              </div>
                            </div>
                          </td>

                          <td className={cn("px-2", rowPy)}>
                            {hasPos && posVal ? (
                              <div className="flex flex-col">
                                <div className="flex items-center gap-1.5">
                                  <span
                                    className={cn(
                                      "px-2 py-0.5 rounded-full text-t1 font-mono font-semibold inline-flex items-center leading-none whitespace-nowrap",
                                      isShort
                                        ? "bg-down/14 text-down"
                                        : "bg-up/14 text-up"
                                    )}
                                  >
                                    {isShort ? "Short" : "Long"}
                                  </span>
                                  <span className={cn("text-t1 font-sans whitespace-nowrap", pos?.verified ? "text-muted-foreground" : "text-warn")}>
                                    {pos?.verified ? "已對帳" : "未對帳"}
                                  </span>
                                </div>
                                <span className="text-t1 font-mono text-muted-foreground leading-tight mt-1 whitespace-nowrap tabular-nums">
                                  持倉價值 {positionValueUsdt(notional)}
                                </span>
                              </div>
                            ) : (
                              <div className="flex flex-col">
                                <span className="px-2 py-0.5 rounded-full bg-white/[0.06] text-t1 font-sans text-muted-foreground leading-none w-fit">
                                  {posSign === "zero" ? "空手" : "尚無持倉資料"}
                                </span>
                                <V2Tooltip
                                  label={bot.last_reason ?? ""}
                                  disabled={!bot.last_reason}
                                  side="top"
                                >
                                  <span className="text-t1 text-muted-foreground/75 mt-1 truncate max-w-[170px] font-sans">
                                    {bot.last_reason ?? "等待訊號"}
                                  </span>
                                </V2Tooltip>
                              </div>
                            )}
                          </td>

                          {showPriceCol && (
                            <td className={cn("px-2 text-right font-mono whitespace-nowrap tabular-nums", rowPy)}>
                              <div className="flex flex-col items-end">
                                <span className="text-t3 font-medium text-foreground leading-tight">
                                  {hasPos ? formatDecimal(avgPx, { prefix: "$" }) : "空手"}
                                </span>
                                <span className="text-t1 text-muted-foreground leading-tight mt-0.5">
                                  {formatDecimal(markPx, { prefix: "$" })}
                                </span>
                              </div>
                            </td>
                          )}

                          <td className={cn("px-2 text-right font-mono whitespace-nowrap tabular-nums", rowPy)}>
                            <div className="flex flex-col items-end">
                              <span className={cn("text-t4 font-semibold leading-tight", toneOf(unrealized))}>
                                {formatDecimal(unrealized, { sign: true, prefix: "$" })}
                              </span>
                              <span className="text-t1 text-muted-foreground leading-tight mt-0.5">
                                {formatDecimal(bot.equity, { prefix: "$" }, "未啟動")}
                              </span>
                            </div>
                          </td>

                          {showRiskCol && (
                            <td className={cn("px-2 text-right whitespace-nowrap", rowPy)}>
                              <div className="flex flex-col items-end gap-0.5">
                                {statusMeta ? (
                                  <span className={cn("px-2 py-0.5 rounded-full text-t1 font-medium leading-none whitespace-nowrap border-0", statusMeta.className)}>
                                    {statusMeta.label}
                                    {botRisk?.derived.effective_leverage
                                      ? ` ${formatDecimal(botRisk.derived.effective_leverage, { digits: 2 })}x`
                                      : ""}
                                  </span>
                                ) : hasPos ? (
                                  <span className="px-2 py-0.5 rounded-full bg-up/12 text-up text-t1 font-medium leading-none whitespace-nowrap">
                                    持倉中
                                  </span>
                                ) : (
                                  <span className="text-t2 font-sans text-muted-foreground">待命</span>
                                )}
                                <span className="text-t1 font-mono text-muted-foreground/80 whitespace-nowrap tabular-nums">
                                  {hasPos ? "P6 未配置" : "無部位"}
                                </span>
                              </div>
                            </td>
                          )}

                          <td className={cn("pr-4 pl-2 text-right whitespace-nowrap", rowPy)}>
                            <div className="flex items-center justify-end gap-1.5">
                              {showSpark && spark.path && (
                                <svg width={48} height={16} className="overflow-visible shrink-0 mr-1">
                                  <path
                                    d={spark.path}
                                    fill="none"
                                    stroke={spark.isGain ? "var(--primary)" : "var(--down)"}
                                    strokeWidth={1.6}
                                    strokeLinecap="round"
                                    strokeLinejoin="round"
                                  />
                                </svg>
                              )}
                              {isActive ? (
                                <button
                                  type="button"
                                  disabled={!controls.canStop || busyKey !== null}
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    void controls.stop(bot);
                                  }}
                                  title={controls.canStop ? "完成當前事件後停止此 run" : "目前不可停止"}
                                  className="px-2.5 py-1 rounded-lg text-t2 font-sans font-medium bg-white/[0.05] text-muted-foreground hover:text-foreground hover:bg-white/[0.11] transition-colors cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed whitespace-nowrap"
                                >
                                  {busyKey === `stop:${bot.bot_id}` ? "送出中" : "暫停"}
                                </button>
                              ) : (
                                <button
                                  type="button"
                                  disabled={!controls.canStart || busyKey !== null}
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    void controls.start(bot);
                                  }}
                                  title={controls.canStart ? "以固定模板啟動新 run" : "目前不可啟動"}
                                  className="px-2.5 py-1 rounded-lg text-t2 font-sans font-medium bg-up/14 text-up hover:bg-up/22 transition-colors cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed whitespace-nowrap"
                                >
                                  {busyKey === `start:${bot.bot_id}` ? "送出中" : "恢復"}
                                </button>
                              )}
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  selectBot(bot.bot_id);
                                  navigate("/bots");
                                }}
                                title="開啟實例監控頁"
                                className="px-2.5 py-1 rounded-lg text-t2 font-sans font-medium bg-white/[0.05] text-foreground/85 hover:bg-primary hover:text-primary-foreground transition-colors cursor-pointer inline-flex items-center gap-0.5 whitespace-nowrap"
                              >
                                <span>詳情</span>
                                <ArrowUpRight className="size-3" />
                              </button>
                            </div>
                          </td>
                        </tr>

                        {isExpanded && (
                          <tr className="bg-white/[0.02]">
                            <td colSpan={colSpan} className="px-5 py-3 border-b border-white/[0.05]">
                              {renderExpandedGrid(bot, hasPos, avgPx, markPx, botRisk)}
                            </td>
                          </tr>
                        )}
                      </Fragment>
                    );
                  })
                )}
              </tbody>
            </table>
          )}
        </div>

        {controls.error && (
          <div className="px-4 py-1.5 text-t1 font-sans text-down border-t border-white/[0.06] shrink-0">
            命令失敗：{controls.error}
          </div>
        )}

        {/* 底部狀態列（極簡無框留白） */}
        <div className="px-4 py-2 border-t border-white/[0.06] flex items-center justify-between gap-2 text-t1 font-sans text-muted-foreground/85 shrink-0 flex-wrap">
          <div className="flex items-center gap-2.5">
            <span>持倉 <strong className="font-mono text-foreground font-semibold">{openCount}</strong></span>
            {dims.width >= 380 && (
              <>
                <span className="opacity-35">·</span>
                <span>結算 <strong className="font-mono text-foreground/90 font-medium">{settlementLabel(summary?.invariants.settlement)}</strong></span>
              </>
            )}
            {dims.width >= 680 && (
              <>
                <span className="opacity-35">·</span>
                <span className="text-muted-foreground/70">點擊任一列展開風控明細</span>
              </>
            )}
          </div>
          <span className="text-muted-foreground/75">平倉出口 v1 未接線</span>
        </div>
      </div>
    </div>
  );
}
