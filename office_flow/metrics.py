"""Authorize one receiver's native tool for one handoff. No arbitrary paths or source text."""

import json
import re
from contextlib import contextmanager
from pathlib import Path
from time import time

TOOLS = {'data': 'office_calculate', 'checker': 'office_verify'}


def runtime(root: Path, port: int) -> dict:
    try:
        record = json.loads((root / 'office-runtime.json').read_text(encoding='utf8'))
        if (
            isinstance(record, dict)
            and record.get('port') == port
            and record.get('provider') in ('online', 'ollama', 'unknown')
            and isinstance(record.get('model'), str)
            and re.fullmatch(r'[a-zA-Z0-9._:/-]{1,96}', record['model'])
            and not re.search(r'(?i)sk-|bearer|token|secret', record['model'])
        ):
            return {**{k: record[k] for k in ('provider', 'model')}, 'tools': record.get('tools') is True}
    except (ValueError, OSError):
        pass
    return {'provider': 'unknown', 'model': '', 'tools': False}


def course_rows(data):
    rows = data['basis']['rows']
    if data['scenario'] == 'tech':
        return {'attendance': [[r['attended'], r['expected']] for r in rows]}
    threshold = data['metrics']['satisfaction_min_score']
    return {'surveys': [[int(r['score'] >= threshold), 1] for r in rows if r['score'] is not None]}


def measures_for(payload, course):
    if course:
        return course
    if not isinstance(payload, dict):
        return {}
    if 'satisfied' in payload and 'valid' in payload:
        return {'surveys': [[payload['satisfied'], payload['valid']]]}
    # Smart authoring is allowed to use only the approved monthly/weekly aggregates.
    return {
        key: [[row[2], row[1]] for row in item['table']]
        for key, item in payload.get('facts', {}).items()
        if key in ('attendance', 'surveys') and item.get('table')
    }


def claims_for(payload, measures):
    if 'facts' in payload:
        # The application inserts the headline/summary blocks after qualitative drafting.
        return {
            key: [
                float(m['value'])
                for m in payload['facts'][key]['metrics']
                if m['label'] in ('出勤率', '满意度')
            ]
            for key in measures
        }
    draft = payload.get('draft', '')
    return {key: [float(x) for x in re.findall(r'([+-]?\d+(?:\.\d+)?)\s*[%％]', draft)] for key in measures}


@contextmanager
def grant(root, step, role, measures, claims):
    directory = root / 'metric-jobs'
    directory.mkdir(mode=0o700, exist_ok=True)
    path = directory / (step + '.json')
    receipt = directory / (step + '.result')
    with path.open('x', encoding='utf8') as out:
        json.dump(
            {
                'role': role,
                'step': step,
                'measures': measures,
                'claims': claims,
                'expires': int((time() + 175) * 1000),
            },
            out,
        )
    try:
        yield receipt
    finally:
        path.unlink(missing_ok=True)


def verified_result(file, step, role, measures, claims):
    try:
        row = json.loads(file.read_text(encoding='utf8'))
    except (ValueError, OSError):
        return None
    values = {}
    mismatch = False
    for key, rows in measures.items():
        numerator = sum(n for n, _ in rows)
        denominator = sum(d for _, d in rows)
        if denominator <= 0:
            return None
        percent = round(100 * numerator / denominator, 2)
        values[key] = {'numerator': numerator, 'denominator': denominator, 'percent': percent}
        if role == 'checker' and (not claims.get(key) or any(n != percent for n in claims[key])):
            mismatch = True
    expected = {
        'role': role,
        'step': step,
        'name': TOOLS[role],
        'metrics': values,
        'status': 'mismatch' if mismatch else 'ok',
    }
    return expected if row == expected else None
