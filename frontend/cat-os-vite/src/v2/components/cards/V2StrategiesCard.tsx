import { lazy, memo, Suspense, useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, ArrowUpRight, ChevronDown, ChevronRight, Crosshair, Pencil, Plus, WifiOff } from "lucide-react";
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
  fmtUsdt,
  heldRows,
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
  LOCAL_VIEW_GROUP_STORAGE_NOTICE,
  useV2BotRosterStore,
  type V2TraderBot,
} from "@/v2/store/v2BotRosterStore";
import { BotAvatarBadge } from "@/v2/components/BotAvatarBadge";
import { V2CardHeader } from "./V2CardShell";
import { V2Tooltip } from "@/v2/components/V2Tooltip";
import { TabCount } from "@/v2/components/TabCount";
import { InstanceActions } from "@/components/catos/instance-controls";

const LazyBotEditorModal = lazy(() =>
  import("@/v2/components/BotEditorModal").then((m) => ({ default: m.BotEditorModal }))
);

type SubTab = "bots" | "positions" | "orders";

/**
 * 需求 7（1A）：Bot 交易員與持倉卡片
 * - 第一級 Bot 交易員名冊（可自由新增 / 編輯 / 刪除 / 指派策略，同步於權益圖與圓餅圖）
 * - 自動聯動後端真實 StrategyInstance 運行狀態、配比、名目曝險、累計損益與各腿明細
 * - 未指派給任何 Bot 的後端策略亦會在底部提示，確保真實倉位零遺漏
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
  const setFocusedStrategyId = useV2WorkspaceStore((s) => s.setFocusedStrategyId);
  const masked = useV2WorkspaceStore((s) => s.privacyMasked);
  const lang = useV2ThemeStore((s) => s.config.language);
  const isZh = lang !== "en";

  const wrapRef = useRef<HTMLDivElement>(null);
  const stableSize = useStableSize(wrapRef, { width: 520, height: 320 }, 2);
  const isNarrowW = stableSize.width < 380;
  const isSuperNarrowW = stableSize.width < 330;
  const [isCompactH, setIsCompactH] = useState(false);
  useEffect(() => {
    const h = stableSize.height;
    if (h <= 0) return;
    setIsCompactH((prev) => (prev ? h < 246 : h < 230));
  }, [stableSize.height]);

  const [subTab, setSubTab] = useState<SubTab>("bots");
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [modalState, setModalState] = useState<
    | { open: false }
    | { open: true; editingBot: V2TraderBot | null; presetStrategyId?: string | null }
  >({ open: false });

  const instanceByStrategy = useMemo(() => {
    const map = new Map<string, StrategyInstance>();
    for (const inst of pfData?.instances ?? []) {
      map.set(inst.strategy_id, inst);
    }
    return map;
  }, [pfData]);

  const botByStrategy = useMemo(() => {
    const map = new Map<string, V2TraderBot>();
    for (const b of rosterBots) {
      if (b.strategyId) map.set(b.strategyId, b);
    }
    return map;
  }, [rosterBots]);

  // 尚未被任何 Bot 認領的後端策略實例（保障倉位零遺漏）
  const unassignedInstances = useMemo(() => {
    if (!pfData) return [];
    return pfData.instances.filter((inst) => !botByStrategy.has(inst.strategy_id));
  }, [pfData, botByStrategy]);

  // 提供給 BotEditorModal 選單的可用策略清單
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
  const pendingOrders = pfData?.account?.pending_orders ?? [];
  const runningCount = pf
    ? pfData?.instances.filter((i) => i.state === "running").length ?? 0
    : localBots.filter((b) => b.state === "running").length;

  const openCreateModal = (presetStrategyId?: string | null) => {
    setModalState({ open: true, editingBot: null, presetStrategyId: presetStrategyId ?? null });
  };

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
              {freshness.isOffline ? <WifiOff className="size-3 shrink-0" /> : <AlertTriangle className="size-3 shrink-0" />}
              <span>{freshness.badgeLabel}</span>
            </button>
          ) : undefined
        }
        right={
          <>
            <div className="v2-seg shrink-0" role="tablist">
              {(
                [
                  { id: "bots", label: "Bot", count: rosterBots.length },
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
          </>
        }
      />

      {/* 內容區：純淨無盒透明列表（平常零灰盒，僅 hover 或聚焦時柔和浮亮） */}
      <div
        className={`v2-scroll flex-1 min-h-0 overflow-y-auto ${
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
              border: `1px solid ${freshness.isOffline ? "rgba(240, 90, 103, 0.35)" : "rgba(224, 168, 75, 0.35)"}`,
              color: freshness.isOffline ? "var(--bad)" : "var(--v2-warn)",
            }}
          >
            <span className="truncate">{freshness.alertMessage}</span>
          </div>
        )}
        {subTab === "bots" && (
          <>
            <div
              data-testid="v2-roster-local-notice"
              className="px-2.5 pb-1 text-t1 text-muted-foreground/85 truncate"
              title={LOCAL_VIEW_GROUP_STORAGE_NOTICE}
            >
              {LOCAL_VIEW_GROUP_STORAGE_NOTICE}
            </div>
            {pf && !pfData ? (
              <div className="p-6 text-center text-t2 text-muted-foreground" role={pf.error ? "alert" : undefined}>
                {pf.loading ? "正在載入交易員與策略實例…" : pf.error ? `連線中斷：${pf.error}` : "尚無策略資料"}
              </div>
            ) : (
              <>
                {rosterBots.map((bot) => {
                  const inst = bot.strategyId ? instanceByStrategy.get(bot.strategyId) ?? null : null;
                  const localMatch =
                    !pf && bot.strategyId
                      ? localBots.find((b) => b.strategy_id === bot.strategyId) ?? null
                      : null;

                  const sid = bot.strategyId;
                  const st = inst
                    ? instanceStatus(inst)
                    : localMatch
                    ? {
                        label: localMatch.state === "running" ? "運行中" : localMatch.state,
                        tone: localMatch.state === "running" ? ("ok" as const) : ("muted" as const),
                      }
                    : { label: "待命", tone: "muted" as const };

                  const pnl = inst ? toPlotNumber(inst.pnl_usdt) : null;
                  const notional = inst ? strategyNotional(inst, pfData?.account?.marks) : null;
                  const legs = inst ? strategyLegs(inst, pfData?.account?.marks) : [];
                  const expanded = expandedId === bot.id;
                  const focused = Boolean(sid && focusedStrategyId === sid);
                  const stratName = sid
                    ? STRATEGY_SHORT_NAME[sid] ?? inst?.label ?? sid
                    : "未指派策略";

                  return (
                    <div
                      key={bot.id}
                      className="rounded-lg overflow-hidden transition-colors"
                      style={{
                        background: focused
                          ? `linear-gradient(90deg, ${bot.color}18 0%, rgba(255,255,255,0.02) 100%)`
                          : "transparent",
                        boxShadow: focused ? `inset 2px 0 0 ${bot.color}` : undefined,
                      }}
                    >
                      <div
                        className={`flex flex-wrap items-center justify-between gap-2 hover:bg-white/[0.04] transition-colors rounded-lg ${
                          isCompactH ? "px-2.5 py-1.5" : "px-3 py-2.5 sm:gap-3"
                        }`}
                      >
                        <button
                          type="button"
                          onClick={() => setExpandedId(expanded ? null : bot.id)}
                          aria-expanded={expanded}
                          className={`flex flex-1 min-w-[180px] items-center text-left cursor-pointer ${
                            isCompactH ? "gap-2" : "gap-2.5"
                          }`}
                        >
                          {expanded ? (
                            <ChevronDown className="size-3.5 shrink-0 text-muted-foreground" />
                          ) : (
                            <ChevronRight className="size-3.5 shrink-0 text-muted-foreground" />
                          )}
                          <BotAvatarBadge
                            icon={bot.icon}
                            color={bot.color}
                            size={isCompactH ? "sm" : "md"}
                          />
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center gap-2">
                              <span className="text-t3 font-semibold text-foreground truncate">
                                {bot.name}
                              </span>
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
                            </div>

                            {inst ? (
                              <div className="mt-0.5 text-t1 text-muted-foreground truncate">
                                {stratName} · 配比 <span className="v2-num">{inst.alloc_pct}%</span> · 倍率{" "}
                                <span className="v2-num">{inst.multiplier}x</span> · 名目{" "}
                                <span className="v2-num">{masked ? "••••" : fmtUsdt(notional) ?? "$0"}</span> ·{" "}
                                <span className="v2-num">{legs.length}</span> 腿
                              </div>
                            ) : localMatch ? (
                              <div className="mt-0.5 text-t1 text-muted-foreground truncate">
                                <span className="v2-num">{localMatch.strategy_id}</span> ·{" "}
                                <span className="v2-num">{localMatch.symbol}</span> · 持倉{" "}
                                <span className="v2-num">{localMatch.position}</span>
                              </div>
                            ) : (
                              <div className="mt-0.5 text-t1 text-muted-foreground truncate">
                                {bot.role} · 尚未關聯策略
                              </div>
                            )}
                          </div>
                        </button>

                        <div className="ml-auto flex flex-wrap items-center justify-end gap-1 shrink-0" data-no-drag>
                          {inst && pnl !== null ? (
                            <div className="text-right mr-1">
                              <div
                                className="v2-num text-t3 font-semibold"
                                style={{
                                  color:
                                    pnl > 0
                                      ? "var(--v2-up)"
                                      : pnl < 0
                                      ? "var(--v2-down)"
                                      : "var(--v2-fg)",
                                }}
                              >
                                {masked ? "••••" : fmtUsdt(pnl, { sign: true }) ?? "$0.00"}
                              </div>
                              {!isCompactH && !isNarrowW && (
                                <div className="text-t1 text-muted-foreground">累計損益</div>
                              )}
                            </div>
                          ) : (
                            <button
                              type="button"
                              onClick={() => setModalState({ open: true, editingBot: bot })}
                              className="mr-1 rounded px-2 py-0.5 text-t1 font-medium cursor-pointer"
                              style={{
                                border: "1px solid var(--v2-border-strong)",
                                color: "var(--v2-accent)",
                              }}
                            >
                              關聯策略
                            </button>
                          )}

                          {pf && inst && (
                            <InstanceActions
                              instance={inst}
                              usedPct={pfData?.alloc_used_pct}
                              onChanged={() => pf.reload()}
                              size="sm"
                              iconOnly
                              disabled={Boolean(pf.showcase)}
                              disabledReason="OKX 實盤硬鎖示範模式（唯讀，不送出委託）"
                            />
                          )}

                          {sid && inst && (
                            <V2Tooltip label={focused ? "取消聚焦" : `聚焦 ${bot.name}`} side="top">
                              <button
                                type="button"
                                onClick={() => setFocusedStrategyId(focused ? null : sid)}
                                aria-label={`於權益圖聚焦 ${bot.name}`}
                                className="grid size-7 place-items-center rounded-lg hover:bg-white/[0.08] transition-colors cursor-pointer"
                                style={{
                                  background: focused ? `${bot.color}22` : "transparent",
                                  color: focused ? bot.color : "var(--v2-muted)",
                                }}
                              >
                                <Crosshair className="size-3.5" />
                              </button>
                            </V2Tooltip>
                          )}

                          <V2Tooltip label={`編輯本機檢視分組 ${bot.name}`} side="top">
                            <button
                              type="button"
                              onClick={() => setModalState({ open: true, editingBot: bot })}
                              aria-label={`編輯本機檢視分組 ${bot.name}`}
                              className="grid size-7 place-items-center rounded-lg text-muted-foreground hover:text-foreground hover:bg-white/[0.08] transition-colors cursor-pointer"
                            >
                              <Pencil className="size-3.5" />
                            </button>
                          </V2Tooltip>

                          {sid && inst && (
                            <V2Tooltip label="策略詳情頁" side="top">
                              <button
                                type="button"
                                onMouseEnter={() => prefetchRoute(`/strategy/${sid}`)}
                                onFocus={() => prefetchRoute(`/strategy/${sid}`)}
                                onClick={() => navigate(`/strategy/${sid}`)}
                                aria-label={`開啟 ${bot.name} 策略詳情`}
                                className="grid size-7 place-items-center rounded-lg text-muted-foreground hover:text-foreground hover:bg-white/[0.08] transition-colors cursor-pointer"
                              >
                                <ArrowUpRight className="size-3.5" />
                              </button>
                            </V2Tooltip>
                          )}
                        </div>
                      </div>

                      {expanded && (
                        <div
                          className="mx-3 mb-2 mt-0.5 pt-2 space-y-2"
                          style={{
                            borderTop: "1px solid rgba(255, 255, 255, 0.055)",
                          }}
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2 text-t1 text-muted-foreground">
                            <span>角色定位：{bot.role}</span>
                            {sid && <span className="v2-num">執行引擎：{stratName} ({sid})</span>}
                          </div>

                          {inst?.meta?.summary && (
                            <p className="text-t1 text-muted-foreground leading-relaxed">
                              {inst.meta.summary}
                            </p>
                          )}

                          {inst ? (
                            legs.length > 0 ? (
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
                                      <span className="v2-num">{masked ? "••••" : fmtUsdt(leg.notional) ?? "—"}</span>
                                    </span>
                                  </span>
                                ))}
                              </div>
                            ) : (
                              <span className="text-t1 text-muted-foreground">
                                目前空倉等待下次調倉
                              </span>
                            )
                          ) : (
                            <span className="text-t1 text-muted-foreground">
                              此為本機檢視分組（僅儲存於瀏覽器），點擊右側「關聯策略」即可對應檢視既有後端策略
                            </span>
                          )}

                          {inst?.last_run && (
                            <div className="text-t1 text-muted-foreground">
                              最近調倉：<span className="v2-num">{formatDateTime(Date.parse(inst.last_run.ts))}</span> ·{" "}
                              {inst.last_run.ok ? "正常" : inst.last_run.error ?? "異常"}
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}

                {/* 新增分組是低頻動作：放清單尾端的淡色虛線列，不佔標頭視覺焦點（H2，2026-12-09） */}
                <button
                  type="button"
                  onClick={() => openCreateModal()}
                  aria-label="新增本機檢視分組"
                  title="僅儲存於瀏覽器，不建立真實交易 Bot"
                  data-testid="v2-roster-add-group"
                  className={`mt-1 flex w-full items-center gap-1.5 rounded-lg text-left text-t1 text-muted-foreground transition-colors hover:bg-white/[0.04] hover:text-foreground cursor-pointer ${
                    isCompactH ? "px-2.5 py-1.5" : "px-3 py-2"
                  }`}
                  style={{ border: "1px dashed rgba(255, 255, 255, 0.1)" }}
                >
                  <Plus className="size-3.5 shrink-0" />
                  <span>新增檢視分組</span>
                </button>

                {/* 未歸屬任何本機檢視分組的真實後端策略（防止真實倉位隱藏） */}
                {unassignedInstances.length > 0 && (
                  <div className="px-4 py-2.5 space-y-2" style={{ background: "rgba(244,236,220,0.015)" }}>
                    <div className="text-t1 font-medium text-muted-foreground">
                      尚未關聯本機檢視分組的策略（{unassignedInstances.length}）
                    </div>
                    {unassignedInstances.map((inst) => (
                      <div
                        key={inst.strategy_id}
                        className="flex items-center justify-between gap-2 rounded px-2.5 py-1.5"
                        style={{ border: "1px dashed var(--v2-border-strong)" }}
                      >
                        <div className="min-w-0">
                          <div className="text-t2 font-medium text-foreground truncate">
                            {STRATEGY_SHORT_NAME[inst.strategy_id] ?? inst.label}
                          </div>
                          <div className="text-t1 text-muted-foreground">
                            配比 <span className="v2-num">{inst.alloc_pct}%</span> · 損益{" "}
                            <span className="v2-num">
                              {masked ? "••••" : fmtUsdt(toPlotNumber(inst.pnl_usdt), { sign: true }) ?? "$0"}
                            </span>
                          </div>
                        </div>
                        <div className="flex flex-wrap items-center justify-end gap-1.5 shrink-0" data-no-drag>
                          {pf && (
                            <InstanceActions
                              instance={inst}
                              usedPct={pfData?.alloc_used_pct}
                              onChanged={() => pf.reload()}
                              size="sm"
                              iconOnly
                              disabled={Boolean(pf.showcase)}
                              disabledReason="OKX 實盤硬鎖示範模式（唯讀，不送出委託）"
                            />
                          )}
                          <button
                            type="button"
                            onClick={() => openCreateModal(inst.strategy_id)}
                            className="shrink-0 rounded px-2 py-1 text-t1 font-medium cursor-pointer"
                            style={{
                              border: "1px solid var(--v2-accent-ring)",
                              color: "var(--v2-accent)",
                            }}
                          >
                            建立本機分組檢視
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                )}

                {!pf && localBots.length > 0 && rosterBots.every((b) => !localBots.some((lb) => lb.strategy_id === b.strategyId)) && (
                  <div className="px-4 py-2.5 space-y-1.5" style={{ background: "rgba(244,236,220,0.015)" }}>
                    <div className="text-t1 font-medium text-muted-foreground">本機虛擬模擬實例</div>
                    {localBots.map((b) => (
                      <div key={b.bot_id} className="flex items-center justify-between gap-2 py-1">
                        <div className="min-w-0">
                          <div className="text-t2 font-semibold text-foreground truncate">
                            {b.strategy_id} · {b.symbol}
                          </div>
                          <div className="text-t1 text-muted-foreground">
                            狀態 <span className="v2-num">{b.state}</span> · 持倉 <span className="v2-num">{b.position}</span>
                          </div>
                        </div>
                        <button
                          type="button"
                          onClick={() => navigate("/bots")}
                          className="inline-flex items-center gap-1 text-t1 cursor-pointer"
                          style={{ color: "var(--v2-accent)" }}
                        >
                          <span>管理</span>
                          <ArrowUpRight className="size-3.5" />
                        </button>
                      </div>
                    ))}
                  </div>
                )}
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

      {modalState.open && (
        <Suspense fallback={null}>
          <LazyBotEditorModal
            editingBot={
              modalState.editingBot ??
              (modalState.presetStrategyId
                ? {
                    id: "",
                    name: "",
                    role: "",
                    icon: "cpu",
                    color: "#C8A96E",
                    strategyId: modalState.presetStrategyId,
                    createdAt: "",
                  }
                : null)
            }
            availableStrategies={availableStrategies}
            onClose={() => setModalState({ open: false })}
          />
        </Suspense>
      )}
    </div>
  );
});
