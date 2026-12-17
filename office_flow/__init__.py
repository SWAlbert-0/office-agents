"""Office report workflow. Only an accepted, independently checked draft is exported."""
import json
import re
from pathlib import Path

from .gateway import Gateway, HandoffError


def run_task(task_id: str, scenario: str, prompt: str, output_dir: Path, emit) -> str:
    from office_tools import collect, render, check, export_pdf

    gw = Gateway(task_id, emit)
    tech = scenario == 'tech'
    sections = '项目进度、人员考勤、成果统计' if tech else '行政服务满意度、服务办理情况'
    emit('manager', '正在解析部门、季度和输出要求')
    brief = gw.parse_request(prompt, scenario)
    emit('manager', brief)
    outline = gw.relay('manager', 'planner', '确定大纲与指标',
                       f'按{sections}规划简洁的汇报大纲，包含各项原文标题和下一步计划。',
                       {'request': prompt, 'brief': brief, 'required': sections},
                       lambda text: all(name in text for name in sections.split('、')))
    emit('planner', outline[:300])
    data = collect(scenario)
    emit('data', '已读取并校验模拟数据：' + '、'.join(data['sources']))
    metrics = data['metrics']
    rate = metrics['attendance_rate' if tech else 'satisfaction_rate']
    focus = '出勤率' if tech else '满意度'
    summary = gw.relay('planner', 'data', '复算核心指标',
                       f'根据原始计数核算{focus}，返回一行含分子、分母和百分比的摘要，百分比不保留多余小数，使用 ASCII %。',
                       {'outline': outline, 'metrics': metrics},
                       lambda text: bool(re.search(rf'(?<![\d.]){rate:g}(?:\.0+)?\s*%', text)))
    emit('data', summary[:200])
    baseline = render(scenario, data)
    notes = {'outline': outline, 'statistics': summary, 'verified_report': baseline}
    audit = []
    for attempt in range(2):
        proposed = gw.relay('checker' if attempt else 'data', 'writer', '按审核意见改写' if attempt else '撰写完整工作汇报',
                            'result 返回完整 Markdown 汇报字符串。原样保留 verified_report 的所有标题、事实行、列表和来源，'
                            '在主标题下新增一句简短的定性总结，改写下一步计划为可执行建议。新增文字不写数字，禁止链接、代码块和虚构事实。',
                            notes, lambda text: len(text) <= 3000 and '## ' in text and not re.search(r'[<>]|\]\(', text))
        # Only repair harmless layout errors. Rewriting a metric requires a new Writer turn.
        draft = re.sub(r'^(#{1,2})(?![# ])', r'\1 ', proposed.strip().removeprefix('```markdown').removesuffix('```').strip(), flags=re.M)
        draft = '\n\n'.join(line.strip() for line in draft.splitlines() if line.strip()) + '\n'
        issues = check(scenario, data, draft)
        verdict = gw.relay('writer', 'checker', '核对指标、完整性与格式',
                           '对照 metrics 检查报告数据、标题与章节，计划为建议无需数据支持。无错误只返回 PASS，有错误返回 REJECT 和具体原因。',
                           {'metrics': metrics, 'draft': draft, 'issues': issues},
                           lambda text: text.strip() == 'PASS' or text.startswith('REJECT'))
        audit.append({'review': verdict, 'checks': issues})
        emit('checker', '数据、章节和格式复核通过' if verdict == 'PASS' and not issues else '审核退回：' + verdict[:200])
        if verdict == 'PASS' and not issues:
            break
        notes['feedback'] = audit[-1]
        notes['previous'] = proposed
    else:
        raise HandoffError('Review failed twice')
    gw.relay('checker', 'manager', '验收审核结论', '审核通过且无检查问题时仅返回 ACCEPT。',
             audit[-1], lambda text: text.strip() == 'ACCEPT')
    if tech:
        export_pdf(draft, output_dir / 'report.pdf')
    (output_dir / 'report.md').write_text(draft, encoding='utf8')
    (output_dir / 'audit.json').write_text(json.dumps(audit, ensure_ascii=False), encoding='utf8')
    emit('manager', '已导出 Markdown 和 PDF' if tech else '已导出 Markdown')
    return draft
