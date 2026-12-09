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
  return store;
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

test('allocation-style ships 5 presets (3 main + 2 hybrids) with chronograph default', async () => {
  const mod = await server.ssrLoadModule('/src/v2/lib/allocation-style.ts');
  assert.equal(mod.ALLOCATION_STYLE_PRESETS.length, 5);
  assert.deepEqual(mod.DEFAULT_ALLOCATION_STYLE, {
    ringStyle: 'chrono',
    listStyle: 'clean',
    idleMode: 'inline',
    summaryBand: 'none',
  });
  assert.equal(mod.matchAllocationPreset(mod.DEFAULT_ALLOCATION_STYLE), 'chronograph');
  assert.equal(mod.describeAllocationStyle(mod.DEFAULT_ALLOCATION_STYLE), '瑞士精密錶盤');

  for (const preset of mod.ALLOCATION_STYLE_PRESETS) {
    const cfg = mod.getAllocationPresetConfig(preset.id);
    assert.equal(mod.matchAllocationPreset(cfg), preset.id);
    assert.equal(mod.describeAllocationStyle(cfg), preset.name);
  }
});

test('allocation-style persists custom hybrid mixes and sanitizes corrupted storage', async () => {
  const store = installMockBrowser();
  const mod = await server.ssrLoadModule('/src/v2/lib/allocation-style.ts');

  const customMix = {
    ringStyle: 'dual',
    listStyle: 'hairline',
    idleMode: 'tray',
    summaryBand: 'top',
  };
  assert.equal(mod.matchAllocationPreset(customMix), null);
  assert.equal(mod.describeAllocationStyle(customMix), '自訂混搭');

  mod.saveAllocationStyle(customMix);
  assert.deepEqual(mod.loadAllocationStyle(), customMix);

  // 模擬損壞 JSON 與非法欄位值回退為安全預設
  store.set(mod.ALLOCATION_STYLE_STORAGE_KEY, '{broken json');
  assert.deepEqual(mod.loadAllocationStyle(), mod.DEFAULT_ALLOCATION_STYLE);

  store.set(
    mod.ALLOCATION_STYLE_STORAGE_KEY,
    JSON.stringify({ ringStyle: 'invalid', listStyle: 'micro', idleMode: 'tray', summaryBand: 'bogus' })
  );
  assert.deepEqual(mod.loadAllocationStyle(), {
    ringStyle: 'chrono',
    listStyle: 'micro',
    idleMode: 'tray',
    summaryBand: 'none',
  });
});

test('V2AllocationCard and AllocationStylePopover uphold Swiss Noir craft rules', async () => {
  const cardSrc = await fs.readFile(
    path.join(frontend, 'src/v2/components/cards/V2AllocationCard.tsx'),
    'utf8'
  );
  const popSrc = await fs.readFile(
    path.join(frontend, 'src/v2/components/cards/AllocationStylePopover.tsx'),
    'utf8'
  );
  const panelSrc = await fs.readFile(
    path.join(frontend, 'src/v2/components/cards/AllocationStylePanel.tsx'),
    'utf8'
  );

  // 取消舊版霓虹發光色點與圓心醜灰膠囊
  assert.ok(!cardSrc.includes('0 0 8px'), 'must remove neon halo boxShadow on dots');
  assert.ok(!cardSrc.includes('切換圓餅中心單位'), 'must remove old tiny %·x·$ pill inside donut');

  // 區分運行中空倉與已停用，並支援三種圓環與四軸自由混搭
  assert.ok(cardSrc.includes('待機空倉'), 'must distinguish running idle bots');
  assert.ok(cardSrc.includes('已停用'), 'must distinguish stopped bots');
  assert.ok(cardSrc.includes('v2-allocation-idle-tray'), 'must support active/idle split tray');
  assert.ok(cardSrc.includes('v2-allocation-top-band'), 'must support top KPI summary band');
  assert.ok(cardSrc.includes('v2-allocation-footer-band'), 'must support footer risk strip');

  // 樣式選擇器採按需 lazy 載入＋Portal 掛載，防首屏膨脹與卡片裁切
  assert.ok(popSrc.includes('lazy(() => import("./AllocationStylePanel"))'), 'style panel must lazy-load on click');
  assert.ok(popSrc.includes('v2-allocation-style-trigger'), 'must expose style trigger testid');
  assert.ok(panelSrc.includes('createPortal'), 'style panel must render in a Portal to avoid card clipping');
  assert.ok(panelSrc.includes('v2-allocation-style-popover'), 'must expose style popover testid');

  // 分頁順序為「幣種 → Bot → 多空」，預設進入幣種且不再出現冗長「Bot 交易員」
  assert.ok(!cardSrc.includes('Bot 交易員'), 'tab label must be concise "Bot" instead of "Bot 交易員"');
  assert.ok(cardSrc.includes('useState<Dimension>("coin")'), 'default tab must follow first tab "coin"');
  const coinIdx = cardSrc.indexOf('{ id: "coin", label: "幣種" }');
  const botIdx = cardSrc.indexOf('{ id: "bot", label: "Bot" }');
  const dirIdx = cardSrc.indexOf('{ id: "direction", label: "多空" }');
  assert.ok(coinIdx > 0 && botIdx > coinIdx && dirIdx > botIdx, 'tabs must be ordered coin -> bot -> direction');

  // 幣種與模擬色盤第一順位不用突兀紫色，且依排序後名次配色
  assert.ok(!cardSrc.includes('#9E8CE8'), 'SWISS_PALETTE must not assign jarring bright purple');
  const paletteMatch = cardSrc.match(/const SWISS_PALETTE = \[\s*"([^"]+)"/);
  assert.equal(paletteMatch?.[1], '#C8A96E', 'first slice color must lead with warm champagne gold');
  const sortIdx = cardSrc.indexOf('.sort((a, b) => b.value - a.value)');
  const rankColorIdx = cardSrc.indexOf('SWISS_PALETTE[rank % SWISS_PALETTE.length]');
  assert.ok(sortIdx > 0 && rankColorIdx > sortIdx, 'coin slice colors must be assigned after descending sort');

  // 圓心切換按鈕必須是等寬高正圓形，不可呈現突兀圓角方塊
  const hudBtnIdx = cardSrc.indexOf('data-testid="v2-allocation-hud-toggle"');
  const hudBtnChunk = cardSrc.slice(hudBtnIdx, hudBtnIdx + 420);
  assert.ok(hudBtnChunk.includes('rounded-full'), 'center HUD toggle button must be circular (rounded-full)');
  assert.ok(hudBtnChunk.includes('width: hudCirclePx, height: hudCirclePx'), 'center HUD toggle button must lock equal width and height');
  assert.ok(!hudBtnChunk.includes('rounded-lg'), 'center HUD toggle button must not render as a rounded square');
});
