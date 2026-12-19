"""Run over stdin only in a disposable offline service container, with OFFICE_MODE=team."""

import io
import json
import os
import secrets
import time
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener

from docx import Document
from pypdf import PdfReader


class User:
    def __init__(self):
        self.client = build_opener(HTTPCookieProcessor(CookieJar()))
        self.csrf = 'start'

    def call(self, path, data=None, *, method=None, expected=200, binary=False):
        headers = {'Content-Type': 'application/json'}
        if path != 'session':
            headers['X-Office-Session'] = self.csrf
        request = Request(
            'http://127.0.0.1:8000/api/' + path,
            data=None if data is None else json.dumps(data).encode(),
            headers=headers,
            method=method,
        )
        try:
            with self.client.open(request, timeout=8) as response:
                assert response.status == expected
                assert response.headers['Cache-Control'] == 'no-store'
                return response.read() if binary else json.load(response)
        except HTTPError as exc:
            if exc.code != expected:
                raise
            exc.close()

    def join(self, name, code=None):
        data = {'name': name, 'login': name, 'password': secrets.token_urlsafe(24)}
        self.call(
            'join' if code else 'bootstrap', {**data, **({'code': code} if code else {'space': '模拟办公室'})}
        )
        me = self.call('session')
        self.csrf = me['csrf']
        return me['user']['id']


def main():
    assert os.getuid() == 1000 and os.getenv('OFFICE_MODE') == 'team'
    author, reviewer, peer = User(), User(), User()
    for _ in range(80):
        try:
            state = author.call('session')
            break
        except OSError:
            time.sleep(0.1)
    else:
        raise RuntimeError('Service unavailable')
    assert state['setup'] and state['team']
    author.call('workspace', expected=401)
    author.join('writer')
    rid = reviewer.join('reviewer', author.call('invites', {})['code'])
    peer.join('other', author.call('invites', {})['code'])
    for asset in Path('web').iterdir():
        if asset.is_file():
            with author.client.open('http://127.0.0.1:8000/' + asset.name, timeout=5) as res:
                assert res.read() == asset.read_bytes()
    blocks = [{'key': 'projects', 'heading': '项目交付', 'text': '按台账核对交付状态。'}]
    plan = {
        'department': '技术部',
        'period': '2026Q2',
        'sources': ['sample-projects'],
        'blocks': blocks,
        'title': '交付复盘',
    }
    url = 'reports/' + author.call('reports', plan)['id']
    reviewer.call(url, expected=404)
    author.call(url + '/submit', {'version': 1, 'reviewer': rid})
    assert reviewer.call('workspace')['reports'][0]['role'] == 'reviewer'
    reviewer.call(url + '/decision', {'version': 2, 'action': 'return', 'note': '补充跟进安排'})
    reviewer.call(url, expected=404)
    blocks[0]['text'] = '项目负责人每周复核验收材料。'
    author.call(
        url, {'version': 3, 'status': 'draft', 'blocks': blocks, 'title': plan['title']}, method='PUT'
    )
    author.call(url + '/submit', {'version': 4, 'reviewer': rid})
    reviewer.call(url + '/decision', {'version': 2, 'action': 'approve'}, expected=409)
    peer.call(url + '/export/pdf', expected=404)
    reviewer.call(url + '/decision', {'version': 5, 'action': 'approve'})
    final = author.call(url)
    assert final['version'] == 6 and final['status'] == 'final' and len(final['team']['activity']) == 6
    for ext in ['md', 'pdf', 'docx']:
        content = reviewer.call(url + '/export/' + ext + '?version=6', binary=True)
        if ext == 'pdf':
            assert b'/FontFile2' in content
            text = ''.join(p.extract_text() for p in PdfReader(io.BytesIO(content)).pages)
        elif ext == 'docx':
            doc = Document(io.BytesIO(content))
            assert len(doc.tables) == 1
            text = ''.join(p.text for p in doc.paragraphs)
        else:
            text = content.decode()
        assert '每周复核验收材料' in ''.join(text.split()) and '补充跟进安排' not in text
    reviewer.call('logout', {})
    reviewer.call(url, expected=401)
    print(
        'PASS isolated team service, uid 1000, 3 users,',
        len(list(Path('web').iterdir())),
        'assets, return, stale denial, final, audit, three exports, logout',
    )


if __name__ == '__main__':
    main()
