"""Bounded report exhibits computed exclusively from a frozen source edition."""

import os
from collections import defaultdict
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from . import cycles
from .data import settings
from .datasets import _percent, analyze

EDITIONS = {
    'operations': ('运营分析', '4169DB'),
    'delivery': ('项目进度', '008763'),
    'office': ('行政简报', 'AA5015'),
}


def value_text(n):
    if n is None:
        return '缺数'
    return str(int(n)) if n == int(n) else str(n)


def _metric(kind, rows, required_months):
    if not rows or (kind == 'attendance' and len(rows) != required_months):
        return None
    if kind == 'services':
        return sum(r['count'] for r in rows)
    if kind == 'projects':
        return sum(r['status'] == '已完成' for r in rows)
    if kind == 'attendance':
        return _percent(sum(r['attended'] for r in rows), sum(r['expected'] for r in rows))
    scores = [r['score'] for r in rows if r['score'] is not None]
    return _percent(sum(v >= 4 for v in scores), len(scores)) if scores else None


def _groups(rows, previous, field, kind, label, unit, dept, *, required_months=None):
    groups, prior = defaultdict(list), defaultdict(list)
    for target, dataset in [(groups, rows), (prior, previous)]:
        for row in dataset:
            target[row[field]].append(row)
    if not groups:
        return None
    name = {'department': '部门', 'category': '业务类别', 'name': '项目名称'}[field]
    # Do not add labels found only in another period or silently count them as zero.
    keys = sorted(groups, key=lambda k: (field == 'department' and k != dept, -len(groups[k]), k))
    note = '按本期记录数降序，同数按名称排序。'
    if field == 'department':
        note = '本部门在首行。对照部门取自同一份台账，不计入本部门合计。' + note
    if len(keys) > 8:
        note += f'共 {len(keys)} 组，仅列前 8 组，不代表全部。'
    if kind == 'projects':
        headers = [name, '项目数', '已完成', '进行中', '已延期', '未开始']
        note += '按本期项目状态交叉统计，同名项目合并，不推断状态变更时间。'
    else:
        headers = [
            name,
            '本期有效记录',
            f'上期（{unit}）',
            f'本期（{unit}）',
            '增减' + ('（百分点）' if unit == '%' else f'（{unit}）'),
        ]
        note += '只列本期有记录的组。缺数表示没有可用记录，按已录入数据比较。'
    if required_months and any(
        0 < len(group[k]) < required_months for k in keys[:8] for group in (groups, prior)
    ):
        note += '考勤缺月时不计算该期出勤率。'
    table, points, changes = [], [], []
    for key in keys[:8]:
        part = groups[key]
        n = _metric(kind, part, required_months)
        if kind == 'projects':
            table.append([key, len(part), n, *(sum(r['status'] == s for r in part) for s in headers[3:])])
        else:
            base = _metric(kind, prior[key], required_months)
            valid = sum(r.get('score', 0) is not None for r in part)
            delta = cycles.change(n, base, True) if n is not None and base is not None else None
            table.append([key, valid, value_text(base), value_text(n), value_text(delta)])
            if delta:
                changes.append((abs(delta), key, delta))
        points.append([key, n])
    fact = ''
    if changes and field == 'category':
        amount, key, delta = max(changes)
        fact = f'所列可比类别中，「{key}」的{label}变化幅度最大，比上期{"增加" if delta > 0 else "减少"} {value_text(amount)}{"个百分点" if unit == "%" else unit}。'
    return {
        'title': f'按{name}对照{label}',
        'unit': unit,
        'points': points,
        'headers': headers,
        'rows': table,
        'note': note,
        'fact': fact,
    }


def options(rows, e, dept, period, prior_key, matches, trend=None):
    kind = e['kind']
    metric = e['metrics'][int(kind == 'projects')]
    label, unit = ('已完成项目数' if kind == 'projects' else metric['label']), metric['unit']
    title = '项目状态构成' if kind == 'projects' else '本期' + label
    result = {'period': {'title': title, 'unit': unit, 'points': [[r[0], r[-1]] for r in e['table']]}}
    current = [r for r in rows if matches(r, period)]
    previous = [r for r in rows if matches(r, prior_key)]
    if len({r['department'] for r in current}) > 1:
        # Attendance imports allow one row per department per month. Require equal coverage.
        months = len(e['table']) if kind == 'attendance' else None
        result['department'] = _groups(
            current, previous, 'department', kind, label, unit, dept, required_months=months
        )
    local = [r for r in current if r['department'] == dept]
    before = [r for r in previous if r['department'] == dept]
    for field in ['category', 'name']:
        if local and field in local[0]:
            result[field] = _groups(local, before, field, kind, label, unit, dept)
    target = e.get('benchmark')
    if trend:
        points = [[p['period'], p['value']] for p in trend['points']]
        target = trend.get('target')
    else:
        points = []
        key = period
        for _ in range(6):
            try:
                data = analyze(rows, kind, dept, key, week_start=cycles.start(key) if '-W' in key else None)
                value = data['metrics'][int(kind == 'projects')]['value']
            except ValueError:
                value = None
            points.insert(0, [key, value])
            if int(key[:4]) <= 1:
                break
            key = str(int(key) - 1).zfill(4) if len(key) == 4 else cycles.advance(key, -1)
    if sum(v is not None for _, v in points) > 1 or target is not None:
        note = '同一台账按各期记录汇总，缺数不按零计算。'
        if target is not None:
            note += f'虚线表示本期目标 {value_text(target)}{unit}，仅供对照。'
        result['history'] = {
            'title': f'近{len(points)}期{label}',
            'unit': unit,
            'points': points,
            'target': target,
            'headers': ['期间', *(p for p, _ in points)],
            'rows': [[label + f'（{unit}）', *(value_text(v) for _, v in points)]],
            'note': note,
        }
    return result


def diagnosis(e, exhibits):
    kind, metrics = e['kind'], e['metrics']
    if kind == 'projects':
        total, done = metrics[0]['value'], metrics[1]['value']
        delayed = next(m['value'] for m in metrics if m['label'] == '已延期')
        fact = f'完成占比 {_percent(done, total)}%，延期项目 {delayed} 个。'
        hypothesis = '验收资料未齐或依赖任务未交付，可能影响项目关闭。'
        check = '按项目比对计划验收日和签收记录，逐项确认阻塞方及复核日。'
    elif kind == 'surveys':
        valid, satisfied = metrics[1]['value'], metrics[2]['value']
        fact = f'按本期有效样本，每增减一份满意评价，满意度相差 {_percent(1, valid)} 个百分点（分母固定为 {valid}）。'
        if valid < 30:
            fact += '样本不足 30 份，解读时需同时核对回收范围。'
        hypothesis = '回访问卷的渠道构成可能影响满意度。'
        check = (
            f'抽查 {valid - satisfied} 份低于 4 分的反馈及各渠道回收量，记录可复现的问题。'
            if valid != satisfied
            else '核对各渠道发放量和回收量，检查是否遗漏未回访人群。'
        )
    elif kind == 'attendance':
        fact = f'应到与实到的差额占应到人日的 {_percent(metrics[1]["value"] - metrics[2]["value"], metrics[1]["value"])}%。'
        hypothesis = '调休、外勤与补录时点都可能影响差额。'
        check = '按月核对排班、外勤审批和补录记录，确认后再划分缺勤类型。'
    else:
        n = metrics[0]['value']
        fact = (
            f'本期按 {e["count"]} 条记录汇总，每条平均 {round(n / e["count"], 2):g} 次，记录粒度由台账决定。'
        )
        hypothesis = '受理渠道迁移、开放时长变化或漏报都可能影响登记量。'
        check = '先核对上报截止日和缺报窗口，再按相同开放日对照受理量与转办记录。'
    history = exhibits.get('history')
    if history:
        base, amount = [p[1] for p in history['points'][-2:]]
        unit = '个百分点' if history['unit'] == '%' else history['unit']
        if base is not None:
            gap = cycles.change(amount, base, True)
            fact = (
                ('' if kind == 'services' else fact)
                + f'{history["title"][3:]}较上期'
                + (f'{"增加" if gap > 0 else "减少"} {value_text(abs(gap))}{unit}。' if gap else '持平。')
            )
        if history['target'] is not None:
            gap = cycles.change(amount, history['target'], True)
            fact += f'距离目标还差 {value_text(-gap)}{unit}。' if gap < 0 else '已达到本期目标。'
    fact += ''.join(v.get('fact', '') for v in exhibits.values())
    return {'已知事实': fact, '可能解释': hypothesis, '待确认': check}


def plot(series, accent):
    """Static single-scale print chart, with a matching numeric table in the report."""
    override = os.getenv('OFFICE_CJK_FONT')
    path = next(
        Path(p) for p in ([override] if override else settings()['pdf']['font_paths']) if Path(p).is_file()
    )
    image = Image.new('RGB', (1560, 550), 'white')
    draw = ImageDraw.Draw(image)
    ink, muted, rule = '#192843', '#465977', '#DCE4F0'
    points, target = series['points'], series.get('target')
    maximum = max([target or 0, 1, *(n for _, n in points if n is not None)])
    maximum = 100 if series['unit'] == '%' else maximum
    fonts = {}

    def text(x, y, s, width, size=29, color=ink, anchor='mm'):
        while True:
            if size not in fonts:
                fonts[size] = ImageFont.truetype(str(path), size)
            font = fonts[size]
            if draw.textlength(s, font) <= width or size <= 22:
                break
            size -= 2
        while draw.textlength(s, font) > width and len(s) > 1:
            s = s[:-2] + '…'
        draw.text((x, y), s, color, font, anchor=anchor)

    text(40, 39, '单位 · ' + series['unit'], 400, anchor='lm', color=muted)
    left, right, base, height = 55, 1520, 455, 325
    if target is not None:
        right -= 190
        y = base - height * target / maximum
        for x in range(left, right, 29):
            draw.line((x, y, x + 16, y), fill=muted, width=4)
        text(1445, y, '目标 ' + value_text(target), 195, 29)
    draw.line((left, base, right, base), fill=muted, width=3)
    step = (right - left) / len(points)
    width = min(98, step * 0.45)
    for i, (key, n) in enumerate(points):
        x = left + step * (i + 0.5)
        y = base - height * (n or 0) / maximum
        if n:
            draw.rounded_rectangle(
                (x - width / 2, y, x + width / 2, base),
                radius=min(9, (base - y) / 2),
                fill='#' + accent,
                corners=(True, True, False, False),
            )
        elif n == 0:
            draw.line((x - width / 2, base, x + width / 2, base), fill='#' + accent, width=6)
        else:
            draw.line((x - width / 3, base - 6, x + width / 3, base - 6), fill=rule, width=4)
        # Keep the dashed target visible between bars without drawing through the value labels.
        if target is not None and abs(base - height * target / maximum - (y - 34)) < 24:
            half = min(step / 2 - 2, len(value_text(n)) * 11 + 8)
            draw.rectangle((x - half, y - 57, x + half, y - 10), fill='white')
        text(x, y - 34, value_text(n), step - 8, 33, muted if n is None else ink)
        if len(points) > 8 and key[:4].isdigit():
            key = key[5:] + '月'
        text(x, 503, key, step - 8, 29, muted)
    buf = BytesIO()
    image.save(buf, 'PNG')
    return buf.getvalue()
