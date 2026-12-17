"""SQLite is the durable task queue. Only one worker runs in the local server."""

import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


class Store:
    def __init__(self, directory: Path):
        self.root = directory.resolve()
        self.database = self.root / "tasks.sqlite3"

    @contextmanager
    def connection(self, *, write=False):
        # Per-operation connections keep the HTTP thread pool separate from the worker.
        with closing(sqlite3.connect(self.database, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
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
            db.execute("CREATE INDEX IF NOT EXISTS by_task ON events(task_id)")
            # Do not replay a request which may already have consumed model credits.
            db.execute("""UPDATE tasks SET status='failed', error='服务重启，任务已中断，请重新提交。'
                          WHERE status IN ('queued', 'running')""")

    def submit(self, prompt: str, scenario: str) -> dict:
        task = {
            "id": uuid4().hex,
            "prompt": prompt,
            "scenario": scenario,
            "status": "queued",
            "created_at": now(),
        }
        with self.connection(write=True) as db:
            db.execute(
                """INSERT INTO tasks (id, prompt, scenario, status, created_at)
                          VALUES (:id, :prompt, :scenario, :status, :created_at)""",
                task,
            )
        return {**task, "events": []}

    def claim(self) -> sqlite3.Row | None:
        with self.connection(write=True) as db:
            row = db.execute("""SELECT id, scenario, prompt FROM tasks
                                WHERE status='queued' ORDER BY rowid LIMIT 1""").fetchone()
            if row:
                db.execute("UPDATE tasks SET status='running' WHERE id=?", (row["id"],))
            return row

    def emit(self, task_id: str, agent: str, message: str):
        with self.connection(write=True) as db:
            db.execute(
                "INSERT INTO events VALUES (?, ?, ?, ?)",
                (task_id, now(), agent, message),
            )

    def finish(
        self, task_id: str, *, markdown: str | None = None, error: str | None = None
    ):
        with self.connection(write=True) as db:
            db.execute(
                """UPDATE tasks SET status=?, markdown=?, error=?
                          WHERE id=? AND status='running'""",
                ("failed" if error else "completed", markdown, error, task_id),
            )

    def tasks(self, task_id: str | None = None) -> list[dict]:
        # Both queries share one snapshot even when a worker appends an event.
        with self.connection() as db:
            tasks = {}
            where = "WHERE id=?" if task_id is not None else ""
            params = (task_id,) if task_id is not None else ()
            for row in db.execute(
                f"SELECT * FROM tasks {where} ORDER BY rowid DESC", params
            ):
                task = {key: val for key, val in dict(row).items() if val is not None}
                tid = task["id"]
                tasks[tid] = task
                task["events"] = []
                if task["status"] == "completed":
                    extensions = (
                        ("md", "pdf") if task["scenario"] == "tech" else ("md",)
                    )
                    task["files"] = {
                        ext: f"/api/tasks/{tid}/files/report.{ext}"
                        for ext in extensions
                    }
            where = "WHERE task_id=?" if task_id is not None else ""
            for row in db.execute(
                f"SELECT * FROM events {where} ORDER BY rowid", params
            ):
                event = dict(row)
                tasks[event.pop("task_id")]["events"].append(event)
            return list(tasks.values())
