import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("..", import.meta.url));

function read(rel) {
  return fs.readFileSync(path.join(ROOT, rel), "utf8");
}

function* walkTsx(dir) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) yield* walkTsx(full);
    else if (entry.name.endsWith(".tsx")) yield full;
  }
}

test("疊頁籤 + 疊入選單改由 Portal 掛載且外層頁籤列不設 overflow-x-auto 防裁切", () => {
  const src = read("src/lib/layout-tree/tree-node-renderer.tsx");
  assert.match(src, /import\s*\{\s*createPortal\s*\}\s*from\s*["']react-dom["']/, "tree-node-renderer 必須引入 createPortal");
  assert.match(src, /data-testid="leaf-tab-add-menu"/, "疊入選單必須標記 leaf-tab-add-menu");
  assert.match(src, /role="menu"/, "疊入選單必須具備 role=\"menu\"");
  assert.match(src, /useLayoutEffect\(/, "疊入選單必須使用 useLayoutEffect 同步計算定位避免 (0,0) 閃爍");
  assert.doesNotMatch(src, /absolute\s+top-full/, "禁止於頁籤列內使用非 Portal 的 absolute top-full 下拉選單");

  const tabbarBlock = src.match(/data-testid=\{`leaf-tabbar-\$\{leaf\.id\}`\}[\s\S]{0,600}className="([^"]+)"/);
  assert.ok(tabbarBlock, "應存在 leaf-tabbar 外層元素");
  assert.doesNotMatch(tabbarBlock[1], /\boverflow-x-auto\b/, "leaf-tabbar 外層不可設 overflow-x-auto（會強制 overflow-y: auto）");
});

test("v2 與 layout-tree 全面禁用非 Portal 的 absolute top-full / bottom-full 浮層", () => {
  const roots = [path.join(ROOT, "src/v2"), path.join(ROOT, "src/lib/layout-tree")];
  const violations = [];
  for (const r of roots) {
    for (const file of walkTsx(r)) {
      const content = fs.readFileSync(file, "utf8");
      const lines = content.split(/\r?\n/);
      lines.forEach((line, idx) => {
        if (/\babsolute\b/.test(line) && /\b(?:top-full|bottom-full)\b/.test(line)) {
          violations.push(`${path.relative(ROOT, file)}:${idx + 1}: ${line.trim()}`);
        }
      });
    }
  }
  assert.deepEqual(
    violations,
    [],
    `發現未經 Portal 掛載的 absolute top-full/bottom-full 浮層（極易遭祖先 overflow 裁切）：\n${violations.join("\n")}`,
  );
});

test("錨點式 Portal 浮層使用 useLayoutEffect 且不以 (0,0) 可見初值閃爍", () => {
  const anchoredPopovers = [
    "src/v2/components/cards/AllocationStylePanel.tsx",
    "src/v2/components/cards/BotRowActionMenu.tsx",
    "src/v2/components/cards/ChartLayersPopover.tsx",
    "src/v2/components/cards/CompareSymbolPicker.tsx",
  ];
  for (const rel of anchoredPopovers) {
    const src = read(rel);
    assert.match(src, /useLayoutEffect/, `${rel} 必須用 useLayoutEffect 計算錨點座標，避免首幀閃在 (0,0)`);
    assert.doesNotMatch(
      src,
      /useState<[^>]*>\(\s*\{\s*top:\s*0\s*,\s*left:\s*0/,
      `${rel} 不可將 pos 初值設為 { top: 0, left: 0 } 導致首幀飛往左上角`,
    );
  }
});

test("V2Tooltip 採 React 19 相容之 childProps.ref 優先讀取，避免吞掉按鈕錨點 ref", () => {
  const src = read("src/v2/components/V2Tooltip.tsx");
  assert.match(src, /childProps\.ref/, "V2Tooltip 必須優先讀取 childProps.ref 以相容 React 19");
});

test("專案已內建三合一瀏覽器 UI 自我檢查閘門 check:ui（自主探索＋axe＋視覺基準回歸）", () => {
  const pkg = JSON.parse(read("package.json"));
  assert.equal(pkg.scripts?.["check:ui"], "node scripts/ui-self-check.mjs");
  assert.ok(pkg.scripts?.["check:ui:update-baselines"], "package.json 必須提供 check:ui:update-baselines 指令");
  const scriptSrc = read("scripts/ui-self-check.mjs");
  assert.match(scriptSrc, /@axe-core\/playwright/, "ui-self-check.mjs 必須接入 @axe-core/playwright");
  assert.match(scriptSrc, /pixelmatch/, "ui-self-check.mjs 必須接入 pixelmatch 視覺回歸比對");
  assert.match(scriptSrc, /autonomousExploreRoute/, "ui-self-check.mjs 必須具備 Bombadil 風格自主探索函式");
  assert.match(scriptSrc, /startOriginFlashMonitor/, "ui-self-check.mjs 必須具備 rAF 首幀 (0,0) 飛角監控");

  const expectedBaselines = [
    "tests/visual-baselines/desktop-overview.png",
    "tests/visual-baselines/desktop-strategies.png",
    "tests/visual-baselines/desktop-risk.png",
    "tests/visual-baselines/mobile-overview.png",
  ];
  for (const rel of expectedBaselines) {
    const abs = path.join(ROOT, rel);
    assert.ok(fs.existsSync(abs) && fs.statSync(abs).size > 1000, `視覺基準圖必須存在且非空：${rel}`);
  }
});

test("首頁權益週期分頁列與核准列表遵守 WCAG 2.1/2.2 AA 結構語意（防回歸）", () => {
  const equitySrc = read("src/v2/components/cards/V2EquityCard.tsx");
  const tabBlock = equitySrc.match(/role="tablist"\s+aria-label="權益週期"[\s\S]{0,900}<\/button>/);
  assert.ok(tabBlock, "V2EquityCard 應存在權益週期 tablist");
  assert.match(tabBlock[0], /role="tab"/, "權益週期按鈕必須標記 role=\"tab\"");
  assert.match(tabBlock[0], /aria-selected=/, "權益週期按鈕必須標記 aria-selected");

  const replaySrc = read("src/components/catos/replay-panel.tsx");
  assert.doesNotMatch(replaySrc, /<dl\b/, "replay-panel 核准清單不應誤用 <dl> 包覆無 <dt>/<dd> 的卡片項目");
});

test("使用 v2-popover-surface 或 v2-modal-surface 的元件必須搭配 data-state（或 Radix DialogContent）防隱形", () => {
  const roots = [path.join(ROOT, "src/v2"), path.join(ROOT, "src/lib/layout-tree"), path.join(ROOT, "src/components")];
  const violations = [];
  for (const r of roots) {
    for (const file of walkTsx(r)) {
      const content = fs.readFileSync(file, "utf8");
      const usesSurface = /\bv2-(?:popover|modal)-surface\b/.test(content);
      const hasState = /data-state=/.test(content) || /<DialogContent\b/.test(content);
      if (usesSurface && !hasState) {
        violations.push(path.relative(ROOT, file));
      }
    }
  }
  assert.deepEqual(
    violations,
    [],
    `以下檔案套用了 v2-popover-surface / v2-modal-surface 卻缺少 data-state 屬性：\n${violations.join("\n")}`,
  );
});
