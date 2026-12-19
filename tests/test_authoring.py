"""Local, restart and provider-boundary contracts for whole-report authoring."""

import json
import os
import tempfile
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from office_api.main import create_app
from office_api.store import Store
from office_flow.gateway import Gateway, HandoffError


class AuthorTest(unittest.TestCase):
    def setUp(self):
        Path('.runtime').mkdir(exist_ok=True)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir='.runtime'))).resolve()
        self.enterContext(patch.dict(os.environ, OFFICE_TEAM_DIR=str(self.root / 'team')))
        self.clients = self.enterContext(ExitStack())
        self.client = self.open()
        self.writer_text = ''
        self.calls, self.packets, self.fail_role, self.reject = [], [], '', ''
        self.online = False
        self.enterContext(patch.object(Gateway, '_call', autospec=True, side_effect=self.respond))
        self.scope = {
            'department': '技术部',
            'period': '2026Q2',
            'sources': ['sample-projects', 'sample-attendance'],
            'title': '技术部复盘',
            'prompt': '请写技术部2026年第二季度项目和考勤报告，分析风险。',
        }

    def open(self):
        return self.clients.enter_context(TestClient(create_app(data_dir=self.root / 'data')))

    def respond(self, gateway, sender, key, prompt):
        if not self.online:
            raise AssertionError('Local generation cannot call OpenClaw')
        if 'Reply READY only' in prompt:
            return 'READY'
        request = json.loads(prompt[prompt.index('{') :])
        role = request['sessionKey'].split(':')[1]
        name = request['message'].split('Use read on ')[1].split(' ')[0]
        packet = json.loads((gateway.root / role / name).read_text(encoding='utf8'))
        self.calls.append(role)
        data = packet['data']
        self.packets.append(data)
        if self.fail_role == role:
            raise HandoffError('private diagnostic')
        scope = list(data['brief']['available'])
        if role == 'planner':
            sections = [
                {'key': k, 'heading': '证据' + str(i), 'goal': '说明风险', 'uses': [k]}
                for i, k in enumerate(scope)
            ]
            if len(scope) > 1:
                sections.insert(
                    0, {'key': 'joint', 'heading': '资源约束与进度', 'goal': '区分相关与因果', 'uses': scope}
                )
            sections.append(
                {'key': 'handover', 'heading': '交接清单', 'goal': '列出责任岗位', 'uses': scope[:1]}
            )
            result = {'sections': sections}
        elif role == 'data':
            result = {'priority': scope[:1], 'focus': '关注在途交付', 'limits': '统计不能推断原因'}
        elif role == 'writer':
            text = '建议由项目主管跟进。' if 'feedback' in data else self.writer_text or '建议按周复核。'
            result = {'paragraphs': {s['key']: text for s in data['approved']}}
        else:
            result = {
                'passed': self.reject != role,
                'reason': '需要明确负责人' if self.reject == role else '已逐项复核',
            }
        return json.dumps({'receipt': packet['receipt'], 'result': json.dumps(result, ensure_ascii=False)})

    def prepare(self, engine='local'):
        r = self.client.post('/api/author/preview', json=self.scope)
        self.assertEqual(r.status_code, 200, r.text)
        return dict(
            self.scope,
            engine=engine,
            consent=engine == 'ai',
            request_id=uuid4().hex,
            fingerprint=r.json()['fingerprint'],
        )

    def start(self, engine='local'):
        self.online = engine == 'ai'
        self.request = self.prepare(engine)
        r = self.client.post('/api/author/start', json=self.request)
        self.assertEqual(r.status_code, 202, r.text)
        self.tid = r.json()['id']
        self.url = '/api/author/' + self.tid
        return self.wait()

    def wait(self):
        for _ in range(250):
            response = self.client.get(self.url)
            response.raise_for_status()
            result = response.json()
            if result['status'] not in ('queued', 'running'):
                return result
            time.sleep(0.02)
        self.fail('Workflow failed to settle')

    def command(self, job, verb='approve', **updates):
        body = {'revision': job['revision'], 'consent': job['engine'] == 'ai'}
        if verb == 'approve':
            body['outline'] = job['outline'] or job['steps'][0]['content']
        return self.client.post(self.url + '/' + verb, json={**body, **updates})

    def finish(self, job, verb='approve'):
        response = self.command(job, verb)
        self.assertEqual(response.status_code, 202, response.text)
        return self.wait()

    def test_local_waits_for_human_and_resumes_after_restart(self):
        job = self.start()
        self.assertEqual(job['status'], 'awaiting')
        self.assertFalse(self.client.get('/api/workspace').json()['reports'])
        outline = job['steps'][0]['content']
        self.assertIn('risks', [s['key'] for s in outline['sections']])
        outline['sections'].insert(0, outline['sections'].pop())
        outline['sections'][0]['heading'] = '优先办理'
        edit = {'outline': outline, 'revision': job['revision'], 'consent': False}
        saved = self.client.put(self.url + '/outline', json=edit)
        saved.raise_for_status()
        self.assertEqual(self.command(job).status_code, 409)
        self.clients.close()
        self.client = self.open()
        saved = self.wait()
        self.assertEqual(saved['outline'], outline)
        self.assertEqual(saved['status'], 'awaiting')
        done = self.finish(saved)
        self.assertEqual(done['status'], 'completed', done)
        report = self.client.get('/api/reports/' + done['doc_id']).json()
        self.assertEqual(report['blocks'][0]['heading'], '优先办理')
        self.assertIn('75%', report['markdown'])
        self.assertIn('12 人日', report['markdown'])
        self.assertEqual(report['status'], 'draft')
        self.assertEqual(self.command(saved).status_code, 409)
        self.assertEqual(len(self.client.get('/api/workspace').json()['reports']), 1)
        self.assertFalse(self.client.get('/api/tasks').json())
        self.assertNotIn('files', self.client.get('/api/tasks/' + self.tid).json())
        self.assertFalse(self.calls)

    def test_invalid_inputs_fingerprint_and_repeated_start(self):
        data = self.prepare('ai')
        for edit, code in [
            ({'consent': False}, 422),
            ({'consent': 'true'}, 422),
            ({'prompt': '改变范围'}, 409),
            ({'sources': ['sample-attendance']}, 409),
            ({'title': '伪造标题'}, 409),
        ]:
            self.assertEqual(self.client.post('/api/author/start', json={**data, **edit}).status_code, code)
        self.assertFalse(self.client.get('/api/workspace').json()['jobs'])
        self.start()
        self.assertEqual(self.client.post('/api/author/start', json=self.request).json()['id'], self.tid)
        self.assertEqual(
            self.client.post('/api/author/start', json=dict(self.request, title='不同任务')).status_code, 409
        )
        self.assertEqual(len(self.client.get('/api/workspace').json()['jobs']), 1)

    def test_invalid_outline_does_not_consume_work(self):
        job = self.start('ai')
        self.assertEqual(self.calls, ['planner'])
        self.assertEqual(self.command(job, consent=False).status_code, 422)
        items = job['steps'][0]['content']['sections']
        for chapters in [
            items[2:],
            items + [items[0]],
            items + [dict(items[0], key='new', uses=['services'])],
            [dict(items[0], uses=['projects'])] + items[1:],
            items + [dict(items[0], key='surveys')],
        ]:
            self.assertEqual(self.command(job, outline={'sections': chapters}).status_code, 422)
        self.assertEqual(self.calls, ['planner'])
        self.assertEqual(self.wait()['status'], 'awaiting')

    def test_checker_failure_retry_reuses_real_receipts_and_writer(self):
        job = self.start('ai')
        self.assertNotIn('facts', self.packets[0])
        self.fail_role = 'checker'
        failed = self.finish(job)
        self.assertEqual((failed['stage'], failed['status']), ('checker', 'failed'))
        self.assertNotIn('private diagnostic', str(failed))
        self.assertEqual(len(failed['steps']), 3)
        self.assertEqual(self.command(failed, 'retry', consent=False).status_code, 422)
        self.fail_role = ''
        done = self.finish(failed, 'retry')
        self.assertEqual(done['status'], 'completed', done)
        self.assertEqual(
            self.calls, ['planner', 'data', 'writer', 'checker', 'checker', 'checker', 'manager']
        )
        self.assertEqual(done['steps'][:3], failed['steps'])
        self.assertEqual(self.command(failed, 'retry').status_code, 409)
        self.assertEqual(self.packets[-1]['candidate'], done['steps'][2]['content']['blocks'])
        self.assertIn('review', self.packets[-1])
        self.assertEqual(self.packets[-1]['brief']['prompt'], self.scope['prompt'])
        self.assertEqual(self.packets[-1]['approved'], job['steps'][0]['content']['sections'])
        log = self.client.get('/api/tasks/' + self.tid).json()['events']
        self.assertEqual(sum(e.get('details', {}).get('kind') == 'received' for e in log), 5)

    def test_pause_terminal_rejection_and_rewrite_with_feedback(self):
        self.reject = 'manager'
        failed = self.finish(self.start('ai'))
        self.assertEqual(failed['status'], 'failed')
        self.assertEqual(failed['stage'], 'writer')
        self.assertEqual(self.calls.count('writer'), 2)
        self.assertFalse(self.client.get('/api/workspace').json()['reports'])
        self.reject = ''
        done = self.finish(failed, 'retry')
        self.assertEqual(done['status'], 'completed', done)
        self.assertEqual(self.calls.count('planner'), 1)
        self.assertEqual(self.calls.count('data'), 1)
        self.assertEqual(self.calls.count('writer'), 3)
        self.assertIn('feedback', self.packets[-3])
        self.assertEqual(done['steps'][-1]['round'], 3)

    def test_imported_sources_do_not_leak_identifiers(self):
        rows = '部门,日期,编号,名称,状态\n研发中心,2026-03,PRIVATE_ID,PRIVATE_NAME,未开始'
        mapping = {'department': '部门', 'date': '日期', 'id': '编号', 'name': '名称', 'status': '状态'}
        source = self.client.post(
            '/api/sources/import',
            params={'kind': 'projects', 'filename': 'PRIVATE_FILE.csv', 'mapping': json.dumps(mapping)},
            content=rows.encode(),
            headers={'content-type': 'application/octet-stream'},
        ).json()['id']
        self.scope.update(
            sources=[source],
            department='研发中心',
            period='2026-03',
            title='月度复盘',
            prompt='研发中心2026年3月项目分析',
        )
        job = self.start('ai')
        self.assertEqual(self.client.delete('/api/sources/' + source).status_code, 409)
        done = self.finish(job)
        self.assertEqual(done['status'], 'completed', done)
        self.assertNotIn('PRIVATE_', str(self.packets))
        self.assertNotIn(source, str(self.packets))
        self.assertEqual(done['snapshot']['facts']['projects']['count'], 1)

    def test_restart_never_replays_uncertain_work(self):
        job = self.start('ai')
        self.fail_role = 'data'
        self.finish(job)
        self.clients.close()
        store = Store(self.root / 'data')
        with store.connection(write=True) as db:
            db.execute("UPDATE tasks SET status='running' WHERE id=?", (self.tid,))
        previous = list(self.calls)
        self.client = self.open()
        stopped = self.wait()
        self.assertIn('中断', stopped['error'])
        self.assertEqual(self.calls, previous)
        self.fail_role = ''
        self.assertEqual(self.finish(stopped, 'retry')['status'], 'completed')
        self.assertEqual(self.calls.count('planner'), 1)

    def test_publish_retry_keeps_all_five_steps(self):
        job = self.start('ai')
        with patch('office_api.workspace.insert_doc', side_effect=RuntimeError('disk unavailable')):
            failed = self.finish(job)
        self.assertEqual((failed['status'], failed['stage']), ('failed', 'publish'))
        self.assertEqual(len(failed['steps']), 5)
        self.assertFalse(self.client.get('/api/workspace').json()['reports'])
        self.assertEqual(self.command(failed, 'retry', consent=False).status_code, 202)
        done = self.wait()
        self.assertEqual(done['status'], 'completed')
        self.assertEqual(self.calls, ['planner', 'data', 'writer', 'checker', 'manager'])
        report = self.client.get('/api/reports/' + done['doc_id']).json()
        self.assertEqual(report['source_task'], self.tid)
        log = self.client.get('/api/tasks/' + self.tid).json()['events']
        self.assertEqual(
            [e['details']['step'] for e in log if e.get('details', {}).get('kind') == 'received'],
            [1, 2, 3, 4, 5],
        )

    def test_writer_cannot_invent_a_rate(self):
        self.writer_text = '完成率为 99%。'
        failed = self.finish(self.start('ai'))
        self.assertEqual((failed['status'], failed['stage']), ('failed', 'writer'))
        self.assertEqual([s['stage'] for s in failed['steps']], ['planner', 'data'])
        self.assertFalse(self.client.get('/api/workspace').json()['reports'])
        self.writer_text = ''
        self.assertEqual(self.finish(failed, 'retry')['status'], 'completed')
        self.assertEqual(self.calls.count('data'), 1)

    def test_local_veto_requires_a_real_revision(self):
        self.writer_text = '所有项目已完成。'
        done = self.finish(self.start('ai'))
        self.assertEqual(done['status'], 'completed')
        checks = [s['content'] for s in done['steps'] if s['stage'] == 'checker']
        self.assertEqual([c['passed'] for c in checks], [False, True])
        self.assertIn('仍有项目未完成', self.packets[-3]['feedback'])
        self.assertEqual(self.calls.count('checker'), 1)
        self.assertNotIn('所有项目已完成', str(self.packets[-1]['candidate']))

    def test_old_awaiting_task_is_reachable_beyond_recent_history(self):
        job = self.start()
        store = Store(self.root / 'data')
        with store.connection(write=True) as db:
            db.executemany(
                "INSERT INTO tasks(id,prompt,scenario,status,created_at) VALUES(?,?,'studio','failed',?)",
                [(str(i), '模拟任务', job['created_at']) for i in range(105)],
            )
        self.assertNotIn(self.tid, [j['id'] for j in self.client.get('/api/workspace').json()['jobs']])
        first = self.client.get('/api/jobs').json()
        self.assertEqual(len(first['jobs']), 25)
        second = self.client.get('/api/jobs', params={'before': first['before']}).json()
        self.assertEqual(second['jobs'][0]['id'], '79')
        for view in ('awaiting', 'author'):
            result = self.client.get('/api/jobs', params={'view': view}).json()
            self.assertEqual([j['id'] for j in result['jobs']], [self.tid])
            self.assertIsNone(result['before'])
            self.assertNotIn('snapshot', result['jobs'][0])
        self.assertEqual(self.client.get('/api/jobs?view=unknown').status_code, 422)
        self.assertEqual(self.client.get('/api/jobs?before=-1').status_code, 422)

    def test_ambiguous_or_missing_scope_creates_no_job(self):
        for prompt in ('技术部和行政部2026年报告', '技术部2026年13月报告', '财务部2026年第一季度报告'):
            match = self.client.post('/api/author/resolve', json={'prompt': prompt}).json()
            self.assertFalse(match['sources'])
            self.assertTrue(match['warnings'])
        for updated in ({'period': '2025Q2'}, {'sources': ['sample-projects'] * 2}):
            r = self.client.post('/api/author/preview', json={**self.scope, **updated})
            self.assertEqual(r.status_code, 422)
        self.assertFalse(self.client.get('/api/workspace').json()['jobs'])
