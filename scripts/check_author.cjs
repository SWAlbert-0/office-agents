// Run via check_author.py. The CSVs below are synthetic and use an isolated SQLite store.
const { chromium } = require('../.runtime/browser/node_modules/playwright-core');
const path = require('node:path'),
  fs = require('node:fs'),
  assert = require('node:assert/strict');
const origin = 'http://127.0.0.1:' + process.argv[2],
  out = process.argv[3];
const widths = [320, 360, 390, 540, 640, 760, 761, 768, 900, 960, 961, 1024, 1160, 1161, 1280, 1366, 1600];
const prompt =
  '请写运营中心2026年第一季度工作报告，先分析服务办理量和满意度，再结合考勤和项目进度，提出高峰排班建议。';
const fixtures = {
  services: ['窗口办理量', ['count'], ['服务量'], ['01,318', '02,264', '03,438']],
  surveys: [
    '服务回访问卷',
    ['id', 'score'],
    ['编号', '评分'],
    ['01,A,5', '01,B,5', '02,C,4', '02,D,5', '03,E,5', '03,F,4', '03,G,4', '03,H,2', '03,I,'],
  ],
  attendance: [
    '月度考勤',
    ['expected', 'attended'],
    ['应到', '实到'],
    ['01,170,165', '02,146,137', '03,186,178'],
  ],
  projects: [
    '项目进度',
    ['id', 'name', 'status'],
    ['编号', '项目名', '状态'],
    ['01,PRIVATE_A,PRIVATE_甲,已完成', '02,PRIVATE_B,PRIVATE_乙,已完成', '03,PRIVATE_C,PRIVATE_丙,进行中'],
  ],
};
(async () => {
  const browser = await chromium.launch({
    channel: 'chrome',
    headless: true,
    args: ['--disable-background-networking', '--no-first-run'],
  });
  const page = await browser.newPage({
    viewport: { width: 1440, height: 900 },
    locale: 'zh-CN',
    timezoneId: 'Asia/Shanghai',
  });
  const errors = [],
    posts = [];
  page.setDefaultTimeout(7500);
  page.on('pageerror', (e) => {
    errors.push(e.message);
    console.error(e);
  });
  await page.route('**/*', (r) => {
    const req = r.request(),
      url = new URL(req.url());
    if (url.origin !== origin) {
      errors.push(url.origin);
      return r.abort();
    }
    if (req.method() === 'POST' && /\/(start|retry|approve)$/.test(url.pathname))
      posts.push(url.pathname.split('/').at(-1));
    return r.continue();
  });
  const loc = (s) => page.locator(s),
    wait = (s) => loc(s).first().waitFor(),
    act = (name) => loc(`[data-action=${name}]:visible`).first().click();
  const top = () => page.evaluate(() => window.scrollTo(0, 0));
  const size = async (width = 1440, height = 900) => {
    await page.setViewportSize({ width, height });
    await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))));
  };
  const shot = async (name) => {
    await loc('#toast').waitFor({ state: 'hidden' });
    await page.mouse.move(1, 1);
    await page.screenshot({ path: path.join(out, name + '.png'), animations: 'disabled' });
  };
  const checkWidths = async (name) => {
    for (const width of widths) {
      await size(width, 844);
      const bad = await page.evaluate(() =>
        [
          document.documentElement,
          ...document.querySelectorAll(
            'dialog[open],.plan-line,.pick-source,.engine,.run-stages,.author-grid,.plan-end,.run-head,.brief-box',
          ),
        ]
          .filter((el) => el.scrollWidth > el.clientWidth + 1)
          .map((el) => [el.className || el.tagName, el.clientWidth, el.scrollWidth]),
      );
      assert.deepEqual(bad, [], name + ' @ ' + width + ' ' + JSON.stringify(bad));
    }
    await size();
    await top();
    console.log('Widths OK', name, widths.length);
  };
  const upload = async (kind, copy = false) => {
    const [base, keys, cols, rows] = fixtures[kind],
      filename = base + (copy ? '副本' : '') + '-模拟.csv';
    const fields = ['部门', '月份', ...cols],
      mapping = Object.fromEntries(['department', 'date', ...keys].map((k, i) => [k, fields[i]]));
    const data = '\ufeff' + [fields.join(','), ...rows.map((s) => '运营中心,2026-' + s)].join('\n') + '\n';
    fs.writeFileSync(path.join(out, filename), data);
    const res = await page.request.post(origin + '/api/sources/import', {
      params: { kind, filename, mapping: JSON.stringify(mapping) },
      headers: { 'Content-Type': 'application/octet-stream' },
      data: Buffer.from(data),
    });
    assert(res.ok(), await res.text());
    return (await res.json()).id;
  };
  const confirm = async () => {
    await loc('#write-consent').check();
    await act('submitRun');
    await loc('#modal').waitFor({ state: 'hidden' });
  };
  const go = async (hash, sel) => {
    await page.goto(origin + '/#' + hash, { waitUntil: 'networkidle' });
    await wait(sel);
  };
  const get = async (url) => (await page.request.get(origin + '/api/' + url)).json();
  try {
    const ids = {};
    for (const kind of Object.keys(fixtures)) ids[kind] = await upload(kind);
    await go('home', '#home-prompt');
    await loc('#home-prompt').fill(prompt);
    await checkWidths('home');
    await shot('01-工作台');
    await act('beginWrite');
    await wait('.scope-check');
    assert.equal(await loc('#write-dept').inputValue(), '运营中心');
    assert.equal(await loc('#write-period').inputValue(), '2026Q1');
    assert.equal(await loc('#write-sources input:checked').count(), 4);
    assert.equal(await loc('.joint').count(), 6);
    assert.match(await loc('.joint').first().innerText(), /438 次/);
    assert.match(await loc('.fact-lines').innerText(), /满意 7 \/ 有效 8 份 · 剔除 1 份空白/);
    await checkWidths('scope');
    await shot('02-核算预览');
    await loc('.other-joints summary').click();
    await wait('.joint:has-text("2.13 次/人日")');
    assert.match(await loc('.joint').first().innerText(), /75%/);
    await loc('#scope-result .joint')
      .first()
      .evaluate((e) => (e.parentElement.parentElement.scrollTop = e.offsetTop - 10));
    await shot('03-联合分析');
    await loc('.other-joints summary').click();
    await loc('#write-period').selectOption('2026-03');
    await wait('.scope-check');
    assert.match(await loc('.joint').nth(1).textContent(), /178 人日/);
    await loc('#write-period').selectOption('2026Q1');
    await wait('.scope-check');
    await loc('#brief').fill('财务部2027年季度工作报告');
    await act('matchBrief');
    await wait('#match-area .warning');
    assert.equal(await loc('.scope-check').count(), 0);
    await loc('[data-action=writeExample][data-id="0"]').click();
    await wait('.joint:has-text("12 人日")');
    await loc('[data-action=writeExample][data-id="1"]').click();
    await wait('.joint:has-text("140 次")');
    await act('planBrief');
    await wait('.plan-line');
    assert.match(await loc('.run-head').innerText(), /本地规则/);
    await act('writeReport');
    await wait('.finished');
    assert.equal(await loc('.step-entry').count(), 5);
    assert.match(await loc('.results').innerText(), /未调用模型/);
    await shot('04-本地初稿');
    assert.equal(await loc('.review-matrix').count(), 2);
    await loc('.step-entry summary').last().click();
    const matrix = loc('.review-matrix').last();
    assert.equal(await matrix.getByText('未调用', { exact: true }).count(), 3);
    for (const label of ['统计口径', '原文与出处', '结论与依据']) {
      assert.equal(await matrix.getByText(label, { exact: true }).count(), 1);
    }
    await checkWidths('review');
    await matrix.scrollIntoViewIfNeeded();
    await shot('04b-审核分项');
    await upload('services', true);
    await go('home', '#home-prompt');
    await loc('#home-prompt').fill(prompt);
    await act('beginWrite');
    await wait('#match-area .warning');
    assert.match(await loc('#match-area .warning').innerText(), /多份/);
    assert.equal(await loc('[data-kind=services]').inputValue(), '');
    await loc('[data-kind=services]').selectOption(ids.services);
    await wait('.scope-check');
    await loc('[name=engine][value=ai]').check();
    await loc('#write-title').fill('运营中心一季度复盘（模拟数据）');
    await loc('#write-title').blur();
    await wait('.scope-check');
    assert(await loc('[name=engine][value=ai]').isChecked());
    await act('planBrief');
    await wait('#write-consent');
    assert(await loc('[data-action=submitRun]').isDisabled());
    assert.equal(posts.length, 2);
    await act('close');
    await act('planBrief');
    await shot('05-规划发送范围');
    await confirm();
    await wait('.plan-line');
    const tid = page.url().split('/').at(-1);
    assert.match(tid, /^[a-f0-9]{32}$/);
    await go('agents', '.job-with-log');
    await loc('#jobs-view').selectOption('awaiting');
    await loc('#jobs-page .job-row').nth(1).waitFor({ state: 'detached' });
    await wait('.job-row[href="#write/' + tid + '"]');
    await shot('16-待确认任务');
    await loc('.job-row[href="#write/' + tid + '"]').click();
    await wait('.plan-line');
    await act('addChapter');
    assert.equal(await loc('.plan-line').count(), 7);
    page.once('dialog', (dlg) => dlg.accept());
    await loc('.plan-line').last().locator('[data-action=dropChapter]').click();
    assert.equal(await loc('.plan-line').count(), 6);
    await act('lowerChapter');
    await loc('[data-prop=heading]').first().fill('服务量与高峰排班');
    await loc('[data-prop=goal]').first().fill('定位业务高峰，说明增加窗口前需要补充的排班依据');
    await loc('.plan-refs').first().locator('[value=attendance]').check();
    await loc('.plan-refs').nth(1).locator('[value=projects]').uncheck();
    assert.equal(await loc('#plan-joints .joint').count(), 3);
    await act('saveOutline');
    await wait('#outline-state:has-text("已保存调整")');
    await page.reload({ waitUntil: 'networkidle' });
    await wait('.planner-sheet');
    assert.equal(await loc('[data-prop=heading]').first().inputValue(), '服务量与高峰排班');
    assert.equal(await loc('.plan-refs').first().locator(':checked').count(), 2);
    assert.equal(posts.length, 3);
    await checkWidths('outline');
    await shot('06-可编辑大纲');
    await size(390, 844);
    await top();
    await shot('07-手机大纲');
    await act('stageDetails');
    await wait('.run-stages');
    await act('stageDetails');
    await act('planEvidence');
    await wait('#modal .fact-lines');
    assert.equal(await loc('#modal .joint').count(), 3);
    await shot('15-手机核对依据');
    await act('close');
    await size();
    await top();
    await page.emulateMedia({ colorScheme: 'dark' });
    await shot('08-深色大纲');
    await page.emulateMedia({ colorScheme: 'light' });
    await act('writeReport');
    await wait('#write-consent');
    await loc('#modal summary').last().click();
    await wait('#modal pre');
    assert.equal(JSON.parse(await loc('#modal pre').innerText()).joint.length, 3);
    assert.doesNotMatch(await loc('#modal pre').innerText(), /PRIVATE_|\.csv/);
    await checkWidths('consent');
    await loc('#modal summary').last().click();
    await shot('09-正文发送范围');
    await confirm();
    await wait('.failure');
    await page.reload({ waitUntil: 'networkidle' });
    await wait('.failure');
    assert.equal(posts.length, 4);
    assert.equal(await loc('.step-entry').count(), 3);
    assert.match(await loc('.failure').innerText(), /审核初稿/);
    await checkWidths('recovery');
    await shot('10-审核中断');
    await size(390, 844);
    await top();
    await shot('11-手机续跑');
    await act('retryRun');
    await confirm();
    await wait('.finished');
    await checkWidths('complete');
    assert.equal(await loc('.step-entry').count(), 5);
    await shot('12-协作成果');
    const task = await get('author/' + tid);
    assert.equal(task.stage, 'done');
    assert.equal(task.steps[0].content.sections[0].key, 'joint');
    assert.equal(task.outline.sections[0].key, 'services');
    assert.equal(task.snapshot.joint.length, 6);
    assert.doesNotMatch(task.steps[2].content.blocks[1].text, /项目完成比例|项目状态与问卷/);
    await loc('.step-entry summary').last().click();
    await loc('.step-entry')
      .last()
      .evaluate((e) => e.scrollIntoView({ block: 'start' }));
    await shot('13-大纲对照');
    await top();
    await loc('.finished a').click();
    await wait('#paper .fixed-facts');
    assert.equal(await loc('.fixed-facts table').count(), 4);
    assert.equal(await loc('#details a[href="#write/' + tid + '"]').count(), 1);
    await shot('14-报告编辑');
    await loc('.prose').last().fill('建议由窗口主管在每周例会上核对排班与低分回访记录，整理待办清单并跟进。');
    await act('save');
    await wait('.editbar:has-text("v2")');
    await act('export');
    for (const ext of ['md', 'docx', 'pdf']) {
      const [download] = await Promise.all([
        page.waitForEvent('download'),
        loc(`#modal a[href*="/export/${ext}?"]`).click(),
      ]);
      await download.saveAs(path.join(out, `运营中心一季度复盘-模拟数据-v2.${ext}`));
    }
    await act('close');
    await loc('#details a[href="#write/' + tid + '"]').click();
    await wait('.finished');
    await go('agents', '.job-with-log');
    await loc('.job-row[href="#write/' + tid + '"]').click();
    await wait('.finished');
    assert.deepEqual(posts, ['start', 'approve', 'start', 'approve', 'retry']);
    assert.equal((await get('workspace')).reports.length, 2);
    assert.deepEqual(errors, []);
    console.log(
      'PASS imported and sample scopes, preview, local draft, consent, outline edits, reload, recovery, stages, exports and history',
    );
  } catch (err) {
    console.error('URL', page.url(), (await loc('body').innerText()).slice(-1250));
    await page.screenshot({ path: path.join(out, 'failure.png') });
    throw err;
  } finally {
    await browser.close();
  }
})().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
