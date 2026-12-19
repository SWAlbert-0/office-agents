"""Local team accounts. Only the browser receives raw session and invitation secrets."""

import hashlib
import re
import secrets
import time
from contextlib import contextmanager
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StrictBool,
    StringConstraints,
    ValidationError,
    model_validator,
)

from .identity import actor, as_actor, check_session

_COOKIE = 'office_session'
_HEADER = 'X-Office-Session'
_SESSION_SECONDS = 12 * 3600
_PUBLIC_POSTS = {'/api/bootstrap', '/api/join', '/api/login'}
_LOCAL_HOST = re.compile(r'(?:localhost|127\.0\.0\.1|\[::1\]|testserver)(?::([0-9]{1,5}))?')


def setup(store):
    with store.connection(write=True) as db:
        db.execute('''CREATE TABLE IF NOT EXISTS organization (
            id INTEGER PRIMARY KEY CHECK (id=1), name TEXT NOT NULL)''')
        db.execute('''CREATE TABLE IF NOT EXISTS members (
            id TEXT PRIMARY KEY, login TEXT COLLATE NOCASE NOT NULL UNIQUE, name TEXT NOT NULL,
            admin INTEGER NOT NULL, active INTEGER NOT NULL, salt BLOB NOT NULL, password_hash BLOB NOT NULL)''')
        db.execute('''CREATE TABLE IF NOT EXISTS sessions (
            token TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES members(id), expires INTEGER NOT NULL)''')
        db.execute('CREATE INDEX IF NOT EXISTS sessions_by_user ON sessions(user_id)')
        db.execute('''CREATE TABLE IF NOT EXISTS invites (
            id TEXT PRIMARY KEY, code_hash TEXT NOT NULL UNIQUE, expires INTEGER NOT NULL)''')
        db.execute('''CREATE TABLE IF NOT EXISTS auth_attempts (
            id TEXT PRIMARY KEY, target TEXT NOT NULL, created INTEGER NOT NULL)''')


class _Form(BaseModel):
    model_config = ConfigDict(extra='forbid', hide_input_in_errors=True)

    @model_validator(mode='wrap')
    @classmethod
    def validate_form(cls, data, handler):
        # Keep the default validation response from echoing a password, code or entire request.
        try:
            return handler(data)
        except ValidationError as exc:
            loc = exc.errors(include_input=False)[0]['loc']
            message = {
                'login': '账号须为 3 至 32 位，只能使用英文字母、数字、点、下划线和短横线。',
                'name': '请输入 1 至 32 个字符的姓名。',
                'space': '请输入 1 至 32 个字符的团队名称。',
                'password': '密码长度须为 10 至 128 个字符。',
                'current': '请输入当前密码。',
                'code': '请输入有效的邀请码。',
                'active': '请选择启用或停用。',
            }.get(loc[0] if loc else '', '请检查提交的账号信息。')
            raise HTTPException(422, message) from None


_Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32, pattern=r'^[^\x00-\x1f\x7f]+$')]
_Password = Annotated[SecretStr, Field(min_length=10, max_length=128)]


class _Login(_Form):
    login: str = Field(pattern=r'^[A-Za-z0-9._-]{3,32}$')
    password: _Password


class _Bootstrap(_Login):
    name: _Name
    space: _Name


class _Join(_Login):
    name: _Name
    code: SecretStr = Field(min_length=1, max_length=128)


class _ChangePassword(_Form):
    current: _Password
    password: _Password


class _Status(_Form):
    active: StrictBool


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _derive(password: SecretStr, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac('sha256', password.get_secret_value().encode(), salt, 600_000)


def _reserve_attempt(store, target):
    # Reserve before password work so concurrent guesses count too. Keep only failures for five minutes.
    attempt = uuid4().hex
    key = _digest(target.lower())
    with store.connection(write=True) as db:
        db.execute('DELETE FROM auth_attempts WHERE created<=unixepoch()-300')
        total, same = db.execute('SELECT count(*), count(*) FILTER (WHERE target=?) FROM auth_attempts', (key,)).fetchone()
        if total >= 40 or same >= 8:
            raise HTTPException(429, '尝试次数过多，请 5 分钟后再试。', headers={'Retry-After': '300'})
        db.execute('INSERT INTO auth_attempts VALUES (?,?,unixepoch())', (attempt, key))
    return attempt


@contextmanager
def _finish_attempt(store, attempt):
    # Commit the cleanup with the successful action, even when it revokes the current session.
    with store.connection(write=True) as db:
        yield db
        db.execute('DELETE FROM auth_attempts WHERE id=?', (attempt,))


def _same_origin(request: Request):
    hosts = request.headers.getlist('host')
    host = hosts[0].lower() if len(hosts) == 1 else ''
    match = _LOCAL_HOST.fullmatch(host)
    if not match or (match[1] and not 0 < int(match[1]) <= 65535):
        raise HTTPException(400, '请使用本机地址访问团队空间。')
    origins = request.headers.getlist('origin')
    if (origins and (len(origins) != 1 or origins[0].lower() != f"{request.scope['scheme']}://{host}")) or (
        request.headers.get('sec-fetch-site', 'none') not in {'same-origin', 'none'}
    ):
        raise HTTPException(403, '请从当前工作台发起请求。')


def _member(row):
    return {'id': row['id'], 'name': row['name'], 'login': row['login'], 'admin': bool(row['admin'])}


def _lookup(store, token):
    with store.connection() as db:
        return db.execute('''SELECT m.id, m.name, m.login, m.admin FROM sessions s JOIN members m ON m.id=s.user_id
                             WHERE s.token=? AND s.expires>unixepoch() AND m.active=1''', (token,)).fetchone()


def guard(store):
    async def authorize(request: Request):
        if not store.team:
            yield
            return
        _same_origin(request)
        path = request.scope['path']
        headers = request.headers.getlist(_HEADER)
        if request.method == 'POST' and path in _PUBLIC_POSTS:
            if headers != ['start']:
                raise HTTPException(403, '请从登录页发起请求。')
            yield
            return

        cookie = request.cookies.get(_COOKIE, '')
        token = _digest(cookie)
        user = await run_in_threadpool(_lookup, store, token) if cookie else None
        if user is None:
            if request.method != 'GET' or path != '/api/session':
                raise HTTPException(401, '请先登录团队空间。')
            request.state.user, request.state.csrf = None, ''
            yield
            return

        csrf = _digest('csrf:' + cookie)
        check_header = request.method not in {'GET', 'HEAD', 'OPTIONS'} or headers
        if check_header and (len(headers) != 1 or not secrets.compare_digest(headers[0].encode(), csrf.encode())):
            raise HTTPException(403, '登录状态已变化，请刷新页面后重试。')
        request.state.user, request.state.csrf = _member(user), csrf
        with as_actor(user['id'], token):
            yield

    return authorize


def _sign_in(db, uid, request, response):
    cookie = secrets.token_urlsafe(32)
    db.execute('DELETE FROM sessions WHERE expires<=unixepoch()')
    db.execute('INSERT INTO sessions(token,user_id,expires) VALUES (?,?,?)',
               (_digest(cookie), uid, int(time.time()) + _SESSION_SECONDS))
    response.set_cookie(_COOKIE, cookie, max_age=_SESSION_SECONDS, path='/api', httponly=True,
                        secure=request.scope['scheme'] == 'https', samesite='strict')
    return {'ok': True}


def _clear_cookie(request, response):
    response.delete_cookie(_COOKIE, path='/api', httponly=True, secure=request.scope['scheme'] == 'https',
                           samesite='strict')
    return {'ok': True}


def _require_admin(db):
    check_session(db)
    if not db.execute('SELECT 1 FROM members WHERE id=? AND admin=1 AND active=1', (actor(),)).fetchone():
        raise HTTPException(403, '只有团队管理员可以执行此操作。')


def router(store):
    api = APIRouter(prefix='/api')

    @api.get('/session')
    def session(request: Request):
        if not store.team:
            return {'team': False, 'setup': False, 'user': None, 'space': '', 'csrf': ''}
        with store.connection() as db:
            space = db.execute('SELECT name FROM organization WHERE id=1').fetchone()
        return {
            'team': True,
            'setup': space is None,
            'space': space['name'] if space else '',
            'user': request.state.user,
            'csrf': request.state.csrf,
        }

    if not store.team:
        return api

    def register(form, request, response):
        admin = isinstance(form, _Bootstrap)
        uid = uuid4().hex
        attempt = _reserve_attempt(store, 'bootstrap' if admin else 'join')
        salt = secrets.token_bytes(16)
        password_hash = _derive(form.password, salt)
        with _finish_attempt(store, attempt) as db:
            if admin:
                if db.execute('SELECT 1 FROM organization').fetchone():
                    raise HTTPException(409, '团队已创建，请登录或使用邀请码加入。')
                db.execute('INSERT INTO organization(id,name) VALUES (1,?)', (form.space,))
            else:
                code = _digest(form.code.get_secret_value().strip())
                if not db.execute('DELETE FROM invites WHERE code_hash=? AND expires>unixepoch()', (code,)).rowcount:
                    raise HTTPException(400, '邀请码无效、已使用或已过期。')
            if db.execute('SELECT 1 FROM members WHERE login=?', (form.login,)).fetchone():
                raise HTTPException(409, '该账号已被使用，请更换账号。')
            db.execute('''INSERT INTO members(id,login,name,admin,active,salt,password_hash)
                          VALUES (?,?,?,?,1,?,?)''', (uid, form.login, form.name, admin, salt, password_hash))
            return _sign_in(db, uid, request, response)

    @api.post('/bootstrap')
    def bootstrap(form: _Bootstrap, request: Request, response: Response):
        return register(form, request, response)

    @api.post('/join')
    def join(form: _Join, request: Request, response: Response):
        return register(form, request, response)

    @api.post('/login')
    def login(form: _Login, request: Request, response: Response):
        attempt = _reserve_attempt(store, 'login:' + form.login)
        with store.connection() as db:
            member = db.execute('SELECT id,salt,password_hash FROM members WHERE login=? AND active=1',
                                (form.login,)).fetchone()
        # Unknown and disabled accounts also incur the full password verification cost.
        digest = _derive(form.password, member['salt'] if member else bytes(16))
        if not member or not secrets.compare_digest(digest, member['password_hash']):
            raise HTTPException(401, '账号或密码不正确，或账号已停用。')
        with _finish_attempt(store, attempt) as db:
            if not db.execute('SELECT 1 FROM members WHERE id=? AND password_hash=? AND active=1',
                              (member['id'], digest)).fetchone():
                raise HTTPException(401, '账号状态已变化，请重新登录。')
            return _sign_in(db, member['id'], request, response)

    @api.post('/logout')
    def logout(request: Request, response: Response):
        with store.connection(write=True) as db:
            check_session(db)
            db.execute('DELETE FROM sessions WHERE token=?', (_digest(request.cookies[_COOKIE]),))
        return _clear_cookie(request, response)

    @api.post('/password')
    def password(form: _ChangePassword, request: Request, response: Response):
        attempt = _reserve_attempt(store, 'password:' + actor())
        with store.connection() as db:
            check_session(db)
            member = db.execute('SELECT salt,password_hash FROM members WHERE id=?', (actor(),)).fetchone()
        if not secrets.compare_digest(_derive(form.current, member['salt']), member['password_hash']):
            raise HTTPException(403, '当前密码不正确。')
        salt = secrets.token_bytes(16)
        digest = _derive(form.password, salt)
        with _finish_attempt(store, attempt) as db:
            check_session(db)
            db.execute('UPDATE members SET salt=?,password_hash=? WHERE id=?', (salt, digest, actor()))
            db.execute('DELETE FROM sessions WHERE user_id=?', (actor(),))
        return _clear_cookie(request, response)

    @api.get('/members')
    def members():
        with store.connection() as db:
            check_session(db)
            rows = db.execute('SELECT id,name,login,admin,active FROM members ORDER BY rowid')
            people = [dict(_member(row), active=bool(row['active'])) for row in rows]
            invites = []
            if any(m['id'] == actor() and m['admin'] for m in people):
                invites = [dict(row) for row in db.execute(
                    'SELECT id,expires FROM invites WHERE expires>unixepoch() ORDER BY rowid DESC')]
            return {'members': people, 'invites': invites}

    @api.post('/invites')
    def invite():
        with store.connection(write=True) as db:
            _require_admin(db)
            code, invitation = secrets.token_urlsafe(24), uuid4().hex
            expires = int(time.time()) + 24 * 3600
            db.execute('DELETE FROM invites WHERE expires<=unixepoch()')
            db.execute('INSERT INTO invites(id,code_hash,expires) VALUES (?,?,?)', (invitation, _digest(code), expires))
            return {'code': code, 'id': invitation, 'expires': expires}

    @api.delete('/invites/{id}')
    def revoke(id: str):
        with store.connection(write=True) as db:
            _require_admin(db)
            if not db.execute('DELETE FROM invites WHERE id=?', (id,)).rowcount:
                raise HTTPException(404, '邀请码不存在或已使用。')
        return {'ok': True}

    @api.put('/members/{id}')
    def update_member(id: str, form: _Status):
        with store.connection(write=True) as db:
            _require_admin(db)
            if id == actor() and not form.active:
                raise HTTPException(409, '不能停用自己的账号。')
            if not db.execute('UPDATE members SET active=? WHERE id=?', (form.active, id)).rowcount:
                raise HTTPException(404, '成员不存在。')
            if not form.active:
                db.execute('DELETE FROM sessions WHERE user_id=?', (id,))
        return {'ok': True}

    return api
