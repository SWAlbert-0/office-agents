"""Recheck the selected, redacted tenth-round evidence. No service or model calls."""

import json
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from zipfile import ZipFile

from docx import Document
from pypdf import PdfReader

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
from office_tools import check, collect
from scripts.check_routine_archive import verify_files

def existing_output_dir(name):
    for candidate in (PROJECT / 'outputs' / name, PROJECT / 'outputs' / 'archive' / name):
        if candidate.is_dir():
            return candidate
    return PROJECT / 'outputs' / 'archive' / name


BUNDLE = existing_output_dir('报告工作台第十轮')
CASES = {'probe', 'tech', 'admin', 'mixed', 'section', 'selection'}


def read(path):
    raw = path.read_text(encoding='utf8')
    if re.search(
        r'(?i)sk-[\w-]{16,}|bearer\s+\S+|LOCAL_ONLY_|"(?:sessionkey|receipt|password|cookie|authorization|csrf)"\s*:',
        raw,
    ):
        raise ValueError('Sensitive field in evidence')
    return json.loads(raw)


def verify_run(row):
    assert 'task' not in row
    if 'receipts' not in row:
        assert not row['passed']
        return
    events = row['events']
    received = [e for e in events if e['kind'] == 'received']
    sent = {(e['step'], e['attempt']): e for e in events if e['kind'] == 'sent'}
    native = {(e['step'], e['attempt']): e for e in row.get('native', row.get('tools', []))}
    calls = row.get('business_tools', row.get('independent_native_extraction', []))
    for c in calls:
        pair = native[c['step'], c['attempt']]
        assert pair['reader'] == pair['target'] == c['role']
        assert c['tool'] == {'data': 'office_calculate', 'checker': 'office_verify'}[c['role']]
        assert c['status'] in ('ok', 'mismatch') and c['called_ms'] <= c['returned_ms']
        assert datetime.fromisoformat(pair['sent']).timestamp() * 1000 <= c['called_ms'] + 1
    matches = 0
    for e in received:
        k = e['step'], e['attempt']
        a, b = sent.get(k, {}), native.get(k, {})
        if (
            b.get('sender')
            and b['sender'] == a.get('agent')
            and b.get('reader') == e['agent'] == a.get('target') == b['target']
            and datetime.fromisoformat(b['sent']) <= datetime.fromisoformat(b['read'])
        ):
            matches += 1
        if (
            row['passed']
            and row.get('case') not in ('section', 'selection')
            and e['agent'] in ('data', 'checker')
        ):
            assert any((c['step'], c['attempt'], c['role']) == (*k, e['agent']) for c in calls)
    assert row['matched_receipts'] == matches and len(received) == row['receipts']
    if row['passed']:
        assert (
            row.get('checks_passed', row.get('business_pass')) and matches == len(received) and matches >= 5
        )
        assert not row.get('evidence_gaps')
        agents = [e['agent'] for e in received]
        if row.get('case', 'probe') == 'probe':
            assert agents == ['planner', 'data', 'writer', 'checker', 'writer', 'checker', 'manager']
            assert {(c['step'], c['status']) for c in calls} >= {(2, 'ok'), (4, 'mismatch'), (6, 'ok')}
        elif row['case'] == 'mixed':
            assert agents == [s['stage'] for s in row['steps'] if not s['local_check']]
            assert row['combined_quotes'] and row['checked_inboxes'] >= 5
        else:
            assert agents in (
                ['planner', 'data', 'writer', 'checker', 'manager'],
                ['planner', 'data', 'writer', 'checker', 'writer', 'checker', 'manager'],
            )


def verify_reports(folder):
    for path in folder.glob('*.md'):
        text = path.read_text(encoding='utf8')
        case = path.stem.rsplit('-', 1)[-1]
        if case in ('tech', 'admin'):
            assert not check(case, collect(case), text), path.name
        if case == 'mixed':
            for word in [
                '95.62%',
                '85%',
                '同期指标与因果边界',
                '现行制度规定低分回访时限为5个工作日。',
                '回访时限拟缩短至3个工作日，草案尚未通过审批。',
            ]:
                assert word in text
        if case in ('selection', 'section'):
            assert '差异清单' in text and '280' in text
        if case == 'selection':
            assert '🔎 请核对台账。' in text
        if case != 'admin':
            pdf = PdfReader(path.with_suffix('.pdf'))
            actual = ''.join(page.extract_text() for page in pdf.pages)
            assert '\x00' not in actual and '[U+' not in actual
            assert ('98%' if case == 'tech' else '85%' if case == 'mixed' else '280') in actual
        if case in ('section', 'selection', 'mixed'):
            with ZipFile(path.with_suffix('.docx')) as package:
                assert not package.testzip()
            assert len(Document(path.with_suffix('.docx')).tables) >= 2


def verify_bundle(folder):
    verify_files(folder)
    summary = read(folder / '核验/在线批次.json')
    total = 0
    for name, stats in summary.items():
        group = folder / '在线' / name
        rows = [read(p) for p in group.glob('*.json')]
        if stats['cases'] == 6:
            assert {r['case'] for r in rows} == CASES
        assert len(rows) == stats['cases'] and sum(r['passed'] for r in rows) == stats['passed']
        amounts = Counter()
        for r in rows:
            assert r['model'] == 'DeepSeek-Flash'
            observed = r['observed']
            assert sum(
                observed.get(k, 0) for k in ('input', 'output', 'cacheRead', 'cacheWrite')
            ) == observed.get('totalTokens', 0)
            amounts.update(observed)
            verify_run(r)
        assert dict(amounts) == stats['observed']
        total += amounts['totalTokens']
        print(name, 'recorded pass', stats['passed'], '/', len(rows), 'tokens', amounts['totalTokens'])
        verify_reports(group / '下载')
    for part in ['本机/纠错', '本机/季报']:
        for p in (folder / part).glob('*.json'):
            row = read(p)
            assert row['model'] == 'ollama/qwen3.5:4b'
            verify_run(row)
    verify_reports(folder / '本机/季报')
    for p in (folder / '本机/检索').glob('*.json'):
        r = read(p)
        assert r['model'] == 'bge-m3:latest' and r['candidates'] == len(r['notes_by_line'])
        for mode in ('keyword', 'hybrid'):
            assert sum(row['expected'] in row[mode]['top3'][:1] for row in r['rows']) == r[mode]['hit_at_1']
            assert (
                sum(bool(row[mode]['top3']) for row in r['rows'] if row['expected'] is None)
                == r[mode]['absent_with_hits']
            )
    print(
        'PASS archive consistency, role handoffs, tool results, selected downloads and retrieval. Cloud total',
        total,
    )


if __name__ == '__main__':
    verify_bundle(BUNDLE)
