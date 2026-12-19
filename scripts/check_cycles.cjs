const { chromium } = require('../.runtime/browser/node_modules/playwright-core');
const assert = require('node:assert/strict'),
  path = require('node:path'),
  crypto = require('node:crypto');
const origin = 'http://127.0.0.1:' + process.argv[2],
  out = process.argv[3];
const sizes = [320, 360, 390, 540, 640, 680, 681, 760, 761, 768, 900, 960, 1024, 1160, 1161, 1366, 1600];
const errors = [];
const wait = (p, s) => p.locator(s).first().waitFor();
const act = (p, a) => p.locator(`[data-action="${a}"]:visible`).first().click();
const go = (p, hash) => p.goto(origin + '/#' + hash, { waitUntil: 'networkidle' });
async function size(p, w = 1440, height = 950) {
  await p.setViewportSize({ width: w, height });
  await p.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))));
}
async function check(p, stage) {
  for (const w of sizes) {
    await size(p, w, 844);
    const over = await p.evaluate(() =>
      [
        document.documentElement,
        ...document.querySelectorAll(
          '.cycles,.cycle-due,.cycle-register,dialog[open],.feed-row,.cycle-row,.cycle-layout .panel,.cycle-plot,.cycle-source,.run-line',
        ),
      ]
        .filter((el) => el.clientWidth && el.scrollWidth > el.clientWidth + 1)
        .map((el) => [el.className, el.clientWidth, el.scrollWidth]),
    );
    assert.deepEqual(over, [], stage + ' ' + w + ' ' + JSON.stringify(over));
  }
  await size(p);
  await p.evaluate(() => {
    scrollTo(0, 0);
    document.querySelector('#modal').scrollTop = 0;
  });
  console.log('PASS widths', stage, sizes.length);
}
async function shot(p, label, fullPage = false) {
  await p.mouse.move(1, 1);
  await p.evaluate(() => {
    scrollTo(0, 0);
  });
  assert.equal(await p.locator('input[type=password],#invite-code').count(), 0);
  await p.screenshot({
    path: path.join(out, label + '.png'),
    animations: 'disabled',
    fullPage,
    style: '#toast {visibility:hidden}',
  });
}
(async () => {
  const browser = await chromium.launch({
    channel: 'chrome',
    headless: true,
    args: ['--disable-background-networking', '--no-first-run'],
  });
  async function account(login, name, code) {
    const p = await browser.newPage({
      viewport: { width: 1440, height: 950 },
      locale: 'zh-CN',
      timezoneId: 'Asia/Shanghai',
    });
    p.setDefaultTimeout(7000);
    p.on('pageerror', (e) => {
      errors.push(e.message);
      console.error(e.message);
    });
    await p.route('**/*', (r) => {
      const url = new URL(r.request().url());
      // Chrome's built-in PDF viewer loads its own packaged resources for the print proof.
      if (
        url.protocol === 'chrome:' ||
        (url.protocol === 'chrome-extension:' && url.hostname === 'mhjfbmdgcfjbbpaeojofohoefgiehjai')
      )
        return r.continue();
      if (url.origin !== origin) {
        errors.push('unexpected network ' + url.protocol);
        return r.abort();
      }
      return r.continue();
    });
    const data = {
      login,
      name,
      password: crypto.randomBytes(20).toString('hex'),
      ...(code ? { code } : { space: '运营管理部（模拟）' }),
    };
    const res = await p.request.post(origin + '/api/' + (code ? 'join' : 'bootstrap'), {
      headers: { 'X-Office-Session': 'start' },
      data,
    });
    assert.equal(res.status(), 200);
    return p;
  }
  try {
    const a = await account('writer', '周清 · 运营组');
    const csrf = (await (await a.request.get(origin + '/api/session')).json()).csrf;
    const invite = await a.request.post(origin + '/api/invites', {
      headers: { 'X-Office-Session': csrf },
    });
    const b = await account('reviewer', '陈阳 · 复核组', (await invite.json()).code);
    await go(a, 'cycles');
    await wait(a, '.cycle-onboard');
    await check(a, 'start');
    await shot(a, '01-周期报表入口');
    await act(a, 'addFeed');
    await wait(a, '.drop-path');
    await check(a, 'connection');
    await shot(a, '02-连接方式');
    await a.setInputFiles('#ledger-file', path.join(out, '办理台账-三月-模拟.csv'));
    await wait(a, '#feed-name');
    await a.fill('#feed-name', '窗口办理台账');
    assert.equal(await a.inputValue('#feed-kind'), 'services');
    await check(a, 'mapping');
    await shot(a, '03-保存列名');
    await act(a, 'saveFeed');
    await wait(a, '[data-action=addPlan]');
    await act(a, 'addPlan');
    await wait(a, '#cycle-form');
    await a.fill('#plan-name', '窗口运营月报（模拟）');
    await a.fill('#first-period', '2026-03');
    await a.fill('[data-goal=services]', '350');
    await a.fill('#cycle-focus', '对照高峰时段排班和延时服务记录，核实办理量变化。');
    await a.selectOption('#routine-template', 'operations');
    await a.selectOption('#routine-reviewer', { label: '陈阳 · 复核组 · reviewer' });
    const reviewer = await a.inputValue('#routine-reviewer');
    const note = '请核对办理量、目标缺口和延时服务排班。';
    await a.fill('#routine-note', note);
    await check(a, 'plan');
    await shot(a, '04-月报规则');
    await a.click('#cycle-form [type=submit]');
    await wait(a, '.cycle-due');
    const planHash = new URL(a.url()).hash,
      planId = planHash.split('/')[1];
    const url = origin + '/api/schedules/' + planId;
    assert.equal((await b.request.get(url)).status(), 404);
    for (const task of ['请前台组周三核查转办记录。', '请值班组每周五核对延时服务排班。']) {
      await act(a, 'newFollow');
      await a.fill('#follow-text', task);
      await act(a, 'saveFollow');
      await wait(a, `.tracking-row:has-text("${task}")`);
    }
    await check(a, 'march');
    await shot(a, '05-三月预览与跟进');
    await act(a, 'makeDraft');
    await act(a, 'confirmDraft');
    await wait(a, '.cycle-due:has-text("2026年4月")');
    await wait(a, '.run-line');
    const march = (await (await a.request.get(url)).json()).history[0].doc;
    await a.locator('.run-line a').first().click();
    await wait(a, '.editbar');
    await act(a, 'design');
    await wait(a, '#proof-state:has-text("共")');
    await a.click('[data-proof=services]');
    await a.selectOption('#proof-placement', 'after');
    await a.fill('#proof-summary', '三月独有摘要，不得带到四月。');
    await a.click('#proof-apply');
    await act(a, 'save');
    await wait(a, '.editbar:has-text("v2")');
    await go(a, planHash.slice(1));
    await act(a, 'editPlan');
    await a.selectOption('#routine-template', march + ':2');
    assert.equal(await a.inputValue('#routine-reviewer'), reviewer);
    assert.equal(await a.inputValue('#routine-note'), note);
    await a.selectOption('#routine-reviewer', '');
    assert.equal(await a.inputValue('#routine-note'), '');
    await a.selectOption('#routine-reviewer', reviewer);
    assert.equal(await a.inputValue('#routine-note'), note);
    await check(a, 'pin');
    await shot(a, '21-固定三月排版');
    await a.click('#cycle-form [type=submit]');
    await wait(a, '.routine-strip:has-text("固定 2026年3月 v2")');
    await act(a, 'toggleFollow');
    await wait(a, '.cycle-layout summary:has-text("已完成 1 项")');
    await act(a, 'makeDraft');
    await act(a, 'confirmDraft');
    await wait(a, '.cycle-due:has-text("上次未生成")');
    await check(a, 'blocked');
    await shot(a, '06-四月缺数暂停', true);
    await act(a, 'renewFeed');
    await a.setInputFiles('#ledger-file', path.join(out, '办理台账-四月-模拟.csv'));
    await shot(a, '07-上传新版');
    await act(a, 'saveNext');
    await wait(a, '#trend-host[data-period="2026-04"]');
    await wait(a, '.cycle-ready:has-text("v2 已就绪")');
    await wait(a, '.cycle-run:has-text("用台账 v2 生成草稿")');
    await wait(a, '.run-line:has-text("上次尝试未生成")');
    await wait(a, '.routine-strip:has-text("280次 · 目标 350次")');
    assert.equal(await a.locator('.cycle-due .cycle-warning').count(), 0);
    await check(a, 'trend');
    await shot(a, '08-四月补数与预警', true);
    await act(a, 'showRoutine');
    await wait(a, '.routine-sheet:has-text("正文后")');
    await wait(a, '.routine-value:has-text("280次")');
    assert.deepEqual(await a.locator('.routine-order li').allTextContents(), ['服务办理量', '跟进事项']);
    const source = a.locator('.routine-sheet details summary');
    await source.click();
    await wait(a, '.routine-sheet details small:has-text("办理台账-四月-模拟.csv")');
    await source.click();
    await check(a, 'checklist');
    await shot(a, '22-四月起草清单');
    await size(a, 390, 844);
    await shot(a, '23-手机起草清单');
    await size(a);
    await act(a, 'editRoutine');
    await wait(a, '#routine-template');
    assert.equal(await a.inputValue('#routine-template'), march + ':2');
    await act(a, 'close');
    const actual = await a.locator('.metric-reading').innerText();
    for (const text of ['280', '-30%', '-6.67%', '80%']) assert(actual.includes(text), actual);
    await a.locator('.period-mark').nth(3).hover();
    await wait(a, '.period-mark:nth-child(4) [role=tooltip]');
    await a.mouse.move(1, 1);
    await a.locator('.period-mark').nth(4).focus();
    await wait(a, '.period-mark:nth-child(5) [role=tooltip]');
    await a.locator('.analysis-ledger summary').click();
    await shot(a, '09-核对每期数据', true);
    await a.locator('.analysis-ledger summary').click();
    await act(a, 'cycleRows');
    await wait(a, '#modal-title:has-text("快照 v2")');
    assert.equal(await a.locator('#modal tbody tr').count(), 3);
    await shot(a, '10-四月原始记录');
    await act(a, 'close');
    await act(a, 'feedHistory');
    await wait(a, '#modal-title:has-text("快照记录")');
    await check(a, 'versions');
    await shot(a, '11-版本与来源');
    await act(a, 'close');
    await act(a, 'makeDraft');
    const [runRequest] = await Promise.all([
      a.waitForRequest((r) => r.url() === url + '/run' && r.method() === 'POST'),
      act(a, 'confirmDraft'),
    ]);
    assert.deepEqual(Object.values(runRequest.postDataJSON().snapshots), [2]);
    await wait(a, '.cycle-due:has-text("2026年5月")');
    const result = await (await a.request.get(url)).json();
    assert.equal(result.history[0].tries, 2);
    const did = result.history[0].doc;
    assert.equal((await b.request.get(origin + '/api/reports/' + did)).status(), 404);
    const drafted = await (await a.request.get(origin + '/api/reports/' + did)).json();
    assert.equal(drafted.layout.views.services.placement, 'after');
    assert.equal(drafted.layout.edition, 'operations');
    assert(!JSON.stringify(drafted).includes('三月独有摘要'));
    assert.match(drafted.layout.summary, /280/);
    assert.deepEqual(
      drafted.exhibits.services.series.history.points.map((p) => p[1]),
      [295, 358, 342, 320, 400, 280],
    );
    await a.click('[data-action=showRoutine][data-id="2026-04"]');
    await wait(a, '#modal-title:has-text("生成时的安排")');
    await shot(a, '24-历史起草规则');
    await act(a, 'close');
    await a.click('[data-action=showTrend][data-id="2026-03"]');
    await act(a, 'cycleRows');
    await wait(a, '#modal-title:has-text("快照 v1")');
    assert.equal(await a.locator('#modal tbody tr').count(), 1);
    await act(a, 'close');
    await a.click('[data-action=showTrend][data-id="2026-04"]');
    await size(a, 390, 844);
    await shot(a, '12-手机周期报表', true);
    await size(a);
    await a.emulateMedia({ colorScheme: 'dark' });
    await shot(a, '13-深色历史趋势', true);
    await a.emulateMedia({ colorScheme: 'light' });
    await a.locator('.cycle-legend a').click();
    await wait(a, '.editbar');
    await shot(a, '14-四月报告草稿');
    await act(a, 'sendReview');
    await wait(a, '#team-person');
    assert.equal(await a.inputValue('#team-person'), reviewer);
    assert.equal(await a.inputValue('#review-note'), note);
    await wait(a, '.cycle-review-hint:has-text("草稿 v1 → 送审锁定 v2")');
    await shot(a, '25-送审前确认');
    await a.selectOption('#team-person', '');
    assert.equal(await a.inputValue('#review-note'), '');
    await a.selectOption('#team-person', { label: '陈阳 · 复核组 · reviewer' });
    await a.fill('#review-note', '内部意见 · 请核对目标完成度。');
    await act(a, 'confirmSubmit');
    await wait(a, '.editbar:has-text("v2")');
    await go(b, 'review');
    await b.click('.tray-item .btn');
    await wait(b, '[data-action=decide][data-id=approve]');
    await shot(b, '15-独立审核');
    await b.click('[data-action=decide][data-id=approve]');
    await act(b, 'confirmDecision');
    await wait(b, '.editbar:has-text("v3")');
    await act(b, 'export');
    for (const ext of ['md', 'pdf', 'docx']) {
      const [dl] = await Promise.all([
        b.waitForEvent('download'),
        b.click(`#modal a[href*="/export/${ext}"]`),
      ]);
      await dl.saveAs(path.join(out, '四月窗口运营月报-模拟-v3.' + ext));
    }
    await go(a, planHash.slice(1));
    await wait(a, '.run-line:has-text("已定稿")');
    await act(a, 'editPlan');
    await a.check('#cycle-active');
    await a.click('#cycle-form [type=submit]');
    await wait(a, '.cycle-status:has-text("自动生成")');
    await check(a, 'history');
    await shot(a, '16-定稿与下期排程', true);
    await go(a, 'cycles');
    await wait(a, '.cycle-row');
    await check(a, 'register');
    await shot(a, '17-计划列表');
    await a.click('.cycle-tabs a[href="#cycles/feeds"]');
    await wait(a, '.feed-row');
    await check(a, 'feeds');
    await shot(a, '18-连接列表');

    // A second plan combines counts and rates. One valid low score is an explicit zero, not a gap.
    await act(a, 'addFeed');
    await a.setInputFiles('#ledger-file', path.join(out, '回访问卷-逐日-模拟.csv'));
    await wait(a, '#feed-name');
    assert.equal(await a.inputValue('#feed-kind'), 'surveys');
    await act(a, 'saveFeed');
    await a.locator('.feed-row').nth(1).waitFor();
    await a.click('.cycle-tabs a[href="#cycles"]');
    await act(a, 'addPlan');
    await a.fill('#plan-name', '窗口服务周报（模拟）');
    for (const el of await a.locator('[name=ledgers]').all()) await el.check();
    assert.equal(await a.locator('#cycle-goals label').count(), 2);
    assert(!(await a.locator('#cycle-goals').innerText()).includes(','));
    await a.selectOption('#cadence', 'week');
    await a.fill('#first-period', '2026-W15');
    await a.fill('[data-goal=surveys]', '90');
    await a.click('#cycle-form [type=submit]');
    await wait(a, '.cycle-due:has-text("第15周")');
    await a.click('[data-action=metricView][data-id=services]');
    assert.match(await a.locator('.metric-reading:visible').innerText(), /104/);
    await a.click('[data-action=metricView][data-id=surveys]');
    assert.match(await a.locator('.metric-reading:visible').innerText(), /-100个百分点/);
    assert.equal(await a.locator('.period-mark.latest:visible .plot-column span').innerText(), '0');
    assert.equal(await a.locator('.plot-column em:visible').count(), 4);
    await check(a, 'weekly');
    await shot(a, '19-周报双台账', true);
    await act(a, 'makeDraft');
    await act(a, 'confirmDraft');
    await wait(a, '.cycle-due:has-text("第16周")');
    await a.locator('.cycle-legend a').click();
    await a.locator('[data-action=monthRows][data-period="2026-04-09"]').first().click();
    await wait(a, '#row-period');
    assert.equal(await a.locator('#row-period option:checked').innerText(), '2026年4月9日');
    assert.equal(await a.locator('#modal tbody tr').count(), 1);
    await shot(a, '20-周报单日明细');
    console.log('PASS combined weekly plan, switching metrics, explicit zero, missing values and daily rows');
    assert.deepEqual(errors, []);
    console.log(
      'PASS two periods, changed columns, missing data pause and retry, goals, follow-up, frozen records, reviewer and downloads',
    );
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
