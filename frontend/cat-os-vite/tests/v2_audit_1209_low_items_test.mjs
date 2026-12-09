/**
 * 2026-12-09 稽核低優先／既有細項（L1、L2、L3、L6、L8、L10）真實行為回歸測試：
 * 全部透過實跑函式、React renderToStaticMarkup 與真實狀態機／fetch 驅動驗證，不用原始碼 regex 冒充。
 */
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

const frontend = fileURLToPath(new URL('..', import.meta.url));
let server;
let fetchHandler = async () => new Response('{}', { status: 200 });

function createMemoryStorage() {
  const map = new Map();
  return {
    get length() {
      return map.size;
    },
    key(i) {
      return [...map.keys()][i] ?? null;
    },
    getItem(k) {
      return map.has(k) ? map.get(k) : null;
    },
    setItem(k, v) {
      map.set(k, String(v));
    },
    removeItem(k) {
      map.delete(k);
    },
    clear() {
      map.clear();
    },
  };
}

function stripTags(html) {
  return html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();
}

function extractTestIdText(html, testId) {
  const m = html.match(new RegExp(`data-testid="${testId}"[^>]*>([\\s\\S]*?)<\\/(?:div|span|p)>`));
  assert.ok(m, `缺少 data-testid="${testId}" 節點`);
  return stripTags(m[1]);
}

function buildPortfolioFixture(overrides = {}) {
  const accountBase = {
    ts: '2026-12-09T01:00:00Z',
    equity_usdt: '65024.07',
    avail_usdt: '40000.00',
    imr_usdt: '12000.00',
    mmr_usdt: '1200.00',
    upl_usdt: '0.00',
    mgn_ratio: '19.2',
    margin_usage_pct: '18.45',
    positions: [
      {
        inst_id: 'BTC-USDT-SWAP',
        contracts: '20',
        qty: '-0.20',
        avg_px: '98000',
        mark_px: '99500',
        notional_usdt: '19900.00',
        upl_usdt: '-1000.55',
        upl_ratio: '-0.05',
        imr_usdt: '6633',
        liq_px: '185000',
        lever: '3',
        mgn_mode: 'cross',
      },
      {
        inst_id: 'ETH-USDT-SWAP',
        contracts: '30',
        qty: '3.0',
        avg_px: '3500',
        mark_px: '3270',
        notional_usdt: '9810.00',
        upl_usdt: '-690.42',
        upl_ratio: '-0.06',
        imr_usdt: '3270',
        liq_px: '2100',
        lever: '3',
        mgn_mode: 'cross',
      },
    ],
    spot: [
      { ccy: 'OKB', qty: '100', eq_usd: '5200.00' },
      { ccy: 'ETH', qty: '1', eq_usd: '3450.00' },
      { ccy: 'USDT', qty: '40000', eq_usd: '40000.00' },
    ],
    pending_orders: [],
    algo_orders: [],
    marks: { 'BTC-USDT-SWAP': '99500', 'ETH-USDT-SWAP': '3270' },
  };

  return {
    instances: [
      {
        strategy_id: 'core_tsmom_1d',
        label: 'BTC 日線動能',
        meta: { name: 'BTC 日線動能' },
        state: 'running',
        stop_mode: 'flatten',
        alloc_pct: '31',
        multiplier: '1.5',
        started_at: '2026-12-04T00:05:00Z',
        stopped_at: null,
        updated_at: '2026-12-09T00:05:00Z',
        last_qty: { 'BTC-USDT-SWAP': '-0.20' },
        last_marks: { 'BTC-USDT-SWAP': '99500' },
        pnl_usdt: '-688.94',
        pnl_curve: [
          ['2026-12-08T00:05:00Z', '-500.00'],
          ['2026-12-09T00:05:00Z', '-688.94'],
        ],
        runs: [],
        last_run: { ts: '2026-12-09T00:05:00Z', trigger: 'daily', ok: true },
      },
      {
        strategy_id: 'extra_unassigned_strat',
        label: '未歸屬測試策略',
        meta: { name: '未歸屬測試策略' },
        state: 'paused',
        stop_mode: 'keep',
        alloc_pct: '10',
        multiplier: '1',
        started_at: '2026-12-04T00:05:00Z',
        stopped_at: null,
        updated_at: '2026-12-09T00:05:00Z',
        last_qty: {},
        last_marks: {},
        pnl_usdt: '15.00',
        pnl_curve: [],
        runs: [],
        last_run: null,
      },
    ],
    scheduler: {
      enabled: true,
      thread_alive: true,
      daily_run_time_taipei: '08:05',
      next_run_at: '2026-12-10T00:05:00Z',
    },
    account: accountBase,
    equity_curve: [
      ['2026-12-08T00:05:00Z', '66200.00'],
      ['2026-12-08T12:05:00Z', '65500.00'],
      ['2026-12-09T01:00:00Z', '65024.07'],
    ],
    attribution: [
      {
        inst_id: 'BTC-USDT-SWAP',
        qty: '-0.20',
        position: accountBase.positions[0],
        shares: [{ strategy_id: 'core_tsmom_1d', qty: '-0.20' }],
        other_qty: '0',
      },
    ],
    recent_orders: [],
    events: [],
    funding_total_usdt: '12.40',
    fees_total_usdt: '45.80',
    orders_total_count: 39,
    spot_permission_missing: false,
    alloc_used_pct: '41',
    kill_switch_engaged: false,
    disaster_latched: false,
    day_baseline_usdt: '66000.00',
    day_baseline_known: true,
    taipei_day: '2026-12-09',
    day_dd_pct: '-1.48',
    disaster_daily_loss_pct: '20',
    contract_leverage: '3',
    single_coin_dir_cap_pct: '20',
    live_locked: true,
    ...overrides,
  };
}

before(async () => {
  const localStorage = createMemoryStorage();
  const sessionStorage = createMemoryStorage();
  globalThis.localStorage = localStorage;
  globalThis.sessionStorage = sessionStorage;
  globalThis.fetch = (input, init) => fetchHandler(input, init);
  globalThis.window = {
    location: { href: 'http://127.0.0.1:8770/#/', search: '', hash: '#/', pathname: '/' },
    history: { pushState() {}, replaceState() {} },
    localStorage,
    sessionStorage,
    fetch: globalThis.fetch,
    innerWidth: 1440,
    innerHeight: 900,
    matchMedia: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }),
    addEventListener() {},
    removeEventListener() {},
    setInterval: () => 1,
    clearInterval() {},
    setTimeout: (fn, ms) => setTimeout(fn, ms),
    clearTimeout: (id) => clearTimeout(id),
    requestAnimationFrame: () => 1,
    cancelAnimationFrame() {},
  };
  globalThis.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };

  server = await createServer({
    root: frontend,
    server: { middlewareMode: true, ws: false, hmr: false },
    appType: 'custom',
    optimizeDeps: { noDiscovery: true, entries: [] },
  });
});

after(async () => {
  await server?.close();
  delete globalThis.ResizeObserver;
  delete globalThis.window;
  delete globalThis.localStorage;
  delete globalThis.sessionStorage;
});

test('L1 與 L2 渲染行為：V2EquityCard 未實現盈虧累加持倉（-$1,690.97），有效槓桿僅計 SWAP（0.46x）不含現貨', async () => {
  const { StaticPortfolioDashboardProvider } = await server.ssrLoadModule('/src/state/dashboardData.tsx');
  const { V2EquityCard } = await server.ssrLoadModule('/src/v2/components/cards/V2EquityCard.tsx');
  const { portfolioFigures, isSwapPosition } = await server.ssrLoadModule('/src/lib/portfolio-dashboard.ts');

  const fixture = buildPortfolioFixture();
  const fig = portfolioFigures(fixture);
  assert.equal(fig.upl, -1690.97);
  assert.equal(fig.grossNotional, 38360, '持倉總估值應包含 SWAP (29,710) + OKB (5,200) + ETH (3,450)');
  assert.ok(Math.abs(fig.effectiveLeverage - (29710 / 65024.07)) < 1e-12);

  // inst_type 顯式標記優先於 inst_id 字尾
  assert.equal(isSwapPosition({ inst_id: 'BTC-USDT-SWAP' }), true);
  assert.equal(isSwapPosition({ inst_id: 'OKB-USDT' }), false);
  assert.equal(isSwapPosition({ inst_id: 'CUSTOM-PERP', inst_type: 'SWAP' }), true);
  assert.equal(isSwapPosition({ inst_id: 'BTC-USDT-SWAP', inst_type: 'SPOT' }), false);

  // 僅持有現貨、無 SWAP 持倉 -> grossNotional > 0 但 effectiveLeverage = 0
  const spotOnly = portfolioFigures(
    buildPortfolioFixture({
      account: {
        ...fixture.account,
        positions: [
          { ...fixture.account.positions[0], inst_id: 'OKB-USDT', inst_type: 'SPOT', notional_usdt: '5200', upl_usdt: '0' },
        ],
        spot: [{ ccy: 'ETH', qty: '1', eq_usd: '3450' }],
      },
    }),
  );
  assert.equal(spotOnly.grossNotional, 8650);
  assert.equal(spotOnly.effectiveLeverage, 0);

  const html = renderToStaticMarkup(
    React.createElement(
      StaticPortfolioDashboardProvider,
      { data: fixture },
      React.createElement(V2EquityCard),
    ),
  );
  assert.equal(extractTestIdText(html, 'v2-equity-upl'), '-$1,690.97');
  assert.equal(extractTestIdText(html, 'v2-equity-leverage'), '0.46x');
});

test('L3 渲染行為：day_baseline_known=false 時顯示「—」而非「已消耗 0%」，基準已知虧損時精確顯示消耗比例', async () => {
  const { StaticPortfolioDashboardProvider } = await server.ssrLoadModule('/src/state/dashboardData.tsx');
  const { V2EquityCard } = await server.ssrLoadModule('/src/v2/components/cards/V2EquityCard.tsx');

  // 情境 A：day_baseline_known=false（即使後端帶了 day_baseline_usdt=65024.07 與 disaster_daily_loss_pct=20）
  const unknownHtml = renderToStaticMarkup(
    React.createElement(
      StaticPortfolioDashboardProvider,
      {
        data: buildPortfolioFixture({
          day_baseline_known: false,
          day_baseline_usdt: '65024.07',
          disaster_daily_loss_pct: '20',
        }),
      },
      React.createElement(V2EquityCard),
    ),
  );
  const unknownUsage = extractTestIdText(unknownHtml, 'v2-equity-loss-usage');
  assert.ok(unknownUsage.includes('—'), `基準未知時應呈現「—」，實際為：${unknownUsage}`);
  assert.ok(!unknownHtml.includes('已消耗 0%'), '基準未知時絕不可顯示「已消耗 0%」');
  assert.ok(!unknownHtml.includes('日損耗 0%'), '基準未知時絕不可顯示「日損耗 0%」');
  assert.ok(stripTags(unknownHtml).includes('(—)'), '基準未知時今日損益百分比應呈現 (—)');
  assert.ok(stripTags(unknownHtml).includes('基準 未取得'), '基準未知時不應把目前權益當成今日基準');

  // 情境 B：day_baseline_known=true 且當日虧損 -2%（66000 -> 64680）、災難日損 20% -> 已消耗 10%
  const base = buildPortfolioFixture();
  const lossHtml = renderToStaticMarkup(
    React.createElement(
      StaticPortfolioDashboardProvider,
      {
        data: buildPortfolioFixture({
          day_baseline_known: true,
          day_baseline_usdt: '66000.00',
          disaster_daily_loss_pct: '20',
          account: { ...base.account, equity_usdt: '64680.00' },
        }),
      },
      React.createElement(V2EquityCard),
    ),
  );
  assert.equal(extractTestIdText(lossHtml, 'v2-equity-loss-usage'), '已消耗 10%');

  // 情境 C：day_baseline_known=true 且當日正收益 -> 正收益 · 安全
  const gainHtml = renderToStaticMarkup(
    React.createElement(
      StaticPortfolioDashboardProvider,
      {
        data: buildPortfolioFixture({
          day_baseline_known: true,
          day_baseline_usdt: '64000.00',
          disaster_daily_loss_pct: '20',
          account: { ...base.account, equity_usdt: '65024.07' },
        }),
      },
      React.createElement(V2EquityCard),
    ),
  );
  assert.match(extractTestIdText(gainHtml, 'v2-equity-loss-usage'), /正收益 · 安全/);
});

test('L6 路由與渲染行為：/copy 命中 V2 延後占位頁（與 /news、/flows 一致）且不再掉回總覽', async () => {
  const v2AppMod = await server.ssrLoadModule('/src/v2/V2App.tsx');
  const prefetchMod = await server.ssrLoadModule('/src/lib/route-prefetch.ts');
  const { AppShellBypassProvider } = await server.ssrLoadModule('/src/lib/app-shell-bypass.tsx');
  const copyMod = await server.ssrLoadModule('/src/pages/copy.tsx');

  // 1) V2App 路由解析：/copy、/news、/flows 皆解析為 legacy 占位元件，不落回 dashboard
  const copyTarget = v2AppMod.resolveV2RouteTarget('/copy');
  const newsTarget = v2AppMod.resolveV2RouteTarget('/news');
  const flowsTarget = v2AppMod.resolveV2RouteTarget('/flows');
  const unknownTarget = v2AppMod.resolveV2RouteTarget('/non-existent-route');
  assert.equal(copyTarget.kind, 'legacy', '/copy 必須命中延後占位頁而非掉回總覽');
  assert.equal(newsTarget.kind, 'legacy');
  assert.equal(flowsTarget.kind, 'legacy');
  assert.notEqual(copyTarget.component, newsTarget.component);
  assert.equal(unknownTarget.kind, 'dashboard');
  assert.equal(prefetchMod.resolveRouteLoaderKey('/copy', 'v2'), 'copy');

  // 2) 真實渲染 CopyPage：確認顯示鏈上鏡像占位與「目前僅存於瀏覽器本機」說明，且輸入框具防放大字級
  const html = renderToStaticMarkup(
    React.createElement(
      AppShellBypassProvider,
      null,
      React.createElement(copyMod.Route.component),
    ),
  );
  const text = stripTags(html);
  assert.ok(text.includes('鏈上鏡像'), '應渲染鏈上鏡像頁面標題');
  assert.ok(text.includes('二期接通執行引擎'), '應明確標示為二期延後占位頁');
  assert.ok(text.includes('目前僅存於瀏覽器本機 · 不發送委託'), '草稿清單應誠實標示僅存於瀏覽器');
  const inputs = html.match(/<input\b[^>]*>/g) ?? [];
  assert.ok(inputs.length >= 4, '應包含鏡像規則表單輸入框');
  for (const tag of inputs) {
    assert.ok(tag.includes('text-base'), `行動端輸入框需具備 text-base (>=16px) 防放大：${tag}`);
  }
});

test('L8 行為與渲染：Bot 外觀設定僅寫 localStorage（0 後端請求），卡片統一叫 Bot 且計數對齊真實後端實例', async () => {
  let fetchCalls = 0;
  fetchHandler = async () => {
    fetchCalls += 1;
    return new Response('{}', { status: 200 });
  };

  const { RouterProvider } = await server.ssrLoadModule('/src/lib/router.tsx');
  const { StaticPortfolioDashboardProvider } = await server.ssrLoadModule('/src/state/dashboardData.tsx');
  const rosterMod = await server.ssrLoadModule('/src/v2/store/v2BotRosterStore.ts');
  const { BotEditorModalContent } = await server.ssrLoadModule('/src/v2/components/BotEditorModal.tsx');
  const { V2StrategiesCard } = await server.ssrLoadModule('/src/v2/components/cards/V2StrategiesCard.tsx');

  globalThis.localStorage.clear();
  rosterMod.useV2BotRosterStore.getState().resetDefaults();
  const initialCount = rosterMod.useV2BotRosterStore.getState().bots.length;

  // 1) 實跑 store CRUD 與 upsertBotAppearance：全程純本機 localStorage，0 後端請求
  const updatedAtlas = rosterMod.useV2BotRosterStore.getState().upsertBotAppearance('core_tsmom_1d', {
    name: 'Atlas · 趨勢主將',
    role: 'BTC 日線核心',
    icon: 'compass',
    color: '#C8A96E',
  });
  assert.equal(fetchCalls, 0, '調整 Bot 外觀絕不應呼叫後端 API');
  assert.equal(updatedAtlas.name, 'Atlas · 趨勢主將');
  assert.equal(rosterMod.useV2BotRosterStore.getState().bots.length, initialCount);

  rosterMod.useV2BotRosterStore.getState().resetBotAppearance('core_tsmom_1d');
  const restoredAtlas = rosterMod.useV2BotRosterStore.getState().getBotByStrategy('core_tsmom_1d');
  assert.equal(restoredAtlas?.name, 'Atlas · 趨勢官');

  const created = rosterMod.useV2BotRosterStore.getState().createBot({
    name: '新策略外觀 A',
    role: '',
    icon: 'cpu',
    color: '#C8A96E',
    strategyId: 'core_tsmom_1d',
  });
  assert.equal(fetchCalls, 0, '建立外觀紀錄絕不應呼叫後端 API');
  assert.equal(created.role, '策略執行 Bot');
  assert.equal(rosterMod.useV2BotRosterStore.getState().bots.length, initialCount + 1);
  const persisted = JSON.parse(globalThis.localStorage.getItem('catos_v2_trader_bots_v1'));
  assert.equal(persisted[0].id, created.id);
  const oldAtlas = rosterMod.useV2BotRosterStore.getState().bots.find((b) => b.id === 'bot-atlas');
  assert.equal(oldAtlas?.strategyId, null);

  rosterMod.useV2BotRosterStore.getState().deleteBot(created.id);
  assert.equal(rosterMod.useV2BotRosterStore.getState().bots.length, initialCount);
  rosterMod.useV2BotRosterStore.getState().restoreBot(created);
  assert.equal(rosterMod.useV2BotRosterStore.getState().bots.length, initialCount + 1);
  rosterMod.useV2BotRosterStore.getState().resetDefaults();

  // 2) 真實渲染 Bot 外觀編輯彈窗：統一叫「編輯 Bot 外觀」，並明確告知僅存本機瀏覽器、不影響下單
  const editModalHtml = renderToStaticMarkup(
    React.createElement(BotEditorModalContent, {
      editingBot: rosterMod.DEFAULT_TRADER_BOTS[0],
      availableStrategies: [{ id: 'core_tsmom_1d', label: 'BTC 日線動能', state: 'running' }],
      onClose: () => {},
    }),
  );
  const editText = stripTags(editModalHtml);
  assert.ok(editText.includes('編輯 Bot 外觀'), '彈窗標題必須統一叫「編輯 Bot 外觀」');
  assert.ok(editText.includes('儲存 Bot 外觀'), '送出按鈕須標示「儲存 Bot 外觀」');
  assert.ok(editText.includes('儲存於本機瀏覽器，不影響後端策略與下單'), '必須說明外觀僅存於本機瀏覽器');
  assert.ok(!editText.includes('檢視分組'), '不可再出現分裂的「檢視分組」文案');

  // 3) 真實渲染 V2StrategiesCard：不再出現「本機檢視分組」免責條，只列出真實後端策略 Bot（計數一致）
  const fixture = buildPortfolioFixture();
  const cardHtml = renderToStaticMarkup(
    React.createElement(
      RouterProvider,
      null,
      React.createElement(
        StaticPortfolioDashboardProvider,
        { data: fixture },
        React.createElement(V2StrategiesCard),
      ),
    ),
  );
  const cardText = stripTags(cardHtml);
  assert.ok(!cardHtml.includes('v2-roster-local-notice'), '不可再渲染頂端灰色本機檢視分組免責條');
  assert.ok(!cardText.includes('本機檢視分組'), '卡片內不可再出現「本機檢視分組」字樣');
  assert.ok(cardHtml.includes('data-testid="v2-bot-deploy-link"'), '清單尾端應提供前往策略中心之「部署新 Bot」入口');
  assert.ok(cardText.includes('部署新 Bot'), '尾端按鈕文案應為「部署新 Bot」');
  for (const inst of fixture.instances) {
    assert.ok(
      cardHtml.includes(`data-testid="v2-bot-row-${inst.strategy_id}"`),
      `每個真實後端策略必須以第一級 Bot 列呈現：${inst.strategy_id}`,
    );
  }
  // 確保沒有未部署在後端的空殼預設 Bot 混入清單
  assert.ok(!cardHtml.includes('data-testid="v2-bot-row-carry_3_spot_swap"'), '後端未部署的策略不可作為空殼列出現');
});

test('L10 / L5 行為驗證：strategy-instances-adapter 在 304 飛行中途快取被 reset 時自動無條件重試一次，且不拋 HTTP 304', async () => {
  const adapterMod = await server.ssrLoadModule('/src/adapters/strategy-instances-adapter.ts');
  adapterMod.resetInstancesEtag();

  const payloadV1 = buildPortfolioFixture({ orders_total_count: 10 });
  const payloadV2 = buildPortfolioFixture({ orders_total_count: 11 });

  // 1) 首次 200 寫入 ETag 與本地快取
  fetchHandler = async () =>
    new Response(JSON.stringify(payloadV1), {
      status: 200,
      headers: { 'Content-Type': 'application/json', ETag: 'W/"etag-v1"' },
    });
  const first = await adapterMod.instancesApi.list();
  assert.equal(first.orders_total_count, 10);

  // 2) 第二次請求帶出 If-None-Match，但回應 304 前本地快取被 resetInstancesEtag() 清空 -> 應自動無條件重試一次拿 200
  const seenHeaders = [];
  fetchHandler = async (_input, init) => {
    const inm = init?.headers?.['If-None-Match'] ?? init?.headers?.['if-none-match'] ?? null;
    seenHeaders.push(inm);
    if (seenHeaders.length === 1) {
      // 模擬請求進行中觸發 reset（例如寫入失效或切換模式）
      adapterMod.resetInstancesEtag();
      return new Response(null, { status: 304, headers: { ETag: 'W/"etag-v1"' } });
    }
    return new Response(JSON.stringify(payloadV2), {
      status: 200,
      headers: { 'Content-Type': 'application/json', ETag: 'W/"etag-v2"' },
    });
  };

  const retried = await adapterMod.instancesApi.list();
  assert.deepEqual(seenHeaders, ['W/"etag-v1"', null], '第 1 次帶舊 ETag 撞 304 無快取，第 2 次應不帶 If-None-Match 重試');
  assert.equal(retried.orders_total_count, 11, '無條件重試應成功取回最新 200 payload');

  // 3) 重試上限驗證：若第二次無條件請求仍回 503，應直接拋出錯誤（最多重試 1 次，共 2 次請求）
  let retryFailCalls = 0;
  fetchHandler = async () => {
    retryFailCalls += 1;
    if (retryFailCalls === 1) {
      adapterMod.resetInstancesEtag();
      return new Response(null, { status: 304 });
    }
    return new Response(JSON.stringify({ detail: 'backend_unavailable' }), {
      status: 503,
      headers: { 'Content-Type': 'application/json' },
    });
  };
  await assert.rejects(adapterMod.instancesApi.list(), /backend_unavailable/);
  assert.equal(retryFailCalls, 2, '304 無快取重試最多 1 次（總呼叫次數應為 2）');
});

test('L10 行為驗證：instancesStore 併發去重、4 秒節流、invalidate 失效與全安全欄位指紋翻轉偵測', async () => {
  const storeMod = await server.ssrLoadModule('/src/state/instancesStore.ts');

  globalThis.sessionStorage.clear();
  storeMod.invalidateInstancesCache();

  const base = buildPortfolioFixture();
  let apiCalls = 0;
  fetchHandler = async () => {
    apiCalls += 1;
    await new Promise((r) => setTimeout(r, 15));
    return new Response(JSON.stringify(base), {
      status: 200,
      headers: { 'Content-Type': 'application/json', ETag: `W/"call-${apiCalls}"` },
    });
  };

  // 1) 併發 refreshLiveInstances(false) 應共乘單一 liveInflight 請求
  await Promise.all([
    storeMod.refreshLiveInstances(false),
    storeMod.refreshLiveInstances(false),
    storeMod.refreshLiveInstances(false),
  ]);
  assert.equal(apiCalls, 1, '併發呼叫 refreshLiveInstances(false) 應合併為單次請求');

  // 2) MIN_REVALIDATE_MS (4s) 內非強制呼叫應節流，不重打 API
  await storeMod.refreshLiveInstances(false);
  assert.equal(apiCalls, 1, '4 秒節流窗口內非強制刷新不應重複請求');

  // 3) invalidateInstancesCache() 清除 sessionStorage 與節流時間後，應重抓並更新安全欄位
  storeMod.invalidateInstancesCache();
  assert.equal(globalThis.sessionStorage.getItem('catos:swr:v1:portfolio:instances'), null);

  // 4) 驗證稽核 L4 曾漏掉之所有安全與門檻欄位（live_locked、spot_permission_missing、上限值、kill_switch）單獨翻轉皆觸發更新
  const securityMutations = [
    { name: 'live_locked', patch: { live_locked: false } },
    { name: 'spot_permission_missing', patch: { spot_permission_missing: true } },
    { name: 'single_coin_dir_cap_pct', patch: { single_coin_dir_cap_pct: '35' } },
    { name: 'disaster_daily_loss_pct', patch: { disaster_daily_loss_pct: '25' } },
    { name: 'kill_switch_engaged', patch: { kill_switch_engaged: true } },
    { name: 'disaster_latched', patch: { disaster_latched: true } },
  ];

  // 先載入基準快照
  fetchHandler = async () =>
    new Response(JSON.stringify(base), {
      status: 200,
      headers: { 'Content-Type': 'application/json', ETag: 'W/"sec-base"' },
    });
  await storeMod.refreshLiveInstances(true);
  const baseSnapData = storeMod.getLiveSnapshot().data;
  assert.equal(baseSnapData.live_locked, true);

  for (const { name, patch } of securityMutations) {
    const mutated = buildPortfolioFixture(patch);
    assert.notEqual(
      storeMod.computeInstancesFingerprint(base),
      storeMod.computeInstancesFingerprint(mutated),
      `安全欄位 ${name} 翻轉必須改變確定性指紋`,
    );
    fetchHandler = async () =>
      new Response(JSON.stringify(mutated), {
        status: 200,
        headers: { 'Content-Type': 'application/json', ETag: `W/"sec-${name}"` },
      });
    await storeMod.refreshLiveInstances(true);
    const updated = storeMod.getLiveSnapshot().data;
    for (const [k, v] of Object.entries(patch)) {
      assert.equal(updated[k], v, `安全欄位 ${name} 翻轉後記憶體快照必須即時更新`);
    }
  }
});

test('L7 拍板補回與安全鎖：V2StrategiesCard 收斂為單列「⋯」操作選單，於 Demo 可操作且於實盤示範模式一律 disabled 唯讀', async () => {
  const { RouterProvider } = await server.ssrLoadModule('/src/lib/router.tsx');
  const { StaticPortfolioDashboardProvider } = await server.ssrLoadModule('/src/state/dashboardData.tsx');
  const { V2StrategiesCard } = await server.ssrLoadModule('/src/v2/components/cards/V2StrategiesCard.tsx');
  const { BotRowActionMenuPanel } = await server.ssrLoadModule('/src/v2/components/cards/BotRowActionMenu.tsx');
  const rosterMod = await server.ssrLoadModule('/src/v2/store/v2BotRosterStore.ts');

  rosterMod.useV2BotRosterStore.getState().resetDefaults();
  const base = buildPortfolioFixture();
  const stoppedWithKeep = {
    strategy_id: 'carry_3_spot_swap',
    label: '三幣收租',
    meta: { name: '三幣收租' },
    state: 'stopped',
    stop_mode: 'keep',
    alloc_pct: '10',
    multiplier: '1',
    started_at: null,
    stopped_at: '2026-12-08T00:00:00Z',
    updated_at: '2026-12-08T00:00:00Z',
    last_qty: { 'BTC-USDT-SWAP': '-0.05' },
    last_marks: { 'BTC-USDT-SWAP': '99500' },
    pnl_usdt: '0',
    pnl_curve: [],
    runs: [],
    last_run: null,
  };
  const withStoppedAndKeep = buildPortfolioFixture({
    instances: [...base.instances, stoppedWithKeep],
  });

  // 1) 卡片每列收斂為單一「⋯」操作選單觸發鍵（涵蓋原廠預設與後端新增策略）
  const cardHtml = renderToStaticMarkup(
    React.createElement(
      RouterProvider,
      null,
      React.createElement(
        StaticPortfolioDashboardProvider,
        { data: withStoppedAndKeep, showcase: false },
        React.createElement(V2StrategiesCard),
      ),
    ),
  );
  for (const sid of ['core_tsmom_1d', 'extra_unassigned_strat', 'carry_3_spot_swap']) {
    assert.ok(cardHtml.includes(`data-testid="instance-actions-${sid}"`), `每台真實 Bot 必須渲染操作容器：${sid}`);
    assert.ok(cardHtml.includes(`data-testid="bot-row-menu-trigger-${sid}"`), `每台真實 Bot 必須渲染「⋯」操作選單鍵：${sid}`);
  }

  // 2) 真實渲染三種狀態（running / paused / stopped+keep）的「⋯」選單面板：Demo 模式全部可操作
  const runningInst = withStoppedAndKeep.instances.find((i) => i.state === 'running');
  const pausedInst = withStoppedAndKeep.instances.find((i) => i.state === 'paused');
  const renderAllMenus = (disabled) =>
    [runningInst, pausedInst, stoppedWithKeep]
      .map((inst) =>
        renderToStaticMarkup(
          React.createElement(BotRowActionMenuPanel, {
            strategyId: inst.strategy_id,
            botName: inst.label,
            instance: inst,
            disabled,
            onOpenDetail: () => {},
            onEditAppearance: () => {},
          }),
        ),
      )
      .join('');

  const demoMenuHtml = renderAllMenus(false);
  for (const label of ['暫停 Bot', '繼續 Bot', '啟用 Bot', '停止 Bot', '平掉留著的部位']) {
    const btnMatch = demoMenuHtml.match(new RegExp(`<button[^>]*aria-label="${label}"[^>]*>`));
    assert.ok(btnMatch, `Demo 模式下選單必須存在「${label}」動作`);
    assert.ok(!/\bdisabled(?:=|\s|>)/.test(btnMatch[0]), `Demo 模式下「${label}」動作不可被鎖死：${btnMatch[0]}`);
  }

  // 3) OKX 實盤硬鎖示範模式（disabled: true）：所有交易控制動作一律鎖定 disabled 防誤打後端
  const showcaseMenuHtml = renderAllMenus(true);
  for (const label of ['暫停 Bot', '繼續 Bot', '啟用 Bot', '停止 Bot', '平掉留著的部位']) {
    const btnMatch = showcaseMenuHtml.match(new RegExp(`<button[^>]*aria-label="${label}"[^>]*>`));
    assert.ok(btnMatch, `示範模式下仍應維持選單結構呈現「${label}」動作`);
    assert.ok(/\bdisabled(?:=|\s|>)/.test(btnMatch[0]), `實盤示範模式下「${label}」動作必須鎖定 disabled：${btnMatch[0]}`);
  }
});

test('L9 定案行為驗證：切至 OKX 實盤分頁時維持呈現程式層硬鎖示範假資料橫幅（不連線真實實盤）', async () => {
  // Zustand v5 於 SSR (renderToStaticMarkup) 讀 getInitialState()，以持久化 localStorage + 重新載入模組模擬實盤分頁啟動
  globalThis.localStorage.setItem('catos_v2_env_mode_v1', 'live');
  server.moduleGraph.invalidateAll();
  try {
    const { RouterProvider } = await server.ssrLoadModule('/src/lib/router.tsx');
    const wsMod = await server.ssrLoadModule('/src/v2/store/v2WorkspaceStore.ts');
    const { V2EnvDataScope } = await server.ssrLoadModule('/src/v2/components/V2EnvDataScope.tsx');

    assert.equal(wsMod.useV2WorkspaceStore.getState().envMode, 'live');
    const html = renderToStaticMarkup(
      React.createElement(
        RouterProvider,
        null,
        React.createElement(
          V2EnvDataScope,
          null,
          React.createElement('div', null, 'live-preview-child'),
        ),
      ),
    );
    assert.ok(html.includes('data-testid="v2-live-showcase-banner"'), '實盤分頁必須渲染硬鎖示範橫幅節點');
    const text = stripTags(html);
    assert.ok(text.includes('OKX 實盤 · 程式層硬鎖'), `應顯示硬鎖標頭，實際：${text}`);
    assert.ok(text.includes('目前顯示示範假資料供預覽'), `應明確標示為示範假資料，實際：${text}`);
    assert.ok(text.includes('不會對外送出任何實盤委託'), `應明確承諾不送實盤委託，實際：${text}`);
  } finally {
    globalThis.localStorage.setItem('catos_v2_env_mode_v1', 'demo');
    server.moduleGraph.invalidateAll();
  }
});

