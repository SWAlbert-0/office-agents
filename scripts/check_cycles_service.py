"""Run via stdin with check_team_service on PYTHONPATH in a disposable offline team service only."""

import io
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from check_team_service import User
from pypdf import PdfReader


def check_calendar():
    writer = User()
    reviewer = User()
    assert (
        os.getuid() == 1000
        and os.getenv('OFFICE_MODE') == 'team'
        and os.getenv('OFFICE_SMOKE') == 'disposable'
    )
    for _ in range(80):
        try:
            state = writer.call('session')
            break
        except OSError:
            time.sleep(0.1)
    else:
        raise RuntimeError('Service unavailable')
    assert state['setup'] and state['team']
    writer.join('operations')
    reviewer_id = reviewer.join('reviewer', writer.call('invites', {})['code'])
    folder = Path('.runtime/api') / writer.call('feeds')['folder']
    folder.mkdir(parents=True)
    location = {'filename': '服务.sqlite', 'tab': 'ledger'}
    path = folder / location['filename']
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('CREATE TABLE ledger (部门 TEXT,日期 TEXT,办理量 INTEGER)')
        db.execute("INSERT INTO ledger VALUES('运营组','2026-02-15',100)")
    preview = writer.call('feeds/inspect', location)
    source = writer.call(
        'feeds/local',
        location
        | {
            'digest': preview['digest'],
            'name': '本机服务记录',
            'kind': 'services',
            'mapping': {'department': '部门', 'date': '日期', 'count': '办理量'},
        },
    )
    reviewer.call('feeds/' + source['id'], expected=404)
    reviewer.call('feeds/inspect', location, expected=422)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("INSERT INTO ledger VALUES('运营组','2026-03-15',80)")
    pid = writer.call(
        'schedules',
        {
            'name': '服务月报',
            'period': '2026-03',
            'department': '运营组',
            'feeds': [source['id']],
            'hour': 9,
            'active': True,
            'targets': {'services': 100},
            'threshold': 20,
            'workflow': {'template': 'operations', 'reviewer': reviewer_id, 'note': '核对办理量。'},
        },
    )['id']
    url = 'schedules/' + pid
    reviewer.call(url, expected=404)
    deadline = time.monotonic() + 85
    while time.monotonic() < deadline:
        item = writer.call(url)
        if item['history']:
            break
        time.sleep(1)
    run = item['history'][0]
    assert run['mode'] == 'auto' and run['state'] == 'created'
    assert run['info']['sources'][0]['version'] == 2
    assert run['info']['metrics']['services']['mom'] == -20
    assert writer.call(url + '/run', {'period': '2026-03', 'version': 1})['doc'] == run['doc']
    assert len(writer.call('workspace')['reports']) == 1
    report = 'reports/' + run['doc']
    reviewer.call(report, expected=404)
    draft = writer.call(report)
    assert draft['status'] == 'draft' and draft['layout']['edition'] == 'operations'
    assert draft['scheduled_review']['id'] == reviewer_id
    assert draft['exhibits']['services']['series']['history']['points'][-2:] == [
        ['2026-02', 100],
        ['2026-03', 80],
    ]
    writer.call(report + '/submit', {'version': 1, 'reviewer': reviewer_id})
    reviewer.call(report + '/decision', {'version': 2, 'action': 'approve'})
    assert writer.call(url)['history'][0]['status'] == 'final'
    pdf = reviewer.call(report + '/export/pdf', binary=True)
    text = ''.join(''.join(p.extract_text().split()) for p in PdfReader(io.BytesIO(pdf)).pages)
    assert '环比下降20%' in text and '快照v2' in text and b'/FontFile2' in pdf
    print('PASS production clock tick, SQLite v2, private draft, idempotency, review and embedded PDF')


if __name__ == '__main__':
    check_calendar()
