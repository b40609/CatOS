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

test('top bar hosts settings gear and red count badge while sidebar removes duplicate settings entry', async () => {
  const shellSrc = await fs.readFile(path.join(frontend, 'src/v2/components/V2Shell.tsx'), 'utf8');
  const sidebarSrc = await fs.readFile(path.join(frontend, 'src/v2/components/V2Sidebar.tsx'), 'utf8');
  const settingsSrc = await fs.readFile(path.join(frontend, 'src/v2/components/SystemSettingsContent.tsx'), 'utf8');
  const notifSrc = await fs.readFile(path.join(frontend, 'src/v2/components/V2NotificationCenter.tsx'), 'utf8');

  assert.ok(!shellSrc.includes('data-appearance-trigger'), 'top bar must not render standalone appearance trigger');
  assert.ok(shellSrc.includes('data-layout-trigger'), 'top bar must host unified icon-only layout trigger');
  assert.ok(shellSrc.includes('data-settings-trigger'), 'top bar must host the desktop settings gear trigger');
  assert.ok(!shellSrc.includes('<span>{isZh ? "版面" : "Layout"}</span>'), 'layout trigger must be icon-only without redundant text label');
  assert.ok(shellSrc.includes('<LayoutGrid className="size-[18px]" strokeWidth={1.75} />'), 'layout icon must match 18px 1.75 stroke weight');
  assert.ok(shellSrc.includes('<Settings className="size-[18px]" strokeWidth={1.75} />'), 'settings icon must match 18px 1.75 stroke weight');
  assert.ok(shellSrc.includes('<Bell className="size-[18px]" strokeWidth={1.75} />'), 'bell icon must match 18px 1.75 stroke weight');
  assert.ok(shellSrc.includes('useNotificationAlertBadge'), 'bell badge must consume unified real alert badge');
  assert.ok(shellSrc.includes('data-testid="notif-alert-badge"'), 'bell must support high-contrast numeric counter badge');
  assert.ok(shellSrc.includes('h-[14px] min-w-[14px]'), 'numeric badge must use compact 14px mini corner pill so it never covers the bell icon');
  assert.ok(shellSrc.includes('background: "var(--bad)"'), 'numeric alert badge must use fixed --bad red independent of tw/intl PnL colors');
  assert.ok(!sidebarSrc.includes('key: "__settings__"'), 'sidebar must not duplicate the top-right settings center entry');
  assert.ok(settingsSrc.includes('data-testid="notif-badge-scope-group"'), 'settings center ops tab must expose badge scope selector');
  assert.ok(notifSrc.includes('data-testid="notif-badge-settings-btn"'), 'notification center must offer quick shortcut to badge settings');
});

test('notificationBadgeScope defaults to critical, persists changes, and drives tiered badge display', async () => {
  globalThis.localStorage.clear();
  server.moduleGraph.invalidateAll();
  const wsMod = await server.ssrLoadModule('/src/v2/store/v2WorkspaceStore.ts');
  const badgeMod = await server.ssrLoadModule('/src/v2/hooks/useNotificationAlertBadge.ts');

  const store = wsMod.useV2WorkspaceStore;
  assert.equal(store.getState().notificationBadgeScope, 'critical', 'default badge scope must be critical-only');

  store.getState().setNotificationBadgeScope('alerts');
  assert.equal(store.getState().notificationBadgeScope, 'alerts');
  assert.equal(globalThis.localStorage.getItem('catos_v2_notif_badge_scope_v1'), 'alerts');

  store.getState().setNotificationBadgeScope('all');
  assert.equal(globalThis.localStorage.getItem('catos_v2_notif_badge_scope_v1'), 'all');

  // Re-evaluate store after invalid localStorage payload: must safely fall back to critical
  globalThis.localStorage.setItem('catos_v2_notif_badge_scope_v1', 'unknown-mode');
  server.moduleGraph.invalidateAll();
  const wsModReloaded = await server.ssrLoadModule('/src/v2/store/v2WorkspaceStore.ts');
  assert.equal(wsModReloaded.useV2WorkspaceStore.getState().notificationBadgeScope, 'critical');

  // Critical-only (default): critical -> numeric count, warning-only -> quiet dot, intel-only -> none
  assert.deepEqual(
    badgeMod.computeNotificationBadgeDisplay({ criticalCount: 0, warnCount: 0, intelCardCount: 45 }, 'critical'),
    { mode: 'none', count: 0, label: '', tone: 'info' },
  );
  assert.deepEqual(
    badgeMod.computeNotificationBadgeDisplay({ criticalCount: 0, warnCount: 3, intelCardCount: 45 }, 'critical'),
    { mode: 'dot', count: 3, label: '', tone: 'warn' },
  );
  assert.deepEqual(
    badgeMod.computeNotificationBadgeDisplay({ criticalCount: 2, warnCount: 3, intelCardCount: 45 }, 'critical'),
    { mode: 'count', count: 2, label: '2', tone: 'critical' },
  );
  assert.deepEqual(
    badgeMod.computeNotificationBadgeDisplay({ criticalCount: 120, warnCount: 0, intelCardCount: 0 }, 'critical'),
    { mode: 'count', count: 120, label: '99+', tone: 'critical' },
  );

  // Alerts (critical + warn)
  assert.deepEqual(
    badgeMod.computeNotificationBadgeDisplay({ criticalCount: 0, warnCount: 4, intelCardCount: 45 }, 'alerts'),
    { mode: 'count', count: 4, label: '4', tone: 'warn' },
  );
  assert.deepEqual(
    badgeMod.computeNotificationBadgeDisplay({ criticalCount: 1, warnCount: 4, intelCardCount: 45 }, 'alerts'),
    { mode: 'count', count: 5, label: '5', tone: 'critical' },
  );

  // All (critical + warn + open intel cards)
  assert.deepEqual(
    badgeMod.computeNotificationBadgeDisplay({ criticalCount: 0, warnCount: 0, intelCardCount: 9 }, 'all'),
    { mode: 'count', count: 9, label: '9', tone: 'info' },
  );
  assert.deepEqual(
    badgeMod.computeNotificationBadgeDisplay({ criticalCount: 1, warnCount: 2, intelCardCount: 105 }, 'all'),
    { mode: 'count', count: 108, label: '99+', tone: 'critical' },
  );

  // Verify lightweight countSystemAlerts stays strictly in parity with buildSystemAlerts
  const alertsMod = await server.ssrLoadModule('/src/v2/hooks/systemAlerts.ts');
  const sampleState = {
    instances: {
      kill_switch_engaged: true,
      disaster_latched: true,
      disaster_daily_loss_pct: 20,
      spot_permission_missing: true,
      scheduler: { thread_alive: false },
      instances: [{ strategy_id: 's1', label: 'S1', state: 'running', last_run: { ok: false, error: 'timeout' } }],
    },
    demoBot: {
      current: { state: 'running', unprotected: true, stale: true, run_id: 'abcdef123456' },
      watch: { guardian: { findings: [{ problem: 'gap', message: 'bar gap' }] } },
    },
    opsStatus: {
      status: 'ok',
      data: {
        soak_guard: {
          attestations: { exists: true, chain_ok: false, errors: ['broken'] },
          last_check: { available: true, problems: ['stale'] },
          dev_pause: { active: true, reason: 'maint' },
        },
      },
    },
    restartRequired: true,
    intelCards: null,
    intelStatus: null,
    lastUpdated: null,
  };
  const built = alertsMod.buildSystemAlerts({ engaged: true }, { status: 'error', detail: 'down' }, sampleState);
  const counted = badgeMod.countSystemAlerts({ engaged: true }, { status: 'error', detail: 'down' }, sampleState);
  assert.equal(counted.criticalCount, built.filter((a) => a.severity === 'critical').length);
  assert.equal(counted.warnCount, built.filter((a) => a.severity === 'warn').length);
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

test('TabCount enforces Option 1 muted tabular numeral states and hideZero semantics', async () => {
  const mod = await server.ssrLoadModule('/src/v2/components/TabCount.tsx');

  assert.deepEqual(mod.resolveTabCountState({ value: undefined }), { visible: false, text: '', state: 'idle' });
  assert.deepEqual(mod.resolveTabCountState({ value: null }), { visible: false, text: '', state: 'idle' });
  assert.deepEqual(mod.resolveTabCountState({ value: '' }), { visible: false, text: '', state: 'idle' });
  assert.deepEqual(mod.resolveTabCountState({ value: Number.NaN }), { visible: false, text: '', state: 'idle' });

  // Alert/notification tabs hide 0; list tabs keep dimmed 0
  assert.deepEqual(mod.resolveTabCountState({ value: 0, hideZero: true }), { visible: false, text: '', state: 'idle' });
  assert.deepEqual(mod.resolveTabCountState({ value: 0, hideZero: false }), { visible: true, text: '0', state: 'zero' });
  assert.deepEqual(mod.resolveTabCountState({ value: 0, active: true, tone: 'critical' }), { visible: true, text: '0', state: 'zero' });

  // Non-zero neutral counts step down below tab label regardless of active state
  assert.deepEqual(mod.resolveTabCountState({ value: 24, active: false }), { visible: true, text: '24', state: 'idle' });
  assert.deepEqual(mod.resolveTabCountState({ value: 24, active: true }), { visible: true, text: '24', state: 'active' });
  assert.deepEqual(mod.resolveTabCountState({ value: '4/6', active: true }), { visible: true, text: '4/6', state: 'active' });

  // Semantic accents reserved strictly for non-zero alerts/warnings
  assert.deepEqual(mod.resolveTabCountState({ value: 6, tone: 'alert' }), { visible: true, text: '6', state: 'warn' });
  assert.deepEqual(mod.resolveTabCountState({ value: 2, tone: 'critical' }), { visible: true, text: '2', state: 'critical' });
});

test('all frontend tab and filter counters unify on TabCount without legacy parentheses or gold boxes', async () => {
  const filesToCheck = [
    'src/v2/components/V2NotificationCenter.tsx',
    'src/components/catos/card-header-tabs.tsx',
    'src/v2/components/cards/V2StrategiesCard.tsx',
    'src/v2/components/intel/IntelRadarSection.tsx',
    'src/v2/components/intel/IntelCardsProofSection.tsx',
    'src/v2/components/cards/CompareSymbolPicker.tsx',
    'src/components/catos/cat-subtabs.tsx',
    'src/components/catos/instance-widgets.tsx',
    'src/components/catos/v0-bot-table.tsx',
    'src/components/catos/activity-panel.tsx',
    'src/components/catos/widget-gallery-drawer.tsx',
    'src/pages/strategies.tsx',
    'src/pages/logs.tsx',
  ];
  for (const rel of filesToCheck) {
    const src = await fs.readFile(path.join(frontend, rel), 'utf8');
    assert.ok(src.includes('<TabCount'), `${rel} must render tab/filter counters via unified <TabCount>`);
  }

  const segmentedPages = [
    'src/v2/pages/V2PerformancePage.tsx',
    'src/v2/pages/V2IntelEnginePage.tsx',
    'src/v2/components/intel/IntelRadarSection.tsx',
    'src/v2/components/intel/IntelCardsProofSection.tsx',
    'src/v2/components/intel/IntelOptionsLabSection.tsx',
    'src/v2/components/intel/IntelOnchainMicroSection.tsx',
    'src/components/catos/live-intel-panels.tsx',
    'src/components/catos/backtest-underwater-chart.tsx',
    'src/pages/strategies.tsx',
    'src/pages/risk.tsx',
    'src/pages/intel-hub.tsx',
    'src/pages/logs.tsx',
    'src/pages/radar.tsx',
    'src/pages/pro-chart.tsx',
    'src/pages/ai-lab.tsx',
    'src/pages/research-lab.tsx',
  ];
  for (const rel of segmentedPages) {
    const src = await fs.readFile(path.join(frontend, rel), 'utf8');
    assert.ok(src.includes('v2-seg') && src.includes('v2-seg-btn'), `${rel} must unify tab/filter switches on .v2-seg / .v2-seg-btn`);
  }

  const strategiesCardSrc = await fs.readFile(path.join(frontend, 'src/v2/components/cards/V2StrategiesCard.tsx'), 'utf8');
  assert.ok(!strategiesCardSrc.includes('Bot (${'), 'V2StrategiesCard must not use parenthesized Bot (N)');
  assert.ok(!strategiesCardSrc.includes('委託 (${'), 'V2StrategiesCard must not use parenthesized 委託 (N)');

  const radarSrc = await fs.readFile(path.join(frontend, 'src/v2/components/intel/IntelRadarSection.tsx'), 'utf8');
  assert.ok(!radarSrc.includes('SMF 評分矩陣 (${'), 'IntelRadarSection must not use parenthesized tab counters');

  const notifSrc = await fs.readFile(path.join(frontend, 'src/v2/components/V2NotificationCenter.tsx'), 'utf8');
  assert.ok(!notifSrc.includes('var(--v2-accent-soft)"\n                    color: item.danger'), 'V2NotificationCenter must not use gold pill boxes for routine tab counts');

  const subtabsSrc = await fs.readFile(path.join(frontend, 'src/components/catos/cat-subtabs.tsx'), 'utf8');
  assert.ok(!subtabsSrc.includes('`${item.label}(${item.count})`'), 'CatSubTabs must not wrap counts in parentheses');
});

test('PageHead unifies legacy subpages on clean v2 header without pseudo-terminal eyebrows and V2EquityCard lazy-splits heavy popovers', async () => {
  const shellSrc = await fs.readFile(path.join(frontend, 'src/components/catos/shell.tsx'), 'utf8');
  const pageHeadBlock = shellSrc.slice(shellSrc.indexOf('export function PageHead'));
  assert.ok(pageHeadBlock.includes('data-testid="catos-page-head"'), 'PageHead should mark unified v2 header');
  assert.ok(!pageHeadBlock.includes('{code}'), 'PageHead must not render legacy pseudo-terminal uppercase eyebrow pill');

  const equitySrc = await fs.readFile(path.join(frontend, 'src/v2/components/cards/V2EquityCard.tsx'), 'utf8');
  assert.ok(!equitySrc.includes('from "./ChartLayersPopover"'), 'V2EquityCard must lazy-load ChartLayersPopover via ChartLayersTrigger');
  assert.ok(!equitySrc.includes('from "./CompareSymbolPicker"'), 'V2EquityCard must import palette helpers from overlay-palette instead of CompareSymbolPicker');
});
