"""No network access. Validate structured local authoring and the approved data boundary."""

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from office_api.main import create_app
from office_flow import author, ollama
from office_flow.gateway import Gateway, HandoffError
from office_tools.editorial import executive_summary, survey_contrast


class StructuredLocalTests(unittest.TestCase):
    def setUp(self):
        Path('.runtime').mkdir(exist_ok=True)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir='.runtime')))
        self.enterContext(patch.dict(os.environ, OFFICE_TEAM_DIR=str(self.root / 'no-gateway')))
        self.enterContext(
            patch.object(Gateway, '_call', side_effect=AssertionError('Unexpected OpenClaw request'))
        )
        self.tag = {'name': ollama.MODEL, 'model': ollama.MODEL, 'size': 3324173934, 'digest': 'a' * 64}
        self.details = {'capabilities': ['completion', 'tools']}
        self.packets = []
        self.enterContext(patch.object(ollama, '_request', side_effect=self.answer))

    def test_selected_model_uses_custom_api_directory_even_when_online_is_active(self):
        (self.root / 'models.json').write_text(
            json.dumps(
                {
                    'version': 1,
                    'active': 'deepseek',
                    'providers': {
                        'deepseek': {'kind': 'online', 'model': 'cloud-model'},
                        'ollama': {'kind': 'ollama', 'model': 'local-model:7b'},
                    },
                }
            ),
            encoding='utf8',
        )
        self.assertEqual(ollama.selected_model(self.root), 'local-model:7b')

    def answer(self, path, body=None):
        if path == '/api/tags':
            return {'models': [self.tag]}
        if path == '/api/show':
            return self.details
        self.assertEqual(path, '/api/chat')
        self.assertEqual(body['model'], ollama.MODEL)
        self.assertFalse(body['think'])
        self.assertFalse(body['stream'])
        self.assertNotIn('tools', body)
        obj = json.loads(body['messages'][1]['content'])
        self.packets.append(obj)
        fields = body['format']['properties']
        self.assertFalse(body['format']['additionalProperties'])
        if hasattr(self, 'answers'):
            value = next(self.answers)
        elif 'chapters' in fields:
            value = {
                'chapters': {
                    s['key']: {'heading': s['topic'], 'goal': '核对本期资料和处理边界'}
                    for s in obj['outline_slots']
                }
            }
        elif 'priority' in fields:
            value = {'focus': '先看低分问卷', 'limits': '没有个案结论', 'priority': obj['allowed_priority']}
        elif 'paragraphs' in fields:
            value = {
                'paragraphs': {
                    s['key']: ('A' if s['key'] in obj.get('choices', {}) else '建议逐项核实。')
                    for s in obj['approved']
                }
            }
        else:
            value = {
                'numbers': True,
                'citations': True,
                'logic': True,
                'style': '',
                'passed': True,
                'reason': '章节与证据一致。',
            }
        return {
            'model': ollama.MODEL,
            'done': True,
            'message': {'role': 'assistant', 'content': json.dumps(value)},
            'prompt_eval_count': 20,
            'eval_count': 15,
        }

    def test_model_provenance_required(self):
        self.assertEqual(ollama.installed(), self.tag['digest'])
        for data, key, value in [
            (self.tag, 'remote_host', 'nonlocal'),
            (self.details, 'remote_model', 'cloud'),
            (self.tag, 'size', 12),
            (self.tag, 'digest', 'bad'),
            (self.details, 'capabilities', ['embedding']),
        ]:
            with patch.dict(data, {key: value}), self.assertRaises(HandoffError):
                ollama.installed()
        self.assertFalse(self.packets)

    def test_transport_never_follows_redirect_or_exposes_upstream_text(self):
        with (
            patch.object(ollama, '_request', new=self.original),
            patch.object(ollama.http.client, 'HTTPConnection') as ctor,
        ):
            c = ctor.return_value
            c.getresponse.return_value.status = 302
            with self.assertRaises(HandoffError):
                ollama.installed()
            ctor.assert_called_once_with('127.0.0.1', 11434, timeout=5)
            self.assertEqual(c.request.call_count, 1)
            c.close.assert_called_once()
            c.getresponse.return_value.status = 200
            c.getresponse.return_value.read.return_value = b'{"error":"PRIVATE"}'
            with self.assertRaises(HandoffError) as error:
                ollama.installed()
            self.assertNotIn('PRIVATE', str(error.exception))

    original = staticmethod(ollama._request)

    def test_bad_verdict_cannot_turn_into_approval(self):
        passed = {
            'numbers': True,
            'citations': True,
            'logic': True,
            'style': '',
            'passed': True,
            'reason': '全部核对完毕',
        }
        self.answers = iter([{**passed, 'logic': False, 'passed': False, 'reason': ''}, passed])
        with self.assertRaises(HandoffError) as error:
            ollama.OllamaDraft(lambda *a, **kw: None).generate('checker', '核对', {}, author.review_decision)
        self.assertEqual(error.exception.category, 'reason')
        self.assertEqual(len(self.packets), 2)

    def test_oversized_material_rejected_without_silent_clipping(self):
        with self.assertRaises(HandoffError) as error:
            ollama.OllamaDraft(lambda *a, **kw: None).generate(
                'checker', '核对', {'brief': {'prompt': '测' * 12000}}, author.review_decision
            )
        self.assertEqual(error.exception.category, 'context')
        self.assertFalse(self.packets)

    def test_planner_cannot_edit_source_bindings(self):
        self.answers = iter(
            [{'chapters': {'records': {'heading': '核对', 'goal': '核实', 'cites': ['q3']}}}] * 2
        )
        with self.assertRaises(HandoffError):
            author.plan_with_slots(
                ollama.OllamaDraft(lambda *a, **kw: None),
                {'prompt': '只用原文', 'available': {}},
                {},
                {'q1': {}, 'q2': {}},
            )
        self.assertTrue(all(p['outline_slots'][0]['cites'] == ['q1', 'q2'] for p in self.packets))

    def test_gateway_named_rows_are_lossless_and_cannot_rebind_sources(self):
        brief = {'prompt': '只用原文', 'available': {}}
        chapter = {'key': 'records', 'goal': '对照两份摘录', 'heading': '时限对照'}
        with patch.object(
            author, 'handoff', side_effect=lambda *args: args[-1](json.dumps({'chapters': rows}))
        ):
            rows = [chapter]
            result = author.plan_with_slots(object(), brief, {}, {'q1': {}, 'q2': {}})
            self.assertEqual(result['sections'], [{**chapter, 'uses': [], 'cites': ['q1', 'q2']}])
            for rows in (
                [],
                [chapter, chapter],
                [{**chapter, 'key': 'wrong'}],
                [{**chapter, 'cites': ['q2']}],
                [{'heading': '测试', 'goal': '少了编号'}],
                [{**chapter, 'key': []}],
                ['无效'],
            ):
                with self.subTest(rows=rows), self.assertRaises(HandoffError):
                    author.plan_with_slots(object(), brief, {}, {'q1': {}, 'q2': {}})

    def test_mixed_rule_and_model_are_distinct(self):
        with TestClient(create_app(data_dir=self.root / 'db', team=False)) as client:
            self.assertTrue(client.get('/api/author/local-model').json()['available'])
            self.assertFalse(self.packets)
            area = {
                'sources': ['sample-attendance', 'sample-projects'],
                'department': '技术部',
                'period': '2026Q2',
                'title': '季度复盘',
                'prompt': '分析本期考勤和项目，提出行动建议',
            }
            fingerprint = client.post('/api/author/preview', json=area).json()['fingerprint']
            data = {
                **area,
                'engine': 'ollama',
                'consent': False,
                'request_id': uuid4().hex,
                'fingerprint': fingerprint,
            }
            self.assertEqual(client.post('/api/author/start', json=data).status_code, 422)
            self.assertFalse(self.packets)
            data['consent'] = True
            job = client.post('/api/author/start', json=data).json()['id']
            path = '/api/author/' + job

            def wait():
                for _ in range(200):
                    task = client.get(path).json()
                    if task['status'] not in ('running', 'queued'):
                        return task
                    time.sleep(0.02)
                self.fail('queue did not finish')

            task = wait()
            self.assertEqual(task['status'], 'awaiting')
            self.assertEqual(len(self.packets), 1)
            self.assertEqual(set(self.packets[0]), {'brief', 'outline_slots'})
            cmd = {'outline': task['steps'][0]['content'], 'revision': task['revision'], 'consent': False}
            self.assertEqual(client.post(path + '/approve', json=cmd).status_code, 422)
            cmd['consent'] = True
            client.post(path + '/approve', json=cmd).raise_for_status()
            task = wait()
            self.assertEqual(task['status'], 'completed')
            self.assertEqual(len(self.packets), 5)
            self.assertTrue(task['steps'][-1]['content']['rubric']['numbers'])
            doc = client.get('/api/reports/' + task['doc_id']).json()
            self.assertEqual(doc['status'], 'draft')
            events = client.get('/api/tasks/' + job + '/activity').json()
            self.assertEqual(events['engine'], 'ollama')
            self.assertFalse(any(e['details']['kind'] == 'sent' for e in events['events']))
            self.assertNotIn('季度复盘', str(events))

    def test_local_api_separate_quote_confirmation_and_failure_copy(self):
        with TestClient(create_app(data_dir=self.root / 'quoted', team=False)) as client:
            quote = '现行制度规定低分回访时限为5个工作日。'
            client.post(
                '/api/knowledge/import',
                params={'filename': 'PRIVATE_SOURCE.txt'},
                content=quote.encode(),
                headers={'Content-Type': 'application/octet-stream'},
            ).raise_for_status()
            hits = client.post('/api/knowledge/search', json={'query': quote}).json()['items']
            area = {
                'department': '模拟部门',
                'period': '2026Q1',
                'title': '复核',
                'prompt': '核对制度',
                'sources': [],
                'references': [{'id': hits[0]['id'], 'quote': quote}],
            }
            preview = client.post('/api/author/preview', json=area).json()
            start = {
                **area,
                'engine': 'ollama',
                'request_id': uuid4().hex,
                'fingerprint': preview['fingerprint'],
                'consent': True,
            }
            tid = client.post('/api/author/start', json=start).json()['id']
            path = '/api/author/' + tid

            def wait():
                for _ in range(200):
                    job = client.get(path).json()
                    if job['status'] not in ('queued', 'running'):
                        return job
                    time.sleep(0.025)
                self.fail('job timeout')

            task = wait()
            self.assertEqual(task['status'], 'awaiting')
            self.assertNotIn(quote, str(self.packets))
            cmd = {'revision': task['revision'], 'outline': task['steps'][0]['content'], 'consent': True}
            self.assertEqual(client.post(path + '/approve', json=cmd).status_code, 422)
            self.assertEqual(len(self.packets), 1)
            with patch.dict(self.tag, {'remote_model': 'remote-alias'}):
                client.post(path + '/approve', json={**cmd, 'share_quotes': True}).raise_for_status()
                failed = wait()
                self.assertEqual(failed['status'], 'failed')
                self.assertEqual(failed['stage'], 'data')
                self.assertFalse(client.get('/api/author/local-model').json()['available'])
            self.assertEqual(
                client.post(
                    path + '/retry', json={'revision': failed['revision'], 'consent': True}
                ).status_code,
                422,
            )
            copied = client.post(
                path + '/local-copy', json={'revision': failed['revision'], 'consent': False}
            ).json()['id']
            self.assertEqual(client.get('/api/author/' + copied).json()['engine'], 'local')
            self.assertEqual(len(self.packets), 1)
            client.post(
                path + '/retry', json={'revision': failed['revision'], 'consent': True, 'share_quotes': True}
            ).raise_for_status()
            done = wait()
            self.assertEqual(done['status'], 'completed')
            self.assertEqual(len(self.packets), 5)
            self.assertNotIn('PRIVATE_SOURCE', str(self.packets))
            self.assertTrue(all(p['excerpts'] == {'q1': quote} for p in self.packets[1:]))

    def test_quotes_only_after_approval_and_in_scope(self):
        snap = {
            'brief': {'prompt': '对照时限', 'available': {}, 'quote_keys': ['q1', 'q2']},
            'facts': {},
            'joint': [],
            'citations': {'q1': {'text': '可见摘录', 'name': 'PRIVATE_NAME'}, 'q2': {'text': 'FORBIDDEN'}},
        }
        outline = author.perform('case', 'planner', 'ollama', snap, None, {}, lambda *a, **kw: None)
        self.assertNotIn('可见摘录', str(self.packets))
        outline['sections'][0]['cites'] = ['q1']
        author.perform('case', 'data', 'ollama', snap, outline, {}, lambda *a, **kw: None)
        self.assertEqual(self.packets[-1]['excerpts'], {'q1': '可见摘录'})
        self.assertNotIn('FORBIDDEN', str(self.packets))
        self.assertNotIn('PRIVATE_NAME', str(self.packets))

    def test_single_source_actions_remain_bound_to_their_own_topic(self):
        from office_api.examples import CASES, inputs
        from office_tools.datasets import analyze, normalize, parse_file

        for case, required, excluded in [('operations', '日结单', '请假'), ('delivery', '项目办', '回访')]:
            spec = CASES[case]
            facts = {
                key: analyze(
                    normalize(parse_file(name, raw), key, mapping), key, spec['department'], spec['period']
                )
                for key, name, raw, mapping in inputs(case)
            }
            brief = {'prompt': '复盘数据和行动建议', 'available': list(facts)}
            snapshot = {'brief': brief, 'facts': facts, 'joint': []}
            for engine in ('ollama', 'local'):
                sections = author.local_outline(brief)
                writer = author.perform(
                    'test', 'writer', engine, snapshot, sections, {'data': {}}, lambda *a, **k: None
                )
                text = ''.join(s['text'] for s in writer['blocks'])
                self.assertIn(required, text)
                self.assertNotIn(excluded, text)
                self.assertIn(('280 次' if case == 'operations' else '2 个标记为延期'), text)
                if engine == 'ollama':
                    self.assertIn('actions', writer['action_choices'])
                else:
                    self.assertNotIn('action_choices', writer)

    def test_single_month_is_not_a_peak_and_ties_are_explicit(self):
        from office_tools.datasets import analyze

        def service(values):
            rows = [
                {'date': f'2026-0{i}', 'department': '窗口', 'count': value}
                for i, value in enumerate(values, 1)
            ]
            return analyze(rows, 'services', '窗口', '2026Q1')

        one = service([280])
        self.assertNotIn('最高', one['insight'])
        self.assertIn('1 条', one['insight'])
        self.assertIn('并列最高', service([3, 2, 3])['insight'])
        self.assertIn('各期办理量相同', service([3, 3, 3])['insight'])
        self.assertIn('2026-02', service([1, 3, 2])['insight'])
        one['period_change'] = '减少 120 次'
        self.assertEqual(
            executive_summary(['services'], {'services': one}), '本期共办理 280 次，较上期减少 120 次。'
        )

    def test_joint_service_feedback_requires_a_real_peak(self):
        from office_tools.brief import combine

        surveys = {'table': [['2026-02', 5, 4, 80]]}
        for values in ([20], [20, 20]):
            table = [[f'2026-0{i}', value] for i, value in enumerate(values, 2)]
            (joint,) = combine({'services': {'table': table}, 'surveys': surveys})
            self.assertNotRegex(joint['heading'] + joint['text'], '峰值|最高')
            self.assertIn('80%', joint['text'])

    def test_tied_attendance_rates_and_gap_sizes_are_distinct(self):
        from office_tools.brief import combine
        from office_tools.datasets import analyze

        rows = [
            {'department': '甲', 'date': f'2026-0{i}', 'expected': total, 'attended': part}
            for i, (total, part) in enumerate([(10, 8), (50, 40), (10, 10)], 1)
        ]
        surveys = {'table': [[r['date'], 4, 2, 50] for r in rows]}
        sections = [{'key': 'attendance', 'uses': ['attendance']}]
        for march, other in ((8, 4), (10, 2)):
            data = analyze([*rows[:2], dict(rows[2], attended=march)], 'attendance', '甲', '2026Q1')
            facts = {'attendance': data, 'surveys': surveys}
            (joint,) = combine(facts)
            if march == 8:
                self.assertNotIn('最低', data['insight'] + joint['text'])
            else:
                self.assertIn('2026-01、2026-02 的出勤率并列最低', data['insight'])
                self.assertIn('并列最低', joint['text'])
            self.assertIn('以 2026-01 为例', joint['text'])
            finding = author.period_notes(sections, facts, [])['attendance']
            self.assertIn(f'2026-02 的考勤差额超过其余各期合计的 {other} 人日', finding)
        for period, expected in (('2026-02', '只有一个统计期'), ('2026Q1', '全部集中在 2026-02')):
            data = analyze([dict(rows[0], attended=10), *rows[1:]], 'attendance', '甲', period)
            self.assertIn(expected, author.period_notes(sections, {'attendance': data}, [])['attendance'])

    def test_ollama_rejects_extra_keys_and_action_outside_choices(self):
        self.answers = iter(
            [
                {'paragraphs': {'services': 'C', 'actions': 'A'}},
                {'paragraphs': {'services': 'A', 'actions': 'A', 'extra': 'B'}},
            ]
        )
        section = {'key': 'services', 'heading': '办理量', 'uses': ['services']}
        snap = {
            'brief': {'prompt': '复核办理量'},
            'facts': {'services': {'headline': '汇总', 'table': [['本期', 21]], 'metrics': []}},
            'joint': [],
        }
        with self.assertRaises(HandoffError):
            author.perform(
                'test',
                'writer',
                'ollama',
                snap,
                {'sections': [section, {**section, 'key': 'actions'}]},
                {'data': {}},
                lambda *a, **kw: None,
            )
        self.assertEqual(len(self.packets), 2)
        shape = ollama.schema('manager', {})['properties']
        self.assertEqual(shape['passed'], {'type': 'boolean'})
        self.assertEqual(shape['logic'], {'type': 'boolean'})
        self.assertNotRegex('文中有3处', shape['reason']['pattern'])

    def test_different_denominators_and_missing_periods(self):
        text = survey_contrast([['2026-01', 12, 11, 91.67], ['2026-03', 16, 12, 75]])
        self.assertIn('满意份数增加 1 份', text)
        self.assertIn('有效问卷数增加 4 份', text)
        self.assertIn('下降 16.67 个百分点', text)
        self.assertNotIn('环比', text)
        self.assertIn('上升 10 个百分点', survey_contrast([['上期', 10, 8, 80], ['本期', 10, 9, 90]]))
        self.assertIn('按表中精度持平', survey_contrast([['上期', 10, 8, 80], ['本期', 5, 4, 80]]))
        self.assertEqual(
            executive_summary(['a'], {'a': {'headline': '允许'}, 'b': {'headline': '不可见'}}), '允许'
        )

    def test_month_level_low_count_is_checked_against_the_same_period(self):
        from office_tools.review import examine

        facts = {
            'surveys': {
                'table': [['2026-01', 12, 11, 91.67], ['2026-02', 12, 11, 91.67], ['2026-03', 16, 12, 75]],
                'metrics': [
                    {'label': '有效问卷', 'value': 40},
                    {'label': '满意', 'value': 34},
                    {'label': '满意度', 'value': 85},
                    {'label': '空白评分', 'value': 2},
                ],
                'count': 42,
            }
        }
        wrong = examine(
            [{'key': 'surveys', 'heading': '问卷', 'text': '三月低于满意标准的有效评分有六份。'}], facts, {}
        )['numbers']
        right = examine(
            [{'key': 'surveys', 'heading': '问卷', 'text': '三月低于满意标准的有效评分有四份。'}], facts, {}
        )['numbers']
        self.assertTrue(any('低分份数' in item for item in wrong))
        self.assertEqual(right, [])

    def test_gateway_writer_accepts_only_exact_named_flat_paragraphs(self):
        section = {'key': 'services', 'heading': '办理量', 'uses': ['services']}
        snap = {
            'brief': {'prompt': '复核办理量', 'available': ['services']},
            'facts': {
                'services': {
                    'headline': '汇总',
                    'table': [['2026-04', 21]],
                    'metrics': [{'label': '服务量', 'value': 21}],
                }
            },
            'joint': [],
        }
        with patch('office_flow.author.Gateway') as factory:
            gateway = factory.return_value
            gateway.business = True
            gateway.relay.return_value = json.dumps({'services': '建议核对日结单。'}, ensure_ascii=False)
            result = author.perform(
                'test', 'writer', 'ai', snap, {'sections': [section]}, {'data': {}}, lambda *a, **kw: None
            )
        self.assertIn('建议核对日结单。', result['blocks'][0]['text'])

    def test_planner_scope_rejects_dimensions_absent_from_project_or_single_month_data(self):
        self.assertRaises(
            HandoffError,
            author.validate_planner_scope,
            {
                'sections': [
                    {'key': 'projects', 'heading': '项目峰值', 'goal': '逐月比较服务量', 'uses': ['projects']}
                ]
            },
            {'available': ['projects']},
            {'projects': {'table': [['已完成', 2]]}},
        )
        self.assertRaises(
            HandoffError,
            author.validate_planner_scope,
            {
                'sections': [
                    {
                        'key': 'joint',
                        'heading': '办理高峰',
                        'goal': '判断峰值和因果',
                        'uses': ['services', 'surveys'],
                    }
                ]
            },
            {'available': ['services', 'surveys']},
            {'services': {'table': [['2026-04', 280]]}, 'surveys': {'table': [['2026-04', 4, 3, 75]]}},
        )
