"""Local search, approved citation snapshots, recovery and export boundaries."""

import io
import json
import os
import subprocess
import tempfile
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from docx import Document
from fastapi.testclient import TestClient
from pypdf import PdfReader

from office_api.main import create_app
from office_flow.gateway import Gateway, HandoffError


class KnowledgeTest(unittest.TestCase):
    def setUp(self):
        Path('.runtime').mkdir(exist_ok=True)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir='.runtime'))).resolve()
        self.enterContext(patch.dict(os.environ, OFFICE_TEAM_DIR=str(self.root / 'team')))
        self.clients = self.enterContext(ExitStack())
        self.open()
        self.packets = []
        self.failing = False
        self.enterContext(patch.object(Gateway, '_call', autospec=True, side_effect=self.provider))
        self.scope = {
            'department': '服务中心',
            'period': '2026Q1',
            'sources': [],
            'prompt': '核对回访要求',
            'title': '回访复核',
        }

    def open(self):
        self.c = self.clients.enter_context(TestClient(create_app(data_dir=self.root / 'data')))

    def upload(self, body, name='内部.md'):
        return self.c.post(
            '/api/knowledge/import',
            params={'filename': name},
            content=body.encode() if isinstance(body, str) else body,
            headers={'Content-Type': 'application/octet-stream'},
        )

    def query(self, query='', **kwargs):
        r = self.c.post('/api/knowledge/search', json={'query': query, **kwargs})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def seed(self):
        self.sid = self.upload('仅供内部核对\n纪要提出回访时限拟改为3个工作日。PRIVATE_A\n后文仅本地').json()[
            'id'
        ]
        self.upload('制度要求回访时限为5个工作日。\n其余资料不应发送。', '办法.txt').raise_for_status()
        rows = self.query('回访 时限')['items']
        self.assertEqual(len(rows), 2)
        self.scope['references'] = [
            {'id': p['id'], 'quote': p['text'].split('PRIVATE')[0]}
            for p in sorted(rows, key=lambda p: p['name'])
        ]

    def start(self, engine='local'):
        preview = self.c.post('/api/author/preview', json=self.scope)
        self.assertEqual(preview.status_code, 200, preview.text)
        self.request = {
            **self.scope,
            'engine': engine,
            'fingerprint': preview.json()['fingerprint'],
            'consent': engine == 'ai',
            'request_id': uuid4().hex,
        }
        r = self.c.post('/api/author/start', json=self.request)
        self.assertEqual(r.status_code, 202, r.text)
        self.url = '/api/author/' + r.json()['id']
        return self.wait()

    def wait(self):
        for _ in range(200):
            job = self.c.get(self.url).json()
            if job['status'] not in ('running', 'queued'):
                return job
            time.sleep(0.025)
        self.fail('job timeout')

    def submit(self, job, verb='approve', **change):
        body = {'revision': job['revision'], 'consent': job['engine'] == 'ai'}
        if verb != 'retry':
            body['outline'] = job['outline'] or job['steps'][0]['content']
        return self.c.request(
            'PUT' if verb == 'outline' else 'POST',
            self.url + '/' + verb,
            json={**body, **change},
        )

    def provider(self, gateway, sender, key, prompt):
        if 'Reply READY only' in prompt:
            return 'READY'
        request = json.loads(prompt[prompt.index('{') :])
        role = request['sessionKey'].split(':')[1]
        name = request['message'].split('Use read on ')[1].split(' ')[0]
        payload = json.loads((gateway.root / role / name).read_text(encoding='utf8'))
        data = payload['data']
        self.packets.append((role, data))
        if role == 'planner':
            result = {
                'sections': [
                    {
                        'key': 'review',
                        'heading': '核对时限',
                        'goal': '检查差异',
                        'uses': [],
                        'cites': data['brief']['quote_keys'],
                    }
                ]
            }
        elif role == 'data':
            result = {
                'priority': ['q1'],
                'focus': '区分现状与提议',
                'limits': '不能推断生效情况',
            }
        elif role == 'writer':
            result = {'paragraphs': {'review': '建议检查生效文件。'}}
        else:
            if role == 'checker' and self.failing:
                raise HandoffError('PRIVATE_ERROR')
            result = {'passed': True, 'reason': '保留原文'}
        return json.dumps({'receipt': payload['receipt'], 'result': json.dumps(result)})

    def test_brief_recommendations_are_optional_and_local(self):
        self.seed()
        self.upload('采购报销须在当月提交', '报销.txt').raise_for_status()
        recommended = self.query(brief='撰写工作报告，核对低分回访时限与提醒功能的验收情况。')
        self.assertIn('回访', recommended['hints'])
        self.assertEqual(len(recommended['items']), 2)
        self.assertTrue(all('回访' in p['text'] for p in recommended['items']))
        self.assertFalse(self.query(brief='生成季度工作报告')['items'])
        self.assertFalse(self.query(brief='撰写季度工作汇报')['items'])
        self.assertEqual(len(self.query(brief='核对工作日')['items']), 2)
        self.assertEqual(self.query('报销', brief='回访时限')['items'][0]['name'], '报销.txt')
        self.assertEqual(len(self.query(brief='回访时限', source=self.sid)['items']), 1)
        self.assertFalse(self.packets)
        self.assertFalse(self.c.get('/api/jobs').json()['jobs'])

    def test_unlinked_reference_prompts_for_review(self):
        self.seed()
        self.submit(self.start()).raise_for_status()
        url = '/api/reports/' + self.wait()['doc_id']
        doc = self.c.get(url).json()
        block = dict(doc['blocks'][0], text='引1涉及的时限需再次确认。', cites=['q2'])
        edit = {'version': 1, 'status': 'final', 'title': '修订', 'blocks': [block]}
        checks = self.c.post(url + '/preview', json=edit).json()['checks']
        self.assertTrue(any('引1' in c['message'] and c['blocking'] for c in checks))
        self.assertEqual(self.c.put(url, json=edit).status_code, 422)
        block['text'] = '根据**引1**，应再次确认时限。'
        self.assertEqual(self.c.put(url, json=edit).status_code, 422)
        block['cites'].append('q1')
        self.c.put(url, json=edit).raise_for_status()

    def test_manual_edits_checked_against_only_this_chapters_sources(self):
        self.upload('新方案待审批。\n导出功能尚未通过验收。').raise_for_status()
        self.scope['references'] = [{'id': p['id'], 'quote': p['text']} for p in self.query()['items']]
        self.submit(self.start()).raise_for_status()
        url = '/api/reports/' + self.wait()['doc_id']
        doc = self.c.get(url).json()
        chapter = dict(doc['blocks'][0], text='新方案已经生效，导出功能**已通过验收**。', cites=['q2'])
        edit = {'version': 1, 'status': 'draft', 'title': '核对', 'blocks': [chapter]}
        checks = self.c.post(url + '/preview', json=edit).json()['checks']
        self.assertEqual(len(checks), 1)
        self.assertIn('引2', checks[0]['message'])
        self.assertFalse(checks[0]['blocking'])
        chapter['cites'].append('q1')
        self.assertEqual(len(self.c.put(url, json=edit).json()['checks']), 2)
        chapter['text'] = '无法确认新方案已经生效，联调完成也不能认定已通过验收。'
        self.assertFalse(self.c.post(url + '/preview', json=edit).json()['checks'])

    def test_local_review_of_pending_decision_and_acceptance(self):
        from office_flow.author import perform, review_quotes

        self.assertFalse(any('数值不同' in line for line in review_quotes({'q1': '3.0天', 'q2': '3天'})))
        snap = {
            'brief': {},
            'facts': {},
            'joint': [],
            'citations': {'q1': {'text': '方案待合规组审批。导出功能尚未通过验收。'}},
        }
        chapter = {'key': 'record', 'heading': '核查', 'cites': ['q1'], 'uses': []}
        result = perform(
            'task',
            'checker',
            'local',
            snap,
            {'sections': [chapter]},
            {
                'data': {'priority': ['q1'], 'focus': '核对审批与验收', 'limits': '尚无生效依据'},
                'writer': {'blocks': [dict(chapter, text='新方案已经生效，导出功能已通过验收。')]},
            },
            lambda *a: None,
        )
        self.assertFalse(result['passed'])
        self.assertTrue(result['local_check'])
        self.assertIn('待审议', result['reason'])
        self.assertIn('验收状态', result['reason'])

    def test_import_index_context_dedup_delete(self):
        content = '\n'.join(f'排班第{i}天，ＡＢＣ回访。' for i in range(18))
        info = self.upload(content).json()
        duplicate = self.upload(content, 'copy.md').json()
        self.assertTrue(duplicate['duplicate'])
        self.assertEqual(info['id'], duplicate['id'])
        self.assertNotIn('回访', self.c.get('/api/knowledge').text)
        first = self.query('回访 abc')
        self.assertEqual(first['next'], 12)
        all_hits = first['items'] + self.query('回访 abc', offset=12)['items']
        self.assertEqual(len({p['id'] for p in all_hits}), 18)
        hit = self.query('第4天 排班', source=info['id'])['items'][0]
        self.assertEqual(hit['locator'], '第 5 行')
        self.assertEqual(
            [p['seq'] for p in self.c.get('/api/knowledge/context/' + hit['id']).json()],
            [3, 4, 5, 6, 7],
        )
        for q in ['排 回 失', '回访" OR 1', '排班abc', '%', '*']:
            self.assertFalse(self.query(q)['items'])
        self.c.delete('/api/knowledge/' + info['id']).raise_for_status()
        self.assertFalse(self.query('回访')['items'])
        self.assertEqual(self.c.get('/api/knowledge/context/' + hit['id']).status_code, 404)

    def test_bounded_parser_failure_leaves_no_partial_index(self):
        for name, body in [
            ('../a.txt', 'text'),
            ('a.txt', ''),
            ('a.exe', 'test'),
            ('a.pdf', 'PRIVATE'),
            ('a.docx', b'PK'),
        ]:
            resp = self.upload(body, name)
            self.assertEqual(resp.status_code, 422)
            self.assertNotIn('PRIVATE', resp.text)
        self.assertEqual(self.upload(b'x' * (5 * 1024 * 1024 + 1)).status_code, 413)
        with patch(
            'office_api.knowledge.subprocess.run',
            side_effect=subprocess.TimeoutExpired('PRIVATE', 15),
        ):
            resp = self.upload('not saved')
            self.assertEqual(resp.status_code, 422)
            self.assertNotIn('PRIVATE', resp.text)
        self.assertFalse(self.c.get('/api/knowledge').json())
        self.upload('可恢复').raise_for_status()
        self.assertEqual(len(self.query('恢复')['items']), 1)

    def test_reject_forged_missing_and_ambiguous_quote(self):
        self.upload('复核复核原文').raise_for_status()
        pid = self.query()['items'][0]['id']
        for quote in ['复核', '篡改原文', '核复核原文外']:
            resp = self.c.post(
                '/api/author/preview',
                json=dict(self.scope, references=[{'id': pid, 'quote': quote}]),
            )
            self.assertEqual(resp.status_code, 409)
        ref = {'id': pid, 'quote': '复核原文'}
        for refs in [[], [ref, ref], [ref] * 9]:
            self.assertEqual(
                self.c.post('/api/author/preview', json=dict(self.scope, references=refs)).status_code,
                422,
            )
        self.assertEqual(
            self.c.post(
                '/api/author/preview',
                json=dict(self.scope, references=[ref], sources=['sample-projects']),
            ).status_code,
            422,
        )
        self.assertFalse(self.c.get('/api/jobs').json()['jobs'])

    def test_fingerprint_outline_and_snapshot_after_restart(self):
        self.seed()
        job = self.start()
        self.assertEqual(job['status'], 'awaiting')
        self.assertEqual(self.c.delete('/api/knowledge/' + self.sid).status_code, 409)
        self.assertEqual(
            self.c.post(
                '/api/author/start',
                json=dict(
                    self.request,
                    request_id=uuid4().hex,
                    references=self.scope['references'][::-1],
                ),
            ).status_code,
            409,
        )
        outline = job['steps'][0]['content']
        chapter = outline['sections'][0]
        for keys in [['q9'], [], ['q1', 'q1']]:
            self.assertEqual(
                self.submit(job, outline={'sections': [dict(chapter, cites=keys)]}).status_code,
                422,
            )
        self.submit(job, 'outline').raise_for_status()
        self.clients.close()
        self.open()
        self.assertEqual(self.wait()['outline'], outline)
        self.submit(self.wait()).raise_for_status()
        done = self.wait()
        self.assertEqual(done['status'], 'completed', done)
        self.assertEqual(len(done['steps']), 5)
        self.assertIn('工作日', done['steps'][1]['content']['focus'])
        doc = self.c.get('/api/reports/' + done['doc_id']).json()
        self.assertEqual(doc['citations'], job['snapshot']['citations'])
        self.assertEqual(doc['blocks'][0]['cites'], ['q1', 'q2'])
        self.assertNotIn('PRIVATE', str(doc))
        self.assertFalse(self.packets)

    def test_quote_consent_is_scoped_and_renewed_for_retry(self):
        self.seed()
        job = self.start('ai')
        self.assertEqual(job['status'], 'awaiting', job)
        self.assertEqual(set(self.packets[0][1]), {'brief'})
        self.assertNotIn('工作日', str(self.packets))
        job['steps'][0]['content']['sections'][0]['cites'] = ['q1']
        for invalid in [False, 'true', 1]:
            self.assertEqual(self.submit(job, share_quotes=invalid).status_code, 422)
        self.assertEqual(len(self.packets), 1)
        self.failing = True
        self.submit(job, share_quotes=True).raise_for_status()
        failed = self.wait()
        self.assertEqual(failed['stage'], 'checker')
        self.assertEqual(self.submit(failed, 'retry').status_code, 422)
        self.failing = False
        self.submit(failed, 'retry', share_quotes=True).raise_for_status()
        done = self.wait()
        self.assertEqual(done['status'], 'completed')
        self.assertEqual(
            [r for r, _ in self.packets],
            ['planner', 'data', 'writer', 'checker', 'checker', 'checker', 'manager'],
        )
        first, unused = self.scope['references']
        for role, packet in self.packets[1:]:
            if role in ('checker', 'manager'):
                self.assertIn('〔引1〕“' + first['quote'] + '”', packet['candidate'][0]['text'])
            self.assertEqual(packet['excerpts'], {'q1': first['quote']})
            self.assertNotIn(unused['quote'], str(packet))
            self.assertNotIn('q2', str(packet))
        for secret in [
            'PRIVATE',
            '内部.md',
            '办法.txt',
            '其余资料',
            '后文仅本地',
            first['id'],
            self.sid,
        ]:
            self.assertNotIn(secret, str(self.packets))
        doc = self.c.get('/api/reports/' + done['doc_id']).json()
        self.assertEqual(list(doc['citations']), ['q1'])
        self.assertNotIn(unused['quote'], str(doc))

    def test_revision_pool_export_and_restore(self):
        self.seed()
        self.submit(self.start()).raise_for_status()
        url = '/api/reports/' + self.wait()['doc_id']
        doc = self.c.get(url).json()
        block = doc['blocks'][0]
        edit = {
            'version': 1,
            'title': doc['title'],
            'status': 'draft',
            'blocks': [block],
        }
        for invalid in [
            dict(block, cites=['q5']),
            dict(block, cites=['q1', 'q1']),
            dict(block, citations={'q1': '伪造'}),
        ]:
            self.assertEqual(self.c.put(url, json=dict(edit, blocks=[invalid])).status_code, 422)
        updated = self.c.put(
            url, json=dict(edit, blocks=[dict(block, cites=['q2'], text='人工核查。')])
        ).json()
        self.assertEqual(updated['version'], 2)
        self.assertNotIn('〔引1〕', updated['markdown'])
        self.assertEqual(self.c.get(url + '?version=1').json()['blocks'], doc['blocks'])
        for v in (1, 2):

            def export(ext, version=v):
                resp = self.c.get(url + f'/export/{ext}?version={version}')
                resp.raise_for_status()
                return io.BytesIO(resp.content)

            texts = [
                export('md').getvalue().decode(),
                '\n'.join(p.text for p in Document(export('docx')).paragraphs),
                '\n'.join(p.extract_text() for p in PdfReader(export('pdf')).pages),
            ]
            for text in texts:
                self.assertEqual('〔引1〕' in text, v == 1)
                self.assertIn('〔引2〕', text)
                self.assertIn('文档出处', text)
                self.assertIn('第', text)
                self.assertNotIn('PRIVATE', text)
        restored = self.c.put(url, json=dict(edit, version=2)).json()
        self.assertEqual(restored['markdown'], doc['markdown'])

    def test_inert_imported_markup_and_unicode(self):
        self.upload('前文📍![图](https://invalid.test) <script> **重点** & 正文').raise_for_status()
        row = self.query('重点')['items'][0]
        self.scope['references'] = [{'id': row['id'], 'quote': row['text'][3:]}]
        job = self.start()
        self.assertEqual(job['snapshot']['citations']['q1']['start'], 3)
        self.submit(job).raise_for_status()
        doc = self.c.get('/api/reports/' + self.wait()['doc_id']).json()
        for marker in ['<script>', '![图]', '**重点**']:
            self.assertNotIn(marker, doc['markdown'])
            self.assertIn(marker, doc['citations']['q1']['text'])
