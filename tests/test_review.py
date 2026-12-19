"""Regression cases for scoped quarterly summaries and independent review decisions."""

import json
import unittest
from copy import deepcopy
from unittest.mock import patch

from office_api.workspace import markdown
from office_flow import _compose_verified, _write_sections, _writing_basis, author
from office_flow.gateway import HandoffError
from office_tools import check, collect, render
from office_tools.brief import _attendance_feedback
from office_tools.review import blocking, comparative_note, examine, review_copy

QUOTES = {
    'q1': '现行制度规定低分回访时限为5个工作日。',
    'q2': '回访时限拟缩短至3个工作日，草案尚未通过审批。',
}
VERDICT = {
    'passed': True,
    'reason': '原文与口径相符',
    'style': '建议缩短长句',
    'numbers': True,
    'citations': True,
    'logic': True,
}


def snapshot():
    return {'facts': {}, 'brief': {}, 'joint': [], 'citations': {k: {'text': v} for k, v in QUOTES.items()}}


def block(text='请逐笔核对回访台账。'):
    return {'key': 'records', 'heading': '回访时限', 'cites': list(QUOTES), 'text': text}


def facts():
    return {
        'surveys': {
            'headers': ['月份', '有效问卷', '满意', '满意度'],
            'table': [['一月', 4, 3, 75], ['二月', 6, 5, 83.33]],
            'metrics': [
                {'label': k, 'value': v}
                for k, v in [('有效问卷', 10), ('满意', 8), ('空白评分', 1), ('满意度', 80)]
            ],
            'count': 11,
            'headline': '汇总满意度为80%。',
            'insight': '另有空白评分。',
            'sample': True,
            'name': '原始模拟表',
            'note': '排除空白',
        }
    }


class ReviewTest(unittest.TestCase):
    def test_strict_decision(self):
        self.assertTrue(author.review_decision(json.dumps(VERDICT))['passed'])
        for diff in (
            {'passed': False},
            {'logic': False},
            {'style': 1},
            {'reason': ' '},
            {'citations': 'true'},
            {'numbers': 1},
            {'reason': '第1项'},
            {'style': '缩短2句'},
            {'other': True},
        ):
            with self.subTest(diff=diff), self.assertRaises((ValueError, HandoffError)):
                author.review_decision(json.dumps(VERDICT | diff))
        failure = author.review_decision(
            json.dumps(VERDICT | {'passed': False, 'citations': False, 'style': ''})
        )
        self.assertFalse(failure['passed'])
        self.assertFalse(failure['rubric']['citations'])

    def test_review_view_matches_body_without_names_or_mutation(self):
        blocks = [{'key': 'surveys', 'heading': '评价', 'text': '请核对台账。', 'cites': ['q1']}, block()]
        original = deepcopy(blocks)
        sources = {
            k: {'text': v, 'name': '内部文件', 'locator': '位置', 'digest': '1' * 64}
            for k, v in QUOTES.items()
        }
        view = review_copy(blocks, facts(), QUOTES)
        doc = markdown(
            {
                'title': '测试',
                'blocks': blocks,
                'citations': sources,
                'evidence': facts(),
                'department': '模拟部',
                'period': '2026Q1',
            },
            native=True,
        )
        body = doc.split('## 文档出处')[0]
        self.assertEqual(
            body.strip(), '# 测试\n\n' + '\n\n'.join('## ' + b['heading'] + '\n\n' + b['text'] for b in view)
        )
        self.assertEqual(original, blocks)
        self.assertEqual(str(view).count(QUOTES['q1']), 1)
        self.assertNotIn('内部文件', str(view))
        self.assertNotIn('原始模拟表', str(view))

    def test_style_is_optional_even_in_local_mode(self):
        b = block('持续赋能。' + '细' * 205)
        checks = examine([b], {}, QUOTES)
        self.assertEqual(len(checks['style']), 2)
        self.assertFalse(blocking(checks))
        decision = self.perform(b, 'local')
        self.assertTrue(decision['passed'])
        self.assertNotIn('rubric', decision)

    def perform(self, b, engine='ai'):
        return author.perform(
            'demo',
            'checker',
            engine,
            snapshot(),
            {'sections': [{'key': 'records', 'cites': list(QUOTES)}]},
            {'writer': {'blocks': [b]}, 'data': {}},
            lambda *a, **k: None,
        )

    @patch('office_flow.author.Gateway')
    def test_detailed_contract_cannot_downgrade_or_override_local_conflict(self, factory):
        gateway = factory.return_value
        gateway.business = True

        def answer(*args, **kwargs):
            self.assertEqual(kwargs['structured'], 'verdict')
            self.assertEqual(set(args[4]['review_contract']), set(VERDICT))
            self.assertIn(QUOTES['q2'], args[4]['candidate'][0]['text'])
            with self.assertRaises(HandoffError):
                args[5](json.dumps({'passed': True, 'reason': '通过'}))
            return json.dumps(VERDICT)

        gateway.relay.side_effect = answer
        self.assertTrue(self.perform(block())['rubric']['logic'])
        self.assertFalse(self.perform(block('草案已获批。'))['passed'])
        gateway.relay.assert_called_once()

    def test_outline_and_quotation_ids(self):
        for refs in (['q1', 'q1'], ['q3'], [], ['q2', 'q1']):
            b = dict(block(), cites=refs)
            self.assertTrue(examine([b], {}, QUOTES, [block()])['citations'])
        self.assertTrue(examine([block()], {}, {'q1': QUOTES['q1']})['citations'])
        self.assertFalse(blocking(examine([block()], {}, QUOTES, [block()])))

    def test_deductions_check_actual_claims(self):
        for claim in [
            '草案尚未送审。',
            '草案尚未进入审批流程。',
            '草案正在审批中。',
            '缺勤导致满意度降低。',
            '满意度下滑源于排班。',
        ]:
            self.assertTrue(blocking(examine([block(claim)], {}, QUOTES)), claim)
        for cautious in [
            '不能确定排班导致满意度降低。',
            '满意度下滑并非由出勤决定。',
            '建议核查排班是否影响满意度。',
            '未获批不代表尚未送审。',
            '草案尚未通过审批。',
        ]:
            self.assertFalse(blocking(examine([block(cautious)], {}, QUOTES)), cautious)
        source = dict(QUOTES, q2='草案尚未送审。')
        self.assertFalse(blocking(examine([block('草案尚未送审。')], {}, source)))

    def test_deadline_conclusion_is_scoped_to_matching_excerpts(self):
        note = author.deadline_note(block(), QUOTES)
        self.assertIn('5个工作日', note)
        self.assertIn('3个工作日尚未获批', note)
        self.assertIn('无法据此判断', note)
        self.assertEqual(note, author.deadline_note(dict(block(), cites=['q2', 'q1']), QUOTES))
        for k in ['回访', '工作日']:
            self.assertFalse(author.deadline_note(block(), dict(QUOTES, q2=QUOTES['q2'].replace(k, '受理'))))
        self.assertFalse(author.deadline_note(dict(block(), cites=['q2']), QUOTES))
        self.assertFalse(author.deadline_note(block(), dict(QUOTES, q2=QUOTES['q2'] + '另外附有个案。')))
        section = {'key': 'records', 'heading': '制度对照', 'uses': [], 'cites': list(QUOTES)}
        output = author.perform(
            'demo', 'writer', 'local', snapshot(), {'sections': [section]}, {'data': {}}, None
        )
        self.assertIn(note, output['blocks'][0]['text'])
        self.assertTrue(self.perform(output['blocks'][0], 'local')['passed'])

    def test_project_service_and_attendance_totals(self):
        for kind, table, values in [
            ('services', [['周一', 0], ['周二', 6]], {'服务量': 6, '有记录天数': 2}),
            ('projects', [['进行中', 3], ['已完成', 5]], {'项目总数': 8, '进行中': 3, '已完成': 5}),
            ('attendance', [['一月', 5, 4, 80]], {'应到': 5, '实到': 4, '出勤率': 80}),
        ]:
            entry = {'table': table, 'metrics': [{'label': k, 'value': v} for k, v in values.items()]}
            self.assertFalse(blocking(examine([], {kind: entry}, {})))
            entry['table'][0][1] += 1
            self.assertTrue(examine([], {kind: entry}, {})['numbers'])

    def test_recompute_and_invalid_rows(self):
        self.assertFalse(blocking(examine([], facts(), {})))
        for name, value in [
            ('count', 10),
            ('table', []),
            ('table', [['一月', 4]]),
            ('table', [['一月', 10, 8, 81]]),
            ('table', [['一月', 10, 8, 80], ['二月', 0, 0, 0]]),
            ('table', [['一月', '10', 8, 80]]),
            ('metrics', []),
        ]:
            f = facts()
            f['surveys'][name] = value
            self.assertTrue(examine([], f, {})['numbers'], (name, value))
        for metric in range(4):
            f = facts()
            f['surveys']['metrics'][metric]['value'] += 1
            self.assertTrue(examine([], f, {})['numbers'])
        self.assertFalse(blocking(examine([], {'attendance': {'headline': '旧版摘要'}}, {})))
        self.assertTrue(
            examine(
                [{'key': 'joint', 'heading': '对照', 'text': '补充'}], {}, {}, joint=[{'text': '原始测算'}]
            )['numbers']
        )

    def test_action_prioritizes_count_not_rate_and_handles_ties(self):
        rows = {'table': [['一月', 2, 1, 50], ['二月', 20, 16, 80]]}
        self.assertIn('二月 的 4 份', author.follow_up('surveys', rows))
        self.assertIn('二月 相差的 4 人日', author.follow_up('attendance', rows))
        rows['table'][1][2] = 19
        self.assertEqual(author.ACTION['surveys'], author.follow_up('surveys', rows))
        self.assertNotIn('低分', author.follow_up('surveys', {'table': [['三月', 10, 10, 100]]}))

    def test_monthly_low_points(self):
        attendance = {'一月': ['一月', 10, 8], '二月': ['二月', 10, 9]}
        surveys = {'一月': ['一月', 12, 11], '二月': ['二月', 16, 12]}
        text = _attendance_feedback(attendance, surveys)
        self.assertIn('4 份', text)
        self.assertIn('不同月份', text)
        surveys['一月'] = ['一月', 4, 3]
        self.assertFalse(comparative_note(attendance, surveys, list(surveys)))
        self.assertIn('没有', _attendance_feedback(attendance, {}))

    def test_remainder_and_cross_department_advice(self):
        data = collect('tech')
        baseline = render('tech', data)

        def errors(summary, action='建议核对请假记录。'):
            return check(
                'tech', data, _compose_verified(baseline, json.dumps({'summary': summary, 'action': action}))
            )

        summary = '数据归档服务仍在进行中。其余已登记项目均已完成。'
        self.assertFalse(errors(summary))
        self.assertTrue(errors(summary, '建议行政部核实问卷。'))
        for text in [
            '所有项目均已完成。',
            '其他项目均已完成。',
            '数据归档服务已完成。',
            summary + '所有项目已完成。',
        ]:
            self.assertTrue(errors(text), text)
        admin = collect('admin')
        self.assertTrue(check('admin', admin, render('admin', admin).replace('\n', '\n员工评价较好。\n', 1)))

    def test_writer_only_gets_own_scope(self):
        for case, unrelated in [('tech', '问卷'), ('admin', '排班')]:
            data = collect(case)
            with patch('office_flow.Gateway') as gw:
                gw.relay.return_value = json.dumps({'summary': '摘要', 'action': '建议核对台账。'})
                _write_sections(gw, 0, {'verified_report': _writing_basis(data)}, render(case, data))
                self.assertNotIn(unrelated, gw.relay.call_args.args[3])
