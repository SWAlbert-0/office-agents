"""Build a rules-only mixed report. Isolated real imports, review, and three downloads."""

import json
import os
import sys
import tempfile
import time
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from docx import Document
from fastapi.testclient import TestClient
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from office_api.examples import inputs
from office_api.main import create_app

QUOTES = ['现行制度规定低分回访时限为5个工作日。', '回访时限拟缩短至3个工作日，草案尚未通过审批。']


def run(client, out, *, local_model=False, started=None, direct=False):
    if local_model and direct:
        raise ValueError('Choose one model route')
    if local_model:
        info = client.get('/api/inference').json()
        assert info['available'] and info['provider'] == 'ollama' and info['model'] == 'qwen3.5:4b'
        assert info['tools'] and started is not None
    local_model = local_model or direct

    def upload(endpoint, filename, raw, **params):
        reply = client.post(
            '/api/' + endpoint + '/import',
            params={'filename': filename, **params},
            content=raw,
            headers={'Content-Type': 'application/octet-stream'},
        )
        reply.raise_for_status()
        return reply.json()

    def call(path, obj=None):
        reply = client.get('/api/' + path) if obj is None else client.post('/api/' + path, json=obj)
        reply.raise_for_status()
        return reply.json()

    def wait(status):
        deadline = time.monotonic() + (480 if local_model else 20)
        while time.monotonic() < deadline:
            task = call(url)
            if task['status'] not in ('running', 'queued'):
                assert task['status'] == status, (task['status'], task.get('error'))
                return task
            time.sleep(0.05)
        raise TimeoutError(status)

    sources = [
        upload('sources', name, raw, kind=kind, mapping=json.dumps(mapping))['id']
        for kind, name, raw, mapping in inputs('office')
    ]
    references = []
    for i, text in enumerate(QUOTES):
        name = f'回访记录{i}.txt'
        upload('knowledge', name, (text + '\n\nUNSELECTED_EXCERPT').encode())
        hits = call('knowledge/search', {'query': text})['items']
        references.append({'id': next(e['id'] for e in hits if e['name'] == name), 'quote': text})
    scope = {
        'sources': sources,
        'references': references,
        'department': '行政服务部',
        'period': '2026Q1',
        'title': '回访与出勤核对（模拟）',
        'prompt': '写行政服务部2026年第一季度考勤与满意度报告，联合分析并说明因果局限。将两份回访记录放在同一节，核对时限和审批状态。',
    }
    preview = call('author/preview', scope)
    job = call(
        'author/start',
        scope
        | {
            'engine': 'ollama' if direct else 'ai' if local_model else 'local',
            'consent': local_model,
            'request_id': uuid4().hex,
            'fingerprint': preview['fingerprint'],
        },
    )
    url = 'author/' + job['id']
    if local_model:
        started(job['id'])
    job = wait('awaiting')
    outline = job['steps'][0]['content']
    assert any(set(s.get('cites', [])) == {'q1', 'q2'} for s in outline['sections'])
    assert all(set(s['uses']) <= {'attendance', 'surveys'} for s in outline['sections'])
    call(
        url + '/approve',
        {
            'consent': local_model,
            'share_quotes': local_model,
            'revision': job['revision'],
            'outline': outline,
        },
    )
    job = wait('completed')
    reviews = [s['content'] for s in job['steps'] if s['stage'] in ('manager', 'checker')]
    if local_model:
        assert [s['stage'] for s in job['steps'][-2:]] == ['checker', 'manager']
        assert all(
            r['passed']
            and set(r['rubric']) == {'numbers', 'citations', 'logic'}
            and all(r['rubric'].values())
            for r in reviews[-2:]
        )
    else:
        assert len(reviews) == 2 and all(r['passed'] and 'rubric' not in r for r in reviews)
    path = 'reports/' + job['doc_id']
    doc = call(path)
    assert doc['status'] == 'draft'
    for ext in ('md', 'pdf', 'docx'):
        response = client.get(f'/api/{path}/export/{ext}?version={doc["version"]}')
        response.raise_for_status()
        raw = response.content
        if ext == 'md':
            text = raw.decode('utf8')
            assert text == doc['markdown']
        elif ext == 'pdf':
            text = ''.join(p.extract_text() for p in PdfReader(BytesIO(raw)).pages)
        else:
            word = Document(BytesIO(raw))
            text = ''.join(p.text for p in word.paragraphs)
            assert len(word.tables) >= 2
        text = ''.join(text.split())
        assert 'UNSELECTED_EXCERPT' not in text and '[U+' not in text
        for marker in [
            *QUOTES,
            '95.62%',
            '85%',
            '4份有效评分低于满意标准',
            '满意份数增加1份',
            '有效问卷数增加4份',
            '满意度下降16.67个百分点',
            '无法据此判断是否按时办结',
            '无法推断因果关系',
        ]:
            assert marker in text, (ext, marker)
        (out / ('mixed.' + ext)).write_bytes(raw)
    if local_model:
        return
    (out / 'reviews.json').write_text(
        json.dumps({'engine': 'local', 'reviews': reviews}, ensure_ascii=False, indent=2), encoding='utf8'
    )
    print('PASS offline rules, citations and downloads:', out.name)


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('Assertions required')
    runtime = ROOT / '.runtime'
    runtime.mkdir(exist_ok=True)
    result = Path(tempfile.mkdtemp(prefix='review-check-', dir=runtime))
    with tempfile.TemporaryDirectory(dir=runtime) as tmp:
        os.environ['OFFICE_TEAM_DIR'] = str(Path(tmp) / 'none')
        with TestClient(create_app(data_dir=Path(tmp) / 'api', team=False)) as api:
            run(api, result)
