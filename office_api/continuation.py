"""Owner-scoped continuations for interrupted quarterly reports and rewrite suggestions."""

import hashlib
import json
from datetime import UTC, datetime
from uuid import uuid4

from fastapi import HTTPException

from office_flow.gateway import Gateway, HandoffError
from office_flow.metrics import runtime


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS handoff_steps (
        task_id TEXT NOT NULL REFERENCES tasks(id), seq INTEGER NOT NULL,
        fingerprint TEXT NOT NULL, answer TEXT NOT NULL, PRIMARY KEY(task_id,seq))""")
    db.execute("""CREATE TABLE IF NOT EXISTS continuations (
        original TEXT PRIMARY KEY REFERENCES tasks(id), child TEXT UNIQUE NOT NULL REFERENCES tasks(id))""")


def resume(store, task_id):
    """One child per failure, including retries after an ambiguous HTTP response."""
    with store.connection(write=True) as db:
        task = db.execute('SELECT * FROM tasks WHERE id=? AND owner=actor()', (task_id,)).fetchone()
        if not task:
            raise HTTPException(404, '任务不存在。')
        previous = db.execute('SELECT child FROM continuations WHERE original=?', (task_id,)).fetchone()
        if previous:
            return previous['child']
        if task['status'] != 'failed' or task['scenario'] not in ('tech', 'admin', 'studio'):
            raise HTTPException(409, '请检查原任务的状态。')
        if not db.execute('SELECT 1 FROM handoff_steps WHERE task_id=?', (task_id,)).fetchone():
            raise HTTPException(409, '没有可以复用的步骤。请核对需求后重新提交。')
        if task['scenario'] == 'studio':
            latest = db.execute(
                """SELECT version,status FROM revisions JOIN documents d ON d.id=doc_id
                WHERE doc_id=? AND d.owner=actor() ORDER BY version DESC LIMIT 1""",
                (task['doc_id'],),
            ).fetchone()
            if (
                not latest
                or latest['version'] != task['base']
                or latest['status'] == 'final'
                or (store.team and latest['status'] != 'draft')
            ):
                raise HTTPException(409, '报告已变化，请重新选择要改写的内容。')
            active = db.execute(
                """SELECT 1 FROM tasks WHERE doc_id=? AND section=? AND base=?
                AND owner=actor() AND status IN ('queued','running')""",
                (task['doc_id'], task['section'], task['base']),
            ).fetchone()
        else:
            active = db.execute(
                """SELECT 1 FROM tasks WHERE prompt=? AND scenario=? AND owner=actor()
                AND status IN ('queued','running')""",
                (task['prompt'], task['scenario']),
            ).fetchone()
        if active:
            raise HTTPException(409, '相同范围已有任务在处理，请查看任务进度。')
        child = uuid4().hex
        db.execute(
            """INSERT INTO tasks(id,prompt,scenario,status,created_at,doc_id,base,section,selection,owner)
            SELECT ?,prompt,scenario,'queued',?,doc_id,base,section,selection,owner FROM tasks
            WHERE id=? AND owner=actor()""",
            (child, datetime.now(UTC).isoformat(timespec='milliseconds'), task_id),
        )
        db.execute('INSERT INTO continuations VALUES(?,?)', (task_id, child))
        db.execute(
            """INSERT INTO handoff_steps SELECT ?,seq,fingerprint,answer
            FROM handoff_steps WHERE task_id=?""",
            (child, task_id),
        )
        db.execute('DELETE FROM handoff_steps WHERE task_id=?', (task_id,))
    return child


class SavedGateway(Gateway):
    """Replay only the exact prefix that passed receipt, tool and business validation.

    Resumed calls receive a new task id. A reused answer is a local checkpoint, never
    reported as a new model receipt. No transaction remains open during inference.
    """

    def __init__(self, store, task, emit):
        super().__init__(task['id'], emit, progress=emit)
        self.store = store
        self.scope = [
            1,
            runtime(self.root, self.port),
            self.compact_relay,
            task['scenario'],
            task['prompt'],
            task['doc_id'],
            task['base'],
            task['section'],
            task['selection'],
        ]
        with store.connection() as db:
            self.saved = {
                r['seq']: r for r in db.execute('SELECT * FROM handoff_steps WHERE task_id=?', (self.task,))
            }

    def _step(self, seq, target, materials, invoke, validate):
        raw = json.dumps([self.scope, materials], ensure_ascii=False, sort_keys=True, separators=(',', ':'))
        fingerprint = hashlib.sha256(raw.encode()).hexdigest()
        if self.saved:
            step = self.saved.pop(seq, None)
            if step is None or step['fingerprint'] != fingerprint or not validate(step['answer']):
                raise HandoffError(category='checkpoint')
            self.progress(target, '已复用原任务通过校验的步骤。', kind='reused', step=seq)
            return step['answer']
        result = invoke()
        if target == 'manager' and seq and result != 'ACCEPT':
            # Do not allow a restart between a definitive refusal and task finalization
            # to turn the same draft into another approval request.
            with self.store.connection(write=True) as db:
                db.execute('DELETE FROM handoff_steps WHERE task_id=?', (self.task,))
            return result
        with self.store.connection(write=True) as db:
            db.execute('INSERT INTO handoff_steps VALUES(?,?,?,?)', (self.task, seq, fingerprint, result))
        return result

    def parse_request(self, prompt, expected):
        parse = super().parse_request
        return self._step(
            0, 'manager', [prompt, expected], lambda: parse(prompt, expected), lambda s: bool(s.strip())
        )

    def relay(
        self, sender, target, title, instruction, payload, validate=lambda x: True, *, structured=False
    ):
        seq = self.seq + 1
        relay = super().relay

        def call():
            args = (sender, target, title, instruction, payload, validate)
            return relay(*args, structured=structured) if structured else relay(*args)

        result = self._step(
            seq,
            target,
            [sender, target, title, instruction, payload, structured, self.course],
            call,
            validate,
        )
        self.seq = seq
        return result
