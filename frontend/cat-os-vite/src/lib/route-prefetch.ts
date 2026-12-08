/**
 * 統一路由 Chunk 載入表與智慧預載引擎。
 *
 * 1. App.tsx 的 React.lazy 與側邊欄/Link 的 hover/pointerdown prefetch 共用同一份 loader，
 *    滑鼠移到連結瞬間就已把 JS chunk 與關鍵唯讀 API 資料送進記憶體，點下去 0ms 瞬切。
 * 2. 所有子頁專屬 API adapter 皆改用動態 import()，確保首屏 0 KB 子頁 adapter 靜態打包負擔。
 * 3. 首頁就緒後於瀏覽器閒置期（requestIdleCallback）靜默預載最高頻輕量頁 chunk，不干擾首屏載入。
 */
import { prefetchInstances } from "@/state/instancesStore";
import { isPreviewPickMode } from "@/adapters/showcase-mode";

export const routeChunkLoaders = {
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

type LoaderKey = keyof typeof routeChunkLoaders;

const PATH_TO_LOADER: Record<string, LoaderKey> = {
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
  "/macro": "intelHub",
  "/derivatives": "intelHub",
  "/us-stocks": "intelHub",
};

const prefetchedChunks = new Set<LoaderKey>();
const prefetchedDataAt = new Map<string, number>();

function cleanPath(raw: string): string {
  const s = raw.split("?")[0].split("#")[0].trim();
  if (!s || s === "/") return "/";
  const withSlash = s.startsWith("/") ? s : `/${s}`;
  return withSlash.length > 1 && withSlash.endsWith("/") ? withSlash.slice(0, -1) : withSlash;
}

/** 僅預載 JS chunk（適合首頁 idle 靜默預熱，不打額外 API） */
export function prefetchRouteChunk(rawPath: string): void {
  const path = cleanPath(rawPath);
  const key: LoaderKey | undefined =
    PATH_TO_LOADER[path] ?? (path.startsWith("/strategy/") ? "strategyDetail" : undefined);
  if (!key || prefetchedChunks.has(key)) return;
  prefetchedChunks.add(key);
  void routeChunkLoaders[key]().catch(() => {
    prefetchedChunks.delete(key);
  });
}

/** 預載目標路由的 JS chunk ＋ 關鍵唯讀 API 資料（滑鼠 hover / focus / pointerdown 導覽連結時呼叫） */
export function prefetchRoute(rawPath: string): void {
  const path = cleanPath(rawPath);
  prefetchRouteChunk(path);

  if (typeof window === "undefined" || isPreviewPickMode()) return;
  const now = Date.now();
  const prev = prefetchedDataAt.get(path) ?? 0;
  if (now - prev < 15_000) return;
  prefetchedDataAt.set(path, now);

  if (path === "/" || path === "/performance" || path === "/account" || path.startsWith("/strategy/")) {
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
  } else if (path === "/intel-hub" || path === "/macro") {
    void import("@/adapters/pro-analytics-adapter")
      .then((m) => m.fetchLiveMacro(false))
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
    const ric = (window as unknown as { requestIdleCallback?: (cb: () => void, opts?: { timeout: number }) => number }).requestIdleCallback;
    if (typeof ric === "function") {
      ric(loadNext, { timeout: 2000 });
    } else {
      window.setTimeout(loadNext, 400);
    }
  };

  window.setTimeout(scheduleStep, 2200);
}
