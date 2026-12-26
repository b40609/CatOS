// 2026-12-04：總覽 8888 卡片改讀四大策略帳本。這裡鎖住「拿不到就顯示未取得、不造假」與預覽模式寫入防護。
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';

const frontend = fileURLToPath(new URL('..', import.meta.url));
let server;

before(async () => {
  server = await createServer({
    root: frontend,
    server: { middlewareMode: true, ws: false },
    appType: 'custom',
    optimizeDeps: { noDiscovery: true, entries: [] },
  });
});

after(async () => {
  await server?.close();
});

function emptyPortfolio(extra = {}) {
  return {
    instances: [
      { strategy_id: 'core_tsmom_1d', label: 'BTC', meta: { name: 'BTC' }, state: 'running', stop_mode: 'flatten', alloc_pct: '30', multiplier: '1', started_at: null, stopped_at: null, updated_at: null, last_qty: { 'BTC-USDT-SWAP': '0.5' }, last_marks: { 'BTC-USDT-SWAP': '100000' }, pnl_usdt: '12.5', pnl_curve: [], runs: [], last_run: null },
      { strategy_id: 'carry_3_spot_swap', label: 'carry', meta: { name: 'carry' }, state: 'stopped', stop_mode: 'flatten', alloc_pct: '10', multiplier: '1', started_at: null, stopped_at: null, updated_at: null, last_qty: {}, last_marks: {}, pnl_usdt: '0', pnl_curve: [], runs: [], last_run: null },
    ],
    scheduler: { enabled: true, thread_alive: true, daily_run_time_taipei: '08:05', next_run_at: null },
    account: null,
    equity_curve: [],
    attribution: [],
    recent_orders: [],
    events: [],
    funding_total_usdt: '0',
    spot_permission_missing: false,
    alloc_used_pct: '30',
    kill_switch_engaged: false,
    disaster_latched: false,
    day_baseline_usdt: '67989.29',
    day_baseline_known: false,
    contract_leverage: '3',
    single_coin_dir_cap_pct: '20',
    live_locked: true,
    ...extra,
  };
}

test('沒有帳戶快照時權益、槓桿、基準都是 null，不拿目前權益當基準', async () => {
  const mod = await server.ssrLoadModule('/src/lib/portfolio-dashboard.ts');
  const fig = mod.portfolioFigures(emptyPortfolio());
  assert.equal(fig.equity, null);
  assert.equal(fig.baseline, null);
  assert.equal(fig.dayPnl, null);
  assert.equal(fig.effectiveLeverage, null);
  assert.equal(fig.grossNotional, null);
  assert.equal(fig.fees, null, 'fees_total_usdt 沒回就是 null，不補 0');
  assert.equal(fig.runningCount, 1);
  assert.equal(fig.stoppedCount, 1);
  assert.equal(mod.fmtUsdt(fig.equity), null);
});

test('沒有 OKX 帳戶快照時同時給出免金鑰試跑路徑，分清 OKX 按鈕', async () => {
  const mod = await server.ssrLoadModule('/src/lib/portfolio-dashboard.ts');
  const item = mod.portfolioActionItems(emptyPortfolio()).find((a) => a.id === 'pf-account-missing');
  assert.match(item.fact, /虛擬.*管理本機模擬 Bot/);
  assert.equal(item.routeLabel, '前往 OKX 模擬盤');
  assert.equal(item.route, '/demo-bot');
});

test('基準只在 day_baseline_known 時使用，日損與槓桿從帳戶快照算', async () => {
  const mod = await server.ssrLoadModule('/src/lib/portfolio-dashboard.ts');
  const account = {
    ts: '2026-12-04T04:00:00Z', equity_usdt: '10000', avail_usdt: '8000', imr_usdt: '2000', mmr_usdt: '100', upl_usdt: '50',
    mgn_ratio: '50', margin_usage_pct: '20',
    positions: [{ inst_id: 'BTC-USDT-SWAP', contracts: '50', qty: '0.5', avg_px: '99000', mark_px: '100000', notional_usdt: '50000', upl_usdt: '50', upl_ratio: '0', imr_usdt: '2000', liq_px: '', lever: '3', mgn_mode: 'cross' }],
    spot: [{ ccy: 'DOGE', qty: '100', eq_usd: '10' }, { ccy: 'USDT', qty: '5', eq_usd: '5' }],
    pending_orders: [], algo_orders: [], marks: { 'BTC-USDT-SWAP': '100000' },
  };
  const unknown = mod.portfolioFigures(emptyPortfolio({ account, day_baseline_usdt: '10000', day_baseline_known: false }));
  assert.equal(unknown.baseline, null);
  assert.equal(unknown.dayPct, null);
  const known = mod.portfolioFigures(emptyPortfolio({ account, day_baseline_usdt: '10500', day_baseline_known: true, fees_total_usdt: '1.5', orders_total_count: 3 }));
  assert.equal(known.baseline, 10500);
  assert.equal(known.dayPnl, -500);
  assert.ok(Math.abs(known.dayPct - (-500 / 10500) * 100) < 1e-9);
  assert.equal(known.grossNotional, 50010, '永續 + 非 USDT 現貨');
  assert.ok(Math.abs(known.effectiveLeverage - 5) < 1e-9, 'L2：有效槓桿僅納入永續合約名目，排除現貨');
  assert.equal(known.fees, 1.5);
  assert.equal(known.ordersCount, 3);
});

test('L1/L2：account.upl_usdt 為 0 或缺失時精確累加持倉 upl_usdt（杜絕 -0.00），有效槓桿排除現貨且不影響總估值', async () => {
  const mod = await server.ssrLoadModule('/src/lib/portfolio-dashboard.ts');
  const account = {
    ts: '2026-12-09T01:00:00Z',
    equity_usdt: '65024.07',
    avail_usdt: '40000',
    imr_usdt: '12000',
    mmr_usdt: '1200',
    upl_usdt: '0.00',
    mgn_ratio: '20',
    margin_usage_pct: '18.45',
    positions: [
      { inst_id: 'BTC-USDT-SWAP', contracts: '20', qty: '-0.2', avg_px: '98000', mark_px: '99500', notional_usdt: '19900', upl_usdt: '-1000.55', upl_ratio: '-0.05', imr_usdt: '6633', liq_px: '', lever: '3', mgn_mode: 'cross' },
      { inst_id: 'ETH-USDT-SWAP', contracts: '30', qty: '3', avg_px: '3500', mark_px: '3270', notional_usdt: '9810', upl_usdt: '-690.42', upl_ratio: '-0.06', imr_usdt: '3270', liq_px: '', lever: '3', mgn_mode: 'cross' },
    ],
    spot: [
      { ccy: 'OKB', qty: '100', eq_usd: '5200.00' },
      { ccy: 'ETH', qty: '1', eq_usd: '3450.00' },
      { ccy: 'USDT', qty: '40000', eq_usd: '40000' },
    ],
    pending_orders: [],
    algo_orders: [],
    marks: { 'BTC-USDT-SWAP': '99500', 'ETH-USDT-SWAP': '3270' },
  };
  const fig = mod.portfolioFigures(emptyPortfolio({ account, day_baseline_known: true, day_baseline_usdt: '66000' }));
  assert.equal(fig.upl, -1690.97, 'account.upl_usdt 為 0.00 時應精確累加持倉 upl_usdt');
  assert.equal(mod.fmtUsdt(fig.upl, { sign: true }), '-$1,690.97');
  assert.equal(fig.grossNotional, 38360, '持倉總估值維持納入永續 + 非 USDT 現貨');
  assert.ok(Math.abs(fig.effectiveLeverage - (29710 / 65024.07)) < 1e-12, '有效槓桿僅計 SWAP 名目，排除 OKB/ETH 現貨');

  // 浮點抵銷與極小負數不得產出 -0 / -$0.00
  const cancelOut = mod.portfolioFigures(emptyPortfolio({
    account: {
      ...account,
      upl_usdt: '',
      positions: [
        { ...account.positions[0], upl_usdt: '0.1' },
        { ...account.positions[1], upl_usdt: '0.2' },
        { ...account.positions[0], inst_id: 'SOL-USDT-SWAP', upl_usdt: '-0.3' },
      ],
    },
  }));
  assert.equal(Object.is(cancelOut.upl, 0), true, '0.1 + 0.2 - 0.3 應精確歸零而非 -0 或浮點殘差');
  assert.equal(mod.fmtUsdt(cancelOut.upl, { sign: true }), '$0.00');
  assert.equal(mod.fmtUsdt(-0.0004, { sign: true }), '$0.00');
});

test('策略份額價值與待處理事項只從帳本事實推導', async () => {
  const mod = await server.ssrLoadModule('/src/lib/portfolio-dashboard.ts');
  const data = emptyPortfolio({ kill_switch_engaged: true, scheduler: { enabled: true, thread_alive: false, daily_run_time_taipei: '08:05', next_run_at: null } });
  assert.equal(mod.strategyNotional(data.instances[0]), 50000);
  assert.equal(mod.strategyNotional(data.instances[1]), 0);
  assert.equal(mod.strategyCapital(data.instances[1], 10000), null, '停止的策略沒有分到資金');
  const ids = mod.portfolioActionItems(data).map((a) => a.id);
  assert.equal(ids[0], 'pf-kill');
  assert.ok(ids.includes('pf-scheduler'));
  assert.ok(ids.includes('pf-account-missing'));
});

test('委託與事件投影成審計流水，失敗委託標 ERROR 且價格智慧格式化', async () => {
  const mod = await server.ssrLoadModule('/src/lib/portfolio-dashboard.ts');
  const data = emptyPortfolio({
    recent_orders: [
      { cl_ord_id: 'a', ts_utc: '2026-12-04T00:05:10Z', inst_id: 'BTC-USDT-SWAP', side: 'sell', order_type: 'market', requested_qty: '1', filled_qty: '0', avg_px: '0', fee_usdt: '0', state: 'REJECTED', reason: 'x' },
      { cl_ord_id: 'b', ts_utc: '2026-12-04T00:05:00Z', inst_id: 'ETH-USDT-SWAP', side: 'buy', order_type: 'market', requested_qty: '1', filled_qty: '1', avg_px: '3000.123456789', fee_usdt: '1.5', state: 'FILLED', reason: 'filled' },
    ],
    events: [{ id: 1, ts_utc: '2026-12-04T00:06:00Z', level: 'info', title: '調倉完成', detail: { run_key: 'k' } }],
  });
  const evs = mod.portfolioEvents(data);
  assert.deepEqual(evs.map((e) => e.seq), [1, 2, 3]);
  assert.equal(evs[0].payload.inst_id, 'ETH-USDT-SWAP');
  assert.equal(evs[0].payload.title, 'ETH-USDT-SWAP 買入 1 @ $3,000.12');
  assert.equal(evs[0].payload.equity, undefined, '組合成交沒有成交後權益，不能顯示成「不適用」欄');
  assert.equal(evs[1].level, 'ERROR');
  assert.equal(evs[1].payload.title, 'BTC-USDT-SWAP 賣出 1 · 被拒');
  assert.equal(evs[2].kind, 'portfolio_event');
  assert.equal(evs[2].payload.title, '調倉完成');
});

test('方向 A 活動帳本：去噪 Maker 撤單、智慧精度、精準分類與展開明細中文化', async () => {
  const mod = await server.ssrLoadModule('/src/lib/portfolio-dashboard.ts');
  assert.equal(mod.fmtPrice('415.3194570135746612'), '$415.32');
  assert.equal(mod.fmtPrice('5.173'), '$5.173');
  assert.equal(mod.fmtPrice('0.042352380363722'), '$0.0424');
  assert.equal(mod.fmtPrice('0.1176999934997401'), '$0.1177');
  assert.equal(mod.fmtPrice('0.00451234'), '$0.004512');
  assert.equal(mod.fmtQty('127570.00'), '127,570');
  assert.equal(mod.fmtQty('0.3059'), '0.3059');

  const nowMs = Date.parse('2026-12-08T15:00:00Z');
  assert.equal(mod.formatTaipeiDayHeader('2026-12-08', nowMs), '12/08 · 今天');
  assert.equal(mod.formatTaipeiDayHeader('2026-12-07', nowMs), '12/07 · 昨天');
  assert.match(mod.formatTaipeiDayHeader('2026-12-05', nowMs), /^12\/05（.）$/);

  const data = emptyPortfolio({
    recent_orders: [
      { cl_ord_id: 'mkr1', ts_utc: '2026-12-05T15:41:36Z', inst_id: 'BNB-USDT-SWAP', side: 'sell', order_type: 'post_only', requested_qty: '11.05', filled_qty: '0', avg_px: '0', fee_usdt: '0', state: 'CANCELED', reason: 'canceled', tag: 'batch1' },
      { cl_ord_id: 'chs1', ts_utc: '2026-12-05T15:41:39Z', inst_id: 'BNB-USDT-SWAP', side: 'sell', order_type: 'market', requested_qty: '11.05', filled_qty: '11.05', avg_px: '415.3194570135746612', fee_usdt: '2.29464', state: 'FILLED', reason: 'filled', tag: 'batch1' },
      { cl_ord_id: 'adl1', ts_utc: '2026-12-04T07:55:08Z', inst_id: 'BTC-USDT-SWAP', side: 'buy', order_type: 'adl', requested_qty: '0.2625', filled_qty: '0.2625', avg_px: '50178.84', fee_usdt: '0', state: 'FILLED', reason: 'filled' },
    ],
    events: [
      { id: 25, ts_utc: '2026-12-04T06:32:17Z', level: 'warn', title: '停止策略：BTC 日線多尺度動能 (TSMOM)（只停止，部位留著）', detail: {} },
      { id: 10, ts_utc: '2026-12-03T14:25:58Z', level: 'error', title: 'OKX Demo 實機調倉完成（規劃 1 筆、送單 1 筆）', detail: { halted: true, halt_reason: 'unknown_market_order:LINK-USDT-SWAP:mkt123', equity_after: '67796.86', signal_source: 'okx_live_refreshed', signal_as_of_utc: '2026-12-03', run_key: 'dm_1' } },
      { id: 28, ts_utc: '2026-12-05T15:39:49Z', level: 'info', title: '使用者授權對帳：補記 OKX 模擬盤 BTC-USDT-SWAP ADL 買回平空', detail: { realized_pnl_usdt: '556.34287' } },
      { id: 36, ts_utc: '2026-12-08T02:30:09Z', level: 'info', title: '修改策略參數：十幣 14D 七相位跨截面動能（下次調倉生效）', detail: { alloc_pct: '30', multiplier: '1.5' } },
      { id: 33, ts_utc: '2026-12-08T00:05:42Z', level: 'info', title: 'OKX Demo 實機調倉完成（規劃 0 筆、送單 0 筆）', detail: { equity_after: '64681.60' } },
    ],
  });

  const feed = mod.portfolioActivityFeed(data, nowMs);
  assert.equal(feed.canceledNoiseCount, 1, '0 成交 Maker 撤單獨立計算為可折疊噪音');
  assert.equal(feed.tradeCount, 2, '成交數只計實際成交（含 ADL），不灌水撤單');
  assert.equal(feed.opsCount, 4, '歷史 warn 級手動停止策略、對帳、改參與空調倉皆歸類為操作');
  assert.equal(feed.riskCount, 1, '只有真正 halted error 歸入異常與風控');
  assert.equal(feed.recentRiskCount, 0, '5 天前的歷史異常不應點亮今日 24h 警示燈');

  const bnbFill = feed.rows.find((r) => r.id === 'ord:chs1');
  assert.equal(bnbFill.code, 'SELL');
  assert.equal(bnbFill.timeSec, ':39');
  assert.equal(bnbFill.primary, 'BNB');
  assert.equal(bnbFill.secondary, '11.05 @ $415.32');
  assert.equal(bnbFill.chip, '追市價');
  assert.equal(bnbFill.metricValue, '$4,589.28');
  assert.equal(bnbFill.details.find((d) => d.label === '執行方式')?.value, 'Maker 未成 → 市價追單');

  const bnbCancel = feed.rows.find((r) => r.id === 'ord:mkr1');
  assert.equal(bnbCancel.isCanceledNoise, true);
  assert.equal(bnbCancel.code, 'CXL');
  assert.equal(bnbCancel.hollowDot, true);
  assert.equal(bnbCancel.badgeTone, 'slate');
  assert.equal(bnbCancel.metricValue, '已追市價');

  const cfgChange = feed.rows.find((r) => r.id === 'ev:36');
  assert.equal(cfgChange.code, 'CFG');
  assert.equal(cfgChange.badgeTone, 'violet');
  assert.equal(cfgChange.metricValue, '30% · 1.5x');

  const idleRebal = feed.rows.find((r) => r.id === 'ev:33');
  assert.equal(idleRebal.code, 'IDLE');
  assert.equal(idleRebal.hollowDot, true);
  assert.equal(idleRebal.badgeTone, 'slate');

  const manualStop = feed.rows.find((r) => r.id === 'ev:25');
  assert.equal(manualStop.group, 'ops');
  assert.equal(manualStop.code, 'OFF');
  assert.equal(manualStop.isAlert, false);
  assert.equal(manualStop.chip, '保留部位');

  const halted = feed.rows.find((r) => r.id === 'ev:10');
  assert.equal(halted.group, 'risk');
  assert.equal(halted.code, 'HALT');
  assert.equal(halted.badge, '中止');
  assert.equal(halted.primary, '實機調倉中止');
  assert.equal(halted.secondary, 'LINK 市價單狀態未知');
  assert.equal(halted.metricValue, '$67,796.86');
  assert.equal(halted.details.find((d) => d.label === '調倉後權益')?.value, '$67,796.86');
  assert.equal(halted.details.find((d) => d.label === '執行狀態')?.value, '中途停機');
});

test('預覽模式擋下所有非 GET 的 /api 請求，GET 與非 API 照常', async () => {
  const calls = [];
  const store = new Map();
  globalThis.window = {
    location: { href: 'http://127.0.0.1:8770/#/?preview=pick', search: '', hash: '#/?preview=pick' },
    localStorage: { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v), removeItem: (k) => store.delete(k) },
    fetch: async (input, init) => { calls.push([String(input), init?.method ?? 'GET']); return new Response('{}', { status: 200 }); },
  };
  try {
    const guard = await server.ssrLoadModule('/src/lib/showcase-write-guard.ts');
    guard.installShowcaseWriteGuard();
    const blocked = await window.fetch('/api/portfolio/instances/core_tsmom_1d/pause', { method: 'POST' });
    assert.equal(blocked.status, 423);
    assert.match((await blocked.json()).detail, /預覽資料模式/);
    await window.fetch('/api/portfolio/instances');
    await window.fetch('/assets/x.js', { method: 'POST' });
    assert.deepEqual(calls, [['/api/portfolio/instances', 'GET'], ['/assets/x.js', 'POST']]);

    window.location.hash = '#/';
    window.location.href = 'http://127.0.0.1:8770/#/';
    const live = await window.fetch('/api/portfolio/instances/core_tsmom_1d/pause', { method: 'POST' });
    assert.equal(live.status, 200, '即時模式不攔');
  } finally {
    delete globalThis.window;
  }
});

test('external 排程 queued_for_daemon 回應正確區分已排入與排程無心跳警告，embedded 行為不變', async () => {
  const mod = await server.ssrLoadModule('/src/adapters/strategy-instances-adapter.ts');
  assert.deepEqual(
    mod.instanceActionFeedback({ ok: true }, '已啟用，完成調倉', '失敗'),
    { kind: 'success', text: '已啟用，完成調倉' },
  );
  assert.deepEqual(
    mod.instanceActionFeedback({ ok: false, error: 'boom' }, '已啟用', '調倉失敗：boom'),
    { kind: 'error', text: '調倉失敗：boom' },
  );
  assert.deepEqual(
    mod.instanceActionFeedback({ ok: true, queued_for_daemon: true, daemon_alive: true }, '已啟用', '失敗'),
    { kind: 'success', text: '已排入佇列；背景排程數秒內執行，結果請看執行紀錄' },
  );
  assert.deepEqual(
    mod.instanceActionFeedback(
      { ok: true, queued_for_daemon: true, daemon_alive: false, warning: '獨立排程行程目前沒有心跳' },
      '已啟用',
      '失敗',
    ),
    { kind: 'warning', text: '獨立排程行程目前沒有心跳' },
  );
  const fallbackWarn = mod.instanceActionFeedback(
    { ok: true, queued_for_daemon: true, daemon_alive: false },
    '已啟用',
    '失敗',
  );
  assert.equal(fallbackWarn.kind, 'warning');
  assert.match(fallbackWarn.text, /背景排程目前沒有心跳/);
});

test('v2 唯一啟動入口 src/v2/main.tsx 於 mount 前呼叫 installShowcaseWriteGuard()', async () => {
  const mainSrc = await fs.readFile(path.join(frontend, 'src/v2/main.tsx'), 'utf8');
  assert.match(mainSrc, /import\s*\{[^}]*\binstallShowcaseWriteGuard\b[^}]*\}\s*from\s*["'][^"']*showcase-write-guard["']/);
  const callIdx = mainSrc.indexOf('installShowcaseWriteGuard()');
  const mountIdx = mainSrc.indexOf('ReactDOM.createRoot');
  assert.ok(callIdx >= 0 && mountIdx > callIdx, 'installShowcaseWriteGuard() 必須在 ReactDOM.createRoot 前執行');
});

test('資料夾策略核准 API 與設定頁入口綁定完整雙雜湊、處理 409 且誠實標示非 OS 沙盒', async () => {
  const adapterSrc = await fs.readFile(path.join(frontend, 'src/adapters/core-portfolio-adapter.ts'), 'utf8');
  assert.match(adapterSrc, /expected_source_sha256:\s*string/);
  assert.match(adapterSrc, /expected_manifest_sha256:\s*string/);

  const settingsSrc = await fs.readFile(path.join(frontend, 'src/v2/components/SystemSettingsContent.tsx'), 'utf8');
  assert.ok(settingsSrc.includes('corePortfolioApi.verifyFolderStrategy'), '設定頁必須提供組合資料夾驗證入口');
  assert.ok(settingsSrc.includes('corePortfolioApi.approveFolderStrategy'), '設定頁必須提供組合資料夾核准入口');
  assert.ok(settingsSrc.includes('corePortfolioApi.revokeFolderStrategy'), '設定頁必須提供組合資料夾撤銷入口');
  assert.ok(settingsSrc.includes('approveModal.source_sha256') && settingsSrc.includes('approveModal.manifest_sha256'));
  assert.ok(settingsSrc.includes('status === 409'), '遇 409 雜湊變動必須重新整理並請使用者重看');
  assert.ok(settingsSrc.includes('非作業系統層級沙盒') || settingsSrc.includes('不是作業系統層級沙盒'));

  const panelsSrc = await fs.readFile(path.join(frontend, 'src/components/catos/core-portfolio-panels.tsx'), 'utf8');
  assert.ok(panelsSrc.includes('approveModal.source_sha256') && panelsSrc.includes('approveModal.manifest_sha256'));
  assert.ok(panelsSrc.includes('status === 409'));

  // Round 2 #3: 驗證結果快取必須以「資料夾名稱＋完整雙雜湊」索引，策略換版或 409 後不得殘留舊版「驗證通過」
  assert.ok(
    settingsSrc.includes('folderVerifyCacheKey'),
    'SystemSettingsContent 必須以 folderVerifyCacheKey(folder, source_sha256, manifest_sha256) 索引驗證快取',
  );
  assert.ok(
    panelsSrc.includes('folderVerifyCacheKey'),
    'core-portfolio-panels 必須以 folderVerifyCacheKey(folder, source_sha256, manifest_sha256) 索引驗證快取',
  );
  assert.doesNotMatch(
    settingsSrc,
    /verifyMap\[fs\.folder\]/,
    'SystemSettingsContent 不可只用 fs.folder 索引 verifyMap，以免換版後顯示舊版驗證通過',
  );
  assert.doesNotMatch(
    panelsSrc,
    /verifyMap\[fs\.folder\]/,
    'core-portfolio-panels 不可只用 fs.folder 索引 verifyMap，以免換版後顯示舊版驗證通過',
  );
  // 動態驗證共用 helper 行為：A 版本通過 -> 換成 B 版本查不到舊快取 -> 清除該 folder 快取後徹底消失
  const helperMod = await server.ssrLoadModule('/src/adapters/core-portfolio-adapter.ts');
  assert.equal(typeof helperMod.folderVerifyCacheKey, 'function', '必須匯出 folderVerifyCacheKey helper');
  assert.equal(typeof helperMod.pruneFolderVerifyCache, 'function', '必須匯出 pruneFolderVerifyCache helper');
  const shaA = 'a'.repeat(64);
  const shaB = 'b'.repeat(64);
  const man1 = '1'.repeat(64);
  const keyA = helperMod.folderVerifyCacheKey('demo-strat', shaA, man1);
  const keyB = helperMod.folderVerifyCacheKey('demo-strat', shaB, man1);
  assert.notEqual(keyA, keyB);
  const cache = { [keyA]: { verifiable: true, bars_compared: 20 } };
  assert.equal(cache[keyB], undefined, '換版成 B 雜湊後絕不可命中 A 版本驗證通過快取');
  const pruned = helperMod.pruneFolderVerifyCache(cache, 'demo-strat');
  assert.equal(Object.keys(pruned).length, 0, '409 或換版清除該 folder 後不得殘留任何舊驗證紀錄');
});
