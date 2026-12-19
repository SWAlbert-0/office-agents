import { $, h, option, period, icon, kinds, btn, dialog, action } from './ui.js';
import { session } from './session.js';
import { editions, labels } from './publication.js';

const person = (m) => `${m.name} · ${m.login}`;
const edition = (code) => editions[code] || '基础版式';
const reference = (source) => `${period(source.period)} v${source.version}`;
const value = (source) => (source?.doc ? `${source.doc}:${source.version}` : source || '');
const reviewName = (review) =>
  review?.available ? person(review) : review ? '需重新指定审核人' : session.team ? '送审时选择' : '个人草稿';
const settings = (plan) => plan.preview?.workflow || plan.arrangement;

export function workflowFields(plan, members) {
  const flow = plan?.workflow;
  const selected = value(flow?.template);
  const recent = (plan?.history || []).filter((r) => r.doc);
  const people = members.filter((m) => m.active && m.id !== session.user?.id);
  const stale = flow?.reviewer && !people.some((m) => m.id === flow.reviewer);
  const keep = flow?.template?.doc && !recent.some((r) => value(r) === selected);
  return h`<fieldset class="routine-fields"><legend>版式与审核</legend>
    <div class="${session.team ? 'two' : ''}">
    <label>每期报告版式<select id="routine-template">
      ${option('', '基础版式 · 沿用上期章节', selected)}
      <optgroup label="专业版式 · 自动生成摘要和图表">${Object.entries(editions).map(([key, name]) => option(key, name, selected))}</optgroup>
      ${recent.length || keep ? h`<optgroup label="固定本计划的报告版本">${keep ? option(selected, reference(flow.template) + ' · 已固定', selected) : ''}${recent.map((r) => option(value(r), `${reference(r)} · ${edition(r.edition)}`, selected))}</optgroup>` : ''}
    </select></label>
    ${session.team ? h`<label>预设审核人<select id="routine-reviewer">${option('', '每次送审时选择')}${people.map((m) => option(m.id, person(m), flow?.reviewer))}</select></label>` : ''}</div>
    <small id="routine-hint" aria-live="polite"></small>
    ${stale ? h`<p class="cycle-warning">原定审核人已停用。保存前请选择其他成员，或保留“每次送审时选择”。</p>` : ''}
    ${session.team ? h`<label id="routine-note-wrap" hidden>每期送审说明（选填）<textarea id="routine-note" rows="2" maxlength="600" placeholder="例如 请核对目标缺口及排班记录。">${stale ? '' : flow?.note || ''}</textarea></label>` : ''}
  </fieldset>`;
}

export function bindWorkflow() {
  const template = $('#routine-template');
  template.onchange = () => {
    $('#routine-hint').textContent = template.value.includes(':')
      ? '固定该版本的章节、分页和图表设置。每期重算数据，按原设置生成新摘要。正文、批注、文档引用和授权不带入。'
      : template.value
        ? '按台账生成数据章节和跟进事项。自动排入封面、目录、摘要及图表，历史不足且没有目标时使用本期图。'
        : '沿用上一份报告的章节标题和顺序。需要固定版式时，可在生成首份报告后选择它的版本。';
  };
  template.onchange();
  const reviewer = $('#routine-reviewer');
  if (reviewer) {
    const initial = reviewer.value;
    const note = $('#routine-note');
    const original = note.value;
    reviewer.onchange = () => {
      $('#routine-note-wrap').hidden = !reviewer.value;
      if (reviewer.value !== initial && note.value === original) note.value = '';
      else if (reviewer.value === initial && !note.value) note.value = original;
    };
    reviewer.onchange();
  }
}

export function readWorkflow() {
  const [doc, version] = $('#routine-template').value.split(':');
  const reviewer = $('#routine-reviewer')?.value || null;
  return {
    template: version ? { doc, version: Number(version) } : doc || null,
    reviewer,
    note: reviewer ? $('#routine-note').value.trim() : '',
  };
}

function scope(flow) {
  const names = Object.values(flow.views || {}).filter((v) => v.chart !== 'none');
  const style = flow.source
    ? `固定 ${reference(flow.source)}`
    : flow.edition
      ? '按本期数据起草'
      : '沿用上期章节';
  return `${style}${names.length ? ` · ${names.length} 幅图` : ''}`;
}

export function arrangement(plan, items) {
  const next = settings(plan);
  const targets = items.map(({ kind }) => {
    const metric = plan.preview?.metrics[kind];
    const unit =
      metric?.unit ?? (['attendance', 'surveys'].includes(kind) ? '%' : kind === 'projects' ? '个' : '次');
    const target = plan.targets[kind];
    return `${metric ? `${metric.label} ${metric.value}${unit}` : kinds[kind]} · ${target == null ? '未设目标' : `目标 ${target}${unit}`}`;
  });
  return h`<section class="routine-strip" aria-label="本期起草安排">
    <div>${icon('sheet')}<div><small>数据与目标</small><strong>${items.map((f) => f.name + ' v' + f.version).join('、')}</strong><small>${targets.join(' · ')}</small></div></div>
    <div>${icon('doc')}<div><small>报告版式</small><strong>${edition(next.edition)}</strong><small>${scope(next)}</small></div></div>
    <div>${icon('check')}<div><small>${session.team ? '预设审核人' : '确认方式'}</small><strong>${reviewName(next.review)}</strong><small>${session.team ? '由作者确认后送审' : '仅自己可见'}</small></div></div>
    ${btn('showRoutine', '起草清单', 'right', 'compact')}
  </section>${next.empty?.length ? h`<div class="cycle-warning">${icon('alert')}生成后需手填 ${next.empty.join('、')}，补齐后可送审。</div>` : ''}`;
}

export function showRoutine(plan, saved) {
  const info = saved ? saved.info : plan.preview;
  const flow = saved ? info.workflow : settings(plan);
  const views = Object.entries(flow.views || {});
  const p = saved ? saved.period : plan.period;
  const data = info?.sources || [];
  const heading = flow.headings || (flow.source && plan.workflow?.template?.sections?.map((s) => s.heading));
  dialog(
    `${period(p)} · ${saved ? '生成时的安排' : '起草清单'}`,
    h`<div class="routine-sheet">
    <div><strong>${plan.name}</strong><small>${plan.department} · 规则 v${flow.plan_version} · ${saved ? '已生成的初稿' : '最新快照预览'}</small></div>
    <section><h3>台账与统计</h3>${data.map((s) => {
      const m = info.metrics[s.kind];
      return h`<p>${s.name} v${s.version} · ${m.label}</p>
        <div><strong class="routine-value">${m.value}${m.unit}</strong>${m.target == null ? '未设目标' : `目标 ${m.target}${m.unit}`}</div>
        <details><summary>环比预警线 ${info.threshold}${m.change_unit} · 查看来源</summary><small>${s.file} · SHA-256 前十位 ${s.digest.slice(0, 10)}</small></details>`;
    })}${!info ? h`<p>${plan.missing || '暂时无法试算。'}</p>` : ''}
    ${info?.focus ? h`<p>分析重点　${info.focus}</p>` : ''}</section>
    <section><h3>${edition(flow.edition)} · ${scope(flow)}</h3>
    ${heading?.length ? h`<ol class="routine-order" aria-label="章节顺序">${heading.map((title) => h`<li>${title}</li>`)}</ol>` : ''}
    ${views.map(([k, v]) => h`<p>${kinds[k]} · ${labels[v.chart]}${v.chart === 'none' ? '' : v.placement === 'after' ? '（正文后）' : '（章首）'}${v.detail !== 'none' ? ' · ' + labels[v.detail] + '表' : ''}${v.analyze ? ' · 异常分析' : ''}</p>`)}
    ${flow.empty?.length ? h`<p class="cycle-warning">待手填章节　${flow.empty.join('、')}</p>` : ''}
    ${!saved ? h`<small>生成时重读数据。不会复用上期正文、批注、知识库摘录或成员授权。</small>` : ''}</section>
    <section><h3>${reviewName(flow.review)}</h3>${flow.review?.note ? h`<p>${flow.review.note}</p>` : ''}<small>${saved ? '这里保留生成时的预设。实际送审和定稿以报告记录为准。' : '先生成私有草稿。核对数据和分组后再决定是否分享。'}</small></section>
    <div class="actions end">${btn('close', '关闭')}${saved ? action('#edit/' + saved.doc, '打开报告', 'right', 'primary') : btn('editRoutine', '调整规则', 'edit', 'primary')}</div></div>`,
  );
}
