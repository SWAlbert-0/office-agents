"""Verify the local Flash follow-up and Word proofs, without credentials or a gateway."""

import json
import re
import sys
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

from docx import Document
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from office_api.examples import tables
from office_flow.author import audit
from scripts.check_routine_archive import BUNDLE, digest, verify_files

def existing_output_dir(name):
    for candidate in (ROOT / 'outputs' / name, ROOT / 'outputs' / 'archive' / name):
        if candidate.is_dir():
            return candidate
    return ROOT / 'outputs' / 'archive' / name


FOLDER = existing_output_dir('第九轮专项复测')
WORD = FOLDER / 'Word分页'
ONLINE = FOLDER / '在线复测'
REVISED = FOLDER / '校订稿'
W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'


def compact(text):
    return ''.join(text.split())


def verify_run(case, roles):
    run = json.loads((ONLINE / f'{case}.json').read_text(encoding='utf8'))
    assert run['case'] == case and run['model'] == 'DeepSeek-Flash' and 'task' not in run
    assert run['status'] == 'completed' and run['checks_passed']
    elapsed = datetime.fromisoformat(run['finished']) - datetime.fromisoformat(run['started'])
    assert abs(elapsed.total_seconds() - run['seconds']) < 1
    counts = run['observed']
    assert counts['usage_events'] == counts['assistant_events'] > 0
    assert (
        sum(counts.get(k, 0) for k in ('input', 'output', 'cacheRead', 'cacheWrite')) == counts['totalTokens']
    )
    events = run['events']
    sent = {(e['step'], e['attempt']): e for e in events if e['kind'] == 'sent'}
    receipts = [e for e in events if e['kind'] == 'received']
    retries = [(e['step'], e['attempt'], e['category']) for e in events if e['kind'] == 'unconfirmed']
    assert [e['step'] for e in receipts] == list(range(1, len(roles)))
    assert [e['agent'] for e in receipts] == roles[1:]
    assert len(sent) == len(receipts) + len(retries) == len(run['tools'])
    assert run['receipts'] == len(receipts) and run['unconfirmed'] == len(retries)
    tools = {(t['step'], t['attempt']): t for t in run['tools']}
    assert tools.keys() == sent.keys()
    missing = []
    for key, event in sent.items():
        tool = tools[key]
        step = key[0]
        assert event['agent'] == roles[step - 1] and event['target'] == tool['reader'] == roles[step]
        if 'sender' not in tool:
            missing.append(key)
            continue
        assert (tool['sender'], tool['target']) == (event['agent'], event['target'])
        assert datetime.fromisoformat(tool['sent']) <= datetime.fromisoformat(tool['read'])
    assert run['matched_receipts'] == sum(
        (e['step'], e['attempt']) in tools and (e['step'], e['attempt']) not in missing for e in receipts
    )
    if case == 'probe':
        assert run['passed'] is False and run['corrected_rate'] == '80%' and not retries
        assert missing == [(4, 1)] and run['evidence_gaps'] == [
            {'step': 4, 'attempt': 1, 'cause': 'missing_native_send'}
        ]
        assert any(
            t['step'] == 4 and t['role'] == 'writer' and t['call'] == 'other' for t in run['diagnostic']
        )
    else:
        assert run['passed'] and run['tools_matched'] and not missing and not run['evidence_gaps']
        assert run['combined_quotes'] and run['checked_inboxes'] == 10
        assert retries == [(2, 1, 'schema'), (3, 1, 'envelope')]
        assert [s['stage'] for s in run['steps'] if not s['local_check']] == roles[1:]
        assert [s['round'] for s in run['steps']] == [1] * 5 + [2] * 3 and len(run['rejections']) == 1
    print(
        'Checked',
        case,
        'strict pass',
        run['passed'],
        'native pairs',
        run['matched_receipts'],
        '/',
        len(receipts),
    )
    return counts['totalTokens']


def check_word():
    original = BUNDLE / '月报/四月窗口运营月报-模拟-v3.docx'
    current = WORD / '四月窗口运营月报-模拟-v3.docx'
    with ZipFile(original) as before, ZipFile(current) as after:
        assert set(before.namelist()) == set(after.namelist())
        assert [k for k in before.namelist() if before.read(k) != after.read(k)] == ['word/document.xml']
        docs = []
        for package in (before, after):
            root = ElementTree.fromstring(package.read('word/document.xml'))
            for props in root.iter(W + 'pPr'):
                for child in list(props):
                    if child.tag in (W + 'keepNext', W + 'keepLines'):
                        props.remove(child)
            docs.append(ElementTree.tostring(root))
        assert docs[0] == docs[1]
    for label, starts in [('修复前', [3, 3, 4]), ('修复后', [3, 4, 4])]:
        pdf = PdfReader(WORD / f'{label}-Word校样.pdf')
        headings = [d for d in pdf.outline if not isinstance(d, list)]
        assert len(pdf.pages) == 4 and [pdf.get_destination_page_number(d) + 1 for d in headings] == starts
        toc = pdf.pages[1]
        assert [int(p) for p in re.findall(r'\.+\s*(\d+)\s*$', toc.extract_text(), re.MULTILINE)] == starts
        links = toc['/Annots']
        assert len(links) == 6
        for i, link in enumerate(links):
            assert link.get_object()['/Dest'][0] == pdf.pages[starts[i // 2] - 1].indirect_reference
        body, end = (compact(p.extract_text()) for p in pdf.pages[2:])
        assert '280次' in body and '快照v2' in end and '请值班组每周五' in end
        for term in ('跟进事项', '本期关注', '达到20%预警线'):
            assert (term in body) == (starts[1] == 3) and (term in end) == (starts[1] == 4)
    print('PASS Word 16.0 proofs, headings, links and unchanged report content')


def check_report():
    data = {kind: [r for r in rows if r[0] == '行政服务部'] for kind, _, rows in tables('office')}
    months = [r[1] for r in data['attendance']]
    scores = [[r[-1] for r in data['surveys'] if r[1] == month and r[-1] != ''] for month in months]
    summary = [(len(group), sum(s >= 4 for s in group)) for group in scores]
    assert summary == [(12, 11), (12, 11), (16, 12)] and len(data['surveys']) == 42
    assert [(r[2], r[3]) for r in data['attendance']] == [(180, 175), (142, 130), (180, 175)]
    expected, attended = (sum(r[i] for r in data['attendance']) for i in (2, 3))
    valid, positive = map(sum, zip(*summary, strict=True))
    assert (expected, attended, valid, positive) == (502, 480, 40, 34)
    facts = {
        'surveys': {'metrics': [{'label': '有效问卷', 'value': valid}, {'label': '满意', 'value': positive}]}
    }
    quotes = {
        'q1': '现行制度规定低分回访时限为5个工作日。',
        'q2': '回访时限拟缩短至3个工作日，草案尚未通过审批。',
    }
    for folder, stem in [(ONLINE, '混合建报原稿'), (REVISED, '一季度行政简报-模拟')]:
        md = (folder / (stem + '.md')).read_text(encoding='utf8')
        doc = Document(folder / (stem + '.docx'))
        pdf = PdfReader(folder / (stem + '.pdf'))
        assert len(doc.tables) == len(pdf.pages) == 2
        for table, pairs in zip(doc.tables, [[r[2:] for r in data['attendance']], summary], strict=True):
            for row, month, (denom, count) in zip(table.rows[1:], months, pairs, strict=True):
                assert [c.text for c in row.cells] == [
                    month,
                    str(denom),
                    str(count),
                    f'{count / denom * 100:.2f}'.rstrip('0').rstrip('.'),
                ]
        texts = [md, ''.join(p.text for p in doc.paragraphs), ''.join(p.extract_text() for p in pdf.pages)]
        for text in texts:
            for phrase in (
                '95.62%',
                '85%',
                '502人日',
                '480人日',
                '40份有效问卷',
                '34份满意',
                *quotes.values(),
                '3dfcb07df0',
                '56ec7e6a75',
            ):
                assert phrase in compact(text), phrase
        blocks = []
        for i, chunk in enumerate(md.split('\n## ')[1:-2]):
            heading, text = chunk.split('\n', 1)
            blocks.append(
                {
                    'heading': heading,
                    'key': str(i),
                    'text': text.split('〔引1〕')[0],
                    'cites': list(quotes) if '审批状态' in heading else [],
                }
            )
        issues = audit(blocks, facts, quotes)
        if folder == ONLINE:
            assert len(issues) == 2 and '分项' in issues[0] and '是否已送审' in issues[1]
            old = compact(texts[2])
            repaired = PdfReader(folder / '原稿仅修复圆点.pdf')
            new = compact(''.join(p.extract_text() for p in repaired.pages))
            assert old.count('[U+2022]') == new.count('•') == 3 and old.replace('[U+2022]', '•') == new
        else:
            assert not issues and '校订稿' in md and '16.67个百分点' in compact(md)
            for proof in [pdf, PdfReader(folder / '行政简报-Word校样.pdf')]:
                assert len(proof.pages) == 2
                assert [
                    proof.get_destination_page_number(d) + 1 for d in proof.outline if not isinstance(d, list)
                ] == [1, 1, 1, 2, 2, 2, 2]
    print('PASS monthly totals, native tables, excerpts, glyph repair and local review of both drafts')


def main():
    verify_files(FOLDER)
    baseline = BUNDLE / '核验/源码指纹.json'
    versions = json.loads((FOLDER / '核验/版本.json').read_text(encoding='utf8'))
    assert versions['baseline_manifest'] == digest(baseline)
    for file in FOLDER.rglob('*.docx'):
        with ZipFile(file) as package:
            assert package.testzip() is None
    first = ['manager', 'planner', 'data', 'writer', 'checker']
    probe = verify_run('probe', [*first, 'writer', 'checker', 'manager'])
    mixed = verify_run('mixed', [*first, 'manager', 'writer', 'checker', 'manager'])
    assert probe + mixed == 396405
    check_word()
    check_report()


if __name__ == '__main__':
    main()
