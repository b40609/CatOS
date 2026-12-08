import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  Activity,
  Bell,
  CheckCircle2,
  ChevronRight,
  Clock,
  ExternalLink,
  Radar,
  RefreshCw,
  ShieldAlert,
  X,
} from "lucide-react";
import { useRouter } from "@/lib/router";
import { useCatStore } from "@/state/catStore";
import { useIsMobile } from "@/hooks/use-mobile";
import { instancesApi, type InstancesResponse } from "@/adapters/strategy-instances-adapter";
import { fetchDemoBotOverview } from "@/adapters/demo-bot-api-adapter";
import {
  fetchIntelV2Cards,
  fetchIntelV2Status,
  fetchOpsStatus,
  type IntelV2CardItem,
  type IntelV2CardsResponse,
  type IntelV2StatusResponse,
  type OpsStatusResponse,
  type OptionalApiResult,
} from "@/adapters/ops-status-adapter";
import type { DemoBotOverviewDTO } from "@/contracts/demo-bot";
import { formatClock, formatDateTime } from "@/lib/format";
import { useV2WorkspaceStore, type V2SettingsTab } from "@/v2/store/v2WorkspaceStore";
import { useV2ThemeStore } from "@/v2/store/v2ThemeStore";
import { usePresence } from "@/v2/hooks/usePresence";
import { V2IconButton } from "./V2Tooltip";

type NotifTab = "alerts" | "activity" | "intel";

export interface SystemAlertItem {
  id: string;
  severity: "critical" | "warn" | "info";
  source: string;
  title: string;
  detail: string;
  actionLabel?: string;
  actionRoute?: string;
  actionSettingsTab?: V2SettingsTab;
}

interface ActivityFeedItem {
  id: string;
  tsMs: number | null;
  source: string;
  tone: "up" | "warn" | "bad" | "info";
  title: string;
  detail: string;
}

interface SharedNotifState {
  instances: InstancesResponse | null;
  demoBot: DemoBotOverviewDTO | null;
  opsStatus: OptionalApiResult<OpsStatusResponse> | null;
  restartRequired: boolean;
  intelCards: OptionalApiResult<IntelV2CardsResponse> | null;
  intelStatus: OptionalApiResult<IntelV2StatusResponse> | null;
  lastUpdated: string | null;
}

function buildSystemAlerts(
  killSwitch: ReturnType<typeof useCatStore.getState>["killSwitch"],
  conn: ReturnType<typeof useCatStore.getState>["connection"],
  st: SharedNotifState,
): SystemAlertItem[] {
  const items: SystemAlertItem[] = [];

  if (killSwitch?.engaged || st.instances?.kill_switch_engaged) {
    items.push({
      id: "kill-switch",
      severity: "critical",
      source: "共用總開關",
      title: "Kill-Switch 已觸發鎖定",
      detail: killSwitch?.engaged_record?.reason || "所有策略已禁止開新倉，須由你本人確認原因後解除。",
      actionLabel: "前往風控頁解除",
      actionRoute: "/risk",
    });
  }

  if (st.instances?.disaster_latched) {
    items.push({
      id: "portfolio-disaster-latch",
      severity: "critical",
      source: "四大策略組合",
      title: "極端日損防線已鎖定",
      detail: `當日回撤達門檻（-${st.instances.disaster_daily_loss_pct}%），已暫停新開倉，僅允許減倉或人工解鎖。`,
      actionLabel: "前往風控頁檢視",
      actionRoute: "/risk",
    });
  }

  if (conn.status === "error" || conn.status === "unavailable") {
    items.push({
      id: "backend-connection",
      severity: "critical",
      source: "本機服務",
      title: `本機後端連線異常（${conn.status}）`,
      detail: conn.detail || "請檢查 127.0.0.1:8770 服務是否正在執行。",
      actionLabel: "檢查連線設定",
      actionSettingsTab: "connection",
    });
  }

  if (st.demoBot?.current) {
    const cur = st.demoBot.current;
    if (cur.state === "running" && cur.unprotected) {
      items.push({
        id: "demo-bot-unprotected",
        severity: "critical",
        source: "單幣 Bot",
        title: "持倉未確認交易所端保底停損",
        detail: cur.unprotected_why ? `原因：${cur.unprotected_why}` : "持倉中但 OKX 保底停損尚未確認。",
        actionLabel: "查看單幣模擬盤",
        actionRoute: "/demo-bot",
      });
    }
    if (cur.state === "running" && cur.stale) {
      items.push({
        id: "demo-bot-stale",
        severity: "critical",
        source: "單幣 Bot",
        title: "單幣 Bot 心跳逾時無回應",
        detail: `run ${cur.run_id.slice(0, 8)} 超過預期時間未更新狀態。`,
        actionLabel: "查看單幣模擬盤",
        actionRoute: "/demo-bot",
      });
    }
  }

  if (st.instances) {
    const failedRunning = st.instances.instances.filter(
      (i) => (i.state === "running" || i.pending_run) && i.last_run && !i.last_run.ok,
    );
    for (const inst of failedRunning) {
      items.push({
        id: `inst-fail-${inst.strategy_id}`,
        severity: "warn",
        source: "四大策略組合",
        title: `${inst.meta?.name ?? inst.label} 上次調倉異常`,
        detail: inst.last_run?.error || inst.last_run?.halt_reason || "請檢視策略詳情與近期事件。",
        actionLabel: "前往策略中心",
        actionRoute: `/strategy/${inst.strategy_id}`,
      });
    }

    const runningCount = st.instances.instances.filter((i) => i.state === "running").length;
    if (runningCount > 0 && st.instances.scheduler && !st.instances.scheduler.thread_alive) {
      items.push({
        id: "portfolio-scheduler-down",
        severity: "warn",
        source: "排程器",
        title: "組合自動調倉排程執行緒未啟動",
        detail: `有 ${runningCount} 個策略為運行中，但排程目前非活躍狀態。`,
        actionLabel: "檢查排程與守護",
        actionSettingsTab: "ops",
      });
    }

    if (st.instances.spot_permission_missing) {
      items.push({
        id: "spot-permission-missing",
        severity: "warn",
        source: "OKX 帳戶權限",
        title: "模擬盤帳戶缺少現貨權限",
        detail: "三幣現貨＋永續資金費收租需要現貨交易權限，純方向三核不受影響。",
        actionLabel: "檢視策略中心",
        actionRoute: "/strategies",
      });
    }
  }

  const gFindings = st.demoBot?.watch?.guardian?.findings ?? [];
  for (let idx = 0; idx < gFindings.length; idx += 1) {
    const f = gFindings[idx];
    items.push({
      id: `guardian-${idx}-${f.problem ?? "item"}`,
      severity: "warn",
      source: "Guardian 看門狗",
      title: f.problem || "單幣監看發現異常",
      detail: f.message || "請檢視單幣模擬盤狀態。",
      actionLabel: "檢視單幣 Bot",
      actionRoute: "/demo-bot",
    });
  }

  if (st.opsStatus?.status === "ok") {
    const soak = st.opsStatus.data.soak_guard;
    if (soak.attestations.exists && !soak.attestations.chain_ok) {
      items.push({
        id: "soak-chain-broken",
        severity: "critical",
        source: "日結憑證鏈",
        title: "soak_attestations 雜湊鏈校驗失敗",
        detail: soak.attestations.errors[0] || "請執行 tools/portfolio_soak_guard.py --verify-chain 排查。",
        actionLabel: "查看守護狀態",
        actionSettingsTab: "ops",
      });
    }
    if (soak.last_check.available && soak.last_check.problems.length > 0) {
      items.push({
        id: "soak-problems",
        severity: "warn",
        source: "SoakGuard",
        title: `10 分鐘看門狗回報 ${soak.last_check.problems.length} 項問題`,
        detail: soak.last_check.problems[0],
        actionLabel: "查看守護狀態",
        actionSettingsTab: "ops",
      });
    }
    if (soak.dev_pause.active) {
      items.push({
        id: "soak-dev-pause",
        severity: "info",
        source: "維護鎖",
        title: "SoakGuard 維護暫停鎖啟用中",
        detail: soak.dev_pause.until_utc
          ? `預計暫停至 ${formatDateTime(Date.parse(soak.dev_pause.until_utc))}（${soak.dev_pause.reason}）`
          : soak.dev_pause.reason,
        actionLabel: "查看守護狀態",
        actionSettingsTab: "ops",
      });
    }
  }

  if (st.restartRequired) {
    items.push({
      id: "backend-restart-required",
      severity: "info",
      source: "版本同步",
      title: "磁碟後端程式已更新，待重啟本機服務生效",
      detail: "重啟前請先執行 dev-pause 避開看門狗搶埠；未重啟前新路由將保持未掛載狀態。",
      actionLabel: "檢視版本狀態",
      actionSettingsTab: "connection",
    });
  }

  const order: Record<SystemAlertItem["severity"], number> = { critical: 0, warn: 1, info: 2 };
  return items.sort((a, b) => order[a.severity] - order[b.severity]);
}

function buildActivityFeed(
  st: SharedNotifState,
  localEvents: ReturnType<typeof useCatStore.getState>["events"],
): ActivityFeedItem[] {
  const rows: ActivityFeedItem[] = [];

  // 1. 四大策略組合近期委託與事件
  for (const ord of (st.instances?.recent_orders ?? []).slice(0, 10)) {
    const tsMs = Date.parse(ord.ts_utc);
    const failed = ord.state !== "FILLED" && ord.state !== "filled";
    rows.push({
      id: `pf-ord-${ord.cl_ord_id}`,
      tsMs: Number.isFinite(tsMs) ? tsMs : null,
      source: "組合委託",
      tone: failed ? "warn" : "up",
      title: `${ord.inst_id} ${ord.side.toUpperCase()} · ${ord.state}`,
      detail: `${ord.tag ? `${ord.tag} · ` : ""}成交 ${ord.filled_qty} @ ${ord.avg_px}${ord.reason ? ` · ${ord.reason}` : ""}`,
    });
  }

  for (const ev of (st.instances?.events ?? []).slice(0, 10)) {
    const tsMs = Date.parse(ev.ts_utc);
    const sev = String(ev.level || "").toUpperCase();
    const detailText =
      ev.detail && typeof ev.detail === "object" && Object.keys(ev.detail).length > 0
        ? Object.entries(ev.detail)
            .slice(0, 3)
            .map(([k, v]) => `${k}=${String(v)}`)
            .join(" · ")
        : "";
    rows.push({
      id: `pf-ev-${ev.id ?? ev.ts_utc}`,
      tsMs: Number.isFinite(tsMs) ? tsMs : null,
      source: "組合事件",
      tone: sev === "ERROR" || sev === "CRITICAL" ? "bad" : sev === "WARN" ? "warn" : "info",
      title: ev.title || "系統事件",
      detail: detailText,
    });
  }

  // 2. 單幣 OKX Bot 近期事件
  for (const ev of (st.demoBot?.current?.events ?? []).slice(0, 8)) {
    const isErr = ev.kind.includes("fail") || ev.kind.includes("alert") || ev.kind.includes("kill");
    rows.push({
      id: `demo-ev-${ev.time_ms ?? 0}-${ev.kind}`,
      tsMs: ev.time_ms ?? null,
      source: "單幣 Bot",
      tone: isErr ? "bad" : ev.kind === "fill" ? "up" : "info",
      title: `單幣 Bot · ${ev.kind}`,
      detail: typeof ev.reason === "string" ? ev.reason : "",
    });
  }

  // 3. SoakGuard 告警紀錄
  if (st.opsStatus?.status === "ok") {
    for (const al of st.opsStatus.data.soak_guard.recent_alerts.slice(0, 6)) {
      const tsMs = al.time ? Date.parse(al.time) : NaN;
      rows.push({
        id: `soak-al-${al.time ?? ""}-${al.key ?? ""}`,
        tsMs: Number.isFinite(tsMs) ? tsMs : null,
        source: "SoakGuard",
        tone: al.cleared ? "up" : "warn",
        title: al.cleared ? `狀況解除 · ${al.cleared}` : `守護告警 · ${al.key ?? "alert"}`,
        detail: al.message,
      });
    }
  }

  // 4. 本機模擬事件（fill / day_basis / final_account / run_state / anomaly / kill_switch）
  for (const ev of localEvents
    .filter(
      (e) =>
        e.kind === "fill" ||
        e.kind === "day_basis" ||
        e.kind === "final_account" ||
        e.kind === "run_state" ||
        e.kind === "anomaly" ||
        e.kind === "kill_switch",
    )
    .slice(-8)) {
    rows.push({
      id: `local-${ev.seq}-${ev.kind}`,
      tsMs: ev.wall_time_ms ?? ev.synthetic_time_ms ?? null,
      source: "本機模擬",
      tone:
        ev.kind === "anomaly" || ev.kind === "kill_switch"
          ? "bad"
          : ev.kind === "fill"
          ? "up"
          : "info",
      title:
        ev.kind === "fill"
          ? "成交通知"
          : ev.kind === "day_basis"
          ? "日基準建立"
          : ev.kind === "final_account"
          ? "帳務結算"
          : ev.kind === "run_state"
          ? "實例狀態變更"
          : ev.kind === "kill_switch"
          ? "Kill-Switch 事件"
          : "系統異常",
      detail: `${ev.bot_id || "local-sim"} · seq ${ev.seq}`,
    });
  }

  return rows.sort((a, b) => (b.tsMs ?? 0) - (a.tsMs ?? 0)).slice(0, 24);
}

/**
 * 輕量全域告警摘要 Hook（供頂欄鈴鐺紅點與計數徽章使用，涵蓋全部真實系統告警）
 */
export function useNotificationAlertBadge() {
  const killSwitch = useCatStore((s) => s.killSwitch);
  const connection = useCatStore((s) => s.connection);
  const [shared, setShared] = useState<SharedNotifState>({
    instances: null,
    demoBot: null,
    opsStatus: null,
    restartRequired: false,
    intelCards: null,
    intelStatus: null,
    lastUpdated: null,
  });

  useEffect(() => {
    let alive = true;
    const poll = async () => {
      const [instRes, demoRes, opsRes, wsRes] = await Promise.allSettled([
        instancesApi.list(),
        fetchDemoBotOverview(),
        fetchOpsStatus(),
        fetch("/api/workspace/version", { headers: { Accept: "application/json" } }).then((r) =>
          r.ok ? r.json() : null,
        ),
      ]);
      if (!alive) return;
      setShared((prev) => ({
        ...prev,
        instances: instRes.status === "fulfilled" ? instRes.value : prev.instances,
        demoBot: demoRes.status === "fulfilled" && demoRes.value.ok ? demoRes.value.data : prev.demoBot,
        opsStatus: opsRes.status === "fulfilled" ? opsRes.value : prev.opsStatus,
        restartRequired:
          wsRes.status === "fulfilled" && wsRes.value ? Boolean(wsRes.value.restart_required) : prev.restartRequired,
      }));
    };
    void poll();
    const timer = window.setInterval(() => void poll(), 30_000);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, []);

  const alerts = useMemo(
    () => buildSystemAlerts(killSwitch, connection, shared),
    [killSwitch, connection, shared],
  );
  const criticalCount = alerts.filter((a) => a.severity === "critical").length;
  const warnCount = alerts.filter((a) => a.severity === "warn").length;
  return {
    criticalCount,
    warnCount,
    badgeCount: criticalCount + warnCount,
    hasCritical: criticalCount > 0,
    hasWarning: warnCount > 0,
  };
}

/**
 * V2 通知與告警中心（100% 對接真實後端，零假錢包、零空殼新聞）：
 * - 分頁 1「待處理告警」：聚合 Kill-Switch、組合日損鎖定／調倉失敗／權限、單幣 Bot 心跳與停損、SoakGuard 日結鏈與本機服務狀態
 * - 分頁 2「近期動態」：聚合四大策略組合委託與事件、單幣 Bot 事件、守護告警與本機模擬流水
 * - 分頁 3「市場異動」：直接對接後端 `/api/intel-v2/cards` 與 `/api/intel-v2/status` 真實掃描異動卡
 */
export function V2NotificationCenter() {
  const open = useV2WorkspaceStore((s) => s.notificationsOpen);
  const setOpen = useV2WorkspaceStore((s) => s.setNotificationsOpen);
  const openSettingsModal = useV2WorkspaceStore((s) => s.openSettingsModal);
  const lang = useV2ThemeStore((s) => s.config.language);
  const isZh = lang !== "en";
  const isMobile = useIsMobile();
  const { navigate } = useRouter();

  const killSwitch = useCatStore((s) => s.killSwitch);
  const connection = useCatStore((s) => s.connection);
  const localEvents = useCatStore((s) => s.events);

  const [tab, setTab] = useState<NotifTab>("alerts");
  const [loading, setLoading] = useState(false);
  const [stateData, setStateData] = useState<SharedNotifState>({
    instances: null,
    demoBot: null,
    opsStatus: null,
    restartRequired: false,
    intelCards: null,
    intelStatus: null,
    lastUpdated: null,
  });

  const panelRef = useRef<HTMLDivElement>(null);
  const { mounted, state } = usePresence(open, 170);

  const refreshAll = useCallback(async () => {
    setLoading(true);
    try {
      const [instRes, demoRes, opsRes, wsRes, cardsRes, intelStatRes] = await Promise.allSettled([
        instancesApi.list(),
        fetchDemoBotOverview(),
        fetchOpsStatus(),
        fetch("/api/workspace/version", { headers: { Accept: "application/json" } }).then((r) =>
          r.ok ? r.json() : null,
        ),
        fetchIntelV2Cards("open", 30),
        fetchIntelV2Status(),
      ]);
      setStateData({
        instances: instRes.status === "fulfilled" ? instRes.value : null,
        demoBot: demoRes.status === "fulfilled" && demoRes.value.ok ? demoRes.value.data : null,
        opsStatus: opsRes.status === "fulfilled" ? opsRes.value : null,
        restartRequired:
          wsRes.status === "fulfilled" && wsRes.value ? Boolean(wsRes.value.restart_required) : false,
        intelCards: cardsRes.status === "fulfilled" ? cardsRes.value : null,
        intelStatus: intelStatRes.status === "fulfilled" ? intelStatRes.value : null,
        lastUpdated: new Date().toLocaleTimeString("zh-TW", {
          hour12: false,
          hour: "2-digit",
          minute: "2-digit",
        }),
      });
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (open) {
      void refreshAll();
    }
  }, [open, refreshAll]);

  // 桌機無暗幕點空白秒關（排除觸發鈴鐺與 Toast）
  useEffect(() => {
    if (!open || isMobile) return;
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as Node | null;
      if (target instanceof Element) {
        if (target.closest("[data-notifications-trigger]")) return;
        if (target.closest("[data-sonner-toaster]")) return;
      }
      if (panelRef.current && !panelRef.current.contains(target)) {
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, [open, isMobile, setOpen]);

  const alerts = useMemo(
    () => buildSystemAlerts(killSwitch, connection, stateData),
    [killSwitch, connection, stateData],
  );
  const activities = useMemo(
    () => buildActivityFeed(stateData, localEvents),
    [stateData, localEvents],
  );
  const intelItems: IntelV2CardItem[] =
    stateData.intelCards?.status === "ok" ? stateData.intelCards.data.items ?? [] : [];

  if (!mounted || typeof document === "undefined") return null;

  const urgentCount = alerts.filter((a) => a.severity === "critical" || a.severity === "warn").length;

  const handleAlertAction = (item: SystemAlertItem) => {
    setOpen(false);
    if (item.actionSettingsTab) {
      openSettingsModal(item.actionSettingsTab);
    } else if (item.actionRoute) {
      navigate(item.actionRoute);
    }
  };

  const go = (to: string) => {
    setOpen(false);
    navigate(to);
  };

  const content = (
    <div
      ref={panelRef}
      role="dialog"
      aria-label={isZh ? "通知與系統告警" : "Notifications & Alerts"}
      data-state={state}
      data-testid="v2-notification-panel"
      className={
        isMobile
          ? "v2-sheet-surface relative z-10 flex w-full max-h-[82dvh] flex-col overflow-hidden rounded-t-2xl"
          : "v2-popover-surface fixed right-4 top-[58px] z-[92] flex w-[408px] max-w-[calc(100vw-24px)] h-[min(76dvh,600px)] flex-col overflow-hidden rounded-xl"
      }
      style={{
        background: "color-mix(in srgb, var(--v2-popover) 96%, transparent)",
        backdropFilter: "blur(24px)",
        WebkitBackdropFilter: "blur(24px)",
        border: isMobile ? undefined : "1px solid var(--v2-border-strong)",
        borderTop: isMobile ? "1px solid var(--v2-border-strong)" : undefined,
        boxShadow: "0 20px 56px rgba(0, 0, 0, 0.80)",
        paddingBottom: isMobile ? "var(--safe-bottom)" : undefined,
      }}
    >
      {isMobile && <div className="mx-auto mt-2 mb-0.5 h-1 w-9 rounded-full bg-white/20" aria-hidden="true" />}

      {/* 頂部標題列 */}
      <div
        className="flex shrink-0 items-center justify-between gap-2 px-4 py-2.5"
        style={{ borderBottom: "1px solid var(--v2-border)" }}
      >
        <div className="flex items-center gap-2 min-w-0">
          <Bell className="size-3.5 shrink-0" style={{ color: "var(--v2-accent)" }} />
          <h2 className="text-t3 font-semibold text-foreground truncate">
            {isZh ? "通知與告警" : "Notifications"}
          </h2>
          {stateData.lastUpdated && (
            <span className="v2-num text-t1 text-muted-foreground/80 shrink-0">
              {stateData.lastUpdated}
            </span>
          )}
        </div>

        <div className="flex items-center gap-0.5 shrink-0">
          <V2IconButton
            size="sm"
            tooltip={isZh ? "重新整理通知與告警" : "Refresh"}
            onClick={() => void refreshAll()}
            className="v2-icon-hover"
          >
            <RefreshCw className={`size-3.5 ${loading ? "animate-spin" : ""}`} />
          </V2IconButton>
          <V2IconButton
            size="sm"
            tooltip={isZh ? "關閉" : "Close"}
            shortcut="Esc"
            onClick={() => setOpen(false)}
            className="v2-icon-hover"
          >
            <X className="size-4" />
          </V2IconButton>
        </div>
      </div>

      {/* 3 真實分頁：待處理告警 / 近期動態 / 市場異動（/api/intel-v2/cards） */}
      <div
        className="grid shrink-0 grid-cols-3 px-2 pt-1"
        style={{ borderBottom: "1px solid var(--v2-border)" }}
        role="tablist"
      >
        {(
          [
            {
              id: "alerts" as const,
              label: isZh ? "系統告警" : "Alerts",
              icon: ShieldAlert,
              badge: urgentCount,
              danger: alerts.some((a) => a.severity === "critical"),
            },
            {
              id: "activity" as const,
              label: isZh ? "近期動態" : "Activity",
              icon: Activity,
              badge: activities.length,
              danger: false,
            },
            {
              id: "intel" as const,
              label: isZh ? "市場異動" : "Signals",
              icon: Radar,
              badge: intelItems.length,
              danger: false,
            },
          ] as const
        ).map((item) => {
          const Icon = item.icon;
          const active = tab === item.id;
          return (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => setTab(item.id)}
              className="relative flex items-center justify-center gap-1.5 py-2 text-t1 font-medium transition-colors cursor-pointer"
              style={{ color: active ? "var(--v2-fg)" : "var(--v2-muted)" }}
            >
              <Icon className="size-3.5 shrink-0" style={{ color: active ? "var(--v2-accent)" : undefined }} />
              <span>{item.label}</span>
              {item.badge > 0 && (
                <span
                  className="v2-num px-1.5 rounded text-t1 leading-tight"
                  style={{
                    background: item.danger ? "var(--v2-down-soft)" : "var(--v2-accent-soft)",
                    color: item.danger ? "var(--v2-down)" : "var(--v2-accent)",
                  }}
                >
                  {item.badge}
                </span>
              )}
              {active && (
                <span
                  className="absolute left-3 right-3 bottom-0 h-[2px] rounded-full"
                  style={{ background: "var(--v2-accent)" }}
                />
              )}
            </button>
          );
        })}
      </div>

      {/* 內容區 */}
      <div className="v2-scroll flex-1 min-h-0 overflow-y-auto p-3.5 space-y-2.5">
        {tab === "alerts" && (
          <>
            {alerts.length === 0 ? (
              <div
                className="rounded-lg p-4 space-y-1.5"
                style={{ border: "1px solid var(--v2-border)", background: "var(--v2-surface)" }}
              >
                <div className="flex items-center gap-2 text-t2 font-semibold" style={{ color: "var(--v2-up)" }}>
                  <CheckCircle2 className="size-4 shrink-0" />
                  <span>目前無待處理系統告警</span>
                </div>
                <p className="text-t1 text-muted-foreground leading-relaxed">
                  已核對 Kill-Switch、四大策略日損鎖定與調倉狀態、單幣 Bot 心跳／保底停損與本機後端連線。
                </p>
              </div>
            ) : (
              <div className="space-y-2">
                {alerts.map((al) => {
                  const toneColor =
                    al.severity === "critical"
                      ? "var(--v2-down)"
                      : al.severity === "warn"
                      ? "var(--v2-warn)"
                      : "var(--v2-accent)";
                  const bgColor =
                    al.severity === "critical"
                      ? "var(--v2-down-soft)"
                      : al.severity === "warn"
                      ? "rgba(224, 168, 75, 0.10)"
                      : "var(--v2-surface)";
                  return (
                    <div
                      key={al.id}
                      className="rounded-lg p-3 space-y-1.5"
                      style={{ border: "1px solid var(--v2-border-strong)", background: bgColor }}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-t2 font-semibold" style={{ color: toneColor }}>
                          {al.title}
                        </span>
                        <span className="v2-num shrink-0 text-t1 text-muted-foreground">{al.source}</span>
                      </div>
                      <p className="text-t1 text-foreground/85 leading-relaxed">{al.detail}</p>
                      {al.actionLabel && (
                        <button
                          type="button"
                          onClick={() => handleAlertAction(al)}
                          className="inline-flex items-center gap-1 pt-0.5 text-t1 font-semibold hover:underline cursor-pointer"
                          style={{ color: toneColor }}
                        >
                          <span>{al.actionLabel}</span>
                          <ChevronRight className="size-3.5" />
                        </button>
                      )}
                    </div>
                  );
                })}
              </div>
            )}

            <div className="grid grid-cols-2 gap-1.5 pt-1">
              <button
                type="button"
                onClick={() => go("/risk")}
                className="flex items-center justify-center gap-1 rounded-lg py-2 text-t1 font-medium text-muted-foreground hover:text-foreground hover:bg-white/[0.04] transition-colors cursor-pointer"
                style={{ border: "1px solid var(--v2-border)" }}
              >
                <span>風控中心</span>
                <ChevronRight className="size-3.5" />
              </button>
              <button
                type="button"
                onClick={() => {
                  setOpen(false);
                  openSettingsModal("ops");
                }}
                className="flex items-center justify-center gap-1 rounded-lg py-2 text-t1 font-medium text-muted-foreground hover:text-foreground hover:bg-white/[0.04] transition-colors cursor-pointer"
                style={{ border: "1px solid var(--v2-border)" }}
              >
                <span>排程與守護</span>
                <ChevronRight className="size-3.5" />
              </button>
            </div>
          </>
        )}

        {tab === "activity" && (
          <>
            {activities.length === 0 ? (
              <div
                className="rounded-lg p-4 text-t2 text-muted-foreground"
                style={{ border: "1px solid var(--v2-border)", background: "var(--v2-surface)" }}
              >
                {loading ? "正在讀取後端成交與事件流水…" : "尚無近期成交或系統事件紀錄。"}
              </div>
            ) : (
              <div className="space-y-1.5">
                {activities.map((row) => {
                  const dotColor =
                    row.tone === "up"
                      ? "var(--v2-up)"
                      : row.tone === "bad"
                      ? "var(--v2-down)"
                      : row.tone === "warn"
                      ? "var(--v2-warn)"
                      : "var(--v2-accent)";
                  return (
                    <div
                      key={row.id}
                      className="rounded-lg px-3 py-2 space-y-0.5"
                      style={{ border: "1px solid var(--v2-border)", background: "var(--v2-surface)" }}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5 min-w-0">
                          <span className="size-1.5 rounded-full shrink-0" style={{ background: dotColor }} />
                          <span className="text-t2 font-medium text-foreground truncate">{row.title}</span>
                        </div>
                        <span className="v2-num shrink-0 text-t1 text-muted-foreground">
                          {row.tsMs ? formatClock(row.tsMs, false) : "—"}
                        </span>
                      </div>
                      <div className="flex items-center justify-between gap-2 text-t1 text-muted-foreground">
                        <span className="truncate">{row.detail || row.source}</span>
                        <span className="shrink-0">{row.source}</span>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}

            <button
              type="button"
              onClick={() => go("/logs")}
              className="flex w-full items-center justify-center gap-1.5 rounded-lg py-2 text-t2 font-medium text-muted-foreground hover:text-foreground hover:bg-white/[0.04] transition-colors cursor-pointer"
              style={{ border: "1px solid var(--v2-border)" }}
            >
              <span>檢視完整事件日誌</span>
              <ExternalLink className="size-3.5" />
            </button>
          </>
        )}

        {tab === "intel" && (
          <>
            {stateData.intelCards?.status === "not_mounted" ? (
              <div
                className="rounded-lg p-3.5 space-y-2"
                style={{ border: "1px solid var(--v2-border)", background: "var(--v2-surface)" }}
              >
                <div className="flex items-center gap-1.5 text-t2 font-semibold text-foreground">
                  <Clock className="size-3.5" style={{ color: "var(--v2-accent)" }} />
                  <span>後端 `/api/intel-v2/cards` 待重啟啟用</span>
                </div>
                <p className="text-t1 text-muted-foreground leading-relaxed">
                  情報掃描器（CatOS-IntelRadar-Scan-5m）已在背景累積 5m→4h 異動卡，待下次平滑重啟本機 8770 服務後，此處會直接呈現真實掃描出的開啟異動卡（絕不使用假規則充數）。
                </p>
              </div>
            ) : stateData.intelCards?.status === "error" ? (
              <div
                className="rounded-lg p-3.5 text-t2 text-muted-foreground"
                style={{ border: "1px solid var(--v2-border)", background: "var(--v2-surface)" }}
              >
                讀取 `/api/intel-v2/cards` 失敗：{stateData.intelCards.message}
              </div>
            ) : intelItems.length === 0 ? (
              <div
                className="rounded-lg p-3.5 space-y-1.5"
                style={{ border: "1px solid var(--v2-border)", background: "var(--v2-surface)" }}
              >
                <div className="text-t2 font-medium text-foreground">
                  {loading ? "正在讀取情報掃描異動卡…" : "目前無開啟中的市場異動卡"}
                </div>
                {stateData.intelStatus?.status === "ok" && stateData.intelStatus.data.last_scan && (
                  <p className="v2-num text-t1 text-muted-foreground">
                    最近掃描 {stateData.intelStatus.data.last_scan.universe_n} 檔 ·{" "}
                    {stateData.intelStatus.data.last_scan.age_s} 秒前
                  </p>
                )}
              </div>
            ) : (
              <div className="space-y-1.5">
                {intelItems.map((card, idx) => {
                  const sym = String(card.symbol || card.base || card.card_id || card.id || `#${idx + 1}`);
                  const rawDir = card.direction ?? card.side ?? "";
                  const dirNum = typeof rawDir === "number" ? rawDir : Number(rawDir);
                  const dirUpper = String(rawDir).toUpperCase();
                  const isLong =
                    dirNum === 1 || dirUpper.includes("LONG") || dirUpper.includes("UP") || dirUpper.includes("BUY");
                  const isShort =
                    dirNum === -1 || dirUpper.includes("SHORT") || dirUpper.includes("DOWN") || dirUpper.includes("SELL");
                  const dirLabel = isLong ? "偏多" : isShort ? "偏空" : dirUpper || "";

                  const grade = typeof card.signals?.grade === "string" ? card.signals.grade : null;
                  const patterns = Array.isArray(card.signals?.patterns) ? card.signals.patterns : [];
                  const probe = card.signals?.probe;

                  let pct: number | null =
                    typeof card.pnl_pct === "number"
                      ? card.pnl_pct
                      : typeof card.move_pct === "number"
                      ? card.move_pct
                      : null;
                  if (
                    pct === null &&
                    typeof card.open_price === "number" &&
                    card.open_price > 0 &&
                    typeof card.last_price === "number"
                  ) {
                    const rawMove = ((card.last_price - card.open_price) / card.open_price) * 100;
                    pct = isShort ? -rawMove : rawMove;
                  }

                  const probeParts: string[] = [];
                  if (patterns.length > 0) probeParts.push(patterns.slice(0, 2).join("、"));
                  if (typeof probe?.z?.volume_x === "number") probeParts.push(`量 ${probe.z.volume_x.toFixed(1)}x`);
                  if (typeof probe?.z?.price === "number") {
                    probeParts.push(`價Z ${probe.z.price >= 0 ? "+" : ""}${probe.z.price.toFixed(2)}`);
                  }
                  if (typeof probe?.hits === "number") probeParts.push(`命中 ${probe.hits} 項`);
                  const detailText =
                    card.summary || card.reason || (probeParts.length > 0 ? probeParts.join(" · ") : "掃描異動卡");

                  const ts = card.last_ms ?? card.updated_at_ms ?? card.opened_ms ?? card.opened_at_ms ?? card.ts_ms ?? null;
                  return (
                    <button
                      key={String(card.card_id ?? card.id ?? `${sym}-${idx}`)}
                      type="button"
                      onClick={() => go("/radar")}
                      className="w-full rounded-lg p-2.5 text-left transition-colors hover:bg-white/[0.04] cursor-pointer"
                      style={{ border: "1px solid var(--v2-border)", background: "var(--v2-surface)" }}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5 min-w-0">
                          <span className="text-t2 font-semibold text-foreground truncate">{sym}</span>
                          {grade && (
                            <span
                              className="v2-num rounded px-1.5 py-0.5 text-t1 font-semibold"
                              style={{
                                background: grade === "S" || grade === "A" ? "var(--v2-accent-soft)" : "rgba(255,255,255,0.06)",
                                color: grade === "S" || grade === "A" ? "var(--v2-accent)" : "var(--v2-muted)",
                              }}
                            >
                              {grade} 級
                            </span>
                          )}
                          {dirLabel && (
                            <span
                              className="v2-num rounded px-1.5 py-0.5 text-t1 font-semibold"
                              style={{
                                background: isLong
                                  ? "var(--v2-up-soft)"
                                  : isShort
                                  ? "var(--v2-down-soft)"
                                  : "var(--v2-accent-soft)",
                                color: isLong
                                  ? "var(--v2-up)"
                                  : isShort
                                  ? "var(--v2-down)"
                                  : "var(--v2-accent)",
                              }}
                            >
                              {dirLabel}
                            </span>
                          )}
                          {(card.timeframe || card.stage) && (
                            <span className="v2-num text-t1 text-muted-foreground">
                              {String(card.timeframe || card.stage)}
                            </span>
                          )}
                        </div>
                        {pct !== null && (
                          <span
                            className="v2-num text-t2 font-semibold shrink-0"
                            style={{ color: pct >= 0 ? "var(--v2-up)" : "var(--v2-down)" }}
                          >
                            {pct >= 0 ? "+" : ""}
                            {pct.toFixed(2)}%
                          </span>
                        )}
                      </div>
                      <div className="mt-1 flex items-center justify-between gap-2 text-t1 text-muted-foreground">
                        <span className="truncate">{String(detailText)}</span>
                        {typeof ts === "number" && (
                          <span className="v2-num shrink-0">{formatClock(ts, false)}</span>
                        )}
                      </div>
                    </button>
                  );
                })}
              </div>
            )}

            <div className="grid grid-cols-2 gap-1.5 pt-1">
              <button
                type="button"
                onClick={() => go("/radar")}
                className="flex items-center justify-center gap-1 rounded-lg py-2 text-t1 font-medium text-muted-foreground hover:text-foreground hover:bg-white/[0.04] transition-colors cursor-pointer"
                style={{ border: "1px solid var(--v2-border)" }}
              >
                <span>行情雷達</span>
                <ExternalLink className="size-3" />
              </button>
              <button
                type="button"
                onClick={() => go("/intel-hub")}
                className="flex items-center justify-center gap-1 rounded-lg py-2 text-t1 font-medium text-muted-foreground hover:text-foreground hover:bg-white/[0.04] transition-colors cursor-pointer"
                style={{ border: "1px solid var(--v2-border)" }}
              >
                <span>即時市場情報</span>
                <ExternalLink className="size-3" />
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );

  if (isMobile) {
    return createPortal(
      <div className="fixed inset-0 z-[94] flex flex-col justify-end">
        <div
          data-state={state}
          onClick={() => setOpen(false)}
          className="v2-backdrop fixed inset-0 bg-black/60 backdrop-blur-[2px]"
        />
        {content}
      </div>,
      document.body,
    );
  }

  return createPortal(content, document.body);
}
