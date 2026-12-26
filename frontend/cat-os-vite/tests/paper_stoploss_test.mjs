// Headless. Windows CI ships Chrome; CATOS_CHROME may point to a local Chromium executable.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { existsSync } from 'node:fs';
import { build } from 'esbuild';
import { chromium } from 'playwright-core';

test('Paper 全平失敗列殘倉，日損停機顯示換日說明', async t => {
  const root = fileURLToPath(new URL('..', import.meta.url));
  const bundle = await build({
    absWorkingDir: root, bundle: true, write: false, jsx: 'automatic',
    stdin: { resolveDir: root, loader: 'tsx', contents: `
      import { createRoot } from 'react-dom/client';
      import { Toaster } from 'sonner';
      import { CorePortfolioRiskActionsPanel, CorePortfolioPaperReconcilePanel, CorePortfolioOverviewBand }
        from './src/components/catos/core-portfolio-panels';
      createRoot(document.querySelector('main')).render(<>
        <CorePortfolioRiskActionsPanel/><CorePortfolioPaperReconcilePanel/><Toaster/>
        {location.pathname === '/overview-test' && <CorePortfolioOverviewBand/>}
      </>);
    ` },
  });
  const executablePath = process.env.CATOS_CHROME || chromium.executablePath();
  const browser = await chromium.launch(existsSync(executablePath) ? { executablePath } : { channel: 'chrome' });
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(4000);
    const trading = { strategy_enabled: {}, carry_pairs: [], reconcile: { reconciled: true }, reconcile_rows: [] };
    const message = '今天虧損達到上限，已全部平倉，明天才會恢復。';
    let status = 200;
    let failed = false, empty = false;
    await page.route('**/*', route => {
      const url = route.request().url();
      if (url.endsWith('/overview')) return route.fulfill({ json: {
        account: { disaster_daily_loss_pct: '13' }, pools: {}, strategies: [], can_step_forward: true,
        step_count: failed ? 3 : 0, reconcile: trading.reconcile,
      } });
      if (url.endsWith('/trading')) return route.fulfill({ json: failed ?
        { ...trading, reconcile_rows: [{ inst_id: 'BTC-USDT', virtual_legs: [] }] } : trading });
      if (url.endsWith('/flatten-all') && empty) return route.fulfill({ json: {
        action: { ok: false, remaining_positions: {}, message: '全平失敗，帳務對帳異常' }, trading,
      } });
      if (url.endsWith('/flatten-all')) return route.fulfill({
        status, json: { action: { ok: false, remaining_positions: { 'BTC-USDT': '0.003' } },
          message: '全平失敗，剩餘部位 BTC-USDT 0.003', trading },
      });
      if (url.endsWith('/paper/step') && route.request().postDataJSON().advance_days > 1) {
        failed = true;
        return route.fulfill({ status: 409, json: { message: '全平失敗，剩餘部位 BTC-USDT 0.003' } });
      }
      if (url.endsWith('/paper/step')) return route.fulfill({ json: { step: { ok: true, message }, overview: {} } });
      return route.fulfill({ contentType: 'text/html', body: '<main></main>' });
    });
    // Neither panel should offer actions or silently disappear on a source mismatch.
    const blocked = '請用 CATOS_LITE_DATA_DIR 指定原本的行情資料夾，再重新啟動 CatOS。';
    await page.route('**/trading', route => route.fulfill({ status: 409, json: { message: blocked } }));
    await page.goto('http://paper.test/');
    await page.addScriptTag({ content: bundle.outputFiles[0].text });
    await page.getByRole('alert').filter({ hasText: blocked }).nth(1).waitFor();
    assert.equal(await page.getByRole('button', { name: /推進|全平/ }).count(), 0);
    await page.unroute('**/trading');
    for (status of [200, 409]) {
      await page.goto('http://paper.test/');
      await page.addScriptTag({ content: bundle.outputFiles[0].text });
      await page.getByText('4. Paper 全平清倉').click();
      await page.getByPlaceholder('請輸入：全平清倉').fill('全平清倉');
      await page.getByRole('button', { name: '確認全平清倉' }).click();
      const toast = page.locator('[data-sonner-toast]').first();
      await toast.waitFor();
      assert.match(await toast.innerText(), /失敗.*BTC-USDT 0\.003/);
      assert.doesNotMatch(await page.locator('body').innerText(), /已完成 Paper/);
    }
    await page.goto('http://paper.test/');
    await page.addScriptTag({ content: bundle.outputFiles[0].text });
    await page.getByText('推進 1 日調倉', { exact: true }).click();
    await page.getByText(message, { exact: true }).waitFor();
    assert.doesNotMatch(await page.locator('body').innerText(), /已推進/);
    await page.goto('http://paper.test/overview-test');
    await page.addScriptTag({ content: bundle.outputFiles[0].text });
    await page.getByText('+7 日').waitFor();
    await t.test('總覽顯示設定的全平線', async () => {
      assert.match(await page.locator('body').innerText(), /-13% 全平/);
    });
    await t.test('空殘倉清單顯示對帳原因', async () => {
      empty = true;
      await page.getByText('4. Paper 全平清倉').click();
      await page.getByPlaceholder('請輸入：全平清倉').fill('全平清倉');
      await page.getByRole('button', { name: '確認全平清倉' }).click();
      await page.getByText('全平失敗，帳務對帳異常').waitFor();
    });
    for (const [button, updated] of [['+5 日', 'BTC-USDT'], ['+7 日', '已推進 3 步']]) {
      await t.test(button + ' 失敗後刷新', async () => {
        failed = false;
        await page.goto('http://paper.test/overview-test');
        await page.addScriptTag({ content: bundle.outputFiles[0].text });
        await page.getByText(button, { exact: true }).click();
        await page.getByText(updated, { exact: true }).waitFor();
      });
    }
  } finally {
    await browser.close();
  }
});
