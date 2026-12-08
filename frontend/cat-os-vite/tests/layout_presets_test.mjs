// 2026-12-08：鎖死預設佈局、選中狀態、卡片開關保留比例/頁籤、滿版專注退出與 3A/3C 無損轉換回歸防線。
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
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

test('四個預設佈局互不重複、結構與卡片數精準，且 detectLayoutPreset 零誤判', async () => {
  const ops = await server.ssrLoadModule('/src/lib/layout-tree/tree-ops.ts');

  const tsplit = ops.createDefaultTree();
  const full3a = ops.createFull9Tree('3A');
  const full3c = ops.createFull9Tree('3C');
  const quad = ops.createQuadTree();
  const focus = ops.createFocusTree('bots');

  // 標準總覽：4 卡核心、上下黃金比例 0.46（非舊版 0.30 壓扁樹）
  assert.equal(ops.getAllCardIds(tsplit).length, 4);
  assert.equal(tsplit.type, 'split');
  assert.equal(tsplit.direction, 'col');
  assert.ok(tsplit.ratio >= 0.44, `標準總覽上排比例過矮：${tsplit.ratio}`);
  assert.equal(ops.detectLayoutPreset(tsplit), 'tsplit');

  // 全景監控：7 卡全展開（不再與標準總覽重複）
  assert.equal(ops.getAllCardIds(full3a).length, 7);
  assert.equal(ops.getAllLeaves(full3a).length, 4);
  assert.equal(ops.detectLayoutPreset(full3a), 'full9');
  assert.equal(ops.getAllCardIds(full3c).length, 7);
  assert.equal(ops.getAllLeaves(full3c).length, 7);
  assert.equal(ops.detectLayoutPreset(full3c), 'full9');

  // 對稱四象限：左右 50:50 且保留四核心（包含 allocation，不再遺失曝險與配置）
  const quadIds = ops.getAllCardIds(quad);
  assert.equal(quadIds.length, 4);
  assert.ok(quadIds.includes('allocation'), '對稱四象限必須保留 allocation');
  assert.equal(quad.type, 'split');
  assert.equal(quad.direction, 'row');
  assert.equal(quad.ratio, 0.5);
  assert.equal(ops.detectLayoutPreset(quad), 'quad');

  // 持倉專注：單卡 bots
  assert.deepEqual(ops.getAllCardIds(focus), ['bots']);
  assert.equal(ops.detectLayoutPreset(focus), 'focus_positions');

  // 任意非標準增減後不得誤判為 tsplit
  const custom3 = ops.removeCardFromTree(tsplit, 'allocation');
  assert.equal(ops.detectLayoutPreset(custom3), null);
});

test('卡片開關與移除保留既有分割比例與多頁籤，不退回舊版 30:70 樹', async () => {
  const ops = await server.ssrLoadModule('/src/lib/layout-tree/tree-ops.ts');

  // 1. 4 卡標準樹在 3A 模式下開關 pipeline：加進去疊成頁籤，關掉後還原原本 0.46 / 0.62 / 0.58 比例
  const base4 = ops.createDefaultTree();
  const withPipe = ops.addCardToTree(base4, 'pipeline', { preferTabStack: true });
  assert.equal(ops.getAllLeaves(withPipe).length, 4, '3A 模式加第 5 張卡應疊入頁籤維持 4 格');
  assert.equal(ops.getAllCardIds(withPipe).length, 5);
  assert.equal(withPipe.ratio, 0.46);

  const removedPipe = ops.removeCardFromTree(withPipe, 'pipeline');
  assert.equal(ops.getAllCardIds(removedPipe).length, 4);
  assert.equal(removedPipe.ratio, 0.46, '關閉卡片後不得退回 0.30 壓扁比例');
  assert.equal(ops.detectLayoutPreset(removedPipe), 'tsplit');

  // 2. 7 卡分頁樹移掉單一窗格（removeLeaf），不應吃掉其他格子的頁籤
  const full3a = ops.createFull9Tree('3A');
  const afterRemoveEquity = ops.removeLeaf(full3a, 'v2-leaf-equity');
  const remainingIds = ops.getAllCardIds(afterRemoveEquity);
  assert.equal(remainingIds.length, 6, '其他格的頁籤不得被吃掉');
  assert.ok(remainingIds.includes('strategy_intents'));
  assert.ok(remainingIds.includes('pipeline'));
  assert.ok(remainingIds.includes('market_watch'));
});

test('3A 與 3C 轉換僅作用於多頁籤或 >4 格，不覆蓋持倉專注與 4 卡佈局', async () => {
  const ops = await server.ssrLoadModule('/src/lib/layout-tree/tree-ops.ts');

  const focus = ops.createFocusTree('bots');
  assert.equal(ops.expandTabbedTreeToScroll(focus), focus);
  assert.equal(ops.collapseTreeToTabbed(focus), focus);

  const quad = ops.createQuadTree();
  assert.equal(ops.expandTabbedTreeToScroll(quad), quad);
  assert.equal(ops.collapseTreeToTabbed(quad), quad);

  const full3a = ops.createFull9Tree('3A');
  const expanded = ops.expandTabbedTreeToScroll(full3a);
  assert.equal(ops.getAllLeaves(expanded).length, 7);
  assert.equal(ops.detectLayoutPreset(expanded), 'full9');

  const collapsed = ops.collapseTreeToTabbed(expanded);
  assert.equal(ops.getAllLeaves(collapsed).length, 4);
  assert.equal(ops.getAllCardIds(collapsed).length, 7);
  assert.equal(ops.detectLayoutPreset(collapsed), 'full9');
});

test('layoutStore：套用預設佈局清除滿版專注、更新選中態，自訂工作區深拷貝且刪除不破壞桌面', async () => {
  const storeMod = await server.ssrLoadModule('/src/state/layoutStore.ts');
  const ops = await server.ssrLoadModule('/src/lib/layout-tree/tree-ops.ts');
  const store = storeMod.useLayoutStore;

  store.getState().applyLayoutPreset('tsplit', { silent: true });
  assert.equal(store.getState().activePresetId, 'tsplit');
  assert.equal(store.getState().currentProfileId, '');

  // 模擬進入滿版專注，再切換預設佈局必須自動退出滿版專注
  store.getState().toggleMaximizeLeaf('v2-leaf-bots');
  assert.equal(store.getState().maximizedLeafId, 'v2-leaf-bots');

  store.getState().applyLayoutPreset('quad', { silent: true });
  assert.equal(store.getState().maximizedLeafId, null, '套用預設佈局必須退出滿版專注');
  assert.equal(store.getState().activePresetId, 'quad');
  assert.equal(store.getState().currentProfileId, '');

  // 另存自訂工作區，再切換持倉專注，再切回自訂工作區不應受污染
  store.getState().saveNewProfile('測試四象限');
  const saved = store.getState().profiles.find((p) => !p.isSystem && p.name === '測試四象限');
  assert.ok(saved);
  assert.equal(store.getState().currentProfileId, saved.id);
  assert.equal(store.getState().activePresetId, null);

  store.getState().applyLayoutPreset('focus_positions', { silent: true });
  assert.equal(store.getState().activePresetId, 'focus_positions');
  assert.equal(store.getState().currentProfileId, '');
  assert.equal(ops.getAllCardIds(store.getState().rootNode).length, 1);

  // 刪除未啟用的自訂工作區：不得改動目前「持倉專注」桌面
  store.getState().deleteProfile(saved.id);
  assert.equal(store.getState().activePresetId, 'focus_positions');
  assert.deepEqual(ops.getAllCardIds(store.getState().rootNode), ['bots']);

  // 只剩 1 張卡時嘗試關閉不得清空桌面
  store.getState().toggleCardStable('bots');
  assert.deepEqual(ops.getAllCardIds(store.getState().rootNode), ['bots']);
});
