import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch

from pypdf import PdfReader

from office_tools import check, collect, export_pdf, render
from office_tools.data import CONFIG, settings


class OfficeToolsTest(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(dir=Path(__file__).parent, prefix='test_tools_')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_tech_filters_departments_and_dates(self):
        data = collect('tech')
        self.assertEqual(data['metrics'], dict(projects_total=4, completed=3, in_progress=1,
                                               expected_days=600, attended_days=588,
                                               attendance_rate=98, achievements=3))
        self.assertEqual(data['period'], '2026Q2')
        self.assertEqual(len(data['highlights']), 3)
        self.assertNotIn('知识库', render('tech', data))
        self.assertEqual(json.loads(json.dumps(data)), data)

    def test_admin_satisfaction_excludes_blanks(self):
        data = collect('admin')
        self.assertEqual(data['metrics'], dict(services=360, responses=10, satisfied=8,
                                               satisfaction_rate=80, blank_responses=1,
                                               satisfaction_min_score=4))
        self.assertEqual(data['period'], '2026Q1')
        self.assertNotIn('会议室改造', render('admin', data))
        self.assertEqual(len(data['highlights']), 2)
        config = settings()
        config['rules']['satisfaction_min_score'] = 5
        with patch('office_tools.data.settings', return_value=config):
            self.assertEqual(collect('admin')['metrics']['satisfaction_rate'], 40)

    def test_rejects_invalid_sources(self):
        cases = [
            ('tech', 'projects', 'T02', 'T01', '重复'),
            ('tech', 'attendance', '200|197', '200|220', '出勤'),
            ('admin', 'surveys', 'S01,5', 'S01,6', '评分'),
            ('admin', 'services', 'JAN|128', 'JAN|139', '接口'),
            ('tech', 'mock_api', '"achievements": 3', '"achievements": 8', '成果数'),
        ]
        for scenario, source, old, new, message in cases:
            with self.subTest(source=source):
                config = settings()
                path = CONFIG.parent / config['data'][source]
                replacement = self.root / path.name
                replacement.write_text(path.read_text(encoding='utf-8').replace(old, new),
                                       encoding='utf-8')
                config['data'][source] = str(replacement.resolve())
                with patch('office_tools.data.settings', return_value=config), self.assertRaisesRegex(
                    ValueError, message
                ):
                    collect(scenario)

    def test_checker_rejects_wrong_metrics_or_structure(self):
        data = collect('tech')
        report = render('tech', data)
        self.assertEqual(check('tech', data, report), [])
        self.assertEqual(check('tech', data, report + '\n需继续关注在建项目。'), [])
        for changed in [report.replace('98%', '97%'), report.replace('## 项目', '### 项目'),
                        report.replace('技术部', '行政部'), report + '\n出勤率为 99%。',
                        report.replace('人员考勤', '其他'), '']:
            self.assertTrue(check('tech', data, changed))
        self.assertTrue(check('admin', data, report))
        with self.assertRaises(ValueError):
            collect('unknown')

    def test_embedded_chinese_pdf(self):
        for scenario, expected in [('tech', '出勤率 98%'), ('admin', '行政服务满意度为 80%')]:
            with self.subTest(scenario=scenario):
                data = collect(scenario)
                report = render(scenario, data)
                self.assertEqual(check(scenario, data, report), [])
                path = self.root / '中文报告' / f'{scenario}.pdf'
                export_pdf(report, path)
                reader = PdfReader(path)
                page = reader.pages[0]
                self.assertIn(report.splitlines()[0][2:], page.extract_text())
                self.assertIn(expected, page.extract_text())
                fonts = page['/Resources']['/Font']
                self.assertTrue(any('/FontFile2' in f.get_object()['/FontDescriptor']
                                    for f in fonts.values() if '/FontDescriptor' in f.get_object()))

    def test_font_error_is_explicit(self):
        with patch.dict(os.environ, OFFICE_CJK_FONT=str(self.root / 'missing.ttf')):
            with self.assertRaisesRegex(FileNotFoundError, 'OFFICE_CJK_FONT'):
                export_pdf('测试', self.root / 'bad.pdf')


if __name__ == '__main__':
    main()
