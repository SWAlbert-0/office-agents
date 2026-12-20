"""Read-only verification of the local ninth-round evidence. No gateway or provider calls."""

import csv
import hashlib
import json
import re
import sys
from datetime import datetime
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from docx import Document
from PIL import Image
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from office_flow.gateway import HandoffError, unpack_reply
from office_tools import check, collect
from scripts.check_flash_review import requests

def existing_output_dir(name):
    for candidate in (ROOT / 'outputs' / name, ROOT / 'outputs' / 'archive' / name):
        if candidate.is_dir():
            return candidate
    return ROOT / 'outputs' / 'archive' / name


BUNDLE = existing_output_dir('报告工作台第九轮')
LIVE = existing_output_dir('DeepSeek真实模型补测')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_files(root):
    manifest = root / 'SHA256.txt'
    entries = [line.split('  ', 1) for line in manifest.read_text(encoding='utf8').splitlines()]
    files = {p.relative_to(root).as_posix(): p for p in root.rglob('*') if p.is_file() and p != manifest}
    assert len(files) == len(entries) and set(files) == {key for _, key in entries}
    for expected, key in entries:
        file = files[key]
        assert file.resolve().is_relative_to(root.resolve()) and digest(file) == expected, key
        if file.suffix == '.png':
            with Image.open(file) as image:
                image.verify()
        elif file.suffix == '.json':
            json.loads(file.read_text(encoding='utf8'))
        elif file.suffix == '.md':
            for target in re.findall(r'\]\(([^)]+)\)', file.read_text(encoding='utf8')):
                if not target.startswith(('http://', 'https://', '#')):
                    assert (file.parent / target.split('#')[0]).exists(), target
    print(f'PASS {root.name}: {len(entries)} hashes')


def replay():
    old = LIVE / '复测'
    comments = json.loads((old / '复核/mixed-comments.json').read_text(encoding='utf8'))['comments']
    assert len(comments) == 2
    for record in comments:
        raw = json.dumps({'receipt': 'local', 'result': record['comment']})
        try:
            unpack_reply(raw, 'local', structured='verdict')
        except HandoffError as exc:
            assert exc.category == 'verdict'
        else:
            raise AssertionError('Unstructured review accepted')
    issues = check('tech', collect('tech'), (old / '下载/tech.md').read_text(encoding='utf8'))
    assert all(any(key in issue for issue in issues) for key in ('章节', '趋势', '验收'))
    decisions = []
    for sample, payload in requests('current'):
        content = json.loads(payload)['messages'][0]['content']
        draft = json.loads(content.rsplit('\n', 1)[-1])['draft']
        issues = check(sample['case'], collect(sample['case']), draft)
        assert bool(issues) == (sample['expected'] == 'REJECT'), sample['index']
        decisions.append(bool(issues))
    assert len(decisions) == 18 and sum(decisions) == 12
    print('PASS local replay only: two invalid verdicts, three quarterly issues, 18 samples')


def verify_offline():
    rows = json.loads((BUNDLE / '核验/断网工具收发.json').read_text(encoding='utf8'))
    assert [r['case'] for r in rows] == ['probe', 'tech', 'mixed', 'selection']
    for row in rows:
        roles = ['manager', 'planner', 'data', 'writer', 'checker']
        if row['case'] == 'probe':
            roles.extend(['writer', 'checker'])
        roles.append('manager')
        assert row['model'] == 'offline-fixture' and row['passed'] and not row['unconfirmed']
        assert row['receipts'] == row['matched_receipts'] == len(row['tools']) == len(roles) - 1
        for step, tool in enumerate(row['tools'], 1):
            assert tool['step'] == step and tool['sender'] == roles[step - 1]
            assert tool['reader'] == tool['target'] == roles[step]
            assert datetime.fromisoformat(tool['sent']) <= datetime.fromisoformat(tool['read'])
    print('PASS offline-fixture: 22 ordered send/read pairs')


def verify_report():
    report = BUNDLE / '月报/四月窗口运营月报-模拟-v3'
    ledger = BUNDLE / '台账/办理台账-四月-模拟.csv'
    with ledger.open(encoding='utf-8-sig', newline='') as file:
        totals = {}
        for row in csv.DictReader(file):
            assert row['部门'] == '运营中心'
            month = row['日期'][:7]
            totals[month] = totals.get(month, 0) + int(row['办理量'])
    months = sorted(totals)[-6:]
    assert [totals[m] for m in months] == [295, 358, 342, 320, 400, 280]
    assert totals['2025-04'] == 300
    word = Document(report.with_suffix('.docx'))
    assert len(word.tables) == len(word.inline_shapes) == 1
    assert [cell.text for cell in word.tables[0].rows[0].cells][1:] == months
    assert [int(cell.text) for cell in word.tables[0].rows[-1].cells[1:]] == [totals[m] for m in months]
    with ZipFile(report.with_suffix('.docx')) as archive:
        assert archive.testzip() is None
        pictures = [p for p in archive.namelist() if p.startswith('word/media/')]
        assert len(pictures) == 1
        chart = Image.open(BytesIO(archive.read(pictures[0]))).convert('RGB')
    pdf = PdfReader(report.with_suffix('.pdf'))
    assert len(pdf.pages) == 4 and [pdf.get_destination_page_number(d) + 1 for d in pdf.outline] == [3, 4, 4]
    assert len(pdf.pages[1]['/Annots']) == 3
    for link, page in zip(pdf.pages[1]['/Annots'], (3, 4, 4), strict=True):
        assert link.get_object()['/Dest'][0] == pdf.pages[page - 1].indirect_reference
    picture = pdf.pages[2].images[0].image.convert('RGB')
    assert chart.size == picture.size == (1560, 550) and chart.tobytes() == picture.tobytes()
    for material in (
        report.with_suffix('.md').read_text(encoding='utf8'),
        '\n'.join(p.text for p in word.paragraphs),
        '\n'.join(p.extract_text() for p in pdf.pages),
    ):
        text = ''.join(material.split())
        for key in (
            '280次',
            '环比下降30%',
            '同比下降6.67%',
            '目标350次',
            '完成度80%',
            '快照v2',
            digest(ledger)[:10],
        ):
            assert key in text, key
        for forbidden in (
            '\x00',
            '三月独有摘要',
            '内部意见',
            '核查转办记录',
            '请核对办理量、目标缺口和延时服务排班',
        ):
            assert forbidden not in text
    for name in ('普通版符号', '专业版选区-断网'):
        doc = PdfReader(BUNDLE / f'符号/{name}.pdf')
        text = ''.join(''.join(p.extract_text().split()) for p in doc.pages)
        assert '🔎请核对台账。' in text and '\x00' not in text
        if name == '普通版符号':
            assert all(symbol in text for symbol in '🔍🔎✓✔✅✗✘❌⚠') and '[U+1F684]' in text
    print('PASS monthly ledger, exports, native table, chart pixels, PDF navigation and symbols')


if __name__ == '__main__':
    if not __debug__ or Path.cwd() != ROOT:
        raise SystemExit('Run in the project root without -O')
    verify_files(BUNDLE)
    verify_offline()
    verify_report()
    if LIVE.is_dir():
        verify_files(LIVE)
        replay()
    else:
        print('SKIP historical replay: original local archive unavailable')
