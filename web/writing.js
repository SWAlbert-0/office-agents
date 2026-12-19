import { $, h, modal, btn, dialog, api, toast, option } from './ui.js';

const flags = [
  ['lead', '开头先给结论，再说明依据'],
  ['concise', '保留具体事项，省去口号和套话'],
  ['owner', '行动建议写明岗位，未确定的责任人标为待确认'],
];
const path = 'writing-preferences';
export async function writingPrefs() {
  const data = await api(path);
  dialog(
    '我的写作偏好',
    h`<p>仅自己可见。生成大纲前可逐次确认使用，已有报告不会改变。</p>
  <label>行文语气<select id="writing-tone">${[
    ['default', '遵循本次要求'],
    ['formal', '正式简洁'],
    ['plain', '通俗易读'],
  ].map(([k, t]) => option(k, t, data.tone))}</select></label>
  ${flags.map(([k, t]) => h`<label class="consent"><input type="checkbox" id="writing-${k}" ${data[k] ? 'checked' : ''}>${t}</label>`)}
  <label>补充偏好（可选）<textarea id="writing-note" maxlength="200" rows="3" placeholder="例如，例会简报优先列出需要决定的事项">${data.note}</textarea></label>
  <small>只填写表达习惯。请勿填写姓名、内部材料和业务数字。清除仅影响以后的任务，已确认任务保留当时的偏好。</small>
  <div class="actions end">${btn('resetWriting', '清除偏好', null, 'bare')}${btn('saveWriting', '保存偏好', 'check', 'primary')}</div>`,
  );
  const save = async (clear) => {
    const prefs = { version: data.version };
    if (!clear) {
      for (const [k] of flags) prefs[k] = $('#writing-' + k).checked;
      prefs.tone = $('#writing-tone').value;
      prefs.note = $('#writing-note').value.trim();
    }
    await api(path, 'PUT', prefs);
    modal.close();
    toast(clear ? '个人写作偏好已清除' : '已保存，下次用本机 Qwen 或五角色协作建报时可选用');
  };
  for (const [action, clear] of [
    ['saveWriting', false],
    ['resetWriting', true],
  ]) {
    const button = $(`[data-action="${action}"]`, modal);
    button.onclick = async (e) => {
      e.stopPropagation();
      if (clear && !confirm('清除已保存的写作偏好？已有任务不会改变。')) return;
      button.disabled = true;
      try {
        await save(clear);
      } catch (err) {
        const alert = $('#dialog-error', modal);
        if (alert) {
          alert.hidden = false;
          alert.textContent = err.message;
        }
      } finally {
        button.disabled = false;
      }
    };
  }
}
export function preferenceNote(lines, starting) {
  if (!lines?.length) return '';
  return h`<section class="panel"><strong>${starting ? '可选用个人写作偏好' : '本次已确认的写作偏好'}</strong><ul>${lines.map((s) => h`<li>${s}</li>`)}</ul>
  ${starting ? h`<label class="consent"><input id="use-writing" type="checkbox">本次发送并用于规划、撰写与审核</label>` : ''}</section>`;
}
