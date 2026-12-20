"""Offline checks of delivery receipts, retries, factual review and export gating."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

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

    def _admission_http_error(self, code=500, body='AgentDatabaseAdmissionError: Retry the request shortly.'):
        return HTTPError(
            'http://127.0.0.1:18799/v1/chat/completions',
            code,
            'Service Unavailable',
            {},
            io.BytesIO(body.encode('utf8')),
        )

    def test_call_retries_transient_admission_error(self):
        (self.root / 'token').write_text('tok', encoding='utf8')
        gateway = Gateway('admit', self.emit, self.root)

        class _OkResponse:
            def __enter__(self):
                return io.BytesIO(json.dumps({'choices': [{'message': {'content': 'OK'}}]}).encode('utf8'))

            def __exit__(self, *args):
                return False

        calls = 0

        def fake_urlopen(request, timeout=165):
            nonlocal calls
            calls += 1
            if calls <= 2:
                raise self._admission_http_error()
            return _OkResponse()

        with (
            patch('office_flow.gateway.urlopen', side_effect=fake_urlopen),
            patch('office_flow.gateway.sleep') as sleeper,
        ):
            self.assertEqual(gateway._call('manager', 'k1', 'hi'), 'OK')
        self.assertEqual(calls, 3)
        self.assertEqual([c.args[0] for c in sleeper.call_args_list], [2, 4])

    def test_call_does_not_retry_non_admission_http_error(self):
        (self.root / 'token').write_text('tok', encoding='utf8')
        gateway = Gateway('no-retry', self.emit, self.root)

        with (
            patch(
                'office_flow.gateway.urlopen',
                side_effect=self._admission_http_error(code=500, body='upstream quota exceeded'),
            ) as mock_open,
            patch('office_flow.gateway.sleep') as sleeper,
            self.assertRaises(HandoffError) as err,
        ):
            gateway._call('manager', 'k2', 'hi')
        self.assertEqual(err.exception.category, 'http')
        self.assertEqual(mock_open.call_count, 1)
        sleeper.assert_not_called()

    def test_call_raises_after_admission_retries_exhausted(self):
        (self.root / 'token').write_text('tok', encoding='utf8')
        gateway = Gateway('exhausted', self.emit, self.root)

        with (
            patch('office_flow.gateway.urlopen', side_effect=lambda *a, **kw: (_ for _ in ()).throw(self._admission_http_error())) as mock_open,
            patch('office_flow.gateway.sleep') as sleeper,
            self.assertRaises(HandoffError) as err,
        ):
            gateway._call('manager', 'k3', 'hi')
        self.assertEqual(err.exception.category, 'http')
        self.assertEqual(mock_open.call_count, 4)
        self.assertEqual([c.args[0] for c in sleeper.call_args_list], [2, 4, 6])
