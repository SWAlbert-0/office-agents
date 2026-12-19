// Run from the project root with .venv/Scripts/python.exe -X utf8 -B -c "from scripts.check_editor import run; run('recovery')"
const { chromium } = require('../.runtime/browser/node_modules/playwright-core');
const assert = require('node:assert/strict');
const { randomUUID } = require('node:crypto');
const origin = 'http://127.0.0.1:' + process.argv[2];

(async () => {
  const browser = await chromium.launch({
    channel: 'chrome', headless: true, args: ['--disable-background-networking', '--no-first-run'],
  });
  try {
    const context = await browser.newContext({ locale: 'zh-CN', viewport: { width: 1366, height: 900 } });
    context.setDefaultTimeout(8000);
    const errors = [];
    context.on('page', (page) => page.on('pageerror', (error) => errors.push(error.message)));
    await context.route('**/*', (r) => {
      const url = new URL(r.request().url());
      if (url.origin === origin && !url.pathname.endsWith('/assist')) return r.continue();
      errors.push('unexpected request ' + url.pathname);
      return r.abort();
    });
    async function open(hash) {
      const page = await context.newPage();
      await page.goto(origin + '/#' + hash, { waitUntil: 'networkidle' });
      await page.waitForSelector('#recovery-state', { state: 'attached' });
      return page;
    }
    async function api(url, data) {
      const response = await context.request.fetch(origin + '/api/' + url, { method: data ? 'POST' : 'GET', data });
      assert(response.ok(), `${url} ${response.status()}`);
      return response.json();
    }
    async function widthCheck(page) {
      for (const width of [390, 768, 1366]) {
        await page.setViewportSize({ width, height: 900 });
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), `overflow ${width}`);
      }
    }
    const staged = (page) => page.waitForSelector('#recovery-state:has-text("已暂存")');
    const shot = (page, name) => page.screenshot({ path: require('node:path').join(process.argv[3], name + '.png'), animations:'disabled' });
    const plan = { department: '技术部', period: '2026Q2', sources: ['sample-projects'], title: '初始标题' };
    const { id } = await api('reports', { ...plan, blocks: [{ key: 'projects', heading: '进度', text: '初稿' }] });
    const doc = () => api('reports/' + id);
    const copies = async () => (await api('recovery/report/' + id)).items;
    const hash = 'edit/' + id;
    const a = await open(hash), b = await open(hash);
    await a.fill('#document-title', '第一标签页');
    await a.fill('.prose', '仅暂存正文 <img src=x>');
    await staged(a);
    await b.fill('#document-title', '第二标签页');
    await staged(b);
    assert.equal((await copies()).length, 2);
    assert.equal((await doc()).title, plan.title);
    await a.close();
    await b.click('[data-action=save]');
    await b.waitForSelector('.editbar:has-text("v2")');
    assert.equal((await copies()).length, 1);
    await b.close();
    const c = await open(hash);
    assert.equal(await c.inputValue('#document-title'), '第二标签页');
    await c.click('#recovery-copies');
    assert.equal(await c.locator('[data-restore]').count(), 0);
    await c.click('[data-diff]');
    await widthCheck(c);
    assert.equal(await c.locator('#modal img').count(), 0);
    await c.locator('fieldset').filter({ hasText: '仅暂存正文' }).locator('input').check();
    await shot(c, 'versions');
    await c.click('#recovery-merge');
    await c.waitForSelector('#modal', { state: 'hidden' });
    assert.equal(await c.inputValue('#document-title'), '第二标签页');
    assert((await c.innerText('.prose')).includes('仅暂存正文'));
    assert.equal((await doc()).version, 2);
    await staged(c);
    await c.click('[data-action=save]');
    await c.waitForSelector('.editbar:has-text("v3")');
    assert.equal((await copies()).length, 0);
    assert.equal((await doc()).blocks[0].text, '仅暂存正文 <img src=x>');
    await context.setOffline(true);
    await c.fill('#document-title', '网络恢复后保留');
    await c.waitForSelector('#recovery-state:has-text("暂存失败")');
    await widthCheck(c);
    await context.setOffline(false);
    await staged(c);
    await c.close();
    const d = await open(hash);
    await d.click('#recovery-copies');
    await d.click('[data-restore]');
    await d.waitForSelector('#modal', { state: 'hidden' });
    assert.equal(await d.inputValue('#document-title'), '网络恢复后保留');
    assert.equal((await doc()).title, '第二标签页');
    await d.click('[data-action=save]');
    await d.waitForSelector('.editbar:has-text("v4")');
    assert.equal((await copies()).length, 0);
    await d.fill('.prose', '放弃测试');
    await staged(d);
    await d.close();
    const e = await open(hash);
    await e.click('#recovery-copies');
    e.once('dialog', (dialog) => dialog.accept());
    await e.click('[data-drop]');
    await e.waitForSelector('#recovery-copies', { state: 'hidden' });
    assert.equal((await copies()).length, 0);
    const other = await open(hash);
    await e.fill('.prose', '并发修改正文');
    await staged(e);
    await other.fill('#document-title', '并发修改标题');
    await other.click('[data-action=save]');
    await other.waitForSelector('.editbar:has-text("v5")');
    await other.close();
    await e.click('[data-action=save]');
    await e.click('#merge');
    assert.equal(await e.inputValue('#document-title'), '并发修改标题');
    assert.equal(await e.innerText('.prose'), '并发修改正文');
    await e.click('[data-action=save]');
    await e.waitForSelector('.editbar:has-text("v6")');
    assert.equal((await copies()).length, 0);
    await e.close();

    const scope = { ...plan, prompt: '技术部项目进度报告' };
    const { fingerprint } = await api('author/preview', scope);
    const task = await api('author/start', { ...scope, engine: 'local', consent: false, request_id: randomUUID(), fingerprint });
    const writing = 'write/' + task.id;
    const first = await open(writing);
    const chapter = '.plan-line input[data-prop=heading]';
    await first.locator(chapter).first().fill('大纲暂存测试');
    await first.click('[data-action=addChapter]');
    await staged(first);
    await widthCheck(first);
    await first.close();
    const again = await open(writing);
    assert.notEqual(await again.locator(chapter).first().inputValue(), '大纲暂存测试');
    await again.click('#recovery-copies');
    await again.waitForSelector('[data-restore]');
    await shot(again, 'outline');
    await again.click('[data-restore]');
    await again.waitForSelector('#modal', { state: 'hidden' });
    assert.equal(await again.locator(chapter).first().inputValue(), '大纲暂存测试');
    assert.equal(await again.locator(chapter).last().inputValue(), '补充分析');
    await staged(again);
    await again.click('[data-action=saveOutline]');
    await again.waitForSelector('#outline-state:has-text("已保存调整")');
    assert.deepEqual((await api('recovery/outline/' + task.id)).items, []);
    assert.equal((await api('author/' + task.id)).outline.sections[0].heading, '大纲暂存测试');
    assert.deepEqual(errors, []);
    console.log('PASS Chrome recovery, private tab cleanup, selective merge, offline retry, discard, outline and widths');
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
