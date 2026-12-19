import io
import json
import struct
import zipfile
import zlib
from unittest import TestCase, main

from office_tools.datasets import analyze, normalize, parse_file


_NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
_REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
_PKG = 'http://schemas.openxmlformats.org/package/2006/relationships'
_SHEET = 'xl/worksheets/sheet2.xml'
_ROWS = '''<row r="1">
  <c r="A1" t="s"><v>0</v></c><c r="B1" t="inlineStr"><is><t>日期</t></is></c>
  <c r="C1" t="str"><v>服务量</v></c><c r="D1" t="str"><v>备注</v></c></row>
  <row r="2"><c r="A2" t="s"><v>1</v></c><c r="B2" s="1"><v>46143.5</v></c>
  <c r="C2"><v>0</v></c></row>
  <row r="4"><c r="A4" t="inlineStr"><is><r><t>甲</t></r><r><t>部</t></r></is></c>
  <c r="B4" s="2"><v>46144</v></c><c r="C4"><v>3.0</v></c>
  <c r="D4" t="d"><v>2026-05-02T00:00:00</v></c></row>'''


def _archive(parts):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        for path, data in parts.items():
            archive.writestr(path, data)
    return buffer.getvalue()


def _workbook(rows=_ROWS, epoch='0', extra=None):
    parts = {
        '[Content_Types].xml': '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                               '<Default Extension="xml" ContentType="application/xml"/></Types>',
        '_rels/.rels': f'<Relationships xmlns="{_PKG}"><Relationship Id="w" '
                       f'Type="{_REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        'xl/workbook.xml': f'<workbook xmlns="{_NS}" xmlns:r="{_REL}"><workbookPr date1904="{epoch}"/>'
                           '<sheets><sheet name="数据" sheetId="2" r:id="rId2"/></sheets></workbook>',
        'xl/_rels/workbook.xml.rels': f'<Relationships xmlns="{_PKG}"><Relationship Id="rId2" '
                                      f'Type="{_REL}/worksheet" Target="/{_SHEET}"/></Relationships>',
        'xl/sharedStrings.xml': f'<sst xmlns="{_NS}"><si><t>部门</t></si><si><r><t>甲</t></r>'
                                '<r><t>部</t></r><rPh sb="0" eb="1"><t>拼音</t></rPh></si></sst>',
        'xl/styles.xml': f'<styleSheet xmlns="{_NS}"><numFmts><numFmt numFmtId="164" '
                         'formatCode="yyyy-mm-dd"/></numFmts><cellStyleXfs><xf numFmtId="14"/></cellStyleXfs>'
                         '<cellXfs><xf numFmtId="0"/><xf numFmtId="14"/><xf numFmtId="164"/></cellXfs></styleSheet>',
        _SHEET: f'<worksheet xmlns="{_NS}"><sheetData>{rows}</sheetData></worksheet>',
    }
    return _archive(parts | (extra or {}))


def _records(kind, text):
    data = parse_file('test.csv', text.encode())
    return normalize(data, kind, {h: h for h in data['headers']})


class ImportTest(TestCase):
    def test_encodings_delimiters_quotes_and_whitespace(self):
        for ext, delimiter in [('CSV', ','), ('tsv', '\t'), ('txt', '|')]:
            for encoding in ('utf-8', 'utf-8-sig', 'gb18030'):
                with self.subTest(ext=ext, encoding=encoding):
                    text = f' 部门 {delimiter}说明\r\n 甲部 {delimiter}"甲{delimiter}乙"\r\n'
                    self.assertEqual(parse_file('工作表.' + ext, text.encode(encoding)),
                                     {'headers': ['部门', '说明'], 'rows': [['甲部', f'甲{delimiter}乙']]})

    def test_text_errors_are_safe_and_actionable(self):
        for filename, data, reason in [
            ('data.xls', b'old', 'XLSX'), ('data.csv', b'', '非空'), ('data.txt', b'\xff', '编码'),
            ('data.csv', b'a, a\n1,2', '1 行'), ('data.csv', b'a,\n1,2', '1 行'),
            ('data.csv', b'a,b\n', '2 行'), ('data.csv', b'a,b\n1,2,3', '2 行'),
            ('data.csv', b'a,b\n1', '2 行'), ('data.csv', b'a\n"secret', '2 行'),
            ('data.csv', b'a\n \t=secret', '公式'), ('data.tsv', b'a\n@secret', '公式'),
            ('data.csv', b'a\nsecret\x00', '控制字符'), ('data.xlsx', b'secret', 'XLSX'),
        ]:
            with self.subTest(filename=filename, reason=reason), self.assertRaisesRegex(ValueError, reason) as exc:
                parse_file(filename, data)
            self.assertNotIn('secret', str(exc.exception))

    def test_multiline_csv_uses_spreadsheet_row_numbers(self):
        prefix = 'department,date,count,note\n甲,2026-01,1,"第一行\n第二行"\n'
        for suffix in ('甲,2026-02,2,"secret', '甲,2026-02,-2,secret'):
            with self.subTest(suffix=suffix), self.assertRaisesRegex(ValueError, '3 行'):
                _records('services', prefix + suffix)

    def test_exact_byte_limit(self):
        row = b'x' * 255 + b',' + b'y' * 255 + b'\n'
        data = b'a,b\n' + row * 4095 + row[4:]
        self.assertEqual(len(data), 2 * 1024 * 1024)
        self.assertEqual(len(parse_file('a.csv', data)['rows']), 4096)

    def test_exact_table_limits(self):
        header = ','.join(f'c{i}' for i in range(60))
        row = ','.join(['x' * 300] + ['b'] * 59)
        data = parse_file('test.csv', f'{header}\n{row}'.encode())
        self.assertEqual((len(data['headers']), len(data['rows'][0][0])), (60, 300))
        self.assertEqual(len(parse_file('a.csv', b'a\n' + b'1\n' * 5000)['rows']), 5000)
        for content, reason in [(b'x' * (2 * 1024 * 1024 + 1), '2 MiB'),
                                (b'a\n' + b'1\n' * 5001, '5000'),
                                (b'a\n' + b'x' * 301, '300'), ((header + ',x\n').encode(), '60')]:
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                parse_file('test.csv', content)

    def test_workbook_relationships_styles_rich_text_and_sparse_rows(self):
        data = parse_file('data.XLSX', _workbook())
        self.assertEqual(data['headers'], ['部门', '日期', '服务量', '备注'])
        self.assertEqual(data['rows'], [['甲部', '2026-05-01', '0', ''], ['', '', '', ''],
                                        ['甲部', '2026-05-02', '3.0', '2026-05-02']])
        records = normalize(data, 'services', {'department': '部门', 'date': '日期', 'count': '服务量'})
        self.assertEqual(records, [{'department': '甲部', 'date': '2026-05-01', 'count': 0},
                                   {'department': '甲部', 'date': '2026-05-02', 'count': 3}])

    def test_both_date_epochs_and_excel_leap_day(self):
        for epoch, serial, expected in [('true', '44681', '2026-05-01'), ('1', '0', '1904-01-01'),
                                        ('0', '1', '1900-01-01'), ('0', '59', '1900-02-28'),
                                        ('0', '61', '1900-03-01')]:
            with self.subTest(epoch=epoch, serial=serial):
                content = _workbook(_ROWS.replace('46143.5', serial), epoch)
                self.assertEqual(parse_file('a.xlsx', content)['rows'][0][1], expected)
        for serial in ('60', '-1', '1e9999999', 'NaN'):
            with self.subTest(serial=serial), self.assertRaisesRegex(ValueError, '2 行.*日期'):
                parse_file('a.xlsx', _workbook(_ROWS.replace('46143.5', serial)))

    def test_workbook_rejects_formulas_errors_sparse_overflow_and_bad_indices(self):
        for old, new, message in [
            ('<v>3.0', '<f>secret()</f><v>3.0', '4 行.*公式'), ('r="C4"', 'r="C4" t="e"', '4 行'),
            ('<v>1</v>', '<v>-1</v>', '2 行.*索引'), ('r="D4"', 'r="BI4"', '4 行.*60'),
            ('<row r="4">', '<row r="9000000">', '5000'), ('r="D4"', 'r="A4"', '4 行'),
        ]:
            with self.subTest(new=new), self.assertRaisesRegex(ValueError, message) as exc:
                parse_file('a.xlsx', _workbook(_ROWS.replace(old, new)))
            self.assertNotIn('secret', str(exc.exception))

    def test_entity_external_relationship_and_malformed_xml(self):
        entity = '<!DOCTYPE worksheet [<!ENTITY x SYSTEM "file:///secret">]><worksheet>&x;</worksheet>'
        for extra, message in [({_SHEET: entity}, '实体'), ({_SHEET: entity.encode('utf-16')}, '实体'),
                               ({_SHEET: '<secret/>' * 2}, 'XLSX'),
                               ({'xl/worksheets/_rels/sheet2.xml.rels': '<Relationships><Relationship '
                                 'TargetMode="External" Target="https://secret.invalid/"/></Relationships>'}, '外部链接')]:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message) as exc:
                parse_file('a.xlsx', _workbook(extra=extra))
            self.assertNotIn('secret', str(exc.exception))

    def test_invalid_xml_structure_is_rejected(self):
        for extra in [{_SHEET: f'<other>{_ROWS}</other>'},
                      {_SHEET: f'<worksheet>{_ROWS}</worksheet>'},
                      {'xl/styles.xml': '<styleSheet><numFmt formatCode="' + '[' * 1025 + '"/></styleSheet>'},
                      {_SHEET: '<worksheet>' + '<x>' * 50 + '</x>' * 50 + '</worksheet>'}]:
            with self.assertRaises(ValueError):
                parse_file('a.xlsx', _workbook(extra=extra))

    def test_workbook_bounds_include_unread_entries_and_forged_prefix(self):
        for extra in [{'other': b'x' * 200000}, {'../other': b'x'}, {f'p{i}': b'x' for i in range(129)}]:
            with self.assertRaises(ValueError):
                parse_file('a.xlsx', _workbook(extra=extra))
        # Forge both sizes and the CRC so a reader that trusts the prefix accepts it.
        content = bytearray(_workbook(extra={'unused': b'x' * 200000}))
        local, central = content.rindex(b'PK\x03\x04'), content.rindex(b'PK\x01\x02')
        for start in (local + 14, central + 16):
            struct.pack_into('<I', content, start, zlib.crc32(b'xx'))
            struct.pack_into('<I', content, start + 8, 2)
        with self.assertRaisesRegex(ValueError, '压缩'):
            parse_file('a.xlsx', bytes(content))


class NormalizeTest(TestCase):
    def test_supported_dates_months_ids_and_mapping(self):
        for value in ('2026/5', '2026-05', '2026.5.1', '2026年5月', '2026年5月1日', '2026/05/01',
                      '202605', '20260501', '46143', '2026-05-01T08:00:00'):
            with self.subTest(value=value):
                data = parse_file('a.csv', f'额外列,日期,问卷,科室,得分\nsecret,{value},001,甲部, '.encode())
                records = normalize(data, 'surveys', dict(date='日期', department='科室', score='得分', id='问卷'))
                self.assertEqual(records, [dict(department='甲部', id='001', date='2026-05-01', score=None)])

    def test_missing_duplicate_mapping_and_unsupported_kind(self):
        data = parse_file('a.csv', b'a,b,c\n1,2,3')
        for mapping in [{}, dict(department='a', date='a', count='b'), dict(department='a', date='b', count='x')]:
            with self.assertRaisesRegex(ValueError, '1 行'):
                normalize(data, 'services', mapping)
        with self.assertRaisesRegex(ValueError, '请选择'):
            normalize(data, 'unknown', {})

    def test_reject_invalid_records_without_disclosing_values(self):
        for kind, fields, values in [
            ('attendance', 'expected,attended', ['0,0', '1,-1', '3,4', '6.5,3', '3,']),
            ('surveys', 'id,score', ['Q,0', 'Q,6', 'Q,1.2', ',3', 'Q,secret']),
            ('projects', 'id,name,status', ['Q,,已完成', 'Q,X,暂停', ',X,进行中']),
            ('services', 'count', ['-1', '2.1', '1e99', 'NaN']),
        ]:
            for value in values:
                with self.subTest(kind=kind, value=value), self.assertRaisesRegex(ValueError, '3 行') as exc:
                    _records(kind, f'department,date,{fields}\n\nsecret,2026-01,{value}')
                self.assertNotIn('secret', str(exc.exception))
        for row in ('甲,2026-02-29,3', '甲,2026-13,3', '甲,secret,5', '甲,,3', ',2026-01,1'):
            with self.assertRaisesRegex(ValueError, '2 行'):
                _records('services', f'department,date,count\n{row}')

    def test_duplicate_scope_and_conflicts(self):
        for kind, fields, value, conflict in [('surveys', 'score', '5', '4'),
                                              ('projects', 'name,status', '项目,已完成', '项目,进行中')]:
            text = f'department,date,id,{fields}\n甲,2026-04,A,{value}\n甲,2026-04,A,{value}\n乙,2026-04,A,{value}'
            self.assertEqual(len(_records(kind, text)), 2)
            with self.assertRaisesRegex(ValueError, '5 行.*重复'):
                _records(kind, text + f'\n甲,2026-04,A,{conflict}')
        with self.assertRaisesRegex(ValueError, '3 行.*重复'):
            _records('attendance', 'department,date,expected,attended\n甲,2026-04,1,1\n甲,2026-04-30,1,1')


class AnalyzeTest(TestCase):
    def report(self, kind, text, count, metric, period='2026Q2'):
        rows = _records(kind, text)
        result = analyze(rows, kind, '甲', period)
        self.assertEqual(set(result), {'count', 'metrics', 'headline', 'insight', 'headers', 'table', 'series', 'note'})
        encoded = json.dumps(result, ensure_ascii=False, allow_nan=False)
        self.assertNotIn('secret', encoded)
        self.assertEqual(json.loads(encoded), result)
        self.assertEqual(result['count'], count)
        self.assertEqual(result['metrics'][0], dict(zip(('label', 'value', 'unit'), metric)))
        self.assertLessEqual(len(result['table']), 12)
        self.assertEqual(result['series'], [{'label': r[0], 'value': r[-1]} for r in result['table']])
        for row in result['table']:
            self.assertEqual(len(row), len(result['headers']))
            self.assertIsInstance(row[-1], (int, float))
        for field in ('headline', 'insight', 'note'):
            self.assertTrue(result[field])
        return result

    def test_attendance_weighted_months_and_coverage(self):
        text = ('department,date,expected,attended\n甲,2026-06,10,8\n甲,2026-04,100,99\n甲,2026-05,90,89'
                '\n甲,2026-07,20,0\n甲,2025-04,20,0\n甲乙,2026-05,30,0')
        result = self.report('attendance', text, 3, ('出勤率', 98, '%'))
        self.assertEqual(result['table'], [['2026-04', 100, 99, 99], ['2026-05', 90, 89, 98.89], ['2026-06', 10, 8, 80]])
        self.assertIn('2026-06', result['insight'])
        self.report('attendance', text, 1, ('出勤率', 80, '%'), '2026-06')
        rows = _records('attendance', text)
        for period in ('2026Q1', '2026-03', '2026'):
            with self.assertRaisesRegex(ValueError, '缺失.*2026-03'):
                analyze(rows, 'attendance', '甲', period)
        with self.assertRaisesRegex(ValueError, '重复'):
            analyze(rows + rows, 'attendance', '甲', '2026Q2')

    def test_surveys_blank_months_and_weighted_satisfaction(self):
        text = ('department,date,id,score\n甲,2026-04,secret,5\n甲,2026-06,A,3\n甲,2026-06,B,4'
                '\n甲,2026-05,C,\n乙,2026-04,A,1\n甲,2026-07,D,5')
        result = self.report('surveys', text, 4, ('满意度', 66.67, '%'))
        self.assertEqual(result['table'], [['2026-04', 1, 1, 100], ['2026-06', 2, 1, 50]])
        self.assertEqual([m['value'] for m in result['metrics'][1:]], [3, 2, 1])
        with self.assertRaisesRegex(ValueError, '有效评分'):
            analyze(_records('surveys', text), 'surveys', '甲', '2026-05')

    def test_project_status_counts_only(self):
        text = ('department,date,id,name,status\n甲,2026-04,A,secret,已延期\n甲,2026-04,B,secret,未开始'
                '\n甲,2026-04,C,secret,已完成\n乙,2026-05,C,secret,进行中\n甲,2026-03,D,secret,进行中')
        result = self.report('projects', text, 3, ('项目总数', 3, '个'))
        self.assertEqual(dict(result['table']), {'已延期': 1, '已完成': 1, '未开始': 1, '进行中': 0})

    def test_sparse_services_explicit_zero_and_full_year(self):
        text = ('department,date,count\n甲,2026-06,2\n甲,2026-04,0\n甲,2026-06,2'
                '\n乙,2026-06,40\n甲,2027-04,40\n甲,2026-12,10')
        result = self.report('services', text, 3, ('服务量', 4, '次'))
        self.assertEqual(result['table'], [['2026-04', 0], ['2026-06', 4]])
        self.report('services', text, 4, ('服务量', 14, '次'), '2026')
        self.report('services', text, 1, ('服务量', 0, '次'), '2026-04')
        full = 'department,date,count\n' + '\n'.join(f'甲,2026-{month},1' for month in range(1, 13))
        self.assertEqual(len(self.report('services', full, 12, ('服务量', 12, '次'), '2026')['table']), 12)

    def test_invalid_period_and_empty_selection(self):
        rows = _records('services', 'department,date,count\n甲,2026-06,0')
        for period in ('2026Q0', '2026Q5', '2026-1', '2026-13', '2026-05-01', '0000', '', None):
            with self.subTest(period=period), self.assertRaisesRegex(ValueError, '年份'):
                analyze(rows, 'services', '甲', period)
        for kind, department in [('services', '乙'), ('services', ''), ('other', '甲')]:
            with self.assertRaises(ValueError):
                analyze(rows, kind, department, '2026Q2')


if __name__ == '__main__':
    main()
