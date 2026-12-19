// Offline after setup. See README for the optional local Playwright installation.
const { chromium } = require('../.runtime/browser/node_modules/playwright-core');
const assert = require('node:assert/strict'),
  path = require('node:path');
const origin = 'http://127.0.0.1:' + process.argv[2],
  out = process.argv[3];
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
  page.setDefaultTimeout(5000);
  const errors = [],
    requests = [],
    external = [];
  page.on('pageerror', (e) => {
    errors.push(e.message);
    console.error(e);
  });
  await page.route('**/*', (r) => {
    const u = new URL(r.request().url());
    if (u.origin !== origin) {
      external.push(u.origin);
      return r.abort();
    }
    if (u.pathname.endsWith('/assist')) requests.push(r.request().postDataJSON());
    return r.continue();
  });
  const loc = (s) => page.locator(s),
    act = (name) => loc(`[data-action="${name}"]:visible`).first().click(),
    cmd = (name) => loc(`[data-command="${name}"]`).click();
  const tab = (name) => loc(`.tabs [data-id="${name}"]`).click(),
    wait = (s) => loc(s).first().waitFor(),
    version = (n) => wait(`.editbar:has-text("v${n}")`);
  const size = async (width, height) => {
    await page.setViewportSize({ width, height });
    await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))));
  };
  const shot = async (name) => {
    await loc('#toast').waitFor({ state: 'hidden' });
    await page.mouse.move(0, 0);
    await page.screenshot({ path: path.join(out, name + '.png'), animations: 'disabled' });
  };
  const select = async (el, word, last = false) => {
    await el.evaluate(
      (root, { word, last }) => {
        root.focus();
        const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT),
          matches = [];
        while (walker.nextNode())
          if (walker.currentNode.data.includes(word)) matches.push(walker.currentNode);
        const node = last ? matches.at(-1) : matches[0];
        if (!node) throw Error('Missing ' + word + ' in ' + root.innerHTML);
        const pos = last ? node.data.lastIndexOf(word) : node.data.indexOf(word);
        const range = new Range();
        range.setStart(node, pos);
        range.setEnd(node, pos + word.length);
        getSelection().removeAllRanges();
        getSelection().addRange(range);
      },
      { word, last },
    );
    await page.evaluate(() => new Promise((r) => requestAnimationFrame(r)));
  };
  const paste = async (el, text) =>
    el.evaluate((node, text) => {
      node.focus();
      const transfer = new DataTransfer();
      transfer.setData('text/plain', text);
      transfer.setData(
        'text/html',
        '<img src="https://invalid.invalid/" onerror="window.invalidPaste=1"><button data-action="review">test</button>',
      );
      node.dispatchEvent(
        new ClipboardEvent('paste', { clipboardData: transfer, bubbles: true, cancelable: true }),
      );
    }, text);
  try {
    const text = '现场反馈提出加强跟进。建议加强跟进，并在月末汇总处理结果。';
    const response = await page.request.post(origin + '/api/reports', {
      data: {
        department: '技术部',
        period: '2026Q2',
        sources: ['sample-attendance'],
        title: '技术部第二季度考勤复盘与行动计划',
        blocks: [
          { key: 'plan', heading: '复核与跟进', text: '本季度复核重点\n' + text + '\n月度核查安排' },
          { key: 'attendance', heading: '人员出勤情况', text: '建议优先核查五月的差异。' },
          { key: 'next', heading: '下季度安排', text: '保留旧稿\n* 复核记录\n* 整理月报' },
        ],
      },
    });
    assert.equal(response.status(), 200);
    const id = (await response.json()).id,
      base = origin + '/api/reports/' + id;
    const doc = async () => await (await page.request.get(base)).json();
    await page.goto(origin + '/#edit/' + id, { waitUntil: 'networkidle' });
    await version(1);
    const prose = loc('.prose').first(),
      last = loc('.prose').last();
    assert.equal(
      await loc('.fixed-facts td')
        .first()
        .evaluate((e) => e.isContentEditable),
      false,
    );
    assert.equal(await last.locator('li').count(), 2);
    await last.fill('临时文字');
    await paste(last, '<b>文本</b>');
    assert.equal(await last.locator('img,button,b').count(), 0);
    assert((await last.innerText()).includes('<b>文本</b>'));
    await last.fill('不应断开文字');
    await select(last, '断开');
    await cmd('bold');
    await act('preview');
    await wait('#rendered');
    assert((await loc('#rendered').innerText()).includes('不应断开文字'));
    await page.keyboard.press('Escape');
    await cmd('undo');
    await last.fill('请假登记截止后复核');
    await select(last, '请假登记截止后复核');
    await cmd('bullet');
    await wait('.prose ul li');
    await cmd('undo');
    assert.equal(await last.locator('li').count(), 0);
    await cmd('redo');
    await wait('.prose ul li');
    await select(last, '请假登记截止后复核');
    await cmd('number');
    await wait('.prose ol li');
    await select(prose, '本季度复核重点');
    await cmd('subtitle');
    await wait('.prose h3');
    await select(prose, '月末汇总');
    await page.keyboard.press('Control+b');
    await wait('.prose b,.prose strong');
    await select(prose, '月度核查安排');
    await cmd('insertTable');
    await wait('#table-rows');
    await page.fill('#table-rows', '2');
    await page.fill('#table-head', '事项，责任岗位，完成时间');
    await shot('01-插入表格');
    await loc('#insert-grid').click();
    const cells = loc('.manual td');
    await cells.first().click();
    await wait('#cell-actions');
    await cmd('cell-addRow');
    assert.equal(await cells.count(), 9);
    await cmd('cell-deleteRow');
    assert.equal(await cells.count(), 6);
    await cmd('cell-addCol');
    assert.equal(await cells.count(), 8);
    await cmd('cell-deleteCol');
    assert.equal(await cells.count(), 6);
    await cells.first().click();
    await page.keyboard.press('Tab');
    assert(await cells.nth(1).evaluate((e) => document.activeElement === e));
    await paste(cells.first(), '核验排班\t考勤专员\t每周五\n整理差异清单\t部门主管\t月末');
    assert.equal(await cells.last().innerText(), '月末');
    await cells.nth(1).click();
    await shot('02-编辑表格');
    await cells.last().click();
    await page.keyboard.press('Tab');
    await page.keyboard.insertText('计划执行后，将处理记录归入月报。');
    assert((await prose.innerText()).includes('计划执行后'));
    assert.equal(await cells.count(), 6);
    await select(prose, '月末汇总');
    await act('comment');
    await wait('#note-text');
    assert.equal(await loc('dialog blockquote').innerText(), '月末汇总');
    await page.fill('#note-text', '请确认负责人，并补充月末留档的位置。');
    await loc('#add-note').click();
    await wait('.review-note');
    await act('sectionNote');
    await page.fill('#note-text', '核对行动表中的时间与排班复核频次。');
    await loc('#add-note').click();
    await loc('[data-action=resolveNote]').last().click();
    await page.keyboard.press('Control+s');
    await version(2);
    await page.reload({ waitUntil: 'networkidle' });
    await tab('comments');
    let first = (await doc()).blocks[0];
    assert(first.text.startsWith('### 本季度复核重点'));
    assert(first.text.includes('**月末汇总**'));
    assert(first.text.includes('| 核验排班 | 考勤专员 | 每周五 |'));
    assert(first.text.includes('计划执行后'));
    assert((await doc()).blocks[2].text.startsWith('1. '));
    assert.equal(first.comments.length, 2);
    assert(first.comments[1].resolved);
    assert.equal(await loc('.manual td').count(), 6);
    await act('locateNote');
    assert.equal(await page.evaluate(() => getSelection().toString()), '月末汇总');
    await loc('[data-action=resolveNote]').last().click();
    assert.equal(await loc('.review-note.done').count(), 0);
    await loc('[data-action=resolveNote]').last().click();
    await page.evaluate(() => scrollTo(0, 0));
    await shot('03-正文批注');
    for (const w of [
      320, 360, 390, 540, 640, 760, 761, 768, 900, 960, 961, 1024, 1160, 1161, 1280, 1366, 1600,
    ]) {
      await size(w, w < 600 ? 844 : 900);
      const metrics = await page.evaluate(() => [
        innerWidth,
        document.documentElement.scrollWidth,
        ...[...document.querySelectorAll('.format-main,.tabs,.inspector')].map(
          (el) => el.scrollWidth - el.clientWidth,
        ),
      ]);
      assert.deepEqual(metrics, [w, w, 0, 0, 0], 'overflow ' + metrics);
      if (w === 390) {
        await page.evaluate(() => scrollTo(0, 0));
        await shot('04-手机正文');
        await tab('comments');
        await shot('05-手机批注');
      }
    }
    await size(1440, 900);
    await page.evaluate(() => scrollTo(0, 0));
    await page.emulateMedia({ colorScheme: 'dark' });
    await shot('06-深色批注');
    await page.emulateMedia({ colorScheme: 'light' });
    await select(prose, '现场反馈');
    await page.keyboard.press('ArrowLeft');
    await page.keyboard.insertText('📌');
    await select(prose, '加强跟进', true);
    await act('ai');
    await wait('#instruction');
    assert.equal(await loc('#details blockquote').innerText(), '加强跟进');
    await page.fill('#instruction', '说明由谁核对排班，给出每周可执行的动作。');
    await act('saveForAI');
    await wait('#consent');
    assert(!(await loc('dialog').innerText()).includes('现场反馈'));
    assert(!(await loc('dialog').innerText()).includes('请确认负责人'));
    await shot('07-发送范围');
    await act('sendAI');
    await wait('#dialog-error:visible');
    assert.equal(requests.length, 0);
    await loc('#consent').check();
    await act('sendAI');
    await wait('[data-action=adopt]');
    await page.reload({ waitUntil: 'networkidle' });
    await wait('[data-action=adopt]');
    assert.equal(requests.length, 1);
    const original = (await doc()).blocks[0];
    assert.deepEqual(requests[0].selection, {
      quote: '加强跟进',
      start: Array.from(original.text.slice(0, original.text.lastIndexOf('加强跟进'))).length,
    });
    assert.equal(original.comments[0].anchor.start, first.comments[0].anchor.start + 1);
    assert((await loc('.proposal').innerText()).includes('现场反馈提出加强跟进。建议由考勤专员'));
    assert.equal(await page.evaluate(() => CSS.highlights.get('rewrite-target').size), 1);
    await shot('08-选区改写');
    await act('locateTarget');
    assert.equal(await page.evaluate(() => getSelection().toString()), '加强跟进');
    await page.keyboard.insertText('另一处修改');
    assert.equal(await loc('[data-action=adopt]').count(), 0);
    await cmd('undo');
    await wait('[data-action=adopt]');
    await act('adopt');
    assert(
      (await prose.innerText()).includes(
        '现场反馈提出加强跟进。建议由考勤专员每周核对一次排班和请假记录，并在月末汇总',
      ),
    );
    assert.equal((await doc()).version, 3);
    await cmd('undo');
    assert((await prose.innerText()).includes('建议加强跟进'));
    await cmd('redo');
    await select(prose, '月末汇总');
    await page.keyboard.insertText('季末复核');
    await tab('comments');
    await wait('.review-note:has-text("原文已改")');
    await shot('09-保留原引文');
    await cmd('undo');
    assert(!(await loc('#details').innerText()).includes('原文已改'));
    await act('locateNote');
    assert.equal(await page.evaluate(() => getSelection().toString()), '月末汇总');
    await act('resolveNote');
    await select(prose, '📌');
    await page.keyboard.press('Backspace');
    await act('save');
    await version(4);
    const saved = await doc();
    assert.equal(
      saved.blocks[0].text,
      first.text.replace('建议加强跟进', '建议由考勤专员每周核对一次排班和请假记录'),
    );
    assert(saved.blocks[0].comments.every((n) => n.resolved));
    await act('preview');
    await wait('#rendered table');
    assert.equal(await loc('#rendered table').count(), 2);
    assert(!(await loc('#rendered').innerText()).includes('请确认负责人'));
    await shot('10-导出预览');
    await page.keyboard.press('Escape');
    await act('export');
    for (const ext of ['docx', 'pdf', 'md']) {
      const [d] = await Promise.all([
        page.waitForEvent('download'),
        loc(`#modal a[href*="/export/${ext}?"]`).click(),
      ]);
      assert.equal(await d.failure(), null);
      await d.saveAs(path.join(out, '考勤复盘-模拟数据-v4.' + ext));
    }
    await page.keyboard.press('Escape');
    await act('review');
    await act('approve');
    await version(5);
    await act('review');
    await act('approve');
    await version(6);
    assert.equal(await loc('#paper [contenteditable=true]').count(), 0);
    await tab('comments');
    assert.equal(await loc('[data-action=resolveNote]').count(), 0);
    await tab('history');
    await loc('[data-action=version][data-id="2"]').click();
    await wait('#rendered');
    await act('restore');
    await version(7);
    assert.deepEqual((await doc()).blocks[0], first);
    assert.equal(await loc('.manual td').count(), 6);
    // Deleting a quoted occurrence must not move its note to an identical surviving occurrence.
    await last.fill('复查复查');
    await select(last, '复查');
    await act('comment');
    await page.fill('#note-text', '仅第一处');
    await loc('#add-note').click();
    await select(last, '复查');
    await page.keyboard.press('Backspace');
    await act('save');
    await version(8);
    const repeated = (await doc()).blocks.at(-1);
    assert.equal(repeated.text, '1. 复查');
    assert.equal(repeated.comments[0].detached, '复查');
    assert.equal(repeated.comments[0].anchor, null);
    await prose.evaluate((root) => {
      root.focus();
      const r = new Range();
      r.selectNodeContents(root.querySelector('p'));
      getSelection().removeAllRanges();
      getSelection().addRange(r);
    });
    await act('ai');
    await wait('#toast:has-text("同一种文字格式")');
    assert.equal(requests.length, 1);
    assert.deepEqual(errors, []);
    assert.deepEqual(external, []);
    console.log(
      'PASS native formatting, table editing, 17 widths, notes, scope, Unicode, adoption, downloads, final lock, restore, repeated quotes and invalid ranges',
    );
  } catch (e) {
    console.error(e);
    console.error(
      await loc('.prose')
        .first()
        .innerHTML()
        .catch(() => ''),
    );
    console.error((await loc('body').innerText()).slice(-700));
    await page.screenshot({ path: path.join(out, 'failure.png') });
    process.exitCode = 1;
  } finally {
    await browser.close();
  }
})();
