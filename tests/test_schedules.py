"""Real app, temporary local inputs and controlled calendar. No gateway required."""

import json
import secrets
import sqlite3
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from office_api import schedules
from office_api.main import create_app
from office_api.store import Store
from office_flow.gateway import Gateway
from office_flow.revision import suggest
from office_tools import cycles
from tests.test_datasets import _workbook

LEDGER = (
    '部门,日期,服务量\n甲部,2025-03-01,120\n甲部,2026-02-01,100\n甲部,2026-03-01,75\n乙部,2026-03-01,819\n'
)
MAPPING = {'department': '部门', 'date': '日期', 'count': '服务量'}
RULES = {
    'hour': 9,
    'active': False,
    'threshold': 20,
    'targets': {'services': 100},
    'focus': '请核实节假日开放时间。',
}


class CalendarTest(unittest.TestCase):
    def test_iso_boundaries(self):
        for before, after in [
            ('2020-W53', '2021-W01'),
            ('2026-W53', '2027-W01'),
            ('2025-W52', '2026-W01'),
            ('2025-12', '2026-01'),
            ('2026Q4', '2027Q1'),
        ]:
            self.assertEqual(cycles.advance(before), after)
            self.assertEqual(cycles.advance(after, -1), before)
        self.assertEqual(cycles.due('2026-W01', 9).isoformat(), '2026-01-05T09:00:00+08:00')
        self.assertEqual(cycles.due('2024-02', 0).isoformat(), '2024-03-01T00:00:00+08:00')
        for period in ('2025-W53', '2026-W00', '2026-13', '2026Q0', 'abcd', '2026-1'):
            with self.assertRaises(ValueError):
                cycles.start(period)

    def test_zero_missing_and_rounded_deltas(self):
        self.assertIsNone(cycles.change(1, 0, False))
        self.assertIsNone(cycles.change(0, None, True))
        self.assertEqual(cycles.change(90.15, 91.95, True), -1.8)
        self.assertEqual(cycles.change(1, 32, False), -96.88)
        self.assertEqual(cycles.change(35, 32, False), 9.38)

    def test_month_precision(self):
        for date in ('202601', '2026-01', '2026年1月', '2026.1', '2026/01'):
            self.assertFalse(cycles.day_precision({'headers': ['日期'], 'rows': [[''], [date]]}, MAPPING))
        self.assertTrue(
            cycles.day_precision({'headers': ['日期'], 'rows': [['20260101'], ['2026年1月2日']]}, MAPPING)
        )


class Fixture(unittest.TestCase):
    team = False

    def setUp(self):
        Path('.runtime').mkdir(exist_ok=True)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir='.runtime'))).resolve()
        self.store = Store(self.root, team=self.team)
        self.gateway = self.enterContext(patch.object(Gateway, '_call', side_effect=AssertionError('remote')))
        self.addCleanup(self.gateway.assert_not_called)
        self.clock = self.enterContext(
            patch('office_api.schedules.clock', return_value=datetime(2026, 4, 1, 8, tzinfo=cycles.CHINA))
        )
        self.app = create_app(data_dir=self.root, team=self.team)
        self.server = self.enterContext(ExitStack())
        self.client = self.server.enter_context(TestClient(self.app))

    def upload(
        self,
        text=LEDGER,
        fid=None,
        version=1,
        kind='services',
        name='办理台账',
        mapping=MAPPING,
        filename='窗口.csv',
        client=None,
    ):
        route = f'/api/feeds/{fid}/upload' if fid else '/api/feeds/upload'
        params = (
            {'version': version}
            if fid
            else {'settings': json.dumps({'name': name, 'kind': kind, 'mapping': mapping})}
        )
        return (client or self.client).post(
            route,
            params={'filename': filename, **params},
            content=text.encode() if isinstance(text, str) else text,
            headers={'Content-Type': 'application/octet-stream'},
        )

    def create(self, ids=None, **kwargs):
        if ids is None:
            ids = [self.upload().raise_for_status().json()['id']]
        data = (
            RULES | {'name': '窗口服务月报', 'department': '甲部', 'period': '2026-03', 'feeds': ids} | kwargs
        )
        self.url = (
            '/api/schedules/' + self.client.post('/api/schedules', json=data).raise_for_status().json()['id']
        )
        return self.get()

    def get(self):
        return self.client.get(self.url).raise_for_status().json()

    def execute_plan(self, plan):
        return self.client.post(self.url + '/run', json={k: plan[k] for k in ('version', 'period')})

    def tick(self, month=4, hour=9):
        self.clock.return_value = datetime(2026, month, 1, hour, tzinfo=cycles.CHINA)
        schedules.tick(self.store)

    def report(self, did):
        return self.client.get('/api/reports/' + did).raise_for_status().json()


class ScheduleTest(Fixture):
    def test_reuse_and_history(self):
        f = self.upload().json()
        self.assertFalse(self.upload(fid=f['id']).json()['changed'])
        self.assertEqual(self.upload(LEDGER.replace('服务量', '单价'), fid=f['id']).status_code, 422)
        self.assertEqual(self.upload(LEDGER.replace(',75', ',-1'), fid=f['id']).status_code, 422)
        second = self.upload('服务量,部门,日期\n33,甲部,2026-04-01', fid=f['id']).json()
        self.assertEqual(second['version'], 2)
        self.assertEqual(self.upload(fid=f['id']).status_code, 409)
        self.assertEqual(self.upload().status_code, 409)
        history = self.client.get('/api/feeds/' + f['id']).json()['history']
        self.assertEqual([r['count'] for r in history], [1, 4])
        self.assertEqual(self.client.delete('/api/sources/' + f['source']).status_code, 409)
        self.assertEqual(self.client.get('/api/sources/' + second['source']).json()['rows'][0]['count'], 33)

    def test_excel_refresh(self):
        f = self.upload(_workbook(), filename='服务.xlsx').raise_for_status().json()
        updated = (
            self.upload(_workbook(epoch='1'), fid=f['id'], filename='次月.xlsx').raise_for_status().json()
        )
        self.assertEqual(updated['version'], 2)
        self.assertNotEqual(updated['start'], f['start'])
        self.assertEqual(updated['mapping'], MAPPING)

    def test_preview_snapshot_and_manual_idempotency(self):
        p = self.create()
        m = p['preview']['metrics']['services']
        self.assertEqual(
            [m[k] for k in ['value', 'base', 'annual', 'mom', 'yoy', 'progress']],
            [75, 100, 120, -25, -37.5, 75],
        )
        self.assertEqual(len(m['alerts']), 2)
        self.assertEqual([x['value'] for x in m['points']], [None, None, None, None, 100, 75])
        job = self.execute_plan(p).raise_for_status().json()
        self.assertEqual(self.execute_plan(p).json()['doc'], job['doc'])
        old = self.report(job['doc'])
        self.assertIn('同比下降 37.5%', old['markdown'])
        self.assertNotIn('819', old['evidence']['services']['headline'])
        self.upload(LEDGER.replace(',75', ',91'), fid=p['feeds'][0]).raise_for_status()
        self.assertEqual(self.report(job['doc'])['markdown'], old['markdown'])
        self.assertEqual(self.get()['history'][0]['info']['metrics']['services'], m)
        self.assertEqual(self.execute_plan(self.get()).status_code, 409)
        self.assertEqual(len(self.client.get('/api/workspace').json()['reports']), 1)

    def test_rewrite_keeps_source_identity_local(self):
        plan = self.create()
        doc = self.report(self.execute_plan(plan).json()['doc'])
        source = plan['preview']['sources'][0]
        self.assertIn('快照 v1，文件指纹 ' + source['digest'][:10], doc['markdown'])
        self.assertTrue(any('实际值与计划目标' in c['message'] for c in doc['checks']))
        with patch.object(
            Gateway, 'relay', side_effect=['services|说明变化', '核实统计', '建议核对', 'PASS', 'ACCEPT']
        ) as relay:
            suggest('local_test', doc, 'services', '说明变化', lambda *a, **kw: None)
        packets = json.dumps([call.args[4] for call in relay.call_args_list], ensure_ascii=False)
        self.assertIn('环比下降 25%', packets)
        self.assertIn('逐月累加服务量', packets)
        for private in (
            source['digest'][:10],
            source['file'],
            source['id'],
            source['source'],
            plan['id'],
            '乙部',
        ):
            self.assertNotIn(private, packets)

    def test_backfilled_prior_period_is_disclosed_and_original_stays_frozen(self):
        p = self.create()
        march = self.execute_plan(p).json()['doc']
        replacement = LEDGER.replace(',75', ',80') + '甲部,2026-04-04,100\n'
        self.upload(replacement, fid=p['feeds'][0]).raise_for_status()
        self.tick(5)
        preview = self.get()['preview']['metrics']['services']
        self.assertEqual(preview['mom'], 25)
        self.assertIn('上期报告为 75次，本次台账重算为 80次', preview['alerts'][0])
        april = self.report(self.execute_plan(self.get()).json()['doc'])
        self.assertIn('环比采用重算值', april['evidence']['services']['comparison'])
        self.assertEqual(self.report(march)['evidence']['services']['metrics'][0]['value'], 75)
        current = self.client.get('/api/workspace').json()['datasets']
        self.assertEqual([r['edition']['version'] for r in current if 'edition' in r], [2])

    def test_manual_racing_scheduler_claims_only_one_period(self):
        p = self.create(active=True)
        self.clock.return_value = datetime(2026, 4, 1, 9, tzinfo=cycles.CHINA)
        with ThreadPoolExecutor(2) as pool:
            tick = pool.submit(schedules.tick, self.store)
            manual = pool.submit(self.execute_plan, p)
            tick.result()
            did = manual.result().raise_for_status().json()['doc']
        self.assertEqual([r['doc'] for r in self.get()['history']], [did])
        self.assertEqual(self.get()['period'], '2026-04')

    def test_concurrent_generation_and_rollback(self):
        p = self.create()
        with (
            patch('office_api.schedules._record', side_effect=RuntimeError('interrupt')),
            self.assertRaises(RuntimeError),
        ):
            self.execute_plan(p)
        self.assertEqual(self.client.get('/api/workspace').json()['reports'], [])
        self.assertEqual(self.get()['version'], 1)
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(self.execute_plan, [p, p]))
        self.assertEqual(len({r.raise_for_status().json()['doc'] for r in results}), 1)
        self.assertEqual(len(self.get()['history']), 1)
        self.assertEqual(len(self.client.get('/api/workspace').json()['reports']), 1)

    def test_follow_up_and_shape(self):
        p = self.create()
        for v, text in enumerate(['业务组周五复核。', '核查网点排班。'], 1):
            self.client.post(self.url + '/tasks', json={'version': v, 'text': text}).raise_for_status()
        self.assertEqual(self.execute_plan(p).status_code, 409)
        first = self.execute_plan(self.get()).json()['doc']
        doc = self.report(first)
        self.assertIn('业务组周五复核', doc['markdown'])
        doc['blocks'][0].update(heading='办理进度', text='手写的上期结论。')
        doc['blocks'].append({'key': 'next', 'heading': '本月分析', 'text': '旧的推论。'})
        self.client.put(
            '/api/reports/' + first, json={k: doc[k] for k in ['version', 'title', 'status', 'blocks']}
        ).raise_for_status()
        p = self.get()
        self.client.put(
            self.url + '/tasks/' + p['tasks'][0]['id'], json={'version': p['version'], 'done': True}
        ).raise_for_status()
        self.upload(LEDGER + '甲部,2026-04-01,105\n', fid=p['feeds'][0]).raise_for_status()
        self.tick(5)
        second = self.report(self.execute_plan(self.get()).json()['doc'])
        self.assertIn('核查网点排班', second['markdown'])
        for s in ('业务组周五复核', '手写的上期结论', '旧的推论'):
            self.assertNotIn(s, second['markdown'])
        self.assertEqual([b['heading'] for b in second['blocks']], ['办理进度', '跟进事项', '本月分析'])
        self.assertEqual(second['checks'][-1]['blocking'], True)
        self.assertEqual(self.get()['history'][0]['info']['previous'], {'doc': first, 'version': 2})

    def test_due_pause_retry_and_no_repeat(self):
        p = self.create(active=True)
        self.tick(hour=8)
        self.assertEqual(self.get()['history'], [])
        self.tick()
        self.tick()
        self.assertEqual(self.get()['period'], '2026-04')
        self.client.put(self.url, json=RULES | {'version': 2}).raise_for_status()
        self.tick(5)
        self.assertEqual(len(self.get()['history']), 1)
        self.client.put(self.url, json=RULES | {'version': 3, 'active': True}).raise_for_status()
        self.tick(5)
        self.tick(5)
        blocked = self.get()
        self.assertTrue(blocked['blocked'])
        self.assertEqual(blocked['history'][0]['tries'], 1)
        self.assertEqual(blocked['period'], '2026-04')
        self.upload(LEDGER + '甲部,2026-04-04,0\n', fid=p['feeds'][0]).raise_for_status()
        self.assertEqual(self.execute_plan(blocked).json()['state'], 'created')
        retried = self.get()
        self.assertEqual(retried['history'][0]['tries'], 2)
        self.assertEqual(retried['history'][0]['info']['metrics']['services']['value'], 0)
        self.assertEqual(retried['period'], '2026-05')

    def test_explicit_skip(self):
        self.create()
        args = {'version': 1, 'period': '2026-03'}
        self.assertEqual(self.client.post(self.url + '/skip', json=args).status_code, 422)
        self.client.post(self.url + '/skip', json=args | {'reason': '网点停业'}).raise_for_status()
        self.assertEqual(self.client.post(self.url + '/run', json=args).status_code, 409)
        self.assertEqual(self.get()['period'], '2026-04')
        self.assertEqual(self.get()['history'][0]['message'], '网点停业')

    def test_zero_denominator_and_missing_quarter(self):
        f = self.upload(LEDGER.replace(',100', ',0')).json()
        p = self.create([f['id']])
        self.assertIsNone(p['preview']['metrics']['services']['mom'])
        self.assertIn('基数为零', self.report(self.execute_plan(p).json()['doc'])['markdown'])
        p = self.create([f['id']], name='季报', period='2026Q1')
        self.assertIn('2026-01', p['missing'])
        self.assertEqual(self.execute_plan(p).json()['state'], 'blocked')

    def test_weekly_and_drill_down(self):
        f = self.upload(
            '部门,日期,服务量\n甲部,2025-12-28,909\n甲部,2025-12-29,20\n甲部,2026-01-04,35\n甲部,2026-01-05,999'
        ).json()
        p = self.create([f['id']], period='2026-W01')
        doc = self.report(self.execute_plan(p).json()['doc'])
        self.assertEqual(doc['evidence']['services']['metrics'][0]['value'], 55)
        self.assertIn('覆盖 2 天', doc['markdown'])
        self.assertIn('2025-12-29 至 2026-01-04', doc['markdown'])
        self.assertEqual(self.get()['period'], '2026-W02')
        rows = self.client.get('/api/sources/' + f['source'], params={'period': '2026-W01'}).json()
        self.assertEqual(rows['count'], 2)
        self.upload('部门,日期,服务量\n甲部,2026-01,999', fid=f['id']).raise_for_status()
        self.assertIn('逐日', self.get()['missing'])
        self.assertEqual(self.execute_plan(self.get()).json()['state'], 'blocked')

    def test_multiple_categories(self):
        attendance = self.upload(
            '部门,日期,应到,实到\n甲部,2026-02,100,95\n甲部,2026-03,100,90',
            kind='attendance',
            name='考勤',
            mapping={'department': '部门', 'date': '日期', 'expected': '应到', 'attended': '实到'},
        ).json()
        survey = self.upload(
            '部门,日期,编号,评分\n甲部,2026-03,a,4\n甲部,2026-03,b,\n甲部,2026-03,c,2',
            kind='surveys',
            name='评价',
            mapping={'department': '部门', 'date': '日期', 'id': '编号', 'score': '评分'},
        ).json()
        project = self.upload(
            '部门,日期,编号,名称,状态\n甲部,2026-03,a,事项一,已完成\n甲部,2026-03,b,事项二,未开始',
            kind='projects',
            name='进度',
            mapping={'department': '部门', 'date': '日期', 'id': '编号', 'name': '名称', 'status': '状态'},
        ).json()
        ids = [x['id'] for x in (attendance, survey, project, self.upload().json())]
        p = self.create(ids, targets={'attendance': 95.5, 'projects': 2}, threshold=5)
        m = p['preview']['metrics']
        self.assertEqual(m['surveys']['value'], 50)
        self.assertIn('空白评分', str(m['surveys']['alerts']))
        self.assertEqual(m['attendance']['mom'], -5)
        self.assertEqual(m['projects']['value'], 1)
        self.assertIn('5个百分点', str(m['attendance']['alerts']))
        self.assertEqual(len(self.report(self.execute_plan(p).json()['doc'])['evidence']), 4)

    def test_invalid_frequency_and_targets(self):
        f = self.upload(LEDGER.replace('2025-03-01', '2025-03')).json()
        data = RULES | {'feeds': [f['id']], 'name': '测试', 'period': '2026-03', 'department': '甲部'}
        for update in (
            {'period': '2025-W53'},
            {'period': '2026-W03'},
            {'period': '2026-13'},
            {'targets': {'services': 3.5}},
            {'targets': {'projects': 4}},
            {'threshold': 0},
            {'hour': 24},
            {'active': 'true'},
            {'feeds': [f['id']] * 2},
            {'owner': 'x'},
        ):
            self.assertEqual(self.client.post('/api/schedules', json=data | update).status_code, 422, update)

    def test_local_sqlite_refresh_at_due_time(self):
        folder = self.root / self.client.get('/api/feeds').json()['folder']
        folder.mkdir(parents=True)
        path = folder / '窗口.sqlite'
        db = sqlite3.connect(path)
        db.execute('CREATE TABLE records (部门 TEXT,日期 TEXT,服务量 INTEGER)')
        db.execute("INSERT INTO records VALUES ('甲部','2026-02-01',10)")
        db.commit()
        db.close()
        location = {'filename': path.name, 'tab': 'records'}
        entry = self.client.post('/api/feeds/inspect', json=location).raise_for_status().json()
        config = location | {
            'digest': entry['digest'],
            'mapping': MAPPING,
            'name': '本地台账',
            'kind': 'services',
        }
        f = self.client.post('/api/feeds/local', json=config).raise_for_status().json()
        self.create([f['id']], active=True)
        db = sqlite3.connect(path)
        db.execute("INSERT INTO records VALUES ('甲部','2026-03-01',13)")
        db.commit()
        db.close()
        self.assertEqual(
            self.client.post('/api/feeds/local', json=config | {'name': '新连接'}).status_code, 409
        )
        self.tick()
        saved = self.get()['history'][0]
        self.assertEqual(saved['info']['sources'][0]['version'], 2)
        self.assertEqual(saved['info']['metrics']['services']['mom'], 30)
        path.rename(folder / '保留.sqlite')
        self.tick(5)
        self.assertTrue(self.get()['blocked'])
        self.assertEqual(len(self.client.get('/api/workspace').json()['reports']), 1)

    def test_service_restart_catches_due_once(self):
        self.create(active=True)
        self.server.close()
        self.clock.return_value = datetime(2026, 4, 1, 9, tzinfo=cycles.CHINA)
        for _ in range(2):
            with TestClient(create_app(data_dir=self.root, team=False)) as c:
                deadline = time.monotonic() + 3
                while not (items := c.get(self.url).json()['history']) and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertEqual([r['mode'] for r in items], ['auto'])
                self.assertEqual(len(c.get('/api/workspace').json()['reports']), 1)


class TeamScheduleTest(Fixture):
    team = True

    def setUp(self):
        super().setUp()
        self.other = TestClient(self.app)
        self.addCleanup(self.other.close)
        for c, name in [(self.client, 'admin'), (self.other, 'writer')]:
            admin = c is self.client
            body = {'login': name, 'name': name, 'password': secrets.token_urlsafe(16)}
            body.update(
                {'space': '运营组'} if admin else {'code': self.client.post('/api/invites').json()['code']}
            )
            c.post(
                '/api/' + ('bootstrap' if admin else 'join'), headers={'X-Office-Session': 'start'}, json=body
            ).raise_for_status()
            session = c.get('/api/session').json()
            c.headers['X-Office-Session'] = session['csrf']
            if admin:
                self.admin_id = session['user']['id']
            else:
                self.writer_id = session['user']['id']
        self.other, self.client = self.client, self.other

    def test_private_owner_and_independent_review(self):
        p = self.create(active=True)
        self.assertEqual(self.other.get(self.url).status_code, 404)
        self.assertEqual(self.other.get('/api/feeds').json()['items'], [])
        self.assertEqual(self.other.get('/api/schedules').json()['items'], [])
        self.assertEqual(self.other.get('/api/feeds/' + p['feeds'][0]).status_code, 404)
        self.assertEqual(self.upload(fid=p['feeds'][0], client=self.other).status_code, 404)
        self.assertEqual(
            self.other.post(self.url + '/run', json={'period': p['period'], 'version': 1}).status_code, 404
        )
        self.assertEqual(
            self.other.post(self.url + '/tasks', json={'text': '跟进', 'version': 1}).status_code, 404
        )
        self.tick()
        did = self.get()['history'][0]['doc']
        path = '/api/reports/' + did
        self.assertEqual(self.other.get(path).status_code, 404)
        self.assertEqual(self.report(did)['team']['role'], 'owner')
        self.assertEqual(self.report(did)['status'], 'draft')
        self.client.post(path + '/submit', json={'version': 1, 'reviewer': self.admin_id}).raise_for_status()
        review = self.other.get(path).raise_for_status().json()
        for x in (p['id'], p['feeds'][0], p['preview']['sources'][0]['source'], '乙部'):
            self.assertNotIn(x, str(review))
        self.other.post(path + '/decision', json={'version': 2, 'action': 'approve'}).raise_for_status()
        self.assertEqual(self.get()['history'][0]['status'], 'final')

    def test_disabled_owner(self):
        self.create(active=True)
        self.other.put('/api/members/' + self.writer_id, json={'active': False}).raise_for_status()
        self.tick()
        with self.store.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM documents').fetchone()[0], 0)
        self.assertEqual(self.client.get(self.url).status_code, 401)
