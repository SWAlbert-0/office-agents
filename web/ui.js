// Only markup created by this tagged template is trusted. Spreadsheet cells, model
// output, form values and filenames always arrive as escaped text.
import { localFetch } from './session.js';
class Markup extends String {}
function escape(v) {
  if (v instanceof Markup) return v.toString();
  if (Array.isArray(v)) return v.map(escape).join('');
  return String(v ?? '').replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c],
  );
}
export const h = (parts, ...args) =>
  new Markup(parts.reduce((s, p, i) => s + p + (i < args.length ? escape(args[i]) : ''), ''));
export const $ = (s, root = document) => root.querySelector(s);
export const all = (s, root = document) => [...root.querySelectorAll(s)];
export const page = $('#page'),
  modal = $('#modal');

modal.addEventListener('close', () => {
  modal.hidden = true;
  modal.className = '';
  modal.innerHTML = '';
});
export const kinds = {
  projects: '项目进度',
  attendance: '人员考勤',
  surveys: '服务满意度',
  services: '服务办理量',
};
export const labels = {
  draft: '草稿',
  review: '待审核',
  final: '已定稿',
  queued: '排队中',
  awaiting: '待确认大纲',
  running: '协作中',
  completed: '已完成',
  failed: '未完成',
};
export const fields = {
  department: '部门',
  date: '日期',
  id: '编号',
  expected: '应出勤人日',
  attended: '实际出勤人日',
  name: '项目名称',
  status: '状态',
  score: '评分',
  count: '服务量',
  category: '业务类别',
};
export const time = (v) =>
  new Date(v).toLocaleString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
export function period(v) {
  if (/^\d{4}-\d{2}-\d{2}$/.test(v))
    return `${v.slice(0, 4)}年${Number(v.slice(5, 7))}月${Number(v.slice(-2))}日`;
  if (v?.includes('-W')) return `${v.slice(0, 4)}年第${Number(v.slice(-2))}周`;
  return v?.includes('Q')
    ? `${v.slice(0, 4)}年第${'一二三四'[v.at(-1) - 1]}季度`
    : v?.includes('-')
      ? `${v.slice(0, 4)}年${Number(v.slice(-2))}月`
      : v
        ? `${v}年`
        : '';
}
const paths = {
  home: 'M3 10 12 3l9 7v10H15v-7H9v7H3z',
  files: 'M8 3h8l5 5v12H8zM16 3v6h5M4 7v15h13M11 13h6M11 16h4',
  database: 'M3 6a9 3 0 1 0 18 0 9 3 0 1 0-18 0M3 6v12a9 3 0 0 0 18 0V6M3 12a9 3 0 0 0 18 0',
  grid: 'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  check: 'M9 5H4v16h16V5h-5M9 3h6v4H9zM8 14l3 3 5-6',
  flow: 'M9 3h6v5H9zM2 16h7v5H2zM15 16h7v5h-7zM12 8v4m-7 4v-4h14v4',
  play: 'M4 4h16v16H4zM10 8l6 4-6 4z',
  plus: 'M12 4v16M4 12h16',
  menu: 'M3 5h18M3 12h18M3 19h18',
  help: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M9 9a3 3 0 1 1 5 2l-2 2v1M12 17h.01',
  search: 'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0M15 15l6 6',
  device: 'M3 4h18v13H3zM12 17v4m-5 0h10',
  close: 'M5 5l14 14M5 19 19 5',
  left: 'M15 6l-6 6 6 6',
  right: 'M9 6l6 6-6 6',
  arrow: 'M3 12h18m-6-6 6 6-6 6',
  upload: 'M4 15v5h16v-5M12 4v12M6 10l6-6 6 6',
  download: 'M4 15v5h16v-5M12 4v12m-6-6 6 6 6-6',
  sheet: 'M5 3h10l4 4v14H5zM8 10h8v7H8zM12 10v7M8 13.5h8',
  doc: 'M5 3h10l4 4v14H5zM14 3v5h5M9 12h6m-6 4h4',
  edit: 'M4 20l5-1L21 7l-4-4L5 15zM14 6l4 4',
  clock: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v6l4 2',
  up: 'M5 15l7-7 7 7',
  down: 'M5 9l7 7 7-7',
  save: 'M4 3h13l4 4v14H4zM8 3v6h8V3M8 21v-7h9v7',
  ok: 'M4 12l5 5L20 6',
  alert: 'M12 3 2 21h20zM12 9v5m0 3v.1',
  spark: 'M10 3c0 6-2 8-8 9 6 1 8 3 8 9 1-6 3-8 8-9-5-1-7-3-8-9ZM19 2v6m-3-3h6',
  link: 'M10 13a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-2 2M14 11a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l2-2',
  copy: 'M9 8h11v13H9zM5 16H4V3h11v1',
  comment: 'M5 4h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H9l-5 4v-4a2 2 0 0 1-1-2V6q0-2 2-2ZM8 9h8M8 13h5',
};
export function icon(name) {
  return h`<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="${paths[name]}"/></svg>`;
}
export const badge = (s) =>
  h`<span class="badge ${s}">${icon({ final: 'ok', failed: 'alert', completed: 'ok', draft: 'edit', review: 'check' }[s] || 'clock')}${labels[s]}</span>`;
export const option = (v, t, current) =>
  h`<option value="${v}" ${v === current ? 'selected' : ''}>${t}</option>`;
export const btn = (action, text, ico, cls = '', id = '') =>
  h`<button type="button" data-action="${action}" data-id="${id}" class="${cls}" title="${text}">${ico ? icon(ico) : ''}<span>${text}</span></button>`;
export const action = (href, text, ico, cls = '') =>
  h`<a class="btn ${cls}" href="${href}">${ico ? icon(ico) : ''}${text}</a>`;
export const title = (name, desc, actions) =>
  h`<div class="page-title"><div><h1>${name}</h1>${desc ? h`<p>${desc}</p>` : ''}</div><div class="actions">${actions}</div></div>`;
export const table = (headers, rows) =>
  h`<div class="table-wrap"><table><thead><tr>${headers.map((s) => h`<th>${s}</th>`)}</tr></thead><tbody>${rows.map((row) => h`<tr>${row.map((c) => h`<td>${c}</td>`)}</tr>`)}</tbody></table></div>`;
export function chart(e) {
  const gaps = e.kind === 'attendance';
  const series = gaps
    ? e.table.map(([label, expected, actual, rate]) => ({ label, value: expected - actual, rate }))
    : e.series;
  const m = gaps ? { label: '应到与实到差额', unit: '人日' } : e.metrics[0],
    max = m.unit === '%' ? 100 : Math.max(...series.map((b) => b.value), 1);
  const caption = e.kind === 'projects' ? '各状态项目数' : m.label;
  const monthly = e.kind !== 'projects' && e.id;
  const mark = (b) =>
    h`<span>${b.label}</span><i><b style="width:${Math.max(0, Math.min(100, (100 * b.value) / max))}%"></b></i><strong>${b.value} ${m.unit}</strong><span role="tooltip">${b.label} · ${gaps ? '出勤率 ' + b.rate + '%，' : ''}${caption} ${b.value} ${m.unit}</span>`;
  return h`<div class="plot" aria-label="${caption}对比"><small>${caption}${monthly ? (e.weekly ? ' · 选择日期核对记录' : ' · 选择月份核对记录') : ''}</small>${series.map((b) => (monthly ? h`<button type="button" class="mark" data-action="monthRows" data-id="${e.id}" data-period="${b.label}">${mark(b)}</button>` : h`<div class="mark" tabindex="0">${mark(b)}</div>`))}</div>`;
}
export const evidence = (e, open = false) =>
  h`<section class="evidence"><div class="row"><strong>${kinds[e.kind]}</strong><small>${e.sample ? '示例 · ' : ''}纳入 ${e.count}${e.total == null ? '' : ` / ${e.total}`} 条</small></div><p>${e.headline}</p>${chart(e)}<p>${e.insight}</p>${e.comparison ? h`<p class="compare">${e.comparison}</p>` : ''}<details ${open ? 'open' : ''}><summary>统计明细与口径</summary>${table(e.headers, e.table)}<small>${e.note}${e.provenance ? ' ' + e.provenance : ''}</small></details></section>`;
let timer;
export function toast(text) {
  const el = $('#toast');
  el.textContent = text;
  el.hidden = false;
  clearTimeout(timer);
  timer = setTimeout(() => (el.hidden = true), 3800);
}
export function dialog(name, content, wide = false) {
  modal.hidden = false;
  modal.className = wide ? 'wide' : '';
  modal.innerHTML = h`<div class="row modal-title"><h2 id="modal-title">${name}</h2><button data-action="close" aria-label="关闭">${icon('close')}</button></div><div class="modal-body">${content}</div><p role="alert" id="dialog-error" hidden></p>`;
  if (!modal.open) modal.showModal();
  modal.scrollTop = 0;
}
export function problem(e) {
  const target = $('#dialog-error');
  if (modal.open && target) {
    target.hidden = false;
    target.textContent = e.message;
    target.scrollIntoView({ block: 'nearest' });
  } else toast(e.message);
}
export async function api(url, method = 'GET', body) {
  const file = body instanceof File;
  const res = await localFetch('/api/' + url, {
    method,
    cache: 'no-store',
    headers: body ? { 'Content-Type': file ? 'application/octet-stream' : 'application/json' } : {},
    body: file ? body : JSON.stringify(body),
  }).catch(() => {
    throw Error('无法连接本机服务。请检查服务状态后重试。');
  });
  const json = await res.json().catch(() => null);
  if (!res.ok || !json)
    throw Object.assign(Error(typeof json?.detail === 'string' ? json.detail : '请求未完成，请重试。'), {
      status: res.status,
    });
  return json;
}
export const state = { datasets: [], reports: [], templates: [], jobs: [] };
export const heading = (name, more) => h`<div class="row section-title"><h2>${name}</h2>${more}</div>`;
export const link = (href, label) => h`<a class="more" href="${href}">${label}${icon('right')}</a>`;
export const names = {
  manager: '需求与验收',
  planner: '规划大纲',
  data: '核对资料',
  writer: '撰写修订',
  checker: '独立审核',
};
export function log(job) {
  return h`<ol class="log">${job.events.map((e) => h`<li><b>${names[e.agent] || e.agent}</b> <small>${time(e.time)}</small><p>${e.message}</p>${e.details?.relay_ms != null ? h`<small>准备 ${e.details.prepare_ms} ms · 交接 ${e.details.relay_ms} ms</small>` : ''}</li>`)}</ol>`;
}
