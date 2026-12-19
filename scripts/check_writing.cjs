// Use check_editor.run with a failed model boundary. No cloud or personal workspace access.
const { chromium } = require('../.runtime/browser/node_modules/playwright-core');
const assert = require('node:assert/strict');
const path = require('node:path');
(async () => {
  const origin = 'http://127.0.0.1:' + process.argv[2];
  const browser = await chromium.launch({
    channel: 'chrome',
    headless: true,
    args: ['--disable-background-networking', '--no-first-run'],
  });
  try {
    const page = await browser.newPage({ viewport: { width: 1366, height: 940 }, locale: 'zh-CN' });
    const errors = [],
      starts = [];
    page.on('pageerror', (e) => errors.push(e.message));
    page.setDefaultTimeout(9000);
    await page.route('**/*', (r) => {
      const url = new URL(r.request().url());
      if (url.origin !== origin) return r.abort();
      if (url.pathname === '/api/author/start') starts.push(r.request().postDataJSON());
      return r.continue();
    });
    const loc = (s) => page.locator(s),
      act = (a) => loc(`[data-action=${a}]:visible`).first().click();
    const shot = async (name) => {
      await loc('#toast').waitFor({ state: 'hidden' });
      await page.screenshot({ path: path.join(process.argv[3], name + '.png'), animations: 'disabled' });
    };
    await page.goto(origin + '/#new');
    await loc('.writing-options').waitFor();
    await act('writingPrefs');
    await loc('#writing-lead').check();
    await loc('#writing-owner').check();
    await loc('#writing-note').fill('先列需要例会决定的事项，再列后续安排。');
    await loc('#writing-tone').selectOption('plain');
    await shot('preferences');
    await act('saveWriting');
    await loc('#modal').waitFor({ state: 'hidden' });
    await page.reload();
    await loc('.writing-options').waitFor();
    await act('writingPrefs');
    assert.equal(await loc('#writing-note').inputValue(), '先列需要例会决定的事项，再列后续安排。');
    await act('close');
    await page.locator('[data-action=writeExample]').first().click();
    await loc('.scope-check').waitFor();
    await loc('[name=engine][value=ai]').check();
    await act('planBrief');
    await loc('#write-consent').check();
    assert(!(await loc('#use-writing').isChecked()));
    await loc('#use-writing').check();
    assert(!(await loc('#write-consent').isChecked()));
    await loc('#write-consent').check();
    await shot('scope');
    await act('submitRun');
    await loc('.failure').waitFor();
    assert.equal(starts.length, 1);
    assert.equal(starts[0].preferences_version, 1);
    await shot('failed');
    page.once('dialog', (dlg) => dlg.accept());
    await act('copyLocal');
    await loc('.plan-line').first().waitFor();
    assert.match(await loc('.run-head').innerText(), /本地规则/);
    await act('writeReport');
    await loc('.finished').waitFor();
    await shot('local');
    assert.equal(starts.length, 1);
    await page.goto(origin + '/#new');
    await loc('.writing-options').waitFor();
    await act('writingPrefs');
    page.once('dialog', (dlg) => dlg.accept());
    await act('resetWriting');
    await loc('#modal').waitFor({ state: 'hidden' });
    await act('writingPrefs');
    await loc('#modal[open] #writing-lead').waitFor();
    assert(!(await loc('#writing-lead').isChecked()));
    assert.equal(await loc('#writing-note').inputValue(), '');
    assert.deepEqual(errors, []);
    console.log('PASS preference opt-in, re-confirmation, separate rule draft, no repost, reset');
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
