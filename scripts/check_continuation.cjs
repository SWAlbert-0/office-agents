// Only run through check_continuation.py, against its temporary local server.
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
  const page = await browser.newPage({ viewport: { width: 1366, height: 860 }, locale: 'zh-CN' });
  page.setDefaultTimeout(10000);
  const errors = [],
    resumes = [];
  page.on('pageerror', (e) => errors.push(e.message));
  await page.route('**/*', (r) => {
    const req = r.request(),
      u = new URL(req.url());
    if (u.origin !== origin) return r.abort();
    if (req.method() === 'POST' && u.pathname.endsWith('/resume')) resumes.push(req.postDataJSON());
    return r.continue();
  });
  const wait = (selector) => page.locator(selector).first().waitFor();
  const click = (selector) => page.locator(selector).first().click();
  const shot = (name) => page.screenshot({ path: path.join(out, name + '.png'), animations: 'disabled' });
  const get = async (url) => (await page.request.get(origin + '/api/' + url)).json();
  const post = async (url, data) => {
    const r = await page.request.post(origin + '/api/' + url, { data });
    assert(r.ok(), await r.text());
    return r.json();
  };
  try {
    const quarter = await post('tasks', { prompt: '行政部第一季度工作汇报' });
    await page.goto(origin + '/quick.html?task=' + quarter.id, { waitUntil: 'networkidle' });
    await wait('#task.failed #continue-task');
    assert.match(await page.innerText('#stage-advice'), /4 个步骤/);
    await shot('quarter');
    await click('#continue-task');
    await wait('#confirm-submit:enabled');
    await click('#cancel-submit');
    assert.equal(resumes.length, 0);
    await click('#continue-task');
    await wait('#confirm-submit:enabled');
    await click('#confirm-submit');
    await wait('#task.completed');
    await wait('#events li:has-text("沿用原任务")');
    assert.equal(await page.locator('#events li:has-text("沿用原任务")').count(), 4);
    assert.equal(resumes.length, 1);
    const old = await get('tasks/' + quarter.id);
    assert(old.continued_as && old.status === 'failed');
    await page.goto(origin + '/quick.html?task=' + quarter.id, { waitUntil: 'networkidle' });
    await click('#continue-task');
    await wait('#task.completed');
    assert.equal(resumes.length, 1);
    const doc = await post('reports', {
      title: '选区演练',
      department: '技术部',
      period: '2026Q2',
      sources: ['sample-attendance'],
      blocks: [{ key: 'attendance', heading: '人员考勤', text: '请核对。PRIVATE_AFTER' }],
    });
    const task = await post(`reports/${doc.id}/assist`, {
      version: 1,
      key: 'attendance',
      instruction: '请统计岗核对日结单',
      selection: { start: 0, quote: '请核对。' },
      consent: true,
    });
    await page.goto(`${origin}/#edit/${doc.id}/${task.id}`, { waitUntil: 'networkidle' });
    await wait('[data-action=resumeAssist]');
    await click('[data-action=resumeAssist]');
    await wait('#modal[open] #consent');
    const modal = await page.innerText('#modal');
    assert.match(modal, /沿用 4 个已核验步骤/);
    assert.doesNotMatch(modal, /PRIVATE_|出勤率为/);
    await shot('scope');
    await click('[data-action=sendAI]');
    await wait('#dialog-error:visible');
    assert.equal(resumes.length, 1);
    await page.check('#consent');
    await click('[data-action=sendAI]');
    await wait('[data-action=adopt]');
    assert.deepEqual(resumes, [{ consent: true }, { consent: true }]);
    assert.match(await page.innerText('.proposal'), /统计岗核对日结单/);
    assert.equal((await get('reports/' + doc.id)).version, 1);
    assert.deepEqual(errors, []);
    console.log(
      'PASS Chrome cancellation, confirmation, checkpoint reuse, continuation links and edit proposal',
    );
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
