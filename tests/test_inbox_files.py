import hashlib
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main, skipUnless
from unittest.mock import patch

from office_tools import datasets, inbox_files
from office_tools.inbox_files import folder, read_table
from tests.test_datasets import _workbook

_OWNER = '0123456789abcdef' * 2


class InboxTest(TestCase):
    def setUp(self):
        runtime = Path(__file__).resolve().parents[1] / '.runtime'
        runtime.mkdir(exist_ok=True)
        self.root = Path(self.enterContext(TemporaryDirectory(dir=runtime, prefix='test_inbox_')))
        self.directory = self.root / 'inbox' / 'personal'
        self.directory.mkdir(parents=True)
        self.path = self.directory / 'secret.db'

    def database(self, sql='CREATE TABLE t(a); INSERT INTO t VALUES (1);'):
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript(sql)

    def rejected(self, filename, table='', owner=''):
        with self.assertRaisesRegex(ValueError, '[一-龥]') as caught:
            read_table(self.root, owner, filename, table)
        for private in ('secret', str(self.root), _OWNER):
            self.assertNotIn(private, str(caught.exception))

    def test_directory_and_owner_isolation(self):
        self.assertEqual(folder(''), 'inbox/personal')
        self.assertEqual(folder(_OWNER), 'inbox/' + _OWNER)
        path = self.directory / '报表.csv'
        path.write_bytes(b'a\n1')
        other = self.root / folder(_OWNER)
        self.rejected(path.name, owner=_OWNER)
        self.assertFalse(other.exists())
        other.mkdir()
        (other / path.name).write_bytes(b'a\n2')
        self.assertEqual(read_table(self.root, '', path.name)[0]['rows'], [['1']])
        self.assertEqual(read_table(self.root, _OWNER, path.name)[0]['rows'], [['2']])
        for owner in (None, 0, 'personal', _OWNER.upper(), _OWNER[:-1], _OWNER + '0', 'g' * 32, '../personal'):
            with self.subTest(owner=owner), self.assertRaises(ValueError):
                folder(owner)
            self.rejected(path.name, owner=owner)

    def test_shared_file_parser_and_raw_digest(self):
        for name, raw in [('服务 次数.CSV', '部门,数量\r\n甲,1\r\n'.encode('gb18030')),
                          ('2026-05.tsv', b'\xef\xbb\xbfa\tb\n1\t2\n'), ('记录(2).txt', b'a|b\n3|4\n'),
                          ('记录（1）.XLSX', _workbook())]:
            with self.subTest(name=name):
                path = self.directory / name
                path.write_bytes(raw)
                self.assertEqual(read_table(self.root, '', name),
                                 (datasets.parse_file(name, raw), hashlib.sha256(raw).hexdigest()))
                self.rejected(name, 't')

    def test_bad_path_format_and_parser_errors_are_safe(self):
        outside = self.directory.parent / 'secret.csv'
        outside.write_bytes(b'a\nsecret')
        for name in (None, 0, '', '.', '..', '../secret.csv', r'..\secret.csv', str(outside),
                     'D:secret.csv', 'secret:stream.csv', 'secret.csv\0.csv', 'secret.csv ', 'NUL.csv',
                     r'\\host\secret.csv', 'file:secret.db?mode=rw', 'secret.xls', 'secret.csv'):
            with self.subTest(name=name):
                self.rejected(name)
        for name, raw in [('secret.csv', b'a\n=secret'), ('secret.xlsx', b'secret'), ('secret.csv', b''),
                          ('secret.csv', b'a\n' + b'x' * (2 * 1024 * 1024))]:
            (self.directory / name).write_bytes(raw)
            self.rejected(name)
        (self.directory / 'directory.csv').mkdir()
        self.rejected('directory.csv')

    def test_hard_link_and_replaced_file(self):
        path = self.directory / 'secret.csv'
        path.write_bytes(b'a\n1')
        link = self.root / 'other.csv'
        link.hardlink_to(path)
        self.rejected(path.name)
        link.unlink()
        link.write_bytes(b'a\n2')
        opener = inbox_files._open_source

        def replace(name, flags):
            link.replace(path)
            return opener(name, flags)

        with patch.object(inbox_files, '_open_source', replace):
            self.rejected(path.name)

    def test_file_and_directory_symlinks(self):
        outside = self.root / 'secret.csv'
        outside.write_bytes(b'a\n1')
        try:
            (self.directory / outside.name).symlink_to(outside)
        except OSError as exc:
            self.skipTest(f'当前环境不能创建符号链接（{exc.errno}）')
        self.rejected(outside.name)
        (self.directory.parent / _OWNER).symlink_to(self.root, target_is_directory=True)
        self.rejected(outside.name, owner=_OWNER)
        (self.root / 'inbox').rename(self.root / 'old')
        (self.root / 'inbox').symlink_to(self.root / 'old', target_is_directory=True)
        (self.root / 'old' / 'personal' / 'data.csv').write_bytes(b'a\n1')
        self.rejected('data.csv')

    @skipUnless(os.name == 'nt', '需要 Windows 目录联接点')
    def test_windows_directory_junction(self):
        import _winapi

        target = self.root / 'outside'
        target.mkdir()
        (target / 'secret.csv').write_bytes(b'a\n1')
        junction = self.directory.parent / _OWNER
        _winapi.CreateJunction(str(target), str(junction))
        self.addCleanup(junction.rmdir)
        self.rejected('secret.csv', owner=_OWNER)

    @skipUnless(hasattr(os, 'mkfifo'), '需要支持 FIFO 的文件系统')
    def test_fifo(self):
        os.mkfifo(self.directory / 'secret.csv')
        self.rejected('secret.csv')

    def test_sqlite_one_table_normalization_and_source_unchanged(self):
        sql = '''CREATE TABLE unrelated(x); INSERT INTO unrelated VALUES ('secret');
                 CREATE TABLE "问卷 1"(部门 TEXT, 日期 TEXT, 编号 TEXT PRIMARY KEY, 评分 REAL, 数量 INT) WITHOUT ROWID;
                 INSERT INTO "问卷 1" VALUES (' 甲 ', '2026-05', '001', NULL, 0), ('乙', '2026-05', '002', 3, 5);'''
        for suffix in ('.db', '.SQLITE', '.sqlite3'):
            with self.subTest(suffix=suffix):
                self.path = self.path.with_suffix(suffix)
                self.database(sql)
                raw, mtime = self.path.read_bytes(), self.path.stat().st_mtime_ns
                table, digest = read_table(self.root, '', self.path.name, '问卷 1')
                self.assertEqual(digest, hashlib.sha256(raw).hexdigest())
                self.assertEqual(table, {'headers': ['部门', '日期', '编号', '评分', '数量'],
                                         'rows': [['甲', '2026-05', '001', '', '0'],
                                                  ['乙', '2026-05', '002', '3.0', '5']]})
                mapping = {'department': '部门', 'date': '日期', 'id': '编号', 'score': '评分'}
                data = datasets.normalize(table, 'surveys', mapping)
                self.assertEqual([record['score'] for record in data], [None, 3])
                self.assertEqual((self.path.read_bytes(), self.path.stat().st_mtime_ns), (raw, mtime))
                self.assertEqual(list(self.directory.iterdir()), [self.path])
                self.path.unlink()

    def test_sqlite_uses_only_read_only_memory_connection(self):
        self.database()
        select = inbox_files._select

        def check(db, table):
            self.assertEqual(db.execute('PRAGMA database_list').fetchall(), [(0, 'main', '')])
            self.assertEqual(db.execute('PRAGMA query_only').fetchone(), (1,))
            self.assertEqual(db.execute('PRAGMA trusted_schema').fetchone(), (0,))
            cursor = select(db, table)
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('SELECT * FROM main.sqlite_schema')
            return cursor

        with patch.object(sqlite3, 'connect', wraps=sqlite3.connect) as connect, patch.object(inbox_files, '_select', check):
            self.assertEqual(read_table(self.root, '', self.path.name, 't')[0]['rows'], [['1']])
            connect.assert_called_once_with(':memory:')

    def test_sqlite_only_named_ordinary_table(self):
        self.database('''CREATE TABLE "order"(a); INSERT INTO "order" VALUES (1);
                         CREATE VIEW v AS SELECT * FROM "order";
                         CREATE TABLE generated(a, b AS (a + 1)); INSERT INTO generated(a) VALUES (1);
                         CREATE TABLE pragma_table_list(name, type); INSERT INTO pragma_table_list VALUES ('v', 'table');''')
        for name in (None, '', 'v', 'generated', 'missing', 'main.order', 'sqlite_master', 'SQLITE_schema',
                     'pragma_table_info', 'order; DROP TABLE secret', 'order" JOIN secret --', 'order\x00'):
            with self.subTest(name=name):
                self.rejected(self.path.name, name)
        self.assertEqual(read_table(self.root, '', self.path.name, 'order')[0]['rows'], [['1']])

    def test_virtual_and_shadow_tables(self):
        try:
            self.database("CREATE VIRTUAL TABLE docs USING fts5(a); INSERT INTO docs VALUES ('secret');")
        except sqlite3.OperationalError as exc:
            if 'no such module' in str(exc):
                self.skipTest('本机 SQLite 未启用 FTS5')
            raise
        for name in ('docs', 'docs_content', 'docs_data'):
            self.rejected(self.path.name, name)

    def test_sqlite_journals_and_pending_writes(self):
        self.database()
        for suffix in ('-journal', '-wal', '-shm'):
            sidecar = self.path.with_name(self.path.name + suffix)
            sidecar.touch()
            self.rejected(self.path.name, 't')
            self.assertTrue(sidecar.exists())
            sidecar.unlink()
        with closing(sqlite3.connect(self.path)) as writer:
            writer.execute('UPDATE t SET a=42')
            self.rejected(self.path.name, 't')
            writer.rollback()
        self.assertEqual(read_table(self.root, '', self.path.name, 't')[0]['rows'], [['1']])
        with closing(sqlite3.connect(self.path)) as writer:
            self.assertEqual(writer.execute('PRAGMA journal_mode=WAL').fetchone()[0], 'wal')
        self.assertEqual(list(self.directory.iterdir()), [self.path])
        self.rejected(self.path.name, 't')

    def test_corrupt_or_incomplete_snapshot(self):
        self.database()
        raw = self.path.read_bytes()
        for content in (b'secret', raw[:100], raw[:-1], raw + b'extra', raw[:92] + b'abcd' + raw[96:],
                        raw[:100] + b'\xff' * (len(raw) - 100)):
            self.path.write_bytes(content)
            self.rejected(self.path.name, 't')

    def test_sqlite_validates_all_columns_and_rows(self):
        for schema, values in [('a', None), ('a', (None,)), ('a', ('  ',)), ('a', ('=secret',)),
                               ('a', ('@secret',)), ('a', ('secret\0',)), ('a', ('x' * 301,)),
                               ('a', (b'secret',)), ('a', (float('inf'),)), ('"=secret"', (1,)),
                               ('"a ", a', (1, 2)), ('"  "', (1,)),
                               (','.join(f'c{i}' for i in range(61)), (1,) * 61)]:
            with self.subTest(schema=schema, values=values):
                with closing(sqlite3.connect(self.path)) as db:
                    db.execute(f'CREATE TABLE t({schema})')
                    if values is not None:
                        db.execute('INSERT INTO t VALUES (' + ','.join('?' * len(values)) + ')', values)
                    db.commit()
                self.rejected(self.path.name, 't')
                self.path.unlink()

    def test_sqlite_row_and_expansion_limits(self):
        self.database('CREATE TABLE t(a)')
        with closing(sqlite3.connect(self.path)) as db:
            db.executemany('INSERT INTO t VALUES (?)', [(1,)] * 5000)
            db.commit()
            self.assertEqual(len(read_table(self.root, '', self.path.name, 't')[0]['rows']), 5000)
            db.execute('INSERT INTO t VALUES (2)')
            db.commit()
            self.rejected(self.path.name, 't')
            db.execute('DELETE FROM t WHERE a = 2')
            for i in range(3):
                db.execute(f"ALTER TABLE t ADD COLUMN c{i} TEXT DEFAULT '{'x' * 300}'")
            db.commit()
        self.rejected(self.path.name, 't')


if __name__ == '__main__':
    main()
