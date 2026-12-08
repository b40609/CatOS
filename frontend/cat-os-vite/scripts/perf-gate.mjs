#!/usr/bin/env node
/**
 * CatOS 前端效能與行動端 WebKit 硬預算回歸閘門（perf:gate）
 *
 * 用法：
 *   npm --prefix frontend/cat-os-vite run perf:gate
 *   TARGET_URL=http://127.0.0.1:18890/ OUT_JSON=perf_report.json node frontend/cat-os-vite/scripts/perf-gate.mjs
 *
 * 硬預算（任一未過以非零退出碼 1 失敗）：
 *   1. 首屏 JS 解壓總量 <= PERF_BUDGET_JS_KB（預設 650 KB）且首屏 0 KB Recharts
 *   2. 首屏 CLS <= PERF_BUDGET_CLS（預設 0.005）
 *   3. 13 次路由冷／熱切換外殼 100% 保留（零重建）
 *   4. 全螢幕「載入中…」閃爍 = 0
 *   5. 1x 側欄收合與展開雙向 >= 58 fps
 *   6. 0 console / page / HTTP>=400 / WebKit 錯誤
 *   7. WebKit 行動端（390x844）5 頁：0 橫向溢位、可捲動不鎖死、0 小於 16px 輸入框、首幀無桌機側欄
 */
import { createRequire } from "node:module";
import fs from "node:fs";
import path from "node:path";

const require = createRequire(import.meta.url);

function loadPlaywright() {
  const candidates = [
    process.env.PW_PATH,
    "playwright",
    path.join(process.env.APPDATA || "", "npm", "node_modules", "playwright"),
    "C:\\Users\\user\\AppData\\Roaming\\npm\\node_modules\\playwright",
  ].filter(Boolean);

  for (const modPath of candidates) {
    try {
      return require(modPath);
    } catch {
      // try next location
    }
  }
  throw new Error(
    "找不到 playwright 模組，請設定 PW_PATH 或確認全域 npm 已安裝 playwright。",
  );
}

const { chromium, webkit } = loadPlaywright();

const TARGET_URL = process.env.TARGET_URL || "http://127.0.0.1:8770/";
const LABEL = process.env.BENCH_LABEL || "gate";
const BUDGET_JS_KB = Number(process.env.PERF_BUDGET_JS_KB || 650);
const BUDGET_CLS = Number(process.env.PERF_BUDGET_CLS || 0.005);
const BUDGET_SIDEBAR_FPS = Number(process.env.PERF_BUDGET_SIDEBAR_FPS || 58);

async function measureFrameLoop(page, actionFn, settleMs = 380) {
  await page.evaluate(() => {
    if (window.__perfRafId) cancelAnimationFrame(window.__perfRafId);
    window.__perfToken = (window.__perfToken || 0) + 1;
    const tok = window.__perfToken;
    window.__perfFrames = [];
    let last = performance.now();
    function step(now) {
      if (window.__perfToken !== tok) return;
      window.__perfFrames.push(now - last);
      last = now;
      window.__perfRafId = requestAnimationFrame(step);
    }
    window.__perfRafId = requestAnimationFrame(step);
  });
  const t0 = Date.now();
  await actionFn();
  await page.waitForTimeout(settleMs);
  const elapsed = Date.now() - t0;
  const frames = await page.evaluate(() => {
    window.__perfToken = (window.__perfToken || 0) + 1;
    if (window.__perfRafId) {
      cancelAnimationFrame(window.__perfRafId);
      window.__perfRafId = 0;
    }
    return window.__perfFrames.slice(1);
  });
  const maxFrame = frames.length ? Math.max(...frames) : 0;
  const avgFrame = frames.length ? frames.reduce((a, b) => a + b, 0) / frames.length : 0;
  const dropped20 = frames.filter((f) => f > 20).length;
  const dropped33 = frames.filter((f) => f > 33.4).length;
  const jank50 = frames.filter((f) => f > 50).length;
  return {
    elapsedMs: elapsed,
    frameCount: frames.length,
    avgFps: avgFrame > 0 ? Number((1000 / avgFrame).toFixed(1)) : 0,
    maxFrameMs: Number(maxFrame.toFixed(1)),
    dropped20,
    dropped33,
    jank50,
  };
}

async function run() {
  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({ viewport: { width: 1536, height: 864 } });
  const page = await context.newPage();

  const apiCalls = [];
  const apiStarted = [];
  const consoleErrors = [];
  const httpErrors = [];

  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => consoleErrors.push(err.message));
  page.on("request", (req) => {
    const url = req.url();
    if (url.includes("/api/")) {
      const u = new URL(url);
      apiStarted.push(u.pathname + u.search);
    }
  });
  page.on("requestfinished", async (req) => {
    const url = req.url();
    const res = await req.response().catch(() => null);
    if (res && res.status() >= 400 && !url.includes("favicon")) {
      httpErrors.push(`${res.status()} ${url}`);
    }
    if (url.includes("/api/")) {
      const timing = req.timing();
      const u = new URL(url);
      apiCalls.push({
        url: u.pathname + u.search,
        status: res?.status() ?? 0,
        durationMs: timing.responseEnd > 0 ? Math.round(timing.responseEnd - timing.requestStart) : -1,
      });
    }
  });

  await page.addInitScript(() => {
    window.__longTasks = [];
    window.__cls = 0;
    try {
      new PerformanceObserver((list) => {
        for (const e of list.getEntries()) {
          window.__longTasks.push({ start: Math.round(e.startTime), duration: Math.round(e.duration) });
        }
      }).observe({ type: "longtask", buffered: true });
      new PerformanceObserver((list) => {
        for (const e of list.getEntries()) {
          if (!e.hadRecentInput) window.__cls += e.value;
        }
      }).observe({ type: "layout-shift", buffered: true });
    } catch {}
  });

  const navStart = Date.now();
  await page.goto(TARGET_URL, { waitUntil: "networkidle" });
  const navWallMs = Date.now() - navStart;
  await page.waitForTimeout(300);

  const initialMetrics = await page.evaluate(() => {
    const nav = performance.getEntriesByType("navigation")[0];
    const fcp = performance.getEntriesByName("first-contentful-paint")[0];
    const resources = performance.getEntriesByType("resource");
    const jsRes = resources.filter((r) => /\.m?js(\?|$)/.test(r.name));
    const cssRes = resources.filter((r) => /\.css(\?|$)/.test(r.name));
    const fontRes = resources.filter((r) => r.name.includes("fonts.g"));
    const jsNames = jsRes.map((r) => r.name.split("/").pop());
    const hasRechartsInInitial = jsNames.some((n) => (n || "").toLowerCase().includes("recharts"));
    const totalJsDecodedKB = Math.round(jsRes.reduce((a, r) => a + (r.decodedBodySize || 0), 0) / 1024);
    const totalJsTransferKB = Math.round(jsRes.reduce((a, r) => a + (r.transferSize || 0), 0) / 1024);
    const totalCssKB = Math.round(cssRes.reduce((a, r) => a + (r.decodedBodySize || 0), 0) / 1024);
    const domNodes = document.querySelectorAll("*").length;
    let swrSessionKeys = 0;
    try {
      for (let i = 0; i < window.sessionStorage.length; i++) {
        const k = window.sessionStorage.key(i);
        if (k && k.startsWith("catos:swr:v1:")) swrSessionKeys += 1;
      }
    } catch {}
    return {
      fcpMs: fcp ? Math.round(fcp.startTime) : null,
      domInteractiveMs: nav ? Math.round(nav.domInteractive) : null,
      loadEventMs: nav ? Math.round(nav.loadEventEnd) : null,
      jsFiles: jsRes.length,
      jsNames,
      hasRechartsInInitial,
      totalJsDecodedKB,
      totalJsTransferKB,
      totalCssKB,
      externalFontRequests: fontRes.length,
      externalFontDurationMs: Math.round(fontRes.reduce((a, r) => a + r.duration, 0)),
      cls: Number((window.__cls || 0).toFixed(4)),
      longTasks: window.__longTasks,
      tbtMs: window.__longTasks.reduce((a, t) => a + Math.max(0, t.duration - 50), 0),
      domNodes,
      swrSessionKeys,
    };
  });

  // F5 熱重整測試（驗證 sessionStorage SWR 鏡像首幀 0ms 瞬顯，無讀取閃爍）
  await page.reload({ waitUntil: "domcontentloaded" });
  const warmReloadInstant = await page.evaluate(() => {
    const text = document.body?.innerText || "";
    const sawLoading = text.includes("正在讀取四大策略帳本") || text.includes("讀取四大策略帳本中");
    let hasPersistedInstances = false;
    try {
      hasPersistedInstances = Boolean(window.sessionStorage.getItem("catos:swr:v1:portfolio:instances"));
    } catch {}
    return {
      hasPersistedInstances,
      firstFrameNoLoadingPlaceholder: !sawLoading,
      clsAfterReload: Number((window.__cls || 0).toFixed(4)),
    };
  });
  await page.waitForLoadState("networkidle");
  await page.waitForTimeout(200);

  // 標記側欄外殼節點，驗證跨 13 次切頁 100% 保留不卸載（相容 v1 aside 與 v2 側欄容器）
  await page.evaluate(() => {
    const shellEl = document.querySelector("aside") || document.querySelector('[data-v2-sidebar], nav[aria-label*="導覽"]');
    if (shellEl) shellEl.__catosShellId = "ORIGINAL_SHELL";
  });

  const coldRoutes = [
    { to: "/performance", label: "交易績效" },
    { to: "/risk", label: "帳戶風控系統" },
    { to: "/strategies", label: "策略中心" },
    { to: "/backtest", label: "歷史回測" },
    { to: "/pro-chart", label: "專業圖表" },
    { to: "/radar", label: "行情雷達" },
    { to: "/settings", label: "系統設定" },
    { to: "/", label: "帳戶總覽" },
  ];

  async function benchRoutes(passName, routeList) {
    const results = [];
    for (const r of routeList) {
      const apiBefore = apiCalls.length;
      const apiStartedBefore = apiStarted.length;
      await page.evaluate(() => {
        window.__sawFallback = false;
        window.__sawLoadingText = false;
        window.__routeObserver = new MutationObserver(() => {
          const text = document.body.innerText || "";
          if (text.includes("載入中…")) window.__sawFallback = true;
          if (text.includes("正在讀取四大策略帳本") || text.includes("讀取四大策略帳本中")) {
            window.__sawLoadingText = true;
          }
        });
        window.__routeObserver.observe(document.body, { childList: true, subtree: true });
      });

      const perf = await measureFrameLoop(
        page,
        async () => {
          const link = page.locator(`aside a[href="#${r.to}"], nav a[href="#${r.to}"]`).first();
          if (await link.count()) {
            await link.hover();
            await page.waitForTimeout(20);
            await link.click();
          } else {
            await page.evaluate((hash) => {
              window.location.hash = hash;
            }, r.to);
          }
          await page.waitForTimeout(70);
        },
        420,
      );

      const post = await page.evaluate(() => {
        window.__routeObserver?.disconnect();
        const shellEl = document.querySelector("aside") || document.querySelector('[data-v2-sidebar], nav[aria-label*="導覽"]');
        const shellPreserved = shellEl?.__catosShellId === "ORIGINAL_SHELL";
        if (shellEl && !shellPreserved) shellEl.__catosShellId = "ORIGINAL_SHELL";
        return {
          shellPreserved,
          sawFallback: window.__sawFallback,
          sawLoadingText: window.__sawLoadingText,
          domNodes: document.querySelectorAll("*").length,
        };
      });

      const newApis = apiCalls.slice(apiBefore);
      const startedApis = apiStarted.slice(apiStartedBefore);
      results.push({
        pass: passName,
        to: r.to,
        shellPreserved: post.shellPreserved,
        sawFullScreenFallback: post.sawFallback,
        sawDataLoadingFlash: post.sawLoadingText,
        apiStartedCount: startedApis.length,
        apiCount: newApis.length,
        apiTotalMs: newApis.reduce((a, x) => a + Math.max(0, x.durationMs), 0),
        ...perf,
        domNodes: post.domNodes,
      });
    }
    return results;
  }

  const routeSwitchCold = await benchRoutes("cold", coldRoutes);
  const routeSwitchWarm = await benchRoutes("warm", [
    { to: "/strategies", label: "策略中心" },
    { to: "/risk", label: "帳戶風控系統" },
    { to: "/performance", label: "交易績效" },
    { to: "/radar", label: "行情雷達" },
    { to: "/", label: "帳戶總覽" },
  ]);

  // 1x 側欄收合／展開動畫幀率（相容按鈕點擊或 Ctrl+B）
  const collapseBtn = page.locator('button[aria-label*="收合側邊欄"], button[aria-label*="收合側欄"], button[aria-label*="Collapse sidebar"]').first();
  const sidebarCollapse = await measureFrameLoop(
    page,
    async () => {
      if (await collapseBtn.count()) {
        await collapseBtn.click();
      } else {
        await page.keyboard.press("Control+b");
      }
    },
    350,
  );
  const expandBtn = page.locator('button[aria-label*="展開側邊欄"], button[aria-label*="展開側欄"], button[aria-label*="Expand sidebar"]').first();
  const sidebarExpand = await measureFrameLoop(
    page,
    async () => {
      if (await expandBtn.count()) {
        await expandBtn.click();
      } else {
        await page.keyboard.press("Control+b");
      }
    },
    350,
  );

  // 雙鍵直達快捷鍵抽驗（G -> S 跳 /strategies，G -> O 回 /）
  await page.keyboard.press("g");
  await page.waitForTimeout(40);
  await page.keyboard.press("s");
  await page.waitForTimeout(80);
  const chordAfterGS = await page.evaluate(() => window.location.hash);
  await page.keyboard.press("g");
  await page.waitForTimeout(40);
  await page.keyboard.press("o");
  await page.waitForTimeout(80);
  const chordAfterGO = await page.evaluate(() => window.location.hash);

  await browser.close();

  // 行動端 WebKit 巡檢（omnikit-mobile-web：0 溢位、捲動不鎖死、輸入框 >= 16px、首幀無桌機側欄）
  const wkBrowser = await webkit.launch({ headless: true });
  const wkCtx = await wkBrowser.newContext({
    viewport: { width: 390, height: 844 },
    hasTouch: true,
    isMobile: true,
  });
  const wkPage = await wkCtx.newPage();
  const wkErrors = [];
  wkPage.on("console", (m) => {
    if (m.type() === "error") wkErrors.push(m.text());
  });
  wkPage.on("pageerror", (e) => wkErrors.push(e.message));
  await wkPage.addInitScript(() => {
    window.__wkCls = 0;
    window.__wkFirstFrameSawDesktopAside = false;
    const startObs = () => {
      if (!document.documentElement) return;
      const obs = new MutationObserver(() => {
        if (document.querySelector('aside.fixed, aside nav[aria-label="主導覽"]')) {
          window.__wkFirstFrameSawDesktopAside = true;
        }
      });
      window.__wkAsideObs = obs;
      obs.observe(document.documentElement, { childList: true, subtree: true });
    };
    if (document.documentElement) startObs();
    else document.addEventListener("DOMContentLoaded", startObs, { once: true });
    try {
      new PerformanceObserver((list) => {
        for (const e of list.getEntries()) {
          if (!e.hadRecentInput) window.__wkCls += e.value;
        }
      }).observe({ type: "layout-shift", buffered: true });
    } catch {}
  });
  await wkPage.goto(TARGET_URL, { waitUntil: "networkidle" });
  await wkPage.waitForTimeout(260);

  const mobileChecks = [];
  for (const route of ["/", "/strategies", "/pro-chart", "/radar", "/settings"]) {
    if (route !== "/") {
      await wkPage.evaluate((r) => {
        window.location.hash = r;
      }, route);
      await wkPage.waitForTimeout(280);
    }
    const check = await wkPage.evaluate(() => {
      const main = document.querySelector("main[data-app-scroll]") || document.querySelector("main");
      let scrollOk = true;
      if (main && main.scrollHeight > main.clientHeight + 20) {
        const before = main.scrollTop;
        main.scrollTop = 200;
        scrollOk = main.scrollTop > before;
        main.scrollTop = 0;
      } else if (document.scrollingElement && document.scrollingElement.scrollHeight > window.innerHeight + 20) {
        const before = document.scrollingElement.scrollTop;
        document.scrollingElement.scrollTop = 200;
        scrollOk = document.scrollingElement.scrollTop > before;
        document.scrollingElement.scrollTop = 0;
      }
      const inputs = [...document.querySelectorAll("input, select, textarea")];
      const smallInputs = inputs.filter((el) => {
        const style = getComputedStyle(el);
        return style.display !== "none" && style.visibility !== "hidden" && parseFloat(style.fontSize) < 16;
      });
      return {
        overflowX: Math.max(0, document.documentElement.scrollWidth - window.innerWidth),
        scrollOk,
        smallInputsCount: smallInputs.length,
      };
    });
    mobileChecks.push({ route, ...check });
  }

  const mobileMetrics = await wkPage.evaluate(() => ({
    firstFrameSawDesktopAside: window.__wkFirstFrameSawDesktopAside,
    cls: Number((window.__wkCls || 0).toFixed(4)),
    overflowX: Math.max(0, document.documentElement.scrollWidth - window.innerWidth),
  }));
  await wkBrowser.close();

  const allSwitches = [...routeSwitchCold, ...routeSwitchWarm];
  const shellPreservedCount = allSwitches.filter((x) => x.shellPreserved).length;
  const fullScreenFlashes = allSwitches.filter((x) => x.sawFullScreenFallback).length;

  const checks = [
    {
      name: `首屏 JS <= ${BUDGET_JS_KB} KB 且 0 KB Recharts`,
      pass: initialMetrics.totalJsDecodedKB <= BUDGET_JS_KB && !initialMetrics.hasRechartsInInitial,
      actual: `${initialMetrics.totalJsDecodedKB} KB (recharts=${initialMetrics.hasRechartsInInitial})`,
    },
    {
      name: `首屏 CLS <= ${BUDGET_CLS}`,
      pass: initialMetrics.cls <= BUDGET_CLS,
      actual: String(initialMetrics.cls),
    },
    {
      name: `路由切換外殼 100% 保留 (${allSwitches.length}/${allSwitches.length})`,
      pass: shellPreservedCount === allSwitches.length,
      actual: `${shellPreservedCount}/${allSwitches.length}`,
    },
    {
      name: "全螢幕載入閃爍 = 0",
      pass: fullScreenFlashes === 0,
      actual: String(fullScreenFlashes),
    },
    {
      name: `1x 側欄收合/展開 >= ${BUDGET_SIDEBAR_FPS} fps`,
      pass: sidebarCollapse.avgFps >= BUDGET_SIDEBAR_FPS && sidebarExpand.avgFps >= BUDGET_SIDEBAR_FPS,
      actual: `collapse=${sidebarCollapse.avgFps} fps, expand=${sidebarExpand.avgFps} fps`,
    },
    {
      name: "0 console / HTTP>=400 / WebKit 錯誤",
      pass: consoleErrors.length === 0 && httpErrors.length === 0 && wkErrors.length === 0,
      actual: `console=${consoleErrors.length}, http=${httpErrors.length}, webkit=${wkErrors.length}`,
    },
    {
      name: "WebKit 5 頁 0 橫向溢位 / 可捲動 / 0 小輸入框 / 首幀無桌機側欄",
      pass:
        !mobileMetrics.firstFrameSawDesktopAside &&
        mobileChecks.every((c) => c.overflowX === 0 && c.scrollOk && c.smallInputsCount === 0),
      actual: JSON.stringify({
        firstFrameDesktopAside: mobileMetrics.firstFrameSawDesktopAside,
        pages: mobileChecks,
      }),
    },
  ];

  const allPassed = checks.every((c) => c.pass);

  const report = {
    targetUrl: TARGET_URL,
    label: LABEL,
    timestamp: new Date().toISOString(),
    verdict: allPassed ? "PASS" : "FAIL",
    navWallMs,
    initialMetrics,
    warmReloadInstant,
    chordCheck: { afterGS: chordAfterGS, afterGO: chordAfterGO },
    sidebarCollapse,
    sidebarExpand,
    routeSwitchCold,
    routeSwitchWarm,
    mobileMetrics,
    mobileChecks,
    consoleErrors,
    httpErrors,
    wkErrors,
    gateChecks: checks,
  };

  if (process.env.OUT_JSON) {
    fs.writeFileSync(process.env.OUT_JSON, JSON.stringify(report, null, 2));
  }

  console.log(`\n=== CatOS Perf Gate (${TARGET_URL}) ===`);
  console.log(
    `FCP=${initialMetrics.fcpMs}ms | JS=${initialMetrics.totalJsDecodedKB}KB (transfer ${initialMetrics.totalJsTransferKB}KB, files: ${initialMetrics.jsNames.join(", ")}) | DOM=${initialMetrics.domNodes} | CLS=${initialMetrics.cls} | TBT=${initialMetrics.tbtMs}ms`,
  );
  console.log(
    `Warm Reload Instant: persisted=${warmReloadInstant.hasPersistedInstances}, noLoadingFlash=${warmReloadInstant.firstFrameNoLoadingPlaceholder} | Chord G->S=${chordAfterGS}, G->O=${chordAfterGO}`,
  );
  for (const c of checks) {
    console.log(`[${c.pass ? "PASS" : "FAIL"}] ${c.name} -> ${c.actual}`);
  }

  if (!allPassed) {
    process.exit(1);
  }
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
