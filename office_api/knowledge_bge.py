"""One-shot BGE-M3 ranking. Never consult provider settings, proxies or stored credentials."""

import http.client
import json
import math
import re
import threading

MODEL = 'bge-m3:latest'
MAX_CANDIDATES = 48
MAX_RELATED = 3
# Conservative cutoff on normalized BGE-M3 scores. Similarity is not a probability.
MIN_SIMILARITY = 0.60
MAX_GAP = 0.04
_MAX_RESPONSE = 4 * 1024 * 1024
_SLOT = threading.BoundedSemaphore(1)


class Unavailable(Exception):
    """Only a fixed fallback reason may cross the API boundary."""


def _request(path, payload=None):
    # Direct HTTPConnection does not follow redirects or use environment proxy settings.
    conn = http.client.HTTPConnection('127.0.0.1', 11434, timeout=30 if path == '/api/embed' else 3)
    try:
        body = json.dumps(payload, ensure_ascii=False).encode() if payload else None
        conn.request('POST' if body else 'GET', path, body, {'Content-Type': 'application/json'})
        response = conn.getresponse()
        if response.status != 200:
            raise Unavailable
        raw = response.read(_MAX_RESPONSE + 1)
        if len(raw) > _MAX_RESPONSE:
            raise Unavailable
        result = json.loads(raw)
        if not isinstance(result, dict) or 'error' in result:
            raise Unavailable
        return result
    except (OSError, http.client.HTTPException, ValueError, RecursionError) as exc:
        raise Unavailable from exc
    finally:
        conn.close()


def _remote(info):
    return bool(info.get('remote_host') or info.get('remote_model'))


def _installed():
    models = _request('/api/tags').get('models')
    if not isinstance(models, list):
        raise Unavailable
    matches = [m for m in models if isinstance(m, dict) and m.get('name') == MODEL]
    if len(matches) != 1:
        raise Unavailable
    tag = matches[0]
    digest = tag.get('digest')
    if (
        tag.get('model') != MODEL
        or _remote(tag)
        or type(tag.get('size')) is not int
        or tag['size'] < 100_000_000
        or not isinstance(digest, str)
        or not re.fullmatch('[0-9a-f]{64}', digest)
    ):
        raise Unavailable
    info = _request('/api/show', {'model': MODEL})
    caps = info.get('capabilities')
    if _remote(info) or not isinstance(caps, list) or 'embedding' not in caps:
        raise Unavailable
    return digest


def _unit(vector):
    if not isinstance(vector, list) or len(vector) != 1024:
        raise Unavailable
    try:
        if not all(type(x) in (float, int) and math.isfinite(x) for x in vector):
            raise Unavailable
        norm = math.hypot(*vector)
    except OverflowError as exc:
        raise Unavailable from exc
    if not norm or not math.isfinite(norm):
        raise Unavailable
    return [x / norm for x in vector]


def rank(query, load_candidates):
    # Do not queue another account's texts while the local device is busy. The callback
    # rechecks access *after* the metadata probes and closes its DB connection before I/O.
    if not _SLOT.acquire(blocking=False):
        raise Unavailable
    try:
        digest = _installed()
        candidates = load_candidates()
        if not candidates:
            return {}, None
        if len(candidates) > MAX_CANDIDATES:
            raise Unavailable
        result = _request('/api/embed', {
            'model': MODEL,
            'input': [query, *candidates.values()],
            'truncate': False,
            'keep_alive': '15s',
            'options': {'num_ctx': 2048},
        })
        vectors = result.get('embeddings')
        if (
            result.get('model') != MODEL or _remote(result)
            or not isinstance(vectors, list) or len(vectors) != len(candidates) + 1
        ):
            raise Unavailable
        query_vector = _unit(vectors[0])
        scores = {
            key: sum(a * b for a, b in zip(query_vector, _unit(v), strict=True))
            for key, v in zip(candidates, vectors[1:], strict=True)
        }
        load = result.get('load_duration')
        return scores, {
            'model': MODEL,
            'digest': digest,
            'candidates': len(scores),
            'load_ms': round(load / 1_000_000, 2) if type(load) is int and 0 <= load < 2**63 else None,
        }
    finally:
        _SLOT.release()
