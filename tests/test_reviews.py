"""Real sessions, ephemeral databases and only local report execution."""

import json
import os
import secrets
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from office_api.main import create_app
from office_flow.gateway import Gateway


def runner(tid, scenario, prompt, output, emit):
    emit('manager', '内部任务记录')
    text = '# 模拟复盘\n\n## 首节\n\n私人汇报。'
    (output / 'report.md').write_text(text, encoding='utf8')
    return text


PLAN = {
    'title': '内部季报',
    'period': '2026Q2',
    'department': '技术部',
    'sources': ['sample-projects'],
    'blocks': [
        {'key': 'projects', 'heading': '进度'},
        {'key': 'next', 'heading': '跟进', 'text': '复核后交付。'},
    ],
}
START = {'X-Office-Session': 'start'}


def wait(client, path, expected):
    until = time.monotonic() + 8
    while time.monotonic() < until:
        task = client.get(path).raise_for_status().json()
        if task['status'] in {expected, 'failed'}:
            if task['status'] != expected:
                raise AssertionError(task.get('error'))
            return task
        time.sleep(0.02)
    raise AssertionError('local workflow timed out')


class TeamTest(unittest.TestCase):
    def setUp(self):
        Path('.runtime').mkdir(exist_ok=True)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir='.runtime'))).resolve()
        self.enterContext(
            patch.dict(os.environ, OFFICE_MODE='auto', OFFICE_TEAM_DIR=str(self.root / 'gateway'))
        )
        self.enterContext(patch.object(Gateway, '_call', side_effect=AssertionError('No external calls')))
        self.app = create_app(runner, data_dir=self.root, team=True)
        self.a = self.enterContext(TestClient(self.app))
        self.aid = self.register(self.a, 'writer')
        self.b, self.c = TestClient(self.app), TestClient(self.app)
        self.addCleanup(self.b.close)
        self.addCleanup(self.c.close)
        self.bid = self.register(self.b, 'checker')
        self.cid = self.register(self.c, 'peer')
        self.doc = '/api/reports/' + self.create(self.a)

    def register(self, client, login):
        body = {'login': login, 'name': login, 'password': secrets.token_urlsafe(16)}
        if client is self.a:
            path = 'bootstrap'
            body['space'] = '运营中心'
        else:
            path = 'join'
            body['code'] = self.a.post('/api/invites').raise_for_status().json()['code']
        client.post('/api/' + path, headers=START, json=body).raise_for_status()
        s = client.get('/api/session').json()
        client.headers['X-Office-Session'] = s['csrf']
        return s['user']['id']

    def create(self, c):
        return c.post('/api/reports', json=PLAN).raise_for_status().json()['id']

    def save(self, version=1, **extra):
        return {
            'version': version,
            'title': PLAN['title'],
            'blocks': PLAN['blocks'],
            'status': 'draft',
            **extra,
        }

    def send(self, version=1):
        return (
            self.a.post(
                self.doc + '/submit', json={'version': version, 'reviewer': self.bid, 'note': '请独立核对。'}
            )
            .raise_for_status()
            .json()
        )

    def test_review_return_resubmit_and_reopen(self):
        self.assertEqual(self.a.put(self.doc, json=self.save(status='final')).status_code, 403)
        self.assertEqual(self.a.put(self.doc, json=self.save(status='review')).status_code, 403)
        self.assertEqual(
            self.a.post(self.doc + '/submit', json={'version': 1, 'reviewer': self.aid}).status_code, 422
        )
        sent = self.send()
        self.assertEqual((sent['version'], sent['status']), (2, 'review'))
        self.assertEqual(self.b.get('/api/workspace').json()['reports'][0]['role'], 'reviewer')
        self.assertEqual(self.b.get(self.doc).json()['team']['request'], '请独立核对。')
        decision = {'version': 2, 'action': 'approve'}
        self.assertEqual(self.a.post(self.doc + '/decision', json=decision).status_code, 403)
        self.assertEqual(self.c.post(self.doc + '/decision', json=decision).status_code, 404)
        self.assertEqual(
            self.b.post(self.doc + '/decision', json={**decision, 'title': '更换原文'}).status_code, 422
        )
        self.assertEqual(
            self.b.post(
                self.doc + '/decision', json={'version': 2, 'action': 'return', 'note': '  '}
            ).status_code,
            422,
        )
        for c in [self.a, self.b]:
            self.assertEqual(c.put(self.doc, json=self.save(2)).status_code, 403)
            self.assertEqual(c.post(self.doc + '/preview', json=self.save(2)).status_code, 403)
            self.assertEqual(
                c.post(
                    self.doc + '/assist',
                    json={'version': 2, 'key': 'next', 'instruction': '提炼', 'consent': True},
                ).status_code,
                403,
            )
        self.b.post(
            self.doc + '/decision', json={'version': 2, 'action': 'return', 'note': '补充责任人'}
        ).raise_for_status()
        self.assertEqual(self.b.get(self.doc).status_code, 404)
        self.assertEqual(self.a.get('/api/workspace').json()['reports'][0]['reply'], '补充责任人')
        change = self.save(3, title='已核实责任人')
        self.a.put(self.doc, json=change).raise_for_status()
        self.send(4)
        self.assertEqual(self.b.post(self.doc + '/decision', json=decision).status_code, 409)
        before = self.b.get(self.doc).json()
        self.assertEqual(
            before['team']['changes'],
            {'version': 2, 'reply': '补充责任人', 'title_changed': True, 'removed': 0, 'keys': []},
        )
        self.b.post(
            self.doc + '/decision', json={'version': 5, 'action': 'approve', 'note': '同意'}
        ).raise_for_status()
        final = self.b.get(self.doc).json()
        self.assertEqual(
            (final['version'], final['status'], final['markdown']), (6, 'final', before['markdown'])
        )
        self.assertEqual(self.b.put(self.doc, json=self.save(6)).status_code, 403)
        self.assertEqual(self.b.get(self.doc + '/export/md?version=6').status_code, 200)
        self.assertEqual(self.b.get(self.doc + '/export/md?version=5').status_code, 404)
        updated = self.a.put(self.doc, json=self.save(6)).raise_for_status().json()
        self.assertEqual(self.b.get(self.doc).status_code, 404)
        self.assertEqual(self.a.get(self.doc + '?version=6').json()['title'], change['title'])
        self.assertEqual(
            [(i['login'], i['action']) for i in reversed(updated['team']['activity'])],
            [
                ('writer', 'create'),
                ('writer', 'submit'),
                ('checker', 'return'),
                ('writer', 'save'),
                ('writer', 'submit'),
                ('checker', 'approve'),
                ('writer', 'reopen'),
            ],
        )

    def test_new_reviewer_does_not_inherit_previous_review(self):
        self.send()
        self.b.post(
            self.doc + '/decision', json={'version': 2, 'action': 'return', 'note': '原复核人的退回意见'}
        ).raise_for_status()
        self.a.post(self.doc + '/submit', json={'version': 3, 'reviewer': self.cid}).raise_for_status()
        shared = self.c.get(self.doc).raise_for_status()
        self.assertIsNone(shared.json()['team']['changes'])
        self.assertNotIn('原复核人的退回意见', shared.text)
        self.assertEqual(self.b.get(self.doc).status_code, 404)

    def test_concurrent_edit_access_revoke_and_separation(self):
        grant = {'version': 1, 'member': self.cid, 'allow': True}
        url = self.doc + '/editors'
        self.a.put(url, json=grant).raise_for_status()
        self.assertTrue(self.c.get(self.doc).json()['team']['editable'])
        self.assertEqual(self.c.put(url, json={**grant, 'member': self.bid}).status_code, 403)
        self.assertEqual(
            self.a.post(self.doc + '/submit', json={'version': 1, 'reviewer': self.cid}).status_code, 422
        )
        with ThreadPoolExecutor(2) as pool:
            jobs = [
                pool.submit(c.put, self.doc, json=self.save(title=t))
                for c, t in [(self.a, '甲'), (self.c, '乙')]
            ]
            self.assertEqual(sorted(j.result().status_code for j in jobs), [200, 409])
        self.c.put(self.doc, json=self.save(2)).raise_for_status()
        self.assertEqual(
            self.c.post(
                self.doc + '/assist',
                json={'version': 3, 'key': 'next', 'instruction': '保留事实', 'consent': True},
            ).status_code,
            403,
        )
        self.a.put(url, json={**grant, 'version': 3, 'allow': False}).raise_for_status()
        self.assertEqual(self.c.put(self.doc, json=self.save(3)).status_code, 404)
        self.assertEqual(self.c.get(self.doc + '/export/pdf?version=2').status_code, 404)
        self.assertEqual(
            self.a.post(self.doc + '/submit', json={'version': 3, 'reviewer': self.cid}).status_code, 422
        )
        self.send(3)

    def test_race_withdraw_vs_approve_only_one_wins(self):
        self.send()
        with ThreadPoolExecutor(2) as pool:
            responses = [
                pool.submit(c.post, self.doc + '/decision', json={'version': 2, 'action': a})
                for c, a in [(self.a, 'withdraw'), (self.b, 'approve')]
            ]
            self.assertEqual(sum(r.result().status_code == 200 for r in responses), 1)
        result = self.a.get(self.doc).json()
        self.assertEqual(result['version'], 3)
        self.assertEqual(len(result['team']['activity']), 3)

    def test_disable_reviewer_then_withdraw(self):
        self.send()
        self.a.put('/api/members/' + self.bid, json={'active': False}).raise_for_status()
        self.assertEqual(self.b.get(self.doc).status_code, 401)
        self.a.post(self.doc + '/decision', json={'version': 2, 'action': 'withdraw'}).raise_for_status()
        self.assertEqual(
            self.a.post(self.doc + '/submit', json={'version': 3, 'reviewer': self.bid}).status_code, 422
        )
        self.a.post(self.doc + '/submit', json={'version': 3, 'reviewer': self.cid}).raise_for_status()
        self.assertEqual(self.c.get(self.doc).json()['version'], 4)

    def test_admin_and_peer_cannot_read_private_content(self):
        peer = '/api/reports/' + self.create(self.c)
        for c, path in [(self.a, peer), (self.b, self.doc), (self.c, self.doc)]:
            for suffix in ['', '?version=1', '/export/md', '/export/pdf', '/export/docx']:
                self.assertEqual(c.get(path + suffix).status_code, 404)
            self.assertEqual(c.post(path + '/preview', json=self.save()).status_code, 404)
            self.assertEqual(c.put(path, json=self.save()).status_code, 404)
            self.assertNotIn(path.split('/')[-1], c.get('/api/workspace').text)
        missing = self.save(blocks=[PLAN['blocks'][0], {'key': 'next', 'heading': '待补充'}])
        self.a.put(self.doc, json=missing).raise_for_status()
        self.assertEqual(
            self.a.post(self.doc + '/submit', json={'version': 2, 'reviewer': self.bid}).status_code, 422
        )

    def test_private_rows_templates_and_aggregates(self):
        sid = (
            self.a.post(
                '/api/sources/import',
                params={
                    'filename': '统计.csv',
                    'kind': 'services',
                    'mapping': json.dumps({'department': '部门', 'date': '日期', 'count': '服务量'}),
                },
                content='部门,日期,服务量\n甲,2026-03,17\n乙,2026-03,819'.encode(),
                headers={'content-type': 'application/octet-stream'},
            )
            .raise_for_status()
            .json()['id']
        )
        scope = {'sources': [sid], 'department': '甲', 'period': '2026Q1'}
        data = {**scope, 'blocks': [{'key': 'services', 'heading': '办理总量'}], 'title': '服务简报'}
        self.doc = '/api/reports/' + self.a.post('/api/reports', json=data).raise_for_status().json()['id']
        self.send()
        self.assertEqual(self.b.get('/api/sources/' + sid).status_code, 404)
        self.assertEqual(self.b.delete('/api/sources/' + sid).status_code, 404)
        self.assertEqual(self.b.post('/api/analysis', json=scope).status_code, 404)
        self.assertEqual(self.b.post('/api/reports', json=data).status_code, 404)
        self.assertNotIn(sid, self.b.get('/api/workspace').text)
        self.assertNotIn(sid, self.b.post('/api/author/resolve', json={'prompt': '甲 2026Q1 办理量'}).text)
        doc = self.b.get(self.doc).json()
        self.assertNotIn(sid, str(doc))
        self.assertEqual(doc['evidence']['services']['table'], [['2026-03', 17]])
        template = {'blocks': data['blocks'], 'name': '季度内部格式'}
        self.a.post('/api/templates', json=template).raise_for_status()
        self.assertFalse(self.b.get('/api/workspace').json()['templates'])
        self.b.post('/api/templates', json=template).raise_for_status()

    def test_private_tasks_and_downloads(self):
        tid = (
            self.a.post('/api/tasks', json={'prompt': '生成行政部第一季度工作汇报'})
            .raise_for_status()
            .json()['id']
        )
        path = '/api/tasks/' + tid
        task = wait(self.a, path, 'completed')
        self.assertEqual(self.a.get(task['files']['md']).status_code, 200)
        self.assertEqual(self.b.get(path).status_code, 404)
        self.assertEqual(self.b.get(task['files']['md']).status_code, 404)
        self.assertFalse(self.b.get('/api/tasks').json())
        self.assertFalse(self.b.get('/api/jobs').json()['jobs'])
        self.assertNotIn(tid, self.b.get('/api/workspace').text)
        self.assertEqual(self.b.post('/api/reports/from-task/' + tid).status_code, 422)
        self.doc = (
            '/api/reports/' + self.a.post('/api/reports/from-task/' + tid).raise_for_status().json()['id']
        )
        self.send()
        self.assertNotIn(tid, self.b.get(self.doc).text)

    def test_knowledge_and_worker_identity_through_publication(self):
        content = '联调完成。内部代号PRIVATE。\n不再引用的内容。'.encode()

        def upload(c, name):
            return (
                c.post(
                    '/api/knowledge/import',
                    params={'filename': name},
                    content=content,
                    headers={'content-type': 'application/octet-stream'},
                )
                .raise_for_status()
                .json()
            )

        source = upload(self.a, '周报.txt')
        search = '/api/knowledge/search'
        rows = self.a.post(search, json={}).json()['items']
        p = rows[0]['id']
        self.assertEqual(self.b.get('/api/knowledge').json(), [])
        for data in [{}, {'query': '联调'}, {'brief': '关注联调'}]:
            self.assertFalse(self.b.post(search, json=data).json()['items'])
        self.assertEqual(self.b.get('/api/knowledge/context/' + p).status_code, 404)
        self.assertEqual(self.b.delete('/api/knowledge/' + source['id']).status_code, 404)
        scope = {
            'sources': [],
            'period': '2026Q1',
            'department': '运营中心',
            'title': '运行简报',
            'prompt': '核对进展',
            'references': [{'id': p, 'quote': '联调完成。'}, {'id': rows[1]['id'], 'quote': rows[1]['text']}],
        }
        author = '/api/author/'
        self.assertEqual(self.b.post(author + 'preview', json=scope).status_code, 409)

        def start(client, s):
            fp = client.post(author + 'preview', json=s).raise_for_status().json()['fingerprint']
            return (
                client.post(
                    author + 'start',
                    json={
                        **s,
                        'engine': 'local',
                        'consent': False,
                        'fingerprint': fp,
                        'request_id': 'same-request-123',
                    },
                )
                .raise_for_status()
                .json()['id']
            )

        tid = start(self.a, scope)
        run = wait(self.a, author + tid, 'awaiting')
        approve = {
            'revision': run['revision'],
            'consent': False,
            'outline': run['outline'] or run['steps'][0]['content'],
        }
        self.assertEqual(self.b.get(author + tid).status_code, 404)
        self.assertEqual(self.b.put(author + tid + '/outline', json=approve).status_code, 404)
        self.assertEqual(self.b.post(author + tid + '/approve', json=approve).status_code, 404)
        self.assertEqual(
            self.b.post(author + tid + '/retry', json={'revision': 1, 'consent': False}).status_code, 404
        )
        self.a.post(author + tid + '/approve', json=approve).raise_for_status()
        self.doc = '/api/reports/' + wait(self.a, author + tid, 'completed')['doc_id']
        d = self.a.get(self.doc).raise_for_status().json()
        self.assertEqual(self.b.get(self.doc).status_code, 404)
        d['blocks'][0].update(
            cites=['q1'], text='已完成联调。', comments=[{'id': 'n', 'message': '内部批注'}]
        )
        self.a.put(self.doc, json=self.save(blocks=d['blocks'])).raise_for_status()
        self.send(2)
        shared = self.b.get(self.doc).raise_for_status()
        self.assertIn('联调完成。', shared.text)
        for private in ['PRIVATE', '不再引用', '内部批注', p, tid, source['id']]:
            self.assertNotIn(private, shared.text)
        self.assertEqual(len(shared.json()['history']), 1)
        self.assertEqual(self.b.get(self.doc + '?version=1').status_code, 404)
        duplicate = upload(self.c, '另存.txt')
        self.assertFalse(duplicate['duplicate'])
        self.assertNotEqual(duplicate['id'], source['id'])
        self.assertTrue(upload(self.c, '重传.txt')['duplicate'])
        other = self.c.post(search, json={}).json()['items']
        scope['references'] = [{'id': other[0]['id'], 'quote': '联调完成。'}]
        self.assertNotEqual(start(self.c, scope), tid)


class RestartTest(unittest.TestCase):
    def test_old_database_untouched_auto_team_restart(self):
        Path('.runtime').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir='.runtime') as tmp, patch.dict(os.environ, OFFICE_MODE='auto'):
            root = Path(tmp)
            with TestClient(create_app(data_dir=root, team=False)) as c:
                private = c.post('/api/reports', json=PLAN).json()['id']
            original = (root / 'tasks.sqlite3').read_bytes()
            with TestClient(create_app(data_dir=root, team=True)) as c:
                c.post(
                    '/api/bootstrap',
                    headers=START,
                    json={
                        'login': 'owner',
                        'password': secrets.token_urlsafe(15),
                        'name': '作者',
                        'space': '测试',
                    },
                ).raise_for_status()
                self.assertEqual(c.get('/api/reports/' + private).status_code, 404)
                headers = {'X-Office-Session': c.get('/api/session').json()['csrf']}
                team_doc = c.post('/api/reports', json=PLAN, headers=headers).json()['id']
                cookies = c.cookies
            with TestClient(create_app(data_dir=root)) as c:
                self.assertEqual(c.get('/api/workspace').status_code, 401)
                c.cookies.update(cookies)
                self.assertEqual(c.get('/api/workspace').json()['reports'][0]['id'], team_doc)
                self.assertEqual(
                    c.get('/api/reports/' + team_doc).json()['team']['activity'][0]['login'], 'owner'
                )
            self.assertEqual((root / 'tasks.sqlite3').read_bytes(), original)
            with TestClient(create_app(data_dir=root, team=False)) as c:
                self.assertEqual(c.get('/api/reports/' + private).status_code, 200)
                self.assertEqual(c.get('/api/reports/' + team_doc).status_code, 404)
