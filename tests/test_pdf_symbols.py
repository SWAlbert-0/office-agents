"""Visual marks must be real, copyable PDF glyphs, including in repeated page furniture."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from pypdf import PdfReader

from office_tools.pdf import export_pdf
from office_tools.press import render


class PdfSymbolsTest(TestCase):
    def setUp(self):
        runtime = Path(__file__).resolve().parents[1] / '.runtime'
        runtime.mkdir(exist_ok=True)
        folder = TemporaryDirectory(dir=runtime, prefix='test_pdf_symbols_')
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / '核验.pdf'

    def test_ordinary_text_emphasis_lists_tables_and_missing_glyph_fallback(self):
        export_pdf(
            '# 🔎 台账核对\n🔎 请核对台账。\n复核要求：请核对台账。\n'
            '- **🔍🔎** 核对 ✓✔✅✗✘❌⚠️\n事项🔎 | 说明\n---|---\n🔍 | **🔎** 现场\n\n🚄',
            self.path,
        )
        page = PdfReader(self.path).pages[0]
        text = page.extract_text()
        for value in (
            '🔎 台账核对',
            '🔎 请核对台账。',
            '复核要求：请核对台账。',
            '🔍🔎',
            '✓✔✅✗✘❌⚠',
            '事项🔎',
            '[U+1F684]',
        ):
            self.assertIn(value, text)
        self.assertEqual(text.count('🔎'), 5)
        self.assertNotIn('\x00', text)
        self.assertFalse(page.images)
        marks = page['/Resources']['/Font']['/OfficeMarks']
        self.assertEqual(marks['/Subtype'], '/Type3')
        self.assertIn(b'd83ddd0e', marks['/ToUnicode'].get_data().lower())
        # Both magnifiers have a curved lens and a stroked handle, not blank placeholders.
        for name in marks['/Encoding']['/Differences'][1:3]:
            drawing = marks['/CharProcs'][name].get_data()
            self.assertIn(b' c ', drawing)
            self.assertIn(b' l S', drawing)

    def test_professional_cover_contents_page_marks_bookmarks_and_second_pass(self):
        section = {'heading': '🔎 核对明细', 'break_before': False, 'parts': [{'text': '🔎 请核对台账。'}]}
        book = {
            'title': '🔍 窗口服务量',
            'department': '市民服务中心🔎',
            'period': '2026年4月',
            'edition': '🔍月报',
            'accent': '4169DB',
            'cover': True,
            'toc': True,
            'numbered': True,
            'summary': '🔎 请核对台账。',
            'sections': [section],
        }
        self.assertEqual(render(book, self.path), {'pages': 3, 'starts': [3]})
        doc = PdfReader(self.path)
        text = [p.extract_text() for p in doc.pages]
        for page in text:
            self.assertIn(book['department'], page)
            self.assertIn(book['edition'], page)
            self.assertNotIn('\x00', page)
        self.assertIn(book['title'], text[0])
        self.assertIn(book['summary'], text[0])
        self.assertIn(section['heading'], text[1])
        self.assertIn(section['heading'], text[2])
        self.assertEqual(doc.outline[0].title, section['heading'])
        self.assertIn('🔎 请核对台账。', text[2])

    def test_list_bullets_are_copyable_even_with_a_limited_cjk_font(self):
        export_pdf('# 资料\n- 考勤\n- 满意度\n- 回访时限', self.path)
        page = PdfReader(self.path).pages[0]
        text = page.extract_text()
        self.assertEqual(text.count('•'), 3)
        self.assertNotIn('[U+2022]', text)
        marks = page['/Resources']['/Font']['/OfficeMarks']
        self.assertIn(b'<2022>', marks['/ToUnicode'].get_data())

    def test_no_marks_resource_in_plain_export(self):
        export_pdf('# 事项\n已复核。', self.path)
        self.assertNotIn('/OfficeMarks', PdfReader(self.path).pages[0]['/Resources']['/Font'])
