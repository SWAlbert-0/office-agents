import { leaveSession, leavingSession, localFetch, session } from './session.js';

const roles = { manager: 'Manager', planner: 'Planner', data: 'Data', writer: 'Writer', checker: 'Checker' };
const actions = { manager: '最终验收', planner: '规划大纲', data: '核对资料', writer: '撰写报告', checker: '审核稿件' };
const revisions = { planner: '选择依据', data: '核对口径', writer: '拟写建议', checker: '审核建议', manager: '验收建议' };
const active = (status) => ['running', 'queued'].includes(status);
const duration = (ms) => (ms < 1000 ? `${ms} 毫秒` : `${(ms / 1000).toFixed(1)} 秒`);
const diagnostics = {
  timeout: '协作请求超时', gateway: '网关暂不可用', http: '请求被网关拒绝',
  receipt: '回复与本次请求不匹配', missing_receipt: '无法确认回复来源', scope: '回复与所选范围不符',
  numbers: '回复含额外数字', paragraphs: '正文数字或格式未通过检查', sections: '章节未对齐',
  validation: '回复未通过内容校验', tool: '未取得本次工具核算记录',
  mismatch: '核算结果不一致，审核回复未通过校验',
  priority: '资料优先顺序中有无效来源',
  schema: '回复格式未通过', envelope: '回复格式未通过', result_type: '回复格式未通过',
  verdict: '审核回复格式未通过', decision: '审核回复格式未通过', reason: '退回未给出具体理由',
  selection: '改写超出选文范围', checkpoint: '保存的步骤与当前任务不一致',
  comparison: '补充文字重复或越界比较统计结果',
  ollama: '本机模型不可用', context: '超出本机处理范围',
};

// No message, title, prompt or model output is used as display text. A valid
// handoff reply does not prove native file access or a business tool invocation.
function describe(event, scenario, round) {
  const d = event.details;
  const role = d.target || event.agent;
  const action = (scenario === 'studio' ? revisions : actions)[role] || '处理任务';
  const draft = d.round ?? round;
  const attempt = d.attempt ? ` · 第 ${d.attempt} 次尝试` : '';
  const stage = draft > 1 && role === 'writer' ? `第 ${draft} 稿修订` : action;
  const labels = {
    parsing: '正在核对部门、季度和导出要求', parsed: '已确认部门和季度',
    prepared: '建报依据已保存，等待规划大纲', confirmed: '大纲已确认', resumed: '已按要求继续未完成的步骤',
    started: `开始${stage}`, checkpoint: `${stage} · ${['checker', 'manager'].includes(role) ? '通过，' : ''}成果已保存`,
    published: '报告草稿已保存', preparing: `正在准备${stage}${attempt}`,
    sent: `正在发送${stage}请求${attempt}`, received: `${stage} · 已收到有效回复${attempt}`,
    unconfirmed: `${stage} · ${diagnostics[d.category] || '未收到有效回复'}${attempt}`,
    collected: '程序已读取并校验本季度模拟资料',
    metric: d.metric ? `已核对${d.metric} ${d.value}` : '已核对指标',
    approved: `第 ${draft} 稿审核通过`, rejected: `第 ${draft} 稿${role === 'manager' ? '验收' : '审核'}退回`,
    exported: scenario === 'tech' ? '已导出 Markdown 和 PDF' : '已导出 Markdown',
    native_reply: '转发格式异常，已核对本次接收方原始回复',
    local_generation: `本机模型已返回答复，正在核验${attempt}`,
    reused: '沿用原任务已验证的步骤，本步未再次调用模型',
    recorded: '已记录本阶段活动',
  };
  let message = labels[d.kind] || labels.recorded;
  if (d.kind === 'business_tool') {
    const tool = role === 'data' ? '季度核算（office_calculate）' : '独立复核（office_verify）';
    message = `程序已执行${tool} · ${d.status === 'mismatch' ? '结果不一致' : role === 'data' ? '核算完成' : '结果一致'}${attempt}`;
  }
  if (d.kind === 'rejected' && d.verified) message += ` · ${d.metric}写为 ${d.proposed}，核算结果为 ${d.verified}。`;
  if (d.relay_ms != null) message += ` · 交接 ${duration(d.relay_ms + (d.prepare_ms || 0))}`;
  else if (d.elapsed_ms != null) message += ` · 用时 ${duration(d.elapsed_ms)}`;
  return { ...event, role, name: roles[role] || '系统', message };
}

export function stageTime(events, created) {
  const start = events.findLast(({ details }) =>
    ['started', 'parsing'].includes(details.kind) || (details.kind === 'preparing' && !(details.attempt > 1)),
  );
  const since = start?.time || created;
  return `${start ? '本阶段' : '提交后'}已过 ${Math.max(0, Math.floor((Date.now() - Date.parse(since)) / 1000))} 秒`;
}

// Both transports use the same session-bound GET and task-local cursor. Advance
// only after decoding a complete frame, including when UTF-8 spans two reads.
export function watchActivity(id, update, connection) {
  const path = '/api/tasks/' + encodeURIComponent(id) + '/activity';
  const events = [];
  let round = 1, failures = 0, stopped = false, lastState = '', timer, request;
  function stop() {
    stopped = true;
    clearTimeout(timer);
    request?.abort();
    window.removeEventListener('pagehide', suspend);
    window.removeEventListener('pageshow', restore);
  }
  function suspend() {
    clearTimeout(timer);
    request?.abort();
    request = null;
  }
  function restore(e) {
    if (e.persisted && !stopped) read();
  }
  function denied(status) {
    stop();
    if (session?.team && [401, 403].includes(status)) leaveSession(false);
    else connection('无法继续查看这项任务。');
  }
  async function accept(packet) {
    for (const event of packet.events) {
      if (event.seq <= events.length) continue;
      if (event.seq !== events.length + 1) throw Error('活动序号不连续');
      const entry = describe(event, packet.scenario, round);
      if (packet.engine === 'local') entry.name = '本地规则';
      if (packet.engine === 'ollama') entry.name = '本机 Qwen';
      events.push(entry);
      if (event.details.kind === 'rejected') round = (event.details.round ?? round) + 1;
    }
    if (packet.more) return;
    const state = [events.length, packet.status, packet.revision].join('/');
    if (state !== lastState) {
      await update({ ...packet, events });
      lastState = state;
    }
    if (!active(packet.status)) {
      connection('');
      stop();
    }
  }
  async function read() {
    if (stopped || leavingSession()) return;
    const current = request = new AbortController();
    const stream = failures < 2;
    const url = `${path}${stream ? '/stream' : ''}?after=${events.length}`;
    let timeout;
    const deadline = () => {
      clearTimeout(timeout);
      timeout = setTimeout(() => current.abort(), 24000);
    };
    try {
      deadline();
      const response = await localFetch(url, { signal: current.signal });
      if (current !== request || stopped) return;
      if ([401, 403, 404].includes(response.status)) return denied(response.status);
      if (!response.ok) throw Error();
      if (!stream) {
        const packet = await response.json();
        if (current !== request || stopped) return;
        connection('正在定时查询进度');
        await accept(packet);
        if (!stopped && current === request) timer = setTimeout(read, packet.more ? 0 : 1800);
        return;
      }
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      while (!stopped && current === request) {
        deadline();
        const { done, value } = await reader.read();
        if (current !== request || stopped) return;
        if (done) throw Error();
        buffer += decoder.decode(value, { stream: true });
        const frames = buffer.split(/\r?\n\r?\n/);
        buffer = frames.pop();
        for (const frame of frames) {
          if (stopped || current !== request) return;
          const data = /^data: (.+)$/m.exec(frame)?.[1];
          if (!data) continue;
          if (/^event: denied$/m.test(frame)) return denied(Number(data));
          const packet = JSON.parse(data);
          // The already-open stream cannot see a cookie changed by a sibling tab.
          // Check the current cookie/header pair before applying its next batch.
          if (session?.team) {
            const check = await localFetch('/api/session', { signal: current.signal });
            if (stopped || current !== request || leavingSession()) return;
            if ([401, 403].includes(check.status)) return denied(check.status);
            if (!check.ok) throw Error();
            if ((await check.json()).csrf !== session.csrf) return denied(403);
            if (stopped || current !== request || leavingSession()) return;
          }
          connection('');
          await accept(packet);
        }
      }
    } catch {
      if (current !== request || stopped || leavingSession()) return;
      current.abort();
      failures++;
      connection('正在恢复连接，不会再次提交');
      timer = setTimeout(read, Math.min(8000, 500 * 2 ** Math.min(4, failures - 1)));
    } finally {
      clearTimeout(timeout);
    }
  }
  window.addEventListener('pagehide', suspend);
  window.addEventListener('pageshow', restore);
  read();
  return stop;
}

export function appendActivity(list, events) {
  for (const event of events.slice(list.childElementCount)) {
    const item = document.createElement('li');
    item.dataset.seq = event.seq;
    if (['unconfirmed', 'rejected'].includes(event.details.kind) || event.details.status === 'mismatch')
      item.className = 'issue';
    const label = document.createElement('strong');
    label.className = 'line';
    label.textContent = event.name;
    const time = document.createElement('time');
    time.dateTime = event.time;
    time.textContent = new Date(event.time).toLocaleTimeString('zh-CN', { hour12: false });
    label.append(time);
    item.append(label, document.createTextNode(event.message));
    list.append(item);
  }
}

export function activityPanel(id, update) {
  const element = document.createElement('section');
  element.className = 'task-activity';
  element.innerHTML = `<div class="activity-line"><strong role="status">正在查询进度…</strong><small></small></div>
    <small class="activity-connection" role="status"></small>
    <details><summary>协作记录</summary><ol tabindex="0" aria-label="事件时间线"></ol></details>`;
  const summary = element.querySelector('strong');
  const clock = element.querySelector('small');
  const hint = element.querySelector('.activity-connection');
  const count = element.querySelector('summary');
  const log = element.querySelector('ol');
  let ticker;
  const details = element.querySelector('details');
  details.addEventListener('toggle', () => {
    if (details.open && !log.dataset.opened) {
      log.dataset.opened = 'true';
      log.scrollTop = log.scrollHeight;
    }
  });
  const cancel = watchActivity(id, async (packet) => {
    const { events, status, created_at } = packet;
    const last = events.at(-1);
    const follow = details.open && log.scrollHeight - log.scrollTop - log.clientHeight < 40 && !getSelection()?.toString();
    appendActivity(log, events);
    if (follow) log.scrollTop = log.scrollHeight;
    count.textContent = `协作记录 · ${events.length} 条`;
    summary.textContent = last ? `${last.name} · ${last.message}` : status === 'queued' ? '等待执行' : '暂无活动记录';
    clearInterval(ticker);
    if (active(status)) {
      const tick = () => { clock.textContent = stageTime(events, created_at); };
      tick();
      ticker = setInterval(tick, 1000);
    } else {
      clock.textContent = '';
      hint.textContent = '';
      summary.hidden = true;
    }
    await update(packet);
  }, (text) => {
    if (hint.textContent !== text) hint.textContent = text;
    if (text.startsWith('无法')) clearInterval(ticker);
  });
  return { element, stop() { clearInterval(ticker); cancel(); } };
}
