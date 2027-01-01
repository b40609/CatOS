// Run with node --test tests/trial_prepare_test.mjs and a local Chromium.
// Exercise the actual trial bundle, with every request intercepted in memory.
import assert from "node:assert/strict";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright-core";
import { build } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
const built = await build({
  root, configFile: root + "/trial.build.ts", envFile: false, logLevel: "error",
  build: { write: false, rollupOptions: { input: { main: root + "/trial.html" } } },
});
const files = new Map(built.output.map(file => ["/" + file.fileName, file.code ?? file.source]));

test("trial never attempts start when preparation fails", async t => {
  const browser = await chromium.launch({ executablePath: process.env.CATOS_CHROME });
  t.after(() => browser.close());
  for (const mode of ["disconnect", "plain 500"]) {
    await t.test(mode, async () => {
      const page = await browser.newPage();
      const posts = [];
      await page.route("**/*", route => {
        const path = new URL(route.request().url()).pathname;
        if (route.request().method() === "POST") posts.push(path);
        if (path === "/viewer") return route.fulfill({ json: {
          connected: true, offline: true, positions: [], bots: [{ id: "core_tsmom_1d", state: "stopped" }],
        } });
        if (path === "/api/portfolio/prepare") return mode === "disconnect"
          ? route.abort("connectionreset") : route.fulfill({ status: 500, body: "unavailable" });
        if (!files.has(path)) return route.abort();
        const contentType = path.endsWith(".js") ? "text/javascript" : path.endsWith(".css") ? "text/css" : "text/html";
        return route.fulfill({ body: files.get(path), contentType });
      });
      let confirmations = 0;
      page.on("dialog", d => { confirmations++; return d.accept(); });
      await page.goto("http://127.0.0.1/trial.html");
      await page.getByRole("button", { name: "啟動機器人" }).click({ timeout: 5000 });
      const message = await page.getByRole("alert").innerText({ timeout: 5000 });
      await page.close();
      assert.deepEqual(posts, ["/api/portfolio/prepare"]);
      assert.equal(confirmations, 1);
      assert.match(message, /準備行情失敗，未啟動/);
    });
  }
});
