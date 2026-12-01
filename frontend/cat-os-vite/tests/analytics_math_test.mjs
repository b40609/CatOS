// Unit tests for OS UI pure analytics math and read-only guardrails.
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';

const frontend = fileURLToPath(new URL('..', import.meta.url));
let server;
let math;

before(async () => {
  server = await createServer({
    root: frontend,
    server: { middlewareMode: true, hmr: false },
    appType: 'custom',
    optimizeDeps: { noDiscovery: true, entries: [] },
  });
  math = await server.ssrLoadModule('/src/lib/analytics-math.ts');
});

after(async () => {
  await server?.close();
});

test('computeMonthlyReturns flags partial boundary months and excludes them from averages', () => {
  const curve = [
    // 2026-01 starts on day 15 -> incomplete first month (+10%)
    { time_ms: Date.UTC(2026, 0, 15, 0, 0), equity: '1000' },
    { time_ms: Date.UTC(2026, 0, 31, 23, 0), equity: '1100' },
    // 2026-02 complete (+10% from 1100 -> 1210)
    { time_ms: Date.UTC(2026, 1, 1, 0, 0), equity: '1110' },
    { time_ms: Date.UTC(2026, 1, 28, 23, 0), equity: '1210' },
    // 2026-03 complete (-10% from 1210 -> 1089)
    { time_ms: Date.UTC(2026, 2, 1, 0, 0), equity: '1200' },
    { time_ms: Date.UTC(2026, 2, 31, 23, 0), equity: '1089' },
    // 2026-04 ends on day 10 -> incomplete last month (+5%)
    { time_ms: Date.UTC(2026, 3, 1, 0, 0), equity: '1100' },
    { time_ms: Date.UTC(2026, 3, 10, 12, 0), equity: '1143.45' },
  ];

  const res = math.computeMonthlyReturns(curve);
  assert.equal(res.rows.length, 1);
  assert.equal(res.rows[0].year, 2026);
  assert.equal(res.totalCompleteMonths, 2);
  assert.equal(res.totalIncompleteMonths, 2);

  const jan = res.rows[0].months[0];
  const feb = res.rows[0].months[1];
  const mar = res.rows[0].months[2];
  const apr = res.rows[0].months[3];

  assert.equal(jan.incomplete, true);
  assert.equal(feb.incomplete, false);
  assert.equal(mar.incomplete, false);
  assert.equal(apr.incomplete, true);

  assert.ok(Math.abs(feb.returnPct - 10) < 1e-6);
  assert.ok(Math.abs(mar.returnPct - -10) < 1e-6);
  // Summary excludes Jan & Apr, so Feb=10%, Mar=-10%, overall avg=0%, overall winRate=50%
  assert.equal(res.summary[0].sampleCount, 0);
  assert.equal(res.summary[1].sampleCount, 1);
  assert.ok(Math.abs(res.overallAvgPct - 0) < 1e-6);
  assert.ok(Math.abs(res.overallWinRatePct - 50) < 1e-6);
  // YTD: (1143.45 - 1000) / 1000 = +14.345%
  assert.ok(Math.abs(res.rows[0].ytdPct - 14.345) < 1e-6);
});

test('computeKellyAndPlanMath computes fee-adjusted R:R, break-even win rate, and stress table', () => {
  const zeroCost = math.computeKellyAndPlanMath({
    capital: 10000,
    winRatePct: 50,
    payoffRatio: 2.0,
    entryPrice: 100000,
    stopPrice: 98000, // 2% stop distance
    roundTripCostBps: 0,
    maxRiskPerTradePct: 2,
  });

  // With p=0.5, b=2, zero cost: full Kelly = 0.5 - 0.5/2 = 25%, half Kelly = 12.5%
  assert.ok(Math.abs(zeroCost.fullKellyPct - 25) < 1e-6);
  assert.ok(Math.abs(zeroCost.halfKellyPct - 12.5) < 1e-6);
  assert.ok(Math.abs(zeroCost.rawBreakEvenWinRatePct - 100 / 3) < 1e-6);
  assert.ok(Math.abs(zeroCost.effectiveBreakEvenWinRatePct - 100 / 3) < 1e-6);
  // Capped at maxRiskPerTradePct = 2% -> $200 risk / 2% stop = $10,000 notional (1.0x)
  assert.equal(zeroCost.planRiskPct, 2);
  assert.ok(Math.abs(zeroCost.suggestedNotional - 10000) < 1e-6);
  assert.equal(zeroCost.stressTable.length, 4);
  assert.ok(zeroCost.stressTable[0].remainingAt2Pct < 95);

  const negativeEdge = math.computeKellyAndPlanMath({
    capital: 10000,
    winRatePct: 25,
    payoffRatio: 1.5,
    entryPrice: 100000,
    stopPrice: 99000,
    roundTripCostBps: 20,
    maxRiskPerTradePct: 2,
  });
  assert.equal(negativeEdge.fullKellyPct, 0);
  assert.ok(negativeEdge.expectancyR < 0);
  assert.ok(negativeEdge.effectiveBreakEvenWinRatePct > negativeEdge.rawBreakEvenWinRatePct);
});

test('buildDemoBotPriceLadder sorts high-to-low and handles both positioned and flat states', () => {
  const withPos = math.buildDemoBotPriceLadder({
    markPrice: '90000',
    closePrice: '90200',
    position: '1',
    protectionPrice: '81000',
    protectionSide: 'sell',
    disasterStopRatio: '0.1',
  });
  assert.equal(withPos.length, 3);
  assert.equal(withPos[0].id, 'close');
  assert.equal(withPos[1].id, 'mark');
  assert.equal(withPos[2].id, 'protection');
  assert.ok(Math.abs(withPos[2].distancePct - -10) < 1e-6);

  const flat = math.buildDemoBotPriceLadder({
    markPrice: '90000',
    closePrice: '90000',
    position: '0',
    protectionPrice: null,
    disasterStopRatio: '0.1',
  });
  assert.equal(flat.length, 3);
  assert.equal(flat[0].id, 'band-up');
  assert.equal(flat[1].id, 'mark');
  assert.equal(flat[2].id, 'band-down');
});

test('buildDemoBotCalendar aggregates fills, fees, and alerts by Taipei calendar day', () => {
  const cal = math.buildDemoBotCalendar(
    [
      { time_ms: Date.UTC(2026, 10, 29, 17, 0), fees: ['-0.15', '-0.05'] }, // 2026-11-30 01:00 UTC+8
      { time_ms: Date.UTC(2026, 10, 30, 2, 0), fees: ['-0.25'] }, // 2026-11-30 10:00 UTC+8
    ],
    [
      { time_ms: Date.UTC(2026, 10, 30, 3, 0), kind: 'protection_alert' },
      { time_ms: Date.UTC(2026, 10, 29, 10, 0), kind: 'started' }, // 2026-11-29 18:00 UTC+8
    ],
  );
  assert.equal(cal.totalDaysObserved, 2);
  assert.equal(cal.activeFillDays, 1);
  assert.equal(cal.totalFills, 2);
  assert.equal(cal.totalAlerts, 1);
  assert.equal(cal.days[0].dateKey, '2026-11-30');
  assert.ok(Math.abs(cal.days[0].feesTotal - 0.45) < 1e-6);
});

test('Read-only guardrail: demo-bot insights and signal ruler contain no kill-switch clear or rearm actions', async () => {
  for (const rel of [
    'src/components/catos/demo-bot-insights.tsx',
    'src/components/catos/strategy-signal-ruler-card.tsx',
  ]) {
    const src = await fs.readFile(path.join(frontend, rel), 'utf8');
    assert.ok(!src.includes('kill-switch/clear'), `${rel} must not call kill-switch/clear`);
    assert.ok(!src.includes('demo rearm'), `${rel} must not include demo rearm control`);
    assert.ok(!src.includes('animate-ping') && !src.includes('animate-pulse'), `${rel} must not use pulsing dots`);
  }
});

test('computeStaggeredTicks separates close target labels onto row 1 to prevent overlap', async () => {
  const { computeStaggeredTicks } = await server.ssrLoadModule('/src/components/catos/strategy-signal-ruler-card.tsx');
  // Reproduces the exact Sentrix IMG_7150.png tight cluster (61,900 / 62,900 / 63,900)
  const { ticks } = computeStaggeredTicks([
    { id: 'stop', label: '止損', price: 58300, kind: 'stop' },
    { id: 'entry', label: '進場', price: 60000, kind: 'entry' },
    { id: 'tp1', label: '目標 1', price: 61900, kind: 'target' },
    { id: 'tp2', label: '目標 2', price: 62900, kind: 'target' },
    { id: 'tp3', label: '目標 3', price: 63900, kind: 'target' },
  ]);
  const tp2 = ticks.find((t) => t.id === 'tp2');
  const tp3 = ticks.find((t) => t.id === 'tp3');
  assert.ok(tp2 && tp3, 'tp2 and tp3 ticks must exist');
  assert.notEqual(tp2.row, tp3.row, 'adjacent tight targets must stagger onto different rows to avoid overlap');
});
