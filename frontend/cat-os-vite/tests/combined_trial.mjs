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
ex = Exchange()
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
                ex.pos["BTC-USDT-SWAP"] = 1
        server.should_exit = True
    threading.Thread(target=control, daemon=True).start()
    print(sock.getsockname()[1], flush=True)
    server.run(sockets=[sock])
`], {cwd, windowsHide:true, stdio:["pipe", "pipe", "inherit"]});
const exit = once(fixture,"exit");
let browser;
try {
  const [port] = await once(createInterface({input:fixture.stdout}), "line");
  const origin = "http://127.0.0.1:" + Number(port);
  browser = await loadPlaywright().chromium.launch();
  const page = await browser.newPage();
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  await page.route("**/*", r => r.request().url().startsWith(origin+"/") ? r.continue() : r.abort());
  const button = name => page.getByRole("button",{name,exact:true});
  await page.goto(origin);
  await page.getByRole("checkbox").click();
  await page.waitForFunction(() => document.querySelector("input[type=checkbox]").checked);
  await page.waitForFunction(() => !document.body.innerText.includes("未啟用"));
  await button("模擬下一天").click();
  await page.getByText(/第 1 \/ 31 天/).waitFor();
  await button("停止").click();
  await button("解除停止").waitFor();
  await page.getByRole("link",{name:"OKX 模擬盤"}).click();
  for (const key of ["API Key","Secret Key","Passphrase"]) await page.getByLabel(key,{exact:true}).fill("dummy");
  await button("連線檢查").click();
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
  fixture.stdin.write("foreign\n"); // Stopped sessions must refresh without another click.
  await page.getByRole("alert").filter({hasText:"部位與自家成交不符"}).waitFor();
  assert.equal(await page.locator("td b").filter({hasText:"未知"}).count(),10);
  assert.ok(!(await page.locator("body").innerText()).includes("已確認空倉"));
  await page.setViewportSize({width:390,height:844});
  assert.ok(await page.evaluate(() => document.querySelector(".trial").scrollWidth <= 390));
  assert.deepEqual(errors,[]);
  console.log("PASS 本機四策略、連線、啟動三策略、單停、全停、重整、全平及陌生部位刷新");
} finally {
  await browser?.close();
  fixture.stdin.end();
  await exit;
}
