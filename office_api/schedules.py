"""One durable cursor per recurring report. Only local drafts are generated here."""

import json
import logging
import sqlite3
from datetime import datetime
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from pydantic import Field

from office_tools import cycles

from . import feeds, publication, routines
from . import workspace as ws
from .identity import as_actor
from .store import now
from .workspace import dump, require

Id = Annotated[str, Field(pattern=r'^[0-9a-f]{32}$')]
Period = Annotated[str, Field(pattern=r'^[1-9][0-9]{3}(Q[1-4]|-W[0-5][0-9]|-(0[1-9]|1[0-2]))$')]
Line = Annotated[str, Field(min_length=1, max_length=160, pattern=r'^[^\x00-\x1f<>\[\]|]+$')]


class Rules(ws.Input):
    active: bool = Field(strict=True)
    hour: int = Field(strict=True, ge=0, le=23)
    threshold: int = Field(strict=True, ge=1, le=1000)
    targets: dict[str, Annotated[float, Field(gt=0, le=10**9, multiple_of=0.01, strict=True)]] = Field(
        max_length=4
    )
    focus: Line | None = None
    workflow: routines.Options | None = None


class Plan(Rules):
    name: str = Field(min_length=1, max_length=50, pattern=r'^[^\x00-\x1f<>\[\]|]+$')
    department: str = Field(min_length=1, max_length=100)
    period: Period
    feeds: list[Id] = Field(min_length=1, max_length=4)


class Update(Rules, feeds.Version):
    pass


class PeriodCommand(feeds.Version):
    period: Period


class Run(PeriodCommand):
    snapshots: dict[Id, Annotated[int, Field(strict=True, ge=1)]] | None = Field(default=None, max_length=4)


class Skip(PeriodCommand):
    reason: Line


class Follow(feeds.Version):
    text: Line


class Status(feeds.Version):
    done: bool = Field(strict=True)


def clock():
    return datetime.now(cycles.CHINA)


def setup(store):
    with store.connection(write=True) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS schedules (
            id TEXT PRIMARY KEY,owner TEXT NOT NULL,name TEXT NOT NULL,department TEXT NOT NULL,
            period TEXT NOT NULL,due TEXT NOT NULL,active INTEGER NOT NULL,version INTEGER NOT NULL,
            rules TEXT NOT NULL,blocked TEXT NOT NULL DEFAULT '',UNIQUE(owner,name))""")
        db.execute('CREATE INDEX IF NOT EXISTS schedules_due ON schedules(active,blocked,due)')
        db.execute("""CREATE TABLE IF NOT EXISTS period_runs (
            plan TEXT NOT NULL,period TEXT NOT NULL,state TEXT NOT NULL,stamp TEXT NOT NULL,
            mode TEXT NOT NULL,tries INTEGER NOT NULL,message TEXT NOT NULL,doc TEXT UNIQUE,
            info TEXT NOT NULL, PRIMARY KEY(plan,period))""")
        db.execute("""CREATE TABLE IF NOT EXISTS followups (
            id TEXT PRIMARY KEY,plan TEXT NOT NULL,text TEXT NOT NULL,done INTEGER NOT NULL,
            added TEXT NOT NULL,changed TEXT NOT NULL)""")
        db.execute('CREATE INDEX IF NOT EXISTS follow_plan ON followups(plan,done)')


def _decode(row):
    data = dict(row)
    data.pop('owner')
    data.update(json.loads(data.pop('rules')))
    data['active'] = bool(data['active'])
    data['ready'] = clock() >= cycles.due(data['period'], 0)
    return data


def get(db, pid, version=None):
    row = db.execute('SELECT * FROM schedules WHERE id=? AND owner=actor()', (pid,)).fetchone()
    require(row, '找不到这项周期计划。', 404)
    require(version is None or row['version'] == version, '计划状态已更新，请刷新后重试。', 409)
    return _decode(row)


def _items(db, plan):
    return [feeds.get(db, fid) for fid in plan['feeds']]


def _validate(db, plan, *, creating=False):
    items = _items(db, plan)
    kinds = {item['kind'] for item in items}
    require(len(kinds) == len(items), '每类业务只能选一个连接。')
    require(set(plan['targets']) <= kinds, '请检查目标所属的数据连接。')
    for item in items:
        k = item['kind']
        if creating:
            require(plan['department'] in item['scopes'], '所选连接没有共同的报告部门。')
        if creating and '-W' in plan['period']:
            require(k != 'attendance' and item['daily'], '周报仅支持逐日记录，请排除考勤和只填年月的台账。')
        if k in plan['targets']:
            value = plan['targets'][k]
            require(
                value <= 100 if k in ('surveys', 'attendance') else float(value).is_integer(),
                '比例目标最高为 100%，次数和项目数请填正整数。',
            )


def _followups(db, pid):
    return [
        dict(r)
        for r in db.execute(
            'SELECT id,text,done,added,changed FROM followups WHERE plan=? ORDER BY done,rowid', (pid,)
        )
    ]


def _results(db, pid):
    return [
        dict(r, info=json.loads(r['info']))
        for r in db.execute(
            """SELECT p.period,p.state,p.stamp,p.mode,
        p.tries,p.message,p.doc,p.info,r.title,r.version,r.status,json_extract(l.layout,'$.edition') AS edition
        FROM period_runs p
        LEFT JOIN revisions r ON r.doc_id=p.doc AND r.version=(SELECT MAX(version) FROM revisions WHERE doc_id=p.doc)
        LEFT JOIN publications l ON l.doc_id=r.doc_id AND l.version=r.version
        WHERE p.plan=? ORDER BY p.period DESC LIMIT 60""",
            (pid,),
        )
    ]


def _previous(db, plan):
    return db.execute(
        """SELECT r.blocks,r.version,r.doc_id FROM period_runs p JOIN documents d ON d.id=p.doc
        JOIN revisions r ON d.id=r.doc_id WHERE p.plan=? AND d.owner=actor() AND p.period<?
        ORDER BY p.period DESC,r.version DESC LIMIT 1""",
        (plan['id'], plan['period']),
    ).fetchone()


def _calculate(db, plan):
    evidence, insights, sources = {}, {}, []
    period = plan['period']
    prior = db.execute(
        "SELECT info FROM period_runs WHERE plan=? AND period=? AND state='created'",
        (plan['id'], cycles.advance(period, -1)),
    ).fetchone()
    archived = json.loads(prior['info'])['metrics'] if prior else {}
    for item in _items(db, plan):
        k = item['kind']
        if '-W' in period:
            require(
                item['daily'] and k != 'attendance', f'{item["name"]} 需要逐日记录，不能把月度汇总分到周。'
            )
        _, rows = ws.get_source(db, item['source'])
        try:
            stats, trend = cycles.measure(
                rows, k, plan['department'], period, plan['threshold'], plan['targets'].get(k)
            )
        except ValueError as exc:
            raise HTTPException(422, f'{item["name"]} · {period} · {exc}') from None
        if k in archived and trend['base'] is not None and archived[k]['value'] != trend['base']:
            unit = trend['unit']
            discrepancy = (
                f'{trend["label"]}上期报告为 {archived[k]["value"]}{unit}，'
                f'本次台账重算为 {trend["base"]}{unit}，环比采用重算值。'
            )
            trend['alerts'].insert(0, discrepancy)
            stats['comparison'] += discrepancy
        # The statistical note may be shared for a consented rewrite. Keep file metadata local.
        stats['provenance'] = f'快照 v{item["version"]}，文件指纹 {item["digest"][:10]}。'
        if '-W' in period:
            stats['weekly'] = True
        evidence[k] = dict(stats, id=item['source'], name=item['file'], kind=k, total=len(rows), sample=False)
        insights[k] = trend
        sources.append({f: item[f] for f in ('id', 'source', 'name', 'version', 'digest', 'file', 'kind')})
    return evidence, {'metrics': insights, 'sources': sources, 'threshold': plan['threshold']}


def _prepare(db, plan):
    evidence, info = _calculate(db, plan)
    source = (plan.get('workflow') or {}).get('template')
    layout = {k: ws.KINDS[k] for k in evidence}
    layout['followup'] = '跟进事项'
    if isinstance(source, dict):
        layout = {b['key']: b['heading'] for b in source['sections']}
    elif not source and (previous := _previous(db, plan)):
        # Legacy plans keep their rolling section order until the owner pins an edition.
        layout = {b['key']: b['heading'] for b in json.loads(previous['blocks'])}
        info['previous'] = {'doc': previous['doc_id'], 'version': previous['version']}
    pending = [r['text'] for r in _followups(db, plan['id']) if not r['done']]
    info.update(focus=plan['focus'], pending=pending)
    if 'followup' not in layout and len(layout) < 16:
        layout['followup'] = '跟进事项'
    alerts = [alert for trend in info['metrics'].values() for alert in trend['alerts']]
    summary = [f'本期关注 · {plan["focus"]}'] if plan['focus'] else []
    summary += [f'待核对 · {s}' for s in alerts] + [f'待跟进 · {s}' for s in pending]
    follow_key = 'followup' if 'followup' in layout else next(iter(evidence))
    blocks = []
    for k, heading in layout.items():
        text = ''
        if k == follow_key:
            text = '\n\n'.join(summary) or '按当前计划，暂无登记中的待跟进事项。'
        blocks.append(ws.Section(key=k, heading=heading, text=text))
    title = ws.period_name(plan['period']) + ' ' + plan['name']
    content = ws.validate_blocks(blocks, evidence, title)
    design = routines.compose(db, plan, evidence, info, content)
    info['workflow']['headings'] = list(layout.values())
    info['workflow']['empty'] = [b['heading'] for b in content if b['key'] not in evidence and not b['text']]
    return title, evidence, content, design, info


def _draft(db, plan):
    title, evidence, content, design, info = _prepare(db, plan)
    doc = ws.insert_doc(db, title, plan['department'], plan['period'], evidence, content)
    publication.save(db, doc | design, 1)
    return doc['id'], info


def _record(db, plan, mode, state, message='', doc=None, info=None):
    pid, period = plan['id'], plan['period']
    db.execute(
        """INSERT INTO period_runs VALUES(?,?,?,?,?,1,?,?,?)
        ON CONFLICT(plan,period) DO UPDATE SET state=excluded.state,stamp=excluded.stamp,mode=excluded.mode,
        tries=period_runs.tries+1,message=excluded.message,doc=excluded.doc,info=excluded.info
        WHERE period_runs.state='blocked' """,
        (pid, period, state, now(), mode, message, doc, dump(info or {})),
    )
    if state != 'blocked':
        period = cycles.advance(period)
    db.execute(
        """UPDATE schedules SET period=?,due=?,blocked=?,version=version+1
                  WHERE id=? AND owner=actor()""",
        (period, cycles.due(period, plan['hour']).isoformat(), message if state == 'blocked' else '', pid),
    )
    return {'state': state, 'doc': doc, 'message': message, 'period': plan['period']}


def _existing(db, plan, command):
    if command.period != plan['period']:
        row = db.execute(
            'SELECT state,doc,message,period FROM period_runs WHERE plan=? AND period=?',
            (plan['id'], command.period),
        ).fetchone()
        require(row and row['state'] == 'created', '当前待生成期间已变化，请刷新。', 409)
        return dict(row)
    require(plan['version'] == command.version, '计划已更新，请刷新后重试。', 409)
    return None


def run(store, pid, command, *, automatic=False):
    mode = 'auto' if automatic else 'manual'
    with store.connection() as db:
        feeds.check_owner(db, store)
        plan = get(db, pid)
        if old := _existing(db, plan, command):
            return old
        require(plan['ready'], '统计期尚未结束，结束后可生成草稿。', 409)
        if automatic:
            require(
                plan['active'] and not plan['blocked'] and plan['due'] <= clock().isoformat(),
                '计划暂不可执行。',
                409,
            )
        items = _items(db, plan)
        if command.snapshots is not None:
            require(
                command.snapshots == {item['id']: item['version'] for item in items},
                '台账已更新，请刷新计划并重新核对本期数据。',
                409,
            )
    try:
        prepared = [(item, feeds.prepare_sync(store, item) if item['filename'] else None) for item in items]
        with store.connection(write=True) as db:
            feeds.check_owner(db, store)
            plan = get(db, pid)
            if old := _existing(db, plan, command):
                return old
            feeds.synchronize(db, prepared)
            doc, info = _draft(db, plan)
            return _record(db, plan, mode, 'created', doc=doc, info=info)
    except HTTPException as exc:
        if exc.status_code != 422:
            raise
        message = exc.detail
    with store.connection(write=True) as db:
        feeds.check_owner(db, store)
        plan = get(db, pid)
        if old := _existing(db, plan, command):
            return old
        return _record(db, plan, mode, 'blocked', message)


def tick(store, stop=None):
    with store.connection() as db:
        due = list(
            db.execute(
                """SELECT id,owner,period,version FROM schedules
            WHERE active=1 AND blocked='' AND due<=? ORDER BY due""",
                (clock().isoformat(),),
            )
        )
    for row in due:
        if stop and stop.is_set():
            break
        with as_actor(row['owner']):
            try:
                run(store, row['id'], Run(version=row['version'], period=row['period']), automatic=True)
            except HTTPException:
                # A paused plan, disabled account or an overlapping manual run must not move this cursor.
                continue
            except Exception:  # noqa: BLE001 - isolate plans and keep private values out of service logs
                logging.getLogger(__name__).error('周期计划执行中断，未确认的事务已回滚。')


def worker(store, stop):
    while not stop.is_set():
        try:
            tick(store, stop)
        except sqlite3.Error:
            logging.getLogger(__name__).error('暂时无法读取周期计划，将在下次检查时重试。')
        stop.wait(60)


def router(store):
    api = APIRouter(prefix='/api/schedules')

    @api.get('')
    def index():
        with store.connection() as db:
            plans = [
                _decode(row)
                for row in db.execute("""SELECT s.*, (SELECT COUNT(*) FROM period_runs p
                WHERE p.plan=s.id AND p.state='created') AS count FROM schedules s
                WHERE owner=actor() ORDER BY s.blocked<>'' DESC, s.due""")
            ]
        return {
            'items': plans,
            'today': clock().date().isoformat(),
            'last': {
                f: cycles.advance(cycles.key(clock().date(), f), -1) for f in ('week', 'month', 'quarter')
            },
        }

    @api.post('')
    def create(data: Plan):
        try:
            first = cycles.start(data.period)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        require(1900 <= first.year <= 9900, '请检查年份。')
        pid = uuid4().hex
        rules = data.model_dump(exclude={'period', 'name', 'department', 'active', 'workflow'})
        with store.connection(write=True) as db:
            _validate(db, data.model_dump(), creating=True)
            if data.workflow:
                rules['workflow'] = routines.capture(db, pid, data.workflow, store.team)
            require(
                not db.execute(
                    'SELECT 1 FROM schedules WHERE name=? AND owner=actor()', (data.name,)
                ).fetchone(),
                '已有同名计划，请换一个名称。',
                409,
            )
            db.execute(
                """INSERT INTO schedules (id,owner,name,department,period,due,active,version,rules)
                 VALUES(?,actor(),?,?,?,?,?,1,?)""",
                (
                    pid,
                    data.name,
                    data.department,
                    data.period,
                    cycles.due(data.period, data.hour).isoformat(),
                    data.active,
                    dump(rules),
                ),
            )
        return {'id': pid}

    @api.get('/{pid}')
    def detail(pid: str):
        with store.connection() as db:
            plan = get(db, pid)
            plan.update(
                connections=_items(db, plan),
                history=_results(db, pid),
                tasks=_followups(db, pid),
                arrangement=routines.describe(db, plan),
            )
            try:
                plan['preview'] = _prepare(db, plan)[-1]
            except HTTPException as exc:
                if exc.status_code != 422:
                    raise
                plan['missing'] = exc.detail
            return plan

    @api.put('/{pid}')
    def update(pid: str, data: Update):
        with store.connection(write=True) as db:
            plan = get(db, pid, data.version)
            rules = data.model_dump(exclude={'version', 'active', 'workflow'}) | {'feeds': plan['feeds']}
            _validate(db, plan | rules)
            if data.workflow:
                rules['workflow'] = routines.capture(db, pid, data.workflow, store.team, plan.get('workflow'))
            elif 'workflow' not in data.model_fields_set and plan.get('workflow'):
                rules['workflow'] = plan['workflow']
            db.execute(
                'UPDATE schedules SET active=?,rules=?,due=?,version=version+1 WHERE id=? AND owner=actor()',
                (data.active, dump(rules), cycles.due(plan['period'], data.hour).isoformat(), pid),
            )
        return {'saved': True}

    @api.post('/{pid}/run')
    def generate(pid: str, data: Run):
        return run(store, pid, data)

    @api.post('/{pid}/skip')
    def skip(pid: str, data: Skip):
        with store.connection(write=True) as db:
            plan = get(db, pid, data.version)
            require(plan['ready'] and plan['period'] == data.period, '只能跳过当前已结束的统计期。', 409)
            return _record(db, plan, 'manual', 'skipped', data.reason)

    @api.post('/{pid}/tasks')
    def add(pid: str, data: Follow):
        with store.connection(write=True) as db:
            get(db, pid, data.version)
            require(
                len(_followups(db, pid)) < 100 and sum(not r['done'] for r in _followups(db, pid)) < 20,
                '每项计划最多保留 100 项记录，同时跟进 20 项。',
            )
            tid = uuid4().hex
            db.execute('INSERT INTO followups VALUES(?,?,?,0,?,?)', (tid, pid, data.text, now(), now()))
            db.execute('UPDATE schedules SET version=version+1 WHERE id=?', (pid,))
        return {'id': tid}

    @api.put('/{pid}/tasks/{tid}')
    def close(pid: str, tid: str, data: Status):
        with store.connection(write=True) as db:
            get(db, pid, data.version)
            if not data.done:
                require(sum(not r['done'] for r in _followups(db, pid)) < 20, '最多同时跟进 20 项。')
            require(
                db.execute(
                    'UPDATE followups SET done=?,changed=? WHERE plan=? AND id=?',
                    (data.done, now(), pid, tid),
                ).rowcount,
                '找不到这项记录。',
                404,
            )
            db.execute('UPDATE schedules SET version=version+1 WHERE id=?', (pid,))
        return {'saved': True}

    return api
