"""Exercise explicit task continuations in Chrome. Simulated model outages only."""

import json

from check_editor import run

from office_flow.gateway import HandoffError


def main():
    calls = {'quarter': [], 'edit': []}
    interrupted = {}

    def answer(gw, sender, key, prompt):
        if 'Reply READY only' in prompt:
            return 'READY'
        if ':brief-' in key:
            calls['quarter'].append('brief')
            return json.dumps({'scenario': 'admin', 'brief': '行政部第一季度满意度'})
        request = json.loads(prompt[prompt.index('{') :])
        role = request['sessionKey'].split(':')[1]
        packet = json.loads((gw.root / role / 'inbox' / (key.split(':office-')[1] + '.json')).read_bytes())
        payload = packet['data']
        edit = isinstance(payload.get('brief'), dict)
        kind = 'edit' if edit else 'quarter'
        calls[kind].append(role)
        if edit:
            assert 'PRIVATE_' not in str(payload) and not payload.get('facts')
        if role == ('manager' if edit else 'checker') and interrupted.setdefault(kind, gw.task) == gw.task:
            raise HandoffError(category='timeout')
        result = {
            'planner': 'attendance|按原文核对' if edit else '行政服务满意度、服务办理情况',
            'data': '建议核对' if edit else '8/10=80%',
            'writer': '建议统计岗核对日结单。' if edit else payload.get('verified_report'),
            'checker': 'PASS',
            'manager': 'ACCEPT',
        }[role]
        return json.dumps({'receipt': packet['receipt'], 'result': result})

    run('continuation', answer)
    assert calls['quarter'] == [
        'brief',
        'planner',
        'data',
        'writer',
        'checker',
        'checker',
        'checker',
        'manager',
    ], calls
    assert calls['edit'] == ['planner', 'data', 'writer', 'checker', 'manager', 'manager', 'manager'], calls
    print('PASS simulated outages, no repeated planning, data or writing calls')


if __name__ == '__main__':
    main()
