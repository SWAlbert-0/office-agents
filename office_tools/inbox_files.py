"""Read completed local exports delivered by trusted operators to an owner's inbox."""

import hashlib
import math
import os
import re
import sqlite3
import stat
from contextlib import ExitStack, closing
from pathlib import Path, PureWindowsPath

from . import datasets
from .datasets import _Invalid

_DATABASES = {'.sqlite', '.sqlite3', '.db'}
_FORMATS = _DATABASES | {'.csv', '.tsv', '.txt', '.xlsx'}
_CHANGED = '读取期间文件发生变化，请在投递完成后重试。'
_SNAPSHOT = '请提供已提交、已关闭且不含 WAL 或事务日志的独立 SQLite 快照。'


def folder(owner: str) -> str:
    """Return the relative drop directory without creating or listing it."""
    if not isinstance(owner, str) or (owner and not re.fullmatch('[0-9a-f]{32}', owner)):
        raise _Invalid('导入目录标识无效。')
    return 'inbox/' + (owner or 'personal')


def _reparse(info):
    return getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_nlink, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _check_source(path, database):
    # lstat also detects dangling links. On Windows reject junctions and other reparse points.
    for directory in (path.parents[2], path.parents[1], path.parent):
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or _reparse(info):
            raise _Invalid('请检查导入目录，不能使用链接。')
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or _reparse(info) or info.st_nlink != 1:
        raise _Invalid('请投递普通文件，不能使用链接。')
    if not 0 < info.st_size <= datasets._MAX_INPUT:
        raise _Invalid('请选择非空文件，文件大小不能超过 2 MiB。')
    if database:
        for suffix in ('-wal', '-shm', '-journal'):
            try:
                path.with_name(path.name + suffix).lstat()
            except FileNotFoundError:
                continue
            raise _Invalid(_SNAPSHOT)
    return info


def _open_source(name, flags):
    if os.name != 'posix':
        return os.open(name, flags)
    # Pin each directory while descending. Never follow a replacement link or block on a FIFO.
    path = Path(name)
    with ExitStack() as stack:
        parent = None
        for part in (path.parents[2], path.parents[1].name, path.parent.name):
            parent = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            stack.callback(os.close, parent)
        return os.open(path.name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)


def _snapshot(path, database):
    info = _check_source(path, database)
    before = _identity(info)
    with open(path, 'rb', opener=_open_source) as source:
        if _identity(os.fstat(source.fileno())) != before:
            raise _Invalid(_CHANGED)
        content = source.read(info.st_size + 1)
        if len(content) != info.st_size or _identity(os.fstat(source.fileno())) != before:
            raise _Invalid(_CHANGED)
    if _identity(_check_source(path, database)) != before:
        raise _Invalid(_CHANGED)
    return content


def _configure(db):
    db.execute('PRAGMA trusted_schema=OFF')
    db.execute('PRAGMA temp_store=MEMORY')
    db.execute('PRAGMA query_only=ON')
    db.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
    db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 128 * 1024)
    db.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, 128 * 1024)
    db.setlimit(sqlite3.SQLITE_LIMIT_COLUMN, datasets._MAX_COLUMNS)
    db.setlimit(sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 50)
    db.setlimit(sqlite3.SQLITE_LIMIT_VDBE_OP, 10000)
    # Cap work across schema inspection and the entire result, including rejected rows.
    remaining = 1000

    def stop():
        nonlocal remaining
        remaining -= 1
        return remaining <= 0

    db.set_progress_handler(stop, 1000)


def _select(db, table):
    # Check for a storage root before asking SQLite for metadata, which can initialize
    # virtual tables. Direct PRAGMAs cannot be shadowed by objects named pragma_*.
    stored = db.execute("SELECT 1 FROM main.sqlite_schema WHERE type='table' AND name=? AND rootpage>0",
                        (table,)).fetchone()
    info = stored and db.execute(f'PRAGMA main.table_list("{table}")').fetchone()
    if not info or info[:3] != ('main', table, 'table'):
        raise _Invalid('请指定快照中存在的普通数据表，不能使用视图、虚表或系统表。')
    columns = db.execute(f'PRAGMA main.table_xinfo("{table}")')
    if any(column[6] for column in columns):
        raise _Invalid('请将生成列或隐藏列另存为普通数据列。')

    def authorize(action, name, column, schema, source):
        if source is None and (action == sqlite3.SQLITE_SELECT or
                               (action == sqlite3.SQLITE_READ and schema == 'main' and name == table)):
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    db.set_authorizer(authorize)
    return db.execute(f'SELECT * FROM main."{table}" NOT INDEXED LIMIT ?', (datasets._MAX_ROWS + 1,))


def _text(value):
    if value is None:
        return ''
    if isinstance(value, bytes) or (isinstance(value, float) and not math.isfinite(value)):
        raise _Invalid('请将二进制或非有限数值转换为普通文本或数字。')
    return str(value)


def _sqlite(content, table):
    page_size = int.from_bytes(content[16:18], 'big')
    pages = int.from_bytes(content[28:32], 'big')
    if (not content.startswith(b'SQLite format 3\0') or content[18:20] != b'\x01\x01'
            or content[24:28] != content[92:96]
            or pages * (65536 if page_size == 1 else page_size) != len(content)):
        raise _Invalid(_SNAPSHOT)
    # SQLite gets only the verified bytes. It never opens the source or recovers its journal.
    with closing(sqlite3.connect(':memory:')) as db:
        db.deserialize(content)
        _configure(db)
        cursor = _select(db, table)
        headers = datasets._headers([column[0] for column in cursor.description])
        rows = []
        # ALTER TABLE defaults can expand a small on-disk record many times over.
        remaining = 2 * datasets._MAX_INPUT
        for number, record in enumerate(cursor, 2):
            if number > datasets._MAX_ROWS + 1:
                raise _Invalid('表头后最多允许 5000 行，请拆分数据表。')
            row = datasets._clean([_text(value) for value in record], number)
            remaining -= sum(map(len, row))
            if remaining < 0:
                raise _Invalid('数据表展开后的文本过多，请拆分数据表。')
            rows.append(row)
        if not any(any(row) for row in rows):
            raise _Invalid('请在表头下添加数据。')
        return {'headers': headers, 'rows': rows}


def read_table(root: Path, owner: str, filename: str, table: str = '') -> tuple[dict, str]:
    """Return a validated table and the SHA-256 of the exact source bytes used to parse it."""
    directory = folder(owner)
    if (not isinstance(filename, str) or not 1 <= len(filename) <= 180
            or not re.fullmatch(r'[\w（(][\w .（）()-]*', filename)
            or PureWindowsPath(filename).is_reserved() or Path(filename).suffix.lower() not in _FORMATS):
        raise _Invalid('请提供单个 CSV、TSV、TXT、XLSX、SQLite、SQLite3 或 DB 文件名，不含路径。')
    database = Path(filename).suffix.lower() in _DATABASES
    if database:
        if (not isinstance(table, str) or not re.fullmatch(r'\w[\w -]{0,127}', table)
                or table.lower().startswith('sqlite_')):
            raise _Invalid('请提供有效的 SQLite 普通表名。')
    elif table != '':
        raise _Invalid('仅 SQLite 文件可以指定表名。')
    try:
        content = _snapshot(Path(root) / directory / filename, database)
        data = _sqlite(content, table) if database else datasets.parse_file(filename, content)
        return data, hashlib.sha256(content).hexdigest()
    except _Invalid:
        raise
    except (OSError, sqlite3.Error, ValueError, TypeError, OverflowError, MemoryError, AttributeError):
        raise ValueError('无法读取导入文件，请检查文件权限、格式和大小，或重新投递完整快照。') from None
