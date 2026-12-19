"""Run in the dedicated personal demo container only, before its temporary state is removed."""

import hashlib
import json
import os
from pathlib import Path
from urllib.request import urlopen

from office_tools import check, collect

if __package__:
    from .trace import business_events, collect_events, verify
else:
    from trace import business_events, collect_events, verify


def capture():
    if not __debug__ or os.getenv('OFFICE_MODE') != 'personal' or os.getenv('OFFICE_SMOKE') != 'disposable':
        raise SystemExit('Disposable classroom container required')
    from check_flash import usage

    return inspect_runs(Path('/app/.runtime/team'), 8000, usage())


def inspect_runs(root, api_port, counts):
    if not __debug__:
        raise RuntimeError('Assertions required')
    origin = f'http://127.0.0.1:{int(api_port)}'
    result = {'runs': [], 'observed': dict(counts)}
    with urlopen(origin + '/api/tasks', timeout=10) as response:
        tasks = json.load(response)
    for task in reversed(tasks):
        case, tid = task['scenario'], task['id']
        assert case in ('tech', 'admin')
        events = [
            {
                'agent': e['agent'],
                'time': e['time'],
                **{
                    k: v
                    for k, v in e['details'].items()
                    if k
                    in (
                        'kind',
                        'step',
                        'attempt',
                        'target',
                        'category',
                        'tool',
                        'status',
                        'prepare_ms',
                        'relay_ms',
                        'round',
                    )
                },
            }
            for e in task['events']
            if 'details' in e
        ]
        row = {
            'case': case,
            'status': task['status'],
            'events': events,
            'verified': False,
            'request_sha256': hashlib.sha256(task['prompt'].encode()).hexdigest(),
        }
        result['runs'].append(row)
        try:
            native = row['native'] = collect_events(root, tid)
            tools = row['business'] = business_events(root, tid, events)
            if task['status'] != 'completed':
                continue
            verify(root, tid)
            assert not check(case, collect(case), task['markdown'])
            received = [e for e in events if e['kind'] == 'received']
            assert len(received) in (5, 7)
            sent = {(e['step'], e['attempt']): e for e in events if e['kind'] == 'sent'}
            for i, e in enumerate(received, 1):
                assert i == e['step']
                call = sent[i, e['attempt']]
                (match,) = [t for t in native if t['step'] == i and t['attempt'] == e['attempt']]
                assert (
                    call['agent'] == match['sender']
                    and call['target'] == e['agent'] == match['reader'] == match['target']
                )
                assert match['sent'] <= match['read']
                if e['agent'] in ('data', 'checker'):
                    assert any(
                        (b['step'], b['attempt'], b['role']) == (i, e['attempt'], e['agent']) for b in tools
                    )
            row['files'] = {}
            assert set(task['files']) == ({'md', 'pdf'} if case == 'tech' else {'md'})
            for ext, url in task['files'].items():
                assert ext in ('md', 'pdf') and url == f'/api/tasks/{tid}/files/report.{ext}'
                with urlopen(origin + url, timeout=10) as response:
                    row['files'][ext] = hashlib.sha256(response.read()).hexdigest()
            row['verified'] = True
        except (ValueError, KeyError, AssertionError, OSError) as exc:
            row['failure'] = type(exc).__name__
    return result


if __name__ == '__main__':
    data = capture()
    with Path('/results/verification.json').open('x', encoding='utf8') as out:
        json.dump(data, out, ensure_ascii=False, indent=2)
    print('Recorded tasks', [(r['case'], r['verified']) for r in data['runs']])
