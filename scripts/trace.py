"""Verify native tool events against per-task receiver inboxes; emit no raw prompts."""
import argparse
import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

ROLES = ('manager', 'planner', 'data', 'writer', 'checker')


def verify(root, task):
    if not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', task):
        raise ValueError('Invalid task identifier')
    traces = {}
    for agent in ROLES:
        db = root / 'agents' / agent / 'agent/openclaw-agent.sqlite'
        with closing(sqlite3.connect(db.resolve().as_uri()+'?mode=ro', uri=True)) as conn:
            for raw, stamp in conn.execute("SELECT event_json,created_at FROM transcript_events WHERE message_role='assistant' ORDER BY created_at"):
                if not raw or task not in raw:
                    continue
                for item in json.loads(raw)['message']['content']:
                    if not isinstance(item, dict) or item.get('type') != 'toolCall':
                        continue
                    name, args = item['name'], item['arguments']
                    if name == 'dispatch_action':
                        name, args = args['id'], args['args']
                    if name == 'sessions_send':
                        dest = args['sessionKey'].split(':')
                        if len(dest) != 3 or dest[1] not in ROLES:
                            continue
                        step = dest[2].removeprefix('office-')
                    elif name == 'read':
                        step = Path(args['path']).stem
                    else:
                        continue
                    if not re.fullmatch(re.escape(task)+r'-\d+-\d+-[0-9a-f]{6}', step):
                        continue
                    event = traces.setdefault(step, {'step': int(step.split('-')[-3]), 'attempt': int(step.split('-')[-2])+1})
                    at = datetime.fromtimestamp(stamp/1000, timezone.utc).isoformat()
                    if name == 'sessions_send':
                        event.update(sender=agent, target=dest[1], sent=at)
                    else:
                        event.update(reader=agent, read=at)
    events = sorted(traces.values(), key=lambda e: (e['step'], e['attempt']))
    valid = {event['step']: event for event in events if event.get('target') and event.get('reader') == event['target'] and event['read'] >= event['sent']}
    routes = [(row['sender'], row['target']) for row in valid.values()]
    base = list(zip(ROLES, ROLES[1:]))
    if routes not in [base + [('checker', 'manager')], base + [('checker','writer'), ('writer','checker'), ('checker','manager')]]:
        raise ValueError(f'Incomplete route: {routes}')
    return {'task':task,'events':events}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('task')
    args = parser.parse_args()
    print(json.dumps(verify(args.root, args.task), indent=2))
