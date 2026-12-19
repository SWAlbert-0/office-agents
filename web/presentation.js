import { renderMarkdown } from './markdown.js';
import { appendActivity, stageTime } from './activity.js';

export const $ = (id) => document.getElementById(id);
export const scenes = {
  tech: {
    department: '技术部',
    quarter: '第二季度',
    period: '2026Q2',
    prompt:
      '生成2026年第二季度技术部工作汇报，包含项目进度、人员考勤、成果统计，格式为Markdown，导出为PDF',
    hint: '例如，请在总结中重点说明还在进行的项目。',
    sample: `本季度多数项目已完成，数据归档服务仍在推进。
### 项目进度
共跟进 4 个项目，已完成 3 个，进行中 1 个。
### 人员考勤
应出勤 600 人日，实际出勤 588 人日，出勤率 98%。
### 成果统计
本季度共登记 3 项成果，包括统一身份认证上线、日志检索平台开放跨服务查询和故障告警接入值班通知。`,
  },
  admin: {
    department: '行政部',
    quarter: '第一季度',
    period: '2026Q1',
    prompt: '生成2026年第一季度行政部工作汇报，重点突出行政服务满意度，格式为Markdown',
    hint: '例如，请在下一步计划中强调如何跟进低分评价。',
    sample: `本季度多数有效问卷给出了满意评价。问卷结果仅反映有效样本的意见。
### 行政服务满意度
满意度为 80%。10 份有效问卷中有 8 份达到 4 分及以上，另有 1 份空白问卷未计入分母。
### 服务办理情况
本季度办理行政服务 360 件，新增线上工单受理入口。
### 下一步计划
逐项回访低分评价对应的服务事项，记录改进结果。`,
  },
};
export const states = { queued: '排队中', running: '生成中', completed: '已完成', failed: '未完成' };
export const pending = (task) => ['queued', 'running'].includes(task?.status);
export const title = (scene) => `${scene.department} · 2026 年${scene.quarter}`;
const roles = {
  manager: '需求协调',
  planner: '大纲规划',
  data: '数据整理',
  writer: '报告撰写',
  checker: '审核校验',
};
const names = {
  manager: 'Manager',
  planner: 'Planner',
  data: 'Data',
  writer: 'Writer',
  checker: 'Checker',
};

export function node(tag, text, cls) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (cls) el.className = cls;
  return el;
}
export function icon(name) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  const use = document.createElementNS(svg.namespaceURI, 'use');
  use.setAttribute('href', '#i-' + name);
  svg.setAttribute('class', 'icon');
  svg.setAttribute('aria-hidden', 'true');
  svg.append(use);
  return svg;
}
export function date(value, timeOnly = false) {
  const d = new Date(value);
  if (Number.isNaN(+d)) return '';
  return d.toLocaleString('zh-CN', {
    hour12: false,
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    ...(!timeOnly && { month: '2-digit', day: '2-digit' }),
  });
}
export function sample(scene) {
  $('period').textContent = scene.period;
  $('focus').placeholder = scene.hint;
  $('submit').firstElementChild.textContent = `生成${scene.department}季报`;
  renderMarkdown(
    $('sample-text'),
    `## 2026年${scene.quarter}${scene.department}工作汇报\n${scene.sample}`,
  );
}
function table(headers, rows) {
  const result = node('table');
  const head = result.createTHead().insertRow();
  for (const label of headers) head.append(node('th', label));
  const body = result.createTBody();
  for (const values of rows) {
    const tr = body.insertRow();
    for (const val of values) tr.insertCell().textContent = val;
  }
  return result;
}
function readBasis() {
  $('basis').focus({ preventScroll: true });
  $('basis').scrollIntoView({ block: 'start' });
}
$('show-basis').onclick = readBasis;

// Match only the verified sentence. The document is still rendered as untrusted text.
function showEvidence(task) {
  const area = $('basis');
  const tech = task.scenario === 'tech';
  const metric = tech ? '出勤率' : '满意度';
  const heading = node('h2', `${metric}的计算依据`);
  heading.prepend(icon('table'));
  area.replaceChildren(heading);
  const b = task.basis;
  if (!b || b.period !== scenes[task.scenario].period) {
    area.append(node('p', '这份历史报告没有保存计算明细。请按正文中的统计口径和来源文件核对。'));
    return;
  }
  const m = b.metrics;
  const percent = tech ? m.attendance_rate : m.satisfaction_rate;
  const rate = `${percent}%`;
  const calculated = tech
    ? (100 * m.attended_days) / m.expected_days
    : (100 * m.satisfied) / m.responses;
  const relation = calculated === percent ? '=' : '≈';
  const rows = node('details');
  rows.append(node('summary', tech ? '查看每月考勤明细' : '查看问卷评分与排除记录'));
  if (tech) {
    area.append(
      node(
        'p',
        `${m.attended_days} 实际人日 ÷ ${m.expected_days} 应出勤人日 ${relation} ${rate}`,
        'formula',
      ),
      node('p', `先汇总 ${b.rows.length} 个月的实际和应出勤人日，再计算季度出勤率。`),
    );
    rows.append(
      table(
        ['月份', '实际人日', '应出勤人日'],
        b.rows.map((r) => [`${r.month} 月`, r.attended, r.expected]),
      ),
    );
  } else {
    area.append(
      node('p', `${m.satisfied} 份满意问卷 ÷ ${m.responses} 份有效问卷 ${relation} ${rate}`, 'formula'),
      node(
        'p',
        `收到 ${b.rows.length} 份问卷，排除 ${m.blank_responses} 份空白问卷。评分达到 ${m.satisfaction_min_score} 分计为满意。`,
      ),
      node('p', `${m.services} 件是服务办理量，不参与满意度计算。`),
    );
    rows.append(
      table(
        ['问卷编号', '评分', '计入方式'],
        b.rows.map((r) => [
          r.id,
          r.score ?? '空白',
          r.score === null ? '排除' : r.score >= m.satisfaction_min_score ? '满意' : '未达标准',
        ]),
      ),
    );
  }
  area.append(rows, node('small', `生成时的模拟资料 · ${b.period} · ${b.source}`));
  const prefix = tech
    ? `应出勤 ${m.expected_days} 人日，实际出勤 ${m.attended_days} 人日，出勤率 `
    : '行政服务满意度为 ';
  const paragraph = [...$('markdown').querySelectorAll('p')].find((p) =>
    p.textContent.startsWith(prefix + rate + '。'),
  );
  if (paragraph) {
    const text = paragraph.textContent,
      start = text.indexOf(rate);
    const cite = node('button', rate, 'citation');
    cite.setAttribute('aria-label', `${metric} ${rate}，查看计算依据`);
    const link = node('button', `查看${metric}依据`);
    link.id = 'inline-basis';
    link.append(icon('arrow'));
    link.onclick = cite.onclick = readBasis;
    // Keep the metric, clickable rate and following punctuation on one line.
    const from = tech ? prefix.lastIndexOf(metric) : 0;
    const end = start + rate.length;
    const stop = end + 1;
    const phrase = node('span', undefined, 'rate-phrase');
    phrase.append(text.slice(from, start), cite, text.slice(end, stop));
    paragraph.replaceChildren(text.slice(0, from), phrase, text.slice(stop));
    paragraph.after(link);
    const back = node('button', `返回正文中的${metric}`, 'link');
    back.id = 'back-to-report';
    back.onclick = () => {
      cite.focus({ preventScroll: true });
      cite.scrollIntoView({ block: 'center' });
    };
    area.append(back);
  }
}
function report(task, scene) {
  renderMarkdown($('markdown'), task.markdown || '');
  $('report-label').textContent = scene.department + ' · 季度汇报';
  $('report-date').textContent = date(task.created_at);
  $('downloads').replaceChildren();
  for (const [kind, label] of [
    ['pdf', 'PDF'],
    ['md', 'Markdown'],
  ]) {
    const path = task.files?.[kind];
    if (path !== `/api/tasks/${task.id}/files/report.${kind}`) continue;
    const link = node(
      'a',
      `下载 ${label}`,
      $('downloads').childElementCount ? 'button' : 'button primary',
    );
    link.href = path;
    link.download = '';
    link.prepend(icon('download'));
    $('downloads').append(link);
  }
  showEvidence(task);
}

function trace(task, changed) {
  const log = $('events');
  const events = task.events;
  const returns = events.filter((e) => e.details.kind === 'rejected');
  $('rounds').textContent =
    `${events.length} 条` + (returns.length ? ` · ${returns.length} 次退回` : '');
  const rejection = returns.at(-1);
  $('review').hidden = !rejection;
  if (rejection) {
    const approved = events.find((e) => e.seq > rejection.seq && e.details?.kind === 'approved');
    const outcome = approved ? `，第 ${approved.details.round} 稿通过` : '';
    const label = `第 ${rejection.details?.round ?? returns.length} 稿${rejection.agent === 'manager' ? '验收' : '审核'}退回${outcome}`;
    const reason = task.rejection || rejection.message.split(' · ')[1] || '本次审核未通过，请核对该稿及统计依据。';
    $('review').replaceChildren(node('strong', label), reason);
  }
  $('last-update').textContent = events.length
    ? '最近更新于 ' + date(events.at(-1).time, true)
    : '尚未产生交接记录。';
  if (changed) $('trace').open = pending(task) && !matchMedia('(max-width:840px)').matches;
  if (changed) log.replaceChildren();
  const follow = log.scrollHeight - log.scrollTop - log.clientHeight < 40 && !getSelection()?.toString();
  appendActivity(log, events);
  if (follow) log.scrollTop = log.scrollHeight;
}
function steps(events, failed) {
  const actions = {};
  for (const { agent, details: d } of events) {
    actions[agent] ??= '已参与';
    if (d?.kind === 'parsing') actions.manager = '正在核对需求';
    if (d?.kind === 'parsed') actions.manager = '已确认部门和季度';
    if (d?.kind === 'collected') actions.data = '已校验模拟资料';
    if (d?.kind === 'preparing') actions[d.target] = d.attempt > 1 ? '准备重试' : '正在建立会话';
    if (d?.kind === 'sent') actions[d.target] = `正在发送 · 第 ${d.attempt ?? 1} 次尝试`;
    if (d?.kind === 'received') actions[agent] = '已收到有效回复';
    if (d?.kind === 'business_tool') actions[d.target] = d.status === 'mismatch' ? '程序核算不一致' : '程序已完成核算';
    if (d?.kind === 'unconfirmed') actions[d.target] = '未收到有效回复';
    if (d?.kind === 'metric' && d.metric) actions.data = `${d.metric} ${d.value}`;
    if (d?.kind === 'approved') actions.checker = '数据、章节和格式已核对';
    if (d?.kind === 'rejected') actions[agent] = `第 ${d.round} 稿已退回`;
    if (d?.kind === 'reused') actions[agent] = '已复用原步骤';
  }
  const last = events.at(-1),
    info = last?.details;
  const current = info?.target ?? last?.agent;
  $('roles').replaceChildren(
    ...Object.entries(roles).map(([key, name]) => {
      const active = key === current;
      const cls = active ? (failed ? 'issue' : 'active') : actions[key] ? 'done' : '';
      const item = node('li', undefined, cls);
      const who = node('strong', name);
      who.append(node('small', names[key]));
      const text =
        active && failed
          ? info?.kind === 'unconfirmed'
            ? '未收到有效回复'
            : '最近记录，流程已停止'
          : actions[key] || (failed ? '未执行' : '等待前序步骤');
      item.append(
        icon({ active: 'time', done: 'check', issue: 'warn' }[cls] || 'doc'),
        who,
        node('span', text),
      );
      return item;
    }),
  );
}
export function elapsed(task) {
  const clock = $('time-info');
  if (!clock || !pending(task)) return;
  const text = stageTime(task.events, task.created_at);
  if (clock.textContent !== text) clock.replaceChildren(icon('time'), text);
}
function progress(task, scene) {
  const failed = task.status === 'failed';
  const last = task.events.at(-1),
    info = last?.details;
  const rejected = task.events.filter((e) => e.details?.kind === 'rejected').at(-1);
  $('task-title').textContent = `2026年${scene.quarter}${scene.department}工作汇报`;
  $('recovery').hidden = !failed;
  elapsed(task);
  let heading = '正在确认汇报要求';
  let body = '确认后将规划大纲，整理资料并撰写报告。';
  let advice = '离开此页后任务仍会继续。可从“我的汇报”返回，无需再次提交。';
  if (failed) {
    $('time-info').replaceChildren(icon('warn'), '本次未生成可下载的文件');
    if (rejected && rejected === last) heading = '报告未通过审核';
    else if (info?.kind === 'unconfirmed') heading = `未收到 ${names[info.target]} 的有效回复`;
    else heading = '汇报生成未完成';
    body = [task.error, rejected === last ? task.rejection || rejected?.message : ''].filter(Boolean).join('\n');
    $('continue-task').hidden = !task.saved_steps && !task.continued_as;
    $('continue-task').textContent = task.continued_as ? '查看后续任务' : '继续未完成步骤';
    $('retry').classList.toggle('primary', $('continue-task').hidden);
    advice = task.saved_steps
      ? `已保存 ${task.saved_steps} 个步骤。继续处理会沿用已核验的结果，未完成的步骤可能再次计费。`
      : task.continued_as ? '已另建后续任务。查看进度不会发起新的模型请求。' : '重新生成会从头开始，并可能再次消耗模型额度。';
  } else if (task.status === 'queued') {
    heading = '已收到需求，正在排队';
    body = '服务会按提交顺序处理汇报。开始后，这里会自动显示进度。';
  } else if (info?.kind === 'preparing' || info?.kind === 'sent') {
    const evidence = task.events.findLast((e) => ['metric', 'approved', 'rejected', 'collected'].includes(e.details.kind));
    const stages = {
      planner: '正在等待汇报大纲', data: '正在等待指标复算结果',
      writer: rejected ? '正在等待修订稿' : '正在等待报告初稿',
      checker: '正在等待审核结果', manager: '正在等待最终验收',
    };
    heading = stages[info.target] || '正在协作';
    body = [last.message, evidence?.message].filter(Boolean).join('\n');
  } else if (last && info?.kind !== 'parsing') {
    heading = `${roles[last.role] || '协作'} · 最新进度`;
    body = last.message;
  }
  $('stage-title').textContent = heading;
  $('stage-body').textContent = body;
  $('stage-advice').textContent = advice;
  steps(task.events, failed);
}
export function showTask(task, changed) {
  const scene = scenes[task.scenario];
  const done = task.status === 'completed';
  $('task').className = task.status;
  $('status').dataset.state = task.status;
  $('status').replaceChildren(
    icon(done ? 'check' : pending(task) ? 'time' : 'warn'),
    done ? '审核通过' : states[task.status],
  );
  $('document').hidden = $('downloads').hidden = $('basis').hidden = $('copy').hidden = !done;
  $('edit-copy').hidden = !done;
  $('reuse').hidden = task.status === 'failed';
  $('progress').hidden = done;
  if (changed) {
    $('request-details').open = false;
    $('request').textContent = task.prompt;
    $('meta').textContent = `${date(task.created_at)} 创建\n任务 ${task.id}`;
  }
  if (done) report(task, scene);
  showActivity(task, changed);
}
export function showActivity(task, changed = false) {
  if (task.status !== 'completed') progress(task, scenes[task.scenario]);
  trace(task, changed);
}
