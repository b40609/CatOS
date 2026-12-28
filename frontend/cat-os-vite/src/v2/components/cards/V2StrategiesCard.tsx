import { lazy, memo, Suspense, useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, ChevronDown, ChevronRight, Plus, WifiOff } from "lucide-react";
import { useRouter } from "@/lib/router";
import { prefetchRoute } from "@/lib/route-prefetch";
import { useStableSize } from "@/lib/sidebar-motion";
import { useCatStore } from "@/state/catStore";
import { usePortfolioDashboard } from "@/state/dashboardData";
import { useNow } from "@/state/instancesStore";
import {
  STRATEGY_SHORT_NAME,
  coinOf,
  derivePortfolioFreshness,
  fmtPct,
  fmtPrice,
  fmtQty,
  fmtUsdt,
  heldRows,
  portfolioFigures,
  strategyCapital,
  strategyLegs,
  strategyNotional,
} from "@/lib/portfolio-dashboard";
import {
  STRATEGY_COLOR,
  instanceStatus,
  type StrategyInstance,
} from "@/adapters/strategy-instances-adapter";
import { formatDateTime, toPlotNumber } from "@/lib/format";
import { useV2WorkspaceStore } from "@/v2/store/v2WorkspaceStore";
import { useV2ThemeStore } from "@/v2/store/v2ThemeStore";
import {
  resolveBotDisplayProfile,
  useV2BotRosterStore,
  type V2TraderBot,
} from "@/v2/store/v2BotRosterStore";
import { BotAvatarBadge } from "@/v2/components/BotAvatarBadge";
import { V2CardHeader } from "./V2CardShell";
import { TabCount } from "@/v2/components/TabCount";
import { BotRowActionMenu } from "./BotRowActionMenu";

/** 寬卡（>= 620px）改為淡底名片列；>= 880px 再多一欄「當前持倉」 */
const WIDE_MIN_WIDTH = 620;
const LEGS_COL_MIN_WIDTH = 880;
const WIDE_COLS_FULL =
  "14px 18px minmax(200px, 1.5fr) minmax(120px, 1fr) 112px minmax(120px, 184px) 100px 28px";
const WIDE_COLS_MID = "14px 18px minmax(150px, 1.6fr) 108px minmax(90px, 140px) 88px 28px";

type PctPoint = [number, number];

/** 共用刻度報酬走勢：所有 Bot 同一段時間、同一個 Y 軸，上下對齊即可比較 */
function SharedPnlSparkline({
  points,
  start,
  end,
  lo,
  hi,
  color,
}: {
  points: PctPoint[];
  start: number;
  end: number;
  lo: number;
  hi: number;
  color: string;
}) {
  const span = hi - lo || 1;
  const tspan = end - start || 1;
  const x = (t: number) => ((t - start) / tspan) * 100;
  const y = (v: number) => ((hi - v) / span) * 100;
  const d = points
    .map(([t, v], i) => `${i === 0 ? "M" : "L"}${x(t).toFixed(2)},${y(v).toFixed(2)}`)
    .join(" ");
  const last = points[points.length - 1];
  return (
    <div className="relative h-10 w-full" aria-hidden>
      <svg
        viewBox="0 0 100 100"
        preserveAspectRatio="none"
        className="absolute inset-0 h-full w-full overflow-visible"
      >
        <line
          x1={0}
          x2={100}
          y1={y(0)}
          y2={y(0)}
          stroke="rgba(244,236,220,0.16)"
          strokeWidth={1}
          strokeDasharray="2 3"
          vectorEffect="non-scaling-stroke"
        />
        {points.length >= 2 && (
          <path
            d={d}
            fill="none"
            stroke={color}
            strokeWidth={1.5}
            vectorEffect="non-scaling-stroke"
            strokeLinejoin="round"
          />
        )}
      </svg>
      {points.length >= 2 && last && (
        <span
          className="absolute size-[5px] rounded-full"
          style={{
            left: `calc(${x(last[0])}% - 2.5px)`,
            top: `calc(${y(last[1])}% - 2.5px)`,
            background: color,
          }}
        />
      )}
    </div>
  );
}

/** 運行時長（交易所慣例 5d 22h）；未啟動或時間不明回 null */
function fmtRuntime(startedAt: string | null, nowMs: number): string | null {
  if (!startedAt) return null;
  const t = Date.parse(startedAt);
  if (!Number.isFinite(t) || nowMs < t) return null;
  const hours = Math.floor((nowMs - t) / 3_600_000);
  const days = Math.floor(hours / 24);
  return days > 0 ? `${days}d ${hours % 24}h` : `${hours}h`;
}

const LazyBotEditorModal = lazy(() =>
  import("@/v2/components/BotEditorModal").then((m) => ({ default: m.BotEditorModal }))
);
const loadInstanceDialogs = () => import("@/components/catos/instance-dialogs");
const LazyStopDialog = lazy(() => loadInstanceDialogs().then((m) => ({ default: m.StopDialog })));
const LazyEnableDialog = lazy(() => loadInstanceDialogs().then((m) => ({ default: m.EnableDialog })));

type SubTab = "bots" | "positions" | "orders";

/**
 * CatOS v2 Bot、持倉與委託卡片
 * - 清單以真實後端策略 Bot（StrategyInstance / localBots）為唯一資料來源，計數與運行數完全一致
 * - 每台 Bot 套用本機外觀設定（Atlas / Orion / Polaris / Vault 或自訂名稱、圖示、顏色），跨卡片同步聯動
 * - 每列右側收斂為「累計損益＋⋯ 操作選單」，啟停與平倉維持原本安全確認與實盤示範模式唯讀鎖
 */
export const V2StrategiesCard = memo(function V2StrategiesCard() {
  const { navigate } = useRouter();
  const pf = usePortfolioDashboard();
  const pfData = pf?.data ?? null;
  const nowMs = useNow(5_000);
  const freshness = useMemo(
    () =>
      pf
        ? derivePortfolioFreshness({
            fetchedAt: pf.fetchedAt,
            error: pf.error,
            loading: pf.loading,
            showcase: pf.showcase,
            hydratedFromCache: pf.hydratedFromCache,
            pollMs: pf.pollMs,
            nowMs,
            hasData: Boolean(pfData),
          })
        : null,
    [pf, pfData, nowMs]
  );

  const localBots = useCatStore((s) => s.bots);
  const positions = useCatStore((s) => s.positions);

  const rosterBots = useV2BotRosterStore((s) => s.bots);
  const focusedStrategyId = useV2WorkspaceStore((s) => s.focusedStrategyId);
  const masked = useV2WorkspaceStore((s) => s.privacyMasked);
  const lang = useV2ThemeStore((s) => s.config.language);
  const isZh = lang !== "en";

  const wrapRef = useRef<HTMLDivElement>(null);
  const stableSize = useStableSize(wrapRef, { width: 520, height: 320 }, 2);
  const isNarrowW = stableSize.width < 380;
  const isSuperNarrowW = stableSize.width < 330;
  const isWide = stableSize.width >= WIDE_MIN_WIDTH;
  const showLegsCol = stableSize.width >= LEGS_COL_MIN_WIDTH;
  const wideCols = showLegsCol ? WIDE_COLS_FULL : WIDE_COLS_MID;
  const [isCompactH, setIsCompactH] = useState(false);
  useEffect(() => {
    const h = stableSize.height;
    if (h <= 0) return;
    setIsCompactH((prev) => (prev ? h < 246 : h < 230));
  }, [stableSize.height]);

  const [subTab, setSubTab] = useState<SubTab>("bots");
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [editingBot, setEditingBot] = useState<V2TraderBot | null>(null);
  const [stopTarget, setStopTarget] = useState<StrategyInstance | null>(null);
  const [enableTarget, setEnableTarget] = useState<StrategyInstance | null>(null);

  const botByStrategy = useMemo(() => {
    const map = new Map<string, V2TraderBot>();
    for (const b of rosterBots) {
      if (b.strategyId) map.set(b.strategyId, b);
    }
    return map;
  }, [rosterBots]);

  // 提供給外觀彈窗的策略名稱對照
  const availableStrategies = useMemo(() => {
    if (pfData && pfData.instances.length > 0) {
      return pfData.instances.map((i) => ({
        id: i.strategy_id,
        label: STRATEGY_SHORT_NAME[i.strategy_id] ?? i.label,
        state: i.state,
      }));
    }
    if (localBots.length > 0) {
      return localBots.map((b) => ({
        id: b.strategy_id,
        label: `${b.strategy_id} · ${b.symbol}`,
        state: b.state,
      }));
    }
    return Object.entries(STRATEGY_SHORT_NAME).map(([id, label]) => ({ id, label }));
  }, [pfData, localBots]);

  const held = useMemo(() => (pfData ? heldRows(pfData) : []), [pfData]);
  const equity = useMemo(() => (pfData ? portfolioFigures(pfData).equity : null), [pfData]);
  const pendingOrders = pfData?.account?.pending_orders ?? [];
  // 未停止的 Bot 依累計報酬率排名（報酬率不明者殿後），已停止退居最下方
  const realInstances = useMemo(() => {
    const list = pfData?.instances ?? [];
    const pctOf = (i: StrategyInstance) => {
      const cap = strategyCapital(i, equity);
      return cap !== null && cap > 0 ? (toPlotNumber(i.pnl_usdt) / cap) * 100 : null;
    };
    return [...list].sort((a, b) => {
      const sa = a.state === "stopped" ? 1 : 0;
      const sb = b.state === "stopped" ? 1 : 0;
      if (sa !== sb) return sa - sb;
      const pa = pctOf(a);
      const pb = pctOf(b);
      if (pa === null && pb === null) return 0;
      if (pa === null) return 1;
      if (pb === null) return -1;
      return pb - pa;
    });
  }, [pfData, equity]);
  const rankById = useMemo(() => {
    const m = new Map<string, number>();
    let n = 0;
    for (const i of realInstances) if (i.state !== "stopped") m.set(i.strategy_id, ++n);
    return m;
  }, [realInstances]);
  // OKX 帳戶合併部位（均價、強平價），展開明細的持倉表參考用
  const accountPosByInst = useMemo(() => {
    const m = new Map<string, NonNullable<NonNullable<typeof pfData>["attribution"][number]["position"]>>();
    for (const a of pfData?.attribution ?? []) if (a.position) m.set(a.inst_id, a.position);
    return m;
  }, [pfData]);
  const nextRunMs = useMemo(() => {
    const sch = pfData?.scheduler;
    if (!sch?.enabled || !sch.next_run_at) return null;
    const t = Date.parse(sch.next_run_at);
    return Number.isFinite(t) ? t : null;
  }, [pfData]);

  // 共用刻度走勢：視窗起點取各 Bot 曲線起點的最晚者（後端每台只留最近 400 點），終點為現在並補上目前損益
  const sharedSpark = useMemo(() => {
    if (!isWide || !pfData) return null;
    const end = nowMs;
    const prepared: Array<{ sid: string; cap: number; pts: PctPoint[]; cur: number }> = [];
    for (const inst of realInstances) {
      if (inst.state === "stopped") continue;
      const cap = strategyCapital(inst, equity);
      if (cap === null || cap <= 0) continue;
      const pts: PctPoint[] = (inst.pnl_curve ?? [])
        .map(([t, v]) => [Date.parse(t), toPlotNumber(v)] as PctPoint)
        .filter(([t, v]) => Number.isFinite(t) && Number.isFinite(v) && t <= end);
      prepared.push({ sid: inst.strategy_id, cap, pts, cur: toPlotNumber(inst.pnl_usdt) });
    }
    const starts = prepared.filter((p) => p.pts.length > 0).map((p) => p.pts[0][0]);
    if (starts.length === 0) return null;
    const start = Math.max(...starts);
    if (!(end > start)) return null;
    let lo = 0;
    let hi = 0;
    const byId = new Map<string, PctPoint[]>();
    for (const p of prepared) {
      const before = p.pts.filter(([t]) => t < start);
      const series: PctPoint[] = [];
      if (before.length > 0) series.push([start, before[before.length - 1][1]]);
      for (const pt of p.pts) if (pt[0] >= start) series.push(pt);
      if (Number.isFinite(p.cur)) series.push([end, p.cur]);
      if (series.length < 2) continue;
      const pct = series.map(([t, v]) => [t, (v / p.cap) * 100] as PctPoint);
      for (const [, v] of pct) {
        lo = Math.min(lo, v);
        hi = Math.max(hi, v);
      }
      byId.set(p.sid, pct);
    }
    const pad = (hi - lo) * 0.08 || 0.5;
    const hours = (end - start) / 3_600_000;
    const label = hours < 48 ? `近 ${Math.max(1, Math.round(hours))}h` : `近 ${Math.round(hours / 24)} 天`;
    return { start, end, lo: lo - pad, hi: hi + pad, byId, label };
  }, [isWide, pfData, realInstances, equity, nowMs]);
  const totalBotCount = pf ? realInstances.length : localBots.length;
  const runningCount = pf
    ? realInstances.filter((i) => i.state === "running").length
    : localBots.filter((b) => b.state === "running").length;

  const isShowcaseLocked = Boolean(pf?.showcase);
  const showcaseReason = "OKX 實盤硬鎖示範模式（唯讀，不送出委託）";

  return (
    <div ref={wrapRef} className="flex h-full min-h-0 flex-col">
      {/* 卡片標頭：統一 V2CardHeader（44px 單行無硬底線、固定系統狀態色 --ok/--bad、窄卡隱藏副標防折成 76px） */}
      <V2CardHeader
        compact={isCompactH}
        title={isZh ? "Bot策略持倉" : "Bot Strategies & Positions"}
        subtitle={
          !isNarrowW ? (
            <span
              className="inline-flex items-center gap-1.5 text-t1 font-medium shrink-0"
              style={{
                color: freshness?.isOffline
                  ? "var(--bad)"
                  : freshness?.isStale
                  ? "var(--v2-warn)"
                  : runningCount > 0
                  ? "var(--ok)"
                  : "var(--v2-muted)",
              }}
            >
              <span
                className="size-1.5 rounded-full shrink-0"
                style={{
                  background: freshness?.isOffline
                    ? "var(--bad)"
                    : freshness?.isStale
                    ? "var(--v2-warn)"
                    : runningCount > 0
                    ? "var(--ok)"
                    : "var(--v2-dim)",
                }}
              />
              <span>
                <span className="v2-num">{runningCount}</span> 運行
              </span>
              {isWide && nextRunMs !== null && (
                <span
                  className="ml-1.5 font-normal text-muted-foreground whitespace-nowrap"
                  data-testid="v2-bot-next-run"
                  title="四台 Bot 共用同一個每日調倉排程"
                >
                  下次調倉 <span className="v2-num">{formatDateTime(nextRunMs)}</span>
                </span>
              )}
            </span>
          ) : undefined
        }
        leftExtra={
          freshness && (freshness.isOffline || freshness.isStale) && freshness.badgeLabel ? (
            <button
              type="button"
              data-no-drag
              data-testid="v2-strategies-freshness-badge"
              onClick={() => pf?.reload()}
              title={freshness.alertMessage ?? freshness.badgeLabel}
              className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-t1 font-medium cursor-pointer shrink-0"
              style={{
                background: freshness.isOffline ? "var(--bad-soft)" : "rgba(224,168,75,0.16)",
                color: freshness.isOffline ? "var(--bad)" : "var(--v2-warn)",
              }}
            >
              {freshness.isOffline ? (
                <WifiOff className="size-3 shrink-0" />
              ) : (
                <AlertTriangle className="size-3 shrink-0" />
              )}
              <span>{freshness.badgeLabel}</span>
            </button>
          ) : undefined
        }
        right={
          <div className="v2-seg shrink-0" role="tablist">
            {(
              [
                { id: "bots", label: "Bot", count: totalBotCount },
                { id: "positions", label: "持倉", count: pf ? held.length : positions.length },
                { id: "orders", label: "委託", count: pendingOrders.length },
              ] as const
            ).map((t) => {
              const on = subTab === t.id;
              return (
                <button
                  key={t.id}
                  type="button"
                  role="tab"
                  aria-selected={on}
                  data-active={on}
                  onClick={() => setSubTab(t.id)}
                  className={`v2-seg-btn ${isSuperNarrowW ? "!px-1.5" : ""}`}
                >
                  <span>{t.label}</span>
                  <TabCount value={t.count} active={on} />
                </button>
              );
            })}
          </div>
        }
      />

      {/* 內容區：純淨無盒透明列表（平常零灰盒，僅 hover 或聚焦時柔和浮亮） */}
      <div
        className={`v2-scroll flex-1 min-h-0 overflow-y-auto overscroll-contain ${
          isCompactH ? "px-3 pb-2 pt-0.5" : "px-3.5 pb-3 pt-1"
        } ${subTab === "bots" && isWide && pfData ? "flex flex-col" : "space-y-0.5"}`}
      >
        {pfData && freshness?.alertMessage && (
          <div
            role={freshness.isOffline ? "alert" : "status"}
            data-testid="v2-strategies-error-alert"
            className="mb-1 flex items-center justify-between gap-2 rounded-md px-2.5 py-1.5 text-t1"
            style={{
              background: freshness.isOffline ? "var(--bad-soft)" : "rgba(224, 168, 75, 0.12)",
              border: `1px solid ${
                freshness.isOffline ? "rgba(240, 90, 103, 0.35)" : "rgba(224, 168, 75, 0.35)"
              }`,
              color: freshness.isOffline ? "var(--bad)" : "var(--v2-warn)",
            }}
          >
            <span className="truncate">{freshness.alertMessage}</span>
          </div>
        )}

        {subTab === "bots" && (
          <>
            {pf && !pfData ? (
              <div className="p-6 text-center text-t2 text-muted-foreground" role={pf.error ? "alert" : undefined}>
                {pf.loading ? "正在載入 Bot 狀態…" : pf.error ? `連線中斷：${pf.error}` : "尚無運行中的 Bot"}
              </div>
            ) : pf ? (
              <>
                {realInstances.length === 0 ? (
                  <div className="p-6 text-center text-t2 text-muted-foreground">
                    目前沒有已部署的 Bot，可前往策略中心啟用
                  </div>
                ) : (
                  <>
                  {isWide && (
                    <div
                      data-testid="v2-bot-table-head"
                      className="grid flex-none items-center gap-3.5 px-2.5 pb-1 text-t1 text-muted-foreground/70"
                      style={{ gridTemplateColumns: wideCols }}
                    >
                      <span aria-hidden />
                      <span aria-hidden />
                      <span>Bot</span>
                      {showLegsCol && <span>當前持倉</span>}
                      <span className="text-right">配置資金</span>
                      <span
                        className="truncate"
                        title="每台 Bot 的累計報酬率畫在同一段時間、同一個刻度，上下可直接比較"
                      >
                        {showLegsCol ? "報酬走勢" : "走勢"}
                        {sharedSpark ? ` · ${sharedSpark.label}` : ""}
                        {showLegsCol ? " · 同一刻度" : ""}
                      </span>
                      <span className="text-right">累計報酬</span>
                      <span aria-hidden />
                    </div>
                  )}
                  <div className={isWide ? "flex flex-1 flex-col gap-1.5" : "contents"}>
                  {realInstances.map((inst) => {
                    const sid = inst.strategy_id;
                    const stratName = STRATEGY_SHORT_NAME[sid] ?? inst.label ?? sid;
                    const profile = resolveBotDisplayProfile(sid, rosterBots, {
                      label: stratName,
                      role: inst.meta?.summary,
                      color: STRATEGY_COLOR[sid],
                    });
                    const st = instanceStatus(inst);
                    const pnl = toPlotNumber(inst.pnl_usdt);
                    const notional = strategyNotional(inst, pfData?.account?.marks);
                    const legs = strategyLegs(inst, pfData?.account?.marks);
                    const expanded = expandedId === sid;
                    const focused = focusedStrategyId === sid;
                    const capital = strategyCapital(inst, equity);
                    const pnlPct = capital !== null && capital > 0 ? (pnl / capital) * 100 : null;
                    const stopped = inst.state === "stopped";
                    const rank = rankById.get(sid) ?? null;
                    const runtime = stopped ? null : fmtRuntime(inst.started_at, nowMs);
                    const [nameMain, nameRole] = profile.name.split(" · ", 2);
                    const dimStyle = stopped ? { opacity: 0.5 } : undefined;
                    const pnlColor =
                      pnl > 0 ? "var(--v2-up)" : pnl < 0 ? "var(--v2-down)" : "var(--v2-fg)";
                    const statusChip = (
                      <span
                        className="rounded px-1.5 py-0.5 text-t1 font-medium shrink-0 whitespace-nowrap"
                        style={{
                          background:
                            st.tone === "ok"
                              ? "var(--ok-soft)"
                              : st.tone === "bad"
                              ? "var(--bad-soft)"
                              : "rgba(244,236,220,0.08)",
                          color:
                            st.tone === "ok"
                              ? "var(--ok)"
                              : st.tone === "bad"
                              ? "var(--bad)"
                              : "var(--v2-muted)",
                        }}
                      >
                        {st.label}
                      </span>
                    );
                    const actionMenu = (
                      <BotRowActionMenu
                        strategyId={sid}
                        botName={profile.name}
                        instance={inst}
                        disabled={isShowcaseLocked}
                        disabledReason={showcaseReason}
                        onChanged={() => pf.reload()}
                        onOpenDetail={() => navigate(`/strategy/${sid}`)}
                        onEditAppearance={() => setEditingBot(profile)}
                        onRequestEnable={(target) => setEnableTarget(target)}
                        onRequestStop={(target) => setStopTarget(target)}
                      />
                    );

                    return (
                      <div
                        key={sid}
                        data-testid={`v2-bot-row-${sid}`}
                        className={
                          isWide
                            ? "flex flex-col justify-center rounded-[10px] transition-colors"
                            : "rounded-lg overflow-hidden transition-colors"
                        }
                        style={
                          isWide
                            ? {
                                flex: expanded ? "0 0 auto" : stopped ? "0.65 1 0" : "1 1 0",
                                minHeight: isCompactH ? 48 : 58,
                                maxHeight: expanded ? undefined : 104,
                                background: focused
                                  ? `linear-gradient(90deg, ${profile.color}18 0%, rgba(255,255,255,0.028) 100%)`
                                  : "rgba(255,255,255,0.028)",
                                boxShadow: focused ? `inset 2px 0 0 ${profile.color}` : undefined,
                              }
                            : {
                                background: focused
                                  ? `linear-gradient(90deg, ${profile.color}18 0%, rgba(255,255,255,0.02) 100%)`
                                  : "transparent",
                                boxShadow: focused ? `inset 2px 0 0 ${profile.color}` : undefined,
                              }
                        }
                      >
                        {isWide ? (
                          <div
                            data-testid={`v2-bot-wide-row-${sid}`}
                            className="grid items-center gap-3.5 px-2.5 py-1.5"
                            style={{ gridTemplateColumns: wideCols }}
                          >
                            <span
                              aria-hidden
                              data-testid={`v2-bot-chevron-${sid}`}
                              onClick={() => setExpandedId(expanded ? null : sid)}
                              className="inline-flex cursor-pointer items-center justify-center text-muted-foreground hover:text-foreground"
                            >
                              {expanded ? (
                                <ChevronDown className="size-3.5 shrink-0" />
                              ) : (
                                <ChevronRight className="size-3.5 shrink-0" />
                              )}
                            </span>
                            <span
                              data-testid={`v2-bot-rank-${sid}`}
                              className="v2-num inline-flex size-[18px] items-center justify-center rounded-[5px] text-t1 text-muted-foreground"
                              style={{ background: "rgba(255,255,255,0.05)", ...dimStyle }}
                              title={rank ? `累計報酬率排名第 ${rank}` : "已停止，不列入排名"}
                            >
                              {rank ?? "–"}
                            </span>

                            <button
                              type="button"
                              onClick={() => setExpandedId(expanded ? null : sid)}
                              aria-expanded={expanded}
                              aria-label={`${expanded ? "收合" : "展開"} ${profile.name} 詳情`}
                              className="flex min-w-0 items-center gap-2.5 text-left cursor-pointer"
                              style={dimStyle}
                            >
                              <BotAvatarBadge
                                icon={profile.icon}
                                color={profile.color}
                                size={isCompactH ? "sm" : "md"}
                              />
                              <div className="min-w-0 flex-1">
                                <div className="flex items-center gap-1.5 min-w-0">
                                  <span className="text-t3 font-semibold text-foreground truncate">
                                    {nameMain}
                                    {nameRole && showLegsCol && (
                                      <span className="text-t2 font-normal text-muted-foreground">
                                        {" "}
                                        · {nameRole}
                                      </span>
                                    )}
                                  </span>
                                  {statusChip}
                                </div>
                                <div className="mt-0.5 text-t1 text-muted-foreground truncate">
                                  <span style={{ color: profile.color }}>{stratName}</span>
                                  {showLegsCol && (
                                    <>
                                      {" "}
                                      · <span className="v2-num">{inst.multiplier}x</span> · 運行{" "}
                                      <span className="v2-num">{runtime ?? "—"}</span>
                                    </>
                                  )}
                                </div>
                              </div>
                            </button>

                            {showLegsCol && (
                              <div
                                className="min-w-0 overflow-hidden whitespace-nowrap"
                                data-testid={`v2-bot-legs-${sid}`}
                                style={dimStyle}
                              >
                                {stopped ? (
                                  <span className="text-t2 text-muted-foreground">—</span>
                                ) : legs.length === 0 ? (
                                  <span className="text-t2 text-muted-foreground">空倉待命</span>
                                ) : (
                                  <>
                                    {legs.slice(0, 2).map((leg) => (
                                      <span
                                        key={leg.instId}
                                        className="v2-num mr-1 inline-flex items-center gap-1 rounded px-1.5 py-px text-t1"
                                        style={{
                                          background: "rgba(255,255,255,0.04)",
                                          border: "1px solid rgba(255,255,255,0.06)",
                                        }}
                                      >
                                        <span
                                          className="font-semibold"
                                          style={{ color: leg.side === "long" ? "var(--v2-up)" : "var(--v2-down)" }}
                                        >
                                          {leg.side === "long" ? "多" : "空"}
                                        </span>
                                        <span className="text-foreground">{leg.coin}</span>
                                      </span>
                                    ))}
                                    {legs.length > 2 && (
                                      <span
                                        className="v2-num inline-flex items-center rounded px-1.5 py-px text-t1 text-muted-foreground"
                                        style={{
                                          background: "rgba(255,255,255,0.04)",
                                          border: "1px solid rgba(255,255,255,0.06)",
                                        }}
                                      >
                                        +{legs.length - 2}
                                      </span>
                                    )}
                                  </>
                                )}
                              </div>
                            )}

                            <div className="min-w-0 text-right v2-num" style={dimStyle}>
                              <div className="text-t2 text-foreground truncate">
                                {masked ? "••••" : fmtUsdt(capital, { digits: 0 }) ?? "—"}
                              </div>
                              <div className="text-t1 text-muted-foreground truncate">
                                名目 {masked ? "••••" : stopped ? "—" : fmtUsdt(notional, { digits: 0 }) ?? "—"}
                                {showLegsCol && <> · {inst.alloc_pct}%</>}
                              </div>
                            </div>

                            <div
                              className="min-w-0"
                              style={dimStyle}
                              data-testid={`v2-bot-spark-${sid}`}
                              title="累計報酬率走勢（與其他 Bot 同一段時間、同一刻度）"
                            >
                              {sharedSpark && !masked ? (
                                <SharedPnlSparkline
                                  points={sharedSpark.byId.get(sid) ?? []}
                                  start={sharedSpark.start}
                                  end={sharedSpark.end}
                                  lo={sharedSpark.lo}
                                  hi={sharedSpark.hi}
                                  color={pnlColor}
                                />
                              ) : (
                                <div className="flex h-10 items-center justify-center text-t1 text-muted-foreground/60">—</div>
                              )}
                            </div>

                            <div className="min-w-0 text-right v2-num" style={dimStyle}>
                              <div
                                className="text-t4 font-semibold truncate"
                                style={{ color: pnlPct === null ? "var(--v2-muted)" : pnlColor }}
                                title="累計損益 ÷ 目前分配資金（帳戶權益 × 配比）"
                              >
                                {masked ? "••••" : pnlPct === null ? "—" : fmtPct(pnlPct, { sign: true })}
                              </div>
                              <div className="text-t1 truncate" style={{ color: pnlColor }}>
                                {masked ? "••••" : fmtUsdt(pnl, { sign: true }) ?? "$0.00"}
                              </div>
                            </div>

                            <div className="flex justify-end" data-no-drag>
                              {actionMenu}
                            </div>
                          </div>
                        ) : (
                        <div
                          className={`flex items-center justify-between gap-2 hover:bg-white/[0.04] transition-colors rounded-lg ${
                            isCompactH ? "px-2.5 py-1.5" : "px-3 py-2.5 sm:gap-3"
                          }`}
                        >
                          <button
                            type="button"
                            onClick={() => setExpandedId(expanded ? null : sid)}
                            aria-expanded={expanded}
                            className={`flex flex-1 min-w-0 items-center text-left cursor-pointer ${
                              isCompactH ? "gap-2" : "gap-2.5"
                            }`}
                          >
                            {expanded ? (
                              <ChevronDown className="size-3.5 shrink-0 text-muted-foreground" />
                            ) : (
                              <ChevronRight className="size-3.5 shrink-0 text-muted-foreground" />
                            )}
                            <BotAvatarBadge
                              icon={profile.icon}
                              color={profile.color}
                              size={isCompactH ? "sm" : "md"}
                            />
                            <div className="min-w-0 flex-1">
                              <div className="flex items-center gap-2 min-w-0">
                                <span className="text-t3 font-semibold text-foreground truncate">
                                  {profile.name}
                                </span>
                                {statusChip}
                              </div>

                              <div className="mt-0.5 text-t1 text-muted-foreground truncate">
                                {stratName} ·{" "}
                                {stopped ? (
                                  "已停止"
                                ) : (
                                  <>
                                    運行 <span className="v2-num">{runtime ?? "—"}</span>
                                  </>
                                )}
                              </div>
                            </div>
                          </button>

                          <div className="ml-auto flex items-center gap-1.5 shrink-0" data-no-drag>
                            <div className="v2-num text-right" title="累計報酬率／累計損益">
                              <div
                                className="text-t3 font-semibold"
                                style={{ color: pnlPct === null ? "var(--v2-muted)" : pnlColor }}
                              >
                                {masked ? "••••" : pnlPct === null ? "—" : fmtPct(pnlPct, { sign: true })}
                              </div>
                              <div className="text-t1" style={{ color: pnlColor }}>
                                {masked ? "••••" : fmtUsdt(pnl, { sign: true }) ?? "$0.00"}
                              </div>
                            </div>
                            {actionMenu}
                          </div>
                        </div>
                        )}

                        {expanded && (
                          <div
                            className="mx-3 mb-2.5 mt-0.5 pt-2.5 space-y-2.5"
                            style={{ borderTop: "1px solid rgba(255, 255, 255, 0.055)" }}
                            data-testid={`v2-bot-detail-${sid}`}
                          >
                            {/* 策略資訊格（參考交易所 Bot 詳情：標籤在上、數值在下） */}
                            <div
                              className="grid gap-x-4 gap-y-2"
                              style={{ gridTemplateColumns: "repeat(auto-fit, minmax(120px, 1fr))" }}
                              data-testid={`v2-bot-detail-meta-${sid}`}
                            >
                              {[
                                { k: "執行策略", v: <>{stratName} <span className="text-muted-foreground">({sid})</span></> },
                                { k: "角色定位", v: profile.role },
                                { k: "運行時長", v: stopped ? "已停止" : runtime ?? "—", num: true },
                                { k: "配比 / 倍率", v: `${inst.alloc_pct}% · ${inst.multiplier}x`, num: true },
                                {
                                  k: "最近調倉",
                                  v: inst.last_run ? (
                                    <>
                                      {formatDateTime(Date.parse(inst.last_run.ts))}{" "}
                                      <span style={{ color: inst.last_run.ok ? "var(--ok)" : "var(--bad)" }}>
                                        {inst.last_run.ok ? "正常" : inst.last_run.error ?? "異常"}
                                      </span>
                                    </>
                                  ) : (
                                    "—"
                                  ),
                                  num: true,
                                },
                              ].map((item) => (
                                <div key={item.k} className="min-w-0">
                                  <div className="text-t1 text-muted-foreground/75">{item.k}</div>
                                  <div className={`mt-0.5 text-t2 text-foreground truncate ${item.num ? "v2-num" : ""}`}>
                                    {item.v}
                                  </div>
                                </div>
                              ))}
                            </div>

                            {inst.meta?.summary && (
                              <p className="text-t1 text-muted-foreground leading-relaxed">{inst.meta.summary}</p>
                            )}

                            {/* 持倉表（參考交易所倉位列表：合約｜方向｜數量｜標記價格｜名目價值｜佔比｜均價｜強平價） */}
                            {legs.length > 0 ? (
                              <div className="overflow-x-auto rounded-md" style={{ border: "1px solid rgba(255,255,255,0.06)" }}>
                                <table className="w-full min-w-[560px] border-collapse text-t2" data-testid={`v2-bot-legs-table-${sid}`}>
                                  <thead>
                                    <tr className="text-t1 text-muted-foreground/75" style={{ background: "rgba(255,255,255,0.025)" }}>
                                      <th className="px-2.5 py-1.5 text-left font-normal">合約</th>
                                      <th className="px-2.5 py-1.5 text-left font-normal">方向</th>
                                      <th className="px-2.5 py-1.5 text-right font-normal">數量</th>
                                      <th className="px-2.5 py-1.5 text-right font-normal">標記價格</th>
                                      <th className="px-2.5 py-1.5 text-right font-normal">名目價值</th>
                                      <th className="px-2.5 py-1.5 text-right font-normal">佔比</th>
                                      <th
                                        className="px-2.5 py-1.5 text-right font-normal"
                                        title="OKX 帳戶合併部位的均價（多台 Bot 共用同一倉）"
                                      >
                                        帳戶均價
                                      </th>
                                      <th
                                        className="px-2.5 py-1.5 text-right font-normal"
                                        title="OKX 帳戶合併部位的強平價（全倉，多台 Bot 共用）"
                                      >
                                        強平價
                                      </th>
                                    </tr>
                                  </thead>
                                  <tbody className="v2-num">
                                    {legs.map((leg) => {
                                      const accPos = accountPosByInst.get(leg.instId);
                                      const mark =
                                        pfData?.account?.marks?.[leg.instId] ?? inst.last_marks?.[leg.instId] ?? null;
                                      const share =
                                        notional !== null && notional > 0 && leg.notional !== null
                                          ? (leg.notional / notional) * 100
                                          : null;
                                      const sideColor = leg.side === "long" ? "var(--v2-up)" : "var(--v2-down)";
                                      // OKX 對沒有強平風險的倉位回傳 0 或空字串，不能顯示成 $0
                                      const liqRaw = accPos?.liq_px ? Number(accPos.liq_px) : NaN;
                                      const liqPx = Number.isFinite(liqRaw) ? liqRaw : null;
                                      return (
                                        <tr key={leg.instId} style={{ borderTop: "1px solid rgba(255,255,255,0.045)" }}>
                                          <td className="px-2.5 py-1.5 whitespace-nowrap">
                                            <span className="font-semibold text-foreground">{leg.coin}</span>{" "}
                                            <span className="text-t1 text-muted-foreground">
                                              {leg.instId.endsWith("-SWAP") ? "永續" : "現貨"}
                                            </span>
                                          </td>
                                          <td className="px-2.5 py-1.5">
                                            <span
                                              className="rounded px-1.5 py-px text-t1 font-semibold"
                                              style={{
                                                color: sideColor,
                                                background: leg.side === "long" ? "var(--v2-up-soft)" : "var(--v2-down-soft)",
                                              }}
                                            >
                                              {leg.side === "long" ? "多" : "空"}
                                            </span>
                                          </td>
                                          <td className="px-2.5 py-1.5 text-right">
                                            {masked ? "••••" : fmtQty(Math.abs(leg.qty)) ?? "—"}{" "}
                                            <span className="text-t1 text-muted-foreground">{leg.coin}</span>
                                          </td>
                                          <td className="px-2.5 py-1.5 text-right">{fmtPrice(mark) ?? "—"}</td>
                                          <td className="px-2.5 py-1.5 text-right text-foreground">
                                            {masked ? "••••" : fmtUsdt(leg.notional) ?? "—"}
                                          </td>
                                          <td className="px-2.5 py-1.5 text-right text-muted-foreground">
                                            {share === null ? "—" : `${share.toFixed(1)}%`}
                                          </td>
                                          <td className="px-2.5 py-1.5 text-right text-muted-foreground">
                                            {fmtPrice(accPos?.avg_px) ?? "—"}
                                          </td>
                                          <td className="px-2.5 py-1.5 text-right text-muted-foreground">
                                            {liqPx !== null && liqPx > 0 ? fmtPrice(liqPx) : "—"}
                                          </td>
                                        </tr>
                                      );
                                    })}
                                  </tbody>
                                </table>
                              </div>
                            ) : (
                              <div
                                className="rounded-md px-2.5 py-2 text-t1 text-muted-foreground"
                                style={{ border: "1px dashed rgba(255,255,255,0.08)" }}
                              >
                                {stopped ? "已停止，沒有持倉" : "目前空倉，等待下次調倉"}
                              </div>
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })}
                  </div>
                  </>
                )}

                {/* 部署新 Bot 入口：淡色虛線列，直接前往策略中心 */}
                <button
                  type="button"
                  onMouseEnter={() => prefetchRoute("/strategies")}
                  onFocus={() => prefetchRoute("/strategies")}
                  onClick={() => navigate("/strategies")}
                  aria-label="前往策略中心部署新 Bot"
                  data-testid="v2-bot-deploy-link"
                  className={`${isWide ? "mt-2" : "mt-1"} flex w-full flex-none items-center gap-1.5 rounded-lg text-left text-t1 text-muted-foreground transition-colors hover:bg-white/[0.04] hover:text-foreground cursor-pointer ${
                    isCompactH ? "px-2.5 py-1.5" : "px-3 py-2"
                  }`}
                  style={{ border: "1px dashed rgba(255, 255, 255, 0.1)" }}
                >
                  <Plus className="size-3.5 shrink-0" />
                  <span>部署新 Bot</span>
                </button>
              </>
            ) : (
              <>
                {localBots.length === 0 ? (
                  <div className="p-6 text-center text-t2 text-muted-foreground">
                    目前沒有本機模擬 Bot
                  </div>
                ) : (
                  localBots.map((b) => {
                    const sid = b.strategy_id;
                    const profile = resolveBotDisplayProfile(sid, rosterBots, {
                      label: STRATEGY_SHORT_NAME[sid] ?? sid,
                      color: STRATEGY_COLOR[sid],
                    });
                    const isRunning = b.state === "running";
                    const expanded = expandedId === b.bot_id;

                    return (
                      <div
                        key={b.bot_id}
                        data-testid={`v2-bot-row-${b.bot_id}`}
                        className="rounded-lg overflow-hidden transition-colors"
                      >
                        <div
                          className={`flex items-center justify-between gap-2 hover:bg-white/[0.04] transition-colors rounded-lg ${
                            isCompactH ? "px-2.5 py-1.5" : "px-3 py-2.5 sm:gap-3"
                          }`}
                        >
                          <button
                            type="button"
                            onClick={() => setExpandedId(expanded ? null : b.bot_id)}
                            aria-expanded={expanded}
                            className={`flex flex-1 min-w-0 items-center text-left cursor-pointer ${
                              isCompactH ? "gap-2" : "gap-2.5"
                            }`}
                          >
                            {expanded ? (
                              <ChevronDown className="size-3.5 shrink-0 text-muted-foreground" />
                            ) : (
                              <ChevronRight className="size-3.5 shrink-0 text-muted-foreground" />
                            )}
                            <BotAvatarBadge
                              icon={profile.icon}
                              color={profile.color}
                              size={isCompactH ? "sm" : "md"}
                            />
                            <div className="min-w-0 flex-1">
                              <div className="flex items-center gap-2 min-w-0">
                                <span className="text-t3 font-semibold text-foreground truncate">
                                  {profile.name}
                                </span>
                                <span
                                  className="rounded px-1.5 py-0.5 text-t1 font-medium shrink-0 whitespace-nowrap"
                                  style={{
                                    background: isRunning ? "var(--ok-soft)" : "rgba(244,236,220,0.08)",
                                    color: isRunning ? "var(--ok)" : "var(--v2-muted)",
                                  }}
                                >
                                  {isRunning ? "運行中" : b.state}
                                </span>
                              </div>
                              <div className="mt-0.5 text-t1 text-muted-foreground truncate">
                                <span className="v2-num">{b.strategy_id}</span> ·{" "}
                                <span className="v2-num">{b.symbol}</span> · 持倉{" "}
                                <span className="v2-num">{b.position}</span>
                              </div>
                            </div>
                          </button>

                          <div className="ml-auto flex items-center gap-1.5 shrink-0" data-no-drag>
                            <BotRowActionMenu
                              strategyId={sid}
                              botName={profile.name}
                              instance={null}
                              onOpenDetail={() => navigate("/bots")}
                              onEditAppearance={() => setEditingBot(profile)}
                            />
                          </div>
                        </div>

                        {expanded && (
                          <div
                            className="mx-3 mb-2 mt-0.5 pt-2 text-t1 text-muted-foreground"
                            style={{ borderTop: "1px solid rgba(255, 255, 255, 0.055)" }}
                          >
                            角色定位：{profile.role} · Bot ID：<span className="v2-num">{b.bot_id}</span>
                          </div>
                        )}
                      </div>
                    );
                  })
                )}

                <button
                  type="button"
                  onClick={() => navigate("/bots")}
                  aria-label="管理本機模擬 Bot"
                  data-testid="v2-bot-deploy-link"
                  className={`mt-1 flex w-full items-center gap-1.5 rounded-lg text-left text-t1 text-muted-foreground transition-colors hover:bg-white/[0.04] hover:text-foreground cursor-pointer ${
                    isCompactH ? "px-2.5 py-1.5" : "px-3 py-2"
                  }`}
                  style={{ border: "1px dashed rgba(255, 255, 255, 0.1)" }}
                >
                  <Plus className="size-3.5 shrink-0" />
                  <span>管理本機模擬 Bot</span>
                </button>
              </>
            )}
          </>
        )}

        {subTab === "positions" && pf && (
          <>
            {held.length === 0 ? (
              <div className="p-6 text-center text-t2 text-muted-foreground">
                {pfData?.account ? "帳戶快照未列出持倉，請另核對委託與成交" : "尚未取得帳戶快照"}
              </div>
            ) : (
              held.map((row) => {
                const pos = row.position!;
                const qty = toPlotNumber(row.qty);
                const isLong = qty >= 0;
                const upl = toPlotNumber(pos.upl_usdt);
                const ratio = toPlotNumber(pos.upl_ratio) * 100;
                return (
                  <div
                    key={row.inst_id}
                    className="rounded-lg px-3 py-2.5 space-y-1.5 hover:bg-white/[0.04] transition-colors"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2 min-w-0">
                        <span className="text-t3 font-semibold text-foreground">
                          {coinOf(row.inst_id)}
                        </span>
                        <span
                          className="rounded px-1.5 py-0.5 text-t1 font-semibold"
                          style={{
                            background: isLong ? "var(--v2-up-soft)" : "var(--v2-down-soft)",
                            color: isLong ? "var(--v2-up)" : "var(--v2-down)",
                          }}
                        >
                          {isLong ? "多" : "空"} <span className="v2-num">{pos.lever}x</span>
                        </span>
                        <span className="text-t1 text-muted-foreground">
                          名目{" "}
                          <span className="v2-num">
                            {masked ? "••••" : fmtUsdt(Math.abs(toPlotNumber(pos.notional_usdt))) ?? "—"}
                          </span>
                        </span>
                      </div>

                      <div className="text-right v2-num shrink-0">
                        <span
                          className="text-t3 font-semibold"
                          style={{ color: upl >= 0 ? "var(--v2-up)" : "var(--v2-down)" }}
                        >
                          {masked ? "••••" : fmtUsdt(upl, { sign: true }) ?? "$0"}
                        </span>
                        <span className="ml-1.5 text-t1 text-muted-foreground">
                          ({ratio >= 0 ? "+" : ""}
                          {ratio.toFixed(2)}%)
                        </span>
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-2 text-t1 text-muted-foreground">
                      <span>
                        均價 <span className="v2-num">{pos.avg_px}</span> · 標記{" "}
                        <span className="v2-num">{pos.mark_px}</span> · 強平{" "}
                        <span className="v2-num">{pos.liq_px || "—"}</span>
                      </span>
                      {/* 跨 Bot 拆帳歸屬標籤 */}
                      {row.shares.length > 0 && (
                        <div className="flex flex-wrap items-center gap-1">
                          {row.shares.map((sh) => {
                            const ownerBot = botByStrategy.get(sh.strategy_id);
                            const chipColor =
                              ownerBot?.color ??
                              STRATEGY_COLOR[sh.strategy_id] ??
                              "var(--v2-accent)";
                            const chipLabel =
                              ownerBot?.name ??
                              STRATEGY_SHORT_NAME[sh.strategy_id] ??
                              sh.strategy_id;
                            return (
                              <span
                                key={sh.strategy_id}
                                className="inline-flex items-center gap-1 rounded px-1.5 py-0.5"
                                style={{ background: "rgba(244,236,220,0.06)" }}
                              >
                                <span
                                  className="size-1.5 rounded-full"
                                  style={{ background: chipColor }}
                                />
                                <span>{chipLabel}</span>
                              </span>
                            );
                          })}
                        </div>
                      )}
                    </div>
                  </div>
                );
              })
            )}
          </>
        )}

        {subTab === "positions" && !pf && (
          <>
            {positions.length === 0 ? (
              <div className="p-6 text-center text-t2 text-muted-foreground">本機模擬目前無持倉</div>
            ) : (
              positions.map((p) => (
                <div key={p.bot_id} className="flex items-center justify-between px-4 py-2.5 text-t2">
                  <div>
                    <div className="font-semibold text-foreground">
                      {p.symbol ?? p.inst_id ?? p.bot_id}
                    </div>
                    <div className="v2-num text-t1 text-muted-foreground">
                      數量 {p.position} · 均價 {p.average_entry ?? "—"}
                    </div>
                  </div>
                  <span className="v2-num text-foreground">{p.unrealized_pnl ?? "—"}</span>
                </div>
              ))
            )}
          </>
        )}

        {subTab === "orders" && (
          <>
            {pendingOrders.length === 0 ? (
              <div className="p-6 text-center text-t2 text-muted-foreground">目前沒有掛單委託</div>
            ) : (
              pendingOrders.map((ord) => (
                <div
                  key={ord.cl_ord_id}
                  className="flex items-center justify-between px-4 py-2.5 text-t2 v2-num"
                >
                  <div>
                    <span className="font-semibold text-foreground">{coinOf(ord.inst_id)}</span>
                    <span className="ml-2 text-t1 text-muted-foreground">
                      {ord.side} · {ord.ord_type}
                    </span>
                  </div>
                  <div className="text-right">
                    <div>
                      {ord.sz} @ {ord.px}
                    </div>
                    <div className="text-t1 text-muted-foreground">已成交 {ord.filled}</div>
                  </div>
                </div>
              ))
            )}
          </>
        )}
      </div>

      {/* 按需掛載之 Bot 外觀編輯彈窗 */}
      {editingBot && (
        <Suspense fallback={null}>
          <LazyBotEditorModal
            editingBot={editingBot}
            availableStrategies={availableStrategies}
            onClose={() => setEditingBot(null)}
          />
        </Suspense>
      )}

      {/* 按需掛載之停止／啟用安全確認彈窗（放卡片層級，確保下拉選單關閉後彈窗不會卸載） */}
      {pf && !isShowcaseLocked && stopTarget && (
        <Suspense fallback={null}>
          <LazyStopDialog
            instance={stopTarget}
            open={Boolean(stopTarget)}
            onOpenChange={(v) => {
              if (!v) setStopTarget(null);
            }}
            onDone={() => {
              setStopTarget(null);
              pf.reload();
            }}
          />
        </Suspense>
      )}
      {pf && !isShowcaseLocked && enableTarget && (
        <Suspense fallback={null}>
          <LazyEnableDialog
            instance={enableTarget}
            open={Boolean(enableTarget)}
            onOpenChange={(v) => {
              if (!v) setEnableTarget(null);
            }}
            onDone={() => {
              setEnableTarget(null);
              pf.reload();
            }}
            usedPct={pfData?.alloc_used_pct}
          />
        </Suspense>
      )}
    </div>
  );
});
