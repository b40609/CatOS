// Exercise the production bundle against an isolated workspace and an in-memory OKX REST double.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { loadPlaywright } from "../scripts/load-playwright.mjs";

const cwd = fileURLToPath(new URL("../../../", import.meta.url));
const fixture = spawn(process.argv[2] ?? ".venv/Scripts/python.exe", ["-B", "-c", `
from pathlib import Path
import socket, tempfile, threading, sys
from unittest.mock import patch
import uvicorn
from catos import workspace_api
from tests.test_demo_trial import Exchange
class MixedAccount(Exchange):
    isolated = False

    def route(self, path, params, p):
        rows = super().route(path, params, p)
        if self.isolated and path.endswith("/positions"):
            rows.append(dict(instId="XRP-USDT-SWAP", pos="9", posSide="net", mgnMode="isolated"))
        return rows

ex = MixedAccount()
with tempfile.TemporaryDirectory() as root, socket.socket() as sock, patch(
    "catos.demo_sync.SyncClient", return_value=ex.client
), patch("http.client.HTTPSConnection", side_effect=AssertionError):
    workspace_api.ROOT = Path(root).resolve()
    app = workspace_api.create_app()
    sock.bind(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
    def control():
        for line in sys.stdin:
            if line.strip() == "foreign":
                ex.pos["ADA-USDT-SWAP"] += 1
            if line.strip() == "isolated":
                ex.isolated = True
                print("isolated", flush=True)
        server.should_exit = True
    threading.Thread(target=control, daemon=True).start()
    print(sock.getsockname()[1], flush=True)
    server.run(sockets=[sock])
`], {cwd, windowsHide:true, stdio:["pipe", "pipe", "inherit"]});
const exit = once(fixture,"exit");
let browser;
try {
  const control = createInterface({input:fixture.stdout});
  const [port] = await once(control, "line");
  const origin = "http://127.0.0.1:" + Number(port);
  browser = await loadPlaywright().chromium.launch();
  const page = await browser.newPage();
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  await page.route("**/*", r => r.request().url().startsWith(origin+"/") ? r.continue() : r.abort());
  const button = name => page.getByRole("button",{name,exact:true});
  await page.goto(origin);
  const carry = page.getByRole("checkbox",{name:"加入三幣資金費策略"});
  const equity = () => page.locator(".trial-value").first().innerText();
  const advance = async () => {
    for (let day=1; day<=3; day++) {
      const result = page.waitForResponse(r => r.url() === origin + "/api/paper/step");
      await button("模擬下一天").click();
      assert.equal((await (await result).json()).step_count,day);
      await page.getByText(new RegExp("第 " + day + " / 31 天")).waitFor();
    }
  };
  await page.getByText("目前只有 3 個策略會跑，要四個一起跑請勾這裡").waitFor();
  assert.equal(await carry.isChecked(),false);
  await advance();
  await page.getByText(/三幣資金費未啟用。要加入，請重新開始/).waitFor();
  assert.equal(await equity(),"1,010.34");
  await button("重新開始").click();
  await button("取消").click();
  assert.equal(await equity(),"1,010.34");
  await button("重新開始").click();
  await button("確認重新開始").click();
  await page.getByText(/第 1 .*尚未開始/).waitFor();
  assert.equal(await equity(),"1,000.00");
  assert.equal(await carry.isChecked(),false);
  await carry.click();
  await page.getByText("已選 4 個策略，將一起模擬").waitFor();
  await advance();
  await page.getByText("已啟用 4 / 4",{exact:true}).waitFor();
  const pnl = await page.locator("table").first().locator("tbody tr td:last-child").allInnerTexts();
  assert.equal(pnl.length,4);
  const cents = s => BigInt(s.replaceAll(",","").replace(".",""));
  assert.equal(cents(await equity()),pnl.reduce((total,s) => total + cents(s),100000n));
  assert.equal(await equity(),"1,010.30");
  console.log("PASS 3 天 → 取消 → 重開 → 四策略 3 天",pnl,await equity());
  await page.reload();
  const archive = page.getByRole("combobox",{name:/舊局紀錄/});
  await archive.selectOption({index:1});
  await page.getByText("舊局紀錄 · 唯讀").waitFor();
  assert.equal(await equity(),"1,010.34");
  assert.equal(await button("模擬下一天").count(),0);
  assert.equal(await button("重新開始").count(),0);
  await button("成交").click();
  await page.locator("table").last().locator("tbody tr").first().waitFor();
  await page.setViewportSize({width:390,height:844});
  assert.ok(await page.evaluate(() => document.querySelector(".trial").scrollWidth <= 390));
  await button("回到目前這局").click();
  await page.getByText("已啟用 4 / 4",{exact:true}).waitFor();
  assert.equal(await equity(),"1,010.30");
  await page.setViewportSize({width:1280,height:800});
  console.log("PASS 重整後唯讀查看舊局及成交，手機版返回新局");
  await button("停止").click();
  await button("解除停止").waitFor();
  await page.getByRole("link",{name:"OKX 模擬盤"}).click();
  for (const key of ["API Key","Secret Key","Passphrase"]) await page.getByLabel(key,{exact:true}).fill("dummy");
  await button("連線檢查").click();
  await button("只試最小一筆").click();
  await page.getByText(/BTC-USDT-SWAP · 買入 1 張 · 約 1.00 USDT/).waitFor();
  assert.equal(await page.locator("table").last().locator("tbody tr").count(),0);
  page.once("dialog", d => d.accept("只試最小一筆"));
  await button("確認試單").click();
  await page.getByText("開倉已送出",{exact:true}).waitFor();
  await page.getByText("開倉已成交 1 張",{exact:true}).waitFor();
  await page.getByText("平倉已送出，只減倉",{exact:true}).waitFor();
  await page.getByText("對帳完成，未結委託與部位均為零",{exact:true}).waitFor();
  assert.equal(await page.locator("table").last().locator("tbody tr").count(),2);
  assert.equal(await button("停用此策略").count(),0);
  console.log("PASS 預覽不送單，確認後 BTC 一開一平、對帳，未啟動策略");
  page.once("dialog", d => d.accept("啟動模擬盤"));
  await button("啟動三個方向策略").click();
  await page.getByText("三策略組合運行中").waitFor();
  assert.equal(await button("停用此策略").count(),3);
  assert.equal(await page.locator("table").first().locator("tbody tr").count(),10);
  page.once("dialog", d => d.accept("停用策略"));
  await button("停用此策略").first().click();
  await page.getByText("已停用",{exact:true}).waitFor();
  await page.getByText("2 個策略運行中",{exact:true}).waitFor();
  await button("全部停止，保留部位").click();
  await page.getByText("已停止下單 · 可能留倉",{exact:true}).waitFor();
  await button("重新核對").click();
  await page.locator("table").last().locator("tbody tr").first().waitFor();
  await page.reload();
  await button("重新核對").waitFor();
  page.once("dialog", d => d.accept("全平模擬盤"));
  await button("全平模擬盤").click();
  await page.getByText("正在全平").waitFor();
  await button("重新核對").waitFor();
  await page.waitForFunction(() => [...document.querySelectorAll("table:first-of-type tbody tr td b")].every(el => el.innerText === "0"));
  const count = await page.locator("table").last().locator("tbody tr").count();
  page.once("dialog", d => d.accept("啟動模擬盤"));
  await button("啟動三個方向策略").click();
  await page.locator("table").last().locator("tbody tr").nth(count).waitFor();
  await button("全部停止，保留部位").click();
  await button("重新核對").waitFor();
  fixture.stdin.write("foreign\n"); // Stopped sessions must refresh without another click.
  await page.getByRole("alert").filter({hasText:"部位與自家成交不符"}).waitFor();
  assert.equal(await page.locator("td b").filter({hasText:"未知"}).count(),10);
  assert.ok(!(await page.locator("body").innerText()).includes("已確認空倉"));
  const ready = once(control,"line");
  fixture.stdin.write("isolated\n");
  assert.deepEqual(await ready,["isolated"]);
  page.once("dialog", d => d.accept("全平模擬盤"));
  await button("全平模擬盤").click();
  await page.getByText("全平未完成",{exact:true}).waitFor();
  const results = page.getByRole("list",{name:"逐合約平倉結果"});
  const ada = results.getByRole("listitem").filter({hasText:"ADA-USDT-SWAP"});
  const avax = results.getByRole("listitem").filter({hasText:"AVAX-USDT-SWAP"});
  assert.match(await ada.innerText(),/184 張.*不符/s);
  assert.match(await avax.innerText(),/0 張.*已核實空倉/s);
  const xrp = results.getByRole("listitem").filter({hasText:"XRP-USDT-SWAP"});
  assert.match(await xrp.innerText(),/9 張.*逐倉.*保留/s);
  console.log("PASS XRP 逐倉 9 張逐約顯示，其他已核實合約照平");
  assert.equal(await page.getByText("全平完成",{exact:true}).count(),0);
  await page.reload();
  await page.getByText("全平未完成",{exact:true}).waitFor();
  assert.match(await ada.innerText(),/184 張.*不符/s);
  console.log("PASS 手動 ADA 184 張保留，AVAX 0 張，重整仍顯示全平未完成");
  await page.setViewportSize({width:390,height:844});
  assert.ok(await page.evaluate(() => document.querySelector(".trial").scrollWidth <= 390));
  assert.deepEqual(errors,[]);
  console.log("PASS 本機四策略、連線、啟動三策略、單停、全停、重整、全平及陌生部位刷新");
} finally {
  await browser?.close();
  fixture.stdin.end();
  await exit;
}
