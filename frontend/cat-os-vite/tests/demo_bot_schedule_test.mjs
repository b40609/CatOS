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

test('formatNextDecision computes Taipei today/tomorrow labels and countdown', async () => {
  const mod = await server.ssrLoadModule('/src/lib/demo-bot-schedule.ts');
  // 2026-12-02 10:35 Taipei = 2026-12-02 02:35 UTC
  const nowMs = Date.parse('2026-12-02T02:35:00Z');
  // Next daily close: 2026-12-03 00:00 UTC = 2026-12-03 08:00 Taipei (21h 25m later)
  const tomorrowCloseMs = Date.parse('2026-12-03T00:00:00Z');
  const nextDaily = mod.formatNextDecision(tomorrowCloseMs, nowMs);
  assert.equal(nextDaily.label, '明天 08:00（台北）');
  assert.equal(nextDaily.countdown, '約 21 小時 25 分後');

  // Same-day 15m close: 2026-12-02 02:45 UTC = 10:45 Taipei (10m later)
  const sameDayCloseMs = Date.parse('2026-12-02T02:45:00Z');
  const nextIntraday = mod.formatNextDecision(sameDayCloseMs, nowMs);
  assert.equal(nextIntraday.label, '今日 10:45（台北）');
  assert.equal(nextIntraday.countdown, '約 10 分鐘後');

  assert.equal(mod.formatNextDecision(null, nowMs), null);
  assert.equal(mod.formatTimeframeZh(86_400_000), '日線（1D UTC）');
  assert.equal(mod.formatTimeframeZh(900_000), '15 分鐘線');
});

test('describeDemoControlError surfaces actionable guidance and stop_hint', async () => {
  const mod = await server.ssrLoadModule('/src/lib/demo-bot-schedule.ts');
  const wrongWord = mod.describeDemoControlError('confirmation_required');
  assert.ok(wrongWord.headline.includes('啟動模擬盤'));

  const crash = mod.describeDemoControlError('demo_bot_start_failed', {
    stop_reason: 'account_busy',
    stop_hint: '同一個帳戶一次只能跑一個。',
    log_tail: '沒有啟動：account_busy',
  });
  assert.ok(crash.detailText.includes('同一個帳戶一次只能跑一個'));
  assert.ok(crash.detailText.includes('account_busy'));
});

test('demo-deploy-drawer follows mobile-web and CatOS UI guardrails', async () => {
  const src = await fs.readFile(path.join(frontend, 'src/components/catos/demo-deploy-drawer.tsx'), 'utf8');
  assert.ok(!src.includes('100vh'), 'drawer must use 100dvh, not 100vh');
  assert.ok(!src.includes('"--"'), 'drawer must not use forbidden double hyphen placeholder');
  assert.ok(src.includes('overscroll-contain'), 'scrollable drawer body must contain overscroll');
  assert.ok(src.includes('text-base'), 'mobile inputs must keep >=16px font size to prevent iOS auto-zoom');
  assert.ok(!src.includes('animate-pulse'), 'no decorative pulse animations');
  assert.ok(src.includes('holding_branch_untested'), 'drawer must surface holding_branch_untested warning');
  assert.ok(src.includes('holding-branch-untested-banner'), 'drawer must render dedicated red alert banner');
  assert.ok(src.includes('var(--bad)'), 'holding_branch_untested alert must use fixed --bad system red');
});
