"""Exercise the local team API with temporary databases and generated credentials."""

import hashlib
import secrets
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from office_api.main import create_app
from office_api.store import Store

_START = {'X-Office-Session': 'start'}


class AccountsTest(unittest.TestCase):
    def setUp(self):
        runtime = Path(__file__).resolve().parents[1] / '.runtime'
        runtime.mkdir(exist_ok=True)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=runtime)))
        self.app = create_app(data_dir=self.root, team=True)
        self.client = self.enterContext(TestClient(self.app))
        self.store = Store(self.root, team=True)
        self.password = ' ' + secrets.token_urlsafe(15) + ' '
        self.credentials = {'login': 'Team_1.a-b', 'password': self.password}
        self.form = {**self.credentials, 'name': '组长', 'space': '本地测试组'}

    def peer(self, base_url='http://testserver'):
        # Share the running application without starting another queue worker.
        client = TestClient(self.app, base_url=base_url)
        self.addCleanup(client.close)
        return client

    def bootstrap(self):
        response = self.client.post('/api/bootstrap', json=self.form, headers=_START)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'ok': True})
        self.session = self.client.get('/api/session').json()
        self.headers = {'X-Office-Session': self.session['csrf']}
        return response

    def invite(self):
        response = self.client.post('/api/invites', headers=self.headers)
        self.assertEqual(response.status_code, 200)
        return response.json()

    def join_form(self, code, login='reader'):
        return {'login': login, 'password': self.password, 'name': '小林', 'code': code}

    def test_setup_and_personal_database_are_separate(self):
        self.assertEqual(self.client.get('/api/session').json(),
                         {'team': True, 'setup': True, 'user': None, 'space': '', 'csrf': ''})
        for path in ['/api/tasks', '/api/workspace', '/api/members', '/api/tasks/missing/files/report.pdf']:
            self.assertEqual(self.client.get(path).status_code, 401)
        self.assertEqual(self.client.post('/api/logout', headers=_START).status_code, 401)
        self.assertEqual(self.client.post('/api/bootstrap', json=self.form).status_code, 403)
        response = self.bootstrap()
        cookie = response.headers['set-cookie'].lower()
        self.assertTrue(all(flag in cookie for flag in ['httponly', 'samesite=strict', 'max-age=', 'path=/api']))
        self.assertFalse(self.session['setup'])
        self.assertEqual(self.session['space'], self.form['space'])
        self.assertTrue(self.session['csrf'])
        self.assertEqual(self.session['user'], {'id': self.session['user']['id'], 'login': self.form['login'],
                                                'name': self.form['name'], 'admin': True})
        self.assertEqual(self.client.get('/api/tasks', headers=self.headers).status_code, 200)
        self.assertEqual(self.peer().post('/api/bootstrap', json=self.form, headers=_START).status_code, 409)
        with TestClient(create_app(data_dir=self.root, team=False)) as personal:
            self.assertEqual(personal.get('/api/session').json(),
                             {'team': False, 'setup': False, 'user': None, 'space': '', 'csrf': ''})
            self.assertEqual(personal.get('/api/tasks').status_code, 200)
            self.assertEqual(personal.get('/api/members').status_code, 404)
            with Store(self.root, team=False).connection() as db:
                self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='members'").fetchone())

    def test_origin_host_and_cookie_bound_headers(self):
        for headers in [{'Host': 'other.invalid'}, {'Origin': 'https://other.invalid'},
                        {'Origin': 'http://testserver:9999'}, {'Origin': 'null'}, {'Sec-Fetch-Site': 'cross-site'}]:
            response = self.client.post('/api/bootstrap', json=self.form, headers=_START | headers)
            self.assertIn(response.status_code, (400, 403))
        self.bootstrap()
        self.assertEqual(self.client.get('/api/members').status_code, 200)
        self.assertEqual(self.client.post('/api/invites').status_code, 403)
        self.assertEqual(self.client.post('/api/invites', headers=_START).status_code, 403)
        self.assertEqual(self.client.get('/api/tasks', headers=_START).status_code, 403)
        self.assertEqual(self.client.get('/api/session', headers=_START).status_code, 403)
        self.assertEqual(self.client.get('/api/members', headers={'Origin': 'http://localhost'}).status_code, 403)
        peer = self.peer('https://localhost:18080')
        headers = _START | {'Origin': 'https://localhost:18080'}
        response = peer.post('/api/login', json=self.credentials, headers=headers)
        self.assertEqual(response.status_code, 200)
        self.assertIn('secure', response.headers['set-cookie'].lower())
        self.assertEqual(peer.get('/api/members', headers=self.headers).status_code, 403)
        self.assertEqual(peer.post('/api/logout', headers=self.headers).status_code, 403)
        self.assertEqual(peer.get('/api/members').status_code, 200)

    def test_validation_does_not_echo_credentials_or_trim_password(self):
        for invalid in [{'login': 'ab'}, {'login': '帐号1'}, {'login': 'a/b'}, {'login': 'a' * 33},
                        {'name': '  '}, {'space': '字' * 33}, {'password': 'x' * 9}, {'password': 'x' * 129},
                        {'admin': True}, {'password': None}]:
            response = self.client.post('/api/bootstrap', json=self.form | invalid, headers=_START)
            self.assertEqual(response.status_code, 422)
            self.assertNotIn(self.password.strip(), response.text)
        self.bootstrap()
        peer = self.peer()
        trimmed = self.credentials | {'password': self.password.strip()}
        self.assertEqual(peer.post('/api/login', json=trimmed, headers=_START).status_code, 401)
        self.assertEqual(peer.post('/api/login', json=self.credentials).status_code, 403)
        self.assertEqual(peer.post('/api/login', json=self.credentials, headers=_START).status_code, 200)

    def test_simultaneous_bootstrap_and_single_use_invite(self):
        first, second = self.peer(), self.peer()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(c.post, '/api/bootstrap', headers=_START, json=self.form | {'login': name})
                       for c, name in [(first, 'one'), (second, 'two')]]
            self.assertEqual(sorted(r.result().status_code for r in results), [200, 409])
            admin = first if first.get('/api/session').json()['user'] else second
            csrf = admin.get('/api/session').json()['csrf']
            code = admin.post('/api/invites', headers={'X-Office-Session': csrf}).json()['code']
            results = [pool.submit(self.peer().post, '/api/join', headers=_START, json=self.join_form(code, name))
                       for name in ['worker1', 'worker2']]
            self.assertEqual(sorted(r.result().status_code for r in results), [200, 400])
        data = admin.get('/api/members').json()
        self.assertEqual(len(data['members']), 2)
        self.assertEqual(sum(m['admin'] for m in data['members']), 1)
        self.assertEqual(data['invites'], [])

    def test_invite_expiry_revocation_and_storage(self):
        self.bootstrap()
        peer = self.peer()
        invite = self.invite()
        self.assertAlmostEqual(invite['expires'] - time.time(), 86400, delta=5)
        listing = self.client.get('/api/members').json()
        self.assertEqual(listing['invites'], [{'id': invite['id'], 'expires': invite['expires']}])
        self.assertEqual(set(listing['members'][0]), {'id', 'name', 'login', 'admin', 'active'})
        with self.store.connection(write=True) as db:
            code_hash = db.execute('SELECT code_hash FROM invites').fetchone()[0]
            token = db.execute('SELECT token FROM sessions').fetchone()[0]
            cookie = self.client.cookies['office_session']
            self.assertEqual(code_hash, hashlib.sha256(invite['code'].encode()).hexdigest())
            self.assertEqual(token, hashlib.sha256(cookie.encode()).hexdigest())
            self.assertNotIn(self.session['csrf'], [cookie, token])
            db.execute('UPDATE invites SET expires=unixepoch()')
        self.assertEqual(self.client.get('/api/members').json()['invites'], [])
        self.assertEqual(peer.post('/api/join', json=self.join_form(invite['code']), headers=_START).status_code, 400)
        invite = self.invite()
        self.assertEqual(self.client.delete('/api/invites/' + invite['id'], headers=self.headers).status_code, 200)
        self.assertEqual(peer.post('/api/join', json=self.join_form(invite['code']), headers=_START).status_code, 400)
        with self.store.connection(write=True) as db:
            db.execute('UPDATE sessions SET expires=unixepoch()')
        self.assertIsNone(self.client.get('/api/session').json()['user'])
        self.assertEqual(self.client.get('/api/members').status_code, 401)

    def test_roles_disable_and_reenable(self):
        self.bootstrap()
        peer = self.peer()
        code = self.invite()['code']
        duplicate = self.join_form(code, self.form['login'].swapcase())
        self.assertEqual(peer.post('/api/join', json=duplicate, headers=_START).status_code, 409)
        self.assertEqual(peer.post('/api/join', json=self.join_form(code), headers=_START).status_code, 200)
        user = peer.get('/api/session').json()
        self.assertFalse(user['user']['admin'])
        peer_headers = {'X-Office-Session': user['csrf']}
        target = '/api/members/' + user['user']['id']
        admin = '/api/members/' + self.session['user']['id']
        invite = self.invite()
        self.assertEqual(peer.get('/api/members').json()['invites'], [])
        self.assertEqual(peer.post('/api/invites', headers=peer_headers).status_code, 403)
        self.assertEqual(peer.delete('/api/invites/' + invite['id'], headers=peer_headers).status_code, 403)
        self.assertEqual(peer.put(admin, json={'active': False}, headers=peer_headers).status_code, 403)
        self.assertEqual(self.client.put(admin, json={'active': False}, headers=self.headers).status_code, 409)
        self.assertEqual(self.client.put(target, json={'active': 'false'}, headers=self.headers).status_code, 422)
        with self.store.connection() as db:
            rows = db.execute('SELECT salt,password_hash FROM members').fetchall()
            self.assertNotEqual(rows[0]['salt'], rows[1]['salt'])
            self.assertNotEqual(rows[0]['password_hash'], rows[1]['password_hash'])
        login = {'login': 'reader', 'password': self.password}
        other = self.peer()
        self.assertEqual(other.post('/api/login', json=login, headers=_START).status_code, 200)
        self.assertEqual(self.client.put(target, json={'active': False}, headers=self.headers).status_code, 200)
        self.assertEqual(peer.get('/api/members').status_code, 401)
        self.assertEqual(other.post('/api/login', json=login, headers=_START).status_code, 401)
        self.assertEqual(self.client.put(target, json={'active': True}, headers=self.headers).status_code, 200)
        self.assertEqual(other.get('/api/tasks').status_code, 401)
        self.assertEqual(peer.get('/api/tasks').status_code, 401)
        self.assertEqual(peer.post('/api/login', json=login, headers=_START).status_code, 200)

    def test_logout_and_password_change_invalidate_old_sessions(self):
        self.bootstrap()
        peer = self.peer()
        self.assertEqual(peer.post('/api/login', json=self.credentials, headers=_START).status_code, 200)
        cookie = self.client.cookies['office_session']
        self.assertEqual(self.client.post('/api/logout', headers=self.headers).status_code, 200)
        self.assertFalse(self.client.cookies)
        self.client.cookies.set('office_session', cookie, path='/api')
        self.assertEqual(self.client.get('/api/members').status_code, 401)
        self.assertEqual(peer.get('/api/members').status_code, 200)
        self.client.cookies.clear()
        self.assertEqual(self.client.post('/api/login', json=self.credentials, headers=_START).status_code, 200)
        headers = {'X-Office-Session': self.client.get('/api/session').json()['csrf']}
        new_password = secrets.token_urlsafe(18)
        form = {'current': new_password, 'password': new_password}
        self.assertEqual(self.client.post('/api/password', headers=headers, json=form).status_code, 403)
        form['current'] = self.password
        self.assertEqual(self.client.post('/api/password', headers=headers, json=form).status_code, 200)
        self.assertFalse(self.client.cookies)
        self.assertEqual(peer.get('/api/members').status_code, 401)
        self.assertEqual(self.client.post('/api/login', json=self.credentials, headers=_START).status_code, 401)
        login = self.credentials | {'password': new_password}
        self.assertEqual(self.client.post('/api/login', json=login, headers=_START).status_code, 200)

    def test_attempts_limited_across_clients_and_expire(self):
        self.bootstrap()
        peer = self.peer()
        with patch('office_api.accounts._derive', return_value=bytes(32)) as derive:
            for _ in range(8):
                self.assertEqual(peer.post('/api/login', json=self.credentials, headers=_START).status_code, 401)
            login = self.credentials | {'login': self.form['login'].swapcase()}
            response = self.peer().post('/api/login', json=login, headers=_START)
            self.assertEqual(response.status_code, 429)
            self.assertIn('retry-after', response.headers)
            self.assertEqual(derive.call_count, 8)
        with self.store.connection(write=True) as db:
            db.execute('UPDATE auth_attempts SET created=unixepoch()-301')
        self.assertEqual(peer.post('/api/login', json=self.credentials, headers=_START).status_code, 200)
