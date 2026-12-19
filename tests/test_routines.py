"""Reusable reporting settings against real SQLite, uploads and team identities."""

import json
import secrets

from fastapi.testclient import TestClient

from tests.test_publication import context
from tests.test_schedules import LEDGER, RULES, Fixture


def edit(doc, **changes):
    return {k: doc[k] for k in ('version', 'title', 'blocks', 'status')} | changes


class RoutineTest(Fixture):
    def configure(self, version, **flow):
        return self.client.put(self.url, json=RULES | {'version': version, 'workflow': flow})

    def test_presets_are_local_and_target_sensitive(self):
        feed = self.upload().raise_for_status().json()['id']
        for edition in ('office', 'delivery', 'operations'):
            p = self.create(ids=[feed], name=edition, workflow={'template': edition})
            self.assertEqual(p['preview']['workflow']['edition'], edition)
            self.assertEqual(p['preview']['workflow']['views']['services']['chart'], 'history')
            self.client.put(
                self.url, json=RULES | {'version': 1, 'targets': {'services': 150}}
            ).raise_for_status()
            self.assertEqual(self.execute_plan(p).status_code, 409)
            current = self.get()
            result = self.execute_plan(current).raise_for_status().json()
            self.assertEqual(result, self.execute_plan(current).json())
            report = self.report(result['doc'])
            self.assertEqual(report['layout']['edition'], edition)
            self.assertIn('50%', report['layout']['summary'])
            history = report['exhibits']['services']['series']['history']
            self.assertEqual(history['target'], 150)
            self.assertEqual(history['points'][-1], ['2026-03', 75])
            self.assertEqual(self.get()['history'][0]['info']['workflow']['plan_version'], 2)
            self.assertNotIn('scheduled_review', report)

    def test_manual_confirmation_does_not_silently_switch_snapshots(self):
        plan = self.create(workflow={'template': 'operations'})
        fid = plan['feeds'][0]
        self.assertEqual(plan['connections'][0]['version'], plan['preview']['sources'][0]['version'])
        payload = {'version': plan['version'], 'period': plan['period'], 'snapshots': {fid: 1}}
        path = self.url + '/run'
        self.upload(LEDGER.replace(',75\n', ',93\n'), fid=fid).raise_for_status()
        self.assertEqual(self.client.post(path, json=payload).status_code, 409)
        self.assertEqual(self.client.post(path, json=payload | {'snapshots': {}}).status_code, 409)
        self.assertEqual(self.client.post(path, json=payload | {'snapshots': {fid: True}}).status_code, 422)
        self.assertEqual(self.get()['history'], [])
        self.assertEqual(self.get()['version'], plan['version'])
        payload['snapshots'][fid] = 2
        result = self.client.post(path, json=payload).raise_for_status().json()
        self.assertEqual(self.client.post(path, json=payload).json(), result)
        self.assertIn('93次', self.report(result['doc'])['layout']['summary'])

    def test_pin_keeps_only_shape_and_refreshes_summary_charts_and_target(self):
        p = self.create()
        first = self.execute_plan(p).json()['doc']
        path = '/api/reports/' + first
        draft = self.report(first)
        _, ref = context(self.client, '不得跨期复用的摘录。')
        draft['blocks'].reverse()
        draft['blocks'][1].update(
            heading='窗口服务量', text='本期旧结论', comments=[{'id': 'a', 'message': '私有批注'}]
        )
        draft['blocks'].append({'key': 'extra', 'heading': '人工签注', 'text': '旧签注'})
        layout = {
            'edition': 'office',
            'summary': '旧摘要',
            'toc': False,
            'breaks': ['services'],
            'views': {
                'services': {'chart': 'history', 'analyze': True, 'placement': 'after', 'context': ref}
            },
        }
        old = self.client.put(path, json=edit(draft, layout=layout)).raise_for_status().json()
        self.assertEqual(self.configure(2, template={'doc': first, 'version': 1}).status_code, 409)
        source = {'doc': first, 'version': 2}
        self.configure(2, template=source).raise_for_status()
        self.assertEqual(self.configure(2, template=None).status_code, 409)
        self.assertEqual(self.get()['arrangement']['source']['version'], 2)
        self.client.put(path, json=edit(old, layout=None)).raise_for_status()
        self.upload(LEDGER + '甲部,2026-04-02,105\n', fid=p['feeds'][0]).raise_for_status()
        self.client.put(
            self.url, json=RULES | {'version': 3, 'targets': {'services': 120}, 'active': True}
        ).raise_for_status()
        preview = self.get()['preview']['workflow']
        self.assertEqual(preview['empty'], ['人工签注'])
        self.tick(5)
        r = self.get()['history'][0]
        self.assertEqual(r['info']['workflow'], preview)
        self.assertEqual(r['mode'], 'auto')
        report = self.report(r['doc'])
        for word in ['旧摘要', '本期旧结论', '不得跨期复用', '私有批注', '旧签注', ref['id']]:
            self.assertNotIn(word, str(report) + str(self.get()['workflow']))
        self.assertFalse(report['layout']['toc'])
        self.assertEqual(report['layout']['breaks'], ['services'])
        self.assertEqual(report['layout']['views']['services']['placement'], 'after')
        self.assertEqual([b['heading'] for b in report['blocks']], ['跟进事项', '窗口服务量', '人工签注'])
        self.assertIn('87.5%', report['layout']['summary'])
        self.assertTrue(any(c['blocking'] for c in report['checks']))
        series = report['exhibits']['services']['series']['history']
        self.assertEqual(series['points'][-2:], [['2026-03', 75], ['2026-04', 105]])
        self.assertEqual(series['target'], 120)
        self.assertEqual(self.client.get(path + '?version=2').json()['markdown'], old['markdown'])
        self.assertEqual(self.configure(self.get()['version'], template=source).status_code, 200)

    def test_missing_group_blocks_then_allows_safe_reset(self):
        p = self.create()
        did = self.execute_plan(p).json()['doc']
        layout = {'edition': 'operations', 'views': {'services': {'chart': 'department'}}}
        self.client.put('/api/reports/' + did, json=edit(self.report(did), layout=layout)).raise_for_status()
        self.configure(2, template={'doc': did, 'version': 2}).raise_for_status()
        self.upload(LEDGER + '甲部,2026-04-02,105\n', fid=p['feeds'][0]).raise_for_status()
        self.tick(5)
        self.assertIn('更换版式', self.get()['missing'])
        self.assertEqual(self.execute_plan(self.get()).json()['state'], 'blocked')
        self.assertEqual(self.get()['period'], '2026-04')
        self.assertEqual(len(self.client.get('/api/workspace').json()['reports']), 1)
        self.configure(self.get()['version'], template='operations').raise_for_status()
        current = self.get()
        new = self.report(self.execute_plan(current).json()['doc'])
        self.assertNotIn('乙部', str(new))
        self.assertEqual(self.get()['history'][0]['tries'], 2)

    def test_wrong_plan_and_untrusted_template_are_rejected(self):
        p = self.create()
        did = self.execute_plan(p).json()['doc']
        self.create(ids=p['feeds'], name='另一计划')
        self.assertEqual(self.configure(1, template={'doc': did, 'version': 1}).status_code, 404)
        for flow in [
            {'template': {'doc': did, 'version': 1, 'summary': '伪造'}},
            {'reviewer': 'a' * 32},
            {'note': '无审核人'},
            {'template': 'foreign'},
            {'auto_submit': True},
        ]:
            self.assertEqual(self.configure(1, **flow).status_code, 422)
        self.assertEqual(self.get()['version'], 1)

    def test_legacy_plan_missing_settings_and_single_period_fallback(self):
        feed = self.upload('部门,日期,服务量\n甲部,2026-03-01,30\n').json()['id']
        p = self.create(ids=[feed], targets={})
        self.assertNotIn('workflow', p)
        self.client.put(
            self.url, json=RULES | {'version': 1, 'targets': {}, 'workflow': {'template': 'delivery'}}
        ).raise_for_status()
        doc = self.report(self.execute_plan(self.get()).json()['doc'])
        self.assertEqual(doc['layout']['views']['services']['chart'], 'period')
        self.assertNotIn('history', doc['exhibits']['services']['series'])


class TeamRoutineTest(Fixture):
    team = True

    def setUp(self):
        super().setUp()
        self.other = TestClient(self.app)
        self.addCleanup(self.other.close)
        for client, login in [(self.client, 'owner'), (self.other, 'reviewer')]:
            body = {'login': login, 'name': login, 'password': secrets.token_urlsafe(20)}
            if client is self.client:
                body['space'] = '运营组'
            else:
                body['code'] = self.client.post('/api/invites').json()['code']
            client.post(
                '/api/' + ('bootstrap' if client is self.client else 'join'),
                headers={'X-Office-Session': 'start'},
                json=body,
            ).raise_for_status()
            session = client.get('/api/session').json()
            client.headers['X-Office-Session'] = session['csrf']
            setattr(self, login, session['user']['id'])
        self.flow = {'template': 'operations', 'reviewer': self.reviewer, 'note': '仅作者可见预设'}

    def test_due_draft_is_private_until_explicit_review(self):
        p = self.create(active=True, workflow=self.flow)
        self.assertEqual(self.other.get(self.url).status_code, 404)
        self.assertEqual(
            self.other.put(self.url, json=RULES | {'version': 1, 'workflow': self.flow}).status_code, 404
        )
        self.tick()
        did = self.get()['history'][0]['doc']
        path = '/api/reports/' + did
        self.assertEqual(self.other.get(path).status_code, 404)
        self.client.put(self.url, json=RULES | {'version': 2, 'workflow': None}).raise_for_status()
        private = self.report(did)
        self.assertEqual(private['scheduled_review']['note'], self.flow['note'])
        self.assertEqual(private['status'], 'draft')
        self.assertEqual(private['team']['editors'], [])
        self.client.post(
            path + '/submit', json={'version': 1, 'reviewer': self.reviewer, 'note': '确认后的说明'}
        ).raise_for_status()
        shared = self.other.get(path).raise_for_status().json()
        for word in [p['id'], 'scheduled_review', self.flow['note']]:
            self.assertNotIn(word, json.dumps(shared, ensure_ascii=False))
        self.assertEqual(shared['team']['request'], '确认后的说明')
        self.other.post(path + '/decision', json={'version': 2, 'action': 'approve'}).raise_for_status()
        self.assertEqual(self.report(did)['exhibits'], private['exhibits'])
        self.assertEqual(self.get()['history'][0]['status'], 'final')

    def test_disabled_reviewer_cannot_see_draft_or_block_generation(self):
        self.create(active=True, workflow=self.flow)
        self.client.put('/api/members/' + self.reviewer, json={'active': False}).raise_for_status()
        for uid in [self.owner, self.reviewer, '0' * 32]:
            result = self.client.put(self.url, json=RULES | {'version': 1, 'workflow': {'reviewer': uid}})
            self.assertEqual(result.status_code, 422)
        self.assertEqual(self.get()['arrangement']['review'], {'available': False})
        self.tick()
        did = self.get()['history'][0]['doc']
        self.assertEqual(self.report(did)['scheduled_review'], {'available': False})
        self.assertEqual(
            self.client.post(
                '/api/reports/' + did + '/submit', json={'version': 1, 'reviewer': self.reviewer}
            ).status_code,
            422,
        )
        self.assertEqual(self.report(did)['status'], 'draft')
