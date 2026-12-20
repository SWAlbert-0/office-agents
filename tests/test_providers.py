import json
import os
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from office_api.main import create_app
from office_api import providers as provider_module


class ProviderSettingsTests(unittest.TestCase):
    def client(self, directory):
        return TestClient(create_app(data_dir=Path(directory), team=False))

    def test_provider_settings_get_is_local_only_and_status_is_separate(self):
        with tempfile.TemporaryDirectory() as directory, self.client(directory) as client:
            with patch('office_api.providers._request', side_effect=AssertionError('GET settings must not probe network')):
                response = client.get('/api/provider-settings')
            self.assertEqual(response.status_code, 200, response.text)
            self.assertTrue(response.json()['gateway']['checking'])
            status = client.get('/api/provider-settings/status')
            self.assertEqual(status.status_code, 200)
            self.assertIn('checking', status.json())

    def test_catalog_keeps_local_profiles_and_redacts_credentials(self):
        with tempfile.TemporaryDirectory() as directory, self.client(directory) as client:
            local = client.put('/api/provider-settings', json={'active': 'local'}).json()
            self.assertEqual(local['active'], 'local')
            self.assertNotIn('sk-cp-test-value', str(local))
            ollama = client.put(
                '/api/provider-settings',
                json={'active': 'ollama', 'model': 'llama3.2:3b', 'api': 'ollama'},
            ).json()
            self.assertEqual(ollama['active'], 'ollama')
            self.assertEqual(ollama['providers']['ollama']['model'], 'llama3.2:3b')
            self.assertNotIn('sk-cp-test-value', str(ollama))

    def test_online_credentials_are_separate_from_models_and_retain_when_omitted(self):
        with tempfile.TemporaryDirectory() as directory, self.client(directory) as client:
            payload = {
                'active': 'minimax',
                'api': 'openai-completions',
                'base_url': 'https://api.minimax.cn/v1',
                'model': 'DeepSeek-Flash',
                'api_key': 'sk-cp-test-value',
            }
            first = client.put('/api/provider-settings', json=payload).json()
            self.assertTrue(first['providers']['minimax']['auth']['configured'])
            self.assertNotIn('sk-cp-test-value', str(first))
            second = client.put(
                '/api/provider-settings',
                json={
                    'active': 'minimax',
                    'api': 'openai-completions',
                    'base_url': 'https://api.minimax.cn/v1',
                    'model': 'DeepSeek-Flash',
                },
            ).json()
            self.assertTrue(second['providers']['minimax']['auth']['configured'])
            root = Path(directory)
            models = json.loads((root / 'models.json').read_text(encoding='utf8'))
            auth = json.loads((root / 'auth.json').read_text(encoding='utf8'))
            self.assertNotIn('sk-cp-test-value', json.dumps(models))
            self.assertEqual(auth['profiles']['minimax']['key'], 'sk-cp-test-value')

    def test_online_endpoint_must_be_https_outside_localhost_and_team_writes_need_admin(self):
        with tempfile.TemporaryDirectory() as directory, self.client(directory) as client:
            response = client.put(
                '/api/provider-settings',
                json={
                    'active': 'custom',
                    'api': 'openai-completions',
                    'base_url': 'http://example.com/v1',
                    'model': 'model',
                    'api_key': 'sk-cp-test-value',
                },
            )
            self.assertEqual(response.status_code, 422)

    def test_team_member_can_read_but_cannot_change_or_test_provider_settings(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            TestClient(create_app(data_dir=Path(directory), team=True)) as admin,
            TestClient(create_app(data_dir=Path(directory), team=True)) as member,
        ):
            admin.post(
                '/api/bootstrap',
                headers={'X-Office-Session': 'start'},
                json={
                    'name': '管理员',
                    'login': 'admin',
                    'password': 'password1234',
                    'space': '测试团队',
                },
            ).raise_for_status()
            admin_csrf = admin.get('/api/session').json()['csrf']
            invite_response = admin.post('/api/invites', headers={'X-Office-Session': admin_csrf})
            self.assertEqual(invite_response.status_code, 200, invite_response.text)
            invite = invite_response.json()['code']
            member.post(
                '/api/join',
                headers={'X-Office-Session': 'start'},
                json={'name': '成员', 'login': 'member', 'password': 'password1234', 'code': invite},
            ).raise_for_status()
            self.assertEqual(member.get('/api/provider-settings').status_code, 200)
            payload = {
                'active': 'minimax',
                'base_url': 'https://api.minimax.cn/v1',
                'model': 'DeepSeek-Flash',
            }
            self.assertEqual(member.put('/api/provider-settings', json=payload).status_code, 403)
            self.assertEqual(member.post('/api/provider-settings/test', json=payload).status_code, 403)

    def test_legacy_api_key_is_migrated_to_auth_profile(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'provider-settings.json').write_text(
                json.dumps(
                    {
                        'provider': 'online',
                        'base_url': 'https://api.minimax.cn/v1',
                        'model': 'DeepSeek-Flash',
                        'api_key': 'sk-cp-legacy',
                    }
                ),
                encoding='utf8',
            )
            with self.client(directory) as client:
                result = client.get('/api/provider-settings').json()
            auth = json.loads((root / 'auth.json').read_text(encoding='utf8'))
            self.assertIn('minimax', auth['profiles'])
            self.assertEqual(auth['profiles']['minimax']['key'], 'sk-cp-legacy')
            self.assertNotIn('sk-cp-legacy', str(result))

    def test_environment_profile_is_visible_and_used_for_non_minimax_provider(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict(
                os.environ,
                {
                    'OFFICE_API_KEY': 'env-secret',
                    'OFFICE_MODEL': 'env-model',
                    'OFFICE_BASE_URL': 'https://env.example.test/v1',
                    'OFFICE_API': 'openai-completions',
                },
                clear=False,
            ),
            self.client(directory) as client,
        ):
            current = client.get('/api/provider-settings').json()
            self.assertEqual(current['active'], 'custom')
            self.assertEqual(current['source'], 'environment')
            self.assertEqual(current['providers']['custom']['auth']['mode'], 'env')
            self.assertTrue(current['providers']['custom']['auth']['configured'])
            with patch('office_api.providers._request', return_value=200) as request:
                result = client.post(
                    '/api/provider-settings/test',
                    json={
                        'active': 'custom',
                        'auth_mode': 'env',
                        'api': 'openai-completions',
                        'base_url': 'https://env.example.test/v1',
                        'model': 'env-model',
                    },
                )
            self.assertEqual(result.status_code, 200, result.text)
            request.assert_called_once()
            self.assertNotIn('env-secret', result.text)

    def test_multprovider_legacy_catalog_moves_keys_out_of_models_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'models.json').write_text(
                json.dumps(
                    {
                        'version': 1,
                        'active': 'minimax',
                        'providers': {
                            'minimax': {
                                'kind': 'online',
                                'base_url': 'https://api.minimax.cn/v1',
                                'model': 'DeepSeek-Flash',
                                'api_key': 'legacy-one',
                            },
                            'deepseek': {
                                'kind': 'online',
                                'base_url': 'https://api.deepseek.com/v1',
                                'model': 'deepseek-chat',
                                'api_key': 'legacy-two',
                            },
                        },
                    }
                ),
                encoding='utf8',
            )
            with self.client(directory) as client:
                response = client.get('/api/provider-settings')
            self.assertEqual(response.status_code, 200)
            models = (root / 'models.json').read_text(encoding='utf8')
            auth = json.loads((root / 'auth.json').read_text(encoding='utf8'))
            self.assertNotIn('legacy-one', models)
            self.assertNotIn('legacy-two', models)
            self.assertEqual(auth['profiles']['minimax']['key'], 'legacy-one')
            self.assertEqual(auth['profiles']['deepseek']['key'], 'legacy-two')

    def test_connection_refuses_mixed_public_and_private_dns(self):
        with tempfile.TemporaryDirectory() as directory, self.client(directory) as client:
            with patch(
                'office_api.providers.socket.getaddrinfo',
                return_value=[
                    (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', 443)),
                    (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('10.0.0.8', 443)),
                ],
            ):
                response = client.put(
                    '/api/provider-settings',
                    json={
                        'active': 'custom',
                        'api': 'openai-completions',
                        'base_url': 'https://mixed.example.test/v1',
                        'model': 'model',
                    },
                )
            self.assertEqual(response.status_code, 422)
            self.assertIn('私网', response.json()['detail'])

    def test_connection_failure_is_mapped_to_safe_gateway_error(self):
        with tempfile.TemporaryDirectory() as directory, self.client(directory) as client:
            response = client.post(
                '/api/provider-settings/test',
                json={
                    'active': 'custom',
                    'api': 'openai-completions',
                    'base_url': 'http://127.0.0.1:1/v1',
                    'model': 'model',
                    'api_key': 'secret-value',
                },
            )
            self.assertEqual(response.status_code, 502)
            self.assertNotIn('secret-value', response.text)
            self.assertIn('连接服务失败', response.json()['detail'])

    def test_oauth_is_read_only_and_cannot_be_saved_as_local_credential(self):
        with tempfile.TemporaryDirectory() as directory, self.client(directory) as client:
            response = client.put(
                '/api/provider-settings',
                json={'active': 'deepseek', 'auth_mode': 'oauth', 'model': 'deepseek-chat'},
            )
            self.assertEqual(response.status_code, 409)
            self.assertIn('隔离 OpenClaw', response.json()['detail'])

    def test_gateway_and_auth_status_use_explicit_team_root(self):
        with tempfile.TemporaryDirectory() as api_dir, tempfile.TemporaryDirectory() as team_dir:
            root = Path(team_dir)
            (root / 'agents' / 'writer' / 'agent').mkdir(parents=True)
            (root / 'agents' / 'writer' / 'agent' / 'auth-profiles.json').write_text(
                json.dumps({'profiles': {'minimax:writer': {'provider': 'minimax', 'key': 'secret'}}}),
                encoding='utf8',
            )
            with patch.dict(os.environ, {'OFFICE_TEAM_DIR': ''}, clear=False):
                status = provider_module.current(Path(api_dir), team_root=root)
            self.assertTrue(status['openclaw_auth']['available'])
            self.assertEqual(status['openclaw_auth']['providers'], ['minimax'])
            self.assertNotIn('secret', json.dumps(status))
            self.assertFalse(status['gateway']['available'])

    def test_auth_status_reads_root_and_agent_profiles_only(self):
        with tempfile.TemporaryDirectory() as team_dir:
            root = Path(team_dir)
            (root / 'auth-profiles.json').write_text(
                json.dumps({'profiles': {'deepseek:default': {}}}), encoding='utf8'
            )
            (root / 'agents' / 'checker' / 'agent').mkdir(parents=True)
            (root / 'agents' / 'checker' / 'agent' / 'auth-profiles.json').write_text(
                json.dumps({'profiles': {'openai:checker': {}}}), encoding='utf8'
            )
            self.assertEqual(
                provider_module._openclaw_auth_status(root),
                {'available': True, 'providers': ['deepseek', 'openai']},
            )

    def test_custom_environment_auth_matches_connection_endpoint(self):
        with tempfile.TemporaryDirectory() as directory, self.client(directory) as client:
            with patch.dict(
                os.environ,
                {
                    'OFFICE_API_KEY': 'env-custom-secret',
                    'OFFICE_MODEL': 'env-model',
                    'OFFICE_BASE_URL': 'https://custom-env.example.test/v1',
                },
                clear=False,
            ):
                with patch('office_api.providers._request', return_value={'status': 200, 'elapsed_ms': 7}):
                    response = client.post(
                        '/api/provider-settings/test',
                        json={
                            'active': 'custom-env-id',
                            'label': '环境服务',
                            'api': 'openai-completions',
                            'auth_mode': 'env',
                            'base_url': 'https://custom-env.example.test/v1',
                            'model': 'env-model',
                        },
                    )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['elapsed_ms'], 7)

    def test_custom_environment_connection_remains_configured_after_save(self):
        with tempfile.TemporaryDirectory() as directory, self.client(directory) as client:
            with patch.dict(
                os.environ,
                {
                    'OFFICE_API_KEY': 'env-save-secret',
                    'OFFICE_MODEL': 'env-save-model',
                    'OFFICE_BASE_URL': 'https://custom-save.example.test/v1',
                },
                clear=False,
            ):
                with patch('office_api.providers._resolve_host', return_value='203.0.113.13'):
                    response = client.put(
                        '/api/provider-settings',
                        json={
                            'active': 'custom-saved-env',
                            'label': '保存的环境服务',
                            'api': 'openai-completions',
                            'auth_mode': 'env',
                            'base_url': 'https://custom-save.example.test/v1',
                            'model': 'env-save-model',
                        },
                    )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertTrue(response.json()['providers']['custom-saved-env']['auth']['configured'])

    def test_anthropic_test_uses_version_header_and_latency(self):
        with tempfile.TemporaryDirectory() as directory, self.client(directory) as client:
            with patch('office_api.providers._request', return_value={'status': 200, 'elapsed_ms': 186}) as request:
                response = client.post(
                    '/api/provider-settings/test',
                    json={
                        'active': 'custom-anthropic',
                        'label': 'Anthropic 服务',
                        'api': 'anthropic-messages',
                        'base_url': 'https://anthropic.example.test/v1',
                        'model': 'claude-test',
                        'api_key': 'anthropic-secret',
                    },
                )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['elapsed_ms'], 186)
            self.assertEqual(request.call_args.kwargs['headers']['anthropic-version'], '2023-06-01')

    def test_connection_directory_endpoint_error_is_actionable(self):
        with tempfile.TemporaryDirectory() as directory, self.client(directory) as client:
            with patch('office_api.providers._request', return_value={'status': 404, 'elapsed_ms': 3}):
                response = client.post(
                    '/api/provider-settings/test',
                    json={
                        'active': 'custom-endpoint',
                        'api': 'openai-completions',
                        'base_url': 'https://endpoint.example.test/v1',
                        'model': 'chat',
                        'api_key': 'secret',
                    },
                )
            self.assertEqual(response.status_code, 502)
            self.assertIn('/models', response.json()['detail'])

    def test_user_connection_can_be_deleted_and_credentials_removed(self):
        with tempfile.TemporaryDirectory() as directory, self.client(directory) as client:
            with patch('office_api.providers._resolve_host', return_value='203.0.113.12'):
                created = client.post(
                    '/api/provider-settings/connections',
                    json={
                        'active': 'custom-delete',
                        'label': '删除测试',
                        'api': 'openai-completions',
                        'base_url': 'https://delete.example.test/v1',
                        'model': 'delete-model',
                        'api_key': 'delete-secret',
                    },
                )
            self.assertEqual(created.status_code, 201, created.text)
            deleted = client.delete('/api/provider-settings/connections/custom-delete')
            self.assertEqual(deleted.status_code, 200, deleted.text)
            self.assertEqual(deleted.json()['active'], 'local')
            self.assertNotIn('custom-delete', deleted.json()['providers'])
            self.assertNotIn('delete-secret', (Path(directory) / 'auth.json').read_text(encoding='utf8'))

    def test_builtin_connection_cannot_be_deleted(self):
        with tempfile.TemporaryDirectory() as directory, self.client(directory) as client:
            response = client.delete('/api/provider-settings/connections/minimax')
            self.assertEqual(response.status_code, 409)

    def test_provider_catalog_exposes_templates_without_secrets(self):
        with tempfile.TemporaryDirectory() as directory, self.client(directory) as client:
            response = client.get('/api/provider-catalog')
            self.assertEqual(response.status_code, 200)
            catalog = response.json()
            ids = {item['id'] for item in catalog['templates']}
            self.assertIn('custom', ids)
            self.assertIn('ollama', ids)
            self.assertEqual(catalog['connection_ids'], [])
            self.assertNotIn('api_key', json.dumps(catalog))

    def test_user_can_add_custom_connection_without_editing_files(self):
        with tempfile.TemporaryDirectory() as directory, self.client(directory) as client:
            with patch('office_api.providers._resolve_host', return_value='203.0.113.10'):
                response = client.post(
                    '/api/provider-settings/connections',
                    json={
                        'active': 'custom-acme',
                        'label': 'Acme 内部网关',
                        'api': 'openai-completions',
                        'base_url': 'https://gateway.example.test/v1',
                        'model': 'acme-chat',
                        'auth_mode': 'api_key',
                        'api_key': 'sk-acme-secret',
                    },
                )
            self.assertEqual(response.status_code, 201, response.text)
            result = response.json()
            self.assertEqual(result['active'], 'custom-acme')
            self.assertEqual(result['providers']['custom-acme']['label'], 'Acme 内部网关')
            self.assertEqual(result['providers']['custom-acme']['source'], 'user')
            self.assertNotIn('sk-acme-secret', response.text)
            catalog = client.get('/api/provider-catalog').json()
            self.assertIn('custom-acme', catalog['connection_ids'])
            root = Path(directory)
            models = json.loads((root / 'models.json').read_text(encoding='utf8'))
            auth = json.loads((root / 'auth.json').read_text(encoding='utf8'))
            self.assertEqual(models['providers']['custom-acme']['model'], 'acme-chat')
            self.assertNotIn('sk-acme-secret', json.dumps(models))
            self.assertEqual(auth['profiles']['custom-acme']['key'], 'sk-acme-secret')

    def test_user_connection_can_be_edited_through_existing_settings_endpoint(self):
        with tempfile.TemporaryDirectory() as directory, self.client(directory) as client:
            with patch('office_api.providers._resolve_host', return_value='203.0.113.11'):
                created = client.post(
                    '/api/provider-settings/connections',
                    json={
                        'active': 'custom-editable',
                        'label': '初始服务',
                        'api': 'openai-completions',
                        'base_url': 'https://gateway.example.test/v1',
                        'model': 'model-a',
                        'api_key': 'sk-edit-secret',
                    },
                )
                self.assertEqual(created.status_code, 201, created.text)
                edited = client.put(
                    '/api/provider-settings',
                    json={
                        'active': 'custom-editable',
                        'label': '更新后的服务',
                        'api': 'anthropic-messages',
                        'base_url': 'https://gateway.example.test/v2',
                        'model': 'model-b',
                    },
                )
            self.assertEqual(edited.status_code, 200, edited.text)
            self.assertEqual(edited.json()['providers']['custom-editable']['label'], '更新后的服务')
            self.assertEqual(edited.json()['providers']['custom-editable']['model'], 'model-b')
            self.assertTrue(edited.json()['providers']['custom-editable']['auth']['configured'])

    def test_ollama_unreachable_is_not_cached_and_has_clear_state(self):
        with tempfile.TemporaryDirectory() as directory, self.client(directory) as client:
            with patch('office_api.providers._ollama_json', return_value=None):
                first = client.get('/api/provider-settings/ollama-models?force=1')
                second = client.get('/api/provider-settings/ollama-models?force=1')
            for response in (first, second):
                self.assertEqual(response.status_code, 200)
                self.assertFalse(response.json()['reachable'])
                self.assertFalse(response.json()['available'])
                self.assertEqual(response.json()['models'], [])
                self.assertIn('无法连接本机 Ollama', response.json()['error'])

    def test_ollama_reachable_but_empty_is_distinct_from_unreachable(self):
        with tempfile.TemporaryDirectory() as directory, self.client(directory) as client:
            with patch('office_api.providers._ollama_json', return_value={'models': []}):
                result = client.get('/api/provider-settings/ollama-models?force=1').json()
            self.assertTrue(result['reachable'])
            self.assertFalse(result['available'])
            self.assertEqual(result['models'], [])
            self.assertEqual(result['error'], '')

    def test_ollama_test_connection_distinguishes_unreachable_and_empty(self):
        with tempfile.TemporaryDirectory() as directory, self.client(directory) as client:
            with patch('office_api.providers._ollama_probe', return_value={'reachable': False, 'models': [], 'error': '无法连接本机 Ollama（http://127.0.0.1:11434）。'}):
                unreachable = client.post('/api/provider-settings/test', json={'active': 'ollama', 'model': 'test', 'api': 'ollama'})
            with patch('office_api.providers._ollama_probe', return_value={'reachable': True, 'models': [], 'error': ''}):
                empty = client.post('/api/provider-settings/test', json={'active': 'ollama', 'model': 'test', 'api': 'ollama'})
            self.assertIn('无法连接本机 Ollama', unreachable.json()['detail'])
            self.assertIn('尚未安装任何模型', empty.json()['detail'])

    def test_remote_ollama_model_is_not_available_for_local_use(self):
        with tempfile.TemporaryDirectory() as directory, self.client(directory) as client:
            with patch(
                'office_api.providers._ollama_probe',
                return_value={'reachable': True, 'models': [
                    {
                        'name': 'remote-model',
                        'supported': True,
                        'remote': True,
                        'capabilities': ['completion'],
                    }
                ], 'error': ''},
            ):
                response = client.post(
                    '/api/provider-settings/test',
                    json={'active': 'ollama', 'model': 'remote-model', 'api': 'ollama'},
                )
            self.assertEqual(response.status_code, 502)
            self.assertIn('远程标识', response.json()['detail'])

    def test_connection_test_uses_current_form_without_saving(self):
        with tempfile.TemporaryDirectory() as directory, self.client(directory) as client:
            with patch('office_api.providers._request', return_value=200) as request:
                result = client.post(
                    '/api/provider-settings/test',
                    json={
                        'active': 'minimax',
                        'api': 'openai-completions',
                        'base_url': 'https://api.minimax.cn/v1',
                        'model': 'DeepSeek-Flash',
                        'api_key': 'sk-cp-test-value',
                    },
                ).json()
            self.assertTrue(result['ok'])
            self.assertFalse((Path(directory) / 'models.json').exists())
            self.assertFalse((Path(directory) / 'auth.json').exists())
            request.assert_called_once()


if __name__ == '__main__':
    unittest.main()
