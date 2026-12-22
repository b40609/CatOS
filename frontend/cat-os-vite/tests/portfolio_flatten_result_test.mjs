// 2026-12-22：全平 API 沒平乾淨時仍回 HTTP 200（flatten.ok=false）。介面不能因此顯示「已平倉」。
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
  assert.equal(describeFlattenResult({ ok: true, halt_reason: null, remaining_positions: {} }).ok, true);
  for (const missing of [undefined, null, {}]) assert.equal(describeFlattenResult(missing).ok, false);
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

test('預設檔位名稱對得上倍率，沒有把 1.0x 顯示成 3.0x', async () => {
  const { portfolioPresetName } = await load();
  assert.match(portfolioPresetName('demo_first_1x'), /1\.0x/);
  assert.match(portfolioPresetName('demo_step_1_5x'), /1\.5x/);
  assert.match(portfolioPresetName('recommended'), /3\.0x/);
  assert.equal(portfolioPresetName('something_else'), '自訂配置');
});
