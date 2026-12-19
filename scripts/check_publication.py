"""Disposable Chrome proofing session. Only synthetic inputs, no gateway requests."""

from zipfile import ZipFile

from check_editor import run
from docx import Document
from pypdf import PdfReader

from office_api.examples import CASES, inputs


def prepare(out):
    for case in CASES:
        for _, name, raw, _ in inputs(case):
            with (out / name).open('xb') as stream:
                stream.write(raw)
    with (out / '窗口值班纪要-模拟.txt').open('x', encoding='utf8') as stream:
        stream.write(
            '4 月 9 日起，窗口试行分时预约。线下日结表与预约平台分别登记，统计岗尚未完成逐笔核对。\n\n非选中内容不应导出。'
        )


def verify(out):
    assert len(list(out.glob('*.pdf'))) == 3
    for path in out.glob('*.pdf'):
        word = path.with_suffix('.docx')
        with ZipFile(word) as archive:
            assert archive.testzip() is None
        doc = Document(word)
        pdf = PdfReader(path)
        assert len(doc.inline_shapes) == (2 if '行政' in path.name else 1)
        assert len(doc.tables) >= 3
        assert len(pdf.outline) == len(doc.element.xpath('//w:bookmarkStart'))
        assert any(
            '/FontFile2' in str(o.get_object().get('/FontDescriptor', '').get_object())
            for o in pdf.pages[0]['/Resources']['/Font'].get_object().values()
            if o.get_object().get('/FontDescriptor')
        )
        texts = [
            ''.join(p.extract_text() for p in pdf.pages),
            path.with_suffix('.md').read_text(encoding='utf8'),
            ''.join(p.text for p in doc.paragraphs)
            + ''.join(c.text for t in doc.tables for row in t.rows for c in row.cells),
        ]
        checks = (
            [
                '目标350次',
                '现场受理',
                '130',
                '分时预约',
                '可能解释',
                '待确认',
                '核对开放日',
                '窗口值班纪要-模拟.txt',
            ]
            if '运营' in path.name
            else (
                ['身份同步', '已延期', '回放清单', '50%']
                if '项目' in path.name
                else ['95.62%', '85%', '综合保障部', '有效回访', '22人日']
            )
        )
        for text in texts:
            compact = ''.join(text.split())
            for part in checks:
                assert part in compact, (path.name, part)
            assert all(s not in compact for s in ('内部意见', '非选中内容', 'reviewer', 'X-Office-Session'))
        print(
            'PASS',
            path.name,
            len(pdf.pages),
            'pages',
            len(doc.tables),
            'tables',
            len(doc.inline_shapes),
            'charts',
            len(pdf.outline),
            'bookmarks',
        )


def offline(*args, **kwargs):
    raise AssertionError('unexpected model call')


if __name__ == '__main__':
    batch = []

    def init(out):
        batch.append(out)
        prepare(out)

    run('publication', offline, prepare=init, team=True)
    verify(batch[0])
