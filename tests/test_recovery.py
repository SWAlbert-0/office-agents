"""Recovery uses real request guards and disposable personal and team workspaces."""

import secrets
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from office_api.main import create_app
from office_api.store import Store

PLAN = {
    'period': '2026Q2', 'department': '技术部', 'sources': ['sample-projects'], 'title': '季度进度',
    'blocks': [{'key': 'projects', 'heading': '进度', 'text': '交付计划。'}],
}
DRAFT = {'title': '', 'blocks': [{'key': 'projects', 'heading': '', 'text': '  未写完\n'}]}
TAB = 'first-window-01'


class RecoveryTest(unittest.TestCase):
    def setUp(self):
        Path('.runtime').mkdir(exist_ok=True)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir='.runtime'))).resolve()

    def open(self, team=False):
        self.app = create_app(data_dir=self.root, team=team)
        self.a = self.enterContext(TestClient(self.app))
        if team:
            self.register(self.a, 'owner')
        did = self.a.post('/api/reports', json=PLAN).raise_for_status().json()['id']
        self.doc = '/api/reports/' + did
        self.url = '/api/recovery/report/' + did
        self.item = self.url + '/1/' + TAB

    def register(self, client, name):
        profile = {'login': name, 'password': secrets.token_urlsafe(16)}
        if client is self.a:
            path, extra = 'bootstrap', {'space': '测试空间'}
        else:
            code = self.a.post('/api/invites').raise_for_status().json()['code']
            path, extra = 'join', {'code': code}
        client.post('/api/' + path, headers={'X-Office-Session': 'start'},
                    json={**profile, 'name': name, **extra}).raise_for_status()
        info = client.get('/api/session').json()
        client.headers['X-Office-Session'] = info['csrf']
        return info['user']['id'], profile

    def peer(self):
        client = TestClient(self.app)
        self.addCleanup(client.close)
        uid, profile = self.register(client, 'editor')
        return client, uid, profile

    def test_tabs_sequence_and_formal_version(self):
        self.open()
        second = self.url + '/1/other-window-02'
        self.a.put(self.item, json={'seq': 2, 'draft': DRAFT}).raise_for_status()
        self.a.put(second, json={'seq': 1, 'draft': dict(DRAFT, title='另一页')}).raise_for_status()
        self.assertEqual(self.a.put(self.item, json={'seq': 1, 'draft': DRAFT}).status_code, 409)
        self.assertEqual(self.a.delete(self.item, params={'through': 1}).status_code, 409)
        self.assertEqual(self.a.get(self.item).json()['draft'], DRAFT)
        index = self.a.get(self.url).json()
        self.assertEqual(len(index['items']), 2)
        self.assertNotIn('未写完', str(index))
        self.assertEqual(self.a.get(self.doc).json()['version'], 1)
        other = self.a.post('/api/reports', json=PLAN).json()['id']
        self.assertEqual(self.a.get('/api/recovery/report/' + other).json()['items'], [])
        saved = {'version': 1, 'status': 'draft', 'title': '另一页', 'blocks': PLAN['blocks']}
        self.a.put(self.doc, json=saved).raise_for_status()
        self.a.delete(second, params={'through': 1}).raise_for_status()
        self.assertEqual(self.a.put(self.item, json={'seq': 3, 'draft': DRAFT}).status_code, 409)
        self.assertEqual(self.a.put(self.doc, json=saved).status_code, 409)
        current = self.a.get(self.item).json()
        self.assertEqual((current['version'], current['draft']), (2, DRAFT))
        third = self.url + '/2/' + TAB
        self.a.put(third, json={'seq': 1, 'draft': DRAFT}).raise_for_status()
        self.a.delete(self.item, params={'through': 2}).raise_for_status()
        self.assertEqual(self.a.get(third).status_code, 200)
        self.a.put(self.doc, json=dict(saved, version=2, status='final')).raise_for_status()
        self.assertEqual(self.a.get(third).status_code, 403)
        self.a.put(self.doc, json=dict(saved, version=3)).raise_for_status()
        self.assertEqual(self.a.get(self.url).json()['items'], [])

    def test_personal_self_review_stays_editable_until_final(self):
        self.open()
        data = {'seq': 1, 'draft': DRAFT}
        edit = {'version': 1, 'status': 'review', 'title': PLAN['title'], 'blocks': PLAN['blocks']}
        self.a.put(self.item, json=data).raise_for_status()
        self.a.put(self.doc, json=edit).raise_for_status()
        self.assertEqual(self.a.get(self.url).json()['items'], [])
        item = self.url + '/2/' + TAB
        self.a.put(item, json=data).raise_for_status()
        self.a.put(self.doc, json=dict(edit, version=2)).raise_for_status()
        self.assertEqual(self.a.get(item).json()['version'], 3)
        self.a.put(self.doc, json=dict(edit, version=3, status='final')).raise_for_status()
        self.assertEqual(self.a.get(item).status_code, 403)

    def test_private_until_revoke_and_lock(self):
        self.open(team=True)
        b, uid, _ = self.peer()
        self.assertEqual(b.get(self.url).status_code, 404)
        permission = {'version': 1, 'member': uid, 'allow': True}
        self.a.put(self.doc + '/editors', json=permission).raise_for_status()
        before = self.a.get(self.doc).json()
        data = {'seq': 1, 'draft': DRAFT}
        self.a.put(self.item, json=data).raise_for_status()
        self.assertEqual(b.get(self.url).json()['items'], [])
        self.assertEqual(b.get(self.item).status_code, 404)
        b.delete(self.item, params={'through': 1}).raise_for_status()
        mine = dict(data, grant=b.get(self.url).json()['grant'], draft=dict(DRAFT, title='仅协作者可见'))
        b.put(self.item, json=mine).raise_for_status()
        self.assertEqual(self.a.get(self.item).json()['draft'], DRAFT)
        self.assertEqual(self.a.get(self.doc).json(), before)
        self.assertEqual(b.put(self.item, json=dict(mine, owner=uid)).status_code, 422)
        self.a.put(self.doc + '/editors', json=dict(permission, allow=False)).raise_for_status()
        for r in [b.get(self.item), b.put(self.item, json=mine), b.delete(self.item, params={'through': 1})]:
            self.assertEqual(r.status_code, 404)
        self.a.put(self.doc + '/editors', json=permission).raise_for_status()
        self.assertEqual(b.get(self.url).json()['items'], [])
        self.assertEqual(b.put(self.item, json=dict(mine, seq=2)).status_code, 403)
        self.a.put(self.doc + '/editors', json=dict(permission, allow=False)).raise_for_status()
        # A temporary save did not make the former editor a contributor.
        self.a.post(self.doc + '/submit', json={'version': 1, 'reviewer': uid}).raise_for_status()
        for c in (self.a, b):
            self.assertEqual(c.get(self.item).status_code, 403)
            self.assertEqual(c.put(self.item, json=data).status_code, 403)
        self.a.post(self.doc + '/decision', json={'version': 2, 'action': 'withdraw'}).raise_for_status()
        self.assertEqual(self.a.get(self.url).json()['items'], [])

    def test_expired_session_relogin_and_disable(self):
        self.open(team=True)
        b, uid, profile = self.peer()
        self.a.put(self.doc + '/editors', json={'version': 1, 'member': uid, 'allow': True}).raise_for_status()
        data = {'seq': 1, 'draft': DRAFT, 'grant': b.get(self.url).json()['grant']}
        b.put(self.item, json=data).raise_for_status()
        with Store(self.root, team=True).connection(write=True) as db:
            db.execute('UPDATE sessions SET expires=unixepoch()-1 WHERE user_id=?', (uid,))
        self.assertEqual(b.get(self.item).status_code, 401)
        self.assertEqual(b.put(self.item, json=data).status_code, 401)
        b.post('/api/login', headers={'X-Office-Session': 'start'}, json=profile).raise_for_status()
        self.assertEqual(b.get(self.item).status_code, 403)
        del b.headers['X-Office-Session']
        b.headers['X-Office-Session'] = b.get('/api/session').raise_for_status().json()['csrf']
        self.assertEqual(b.get(self.item).json()['draft'], DRAFT)
        self.a.put('/api/members/' + uid, json={'active': False}).raise_for_status()
        self.assertEqual(b.get(self.item).status_code, 401)
        with Store(self.root, team=True).connection() as db:
            self.assertFalse(db.execute('SELECT 1 FROM recovery WHERE owner=?', (uid,)).fetchone())

    def test_unfinished_outline_and_confirmation(self):
        self.open(team=True)
        b, _, _ = self.peer()
        scope = {k: v for k, v in PLAN.items() if k != 'blocks'}
        scope['prompt'] = '技术部季度项目'
        preview = self.a.post('/api/author/preview', json=scope).raise_for_status().json()
        request = dict(scope, fingerprint=preview['fingerprint'], consent=False, engine='local', request_id=uuid4().hex)
        tid = self.a.post('/api/author/start', json=request).raise_for_status().json()['id']
        task = '/api/author/' + tid
        for _ in range(200):
            run = self.a.get(task).raise_for_status().json()
            if run['status'] == 'awaiting':
                break
            time.sleep(0.02)
        self.assertEqual(run['status'], 'awaiting')
        outline = run['steps'][0]['content']
        pending = {'sections': [dict(outline['sections'][0], goal='', heading='', uses=[])]}
        pending['sections'].extend(outline['sections'][1:])
        url = '/api/recovery/outline/' + tid
        item = f"{url}/{run['revision']}/{TAB}"
        data = {'seq': 1, 'draft': pending}
        self.assertEqual(b.get(url).status_code, 404)
        self.assertEqual(b.put(item, json=data).status_code, 404)
        self.a.put(item, json=data).raise_for_status()
        self.assertEqual(self.a.get(item).json()['draft'], pending)
        self.assertEqual(self.a.get(task).json()['revision'], run['revision'])
        command = {'revision': run['revision'], 'consent': False, 'outline': outline}
        current = self.a.put(task + '/outline', json=command).raise_for_status().json()['revision']
        self.assertEqual(self.a.get(item).json()['version'], current)
        self.assertEqual(self.a.put(item, json=dict(data, seq=2)).status_code, 409)
        self.a.post(task + '/approve', json=dict(command, revision=current)).raise_for_status()
        self.assertEqual(self.a.get(item).status_code, 409)
        with Store(self.root, team=True).connection() as db:
            self.assertFalse(db.execute('SELECT 1 FROM recovery WHERE target=?', (tid,)).fetchone())

    def test_legacy_personal_database_and_restart(self):
        db = sqlite3.connect(self.root / 'tasks.sqlite3')
        try:
            db.executescript('''CREATE TABLE documents (id TEXT PRIMARY KEY,department TEXT,period TEXT,
                evidence TEXT,source_task TEXT UNIQUE);
                CREATE TABLE revisions (doc_id TEXT,version INTEGER,title TEXT,status TEXT,blocks TEXT,
                updated TEXT,PRIMARY KEY(doc_id,version));
                INSERT INTO documents VALUES('legacy','技术部','2026Q2','{}',NULL);
                INSERT INTO revisions VALUES('legacy',1,'旧库','draft','[]','2026-09-01');''')
        finally:
            db.close()
        item = '/api/recovery/report/legacy/1/' + TAB
        draft = {'title': '重启后继续', 'blocks': [{'key': 'note', 'heading': '', 'text': ''}]}
        with TestClient(create_app(data_dir=self.root, team=False)) as client:
            client.put(item, json={'seq': 1, 'draft': draft}).raise_for_status()
        with TestClient(create_app(data_dir=self.root, team=False)) as client:
            self.assertEqual(client.get(item).json()['draft'], draft)
            self.assertEqual(client.put(item, json={'seq': 2, 'draft': DRAFT}).status_code, 422)
            self.assertEqual(client.put(item, json={'seq': 2, 'draft': dict(draft, owner='x')}).status_code, 422)
            self.assertEqual(client.get(item).json()['draft'], draft)
