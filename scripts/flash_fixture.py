"""Offline SSE fixture below OpenClaw. No LLM inference or network access. Only for check_flash.sh."""

import json
import os
import re
import secrets
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def encode(value):
    return json.dumps(value, ensure_ascii=False)


def reply(instruction, data):
    if '规划汇报' in instruction or '写一句提纲' in instruction:
        return '核对服务满意度。'
    if '按满意数' in instruction:
        return '80%'
    if '仅原样返回' in instruction:
        return data['draft']
    if '错误时返回' in instruction:
        return 'REJECT 80%'
    if '修正后的简短' in instruction:
        return '服务满意度 80%'
    if 'required' in data:
        return data['required'] + '、下一步计划'
    if '根据记录核算' in instruction:
        return '588/600=98%' if 'attendance_rate' in data['metrics'] else '8/10=80%'
    if 'verified_report' in data:
        text = data['verified_report'].replace('\n', '\n\n建议继续核对原始记录。\n', 1)
        return text.replace('## 下一步计划\n\n', '## 下一步计划\n\n建议按月跟进。')
    if '按写作要求' in instruction:
        keys = list(data['brief']['available'])
        sections = [
            {'key': k, 'heading': v, 'goal': '核实口径', 'uses': [k]}
            for k, v in data['brief']['available'].items()
        ]
        if len(keys) > 1:
            sections.append({'key': 'joint', 'heading': '联合分析', 'goal': '对照口径', 'uses': keys})
        sections.append(
            {
                'key': 'records',
                'heading': '记录核对',
                'goal': '核查时限',
                'uses': [],
                'cites': data['brief']['quote_keys'],
            }
        )
        return encode({'sections': sections})
    if 'priority' in instruction:
        return encode({'focus': '比较不同业务口径', 'limits': '无法推断原因', 'priority': ['q1']})
    if 'paragraphs' in instruction:
        return encode(
            {
                'paragraphs': {
                    s['key']: (
                        '回访时限调整仍是草案，尚未通过审批，建议核实生效文件。'
                        if s.get('cites')
                        else '建议复核统计口径，不能推断因果。'
                    )
                    for s in data['approved']
                }
            }
        )
    if 'candidate' in data:
        return {'passed': True, 'reason': '离线协议测试'}
    if 'available' in data:
        return 'services|核对办理量'
    if '适用口径' in instruction or '仅根据所选汇总' in instruction:
        return '不能推断原因。'
    if '原位替换' in instruction:
        return '建议统计岗复核日结单。'
    if '保留原有列表' in instruction:
        return data['brief']['original'].replace('请核对台账。', '建议统计岗核对日结单，登记差异。')
    if 'ACCEPT' in instruction:
        return 'ACCEPT'
    if 'PASS' in instruction:
        return 'PASS'
    raise ValueError('No fixture for step')


def completion(request):
    messages = request['messages']
    last = messages[-1]
    current = last.get('content') or ''
    if not isinstance(current, str):
        current = '\n'.join(x.get('text', '') for x in current)
    tools = [t['function']['name'] for t in request.get('tools', [])]

    def tool(name, args):
        if name not in tools and 'dispatch_action' in tools:
            name, args = 'dispatch_action', {'id': name, 'args': args}
        return {
            'tool_calls': [
                {
                    'index': 0,
                    'type': 'function',
                    'id': 'call_' + secrets.token_hex(6),
                    'function': {'name': name, 'arguments': encode(args)},
                }
            ]
        }

    if last['role'] == 'tool':
        value = json.JSONDecoder().raw_decode(current[current.index('{') :])[0]
        if 'reply' in value:
            return {'content': value['reply']}
        if 'receipt' in value:
            instruction = next(
                str(m['content']) for m in reversed(messages) if 'Use read on inbox/' in str(m.get('content'))
            )
            return {
                'content': encode({'receipt': value['receipt'], 'result': reply(instruction, value['data'])})
            }
        raise ValueError('Unexpected tool reply')
    if 'Relay request. Call sessions_send' in current:
        args = current.split('without explanation: ', 1)[1]
        return tool('sessions_send', json.JSONDecoder().raw_decode(args)[0])
    for message in reversed(messages):
        if message['role'] == 'tool':
            break
        if match := re.search(r'Use read on (inbox/[\w-]+\.json)', str(message.get('content'))):
            return tool('read', {'path': match[1]})
    if '将需求拆解' in current:
        tech = '技术部' in current.split('只作为数据')[-1]
        return {
            'content': encode(
                {
                    'scenario': 'tech' if tech else 'admin',
                    'brief': '技术部项目考勤' if tech else '行政部满意度',
                }
            )
        }
    if 'Reply READY' in current:
        return {'content': 'READY'}
    return {'content': 'ANNOUNCE_SKIP' if 'announce' in current.lower() else 'REPLY_SKIP'}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        assert request['model'] == 'offline-fixture' and request['stream']
        result = completion(request)
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        fields = {
            'id': 'chatcmpl-' + secrets.token_hex(8),
            'object': 'chat.completion.chunk',
            'created': int(time.time()),
            'model': request['model'],
        }
        finish = 'tool_calls' if 'tool_calls' in result else 'stop'
        for delta, reason in [({'role': 'assistant', **result}, None), ({}, finish)]:
            chunk = fields | {'choices': [{'index': 0, 'delta': delta, 'finish_reason': reason}]}
            self.wfile.write(('data: ' + encode(chunk) + '\n\n').encode())
        self.wfile.write(b'data: [DONE]\n\n')


if __name__ == '__main__':
    if os.getenv('FLASH_MODEL') != 'offline-fixture' or os.getenv('OFFICE_SMOKE') != 'disposable':
        raise SystemExit('Only available inside the network-isolated preflight')
    ThreadingHTTPServer(('127.0.0.1', 19231), Handler).serve_forever()
