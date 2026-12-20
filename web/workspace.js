import {
  h,
  $,
  all,
  icon,
  btn,
  action,
  badge,
  labels,
  kinds,
  fields,
  period,
  time,
  page,
  modal,
  api,
  state,
  dialog,
  toast,
  problem,
  title,
  heading,
  link,
  option,
  log,
} from './ui.js';
import {
  catalog,
  templates,
  newReport,
  dataCenter,
  importFile,
  previewSource,
  composeActions,
} from './compose.js';
import { editor, editActions, dirty, releaseEditor } from './editor.js';
import { authorActions, authorPage, leaveAuthor, entry, planDirty } from './author.js';

import { knowledgePage } from './knowledge.js';
import { examples } from './publication.js';
import { cyclesPage, cycleActions } from './cycles.js';
import { session, localFetch, leavingSession } from './session.js';
import { modelsPage, providerSettings } from './providers.js';
import { writingPage } from './writing.js';
import { readInference } from './start.js';
import { accountRail, membersPage, inbox, needsMe, teamActions } from './team.js';

const nav = {
  knowledge: '文档知识库',
  cycles: '周期报表',
  home: '工作台',
  write: '智能建报',
  reports: '报告中心',
  review: session.team ? '我的待办' : '待审核',
  ...(session.team ? { members: '成员与账号' } : {}),
  templates: '模板中心',
  new: '新建报告',
  data: '数据中心',
  agents: '智能体协作',
  models: '模型与服务',
  writing: '个人写作偏好',
  guide: '使用指南',
  edit: '报告编辑',
  'import-task': '导入示例汇报',
};
let current = '',
  cycle = 0,
  timer,
  previousHash = location.hash;
const running = (j) => ['queued', 'running'].includes(j.status);
const jobUrl = (j) =>
  j.scenario === 'author'
    ? `#write/${j.id}`
    : j.scenario === 'studio'
      ? `#edit/${j.doc_id}/${j.id}`
      : `./quick.html?task=${j.id}`;
const jobTitle = (j) =>
  j.scenario === 'author'
    ? j.author_title || '智能建报'
    : j.scenario === 'studio'
      ? state.reports.find((r) => r.id === j.doc_id)?.title || '章节修订'
      : j.scenario === 'tech'
        ? '技术部 · 2026 年第二季度'
        : '行政部 · 2026 年第一季度';
const additions = () =>
  h`${btn('upload', '导入资料', 'upload')}${action('#new', '新建报告', 'plus', 'primary')}`;
const wrap = (name, text) =>
  h`<div class="empty">${icon('files')}<strong>${name}</strong><p>${text}</p></div>`;
function reportRows(list) {
  return list.length
    ? h`<div class="report-rows">${list.map((r) => h`<a href="#edit/${r.id}"><span class="file-icon">${icon('doc')}</span><span class="file-title"><strong>${r.title}</strong><small>${r.department} · ${period(r.period)} · v${r.version}${r.role ? ` · ${{ owner: '我创建的', editor: '协作编辑', reviewer: '指定审核' }[r.role]}` : ''}</small></span>${r.result === 'return' ? h`<strong class="returned">退回修改</strong>` : badge(r.status)}<small class="modified">${time(r.updated)}</small>${icon('right')}</a>`)}</div>`
    : wrap('暂时没有匹配的报告', '试试其他关键词或报告状态。');
}
function jobRows(list) {
  return list.map(
    (j) =>
      h`<a href="${jobUrl(j)}" class="job-row"><div class="file-title"><strong>${jobTitle(j)}</strong><small>${j.scenario === 'author' ? (j.engine === 'ai' ? '五角色建报' : j.engine === 'ollama' ? '本机模型建报' : '本地建报') : j.excerpt ? '选区改写' : j.scenario === 'studio' ? '分节改写' : '整篇生成'} · ${time(j.created_at)}</small></div>${badge(j.status)}</a>`,
  );
}
const environment = () => h`<div class="home-environment">${icon('device')}<span id="home-inference" role="status">正在检测模型服务…</span>${btn('refreshInference', '重新检测', '', 'bare compact')}</div>`;
async function refreshInference() {
  const target = $('#home-inference');
  if (!target) return;
  const button = target.nextElementSibling;
  button.disabled = true;
  const info = await readInference();
  if (!target.isConnected) return;
  button.disabled = false;
  target.innerHTML = h`<strong>${info.name}</strong> ${info.fee} ${info.tip}`;
  target.classList.toggle('unchecked', !info.ready);
}
const courses = [
  ['tech', '生成技术部季报', '2026 年第二季度', '项目进度、人员考勤、成果统计', 'Markdown 和 PDF'],
  ['admin', '生成行政部季报', '2026 年第一季度', '服务满意度、服务办理情况', 'Markdown'],
];
function courseEntry() {
  return h`<section class="course-entry" aria-label="课程季报演示">
    <div class="course-heading"><h2>课程季报演示</h2><small>五角色协作 · 使用模拟资料，核对需求后再提交</small></div>
    <div class="course-options">${courses.map(([key, name, when, topics, format]) => h`
      <a class="course-link ${key}" href="./quick.html?scene=${key}" aria-label="${name}" aria-describedby="course-${key}">
        <span class="course-copy"><strong>${name}${icon('arrow')}</strong>
          <span id="course-${key}"><small>${when} · ${format}</small><span>${topics}</span></span></span>
        <span class="course-paper" aria-hidden="true"><b>${key === 'tech' ? 'Q2' : 'Q1'}</b></span>
      </a>`)}</div>${environment()}</section>`;
}
function writingOptions() {
  const choices = [
    ['#new/blank', 'edit', '从空白开始', '自己写正文，随时增删章节'],
    ['#templates', 'grid', '套用模板', '沿用章节结构或完整报告样例'],
    ['#data', 'sheet', '用表格写报告', '导入或选取表格，核对统计结果'],
    ['#knowledge', 'doc', '根据文档起草', '检索资料，选取原文作为依据'],
    ['#new/manual', 'files', '自定义大纲', '组合多张表格，调整章节与顺序'],
    ['#cycles', 'clock', '安排周期报表', '连接台账，每期按本地规则起草'],
  ];
  page.innerHTML = h`<div class="writing-options">${title('新建报告', '选择写作方式，或直接描述这份报告要写什么。', action('#writing', '个人写作偏好', 'edit', 'bare'))}
    ${entry()}${environment()}
    ${heading('从现有资料或空白页开始')}
    <div class="writing-choices">${choices.map(([href, image, name, text]) => h`<a href="${href}">${icon(image)}<span><strong>${name}</strong><small>${text}</small></span>${icon('right')}</a>`)}</div>
    <section class="local-examples">${heading('本地规则示例', link('./quick.html', '五角色课程演示'))}
    <p>用示例表格生成可编辑的初稿，无需模型，也不会产生调用费用。</p>
    <div class="two">${courses.map(([id, , when]) => h`<a class="sample-link" href="#new/${id}/sample"><span class="file-icon ${id}">${icon('sheet')}</span><span><strong>${id === 'tech' ? '技术部季度汇报' : '行政服务季报'}</strong><small>${when} · 示例工作簿</small></span>${icon('arrow')}</a>`)}</div></section></div>`;
  refreshInference();
}
function blankReport() {
  const today = new Date();
  const month = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}`;
  page.innerHTML = h`<div class="blank-report">${title('从空白开始', '创建一份没有预填正文的草稿，无需资料或模型。', link('#new', '其他写作方式'))}
    <form id="blank-report" class="panel"><label>报告标题<input required name="title" maxlength="120" placeholder="例如，部门工作汇报"></label>
    <div class="two"><label>部门<input required name="department" maxlength="100" placeholder="填写部门名称"></label>
    <label>统计期间<input required name="period" maxlength="7" value="${month}" aria-describedby="blank-period"></label></div>
    <small id="blank-period">可填写年份、季度或月份，例如 2026、2026Q2、2026-06。</small>
    <div class="actions end"><button type="submit" class="primary">创建空白草稿${icon('arrow')}</button></div></form></div>`;
  const form = $('#blank-report');
  form.onsubmit = async (event) => {
    event.preventDefault();
    const submit = $('button', form);
    if (submit.disabled) return;
    submit.disabled = true;
    try {
      const data = Object.fromEntries(new FormData(form));
      data.period = data.period.trim().toUpperCase();
      const doc = await api('reports/blank', 'POST', data);
      if (form.isConnected) location.hash = '#edit/' + doc.id;
    } catch (error) {
      if (form.isConnected) problem(error);
    } finally {
      submit.disabled = false;
    }
  };
}
function dashboard() {
  const active = state.jobs.filter(running),
    recent = state.reports.slice(0, 5),
    imported = state.datasets.filter((x) => !x.id.startsWith('sample-'));
  page.innerHTML = h`${title('工作台', '', additions())}${courseEntry()}
 <div class="workbench"><div class="desk">
 ${entry()}
 <section class="panel recent">${heading('最近编辑', link('#reports', '报告中心'))}
 ${recent.length ? reportRows(recent) : h`<div class="start"><div class="paper-stack"><i></i><i></i><i></i></div><div><h3>创建第一份报告</h3><p>从空白页、表格或文档开始，也可以用本地规则起草，无需调用模型。</p>${action('#new', '选择写作方式', 'plus', 'compact')}</div></div>`}</section>
 ${heading('常用模板 · 本地规则', link('#templates', '全部模板'))}
 <div class="covers">${templates(catalog.slice(0, 4))}</div></div>
 <div class="desk-right">
 ${session.team ? h`<section class="panel todo">${heading('我的待办', link('#review', '查看'))}<a href="#review">${icon('check')}待我处理<b>${state.reports.filter(needsMe).length}</b>${icon('right')}</a><a href="#review/sent">${icon('clock')}我发出的<b>${state.reports.filter((r) => r.role === 'owner' && r.status === 'review').length}</b>${icon('right')}</a>${action('#members', '成员与账号', 'device', 'bare')}</section>` : ''}
 <section class="panel todo">${heading('工作进度', icon('clock'))}${[
   ['draft', '编辑中', 'edit', '#reports/draft'],
   ['review', '等待复核', 'check', session.team ? '#reports/review' : '#review'],
   ['final', '已定稿', 'ok', '#reports/final'],
 ].map(
   ([status, label, img, href]) =>
     h`<a href="${href}">${icon(img)}${label}<b>${state.reports.filter((r) => r.status === status).length}</b>${icon('right')}</a>`,
 )}</section>
 <section class="panel">${heading('最近资料', link('#data', '管理'))}${(imported.length ? imported : state.datasets).slice(0, 4).map((s) => h`<button class="source-row" data-action="source" data-id="${s.id}"><span class="file-icon sheet">${icon('sheet')}</span><span><strong>${s.name}</strong><small>${s.id.startsWith('sample-') ? '示例 · ' : ''}${kinds[s.kind]} · ${s.count} 条</small></span></button>`)}</section>
 <section class="panel">${heading('智能体协作', link('#agents', '查看'))}${state.jobs.length ? h`<div id="home-jobs">${jobRows((active.length ? active : state.jobs).slice(0, 3))}</div>` : h`<p>暂无任务。可在报告中选定章节，由五个角色协作提出修改建议。</p>${action('./quick.html', '查看课程季报', 'play', 'compact')}`}</section></div></div>`;
  refreshInference();
}
function library(review, filter) {
  page.innerHTML = h`${title(review ? '待审核' : '报告中心', review ? '逐节核对依据，确认后可以锁定当前版本。' : '保存的版本与原始统计依据可以随时查阅。', additions())}<section class="panel"><div class="tools"><input aria-label="查找报告" id="query" type="search" placeholder="搜索标题、部门或期间">${review ? '' : h`<select id="status" aria-label="报告状态">${option('', '全部状态')}${['draft', 'review', 'final'].map((s) => option(s, labels[s], filter))}</select>`}</div><div id="results"></div></section>`;
  const update = () => {
    const q = $('#query').value.trim().toLowerCase(),
      s = review ? 'review' : $('#status').value;
    $('#results').innerHTML = reportRows(
      state.reports.filter(
        (r) =>
          (!s || r.status === s) &&
          `${r.title} ${r.department} ${r.period} ${period(r.period)}`.toLowerCase().includes(q),
      ),
    );
  };
  $('#query').oninput = update;
  if (!review) $('#status').onchange = update;
  update();
  if (!review) {
    const archived = state.jobs.filter(
      (j) => ['tech', 'admin'].includes(j.scenario) && j.status === 'completed',
    );
    if (archived.length)
      page.insertAdjacentHTML(
        'beforeend',
        h`<section class="panel">${heading('示例定稿', link('./quick.html', '示例工作区'))}${archived.map((j) => h`<div class="row archive"><a href="${jobUrl(j)}">${jobTitle(j)}<small>${time(j.created_at)}</small></a>${action('#import-task/' + j.id, '编辑副本', 'edit', 'compact')}</div>`)}</section>`,
      );
  }
}
let listing = 0;
async function showJobs(view = 'all', before = 0) {
  const target = $('#jobs-page'),
    serial = ++listing;
  if (!target) return;
  const result = await api(`jobs?view=${encodeURIComponent(view)}&before=${before}`);
  if (serial !== listing || !target.isConnected) return;
  const html = result.jobs.map(
    (j) =>
      h`<div class="job-with-log">${jobRows([j])}${btn('trace', '协作记录', 'flow', 'compact', j.id)}</div>`,
  );
  if (before) target.insertAdjacentHTML('beforeend', h`${html}`);
  else
    target.innerHTML = html.length
      ? h`${html}`
      : wrap('此分类暂无任务', '可以切换到全部任务，或在智能建报中起草一份报告。');
  target.dataset.paged = before ? 'yes' : 'no';
  $('#more-jobs').innerHTML = result.before
    ? btn('olderJobs', '加载更早的任务', 'down', 'bare', result.before)
    : '';
}
function agentPage() {
  const roles = [
    ['Manager', '确认需求，验收最终内容'],
    ['Planner', '制定写作计划，选择依据'],
    ['Data', '核对统计和分析边界'],
    ['Writer', '撰写正文，按意见修订'],
    ['Checker', '审查数据和语义'],
  ];
  page.innerHTML = h`${title('智能体协作', 'OpenClaw · 单队列顺序处理。执行模型任务需要本机网关。', action('./quick.html', '双场景演示', 'play', 'primary'))}<div class="role-strip">${roles.map(([name, text], i) => h`<div><small>0${i + 1}</small><h3>${name}</h3><p>${text}</p></div>`)}</div><section class="panel">${heading('任务记录', btn('reloadJobs', '刷新', 'clock', 'compact'))}<div class="tools"><select id="jobs-view" aria-label="筛选任务">${Object.entries({ all: '全部任务', author: '智能建报', awaiting: '待确认大纲', active: '排队和执行中', failed: '未完成' }).map(([v, t]) => option(v, t, 'all'))}</select>${action('#write', '智能建报', 'spark', 'bare')}</div><div id="jobs-page" aria-live="polite"></div><div id="more-jobs"></div></section>`;
  $('#jobs-view').onchange = (e) => showJobs(e.target.value).catch(problem);
  return showJobs();
}
function search() {
  dialog(
    '搜索工作空间',
    h`<input type="search" id="global" placeholder="输入报告标题、资料名或部门" aria-label="关键词"><div id="matches"></div>`,
  );
  const q = $('#global');
  q.focus();
  q.oninput = () => {
    const key = q.value.trim().toLowerCase();
    const docs = state.reports.filter((r) =>
      (r.title + r.department + r.period).toLowerCase().includes(key),
    );
    const data = state.datasets.filter((s) =>
      (s.name + kinds[s.kind] + Object.keys(s.scopes).join(' ')).toLowerCase().includes(key),
    );
    $('#matches').innerHTML =
      h`${action('#knowledge', '在文档知识库检索原文', 'search', 'result')}<h3>报告 · ${docs.length}</h3>${docs.slice(0, 10).map((r) => action('#edit/' + r.id, r.title, 'doc', 'result'))}<h3>资料 · ${data.length}</h3>${data.slice(0, 10).map((s) => btn('source', s.name, 'sheet', 'result', s.id))}`;
  };
  q.oninput();
}
function help() {
  location.hash = '#guide';
}

function guidePage() {
  page.innerHTML = h`${title('使用指南', '按四个阶段完成从原始资料核对到独立审核定稿的完整工作流。', action('#write', '开始智能建报', 'spark', 'primary'))}<div class="guide-page-grid"><section class="guide-step-card"><b>01</b><h2>准备资料</h2><p>在数据中心导入表格并完成字段映射，在文档知识库导入制度、纪要和周报。用关键词检索上下文，选入摘录。未选入的原文不会发送给模型。</p><div class="guide-card-actions">${action('#data','打开表格数据','database','bare')} ${action('#knowledge','打开文档知识库','doc','bare')}</div></section><section class="guide-step-card"><b>02</b><h2>生成初稿</h2><p>在智能建报填写部门、期间和写作重点，检查核算预览，选择本地规则、本机模型或五角色协作。确认大纲后才会生成正文。</p><div class="guide-card-actions">${action('#write','进入智能建报','spark','bare')}</div></section><section class="guide-step-card"><b>03</b><h2>编辑与批注</h2><p>编辑器支持正文、表格、批注、成品对照和选区改写。保存版本后再进行排版与导出，PDF、Word 和 Markdown 按同一版本生成。</p><div class="guide-card-actions">${action('#reports','打开报告中心','doc','bare')}</div></section><section class="guide-step-card"><b>04</b><h2>审核与定稿</h2><p>${session.team ? '作者授权独立审核人后送审，审核人退回或通过，定稿后正文只读。' : '保存后可以比较版本、提交审核并定稿。'}提交前核对统计口径、引文来源和允许披露范围。</p><div class="guide-card-actions">${action('#review', session.team ? '打开我的待办' : '打开待审核','check','bare')}</div></section></div><div class="guide-info-grid"><section class="panel"><h2>模型引擎与隐私边界</h2><div class="guide-engine"><div><strong>本地规则</strong><span>不调用模型，资料留在本机</span></div><div><strong>本机模型</strong><span>只发送到本机 Ollama</span></div><div><strong>在线服务</strong><span>先确认范围，可能产生费用</span></div></div>${action('#models','管理模型与服务','device','primary')}</section><section class="panel"><h2>常用快捷键与演示入口</h2><dl class="guide-shortcuts"><div><dt>Ctrl+K</dt><dd>全局搜索</dd></div><div><dt>Ctrl+S</dt><dd>保存版本</dd></div><div><dt>Ctrl+B</dt><dd>加粗选中文本</dd></div><div><dt>Ctrl+Z / Ctrl+Y</dt><dd>撤销 / 重做</dd></div></dl>${action('./quick.html','课程季报演示','play','bare')}</section></div>`;
}
function syncCounts() {
  for (const [sel, n] of [
    [
      '#review-count',
      state.reports.filter(session.team ? needsMe : (r) => r.status === 'review').length,
    ],
    ['#running-count', state.jobs.filter(running).length],
    ['#cycle-count', state.blocked],
  ])
    $(sel).textContent = n || '';
}
function toggle(on) {
  if (document.body.classList.contains('nav-open') === on) return;
  document.body.classList.toggle('nav-open', on);
  $('#shade').hidden = !on;
  $('#shell').inert = on;
  $('#menu').setAttribute('aria-expanded', String(on));
  if (on) $('#rail .create').focus();
  else $('#menu').focus({ preventScroll: true });
}
$('#menu').onclick = () => toggle(!document.body.classList.contains('nav-open'));
$('#shade').onclick = () => toggle(false);
window.addEventListener('resize', () => {
  if (document.body.classList.contains('nav-open') && !$('#menu').offsetWidth) toggle(false);
});
async function refresh() {
  Object.assign(state, await api('workspace'));
  syncCounts();
}
async function route() {
  if ((dirty() || planDirty()) && !confirm('尚有未保存的修改，确定要离开当前报告吗？')) {
    history.replaceState(null, '', previousHash || location.pathname);
    return;
  }
  previousHash = location.hash;
  releaseEditor();
  leaveAuthor();
  clearInterval(timer);
  toggle(false);
  modal.close();
  $('#toast').hidden = true;
  const n = ++cycle;
  const [name = 'home', id, job] = location.hash.slice(1).split('/');
  current = Object.hasOwn(nav, name) ? name : 'home';
  document.body.classList.toggle('editing', current === 'edit');
  const feeds = current === 'cycles' && id === 'feeds';
  const selected = feeds ? 'cycles/feeds' : current === 'edit' ? 'reports' : current;
  all('#rail a[href]:not(.logo)').forEach((a) => {
    const active = a.hash === '#' + selected;
    a.classList.toggle('selected', active);
    if (active) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
  });
  const label = feeds ? '台账连接' : current === 'models' && id === 'add' ? '添加服务' : nav[current];
  $('#crumb').innerHTML = h`<a href="#home">工作空间</a>${icon('right')}${current === 'models' && id === 'add' ? h`<a href="#models">模型与服务</a>${icon('right')}` : ''}<strong>${label}</strong>`;
  document.title = label + ' · 协作笺';
  window.scrollTo(0, 0);
  page.innerHTML = h`<p>正在加载…</p>`;
  try {
    if (!['models', 'writing', 'guide'].includes(current)) await refresh();
    if (n !== cycle) return;
    switch (current) {
      case 'home':
        dashboard();
        break;
      case 'reports':
      case 'review':
        if (current === 'review' && session.team) inbox(id);
        else library(current === 'review', id);
        break;
      case 'members':
        await membersPage();
        break;
      case 'agents':
        await agentPage();
        if (n !== cycle) return;
        break;
      case 'cycles':
        await cyclesPage(id, refresh);
        break;
      case 'knowledge':
        knowledgePage();
        break;
      case 'models':
        await modelsPage(id === 'add');
        break;
      case 'writing':
        await writingPage();
        break;
      case 'guide':
        guidePage();
        break;
      case 'data':
        dataCenter();
        break;
      case 'templates':
        page.innerHTML = h`${title('模板中心', '模板保存章节顺序和资料类型，每次创建时重新选择数据。', action('#new/manual', '自定义报告', 'plus', 'primary'))}${examples()}<div class="covers library">${templates([...catalog, ...state.templates])}</div>`;
        break;
      case 'write':
        await authorPage(id, refresh);
        break;
      case 'new':
        if (!id) writingOptions();
        else if (id === 'blank') blankReport();
        else newReport(id === 'manual' ? undefined : id, job);
        break;
      case 'edit': {
        const doc = await api('reports/' + encodeURIComponent(id));
        if (n === cycle) editor(doc, job, refresh);
        break;
      }
      case 'import-task': {
        const doc = await api('reports/from-task/' + encodeURIComponent(id), 'POST');
        if (n === cycle) location.replace('#edit/' + doc.id);
        break;
      }
    }
    if (session.team && current === 'review')
      timer = setInterval(async () => {
        if (document.hidden || modal.open) return;
        const old = JSON.stringify(state.reports);
        try {
          await refresh();
          if (n === cycle && old !== JSON.stringify(state.reports)) inbox(id);
        } catch (error) {
          problem(error);
        }
      }, 12000);
    if (['home', 'agents'].includes(current) && state.jobs.some(running))
      timer = setInterval(async () => {
        try {
          await refresh();
          if (n !== cycle) return;
          if (current === 'home') {
            const summary = $('#home-jobs');
            const active = state.jobs.filter(running);
            if (!active.length && !$('#home-prompt')?.value && !page.contains(document.activeElement)) dashboard();
            else if (summary && !summary.contains(document.activeElement))
              summary.innerHTML = jobRows((active.length ? active : state.jobs).slice(0, 3));
          } else if ($('#jobs-page')?.dataset.paged === 'no') await showJobs($('#jobs-view').value);
          if (!state.jobs.some(running)) clearInterval(timer);
        } catch {
          clearInterval(timer);
          toast('无法刷新任务，请重新查询。');
        }
      }, 4000);
  } catch (e) {
    page.innerHTML = h`<div class="panel">${heading('暂时无法打开', icon('alert'))}<p>${e.message}</p>${btn('refresh', '重新查询', 'clock')}</div>`;
  }
}
const actions = {
  createExample: async (id) => {
    const report = await api('examples/' + id, 'POST');
    if (current === 'templates') location.hash = '#edit/' + report.id;
  },
  monthRows: (id, el) =>
    previewSource(
      id,
      $('#dept')?.value || state.reports.find((r) => r.id === location.hash.split('/')[1])?.department,
      el.dataset.period,
    ),
  close: () => modal.close(),
  refresh: route,
  refreshInference,
  reloadJobs: () => showJobs($('#jobs-view').value),
  olderJobs: (before) => showJobs($('#jobs-view').value, before),
  search,
  help,
  providerSettings,
  upload: () => importFile(refresh),
  source: (id) => previewSource(id),
  trace: async (id) => {
    const job = await api('tasks/' + id);
    dialog(
      '协作记录',
      h`${badge(job.status)}<p>${job.prompt}</p>${job.error ? h`<p class="warning">${job.error}</p>` : ''}${log(job)}`,
    );
  },
  ...cycleActions,
  ...composeActions,
  ...editActions,
  ...authorActions,
  ...(session.team ? teamActions : {}),
};
document.addEventListener('click', async (e) => {
  const a = e.target.closest('a');
  if (a) {
    toggle(false);
    if (a.pathname.startsWith('/api/')) {
      e.preventDefault();
      try {
        if (a.origin !== location.origin) throw Error('只允许下载本机文件。');
        const response = await localFetch(a.href);
        if (!response.ok) throw Error((await response.json()).detail);
        const file = document.createElement('a');
        file.href = URL.createObjectURL(await response.blob());
        file.download = decodeURIComponent(
          response.headers.get('content-disposition').split("''").at(-1),
        );
        file.click();
        setTimeout(() => URL.revokeObjectURL(file.href), 30000);
      } catch (error) {
        problem(error);
      }
      return;
    }
    if (modal.open) modal.close();
    return;
  }
  const b = e.target.closest('button[data-action]');
  if (!b || b.disabled) return;
  if (b.closest('#rail')) toggle(false);
  const fn = actions[b.dataset.action];
  if (!fn) return;
  try {
    b.disabled = true;
    await fn(b.dataset.id, b, refresh);
  } catch (ex) {
    problem(ex);
  } finally {
    b.disabled = false;
  }
});
window.addEventListener('hashchange', route);
window.addEventListener('beforeunload', (e) => {
  if (!leavingSession() && (dirty() || planDirty())) {
    e.preventDefault();
    e.returnValue = '';
  }
});
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') toggle(false);
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k' && !modal.open) {
    e.preventDefault();
    search();
  }
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's' && current === 'edit' && !modal.open) {
    e.preventDefault();
    $('[data-action="save"]')?.click();
  }
});
all('[data-icon]').forEach((el) => el.insertAdjacentHTML('afterbegin', icon(el.dataset.icon)));
if (session.team) accountRail();
const legacy = new URL(location.href).searchParams.get('task');
if (legacy) location.replace('./quick.html?task=' + encodeURIComponent(legacy));
else route();
