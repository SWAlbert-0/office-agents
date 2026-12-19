"""Run the native editor in local Chrome against disposable data and a simulated gateway."""

import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from office_api.main import create_app
from office_flow.gateway import Gateway


def fixture(gateway, agent, key, prompt):
    if 'Reply READY only' in prompt:
        return 'READY'
    request = json.loads(prompt[prompt.index('{') :])
    target = request['sessionKey'].split(':')[1]
    name = request['message'].split('Use read on ')[1].split(' ')[0]
    packet = json.loads((gateway.root / target / name).read_text(encoding='utf8'))
    assert '请确认负责人' not in str(packet) and '现场反馈' not in str(packet)
    if target == 'writer':
        assert packet['data']['brief']['original'] == '加强跟进'
    result = {
        'planner': 'attendance|明确复核责任与频次',
        'data': '不对差异原因做推断。',
        'writer': '由考勤专员每周核对一次排班和请假记录',
        'checker': 'PASS',
        'manager': 'ACCEPT',
    }[target]
    return json.dumps({'receipt': packet['receipt'], 'result': result})


def run(name='editor', reply=fixture, *, prepare=None, team=False):
    """Serve one browser scenario with a disposable team, API and Chrome profile."""
    runtime = ROOT / '.runtime'
    runtime.mkdir(exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix=f'{name}-check-', dir=runtime))
    print(out, flush=True)
    with (
        tempfile.TemporaryDirectory(dir=runtime) as tmp,
        patch.object(Gateway, '_call', reply),
        patch.dict(os.environ, OFFICE_TEAM_DIR=str(Path(tmp) / 'team'), TMP=tmp, TEMP=tmp, TMPDIR=tmp),
        socket.socket() as sock,
    ):
        if prepare:
            prepare(out)
        sock.bind(('127.0.0.1', 0))
        sock.listen(20)
        app = create_app(data_dir=Path(tmp) / 'api', team=team)
        server = uvicorn.Server(uvicorn.Config(app, log_level='error'))
        worker = threading.Thread(target=server.run, kwargs={'sockets': [sock]})
        worker.start()
        try:
            subprocess.run(
                ['node', str(ROOT / 'scripts' / f'check_{name}.cjs'), str(sock.getsockname()[1]), str(out)],
                cwd=ROOT,
                check=True,
                timeout=120,
            )
        finally:
            server.should_exit = True
            worker.join(5)


if __name__ == '__main__':
    run()
