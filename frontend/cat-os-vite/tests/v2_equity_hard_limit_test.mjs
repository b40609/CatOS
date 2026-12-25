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

function stripTags(html) {
  return html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();
}

function extractTestIdText(html, testId) {
  const re = new RegExp(`<([a-z]+)[^>]*data-testid="${testId}"[^>]*>([\\s\\S]*?)<\\/\\1>`);
  const m = html.match(re);
  assert.ok(m, `應存在 data-testid="${testId}"`);
  return stripTags(m[2]);
}

function buildPortfolioFixture(overrides = {}) {
  const base = {
    account: {
      ts: '2026-12-10T03:00:00Z',
      equity_usdt: '9500.00',
      avail_usdt: '7000.00',
      imr_usdt: '2500.00',
      mmr_usdt: '250.00',
      upl_usdt: '-500.00',
      mgn_ratio: '38',
      margin_usage_pct: '26.32',
      positions: [
        {
          inst_id: 'BTC-USDT-SWAP',
          contracts: '5',
          qty: '0.05',
          avg_px: '100000',
          mark_px: '90000',
          notional_usdt: '4500.00',
          upl_usdt: '-500.00',
          upl_ratio: '-0.10',
          imr_usdt: '1500.00',
          liq_px: '50000',
          lever: '3',
          mgn_mode: 'cross',
        },
      ],
      spot: [],
      pending_orders: [],
      algo_orders: [],
      marks: { 'BTC-USDT-SWAP': '90000' },
    },
    instances: [
      {
        strategy_id: 'core_tsmom_1d',
        label: 'BTC 日線動能',
        meta: { name: 'BTC 日線動能' },
        state: 'running',
        stop_mode: 'flatten',
        alloc_pct: '30',
        multiplier: '1',
        started_at: '2026-12-01T00:00:00Z',
        stopped_at: null,
        updated_at: '2026-12-10T03:00:00Z',
        last_qty: { 'BTC-USDT-SWAP': '0.05' },
        last_marks: { 'BTC-USDT-SWAP': '90000' },
        pnl_usdt: '-500.00',
        pnl_curve: [],
        runs: [],
        last_run: null,
      },
    ],
    equity_curve: [
      ['2026-12-10T00:05:00Z', '10000.00'],
      ['2026-12-10T01:30:00Z', '9750.00'],
      ['2026-12-10T03:00:00Z', '9500.00'],
    ],
    attribution: [],
    recent_orders: [],
    events: [],
    scheduler: { enabled: true, thread_alive: true, daily_run_time_taipei: '08:05', next_run_at: '2026-12-11T00:05:00Z' },
    day_baseline_known: true,
    day_baseline_usdt: '10000.00',
    taipei_day: '2026-12-10',
    day_dd_pct: '5.0',
    disaster_daily_loss_pct: '10',
    hard_daily_loss_pct: '15',
    fees_total_usdt: '1.20',
    funding_total_usdt: '0.00',
    orders_total_count: 2,
    kill_switch_engaged: false,
    disaster_latched: false,
    hard_latched: false,
    live_locked: true,
    alloc_used_pct: '30',
    contract_leverage: '3',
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
    server: { middlewareMode: true, hmr: false, ws: false },
    appType: 'custom',
    logLevel: 'silent',
    optimizeDeps: { noDiscovery: true, entries: [] },
  });
});

after(async () => {
  if (server) await server.close();
  delete globalThis.window;
  delete globalThis.localStorage;
  delete globalThis.sessionStorage;
});

test('Defect 3：V2EquityCard 同時呈現軟線（停新增）與硬線（全平），單獨修改硬停值時畫面文字、刻度與緩衝必須更新', async () => {
  const { StaticPortfolioDashboardProvider } = await server.ssrLoadModule('/src/state/dashboardData.tsx');
  const { V2EquityCard } = await server.ssrLoadModule('/src/v2/components/cards/V2EquityCard.tsx');

  const html15 = renderToStaticMarkup(
    React.createElement(
      StaticPortfolioDashboardProvider,
      { data: buildPortfolioFixture({ disaster_daily_loss_pct: '10', hard_daily_loss_pct: '15' }) },
      React.createElement(V2EquityCard),
    ),
  );
  const html30 = renderToStaticMarkup(
    React.createElement(
      StaticPortfolioDashboardProvider,
      { data: buildPortfolioFixture({ disaster_daily_loss_pct: '10', hard_daily_loss_pct: '30' }) },
      React.createElement(V2EquityCard),
    ),
  );

  // 1) 門檻欄位同時顯示停新增與全平，單獨改硬停值 15 -> 30 必須更新
  const limit15 = extractTestIdText(html15, 'v2-equity-risk-limit');
  const limit30 = extractTestIdText(html30, 'v2-equity-risk-limit');
  assert.notEqual(limit15, limit30, '單獨修改 hard_daily_loss_pct 時門檻文字必須更新');
  assert.ok(limit15.includes('-10%') && limit15.includes('-15%'), `10/15 應同時顯示兩條線，實際：${limit15}`);
  assert.ok(limit30.includes('-10%') && limit30.includes('-30%'), `10/30 應同時顯示兩條線，實際：${limit30}`);

  // 2) SVG 參考線同時畫出停新增與全平，單獨改硬停值必須更新（視圖 Y 軸涵蓋線位時繪製）
  assert.ok(html15.includes('>停新增 -10%<'), '10/15 SVG 應畫出「停新增 -10%」');
  assert.ok(html15.includes('>全平 -15%<'), '10/15 SVG 應畫出「全平 -15%」');
  assert.ok(html30.includes('>停新增 -10%<'), '10/30 SVG 應畫出「停新增 -10%」');
  assert.ok(!html30.includes('>全平 -15%<'), '改為 10/30 後 SVG 不得殘留舊的「全平 -15%」');
  const html30Deep = renderToStaticMarkup(
    React.createElement(
      StaticPortfolioDashboardProvider,
      {
        data: buildPortfolioFixture({
          disaster_daily_loss_pct: '10',
          hard_daily_loss_pct: '30',
          equity_curve: [
            ['2026-12-10T00:05:00Z', '10000.00'],
            ['2026-12-10T01:30:00Z', '8600.00'],
            ['2026-12-10T03:00:00Z', '7600.00'],
          ],
        }),
      },
      React.createElement(V2EquityCard),
    ),
  );
  assert.ok(html30Deep.includes('>停新增 -10%<'), '深回撤 10/30 SVG 應畫出「停新增 -10%」');
  assert.ok(html30Deep.includes('>全平 -30%<'), '深回撤 10/30 SVG 應畫出「全平 -30%」');

  // 3) 進度條軟線刻度位置與已消耗比例應依硬線分母變化（虧 5%：5/15=33% vs 5/30=17%，刻度 66.67% vs 33.33%）
  const tick15 = html15.match(/data-testid="v2-equity-soft-tick"[^>]*style="[^"]*left:([^;"]+)/);
  const tick30 = html30.match(/data-testid="v2-equity-soft-tick"[^>]*style="[^"]*left:([^;"]+)/);
  assert.ok(tick15 && tick30, '雙線並存且虧損時進度條應畫軟線刻度');
  assert.notEqual(tick15[1], tick30[1], '單獨改硬停值時軟線刻度位置必須移動');
  assert.ok(Math.abs(parseFloat(tick15[1]) - (10 / 15) * 100) < 0.01);
  assert.ok(Math.abs(parseFloat(tick30[1]) - (10 / 30) * 100) < 0.01);
  assert.equal(extractTestIdText(html15, 'v2-equity-loss-usage'), '已消耗 33%');
  assert.equal(extractTestIdText(html30, 'v2-equity-loss-usage'), '已消耗 17%');

  // 4) 剩餘全平緩衝必須用硬線計算（權益 9500 vs 基準 10000，-15% -> $1,000 / 10.0%，-30% -> $2,500 / 25.0%）
  const { computeEquityRiskMetrics } = await server.ssrLoadModule('/src/v2/components/cards/V2EquityCard.tsx');
  const m15 = computeEquityRiskMetrics({
    softLimitPct: 10,
    hardLimitPct: 15,
    baselineKnown: true,
    dayBaseline: 10000,
    headlineEquity: 9500,
    dayPct: -5,
    focusedInstance: false,
  });
  const m30 = computeEquityRiskMetrics({
    softLimitPct: 10,
    hardLimitPct: 30,
    baselineKnown: true,
    dayBaseline: 10000,
    headlineEquity: 9500,
    dayPct: -5,
    focusedInstance: false,
  });
  assert.equal(m15.effectiveMaxLimitPct, 15);
  assert.equal(m30.effectiveMaxLimitPct, 30);
  assert.equal(m15.remainingLossBufferUsd, 1000);
  assert.equal(m30.remainingLossBufferUsd, 2500);
  assert.equal(m15.remainingLossBufferPct, 10);
  assert.equal(m30.remainingLossBufferPct, 25);
  assert.ok(Math.abs(m15.lossUsedRatio - (5 / 15) * 100) < 1e-9);
  assert.ok(Math.abs(m30.lossUsedRatio - (5 / 30) * 100) < 1e-9);
});

test('Defect 3 同類路徑：V2EquityCard、V2RiskGuardCard、portfolioFigures 與系統告警正確區分軟鎖、硬鎖與缺值', async () => {
  const { StaticPortfolioDashboardProvider } = await server.ssrLoadModule('/src/state/dashboardData.tsx');
  const { V2EquityCard } = await server.ssrLoadModule('/src/v2/components/cards/V2EquityCard.tsx');
  const { V2RiskGuardCard } = await server.ssrLoadModule('/src/v2/components/cards/V2OptionalCards.tsx');
  const { portfolioFigures, portfolioActionItems } = await server.ssrLoadModule('/src/lib/portfolio-dashboard.ts');
  const { buildSystemAlerts } = await server.ssrLoadModule('/src/v2/hooks/systemAlerts.ts');
  const { countSystemAlerts } = await server.ssrLoadModule('/src/v2/hooks/useNotificationAlertBadge.ts');

  // portfolioFigures 必須獨立讀出 disasterPct 與 hardPct
  const fig = portfolioFigures(buildPortfolioFixture({ disaster_daily_loss_pct: '10', hard_daily_loss_pct: '30' }));
  assert.equal(fig.disasterPct, 10);
  assert.equal(fig.hardPct, 30);

  // hard_latched=true（即使 kill_switch_engaged=false）必須顯示硬日損鎖定，不可只顯示停新增
  const hardData = buildPortfolioFixture({
    disaster_daily_loss_pct: '10',
    hard_daily_loss_pct: '15',
    disaster_latched: true,
    hard_latched: true,
    kill_switch_engaged: false,
  });
  const htmlHard = renderToStaticMarkup(
    React.createElement(StaticPortfolioDashboardProvider, { data: hardData }, React.createElement(V2EquityCard)),
  );
  const hardUsage = extractTestIdText(htmlHard, 'v2-equity-loss-usage');
  assert.ok(hardUsage.includes('硬日損'), `hard_latched=true 時應明確標示硬日損鎖定，實際：${hardUsage}`);

  // disaster_latched=true、hard_latched=false 時顯示停新增鎖定
  const softData = buildPortfolioFixture({
    disaster_daily_loss_pct: '10',
    hard_daily_loss_pct: '15',
    disaster_latched: true,
    hard_latched: false,
  });
  const htmlSoft = renderToStaticMarkup(
    React.createElement(StaticPortfolioDashboardProvider, { data: softData }, React.createElement(V2EquityCard)),
  );
  const softUsage = extractTestIdText(htmlSoft, 'v2-equity-loss-usage');
  assert.ok(softUsage.includes('停新增'), `僅軟鎖時應標示停新增鎖定，實際：${softUsage}`);

  // V2RiskGuardCard 單獨改硬停值時畫面必須更新
  const guard15 = stripTags(
    renderToStaticMarkup(
      React.createElement(
        StaticPortfolioDashboardProvider,
        { data: buildPortfolioFixture({ disaster_daily_loss_pct: '10', hard_daily_loss_pct: '15' }) },
        React.createElement(V2RiskGuardCard),
      ),
    ),
  );
  const guard30 = stripTags(
    renderToStaticMarkup(
      React.createElement(
        StaticPortfolioDashboardProvider,
        { data: buildPortfolioFixture({ disaster_daily_loss_pct: '10', hard_daily_loss_pct: '30' }) },
        React.createElement(V2RiskGuardCard),
      ),
    ),
  );
  assert.notEqual(guard15, guard30, 'V2RiskGuardCard 單獨改硬停值時必須更新');
  assert.ok(guard30.includes('-10%') && guard30.includes('-30%'), `V2RiskGuardCard 應呈現雙線，實際：${guard30}`);

  // 系統告警與角標計數對 hard_latched 口徑完全一致
  const sharedState = {
    instances: hardData,
    demoBot: null,
    opsStatus: null,
    restartRequired: false,
    intelCards: null,
    intelStatus: null,
    lastUpdated: null,
  };
  const alerts = buildSystemAlerts(null, { status: 'connected', detail: '' }, sharedState);
  const counts = countSystemAlerts(null, { status: 'connected', detail: '' }, sharedState);
  const criticalAlerts = alerts.filter((a) => a.severity === 'critical');
  assert.equal(counts.criticalCount, criticalAlerts.length, 'countSystemAlerts 與 buildSystemAlerts 必須同口徑');
  assert.ok(alerts.some((a) => a.title.includes('硬日損')), 'hard_latched=true 應產生硬日損全平告警');

  const actions = portfolioActionItems(hardData);
  assert.ok(actions.some((a) => a.id === 'pf-hard-loss'), 'portfolioActionItems 應回報硬日損鎖存');

  // 雙線皆缺時維持「門檻未知」，絕不退回假值
  const htmlMissing = renderToStaticMarkup(
    React.createElement(
      StaticPortfolioDashboardProvider,
      { data: buildPortfolioFixture({ disaster_daily_loss_pct: undefined, hard_daily_loss_pct: undefined }) },
      React.createElement(V2EquityCard),
    ),
  );
  assert.equal(extractTestIdText(htmlMissing, 'v2-equity-risk-limit'), '門檻未知');
  assert.ok(!htmlMissing.includes('-10%') && !htmlMissing.includes('-15%'));
});

test('PR25 複核修正：小數門檻 10.25%/15.45% 跨卡片一致、雙鎖並存同時顯示、硬鎖有剩倉不宣稱已全平、DOM 緩衝實測', async () => {
  const { StaticPortfolioDashboardProvider } = await server.ssrLoadModule('/src/state/dashboardData.tsx');
  const { V2EquityCard } = await server.ssrLoadModule('/src/v2/components/cards/V2EquityCard.tsx');
  const { V2RiskGuardCard } = await server.ssrLoadModule('/src/v2/components/cards/V2OptionalCards.tsx');
  const { portfolioActionItems } = await server.ssrLoadModule('/src/lib/portfolio-dashboard.ts');
  const { buildSystemAlerts } = await server.ssrLoadModule('/src/v2/hooks/systemAlerts.ts');

  // 1) 小數門檻 10.25% / 15.45% 在 V2EquityCard、V2RiskGuardCard 與 portfolioActionItems 必須完全保留一致有效位數
  const decFixture = buildPortfolioFixture({
    disaster_daily_loss_pct: '10.25',
    hard_daily_loss_pct: '15.45',
    disaster_latched: true,
    hard_latched: true,
  });
  const htmlDecEq = renderToStaticMarkup(
    React.createElement(StaticPortfolioDashboardProvider, { data: decFixture }, React.createElement(V2EquityCard)),
  );
  const limitDec = extractTestIdText(htmlDecEq, 'v2-equity-risk-limit');
  assert.ok(
    limitDec.includes('-10.25%') && limitDec.includes('-15.45%'),
    `V2EquityCard 應保留小數門檻 -10.25% / -15.45%，實際：${limitDec}`,
  );

  const guardDecText = stripTags(
    renderToStaticMarkup(
      React.createElement(StaticPortfolioDashboardProvider, { data: decFixture }, React.createElement(V2RiskGuardCard)),
    ),
  );
  // 未鎖定時檢查 V2RiskGuardCard 顯示小數門檻
  const guardDecOpen = stripTags(
    renderToStaticMarkup(
      React.createElement(
        StaticPortfolioDashboardProvider,
        { data: buildPortfolioFixture({ disaster_daily_loss_pct: '10.25', hard_daily_loss_pct: '15.45' }) },
        React.createElement(V2RiskGuardCard),
      ),
    ),
  );
  assert.ok(
    guardDecOpen.includes('-10.25%') && guardDecOpen.includes('-15.45%'),
    `V2RiskGuardCard 應保留小數門檻 -10.25% / -15.45%，實際：${guardDecOpen}`,
  );
  assert.ok(guardDecText.includes('硬日損'), `V2RiskGuardCard 硬鎖應標示硬日損，實際：${guardDecText}`);

  const decActions = portfolioActionItems(decFixture);
  const hardAction = decActions.find((a) => a.id === 'pf-hard-loss');
  assert.ok(hardAction, '應有 pf-hard-loss 項目');
  assert.ok(hardAction.title.includes('15.45%'), `portfolioActionItems 標題應保留 15.45%，實際：${hardAction.title}`);
  assert.ok(
    hardAction.metrics.some((m) => m.value.includes('10.25%')) && hardAction.metrics.some((m) => m.value.includes('15.45%')),
    `portfolioActionItems metrics 應保留 10.25% 與 15.45%，實際：${JSON.stringify(hardAction.metrics)}`,
  );

  // 2) 硬鎖且仍有持倉時，系統告警與行動項目不得誤寫「已執行只減倉全平」把硬鎖當成已全平證據
  assert.ok(
    !hardAction.brief.includes('已觸發硬日損只減倉全平並鎖定'),
    `尚有持倉時 brief 不應將硬鎖當成已完成全平：${hardAction.brief}`,
  );
  assert.ok(hardAction.brief.includes('尚有') || hardAction.brief.includes('剩餘'), `尚有持倉應明示剩餘持倉：${hardAction.brief}`);
  const alertsHardOpen = buildSystemAlerts(null, { status: 'connected', detail: '' }, {
    instances: decFixture,
    demoBot: null,
    opsStatus: null,
    restartRequired: false,
    intelCards: null,
    intelStatus: null,
    lastUpdated: null,
  });
  const hardAlert = alertsHardOpen.find((a) => a.id === 'portfolio-hard-latch');
  assert.ok(hardAlert, '應有 portfolio-hard-latch 告警');
  assert.ok(!hardAlert.detail.includes('已執行只減倉全平'), `尚有持倉時告警不可寫「已執行只減倉全平」：${hardAlert.detail}`);

  // 3) kill_switch_engaged 與 hard_latched 同時為真時，V2EquityCard 必須同時顯示兩者，不可只寫 Kill-Switch
  const bothLocked = buildPortfolioFixture({
    disaster_daily_loss_pct: '10',
    hard_daily_loss_pct: '15',
    disaster_latched: true,
    hard_latched: true,
    kill_switch_engaged: true,
  });
  const htmlBoth = renderToStaticMarkup(
    React.createElement(StaticPortfolioDashboardProvider, { data: bothLocked }, React.createElement(V2EquityCard)),
  );
  const bothUsage = extractTestIdText(htmlBoth, 'v2-equity-loss-usage');
  assert.ok(
    (bothUsage.includes('Kill-Switch') || bothUsage.includes('總開關')) && bothUsage.includes('硬日損'),
    `雙鎖並存時應同時顯示總開關與硬日損，實際：${bothUsage}`,
  );

  // 4) DOM 實測 v2-equity-risk-buffer 金額與百分比（單欄窄寬視口讓 layoutLevel=6 必渲染緩衝列）
  const htmlBuf15 = renderToStaticMarkup(
    React.createElement(
      StaticPortfolioDashboardProvider,
      { data: buildPortfolioFixture({ disaster_daily_loss_pct: '10', hard_daily_loss_pct: '15' }) },
      React.createElement(V2EquityCard, { initialCardSize: { width: 390, height: 520 } }),
    ),
  );
  const htmlBuf30 = renderToStaticMarkup(
    React.createElement(
      StaticPortfolioDashboardProvider,
      { data: buildPortfolioFixture({ disaster_daily_loss_pct: '10', hard_daily_loss_pct: '30' }) },
      React.createElement(V2EquityCard, { initialCardSize: { width: 390, height: 520 } }),
    ),
  );
  const buf15 = extractTestIdText(htmlBuf15, 'v2-equity-risk-buffer');
  const buf30 = extractTestIdText(htmlBuf30, 'v2-equity-risk-buffer');
  assert.ok(buf15.includes('$1,000') && buf15.includes('10.0%'), `10/15 DOM 緩衝應含 $1,000 (10.0%)，實際：${buf15}`);
  assert.ok(buf30.includes('$2,500') && buf30.includes('25.0%'), `10/30 DOM 緩衝應含 $2,500 (25.0%)，實際：${buf30}`);
});
