"""Read a stopped OpenClaw 2026.12.14 run without exporting private transcripts."""

import argparse
import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

if __package__:
    from .trace import assistant_events, native_call
else:
    from trace import assistant_events, native_call


def verify(root: Path) -> list[dict]:
    proof = (root / 'planner' / 'proof.txt').read_text(encoding='utf-8').strip()
    events = []
    for role in ('hello', 'manager', 'planner'):
        db = root / 'agents' / role / 'agent' / 'openclaw-agent.sqlite'
        with closing(sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True)) as conn:
            for raw, timestamp in assistant_events(conn):
                if not raw:
                    continue
                msg = json.loads(raw)['message']
                for item in msg['content']:
                    if not isinstance(item, dict):
                        continue
                    action = None
                    if item.get('type') == 'toolCall':
                        name, args, _ = native_call(item)
                        if name == 'sessions_send' and args.get('sessionKey') == 'agent:planner:main':
                            action = 'sessions_send'
                        if name == 'read' and Path(args.get('path', '')).name == 'proof.txt':
                            action = 'read'
                    elif item.get('type') == 'text':
                        if role == 'hello' and 'HELLO_OFFICE' in item['text']:
                            action = 'greeting'
                        elif proof and proof in item['text']:
                            action = 'challenge_matched'
                    if action:
                        events.append(
                            {
                                'utc': datetime.fromtimestamp(timestamp / 1000, UTC).isoformat(),
                                'agent': role,
                                'action': action,
                            }
                        )
    events.sort(key=lambda row: row['utc'])
    expected = [
        ('hello', 'greeting'),
        ('manager', 'sessions_send'),
        ('planner', 'read'),
        ('planner', 'challenge_matched'),
        ('manager', 'challenge_matched'),
    ]
    actual = [(event['agent'], event['action']) for event in events]
    if actual != expected:
        raise ValueError(f'Incomplete or unexpected trace: {actual}')
    return events


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    print(json.dumps(verify(parser.parse_args().run), indent=2))
