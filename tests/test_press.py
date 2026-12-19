from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from zipfile import ZipFile

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from PIL import Image
from pypdf import PdfReader

from office_tools.press import render


def _section(heading, text='', new_page=False):
    return {'heading': heading, 'break_before': new_page, 'parts': [{'text': text}] if text else []}


def _book(**overrides):
    return {
        'title': '服务质量与资源安排',
        'department': '综合服务部',
        'period': '2026年6月',
        'edition': '运营月报',
        'accent': '2953CF',
        'cover': True,
        'toc': True,
        'numbered': True,
        'summary': '本期如约完成验收。\n优先安排窗口回访。',
        'sections': [
            _section('工作进展', '第一节正文', True),
            _section('事项核验', '第二节正文'),
            _section('附录', '独立页内容', True),
        ],
    } | overrides


class PressTest(TestCase):
    def setUp(self):
        runtime = Path(__file__).resolve().parents[1] / '.runtime'
        runtime.mkdir(exist_ok=True)
        tmp = TemporaryDirectory(dir=runtime, prefix='test_press_')
        self.addCleanup(tmp.cleanup)
        self.word = Path(tmp.name) / '编辑' / '部门报告.docx'
        self.pdf = Path(tmp.name) / '打印' / '部门报告.pdf'

    def test_pdf_physical_pages_links_bookmarks_and_embedded_fonts(self):
        book = _book()
        result = render(book, self.pdf)
        self.assertEqual(result, {'pages': 4, 'starts': [3, 3, 4]})
        pdf = PdfReader(self.pdf)
        self.assertEqual(len(pdf.pages), result['pages'])
        self.assertEqual(pdf.metadata.author, book['department'])
        self.assertEqual(pdf.metadata.title, book['title'])
        pages = [page.extract_text() for page in pdf.pages]
        for i, text in enumerate(pages, 1):
            for part in (book['department'], book['period'], book['edition'], f'第 {i} 页'):
                self.assertIn(part, text)
            self.assertNotIn('Office Agents', text)
        for part in (book['title'], '摘要', *book['summary'].splitlines()):
            self.assertIn(part, pages[0])
        self.assertIn('目录', pages[1])
        self.assertIn('第一节正文', pages[2])
        self.assertIn('第二节正文', pages[2])
        self.assertIn('独立页内容', pages[3])
        links = [item.get_object() for item in pdf.pages[1]['/Annots']]
        self.assertEqual(len(links), 3)
        self.assertEqual(len(pdf.outline), 3)
        self.assertGreater(pdf.outline[0].top, pdf.outline[1].top)
        for i, (section, link, dest, page) in enumerate(
            zip(book['sections'], links, pdf.outline, result['starts'], strict=True), 1
        ):
            title = section['heading']
            self.assertRegex(pages[1], rf'{i:02d}\s*{title}\s*{page}\b')
            self.assertIn(title, pages[page - 1])
            self.assertEqual(dest.title, title)
            self.assertEqual(pdf.get_destination_page_number(dest) + 1, page)
            self.assertEqual(link['/Subtype'], '/Link')
            self.assertEqual(link['/Dest'][0], pdf.pages[page - 1].indirect_reference)
            self.assertEqual(link['/Dest'][2], dest.top)
        fonts = [f.get_object() for f in pdf.pages[0]['/Resources']['/Font'].values()]
        self.assertTrue(any('/ToUnicode' in f and '/FontFile2' in f['/FontDescriptor'] for f in fonts))
        self.assertAlmostEqual(float(pdf.pages[0].mediabox.width), 210 * 72 / 25.4, places=2)

    def test_word_native_sections_fields_and_anchors(self):
        book = _book()
        book['sections'][0]['parts'] = [
            {
                'text': '## 处置情况\n**复核**完毕\n- 回访\n3. 交接\n4. 归档\n'
                '> 由窗口核实。\n位置 | 份数\n:-- | --:\n大厅 | 26'
            }
        ]
        self.assertEqual(render(book, self.word), {})
        doc = Document(self.word)
        self.assertEqual(doc.core_properties.author, book['department'])
        self.assertEqual(doc.core_properties.comments, '')
        self.assertAlmostEqual(doc.sections[0].page_height.mm, 297, delta=0.1)
        header = doc.sections[0].header.paragraphs[0].text
        self.assertIn(book['department'], header)
        self.assertIn(book['period'], header)
        self.assertIn('PAGE', doc.sections[0].footer.paragraphs[0]._p.xml)
        self.assertTrue(doc.settings.element.xpath('w:updateFields'))
        titles = [p for p in doc.paragraphs if p.style.name == 'Heading 1']
        self.assertEqual([p.paragraph_format.page_break_before for p in titles], [True, False, True])
        self.assertEqual([p.text[:2] for p in titles], ['01', '02', '03'])
        anchors = doc.element.xpath('//w:bookmarkStart/@w:name')
        self.assertEqual(len(set(anchors)), 3)
        self.assertEqual(doc.element.xpath('//w:hyperlink/@w:anchor'), anchors)
        self.assertEqual(doc.element.xpath('//w:fldSimple/@w:instr'), [f'PAGEREF {a} \\h' for a in anchors])
        by_text = {p.text: p for p in doc.paragraphs}
        self.assertEqual(by_text['处置情况'].style.name, 'Heading 2')
        self.assertTrue(by_text['复核完毕'].runs[0].bold)
        self.assertEqual(by_text['回访'].style.name, 'List Bullet')
        self.assertEqual(by_text['交接']._p.pPr.numPr.numId.val, by_text['归档']._p.pPr.numPr.numId.val)
        self.assertIn('由窗口核实。', by_text)
        self.assertEqual(doc.tables[0].cell(1, 1).text, '26')
        self.assertIn('w:tblHeader', doc.tables[0].rows[0]._tr.xml)
        self.assertEqual(doc.tables[0].cell(1, 1).paragraphs[0].alignment, WD_ALIGN_PARAGRAPH.RIGHT)

    def test_same_full_resolution_image_caption_and_accessibility(self):
        source = Image.new('RGB', (1560, 550), '#eef1fa')
        source.putpixel((780, 275), (41, 83, 207))
        buf = BytesIO()
        source.save(buf, format='PNG')
        caption, alt = '图 1 · 服务量（次）', '五月 120 次，六月 137 次；A&B < 150。'
        book = _book(cover=False, toc=False, summary='', sections=[_section('本期服务量', '图前说明')])
        book['sections'][0]['parts'] += [
            {'image': buf.getvalue(), 'caption': caption, 'alt': alt},
            {'text': '图后结论'},
        ]
        render(book, self.word)
        doc = Document(self.word)
        self.assertEqual(len(doc.inline_shapes), 1)
        self.assertEqual(doc.inline_shapes[0]._inline.docPr.get('descr'), alt)
        self.assertIn(caption, [p.text for p in doc.paragraphs])
        drawing = next(p for p in doc.paragraphs if p._p.xpath('.//w:drawing'))
        self.assertEqual(drawing.alignment, WD_ALIGN_PARAGRAPH.CENTER)
        self.assertTrue(drawing.paragraph_format.keep_with_next)
        with ZipFile(self.word) as archive:
            self.assertEqual(archive.read('word/media/image1.png'), buf.getvalue())
        self.assertEqual(render(book, self.pdf), {'pages': 1, 'starts': [1]})
        page = PdfReader(self.pdf).pages[0]
        self.assertEqual(len(page.images), 1)
        self.assertEqual(page.images[0].image.size, source.size)
        self.assertEqual(page.images[0].image.convert('RGB').tobytes(), source.tobytes())
        figures = [
            args[1] for args, op in page.get_contents().operations if op == b'BDC' and args[0] == '/Figure'
        ]
        self.assertEqual([f['/Alt'] for f in figures], [alt])
        self.assertEqual(figures[0]['/ActualText'], alt)
        for fragment in ('图前说明', caption, '图后结论'):
            self.assertIn(fragment, page.extract_text())

    def test_no_cover_empty_sections_duplicate_names_and_no_numbering(self):
        sections = [_section('进度', '\x00\n ', True), _section('进度', new_page=True), _section('附录')]
        book = _book(cover=False, toc=False, numbered=False, summary='', sections=sections)
        self.assertEqual(render(book, self.pdf), {'pages': 2, 'starts': [1, 2, 2]})
        pdf = PdfReader(self.pdf)
        self.assertEqual([pdf.get_destination_page_number(d) for d in pdf.outline], [0, 1, 1])
        for page in pdf.pages:
            self.assertIn('进度', page.extract_text())
            self.assertNotIn('目录', page.extract_text())
            self.assertNotIn('摘要', page.extract_text())
            self.assertFalse(page.get('/Annots'))
        render(book, self.word)
        doc = Document(self.word)
        self.assertEqual(
            [p.text for p in doc.paragraphs if p.style.name == 'Heading 1'], ['进度', '进度', '附录']
        )
        self.assertFalse(doc.element.xpath('//w:hyperlink'))
        self.assertEqual(len(set(doc.element.xpath('//w:bookmarkStart/@w:name'))), 3)
        self.assertEqual(render(_book(sections=[]), self.pdf), {'pages': 1, 'starts': []})

    def test_eighteen_sections_multiline_contents_and_table_pagination(self):
        rows = [f'R{i:03d} | 已复核' for i in range(90)]
        rows.insert(45, '备注 | **明细**' + '验' * 3100 + '结束')
        table = '索引 | 登记情况\n--- | ---\n' + '\n'.join(rows)
        sections = [
            _section(
                f'单元{i + 1:02d} ' + '跨部门服务质量跟踪与整改计划' * 4,
                table if i == 4 else f'段落{i:02d}',
                i % 3 == 0,
            )
            for i in range(18)
        ]
        book = _book(title='工作安排' * 140, summary='', sections=sections)
        result = render(book, self.pdf)
        pdf = PdfReader(self.pdf)
        pages = [p.extract_text() for p in pdf.pages]
        self.assertEqual(len(pages), result['pages'])
        self.assertTrue(all(len(p.splitlines()) > 2 for p in pages))
        self.assertEqual(len(result['starts']), 18)
        self.assertGreaterEqual(sum(bool(p.get('/Annots')) for p in pdf.pages), 2)
        self.assertEqual(sum(len(p.get('/Annots', [])) for p in pdf.pages), 18)
        for i, (dest, start) in enumerate(zip(pdf.outline, result['starts'], strict=True)):
            self.assertEqual(pdf.get_destination_page_number(dest) + 1, start)
            self.assertIn(f'单元{i + 1:02d}', pages[start - 1])
            if i and i % 3 == 0:
                self.assertGreater(start, result['starts'][i - 1])
        text = ''.join(pages)
        self.assertEqual(text.count('验'), 3100)
        self.assertGreater(text.count('登记情况'), 2)
        for i in range(90):
            self.assertEqual(text.count(f'R{i:03d}'), 1)
        render(book, self.word)
        doc = Document(self.word)
        self.assertEqual(len(doc.tables[0].rows), 92)
        self.assertEqual(len(doc.element.xpath('//w:bookmarkEnd')), 18)

    def test_compact_closing_sections_share_a_page_with_their_sources(self):
        sections = [
            _section('运营分析', '\n\n'.join(f'窗口 {i} 核验完成。' for i in range(23))),
            _section('跟进事项', '核对本期办理量。\n\n核对排班。'),
            _section('数据来源与口径', '统计范围为本期。\n\n- 来源为窗口台账。\n- 按登记日期汇总。'),
        ]
        result = render(_book(sections=sections), self.pdf)
        self.assertEqual(result, {'pages': 4, 'starts': [3, 4, 4]})
        pdf = PdfReader(self.pdf)
        for text in ('跟进事项', '数据来源与口径', '来源为窗口台账', '按登记日期汇总'):
            self.assertIn(text, pdf.pages[3].extract_text())
        self.assertEqual([pdf.get_destination_page_number(d) + 1 for d in pdf.outline], result['starts'])
        self.assertRegex(pdf.pages[1].extract_text(), r'03\s*数据来源与口径\s*4\b')

    def test_word_keeps_short_closing_text_but_honors_breaks_and_long_sections(self):
        follow = _section('跟进事项', '核对本期办理量。\n\n核对排班。')
        source = _section('数据来源与口径', '统计范围为本期。\n\n- 台账按登记日期汇总。')
        for prior, forced, joined in [
            (follow, False, True),
            (follow, True, False),
            (_section('较长分析', '上期对照。' * 150 + '\n\n复核说明。'), False, False),
            (_section('数据表', '项目 | 进度\n--- | ---\n甲 | 完成\n\n复核说明。'), False, False),
        ]:
            with self.subTest(heading=prior['heading'], forced=forced):
                closing = dict(source, break_before=forced)
                render(_book(sections=[prior, closing]), self.word)
                paragraphs = Document(self.word).paragraphs
                self.assertEqual(bool(paragraphs[-4].paragraph_format.keep_with_next), joined)
                self.assertEqual(bool(paragraphs[-3].paragraph_format.page_break_before), forced)
                self.assertTrue(paragraphs[-2].paragraph_format.keep_with_next)
                self.assertTrue(paragraphs[-1].paragraph_format.keep_together)
                self.assertFalse(paragraphs[-1].paragraph_format.keep_with_next)

    def test_subheading_and_long_table_share_the_compact_first_page(self):
        table = '## 窗口记录\n编号 | 事项\n--- | ---\n' + '\n'.join(f'T{i:03d} | 按时办结' for i in range(75))
        book = _book(cover=False, toc=False, summary='', sections=[_section('业务明细', table)])
        result = render(book, self.pdf)
        self.assertEqual(result['starts'], [1])
        pdf = PdfReader(self.pdf)
        self.assertGreater(len(pdf.pages), 2)
        for text in ('业务明细', '窗口记录', 'T000'):
            self.assertIn(text, pdf.pages[0].extract_text())
        self.assertIn('T074', pdf.pages[-1].extract_text())

    def test_literal_markup_and_control_characters(self):
        summary = '**原样** <a href="x">甲</a> & 乙'
        body = '<img src="file:///missing.png"/>\n<w:fldSimple w:instr="DDE"/>\n> 核实 **A&B < 3**'
        book = _book(
            title='测试\x00 <A&B>',
            department='综合部\x01',
            summary=summary,
            sections=[_section('A & B < 5', body)],
        )
        render(book, self.word)
        doc = Document(self.word)
        self.assertEqual(doc.core_properties.title, '测试 <A&B>')
        self.assertIn(summary, [p.text for p in doc.paragraphs])
        self.assertFalse(doc.element.xpath('//w:drawing|//w:instrText'))
        self.assertTrue(all('DDE' not in v for v in doc.element.xpath('//w:fldSimple/@w:instr')))
        with ZipFile(self.word) as archive:
            for name in archive.namelist():
                if name.endswith('.rels'):
                    self.assertNotIn(b'TargetMode="External"', archive.read(name))
        render(book, self.pdf)
        pdf = PdfReader(self.pdf)
        self.assertEqual(sum(len(p.get('/Annots', [])) for p in pdf.pages), 1)
        text = ''.join(page.extract_text() for page in pdf.pages)
        for fragment in (summary, 'A & B < 5', '核实 A&B < 3', '<img', 'DDE', '测试 <A&B>'):
            self.assertIn(fragment, text)

    def test_invalid_output_format_and_color_are_rejected_before_writing(self):
        for book, path in ((_book(), self.word.with_suffix('.txt')), (_book(accent='zzzzzz'), self.pdf)):
            with self.assertRaises(ValueError):
                render(book, path)
            self.assertFalse(path.exists())


if __name__ == '__main__':
    main()
