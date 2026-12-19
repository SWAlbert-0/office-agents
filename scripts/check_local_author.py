"""Chrome confirmation flow with controlled Ollama replies and no external services."""

import json
from unittest.mock import patch

from check_editor import run

from office_flow import ollama


def check():
    calls = []

    def answer(path, body=None):
        if path == '/api/tags':
            return {
                'models': [
                    {'name': ollama.MODEL, 'model': ollama.MODEL, 'size': 3324173934, 'digest': 'f' * 64}
                ]
            }
        if path == '/api/show':
            return {'capabilities': ['completion']}
        assert path == '/api/chat'
        packet = json.loads(body['messages'][1]['content'])
        assert not any(k in str(packet) for k in ('PRIVATE_', '.csv', 'sessionKey'))
        if 'outline_slots' in packet:
            assert 'facts' not in packet and 'excerpts' not in packet
            role = 'planner'
            value = {
                'chapters': {
                    s['key']: {'heading': s['topic'], 'goal': '核对本期口径与后续工作'}
                    for s in packet['outline_slots']
                }
            }
        elif 'allowed_priority' in packet:
            role = 'data'
            value = {
                'focus': '核实适用口径',
                'limits': '不能作因果判断',
                'priority': packet['allowed_priority'],
            }
        elif 'candidate' in packet:
            role = 'manager' if 'review' in packet else 'checker'
            value = {
                'numbers': True,
                'citations': True,
                'logic': True,
                'style': '',
                'passed': True,
                'reason': '已逐项核对数字与引用。',
            }
        else:
            role = 'writer'
            value = {
                'paragraphs': {
                    s['key']: 'A' if s['key'] in packet.get('choices', {}) else '建议复查登记记录。'
                    for s in packet['approved']
                }
            }
        calls.append(role)
        return {
            'model': ollama.MODEL,
            'done': True,
            'message': {'role': 'assistant', 'content': json.dumps(value)},
        }

    def no_gateway(*args, **kwargs):
        raise AssertionError('Gateway should not be called')

    with patch.object(ollama, '_request', answer):
        run('local_author', no_gateway)
    assert calls == ['planner', 'data', 'writer', 'checker', 'manager'], calls
    print('PASS five controlled model stages, no gateway calls')


if __name__ == '__main__':
    check()
