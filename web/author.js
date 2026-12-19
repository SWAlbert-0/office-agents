import {
  $,
  all,
  h,
  page,
  modal,
  state,
  api,
  btn,
  action,
  badge,
  icon,
  heading,
  title,
  link,
  period,
  option,
  kinds,
  table,
  dialog,
  problem,
  toast,
  time,
} from './ui.js';
import { renderMarkdown } from './markdown.js';
import { writingPrefs, preferenceNote } from './writing.js';
import { watchRecovery } from './recovery.js';
import { activityPanel } from './activity.js';

import { takeReferences, pickReferences, excerptList, poolOf } from './knowledge.js';

let references = [];
const quoteKeys = () => Object.keys(model.snapshot.citations || {});
const quoteName = (key) => `引${key.slice(1)}`;
const localLabel = (key) => model.snapshot.citations[key].name.replace(/\.[^.]+$/, '');
const chosenQuotes = (plan) =>
  quoteKeys().filter((k) => !plan || plan.sections.some((s) => s.cites?.includes(k)));
function cited(plan) {
  const keys = chosenQuotes(plan);
  return quoteKeys().length
    ? h`<h3>文档依据 · ${keys.length} / ${quoteKeys().length} 段</h3>${keys.length !== quoteKeys().length ? h`<small class="kb-warning">未勾选的摘录保留在本次预览，不进入正文或模型请求。</small>` : ''}${excerptList(model.snapshot.citations, keys)}`
    : '';
}
const samples = [
  ['技术部季报', '请写2026年第二季度技术部工作报告，先分析项目进度，再看考勤，给出风险和行动建议。'],
  ['行政服务复盘', '2026Q1行政部，重点分析服务满意度与办理量，提出改进措施。'],
];
const names = {
  planner: '规划大纲',
  approval: '确认大纲',
  data: '核对资料',
  writer: '撰写报告',
  checker: '审核初稿',
  manager: '最终验收',
  publish: '保存草稿',
  done: '已生成',
};
const roles = {
  planner: 'Planner',
  data: 'Data',
  writer: 'Writer',
  checker: 'Checker',
  manager: 'Manager',
};
const order = Object.keys(roles);
let incoming = '',
  session,
  model,
  match,
  request,
  outline,
  modified = false,
  activity,
  refresh,
  pending,
  cycle = 0;
const last = (stage) => model.steps.findLast((s) => s.stage === stage);
const route = () => `author/${encodeURIComponent(model.id)}`;
const talk = () => ['ai', 'ollama'].includes(model.engine);
const direct = () => model.engine === 'ollama';
const numbered = (i) => String(i + 1).padStart(2, '0');
const compact = (name, text, ico, id) => btn(name, text, ico, 'square', id);
const available = () => Object.keys(model.snapshot.facts);
const examples = () =>
  h`<div class="try-prompts"><small>匹配资料示例</small>${samples.map(([label], i) => btn('writeExample', label, null, 'bare', i))}</div>`;
export function entry() {
  return h`<section class="brief-box"><div class="row">${heading('用一句话起草报告', icon('spark'))}${link('#write', '智能建报')}</div>
    <textarea aria-label="建报需求" id="home-prompt" rows="2" maxlength="1500" placeholder="例如，写一份技术部第二季度工作报告，先分析项目进度，再看考勤。"></textarea>
    <div class="row">${examples()}${btn('beginWrite', '匹配资料', 'arrow', 'primary')}</div></section>`;
}
export const planDirty = () => modified;
export function leaveAuthor() {
  session?.recovery?.stop();
  cycle++;
  activity?.stop();
  activity = null;
  session = null;
  model = match = request = outline = pending = null;
  modified = false;
}
export async function authorPage(id, update) {
  refresh = update;
  session = { id };
  if (id) return load();
  const prompt = incoming;
  references = takeReferences();
  incoming = '';
  page.innerHTML = h`${title('智能建报', '先在本机核对资料，确认大纲后再写正文。', action('#new', '手动选择模板', 'grid'))}
    <div class="author-grid"><div><section class="panel brief-box">
    ${heading('这份报告要写什么？', icon('spark'))}
    <textarea id="brief" aria-label="建报需求" maxlength="1500" rows="3" placeholder="写明部门、年月或季度、要分析的业务和希望读者关注的重点。">${prompt}</textarea>
    <div class="row">${examples()}${btn('matchBrief', '匹配资料', 'search', 'primary')}</div><div class="kb-select" id="quote-selection"></div></section>
    <div id="match-area"></div></div><aside class="author-side" id="scope-result"></aside></div>`;
  $('#brief').oninput = () => {
    cycle++;
    match = request = null;
    $('#match-area').replaceChildren();
    welcome();
  };
  referenceBar();
  welcome();
  if (prompt) await resolveBrief().catch(problem);
}
function referenceBar() {
  $('#quote-selection').innerHTML =
    h`<div class="row">${btn('pickQuotes', references.length ? '调整知识库摘录（' + references.length + '）' : '添加知识库摘录', 'doc', 'bare')}${references.length ? btn('textOnly', '仅用文档建报', 'arrow', 'compact') : link('#knowledge', '打开知识库')}</div>${references.length ? h`<small>填写上方需求后，点「匹配资料」结合业务表格，或仅用文档建报。请核对摘录日期及适用范围。</small><details><summary>核对所选原文</summary>${excerptList(poolOf(references))}</details>` : ''}`;
}
function textOnly() {
  const prompt = $('#brief').value.trim();
  if (!prompt) {
    $('#brief').focus();
    throw Error('请先填写报告需求。');
  }
  if (!references.length) throw Error('请先选择原文。');
  cycle++;
  match = {
    prompt,
    department: match?.department || '',
    period: match?.period || '',
    selected: new Set(),
    sources: {},
    title: match?.title || '',
    textOnly: true,
  };
  $('#match-area').innerHTML =
    h`<section class="panel">${heading('文档报告', h`<small>仅用所选摘录</small>`)}<div class="two"><label>部门或项目<input id="write-dept" value="${match.department}" maxlength="100" placeholder="填写报告归属"></label><label>报告期间<input id="write-period" value="${match.period}" placeholder="2026、2026Q1 或 2026-03" maxlength="7"></label></div><label>报告标题<input id="write-title" maxlength="120" value="${match.title}"></label><small>期间用于标记报告，不自动筛除文档内容。</small></section>`;
  for (const [id, k] of [
    ['dept', 'department'],
    ['period', 'period'],
    ['title', 'title'],
  ]) {
    const el = $('#write-' + id);
    el.oninput = () => {
      match[k] = el.value.trim();
      calculate().catch(problem);
    };
  }
  $('#write-dept').focus();
  return calculate();
}
function welcome() {
  const jobs = state.jobs.filter((j) => j.scenario === 'author').slice(0, 5);
  $('#scope-result').innerHTML =
    h`<section class="panel">${heading('可用资料', link('#data', '管理'))}<p>从已导入的表格和内置示例中匹配。示例资料与业务资料分开使用。</p>
 ${Object.keys(kinds).map((k) => h`<div class="kind-row">${icon('sheet')}${kinds[k]}<small>${state.datasets.filter((s) => s.kind === k && !s.id.startsWith('sample-')).length} 份导入</small></div>`)}</section>
 ${jobs.length ? h`<section class="panel">${heading('最近建报', link('#agents', '全部'))}${jobs.map((j) => h`<a class="job-row" href="#write/${j.id}"><span>${j.author_title}</span>${badge(j.status)}</a>`)}</section>` : ''}`;
}
function begin(prompt) {
  if (!prompt?.trim()) throw Error('请写下部门、期间和想分析的内容。');
  incoming = prompt.trim();
  location.hash = '#write';
}
async function resolveBrief() {
  const prompt = $('#brief').value.trim();
  if (!prompt) throw Error('请先写下建报需求。');
  const n = ++cycle;
  request = match = null;
  $('#match-area').replaceChildren();
  welcome();
  const result = await api('author/resolve', 'POST', { prompt });
  if (n !== cycle) return;
  match = { ...result, prompt, selected: new Set(result.kinds), title: '' };
  request = null;
  scopeForm();
  await calculate();
  if (matchMedia('(max-width:860px)').matches) $('#match-area')?.scrollIntoView({ block: 'start' });
}
function scopeForm() {
  const m = match;
  const depts = [...new Set(state.datasets.flatMap((s) => Object.keys(s.scopes)))];
  const periods = [...new Set(state.datasets.flatMap((s) => s.scopes[m.department] || []))]
    .sort()
    .reverse();
  if (m.period && !periods.includes(m.period)) periods.unshift(m.period);
  const base = m.department && m.period ? `${m.department}${period(m.period)}工作报告` : '';
  const ready = m.department && m.period;
  $('#match-area').innerHTML =
    h`<section class="panel">${heading('核对报告范围', link('#data', '导入资料'))}
 ${m.warnings.length ? h`<div class="warning">${m.warnings.map((w) => h`<p>${w}</p>`)}</div>` : ''}
 <div class="two"><label>部门<select id="write-dept">${option('', '请选择部门', m.department)}${depts.map((d) => option(d, d, m.department))}</select></label>
 <label>统计期间<select id="write-period">${option('', '请选择期间', m.period)}${periods.map((p) => option(p, period(p), m.period))}</select></label></div>
 <label>报告标题<input id="write-title" value="${m.title || base}" maxlength="120" placeholder="填写报告标题"></label>
 <div class="row"><h3>引用资料</h3><small>每类最多一份</small></div>
 <div id="write-sources">${[...new Set([...m.kinds, ...Object.keys(kinds)])].map((k) => {
   const choices = state.datasets.filter(
     (s) => s.kind === k && s.scopes[m.department]?.includes(m.period),
   );
   const checked = m.selected.has(k);
   if (!choices.some((s) => s.id === m.sources[k])) delete m.sources[k];
   return h`<div class="pick-source"><label><input type="checkbox" value="${k}" ${checked ? 'checked' : ''}>${kinds[k]}</label>
     <select aria-label="${kinds[k]}来源" data-kind="${k}" ${checked ? '' : 'disabled'}>${option('', !ready ? '先选部门和期间' : !choices.length ? '本期没有可用资料' : `选择资料（${choices.length} 份）`, m.sources[k] || '')}${choices.map((s) => option(s.id, (s.id.startsWith('sample-') ? '示例 · ' : '') + s.name + ' · ' + s.count + ' 条', m.sources[k]))}</select></div>`;
 })}</div><small>取消勾选可排除资料。统计仅使用所选部门和期间内的记录。</small>
 </section>`;
  const changed = () => {
    m.warnings = [];
    scopeForm();
    calculate().catch(problem);
  };
  const adjustScope = () => {
    const candidates = state.datasets.filter(
      (s) => s.scopes[m.department]?.includes(m.period) && m.selected.has(s.kind),
    );
    const previouslySample = Object.values(m.sources).some((id) => id?.startsWith('sample-'));
    m.sources = {};
    m.title = '';
    if (candidates.every((s) => s.id.startsWith('sample-') === previouslySample)) {
      for (const kind of m.selected) {
        const choices = candidates.filter((s) => s.kind === kind);
        if (choices.length === 1) m.sources[kind] = choices[0].id;
      }
    }
    changed();
  };
  $('#write-dept').onchange = (e) => {
    m.department = e.target.value;
    if (!state.datasets.some((s) => s.scopes[m.department]?.includes(m.period))) m.period = '';
    adjustScope();
  };
  $('#write-period').onchange = (e) => {
    m.period = e.target.value;
    adjustScope();
  };
  $('#write-title').oninput = (e) => {
    m.title = e.target.value;
    invalidate('标题已修改，请重新核对统计。');
  };
  $('#write-title').onchange = () => calculate().catch(problem);
  all('#write-sources input').forEach(
    (input) =>
      (input.onchange = () => {
        const k = input.value;
        if (input.checked) {
          m.selected.add(k);
          const choices = state.datasets.filter(
            (s) => s.kind === k && s.scopes[m.department]?.includes(m.period),
          );
          if (choices.length === 1) m.sources[k] = choices[0].id;
        } else m.selected.delete(k);
        changed();
      }),
  );
  all('#write-sources select').forEach(
    (select) =>
      (select.onchange = () => {
        m.sources[select.dataset.kind] = select.value;
        changed();
      }),
  );
}
function invalidate(message) {
  cycle++;
  if (match) match.engine = $('input[name=engine]:checked')?.value || match.engine;
  request = null;
  $('#scope-result').innerHTML =
    h`<section class="panel">${heading('核算预览', icon('sheet'))}<p>${message}</p>${btn('calcBrief', '重新核对', 'check', 'compact')}</section>`;
}
async function calculate() {
  if (!match) return;
  const { prompt, selected, department, period: p, sources } = match;
  const input = {
    prompt,
    title: $('#write-title').value.trim(),
    department,
    period: p,
    sources: [...selected].map((k) => sources[k]),
    references: references.map(({ id, text }) => ({ id, quote: text })),
  };
  if (
    match.textOnly &&
    (!department || !input.title || !/^[1-9]\d{3}(Q[1-4]|-(0[1-9]|1[0-2]))?$/.test(p))
  )
    return invalidate('请填写报告归属、标题和有效期间，例如 2026Q1。');
  if (
    !input.title ||
    !department ||
    !p ||
    (!selected.size && !references.length) ||
    input.sources.some((s) => !s)
  )
    return invalidate(
      input.sources.some((s) => !s) && references.length
        ? '选中的表格尚未匹配。若某一项只需引用文档，请取消勾选对应表格，再在大纲中指定摘录。'
        : '选择部门、期间及对应资料，并填写报告标题。',
    );
  invalidate('正在核对资料…');
  const n = cycle;
  let res;
  try {
    res = await api('author/preview', 'POST', input);
  } catch (e) {
    if (n === cycle) invalidate(e.message);
    return;
  }
  if (n !== cycle) return;
  request = { ...input, fingerprint: res.fingerprint, request_id: crypto.randomUUID() };
  model = { ...res, engine: 'local' };
  const sample = Object.values(res.sources).some((s) => s.sample);
  $('#scope-result').innerHTML =
    h`<section class="panel scope-check">${heading('核算预览', h`<small>${sample ? '示例资料' : '已导入资料'}</small>`)}
 ${factSummary()}${connections()}${cited()}
 <hr><h3>选择起草方式</h3>
 <label class="engine"><input type="radio" name="engine" value="local" checked><span>本地起草<small>按规则安排章节和建议，无需模型。</small></span></label>
 <label class="engine"><input type="radio" name="engine" value="ollama"><span>本机 Qwen<small>用本机 Ollama 的 qwen3.5:4b 分步起草和复核，无需网关。</small></span></label>
 <label class="engine"><input type="radio" name="engine" value="ai"><span>五角色协作<small>由 Planner 规划结构，需 OpenClaw 网关。</small></span></label>
 ${btn('planBrief', '生成可编辑大纲', 'arrow', 'primary wide-action')}</section>`;
  if (['ai', 'ollama'].includes(match.engine)) $(`input[name=engine][value=${match.engine}]`).checked = true;
}
function basis(key, f) {
  const n = Object.fromEntries(f.metrics.map((m) => [m.label, m.value]));
  if (key === 'surveys') return `满意 ${n.满意} / 有效 ${n.有效问卷} 份 · 剔除 ${n.空白评分} 份空白`;
  if (key === 'attendance') return `实到 ${n.实到} / 应到 ${n.应到} 人日`;
  if (key === 'projects') return `已完成 ${n.已完成} / 共 ${n.项目总数} 个`;
  return `${f.table.length} 个月有记录 · 合计 ${f.count} 条`;
}
function factSummary() {
  return h`<div class="fact-lines">${Object.entries(model.snapshot.facts).map(([k, f]) => h`<details><summary>${kinds[k]} <strong>${f.metrics[0].value} ${f.metrics[0].unit}</strong><small class="${['surveys', 'attendance'].includes(k) ? 'quotient' : ''}">${basis(k, f)}</small></summary><small>${model.sources[k].name} · 纳入 ${f.count} 条</small><p>${f.headline}${f.insight}</p>${table(f.headers, f.table)}<small>${f.note}</small>${f.comparison ? h`<p>${f.comparison}</p>` : ''}</details>`)}</div>`;
}
function comparisons(plan) {
  if (!plan) return model.snapshot.joint;
  const uses = plan.sections.find((s) => s.key === 'joint')?.uses || [];
  return model.snapshot.joint.filter((j) => j.keys.every((k) => uses.includes(k)));
}
function connections(plan) {
  const panels = comparisons(plan).map(
    (j) =>
      h`<div class="joint"><div class="joint-origin">${j.keys.map((k) => h`<span>${kinds[k]}</span>`)}</div><strong>${j.heading}</strong><p>${j.text}</p></div>`,
  );
  return panels.length < 2
    ? h`${panels}`
    : h`${panels[0]}<details class="other-joints"><summary>查看其余 ${panels.length - 1} 项联合分析</summary>${panels.slice(1)}</details>`;
}
async function load(fromActivity = false) {
  const context = session;
  if (!fromActivity) {
    activity?.stop();
    activity = null;
  }
  try {
    const next = await api('author/' + encodeURIComponent(context.id));
    if (context !== session) return;
    const advancing = fromActivity && model.id === next.id && $('.results') && next.status !== 'awaiting';
    model = next;
    if (next.status === 'awaiting') outline = structuredClone(next.outline || last('planner').content);
    drawRun(advancing);
    if (!activity) {
      activity = activityPanel(next.id, (packet) => {
        if (context !== session || !['running', 'queued'].includes(model.status)) return;
        if (packet.revision > model.revision || packet.status !== model.status) return load(true);
      });
    }
    const slot = $('.author-grid > div > .panel');
    if (!slot.contains(activity.element)) slot.append(activity.element);
    if (!['running', 'queued'].includes(next.status)) refresh().catch(problem);
  } catch (e) {
    if (fromActivity) throw e;
    if (context === session)
      page.innerHTML = h`<section class="panel"><p>${e.message} 查询不会再次提交任务。</p>${btn('queryRun', '重新查询', 'clock')}</section>`;
  }
}
function drawRun(advancing) {
  const { status, stage, snapshot, steps, doc_id } = model,
    { brief } = snapshot;
  const planning = status === 'awaiting',
    done = status === 'completed';
  const markup = h`<div class="run-head">${title(brief.title, `${brief.department} · ${period(brief.period)} · ${direct() ? '本机 Qwen 起草' : talk() ? '五角色协作' : '本地规则起草'}${Object.values(model.sources).some((s) => s.sample) ? ' · 示例资料' : ''}`, h`${badge(status)}${btn('showActivity', '协作记录', 'flow', 'compact')}`)}</div>
 <button data-action="stageDetails" class="stages-toggle" aria-expanded="false" aria-controls="run-stages">${done ? '全部 5 步已完成' : stage === 'publish' ? (status === 'failed' ? '草稿保存未完成' : '正在保存草稿') : `第 ${planning ? 1 : order.indexOf(stage) + 1} / 5 步 · ${names[stage]}`}<span>全部步骤 ${icon('down')}</span></button>
 <ol id="run-stages" class="run-stages" aria-label="建报进度">${order.map((key, i) => {
   const previous = last(key),
     saved = previous && (i < 2 || previous.round === model.round) && previous.content.passed !== false,
     current = stage === key || (planning && key === 'planner');
   return h`<li class="${current ? 'now' : saved ? 'saved' : ''}" ${current ? 'aria-current="step"' : ''}><b>${saved && !current ? icon('ok') : numbered(i)}</b><span>${names[key]}<small>${current && planning ? '等你确认' : current && status === 'failed' ? '可继续' : saved && !current ? '已保存' : current ? '处理中' : model.engine === 'ai' ? roles[key] : '待处理'}</small></span></li>`;
 })}</ol>
 <div class="author-grid"><div>
 ${
   planning
     ? h`<section class="panel planner-sheet">${heading('确认写作大纲', btn('addChapter', '添加章节', 'plus', 'compact'))}<p>${talk() ? '可修改标题、写作要求和引用资料。' : '本地规则按资料类型起草。需要自定义写作目标时可选择本机 Qwen 或五角色协作。'}${available().length > 1 ? '联合分析仅纳入本节勾选的资料。' : ''}</p><div id="plan-lines"></div><div class="row plan-end"><small id="outline-state" role="status">${model.outline ? '已保存调整' : '等待确认'}</small>${btn('planEvidence', quoteKeys().length ? '核对原文和依据' : '查看统计依据', 'sheet', 'mobile-evidence bare')}<div class="actions">${btn('saveOutline', '保存大纲', 'save')}${btn('writeReport', '确认并起草', 'arrow', 'primary')}</div></div></section>`
     : h`
 ${status === 'failed' ? h`<section class="failure panel"><strong>${names[stage]}未完成</strong><p>${model.error}</p><p>已保存 ${steps.length} 份阶段成果。${stage === 'publish' ? '只重试本机保存，不会再次调用模型。' : `继续时会从「${names[stage]}」开始。`}</p>${talk() && stage !== 'publish' ? h`<p class="retry-hint">继续会重新发送${stage === 'planner' ? '需求和资料类型' : '已确认的统计摘要及本步骤所需成果'}${direct() ? '，仅在本机推理。' : '，可能再次计费。'}</p>` : ''}<div class="actions">${btn('retryRun', stage === 'publish' ? '重试保存' : '继续' + names[stage], 'play', 'primary')}${talk() && stage !== 'publish' ? btn('copyLocal', '改用本地规则起草', 'doc') : ''}${btn('startOver', '修改需求重新建报', 'edit')}</div></section>` : done ? h`<section class="panel finished"><div class="row"><div><h2>初稿已保存</h2><p>可在报告编辑器复核统计、批注并导出。</p></div>${action('#edit/' + doc_id, '编辑初稿', 'arrow', 'primary')}</div></section>` : h`<div role="status" class="panel"><strong>${status === 'queued' ? '等待执行' : names[stage]}</strong><p>已保存 ${steps.length} 份成果。可离开页面，从智能体协作返回。</p></div>`}
 <section class="panel results">${heading('阶段成果', h`<small>${direct() ? 'Ollama · 同一本机模型分步执行' : talk() ? 'OpenClaw' : '本地规则 · 未调用模型'}</small>`)}${
   steps.length
     ? steps
         .slice()
         .reverse()
         .map((s, i) => stepView(s, i))
     : h`<p>完成的步骤将在这里逐项显示。</p>`
 }</section>`
 }
 </div><aside class="author-side"><section class="panel"><div class="row"><h2>建报需求</h2>${link('#agents', '任务列表')}</div><p class="request-copy">${brief.prompt}</p>${available().length ? h`${heading('统计依据', h`<small>${available().length} 份表格</small>`)}${factSummary()}` : ''}<div id="plan-joints">${connections(outline || model.outline)}${cited(outline || model.outline)}</div></section>
 ${planning ? h`<section class="panel">${heading('起草说明', icon('doc'))}<p>${direct() ? '应用保留统计和摘录绑定，本机 Qwen 拟定各节标题与目标。核对后再生成草稿。' : talk() ? '确认后按大纲调用五个角色。系统保留每轮审核意见，未通过时会安排修改。' : '本地模式依据资料类型和章节安排统计、摘要与建议。自定义章节按选中资料生成摘要，也可选模型方式起草。'}</p></section>` : ''}</aside></div>`;
  if (advancing) {
    // Completed steps and the evidence column keep their exact DOM nodes, including
    // selections, open/closed disclosures and scroll positions across checkpoints.
    const fresh = document.createElement('template');
    fresh.innerHTML = markup;
    const next = (selector) => $(selector, fresh.content);
    $('.run-head .badge').replaceWith(next('.run-head .badge'));
    $('.stages-toggle').innerHTML = next('.stages-toggle').innerHTML;
    $('#run-stages').replaceWith(next('#run-stages'));
    const slot = '.author-grid > div > .panel';
    if (done || status === 'failed') $(slot).replaceWith(next(slot));
    else {
      $('strong', $(slot)).textContent = $('strong', next(slot)).textContent;
      $('p', $(slot)).textContent = $('p', next(slot)).textContent;
    }
    const saved = all('.step-entry').length;
    const added = all('.step-entry', fresh.content).slice(0, steps.length - saved);
    if (steps.length) $('.results > p')?.remove();
    for (const item of added) {
      for (const node of all('[data-prose]', item)) renderMarkdown(node, node.dataset.prose);
    }
    $('.results .section-title').after(...added);
    return;
  }
  page.innerHTML = markup;
  if (planning) drawOutline();
  for (const node of all('[data-prose]')) renderMarkdown(node, node.dataset.prose);
}
function reviewSummary(c) {
  if (!c.findings) return '';
  const checks = ['numbers', 'citations', 'logic'];
  const advice = [...(c.findings.style || []), ...(c.style ? [c.style] : [])];
  return h`<div class="review-findings"><div class="review-matrix"><b>核对项</b><b>程序复核</b><b>模型判断</b>
  ${checks.map((k) => h`<span>${c.labels[k]}</span><span class="${c.findings[k].length ? 'warning' : ''}">${c.findings[k].length ? '有冲突' : '未发现冲突'}</span><span class="${c.rubric?.[k] === false ? 'warning' : ''}">${c.rubric ? (c.rubric[k] ? '通过' : '退回') : '未调用'}</span>`)}</div>
  ${checks.flatMap((k) => c.findings[k].map((message) => h`<p>${message}</p>`))}
  ${advice.length ? h`<strong>表达建议 · 可选</strong><ul>${advice.map((item) => h`<li>${item}</li>`)}</ul>` : h`<small>没有额外的表达建议</small>`}</div>`;
}
function stepView(s, i) {
  const c = s.content;
  let content;
  if (s.stage === 'planner')
    content = h`${model.outline ? h`<h3>确认后的大纲</h3>${outlineSummary(model.outline)}` : ''}<h3>初始提案</h3>${outlineSummary(c)}`;
  if (s.stage === 'data')
    content = h`<strong>优先核对 ${c.priority.map((k) => kinds[k] || quoteName(k)).join('、')}</strong><p>${c.focus}</p><p>${c.limits}</p>${connections(model.outline)}${btn('planEvidence', '核对统计口径与引用', 'sheet', 'compact bare')}`;
  if (s.stage === 'writer')
    content = h`${c.action_choices ? h`<p>事实段由程序整理。本机模型为 ${Object.keys(c.action_choices).length} 节选择了跟进建议或资料说明，仍需人工确认。</p>` : ''}${c.blocks.map((b) => h`<h3>${b.heading}</h3>${model.snapshot.facts[b.key] ? h`<p>${model.snapshot.facts[b.key].headline}</p>` : ''}<div data-prose="${b.text}"></div>${excerptList(model.snapshot.citations, b.cites || [])}`)}`;
  if (['checker', 'manager'].includes(s.stage))
    content = h`<p class="${c.passed ? 'positive' : 'warning'}">${c.passed ? '通过' : '退回修订'} · ${c.reason}</p>${reviewSummary(c)}`;
  const result = s.stage === 'planner' ? `${c.sections.length} 节` : s.stage === 'data'
    ? `优先核对 ${c.priority.length} 项` : s.stage === 'writer' ? `${c.blocks.length} 节` : c.passed ? '通过' : '退回修订';
  const draft = s.round > 1 ? `第 ${s.round} 稿${s.stage === 'writer' ? '修订' : ''}` : '';
  return h`<details class="step-entry" data-seq="${s.seq}" ${i === 0 || (s.stage === 'writer' && last('writer').seq === s.seq) ? 'open' : ''}><summary>${c.local_check ? '本地检查 · ' : direct() ? '本机 Qwen · ' : talk() ? roles[s.stage] + ' · ' : ''}${[names[s.stage], draft, result].filter(Boolean).join(' · ')}<small>${time(s.finished)} · ${s.elapsed_ms} ms</small></summary>${content}</details>`;
}
function outlineSummary(o) {
  return h`<ol class="outline-summary">${o.sections.map((s) => h`<li><strong>${s.heading}</strong> · ${[...s.uses.map((k) => kinds[k]), ...(s.cites || []).map(quoteName)].join('、')}<p>${s.goal}</p></li>`)}</ol>`;
}
function watchOutline() {
  session.recovery = watchRecovery({
    kind: 'outline', id: model.id, base: model.revision,
    read: () => structuredClone(outline),
    apply(value) {
      outline = value;
      drawOutline();
      updateComparisons();
      markPlan();
    },
  });
}
function drawOutline() {
  if (!session.recovery) watchOutline();
  else session.recovery.mount();
  const list = outline.sections;
  $('#plan-lines').innerHTML = h`${list.map(
    (
      s,
      i,
    ) => h`<div class="plan-line"><span class="plan-idx">${numbered(i)}</span><div><div class="row"><input aria-label="章节 ${i + 1} 标题" data-prop="heading" value="${s.heading}" maxlength="60"><div class="actions">${i ? compact('raiseChapter', '上移', 'up', i) : ''}${i < list.length - 1 ? compact('lowerChapter', '下移', 'down', i) : ''}${available().includes(s.key) || list.length === 1 ? '' : compact('dropChapter', '移除章节', 'close', i)}</div></div>
 <textarea data-prop="goal" aria-label="第 ${i + 1} 节写作要求" rows="2" maxlength="240" ${talk() ? '' : 'readonly'}>${s.goal}</textarea>
 <div class="plan-refs">${available()
   .filter((k) => talk() || !available().includes(s.key) || s.key === k)
   .map(
     (k) =>
       h`<label><input value="${k}" type="checkbox" ${s.uses.includes(k) ? 'checked' : ''} ${s.key === k ? 'disabled' : ''}>${kinds[k]}${s.key === k ? h`<small>必引</small>` : ''}</label>`,
   )}${s.key === 'joint' ? h`<small>至少两类</small>` : ''}</div>
 ${quoteKeys().length ? h`<div class="kb-plan-ref"><small>引用原文</small>${quoteKeys().map((k) => h`<label title="${model.snapshot.citations[k].text}"><input type="checkbox" value="${k}" ${s.cites?.includes(k) ? 'checked' : ''}><span>${quoteName(k)} · ${localLabel(k)}</span></label>`)}</div>` : ''}</div></div>`,
  )}`;
  all('.plan-line').forEach((el, i) => {
    el.oninput = (e) => {
      const node = e.target,
        s = list[i];
      if (node.dataset.prop) s[node.dataset.prop] = node.value;
      else {
        s.uses = all('.plan-refs input:checked', el).map((c) => c.value);
        if (quoteKeys().length) s.cites = all('.kb-plan-ref input:checked', el).map((c) => c.value);
        updateComparisons();
      }
      markPlan();
    };
  });
}
function markPlan() {
  modified = true;
  session.recovery?.changed();
  $('#outline-state').textContent = '大纲有修改';
}
function updateComparisons() {
  $('#plan-joints').innerHTML = h`${connections(outline)}${cited(outline)}`;
}
function move(i, d) {
  const list = outline.sections;
  if (!d && !confirm('从本次大纲移除这一节？')) return;
  const [s] = list.splice(+i, 1);
  if (d) list.splice(+i + d, 0, s);
  markPlan();
  drawOutline();
  updateComparisons();
}
function checkedPlan() {
  if (outline.sections.some((s) => s.key === 'joint' && s.uses.length < 2))
    throw Error('联合分析需要至少两类资料。');
  if (
    !outline.sections.length ||
    outline.sections.some(
      (s) => !s.heading.trim() || !s.goal.trim() || (!s.uses.length && !s.cites?.length),
    )
  )
    throw Error('每节需填写标题、写作要求并至少选一份依据。');
  return structuredClone(outline);
}
async function consent(kind) {
  const starting = kind === 'start',
    retry = kind === 'retry';
  const engine = starting ? $('input[name=engine]:checked').value : model.engine;
  const isDirect = engine === 'ollama';
  const ai = engine !== 'local' && (starting || model.stage !== 'publish');
  const data = starting ? { ...request, engine } : { revision: model.revision };
  if (kind === 'approve') data.outline = checkedPlan();
  const planning = starting || model.stage === 'planner';
  pending = { kind, data, ai, owner: session };
  if (!ai) return submit();
  const confirmation = pending;
  const [prefs, backend] = await Promise.all([
    starting ? api('writing-preferences') : { phrases: model.snapshot.brief.writing_preferences },
    api(isDirect ? 'author/local-model' : 'inference'),
  ]);
  if (pending !== confirmation || confirmation.owner !== session) return;
  if (isDirect && !backend.available) {
    pending = null;
    throw Error('未检测到本机 qwen3.5:4b。请检查 Ollama 服务和本机模型，或选择本地规则起草。没有发送报告资料。');
  }
  const plan = data.outline || model.outline,
    joint = comparisons(plan);
  const outgoing = planning ? [] : chosenQuotes(plan);
  dialog(
    retry ? '继续' + names[model.stage] : starting ? '确认提交规划' : isDirect ? '确认本机起草' : '确认开始协作',
    h`<p>${isDirect ? '仅发送至本机 Ollama · qwen3.5:4b。由同一个模型分步起草与复核，未连接在线服务。请人工检查初稿。' : h`接收方由本机 OpenClaw 网关配置。${backend.label}。${backend.available && backend.provider === 'ollama' ? '本机推理，请复核数字和引用。' : '调用可能计费。'}${retry ? '上次中断前的请求也可能已计费。' : ''}`}</p>${preferenceNote(prefs.phrases, starting)}<p class="passage">${model.snapshot.brief.prompt}</p><strong>${model.snapshot.brief.title}</strong><p>${model.snapshot.brief.department} · ${period(model.snapshot.brief.period)} · ${
      available()
        .map((k) => kinds[k])
        .join('、') || '仅用文档'
    }</p>
 ${planning ? h`<p>这一步发送本次勾选的偏好（如有），以及上述需求、标题、部门、期间${available().length ? `、${available().length} 类统计资料名称` : ''}${quoteKeys().length ? `及 ${quoteKeys().length} 个摘录编号` : ''}，生成大纲后暂停。不会附加统计值或摘录原文。</p>` : h`<strong>${plan.sections.length} 节大纲${available().length ? ` · ${available().length} 份汇总表` : ''}${joint.length ? ` · ${joint.length} 项联合分析` : ''}</strong><details><summary>查看章节和引用范围</summary>${outlineSummary(plan)}</details>${available().length ? h`<details><summary>查看将发送的汇总表及联合测算</summary><pre>${JSON.stringify({ facts: model.snapshot.facts, joint }, null, 2)}</pre></details>` : ''}<p>${isDirect ? '本机 Qwen 会使用分析、草稿和审核意见。程序核算统计数据，部分章节由模型从备选内容中选择跟进建议或资料说明。' : '协作时会传递各角色的分析、草稿及意见。'}</p>`}
 ${
   outgoing.length
     ? h`<strong>将发送以下 ${outgoing.length} 段原文</strong><small>来源名称仅供本机核对。${isDirect ? '本机模型会在起草和复核时使用已确认摘录。' : '后续各角色可见全部已确认摘录。'}</small><div class="kb-consent">${outgoing.map(
         (k) =>
           h`<div class="kb-citation"><b>${quoteName(k)}</b> ${localLabel(k)}<small>用于${plan.sections
             .filter((s) => s.cites?.includes(k))
             .map((s) => `「${s.heading}」`)
             .join('、')}</small><p>${model.snapshot.citations[k].text}</p></div>`,
       )}</div><label class="consent"><input id="quote-consent" type="checkbox">${isDirect ? '我已检查敏感信息，确认本机模型可使用这些原文' : '我确认将这些原文交给后续写作及审核角色，已检查敏感信息'}</label>`
     : ''
 }
 <p>不自动附加源文件名、表格原始行或记录编号。请检查手动填写的内容。</p>
 <label class="consent"><input type="checkbox" id="write-consent">${isDirect ? '我确认将以上资料交给本机 Qwen 处理' : '我确认以上范围及可能产生的费用'}</label>${btn('submitRun', retry ? '继续执行' : starting ? '提交规划' : '开始写作', 'spark', 'primary')}`,
  );
  const use = $('#use-writing', modal);
  if (starting && use) use.onchange = () => {
    if (use.checked) data.preferences_version = prefs.version;
    else delete data.preferences_version;
    $('#write-consent').checked = false;
    confirm();
  };
  const send = $('[data-action=submitRun]', modal);
  send.disabled = true;
  const confirm = () => {
    send.disabled =
      !$('#write-consent').checked || Boolean(outgoing.length && !$('#quote-consent').checked);
    if (outgoing.length) data.share_quotes = $('#quote-consent').checked;
  };
  $('#write-consent').onchange = confirm;
  if (outgoing.length) $('#quote-consent').onchange = confirm;
}
async function submit() {
  const { kind, data, ai, owner } = pending;
  if (owner !== session) return;
  if (ai && !$('#write-consent:checked')) throw Error('请先确认发送范围。');
  if (owner.sending) return;
  owner.sending = true;
  const surface = $('.planner-sheet') || $('.author-grid');
  if (surface) surface.inert = true;
  let result;
  try {
    result = await api(kind === 'start' ? 'author/start' : route() + '/' + kind, 'POST', {
      ...data,
      consent: ai,
    });
  } finally {
    owner.sending = false;
    if (surface) surface.inert = false;
  }
  if (session !== owner) return;
  if (kind === 'approve') {
    owner.recovery?.stop(false);
    owner.recovery = null;
  }
  modal.close();
  pending = null;
  modified = false;
  if (kind === 'start') location.hash = '#write/' + result.id;
  else await load();
}
export const authorActions = {
  writingPrefs,
  stageDetails: (_, node) =>
    node.setAttribute('aria-expanded', String(node.getAttribute('aria-expanded') !== 'true')),
  planEvidence: () =>
    dialog(
      '报告依据',
      h`<div class="author-grid-popup">${factSummary()}${connections(outline)}${cited(outline)}</div>`,
    ),
  textOnly,
  pickQuotes: () =>
    pickReferences(references, (items) => {
      references = items;
      referenceBar();
      if (match?.textOnly && !items.length) {
        $('#brief').dispatchEvent(new Event('input'));
        return;
      }
      if (match) calculate().catch(problem);
    }),
  beginWrite: () => begin($('#home-prompt').value),
  writeExample: (i) => {
    const text = samples[i][1];
    if (!$('#brief')) return begin(text);
    $('#brief').value = text;
    return resolveBrief();
  },
  matchBrief: resolveBrief,
  calcBrief: calculate,
  planBrief: () => consent('start'),
  queryRun: () => load(),
  showActivity: () => {
    const details = $('details', activity.element);
    details.open = true;
    $('summary', details).focus();
    details.scrollIntoView({ block: 'nearest' });
  },
  copyLocal: async () => {
    if (!confirm('另建本地规则任务，保留当时的资料和已确认的大纲。不会重发模型请求，也不沿用旧草稿或审核结论。请在新任务中核对并确认。')) return;
    const owner = session;
    const result = await api(route() + '/local-copy', 'POST', {revision:model.revision, consent:false});
    if (session === owner) location.hash = '#write/' + result.id;
  },
  startOver: () => {
    incoming = model.snapshot.brief.prompt;
    location.hash = '#write';
  },
  addChapter: () => {
    if (outline.sections.length >= 12) throw Error('建报大纲最多十二节。');
    outline.sections.push({
      key: 'extra-' + crypto.randomUUID().slice(0, 8),
      heading: '补充分析',
      goal: '结合已选资料归纳重点事项',
      uses: available(),
    });
    markPlan();
    drawOutline();
    all('.plan-line input[data-prop=heading]').at(-1).select();
  },
  raiseChapter: (i) => move(i, -1),
  lowerChapter: (i) => move(i, 1),
  dropChapter: (i) => move(i, 0),
  saveOutline: async () => {
    const owner = session,
      approved = checkedPlan();
    const result = await api(route() + '/outline', 'PUT', {
      revision: model.revision,
      outline: approved,
      consent: false,
    });
    await owner.recovery?.saved();
    if (owner !== session) return;
    model.revision = result.revision;
    watchOutline();
    if (JSON.stringify(approved) !== JSON.stringify(outline)) markPlan();
    else {
      modified = false;
      $('#outline-state').textContent = '已保存调整';
      toast('大纲已保存');
    }
  },
  writeReport: () => consent('approve'),
  retryRun: () => consent('retry'),
  submitRun: submit,
};
