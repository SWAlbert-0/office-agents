"""Real structured local inference against synthetic data through the authoring API."""

import json
import os
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    if not __debug__ or sys.argv[1:] != ['--live-local']:
        raise SystemExit('Use --live-local to run the installed Qwen model on simulated data')
    runtime = ROOT / '.runtime'
    runtime.mkdir(exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix='direct-ollama-', dir=runtime))
    os.environ.update(
        OFFICE_API_DIR=str(out / 'db'), OFFICE_MODE='personal', OFFICE_TEAM_DIR=str(out / 'no-gateway')
    )
    from office_api.main import app
    from office_flow.ollama import MODEL, installed
    from scripts.check_review import run

    ids = []
    result = {
        'started': datetime.now(UTC).isoformat(),
        'provider': 'ollama',
        'model': MODEL,
        'digest': installed(),
        'passed': False,
    }
    print('Local trial', out.name, flush=True)
    with TestClient(app) as client:
        start = time.monotonic()
        try:
            run(client, out, direct=True, started=ids.append)
            result['passed'] = True
        except Exception as exc:  # noqa: BLE001 - export only error types, never raw user data
            result['error'] = type(exc).__name__
        result['seconds'] = round(time.monotonic() - start, 3)
        if ids:
            job = client.get('/api/author/' + ids[0]).json()
            assert job['engine'] == 'ollama'
            events = [
                e['details'] for e in client.get('/api/tasks/' + ids[0]).json()['events'] if 'details' in e
            ]
            assert not any(e['kind'] in ('sent', 'received', 'business_tool') for e in events)
            generations = [e for e in events if e['kind'] == 'local_generation']
            result.update(
                status=job['status'],
                stage=job['stage'],
                calls=len(generations),
                input=sum(e.get('prompt_eval_count', 0) for e in generations),
                output=sum(e.get('eval_count', 0) for e in generations),
                issues=[e.get('category') for e in events if e['kind'] == 'unconfirmed'],
                steps=[
                    {
                        'stage': s['stage'],
                        'round': s['round'],
                        'ms': s['elapsed_ms'],
                        'passed': s['content'].get('passed'),
                        'rubric': s['content'].get('rubric'),
                        'local_check': bool(s['content'].get('local_check')),
                    }
                    for s in job['steps']
                ],
            )
            if result['passed']:
                assert len(generations) >= 5 and result['input'] > 0 and result['output'] > 0
    (out / 'result.json').open('x', encoding='utf8').write(json.dumps(result, ensure_ascii=False, indent=2))
    print({k: v for k, v in result.items() if k not in ('digest', 'steps')})
    return int(not result['passed'])


if __name__ == '__main__':
    sys.exit(main())
