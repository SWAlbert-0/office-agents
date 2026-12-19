"""Offline report requests and observations using synthetic workspace summaries."""

from copy import deepcopy
from itertools import combinations
from unittest import TestCase, main

from office_tools.brief import combine, resolve
from office_tools.datasets import analyze


def _source(kind, department='技术部', months=('2026-04', '2026-05', '2026-06'), sid=None):
    periods = set(months)
    for month in months:
        periods.update([month[:4], f'{month[:4]}Q{(int(month[-2:]) - 1) // 3 + 1}'])
    return {
        'id': sid or 'sample-' + kind,
        'name': kind + '.csv',
        'kind': kind,
        'scopes': {department: sorted(periods)},
    }


class ResolveTest(TestCase):
    def setUp(self):
        self.data = [
            _source('attendance'),
            _source('projects'),
            _source('services', '行政部', ['2026-01']),
            _source('surveys', '行政部', ['2026-02']),
        ]

    def test_examples_preserve_requested_order_and_exact_contract(self):
        before = deepcopy(self.data)
        for prompt, department, period, kinds in [
            (
                '请写2026年第二季度技术部工作报告，先分析项目进度，再看考勤，给出风险和行动建议',
                '技术部',
                '2026Q2',
                ['projects', 'attendance'],
            ),
            ('2026Q1行政部，重点分析服务满意度与办理量', '行政部', '2026Q1', ['surveys', 'services']),
        ]:
            with self.subTest(prompt=prompt):
                self.assertEqual(
                    resolve(prompt, self.data),
                    {
                        'department': department,
                        'period': period,
                        'kinds': kinds,
                        'warnings': [],
                        'sources': {kind: 'sample-' + kind for kind in kinds},
                    },
                )
        self.assertEqual(self.data, before)

    def test_month_quarter_year_forms(self):
        for form, period in [
            ('二〇二六年第二季度', '2026Q2'),
            ('2026 年第 2 季度', '2026Q2'),
            ('2026二季度', '2026Q2'),
            ('２０２６ｑ２', '2026Q2'),
            ('Q2 2026', '2026Q2'),
            ('2026年五月', '2026-05'),
            ('2026年05月份', '2026-05'),
            ('2026/5', '2026-05'),
            ('2026-05', '2026-05'),
            ('202605', '2026-05'),
            ('二零二六年十一月', '2026-11'),
            ('2026年十二月', '2026-12'),
            ('2026', '2026'),
            ('二〇二六年度', '2026'),
        ]:
            with self.subTest(form=form):
                result = resolve(form + '技术部项目', self.data)
                self.assertEqual(result['period'], period)
                self.assertEqual(bool(result['sources']), period not in ('2026-11', '2026-12'))

    def test_specific_department_name_masks_topic_and_nested_department(self):
        data = [
            _source('surveys', '项目管理中心', sid='1'),
            _source('projects', '管理中心', sid='2'),
            _source('services', 'R&D + 运营组', sid='3'),
        ]
        r = resolve('项目管理中心 2026 年 4 月综合报告', data)
        self.assertEqual(
            (r['department'], r['kinds'], r['sources']), ('项目管理中心', ['surveys'], {'surveys': '1'})
        )
        self.assertEqual(resolve('r&d + 运营组 2026Q2办件量', data)['department'], 'R&D + 运营组')
        data.append(_source('services', 'R&D+运营组', sid='4'))
        self.assertFalse(resolve('r&d + 运营组 2026Q2办件量', data)['department'])

    def test_scope_must_be_explicit_and_unambiguous(self):
        for name in ('', '未知部', '行政部与技术部'):
            r = resolve(name + '2026Q2考勤', self.data)
            self.assertEqual((r['department'], r['sources'], r['kinds']), ('', {}, ['attendance']))
            self.assertTrue(r['warnings'])
        for form in (
            '',
            '去年第二季度',
            '0000Q2',
            '2026-00',
            '2026Q5',
            '2026年13月',
            '2026年上半年',
            '2026年1月至3月',
            '2026年第一、二季度',
            '2026年5、6月',
            '2026Q1和Q2',
            '2026-05-01',
            '2026年5月1日',
            '2025年与2026年',
            '2026季度报告',
        ):
            with self.subTest(form=form):
                r = resolve('技术部' + form + '考勤', self.data)
                self.assertEqual((r['period'], r['sources']), ('', {}))
                self.assertTrue(r['warnings'])
        self.assertEqual(
            resolve('技术部2026年第二季度工作汇报，关注4月考勤和下季度计划', self.data)['period'], '2026Q2'
        )

    def test_yearless_quarter_needs_a_unique_match_with_warning(self):
        for part in ('Q2', '二季度'):
            r = resolve('技术部' + part + '项目', self.data)
            self.assertEqual(r['period'], '2026Q2')
            self.assertTrue(r['warnings'])
        more = self.data + [_source('projects', months=['2025-04'], sid='other')]
        self.assertEqual(resolve('技术部Q2项目', more)['period'], '')
        self.assertEqual(resolve('技术部Q3项目', more)['period'], '')

    def test_synonyms_priority_exclusions_and_general_request(self):
        data = [_source(k) for k in ('projects', 'surveys', 'attendance', 'services')]
        for request, kinds in [
            ('综合工作报告', ['attendance', 'projects', 'surveys', 'services']),
            ('排除项目进度、人员考勤、服务满意度', ['services']),
            ('除了考勤和项目以外', ['surveys', 'services']),
            ('服务满意度', ['surveys']),
            ('问卷评分和好评率', ['surveys']),
            ('办理次数、出勤率、交付进度，重点分析项目', ['projects', 'services', 'attendance']),
            ('考勤和项目，项目进度为主', ['projects', 'attendance']),
            ('先写业务量，再写到岗和里程碑，不含问卷', ['services', 'attendance', 'projects']),
            ('不要考勤和项目，只分析工单量、客户评价', ['services', 'surveys']),
            ('考勤除外，重点写服务人次', ['services']),
            ('不分析满意度与办理量', ['attendance', 'projects']),
            ('项目进度不用写，只讲打卡情况', ['attendance']),
            ('排除项目和考勤及问卷与服务量', []),
            ('仅讲满勤率，项目数据请忽略', ['attendance']),
            ('只分析财务预算', []),
        ]:
            with self.subTest(request=request):
                r = resolve('技术部2026Q2，' + request, data)
                self.assertEqual(r['kinds'], kinds)
                self.assertEqual(list(r['sources']), kinds)

    def test_missing_kind_or_sparse_attendance_never_changes_scope(self):
        r = resolve('技术部2026Q2先看问卷，再看考勤', self.data)
        self.assertEqual(r['kinds'], ['surveys', 'attendance'])
        self.assertEqual(r['sources'], {'attendance': 'sample-attendance'})
        self.assertIn('满意度', ''.join(r['warnings']))
        for period in ('2026', '2026Q2'):
            r = resolve('技术部' + period + '考勤', [_source('attendance', months=['2026-04', '2026-06'])])
            self.assertEqual((r['period'], r['kinds'], r['sources']), (period, ['attendance'], {}))
            self.assertIn('月份', ''.join(r['warnings']))
        r = resolve('技术部2026Q1考勤', self.data)
        self.assertEqual((r['period'], r['sources']), ('2026Q1', {}))
        self.assertTrue(r['warnings'])

    def test_annual_attendance_coverage_is_per_department_and_per_source(self):
        year = [f'2026-{m:02}' for m in range(1, 13)]
        full = _source('attendance', months=year, sid='full')
        half = _source('attendance', months=year[:6], sid='half')
        half['scopes']['行政部'] = full['scopes']['技术部']
        other = _source('attendance', months=year[6:], sid='other')
        r = resolve('技术部2026年度考勤', [half, other])
        self.assertEqual(r['sources'], {})
        self.assertTrue(r['warnings'])
        self.assertEqual(resolve('技术部2026年度考勤', [full])['sources'], {'attendance': 'full'})

    def test_ambiguous_or_mixed_sources_require_a_choice(self):
        imports = [_source('projects', sid='import1'), _source('projects', sid='import2')]
        for data in (imports, imports[::-1], [self.data[1], imports[0]]):
            r = resolve('技术部2026Q2项目进度', data)
            self.assertEqual((r['kinds'], r['sources']), (['projects'], {}))
            self.assertTrue(r['warnings'])
        mixed = [self.data[0], imports[0]]
        r = resolve('技术部2026Q2综合报告', mixed)
        self.assertEqual((r['kinds'], r['sources']), (['attendance', 'projects'], {}))
        self.assertIn('示例', ''.join(r['warnings']))
        for prefix, sid in [
            ('只用导入资料', 'import1'),
            ('使用样例', 'sample-projects'),
            ('排除示例', 'import1'),
            ('不要用示例数据', 'import1'),
        ]:
            r = resolve(f'技术部2026Q2，{prefix}分析项目', self.data + imports[:1])
            self.assertEqual(r['sources'], {'projects': sid})


def _stats(kind, rows):
    fields = {
        'projects': ('status',),
        'surveys': ('score',),
        'services': ('count',),
        'attendance': ('expected', 'attended'),
    }[kind]
    records = [
        dict(department='甲', date=f'2026-{m:02}-01', **dict(zip(fields, values))) for m, *values in rows
    ]
    return dict(
        analyze(records, kind, '甲', '2026Q2'), id='id-' + kind, kind=kind, sample=False, name='<private>'
    )


class CombineTest(TestCase):
    def setUp(self):
        self.data = {
            'attendance': _stats('attendance', [(4, 10, 6), (5, 20, 16), (6, 100, 90)]),
            'projects': _stats('projects', [(4, '已完成'), (5, '已延期'), (6, '进行中')]),
            'surveys': _stats('surveys', [(4, 4), (4, 3), (4, None), (5, None), (6, 3)]),
            'services': _stats('services', [(4, 10), (4, 5), (6, 6)]),
        }

    def pair(self, a, b):
        (item,) = combine({a: self.data[a], b: self.data[b]})
        self.assertEqual(set(item['keys']), {a, b})
        return item['text']

    def test_all_subsets_are_plain_traceable_and_do_not_mutate_input(self):
        before = deepcopy(self.data)
        for size in range(5):
            for keys in combinations(self.data, size):
                with self.subTest(keys=keys):
                    result = combine({k: self.data[k] for k in keys})
                    self.assertEqual(len(result), size * (size - 1) // 2)
                    self.assertEqual(
                        {frozenset(r['keys']) for r in result}, {frozenset(p) for p in combinations(keys, 2)}
                    )
                    for row in result:
                        self.assertEqual(set(row), {'keys', 'heading', 'text'})
                        self.assertTrue(row['heading'] and row['text'])
                        self.assertLessEqual(len(row['text']), 260)
                        self.assertNotRegex(row['heading'] + row['text'], r'[<>|*#`\n]|private')
        self.assertEqual(self.data, before)

    def test_intensity_uses_only_matching_actual_days_and_weighted_totals(self):
        text = self.pair('services', 'attendance')
        for token in ('2026-04', '2026-06', '21 次', '96 人日', '0.22 次/人日', '未纳入'):
            self.assertIn(token, text)
        self.assertNotIn('2026-05', text)
        self.data['services'] = _stats('services', [(4, 0)])
        self.assertIn('0 次/人日', self.pair('services', 'attendance'))

    def test_intensity_rounds_a_half_up_like_spreadsheet_round(self):
        self.data['services'] = _stats('services', [(4, 1020)])
        self.data['attendance'] = _stats('attendance', [(4, 502, 480), (5, 1, 1), (6, 1, 1)])
        self.assertIn('2.13 次/人日', self.pair('services', 'attendance'))

    def test_annual_intensity_preserves_a_small_nonzero_rate_and_length_bound(self):
        year = [
            {'department': '甲', 'date': f'2026-{m:02}-01', 'expected': 1000, 'attended': 1000, 'count': 1}
            for m in range(1, 13)
        ]
        for kind in ('services', 'attendance'):
            self.data[kind] = analyze(year, kind, '甲', '2026')
        text = self.pair('services', 'attendance')
        self.assertIn('12 次', text)
        self.assertIn('12000 人日', text)
        self.assertIn('0.001 次/人日', text)
        self.assertLessEqual(len(text), 260)

    def test_zero_days_do_not_create_a_rate_or_inflate_other_months(self):
        self.data['attendance'] = _stats('attendance', [(4, 10, 0), (5, 20, 18), (6, 20, 3)])
        text = self.pair('attendance', 'services')
        self.assertIn('2 次/人日', text)
        self.assertIn('0 人日', text)
        self.data['services'] = _stats('services', [(4, 999)])
        text = self.pair('attendance', 'services')
        self.assertIn('无法计算', text)
        self.assertNotIn('次/人日', text)

    def test_peak_uses_same_month_valid_responses_and_handles_ties(self):
        text = self.pair('services', 'surveys')
        for token in ('2026-04', '15 次', '2 份有效问卷', '1 份满意', '50%', '无法计算问卷回收率'):
            self.assertIn(token, text)
        self.data['services'] = _stats('services', [(5, 10), (6, 10)])
        text = self.pair('services', 'surveys')
        self.assertIn('并列', text)
        self.assertIn('2026-06', text)
        self.assertIn('0%', text)

    def test_no_matching_peak_or_no_common_month_never_borrows_other_rows(self):
        self.data['services'] = _stats('services', [(5, 50), (6, 2)])
        text = self.pair('services', 'surveys')
        self.assertIn('2026-05', text)
        self.assertIn('未见有效问卷', text)
        self.assertNotIn('%', text)
        self.data['services'] = _stats('services', [(5, 50)])
        self.data['attendance']['table'] = [['2026-03', 20, 18, 90]]
        for left, right in combinations(('services', 'surveys', 'attendance'), 2):
            text = self.pair(left, right)
            self.assertIn('共同月份', text)
            self.assertNotRegex(text, r'%|次/人日')

    def test_project_comparisons_respect_status_and_lack_of_monthly_linkage(self):
        text = self.pair('projects', 'attendance')
        for token in ('3 个项目', '已完成 1 个', '33.33%', '130 人日', '112 人日', '18 人日', '不能推断因果'):
            self.assertIn(token, text)
        self.assertIn('21 次', self.pair('projects', 'services'))
        self.assertIn('2 份评分低于 4 分', self.pair('projects', 'surveys'))
        text = self.pair('surveys', 'attendance')
        self.assertIn('60%', text)
        self.assertIn('50%', text)
        self.assertIn('因果', text)

    def test_cross_origin_evidence_only_explains_the_limit(self):
        self.data['services']['sample'] = True
        text = self.pair('services', 'attendance')
        self.assertIn('未作联合计算', text)
        self.assertNotRegex(text, r'\d')


if __name__ == '__main__':
    main()
