"""Revision-bound presentation and explicit disclosure of selected, computed exhibits."""

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool

from office_tools import cycles, figures


class _Model(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class Context(_Model):
    id: str = Field(pattern='^[0-9a-f]{32}$')
    quote: str = Field(min_length=1, max_length=480)


class View(_Model):
    chart: Literal['none', 'period', 'history', 'department', 'category', 'name'] = 'period'
    placement: Literal['before', 'after'] = 'before'
    detail: Literal['none', 'history', 'department', 'category', 'name'] = 'none'
    analyze: StrictBool = False
    context: Context | None = None


class Layout(_Model):
    edition: Literal['operations', 'delivery', 'office']
    cover: StrictBool = True
    toc: StrictBool = True
    numbered: StrictBool = True
    summary: str = Field(default='', max_length=800, pattern=r'^[^\x00-\x08\x0b-\x1f]*$')
    breaks: list[str] = Field(default_factory=list, max_length=16)
    views: dict[str, View] = Field(default_factory=dict, max_length=4)


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS publications (
        doc_id TEXT NOT NULL, version INTEGER NOT NULL, layout TEXT NOT NULL, exhibits TEXT NOT NULL,
        PRIMARY KEY(doc_id,version), FOREIGN KEY(doc_id,version) REFERENCES revisions(doc_id,version))""")


def load(db, doc, owner):
    row = db.execute(
        'SELECT layout,exhibits FROM publications WHERE doc_id=? AND version=?', (doc['id'], doc['version'])
    ).fetchone()
    if row:
        doc['layout'], doc['exhibits'] = json.loads(row['layout']), json.loads(row['exhibits'])
        if not owner:
            for view in doc['layout']['views'].values():
                view.pop('context', None)


def save(db, doc, version):
    from .workspace import dump

    if doc.get('layout'):
        db.execute(
            'INSERT INTO publications VALUES(?,?,?,?)',
            (doc['id'], version, dump(doc['layout']), dump(doc['exhibits'])),
        )


def choices(db, doc, *, trends=None):
    from .workspace import get_source, matches, previous, require

    require(doc.get('team', {}).get('role', 'owner') == 'owner', '仅作者可选择台账分组。', 403)
    period = doc['period']
    if not doc['evidence']:
        return {}
    prior = cycles.advance(period, -1) if '-W' in period else previous(period)
    if trends is None:
        run = db.execute('SELECT info FROM period_runs WHERE doc=?', (doc['id'],)).fetchone()
        trends = json.loads(run['info'])['metrics'] if run else {}
    result = {}
    for key, entry in doc['evidence'].items():
        _, rows = get_source(db, entry['id'])
        result[key] = figures.options(rows, entry, doc['department'], period, prior, matches, trends.get(key))
    return result


def configure(db, doc, layout, *, catalog=None):
    """Never accept series values, source ids, source names, or conclusions from the client."""
    from . import knowledge
    from .workspace import require

    old = doc.get('layout')
    if layout is None:
        doc.pop('layout', None)
        doc.pop('exhibits', None)
        return
    require(
        len(set(layout.breaks)) == len(layout.breaks)
        and set(layout.breaks) <= {b['key'] for b in doc['blocks']},
        '分页章节有变动，请重新选择。',
    )
    require(layout.views.keys() <= doc['evidence'].keys(), '请在对应的数据章节配置图表。')
    if catalog is None:
        catalog = choices(db, doc)
    frozen = {}
    for k, view in layout.views.items():
        available = catalog[k]
        series = {}
        for mode in (view.chart, view.detail):
            if mode != 'none':
                require(mode in available, '所选分组不可用，请检查源表映射和报告期间。')
                series[mode] = available[mode]
        item = {'series': series}
        if view.analyze:
            item['analysis'] = figures.diagnosis(doc['evidence'][k], series)
        if view.context:
            if old and old['views'].get(k, {}).get('context') == view.context.model_dump():
                item['context'] = doc['exhibits'][k]['context']
            else:
                ref = knowledge.freeze(db, [view.context])['q1']
                item['context'] = {field: ref[field] for field in ('name', 'locator', 'text', 'digest')}
        frozen[k] = item
    doc.update(layout=layout.model_dump(exclude_none=True), exhibits=frozen)


def apply(db, doc, edit):
    from .workspace import require

    owner = doc.get('team', {}).get('role', 'owner') == 'owner'
    if edit.layout_from is not None:
        require(owner and edit.layout_from <= doc['version'], '只有作者可以恢复历史版式。', 403)
        require(
            db.execute(
                'SELECT 1 FROM revisions WHERE doc_id=? AND version=?', (doc['id'], edit.layout_from)
            ).fetchone(),
            '未找到此版本。',
            404,
        )
        frozen = {'id': doc['id'], 'version': edit.layout_from}
        load(db, frozen, True)
        for key in ('layout', 'exhibits'):
            doc.pop(key, None)
            if key in frozen:
                doc[key] = frozen[key]
    elif 'layout' in edit.model_fields_set:
        require(owner, '仅作者可调整版式和台账分组。', 403)
        if (edit.layout.model_dump(exclude_none=True) if edit.layout else None) != doc.get('layout'):
            configure(db, doc, edit.layout)
    if doc.get('layout'):
        keys = {b['key'] for b in doc['blocks']}
        doc['layout']['breaks'] = [k for k in doc['layout']['breaks'] if k in keys]
        if not owner:
            # Restore the owner's private passage handles only in the persisted copy.
            original = {'id': doc['id'], 'version': doc['version']}
            load(db, original, True)
            doc['layout']['views'] = original['layout']['views']


def book(doc, *, native=True):
    from .workspace import fact_text, period_name, quote_plain

    config = doc['layout']
    edition, accent = figures.EDITIONS[config['edition']]
    sections, used, sources = [], set(), []
    number = 0

    def clean(value):
        return quote_plain(str(value), native)

    def table(view):
        def row(values):
            cells = [
                clean(v).replace('\\', '\\\\').replace('|', r'\|') if native else clean(v) for v in values
            ]
            return '| ' + ' | '.join(cells) + ' |'

        return '\n'.join([row(view['headers']), row(['---'] * len(view['headers'])), *map(row, view['rows'])])

    for block in doc['blocks']:
        key = block['key']
        parts = []
        entry = doc['evidence'].get(key)
        view = config['views'].get(key)
        selection = doc['exhibits'].get(key, {})
        if entry:
            # Lead with a finding. A one-month total already appears in the time series.
            head, _, rest = fact_text(entry).partition('\n\n')
            parts.append({'text': head})
            if (
                key == 'services'
                and len(entry['table']) == 1
                and entry['table'][0][0] == doc['period']
                and 'history' in selection.get('series', {})
            ):
                rest = '\n\n'.join(filter(None, [entry['insight'], entry.get('comparison')]))
            parts.append({'text': rest})
        if block['text']:
            parts.append({'text': block['text']})
        if view:
            series = selection['series']
            if view['chart'] != 'none':
                spec = series[view['chart']]
                number += 1
                caption = f'图 {number}　{spec["title"]}（{spec["unit"]}）'
                if native:
                    alt = '、'.join(f'{k} {figures.value_text(v)}' for k, v in spec['points'])
                    part = {
                        'image': figures.plot(spec, accent),
                        'caption': caption,
                        'alt': caption + '。' + alt + '。' + spec.get('note', ''),
                    }
                else:
                    part = {'text': '**' + caption + '**'}
                parts.insert(1 if view['placement'] == 'before' else len(parts), part)
            for mode, spec in series.items():
                if mode != 'period':
                    parts.append(
                        {'text': '### ' + spec['title'] + '\n\n' + table(spec) + '\n\n' + spec['note']}
                    )
            for label, text in selection.get('analysis', {}).items():
                parts.append({'text': f'**{label}**　{clean(text)}'})
            if context := selection.get('context'):
                index = len(sources) + 1
                parts.append(
                    {
                        'text': f'> 相关记录〔材料{index}〕“{clean(context["text"])}”\n\n记录仅供核对，尚不能据此认定因果关系。'
                    }
                )
                sources.append(
                    f'〔材料{index}〕{clean(context["name"])} · {clean(context["locator"])} · 文件指纹 {context["digest"][:10]}'
                )
        for q in block.get('cites', []):
            label = '〔引' + q[1:] + '〕'
            parts.append({'text': label if q in used else f'{label}“{clean(doc["citations"][q]["text"])}”'})
            used.add(q)
        sections.append(
            {'heading': block['heading'], 'parts': parts, 'break_before': key in config['breaks']}
        )
    for q, item in doc.get('citations', {}).items():
        if q in used:
            sources.append(
                f'〔引{q[1:]}〕{clean(item["name"])} · {clean(item["locator"])} · 文件指纹 {item["digest"][:10]}'
            )
    if sources:
        sections.append(
            {'heading': '文档出处', 'break_before': False, 'parts': [{'text': '\n\n'.join(sources)}]}
        )
    period = period_name(doc['period']) if doc['period'] else '专题报告'
    if doc['evidence']:
        notes = [f'统计范围为{clean(doc["department"])} · {period}。']
        for entry in doc['evidence'].values():
            label = '示例资料' if entry['sample'] else '导入资料'
            notes.append(
                f'- {label} {clean(entry["name"])}，本期纳入 {entry["count"]} 条。{entry["note"]} {entry.get("provenance", "")}'
            )
        sections.append(
            {'heading': '数据来源与口径', 'break_before': False, 'parts': [{'text': '\n\n'.join(notes)}]}
        )
    return {
        'title': doc['title'],
        'period': period,
        'department': doc['department'],
        'edition': edition,
        'accent': accent,
        'sections': sections,
        **{k: config[k] for k in ('summary', 'cover', 'toc', 'numbered')},
    }


def markdown(doc):
    from .workspace import quote_plain

    report = book(doc, native=False)
    lines = [
        '# ' + quote_plain(doc['title'], False),
        report['edition'] + '　' + report['period'] + '　' + quote_plain(doc['department'], False),
    ]
    if report['summary']:
        lines.extend(['**摘要**', *(quote_plain(line, False) for line in report['summary'].splitlines())])
    for i, section in enumerate(report['sections'], 1):
        prefix = f'{i:02}　' if report['numbered'] else ''
        lines.append('## ' + prefix + quote_plain(section['heading'], False))
        lines.extend(p['text'] for p in section['parts'])
    return '\n\n'.join(lines) + '\n'
