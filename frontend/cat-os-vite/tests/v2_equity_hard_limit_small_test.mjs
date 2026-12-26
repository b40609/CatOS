/**
 * 小改版回歸測試：V2EquityCard 正確讀取並顯示組合帳戶雙日損線（停新增軟線 + 全平硬線），
 * 單獨修改 hard_daily_loss_pct 時文字、SVG 參考線與剩餘停機緩衝即時更新；
 * 同時維持既有僅給 disaster_daily_loss_pct 舊 fixture 的向下相容。
 */
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

const frontend = fileURLToPath(new URL('..', import.meta.url));
let server;

function buildPortfolioFixture(overrides = {}) {
  const accountBase = {
    ts: '2026-12-26T01:00:00Z',
    equity_usdt: '9500.00',
    avail_usdt: '6000.00',
    imr_usdt: '1200.00',
    mmr_usdt: '200.00',
    upl_usdt: '-500.00',
    mgn_ratio: '25.0',
    margin_usage_pct: '12.63',
    positions: [
      {
        inst_id: 'BTC-USDT-SWAP',
        contracts: '5',
        qty: '0.05',
        avg_px: '100000',
        mark_px: '90000',
        notional_usdt: '4500',
        upl_usdt: '-500.00',
        upl_ratio: '-0.1',
        imr_usdt: '1200',
        liq_px: '50000',
        lever: '3',
        mgn_mode: 'cross',
      },
    ],
    spot: [],
    pending_orders: [],
    algo_orders: [],
    marks: { 'BTC-USDT-SWAP': '90000' },
  };
  return {
    instances: [
      {
        strategy_id: 'core_tsmom_1d',
        label: 'BTC 日線動能',
        meta: { name: 'BTC 日線動能' },
        state: 'running',
        stop_mode: 'flatten',
        alloc_pct: '34',
        multiplier: '1',
        started_at: '2026-12-25T00:05:00Z',
        stopped_at: null,
        updated_at: '2026-12-26T00:05:00Z',
        last_qty: { 'BTC-USDT-SWAP': '0.05' },
        last_marks: { 'BTC-USDT-SWAP': '90000' },
        pnl_usdt: '-500.00',
        pnl_curve: [['2026-12-25T00:05:00Z', '0'], ['2026-12-26T00:05:00Z', '-500']],
        runs: [],
        last_run: { ts: '2026-12-26T00:05:00Z', trigger: 'daily', ok: true },
      },
    ],
    scheduler: { enabled: true, thread_alive: true, daily_run_time_taipei: '08:05', next_run_at: '2026-12-27T00:05:00Z' },
    account: accountBase,
    equity_curve: [
      ['2026-12-25T00:05:00Z', '10000.00'],
      ['2026-12-26T01:00:00Z', '9500.00'],
    ],
    attribution: [
      {
        inst_id: 'BTC-USDT-SWAP',
        qty: '0.05',
        position: accountBase.positions[0],
        shares: [{ strategy_id: 'core_tsmom_1d', qty: '0.05' }],
        other_qty: '0',
      },
    ],
    recent_orders: [],
    events: [],
    funding_total_usdt: '0',
    fees_total_usdt: '1.2',
    orders_total_count: 1,
    spot_permission_missing: false,
    alloc_used_pct: '34',
    kill_switch_engaged: false,
    disaster_latched: false,
    hard_latched: false,
    day_baseline_usdt: '10000.00',
    day_baseline_known: true,
    taipei_day: '2026-12-26',
    day_dd_pct: '5.00',
    disaster_daily_loss_pct: '10',
    hard_daily_loss_pct: '15',
    contract_leverage: '3',
    single_coin_dir_cap_pct: '20',
    live_locked: true,
    ...overrides,
  };
}

function stripTags(html) {
  return html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();
}

function createMemoryStorage() {
  const map = new Map();
  return {
    get length() { return map.size; },
    key(i) { return [...map.keys()][i] ?? null; },
    getItem(k) { return map.has(k) ? map.get(k) : null; },
    setItem(k, v) { map.set(k, String(v)); },
    removeItem(k) { map.delete(k); },
    clear() { map.clear(); },
  };
}

before(async () => {
  const localStorage = createMemoryStorage();
  const sessionStorage = createMemoryStorage();
  globalThis.localStorage = localStorage;
  globalThis.sessionStorage = sessionStorage;
  globalThis.window = {
    location: { href: 'http://127.0.0.1:8770/#/', search: '', hash: '#/', pathname: '/' },
    localStorage,
    sessionStorage,
    innerWidth: 1440,
    innerHeight: 900,
    matchMedia: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }),
    addEventListener() {},
    removeEventListener() {},
    setInterval: () => 1,
    clearInterval() {},
    requestAnimationFrame: () => 1,
    cancelAnimationFrame() {},
  };
  globalThis.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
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

test('缺陷 3 回歸：單獨修改 hard_daily_loss_pct（10/15 -> 10/30）時 V2EquityCard 門檻、圖表硬線與停機緩衝即時更新', async () => {
  const { StaticPortfolioDashboardProvider } = await server.ssrLoadModule('/src/state/dashboardData.tsx');
  const { V2EquityCard } = await server.ssrLoadModule('/src/v2/components/cards/V2EquityCard.tsx');
  const { portfolioFigures } = await server.ssrLoadModule('/src/lib/portfolio-dashboard.ts');

  const d15 = buildPortfolioFixture({ disaster_daily_loss_pct: '10', hard_daily_loss_pct: '15' });
  const d30 = buildPortfolioFixture({ disaster_daily_loss_pct: '10', hard_daily_loss_pct: '30' });
  assert.equal(portfolioFigures(d15).hardPct, 15, 'portfolioFigures 必須讀出 hardPct=15');
  assert.equal(portfolioFigures(d30).hardPct, 30, 'portfolioFigures 必須讀出 hardPct=30');

  const html15 = renderToStaticMarkup(
    React.createElement(StaticPortfolioDashboardProvider, { data: d15 }, React.createElement(V2EquityCard)),
  );
  const html30 = renderToStaticMarkup(
    React.createElement(StaticPortfolioDashboardProvider, { data: d30 }, React.createElement(V2EquityCard)),
  );

  assert.notEqual(stripTags(html15), stripTags(html30), '單獨更改硬停損值時畫面文字必須更新');
  const limit15 = stripTags(html15.match(/data-testid="v2-equity-risk-limit"[^>]*>([\s\S]*?)<\/span>/)?.[1] ?? '');
  const limit30 = stripTags(html30.match(/data-testid="v2-equity-risk-limit"[^>]*>([\s\S]*?)<\/span>/)?.[1] ?? '');
  assert.ok(limit15.includes('-10%') && limit15.includes('-15%'), `10/15 門檻必須同時顯示雙線，實際：${limit15}`);
  assert.ok(limit30.includes('-10%') && limit30.includes('-30%'), `10/30 門檻必須更新硬線，實際：${limit30}`);

  assert.ok(html15.includes('停新增 -10%') && html15.includes('全平 -15%'), '10/15 SVG 必須畫出停新增與全平兩條線');
  assert.ok(html30.includes('停新增 -10%') && !html30.includes('全平 -15%'), '10/30 SVG 必須移除舊 -15% 全平線');

  const usage15 = stripTags(html15.match(/data-testid="v2-equity-loss-usage"[^>]*>([\s\S]*?)<\/span>/)?.[1] ?? '');
  const usage30 = stripTags(html30.match(/data-testid="v2-equity-loss-usage"[^>]*>([\s\S]*?)<\/span>/)?.[1] ?? '');
  assert.ok(usage15.includes('33%'), `10/15（虧 5%）消耗比例應以硬線 15% 算為 33%，實際：${usage15}`);
  assert.ok(usage30.includes('17%'), `10/30（虧 5%）消耗比例應更新為 17%，實際：${usage30}`);
  const tick15 = html15.match(/data-testid="v2-equity-soft-tick"[^>]*style="[^"]*left:([^;"]+)/)?.[1] ?? '';
  const tick30 = html30.match(/data-testid="v2-equity-soft-tick"[^>]*style="[^"]*left:([^;"]+)/)?.[1] ?? '';
  assert.ok(tick15.startsWith('66.6'), `10/15 軟線刻度應在 66.7%，實際：${tick15}`);
  assert.ok(tick30.startsWith('33.3'), `10/30 軟線刻度應移至 33.3%，實際：${tick30}`);

  // 當曲線進入可視範圍（10000 -> 8200）時，10/30 的 SVG 全平線標籤必須精準繪製「全平 -30%」
  const html30InRange = renderToStaticMarkup(
    React.createElement(
      StaticPortfolioDashboardProvider,
      {
        data: buildPortfolioFixture({
          disaster_daily_loss_pct: '10',
          hard_daily_loss_pct: '30',
          equity_curve: [
            ['2026-12-25T00:05:00Z', '10000.00'],
            ['2026-12-26T01:00:00Z', '8200.00'],
          ],
        }),
      },
      React.createElement(V2EquityCard),
    ),
  );
  assert.ok(html30InRange.includes('停新增 -10%') && html30InRange.includes('全平 -30%'), '可視範圍內 10/30 SVG 必須畫出「停新增 -10%」與「全平 -30%」');
});

test('缺陷 3 回歸：hard_latched 與 systemAlerts 區分硬日損全平鎖定，且正收益雙線不畫空進度條', async () => {
  const { StaticPortfolioDashboardProvider } = await server.ssrLoadModule('/src/state/dashboardData.tsx');
  const { V2EquityCard } = await server.ssrLoadModule('/src/v2/components/cards/V2EquityCard.tsx');
  const { buildSystemAlerts } = await server.ssrLoadModule('/src/v2/hooks/systemAlerts.ts');

  const gainData = buildPortfolioFixture({
    account: { ...buildPortfolioFixture().account, equity_usdt: '10200.00', upl_usdt: '200.00' },
    disaster_daily_loss_pct: '10',
    hard_daily_loss_pct: '15',
  });
  const gainHtml = renderToStaticMarkup(
    React.createElement(StaticPortfolioDashboardProvider, { data: gainData }, React.createElement(V2EquityCard)),
  );
  assert.ok(!gainHtml.includes('data-testid="v2-equity-risk-bar"'), '正收益且未鎖定時不應畫 0% 空進度條');

  const hardLockedData = buildPortfolioFixture({
    disaster_latched: true,
    hard_latched: true,
    disaster_daily_loss_pct: '10',
    hard_daily_loss_pct: '15',
  });
  const hardHtml = renderToStaticMarkup(
    React.createElement(StaticPortfolioDashboardProvider, { data: hardLockedData }, React.createElement(V2EquityCard)),
  );
  assert.ok(stripTags(hardHtml).includes('硬日損'), 'hard_latched 時必須呈現硬日損鎖定狀態');

  const alerts = buildSystemAlerts(null, { status: 'connected' }, {
    instances: hardLockedData, demoBot: null, opsStatus: null, restartRequired: false,
    intelCards: null, intelStatus: null, lastUpdated: null,
  });
  assert.ok(alerts.some((a) => a.id === 'portfolio-hard-latch' && a.detail.includes('-15%')), 'hard_latched 須發出含硬線門檻的告警');
});
