import assert from 'node:assert/strict';
import path from 'node:path';
import { loadPlaywright } from '../scripts/load-playwright.mjs';

const leaf = id => `[data-leaf-id][data-card-id="${id}"]`;

async function resizeCards(page) {
  const equity = page.locator(leaf('equity'));
  const chart = page.getByTestId('v2-equity-chart-box');
  await chart.waitFor();
  const original = await equity.boundingBox();
  async function drag(axis, target) {
    const vertical = axis === 'height';
    const handle = page.locator(`[data-tree-splitter="${vertical ? 'col' : 'row'}"]`).first();
    const r = await handle.boundingBox();
    const x = r.x + r.width / 2, y = r.y + r.height / 2;
    const offset = target - (await equity.boundingBox())[axis];
    await page.mouse.move(x, y);
    await page.mouse.down();
    await page.mouse.move(x + (vertical ? 0 : offset), y + (vertical ? offset : 0), { steps: 10 });
    await page.evaluate(() => new Promise(requestAnimationFrame));
    await page.mouse.up();
    await page.waitForFunction(({ selector, axis, target }) =>
      Math.abs(document.querySelector(selector).getBoundingClientRect()[axis] - target) < 5,
    { selector: leaf('equity'), axis, target });
  }
  async function checkLayout() {
    const samples = await page.evaluate(async () => {
      const rect = el => el.getBoundingClientRect();
      const selectors = [
        '[data-testid=v2-equity-chart-box]', '[data-testid=v2-allocation-style-trigger]',
        '[data-allocation-view] [data-scale-tier]',
      ];
      const frames = [];
      for (let i = 0; i < 16; i++) {
        await new Promise(requestAnimationFrame);
        frames.push(selectors.map(s => {
          const el = document.querySelector(s);
          const box = rect(el), card = rect(el.closest('[data-leaf-id]'));
          return {
            visible: (!el.hasAttribute('data-scale-tier') || el.innerText.trim() !== '') &&
              box.width > 10 && box.height > 10 && box.top >= card.top - 2 &&
              box.left >= card.left - 2 && box.bottom <= card.bottom + 2 && box.right <= card.right + 2,
            position: [box.x, box.y, box.width, box.height].map(Math.round),
            tier: el.dataset.scaleTier,
          };
        }));
      }
      return frames;
    });
    const settled = samples.slice(-8);
    assert.ok(settled.every(frame => frame.every(box => box.visible)), `卡片內容遭裁切 ${JSON.stringify(settled.at(-1))}`);
    assert.deepEqual(new Set(settled.map(JSON.stringify)).size, 1, '停止拖曳後，卡片內容持續跳動');
  }
  for (const height of [294, 220, 196, 278]) {
    await drag('height', height);
    await checkLayout();
  }
  await drag('height', original.height);
  await drag('width', 360);
  // 窄卡改為上下排列，允許在卡片內捲到圖表。
  const narrow = await equity.boundingBox();
  await page.mouse.move(narrow.x + narrow.width / 2, narrow.y + narrow.height / 2);
  await page.mouse.wheel(0, original.height * 2);
  await page.waitForFunction(() => {
    const el = document.querySelector('[data-testid=v2-equity-chart-box]');
    return el.getBoundingClientRect().bottom <= el.closest('[data-leaf-id]').getBoundingClientRect().bottom + 2;
  });
  await checkLayout();
  await drag('width', original.width);
  await checkLayout();
}

async function stackMenu(page) {
  // 七卡配置已用完所有卡片。先關閉一個頁籤，再從另一格的「＋」加回。
  const tab = page.locator('[data-tab-card-id]').first();
  await tab.waitFor();
  const id = await tab.getAttribute('data-tab-card-id');
  const name = (await tab.innerText()).trim();
  await tab.click({ button: 'middle' });
  await page.getByTestId(`leaf-tab-${id}`).waitFor({ state: 'detached' });
  const add = page.locator('[data-tab-action=add]').first();
  const pane = await add.evaluate(el => el.closest('[data-leaf-id]').dataset.leafId);
  await add.click();
  // 此點擊必須真的落在選項上，不能穿過卡片的 overflow 裁切層。
  const openedMenu = page.getByText('疊入為同格頁籤', { exact: true }).locator('..');
  const choice = openedMenu.locator('button').filter({ hasText: name });
  await choice.waitFor();
  // Playwright 點擊時會自動捲動祖先，先查使用者實際看得到的位置。
  const hittable = await choice.evaluate(async el => {
    await new Promise(requestAnimationFrame);
    const r = el.getBoundingClientRect();
    return el.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
  });
  assert.ok(hittable, `頁籤選單「${name}」遭裁切或遮住`);
  await choice.click();
  const restored = page.locator(`[data-leaf-id="${pane}"]`).getByTestId(`leaf-tab-${id}`);
  await restored.waitFor();
  assert.equal(await restored.getAttribute('aria-selected'), 'true');
}

async function phonePanel(page, kind) {
  const allocation = kind === 'allocation';
  const trigger = allocation ? page.getByTestId('v2-allocation-style-trigger') :
    page.getByRole('button', { name: '開啟圖表圖層與疊加選單' });
  const selector = allocation ? '[data-testid=v2-allocation-style-popover]' : '[role=dialog][aria-label="圖表圖層設定"]';
  await trigger.scrollIntoViewIfNeeded();
  // 點選前開始取樣，包含 lazy mount 後的第一個可見畫格。
  await page.evaluate(selector => {
    window.panelFrames = [];
    function sample() {
      const el = document.querySelector(selector);
      if (el && getComputedStyle(el).visibility !== 'hidden' && Number(getComputedStyle(el).opacity) > 0) {
        const r = el.getBoundingClientRect();
        if (r.width && r.height) window.panelFrames.push({
          x: r.x, y: r.y, right: r.right, bottom: r.bottom,
          width: window.visualViewport.width, height: window.visualViewport.height,
        });
      }
      if (window.panelFrames.length < 8) requestAnimationFrame(sample);
    }
    requestAnimationFrame(sample);
  }, selector);
  await trigger.tap();
  await page.waitForFunction(() => window.panelFrames.length >= 8);
  const frames = await page.evaluate(() => window.panelFrames);
  for (const f of frames) {
    assert.ok(f.x >= -1 && f.y >= -1 && f.right <= f.width + 1 && f.bottom <= f.height + 1 &&
      (f.x > 1 || f.y > 1), `浮層出現在視窗原點或超出可視範圍 ${JSON.stringify(f)}`);
  }
  const dialog = page.locator(selector);
  if (allocation) {
    const option = dialog.locator('[data-testid^=v2-allocation-view-][aria-pressed=false]').first();
    const view = (await option.getAttribute('data-testid')).replace('v2-allocation-view-', '');
    await option.tap();
    await page.locator(`[data-allocation-view="${view}"]`).waitFor();
  } else {
    const other = dialog.locator('[role=tab][aria-selected=false]').first();
    const name = await other.innerText();
    await other.tap();
    assert.equal(await dialog.getByRole('tab', { name, exact: true }).getAttribute('aria-selected'), 'true');
  }
}

async function phoneScroll(page) {
  const main = page.getByRole('main');
  const nav = page.getByRole('navigation', { name: '行動端主導覽' });
  await nav.waitFor();
  await page.locator(leaf('activity_deck')).waitFor();
  for (const height of [844, 700]) {
    await page.setViewportSize({ width: 390, height });
    for (const fraction of [0.5, 1, 0]) {
      const state = await main.evaluate(async (el, fraction) => {
        // 捲動時卡片可能剛載入，連續三幀的高度一致才量頁底。
        let previousRange = -1, stable = 0;
        for (let frame = 0; frame < 90 && stable < 3; frame++) {
          const range = el.scrollHeight - el.clientHeight;
          el.scrollTo({ top: Math.round(range * fraction), behavior: 'instant' });
          await new Promise(requestAnimationFrame);
          stable = range === previousRange && range === el.scrollHeight - el.clientHeight ? stable + 1 : 0;
          previousRange = range;
        }
        const target = Math.round((el.scrollHeight - el.clientHeight) * fraction);
        const nav = document.querySelector('nav[aria-label="行動端主導覽"]');
        const bar = nav.getBoundingClientRect();
        const last = [...el.querySelectorAll('[data-leaf-id]')].at(-1).getBoundingClientRect();
        return { target, stable, top: el.scrollTop, range: el.scrollHeight - el.clientHeight,
          viewport: visualViewport.height, barBottom: bar.bottom, barTop: bar.top,
          hit: nav.contains(document.elementFromPoint(bar.x + bar.width / 2, bar.y + bar.height / 2)),
          lastBottom: last.bottom, docTop: document.scrollingElement.scrollTop };
      }, fraction);
      assert.ok(state.stable >= 3 && state.range > 100 && Math.abs(state.target - state.top) <= 2, JSON.stringify(state));
      assert.ok(state.hit && Math.abs(state.barBottom - state.viewport) <= 2 && state.docTop === 0, JSON.stringify(state));
      if (fraction === 1) assert.ok(state.lastBottom <= state.barTop + 2, JSON.stringify(state));
    }
  }
}

export async function checkDashboardInteractions({ origin, evidence, check }) {
  const { chromium, webkit, devices } = loadPlaywright();
  const failures = [];
  for (const [engine, options, cases] of [
    [chromium, { viewport: { width: 1440, height: 900 } }, [
      ['card-resize', '4cards', resizeCards], ['stack-menu', '7cards', stackMenu],
    ]],
    [webkit, { ...devices['iPhone 13'], viewport: { width: 390, height: 844 } }, [
      ['allocation-panel', '4cards', p => phonePanel(p, 'allocation')],
      ['chart-panel', '4cards', p => phonePanel(p, 'chart')], ['mobile-scroll', '4cards', phoneScroll],
    ]],
  ]) {
    const browser = await engine.launch();
    try {
      if (engine === chromium) {
        await check("demo trial checks connection, trades once, stops and stays stopped", async () => {
          const page = await browser.newPage(options);
          page.setDefaultTimeout(10000);
          const button = name => page.getByRole("button", { name, exact: true });
          await page.goto(origin);
          await button("連線檢查").click();
          await page.getByText("模擬盤驗證成功", { exact: false }).waitFor();
          page.once("dialog", d => d.accept("允許模擬盤下單"));
          await button("允許模擬盤下單").click();
          page.once("dialog", d => d.accept("最小單試單"));
          await button("最小單試單").click();
          await page.getByText("已確認空倉 · OKX 單號 4000 / 4001").waitFor();
          await page.getByText("單號 4001", { exact: true }).waitFor();
          await button("停止新倉").click();
          await page.getByText("已停止新倉", { exact: true }).waitFor();
          await page.reload();
          await page.getByText("已停止新倉", { exact: true }).waitFor();
          assert.ok(await button("最小單試單").isDisabled());
          await page.route("**/api/workspace/demo-trial/check", route => route.abort());
          await button("連線檢查").click();
          await page.getByText(/結果未知/).waitFor();
          assert.ok(await button("允許模擬盤下單").isDisabled());
          await page.close();
        });
      }
      for (const [name, scene, run] of cases) {
        const ctx = await browser.newContext(options);
        try {
          await ctx.tracing.start({ screenshots: true, snapshots: true });
          await check(name, async () => {
            const page = await ctx.newPage();
            page.setDefaultTimeout(10000);
            await page.addInitScript(() => localStorage.setItem("catos_v2_env_mode_v1", "local"));
            await page.goto(`${origin}/?multi=3A&scene=${scene}`, { waitUntil: 'domcontentloaded' });
            await page.locator(leaf('equity')).waitFor();
            await page.evaluate(() => document.fonts.ready.then(() => true));
            await run(page);
          });
        } catch (err) {
          const trace = path.join(evidence, `${name}.zip`);
          await ctx.tracing.stop({ path: trace });
          failures.push(`${name}: ${err.message}\n${trace}`);
        } finally {
          await ctx.close();
        }
      }
    } finally {
      await browser.close();
    }
  }
  assert.equal(failures.length, 0, failures.join('\n'));
}
