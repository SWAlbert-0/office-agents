"""Pi-style model catalog and local auth profile adapter."""

import ipaddress
import json
import os
import re
import socket
import ssl
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection, HTTPSConnection
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException
from pydantic import Field

from office_flow.metrics import runtime

from . import workspace as ws

OLLAMA_URL = 'http://127.0.0.1:11434'
RECOMMENDED_OLLAMA_MODEL = 'qwen3.5:4b'
PRESETS = {
    'minimax': {
        'label': 'MiniMax M Plan',
        'kind': 'online',
        'api': 'openai-completions',
        'base_url': 'https://api.minimax.cn/v1',
        'model': 'DeepSeek-Flash',
    },
    'deepseek': {
        'label': 'DeepSeek',
        'kind': 'online',
        'api': 'openai-completions',
        'base_url': 'https://api.deepseek.com/v1',
        'model': 'deepseek-chat',
    },
    'dashscope': {
        'label': '阿里云百炼',
        'kind': 'online',
        'api': 'openai-completions',
        'base_url': 'https://dashscope.aliyuncs.com/compatible-mode/v1',
        'model': 'qwen-plus',
    },
    'openai': {
        'label': 'OpenAI',
        'kind': 'online',
        'api': 'openai-responses',
        'base_url': 'https://api.openai.com/v1',
        'model': 'gpt-4o-mini',
    },
    'ollama': {
        'label': '本机模型',
        'kind': 'ollama',
        'api': 'ollama',
        'base_url': OLLAMA_URL,
        'model': RECOMMENDED_OLLAMA_MODEL,
    },
    'local': {'label': '本地规则', 'kind': 'local', 'api': 'none', 'base_url': '', 'model': ''},
    'custom': {
        'label': '自定义兼容服务',
        'kind': 'online',
        'api': 'openai-completions',
        'base_url': '',
        'model': '',
    },
}
TRUSTED_PRESET_HOSTS = {
    urlsplit(profile['base_url']).hostname
    for profile in PRESETS.values()
    if profile.get('base_url') and profile.get('kind') == 'online'
}
_STATUS_CACHE = {}
_OLLAMA_CACHE = {'expires': 0.0, 'models': []}
CUSTOM_PRESET = {
    'label': '自定义兼容服务',
    'kind': 'online',
    'api': 'openai-completions',
    'base_url': '',
    'model': '',
}


class ProviderInput(ws.Input):
    active: str = Field(pattern=r'^[a-z][a-z0-9_-]{0,48}$')
    label: str = Field(default='', max_length=80, pattern=r'^[^\x00-\x1f<>]*$')
    api: str = Field(
        default='openai-completions',
        pattern=r'^(none|ollama|openai-completions|openai-responses|anthropic-messages)$',
    )
    base_url: str = Field(default='', max_length=240, pattern=r'^[^\x00-\x1f<>]*$')
    model: str = Field(default='', max_length=120, pattern=r'^[^\x00-\x1f<>]*$')
    api_key: str = Field(default='', max_length=4096, pattern=r'^[^\x00-\x1f<>]*$')
    auth_mode: str = Field(default='api_key', pattern=r'^(none|api_key|env|oauth)$')
    clear_api_key: bool = False


def _models_path(root=None):
    return (
        Path(root or os.getenv('OFFICE_API_DIR') or Path(__file__).resolve().parents[1] / '.runtime/api')
        / 'models.json'
    )


def _auth_path(root=None):
    return (
        Path(root or os.getenv('OFFICE_API_DIR') or Path(__file__).resolve().parents[1] / '.runtime/api')
        / 'auth.json'
    )


def _read_json(path):
    try:
        value = json.loads(path.read_text(encoding='utf8'))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _legacy_config(root=None):
    path = (
        Path(root or os.getenv('OFFICE_API_DIR') or Path(__file__).resolve().parents[1] / '.runtime/api')
        / 'provider-settings.json'
    )
    value = _read_json(path)
    if not value:
        return {}
    if isinstance(value.get('providers'), dict):
        return value
    provider = value.get('provider', 'local')
    if provider == 'ollama':
        active = 'ollama'
        entry = {**PRESETS['ollama'], 'model': value.get('model') or RECOMMENDED_OLLAMA_MODEL}
    elif provider == 'online':
        base = value.get('base_url', '')
        active = next((k for k, preset in PRESETS.items() if preset.get('base_url') == base), 'custom')
        entry = {
            **PRESETS[active],
            'base_url': base,
            'model': value.get('model', ''),
            'api': value.get('api', 'openai-completions'),
        }
    else:
        active, entry = 'local', dict(PRESETS['local'])
    return {'version': 1, 'active': active, 'providers': {active: entry}}


def _legacy_path(root=None):
    return (
        Path(root or os.getenv('OFFICE_API_DIR') or Path(__file__).resolve().parents[1] / '.runtime/api')
        / 'provider-settings.json'
    )


def _normalise_catalog(root, value):
    if not isinstance(value.get('providers'), dict):
        return value
    clean = {'version': value.get('version', 1), 'active': value.get('active', 'local'), 'providers': {}}
    auth = _auth(root)
    profiles = auth.setdefault('profiles', {})
    changed = clean != value
    for provider_id, raw in value['providers'].items():
        if not isinstance(raw, dict):
            changed = True
            continue
        entry = dict(raw)
        secret = entry.pop('api_key', None)
        if secret and provider_id in PRESETS and not profiles.get(provider_id, {}).get('key'):
            profiles[provider_id] = {'mode': 'api_key', 'key': str(secret)}
            changed = True
        if entry != raw:
            changed = True
        clean['providers'][provider_id] = entry
    if changed:
        _save_models(root, clean)
        _save_auth(root, auth)
    return clean


def _models(root=None):
    value = _read_json(_models_path(root))
    if isinstance(value.get('providers'), dict):
        return _normalise_catalog(root, value)
    legacy = _legacy_config(root)
    if legacy:
        old = _read_json(_legacy_path(root))
        legacy = _normalise_catalog(root, legacy)
        if old.get('api_key') and old.get('provider') == 'online':
            auth = _auth(root)
            auth.setdefault('profiles', {}).setdefault(
                legacy.get('active', 'custom'), {'mode': 'api_key', 'key': old['api_key']}
            )
            _save_auth(root, auth)
        _save_models(root, legacy)
        if old.get('api_key'):
            sanitized = dict(old)
            sanitized.pop('api_key', None)
            _save_legacy(root, sanitized)
    return legacy


def _auth(root=None):
    value = _read_json(_auth_path(root))
    return value if isinstance(value.get('profiles'), dict) else {'profiles': {}}


def _env_profile():
    values = {key: os.getenv(key, '').strip() for key in ('OFFICE_API_KEY', 'OFFICE_MODEL', 'OFFICE_BASE_URL')}
    if not all(values.values()):
        return None
    base_url = values['OFFICE_BASE_URL'].rstrip('/')
    provider_id = next(
        (key for key, preset in PRESETS.items() if preset.get('base_url', '').rstrip('/') == base_url),
        'custom',
    )
    api = os.getenv('OFFICE_API', 'openai-completions').strip()
    if api not in {'openai-completions', 'openai-responses', 'anthropic-messages'}:
        api = 'openai-completions'
    return {
        'id': provider_id,
        'auth_mode': 'env',
        'api': api,
        'base_url': base_url,
        'model': values['OFFICE_MODEL'],
        'key': values['OFFICE_API_KEY'],
    }


def _auth_status(provider_id, profile, auth, env_profile=None, openclaw=None):
    if profile.get('kind') in ('local', 'ollama'):
        return {'mode': 'none', 'configured': True, 'source': '本机服务'}
    if profile.get('auth_mode') == 'oauth':
        providers = (openclaw or {}).get('providers', [])
        return {
            'mode': 'oauth',
            'configured': provider_id in providers,
            'source': '隔离 OpenClaw auth profile',
        }
    if profile.get('auth_mode') == 'env':
        configured = bool(env_profile and env_profile.get('id') == provider_id)
        if provider_id not in PRESETS and env_profile:
            configured = env_profile.get('base_url', '').rstrip('/') == str(profile.get('base_url', '')).rstrip('/')
        return {'mode': 'env', 'configured': configured, 'source': 'process environment'}
    saved = auth.get('profiles', {}).get(provider_id)
    return {'mode': 'api_key', 'configured': bool(saved and saved.get('key')), 'source': 'local auth.json'}


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _team_root(team_root=None):
    return Path(team_root or os.getenv('OFFICE_TEAM_DIR') or PROJECT_ROOT / '.runtime/team').resolve()


def _gateway_snapshot(root, team_root=None):
    port = int(os.getenv('OFFICE_PORT', '18799'))
    info = runtime(_team_root(team_root), port)
    return {
        'available': False,
        'checking': True,
        'provider': info['provider'],
        'model': info['model'],
        'label': '正在检测网关…',
    }


def _gateway_status(root, team_root=None, force=False):
    port = int(os.getenv('OFFICE_PORT', '18799'))
    state = _team_root(team_root)
    key = str(state), port
    now = time.monotonic()
    if not force and key in _STATUS_CACHE and _STATUS_CACHE[key]['expires'] > now:
        return _STATUS_CACHE[key]['value']
    info = runtime(state, port)
    ready = False
    conn = None
    try:
        conn = HTTPConnection('127.0.0.1', port, timeout=0.4)
        conn.request('GET', '/readyz')
        ready = conn.getresponse().status == 200
    except (OSError, TimeoutError, ValueError):
        ready = False
    finally:
        if conn is not None:
            conn.close()
    value = {
        'available': ready,
        'checking': False,
        'provider': info['provider'],
        'model': info['model'],
        'label': f'{info["provider"]} · {info["model"]}' if ready and info['model'] else '网关未运行',
    }
    _STATUS_CACHE[key] = {'expires': now + 5, 'value': value}
    return value


def _profile_provider(profile_id, value):
    if isinstance(value, dict) and isinstance(value.get('provider'), str):
        return value['provider']
    return str(profile_id).split(':', 1)[0]


def _openclaw_auth_status(team_root=None):
    state = _team_root(team_root)
    paths = [state / 'auth-profiles.json']
    agents = state / 'agents'
    if agents.is_dir():
        paths.extend(agents.glob('*/agent/auth-profiles.json'))
    providers = set()
    for path in paths:
        profiles = _read_json(path).get('profiles', {})
        if isinstance(profiles, dict):
            providers.update(_profile_provider(profile_id, value) for profile_id, value in profiles.items())
    return {'available': bool(providers), 'providers': sorted(providers)}


def _provider_catalog(entries=None):
    entries = entries or {}
    templates = []
    for provider_id, preset in PRESETS.items():
        templates.append(
            {
                'id': provider_id,
                'label': preset['label'],
                'kind': preset['kind'],
                'api': preset['api'],
                'base_url': preset.get('base_url', ''),
                'model': preset.get('model', ''),
                'source': 'built-in',
                'recommended': provider_id not in ('local', 'custom'),
            }
        )
    return {'version': 1, 'templates': templates, 'connection_ids': sorted(entries)}


def current(root=None, team_root=None):
    config = _models(root)
    auth = _auth(root)
    env_profile = _env_profile()
    saved = bool(config.get('providers'))
    active = config.get('active', 'local')
    entries = config.get('providers', {})
    if not saved and env_profile:
        active = env_profile['id']
        entries = {
            active: {
                **PRESETS.get(active, CUSTOM_PRESET),
                'api': env_profile['api'],
                'base_url': env_profile['base_url'],
                'model': env_profile['model'],
                'auth_mode': 'env',
            }
        }
    openclaw = _openclaw_auth_status(team_root)
    providers = {}
    ids = list(PRESETS)
    ids.extend(provider_id for provider_id in entries if provider_id not in PRESETS)
    for provider_id in ids:
        preset = PRESETS.get(provider_id, CUSTOM_PRESET)
        profile = {**preset, **entries.get(provider_id, {})}
        providers[provider_id] = {
            'id': provider_id,
            'label': profile.get('label', provider_id),
            'kind': profile.get('kind', 'online'),
            'api': profile.get('api', 'openai-completions'),
            'base_url': profile.get('base_url', ''),
            'model': profile.get('model', ''),
            'source': profile.get('source', 'built-in' if provider_id in PRESETS else 'user'),
            'auth_mode': profile.get('auth_mode', 'none' if profile.get('kind') != 'online' else 'api_key'),
            'auth': _auth_status(provider_id, profile, auth, env_profile, openclaw),
        }
    return {
        'active': active,
        'providers': providers,
        'catalog': _provider_catalog(entries),
        'source': 'saved' if saved else 'environment' if env_profile else 'default',
        'gateway': _gateway_snapshot(root, team_root),
        'openclaw_auth': openclaw,
        # Model discovery is intentionally lazy. Opening settings must never wait
        # for an unavailable local Ollama service.
        'ollama_models': [],
    }


LOCAL_HOSTS = {'localhost', '127.0.0.1', '::1'}


def _resolve_host(host, port):
    if host in LOCAL_HOSTS or host in TRUSTED_PRESET_HOSTS:
        return host
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        addresses = {literal}
        resolved = literal.compressed
    else:
        try:
            infos = socket.getaddrinfo(host, port or 443, type=socket.SOCK_STREAM)
            addresses = {ipaddress.ip_address(info[4][0]) for info in infos}
            resolved = infos[0][4][0] if infos else ''
        except (OSError, ValueError):
            raise HTTPException(422, '服务地址无法解析。') from None
    if not addresses or any(
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_reserved
        or address.is_multicast
        or address.is_unspecified
        for address in addresses
    ):
        raise HTTPException(422, '服务地址解析到了本机、私网或链路本地地址。')
    return resolved


def _safe_url(url, *, resolve=True):
    base = url.rstrip('/')
    try:
        parsed = urlsplit(base)
        host = parsed.hostname
        port = parsed.port
    except ValueError:
        raise HTTPException(422, '服务地址格式不正确。') from None
    if not host or parsed.scheme not in ('http', 'https'):
        raise HTTPException(422, '服务地址必须使用 HTTP 或 HTTPS。')
    if parsed.scheme != 'https' and host not in LOCAL_HOSTS:
        raise HTTPException(422, '外部在线服务地址必须使用 HTTPS。')
    if (
        parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or (port and not 1 <= port <= 65535)
    ):
        raise HTTPException(422, '服务地址不能包含账号、密码、查询参数、片段或非法端口。')
    if resolve and host not in TRUSTED_PRESET_HOSTS:
        _resolve_host(host, port or (443 if parsed.scheme == 'https' else 80))
    return base


def _require_admin(store):
    if not store.team:
        return
    from .accounts import _require_admin

    with store.connection() as db:
        _require_admin(db)


def _save_models(root, value):
    path = _models_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix='models-', suffix='.json', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf8') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
        os.replace(temp, path)
    finally:
        try:
            os.unlink(temp)
        except FileNotFoundError:
            pass


def _save_legacy(root, value):
    path = _legacy_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix='provider-settings-', suffix='.json', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf8') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
        os.replace(temp, path)
    finally:
        try:
            os.unlink(temp)
        except FileNotFoundError:
            pass


def _save_auth(root, value):
    path = _auth_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix='auth-', suffix='.json', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf8') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
        if os.name != 'nt':
            os.chmod(temp, 0o600)
        os.replace(temp, path)
    finally:
        try:
            os.unlink(temp)
        except FileNotFoundError:
            pass


class _PinnedHTTPConnection(HTTPConnection):
    def __init__(self, host, address, port, timeout=6):
        super().__init__(host, port, timeout=timeout)
        self._pinned_address = address

    def connect(self):
        self.sock = socket.create_connection(
            (self._pinned_address, self.port), self.timeout, self.source_address
        )


class _PinnedHTTPSConnection(HTTPSConnection):
    def __init__(self, host, address, port, timeout=6, context=None):
        super().__init__(host, port, timeout=timeout, context=context)
        self._pinned_address = address

    def connect(self):
        self.sock = socket.create_connection(
            (self._pinned_address, self.port), self.timeout, self.source_address
        )
        self.sock = self._context.wrap_socket(self.sock, server_hostname=self.host)


def _request(url, method='GET', headers=None):
    started = time.monotonic()
    base = _safe_url(url, resolve=False)
    parsed = urlsplit(base)
    conn = None
    try:
        port = parsed.port or (443 if parsed.scheme == 'https' else 80)
        address = _resolve_host(parsed.hostname, port)
        if parsed.hostname in LOCAL_HOSTS or parsed.hostname in TRUSTED_PRESET_HOSTS:
            conn = (
                HTTPSConnection(parsed.hostname, port, timeout=6, context=ssl.create_default_context())
                if parsed.scheme == 'https'
                else HTTPConnection(parsed.hostname, port, timeout=6)
            )
        elif parsed.scheme == 'https':
            conn = _PinnedHTTPSConnection(
                parsed.hostname, address, port, timeout=6, context=ssl.create_default_context()
            )
        else:
            conn = _PinnedHTTPConnection(parsed.hostname, address, port, timeout=6)
        conn.request(method, parsed.path or '/', headers=headers or {})
        response = conn.getresponse()
        response.read(128 * 1024)
        return {'status': response.status, 'elapsed_ms': max(0, round((time.monotonic() - started) * 1000))}
    except HTTPException:
        raise
    except (OSError, TimeoutError, ssl.SSLError, ValueError):
        raise HTTPException(502, '连接服务失败，请检查地址、网络和 TLS 配置。') from None
    finally:
        if conn is not None:
            conn.close()


def _ollama_json(path, payload=None, timeout=0.8):
    conn = HTTPConnection('127.0.0.1', 11434, timeout=timeout)
    try:
        body = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
        conn.request(
            'POST' if payload is not None else 'GET', path, body, {'Content-Type': 'application/json'}
        )
        response = conn.getresponse()
        if response.status != 200:
            return None
        return json.loads(response.read(512 * 1024))
    except (OSError, ValueError):
        return None
    finally:
        conn.close()


def _ollama_probe(force=False):
    now = time.monotonic()
    if not force and _OLLAMA_CACHE.get('probe_expires', 0) > now:
        return _OLLAMA_CACHE['probe']
    value = _ollama_json('/api/tags', timeout=0.8)
    if not isinstance(value, dict):
        probe = {'reachable': False, 'models': [], 'error': '无法连接本机 Ollama（http://127.0.0.1:11434），请先确认已在本机启动 Ollama 服务。'}
        _OLLAMA_CACHE.update(probe=probe, probe_expires=now + 1)
        return probe
    items = [item for item in value.get('models', []) if isinstance(item, dict) and isinstance(item.get('name'), str)]
    def inspect(item):
        details = _ollama_json('/api/show', {'model': item['name']}, timeout=2.5)
        capabilities = details.get('capabilities', []) if isinstance(details, dict) else []
        if not isinstance(capabilities, list): capabilities = []
        remote = bool(item.get('remote_host') or item.get('remote_model') or (isinstance(details, dict) and (details.get('remote_host') or details.get('remote_model'))))
        return {'name': item['name'], 'size': item.get('size'), 'digest': item.get('digest', '')[:12], 'remote': remote, 'supported': 'completion' in capabilities and not remote, 'capabilities': capabilities}
    with ThreadPoolExecutor(max_workers=4) as pool: result = list(pool.map(inspect, items))
    probe = {'reachable': True, 'models': result, 'error': ''}
    _OLLAMA_CACHE.update(probe=probe, probe_expires=now + 10, expires=now + 10, models=result)
    return probe


def _ollama_models(force=False):
    return _ollama_probe(force).get('models', [])


def test_connection(data, root=None):
    provider_id = data.active
    if provider_id == 'local':
        return {'ok': True, 'provider': 'local', 'message': '本地规则已就绪，不会调用模型。'}
    if data.auth_mode == 'oauth':
        raise HTTPException(409, 'OAuth 登录状态只读展示。请在隔离 OpenClaw 中完成原生登录后重启网关。')
    if provider_id == 'ollama':
        model = data.model or RECOMMENDED_OLLAMA_MODEL
        probe = _ollama_probe(force=True)
        if not probe['reachable']:
            raise HTTPException(502, probe['error'])
        models = {item['name']: item for item in probe['models']}
        if not models:
            raise HTTPException(502, '已连接本机 Ollama，但尚未安装任何模型。请先运行 ollama pull qwen3.5:4b 后重试。')
        if model not in models:
            raise HTTPException(502, '本机没有检测到所选模型。请先安装模型并刷新列表。')
        if models[model].get('remote'):
            raise HTTPException(502, '所选模型带有远程标识，不能作为本机离线模型使用。')
        if not models[model]['supported']:
            raise HTTPException(502, '所选本机模型不具备 completion 能力。')
        return {'ok': True, 'provider': 'ollama', 'model': model, 'message': f'已连接本机模型 {model}。'}
    profile = _models(root).get('providers', {}).get(provider_id, {})
    env_profile = _env_profile() if data.auth_mode == 'env' else None
    base = data.base_url.strip() or (env_profile or {}).get('base_url') or profile.get('base_url', '')
    model = data.model.strip() or (env_profile or {}).get('model') or profile.get('model', '')
    if not model:
        raise HTTPException(422, '请填写在线模型名称。')
    if data.auth_mode == 'env':
        same_custom_endpoint = (
            provider_id not in PRESETS
            and env_profile
            and env_profile.get('base_url', '').rstrip('/') == base.rstrip('/')
        )
        if not env_profile or (env_profile.get('id') != provider_id and not same_custom_endpoint):
            raise HTTPException(422, '当前服务商没有完整的环境变量配置。')
        key = env_profile['key']
    else:
        auth = _auth(root).get('profiles', {}).get(provider_id, {})
        key = data.api_key.strip() or auth.get('key')
        if not key and env_profile and env_profile.get('id') == provider_id:
            key = env_profile['key']
    if not key:
        raise HTTPException(422, '请配置 API Key，或使用 OpenClaw OAuth 订阅登录。')
    api = data.api or profile.get('api', 'openai-completions')
    header = (
        {'x-api-key': key, 'anthropic-version': '2023-06-01'}
        if api == 'anthropic-messages'
        else {'Authorization': 'Bearer ' + key}
    )
    result = _request(base.rstrip('/') + '/models', headers=header)
    status = result.get('status') if isinstance(result, dict) else result
    elapsed_ms = result.get('elapsed_ms', 0) if isinstance(result, dict) else 0
    if status in (401, 403):
        raise HTTPException(502, '服务已响应，但凭据无效或没有权限。')
    if status in (404, 405):
        raise HTTPException(502, '端点已连通但未提供 /models 目录接口，请核对地址是否以 /v1 结尾。')
    if status != 200:
        raise HTTPException(502, f'服务已响应 HTTP {status}，请核对端点和模型服务商。')
    return {
        'ok': True,
        'provider': provider_id,
        'model': model,
        'elapsed_ms': elapsed_ms,
        'message': f'服务连接正常（{elapsed_ms} ms）。',
    }


def _save_provider(store, data):
    _require_admin(store)
    if data.auth_mode == 'oauth':
        raise HTTPException(409, 'OAuth 登录由隔离 OpenClaw 管理，当前页面只展示状态，不能保存为本地连接。')
    config = _models(store.root) or {'version': 2, 'active': 'local', 'providers': {}}
    providers = config.setdefault('providers', {})
    provider_id = data.active
    preset = PRESETS.get(provider_id, CUSTOM_PRESET)
    existing = providers.get(provider_id, {})
    if provider_id not in PRESETS and not (data.label or existing.get('label')):
        raise HTTPException(422, '自定义服务需要填写显示名称。')
    protocol = 'ollama' if provider_id == 'ollama' else 'none' if provider_id == 'local' else data.api
    entry = {**preset, **existing, 'api': protocol}
    if data.label:
        entry['label'] = data.label
    if provider_id not in PRESETS:
        entry['source'] = 'user'
    if data.base_url:
        entry['base_url'] = _safe_url(data.base_url)
    if data.model:
        entry['model'] = data.model.strip()
    entry['auth_mode'] = data.auth_mode if provider_id not in ('local', 'ollama') else 'none'
    providers[provider_id] = entry
    config['active'] = provider_id
    _save_models(store.root, config)
    auth = _auth(store.root)
    profiles = auth.setdefault('profiles', {})
    if data.clear_api_key or data.auth_mode in ('env', 'oauth', 'none'):
        profiles.pop(provider_id, None)
    elif data.api_key.strip():
        profiles[provider_id] = {'mode': 'api_key', 'key': data.api_key.strip()}
    _save_auth(store.root, auth)
    return {**current(store.root), 'message': '连接已保存为默认服务。在线网关需要重启后使用新配置。'}


def router(store):
    api = APIRouter(prefix='/api')

    @api.get('/provider-settings')
    def get_settings():
        return current(store.root)

    @api.get('/provider-catalog')
    def get_catalog():
        config = _models(store.root)
        return _provider_catalog(config.get('providers', {}))

    @api.post('/provider-settings/connections', status_code=201)
    def add_connection(data: ProviderInput):
        if data.active in PRESETS:
            raise HTTPException(409, '内置服务商请直接从列表选择，或使用新的连接 ID。')
        if not data.base_url or not data.model:
            raise HTTPException(422, '自定义服务需要填写 API 地址和模型名称。')
        return _save_provider(store, data)

    @api.delete('/provider-settings/connections/{provider_id}')
    def delete_connection(provider_id: str):
        _require_admin(store)
        if not re.fullmatch(r'[a-z][a-z0-9_-]{0,48}', provider_id):
            raise HTTPException(422, '连接 ID 格式不正确。')
        if provider_id in PRESETS:
            raise HTTPException(409, '内置服务商不能删除。')
        config = _models(store.root)
        entry = config.get('providers', {}).get(provider_id)
        if not entry or entry.get('source') != 'user':
            raise HTTPException(404, '没有找到可删除的自定义连接。')
        config['providers'].pop(provider_id, None)
        if config.get('active') == provider_id:
            config['active'] = 'local'
        _save_models(store.root, config)
        auth = _auth(store.root)
        auth.setdefault('profiles', {}).pop(provider_id, None)
        _save_auth(store.root, auth)
        return {**current(store.root), 'message': '自定义连接已删除。'}

    @api.get('/provider-settings/status')
    def get_status(force: int = 0):
        return _gateway_status(store.root, force=bool(force))

    @api.get('/provider-settings/ollama-models')
    def get_ollama_models(force: int = 0):
        _require_admin(store)
        probe = _ollama_probe(force=bool(force))
        return {'reachable': probe['reachable'], 'models': probe['models'], 'available': bool(probe['models']), 'error': probe['error']}

    @api.put('/provider-settings')
    def put_settings(data: ProviderInput):
        return _save_provider(store, data)

    @api.post('/provider-settings/test')
    def check_settings(data: ProviderInput):
        _require_admin(store)
        return test_connection(data, store.root)

    return api
