#!/usr/bin/env node
/**
 * CatOS v2 互動浮層、裁切與真機 UI 自我檢查閘門（check:ui）
 *
 * 專治「單元測試與靜態檢查抓不到的真實視覺／互動裁切 Bug」：
 *   1. 祖先 overflow 裁切偵測（如 overflow-x-auto 強制 overflow-y: auto 切掉下拉選單）
 *   2. 浮層首幀／穩定態飛往左上角 (0, 0) 偵測（useEffect 初值 {0,0} 定位閃爍）
 *   3. 視口外溢偵測（浮層超出瀏覽器上下左右邊界）
 *   4. 遮擋／點擊不可達偵測（elementFromPoint 驗證浮層中心可真實點到）
 *   5. 疊頁籤「+ 疊入為同格頁籤」端對端實測（打開選單 -> 完整可見 -> 點選項目成功疊入 -> 自動關閉）
 *   6. 橫向溢位 = 0、行動端 WebKit 輸入框 >= 16px、0 console / page / HTTP>=400 錯誤
 *
 * 嚴格唯讀保護：自動攔截所有非 GET/HEAD 的 /api/** 寫入請求，絕不影響運行中模擬盤。
 *
 * 用法：
 *   npm --prefix frontend/cat-os-vite run check:ui
 *   TARGET_URL=http://127.0.0.1:8770/ SHOT_DIR=./shots node frontend/cat-os-vite/scripts/ui-self-check.mjs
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
      // try next candidate
    }
  }
  throw new Error("找不到 playwright 模組，請設定 PW_PATH 或確認全域 npm 已安裝 playwright。");
}

const { chromium, webkit } = loadPlaywright();

const TARGET_URL = process.env.TARGET_URL || "http://127.0.0.1:8770/";
const OUT_JSON = process.env.OUT_JSON || "";
const SHOT_DIR = process.env.SHOT_DIR || "";

async function installReadOnlyGuard(page) {
  await page.route("**/api/**", async (route) => {
    const method = route.request().method();
    if (method !== "GET" && method !== "HEAD") {
      await route.abort("blockedbyclient");
      return;
    }
    await route.continue();
  });
}

function attachErrorCollector(page, bucket, prefix) {
  page.on("pageerror", (err) => bucket.push(`${prefix} pageerror: ${err.message}`));
  page.on("console", (msg) => {
    if (msg.type() === "error") {
      bucket.push(`${prefix} console.error: ${msg.text()}`);
    }
  });
  page.on("response", (res) => {
    if (res.status() >= 400 && !res.url().includes("favicon")) {
      bucket.push(`${prefix} HTTP ${res.status()}: ${res.url()}`);
    }
  });
}

const INJECT_AUDIT_HELPERS = () => {
  window.__catosUiAudit = {
    inspectNewOverlays(triggerRect, knownNodesSet) {
      const vw = window.innerWidth;
      const vh = window.innerHeight;
      const isClip = (v) => v === "hidden" || v === "clip" || v === "auto" || v === "scroll";
      const isFixedCB = (cs) =>
        (cs.transform && cs.transform !== "none") ||
        (cs.filter && cs.filter !== "none") ||
        (cs.perspective && cs.perspective !== "none") ||
        (cs.backdropFilter && cs.backdropFilter !== "none") ||
        (cs.contain && /(layout|paint|strict|content)/.test(cs.contain));

      const computeClippedBox = (el) => {
        const r = el.getBoundingClientRect();
        const pos = getComputedStyle(el).position;
        let left = Math.max(0, r.left);
        let top = Math.max(0, r.top);
        let right = Math.min(vw, r.right);
        let bottom = Math.min(vh, r.bottom);
        const clippers = [];

        let inClipChain = pos !== "fixed";
        let anc = el.parentElement;
        while (anc && anc !== document.body && anc !== document.documentElement) {
          const cs = getComputedStyle(anc);
          if (!inClipChain && isFixedCB(cs)) inClipChain = true;
          if (inClipChain) {
            const clipX = isClip(cs.overflowX);
            const clipY = isClip(cs.overflowY);
            if (clipX || clipY) {
              const ar = anc.getBoundingClientRect();
              const prevW = Math.max(0, right - left);
              const prevH = Math.max(0, bottom - top);
              if (clipX) {
                left = Math.max(left, ar.left);
                right = Math.min(right, ar.right);
              }
              if (clipY) {
                top = Math.max(top, ar.top);
                bottom = Math.min(bottom, ar.bottom);
              }
              const newW = Math.max(0, right - left);
              const newH = Math.max(0, bottom - top);
              if (newW < prevW - 1 || newH < prevH - 1) {
                clippers.push({
                  tag: anc.tagName.toLowerCase(),
                  testid: anc.getAttribute("data-testid") || null,
                  overflowX: cs.overflowX,
                  overflowY: cs.overflowY,
                  rect: {
                    left: Math.round(ar.left),
                    top: Math.round(ar.top),
                    right: Math.round(ar.right),
                    bottom: Math.round(ar.bottom),
                    w: Math.round(ar.width),
                    h: Math.round(ar.height),
                  },
                });
              }
            }
          }
          anc = anc.parentElement;
        }

        const visW = Math.max(0, right - left);
        const visH = Math.max(0, bottom - top);
        const rawArea = Math.max(1, r.width * r.height);
        return {
          raw: {
            left: Math.round(r.left),
            top: Math.round(r.top),
            right: Math.round(r.right),
            bottom: Math.round(r.bottom),
            w: Math.round(r.width),
            h: Math.round(r.height),
          },
          visible: {
            left: Math.round(left),
            top: Math.round(top),
            right: Math.round(right),
            bottom: Math.round(bottom),
            w: Math.round(visW),
            h: Math.round(visH),
          },
          visibleRatio: Number(((visW * visH) / rawArea).toFixed(3)),
          viewportOverflow: {
            left: Math.round(Math.max(0, -r.left)),
            top: Math.round(Math.max(0, -r.top)),
            right: Math.round(Math.max(0, r.right - vw)),
            bottom: Math.round(Math.max(0, r.bottom - vh)),
          },
          clippers,
        };
      };

      const isBackdropWrapper = (el, r) => {
        const covers = r.width >= vw - 4 && r.height >= vh - 4;
        if (!covers) return false;
        const role = el.getAttribute("role");
        return role !== "dialog" && role !== "menu" && role !== "listbox";
      };

      const candidates = [];
      for (const el of document.querySelectorAll("*")) {
        if (knownNodesSet && knownNodesSet.has(el)) continue;
        const cs = getComputedStyle(el);
        if (cs.display === "none" || cs.visibility === "hidden" || Number(cs.opacity) < 0.05) continue;
        if (cs.pointerEvents === "none") continue;
        const role = el.getAttribute("role");
        const isFloat = cs.position === "absolute" || cs.position === "fixed";
        const isSemantic = role === "dialog" || role === "menu" || role === "listbox";
        if (!isFloat && !isSemantic) continue;
        const r = el.getBoundingClientRect();
        if (r.width < 40 || r.height < 24) continue;
        if (isBackdropWrapper(el, r)) continue;
        candidates.push(el);
      }

      const candSet = new Set(candidates);
      const out = [];
      for (const el of candidates) {
        let p = el.parentElement;
        let nested = false;
        while (p) {
          if (candSet.has(p)) {
            nested = true;
            break;
          }
          p = p.parentElement;
        }
        if (nested) continue;

        const cs = getComputedStyle(el);
        const box = computeClippedBox(el);
        const trigX = triggerRect ? triggerRect.x ?? triggerRect.left ?? 0 : 0;
        const trigY = triggerRect ? triggerRect.y ?? triggerRect.top ?? 0 : 0;
        const isAtOrigin =
          box.raw.left <= 2 &&
          box.raw.top <= 2 &&
          box.raw.w < vw - 20 &&
          box.raw.h < vh - 20 &&
          triggerRect != null &&
          (trigX > 100 || trigY > 100);

        let hitCheck = "zero_visible_area";
        if (box.visible.w >= 4 && box.visible.h >= 4) {
          const cx = box.visible.left + box.visible.w / 2;
          const cy = box.visible.top + box.visible.h / 2;
          const hit = document.elementFromPoint(cx, cy);
          hitCheck = hit && (el === hit || el.contains(hit))
            ? "ok"
            : `occluded_by:${hit?.tagName || "null"}.${String(hit?.className || "").slice(0, 40)}`;
        }

        out.push({
          tag: el.tagName.toLowerCase(),
          role: el.getAttribute("role"),
          testid: el.getAttribute("data-testid"),
          text: (el.innerText || "").replace(/\s+/g, " ").trim().slice(0, 80),
          position: cs.position,
          zIndex: cs.zIndex,
          box,
          isAtOrigin,
          hitCheck,
        });
      }
      return out;
    },

    checkLayoutHealth(isMobile) {
      const vw = window.innerWidth;
      const docOverflowX = Math.max(0, document.documentElement.scrollWidth - vw);
      const smallInputs = [];
      if (isMobile) {
        for (const el of document.querySelectorAll("input, textarea, select")) {
          const r = el.getBoundingClientRect();
          if (r.width === 0 || r.height === 0) continue;
          const cs = getComputedStyle(el);
          if (cs.display === "none" || cs.visibility === "hidden") continue;
          const fs = parseFloat(cs.fontSize);
          if (Number.isFinite(fs) && fs < 15.9) {
            smallInputs.push({ tag: el.tagName, type: el.getAttribute("type"), fontSize: fs });
          }
        }
      }
      return { docOverflowX, smallInputs };
    },
  };
};

async function verifyTrigger(page, label, locator, { expectOverlay = true, shotName = "" } = {}) {
  const count = await locator.count();
  if (!count) return { label, status: "skipped", reason: "not_found", issues: [] };
  const target = locator.first();
  const vis = await target.isVisible().catch(() => false);
  if (!vis) return { label, status: "skipped", reason: "not_visible", issues: [] };

  const triggerRect = await target.boundingBox();
  await page.evaluate(() => {
    window.__prevOverlaySnapshot = new Set(document.querySelectorAll("*"));
  });

  await target.click({ timeout: 3000 });

  let overlays = [];
  let originFlashDetected = false;
  for (let i = 0; i < 8; i++) {
    await page.waitForTimeout(90);
    const snap = await page.evaluate(
      (tRect) => window.__catosUiAudit.inspectNewOverlays(tRect, window.__prevOverlaySnapshot),
      triggerRect,
    );
    if (snap.some((o) => o.isAtOrigin)) {
      originFlashDetected = true;
    }
    if (snap.length > 0) {
      overlays = snap;
      await page.waitForTimeout(160);
      overlays = await page.evaluate(
        (tRect) => window.__catosUiAudit.inspectNewOverlays(tRect, window.__prevOverlaySnapshot),
        triggerRect,
      );
      break;
    }
  }
  await page.evaluate(() => {
    delete window.__prevOverlaySnapshot;
  });

  const issues = [];
  if (expectOverlay && overlays.length === 0) {
    issues.push({ type: "NO_OVERLAY_OPENED" });
  }
  if (originFlashDetected) {
    issues.push({ type: "ORIGIN_FLASH_0_0", triggerRect });
  }
  for (const ov of overlays) {
    if (ov.box.visibleRatio < 0.9) {
      issues.push({
        type: "ANCESTOR_CLIPPED",
        visibleRatio: ov.box.visibleRatio,
        raw: ov.box.raw,
        visible: ov.box.visible,
        clippers: ov.box.clippers,
        text: ov.text,
      });
    }
    const vo = ov.box.viewportOverflow;
    if (vo.left > 2 || vo.top > 2 || vo.right > 2 || vo.bottom > 2) {
      issues.push({ type: "VIEWPORT_OVERFLOW", viewportOverflow: vo, raw: ov.box.raw, text: ov.text });
    }
    if (ov.isAtOrigin) {
      issues.push({ type: "ORIGIN_TELEPORT_0_0", raw: ov.box.raw, triggerRect, text: ov.text });
    }
    if (ov.hitCheck !== "ok") {
      issues.push({ type: "OCCLUDED_OR_INVISIBLE", hitCheck: ov.hitCheck, raw: ov.box.raw, visible: ov.box.visible, text: ov.text });
    }
  }

  if (SHOT_DIR && (issues.length > 0 || shotName)) {
    fs.mkdirSync(SHOT_DIR, { recursive: true });
    const file = shotName || `fail-${label.replace(/[^a-zA-Z0-9_-]+/g, "_")}.png`;
    await page.screenshot({ path: path.join(SHOT_DIR, file) });
  }

  await page.keyboard.press("Escape").catch(() => {});
  await page.waitForTimeout(140);
  await page.mouse.click(4, 4).catch(() => {});
  await page.waitForTimeout(140);

  return {
    label,
    status: issues.length === 0 ? "pass" : "fail",
    overlayCount: overlays.length,
    issues,
  };
}

async function run() {
  const report = {
    targetUrl: TARGET_URL,
    timestamp: new Date().toISOString(),
    desktop: [],
    mobile: [],
    layoutHealth: [],
    errors: [],
  };

  // ==================== 1. 桌機 Chromium ====================
  const browser = await chromium.launch({ headless: true });
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await ctx.newPage();
  await installReadOnlyGuard(page);
  attachErrorCollector(page, report.errors, "desktop");

  await page.goto(TARGET_URL, { waitUntil: "networkidle" });
  await page.waitForTimeout(500);
  await page.evaluate(INJECT_AUDIT_HELPERS);
  report.layoutHealth.push({
    route: "/ (desktop)",
    ...(await page.evaluate(() => window.__catosUiAudit.checkLayoutHealth(false))),
  });

  // 切到全開 7 卡（3A 分頁疊合）並關 1 張頁籤，使所有疊合頁籤列出現「+ 疊入為同格頁籤」鈕
  await page.keyboard.press("Alt+m");
  await page.waitForTimeout(320);
  const full7Btn = page.locator("button").filter({ hasText: "全開 7 卡" }).first();
  if (await full7Btn.count()) {
    await full7Btn.click();
    await page.waitForTimeout(420);
  }
  await page.keyboard.press("Escape");
  await page.waitForTimeout(240);

  const closeTabBtns = page.locator('button[data-tab-action="close"]');
  if (await closeTabBtns.count()) {
    await closeTabBtns.last().click({ force: true });
    await page.waitForTimeout(280);
  }

  // (A) 疊頁籤「+ 疊入為同格頁籤」逐一驗證（涵蓋上排與下排窗格）
  const addTabButtons = page.locator('button[data-tab-action="add"]');
  const addTabCount = await addTabButtons.count();
  for (let i = 0; i < Math.min(addTabCount, 2); i++) {
    report.desktop.push(
      await verifyTrigger(page, `tabbar:add-card-menu[${i}]`, addTabButtons.nth(i), {
        expectOverlay: true,
        shotName: i === 0 ? "verify-tabbar-add-menu-top.png" : "verify-tabbar-add-menu-bottom.png",
      }),
    );
  }

  // 端對端驗證：點「+」後實際點擊第一個選單項疊入卡片，確認頁籤數 +1 且選單自動關閉
  if (addTabCount > 0) {
    const beforeTabs = await page.locator("[data-tab-card-id]").count();
    await addTabButtons.first().click();
    await page.waitForTimeout(180);
    const menuItem = page.locator('[data-testid="leaf-tab-add-menu"] [role="menuitem"]').first();
    const itemVis = await menuItem.isVisible().catch(() => false);
    const issues = [];
    if (!itemVis) {
      issues.push({ type: "MENUITEM_NOT_VISIBLE" });
    } else {
      await menuItem.click();
      await page.waitForTimeout(250);
      const afterTabs = await page.locator("[data-tab-card-id]").count();
      const stillOpen = await page.locator('[data-testid="leaf-tab-add-menu"]').count();
      if (afterTabs !== beforeTabs + 1) {
        issues.push({ type: "STACK_CARD_FAILED", beforeTabs, afterTabs });
      }
      if (stillOpen > 0) {
        issues.push({ type: "MENU_NOT_CLOSED_AFTER_SELECT" });
      }
    }
    report.desktop.push({
      label: "tabbar:add-card-e2e-select",
      status: issues.length === 0 ? "pass" : "fail",
      overlayCount: itemVis ? 1 : 0,
      issues,
    });
  }

  // (B) 總覽全卡與頂欄浮層／彈窗
  const overviewChecks = [
    ["equity:chart-layers", 'button[aria-label*="圖層"], button[aria-label*="Chart layers"]'],
    ["allocation:style-popover", '[data-testid="v2-allocation-style-trigger"]'],
    ["strategies:add-bot-modal", 'button[aria-label*="新增本機檢視分組"]'],
    ["topbar:notifications", 'button[aria-label*="通知"]'],
    ["topbar:layout-drawer", 'button[aria-label*="版面"]'],
    ["topbar:settings", 'button[aria-label*="設定"]'],
    ["topbar:command-palette", 'button[aria-label*="快速搜尋"]'],
  ];
  for (const [label, sel] of overviewChecks) {
    report.desktop.push(await verifyTrigger(page, label, page.locator(sel), { expectOverlay: true }));
  }

  // (C) 子頁所有 aria-haspopup / combobox 下拉與浮層
  const subpages = ["/strategies", "/backtest", "/optimization", "/validation", "/pro-chart", "/radar", "/performance", "/risk"];
  for (const route of subpages) {
    await page.goto(`${TARGET_URL.replace(/\/$/, "")}/#${route}`, { waitUntil: "networkidle" });
    await page.waitForTimeout(380);
    await page.evaluate(INJECT_AUDIT_HELPERS);
    report.layoutHealth.push({
      route: `${route} (desktop)`,
      ...(await page.evaluate(() => window.__catosUiAudit.checkLayoutHealth(false))),
    });
    const triggers = page.locator('button[aria-haspopup], [role="combobox"]');
    const n = Math.min(await triggers.count(), 8);
    for (let i = 0; i < n; i++) {
      const btn = triggers.nth(i);
      const txt = ((await btn.innerText().catch(() => "")) || (await btn.getAttribute("aria-label")) || `idx-${i}`)
        .replace(/\s+/g, " ")
        .trim()
        .slice(0, 28);
      report.desktop.push(await verifyTrigger(page, `${route}:popup[${i}]:${txt}`, btn, { expectOverlay: false }));
    }
  }
  await browser.close();

  // ==================== 2. 手機 WebKit (390×844) ====================
  const wBrowser = await webkit.launch({ headless: true });
  const wCtx = await wBrowser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
  const wPage = await wCtx.newPage();
  await installReadOnlyGuard(wPage);
  attachErrorCollector(wPage, report.errors, "mobile-webkit");

  await wPage.goto(TARGET_URL, { waitUntil: "networkidle" });
  await wPage.waitForTimeout(500);
  await wPage.evaluate(INJECT_AUDIT_HELPERS);
  report.layoutHealth.push({
    route: "/ (mobile-webkit)",
    ...(await wPage.evaluate(() => window.__catosUiAudit.checkLayoutHealth(true))),
  });

  const mobileTargets = [
    ["mobile:equity:chart-layers", 'button[aria-label*="圖層"], button[aria-label*="Chart layers"]', "verify-mobile-equity-layers.png"],
    ["mobile:allocation:style-popover", '[data-testid="v2-allocation-style-trigger"]', "verify-mobile-alloc-style.png"],
  ];
  for (const [label, sel, shotName] of mobileTargets) {
    const loc = wPage.locator(sel).first();
    if (await loc.count()) {
      await loc.scrollIntoViewIfNeeded().catch(() => {});
      await wPage.waitForTimeout(220);
      report.mobile.push(await verifyTrigger(wPage, label, loc, { expectOverlay: true, shotName }));
    }
  }
  await wBrowser.close();

  // ==================== 3. 彙整與 Pass/Fail 閘門 ====================
  const desktopFails = report.desktop.filter((x) => x.status === "fail");
  const mobileFails = report.mobile.filter((x) => x.status === "fail");
  const layoutFails = report.layoutHealth.filter(
    (x) => x.docOverflowX > 0 || (x.smallInputs && x.smallInputs.length > 0),
  );

  const summary = {
    passed: desktopFails.length === 0 && mobileFails.length === 0 && layoutFails.length === 0 && report.errors.length === 0,
    desktopTotal: report.desktop.length,
    desktopFailed: desktopFails.length,
    mobileTotal: report.mobile.length,
    mobileFailed: mobileFails.length,
    layoutFailed: layoutFails.length,
    errorCount: report.errors.length,
    desktopFails,
    mobileFails,
    layoutFails,
    errors: report.errors,
  };

  if (OUT_JSON) {
    fs.writeFileSync(OUT_JSON, JSON.stringify({ summary, report }, null, 2));
  }

  console.log(JSON.stringify(summary, null, 2));
  if (!summary.passed) {
    process.exit(1);
  }
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
