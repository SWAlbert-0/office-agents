import {
  $,
  h,
  api,
  toast,
  icon,
  page,
  modal,
  dialog,
  title,
  btn,
  heading,
  action,
  time,
  state,
  option,
  problem,
} from './ui.js';
import { session, signedIn, leaveSession } from './session.js';

const person = (m) => `${m.name} · ${m.login}`;
const password = (name = 'password', label = '密码', creating = false) =>
  h`<label>${label}<input required type="password" name="${name}" minlength="${creating ? 10 : 1}" maxlength="128" autocomplete="${creating ? 'new-password' : 'current-password'}" placeholder="${creating ? '10 至 128 个字符' : '输入密码'}"></label>`;
export function signIn(mode = session.setup ? 'bootstrap' : 'login') {
  const create = mode === 'bootstrap',
    joining = mode === 'join',
    register = create || joining;
  const label = create ? '创建团队空间' : joining ? '加入团队' : '登录工作空间';
  document.title = label + ' · 协作笺';
  const brand = $('.logo').cloneNode(true);
  brand.removeAttribute('href');
  document.body.innerHTML = h`<main class="gate"><div class="gate-intro">
  <div id="brand"></div><h1>把报告交给下一位<br>核对的人。</h1>
  <div class="routing-slip"><div class="row"><b>报告送审单</b><small>流程示例</small></div>
  <h3>窗口服务季度复盘</h3><p>请核对回访期限和执行依据。</p>
  <div class="slip-track"><span>作者送审</span>${icon('arrow')}<span>指定人复核</span>${icon('arrow')}<span>确认定稿</span></div>
  <div class="slip-margin">退回时保留意见与送审版本</div></div></div>
  <form id="signin"><small>协作笺　/　本机团队空间</small><h2>${label}</h2>
  <p>${create ? '首个账号将成为管理员。原单机库独立保留。' : joining ? '使用管理员单独提供的一次性邀请码。' : '登录后查看你的报告、退回意见和待审核事项。'}</p>
  ${create ? h`<label>空间名称<input name="space" required maxlength="32" placeholder="例如，运营中心"></label>` : ''}
  ${joining ? h`<label>邀请码<input name="code" required autocomplete="off" maxlength="160" spellcheck="false"></label>` : ''}
  ${register ? h`<label>显示名称<input name="name" required maxlength="32" autocomplete="name"></label>` : ''}
  <label>账号<input required name="login" autocomplete="username" autocapitalize="none" maxlength="32" minlength="3" spellcheck="false" placeholder="${register ? '3 至 32 位字母、数字、点、下划线或短横线' : '输入账号'}"></label>
  ${password('password', register ? '设置密码' : '密码', register)}<div class="gate-error" role="alert"></div>
  <button class="primary" type="submit">${label}${icon('arrow')}</button>
  ${create ? '' : h`<button class="bare" id="switch-mode" type="button">${joining ? '已有账号，返回登录' : '使用邀请码加入团队'}</button>`}</form></main>`;
  $('#brand').append(brand);
  if (!create) $('#switch-mode').onclick = () => signIn(joining ? 'login' : 'join');
  $('#signin').onsubmit = async (e) => {
    e.preventDefault();
    const form = e.target;
    if (form.dataset.sending) return;
    const body = Object.fromEntries(new FormData(form));
    form.dataset.sending = '1';
    form.inert = true;
    try {
      await api(mode, 'POST', body);
      form.reset();
      signedIn();
    } catch (error) {
      $('.gate-error', form).textContent = error.message;
      form.inert = false;
      delete form.dataset.sending;
    }
  };
}

export function accountRail() {
  const me = session.user;
  $('nav a[href="#review"]').innerHTML = h`${icon('check')}我的待办<span id="review-count"></span>`;
  $('.local').outerHTML =
    h`<a href="#members" class="local team-id" title="成员与账号"><span>${me.name.slice(0, 1)}</span><div><strong>${me.name}</strong><small>${session.space}</small></div>${icon('right')}</a><button data-action="logout">${icon('device')}退出登录</button>`;
  $('#search').insertAdjacentHTML(
    'afterend',
    h`<a href="#members" class="account-link" title="成员与账号">${me.name.slice(0, 1)}</a>`,
  );
}
export async function membersPage() {
  const data = await api('members');
  if (location.hash !== '#members') return;
  const me = session.user;
  page.innerHTML = h`${title(session.space, `当前账号 ${person(me)}`, h`${btn('changePassword', '修改密码')}${btn('logout', '退出登录')}${me.admin ? btn('invite', '邀请成员', 'plus', 'primary') : ''}`)}
  <div class="team-layout"><section class="panel">${heading('空间成员', h`<small>${data.members.filter((m) => m.active).length} 人在用</small>`)}
  ${data.members.map((m) => h`<div class="member-row"><span class="initial">${m.name.slice(0, 1)}</span><div><strong>${m.name}${m.id === me.id ? '（你）' : ''}</strong><small>账号 ${m.login} · ${m.admin ? '空间管理员' : m.active ? '空间成员' : '已停用'}</small></div>${m.active && m.id !== me.id ? btn('chooseGrant', '授权报告', 'files', 'compact', m.id) : ''}${me.admin && !m.admin ? btn(m.active ? 'disableUser' : 'enableUser', m.active ? '停用' : '启用', null, 'bare compact', m.id) : ''}</div>`)}</section>
  <aside><section class="panel">${heading('共享范围', icon('files'))}<h3>成员各自保管原始资料</h3><p>管理员管理账号与邀请。原始数据、文档库和任务记录只对本人开放。</p><h3>作者决定谁能编辑和审核</h3><p>打开草稿，在「协作」中授权编辑。提交审核时，另选一位未参与编辑的成员核对当前版本。</p></section>
  ${me.admin ? h`<section class="panel">${heading('待使用邀请', icon('clock'))}${data.invites.length ? data.invites.map((i) => h`<div class="member-row"><small>${time(i.expires * 1000)} 前有效</small>${btn('cancelInvite', '撤销', null, 'compact', i.id)}</div>`) : h`<p>暂无有效邀请。每个邀请码仅供一名成员使用。</p>`}</section>` : ''}</aside></div>`;
}
const setActive = async (id, active) => {
  const { members } = await api('members');
  const m = members.find((m) => m.id === id);
  if (
    !m ||
    !confirm(
      `${active ? '启用' : '停用'} ${person(m)}？${active ? '原有授权将恢复。' : '登录会话将失效。已提交的资料和操作记录会保留。'}`,
    )
  )
    return;
  await api('members/' + id, 'PUT', { active });
  await membersPage();
};
const editScope =
  '协作者可编辑草稿、查看和导出所有版本，能看到批注、操作记录和完整备选摘录。原始资料和智能体任务仍仅作者可见。';
export const teamActions = {
  chooseGrant: async (id) => {
    const { members } = await api('members');
    const member = members.find((m) => m.id === id && m.active);
    if (!member || location.hash !== '#members') return;
    const docs = state.reports.filter((d) => d.role === 'owner' && d.status === 'draft');
    dialog(
      '授权报告',
      h`<h3>${person(member)}</h3><p>${editScope}</p>${docs.length ? h`<label>我创建的草稿<select id="grant-doc">${option('', '选择一份报告…')}${docs.map((d) => option(d.id, `${d.title} · v${d.version}`))}</select></label>${btn('grantDoc', '授权编辑', 'plus', 'primary', id)}` : h`<p>你还没有可以授权的草稿。</p>${action('#new', '新建报告', 'plus', 'primary')}`}`,
    );
  },
  grantDoc: async (id) => {
    const doc = state.reports.find((r) => r.id === $('#grant-doc').value);
    if (!doc) throw Error('请选择一份草稿。');
    await api(`reports/${doc.id}/editors`, 'PUT', { version: doc.version, member: id, allow: true });
    modal.close();
    toast('已授权编辑，可在报告的「协作」中查看和移除。');
  },
  logout: async () => {
    await api('logout', 'POST');
    leaveSession();
  },
  changePassword: () => {
    dialog(
      '修改密码',
      h`<form id="password-form">${password('current', '当前密码')}${password('password', '新密码', true)}<p>修改后，所有设备需重新登录。</p><button class="primary">更新并退出</button></form>`,
    );
    $('#password-form').onsubmit = async (e) => {
      e.preventDefault();
      try {
        await api('password', 'POST', Object.fromEntries(new FormData(e.target)));
        leaveSession();
      } catch (error) {
        problem(error);
      }
    };
  },
  invite: async () => {
    const data = await api('invites', 'POST');
    dialog(
      '邀请一名成员',
      h`<p>请通过安全渠道将邀请码单独交给对方。对方可在登录页选择「使用邀请码加入团队」，并自行设置密码。</p><label>一次性邀请码<input readonly id="invite-code" value="${data.code}"></label><p>仅显示一次，${time(data.expires * 1000)} 到期。不要截图或放入报告。</p><div class="actions end">${btn('close', '完成')}${btn('copyInvite', '复制邀请码', 'copy', 'primary')}</div>`,
    );
    modal.addEventListener(
      'close',
      () => {
        const code = $('#invite-code');
        if (code) code.value = '';
      },
      { once: true },
    );
    await membersPage();
  },
  copyInvite: async () => {
    await navigator.clipboard.writeText($('#invite-code').value);
    toast('已复制邀请码');
  },
  cancelInvite: async (id) => {
    await api('invites/' + id, 'DELETE');
    await membersPage();
  },
  disableUser: (id) => setActive(id, false),
  enableUser: (id) => setActive(id, true),
};
export const needsMe = (r) =>
  (r.role === 'reviewer' && r.status === 'review') || (r.role === 'owner' && r.result === 'return');
const groups = [
  ['mine', '待我处理', needsMe],
  ['sent', '我发出的', (r) => r.role === 'owner' && r.status === 'review'],
  ['shared', '协作编辑', (r) => r.role === 'editor' && r.status !== 'final'],
  ['done', '已定稿', (r) => r.status === 'final'],
];
export function inbox(filter = 'mine') {
  const rows = groups.find((g) => g[0] === filter) || groups[0];
  const all = state.reports.filter(rows[2]);
  page.innerHTML = h`${title('我的待办', '按报告版本处理审核和修改。', btn('refresh', '刷新', 'clock'))}
  <section class="panel inbox"><div class="tray-tabs">${groups.map(([k, name, accept]) => h`<a href="#review/${k}" class="${rows[0] === k ? 'selected' : ''}">${name}<b>${state.reports.filter(accept).length}</b></a>`)}</div>
  ${
    all.length
      ? all.map((r) => {
          const returned = r.result === 'return',
            signed = r.status === 'final',
            mine = r.role === 'reviewer',
            editing = r.role === 'editor';
          const caption = signed
            ? '已定稿'
            : returned
              ? '退回修改'
              : r.status === 'review'
                ? mine
                  ? '待你审核'
                  : '等待审核'
                : '编辑中';
          const task = signed
            ? '查看定稿'
            : editing && !r.status.includes('review')
              ? '协作编辑'
              : returned && !editing
                ? '修改报告'
                : mine
                  ? '开始审核'
                  : '查看报告';
          return h`<article class="tray-item"><div class="tray-state ${returned ? 'returned' : ''}">${icon(signed ? 'ok' : returned ? 'edit' : 'check')}${caption}<small>v${r.version}</small></div><div><a href="#edit/${r.id}"><h3>${r.title}</h3></a><small>${r.department}　·　${time(r.updated)}</small><div class="handoff">${r.author}${r.reviewer_name ? h`${icon('arrow')}${r.reviewer_name}` : ''}</div>${r.reply || r.request ? h`<p>${r.reply ? '审核意见' : '送审说明'}　${r.reply || r.request}</p>` : ''}</div>${action('#edit/' + r.id, task, 'right', needsMe(r) ? 'primary' : '')}</article>`;
        })
      : h`<div class="empty">${icon('check')}<strong>这里暂时没有报告</strong><p>${rows[0] === 'mine' ? '需要你审核或修改的报告会出现在这里。' : '可切换分类，或打开报告中心。'}</p>${action('#reports', '报告中心', 'files', 'compact')}</div>`
  }</section>`;
}
const verbs = {
  create: '创建草稿',
  save: '保存修改',
  reopen: '新建修订',
  grant: '授权编辑',
  revoke: '移除编辑权限',
  submit: '提交审核',
  return: '退回修改',
  withdraw: '撤回送审',
  approve: '通过并定稿',
};
function activityText(v) {
  const n = v.version;
  if (v.action === 'approve') return `通过 v${n - 1}，原样生成定稿 v${n}`;
  if (v.action === 'return' || v.action === 'withdraw')
    return `${v.action === 'return' ? '退回' : '撤回'} v${n - 1}，生成草稿 v${n}`;
  return `${verbs[v.action]} · v${n}`;
}
export const historyList = (team) => {
  let count = team.activity.filter((v) => v.action === 'submit').length;
  return h`<ol class="team-log">${team.activity.map((v) => {
    const batch = count;
    if (v.action === 'submit') count--;
    return h`<li><small>${['submit', 'return', 'approve', 'withdraw'].includes(v.action) ? `第 ${batch} 轮审核　·　` : ''}${time(v.stamp)}</small><div><strong>${activityText(v)}</strong></div><small>${v.name} (${v.login})${v.target ? ` → ${v.target} (${v.target_login})` : ''}</small>${v.note ? h`<p>${v.note}</p>` : ''}</li>`;
  })}</ol>`;
};
function changes(doc) {
  const c = doc.team.changes;
  if (!c) return '';
  return h`<div class="recheck"><strong>自退回 v${c.version} 后的改动</strong><p>上次意见　${c.reply}</p>${c.title_changed ? h`<small>报告标题已修改</small>` : ''}${c.layout_changed ? h`<small>摘要、版式或分析依据已修改，请查看分页预览。</small>` : ''}${c.removed ? h`<small>移除了 ${c.removed} 节</small>` : ''}${c.keys.map((key) => btn('jump', '定位 · ' + doc.blocks.find((b) => b.key === key).heading, 'right', 'compact', key))}${!c.keys.length && !c.title_changed && !c.layout_changed && !c.removed ? h`<p>未发现标题、章节、正文或引用变化。</p>` : ''}</div>`;
}
export function reviewPanel(doc) {
  const t = doc.team;
  if (!t) return '';
  const returning = t.result === 'return';
  return h`<section class="review-slip ${returning ? 'returned' : ''}"><strong>${returning ? '退回修改' : doc.status === 'review' ? `送审单 · v${doc.version}` : doc.status === 'final' ? `已通过 · 送审版 v${t.submitted}` : t.role === 'editor' ? '协作编辑' : '草稿仅向协作者开放'}</strong>
  <p>作者　${t.author} · ${t.author_login}</p>${t.reviewer_name ? h`<p>审核　${t.reviewer_name} · ${t.reviewer_login}</p>` : ''}
  ${t.request ? h`<p>送审说明　${t.request}</p>` : ''}${t.reply ? h`<p><b>审核意见</b>　${t.reply}</p>` : ''}
  ${changes(doc)}
  ${t.role === 'reviewer' && (Object.keys(doc.evidence).length || doc.citations) ? btn('tab', '核对统计与引用', 'search', 'compact', 'basis') : ''}
  ${t.role === 'owner' && doc.status === 'draft' ? btn('sendReview', returning ? '再次送审' : '指定审核人', 'check', 'compact') : ''}
  ${t.role === 'owner' && doc.status === 'review' ? btn('decide', '撤回送审', null, 'compact', 'withdraw') : ''}
  ${t.activity ? btn('activity', '操作记录', 'clock', 'compact bare') : ''}</section>`;
}
const note = (label, placeholder) =>
  h`<label>${label}<textarea rows="4" id="review-note" maxlength="600" placeholder="${placeholder}"></textarea></label>`;
export async function peopleDialog(doc, grant) {
  const t = doc.team;
  const { members } = await api('members');
  if (location.hash.split('/')[1] !== doc.id) return;
  const blocked = new Set([t.owner, ...t.editors.map((m) => m.id), ...(grant ? [] : t.contributors)]);
  const people = members.filter((m) => m.active && !blocked.has(m.id));
  const preset = !grant && doc.scheduled_review;
  const preferred = preset && people.find((m) => m.id === preset.id);
  const excluded = members.filter((m) => m.active && m.id !== t.owner && blocked.has(m.id));
  const choices = people.length
    ? h`<label>${grant ? '添加协作者' : '指定审核人'}<select id="team-person">${option('', '选择成员…')}${people.map((m) => option(m.id, person(m), preferred?.id))}</select></label>`
    : h`<p class="warning">${grant ? '暂无可新增成员。' : '没有符合条件的审核人。当前协作者及保存过修改的成员不能审核。'}${action('#members', '查看成员', 'right', 'bare compact')}</p>`;
  if (grant) {
    dialog(
      '协作权限',
      h`<h3>${doc.title}</h3><p>${editScope}</p>${t.editors.map((m) => h`<div class="member-row"><strong>${person(m)}</strong>${btn('revokeEditor', '移除', null, 'compact', m.id)}</div>`)}${t.editable ? h`${choices}${people.length ? btn('grantEditor', '授权编辑', 'plus', 'primary') : ''}` : h`<p>新建或恢复草稿后可添加协作者。</p>`}`,
    );
    return;
  }
  dialog(
    '提交审核',
    h`<h3>${doc.title}</h3><div class="cycle-review-hint"><strong>草稿 v${doc.version} → 送审锁定 v${doc.version + 1}</strong>${preferred ? h`<small>已按起草时的预设填入审核人和说明，可在下方修改。</small>` : ''}</div>
    <p>审核人可查看和下载这一版正文、统计表、图表分组和实际引用的摘录及出处。</p><small>未引用摘录、批注、原始资料和其他版本不共享。</small>
    ${preset && !preferred ? h`<p class="warning">原定审核人已停用或参与过编辑，请重新选择独立审核人。</p>` : ''}${choices}${excluded.length ? h`<small>已排除协作者或曾保存修改的成员　${excluded.map(person).join('、')}</small>` : ''}${people.length ? h`${note('送审说明（选填）', '希望对方重点核对哪些结论？')}<div class="actions end">${btn('close', '取消')}${btn('confirmSubmit', '锁定并送审', 'check', 'primary')}</div>` : ''}`,
  );
  if (preferred) {
    const input = $('#review-note');
    input.value = preset.note;
    $('#team-person').onchange = (event) => {
      if (event.target.value !== preferred.id && input.value === preset.note) input.value = '';
      else if (event.target.value === preferred.id && !input.value) input.value = preset.note;
    };
  }
}
export function decisionDialog(doc, kind) {
  dialog(
    verbs[kind],
    h`<h3>${doc.title} · v${doc.version}</h3><p>${kind === 'approve' ? '将原样锁定送审内容并生成定稿。此决定和意见将写入操作记录。' : kind === 'return' ? '作者会收到修改意见。本轮结束后，你将无法继续读取这份草稿。' : '撤回后恢复草稿，本次审核授权同时结束。'}</p>${note(kind === 'return' ? '修改意见（必填）' : '意见（选填）', kind === 'return' ? '请写明章节、问题和修改建议' : '填写本次处理说明')}<div class="actions end">${btn('close', '取消')}${btn('confirmDecision', verbs[kind], 'check', 'primary', kind)}</div>`,
  );
  $('#review-note').focus();
}
