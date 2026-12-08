import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';

const frontend = fileURLToPath(new URL('..', import.meta.url));
let server;

function installMockBrowser() {
  const store = new Map();
  globalThis.localStorage = {
    getItem(k) {
      return store.has(k) ? store.get(k) : null;
    },
    setItem(k, v) {
      store.set(k, String(v));
    },
    removeItem(k) {
      store.delete(k);
    },
    clear() {
      store.clear();
    },
  };
  globalThis.window = { localStorage: globalThis.localStorage };
}

function uninstallMockBrowser() {
  delete globalThis.window;
  delete globalThis.localStorage;
}

before(async () => {
  installMockBrowser();
  server = await createServer({
    root: frontend,
    server: { middlewareMode: true, ws: false },
    appType: 'custom',
    optimizeDeps: { noDiscovery: true, entries: [] },
  });
});

after(async () => {
  uninstallMockBrowser();
  await server?.close();
});

test('resolveSettingsTarget preserves backward compatibility and routes legacy keys cleanly', async () => {
  const mod = await server.ssrLoadModule('/src/v2/store/v2WorkspaceStore.ts');
  assert.deepEqual(mod.resolveSettingsTarget(undefined), { tab: 'connection' });
  assert.deepEqual(mod.resolveSettingsTarget('system'), { tab: 'connection' });
  assert.deepEqual(mod.resolveSettingsTarget('connection'), { tab: 'connection' });
  assert.deepEqual(mod.resolveSettingsTarget('risk'), { tab: 'risk' });
  assert.deepEqual(mod.resolveSettingsTarget('ops'), { tab: 'ops' });
  assert.deepEqual(mod.resolveSettingsTarget('mcp'), { tab: 'mcp' });
  assert.deepEqual(mod.resolveSettingsTarget('appearance'), { tab: 'appearance' });
  assert.deepEqual(mod.resolveSettingsTarget('color'), { tab: 'appearance', appearanceSubTab: 'color' });
  assert.deepEqual(mod.resolveSettingsTarget('surface'), { tab: 'appearance', appearanceSubTab: 'surface' });
  assert.deepEqual(mod.resolveSettingsTarget('type'), { tab: 'appearance', appearanceSubTab: 'type' });
  assert.deepEqual(mod.resolveSettingsTarget('profiles'), { tab: 'appearance', appearanceSubTab: 'profiles' });
});

test('useV2WorkspaceStore keeps overlays mutually exclusive and handles pendingStrategyTab', async () => {
  const mod = await server.ssrLoadModule('/src/v2/store/v2WorkspaceStore.ts');
  const store = mod.useV2WorkspaceStore;

  store.getState().setNotificationsOpen(true);
  assert.equal(store.getState().notificationsOpen, true);
  assert.equal(store.getState().settingsModalOpen, false);

  store.getState().openSettingsModal('color');
  assert.equal(store.getState().settingsModalOpen, true);
  assert.equal(store.getState().settingsTab, 'appearance');
  assert.equal(store.getState().appearanceSubTab, 'color');
  assert.equal(store.getState().notificationsOpen, false);

  store.getState().setPersonalizationOpen(true);
  assert.equal(store.getState().personalizationOpen, true);
  assert.equal(store.getState().settingsModalOpen, false);

  store.getState().setPendingStrategyTab('demo');
  assert.equal(store.getState().pendingStrategyTab, 'demo');
  store.getState().setPendingStrategyTab('portfolio');
  assert.equal(store.getState().pendingStrategyTab, 'catalog', 'legacy portfolio tab must normalize to catalog');
  store.getState().setPendingStrategyTab(null);
  assert.equal(store.getState().pendingStrategyTab, null);
});

test('top bar removes appearance sliders button and adds explicit layout label', async () => {
  const shellSrc = await fs.readFile(path.join(frontend, 'src/v2/components/V2Shell.tsx'), 'utf8');
  assert.ok(!shellSrc.includes('data-appearance-trigger'), 'top bar must not render standalone appearance trigger');
  assert.ok(shellSrc.includes('useNotificationAlertBadge'), 'bell badge must consume unified real alert badge');
  assert.ok(shellSrc.includes('版面'), 'overview layout trigger must include explicit text label');
});

test('notification center removes fake localStorage wallets and placeholder news tab', async () => {
  const notifSrc = await fs.readFile(path.join(frontend, 'src/v2/components/V2NotificationCenter.tsx'), 'utf8');
  assert.ok(!notifSrc.includes('catos_v2_watched_wallets'), 'must remove fake localStorage watched wallets');
  assert.ok(!notifSrc.includes('"/news"'), 'must remove placeholder /news link');
  assert.ok(notifSrc.includes('fetchIntelV2Cards'), 'must wire market anomalies tab to /api/intel-v2/cards');
  assert.ok(notifSrc.includes('fetchOpsStatus'), 'must consume /api/workspace/ops-status for system alerts');
});

test('AppearanceControls decouples visual theme from card layoutStore', async () => {
  const appearanceSrc = await fs.readFile(path.join(frontend, 'src/v2/components/AppearanceControls.tsx'), 'utf8');
  assert.ok(!appearanceSrc.includes('layoutStore'), 'AppearanceControls must not overwrite dashboard card layouts');
});

test('H1/H2: unconfirmed portfolio preset tab and misleading demo portfolio panel remain removed while risk panel stays mounted', async () => {
  const strategiesSrc = await fs.readFile(path.join(frontend, 'src/pages/strategies.tsx'), 'utf8');
  const demoBotSrc = await fs.readFile(path.join(frontend, 'src/pages/demo-bot.tsx'), 'utf8');
  const riskSrc = await fs.readFile(path.join(frontend, 'src/pages/risk.tsx'), 'utf8');
  assert.ok(!strategiesSrc.includes('CorePortfolioStrategySection'), 'strategies page must not mount unconfirmed CorePortfolioStrategySection');
  assert.ok(!demoBotSrc.includes('CorePortfolioDemoPanel'), 'demo-bot tab must not mount misleading CorePortfolioDemoPanel');
  assert.ok(riskSrc.includes('OkxDemoPortfolioRiskPanel'), 'risk page must mount OkxDemoPortfolioRiskPanel');
});
