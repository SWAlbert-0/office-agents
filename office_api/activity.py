"""Read-only activity for a single task. Never forward free-form model output."""

import asyncio
import json
import re
from time import monotonic
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse

from office_flow.author import STAGES
from office_flow.gateway import DIAGNOSTICS, ROLES

from .identity import actor, check_session

_BATCH = 64
_INTERVAL = 0.65
_ACTIVE = ('queued', 'running')
_After = Annotated[int, Query(ge=0, le=2**31 - 1)]
_KINDS = ('parsing', 'parsed', 'started', 'preparing', 'sent', 'received', 'unconfirmed',
          'collected', 'metric', 'approved', 'rejected', 'exported', 'reused', 'local_generation')
_TOOLS = {'data': 'office_calculate', 'checker': 'office_verify'}
_PERCENT = r'(?:100(?:\.0{1,4})?|[0-9]{1,2}(?:\.[0-9]{1,4})?)%'
_AUTHOR = {
    '已保存本次建报依据，等待规划大纲。': 'prepared',
    '大纲已确认，按此生成初稿。': 'confirmed',
    '按用户要求从未完成的步骤继续。': 'resumed',
    '草稿已保存，可进入编辑器复核。': 'published',
}


def _project(row, seq, scenario):
    agent = row['agent'] if row['agent'] in ROLES else 'system'
    try:
        raw = json.loads(row['details'] or '{}')
    except (ValueError, RecursionError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    kind, target = raw.get('kind'), raw.get('target')
    details = {'kind': kind if kind in _KINDS else 'recorded'}
    if kind == 'native_reply' and target in ROLES:
        details.update(kind=kind, target=target)
    if target in ROLES and kind in ('preparing', 'sent', 'unconfirmed'):
        details['target'] = target
    if kind == 'business_tool' and target in ('data', 'checker') and (
        raw.get('tool') == _TOOLS[target] and raw.get('status') in ('ok', 'mismatch')
    ):
        details.update(kind=kind, target=target, tool=_TOOLS[target], status=raw['status'])
    for key in ('attempt', 'round', 'step', 'prepare_ms', 'relay_ms', 'elapsed_ms'):
        value = raw.get(key)
        if type(value) is int and (0 if key.endswith('_ms') else 1) <= value <= 2**31 - 1:
            details[key] = value
    if kind == 'unconfirmed' and isinstance(raw.get('category'), str) and raw['category'] in DIAGNOSTICS:
        details['category'] = raw['category']
    if kind == 'metric' and raw.get('metric') in ('出勤率', '满意度') and (
        isinstance(raw.get('value'), str) and re.fullmatch(_PERCENT, raw['value'])
    ):
        details.update(metric=raw['metric'], value=raw['value'])
    # Only the exact, program-generated discrepancy can cross this boundary. Other
    # reviews and unapproved prose stay in the original, owner-only stage results.
    message = row['message']
    if kind == 'rejected':
        mismatch = re.fullmatch(rf'审核退回：(出勤率|满意度)写为 ({_PERCENT})，核算结果为 ({_PERCENT})。', message)
        if mismatch:
            details.update(metric=mismatch[1], proposed=mismatch[2], verified=mismatch[3])
    if not raw and scenario == 'author':
        # These fixed markers are committed together with the corresponding checkpoint.
        if agent in STAGES and message == STAGES[agent] + '已保存。':
            details['kind'] = 'checkpoint'
        elif agent in ('checker', 'manager') and message == STAGES[agent] + '已退回，须修订。':
            details['kind'] = 'rejected'
        elif agent == 'manager':
            details['kind'] = _AUTHOR.get(message, 'recorded')
    return {'seq': seq, 'agent': agent, 'time': row['time'], 'details': details}


def _snapshot(store, task_id, after):
    # Events are append-only. Number them within this task to avoid leaking global
    # rowid gaps (other accounts' activity). The by_task index is in rowid order.
    with store.connection() as db:
        if store.team:
            check_session(db)
        task = db.execute('SELECT scenario,status,created_at FROM tasks WHERE id=? AND owner=actor()',
                          (task_id,)).fetchone()
        if not task:
            raise HTTPException(404, '任务不存在。')
        state = dict(task)
        if task['scenario'] == 'author':
            run = db.execute('SELECT stage,round,revision,engine FROM author_runs WHERE task_id=?',
                             (task_id,)).fetchone()
            if run:
                state.update(run)
        rows = db.execute('''SELECT time,agent,message,details FROM events WHERE task_id=?
                             ORDER BY rowid LIMIT ? OFFSET ?''', (task_id, _BATCH + 1, after)).fetchall()
    events = [_project(row, i, task['scenario']) for i, row in enumerate(rows[:_BATCH], after + 1)]
    return dict(state, events=events, seq=after + len(events), more=len(rows) > _BATCH)


async def _stream(request, store, task_id, packet):
    previous = None
    heartbeat = monotonic()
    while not await request.is_disconnected():
        seq = packet['seq']
        state = (seq, packet['status'], packet.get('revision'))
        if state != previous:
            yield f'id: {seq}\nevent: activity\ndata: {json.dumps(packet, ensure_ascii=False)}\n\n'
            previous = state
            heartbeat = monotonic()
        elif monotonic() - heartbeat >= 10:
            yield ': keepalive\n\n'
            heartbeat = monotonic()
        if not packet['more']:
            if packet['status'] not in _ACTIVE:
                return
            await asyncio.sleep(_INTERVAL)
        try:
            packet = await run_in_threadpool(_snapshot, store, task_id, seq)
        except HTTPException as exc:
            # HTTP response headers are already committed. Stop without sending
            # any further task data or retrying under a different account.
            yield f'event: denied\ndata: {exc.status_code}\n\n'
            return


def router(store):
    api = APIRouter(prefix='/api/tasks/{task_id}/activity')

    def require_session(request):
        # accounts.guard validates the cookie and any supplied header. Make the
        # document-bound header mandatory here, even though these routes are GETs.
        if store.team and (not actor() or not request.headers.get('X-Office-Session')):
            raise HTTPException(403, '请从当前登录的工作台查看进度。')

    @api.get('')
    def activity(task_id: str, request: Request, after: _After = 0):
        require_session(request)
        return _snapshot(store, task_id, after)

    @api.get('/stream')
    async def stream(task_id: str, request: Request, after: _After = 0):
        require_session(request)
        last = request.headers.get('Last-Event-ID')
        if last is not None:
            if not re.fullmatch('[0-9]{1,10}', last) or int(last) > 2**31 - 1:
                raise HTTPException(422, '无效的活动序号。')
            after = max(after, int(last))
        packet = await run_in_threadpool(_snapshot, store, task_id, after)
        return StreamingResponse(_stream(request, store, task_id, packet), media_type='text/event-stream',
                                 headers={'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'})

    return api
