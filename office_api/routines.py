"""Owner-only instructions for future periods. Never copy a report body or a grant."""

import json
from typing import Literal

from pydantic import Field

from . import feeds, publication, reviews
from . import workspace as ws


class Reference(feeds.Version):
    doc: str = Field(pattern=r'^[0-9a-f]{32}$')


class Options(ws.Input):
    template: Literal['operations', 'delivery', 'office'] | Reference | None = None
    reviewer: str | None = Field(default=None, pattern=r'^[0-9a-f]{32}$')
    note: str = Field(default='', max_length=600, pattern=r'^[^\x00-\x08\x0b-\x1f]*$')


def _pin(db, pid, source):
    # Look up a report through its original schedule. Even a shared report from another
    # schedule cannot serve as a template. Pin exactly the revision shown in the selector.
    row = db.execute(
        """SELECT p.period, r.version, r.blocks, l.layout FROM period_runs p
           JOIN schedules s ON s.id=p.plan AND s.owner=actor()
           JOIN documents d ON d.id=p.doc AND d.owner=actor()
           JOIN revisions r ON r.doc_id=d.id
           LEFT JOIN publications l ON l.doc_id=r.doc_id AND l.version=r.version
           WHERE p.plan=? AND p.state='created' AND p.doc=? ORDER BY r.version DESC LIMIT 1""",
        (pid, source.doc),
    ).fetchone()
    ws.require(row, '请选择本计划已生成的报告。', 404)
    ws.require(row['version'] == source.version, '来源报告已有新版本，请刷新后核对。', 409)
    sections = [{'key': b['key'], 'heading': b['heading']} for b in json.loads(row['blocks'])]
    layout = None
    if row['layout']:
        old = publication.Layout.model_validate_json(row['layout'])
        layout = old.model_dump(include={'edition', 'cover', 'toc', 'numbered', 'breaks'})
        layout['views'] = {
            key: v.model_dump(include={'chart', 'placement', 'detail', 'analyze'})
            for key, v in old.views.items()
        }
        layout['summary'] = bool(old.summary)
    return source.model_dump() | {'period': row['period'], 'sections': sections, 'layout': layout}


def capture(db, pid, options, team, previous=None):
    if options.reviewer:
        ws.require(team, '个人模式不能指定团队审核人。')
        reviews.member(db, options.reviewer)
    else:
        ws.require(not options.note, '填写送审说明前，请先指定审核人。')
    source = options.template
    if isinstance(source, Reference):
        prior = (previous or {}).get('template')
        if isinstance(prior, dict) and prior['doc'] == source.doc and prior['version'] == source.version:
            source = prior
        else:
            source = _pin(db, pid, source)
    return {'template': source, 'reviewer': options.reviewer, 'note': options.note}


def reviewer(db, flow):
    uid = flow.get('reviewer')
    if not uid:
        return None
    row = db.execute('SELECT id,name,login,active FROM members WHERE id=? AND id<>actor()', (uid,)).fetchone()
    if not row or not row['active']:
        return {'available': False}
    return {'available': True, 'id': uid, 'name': row['name'], 'login': row['login'], 'note': flow['note']}


def describe(db, plan):
    flow = plan.get('workflow') or {}
    source = flow.get('template')
    info = {'plan_version': plan['version'], 'edition': None, 'review': reviewer(db, flow)}
    if isinstance(source, dict):
        info['source'] = {k: source[k] for k in ('doc', 'version', 'period')}
        info['edition'] = (source['layout'] or {}).get('edition')
    else:
        info['edition'] = source
    return info


def compose(db, plan, evidence, info, blocks):
    """Rebuild every series and analysis against the current snapshot before committing v1."""
    template = (plan.get('workflow') or {}).get('template')
    summary = info['workflow'] = describe(db, plan)
    if not summary['edition']:
        return {}
    doc = {'blocks': blocks, 'period': plan['period'], 'department': plan['department'], 'evidence': evidence}
    catalog = publication.choices(db, doc, trends=info['metrics'])
    if isinstance(template, dict):
        spec = template['layout'].copy()
        for key, view in spec['views'].items():
            for kind in (view['chart'], view['detail']):
                if kind != 'none' and kind not in catalog[key]:
                    ws.require(
                        False,
                        f'{ws.KINDS[key]}缺少所选图表或分组所需的数据。请补全台账，或在调整规则中更换版式。',
                    )
    else:
        spec = {'edition': template, 'summary': True, 'views': {}}
        for key, options in catalog.items():
            history = 'history' in options
            chart = 'period' if key == 'projects' or not history else 'history'
            detail = 'history' if history and chart != 'history' else 'none'
            spec['views'][key] = {'chart': chart, 'detail': detail, 'analyze': True}
    spec['summary'] = (
        '\n'.join(
            f'{m["label"]} {m["value"]}{m["unit"]}。'
            + (f'目标完成度 {m["progress"]:g}%。' if m['progress'] is not None else '')
            for m in info['metrics'].values()
        )
        if spec['summary']
        else ''
    )
    layout = publication.Layout.model_validate(spec)
    publication.configure(db, doc, layout, catalog=catalog)
    summary['views'] = {k: v.model_dump(exclude_none=True) for k, v in layout.views.items()}
    return {'layout': doc['layout'], 'exhibits': doc['exhibits']}
