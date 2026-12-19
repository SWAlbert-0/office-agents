import { $, all, api, dialog, h, icon, modal, option, period, problem, table, toast } from './ui.js';
import { pickReferences } from './knowledge.js';
import { localFetch } from './session.js';

export const editions = { operations: '运营分析', delivery: '项目进度', office: '行政简报' };
export const labels = {
  none: '不插图',
  period: '本期数据',
  history: '近六期趋势',
  department: '部门对照',
  category: '业务类别',
  name: '项目名称',
};
export function designName(layout) {
  if (!layout) return '基础版式';
  return `${editions[layout.edition]} · ${Object.values(layout.views).filter((v) => v.chart !== 'none').length} 幅图 · ${layout.breaks.length} 处指定分页`;
}
export function examples() {
  return h`<section class="proof-examples"><div><h2>从完整报告开始</h2><p>用模拟台账创建个人草稿，可逐项核对数据、调整排版和下载成品。</p></div><div class="proof-shelf">${[
    ['operations', '运营月报', '窗口办理量为何回落', '六期趋势 · 业务类别对照'],
    ['delivery', '项目进度', '验收与延期处置', '项目状态 · 分组交叉表'],
    ['office', '行政季报', '排班与回访质量', '人日缺口 · 有效样本'],
  ].map(
    ([key, name, subject, detail]) =>
      h`<button data-action="createExample" data-id="${key}"><span class="proof-cover ${key}">${name}</span><span><strong>${subject}</strong><small>${detail}</small><span class="proof-open">创建样例草稿 ${icon('right')}</span></span></button>`,
  )}</div></section><h2>按大纲新建</h2>`;
}
const check = (id, label, on) =>
  h`<label class="proof-check"><input type="checkbox" id="${id}" ${on ? 'checked' : ''}>${label}</label>`;
const def = (key, catalog) => ({
  chart: key !== 'projects' && catalog[key].history ? 'history' : 'period',
  placement: 'before',
  detail: 'none',
  analyze: false,
});
const newDesign = (doc, catalog) => ({
  edition: doc.evidence.projects ? 'delivery' : doc.evidence.attendance ? 'office' : 'operations',
  cover: true,
  toc: true,
  numbered: true,
  summary: '',
  breaks: [],
  views: Object.fromEntries(Object.keys(catalog).map((k) => [k, def(k, catalog)])),
});

// Saved and unsaved proofs share the export renderer and the session's access checks.
export async function requestProof({ id, version }, edit, signal) {
  const res = await localFetch(`/api/reports/${id}/proof?version=${version}`, {
    method: 'POST',
    signal,
    ...(edit ? { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(edit) } : {}),
  });
  if (!res.ok) {
    const error = await res.json().catch(() => null);
    throw Object.assign(Error(typeof error?.detail === 'string' ? error.detail : '暂时无法预览，请重试。'), {
      status: res.status,
    });
  }
  const pages = Number(res.headers.get('X-Report-Pages'));
  const starts = JSON.parse(res.headers.get('X-Report-Starts') || '[]');
  if (!Number.isSafeInteger(pages) || pages < 1 || !Array.isArray(starts) ||
      !res.headers.get('Content-Type')?.startsWith('application/pdf'))
    throw Error('未收到有效的 PDF 分页信息，请重试。');
  return { blob: await res.blob(), pages, starts };
}
export const proofFrame = (pdf, page) =>
  h`<iframe src="${pdf}#page=${page}&view=FitH&toolbar=0&navpanes=0" title="报告 PDF 分页预览"></iframe>`;

// The dialog owns a working copy. Rendering a proof never creates a revision.
export async function design(doc, edit, apply, initialKey) {
  const changeable = Boolean(apply);
  const route = location.hash;
  const catalog = changeable ? await api(`reports/${doc.id}/figures?version=${doc.version}`) : {};
  if (route !== location.hash) return;
  const layout = structuredClone(doc.layout || newDesign(doc, catalog));
  const blocks = [...doc.blocks];
  if (changeable)
    for (const key of Object.keys(catalog)) layout.views[key] ??= { ...def(key, catalog), chart: 'none' };
  let focus = initialKey || blocks[0].key,
    starts = [],
    pages = 0,
    pdf = '',
    request = 0,
    touched = false;
  const cleanup = () => {
    request++;
    if (pdf) URL.revokeObjectURL(pdf);
    pdf = '';
  };
  const changed = () => {
    request++;
    touched = true;
    $('#proof-state').textContent = '设置已改动，请刷新预览';
    $('#proof-frame').classList.add('outdated');
    $('#proof-pdf').hidden = true;
    $('#proof-page').replaceChildren();
    $('#proof-position').textContent = '待刷新';
    starts = [];
    drawList();
  };
  const viewAt = (key) => layout.views[key];
  function showPage(page) {
    if (!pdf || !page) return;
    $('#proof-frame').innerHTML = proofFrame(pdf, page);
    $('#proof-page').value = page;
    $('#proof-position').textContent = `第 ${page} / ${pages} 页`;
  }
  async function preview() {
    const turn = ++request;
    const status = $('#proof-state');
    status.textContent = '正在计算分页…';
    $('#dialog-error').hidden = true;
    const data = edit
      ? {
          ...edit,
          blocks: blocks.map((b) => edit.blocks.find((c) => c.key === b.key)),
          ...(changeable ? { layout } : {}),
        }
      : null;
    try {
      const proof = await requestProof(doc, data);
      if (turn !== request || !status.isConnected || !modal.open) return;
      if (pdf) URL.revokeObjectURL(pdf);
      pdf = URL.createObjectURL(proof.blob);
      ({ pages, starts } = proof);
      status.textContent = `A4　共 ${pages} 页`;
      $('#proof-frame').classList.remove('outdated');
      $('#proof-page').innerHTML = Array.from({ length: pages }, (_, i) =>
        option(i + 1, `第 ${i + 1} 页`),
      ).join('');
      $('#proof-pdf').hidden = false;
      drawList();
      showPage(starts[blocks.findIndex((b) => b.key === focus)] || 1);
    } catch (error) {
      if (turn === request && status.isConnected) {
        status.textContent = '预览未更新';
        problem(error);
      }
    }
  }
  function drawList() {
    $('#proof-list').innerHTML =
      h`${blocks.map((b, i) => h`<button data-proof="${b.key}" aria-pressed="${b.key === focus}"><small>${String(i + 1).padStart(2, '0')}</small><span>${b.heading}</span>${layout.breaks.includes(b.key) ? h`<small>另页</small>` : ''}<small>${starts[i] ? `P.${starts[i]}` : '—'}</small></button>`)}`;
  }
  function controls() {
    const key = focus,
      view = viewAt(key),
      i = blocks.findIndex((b) => b.key === key);
    if (!changeable) {
      const exhibit = edit ? null : doc.exhibits?.[key];
      $('#proof-tools').innerHTML =
        h`<h3>${blocks[i].heading}</h3>${Object.values(exhibit?.series || {}).map((s) => h`<strong>${s.title}</strong><dl class="proof-values">${s.points.map(([name, n]) => h`<dt>${name}</dt><dd>${n === null ? '缺数' : n + s.unit}</dd>`)}</dl><details><summary>完整数值表</summary>${s.rows ? table(s.headers, s.rows) : table(doc.evidence[key].headers, doc.evidence[key].table)}<small>${s.note}</small></details>`)}${Object.entries(exhibit?.analysis || {}).map(([k, v]) => h`<p><b>${k}</b>　${v}</p>`)}${exhibit?.context ? h`<p>${exhibit.context.name} · ${exhibit.context.locator}</p><p>${exhibit.context.text}</p>` : ''}`;
      return;
    }
    const modes = Object.keys(catalog[key] || {});
    const settings = view
      ? h`<div class="proof-pair"><label>图表<select id="proof-chart">${['none', ...modes].map((m) => option(m, labels[m], view.chart))}</select></label><label>插入位置<select id="proof-placement" ${view.chart === 'none' ? 'disabled' : ''}>${option('before', '章首', view.placement)}${option('after', '正文后', view.placement)}</select></label></div>
   <label>补充分组表<select id="proof-detail">${option('none', '不另加表格', view.detail)}${modes.filter((m) => m !== 'period' && m !== view.chart).map((m) => option(m, labels[m], view.detail))}</select></label>
   ${[view.chart, view.detail].some((m) => ['name', 'category', 'department'].includes(m)) ? h`<small class="proof-disclose">所选分组名称与统计值会向有权查看报告的成员展示，也会写入导出文件。</small>` : ''}
   ${check('proof-analyze', '列出事实、可能解释与待确认事项', view.analyze)}
   ${view.context ? h`<div class="proof-record"><b>相关记录</b><p>${view.context.quote}</p><button id="proof-remove" class="bare compact">移除材料</button></div>` : h`<button id="proof-context" class="compact">${icon('search')}从知识库选一段相关记录</button>`}
   ${[...new Set([view.chart, view.detail])]
     .filter((m) => m !== 'none')
     .map((m) => {
       const s = catalog[key][m];
       return h`<details><summary>核对数据 · ${s.title}</summary>${table(s.headers || doc.evidence[key].headers, s.rows || doc.evidence[key].table)}<small>${s.note || doc.evidence[key].note}</small></details>`;
     })}`
      : '';
    $('#proof-tools').innerHTML =
      h`<div class="row"><strong>${blocks[i].heading}</strong><div class="actions"><button class="compact" id="proof-up" aria-label="上移章节" ${i === 0 ? 'disabled' : ''}>${icon('up')}</button><button class="compact" id="proof-down" aria-label="下移章节" ${i === blocks.length - 1 ? 'disabled' : ''}>${icon('down')}</button></div></div>${check('proof-break', '本节另起一页', layout.breaks.includes(key))}${settings}`;
    for (const [id, delta] of [
      ['up', -1],
      ['down', 1],
    ])
      $(`#proof-${id}`).onclick = () => {
        blocks.splice(i + delta, 0, ...blocks.splice(i, 1));
        changed();
        controls();
      };
    $('#proof-break').onchange = (e) => {
      layout.breaks = layout.breaks.filter((k) => k !== key);
      if (e.target.checked) layout.breaks.push(key);
      changed();
    };
    if (!view) return;
    for (const k of ['chart', 'placement', 'detail', 'analyze'])
      $(`#proof-${k}`).onchange = (e) => {
        view[k] = k === 'analyze' ? e.target.checked : e.target.value;
        if (view.detail === view.chart) view.detail = 'none';
        changed();
        controls();
      };
    if (view.context)
      $('#proof-remove').onclick = () => {
        delete view.context;
        changed();
        controls();
      };
    else
      $('#proof-context').onclick = () => {
        modal.removeEventListener('close', closed);
        cleanup();
        const cancelPicker = () => {
          if (location.hash === route && !modal.open) mount();
        };
        modal.addEventListener('close', cancelPicker, { once: true });
        pickReferences(
          [],
          (selected) => {
            modal.removeEventListener('close', cancelPicker);
            if (location.hash !== route) return;
            if (selected.length === 1) {
              const chosen = selected[0];
              view.context = { id: chosen.id, quote: chosen.text };
              touched = true;
            }
            mount();
            if (selected.length > 1) problem(Error('每个数据章节只附一段材料，请重新选择一段。'));
          },
          doc.title + ' ' + blocks[i].heading,
        );
      };
  }
  function closed() {
    // The picker's queued close event may arrive after the proof dialog has reopened.
    if (modal.open && modal.classList.contains('proof-modal')) return;
    modal.removeEventListener('close', closed);
    cleanup();
  }
  function mount() {
    dialog(
      changeable ? '报告排版' : '分页预览',
      h`<div class="proof-mobile"><button class="compact" id="proof-config" aria-pressed="true">${changeable ? '设置' : '核对数据'}</button><button class="compact" aria-pressed="false" id="proof-paper">校样</button><small id="proof-position"></small></div><div class="proof-body"><div class="proof-left">
   <small>${doc.department}　/　${period(doc.period)}　·　v${doc.version}</small>
   ${
     changeable
       ? h`<div class="proof-choice">${Object.entries(editions).map(([k, name]) => h`<button data-edition="${k}" class="${k}" aria-pressed="${layout.edition === k}">${name}</button>`)}</div><div class="proof-ticks">${check('proof-cover', '封面', layout.cover)}${check('proof-toc', '目录', layout.toc)}${check('proof-numbered', '章节编号', layout.numbered)}</div>
    <label>摘要<textarea id="proof-summary" rows="3" maxlength="800" placeholder="结论、需要决定的事项和下一步">${layout.summary}</textarea></label>`
       : h`<h3>${doc.title}</h3><p>${designName(layout)}</p>`
   }
   <h3>章节与页码</h3><div id="proof-list"></div><div id="proof-tools"></div>
   ${changeable ? h`<small>可能解释需人工核实。移除分组不会改写摘要或正文，请检查是否仍提及相关名称和数字。</small>${doc.layout ? h`<button class="bare compact" id="proof-basic">恢复基础版式</button>` : ''}` : ''}</div>
   <div class="proof-right"><div class="proof-nav"><strong id="proof-state" aria-live="polite"></strong><select aria-label="跳转页码" id="proof-page"></select><button class="compact" id="proof-pdf" hidden>打开 PDF ${icon('link')}</button></div><div id="proof-frame"></div></div></div>
   <div class="proof-footer"><small>预览使用 PDF 实际分页，Word 页码以客户端为准。</small><div class="actions">${changeable ? h`<button id="proof-refresh">刷新预览</button><button id="proof-apply" class="primary">应用到草稿</button>` : h`<button data-action="close">返回报告</button>`}</div></div>`,
      true,
    );
    modal.classList.add('proof-modal');
    modal.addEventListener('close', closed);
    const switchPane = (paper) => {
      $('.proof-body').classList.toggle('show-pdf', paper);
      $('#proof-paper').setAttribute('aria-pressed', String(paper));
      $('#proof-config').setAttribute('aria-pressed', String(!paper));
      modal.scrollTop = 0;
      if (paper && !starts.length) preview();
    };
    $('#proof-paper').onclick = () => switchPane(true);
    $('#proof-config').onclick = () => switchPane(false);
    $('#proof-page').onchange = (e) => showPage(Number(e.target.value));
    $('#proof-pdf').onclick = () => window.open(pdf, '_blank', 'noopener');
    $('#proof-list').onclick = (e) => {
      const b = e.target.closest('[data-proof]');
      if (!b) return;
      focus = b.dataset.proof;
      drawList();
      controls();
      showPage(starts[blocks.findIndex((v) => v.key === focus)]);
    };
    if (changeable) {
      for (const b of all('[data-edition]'))
        b.onclick = () => {
          layout.edition = b.dataset.edition;
          for (const item of all('[data-edition]')) item.setAttribute('aria-pressed', String(item === b));
          changed();
        };
      for (const k of ['cover', 'toc', 'numbered'])
        $(`#proof-${k}`).onchange = (e) => {
          layout[k] = e.target.checked;
          changed();
        };
      $('#proof-summary').oninput = (e) => {
        layout.summary = e.target.value;
        changed();
      };
      $('#proof-refresh').onclick = preview;
      $('#proof-apply').onclick = () => {
        modal.close();
        if (touched || !doc.layout) {
          apply(layout, blocks);
          toast('排版已应用，请保存版本。');
        }
      };
      if ($('#proof-basic'))
        $('#proof-basic').onclick = () => {
          if (confirm('清除本版摘要、图表和补充材料？之前保存的版本仍可查看。')) {
            modal.close();
            apply(null, blocks);
          }
        };
    }
    drawList();
    controls();
    preview();
  }
  mount();
}
