"""P1 test using a deliberately wrong satisfaction rate."""
import json
import secrets
from datetime import datetime, timezone
from .gateway import Gateway


def probe():
    task = 'probe-' + secrets.token_hex(5)
    def emit(agent, message):
        print(json.dumps(dict(task=task, utc=datetime.now(timezone.utc).isoformat(), agent=agent,
                              message=message), ensure_ascii=False), flush=True)
    gw = Gateway(task, emit)
    plan = gw.relay('manager', 'planner', '规划汇报', '写一句提纲，必须包含满意度。',
                    '行政部第一季度服务满意度', lambda s: '满意度' in s)
    stats = gw.relay('planner', 'data', '核算满意度', '按满意数除以有效数，返回百分比，使用 %。',
                     dict(plan=plan, satisfied=8, valid=10), lambda s: '80%' in s)
    draft = gw.relay('data', 'writer', '构造错误样本', '测试数据。仅原样返回 draft 字段。',
                     dict(stats=stats, draft='服务满意度 90%'), lambda s: '90%' in s)
    reason = gw.relay('writer', 'checker', '检查错误样本', '对比 stats 与 draft，错误时返回 REJECT 和正确百分比。',
                      dict(stats=stats, draft=draft), lambda s: 'REJECT' in s and '80%' in s)
    fixed = gw.relay('checker', 'writer', '返工修正', '根据审核意见仅返回修正后的简短句子。',
                     dict(reason=reason, draft=draft), lambda s: '80%' in s and '90%' not in s)
    accepted = gw.relay('writer', 'checker', '复核', '核对数据，一致时仅返回 PASS。',
                        dict(stats=stats, draft=fixed), lambda s: s.strip() == 'PASS')
    gw.relay('checker', 'manager', '验收', '审核通过时仅返回 ACCEPT。',
             dict(status=accepted, draft=fixed), lambda s: s.strip() == 'ACCEPT')
    emit('manager', '通过：90% 错误样本经返工修正为 80%')


if __name__ == '__main__':
    probe()
