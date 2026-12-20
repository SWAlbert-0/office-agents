"""A durable, human-approved report run shares the existing single-worker queue."""

import hashlib
import json
import re
from time import perf_counter
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter
from pydantic import Field, ValidationError

from office_flow import ReportError, author
from office_tools.brief import combine, resolve

from . import knowledge, writing
from . import workspace as ws
from .identity import actor
from .store import now


def setup(store):
    with store.connection(write=True) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS author_runs (
            task_id TEXT PRIMARY KEY REFERENCES tasks(id), request_id TEXT UNIQUE NOT NULL,
            signature TEXT NOT NULL, engine TEXT NOT NULL, snapshot TEXT NOT NULL, evidence TEXT NOT NULL,
            outline TEXT, stage TEXT NOT NULL, revision INTEGER NOT NULL, round INTEGER NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS author_steps (
            task_id TEXT NOT NULL REFERENCES author_runs(task_id), seq INTEGER NOT NULL, stage TEXT NOT NULL,
            round INTEGER NOT NULL, content TEXT NOT NULL, finished TEXT NOT NULL, elapsed_ms INTEGER NOT NULL,
            PRIMARY KEY(task_id,seq))""")


class Prompt(ws.Input):
    prompt: str = Field(min_length=1, max_length=1500)


class Scope(ws.Scope):
    sources: list[str] = Field(max_length=4)
    references: list[knowledge.Reference] = Field(default_factory=list, max_length=8)
    prompt: str = Field(min_length=1, max_length=1500)
    title: str = Field(min_length=1, max_length=120)


class Start(Scope):
    preferences_version: int | None = Field(default=None, strict=True, ge=1)
    engine: Literal['local', 'ai', 'ollama']
    consent: bool = Field(strict=True)
    fingerprint: str = Field(pattern=r'^[0-9a-f]{64}$')
    request_id: str = Field(pattern=r'^[a-zA-Z0-9_-]{12,64}$')


class Command(ws.Input):
    share_quotes: bool = Field(default=False, strict=True)
    revision: int = Field(strict=True, ge=1)
    consent: bool = Field(strict=True)


class Approve(Command):
    outline: author.Outline


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def prepare(db, scope):
    ws.require(not re.search(r'[\x00-\x1f]', scope.title), '标题不能包含换行或控制字符。')
    ws.require(scope.sources or scope.references, '请选择业务表格或知识库摘录。')
    ws.require(not re.search(r'[\x00-\x1f]', scope.department), '请检查部门名称。')
    origins = {s.startswith('sample-') for s in scope.sources}
    if scope.references:
        origins.add(False)
    ws.require(len(origins) == 1, '请分开使用示例和导入资料。')
    citations = knowledge.freeze(db, scope.references)
    evidence = ws.analysis(db, scope)
    brief = {
        'title': scope.title,
        'prompt': scope.prompt,
        'department': scope.department,
        'period': scope.period,
        'available': {k: ws.KINDS[k] for k in evidence},
    }
    # Public packets are explicit allowlists. No file paths, record identifiers, free-text columns or names.
    facts = {
        key: {
            k: e[k]
            for k in (
                'count',
                'headline',
                'insight',
                'headers',
                'table',
                'metrics',
                'note',
                'comparison',
                'period_change',
            )
            if k in e
        }
        for key, e in evidence.items()
    }
    priority = list(evidence)
    joint = sorted(
        combine(evidence),
        key=lambda item: sorted(priority.index(k) for k in item['keys']),
    )
    snapshot = {'brief': brief, 'facts': facts, 'joint': joint}
    if citations:
        brief['quote_keys'] = list(citations)
        snapshot['citations'] = citations  # Local only. Each outgoing stage uses a separate allowlist.
    return evidence, snapshot, digest([scope.sources, snapshot])


def checked_outline(row, value):
    snapshot = json.loads(row['snapshot'])
    return author.check_outline(value, snapshot['facts'], snapshot.get('citations', {}))


def run_row(db, tid):
    row = db.execute(
        """SELECT r.*,t.status,t.error,t.created_at,t.doc_id FROM author_runs r
                        JOIN tasks t ON t.id=r.task_id WHERE task_id=? AND t.owner=actor()""",
        (tid,),
    ).fetchone()
    ws.require(row, '找不到这项建报任务。', 404)
    return row


def steps(db, tid):
    return [
        dict(row, content=json.loads(row['content']))
        for row in db.execute(
            'SELECT seq,stage,round,content,finished,elapsed_ms FROM author_steps WHERE task_id=? ORDER BY seq',
            (tid,),
        )
    ]


def event(db, tid, role, text):
    db.execute(
        'INSERT INTO events(task_id,time,agent,message) VALUES(?,?,?,?)',
        (tid, now(), role, text),
    )


def authorize(engine, consent):
    ws.require(engine == 'local' or consent, '请核对模型发送范围并勾选确认。')


def router(store, wake):
    api = APIRouter(prefix='/api/author')

    @api.get('/local-model')
    def local_model():
        from office_flow.gateway import HandoffError
        from office_flow.ollama import installed, selected_model

        model = selected_model(store.root)
        try:
            installed(model, store.root)
        except HandoffError:
            return {'available': False, 'provider': 'ollama', 'model': model}
        return {'available': True, 'provider': 'ollama', 'model': model}

    @api.post('/resolve')
    def match(data: Prompt):
        with store.connection() as db:
            datasets = ws.current_sources(db)
        return resolve(data.prompt, datasets)

    @api.post('/preview')
    def preview(data: Scope):
        with store.connection() as db:
            evidence, snapshot, fingerprint = prepare(db, data)
        return {
            'snapshot': snapshot,
            'fingerprint': fingerprint,
            'sources': source_labels(evidence),
        }

    @api.post('/start', status_code=202)
    def start(data: Start):
        authorize(data.engine, data.consent)
        signature = digest(data.model_dump(exclude_defaults=True))
        request_id = f'{actor()}:{data.request_id}' if actor() else data.request_id
        with store.connection(write=True) as db:
            prior = db.execute(
                'SELECT task_id,signature FROM author_runs WHERE request_id=?',
                (request_id,),
            ).fetchone()
            if prior:
                ws.require(prior['signature'] == signature, '请求已改变，请重新预览。', 409)
                return {'id': prior['task_id']}
            evidence, snapshot, fingerprint = prepare(db, data)
            ws.require(data.fingerprint == fingerprint, '资料或需求发生变化，请重新预览。', 409)
            if data.preferences_version is not None:
                ws.require(data.engine in ('ai', 'ollama') and data.consent, '只有已确认的模型建报可使用个人偏好。')
                prefs = writing.preferences(db)
                ws.require(prefs.version == data.preferences_version, '写作偏好已经更新，请重新确认。', 409)
                snapshot['brief']['writing_preferences'] = writing.phrases(prefs)
            tid = uuid4().hex
            db.execute(
                "INSERT INTO tasks(id,prompt,scenario,status,created_at,owner) VALUES(?,?,'author','queued',?,actor())",
                (tid, data.prompt, now()),
            )
            db.execute(
                "INSERT INTO author_runs VALUES(?,?,?,?,?,?,NULL,'planner',1,1)",
                (
                    tid,
                    request_id,
                    signature,
                    data.engine,
                    ws.dump(snapshot),
                    ws.dump(evidence),
                ),
            )
            event(db, tid, 'manager', '已保存本次建报依据，等待规划大纲。')
        wake.set()
        return {'id': tid}

    @api.get('/{tid}')
    def detail(tid: str):
        with store.connection() as db:
            row = run_row(db, tid)
            result = {
                k: row[k]
                for k in (
                    'engine',
                    'stage',
                    'revision',
                    'round',
                    'status',
                    'error',
                    'doc_id',
                    'created_at',
                )
            }
            result.update(
                id=tid,
                snapshot=json.loads(row['snapshot']),
                sources=source_labels(json.loads(row['evidence'])),
                outline=json.loads(row['outline']) if row['outline'] else None,
                steps=steps(db, tid),
            )
            return result

    def resume(tid, data, approve):
        with store.connection(write=True) as db:
            row = run_row(db, tid)
            if row['stage'] != 'publish':
                authorize(row['engine'], data.consent)
            ws.require(
                row['revision'] == data.revision and row['status'] == ('awaiting' if approve else 'failed'),
                '任务已经变化，请重新查询。',
                409,
            )
            stage, outline = row['stage'], row['outline']
            if approve:
                try:
                    outline = ws.dump(checked_outline(row, data.outline))
                except ValidationError:
                    ws.require(False, '请检查章节标题、写作目标和引用资料。')
                except ValueError as exc:
                    ws.require(False, str(exc))
                stage = 'data'
            if row['engine'] in ('ai', 'ollama') and stage not in {'planner', 'publish'}:
                used = author.cited_keys(json.loads(outline)['sections'])
                ws.require(
                    not used or data.share_quotes,
                    '请单独确认将所列原文摘录发送给模型。',
                )
            db.execute(
                'UPDATE author_runs SET stage=?,outline=?,revision=revision+1 WHERE task_id=?',
                (stage, outline, tid),
            )
            db.execute("UPDATE tasks SET status='queued',error=NULL WHERE id=?", (tid,))
            event(
                db,
                tid,
                'manager',
                '大纲已确认，按此生成初稿。' if approve else '按用户要求从未完成的步骤继续。',
            )
        wake.set()
        return {'id': tid}

    @api.put('/{tid}/outline')
    def save_outline(tid: str, data: Approve):
        with store.connection(write=True) as db:
            row = run_row(db, tid)
            ws.require(
                row['revision'] == data.revision and row['status'] == 'awaiting',
                '大纲已变化，请重新查询。',
                409,
            )
            try:
                outline = checked_outline(row, data.outline)
            except ValueError as exc:
                ws.require(False, str(exc))
            db.execute(
                'UPDATE author_runs SET outline=?,revision=revision+1 WHERE task_id=?',
                (ws.dump(outline), tid),
            )
        return {'revision': data.revision + 1}

    @api.post('/{tid}/approve', status_code=202)
    def approve(tid: str, data: Approve):
        return resume(tid, data, True)

    @api.post('/{tid}/retry', status_code=202)
    def retry(tid: str, data: Command):
        return resume(tid, data, False)

    @api.post('/{tid}/local-copy')
    def local_copy(tid: str, data: Command):
        # A copy is a separate local job. Never reuse an old model approval or publish it silently.
        with store.connection(write=True) as db:
            row = run_row(db, tid)
            ws.require(not data.consent and not data.share_quotes, '本地起草无需模型授权。')
            ws.require(
                row['engine'] in ('ai', 'ollama')
                and row['status'] == 'failed'
                and row['stage'] != 'publish'
                and row['revision'] == data.revision,
                '任务已变化，请刷新后核对。',
                409,
            )
            key = f'local-copy:{tid}:{data.revision}'
            prior = db.execute('SELECT task_id FROM author_runs WHERE request_id=?', (key,)).fetchone()
            if prior:
                return {'id': prior['task_id']}
            snapshot = json.loads(row['snapshot'])
            brief = snapshot['brief']
            brief.pop('writing_preferences', None)
            outline = (
                json.loads(row['outline'])
                if row['outline']
                else author.local_outline(brief, snapshot.get('citations'))
            )
            new_id = uuid4().hex
            stamp = now()
            db.execute(
                "INSERT INTO tasks(id,prompt,scenario,status,created_at,owner) VALUES(?,?,'author','awaiting',?,actor())",
                (new_id, brief['prompt'], stamp),
            )
            db.execute(
                "INSERT INTO author_runs VALUES(?,?,?,'local',?,?,?,'approval',1,1)",
                (new_id, key, digest(key), ws.dump(snapshot), row['evidence'], ws.dump(outline)),
            )
            db.execute(
                "INSERT INTO author_steps VALUES(?,1,'planner',1,?,?,0)", (new_id, ws.dump(outline), stamp)
            )
            event(db, new_id, 'planner', '本地副本已保留资料快照，请确认章节与引用。未调用模型。')
            return {'id': new_id}

    return api


def source_labels(evidence):
    return {k: {'name': e['name'], 'sample': e['sample'], 'id': e['id']} for k, e in evidence.items()}


def execute(store, tid, emit):
    """Each durable step advances the cursor in the same transaction as its result.

    No SQLite transaction spans a gateway call. A crash leaves the current step
    unconfirmed. Store.start requires explicit user retry rather than replaying it.
    """
    while True:
        with store.connection() as db:
            row = run_row(db, tid)
            if row['status'] != 'running':
                return
            history = steps(db, tid)
        stage, attempt = row['stage'], row['round']
        snapshot = json.loads(row['snapshot'])
        outline = json.loads(row['outline']) if row['outline'] else None
        completed = {s['stage']: s['content'] for s in history}
        if stage == 'publish':
            finalize(store, tid, row, snapshot, completed)
            return
        emit(
            stage,
            author.STAGES[stage] + ' · ' + {'local':'本地规则','ollama':'本机 Ollama','ai':'OpenClaw'}[row['engine']],
            kind='started',
        )
        started = perf_counter()
        result = author.perform(
            tid,
            stage,
            row['engine'],
            snapshot,
            outline,
            completed,
            emit,
            saved_steps=len(history),
            directory=store.root,
        )
        elapsed = round((perf_counter() - started) * 1000)
        status, error = 'running', None
        follow = {
            'planner': 'approval',
            'data': 'writer',
            'writer': 'checker',
            'checker': 'manager',
            'manager': 'publish',
        }[stage]
        number = attempt
        if stage == 'planner':
            status = 'awaiting'
        elif stage in ('checker', 'manager') and not result['passed']:
            follow = 'writer'
            number += 1
            if attempt % 2 == 0:
                status = 'failed'
                error = '连续两轮未通过。请查看审核意见，确认后可从撰写步骤继续。'
        with store.connection(write=True) as db:
            db.execute(
                'INSERT INTO author_steps VALUES(?,?,?,?,?,?,?)',
                (
                    tid,
                    len(history) + 1,
                    stage,
                    attempt,
                    ws.dump(result),
                    now(),
                    elapsed,
                ),
            )
            db.execute(
                'UPDATE author_runs SET stage=?,round=?,revision=revision+1 WHERE task_id=?',
                (follow, number, tid),
            )
            db.execute('UPDATE tasks SET status=?,error=? WHERE id=?', (status, error, tid))
            event(
                db,
                tid,
                stage,
                author.STAGES[stage]
                + ('已退回，须修订。' if follow == 'writer' and stage != 'data' else '已保存。'),
            )
        if status != 'running':
            return


def finalize(store, tid, row, snapshot, completed):
    brief = snapshot['brief']
    evidence = json.loads(row['evidence'])
    sections = json.loads(row['outline'])['sections']
    approved = author.cited_keys(sections)
    citations = {k: v for k, v in snapshot.get('citations', {}).items() if k in approved}
    blocks = ws.validate_blocks(
        [ws.Section.model_validate(b) for b in completed['writer']['blocks']],
        evidence,
        brief['title'],
        citations,
    )
    if [(b['key'], b.get('cites', [])) for b in blocks] != [(s['key'], s.get('cites', [])) for s in sections]:
        raise ReportError('引用与确认的大纲不一致。')
    if not completed['checker']['passed'] or not completed['manager']['passed']:
        raise ReportError('尚未通过审核，无法生成报告。')
    with store.connection(write=True) as db:
        doc = ws.insert_doc(
            db,
            brief['title'],
            brief['department'],
            brief['period'],
            evidence,
            blocks,
            task=tid,
            citations=citations,
        )
        db.execute("UPDATE tasks SET status='completed',doc_id=? WHERE id=?", (doc['id'], tid))
        db.execute(
            "UPDATE author_runs SET stage='done',revision=revision+1 WHERE task_id=?",
            (tid,),
        )
        event(db, tid, 'manager', '草稿已保存，可进入编辑器复核。')
