/**
 * 2026-12-09 跨家稽核缺陷（H1、H2、M1、M2、M3、M4）行為級回歸測試：
 * 全數透過真實模組執行、React 元件渲染（renderToStaticMarkup）、React Element 樹檢驗與
 * sessionStorage / fetch 狀態機轉換驗證，不依賴原始碼字串 regex 充數。
 */
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { Toaster } from 'sonner';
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

function buildPortfolioFixture(overrides = {}) {
  const accountBase = {
    ts: '2026-12-09T00:35:00Z',
    equity_usdt: '65024.07',
    avail_usdt: '42000.00',
    imr_usdt: '12800.00',
    mmr_usdt: '1500.00',
    upl_usdt: '-210.50',
    mgn_ratio: '18.5',
    margin_usage_pct: '19.68',
    positions: [
      {
        inst_id: 'BTC-USDT-SWAP',
        contracts: '30',
        qty: '-0.30',
        avg_px: '98000',
        mark_px: '98700',
        notional_usdt: '29610',
        upl_usdt: '-210.50',
        upl_ratio: '-0.021',
        imr_usdt: '9870',
        liq_px: '185000',
        lever: '3',
        mgn_mode: 'cross',
      },
    ],
    spot: [],
    pending_orders: [],
    algo_orders: [],
    marks: { 'BTC-USDT-SWAP': '98700' },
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
        last_qty: { 'BTC-USDT-SWAP': '-0.30' },
        last_marks: { 'BTC-USDT-SWAP': '98700' },
        pnl_usdt: '-688.94',
        pnl_curve: [
          ['2026-12-08T00:05:00Z', '-500.00'],
          ['2026-12-09T00:05:00Z', '-688.94'],
        ],
        runs: [],
        last_run: { ts: '2026-12-09T00:05:00Z', trigger: 'daily', ok: true },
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
      ['2026-12-09T00:35:00Z', '65024.07'],
    ],
    attribution: [
      {
        inst_id: 'BTC-USDT-SWAP',
        qty: '-0.30',
        position: accountBase.positions[0],
        shares: [{ strategy_id: 'core_tsmom_1d', qty: '-0.30' }],
        other_qty: '0',
      },
    ],
    recent_orders: [],
    events: [],
    funding_total_usdt: '12.40',
    fees_total_usdt: '45.80',
    orders_total_count: 39,
    spot_permission_missing: false,
    alloc_used_pct: '91',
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

function stripTags(html) {
  return html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();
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

test('H1 行為驗證：StrategyCenter 僅呈現三分頁（無一鍵套用組合參數分頁），且舊 "portfolio" 導向安全落回策略庫不空白', async () => {
  const { RouterProvider } = await server.ssrLoadModule('/src/lib/router.tsx');
  const { AppShellBypassProvider } = await server.ssrLoadModule('/src/lib/app-shell-bypass.tsx');
  const stratMod = await server.ssrLoadModule('/src/pages/strategies.tsx');
  const wsMod = await server.ssrLoadModule('/src/v2/store/v2WorkspaceStore.ts');

  assert.deepEqual(
    stratMod.STRATEGY_TABS.map((t) => t.id),
    ['catalog', 'demo', 'local'],
    'STRATEGY_TABS 必須移除無確認字的 portfolio 分頁',
  );
  assert.equal(stratMod.normalizeStrategyHubTab('portfolio'), 'catalog');
  assert.equal(stratMod.normalizeStrategyHubTab('demo'), 'demo');
  assert.equal(stratMod.normalizeStrategyHubTab('local'), 'local');

  // 即使傳入遺留的 initialTab="portfolio" 或 store 設定 "portfolio"，實際渲染也不會空白且不會出現組合參數分頁
  wsMod.useV2WorkspaceStore.getState().setPendingStrategyTab('portfolio');
  assert.equal(wsMod.useV2WorkspaceStore.getState().pendingStrategyTab, 'catalog');

  const html = renderToStaticMarkup(
    React.createElement(
      RouterProvider,
      null,
      React.createElement(
        AppShellBypassProvider,
        null,
        React.createElement(stratMod.StrategyCenter, { initialTab: 'portfolio' }),
      ),
    ),
  );
  const text = stripTags(html);
  assert.ok(text.includes('策略中心'), '傳入舊 portfolio 分頁時必須安全落回策略庫內容，不得空白');
  assert.ok(text.includes('策略庫') && text.includes('OKX 模擬盤') && text.includes('本機模擬盤'));
  assert.ok(!text.includes('組合參數與核准'), '不得渲染無確認字的組合參數與核准分頁');
  assert.ok(!text.includes('四大策略組合參數與資料夾核准'), '不得渲染 1.0x~4.0x 組合檔位面板');
});

test('H2 行為驗證：DemoBotContent 非預覽模式實際渲染僅呈現單幣 Bot，不含「不會自動調倉」或全域「目前 1.0x」誤導面板', async () => {
  const requestedUrls = [];
  fetchHandler = async (input) => {
    requestedUrls.push(String(input));
    return new Response(JSON.stringify({ runs: [], current: null, observed_at_ms: Date.now(), watch: null }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    });
  };

  const { RouterProvider } = await server.ssrLoadModule('/src/lib/router.tsx');
  const demoMod = await server.ssrLoadModule('/src/pages/demo-bot.tsx');

  const html = renderToStaticMarkup(
    React.createElement(RouterProvider, null, React.createElement(demoMod.DemoBotContent)),
  );
  const text = stripTags(html);

  assert.ok(text.includes('OKX 模擬盤 · 單幣 BTC Bot'), '應正常渲染單幣 Bot 標頭');
  assert.ok(!text.includes('四大策略組合預檢與調倉'), '不得掛載 CorePortfolioDemoPanel 區塊');
  assert.ok(!text.includes('不會自動調倉'), '不得出現與每日 08:05 自動排程相反的錯誤文案');
  assert.ok(!text.includes('目前 1.0x'), '不得顯示全域 preset 1.0x 誤導實際 1.5x 運行實例');
  assert.ok(
    !requestedUrls.some((u) => u.includes('/api/portfolio/demo/status')),
    'DemoBotContent 不得私自請求舊組合面板端點',
  );
});

test('M1 行為驗證：V2EquityCard 組合帳戶不畫假單幣 Soft -5% 線；有雙線時正確標示停新增與全平；缺值時呈現「門檻未知」絕不退回 10%', async () => {
  const { StaticPortfolioDashboardProvider } = await server.ssrLoadModule('/src/state/dashboardData.tsx');
  const { V2EquityCard } = await server.ssrLoadModule('/src/v2/components/cards/V2EquityCard.tsx');

  // 1) 僅有軟線 disaster_daily_loss_pct = "20"（缺 hard_daily_loss_pct）時：呈現停新增 -20%，絕不造假硬線或 Soft -5%
  const htmlSoftOnly = renderToStaticMarkup(
    React.createElement(
      StaticPortfolioDashboardProvider,
      {
        data: buildPortfolioFixture({
          disaster_daily_loss_pct: '20',
          hard_daily_loss_pct: undefined,
          equity_curve: [
            ['2026-12-08T00:05:00Z', '66000.00'],
            ['2026-12-08T12:05:00Z', '58000.00'],
            ['2026-12-09T00:35:00Z', '54000.00'],
          ],
        }),
      },
      React.createElement(V2EquityCard),
    ),
  );
  const limitMatch20 = htmlSoftOnly.match(/data-testid="v2-equity-risk-limit"[^>]*>([\s\S]*?)<\/span>/);
  assert.ok(limitMatch20, '應渲染 v2-equity-risk-limit 門檻欄位');
  assert.equal(stripTags(limitMatch20[1]), '停新增 -20%');
  assert.ok(htmlSoftOnly.includes('>停新增 -20%<'), 'SVG 風控線標籤應畫出「停新增 -20%」');
  assert.ok(!htmlSoftOnly.includes('Soft'), '組合帳戶絕不可渲染假單幣 Soft -5% 文字');
  assert.ok(!htmlSoftOnly.includes('v2-equity-soft-tick'), '缺少硬線時進度條不得畫雙線刻度');

  // 2) 同時有軟線 20% 與硬線 30% 時：呈現雙線停新增 -20% · 全平 -30%，SVG 同時畫出兩條線與軟線刻度
  const htmlDual = renderToStaticMarkup(
    React.createElement(
      StaticPortfolioDashboardProvider,
      {
        data: buildPortfolioFixture({
          disaster_daily_loss_pct: '20',
          hard_daily_loss_pct: '30',
          equity_curve: [
            ['2026-12-08T00:05:00Z', '66000.00'],
            ['2026-12-08T12:05:00Z', '58000.00'],
            ['2026-12-09T00:35:00Z', '54000.00'],
          ],
        }),
      },
      React.createElement(V2EquityCard),
    ),
  );
  const limitMatchDual = htmlDual.match(/data-testid="v2-equity-risk-limit"[^>]*>([\s\S]*?)<\/span>/);
  assert.ok(limitMatchDual, '應渲染雙線 v2-equity-risk-limit 門檻欄位');
  assert.match(stripTags(limitMatchDual[1]), /停(?:新增)? -20%.*(?:全平|平) -30%/);
  assert.ok(htmlDual.includes('>停新增 -20%<'), 'SVG 應畫出「停新增 -20%」');
  assert.ok(htmlDual.includes('>全平 -30%<'), 'SVG 應畫出「全平 -30%」');
  assert.ok(htmlDual.includes('v2-equity-soft-tick'), '雙線並存且虧損時進度條應畫出軟線刻度');

  // 3) 兩條門檻皆缺值時：必須呈現「門檻未知」，絕不退回假 10% 門檻
  const htmlMissing = renderToStaticMarkup(
    React.createElement(
      StaticPortfolioDashboardProvider,
      { data: buildPortfolioFixture({ disaster_daily_loss_pct: undefined, hard_daily_loss_pct: undefined }) },
      React.createElement(V2EquityCard),
    ),
  );
  const textMissing = stripTags(htmlMissing);
  assert.ok(textMissing.includes('門檻未知'), `缺值時必須顯示「門檻未知」，實際文字：${textMissing}`);
  assert.ok(!htmlMissing.includes('-10%'), '缺值時絕不可退回假 10% 門檻');
  assert.ok(!htmlMissing.includes('Soft'), '缺值時亦不得出現 Soft 字樣');
});

test('M2 行為驗證：V2EquityCard 掛單數呈現現行掛單 pendingOrderCount，不把歷史累計 orders_total_count=39 誤標為現行掛單', async () => {
  const { StaticPortfolioDashboardProvider } = await server.ssrLoadModule('/src/state/dashboardData.tsx');
  const { V2EquityCard } = await server.ssrLoadModule('/src/v2/components/cards/V2EquityCard.tsx');

  function extractPendingOrdersText(html) {
    const m = html.match(/data-testid="v2-equity-pending-orders"[^>]*>([\s\S]*?)<\/div>/);
    assert.ok(m, '應存在 data-testid="v2-equity-pending-orders" 區塊');
    return stripTags(m[1]);
  }

  // 情境 A：歷史累計 39 筆，但現行 pending_orders 與 algo_orders 皆為空陣列 -> 必須顯示 "0 / 0" 而非 "39 / 0"
  const htmlZeroPending = renderToStaticMarkup(
    React.createElement(
      StaticPortfolioDashboardProvider,
      { data: buildPortfolioFixture({ orders_total_count: 39 }) },
      React.createElement(V2EquityCard),
    ),
  );
  assert.equal(extractPendingOrdersText(htmlZeroPending), '0 / 0');

  // 情境 B：歷史累計 39 筆，現行 2 筆掛單 + 1 筆保護條件單 -> 必須顯示 "2 / 1"
  const baseFixture = buildPortfolioFixture({ orders_total_count: 39 });
  const htmlTwoPending = renderToStaticMarkup(
    React.createElement(
      StaticPortfolioDashboardProvider,
      {
        data: {
          ...baseFixture,
          account: {
            ...baseFixture.account,
            pending_orders: [
              { inst_id: 'BTC-USDT-SWAP', side: 'buy', ord_type: 'post_only', sz: '1', px: '95000', filled: '0', cl_ord_id: 'p1', c_time: '1' },
              { inst_id: 'ETH-USDT-SWAP', side: 'sell', ord_type: 'limit', sz: '2', px: '3800', filled: '0', cl_ord_id: 'p2', c_time: '2' },
            ],
            algo_orders: [
              { inst_id: 'BTC-USDT-SWAP', ord_type: 'conditional', side: 'buy', trigger_px: '108000', sz: '30', close_fraction: '1', algo_cl_ord_id: 'a1' },
            ],
          },
        },
      },
      React.createElement(V2EquityCard),
    ),
  );
  assert.equal(extractPendingOrdersText(htmlTwoPending), '2 / 1');

  // 情境 C：account 尚未取得（null），即使 orders_total_count=39 也不得偽造掛單數
  const htmlNoAccount = renderToStaticMarkup(
    React.createElement(
      StaticPortfolioDashboardProvider,
      { data: buildPortfolioFixture({ account: null, orders_total_count: 39 }) },
      React.createElement(V2EquityCard),
    ),
  );
  assert.equal(extractPendingOrdersText(htmlNoAccount), '—');
});

test('M3 行為驗證：V2App 實際產出之 Toaster React 元件具備 6000ms 停留時長、richColors 與 closeButton，防錯誤通知 2.4 秒靜默消失', async () => {
  const v2AppMod = await server.ssrLoadModule('/src/v2/V2App.tsx');

  // 直接執行 V2App() 檢驗真實產出的 React Element Tree 中 <Toaster> 實例 props（非掃描原始碼）
  const tree = v2AppMod.V2App();
  const children = Array.isArray(tree.props.children) ? tree.props.children : [tree.props.children];
  const toasterEl = children.find((el) => el && el.type === Toaster);
  assert.ok(toasterEl, 'V2App 必須在 RouterProvider 內掛載真實 sonner Toaster 元件');
  assert.ok(
    typeof toasterEl.props.duration === 'number' && toasterEl.props.duration >= 6000,
    `Toaster duration 必須 >= 6000ms（防 2.4s 靜默消失），實際為 ${toasterEl.props.duration}`,
  );
  assert.equal(toasterEl.props.richColors, true, 'Toaster 必須啟用 richColors 區分錯誤語意色');
  assert.equal(toasterEl.props.closeButton, true, 'Toaster 必須啟用 closeButton 供手動關閉');
});

test('M4 行為驗證：sessionStorage 快照保留時間戳，超過 2 個輪詢週期或後端斷線（pf.error 有值且有舊快照）時強制呈現連線中斷與舊快照時間', async () => {
  const { RouterProvider } = await server.ssrLoadModule('/src/lib/router.tsx');
  const storeMod = await server.ssrLoadModule('/src/state/instancesStore.ts');
  const dashMod = await server.ssrLoadModule('/src/state/dashboardData.tsx');
  const pfDashMod = await server.ssrLoadModule('/src/lib/portfolio-dashboard.ts');
  const { V2EquityCard } = await server.ssrLoadModule('/src/v2/components/cards/V2EquityCard.tsx');
  const { V2StrategiesCard } = await server.ssrLoadModule('/src/v2/components/cards/V2StrategiesCard.tsx');

  globalThis.sessionStorage.clear();
  storeMod.invalidateInstancesCache();

  // Step 1：後端在線時成功抓取並寫入 sessionStorage（含時間戳 ts）
  const fixture = buildPortfolioFixture();
  fetchHandler = async () =>
    new Response(JSON.stringify(fixture), {
      status: 200,
      headers: { 'Content-Type': 'application/json', ETag: 'W/"snap-1"' },
    });

  await storeMod.refreshLiveInstances(true);
  const snapOnline = storeMod.getLiveSnapshot();
  assert.equal(snapOnline.error, null);
  assert.equal(snapOnline.hydratedFromCache, false);
  assert.ok(typeof snapOnline.fetchedAt === 'number' && snapOnline.fetchedAt > 0, '在線抓取必須記錄 fetchedAt');

  // 在線且新鮮（< 2 * 15s = 30s）時，畫面不顯示斷線或過期警告
  const freshState = pfDashMod.derivePortfolioFreshness({
    fetchedAt: snapOnline.fetchedAt,
    error: null,
    pollMs: 15_000,
    nowMs: snapOnline.fetchedAt + 5_000,
    hasData: true,
  });
  assert.equal(freshState.isOffline, false);
  assert.equal(freshState.isStale, false);
  assert.equal(freshState.alertMessage, null);

  // Step 2：模擬 3 分鐘後服務重啟中斷 + 使用者按 F5 從 sessionStorage 水合舊快照
  const threeMinAgo = Date.now() - 180_000;
  const storageKey = 'catos:swr:v1:portfolio:instances';
  const savedEnvelope = JSON.parse(globalThis.sessionStorage.getItem(storageKey));
  assert.ok(savedEnvelope && typeof savedEnvelope.ts === 'number', 'sessionStorage 必須持久化 ts 時間戳');
  globalThis.sessionStorage.setItem(
    storageKey,
    JSON.stringify({ ...savedEnvelope, ts: threeMinAgo }),
  );

  const hydratedSnap = storeMod.hydrateLiveInstancesFromStorage();
  assert.equal(hydratedSnap.fetchedAt, threeMinAgo, '水合快照必須完整還原原始 fetchedAt 時間戳');
  assert.equal(hydratedSnap.hydratedFromCache, true);
  assert.ok(hydratedSnap.data !== null);

  // 即使背景請求尚未失敗返回，超過 2 個輪詢週期（180s > 30s）已必須標示舊快照時間
  const staleHtml = renderToStaticMarkup(
    React.createElement(
      RouterProvider,
      null,
      React.createElement(
        dashMod.PortfolioDashboardProvider,
        { pollMs: 15_000 },
        React.createElement(V2EquityCard),
      ),
    ),
  );
  assert.ok(staleHtml.includes('舊快照'), '超過 2 個輪詢週期的水合快照必須標示「舊快照」');
  assert.ok(staleHtml.includes('3 分鐘前'), '應明確標示舊快照距今分鐘數');

  // Step 3：背景校準請求撞上後端斷線（ECONNREFUSED），store 保留舊快照 data 但設上 error
  fetchHandler = async () => {
    throw new Error('ECONNREFUSED 127.0.0.1:8770');
  };
  await storeMod.refreshLiveInstances(true);
  const offlineSnap = storeMod.getLiveSnapshot();
  assert.ok(offlineSnap.data !== null, '斷線時應保留上次已知快照供對照');
  assert.match(offlineSnap.error ?? '', /ECONNREFUSED/, '斷線時必須寫入 error');
  assert.equal(offlineSnap.fetchedAt, threeMinAgo, '斷線失敗不得覆寫 fetchedAt 為當前時間');

  // 實際渲染 V2EquityCard 與 V2StrategiesCard：即使有舊快照，兩張卡都必須呈現錯誤與「非即時資料」警示
  const offlineCardsHtml = renderToStaticMarkup(
    React.createElement(
      RouterProvider,
      null,
      React.createElement(
        dashMod.PortfolioDashboardProvider,
        { pollMs: 15_000 },
        React.createElement('div', null, React.createElement(V2EquityCard), React.createElement(V2StrategiesCard)),
      ),
    ),
  );
  const offlineText = stripTags(offlineCardsHtml);
  assert.ok(offlineCardsHtml.includes('v2-equity-error-alert'), 'V2EquityCard 有舊快照且 pf.error 有值時必須渲染錯誤橫幅');
  assert.ok(offlineCardsHtml.includes('v2-strategies-error-alert'), 'V2StrategiesCard 有舊快照且 pf.error 有值時必須渲染錯誤橫幅');
  assert.ok(offlineText.includes('連線中斷') && offlineText.includes('ECONNREFUSED'), '必須顯示具體斷線錯誤');
  assert.ok(offlineText.includes('非即時資料'), '必須明確告知使用者畫面為舊快照、非即時資料');
  assert.ok(offlineText.includes('模擬盤總權益（USDT · 舊快照）'), '權益標題須標註舊快照防誤判為即時');

  // Step 4：後端恢復連線後刷新，錯誤與過期標示自動解除
  fetchHandler = async () =>
    new Response(JSON.stringify(fixture), {
      status: 200,
      headers: { 'Content-Type': 'application/json', ETag: 'W/"snap-2"' },
    });
  await storeMod.refreshLiveInstances(true);
  const recoveredHtml = renderToStaticMarkup(
    React.createElement(
      RouterProvider,
      null,
      React.createElement(
        dashMod.PortfolioDashboardProvider,
        { pollMs: 15_000 },
        React.createElement(V2EquityCard),
      ),
    ),
  );
  assert.ok(!recoveredHtml.includes('v2-equity-error-alert'), '恢復連線後錯誤橫幅應自動清除');
  assert.ok(!recoveredHtml.includes('舊快照'), '恢復連線後不再標示舊快照');
});

test('M4 R1 安全回歸：F5 水合舊快照後，首個 HTTP 200 單獨翻轉 scheduler.thread_alive=false 必更新記憶體資料並觸發 pf-scheduler 告警，且後續 HTTP 304 沿用同一物件參考', async () => {
  const storeMod = await server.ssrLoadModule('/src/state/instancesStore.ts');
  const pfDashMod = await server.ssrLoadModule('/src/lib/portfolio-dashboard.ts');

  globalThis.sessionStorage.clear();
  storeMod.invalidateInstancesCache();

  const aliveState = buildPortfolioFixture();
  const stoppedSchedState = buildPortfolioFixture({
    scheduler: {
      ...aliveState.scheduler,
      thread_alive: false,
    },
  });

  // 1) F5 由 sessionStorage 水合 60 秒前的舊快照（當時 scheduler.thread_alive = true）
  const storageKey = 'catos:swr:v1:portfolio:instances';
  const oldTs = Date.now() - 60_000;
  globalThis.sessionStorage.setItem(
    storageKey,
    JSON.stringify({ v: 1, ts: oldTs, data: aliveState }),
  );
  const hydrated = storeMod.hydrateLiveInstancesFromStorage();
  assert.equal(hydrated.fetchedAt, oldTs);
  assert.equal(hydrated.hydratedFromCache, true);
  assert.equal(hydrated.data.scheduler.thread_alive, true);
  assert.equal(
    pfDashMod.derivePortfolioFreshness({
      hasData: true,
      error: hydrated.error,
      fetchedAt: hydrated.fetchedAt,
      hydratedFromCache: hydrated.hydratedFromCache,
    }).isStale,
    true,
  );

  // 2) 首個 HTTP 200 僅翻轉 scheduler.thread_alive = false（其餘欄位皆不變）
  let currentEtag = 'W/"sched-dead-v2"';
  fetchHandler = async (_input, init) => {
    const inm = init?.headers?.['If-None-Match'] ?? init?.headers?.['if-none-match'] ?? null;
    if (inm === currentEtag) {
      return new Response(null, { status: 304, headers: { ETag: currentEtag } });
    }
    return new Response(JSON.stringify(stoppedSchedState), {
      status: 200,
      headers: { 'Content-Type': 'application/json', ETag: currentEtag },
    });
  };

  await storeMod.refreshLiveInstances(true);
  const after200 = storeMod.getLiveSnapshot();
  assert.equal(
    after200.data.scheduler.thread_alive,
    false,
    'HTTP 200 回報 scheduler.thread_alive=false 時，記憶體 data 必須立即更新，絕不可保留舊快照',
  );
  assert.equal(after200.hydratedFromCache, false);
  assert.ok(after200.fetchedAt > oldTs, '成功取得新 200 後 fetchedAt 應推進至最新時間');
  assert.equal(
    pfDashMod.derivePortfolioFreshness({
      hasData: true,
      error: after200.error,
      fetchedAt: after200.fetchedAt,
      hydratedFromCache: after200.hydratedFromCache,
    }).isStale,
    false,
  );
  const actionIds = pfDashMod.portfolioActionItems(after200.data).map((a) => a.id);
  assert.ok(
    actionIds.includes('pf-scheduler'),
    `排程執行緒停止後必須立即產出 pf-scheduler 安全告警，實際為：${JSON.stringify(actionIds)}`,
  );

  // 3) 緊接著下一輪輪詢收到 HTTP 304 Not Modified，必須沿用同一份已驗證 data 物件參考（零無謂重繪）
  const validatedRef = after200.data;
  await storeMod.refreshLiveInstances(true);
  assert.equal(
    storeMod.getLiveSnapshot().data,
    validatedRef,
    'HTTP 304 應維持同一份已驗證的 data 物件參考',
  );

  // 4) 確定性指紋對物件 key 插入順序免疫，但對深層任一欄位（如 inst.last_run.ok）敏感
  const reordered = {
    live_locked: aliveState.live_locked,
    ...aliveState,
    scheduler: {
      thread_alive: aliveState.scheduler.thread_alive,
      enabled: aliveState.scheduler.enabled,
      next_run_at: aliveState.scheduler.next_run_at,
      daily_run_time_taipei: aliveState.scheduler.daily_run_time_taipei,
    },
  };
  assert.equal(
    storeMod.computeInstancesFingerprint(aliveState),
    storeMod.computeInstancesFingerprint(reordered),
    '相同內容不同鍵順序之物件應產生相同指紋',
  );
  const runFailedState = buildPortfolioFixture({
    instances: [
      {
        ...aliveState.instances[0],
        last_run: { ...aliveState.instances[0].last_run, ok: false, halt_reason: 'unknown_order' },
      },
    ],
  });
  assert.notEqual(
    storeMod.computeInstancesFingerprint(aliveState),
    storeMod.computeInstancesFingerprint(runFailedState),
    '深層策略執行失敗狀態翻轉必須改變指紋',
  );
});
