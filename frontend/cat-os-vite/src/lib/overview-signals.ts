/**
 * Shared read-only workspace signal loader for Overview cards (Strategy Pipeline & Action Queue).
 * Fetches /api/research/catalog, /api/workspace/replay and /api/workspace/demo-bot in normal mode;
 * returns synchronized design-review fixtures only when `?preview=pick` is active.
 *
 * 效能設計：
 * - 所有子頁 adapter 與預覽假資料皆採動態 import()，不在首屏靜態打包。
 * - 初次背景請求排在首幀完成後，並透過 startTransition 低優先序更新，避免與首屏帳本渲染擠成單一 LongTask。
 */
import { startTransition, useEffect, useState } from 'react';
import { isPreviewPickMode, subscribeShowcaseMode } from '@/adapters/showcase-mode';
import { readPersistedSnapshot } from '@/lib/swr-cache';
import type { ResearchCatalog } from '@/adapters/research-api-adapter';
import type { DemoBotOverviewDTO } from '@/contracts/demo-bot';
import type { ReplayOverviewDTO } from '@/contracts/replay';

export interface OverviewSignals {
  previewPick: boolean;
  loaded: boolean;
  catalog: ResearchCatalog | null;
  replay: ReplayOverviewDTO | null;
  demoBot: DemoBotOverviewDTO | null;
  catalogError: string | null;
  replayError: string | null;
  demoBotError: string | null;
}

function buildInitialSignals(): OverviewSignals {
  const hydratedCatalog =
    typeof window !== 'undefined' && !isPreviewPickMode()
      ? readPersistedSnapshot<ResearchCatalog>('research:catalog')?.value ?? null
      : null;
  return {
    previewPick: false,
    loaded: hydratedCatalog !== null,
    catalog: hydratedCatalog,
    replay: null,
    demoBot: null,
    catalogError: null,
    replayError: null,
    demoBotError: null,
  };
}

const EMPTY_SIGNALS: OverviewSignals = {
  previewPick: false,
  loaded: false,
  catalog: null,
  replay: null,
  demoBot: null,
  catalogError: null,
  replayError: null,
  demoBotError: null,
};

const POLL_MS = 30_000;

let cached: OverviewSignals = buildInitialSignals();
let inflight: Promise<OverviewSignals> | null = null;
let fetchedOnce = false;
const listeners = new Set<(s: OverviewSignals) => void>();
let pollTimer: number | null = null;

function publish(next: OverviewSignals) {
  cached = next;
  startTransition(() => {
    for (const fn of listeners) fn(next);
  });
}

async function refreshSignals(): Promise<OverviewSignals> {
  if (isPreviewPickMode()) {
    const { buildShowcaseDemoBotOverview } = await import('@/adapters/showcase-fixtures');
    const next: OverviewSignals = {
      ...EMPTY_SIGNALS,
      previewPick: true,
      loaded: true,
      demoBot: buildShowcaseDemoBotOverview(),
    };
    fetchedOnce = true;
    publish(next);
    return next;
  }
  if (inflight) return inflight;
  inflight = (async () => {
    const [researchMod, replayMod, demoMod] = await Promise.all([
      import('@/adapters/research-api-adapter'),
      import('@/adapters/replay-api-adapter'),
      import('@/adapters/demo-bot-api-adapter'),
    ]);
    const catalogPromise = researchMod.researchApi
      .getCatalog()
      .then((data) => ({ data, error: null as string | null }))
      .catch((err: any) => ({
        data: null as ResearchCatalog | null,
        error: typeof err?.detail === 'string' ? err.detail : 'network_error',
      }));
    const [catalogRes, replayRes, demoRes] = await Promise.all([
      catalogPromise,
      replayMod.fetchReplayOverview(),
      demoMod.fetchDemoBotOverview(),
    ]);
    const next: OverviewSignals = {
      previewPick: false,
      loaded: true,
      catalog: catalogRes.data,
      replay: replayRes.ok ? replayRes.data : null,
      demoBot: demoRes.ok ? demoRes.data : null,
      catalogError: catalogRes.error,
      replayError: replayRes.ok || replayRes.error === 'aborted' ? null : replayRes.error,
      demoBotError: demoRes.ok || demoRes.error === 'aborted' ? null : demoRes.error,
    };
    fetchedOnce = true;
    publish(next);
    return next;
  })().finally(() => {
    inflight = null;
  });
  return inflight;
}

function ensurePolling() {
  if (typeof window === 'undefined' || isPreviewPickMode()) return;
  if (pollTimer === null) {
    pollTimer = window.setInterval(() => {
      if (!document.hidden && listeners.size > 0) void refreshSignals();
    }, POLL_MS);
  }
}

function stopPollingIfIdle() {
  if (listeners.size === 0 && pollTimer !== null) {
    window.clearInterval(pollTimer);
    pollTimer = null;
  }
}

export function useOverviewSignals(): OverviewSignals {
  const [state, setState] = useState<OverviewSignals>(() =>
    isPreviewPickMode()
      ? { ...EMPTY_SIGNALS, previewPick: true, loaded: false }
      : cached
  );

  useEffect(() => {
    listeners.add(setState);
    let initialTimer: number | null = null;
    const sync = () => {
      if (isPreviewPickMode()) {
        if (pollTimer !== null) {
          window.clearInterval(pollTimer);
          pollTimer = null;
        }
        void refreshSignals();
      } else {
        void refreshSignals();
        ensurePolling();
      }
    };
    if (isPreviewPickMode()) {
      void refreshSignals();
    } else {
      if (!fetchedOnce || cached.previewPick) {
        // 延後至首屏關鍵渲染之後執行，避免與首屏帳本 API 回應擠在同一主執行緒 Task
        initialTimer = window.setTimeout(() => {
          void refreshSignals();
        }, 120);
      } else {
        setState(cached);
      }
      ensurePolling();
    }
    const unsubShowcase = subscribeShowcaseMode(() => {
      sync();
    });
    return () => {
      if (initialTimer !== null) window.clearTimeout(initialTimer);
      unsubShowcase();
      listeners.delete(setState);
      stopPollingIfIdle();
    };
  }, []);

  return state;
}
