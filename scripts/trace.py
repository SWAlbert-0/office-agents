"""Verify native tool events against per-task receiver inboxes; emit no raw prompts."""

import argparse
import json
import re
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path

ROLES = ('manager', 'planner', 'data', 'writer', 'checker')


def _unpack(blob, size):
    # Standalone script invocation does not automatically include the project root.
    import sys

    project = Path(__file__).resolve().parents[1]
    if (project / 'office_flow/frames.py').is_file() and str(project) not in sys.path:
        sys.path.insert(0, str(project))
    from office_flow.frames import unpack

    return unpack(blob, size)


def _events(conn, role):
    fields = {row[1] for row in conn.execute('PRAGMA table_info(transcript_events)')}
    extra = 'event_zstd,event_utf8_bytes' if {'event_zstd', 'event_utf8_bytes'} <= fields else 'NULL,NULL'
    identity = 'session_id,seq' if {'session_id', 'seq'} <= fields else 'NULL,NULL'
    sql = f'SELECT event_json,created_at,{extra},{identity} FROM transcript_events WHERE message_role=? ORDER BY created_at'
    for raw, stamp, blob, size, session, seq in conn.execute(sql, (role,)):
        if not raw and blob:
            raw = _unpack(blob, size)
        yield raw, stamp, session, seq


def assistant_events(conn):
    for raw, stamp, _, _ in _events(conn, 'assistant'):
        yield raw, stamp


_NATIVE = ('read', 'sessions_send')
_CORE = {'openclaw:core:' + name: name for name in _NATIVE}


def native_call(item):
    """Recognize explicit OpenClaw 2026.12.14 dispatch selectors, never infer a tool from its args."""
    name, args = item.get('name'), item.get('arguments')
    if not isinstance(args, dict):
        return 'other', {}, 'invalid'
    if name in _NATIVE:
        return name, args, 'direct'
    if name != 'dispatch_action':
        return 'other', args, 'unknown_direct'
    selectors = [k for k in ('id', 'toolId', 'name') if args.get(k) is not None]
    if len(selectors) != 1 or ('input' in args and 'args' in args):
        return 'other', {}, 'ambiguous' if selectors else 'no_selector'
    field = selectors[0]
    value = args[field]
    if not isinstance(value, str):
        return 'other', {}, 'invalid_selector'
    key = value.strip(' \t\r\n')
    payload = 'args' if 'args' in args else 'input' if 'input' in args else 'flat'
    params = args if payload == 'flat' else args[payload]
    if not isinstance(params, dict) or any(k.startswith('args.') for k in args):
        return 'other', {}, 'unsupported_payload'
    tool = _CORE.get(key, key if key in _NATIVE else 'other')
    style = 'core' if key in _CORE else 'short' if key in _NATIVE else 'unknown'
    return (
        tool,
        params,
        f'dispatch:{field}:{style}:{payload}' + (':trim' if key != value else ''),
    )


def _tool_result(msg):
    # Only an exact catalog identifier or a direct native tool name is informative.
    # A result is diagnostic only. It can never stand in for a missing toolCall.
    details = msg.get('details')
    details = details if isinstance(details, dict) else {}
    name = msg.get('toolName')
    tool = details.get('tool')
    if name == 'dispatch_action' and isinstance(tool, dict) and isinstance(tool.get('id'), str):
        name = _CORE.get(tool['id'])
    status = details.get('status')
    if msg.get('isError') is True or status in (
        'error',
        'failed',
        'denied',
        'timeout',
        'forbidden',
    ):
        outcome = 'error'
    elif msg.get('isError') is False:
        outcome = 'returned'
    else:
        outcome = 'unknown'
    return {'result_tool': name if name in _NATIVE else 'other', 'outcome': outcome}


def tool_shapes(root, task):
    """Report only allowlisted diagnostic fields. Correlate results inside a single agent session."""
    shapes = []
    pattern = re.compile(re.escape(task) + r'-(\d+)-(\d+)-[0-9a-f]{6}')
    for role in ROLES:
        path = root / 'agents' / role / 'agent/openclaw-agent.sqlite'
        if not path.exists():
            continue
        pending = {}
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
            for raw, stamp, session, seq in _events(db, 'assistant'):
                if not raw or task not in raw:
                    continue
                for part in json.loads(raw)['message']['content']:
                    if not isinstance(part, dict) or part.get('type') != 'toolCall':
                        continue
                    match = pattern.search(json.dumps(part.get('arguments')))
                    if not match:
                        continue
                    name, args, form = native_call(part)
                    key = str(args.get('sessionKey') or '')
                    row = {
                        'role': role,
                        'time_ms': stamp,
                        'call': name,
                        'form': form,
                        'step': int(match[1]),
                        'attempt': int(match[2]) + 1,
                        'parts': len(key.split(':')),
                        'task_in_key': task in key,
                        'inbox_in_message': 'inbox/' in str(args.get('message')),
                        'outcome': 'unmatched',
                    }
                    shapes.append(row)
                    call_id = part.get('id')
                    if session and isinstance(call_id, str) and call_id:
                        pending.setdefault((session, call_id), []).append((seq, row))
            if pending:
                for raw, _, session, seq in _events(db, 'toolResult'):
                    if not raw:
                        continue
                    msg = json.loads(raw)['message']
                    call_id = msg.get('toolCallId')
                    matches = pending.get((session, call_id), []) if isinstance(call_id, str) else []
                    if len(matches) == 1 and seq > matches[0][0]:
                        row = matches[0][1]
                        if row['outcome'] == 'unmatched':
                            row.update(_tool_result(msg))
                        else:
                            row.pop('result_tool', None)
                            row['outcome'] = 'ambiguous'
    return shapes


def business_events(root, task, events):
    """Correlate a scoped inbox read, actual plugin call, result, and server-side audit file."""
    if not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', task):
        raise ValueError('Invalid task identifier')
    matched = []
    for role, name in (('data', 'office_calculate'), ('checker', 'office_verify')):
        path = root / 'agents' / role / 'agent/openclaw-agent.sqlite'
        if not path.exists():
            continue
        scopes, calls = {}, {}
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as conn:
            for raw, stamp, session, seq in _events(conn, 'assistant'):
                if not raw or not session:
                    continue
                for item in json.loads(raw)['message'].get('content', []):
                    if not isinstance(item, dict) or item.get('type') != 'toolCall':
                        continue
                    tool, args, _ = native_call(item)
                    if tool == 'read':
                        file = Path(str(args.get('path') or args.get('file_path') or '').replace('\\', '/'))
                        if (
                            file.parent.name == 'inbox'
                            and file.suffix == '.json'
                            and re.fullmatch(re.escape(task) + r'-\d+-[01]-[0-9a-f]{6}', file.stem)
                        ):
                            scopes.setdefault(session, set()).add(file.stem)
                    if item.get('name') == name and item.get('arguments') == {} and item.get('id'):
                        calls.setdefault((session, item['id']), []).append((stamp, seq))
            for raw, stamp, session, seq in _events(conn, 'toolResult'):
                if not raw or len(scopes.get(session, [])) != 1:
                    continue
                result = json.loads(raw)['message']
                pair = calls.get((session, result.get('toolCallId')), [])
                if (
                    len(pair) != 1
                    or pair[0][1] >= seq
                    or result.get('toolName') != name
                    or result.get('isError') is not False
                ):
                    continue
                (scope,) = scopes[session]
                audit = root / 'metric-jobs' / (scope + '.result')
                if not audit.is_file():
                    continue
                record = json.loads(audit.read_text(encoding='utf8'))
                details = result.get('details', {})
                if (
                    not isinstance(details, dict)
                    or record
                    != {
                        'name': name,
                        'role': role,
                        'step': scope,
                        'metrics': details.get('metrics'),
                        'status': details.get('status'),
                    }
                    or record['status'] not in ('ok', 'mismatch')
                ):
                    continue
                step, attempt = scope.split('-')[-3:-1]
                matched.append(
                    {
                        'step': int(step),
                        'attempt': int(attempt) + 1,
                        'tool': name,
                        'role': role,
                        'status': record['status'],
                        'called_ms': pair[0][0],
                        'returned_ms': stamp,
                    }
                )
    for e in events:
        if e['kind'] == 'business_tool' and not any(
            (e['step'], e['attempt'], e['agent'], e['tool'], e['status'])
            == (x['step'], x['attempt'], x['role'], x['tool'], x['status'])
            for x in matched
        ):
            raise ValueError('Native business tool evidence missing')
    return sorted(matched, key=lambda r: (r['step'], r['attempt'], r['called_ms']))


def collect_events(root, task):
    if not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', task):
        raise ValueError('Invalid task identifier')
    traces, reads, sends = {}, {}, {}
    for agent in ROLES:
        db = root / 'agents' / agent / 'agent/openclaw-agent.sqlite'
        with closing(sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True)) as conn:
            for raw, stamp in assistant_events(conn):
                if not raw or task not in raw:
                    continue
                for item in json.loads(raw)['message']['content']:
                    if not isinstance(item, dict) or item.get('type') != 'toolCall':
                        continue
                    name, args, form = native_call(item)
                    if name == 'sessions_send':
                        dest = str(args.get('sessionKey', '')).split(':')
                        if (
                            len(dest) != 3
                            or dest[0] != 'agent'
                            or dest[1] not in ROLES
                            or not dest[2].startswith('office-')
                        ):
                            continue
                        step = dest[2].removeprefix('office-')
                    elif name == 'read':
                        file = Path(str(args.get('path') or args.get('file_path') or '').replace('\\', '/'))
                        if file.parent.name != 'inbox' or file.suffix != '.json':
                            continue
                        step = file.stem
                    else:
                        continue
                    if not re.fullmatch(re.escape(task) + r'-\d+-\d+-[0-9a-f]{6}', step):
                        continue
                    traces.setdefault(
                        step,
                        {
                            'step': int(step.split('-')[-3]),
                            'attempt': int(step.split('-')[-2]) + 1,
                        },
                    )
                    at = datetime.fromtimestamp(stamp / 1000, UTC).isoformat()
                    if name == 'sessions_send':
                        sends.setdefault(step, []).append((at, agent, dest[1], form))
                    else:
                        reads.setdefault(step, []).append((at, agent, form))
    # A later reply via sessions_send can use the same step in the reverse direction.
    # Keep the first request in chronological order, independently of database traversal order.
    for step, calls in sends.items():
        first, *others = sorted(calls)
        event = traces[step]
        event.update(sent=first[0], sender=first[1], target=first[2], send_form=first[3])
        if others:
            event['additional_sends'] = [
                {'sent': at, 'sender': a, 'target': b, 'send_form': form} for at, a, b, form in others
            ]
    # A different workspace reading a similarly named file cannot replace the intended recipient.
    for step, seen in reads.items():
        event = traces[step]
        matching = [row for row in seen if row[1] == event.get('target')]
        ordered = [row for row in matching if row[0] >= event['sent']]
        at, agent, form = min(ordered or matching or seen)
        event.update(reader=agent, read=at, read_form=form)
    return sorted(traces.values(), key=lambda e: (e['step'], e['attempt']))


def verify(root, task):
    events = collect_events(root, task)
    valid = {
        event['step']: event
        for event in events
        if event.get('target') and event.get('reader') == event['target'] and event['read'] >= event['sent']
    }
    routes = [(row['sender'], row['target']) for row in valid.values()]
    base = list(pairwise(ROLES))
    if list(valid) != list(range(1, len(valid) + 1)) or routes not in [
        base + [('checker', 'manager')],
        base + [('checker', 'writer'), ('writer', 'checker'), ('checker', 'manager')],
    ]:
        raise ValueError(f'Incomplete route: {routes}')
    return {'task': task, 'events': events}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('task')
    args = parser.parse_args()
    print(json.dumps(verify(args.root, args.task), indent=2))
