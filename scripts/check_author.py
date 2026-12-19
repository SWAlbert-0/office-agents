"""Exercise Chrome with isolated, deterministic OpenClaw replies and a Checker outage."""

import json

from check_editor import run

from office_flow.gateway import HandoffError


def check():
    calls = []

    def reply(gateway, sender, key, prompt):
        if 'Reply READY only' in prompt:
            return 'READY'
        message = json.loads(prompt[prompt.index('{') :])
        role = message['sessionKey'].split(':')[1]
        name = message['message'].split('Use read on ')[1].split(' ')[0]
        packet = json.loads((gateway.root / role / name).read_text(encoding='utf8'))
        data = packet['data']
        calls.append(role)
        assert 'PRIVATE_' not in str(data) and '.csv' not in str(data)
        assert '模拟' in data['brief']['title']
        if role == 'planner':
            assert set(data) == {'brief'}
            assert set(data['brief']) == {'available', 'prompt', 'title', 'department', 'period'}
            kinds = list(data['brief']['available'])
            goals = {
                'services': '辨认业务高峰及记录覆盖月份',
                'surveys': '区分整体满意度和高峰月反馈',
                'projects': '逐项说明交付状态和待核里程碑',
                'attendance': '对照应到、实到与月度缺口',
            }
            sections = [
                {'key': k, 'heading': data['brief']['available'][k], 'goal': goals[k], 'uses': [k]}
                for k in kinds
            ]
            sections.insert(
                0,
                {
                    'key': 'joint',
                    'heading': '高峰月的服务承载情况',
                    'uses': kinds,
                    'goal': '对照服务量、出勤与问卷，列出无法从汇总数据推断的关系',
                },
            )
            sections.append(
                {
                    'key': 'review',
                    'heading': '后续复核安排',
                    'goal': '列出负责人和复核动作',
                    'uses': ['services', 'surveys'],
                }
            )
            result = {'sections': sections}
        elif role == 'data':
            assert len(data['joint']) == 3 and data['approved'][0]['heading'] == '服务量与高峰排班'
            assert all('projects' not in observation['keys'] for observation in data['joint'])
            assert data['approved'][-1]['uses'] == ['services', 'surveys']
            result = {
                'priority': ['services', 'surveys'],
                'focus': '先核对服务高峰月的问卷，再检查当月出勤。',
                'limits': '问卷未绑定业务流水，不能推算回收率或判断评分变化的原因。',
            }
        elif role == 'writer':
            paragraphs = {
                'services': '建议按高峰月的办理量复核窗口排班，另行收集日内等候时长。',
                'surveys': '低分反馈需单独核查，不能把月度样本当作全部办件的评价。',
                'projects': '建议逐项核对验收凭据，将在途事项纳入下次例会。',
                'attendance': '人日差额仅反映出勤记录，应另查排班和请假台账。',
                'joint': '建议把窗口排班与反馈回访分开记录，再按月复核。',
                'review': '建议由窗口主管汇总回访结果，交由运营例会复核。',
            }
            result = {'paragraphs': {s['key']: paragraphs[s['key']] for s in data['approved']}}
        else:
            assert data['candidate'][0]['heading'] == '服务量与高峰排班'
            if role == 'checker' and calls.count(role) <= 2:
                raise HandoffError('PRIVATE_simulated_outage')
            if role == 'manager':
                assert data['review']['passed']
            result = {
                'passed': True,
                'reason': '已核对高峰月份和有效问卷口径，未以同期变化推断因果。'
                if role == 'checker'
                else '正文覆盖已确认的资料与章节，区分了本期观察和后续排班建议。',
            }
        return json.dumps({'receipt': packet['receipt'], 'result': json.dumps(result, ensure_ascii=False)})

    run('author', reply)
    assert calls == ['planner', 'data', 'writer', 'checker', 'checker', 'checker', 'manager'], calls
    print('PASS simulated handoffs:', calls)


if __name__ == '__main__':
    check()
