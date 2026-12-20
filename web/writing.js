import { $, h, modal, btn, dialog, api, toast, option, page, title, action } from './ui.js';

const flags = [
  ['lead', '开头先给结论，再说明依据'],
  ['concise', '保留具体事项，省去口号和套话'],
  ['owner', '行动建议写明岗位，未确定的责任人标为待确认'],
];
const path = 'writing-preferences';

function preferencesMarkup(data) {
  const selected = flags.filter(([key]) => data[key]).map(([, text]) => text);
  return h`<div class="writing-page-grid"><section class="panel writing-main-card"><div class="writing-section"><h2>行文语气</h2><div class="tone-options">${[['default','遵循本次要求'],['formal','正式简洁'],['plain','通俗易读']].map(([value,label]) => h`<label class="tone-card ${data.tone === value ? 'selected' : ''}"><input type="radio" name="writing-tone" value="${value}" ${data.tone === value ? 'checked' : ''}><strong>${label}</strong></label>`)}</div></div><div class="writing-section"><h2>表达习惯</h2><div class="writing-flag-list">${flags.map(([key,text]) => h`<label class="writing-flag"><input type="checkbox" id="writing-${key}" ${data[key] ? 'checked' : ''}><span><strong>${text}</strong><small>${key === 'lead' ? '适合需要快速了解结论的工作简报。' : key === 'concise' ? '保留可执行事项，减少泛化表达。' : '让行动建议更容易进入跟进流程。'}</small></span></label>`)}</div></div><div class="writing-section"><div class="writing-section-head"><h2>补充偏好</h2><span id="writing-count">${(data.note || '').length} / 200</span></div><textarea id="writing-note" maxlength="200" rows="5" placeholder="例如，例会简报优先列出需要决定的事项">${data.note || ''}</textarea><p class="writing-privacy">只填写表达习惯。请勿填写姓名、内部材料和业务数字。</p></div><div class="writing-actions"><button class="bare" data-writing-action="clear">清除偏好</button><button class="primary" data-writing-action="save">保存偏好</button></div></section><aside class="panel writing-preview"><h2>生效预览</h2><p>本次建报确认时可以选择是否使用这些偏好，已有报告不会改变。</p><div id="writing-preview-list">${selected.length ? h`<ul>${selected.map((text) => h`<li>${text}</li>`)}</ul>` : h`<div class="writing-empty">尚未设置偏好</div>`}</div><div class="writing-scope"><strong>适用范围</strong><span>本机模型或五角色协作建报时按次勾选生效。</span></div></aside></div>`;
}

export async function writingPage() {
  const data = await api(path);
  page.innerHTML = title('个人写作偏好', '仅自己可见。智能建报前可逐次勾选启用，不会改动已生成的报告。', action('#write', '去智能建报', 'spark', 'primary')) + preferencesMarkup(data);
  const updatePreview = () => {
    const list = flags.filter(([key]) => $(`#writing-${key}`).checked).map(([, text]) => text);
    $('#writing-preview-list').innerHTML = list.length ? h`<ul>${list.map((text) => h`<li>${text}</li>`)}</ul>` : h`<div class="writing-empty">尚未设置偏好</div>`;
    const tone = $('input[name="writing-tone"]:checked')?.value;
    document.querySelectorAll('.tone-card').forEach((card) => card.classList.toggle('selected', card.querySelector('input').value === tone));
  };
  page.querySelectorAll('input, textarea').forEach((input) => input.addEventListener('input', () => { updatePreview(); if (input.id === 'writing-note') $('#writing-count').textContent = `${input.value.length} / 200`; }));
  $('[data-writing-action="clear"]').onclick = async () => { if (!confirm('清除已保存的写作偏好？已有任务不会改变。')) return; await api(path, 'PUT', { version: data.version }); await writingPage(); toast('个人写作偏好已清除'); };
  $('[data-writing-action="save"]').onclick = async () => { const payload = { version: data.version, tone: $('input[name="writing-tone"]:checked').value, note: $('#writing-note').value.trim() }; flags.forEach(([key]) => payload[key] = $(`#writing-${key}`).checked); await api(path, 'PUT', payload); toast('个人写作偏好已保存'); };
}

export async function writingPrefs() { location.hash = '#writing'; }

export function preferenceNote(lines, starting) {
  if (!lines?.length) return '';
  return h`<section class="panel"><strong>${starting ? '可选用个人写作偏好' : '本次已确认的写作偏好'}</strong><ul>${lines.map((s) => h`<li>${s}</li>`)}</ul>${starting ? h`<label class="consent"><input id="use-writing" type="checkbox">本次发送并用于规划、撰写与审核</label>` : ''}</section>`;
}
