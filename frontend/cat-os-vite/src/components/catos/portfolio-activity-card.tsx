/**
 * 系統事件日誌（四大策略時間軸帳本版 · 1A + 2A + Swiss Noir 寶石語意色譜）：
 * - 保留經典同軌時間軸靈魂：暗秒時間碼 HH:MM:SS ＋ 3px 切口刻線光點 ＋ 46px 微框英文短碼 ＋ 沿軌展開面板
 * - 每日獨立光軌段（2A）：Sticky 台北日期分隔帶清楚標出跨日斷層與當日摘要
 * - Swiss Noir 寶石色譜：翡翠 BUY / 珊瑚 SELL / 冰川藍 RUN / 薰衣草紫 CFG / 青碧 ON / 香檳金 SYNC / 琥珀 ADL·RISK / 空心冷靛環 IDLE·CXL
 * - 預設折疊 0 成交 Maker 撤單噪音（底欄一鍵切換），相容 main 與 v2 Swiss Noir 黑曜石卡片表面
 */
import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ArrowRight, ChevronDown, Eye, EyeOff, Inbox } from "lucide-react";
import { cn } from "@/lib/utils";
import { useStableSize } from "@/lib/sidebar-motion";
import { useRouter } from "@/lib/router";
import type { PortfolioDashboard } from "@/state/dashboardData";
import { CardHeaderTabs, type CardHeaderTabItem } from "./card-header-tabs";
import { TabCount } from "@/v2/components/TabCount";
import { V2CardHeader } from "@/v2/components/cards/V2CardShell";
import { useV2WorkspaceStore } from "@/v2/store/v2WorkspaceStore";
import { formatClock } from "@/lib/format";
import {
  fmtUsdt,
  formatTaipeiDayHeader,
  portfolioActionItems,
  portfolioActivityFeed,
  portfolioFigures,
  type ActivityValueTone,
  type PortfolioActionItem,
  type PortfolioActivityRow,
} from "@/lib/portfolio-dashboard";

type TabId = "ACTION" | "ALL" | "TRADE" | "OPS" | "RISK";

interface PortfolioActivityCardProps {
  pf: PortfolioDashboard;
  className?: string;
}

function valueToneClass(tone?: ActivityValueTone | "blue" | "teal"): string {
  switch (tone) {
    case "up":
      return "text-up";
    case "down":
      return "text-down";
    case "warn":
      return "text-warn";
    case "violet":
      return "text-[#df9452]";
    case "teal":
      return "text-[#5eead4]";
    case "pri":
    case "blue":
      return "text-primary";
    case "muted":
      return "text-muted-foreground";
    default:
      return "text-foreground";
  }
}

function formatDaySummary(rows: PortfolioActivityRow[]): string {
  let trades = 0;
  let canceled = 0;
  let ops = 0;
  let risks = 0;
  for (const r of rows) {
    if (r.isCanceledNoise) canceled += 1;
    else if (r.group === "trade") trades += 1;
    else if (r.group === "risk") risks += 1;
    else ops += 1;
  }
  const parts: string[] = [];
  if (trades > 0) parts.push(`${trades} 成交`);
  if (ops > 0) parts.push(`${ops} 操作`);
  if (risks > 0) parts.push(`${risks} 異常`);
  if (canceled > 0) parts.push(`${canceled} 撤單`);
  return parts.join(" · ");
}

function clockPartsFromIso(value: string | null | undefined): { hm: string; sec: string } | null {
  if (!value) return null;
  const ms = Date.parse(value);
  if (!Number.isFinite(ms)) return null;
  const full = formatClock(ms, true);
  return /^\d{2}:\d{2}:\d{2}$/.test(full) ? { hm: full.slice(0, 5), sec: full.slice(5) } : null;
}

/** 刻線節點欄：1px 光軌拆成上下兩段，在 7px 光點上下各留 3px 精準切口 */
function TimelineNode() {
  return (
    <span className="tl-node" aria-hidden="true">
      <span className="tl-rail tl-rail-t" />
      <span className="tl-rail tl-rail-b" />
      <span className="tl-dot" />
    </span>
  );
}

export const PortfolioActivityCard = memo(function PortfolioActivityCard({
  pf,
  className,
}: PortfolioActivityCardProps) {
  const data = pf.data;
  const { navigate } = useRouter();
  const masked = useV2WorkspaceStore((s) => s.privacyMasked);
  const cardRef = useRef<HTMLDivElement>(null);
  const { width: cardW, height: cardH } = useStableSize(cardRef, { width: 560, height: 340 }, 2);

  const isCompactH = cardH < 240;
  const isSuperNarrow = cardW < 340;
  const isCompact = cardW < 420;
  const showChip = cardW >= 480;
  const showMetric = cardW >= 300;
  const showMetricSub = cardW >= 510;

  const maskTextMoney = (val: string) => (masked ? val.replace(/[+-]?\$[0-9,]+(?:\.[0-9]+)?/g, "••••") : val);

  const [tab, setTab] = useState<TabId>("ALL");
  const [showCanceled, setShowCanceled] = useState(false);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [pickedActionId, setPickedActionId] = useState<string | null | undefined>(undefined);
  const [visibleLimit, setVisibleLimit] = useState(30);
  const userPickedTabRef = useRef(false);
  const scrollRef = useRef<HTMLDivElement>(null);
  const topFadeRef = useRef<HTMLDivElement>(null);
  const bottomFadeRef = useRef<HTMLDivElement>(null);

  const fig = useMemo(() => (data ? portfolioFigures(data) : null), [data]);
  const feed = useMemo(() => (data ? portfolioActivityFeed(data) : null), [data]);
  const actionItems = useMemo<PortfolioActionItem[]>(() => {
    if (!data) return [];
    const raw = portfolioActionItems(data);
    // OKX 實盤硬鎖預覽模式為靜態示範假資料，豁免「帳戶快照過期」STALE 假告警避免混淆真實斷線
    return pf.showcase ? raw.filter((item) => item.code !== "STALE") : raw;
  }, [data, pf.showcase]);

  // 有即時待處理事項時預設落點在待處理；正常清零時自動停在「全部」，不讓空分頁佔版
  useEffect(() => {
    if (userPickedTabRef.current) {
      if (tab === "ACTION" && actionItems.length === 0) setTab("ALL");
      return;
    }
    setTab(actionItems.length > 0 ? "ACTION" : "ALL");
  }, [actionItems.length, tab]);

  const hasP0 = actionItems.some((a) => a.sev === "p0");
  const hasP1 = actionItems.some((a) => a.sev === "p1");

  const visibleAllCount = useMemo(() => {
    if (!feed) return 0;
    return showCanceled ? feed.rows.length : feed.rows.length - feed.canceledNoiseCount;
  }, [feed, showCanceled]);

  const tabItems = useMemo<CardHeaderTabItem<TabId>[]>(() => {
    const items: CardHeaderTabItem<TabId>[] = [];
    if (actionItems.length > 0) {
      items.push({
        id: "ACTION",
        label: isSuperNarrow ? "待辦" : "待處理",
        count: actionItems.length,
        tone: hasP0 ? "critical" : hasP1 ? "alert" : "default",
      });
    }
    // 極窄卡維持可讀中文雙字（隱藏次要「操作」分頁而非切碎成「全/成/操/異」怪異單字）
    items.push(
      { id: "ALL", label: "全部", count: visibleAllCount },
      { id: "TRADE", label: "成交", count: feed?.tradeCount ?? 0 },
    );
    if (!isSuperNarrow) {
      items.push({ id: "OPS", label: "操作", count: feed?.opsCount ?? 0 });
    }
    items.push({
      id: "RISK",
      label: "異常",
      count: feed?.riskCount ?? 0,
      tone: (feed?.recentRiskCount ?? 0) > 0 ? "alert" : "default",
    });
    return items;
  }, [actionItems.length, hasP0, hasP1, isSuperNarrow, visibleAllCount, feed]);

  const filteredRows = useMemo<PortfolioActivityRow[]>(() => {
    if (!feed || tab === "ACTION") return [];
    return feed.rows.filter((r) => {
      if (tab === "ALL") return showCanceled || !r.isCanceledNoise;
      if (tab === "TRADE") return r.group === "trade" && (showCanceled || !r.isCanceledNoise);
      if (tab === "OPS") return r.group === "ops";
      return r.group === "risk";
    });
  }, [feed, tab, showCanceled]);

  const visibleRows = useMemo(
    () => filteredRows.slice(0, visibleLimit),
    [filteredRows, visibleLimit],
  );
  const hiddenRowsCount = Math.max(0, filteredRows.length - visibleRows.length);

  const dayGroups = useMemo(() => {
    const groups: Array<{ dayKey: string; rows: PortfolioActivityRow[]; summary: string }> = [];
    let cur: { dayKey: string; rows: PortfolioActivityRow[] } | null = null;
    for (const row of visibleRows) {
      if (!cur || cur.dayKey !== row.dayKey) {
        cur = { dayKey: row.dayKey, rows: [row] };
        groups.push({ dayKey: cur.dayKey, rows: cur.rows, summary: "" });
      } else {
        cur.rows.push(row);
      }
    }
    for (const g of groups) g.summary = formatDaySummary(g.rows);
    return groups;
  }, [visibleRows]);

  const recentHighlights = useMemo<PortfolioActivityRow[]>(() => {
    if (!feed) return [];
    const clean = feed.rows.filter((r) => !r.isCanceledNoise);
    const priority = clean.filter((r) => r.group === "trade" || r.group === "risk" || !r.isQuiet);
    return (priority.length >= 4 ? priority : clean).slice(0, 6);
  }, [feed]);

  const openActionId = pickedActionId === undefined ? actionItems[0]?.id ?? null : pickedActionId;

  const handleSelectTab = (next: TabId) => {
    userPickedTabRef.current = true;
    setTab(next);
    setVisibleLimit(30);
  };

  const toggleRow = (id: string) => setExpandedId((prev) => (prev === id ? null : id));
  const toggleAction = (id: string) => setPickedActionId(openActionId === id ? null : id);

  // 依目前吸附日期組的實際捲入深度同步頂底淡化幕（直寫 DOM opacity，零 re-render、60fps）
  const syncScrollFades = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    const scrollTop = el.scrollTop;
    const groups = el.querySelectorAll<HTMLElement>("[data-tl-group]");
    let activeTop = 0;
    let activeHeaderH = 28;
    let nextTop: number | null = null;
    for (const grp of groups) {
      if (grp.offsetTop <= scrollTop + 1) {
        activeTop = grp.offsetTop;
        const hdr = grp.firstElementChild as HTMLElement | null;
        if (hdr && hdr.offsetHeight > 0) activeHeaderH = hdr.offsetHeight;
      } else {
        nextTop = grp.offsetTop;
        break;
      }
    }
    const localScroll = Math.max(0, scrollTop - activeTop);
    const enterFade = Math.min(1, localScroll / 20);
    // 下一日分隔帶逼近時平滑收起頂部淡化幕，避免跨日交接壓暗新一日第一筆
    const exitFade =
      nextTop === null ? 1 : Math.min(1, Math.max(0, (nextTop - scrollTop - activeHeaderH) / 24));
    const topOpacity = enterFade * exitFade;
    if (topFadeRef.current) {
      topFadeRef.current.style.top = `${Math.max(0, activeHeaderH - 1)}px`;
      topFadeRef.current.style.opacity = topOpacity.toFixed(3);
    }

    const remain = el.scrollHeight - el.clientHeight - scrollTop;
    const hasOverflow = el.scrollHeight > el.clientHeight + 2;
    const bottomOpacity = hasOverflow ? Math.min(1, Math.max(0, remain / 24)) : 0;
    if (bottomFadeRef.current) {
      bottomFadeRef.current.style.opacity = bottomOpacity.toFixed(3);
    }
  }, []);

  useEffect(() => {
    syncScrollFades();
  }, [syncScrollFades, tab, visibleRows.length, expandedId, cardH, showCanceled]);

  const emptyMessage = pf.error
    ? `讀不到 OKX 模擬盤帳本：${pf.error}`
    : !data
    ? "讀取系統事件日誌中…"
    : tab === "TRADE"
    ? "尚無實際成交紀錄"
    : tab === "OPS"
    ? "尚無調倉或策略操作紀錄"
    : tab === "RISK"
    ? "目前沒有異常或風控事件"
    : "尚無交易或系統紀錄";

  const canToggleCanceled = Boolean(
    feed && feed.canceledNoiseCount > 0 && (tab === "ALL" || tab === "TRADE"),
  );

  const renderTimelineRow = (row: PortfolioActivityRow, opts?: { onClick?: () => void; expandable?: boolean }) => {
    const expandable = opts?.expandable ?? true;
    const isOpen = expandable && expandedId === row.id;
    const isTrade = row.group === "trade" && !row.isCanceledNoise;
    const onClick = opts?.onClick ?? (() => toggleRow(row.id));

    return (
      <div
        key={row.id}
        className={cn(
          "tl-row",
          `tl-tone-${row.badgeTone}`,
          row.hollowDot && "is-hollow",
          row.isAlert && "is-alert",
          isOpen && "is-open",
        )}
      >
        <button
          type="button"
          onClick={onClick}
          aria-expanded={expandable ? isOpen : undefined}
          aria-label={row.tooltip}
          className="tl-head group"
        >
          {/* 1. 經典暗秒時間碼（極窄手機只印 HH:mm） */}
          <span className="tl-time">
            {row.timeShort}
            {!isCompact && <span className="tl-time-sec">{row.timeSec}</span>}
          </span>

          {/* 2. 3px 切口刻線光點 */}
          <TimelineNode />

          {/* 3. 46px 微框英文短碼 + 對齊正文 + 右側關鍵數字 */}
          <div className="tl-main">
            <span className="tl-tag">{row.code}</span>

            <div
              className={cn(
                "min-w-0 flex-1 overflow-hidden",
                isCompact ? "flex flex-col gap-0.5" : "flex items-baseline gap-1.5",
              )}
            >
              <span
                className={cn(
                  "shrink-0 text-t3 leading-tight truncate",
                  isTrade ? "font-mono font-semibold text-foreground" : "font-sans font-medium",
                  !isTrade && (row.isQuiet ? "text-foreground/65" : "text-foreground/92"),
                  row.isCanceledNoise && "font-mono font-medium text-foreground/62",
                )}
              >
                {row.primary}
              </span>
              {row.secondary && (
                <span
                  className={cn(
                    "min-w-0 truncate leading-tight",
                    isCompact ? "text-t1" : "text-t2",
                    (isTrade || row.isCanceledNoise) && !/[\u4e00-\u9fff]/.test(row.secondary)
                      ? "font-mono tabular-nums"
                      : "font-sans",
                    row.isQuiet ? "text-muted-foreground/70" : "text-muted-foreground",
                  )}
                >
                  {maskTextMoney(row.secondary)}
                </span>
              )}
              {row.chip && showChip && (
                <span className="shrink-0 px-1.5 py-0.5 rounded-[4px] bg-white/[0.05] text-t1 font-sans text-muted-foreground/85 leading-none">
                  {row.chip}
                </span>
              )}
            </div>

            {showMetric && row.metricValue && (
              <div className="shrink-0 text-right font-mono tabular-nums flex items-baseline gap-1">
                {row.metricSub && showMetricSub && !row.metricSub.startsWith("費 ") && (
                  <span className="text-t1 font-sans text-muted-foreground/65">{row.metricSub}</span>
                )}
                <span
                  className={cn(
                    "text-t2 font-medium whitespace-nowrap",
                    valueToneClass(row.metricTone),
                    row.isQuiet && "text-muted-foreground/75 font-normal",
                  )}
                >
                  {maskTextMoney(row.metricValue)}
                </span>
              </div>
            )}

            {expandable && (
              <ChevronDown
                className={cn(
                  "size-3.5 shrink-0 text-muted-foreground/45 group-hover:text-muted-foreground transition-transform duration-150",
                  isOpen && "rotate-180 text-primary",
                )}
                aria-hidden="true"
              />
            )}
          </div>
        </button>

        {/* 沿同一條光軌展開的全中文帳本明細 */}
        {isOpen && (
          <div className="tl-body">
            <span aria-hidden="true" />
            <span className="tl-node" aria-hidden="true">
              <span className="tl-rail" />
            </span>
            <div className="tl-panel">
              {row.details.length > 0 ? (
                <div className={cn("grid gap-x-4 gap-y-2 text-t1", cardW >= 460 ? "grid-cols-3" : "grid-cols-2")}>
                  {row.details.map((field) => (
                    <div key={field.label} className="min-w-0">
                      <span className="text-muted-foreground block font-sans">{field.label}</span>
                      <span
                        className={cn(
                          "font-semibold tabular-nums break-all",
                          /[\u4e00-\u9fff]/.test(field.value) ? "font-sans" : "font-mono",
                          valueToneClass(field.tone),
                        )}
                      >
                        {maskTextMoney(field.value)}
                      </span>
                    </div>
                  ))}
                </div>
              ) : (
                <p className="text-t2 font-sans text-muted-foreground leading-snug">{row.tooltip}</p>
              )}
              <div className="flex items-center justify-between gap-2 pt-1.5 border-t border-white/[0.06] text-t1 font-sans text-muted-foreground/75 flex-wrap">
                <span>
                  <span className="font-mono tabular-nums">{row.timeFull}</span>（台北）
                </span>
                <span className="truncate">{row.sourceRef}</span>
              </div>
            </div>
          </div>
        )}
      </div>
    );
  };

  return (
    <div
      ref={cardRef}
      className={cn("flex flex-col h-full w-full select-none overflow-hidden bg-surface font-sans relative", className)}
    >
      {/* 1. Header：統一 V2CardHeader（44px 單行無硬底線、與策略卡等高同距，保留第一子節點相容 3A 多頁籤） */}
      <V2CardHeader
        compact={isCompactH}
        title={isSuperNarrow ? "事件日誌" : "系統事件日誌"}
        subtitle={
          cardW >= 430 && feed ? (
            <span className="text-t1 text-muted-foreground leading-none">
              <span className="v2-num">{visibleAllCount}</span> 筆
            </span>
          ) : undefined
        }
        right={<CardHeaderTabs<TabId> items={tabItems} value={tab} onChange={handleSelectTab} />}
      />

      {/* 2. 主內容區 */}
      {tab === "ACTION" ? (
        <div className="flex-1 min-h-0 max-h-[420px] lg:max-h-none flex flex-col overflow-y-auto overscroll-contain custom-scrollbar">
          {/* 待處理事項（沿用同軌時間軸） */}
          <div className="tl-zone shrink-0 border-b border-white/[0.06] px-2 py-2">
            <div className={cn("tl-feed", isCompact && "is-compact")}>
              {actionItems.map((item) => {
                const isOpen = openActionId === item.id;
                const clk = clockPartsFromIso(item.timeIso);
                return (
                  <div
                    key={item.id}
                    className={cn("tl-row", `tl-tone-${item.tone}`, item.alert && "is-alert", isOpen && "is-open")}
                  >
                    <button
                      type="button"
                      onClick={() => toggleAction(item.id)}
                      aria-expanded={isOpen}
                      className="tl-head group"
                    >
                      <span className="tl-time">
                        {clk ? (
                          <>
                            {clk.hm}
                            {!isCompact && <span className="tl-time-sec">{clk.sec}</span>}
                          </>
                        ) : null}
                      </span>
                      <TimelineNode />
                      <div className="tl-main">
                        <span className="tl-tag">{item.code}</span>
                        <div className="min-w-0 flex-1 overflow-hidden">
                          <div className="text-t3 font-medium text-foreground truncate">{item.title}</div>
                          <div className="text-t2 text-muted-foreground truncate">{item.brief}</div>
                        </div>
                        {item.hero && (
                          <span
                            className={cn(
                              "shrink-0 font-mono text-t2 font-semibold tabular-nums",
                              valueToneClass(item.hero.tone),
                            )}
                          >
                            {item.hero.value}
                          </span>
                        )}
                        <ChevronDown
                          className={cn(
                            "size-3.5 shrink-0 text-muted-foreground/50 transition-transform duration-150",
                            isOpen && "rotate-180 text-primary",
                          )}
                          aria-hidden="true"
                        />
                      </div>
                    </button>

                    {isOpen && (
                      <div className="tl-body">
                        <span aria-hidden="true" />
                        <span className="tl-node" aria-hidden="true">
                          <span className="tl-rail" />
                        </span>
                        <div className="tl-panel">
                          <p className="text-t2 text-muted-foreground leading-relaxed">{item.fact}</p>
                          <div className="flex items-center justify-between gap-2 flex-wrap">
                            <div className="flex items-center flex-wrap gap-x-4 gap-y-1 text-t1 font-mono">
                              {item.metrics.map((m, idx) => (
                                <span key={`${item.id}-m-${idx}`} className="inline-flex items-center gap-1.5">
                                  <span className="text-muted-foreground/80 font-sans">{m.label}</span>
                                  <span className={cn("font-semibold tabular-nums", valueToneClass(m.tone))}>
                                    {m.value}
                                  </span>
                                </span>
                              ))}
                            </div>
                            {item.route && (
                              <button
                                type="button"
                                onClick={() => navigate(item.route!)}
                                className={cn(
                                  "shrink-0 px-2.5 py-1 rounded-[5px] text-t2 font-sans font-medium transition-colors cursor-pointer inline-flex items-center gap-1 whitespace-nowrap",
                                  item.sev === "p0"
                                    ? "bg-down/15 text-down hover:bg-down/25"
                                    : "bg-white/[0.06] text-foreground hover:bg-primary hover:text-primary-foreground",
                                )}
                              >
                                <span>{item.routeLabel ?? "前往處理"}</span>
                                <ArrowRight className="size-3" />
                              </button>
                            )}
                          </div>
                        </div>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </div>

          {/* 近期重點流水 */}
          <div className="flex-1 min-h-0 flex flex-col">
            <div className="flex items-center justify-between px-4 py-1.5 border-b border-white/[0.05] shrink-0">
              <span className="text-t1 font-sans text-muted-foreground">
                近期交易與調倉 · <span className="font-mono tabular-nums">{visibleAllCount}</span> 筆
              </span>
              <button
                type="button"
                onClick={() => handleSelectTab("ALL")}
                className="text-t1 font-sans font-medium text-muted-foreground hover:text-primary inline-flex items-center gap-0.5 cursor-pointer transition-colors"
              >
                <span>檢視全部</span>
                <ArrowRight className="size-3" />
              </button>
            </div>
            {recentHighlights.length === 0 ? (
              <div className="flex-1 flex flex-col items-center justify-center py-6 text-muted-foreground/75 gap-1">
                <Inbox className="size-5 text-muted-foreground/45" />
                <span className="text-t2">{emptyMessage}</span>
              </div>
            ) : (
              <div className={cn("tl-feed px-2 py-1.5", isCompact && "is-compact")}>
                {recentHighlights.map((row) =>
                  renderTimelineRow(row, {
                    expandable: false,
                    onClick: () => {
                      handleSelectTab("ALL");
                      setExpandedId(row.id);
                    },
                  }),
                )}
              </div>
            )}
          </div>
        </div>
      ) : (
        <div className="flex-1 min-h-0 flex flex-col overflow-hidden relative">
          {/* 異常分頁若全為 24h 前歷史舊錯，清楚區分現況與歷史 */}
          {tab === "RISK" && feed && feed.riskCount > 0 && feed.recentRiskCount === 0 && (
            <div className="px-4 py-1.5 border-b border-white/[0.05] bg-white/[0.018] text-t1 text-muted-foreground flex items-center justify-between gap-2 shrink-0">
              <span>近 24 小時無異常 · 以下為歷史紀錄</span>
              <span className="text-t1">
                <span className="font-mono tabular-nums">{feed.riskCount}</span> 筆
              </span>
            </div>
          )}

          <div
            ref={scrollRef}
            onScroll={syncScrollFades}
            className="flex-1 min-h-0 max-h-[380px] lg:max-h-none overflow-y-auto overscroll-contain custom-scrollbar pb-3"
          >
            {dayGroups.length === 0 ? (
              <div className="h-full min-h-[160px] flex flex-col items-center justify-center text-muted-foreground gap-1.5 px-4 text-center">
                <Inbox className="size-5 text-muted-foreground/45" />
                <span className="text-t2 font-sans">{emptyMessage}</span>
              </div>
            ) : (
              <div className="relative">
                {/* 頂部柔和淡化幕：高度 0 釘在捲動視口頂端、z-10 低於日期條 z-20，捲入中的列柔和淡出不硬切 */}
                <div className="sticky top-0 z-10 h-0 pointer-events-none" aria-hidden="true">
                  <div ref={topFadeRef} className="tl-top-fade" style={{ opacity: 0 }} />
                </div>
                {dayGroups.map((group) => (
                  <div key={group.dayKey} data-tl-group={group.dayKey}>
                    {/* 2A Sticky 台北日期分隔帶（中文無襯線、日期數字等寬；實底防重疊＋下方柔和淡化過渡） */}
                    <div className="tl-day-header sticky top-0 z-20 flex items-center justify-between gap-2 px-3.5 py-1.5 border-y first:border-t-0 border-white/[0.045]">
                      <span className="inline-flex items-center gap-1.5 text-t1 font-sans font-medium text-foreground/80 tracking-wide">
                        <span className="size-1.5 rounded-full bg-primary/80 shrink-0" aria-hidden="true" />
                        {(() => {
                          const hdr = formatTaipeiDayHeader(group.dayKey);
                          const m = hdr.match(/^(\d{2}\/\d{2})(.*)$/);
                          return m ? (
                            <span>
                              <span className="v2-num">{m[1]}</span>
                              <span>{m[2]}</span>
                            </span>
                          ) : (
                            <span>{hdr}</span>
                          );
                        })()}
                      </span>
                      <span className="text-t1 font-sans text-muted-foreground/68 tabular-nums truncate">
                        {group.summary}
                      </span>
                    </div>

                    {/* 每日獨立光軌段：首筆無上軌、末筆無下軌 */}
                    <div className={cn("tl-feed px-2 py-1.5", isCompact && "is-compact")}>
                      {group.rows.map((row) => renderTimelineRow(row))}
                    </div>
                  </div>
                ))}
                {hiddenRowsCount > 0 && (
                  <div className="py-2.5 text-center border-t border-white/[0.05]">
                    <button
                      type="button"
                      onClick={() => setVisibleLimit((n) => n + 40)}
                      className="rounded-[5px] border border-white/[0.08] bg-white/[0.03] px-3 py-1 text-t2 font-sans text-muted-foreground hover:border-primary/45 hover:text-foreground transition-colors cursor-pointer"
                    >
                      顯示更多紀錄（尚餘 {hiddenRowsCount} 筆）
                    </button>
                  </div>
                )}
              </div>
            )}
          </div>

          {/* 底部對稱柔光淡出提示（背景色跟隨 v2 黑曜石實底或 main surface，滾到底自動淡隱） */}
          <div
            ref={bottomFadeRef}
            className="tl-scroll-fade pointer-events-none absolute bottom-0 left-0 right-0 h-9"
            style={{ opacity: 0 }}
          />
        </div>
      )}

      {/* 3. 底欄：統計摘要＋Maker 撤單切換（留白與卡體 px-5 齊平） */}
      <div className="px-5 min-h-[36px] py-1.5 border-t border-white/[0.055] flex items-center justify-between gap-2 text-t1 font-sans text-muted-foreground/85 shrink-0 flex-wrap bg-transparent">
        <div className="flex items-center gap-2 min-w-0">
          <span>
            成交{" "}
            <strong className="font-mono text-foreground font-semibold tabular-nums">
              {feed ? feed.tradeCount : "—"}
            </strong>{" "}
            筆
          </span>
          {cardW >= 360 && fig?.fees !== null && fig?.fees !== undefined && (
            <>
              <span className="opacity-35">·</span>
              <span className="truncate">
                累計手續費{" "}
                <strong className="font-mono text-foreground/90 font-medium tabular-nums">
                  {masked ? "••••" : fmtUsdt(fig.fees)}
                </strong>
              </span>
            </>
          )}
        </div>

        {canToggleCanceled && feed ? (
          <button
            type="button"
            onClick={() => setShowCanceled((v) => !v)}
            className={cn(
              "touch-hit inline-flex items-center gap-1 rounded-[4px] px-2 py-0.5 text-t1 font-sans transition-colors cursor-pointer whitespace-nowrap",
              showCanceled
                ? "bg-primary/14 text-primary font-medium"
                : "bg-white/[0.05] text-muted-foreground hover:text-foreground hover:bg-white/[0.09]",
            )}
          >
            {showCanceled ? <EyeOff className="size-3 shrink-0" /> : <Eye className="size-3 shrink-0" />}
            <span>{showCanceled ? "隱藏撤單" : "顯示撤單"}</span>
            <TabCount value={feed.canceledNoiseCount} active={showCanceled} />
          </button>
        ) : (
          <span className="text-muted-foreground/75 truncate">{pf.envLabel}</span>
        )}
      </div>
    </div>
  );
});
