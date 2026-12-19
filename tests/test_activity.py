"""Read-only activity coverage. All tasks and session tokens belong to disposable stores."""

import hashlib
import json
import secrets
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Event
from unittest.mock import patch

from fastapi.testclient import TestClient

from office_api import activity
from office_api.identity import as_actor
from office_api.main import create_app
from office_api.store import Store, now


def frames(response):
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: ')]


class ActivityTests(unittest.TestCase):
    def setup_store(self, team=False):
        root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).parent)))
        self.client = self.enterContext(TestClient(create_app(data_dir=root, team=team)))
        self.store = Store(root, team=team)
        self.headers = {}
        if team:
            cookie = secrets.token_hex(20)
            token = hashlib.sha256(cookie.encode()).hexdigest()
            self.headers = {'X-Office-Session': hashlib.sha256(('csrf:' + cookie).encode()).hexdigest()}
            with self.store.connection(write=True) as db:
                db.execute("INSERT INTO members VALUES('owner','a','测试',1,1,X'',X'')")
                db.execute("INSERT INTO sessions VALUES(?,'owner',unixepoch()+600)", (token,))
            self.client.cookies.set('office_session', cookie)
        with as_actor('owner' if team else ''):
            self.tid = self.store.submit('PRIVATE_PROMPT', 'tech')['id']
        self.url = f'/api/tasks/{self.tid}/activity'

    def test_task_cursor_filtering_and_tool_contract(self):
        self.setup_store()
        get = lambda after: self.client.get(self.url, params={'after': after}).json()
        self.assertEqual(get(0)['status'], 'queued')
        self.store.claim()
        self.store.emit(self.tid, 'manager', 'PRIVATE_TOKEN', kind='sent', title='PRIVATE_TITLE',
                        target='writer', attempt=2, step=3, receipt='PRIVATE_RECEIPT', session='PRIVATE_KEY')
        other = self.store.submit('private', 'admin')['id']
        self.store.emit(other, 'data', 'other', kind='metric', metric='满意度', value='80%')
        self.store.emit(self.tid, 'writer', 'PRIVATE_DRAFT', kind='received', relay_ms=33085, prepare_ms=0)
        self.store.emit(self.tid, 'data', 'PRIVATE_ROWS', kind='business_tool', target='data',
                        tool='office_calculate', status='ok', elapsed_ms=2, payload='PRIVATE_INPUT')
        self.store.emit(self.tid, 'checker', 'PRIVATE_RAW', kind='business_tool', target='checker',
                        tool='office_verify', status='mismatch')
        self.store.emit(self.tid, 'manager', 'PRIVATE_VALUE', kind='business_tool', target='writer',
                        tool='office_verify', status='ok')
        self.store.emit(self.tid, 'data', 'PRIVATE_TEXT', kind='metric', metric='出勤率', value='PRIVATE_VALUE')
        self.store.emit(self.tid, 'checker', '审核退回：出勤率写为 90%，核算结果为 98%。', kind='rejected', round=1)
        self.store.emit(self.tid, 'checker', '审核退回：PRIVATE_TEXT', kind='rejected', round=2)
        self.store.emit(self.tid, 'manager', 'PRIVATE_PATH', kind='exported', basis={'rows': ['PRIVATE_ROWS']})
        packet = get(0)
        self.assertEqual(packet['status'], 'running')
        self.assertEqual(packet['seq'], 9)
        self.assertNotIn('PRIVATE', str(packet))
        self.assertNotIn('80%', str(packet))
        self.assertEqual([e['seq'] for e in packet['events']], list(range(1, 10)))
        details = [e['details'] for e in packet['events']]
        self.assertEqual(details[0], {'kind': 'sent', 'target': 'writer', 'attempt': 2, 'step': 3})
        self.assertEqual(details[1]['relay_ms'], 33085)
        self.assertEqual(details[2]['tool'], 'office_calculate')
        self.assertEqual(details[3]['status'], 'mismatch')
        self.assertEqual(details[4]['kind'], 'recorded')
        self.assertNotIn('value', details[5])
        self.assertEqual(details[6]['verified'], '98%')
        self.assertEqual(get(4)['events'], packet['events'][4:])
        self.assertEqual(get(9)['events'], [])
        self.store.finish(self.tid, markdown='PRIVATE_REPORT')
        response = self.client.get(self.url + '/stream?after=4', headers={'Last-Event-ID': '9'})
        self.assertTrue(response.headers['content-type'].startswith('text/event-stream'))
        self.assertEqual(response.headers['cache-control'], 'no-store')
        self.assertNotIn('PRIVATE', response.text)
        self.assertEqual(frames(response), [dict(packet, status='completed', events=[])])
        self.assertEqual(self.client.get(self.url + '?after=-1').status_code, 422)
        self.assertEqual(self.client.get(self.url + '/stream', headers={'Last-Event-ID': 'x'}).status_code, 422)
        self.assertEqual(self.client.get('/api/tasks/missing/activity').status_code, 404)

    def test_author_stage_snapshots_and_pagination(self):
        self.setup_store()
        with self.store.connection(write=True) as db:
            db.execute("UPDATE tasks SET scenario='author',status='awaiting' WHERE id=?", (self.tid,))
            db.execute("INSERT INTO author_runs VALUES(?, 'req', 'sig', 'ai', 'PRIVATE', 'PRIVATE', NULL, 'approval', 2, 1)", (self.tid,))
        self.store.emit(self.tid, 'planner', '规划大纲已保存。')
        approval = frames(self.client.get(self.url + '/stream'))[0]
        self.assertEqual((approval['status'], approval['stage'], approval['revision']), ('awaiting', 'approval', 2))
        self.assertEqual(approval['events'][0]['details']['kind'], 'checkpoint')
        self.assertNotIn('PRIVATE', str(approval))
        with self.store.connection(write=True) as db:
            db.execute("UPDATE tasks SET status='completed' WHERE id=?", (self.tid,))
            db.execute("UPDATE author_runs SET stage='done',round=2,revision=11 WHERE task_id=?", (self.tid,))
        self.store.emit(self.tid, 'manager', '验收报告已退回，须修订。')
        self.store.emit(self.tid, 'writer', '撰写初稿已保存。')
        self.store.emit(self.tid, 'manager', '草稿已保存，可进入编辑器复核。')
        with patch.object(activity, '_BATCH', 2):
            packets = frames(self.client.get(self.url + '/stream'))
        self.assertEqual([p['more'] for p in packets], [True, False])
        self.assertEqual([p['seq'] for p in packets], [2, 4])
        self.assertEqual(packets[-1]['round'], 2)
        self.assertEqual([e['details']['kind'] for p in packets for e in p['events']],
                         ['checkpoint', 'rejected', 'checkpoint', 'published'])

    def test_team_binding_and_ownership(self):
        self.setup_store(team=True)
        self.store.claim()
        self.store.finish(self.tid, error='PRIVATE_ERROR')
        with as_actor('other'):
            foreign = self.store.submit('PRIVATE', 'admin')['id']
        for suffix in ('', '/stream'):
            self.assertEqual(self.client.get(self.url + suffix).status_code, 403)
            self.assertEqual(self.client.get(self.url + suffix, headers={'X-Office-Session': 'stale'}).status_code, 403)
            denied = self.client.get(self.url.replace(self.tid, foreign) + suffix, headers=self.headers)
            self.assertEqual(denied.status_code, 404)
            own = self.client.get(self.url + suffix, headers=self.headers)
            self.assertEqual(own.status_code, 200)
            self.assertNotIn('PRIVATE', own.text)
            self.assertIn('failed', own.text)
        self.client.cookies.clear()
        self.assertEqual(self.client.get(self.url, headers=self.headers).status_code, 401)

    def exercise_stream(self, sql):
        self.setup_store(team=True)
        self.store.claim()
        self.store.emit(self.tid, 'manager', 'PRIVATE', kind='parsing')
        first = Event()
        snapshot = activity._snapshot

        def observe(*args):
            packet = snapshot(*args)
            first.set()
            return packet

        with patch.object(activity, '_INTERVAL', .1), patch.object(activity, '_snapshot', observe), ThreadPoolExecutor(1) as pool:
            future = pool.submit(self.client.get, self.url + '/stream', headers=self.headers)
            try:
                self.assertTrue(first.wait(2))
                # A read transaction held during the wait would block this commit.
                with closing(sqlite3.connect(self.store.database, timeout=.05)) as db, db:
                    db.execute(sql)
                    if 'tasks' not in sql:
                        db.execute('INSERT INTO events VALUES(?,?,?,?,NULL)', (self.tid, now(), 'writer', 'PRIVATE_REVOKED'))
                    db.execute("UPDATE tasks SET status='failed'")
                return frames(future.result(timeout=3))
            finally:
                if not future.done():
                    self.store.finish(self.tid, error='cleanup')

    def test_status_without_new_event_and_short_transactions(self):
        packets = self.exercise_stream("UPDATE tasks SET status='failed'")
        self.assertEqual([p['status'] for p in packets], ['running', 'failed'])
        self.assertEqual([p['seq'] for p in packets], [1, 1])
        self.assertEqual(packets[-1]['events'], [])

    def test_ownership_change_during_stream(self):
        self.assertEqual(self.exercise_stream("UPDATE tasks SET owner='other'")[1:], [404])

    def test_logout_during_stream(self):
        self.assertEqual(self.exercise_stream('DELETE FROM sessions')[1:], [401])

    def test_disable_during_stream(self):
        self.assertEqual(self.exercise_stream('UPDATE members SET active=0')[1:], [401])

    def test_expire_during_stream(self):
        self.assertEqual(self.exercise_stream('UPDATE sessions SET expires=unixepoch()')[1:], [401])
