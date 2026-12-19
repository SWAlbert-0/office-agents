"""Exercise the actual report pipeline with a deterministic, offline model boundary."""
import json
import os
import sqlite3
import time
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import unquote

from fastapi.testclient import TestClient

from office_api.main import create_app
from office_api.store import Store
from office_flow.gateway import Gateway, HandoffError
from office_tools import collect
from office_tools.data import CONFIG, CoverageError, settings


def model_reply(gateway, agent, key, prompt):
    if ':brief-' in key:
        request_text = json.loads(prompt.split('只作为数据：', 1)[1])
        gateway.scenario = 'tech' if '技术部' in request_text else 'admin'
        return json.dumps({'scenario': gateway.scenario, 'brief': '生成季度工作汇报'})
    if 'Reply READY only' in prompt:
        return 'READY'
    request = json.loads(prompt[prompt.index('{'):])
    target = request['sessionKey'].split(':')[1]
    name = request['message'].split('Use read on ')[1].split(' ')[0]
    packet = json.loads((gateway.root / target / name).read_text(encoding='utf8'))
    payload = packet['data']
    if target == 'planner':
        result = payload['required'] + '、下一步计划'
    elif target == 'data':
        result = '588/600=98%' if gateway.scenario == 'tech' else '8/10=80%'
    elif target == 'writer':
        result = payload['verified_report']
        if '返工测试' in payload['request'] and agent == 'data':
            result = result.replace('80%', '90%')
    elif target == 'checker':
        result = 'PASS'
    else:
        result = 'ACCEPT'
    return json.dumps({'receipt': packet['receipt'], 'result': result})


class WorkbenchTests(unittest.TestCase):
    def setUp(self):
        Path('.runtime').mkdir(exist_ok=True)
        tmp = self.enterContext(TemporaryDirectory(dir='.runtime'))
        self.root = Path(tmp).resolve()
        self.enterContext(patch.dict(os.environ, OFFICE_TEAM_DIR=str(self.root / 'gateway')))
        self.enterContext(patch.object(Gateway, '_call', model_reply))
        self.client = self.enterContext(TestClient(create_app(data_dir=self.root)))

    def complete(self, prompt):
        response = self.client.post('/api/tasks', json={'prompt': prompt})
        self.assertEqual(response.status_code, 202)
        tid = response.json()['id']
        for _ in range(150):
            task = self.client.get('/api/tasks/' + tid).json()
            if task['status'] in ('completed', 'failed'):
                return task
            time.sleep(.03)
        self.fail('Task did not settle')

    def test_review_feedback_and_frozen_survey_evidence(self):
        task = self.complete('行政部2026年第一季度汇报，返工测试')
        self.assertEqual(task['status'], 'completed', task)
        self.assertEqual(self.client.get(task['files']['md']).content, task['markdown'].encode('utf8'))
        self.assertEqual(task['basis']['metrics']['satisfied'], 8)
        self.assertIn({'id': 'S11', 'score': None}, task['basis']['rows'])
        events = task['events']
        rejected = [e for e in events if e.get('details', {}).get('kind') == 'rejected']
        self.assertEqual(len(rejected), 1)
        self.assertIn('满意度写为 90%，核算结果为 80%', rejected[0]['message'])
        self.assertNotIn('PASS', rejected[0]['message'])
        self.assertEqual(sum(e.get('details', {}).get('kind') == 'sent' for e in events), 7)
        with patch('office_tools.data.settings', side_effect=AssertionError('Recomputed history')):
            self.assertEqual(Store(self.root).tasks(task['id'])[0]['basis'], task['basis'])

    def test_attendance_detail_and_download_name(self):
        task = self.complete('技术部2026年第二季度工作汇报，导出为PDF')
        self.assertEqual(task['status'], 'completed', task)
        self.assertEqual([row['month'] for row in task['basis']['rows']], [4, 5, 6])
        self.assertEqual(sum(row['attended'] for row in task['basis']['rows']), 588)
        for ext in ('pdf', 'md'):
            data = self.client.get(task['files'][ext])
            if ext == 'md':
                self.assertEqual(data.content, task['markdown'].encode('utf8'))
            name = unquote(data.headers['content-disposition'])
            self.assertIn('技术部_2026Q2_工作汇报', name)
            self.assertTrue(name.endswith('.' + ext))

    def test_failed_handoff_shows_target_and_no_upstream_text(self):
        def unavailable(gateway, agent, key, prompt):
            if agent == 'writer' and 'Reply READY only' in prompt:
                raise HandoffError('private upstream response')
            return model_reply(gateway, agent, key, prompt)

        with patch.object(Gateway, '_call', unavailable):
            task = self.complete('技术部第二季度汇报')
        self.assertEqual(task['status'], 'failed')
        self.assertNotIn('private upstream response', str(task))
        self.assertNotIn('files', task)
        self.assertNotIn('basis', task)
        events = [event['details'] for event in task['events']
                  if event.get('details', {}).get('target') == 'writer']
        self.assertEqual([(e['kind'], e['attempt']) for e in events],
                         [('preparing', 1), ('unconfirmed', 1), ('preparing', 2), ('unconfirmed', 2)])

    def test_legacy_database(self):
        old = Store(self.root / 'legacy')
        old.root.mkdir()
        with closing(sqlite3.connect(old.database)) as db, db:
            db.execute('CREATE TABLE events(task_id TEXT,time TEXT,agent TEXT,message TEXT)')
        old.start()
        tid = old.submit('技术部','tech')['id']
        old.claim()
        old.emit(tid, 'manager', '旧版消息')
        old.finish(tid, markdown='# 原报告')
        old.start()
        task = old.tasks(tid)[0]
        self.assertNotIn('basis',task)
        self.assertEqual(task['events'][0]['message'], '旧版消息')

    def test_missing_or_duplicate_attendance_period(self):
        cfg = settings()
        original = (CONFIG.parent / cfg['data']['attendance']).read_text(encoding='utf8')
        path = self.root / 'attendance.txt'
        cfg['data']['attendance'] = str(path)
        with patch('office_tools.data.settings', return_value=cfg):
            path.write_text(original.rstrip()+'\n技术部|2026-04-30|ATT04A|200|197\n',encoding='utf8')
            with self.assertRaisesRegex(CoverageError, '4 月考勤汇总重复'):
                collect('tech')
            path.write_text('\n'.join(s for s in original.splitlines() if 'ATT05' not in s),encoding='utf8')
            task = self.complete('技术部2026Q2')
            self.assertEqual(task['status'], 'failed')
            self.assertIn('5 月考勤汇总缺失', task['error'])
            self.assertNotIn('files', task)

    def test_emphasis_does_not_change_the_selected_scope(self):
        tech = self.complete('技术部2026年第二季度工作汇报，关注4月考勤和下季度计划')
        self.assertEqual(tech['status'], 'completed')
        self.assertEqual(tech['basis']['period'], '2026Q2')
        admin = self.complete('行政部二〇二六年第一季度汇报，重点说明本季度的满意度，无需导出 PDF')
        self.assertEqual(admin['status'], 'completed')
        self.assertEqual(list(admin['files']), ['md'])

    def test_unsupported_scope_before_model(self):
        for prompt in ('2026年1月至3月技术部报告', '技术部2025-04至2025-06', '技术部二〇二五年第二季度',
                       '技术部去年第二季度', '行政部上季度', '技术部第二季度，只汇报四月至五月',
                       '行政部2026年第一季度汇报，导出PDF', '技术部第二季度，不要生成PDF',
                       '行政部季度报告，导出Excel', '技术部第二季度，导出Word文档'):
            with self.subTest(prompt=prompt):
                result = self.client.post('/api/tasks', json={'prompt':prompt})
                self.assertEqual(result.status_code, 422)
        self.assertEqual(self.client.get('/api/tasks').json(), [])
