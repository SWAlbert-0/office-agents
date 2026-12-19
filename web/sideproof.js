import { $, h, icon, option } from './ui.js';
import { proofFrame, requestProof } from './publication.js';

// One instance owns one mounted editor. A redraw can carry over the selected page,
// but never the object URL or a request from the previous document revision.
export function sideProof(doc, readEdit, activeKey, fitTitle, previous) {
  const grid = $('.editor-grid');
  const toggle = $('#sideproof-toggle');
  const narrow = matchMedia('(max-width: 960px)');
  grid.insertAdjacentHTML('beforebegin', h`<div class="sideproof-switch" aria-label="对照视图">
    <button id="sideproof-text" type="button">正文</button>
    <button id="sideproof-paper" type="button">PDF 成品</button>
    <small id="sideproof-mini"></small>
    <button id="sideproof-exit" type="button" aria-label="关闭对照">${icon('close')}</button>
  </div>`);
  grid.insertAdjacentHTML('beforeend', h`<aside id="sideproof" aria-label="PDF 成品对照">
    <div class="sideproof-head">
      <strong>PDF 成品</strong><small id="sideproof-version"></small>
      <button type="button" class="compact" id="sideproof-refresh">刷新预览</button>
      <button type="button" class="square" id="sideproof-close" title="关闭对照，返回报告工具" aria-label="关闭对照">${icon('close')}</button>
    </div>
    <div class="sideproof-nav">
      <select aria-label="成品页码" id="sideproof-page"></select>
      <small id="sideproof-pages"></small>
      <button class="bare" type="button" id="sideproof-locate" hidden>定位本节</button>
      <button class="bare" type="button" id="sideproof-open">打开 PDF ${icon('link')}</button>
    </div>
    <small id="sideproof-state" role="status"></small>
    <div id="sideproof-frame"></div>
  </aside>`);
  const pane = $('#sideproof'), frame = $('#sideproof-frame'), state = $('#sideproof-state');
  const select = $('#sideproof-page'), locate = $('#sideproof-locate'), open = $('#sideproof-open');
  const paper = $('#sideproof-paper'), text = $('#sideproof-text');
  let pdf, controller, timer, starts = [], selected = previous?.selected, scroll = 0;
  const chapter = () => starts[doc.blocks.findIndex((b) => b.key === activeKey())];

  function showPage(n) {
    if (!pdf || !n) return;
    select.value = n;
    // Chrome ignores the initial page fragment when an embedded PDF loads at zero width.
    if (!narrow.matches || grid.classList.contains('sideproof-paper'))
      frame.innerHTML = proofFrame(pdf, n);
  }
  function focus() {
    selected = undefined;
    if (pane.dataset.state === 'ready' && chapter() && Number(select.value) !== chapter())
      showPage(chapter());
  }
  function status(kind, label, short) {
    pane.dataset.state = kind;
    state.textContent = label;
    $('#sideproof-mini').textContent = short;
    select.disabled = locate.disabled = open.disabled = frame.inert = kind !== 'ready';
    $('#sideproof-refresh').disabled = kind === 'loading';
  }
  function cancel() {
    clearTimeout(timer);
    controller?.abort();
  }
  function discard() {
    frame.replaceChildren();
    if (pdf) URL.revokeObjectURL(pdf);
    pdf = null;
  }
  async function refresh() {
    cancel();
    controller = new AbortController();
    const { signal } = controller;
    status('loading', pdf ? '正在更新，仍显示上次预览…' : '正在生成 PDF…', '生成中');
    try {
      const edit = readEdit();
      const { blob, pages, starts: positions } = await requestProof(doc, edit, signal);
      if (signal.aborted || !pane.isConnected) return;
      discard();
      pdf = URL.createObjectURL(blob);
      starts = positions;
      select.innerHTML = Array.from({ length: pages }, (_, i) => option(i + 1, `第 ${i + 1} 页`)).join('');
      $('#sideproof-pages').textContent = `共 ${pages} 页`;
      $('#sideproof-version').textContent = edit ? `基于 v${doc.version} · 未保存` : `v${doc.version}`;
      locate.hidden = !starts.length;
      status('ready', edit ? '已更新到当前草稿，尚未保存版本' : '与已保存版本一致', `共 ${pages} 页`);
      showPage(Math.min(selected || chapter() || 1, pages));
    } catch (error) {
      if (signal.aborted || !pane.isConnected) return;
      if ([401, 403, 404, 409].includes(error.status)) {
        discard();
        select.replaceChildren();
        $('#sideproof-pages').textContent = '';
        locate.hidden = true;
      }
      const reason = error instanceof TypeError ? '请检查本机服务后刷新。' : error.message;
      status('error', `${pdf ? '仍为上次预览' : '预览未生成'} · ${reason}`, '待刷新');
    }
  }
  function changed() {
    cancel();
    status('stale', '草稿已修改，停止输入后自动更新…', '待更新');
    timer = setTimeout(refresh, 950);
  }
  function switchPane(show) {
    const wasPaper = grid.classList.contains('sideproof-paper');
    if (show && !wasPaper) scroll = window.scrollY;
    grid.classList.toggle('sideproof-paper', show);
    text.setAttribute('aria-pressed', String(!show));
    paper.setAttribute('aria-pressed', String(show));
    if (narrow.matches && !show) frame.replaceChildren();
    else if (pdf && !frame.firstChild) showPage(Number(select.value));
    if (!show) {
      fitTitle();
      if (wasPaper && narrow.matches) window.scrollTo(0, scroll);
    }
  }
  function resize() {
    switchPane(false);
  }
  const bar = $('.editbar');
  const resizeBar = new ResizeObserver(() => grid.style.setProperty('--bar-height', `${bar.offsetHeight}px`));
  resizeBar.observe(bar);
  narrow.addEventListener('change', resize);
  text.onclick = () => switchPane(false);
  paper.onclick = () => switchPane(true);
  $('#sideproof-close').onclick = $('#sideproof-exit').onclick = () => toggle.click();
  $('#sideproof-refresh').onclick = refresh;
  select.onchange = () => showPage((selected = Number(select.value)));
  locate.onclick = () => {
    selected = undefined;
    showPage(chapter());
  };
  open.onclick = () => window.open(pdf, '_blank', 'noopener');
  grid.classList.add('comparing');
  toggle.setAttribute('aria-expanded', 'true');
  $('span', toggle).textContent = '关闭对照';
  fitTitle();
  switchPane(narrow.matches && (previous?.paper ?? true));
  refresh();
  return {
    focus,
    changed,
    stop() {
      const view = { selected, paper: grid.classList.contains('sideproof-paper') };
      cancel();
      discard();
      resizeBar.disconnect();
      narrow.removeEventListener('change', resize);
      grid.classList.remove('comparing');
      $('.sideproof-switch').remove();
      pane.remove();
      toggle.setAttribute('aria-expanded', 'false');
      $('span', toggle).textContent = '成品对照';
      switchPane(false);
      return view;
    },
  };
}
