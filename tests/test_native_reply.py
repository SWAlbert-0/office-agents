"""A malformed local relay can use the verified recipient text, never a guessed fragment."""

import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from office_flow.gateway import Gateway, HandoffError
from office_flow.native_reply import exact_reply


class NativeReplyTests(unittest.TestCase):
    def setUp(self):
        Path('.runtime').mkdir(exist_ok=True)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir='.runtime')))
        self.step = 'case-4-0-abc123'
        self.answer = json.dumps({'receipt': 'current', 'result': 'REJECT 80%'})
        self.role = 'checker'
        self.destination = f'agent:checker:office-{self.step}'
        self.db = {}
        for role in ('writer', 'checker'):
            path = self.root / 'agents' / role / 'agent/openclaw-agent.sqlite'
            path.parent.mkdir(parents=True)
            db = self.db[role] = self.enterContext(closing(sqlite3.connect(path)))
            db.execute('CREATE TABLE session_windows (session_id,session_key)')
            db.execute(
                'CREATE TABLE transcript_events (session_id,seq,message_role,event_json,event_zstd,event_utf8_bytes)'
            )
            db.execute('INSERT INTO session_windows VALUES(?,?)', (role, f'agent:{role}:office-{self.step}'))
        self.record(
            'writer',
            1,
            {
                'content': [
                    {
                        'type': 'toolCall',
                        'id': 's',
                        'name': 'sessions_send',
                        'arguments': {'sessionKey': self.destination},
                    }
                ]
            },
        )
        self.record(
            'writer',
            2,
            {
                'toolName': 'sessions_send',
                'toolCallId': 's',
                'isError': False,
                'details': {
                    'status': 'ok',
                    'reply': self.answer,
                    'runId': 'one',
                    'sessionKey': self.destination,
                },
            },
        )
        self.record(
            'checker',
            1,
            {
                'content': [
                    {
                        'type': 'toolCall',
                        'id': 'r',
                        'name': 'read',
                        'arguments': {'path': 'inbox/' + self.step + '.json'},
                    }
                ]
            },
        )
        self.record('checker', 2, {'toolName': 'read', 'toolCallId': 'r', 'isError': False})
        self.record('checker', 3, {'stopReason': 'stop', 'content': [{'type': 'text', 'text': self.answer}]})

    def record(self, role, seq, message):
        kind = 'toolResult' if 'toolName' in message else 'assistant'
        value = {'provider': 'ollama', 'model': 'qwen3.5:4b', '__openclaw': {'runId': 'one'}, **message}
        with self.db[role] as db:
            db.execute(
                'INSERT OR REPLACE INTO transcript_events VALUES(?,?,?,?,NULL,NULL)',
                (role, seq, kind, json.dumps({'message': value})),
            )

    def verify(self):
        return exact_reply(self.root, 'writer', 'checker', self.step)

    def test_exact_received_text_is_preserved_including_rejection(self):
        self.assertEqual(self.verify(), self.answer)
        self.assertIsNone(exact_reply(self.root, 'writer', 'checker', 'case-4-1-abc123'))
        self.assertIsNone(exact_reply(self.root, 'checker', 'writer', self.step))
        self.record('checker', 4, {'stopReason': 'stop', 'content': [{'type': 'text', 'text': self.answer}]})
        self.assertIsNone(self.verify())

    def test_any_unverified_result_fails_closed(self):
        for role, seq, source, replacement in [
            ('writer', 2, 'one', 'two'),
            ('writer', 2, 'current', 'previous'),
            ('writer', 1, 'sessions_send', 'other'),
            ('checker', 2, 'false', 'true'),
            ('checker', 1, 'abc123', 'abc124'),
            ('checker', 3, 'REJECT', 'PASS'),
            ('checker', 3, 'ollama', 'other'),
            ('checker', 3, 'one', 'two'),
        ]:
            with self.subTest(role=role, seq=seq, source=source), self.db[role] as db:
                original = db.execute(
                    'SELECT event_json FROM transcript_events WHERE seq=?', (seq,)
                ).fetchone()[0]
                self.assertIn(source, original)
                db.execute(
                    'UPDATE transcript_events SET event_json=? WHERE seq=?',
                    (original.replace(source, replacement), seq),
                )
                db.commit()
                self.assertIsNone(self.verify())
                db.execute('UPDATE transcript_events SET event_json=? WHERE seq=?', (original, seq))

    def test_fallback_validates_current_receipt_and_business_result_and_is_local_only(self):
        observed = []

        def run(source, local=True):
            with (
                patch.dict(os.environ, OFFICE_TEAM_DIR=str(self.root)),
                patch('office_flow.native_reply.exact_reply', return_value=source) as original,
                patch(
                    'office_flow.gateway.secrets.token_hex',
                    side_effect=['current', 'abc123', 'new', 'abc124'],
                ),
            ):
                gw = Gateway(
                    'trial', lambda *_: None, progress=lambda _a, _m, **d: observed.append(d['kind'])
                )
                gw.local_model = local
                gw.business = True
                with patch.object(gw, '_call', return_value='{"result":"PASS"}'):
                    try:
                        return gw.relay(
                            'manager', 'planner', 'title', 'check', {}, lambda s: s == 'REJECT 80%'
                        )
                    finally:
                        if not local:
                            original.assert_not_called()

        self.assertEqual(run(self.answer), 'REJECT 80%')
        self.assertEqual(observed.count('native_reply'), 1)
        for bad in [self.answer.replace('current', 'old'), self.answer.replace('REJECT 80%', 'PASS'), None]:
            with self.assertRaises(HandoffError):
                run(bad)
        with self.assertRaises(HandoffError):
            run(self.answer, False)
