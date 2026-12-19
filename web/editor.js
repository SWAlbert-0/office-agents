import {
  h,
  $,
  all,
  icon,
  btn,
  action,
  badge,
  kinds,
  period,
  time,
  page,
  modal,
  api,
  dialog,
  toast,
  problem,
  heading,
  table,
  evidence,
} from './ui.js';
import { activityPanel } from './activity.js';
import { renderMarkdown } from './markdown.js';
import { design, designName } from './publication.js';
import { sideProof } from './sideproof.js';
import { peopleDialog, reviewPanel, decisionDialog, historyList } from './team.js';
import { excerptList, showContext } from './knowledge.js';
import { saveTemplate, previewSource } from './compose.js';
import {
  toolbar,
  mountRich,
  bindTools,
  resetRich,
  focusRich,
  selection,
  locateComment,
  highlight,
  replaceText,
  showTarget,
} from './richtext.js';

import { watchRecovery } from './recovery.js';

let target, pending, baseline, recovery, comparisonPane;
function closeComparison() {
  const view = comparisonPane?.stop();
  comparisonPane = null;
  return view;
}
function compare(view) {
  comparisonPane = sideProof(
    doc,
    () => (changed && !locked() ? payload() : null),
    () => active,
    () => { if ($('#document-title')) fit($('#document-title')); },
    view,
  );
}
const snapshot = (value) =>
  JSON.parse(
    JSON.stringify({
      title: value.title,
      blocks: value.blocks.map(persisted),
      layout: value.layout || null,
    }),
  );
const notes = () => doc.blocks.flatMap((b) => (b.comments || []).map((note) => ({ b, note })));
const remaining = () => notes().filter(({ note }) => !note.resolved).length;
const persisted = ({ key, heading, text, comments = [], cites = [] }) => ({
  key,
  heading,
  text,
  comments,
  ...(cites.length ? { cites } : {}),
});

let doc,
  active,
  tab,
  job,
  activity,
  refresh,
  changed = false,
  saving = false;
const current = () => doc.blocks.find((b) => b.key === active);
function citationLinks(keys = []) {
  return h`${keys.map((k) => {
    const p = doc.citations[k];
    if (!p.id) return excerptList(doc.citations, [k]);
    return h`<button type="button" class="kb-citation" data-action="openQuote" data-id="${k}" title="核对原文及上下文"><b>引${k.slice(1)}</b><span class="kb-source">${p.name}</span><small>${p.locator}</small>${icon('search')}</button>`;
  })}`;
}
const locked = () => (doc.team ? !doc.team.editable : doc.status === 'final');
const owner = () => !doc.team || doc.team.role === 'owner';
function teamBar() {
  const t = doc.team;
  return h`${t.editable ? btn('save', '保存版本', 'save') : owner() && doc.status === 'final' ? btn('unlock', '新建修订', 'edit') : ''}${owner() ? btn('share', '协作', 'flow') : ''}${t.editable ? btn('preview', '预览', 'doc') : ''}${btn('export', '导出', 'download')}${owner() && t.editable ? btn('sendReview', t.result === 'return' ? '再次送审' : '提交审核', 'check', 'primary') : btn('tab', t.role === 'reviewer' && doc.status === 'review' ? '审核栏' : '审核记录', 'check', t.role === 'reviewer' ? 'jump-review' : '', 'checks')}`;
}
const url = () => `reports/${doc.id}`;
const body = (status = doc.status) => ({
  title: doc.title,
  blocks: doc.blocks,
  ...(owner() ? { layout: doc.layout || null } : {}),
  version: doc.version,
  status,
});
export const dirty = () => changed;
export function releaseEditor() {
  closeComparison();
  recovery?.stop();
  recovery = null;
  resetRich();
  target = pending = null;
  stopActivity();
  changed = false;
  doc = null;
  job = null;
  saving = false;
}
function watchDocument(sources) {
  if (locked()) return;
  recovery = watchRecovery({
    kind: 'report', id: doc.id, base: doc.version, sources,
    read: () => snapshot(doc),
    apply(value) {
      target = pending = null;
      doc.title = value.title;
      doc.blocks = value.blocks;
      if (owner()) doc.layout = value.layout;
      active = current()?.key || doc.blocks[0].key;
      mark();
      draw();
    },
  });
}
export function editor(value, task, update, sources) {
  doc = value;
  baseline = snapshot(doc);
  refresh = update;
  active = doc.blocks[0].key;
  if (!owner()) task = null;
  tab = task
    ? 'assist'
    : locked() || doc.status === 'review' || doc.team?.result === 'return'
      ? 'checks'
      : 'basis';
  draw();
  watchDocument(sources);
  if (task) poll(task);
}
function mark() {
  changed = true;
  recovery?.changed();
  comparisonPane?.changed();
  $('#saved').textContent = '未保存';
  $('#saved').classList.add('unsaved');
}
function fit(text) {
  text.style.height = 'auto';
  text.style.height = text.scrollHeight + 3 + 'px';
}
function draw() {
  const view = closeComparison();
  resetRich();
  if (doc.team) {
    const title = locked()
      ? `${doc.status === 'review' ? '审核报告' : '报告定稿'} · v${doc.version}（只读）`
      : '报告编辑';
    $('#crumb strong').textContent = title;
    document.title = title + ' · 协作笺';
  }
  page.innerHTML = h`<div class="editbar"><div class="actions">${badge(doc.status)}<strong>v${doc.version}</strong><small id="saved" class="${changed ? 'unsaved' : ''}">${changed ? '未保存' : time(doc.updated) + ' 已保存'}</small></div><div class="actions">${doc.team ? teamBar() : h`${!locked() ? btn('save', '保存版本', 'save') : btn('unlock', '新建修订', 'edit')}${btn('preview', '预览', 'doc')}${!locked() ? btn('review', doc.status === 'review' ? '确认定稿' : '提交审核', 'check') : ''}${btn('export', '导出', 'download', 'primary')}`}</div></div>
 <div class="editor-grid"><aside class="outline-panel">${heading('文档大纲', h`<small>${doc.blocks.length} 节</small>`)}<div id="jump">${doc.blocks.map((b, i) => h`<button data-action="jump" data-id="${b.key}"><small>${String(i + 1).padStart(2, '0')}</small><span>${b.heading}</span></button>`)}</div>
 ${!locked() ? btn('extend', '添加章节', 'plus', 'bare') : ''}<hr>${doc.source_task && !Object.keys(doc.evidence).length ? (doc.citations ? action('#write/' + doc.source_task, '查看建报过程', 'flow', 'bare') : action('./quick.html?task=' + doc.source_task, '查看原汇报', 'link', 'bare')) : owner() ? btn('reuse', '存为模板', 'grid', 'bare') : h`<small>${doc.team.role === 'editor' ? '协作编辑' : '指定审核人'} · ${doc.team.author} 的报告</small>`}${doc.team?.activity ? btn('activity', '操作记录', 'clock', 'bare') : ''}${doc.schedule ? action('#cycles/' + doc.schedule, '查看周期计划', 'clock', 'bare') : ''}<hr><small>${doc.department}<br>${period(doc.period)}</small></aside>
 <div class="canvas"><div class="proof-info"><span>${!doc.layout && owner() && !locked() ? '为 Word 和 PDF 添加封面、摘要与业务图表' : designName(doc.layout)}</span>
   ${owner() && !locked() ? btn('design', '报告排版', 'grid', 'compact') : ''}${doc.layout ? btn('proof', '分页预览', 'doc', 'compact') : ''}
   <button type="button" class="compact" id="sideproof-toggle" data-action="compareProof" aria-expanded="false">${icon('doc')}<span>成品对照</span></button>
   ${doc.layout?.summary && !locked() ? h`<details><summary>查看摘要</summary><p>${doc.layout.summary}</p></details>` : ''}</div>${locked() ? '' : toolbar()}
 <article class="paper" id="paper">${
   locked()
     ? ''
     : h`<textarea id="document-title" rows="1" aria-label="报告标题" maxlength="120">${doc.title}</textarea><div class="byline">${doc.department}　 /　${period(doc.period)}${Object.values(doc.evidence).some((e) => e.sample) ? '　 /　含示例资料' : ''}</div>${doc.blocks.map(
         (b, i) => {
           const e = doc.evidence[b.key];
           return h`<section class="doc-block" data-key="${b.key}"><div class="block-heading"><span>${String(i + 1).padStart(2, '0')}</span><input maxlength="60" aria-label="章节名 ${i + 1}" value="${b.heading}"></div>${e ? h`<div class="fixed-facts"><p>${e.headline}</p>${table(e.headers, e.table)}<p>${e.insight}</p>${e.comparison ? h`<p>${e.comparison}</p>` : ''}${btn('cite', e.name, 'link', 'bare source-tag', b.key)}</div>` : ''}<div class="prose" role="textbox" aria-multiline="true" contenteditable="true" aria-label="第 ${i + 1} 节正文" data-placeholder="${e ? '补充分析或说明…' : '在这里撰写正文…'}"></div><div class="section-quotes">${citationLinks(b.cites)}</div></section>`;
         },
       )}`
 }</article>${locked() ? '' : h`<div class="section-tools"><small id="compose-count"></small>${btn('earlier', '上移本节', 'up', 'square')}${btn('later', '下移本节', 'down', 'square')}${btn('cut', '删除本节', 'close', 'square')}</div>`}</div>
 <aside class="inspector"><div class="tabs">${[
   ['basis', '依据'],
   ['comments', '批注'],
   ['assist', '改写'],
   ['checks', '审核'],
   ['history', '版本'],
 ]
   .filter(
     ([k]) =>
       owner() || (k !== 'assist' && (doc.team.role !== 'reviewer' || ['basis', 'checks'].includes(k))),
   )
   .map(([k, v]) => btn('tab', v, null, '', k))}</div><div id="details"></div></aside></div>`;
  if (!owner() && !locked()) $('[data-action="ai"]').hidden = true;
  if (locked()) {
    renderMarkdown($('#paper'), doc.markdown);
    if (doc.citations && owner())
      for (const p of all('#paper p')) {
        const n = p.textContent.match(/^〔引([1-8])〕/)?.[1];
        if (n && doc.citations['q' + n])
          p.insertAdjacentHTML(
            'beforeend',
            btn('openQuote', '核对上下文', 'search', 'compact bare', 'q' + n),
          );
      }
    all('#paper h2')
      .slice(0, doc.blocks.length)
      .forEach((el, i) => (el.dataset.key = doc.blocks[i].key));
  } else {
    const t = $('#document-title');
    t.oninput = () => {
      doc.title = t.value;
      mark();
      fit(t);
    };
    all('.doc-block').forEach((section, i) => {
      const block = doc.blocks[i],
        name = $('input', section),
        text = $('.prose', section);
      section.addEventListener('focusin', () => activate(block.key));
      name.oninput = () => {
        block.heading = name.value;
        all('#jump button span')[i].textContent = name.value;
        mark();
      };
      mountRich(text, block, () => {
        mark();
        if (target?.key === block.key) target.stale = true;
        if (tab === 'comments' || tab === 'assist') panel();
      });
    });
    fit(t);
  }
  activate(active, true);
  if (!locked()) bindTools();
  recovery?.mount();
  panel();
  if (view) compare(view);
}
window.addEventListener('resize', () => {
  if (doc && !locked()) all('#paper textarea').forEach(fit);
});
function activate(key, force = false) {
  if (!force && active === key) return;
  if (target?.key !== key) target = null;
  active = key;
  comparisonPane?.focus();
  for (const el of all('#jump button,.doc-block'))
    el.classList.toggle('selected', (el.dataset.id || el.dataset.key) === key);
  if (!locked()) {
    $('[data-action="cut"]').disabled = Boolean(doc.evidence[key]) || doc.blocks.length === 1;
    $('[data-action="earlier"]').disabled = doc.blocks[0].key === key;
    $('[data-action="later"]').disabled = doc.blocks.at(-1).key === key;
  }
  if (!force && (tab === 'basis' || (tab === 'assist' && !job))) panel();
}
function jump(key) {
  activate(key);
  const section = all('#paper [data-key]').find((el) => el.dataset.key === key);
  section?.scrollIntoView({ block: 'center' });
  if (!locked()) focusRich(key);
}
function openTab(key) {
  closeComparison();
  tab = key;
  panel();
  if (matchMedia('(max-width: 960px)').matches) $('.inspector').scrollIntoView({ block: 'start' });
}
const warnings = (checks) =>
  checks.length
    ? checks.map(
        (c) =>
          h`<div class="warning"><strong>${doc.blocks.find((b) => b.key === c.key)?.heading} · ${c.blocking ? '定稿前须处理' : '提醒'}</strong><p>${c.message}</p>${btn('jump', '定位正文', 'right', 'bare', c.key)}</div>`,
      )
    : h`<p class="positive">未发现空白章节或规则命中的疑点。</p>`;
// Surrounding words are shown locally, never copied to the request or the confirmation dialog.
function inContext(text, anchor, selectionText) {
  if (!anchor || !text) return selectionText;
  const points = Array.from(text),
    after = anchor.start + Array.from(anchor.quote).length;
  const left = points.slice(0, anchor.start).join('').split('\n').at(-1).replaceAll('**', '');
  const right = points.slice(after).join('').split('\n')[0].replaceAll('**', '');
  const before = Array.from(left),
    following = Array.from(right);
  return h`${before.length > 36 ? '…' : ''}${before.slice(-36).join('')}${selectionText}${following.slice(0, 36).join('')}${following.length > 36 ? '…' : ''}`;
}
function applicable() {
  return (
    job &&
    !locked() &&
    job.doc_id === doc.id &&
    doc.version === job.base &&
    doc.blocks.some((b) => b.key === job.section && b.text === job.baseText)
  );
}
function panel() {
  const out = $('#details');
  if (!out) return;
  if (tab === 'assist' && applicable()) showTarget(job.section, job.selection);
  else if (tab === 'assist' && target && !target.stale) showTarget(active, target.selection);
  else showTarget();
  all('.tabs button').forEach((b) => b.classList.toggle('selected', tab === b.dataset.id));
  const b = current();
  const noteLabel = $('[data-action="tab"][data-id="comments"] span');
  if (noteLabel) noteLabel.textContent = remaining() ? `批注 ${remaining()}` : '批注';
  if (tab === 'comments') {
    const entries = notes();
    out.innerHTML = h`${heading(`待处理 ${remaining()} 条`, locked() ? '' : btn('sectionNote', '批注本节', 'plus', 'bare'))}
      <p>批注随版本保存，导出和改写时均会排除。</p>
      ${
        entries.length
          ? entries.map(
              ({ b, note }, i) => h`<section class="review-note ${note.resolved ? 'done' : ''}">
        <div class="row"><strong>${String(doc.blocks.indexOf(b) + 1).padStart(2, '0')}　${b.heading}</strong><small>${note.resolved ? '已解决' : note.detached ? '原文已改' : '待处理'}</small></div>
        ${note.anchor || note.detached ? h`<blockquote>${note.anchor ? inContext(b.text, note.anchor, h`<mark>${note.anchor.quote}</mark>`) : note.detached}</blockquote>` : ''}
        <p>${note.message}</p><div class="actions">${btn('locateNote', note.anchor && !locked() ? '定位原文' : '查看章节', 'link', 'bare', i)}${locked() ? '' : btn('resolveNote', note.resolved ? '重新打开' : '解决', note.resolved ? 'edit' : 'ok', 'compact', i)}</div>
      </section>`,
            )
          : h`<p class="passage">${locked() ? '这一版没有批注。' : '选中正文，点击工具栏的「批注」即可标记具体文字。'}</p>`
      }`;
  } else if (tab === 'basis') {
    const e = doc.evidence[active];
    const list = e ? [e] : Object.values(doc.evidence);
    const refs = b.cites || [];
    out.innerHTML =
      list.length || doc.citations
        ? h`${doc.source_task ? action('#write/' + doc.source_task, '查看建报过程与大纲', 'flow', 'bare') : ''}${doc.citations ? h`<h3>本节原文 · ${refs.length} 段</h3><small>导出含所引原文、文件名及定位。上下文仅在本机显示。</small>${!locked() ? btn('chooseCitations', '调整本节引用', 'link', 'compact') : ''}${excerptList(doc.citations, refs, owner())}` : ''}${list.length ? h`<small>生成时的统计快照 · ${list.length} 份资料</small>` : ''}${list.map((item) => h`${evidence(item)}${owner() ? btn('inspectRows', '查看本期原始记录', 'sheet', 'bare', item.key || item.kind) : ''}`)}`
        : !owner()
          ? h`<p>本次仅共享报告，原始资料由作者保管。</p>`
          : h`<p>此报告是示例汇报的文字副本。原始核算记录保留在生成任务中。</p>${action('./quick.html?task=' + doc.source_task, '打开原汇报', 'link')}`;
  } else if (tab === 'history')
    out.innerHTML = h`<p>查看、对比或恢复之前的内容，旧版本始终保留。</p>${doc.history.map((v) => h`<button class="version" data-action="version" data-id="${v.version}"><strong>v${v.version}</strong>${badge(v.status)}<small>${time(v.updated)}</small></button>`)}`;
  else if (tab === 'checks')
    out.innerHTML = h`${reviewPanel(doc)}${heading('本地检查', btn('checkNow', '重新检查', 'check', 'bare'))}<p>${changed ? '正文有修改，以下为上次检查结果。' : '检查空节、引文编号、正文数字和部分矛盾表述。请人工核对其他结论。'}</p>${warnings(doc.checks)}${doc.status === 'review' && !doc.team ? btn('returnDraft', '退回草稿', 'edit') : ''}${doc.status === 'review' && doc.team?.role === 'reviewer' ? h`<div class="actions verdict">${btn('decide', '退回修改', null, 'compact', 'return')}${btn('decide', '通过并定稿', 'ok', 'primary compact', 'approve')}</div>` : ''}`;
  else if (job) {
    out.innerHTML = jobPanel();
    if (activity) out.append(activity.element);
  }
  else if (locked()) out.innerHTML = h`<p>当前版本已定稿。新建修订后可以提交改写要求。</p>`;
  else
    out.innerHTML = h`${heading(target ? '选区改写' : '分节改写', icon('spark'))}${target ? h`<blockquote class="excerpt">${target.selection.quote}</blockquote>${target.stale ? h`<p class="warning">原文有改动，请重新选中要改写的文字。</p>` : ''}${btn('whole', '切换到整节改写', null, 'bare')}` : h`<p>改写本节全部补充文字。只想改一句时，选中文字并点工具栏的「选区改写」。统计段落始终保留。</p>`}<label>当前章节<select id="section-choice">${doc.blocks.map((x) => h`<option value="${x.key}" ${x.key === b.key ? 'selected' : ''}>${x.heading}</option>`)}</select></label><label>改写要求<textarea id="instruction" rows="4" maxlength="700" placeholder="例如，提炼主要差异，补充可执行的跟进措施。">${b.instruction || ''}</textarea></label>${changed ? btn('saveForAI', '保存后查看发送内容', 'save', 'primary') : btn('confirmAI', '查看发送内容', 'spark', 'primary')}<p>五个角色共同提出建议，由你决定是否采用。需要 OpenClaw 网关。</p>`;
  if (tab === 'basis' && doc.team?.role === 'reviewer')
    out.insertAdjacentHTML('beforeend', btn('tab', '返回审核栏', 'check', 'compact', 'checks'));
  if ($('#section-choice')) {
    $('#section-choice').onchange = (e) => jump(e.target.value);
    $('#instruction').oninput = (e) => (b.instruction = e.target.value);
  }
}
// Bound the comparison work even for the longest allowed paragraphs.
function comparison(before, after) {
  const a = Array.from(before || ''),
    b = Array.from(after || '');
  let start = 0,
    end = 0;
  while (start < Math.min(a.length, b.length) && a[start] === b[start]) start++;
  while (end < Math.min(a.length, b.length) - start && a.at(-1 - end) === b.at(-1 - end)) end++;
  const prefix = a.slice(0, start).join(''),
    suffix = a.slice(a.length - end).join('');
  const removed = a.slice(start, a.length - end).join(''),
    added = b.slice(start, b.length - end).join('');
  return {
    before: before ? h`${prefix}${removed ? h`<del>${removed}</del>` : ''}${suffix}` : '未填写',
    after: h`${prefix}${added ? h`<ins>${added}</ins>` : ''}${suffix}`,
  };
}
function jobPanel() {
  if (job.unavailable)
    return h`<p class="warning">${job.unavailable} 查询失败不会重发改写请求。</p>${btn('poll', '重新查询', 'clock', '', job.id)}${btn('dismiss', '返回')}`;
  if (job.status === 'failed') {
    const resume = job.continued_as
      ? btn('viewContinuation', '查看后续任务', 'clock')
      : job.saved_steps && owner() && !locked() && !changed && job.base === doc.version
        ? btn('resumeAssist', `继续改写 · 复用 ${job.saved_steps} 个步骤`, 'spark', 'primary')
        : '';
    return h`${heading(job.selection ? '选区改写' : '分节改写', badge(job.status))}<p class="warning">${job.error}</p>${job.rejection ? h`<p>${job.rejection}</p>` : ''}${resume}${btn('dismiss', '返回编辑')}`;
  }
  const diff = comparison(job.before, job.markdown);
  return h`${heading(job.selection ? '选区改写' : '分节改写', badge(job.status))}${job.status === 'completed' ? h`<div class="row rewrite-context"><small>原文 · v${job.base} · ${job.heading}</small>${job.selection && applicable() ? btn('locateTarget', '定位选区', 'link', 'bare') : ''}</div><p class="passage">${inContext(job.baseText, job.selection, diff.before)}</p><small>建议内容</small><p class="passage proposal">${inContext(job.baseText, job.selection, diff.after)}</p>${applicable() ? btn('adopt', '采用到草稿', 'ok', 'primary') : h`<p class="warning">文档已定稿或内容有变化，该建议仅供对照。</p>`}${btn('dismiss', '保留原文')}` : job.error ? h`<p class="warning">${job.error}</p>${btn('dismiss', '返回编辑')}` : h`<small>可离开页面，稍后从智能体协作查看结果。</small>`}`;
}
function stopActivity() {
  activity?.stop();
  activity = null;
}
async function poll(id, fromActivity = false) {
  const original = doc;
  if (!fromActivity) stopActivity();
  try {
    const result = await api('tasks/' + encodeURIComponent(id));
    if (original !== doc) return;
    if (result.doc_id !== doc.id || result.scenario !== 'studio') throw Error('任务与当前文档不匹配。');
    if (result.status === 'completed') {
      const base = await api(url() + '?version=' + result.base);
      if (original !== doc) return;
      const block = base.blocks.find((b) => b.key === result.section);
      result.baseText = block.text;
      result.heading = block.heading;
      result.before = result.selection?.quote ?? result.baseText;
    }
    job = result;
    if (!activity) {
      activity = activityPanel(id, (packet) => {
        if (original !== doc || job?.id !== id || job.status === packet.status) return;
        if (packet.status === 'running') {
          job.status = packet.status;
          if (tab === 'assist') $('#details .badge').outerHTML = badge(packet.status);
        } else return poll(id, true);
      });
    }
    if (!['running', 'queued'].includes(job.status)) refresh().catch(problem);
  } catch (e) {
    if (original !== doc) return;
    if (fromActivity) throw e;
    job = { id, unavailable: e.message };
  }
  if (tab === 'assist') panel();
}
function addNote(anchor) {
  if (locked()) return;
  const b = current();
  if (b.comments?.length >= 40) throw Error('每节最多添加 40 条批注。');
  dialog(
    anchor ? '批注选中文字' : '批注本节',
    h`<strong>${b.heading}</strong>${anchor ? h`<blockquote class="excerpt">${anchor.quote}</blockquote>` : ''}<label>批注内容<textarea id="note-text" rows="4" maxlength="1000" placeholder="写下需要补充或确认的事项…"></textarea></label><p>仅保存在本机报告版本中。</p><div class="actions end">${btn('close', '取消')}<button id="add-note" class="primary">添加批注</button></div>`,
  );
  $('#note-text').focus();
  $('#add-note').onclick = () => {
    const message = $('#note-text').value.trim();
    if (!message) return problem(Error('请填写批注内容。'));
    (b.comments ||= []).push({
      id: crypto.randomUUID(),
      message,
      resolved: false,
      anchor,
      detached: '',
    });
    modal.close();
    mark();
    highlight();
    openTab('comments');
    $('#details .review-note:last-child')?.scrollIntoView({ block: 'nearest' });
  };
}
function beginAssist() {
  if (!locked() && !job) {
    const range = selection();
    target = range ? { key: active, selection: range } : null;
  }
  openTab('assist');
}
function spliceQuote(text, range, replacement) {
  if (!range) return replacement;
  const points = Array.from(text);
  const end = range.start + Array.from(range.quote).length;
  if (points.slice(range.start, end).join('') !== range.quote)
    throw Error('选中文字已变化，请重新选择。');
  return points.slice(0, range.start).join('') + replacement + points.slice(end).join('');
}
function reorder(offset) {
  const i = doc.blocks.indexOf(current());
  if (offset && (i + offset < 0 || i + offset >= doc.blocks.length)) return;
  if (!offset && (doc.evidence[active] || doc.blocks.length === 1 || !confirm('从当前草稿移除这一节？')))
    return;
  const [b] = doc.blocks.splice(i, 1);
  if (offset) doc.blocks.splice(i + offset, 0, b);
  else {
    if (doc.layout) doc.layout.breaks = doc.layout.breaks.filter((k) => k !== active);
    active = doc.blocks[0].key;
  }
  mark();
  draw();
  jump(active);
}
function validate() {
  if (!doc.title.trim() || doc.blocks.some((b) => !b.heading.trim()))
    throw Error('请填写报告标题与每个章节名。');
}
function payload(status) {
  validate();
  const data = body(status);
  const oversized = data.blocks.find((b) => Array.from(b.text).length > 6000);
  if (oversized) throw Error(`「${oversized.heading}」超过 6000 字，请拆分为多个章节。`);
  data.blocks = data.blocks.map(persisted);
  return data;
}
async function save(status, restore) {
  if (saving) throw Error('正在保存版本，请稍候。');
  const data = restore
    ? {
        title: restore.title,
        blocks: restore.blocks,
        version: doc.version,
        status: 'draft',
        ...(owner() ? { layout_from: restore.version } : {}),
      }
    : payload(status);
  const original = doc, drafts = recovery;
  saving = true;
  page.inert = true;
  try {
    const updated = await api(url(), 'PUT', data);
    if (updated.status === 'draft' || (updated.status === 'review' && original.status === 'review'))
      await drafts?.saved();
    else drafts?.stop(false);
    if (doc !== original) return;
    recovery = null;
    stopActivity();
    job = null;
    if (!restore)
      for (const block of updated.blocks)
        block.instruction = original.blocks.find((b) => b.key === block.key)?.instruction;
    doc = updated;
    baseline = snapshot(doc);
    changed = false;
    active = current()?.key || doc.blocks[0].key;
    if (restore || status !== original.status) target = null;
    if (restore || status !== original.status || (tab === 'assist' && !target))
      tab = status === 'draft' ? 'basis' : 'checks';
    history.replaceState(null, '', '#edit/' + doc.id);
    modal.close();
    draw();
    watchDocument();
    $('#saved').setAttribute('role', 'status');
    $('#saved').textContent = `已保存 · ${time(doc.updated)}`;
    refresh().catch(problem);
    return true;
  } catch (error) {
    if (doc !== original || restore || !changed || error.status !== 409) throw error;
    const latest = await api(url());
    if (doc === original) reconcile(latest);
    return false;
  } finally {
    page.inert = false;
    saving = false;
  }
}
function reconcile(latest) {
  const mine = snapshot(doc),
    theirs = snapshot(latest);
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  const keys = (v) => v.blocks.map((b) => b.key);
  const canMerge =
    (latest.team ? latest.team.editable : latest.status === 'draft' && doc.status === 'draft') &&
    same(keys(mine), keys(baseline)) && same(keys(theirs), keys(baseline));
  const fields = [
    { name: '标题', base: baseline.title, local: mine.title, remote: theirs.title },
    { name: '版式与分析', base: baseline.layout, local: mine.layout, remote: theirs.layout },
    ...mine.blocks.map((b, i) => ({
      name: b.heading,
      base: baseline.blocks[i],
      local: b,
      remote: theirs.blocks[i],
    })),
  ];
  const conflict = (f) => !same(f.local, f.remote) && !same(f.base, f.local) && !same(f.base, f.remote);
  const show = (x) =>
    !x || x.edition
      ? h`${designName(x)}　${x?.summary || ''}`
      : typeof x === 'string'
        ? x
        : h`${x.heading}　${x.text}${(x.cites || []).map((k) => ' 引' + k.slice(1))}${(x.comments || []).map((c) => h`<small>${c.resolved ? '已解决' : '批注'} · ${c.message}</small>`)}`;
  dialog(
    '发现并发修改',
    h`<p>你从 v${doc.version} 开始编辑，当前已保存到 v${latest.version}。你的修改仍在本页。</p>${canMerge ? h`<p>不同章节的修改将自动合并。同一章如有冲突，请选定保留的一整版内容，包括批注和引用。合并后还需要保存。</p>${fields.map((f, i) => (conflict(f) ? h`<fieldset class="merge"><legend>${f.name}</legend>${['local', 'remote'].map((side, j) => h`<label><input type="radio" name="pick${i}" value="${side}">${j ? '最新版本' : '我的修改'}<p>${show(f[side])}</p></label>`)}</fieldset>` : ''))}<button id="merge" class="primary">合并到草稿</button>` : h`<p>状态或章节顺序已变化，无法安全合并。请保留本页，在新窗口查看最新版，手动转移修改。</p><a class="btn" href="#edit/${doc.id}" target="_blank" rel="noopener">另开最新版</a>`}`,
    true,
  );
  if (canMerge)
    $('#merge').onclick = () => {
      const values = fields.map((f, i) =>
        conflict(f)
          ? f[$(`input[name=pick${i}]:checked`)?.value]
          : same(f.local, f.base)
            ? f.remote
            : f.local,
      );
      if (values.includes(undefined)) return problem(Error('请为每个冲突选择保留的内容。'));
      modal.close();
      const sources = recovery?.references();
      releaseEditor();
      editor({ ...latest, title: values[0], layout: values[1], blocks: values.slice(2) }, null, refresh, sources);
      baseline = theirs;
      mark();
      toast('已合并到本页，请核对并保存版本。');
    };
}
async function preview() {
  if (!changed) return doc;
  return api(url() + '/preview', 'POST', payload());
}
const exportsFor = (version) =>
  h`<div class="actions">${[
    ['docx', 'Word'],
    ['pdf', 'PDF'],
    ['md', 'Markdown'],
  ].map(([ext, name]) =>
    action(
      '/api/' + url() + '/export/' + ext + '?version=' + version,
      name,
      'download',
      ext === 'docx' ? 'primary' : '',
    ),
  )}</div>`;
function showExports() {
  dialog(
    '导出报告',
    h`<h3>${doc.title}</h3><p>版本 v${doc.version} · ${time(doc.updated)}。${Object.keys(doc.evidence).length ? '导出包含数据表格和统计口径。' : ''}</p>${doc.citations ? h`<p>以下 ${new Set(doc.blocks.flatMap((b) => b.cites || [])).size} 段原文及文件名、定位和指纹会随报告导出。未引用的段落和上下文不会导出。</p><details><summary>核对将导出的原文</summary>${excerptList(doc.citations, [...new Set(doc.blocks.flatMap((b) => b.cites || []))])}</details>` : ''}${doc.layout ? h`<p>${designName(doc.layout)}。Word 和 PDF 内嵌图像，Markdown 保留图题和数值表。</p>${Object.values(doc.exhibits).map((e) => (e.context ? h`<p>相关记录 · ${e.context.name}　${e.context.locator}</p><p>${e.context.text}</p>` : ''))}` : ''}${exportsFor(doc.version)}`,
  );
}
function versionBlock(b) {
  if (!b) return '章节已移除';
  return h`<p class="passage">${b.text}</p>${excerptList(doc.citations, b.cites || [])}${(b.comments || []).map((c) => h`<blockquote class="excerpt"><small>${c.resolved ? '已解决' : '待处理'} · ${c.anchor?.quote || c.detached || '整节'}</small><br>${c.message}</blockquote>`)}`;
}
async function version(id) {
  const old = await api(url() + '?version=' + id);
  const diff = old.blocks.filter(
    (b, i) =>
      !doc.blocks[i] || JSON.stringify(persisted(b)) !== JSON.stringify(persisted(doc.blocks[i])),
  );
  dialog(
    '版本 v' + id,
    h`${exportsFor(id)}${old.layout ? btn('oldProof', '分页预览', 'doc', 'compact', id) : ''}${JSON.stringify(old.layout || null) !== JSON.stringify(doc.layout || null) ? h`<p>版式或分析已变化。${designName(old.layout)} → ${designName(doc.layout)}</p>` : ''}${Number(id) !== doc.version || changed ? h`<h3>与当前内容对照</h3>${old.title !== doc.title ? h`<p>${old.title} → ${doc.title}</p>` : ''}${diff.map((b) => h`<details><summary>${b.heading}</summary><div class="two"><div><small>过去</small>${versionBlock(b)}</div><div><small>当前</small>${versionBlock(doc.blocks.find((n) => n.key === b.key))}</div></div></details>`)}${doc.blocks.filter((b) => !old.blocks.some((n) => n.key === b.key)).map((b) => h`<p>当前新增 · ${b.heading}</p>`)}${!doc.team || doc.team.editable ? btn('restore', '恢复为新草稿', 'clock') : ''}` : ''}<div id="rendered"></div>`,
    true,
  );
  renderMarkdown($('#rendered'), old.markdown);
  const restore = $('[data-action="restore"]');
  if (restore)
    restore.onclick = () => {
      if (!changed || confirm('恢复版本将放弃当前未保存的修改，确认恢复？'))
        save('draft', old).catch(problem);
    };
}
async function confirmAI(resume = null) {
  if (resume !== job || !job?.saved_steps) resume = null;
  const original = doc;
  const backend = await api('inference');
  if (doc !== original) return;
  if (changed) throw Error('请先保存当前版本，然后查看发送内容。');
  if (resume && (job !== resume || doc.version !== resume.base || locked() || !owner()))
    throw Error('报告或任务已变化，请重新核对要改写的内容。');
  const b = resume ? doc.blocks.find((item) => item.key === resume.section) : current();
  const instruction = resume ? resume.prompt : b.instruction?.trim();
  if (!instruction || !b) throw Error('请填写改写要求。');
  if (!resume && target && (target.stale || target.key !== b.key)) throw Error('原文有改动，请重新选中文字。');
  const range = resume ? resume.selection : target?.selection;
  if (range) spliceQuote(b.text, range, range.quote);
  pending = { version: doc.version, key: b.key, instruction, selection: range, consent: true, resume: resume?.id };
  const scope = range
    ? h`<p>只发送选中文字、改写要求和资料类型。不会发送全文、统计摘要、其他段落或批注。若需加入报告中的统计数据，请切换至分节改写。</p>`
    : h`<details><summary>可供核对的统计摘要和口径</summary>${Object.values(doc.evidence).map((e) => h`<p>${e.headline}${e.insight}${e.comparison || ''}</p><small>${e.metrics.map((m) => m.label + ' ' + m.value + m.unit).join(' · ')}<br>${e.note}</small>`)}</details>`;
  dialog(
    range ? '确认提交选区改写' : '确认提交分节改写',
    h`<p>通过 OpenClaw 发送给配置的模型服务。${backend.label}。${backend.available && backend.provider === 'ollama' ? '本机推理。' : '调用可能计费。'}请检查下列内容中的敏感信息。</p><h3>${doc.title} · v${doc.version}</h3><small>${doc.department} · ${period(doc.period)} · ${b.heading}</small><p class="passage">${range?.quote ?? (b.text || '本节尚无补充正文')}</p><small>${range ? '正文仅发送这段选文。' : '正文包含本节全部补充文字及手写表格。'}不发送批注。</small><strong>改写要求</strong><p>${instruction}</p>${scope}${resume ? h`<p>将另建任务，沿用 ${resume.saved_steps} 个已核验步骤，后续模型调用可能计费。</p>` : ''}<label class="consent"><input type="checkbox" id="consent">我确认发送以上内容，不包含原始表格行。</label>${btn('sendAI', resume ? '确认继续改写' : '提交改写', 'spark', 'primary')}`,
  );
}
async function manageTeam(grant) {
  if (changed && !(await save('draft'))) return;
  if (!grant && doc.checks.some((c) => c.blocking)) {
    openTab('checks');
    throw Error('请先处理审核栏中的空白章节或缺失引用。');
  }
  await peopleDialog(doc, grant);
}
async function teamChange(endpoint, body) {
  if (changed) throw Error('请先保存当前修改。');
  const original = doc;
  const updated = await api(url() + '/' + endpoint, endpoint === 'editors' ? 'PUT' : 'POST', {
    version: doc.version,
    ...body,
  });
  if (doc !== original) return;
  modal.close();
  if (endpoint === 'decision') {
    if (body.action === 'return') {
      location.hash = '#review';
      toast('已退回，作者可在待办中查看修改意见。');
      return;
    }
    const latest = await api(url());
    if (doc !== original) return;
    releaseEditor();
    editor(latest, null, refresh);
  } else {
    releaseEditor();
    editor(updated, null, refresh);
  }
  refresh().catch(problem);
  if (endpoint === 'editors') await peopleDialog(doc, true);
  else if (endpoint === 'submit') toast('已送审，当前版本已锁定。');
}
export const editActions = {
  compareProof: () => {
    if (comparisonPane) closeComparison();
    else compare();
  },
  design: () => {
    if (!owner() || locked()) return;
    const original = doc;
    return design(
      doc,
      payload(),
      (layout, blocks) => {
        if (original !== doc) return;
        doc.layout = layout;
        doc.blocks = blocks;
        mark();
        draw();
      },
      active,
    );
  },
  proof: () => design(doc, changed ? payload() : null, null, active),
  oldProof: async (id) => design(await api(url() + '?version=' + id), null),
  share: () => manageTeam(true),
  sendReview: () => manageTeam(false),
  confirmSubmit: () =>
    teamChange('submit', { reviewer: $('#team-person').value, note: $('#review-note').value }),
  grantEditor: () => teamChange('editors', { member: $('#team-person').value, allow: true }),
  revokeEditor: (id) => teamChange('editors', { member: id, allow: false }),
  activity: () => dialog('操作记录', h`<h3>${doc.title}</h3>${historyList(doc.team)}`),
  decide: (kind) => decisionDialog(doc, kind),
  confirmDecision: (kind) => teamChange('decision', { action: kind, note: $('#review-note').value }),
  openQuote: (key) => showContext(doc.citations[key]),
  chooseCitations: () => {
    const b = current();
    dialog(
      '调整本节引用',
      h`<strong>${b.heading}</strong><p>可选择建报时已确认的摘录。修改后请复核正文中的引文编号，保存版本后生效。</p>${Object.entries(doc.citations).map(([key, p]) => h`<div class="kb-citation"><label><input type="checkbox" value="${key}" ${b.cites?.includes(key) ? 'checked' : ''}>引${key.slice(1)} · ${p.name} · ${p.locator}</label><p>${p.text}</p></div>`)}${btn('applyCitations', '应用到本节', 'check', 'primary', b.key)}`,
      true,
    );
  },
  applyCitations: (key) => {
    if (locked() || key !== active) return;
    const refs = all('.kb-citation input:checked', modal).map((n) => n.value);
    current().cites = refs;
    $('.doc-block.selected .section-quotes').innerHTML = citationLinks(refs);
    modal.close();
    mark();
    panel();
  },
  tab: (key) => (key === 'assist' ? beginAssist() : openTab(key)),
  comment: () => addNote(selection()),
  sectionNote: () => addNote(null),
  locateNote: (i) => {
    const { b, note } = notes()[i];
    jump(b.key);
    if (!locked() && note.anchor) locateComment(b.key, note.anchor);
  },
  resolveNote: (i) => {
    if (locked()) return;
    const { note } = notes()[i];
    note.resolved = !note.resolved;
    mark();
    highlight();
    panel();
  },
  jump: (key) => {
    modal.close();
    jump(key);
  },
  cite: (key) => {
    activate(key);
    openTab('basis');
  },
  inspectRows: (key) => previewSource(doc.evidence[key].id, doc.department, doc.period),
  earlier: () => reorder(-1),
  later: () => reorder(1),
  cut: () => reorder(0),
  reuse: () => saveTemplate(doc.blocks),
  extend: () => {
    if (doc.blocks.length >= 16) throw Error('最多支持 16 节。');
    active = 'note-' + crypto.randomUUID();
    doc.blocks.push({ key: active, heading: '补充说明', text: '' });
    mark();
    draw();
    jump(active);
  },
  whole: () => {
    target = null;
    panel();
  },
  saveForAI: async () => {
    if (target?.stale) throw Error('原文有改动，请重新选中文字。');
    if (await save(doc.status)) {
      openTab('assist');
      await confirmAI();
    }
  },
  save: () => save(doc.status),
  unlock: () => save('draft'),
  returnDraft: () => save('draft'),
  review: async () => {
    const { checks } = await preview();
    const final = doc.status === 'review';
    dialog(
      final ? '确认定稿' : '提交审核',
      h`<p>${final ? '确认后将保存并锁定新版，仍可创建新修订。' : '保存后进入本机待审核列表，供人工复核。'}</p>${warnings(checks)}<p>定稿前须补全空节、处理缺失引用。其他提醒请结合原文人工核对。</p>${final && checks.some((c) => c.blocking) ? '' : btn('approve', final ? '保存并定稿' : '保存并提交', 'check', 'primary')}`,
    );
  },
  approve: () => save(doc.status === 'review' ? 'final' : 'review'),
  preview: async () => {
    const data = await preview();
    dialog('正文预览', h`<div id="rendered"></div>`, true);
    renderMarkdown($('#rendered'), data.markdown);
  },
  export: () =>
    changed
      ? dialog(
          '先保存修改',
          h`<p>生成一个新版本后，再选择导出格式。</p>${btn('saveExport', '保存并导出', 'save', 'primary')}`,
        )
      : showExports(),
  saveExport: async () => {
    if (await save(doc.status)) showExports();
  },
  checkNow: async () => {
    doc.checks = (await preview()).checks;
    panel();
    toast('已按当前内容检查。');
  },
  version,
  ai: beginAssist,
  confirmAI: () => confirmAI(),
  resumeAssist: () => confirmAI(job),
  viewContinuation: () => {
    if (job?.continued_as) location.hash = `edit/${doc.id}/${job.continued_as}`;
  },
  sendAI: async () => {
    if (!$('#consent').checked) throw Error('请先确认发送范围。');
    const original = doc;
    if (!pending || pending.version !== doc.version || changed || locked() || !owner() ||
        (pending.resume ? pending.resume !== job?.id : pending.key !== active))
      throw Error('内容已变化，请重新确认发送范围。');
    const result = pending.resume
      ? await api(`tasks/${encodeURIComponent(pending.resume)}/resume`, 'POST', { consent: true })
      : await api(url() + '/assist', 'POST', pending);
    if (doc !== original) return;
    pending = target = null;
    modal.close();
    history.replaceState(null, '', `#edit/${doc.id}/${result.id}`);
    await poll(result.id);
  },
  poll: (id) => poll(id),
  dismiss: () => {
    job = null;
    stopActivity();
    history.replaceState(null, '', '#edit/' + doc.id);
    panel();
  },
  locateTarget: () => {
    if (applicable()) {
      jump(job.section);
      locateComment(job.section, job.selection);
    }
  },
  adopt: () => {
    const b = doc.blocks.find((x) => x.key === job.section);
    if (!applicable()) throw Error('本节已更改，请保留当前修改并重新核对建议。');
    const text = spliceQuote(b.text, job.selection, job.markdown);
    replaceText(b, text, job.selection);
    stopActivity();
    job = target = null;
    history.replaceState(null, '', '#edit/' + doc.id);
    tab = 'basis';
    jump(b.key);
    panel();
    $('#saved').textContent = '已采用建议 · 待保存';
  },
};
