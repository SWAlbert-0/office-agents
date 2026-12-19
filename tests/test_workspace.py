"""End-to-end local workspace contracts. No user storage or model service is used."""
import io
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote

from docx import Document
from fastapi.testclient import TestClient
from pypdf import PdfReader

from office_api.main import create_app
from office_api.store import Store
from office_flow.gateway import Gateway
from office_flow.revision import valid_proposal
from office_tools import collect, render, check
from tests.test_datasets import _workbook
from tests.test_workbench import model_reply


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        Path('.runtime').mkdir(exist_ok=True)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir='.runtime'))).resolve()
        self.enterContext(patch.dict(os.environ, OFFICE_TEAM_DIR=str(self.root / 'gateway')))
        self.enterContext(patch.object(Gateway, '_call', side_effect=AssertionError('unexpected model request')))
        self.c = self.enterContext(TestClient(create_app(data_dir=self.root / 'data')))
        self.scope = dict(department='技术部', period='2026Q2', sources=['sample-attendance', 'sample-projects'])
        self.plan = dict(self.scope, title='工作报告', blocks=[
            dict(key='attendance', heading='人员出勤'), dict(key='projects', heading='交付进度'),
            dict(key='next', heading='计划', text='下期出勤率目标为 99%。')])

    def create(self, plan=None):
        response = self.c.post('/api/reports', json=plan or self.plan)
        self.assertEqual(response.status_code, 200, response.text)
        self.url = '/api/reports/' + response.json()['id']
        return self.c.get(self.url).json()

    def upload(self, content, mapping=None, kind='services', filename='月度.csv'):
        params = dict(filename=filename, kind=kind)
        if mapping is not None:
            params['mapping'] = json.dumps(mapping, ensure_ascii=False)
        return self.c.post('/api/sources/' + ('preview' if mapping is None else 'import'),
                           params=params, content=content, headers={'content-type': 'application/octet-stream'})

    def wait(self, task):
        for _ in range(150):
            result = self.c.get('/api/tasks/' + task).json()
            if result['status'] in ('completed', 'failed'):
                return result
            time.sleep(.025)
        self.fail('task did not settle')

    def test_setup_samples_examples_and_summary_privacy(self):
        data = self.c.get('/api/workspace').json()
        self.assertEqual(len(data['datasets']), 4)
        for s in data['datasets']:
            self.assertNotIn('records', s)
            example = self.c.get('/api/examples/' + s['kind'])
            self.assertEqual(self.upload(example.content).json()['count'], s['count'])
        self.assertEqual(self.c.delete('/api/sources/sample-services').status_code, 422)
        self.assertEqual(self.c.get('/api/reports/missing').status_code, 404)
        self.create()
        report = self.c.get('/api/workspace').json()['reports'][0]
        self.assertFalse({'evidence', 'blocks', 'markdown', 'history'} & report.keys())

    def test_xlsx_mapping_and_import_failures(self):
        body = _workbook()
        # The sparse workbook has an empty row 3. Preview preserves its position for error reporting.
        preview = self.upload(body, filename='业务.xlsx').json()
        self.assertEqual(preview['count'], 3)
        self.assertFalse(any(preview['rows'][1]))
        mapping = dict(department='部门', date='日期', count='服务量')
        self.assertEqual(self.upload(body, mapping, filename='业务.xlsx').json()['count'], 2)
        self.assertEqual(self.upload(body, dict(mapping, count='日期'), filename='业务.xlsx').status_code, 422)
        self.assertEqual(self.upload(b'x' * (2097152 + 1)).status_code, 413)
        self.assertEqual(self.upload(b'fake', filename='../bad.csv').status_code, 422)
        self.assertEqual(self.upload('部门,日期,服务量\n甲,2026-01,=1+1'.encode()).status_code, 422)
        self.assertEqual(len(self.c.get('/api/workspace').json()['datasets']), 5)

    def test_department_prior_year_and_source_protection(self):
        src = '团队,月份,办理量\n后勤,2025-12,38\n后勤,2026-01,40\n市场,2026-01,1000'.encode()
        mapping = dict(department='团队', date='月份', count='办理量')
        sid = self.upload(src, mapping).json()['id']
        scope = dict(department='后勤', period='2026-01', sources=[sid])
        entry = self.c.post('/api/analysis', json=scope).json()['services']
        self.assertEqual(entry['metrics'][0]['value'], 40)
        self.assertIn('增加 2 次', entry['comparison'])
        self.assertEqual(entry['count'], 1)
        doc = self.create(dict(scope, title='月报', blocks=[dict(key='services', heading='服务量')]))
        self.assertEqual(doc['evidence']['services'], entry)
        self.assertEqual(self.c.delete('/api/sources/' + sid).status_code, 409)
        other = self.upload(src.replace(b'40', b'10'), mapping).json()['id']
        self.assertEqual(self.c.delete('/api/sources/' + other).status_code, 200)
        self.assertEqual(self.c.get(self.url).json()['markdown'], doc['markdown'])

    def test_paged_source_and_filtered_analysis(self):
        raw = '部门,日期,次数\n' + '甲,2025-01,3\n' * 51 + '乙,2025-05,9\n'
        source = self.upload(raw.encode(), dict(department='部门', date='日期', count='次数')).json()
        base = '/api/sources/' + source['id'] + '?department=甲&period=2025Q1'
        self.assertEqual(len(self.c.get(base).json()['rows']), 50)
        self.assertEqual(len(self.c.get(base + '&offset=50').json()['rows']), 1)
        self.assertEqual(self.c.get(base).json()['count'], 51)

    def test_invalid_scope_or_forged_evidence(self):
        for change in [dict(period='2026'), dict(period='2026Q7'), dict(department='其他'),
                       dict(sources=['sample-projects'] * 2), dict(blocks=self.plan['blocks'][1:]),
                       dict(blocks=self.plan['blocks'] * 2), dict(evidence={'fake': 1})]:
            with self.subTest(change=change):
                self.assertEqual(self.c.post('/api/reports', json=self.plan | change).status_code, 422)
        self.assertEqual(self.c.get('/api/workspace').json()['reports'], [])

    def test_order_concurrency_final_lock_and_restore(self):
        first = self.create()
        self.assertLess(first['markdown'].index('人员出勤'), first['markdown'].index('交付进度'))
        self.assertIn('当月应到与实到相差 5 人日', first['markdown'])
        self.assertIn('本期应到与实到相差 12 人日', first['markdown'])
        self.assertEqual([c['blocking'] for c in first['checks']], [False])
        update = dict(title='工作报告二稿', blocks=list(reversed(first['blocks'])), version=1, status='review')
        preview = self.c.post(self.url + '/preview', json=update).json()
        self.assertEqual(self.c.get(self.url).json()['version'], 1)
        second = self.c.put(self.url, json=update).json()
        self.assertEqual(preview['markdown'], second['markdown'])
        self.assertEqual(self.c.put(self.url, json=update).status_code, 409)
        update.update(version=2, status='final')
        self.assertEqual(self.c.put(self.url, json=update).json()['status'], 'final')
        update.update(version=3)
        self.assertEqual(self.c.put(self.url, json=update).status_code, 409)
        update.update(status='draft', blocks=first['blocks'], title=first['title'])
        restored = self.c.put(self.url, json=update).json()
        self.assertEqual([v['version'] for v in restored['history']], [4, 3, 2, 1])
        self.assertEqual(restored['markdown'], first['markdown'])
        self.assertEqual(self.c.get(self.url + '?version=2').json()['markdown'], second['markdown'])

    def test_block_empty_and_warn_contradictions_without_blocking_goals(self):
        self.plan['blocks'][-1]['text'] = ''
        first = self.create()
        update = dict(title='新稿', blocks=first['blocks'], version=1, status='final')
        self.assertEqual(self.c.put(self.url, json=update).status_code, 422)
        update['blocks'][-1]['text'] = '本期全部项目均已完成。'
        self.assertIn('仍有项目未完成', self.c.post(self.url + '/preview', json=update).json()['checks'][0]['message'])
        update['blocks'][-1]['text'] = '下期目标是全部项目完成，出勤率提高到 99%。'
        self.assertEqual(self.c.put(self.url, json=update).json()['status'], 'final')

    def test_template_has_no_past_text(self):
        payload = dict(name='月报', blocks=self.plan['blocks'])
        self.assertEqual(self.c.post('/api/templates', json=payload).status_code, 200)
        self.assertEqual(self.c.post('/api/templates', json=payload).status_code, 409)
        template = self.c.get('/api/workspace').json()['templates'][0]
        self.assertEqual([b['key'] for b in template['blocks']], ['attendance', 'projects', 'next'])
        self.assertTrue(all(b.keys() == {'key', 'heading'} for b in template['blocks']))

    def test_versioned_download_and_export_retry(self):
        first = self.create()
        self.c.put(self.url, json=dict(title='新标题', blocks=first['blocks'], version=1, status='review'))
        url = self.url + '/export/'
        with patch('office_api.workspace.export_docx', side_effect=RuntimeError('internal error')):
            failure = self.c.get(url + 'docx?version=1')
            self.assertEqual(failure.status_code, 500)
            self.assertNotIn('internal', failure.text)
        word = self.c.get(url + 'docx?version=1')
        self.assertIn('工作报告_v1.docx', unquote(word.headers['content-disposition']))
        self.assertEqual(len(Document(io.BytesIO(word.content)).tables), 2)
        pdf = PdfReader(io.BytesIO(self.c.get(url + 'pdf?version=1').content))
        self.assertIn('97.37', ''.join(p.extract_text() for p in pdf.pages))
        self.assertEqual(first['markdown'].encode(), self.c.get(url + 'md?version=1').content)
        self.assertEqual(self.c.get(url + 'txt').status_code, 404)
        self.assertEqual(self.c.get('/api/workspace').json()['jobs'], [])

    def test_agent_proposal_privacy_consent_duplicate_and_receipts(self):
        source = '部门,月份,编号,评分\n客服,2026-12,PRIVATE_ID_1,5\n客服,2026-12,PRIVATE_ID_2,3'
        sid = self.upload(source.encode(), dict(department='部门', date='月份', id='编号', score='评分'), 'surveys').json()['id']
        first = self.create(dict(department='客服', period='2026-12', title='分析', sources=[sid],
                                 blocks=[dict(key='surveys', heading='反馈', text='保留原文'),
                                         dict(key='other', heading='备注', text='PRIVATE_NOTE')]))
        req = dict(key='surveys', version=1, instruction='明确回访措施', consent=False)
        self.assertEqual(self.c.post(self.url + '/assist', json=req).status_code, 422)
        self.assertEqual(self.c.get('/api/workspace').json()['jobs'], [])
        req['consent'] = True
        packets = []
        gate = threading.Event()

        def relay(gateway, agent, key, prompt):
            if 'Reply READY only' in prompt:
                return 'READY'
            gate.wait(4)
            request = json.loads(prompt[prompt.index('{'):])
            target = request['sessionKey'].split(':')[1]
            name = request['message'].split('Use read on ')[1].split(' ')[0]
            packet = json.loads((gateway.root / target / name).read_text(encoding='utf8'))
            packets.append((target, packet['data']))
            result = dict(planner='surveys|核对有效样本', data='仅使用有效问卷', writer='建议跟进低分评价。',
                          checker='PASS', manager='ACCEPT')[target]
            return json.dumps(dict(receipt=packet['receipt'], result=result))

        with patch.object(Gateway, '_call', relay):
            tid = self.c.post(self.url + '/assist', json=req).json()['id']
            duplicate = self.c.post(self.url + '/assist', json=req).json()['id']
            gate.set()
            result = self.wait(tid)
        self.assertEqual(duplicate, tid)
        self.assertEqual(result['status'], 'completed', result)
        self.assertNotIn('files', result)
        self.assertNotIn('PRIVATE_', str(packets))
        self.assertEqual([p[0] for p in packets], ['planner', 'data', 'writer', 'checker', 'manager'])
        self.assertEqual(packets[-1][1]['brief']['original'], '保留原文')
        self.assertEqual(packets[-1][1]['proposal'], result['markdown'])
        self.assertIn('50%', packets[-1][1]['facts']['surveys']['headline'])
        self.assertEqual(self.c.get(self.url).json(), first)
        self.assertEqual(self.c.get('/api/tasks').json(), [])
        self.assertEqual(self.c.get('/api/workspace').json()['jobs'][0]['id'], tid)
        timings = [e['details'] for e in result['events'] if e.get('details', {}).get('kind') == 'received']
        self.assertEqual(len(timings), 5)
        self.assertTrue(all(e['prepare_ms'] >= 0 and e['relay_ms'] >= 0 for e in timings))

    def test_notes_follow_versions_and_remain_out_of_exports(self):
        self.plan['blocks'][-1]['text'] = '### 跟进事项\n**复核**排班\n- 归档\n\n| 职责 | 内容 |\n| --- | --- |\n| 负责人 | 月末核查 |'
        initial = self.create()
        block = initial['blocks'][-1]
        self.assertNotIn('comments', block)
        block['comments'] = [dict(id='n-1', message='PRIVATE_COMMENT', anchor=dict(start=block['text'].index('复核'), quote='复核')),
                             dict(id='n-2', message='PRIVATE_NOTE', detached='PRIVATE_QUOTE')]
        payload = dict(title='工作报告', blocks=initial['blocks'], status='review', version=1)
        preview = self.c.post(self.url + '/preview', json=payload).json()
        self.assertTrue(any('2 条批注' in c['message'] and not c['blocking'] for c in preview['checks']))
        self.assertEqual(preview['markdown'], initial['markdown'])
        self.assertNotIn('comments', self.c.get(self.url).json()['blocks'][-1])
        saved = self.c.put(self.url, json=payload).json()
        self.assertEqual(saved['blocks'][-1]['comments'][1]['detached'], 'PRIVATE_QUOTE')
        block['comments'][0]['resolved'] = True
        final = self.c.put(self.url, json=dict(payload, status='final', version=2)).json()
        self.assertTrue(final['blocks'][-1]['comments'][0]['resolved'])
        previous = self.c.get(self.url + '?version=2').json()
        self.assertEqual(previous, {**saved, 'history': previous['history']})
        restored = self.c.put(self.url, json=dict(payload, status='draft', version=3, blocks=previous['blocks'])).json()
        self.assertEqual(restored['blocks'], saved['blocks'])
        self.assertEqual(self.c.post('/api/templates', json=dict(name='新模板', blocks=restored['blocks'])).status_code, 200)
        self.assertNotIn('PRIVATE_', str(self.c.get('/api/workspace').json()))
        url = self.url + '/export/'
        word = Document(io.BytesIO(self.c.get(url+'docx').content))
        self.assertEqual(len(word.tables), 3)
        self.assertEqual(word.tables[-1].cell(1, 1).text, '月末核查')
        pdf = PdfReader(io.BytesIO(self.c.get(url+'pdf').content))
        for content in [self.c.get(url+'md').text, word._element.xml, ''.join(p.extract_text() for p in pdf.pages)]:
            self.assertNotIn('PRIVATE_', content)
            self.assertIn('月末核查', content)

    def test_notes_validate_ids_lengths_and_offsets(self):
        first = self.create()
        note = dict(id='n', message='待查', anchor=dict(start=0, quote='下期'))
        for comments, code in [([note, note], 422), ([dict(note, detached='旧文')], 422),
                               ([dict(note, message='  ')], 422), ([dict(note, message='x'*1001)], 422),
                               ([dict(note, resolved=1)], 422), ([dict(note, id=str(i)) for i in range(41)], 422),
                               ([dict(note, anchor=dict(start=1, quote='下期'))], 409)]:
            first['blocks'][-1]['comments'] = comments
            response = self.c.put(self.url, json=dict(title='报告', blocks=first['blocks'], status='draft', version=1))
            self.assertEqual(response.status_code, code, response.text)
        self.assertEqual(self.c.get(self.url).json()['version'], 1)

    def test_selected_job_scope_deduplication_and_recovery(self):
        text = '📎 PRIVATE_CONTEXT 要核对；**要核对**。PRIVATE_AFTER'
        self.plan['blocks'][-1].update(text=text, comments=[dict(id='n', message='PRIVATE_COMMENT')])
        initial = self.create()
        selected = dict(start=text.rindex('要核对'), quote='要核对')
        req = dict(key='next', version=1, consent=True, instruction='将动作具体化', selection=selected)
        url = self.url + '/assist'
        for change, status in [({'consent':'true'},422), ({'consent':False},422),
                               ({'selection':dict(selected, start=selected['start']+1)},409),
                               ({'selection':dict(selected, start=True)},422), ({'version':2},409)]:
            self.assertEqual(self.c.post(url, json={**req, **change}).status_code, status)
        self.assertFalse(self.c.get('/api/workspace').json()['jobs'])
        packets = []
        gate = threading.Event()

        def relay(sender, target, title, instruction, data, validate):
            gate.wait(5)
            packets.append(data)
            result = dict(planner='attendance|安排复核', data='只润色', writer='逐项核对排班', checker='PASS', manager='ACCEPT')[target]
            self.assertTrue(validate(result))
            return result

        with patch.object(Gateway, 'relay', side_effect=relay):
            tid = self.c.post(url, json=req).json()['id']
            try:
                self.assertEqual(self.c.post(url, json=req).json()['id'], tid)
                for change in [dict(selection=dict(selected, start=text.index('要核对'))), dict(instruction='更简短'), dict(selection=None)]:
                    self.assertEqual(self.c.post(url, json={**req, **change}).status_code, 409)
            finally:
                gate.set()
            result = self.wait(tid)
        self.assertEqual(result['status'], 'completed', result)
        self.assertEqual(result['selection'], selected)
        self.assertEqual(result['markdown'], '逐项核对排班')
        self.assertEqual(len(packets), 5)
        self.assertNotIn('PRIVATE_', str(packets))
        self.assertEqual(packets[-1]['brief']['original'], '要核对')
        self.assertEqual(self.c.get(self.url).json(), initial)
        self.assertEqual(len(self.c.get('/api/workspace').json()['jobs']), 1)

    def test_proposals_limit_size_and_protect_manual_tables(self):
        selected = dict(start=0, quote='字')
        for candidate in ['**强调**', '两\n行', 'a|b', '### 标题', '<b>', '1. 编号', '```', '  ']:
            self.assertFalse(valid_proposal('字', selected, candidate))
        self.assertFalse(valid_proposal('字'*6000, selected, '两个'))
        table = '| 事项 | 日期 |\n| --- | --- |\n| 复核 | 周五 |'
        self.assertFalse(valid_proposal(table, None, '只保留段落'))
        self.assertFalse(valid_proposal(table, None, table.replace('周五','周四')))
        self.assertTrue(valid_proposal(table, None, '补充说明\n'+table))

    def test_pre_selection_schema_migration(self):
        legacy = Store(self.root / 'legacy')
        legacy.root.mkdir()
        with legacy.connection(write=True) as db:
            db.execute('CREATE TABLE tasks (id TEXT PRIMARY KEY, prompt TEXT, scenario TEXT, status TEXT, created_at TEXT, markdown TEXT, error TEXT, doc_id TEXT, base INTEGER, section TEXT)')
            db.execute("INSERT INTO tasks VALUES ('old','改写','studio','completed','2026','旧稿',NULL,'id',1,'next')")
        legacy.start()
        legacy.start()
        self.assertEqual(legacy.tasks('old')[0]['markdown'], '旧稿')
        self.assertNotIn('selection', legacy.tasks('old')[0])
        with legacy.connection() as db:
            self.assertIn('selection', {r['name'] for r in db.execute('PRAGMA table_info(tasks)')})

    def test_stale_at_enqueue_is_rejected(self):
        first = self.create()
        self.c.put(self.url, json=dict(title='新版本', status='draft', blocks=first['blocks'], version=1)).raise_for_status()
        result = Store(self.root/'data').submit('核对', 'studio', doc_id=first['id'], base=1, section='next')
        self.assertEqual(result, {'stale':True})
        self.assertFalse(self.c.get('/api/workspace').json()['jobs'])

    def test_failed_revision_and_stale_request_keep_original(self):
        first = self.create()
        req = dict(key='next', version=2, instruction='保留事实', consent=True)
        self.assertEqual(self.c.post(self.url + '/assist', json=req).status_code, 409)
        req['version'] = 1
        def reject(sender, target, title, instruction, data, validate):
            return dict(planner='attendance|查看缺勤', data='核算通过', writer='建议按月核查。', checker='REJECT 需更具体')[target]
        with patch.object(Gateway, 'relay', side_effect=reject):
            task = self.wait(self.c.post(self.url + '/assist', json=req).json()['id'])
        self.assertEqual(task['status'], 'failed')
        self.assertIn('两轮', task['error'])
        self.assertEqual(self.c.get(self.url).json(), first)

    def test_quick_copy_is_idempotent(self):
        with patch.object(Gateway, '_call', model_reply):
            task = self.wait(self.c.post('/api/tasks', json=dict(prompt='技术部第二季度工作汇报')).json()['id'])
        endpoint = '/api/reports/from-task/' + task['id']
        copy = self.c.post(endpoint).json()
        self.assertEqual(copy, self.c.post(endpoint).json())
        doc = self.c.get('/api/reports/' + copy['id']).json()
        self.assertEqual(doc['source_task'], task['id'])
        self.assertIn('588', doc['markdown'])
        self.assertFalse(doc['evidence'])
        self.assertEqual(self.c.get('/api/tasks/' + task['id']).json(), task)

    def test_quick_manager_rejection_and_full_input(self):
        packets = {}
        def reject(sender, target, title, instruction, data, validate):
            packets[target] = data
            if target == 'data':
                self.assertFalse(validate('80/100=80%'))
            return dict(planner='行政服务满意度、服务办理情况', data='8/10=80%',
                        writer=data.get('verified_report'), checker='PASS', manager='REJECT 要求未覆盖')[target]
        with patch.object(Gateway, 'relay', side_effect=reject), patch.object(Gateway, 'parse_request', return_value='行政部'):
            task = self.wait(self.c.post('/api/tasks', json=dict(prompt='行政部第一季度汇报')).json()['id'])
        self.assertEqual(task['status'], 'failed')
        self.assertNotIn('files', task)
        self.assertEqual(packets['manager']['draft'], packets['checker']['draft'])
        self.assertEqual(packets['manager']['request'], '行政部第一季度汇报')
        self.assertEqual(packets['manager']['formats'], ['Markdown'])
        self.assertEqual(len(packets['data']['records']), 11)

    def test_quick_equivalent_wording_and_contradictions(self):
        for key, before, after, claims in [
            ('tech', '出勤率 98%', '出勤率为 98%', ['项目均已完成', '全员满勤', '尚无任何成果']),
            ('admin', '其中满意 8 份', '其中 8 份满意', ['用户全部满意', '没有收到空白问卷', '未提供行政服务'])
        ]:
            data = collect(key)
            source = render(key, data)
            self.assertEqual(check(key, data, source.replace(before, after)), [])
            for claim in claims:
                self.assertTrue(check(key, data, source.replace('## ', claim + '。\n## ', 1)))
