"""Local, immutable text sources. A reference always resolves to one exact passage."""

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import unicodedata
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field, StrictBool
from starlette.concurrency import run_in_threadpool

from . import accounts
from . import knowledge_bge as bge
from . import workspace as ws
from .identity import check_session, ensure_owner
from .store import now

MAX_FILE = 5 * 1024 * 1024
_PARSE = threading.BoundedSemaphore(1)
_ROOT = Path(__file__).resolve().parents[1]


class Reference(ws.Input):
    id: str = Field(pattern=r'^[0-9a-f]{32}$')
    quote: str = Field(min_length=1, max_length=480)


class Search(ws.Input):
    query: str = Field(default='', max_length=120)
    brief: str = Field(default='', max_length=1500)
    source: str = Field(default='', pattern=r'^(?:[0-9a-f]{32})?$')
    offset: int = Field(default=0, ge=0, le=2**31 - 1)
    mode: Literal['keyword', 'hybrid'] = 'keyword'
    consent: StrictBool = False


def setup(store):
    with store.connection(write=True) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS knowledge_sources (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, digest TEXT NOT NULL,
            added TEXT NOT NULL, count INTEGER NOT NULL, chars INTEGER NOT NULL,
            owner TEXT NOT NULL DEFAULT '', UNIQUE(owner,digest))""")
        ensure_owner(db, 'knowledge_sources')
        db.execute("""CREATE TABLE IF NOT EXISTS passages (
            idx INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE, source TEXT NOT NULL REFERENCES knowledge_sources(id),
            seq INTEGER NOT NULL, locator TEXT NOT NULL, body TEXT NOT NULL,
            UNIQUE(source,seq))""")
        # Content-free queries use the position index above. Full text only stores searchable tokens.
        db.execute('CREATE VIRTUAL TABLE IF NOT EXISTS passage_index USING fts5(terms, detail=none)')


# Process the untrusted binary outside the HTTP worker, without model credentials or a file on disk.
_READER = """
import json,sys
if sys.platform.startswith('linux'):
    import resource
    resource.setrlimit(resource.RLIMIT_AS,(512*1024**2,512*1024**2))
sys.path.insert(0,sys.argv[1])
from office_tools.passages import extract
try:
    result = extract(sys.argv[2],sys.stdin.buffer.read())
except ValueError as error:
    result = {'error':str(error)}
sys.stdout.buffer.write(json.dumps(result,ensure_ascii=False).encode('utf8'))
"""


def parse(name, raw):
    if not _PARSE.acquire(timeout=3):
        raise HTTPException(429, '另一份文档正在解析，请稍后重试。')
    try:
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper() in {'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'TMPDIR'}
        }
        result = subprocess.run(
            [sys.executable, '-I', '-B', '-X', 'utf8', '-c', _READER, str(_ROOT), name],
            input=raw,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=15,
            env=env,
            check=True,
        )
        parsed = json.loads(result.stdout)
        if isinstance(parsed, dict):
            raise HTTPException(422, parsed['error'])
        return parsed
    except (OSError, ValueError, subprocess.SubprocessError):
        raise HTTPException(422, '文档过于复杂、损坏或解析超时。请拆分文件或转为纯文本。') from None
    finally:
        _PARSE.release()


def fold(text):
    return unicodedata.normalize('NFKC', text).casefold()


def encode_pair(pair):
    return 'g' + pair.encode('utf8').hex()


def tokens(text):
    # A two-character index also works on Chinese sentences without spaces. Hex encodes punctuation
    # and keeps user-provided strings out of FTS query syntax. Exact matches are verified below.
    return {encode_pair(text[i : i + 2]) for i in range(len(text) - 1)}


def add(store, name, raw):
    digest = hashlib.sha256(raw).hexdigest()
    with store.connection() as db:
        prior = db.execute(
            'SELECT id,name,digest,added,count,chars FROM knowledge_sources WHERE owner=actor() AND digest=?',
            (digest,),
        ).fetchone()
        if prior:
            return dict(prior, duplicate=True)
    chunks = parse(name, raw)
    ws.require(chunks, '未提取到可引用的正文。扫描件请先识别文字。')
    with store.connection(write=True) as db:
        prior = db.execute(
            'SELECT id,name,digest,added,count,chars FROM knowledge_sources WHERE owner=actor() AND digest=?',
            (digest,),
        ).fetchone()
        if prior:
            return dict(prior, duplicate=True)
        sid = uuid4().hex
        db.execute(
            'INSERT INTO knowledge_sources(id,name,digest,added,count,chars,owner) VALUES(?,?,?,?,?,?,actor())',
            (
                sid,
                name,
                digest,
                now(),
                len(chunks),
                sum(len(p['text']) for p in chunks),
            ),
        )
        for i, p in enumerate(chunks, 1):
            row = db.execute(
                'INSERT INTO passages VALUES(NULL,?,?,?,?,?)',
                (uuid4().hex, sid, i, p['locator'], p['text']),
            )
            db.execute(
                'INSERT INTO passage_index(rowid,terms) VALUES(?,?)',
                (row.lastrowid, ' '.join(sorted(tokens(fold(p['text']))))),
            )
        return dict(
            db.execute(
                'SELECT id,name,digest,added,count,chars FROM knowledge_sources WHERE owner=actor() AND id=?',
                (sid,),
            ).fetchone(),
            duplicate=False,
        )


_FIELDS = 'p.id,p.source,p.seq,p.locator,p.body AS text,s.name,s.digest'
_JOIN = 'passages p JOIN knowledge_sources s ON p.source=s.id AND s.owner=actor()'


def _terms(query):
    terms = list(dict.fromkeys(fold(query).split()))
    ws.require(len(terms) <= 10, '一次最多搜索十个关键词，请用空格隔开。')
    return terms


def search(db, data):
    terms = _terms(data.query)
    db.create_function('folded', 1, fold, deterministic=True)
    grams = sorted({t for term in terms for t in tokens(term)})
    suggest = bool(data.brief and not terms)
    hints = []
    if suggest:
        # Rank brief overlap locally. A suggestion is never an approved reference.
        language = re.sub(
            r'请写|撰写|生成|工作报告|工作汇报|工作总结|报告|汇报|季度|分析|重点|核对|说明|情况|结合|建议|提出|[0-9]+',
            ' ',
            fold(data.brief),
        )
        pairs = dict.fromkeys(
            w[i : i + 2] for w in re.findall(r'[^\W_]{2,}', language) for i in range(len(w) - 1)
        )
        hints = list(pairs)[:96]
        grams = [encode_pair(pair) for pair in hints]
        if not grams:
            return {'items': [], 'next': None, 'hints': []}
    join, filters, args = _JOIN, [], []
    order = 's.rowid DESC,p.seq'
    if grams:
        join += ' JOIN passage_index ON passage_index.rowid=p.rowid'
        filters.append('passage_index MATCH ?')
        args.append((' OR ' if suggest else ' AND ').join(grams))
        order = 'passage_index.rank,' + order
    if data.source:
        filters.append('p.source=?')
        args.append(data.source)
    for term in terms:
        filters.append('instr(folded(p.body),?)>0')
        args.append(term)
    where = (' WHERE ' + ' AND '.join(filters)) if filters else ''
    rows = db.execute(
        f'SELECT {_FIELDS} FROM {join}{where} ORDER BY {order} LIMIT 13 OFFSET ?',
        (*args, data.offset),
    ).fetchall()
    return {
        'hints': hints,
        'items': [dict(r) for r in rows[:12]],
        'next': data.offset + 12 if len(rows) > 12 else None,
    }


def _authorized(db, ids):
    # Passage IDs are immutable UUIDs. Never use the reusable SQLite rowid for revalidation.
    slots = ','.join('?' for _ in ids)
    rows = db.execute(f'SELECT {_FIELDS} FROM {_JOIN} WHERE p.id IN ({slots})', tuple(ids))
    return {row['id']: dict(row) for row in rows}


def hybrid_search(store, data):
    ws.require(data.consent, '请先勾选本次本机语义检索授权。')
    terms = _terms(data.query)
    ws.require(terms and not data.brief and not data.offset, '语义检索仅支持手动输入的首次查询。')
    with store.connection() as db:
        check_session(db)
        where = 'WHERE p.source=?' if data.source else ''
        args = (data.source,) if data.source else ()
        rows = db.execute(
            f'SELECT p.id FROM {_JOIN} {where} ORDER BY s.rowid DESC,p.seq LIMIT ?',
            (*args, bge.MAX_CANDIDATES + 1),
        ).fetchall()
        if not rows:
            return dict(search(db, data), mode='keyword', fallback='empty')
        ids = [row['id'] for row in rows[:bge.MAX_CANDIDATES]]

    def load_candidates():
        with store.connection() as db:
            check_session(db)
            current = _authorized(db, ids)
            return {pid: current[pid]['text'] for pid in ids if pid in current}

    try:
        scores, stats = bge.rank(data.query, load_candidates)
    except bge.Unavailable:
        scores = None

    # No transaction spans the model call. Resolve both branches against one fresh snapshot.
    with store.connection() as db:
        check_session(db)
        result = search(db, data)
        if not scores:
            return dict(result, mode='keyword', fallback='unavailable' if scores is None else 'changed')
        current = _authorized(db, scores)
    related = []
    threshold = max(bge.MIN_SIMILARITY, max((scores[pid] for pid in current), default=0) - bge.MAX_GAP)
    for pid in sorted(scores, key=scores.get, reverse=True):
        if scores[pid] < threshold or len(related) == bge.MAX_RELATED:
            break
        if pid not in current:
            continue
        row = current[pid]
        text = fold(row['text'])
        # Keep exact paging intact, including literal hits beyond the current page.
        if not all(term in text for term in terms):
            related.append(dict(row, match='semantic'))
    result['items'].extend(related)
    stats.update(limited=len(rows) > len(ids), related=len(related))
    return dict(result, mode='hybrid', semantic=stats)


def freeze(db, refs):
    result = {}
    ws.require(len({ref.id for ref in refs}) == len(refs), '同一段落只可选一次。')
    for n, ref in enumerate(refs, 1):
        row = db.execute(f'SELECT {_FIELDS} FROM {_JOIN} WHERE p.id=?', (ref.id,)).fetchone()
        ws.require(row, '所选文档已移除，请重新检索。', 409)
        pos = row['text'].find(ref.quote)
        ws.require(
            pos >= 0 and row['text'].rfind(ref.quote) == pos,
            '引用内容与原段不符或有多处匹配，请重新选择完整语句。',
            409,
        )
        result[f'q{n}'] = dict(row, text=ref.quote, start=pos)
    return result


def router(store):
    api = APIRouter(prefix='/api/knowledge')

    @api.get('')
    def sources():
        with store.connection() as db:
            return [
                dict(r)
                for r in db.execute(
                    'SELECT id,name,digest,added,count,chars FROM knowledge_sources WHERE owner=actor() ORDER BY rowid DESC'
                )
            ]

    @api.post('/import')
    async def upload(request: Request, filename: str):
        ws.require(
            request.headers.get('content-type') == 'application/octet-stream',
            '请从知识库选择文档。',
        )
        ws.require(
            0 < len(filename) <= 150 and not re.search(r'[\\/\x00-\x1f\x7f]', filename),
            '请检查文档名称。',
        )
        ws.require(
            Path(filename).suffix.lower() in {'.md', '.txt', '.docx', '.pdf'},
            '支持 DOCX、PDF、Markdown 和 TXT 文档。',
        )
        raw = bytearray()
        async for chunk in request.stream():
            ws.require(len(raw) + len(chunk) <= MAX_FILE, '单份文档不能超过 5 MiB。', 413)
            raw.extend(chunk)
        ws.require(raw, '请选择含有文字的文件。')
        return await run_in_threadpool(add, store, filename, bytes(raw))

    @api.post('/search')
    def query(data: Search, request: Request):
        if data.mode == 'hybrid':
            # The team guard already checks origin. Require the same for a personal model call.
            if not store.team:
                accounts._same_origin(request)
            return hybrid_search(store, data)
        with store.connection() as db:
            return search(db, data)

    @api.get('/context/{pid}')
    def context(pid: str):
        with store.connection() as db:
            hit = db.execute(f'SELECT p.source,p.seq FROM {_JOIN} WHERE p.id=?', (pid,)).fetchone()
            ws.require(hit, '找不到原文，请检查资料是否仍在库中。', 404)
            return [
                dict(r)
                for r in db.execute(
                    f'SELECT {_FIELDS} FROM {_JOIN} WHERE p.source=? AND p.seq BETWEEN ? AND ? ORDER BY p.seq',
                    (hit['source'], hit['seq'] - 2, hit['seq'] + 2),
                )
            ]

    @api.delete('/{sid}')
    def remove(sid: str):
        with store.connection(write=True) as db:
            ws.require(
                db.execute('SELECT 1 FROM knowledge_sources WHERE owner=actor() AND id=?', (sid,)).fetchone(),
                '原文已移除。',
                404,
            )
            ws.require(
                not db.execute(
                    """SELECT 1 FROM author_runs a, json_each(a.snapshot,'$.citations') c
                          WHERE json_extract(c.value,'$.source')=? LIMIT 1""",
                    (sid,),
                ).fetchone(),
                '这份文档已被建报任务引用，需要保留原文供复核。',
                409,
            )
            db.execute(
                'DELETE FROM passage_index WHERE rowid IN (SELECT rowid FROM passages WHERE source=?)',
                (sid,),
            )
            db.execute('DELETE FROM passages WHERE source=?', (sid,))
            db.execute('DELETE FROM knowledge_sources WHERE owner=actor() AND id=?', (sid,))
        return {'removed': True}

    return api
