// Run via check_activity.py. All fixtures, including the 32-second wait, are local.
const { chromium } = require('../.runtime/browser/node_modules/playwright-core');
const assert = require('node:assert/strict');
const path = require('node:path');
const origin = 'http://127.0.0.1:' + process.argv[2];
const out = process.argv[3];

(async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true, args: ['--disable-background-networking'] });
  try {
    const page = await browser.newPage({ viewport: { width: 1366, height: 840 }, locale: 'zh-CN' });
    const errors = [], posts = [], reads = [];
    page.setDefaultTimeout(9500);
    page.on('pageerror', (e) => { errors.push(e.message); console.error(e); });
    await page.route('**/*', (route) => {
      const request = route.request();
      const url = new URL(request.url());
      if (url.origin !== origin) {
        errors.push(url.origin);
        return route.abort();
      }
      if (request.method() === 'POST') posts.push(url.pathname);
      if (/^\/api\/tasks\/[^/]+\/activity(?:\/stream)?$/.test(url.pathname)) {
        assert.equal(request.method(), 'GET');
        assert(request.headers()['x-office-session']);
        reads.push(url.pathname + url.search);
      }
      return route.continue();
    });
    const go = (url) => page.goto(origin + url, { waitUntil: 'networkidle' });
    const text = (selector) => page.locator(selector).textContent();
    const shot = (name) => page.screenshot({ path: path.join(out, name + '.png') });
    let csrf = 'start';
    const post = async (url, data, token = csrf) => {
      const response = await page.request.post(origin + '/api/' + url, { data, headers: { 'X-Office-Session': token } });
      assert(response.ok(), `${url} ${response.status()}`);
      return response.json();
    };
    const checkLog = async (selector) => {
      const list = page.locator(selector);
      const seq = await list.locator('li').evaluateAll((items) => items.map((li) => Number(li.dataset.seq)));
      assert(seq.length > 0);
      assert.deepEqual(seq, seq.map((_, i) => i + 1));
      assert.doesNotMatch(await list.textContent(), /PRIVATE|sessionKey|receipt|模型已执行|已读取收件/);
    };
    const widths = async () => {
      for (const width of [390, 768, 1366]) {
        await page.setViewportSize({ width, height: 844 });
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), `overflow ${width}`);
      }
    };
    // A fresh team and throwaway accounts exercise cookie/header binding without
    // using any local workspace, saved login or model credentials.
    const secret = () => require('node:crypto').randomBytes(16).toString('hex');
    await post('bootstrap', { name: '回放', login: 'replay', space: '受控测试', password: secret() });
    csrf = (await (await page.request.get(origin + '/api/session')).json()).csrf;
    const { code } = await post('invites', {});
    await go('/quick.html?scene=tech');
    // Duplicate a complete SSE frame, split UTF-8 arbitrarily, then interrupt the
    // next connection too. Subsequent GETs must continue from the same cursor.
    await page.evaluate(() => {
      const original = window.fetch;
      let count = 0;
      window.fetch = async (url, init) => {
        if (!String(url).includes('/activity/stream')) return original(url, init);
        if (++count > 1) throw Error('Controlled stream disconnect');
        const res = await original(url, init);
        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';
        while (!/id: [1-9]/.test(buffer) || !buffer.endsWith('\n\n')) {
          const { value, done } = await reader.read();
          if (done) throw Error('No live frame');
          buffer += decoder.decode(value, { stream: true });
        }
        await reader.cancel();
        const bytes = new TextEncoder().encode(buffer.repeat(2));
        const split = bytes.findIndex((n) => n > 127) + 1;
        return new Response(new ReadableStream({ start(c) {
          c.enqueue(bytes.slice(0, split)); c.enqueue(bytes.slice(split)); c.close();
        }}));
      };
    });
    await page.click('#submit');
    await page.click('#confirm-submit');
    await page.waitForSelector('#events li:has-text("第 2 次尝试")');
    await page.waitForSelector('.activity-connection:has-text("定时查询")');
    assert(reads.some((url) => /activity\?after=[1-9]/.test(url)));
    assert.match(await text('#events'), /回复格式未通过/);
    assert.doesNotMatch(await text('#events'), /第 2 稿修订/);
    assert.match(await text('#events'), /office_calculate/);
    await page.evaluate(() => {
      document.getElementById('request-details').open = true;
      const node = document.querySelector('#events li');
      window.firstActivityNode = node;
      getSelection().selectAllChildren(node);
      document.getElementById('events').scrollTop = 0;
    });
    await page.waitForFunction(() => /本阶段已过 (30|31|32) 秒/.test(document.getElementById('time-info').textContent), null, { timeout: 37000 });
    assert(await page.evaluate(() => firstActivityNode === document.querySelector('#events li') &&
      getSelection().toString() && document.getElementById('request-details').open && !document.getElementById('events').scrollTop));
    await shot('tech-wait');
    await page.waitForSelector('#markdown h1');
    await checkLog('#events');
    assert.equal((await text('#events')).match(/已收到有效回复/g).length, 5);
    assert.equal(await page.locator('#downloads a').count(), 2);
    assert.equal(posts.filter((p) => p === '/api/tasks').length, 1);
    await page.reload({ waitUntil: 'networkidle' });
    await checkLog('#events');
    assert.equal(posts.filter((p) => p === '/api/tasks').length, 1);
    await go('/quick.html?scene=admin');
    await page.click('#submit');
    await page.click('#confirm-submit');
    await page.waitForSelector('#markdown h1');
    await page.waitForSelector('#events li:has-text("第 2 稿修订")', { state: 'attached' });
    await checkLog('#events');
    assert.equal((await text('#events')).match(/已收到有效回复/g).length, 7);
    assert.match(await text('#events'), /office_verify.*结果不一致/);
    assert.match(await text('#review'), /90%.*80%/);
    assert.equal(await page.locator('#downloads a').count(), 1);
    assert.equal(posts.filter((p) => p === '/api/tasks').length, 2);
    await widths();
    await shot('admin-revision');

    const scope = { department: '技术部', period: '2026Q2', sources: ['sample-attendance'],
      prompt: '写技术部第二季度考勤报告', title: '技术部复盘' };
    const { fingerprint } = await post('author/preview', scope);
    const { id } = await post('author/start', { ...scope, fingerprint, engine: 'ai', consent: true, request_id: 'activity-check-01' });
    await go('/#write/' + id);
    await page.waitForSelector('.planner-sheet');
    await page.fill('.plan-line input[data-prop=heading]', '考勤复核安排');
    await page.click('[data-action=showActivity]');
    assert.equal(await page.inputValue('.plan-line input[data-prop=heading]'), '考勤复核安排');
    await page.click('[data-action=writeReport]');
    await page.check('#write-consent');
    await page.click('[data-action=submitRun]');
    await page.waitForSelector('.results .step-entry[data-seq="2"]');
    await page.click('[data-action=showActivity]');
    await page.evaluate(() => {
      const entry = document.querySelector('.step-entry[data-seq="2"]');
      entry.open = true;
      window.oldStep = entry;
      getSelection().selectAllChildren(entry.querySelector('strong'));
      document.querySelector('.fact-lines details').open = true;
    });
    await page.waitForSelector('.task-activity li:has-text("第 2 稿修订")');
    assert(await page.evaluate(() => oldStep.isConnected && oldStep.open && getSelection().toString().includes('优先核对') &&
      document.querySelector('.fact-lines details').open && document.querySelector('.task-activity details').open));
    await shot('author-revision');
    await page.waitForSelector('.finished');
    await checkLog('.task-activity ol');
    assert.equal(await page.locator('.step-entry').count(), 8);
    assert.match(await text('.results'), /需要明确跟进岗位/);
    assert.equal(posts.filter((p) => p.endsWith('/approve')).length, 1);
    await widths();
    const doc = (await (await page.request.get(origin + '/api/author/' + id)).json()).doc_id;
    const task = await post(`reports/${doc}/assist`, { version: 1, key: 'attendance', consent: true, instruction: '改写跟进动作' });
    await page.goto(origin + `/#edit/${doc}/${task.id}`, { waitUntil: 'domcontentloaded' });
    await page.waitForSelector('#details .task-activity strong:visible');
    await page.click('#details .task-activity summary');
    await page.waitForSelector('.proposal');
    await checkLog('#details .task-activity ol');
    assert.match(await text('.proposal'), /每周复核/);
    assert.equal(await page.locator('#details .task-activity details[open]').count(), 1);
    await widths();
    await shot('rewrite');
    // Change only the cookie, without a BroadcastChannel notification. The old
    // stream is still authorized by its original token, but may not update this tab.
    const pending = await post('tasks', { prompt: '行政部第一季度工作汇报，重点核对满意度' });
    await page.goto(origin + '/quick.html?task=' + pending.id, { waitUntil: 'domcontentloaded' });
    await page.waitForSelector('#events li:has-text("第 2 次尝试")');
    await post('join', { code, login: 'peer', name: '新用户', password: secret() }, 'start');
    await page.waitForURL(origin + '/');
    await page.waitForSelector('.team-id');
    assert.equal((await (await page.request.get(origin + '/api/tasks')).json()).length, 0);
    assert.deepEqual(errors, []);
    console.log('PASS Chrome activity, GET-only reconnect, 32 s wait, 5/7/8 steps, editor and 390/768/1366 widths');
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
