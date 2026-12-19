"""Team report grants and decisions. All transitions run under the revision write lock."""

import json
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .identity import actor
from .store import now


def setup(store):
    with store.connection(write=True) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS editors (
            doc_id TEXT NOT NULL, member TEXT NOT NULL, PRIMARY KEY(doc_id,member))""")
        db.execute("""CREATE TABLE IF NOT EXISTS decisions (
            doc_id TEXT NOT NULL, version INTEGER NOT NULL, reviewer TEXT NOT NULL,
            request TEXT NOT NULL, result TEXT, reply TEXT, PRIMARY KEY(doc_id,version))""")
        db.execute("""CREATE TABLE IF NOT EXISTS activity (
            doc_id TEXT NOT NULL, version INTEGER NOT NULL, member TEXT NOT NULL, action TEXT NOT NULL,
            target TEXT, note TEXT NOT NULL, stamp TEXT NOT NULL)""")
        db.execute('CREATE INDEX IF NOT EXISTS report_history ON activity(doc_id,member,action)')
        db.execute('CREATE INDEX IF NOT EXISTS my_edits ON editors(member)')
        db.execute('CREATE INDEX IF NOT EXISTS my_reviews ON decisions(reviewer)')


def record(db, did, version, action, target=None, note=''):
    if actor():
        db.execute(
            'INSERT INTO activity VALUES(?,?,actor(),?,?,?,?)', (did, version, action, target, note, now())
        )


# Share the exact same visibility rule between collection, detail, export and actions.
# Review access ends on return/withdrawal or when a new draft supersedes a signed copy.
_ACCESS = """WITH latest AS (
    SELECT d.id,d.department,d.period,d.owner,d.source_task,r.version,r.title,r.updated,r.status
    FROM documents d JOIN revisions r ON r.doc_id=d.id
    WHERE r.version=(SELECT MAX(version) FROM revisions WHERE doc_id=d.id)
), visible AS (
    SELECT l.*,m.name AS author,m.login AS author_login,
        CASE WHEN l.owner=actor() THEN 'owner' WHEN e.member IS NOT NULL THEN 'editor'
             WHEN q.reviewer=actor() AND l.status IN ('review','final') THEN 'reviewer' END AS role,
        q.reviewer,u.name AS reviewer_name,u.login AS reviewer_login,q.request,q.result,q.reply,q.version AS submitted
    FROM latest l JOIN members m ON m.id=l.owner
    LEFT JOIN editors e ON e.doc_id=l.id AND e.member=actor()
    LEFT JOIN decisions q ON q.doc_id=l.id AND q.version=(SELECT MAX(version) FROM decisions WHERE doc_id=l.id)
    LEFT JOIN members u ON u.id=q.reviewer
) SELECT * FROM visible WHERE role IS NOT NULL"""


def visible(db, did=None):
    query = _ACCESS + (' AND id=?' if did is not None else '') + ' ORDER BY updated DESC'
    for row in db.execute(query, (did,) if did is not None else ()):
        item = dict(row)
        if item['role'] != 'owner':
            item['source_task'] = None
        if item['status'] == 'draft' and item['result'] != 'return':
            for k in (
                'reviewer',
                'reviewer_name',
                'reviewer_login',
                'submitted',
                'request',
                'result',
                'reply',
            ):
                item[k] = None
        yield item


def access(db, did):
    row = next(visible(db, did), None)
    if not row:
        raise HTTPException(404, '未找到报告或当前账号无权访问。')
    return row


def review_changes(db, doc):
    """Only the same reviewer sees their prior return note and which current sections changed."""
    previous = db.execute(
        """SELECT q.version,q.reviewer,q.result,q.reply,r.title,r.blocks FROM decisions q
        JOIN revisions r ON r.doc_id=q.doc_id AND r.version=q.version
        WHERE q.doc_id=? AND q.version<? ORDER BY q.version DESC LIMIT 1""",
        (doc['id'], doc['version']),
    ).fetchone()
    if not previous or previous['reviewer'] != actor() or previous['result'] != 'return':
        return None

    def visible_parts(blocks):
        return {b['key']: (i, b['heading'], b['text'], b.get('cites', [])) for i, b in enumerate(blocks)}

    def design(version):
        row = db.execute('SELECT layout,exhibits FROM publications WHERE doc_id=? AND version=?',
                         (doc['id'], version)).fetchone()
        return tuple(row) if row else None

    old = visible_parts(json.loads(previous['blocks']))
    current = visible_parts(doc['blocks'])
    return {
        'version': previous['version'],
        'reply': previous['reply'],
        'title_changed': doc['title'] != previous['title'],
        **({'layout_changed': True} if design(previous['version']) != design(doc['version']) else {}),
        'removed': len(old.keys() - current.keys()),
        'keys': [k for k, v in current.items() if v != old.get(k)],
    }


def enrich(db, doc, info):
    did = doc['id']
    role = info['role']
    info['editable'] = role in {'owner', 'editor'} and info['status'] == 'draft'
    doc['team'] = info
    if role != 'owner':
        doc['source_task'] = None
        for entry in doc['evidence'].values():
            entry.pop('id', None)
            entry.pop('total', None)
        for citation in doc.get('citations', {}).values():
            for key in ('id', 'source', 'seq', 'start'):
                citation.pop(key, None)
    if role == 'reviewer':
        if info['status'] == 'review':
            info['changes'] = review_changes(db, doc)
        doc['history'] = doc['history'][:1]
        for block in doc['blocks']:
            block['comments'] = []
        if 'citations' in doc:
            used = {key for block in doc['blocks'] for key in block.get('cites', [])}
            doc['citations'] = {k: v for k, v in doc['citations'].items() if k in used}
        return
    info['editors'] = [
        dict(r)
        for r in db.execute(
            """SELECT m.id,m.name,m.login,m.active FROM editors e
        JOIN members m ON m.id=e.member WHERE e.doc_id=? ORDER BY m.name""",
            (did,),
        )
    ]
    info['activity'] = [
        dict(r)
        for r in db.execute(
            """SELECT a.version,a.action,a.stamp,a.note,
        m.name,m.login,t.name AS target,t.login AS target_login FROM activity a JOIN members m ON m.id=a.member
        LEFT JOIN members t ON t.id=a.target WHERE a.doc_id=? ORDER BY a.rowid DESC""",
            (did,),
        )
    ]
    if role == 'owner':
        info['contributors'] = [
            r[0]
            for r in db.execute(
                "SELECT DISTINCT member FROM activity WHERE doc_id=? AND action='save'", (did,)
            )
        ]


class Command(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    version: int = Field(ge=1, strict=True)


class Grant(Command):
    member: str = Field(min_length=1, max_length=64)
    allow: bool = Field(strict=True)


class Submit(Command):
    reviewer: str = Field(min_length=1, max_length=64)
    note: str = Field(default='', max_length=600)


class Decision(Command):
    action: Literal['approve', 'return', 'withdraw']
    note: str = Field(default='', max_length=600)


def current(db, did, version, role, status):
    info = access(db, did)
    if info['role'] != role:
        raise HTTPException(403, '当前账号无权执行此操作。')
    if info['version'] != version or info['status'] != status:
        raise HTTPException(409, '版本或审核状态已变化，请重新打开报告。')
    return info


def member(db, uid, *, active=True):
    row = db.execute('SELECT active FROM members WHERE id=?', (uid,)).fetchone()
    if actor() == uid or not row or (active and not row['active']):
        raise HTTPException(422, '请选择其他在用成员。')


def transition(db, did, version, status):
    # Copy title and blocks in SQL. Neither requester nor reviewer can replace the signed content.
    db.execute(
        """INSERT INTO revisions(doc_id,version,title,status,blocks,updated)
        SELECT doc_id,version+1,title,?,blocks,? FROM revisions WHERE doc_id=? AND version=?""",
        (status, now(), did, version),
    )
    db.execute('''INSERT INTO publications(doc_id,version,layout,exhibits)
        SELECT doc_id,version+1,layout,exhibits FROM publications WHERE doc_id=? AND version=?''', (did, version))
    return version + 1


def router(store):
    from .workspace import document, require

    api = APIRouter(prefix='/api/reports')

    @api.put('/{did}/editors')
    def grant(did: str, data: Grant):
        with store.connection(write=True) as db:
            info = access(db, did)
            require(info['role'] == 'owner', '仅作者可以管理协作权限。', 403)
            require(info['version'] == data.version, '报告版本已变化，请重新打开。', 409)
            member(db, data.member, active=data.allow)
            if data.allow:
                require(info['status'] == 'draft', '请在草稿阶段添加协作者。', 409)
                changed = db.execute('INSERT OR IGNORE INTO editors VALUES(?,?)', (did, data.member))
            else:
                changed = db.execute('DELETE FROM editors WHERE doc_id=? AND member=?', (did, data.member))
            if changed.rowcount:
                record(db, did, data.version, 'grant' if data.allow else 'revoke', data.member)
            return document(db, did)

    @api.post('/{did}/submit')
    def submit(did: str, data: Submit):
        with store.connection(write=True) as db:
            current(db, did, data.version, 'owner', 'draft')
            member(db, data.reviewer)
            doc = document(db, did)
            invalid = set(doc['team']['contributors']) | {m['id'] for m in doc['team']['editors']}
            require(data.reviewer not in invalid, '请指定未参与编辑的成员独立复核。', 422)
            require(not any(c['blocking'] for c in doc['checks']), '请先处理空白章节或缺失的引用。', 422)
            version = transition(db, did, data.version, 'review')
            db.execute(
                'INSERT INTO decisions VALUES(?,?,?,?,NULL,NULL)', (did, version, data.reviewer, data.note)
            )
            record(db, did, version, 'submit', data.reviewer, data.note)
            return document(db, did)

    @api.post('/{did}/decision')
    def decide(did: str, data: Decision):
        withdraw = data.action == 'withdraw'
        with store.connection(write=True) as db:
            info = current(db, did, data.version, 'owner' if withdraw else 'reviewer', 'review')
            require(
                withdraw or (info['reviewer'] == actor() and info['submitted'] == data.version),
                '仅指定审核人可作出决定。',
                403,
            )
            require(data.action != 'return' or data.note, '请写明需要修改的地方。')
            if data.action == 'approve':
                require(
                    not any(c['blocking'] for c in document(db, did)['checks']),
                    '尚有阻止定稿的问题，请退回修改。',
                )
            updated = db.execute(
                'UPDATE decisions SET result=?,reply=? WHERE doc_id=? AND version=? AND result IS NULL',
                (data.action, data.note, did, data.version),
            )
            require(updated.rowcount, '本轮审核已结束。', 409)
            status = 'final' if data.action == 'approve' else 'draft'
            version = transition(db, did, data.version, status)
            record(db, did, version, data.action, info['reviewer'] if withdraw else info['owner'], data.note)
            return {'version': version, 'status': status}

    return api
