// Run only via check_local_author.py with its disposable server and controlled model.
const { chromium } = require('../.runtime/browser/node_modules/playwright-core');
const path = require('node:path'),
  assert = require('node:assert/strict');
const origin = 'http://127.0.0.1:' + process.argv[2],
  out = process.argv[3];
(async () => {
  const browser = await chromium.launch({
    channel: 'chrome',
    headless: true,
    args: ['--disable-background-networking', '--no-first-run'],
  });
  const page = await browser.newPage({ viewport: { width: 1440, height: 960 }, locale: 'zh-CN' });
  const errors = [],
    posts = [];
  let available = false;
  page.on('pageerror', (e) => errors.push(e.message));
  page.setDefaultTimeout(10000);
  const L = (s) => page.locator(s),
    wait = (s) => L(s).first().waitFor(),
    act = (k) => L(`[data-action=${k}]:visible`).first().click();
  const shot = (name) => page.screenshot({ path: path.join(out, name + '.png'), animations: 'disabled' });
  await page.route('**/*', (r) => {
    const req = r.request(),
      url = new URL(req.url());
    if (url.origin !== origin) return r.abort();
    if (url.pathname === '/api/author/local-model' && !available)
      return r.fulfill({ json: { available: false } });
    if (req.method() === 'POST' && /\/(start|approve|retry)$/.test(url.pathname))
      posts.push(req.postDataJSON());
    return r.continue();
  });
  const widths = async () => {
    for (const width of [320, 390, 760, 960, 1100, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      await page.evaluate(() => new Promise((d) => requestAnimationFrame(() => requestAnimationFrame(d))));
      assert(
        await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1),
        'overflow ' + width,
      );
    }
  };
  try {
    for (const [kind, head, fields, rows] of [
      ['attendance', ['应到', '实到'], ['expected', 'attended'], ['01,180,175', '02,142,130', '03,180,175']],
      [
        'surveys',
        ['编号', '评分'],
        ['id', 'score'],
        ['01,A,5', '01,B,4', '02,C,5', '02,D,2', '03,E,5', '03,F,2', '03,G,4', '03,H,'],
      ],
    ]) {
      const cols = ['部门', '月份', ...head],
        mapping = Object.fromEntries(['department', 'date', ...fields].map((name, i) => [name, cols[i]]));
      const text = '\ufeff' + [cols.join(','), ...rows.map((line) => '行政服务部,2026-' + line)].join('\n');
      const res = await page.request.post(origin + '/api/sources/import', {
        params: { kind, filename: kind + '-模拟.csv', mapping: JSON.stringify(mapping) },
        headers: { 'Content-Type': 'application/octet-stream' },
        data: Buffer.from(text),
      });
      assert(res.ok(), await res.text());
    }
    await page.goto(origin + '/#home', { waitUntil: 'networkidle' });
    await L('#home-prompt').fill('写行政服务部2026年第一季度考勤与满意度报告，联合分析并列出跟进建议。');
    await act('beginWrite');
    await wait('.scope-check');
    assert.equal(await L('.engine').count(), 3);
    await L('input[name=engine][value=ollama]').check();
    await widths();
    await L('input[name=engine][value=ollama]').scrollIntoViewIfNeeded();
    await shot('01-models');
    await act('planBrief');
    await wait('text=未检测到本机 qwen3.5:4b');
    assert.equal(posts.length, 0);
    available = true;
    await act('planBrief');
    await wait('#modal[open] #write-consent');
    assert.match(await L('#modal').innerText(), /仅发送至本机 Ollama/);
    assert.equal(await L('[data-action=submitRun]').isDisabled(), true);
    await act('close');
    assert.equal(posts.length, 0);
    await act('planBrief');
    await wait('#modal[open] #write-consent');
    await L('#write-consent').check();
    await act('submitRun');
    await wait('.plan-line');
    assert.equal(posts[0].engine, 'ollama');
    assert.equal(posts.length, 1);
    await widths();
    await shot('02-outline');
    await act('writeReport');
    await wait('#modal[open] #write-consent');
    assert.match(await L('#modal').innerText(), /确认本机起草/);
    assert.doesNotMatch(await L('#modal').innerText(), /开始协作|后续各角色|可能计费/);
    await shot('03-confirm');
    await L('#write-consent').check();
    await act('submitRun');
    await wait('.finished');
    assert.equal(posts.length, 2);
    assert.equal(await L('.step-entry').count(), 5);
    assert.match(await L('.results').innerText(), /同一本机模型/);
    await widths();
    await shot('04-complete');
    await L('.finished a').click();
    await wait('#paper');
    assert.match(await L('#paper').innerText(), /百分点/);
    await shot('05-draft');
    assert.deepEqual(errors, []);
    console.log(
      'PASS controlled Chrome failure, cancel, consent, three engines, 6 widths, draft and active model labels',
    );
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
