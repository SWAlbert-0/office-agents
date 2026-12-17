import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from verify_p0 import verify


class TraceTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir='.runtime')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / 'planner').mkdir()
        (self.root / 'planner/proof.txt').write_text('abc123', encoding='utf-8')
        for agent in ('manager', 'planner', 'hello'):
            self.db(agent).parent.mkdir(parents=True)
            with closing(sqlite3.connect(self.db(agent))) as conn:
                conn.execute('CREATE TABLE transcript_events(created_at, event_json, message_role)')

    def db(self, agent):
        return self.root / 'agents' / agent / 'agent/openclaw-agent.sqlite'

    def record(self, agent, timestamp, **item):
        with closing(sqlite3.connect(self.db(agent))) as conn:
            conn.execute('INSERT INTO transcript_events VALUES (?, ?, ?)', (
                timestamp, json.dumps({'message': {'content': [item]}}), 'assistant'))
            conn.commit()

    def test_requires_real_tool_events_and_correct_reply(self):
        self.record('hello', 1, type='text', text='HELLO_OFFICE')
        self.record('manager', 2, type='toolCall', name='dispatch_action', arguments={
            'id': 'sessions_send', 'args': {'sessionKey': 'agent:planner:main'}})
        for role, time in [('planner', 4), ('manager', 5)]:
            self.record(role, time, type='text', text='abc123')
        with self.assertRaises(ValueError):
            verify(self.root)
        self.record('planner', 3, type='toolCall', name='read', arguments={'path': 'proof.txt'})
        events = verify(self.root)
        self.assertEqual(len(events), 5)
        self.assertNotIn('abc123', json.dumps(events))
        (self.root / 'planner/proof.txt').write_text('different', encoding='utf-8')
        with self.assertRaises(ValueError):
            verify(self.root)


if __name__ == '__main__':
    Path('.runtime').mkdir(exist_ok=True)
    unittest.main()
