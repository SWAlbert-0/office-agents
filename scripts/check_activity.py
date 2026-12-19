"""Controlled local Chrome replay. Never contact a gateway or submit to a model."""

import json
import time
from unittest.mock import patch

from check_editor import run

from office_api import main, writing
from office_tools import collect, export_pdf, render


def check():
    course_calls, author_calls, editor_calls = [], [], []

    def course(tid, scenario, prompt, directory, emit, *, progress, gateway=None):
        course_calls.append(scenario)
        data = collect(scenario)
        tech = scenario == 'tech'
        roles = ['planner', 'data', 'writer', 'checker'] + ([] if tech else ['writer', 'checker']) + ['manager']
        progress('manager', 'PRIVATE_PROMPT', kind='parsed')
        for step, role in enumerate(roles, 1):
            sender = roles[step - 2] if step > 1 else 'manager'
            info = {'step': step, 'target': role, 'title': 'PRIVATE_TITLE', 'attempt': 1}
            progress(sender, 'PRIVATE', kind='preparing', **info)
            if role == 'writer' and step == 3:
                progress(sender, 'PRIVATE', kind='unconfirmed', category='schema', **info)
                info['attempt'] = 2
                progress(sender, 'PRIVATE', kind='preparing', **info)
            progress(sender, 'PRIVATE', kind='sent', **info)
            if role == 'writer' and step == 3:
                time.sleep(32 if tech else 1.5)
            if role in ('data', 'checker'):
                tool = 'office_calculate' if role == 'data' else 'office_verify'
                progress(role, 'PRIVATE', kind='business_tool', tool=tool,
                         status='mismatch' if not tech and step == 4 else 'ok', **info)
            progress(role, 'PRIVATE', kind='received', relay_ms=25, prepare_ms=3, **info)
            if role == 'checker':
                if not tech and step == 4:
                    progress(role, '审核退回：满意度写为 90%，核算结果为 80%。', kind='rejected', round=1)
                else:
                    progress(role, 'PRIVATE', kind='approved', round=1 if tech else 2)
        markdown = render(scenario, data)
        (directory / 'report.md').write_text(markdown, encoding='utf8')
        if tech:
            export_pdf(markdown, directory / 'report.pdf')
        progress('manager', 'PRIVATE', kind='exported', basis=data['basis'])
        return markdown

    def reply(gateway, sender, key, prompt):
        if 'Reply READY only' in prompt:
            return 'READY'
        request = json.loads(prompt[prompt.index('{'):])
        role = request['sessionKey'].split(':')[1]
        name = request['message'].split('Use read on ')[1].split(' ')[0]
        packet = json.loads((gateway.root / role / name).read_text(encoding='utf8'))
        data = packet['data']
        if 'available' in data.get('brief', {}):
            author_calls.append(role)
            if role == 'planner':
                result = {'sections': [{'key': 'attendance', 'heading': '考勤复盘', 'goal': '明确跟进岗位',
                                         'uses': ['attendance']}]}
            elif role == 'data':
                result = {'priority': ['attendance'], 'focus': '复核考勤', 'limits': '不推断差异原因'}
            elif role == 'writer':
                time.sleep(2.5)
                text = '建议由主管复核。' if 'feedback' in data else '建议复核。'
                result = {'paragraphs': {'attendance': text}}
            else:
                refused = role == 'manager' and author_calls.count('manager') == 1
                result = {'passed': not refused, 'reason': '需要明确跟进岗位' if refused else '已逐项核对'}
        else:
            editor_calls.append(role)
            if role == 'writer':
                time.sleep(2)
            result = {'planner': 'attendance|PRIVATE_OUTLINE', 'data': 'PRIVATE_AUDIT',
                      'writer': '建议由考勤主管每周复核一次。', 'checker': 'PASS', 'manager': 'ACCEPT'}[role]
        return json.dumps({'receipt': packet['receipt'], 'result': result}, ensure_ascii=False)

    with patch.object(main, 'run_task', course), patch.object(writing, 'inference', return_value={}):
        run('activity', reply, team=True)
    assert course_calls == ['tech', 'admin', 'admin'], course_calls
    assert author_calls == ['planner', 'data', 'writer', 'checker', 'manager', 'writer', 'checker', 'manager'], author_calls
    assert editor_calls == ['planner', 'data', 'writer', 'checker', 'manager'], editor_calls
    print('PASS controlled activity replay, no model calls')


if __name__ == '__main__':
    check()
