// Run via scripts/check_sideproof.py against an isolated service.
const { chromium } = require('../.runtime/browser/node_modules/playwright-core');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const origin = 'http://127.0.0.1:' + process.argv[2], out = process.argv[3];
const errors = [];
const ready = (p) => p.waitForSelector('#sideproof[data-state=ready]', { state: 'attached' });
const action = (p, name) => p.locator(`[data-action="${name}"]:visible`).first().click();
const size = (p, width, height = 844) => p.setViewportSize({ width, height });
const live = (p) => p.evaluate(() => window.livePDF.size);
async function capture(p, name, selector = '#sideproof-frame iframe') {
  const result = await p.locator(selector).evaluate(async (frame) => {
    const blob = await (await fetch(frame.src)).blob();
    return new Promise((resolve) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result.split(',')[1]);
      reader.readAsDataURL(blob);
    });
  });
  const bytes = Buffer.from(result, 'base64');
  assert.equal(bytes.toString('ascii', 0, 5), '%PDF-');
  fs.writeFileSync(path.join(out, name + '.pdf'), bytes, { flag: 'wx' });
}
async function shot(p, name) {
  await p.mouse.move(0, 0);
  await p.evaluate(() => new Promise((resolve) => {
    let n = 55;
    function tick() { if (--n) requestAnimationFrame(tick); else resolve(); }
    tick();
  }));
  await p.screenshot({ path: path.join(out, name + '.png'), animations: 'disabled', style: '#toast{visibility:hidden}' });
}
async function widths(p, sizes) {
  for (const width of sizes) {
    await size(p, width);
    const over = await p.evaluate(() => [document.documentElement,
      ...document.querySelectorAll('.editor-grid,.canvas,#sideproof,.proof-info,.sideproof-switch,.sideproof-nav')]
      .filter((n) => n.clientWidth && n.scrollWidth > n.clientWidth + 1).map((n) => n.className || n.nodeName));
    assert.deepEqual(over, [], `${width}px ${over}`);
  }
}
(async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true,
    args: ['--disable-background-networking', '--no-first-run'] });
  try {
    const p = await browser.newPage({ viewport: { width: 1440, height: 960 }, locale: 'zh-CN' });
    p.setDefaultTimeout(10000);
    p.on('pageerror', (e) => errors.push(e.message));
    await p.addInitScript(() => {
      window.livePDF = new Set();
      const create = URL.createObjectURL, revoke = URL.revokeObjectURL;
      URL.createObjectURL = (blob) => {
        const url = create(blob);
        if (blob.type === 'application/pdf') window.livePDF.add(url);
        return url;
      };
      URL.revokeObjectURL = (url) => { window.livePDF.delete(url); revoke(url); };
    });
    const requests = [];
    await p.route(/^https?:/, (r) => {
      const url = new URL(r.request().url());
      if (url.origin !== origin || url.pathname.endsWith('/assist')) {
        errors.push('unexpected request ' + url.pathname);
        return r.abort();
      }
      if (url.pathname.endsWith('/proof')) requests.push(r.request().postDataJSON());
      return r.continue();
    });
    const bootstrap = await p.request.post(origin + '/api/bootstrap', {
      headers: { 'X-Office-Session': 'start' },
      data: { login: 'writer', name: '撰写岗', space: '服务部（模拟）', password: crypto.randomBytes(20).toString('hex') },
    });
    assert(bootstrap.ok());
    await p.goto(origin + '/#templates');
    await p.click('[data-action=createExample][data-id=operations]');
    await p.click('#sideproof-toggle');
    await ready(p);
    const endpoint = origin + '/api/reports/' + new URL(p.url()).hash.split('/')[1];
    const saved = async () => (await p.request.get(endpoint)).json();
    assert.equal(requests[0], null);
    await widths(p, [961, 1024, 1160, 1161, 1280, 1281, 1366, 1600]);
    await size(p, 1440, 960);
    const first = p.locator('.prose').first();
    await first.fill('复核');
    await first.fill('复核清单已逐项登记。值班组将于周五复查差异，重点核实现场转办渠道。');
    await p.waitForSelector('#sideproof[data-state=stale]');
    assert(await p.isDisabled('#sideproof-open'));
    await ready(p);
    assert.equal(requests.length, 2);
    assert(requests[1].blocks[0].text.includes('逐项登记'));
    assert.equal(await live(p), 1);
    assert.equal((await saved()).version, 1);
    assert(!(await saved()).blocks[0].text.includes('逐项登记'));
    await p.waitForSelector('#recovery-state:has-text("已暂存")');
    await capture(p, 'draft');
    await p.evaluate(() => window.scrollTo(0, 0));
    await shot(p, '01-desktop');
    await p.selectOption('#sideproof-page', '1');
    await p.click('#sideproof-refresh');
    await ready(p);
    assert.equal(await p.inputValue('#sideproof-page'), '1');
    await p.click('#sideproof-locate');
    assert(Number(await p.inputValue('#sideproof-page')) > 1);
    await p.emulateMedia({ colorScheme: 'dark' });
    await p.click('#jump [data-id=decision]');
    await shot(p, '02-dark');
    await p.emulateMedia({ colorScheme: 'light' });
    await p.fill('#document-title', '');
    await p.click('#sideproof-refresh');
    await p.waitForSelector('#sideproof[data-state=error]:has-text("请填写")');
    assert(await p.isDisabled('#sideproof-page'));
    await p.fill('#document-title', '窗口办理量与渠道复核（模拟）');
    await p.click('#sideproof-refresh');
    await ready(p);
    await p.click('#sideproof-close');
    assert.equal(await live(p), 0);
    assert((await first.innerText()).includes('逐项登记'));
    console.log('PASS desktop, staged draft, debounce, manual refresh, validation, object URL release');
    await size(p, 390);
    await p.click('#sideproof-toggle');
    await ready(p);
    await widths(p, [320, 360, 540, 760, 761, 860, 960, 390]);
    await p.click('#sideproof-text');
    await first.fill('手机复核后交给值班组，周五前核完差异并汇总。');
    await ready(p);
    await shot(p, '03-phone-edit');
    assert.equal(await p.locator('#sideproof-frame iframe').count(), 0);
    await p.click('#sideproof-paper');
    await p.waitForSelector('#sideproof-frame iframe');
    assert((await p.getAttribute('#sideproof-frame iframe', 'src')).includes('#page=3&'));
    await capture(p, 'mobile');
    await shot(p, '04-phone-pdf');
    await p.click('#sideproof-text');
    assert((await first.innerText()).includes('手机复核'));
    await p.click('#sideproof-exit');
    assert.equal(await live(p), 0);
    await size(p, 1440, 960);
    await p.click('#sideproof-toggle');
    await ready(p);
    await action(p, 'save');
    await p.waitForSelector('#sideproof-version:has-text("v2")');
    await ready(p);
    assert.equal(await live(p), 1);
    assert.equal(requests.at(-1), null);
    await action(p, 'design');
    await p.waitForSelector('#proof-frame iframe');
    p.once('dialog', (d) => d.accept());
    await p.click('#proof-basic');
    await p.waitForSelector('#sideproof-version:has-text("未保存")');
    await first.fill('基础版逐笔复核，按周汇总现场办理记录。');
    await ready(p);
    await capture(p, 'basic');
    assert.equal(requests.at(-1).layout, null);
    assert.equal((await saved()).layout.edition, 'operations');
    await p.evaluate(() => window.scrollTo(0, 0));
    await shot(p, '05-basic');
    await action(p, 'save');
    await p.waitForSelector('#sideproof-version:has-text("v3")');
    await p.click('#sideproof-close');
    await p.click('.tabs [data-id=history]');
    await p.click('[data-action=version][data-id="1"]');
    await action(p, 'oldProof');
    await p.waitForSelector('#proof-frame iframe');
    await capture(p, 'previous', '#proof-frame iframe');
    await action(p, 'close');
    await p.waitForFunction(() => window.livePDF.size === 0);
    await p.click('#sideproof-toggle');
    await ready(p);
    // Hold the actual response after reading its bytes. A late result must never
    // recreate a blob or reattach a frame to the new page, even after abort().
    await p.evaluate(() => {
      const read = Response.prototype.blob;
      Response.prototype.blob = async function () {
        const blob = await read.call(this);
        if (this.url.includes('/proof?')) {
          Response.prototype.blob = read;
          await new Promise((release) => (window.finishProof = release));
        }
        return blob;
      };
    });
    await p.click('#sideproof-refresh');
    await p.waitForFunction(() => !!window.finishProof);
    await p.evaluate(() => { location.hash = '#templates'; });
    await p.waitForSelector('.proof-shelf');
    await p.evaluate(() => window.finishProof());
    assert.equal(await live(p), 0);
    console.log('PASS phone, professional to basic, saved versions, previous proof, navigation cleanup');
    const headers = { 'X-Office-Session': (await (await p.request.get(origin + '/api/session')).json()).csrf };
    const invite = await p.request.post(origin + '/api/invites', { headers });
    const reviewer = await browser.newPage({ locale: 'zh-CN' });
    reviewer.setDefaultTimeout(8000);
    reviewer.on('pageerror', (e) => errors.push(e.message));
    await reviewer.route(/^https?:/, (r) => {
      if (new URL(r.request().url()).origin === origin) return r.continue();
      errors.push('unexpected network');
      return r.abort();
    });
    const joined = await reviewer.request.post(origin + '/api/join', {
      headers: { 'X-Office-Session': 'start' },
      data: { login: 'reader', name: '审核岗', code: (await invite.json()).code, password: crypto.randomBytes(20).toString('hex') },
    });
    assert(joined.ok());
    const edit = origin + '/#edit/' + endpoint.split('/').at(-1);
    await p.goto(edit);
    await action(p, 'sendReview');
    await p.selectOption('#team-person', { label: '审核岗 · reader' });
    await p.fill('#review-note', '请核对本期办理记录。');
    await action(p, 'confirmSubmit');
    await p.waitForSelector('.editbar:has-text("v4")');
    await reviewer.goto(edit);
    const proof = reviewer.waitForRequest((r) => r.url().includes('/proof?version=4'));
    await reviewer.click('#sideproof-toggle');
    await ready(reviewer);
    assert.equal((await proof).postData(), null);
    assert.equal(await reviewer.locator('#document-title,[data-action=design],[data-action=save]').count(), 0);
    await reviewer.click('#sideproof-close');
    await reviewer.waitForSelector('[data-action=decide]');
    assert.deepEqual(errors, []);
    console.log('PASS read-only reviewer, no draft body, return to approval controls');
  } finally {
    await browser.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; });
