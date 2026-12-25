import { useEffect, useMemo, useState } from "react";
import { useCatStore } from "@/state/catStore";
import { instancesApi } from "@/adapters/strategy-instances-adapter";
import {
  useV2WorkspaceStore,
  type V2NotificationBadgeScope,
} from "@/v2/store/v2WorkspaceStore";
import type { SharedNotifState, SystemAlertItem } from "./systemAlerts";

export type { SharedNotifState, SystemAlertItem };

export interface NotificationBadgeCounts {
  criticalCount: number;
  warnCount: number;
  intelCardCount: number;
}

export interface NotificationBadgeDisplay {
  mode: "none" | "dot" | "count";
  count: number;
  label: string;
  tone: "critical" | "warn" | "info";
}

export function formatNotificationBadgeCount(count: number): string {
  if (!Number.isFinite(count) || count <= 0) return "";
  return count > 99 ? "99+" : String(Math.floor(count));
}

/**
 * 依使用者於設定中心選擇之範圍，計算頂欄通知鈴鐺的顯示模式：
 * - critical（預設）：有致命故障／鎖定時顯示紅底白字數字章；僅一般警告時顯示低調琥珀微點
 * - alerts：致命＋一般警告合併顯示紅底白字數字章
 * - all：系統告警＋情報引擎開啟中市場異動卡數合併顯示紅底白字數字章
 */
export function computeNotificationBadgeDisplay(
  counts: NotificationBadgeCounts,
  scope: V2NotificationBadgeScope,
): NotificationBadgeDisplay {
  const critical = Math.max(0, Math.floor(counts.criticalCount || 0));
  const warn = Math.max(0, Math.floor(counts.warnCount || 0));
  const intel = Math.max(0, Math.floor(counts.intelCardCount || 0));

  if (scope === "critical") {
    if (critical > 0) {
      return {
        mode: "count",
        count: critical,
        label: formatNotificationBadgeCount(critical),
        tone: "critical",
      };
    }
    if (warn > 0) {
      return {
        mode: "dot",
        count: warn,
        label: "",
        tone: "warn",
      };
    }
    return { mode: "none", count: 0, label: "", tone: "info" };
  }

  if (scope === "alerts") {
    const total = critical + warn;
    if (total > 0) {
      return {
        mode: "count",
        count: total,
        label: formatNotificationBadgeCount(total),
        tone: critical > 0 ? "critical" : "warn",
      };
    }
    return { mode: "none", count: 0, label: "", tone: "info" };
  }

  const totalAll = critical + warn + intel;
  if (totalAll > 0) {
    return {
      mode: "count",
      count: totalAll,
      label: formatNotificationBadgeCount(totalAll),
      tone: critical > 0 ? "critical" : warn > 0 ? "warn" : "info",
    };
  }
  return { mode: "none", count: 0, label: "", tone: "info" };
}

/** 輕量級告警數統計（與 buildSystemAlerts 完全同口徑，但不將詳細告警文案打包進首屏主入口） */
export function countSystemAlerts(
  killSwitch: ReturnType<typeof useCatStore.getState>["killSwitch"],
  conn: ReturnType<typeof useCatStore.getState>["connection"],
  st: SharedNotifState,
): { criticalCount: number; warnCount: number } {
  let criticalCount = 0;
  let warnCount = 0;

  if (killSwitch?.engaged || st.instances?.kill_switch_engaged) criticalCount += 1;
  if (st.instances?.hard_latched || st.instances?.disaster_latched) criticalCount += 1;
  if (conn.status === "error" || conn.status === "unavailable") criticalCount += 1;

  const cur = st.demoBot?.current;
  if (cur?.state === "running") {
    if (cur.unprotected) criticalCount += 1;
    if (cur.stale) criticalCount += 1;
  }

  if (st.instances) {
    for (const inst of st.instances.instances) {
      if ((inst.state === "running" || inst.pending_run) && inst.last_run && !inst.last_run.ok) {
        warnCount += 1;
      }
    }
    const runningCount = st.instances.instances.filter((i) => i.state === "running").length;
    if (runningCount > 0 && st.instances.scheduler && !st.instances.scheduler.thread_alive) {
      warnCount += 1;
    }
    if (st.instances.spot_permission_missing) warnCount += 1;
  }

  warnCount += st.demoBot?.watch?.guardian?.findings?.length ?? 0;

  if (st.opsStatus?.status === "ok") {
    const soak = st.opsStatus.data.soak_guard;
    if (soak.attestations.exists && !soak.attestations.chain_ok) criticalCount += 1;
    if (soak.last_check.available && soak.last_check.problems.length > 0) warnCount += 1;
  }

  return { criticalCount, warnCount };
}

/**
 * 輕量全域告警摘要 Hook（供頂欄鈴鐺紅底數字徽章與琥珀微點使用，涵蓋全部真實系統告警與可選市場異動數）
 * 延遲至首屏繪製完成後動態載入次要守護 adapter，不將通知文案與外圍 adapter 打包進首屏主入口。
 */
export function useNotificationAlertBadge() {
  const killSwitch = useCatStore((s) => s.killSwitch);
  const connection = useCatStore((s) => s.connection);
  const scope = useV2WorkspaceStore((s) => s.notificationBadgeScope);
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
      const [{ fetchDemoBotOverview }, { fetchOpsStatus, fetchIntelV2Cards }] = await Promise.all([
        import("@/adapters/demo-bot-api-adapter"),
        import("@/adapters/ops-status-adapter"),
      ]);
      if (!alive) return;
      const [instRes, demoRes, opsRes, wsRes, cardsRes] = await Promise.allSettled([
        instancesApi.list(),
        fetchDemoBotOverview(),
        fetchOpsStatus(),
        fetch("/api/workspace/version", { headers: { Accept: "application/json" } }).then((r) =>
          r.ok ? r.json() : null,
        ),
        useV2WorkspaceStore.getState().notificationBadgeScope === "all"
          ? fetchIntelV2Cards("open", 100)
          : Promise.resolve(null),
      ]);
      if (!alive) return;
      setShared((prev) => ({
        ...prev,
        instances: instRes.status === "fulfilled" ? instRes.value : prev.instances,
        demoBot: demoRes.status === "fulfilled" && demoRes.value.ok ? demoRes.value.data : prev.demoBot,
        opsStatus: opsRes.status === "fulfilled" ? opsRes.value : prev.opsStatus,
        restartRequired:
          wsRes.status === "fulfilled" && wsRes.value ? Boolean(wsRes.value.restart_required) : prev.restartRequired,
        intelCards:
          cardsRes.status === "fulfilled" && cardsRes.value !== null ? cardsRes.value : prev.intelCards,
      }));
    };
    const kickoff = window.setTimeout(() => void poll(), 1600);
    const timer = window.setInterval(() => void poll(), 30_000);
    return () => {
      alive = false;
      window.clearTimeout(kickoff);
      window.clearInterval(timer);
    };
  }, []);

  // 使用者切換至「告警＋市場異動」時立即同步一次開啟中異動卡數，0ms 呈現真實紅底數字
  useEffect(() => {
    if (scope !== "all") return;
    let alive = true;
    void (async () => {
      const { fetchIntelV2Cards } = await import("@/adapters/ops-status-adapter");
      if (!alive) return;
      const res = await fetchIntelV2Cards("open", 100);
      if (!alive) return;
      setShared((prev) => ({ ...prev, intelCards: res }));
    })();
    return () => {
      alive = false;
    };
  }, [scope]);

  const { criticalCount, warnCount } = useMemo(
    () => countSystemAlerts(killSwitch, connection, shared),
    [killSwitch, connection, shared],
  );
  const opsIntelCount =
    shared.opsStatus?.status === "ok" && shared.opsStatus.data.intel_scanner.available
      ? Math.max(0, Number(shared.opsStatus.data.intel_scanner.open_cards_count) || 0)
      : 0;
  const liveIntelCount =
    shared.intelCards?.status === "ok" && Array.isArray(shared.intelCards.data.items)
      ? shared.intelCards.data.items.length
      : 0;
  const intelCardCount = Math.max(opsIntelCount, liveIntelCount);
  const display = useMemo(
    () => computeNotificationBadgeDisplay({ criticalCount, warnCount, intelCardCount }, scope),
    [criticalCount, warnCount, intelCardCount, scope],
  );
  return {
    criticalCount,
    warnCount,
    intelCardCount,
    scope,
    badgeCount: criticalCount + warnCount,
    hasCritical: criticalCount > 0,
    hasWarning: warnCount > 0,
    display,
  };
}
