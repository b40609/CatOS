import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

const frontend = fileURLToPath(new URL('..', import.meta.url));
let server;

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

function buildPortfolioFixture(overrides = {}) {
  const base = {
    account: {
      ts: '2026-12-09T03:43:30Z',
      equity_usdt: '65046.15',
      avail_usdt: '43722.18',
      imr_usdt: '0.00',
      mmr_usdt: '0.00',
      upl_usdt: '0.00',
      mgn_ratio: '0',
      margin_usage_pct: '0.00',
      positions: [
        {
          inst_id: 'BTC-USDT-SWAP',
          contracts: '-30.59',
          qty: '-0.3059',
          avg_px: '42503.25',
          mark_px: '47172.28',
          notional_usdt: '14418.31',
          upl_usdt: '-1428.25',
          upl_ratio: '-0.32',
          imr_usdt: '4810.00',
          liq_px: '227584',
          lever: '3',
          mgn_mode: 'cross',
        },
      ],
      spot: [
        { ccy: 'OKB', qty: '100', eq_usd: '7999.40' },
        { ccy: 'ETH', qty: '1', eq_usd: '1413.22' },
      ],
      pending_orders: [],
      algo_orders: [],
      marks: {},
    },
    instances: [],
    equity_curve: [
      ['2026-12-07T00:00:00Z', '64712.75'],
      ['2026-12-07T12:00:00Z', '64538.10'],
      ['2026-12-08T00:00:00Z', '65110.40'],
      ['2026-12-08T12:00:00Z', '64880.25'],
      ['2026-12-09T03:43:30Z', '65046.15'],
    ],
    attribution: [],
    recent_orders: [],
    events: [],
    scheduler: { running: true, next_run_at: '2026-12-10T00:05:00Z' },
    day_baseline_known: true,
    day_baseline_usdt: '64961.89',
    taipei_day: '2026-12-09',
    day_dd_pct: '0',
    disaster_daily_loss_pct: '20',
    fees_total_usdt: '56.28',
    funding_total_usdt: '-0.87',
    orders_total_count: 45,
    kill_switch_engaged: false,
    disaster_latched: false,
    live_locked: true,
    alloc_used_pct: '91',
    contract_leverage: '1.5',
    single_coin_dir_cap_pct: '20',
    spot_permission_missing: false,
  };
  return { ...base, ...overrides };
}

before(async () => {
  const ls = createMemoryStorage();
  const ss = createMemoryStorage();
  globalThis.localStorage = ls;
  globalThis.sessionStorage = ss;
  globalThis.window = {
    localStorage: ls,
    sessionStorage: ss,
    innerWidth: 1440,
    innerHeight: 900,
    matchMedia: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }),
    addEventListener() {},
    removeEventListener() {},
  };
  server = await createServer({
    root: frontend,
    server: { middlewareMode: true, hmr: false },
    appType: 'custom',
    logLevel: 'silent',
  });
});

after(async () => {
  if (server) await server.close();
  delete globalThis.window;
  delete globalThis.localStorage;
  delete globalThis.sessionStorage;
});

test('largestRemainderPcts：資金結構整數百分比恆加總 100%，消滅 14+18+67=99% 誤差', async () => {
  const { largestRemainderPcts } = await server.ssrLoadModule('/src/v2/components/cards/V2EquityCard.tsx');

  const res = largestRemainderPcts([
    { id: 'spot', value: 9412.62 },
    { id: 'reserved', value: 11911.35 },
    { id: 'avail', value: 43722.18 },
  ]);
  const sum = res.reduce((a, b) => a + b.pctInt, 0);
  assert.equal(sum, 100);
  assert.deepEqual(
    res.map((r) => [r.id, r.pctInt]),
    [['spot', 15], ['reserved', 18], ['avail', 67]],
  );

  // 三等分亦應精確合計 100%
  const thirds = largestRemainderPcts([{ value: 1 }, { value: 1 }, { value: 1 }]);
  assert.equal(thirds.reduce((a, b) => a + b.pctInt, 0), 100);
});

test('computeNiceYAxis：輸出金融級整數步距刻度，不再產生每格差 233 的生硬四等分', async () => {
  const { computeNiceYAxis } = await server.ssrLoadModule('/src/v2/components/cards/V2EquityCard.tsx');

  const y = computeNiceYAxis(64538, 65289, 5, false);
  assert.equal(y.step, 200);
  assert.ok(y.yMin <= 64538 && y.yMax >= 65289);
  for (const tk of y.ticks) {
    assert.equal(tk % y.step, 0, `刻度 ${tk} 必須是步距 ${y.step} 的整倍數`);
  }
  assert.ok(y.ticks.length >= 4 && y.ticks.length <= 7);

  // 比較模式百分比軸也應採乾淨步距
  const pctY = computeNiceYAxis(-1.2, 2.8, 5, true);
  assert.ok(pctY.yMin <= -1.2 && pctY.yMax >= 2.8);
  assert.ok([0.5, 1, 2, 2.5].includes(pctY.step));
});

test('computeCleanXTicks：台北整點刻度無零碎分秒，短跨度合成資料亦安全輸出', async () => {
  const { computeCleanXTicks } = await server.ssrLoadModule('/src/v2/components/cards/V2EquityCard.tsx');

  const t0 = Date.parse('2026-12-07T00:00:00Z');
  const t1 = Date.parse('2026-12-09T03:43:30Z');
  const multi = computeCleanXTicks(t0, t1, 6, true);
  assert.ok(multi.length >= 2 && multi.length <= 6);
  for (const tk of multi) {
    assert.match(tk.text, /^\d{2}\/\d{2}(?: \d{2}:00)?$/, `應為整日或整點格式，實際：${tk.text}`);
  }

  // 24H 內應為 HH:00 整點
  const dayTicks = computeCleanXTicks(t1 - 24 * 3600_000, t1, 5, false);
  assert.ok(dayTicks.length >= 2 && dayTicks.length <= 5);
  for (const tk of dayTicks) {
    assert.match(tk.text, /^\d{2}:00$/, `24H 應為整點，實際：${tk.text}`);
  }

  // 30 分鐘合成資料不崩潰、回傳 >= 3 個刻度
  const shortTicks = computeCleanXTicks(t0, t0 + 30 * 60_000, 5, false);
  assert.ok(shortTicks.length >= 3);
});

test('V2EquityCard 方案 A 行為：正收益不渲染 0% 空進度槽、虧損時展開進度槽、標示 ALL 區間且無重複副標題', async () => {
  const { StaticPortfolioDashboardProvider } = await server.ssrLoadModule('/src/state/dashboardData.tsx');
  const { V2EquityCard } = await server.ssrLoadModule('/src/v2/components/cards/V2EquityCard.tsx');

  // 正收益實況：不渲染 v2-equity-risk-bar 空槽、資金條合計 100%、HUD 標示 ALL 區間
  const gainHtml = renderToStaticMarkup(
    React.createElement(
      StaticPortfolioDashboardProvider,
      { data: buildPortfolioFixture() },
      React.createElement(V2EquityCard),
    ),
  );
  assert.ok(!gainHtml.includes('data-testid="v2-equity-risk-bar"'), '組合正收益時不應畫 0% 空進度條');
  assert.ok(gainHtml.includes('ALL 區間'), '右圖主膠囊應標明週期口徑 ALL 區間');
  assert.ok(!gainHtml.includes('模擬盤總權益（USDT）'), '不應保留重複的次層標題');
  assert.ok(gainHtml.includes('15%') && gainHtml.includes('18%') && gainHtml.includes('67%'), '資金條應合計 100%');
  assert.ok(gainHtml.includes('期初 $64,713'), '多日 ALL 視圖基準線應對照期初而非跨日畫今日日切');

  // 虧損實況：自動展開 v2-equity-risk-bar 消耗進度條
  const base = buildPortfolioFixture();
  const lossHtml = renderToStaticMarkup(
    React.createElement(
      StaticPortfolioDashboardProvider,
      {
        data: buildPortfolioFixture({
          account: { ...base.account, equity_usdt: '60934.25' },
        }),
      },
      React.createElement(V2EquityCard),
    ),
  );
  assert.ok(lossHtml.includes('data-testid="v2-equity-risk-bar"'), '當日虧損時應展開日損消耗進度條');

  // 微虧實況（-0.04%，消耗 0.2% < 1%）：應顯示「已消耗 <1%」而非矛盾的「已消耗 0%」，且進度條不採翠綠 --v2-up
  const microLossHtml = renderToStaticMarkup(
    React.createElement(
      StaticPortfolioDashboardProvider,
      {
        data: buildPortfolioFixture({
          account: { ...base.account, equity_usdt: '64936.68' },
        }),
      },
      React.createElement(V2EquityCard),
    ),
  );
  assert.ok(microLossHtml.includes('data-testid="v2-equity-risk-bar"'), '微虧態仍應展開進度條');
  assert.ok(microLossHtml.includes('&lt;1%'), '微虧消耗 < 1% 時應誠實顯示 <1%，不應顯示 0% 卻畫進度條');
  const barSeg = microLossHtml.slice(microLossHtml.indexOf('v2-equity-risk-bar'), microLossHtml.indexOf('v2-equity-risk-bar') + 420);
  assert.ok(!barSeg.includes('var(--v2-up)'), '虧損態進度條不可使用代表正收益的翠綠 --v2-up');
});

test('computeEquityLayoutLevel 與 computeLeftDetailTier：9 階連續平滑分級杜絕斷崖空白與臨界裁切', async () => {
  const { computeEquityLayoutLevel, computeLeftDetailTier } = await server.ssrLoadModule('/src/v2/components/cards/V2EquityCard.tsx');

  // 連續高度必須平滑逐級上升（0..8），無跳級大斷崖
  const samples = [120, 165, 220, 280, 340, 400, 470, 560, 700];
  const levels = samples.map((h) => computeEquityLayoutLevel(h, 100, true));
  assert.deepEqual(levels, [0, 1, 2, 3, 4, 5, 6, 7, 8]);

  // 模擬使用者截圖臨界高度（左欄淨高 ~389px，遇虧損條，相容 100 百分比與 1 倍率）只開到 detailTier 1（level 5）
  assert.equal(computeLeftDetailTier(389, 100, true), 1);
  assert.equal(computeLeftDetailTier(389, 1, true), 1);
  // 高度放寬至 460px 淨高（含虧損條 444px >= 438）才展開 detailTier 2（區間高低點）
  assert.equal(computeLeftDetailTier(460, 100, true), 2);
  // 字體放大至 125% 時同高度自動降檔保底零裁切
  assert.equal(computeLeftDetailTier(460, 125, true), 0);
  assert.equal(computeLeftDetailTier(460, 1.25, true), 0);
  // 單卡全高滿版（750px 淨高）完整展開 detailTier 4
  assert.equal(computeLeftDetailTier(750, 100, true), 4);
});
