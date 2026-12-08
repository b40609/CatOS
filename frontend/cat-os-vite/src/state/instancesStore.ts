/**
 * 全站共享 OKX 模擬盤組合實例資料層（零 Recharts 依賴＋sessionStorage 0ms 冷啟動瞬顯鏡像）。
 *
 * 解決舊版每頁各自 useInstances() 的效能瓶頸：
 * 1. 切頁不再丟棄資料、不再閃「讀取中」、不再重複打 118KB /api/portfolio/instances。
 * 2. F5 重整或手機喚醒時，第 1 幀 0ms 直接顯示 sessionStorage 上次唯讀帳本快照，同時背景立即靜默校準換新。
 * 3. 與上次 payload 內容完全一致（或 ETag 304）時保持物件參考不變，消滅每 15 秒全首頁無謂重繪。
 * 4. 分頁隱藏（document.hidden）時自動暫停輪詢，切回前景才按需刷新。
 * 5. 預覽假資料產生器（showcase-instances）改為開啟預覽時動態 import()，正常首屏 0 KB 負擔。
 */
import { useCallback, useEffect, useState, useSyncExternalStore } from "react";
import {
  instancesApi,
  isoMs,
  resetInstancesEtag,
  type InstancesResponse,
} from "@/adapters/strategy-instances-adapter";
import { isShowcaseMode, subscribeShowcaseMode, useShowcaseMode } from "@/adapters/showcase-mode";
import {
  readPersistedSnapshot,
  removePersistedSnapshot,
  writePersistedSnapshot,
} from "@/lib/swr-cache";
import type { DemoBotRunSummaryDTO } from "@/contracts";

// ------------------------------------------------------------------ shared live instances store

export interface LiveInstancesSnapshot {
  data: InstancesResponse | null;
  error: string | null;
  loading: boolean;
  fetchedAt: number | null;
  hydratedFromCache: boolean;
}

export const INSTANCES_PERSIST_KEY = "portfolio:instances";
export const DEFAULT_INSTANCES_POLL_MS = 15_000;
const MIN_REVALIDATE_MS = 4_000;

export function computeInstancesFingerprint(res: InstancesResponse): string {
  const acc = res.account;
  const instSig = res.instances
    .map((i) => `${i.strategy_id}:${i.state}:${i.alloc_pct}:${i.multiplier}:${i.pnl_usdt}:${i.updated_at ?? ""}:${i.last_run?.ts ?? ""}:${i.pending_run ? 1 : 0}`)
    .join("|");
  const lastEv = res.events.length ? res.events[0]?.id ?? res.events.length : 0;
  const lastOrd = res.recent_orders.length ? `${res.recent_orders[0]?.cl_ord_id ?? ""}:${res.recent_orders[0]?.state ?? ""}` : "";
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
    res.day_baseline_known ? 1 : 0,
    res.day_baseline_usdt ?? "",
    res.day_dd_pct ?? "",
    res.disaster_daily_loss_pct ?? "",
    res.single_coin_dir_cap_pct ?? "",
    res.contract_leverage ?? "",
    res.live_locked ? 1 : 0,
    res.spot_permission_missing ? 1 : 0,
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

function loadInitialLiveSnapshot(): { snapshot: LiveInstancesSnapshot; fingerprint: string } {
  if (typeof window !== "undefined" && !isShowcaseMode()) {
    const persisted = readPersistedSnapshot<InstancesResponse>(INSTANCES_PERSIST_KEY);
    if (persisted?.value && Array.isArray(persisted.value.instances)) {
      return {
        snapshot: {
          data: persisted.value,
          error: null,
          loading: false,
          fetchedAt: persisted.fetchedAt,
          hydratedFromCache: true,
        },
        fingerprint: computeInstancesFingerprint(persisted.value),
      };
    }
  }
  return {
    snapshot: {
      data: null,
      error: null,
      loading: true,
      fetchedAt: null,
      hydratedFromCache: false,
    },
    fingerprint: "",
  };
}

const initialLive = loadInitialLiveSnapshot();
let liveSnapshot: LiveInstancesSnapshot = initialLive.snapshot;
let liveFingerprint = initialLive.fingerprint;
// lastFetchedAt 維持 0：即使已從 sessionStorage 0ms 瞬顯舊快照，首次掛載仍必定立即向後端打真實請求靜默換新
let lastFetchedAt = 0;
let liveInflight: Promise<void> | null = null;
const liveListeners = new Set<() => void>();
const subscriberPollMs = new Map<symbol, number>();
let pollTimer: number | null = null;
let visibilityBound = false;

let showcaseCache: InstancesResponse | null = null;
let showcaseLoading: Promise<void> | null = null;

function ensureShowcaseSnapshotLoaded() {
  if (showcaseCache || showcaseLoading) return;
  showcaseLoading = import("@/adapters/showcase-instances")
    .then((m) => {
      showcaseCache = m.buildShowcaseInstances();
      emitLive();
    })
    .finally(() => {
      showcaseLoading = null;
    });
}

function emitLive() {
  for (const fn of liveListeners) fn();
}

subscribeShowcaseMode(() => {
  removePersistedSnapshot(INSTANCES_PERSIST_KEY);
  resetInstancesEtag();
  lastFetchedAt = 0;
});

/** 重新由 sessionStorage 水合初始狀態（亦供測試模擬 F5 重整生命週期） */
export function hydrateLiveInstancesFromStorage(): LiveInstancesSnapshot {
  const next = loadInitialLiveSnapshot();
  liveSnapshot = next.snapshot;
  liveFingerprint = next.fingerprint;
  lastFetchedAt = 0;
  resetInstancesEtag();
  emitLive();
  return liveSnapshot;
}

export async function refreshLiveInstances(force = false): Promise<void> {
  if (!force && lastFetchedAt > 0 && liveSnapshot.data && Date.now() - lastFetchedAt < MIN_REVALIDATE_MS) {
    return;
  }
  if (liveInflight) {
    if (!force) return liveInflight;
    await liveInflight.catch(() => {});
  }
  const req = (async () => {
    try {
      const res = await instancesApi.list();
      const now = Date.now();
      lastFetchedAt = now;
      writePersistedSnapshot(INSTANCES_PERSIST_KEY, res, undefined, now);
      const fp = computeInstancesFingerprint(res);
      const pollFloor = effectivePollMs() || DEFAULT_INSTANCES_POLL_MS;
      if (
        fp === liveFingerprint &&
        liveSnapshot.data !== null &&
        liveSnapshot.error === null &&
        !liveSnapshot.loading
      ) {
        if (
          !liveSnapshot.hydratedFromCache &&
          liveSnapshot.fetchedAt !== null &&
          now - liveSnapshot.fetchedAt < pollFloor
        ) {
          return;
        }
        liveSnapshot = {
          data: liveSnapshot.data,
          error: null,
          loading: false,
          fetchedAt: now,
          hydratedFromCache: false,
        };
        emitLive();
        return;
      }
      liveFingerprint = fp;
      liveSnapshot = {
        data: res,
        error: null,
        loading: false,
        fetchedAt: now,
        hydratedFromCache: false,
      };
      emitLive();
    } catch (e) {
      const msg = (e as Error).message || "load_failed";
      if (liveSnapshot.error === msg && !liveSnapshot.loading) return;
      liveSnapshot = {
        data: liveSnapshot.data,
        error: msg,
        loading: false,
        fetchedAt: liveSnapshot.fetchedAt,
        hydratedFromCache: liveSnapshot.hydratedFromCache,
      };
      emitLive();
    }
  })().finally(() => {
    if (liveInflight === req) liveInflight = null;
  });
  liveInflight = req;
  return req;
}

/** 寫入操作後主動失效並清除 sessionStorage 鏡像與 ETag */
export function invalidateInstancesCache(): void {
  lastFetchedAt = 0;
  liveFingerprint = "";
  resetInstancesEtag();
  removePersistedSnapshot(INSTANCES_PERSIST_KEY);
}

/** 供路由預載（hover 連結）背景預熱資料 */
export function prefetchInstances(): void {
  if (typeof window === "undefined") return;
  if ((lastFetchedAt === 0 || !liveSnapshot.data) && !liveInflight) {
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

export function getLiveSnapshot() {
  return liveSnapshot;
}

export function useInstances(pollMs = DEFAULT_INSTANCES_POLL_MS) {
  const { enabled: showcase } = useShowcaseMode();
  const snap = useSyncExternalStore(subscribeLive, getLiveSnapshot, getLiveSnapshot);

  useEffect(() => {
    if (showcase) {
      ensureShowcaseSnapshotLoaded();
      return;
    }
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
    invalidateInstancesCache();
    await refreshLiveInstances(true);
  }, [showcase]);

  if (showcase) {
    ensureShowcaseSnapshotLoaded();
    return {
      data: showcaseCache,
      error: null as string | null,
      loading: showcaseCache === null,
      fetchedAt: null as number | null,
      hydratedFromCache: false,
      pollMs,
      reload,
      showcase: true,
    };
  }

  return {
    data: snap.data,
    error: snap.error,
    loading: snap.loading,
    fetchedAt: snap.fetchedAt,
    hydratedFromCache: snap.hydratedFromCache,
    pollMs,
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
    const { fetchDemoBotOverview } = await import("@/adapters/demo-bot-api-adapter");
    const res = await fetchDemoBotOverview();
    singleBotFetchedAt = Date.now();
    const nextRun = res.ok ? res.data.current ?? res.data.runs[0] ?? null : singleBotSnap.run;
    const prevKey = singleBotSnap.run ? `${singleBotSnap.run.run_id}:${singleBotSnap.run.state}:${singleBotSnap.run.bars ?? 0}` : "null";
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
