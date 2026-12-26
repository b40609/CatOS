// 實機瀏覽器驗證：桌機 Chromium（1440x900）與手機 WebKit（390x844）核對 EnableDialog
// 在缺行情時隱藏部位與保證金估算、停用啟用鍵、顯示風險說明且零橫向溢位；完整行情時恢復顯示與啟用。
import assert from "node:assert/strict";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { build } from "vite";

const frontend = fileURLToPath(new URL("..", import.meta.url));
const require = createRequire(import.meta.url);

function loadPlaywright() {
  const candidates = [
    process.env.PW_PATH,
    "playwright",
    path.join(os.homedir(), "AppData", "Roaming", "npm", "node_modules", "playwright"),
  ].filter(Boolean);
  for (const mod of candidates) {
    try {
      return require(mod);
    } catch {
      // try next
    }
  }
  throw new Error("找不到 playwright 模組（可透過 PW_PATH 指定）");
}

const { chromium, webkit } = loadPlaywright();

async function bundleDialogFixture(tmpDir) {
  const entry = path.join(tmpDir, "dialog-entry.tsx");
  await fs.writeFile(
    entry,
    `
import React from "react";
import { createRoot } from "react-dom/client";
import "${path.join(frontend, "src/v2/v2.css").replace(/\\/g, "/")}";
import { EnableDialog } from "${path.join(frontend, "src/components/catos/instance-dialogs.tsx").replace(/\\/g, "/")}";

const instance = {
  strategy_id: "donchian_ens_9",
  label: "九幣日線唐奇安集成",
  state: "stopped",
  stop_mode: "flatten",
  alloc_pct: "30",
  multiplier: "1.0",
  pnl_usdt: "0",
  pnl_curve: [],
  last_qty: {},
  last_marks: {},
  pending_run: false,
  sessions: [],
  meta: {
    name: "九幣日線唐奇安集成",
    summary: "九幣 9 週期趨勢通道集成",
    schedule: "每天 08:05",
  },
};

createRoot(document.getElementById("root")!).render(
  React.createElement(EnableDialog, {
    instance: instance as never,
    open: true,
    onOpenChange: () => {},
    onDone: () => {},
    usedPct: "0",
  }),
);
`,
    "utf8",
  );
  const outDir = path.join(tmpDir, "dist");
  await build({
    configFile: false,
    root: frontend,
    logLevel: "silent",
    plugins: [react(), tailwindcss()],
    resolve: { alias: { "@": path.join(frontend, "src") } },
    build: {
      outDir,
      emptyOutDir: true,
      rollupOptions: {
        input: entry,
        output: {
          entryFileNames: "dialog-fixture.js",
          assetFileNames: "dialog-fixture[extname]",
          inlineDynamicImports: true,
        },
      },
    },
  });
  const js = await fs.readFile(path.join(outDir, "dialog-fixture.js"), "utf8");
  let css = "";
  try {
    css = await fs.readFile(path.join(outDir, "dialog-fixture.css"), "utf8");
  } catch {
    css = "";
  }
  return { js, css };
}

async function runCheck(engine, width, height, bundle, screensDir) {
  const executablePath = engine === webkit ? process.env.CATOS_WEBKIT || undefined : process.env.CATOS_CHROME || undefined;
  const browser = await engine.launch({ headless: true, executablePath });
  try {
    const page = await browser.newPage({ viewport: { width, height } });
    const unexpected = [];
    page.on("pageerror", (e) => unexpected.push(`pageerror:${e.message}`));
    page.on("console", (msg) => {
      if (msg.type() === "error") unexpected.push(`console:${msg.text()}`);
    });
    await page.route("**/*", (route) => {
      const url = new URL(route.request().url());
      if (url.origin === "http://127.0.0.1:18974") {
        if (url.pathname === "/") {
          return route.fulfill({
            contentType: "text/html; charset=utf-8",
            body: `<!doctype html><html lang="zh-Hant" class="dark"><head><meta charset="utf-8"/><meta name="viewport" content="width=device-width,initial-scale=1"/><link rel="stylesheet" href="/dialog-fixture.css"/></head><body class="bg-background text-foreground"><div id="root"></div><script type="module" src="/dialog-fixture.js"></script></body></html>`,
          });
        }
        if (url.pathname === "/dialog-fixture.js") {
          return route.fulfill({ contentType: "text/javascript; charset=utf-8", body: bundle.js });
        }
        if (url.pathname === "/dialog-fixture.css") {
          return route.fulfill({ contentType: "text/css; charset=utf-8", body: bundle.css });
        }
        if (url.pathname.endsWith("/preview")) {
          const ok = route.request().postDataJSON().alloc_pct === "20";
          return route.fulfill({
            json: ok
              ? {
                  strategy_id: "donchian_ens_9",
                  alloc_pct: "20",
                  multiplier: "1",
                  can_enable: true,
                  data_source: "okx_local_archive",
                  data_source_label: "本機 OKX 真實歷史歸檔",
                  errors: [],
                  spot_permission_missing: false,
                  alloc_used_by_others_pct: "0",
                  equity_usdt: "10000",
                  equity_source: "okx_demo_cache",
                  capital_usdt: "2000",
                  gross_usdt: "1800",
                  est_margin_usdt: "600",
                  signal_as_of_utc: "2026-12-25",
                  legs: [{ inst_id: "BTC-USDT-SWAP", side: "long", notional_usdt: "1800" }],
                }
              : {
                  strategy_id: "donchian_ens_9",
                  alloc_pct: "30",
                  multiplier: "1",
                  can_enable: false,
                  data_source: "synthetic_fallback",
                  data_source_label: "內建 420 日確定性體驗樣本",
                  errors: [
                    "缺少完整的 OKX 真實歷史行情（目前為範例資料），無法啟用策略。請先在專案資料夾執行：.venv\\Scripts\\python.exe -B tools\\fetch_okx_multi_research.py --output-dir data\\okx\\btcdom-research --days 1825 --spot-ids BTC-USDT DOGE-USDT LINK-USDT --resume；下載完成後重新啟動 CatOS 再啟用。",
                  ],
                  spot_permission_missing: false,
                  alloc_used_by_others_pct: "0",
                  equity_usdt: "10000",
                  equity_source: "config_total_capital",
                  capital_usdt: "3000",
                  gross_usdt: null,
                  est_margin_usdt: null,
                  signal_as_of_utc: null,
                  legs: [],
                },
          });
        }
      }
      unexpected.push(`network:${url.href}`);
      return route.abort();
    });

    await page.goto("http://127.0.0.1:18974/");
    await page.getByText(/缺少完整的 OKX 真實歷史行情/).waitFor({ timeout: 10000 });
    const blockedText = await page.locator("body").innerText();
    assert.doesNotMatch(blockedText, /第一次會建立的部位|所需保證金|估算持倉價值/);
    assert.match(blockedText, /docs\/risk-disclosure\.md/);
    const enableBtn = page.getByRole("button", { name: "啟用", exact: true });
    assert.ok(await enableBtn.isDisabled(), "缺行情時啟用鍵應停用");

    const overflowBlocked = await page.evaluate(() => {
      const inp = document.querySelector('input[aria-label="自訂資金占比"]');
      return {
        docOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
        inputFontPx: inp ? parseFloat(getComputedStyle(inp).fontSize) : 0,
      };
    });
    assert.ok(overflowBlocked.docOverflow <= 0, `缺行情橫向溢位=${overflowBlocked.docOverflow}`);
    if (width < 640) {
      assert.ok(overflowBlocked.inputFontPx >= 16, `手機輸入框字級=${overflowBlocked.inputFontPx}`);
    }
    const blockedShot = path.join(screensDir, `enable-blocked-${engine.name()}-${width}x${height}.png`);
    await page.screenshot({ path: blockedShot, fullPage: false });

    await page.getByRole("button", { name: "20%", exact: true }).click();
    await page.getByText("第一次會建立的部位").waitFor({ timeout: 10000 });
    assert.ok(await page.getByText("所需保證金").isVisible());
    assert.ok(await enableBtn.isEnabled(), "完整行情時啟用鍵應可用");
    const readyShot = path.join(screensDir, `enable-ready-${engine.name()}-${width}x${height}.png`);
    await page.screenshot({ path: readyShot, fullPage: false });

    assert.deepEqual(unexpected, [], `不應有頁面或網路錯誤：${unexpected.join("; ")}`);
    console.log("PASS", engine.name(), `${width}x${height}`, blockedShot, readyShot);
  } finally {
    await browser.close();
  }
}

const tmpDir = await fs.mkdtemp(path.join(os.tmpdir(), "catos-newcomer-browser-"));
const screensDir = process.env.CATOS_SCREENS || path.join(os.tmpdir(), "catos-newcomer-screens");
await fs.mkdir(screensDir, { recursive: true });
try {
  const bundle = await bundleDialogFixture(tmpDir);
  await runCheck(chromium, 1440, 900, bundle, screensDir);
  await runCheck(webkit, 390, 844, bundle, screensDir);
} finally {
  await fs.rm(tmpDir, { recursive: true, force: true });
}
