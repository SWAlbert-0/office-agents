"""Private ledger connections. A successful refresh appends a full source snapshot."""

import hashlib
import json
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field, ValidationError
from starlette.concurrency import run_in_threadpool

from office_tools import cycles, inbox_files
from office_tools.datasets import normalize, parse_file

from . import workspace as ws
from .identity import actor
from .workspace import dump, require


def setup(store):
    with store.connection(write=True) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS feeds (
            id TEXT PRIMARY KEY, owner TEXT NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL,
            mapping TEXT NOT NULL, filename TEXT NOT NULL, tab TEXT NOT NULL, version INTEGER NOT NULL,
            UNIQUE(owner,name))""")
        db.execute("""CREATE TABLE IF NOT EXISTS feed_versions (
            feed TEXT NOT NULL, version INTEGER NOT NULL, source TEXT NOT NULL UNIQUE,
            digest TEXT NOT NULL, daily INTEGER NOT NULL, PRIMARY KEY(feed,version))""")


class Location(ws.Input):
    filename: str = Field(min_length=1, max_length=150, pattern=r'^[^\\/\x00-\x1f]+$')
    tab: str = Field(default='', max_length=100)


class Settings(ws.Input):
    name: str = Field(min_length=1, max_length=50, pattern=r'^[^\x00-\x1f]+$')
    kind: Literal['projects', 'surveys', 'services', 'attendance']
    mapping: dict[str, str] = Field(max_length=6)


class Local(Settings, Location):
    digest: str = Field(pattern='^[a-f0-9]{64}$')


class Version(ws.Input):
    version: int = Field(ge=1, strict=True)


_SELECT = """SELECT f.*, v.source, v.digest, v.daily, s.info, s.name AS file, s.added
             FROM feeds f JOIN feed_versions v ON f.id=v.feed AND f.version=v.version
             JOIN sources s ON s.id=v.source AND s.owner=f.owner WHERE f.owner=actor()"""


def _item(row):
    info = dict(row)
    info.pop('owner')
    info.update(json.loads(info.pop('info')))
    info['mapping'] = json.loads(info['mapping'])
    return info


def listing(db):
    return [_item(r) for r in db.execute(_SELECT + ' ORDER BY f.rowid DESC')]


def get(db, fid):
    row = db.execute(_SELECT + ' AND f.id=?', (fid,)).fetchone()
    require(row, '未找到数据连接。', 404)
    return _item(row)


def check_owner(db, store):
    if store.team:
        require(
            db.execute('SELECT 1 FROM members WHERE id=actor() AND active=1').fetchone(), '账号已停用。', 403
        )


def _read(store, filename, tab):
    try:
        return inbox_files.read_table(store.root, actor(), filename, tab)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


def _parse(raw, filename):
    try:
        return parse_file(filename, raw), hashlib.sha256(raw).hexdigest()
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


def _prepare(data, content, filename):
    table, digest = content
    try:
        rows = normalize(table, data['kind'], data['mapping'])
        daily = cycles.day_precision(table, data['mapping'])
    except ValueError as exc:
        raise HTTPException(422, '请核对列名和数据。' + str(exc)) from None
    require(set(data['mapping']) == set(rows[0]), '请只配置所选业务需要的字段。')
    require(
        all(abs(n) <= 10**12 for row in rows for n in row.values() if isinstance(n, int)),
        '单项数量不能超过一万亿，请核对单位。',
    )
    return filename, rows, digest, daily


def _save(db, data, prepared):
    filename, rows, digest, daily = prepared
    fid = data['id']
    if data['version']:
        current = get(db, fid)
        if current['digest'] == digest:
            return dict(current, changed=False)
        require(current['version'] == data['version'], '连接已有新版，请刷新后重新确认。', 409)
    else:
        require(
            not db.execute('SELECT 1 FROM feeds WHERE name=? AND owner=actor()', (data['name'],)).fetchone(),
            '已有同名连接，请换一个名称。',
            409,
        )
        db.execute(
            'INSERT INTO feeds VALUES(?,actor(),?,?,?,?,?,0)',
            (
                fid,
                data['name'],
                data['kind'],
                dump(data['mapping']),
                data.get('filename', ''),
                data.get('tab', ''),
            ),
        )
    version = data['version'] + 1
    sid = uuid4().hex
    ws.add_source(
        db, sid, filename, data['kind'], rows, edition={'feed': fid, 'version': version, 'name': data['name']}
    )
    db.execute('INSERT INTO feed_versions VALUES(?,?,?,?,?)', (fid, version, sid, digest, daily))
    db.execute('UPDATE feeds SET version=? WHERE id=? AND owner=actor()', (version, fid))
    return dict(get(db, fid), changed=True)


def prepare_sync(store, data):
    require(data['filename'], '此连接需选择文件更新。')
    return _prepare(data, _read(store, data['filename'], data['tab']), data['filename'])


def synchronize(db, items):
    # The caller has finished all filesystem work before opening the write transaction.
    for item, prepared in items:
        if prepared is not None:
            _save(db, item, prepared)
        else:
            require(get(db, item['id'])['version'] == item['version'], '数据刚刚更新，请重新核对。', 409)


def router(store):
    api = APIRouter(prefix='/api/feeds')

    @api.get('')
    def index():
        with store.connection() as db:
            return {'items': listing(db), 'folder': inbox_files.folder(actor()) + '/'}

    @api.post('/inspect')
    def inspect(location: Location):
        table, digest = _read(store, location.filename, location.tab)
        return {
            'headers': table['headers'],
            'rows': table['rows'][:8],
            'count': len(table['rows']),
            'digest': digest,
        }

    def create(data, content, filename):
        settings = dict(data.model_dump(), id=uuid4().hex, version=0)
        prepared = _prepare(settings, content, filename)
        with store.connection(write=True) as db:
            return _save(db, settings, prepared)

    @api.post('/local')
    def local(data: Local):
        content = _read(store, data.filename, data.tab)
        require(data.digest == content[1], '预览后文件已改变，请重新读取。', 409)
        return create(data, content, data.filename)

    @api.post('/upload')
    async def upload(request: Request, filename: str, settings: str):
        try:
            data = Settings.model_validate_json(settings)
        except ValidationError:
            raise HTTPException(422, '请填写连接名称并检查字段映射。') from None
        raw = await ws.read_upload(request, filename)
        content = await run_in_threadpool(_parse, raw, filename)
        return await run_in_threadpool(create, data, content, filename)

    @api.get('/{fid}')
    def versions(fid: str):
        with store.connection() as db:
            data = get(db, fid)
            data['history'] = [
                dict(r)
                for r in db.execute(
                    """SELECT v.version,v.digest,v.source,s.name,s.added,
                json_extract(s.info,'$.count') AS count, json_extract(s.info,'$.end') AS end
                FROM feed_versions v JOIN sources s ON s.id=v.source
                WHERE v.feed=? AND s.owner=actor() ORDER BY v.version DESC""",
                    (fid,),
                )
            ]
            return data

    def checked(fid, version):
        with store.connection() as db:
            data = get(db, fid)
            require(data['version'] == version, '连接已有新版，请刷新后重新确认。', 409)
            return data

    @api.post('/{fid}/sync')
    def sync(fid: str, command: Version):
        data = checked(fid, command.version)
        prepared = prepare_sync(store, data)
        with store.connection(write=True) as db:
            return _save(db, data, prepared)

    @api.post('/{fid}/upload')
    async def replace(fid: str, request: Request, filename: str, version: int):
        data = await run_in_threadpool(checked, fid, version)
        require(not data['filename'], '投递目录连接请在原位置更新后同步。')
        raw = await ws.read_upload(request, filename)
        content = await run_in_threadpool(_parse, raw, filename)
        prepared = await run_in_threadpool(_prepare, data, content, filename)
        with store.connection(write=True) as db:
            return _save(db, data, prepared)

    return api
