#!/usr/bin/env node
/**
 * CatOS v2 三合一自動化 UI 自我檢查閘門（check:ui）
 *
 * 結合業界三層實證防呆機制（純本機原生 Playwright，零 Docker／WSL／付費 API）：
 *   1. Bombadil 風格自主探索＋5 條全域不變量：
 *      - 自動發現每個頁面上所有安全互動元件（按鈕、分頁、下拉、開關、疊頁籤「＋」鈕）逐一點擊探索
 *      - 每一步同步檢查：
 *        (a) 祖先 overflow 裁切偵測（任何新展開浮層可見比例必須 >= 90%）
 *        (b) 首幀／穩定態 (0, 0) 飛角偵測（點選前啟動 rAF 逐幀取樣，連 1 幀閃爍也攔截）
 *        (c) 視口外溢偵測（上下左右 <= 2px）與點擊可達性（elementFromPoint 無遮擋）
 *        (d) 頁面零橫向溢位、行動端輸入框 >= 16px、0 console / page / HTTP>=400 錯誤
 *        (e) 疊頁籤「＋ 疊入為同格頁籤」端對端實測（開啟 → 完整可見 → 點選疊回 → 自動關閉）
 *   2. @axe-core/playwright 無障礙與對比度自動稽核（WCAG 2.1 / 2.2 AA）：
 *      - critical / serious 違規直接判定失敗；moderate / minor 完整列報不吞掉
 *   3. Playwright 視覺基準回歸比對（pixelmatch + pngjs）：
 *      - 凍結動畫並以 mask 遮罩即時行情／權益／時間等動態數字，專抓佈局跑版、標頭錯位與裁切
 *      - 首次或刻意改版後跑 `UPDATE_BASELINES=1 npm --prefix frontend/cat-os-vite run check:ui` 更新基準圖
 *
 * 嚴格唯讀保護：網路層自動攔截所有非 GET/HEAD 的 /api/** 寫入請求，絕不影響運行中模擬盤。
 */
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import AxeBuilder from "@axe-core/playwright";
import pixelmatch from "pixelmatch";
import { PNG } from "pngjs";
import { loadPlaywright } from "./load-playwright.mjs";

const { chromium, webkit } = loadPlaywright();

const ROOT = fileURLToPath(new URL("..", import.meta.url));
const BASELINE_DIR = path.join(ROOT, "tests", "visual-baselines");
const DIFF_DIR = process.env.DIFF_DIR || path.join(os.tmpdir(), "catos-ui-check-diffs");
const TARGET_URL = process.env.TARGET_URL || "http://127.0.0.1:8770/";
const OUT_JSON = process.env.OUT_JSON || "";
const SHOT_DIR = process.env.SHOT_DIR || "";
const UPDATE_BASELINES = process.env.UPDATE_BASELINES === "1";
const SKIP_VISUAL = process.env.SKIP_VISUAL === "1";
const SKIP_AXE = process.env.SKIP_AXE === "1";
const MAX_VISUAL_DIFF_RATIO = Number(process.env.MAX_VISUAL_DIFF_RATIO || "0.015");

// 自主探索安全排除詞：避免點到會觸發寫入／重置／切換實盤／發起任務／導航離頁的操作鈕（網路層亦已雙重鎖死非 GET）
const UNSAFE_CLICK_RE =
  /平倉|停止|暫停|啟用|啟動|刪除|清除|解除|觸發|重設|恢復預設|套用|儲存|確認|送出|撤銷|下單|取消委託|覆蓋|重啟|復原|清空|匯入|匯出|複製|登出|發起|執行|同步|預檢|返回|重新整理|OKX 實盤|實盤|Kill|Stop|Pause|Start|Enable|Disable|Delete|Remove|Reset|Clear|Submit|Confirm|Flatten|Cancel|Import|Export|Copy/i;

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
        // 排除 Sonner toast 提示條（出現在角落且不屬觸發鈕展開的浮層）
        if (el.closest("[data-sonner-toaster]") || el.hasAttribute("data-sonner-toast")) continue;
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

    // 在點擊前就啟動 rAF 取樣，攔截 lazy mount 首幀閃在 (0, 0) 的瞬時缺陷
    startOriginFlashMonitor(triggerRect, knownNodesSet) {
      window.__originFlashHits = [];
      window.__originFlashRunning = true;
      let frames = 0;
      const tick = () => {
        if (!window.__originFlashRunning || frames++ > 28) return;
        const overlays = window.__catosUiAudit.inspectNewOverlays(triggerRect, knownNodesSet);
        for (const ov of overlays) {
          if (ov.isAtOrigin) {
            window.__originFlashHits.push({ frame: frames, raw: ov.box.raw, text: ov.text });
          }
        }
        requestAnimationFrame(tick);
      };
      requestAnimationFrame(tick);
    },

    stopOriginFlashMonitor() {
      window.__originFlashRunning = false;
      const hits = window.__originFlashHits || [];
      delete window.__originFlashHits;
      return hits;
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

async function dismissAllOverlays(page) {
  for (let i = 0; i < 2; i++) {
    await page.keyboard.press("Escape").catch(() => {});
    await page.waitForTimeout(90);
  }
  // 僅當仍有打開的 dialog/menu/listbox 且非置中禁暗幕彈窗時，嘗試點關閉鈕或空白處
  const closeBtn = page.locator('[role="dialog"] button[aria-label*="關閉"], [role="dialog"] button[aria-label*="Close"]').first();
  if (await closeBtn.isVisible().catch(() => false)) {
    await closeBtn.click({ timeout: 1500 }).catch(() => {});
    await page.waitForTimeout(120);
  }
  await page.mouse.click(4, 4).catch(() => {});
  await page.waitForTimeout(100);
}

async function verifyTrigger(page, label, locator, { expectOverlay = false, shotName = "", isMobile = false } = {}) {
  const count = await locator.count();
  if (!count) return { label, status: "skipped", reason: "not_found", issues: [] };
  const target = locator.first();
  const vis = await target.isVisible().catch(() => false);
  if (!vis) return { label, status: "skipped", reason: "not_visible", issues: [] };

  const triggerRect = await target.boundingBox();
  if (!triggerRect || triggerRect.width < 2 || triggerRect.height < 2) {
    return { label, status: "skipped", reason: "zero_box", issues: [] };
  }

  await page.evaluate((tRect) => {
    window.__prevOverlaySnapshot = new Set(document.querySelectorAll("*"));
    window.__catosUiAudit.startOriginFlashMonitor(tRect, window.__prevOverlaySnapshot);
  }, triggerRect);

  await target.click({ timeout: 3000 }).catch(() => {});

  let overlays = [];
  for (let i = 0; i < (expectOverlay ? 8 : 3); i++) {
    await page.waitForTimeout(90);
    const snap = await page.evaluate(
      (tRect) => window.__catosUiAudit.inspectNewOverlays(tRect, window.__prevOverlaySnapshot),
      triggerRect,
    );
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

  const originFlashHits = await page.evaluate(() => {
    const hits = window.__catosUiAudit.stopOriginFlashMonitor();
    delete window.__prevOverlaySnapshot;
    return hits;
  });

  const healthAfter = await page.evaluate((mob) => window.__catosUiAudit.checkLayoutHealth(mob), isMobile);

  const issues = [];
  if (expectOverlay && overlays.length === 0) {
    issues.push({ type: "NO_OVERLAY_OPENED" });
  }
  if (originFlashHits.length > 0) {
    issues.push({ type: "ORIGIN_FLASH_0_0", triggerRect, sample: originFlashHits[0] });
  }
  if (healthAfter.docOverflowX > 0) {
    issues.push({ type: "HORIZONTAL_OVERFLOW_AFTER_CLICK", docOverflowX: healthAfter.docOverflowX });
  }
  if (healthAfter.smallInputs.length > 0) {
    issues.push({ type: "MOBILE_SMALL_INPUT_AFTER_CLICK", smallInputs: healthAfter.smallInputs });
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

  if (overlays.length > 0) {
    await dismissAllOverlays(page);
  }

  return {
    label,
    status: issues.length === 0 ? "pass" : "fail",
    overlayCount: overlays.length,
    issues,
  };
}

/**
 * Bombadil 風格自主探索：自動枚舉當前頁面所有安全互動控制項（免手寫每顆按鈕名稱），逐一點擊驗證 5 條全域不變量
 */
async function autonomousExploreRoute(page, routeLabel, { maxClicks = 12, isMobile = false } = {}) {
  const initialHash = await page.evaluate(() => window.location.hash || "");
  const candidates = await page.evaluate(() => {
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    // 清除上一輪殘留標記
    for (const prev of document.querySelectorAll("[data-ui-explore-id]")) {
      prev.removeAttribute("data-ui-explore-id");
    }
    const nodes = [...document.querySelectorAll('main button, main [role="tab"], main [role="combobox"], main [aria-haspopup], main [role="switch"]')];
    const items = [];
    const seen = new Set();

    // 優先排序：aria-haspopup / combobox / data-tab-action="add" -> 分頁 -> 其他按鈕
    const scored = nodes.map((el, domIdx) => {
      const cs = getComputedStyle(el);
      if (cs.display === "none" || cs.visibility === "hidden" || Number(cs.opacity) < 0.1 || cs.pointerEvents === "none") return null;
      if (el.disabled || el.getAttribute("aria-disabled") === "true") return null;
      // 跳過關閉頁籤鈕（避免探索期間把所有卡片關掉）
      if (el.getAttribute("data-tab-action") === "close") return null;
      const r = el.getBoundingClientRect();
      if (r.width < 12 || r.height < 12 || r.top < 0 || r.left < 0 || r.right > vw + 2 || r.bottom > vh + 2) return null;

      const label = (el.getAttribute("aria-label") || el.innerText || el.getAttribute("title") || "").replace(/\s+/g, " ").trim();
      const testid = el.getAttribute("data-testid") || "";
      const hasPopup = el.hasAttribute("aria-haspopup") || el.getAttribute("role") === "combobox";
      const isAddTab = el.getAttribute("data-tab-action") === "add";
      const isTab = el.getAttribute("role") === "tab";
      const priority = isAddTab ? 100 : hasPopup ? 80 : isTab ? 50 : 20;
      const sig = `${testid}|${label.slice(0, 32)}|${el.getAttribute("role") || ""}`;
      return { el, domIdx, label, testid, hasPopup, sig, priority };
    }).filter(Boolean);

    scored.sort((a, b) => b.priority - a.priority || a.domIdx - b.domIdx);
    let eid = 0;
    for (const item of scored) {
      if (seen.has(item.sig)) continue;
      seen.add(item.sig);
      const exploreId = `e${eid++}`;
      item.el.setAttribute("data-ui-explore-id", exploreId);
      items.push({
        exploreId,
        domIdx: item.domIdx,
        label: item.label,
        testid: item.testid,
        hasPopup: item.hasPopup,
      });
    }
    return items;
  });

  const results = [];
  let clicked = 0;
  for (const item of candidates) {
    if (clicked >= maxClicks) break;
    if (UNSAFE_CLICK_RE.test(item.label)) continue;
    // 以暫時 data-ui-explore-id（優先）或 data-testid 穩定定位，根治點擊後 DOM 變動導致的 index 漂移
    const loc = item.testid
      ? page.locator(`[data-testid="${item.testid}"]`).first()
      : page.locator(`[data-ui-explore-id="${item.exploreId}"]`).first();
    const shortName = (item.label || item.testid || item.exploreId).slice(0, 28);
    const res = await verifyTrigger(page, `explore:${routeLabel}:${shortName}`, loc, {
      expectOverlay: false,
      isMobile,
    });
    if (res.status !== "skipped") {
      clicked += 1;
      results.push(res);
      // 若點擊觸發了頁面導航，立即導回原路由以保持單頁探索完整性
      const currentHash = await page.evaluate(() => window.location.hash || "").catch(() => initialHash);
      if (currentHash !== initialHash) {
        await page.goto(`${TARGET_URL.replace(/\/$/, "")}/${initialHash}`, { waitUntil: "networkidle" }).catch(() => {});
        await page.waitForTimeout(320);
        await page.evaluate(INJECT_AUDIT_HELPERS).catch(() => {});
      }
    }
  }
  await page.evaluate(() => {
    for (const prev of document.querySelectorAll("[data-ui-explore-id]")) {
      prev.removeAttribute("data-ui-explore-id");
    }
  }).catch(() => {});
  return results;
}

/**
 * @axe-core/playwright WCAG 2.1 / 2.2 AA 無障礙與對比度稽核
 */
async function runAxeAudit(page, routeLabel) {
  if (SKIP_AXE) return { route: routeLabel, status: "skipped", criticalSerious: [], advisories: [] };
  // preload: false 避免 axe-core 以 fetch() 重抓外部 Google Fonts CSS 撞上後端 CSP connect-src 'self'；
  // 全部 WCAG 規則（含 color-contrast 實算樣式與 ARIA 結構）均照常完整執行
  const axeRes = await new AxeBuilder({ page })
    .options({ preload: false })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
    .analyze();

  const simplify = (v) => ({
    id: v.id,
    impact: v.impact,
    help: v.help,
    nodesCount: v.nodes.length,
    sampleTargets: v.nodes.slice(0, 3).map((n) => n.target.join(" ")),
  });

  const criticalSerious = axeRes.violations
    .filter((v) => v.impact === "critical" || v.impact === "serious")
    .map(simplify);
  const advisories = axeRes.violations
    .filter((v) => v.impact !== "critical" && v.impact !== "serious")
    .map(simplify);

  return {
    route: routeLabel,
    status: criticalSerious.length === 0 ? "pass" : "fail",
    rulesPassedCount: axeRes.passes.length,
    hasColorContrastChecked: axeRes.passes.some((p) => p.id === "color-contrast") || axeRes.violations.some((v) => v.id === "color-contrast"),
    criticalSeriousCount: criticalSerious.length,
    advisoryCount: advisories.length,
    criticalSerious,
    advisories,
  };
}

/**
 * 視覺基準回歸比對（凍結動畫＋動態數據遮罩，專抓版面結構跑版／裁切）
 */
async function runVisualCheck(page, name) {
  if (SKIP_VISUAL) return { name, status: "skipped" };

  // 注入動畫凍結樣式（確保閃爍圓點／過場不產生偽像素差）
  await page.addStyleTag({
    content: "*, *::before, *::after { animation: none !important; transition: none !important; caret-color: transparent !important; }",
  });
  await page.waitForTimeout(150);

  // 遮罩即時變動的行情數字、權益曲線、系統事件日誌時間軸與倒數時間（完整保留版面結構、標題與對齊供像素級比對）
  const maskSelectors = [
    ".v2-num",
    ".num",
    ".font-mono",
    "[data-testid='v2-equity-chart-box']",
    ".tl-feed",
    ".tl-zone",
    ".recharts-wrapper",
    "svg",
    "time",
  ];
  const maskLocators = [];
  for (const sel of maskSelectors) {
    const loc = page.locator(sel);
    if ((await loc.count()) > 0) maskLocators.push(loc);
  }
  const dynamicSpanLoc = page
    .locator("span")
    .filter({ hasText: /(?:下次調倉|下一次 \d|上次 \d|快照 \d|可用 \$|當日回撤 |成交 \d+ 筆|累計手續費)/ });
  if ((await dynamicSpanLoc.count()) > 0) {
    maskLocators.push(dynamicSpanLoc);
  }

  const actualBuf = await page.screenshot({
    mask: maskLocators,
    maskColor: "#14171f",
    animations: "disabled",
  });

  const baselinePath = path.join(BASELINE_DIR, `${name}.png`);
  if (UPDATE_BASELINES) {
    fs.mkdirSync(BASELINE_DIR, { recursive: true });
    fs.writeFileSync(baselinePath, actualBuf);
    return { name, status: "updated", baselinePath };
  }

  if (!fs.existsSync(baselinePath)) {
    return {
      name,
      status: "skipped",
      reason: "baseline_missing (run with UPDATE_BASELINES=1 to create)",
    };
  }

  const basePng = PNG.sync.read(fs.readFileSync(baselinePath));
  const actualPng = PNG.sync.read(actualBuf);
  if (basePng.width !== actualPng.width || basePng.height !== actualPng.height) {
    fs.mkdirSync(DIFF_DIR, { recursive: true });
    fs.writeFileSync(path.join(DIFF_DIR, `${name}-actual.png`), actualBuf);
    return {
      name,
      status: "fail",
      reason: `size_mismatch baseline=${basePng.width}x${basePng.height} actual=${actualPng.width}x${actualPng.height}`,
    };
  }

  const diffPng = new PNG({ width: basePng.width, height: basePng.height });
  const diffPixels = pixelmatch(basePng.data, actualPng.data, diffPng.data, basePng.width, basePng.height, {
    threshold: 0.16,
    includeAA: false,
  });
  const totalPixels = basePng.width * basePng.height;
  const diffRatio = Number((diffPixels / totalPixels).toFixed(5));
  const passed = diffRatio <= MAX_VISUAL_DIFF_RATIO;

  if (!passed) {
    fs.mkdirSync(DIFF_DIR, { recursive: true });
    fs.writeFileSync(path.join(DIFF_DIR, `${name}-actual.png`), actualBuf);
    fs.writeFileSync(path.join(DIFF_DIR, `${name}-diff.png`), PNG.sync.write(diffPng));
  }

  return {
    name,
    status: passed ? "pass" : "fail",
    diffPixels,
    diffRatio,
    maxAllowed: MAX_VISUAL_DIFF_RATIO,
    diffPath: passed ? null : path.join(DIFF_DIR, `${name}-diff.png`),
  };
}

async function run() {
  const report = {
    targetUrl: TARGET_URL,
    timestamp: new Date().toISOString(),
    desktop: [],
    mobile: [],
    axe: [],
    visual: [],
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
  await page.waitForTimeout(550);
  await page.evaluate(INJECT_AUDIT_HELPERS);

  // 基準截圖＋無障礙稽核（預設 4 卡總覽）
  report.visual.push(await runVisualCheck(page, "desktop-overview"));
  report.axe.push(await runAxeAudit(page, "/ (desktop)"));
  report.layoutHealth.push({
    route: "/ (desktop)",
    ...(await page.evaluate(() => window.__catosUiAudit.checkLayoutHealth(false))),
  });

  // (A0) 預設 4 卡總覽直接可見之核心卡片浮層（避免切 7 卡後曝險卡被疊進次分頁而 skipped）
  const defaultCardChecks = [
    ["equity:chart-layers", 'button[aria-label*="圖層"], button[aria-label*="Chart layers"]'],
    ["allocation:style-popover", '[data-testid="v2-allocation-style-trigger"]'],
    ["strategies:bot-row-menu", 'button[data-testid^="bot-row-menu-trigger-"]'],
  ];
  for (const [label, sel] of defaultCardChecks) {
    report.desktop.push(await verifyTrigger(page, label, page.locator(sel), { expectOverlay: true }));
  }

  // 切到全開 7 卡（3A 分頁疊合）並關 1 張頁籤，逼出所有疊合頁籤列的「+ 疊入為同格頁籤」鈕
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

  // (A) 疊頁籤「+」逐一實測 + 端對端點選疊回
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
      if (afterTabs !== beforeTabs + 1) issues.push({ type: "STACK_CARD_FAILED", beforeTabs, afterTabs });
      if (stillOpen > 0) issues.push({ type: "MENU_NOT_CLOSED_AFTER_SELECT" });
    }
    report.desktop.push({
      label: "tabbar:add-card-e2e-select",
      status: issues.length === 0 ? "pass" : "fail",
      overlayCount: itemVis ? 1 : 0,
      issues,
    });
  }

  // (B) 總覽頂欄全站浮層／抽屜／彈窗
  const overviewChecks = [
    ["topbar:notifications", 'button[aria-label*="通知"]'],
    ["topbar:layout-drawer", 'button[aria-label*="版面"]'],
    ["topbar:settings", 'button[aria-label*="設定"]'],
    ["topbar:command-palette", 'button[aria-label*="快速搜尋"]'],
  ];
  for (const [label, sel] of overviewChecks) {
    report.desktop.push(await verifyTrigger(page, label, page.locator(sel), { expectOverlay: true }));
  }

  // (C) Bombadil 風格自主探索：總覽頁自動枚舉並點擊安全控制項
  report.desktop.push(...(await autonomousExploreRoute(page, "/", { maxClicks: 14, isMobile: false })));

  // (D) 8 個主要子頁：全部執行無障礙稽核 + 關鍵頁視覺比對 + 自主探索互動元件
  const subpages = [
    { route: "/strategies", visualName: "desktop-strategies", axe: true, maxClicks: 8 },
    { route: "/risk", visualName: "desktop-risk", axe: true, maxClicks: 6 },
    { route: "/backtest", visualName: null, axe: true, maxClicks: 8 },
    { route: "/optimization", visualName: null, axe: true, maxClicks: 6 },
    { route: "/validation", visualName: null, axe: true, maxClicks: 6 },
    { route: "/pro-chart", visualName: null, axe: true, maxClicks: 6 },
    { route: "/radar", visualName: null, axe: true, maxClicks: 6 },
    { route: "/performance", visualName: null, axe: true, maxClicks: 6 },
  ];

  for (const cfg of subpages) {
    await page.goto(`${TARGET_URL.replace(/\/$/, "")}/#${cfg.route}`, { waitUntil: "networkidle" });
    await page.waitForTimeout(420);
    await page.evaluate(INJECT_AUDIT_HELPERS);
    if (cfg.visualName) {
      report.visual.push(await runVisualCheck(page, cfg.visualName));
    }
    if (cfg.axe) {
      report.axe.push(await runAxeAudit(page, `${cfg.route} (desktop)`));
    }
    report.layoutHealth.push({
      route: `${cfg.route} (desktop)`,
      ...(await page.evaluate(() => window.__catosUiAudit.checkLayoutHealth(false))),
    });
    report.desktop.push(...(await autonomousExploreRoute(page, cfg.route, { maxClicks: cfg.maxClicks, isMobile: false })));
  }

  await browser.close();

  // ==================== 2. 手機 WebKit (390×844) ====================
  const wBrowser = await webkit.launch({ headless: true });
  const wCtx = await wBrowser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
  const wPage = await wCtx.newPage();
  await installReadOnlyGuard(wPage);
  attachErrorCollector(wPage, report.errors, "mobile-webkit");

  await wPage.goto(TARGET_URL, { waitUntil: "networkidle" });
  await wPage.waitForTimeout(550);
  await wPage.evaluate(INJECT_AUDIT_HELPERS);

  report.visual.push(await runVisualCheck(wPage, "mobile-overview"));
  report.axe.push(await runAxeAudit(wPage, "/ (mobile-webkit)"));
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
      report.mobile.push(await verifyTrigger(wPage, label, loc, { expectOverlay: true, shotName, isMobile: true }));
    }
  }
  report.mobile.push(...(await autonomousExploreRoute(wPage, "/ (mobile)", { maxClicks: 8, isMobile: true })));
  await wBrowser.close();

  // ==================== 3. 彙整與 Pass/Fail 閘門 ====================
  const desktopFails = report.desktop.filter((x) => x.status === "fail");
  const mobileFails = report.mobile.filter((x) => x.status === "fail");
  const axeFails = report.axe.filter((x) => x.status === "fail");
  const visualFails = report.visual.filter((x) => x.status === "fail");
  const layoutFails = report.layoutHealth.filter(
    (x) => x.docOverflowX > 0 || (x.smallInputs && x.smallInputs.length > 0),
  );

  const summary = {
    passed:
      desktopFails.length === 0 &&
      mobileFails.length === 0 &&
      axeFails.length === 0 &&
      visualFails.length === 0 &&
      layoutFails.length === 0 &&
      report.errors.length === 0,
    desktopTotal: report.desktop.length,
    desktopFailed: desktopFails.length,
    mobileTotal: report.mobile.length,
    mobileFailed: mobileFails.length,
    axeTotal: report.axe.length,
    axeFailed: axeFails.length,
    axeAdvisoryTotal: report.axe.reduce((acc, a) => acc + (a.advisoryCount || 0), 0),
    visualTotal: report.visual.length,
    visualFailed: visualFails.length,
    layoutFailed: layoutFails.length,
    errorCount: report.errors.length,
    desktopFails,
    mobileFails,
    axeFails,
    visualFails,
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
