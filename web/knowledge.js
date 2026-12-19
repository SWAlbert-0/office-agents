import { $, all, h, icon, api, title, btn, page, modal, dialog, problem, toast, time } from './ui.js';

// One transient reading list per tab. Only the server-resolved task snapshot is authoritative.
let basket = [],
  transfer = null;
export function takeReferences() {
  const refs = transfer || [];
  transfer = null;
  return refs;
}
const number = (i) => `引${i + 1}`;
const sourceLine = (p) => h`<span class="kb-source">${p.name}</span><small>${p.locator}</small>`;
export function excerptList(pool, keys = Object.keys(pool || {}), interactive = false) {
  return h`${keys.map((key) => {
    const p = pool[key];
    return h`<div class="kb-citation"><div><b>引${key.slice(1)}</b> ${sourceLine(p)}</div><p>${p.text}</p>${interactive ? btn('openQuote', '核对上下文', 'search', 'bare compact', key) : ''}</div>`;
  })}`;
}
export const poolOf = (items) => Object.fromEntries(items.map((p, i) => [`q${i + 1}`, p]));
function contextView(rows, hit) {
  return h`<div class="kb-context">${rows.map((p) => {
    const focus = hit.id === p.id;
    const start = focus ? p.text.indexOf(hit.text) : -1;
    return h`<div class="${focus ? 'is-hit' : ''}"><small>${p.locator}</small><p>${start < 0 ? p.text : h`${p.text.slice(0, start)}<mark>${hit.text}</mark>${p.text.slice(start + hit.text.length)}`}</p></div>`;
  })}<small>上下文仅供核对，未选文字不会加入报告。</small></div>`;
}
export async function showContext(hit) {
  const before = location.hash;
  const rows = await api('knowledge/context/' + hit.id);
  if (before !== location.hash) return;
  dialog(
    '核对原文',
    h`<h3>${hit.name}</h3><small>文件指纹 ${hit.digest.slice(0, 10)} · 提取文本</small>${contextView(rows, hit)}`,
    true,
  );
  $('.is-hit', modal)?.scrollIntoView({ block: 'nearest' });
}
function highlight(text, query) {
  const words = query
    .trim()
    .split(/\s+/)
    .filter(Boolean)
    .sort((a, b) => b.length - a.length);
  if (!words.length) return text;
  const re = new RegExp(
    '(' + words.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|') + ')',
    'ig',
  );
  return text.split(re).map((v, i) => (i % 2 ? h`<mark>${v}</mark>` : v));
}
import { session } from './session.js';
const listKey = 'office.knowledge.selection' + (session?.user ? '.' + session.user.id : '');
function remember() {
  // Store only opaque passage IDs and JS string positions, never the selected text.
  try {
    sessionStorage.setItem(listKey, JSON.stringify(basket.map((p) => [p.id, p.offset, p.text.length])));
  } catch {}
}
async function restoreList() {
  let saved;
  try {
    saved = JSON.parse(sessionStorage.getItem(listKey));
  } catch {
    return;
  }
  if (!Array.isArray(saved) || !saved.length) return;
  const results = await Promise.allSettled(
    saved.slice(0, 8).map(async ([id, offset, length]) => {
      if (
        !/^[0-9a-f]{32}$/.test(id) ||
        !Number.isInteger(offset) ||
        offset < 0 ||
        !Number.isInteger(length) ||
        length < 1
      )
        throw Error();
      const rows = await api('knowledge/context/' + id);
      const p = rows.find((item) => item.id === id);
      if (!p || offset + length > p.text.length) throw Error();
      return { ...p, offset, text: p.text.slice(offset, offset + length) };
    }),
  );
  basket = results.filter((r) => r.status === 'fulfilled').map((r) => r.value);
  if (basket.length !== saved.length) toast('部分摘录已不可用，请重新选择。');
}
export async function knowledgePage(query = '') {
  page.innerHTML = h`${title('文档知识库', '在本机检索纪要、周报和制度文件，选取原文用于建报。', btn('importKnowledge', '导入文档', 'upload', 'primary'))}<div id="kb-host"></div>`;
  const host = $('#kb-host');
  if (!basket.length) await restoreList();
  if (!host.isConnected) return;
  mount(host, basket, query);
  $('[data-action=importKnowledge]').onclick = () => $('.kb-input', host).click();
}
export function pickReferences(selected, update, prompt = $('#brief')?.value.trim() || '') {
  dialog('从知识库选择原文', h`<div id="kb-picker"></div>`, true);
  mount($('#kb-picker'), selected.slice(), '', update, prompt);
}
function mount(host, selected, query, update, brief = '') {
  let hints = [],
    recommend = Boolean(brief),
    expanded = false;
  let sources = [],
    source = '',
    serial = 0,
    hits = [],
    next = null,
    busy = false;
  const picker = Boolean(update);
  host.innerHTML = h`<div class="kb-layout ${picker ? 'kb-compact' : ''}">
  <input type="file" class="kb-input" hidden accept=".docx,.pdf,.md,.txt" multiple>
  <aside class="kb-files"><div class="row"><h2>文档目录</h2><small class="kb-count"></small></div>
  <input type="search" class="kb-filter" placeholder="筛选文件名" aria-label="筛选文件名"><div class="kb-catalog"></div>
  <small class="kb-help">DOCX、文字型 PDF、MD、TXT<br>每份最多 5 MiB。仅保存提取文字和定位信息，扫描件请先识别文字。</small></aside>
  <section class="kb-reader"><form class="kb-search"><input aria-label="搜索原文" type="search" maxlength="120" placeholder="搜原文，多个词用空格分开" value="${query}"><button class="primary" type="submit">${icon('search')}检索</button></form>
  <div class="kb-mobile-source"><select aria-label="在文档中搜索"></select><button data-kb="import">导入</button></div>
  <label class="kb-hybrid"><input type="checkbox" autocomplete="off" disabled>
    <span>本次允许本机 BGE-M3 补充语义检索<small></small></span></label>
  <div class="kb-status" role="status"></div>
  <div class="kb-notices" role="status"></div><div class="kb-meta row"></div><div class="kb-results"></div><div class="kb-more"></div></section>
  <aside class="kb-notes"></aside></div>`;
  const get = (sel) => $(sel, host),
    search = get('.kb-search input'),
    consent = get('.kb-hybrid input'),
    status = get('.kb-status'),
    input = get('.kb-input');
  const current = () => sources.find((s) => s.id === source);
  const item = (id) => hits.find((x) => x.id === id);
  const position = (id) => selected.findIndex((p) => p.id === id);
  const button = (key, label, id = '', style = 'bare compact') =>
    h`<button type="button" class="${style}" data-kb="${key}" data-id="${id}">${label}</button>`;
  function catalog() {
    const needle = get('.kb-filter').value.trim().toLowerCase();
    get('.kb-count').textContent = `${sources.length} 份`;
    get('.kb-catalog').innerHTML =
      h`<button data-kb="source" data-id="" aria-pressed="${!source}">${icon('files')}全部文档</button>${sources.filter((s) => s.name.toLowerCase().includes(needle)).map((s) => h`<button title="${s.name} · ${time(s.added)} · ${s.digest.slice(0, 10)}" data-kb="source" data-id="${s.id}" aria-pressed="${source === s.id}"><span class="kb-format">${s.name.split('.').at(-1).toUpperCase()}</span><span>${s.name}<small>${s.count} 段 · ${s.chars} 字</small></span></button>`)}`;
    get('.kb-mobile-source select').innerHTML =
      h`<option value="">全部文档</option>${sources.map((s) => h`<option value="${s.id}">${s.name}</option>`)}`;
    get('.kb-mobile-source select').value = source;
    consent.disabled = !sources.length;
    const scope = current() ? `「${current().name}」` : '我的全部文档（新导入的优先）';
    get('.kb-hybrid small').textContent =
      `点「检索」后，本机 Ollama（bge-m3:latest）将收到搜索词和${scope}的前 48 段原文。需手动选入摘录。`;
  }
  function notes() {
    if (!picker) remember();
    get('.kb-notes').innerHTML =
      h`<div class="row kb-count-row"><h2>已选摘录</h2><small>${selected.length} / 8</small></div>
      <button class="kb-toggle bare" aria-expanded="${expanded}" data-kb="expand">已选 ${selected.length} 段${icon(expanded ? 'down' : 'up')}</button>
    ${selected.length ? h`<div class="kb-picks">${selected.map((p, i) => h`<div class="kb-picked"><span>${number(i)}</span><div>${sourceLine(p)}<details><summary>${p.text.slice(0, 32)}${p.text.length > 32 ? '…' : ''}</summary><p>${p.text}</p></details></div><button data-kb="remove" data-id="${p.id}" title="移除${number(i)}" aria-label="移除${number(i)}">${icon('close')}</button></div>`)}</div>` : h`<p>选入整段，或在原文中选中一句后点「选入摘录」。可跨文件累积。</p>`}
    <button class="primary" data-kb="done" ${!selected.length && !picker ? 'disabled' : ''}>${picker ? '确认选择' : '用摘录建报'}${selected.length ? `（${selected.length}）` : ''}${icon('arrow')}</button>`;
    for (const b of all('[data-kb=add]', host)) {
      const i = position(b.dataset.id);
      b.setAttribute('aria-pressed', String(i >= 0));
      b.textContent = i < 0 ? '＋ 选入摘录' : `已选 · ${number(i)}`;
    }
  }
  function draw(offset) {
    const active = current();
    const suggestions = recommend && !query && !source;
    get('.kb-meta').innerHTML =
      h`<small>${active ? active.name : '全部文档'} · ${suggestions ? '按建报需求推荐' : query ? '匹配' : '显示'} ${hits.length}${next ? '＋' : ''} 段${active ? ' · ' + active.digest.slice(0, 10) : ''}</small>${active && !picker ? button('delete', '移除文档', source) : suggestions ? button('reset', '浏览全部') : brief ? button('suggest', '按需求推荐') : ''}`;
    const result = get('.kb-results');
    if (!offset) result.replaceChildren();
    if (!sources.length)
      result.innerHTML = h`<div class="kb-empty">${icon('files')}<h2>把第一份材料放进知识库</h2><p>可以一次导入多份会议纪要、周报或历史报告。搜索时输入「排班 回访」，即可找到同时包含这两个词的段落。</p>${button('import', '选择文档', '', 'primary')}<small>支持 DOCX、文字型 PDF、MD、TXT，每份最多 5 MiB。仅保存提取文字和定位信息。</small></div>`;
    else if (!hits.length)
      result.innerHTML = h`<div class="kb-empty"><h2>没有找到匹配的原文</h2><p>试试更短的词，或切换到全部文档。多个关键词需在同一段中出现。</p>${button('reset', '查看全部原文')}</div>`;
    else
      result.insertAdjacentHTML(
        'beforeend',
        h`${hits.slice(offset).map((p) => h`<article class="kb-hit"><div class="row">${sourceLine(p)}${p.match === 'semantic' ? h`<small class="kb-related">语义相近 · 请核对原文</small>` : ''}</div><p class="kb-original">${highlight(p.text, query || hints.join(' '))}</p><div class="row">${button('context', '查看上下文', p.id)}${button('add', '选入摘录', p.id, 'compact')}</div><div class="kb-around"></div></article>`)}`,
      );
    const more = hits.some((p) => p.match === 'semantic') ? '加载更多关键词匹配' : '加载更多原文';
    get('.kb-more').innerHTML = next ? button('more', more) : '';
    notes();
  }
  async function run(offset = 0, hybrid = false) {
    const n = ++serial;
    if (!offset) {
      consent.checked = false;
      query = search.value.trim();
      hits = [];
      get('.kb-meta').replaceChildren();
      get('.kb-more').replaceChildren();
      status.textContent = hybrid ? '正在检查本机 BGE-M3 并检索，首次加载可能需要一些时间。' : '';
      get('.kb-results').textContent = '正在查找原文…';
    }
    try {
      const res = await api('knowledge/search', 'POST', {
        query,
        source,
        offset,
        brief: recommend && !source && !query ? brief : '',
        ...(hybrid ? { mode: 'hybrid', consent: true } : {}),
      });
      if (!host.isConnected || n !== serial) return;
      if (hybrid) {
        const details = res.semantic;
        if (res.mode === 'hybrid') {
          status.textContent = `本机 BGE-M3 已比对 ${details.candidates} 段，补充 ${details.related} 段相近原文。${details.limited ? '其余段落仅按关键词检索。' : ''}`;
        } else if (res.fallback === 'empty') {
          status.textContent = '当前范围没有可用原文，未调用模型。';
        } else if (res.fallback === 'changed') {
          status.textContent = '候选原文已移除，未发送搜索词和原文。本次仅显示关键词结果。';
        } else {
          status.textContent = '本机 BGE-M3 暂不可用，本次仅显示关键词结果。请检查 Ollama 和本机权重。';
        }
      }
      hints = res.hints;
      const start = hits.length;
      hits.push(...res.items);
      next = res.next;
      draw(start);
    } catch (e) {
      if (n === serial && host.isConnected) {
        if (!offset) {
          status.textContent = '';
          get('.kb-results').textContent = e.message;
        } else problem(e);
      }
    }
  }
  async function refresh() {
    sources = await api('knowledge');
    if (!host.isConnected) return;
    if (!current()) source = '';
    catalog();
    await run();
  }
  function choose(id) {
    source = id;
    catalog();
    return run();
  }
  input.onchange = async () => {
    if (busy) return;
    const files = Array.from(input.files);
    input.value = '';
    if (!files.length) return;
    busy = true;
    const messages = [];
    const notice = get('.kb-notices');
    try {
      for (const file of files) {
        if (!host.isConnected) break;
        notice.textContent = `正在解析 ${file.name}…`;
        try {
          if (file.size > 5242880) throw Error('单份文档不能超过 5 MiB。');
          const res = await api(
            'knowledge/import?filename=' + encodeURIComponent(file.name),
            'POST',
            file,
          );
          messages.push(
            h`<div>${res.duplicate ? '已在库中' : '已导入'} · ${res.name} · ${res.count} 段</div>`,
          );
        } catch (e) {
          messages.push(h`<div class="warning">${file.name} · ${e.message}</div>`);
        }
      }
      if (!host.isConnected) return;
      source = '';
      search.value = '';
      notice.innerHTML = h`${messages}${button('dismiss', '收起')}`;
      await refresh();
    } catch (e) {
      problem(e);
    } finally {
      busy = false;
    }
  };
  get('.kb-search').onsubmit = (e) => {
    e.preventDefault();
    if (consent.checked && !search.value.trim()) {
      search.setCustomValidity('请先输入搜索词。建报需求不会发送给本机检索模型。');
      search.reportValidity();
      search.setCustomValidity('');
      return;
    }
    run(0, consent.checked);
  };
  search.onsearch = () => {
    if (!search.value && !consent.checked) run();
  };
  get('.kb-filter').oninput = catalog;
  get('.kb-mobile-source select').onchange = (e) => choose(e.target.value);
  let selection = null;
  host.onpointerdown = (e) => {
    const b = e.target.closest('[data-kb=add]'),
      s = window.getSelection();
    selection = null;
    if (b && s && !s.isCollapsed) {
      const p = $('.kb-original', b.closest('article'));
      if (p.contains(s.anchorNode) && p.contains(s.focusNode)) selection = s.toString().trim();
    }
  };
  host.onclick = async (e) => {
    const b = e.target.closest('[data-kb]');
    if (!b || b.disabled) return;
    const { kb, id } = b.dataset;
    try {
      if (kb === 'source') return await choose(id);
      if (kb === 'import') return input.click();
      if (kb === 'dismiss') return get('.kb-notices').replaceChildren();
      if (kb === 'expand') {
        expanded = !expanded;
        notes();
        get('.kb-toggle').focus({ preventScroll: true });
        return;
      }
      if (kb === 'reset' || kb === 'suggest') {
        recommend = kb === 'suggest';
        search.value = '';
        return await choose('');
      }
      if (kb === 'more') {
        b.disabled = true;
        try {
          await run(next);
        } finally {
          b.disabled = false;
        }
        return;
      }
      if (kb === 'delete') {
        if (!confirm(`从知识库移除「${current().name}」及其索引？`)) return;
        await api('knowledge/' + id, 'DELETE');
        for (let i = selected.length - 1; i >= 0; i--)
          if (selected[i].source === id) selected.splice(i, 1);
        await refresh();
        return;
      }
      if (kb === 'context') {
        const target = $('.kb-around', b.closest('article'));
        if (target.childElementCount) {
          target.replaceChildren();
          b.textContent = '查看上下文';
          return;
        }
        const p = item(id);
        const rows = await api('knowledge/context/' + id);
        target.innerHTML = contextView(rows, p);
        b.textContent = '收起上下文';
        return;
      }
      if (kb === 'done') {
        if (update) {
          modal.close();
          update(selected);
        } else {
          transfer = selected.slice();
          location.hash = '#write';
        }
        return;
      }
      if (kb === 'add' || kb === 'remove') {
        const i = position(id);
        if (i >= 0 && (!selection || kb === 'remove')) selected.splice(i, 1);
        else {
          if (i < 0 && selected.length >= 8) throw Error('最多选择 8 段，请先移除一段。');
          const p = item(id),
            text = selection || p.text;
          if (!p.text.includes(text) || p.text.indexOf(text) !== p.text.lastIndexOf(text))
            throw Error('选区无法唯一定位，请扩大选区或选入整段。');
          selected[i >= 0 ? i : selected.length] = { ...p, text, offset: p.text.indexOf(text) };
        }
        selection = null;
        window.getSelection()?.removeAllRanges();
        notes();
      }
    } catch (error) {
      problem(error);
    }
  };
  notes();
  refresh().catch(problem);
}
