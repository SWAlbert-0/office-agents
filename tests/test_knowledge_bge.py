"""Offline hybrid retrieval tests. No socket to an embedding service is opened."""

import io
import json
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient

from office_api import accounts, authoring, knowledge
from office_api import knowledge_bge as bge
from office_api.identity import as_actor
from office_api.store import Store
from office_tools.passages import extract

SEARCH = '/api/knowledge/search'
OPT_IN = {'query': '请求超时', 'mode': 'hybrid', 'consent': True}
TAG = {'name': bge.MODEL, 'model': bge.MODEL, 'size': 1200000000, 'digest': 'a' * 64}
SHOW = {'capabilities': ['embedding']}
HIT = [1] + [0] * 1023
MISS = [0, 1] + [0] * 1022


class HybridTest(unittest.TestCase):
    def setUp(self):
        runtime = Path(__file__).resolve().parents[1] / '.runtime'
        runtime.mkdir(exist_ok=True)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=runtime)))
        self.store = Store(self.root)
        self.client = self.build(self.store)
        self.enterContext(patch.object(knowledge, 'parse', side_effect=extract))
        self.calls = []
        self.http = self.enterContext(patch.object(bge.http.client, 'HTTPConnection', side_effect=self.connection))
        self.replies = {'/api/tags': {'models': [TAG]}, '/api/show': SHOW}

    def build(self, store):
        knowledge.setup(store)
        authoring.setup(store)
        app = FastAPI(dependencies=[Depends(accounts.guard(store))])
        if store.team:
            accounts.setup(store)
            app.include_router(accounts.router(store))
        app.include_router(knowledge.router(store))
        return self.enterContext(TestClient(app))

    def connection(self, host, port, timeout):
        self.assertEqual((host, port), ('127.0.0.1', 11434))
        self.assertTrue(0 < timeout <= 30)
        conn = Mock()

        def reply():
            method, path, body, headers = conn.request.call_args.args
            self.assertEqual(headers, {'Content-Type': 'application/json'})
            data = json.loads(body) if body else None
            self.calls.append((path, data))
            self.assertEqual(method, 'GET' if path == '/api/tags' else 'POST')
            if path == '/api/show':
                self.assertEqual(data, {'model': bge.MODEL})
            if path == '/api/embed':
                self.assertEqual(data['model'], bge.MODEL)
                self.assertIs(data['truncate'], False)
                self.assertEqual(set(data), {'model', 'input', 'options', 'keep_alive', 'truncate'})
                vectors = [HIT if '响应慢' in text else MISS for text in data['input'][1:]]
                default = {'model': bge.MODEL, 'embeddings': [HIT, *vectors], 'load_duration': 1200000}
            else:
                self.assertIn(path, ('/api/tags', '/api/show'))
                default = None
            value = self.replies.get(path, default)
            if callable(value):
                value = value(default)
            if isinstance(value, Exception):
                raise value
            status = 200
            if isinstance(value, tuple):
                status, value = value
            raw = value if isinstance(value, bytes) else json.dumps(value).encode()
            return Mock(status=status, read=io.BytesIO(raw).read)

        conn.getresponse.side_effect = reply
        return conn

    def register(self, admin, login):
        client = admin if login == 'admin' else self.enterContext(TestClient(admin.app))
        data = {'login': login, 'name': login, 'password': secrets.token_urlsafe(16)}
        if client is admin:
            route = '/api/bootstrap'
            data['space'] = '模拟工作区'
        else:
            route = '/api/join'
            data['code'] = admin.post('/api/invites').raise_for_status().json()['code']
        client.post(route, json=data, headers={'X-Office-Session': 'start'}).raise_for_status()
        session = client.get('/api/session').json()
        client.headers['X-Office-Session'] = session['csrf']
        return client, session['user']['id']

    def post(self, **changes):
        return self.client.post(SEARCH, json={**OPT_IN, **changes}).raise_for_status().json()

    def test_opt_in_is_strict_and_never_implicit(self):
        knowledge.add(self.store, '模拟.txt', '请求超时\n响应慢'.encode())
        exact = self.client.post(SEARCH, json={'query': '请求超时'}).json()
        self.assertEqual(set(exact), {'items', 'hints', 'next'})
        self.assertEqual([p['text'] for p in exact['items']], ['请求超时'])
        for request in ({}, {'brief': '请求超时'}, {'query': '请求超时', 'consent': True}):
            self.client.post(SEARCH, json=request).raise_for_status()
        for changes in (
            {'consent': False}, {'consent': 1}, {'consent': 'true'}, {'query': ' '}, {'offset': 12},
            {'brief': '不要发送需求'}, {'query': 'a b c d e f g h i j k'}, {'mode': 'other'},
            {'host': 'other'}, {'model': 'other'}, {'owner': 'other'},
        ):
            self.assertEqual(self.client.post(SEARCH, json={**OPT_IN, **changes}).status_code, 422)
        self.assertEqual(self.client.post(SEARCH, json={'mode': 'hybrid', 'query': '搜索'}).status_code, 422)
        self.assertEqual(self.client.post(SEARCH, json=OPT_IN, headers={'Origin': 'https://other.invalid'}).status_code, 403)
        self.assertEqual(self.post(source='0' * 32)['fallback'], 'empty')
        self.http.assert_not_called()

    def test_hybrid_is_additive_bounded_and_preserves_citations_and_pages(self):
        lines = ['请求超时' + str(i) for i in range(14)] + ['无关', '客服响应慢。', '响应慢2', '响应慢3', '响应慢4']
        knowledge.add(self.store, '旧.txt', '范围外响应慢'.encode())
        source = knowledge.add(self.store, '模拟.txt', '\n'.join(lines + ['无关'] * 40).encode())
        first = self.post()
        self.assertEqual(first['mode'], 'hybrid')
        self.assertEqual(first['semantic'], {
            'candidates': 48, 'limited': True, 'related': 3,
            'model': bge.MODEL, 'digest': TAG['digest'], 'load_ms': 1.2,
        })
        self.assertEqual(self.calls[-1][1]['input'], ['请求超时', *lines, *(['无关'] * (48 - len(lines)))])
        self.assertEqual(first['next'], 12)
        page2 = self.client.post(SEARCH, json={'query': '请求超时', 'offset': first['next']}).json()
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(len({p['id'] for p in first['items'] + page2['items']}), 17)
        self.assertEqual([p['text'] for p in first['items'][-3:]], lines[15:18])
        hit = first['items'][12]
        self.assertEqual((hit['match'], hit['locator'], hit['source']), ('semantic', '第 16 行', source['id']))
        with self.store.connection() as db:
            frozen = knowledge.freeze(db, [knowledge.Reference(id=hit['id'], quote='响应慢')])
            self.assertEqual((frozen['q1']['text'], frozen['q1']['start']), ('响应慢', 2))
            self.assertFalse(db.execute('SELECT * FROM author_runs').fetchall())
        self.assertNotIn('embeddings', first)
        self.assertEqual([p['text'] for p in self.post(source=source['id'])['items'][-3:]], lines[15:18])

    def test_account_and_document_scope_is_enforced_before_embedding(self):
        team = Store(self.root, team=True)
        admin, aid = self.register(self.build(team), 'admin')
        other, bid = self.register(admin, 'member')
        with as_actor(aid):
            private = knowledge.add(team, '甲.txt', '甲的响应慢'.encode())
            knowledge.add(team, '范围外.txt', '甲的其他响应慢'.encode())
        with as_actor(bid):
            knowledge.add(team, '乙.txt', '乙的响应慢'.encode())
        selected = {**OPT_IN, 'source': private['id']}
        self.assertEqual(other.post(SEARCH, json=selected).json()['items'], [])
        self.http.assert_not_called()
        p = admin.post(SEARCH, json=selected).raise_for_status().json()['items'][0]
        self.assertEqual(self.calls[-1][1]['input'], ['请求超时', '甲的响应慢'])
        self.assertEqual(other.get('/api/knowledge/context/' + p['id']).status_code, 404)
        with as_actor(bid), team.connection() as db, self.assertRaises(HTTPException):
            knowledge.freeze(db, [knowledge.Reference(id=p['id'], quote=p['text'])])
        self.assertEqual(other.post(SEARCH, json=OPT_IN).json()['items'][0]['text'], '乙的响应慢')
        self.assertEqual(self.calls[-1][1]['input'], ['请求超时', '乙的响应慢'])
        admin.post('/api/logout').raise_for_status()
        self.assertEqual(admin.post(SEARCH, json=selected).status_code, 401)
        self.assertEqual(len(self.calls), 6)

    def test_recheck_after_probes_and_after_inference_including_fallback(self):
        team = Store(self.root, team=True)
        admin, aid = self.register(self.build(team), 'admin')
        with as_actor(aid):
            knowledge.add(team, '模拟.txt', '请求超时\n响应慢'.encode())
        for path, value in [('/api/show', SHOW), ('/api/embed', None), ('/api/embed', TimeoutError())]:
            def expire(reply, value=value):
                with team.connection(write=True) as db:
                    db.execute('UPDATE sessions SET expires=0')
                return value or reply

            self.calls.clear()
            self.replies = {'/api/tags': {'models': [TAG]}, '/api/show': SHOW, path: expire}
            result = admin.post(SEARCH, json=OPT_IN)
            self.assertEqual(result.status_code, 401)
            self.assertNotIn('响应慢', result.text)
            self.assertEqual(self.calls[-1][0], path)
            with team.connection(write=True) as db:
                db.execute('UPDATE sessions SET expires=unixepoch()+60')

    def test_deactivate_member_during_model_call_is_not_a_keyword_fallback(self):
        team = Store(self.root, team=True)
        admin, _ = self.register(self.build(team), 'admin')
        member, uid = self.register(admin, 'member')
        with as_actor(uid):
            knowledge.add(team, '模拟.txt', '请求超时\n响应慢'.encode())

        def deactivate(reply):
            with team.connection(write=True) as db:
                db.execute('UPDATE members SET active=0 WHERE id=?', (uid,))
            return reply

        self.replies['/api/embed'] = deactivate
        for _ in range(2):
            result = member.post(SEARCH, json=OPT_IN)
            self.assertEqual(result.status_code, 401)
            self.assertNotIn('请求超时', result.text)
        self.assertEqual(len(self.calls), 3)

    def test_source_removed_during_preflight_is_never_sent_or_replaced(self):
        source = knowledge.add(self.store, '模拟.txt', '请求超时\n响应慢'.encode())

        def remove(_):
            self.client.delete('/api/knowledge/' + source['id']).raise_for_status()
            knowledge.add(self.store, '新导入.txt', '未经授权的响应慢'.encode())
            return SHOW

        self.replies['/api/show'] = remove
        result = self.post()
        self.assertEqual(result['fallback'], 'changed')
        self.assertEqual(result['items'], [])
        self.assertEqual([p for p, _ in self.calls], ['/api/tags', '/api/show'])

    def test_deletion_during_embedding_resolves_both_branches_again(self):
        source = knowledge.add(self.store, '模拟.txt', '请求超时\n响应慢'.encode())
        old = self.post()['items'][-1]

        def remove_and_replace(result):
            # A second connection must be able to commit while the model is running.
            self.client.delete('/api/knowledge/' + source['id']).raise_for_status()
            knowledge.add(self.store, '替换.txt', '新文档响应慢'.encode())
            return result

        self.replies['/api/embed'] = remove_and_replace
        self.assertEqual(self.post()['items'], [])
        self.assertEqual(self.post(source=source['id'])['items'], [])
        self.assertEqual(self.client.get('/api/knowledge/context/' + old['id']).status_code, 404)
        with self.store.connection() as db, self.assertRaises(HTTPException):
            knowledge.freeze(db, [knowledge.Reference(id=old['id'], quote=old['text'])])

    def test_invalid_remote_or_redirected_metadata_never_receives_text(self):
        knowledge.add(self.store, '模拟.txt', '请求超时\n响应慢'.encode())
        invalid = [
            ('/api/tags', {'models': []}), ('/api/tags', {'models': [TAG, TAG]}),
            ('/api/tags', (302, b'private')), ('/api/show', (307, b'private')),
            ('/api/show', {'capabilities': ['completion']}), ('/api/show', {'capabilities': 'embedding'}),
            ('/api/show', {'remote_host': 'other', **SHOW}), ('/api/show', {'remote_model': 'other', **SHOW}),
            ('/api/show', TimeoutError('private')), ('/api/tags', ConnectionRefusedError('private')),
        ]
        for key, value in [('name', 'other'), ('model', 'other'), ('size', 0), ('digest', 'wrong'),
                           ('remote_host', 'other'), ('remote_model', 'other')]:
            invalid.append(('/api/tags', {'models': [{**TAG, key: value}]}))
        for path, value in invalid:
            self.calls.clear()
            self.replies = {'/api/tags': {'models': [TAG]}, '/api/show': SHOW, path: value}
            result = self.post()
            self.assertEqual((result['mode'], result['fallback']), ('keyword', 'unavailable'))
            self.assertEqual([p['text'] for p in result['items']], ['请求超时'])
            self.assertNotIn('private', str(result))
            self.assertEqual([p for p, _ in self.calls], ['/api/tags'] if path == '/api/tags' else ['/api/tags', '/api/show'])

    def test_malformed_embedding_and_busy_slot_fall_back(self):
        knowledge.add(self.store, '模拟.txt', '响应慢'.encode())
        for value in (
            (308, b'private'), b'not-json', b' ' * (4 * 1024 * 1024 + 1), TimeoutError(),
            {'model': 'other', 'embeddings': [HIT, HIT]}, {'model': bge.MODEL, 'embeddings': [HIT]},
            *({'model': bge.MODEL, 'embeddings': [HIT, v]} for v in (
                [1], [0] * 1024, [True] * 1024, [float('nan')] * 1024, [float('inf')] * 1024, ['x'] * 1024,
            )),
        ):
            self.replies['/api/embed'] = value
            result = self.post()
            self.assertEqual(result['items'], [])
            self.assertEqual(result['fallback'], 'unavailable')
        self.calls.clear()
        with bge._SLOT:
            self.assertEqual(self.post()['fallback'], 'unavailable')
        self.assertEqual(self.calls, [])
