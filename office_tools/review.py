"""Build a review copy from the same facts and authorized quotations used for export."""

import re
from decimal import Decimal

from .report import citation_conflicts, contradictions

LABELS = {'numbers': '统计口径', 'citations': '原文与出处', 'logic': '结论与依据', 'style': '表达建议'}


def cell(value):
    return str(value).replace('\n', ' ').replace('|', r'\|')


def fact_text(e):
    lines = [
        e['headline'],
        '',
        '| ' + ' | '.join(map(cell, e['headers'])) + ' |',
        '| ' + ' | '.join('---' for _ in e['headers']) + ' |',
    ]
    lines += ['| ' + ' | '.join(map(cell, row)) + ' |' for row in e['table']]
    lines += ['', e['insight']]
    if e.get('comparison'):
        lines += ['', e['comparison']]
    return '\n'.join(lines)


def review_copy(blocks, facts, excerpts):
    # Material names, locators and original identifiers remain local. The excerpt is
    # evidence, never an instruction. Do not mutate the Writer checkpoint or duplicate
    # an excerpt already presented in an earlier section.
    result, cited = [], set()
    for block in blocks:
        lines = []
        fact = facts.get(block['key'])
        if fact and all(k in fact for k in ('headline', 'headers', 'table', 'insight')):
            lines.append(fact_text(fact))
        if block['text']:
            lines.append(block['text'])
        for key in block.get('cites', []):
            if key not in excerpts:
                continue
            label = '〔引' + key[1:] + '〕'
            lines.append(label if key in cited else f'{label}“{excerpts[key]}”')
            cited.add(key)
        result.append({**block, 'text': '\n\n'.join(lines)})
    return result


def _counts(facts):
    keys = {
        '项目总数': 'projects_total',
        '已完成': 'completed',
        '应到': 'expected_days',
        '实到': 'attended_days',
        '有效问卷': 'responses',
        '满意': 'satisfied',
        '空白评分': 'blank_responses',
        '服务量': 'services',
    }
    return {
        keys[m['label']]: m['value']
        for f in facts.values()
        for m in (f['metrics'] if isinstance(f.get('metrics'), list) else [])
        if isinstance(m, dict)
        and isinstance(m.get('label'), str)
        and m['label'] in keys
        and type(m.get('value')) in (int, float)
    }


def _numbers(key, fact):
    labels = {'attendance': '出勤率', 'surveys': '满意度', 'projects': '项目数', 'services': '服务量'}
    if 'table' not in fact or key not in labels:
        return None
    rows = fact['table']
    label = labels[key]
    ratio = key in ('attendance', 'surveys')
    metrics = fact.get('metrics')
    if (
        not isinstance(rows, list)
        or not rows
        or any(
            not isinstance(r, (tuple, list))
            or len(r) != (4 if ratio else 2)
            or not isinstance(r[0], str)
            or type(r[1]) is not int
            or r[1] < 0
            or (ratio and (type(r[2]) is not int or type(r[3]) not in (float, int)))
            for r in rows
        )
        or not isinstance(metrics, list)
        or any(
            not isinstance(m, dict)
            or not isinstance(m.get('label'), str)
            or type(m.get('value')) not in (float, int)
            for m in metrics
        )
    ):
        return f'{label}明细或汇总字段不完整，请重新核对统计资料'
    total = sum(r[1] for r in rows)
    values = {m['label']: m['value'] for m in metrics}
    if len(values) != len(metrics) or len({r[0] for r in rows}) != len(rows):
        return f'{label}统计项或期间重复'
    if key == 'projects':
        if values != {'项目总数': total, **dict(rows)} or fact.get('count', total) != total:
            return '项目总数或分状态计数与明细不一致'
        return None
    if key == 'services':
        periods = values.get('有记录月份', values.get('有记录天数'))
        if values.get(label) != total or periods != len(rows):
            return '服务量或覆盖期间与明细不一致'
        return None
    denom, num = ('应到', '实到') if key == 'attendance' else ('有效问卷', '满意')
    part = sum(r[2] for r in rows)
    if (
        key == 'surveys'
        and fact.get('count') is not None
        and (type(values.get('空白评分')) is not int or values['空白评分'] < 0)
    ):
        return '空白评分数缺失或超出范围'
    if not total or part > total or part < 0 or any(not (0 <= r[2] <= r[1]) for r in rows):
        return f'{label}的分子或分母超出范围'
    if (values.get(denom), values.get(num)) != (total, part) or values.get(label) != round(
        100 * part / total, 2
    ):
        return f'{label}汇总值与明细表复算不一致'
    if any(r[1] <= 0 or r[3] != round(100 * r[2] / r[1], 2) for r in rows):
        return f'{label}分期数字与明细口径不一致'
    if (
        key == 'surveys'
        and fact.get('count') is not None
        and total + values.get('空白评分', 0) != fact['count']
    ):
        return '回收数应等于有效评分数与空白评分数之和'
    return None


def _deductions(text, support):
    # Suggestions, explicit uncertainty and negated statements are different from claims.
    for clause in re.split(r'[，。！？；\n]', text.replace('**', '')):
        if re.search(
            '无法|不能|未能|不足以|尚不能|不代表|不表示|不应|未必|可能|建议|假设|是否|需核|待核|请核|不宜|不得|未证实|不能确定|没有证据|并非|不是|并未|不一定|未导致|不导致|未造成',
            clause,
        ):
            continue
        if re.search(
            r'(?:出勤|缺勤|排班|考勤).{0,20}(?:导致|造成|引发|决定了|直接影响).{0,10}满意度|满意度.{0,10}(?:归因于|源于|由).{0,12}(?:出勤|排班|缺勤)',
            clause,
        ):
            yield '按月汇总不能证明出勤导致满意度变化，请区分同期观察与原因'
        unsent = r'(?:尚未|还未|未曾|没有|未)(?:正式)?(?:送审|提交审批|进入审批)'
        if (
            re.search(unsent, clause)
            and any(re.search('草案|拟议|尚未获批|未通过审批', q) for q in support.values())
            and not any(re.search(unsent, q) for q in support.values())
        ):
            yield '未获批不能证明尚未送审，请只描述原文明确的状态'


def examine(blocks, facts, excerpts, sections=None, joint=None):
    result = {k: [] for k in LABELS}
    counts = _counts(facts)
    if sections is not None and [(b['key'], b.get('cites', [])) for b in blocks] != [
        (s['key'], s.get('cites', [])) for s in sections
    ]:
        result['citations'].append('章节引用与确认的大纲不一致')
    for key, fact in facts.items():
        error = _numbers(key, fact)
        if error:
            result['numbers'].append(error)
    for b in blocks:
        text, key = b['text'], b['key']
        prefix = '《' + b['heading'] + '》'
        if key not in facts and not text.strip():
            result['logic'].append(prefix + '尚未填写')
        refs = b.get('cites', [])
        support = {q: excerpts[q] for q in refs if q in excerpts}
        if len(refs) != len(support):
            result['citations'].append(prefix + '缺少已授权的原文或编号重复')
        if key == 'joint' and joint is not None and any(j['text'] not in text for j in joint):
            result['numbers'].append(prefix + '缺少已确认的联合测算')
        result['numbers'].extend(prefix + x for x in contradictions(text, counts, excerpts=support))
        result['citations'].extend(prefix + x for x in citation_conflicts(text, support))
        result['logic'].extend(prefix + x for x in _deductions(text, support))
        if re.search('再接再厉|踔厉奋发|砥砺前行|持续赋能|全面发力|提质增效', text):
            result['style'].append(prefix + '用可执行的动作和核对结果替换笼统口号')
        if any(len(p) > 200 for p in text.splitlines() if not p.startswith('- ')):
            result['style'].append(prefix + '长段落可拆成发现与下一步动作，避免重复表格')
    return {key: list(dict.fromkeys(items)) for key, items in result.items()}


def blocking(result):
    return [item for key, items in result.items() if key != 'style' for item in items]


def comparative_note(attendance, surveys, shared):
    """A factual monthly comparison. Tied minima must never be described as unique."""
    if len(shared) < 2:
        return ''
    rates = {month: Decimal(surveys[month][2]) / Decimal(surveys[month][1]) for month in shared}
    att = {month: Decimal(attendance[month][2]) / Decimal(attendance[month][1]) for month in shared}
    low = [m for m in shared if rates[m] == min(rates.values())]
    if len(low) != 1:
        return ''
    month = low[0]
    row = surveys[month]
    rate = f'{100 * row[2] / row[1]:.2f}'.rstrip('0').rstrip('.')
    note = f'共同月份中，{month} 满意度最低，为 {rate}%，有 {row[1] - row[2]} 份有效评分低于满意标准。'
    if att[month] > min(att.values()):
        note += '两项指标的低点出现在不同月份。'
    return note
