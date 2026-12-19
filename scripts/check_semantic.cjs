// Real, opt-in local BGE-M3 lookup in a temporary knowledge store. Requires Ollama on the host.
const { chromium } = require('../.runtime/browser/node_modules/playwright-core');
const assert = require('node:assert/strict');
const path = require('node:path');
const origin = 'http://127.0.0.1:' + process.argv[2];
const out = process.argv[3];
(async () => {
  const browser = await chromium.launch({
    channel: 'chrome',
    headless: true,
    args: ['--disable-background-networking', '--no-first-run'],
  });
  try {
    const page = await browser.newPage({ viewport: { width: 1366, height: 845 }, locale: 'zh-CN' });
    page.setDefaultTimeout(45000);
    const searches = [];
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message));
    await page.route('**/*', (route) => {
      const req = route.request();
      const url = new URL(req.url());
      if (url.origin !== origin || url.pathname.includes('/author/start')) {
        errors.push('unexpected request');
        return route.abort();
      }
      if (url.pathname === '/api/knowledge/search' && req.postDataJSON().mode === 'hybrid')
        searches.push(req.postDataJSON());
      return route.continue();
    });
    const material = [
      '客服收到的服务请求响应慢，首次回复超过承诺时限。',
      '车辆离开园区前需到门卫出示出门条。',
      '服务主管安排周五复盘投诉处理记录。',
      '采购计划要求三家供应商分别提交报价，择优签约。',
      '档案室要求纸质合同按签订年份分柜存放。',
    ];
    const imported = await page.request.post(
      origin + '/api/knowledge/import?filename=' + encodeURIComponent('窗口例会纪要（模拟）.txt'),
      { data: Buffer.from(material.join('\n')), headers: { 'Content-Type': 'application/octet-stream' } },
    );
    assert(imported.ok());
    await page.goto(origin + '/#knowledge');
    const search = page.locator('.kb-search input');
    const consent = page.locator('.kb-hybrid input');
    await page.locator('.kb-hit').first().waitFor();
    await search.fill('请求超时');
    await search.press('Enter');
    await page.locator('.kb-empty').waitFor();
    assert.equal(searches.length, 0);
    await consent.check();
    await search.press('Enter');
    await page.locator('.kb-related').first().waitFor();
    assert.match(await page.locator('.kb-original').first().innerText(), /首次回复超过承诺时限/);
    assert(!(await consent.isChecked()));
    assert.equal(searches.length, 1);
    assert.equal(searches[0].consent, true);
    await page.locator('[data-kb=add]').first().click();
    await page.waitForFunction(() => document.querySelector('.kb-notes').textContent.includes('首次回复'));
    for (const width of [1366, 390]) {
      await page.setViewportSize({ width, height: 885 });
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
      await page.screenshot({
        path: path.join(out, `bge-${width}.png`),
        animations: 'disabled',
        fullPage: true,
      });
    }
    assert.deepEqual(errors, []);
    console.log(
      'PASS actual BGE-M3, keyword miss, explicit consent, related note, manual citation and widths',
    );
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
