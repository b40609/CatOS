import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';

const frontend = fileURLToPath(new URL('..', import.meta.url));
let server;

function installMockBrowser(initialEntries = {}) {
  const store = new Map(Object.entries(initialEntries));
  const styleProps = new Map();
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
  globalThis.document = {
    documentElement: {
      lang: 'zh-Hant',
      style: {
        setProperty(k, v) {
          styleProps.set(k, v);
        },
        getPropertyValue(k) {
          return styleProps.get(k) ?? '';
        },
      },
    },
  };
  return { store, styleProps };
}

function uninstallMockBrowser() {
  delete globalThis.window;
  delete globalThis.localStorage;
  delete globalThis.document;
}

async function freshThemeStoreModule() {
  server.moduleGraph.invalidateAll();
  return server.ssrLoadModule('/src/v2/store/v2ThemeStore.ts');
}

before(async () => {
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

test('SWISS_NOIR_DEFAULT ships A2 floating sidebar out of the box', async () => {
  const { store } = installMockBrowser();
  const mod = await freshThemeStoreModule();
  assert.equal(mod.SWISS_NOIR_DEFAULT.sidebarStyle, 'floating');
  assert.equal(mod.useV2ThemeStore.getState().config.sidebarStyle, 'floating');
  assert.equal(store.get('catos_v2_sidebar_default_a2_v1'), '1');
});

test('one-time migration upgrades legacy seamless default to A2 while preserving custom theme fields', async () => {
  const { store } = installMockBrowser({
    catos_v2_theme_cfg_v4_surface: JSON.stringify({
      sidebarStyle: 'seamless',
      accentHue: 206,
      fontScale: 110,
      wallpaper: 'silver-mist',
    }),
  });
  const mod = await freshThemeStoreModule();
  const cfg = mod.useV2ThemeStore.getState().config;
  assert.equal(cfg.sidebarStyle, 'floating');
  assert.equal(cfg.accentHue, 206);
  assert.equal(cfg.fontScale, 110);
  assert.equal(cfg.wallpaper, 'silver-mist');
  assert.equal(store.get('catos_v2_sidebar_default_a2_v1'), '1');
});

test('manual switch back to A1 seamless persists across reloads and builtin profile switches', async () => {
  const { store } = installMockBrowser();
  let mod = await freshThemeStoreModule();
  mod.useV2ThemeStore.getState().update({ sidebarStyle: 'seamless' });
  assert.equal(mod.useV2ThemeStore.getState().config.sidebarStyle, 'seamless');

  // 模擬重整後重新載入，仍維持使用者選的 A1
  mod = await freshThemeStoreModule();
  assert.equal(mod.useV2ThemeStore.getState().config.sidebarStyle, 'seamless');

  // 切換內建場景保留使用者的 A1 側欄選擇
  mod.useV2ThemeStore.getState().applyProfile('smoked-glass');
  assert.equal(mod.useV2ThemeStore.getState().config.sidebarStyle, 'seamless');
  assert.equal(mod.useV2ThemeStore.getState().config.material, 'acrylic');

  // 還原原廠預設回到 A2 浮島卡片
  mod.useV2ThemeStore.getState().resetDefault();
  assert.equal(mod.useV2ThemeStore.getState().config.sidebarStyle, 'floating');
  assert.equal(JSON.parse(store.get('catos_v2_theme_cfg_v4_surface')).sidebarStyle, 'floating');
});

test('AppearanceControls keeps both A2 floating (default) and A1 seamless options', async () => {
  const src = await fs.readFile(path.join(frontend, 'src/v2/components/AppearanceControls.tsx'), 'utf8');
  assert.ok(src.includes('id: "floating" as V2SidebarStyle'), 'must retain A2 floating option');
  assert.ok(src.includes('id: "seamless" as V2SidebarStyle'), 'must retain A1 seamless option');
  assert.ok(src.includes('isDefault: true'), 'must label A2 floating as default');
});

test('V2Sidebar defines explicit 4-side longhand borders so A2 floating never drops its right border', async () => {
  const src = await fs.readFile(path.join(frontend, 'src/v2/components/V2Sidebar.tsx'), 'utf8');
  assert.ok(src.includes('borderTop: isFloating'), 'must set explicit borderTop');
  assert.ok(src.includes('borderRight: isFloating'), 'must set explicit borderRight');
  assert.ok(src.includes('borderBottom: isFloating'), 'must set explicit borderBottom');
  assert.ok(src.includes('borderLeft: isFloating'), 'must set explicit borderLeft');
});

test('all surface materials emit opaque hex --v2-leaf-bg-solid so sticky headers never bleed through', async () => {
  const { styleProps } = installMockBrowser();
  const mod = await freshThemeStoreModule();
  const hexRe = /^#[0-9A-F]{6}$/;

  for (const profile of mod.BUILTIN_PROFILES) {
    mod.applyV2ThemeToDom(profile.theme);
    const solid = styleProps.get('--v2-leaf-bg-solid');
    assert.match(
      solid ?? '',
      hexRe,
      `${profile.id} (${profile.theme.material}) must produce opaque 6-digit hex --v2-leaf-bg-solid, got ${solid}`,
    );
  }

  // 超透冰晶（linear-gradient）與無框懸浮（低 alpha rgba）調高底色明度時也必須輸出實色 hex
  mod.applyV2ThemeToDom({
    ...mod.SWISS_NOIR_DEFAULT,
    material: 'acrylic',
    cardOpacity: 8,
    bgLightness: 8,
  });
  assert.ok(
    (styleProps.get('--v2-leaf-bg') ?? '').startsWith('linear-gradient('),
    'ultra-clear acrylic keeps gradient --v2-leaf-bg for card shell',
  );
  assert.match(styleProps.get('--v2-leaf-bg-solid') ?? '', hexRe);
  assert.notEqual(styleProps.get('--v2-leaf-bg-solid'), '#000000');

  mod.applyV2ThemeToDom({
    ...mod.SWISS_NOIR_DEFAULT,
    material: 'mica',
    cardElevation: 2,
    bgLightness: 6,
  });
  assert.ok(
    (styleProps.get('--v2-leaf-bg') ?? '').startsWith('rgba('),
    'mica keeps low-alpha rgba --v2-leaf-bg for card shell',
  );
  assert.match(styleProps.get('--v2-leaf-bg-solid') ?? '', hexRe);
});

test('event log sticky day header uses opaque .tl-day-header backed by --v2-leaf-bg-solid', async () => {
  const cardSrc = await fs.readFile(
    path.join(frontend, 'src/components/catos/portfolio-activity-card.tsx'),
    'utf8',
  );
  const feedCss = await fs.readFile(
    path.join(frontend, 'src/styles/incident-feed.css'),
    'utf8',
  );
  assert.ok(
    cardSrc.includes('tl-day-header sticky top-0'),
    'sticky day header must apply .tl-day-header opaque surface class',
  );
  assert.ok(
    !cardSrc.includes('bg-[color:var(--v2-leaf-bg'),
    'sticky day header must not mix potentially translucent/gradient --v2-leaf-bg',
  );
  assert.ok(
    !cardSrc.includes('backdrop-blur-xs'),
    'sticky day header must not rely on backdrop-blur over translucent background',
  );
  assert.ok(
    feedCss.includes('.tl-day-header') && feedCss.includes('var(--v2-leaf-bg-solid, var(--surface))'),
    'incident-feed.css must back .tl-day-header with --v2-leaf-bg-solid',
  );
  assert.ok(
    cardSrc.includes('tl-top-fade') && feedCss.includes('.tl-top-fade'),
    'event log must render smooth top scroll fade curtain below sticky day header',
  );
  assert.ok(
    cardSrc.includes('data-tl-group') && cardSrc.includes('syncScrollFades'),
    'scroll fade opacity must track active day group scroll depth without re-rendering',
  );
});
