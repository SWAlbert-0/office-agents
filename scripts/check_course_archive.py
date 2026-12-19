"""Read-only verification for the local course review archive. No model, browser or service calls."""

import argparse
import hashlib
import io
import json
import re
import sys
from datetime import datetime
from itertools import pairwise
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

from docx import Document
from PIL import Image
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from office_tools import check, collect
from scripts.check_ollama_course import PROMPTS


def digest(data):
    return hashlib.sha256(data).hexdigest()


def load(path):
    return json.loads(path.read_bytes())


def sampling(path):
    rows = [json.loads(line) for line in path.read_bytes().splitlines()]
    assert rows[0]['seconds'] == 0 and rows[-1]['seconds'] >= 1800 and len(rows) >= 60
    assert all(row['api'] == row['gateway'] == 200 for row in rows)
    for a, b in pairwise(rows):
        assert 0 < b['seconds'] - a['seconds'] <= 45
        assert datetime.fromisoformat(a['utc']) < datetime.fromisoformat(b['utc'])
    print('PASS sampling', path.name, len(rows), rows[-1]['seconds'])


def scene(folder, key):
    row, info = load(folder / 'evidence.json'), load(folder / 'summary.json')
    assert row['case'] == info['scene'] == key and row['status'] == 'completed' and row['verified']
    assert info['success'] and info['confirmed'] and info['submissions'] == 1 and not info['pageErrors']
    assert not info['blocked'] and info['prompt'] == PROMPTS[key]
    assert digest(info['prompt'].encode()) == row['request_sha256']
    assert row['observed']['assistant_events'] and not row['observed'].get('unverified')
    assert row['passed'] and info['provider'] == 'ollama'
    received = [e for e in row['events'] if e.get('kind') == 'received']
    assert len(received) in (5, 7) and len(received) == info['received']
    roles = ['manager', 'planner', 'data', 'writer', 'checker']
    if len(received) == 7:
        roles += ['writer', 'checker']
    roles += ['manager']
    for i, event in enumerate(received, 1):
        assert i == event['step'] and event['agent'] == roles[i]

        def same(e, seq=i, attempt=event['attempt']):
            return (e.get('step'), e.get('attempt')) == (seq, attempt)

        (sent,) = [e for e in row['events'] if same(e) and e['kind'] == 'sent']
        (native,) = [e for e in row['native'] if same(e)]
        assert sent['agent'] == native['sender'] == roles[i - 1]
        assert sent['target'] == native['target'] == native['reader'] == roles[i]
        assert native['sent'] <= native['read']
        if roles[i] in ('checker', 'data'):
            (tool,) = [t for t in row['business'] if same(t)]
            assert tool['role'] == roles[i] and tool['status'] == 'ok'
            assert tool['tool'] == ('office_verify' if roles[i] == 'checker' else 'office_calculate')
    assert set(row['files']) == ({'md', 'pdf'} if key == 'tech' else {'md'})
    for ext, expected in row['files'].items():
        assert digest((folder / ('report.' + ext)).read_bytes()) == expected
    assert not check(key, collect(key), (folder / 'report.md').read_text(encoding='utf8'))
    print('PASS', key, len(received), 'native handoffs, tool calls and downloads')


def verify(folder, archive=None):
    if not __debug__:
        raise RuntimeError('Assertions required')
    folder = folder.resolve(strict=True)
    files = {p.relative_to(folder).as_posix(): p for p in folder.rglob('*') if p.is_file()}
    assert all(p.resolve().is_relative_to(folder) for p in files.values())
    lines = files['SHA256.txt'].read_text(encoding='utf8').splitlines()
    expected = {s[66:]: s[:64] for s in lines}
    assert set(expected) == files.keys() - {'SHA256.txt'} and len(lines) == len(expected)
    for name, value in expected.items():
        p = files[name]
        data = p.read_bytes()
        assert digest(data) == value, name
        if name.startswith('源码/'):
            continue
        if p.suffix == '.png':
            with Image.open(io.BytesIO(data)) as im:
                im.verify()
        if p.suffix == '.pdf':
            text = ''.join(page.extract_text() for page in PdfReader(io.BytesIO(data)).pages)
            assert re.search('[一-龥]', text) and '[U+' not in text and '\x00' not in text, name
        if p.suffix == '.docx':
            with ZipFile(io.BytesIO(data)) as package:
                assert package.testzip() is None
            doc = Document(io.BytesIO(data))
            paragraphs = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
            assert paragraphs, name
            if name.startswith('编辑建议/'):
                # The two course briefs contain prose and lists. Check against their companion text.
                lines = p.with_suffix('.md').read_text(encoding='utf8').splitlines()
                assert paragraphs == [re.sub(r'^(?:##?|-) ', '', line) for line in lines if line.strip()], name
            else:
                assert len(doc.tables) >= 2, name
        if p.suffix in ('.json', '.jsonl', '.md', '.txt'):
            text = data.decode('utf-8-sig')
            assert not re.search(
                r'(?i)sk-[\w-]{16,}|bearer\s+\S+|LOCAL_ONLY_|UNSELECTED_EXCERPT|[A-Z]:[\\/]Users[\\/]|"(?:sessionkey|receipt|password|cookie|authorization|csrf)"\s*:',
                text,
            ), name
            if p.suffix == '.json':
                json.loads(text)
            if p.suffix == '.jsonl':
                for line in text.splitlines():
                    json.loads(line)
            if p.suffix == '.md':
                for target in re.findall(r'\]\(([^)]+)\)', text):
                    if not target.startswith(('http://', 'https://', '#')):
                        dest = (p.parent / target.split('#')[0]).resolve()
                        assert dest.is_relative_to(folder) and dest.exists(), (name, target)
    meta = load(folder / '版本.json')
    assert re.fullmatch('[0-9a-f]{40}', meta['commit'])
    sources = {k[3:]: v for k, v in expected.items() if k.startswith('源码/')}
    assert sources == meta['source_sha256'] and 'uv.lock' in sources
    audit = load(folder / '报告/校验记录.json')
    assert audit['analysis_han'] >= 2000 and meta['commit'].startswith(audit['commit'])
    for key, value in audit['sha256'].items():
        assert expected['报告/' + key] == value
    for key in PROMPTS:
        scene(folder / '演示' / key, key)
    assert (folder / '演示/course.mp4').read_bytes()[4:8] == b'ftyp'
    for path in meta['sampling']:
        assert path in expected
        sampling(files[path])
    assert meta['sampling']
    if archive:
        with ZipFile(archive) as z:
            assert z.testzip() is None and len(z.namelist()) == len(files) and set(z.namelist()) == set(files)
            for name, p in files.items():
                assert not PurePosixPath(name).is_absolute() and '..' not in PurePosixPath(name).parts
                assert z.read(name) == p.read_bytes(), name
    print('PASS', meta['commit'][:10], len(sources), 'source files,', len(files), 'files')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('archive', nargs='?', type=Path)
    args = parser.parse_args()
    verify(args.folder, args.archive)
