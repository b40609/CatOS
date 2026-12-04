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

test('strategyArchetype classifies complementary example and builtin regimes', async () => {
  const mod = await server.ssrLoadModule('/src/lib/research-strategies.ts');
  const mk = (id, origin = 'folder') => ({
    id,
    version: 'v1',
    sha256: '0'.repeat(64),
    source: origin === 'folder' ? 'user_strategy_folder' : 'builtin',
    source_files: [],
    entry: 'Test',
    approval_state: 'research',
    name: id,
    parameters: {},
    warmup: { covers: 'period', below: 100 },
    origin,
  });

  assert.equal(mod.strategyArchetype(mk('donchian-breakout', 'builtin')).key, 'trend');
  assert.equal(mod.strategyArchetype(mk('core-tsmom-1d')).key, 'vol_harvest');
  assert.equal(mod.shortName('core-tsmom-1d'), '核心 BTC 日線動能');
  assert.equal(mod.paramLabel('slow_bars'), '長動能窗 (根數)');
  assert.equal(mod.strategyArchetype(mk('example-rsi-reversion')).key, 'mean_reversion');
  assert.equal(mod.strategyArchetype(mk('example-dual-thrust')).key, 'breakout');
  assert.equal(mod.strategyArchetype(mk('example-vol-rebalance')).key, 'vol_harvest');
  assert.equal(mod.strategyArchetype(mk('custom-alpha')).label, '自訂資料夾');
  assert.equal(mod.paramLabel('rsi_period'), 'RSI 計算窗');
  assert.equal(mod.paramLabel('k_bps'), '突破係數 (bps)');
});

test('filterResearchCatalog separates folder examples from builtin research', async () => {
  const mod = await server.ssrLoadModule('/src/lib/research-strategies.ts');
  const list = [
    { id: 'donchian-breakout', origin: 'builtin' },
    { id: 'example-sma-cross', origin: 'folder' },
    { id: 'example-rsi-reversion', origin: 'folder' },
  ];
  assert.equal(mod.filterResearchCatalog(list, 'all').length, 3);
  assert.deepEqual(
    mod.filterResearchCatalog(list, 'folder').map((x) => x.id),
    ['example-sma-cross', 'example-rsi-reversion'],
  );
  assert.deepEqual(
    mod.filterResearchCatalog(list, 'builtin').map((x) => x.id),
    ['donchian-breakout'],
  );
});

test('strategies page uses researchApi.getCatalog without forbidden double-hyphen or mock fallback', async () => {
  const src = await fs.readFile(path.join(frontend, 'src/pages/strategies.tsx'), 'utf8');
  assert.ok(src.includes('researchApi.getCatalog'), 'strategies.tsx should call researchApi.getCatalog');
  assert.ok(src.includes('研究目錄載入失敗'), 'strategies.tsx should surface catalog errors honestly');
  assert.ok(!src.includes('"--"'), 'strategies.tsx must not render double hyphen placeholder');
});
