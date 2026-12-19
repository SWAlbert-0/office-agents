import json
import os
import secrets
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from office_api.main import create_app
from office_flow.gateway import Gateway, HandoffError


class WritingTest(unittest.TestCase):
    def setUp(self):
        Path('.runtime').mkdir(exist_ok=True)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir='.runtime')))
        self.enterContext(patch.dict(os.environ, OFFICE_TEAM_DIR=str(self.root / 'no-gateway')))
        self.path = '/api/writing-preferences'
        self.blank = {'title': '回访记录', 'department': '服务组', 'period': '2026Q1'}

    def test_personal_blank_edit_and_source_free_export(self):
        with TestClient(create_app(data_dir=self.root, team=False)) as c:
            self.assertFalse(c.get('/api/inference').json()['available'])
            self.assertEqual(
                c.post('/api/reports/blank', json=dict(self.blank, period='2026Q5')).status_code, 422
            )
            doc = c.post('/api/reports/blank', json=self.blank).raise_for_status().json()
            url = '/api/reports/' + doc['id']
            r = c.get(url).json()
            self.assertEqual(r['evidence'], {})
            self.assertTrue(r['checks'][0]['blocking'])
            r['blocks'][0]['text'] = '已完成核对。'
            c.put(url, json={k: r[k] for k in ('version', 'status', 'title', 'blocks')}).raise_for_status()
            text = c.get(url + '/export/md?version=2').raise_for_status().content.decode('utf8')
            self.assertIn('已完成核对', text)
            self.assertNotIn('数据来源与口径', text)

    def test_opt_in_snapshot_conflict_and_clear(self):
        with (
            patch.object(Gateway, '_call', side_effect=HandoffError()),
            TestClient(create_app(data_dir=self.root)) as c,
        ):
            v = (
                c.put(self.path, json={'lead': True, 'tone': 'plain', 'note': '先写变化'})
                .raise_for_status()
                .json()['version']
            )
            self.assertEqual(c.put(self.path, json={'lead': True}).status_code, 409)
            scope = dict(
                self.blank,
                prompt='分析考勤',
                department='技术部',
                sources=['sample-attendance'],
                period='2026Q2',
            )
            fp = c.post('/api/author/preview', json=scope).raise_for_status().json()['fingerprint']

            def submit(**opts):
                return c.post(
                    '/api/author/start',
                    json={
                        **scope,
                        'engine': 'ai',
                        'consent': True,
                        'request_id': uuid4().hex,
                        'fingerprint': fp,
                        **opts,
                    },
                )

            self.assertEqual(submit(preferences_version=v, consent=False).status_code, 422)
            self.assertEqual(submit(preferences_version=v, engine='local').status_code, 422)
            for opts in [{}, {'preferences_version': v}]:
                tid = submit(**opts).raise_for_status().json()['id']
                brief = c.get('/api/author/' + tid).json()['snapshot']['brief']
                self.assertEqual('先写变化' in str(brief), bool(opts))
            c.put(self.path, json={'version': v}).raise_for_status()
            self.assertFalse(c.get(self.path).json()['phrases'])
            self.assertEqual(submit(preferences_version=v).status_code, 409)
            self.assertIn(
                '先写变化',
                json.dumps(c.get('/api/author/' + tid).json()['snapshot']['brief'], ensure_ascii=False),
            )

    def test_failed_ai_can_copy_to_local_without_replaying_model(self):
        with (
            patch.object(Gateway, '_call', side_effect=HandoffError()) as calls,
            TestClient(create_app(data_dir=self.root)) as c,
        ):

            def wait(url):
                for _ in range(150):
                    job = c.get(url).raise_for_status().json()
                    if job['status'] not in ('queued', 'running'):
                        return job
                    time.sleep(0.02)
                self.fail('task did not finish')

            scope = dict(
                self.blank,
                prompt='请写考勤分析',
                department='技术部',
                period='2026Q2',
                sources=['sample-attendance'],
            )
            fp = c.post('/api/author/preview', json=scope).raise_for_status().json()['fingerprint']
            source = (
                '/api/author/'
                + c.post(
                    '/api/author/start',
                    json=dict(scope, engine='ai', consent=True, fingerprint=fp, request_id=uuid4().hex),
                )
                .raise_for_status()
                .json()['id']
            )
            failed = wait(source)
            self.assertEqual(failed['status'], 'failed')
            count = calls.call_count
            cmd = {'consent': False, 'revision': failed['revision']}
            url = source + '/local-copy'
            self.assertEqual(c.post(url, json=dict(cmd, revision=999)).status_code, 409)
            copy = c.post(url, json=cmd).raise_for_status().json()['id']
            self.assertEqual(c.post(url, json=cmd).json()['id'], copy)
            dest = '/api/author/' + copy
            new = wait(dest)
            self.assertEqual((new['engine'], new['status']), ('local', 'awaiting'))
            self.assertEqual(new['snapshot']['facts'], failed['snapshot']['facts'])
            c.post(
                dest + '/approve',
                json={'consent': False, 'outline': new['outline'], 'revision': new['revision']},
            ).raise_for_status()
            self.assertEqual(wait(dest)['status'], 'completed')
            self.assertEqual(wait(source)['status'], 'failed')
            self.assertEqual(count, calls.call_count)

    def test_team_preferences_and_draft_private(self):
        app = create_app(data_dir=self.root, team=True)
        with TestClient(app) as c:
            peer = TestClient(app)
            self.addCleanup(peer.close)
            pwd = secrets.token_urlsafe(20)
            self.assertEqual(peer.get(self.path).status_code, 401)
            c.post(
                '/api/bootstrap',
                json={'login': 'writer', 'name': '撰稿', 'password': pwd, 'space': '模拟团队'},
                headers={'X-Office-Session': 'start'},
            ).raise_for_status()
            c.headers['X-Office-Session'] = c.get('/api/session').json()['csrf']
            code = c.post('/api/invites').raise_for_status().json()['code']
            peer.post(
                '/api/join',
                json={'login': 'review', 'name': '审核', 'password': pwd, 'code': code},
                headers={'X-Office-Session': 'start'},
            ).raise_for_status()
            peer.headers['X-Office-Session'] = peer.get('/api/session').json()['csrf']
            c.put(self.path, json={'note': '私有要求'}).raise_for_status()
            doc = c.post('/api/reports/blank', json=self.blank).raise_for_status().json()['id']
            self.assertFalse(peer.get(self.path).json()['phrases'])
            self.assertEqual(peer.get('/api/reports/' + doc).status_code, 404)
            self.assertEqual(peer.put(self.path, json={'owner': 'writer'}).status_code, 422)
