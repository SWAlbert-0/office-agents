// The persisted format is the same restricted Markdown used by Word/PDF export.
// HTML is never stored or pasted. Each text run points into its Markdown source.
import { $, all, h, btn, toast, dialog, modal, problem } from './ui.js';

const editors = new Map();
const editable = () => editors.get($('.doc-block.selected')?.dataset.key);
const commands = ['undo', 'redo', 'bold', 'subtitle', 'bullet', 'number', 'insertTable'];
import { cells } from './markdown.js';
const chars = (text) => Array.from(text).length;
const codeUnit = (text, index) => Array.from(text).slice(0, index).join('').length;
const tag = (name, parent) => parent.appendChild(document.createElement(name));

function inline(parent, value) {
  let cursor = 0;
  for (const m of value.matchAll(/\*\*([^*\n]+)\*\*/g)) {
    parent.append(value.slice(cursor, m.index));
    tag('strong', parent).textContent = m[1];
    cursor = m.index + m[0].length;
  }
  parent.append(value.slice(cursor));
  if (!value) tag('br', parent);
}
function paint(root, text) {
  const fragment = document.createDocumentFragment(),
    lines = text.split('\n');
  let list;
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i],
      item = line.match(/^([-*+]|\d+[.)、])\s+(.*)$/),
      heading = line.match(/^(#{2,6})\s+(.*)$/);
    if (item) {
      const type = /^\d/.test(item[1]) ? 'ol' : 'ul';
      if (list?.localName !== type) list = tag(type, fragment);
      const li = tag('li', list);
      li.dataset.marker = item[1];
      inline(li, item[2]);
      continue;
    }
    list = null;
    if (line.includes('|') && lines[i + 1]?.includes('|')) {
      const head = cells(line),
        sep = cells(lines[i + 1]);
      if (head.length && head.length === sep.length && sep.every((c) => /^:?-+:?$/.test(c))) {
        const wrap = tag('div', fragment);
        wrap.className = 'table-wrap manual';
        wrap.contentEditable = 'false';
        const table = tag('table', wrap);
        table.setAttribute('aria-label', '手写表格');
        const rows = [head];
        i++;
        while (lines[i + 1]?.includes('|') && cells(lines[i + 1]).length === head.length)
          rows.push(cells(lines[++i]));
        rows.forEach((row, r) => {
          const tr = table.insertRow();
          row.forEach((value, c) => {
            const cell = tag(r ? 'td' : 'th', tr);
            cell.contentEditable = 'true';
            cell.tabIndex = 0;
            cell.setAttribute('aria-label', `手写表格第 ${r + 1} 行第 ${c + 1} 列`);
            if (!r) cell.dataset.align = sep[c];
            inline(cell, value);
          });
        });
        continue;
      }
    }
    inline(tag(heading ? 'h' + heading[1].length : 'p', fragment), heading ? heading[2] : line);
  }
  root.replaceChildren(fragment);
  for (const wrap of all('.manual', root)) {
    for (const p of [wrap.previousElementSibling, wrap.nextElementSibling]) {
      if (p?.localName === 'p' && !p.textContent) p.classList.add('table-gap');
    }
  }
  if (root.lastElementChild?.classList.contains('manual')) inline(tag('p', root), '');
  root.classList.toggle('blank', !text);
}

// A single pass handles both saving and mapping a DOM selection. Only recognized
// text styles, single-level lists and rectangular editable tables can be emitted.
function read(root) {
  let text = '';
  const runs = [];
  function walk(el, cell = false, bold = false) {
    if (el.nodeType === Node.TEXT_NODE) {
      const value = el.data.replaceAll('\u00a0', ' ');
      const encoded = cell
        ? value
            .replaceAll('\\', '\\\\')
            .replaceAll('|', '\\|')
            .replace(/[\r\n]/g, ' ')
        : value;
      if (encoded === value && value)
        runs.push({ node: el, start: text.length, end: text.length + value.length });
      text += encoded;
      return;
    }
    if (el.nodeName === 'BR') {
      if (el.nextSibling) text += cell ? ' ' : '\n';
      return;
    }
    const strong =
      !bold &&
      (/^(B|STRONG)$/.test(el.nodeName) || Number(el.style?.fontWeight) >= 600) &&
      el.textContent;
    if (strong) text += '**';
    for (const child of el.childNodes) {
      if (child.previousSibling && ['DIV', 'P', 'LI'].includes(child.nodeName))
        text += cell ? ' ' : '\n';
      walk(child, cell, bold || Boolean(strong));
    }
    if (strong) text += '**';
  }
  let lines = 0;
  function newline() {
    if (lines++) text += '\n';
  }
  for (const el of root.childNodes) {
    if (el.nodeType === Node.TEXT_NODE && !el.data) continue;
    if (el.classList?.contains('manual')) {
      if (text && !text.endsWith('\n')) newline();
      const rows = Array.from($('table', el).rows);
      rows.forEach((row, i) => {
        newline();
        text += '| ';
        Array.from(row.cells).forEach((cell, c) => {
          if (c) text += ' | ';
          walk(cell, true);
        });
        text += ' |';
        if (!i) {
          newline();
          text += '| ' + Array.from(row.cells, (x) => x.dataset.align || '---').join(' | ') + ' |';
        }
      });
      if (el.nextSibling?.textContent) newline();
    } else if (['UL', 'OL'].includes(el.nodeName)) {
      Array.from(el.children).forEach((li, i) => {
        newline();
        text += el.nodeName === 'OL' ? `${i + 1}. ` : '- ';
        walk(li);
      });
    } else {
      // After Ctrl+A then typing, Chrome can leave inline siblings at the root.
      const blockNode = (node) => /^(P|DIV|UL|OL|H[2-6])$/.test(node?.nodeName);
      if (!lines || blockNode(el) || blockNode(el.previousSibling)) newline();
      if (/^H[2-6]$/.test(el.nodeName)) text += '#'.repeat(Number(el.nodeName[1])) + ' ';
      walk(el);
    }
  }
  const leading = text.length - text.trimStart().length;
  for (const run of runs) {
    run.start -= leading;
    run.end -= leading;
  }
  return { text: text.trim(), runs };
}
function mapped(root, source) {
  const result = read(root);
  if (result.text === source) return result.runs;
  // Legacy reports may use other list markers or spacing. Never guess between duplicate quotes.
  const src = source.split('\n'),
    dst = result.text.split('\n');
  if (src.length !== dst.length) return [];
  return result.runs.flatMap((run) => {
    const n = result.text.slice(0, run.start).split('\n').length - 1;
    const prefix = src.slice(0, n).reduce((sum, line) => sum + line.length + 1, 0);
    const lineStart = result.text.lastIndexOf('\n', run.start - 1) + 1;
    const value = run.node.data;
    const pos = src[n].indexOf(value);
    if (src[n] !== dst[n] && (pos === -1 || src[n].lastIndexOf(value) !== pos)) return [];
    const start = prefix + (src[n] === dst[n] ? run.start - lineStart : pos);
    return [{ node: run.node, start, end: start + value.length }];
  });
}
function locate(editor, anchor, runs) {
  if (!anchor) return null;
  const { root, block } = editor,
    start = codeUnit(block.text, anchor.start),
    end = start + anchor.quote.length;
  if (block.text.slice(start, end) !== anchor.quote) return null;
  const nodes = runs || mapped(root, block.text);
  const first = nodes.find((r) => r.start <= start && r.end > start);
  const last = nodes.find((r) => r.start < end && r.end >= end);
  if (!first || !last) return null;
  const range = new Range();
  range.setStart(first.node, start - first.start);
  range.setEnd(last.node, end - last.start);
  return range.toString().replaceAll('\u00a0', ' ') === anchor.quote ? range : null;
}
function choose(range) {
  const selection = getSelection();
  selection.removeAllRanges();
  selection.addRange(range);
}
function focusEnd(node) {
  node.focus({ preventScroll: true });
  const r = new Range();
  r.selectNodeContents(node);
  r.collapse(false);
  choose(r);
}
function anchorOf(editor, range) {
  const { block, root } = editor;
  if (!range || range.collapsed) return null;
  if (!root.contains(range.commonAncestorContainer)) return null;
  const quote = range.toString().replaceAll('\u00a0', ' ');
  if (!quote.trim()) return null;
  const runs = mapped(root, block.text);
  const first = runs.find(
    (r) =>
      range.intersectsNode(r.node) &&
      (r.node !== range.startContainer || range.startOffset < r.node.length),
  );
  if (first) {
    const start = first.start + (range.startContainer === first.node ? range.startOffset : 0);
    const anchor = { start: chars(block.text.slice(0, start)), quote };
    const match = start >= 0 && locate(editor, anchor, runs);
    if (match && range.intersectsNode(match.endContainer) && !/[\n\r]/.test(quote)) return anchor;
  }
  throw Error('请在同一段、同一种文字格式内选择连续文字，避开表格分隔符。');
}
export function selection() {
  const ed = editable(),
    sel = getSelection();
  if (!ed) return null;
  if (sel.rangeCount && !sel.isCollapsed) {
    const range = sel.getRangeAt(0);
    if (ed.root.contains(range.commonAncestorContainer)) return anchorOf(ed, range);
    if ($('#paper')?.contains(range.startContainer) || $('#paper')?.contains(range.endContainer))
      throw Error('请仅选择一个章节内可编辑的文字。');
  }
  if (ed.selectionError) throw ed.selectionError;
  return ed.anchor || null;
}
export function locateComment(key, anchor) {
  const ed = editors.get(key);
  if (!ed) return;
  const range = locate(ed, anchor);
  if (!range) throw Error('原文已变更，请对照批注中的引文。');
  ed.root.focus({ preventScroll: true });
  choose(range);
  range.startContainer.parentElement.scrollIntoView({ block: 'center' });
}
export function highlight() {
  if (!globalThis.CSS?.highlights) return;
  const ranges = [];
  for (const ed of editors.values()) {
    const open = ed.block.comments?.filter((c) => !c.resolved && c.anchor);
    if (!open?.length) continue;
    const runs = mapped(ed.root, ed.block.text);
    for (const c of open) {
      const range = locate(ed, c.anchor, runs);
      if (range) ranges.push(range);
    }
  }
  CSS.highlights.set('review-notes', new Highlight(...ranges));
}
// If the same words occur twice, searching the revised document for the old
// quote can move a note to the wrong occurrence. Only trust unchanged edges.
function shiftComments(block, text, edit) {
  const old = Array.from(block.text),
    next = Array.from(text);
  const limit = Math.min(old.length, next.length);
  let prefix = 0,
    suffix = 0;
  while (prefix < limit && old[prefix] === next[prefix]) prefix++;
  while (suffix < limit && old.at(-suffix - 1) === next.at(-suffix - 1)) suffix++;
  if (edit && edit.start <= prefix && old.length - edit.end <= suffix) {
    prefix = edit.start;
    suffix = old.length - edit.end;
  } else if (prefix + suffix > limit) {
    // Ambiguous deletion/insertion, e.g. removing one of two adjacent copies.
    [prefix, suffix] = [limit - suffix, limit - prefix];
  }
  for (const c of block.comments || []) {
    if (!c.anchor) continue;
    const a = c.anchor,
      finish = a.start + chars(a.quote);
    if (finish <= prefix) continue;
    if (a.start >= old.length - suffix) {
      a.start += next.length - old.length;
      continue;
    }
    c.detached = a.quote;
    c.anchor = null;
  }
}
function editRange(ed, e) {
  const range = e.getTargetRanges?.()[0];
  if (!range || range.startContainer !== range.endContainer) return null;
  const run = mapped(ed.root, ed.block.text).find((r) => r.node === range.startContainer);
  if (!run || run.start < 0) return null;
  const point = (offset) => chars(ed.block.text.slice(0, run.start + offset));
  return { start: point(range.startOffset), end: point(range.endOffset) };
}
function snapshot(block) {
  return { text: block.text, comments: structuredClone(block.comments || []) };
}
function update(ed, value, group = false) {
  const { root, block, edit } = ed;
  ed.edit = null;
  if (value === block.text) return;
  if (!group || !ed.group || performance.now() - ed.group > 600) {
    ed.past.push(snapshot(block));
    if (ed.past.length > 60) ed.past.shift();
  }
  ed.group = group ? performance.now() : 0;
  ed.future = [];
  ed.anchor = null;
  shiftComments(block, value, edit);
  block.text = value;
  root.classList.toggle('blank', !value);
  ed.onEdit();
  highlight();
  status(ed);
}
function undo(ed, reverse) {
  const from = reverse ? ed.future : ed.past,
    to = reverse ? ed.past : ed.future;
  if (!from.length) return;
  const next = from.pop();
  to.push(snapshot(ed.block));
  ed.group = 0;
  ed.anchor = null;
  // Text history adjusts anchoring only. Resolving or adding comments is independent of typing.
  const notes = ed.block.comments || [];
  shiftComments(ed.block, next.text);
  for (const note of notes) {
    const old = next.comments.find((c) => c.id === note.id);
    if (old) {
      note.anchor = old.anchor;
      note.detached = old.detached;
    }
  }
  ed.block.text = next.text;
  paint(ed.root, next.text);
  ed.onEdit();
  focusEnd(ed.root);
  highlight();
  status(ed);
}
function sync(ed, group = false) {
  for (const p of all('.table-gap', ed.root)) if (p.textContent) p.classList.remove('table-gap');
  update(ed, read(ed.root).text, group);
}
function status(ed) {
  if (ed !== editable()) return;
  const activeCell = ed.cell?.isConnected ? ed.cell : null;
  $('#cell-actions').hidden = !activeCell;
  const index = Array.from(editors.keys()).indexOf(ed.block.key) + 1;
  $('#compose-count').textContent = `第 ${index} 节 · ${chars(ed.block.text)} / 6000`;
  $('#compose-count').classList.toggle('unsaved', chars(ed.block.text) > 6000);
  for (const [name, stack] of [
    ['undo', ed.past],
    ['redo', ed.future],
  ])
    $(`[data-command="${name}"]`).disabled = !stack.length;
  for (const name of ['bullet', 'number', 'subtitle', 'insertTable'])
    $(`[data-command="${name}"]`).disabled = !!activeCell;
}
export function showTarget(key, anchor) {
  const highlights = globalThis.CSS?.highlights;
  if (!highlights) return;
  highlights.delete('rewrite-target');
  const ed = editors.get(key),
    range = ed && locate(ed, anchor);
  if (range) highlights.set('rewrite-target', new Highlight(range));
}
export function resetRich() {
  editors.clear();
  showTarget();
  globalThis.CSS?.highlights?.delete('review-notes');
}
export function focusRich(key) {
  const ed = editors.get(key);
  ed?.root.focus({ preventScroll: true });
  if (ed) status(ed);
}
export function replaceText(block, text, anchor) {
  if (chars(text) > 6000) throw Error('替换后将超过单节 6000 字，请先精简内容。');
  const ed = editors.get(block.key);
  if (!ed) throw Error('请重新打开可编辑的报告版本。');
  ed.edit = anchor ? { start: anchor.start, end: anchor.start + chars(anchor.quote) } : null;
  update(ed, text);
  paint(ed.root, text);
  highlight();
  status(ed);
}
function recordSelection(ed) {
  const sel = getSelection();
  if (!sel.rangeCount) return;
  const range = sel.getRangeAt(0);
  if (!ed.root.contains(range.commonAncestorContainer)) return;
  ed.range = range.cloneRange();
  ed.anchor = null;
  const parent =
    range.startContainer.nodeType === 1 ? range.startContainer : range.startContainer.parentElement;
  ed.cell = parent.closest('.manual :is(td,th)');
  ed.selectionError = null;
  try {
    ed.anchor = anchorOf(ed, range);
  } catch (error) {
    ed.selectionError = error;
  }
  for (const [name, selector] of [
    ['bold', 'strong,b'],
    ['subtitle', 'h3'],
    ['bullet', 'ul'],
    ['number', 'ol'],
  ])
    $(`[data-command="${name}"]`).setAttribute(
      'aria-pressed',
      String(Boolean(parent.closest(selector))),
    );
  const label = $('[data-action="ai"] span');
  label.textContent = ed.anchor ? '选区改写' : '分节改写';
  status(ed);
}
document.addEventListener('selectionchange', () => {
  const ed = editable();
  if (ed && ed.root.contains(document.activeElement)) recordSelection(ed);
});
function restoreSelection(ed) {
  const inside = ed.range && ed.root.contains(ed.range.commonAncestorContainer);
  if (!inside) {
    focusEnd(ed.root);
    return;
  }
  const range = ed.range.cloneRange();
  (ed.cell?.isConnected ? ed.cell : ed.root).focus({ preventScroll: true });
  choose(range);
}
function run(ed, name) {
  if (!ed) return;
  if (name === 'undo' || name === 'redo') return undo(ed, name === 'redo');
  restoreSelection(ed);
  if (name === 'insertTable') return configureTable(ed);
  if (name.startsWith('cell-')) return tableEdit(ed, name.slice(5));
  if (name === 'bold') document.execCommand('bold');
  else formatLines(ed, { number: 'ol', bullet: 'ul', subtitle: 'h3' }[name]);
  sync(ed);
  recordSelection(ed);
}
// Chrome may nest a generated list inside a paragraph. Build flat list items
// explicitly so switching styles on one item never rewrites its neighbours.
function formatLines(ed, type) {
  const { root } = ed,
    range = getSelection().getRangeAt(0);
  if (!root.contains(range.commonAncestorContainer) || ed.cell) return;
  const { startContainer, startOffset, endContainer, endOffset } = range;
  const lines = [];
  for (const el of root.childNodes) {
    if (el.classList?.contains('manual')) {
      if (range.intersectsNode(el)) throw Error('请在手写表格以外选择正文。');
      lines.push({ table: el });
    } else if (['OL', 'UL'].includes(el.nodeName)) {
      for (const li of el.children)
        lines.push({ type: el.localName, nodes: [...li.childNodes], active: range.intersectsNode(li) });
    } else if (/^(DIV|P|H[2-6])$/.test(el.nodeName)) {
      lines.push({
        type: el.nodeName === 'DIV' ? 'p' : el.localName,
        nodes: [...el.childNodes],
        active: range.intersectsNode(el),
      });
    } else {
      if (!lines.at(-1)?.implicit) lines.push({ implicit: true, type: 'p', nodes: [] });
      const line = lines.at(-1);
      line.nodes.push(el);
      line.active ||= range.intersectsNode(el);
    }
  }
  if (!lines.length) lines.push({ type: 'p', active: true, nodes: [] });
  if (!lines.some((l) => l.active)) lines.find((l) => !l.table).active = true;
  const reset = lines.every((l) => !l.active || l.type === type);
  const fragment = document.createDocumentFragment();
  let list, last;
  for (const line of lines) {
    if (line.table) {
      list = null;
      fragment.append(line.table);
      continue;
    }
    const style = line.active ? (reset ? 'p' : type) : line.type;
    if (style === 'ol' || style === 'ul') {
      if (list?.localName !== style) list = tag(style, fragment);
    } else list = null;
    const block = list ? tag('li', list) : tag(style, fragment);
    block.append(...line.nodes);
    if (!block.hasChildNodes()) tag('br', block);
    if (line.active) last = block;
  }
  root.replaceChildren(fragment);
  root.focus({ preventScroll: true });
  if (
    startContainer.nodeType === 3 &&
    endContainer.nodeType === 3 &&
    root.contains(startContainer) &&
    root.contains(endContainer)
  ) {
    range.setStart(startContainer, startOffset);
    range.setEnd(endContainer, endOffset);
    choose(range);
  } else focusEnd(last);
}
function configureTable(ed) {
  dialog(
    '插入手写表格',
    h`<p>可填写工作安排、责任分工或补充数据。手写表格独立于系统统计。</p><div class="two"><label>数据行数<input id="table-rows" type="number" min="1" max="30" value="3"></label><label>列数<input id="table-cols" type="number" min="1" max="10" value="3"></label></div><label>列标题（用逗号分隔）<input id="table-head" maxlength="240" placeholder="事项，负责人，完成时间"></label><div class="actions end">${btn('close', '取消')}<button id="insert-grid" class="primary">插入表格</button></div>`,
  );
  $('#insert-grid').onclick = () => {
    try {
      const rows = Number($('#table-rows').value),
        cols = Number($('#table-cols').value),
        names = $('#table-head').value.trim().split(/[,，]/);
      if (
        !Number.isInteger(rows) ||
        !Number.isInteger(cols) ||
        rows < 1 ||
        rows > 30 ||
        cols < 1 ||
        cols > 10
      )
        throw Error('请填写 1 至 30 行、1 至 10 列的整数。');
      if (names.length > cols || names.some((n) => n.includes('|')))
        throw Error('请检查标题个数，不要使用竖线。');
      const fields = Array.from({ length: cols }, (_, i) => names[i]?.trim() || `列 ${i + 1}`);
      const grid = [
        fields,
        fields.map(() => '---'),
        ...Array.from({ length: rows }, () => fields.map(() => '')),
      ]
        .map((row) => '| ' + row.join(' | ') + ' |')
        .join('\n');
      const { root, block } = ed;
      let parent = ed.range?.startContainer;
      while (parent && parent.parentElement !== root) parent = parent.parentElement;
      const position = parent ? Array.from(root.children).indexOf(parent) + 1 : root.children.length;
      const fragment = document.createElement('div');
      paint(fragment, grid);
      const inserted = fragment.firstElementChild;
      root.insertBefore(inserted, root.children[position] || null);
      if (chars(read(root).text) > 6000) {
        inserted.remove();
        throw Error('表格将超过单节长度上限。');
      }
      if (!inserted.nextSibling) inline(tag('p', root), '');
      modal.close();
      sync(ed);
      $('td', inserted).focus();
      recordSelection(ed);
    } catch (ex) {
      problem(ex);
    }
  };
}
function tableEdit(ed, action) {
  const cell = ed.cell;
  if (!cell?.isConnected) return;
  const table = cell.closest('table'),
    row = cell.parentElement,
    r = row.rowIndex,
    c = cell.cellIndex,
    wrap = table.parentElement;
  const rows = table.rows,
    cols = row.cells.length;
  if (action === 'remove') {
    if (!confirm('移除这张手写表格？可通过撤销恢复。')) return;
    wrap.remove();
    ed.cell = null;
    sync(ed);
    focusEnd(ed.root);
    status(ed);
    return;
  }
  if (action === 'deleteRow' && (!r || rows.length <= 2)) throw Error('请保留表头和至少一行数据。');
  if (action === 'deleteCol' && cols <= 1) throw Error('至少需保留一列。');
  if (action === 'addRow' && rows.length > 30) throw Error('最多支持 30 行数据。');
  if (action === 'addCol' && cols >= 10) throw Error('最多支持 10 列。');
  if (action === 'addRow') {
    const copy = table.insertRow(r + 1);
    for (let i = 0; i < cols; i++) {
      const item = copy.insertCell();
      item.contentEditable = 'true';
      item.tabIndex = 0;
    }
  } else if (action === 'deleteRow') row.remove();
  else
    for (const tr of Array.from(rows)) {
      if (action === 'deleteCol') tr.deleteCell(c);
      else {
        const next = tr.cells[c].cloneNode(false);
        next.textContent = tr.rowIndex ? '' : '新列';
        tr.cells[c].after(next);
      }
    }
  for (const tr of rows)
    for (const item of tr.cells)
      item.setAttribute('aria-label', `手写表格第 ${tr.rowIndex + 1} 行第 ${item.cellIndex + 1} 列`);
  ed.cell =
    rows[Math.min(r + (action === 'addRow' ? 1 : 0), rows.length - 1)].cells[
      Math.min(c + (action === 'addCol' ? 1 : 0), rows[0].cells.length - 1)
    ];
  sync(ed);
  ed.cell.focus();
  recordSelection(ed);
}
function keydown(ed, e) {
  if (e.isComposing) return;
  const mod = e.ctrlKey || e.metaKey,
    k = e.key.toLowerCase();
  if (mod && ['z', 'y', 'b', 'i', 'u'].includes(k)) {
    e.preventDefault();
    if (k === 'i' || k === 'u') return;
    run(ed, k === 'b' ? 'bold' : k === 'y' || e.shiftKey ? 'redo' : 'undo');
    return;
  }
  const cell = e.target.closest('.manual :is(td,th)');
  if (cell && ['Tab', 'Enter'].includes(e.key)) {
    e.preventDefault();
    const cells = all('td, th', cell.closest('table'));
    const index = cells.indexOf(cell) + (e.shiftKey ? -1 : 1);
    if (cells[index]) cells[index].focus();
    else focusEnd(ed.root);
    return;
  }
  if (k === 'enter' && getSelection()?.anchorNode?.parentElement?.closest('h3')) {
    e.preventDefault();
    document.execCommand('insertParagraph');
    document.execCommand('formatBlock', false, 'p');
    sync(ed);
  }
}
function paste(ed, e) {
  e.preventDefault();
  const text = e.clipboardData.getData('text/plain').replace(/\r\n?/g, '\n');
  if (!text) return;
  if (chars(text) > 6000) return toast('粘贴内容超过 6000 字，请分段处理。');
  const cell = e.target.closest('.manual :is(td,th)');
  if (cell && text.includes('\t')) {
    const table = cell.closest('table'),
      rows = text
        .replace(/\n$/, '')
        .split('\n')
        .map((s) => s.split('\t'));
    const r = cell.parentElement.rowIndex,
      c = cell.cellIndex;
    if (
      r + rows.length > table.rows.length ||
      rows.some((row) => c + row.length > table.rows[0].cells.length)
    )
      return toast('粘贴区域超出表格，请先增加行或列。');
    rows.forEach((row, i) =>
      row.forEach((value, j) => (table.rows[r + i].cells[c + j].textContent = value)),
    );
    sync(ed);
    return;
  }
  document.execCommand('insertText', false, cell ? text.replaceAll('\n', ' ') : text);
  sync(ed);
}
export function mountRich(root, block, onEdit) {
  const ed = { root, block, onEdit, past: [], future: [] };
  editors.set(block.key, ed);
  paint(root, block.text);
  root.addEventListener('focusin', (e) => {
    ed.cell = e.target.closest('.manual :is(td,th)');
    status(ed);
  });
  root.onkeydown = (e) => keydown(ed, e);
  root.oninput = (e) => {
    if (!e.isComposing)
      sync(ed, ['insertText', 'deleteContentBackward', 'deleteContentForward'].includes(e.inputType));
  };
  root.oncompositionend = () => sync(ed);
  root.onpaste = (e) => paste(ed, e);
  root.ondrop = (e) => e.preventDefault();
  root.onbeforeinput = (e) => {
    if (e.inputType === 'historyUndo' || e.inputType === 'historyRedo') {
      e.preventDefault();
      undo(ed, e.inputType === 'historyRedo');
      return;
    }
    ed.edit = block.comments?.length && !e.isComposing ? editRange(ed, e) : null;
  };
}
export function bindTools() {
  const bar = $('.formatbar');
  bar.onmousedown = (e) => {
    if (e.target.closest('button')) e.preventDefault();
  };
  bar.onclick = (e) => {
    const b = e.target.closest('button[data-command]');
    if (b)
      try {
        run(editable(), b.dataset.command);
      } catch (ex) {
        problem(ex);
      }
  };
  if (editable()) status(editable());
  highlight();
}
const glyphs = {
  undo: 'M9 5 3 11l6 6M3 11h11a6 6 0 0 1 6 6',
  redo: 'M15 5l6 6-6 6m6-6H10a6 6 0 0 0-6 6',
  bold: 'M7 4h6a4 4 0 0 1 0 8H7m0 0h7a4 4 0 0 1 0 8H7V4',
  subtitle: 'M4 5v14M14 5v14M4 12h10M17 13q5-3 5 0l-3 2q5 1 2 4h-4',
  bullet: 'M9 6h12M9 12h12M9 18h12M3 6h1M3 12h1M3 18h1',
  number: 'M10 6h11M10 12h11M10 18h11M3 5l2-1v5m-2 6q3-3 3 0l-3 4h4',
  insertTable: 'M3 4h18v16H3zM3 10h18M3 15h18M9 10v10M15 10v10',
};
export function toolbar() {
  const labels = [
    '撤销 (Ctrl+Z)',
    '重做 (Ctrl+Y)',
    '加粗 (Ctrl+B)',
    '小标题',
    '项目符号',
    '编号列表',
    '插入表格',
  ];
  return h`<div class="formatbar" role="toolbar" aria-label="正文编辑工具"><div class="format-main">${commands.map((key, i) => h`${i === 2 || i === 6 ? h`<i></i>` : ''}<button data-command="${key}" title="${labels[i]}" aria-label="${labels[i]}"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="${glyphs[key]}"/></svg></button>`)}<i></i>${btn('comment', '批注', 'comment')}${btn('ai', '分节改写', 'spark', 'bare')}</div><div id="cell-actions" hidden>${[
    ['addRow', '加行'],
    ['addCol', '加列'],
    ['deleteRow', '删行'],
    ['deleteCol', '删列'],
    ['remove', '移除表格'],
  ].map(([k, label]) => h`<button data-command="cell-${k}">${label}</button>`)}</div></div>`;
}
