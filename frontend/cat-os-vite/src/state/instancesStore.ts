/**
 * 全站共享 OKX 模擬盤組合實例資料層（零 Recharts 依賴）。
 *
 * 解決舊版每頁各自 useInstances() 的四大效能瓶頸：
 * 1. 切頁不再丟棄資料、不再閃「讀取中」、不再重複打 118KB /api/portfolio/instances。
 * 2. 與上次 payload 內容完全一致時保持物件參考不變，消滅每 15 秒全首頁無謂重繪。
 * 3. 分頁隱藏（document.hidden）時自動暫停輪詢，切回前景才按需刷新。
 * 4. 與 instance-widgets.tsx（含 Recharts）徹底解耦，首屏不再誤載 Recharts。
 */
import { useCallback, useEffect, useState, useSyncExternalStore } from "react";
import {
  instancesApi,
  isoMs,
  type InstancesResponse,
} from "@/adapters/strategy-instances-adapter";
import { fetchDemoBotOverview } from "@/adapters/demo-bot-api-adapter";
import { useShowcaseMode } from "@/adapters/showcase-mode";
import { buildShowcaseInstances } from "@/adapters/showcase-instances";
import type { DemoBotRunSummaryDTO } from "@/contracts";

// ------------------------------------------------------------------ shared live instances store

interface LiveInstancesSnapshot {
  data: InstancesResponse | null;
  error: string | null;
  loading: boolean;
}

const MIN_REVALIDATE_MS = 4_000;

let liveSnapshot: LiveInstancesSnapshot = { data: null, error: null, loading: true };
let liveFingerprint = "";
let lastFetchedAt = 0;
let liveInflight: Promise<void> | null = null;
const liveListeners = new Set<() => void>();
const subscriberPollMs = new Map<symbol, number>();
let pollTimer: number | null = null;
let visibilityBound = false;

let showcaseCache: InstancesResponse | null = null;
function getShowcaseSnapshot(): InstancesResponse {
  if (!showcaseCache) showcaseCache = buildShowcaseInstances();
  return showcaseCache;
}

function emitLive() {
  for (const fn of liveListeners) fn();
}

export function computeInstancesFingerprint(res: InstancesResponse): string {
  // 快速指紋：帳戶快照時間、權益、回撤、鎖存、實例狀態、委託數、事件最新 ID 與權益點數
  const acc = res.account;
  const instSig = res.instances
    .map(
      (i) =>
        `${i.strategy_id}:${i.state}:${i.alloc_pct}:${i.multiplier}:${i.pnl_usdt}:${i.updated_at ?? ""}:${i.last_run?.ts ?? ""}:${i.pending_run ? 1 : 0}`,
    )
    .join("|");
  const lastEv = res.events.length ? res.events[0]?.id ?? res.events.length : 0;
  const lastOrd = res.recent_orders.length
    ? `${res.recent_orders[0]?.cl_ord_id ?? ""}:${res.recent_orders[0]?.state ?? ""}`
    : "";
  const curveLen = res.equity_curve.length;
  const curveTail = curveLen ? res.equity_curve[curveLen - 1]?.join(",") : "";
  return [
    acc?.ts ?? "noacc",
    acc?.equity_usdt ?? "",
    acc?.upl_usdt ?? "",
    acc?.margin_usage_pct ?? "",
    acc?.positions.length ?? 0,
    acc?.pending_orders.length ?? 0,
    acc?.algo_orders.length ?? 0,
    res.kill_switch_engaged ? 1 : 0,
    res.disaster_latched ? 1 : 0,
    res.day_dd_pct ?? "",
    res.fees_total_usdt ?? "",
    res.funding_total_usdt ?? "",
    res.orders_total_count ?? 0,
    res.scheduler?.next_run_at ?? "",
    res.scheduler?.error ?? "",
    res.scheduler?.last_monitor_at ?? "",
    lastEv,
    lastOrd,
    curveLen,
    curveTail,
    instSig,
  ].join("#");
}

export async function refreshLiveInstances(force = false): Promise<void> {
  if (!force && liveSnapshot.data && Date.now() - lastFetchedAt < MIN_REVALIDATE_MS) {
    return;
  }
  if (liveInflight) {
    if (!force) return liveInflight;
    await liveInflight.catch(() => {});
  }
  const req = (async () => {
    try {
      const res = await instancesApi.list();
      lastFetchedAt = Date.now();
      const fp = computeInstancesFingerprint(res);
      if (
        fp === liveFingerprint &&
        liveSnapshot.data !== null &&
        liveSnapshot.error === null &&
        !liveSnapshot.loading
      ) {
        return;
      }
      liveFingerprint = fp;
      liveSnapshot = { data: res, error: null, loading: false };
      emitLive();
    } catch (e) {
      const msg = (e as Error).message || "load_failed";
      if (liveSnapshot.error === msg && !liveSnapshot.loading) return;
      liveSnapshot = { data: liveSnapshot.data, error: msg, loading: false };
      emitLive();
    }
  })().finally(() => {
    if (liveInflight === req) liveInflight = null;
  });
  liveInflight = req;
  return req;
}

/** 寫入操作後主動失效並刷新共享帳本 */
export function invalidateInstancesCache(): void {
  lastFetchedAt = 0;
  liveFingerprint = "";
}

/** 供路由預載（hover 連結）背景預熱資料 */
export function prefetchInstances(): void {
  if (typeof window === "undefined") return;
  if (!liveSnapshot.data && !liveInflight) {
    void refreshLiveInstances(false);
  }
}

function effectivePollMs(): number {
  let min = Infinity;
  for (const ms of subscriberPollMs.values()) {
    if (ms > 0 && ms < min) min = ms;
  }
  return Number.isFinite(min) ? min : 0;
}

function reschedulePoll() {
  if (pollTimer !== null) {
    window.clearInterval(pollTimer);
    pollTimer = null;
  }
  if (typeof window === "undefined" || subscriberPollMs.size === 0) return;
  const interval = effectivePollMs();
  if (interval <= 0) return;
  pollTimer = window.setInterval(() => {
    if (!document.hidden && subscriberPollMs.size > 0) {
      void refreshLiveInstances(false);
    }
  }, interval);
}

function ensureVisibilityListener() {
  if (visibilityBound || typeof document === "undefined") return;
  visibilityBound = true;
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && subscriberPollMs.size > 0) {
      if (Date.now() - lastFetchedAt >= MIN_REVALIDATE_MS) {
        void refreshLiveInstances(false);
      }
    }
  });
}

function subscribeLive(cb: () => void) {
  liveListeners.add(cb);
  return () => {
    liveListeners.delete(cb);
  };
}

function getLiveSnapshot() {
  return liveSnapshot;
}

export function useInstances(pollMs = 15000) {
  const { enabled: showcase } = useShowcaseMode();
  const snap = useSyncExternalStore(subscribeLive, getLiveSnapshot, getLiveSnapshot);

  useEffect(() => {
    if (showcase) return;
    ensureVisibilityListener();
    const token = Symbol("instances-sub");
    subscriberPollMs.set(token, pollMs);
    reschedulePoll();
    void refreshLiveInstances(false);
    return () => {
      subscriberPollMs.delete(token);
      reschedulePoll();
    };
  }, [showcase, pollMs]);

  const reload = useCallback(async () => {
    if (showcase) return;
    await refreshLiveInstances(true);
  }, [showcase]);

  if (showcase) {
    return {
      data: getShowcaseSnapshot(),
      error: null as string | null,
      loading: false,
      reload,
      showcase: true,
    };
  }

  return {
    data: snap.data,
    error: snap.error,
    loading: snap.loading,
    reload,
    showcase: false,
  };
}

// ------------------------------------------------------------------ shared single-bot store

interface SingleBotSnapshot {
  run: DemoBotRunSummaryDTO | null;
  ready: boolean;
}

let singleBotSnap: SingleBotSnapshot = { run: null, ready: false };
let singleBotFetchedAt = 0;
let singleBotInflight: Promise<void> | null = null;
const singleBotListeners = new Set<() => void>();
let singleBotTimer: number | null = null;
let singleBotSubs = 0;

function emitSingleBot() {
  for (const fn of singleBotListeners) fn();
}

async function refreshSingleBot(force = false): Promise<void> {
  if (!force && singleBotSnap.ready && Date.now() - singleBotFetchedAt < 8_000) return;
  if (singleBotInflight) return singleBotInflight;
  const req = (async () => {
    const res = await fetchDemoBotOverview();
    singleBotFetchedAt = Date.now();
    const nextRun = res.ok ? res.data.current ?? res.data.runs[0] ?? null : singleBotSnap.run;
    const prevKey = singleBotSnap.run
      ? `${singleBotSnap.run.run_id}:${singleBotSnap.run.state}:${singleBotSnap.run.bars ?? 0}`
      : "null";
    const nextKey = nextRun ? `${nextRun.run_id}:${nextRun.state}:${nextRun.bars ?? 0}` : "null";
    if (singleBotSnap.ready && prevKey === nextKey) return;
    singleBotSnap = { run: nextRun, ready: true };
    emitSingleBot();
  })().finally(() => {
    if (singleBotInflight === req) singleBotInflight = null;
  });
  singleBotInflight = req;
  return req;
}

export function useSingleBot(pollMs = 30000) {
  const snap = useSyncExternalStore(
    (cb) => {
      singleBotListeners.add(cb);
      return () => singleBotListeners.delete(cb);
    },
    () => singleBotSnap,
    () => singleBotSnap,
  );

  useEffect(() => {
    singleBotSubs += 1;
    void refreshSingleBot(false);
    if (singleBotTimer === null) {
      singleBotTimer = window.setInterval(() => {
        if (!document.hidden && singleBotSubs > 0) void refreshSingleBot(false);
      }, pollMs);
    }
    return () => {
      singleBotSubs = Math.max(0, singleBotSubs - 1);
      if (singleBotSubs === 0 && singleBotTimer !== null) {
        window.clearInterval(singleBotTimer);
        singleBotTimer = null;
      }
    };
  }, [pollMs]);

  return snap;
}

// ------------------------------------------------------------------ shared clock hook

let sharedNow = Date.now();
const nowListeners = new Set<() => void>();
let nowTimer: number | null = null;

function subscribeNow(cb: () => void) {
  nowListeners.add(cb);
  if (typeof window !== "undefined" && nowTimer === null) {
    nowTimer = window.setInterval(() => {
      if (document.hidden) return;
      sharedNow = Date.now();
      for (const fn of nowListeners) fn();
    }, 30_000);
  }
  return () => {
    nowListeners.delete(cb);
    if (nowListeners.size === 0 && nowTimer !== null) {
      window.clearInterval(nowTimer);
      nowTimer = null;
    }
  };
}

export function useNow(intervalMs = 30000) {
  // 預設 30s 走全站單一定時器；若呼叫端指定更短週期則走專屬節流定時器
  const globalTick = useSyncExternalStore(
    subscribeNow,
    () => sharedNow,
    () => sharedNow,
  );
  const [customNow, setCustomNow] = useState(() => Date.now());
  useEffect(() => {
    if (intervalMs >= 30_000) return;
    const t = window.setInterval(() => {
      if (!document.hidden) setCustomNow(Date.now());
    }, intervalMs);
    return () => window.clearInterval(t);
  }, [intervalMs]);
  return intervalMs >= 30_000 ? globalTick : customNow;
}

export function untilText(iso: string | null | undefined, now: number): string {
  const t = isoMs(iso);
  if (t === null) return "—";
  const diff = t - now;
  if (diff <= 60_000) return "即將執行";
  const h = Math.floor(diff / 3_600_000);
  const m = Math.floor((diff % 3_600_000) / 60_000);
  return h > 0 ? `${h} 時 ${m} 分後` : `${m} 分後`;
}
