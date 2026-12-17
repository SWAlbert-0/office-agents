"""Produce report text and check its required facts against the supplied data snapshot."""

import re
from collections import Counter

from .data import SCENARIOS


def render(scenario: str, data: dict) -> str:
    if scenario not in SCENARIOS or scenario != data['scenario'] or (
        data['department'], data['period']
    ) != SCENARIOS[scenario]:
        raise ValueError('报告场景与数据范围不一致')
    m = data['metrics']
    if scenario == 'tech':
        lines = [
            '# 2026年第二季度技术部工作汇报',
            '## 项目进度',
            f"本季度共跟进 {m['projects_total']} 个项目，已完成 {m['completed']} 个，进行中 {m['in_progress']} 个。",
            *(f"- {r['name']}（{r['status']}）" for r in data['projects']),
            '## 人员考勤',
            f"应出勤 {m['expected_days']} 人日，实际出勤 {m['attended_days']} 人日，出勤率 {m['attendance_rate']:g}%。",
            '## 成果统计',
            f"本季度共登记 {m['achievements']} 项成果。",
            *(f'- {item}' for item in data['highlights']),
            '## 下一步计划',
            '优先推进在建项目的验收准备，复查上线服务的稳定性和告警响应情况。',
        ]
    else:
        lines = [
            '# 2026年第一季度行政部工作汇报',
            '## 行政服务满意度',
            f"行政服务满意度为 {m['satisfaction_rate']:g}%。有效问卷 {m['responses']} 份，其中满意 {m['satisfied']} 份。",
            f"按五分制统计，评分达到 {m['satisfaction_min_score']} 分计为满意。空白问卷 {m['blank_responses']} 份，未计入分母。",
            '## 服务办理情况',
            f"本季度办理行政服务 {m['services']} 件。问卷结果仅反映有效样本的意见。",
            *(f'- {item}' for item in data['highlights']),
            '## 下一步计划',
            '回访低分评价对应的服务事项，记录处理结果，并在办结时邀请用户评价。',
        ]
    lines.extend(['## 数据来源', '本报告使用模拟数据。' + '、'.join(data['sources']) + '。'])
    return '\n\n'.join(lines) + '\n'


def check(scenario: str, data: dict, markdown: str) -> list[str]:
    try:
        baseline = render(scenario, data)
    except (KeyError, TypeError, ValueError):
        return ['数据缺失或场景不匹配']
    required = [s for s in baseline.splitlines() if s]
    actual = [s.strip() for s in markdown.splitlines() if s.strip()]
    issues = []
    if not actual or actual[0] != required[0] or sum(s.startswith('# ') for s in actual) != 1:
        issues.append('一级标题缺失、重复或与部门季度不一致')
    if any(s.startswith('#') and not re.match(r'^#{1,2} [^# ]', s) for s in actual):
        issues.append('标题应使用一级或二级 Markdown 标题')
    expected_headers = [s for s in required if s.startswith('## ')]
    if [s for s in actual if s in expected_headers] != expected_headers:
        issues.append('必需章节缺失、重复或顺序错误')
    # The writer may add qualitative observations, but only sourced facts can carry figures.
    section = ''
    present = set()
    for line in actual:
        if line.startswith('## '):
            section = line
        present.add((section, line))
    for line in required[1:]:
        if line.startswith('## '):
            section = line
        elif section != '## 下一步计划' and (section, line) not in present:
            issues.append(f'{section[3:]}缺少或改动了核验内容：{line}')
    if '## 下一步计划' in actual:
        following = actual[actual.index('## 下一步计划') + 1:]
        if not following or following[0].startswith('#'):
            issues.append('下一步计划为空')
    numbers = r'\d+(?:\.\d+)?%?'
    if Counter(re.findall(numbers, baseline)) != Counter(re.findall(numbers, markdown)):
        issues.append('报告数据与统计结果不一致或包含未核实数字')
    return issues
