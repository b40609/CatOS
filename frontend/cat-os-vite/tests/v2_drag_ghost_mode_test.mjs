// 2026-12-09：使用者定案方案 1（移除拖動浮動卡左側冗餘六點圖示，保留卡片名稱、落點動作提示與右側狀態點）。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { join } from 'node:path';

const frontend = fileURLToPath(new URL('..', import.meta.url));

test('workspace-grid 跟手浮動卡已移除 GripHorizontal 六點圖示，保留雙行名稱與落點動作提示', () => {
  const src = readFileSync(join(frontend, 'src/components/catos/workspace-grid.tsx'), 'utf8');
  assert.equal(src.includes('GripHorizontal'), false, '跟手浮卡不得再引入或渲染 GripHorizontal 六點圖示');
  assert.ok(src.includes('data-testid="v2-drag-ghost"'), '應保留跟手浮動預覽卡');
  assert.ok(src.includes('CARD_TITLES[draggingInfo.sourceCardId]?.zh'), '應保留卡片名稱');
  assert.ok(src.includes('dropActionMeta('), '應保留落點動作提示');
});
