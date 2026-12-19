import {
  $,
  node,
  scenes,
  title,
  sample,
  states,
  pending,
  date,
  elapsed,
  showActivity,
  showTask,
} from './presentation.js';

import { localFetch, session } from './session.js';
import { readInference } from './start.js';
import { watchActivity } from './activity.js';
let stopActivity, activityEvents = [];
const records = new Map();
const inFlight = new Set();
const narrow = matchMedia('(max-width:840px)');
let selected = null;
let rendered = '';
let sending = false;
let revision = 0;
let scene = 'tech';
const draftKey = 'office.quarter.draft.v1';
const drafts = { tech: scenes.tech.prompt, admin: scenes.admin.prompt };
const separator = '\n写作重点：';
const ownTask = (id) => /^[a-z\d_-]{1,64}$/i.test(id);
const pendingTasks = () => [...records.values()].filter(pending);

function message(area, text = '', label, action) {
  const target = $(area);
  target.hidden = !text;
  target.replaceChildren(text);
  if (label) {
    const button = node('button', label, 'link');
    button.type = 'button';
    button.onclick = action;
    target.append(button);
  }
}
async function request(path = '', init = {}) {
  let response;
  try {
    response = await localFetch('/api/tasks' + path, {
      ...init,
      cache: 'no-store',
      signal: AbortSignal.timeout(20000),
    });
  } catch {
    throw new Error('无法连接任务服务。');
  }
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) {
    const error = new Error(typeof data?.detail === 'string' ? data.detail : '未收到有效回复。');
    error.status = response.status;
    throw error;
  }
  return data;
}

// Keep each scenario's unsent text for this tab only. The server owns submitted tasks.
function saveDraft() {
  drafts[scene] = $('prompt').value;
  try {
    if (!session.team) sessionStorage.setItem(draftKey, JSON.stringify({ scene, drafts }));
  } catch {}
}
try {
  const saved = session.team ? null : JSON.parse(sessionStorage.getItem(draftKey));
  if (Object.hasOwn(scenes, saved?.scene)) scene = saved.scene;
  for (const key of Object.keys(scenes)) {
    if (typeof saved?.drafts?.[key] === 'string') drafts[key] = saved.drafts[key];
  }
} catch {}
function draftParts(text) {
  const index = text.indexOf(separator);
  return index < 0 ? [text, ''] : [text.slice(0, index), text.slice(index + separator.length)];
}
function markDraft(preset = false) {
  const [base] = draftParts($('prompt').value);
  $('custom').hidden = base === scenes[scene].prompt;
  $('clear').hidden = $('prompt').value === scenes[scene].prompt;
  $('restore-draft').hidden = !preset || drafts[scene] === $('prompt').value;
  message('form-error');
  if (!preset) {
    saveDraft();
    if (!session.team && history.state?.draftScene !== scene && new URLSearchParams(location.search).get('scene') === scene)
      history.replaceState({ draftScene: scene }, '');
  }
}
function switchScene(key, preset = false) {
  scene = key;
  $('compose').elements.scene.value = key;
  $('prompt').value = preset ? scenes[key].prompt : drafts[key];
  const [base, focus] = draftParts($('prompt').value);
  $('focus').value = focus;
  $('advanced').open = preset || base !== scenes[key].prompt;
  markDraft(preset);
  sample(scenes[key]);
}
$('restore-draft').onclick = () => {
  switchScene(scene);
  $('advanced').open = true;
  $('prompt').focus();
};
for (const radio of document.querySelectorAll('input[name=scene]')) {
  radio.onchange = () => {
    const url = new URL(location.href);
    if (url.searchParams.has('scene')) {
      url.searchParams.set('scene', radio.value);
      history.replaceState(null, '', url);
    }
    switchScene(radio.value);
  };
}
$('focus').oninput = () => {
  const [base] = draftParts($('prompt').value);
  const text = $('focus').value;
  $('prompt').value = base + (text ? separator + text : '');
  markDraft();
};
$('prompt').oninput = () => {
  $('focus').value = draftParts($('prompt').value)[1];
  markDraft();
};
$('clear').onclick = () => {
  const key = scene,
    previous = drafts[key];
  drafts[key] = scenes[key].prompt;
  switchScene(key);
  message('form-error', '已恢复场景默认需求。', '撤销', () => {
    drafts[key] = previous;
    switchScene(key);
  });
};
narrow.onchange = () => {
  $('example').open = !narrow.matches;
};
$('example').open = !narrow.matches;
const initial = new URLSearchParams(location.search);
const requested = initial.get('scene');
if (!initial.get('task') && Object.hasOwn(scenes, requested)) {
  switchScene(requested, history.state?.draftScene !== requested);
  $('advanced').open = true;
} else switchScene(scene);

function historyList() {
  const jobs = [...records.values()].sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at));
  const count = jobs.filter(pending).length;
  $('pending-count').hidden = !count;
  $('pending-count').textContent = count;
  $('pending-count').setAttribute('aria-label', `${count} 份处理中`);
  if (count) {
    const latest = jobs.find(pending);
    message(
      'resume',
      `${count} 份汇报正在处理，最近一份为${title(scenes[latest.scenario])}。`,
      '查看进度',
      () => navigate(latest.id),
    );
  } else message('resume');
  if (!$('sidebar').open) return;
  const query = $('filter').value.trim().toLowerCase();
  const focus = document.activeElement.dataset.id;
  const list = document.createDocumentFragment();
  let total = 0;
  for (const t of jobs) {
    const s = scenes[t.scenario];
    if (!`${title(s)} ${s.period} ${t.prompt} ${t.id} ${states[t.status]}`.toLowerCase().includes(query))
      continue;
    const btn = node('button');
    btn.dataset.id = t.id;
    btn.title = t.prompt;
    if (selected === t.id) btn.setAttribute('aria-current', 'page');
    const row = node('span', undefined, 'line');
    row.append(node('strong', title(s)), node('span', states[t.status], `state ${t.status}`));
    const [base, focusText] = draftParts(t.prompt);
    const detail =
      focusText || (base === s.prompt ? '标准季报' : base.replace(/^生成[^，,]*汇报[，,]?/, '') || base);
    btn.append(row, node('small', `${date(t.created_at)} · ${detail}`));
    btn.onclick = () => navigate(t.id);
    list.append(btn);
    total++;
  }
  if (!total)
    list.append(
      node(
        'p',
        query ? '没有匹配的汇报，试试搜索部门名称。' : '还没有任务。提交后可在这里找回。',
        'muted',
      ),
    );
  $('total').textContent = `(${total})`;
  $('history').replaceChildren(list);
  if (focus)
    [...$('history').children].find((el) => el.dataset.id === focus)?.focus({ preventScroll: true });
}
async function loadList() {
  try {
    const tasks = await request();
    for (const t of tasks) {
      if (!records.has(t.id) || !pending(t)) records.set(t.id, t);
    }
    message('history-error');
    historyList();
    if (selected && records.has(selected)) renderSelected();
  } catch {
    message('history-error', '无法载入历史记录。', '重新查询', loadList);
  }
}
function openHistory() {
  $('filter').value = '';
  $('sidebar').showModal();
  historyList();
  loadList();
}
$('open-menu').onclick = openHistory;
$('close-menu').onclick = () => $('sidebar').close();
$('filter').oninput = historyList;
$('sidebar').onclick = (event) => {
  if (event.target === $('sidebar') && event.clientX < $('sidebar').getBoundingClientRect().left)
    $('sidebar').close();
};

function renderSelected() {
  const t = records.get(selected);
  if (!t) return;
  const signature = JSON.stringify([t.id, t.status]);
  if (signature === rendered) return;
  const changed = $('task').dataset.id !== t.id || $('task').dataset.state !== t.status;
  const justEnded = $('task').dataset.id === t.id && changed && !pending(t);
  $('task').dataset.id = t.id;
  $('task').dataset.state = t.status;
  $('task').hidden = false;
  document.title = `${title(scenes[t.scenario])} · ${states[t.status]} · 协作笺`;
  if (changed) {
    $('copy').lastElementChild.textContent = '复制正文';
    $('feedback').textContent = '';
  }
  const first = !stopActivity;
  showTask({ ...t, events: activityEvents }, first);
  rendered = signature;
  if (first) {
    const hint = node('small', '', 'activity-connection');
    hint.setAttribute('role', 'status');
    $('time-info').after(hint);
    stopActivity = watchActivity(t.id, async (packet) => {
      const task = records.get(t.id);
      if (selected !== t.id || !task) return;
      activityEvents = packet.events;
      if (pending(task) && !pending(packet)) {
        await refresh(t.id);
        if (selected !== t.id) return;
        if (pending(records.get(t.id))) throw Error('请重新查询结果。');
      } else if (pending(task) && task.status !== packet.status) {
        task.status = packet.status;
        renderSelected();
      }
      const latest = records.get(t.id);
      if (latest) showActivity({ ...latest, events: activityEvents });
    }, (text) => {
      if (hint.textContent !== text) hint.textContent = text;
    });
  }
  if (changed && !$('sidebar').open) {
    const selecting = Boolean(getSelection()?.toString());
    if (justEnded && !selecting && !$('trace').contains(document.activeElement)) window.scrollTo(0, 0);
    if (!selecting && document.activeElement === document.body) {
      const heading = $('task').querySelector(t.status === 'completed' ? '#markdown h1' : '#task-title');
      if (heading) {
        heading.tabIndex = -1;
        heading.focus({ preventScroll: true });
      }
    }
  }
}
async function refresh(id) {
  if (inFlight.has(id)) return;
  inFlight.add(id);
  try {
    const task = await request('/' + encodeURIComponent(id));
    if (task.scenario === 'author') {
      if (selected === id) location.replace(`./#write/${task.id}`);
      return;
    }
    if (task.scenario === 'studio') {
      if (selected === id) location.replace(`./#edit/${task.doc_id}/${task.id}`);
      return;
    }
    if (!records.has(id) || pending(records.get(id)) || !pending(task)) records.set(id, task);
    if (selected === id) {
      message('notice');
      renderSelected();
    }
    historyList();
  } catch (e) {
    if (e.status === 404) records.delete(id);
    if (selected === id) {
      if (e.status === 404) {
        $('task').hidden = true;
        message('notice', '找不到这份汇报。', '查看我的汇报', openHistory);
      } else {
        const cached = records.get(id);
        const text =
          cached && !pending(cached)
            ? '暂时无法连接服务，当前显示上次查询的结果。'
            : '暂时无法查询进度，任务可能仍在运行。请勿重复提交。';
        message('notice', text, '重新查询', () => refresh(id));
      }
    }
  } finally {
    inFlight.delete(id);
  }
}
function route() {
  stopActivity?.();
  stopActivity = null;
  activityEvents = [];
  $('progress').querySelector('.activity-connection')?.remove();
  revision++;
  const id = new URL(location.href).searchParams.get('task');
  selected = id && ownTask(id) ? id : null;
  rendered = '';
  $('sidebar').close();
  $('quick-confirm').close();
  $('new').hidden = !selected;
  $('create').hidden = !!selected;
  $('task').hidden = true;
  $('task').dataset.id = '';
  message('notice');
  window.scrollTo(0, 0);
  if (selected) {
    if (records.has(selected)) renderSelected();
    else message('notice', '正在找回汇报…');
    refresh(selected);
  } else {
    document.title = '新建季度汇报 · 协作笺';
    const key = new URLSearchParams(location.search).get('scene');
    if (Object.hasOwn(scenes, key) && key !== scene) switchScene(key, history.state?.draftScene !== key);
    checkInference();
    if (id !== null) message('notice', '汇报编号无效。', '查看我的汇报', openHistory);
    historyList();
  }
}
function navigate(id) {
  const url = new URL(location.href);
  url.searchParams.delete('scene');
  if (id) url.searchParams.set('task', id);
  else url.searchParams.delete('task');
  if (url.href !== location.href) history.pushState(null, '', url);
  route();
}
window.addEventListener('popstate', route);
$('drawer-new').onclick = $('new').onclick = () => navigate(null);
$('edit-copy').onclick = () => {
  if (records.get(selected)?.status === 'completed') location.href = './#import-task/' + selected;
};
function reuse() {
  const t = records.get(selected);
  const old = drafts[t.scenario];
  drafts[t.scenario] = t.prompt;
  switchScene(t.scenario);
  navigate(null);
  $('advanced').open = true;
  $('prompt').focus();
  if (old !== t.prompt && old !== scenes[scene].prompt) {
    message('form-error', '已沿用本次需求，原草稿可恢复。', '恢复原草稿', () => {
      drafts[t.scenario] = old;
      switchScene(t.scenario);
    });
  }
}
$('reuse').onclick = $('revise').onclick = reuse;
$('copy').onclick = async () => {
  const id = selected;
  const paragraphs = [...$('markdown').children].filter((el) => el.id !== 'inline-basis');
  const body = paragraphs.map((el) => el.innerText).join('\n\n');
  try {
    await navigator.clipboard.writeText(body);
    if (id !== selected) return;
    $('copy').lastElementChild.textContent = '已复制';
    $('feedback').textContent = '正文已复制到剪贴板';
    setTimeout(() => {
      $('copy').lastElementChild.textContent = '复制正文';
    }, 1800);
  } catch {
    message('notice', '无法访问剪贴板，请选中正文手动复制。');
  }
};
let inferenceCheck = 0;
async function checkInference() {
  const check = ++inferenceCheck;
  $('check-inference').disabled = true;
  $('quick-inference').textContent = '正在检测模型服务…';
  const info = await readInference();
  if (check !== inferenceCheck) return;
  const description = [info.name, info.fee, info.tip].filter(Boolean).join(' ');
  $('quick-inference').textContent = description;
  $('quick-inference').classList.toggle('unchecked', !info.ready);
  $('check-inference').disabled = false;
  return description;
}
$('check-inference').onclick = checkInference;
$('cancel-submit').onclick = () => $('quick-confirm').close();
async function confirmRun(text, key, retry = false, resume = null) {
  const dialog = $('quick-confirm');
  if (sending || dialog.open) return;
  $('confirm-prompt').textContent = text;
  const sources = key === 'tech' ? '项目、考勤及成果' : '服务问卷及办理量';
  $('confirm-scope').textContent = `${title(scenes[key])}。五个角色将使用上述需求、${sources}的模拟资料和统计结果、报告草稿及审核意见。`;
  $('confirm-inference').textContent = '正在核对当前模型服务…';
  const button = $('confirm-submit');
  if (resume) $('confirm-scope').textContent += ` 将另建任务，复用原任务已核验的 ${resume.saved_steps} 个步骤，后续调用可能计费。`;
  button.textContent = resume ? '确认范围和费用并继续' : '确认范围和费用并生成';
  button.disabled = true;
  dialog.showModal();
  const description = await checkInference();
  if (!description || !dialog.open) return;
  $('confirm-inference').textContent = description;
  button.disabled = false;
  button.onclick = () => {
    if (!dialog.open) return;
    dialog.close();
    submit(text, key, retry, resume);
  };
}
async function submit(text, key, retry = false, resume = null) {
  if (sending) return;
  const target = retry ? 'notice' : 'form-error';
  const existing = pendingTasks().find((t) => t.prompt === text);
  if (existing) {
    message(target, '相同需求已在处理中。', '查看进度', () => navigate(existing.id));
    return;
  }
  const current = revision;
  sending = true;
  $('fields').disabled = $('retry').disabled = true;
  $('submit').firstElementChild.textContent = '正在提交…';
  message(target);
  try {
    const job = await request(resume ? `/${encodeURIComponent(resume.id)}/resume` : '', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(resume ? { consent: true } : { prompt: text }),
    });
    if (resume) {
      resume.continued_as = job.id;
      delete resume.saved_steps;
    }
    records.set(job.id, job);
    if (!retry && drafts[key].trim() === text) {
      drafts[key] = scenes[key].prompt;
      switchScene(scene);
    }
    historyList();
    if (current === revision) navigate(job.id);
  } catch (error) {
    if (current !== revision) return;
    if ([404, 409, 422].includes(error.status)) {
      message(target, error.message);
      if (!retry) {
        $('advanced').open = true;
        $('fields').disabled = false;
        $('prompt').focus();
      }
    } else {
      message(target, '未能确认提交结果。请先查找已有任务，避免重复生成。', '查看我的汇报', openHistory);
    }
  } finally {
    sending = false;
    $('fields').disabled = $('retry').disabled = false;
    sample(scenes[scene]);
  }
}
$('compose').onsubmit = (e) => {
  e.preventDefault();
  const text = $('prompt').value.trim();
  const normalized = text.normalize('NFKC').replace(/\s/g, '');
  const other = scenes[scene === 'tech' ? 'admin' : 'tech'];
  let error = '';
  if (!text || text.length > 2000) error = '请将完整需求控制在 1 至 2000 字之间。';
  else if (!normalized.includes(scenes[scene].department) || normalized.includes(other.department)) {
    error = `请在完整需求中只指定${scenes[scene].department}，或切换上方季报。`;
  }
  if (error) {
    message('form-error', error);
    $('advanced').open = true;
    $('prompt').focus();
    return;
  }
  confirmRun(text, scene);
};
$('continue-task').onclick = () => {
  const t = records.get(selected);
  if (t?.status !== 'failed') return;
  if (t.continued_as) navigate(t.continued_as);
  else if (t.saved_steps) confirmRun(t.prompt, t.scenario, true, t);
};
$('retry').onclick = () => {
  const t = records.get(selected);
  if (t?.status === 'failed') confirmRun(t.prompt, t.scenario, true);
};
route();
loadList();
const clockTimer = setInterval(() => {
  const task = records.get(selected);
  if (pending(task)) elapsed({ ...task, events: activityEvents });
}, 1000);
const historyTimer = setInterval(() => {
  for (const task of pendingTasks()) if (task.id !== selected || !stopActivity) refresh(task.id);
}, 5000);
window.addEventListener('pagehide', (event) => {
  if (event.persisted) return;
  clearInterval(clockTimer);
  clearInterval(historyTimer);
  stopActivity?.();
});
