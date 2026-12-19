"""Run via stdin in a fresh, offline disposable team service, with check_team_service available."""

import os
import time
from io import BytesIO

from check_team_service import User
from docx import Document
from pypdf import PdfReader


def check_publication():
    assert (
        os.getuid() == 1000
        and os.getenv('OFFICE_MODE') == 'team'
        and os.getenv('OFFICE_SMOKE') == 'disposable'
    )
    a, b = User(), User()
    for _ in range(80):
        try:
            state = a.call('session')
            break
        except OSError:
            time.sleep(0.1)
    else:
        raise RuntimeError('Service unavailable')
    assert state['setup'] and state['team']
    a.join('writer')
    uid = b.join('reviewer', a.call('invites', {})['code'])
    for case, expected, charts in [
        ('operations', '现场受理', 1),
        ('delivery', '身份同步', 1),
        ('office', '综合保障部', 2),
    ]:
        url = 'reports/' + a.call('examples/' + case, {})['id']
        b.call(url + '/proof?version=1', method='POST', expected=404)
        doc = a.call(url)
        a.call(url + '/submit', {'version': 1, 'reviewer': uid})
        b.call(url + '/figures?version=2', expected=403)
        proof = PdfReader(BytesIO(b.call(url + '/proof?version=2', method='POST', binary=True)))
        b.call(url + '/decision', {'version': 2, 'action': 'approve', 'note': '内部核对'})
        final = b.call(url)
        assert (
            final['status'] == 'final'
            and doc['markdown'] == final['markdown']
            and doc['exhibits'] == final['exhibits']
        )
        word = Document(BytesIO(b.call(url + '/export/docx?version=3', binary=True)))
        pdf = PdfReader(BytesIO(b.call(url + '/export/pdf?version=3', binary=True)))
        assert len(pdf.pages) == len(proof.pages)
        assert len(word.inline_shapes) == charts == sum(len(p.images) for p in pdf.pages)
        assert len(pdf.outline) == len(word.element.xpath('//w:bookmarkStart'))
        text = ''.join(p.extract_text() for p in pdf.pages)
        assert expected in text and '内部核对' not in text
        assert any(
            '/FontDescriptor' in f.get_object() and '/FontFile2' in f.get_object()['/FontDescriptor']
            for f in pdf.pages[0]['/Resources']['/Font'].values()
        )
        print('PASS service', case, len(pdf.pages), 'pages', charts, 'images', len(word.tables), 'tables')


if __name__ == '__main__':
    check_publication()
