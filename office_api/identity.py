"""The request and the queue worker each bind their own identity, never a form field."""

from contextlib import contextmanager
from contextvars import ContextVar

from fastapi import HTTPException

_identity = ContextVar('office_identity', default=('', ''))


def actor() -> str:
    return _identity.get()[0]


@contextmanager
def as_actor(uid: str, session_hash: str = ''):
    token = _identity.set((uid, session_hash))
    try:
        yield
    finally:
        _identity.reset(token)


def check_session(db):
    # The guard can precede an upload or a long parser call. Recheck after acquiring the lock.
    uid, session = _identity.get()
    if (
        session
        and not db.execute(
            """SELECT 1 FROM sessions s JOIN members m ON m.id=s.user_id
           WHERE s.token=? AND s.user_id=? AND s.expires>unixepoch() AND m.active=1""",
            (session, uid),
        ).fetchone()
    ):
        raise HTTPException(401, '登录已过期，请重新登录。')


def ensure_owner(db, table):
    # Old personal databases use the empty principal. Team storage is a separate file.
    if table not in {'tasks', 'sources', 'documents', 'templates', 'knowledge_sources'}:
        raise ValueError('unknown table')
    if 'owner' not in {row['name'] for row in db.execute(f'PRAGMA table_info({table})')}:
        db.execute(f"ALTER TABLE {table} ADD COLUMN owner TEXT NOT NULL DEFAULT ''")
    db.execute(f'CREATE INDEX IF NOT EXISTS {table}_by_owner ON {table}(owner)')
