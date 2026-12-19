// Four isolated browser contexts, a single local worker. Never capture populated credential fields.
const { chromium } = require('../.runtime/browser/node_modules/playwright-core');
const assert = require('node:assert/strict'),
  path = require('node:path'),
  crypto = require('node:crypto');
const origin = 'http://127.0.0.1:' + process.argv[2],
  out = process.argv[3];
const widths = [
  320, 360, 390, 540, 640, 760, 761, 768, 900, 960, 961, 1024, 1160, 1161, 1280, 1366, 1600,
];
const errors = [];
const wait = (p, s) => p.locator(s).first().waitFor();
const act = (p, key) => p.locator(`[data-action="${key}"]:visible`).first().click();
const v = (p, n) => wait(p, `.editbar:has-text("v${n}")`);
async function size(p, width = 1440, height = 900) {
  await p.setViewportSize({ width, height });
  await p.evaluate(
    () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))),
  );
}
async function check(p, stage) {
  for (const w of widths) {
    await size(p, w, 844);
    const overflow = await p.evaluate(() =>
      [
        document.documentElement,
        ...document.querySelectorAll(
          '.gate,#signin,dialog[open],.tray-item,.member-row,.review-slip,.team-layout,.editbar,.inspector,.team-log,.merge',
        ),
      ]
        .filter((e) => e.clientWidth && e.scrollWidth > e.clientWidth + 1)
        .map((e) => [e.className, e.clientWidth, e.scrollWidth]),
    );
    assert.deepEqual(overflow, [], stage + ' ' + w + JSON.stringify(overflow));
  }
  await size(p);
  await p.evaluate(() => scrollTo(0, 0));
  console.log('PASS responsive', stage, widths.length);
}
async function shot(p, name) {
  await p.locator('#toast').waitFor({ state: 'hidden' });
  assert(
    await p.evaluate(
      () =>
        ![...document.querySelectorAll('[type=password],#invite-code,[name=code]')].some((e) => e.value),
    ),
  );
  await p.mouse.move(1, 1);
  await p.screenshot({ path: path.join(out, name + '.png'), animations: 'disabled' });
}
(async () => {
  const browser = await chromium.launch({
    channel: 'chrome',
    headless: true,
    args: ['--disable-background-networking', '--no-first-run'],
  });
  const page = async () => {
    const p = await browser.newPage({
      viewport: { width: 1440, height: 900 },
      locale: 'zh-CN',
      timezoneId: 'Asia/Shanghai',
    });
    p.setDefaultTimeout(8000);
    p.on('pageerror', (error) => {
      errors.push(error.message);
      console.error(error.message);
    });
    await p.route('**/*', (r) => {
      if (new URL(r.request().url()).origin !== origin) {
        errors.push('unexpected network');
        return r.abort();
      }
      return r.continue();
    });
    return p;
  };
  const fill = async (p, values) => {
    for (const [key, value] of Object.entries(values)) await p.fill(`[name=${key}]`, value);
    await p.click('#signin button[type=submit]');
    await wait(p, '.team-id');
  };
  const go = async (p, where) => {
    await p.goto(origin + '/' + where, { waitUntil: 'networkidle' });
  };
  const password = () => crypto.randomBytes(20).toString('hex');
  try {
    const a = await page(),
      b = await page(),
      c = await page(),
      d = await page();
    await go(a, '');
    await wait(a, '[name=space]');
    await check(a, 'bootstrap');
    await shot(a, '01-创建团队');
    await fill(a, {
      space: '运营管理部（模拟）',
      name: '陈晓 · 报告作者',
      login: 'writer',
      password: password(),
    });
    await go(a, '#members');
    await wait(a, '.member-row');
    const reviewerPassword = password();
    for (const [p, login, name] of [
      [b, 'checker', '林清 · 业务审核'],
      [c, 'editor', '周宁 · 数据复核'],
      [d, 'peer', '许月 · 其他成员'],
    ]) {
      await act(a, 'invite');
      await wait(a, '#invite-code');
      const code = await a.inputValue('#invite-code');
      await a.click('#modal .modal-title button');
      await go(p, '');
      await wait(p, '#switch-mode');
      if (p === b) {
        await shot(b, '02-成员登录');
        await check(b, 'login');
      }
      await p.click('#switch-mode');
      await fill(p, { login, name, code, password: p === b ? reviewerPassword : password() });
    }
    await a.reload({ waitUntil: 'networkidle' });
    await wait(a, '.member-row:nth-of-type(4)');
    await check(a, 'members');
    await shot(a, '03-成员管理');
    const csrf = (await (await a.request.get(origin + '/api/session')).json()).csrf;
    const create = await a.request.post(origin + '/api/reports', {
      headers: { 'X-Office-Session': csrf },
      data: {
        title: '技术部第二季度交付复盘（模拟）',
        department: '技术部',
        period: '2026Q2',
        sources: ['sample-projects'],
        blocks: [
          { key: 'summary', heading: '本季回顾', text: '本季度重点跟踪阶段交付。' },
          { key: 'projects', heading: '项目交付进展', text: '未完成事项需继续核对验收记录。' },
          { key: 'next', heading: '下季跟进', text: '请各组跟进在办事项。' },
        ],
      },
    });
    assert.equal(create.status(), 200);
    const id = (await create.json()).id,
      route = '#edit/' + id,
      url = origin + '/api/reports/' + id;
    const denied = async (p) => {
      for (const endpoint of [url, url + '/export/md?version=1'])
        assert.equal((await p.request.get(endpoint)).status(), 404);
    };
    await denied(d);
    await denied(c);
    await a.reload({ waitUntil: 'networkidle' });
    await a
      .locator('.member-row')
      .filter({ hasText: '数据复核' })
      .locator('[data-action=chooseGrant]')
      .click();
    await a.selectOption('#grant-doc', id);
    await shot(a, '19-从成员授权');
    await act(a, 'grantDoc');
    await a.locator('#modal').waitFor({ state: 'hidden' });
    await go(a, route);
    await v(a, 1);
    await act(a, 'share');
    await act(a, 'revokeEditor');
    await a.locator('[data-action=revokeEditor]').waitFor({ state: 'detached' });
    await a.click('#modal .modal-title button');
    await denied(c);
    await act(a, 'share');
    await wait(a, '#team-person');
    await a.selectOption('#team-person', { label: '周宁 · 数据复核 · editor' });
    await shot(a, '04-协作授权');
    await act(a, 'grantEditor');
    await wait(a, '[data-action=revokeEditor]');
    await a.click('#modal .modal-title button');
    await go(c, route);
    await v(c, 1);
    assert.equal(await c.locator('[data-action=ai]:visible').count(), 0);
    const text = (p, key) => p.locator(`[data-key=${key}] .prose`);
    await text(a, 'summary').fill('本季度按项目台账核对交付进度，尚未完成的项目另列跟进安排。');
    await text(c, 'projects').fill('按台账登记状态统计。对尚未完成的项目，需核对剩余里程碑与验收材料。');
    await act(c, 'save');
    await v(c, 2);
    await act(a, 'save');
    await wait(a, '#merge');
    assert.equal(await a.locator('.merge').count(), 0);
    await a.click('#merge');
    await v(a, 2);
    await act(a, 'save');
    await v(a, 3);
    assert((await text(a, 'projects').innerText()).includes('里程碑'));
    assert((await text(a, 'summary').innerText()).includes('另列'));
    await c.reload({ waitUntil: 'networkidle' });
    await v(c, 3);
    await text(a, 'next').fill('下季度按周更新在办清单，在部门例会上同步项目进展。');
    await text(c, 'next').fill('建议在周例会上逐项复核在办项目，记录尚未解决的问题。');
    await act(c, 'save');
    await v(c, 4);
    await act(a, 'save');
    await wait(a, '.merge');
    await a.check('.merge [value=local]');
    await check(a, 'conflict');
    await shot(a, '05-同章冲突');
    await a.click('#merge');
    await act(a, 'save');
    await v(a, 5);
    await act(a, 'share');
    await act(a, 'revokeEditor');
    await a.locator('[data-action=revokeEditor]').waitFor({ state: 'detached' });
    await a.click('#modal .modal-title button');
    await denied(c);
    await act(a, 'sendReview');
    await wait(a, '#team-person');
    assert(!(await a.locator('#team-person').innerText()).includes('editor'));
    await a.selectOption('#team-person', { label: '林清 · 业务审核 · checker' });
    await a.fill('#review-note', '请核对交付状态的统计口径，以及下季度的跟进安排。');
    await check(a, 'assignment');
    await shot(a, '06-指定审核人');
    await act(a, 'confirmSubmit');
    await v(a, 6);
    await denied(d);
    await shot(a, '07-送审锁定');
    await go(b, '#review');
    await wait(b, '.tray-item');
    await check(b, 'inbox');
    await shot(b, '08-审核待办');
    await size(b, 390, 844);
    await shot(b, '09-手机待办');
    await size(b);
    await b.click('.tray-item .btn');
    await v(b, 6);
    await check(b, 'review');
    await shot(b, '10-审核正文');
    assert.equal(await b.locator('.prose').count(), 0);
    await b.click('[data-action=decide][data-id=return]');
    await b.fill('#review-note', '请在「下季跟进」说明谁负责收集验收材料，以及每周的复核时间。');
    await shot(b, '11-退回意见');
    await act(b, 'confirmDecision');
    await wait(b, '.tray-tabs');
    await denied(b);
    await go(a, '#review');
    await wait(a, '.tray-item');
    assert((await a.locator('.tray-item').innerText()).includes('验收材料'));
    await shot(a, '12-作者待修改');
    await a.click('.tray-item .btn');
    await v(a, 7);
    await text(a, 'next').fill(
      '项目负责人每周四收集验收材料，交付组每周五复核剩余里程碑。未解决事项列入下周例会议程。',
    );
    await shot(a, '13-按意见修订');
    await act(a, 'sendReview');
    await wait(a, '#team-person');
    await a.selectOption('#team-person', { label: '林清 · 业务审核 · checker' });
    await a.fill('#review-note', '已补充项目负责人、交付组及周四收集、周五复核的分工。');
    await act(a, 'confirmSubmit');
    await v(a, 9);
    await b.reload({ waitUntil: 'networkidle' });
    await wait(b, '.tray-item');
    await b.click('.tray-item .btn');
    await v(b, 9);
    assert((await b.locator('#paper').innerText()).includes('周四'));
    await wait(b, '.recheck');
    assert((await b.locator('.recheck').innerText()).includes('退回 v6'));
    assert.equal(await b.locator('.recheck button').count(), 1);
    assert.equal(await b.locator('.recheck button').getAttribute('data-id'), 'next');
    await check(b, 'recheck');
    await shot(b, '20-复审定位修改');
    await b.click('.recheck button');
    await wait(b, '#jump button.selected[data-id=next]');
    await b.click('[data-action=decide][data-id=approve]');
    await b.fill('#review-note', '已逐项核对台账口径和复核安排，同意定稿。');
    await shot(b, '14-通过确认');
    await act(b, 'confirmDecision');
    await v(b, 10);
    await a.reload({ waitUntil: 'networkidle' });
    await v(a, 10);
    await shot(a, '15-最终版本');
    await act(a, 'activity');
    await wait(a, '.team-log');
    await check(a, 'history');
    await shot(a, '16-操作记录');
    await a.emulateMedia({ colorScheme: 'dark' });
    await size(a, 390, 844);
    await shot(a, '17-手机深色记录');
    await size(a);
    await a.click('#modal .modal-title button');
    await a.emulateMedia({ colorScheme: 'light' });
    await act(a, 'export');
    for (const ext of ['md', 'docx', 'pdf']) {
      const [dl] = await Promise.all([
        a.waitForEvent('download'),
        a.click(`#modal a[href*="/export/${ext}"]`),
      ]);
      await dl.saveAs(path.join(out, '技术部交付复盘-模拟-v10.' + ext));
    }
    await denied(d);
    await go(d, '#reports');
    await wait(d, '#results');
    assert(!(await d.locator('#page').innerText()).includes('技术部第二季度交付复盘'));
    await shot(d, '18-未授权成员');
    await go(b, '#members');
    await b.click('#page [data-action=logout]');
    await wait(b, '#signin');
    assert.equal((await b.request.get(url)).status(), 401);
    await fill(b, { login: 'checker', password: reviewerPassword });
    await go(b, '#review/done');
    await wait(b, '.tray-item');
    assert.deepEqual(errors, []);
    console.log(
      'PASS four contexts, invites, private reports, editor revoke, both merge modes, return, re-review, v10 export, logout and login',
    );
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
