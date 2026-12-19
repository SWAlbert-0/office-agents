"""One isolated real-model test per role. No previous role output feeds a later test."""
import json
import secrets
from datetime import UTC, datetime

from .gateway import Gateway

CASES = {
    'manager': ('将技术部2026年第二季度工作汇报需求拆成四步任务，分别包含规划、数据、撰写、审核四个原词。', ['规划','数据','撰写','审核']),
    'planner': ('规划技术部季度汇报大纲，按顺序列出项目进度、人员考勤、成果统计和下一步计划。', ['项目进度','人员考勤','成果统计','下一步计划']),
    'data': ('根据考勤记录计算出勤率，甲组实到288人日应到300，乙组实到300人日应到300。列出总数和百分比，使用 ASCII %。', ['588','600','98%']),
    'writer': ('输出 Markdown 片段。二级标题为工作成果，正文写明统一身份认证和日志检索平台已上线。', ['## 工作成果','统一身份认证','日志检索平台']),
    'checker': ('核对报告中的满意度 90%。实际共10份有效问卷、8份满意。错误时明确返回 REJECT 和正确百分比，使用 ASCII %。', ['REJECT','80%']),
}


def main():
    test = 'unit-' + secrets.token_hex(5)
    gateway = Gateway(test, lambda *_: None)
    failures = []
    for role, (case, required) in CASES.items():
        answer = gateway._call(role, f'agent:{role}:{test}', case + '独立完成，禁止委派，直接给出简短答案。')
        matched = all(term in answer for term in required)
        if not matched:
            failures.append(role)
        result = {'utc': datetime.now(UTC).isoformat(), 'task': test, 'agent': role,
                  'case': case, 'output': answer, 'required': required, 'passed': matched}
        print(json.dumps(result, ensure_ascii=False), flush=True)
    if failures:
        raise SystemExit('Check failed: ' + ', '.join(failures))


if __name__ == '__main__':
    main()
