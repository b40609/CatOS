import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

const frontend = fileURLToPath(new URL('..', import.meta.url));
let server;

function createMockRoot() {
  const props = new Map();
  const attrs = new Map();
  const classSet = new Set();
  return {
    props,
    attrs,
    classSet,
    style: {
      setProperty(k, v) { props.set(k, String(v)); },
      removeProperty(k) { props.delete(k); },
      getPropertyValue(k) { return props.get(k) ?? ''; },
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.get(k) ?? null; },
    classList: {
      add(...xs) { xs.forEach((x) => classSet.add(x)); },
      remove(...xs) { xs.forEach((x) => classSet.delete(x)); },
      contains(x) { return classSet.has(x); },
      toggle(x, force) {
        if (force === undefined) {
          if (classSet.has(x)) classSet.delete(x);
          else classSet.add(x);
        } else if (force) {
          classSet.add(x);
        } else {
          classSet.delete(x);
        }
      },
    },
  };
}

function createMemoryStorage() {
  const map = new Map();
  return {
    getItem(k) { return map.has(k) ? map.get(k) : null; },
    setItem(k, v) { map.set(k, String(v)); },
    removeItem(k) { map.delete(k); },
    clear() { map.clear(); },
  };
}

function installBrowser({ v2Flag = true } = {}) {
  const ls = createMemoryStorage();
  const root = createMockRoot();
  const body = createMockRoot();
  if (v2Flag) body.classList.add('v2-body');
  globalThis.localStorage = ls;
  globalThis.window = {
    __CATOS_V2__: v2Flag,
    localStorage: ls,
    innerWidth: 1440,
    innerHeight: 900,
    matchMedia: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }),
    addEventListener() {},
    removeEventListener() {},
  };
  globalThis.document = {
    documentElement: root,
    body,
    querySelectorAll: () => [],
  };
  return { root, body, ls };
}

before(async () => {
  installBrowser({ v2Flag: true });
  server = await createServer({
    root: frontend,
    server: { middlewareMode: true, ws: false },
    appType: 'custom',
    optimizeDeps: { noDiscovery: true, entries: [] },
    logLevel: 'silent',
  });
});

after(async () => {
  await server?.close();
  delete globalThis.window;
  delete globalThis.document;
  delete globalThis.localStorage;
});

async function collectSourceFiles(dir) {
  const out = [];
  for (const ent of await fs.readdir(dir, { withFileTypes: true })) {
    const full = path.join(dir, ent.name);
    if (ent.isDirectory()) out.push(...(await collectSourceFiles(full)));
    else if (/\.(ts|tsx)$/.test(ent.name)) out.push(full);
  }
  return out;
}

test('舊版 personalOsStore.ts 已移除且 src/ 零殘留引用，resolveV2ChartPalette 正確驅動圖表色票', async () => {
  await assert.rejects(
    fs.access(path.join(frontend, 'src/state/personalOsStore.ts')),
    'src/state/personalOsStore.ts 應已移除',
  );
  const srcFiles = await collectSourceFiles(path.join(frontend, 'src'));
  for (const f of srcFiles) {
    const text = await fs.readFile(f, 'utf8');
    assert.doesNotMatch(text, /\b(personalOsStore|usePersonalOs)\b/, `${path.relative(frontend, f)} 不得再引用舊 personalOsStore`);
  }

  installBrowser({ v2Flag: true });
  server.moduleGraph.invalidateAll();
  const theme = await server.ssrLoadModule('/src/v2/store/v2ThemeStore.ts');
  const intl = theme.resolveV2ChartPalette(theme.SWISS_NOIR_DEFAULT);
  assert.equal(intl.bgHex, '#000000');
  assert.equal(intl.upHex, '#24C98B');
  assert.equal(intl.downHex, '#F05A67');
  assert.equal(intl.accentHex, theme.hslToHex(39, 52, 64));
  assert.equal(intl.accentInk, '#0A0907');

  const tw = theme.resolveV2ChartPalette({
    ...theme.SWISS_NOIR_DEFAULT,
    colorConvention: 'tw',
    accentHue: 159,
    accentSat: 50,
    accentLight: 47,
  });
  assert.equal(tw.upHex, '#F05A67', '台股模式圖表上漲色應反轉為紅');
  assert.equal(tw.downHex, '#24C98B', '台股模式圖表下跌色應反轉為綠');
  assert.equal(tw.accentHex, theme.hslToHex(159, 50, 47));
  assert.equal(tw.accentInk, '#F5F7FA', '深輔色時前景字應自動切亮白');
});

test('V2CardHeader 渲染統一憲法規格：44px/36px、無硬底線、h3 text-t4 min-w-[4.5em] 與 solo 標記', async () => {
  installBrowser({ v2Flag: true });
  const { V2CardHeader } = await server.ssrLoadModule('/src/v2/components/cards/V2CardShell.tsx');

  const htmlDefault = renderToStaticMarkup(
    React.createElement(V2CardHeader, {
      title: '帳戶權益',
      subtitle: '即時估值',
      right: React.createElement('button', { type: 'button' }, '切換'),
    })
  );
  assert.match(htmlDefault, /<h3[^>]*class="[^"]*text-t4[^"]*min-w-\[4\.5em\][^"]*"/, '主標必為 h3 text-t4 並帶防蒸發最小寬');
  assert.match(htmlDefault, /h-\[44px\]/, '標準標頭高度必為 44px');
  assert.match(htmlDefault, /px-5/, '標準標頭水平內距必為 px-5');
  assert.match(htmlDefault, /data-card-subbar="true"/, '必帶 data-card-subbar 支援 3A 頁籤折疊');
  assert.doesNotMatch(htmlDefault, /border-b/, '標頭依 Q1=A 不得帶硬底線');

  const htmlSoloCompact = renderToStaticMarkup(
    React.createElement(V2CardHeader, {
      title: '帳戶風控系統',
      compact: true,
      solo: true,
    })
  );
  assert.match(htmlSoloCompact, /h-\[36px\]/, '緊湊標頭高度必為 36px');
  assert.match(htmlSoloCompact, /data-card-header-solo="true"/, '無右側工具列之標頭必帶 data-card-header-solo');
});

test('useV2WorkspaceStore.privacyMasked 支援跨卡同步切換', async () => {
  installBrowser({ v2Flag: true });
  server.moduleGraph.invalidateAll();
  const ws = await server.ssrLoadModule('/src/v2/store/v2WorkspaceStore.ts');
  assert.equal(ws.useV2WorkspaceStore.getState().privacyMasked, false);
  ws.useV2WorkspaceStore.getState().togglePrivacyMasked();
  assert.equal(ws.useV2WorkspaceStore.getState().privacyMasked, true);
  ws.useV2WorkspaceStore.getState().setPrivacyMasked(false);
  assert.equal(ws.useV2WorkspaceStore.getState().privacyMasked, false);
});

test('雙軌語意色：台股紅漲綠跌互換 --v2-up/--v2-down，但 ModeCapsule 實盤硬鎖恆走 --bad/--bad-soft', async () => {
  const { root } = installBrowser({ v2Flag: true });
  server.moduleGraph.invalidateAll();
  const theme = await server.ssrLoadModule('/src/v2/store/v2ThemeStore.ts');
  theme.applyV2ThemeToDom({ ...theme.SWISS_NOIR_DEFAULT, colorConvention: 'tw' });
  assert.equal(root.style.getPropertyValue('--v2-up'), '#F05A67', '台股模式上漲應為紅');
  assert.equal(root.style.getPropertyValue('--v2-down'), '#24C98B', '台股模式下跌應為綠');

  const capsuleSrc = await fs.readFile(path.join(frontend, 'src/v2/components/ModeCapsule.tsx'), 'utf8');
  assert.match(capsuleSrc, /var\(--bad-soft\)/, '實盤硬鎖滑塊背景必用固定 --bad-soft');
  assert.match(capsuleSrc, /var\(--bad\)/, '實盤硬鎖文字必用固定 --bad');
  assert.doesNotMatch(capsuleSrc, /isLive\s*\?\s*"var\(--v2-down/, '實盤硬鎖不得使用隨台股反轉的 --v2-down');

  const hardcodedPalette = /\b(?:text|bg|border)-(?:rose|emerald|amber)-[0-9]/;
  const liveSrc = await fs.readFile(path.join(frontend, 'src/pages/live.tsx'), 'utf8');
  assert.doesNotMatch(liveSrc, hardcodedPalette, 'live.tsx 不得殘留寫死 rose/emerald/amber 色票');
  assert.doesNotMatch(liveSrc, /\b(?:text|bg|border)-(?:up|down)\b/, 'live.tsx 實盤安全檢核恆走固定 ok/bad/warn，不得用隨台股反轉的 up/down');

  const radarSrc = await fs.readFile(path.join(frontend, 'src/pages/radar.tsx'), 'utf8');
  assert.doesNotMatch(radarSrc, hardcodedPalette, 'radar.tsx 不得殘留寫死 rose/emerald/amber 色票');

  const proChartSrc = await fs.readFile(path.join(frontend, 'src/pages/pro-chart.tsx'), 'utf8');
  assert.doesNotMatch(proChartSrc, hardcodedPalette, 'pro-chart.tsx 不得殘留寫死 rose/emerald/amber 色票');
});

test('v2.css 完整定義 6 階字級與 --ok-soft/--bad-soft，且全站無殘留亮紫與幽靈 text-t6', async () => {
  const v2Css = await fs.readFile(path.join(frontend, 'src/v2/v2.css'), 'utf8');
  assert.match(v2Css, /--text-t5:\s*calc\(16px/, 'v2.css 必定義 --text-t5 (16px)');
  assert.match(v2Css, /--text-display:\s*calc\(24px/, 'v2.css 必定義 --text-display (24px)');
  assert.match(v2Css, /--ok-soft:/, 'v2.css 必定義固定健康底色 --ok-soft');
  assert.match(v2Css, /--bad-soft:/, 'v2.css 必定義固定異常底色 --bad-soft');

  const perfSrc = await fs.readFile(path.join(frontend, 'src/v2/pages/V2PerformancePage.tsx'), 'utf8');
  assert.doesNotMatch(perfSrc, /\btext-t6\b/, 'V2PerformancePage 不得殘留未定義 text-t6');

  const activitySrc = await fs.readFile(path.join(frontend, 'src/components/catos/portfolio-activity-card.tsx'), 'utf8');
  assert.doesNotMatch(activitySrc, /#c4b5fd/i, '事件日誌不得殘留亮紫 #c4b5fd');

  const incidentCss = await fs.readFile(path.join(frontend, 'src/styles/incident-feed.css'), 'utf8');
  assert.doesNotMatch(incidentCss, /#a78bfa/i, 'incident-feed.css 不得殘留亮紫 #a78bfa');

  const labSrc = await fs.readFile(path.join(frontend, 'src/pages/research-lab.tsx'), 'utf8');
  assert.doesNotMatch(labSrc, /#a855f7/i, 'research-lab 不得殘留亮紫 #a855f7');

  const drawerSrc = await fs.readFile(path.join(frontend, 'src/v2/components/PersonalizationDrawer.tsx'), 'utf8');
  const modalIdx = drawerSrc.indexOf('data-testid="settings-center-modal"');
  assert.ok(modalIdx > 0);
  const modalBackdropSlice = drawerSrc.slice(modalIdx, modalIdx + 450);
  assert.doesNotMatch(modalBackdropSlice, /onClick=\{\(\)\s*=>\s*setSettingsModalOpen\(false\)\}/, '置中設定中心 Modal 暗幕依 Q3=A 不得點暗幕誤關');
});
