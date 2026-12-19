import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from office_flow import metrics
from office_flow.gateway import Gateway, HandoffError
from office_tools import collect


class MetricsTest(unittest.TestCase):
    def setUp(self):
        Path('.runtime').mkdir(exist_ok=True)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir='.runtime')))
        self.enterContext(patch.dict(os.environ, OFFICE_PORT='18799'))
        config = {'provider': 'online', 'model': 'test', 'port': 18799, 'tools': True}
        (self.root / 'office-runtime.json').write_text(json.dumps(config), encoding='utf8')
        self.events = []
        self.gw = Gateway(
            'example', lambda *_: None, self.root, progress=lambda agent, text, **kw: self.events.append(kw)
        )

    def test_projection_is_numeric_and_scoped(self):
        tech = metrics.course_rows(collect('tech'))
        self.assertEqual(tech, {'attendance': [[197, 200], [185, 190], [206, 210]]})
        admin = metrics.course_rows(collect('admin'))['surveys']
        self.assertEqual([sum(x) for x in zip(*admin, strict=True)], [8, 10])
        mixed = {
            'facts': {
                'surveys': {
                    'table': [['Jan', 12, 11, 91.67]],
                    'metrics': [{'label': '满意度', 'value': 91.67}],
                },
                'projects': {'table': [['private', 5]]},
            },
            'excerpts': {'q1': 'PRIVATE'},
        }
        rows = metrics.measures_for(mixed, None)
        self.assertEqual(rows, {'surveys': [[11, 12]]})
        self.assertEqual(metrics.claims_for(mixed, rows), {'surveys': [91.67]})
        self.assertEqual(metrics.measures_for({'excerpts': {}}, None), {})

    def simulate(self, answer, mode='correct'):
        def relay(role, key, prompt):
            if role == 'checker':
                return 'READY'
            step = key.split(':office-')[-1]
            packet = json.loads(
                (self.root / 'checker' / 'inbox' / (step + '.json')).read_text(encoding='utf8')
            )
            path = self.root / 'metric-jobs' / (step + '.json')
            job = json.loads(path.read_text(encoding='utf8'))
            self.assertEqual(job['claims'], {'surveys': [90]})
            self.assertNotIn(packet['receipt'], str(job))
            self.assertNotIn('draft', job)
            if mode != 'absent':
                result = {
                    'step': step,
                    'role': 'checker',
                    'name': 'office_verify',
                    'status': 'mismatch',
                    'metrics': {
                        'surveys': {
                            'numerator': 8,
                            'denominator': 10,
                            'percent': 80 if mode == 'correct' else 90,
                        }
                    },
                }
                path.with_suffix('.result').write_text(json.dumps(result), encoding='utf8')
            return json.dumps({'receipt': packet['receipt'], 'result': answer})

        with patch.object(self.gw, '_call', side_effect=relay):
            return self.gw.relay(
                'writer', 'checker', '核对', '审核', {'satisfied': 8, 'valid': 10, 'draft': '满意度 90%'}
            )

    def test_mistaken_model_pass_is_not_accepted(self):
        with self.assertRaises(HandoffError) as e:
            self.simulate('PASS')
        self.assertEqual(e.exception.category, 'mismatch')
        self.assertEqual([e['status'] for e in self.events if e['kind'] == 'business_tool'], ['mismatch'] * 2)
        self.assertFalse(any(e['kind'] == 'received' for e in self.events))
        self.assertEqual(list((self.root / 'metric-jobs').glob('*.json')), [])
        self.assertEqual(self.simulate('REJECT 80%'), 'REJECT 80%')

    def test_missing_or_false_tool_output_is_rejected(self):
        for mode in ('absent', 'wrong'):
            with self.assertRaises(HandoffError) as e:
                self.simulate('REJECT 80%', mode)
            self.assertEqual(e.exception.category, 'tool')
        self.assertFalse(any(e['kind'] == 'business_tool' for e in self.events))

    def test_writer_cannot_change_facts_sources_or_repeat_metrics_in_a_lead(self):
        from office_flow import _compose_verified
        from office_tools import check, render

        for case in ['tech', 'admin']:
            data = collect(case)
            baseline = render(case, data)
            reply = {'summary': '本期工作记录已汇总。', 'action': '建议复核业务明细。'}
            md = _compose_verified(baseline, json.dumps(reply))
            self.assertFalse(check(case, data, md))
            self.assertEqual(baseline.split('## 数据来源')[1], md.split('## 数据来源')[1])
            for change in [
                {'summary': '本季度出勤率 98%。'},
                {'action': '请核实。\n## 附录'},
                {'action': ' '},
                {'citation': '伪造来源'},
                {'summary': '满意度八成。'},
            ]:
                with self.assertRaises(HandoffError):
                    _compose_verified(baseline, json.dumps(reply | change))

    def test_runtime_metadata_allowlist(self):
        self.assertTrue(metrics.runtime(self.root, 18799)['tools'])
        self.assertFalse(metrics.runtime(self.root, 18889)['tools'])
        (self.root / 'office-runtime.json').write_text(
            '{"model":"sk-test","port":18799,"provider":"online","tools":true}', encoding='utf8'
        )
        self.assertEqual(metrics.runtime(self.root, 18799)['provider'], 'unknown')
