import {
  h,
  $,
  all,
  icon,
  btn,
  action,
  badge,
  fields,
  kinds,
  period,
  time,
  page,
  modal,
  api,
  dialog,
  toast,
  problem,
  title,
  heading,
  link,
  option,
  table,
} from './ui.js';
import { guessKind, mappingFields, previewSource } from './compose.js';
import { session } from './session.js';
import { arrangement, bindWorkflow, readWorkflow, showRoutine, workflowFields } from './routines.js';

let registry,
  calendar,
  plan,
  refresh,
  ticket = 0;
const feed = (id) => registry.items.find((f) => f.id === id);
const route = () => 'schedules/' + plan.id;
const current = () => ({ version: plan.version, period: plan.period });
const nameOf = { week: '周报', month: '月报', quarter: '季报' };
const freq = (p) => (p.includes('Q') ? 'quarter' : p.includes('W') ? 'week' : 'month');
const measures = {
  projects: '已完成项目数（个）',
  attendance: '出勤率（%）',
  surveys: '满意度（%）',
  services: '服务量（次）',
};
const controls = (label, key) =>
  h`<div class="actions end">${btn('close', '取消')}${btn(key, label, 'ok', 'primary')}</div>`;
const warning = (text) => h`<div class="cycle-warning">${icon('alert')}<span>${text}</span></div>`;
const selectFile = h`<input type="file" id="ledger-file" accept=".csv,.tsv,.txt,.xlsx">`;
const when = (p) => `${p.due.slice(0, 10)} ${p.due.slice(11, 16)}`;
const stateText = (p) =>
  p.blocked
    ? '等待处理'
    : p.active
      ? p.ready && p.due.slice(0, 10) < calendar.today
        ? '待补跑'
        : '自动生成'
      : '仅手动';
const label = (p) =>
  h`<strong class="cycle-status ${p.blocked ? 'attention' : ''}">${icon(p.blocked ? 'alert' : p.active ? 'clock' : 'edit')}${stateText(p)}</strong>`;
const stamp = (p) =>
  h`<div class="period-stamp"><small>${p.slice(0, 4)} 年</small><strong>${p.includes('Q') ? p.slice(4) : p.includes('W') ? p.slice(5) : p.slice(-2) + ' 月'}</strong></div>`;
const sources = (item) => item.feeds.map((fid) => feed(fid)?.name).join('、');
const tabs = (which) =>
  h`<div class="cycle-tabs"><a href="#cycles" ${which === 'plans' ? h`aria-current="page"` : ''}>报表计划 <b>${calendar.items.length}</b></a><a href="#cycles/feeds" ${which === 'feeds' ? h`aria-current="page"` : ''}>数据连接 <b>${registry.items.length}</b></a></div>`;
const fileActions = (f) =>
  h`<div class="actions">${btn('feedHistory', '快照记录', 'clock', 'bare', f.id)}${btn('renewFeed', f.filename ? '立即同步' : '上传新版', f.filename ? 'database' : 'upload', 'compact', f.id)}</div>`;
const infoLine = (f) =>
  h`<small>${kinds[f.kind]} · v${f.version} · ${f.count} 条 · ${f.filename ? '生成前同步' : '手动上传'}</small>`;

function feedList() {
  return h`<section class="panel cycle-register">${heading('连接的台账', btn('addFeed', '新建连接', 'plus', 'primary'))}
 <p>每次提供完整文件。列顺序可以变化，列名和业务含义需保持一致。旧报告仍使用生成时的快照。</p>
 ${registry.items.map((f) => h`<div class="feed-row"><div class="file-icon">${icon(f.tab ? 'database' : 'sheet')}</div><div><strong>${f.name}</strong>${infoLine(f)}</div><div>${f.file}${f.tab ? ' · ' + f.tab : ''}<small>${f.start} 至 ${f.end}</small></div>${fileActions(f)}</div>`)}
 ${!registry.items.length ? h`<div class="cycle-intro"><h3>按期接收业务台账</h3><p>可以上传 Excel 或 CSV。需要自动更新时，在服务的数据目录内投递同名文件或 SQLite 快照。</p></div>` : ''}</section>`;
}
function planList() {
  const rows = calendar.items;
  if (!rows.length)
    return h`<section class="panel cycle-register"><div class="cycle-onboard">${stamp(calendar.last.month)}<div><h2>${registry.items.length ? '选择台账，安排第一期报告' : '先连接一份会更新的台账'}</h2><p>${registry.items.length ? '设置部门、周期、分析重点和预警线。可先手动生成，核对后再打开自动生成。' : '导入一次并保存列名，下期只需更新整份台账。支持逐日数据的周报、月报和季报。'}</p>${registry.items.length ? btn('addPlan', '新建计划', 'plus', 'primary') : btn('addFeed', '连接台账', 'link', 'primary')}</div></div>
 <div class="cycle-steps">${[
   ['sheet', '更新台账', '手动上传新版，或从本机投递目录读取。'],
   ['clock', '按期起草', '比较近六期、去年同期和目标，缺数据时暂停。'],
   ['check', '人工确认', '核对跟进事项，在编辑器中修改、送审和导出。'],
 ].map(([i, n, t]) => h`<div>${icon(i)}<h3>${n}</h3><small>${t}</small></div>`)}</div></section>`;
  return h`<section class="panel cycle-register">${heading('下一期安排', btn('addPlan', '新建计划', 'plus', 'primary'))}${rows.map((p) => h`<a class="cycle-row" href="#cycles/${p.id}">${stamp(p.period)}<div><strong>${p.name}</strong><small>${p.department} · ${nameOf[freq(p.period)]} · 已生成 ${p.count} 期</small><small>${sources(p)}</small></div><div>${label(p)}<small>${p.blocked || (p.active ? when(p) + ' 北京时间' : p.ready ? '本期已结束，可生成草稿' : '统计期尚未结束')}</small></div>${icon('right')}</a>`)}</section>`;
}

function plot(m) {
  const max = m.unit === '%' ? 100 : Math.max(1, m.target || 0, ...m.points.map((p) => p.value || 0));
  const tick = (p, i) =>
    h`<small><span class="axis-long">${p}</span><span class="axis-short">${p.includes('-W') ? p.slice(5) : p.includes('Q') ? p.slice(4) : Number(p.slice(-2)) + '月'}${!i || p.slice(0, 4) !== m.points[i - 1].period.slice(0, 4) ? h`<span>${p.slice(0, 4)}</span>` : ''}</span></small>`;
  return h`<div class="cycle-plot" aria-label="${m.label}近六期对比，单位${m.unit}">${m.points.map((p, i) => h`<div tabindex="0" class="period-mark ${i === 5 ? 'latest' : ''}" aria-label="${p.period} ${p.value == null ? '无可比数据' : p.value + m.unit}"><span class="plot-column">${p.value == null ? h`<em>缺数</em>` : h`<b style="height:${(p.value / max) * 100}%"></b><span>${p.value}</span>`}</span>${tick(p.period, i)}<span role="tooltip">${period(p.period)} · ${p.value == null ? '无可比数据' : m.label + ' ' + p.value + m.unit}</span></div>`)}${m.target ? h`<i aria-hidden="true" class="goal-line" style="top:${147 - (119 * m.target) / max}px"></i>` : ''}</div>`;
}
const delta = (m, k) =>
  m[k] == null
    ? m[k === 'mom' ? 'base' : 'annual'] === 0
      ? '基数为零'
      : '无可比值'
    : (m[k] > 0 ? '+' : '') + m[k] + m.change_unit;
function analysisView(info, p) {
  const keys = Object.keys(info.metrics);
  return h`<section class="panel analysis-ledger">${heading('近六期对照', h`<small>${p} · ${plan.department}</small>`)}
 ${keys.length > 1 ? h`<div class="metric-switch">${keys.map((k, i) => h`<button data-action="metricView" data-id="${k}" aria-pressed="${!i}">${info.metrics[k].label}</button>`)}</div>` : ''}
 ${keys.map((k, i) => {
   const m = info.metrics[k],
     f = info.sources.find((s) => s.kind === k);
   return h`<div data-metric="${k}" ${i ? 'hidden' : ''}>
   <div class="metric-reading"><div><small>${period(p)} · ${m.label}</small><strong>${m.value}<span> ${m.unit}</span></strong></div><div><small>环比</small><b>${delta(m, 'mom')}</b></div><div><small>同比</small><b>${delta(m, 'yoy')}</b></div><div><small>目标完成度</small><b>${m.progress == null ? '未设目标' : m.progress + '%'}</b></div></div>
   ${plot(m)}
   <div class="metric-caption"><small>同一快照 · ${m.year_key} ${m.annual == null ? '无可比值' : m.annual + m.unit}${m.target != null ? h` <span class="goal-caption">目标 ${m.target}${m.unit}</span>` : ''}</small>${btn('cycleRows', '核对 ' + f.name + ' v' + f.version, 'link', 'bare', f.source)}</div>
   ${m.alerts.map(warning)}
   <details><summary>查看各期数值与口径</summary><small>前五期和去年同期均按本次台账重算。数量按增减比例，百分率按百分点差。缺数不按零计算。环比绝对变化达到 ${info.threshold}${m.change_unit} 时提示。</small>${table(
     ['期间', m.label + '（' + m.unit + '）', '原始记录'],
     [...m.points, { period: m.year_key, value: m.annual }].map((x) => [
       x.period,
       x.value ?? '缺少可比值',
       btn('cycleRows', '查看', 'sheet', 'bare', f.source + '|' + x.period),
     ]),
   )}</details></div>`;
 })}</section>`;
}
function followPanel() {
  const pending = plan.tasks.filter((t) => !t.done),
    resolved = plan.tasks.filter((t) => t.done);
  const row = (t) =>
    h`<div class="tracking-row"><span>${t.text}</span>${btn('toggleFollow', t.done ? '重新跟进' : '完成', t.done ? 'clock' : 'ok', 'bare', t.id)}</div>`;
  return h`<section class="panel">${heading('跨期跟进 · ' + pending.length, btn('newFollow', '登记事项', 'plus', 'bare'))}<small>未完成事项会写入以后生成的草稿。完成后不再带入，旧报告不变。</small>${pending.map(row)}${resolved.length ? h`<details><summary>已完成 ${resolved.length} 项</summary>${resolved.map(row)}</details>` : ''}</section>`;
}
function planDetail() {
  const generated = plan.history.filter((r) => r.doc);
  const items = plan.feeds.map(feed);
  const available = plan.preview;
  const first = available ? plan.period : generated[0]?.period;
  const resolved = plan.blocked && available && items.every((f) => !f.filename);
  const needsInput = plan.ready && !resolved && (plan.missing || plan.blocked);
  const generate = resolved
    ? items.length === 1
      ? `用台账 v${items[0].version} 生成草稿`
      : '用当前台账生成草稿'
    : plan.blocked
      ? '重试本期'
      : '生成本期草稿';
  const tools = items.map((f) =>
    btn(
      'renewFeed',
      (f.filename ? '同步' : '更新') + ' · ' + f.name,
      f.filename ? 'database' : 'upload',
      'compact',
      f.id,
    ),
  );
  return h`<div class="cycle-back">${link('#cycles', '全部计划')}${icon('right')}${plan.department} · ${nameOf[freq(plan.period)]}</div>
 ${title(plan.name, '', h`${btn('refresh', '刷新', 'clock', 'compact')}${btn('editPlan', '调整规则', 'edit', 'compact')}`)}
 <section class="cycle-due">${stamp(plan.period)}<div><div class="actions"><h2>待生成 · ${period(plan.period)}</h2>${resolved ? h`<strong class="cycle-status">${icon('ok')}可重试</strong>` : label(plan)}</div>
 <small>${plan.active ? '计划时间 ' + when(plan) + '（北京时间）' : '自动生成已关闭'} · ${plan.ready ? '统计期已结束' : '统计期尚未结束'}</small>
 ${needsInput ? warning(plan.blocked ? '上次未生成 · ' + plan.blocked : plan.missing) : ''}
 ${resolved ? h`<div class="cycle-ready">${items.map((f) => f.name + ' v' + f.version).join('、')} 已就绪，可生成本期草稿。</div>` : plan.blocked ? h`<small>补齐后手动重试，成功后才进入下一期。${available ? '现有快照可计算，生成前会重读投递目录。' : ''}</small>` : ''}</div>
 <div class="cycle-run">${plan.ready ? h`${btn('makeDraft', generate, 'doc', 'primary')}${btn('skipPeriod', '跳过本期', '', 'bare')}` : h`<small>最早可在 ${plan.due.slice(0, 10)} 生成</small>`}</div><div class="actions quick-ledgers ${needsInput ? 'needs-input' : ''}">${tools}</div>${arrangement(plan, items)}</section>
 <div class="cycle-layout"><div><div id="trend-host" data-period="${first || ''}">${first ? trendPanel(available || generated[0].info, first) : h`<section class="panel">${heading('等待本期数据')}<p>更新右侧台账，完成后在此查看趋势。手动生成也会重新读取投递目录。</p>${action('#cycles/feeds', '管理连接', 'database')}</section>`}</div>
 <section class="panel cycle-history">${heading('生成记录', h`<small>最近 60 期</small>`)}${plan.history.length ? plan.history.map((r) => h`<div class="run-line"><div><strong>${period(r.period)}</strong><small>${r.mode === 'auto' ? '自动' : '手动'} · ${time(r.stamp)}${r.tries > 1 ? h` <span class="retry-count">· 第 ${r.tries} 次</span>` : ''}</small></div>${r.doc ? h`<div>${badge(r.status)}<small>${r.info.sources.map((s) => s.name + ' v' + s.version).join('、')}</small></div><div class="actions">${r.info.workflow ? btn('showRoutine', '查规则', '', 'compact bare', r.period) : ''}${btn('showTrend', '看趋势', '', 'bare', r.period)}${action('#edit/' + r.doc, '打开 v' + r.version, 'right', 'compact')}</div>` : h`<div>${r.state === 'blocked' ? '上次尝试未生成' : '已跳过'}<small>${r.message}</small></div>`}</div>`) : h`<small>第一期生成后，可以在这里查看当期趋势、数据版本和审核状态。</small>`}</section></div>
 <div><section class="panel">${heading('本期台账', link('#cycles/feeds', '管理连接'))}${items.map((f) => h`<div class="cycle-source"><strong>${f.name}</strong>${infoLine(f)}<small>最新记录 ${f.end}</small>${fileActions(f)}</div>`)}</section>${followPanel()}
 <section class="panel">${heading('每期关注', icon('clock'))}<p>${plan.focus || '未设置分析重点'}</p><small>环比预警线 ${plan.threshold}，数量看百分比，出勤率和满意度看百分点。</small>${generated.length ? h`<p>${link('#edit/' + generated[0].doc, '查看上一份报告')}</p>` : ''}</section></div></div>`;
}
function trendPanel(info, p) {
  const isPreview = p === plan.period;
  const count = Object.values(info.metrics).reduce((sum, m) => sum + m.alerts.length, 0);
  const saved = !isPreview && plan.history.find((r) => r.period === p);
  return h`<div class="cycle-legend"><div><b>${isPreview ? '待生成预览' : '历史快照'} · ${period(p)}</b><small>${count ? '共 ' + count + ' 项提醒' : '未触发预警'}${isPreview ? ' · 以执行时读到的台账为准' : ' · ' + info.sources.map((f) => f.name + ' v' + f.version).join('、')}</small></div>${saved ? h`<div class="actions">${badge(saved.status)}${action('#edit/' + saved.doc, '打开报告 v' + saved.version, 'right', 'compact')}${plan.preview ? btn('showTrend', '回到本期', 'right', 'bare', plan.period) : ''}</div>` : ''}</div>${analysisView(info, p)}`;
}
function displayTrend(p) {
  const el = $('#trend-host');
  const info = p === plan.period ? plan.preview : plan.history.find((r) => r.period === p)?.info;
  if (!info) return;
  el.dataset.period = p;
  el.innerHTML = trendPanel(info, p);
}
export async function cyclesPage(id, update) {
  const seq = ++ticket,
    hash = location.hash;
  const detail = id && id !== 'feeds';
  const [connections, plans, item] = await Promise.all([
    detail ? null : api('feeds'),
    api('schedules'),
    detail ? api('schedules/' + encodeURIComponent(id)) : null,
  ]);
  if (seq !== ticket || location.hash !== hash) return;
  // Show the same snapshot versions that produced the preview, even during another upload.
  registry = item ? { items: item.connections } : connections;
  calendar = plans;
  plan = item;
  refresh = update;
  page.innerHTML = h`<div class="cycles">${plan ? planDetail() : h`${title('周期报表', '按北京时间安排任务。服务启动时和运行中每分钟检查一次。', btn('refresh', '刷新', 'clock', 'compact'))}${tabs(id || 'plans')}${id === 'feeds' ? feedList() : planList()}`}</div>`;
}
async function reload(message) {
  modal.close();
  const hash = location.hash;
  await refresh();
  if (hash === location.hash && hash.startsWith('#cycles')) await cyclesPage(hash.split('/')[1], refresh);
  if (message) toast(message);
}
function bind(key, fn) {
  const button = $(`[data-action="${key}"]`, modal);
  button.onclick = async () => {
    try {
      button.disabled = true;
      await fn();
    } catch (e) {
      problem(e);
    } finally {
      button.disabled = false;
    }
  };
}
function connectDialog() {
  dialog(
    '新建数据连接',
    h`<label class="drop">${icon('upload')}<strong>选择一份完整台账</strong><small>Excel 首表、CSV、TSV、竖线 TXT · 最多 2 MiB</small>${selectFile}</label><p>适合定期收到新文件的部门。下次上传时按列名自动匹配。</p><hr><h3>或从本机投递目录自动读取</h3><p>请先在服务的数据目录下建立以下子目录，并放入同名文件。支持以上表格及已关闭的 SQLite 独立快照。</p><code class="drop-path">${registry.folder}</code><div class="two"><label>文件名<input id="feed-filename" placeholder="窗口办理量.xlsx" maxlength="150"></label><label>普通表名（仅 SQLite）<input id="feed-tab" placeholder="例如 records" maxlength="100"></label></div><div class="actions end">${btn('readLocal', '读取并预览', 'database')}</div>`,
  );
  const input = $('#ledger-file');
  input.onchange = async () => {
    const file = input.files[0];
    if (!file) return;
    try {
      const preview = await api(
        'sources/preview?' + new URLSearchParams({ filename: file.name }),
        'POST',
        file,
      );
      if (input.isConnected && modal.open) mapDialog(preview, file, null);
    } catch (e) {
      problem(e);
    } finally {
      input.value = '';
    }
  };
  bind('readLocal', async () => {
    const location = { filename: $('#feed-filename').value.trim(), tab: $('#feed-tab').value.trim() };
    if (!location.filename) throw Error('请填写投递目录中的文件名。');
    const preview = await api('feeds/inspect', 'POST', location);
    if (input.isConnected && modal.open) mapDialog(preview, null, location);
  });
}
function mapDialog(data, file, source) {
  const filename = file?.name || source.filename,
    kind = guessKind(data.headers);
  dialog(
    '保存连接与列名',
    h`<strong>${filename} · ${data.count} 行</strong><small>${source ? '每期生成前重新读取这个文件' : '更新时上传完整文件'}，只存匹配列和文件指纹。</small><div class="two"><label>连接名称<input id="feed-name" maxlength="50" value="${filename.replace(/\.[^.]+$/, '').slice(0, 50)}"></label><label>业务类型<select id="feed-kind">${Object.entries(kinds).map(([k, t]) => option(k, t, kind))}</select></label></div><div id="feed-map"></div>${table(data.headers, data.rows)}${controls('保存连接', 'saveFeed')}`,
    true,
  );
  const select = $('#feed-kind');
  select.onchange = () => ($('#feed-map').innerHTML = mappingFields(data.headers, select.value));
  select.onchange();
  bind('saveFeed', async () => {
    const mapping = Object.fromEntries(
      all('#feed-map [data-field]')
        .filter((s) => s.value || s.dataset.field !== 'category')
        .map((s) => [s.dataset.field, s.value]),
    );
    const settings = { name: $('#feed-name').value.trim(), kind: select.value, mapping };
    if (!settings.name || Object.values(mapping).includes('')) throw Error('请填写连接名称，并匹配全部列。');
    if (source) await api('feeds/local', 'POST', { ...settings, ...source, digest: data.digest });
    else
      await api(
        'feeds/upload?' + new URLSearchParams({ filename, settings: JSON.stringify(settings) }),
        'POST',
        file,
      );
    await reload('已保存首份快照，下一步可新建计划。');
  });
}
async function history(id) {
  const f = await api('feeds/' + id);
  dialog(
    f.name + ' · 快照记录',
    h`<small>${kinds[f.kind]} · ${f.filename ? '自动读取 ' + f.filename + (f.tab ? ' / ' + f.tab : '') : '手动上传'}</small><p>${Object.entries(
      f.mapping,
    )
      .map(([k, v]) => fields[k] + ' ← ' + v)
      .join('　')}</p>${table(
      ['版本', '原文件', '最新日期', '导入时间', 'SHA-256 前十位', '记录'],
      f.history.map((x) => [
        'v' + x.version,
        x.name,
        x.end,
        time(x.added),
        x.digest.slice(0, 10),
        btn('source', x.count + ' 条', 'sheet', 'bare', x.source),
      ]),
    )}<small>每个快照独立留存。查看记录可按部门和期间筛选。</small>`,
    true,
  );
}
async function renew(id) {
  const f = feed(id);
  const finish = (r) =>
    reload(r.changed ? '已保存快照 v' + r.version + '，旧报告保持不变。' : '文件内容未变，保留当前快照。');
  if (f.filename) return finish(await api(`feeds/${id}/sync`, 'POST', { version: f.version }));
  dialog(
    '更新 ' + f.name,
    h`<p>请提供包含本期和比较期的完整台账。新文件独立保存，不与旧行相加。</p><small>必需列 · ${Object.values(f.mapping).join('、')}</small><label>完整台账${selectFile}</label>${controls('校验并更新', 'saveNext')}`,
  );
  bind('saveNext', async () => {
    const file = $('#ledger-file').files[0];
    if (!file) throw Error('请选择新版台账。');
    await finish(
      await api(
        `feeds/${id}/upload?` + new URLSearchParams({ filename: file.name, version: f.version }),
        'POST',
        file,
      ),
    );
  });
}
async function planDialog(edit, focusTemplate = false) {
  const p = edit ? plan : null;
  const hash = location.hash;
  const members = session.team ? (await api('members')).members : [];
  if (hash !== location.hash || (p && p !== plan)) return;
  dialog(
    edit ? '调整以后各期的规则' : '新建周期计划',
    h`<form id="cycle-form">
 ${
   p
     ? h`<strong>${p.name} · ${p.department}</strong><small>${sources(p)} · 自 ${p.period} 起生效，不改变已生成的报告。</small>`
     : h`<label>计划名称<input required id="plan-name" maxlength="50" placeholder="例如 窗口运营月报"></label><h3>选择台账</h3><small>同类只选一份。周报需逐日记录，考勤按月汇总。</small><div class="feed-choices">${registry.items.map((f, i) => h`<label class="cycle-check"><input type="checkbox" name="ledgers" value="${f.id}" ${!i ? 'checked' : ''}><span>${f.name}${infoLine(f)}</span></label>`)}</div>
 <div class="cycle-fields"><label>报告部门<select id="cycle-dept" required></select></label><label>周期<select id="cadence">${Object.entries(nameOf).map(([k, v]) => option(k, v, 'month'))}</select></label><label>首个统计期<input id="first-period" required maxlength="8"></label></div><small id="period-hint"></small>`
 }
 <div class="two"><label>期末次日生成时间（北京时间）<select id="cycle-hour">${Array.from({ length: 24 }, (_, i) => option(i, String(i).padStart(2, '0') + ':00', p?.hour ?? 9))}</select></label><label>环比预警线（% 或百分点）<input id="cycle-threshold" type="number" required min="1" max="1000" value="${p?.threshold ?? 20}"></label></div>
 <div class="two" id="cycle-goals"></div><label>每期分析重点（选填）<input id="cycle-focus" maxlength="160" value="${p?.focus || ''}" placeholder="例如 分析高峰时段排班是否充足"></label>
 ${workflowFields(p, members)}
 <label class="cycle-check"><input id="cycle-active" type="checkbox" ${p?.active ? 'checked' : ''}>到期自动创建草稿</label><small>关闭时仍可手动生成。开启后从所选期间开始逐期补跑，每分钟最多一期。缺少数据会暂停并等待手动重试。不会调用模型或自动送审。</small>
 <div class="actions end">${btn('close', '取消')}<button class="primary" type="submit">${edit ? '保存规则' : '创建计划'}</button></div></form>`,
    true,
  );
  const chosen = () => (p ? p.feeds : all('[name=ledgers]:checked', modal).map((x) => x.value));
  const redraw = () => {
    const items = chosen().map(feed);
    if (!p) {
      const dept = $('#cycle-dept'),
        old = dept.value;
      const common = Object.keys(items[0]?.scopes || {}).filter((d) =>
        items.every((f) => Object.hasOwn(f.scopes, d)),
      );
      dept.innerHTML = common.length
        ? common.map((d) => option(d, d, old)).join('')
        : option('', '所选台账没有共同部门');
    }
    const old = Object.fromEntries(all('[data-goal]', modal).map((e) => [e.dataset.goal, e.value]));
    $('#cycle-goals').innerHTML = items
      .map(
        ({ kind: k }) =>
          h`<label>${measures[k]}目标<input type="number" data-goal="${k}" value="${old[k] ?? p?.targets[k] ?? ''}" min="${['surveys', 'attendance'].includes(k) ? '0.01' : '1'}" max="${['surveys', 'attendance'].includes(k) ? 100 : 1000000000}" step="${['surveys', 'attendance'].includes(k) ? '0.01' : '1'}" placeholder="选填"></label>`,
      )
      .join('');
  };
  if (!p) {
    $('.feed-choices').onchange = redraw;
    const cadence = $('#cadence');
    cadence.onchange = () => {
      const key = cadence.value;
      $('#first-period').value = calendar.last[key];
      $('#period-hint').textContent = {
        week: '例如 2026-W01，周一至周日，采用 ISO 周。',
        month: '例如 2026-03，统计自然月。',
        quarter: '例如 2026Q1，办理量、问卷和考勤需覆盖三个月。',
      }[key];
    };
    cadence.onchange();
  }
  redraw();
  bindWorkflow();
  if (focusTemplate) $('#routine-template').focus();
  $('#cycle-form').onsubmit = async (e) => {
    e.preventDefault();
    const submit = e.target.querySelector('[type=submit]');
    if (submit.disabled) return;
    try {
      submit.disabled = true;
      const rules = {
        hour: Number($('#cycle-hour').value),
        threshold: Number($('#cycle-threshold').value),
        focus: $('#cycle-focus').value.trim() || null,
        active: $('#cycle-active').checked,
        workflow: readWorkflow(),
        targets: Object.fromEntries(
          all('[data-goal]', modal)
            .filter((x) => x.value)
            .map((x) => [x.dataset.goal, Number(x.value)]),
        ),
      };
      if (p) {
        await api(route(), 'PUT', { version: p.version, ...rules });
        await reload('已更新后续规则。');
        return;
      }
      const key = $('#first-period').value.trim().toUpperCase();
      if (!/^\d{4}(-W\d{2}|-\d{2}|Q[1-4])$/.test(key) || freq(key) !== $('#cadence').value)
        throw Error('请按所选周期填写首个统计期。');
      const result = await api('schedules', 'POST', {
        ...rules,
        name: $('#plan-name').value.trim(),
        department: $('#cycle-dept').value,
        period: key,
        feeds: chosen(),
      });
      modal.close();
      location.hash = '#cycles/' + result.id;
    } catch (err) {
      problem(err);
    } finally {
      submit.disabled = false;
    }
  };
}
function makeDraft() {
  const snapshots = Object.fromEntries(plan.connections.map((f) => [f.id, f.version]));
  const payload = { ...current(), snapshots };
  dialog(
    '生成 ' + period(plan.period) + ' 草稿',
    h`<strong>${plan.name} · ${plan.department}</strong><p>手动上传使用下列快照，版本变化时需重新核对。投递目录会重读最新文件。生成成功后进入下一期。</p>${plan.feeds.map((id) => h`<p>${feed(id).name}${infoLine(feed(id))}</p>`)}<small>新报告初始仅自己可见，打开编辑器核对后可送审。</small>${controls('确认生成', 'confirmDraft')}`,
  );
  bind('confirmDraft', async () => {
    const result = await api(route() + '/run', 'POST', payload);
    await reload(result.doc ? '草稿已生成，可打开核对后送审。' : '未生成，补齐台账后可重试。');
    if (result.doc && $('#trend-host')) displayTrend(result.period);
  });
}
export const cycleActions = {
  addFeed: connectDialog,
  renewFeed: renew,
  feedHistory: history,
  makeDraft,
  addPlan: () => planDialog(false),
  editPlan: () => planDialog(true),
  editRoutine: () => planDialog(true, true),
  showRoutine: (p) =>
    showRoutine(
      plan,
      plan.history.find((r) => r.period === p),
    ),
  showTrend: (p) => {
    displayTrend(p);
    $('#trend-host').scrollIntoView({ block: 'nearest' });
  },
  metricView: (k) => {
    for (const el of all('[data-metric]')) el.hidden = el.dataset.metric !== k;
    for (const b of all('.metric-switch button')) b.setAttribute('aria-pressed', String(b.dataset.id === k));
  },
  cycleRows: (id) => {
    const [source, p] = id.split('|');
    return previewSource(source, plan.department, p || $('#trend-host').dataset.period);
  },
  newFollow: () => {
    dialog(
      '登记跨期事项',
      h`<label>待办内容<input id="follow-text" required maxlength="160" placeholder="写明事项、责任人和复核时间"></label><small>内容会出现在此后生成的报告中，直到标记完成。</small>${controls('登记事项', 'saveFollow')}`,
    );
    bind('saveFollow', async () => {
      const text = $('#follow-text').value.trim();
      if (!text) throw Error('请填写待办内容。');
      await api(route() + '/tasks', 'POST', { version: plan.version, text });
      await reload('已登记，下次生成时带入。');
    });
  },
  toggleFollow: async (id) => {
    const item = plan.tasks.find((t) => t.id === id);
    await api(route() + '/tasks/' + id, 'PUT', { version: plan.version, done: !item.done });
    await reload(item.done ? '已恢复跟进。' : '已完成，以后不再带入。');
  },
  skipPeriod: () => {
    dialog(
      '跳过 ' + period(plan.period),
      h`<p>该期将留下跳过记录，不能在此计划中补生成。原有报告不受影响。</p><label>跳过原因<input id="skip-reason" maxlength="160"></label>${controls('确认跳过', 'confirmSkip')}`,
    );
    bind('confirmSkip', async () => {
      const reason = $('#skip-reason').value.trim();
      if (!reason) throw Error('请填写跳过原因。');
      await api(route() + '/skip', 'POST', { ...current(), reason });
      await reload('已记录原因并进入下一期。');
    });
  },
};
