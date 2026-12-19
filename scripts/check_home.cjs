// Run only via check_home.py with a disposable store and the course runner stubbed out.
const { chromium } = require('../.runtime/browser/node_modules/playwright-core');
const { randomBytes } = require('node:crypto');
const path = require('node:path');
const assert = require('node:assert/strict');
const origin = 'http://127.0.0.1:' + process.argv[2];
const out = process.argv[3];
const prompts = {
  tech: '生成2026年第二季度技术部工作汇报，包含项目进度、人员考勤、成果统计，格式为Markdown，导出为PDF',
  admin: '生成2026年第一季度行政部工作汇报，重点突出行政服务满意度，格式为Markdown',
};

(async () => {
  const browser = await chromium.launch({
    channel: 'chrome',
    args: ['--disable-background-networking', '--no-first-run'],
  });
  const page = await browser.newPage({ locale: 'zh-CN', timezoneId: 'Asia/Shanghai' });
  const errors = [], posts = [];
  let inference = null;
  page.setDefaultTimeout(8500);
  page.on('pageerror', (e) => errors.push(e.message));
  await page.route('**/*', (route) => {
    const request = route.request(), url = new URL(request.url());
    if (url.origin !== origin) {
      errors.push('External request');
      return route.abort();
    }
    if (url.pathname === '/api/inference' && inference) return route.fulfill({ json: inference });
    if (url.pathname === '/api/tasks' && request.method() === 'POST') posts.push(request.postDataJSON());
    return route.continue();
  });
  const go = (url) => page.goto(origin + url);
  const wait = (sel) => page.locator(sel).first().waitFor();
  const shot = (name) => page.screenshot({ path: path.join(out, name + '.png'), animations: 'disabled' });
  const widths = async (label) => {
    for (const width of [320, 390, 701, 768, 841, 961, 1161, 1366]) {
      await page.setViewportSize({ width, height: width === 1366 ? 768 : 844 });
      await page.evaluate(() => window.scrollTo(0, 0));
      const overflow = await page.evaluate(() => [document.documentElement, ...document.querySelectorAll(
        '.course-link,.brief-box,.home-environment,.writing-choices a,#compose,#quick-confirm[open]',
      )].filter((el) => el.scrollWidth > el.clientWidth + 1).map((el) => el.className || el.id || el.tagName));
      assert.deepEqual(overflow, [], `${label} @ ${width} ${overflow}`);
      if ([390, 768, 1366].includes(width)) {
        if (label === 'home') assert(await page.locator('.course-link').last().evaluate((e) => e.getBoundingClientRect().bottom < innerHeight));
        await shot(`${label}-${width}`);
      }
    }
  };
  const password = randomBytes(16).toString('hex');
  const login = async (create = false) => {
    if (create) {
      await page.fill('[name=space]', '测试空间');
      await page.fill('[name=name]', '测试作者');
    }
    await page.fill('[name=login]', 'home-test');
    await page.fill('[name=password]', password);
    await page.click('#signin [type=submit]');
  };
  const prefilled = async (scene) => {
    await wait('#advanced[open] #prompt');
    assert.equal(await page.inputValue('#prompt'), prompts[scene]);
    assert.equal(await page.inputValue('input[name=scene]:checked'), scene);
    assert.equal(await page.inputValue('#focus'), '');
    assert.equal(new URL(page.url()).searchParams.get('scene'), scene);
  };
  try {
    const { team } = await (await page.request.get(origin + '/api/session')).json();
    await go('/');
    if (team) await login(true);
    await wait('#home-inference:has-text("网关")');
    assert.doesNotMatch(await page.innerText('#home-inference'), /在线模型/);
    await widths('home');
    inference = { available: true, provider: 'unknown', label: '在线模型', model: '', tools: false };
    await page.click('[data-action=refreshInference]');
    await wait('#home-inference:has-text("请核对 OpenClaw")');
    assert.doesNotMatch(await page.innerText('#home-inference'), /在线模型/);
    inference = null;
    await page.click('#rail a[href="#cycles/feeds"]');
    await wait('.cycle-tabs a[aria-current=page][href="#cycles/feeds"]');
    assert.equal(await page.getAttribute('#rail [aria-current=page]', 'href'), '#cycles/feeds');
    await page.setViewportSize({ width: 390, height: 844 });
    await page.press('#menu', 'Enter');
    assert(await page.locator('#rail .create:focus').count());
    await page.keyboard.press('Escape');
    assert(await page.locator('#menu:focus').count());
    await page.press('#menu', 'Enter');
    await page.click('#rail [data-action=writingPrefs]');
    await wait('#writing-tone');
    await page.keyboard.press('Escape');
    await page.press('#menu', 'Enter');
    await page.keyboard.press('Enter');
    await wait('.writing-options #home-prompt');
    await widths('new');
    for (const [href, selector] of [
      ['#new/tech/sample', '#data-projects'], ['#new/admin/sample', '#data-surveys'],
      ['#new/manual', '#outline'], ['#data', '#sources'], ['#templates', '.covers.library'],
      ['#knowledge', '#page h1'], ['#cycles', '.cycle-tabs'], ['#write', '#brief'],
    ]) {
      await page.click(`.writing-options a[href="${href}"]`);
      await wait(selector);
      await go('/#new');
      await wait('.writing-options');
    }
    await page.click('.writing-options [href="#new/blank"]');
    await page.fill('#blank-report [name=department]', '测试部');
    await page.fill('#blank-report [name=title]', '测试稿');
    await page.fill('#blank-report [name=period]', '2026Q2');
    await page.click('#blank-report [type=submit]');
    await wait('.doc-block');
    assert.match(page.url(), /#edit\//);
    await go('/?quick=1&scene=admin');
    await prefilled('admin');
    await page.press('input[value=admin]', 'ArrowUp');
    assert.equal(new URL(page.url()).searchParams.get('scene'), 'tech');
    assert.equal(await page.inputValue('#prompt'), prompts.tech);
    if (!team) {
      await page.fill('#focus', '此前暂留的个人备注');
      await page.reload();
      await wait('#advanced[open] #prompt');
      assert.equal(await page.inputValue('#focus'), '此前暂留的个人备注');
    }
    let task;
    for (const [scene, source] of [['tech', 'ollama'], ['admin', 'online']]) {
      const before = posts.length;
      const name = source === 'ollama' ? '本机 Ollama' : '在线模型';
      inference = { available: true, provider: source, model: 'test-model', label: name, tools: false };
      await go('/#home');
      await wait(`#home-inference:has-text("${name}")`);
      await page.locator(`.course-link.${scene}`).press('Enter');
      await prefilled(scene);
      await wait('#quick-inference:has-text("test-model")');
      if (team) {
        await page.context().clearCookies();
        await go('/quick.html?scene=' + scene);
        await login();
        await prefilled(scene);
      } else if (scene === 'tech') {
        await page.click('#restore-draft');
        assert.equal(await page.inputValue('#focus'), '此前暂留的个人备注');
        await go('/#home');
        await page.click('.course-link.tech');
        await prefilled(scene);
      }
      await wait('#quick-inference:has-text("test-model")');
      await widths(scene);
      const configured = inference;
      inference = null;
      await page.click('#check-inference');
      await wait('#quick-inference:has-text("未检测到")');
      assert.doesNotMatch(await page.innerText('#quick-inference'), /在线模型/);
      inference = configured;
      await page.press('#submit', 'Enter');
      await wait('#confirm-submit:enabled');
      assert.equal(await page.innerText('#confirm-prompt'), prompts[scene]);
      assert((await page.innerText('#confirm-inference')).includes(name));
      await page.keyboard.press('Escape');
      assert.equal(posts.length, before);
      await page.click('#submit');
      await wait('#confirm-submit:enabled');
      if (scene === 'admin') await widths('confirm');
      assert.equal(posts.length, before);
      await page.press('#confirm-submit', 'Enter');
      await wait('#task.failed');
      task = new URL(page.url()).searchParams.get('task');
      assert(task && !new URL(page.url()).searchParams.has('scene'));
      assert.equal(posts.length, before + 1);
      assert.deepEqual(posts.at(-1), { prompt: prompts[scene] });
      await page.click('#retry');
      await wait('#confirm-submit:enabled');
      await page.click('#cancel-submit');
      assert.equal(posts.length, before + 1);
    }
    if (team) await page.context().clearCookies();
    await go('/quick.html?task=' + task);
    if (team) await login();
    await wait('#task.failed');
    await go('/?task=' + task);
    await wait('#task.failed');
    assert.equal(await page.textContent('#request'), prompts.admin);
    await page.click('#open-menu');
    assert.equal(await page.locator('#history button').count(), 2);
    assert.equal(posts.length, 2);
    assert.deepEqual(errors, []);
    console.log('PASS', team ? 'team' : 'personal', 'home, routes, keyboard, scene prompts, confirmation, history');
  } catch (error) {
    console.error(page.url(), errors);
    throw error;
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
