/**
 * 8888「策略實例與持倉」卡的四大策略版（2026-12-04）。
 * 版面沿用 BotsPositionsCard（同一組欄位、展開列與底欄），資料改讀 OKX 模擬盤組合帳本：
 * - 每列是一個獨立策略；操作鈕用 InstanceActions（啟用／暫停／繼續／停止），與策略中心同一套邏輯。
 * - 持倉是策略自己的帳本份額（last_qty × 標記價）；手續費與資金費不分策略，只在權益卡看帳戶合計。
 */
import React, { Fragment, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ArrowUpRight, ChevronDown, ChevronRight } from "lucide-react";
import { cn } from "@/lib/utils";
import { Link } from "@/lib/router";
import { CardHeaderTitle } from "./card-header-title";
import { CardHeaderTabs } from "./card-header-tabs";
import { InstanceActions, StatusPill } from "./instance-widgets";
import { V2Tooltip } from "@/v2/components/V2Tooltip";
import type { PortfolioDashboard } from "@/state/dashboardData";
import type { StrategyInstance } from "@/adapters/strategy-instances-adapter";
import { formatClock, formatDateTime } from "@/lib/format";
import {
  INSTANCE_STATE_LABEL,
  TEXT_NOT_FETCHED,
  fmtUsdt,
  portfolioFigures,
  strategyCapital,
  strategyLegs,
  strategyNotional,
  strategyPnlCurve,
} from "@/lib/portfolio-dashboard";

type Filter = "all" | "open" | "orders";

function sparkPath(values: number[], w = 48, h = 16): { path: string; isGain: boolean } {
  if (values.length < 2) return { path: "", isGain: true };
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const span = hi - lo || 1;
  let d = "";
  values.forEach((v, k) => {
    const x = (k / (values.length - 1)) * w;
    const y = 2 + ((hi - v) / span) * (h - 4);
    d += `${k === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
  });
  return { path: d, isGain: values[values.length - 1] >= values[0] };
}

function pnlTone(v: number | null): string {
  if (v === null) return "text-muted-foreground";
  return v > 0 ? "text-up" : v < 0 ? "text-down" : "text-foreground";
}

function nextRunLabel(inst: StrategyInstance, nextRunAt: string | null | undefined): string {
  if (inst.state === "paused") return "暫停中 · 跳過調倉";
  if (inst.state === "stopped") return inst.stop_mode === "keep" && Object.keys(inst.last_qty ?? {}).length > 0 ? "已停止 · 部位留著" : "未啟用";
  if (!nextRunAt) return "下次調倉 未排定";
  const ms = Date.parse(nextRunAt);
  return Number.isFinite(ms) ? `下次調倉 ${formatDateTime(ms)}` : "下次調倉 未排定";
}

export function PortfolioBotsPositionsCard({ pf, className, showHeader = true }: { pf: PortfolioDashboard; className?: string; showHeader?: boolean }) {
  const data = pf.data;
  const [filter, setFilter] = useState<Filter>("all");
  const [expandedId, setExpandedId] = useState<string | null | undefined>(undefined);
  const cardRef = useRef<HTMLDivElement>(null);
  const [dims, setDims] = useState({ width: 760, height: 280 });

  useEffect(() => {
    const el = cardRef.current;
    if (!el) return;
    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) setDims({ width: entry.contentRect.width, height: entry.contentRect.height });
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const isFlat = dims.height < 210;
  // 可選欄位依「實際量到的表格寬度」逐級收起（3 = 走勢線＋資金＋狀態、2 = 資金＋狀態、1 = 狀態、0 = 全收），
  // 不再用寫死的卡寬門檻：真實資料（運行中、帶倉、下次調倉時間）比空資料寬 100px 以上，寫死門檻會讓「操作」欄被切掉。
  const tableRef = useRef<HTMLTableElement>(null);
  const [colLevel, setColLevel] = useState(3);
  // 全收之後仍放不下（例如卡寬 500–620 又有帶倉資料）就改用卡片清單，不出水平捲軸
  const [cardFallback, setCardFallback] = useState(false);
  const widthBucket = Math.round(dims.width / 16);
  useLayoutEffect(() => {
    setColLevel(3);
    setCardFallback(false);
  }, [widthBucket]);
  useLayoutEffect(() => {
    const t = tableRef.current;
    const host = t?.parentElement;
    if (!t || !host || cardFallback) return;
    if (t.scrollWidth <= host.clientWidth + 1) return;
    if (colLevel > 0) setColLevel((v) => Math.max(0, v - 1));
    else setCardFallback(true);
  });
  const isCardMode = dims.width < 480 || cardFallback;
  const showRiskCol = colLevel >= 1;
  const showPriceCol = colLevel >= 2;
  const showSpark = colLevel >= 3;
  const colSpan = 4 + (showPriceCol ? 1 : 0) + (showRiskCol ? 1 : 0);
  // 展開列的明細格數依卡寬決定（不是視窗寬度的 lg:），避免窄卡硬排 6 欄把最後一欄擠出卡外
  const detailCols = dims.width >= 900 ? "grid-cols-6" : dims.width >= 600 ? "grid-cols-3" : "grid-cols-2";

  const fig = useMemo(() => (data ? portfolioFigures(data) : null), [data]);
  const marks = data?.account?.marks;
  const instances = data?.instances ?? [];
  const isOpen = (inst: StrategyInstance) => strategyLegs(inst, marks).length > 0;
  const openCount = instances.filter(isOpen).length;
  const rows = filter === "open" ? instances.filter(isOpen) : instances;
  const pendingOrders = data?.account?.pending_orders ?? [];
  const activeExpandedId = expandedId === undefined ? rows[0]?.strategy_id ?? null : expandedId;
  const toggle = (id: string) => setExpandedId(activeExpandedId === id ? null : id);
  const reload = pf.reload;

  const emptyText = pf.error
    ? `讀不到 OKX 模擬盤帳本：${pf.error}`
    : !data
    ? "讀取四大策略帳本中…"
    : filter === "open"
    ? "目前沒有策略持有部位"
    : "沒有策略";

  const renderExpanded = (inst: StrategyInstance) => {
    const legs = strategyLegs(inst, marks);
    const run = inst.last_run;
    return (
      <div className="flex flex-col gap-2.5">
        <div className={cn("grid gap-x-4 gap-y-2.5 font-mono text-t1", detailCols)}>
          <div>
            <span className="text-muted-foreground block font-sans">資金設定</span>
            <span className="text-foreground font-semibold tabular-nums">{inst.alloc_pct}% · {inst.multiplier}x</span>
          </div>
          <div>
            <span className="text-muted-foreground block font-sans">分到資金</span>
            <span className="text-foreground font-semibold tabular-nums">
              {fmtUsdt(strategyCapital(inst, fig?.equity ?? null)) ?? (inst.state === "stopped" ? "未啟用" : TEXT_NOT_FETCHED)}
            </span>
          </div>
          <div>
            <span className="text-muted-foreground block font-sans">策略損益（啟用以來）</span>
            <span className={cn("font-semibold tabular-nums", pnlTone(Number(inst.pnl_usdt)))}>
              {fmtUsdt(Number(inst.pnl_usdt), { sign: true }) ?? TEXT_NOT_FETCHED}
            </span>
          </div>
          <div>
            <span className="text-muted-foreground block font-sans">上次執行</span>
            <span className={cn("tabular-nums", run && !run.ok ? "text-warn" : "text-foreground")}>
              {run ? `${formatDateTime(Date.parse(run.ts))} · ${run.ok ? "成功" : "失敗"}` : "尚無紀錄"}
            </span>
          </div>
          <div>
            <span className="text-muted-foreground block font-sans">排程</span>
            <span className="text-foreground">{nextRunLabel(inst, data?.scheduler.next_run_at)}</span>
          </div>
          <div>
            <span className="text-muted-foreground block font-sans">手續費 / 資金費</span>
            <span className="text-muted-foreground font-sans">不分策略 · 見權益卡帳戶合計</span>
          </div>
        </div>
        {legs.length > 0 && (
          <div className="flex flex-wrap gap-1.5 font-mono text-t1">
            {legs.map((l) => (
              <V2Tooltip key={l.instId} label={`${l.instId} 策略份額 ${l.qty}`} side="top">
                <span
                  className={cn("rounded-full px-2 py-0.5 tabular-nums", l.side === "long" ? "bg-up/12 text-up" : "bg-down/12 text-down")}
                >
                  {l.coin} {l.side === "long" ? "Long" : "Short"} · {fmtUsdt(l.notional) ?? TEXT_NOT_FETCHED}
                </span>
              </V2Tooltip>
            ))}
          </div>
        )}
      </div>
    );
  };

  const positionCell = (inst: StrategyInstance) => {
    const legs = strategyLegs(inst, marks);
    const notional = strategyNotional(inst, marks);
    if (legs.length === 0) {
      return (
        <div className="flex flex-col">
          <span className="px-2 py-0.5 rounded-full bg-white/[0.06] text-t1 font-sans text-muted-foreground leading-none w-fit">空倉</span>
          <span className="text-t1 text-muted-foreground/75 mt-1 truncate max-w-[170px] font-sans">
            {INSTANCE_STATE_LABEL[inst.state] ?? inst.state}
          </span>
        </div>
      );
    }
    const longs = legs.filter((l) => l.side === "long").length;
    const shorts = legs.length - longs;
    return (
      <div className="flex flex-col">
        <div className="flex items-center gap-1.5">
          {longs > 0 && (
            <span className="px-2 py-0.5 rounded-full text-t1 font-mono font-semibold leading-none whitespace-nowrap bg-up/14 text-up">
              Long{legs.length > 1 ? ` ${longs}` : ""}
            </span>
          )}
          {shorts > 0 && (
            <span className="px-2 py-0.5 rounded-full text-t1 font-mono font-semibold leading-none whitespace-nowrap bg-down/14 text-down">
              Short{legs.length > 1 ? ` ${shorts}` : ""}
            </span>
          )}
        </div>
        <span className="text-t1 font-mono text-muted-foreground leading-tight mt-1 whitespace-nowrap tabular-nums">
          持倉價值 {fmtUsdt(notional) ?? TEXT_NOT_FETCHED}
        </span>
      </div>
    );
  };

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
                  {openCount}/{instances.length} 持倉
                </span>
              ) : undefined
            }
          />
          <CardHeaderTabs<Filter>
            items={[
              { id: "all", label: dims.width < 360 ? "全" : "全部", count: instances.length },
              { id: "open", label: dims.width < 360 ? "倉" : "持倉中", count: openCount },
              { id: "orders", label: dims.width < 360 ? "掛" : "掛單", count: pendingOrders.length },
            ]}
            value={filter}
            onChange={setFilter}
          />
        </div>
      )}

      <div className="flex-1 min-h-0 flex flex-col overflow-hidden">
        <div className="flex-1 min-h-0 overflow-y-auto overflow-x-auto custom-scrollbar">
          {filter === "orders" ? (
            pendingOrders.length === 0 ? (
              <div className="h-full flex flex-col items-center justify-center py-6 text-center text-muted-foreground px-4 font-sans">
                <span className="text-t3 font-medium text-foreground/85">{data?.account ? "目前沒有掛單" : TEXT_NOT_FETCHED}</span>
                <span className="text-t2 text-muted-foreground/75 mt-1">每日調倉用市價單，正常情況下不會留下掛單</span>
              </div>
            ) : (
              <table className="w-full text-left border-collapse text-xs">
                <thead className="border-b border-white/[0.06] text-t1 font-sans text-muted-foreground/85">
                  <tr>
                    <th className="py-2 pl-4 pr-2 font-medium">合約</th>
                    <th className="px-2 font-medium">方向</th>
                    <th className="px-2 text-right font-medium">數量 / 已成交</th>
                    <th className="py-2 pr-4 pl-2 text-right font-medium">委託時間</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.05]">
                  {pendingOrders.map((o) => (
                    <tr key={o.cl_ord_id}>
                      <td className="py-2 pl-4 pr-2 font-mono">{o.inst_id}</td>
                      <td className={cn("px-2", o.side === "buy" ? "text-up" : "text-down")}>{o.side === "buy" ? "買入" : "賣出"} · {o.ord_type}</td>
                      <td className="px-2 text-right font-mono tabular-nums">{o.sz} / {o.filled}</td>
                      <td className="py-2 pr-4 pl-2 text-right font-mono">{formatClock(Number(o.c_time))}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )
          ) : isCardMode ? (
            rows.length === 0 ? (
              <div className="py-8 text-center text-muted-foreground font-sans text-t3">{emptyText}</div>
            ) : (
              <div className="divide-y divide-white/[0.05]">
                {rows.map((inst) => {
                  const isExpanded = activeExpandedId === inst.strategy_id;
                  const pnl = Number(inst.pnl_usdt);
                  return (
                    <div key={inst.strategy_id} className={cn("transition-colors", isExpanded && "bg-white/[0.025]")}>
                      <div onClick={() => toggle(inst.strategy_id)} className="px-3.5 py-2.5 cursor-pointer hover:bg-white/[0.03] flex flex-col gap-1.5">
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex items-center gap-1.5 min-w-0">
                            {isExpanded ? <ChevronDown className="size-3.5 text-primary shrink-0" /> : <ChevronRight className="size-3.5 text-muted-foreground/60 shrink-0" />}
                            <span className={cn("size-1.5 rounded-full shrink-0", inst.state === "running" ? "bg-up" : inst.state === "paused" ? "bg-warn" : "bg-muted-foreground/50")} />
                            <span className="text-t4 font-semibold font-mono text-foreground truncate">{inst.strategy_id}</span>
                          </div>
                          <span className={cn("text-t4 font-semibold font-mono tabular-nums shrink-0", pnlTone(pnl))}>
                            {fmtUsdt(pnl, { sign: true }) ?? TEXT_NOT_FETCHED}
                          </span>
                        </div>
                        <div className="flex items-center justify-between gap-2 pl-5">
                          <div className="min-w-0 text-t1">{positionCell(inst)}</div>
                          <InstanceActions instance={inst} usedPct={data?.alloc_used_pct} onChanged={reload} />
                        </div>
                      </div>
                      {isExpanded && <div className="px-4 py-2.5 bg-white/[0.02] border-t border-white/[0.05]">{renderExpanded(inst)}</div>}
                    </div>
                  );
                })}
              </div>
            )
          ) : (
            <table ref={tableRef} className="w-full text-left border-collapse">
              <thead className="border-b border-white/[0.06] bg-surface/95 text-t1 font-sans text-muted-foreground/85 sticky top-0 z-10 backdrop-blur-sm">
                <tr>
                  <th className="py-2 pl-4 pr-2 font-medium whitespace-nowrap">策略 / 標的</th>
                  <th className="px-2 font-medium whitespace-nowrap">持倉 / 價值</th>
                  {showPriceCol && <th className="px-2 text-right font-medium whitespace-nowrap">資金設定 / 分到資金</th>}
                  <th className="px-2 text-right font-medium whitespace-nowrap">策略損益</th>
                  {showRiskCol && <th className="px-2 text-right font-medium whitespace-nowrap">狀態 / 排程</th>}
                  <th className="py-2 pr-4 pl-2 text-right font-medium whitespace-nowrap">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/[0.05] text-xs">
                {rows.length === 0 ? (
                  <tr>
                    <td colSpan={colSpan} className="py-8 text-center text-muted-foreground font-sans text-t3">{emptyText}</td>
                  </tr>
                ) : (
                  rows.map((inst) => {
                    const isExpanded = activeExpandedId === inst.strategy_id;
                    const pnl = Number(inst.pnl_usdt);
                    const spark = sparkPath(strategyPnlCurve(inst));
                    const coins = (inst.meta?.coins ?? []).join("/");
                    const rowPy = isFlat ? "py-2" : "py-3";
                    return (
                      <Fragment key={inst.strategy_id}>
                        <tr
                          onClick={() => toggle(inst.strategy_id)}
                          className={cn("hover:bg-white/[0.03] transition-colors group cursor-pointer", isExpanded && "bg-white/[0.035]", inst.state === "stopped" && "opacity-80")}
                          title="點擊展開資金設定、上次執行與各合約份額"
                        >
                          <td className={cn(rowPy, "pl-4 pr-2 max-w-[260px]")}>
                            <div className="flex items-center gap-2 min-w-0">
                              <span className="text-muted-foreground/55 shrink-0">
                                {isExpanded ? <ChevronDown className="size-3.5 text-primary" /> : <ChevronRight className="size-3.5" />}
                              </span>
                              <span className={cn("size-1.5 rounded-full shrink-0", inst.state === "running" ? "bg-up" : inst.state === "paused" ? "bg-warn" : "bg-muted-foreground/50")} />
                              <div className="flex flex-col min-w-0">
                                <div className="flex items-center gap-1.5 min-w-0">
                                  <span className="text-t4 font-semibold font-mono text-foreground leading-tight group-hover:text-primary transition-colors whitespace-nowrap">{inst.strategy_id}</span>
                                  <span className="text-t1 font-sans text-muted-foreground whitespace-nowrap">1D · {INSTANCE_STATE_LABEL[inst.state] ?? inst.state}</span>
                                </div>
                                <div className="text-t1 text-muted-foreground leading-tight break-words mt-0.5">
                                  <span className="font-sans">{inst.meta?.name ?? inst.label}</span>
                                  {coins && !(inst.meta?.name ?? inst.label).includes(coins) && (
                                    <>
                                      <span className="mx-1 opacity-40">·</span>
                                      <span className="text-primary/90 font-mono font-medium">{coins}</span>
                                    </>
                                  )}
                                </div>
                              </div>
                            </div>
                          </td>
                          <td className={cn("px-2", rowPy)}>{positionCell(inst)}</td>
                          {showPriceCol && (
                            <td className={cn("px-2 text-right font-mono whitespace-nowrap tabular-nums", rowPy)}>
                              <div className="flex flex-col items-end">
                                <span className="text-t3 font-medium text-foreground leading-tight">{inst.alloc_pct}% · {inst.multiplier}x</span>
                                <span className="text-t1 text-muted-foreground leading-tight mt-0.5">
                                  {fmtUsdt(strategyCapital(inst, fig?.equity ?? null)) ?? (inst.state === "stopped" ? "未啟用" : TEXT_NOT_FETCHED)}
                                </span>
                              </div>
                            </td>
                          )}
                          <td className={cn("px-2 text-right font-mono whitespace-nowrap tabular-nums", rowPy)}>
                            <span className={cn("text-t4 font-semibold leading-tight", pnlTone(pnl))}>{fmtUsdt(pnl, { sign: true }) ?? TEXT_NOT_FETCHED}</span>
                          </td>
                          {showRiskCol && (
                            <td className={cn("px-2 text-right whitespace-nowrap", rowPy)}>
                              <div className="flex flex-col items-end gap-0.5">
                                <StatusPill instance={inst} />
                                <span className="text-t1 font-mono text-muted-foreground/80 whitespace-nowrap tabular-nums">{nextRunLabel(inst, data?.scheduler.next_run_at)}</span>
                              </div>
                            </td>
                          )}
                          <td className={cn("pr-4 pl-2 text-right whitespace-nowrap", rowPy)}>
                            <div className="flex items-center justify-end gap-1.5">
                              {showSpark && spark.path && (
                                <svg width={48} height={16} className="overflow-visible shrink-0 mr-1" aria-hidden="true">
                                  <path d={spark.path} fill="none" stroke={spark.isGain ? "var(--primary)" : "var(--down)"} strokeWidth={1.6} strokeLinecap="round" strokeLinejoin="round" />
                                </svg>
                              )}
                              <InstanceActions instance={inst} usedPct={data?.alloc_used_pct} onChanged={reload} />
                              <Link
                                to={`/strategy/${inst.strategy_id}`}
                                onClick={(e: React.MouseEvent) => e.stopPropagation()}
                                title="開啟策略詳情"
                                className="px-2.5 py-1 rounded-lg text-t2 font-sans font-medium bg-white/[0.05] text-foreground/85 hover:bg-primary hover:text-primary-foreground transition-colors cursor-pointer inline-flex items-center gap-0.5 whitespace-nowrap"
                              >
                                <span>詳情</span>
                                <ArrowUpRight className="size-3" />
                              </Link>
                            </div>
                          </td>
                        </tr>
                        {isExpanded && (
                          <tr className="bg-white/[0.02]">
                            <td colSpan={colSpan} className="px-5 py-3 border-b border-white/[0.05]">{renderExpanded(inst)}</td>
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

        <div className="px-4 py-2 border-t border-white/[0.06] flex items-center justify-between gap-2 text-t1 font-sans text-muted-foreground/85 shrink-0 flex-wrap">
          <div className="flex items-center gap-2.5">
            <span>帳戶持倉 <strong className="font-mono text-foreground font-semibold">{fig ? fig.openPositionCount : "—"}</strong></span>
            {dims.width >= 380 && (
              <>
                <span className="opacity-35">·</span>
                <span>每天 <strong className="font-mono text-foreground/90 font-medium">{data?.scheduler.daily_run_time_taipei ?? "08:05"}</strong>（台北）自動調倉</span>
              </>
            )}
          </div>
          <span className="text-muted-foreground/75">{pf.envLabel}</span>
        </div>
      </div>
    </div>
  );
}
