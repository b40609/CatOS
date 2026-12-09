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

async function freshRosterStoreModule() {
  server.moduleGraph.invalidateAll();
  return server.ssrLoadModule('/src/v2/store/v2BotRosterStore.ts');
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

test('STRATEGY_COLOR 與 DEFAULT_TRADER_BOTS 統一去紫改琥珀金 #DF9452', async () => {
  installMockBrowser();
  const adapter = await server.ssrLoadModule('/src/adapters/strategy-instances-adapter.ts');
  const roster = await freshRosterStoreModule();

  assert.equal(adapter.STRATEGY_COLOR.core_tsmom_1d, '#C8A96E');
  assert.equal(adapter.STRATEGY_COLOR.donchian_ens_9, '#6EA8E5');
  assert.equal(adapter.STRATEGY_COLOR.xsmom_14d_stagger7, '#DF9452');
  assert.equal(adapter.STRATEGY_COLOR.carry_3_spot_swap, '#35B37E');

  for (const bot of roster.DEFAULT_TRADER_BOTS) {
    if (!bot.strategyId) continue;
    assert.equal(
      bot.color,
      adapter.STRATEGY_COLOR[bot.strategyId],
      `${bot.id} 顏色應與 STRATEGY_COLOR[${bot.strategyId}] 一致`
    );
  }

  const paletteHexes = roster.BOT_COLOR_PALETTE.map((c) => c.hex.toUpperCase());
  assert.deepEqual(paletteHexes.slice(0, 4), ['#C8A96E', '#6EA8E5', '#DF9452', '#35B37E']);
  assert.ok(!paletteHexes.includes('#9E8CE8'), 'BOT_COLOR_PALETTE 不應包含舊星雲紫');
  assert.ok(!paletteHexes.includes('#8B8DF8'), 'BOT_COLOR_PALETTE 不應包含電光藍紫');
});

test('v2BotRosterStore 一次性平滑遷移：舊原廠 Polaris #9E8CE8 升為 #DF9452，且保留手動自訂', async () => {
  // 案例 A：既有 localStorage 存有舊原廠 #9E8CE8
  const legacyBots = [
    { id: 'bot-atlas', name: 'Atlas · 趨勢官', role: 'BTC', icon: 'compass', color: '#C8A96E', strategyId: 'core_tsmom_1d', isDefault: true, createdAt: '2026-12-08' },
    { id: 'bot-polaris', name: 'Polaris · 輪動官', role: 'XSMOM', icon: 'orbit', color: '#9E8CE8', strategyId: 'xsmom_14d_stagger7', isDefault: true, createdAt: '2026-12-08' },
  ];
  const storeA = installMockBrowser({
    catos_v2_trader_bots_v1: JSON.stringify(legacyBots),
  });
  let mod = await freshRosterStoreModule();
  let polaris = mod.useV2BotRosterStore.getState().bots.find((b) => b.id === 'bot-polaris');
  assert.equal(polaris?.color, '#DF9452', '舊預設星雲紫應自動升級為琥珀金');
  assert.equal(storeA.get('catos_v2_bots_polaris_amber_v1'), '1', '遷移後應寫入一次性旗標');
  const persistedA = JSON.parse(storeA.get('catos_v2_trader_bots_v1'));
  assert.equal(persistedA.find((b) => b.id === 'bot-polaris')?.color, '#DF9452');

  // 遷移完成後若使用者手動改回其他色，重整不得被覆蓋
  mod.useV2BotRosterStore.getState().updateBot('bot-polaris', { color: '#4CC3D1' });
  mod = await freshRosterStoreModule();
  polaris = mod.useV2BotRosterStore.getState().bots.find((b) => b.id === 'bot-polaris');
  assert.equal(polaris?.color, '#4CC3D1', '已遷移後手動改色必須永久保留');

  // 案例 B：尚未遷移前使用者就已經自訂過 Polaris 顏色，首次遷移不可覆蓋
  const customBots = [
    { id: 'bot-polaris', name: 'Polaris · 輪動官', role: 'XSMOM', icon: 'orbit', color: '#B9C2CF', strategyId: 'xsmom_14d_stagger7', isDefault: true, createdAt: '2026-12-08' },
  ];
  const storeB = installMockBrowser({
    catos_v2_trader_bots_v1: JSON.stringify(customBots),
  });
  mod = await freshRosterStoreModule();
  polaris = mod.useV2BotRosterStore.getState().bots.find((b) => b.id === 'bot-polaris');
  assert.equal(polaris?.color, '#B9C2CF', '使用者原本的自訂色不可被遷移覆蓋');
  assert.equal(storeB.get('catos_v2_bots_polaris_amber_v1'), '1');
});

test('CompareSymbolPicker 疊加基準色序去紫且由琥珀金領銜', async () => {
  const picker = await server.ssrLoadModule('/src/v2/components/cards/CompareSymbolPicker.tsx');
  const picked = [];
  for (let i = 0; i < 8; i++) {
    const color = picker.pickColorForOverlay(picked);
    picked.push({ instId: `SYM${i}-USDT-SWAP`, base: `SYM${i}`, color });
  }
  const hexes = picked.map((x) => x.color.toUpperCase());
  assert.equal(hexes[0], '#DF9452', '首條基準疊加線應為琥珀金');
  for (const banned of ['#A28DF0', '#9E8CE8', '#8B8DF8']) {
    assert.ok(!hexes.includes(banned), `COMPARE_PALETTE 不應含突兀亮紫 ${banned}`);
  }
});

test('intel-format 去紫並透過 --v2-up / --v2-down 聯動台股紅漲綠跌', async () => {
  const fmt = await server.ssrLoadModule('/src/v2/components/intel/intel-format.ts');
  assert.equal(fmt.REGIME_COLORS['跌勢衰竭'].fg, '#4cc3d1');
  assert.equal(fmt.REGIME_COLORS['順勢漲'].bg, 'var(--v2-up-soft)');
  assert.equal(fmt.REGIME_COLORS['順勢跌'].bg, 'var(--v2-down-soft)');
  assert.equal(fmt.GRADE_STYLE.A.bg, 'var(--v2-up-soft)');
  assert.equal(fmt.GRADE_STYLE.D.bg, 'var(--v2-down-soft)');
  assert.ok(fmt.trendCellTone(30).fg.includes('var(--v2-up)'));
  assert.ok(fmt.trendCellTone(-30).fg.includes('var(--v2-down)'));
});

test('v2.css、ChartLayersPopover 與 V2PerformancePage 去除亮紫並接通紅漲綠跌與系統健康色', async () => {
  const v2Css = await fs.readFile(path.join(frontend, 'src/v2/v2.css'), 'utf8');
  const layersSrc = await fs.readFile(
    path.join(frontend, 'src/v2/components/cards/ChartLayersPopover.tsx'),
    'utf8'
  );
  const perfSrc = await fs.readFile(
    path.join(frontend, 'src/v2/pages/V2PerformancePage.tsx'),
    'utf8'
  );

  assert.ok(v2Css.includes('--allocation-btc: #df9452;'), 'v2.css BTC 應對齊琥珀金');
  assert.ok(v2Css.includes('--allocation-eth: #6ea8e5;'), 'v2.css ETH 應改冰湖藍去紫');
  assert.ok(!v2Css.includes('#8b8df8'), 'v2.css 不應殘留亮紫 #8b8df8');

  assert.ok(!layersSrc.includes('#9E8CE8'), 'ChartLayersPopover 對數軸不應使用亮紫');
  assert.ok(layersSrc.includes('useV2ThemeStore'), 'ChartLayersPopover 應聯動 colorConvention');
  assert.ok(!layersSrc.includes('accent: "#D95360"'), 'ChartLayersPopover 回撤色不應寫死');
  assert.ok(!layersSrc.includes('accent: "#35B37E"'), 'ChartLayersPopover 成交色不應寫死');

  assert.ok(perfSrc.includes('colorConvention'), 'V2PerformancePage 應讀取 colorConvention');
  assert.ok(!perfSrc.includes('rgba(53, 179, 126'), 'V2PerformancePage 盈虧底色不應寫死綠');
  assert.ok(!perfSrc.includes('rgba(217, 83, 96'), 'V2PerformancePage 虧損底色不應寫死紅');
  assert.ok(perfSrc.includes('var(--ok)'), 'V2PerformancePage 策略運行中應維持系統健康色 --ok');

  const eqSrc = await fs.readFile(
    path.join(frontend, 'src/v2/components/cards/V2EquityCard.tsx'),
    'utf8'
  );
  assert.ok(!eqSrc.includes('#9E8CE8'), 'V2EquityCard 對數軸不應殘留亮紫');
  assert.ok(!eqSrc.includes('fill={isBuy ? "#35B37E" : "#D95360"}'), 'V2EquityCard 買賣打點應隨 colorConvention 聯動');
  assert.ok(!eqSrc.includes('stopColor="#F05A67"'), 'V2EquityCard 回撤面積漸層應隨 colorConvention 聯動');
  assert.ok(!eqSrc.includes('rgba(240, 90, 103, 0.92)'), 'V2EquityCard 未實現盈虧與最大回撤應走 --v2-down');
});
