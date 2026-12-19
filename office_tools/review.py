"""Build a review copy from the same facts and authorized quotations used for export."""

import re
from decimal import Decimal
from itertools import pairwise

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


def period_series(facts):
    """Keep counts, gaps and ratios distinct. Rows are already in chronological order."""
    series = {}
    for key in ('attendance', 'surveys'):
        fact = facts.get(key, {})
        if _numbers(key, fact) or len(fact.get('table', [])) < 2:
            continue
        rows = fact['table']
        labels = (
            ('应到人日', '实到人日', '考勤差额', '出勤率')
            if key == 'attendance'
            else ('有效问卷数', '满意份数', '低分份数', '满意度')
        )
        for label, column in zip(labels, (1, 2, 'gap', 'rate'), strict=True):
            series[label] = {
                r[0]: (
                    r[1] - r[2]
                    if column == 'gap'
                    else Decimal(r[2]) / Decimal(r[1])
                    if column == 'rate'
                    else r[column]
                )
                for r in rows
            }
    return series


def period_extremes(facts):
    result = {}
    for name, series in period_series(facts).items():
        least, most = min(series.values()), max(series.values())
        if least == most:
            result[name] = {'各期相同': True}
        else:
            result[name] = {
                '最低': [k for k, v in series.items() if v == least],
                '最高': [k for k, v in series.items() if v == most],
            }
    return result


def period_facts(facts):
    """Expose every approved period value so reviewers can check month-level claims."""
    result = {}
    for key in ('attendance', 'surveys'):
        rows = facts.get(key, {}).get('table', [])
        if not rows:
            continue
        if key == 'attendance':
            result[key] = [
                {
                    'period': row[0],
                    'expected': row[1],
                    'attended': row[2],
                    'gap': row[1] - row[2],
                    'rate': row[3],
                }
                for row in rows
            ]
        else:
            result[key] = [
                {
                    'period': row[0],
                    'valid': row[1],
                    'satisfied': row[2],
                    'low': row[1] - row[2],
                    'rate': row[3],
                }
                for row in rows
            ]
    return result


_CN_DIGITS = {
    '零': 0,
    '〇': 0,
    '一': 1,
    '二': 2,
    '两': 2,
    '三': 3,
    '四': 4,
    '五': 5,
    '六': 6,
    '七': 7,
    '八': 8,
    '九': 9,
}


def _number_value(value):
    if value.isdigit():
        return int(value)
    if value == '十':
        return 10
    if '十' in value:
        left, right = value.split('十', 1)
        tens = _CN_DIGITS.get(left, 1) if left else 1
        ones = _CN_DIGITS.get(right, 0) if right else 0
        return tens * 10 + ones
    return _CN_DIGITS.get(value)


def _period_value_conflicts(text, facts):
    """Check explicit month values, including Chinese and Arabic numerals."""
    period_token = r'(?:20\d{2}[-年]\d{1,2}|[一二三四五六七八九十]{1,3}月)'
    value = r'(\d+(?:\.\d+)?|[零〇一二两三四五六七八九十]+)'
    results = []
    for sentence in re.split(r'[。！？；\n]', text.replace('**', '')):
        periods = re.findall(period_token, sentence)
        if len(periods) != 1:
            continue
        token = periods[0]
        for key in ('attendance', 'surveys'):
            rows = facts.get(key, {}).get('table', [])
            row = next((r for r in rows if r[0] == token or r[0].endswith('-' + token[:-1].zfill(2))), None)
            if row is None and token.endswith('月'):
                month = _number_value(token[:-1])
                row = next((r for r in rows if r[0].endswith(f'-{month:02d}')), None)
            if row is None:
                continue
            if key == 'surveys':
                checks = [
                    (
                        r'(?:低于满意标准的)?(?:有效评分|低分(?:问卷|评分)?)(?:有|为|是)?\s*'
                        + value
                        + r'\s*份',
                        row[1] - row[2],
                        '低分份数',
                    ),
                    (r'满意(?:份数|问卷)?(?:有|为|是)?\s*' + value + r'\s*份', row[2], '满意份数'),
                    (r'(?<!低于满意标准的)有效(?:问卷|评分)(?:有|为|是)?\s*' + value + r'\s*份', row[1], '有效问卷数'),
                    (r'满意度(?:为|是)?\s*(?:百分之)?' + value + r'(?:\s*%)?', row[3], '满意度'),
                ]
            else:
                checks = [
                    (
                        r'(?:应到与实到)?(?:相差|差额(?:为)?)[：:]?\s*' + value + r'\s*人日',
                        row[1] - row[2],
                        '考勤差额',
                    ),
                    (r'出勤率(?:为|是)?\s*' + value + r'\s*%', row[3], '出勤率'),
                    (r'应到(?:为|是)?\s*' + value + r'\s*人日', row[1], '应到人日'),
                    (r'实到(?:为|是)?\s*' + value + r'\s*人日', row[2], '实到人日'),
                ]
            for pattern, expected, label in checks:
                match = re.search(pattern, sentence)
                if not match:
                    continue
                actual = _number_value(match.group(1))
                if actual is None:
                    continue
                equal = abs(actual - expected) < 0.005 if isinstance(expected, float) else actual == expected
                if not equal:
                    results.append(f'{token}{label}写为 {actual}，核定值为 {expected}')
    return results


_PERIOD = re.compile(
    r'首月|首期|第一个月|中间月份|中间月|期中月份|末月|末期|最后一个月|(?:十[一二]?|[一二三四五六七八九])月'
)
_RANK = re.compile(
    r'(?P<name>应到与实到(?:之间)?(?:的)?(?:差额|之差)|应到与实到相差人日|考勤差额|人日差额|出勤缺口|缺勤人日|'
    r'应到人日|实到人日|出勤率|满意度|(?:满意|低分)(?:评价|问卷|评分)?(?:的)?(?:份数|数量)|有效问卷(?:的)?(?:份数|数量|数))'
    r'(?:为|是|在|达|分期|本期|各期|相对|全季|本季|季度|单月|的|最为)*'
    r'(?P<rank>最少|最多|最低|最高|少于|多于|高于|低于)'
)


def _period_index(period, keys):
    if period in ('末月', '末期', '最后一个月'):
        return -1
    if period in ('首月', '首期', '第一个月'):
        return 0
    if period in ('中间月份', '中间月', '期中月份'):
        return 1 if len(keys) == 3 else None
    months = ['一', '二', '三', '四', '五', '六', '七', '八', '九', '十', '十一', '十二']
    if period[:-1] in months:
        suffix = f'-{months.index(period[:-1]) + 1:02d}'
        matches = [i for i, k in enumerate(keys) if re.fullmatch(r'\d{4}-\d{2}', k) and k.endswith(suffix)]
        if len(matches) == 1:
            return matches[0]
    return None


def _metric_name(subject):
    if subject in ('满意度', '出勤率', '应到人日', '实到人日'):
        return subject
    for prefix, label in [('有效', '有效问卷数'), ('低分', '低分份数'), ('满意', '满意份数')]:
        if subject.startswith(prefix):
            return label
    return '考勤差额'


def rank_conflicts(text, series):
    # Check explicit periods only. Never infer an omitted subject across sentences.
    for sentence in re.split(r'[。！？；\n]', text.replace('**', '')):
        if re.search('不能|未必|并非|不代表|没有|无法|可能|是否|若|假设|建议|预计|同比|去年|目标', sentence):
            continue
        if (
            '考勤差额' in series
            and min(series['考勤差额'].values()) > 0
            and re.search(
                r'应到(?:人日)?[与和、]实到(?:人日)?(?:在多数月份|在部分月份|各期|均|基本|完全|保持|都)*(?:一致|相同|相等)',
                sentence,
            )
        ):
            yield '各期实到均少于应到，请勿将不同月份出勤率相同误写成应到与实到相同。'
        for match in _RANK.finditer(sentence):
            label = _metric_name(match['name'])
            if label not in series:
                continue
            values = list(series[label].values())
            periods = _PERIOD.findall(sentence[: match.start()])
            index = _period_index(periods[-1], series[label]) if periods else None
            if index is None:
                continue
            rank = match['rank']
            if rank.startswith('最'):
                reference = min(values) if rank in ('最少', '最低') else max(values)
                conflict = values[index] != reference
            else:
                targets = _PERIOD.findall(re.split('[，,]', sentence[match.end() :])[0])
                other = [_period_index(p, series[label]) for p in targets]
                conflict = any(
                    (values[index] >= values[i] if rank in ('少于', '低于') else values[index] <= values[i])
                    for i in other
                    if i is not None
                )
            if conflict:
                yield f'{label}的分期比较与明细表矛盾，请按该指标的实际高低核对，不能用另一项指标代替。'


_TREND = re.compile(
    r'(?P<name>满意度|(?:满意|低分)(?:评价|问卷|评分)?(?:的)?(?:份数|数量)|有效问卷(?:的)?(?:份数|数量|数))'
    r'(?:较(?:前期|上期|上月|之前)|有所|明显|逐月|持续|略有|出现|在末期|反而|却|也|呈现|为)*'
    r'(?P<verb>减少|下降|下滑|回落|降低|变少|增加|上升|增长|提高|增多|回升)'
)


def trend_conflicts(text, directions):
    if not directions:
        return
    for clause in re.split(r'[，。！？；\n]', text.replace('**', '')):
        if re.search(
            '未必|不能|不代表|不等于|不意味着|并非|并未|没有|无法|可能|是否|若|假设|建议|预计|同比|去年|目标|环比上季',
            clause,
        ):
            continue
        for match in _TREND.finditer(clause):
            subject = match['name']
            label = (
                '满意度'
                if subject == '满意度'
                else '有效问卷数'
                if subject.startswith('有效')
                else '低分份数'
                if subject.startswith('低分')
                else '满意份数'
            )
            change = -1 if match['verb'] in ('减少', '下降', '下滑', '回落', '降低', '变少') else 1
            if label in directions and change not in directions[label]:
                yield f'{label}的变化与分期表不符，请分别核对满意份数、有效问卷数和满意度。'


def examine(blocks, facts, excerpts, sections=None, joint=None):
    result = {k: [] for k in LABELS}
    counts = _counts(facts)
    series = period_series(facts)
    directions = {
        label: {(v > u) - (v < u) for u, v in pairwise(values.values())} for label, values in series.items()
    }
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
        result['numbers'].extend(prefix + x for x in trend_conflicts(text, directions))
        result['numbers'].extend(prefix + x for x in rank_conflicts(text, series))
        result['numbers'].extend(prefix + x for x in _period_value_conflicts(text, facts))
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
