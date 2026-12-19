"""Check that only matching sends and reads can substantiate a test handoff."""

import base64
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from trace import ROLES, _unpack, collect_events, tool_shapes, verify

# Zstandard-compressed JSON with a read call and 1,000 repetitions of 压缩样本 from Node 24.
FRAME = base64.b64decode(
    'KLUv/WBhLmUEAFIIHyaAxek7A8vDJRCK+ILOFs5/2YeIXEc/gXwTeAxqjlcRaRY9qjICRjF+ArkokUtSCXA8AO7elfaZ'
    'IcYvw0WgYZbHyTZoS2uYpanD1CSo2Nno7orO6aAvSsBelRgQlWdHpFJS7tnfS8Jj7rvr1OhbBfde7eXnlrtCCaFKtwIDAES0e+GIK16udZYB'
)


class FlashTraceTest(unittest.TestCase):
    def setUp(self):
        Path('.runtime').mkdir(exist_ok=True)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir='.runtime')))
        for role in ROLES:
            p = self.path(role)
            p.parent.mkdir(parents=True)
            with closing(sqlite3.connect(p)) as db:
                db.execute('CREATE TABLE transcript_events(created_at, event_json, message_role)')

    def path(self, role):
        return self.root / 'agents' / role / 'agent/openclaw-agent.sqlite'

    def record(self, role, stamp, tool, **args):
        action = {'type': 'toolCall', 'name': tool, 'arguments': args}
        encoded = json.dumps({'message': {'content': [action]}})
        with closing(sqlite3.connect(self.path(role))) as db, db:
            db.execute(
                'INSERT INTO transcript_events VALUES (?,?,?)',
                (stamp, encoded, 'assistant'),
            )

    def test_missing_wrong_reader_and_early_read(self):
        key = 'probe-123-1-0-abc123'
        self.record(
            'manager',
            8,
            'dispatch_action',
            id='sessions_send',
            args={
                'sessionKey': 'agent:planner:office-' + key,
                'message': 'excluded TEST-MARKER',
            },
        )
        self.record('data', 9, 'read', path=f'inbox/{key}.json')
        self.record('planner', 7, 'read', path=f'inbox/{key}.json')
        self.record('planner', 10, 'read', path='inbox/not-probe-123-1-0-abcdef.json')
        result = collect_events(self.root, 'probe-123')
        self.assertEqual(len(result), 1)
        self.assertNotIn('TEST-MARKER', json.dumps(result))
        self.assertLess(result[0]['read'], result[0]['sent'])
        self.assertEqual([], collect_events(self.root, 'probe-12'))
        with self.assertRaises(ValueError):
            verify(self.root, 'probe-123')

    def test_explicit_native_catalog_ids_and_dispatch_fields(self):
        for i, (sender, target) in enumerate(zip(ROLES, (*ROLES[1:], 'manager'), strict=True), 1):
            key = f'probe-123-{i}-0-abc123'
            select = ('id', 'toolId', 'name')[i % 3]
            field = 'input' if i % 2 else 'args'
            payload = {'sessionKey': f'agent:{target}:office-{key}'}
            self.record(
                sender,
                10 * i,
                'dispatch_action',
                **{select: 'openclaw:core:sessions_send', field: payload},
            )
            self.record(
                target,
                10 * i + 2,
                'dispatch_action',
                id=' read ',
                path=f'inbox/{key}.json',
            )
        events = verify(self.root, 'probe-123')['events']
        self.assertEqual(len(events), 5)
        self.assertEqual(events[0]['send_form'], 'dispatch:toolId:core:input')
        self.assertEqual(events[1]['send_form'], 'dispatch:name:core:args')
        self.assertEqual(events[2]['read_form'], 'dispatch:id:short:flat:trim')

    def test_lookalike_call_and_matching_read_are_not_send_evidence(self):
        key = 'probe-123-4-0-abc123'
        target = {
            'sessionKey': 'agent:checker:office-' + key,
            'message': f'inbox/{key}.json PRIVATE',
        }
        for name in [
            'mcp:core:sessions_send',
            'openclaw:plugin:sessions_send',
            'session_send',
            'PRIVATE',
        ]:
            self.record('writer', 6, 'dispatch_action', id=name, args=target)
        self.record(
            'writer',
            7,
            'dispatch_action',
            id='sessions_send',
            toolId='read',
            args=target,
        )
        self.record('writer', 7, 'other', **target)
        self.record('checker', 8, 'read', path=f'inbox/{key}.json')
        (event,) = collect_events(self.root, 'probe-123')
        self.assertNotIn('sender', event)
        rows = tool_shapes(self.root, 'probe-123')
        self.assertEqual(sum(r['call'] == 'other' for r in rows), 6)
        self.assertNotIn('PRIVATE', json.dumps(rows))
        self.assertNotIn(key, json.dumps(rows))

    def test_diagnostic_result_is_scoped_and_cannot_supply_a_send(self):
        key = 'probe-123-4-1-abc123'
        call = {
            'type': 'toolCall',
            'name': 'dispatch_action',
            'id': 'SECRET-ID',
            'arguments': {
                'id': 'SECRET-TOOL',
                'args': {'sessionKey': 'agent:checker:office-' + key},
            },
        }
        result = {
            'toolName': 'dispatch_action',
            'toolCallId': 'SECRET-ID',
            'isError': False,
            'details': {
                'tool': {'id': 'openclaw:core:sessions_send'},
                'data': 'SECRET-DATA',
            },
        }
        with closing(sqlite3.connect(self.path('writer'))) as db, db:
            db.execute('ALTER TABLE transcript_events ADD COLUMN session_id TEXT')
            db.execute('ALTER TABLE transcript_events ADD COLUMN seq INTEGER')
            for session, seq, role, message in [
                ('SECRET-a', 1, 'toolResult', result),
                ('SECRET-a', 2, 'assistant', {'content': [call]}),
                ('SECRET-b', 3, 'toolResult', result),
                ('SECRET-a', 4, 'toolResult', dict(result, isError=True)),
            ]:
                db.execute(
                    'INSERT INTO transcript_events VALUES (?,?,?,?,?)',
                    (seq, json.dumps({'message': message}), role, session, seq),
                )
        self.assertFalse(collect_events(self.root, 'probe-123'))
        (row,) = tool_shapes(self.root, 'probe-123')
        self.assertEqual(
            (row['attempt'], row['call'], row['result_tool'], row['outcome']),
            (2, 'other', 'sessions_send', 'error'),
        )
        self.assertNotIn('SECRET', json.dumps(row))

    def test_reverse_reply_does_not_overwrite_request(self):
        key = 'probe-123-1-0-abc123'
        self.record('manager', 9, 'sessions_send', sessionKey='agent:planner:office-' + key)
        self.record(
            'planner',
            10,
            'dispatch_action',
            id='read',
            args={'file_path': f'inbox/{key}.json'},
        )
        self.record('planner', 11, 'sessions_send', sessionKey='agent:manager:office-' + key)
        self.record('planner', 12, 'dispatch_action', id='sessions_send', args=None)
        (event,) = collect_events(self.root, 'probe-123')
        self.assertEqual(
            (event['sender'], event['target'], event['reader']),
            ('manager', 'planner', 'planner'),
        )
        (reply,) = event['additional_sends']
        self.assertEqual((reply['sender'], reply['target']), ('planner', 'manager'))
        self.assertLess(event['sent'], event['read'])
        self.assertLess(event['read'], reply['sent'])

    def test_read_without_send_cannot_complete_route(self):
        for i, (sender, target) in enumerate(zip(ROLES, (*ROLES[1:], 'manager'), strict=True), 1):
            key = f'probe-123-{i}-0-abc123'
            if i < 5:
                self.record(
                    sender,
                    i * 10,
                    'sessions_send',
                    sessionKey=f'agent:{target}:office-{key}',
                )
            self.record(target, i * 10 + 1, 'read', path=f'inbox/{key}.json')
        self.assertNotIn('sender', collect_events(self.root, 'probe-123')[-1])
        with self.assertRaises(ValueError):
            verify(self.root, 'probe-123')

    def test_compressed_read_with_plain_send(self):
        self.record(
            'manager',
            9,
            'sessions_send',
            sessionKey='agent:planner:office-probe-123-1-0-abc123',
        )
        self.record('planner', 10, 'read', path='other/probe-123-1-0-abc123.json')
        with closing(sqlite3.connect(self.path('planner'))) as db, db:
            db.execute('ALTER TABLE transcript_events ADD COLUMN event_zstd BLOB')
            db.execute('ALTER TABLE transcript_events ADD COLUMN event_utf8_bytes INTEGER')
            db.execute(
                'INSERT INTO transcript_events VALUES (11,NULL,?,?,?)',
                ('assistant', FRAME, 12129),
            )
        (event,) = collect_events(self.root, 'probe-123')
        self.assertEqual(event['reader'], 'planner')
        self.assertTrue(event['read'].endswith('.011000+00:00'))
        self.assertNotIn('压缩样本', str(event))

    def test_compressed_size_and_integrity(self):
        for size in (None, 0, -1, 8, 12130, 16 * 1024 * 1024 + 1):
            with self.subTest(size=size), self.assertRaises(ValueError):
                _unpack(FRAME, size)
        with self.assertRaises(ValueError):
            _unpack(FRAME[:-5], 12129)

    def test_return_and_retry_are_distinct(self):
        sequence = (*ROLES, 'writer', 'checker', 'manager')
        for i, target in enumerate(sequence[1:], 1):
            for attempt in range(2 if i == 2 else 1):
                key = f'probe-123-{i}-{attempt}-abc123'
                self.record(
                    sequence[i - 1],
                    i * 10,
                    'sessions_send',
                    sessionKey=f'agent:{target}:office-{key}',
                )
                if i != 2 or attempt:
                    self.record(target, i * 10 + 1, 'read', path=f'inbox/{key}.json')
        events = verify(self.root, 'probe-123')['events']
        self.assertEqual(len(events), 8)
        self.assertNotIn('read', events[1])
        self.assertEqual(events[2]['attempt'], 2)
        self.assertEqual(events[-1]['reader'], 'manager')
