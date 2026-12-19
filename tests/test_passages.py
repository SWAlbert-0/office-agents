import io
import struct
import zipfile
import zlib
from unittest import TestCase, main
from unittest.mock import patch

from docx import Document
from PIL import Image
from pypdf import PdfWriter, apply_configuration, get_configuration
from pypdf.generic import DecodedStreamObject, NameObject
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen.canvas import Canvas

from office_tools.passages import extract

_WORD = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
_PART = 'word/document.xml'
_LIMIT = 5 * 1024 * 1024


def _xml(body, ns=_WORD):
    return f'<w:document xmlns:w="{ns}"><w:body>{body}</w:body></w:document>'


def _paragraph(text):
    return f'<w:p><w:r><w:t>{text}</w:t></w:r></w:p>'


def _archive(xml, extra=None, compression=zipfile.ZIP_DEFLATED):
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', compression) as archive:
        if xml is not None:
            archive.writestr(_PART, xml)
        for name, data in (extra or {}).items():
            archive.writestr(name, data)
    return output.getvalue()


def _pdf(*pages):
    output = io.BytesIO()
    canvas = Canvas(output, invariant=1, pageCompression=1)
    for rows in pages:
        for index, line in enumerate(rows):
            if not line.isascii():
                pdfmetrics.registerFont(UnicodeCIDFont('STSong-Light'))
                canvas.setFont('STSong-Light', 12)
            canvas.drawString(30, 750 - index * 20, line)
        canvas.showPage()
    canvas.save()
    return output.getvalue()


class ExtractionTest(TestCase):
    def check_error(self, name, content, reason='[一-龥]'):
        with self.assertRaisesRegex(ValueError, reason) as error:
            extract(name, content)
        self.assertNotIn('secret', str(error.exception))
        self.assertIsNone(error.exception.__cause__)

    def check_passages(self, name, content):
        items = extract(name, content)
        self.assertTrue(items)
        self.assertEqual(items, extract(name, content))
        self.assertEqual(len(items), len({item['locator'] for item in items}))
        for item in items:
            self.assertEqual(set(item), {'locator', 'text'})
            self.assertIsInstance(item['locator'], str)
            self.assertIsInstance(item['text'], str)
            self.assertTrue(item['text'].strip())
            self.assertLessEqual(len(item['text']), 480)
        return items

    def test_text_encodings_original_line_numbers_and_verbatim_markdown(self):
        source = '\r\n# 摘要\r一段  文字。\n\n\t- **加粗** [网址](https://example.invalid)\r\n一段  文字。\n'
        for ext in ('Md', 'TXT'):
            for encoding in ('utf-8', 'utf-8-sig', 'gb18030'):
                with self.subTest(ext=ext, encoding=encoding):
                    self.assertEqual(self.check_passages('会议.' + ext, source.encode(encoding)), [
                        {'locator': '第 2 行', 'text': '# 摘要'},
                        {'locator': '第 3 行', 'text': '一段  文字。'},
                        {'locator': '第 5 行', 'text': '- **加粗** [网址](https://example.invalid)'},
                        {'locator': '第 6 行', 'text': '一段  文字。'},
                    ])

    def test_chinese_sentence_then_clause_then_hard_limit(self):
        for boundary in ('。”', '！', '？', '；', '，', '、'):
            with self.subTest(boundary=boundary):
                first = '甲' * 285 + boundary
                second = '乙' * 180 + '丙' * 150
                if boundary == '。”':
                    second = '乙' * 180 + '，' + '丙' * 150
                self.assertEqual(self.check_passages('a.txt', (first + second).encode()), [
                    {'locator': '第 1 行（分段 1）', 'text': first},
                    {'locator': '第 1 行（分段 2）', 'text': second},
                ])
        text = '汉' * 480
        self.assertEqual(extract('a.txt', text.encode()), [{'locator': '第 1 行', 'text': text}])
        for text in ('汉' * 480 + '。”', '甲' * 1537, 'Alpha.  ' * 150):
            items = self.check_passages('a.txt', text.encode())
            self.assertEqual(''.join(item['text'] for item in items), text.strip())
            self.assertTrue(all(item['text'][0] != '。' for item in items))

    def test_long_whitespace_does_not_create_blank_passages_or_numbering_gaps(self):
        items = self.check_passages('a.txt', b'heading' + b' ' * 1200 + b'body')
        self.assertEqual([item['locator'] for item in items], ['第 1 行（分段 1）', '第 1 行（分段 2）'])
        self.assertEqual([item['text'].strip() for item in items], ['heading', 'body'])

    def test_input_validation_binary_and_safe_errors(self):
        for name, content, reason in [
            ('secret.doc', b'data', 'DOCX'), ('txt', b'data', 'TXT'), (None, b'a', 'TXT'),
            ('secret.md', None, '非空'), ('secret.txt', b'', '非空'), ('x.md', b' \t\n\r', '文字'),
            ('a.txt', b'\xef\xbb\xbf', '文字'), ('a.md', b'\xffsecret', '编码'),
            ('a.md', b'\xef\xbb\xbf\xd6\xd0', '编码'), ('a.txt', b'secret\x00', '控制字符'),
            ('a.txt', b'\x7fsecret', '控制字符'), ('a.md', b'%PDF-1.4\nsecret\n%%EOF', '格式'),
            ('a.txt', b'GIF89asecret', '格式'), ('a.docx', b'%PDF-secret', 'DOCX'),
            ('a.md', b'\xef\xbb\xbf%PDF-1.4\nsecret\n%%EOF', '格式'),
            ('a.txt', '\u200b\u200c\ufeff'.encode(), '文字'),
            ('a.txt', _archive(_xml(_paragraph('secret'))), '[一-龥]'),
            ('a.pdf', b'secret', 'PDF'), ('a.pdf', b'%PDF-1.4\nsecret\n%%EOF', 'PDF'),
        ]:
            with self.subTest(name=name, reason=reason):
                self.check_error(name, content, reason)

    def test_all_extensions_share_byte_limit_inclusive(self):
        for ext in ('txt', 'md', 'docx', 'pdf'):
            with self.subTest(ext=ext):
                self.check_error('a.' + ext, b'a' * (_LIMIT + 1), '5 MiB')
        # Size padding is an unparsed, stored ZIP part.
        xml = _xml(_paragraph('可读'))
        overhead = len(_archive(xml, {'padding': b''}, zipfile.ZIP_STORED))
        at_limit = _archive(xml, {'padding': b'x' * (_LIMIT - overhead)}, zipfile.ZIP_STORED)
        self.assertEqual(len(at_limit), _LIMIT)
        self.assertEqual(extract('ok.docx', at_limit)[0]['text'], '可读')

    def test_character_and_output_limits_are_inclusive_and_never_truncate(self):
        text = '中' * 200_000
        items = self.check_passages('a.txt', text.encode())
        self.assertEqual(''.join(item['text'] for item in items), text)
        self.check_error('a.txt', (text + '中').encode(), '20 万')
        self.check_error('a.txt', b'\n' * 200_000 + b'a', '20 万')
        rows = b'a\n' * 1999
        self.assertEqual(len(extract('a.md', rows + b'B' * 480)), 2000)
        self.check_error('a.md', rows + b'B' * 481, '2000')
        self.check_error('a.txt', b'a\n' * 2001, '2000')

    def test_docx_body_and_tables_follow_document_order_and_count_blank_positions(self):
        output = io.BytesIO()
        document = Document()
        document.sections[0].header.paragraphs[0].text = '页眉不可引用'
        document.add_paragraph()
        first = document.add_paragraph('同一')
        first.add_run('段落').bold = True
        first.add_run('\t甲\n乙')
        table = document.add_table(rows=2, cols=2)
        table.cell(1, 0).text = '备注'
        table.cell(1, 1).text = '甲'
        table.cell(1, 1).add_paragraph('乙')
        document.add_paragraph('第二段')
        document.add_table(rows=1, cols=1).cell(0, 0).text = '值' * 510
        document.save(output)
        self.assertEqual(self.check_passages('报告.DOCX', output.getvalue()), [
            {'locator': '正文第 2 段', 'text': '同一段落\t甲\n乙'},
            {'locator': '表格 1 第 2 行', 'text': '备注\t甲\n乙'},
            {'locator': '正文第 3 段', 'text': '第二段'},
            {'locator': '表格 2 第 1 行（分段 1）', 'text': '值' * 480},
            {'locator': '表格 2 第 1 行（分段 2）', 'text': '值' * 30},
        ])

    def test_docx_only_reads_visible_document_xml(self):
        body = ('<w:sdt><w:sdtContent><w:p><w:hyperlink><w:r><w:t>链接文字</w:t></w:r></w:hyperlink>'
                '<w:r><w:instrText>INCLUDETEXT secret</w:instrText></w:r>'
                '<w:del><w:r><w:t>secret</w:t></w:r></w:del></w:p></w:sdtContent></w:sdt>'
                '<w:altChunk/><w:ins>' + _paragraph('新增') + '</w:ins>')
        data = _archive(_xml(body, 'http://purl.oclc.org/ooxml/wordprocessingml/main').encode('utf-16'), {
            'word/header1.xml': _xml(_paragraph('secret')),
            'word/_rels/document.xml.rels': '<Relationship TargetMode="External" Target="file:///secret"/>',
            'word/vbaProject.bin': b'secret', 'word/comments.xml': b'\xff',
        })
        original = zipfile.ZipFile.open
        opened = []

        def track(archive, info, *args, **kwargs):
            opened.append(info.filename if isinstance(info, zipfile.ZipInfo) else info)
            return original(archive, info, *args, **kwargs)

        with patch.object(zipfile.ZipFile, 'open', track):
            items = extract('a.docx', data)
        self.assertEqual(opened, [_PART])
        self.assertEqual([item['text'] for item in items], ['链接文字', '新增'])

    def test_docx_rejects_malformed_structure_dtd_and_entities(self):
        for xml in [None, '<secret>', '<document><body/></document>', _xml(_paragraph('secret'), 'wrong'),
                    _xml('<w:p/>'), _xml(_paragraph('') + '<w:tbl/>'),
                    _xml('<w:ins>' * 65 + _paragraph('secret') + '</w:ins>' * 65)]:
            with self.subTest(xml=xml):
                self.check_error('secret.docx', _archive(xml, {'other': b'secret'}))
        self.check_error('a.docx', _archive(_xml(_paragraph('secret'), 'x' * 1025)), '命名空间')
        for encoding in ('utf-8', 'utf-16'):
            for dtd in ('<!DOCTYPE w:document>', '<!DOCTYPE w:document SYSTEM "file:///secret">',
                        '<!DOCTYPE w:document [<!ENTITY x SYSTEM "file:///secret">]>'):
                with self.subTest(encoding=encoding, dtd=dtd):
                    xml = dtd + _xml(_paragraph('&x;' if 'ENTITY' in dtd else 'secret'))
                    self.check_error('a.docx', _archive(xml.encode(encoding)), 'DTD')

    def test_docx_rejects_bad_zip_limits_and_encryption(self):
        xml = _xml(_paragraph('ok'))
        for extra, reason in [({'../secret': b''}, '封装'), ({'other': b'X' * 250_000}, '压缩'),
                              ({f'part{i}': b'' for i in range(256)}, '过多')]:
            self.check_error('a.docx', _archive(xml, extra), reason)
        self.check_error('a.docx', _archive(_xml(_paragraph('a' * 200_001)),
                                              compression=zipfile.ZIP_STORED), '20 万')
        self.check_error('a.docx', _archive(_xml(_paragraph('a') * 2001),
                                              compression=zipfile.ZIP_STORED), '2000')
        data = bytearray(_archive(xml))
        data[6] |= 1
        data[data.index(b'PK\x01\x02') + 8] |= 1
        self.check_error('a.docx', bytes(data), '加密')
        self.check_error('a.docx', b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1secret', '加密')
        self.check_error('a.docx', b'PK\x03\x04secret', 'DOCX')

    def test_docx_rejects_forged_valid_prefix_and_crc(self):
        prefix = _xml(_paragraph('secret')).encode()
        data = bytearray(_archive(prefix + b' ' * 250_000))
        for offset in (14, data.index(b'PK\x01\x02') + 16):
            struct.pack_into('<I', data, offset, zlib.crc32(prefix))
            struct.pack_into('<I', data, offset + 8, len(prefix))
        self.check_error('a.docx', bytes(data), '压缩')
        corrupt = bytearray(_archive(prefix))
        corrupt[corrupt.index(b'PK\x01\x02') + 16] ^= 1
        self.check_error('a.docx', bytes(corrupt), '校验')

    def test_pdf_physical_pages_and_page_local_paragraphs(self):
        data = _pdf(['中文原句。', 'Second line'], [], ['A' * 483, 'Second line'])
        self.assertEqual(self.check_passages('a.PDF', data), [
            {'locator': '第 1 页第 1 段', 'text': '中文原句。'},
            {'locator': '第 1 页第 2 段', 'text': 'Second line'},
            {'locator': '第 3 页第 1 段（分段 1）', 'text': 'A' * 480},
            {'locator': '第 3 页第 1 段（分段 2）', 'text': 'AAA'},
            {'locator': '第 3 页第 2 段', 'text': 'Second line'},
        ])
        self.check_error('a.pdf', data[:-10], 'PDF')

    def test_pdf_scanned_blank_and_encrypted(self):
        output = io.BytesIO()
        canvas = Canvas(output, invariant=1)
        canvas.drawInlineImage(Image.new('RGB', (4, 4), 'black'), 10, 20)
        canvas.save()
        self.check_error('a.pdf', output.getvalue(), '扫描')
        self.check_error('a.pdf', _pdf([]), '文字')
        for password in ('', 'secret'):
            writer = PdfWriter()
            writer.add_blank_page(100, 100)
            writer.encrypt(password)
            output = io.BytesIO()
            writer.write(output)
            self.check_error('a.pdf', output.getvalue(), '加密')

    def test_pdf_page_and_expansion_limits_restore_configuration(self):
        before = get_configuration()
        pages = [[]] * 99 + [['last']]
        self.assertEqual(extract('a.pdf', _pdf(*pages)), [{'locator': '第 100 页第 1 段', 'text': 'last'}])
        self.check_error('a.pdf', _pdf(*pages, []), '100 页')
        stream = DecodedStreamObject()
        stream.set_data(b' ' * (8 * 1024 * 1024 + 65536))
        writer = PdfWriter()
        page = writer.add_blank_page(100, 100)
        page[NameObject('/Contents')] = writer._add_object(stream.flate_encode())
        output = io.BytesIO()
        writer.write(output)
        self.check_error('a.pdf', output.getvalue(), '解压')
        self.assertIs(get_configuration(), before)

    def test_pdf_external_image_decoder_is_disabled_even_when_configured(self):
        stream = DecodedStreamObject()
        stream.set_data(b'secret')
        stream[NameObject('/Filter')] = NameObject('/JBIG2Decode')
        writer = PdfWriter()
        page = writer.add_blank_page(100, 100)
        page[NameObject('/Contents')] = writer._add_object(stream)
        output = io.BytesIO()
        writer.write(output)
        with patch('subprocess.run') as run, apply_configuration(jbig2dec_binary='test-decoder'):
            self.check_error('secret.pdf', output.getvalue(), 'PDF')
            run.assert_not_called()
            self.assertEqual(get_configuration().jbig2dec_binary, 'test-decoder')

    def test_pdf_repeated_forms_cannot_bypass_the_text_limit(self):
        output = io.BytesIO()
        canvas = Canvas(output, invariant=1)
        canvas.beginForm('repeat')
        canvas.drawString(10, 10, 'abcdefghij' * 500)
        canvas.endForm()
        for _ in range(40):
            canvas.doForm('repeat')
        canvas.save()
        # pypdf 7.4.1 logs and swallows the visitor exception inside the form.
        with self.assertLogs('pypdf', level='WARNING'):
            self.check_error('a.pdf', output.getvalue(), '20 万')

    def test_pdf_cumulative_text_limit_and_parser_errors_are_safe(self):
        data = _pdf(['one'], ['two'])
        with patch('pypdf.PageObject.extract_text', side_effect=['a' * 100_000, 'b' * 100_001]):
            self.check_error('a.pdf', data, '20 万')
        with patch('pypdf.PageObject.extract_text', side_effect=ValueError('secret')):
            self.check_error('a.pdf', data, 'PDF')


if __name__ == '__main__':
    main()
