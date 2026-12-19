// Only the server holds recovery copies. A newly opened or duplicated page gets a new
// writer id, even when the browser copied sessionStorage from another tab.
import { $, all, h, kinds, modal, dialog, problem, toast, time } from './ui.js';
import { localFetch } from './session.js';

async function request(url, method = 'GET', data) {
  const body = data && JSON.stringify(data);
  const response = await localFetch('/api/recovery/' + url, {
    method,
    body,
    headers: body ? { 'Content-Type': 'application/json' } : {},
    keepalive: Boolean(body && new Blob([body]).size <= 60000),
    signal: AbortSignal.timeout(12000),
  }).catch(() => {
    throw Error('连接中断或超时');
  });
  const result = await response.json().catch(() => null);
  if (!response.ok || !result)
    throw Object.assign(Error(result?.detail || '服务暂时不可用'), { status: response.status });
  return result;
}

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const stamp = (v) => new Date(v).toLocaleTimeString('zh-CN', { hour12: false });
const show = (section) => h`<strong>${section.heading || '未填章节名'}</strong>
  <p class="passage">${section.text ?? section.goal}</p>
  <small>${[...(section.uses || []).map((k) => kinds[k]), ...(section.cites || []).map((k) => '引' + k.slice(1))].join('、')}</small>
  ${(section.comments || []).map((c) => h`<p>${c.resolved ? '已解决' : '批注'} · ${c.message}</p>`)}`;

// Build the merged snapshot from the open editor. Only the checked differences are
// transferred. Section order, additions and removals are one explicit choice.
function differences(current, copy) {
  const result = structuredClone(current),
    key = current.blocks ? 'blocks' : 'sections',
    rows = [];
  const add = (label, a, b, take) => rows.push({ label, a, b, take });
  if (current.title !== copy.title)
    add('报告标题', current.title, copy.title, () => (result.title = copy.title));
  if (!same(current.layout, copy.layout)) {
    const format = (layout) => layout ? h`<p>${layout.summary}</p><pre>${JSON.stringify(layout, null, 2)}</pre>` : '基础版式';
    add('版式与摘要', format(current.layout), format(copy.layout), () => (result.layout = copy.layout));
  }
  const find = (value, k) => value[key].find((s) => s.key === k);
  const keys = (value) => value[key].map((s) => s.key);
  if (!same(keys(current), keys(copy))) {
    const order = (a, b) => h`<ol>${a[key].map((s) => h`<li>${find(b, s.key) ? s.heading : show(s)}</li>`)}</ol>`;
    add('章节增删与顺序', order(current, copy), order(copy, current), () => {
      result[key] = copy[key].map((s) => find(current, s.key) || s);
    });
  }
  for (const item of current[key]) {
    const other = find(copy, item.key);
    if (other && !same(item, other))
      add(item.heading || '未填章节名', show(item), show(other), () => {
        result[key][result[key].findIndex((s) => s.key === item.key)] = other;
      });
  }
  return { result, rows };
}

export function watchRecovery({ kind, id, base, read, apply, sources = [] }) {
  const url = kind + '/' + encodeURIComponent(id),
    tab = crypto.randomUUID(),
    path = (item) => `${url}/${item.base}/${item.tab}`,
    remove = (item) => request(`${path(item)}?through=${item.seq}`, 'DELETE'),
    used = [...sources],
    notice = document.createElement('small'),
    copies = document.createElement('button'),
    retry = document.createElement('button');
  let seq = 0, edits = 0, acknowledged = 0, grant, timer, deadline, stopped = false, loading;
  notice.id = 'recovery-state';
  notice.setAttribute('role', 'status');
  copies.id = 'recovery-copies';
  retry.textContent = '重试暂存';
  for (const b of [retry, copies]) {
    b.type = 'button';
    b.className = 'compact bare';
    b.hidden = true;
  }
  function mount() {
    $(kind === 'report' ? '#saved' : '#outline-state')?.after(notice, copies, retry);
  }
  function status(message, failed = false) {
    notice.textContent = message;
    notice.classList.toggle('unsaved', failed);
    retry.hidden = !failed;
    if (failed) retry.textContent = edits > acknowledged ? '重试暂存' : '重新检查';
  }
  async function list() {
    const result = await request(url);
    if (result.version !== base) throw Object.assign(Error('已有新版本，请保留本页并另开最新版。'), { status: 409 });
    grant ??= result.grant;
    if (grant !== result.grant) throw Object.assign(Error('权限已变化，请重新打开。'), { status: 403 });
    const items = result.items.filter((item) => item.tab !== tab);
    copies.hidden = !items.length;
    copies.textContent = `查看 ${items.length} 份暂存`;
    return items;
  }
  function check() {
    loading = list().then(() => {
      if (!edits) status('');
    }).catch((e) => {
      if (!edits) status(`未能检查暂存 · ${e.message}`, true);
    });
  }
  function cancel() {
    clearTimeout(timer);
    clearTimeout(deadline);
    deadline = null;
  }
  async function flush() {
    cancel();
    if (edits <= acknowledged) return;
    const draft = read(), revision = edits, order = ++seq;
    status('正在暂存…');
    try {
      if (grant === undefined) {
        await loading;
        if (grant === undefined) await list();
      }
      const result = await request(path({ base, tab }), 'PUT', { seq: order, grant, draft });
      if (stopped || order !== seq || edits !== revision) return;
      acknowledged = revision;
      status(`已暂存 · ${stamp(result.updated)}`);
    } catch (e) {
      if (stopped || order !== seq || edits !== revision) return;
      status(`暂存失败 · ${e.message}`, true);
      if (!e.status || e.status >= 500) timer = setTimeout(flush, 10000);
    }
  }
  function changed() {
    if (stopped) return;
    edits++;
    status('等待暂存');
    clearTimeout(timer);
    timer = setTimeout(flush, 800);
    deadline ??= setTimeout(flush, 5000);
  }
  const resume = () => edits > acknowledged ? flush() : check();
  const hide = (event) => {
    if (timer && (document.hidden || event.type === 'pagehide')) flush();
  };
  function stop(flushPending = true) {
    if (flushPending && timer) flush();
    stopped = true;
    cancel();
    window.removeEventListener('online', resume);
    window.removeEventListener('pagehide', hide);
    document.removeEventListener('visibilitychange', hide);
    for (const el of [copies, retry, notice]) el.remove();
  }
  function references() {
    return seq ? [...used, { tab, base, seq }] : [...used];
  }
  async function saved() {
    stop(false);
    // The official save advanced the version, so late PUTs against the old base fail.
    // Never delete another writer's more recent copy.
    const results = await Promise.allSettled(references().map(remove));
    if (results.some((r) => r.status === 'rejected')) toast('已正式保存。部分暂存未清理，请稍后核对。');
  }

  async function detail(item) {
    const data = await request(path(item));
    if (data.version !== base || data.grant !== grant) throw Error('版本或权限已变化，请重新打开最新版。');
    if (data.seq !== item.seq) throw Error('原标签页已更新暂存，请重新打开暂存列表。');
    return data.draft;
  }
  function restore(item, value) {
    modal.close();
    used.push(item);
    apply(value);
    toast('内容已放回本页，请核对后手动保存。');
  }
  function bind(node, action) {
    node.onclick = async () => {
      node.disabled = true;
      try {
        await action();
      } catch (e) {
        if (!stopped && node.isConnected) problem(e);
      } finally {
        node.disabled = false;
      }
    };
  }
  function compare(item, draft) {
    const { result, rows } = differences(read(), draft);
    dialog('查看差异', h`<p>本页基于 v${base}，暂存基于 v${item.base}。${rows.length ? '只合并勾选的内容，其余保留本页。' : '内容相同。'}</p>
      ${rows.map((row, i) => h`<fieldset class="merge"><legend>${row.label}</legend>
        <div><small>本页</small><div class="passage">${row.a}</div></div>
        <label class="recovery-choice"><span><input type="checkbox" data-take="${i}">采用暂存</span><div class="passage">${row.b}</div></label></fieldset>`)}
      ${rows.length ? h`<button type="button" id="recovery-merge" class="primary">合并选中内容到本页</button>` : ''}`, true);
    const merge = $('#recovery-merge');
    if (merge) bind(merge, async () => {
      const chosen = all('[data-take]:checked', modal);
      if (!chosen.length) throw Error('请先勾选要采用的暂存内容。');
      await detail(item);
      if (stopped || !merge.isConnected || !modal.open) return;
      for (const input of chosen) rows[Number(input.dataset.take)].take();
      restore(item, result);
    });
  }
  bind(copies, async () => {
    const items = await list();
    if (stopped) return;
    if (!items.length) return toast('暂存已清理。');
    dialog('我的暂存', h`<p>当前基准为 v${base}。恢复只修改本页，手动保存后才会生效。</p>
      ${items.map((item, i) => h`<section data-copy="${i}"><strong>${time(item.updated)} · 基于 v${item.base}</strong>
        ${item.base !== base ? h`<p>已有新版本，请先查看差异再合并。</p>` : edits ? h`<p>本页有修改，请先比较。</p>` : ''}
        <div class="actions">${item.base === base && !edits ? h`<button type="button" class="primary" data-restore>恢复</button>` : ''}
          <button type="button" data-diff>查看差异</button><button type="button" data-drop>放弃</button></div></section>`)}`);
    for (const row of all('[data-copy]', modal)) {
      const item = items[Number(row.dataset.copy)];
      for (const button of all('[data-restore],[data-diff]', row)) bind(button, async () => {
        const draft = await detail(item);
        if (stopped || !row.isConnected || !modal.open) return;
        if (button.hasAttribute('data-restore') && !edits && item.base === base) restore(item, draft);
        else compare(item, draft);
      });
      bind($('[data-drop]', row), async () => {
        if (!confirm('放弃这份暂存？此操作无法撤销。')) return;
        await remove(item);
        if (stopped || !row.isConnected) return;
        row.remove();
        if (!$('[data-copy]', modal)) modal.close();
        await list();
      });
    }
  });
  retry.onclick = resume;
  window.addEventListener('online', resume);
  window.addEventListener('pagehide', hide);
  document.addEventListener('visibilitychange', hide);
  mount();
  check();
  return { changed, mount, stop, saved, references };
}
