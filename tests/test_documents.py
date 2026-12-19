from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from zipfile import ZipFile

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from pypdf import PdfReader

from office_tools.documents import export_docx
from office_tools.pdf import export_pdf


REPORT = r"""# **季度**工作报告
## 项目进展
已验收 **三个项目**，待复核。
### 后续工作
- 提交结果
* 安排回访
3. 核对
4. 归档

| 组别 | 核查情况 | 占比 |
| :--- | :---: | ---: |
| 甲\|乙 | **完成**并提交复核 | 75% |
| 丙 | | 25% |

## 附录
1. 登记反馈
"""


class DocumentsTest(TestCase):
    def setUp(self):
        runtime = Path(__file__).resolve().parents[1] / '.runtime'
        runtime.mkdir(exist_ok=True)
        tmp = TemporaryDirectory(dir=runtime, prefix='test_documents_')
        self.addCleanup(tmp.cleanup)
        self.word = Path(tmp.name) / '报告' / '工作报告.docx'
        self.pdf = Path(tmp.name) / '打印' / '工作报告.pdf'

    def test_word_native_structure_and_page_field(self):
        export_docx(REPORT, self.word)
        doc = Document(self.word)
        self.assertEqual(doc.core_properties.title, '季度工作报告')
        self.assertEqual([p.style.name for p in doc.paragraphs], [
            'Title', 'Heading 1', 'Normal', 'Heading 2', 'List Bullet', 'List Bullet',
            'List Number', 'List Number', 'Heading 1', 'List Number'])
        self.assertEqual(doc.paragraphs[2].text, '已验收 三个项目，待复核。')
        self.assertTrue(doc.paragraphs[2].runs[1].bold)
        numbers = [p._p.pPr.numPr.numId.val for p in doc.paragraphs if p.style.name == 'List Number']
        self.assertEqual(numbers[0], numbers[1])
        self.assertNotEqual(numbers[0], numbers[2])
        self.assertIn('w:eastAsia="Microsoft YaHei"', doc.styles['Normal'].element.xml)
        self.assertAlmostEqual(doc.sections[0].page_width.mm, 210, delta=0.1)
        footer = doc.sections[0].footer.paragraphs[0]._p.xml
        self.assertIn('PAGE', footer)
        self.assertNotIn('模拟数据', footer)

    def test_word_table_alignment_widths_and_header(self):
        export_docx(REPORT, self.word)
        table = Document(self.word).tables[0]
        self.assertFalse(table.autofit)
        self.assertEqual(len(table.rows), 3)
        self.assertIn('w:tblHeader', table.rows[0]._tr.xml)
        self.assertEqual([cell.text for cell in table.rows[1].cells], ['甲|乙', '完成并提交复核', '75%'])
        self.assertEqual(table.cell(2, 1).text, '')
        self.assertTrue(table.cell(1, 1).paragraphs[0].runs[0].bold)
        self.assertEqual([cell.paragraphs[0].alignment for cell in table.rows[1].cells], [
            WD_ALIGN_PARAGRAPH.LEFT, WD_ALIGN_PARAGRAPH.CENTER, WD_ALIGN_PARAGRAPH.RIGHT])
        widths = [column.width.twips for column in table.columns]
        self.assertGreater(widths[1], widths[2])
        self.assertEqual(widths, [cell.width.twips for cell in table.rows[1].cells])
        self.assertEqual(sum(widths), int(table._tbl.tblPr.find(qn('w:tblW')).get(qn('w:w'))))

    def test_pdf_report_text_and_neutral_footer(self):
        export_pdf(REPORT, self.pdf)
        pdf = PdfReader(self.pdf)
        self.assertEqual(pdf.metadata.title, '季度工作报告')
        text = pdf.pages[0].extract_text()
        for fragment in ('季度工作报告', '后续工作', '三个项目', '提交结果', '3. 核对', '4. 归档',
                         '甲|乙', '完成并提交复核', '75%', '1. 登记反馈', '第 1 页'):
            self.assertIn(fragment, text)
        for fragment in ('**', '---', '模拟数据', r'\|'):
            self.assertNotIn(fragment, text)

    def test_short_statistical_section_stays_with_its_table(self):
        md = ('# 部门报告\n\n' + '月度记录\n\n' * 26 + '## 人员考勤\n\n本期出勤率为 98%。\n\n'
              '| 月份 | 实到 |\n| --- | --- |\n| 四月 | 197 |\n| 五月 | 185 |\n| 六月 | 206 |')
        export_pdf(md, self.pdf)
        pages = [page.extract_text() for page in PdfReader(self.pdf).pages]
        self.assertEqual(len(pages), 2)
        self.assertNotIn('人员考勤', pages[0])
        for target in ('人员考勤', '本期出勤率', '月份', '206'):
            self.assertIn(target, pages[1])

    def test_long_table_and_oversized_cell_keep_every_record(self):
        long_text = '核' * 3200
        rows = [f'T{i:03d} | 办理记录' for i in range(80)]
        rows.insert(40, '备注 | **长文**' + long_text + '结束')
        md = '编号 | 详情\n:--- | :---\n' + '\n'.join(rows)
        export_pdf(md, self.pdf)
        pages = [page.extract_text() for page in PdfReader(self.pdf).pages]
        self.assertGreater(len(pages), 2)
        for i, text in enumerate(pages, start=1):
            self.assertIn(f'第 {i} 页', text)
            self.assertIn('编号', text)
            self.assertIn('详情', text)
        content = ''.join(pages)
        self.assertEqual(content.count('核'), len(long_text))
        self.assertIn('结束', content)
        for i in range(80):
            self.assertEqual(content.count(f'T{i:03d}'), 1)
        export_docx(md, self.word)
        table = Document(self.word).tables[0]
        self.assertEqual(len(table.rows), 82)
        self.assertEqual(table.cell(41, 1).text, '长文' + long_text + '结束')

    def test_header_taller_than_a_page_can_flow_without_repetition(self):
        header = '题' * 3000
        export_pdf(f'| {header} | 备注 |\n| --- | --- |\n| 甲 | 完结 |', self.pdf)
        pages = [page.extract_text() for page in PdfReader(self.pdf).pages]
        self.assertGreater(len(pages), 1)
        self.assertEqual(''.join(pages).count('题'), len(header))
        self.assertIn('完结', pages[-1])

    def test_wide_table_preserves_data_and_row_labels(self):
        headers = ['编号'] + [f'列{i}' for i in range(1, 15)]
        row = ['甲组'] + [str(i) for i in range(1, 15)]
        md = '\n'.join('|'.join(values) for values in (headers, ['---'] * len(headers), row))
        export_docx(md, self.word)
        tables = Document(self.word).tables
        self.assertEqual(len(tables), 2)
        self.assertTrue(all(t.cell(1, 0).text == '甲组' for t in tables))
        self.assertEqual([c.text for t in tables for c in t.rows[1].cells[1:]], row[1:])
        export_pdf(md, self.pdf)
        text = PdfReader(self.pdf).pages[0].extract_text()
        self.assertEqual(text.count('甲组'), 2)
        self.assertIn('列14', text)

    def test_input_is_plain_text_not_fields_images_or_links(self):
        md = ('# 测试\n<img src="file:///missing.png"/>\n<a href="x">链接</a>\n'
              '![图](https://example.invalid/image)\n<w:fldSimple w:instr="DDE"/>\n'
              '|值|条件|\n|--|--|\n|=SUM(1,2)|**A&B < 3**|\n非法\x00字符')
        export_docx(md, self.word)
        doc = Document(self.word)
        self.assertEqual(doc.tables[0].cell(1, 0).text, '=SUM(1,2)')
        self.assertEqual(doc.tables[0].cell(1, 1).text, 'A&B < 3')
        self.assertIn('<w:fldSimple', doc.paragraphs[4].text)
        self.assertFalse(doc.element.xpath('//w:fldSimple|//w:instrText|//w:hyperlink|//w:drawing'))
        with ZipFile(self.word) as archive:
            for name in archive.namelist():
                if name.endswith('.rels'):
                    self.assertNotIn(b'TargetMode="External"', archive.read(name))
        export_pdf(md, self.pdf)
        page = PdfReader(self.pdf).pages[0]
        self.assertFalse(page.get('/Annots'))
        text = page.extract_text()
        for fragment in ('<img', '<a href=', '=SUM(1,2)', 'A&B < 3', '非法字符'):
            self.assertIn(fragment, text)

    def test_non_table_pipes_and_unclosed_bold_are_literal(self):
        md = '甲 | 乙\n不是 | 分隔行\n**未闭合\n来源为模拟数据'
        export_docx(md, self.word)
        doc = Document(self.word)
        self.assertEqual(len(doc.tables), 0)
        self.assertEqual([p.text for p in doc.paragraphs], md.splitlines())
        export_pdf(md, self.pdf)
        self.assertEqual(PdfReader(self.pdf).pages[0].extract_text().count('模拟数据'), 1)

    def test_empty_report_rejected_without_creating_output(self):
        for exporter, path in ((export_docx, self.word), (export_pdf, self.pdf)):
            with self.subTest(exporter=exporter.__name__), self.assertRaisesRegex(ValueError, '报告为空'):
                exporter(' \t\n\x00', path)
            self.assertFalse(path.exists())


if __name__ == '__main__':
    main()
