"""Exercise two periods of simulated service data in disposable Chrome contexts."""

import csv
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from check_editor import run
from docx import Document
from pypdf import PdfReader

from office_tools.cycles import CHINA


def local_only(*args):
    raise AssertionError('unexpected gateway request')


def prepare(out: Path):
    rows = [
        ('运营中心', day, count)
        for day, count in [
            ('2025-03-31', 350),
            ('2025-04-30', 300),
            ('2025-10-31', 318),
            ('2025-11-30', 295),
            ('2025-12-31', 358),
            ('2026-01-31', 342),
            ('2026-02-28', 320),
            ('2026-03-31', 400),
            ('2026-04-09', 104),
            ('2026-04-21', 76),
            ('2026-04-30', 100),
        ]
    ]
    for name, columns, data in [
        ('办理台账-三月-模拟.csv', ['部门', '日期', '办理量'], rows[:-3]),
        (
            '回访问卷-逐日-模拟.csv',
            ['部门', '日期', '编号', '评分'],
            [('运营中心', '2026-03-31', 'S01', 4), ('运营中心', '2026-04-09', 'S02', 2)],
        ),
        (
            '办理台账-四月-模拟.csv',
            ['办理量', '部门', '日期'],
            [(value, dept, day) for dept, day, value in rows],
        ),
    ]:
        with (out / name).open('x', encoding='utf-8-sig', newline='') as f:
            writer = csv.writer(f)
            writer.writerow(columns)
            writer.writerows(data)


def verify(out):
    docx = next(out.glob('*.docx'))
    with ZipFile(docx) as archive:
        assert archive.testzip() is None
    word = Document(docx)
    assert len(word.tables) == 1 and len(word.inline_shapes) == 1
    assert [c.text for c in word.tables[0].rows[-1].cells][1:] == ['295', '358', '342', '320', '400', '280']
    pdf = next(out.glob('*.pdf'))
    assert b'/FontFile2' in pdf.read_bytes()
    reader = PdfReader(pdf)
    pages = reader.pages
    closing = ''.join(pages[-1].extract_text().split())
    for phrase in ('跟进事项', '数据来源与口径', '快照v2'):
        assert phrase in closing, phrase
    assert len(reader.outline) == 3
    assert [reader.get_destination_page_number(d) for d in reader.outline[-2:]] == [len(pages) - 1] * 2
    for text in [
        next(out.glob('*.md')).read_text(encoding='utf8'),
        '\n'.join(p.text for p in word.paragraphs),
        '\n'.join(p.extract_text() for p in pages),
    ]:
        text = ''.join(text.split())
        for phrase in [
            '2026年4月',
            '280次',
            '环比下降30%',
            '同比下降6.67%',
            '完成度80%',
            '核对延时服务排班',
            '快照v2',
        ]:
            assert phrase in text, phrase
        assert '核查转办记录' not in text and '内部意见' not in text
    print('PASS exported text and native table, PDF pages', len(pages))


if __name__ == '__main__':
    output = []

    def files(out):
        prepare(out)
        output.append(out)

    with patch('office_api.schedules.clock', return_value=datetime(2026, 5, 1, 11, tzinfo=CHINA)):
        run('cycles', local_only, prepare=files, team=True)
    verify(output[0])
