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
  fmtUsdt,
  heldRows,
  portfolioFigures,
  strategyCapital,
  strategyLegs,
  strategyNotional,
  strategyPnlCurve,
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

/** 寬卡對齊欄位：Bot｜當前持倉｜名目／配比｜走勢｜累計損益｜⋯ */
const WIDE_GRID_COLS =
  "minmax(150px, 1.7fr) minmax(104px, 1.2fr) minmax(88px, 0.9fr) minmax(72px, 96px) minmax(96px, 1fr) 28px";
const WIDE_MIN_WIDTH = 620;

/** 每台 Bot 的累計損益迷你走勢（直讀後端 pnl_curve；含零軸淡線） */
function BotPnlSparkline({ points, color }: { points: number[]; color: string }) {
  const valid = points.filter((p) => Number.isFinite(p));
  if (valid.length < 2) return null;
  const min = Math.min(0, ...valid);
  const max = Math.max(0, ...valid);
  const span = max - min || 1;
  const w = 100;
  const h = 24;
  const y = (v: number) => (h - 2 - ((v - min) / span) * (h - 4)).toFixed(2);
  const d = valid
    .map((p, i) => `${i === 0 ? "M" : "L"}${((i / (valid.length - 1)) * w).toFixed(2)},${y(p)}`)
    .join(" ");
  return (
    <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" className="h-full w-full overflow-visible">
      <line x1={0} x2={w} y1={y(0)} y2={y(0)} stroke="rgba(244,236,220,0.12)" strokeWidth={1} strokeDasharray="2 3" vectorEffect="non-scaling-stroke" />
      <path d={d} fill="none" stroke={color} strokeWidth={1.5} vectorEffect="non-scaling-stroke" strokeLinejoin="round" />
    </svg>
  );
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
  // 運行中 Bot 置頂、已暫停次之、已停止退居下方，維持原有相對順序
  const realInstances = useMemo(() => {
    const list = pfData?.instances ?? [];
    const rank = (state: StrategyInstance["state"]) =>
      state === "running" ? 0 : state === "paused" ? 1 : 2;
    return [...list].sort((a, b) => rank(a.state) - rank(b.state));
  }, [pfData]);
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
          isCompactH ? "px-3 pb-2 pt-0.5 space-y-0.5" : "px-3.5 pb-3 pt-1 space-y-0.5"
        }`}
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
                      className="grid items-center gap-3 px-3 pb-1 pt-0.5 text-t1 text-muted-foreground/70"
                      style={{ gridTemplateColumns: WIDE_GRID_COLS }}
                    >
                      <span className="pl-[22px]">Bot</span>
                      <span>當前持倉</span>
                      <span className="text-right">名目 / 配比</span>
                      <span className="text-center">走勢</span>
                      <span className="text-right">累計損益</span>
                      <span aria-hidden />
                    </div>
                  )}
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
                    const curve = isWide ? strategyPnlCurve(inst) : [];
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
                        className="rounded-lg overflow-hidden transition-colors"
                        style={{
                          background: focused
                            ? `linear-gradient(90deg, ${profile.color}18 0%, rgba(255,255,255,0.02) 100%)`
                            : "transparent",
                          boxShadow: focused ? `inset 2px 0 0 ${profile.color}` : undefined,
                        }}
                      >
                        {isWide ? (
                          <div
                            data-testid={`v2-bot-wide-row-${sid}`}
                            className={`grid items-center gap-3 hover:bg-white/[0.04] transition-colors rounded-lg ${
                              isCompactH ? "px-2.5 py-1.5" : "px-3 py-2"
                            }`}
                            style={{ gridTemplateColumns: WIDE_GRID_COLS }}
                          >
                            <button
                              type="button"
                              onClick={() => setExpandedId(expanded ? null : sid)}
                              aria-expanded={expanded}
                              className="flex min-w-0 items-center gap-2 text-left cursor-pointer"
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
                                <div className="mt-0.5 text-t1 text-muted-foreground truncate">{stratName}</div>
                              </div>
                            </button>

                            <div className="min-w-0 truncate text-t2 v2-num" data-testid={`v2-bot-legs-${sid}`}>
                              {inst.state === "stopped" && legs.length === 0 ? (
                                <span className="text-muted-foreground">—</span>
                              ) : legs.length === 0 ? (
                                <span className="text-muted-foreground">空倉待命</span>
                              ) : (
                                <>
                                  {legs.slice(0, 2).map((leg, i) => (
                                    <span key={leg.instId}>
                                      {i > 0 && <span className="text-muted-foreground"> · </span>}
                                      <span style={{ color: leg.side === "long" ? "var(--v2-up)" : "var(--v2-down)" }}>
                                        {leg.side === "long" ? "多" : "空"}
                                      </span>{" "}
                                      <span className="text-foreground font-medium">{leg.coin}</span>
                                    </span>
                                  ))}
                                  {legs.length > 2 && (
                                    <span className="text-muted-foreground"> +{legs.length - 2}</span>
                                  )}
                                </>
                              )}
                            </div>

                            <div className="min-w-0 text-right v2-num">
                              <div className="text-t2 text-foreground truncate">
                                {masked ? "••••" : fmtUsdt(notional, { digits: 0 }) ?? "—"}
                              </div>
                              <div className="text-t1 text-muted-foreground truncate">
                                {inst.alloc_pct}% · {inst.multiplier}x
                              </div>
                            </div>

                            <div
                              className="h-6 w-full"
                              aria-hidden
                              title="累計損益走勢（後端 pnl_curve）"
                            >
                              {curve.length >= 2 && !masked ? (
                                <BotPnlSparkline points={curve} color={pnlColor} />
                              ) : (
                                <div className="flex h-full items-center justify-center text-t1 text-muted-foreground/60">—</div>
                              )}
                            </div>

                            <div className="min-w-0 text-right v2-num" data-no-drag>
                              <div className="text-t3 font-semibold truncate" style={{ color: pnlColor }}>
                                {masked ? "••••" : fmtUsdt(pnl, { sign: true }) ?? "$0.00"}
                              </div>
                              <div
                                className="text-t1 truncate"
                                style={{ color: pnlPct === null ? "var(--v2-muted)" : pnlColor }}
                                title="累計損益 ÷ 目前分配資金（帳戶權益 × 配比）"
                              >
                                {masked ? "••••" : pnlPct === null ? "—" : fmtPct(pnlPct, { sign: true })}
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
                                {stratName} · <span className="v2-num">{inst.alloc_pct}%</span> ·{" "}
                                <span className="v2-num">{inst.multiplier}x</span> · 名目{" "}
                                <span className="v2-num">{masked ? "••••" : fmtUsdt(notional) ?? "$0"}</span>
                                {legs.length > 0 && (
                                  <>
                                    {" "}
                                    · <span className="v2-num">{legs.length}</span> 腿
                                  </>
                                )}
                              </div>
                            </div>
                          </button>

                          <div className="ml-auto flex items-center gap-1.5 shrink-0" data-no-drag>
                            <div
                              className="v2-num text-right text-t3 font-semibold"
                              title="累計損益"
                              style={{ color: pnlColor }}
                            >
                              {masked ? "••••" : fmtUsdt(pnl, { sign: true }) ?? "$0.00"}
                            </div>
                            {actionMenu}
                          </div>
                        </div>
                        )}

                        {expanded && (
                          <div
                            className="mx-3 mb-2 mt-0.5 pt-2 space-y-2"
                            style={{
                              borderTop: "1px solid rgba(255, 255, 255, 0.055)",
                            }}
                          >
                            <div className="flex flex-wrap items-center justify-between gap-2 text-t1 text-muted-foreground">
                              <span>角色定位：{profile.role}</span>
                              <span className="v2-num">
                                執行策略：{stratName} ({sid})
                              </span>
                            </div>

                            {inst.meta?.summary && (
                              <p className="text-t1 text-muted-foreground leading-relaxed">
                                {inst.meta.summary}
                              </p>
                            )}

                            {legs.length > 0 ? (
                              <div className="flex flex-wrap gap-1.5">
                                {legs.map((leg) => (
                                  <span
                                    key={leg.instId}
                                    className="v2-num inline-flex items-center gap-1.5 rounded-md px-2 py-0.5 text-t1"
                                    style={{
                                      border: "1px solid rgba(255,255,255,0.07)",
                                      background: "rgba(255,255,255,0.03)",
                                    }}
                                  >
                                    <span
                                      style={{
                                        color: leg.side === "long" ? "var(--v2-up)" : "var(--v2-down)",
                                      }}
                                    >
                                      {leg.side === "long" ? "多" : "空"}
                                    </span>
                                    <span className="text-foreground font-medium">{leg.coin}</span>
                                    <span className="text-muted-foreground">
                                      <span className="v2-num">
                                        {masked ? "••••" : fmtUsdt(leg.notional) ?? "—"}
                                      </span>
                                    </span>
                                  </span>
                                ))}
                              </div>
                            ) : (
                              <span className="text-t1 text-muted-foreground">
                                目前空倉等待下次調倉
                              </span>
                            )}

                            {inst.last_run && (
                              <div className="text-t1 text-muted-foreground">
                                最近調倉：
                                <span className="v2-num">
                                  {formatDateTime(Date.parse(inst.last_run.ts))}
                                </span>{" "}
                                · {inst.last_run.ok ? "正常" : inst.last_run.error ?? "異常"}
                              </div>
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })}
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
                  className={`mt-1 flex w-full items-center gap-1.5 rounded-lg text-left text-t1 text-muted-foreground transition-colors hover:bg-white/[0.04] hover:text-foreground cursor-pointer ${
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
                OKX 模擬盤目前無持倉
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
