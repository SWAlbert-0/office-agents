"""Offline regressions for rejection, scope, replay and actual submission boundaries."""

import json
import os
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

from office_api import continuation
from office_api.identity import as_actor
from office_api.main import create_app
from office_api.store import Store
from office_flow import course_reference, review_reference
from office_flow.author import perform
from office_flow.gateway import Gateway, HandoffError, decision
from office_flow.revision import suggest, valid_proposal
from office_tools import check, collect, render


class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        Path('.runtime').mkdir(exist_ok=True)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir='.runtime'))).resolve()
        self.enterContext(
            patch.dict(os.environ, OFFICE_TEAM_DIR=str(self.root / 'gateway'), OFFICE_RELAY_STYLE='')
        )
        self.calls = []
        self.responses = []

    def test_factual_reference_contains_all_facts_but_no_example_plan(self):
        for case in ('tech', 'admin'):
            data = collect(case)
            text = render(case, data)
            before, rest = text.split('## 下一步计划\n\n')
            sample, after = rest.split('## 数据来源\n\n')
            ref = course_reference(case, data['metrics'], text)
            self.assertNotIn(sample.strip(), str(ref))
            self.assertEqual(ref['verified_report'], before + '## 数据来源\n\n' + after)
            self.assertIn('允许新增', ref['definitions'])
            self.assertTrue(check(case, data, ref['verified_report']))
            self.assertFalse(check(case, data, text.replace(sample, '建议主管核对台账，登记待办。\n\n')))
            self.assertEqual(review_reference(case, data['metrics'], text)['verified_report'], text)

    def test_decision_must_include_a_specific_rejection(self):
        for msg in [
            'REJECT',
            'REJECT：',
            'REJECT ---',
            'REJECT 不通过',
            'REJECT 请修改',
            'REJECTED',
            'ACCEPT 补充',
        ]:
            with self.subTest(msg=msg), self.assertRaises(HandoffError):
                decision('ACCEPT')(msg)
        self.assertTrue(decision('ACCEPT')('REJECT：统计段遗漏出勤率，请补回。'))
        self.assertTrue(decision('PASS')('PASS'))

    def reply(self, gw, sender, key, prompt):
        if 'Reply READY only' in prompt:
            return 'READY'
        if ':brief-' in key:
            self.calls.append('brief')
            return json.dumps({'scenario': 'admin', 'brief': '核对行政服务满意度'})
        req = json.loads(prompt[prompt.index('{') :])
        role = req['sessionKey'].split(':')[1]
        path = gw.root / role / 'inbox' / (key.split(':office-')[1] + '.json')
        packet = json.loads(path.read_bytes())
        self.calls.append(role)
        self.responses.append((prompt, packet))
        if getattr(self, 'outage', None) == role:
            raise HandoffError(category='timeout')
        data = packet['data']
        studio = 'brief' in data and isinstance(data['brief'], dict)
        results = {
            'planner': 'attendance|仅核对原文' if studio else '行政服务满意度、服务办理情况',
            'data': '核对台账' if studio else '8/10=80%',
            'writer': '请统计岗核对日结单。' if studio else data.get('verified_report'),
            'checker': 'PASS',
            'manager': 'ACCEPT',
        }
        if hasattr(self, 'answers'):
            result = next(self.answers)
        else:
            result = results[role]
        return json.dumps({'receipt': packet['receipt'], 'result': result}, ensure_ascii=False)

    def test_no_rejection_can_be_converted_to_pass(self):
        gw = Gateway('trial', lambda *_: None)
        self.answers = iter(['REJECT', 'ACCEPT'])
        with (
            patch.object(Gateway, '_call', autospec=True, side_effect=self.reply),
            self.assertRaises(HandoffError) as err,
        ):
            gw.relay('checker', 'manager', '验收', '验收', {}, decision('ACCEPT'))
        self.assertEqual(err.exception.category, 'reason')
        self.assertIn('保留退回', self.responses[1][0])
        self.assertEqual(self.calls, ['manager', 'manager'])
        self.answers = iter(['REJECT ：', 'REJECT 建议与本章无关，请改写。'])
        with patch.object(Gateway, '_call', autospec=True, side_effect=self.reply):
            self.assertIn(
                '建议与本章无关', gw.relay('writer', 'checker', '复核', '复核', {}, decision('PASS'))
            )

    def test_missing_structured_reason_keeps_rejection(self):
        self.answers = iter([{'passed': False, 'reason': ''}, {'passed': True, 'reason': '全部通过'}])
        with (
            patch.object(Gateway, '_call', autospec=True, side_effect=self.reply),
            self.assertRaises(HandoffError) as err,
        ):
            perform(
                'trial',
                'checker',
                'ai',
                {'brief': {}, 'facts': {}, 'joint': []},
                {'sections': [{'key': 'detail', 'uses': []}]},
                {
                    'writer': {'blocks': [{'key': 'detail', 'heading': '判断', 'text': '逐项核对。'}]},
                    'data': {},
                },
                lambda *a, **k: None,
            )
        self.assertEqual(err.exception.category, 'reason')

    def test_writer_instructions_are_not_relayed_as_prose(self):
        gw = Gateway('trial', lambda *_: None)
        gw.business = True
        self.answers = iter([{'paragraphs': {'example': '建议核实。'}}])
        with patch.object(Gateway, '_call', autospec=True, side_effect=self.reply):
            value = gw.relay(
                'data',
                'writer',
                '起草',
                '只返回段落',
                {'approved': [], 'excerpts': {'q1': 'PRIVATE_QUOTE'}},
                structured='object',
            )
        self.assertEqual(json.loads(value)['paragraphs']['example'], '建议核实。')
        msg, packet = self.responses[0]
        self.assertIn('只返回段落', packet['instruction'])
        for text in ['只返回段落', 'PRIVATE_QUOTE', packet['receipt']]:
            self.assertNotIn(text, msg)
        self.assertEqual(self.calls, ['writer'])

    def test_selected_rewrite_isolated_and_numeric_scope_enforced(self):
        doc = {
            'title': 'PRIVATE_TITLE',
            'department': 'PRIVATE_DEPT',
            'period': '2026Q1',
            'version': 1,
            'blocks': [{'key': 'x', 'heading': 'PRIVATE_HEADING', 'text': '请核对。PRIVATE_SUFFIX'}],
            'evidence': {'attendance': {'headline': 'PRIVATE_METRIC', 'metrics': []}},
        }
        self.answers = iter(
            [
                'attendance|按建议核对',
                '不追加统计',
                '核对３条台账',
                '建议统计岗核对日结单。',
                'PASS',
                'ACCEPT',
            ]
        )
        sel = {'start': 0, 'quote': '请核对。'}
        with patch.object(Gateway, '_call', autospec=True, side_effect=self.reply):
            result = suggest('trial', doc, 'x', '请统计岗核对日结单', lambda *a, **k: None, selection=sel)
        self.assertEqual(result, '建议统计岗核对日结单。')
        self.assertEqual(self.calls.count('writer'), 2)
        self.assertNotIn('PRIVATE_', str(self.responses))
        for msg, packet in self.responses:
            self.assertIn('只改写', msg)
            self.assertFalse(packet['data'].get('facts'))
            self.assertEqual(packet['data']['brief']['original'], sel['quote'])
        for text in ['核对3条', '核对三条', '核对 100%', '2026年核对']:
            self.assertFalse(valid_proposal('请核对。', sel, text))
        self.assertTrue(valid_proposal('目标80%', {'quote': '目标80%'}, '建议目标为80%。'))
        self.assertTrue(valid_proposal('核对', {'quote': '核对'}, '建议3天内完成', '建议3天内核对'))

    def client(self):
        self.enterContext(patch.object(Gateway, '_call', autospec=True, side_effect=self.reply))
        self.api = self.enterContext(TestClient(create_app(data_dir=self.root / 'api', team=False)))
        return self.api

    def wait(self, tid):
        for _ in range(300):
            task = self.api.get('/api/tasks/' + tid).json()
            if task['status'] in ('completed', 'failed'):
                return task
            time.sleep(0.02)
        self.fail('task did not settle')

    def fail_quarter(self):
        self.outage = 'checker'
        r = self.api.post('/api/tasks', json={'prompt': '行政部第一季度工作汇报'})
        job = self.wait(r.json()['id'])
        self.assertEqual(job['status'], 'failed')
        self.assertEqual(job['saved_steps'], 4)
        return job

    def test_quarter_resume_reuses_confirmed_calls_and_deduplicates(self):
        api = self.client()
        job = self.fail_quarter()
        path = '/api/tasks/' + job['id'] + '/resume'
        for payload in ({}, {'consent': False}, {'consent': 'true'}, {'consent': True, 'prompt': '替换'}):
            self.assertEqual(api.post(path, json=payload).status_code, 422)
        self.outage = None
        self.calls.clear()
        with ThreadPoolExecutor(2) as pool:
            children = list(pool.map(lambda _: api.post(path, json={'consent': True}).json()['id'], range(2)))
        self.assertEqual(len(set(children)), 1)
        done = self.wait(children[0])
        self.assertEqual(done['status'], 'completed', done)
        self.assertEqual(done['continued_from'], job['id'])
        self.assertEqual(self.calls, ['checker', 'manager'])
        kinds = [e.get('details', {}).get('kind') for e in done['events']]
        self.assertEqual(kinds.count('reused'), 4)
        self.assertEqual(kinds.count('received'), 2)
        old = api.get('/api/tasks/' + job['id']).json()
        self.assertEqual(old['status'], 'failed')
        self.assertEqual(old['continued_as'], children[0])
        self.assertNotIn('files', old)
        self.assertEqual(api.post(path, json={'consent': True}).json()['id'], children[0])
        with Store(self.root / 'api').connection() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM handoff_steps').fetchone()[0], 0)

    def test_team_owner_csrf_and_idempotent_resume(self):
        from secrets import token_urlsafe

        self.enterContext(patch.object(Gateway, '_call', autospec=True, side_effect=self.reply))
        app = create_app(data_dir=self.root / 'team', team=True)
        api = self.api = self.enterContext(TestClient(app))
        peer = TestClient(app)
        self.addCleanup(peer.close)
        start = {'X-Office-Session': 'start'}
        form = {'login': 'writer12', 'password': token_urlsafe(18), 'name': '作者', 'space': '续办验证'}
        api.post('/api/bootstrap', headers=start, json=form).raise_for_status()
        api.headers['X-Office-Session'] = api.get('/api/session').json()['csrf']
        code = api.post('/api/invites').json()['code']
        peer.post(
            '/api/join',
            headers=start,
            json={'login': 'peer12', 'password': token_urlsafe(18), 'name': '其他成员', 'code': code},
        ).raise_for_status()
        peer.headers['X-Office-Session'] = peer.get('/api/session').json()['csrf']
        failed = self.fail_quarter()
        link = '/api/tasks/' + failed['id'] + '/resume'
        req = {'consent': True}
        self.assertEqual(peer.post(link, json=req).status_code, 404)
        self.assertEqual(api.post(link, json=req, headers={'X-Office-Session': 'invalid'}).status_code, 403)
        self.outage = None
        self.calls.clear()
        child = api.post(link, json=req).json()['id']
        self.assertEqual(self.wait(child)['status'], 'completed')
        self.assertEqual(peer.post(link, json=req).status_code, 404)
        self.assertEqual(peer.get('/api/tasks/' + child).status_code, 404)
        self.assertEqual(api.post(link, json=req).json()['id'], child)
        self.assertEqual(self.calls, ['checker', 'manager'])

    def test_repeated_interruption_then_success_keeps_original_prefix(self):
        api = self.client()
        first = self.fail_quarter()
        self.outage = 'manager'
        self.calls.clear()

        def resume(task):
            response = api.post('/api/tasks/' + task['id'] + '/resume', json={'consent': True})
            response.raise_for_status()
            return self.wait(response.json()['id'])

        second = resume(first)
        self.assertEqual(second['saved_steps'], 5)
        self.assertEqual(self.calls, ['checker', 'manager', 'manager'])
        self.outage = None
        self.calls.clear()
        self.assertEqual(resume(second)['status'], 'completed')
        self.assertEqual(self.calls, ['manager'])
        self.assertEqual(resume(first)['id'], second['id'])

    def test_retry_after_file_write_failure_makes_no_inference(self):
        api = self.client()
        write = Path.write_text

        def disk_full(path, *args, **kwargs):
            if path.name == 'report.md':
                raise OSError('simulated disk full')
            return write(path, *args, **kwargs)

        with patch.object(Path, 'write_text', disk_full):
            task = self.wait(api.post('/api/tasks', json={'prompt': '行政部第一季度工作汇报'}).json()['id'])
        self.assertEqual(task['status'], 'failed')
        self.assertEqual(task['saved_steps'], 6)
        self.assertNotIn('files', task)
        self.calls.clear()
        child = api.post('/api/tasks/' + task['id'] + '/resume', json={'consent': True}).json()['id']
        result = self.wait(child)
        self.assertEqual(result['status'], 'completed')
        self.assertIn('80%', api.get(result['files']['md']).text)
        self.assertFalse(self.calls)

    def test_writer_cannot_replace_facts_with_chinese_ratios(self):
        cases = [
            ('满意度为八成五。', False),
            ('出勤为九成五以上。', False),
            ('达到百分之九十。', False),
            ('约五分之四。', False),
            ('建议逐一核对完成情况。', True),
            ('第一成果需核实。', True),
        ]
        for text, ok in cases:
            with (
                self.subTest(text=text),
                patch.object(Gateway, '_call', autospec=True, side_effect=self.reply),
            ):
                self.answers = iter([{'paragraphs': {'overview': text}}] * 2)
                args = (
                    'trial',
                    'writer',
                    'ai',
                    {'brief': {}, 'facts': {}, 'joint': []},
                    {'sections': [{'key': 'overview', 'heading': '摘要', 'uses': []}]},
                    {'data': {}},
                    lambda *a, **k: None,
                )
                if ok:
                    self.assertEqual(perform(*args)['blocks'][0]['text'], text)
                else:
                    with self.assertRaises(HandoffError) as err:
                        perform(*args)
                    self.assertEqual(err.exception.category, 'paragraphs')

    def test_survey_count_and_share_can_move_in_opposite_directions(self):
        from office_tools.review import examine

        survey = {
            'table': [['2026-01', 12, 11, 91.67], ['2026-02', 12, 11, 91.67], ['2026-03', 16, 12, 75]],
            'metrics': [
                {'label': k, 'value': v}
                for k, v in [('有效问卷', 40), ('满意', 34), ('满意度', 85), ('空白评分', 2)]
            ],
            'count': 42,
        }

        def errors(text):
            return examine(
                [{'key': 'overview', 'heading': '本期观察', 'text': text}], {'surveys': survey}, {}
            )['numbers']

        for claim in [
            '后段某月满意度较前期下降，满意份数减少。',
            '满意问卷数量有所回落。',
            '有效问卷数下降。',
            '低分份数下降。',
            '满意度明显提高。',
        ]:
            self.assertTrue(errors(claim), claim)
        for claim in [
            '满意度下降，满意份数增加。',
            '满意度下降不代表满意份数减少。',
            '低分问卷数量增加。',
            '建议核对满意份数是否减少。',
            '满意度同比增长。',
        ]:
            self.assertFalse(errors(claim), claim)
        survey['table'].reverse()
        self.assertFalse(errors('满意份数下降，满意度提高。'))
        self.assertTrue(errors('满意份数增加。'))
        survey['table'] = [['一月', 12, 11, 91.67], ['二月', 16, 12, 75], ['三月', 12, 11, 91.67]]
        self.assertFalse(errors('满意份数先增加后减少。'))

    def test_rankings_keep_count_rate_and_attendance_gap_separate(self):
        from office_tools.review import examine, period_extremes

        facts = {
            'attendance': {
                'table': [
                    ['2026-01', 180, 175, 97.22],
                    ['2026-02', 142, 130, 91.55],
                    ['2026-03', 180, 175, 97.22],
                ],
                'metrics': [
                    {'label': k, 'value': v} for k, v in [('应到', 502), ('实到', 480), ('出勤率', 95.62)]
                ],
            },
            'surveys': {
                'table': [['2026-01', 12, 11, 91.67], ['2026-02', 12, 11, 91.67], ['2026-03', 16, 12, 75]],
                'metrics': [
                    {'label': k, 'value': v}
                    for k, v in [('有效问卷', 40), ('满意', 34), ('满意度', 85), ('空白评分', 2)]
                ],
                'count': 42,
            },
        }
        extremes = period_extremes(facts)
        self.assertEqual(extremes['满意度']['最低'], ['2026-03'])
        self.assertEqual(extremes['满意份数']['最高'], ['2026-03'])
        self.assertEqual(extremes['满意份数']['最低'], ['2026-01', '2026-02'])
        self.assertEqual(extremes['考勤差额']['最高'], ['2026-02'])

        def errors(text):
            return examine([{'key': 'overview', 'heading': '摘要', 'text': text}], facts, {})['numbers']

        for claim in [
            '末月有效问卷份数为分期最多而满意份数为分期最少。',
            '分期出勤率在中间月份回落至本期最低，该月应到与实到相差人日少于首月与末月。',
            '三月满意份数低于二月。',
            '二月人日差额最少。',
            '按月度汇总口径核对，应到与实到人日在多数月份保持一致，个别月份出现差额。',
        ]:
            self.assertTrue(errors(claim), claim)
        for claim in [
            '三月满意度最低，满意份数最高。',
            '末月满意份数多于首月。',
            '二月考勤差额高于首月与末月。',
            '不能推断末月满意份数为分期最少。',
            '建议核查三月满意份数是否低于二月。',
        ]:
            self.assertFalse(errors(claim), claim)

    def test_mixed_writer_keeps_calculated_summary_and_does_not_repeat_policy(self):
        facts = {
            'attendance': {
                'headline': '出勤汇总。',
                'table': [['一月', 10, 8, 80], ['二月', 10, 8, 80]],
                'metrics': [
                    {'label': k, 'value': v} for k, v in [('应到', 20), ('实到', 16), ('出勤率', 80)]
                ],
            },
            'surveys': {
                'headline': '问卷汇总。',
                'table': [['一月', 4, 4, 100], ['二月', 8, 5, 62.5]],
                'metrics': [
                    {'label': k, 'value': v}
                    for k, v in [('有效问卷', 12), ('满意', 9), ('满意度', 75), ('空白评分', 0)]
                ],
                'count': 12,
            },
        }
        refs = {
            'q1': {'text': '现行制度规定低分回访时限为5个工作日。'},
            'q2': {'text': '回访时限拟缩短至3个工作日，草案尚未通过审批。'},
        }
        sections = [
            {
                'key': key,
                'heading': key,
                'uses': [key] if key in facts else list(facts),
                'cites': list(refs) if key in ('records', 'limitations') else [],
            }
            for key in ['overview', 'attendance', 'surveys', 'joint', 'records', 'limitations']
        ]
        result = {'paragraphs': {s['key']: '建议复核原始资料并保留核对记录。' for s in sections}}
        with patch('office_flow.author.Gateway') as factory:
            gw = factory.return_value
            gw.business = True

            def relay(*args, **kwargs):
                packet = args[4]
                lead = packet['verified_notes']['overview']
                self.assertIn('出勤率 80%，实到比应到少 4 人日', lead)
                self.assertIn('满意度 75%，12 份有效问卷中有 3 份未达到满意标准', lead)
                self.assertEqual(packet['verified_extremes']['满意份数']['最高'], ['二月'])
                bad = {'paragraphs': dict(result['paragraphs'], surveys='末月满意份数最少。')}
                with self.assertRaises(HandoffError) as error:
                    args[5](json.dumps(bad))
                self.assertEqual(error.exception.category, 'comparison')
                self.assertTrue(args[5](json.dumps(result)))
                return json.dumps(result)

            gw.relay.side_effect = relay
            draft = perform(
                'trial',
                'writer',
                'ai',
                {'brief': {}, 'facts': facts, 'joint': [], 'citations': refs},
                {'sections': sections},
                {'data': {}},
                lambda *a, **k: None,
            )
        text = '\n'.join(b['text'] for b in draft['blocks'])
        self.assertIn('一月、二月 的差额最大，为 2 人日', text)
        self.assertIn('二月 满意 5 份，有效 8 份，满意度 62.5%', text)
        self.assertEqual(text.count('拟议的3个工作日'), 1)
        self.assertEqual(text.count('建议复核原始资料'), len(sections))

    def test_model_switch_stops_before_any_call(self):
        api = self.client()
        failed = self.fail_quarter()
        self.calls.clear()
        backend = {
            'port': int(os.getenv('OFFICE_PORT', '18799')),
            'provider': 'online',
            'model': 'changed',
            'tools': True,
        }
        (self.root / 'gateway/office-runtime.json').write_text(json.dumps(backend), encoding='utf8')
        child = api.post('/api/tasks/' + failed['id'] + '/resume', json={'consent': True}).json()['id']
        result = self.wait(child)
        self.assertIn('不一致', result['error'])
        self.assertFalse(self.calls)

    def test_withdrawn_or_changed_material_never_replayed(self):
        api = self.client()
        old = self.fail_quarter()
        self.calls.clear()
        self.outage = None
        data = collect('admin')
        data['metrics']['services'] += 1
        with patch('office_tools.collect', return_value=data):
            child = api.post('/api/tasks/' + old['id'] + '/resume', json={'consent': True}).json()['id']
            end = self.wait(child)
        self.assertEqual(end['status'], 'failed')
        self.assertIn('不一致', end['error'])
        self.assertEqual(self.calls, [])
        self.assertNotIn('saved_steps', end)

    def test_business_rejection_is_visible_and_not_resumable(self):
        api = self.client()
        self.answers = iter(
            [
                '行政服务满意度、服务办理情况',
                '8/10=80%',
                render('admin', collect('admin')),
                'PASS',
                'REJECT 建议缺少需要复核的对象',
            ]
        )
        t = self.wait(api.post('/api/tasks', json={'prompt': '行政部第一季度工作汇报'}).json()['id'])
        self.assertIn('缺少需要复核', t['rejection'])
        self.assertNotIn('saved_steps', t)
        self.assertEqual(
            api.post('/api/tasks/' + t['id'] + '/resume', json={'consent': True}).status_code, 409
        )
        self.assertNotIn('缺少需要复核', api.get('/api/tasks/' + t['id'] + '/activity').text)

    def test_restart_and_owner_scope(self):
        store = Store(self.root / 'store')
        store.start()
        with as_actor('original'):
            tid = store.submit('行政部', 'admin')['id']
            task = store.claim()
            gw = continuation.SavedGateway(store, task, lambda *a, **kw: None)
            with patch.object(Gateway, 'parse_request', return_value='行政部汇报'):
                gw.parse_request('行政部', 'admin')
        store.start()
        self.assertIsNone(store.claim())
        with as_actor('other'), self.assertRaises(HTTPException) as failure:
            continuation.resume(store, tid)
        self.assertEqual(failure.exception.status_code, 404)
        with as_actor('original'):
            self.assertEqual(store.tasks(tid)[0]['saved_steps'], 1)
            child = continuation.resume(store, tid)
            self.assertNotEqual(tid, child)

    def test_rewrite_resume_preserves_selection_and_refuses_stale_doc(self):
        api = self.client()
        for stale in (False, True):
            docid = api.post(
                '/api/reports',
                json={
                    'title': '工作报告',
                    'department': '技术部',
                    'period': '2026Q2',
                    'sources': ['sample-attendance'],
                    'blocks': [{'key': 'attendance', 'heading': '考勤', 'text': '📎请核对。保留这句'}],
                },
            ).json()['id']
            url = '/api/reports/' + docid
            self.outage = 'manager'
            sel = {'start': 1, 'quote': '请核对。'}
            req = {
                'key': 'attendance',
                'consent': True,
                'version': 1,
                'selection': sel,
                'instruction': '请统计岗核对日结单',
            }
            t = self.wait(api.post(url + '/assist', json=req).json()['id'])
            self.assertEqual(t['saved_steps'], 4)
            self.outage = None
            self.calls.clear()
            doc = api.get(url).json()
            if stale:
                api.put(
                    url, json={'version': 1, 'title': '新版本', 'status': 'draft', 'blocks': doc['blocks']}
                ).raise_for_status()
            r = api.post('/api/tasks/' + t['id'] + '/resume', json={'consent': True})
            if stale:
                self.assertEqual(r.status_code, 409)
                self.assertFalse(self.calls)
            else:
                end = self.wait(r.json()['id'])
                self.assertEqual(end['status'], 'completed')
                self.assertEqual(end['selection'], sel)
                self.assertEqual(self.calls, ['manager'])
                self.assertEqual(api.get(url).json()['blocks'], doc['blocks'])
