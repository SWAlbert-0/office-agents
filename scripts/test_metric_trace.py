"""The tool record must agree with native execution, scope and return value."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from trace import business_events


class MetricTraceTest(unittest.TestCase):
    def setUp(self):
        Path('.runtime').mkdir(exist_ok=True)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir='.runtime')))
        db = self.root / 'agents/checker/agent/openclaw-agent.sqlite'
        db.parent.mkdir(parents=True)
        self.db = self.enterContext(closing(sqlite3.connect(db)))
        self.db.execute(
            'CREATE TABLE transcript_events(created_at, event_json, message_role, session_id, seq)'
        )
        self.scope = 'test-4-0-c1a123'
        self.file = self.root / 'metric-jobs' / (self.scope + '.result')
        self.file.parent.mkdir()
        self.expect = [
            {
                'kind': 'business_tool',
                'step': 4,
                'attempt': 1,
                'agent': 'checker',
                'tool': 'office_verify',
                'status': 'mismatch',
            }
        ]
        self.details = {
            'metrics': {'surveys': {'percent': 80, 'numerator': 8, 'denominator': 10}},
            'status': 'mismatch',
        }
        self.file.write_text(
            json.dumps({'name': 'office_verify', 'role': 'checker', 'step': self.scope, **self.details}),
            encoding='utf8',
        )
        self.record(
            'assistant',
            1,
            {
                'content': [
                    {
                        'type': 'toolCall',
                        'name': 'read',
                        'arguments': {'path': 'inbox/' + self.scope + '.json'},
                    },
                    {'type': 'toolCall', 'name': 'office_verify', 'arguments': {}, 'id': 'PRIVATE123'},
                ]
            },
        )

    def record(self, role, seq, msg, session='PRIVATE-SESSION'):
        with self.db:
            self.db.execute(
                'INSERT INTO transcript_events VALUES(?,?,?,?,?)',
                (seq * 100, json.dumps({'message': msg}), role, session, seq),
            )

    def result(self, seq=2, session='PRIVATE-SESSION', **override):
        self.record(
            'toolResult',
            seq,
            {
                'toolName': 'office_verify',
                'toolCallId': 'PRIVATE123',
                'details': self.details,
                'isError': False,
                **override,
            },
            session,
        )

    def test_confirmed_execution_contains_only_public_status(self):
        self.result()
        matched = business_events(self.root, 'test', self.expect)
        self.assertEqual(len(matched), 1)
        self.assertEqual(matched[0]['status'], 'mismatch')
        self.assertNotIn('PRIVATE', str(matched))
        self.assertNotIn(self.scope, str(matched))
        self.assertNotIn('numerator', str(matched))
        self.assertFalse(business_events(self.root, 'other', []))

    def test_cross_session_early_failed_or_different_result_is_not_proof(self):
        self.result(session='other')
        self.result(seq=0)
        self.result(seq=3, isError=True)
        self.result(seq=4, toolCallId='different')
        self.result(seq=5, details={**self.details, 'status': 'ok'})
        with self.assertRaises(ValueError):
            business_events(self.root, 'test', self.expect)
        self.result(seq=6)
        self.file.unlink()
        with self.assertRaises(ValueError):
            business_events(self.root, 'test', self.expect)
