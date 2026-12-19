"""A disposable local-only course recording, launched by p0.mjs --ollama --record-local."""

import hashlib
import json
import os
import socket
import subprocess
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import uvicorn

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
from scripts.check_ollama_course import PROMPTS
from scripts.check_ollama_probe import check_root, usage
from scripts.course_evidence import inspect_runs
from scripts.stability import monitor


def digest(data):
    return hashlib.sha256(data).hexdigest()


def record(root, port):
    origin = f'http://127.0.0.1:{port}'
    out = root / 'recording'
    out.mkdir()
    result = {'model': 'ollama/qwen3.5:4b', 'runs': []}
    env = {k: v for k, v in os.environ.items() if not k.startswith(('OPENCLAW_', 'OFFICE_'))}
    for scene, prompt in PROMPTS.items():
        folder = out / ('take-' + scene)
        before = Counter(usage(root))
        start = time.monotonic()
        code = subprocess.run(
            ['node', 'scripts/record_course.cjs', origin, str(folder), '--scene', scene, '--local-demo'],
            timeout=450,
            env=env,
            cwd=PROJECT,
            check=False,
        ).returncode
        counts = dict(Counter(usage(root)) - before)
        rows = inspect_runs(root, port, counts)['runs']
        seen = [r for r in rows if r['case'] == scene]
        row = seen[0] if len(seen) == 1 else {'case': scene, 'verified': False}
        row.update(elapsed_with_video=round(time.monotonic() - start, 3), observed=counts, passed=False)
        result['runs'].append(row)
        if code == 0 and row['verified']:
            info = json.loads((folder / scene / 'summary.json').read_bytes())
            row['seconds'] = info['observedMs'] / 1000
            row['passed'] = bool(
                counts.get('assistant_events')
                and not counts.get('unverified')
                and row['request_sha256'] == digest(prompt.encode())
                and info['prompt'] == prompt
                and info['provider'] == 'ollama'
                and info['success']
                and info['submissions'] == 1
                and not info['pageErrors']
                and not info['blocked']
                and all(
                    digest((folder / scene / ('report.' + ext)).read_bytes()) == value
                    for ext, value in row['files'].items()
                )
            )
        with (out / (scene + '.json')).open('x', encoding='utf8') as file:
            json.dump(row, file, ensure_ascii=False, indent=2)
        print(scene, 'verified', row['passed'], counts, flush=True)
    if not all(row['passed'] for row in result['runs']):
        return False
    subprocess.run(
        [
            'node',
            'scripts/transcode_course.cjs',
            str(out / 'combined'),
            str(out / 'take-tech'),
            str(out / 'take-admin'),
        ],
        timeout=120,
        env=env,
        cwd=PROJECT,
        check=True,
    )
    return True


def main():
    if not __debug__ or sys.argv[1:] not in ([], ['--soak']):
        raise SystemExit('Launch with node scripts/p0.mjs --ollama --record-local [--soak]')
    root = check_root()
    api = root / 'course-api'
    api.mkdir()
    os.environ.update(OFFICE_API_DIR=str(api), OFFICE_MODE='personal')
    from office_api.main import app
    from office_api.writing import inference

    backend = inference()
    assert backend['available'] and backend['tools'] and backend['provider'] == 'ollama'
    assert backend['model'] == 'qwen3.5:4b' and not usage(root).get('assistant_events')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        sock.listen(20)
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level='error'))
        worker = threading.Thread(target=server.run, kwargs={'sockets': [sock]})
        worker.start()
        try:
            deadline = time.monotonic() + 20
            while not server.started:
                if not worker.is_alive() or time.monotonic() >= deadline:
                    raise RuntimeError('Local API did not start')
                time.sleep(0.1)
            if '--soak' not in sys.argv:
                return record(root, port)
            with (root / 'stability.jsonl').open('x', encoding='utf8') as log, ThreadPoolExecutor(1) as pool:
                sampling = pool.submit(
                    monitor, 30, 30, port, gateway_port=int(os.environ['OFFICE_PORT']), output=log
                )
                passed = record(root, port)
                print('Video checks complete. Waiting for 30 minutes of sampling.', flush=True)
                return sampling.result() == 0 and passed
        finally:
            server.should_exit = True
            worker.join(10)


if __name__ == '__main__':
    sys.exit(int(not main()))
