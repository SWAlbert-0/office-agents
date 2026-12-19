// Restricted report Markdown. Untrusted text never becomes HTML, links or media.
function add(parent, tag, text) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  parent.append(node);
  return node;
}

function inline(parent, text) {
  const tokens = /\*\*([^*]+)\*\*|`([^`]+)`|~~([^~]+)~~|\*([^*]+)\*/g;
  let last = 0;
  for (const match of text.matchAll(tokens)) {
    parent.append(text.slice(last, match.index));
    const pos = match.slice(1).findIndex((part) => part !== undefined);
    add(parent, ['strong', 'code', 's', 'em'][pos], match[pos + 1]);
    last = match.index + match[0].length;
  }
  parent.append(text.slice(last));
}

export function cells(line) {
  const source = line.trim(),
    result = [];
  let cursor = 0;
  for (const m of source.matchAll(/\\.|\|/g)) {
    if (m[0] !== '|') continue;
    if (m.index) result.push(source.slice(cursor, m.index));
    cursor = m.index + 1;
  }
  if (!cursor) return [];
  if (cursor < source.length) result.push(source.slice(cursor));
  return result.map((s) => s.trim().replace(/\\([\\|])/g, '$1'));
}

export function renderMarkdown(target, source) {
  const fragment = document.createDocumentFragment();
  const lines = source.replace(/\r\n?/g, '\n').split('\n');
  let list;
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i].trim();
    const item = line.match(/^([-*+]|\d+[.)])\s+(.+)/);
    if (item) {
      const tag = /^\d/.test(item[1]) ? 'ol' : 'ul';
      if (list?.localName !== tag) list = add(fragment, tag);
      inline(add(list, 'li'), item[2]);
      continue;
    }
    list = null;
    if (!line) continue;
    if (/^〔引[1-8]〕/.test(line)) {
      add(
        fragment,
        'p',
        line.replace(/&#(\d{1,3});/g, (_, n) => String.fromCharCode(Number(n))),
      );
      continue;
    }
    const title = line.match(/^(#{1,6})\s+(.+)/);
    if (title) inline(add(fragment, `h${title[1].length}`), title[2]);
    else if (line.startsWith('```')) {
      const start = ++i;
      while (i < lines.length && !lines[i].trim().startsWith('```')) i++;
      add(fragment, 'pre', lines.slice(start, i).join('\n'));
    } else if (
      line.includes('|') &&
      lines[i + 1]?.includes('|') &&
      cells(line).length &&
      cells(line).length === cells(lines[i + 1]).length &&
      cells(lines[i + 1]).every((x) => /^:?-+:?$/.test(x))
    ) {
      const wrap = add(fragment, 'div');
      wrap.className = 'table-wrap';
      const table = add(wrap, 'table');
      const header = add(add(table, 'thead'), 'tr');
      for (const cell of cells(line)) inline(add(header, 'th'), cell);
      const body = add(table, 'tbody');
      i++;
      while (lines[i + 1]?.includes('|') && cells(lines[i + 1]).length === header.children.length) {
        const row = add(body, 'tr');
        for (const cell of cells(lines[++i])) inline(add(row, 'td'), cell);
      }
    } else if (/^([-_*])\1{2,}$/.test(line)) add(fragment, 'hr');
    else if (line.startsWith('>')) inline(add(fragment, 'blockquote'), line.slice(1).trim());
    else inline(add(fragment, 'p'), line);
  }
  target.replaceChildren(fragment);
}
