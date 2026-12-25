/** Headless isolated dialog fixture. No CatOS backend or proxy. */
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { chromium, webkit } from "playwright-core";
import { build } from "vite";

const root = fileURLToPath(new URL("../", import.meta.url));
const bundle = await build({
  root, configFile: false, logLevel: 'error',
  resolve: { alias: { "@": root + "src" } },
  build: { write: false, rollupOptions: {
    input: '/dialog-fixture.js', output: {inlineDynamicImports: true},
  } },
  plugins: [{
    name: "dialog-fixture",
    resolveId(id) { if (id === "/dialog-fixture.js") return root + "dialog-fixture.js"; },
    load(id) { if (id === root + "dialog-fixture.js") return `
              import React from "react";
              import {createRoot} from "react-dom/client";
              import {EnableDialog} from "/src/components/catos/instance-dialogs.tsx";
              createRoot(document.getElementById("root")).render(React.createElement(EnableDialog, {
                instance: {strategy_id:"donchian_ens_9",label:"隔離測試"}, open:true, onOpenChange(){}, onDone(){}
              }));
            `; },
  }],
  esbuild: { jsx: "automatic" },
});
const script = bundle.output.find(o => o.type === 'chunk' && o.isEntry).code;
for (const [engine, width, height] of [[chromium, 1440, 900], [webkit, 390, 844]]) {
  const executablePath = engine === webkit ? process.env.CATOS_WEBKIT : undefined;
  const browser = await engine.launch({ headless: true, executablePath });
  try {
    const page = await browser.newPage({ viewport: { width, height } });
    const unexpected = [];
    page.on("pageerror", e => { unexpected.push(e.message); console.error(e.message); });
    await page.route("**/*", route => {
      const url = new URL(route.request().url());
      if (url.origin === "http://127.0.0.1:18974") {
        if (url.pathname === "/") return route.fulfill({ contentType: "text/html", body: `
          <div id="root"></div><script type="module" src="/dialog-fixture.js"></script>` });
        if (url.pathname.endsWith("/preview")) {
          const ok = route.request().postDataJSON().alloc_pct === "20";
          return route.fulfill({ json: {
            can_enable:ok, errors:ok ? [] : ["行情不完整"], gross_usdt:"300", est_margin_usdt:"100",
            equity_usdt:"1000", capital_usdt:"300", legs:[{inst_id:"BTC-USDT-SWAP",side:"long",notional_usdt:"300"}],
          } });
        }
        if (url.pathname === "/dialog-fixture.js") return route.fulfill({contentType:"text/javascript",body:script});
      }
      unexpected.push(url.pathname);
      return route.abort();
    });
    await page.goto("http://127.0.0.1:18974/");
    await page.getByText("行情不完整").waitFor({timeout:10000});
    assert.doesNotMatch(await page.locator("body").innerText(), /第一次會建立的部位|所需保證金|估算持倉價值/);
    const enable = page.getByRole("button",{name:"啟用", exact:true});
    assert.ok(await enable.isDisabled());
    await page.getByRole("button",{name:"20%",exact:true}).click();
    await page.getByText("第一次會建立的部位").waitFor();
    assert.ok(await page.getByText("所需保證金").isVisible());
    assert.ok(await enable.isEnabled());
    assert.deepEqual(unexpected, []);
    console.log("PASS", engine.name(), width, height);
  } finally { await browser.close(); }
}
