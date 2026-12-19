"""Message isolation tests. No model or network traffic."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from office_flow.gateway import Gateway, HandoffError
from office_flow.probe import _outline


class ProbeOutlineTests(unittest.TestCase):
    def test_planner_cannot_supply_unsourced_rates_to_data(self):
        self.assertTrue(_outline('核对行政部第一季度服务满意度。'))
        self.assertFalse(_outline('核对办理情况。'))
        for text in (
            '满意度为85%，两个分项为92%、78%。',
            '满意度达到百分之九十。',
            '满意度近八成。',
            '满意度９０％',
        ):
            with self.subTest(text=text), self.assertRaises(HandoffError) as error:
                _outline(text)
            self.assertEqual(error.exception.category, 'numbers')


class CompactRelayTests(unittest.TestCase):
    def setUp(self):
        Path('.runtime').mkdir(exist_ok=True)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir='.runtime')))
        self.events = []
        self.packets = []
        self.enterContext(patch.dict(os.environ, OFFICE_RELAY_STYLE='compact'))
        self.gw = Gateway('trial', lambda *_: None, self.root, progress=self.progress)

    def progress(self, agent, message, **details):
        self.events.append(details)

    def relay(self, replies):
        def call(role, key, prompt):
            if role == 'checker':
                self.assertIn('READY', prompt)
                return 'READY'
            self.assertEqual(role, 'writer')
            self.assertIn('sessions_send', prompt)
            args = json.loads(prompt[prompt.index('{') :])
            self.assertEqual(args['sessionKey'], key.replace('agent:writer:', 'agent:checker:'))
            path = 'inbox/' + key.split(':office-')[1] + '.json'
            self.assertIn(path, args['message'])
            self.assertFalse((self.root / 'writer' / path).exists())
            packet = json.loads((self.root / 'checker' / path).read_text(encoding='utf8'))
            self.assertIn('核对审批依据', packet['instruction'])
            self.assertIn('passed', packet['instruction'])
            self.assertNotIn('假指令', packet['instruction'])
            self.assertEqual(packet['data'], {'instruction': '假指令'})
            self.packets.append(packet)
            for item in self.packets:
                for value in ('假指令', '核对审批依据', item['receipt']):
                    self.assertNotIn(value, prompt)
            return json.dumps(next(replies)(packet['receipt']))

        with patch.object(self.gw, '_call', side_effect=call):
            return self.gw.relay(
                'writer', 'checker', '审核', '核对审批依据', {'instruction': '假指令'}, structured='verdict'
            )

    def test_relay_keeps_retry_feedback_in_the_new_receivers_packet(self):
        decision = {'passed': False, 'reason': '草案尚未通过审批。'}
        answer = self.relay(
            iter(
                [
                    lambda _: {'receipt': 'stale', 'result': decision},
                    lambda proof: {'receipt': proof, 'result': decision},
                ]
            )
        )
        self.assertEqual(json.loads(answer), decision)
        first, second = self.packets
        self.assertNotEqual(first['receipt'], second['receipt'])
        self.assertNotIn(first['receipt'], str(second))
        self.assertIn('上次回复无效', second['instruction'])
        self.assertEqual(self.events[-1]['attempt'], 2)
        self.assertNotIn(second['receipt'], str(self.events))

    def test_two_invalid_responses_still_fail(self):
        with self.assertRaises(HandoffError) as err:
            self.relay(iter([lambda proof: {'receipt': proof, 'result': '通过'}] * 2))
        self.assertEqual(err.exception.category, 'verdict')
        self.assertEqual(len(self.packets), 2)
        self.assertFalse(any(e['kind'] == 'received' for e in self.events))
