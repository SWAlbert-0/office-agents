"""Local report requests and cross-source observations from workspace summaries only."""

import re
import unicodedata
from decimal import ROUND_HALF_UP, Decimal

from .datasets import lowest_attendance
from .review import comparative_note

__all__ = ['combine', 'resolve']

_LABELS = {
    'attendance': '人员考勤',
    'projects': '项目进度',
    'surveys': '服务满意度',
    'services': '服务办理量',
}
_TOPIC = re.compile(
    r'(?P<attendance>(?:人员|员工)?(?:考勤|出勤率?|满勤|缺勤率?|到岗率?|实到|应到|人日|打卡|签到|迟到|早退|请假))|'
    r'(?P<projects>项目(?:进度|状态|交付|完成率?|推进)?|进度|交付|里程碑|工期|结项|延期|完工|验收|完成率)|'
    r'(?P<surveys>(?:服务|客户|用户)?(?:满意[度率]?|问卷|评分|好评率?|差评率?|评价|反馈)|服务质量)|'
    r'(?P<services>(?:服务办理|服务|办理|办件|办结|办事|受理|业务|工单|接待|处理)'
    r'(?:总量|量|数量|次数|人次|件数|数|情况))'
)
_EXCLUDE = re.compile(
    r'排除|忽略|略去|省略|去掉|剔除|跳过|除去|无需|别(?:写|看|提|分析)|'
    r'不(?:要(?!只)|用|必|需|看|含|写|提|分析|涉及|包括|考虑|统计|纳入|关注|展示|列出)'
)
_FOCUS = re.compile(r'优先|首先|先(?:看|写|分析|讲|说|谈|列)|重点|突出|着重|侧重|强调')
_ORIGIN = re.compile(
    r'(不(?:要|用|含|需)?|排除|忽略|无需)?(?:使用|采用|用|选)?(?:已)?(示例|样例|导入|上传)的?(?:数据|资料)?'
)
_GENERAL = re.compile(r'综合|全面|概览|总览|所有|全部|工作情况|总结|汇总|报告|汇报|概况|复盘|[年月季简]报')
_DIGITS = str.maketrans('零一二三四五六七八九〇○两', '0123456789002')
_CN = '[零〇○一二两三四五六七八九十]'


def _number(match):
    digits = match[0].translate(_DIGITS)
    if '十' in digits:
        tens, _, units = digits.partition('十')
        return (tens or '1') + (units or '0')
    return digits


def _period(text, scopes, warnings):
    # Parse all time references before deciding on a scope. Never turn an invalid
    # month or a request for a range into a full year of data.
    text = re.sub(rf'(\d{{4}})(?={_CN}+[月季])', r'\1年', text)
    text = re.sub(rf'{_CN}{{1,4}}(?=[年月季Qq])', _number, text)
    text = re.sub(r'(?<!\d)(\d{4})(?:[-./](\d+)|(\d{2}))(?!\d)月?', r'\1年\2\3月', text)
    years = set(re.findall(r'(?<!\d)([1-9]\d{3})(?!\d)', text))
    parts = set()
    invalid = re.search(
        rf'(?<!\d)0\d{{3}}(?!\d)|半年|月(?:[-./]\d|\d+日|[上中下]旬)|'
        rf'(?:\d|{_CN})[-~至到、和及]第?\d+[月季]',
        text,
    )
    for match in re.finditer(r'Q(\d+)|(\d+)季|(\d+)月', text, re.IGNORECASE):
        q, quarter, month = match.groups()
        number = q or quarter or month
        if len(number) > 2 or not 1 <= int(number) <= (12 if month else 4):
            invalid = True
            break
        # A focus month inside an already specified quarter does not narrow the report.
        if (
            month
            and parts == {f'Q{(int(month) - 1) // 3 + 1}'}
            and re.search(r'(?:关注|重点|突出|详述|侧重)[^,。;!?\n]{0,8}$', text[: match.start()])
        ):
            continue
        parts.add(f'-{int(number):02}' if month else f'Q{int(number)}')
    if invalid or len(years) > 1 or len(parts) > 1:
        warnings.append('期间有误或包含多个范围，请指定一个有效的年份、季度或月份。')
        return ''
    suffix = next(iter(parts), '')
    if years and (suffix or not re.search('季度|季报|月报|上月|本月|下月|[Qq]', text)):
        return next(iter(years)) + suffix
    if suffix and not years and not re.search(r'今年|去年|明年|前年|本年|\d年', text):
        possible = {p for p in scopes if p.endswith(suffix)}
        if len(possible) == 1:
            period = possible.pop()
            warnings.append(f'未指定年份，按该部门唯一匹配的期间 {period} 识别，请确认。')
            return period
    warnings.append('请明确报告期间，提供年份及需要的季度或月份。')
    return ''


def _topics(text):
    text = re.sub(r'(?<!排)除(?:了)?([^,。;!?\n]{1,60}?)(?:以外|之外|外)', r'排除\1,', text)
    order, excluded, priority = [], set(), []
    end = 0
    omit = focus = False
    for match in _TOPIC.finditer(text):
        kind = match.lastgroup
        gap = text[end : match.start()]
        # Carry modifiers across coordinated nouns, but reset them for a new clause.
        if not re.fullmatch(r'(?:情况|数据|统计|部分)?(?:、|及|和|与|或|以及|跟)*', gap):
            before = re.split(r'[,。;!?\n]|但是|而是|改为', gap)[-1]
            omit = bool(_EXCLUDE.search(before))
            focus = bool(_FOCUS.search(before))
        end = match.end()
        after = text[end : end + 12]
        if omit or re.match(
            r'(?:情况|数据|部分)?请?(?:除外|忽略|略过|省略|跳过|不(?:写|看|提|要|用|需|纳入|分析))'
            r'(?:写|分析)?(?:[,。;!?]|$)',
            after,
        ):
            excluded.add(kind)
        else:
            order.append(kind)
            if focus or re.match(r'(?:情况|数据)?(?:优先|为主|放在前面)', after):
                priority.append(kind)
    return [kind for kind in dict.fromkeys(priority + order) if kind not in excluded], excluded


def _normalized(text):
    text = unicodedata.normalize('NFKC', text).casefold()
    return re.sub(r'[ \t]+', '', re.sub(r'(?<=\d)[ \t]+(?=\d)', ',', text))


def _department(text, datasets, warnings):
    # Mask longer names first so 项目管理中心 neither matches 管理中心 nor requests projects.
    names = {}
    for data in datasets:
        for name in data.get('scopes', {}):
            if name.strip():
                names.setdefault(_normalized(name), set()).add(name)
    matched = set()
    for term in sorted(names, key=lambda n: (-len(n), n)):
        if term in text:
            matched.update(names[term])
            text = text.replace(term, ' ')
    if len(matched) != 1:
        warnings.append(
            '识别到多个部门，请只指定一个。' if matched else '未匹配到已知部门，请填写资料中的完整部门名。'
        )
        return '', text
    return matched.pop(), text


def _complete(period, scopes):
    if '-' in period:
        return True
    start = 3 * int(period[-1]) - 2 if 'Q' in period else 1
    required = {f'{period[:4]}-{m:02}' for m in range(start, start + (3 if 'Q' in period else 12))}
    return required.issubset(scopes)


def resolve(prompt: str, datasets: list[dict]) -> dict:
    """Resolve known scope and ordered kinds. Only unambiguous IDs enter sources."""
    warnings, sources = [], {}
    department, text = _department(_normalized(prompt), datasets, warnings)
    scopes = {p for d in datasets for p in d.get('scopes', {}).get(department, [])}
    period = _period(text, scopes, warnings)
    kinds, excluded = _topics(_ORIGIN.sub('', text))
    result = {
        'department': department,
        'period': period,
        'kinds': kinds,
        'sources': sources,
        'warnings': warnings,
    }
    if not department or not period:
        return result
    if not kinds and not _GENERAL.search(text) and not excluded:
        warnings.append('未识别到资料类型，请指定考勤、项目、满意度、办理量或综合报告。')
        return result

    origins = set()
    for negation, origin in _ORIGIN.findall(text):
        sample = origin in ('示例', '样例')
        origins.add(not sample if negation else sample)
    if len(origins) > 1:
        warnings.append('请明确选择示例资料或导入资料，避免混用。')
        return result
    options = {k: set() for k in _LABELS}
    partial = False
    for data in datasets:
        sid, kind = data['id'], data['kind']
        available = data.get('scopes', {}).get(department, [])
        if kind not in options or period not in available or kind in excluded:
            continue
        if origins and sid.startswith('sample-') not in origins:
            continue
        if kind == 'attendance' and not _complete(period, available):
            partial = True
            continue
        options[kind].add(sid)

    if partial and (not kinds or 'attendance' in kinds):
        warnings.append('已排除缺少部分月份的人员考勤资料，请核对月度汇总是否齐全。')
    if not kinds:
        kinds.extend(k for k in options if options[k])
        if not kinds:
            warnings.append('所选部门和期间没有符合要求的可用资料，请核对范围及排除项。')
    for kind in kinds:
        ids = options[kind]
        if len(ids) == 1:
            sources[kind] = next(iter(ids))
        elif ids:
            warnings.append(f'{_LABELS[kind]}有多份匹配资料，请手动选择一份。')
        elif kind != 'attendance' or not partial:
            warnings.append(f'所选部门和期间未匹配到{_LABELS[kind]}资料，请核对或补充。')
    if len({sid.startswith('sample-') for sid in sources.values()}) > 1:
        sources.clear()
        warnings.append('匹配结果同时含示例和导入资料，未自动选择，请确认来源。')
    return result


_PAIRS = {
    ('services', 'attendance'): '同月办理强度',
    ('services', 'surveys'): '服务峰值月的问卷反馈',
    ('projects', 'attendance'): '项目完成比例与考勤差额',
    ('attendance', 'surveys'): '出勤与同期问卷反馈',
    ('projects', 'services'): '项目进度与服务规模',
    ('projects', 'surveys'): '项目状态与问卷评分',
}


def _ratio(numerator, denominator):
    value = numerator / denominator
    if 0 < value < 0.01:
        return f'{value:.2g}'
    return f'{value:.2f}'.rstrip('0').rstrip('.')


def _intensity(services, attendance):
    shared = sorted(services.keys() & attendance.keys())
    if not shared:
        return '办理量和考勤没有共同月份，无法核算每实到人日的办理量。'
    months = [m for m in shared if attendance[m][2] > 0]
    if not months:
        return '共同月份的实到人日均为 0，无法计算办理强度。'
    total = sum(services[m][1] for m in months)
    actual = sum(attendance[m][2] for m in months)
    # Use decimal half-up rounding for work volume, consistent with spreadsheet ROUND.
    intensity = (Decimal(total) / Decimal(actual)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    rate = str(intensity).rstrip('0').rstrip('.') if intensity else _ratio(total, actual)
    text = (
        f'按同月记录汇总，{"、".join(months)} 共办理 {total} 次，实到 {actual} 人日，'
        f'办理强度为 {rate} 次/人日。'
    )
    if len(months) < len(shared):
        text += '实到为 0 人日的月份未纳入。'
    if services.keys() != attendance.keys():
        text += '仅一侧有记录的月份未纳入。'
    return text + '该指标不能衡量个人效率。'


def _feedback(row):
    valid, satisfied = row[1:3]
    return f'同月有 {valid} 份有效问卷，其中 {satisfied} 份满意，满意度为 {_ratio(100 * satisfied, valid)}%。'


def _peak(services, surveys):
    if not services:
        return '缺少分月服务量，无法确定峰值月并核对同月问卷。'
    peak = max(row[1] for row in services.values())
    months = sorted(m for m, row in services.items() if row[1] == peak)
    valid = {m for m, row in surveys.items() if row[1] > 0}
    month = next((m for m in months if m in valid), months[0])
    if len(services) == 1:
        text = f'只有 {month} 的办理量记录，合计 {peak} 次。'
    elif len(months) == len(services):
        text = f'各月办理量并列，均为 {peak} 次。以 {month} 对照问卷。'
    else:
        rank = '并列最高' if len(months) > 1 else '最高'
        text = f'在有记录的月份中，{month} 服务量{rank}，共办理 {peak} 次。'
    if month not in valid:
        if valid.isdisjoint(services):
            return text + '服务量和有效问卷没有共同月份，无法核对同月满意度。'
        return text + '峰值月未见有效问卷，无法核对同月满意度。'
    return text + _feedback(surveys[month]) + '问卷与办理记录没有逐笔对应关系，无法计算问卷回收率。'


def _attendance_feedback(attendance, surveys):
    shared = sorted(m for m in attendance.keys() & surveys.keys() if attendance[m][1] and surveys[m][1])
    if not shared:
        return '考勤与有效问卷没有可计算出勤率和满意度的共同月份，无法按月对照。'
    lows = lowest_attendance(attendance[m] for m in shared)
    month, expected, actual = lows[0][:3]
    rate = _ratio(100 * actual, expected)
    if len(lows) > 1:
        scope = (
            f'{len(shared)} 个共同月份的出勤率均为 {rate}%。'
            if len(lows) == len(shared)
            else f'共同月份中有 {len(lows)} 个月出勤率并列最低，均为 {rate}%。'
        )
        lead = scope + f'以 {month} 为例，'
    elif len(shared) == 1:
        lead = f'{month} 出勤率为 {rate}%。'
    else:
        lead = f'在 {len(shared)} 个共同月份中，{month} 出勤率最低，为 {rate}%。'
    return (
        lead
        + _feedback(surveys[month])
        + comparative_note(attendance, surveys, shared)
        + '满意度按满意份数除以有效评分份数计算，空白评分不计入分母。两项记录仅按月份对照，无法推断因果关系。'
    )


def _project_comparison(projects, kind, other):
    counts = {m['label']: m['value'] for m in projects['metrics']}
    values = {m['label']: m['value'] for m in other['metrics']}
    total, done = counts['项目总数'], counts['已完成']
    if not total:
        return '本期项目总数为 0，无法计算完成比例或与其他资料对照。'
    if kind == 'attendance':
        expected, actual = values['应到'], values['实到']
        return (
            f'本期 {total} 个项目中已完成 {done} 个，完成比例为 {_ratio(100 * done, total)}%。'
            f'考勤应到 {expected} 人日，实到 {actual} 人日，差额为 {expected - actual} 人日。'
            '考勤未按项目拆分，两项仅作并列对照，不能推断因果关系。'
        )
    pending = f'本期尚有 {total - done} 个项目未完成。'
    if kind == 'services':
        return (
            pending + f'服务量在 {len(other["table"])} 个有记录的月份合计 {values["服务量"]} 次。'
            '项目按记录日期归入本期，缺少逐月进度，无法判断服务高峰与项目延期是否同时发生。'
        )
    valid, satisfied = values['有效问卷'], values['满意']
    return (
        pending + f'{valid} 份有效问卷中有 {valid - satisfied} 份评分低于 4 分。'
        '问卷未关联具体项目，不能将评分归因于项目进度。'
    )


def combine(evidence: dict) -> list[dict]:
    """Compare pairs of aggregate tables. Keys identify the two sources for each observation."""
    observations = []
    for (left, right), heading in _PAIRS.items():
        if left not in evidence or right not in evidence:
            continue
        a, b = evidence[left], evidence[right]
        if a.get('sample', False) != b.get('sample', False):
            text = '两份资料分别来自示例和导入数据，统计对象可能不同，未作联合计算。'
        elif left == 'projects':
            text = _project_comparison(a, right, b)
        else:
            first, second = ({row[0]: row for row in data['table']} for data in (a, b))
            if right == 'attendance':
                text = _intensity(first, second)
            elif left == 'services':
                if len({row[1] for row in first.values()}) < 2:
                    heading = '办理量与同期问卷反馈'
                text = _peak(first, second)
            else:
                text = _attendance_feedback(first, second)
        if len(text) > 260:
            text = '汇总数值过长，请核对两份资料的汇总表及计量单位。'
        observations.append({'keys': [left, right], 'heading': heading, 'text': text})
    return observations
