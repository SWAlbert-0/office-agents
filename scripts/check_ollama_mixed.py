"""Disposable full mixed workload, started only by node scripts/p0.mjs --ollama --mixed."""

import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic

from fastapi.testclient import TestClient

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
from scripts.check_ollama_probe import check_root, usage
from scripts.trace import business_events, collect_events


def audit(client, root, tid, row, quotes):
    job = client.get('/api/author/' + tid).json()
    row.update(status=job['status'], stage=job['stage'])
    row['steps'] = [
        {
            'stage': s['stage'],
            'round': s['round'],
            'ms': s['elapsed_ms'],
            'passed': s['content'].get('passed'),
            'rubric': s['content'].get('rubric'),
            'local_check': bool(s['content'].get('local_check')),
        }
        for s in job['steps']
    ]
    events = row['events'] = [
        {
            'agent': e['agent'],
            'time': e['time'],
            **{
                k: v
                for k, v in e['details'].items()
                if k in ('kind', 'step', 'attempt', 'target', 'tool', 'status', 'category')
            },
        }
        for e in client.get('/api/tasks/' + tid).json()['events']
        if 'step' in e.get('details', {})
    ]
    received = [e for e in events if e['kind'] == 'received']
    row['receipts'] = len(received)
    row['unconfirmed'] = sum(e['kind'] == 'unconfirmed' for e in events)
    native = row['native'] = collect_events(root, tid)
    tools = row['business_tools'] = business_events(root, tid, events)
    files = list(root.glob('*/inbox/' + tid + '-*.json'))
    row['checked_inboxes'] = len(files)
    for file in files:
        payload = json.loads(file.read_bytes())['data']
        text = json.dumps(payload, ensure_ascii=False)
        role = file.parent.parent.name
        assert not any(
            word in text for word in ['UNSELECTED_EXCERPT', '回访记录0.txt', '回访记录1.txt', '综合保障部']
        )
        assert all((q in text) == (role != 'planner') for q in quotes)
    for e in received:
        key = (e['step'], e['attempt'])
        (sent,) = [s for s in events if s['kind'] == 'sent' and (s['step'], s['attempt']) == key]
        (pair,) = [n for n in native if (n['step'], n['attempt']) == key]
        assert (
            pair['sender'] == sent['agent']
            and sent['target'] == pair['target'] == pair['reader'] == e['agent']
        )
        assert pair['sent'] <= pair['read']
        if e['agent'] in ('data', 'checker'):
            assert any((v['step'], v['attempt'], v['role']) == (*key, e['agent']) for v in tools)
    row['matched_receipts'] = len(received)
    if row['checks_passed']:
        assert {e['agent'] for e in received} == {'planner', 'data', 'writer', 'checker', 'manager'}
        assert [(e['step'], e['agent']) for e in received] == [
            (i, s['stage']) for i, s in enumerate(row['steps'], 1) if not s['local_check']
        ]
        assert row['observed'].get('assistant_events') and not row['observed'].get('unverified')
        row['passed'] = True


def main():
    if not __debug__ or os.environ.get('OFFICE_RELAY_STYLE') != 'compact' or os.environ.get('OFFICE_API_KEY'):
        raise SystemExit('Requires a fresh Ollama-only gateway and assertions')
    root = check_root()
    out = root / 'mixed'
    out.mkdir()
    os.environ.update(OFFICE_API_DIR=str(root / 'mixed-api'), OFFICE_MODE='personal')
    from office_api.main import app
    from scripts.check_review import QUOTES, run

    row = {
        'case': 'mixed',
        'model': 'ollama/qwen3.5:4b',
        'started': datetime.now(UTC).isoformat(),
        'checks_passed': False,
        'passed': False,
    }
    jobs = []
    start = monotonic()
    with TestClient(app) as client:
        assert client.get('/api/tasks').json() == [] and not usage(root).get('assistant_events')
        try:
            run(client, out, local_model=True, started=jobs.append)
            row['checks_passed'] = True
        except Exception as exc:  # noqa: BLE001 - only the exception type is safe to export
            row['error'] = type(exc).__name__
        row.update(seconds=round(monotonic() - start, 3), observed=usage(root))
        if jobs:
            try:
                audit(client, root, jobs[0], row, QUOTES)
            except Exception as exc:  # noqa: BLE001 - do not log private packets
                row['evidence_error'] = type(exc).__name__
    with (out / 'result.json').open('x', encoding='utf8') as f:
        json.dump(row, f, ensure_ascii=False, indent=2)
    print({k: v for k, v in row.items() if k not in ('steps', 'events', 'native', 'business_tools')})
    print(
        'Unconfirmed',
        [(e['target'], e.get('category')) for e in row.get('events', []) if e['kind'] == 'unconfirmed'],
    )
    return int(not row['passed'])


if __name__ == '__main__':
    sys.exit(main())
