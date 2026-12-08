import { useEffect, useMemo, useState } from "react";
import { useCatStore } from "@/state/catStore";
import { instancesApi, type InstancesResponse } from "@/adapters/strategy-instances-adapter";
import type {
  IntelV2CardsResponse,
  IntelV2StatusResponse,
  OpsStatusResponse,
  OptionalApiResult,
} from "@/adapters/ops-status-adapter";
import type { DemoBotOverviewDTO } from "@/contracts/demo-bot";
import { formatDateTime } from "@/lib/format";
import type { V2SettingsTab } from "@/v2/store/v2WorkspaceStore";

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

export interface SharedNotifState {
  instances: InstancesResponse | null;
  demoBot: DemoBotOverviewDTO | null;
  opsStatus: OptionalApiResult<OpsStatusResponse> | null;
  restartRequired: boolean;
  intelCards: OptionalApiResult<IntelV2CardsResponse> | null;
  intelStatus: OptionalApiResult<IntelV2StatusResponse> | null;
  lastUpdated: string | null;
}

export function buildSystemAlerts(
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

/**
 * 輕量全域告警摘要 Hook（供頂欄鈴鐺紅點與計數徽章使用，涵蓋全部真實系統告警）
 * 延遲至首屏繪製完成後動態載入次要守護 adapter，不將整個通知抽屜與外圍 adapter 打包進首屏主入口。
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
      const [{ fetchDemoBotOverview }, { fetchOpsStatus }] = await Promise.all([
        import("@/adapters/demo-bot-api-adapter"),
        import("@/adapters/ops-status-adapter"),
      ]);
      if (!alive) return;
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
    const kickoff = window.setTimeout(() => void poll(), 900);
    const timer = window.setInterval(() => void poll(), 30_000);
    return () => {
      alive = false;
      window.clearTimeout(kickoff);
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
