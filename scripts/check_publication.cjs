const { chromium } = require('../.runtime/browser/node_modules/playwright-core');
const assert = require('node:assert/strict'),
  crypto = require('node:crypto'),
  path = require('node:path'),
  fs = require('node:fs');
const origin = 'http://127.0.0.1:' + process.argv[2],
  out = process.argv[3];
const sizes = [320, 360, 390, 540, 640, 680, 681, 760, 761, 768, 860, 861, 960, 1024, 1160, 1366, 1600];
const failures = [];
const go = (p, h) => p.goto(origin + '/#' + h, { waitUntil: 'networkidle' });
const act = (p, a) => p.locator(`[data-action="${a}"]:visible`).first().click();
const wait = (p, s) => p.locator(s).first().waitFor();
async function size(p, width = 1440, height = 960) {
  await p.setViewportSize({ width, height });
  await p.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))));
}
async function check(p, stage) {
  for (const w of sizes) {
    await size(p, w, 844);
    const over = await p.evaluate(() =>
      [
        document.documentElement,
        ...document.querySelectorAll(
          'dialog[open],.proof-body,.proof-right,.proof-left,.proof-shelf,.proof-info,.proof-footer,.proof-nav,.canvas',
        ),
      ]
        .filter((n) => n.clientWidth && n.scrollWidth > n.clientWidth + 1)
        .map((n) => [n.className, n.clientWidth, n.scrollWidth]),
    );
    assert.deepEqual(over, [], stage + w + JSON.stringify(over));
  }
  await size(p);
  await p.evaluate(() => {
    scrollTo(0, 0);
    document.querySelector('#modal').scrollTop = 0;
  });
  console.log('PASS widths', stage, sizes.length);
}
async function frames(p, n = 60) {
  await p.evaluate(
    (n) =>
      new Promise((r) => {
        function tick() {
          if (--n <= 0) r();
          else requestAnimationFrame(tick);
        }
        tick();
      }),
    n,
  );
}
async function shot(p, label) {
  await p.mouse.move(1, 1);
  assert.equal(await p.locator('input[type=password],#invite-code').count(), 0);
  await frames(p);
  const image = await p.screenshot({ animations: 'disabled', style: '#toast{visibility:hidden}' });
  fs.writeFileSync(path.join(out, label + '.png'), image, { flag: 'wx' });
}
async function proof(p) {
  await wait(p, '#proof-state:has-text("共")');
  await wait(p, '#proof-frame iframe');
}
async function downloads(p, label) {
  await act(p, 'export');
  for (const ext of ['docx', 'pdf', 'md']) {
    const [file] = await Promise.all([
      p.waitForEvent('download'),
      p.click(`#modal a[href*="/export/${ext}"]`),
    ]);
    const dest = path.join(out, label + '.' + ext);
    assert(!fs.existsSync(dest));
    await file.saveAs(dest);
  }
  await act(p, 'close');
}
(async () => {
  const browser = await chromium.launch({
    channel: 'chrome',
    headless: true,
    args: ['--disable-background-networking', '--no-first-run'],
  });
  async function account(login, name, code) {
    const p = await browser.newPage({ viewport: { width: 1440, height: 960 }, locale: 'zh-CN' });
    p.setDefaultTimeout(9000);
    p.on('pageerror', (e) => {
      failures.push(e.message);
      console.error(e.message);
    });
    await p.route(/^https?:/, (r) => {
      if (new URL(r.request().url()).origin !== origin) {
        failures.push('unexpected network');
        return r.abort();
      }
      return r.continue();
    });
    const res = await p.request.post(origin + '/api/' + (code ? 'join' : 'bootstrap'), {
      headers: { 'X-Office-Session': 'start' },
      data: {
        login,
        name,
        password: crypto.randomBytes(20).toString('hex'),
        ...(code ? { code } : { space: '综合服务部（模拟）' }),
      },
    });
    assert.equal(res.status(), 200);
    return p;
  }
  try {
    const a = await account('writer', '撰写岗'),
      csrf = (await (await a.request.get(origin + '/api/session')).json()).csrf;
    const invite = await a.request.post(origin + '/api/invites', {
        headers: { 'X-Office-Session': csrf },
      }),
      b = await account('reviewer', '审核岗', (await invite.json()).code);
    await go(a, 'templates');
    await wait(a, '.proof-shelf');
    await check(a, 'examples');
    await shot(a, '01-完整样例');
    await a.click('[data-action=createExample][data-id=operations]');
    await wait(a, '.proof-info');
    const did = new URL(a.url()).hash.split('/')[1];
    const api = origin + '/api/reports/' + did;
    assert.equal((await b.request.get(api + '/figures?version=1')).status(), 404);
    await check(a, 'editor');
    await shot(a, '02-运营草稿');
    await act(a, 'design');
    await proof(a);
    await check(a, 'layout');
    await shot(a, '03-排版与实页');
    await a.selectOption('#proof-page', '1');
    await shot(a, '04-封面');
    await a.selectOption('#proof-page', '2');
    await shot(a, '05-可点击目录');
    await a.click('[data-proof=decision]');
    await a.check('#proof-break');
    await a.click('#proof-up');
    assert.equal(await a.locator('#proof-list button').first().getAttribute('data-proof'), 'decision');
    await a.click('#proof-down');
    await a.uncheck('#proof-break');
    await a.click('[data-proof=services]');
    await a.selectOption('#proof-placement', 'after');
    await a.fill(
      '#proof-summary',
      (await a.inputValue('#proof-summary')) + '\n复核时请核对开放日，按实际开放时段比较。',
    );
    await a.click('#proof-refresh');
    await proof(a);
    await shot(a, '06-图表位置调整');
    await a.click('#proof-context');
    await a.setInputFiles('#kb-picker .kb-input', path.join(out, '窗口值班纪要-模拟.txt'));
    await wait(a, '.kb-hit:has-text("分时预约")');
    await shot(a, '07-选择值班纪要');
    await a.click('.kb-hit:has-text("分时预约") [data-kb=add]');
    await a.click('[data-kb=done]');
    await proof(a);
    await wait(a, '.proof-record');
    await a.locator('.proof-record').scrollIntoViewIfNeeded();
    await shot(a, '08-附加相关记录');
    await size(a, 390, 844);
    await a.evaluate(() => (document.querySelector('#modal').scrollTop = 0));
    await shot(a, '09-手机排版');
    await a.click('#proof-paper');
    await wait(a, '#proof-frame iframe');
    await shot(a, '18-手机分页');
    await a.click('#proof-config');
    await size(a);
    await a.emulateMedia({ colorScheme: 'dark' });
    await shot(a, '10-深色校样');
    await a.emulateMedia({ colorScheme: 'light' });
    assert.equal((await (await a.request.get(api)).json()).version, 1);
    await a.click('#proof-apply');
    await act(a, 'save');
    await wait(a, '.editbar:has-text("v2")');
    await act(a, 'sendReview');
    await a.selectOption('#team-person', { label: '审核岗 · reviewer' });
    await a.fill('#review-note', '内部意见 · 请核对开放日口径。');
    await act(a, 'confirmSubmit');
    await wait(a, '.editbar:has-text("v3")');
    await go(b, 'review');
    await b.click('.tray-item .btn');
    await wait(b, '[data-action=decide]');
    await act(b, 'proof');
    await proof(b);
    await check(b, 'review');
    await shot(b, '11-审核人核对');
    await act(b, 'close');
    await b.click('[data-action=decide][data-id=approve]');
    await act(b, 'confirmDecision');
    await wait(b, '.editbar:has-text("v4")');
    await shot(b, '12-运营月报定稿');
    await downloads(b, '运营月报-模拟-v4');
    for (const [key, label, title] of [
      ['delivery', '13-项目交付', '项目进度'],
      ['office', '14-行政对照', '行政季报'],
    ]) {
      await go(a, 'templates');
      await a.click(`[data-action=createExample][data-id=${key}]`);
      await wait(a, '.proof-info');
      await act(a, 'design');
      await proof(a);
      await shot(a, label);
      if (key === 'office') {
        await a.click('[data-proof=surveys]');
        await shot(a, '15-回访问卷');
      } else {
        await a.selectOption('#proof-detail', 'name');
        await a.click('#proof-refresh');
        await proof(a);
        await a.locator('#proof-tools summary').last().click();
        await a.locator('#proof-tools details').last().scrollIntoViewIfNeeded();
        await shot(a, '16-项目交叉表');
      }
      await act(a, 'close');
      await downloads(a, title + '-模拟-v1');
    }
    await go(a, 'data');
    await act(a, 'upload');
    await a.setInputFiles('#file', path.join(out, '服务办理量-模拟.csv'));
    await a.selectOption('[data-field=category]', '业务类别');
    await check(a, 'category');
    await shot(a, '17-选填类别映射');
    await act(a, 'importData');
    await wait(a, '#sources');
    await a.waitForFunction(
      () => !document.querySelector('dialog').open || !document.querySelector('#mapping'),
    );
    // An ordinary uploaded ledger starts in basic mode. The same controls must work here.
    await a.click('#modal a[href*="#new/source/"]');
    await a.selectOption('#period', '2026-04');
    await act(a, 'createReport');
    await wait(a, '.proof-info');
    const ordinary = origin + '/api/reports/' + new URL(a.url()).hash.split('/')[1];
    const saved = async () => (await a.request.get(ordinary)).json();
    assert.equal((await saved()).layout, undefined);
    await act(a, 'design');
    await proof(a);
    await a.click('[data-proof=services]');
    await a.selectOption('#proof-detail', 'category');
    await a.fill('#proof-summary', '按渠道核对四月办理量。');
    await a.click('#proof-context');
    await wait(a, '#kb-picker');
    await act(a, 'close');
    await proof(a);
    assert.equal(await a.inputValue('#proof-detail'), 'category');
    assert.equal(await a.inputValue('#proof-summary'), '按渠道核对四月办理量。');
    await a.click('#proof-apply');
    await act(a, 'preview');
    await wait(a, '#rendered:has-text("现场受理")');
    await act(a, 'close');
    await act(a, 'save');
    await wait(a, '.editbar:has-text("v2")');
    const v2 = await saved();
    assert.equal(v2.exhibits.services.series.category.rows[0][4], '-110');
    assert.equal(v2.exhibits.services.series.history.target, null);
    await act(a, 'design');
    await proof(a);
    a.once('dialog', (d) => d.accept());
    await a.click('#proof-basic');
    await act(a, 'save');
    await wait(a, '.editbar:has-text("v3")');
    assert.equal((await saved()).layout, undefined);
    const prior = await a.request.post(ordinary + '/proof?version=2', {
      headers: { 'X-Office-Session': csrf },
    });
    assert.equal(prior.status(), 200);
    assert.equal(prior.headers()['content-type'], 'application/pdf');
    console.log('PASS uploaded ledger, cancel picker, preview, save, clear layout, earlier PDF');
    assert.deepEqual(failures, []);
    console.log(
      'PASS three reports, optional mapping, uncommitted proof, page jumps, ordering, placement, excerpt, approval, nine downloads',
    );
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
