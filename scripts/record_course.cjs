// node scripts/record_course.cjs http://127.0.0.1:PORT .runtime/new-run [--scene tech|admin]
// Cloud runs require interactive confirmation. Only the isolated local Qwen test
// may drive the real form automatically, after checking the provider twice.
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('../.runtime/browser/node_modules/playwright-core');
const { directory, encode, merge, ffmpeg } = require('./transcode_course.cjs');
const viewport = { width: 1344, height: 756 };
const prompts = {
  tech: '生成2026年第二季度技术部工作汇报，包含项目进度、人员考勤、成果统计，格式为Markdown，导出为PDF',
  admin: '生成2026年第一季度行政部工作汇报，重点突出行政服务满意度，格式为Markdown',
};
const usage =
  'node scripts/record_course.cjs http://127.0.0.1:端口 .runtime/新目录 [--scene tech|admin] [--local-demo]';
const authorized = process.argv.at(-1) === '--local-demo';
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const save = (dir, name, data) =>
  fs.writeFileSync(path.join(dir, name), JSON.stringify(data, null, 2) + '\n');
const secret =
  /(?:bearer\s|sk-[\w-]{10}|[\w.+-]+@[\w.-]+\.|https?:\/\/|[A-Za-z]:[\\/]|sessionKey|api[_-]?key|password|receipt|\b[a-f\d]{24,}\b|1[3-9]\d{9})/i;
class Check extends Error {}
function check(ok, reason) {
  if (!ok) throw new Check(reason);
}
async function get(origin, endpoint) {
  const res = await fetch(origin + '/api/' + endpoint, {
    redirect: 'error',
    signal: AbortSignal.timeout(10000),
  });
  check(res.ok, `读取接口失败，HTTP ${res.status}`);
  return res.json();
}
async function preflight(origin) {
  const session = await get(origin, 'session');
  check(session.team === false && session.user === null && !session.space, '仅允许 personal 个人演示库');
  const ws = await get(origin, 'workspace');
  check(
    !ws.reports.length &&
      !ws.templates.length &&
      !ws.blocked &&
      ws.datasets.length &&
      ws.datasets.every((item) => /^sample-[a-z-]+$/.test(item.id)) &&
      ws.jobs.every(
        (job) =>
          Object.hasOwn(prompts, job.scenario) &&
          job.brief === prompts[job.scenario] &&
          ['completed', 'failed'].includes(job.status),
      ),
    '请使用仅含模拟资料、无在途任务的独立演示库',
  );
  const service = await get(origin, 'inference');
  check(
    service.available === true &&
      ['ollama', 'online'].includes(service.provider) &&
      !secret.test(service.label + ' ' + service.model),
    '模型服务未就绪或显示信息不适合录屏',
  );
  if (authorized)
    check(
      service.model === 'qwen3.5:4b' && service.provider === 'ollama' && service.tools === true,
      '本机录制仅适用于独立的 Ollama Qwen3.5 4B 实验网关。',
    );
  return service.provider;
}
// Read only the public activity projection. Never serialize the original task, URL or HTTP headers.
async function activity(origin, id, info) {
  const events = [];
  for (;;) {
    const data = await get(origin, `tasks/${id}/activity?after=${events.length}`);
    check(data.scenario === info.scene && (!data.more || data.events.length), '活动场景不匹配');
    for (const { seq, agent, details } of data.events) {
      check(seq === events.length + 1, '活动序号不连续');
      const event = { seq };
      const roles = ['manager', 'planner', 'data', 'writer', 'checker', 'system'];
      if (roles.includes(agent)) event.agent = agent;
      if (roles.includes(details.target)) event.target = details.target;
      if (
        [
          'parsing',
          'parsed',
          'preparing',
          'sent',
          'received',
          'unconfirmed',
          'collected',
          'business_tool',
          'metric',
          'rejected',
          'approved',
          'exported',
          'native_reply',
        ].includes(details.kind)
      )
        event.kind = details.kind;
      for (const key of ['step', 'attempt', 'round', 'prepare_ms', 'relay_ms', 'elapsed_ms']) {
        if (Number.isSafeInteger(details[key])) event[key] = details[key];
      }
      if (['office_calculate', 'office_verify'].includes(details.tool)) event.tool = details.tool;
      if (['ok', 'mismatch'].includes(details.status)) event.result = details.status;
      if (
        [
          'timeout',
          'gateway',
          'http',
          'scope',
          'numbers',
          'schema',
          'envelope',
          'tool',
          'mismatch',
          'validation',
          'verdict',
          'decision',
        ].includes(details.category)
      )
        event.category = details.category;
      events.push(event);
    }
    if (!data.more) break;
  }
  info.events = events;
  info.sent = events.filter((e) => e.kind === 'sent').length;
  info.received = events.filter((e) => e.kind === 'received').length;
}
// Capture the actual compositor feed. During long waits retain the screen on each
// change of activity instead of encoding an idle clock for several minutes.
function camera(page, dir) {
  const frames = path.join(dir, 'frames');
  fs.mkdirSync(frames);
  const times = [];
  let live = false,
    started = false,
    failure;
  function frame(data, minimum = 40) {
    const index = times.length;
    fs.writeFileSync(path.join(frames, String(index).padStart(6, '0') + '.jpg'), data);
    times.push({ t: Date.now(), minimum });
  }
  return {
    async start() {
      await page.screencast.start({
        size: viewport,
        quality: 95,
        fps: 20,
        onFrame({ data }) {
          if (live && !failure)
            try {
              frame(data);
            } catch (e) {
              failure = e;
            }
        },
      });
      started = true;
      await page.screencast.showActions({
        duration: 580,
        style: { title: 'display:none', highlight: 'outline: 3px solid #2866e0; border-radius:8px' },
      });
      live = true;
    },
    pause() {
      live = false;
    },
    resume() {
      live = true;
    },
    async still(ms) {
      frame(await page.screenshot({ type: 'jpeg', quality: 96 }), ms);
    },
    async stop() {
      live = false;
      if (started) await page.screencast.stop().catch(() => {});
      const end = Date.now();
      save(
        dir,
        'timeline.json',
        times.map(({ t, minimum }, i) => Math.max(minimum, Math.min(3200, (times[i + 1]?.t ?? end) - t))),
      );
      if (failure) throw failure;
    },
  };
}
async function scroll(page, selector, block = 'center') {
  await page
    .locator(selector)
    .evaluate((el, block) => el.scrollIntoView({ behavior: 'smooth', block }), block);
  await sleep(900);
}
async function click(page, selector) {
  const el = page.locator(selector);
  await el.hover();
  await sleep(650);
  await el.click();
}
async function record(browser, origin, root, scene) {
  const dir = path.join(root, scene);
  fs.mkdirSync(dir);
  const info = {
    scene,
    prompt: prompts[scene],
    success: false,
    confirmed: false,
    submissions: 0,
    downloads: [],
    phase: '检查演示库',
    blocked: 0,
    pageErrors: 0,
  };
  let context, page, cam, id;
  const checkpoint = (phase) => {
    info.phase = phase;
    save(dir, 'summary.json', info);
    console.log(scene, phase);
  };
  try {
    checkpoint(info.phase);
    info.provider = await preflight(origin);
    context = await browser.newContext({
      viewport,
      locale: 'zh-CN',
      timezoneId: 'Asia/Shanghai',
      acceptDownloads: true,
      serviceWorkers: 'block',
    });
    page = await context.newPage();
    page.setDefaultTimeout(18000);
    page.on('pageerror', () => info.pageErrors++);
    await context.routeWebSocket('**/*', (ws) => ws.close());
    await context.route('**/*', async (route) => {
      const req = route.request(),
        url = new URL(req.url());
      if (url.origin === origin && !req.redirectedFrom()) {
        if (req.method() === 'GET') return route.continue();
        if (
          req.method() === 'POST' &&
          url.pathname === '/api/tasks' &&
          !url.search &&
          !info.submissions &&
          req.postData() === JSON.stringify({ prompt: info.prompt }) &&
          info.phase === '等待本人确认' &&
          (await page.evaluate(() => window.courseConsent === true).catch(() => false))
        ) {
          info.confirmed = true;
          info.submissions++;
          save(dir, 'summary.json', info);
          return route.continue();
        }
      }
      info.blocked++;
      return route.abort();
    });
    checkpoint('首页');
    await page.goto(origin + '/', { waitUntil: 'networkidle' });
    const card = '.course-link.' + scene;
    await page.locator(card).waitFor();
    check(
      !secret.test(await page.locator('body').innerText()) &&
        !(await page.locator('#home-inference.unchecked').count()),
      '首页内容或服务状态异常',
    );
    cam = camera(page, dir);
    await cam.start();
    await page.screencast.showOverlay(
      '<div style="position:fixed;bottom:12px;left:12px;padding:8px 14px;border-radius:6px;background:#193052;color:white;font:16px Microsoft YaHei">课程演示 · 模拟资料 · 等待片段已剪短</div>',
      { duration: 2700 },
    );
    await cam.still(200);
    await sleep(2600);
    await click(page, card);
    checkpoint('核对课程原文');
    await page.locator('#advanced[open] #prompt').waitFor();
    await page.locator('#check-inference:enabled').waitFor();
    check(
      (await page.inputValue('#prompt')) === info.prompt &&
        (await page.inputValue('input[name=scene]:checked')) === scene &&
        !(await page.inputValue('#focus')) &&
        !(await page.locator('#quick-inference.unchecked').count()),
      '原文或服务异常，已停止',
    );
    await sleep(1400);
    await scroll(page, '#prompt');
    await sleep(2600);
    await scroll(page, '#submit');
    await click(page, '#submit');
    await page.locator('#confirm-submit:enabled').waitFor();
    check(
      (await page.innerText('#confirm-prompt')) === info.prompt &&
        (await page.innerText('#confirm-scope')).includes('模拟资料') &&
        !(await page.locator('#quick-inference.unchecked').count()) &&
        !info.blocked,
      '发送范围或原文异常',
    );
    await page.evaluate(() => {
      const btn = document.querySelector('#confirm-submit');
      btn.addEventListener(
        'click',
        (e) => {
          window.courseConsent =
            e.isTrusted && document.querySelector('#quick-confirm').open && !btn.disabled;
        },
        { capture: true, once: true },
      );
    });
    checkpoint('等待本人确认');
    info.confirmationMode = authorized ? 'local-demo' : 'interactive';
    if (!authorized)
      console.log(
        '请在 Chrome 中核对完整需求、发送范围和费用，确认后点击“确认范围和费用并生成”。取消可停止。',
      );
    cam.pause();
    await cam.still(4300);
    if (authorized) {
      await preflight(origin);
      cam.resume();
      await click(page, '#confirm-submit');
    }
    await page.locator('#quick-confirm').waitFor({ state: 'hidden', timeout: 900000 });
    cam.resume();
    check(await page.evaluate(() => window.courseConsent === true), '操作员已取消');
    await page.locator('#task:visible, #form-error:visible').first().waitFor({ timeout: 26000 });
    id = new URL(page.url()).searchParams.get('task');
    check(
      info.submissions === 1 &&
        /^[a-z\d_-]{1,64}$/i.test(id || '') &&
        (await page.textContent('#request')) === info.prompt,
      '提交结果不明确，请在原库核对，勿重复提交',
    );
    checkpoint('协作中');
    cam.pause();
    const start = Date.now();
    let last = '';
    for (;;) {
      const [status, count] = await page.evaluate(() => [
        document.querySelector('#task').dataset.state,
        document.querySelectorAll('#events li').length,
      ]);
      if (status === 'completed' || status === 'failed') {
        info.status = status;
        break;
      }
      check(Date.now() - start < 3600000, '等待超过一小时，请核对原任务');
      if (status + count !== last) {
        last = status + count;
        await cam.still(1350);
      }
      await sleep(350);
    }
    info.observedMs = Date.now() - start;
    await activity(origin, id, info);
    check(info.status === 'completed', '本次任务未完成');
    checkpoint('核对报告和计算依据');
    await page.locator('#markdown h1').waitFor();
    await page.locator('#basis .formula').waitFor();
    await page.locator('#events li').last().waitFor({ state: 'attached' });
    check(
      !secret.test(await page.innerText('#task')) && info.sent && info.received,
      '报告需人工检查或没有收发记录',
    );
    cam.resume();
    await cam.still(1500);
    await sleep(2000);
    await scroll(page, '#show-basis');
    await sleep(1900);
    await click(page, '#show-basis');
    await sleep(1100);
    await click(page, '#basis summary');
    await scroll(page, '#basis');
    await sleep(2500);
    if (!(await page.locator('#trace[open]').count())) await click(page, '#trace > summary');
    await scroll(page, '#events');
    const steps = await page.locator('#events').evaluate((el) => {
      el.scrollTop = 0;
      return Math.ceil((el.scrollHeight - el.clientHeight) / (el.clientHeight * 0.83));
    });
    await sleep(1700);
    for (let i = 0; i < steps; i++) {
      await page
        .locator('#events')
        .evaluate((el) => el.scrollBy({ top: el.clientHeight * 0.83, behavior: 'smooth' }));
      await sleep(1900);
    }
    cam.pause();
    await page.screencast.hideOverlays();
    await page.screenshot({
      path: path.join(dir, 'result.png'),
      fullPage: true,
      animations: 'disabled',
      style: '#events{max-height:none!important;overflow:visible!important} #meta{display:none!important}',
    });
    await page.screencast.showOverlays();
    cam.resume();
    await scroll(page, '#downloads', 'start');
    checkpoint('下载报告');
    for (const ext of scene === 'tech' ? ['md', 'pdf'] : ['md']) {
      const link = `#downloads a[href="/api/tasks/${id}/files/report.${ext}"]`;
      const [download] = await Promise.all([page.waitForEvent('download'), click(page, link)]);
      check(download.url() === `${origin}/api/tasks/${id}/files/report.${ext}`, '下载地址异常');
      const file = 'report.' + ext;
      await download.saveAs(path.join(dir, file));
      const bytes = fs.readFileSync(path.join(dir, file));
      check(
        ext === 'pdf'
          ? bytes.subarray(0, 5).toString() === '%PDF-'
          : bytes.toString('utf8').includes(await page.innerText('#markdown h1')),
        '下载件校验失败',
      );
      info.downloads.push({ file, bytes: bytes.length });
      await page.screencast.showOverlay(
        `<div style="position:fixed;bottom:25px;left:35%;background:#15395c;color:white;padding:12px 24px;border-radius:8px;font:18px Microsoft YaHei">已下载 ${ext === 'pdf' ? 'PDF' : 'Markdown'} · ${bytes.length} 字节</div>`,
        { duration: 1600 },
      );
      await sleep(2100);
    }
    check(!info.blocked && info.submissions === 1, '检测到额外请求');
    await cam.stop();
    cam = null;
    info.success = true;
    checkpoint('录制完成');
    return true;
  } catch (e) {
    info.error =
      e instanceof Check
        ? e.message
        : e.name === 'TimeoutError'
          ? '页面等待超时'
          : '浏览器、接口或录屏文件异常';
    if (id && /^[a-z\d_-]{1,64}$/i.test(id)) await activity(origin, id, info).catch(() => {});
    if (cam) {
      await cam.stop().catch(() => {});
      if (
        !secret.test(
          await page
            .locator('body')
            .innerText({ timeout: 1500 })
            .catch(() => 'password'),
        )
      ) {
        await page
          .screenshot({ path: path.join(dir, 'failure.png'), fullPage: true, timeout: 5000 })
          .catch(() => {});
      }
    }
    save(dir, 'summary.json', info);
    console.error(scene, info.phase, info.error);
    return false;
  } finally {
    await context?.close().catch(() => {});
  }
}
async function main(args) {
  if (args[0] === '--help') return console.log(usage);
  if (authorized) args = args.slice(0, -1);
  const [url, out, option, single] = args;
  check(
    args.length === 2 || (args.length === 4 && option === '--scene' && Object.hasOwn(prompts, single)),
    usage,
  );
  check(
    /^http:\/\/127\.0\.0\.1:[1-9]\d{0,4}\/?$/.test(url) &&
      Number(url.split(':')[2].replace('/', '')) <= 65535,
    '仅允许显式 http://127.0.0.1:端口',
  );
  const origin = new URL(url).origin;
  const root = directory(out, true);
  check(!fs.readdirSync(root).length, '请指定新的空录屏目录，已有录屏不会被覆盖');
  check(fs.existsSync(ffmpeg), '未找到本机转码程序');
  const scratch = fs.mkdtempSync(path.join(root, '.chrome-'));
  Object.assign(process.env, { TEMP: scratch, TMP: scratch, TMPDIR: scratch });
  const done = [];
  let browser;
  try {
    browser = await chromium.launch({
      channel: 'chrome',
      headless: authorized,
      args: [
        '--disable-background-networking',
        '--no-first-run',
        '--no-proxy-server',
        '--disable-background-timer-throttling',
        '--disable-renderer-backgrounding',
      ],
    });
    for (const scene of single ? [single] : Object.keys(prompts)) {
      if (!(await record(browser, origin, root, scene))) {
        process.exitCode = 1;
        break;
      }
      done.push(scene);
    }
  } finally {
    await browser?.close().catch(() => {});
    fs.rmSync(scratch, { recursive: true, force: true, maxRetries: 3 });
  }
  for (const scene of done) encode(root, scene);
  if (done.length === 2) merge(root);
}
main(process.argv.slice(2)).catch((e) => {
  console.error(e instanceof Check ? e.message : '启动或编码失败，请核对 Chrome、录屏目录和转码程序。');
  process.exitCode = 1;
});
