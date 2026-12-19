"""One real, disposable local-model correction trial, started by p0.mjs --ollama --probe."""

import json
import os
import re
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
from office_flow.gateway import HandoffError
from office_flow.probe import probe
from scripts.trace import (
    ROLES,
    assistant_events,
    business_events,
    collect_events,
    tool_shapes,
    verify,
)


def check_root():
    root = Path(os.environ['OFFICE_TEAM_DIR']).resolve()
    if root.parent != (PROJECT / '.runtime').resolve() or not re.fullmatch(
        'ollama-probe-[a-f0-9]{24}', root.name
    ):
        raise ValueError('Use a fresh local probe directory')
    cfg = json.loads((root / 'openclaw.json').read_text(encoding='utf8'))
    providers = cfg['models']['providers']
    if not (
        set(providers) == {'ollama'}
        and providers['ollama']['api'] == 'ollama'
        and providers['ollama']['baseUrl'] == 'http://127.0.0.1:11434'
        and cfg['agents']['defaults']['model'] == {'primary': 'ollama/qwen3.5:4b'}
        and cfg['gateway']['port'] == int(os.environ['OFFICE_PORT'])
        and not (root / 'result.json').exists()
    ):
        raise ValueError('Unexpected probe configuration')
    return root


def usage(root):
    counts = Counter()
    for role in ROLES:
        path = root / 'agents' / role / 'agent/openclaw-agent.sqlite'
        if not path.is_file():
            continue
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
            for raw, _ in assistant_events(db):
                msg = json.loads(raw)['message']
                if msg.get('provider') != 'ollama' or msg.get('model') != 'qwen3.5:4b':
                    counts['unverified'] += 1
                    continue
                counts['assistant_events'] += 1
                total = (msg.get('usage') or {}).get('totalTokens')
                if isinstance(total, int) and total > 0:
                    counts['usage_events'] += 1
                    counts['totalTokens'] += total
    return dict(counts)


def main():
    root = check_root()
    task = None
    events = []
    result = {'model': 'ollama/qwen3.5:4b', 'started': datetime.now(UTC).isoformat(), 'events': events}

    def progress(tid, agent, _message, **details):
        nonlocal task
        task = tid
        event = {'agent': agent, 'time': datetime.now(UTC).isoformat()}
        for key in ('kind', 'step', 'attempt', 'target', 'category', 'prepare_ms', 'relay_ms', 'tool', 'status'):
            if key in details:
                event[key] = details[key]
        events.append(event)
        print(event['step'], event['attempt'], agent, event['kind'], event.get('category', ''), flush=True)

    start = monotonic()
    try:
        probe(progress=progress)
        result['business_pass'] = True
    except HandoffError as exc:
        result.update(business_pass=False, category=exc.category)
    result['seconds'] = round(monotonic() - start, 3)
    result['observed'] = usage(root)
    result['diagnostics'] = tool_shapes(root, task) if task else []
    result['passed'] = False
    try:
        result['assisted'] = json.loads((root / 'office-runtime.json').read_text(encoding='utf8'))['tools']
        result['business_tools'] = business_events(root, task, events)
        native = result['native'] = collect_events(root, task)
        received = [e for e in events if e['kind'] == 'received']
        sent = {(e['step'], e['attempt']): e for e in events if e['kind'] == 'sent'}
        tools = {(e['step'], e['attempt']): e for e in native}
        matched = 0
        for e in received:
            key = e['step'], e['attempt']
            tool, sender = tools.get(key, {}), sent.get(key, {})
            if (
                tool.get('sender')
                and tool['sender'] == sender.get('agent')
                and sender['target'] == tool['target'] == tool.get('reader') == e['agent']
                and tool['sent'] <= tool['read']
            ):
                matched += 1
        result.update(receipts=len(received), matched_receipts=matched)
        correct_route = [e['agent'] for e in received] == [
            'planner',
            'data',
            'writer',
            'checker',
            'writer',
            'checker',
            'manager',
        ]
        if result['business_pass'] and correct_route and matched == 7:
            verify(root, task)
            result['passed'] = bool(
                result['observed'].get('assistant_events') and not result['observed'].get('unverified')
            )
    except (sqlite3.Error, ValueError, KeyError, TypeError) as exc:
        result['trace_error'] = type(exc).__name__
    with (root / 'result.json').open('x', encoding='utf8') as output:
        json.dump(result, output, ensure_ascii=False, indent=2)
    print({k: v for k, v in result.items() if k not in ('events', 'diagnostics', 'native')})
    return int(not result['passed'])


if __name__ == '__main__':
    sys.exit(main())
