/** Headless isolated dialog + Paper missing-data banner fixture. No CatOS backend or proxy. */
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
    resolveId(id) {
      if (id === "/dialog-fixture.js") return root + "dialog-fixture.js";
      if (id === "@tanstack/react-router") return "\0stub-router";
    },
    load(id) {
      if (id === "\0stub-router") return `import React from "react"; export function Link({to, children, ...p}){ return React.createElement("a", {href: to, ...p}, children); }`;
      if (id === root + "dialog-fixture.js") return `
              import React from "react";
              import {createRoot} from "react-dom/client";
              import {EnableDialog} from "/src/components/catos/instance-dialogs.tsx";
              import {CorePortfolioOverviewBand} from "/src/components/catos/core-portfolio-panels.tsx";
              const mode = new URLSearchParams(location.search).get("mode") || "dialog";
              const el = mode === "paper"
                ? React.createElement(CorePortfolioOverviewBand)
                : React.createElement(EnableDialog, {
                    instance: {strategy_id:"donchian_ens_9",label:"隔離測試"}, open:true, onOpenChange(){}, onDone(){}
                  });
              createRoot(document.getElementById("root")).render(el);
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
        if (url.pathname.endsWith("/overview")) {
          return route.fulfill({ json: {
            mode: "paper", zero_key_ready: true, run_state: "ready", step_count: 0,
            as_of_utc: "", bar_index: 0, max_bar_index: 0, can_step_forward: false,
            data_source: "missing_okx_archive", data_source_label: "尚未下載本機 OKX 歷史行情",
            needs_market_data: true, market_incomplete: true, market_incomplete_notice: "請先下載行情",
            account: { acct_lv: 2, td_mode: "cross", preset_id: "demo_first_1x", total_equity_usdt: "0.00", initial_capital_usdt: "0.00", total_pnl_usdt: "0.00", total_pnl_pct: "0.00", day_baseline_usdt: "0.00", day_pnl_usdt: "0.00", day_pnl_pct: "0.00", soft_daily_loss_pct: "20", hard_daily_loss_pct: "30", disaster_daily_loss_pct: "20", soft_latched: false, hard_latched: false, disaster_latched: false, killed: false, external_kill_switch_engaged: false, pause_new_entries: false, contract_leverage: "3", directional_multiplier: "1.00", single_coin_dir_cap_pct: "20" },
            pools: { carry_spot_pct: "10", reserve_pct: "0", usdt_pool_pct: "90", carry_equity_usdt: "0.00", carry_budget_usdt: "0.00", carry_free_cash_usdt: "0.00", carry_spot_value_usdt: "0.00", carry_swap_margin_usdt: "0.00", directional_equity_usdt: "0.00", directional_budget_usdt: "0.00", directional_free_cash_usdt: "0.00", directional_swap_margin_usdt: "0.00", reserve_cash_usdt: "0.00", reserve_budget_usdt: "0.00" },
            reconcile: { reconciled: true, checked_at_utc: "", max_qty_drift: "0", fee_drift_usdt: "0", funding_drift_usdt: "0", mismatches: [] },
            strategies: [], equity_curve: [], recent_events: [],
          } });
        }
        if (url.pathname === "/dialog-fixture.js") return route.fulfill({contentType:"text/javascript",body:script});
      }
      unexpected.push(url.pathname);
      return route.abort();
    });
    // 1. EnableDialog hides estimates on market error and restores when valid.
    await page.goto("http://127.0.0.1:18974/");
    await page.getByText("行情不完整").waitFor({timeout:10000});
    assert.doesNotMatch(await page.locator("body").innerText(), /第一次會建立的部位|所需保證金|估算持倉價值/);
    const enable = page.getByRole("button",{name:"啟用", exact:true});
    assert.ok(await enable.isDisabled());
    await page.getByRole("button",{name:"20%",exact:true}).click();
    await page.getByText("第一次會建立的部位").waitFor();
    assert.ok(await page.getByText("所需保證金").isVisible());
    assert.ok(await enable.isEnabled());

    // 2. CorePortfolioOverviewBand shows download steps without synthetic PnL when needs_market_data=true.
    await page.goto("http://127.0.0.1:18974/?mode=paper");
    await page.getByText("請先下載本機 OKX 歷史行情").waitFor({timeout:10000});
    const paperText = await page.locator("body").innerText();
    assert.match(paperText, /tools\\fetch_okx_multi_research\.py/);
    assert.doesNotMatch(paperText, /免金鑰 Paper 組合淨值|推進 1 日/);
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    assert.equal(overflow, 0, `horizontal overflow on ${engine.name()} ${width}x${height}: ${overflow}`);

    assert.deepEqual(unexpected, []);
    console.log("PASS", engine.name(), width, height);
  } finally { await browser.close(); }
}
