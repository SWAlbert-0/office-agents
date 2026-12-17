import { renderMarkdown } from './markdown.js';

const $ = (id) => document.getElementById(id);
const prompts = {
  tech: '生成2026年第二季度技术部工作汇报，包含项目进度、人员考勤、成果统计，格式为Markdown，导出为PDF',
  admin: '生成2026年第一季度行政部工作汇报，重点突出行政服务满意度，格式为Markdown',
};
const roles = new Map([
  ['manager', ['需求协调', 'Manager']],
  ['planner', ['大纲规划', 'Planner']],
  ['data', ['数据整理', 'Data']],
  ['writer', ['报告撰写', 'Writer']],
  ['checker', ['审核校验', 'Checker']],
]);
const states = {
  queued: '排队中',
  running: '协作中',
  completed: '已完成',
  failed: '失败',
  draft: '待提交',
};
const records = new Map();
let selected = null;
let sending = false;
let lastTrace = '';
const pending = (task) => ['queued', 'running'].includes(task?.status);
const rework = (event) =>
  /返工|退回|驳回|重写|重新撰写|审核未通过|审核不通过|要求修改|补正/.test(event.message) &&
  !/无需返工|未返工|返工次数[：: ]*0/.test(event.message);

function node(tag, text, cls) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (cls) el.className = cls;
  return el;
}
function icon(name) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  const use = document.createElementNS(svg.namespaceURI, 'use');
  use.setAttribute('href', '#i-' + name);
  svg.classList.add('icon');
  svg.setAttribute('aria-hidden', 'true');
  svg.append(use);
  return svg;
}
function badge(status) {
  return node('span', states[status] || '未知', `badge ${status}`);
}
function date(value, clock = false) {
  const d = new Date(value);
  return Number.isNaN(+d)
    ? ''
    : d.toLocaleString(
        'zh-CN',
        clock
          ? { timeStyle: 'medium', hour12: false }
          : { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false },
      );
}
function notice(text = '') {
  $('notice').textContent = text;
  $('notice').hidden = !text;
}
async function request(path = '', init = {}) {
  let response;
  try {
    response = await fetch('/api/tasks' + path, {
      ...init,
      cache: 'no-store',
      signal: AbortSignal.timeout(20000),
    });
  } catch {
    throw new Error('无法连接任务服务，请检查网络后重试。');
  }
  const body = await response.json().catch(() => null);
  if (!response.ok)
    throw new Error(
      typeof body?.detail === 'string' ? body.detail : `请求失败（${response.status}）`,
    );
  if (!body) throw new Error('任务服务返回了无效数据。');
  return body;
}

function history() {
  $('total').textContent = records.size || '';
  const list = [...records.values()].sort(
    (a, b) => new Date(b.created_at) - new Date(a.created_at),
  );
  const currentFocus = $('history').contains(document.activeElement)
    ? document.activeElement.dataset.id
    : null;
  const fragment = document.createDocumentFragment();
  if (!list.length) fragment.append(node('p', '还没有生成记录'));
  for (const task of list) {
    const btn = node('button');
    btn.dataset.id = task.id;
    btn.title = task.prompt;
    if (selected === task.id) btn.setAttribute('aria-current', 'page');
    const meta = node('small', date(task.created_at));
    meta.append(badge(task.status));
    btn.append(node('strong', task.prompt), meta);
    btn.onclick = () => select(task.id);
    fragment.append(btn);
  }
  $('history').replaceChildren(fragment);
  if (currentFocus)
    [...$('history').children]
      .find((el) => el.dataset.id === currentFocus)
      ?.focus({ preventScroll: true });
}

function timeline(task) {
  const events = task?.events ?? [];
  const signature = JSON.stringify([task?.id, task?.status, events]);
  if (signature === lastTrace) return;
  const sameTask = $('events').dataset.id === String(task?.id);
  lastTrace = signature;
  const seen = new Set(events.map((e) => e.agent));
  const last = events.at(-1);
  const returned = events.some(rework);
  $('rounds').textContent = returned ? '含返工记录' : '5 个智能体';
  $('rounds').classList.toggle('return', returned);
  $('roles').replaceChildren();
  for (const [key, [title, name]] of roles) {
    const li = node('li');
    const symbol = node('span', undefined, `role-icon ${key}`);
    symbol.append(icon(key === 'writer' ? 'edit' : key));
    const label = node('div');
    label.append(node('strong', title), node('small', name));
    let [text, cls] = seen.has(key) ? ['已参与', 'done'] : ['等待中', ''];
    if (last?.agent === key) {
      if (task.status === 'failed') [text, cls] = ['已中断', 'failed'];
      else if (pending(task))
        [text, cls] = rework(last) ? ['返工中', 'return'] : ['最新动态', 'active'];
    }
    if (!task) text = '待命';
    else if (!pending(task) && !seen.has(key)) text = '无记录';
    li.append(symbol, label, node('span', text, `stage ${cls}`));
    $('roles').append(li);
  }
  $('trace').hidden = !events.length;
  const log = $('events');
  const follow = !sameTask || log.scrollHeight - log.scrollTop - log.clientHeight < 35;
  const scroll = log.scrollTop;
  const entries = events.map((event) => {
    const row = node('li');
    const feedback = rework(event);
    const label = node(
      'strong',
      (roles.get(event.agent)?.[1] ?? '系统') + (feedback ? ' · 返工' : ''),
    );
    if (feedback) row.className = 'return';
    label.append(node('time', date(event.time, true)));
    row.append(label, document.createTextNode(event.message));
    return row;
  });
  log.replaceChildren(...entries);
  log.dataset.id = task?.id;
  log.scrollTop = follow ? log.scrollHeight : scroll;
}

function preview(task) {
  $('downloads').replaceChildren();
  for (const [kind, label] of [
    ['md', 'Markdown'],
    ['pdf', 'PDF'],
  ]) {
    const file = task?.files?.[kind];
    if (typeof file !== 'string' || !file) continue;
    let url;
    try {
      url = new URL(file, document.baseURI);
    } catch {
      continue;
    }
    if (
      !/^https?:$/.test(url.protocol) ||
      url.origin !== location.origin ||
      url.username ||
      url.password
    )
      continue;
    const link = node('a', label);
    link.prepend(icon('download'));
    link.href = url.href;
    link.download = '';
    link.setAttribute('aria-label', '下载 ' + label);
    $('downloads').append(link);
  }
  const failed = task?.status === 'failed';
  const source = failed ? '' : task?.markdown || '';
  $('markdown').hidden = !source;
  $('empty').hidden = !!source;
  $('empty').classList.toggle('error', failed);
  if (source) renderMarkdown($('markdown'), source);
  else {
    $('markdown').replaceChildren();
    const blank = {
      draft: ['等待生成汇报', '填写上方需求，五位智能体将协作完成汇报。'],
      queued: ['任务正在排队', '开始后将自动更新协作进度。'],
      running: ['正在协作生成汇报', '可查看事件时间线，报告完成后将在这里显示。'],
      failed: ['汇报生成失败', task?.error || '请检查需求后编辑并新建。'],
      completed: ['暂无可预览内容', '请查看下载文件或稍后重新打开任务。'],
    }[task?.status ?? 'draft'];
    $('empty-title').textContent = blank[0];
    $('empty-body').textContent = blank[1];
  }
}
function render() {
  const task = records.get(selected);
  $('compose').hidden = !!task;
  $('summary').hidden = !task;
  $('request').textContent = task?.prompt ?? '';
  $('meta').textContent = task ? `${date(task.created_at)} 创建 · 任务 ${task.id}` : '';
  const state = task?.status ?? 'draft';
  if ($('status').dataset.state !== state) {
    $('status').dataset.state = state;
    $('status').replaceChildren(badge(state));
  }
  timeline(task);
  preview(task);
  history();
}

function drawer(open) {
  document.body.classList.toggle('drawer', open);
  $('shade').hidden = !open;
  $('open-menu').setAttribute('aria-expanded', String(open));
  $('sidebar').inert = !open && matchMedia('(max-width:950px)').matches;
  document.querySelector('main').inert = open;
  if (open) $('close-menu').focus();
  else $('open-menu').focus();
}
function select(id) {
  if (sending) return;
  selected = id;
  notice();
  drawer(false);
  render();
  window.scrollTo(0, 0);
  if (id !== null) refresh(id);
}
function draft(text) {
  select(null);
  $('prompt').value = text;
  $('prompt').focus();
}
const inFlight = new Set();
async function refresh(id) {
  if (inFlight.has(id)) return;
  inFlight.add(id);
  try {
    const task = await request('/' + encodeURIComponent(id));
    records.set(id, task);
    if (id === selected) {
      notice();
      render();
    } else history();
  } catch (err) {
    if (id === selected) notice(err.message);
  } finally {
    inFlight.delete(id);
  }
}
async function load() {
  try {
    const tasks = await request();
    for (const task of tasks) if (!records.has(task.id)) records.set(task.id, task);
    history();
  } catch (err) {
    const retry = node('button', '重新加载');
    retry.onclick = load;
    $('history').replaceChildren(node('p', err.message), retry);
  }
}
$('compose').onsubmit = async (event) => {
  event.preventDefault();
  if (sending) return;
  const prompt = $('prompt').value.trim();
  if (!prompt) {
    notice('请输入汇报需求。');
    $('prompt').focus();
    return;
  }
  sending = true;
  notice();
  const buttons = [...$('compose').querySelectorAll('button,textarea'), $('new')];
  buttons.forEach((el) => (el.disabled = true));
  $('submit').firstChild.textContent = '提交中…';
  try {
    const task = await request('', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ prompt }),
    });
    records.set(task.id, task);
    selected = task.id;
    render();
  } catch (err) {
    notice(err.message);
  } finally {
    sending = false;
    buttons.forEach((el) => (el.disabled = false));
    $('submit').firstChild.textContent = '生成汇报';
  }
};
for (const btn of document.querySelectorAll('[data-example]'))
  btn.onclick = () => draft(prompts[btn.dataset.example]);
$('new').onclick = () => draft('');
$('reuse').onclick = () => draft(records.get(selected).prompt);
$('open-menu').onclick = () => drawer(true);
$('shade').onclick = $('close-menu').onclick = () => drawer(false);
window.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && !$('shade').hidden) drawer(false);
});
matchMedia('(max-width:950px)').onchange = () => drawer(false);
render();
load();
setInterval(() => {
  for (const task of records.values()) if (pending(task)) refresh(task.id);
}, 2000);
