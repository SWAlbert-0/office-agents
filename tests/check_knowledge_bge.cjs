// Run with node. Serve only the knowledge UI and controlled replies inside Playwright.
const assert = require('node:assert/strict');
const path = require('node:path');
const { chromium } = require('../.runtime/browser/node_modules/playwright-core');
const root = path.resolve(__dirname, '..');
const tmp = path.join(root, '.runtime');
const base = 'http://127.0.0.1:52399';
const source = { id: 'a'.repeat(32), name: '测试纪要.txt', count: 14, chars: 155, digest: 'b'.repeat(64), added: '2026-01-01' };
const row = (i, text) => ({ id: i.toString(16).padStart(32, '0'), source: source.id, seq: i,
  name: source.name, digest: source.digest, text, locator: `第 ${i} 行` });
const related = { ...row(14, '服务响应慢，需跟进。'), match: 'semantic' };
const exact = Array.from({ length: 13 }, (_, i) => row(i + 1, `请求超时 ${i + 1}`));
const html = `<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<link rel="stylesheet" href="workspace.css"><link rel="stylesheet" href="knowledge.css">
<body><div id="shell"><main id="page"></main></div><dialog id="modal"></dialog><div id="toast" hidden></div>
<script type="module">import { knowledgePage, pickReferences } from './knowledge.js';
window.pick = () => pickReferences([], items => window.chosen = items, '未授权的建报需求');
await knowledgePage();</script></body></html>`;

async function check() {
  Object.assign(process.env, { TEMP: tmp, TMP: tmp, TMPDIR: tmp });
  const browser = await chromium.launch({
    channel: 'chrome', headless: true, args: ['--disable-background-networking', '--no-first-run'],
  });
  try {
    const page = await browser.newPage({ locale: 'zh-CN', viewport: { width: 1366, height: 900 } });
    const calls = [], errors = [];
    page.setDefaultTimeout(6000);
    page.on('pageerror', (e) => errors.push(e.message));
    await page.route('**/*', (r) => {
      const url = new URL(r.request().url());
      if (url.origin !== base) return r.abort();
      if (url.pathname === '/') return r.fulfill({ contentType: 'text/html', body: html });
      if (/^\/(knowledge\.js|ui\.js|session\.js|workspace\.css|knowledge\.css)$/.test(url.pathname))
        return r.fulfill({ path: path.join(root, 'web', url.pathname.slice(1)) });
      if (url.pathname === '/api/knowledge') return r.fulfill({ json: [source] });
      if (url.pathname === '/api/knowledge/search') {
        const body = r.request().postDataJSON();
        calls.push(body);
        const result = { next: null, items: [exact[0]], hints: [] };
        if (body.mode === 'hybrid' && body.query === '故障') {
          Object.assign(result, { mode: 'keyword', fallback: 'unavailable', items: [] });
        } else if (body.mode === 'hybrid') {
          Object.assign(result, { mode: 'hybrid', items: [...exact.slice(0, 12), related], next: 12,
            semantic: { candidates: 14, related: 1, limited: false } });
        } else if (body.offset) result.items = exact.slice(12);
        return r.fulfill({ json: result });
      }
      return r.abort();
    });
    await page.goto(base, { waitUntil: 'networkidle' });
    const ui = page.locator('#kb-host');
    const consent = ui.locator('.kb-hybrid input');
    const search = ui.locator('.kb-search input');
    await ui.locator('.kb-hit').waitFor();
    assert.equal(calls.length, 1);
    assert.equal(calls[0].mode, undefined);
    assert.equal(await consent.isChecked(), false);
    await consent.focus();
    await consent.press('Space');
    await ui.locator('.kb-hybrid small').waitFor();
    assert.match(await ui.locator('.kb-hybrid').innerText(), /48.*原文/);
    await search.press('Enter');
    assert.equal(calls.length, 1);
    await search.fill('请求超时');
    await search.press('Enter');
    await ui.locator('.kb-related').waitFor().catch(async (err) => {
      console.error(calls, errors, await ui.innerText());
      throw err;
    });
    assert.equal(calls[1].mode, 'hybrid');
    assert.equal(calls[1].consent, true);
    assert.equal(await consent.isChecked(), false);
    assert.equal(await ui.locator('.kb-picked').count(), 0);
    assert.match(await ui.locator('.kb-status').innerText(), /14 段.*1 段/);
    const checkWidth = async () => {
      for (const width of [390, 768, 1366]) {
        await page.setViewportSize({ width, height: 844 });
        const overflow = await page.evaluate(() => [document.documentElement,
          ...document.querySelectorAll('dialog[open],.kb-layout,.kb-reader,.kb-hybrid,.kb-hit,.kb-status')]
          .filter((e) => e.clientWidth && e.scrollWidth > e.clientWidth + 1).map((e) => e.className));
        assert.deepEqual(overflow, [], `overflow at ${width}: ${overflow}`);
      }
    };
    await checkWidth();
    await ui.locator('[data-kb=more]').click();
    await ui.locator('.kb-hit').nth(13).waitFor();
    assert.equal(calls[2].offset, 12);
    assert.equal(calls[2].mode, undefined);
    assert.equal(await ui.locator('.kb-related').count(), 1);
    await consent.check();
    await ui.locator('.kb-catalog [data-id]').last().click();
    await ui.locator('.kb-related').waitFor({ state: 'hidden' });
    assert.equal(await consent.isChecked(), false);
    assert.equal(calls.at(-1).source, source.id);
    assert.equal(calls.at(-1).mode, undefined);
    await search.fill('故障');
    await consent.check();
    await ui.locator('.kb-search button').click();
    await ui.locator('.kb-status:has-text("暂不可用")').waitFor();
    assert.match(await ui.locator('.kb-status').innerText(), /仅显示关键词结果/);
    await page.evaluate(() => window.pick());
    const picker = page.locator('#kb-picker');
    await picker.locator('.kb-hit').waitFor();
    assert.equal(calls.at(-1).mode, undefined);
    assert.equal(calls.at(-1).brief, '未授权的建报需求');
    await picker.locator('.kb-search input').fill('请求超时');
    await picker.locator('.kb-hybrid input').check();
    await checkWidth();
    await picker.locator('.kb-search button').click();
    await picker.locator('.kb-related').waitFor();
    assert.equal(calls.at(-1).brief, '');
    assert.equal(calls.at(-1).consent, true);
    await picker.locator('.kb-hit:has(.kb-related) [data-kb=add]').click();
    await picker.locator('[data-kb=done]').click();
    assert.deepEqual(await page.evaluate(() => window.chosen.map((item) => item.text)), [related.text]);
    assert.deepEqual(errors, []);
    console.log('PASS library and picker, one-shot consent, paging, fallback, keyboard, 390/768/1366');
  } finally {
    await browser.close();
  }
}
check().catch((error) => { console.error(error); process.exitCode = 1; });
