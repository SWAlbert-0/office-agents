"""Private, unfinished editor snapshots. They never enter the report or authoring history."""

import json
from typing import Annotated, Literal

from fastapi import APIRouter, Path, Query
from pydantic import BaseModel, ConfigDict, Field

from office_flow.author import Chapter

from . import authoring, publication, reviews
from . import workspace as ws
from .identity import actor, check_session
from .store import now


def setup(store):
    # Each workspace already has its own SQLite file. Purge in the same transaction as a
    # lock or revocation, even if nobody visits the editor until after a subsequent grant.
    with store.connection(write=True) as db:
        db.execute('''CREATE TABLE IF NOT EXISTS recovery (
            owner TEXT NOT NULL, kind TEXT NOT NULL, target TEXT NOT NULL, base INTEGER NOT NULL,
            tab TEXT NOT NULL, seq INTEGER NOT NULL, updated TEXT NOT NULL, draft TEXT NOT NULL,
            PRIMARY KEY(owner,kind,target,base,tab))''')
        db.execute('CREATE INDEX IF NOT EXISTS recovery_target ON recovery(kind,target)')
        db.execute('''CREATE TRIGGER IF NOT EXISTS recovery_lock AFTER INSERT ON revisions
            WHEN NEW.status='final' OR (NEW.status='review' AND NOT EXISTS (
                SELECT 1 FROM revisions WHERE doc_id=NEW.doc_id AND version=NEW.version-1 AND status='review'
            )) BEGIN
            DELETE FROM recovery WHERE kind='report' AND target=NEW.doc_id; END''')
        db.execute('''CREATE TRIGGER IF NOT EXISTS recovery_confirm AFTER UPDATE OF status ON tasks
            WHEN OLD.status='awaiting' AND NEW.status!='awaiting' BEGIN
            DELETE FROM recovery WHERE kind='outline' AND target=NEW.id; END''')
        if store.team:
            db.execute('''CREATE TRIGGER IF NOT EXISTS recovery_revoke AFTER DELETE ON editors BEGIN
                DELETE FROM recovery WHERE kind='report' AND target=OLD.doc_id AND owner=OLD.member; END''')
            db.execute('''CREATE TRIGGER IF NOT EXISTS recovery_disable AFTER UPDATE OF active ON members
                WHEN NEW.active=0 BEGIN DELETE FROM recovery WHERE owner=NEW.id; END''')


class _Input(BaseModel):
    model_config = ConfigDict(extra='forbid')


# A partially typed title, an empty reference selection and the whitespace being edited
# must survive recovery. The normal save/approve routes still enforce all publication rules.
class _Block(ws.Section):
    model_config = ConfigDict(str_strip_whitespace=False)
    heading: str = Field(max_length=60)
    text: str = Field(max_length=65536)


class _Report(_Input):
    title: str = Field(max_length=120)
    blocks: list[_Block] = Field(min_length=1, max_length=16)
    layout: publication.Layout | None = None


class _Chapter(Chapter):
    model_config = ConfigDict(str_strip_whitespace=False)
    heading: str = Field(max_length=60)
    goal: str = Field(max_length=240)


class _Outline(_Input):
    sections: list[_Chapter] = Field(min_length=1, max_length=12)


class _Save(_Input):
    seq: int = Field(strict=True, ge=1, le=2**53 - 1)
    grant: int = Field(default=0, strict=True, ge=0)
    draft: _Report | _Outline


_Kind = Literal['report', 'outline']
_Tab = Annotated[str, Path(pattern=r'^[A-Za-z0-9_-]{12,64}$')]
_Base = Annotated[int, Path(ge=1, le=2**53 - 1)]


def _access(db, kind, target):
    check_session(db)
    if kind == 'outline':
        row = authoring.run_row(db, target)
        ws.require(row['status'] == 'awaiting', '大纲已锁定，请重新打开建报任务。', 409)
        return row['revision'], 0
    if actor():
        info = reviews.access(db, target)
        ws.require(info['role'] in {'owner', 'editor'} and info['status'] == 'draft', '报告已锁定或只读。', 403)
        # An old, still-open page cannot recreate a revoked snapshot after a re-grant.
        grant = 0
        if info['role'] == 'editor':
            grant = db.execute("""SELECT COUNT(*) FROM activity
                WHERE doc_id=? AND action='grant' AND target=actor()""", (target,)).fetchone()[0]
        return info['version'], grant
    row = db.execute('''SELECT version,status FROM revisions r JOIN documents d ON d.id=r.doc_id
        WHERE d.id=? AND d.owner=actor() ORDER BY version DESC LIMIT 1''', (target,)).fetchone()
    ws.require(row, '未找到报告。', 404)
    # The personal editor permits edits during self-review until finalization.
    ws.require(row['status'] != 'final', '报告已定稿。', 403)
    return row['version'], 0


def _validate(db, kind, target, draft):
    ws.require(isinstance(draft, _Report) == (kind == 'report'), '暂存类型与编辑内容不符。')
    if kind == 'outline':
        snapshot = json.loads(authoring.run_row(db, target)['snapshot'])
        sections, facts, quotes = draft.sections, snapshot['facts'], snapshot.get('citations', {})
        ws.require(all(set(s.uses) <= facts.keys() for s in sections), '大纲使用了本次任务以外的资料。')
    else:
        sections = draft.blocks
        facts = json.loads(db.execute('SELECT evidence FROM documents WHERE id=?', (target,)).fetchone()[0])
        pool = db.execute('SELECT pool FROM report_quotes WHERE doc_id=?', (target,)).fetchone()
        quotes = json.loads(pool[0]) if pool else {}
    keys = {s.key for s in sections}
    ws.require(len(keys) == len(sections) and keys.intersection(ws.KINDS) == set(facts), '请检查暂存章节。')
    ws.require(all(set(s.cites) <= quotes.keys() for s in sections), '引用超出当前范围。')


def router(store):
    api = APIRouter(prefix='/api/recovery')
    item = '/{kind}/{target}/{base}/{tab}'
    where = 'owner=actor() AND kind=? AND target=? AND base=? AND tab=?'

    @api.get('/{kind}/{target}')
    def index(kind: _Kind, target: str):
        with store.connection() as db:
            version, grant = _access(db, kind, target)
            rows = db.execute('''SELECT base,tab,seq,updated FROM recovery
                WHERE owner=actor() AND kind=? AND target=? ORDER BY updated DESC''', (kind, target))
            return {'version': version, 'grant': grant, 'items': [dict(row) for row in rows]}

    @api.put(item)
    def save(kind: _Kind, target: str, base: _Base, tab: _Tab, data: _Save):
        payload = data.draft.model_dump(exclude_unset=True)
        if isinstance(data.draft, _Report) and data.draft.layout:
            payload['layout'] = data.draft.layout.model_dump(exclude_none=True)
        draft = ws.dump(payload)
        ws.require(len(draft.encode()) <= ws.MAX_BYTES, '暂存内容过大，请拆分后保存。', 413)
        with store.connection(write=True) as db:
            version, grant = _access(db, kind, target)
            ws.require(grant == data.grant, '协作权限已变化，请重新打开报告。', 403)
            ws.require(base == version, '已有新版本，请保留本页并与新版比较。', 409)
            _validate(db, kind, target, data.draft)
            stamp = now()
            changed = db.execute('''INSERT INTO recovery VALUES(actor(),?,?,?,?,?,?,?)
                ON CONFLICT(owner,kind,target,base,tab) DO UPDATE SET
                    seq=excluded.seq,updated=excluded.updated,draft=excluded.draft
                WHERE excluded.seq>recovery.seq''', (kind, target, base, tab, data.seq, stamp, draft))
            ws.require(changed.rowcount, '这份暂存已有更新。', 409)
            return {'seq': data.seq, 'updated': stamp}

    @api.get(item)
    def read(kind: _Kind, target: str, base: _Base, tab: _Tab):
        with store.connection() as db:
            version, grant = _access(db, kind, target)
            row = db.execute(f'SELECT seq,updated,draft FROM recovery WHERE {where}',
                             (kind, target, base, tab)).fetchone()
            ws.require(row, '未找到这份暂存。', 404)
            return {'version': version, 'grant': grant, 'seq': row['seq'],
                    'updated': row['updated'], 'draft': json.loads(row['draft'])}

    @api.delete(item)
    def discard(kind: _Kind, target: str, base: _Base, tab: _Tab,
                through: int = Query(ge=1, le=2**53 - 1)):
        with store.connection(write=True) as db:
            _access(db, kind, target)
            key = (kind, target, base, tab)
            db.execute(f'DELETE FROM recovery WHERE {where} AND seq<=?', (*key, through))
            # A source tab may still be typing while a second tab compares or saves its copy.
            ws.require(not db.execute(f'SELECT 1 FROM recovery WHERE {where}', key).fetchone(),
                       '原标签页已有新修改，已保留更新的暂存。', 409)
            return {'ok': True}

    return api
