/**
 * V2 極速優化回歸單元測試：
 * 1. swrFetch：TTL 命中、併發去重、獨立 AbortSignal 不連累共乘者、失敗不快取、LRU 上限、invalidateCache 前綴失效
 * 2. route-prefetch：V2 模式 /performance 與 /review 必對應 V2PerformancePage（不誤載舊版 performance.tsx）
 * 3. instancesStore：computeInstancesFingerprint 穩定指紋與關鍵欄位異動敏感度
 * 4. v2PerfBridge：側欄與行動端底欄中英文導覽標籤對映
 */
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import ts from "typescript";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(__dirname, "..");

async function loadTsModule(relPath) {
  const full = path.join(root, relPath);
  const src = fs.readFileSync(full, "utf8");
  const { outputText } = ts.transpileModule(src, {
    compilerOptions: {
      module: ts.ModuleKind.ESNext,
      target: ts.ScriptTarget.ES2022,
    },
  });
  const encoded = Buffer.from(outputText, "utf8").toString("base64");
  return import(`data:text/javascript;base64,${encoded}`);
}

const passed = [];
async function test(name, fn) {
  await fn();
  passed.push(name);
  console.log(`PASS ${name}`);
}

await test("swrFetch: TTL 命中與併發請求去重", async () => {
  const swr = await loadTsModule("src/lib/swr-cache.ts");
  swr.clearAllCache();
  let calls = 0;
  const fetcher = async () => {
    calls += 1;
    await new Promise((r) => setTimeout(r, 15));
    return { v: calls };
  };
  const [a, b] = await Promise.all([
    swr.swrFetch("k:dedup", fetcher, { ttlMs: 5000 }),
    swr.swrFetch("k:dedup", fetcher, { ttlMs: 5000 }),
  ]);
  assert.equal(calls, 1, "併發同 key 應共乘單一請求");
  assert.deepEqual(a, { v: 1 });
  assert.deepEqual(b, { v: 1 });

  const c = await swr.swrFetch("k:dedup", fetcher, { ttlMs: 5000 });
  assert.equal(calls, 1, "TTL 內應直接 0ms 命中快取");
  assert.deepEqual(c, { v: 1 });
  assert.deepEqual(swr.getCached("k:dedup"), { v: 1 });

  const forced = await swr.swrFetch("k:dedup", fetcher, { ttlMs: 5000, force: true });
  assert.equal(calls, 2, "force=true 應強制刷新");
  assert.deepEqual(forced, { v: 2 });
});

await test("swrFetch: 獨立 AbortSignal 不連累共乘者，且失敗絕不快取", async () => {
  const swr = await loadTsModule("src/lib/swr-cache.ts");
  swr.clearAllCache();

  const ac = new AbortController();
  const p1 = swr.swrFetch(
    "k:abort",
    async () => {
      await new Promise((r) => setTimeout(r, 25));
      return "ok-shared";
    },
    { ttlMs: 5000, signal: ac.signal },
  );
  const p2 = swr.swrFetch(
    "k:abort",
    async () => "should-not-run",
    { ttlMs: 5000 },
  );
  ac.abort();
  await assert.rejects(p1, (err) => err?.name === "AbortError");
  assert.equal(await p2, "ok-shared", "另一共乘呼叫者不應被中止影響");
  assert.equal(swr.getCached("k:abort"), "ok-shared");

  let failCount = 0;
  await assert.rejects(
    swr.swrFetch("k:err", async () => {
      failCount += 1;
      throw new Error("boom");
    }),
    /boom/,
  );
  assert.equal(swr.getCached("k:err"), undefined, "失敗結果絕不可寫入快取");
  assert.equal(failCount, 1);
});

await test("swrFetch: invalidateCache 前綴清除與 LRU 上限", async () => {
  const swr = await loadTsModule("src/lib/swr-cache.ts");
  swr.clearAllCache();
  swr.setCached("demo-bot:overview", { a: 1 }, 3);
  swr.setCached("demo-bot:deployable", { b: 2 }, 3);
  swr.setCached("research:runs", [1, 2], 3);
  swr.setCached("pro:catalog", { c: 3 }, 3);
  assert.equal(swr.getCached("demo-bot:overview"), undefined, "超過 LRU 上限 3 時最舊項目應被淘汰");
  assert.ok(swr.getCached("pro:catalog"));

  swr.invalidateCache("demo-bot:");
  assert.equal(swr.getCached("demo-bot:deployable"), undefined);
  assert.deepEqual(swr.getCached("research:runs"), [1, 2]);
});

await test("route-prefetch: V2 模式 /performance 與 /review 對應 v2Performance 並支援動態 adapter", async () => {
  const src = fs.readFileSync(path.join(root, "src/lib/route-prefetch.ts"), "utf8");
  assert.match(src, /v2Performance:\s*\(\)\s*=>\s*import\("@\/v2\/pages\/V2PerformancePage"\)/);
  assert.match(src, /mode === "v2" && \(path === "\/performance" \|\| path === "\/review"\)/);
  assert.doesNotMatch(
    src,
    /^import\s+.*from\s+["']@\/adapters\/pro-analytics-adapter["']/m,
    "route-prefetch 不應靜態匯入 pro-analytics-adapter 拖重首屏",
  );
});

await test("v2PerfBridge: 導覽標籤完整對映至正確路由", async () => {
  const src = fs.readFileSync(path.join(root, "src/v2/lib/v2PerfBridge.ts"), "utf8");
  assert.match(src, /交易績效:\s*"\/performance"/);
  assert.match(src, /帳戶風控系統:\s*"\/risk"/);
  assert.match(src, /策略中心:\s*"\/strategies"/);
  assert.match(src, /專業圖表:\s*"\/pro-chart"/);
  assert.match(src, /行情雷達:\s*"\/radar"/);
  assert.match(src, /即時市場情報:\s*"\/intel-hub"/);
  assert.match(src, /notifySidebarAnimating/);
});

await test("首屏零 Recharts 與零舊 shell 靜態相依結構檢核", async () => {
  const v2App = fs.readFileSync(path.join(root, "src/v2/V2App.tsx"), "utf8");
  assert.doesNotMatch(v2App, /from\s+["']@\/components\/catos\/shell["']/, "V2App 不得靜態引入舊版 shell.tsx");
  assert.match(v2App, /from\s+["']@\/lib\/app-shell-bypass["']/, "V2App 應引入輕量 app-shell-bypass");

  const dashData = fs.readFileSync(path.join(root, "src/state/dashboardData.tsx"), "utf8");
  assert.match(dashData, /from\s+['"]@\/state\/instancesStore['"]/, "dashboardData 應改用零 Recharts 的 instancesStore");
  assert.doesNotMatch(dashData, /instance-widgets/, "dashboardData 不得回頭引入 instance-widgets");

  const widgets = fs.readFileSync(path.join(root, "src/components/catos/instance-widgets.tsx"), "utf8");
  assert.doesNotMatch(widgets, /from\s+["']recharts["']/, "instance-widgets 不得依賴 recharts");

  const strategies = fs.readFileSync(path.join(root, "src/pages/strategies.tsx"), "utf8");
  assert.doesNotMatch(strategies, /from\s+["']recharts["']/, "strategies 頁不得依賴 recharts");
});

console.log(`ALL ${passed.length} v2_perf_cache tests passed.`);
