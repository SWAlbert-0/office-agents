"""SQLite is the durable task queue. Only one worker runs in the local server."""

import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from . import continuation
from .identity import actor, check_session, ensure_owner


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


class Store:
    def __init__(self, directory: Path, *, team: bool = False):
        self.root = directory.resolve()
        self.team = team
        self.database = self.root / ('team-space.sqlite3' if team else 'tasks.sqlite3')

    @contextmanager
    def connection(self, *, write=False):
        # Per-operation connections keep the HTTP thread pool separate from the worker.
        with closing(sqlite3.connect(self.database, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.create_function('actor', 0, actor, deterministic=True)
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            if self.team and write:
                check_session(db)
            yield db

    def start(self):
        self.root.mkdir(parents=True, exist_ok=True)
        with self.connection(write=True) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY, prompt TEXT NOT NULL, scenario TEXT NOT NULL,
                status TEXT NOT NULL, created_at TEXT NOT NULL, markdown TEXT, error TEXT
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS events (
                task_id TEXT NOT NULL REFERENCES tasks(id), time TEXT NOT NULL,
                agent TEXT NOT NULL, message TEXT NOT NULL
            )""")
            # Preserve databases created by the original workbench. Older events have no details.
            if 'details' not in {row['name'] for row in db.execute('PRAGMA table_info(events)')}:
                db.execute('ALTER TABLE events ADD COLUMN details TEXT')
            columns = {row['name'] for row in db.execute('PRAGMA table_info(tasks)')}
            for name, kind in [('doc_id', 'TEXT'), ('base', 'INTEGER'), ('section', 'TEXT'), ('selection', 'TEXT')]:
                if name not in columns:
                    db.execute(f'ALTER TABLE tasks ADD COLUMN {name} {kind}')
            ensure_owner(db, 'tasks')
            continuation.setup(db)
            db.execute("CREATE INDEX IF NOT EXISTS by_task ON events(task_id)")
            # Do not replay a request which may already have consumed model credits.
            db.execute("""UPDATE tasks SET status='failed', error=CASE WHEN scenario='author'
                          THEN '服务重启，任务已中断。已保存的成果仍可使用，请核对后继续。'
                          WHEN EXISTS(SELECT 1 FROM handoff_steps WHERE task_id=tasks.id)
                          THEN '服务重启，任务已中断。已保存通过校验的步骤，请确认后继续。'
                          ELSE '服务重启，任务已中断，请重新提交。' END
                          WHERE status IN ('queued', 'running')""")

    def submit(self, prompt: str, scenario: str, *, doc_id=None, base=None, section=None, selection=None) -> dict:
        selection_json = json.dumps(selection, ensure_ascii=False) if selection else None
        task = {
            "id": uuid4().hex,
            "prompt": prompt,
            "scenario": scenario,
            "status": "queued",
            "created_at": now(),
        }
        with self.connection(write=True) as db:
            if doc_id:
                # A concurrent save between validating the quote and queueing must not incur a charge.
                latest = db.execute('''SELECT version,status FROM revisions JOIN documents d ON d.id=doc_id
                                      WHERE doc_id=? AND d.owner=actor() ORDER BY version DESC LIMIT 1''',
                                    (doc_id,)).fetchone()
                if not latest or latest['version'] != base or latest['status'] == 'final' or (self.team and latest['status'] != 'draft'):
                    return {'stale': True}
                active = db.execute("""SELECT id,prompt,selection FROM tasks WHERE doc_id=? AND section=? AND base=?
                                       AND status IN ('queued','running')""", (doc_id, section, base)).fetchone()
                if active:
                    if active['prompt'] != prompt or active['selection'] != selection_json:
                        return {'conflict': True}
                    return {'id': active['id']}
            db.execute(
                """INSERT INTO tasks (id, prompt, scenario, status, created_at, doc_id, base, section, selection, owner)
                   VALUES (:id, :prompt, :scenario, :status, :created_at, :doc_id, :base, :section, :selection, actor())""",
                dict(task, doc_id=doc_id, base=base, section=section, selection=selection_json),
            )
        return {**task, "events": []}

    def claim(self) -> sqlite3.Row | None:
        with self.connection(write=True) as db:
            if self.team:
                db.execute("""UPDATE tasks SET status='failed',error='提交账号已停用，任务未执行。'
                              WHERE status='queued' AND owner NOT IN (SELECT id FROM members WHERE active=1)""")
            row = db.execute("""SELECT id, scenario, prompt, doc_id, base, section, selection, owner FROM tasks
                                WHERE status='queued' ORDER BY rowid LIMIT 1""").fetchone()
            if row:
                db.execute("UPDATE tasks SET status='running' WHERE id=?", (row["id"],))
            return row

    def emit(self, task_id: str, agent: str, message: str, **details):
        with self.connection(write=True) as db:
            db.execute(
                'INSERT INTO events (task_id, time, agent, message, details) VALUES (?, ?, ?, ?, ?)',
                (task_id, now(), agent, message, json.dumps(details, ensure_ascii=False) if details else None),
            )

    def finish(
        self, task_id: str, *, markdown: str | None = None, error: str | None = None, keep_steps=False
    ):
        with self.connection(write=True) as db:
            if not keep_steps:
                db.execute('DELETE FROM handoff_steps WHERE task_id=?', (task_id,))
            db.execute(
                """UPDATE tasks SET status=?, markdown=?, error=?
                          WHERE id=? AND status='running'""",
                ("failed" if error else "completed", markdown, error, task_id),
            )

    def tasks(self, task_id: str | None = None) -> list[dict]:
        # Both queries share one snapshot even when a worker appends an event.
        with self.connection() as db:
            tasks = {}
            where = "WHERE id=?" if task_id is not None else "WHERE scenario NOT IN ('studio','author')"
            params = (task_id,) if task_id is not None else ()
            for row in db.execute(
                f'''SELECT *, (SELECT child FROM continuations WHERE original=tasks.id) AS continued_as,
                    (SELECT original FROM continuations WHERE child=tasks.id) AS continued_from,
                    CASE WHEN status='failed' THEN nullif((SELECT count(*) FROM handoff_steps
                         WHERE task_id=tasks.id),0) END AS saved_steps
                    FROM tasks {where} AND owner=actor() ORDER BY rowid DESC''', params
            ):
                task = {key: val for key, val in dict(row).items() if val is not None and key != 'owner'}
                if 'selection' in task:
                    task['selection'] = json.loads(task['selection'])
                tid = task["id"]
                tasks[tid] = task
                task["events"] = []
                if task["status"] == "completed" and task['scenario'] in ('tech', 'admin'):
                    extensions = (
                        ("md", "pdf") if task["scenario"] == "tech" else ("md",)
                    )
                    task["files"] = {
                        ext: f"/api/tasks/{tid}/files/report.{ext}"
                        for ext in extensions
                    }
            where = f'WHERE task_id IN (SELECT id FROM tasks {where} AND owner=actor())'
            for row in db.execute(
                f"SELECT * FROM events {where} ORDER BY rowid", params
            ):
                event = dict(row)
                task = tasks[event.pop('task_id')]
                details = json.loads(event.pop('details') or '{}')
                basis = details.pop('basis', None)
                if basis and task['status'] == 'completed':
                    task['basis'] = basis
                if details:
                    event['details'] = details
                if details.get('kind') == 'rejected' and task['status'] == 'failed':
                    task['rejection'] = event['message']
                task['events'].append(event)
            return list(tasks.values())
