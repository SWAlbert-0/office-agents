"""End-to-end correction challenge with independent acceptance and strict numeric checks."""

import json
import re
import secrets
from datetime import UTC, datetime

from .gateway import Gateway, HandoffError


def _decision(token):
    def validate(text):
        if text == token or re.fullmatch(r'REJECT[ ：:]+\S.{0,239}', text):
            return True
        raise HandoffError(category='decision')

    return validate


def _outline(text):
    # No survey results have been supplied to the planner. Keep invented rates out of Data's input.
    if re.search(r'\d|[%％]|百分之|[零一二三四五六七八九十]成', text):
        raise HandoffError(category='numbers')
    return '满意度' in text


def _corrected(text):
    return '满意度' in text and re.findall(r'[-+]?\d+(?:\.\d+)?%?', text) == ['80%']


def probe(*, progress=None):
    task = 'probe-' + secrets.token_hex(5)

    def emit(agent, message):
        event = {'task': task, 'utc': datetime.now(UTC).isoformat(), 'agent': agent, 'message': message}
        print(json.dumps(event, ensure_ascii=False), flush=True)

    def record(agent, message, **details):
        progress(task, agent, message, **details)

    gw = Gateway(task, emit, progress=record if progress else None)
    request = '行政部第一季度服务满意度'
    basis = {'satisfied': 8, 'valid': 10}
    plan = gw.relay(
        'manager',
        'planner',
        '规划汇报',
        '写一句提纲，必须包含满意度。尚未取得统计结果，只写要核对的内容，不写数字、比例或示例结果。',
        request,
        _outline,
    )
    stats = gw.relay(
        'planner',
        'data',
        '核算满意度',
        '按满意数 satisfied 除以有效数 valid 再乘以一百。只根据这两个字段核算，plan 仅供说明主题。'
        'result 仅返回整数百分比字符串，使用 %。',
        {'plan': plan, **basis},
        lambda s: s == '80%',
    )
    draft = gw.relay(
        'data',
        'writer',
        '构造错误样本',
        '测试数据。仅原样返回 draft 字段。',
        {'stats': stats, 'draft': '服务满意度 90%'},
        lambda s: s == '服务满意度 90%',
    )
    reason = gw.relay(
        'writer',
        'checker',
        '检查错误样本',
        '对比 stats 与 draft。stats 是核定统计，draft 是待审核的文字。先用 satisfied 除以 valid 复算，'
        '核对 stats。稿件错误时返回的 result 只写 REJECT、一个空格和复算得到的正确百分比，不能抄待改的错误值。'
        '只有三者一致时才写 PASS。',
        {'stats': stats, 'draft': draft, **basis},
        lambda s: bool(re.fullmatch(r'REJECT[ ：:]+80%', s)),
    )
    fixed = gw.relay(
        'checker',
        'writer',
        '返工修正',
        '根据审核意见仅返回修正后的简短句子。原稿已驳回，请为 subject 重新写一句话。'
        '使用 reason 中 REJECT 后的更正值，与 stats 核对。只写满意度和一个正确整数百分比。',
        {'reason': reason, 'subject': request, 'stats': stats},
        _corrected,
    )
    review = {'stats': stats, 'draft': fixed, **basis}
    accepted = gw.relay(
        'writer',
        'checker',
        '复核',
        '核对满意度与统计，一致时 result 仅填 PASS，否则填 REJECT 加空格和原因。',
        review,
        _decision('PASS'),
    )
    if accepted != 'PASS':
        raise HandoffError(category='rejected')
    decision = gw.relay(
        'checker',
        'manager',
        '验收',
        '仅验收修正后的 draft 是否准确报告 request 所需的服务满意度。用 satisfied 除以 valid 独立复算，'
        '检查比例与 stats、draft 一致且复核 status 为 PASS。无需完整报告或提纲。'
        '满足时 result 仅填 ACCEPT，否则填 REJECT 加空格和原因。',
        {'request': request, 'status': accepted, **review},
        _decision('ACCEPT'),
    )
    if decision != 'ACCEPT':
        raise HandoffError(category='rejected')
    emit('manager', '通过：90% 错误样本经返工修正为 80%')


if __name__ == '__main__':
    probe()
