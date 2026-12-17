"""Offline checks of delivery receipts, retries, factual review and export gating."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from office_flow import run_task
from office_flow.gateway import Gateway, HandoffError
from office_tools import collect, render


class FlowTest(unittest.TestCase):
    def setUp(self):
        Path('.runtime').mkdir(exist_ok=True)
        work = tempfile.TemporaryDirectory(dir='.runtime')
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.events = []

    def emit(self, agent, message):
        self.events.append((agent, message))

    def test_late_reply_cannot_replace_new_attempt(self):
        gateway = Gateway('same', self.emit, self.root)
        stale = []

        def late(agent, key, prompt):
            if agent == 'planner':
                return 'READY'
            incoming = next((self.root / 'planner/inbox').glob('*-1-0-*.json'))
            stale.append(key)
            if len(stale) == 1:
                raise HandoffError('Timeout')
            return json.dumps({'receipt': json.loads(incoming.read_text())['receipt'], 'result':'ok'})

        with patch.object(gateway, '_call', late), self.assertRaises(HandoffError):
            gateway.relay('manager','planner','title','instructions',{})
        self.assertEqual(len(set(stale)), 2)
        self.assertEqual(len(list((self.root / 'planner/inbox').glob('*.json'))), 2)

    def test_invalid_agent_or_task(self):
        with self.assertRaises(ValueError):
            Gateway('../outside', self.emit, self.root)
        with self.assertRaises(ValueError):
            Gateway('valid', self.emit, self.root).relay('manager','other','title','',{})

    def exercise_review(self, repair):
        text = render('admin',collect('admin'))
        wrong = text.replace('80%', '90%')
        written = []

        def reply(sender,target,title,instruction,payload,validate):
            if target == 'writer':
                written.append(sender)
                if sender == 'checker':
                    self.assertTrue(payload['feedback']['checks'])
                    self.assertIn('90%',payload['previous'])
                result = text if repair and len(written) == 2 else wrong
            else:
                # Checker can be overconfident. Numeric verification must still reject the draft.
                result = {'planner':'行政服务满意度、服务办理情况','data':'8/10=80%',
                          'checker':'PASS','manager':'ACCEPT'}[target]
            self.assertTrue(validate(result))
            return result

        with patch('office_flow.Gateway') as factory:
            factory.return_value.parse_request.return_value = '行政部季度满意度'
            factory.return_value.relay.side_effect = reply
            if repair:
                result = run_task('case','admin','行政部',self.root,self.emit)
                self.assertIn('80%',result)
                self.assertNotIn('90%',result)
                self.assertEqual((self.root/'report.md').read_text(encoding='utf8'), result)
            else:
                with self.assertRaises(HandoffError):
                    run_task('case','admin','行政部',self.root,self.emit)
                self.assertFalse((self.root/'report.md').exists())
        self.assertEqual(written, ['data','checker'])

    def test_repair(self):
        self.exercise_review(True)

    def test_block_after_second_error(self):
        self.exercise_review(False)
