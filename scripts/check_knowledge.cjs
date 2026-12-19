// Run with check_knowledge.py. Only the ephemeral loopback origin is allowed.
const { chromium } = require('../.runtime/browser/node_modules/playwright-core');
const fs = require('node:fs'),
  path = require('node:path'),
  assert = require('node:assert/strict');
const base = 'http://127.0.0.1:' + process.argv[2],
  out = process.argv[3];
const widths = [
  320, 360, 390, 540, 640, 760, 761, 768, 900, 960, 961, 1024, 1160, 1161, 1280, 1366, 1600,
];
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
  page.setDefaultTimeout(8500);
  page.on('pageerror', (err) => {
    console.error(err);
    errors.push(err.message);
  });
  await page.route('**/*', (r) => {
    const u = new URL(r.request().url());
    if (u.origin !== base) {
      errors.push(u.origin);
      return r.abort();
    }
    if (r.request().method() === 'POST' && /\/(start|approve|retry)$/.test(u.pathname))
      posts.push(u.pathname.split('/').at(-1));
    return r.continue();
  });
  const L = (s) => page.locator(s),
    wait = (s) => L(s).first().waitFor(),
    act = (name) => L(`[data-action=${name}]:visible`).first().click();
  const size = async (width = 1440, height = 900) => {
    await page.setViewportSize({ width, height });
    await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))));
  };
  const top = () => page.evaluate(() => window.scrollTo(0, 0));
  const shot = async (n) => {
    await L('#toast').waitFor({ state: 'hidden' });
    await page.mouse.move(1, 1);
    await page.screenshot({ path: path.join(out, n + '.png'), animations: 'disabled' });
  };
  const check = async (name) => {
    for (const w of widths) {
      await size(w, 844);
      const bad = await page.evaluate(() =>
        [
          document.documentElement,
          ...document.querySelectorAll(
            'dialog[open],.kb-layout,.kb-reader,.kb-notes,.kb-select,.kb-plan-ref,.kb-citation,.doc-block,.kb-picked,.plan-line,.kb-hit,.kb-context',
          ),
        ]
          .filter((e) => e.clientWidth && e.scrollWidth > e.clientWidth + 1)
          .map((e) => [e.className, e.clientWidth, e.scrollWidth]),
      );
      assert.deepEqual(bad, [], name + ' ' + w + ' ' + JSON.stringify(bad));
    }
    await size();
    await top();
    console.log('PASS widths', name, widths.length);
  };
  const files = fs
    .readdirSync(out)
    .filter((s) => /\.(md|txt|docx|pdf)$/.test(s))
    .map((s) => path.join(out, s));
  const pick = (word) => L('.kb-hit').filter({ hasText: word }).first();
  const search = async (query, n) => {
    await L('.kb-search input').fill(query);
    await L('.kb-search button').click();
    await page.waitForFunction((n) => document.querySelectorAll('.kb-hit').length === n, n);
  };
  try {
    const filename = '窗口办理量-模拟.csv';
    const stored = await page.request.post(base + '/api/sources/import', {
      params: {
        kind: 'services',
        filename,
        mapping: JSON.stringify({ department: '部门', date: '月份', count: '服务量' }),
      },
      headers: { 'Content-Type': 'application/octet-stream' },
      data: fs.readFileSync(path.join(out, filename)),
    });
    assert(stored.ok(), await stored.text());
    await page.goto(base + '/#knowledge', { waitUntil: 'networkidle' });
    await wait('.kb-empty');
    await check('empty');
    await L('.kb-input').setInputFiles(files);
    await wait('.kb-count:has-text("4 份")');
    await wait('.kb-hit');
    await L('[data-kb=dismiss]').click();
    await L('.kb-filter').fill('纪要');
    await L('.kb-catalog button:has-text("周会")').click();
    await wait('.kb-hit:has-text("工单提醒试运行")');
    assert.match(await pick('工单提醒试运行').innerText(), /表格 1 第 2 行/);
    await L('.kb-filter').fill('');
    await L('.kb-catalog button').first().click();
    await search('回访 时限', 1);
    const meeting = pick('合规组审议');
    await meeting.locator('[data-kb=context]').click();
    await wait('.kb-context');
    await check('context');
    await shot('01-原文检索');
    await meeting.locator('.kb-original').evaluate((el) => {
      const range = document.createRange();
      range.selectNodeContents(el);
      const last = el.lastChild;
      range.setEnd(last, last.textContent.indexOf('内部联络'));
      window.getSelection().removeAllRanges();
      window.getSelection().addRange(range);
    });
    await meeting.locator('[data-kb=add]').click();
    assert.doesNotMatch(await L('.kb-picks').textContent(), /LOCAL_ONLY/);
    await meeting.locator('[data-kb=context]').click();
    await search('回访', 6);
    for (const word of ['低分回访须', '联调']) await pick(word).locator('[data-kb=add]').click();
    await wait('.kb-notes:has-text("3 / 8")');
    await check('library');
    await shot('02-跨文档摘录');
    await page.emulateMedia({ colorScheme: 'dark' });
    await shot('03-深色检索');
    await page.emulateMedia({ colorScheme: 'light' });
    await size(390, 844);
    await top();
    await shot('04-手机知识库');
    assert.equal(await L('.kb-picks').isVisible(), false);
    await L('.kb-toggle').click();
    await wait('.kb-picks');
    await L('.kb-toggle').click();
    await L('[data-kb=done]').click();
    await wait('#brief');
    await size();
    await L('#brief').fill('对照周会建议、现行制度和提醒项目周报，核对低分回访时限。');
    await act('textOnly');
    await L('#write-dept').fill('运营中心');
    await L('#write-period').fill('2026Q1');
    await L('#write-title').fill('回访时限核查（模拟）');
    await wait('.scope-check');
    await check('documents');
    await shot('05-纯文档范围');
    await L('input[name=engine][value=ai]').check();
    await act('planBrief');
    await wait('#write-consent');
    assert.match(await L('#modal').innerText(), /仅用文档/);
    assert.match(await L('#modal').innerText(), /3 个摘录编号/);
    assert.doesNotMatch(await L('#modal').innerText(), /0 类|工作日|LOCAL_|联调/);
    await act('close');
    await L('input[name=engine][value=local]').check();
    await act('planBrief');
    await wait('.plan-line');
    await act('writeReport');
    await wait('.finished');
    await wait('.step-entry:has-text("数值不同")');
    await shot('06-本地核对');
    await L('.finished a').click();
    await wait('#paper .kb-citation');
    assert.equal(await L('#paper .kb-citation').count(), 3);
    await act('chooseCitations');
    await L('#modal input[value=q3]').uncheck();
    await act('applyCitations');
    assert.equal(await L('#paper .kb-citation').count(), 2);
    await act('save');
    await wait('.editbar:has-text("v2")');
    await page.reload({ waitUntil: 'networkidle' });
    await wait('#paper');
    assert.equal(await L('#paper .kb-citation').count(), 2);
    await act('review');
    await wait('#modal .warning:has-text("引3未在本节引用")');
    await act('close');
    await page.goto(base + '/#knowledge');
    await wait('.kb-hit');
    await L('[data-kb=done]').click();
    await wait('#brief');
    await L('#brief').fill(
      '运营中心2026年第一季度工作报告，核对服务办理量、回访时限和提醒功能的验收情况。',
    );
    await act('pickQuotes');
    await wait('#kb-picker .kb-hit');
    await wait('.kb-meta:has-text("按建报需求推荐")');
    assert.equal(await L('.kb-picked').count(), 3);
    await shot('15-按需求推荐');
    await search('旧版回访', 1);
    await pick('旧版回访').locator('[data-kb=add]').click();
    await check('picker');
    await shot('07-建报内选取');
    await L('[data-kb=done]').click();
    await act('matchBrief');
    await wait('#write-title');
    // The brief mentions acceptance. We have a weekly note, but no structured project register.
    await wait('#match-area .warning:has-text("项目进度")');
    await L('#write-sources input[value=projects]').uncheck();
    await L('#write-title').fill('回访与项目复盘（模拟）');
    await L('#write-title').blur();
    await wait('.scope-check');
    await L('input[name=engine][value=ai]').check();
    await top();
    await shot('08-表格与文档');
    await act('planBrief');
    await wait('#write-consent');
    assert.doesNotMatch(await L('#modal').innerText(), /工作日|LOCAL_|联调/);
    await L('#write-consent').check();
    await act('submitRun');
    await wait('.plan-line');
    assert.equal(await L('.plan-line').count(), 3);
    await L('.plan-line').last().locator('[value=q4]').uncheck();
    await act('saveOutline');
    await wait('#outline-state:has-text("已保存")');
    await page.reload({ waitUntil: 'networkidle' });
    await wait('.plan-line');
    assert.equal(await L('.kb-plan-ref input:checked').count(), 3);
    await check('outline');
    await shot('09-逐节确认引文');
    await size(390, 844);
    await act('planEvidence');
    await wait('#modal .kb-citation');
    await shot('10-手机核对');
    await act('close');
    await size();
    await act('writeReport');
    await wait('#quote-consent');
    await L('#write-consent').check();
    assert(await L('[data-action=submitRun]').isDisabled());
    assert.equal(await L('#modal .kb-citation').count(), 3);
    assert.doesNotMatch(await L('#modal').innerText(), /旧版回访|LOCAL_|\.pdf|\.docx|\.md/);
    await check('consent');
    await shot('11-确认发送摘录');
    await L('#quote-consent').check();
    await act('submitRun');
    await wait('.finished');
    await shot('12-协作成果');
    await L('.finished a').click();
    await wait('.fixed-facts');
    assert.equal(await L('#paper .kb-citation').count(), 3);
    await check('editor');
    await shot('13-带引文编辑');
    await L('#paper [data-action=openQuote]').first().click();
    await wait('.kb-context .is-hit');
    assert.doesNotMatch(await L('#modal mark').innerText(), /LOCAL_ONLY/);
    assert.match(await L('#modal .is-hit').innerText(), /LOCAL_ONLY/);
    await shot('14-查回原段');
    await act('close');
    await L('.prose')
      .last()
      .fill('联调已完成，导出功能仍待验收。建议测试组每周五核对工单导出结果，记录差异并跟进。');
    await act('save');
    await wait('.editbar:has-text("v2")');
    await act('export');
    for (const ext of ['md', 'docx', 'pdf']) {
      const [download] = await Promise.all([
        page.waitForEvent('download'),
        L(`#modal a[href*="/export/${ext}?"]`).click(),
      ]);
      await download.saveAs(path.join(out, `回访与项目复盘-模拟-v2.${ext}`));
    }
    await act('close');
    assert.deepEqual(posts, ['start', 'approve', 'start', 'approve']);
    assert.deepEqual(errors, []);
    console.log('PASS import, search, selection, local and mixed reports, privacy and downloads');
  } catch (err) {
    console.error(page.url(), (await L('body').innerText()).slice(-1750));
    await shot('failure');
    throw err;
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
