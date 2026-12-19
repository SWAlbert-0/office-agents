import {
  h,
  $,
  all,
  icon,
  btn,
  action,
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
  option,
  table,
  evidence,
} from './ui.js';

const schema = {
  projects: ['id', 'name', 'status'],
  attendance: ['expected', 'attended'],
  surveys: ['id', 'score'],
  services: ['count'],
};
const hints = {
  projects: '一个项目一条记录。状态支持已完成、进行中、未开始和已延期。',
  attendance: '每个部门每月一行，汇总应到和实到人日。',
  surveys: '每份问卷一行，评分为 1 至 5 的整数。空白评分不参与满意度计算。',
  services: '填写每条记录的服务次数，按日期累加，允许为零。',
};
const aliases = {
  department: ['部门名称', '所属部门', '单位', 'dept', '团队'],
  date: ['月份', '日期时间', '统计日期', '年月', '月度', '时间', 'month'],
  id: ['项目编号', '问卷编号', '项目id', '问卷id'],
  name: ['名称', '项目', '项目名'],
  status: ['项目状态', '进度'],
  expected: ['应到', '应出勤', '应到人日', '应出勤天数'],
  attended: ['实际出勤', '实到', '实到人日', '出勤人日', '实际出勤天数'],
  score: ['满意度', '分数', '满意度评分'],
  count: ['办理量', '服务次数', '次数', '数量'],
};
const columns = (k) => ['department', 'date', ...schema[k]];
const getSource = (id) => state.datasets.find((s) => s.id === id);
const sample = (s) => s.id.startsWith('sample-');
const names = { summary: '工作概述', next: '下一步计划', ...kinds };
const preset = (id, name, ...keys) => ({
  id,
  name,
  blocks: [...keys, 'next'].map((key) => ({ key, heading: names[key] })),
});
export const catalog = [
  preset('tech', '部门工作汇报', 'projects', 'attendance'),
  preset('admin', '行政服务报告', 'surveys', 'services'),
  preset('projects', '项目进度报告', 'projects'),
  preset('attendance', '考勤分析报告', 'attendance'),
  preset('surveys', '满意度分析', 'surveys'),
  preset('services', '服务量分析', 'services'),
];
function miniature(t) {
  const facts = t.blocks.filter((b) => Object.hasOwn(kinds, b.key));
  if (facts.length > 1) return facts.map((b) => h`<span>${b.heading}</span><i></i>`);
  const k = facts[0]?.key;
  const headings = {
    attendance: ['月份', '应到', '实到', '出勤率'],
    projects: ['项目状态', '项目数'],
    surveys: ['月份', '满意', '满意度'],
    services: ['月份', '服务量'],
  };
  return h`<span>${facts[0]?.heading}</span><div class="mini-grid">${headings[k]?.map((name, i) => h`<em>${name}${k === 'projects' && !i ? h`<small>已完成</small><small>进行中</small>` : h`<small>—</small><small>—</small>`}</em>`)}</div>`;
}
export function templates(items) {
  return items.map(
    (t) =>
      h`<a class="cover ${t.id}" href="#new/${t.id}"><div class="cover-art" aria-hidden="true"><div class="mini"><b>${t.name}</b>${miniature(t)}</div></div><strong>${t.name}</strong><small>${catalog.includes(t) ? '' : '自建 · '}${t.blocks.length} 节 · ${t.blocks
        .filter((b) => Object.hasOwn(kinds, b.key))
        .map((b) => kinds[b.key])
        .join('、')}</small></a>`,
  );
}
const exampleLinks = () =>
  h`<div class="actions">${Object.entries(kinds).map(([k, v]) => action('/api/examples/' + k, v, 'download', 'compact'))}</div>`;
export function dataCenter() {
  page.innerHTML = h`${title('数据中心', '资料保存在本机。报告引用生成时的统计结果。', h`${action('#cycles/feeds', '数据连接', 'link')}${btn('upload', '导入资料', 'upload', 'primary')}`)}<section class="panel">${heading('资料库', h`<select id="kind-filter" aria-label="筛选资料类型">${option('', '全部类型')}${Object.entries(kinds).map(([k, v]) => option(k, v))}</select>`)}<div id="sources"></div></section><section class="panel">${heading('下载示例表格')}<p>按表头填写自己的数据，或导入已有的表格并匹配列名。同一份文件可以包含多个部门和期间。</p>${exampleLinks()}</section>`;
  const show = () => {
    const rows = state.datasets.filter(
      (s) => !$('#kind-filter').value || s.kind === $('#kind-filter').value,
    );
    $('#sources').innerHTML = table(
      ['文件名', '资料类型', '部门', '起止日期', '记录', '操作'],
      rows.map((s) => [
        h`<button class="bare" data-action="source" data-id="${s.id}">${icon('sheet')}${s.name}</button><small>${sample(s) ? '内置示例' : time(s.added)}</small>`,
        kinds[s.kind],
        Object.keys(s.scopes).join('、'),
        h`${s.start}<br>${s.end}`,
        s.count,
        h`<div class="actions">${action('#new/source/' + s.id, '写报告', 'edit', 'compact')}${s.edition ? btn('feedHistory', '快照 v' + s.edition.version, 'clock', 'bare', s.edition.feed) : sample(s) ? '' : btn('removeSource', '删除', '', 'bare danger', s.id)}</div>`,
      ]),
    );
  };
  $('#kind-filter').onchange = show;
  show();
}
let sourceRead = 0;
export async function previewSource(id, department = '', p = '', offset = 0) {
  const ticket = ++sourceRead;
  const data = await api('sources/' + id + '?' + new URLSearchParams({ department, period: p, offset }));
  if (ticket !== sourceRead) return;
  const s = getSource(id) || { ...data, id };
  const cols = [...columns(s.kind), ...(data.rows[0]?.category ? ['category'] : [])],
    periods = [
      ...new Set([
        ...(department ? s.scopes[department] || [] : Object.values(s.scopes).flat()),
        ...(p ? [p] : []),
      ]),
    ]
      .sort()
      .reverse();
  dialog(
    data.name + (data.edition ? ` · 快照 v${data.edition.version}` : ''),
    h`<div class="tools"><select id="row-dept" aria-label="部门">${option('', '全部部门')}${Object.keys(s.scopes).map((d) => option(d, d, department))}</select><select id="row-period" aria-label="期间">${option('', '全部期间')}${periods.map((key) => option(key, period(key), p))}</select><small>${sample(s) ? '示例 · ' : ''}${kinds[s.kind]} · ${data.count} 条</small></div>${table(
      cols.map((k) => fields[k]),
      data.rows.map((r) => cols.map((k) => r[k] ?? '空白')),
    )}<div class="actions end">${offset ? btn('pagePrev', '上一页', 'up') : ''}${offset + 50 < data.count ? btn('pageNext', '下一页', 'down') : ''}${getSource(id) ? action('#new/source/' + id, '用这份资料写报告', 'edit', 'primary') : h`<small>历史快照仅供核对</small>`}</div>`,
    true,
  );
  $('#row-dept').onchange = (e) => previewSource(id, e.target.value).catch(problem);
  $('#row-period').onchange = (e) => previewSource(id, department, e.target.value).catch(problem);
  for (const [key, delta] of [
    ['pagePrev', -50],
    ['pageNext', 50],
  ]) {
    const b = $(`[data-action="${key}"]`);
    if (b) b.onclick = () => previewSource(id, department, p, offset + delta).catch(problem);
  }
}
const guess = (headers, k) =>
  headers.find((x) => [k, fields[k], ...aliases[k]].includes(x.trim().toLowerCase())) || '';
export function guessKind(headers) {
  const score = (k) => schema[k].filter((f) => guess(headers, f)).length / schema[k].length;
  return Object.keys(kinds).sort((a, b) => score(b) - score(a))[0];
}
export const mappingFields = (headers, k) =>
  h`<p>${hints[k]}</p><div class="mapping">${columns(k).map((f) => h`<label>${fields[f]}<select data-field="${f}">${option('', '请选择原表列')}${headers.map((x) => option(x, x, guess(headers, f)))}</select></label>`)}${k === 'attendance' ? '' : h`<label>业务类别（选填）<select data-field="category">${option('', '不按类别分组')}${headers.map((x) => option(x, x))}</select></label>`}</div>`;
export function importFile(refresh) {
  dialog(
    '导入资料',
    h`<label class="drop" id="drop">${icon('upload')}<strong>拖入表格或点击选择文件</strong><span>Excel 首张表、CSV、TSV 或竖线分隔的 TXT</span><small>最多 2 MiB、5000 行、60 列。公式请先粘贴为值。</small><input type="file" id="file" accept=".xlsx,.csv,.tsv,.txt"></label><h3>下载示例 CSV</h3>${exampleLinks()}<p>文件在本机解析。确认导入后只保存匹配的列。</p>`,
  );
  const drop = $('#drop');
  drop.ondragover = (e) => {
    e.preventDefault();
    drop.classList.add('over');
  };
  drop.ondragleave = () => drop.classList.remove('over');
  drop.ondrop = (e) => {
    e.preventDefault();
    drop.classList.remove('over');
    load(e.dataTransfer.files[0]).catch(problem);
  };
  $('#file').onchange = (e) => load(e.target.files[0]).catch(problem);
  async function load(file) {
    if (!file) return;
    if (file.size > 2097152) throw Error('文件超过 2 MiB，请分批整理后再导入。');
    const data = await api(
      'sources/preview?' + new URLSearchParams({ filename: file.name }),
      'POST',
      file,
    );
    if (!drop.isConnected || !modal.open) return;
    const { headers, rows, count } = data;
    const kind = guessKind(headers);
    dialog(
      '匹配表格字段',
      h`<div class="row"><strong>${file.name} · ${count} 行</strong>${btn('upload', '重新选择', 'upload', 'compact')}</div><label>资料类型<select id="kind">${Object.entries(kinds).map(([k, v]) => option(k, v, kind))}</select></label><div id="mapping"></div>${heading('原表预览', h`<small>前 ${rows.length} 行</small>`)}${table(headers, rows)}<div class="actions end">${btn('close', '取消')}${btn('importData', '校验并导入', 'ok', 'primary')}</div>`,
      true,
    );
    const map = () => {
      $('#dialog-error').hidden = true;
      $('#mapping').innerHTML = mappingFields(headers, $('#kind').value);
    };
    $('#kind').onchange = map;
    map();
    $('#mapping').onchange = () => ($('#dialog-error').hidden = true);
    const save = $('[data-action="importData"]');
    save.onclick = async () => {
      try {
        save.disabled = true;
        const mapping = Object.fromEntries(
          all('[data-field]')
            .filter((el) => el.value || el.dataset.field !== 'category')
            .map((el) => [el.dataset.field, el.value]),
        );
        if (Object.values(mapping).includes('')) throw Error('请为每个字段选择对应的原表列。');
        const source = await api(
          'sources/import?' +
            new URLSearchParams({
              filename: file.name,
              kind: $('#kind').value,
              mapping: JSON.stringify(mapping),
            }),
          'POST',
          file,
        );
        await refresh();
        if (!save.isConnected || !modal.open) return;
        if (location.hash === '#data') dataCenter();
        if (location.hash.startsWith('#new')) selectImported(source);
        dialog(
          '已导入资料',
          h`<strong>${source.name}</strong><p>原表 ${count} 行，保存 ${source.count} 条，覆盖 ${Object.keys(source.scopes).length} 个部门。${source.count < count ? '已跳过空行或完全相同的重复记录。' : ''}</p><p>${source.start} 至 ${source.end}</p><div class="actions">${btn('source', '查看记录', 'sheet', '', source.id)}${location.hash.startsWith('#new') ? btn('close', '返回当前大纲', 'edit', 'primary') : action('#new/source/' + source.id, '开始写报告', 'edit', 'primary')}</div>`,
        );
      } catch (e) {
        problem(e);
      } finally {
        save.disabled = false;
      }
    };
  }
}

let plan,
  stats,
  expectedSources = [],
  generation = 0;
function selected() {
  return all('select.dataset')
    .map((x) => getSource(x.value))
    .filter(Boolean);
}
function common(lists) {
  return (lists[0] || []).filter((k) => lists.every((a) => a.includes(k)));
}
function selectImported(s) {
  const select = $('#data-' + s.kind);
  if (!select) return;
  for (const item of all('select.dataset')) if (item.value.startsWith('sample-')) item.value = '';
  select.insertAdjacentHTML('afterbegin', option(s.id, s.name));
  select.value = s.id;
  scopeChanged();
}
function selectPeriod() {
  const dept = $('#dept').value,
    old = $('#period').value,
    src = selected();
  const keys = common(src.map((s) => s.scopes[dept] || []))
    .sort()
    .reverse();
  const full = keys.find(
    (k) =>
      k.includes('Q') &&
      [1, 2, 3].every((n) =>
        keys.includes(k.slice(0, 4) + '-' + String((Number(k.at(-1)) - 1) * 3 + n).padStart(2, '0')),
      ),
  );
  const current = keys.includes(old) ? old : full || keys.find((k) => k.includes('-')) || keys[0];
  $('#period').innerHTML = keys.map((k) => option(k, period(k), current)).join('');
  updatePreview();
}
function scopeChanged() {
  const src = selected(),
    depts = common(src.map((s) => Object.keys(s.scopes)));
  $('#dept').innerHTML = depts.map((d) => option(d, d, $('#dept').value)).join('');
  const set = new Set(src.map((s) => s.kind));
  const missing = expectedSources.filter((k) => !set.has(k));
  $('#missing').innerHTML = missing.length
    ? h`<p class="warning">模板中的${missing.map((k) => kinds[k]).join('、')}尚未选取。生成时将略过对应章节。</p>`
    : '';
  plan = plan.filter((b) => !Object.hasOwn(kinds, b.key) || set.has(b.key));
  for (const k of set)
    if (!plan.some((b) => b.key === k)) {
      const i = plan.findIndex((b) => b.key === 'next');
      plan.splice(i < 0 ? plan.length : i, 0, { key: k, heading: kinds[k] });
    }
  drawOutline();
  selectPeriod();
}
function scope() {
  return {
    department: $('#dept').value,
    period: $('#period').value,
    sources: selected().map((s) => s.id),
  };
}
async function updatePreview() {
  const token = ++generation,
    request = scope(),
    out = $('#analysis');
  stats = null;
  const titleField = $('#report-title');
  if (!titleField.dataset.custom)
    titleField.value = request.period
      ? `${request.department}${period(request.period)}${titleField.dataset.topic}`
      : '';
  const save = $('[data-action="createReport"]');
  save.disabled = true;
  if (!request.period) {
    out.innerHTML = h`<div class="empty">${icon('database')}<strong>${request.sources.length ? '所选资料没有共同的部门或期间' : '请选择至少一份资料'}</strong><p>可以更换文件，或将不需要的资料设为“不使用”。</p></div>`;
    return;
  }
  out.innerHTML = h`<p>正在核算…</p>`;
  try {
    const data = await api('analysis', 'POST', request);
    if (token !== generation || !out.isConnected) return;
    stats = data;
    save.disabled = false;
    out.innerHTML = h`${Object.values(data).map((e) => h`<div class="analysis-block">${evidence(e)}${btn('filtered', '查看原始记录', 'sheet', 'bare', e.id)}</div>`)}`;
  } catch (e) {
    if (token === generation)
      out.innerHTML = h`<p class="warning">${e.message}</p>${btn('recalculate', '重新核算', 'clock')}`;
  }
}
function drawOutline() {
  $('#outline').innerHTML =
    h`${plan.map((b, i) => h`<div class="outline-row"><small>${String(i + 1).padStart(2, '0')}</small><input aria-label="第 ${i + 1} 节标题" value="${b.heading}" maxlength="60"><small>${kinds[b.key] ? '数据' : '文字'}</small>${i ? btn('moveUp', '上移', 'up', 'square', i) : h`<i></i>`}${i < plan.length - 1 ? btn('moveDown', '下移', 'down', 'square', i) : h`<i></i>`}${!kinds[b.key] ? btn('removeBlock', '移除', 'close', 'square', i) : ''}</div>`)}`;
  all('#outline input').forEach((el, i) => (el.oninput = () => (plan[i].heading = el.value)));
}
function move(index, offset) {
  const i = Number(index);
  const [block] = plan.splice(i, 1);
  if (offset) plan.splice(i + offset, 0, block);
  drawOutline();
}
export function newReport(id, arg) {
  const presetSource = id === 'source' ? getSource(arg) : null;
  const template = [...catalog, ...state.templates].find((t) => t.id === (presetSource?.kind || id));
  const recent = state.datasets.find((s) => !sample(s));
  plan = structuredClone(
    template?.blocks ||
      (!id && !recent
        ? catalog[0].blocks
        : preset('custom', '', ...(recent ? [recent.kind] : [])).blocks),
  );
  const needed = plan.filter((b) => Object.hasOwn(kinds, b.key)).map((b) => b.key);
  expectedSources = template ? needed : [];
  const mine = state.datasets.filter((s) => !sample(s) && needed.includes(s.kind));
  const useSamples = arg === 'sample' || (presetSource ? sample(presetSource) : !mine.length);
  page.innerHTML = h`${title('新建报告', '先核对统计和章节，再生成可编辑初稿。', btn('upload', '导入资料', 'upload'))}<div class="composer"><div><section class="panel">${heading('选择资料', action('#templates', '切换模板', 'grid', 'bare'))}<div class="mapping">${Object.entries(
    kinds,
  ).map(([k, v]) => {
    const list = state.datasets.filter((s) => s.kind === k);
    const source =
      presetSource?.kind === k
        ? presetSource
        : needed.includes(k)
          ? list.find((s) => sample(s) === useSamples)
          : null;
    return h`<label>${v}<select class="dataset" id="data-${k}">${option('', '不使用')}${list.map((s) => option(s.id, (sample(s) ? '示例 · ' : '') + s.name + ' · ' + s.count + ' 条', source?.id))}</select></label>`;
  })}</div><div class="two"><label>部门<select id="dept"></select></label><label>统计期间<select id="period"></select></label></div><small>考勤需逐月齐全。其余资料按已录入数据统计。</small><div id="missing"></div></section>
 <section class="panel">${heading('报告大纲', btn('template', '存为模板', 'save', 'bare'))}<label>报告标题<input id="report-title" maxlength="120" data-topic="${template?.id === 'tech' ? '工作汇报' : template?.name || '工作汇报'}"></label><div id="outline"></div>${btn('addBlock', '添加文字章节', 'plus', 'bare')}<div class="actions end"><small>本机生成 · 无需模型</small>${btn('createReport', '生成初稿', 'arrow', 'primary')}</div></section></div><section class="panel analysis">${heading('统计预览', icon('check'))}<div id="analysis"></div></section></div>`;
  all('select.dataset').forEach((el) => (el.onchange = scopeChanged));
  $('#dept').onchange = selectPeriod;
  $('#period').onchange = updatePreview;
  $('#report-title').oninput = (e) => (e.target.dataset.custom = e.target.value ? 'yes' : '');
  scopeChanged();
}
export function saveTemplate(blocks) {
  if (!blocks.some((b) => Object.hasOwn(kinds, b.key))) throw Error('模板需要至少一个数据章节。');
  dialog(
    '存为模板',
    h`<p>仅复用章节标题、顺序和资料类型，不保存正文、原表及指标值。</p><label>模板名称<input id="template-name" maxlength="40"></label><div class="actions end">${btn('saveTemplate', '保存模板', 'save', 'primary')}</div>`,
  );
  const submit = $('[data-action="saveTemplate"]');
  $('#template-name').focus();
  submit.onclick = async () => {
    try {
      submit.disabled = true;
      const name = $('#template-name').value.trim();
      if (!name) throw Error('请输入模板名称。');
      await api('templates', 'POST', {
        name,
        blocks: blocks.map(({ key, heading }) => ({ key, heading })),
      });
      modal.close();
      toast('已保存，可在模板中心使用。');
    } catch (e) {
      problem(e);
    } finally {
      submit.disabled = false;
    }
  };
}
const ideas = {
  projects: '逐项核对项目里程碑和验收记录，明确下一阶段的交付责任人。',
  attendance: '按月对照考勤与请假台账，核实应到和实到的差异。',
  surveys: '复核问卷有效性，分类跟进低分反馈并记录处理结果。',
  services: '结合每月办理量检查服务排班和接待能力。',
};
export const composeActions = {
  removeSource: async (id, b, refresh) => {
    if (!confirm(`删除本地资料“${getSource(id).name}”？此操作无法撤销。`)) return;
    await api('sources/' + id, 'DELETE');
    await refresh();
    dataCenter();
  },
  moveUp: (i) => move(i, -1),
  moveDown: (i) => move(i, 1),
  removeBlock: (i) => move(i, 0),
  recalculate: updatePreview,
  addBlock: () => {
    if (plan.length >= 16) throw Error('最多支持 16 节。');
    plan.push({ key: 'note-' + crypto.randomUUID(), heading: '补充说明' });
    drawOutline();
    all('#outline input').at(-1).select();
  },
  filtered: (id) => previewSource(id, $('#dept').value, $('#period').value),
  template: () => saveTemplate(plan),
  createReport: async () => {
    if (!stats) throw Error('请先完成统计核对。');
    const name = $('#report-title').value.trim();
    if (!name || plan.some((b) => !b.heading.trim())) throw Error('请填写报告标题和每一节的标题。');
    const blocks = plan.map((b) => ({
      ...b,
      text:
        b.key === 'next'
          ? '建议采取以下措施。\n' +
            plan
              .filter((x) => stats[x.key])
              .map((x) => '- ' + ideas[x.key])
              .join('\n')
          : '',
    }));
    const result = await api('reports', 'POST', { ...scope(), title: name, blocks });
    location.hash = 'edit/' + result.id;
  },
};
