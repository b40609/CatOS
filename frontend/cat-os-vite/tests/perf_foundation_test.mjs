import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';

const frontend = fileURLToPath(new URL('..', import.meta.url));
let server;

function createMemoryStorage(quotaChars = Infinity) {
  const map = new Map();
  return {
    get length() {
      return map.size;
    },
    key(i) {
      return [...map.keys()][i] ?? null;
    },
    getItem(k) {
      return map.has(k) ? map.get(k) : null;
    },
    setItem(k, v) {
      const str = String(v);
      let used = 0;
      for (const [ek, ev] of map.entries()) {
        if (ek !== k) used += ev.length;
      }
      if (used + str.length > quotaChars) {
        const err = new Error('QuotaExceededError');
        err.name = 'QuotaExceededError';
        throw err;
      }
      map.set(k, str);
    },
    removeItem(k) {
      map.delete(k);
    },
    clear() {
      map.clear();
    },
  };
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
  delete globalThis.window;
  await server?.close();
});

test('GoChordTracker resolves G -> O/S/C/R/B/K within 900ms and ignores inputs/dialogs/modifiers', async () => {
  const mod = await server.ssrLoadModule('/src/lib/keyboard-shortcuts.ts');
  const tracker = mod.createGoChordTracker(900);

  // G -> S within 900ms
  assert.equal(tracker.handleKeyDown({ key: 'g' }, 1000), null);
  assert.equal(tracker.isArmed(1500), true);
  assert.equal(tracker.handleKeyDown({ key: 's' }, 1850), '/strategies');
  assert.equal(tracker.isArmed(1860), false);

  // All 6 chords
  const pairs = [
    ['o', '/'],
    ['s', '/strategies'],
    ['c', '/pro-chart'],
    ['r', '/radar'],
    ['b', '/backtest'],
    ['k', '/risk'],
  ];
  let t = 3000;
  for (const [second, expected] of pairs) {
    assert.equal(tracker.handleKeyDown({ key: 'G' }, t), null);
    assert.equal(tracker.handleKeyDown({ key: second.toUpperCase() }, t + 200), expected);
    t += 1000;
  }

  // Expired after 900ms
  assert.equal(tracker.handleKeyDown({ key: 'g' }, 10_000), null);
  assert.equal(tracker.handleKeyDown({ key: 'o' }, 10_950), null);

  // Broken by unrelated key: G -> X -> O does not navigate
  assert.equal(tracker.handleKeyDown({ key: 'g' }, 12_000), null);
  assert.equal(tracker.handleKeyDown({ key: 'x' }, 12_100), null);
  assert.equal(tracker.handleKeyDown({ key: 'o' }, 12_200), null);

  // Ignored inside input / textarea / contenteditable / open dialog / Ctrl+K
  assert.equal(tracker.handleKeyDown({ key: 'g', target: { tagName: 'INPUT' } }, 13_000), null);
  assert.equal(tracker.isArmed(13_050), false);
  assert.equal(tracker.handleKeyDown({ key: 'g' }, 14_000), null);
  assert.equal(tracker.handleKeyDown({ key: 'c' }, 14_100, true), null);
  assert.equal(tracker.handleKeyDown({ key: 'g' }, 15_000), null);
  assert.equal(tracker.handleKeyDown({ key: 'r', ctrlKey: true }, 15_100), null);
});

test('isPrimaryMousePress triggers only on unmodified primary mouse pointerdown (never touch)', async () => {
  const routerMod = await server.ssrLoadModule('/src/lib/router.tsx');
  const base = {
    pointerType: 'mouse',
    button: 0,
    metaKey: false,
    ctrlKey: false,
    shiftKey: false,
    altKey: false,
    defaultPrevented: false,
  };
  assert.equal(routerMod.isPrimaryMousePress(base), true);
  assert.equal(routerMod.isPrimaryMousePress({ ...base, pointerType: 'touch' }), false);
  assert.equal(routerMod.isPrimaryMousePress({ ...base, button: 2 }), false);
  assert.equal(routerMod.isPrimaryMousePress({ ...base, ctrlKey: true }), false);
  assert.equal(routerMod.isPrimaryMousePress({ ...base, metaKey: true }), false);
  assert.equal(routerMod.isPrimaryMousePress({ ...base, defaultPrevented: true }), false);
});

test('SWR sessionStorage mirror supports schema guard, max-size cap, quota recovery, showcase isolation and background revalidation', async () => {
  const sessionStorage = createMemoryStorage(1_000);
  const localStorage = createMemoryStorage();
  globalThis.window = {
    location: { href: 'http://127.0.0.1:8770/#/', search: '', hash: '#/' },
    history: { replaceState() {} },
    sessionStorage,
    localStorage,
    addEventListener() {},
    removeEventListener() {},
  };

  const swr = await server.ssrLoadModule('/src/lib/swr-cache.ts');
  const showcase = await server.ssrLoadModule('/src/adapters/showcase-mode.ts');
  swr.clearAllCache();

  // 1. Write & read persisted snapshot + forced background revalidation after hydration
  let calls = 0;
  const first = await swr.swrFetch(
    'test:radar',
    async () => {
      calls += 1;
      return { seq: calls };
    },
    { ttlMs: 60_000, persistKey: 'test:radar' },
  );
  assert.deepEqual(first, { seq: 1 });
  assert.ok(sessionStorage.getItem('catos:swr:v1:test:radar'));

  // Simulate F5 memory reset while preserving sessionStorage
  const rawSaved = sessionStorage.getItem('catos:swr:v1:test:radar');
  swr.clearAllCache();
  sessionStorage.setItem('catos:swr:v1:test:radar', rawSaved);

  // Synchronous 0ms hydration on first frame
  const hydrated = swr.getCached('test:radar', undefined, 'test:radar');
  assert.deepEqual(hydrated, { seq: 1 });

  // First swrFetch after hydration MUST revalidate against backend even within TTL
  const refreshed = await swr.swrFetch(
    'test:radar',
    async () => {
      calls += 1;
      return { seq: calls };
    },
    { ttlMs: 60_000, persistKey: 'test:radar' },
  );
  assert.deepEqual(refreshed, { seq: 2 });

  // Subsequent swrFetch within TTL hits memory without network
  const cachedHit = await swr.swrFetch(
    'test:radar',
    async () => {
      calls += 1;
      return { seq: calls };
    },
    { ttlMs: 60_000, persistKey: 'test:radar' },
  );
  assert.deepEqual(cachedHit, { seq: 2 });
  assert.equal(calls, 2);

  // 2. Schema mismatch & oversized payload protection
  sessionStorage.setItem('catos:swr:v1:bad-schema', JSON.stringify({ v: 999, ts: Date.now(), data: { ok: true } }));
  assert.equal(swr.readPersistedSnapshot('bad-schema'), undefined);
  assert.equal(sessionStorage.getItem('catos:swr:v1:bad-schema'), null);

  assert.equal(swr.writePersistedSnapshot('oversized', { blob: 'x'.repeat(600) }, 200), false);
  assert.equal(sessionStorage.getItem('catos:swr:v1:oversized'), null);

  // 3. QuotaExceededError recovery (evicts older catos:swr:v1:* entries and succeeds without throwing)
  assert.equal(swr.writePersistedSnapshot('fill-a', { s: 'a'.repeat(600) }, 5_000), true);
  assert.equal(swr.writePersistedSnapshot('fill-b', { s: 'b'.repeat(600) }, 5_000), true);
  assert.deepEqual(swr.readPersistedSnapshot('fill-b')?.value, { s: 'b'.repeat(600) });

  // 4. Invalidation & Showcase mode switch immediately purge sessionStorage mirror
  swr.invalidateCache('fill-b');
  assert.equal(sessionStorage.getItem('catos:swr:v1:fill-b'), null);

  swr.writePersistedSnapshot('live-snap', { eq: '10000' });
  assert.ok(sessionStorage.getItem('catos:swr:v1:live-snap'));
  showcase.setShowcaseMode(true);
  assert.equal(sessionStorage.getItem('catos:swr:v1:live-snap'), null);
  assert.equal(swr.writePersistedSnapshot('while-showcase', { eq: '999' }), false);
  showcase.setShowcaseMode(false);
});
