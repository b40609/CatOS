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

test('allocation-style ships Plan A semantic defaults and locked three-axis skeleton', async () => {
  const mod = await server.ssrLoadModule('/src/v2/lib/allocation-style.ts');
  assert.deepEqual(mod.DEFAULT_DIMENSION_VIEWS, {
    coin: 'bullet',
    bot: 'dual',
    direction: 'diverging',
    matrix: 'matrix',
  });
  assert.deepEqual(mod.DEFAULT_ALLOCATION_STYLE, {
    views: {
      coin: 'bullet',
      bot: 'dual',
      direction: 'diverging',
      matrix: 'matrix',
    },
    dualVariant: 'target',
    listStyle: 'hairline',
    idleMode: 'tray',
    summaryBand: 'footer',
  });
  assert.equal(mod.isDefaultAllocationStyle(mod.DEFAULT_ALLOCATION_STYLE), true);
  assert.equal(mod.ALLOCATION_DUAL_OPTIONS.length, 3);
  assert.deepEqual(
    mod.ALLOCATION_DUAL_OPTIONS.map((o) => o.id),
    ['nested', 'target', 'bezel']
  );

  // 各分頁預設描述
  assert.equal(mod.describeActiveView(mod.DEFAULT_ALLOCATION_STYLE, 'coin'), '風控子彈列');
  assert.equal(mod.describeActiveView(mod.DEFAULT_ALLOCATION_STYLE, 'bot'), '目標×實倉雙環');
  assert.equal(mod.describeActiveView(mod.DEFAULT_ALLOCATION_STYLE, 'direction'), '雙向多空軸');
  assert.equal(mod.describeActiveView(mod.DEFAULT_ALLOCATION_STYLE, 'matrix'), '策略×幣種矩陣');
});

test('allocation-style persists per-tab views, dual variants, and sanitizes corrupted storage', async () => {
  const store = installMockBrowser();
  const mod = await server.ssrLoadModule('/src/v2/lib/allocation-style.ts');

  const customCfg = {
    views: {
      coin: 'treemap',
      bot: 'bullet',
      direction: 'dual',
      matrix: 'matrix',
    },
    dualVariant: 'nested',
    listStyle: 'hairline',
    idleMode: 'tray',
    summaryBand: 'top',
  };
  assert.equal(mod.isDefaultAllocationStyle(customCfg), false);
  assert.equal(mod.describeActiveView(customCfg, 'coin'), '權重×盈虧圖');
  assert.equal(mod.describeActiveView(customCfg, 'bot'), '額度子彈列');
  assert.equal(mod.describeActiveView(customCfg, 'direction'), '父子對齊雙環');

  mod.saveAllocationStyle(customCfg);
  assert.deepEqual(mod.loadAllocationStyle(), customCfg);

  // 模擬損壞 JSON 回退預設
  store.set(mod.ALLOCATION_STYLE_STORAGE_KEY, '{broken json');
  assert.deepEqual(mod.loadAllocationStyle(), mod.DEFAULT_ALLOCATION_STYLE);

  // 模擬跨分頁不合法視圖與非法軸值自動清洗
  store.set(
    mod.ALLOCATION_STYLE_STORAGE_KEY,
    JSON.stringify({
      views: { coin: 'diverging', bot: 'treemap', direction: 'bogus', matrix: 'bullet' },
      dualVariant: 'invalid',
      listStyle: 'micro',
      idleMode: 'inline',
      summaryBand: 'bogus',
    })
  );
  assert.deepEqual(mod.loadAllocationStyle(), {
    views: {
      coin: 'bullet',
      bot: 'treemap',
      direction: 'diverging',
      matrix: 'matrix',
    },
    dualVariant: 'target',
    listStyle: 'micro',
    idleMode: 'inline',
    summaryBand: 'footer',
  });
});

test('V2AllocationCard, AllocationChartViews and style popover uphold Swiss Noir institutional rules', async () => {
  const cardSrc = await fs.readFile(
    path.join(frontend, 'src/v2/components/cards/V2AllocationCard.tsx'),
    'utf8'
  );
  const viewsSrc = await fs.readFile(
    path.join(frontend, 'src/v2/components/cards/AllocationChartViews.tsx'),
    'utf8'
  );
  const secondarySrc = await fs.readFile(
    path.join(frontend, 'src/v2/components/cards/AllocationSecondaryViews.tsx'),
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
  assert.ok(!viewsSrc.includes('0 0 8px'), 'chart views must not use neon boxShadow');
  assert.ok(!secondarySrc.includes('0 0 8px'), 'secondary views must not use neon boxShadow');

  // 支援四大機構視圖與三軸定案骨架（非首屏預設視圖按需 lazy 拆分）
  assert.ok(viewsSrc.includes('v2-allocation-bullet'), 'must expose bullet chart view');
  assert.ok(secondarySrc.includes('v2-allocation-diverging'), 'must expose diverging long/short bar view');
  assert.ok(secondarySrc.includes('v2-allocation-treemap'), 'must expose weight x UPL treemap view');
  assert.ok(secondarySrc.includes('v2-allocation-matrix'), 'must expose strategy x coin cross matrix view');
  assert.ok(cardSrc.includes('lazy(() => import("./AllocationSecondaryViews"))'), 'secondary views must lazy-load to keep initial bundle lean');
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

  // 分頁順序為「幣種 → Bot → 多空 → 矩陣」，預設進入幣種且不再出現冗長「Bot 交易員」
  assert.ok(!cardSrc.includes('Bot 交易員'), 'tab label must be concise "Bot" instead of "Bot 交易員"');
  assert.ok(cardSrc.includes('useState<AllocationDimension>("coin")'), 'default tab must follow first tab "coin"');
  const coinIdx = cardSrc.indexOf('{ id: "coin", label: "幣種" }');
  const botIdx = cardSrc.indexOf('{ id: "bot", label: "Bot" }');
  const dirIdx = cardSrc.indexOf('{ id: "direction", label: "多空" }');
  const mtxIdx = cardSrc.indexOf('{ id: "matrix", label: "矩陣" }');
  assert.ok(
    coinIdx > 0 && botIdx > coinIdx && dirIdx > botIdx && mtxIdx > dirIdx,
    'tabs must be ordered coin -> bot -> direction -> matrix'
  );

  // 單色金階鈦銀色盤第一順位不用突兀紫色，且依排序後名次配色
  assert.ok(!cardSrc.includes('#9E8CE8'), 'SWISS_PALETTE must not assign jarring bright purple');
  const paletteMatch = cardSrc.match(/const SWISS_PALETTE = \[\s*"([^"]+)"/);
  assert.equal(paletteMatch?.[1], '#C8A96E', 'first slice color must lead with warm champagne gold');
  const sortIdx = cardSrc.indexOf('.sort((a, b) => b.notional - a.notional)');
  const rankColorIdx = cardSrc.indexOf('SWISS_PALETTE[rank % SWISS_PALETTE.length]');
  assert.ok(sortIdx > 0 && rankColorIdx > sortIdx, 'coin colors must be assigned after descending sort');

  // 圓心切換按鈕必須是等寬高正圓形，不可呈現突兀圓角方塊
  const hudBtnIdx = cardSrc.indexOf('data-testid="v2-allocation-hud-toggle"');
  const hudBtnChunk = cardSrc.slice(hudBtnIdx, hudBtnIdx + 420);
  assert.ok(hudBtnChunk.includes('rounded-full'), 'center HUD toggle button must be circular (rounded-full)');
  assert.ok(hudBtnChunk.includes('width: hudCirclePx, height: hudCirclePx'), 'center HUD toggle button must lock equal width and height');
  assert.ok(!hudBtnChunk.includes('rounded-lg'), 'center HUD toggle button must not render as a rounded square');

  // 方案 1（卡片下）與方案 2（卡片上）3 欄純文字建築格線契約：零浮空豎線、零主題跳色、無多餘進度條、圓環突破 156px 上限
  const topBandStart = cardSrc.indexOf('{showTopBand &&');
  const topBandEnd = cardSrc.indexOf('{/* 主內容區');
  assert.ok(topBandStart > 0 && topBandEnd > topBandStart, 'must locate top 3-column architectural summary band');
  const topBandChunk = cardSrc.slice(topBandStart, topBandEnd);
  assert.ok(!topBandChunk.includes('w-px'), 'top band must not render floating short vertical dividers');
  assert.ok(!topBandChunk.includes('var(--v2-accent)'), 'top band must keep neutral monochrome values without accent jump');
  assert.ok(topBandChunk.includes('grid-cols-3'), 'top band must use 3-column Swiss architectural grid');
  assert.ok(topBandChunk.includes('實倉名目') && topBandChunk.includes('資金配比') && topBandChunk.includes('多空淨敞口'), 'top band must expose 3 zero-duplicate institutional KPI columns');

  const footerStart = cardSrc.indexOf('data-testid="v2-allocation-footer-band"');
  assert.ok(footerStart > 0, 'must locate bottom 3-column architectural footer band');
  const footerChunk = cardSrc.slice(footerStart);
  assert.ok(!footerChunk.includes('var(--v2-accent)'), 'footer architectural band must not jump to theme accent color');
  assert.ok(footerChunk.includes('grid-cols-3'), 'footer band must use 3-column Swiss architectural grid');
  assert.ok(footerChunk.includes('實倉佔權益') && footerChunk.includes('資金配比') && footerChunk.includes('多空淨敞口'), 'footer band must expose 3 architectural KPI columns');

  assert.ok(cardSrc.includes('v2-allocation-bottom-rail'), 'Plan 2 top mode must include subtle bottom rail for dual view');
  assert.ok(cardSrc.includes('maxDonutSide = isMicroH ? 116 : showTopBand ? 204 : 224'), 'dual donut must unlock 156px ceiling to eliminate vertical void');
  assert.ok(panelSrc.includes('{ id: "footer", label: "卡片下" }') && panelSrc.includes('{ id: "top", label: "卡片上" }'), 'style panel must expose direct 1-click toggle between Plan 1 (footer) and Plan 2 (top)');
});
