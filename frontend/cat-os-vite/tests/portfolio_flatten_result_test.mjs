// 2026-12-22：全平 API 沒平乾淨時仍回 HTTP 200（flatten.ok=false）。介面不能因此顯示「已平倉」。
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';
import { existsSync } from 'node:fs';
import { build } from 'esbuild';
import { chromium } from 'playwright-core';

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

const load = () => server.ssrLoadModule('/src/lib/portfolio-text.ts');

test('兩個全平按鈕都讀 flatten 結果，不丟掉回傳值', async () => {
  for (const file of ['core-portfolio-panels.tsx', 'okx-demo-risk-panel.tsx']) {
    const text = await fs.readFile(path.join(frontend, 'src/components/catos', file), 'utf8');
    assert.ok(text.includes('corePortfolioApi.demoFlatten('), file);
    assert.doesNotMatch(text, /^\s*await corePortfolioApi\.demoFlatten\(/m, file);
  }
});

test('平乾淨才算成功', async () => {
  const { describeFlattenResult } = await load();
  assert.equal(describeFlattenResult({ ok: true, account_verified: true, halt_reason: null, remaining_positions: {} }).ok, true);
  for (const account_verified of [undefined, false]) {
    const result = describeFlattenResult({ ok: true, account_verified });
    assert.equal(result.ok, false);
    assert.match(result.message, /待確認/);
  }
  for (const missing of [undefined, null, {}]) assert.equal(describeFlattenResult(missing).ok, false);
});

test('帳本、交易所、撤單或外部部位仍待核對時不得顯示全平成功', async () => {
  const { describeFlattenResult } = await load();
  for (const field of ['remaining_positions', 'unverified_positions', 'skipped_foreign_positions']) {
    const result = describeFlattenResult({ ok: true, account_verified: true, [field]: { 'BTC-USDT-SWAP': '2' } });
    assert.equal(result.ok, false);
    assert.match(result.message, /BTC-USDT-SWAP 2/);
  }
  for (const field of ['unconfirmed_cancels', 'unresolved_orders', 'skipped_foreign_orders']) {
    assert.equal(describeFlattenResult({ ok: true, account_verified: true, [field]: ['pending'] }).ok, false);
  }
});

test('沒平乾淨時講出剩下的部位、保留的對沖現貨與未確認委託', async () => {
  const { describeFlattenResult } = await load();
  const out = describeFlattenResult({
    ok: false,
    halt_reason: 'flatten_incomplete:DOGE-USDT,DOGE-USDT-SWAP',
    remaining_positions: { 'DOGE-USDT': '1000', 'DOGE-USDT-SWAP': '-1000' },
    hedge_spot_held: { 'DOGE-USDT': '1000' },
    unresolved_orders: ['DOGE-USDT-SWAP:abc(UNKNOWN)'],
  });
  assert.equal(out.ok, false);
  assert.match(out.message, /全平未完成/);
  assert.match(out.message, /DOGE-USDT-SWAP -1000/);
  assert.match(out.message, /現貨 DOGE-USDT 1000 先保留/);
  assert.match(out.message, /1 張委託狀態未確認/);
  assert.match(describeFlattenResult({ ok: false, halt_reason: 'UNKNOWN_STATE' }).message, /UNKNOWN_STATE/);
});

test('預設檔位名稱對得上倍率，沒有把 1.0x 顯示成 3.0x，且不含誇大詞', async () => {
  const { portfolioPresetName } = await load();
  assert.match(portfolioPresetName('demo_first_1x'), /1\.0x/);
  assert.match(portfolioPresetName('demo_step_1_5x'), /1\.5x/);
  assert.equal(portfolioPresetName('steady'), '進階 2.0x');
  assert.doesNotMatch(portfolioPresetName('steady'), /穩健複利/);
  assert.match(portfolioPresetName('recommended'), /3\.0x/);
  assert.equal(portfolioPresetName('something_else'), '自訂配置');
});

test('風險說明與面板文案不含誇大詞，且提供 docs/risk-disclosure.md 連結與資料來源標示', async () => {
  const { RISK_DISCLOSURE_LINES, RISK_DISCLOSURE_URL } = await server.ssrLoadModule('/src/lib/builder-code.ts');
  assert.equal(RISK_DISCLOSURE_LINES.length, 2);
  assert.match(RISK_DISCLOSURE_URL, /docs\/risk-disclosure\.md$/);

  const panels = await fs.readFile(path.join(frontend, 'src/components/catos/core-portfolio-panels.tsx'), 'utf8');
  for (const banned of ['四大實證策略', '4.92 年真實數據驗證', '4.92 年 OKX 真實歷史驗證', '不會自動調倉', '與真實資金費資料']) {
    assert.ok(!panels.includes(banned), `不應保留誇大或不符文案：${banned}`);
  }
  assert.ok(panels.includes('btRes.data_source_label'), '回測結果應顯示資料來源');
  assert.ok(panels.includes('optRes.data_source_label'), '參數優化結果應顯示資料來源');

  const dialogs = await fs.readFile(path.join(frontend, 'src/components/catos/instance-dialogs.tsx'), 'utf8');
  assert.ok(dialogs.includes('RISK_DISCLOSURE_LINES'));
  assert.ok(dialogs.includes('RISK_DISCLOSURE_URL'));
  assert.ok(dialogs.includes('preview?.can_enable === false'));
});

test('V2 停止預設留倉，明確平倉才送 flatten，持倉與成功結果矛盾時顯示待確認', async () => {
  const bundle = await build({
    absWorkingDir: frontend, bundle: true, write: false, jsx: 'automatic',
    stdin: { resolveDir: frontend, loader: 'tsx', contents: `
      import { createRoot } from 'react-dom/client';
      import { StaticPortfolioDashboardProvider } from './src/state/dashboardData';
      import DemoDetails from './src/v2/components/DemoDetails';
      const kept = location.pathname === '/kept';
      const positions = location.pathname === '/flat' ? [] : [{inst_id: 'DOGE-USDT-SWAP', qty: '1000'}];
      const data = {
        account: {ts: '10:00', positions, spot: [], pending_orders: [], algo_orders: []},
        instances: [{strategy_id: 'core_tsmom_1d', label: 'BTC', last_qty: {'DOGE-USDT-SWAP': '1000'},
          state: kept ? 'stopped' : 'running', stop_mode: 'keep', alloc_pct: '30', multiplier: '1'}],
        attribution: positions.map(p => ({...p, position: p, shares: [], other_qty: p.qty})),
      };
      createRoot(document.querySelector('main')).render(
        <StaticPortfolioDashboardProvider data={data} showcase={false}><DemoDetails/></StaticPortfolioDashboardProvider>
      );
    ` },
  });
  const executablePath = process.env.CATOS_CHROME || chromium.executablePath();
  const browser = await chromium.launch(existsSync(executablePath) ? { executablePath } : { channel: 'chrome' });
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(5000);
    await page.route('**/*', route => {
      const url = route.request().url();
      if (route.request().isNavigationRequest()) return route.fulfill({ contentType: 'text/html', body: '<main></main>' });
      if (url.endsWith('/demo/session')) return route.fulfill({ json: { mode: 'memory', connected: true } });
      if (url.endsWith('/stop')) return route.fulfill({ json: { ok: true } });
      if (url.endsWith('/demo/flatten')) return route.fulfill({ json: { flatten: {ok: true, account_verified: true} } });
      return route.abort();
    });
    const open = async name => {
      await page.goto('http://fixture.test/' + name);
      await page.addScriptTag({content: bundle.outputFiles[0].text});
      await page.getByText(/已連線/).waitFor();
    };
    const click = name => page.getByRole('button', {name, exact: true}).click();
    for (const [name, label, expected] of [
      ['running', '確認停止', 'keep'], ['explicit', '確認停止並平倉', 'flatten'], ['kept', '確認平倉', 'flatten'],
    ]) {
      await open(name);
      await click(name === 'kept' ? '平倉' : '停止');
      if (name === 'explicit') await page.getByText('停止並平倉', {exact: true}).click();
      const req = page.waitForRequest(r => r.url().endsWith('/instances/core_tsmom_1d/stop'));
      await click(label);
      assert.deepEqual((await req).postDataJSON(), {mode: expected});
    }
    for (const scenario of ['residual', 'flat']) {
      await open(scenario);
      await click('組合全平');
      await page.getByLabel('全平模擬盤確認字').fill('全平模擬盤');
      await click('確認全平模擬盤');
      const message = await page.getByRole('status').innerText();
      assert.match(message, scenario === 'flat' ? /部位已平/ : /平倉待確認/);
    }
  } finally {
    await browser.close();
  }
});
