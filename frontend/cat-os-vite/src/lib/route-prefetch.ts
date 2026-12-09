/**
 * 統一路由 Chunk 載入表與智慧預載引擎（相容 V1 與 V2 原生路由）。
 *
 * 1. V2App / App 的 React.lazy 與側邊欄 / 底欄 / CommandPalette 的 hover/focus/pointerdown 預載共用同一份 memoized loader，
 *    滑鼠移到連結瞬間就把 JS chunk 與關鍵唯讀 API 資料送進記憶體，點下去 0ms 瞬切。
 * 2. 所有子頁專屬 API adapter 皆改用動態 import()，確保首屏 0 KB 子頁 adapter 靜態打包負擔。
 * 3. 首頁就緒後於瀏覽器閒置期（requestIdleCallback）靜默預載最高頻輕量頁 chunk，不提前下載 Recharts/KLine。
 */
import { prefetchInstances } from "@/state/instancesStore";
import { isPreviewPickMode } from "@/adapters/showcase-mode";

const rawRouteChunkLoaders = {
  v2Performance: () => import("@/v2/pages/V2PerformancePage"),
  v2IntelEngine: () => import("@/v2/pages/V2IntelEnginePage"),
  performance: () => import("@/pages/performance"),
  risk: () => import("@/pages/risk"),
  strategies: () => import("@/pages/strategies"),
  settings: () => import("@/pages/settings"),
  backtest: () => import("@/pages/backtest"),
  optimization: () => import("@/pages/optimization"),
  validation: () => import("@/pages/validation"),
  proChart: () => import("@/pages/pro-chart"),
  radar: () => import("@/pages/radar"),
  flows: () => import("@/pages/flows"),
  news: () => import("@/pages/news"),
  copy: () => import("@/pages/copy"),
  botStudio: () => import("@/pages/bot-studio"),
  aiLab: () => import("@/pages/ai-lab"),
  researchLab: () => import("@/pages/research-lab"),
  account: () => import("@/pages/account"),
  strategyDetail: () => import("@/pages/strategy-detail"),
  intelHub: () => import("@/pages/intel-hub"),
} as const;

export type RouteLoaderKey = keyof typeof rawRouteChunkLoaders;
type LoaderReturn<K extends RouteLoaderKey> = ReturnType<(typeof rawRouteChunkLoaders)[K]>;

const loaderPromiseCache: Partial<Record<RouteLoaderKey, Promise<unknown>>> = {};

function memoLoader<K extends RouteLoaderKey>(key: K): () => LoaderReturn<K> {
  return () => {
    const hit = loaderPromiseCache[key];
    if (hit) return hit as LoaderReturn<K>;
    const p = rawRouteChunkLoaders[key]().catch((err) => {
      delete loaderPromiseCache[key];
      throw err;
    });
    loaderPromiseCache[key] = p;
    return p as LoaderReturn<K>;
  };
}

export const routeChunkLoaders = {
  v2Performance: memoLoader("v2Performance"),
  v2IntelEngine: memoLoader("v2IntelEngine"),
  performance: memoLoader("performance"),
  risk: memoLoader("risk"),
  strategies: memoLoader("strategies"),
  settings: memoLoader("settings"),
  backtest: memoLoader("backtest"),
  optimization: memoLoader("optimization"),
  validation: memoLoader("validation"),
  proChart: memoLoader("proChart"),
  radar: memoLoader("radar"),
  flows: memoLoader("flows"),
  news: memoLoader("news"),
  copy: memoLoader("copy"),
  botStudio: memoLoader("botStudio"),
  aiLab: memoLoader("aiLab"),
  researchLab: memoLoader("researchLab"),
  account: memoLoader("account"),
  strategyDetail: memoLoader("strategyDetail"),
  intelHub: memoLoader("intelHub"),
} as const;

let v2ShellMode = false;

/** 由 V2App 啟用，讓 /performance 與 /review 預載 V2PerformancePage 而非舊版 performance.tsx */
export function setRoutePrefetchMode(mode: "v1" | "v2"): void {
  v2ShellMode = mode === "v2";
}

export function getRoutePrefetchMode(): "v1" | "v2" {
  return v2ShellMode ? "v2" : "v1";
}

const PATH_TO_LOADER_BASE: Record<string, RouteLoaderKey> = {
  "/performance": "performance",
  "/review": "performance",
  "/risk": "risk",
  "/live": "risk",
  "/logs": "risk",
  "/strategies": "strategies",
  "/demo-bot": "strategies",
  "/bots": "strategies",
  "/settings": "settings",
  "/backtest": "backtest",
  "/optimization": "optimization",
  "/validation": "validation",
  "/pro-chart": "proChart",
  "/radar": "radar",
  "/markets": "radar",
  "/flows": "flows",
  "/news": "news",
  "/copy": "copy",
  "/bot-studio": "botStudio",
  "/ai-lab": "aiLab",
  "/research-lab": "researchLab",
  "/account": "account",
  "/intel-hub": "intelHub",
  "/intel-v2": "v2IntelEngine",
  "/intel-v2/cards": "v2IntelEngine",
  "/intel-v2/proof": "v2IntelEngine",
  "/intel-v2/options": "v2IntelEngine",
  "/intel-v2/onchain": "v2IntelEngine",
  "/macro": "intelHub",
  "/derivatives": "intelHub",
  "/us-stocks": "intelHub",
};

const prefetchedChunks = new Set<RouteLoaderKey>();
const prefetchedDataAt = new Map<string, number>();

export function cleanRoutePath(raw: string): string {
  const s = raw.split("?")[0].split("#")[0].trim();
  if (!s || s === "/") return "/";
  const withSlash = s.startsWith("/") ? s : `/${s}`;
  return withSlash.length > 1 && withSlash.endsWith("/") ? withSlash.slice(0, -1) : withSlash;
}

export function resolveRouteLoaderKey(
  rawPath: string,
  mode: "v1" | "v2" = v2ShellMode ? "v2" : "v1",
): RouteLoaderKey | undefined {
  const path = cleanRoutePath(rawPath);
  if (mode === "v2" && (path === "/performance" || path === "/review")) {
    return "v2Performance";
  }
  if (
    mode === "v2" &&
    (path === "/intel-hub" ||
      path === "/intel-v2" ||
      path.startsWith("/intel-v2/") ||
      path === "/macro" ||
      path === "/derivatives" ||
      path === "/us-stocks")
  ) {
    return "v2IntelEngine";
  }
  return PATH_TO_LOADER_BASE[path] ?? (path.startsWith("/strategy/") ? "strategyDetail" : undefined);
}

/** 僅預載 JS chunk（適合首頁 idle 靜默預熱，不打額外 API） */
export function prefetchRouteChunk(rawPath: string): void {
  const key = resolveRouteLoaderKey(rawPath);
  if (!key || prefetchedChunks.has(key)) return;
  prefetchedChunks.add(key);
  void routeChunkLoaders[key]().catch(() => {
    prefetchedChunks.delete(key);
  });
}

/** 預載目標路由的 JS chunk ＋ 關鍵唯讀 API 資料（滑鼠 hover / focus / pointerdown 導覽連結時呼叫） */
export function prefetchRoute(rawPath: string): void {
  const path = cleanRoutePath(rawPath);
  prefetchRouteChunk(path);

  if (typeof window === "undefined" || isPreviewPickMode()) return;
  const now = Date.now();
  const prev = prefetchedDataAt.get(path) ?? 0;
  if (now - prev < 15_000) return;
  prefetchedDataAt.set(path, now);

  if (path === "/" || path === "/performance" || path === "/review" || path === "/account" || path.startsWith("/strategy/")) {
    prefetchInstances();
  } else if (path === "/strategies" || path === "/demo-bot" || path === "/bots") {
    prefetchInstances();
    void import("@/adapters/research-api-adapter")
      .then((m) => m.researchApi.getCatalog())
      .catch(() => {});
    void import("@/adapters/demo-bot-api-adapter")
      .then((m) => m.fetchDemoBotDeployable())
      .catch(() => {});
  } else if (path === "/backtest" || path === "/optimization" || path === "/validation") {
    void import("@/adapters/research-api-adapter")
      .then((m) => Promise.all([m.researchApi.getCatalog(), m.researchApi.getRuns()]))
      .catch(() => {});
  } else if (path === "/radar" || path === "/markets") {
    void import("@/adapters/pro-analytics-adapter")
      .then((m) => Promise.all([m.fetchProRadar("all"), m.fetchLiveOkxMarket(false)]))
      .catch(() => {});
  } else if (path === "/pro-chart") {
    void import("@/adapters/pro-analytics-adapter")
      .then((m) => Promise.all([m.fetchProCatalog(), m.fetchLiveCandles("BTC-USDT-SWAP", "4H", 300, false)]))
      .catch(() => {});
  } else if (path === "/intel-hub" || path === "/intel-v2" || path.startsWith("/intel-v2/")) {
    void import("@/adapters/intel-v2-adapter")
      .then((m) => Promise.all([m.fetchIntelV2StatusData(false), m.fetchIntelV2Radar(false)]))
      .catch(() => {});
  } else if (path === "/macro") {
    void import("@/adapters/pro-analytics-adapter")
      .then((m) => m.fetchLiveMacro(false))
      .catch(() => {});
  } else if (path === "/derivatives") {
    void import("@/adapters/intel-v2-adapter")
      .then((m) => m.fetchIntelV2Options("BTC", false, false))
      .catch(() => {});
  } else if (path === "/us-stocks") {
    void import("@/adapters/pro-analytics-adapter")
      .then((m) => m.fetchLiveUsStocks(false))
      .catch(() => {});
  } else if (path === "/settings") {
    void import("@/adapters/research-api-adapter")
      .then((m) => m.researchApi.getVersion())
      .catch(() => {});
  }
}

let idleScheduled = false;

/** 首頁渲染完成後於瀏覽器閒置期靜默預載輕量高頻子頁（不提前下載巨型 Recharts/KLine 套件，重頁由 hover 瞬間預熱） */
export function scheduleIdlePrefetch(): void {
  if (idleScheduled || typeof window === "undefined") return;
  idleScheduled = true;
  const lightHotRoutes = ["/performance", "/risk", "/strategies", "/radar", "/settings"];
  let idx = 0;

  const loadNext = () => {
    if (idx >= lightHotRoutes.length) return;
    if (document.hidden) {
      window.setTimeout(loadNext, 2000);
      return;
    }
    prefetchRouteChunk(lightHotRoutes[idx++]);
    if (idx < lightHotRoutes.length) {
      scheduleStep();
    }
  };

  const scheduleStep = () => {
    const ric = (
      window as unknown as {
        requestIdleCallback?: (cb: () => void, opts?: { timeout: number }) => number;
      }
    ).requestIdleCallback;
    if (typeof ric === "function") {
      ric(loadNext, { timeout: 2000 });
    } else {
      window.setTimeout(loadNext, 400);
    }
  };

  window.setTimeout(scheduleStep, 2200);
}
