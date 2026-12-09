/**
 * A2 頂欄環境膠囊跨頁聯動 ＋ A3 情報引擎 intel-v2 專屬頁行為級回歸測試：
 * 全數以真實模組與 React renderToStaticMarkup 驗證元件輸出與路由對映，不用純原始碼 regex 充數。
 */
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer } from "vite";

const frontend = fileURLToPath(new URL("..", import.meta.url));
let server;

function createStorage() {
  const m = new Map();
  return {
    getItem: (k) => (m.has(k) ? m.get(k) : null),
    setItem: (k, v) => m.set(k, String(v)),
    removeItem: (k) => m.delete(k),
    clear: () => m.clear(),
  };
}

function installBrowser(hashPath = "/") {
  const ls = createStorage();
  const ss = createStorage();
  globalThis.localStorage = ls;
  globalThis.sessionStorage = ss;
  globalThis.window = {
    localStorage: ls,
    sessionStorage: ss,
    location: {
      pathname: "/",
      search: "",
      hash: `#${hashPath}`,
      href: `http://127.0.0.1:8770/#${hashPath}`,
    },
    history: {
      replaceState: () => {},
      pushState: () => {},
    },
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => {},
    matchMedia: () => ({
      matches: false,
      addEventListener: () => {},
      removeEventListener: () => {},
    }),
  };
  const headStub = { appendChild: () => {}, insertBefore: () => {}, firstChild: null };
  globalThis.document = {
    head: headStub,
    documentElement: {
      style: { setProperty: () => {}, removeProperty: () => {} },
      dataset: {},
      setAttribute: () => {},
      removeAttribute: () => {},
      classList: { add: () => {}, remove: () => {}, toggle: () => {} },
    },
    getElementById: () => null,
    getElementsByTagName: () => [headStub],
    createElement: () => ({
      setAttribute: () => {},
      appendChild: () => {},
      style: {},
    }),
    createTextNode: (t) => ({ textContent: t }),
    hidden: false,
    addEventListener: () => {},
    removeEventListener: () => {},
  };
}

before(async () => {
  installBrowser("/");
  server = await createServer({
    root: frontend,
    server: { middlewareMode: true, ws: false },
    appType: "custom",
    optimizeDeps: { noDiscovery: true, entries: [] },
  });
});

after(async () => {
  delete globalThis.window;
  delete globalThis.document;
  delete globalThis.localStorage;
  delete globalThis.sessionStorage;
  await server?.close();
});

test("A2: getRouteEnvScope 精準區分帳戶環境頁與共用研究/看盤頁", async () => {
  const scopeMod = await server.ssrLoadModule("/src/v2/lib/env-scope.ts");
  assert.equal(scopeMod.getRouteEnvScope("/"), "account");
  assert.equal(scopeMod.getRouteEnvScope("/performance"), "account");
  assert.equal(scopeMod.getRouteEnvScope("/strategies"), "strategies");
  assert.equal(scopeMod.getRouteEnvScope("/strategy/core_tsmom_1d"), "strategies");
  assert.equal(scopeMod.getRouteEnvScope("/risk"), "risk");
  assert.equal(scopeMod.getRouteEnvScope("/live"), "risk");

  assert.equal(scopeMod.supportsEnvSwitcher("account"), true);
  assert.equal(scopeMod.supportsEnvSwitcher("strategies"), true);
  assert.equal(scopeMod.supportsEnvSwitcher("risk"), true);

  assert.equal(scopeMod.getRouteEnvScope("/backtest"), "research");
  assert.equal(scopeMod.getRouteEnvScope("/optimization"), "research");
  assert.equal(scopeMod.getRouteEnvScope("/pro-chart"), "market");
  assert.equal(scopeMod.getRouteEnvScope("/intel-hub"), "market");
  assert.equal(scopeMod.getRouteEnvScope("/intel-v2/proof"), "market");
  assert.equal(scopeMod.getRouteEnvScope("/settings"), "system");

  assert.equal(scopeMod.supportsEnvSwitcher("research"), false);
  assert.equal(scopeMod.supportsEnvSwitcher("market"), false);
  assert.equal(scopeMod.supportsEnvSwitcher("system"), false);
});

test("A2: ModeCapsule 在交易頁渲染三段切換器，在純研究與看盤頁改顯示唯讀作用域徽章", async () => {
  const { RouterProvider } = await server.ssrLoadModule("/src/lib/router.tsx");
  const { ModeCapsule } = await server.ssrLoadModule("/src/v2/components/ModeCapsule.tsx");

  const renderAt = (routePath) => {
    globalThis.window.location.hash = `#${routePath}`;
    return renderToStaticMarkup(
      React.createElement(RouterProvider, null, React.createElement(ModeCapsule)),
    );
  };

  const dashHtml = renderAt("/");
  assert.ok(dashHtml.includes('data-testid="v2-env-switcher"'), "總覽應渲染三段環境切換器");
  assert.ok(dashHtml.includes("OKX 模擬"));

  const stratHtml = renderAt("/strategies");
  assert.ok(stratHtml.includes('data-testid="v2-env-switcher"'), "策略中心應渲染三段環境切換器");
  assert.ok(stratHtml.includes('data-env-scope="strategies"'));

  const riskHtml = renderAt("/risk");
  assert.ok(riskHtml.includes('data-testid="v2-env-switcher"'), "風控頁應渲染三段環境切換器");
  assert.ok(riskHtml.includes('data-env-scope="risk"'));

  const btHtml = renderAt("/backtest");
  assert.ok(!btHtml.includes('data-testid="v2-env-switcher"'), "歷史回測不應顯示誤導性環境切換器");
  assert.ok(btHtml.includes('data-testid="v2-shared-scope-badge"'));
  assert.ok(btHtml.includes("離線研究引擎"));

  const intelHtml = renderAt("/intel-v2/proof");
  assert.ok(!intelHtml.includes('data-testid="v2-env-switcher"'), "情報頁不應顯示誤導性環境切換器");
  assert.ok(intelHtml.includes("公開唯讀行情"));
});

async function loadWorkspaceModulesForEnv(mode) {
  globalThis.localStorage.setItem("catos_v2_env_mode_v1", mode);
  const storeMod = server.moduleGraph.getModuleById(
    `${frontend.replace(/\\/g, "/")}/src/v2/store/v2WorkspaceStore.ts`,
  );
  if (storeMod) server.moduleGraph.invalidateModule(storeMod);
  // 也讓直接匯入 store 的模組重新綁定新實例
  for (const rel of [
    "/src/v2/store/v2WorkspaceStore.ts",
    "/src/pages/risk.tsx",
    "/src/pages/strategies.tsx",
  ]) {
    const m = await server.moduleGraph.getModuleByUrl(rel);
    if (m) server.moduleGraph.invalidateModule(m);
  }
}

test("A2: RiskManagement 依頂欄 envMode 動態調整 OKX 模擬與本機 R1 主次排位，且保留完整 DOM", async () => {
  const { RouterProvider } = await server.ssrLoadModule("/src/lib/router.tsx");
  const { AppShellBypassProvider } = await server.ssrLoadModule("/src/lib/app-shell-bypass.tsx");

  const renderRisk = async (mode, props = {}) => {
    await loadWorkspaceModulesForEnv(mode);
    const { RiskManagement } = await server.ssrLoadModule("/src/pages/risk.tsx");
    globalThis.window.location.hash = "#/risk";
    return renderToStaticMarkup(
      React.createElement(
        RouterProvider,
        null,
        React.createElement(AppShellBypassProvider, null, React.createElement(RiskManagement, props)),
      ),
    );
  };

  const demoHtml = await renderRisk("demo");
  const demoIdx = demoHtml.indexOf('data-testid="risk-okx-demo-section"');
  const localIdx = demoHtml.indexOf('data-testid="risk-local-r1-section"');
  assert.ok(demoIdx > 0 && localIdx > 0, "demo 模式下兩大風控區均須存在");
  assert.ok(demoIdx < localIdx, "demo 模式下 OKX 模擬盤組合風控須置頂於本機 R1 之前");

  const localHtml = await renderRisk("local");
  const demoIdxL = localHtml.indexOf('data-testid="risk-okx-demo-section"');
  const localIdxL = localHtml.indexOf('data-testid="risk-local-r1-section"');
  assert.ok(localIdxL > 0 && demoIdxL > 0, "local 模式下兩大風控區均須存在");
  assert.ok(localIdxL < demoIdxL, "local 模式下本機 R1 須置頂於 OKX 模擬盤之前");

  const liveDirectHtml = await renderRisk("live");
  assert.ok(
    liveDirectHtml.includes('aria-selected="true"') && liveDirectHtml.includes("實盤檢核"),
    "帶著 live 環境跨頁進入 /risk 須直接開啟實盤檢核分頁",
  );
  const liveOverviewHtml = await renderRisk("live", { initialTab: "overview" });
  assert.ok(
    liveOverviewHtml.includes('data-testid="risk-live-lock-banner"'),
    "live 模式下於風控總覽分頁須顯示實盤程式層硬鎖橫幅",
  );

  await loadWorkspaceModulesForEnv("demo");
});

test("A2: StrategyCenter 依頂欄 envMode 呈現實盤硬鎖或虛擬環境聯動提示", async () => {
  const { RouterProvider } = await server.ssrLoadModule("/src/lib/router.tsx");
  const { AppShellBypassProvider } = await server.ssrLoadModule("/src/lib/app-shell-bypass.tsx");

  const renderStrat = async (mode, props = {}) => {
    await loadWorkspaceModulesForEnv(mode);
    const { StrategyCenter } = await server.ssrLoadModule("/src/pages/strategies.tsx");
    globalThis.window.location.hash = "#/strategies";
    return renderToStaticMarkup(
      React.createElement(
        RouterProvider,
        null,
        React.createElement(AppShellBypassProvider, null, React.createElement(StrategyCenter, props)),
      ),
    );
  };

  const liveHtml = await renderStrat("live");
  assert.ok(liveHtml.includes('data-testid="strategies-live-lock-banner"'), "live 模式須呈現實盤硬鎖提示條");
  assert.ok(!liveHtml.includes("組合參數與核准"), "H1 邊界不可回退");

  const localDirectHtml = await renderStrat("local");
  assert.ok(
    localDirectHtml.includes('aria-selected="true"') && localDirectHtml.includes("本機模擬盤"),
    "帶著 local 環境跨頁進入 /strategies 須直接開啟本機模擬盤分頁",
  );
  const localCatalogHtml = await renderStrat("local", { initialTab: "catalog" });
  assert.ok(
    localCatalogHtml.includes('data-testid="strategies-local-hint-banner"'),
    "local 模式於策略庫分頁須呈現虛擬環境提示與快切鍵",
  );

  await loadWorkspaceModulesForEnv("demo");
});

test("A3: route-prefetch V2 模式將 /intel-hub 與 /intel-v2/* 指向 v2IntelEngine", async () => {
  const prefetchMod = await server.ssrLoadModule("/src/lib/route-prefetch.ts");
  prefetchMod.setRoutePrefetchMode("v2");
  assert.equal(prefetchMod.resolveRouteLoaderKey("/intel-hub", "v2"), "v2IntelEngine");
  assert.equal(prefetchMod.resolveRouteLoaderKey("/intel-v2", "v2"), "v2IntelEngine");
  assert.equal(prefetchMod.resolveRouteLoaderKey("/intel-v2/proof", "v2"), "v2IntelEngine");
  assert.equal(prefetchMod.resolveRouteLoaderKey("/intel-v2/options", "v2"), "v2IntelEngine");
  assert.equal(prefetchMod.resolveRouteLoaderKey("/derivatives", "v2"), "v2IntelEngine");
});

test("A3: IntelRadarSection 使用真實後端契約結構正確渲染五態市況、資金費光譜與 SMF 矩陣", async () => {
  const { IntelRadarSection } = await server.ssrLoadModule(
    "/src/v2/components/intel/IntelRadarSection.tsx",
  );
  const sampleRadar = {
    status: "ok",
    scanned_at: "2026-12-09T03:01:31Z",
    bucket_ms: 1796785200000,
    universe_n: 1071,
    deep_n: 60,
    regime: {
      now: { bucket_ms: 1796784300000, major: -87.6, alt: -75.4, context: -13.6, state: "順勢跌" },
      segments_24h: [{ state: "順勢跌", start_ms: 1796700000000, end_ms: 1796784300000, buckets: 4 }],
    },
    fear_greed: [
      { value: 5, label: "Extreme Fear", ts: 1796774400 },
      { value: 7, label: "Extreme Fear", ts: 1796688000 },
    ],
    funding: {
      count: 1071,
      positive: 412,
      zero: 399,
      negative: 260,
      extreme_count: 67,
      extreme_rule: "|年化| >= 100%",
      majors_avg_apr: -2.53,
      by_interval: { "4h": 484, "8h": 583, "1h": 4 },
      histogram_apr: [
        { lo: -1e9, hi: -200, count: 24 },
        { lo: -200, hi: -100, count: 30 },
      ],
      extreme: [],
      table: [],
    },
    oi_water: {
      count: 235,
      median_pct: 1.83,
      p90_pct: 7.4,
      rows: [],
      rule: "OI = Bybit + OKX",
    },
    matrix: [
      {
        symbol: "FIGHT",
        price: 0.025492,
        chg24h_pct: 13.3,
        funding_apr: 74.18,
        smf: 39.8,
        grade: "A",
        patterns: ["增倉或負費率"],
        lights: ["oi_spike_1h"],
        resonance: 4,
        trend: { "15m": 100, "1h": 100, "4h": 100, "1d": 100 },
        vs_btc: { rs_24h_pp: 12.89, corr_1h_7d: -0.053, desync_tfs: ["15m", "1h"], independent: "強" },
        key_levels: { nearest: { level: "prev_day_H", dist_pct: 0.4, within: true } },
        atr_pct: 17.29,
      },
    ],
    desync: [],
    cards: { opened: 0, upgraded: 0, closed: 0 },
  };

  const html = renderToStaticMarkup(React.createElement(IntelRadarSection, { radar: sampleRadar }));
  assert.ok(html.includes("五態市場結構") && html.includes("順勢跌"));
  assert.ok(html.includes("Extreme Fear") && html.includes("1071 檔"));
  assert.ok(html.includes("FIGHT") && html.includes("39.8") && html.includes("+13.30%"));
  assert.ok(!html.includes("NaN") && !html.includes("undefined"));
});
