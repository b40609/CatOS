// 2026-12-25：新手防卡關、資料來源標示、平實風險說明與移除誇大文案回歸測試。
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

test('steady 檔位名稱不再使用「穩健複利」且保留 2.0x', async () => {
  const { portfolioPresetName } = await server.ssrLoadModule('/src/lib/portfolio-text.ts');
  const label = portfolioPresetName('steady');
  assert.doesNotMatch(label, /穩健複利/);
  assert.match(label, /2\.0x/);
});

test('風險說明模組提供兩行平實警語並指向 docs/risk-disclosure.md，且附補資料完整指令', async () => {
  const mod = await server.ssrLoadModule('/src/lib/builder-code.ts');
  assert.ok(Array.isArray(mod.RISK_DISCLOSURE_LINES), 'RISK_DISCLOSURE_LINES must be an array');
  assert.equal(mod.RISK_DISCLOSURE_LINES.length, 2, 'RISK_DISCLOSURE_LINES should have 2 concise lines');
  assert.match(mod.RISK_DISCLOSURE_URL, /docs\/risk-disclosure\.md/);
  assert.match(mod.RISK_DISCLOSURE_LINES.join(' '), /不保證獲利/);
  assert.match(mod.RISK_DISCLOSURE_LINES.join(' '), /模擬盤/);
  assert.match(mod.FETCH_MULTI_RESEARCH_CMD, /tools\\fetch_okx_multi_research\.py/);
  assert.match(mod.FETCH_MULTI_RESEARCH_CMD, /--days 1825/);
});

test('啟動策略對話框、部署抽屜與設定頁都引入風險說明與 docs/risk-disclosure.md 連結', async () => {
  const files = [
    'src/components/catos/instance-dialogs.tsx',
    'src/components/catos/demo-deploy-drawer.tsx',
    'src/v2/components/SystemSettingsContent.tsx',
  ];
  for (const rel of files) {
    const src = await fs.readFile(path.join(frontend, rel), 'utf8');
    assert.ok(src.includes('RISK_DISCLOSURE_LINES'), `${rel} missing RISK_DISCLOSURE_LINES`);
    assert.ok(src.includes('RISK_DISCLOSURE_URL'), `${rel} missing RISK_DISCLOSURE_URL`);
    assert.ok(src.includes('docs/risk-disclosure.md'), `${rel} missing docs/risk-disclosure.md label`);
  }
});

test('回測與優化面板移除寫死的真實資金費與誇大文案，並顯示實際資料來源與補資料指令', async () => {
  const panels = await fs.readFile(
    path.join(frontend, 'src/components/catos/core-portfolio-panels.tsx'),
    'utf8',
  );
  for (const forbidden of [
    '真實資金費資料',
    '不會自動調倉',
    '4.92 年真實數據驗證',
    '4.92 年 OKX 真實歷史驗證',
    '四大實證策略',
  ]) {
    assert.ok(!panels.includes(forbidden), `core-portfolio-panels.tsx still contains "${forbidden}"`);
  }
  assert.ok(panels.includes('data_source_label'), 'must display actual data_source_label');
  assert.ok(panels.includes('synthetic_fallback'), 'must check synthetic_fallback to show fetch-data hint');
  assert.ok(panels.includes('FETCH_MULTI_RESEARCH_CMD'), 'must render FETCH_MULTI_RESEARCH_CMD');
});
