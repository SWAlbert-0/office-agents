"""Run only inside the fresh team service started by check_flash.sh. No Gateway patches."""

import argparse
import io
import json
import os
import re
import sqlite3
import time
import traceback
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from trace import (
    ROLES,
    assistant_events,
    business_events,
    collect_events,
    tool_shapes,
    verify,
)
from urllib.parse import urlencode
from urllib.request import Request
from uuid import uuid4
from zipfile import ZipFile

from check_team_service import User
from docx import Document
from PIL import Image
from pypdf import PdfReader

from office_api.examples import inputs
from office_flow.probe import probe

ROOT = Path('/app/.runtime/team')
OUT = Path('/results')
MODEL = os.environ.get('FLASH_MODEL')
CASES = ('probe', 'tech', 'admin', 'mixed', 'section', 'selection')
PRIVATE = 'LOCAL_ONLY_76DE'
QUOTES = ('现行制度规定低分回访时限为5个工作日。', '回访时限拟缩短至3个工作日，草案尚未通过审批。')
CONTEXT = '分时预约与窗口日结单尚未完成逐笔核对。'


def now():
    return datetime.now(UTC).isoformat()


def save(name, data):
    with (OUT / name).open('xb') as f:
        f.write(data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False, indent=2).encode())


def usage():
    # Count only provider-tagged assistant events in this throwaway gateway. Never export their content.
    total = Counter()
    for agent in ROLES:
        path = ROOT / 'agents' / agent / 'agent/openclaw-agent.sqlite'
        if not path.exists():
            continue
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
            for raw, _ in assistant_events(db):
                if not raw:
                    total['unreadable'] += 1
                    continue
                msg = json.loads(raw)['message']
                if msg.get('provider') != 'office' or msg.get('model') != MODEL:
                    continue
                total['assistant_events'] += 1
                if msg.get('stopReason') == 'error':
                    error = str(msg.get('errorMessage', ''))
                    code = re.search(r'\b(400|401|403|404|408|429|5\d\d)\b', error)
                    total['provider_error_' + (code[1] if code else 'other')] += 1
                values = msg.get('usage') or {}
                if MODEL == 'DeepSeek-Flash' and values.get('totalTokens'):
                    total['usage_events'] += 1
                    for key in ('input', 'output', 'cacheRead', 'cacheWrite', 'totalTokens'):
                        total[key] += values.get(key, 0)
    return total


def upload(user, endpoint, filename, raw, **params):
    url = 'http://127.0.0.1:8000/api/' + endpoint + '?' + urlencode({'filename': filename, **params})
    request = Request(
        url, data=raw, headers={'Content-Type': 'application/octet-stream', 'X-Office-Session': user.csrf}
    )
    with user.client.open(request, timeout=12) as res:
        return json.load(res)


def reference(user, name, text):
    upload(user, 'knowledge/import', name, (text + '\n\n' + PRIVATE).encode())
    hits = user.call('knowledge/search', {'query': text})['items']
    return {'id': next(h['id'] for h in hits if h['name'] == name and text in h['text']), 'quote': text}


def review_note(message):
    # Only short business decisions from our synthetic tasks may leave the disposable service.
    if re.search(
        r'(?i)bearer|sk-|session|csrf|cookie|receipt|password|token|LOCAL_ONLY_|[a-z0-9_+./=-]{20,}', message
    ):
        return '[已隐藏]'
    return message[:400]


def wait(user, row, status='completed'):
    deadline = time.monotonic() + 900
    path = ('author/' if row['case'] == 'mixed' else 'tasks/') + row['task']
    while time.monotonic() < deadline:
        task = user.call(path)
        if task['status'] not in ('queued', 'running'):
            row['status'] = task['status']
            if 'steps' in task:
                row['stage'] = task['stage']
                row['steps'] = [
                    {k: step[k] for k in ('stage', 'round', 'elapsed_ms')}
                    | {'local_check': bool(step['content'].get('local_check'))}
                    for step in task['steps']
                ]
            if row['case'] == 'mixed':
                row['review_checks'] = [
                    {'stage': s['stage'], 'round': s['round'], 'passed': s['content']['passed'],
                     'local': bool(s['content'].get('local_check')), 'rubric': s['content'].get('rubric'),
                     'hints': len(s['content'].get('findings', {}).get('style', [])) + int(bool(s['content'].get('style')))}
                    for s in task.get('steps', []) if s['stage'] in ('checker','manager')
                ]
            row['rejections'] = [
                review_note(step['content']['reason'])
                for step in task.get('steps', [])
                if step['content'].get('passed') is False
            ] + [
                review_note(event['message'])
                for event in task.get('events', [])
                if event['agent'] in ('checker', 'manager')
                and event['message'].startswith(('审核退回', '验收退回'))
            ]
            if task['status'] == 'failed':
                row['failure'] = task.get('error')
            assert task['status'] == status
            return task
        time.sleep(0.5)
    raise TimeoutError('case deadline')


def trace_case(row):
    tid = row['task']
    if row['case'] == 'probe':
        events = row['events']
    else:
        events = row['events'] = []
        for item in author.call('tasks/' + tid)['events']:
            details = item.get('details', {})
            if 'step' in details:
                events.append({'agent': item['agent'], 'time': item['time'], **details})
    received = [x for x in events if x['kind'] == 'received']
    row['receipts'] = len(received)
    row['unconfirmed'] = sum(e['kind'] == 'unconfirmed' for e in events)
    row['business_tools'] = business_events(ROOT, tid, events)
    native = row['tools'] = collect_events(ROOT, tid)
    indexed = {(x['step'], x['attempt']): x for x in native}
    gaps = row['evidence_gaps'] = []
    sent_events = {(e['step'], e['attempt']): e for e in events if e['kind'] == 'sent'}
    for event in received:
        key = event['step'], event['attempt']
        sent, tool = sent_events.get(key), indexed.get(key, {})
        if not sent:
            cause = 'missing_application_send'
        elif not tool.get('sender'):
            cause = 'missing_native_send'
        elif not tool.get('reader'):
            cause = 'missing_native_read'
        elif tool['sender'] != sent['agent'] or not (
            tool['target'] == sent['target'] == tool['reader'] == event['agent']
        ):
            cause = 'role_mismatch'
        elif tool['sent'] > tool['read']:
            cause = 'read_before_send'
        else:
            continue
        gaps.append({'step': key[0], 'attempt': key[1], 'cause': cause})
    row['matched_receipts'] = len(received) - len(gaps)
    if gaps:
        raise ValueError('Incomplete evidence')
    if row.get('status') == 'completed':
        if row['case'] != 'mixed':
            verify(ROOT, tid)
            assert len(received) in ([7] if row['case'] == 'probe' else [5, 7])
        else:
            assert [(e['step'], e['agent']) for e in received] == [
                (i, step['stage']) for i, step in enumerate(row['steps'], 1) if not step['local_check']
            ]
            assert {x['agent'] for x in received} == set(ROLES)
            if MODEL == 'DeepSeek-Flash':
                reviews = row['review_checks']
                assert [s['stage'] for s in reviews[-2:]] == ['checker', 'manager']
                assert all(s['passed'] and not s['local'] for s in reviews[-2:])
                for item in reviews:
                    if not item['local']:
                        rubric = item['rubric']
                        assert set(rubric) == {'numbers', 'citations', 'logic'}
                        assert all(type(v) is bool for v in rubric.values())
                        assert item['passed'] is all(rubric.values())
    if MODEL == 'DeepSeek-Flash' and row['case'] in ('tech', 'admin', 'probe', 'mixed'):
        executed = {(x['step'], x['attempt'], x['role']) for x in row['business_tools']}
        expected = {(x['step'], x['attempt'], x['agent']) for x in received if x['agent'] in ('data', 'checker')}
        if not expected.issubset(executed) or (row.get('status') == 'completed' and not expected):
            raise ValueError('Missing scoped tool execution')
    row['tools_matched'] = bool(received) and row.get('status') == 'completed'


def privacy(row, blocked):
    count = 0
    for agent in ROLES:
        for path in (ROOT / agent / 'inbox').glob(row['task'] + '-*.json'):
            payload = json.loads(path.read_text(encoding='utf8'))['data']
            text = json.dumps(payload, ensure_ascii=False)
            assert not any(s in text for s in blocked)
            if row['case'] == 'mixed':
                assert all((q in text) == (agent != 'planner') for q in QUOTES)
            if row['case'] in ('section', 'selection'):
                assert not any(k in text for k in ('"table"', '"digest"', '"provenance"', '"exhibits"'))
            if row['case'] == 'selection':
                assert not payload.get('facts')
                assert set(payload['brief']) == {'scope', 'original', 'instruction'}
                assert payload['brief']['original'] == '请核对台账。'
                assert not any(k in text for k in ('"metrics"', '"headline"', '"comparison"', '"insight"'))
            count += 1
    assert count >= 5
    row['checked_inboxes'] = count


def download(row, ext, raw, keywords):
    if ext == 'md':
        text = raw.decode('utf8')
    elif ext == 'pdf':
        pdf = PdfReader(io.BytesIO(raw))
        text = ''.join(p.extract_text() for p in pdf.pages)
        assert b'/FontFile2' in raw and '[U+2022]' not in text and '\x00' not in text
        row['pages'] = len(pdf.pages)
    else:
        with ZipFile(io.BytesIO(raw)) as archive:
            assert archive.testzip() is None
        doc = Document(io.BytesIO(raw))
        text = ''.join(p.text for p in doc.paragraphs)
        text += ''.join(c.text for t in doc.tables for r in t.rows for c in r.cells)
        row['tables'] = len(doc.tables)
        assert doc.tables
    compact = ''.join(text.split())
    assert PRIVATE not in text and not re.search(r'(?i)bearer\s+|sk-[\w-]{16,}|x-office-session', text)
    assert all(''.join(k.split()) in compact for k in keywords)
    save(row['case'] + '.' + ext, raw)
    return text


def exports(user, row, path, doc, keywords):
    data = {
        ext: user.call(f'{path}/export/{ext}?version={doc["version"]}', binary=True)
        for ext in ('md', 'docx', 'pdf')
    }
    for ext, raw in data.items():
        text = download(row, ext, raw, keywords)
        if ext == 'md':
            assert text == doc['markdown']
    if doc.get('layout'):
        with ZipFile(io.BytesIO(data['docx'])) as archive:
            word = Image.open(io.BytesIO(archive.read('word/media/image1.png'))).convert('RGB')
            images = [im for p in PdfReader(io.BytesIO(data['pdf'])).pages for im in p.images]
            assert len(images) == 1 and word.size == (1560, 550)
            assert word.tobytes() == images[0].image.convert('RGB').tobytes()
            row['chart_equal'] = True


def run_probe(row):
    def progress(tid, agent, message, **details):
        row['task'] = tid
        row['events'].append({'agent': agent, 'time': now(), **details})

    row['events'] = []
    probe(progress=progress)
    row['status'] = 'completed'

    # Independent check against actual inboxes, without exporting prompts or receipts.
    def packet(role, step):
        (attempt,) = (
            e['attempt'] - 1
            for e in row['events']
            if e['step'] == step and e['agent'] == role and e['kind'] == 'received'
        )
        (path,) = (ROOT / role / 'inbox').glob(f'{row["task"]}-{step}-{attempt}-*.json')
        return json.loads(path.read_text(encoding='utf8'))['data']

    bad, feedback, final = packet('checker', 4), packet('writer', 5), packet('manager', 7)

    def rates(text):
        return re.findall(r'(?<![\d.])\d+(?:\.\d+)?(?=\s*%)', text)

    assert set(rates(bad['stats'])) == {'80'} and rates(bad['draft']) == ['90']
    assert feedback['reason'].strip().startswith('REJECT') and '80' in rates(feedback['reason'])
    assert final['status'] == 'PASS' and rates(final['draft']) == ['80']
    row['corrected_rate'] = '80%'


def quick(row):
    tech = row['case'] == 'tech'
    prompt = (
        '生成2026年第二季度技术部工作汇报，包含项目进度、人员考勤、成果统计，格式为Markdown，导出为PDF'
        if tech
        else '生成2026年第一季度行政部工作汇报，重点突出行政服务满意度，格式为Markdown'
    )
    row['task'] = author.call('tasks', {'prompt': prompt}, expected=202)['id']
    task = wait(author, row)
    assert task['scenario'] == row['case'] and set(task['files']) == ({'md', 'pdf'} if tech else {'md'})
    keywords = (
        [
            '第二季度技术部',
            '4个项目',
            '已完成3个',
            '进行中1个',
            '3项成果',
            '600人日',
            '588人日',
            '98%',
            'projects.csv',
        ]
        if tech
        else ['第一季度行政部', '80%', '有效问卷10份', '满意8份', '空白问卷1份', '360件', 'surveys.csv']
    )
    for ext, url in task['files'].items():
        text = download(row, ext, author.call(url.removeprefix('/api/'), binary=True), keywords)
        assert ('行政部' if tech else '技术部') not in text
        if ext == 'md':
            assert text == task['markdown']


def mixed(row):
    sources = [
        upload(author, 'sources/import', name, raw, kind=kind, mapping=json.dumps(mapping))['id']
        for kind, name, raw, mapping in inputs('office')
    ]
    refs = [reference(author, f'回访记录{i}.txt', text) for i, text in enumerate(QUOTES)]
    scope = {
        'sources': sources,
        'references': refs,
        'department': '行政服务部',
        'period': '2026Q1',
        'title': '回访与出勤核对（模拟）',
        'prompt': '写行政服务部2026年第一季度考勤与满意度报告，联合分析并说明因果局限。将两份回访记录放在同一节，核对时限和审批状态。',
    }
    preview = author.call('author/preview', scope)
    start = dict(scope, engine='ai', consent=True, request_id=uuid4().hex, fingerprint=preview['fingerprint'])
    author.call('author/start', dict(start, consent=False), expected=422)
    row['task'] = author.call('author/start', start, expected=202)['id']
    job = wait(author, row, 'awaiting')
    assert len(job['steps']) == 1 and not job['doc_id']
    url = 'author/' + row['task']
    outline = job['steps'][0]['content']
    sections = outline['sections']
    row['combined_quotes'] = any(set(s.get('cites', [])) == {'q1', 'q2'} for s in sections)
    joint = next(s for s in sections if s['key'] == 'joint')
    joint['heading'] = '同期指标与因果边界'
    command = {'consent': True, 'revision': job['revision'], 'outline': outline}
    author.call(url + '/approve', command, expected=422)
    revision = author.call(url + '/outline', command, method='PUT')['revision']
    author.call(url + '/approve', dict(command, share_quotes=True), expected=409)
    author.call(url + '/approve', dict(command, revision=revision, share_quotes=True), expected=202)
    job = wait(author, row)
    path = 'reports/' + job['doc_id']
    doc = author.call(path)
    assert doc['status'] == 'draft' and [s['heading'] for s in sections] == [
        b['heading'] for b in doc['blocks']
    ]
    privacy(
        row,
        [PRIVATE, *sources, *(r['id'] for r in refs), '回访记录0.txt', '回访记录1.txt', 'Q1-1', '综合保障部'],
    )
    exports(
        author,
        row,
        path,
        doc,
        ['95.62%', '85%', '同期指标与因果边界', *QUOTES, '回访记录0.txt', '回访记录1.txt'],
    )
    analysis = ''.join(b['text'] for b in doc['blocks'] if b.get('cites'))
    assert row['combined_quotes'] and re.search('拟|草案|尚未|未通过|待批', analysis)


def revision(doc, **changes):
    return {k: doc[k] for k in ('version', 'title', 'status', 'blocks')} | changes


def cycle():
    kind, name, raw, mapping = next(inputs('operations'))
    settings = {'name': '模拟窗口台账', 'kind': kind, 'mapping': mapping}
    feed = upload(author, 'feeds/upload', name, raw, settings=json.dumps(settings))
    plan = author.call(
        'schedules',
        {
            'name': '窗口服务月报（模拟）',
            'period': '2026-04',
            'department': '市民服务中心',
            'feeds': [feed['id']],
            'hour': 9,
            'active': False,
            'targets': {'services': 350},
            'threshold': 20,
        },
    )
    url = 'schedules/' + plan['id'] + '/run'
    payload = {'period': '2026-04', 'version': 1}
    did = author.call(url, payload)['doc']
    assert author.call(url, payload)['doc'] == did
    path = 'reports/' + did
    reviewer.call(path, expected=404)
    ref = reference(author, '核对备忘.txt', CONTEXT)
    design = {'edition': 'operations', 'views': {'services': {'chart': 'history', 'context': ref}}}
    doc = author.call(path)
    doc = author.call(path, revision(doc, layout=design), method='PUT')
    series = doc['exhibits']['services']['series']['history']
    assert [n for _, n in series['points']] == [295, 358, 342, 320, 400, 280] and series['target'] == 350
    return path, [
        PRIVATE,
        CONTEXT,
        ref['id'],
        feed['id'],
        name,
        '核对备忘.txt',
        '现场受理',
        '指纹',
        doc['evidence']['services']['id'],
    ]


def rewrite(row, path, blocked):
    selection = row['case'] == 'selection'
    sentence = '请核对台账。'
    table = '| 岗位 | 交付物 |\n| --- | --- |\n| 统计岗 | 差异清单 |'
    doc = author.call(path)
    block = next(b for b in doc['blocks'] if b['key'] == 'services')
    if selection:
        block['text'] = '🔎 ' + sentence + '\n\n复核要求：' + sentence + '\n\n' + (block['text'] or table)
    else:
        block['text'] = '本月办理280次，上月办理400次，环比下降30%。' + sentence + '\n\n' + table
    original = block['text']
    doc = author.call(path, revision(doc), method='PUT')
    body = {
        'version': doc['version'],
        'key': 'services',
        'consent': True,
        'instruction': '改为简明的复核建议，明确统计岗需要核对日结单。不推断原因。',
    }
    if selection:
        offset = original.index(sentence, original.index(sentence) + len(sentence))
        body['selection'] = {'start': offset, 'quote': sentence}
        author.call(
            path + '/assist', dict(body, selection={'start': offset + 1, 'quote': sentence}), expected=409
        )
    else:
        body['instruction'] += '必须保留原文所有数值和手写表格。'
    author.call(path + '/assist', dict(body, consent=False), expected=422)
    row['task'] = author.call(path + '/assist', body, expected=202)['id']
    task = wait(author, row)
    assert task['base'] == doc['version'] and author.call(path)['blocks'] == doc['blocks']
    privacy(row, blocked + (['🔎', '差异清单'] if selection else []))
    proposal = task['markdown']
    if selection:
        assert task['selection'] == body['selection'] and sentence != proposal
        changed = original[:offset] + proposal + original[offset + len(sentence) :]
        assert changed.startswith('🔎 ' + sentence)
    else:
        changed = proposal
        assert all(x in changed for x in ('280', '400', '30%'))
    prose = ''.join(line for line in proposal.splitlines() if '|' not in line)
    assert '统计岗' in prose and '日结单' in prose
    next(b for b in doc['blocks'] if b['key'] == 'services')['text'] = changed
    saved = author.call(path, revision(doc), method='PUT')
    author.call(path, revision(doc), method='PUT', expected=409)
    author.call(path + '/assist', body, expected=409)
    assert saved['exhibits'] == doc['exhibits'] and saved['layout'] == doc['layout']
    return saved


def approve(row, path, doc):
    author.call(path + '/submit', {'version': doc['version'], 'reviewer': reviewer_id})
    sent = reviewer.call(path)
    assert sent['status'] == 'review' and sent['markdown'] == doc['markdown']
    reviewer.call(path + '/decision', {'version': sent['version'], 'action': 'approve'})
    final = reviewer.call(path)
    assert final['status'] == 'final' and final['markdown'] == sent['markdown']
    row['approved_version'] = final['version']
    return final


def main(cases):
    global author, reviewer, reviewer_id
    if (
        not __debug__
        or os.getuid() != 1000
        or os.getenv('OFFICE_MODE') != 'team'
        or os.getenv('OFFICE_SMOKE') != 'disposable'
    ):
        raise SystemExit('Requires an isolated test container with assertions enabled')
    config = json.loads((ROOT / 'openclaw.json').read_text())['models']['providers']['office']
    assert (
        config['baseUrl']
        == {'DeepSeek-Flash': 'https://api.minimax.cn/v1', 'offline-fixture': 'http://127.0.0.1:19231/v1'}[
            MODEL
        ]
    )
    assert config['models'][0]['id'] == MODEL and not any(OUT.iterdir())
    if MODEL == 'DeepSeek-Flash':
        assert config['models'][0]['compat']['supportsUsageInStreaming'] is True
    author, reviewer = User(), User()
    for _ in range(100):
        try:
            session = author.call('session')
            break
        except OSError:
            time.sleep(0.1)
    else:
        raise RuntimeError('No service')
    assert session['setup'] and session['team']
    author.join('writer')
    reviewer_id = reviewer.join('reviewer', author.call('invites', {})['code'])
    path = None
    failed = False
    for case in cases:
        print('Starting', case, MODEL, flush=True)
        row = {'case': case, 'model': MODEL, 'started': now()}
        before, start = usage(), time.monotonic()
        try:
            if case == 'probe':
                run_probe(row)
            elif case in ('tech', 'admin'):
                quick(row)
            elif case == 'mixed':
                mixed(row)
            else:
                if not path:
                    path, blocked = cycle()
                doc = rewrite(row, path, blocked)
                if case == 'selection' or 'selection' not in cases:
                    doc = approve(row, path, doc)
                keywords = ['280', '400', '30%', '350', '差异清单', CONTEXT, '日结单']
                if case == 'selection':
                    keywords.append('🔎')
                exports(author, row, path, doc, keywords)
            row['checks_passed'] = True
        except (
            AssertionError,
            KeyError,
            ValueError,
            TypeError,
            RuntimeError,
            OSError,
            sqlite3.Error,
            StopIteration,
        ) as exc:
            row['error'] = type(exc).__name__
            row['location'] = [f'{f.name}:{f.lineno}' for f in traceback.extract_tb(exc.__traceback__)[-5:]]
            if hasattr(exc, 'code'):
                row['http'] = exc.code
            if hasattr(exc, 'category'):
                row['category'] = exc.category
        row.update(finished=now(), seconds=round(time.monotonic() - start, 3))
        try:
            row['observed'] = dict(usage() - before)
            if row.get('task'):
                trace_case(row)
        except (
            AssertionError,
            KeyError,
            ValueError,
            TypeError,
            RuntimeError,
            OSError,
            sqlite3.Error,
            StopIteration,
        ) as exc:
            row['evidence_error'] = type(exc).__name__
            row['evidence_line'] = traceback.extract_tb(exc.__traceback__)[-1].lineno
            if row.get('task'):
                try:
                    row['diagnostic'] = tool_shapes(ROOT, row['task'])
                except (ValueError, TypeError, KeyError, OSError, sqlite3.Error):
                    row['diagnostic_unavailable'] = True
        passed = bool(
            row.get('checks_passed')
            and row.get('tools_matched')
            and row.get('observed', {}).get('assistant_events')
        )
        row['passed'] = passed
        save(case + '.json', row)
        print(
            'PASS' if passed else 'FAIL',
            case,
            {
                k: v
                for k, v in row.items()
                if k not in ('events', 'tools', 'task', 'diagnostic', 'rejections')
            },
            flush=True,
        )
        failed |= not passed
        if any(
            k in row.get('observed', {})
            for k in ('provider_error_401', 'provider_error_403', 'provider_error_429')
        ):
            break
        if row.get('error') == 'TimeoutError' or (case == 'probe' and not passed):
            break
    return int(failed)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cases', nargs='*')
    requested = parser.parse_args().cases or list(CASES)
    if any(case not in CASES for case in requested) or len(set(requested)) != len(requested):
        parser.error('Choose each case once from ' + ', '.join(CASES))
    raise SystemExit(main([case for case in CASES if case in requested]))
