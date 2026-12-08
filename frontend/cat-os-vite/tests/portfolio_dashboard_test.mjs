// 2026-12-04：總覽 8888 卡片改讀四大策略帳本。這裡鎖住「拿不到就顯示未取得、不造假」與預覽模式寫入防護。
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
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
  assert.ok(Math.abs(known.effectiveLeverage - 5.001) < 1e-9);
  assert.equal(known.fees, 1.5);
  assert.equal(known.ordersCount, 3);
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

test('委託與事件投影成審計流水，失敗委託標 ERROR', async () => {
  const mod = await server.ssrLoadModule('/src/lib/portfolio-dashboard.ts');
  const data = emptyPortfolio({
    recent_orders: [
      { cl_ord_id: 'a', ts_utc: '2026-12-04T00:05:10Z', inst_id: 'BTC-USDT-SWAP', side: 'sell', order_type: 'market', requested_qty: '1', filled_qty: '0', avg_px: '0', fee_usdt: '0', state: 'REJECTED', reason: 'x' },
      { cl_ord_id: 'b', ts_utc: '2026-12-04T00:05:00Z', inst_id: 'ETH-USDT-SWAP', side: 'buy', order_type: 'market', requested_qty: '1', filled_qty: '1', avg_px: '3000', fee_usdt: '1.5', state: 'FILLED', reason: 'filled' },
    ],
    events: [{ id: 1, ts_utc: '2026-12-04T00:06:00Z', level: 'info', title: '調倉完成', detail: { run_key: 'k' } }],
  });
  const evs = mod.portfolioEvents(data);
  assert.deepEqual(evs.map((e) => e.seq), [1, 2, 3]);
  assert.equal(evs[0].payload.inst_id, 'ETH-USDT-SWAP');
  assert.equal(evs[0].payload.title, 'ETH-USDT-SWAP 買入 1 @ $3000');
  assert.equal(evs[0].payload.equity, undefined, '組合成交沒有成交後權益，不能顯示成「不適用」欄');
  assert.equal(evs[1].level, 'ERROR');
  assert.equal(evs[1].payload.title, 'BTC-USDT-SWAP 賣出 1 · 被拒');
  assert.equal(evs[2].kind, 'portfolio_event');
  assert.equal(evs[2].payload.title, '調倉完成');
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
