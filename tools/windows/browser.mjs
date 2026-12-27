import assert from "node:assert/strict";
import { loadPlaywright } from "../../frontend/cat-os-vite/scripts/load-playwright.mjs";

const origin = process.argv[2];
assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/);
const browser = await loadPlaywright().chromium.launch();
try {
  const page = await browser.newPage();
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    if (url.origin === origin && !url.pathname.startsWith("/api/demo")) return route.continue();
    if (!["fonts.googleapis.com", "fonts.gstatic.com"].includes(url.hostname)) errors.push(url.pathname);
    return route.abort();
  });
  await page.goto(origin + "/");
  await page.getByText("已啟用 3 / 4", {exact:true}).waitFor();
  // The checkbox is controlled by the asynchronous server reply.
  await page.getByRole("checkbox", {name:"加入三幣資金費策略"}).click();
  await page.getByText("已啟用 4 / 4", {exact:true}).waitFor();
  for (let i = 1; i <= 3; i++) {
    const reply = page.waitForResponse(r => r.url() === origin + "/api/paper/step");
    await page.getByRole("button", {name:"模擬下一天"}).click();
    assert.equal((await (await reply).json()).step_count, i);
    await page.getByText(new RegExp("第 " + i + " / 31 天")).waitFor();
  }
  assert.equal(await page.locator(".trial-value").first().innerText(), "1,010.30");
  assert.deepEqual(errors, []);
} finally {
  await browser.close();
}
