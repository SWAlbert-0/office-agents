"""Calendar periods and deterministic checks on a single, immutable ledger snapshot."""

import re
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal

from .datasets import analyze

CHINA = timezone(timedelta(hours=8))
DAY = timedelta(days=1)


def key(day: date, frequency: str) -> str:
    if frequency == 'week':
        year, week, _ = day.isocalendar()
        return f'{year}-W{week:02}'
    if frequency == 'quarter':
        return f'{day.year}Q{(day.month - 1) // 3 + 1}'
    return day.isoformat()[:7]


def frequency(period: str) -> str:
    return 'week' if '-W' in period else 'quarter' if 'Q' in period else 'month'


def start(period: str) -> date:
    try:
        year = int(period[:4])
        if '-W' in period:
            result = date.fromisocalendar(year, int(period[-2:]), 1)
        elif 'Q' in period:
            result = date(year, 3 * int(period[-1]) - 2, 1)
        else:
            result = date(year, int(period[-2:]), 1)
        if key(result, frequency(period)) == period:
            return result
    except (OverflowError, ValueError):
        pass
    raise ValueError('请检查统计期间，周报使用 ISO 周序号。')


def advance(period: str, steps: int = 1) -> str:
    first = start(period)
    freq = frequency(period)
    if freq == 'week':
        return key(first + timedelta(weeks=steps), freq)
    year, month = divmod(first.year * 12 + first.month - 1 + steps * (3 if freq == 'quarter' else 1), 12)
    return key(date(year, month + 1, 1), freq)


def due(period: str, hour: int) -> datetime:
    return datetime.combine(start(advance(period)), datetime.min.time(), CHINA).replace(hour=hour)


def week_label(period: str) -> str:
    day = start(period)
    return f'{period[:4]}年第{int(period[-2:])}周（{day:%Y-%m-%d} 至 {day + 6 * DAY:%Y-%m-%d}）'


def day_precision(table, mapping):
    # normalize() converts bare months to day one. Check the original mapped column first.
    index = table['headers'].index(mapping['date'])
    return all(
        not re.fullmatch(r'\d{4}(?:\d{2}|[-./]\d{1,2}|年\d{1,2}月)', row[index].strip())
        for row in table['rows']
        if any(row)
    )


def _round(value):
    return float(value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))


def change(current, base, rate):
    if base is None:
        return None
    delta = Decimal(str(current)) - Decimal(str(base))
    if rate:
        return _round(delta)
    return _round(delta * 100 / Decimal(str(base))) if base else None


def _comparison(label, value, base, unit):
    if base is None:
        return f'{label}缺少可比数据'
    if value is None:
        return f'{label}基数为零，不计算增幅'
    if value == 0:
        return f'{label}持平'
    return f'{label}{"上升" if value > 0 else "下降"} {abs(value):g}{unit}'


def measure(rows, kind, department, period, threshold, target):
    """Every comparison uses this same file and department. A missing value never becomes zero."""
    weekly = frequency(period) == 'week'
    metric_index = 1 if kind == 'projects' else 0

    def stats(p):
        item = analyze(rows, kind, department, p, week_start=start(p) if weekly else None)
        if 'Q' in p and kind in ('services', 'surveys'):
            first = start(p).isoformat()[:7]
            present = {r[0] for r in item['table']}
            missing = [advance(first, n) for n in range(3) if advance(first, n) not in present]
            if missing:
                raise ValueError('缺少有效数据，请补齐 ' + '、'.join(missing) + '。')
        return item

    def value(p):
        try:
            return stats(p)['metrics'][metric_index]['value']
        except ValueError:
            return None

    current = stats(period)
    metric = current['metrics'][metric_index]
    amount = metric['value']
    if any(m['value'] > 9007199254740991 for m in current['metrics']):
        raise ValueError('汇总结果超过可精确展示的范围，请核对原表数量。')
    points = [{'period': p, 'value': value(p)} for p in (advance(period, n) for n in range(-5, 0))]
    base = points[-1]['value']
    points.append({'period': period, 'value': amount})
    year_key = str(int(period[:4]) - 1) + period[4:]
    annual = value(year_key)
    rate = metric['unit'] == '%'
    unit = '个百分点' if rate else '%'
    mom, yoy = change(amount, base, rate), change(amount, annual, rate)
    label = '已完成项目数' if kind == 'projects' else metric['label']
    statements = [_comparison('环比', mom, base, unit), _comparison('同比', yoy, annual, unit)]
    alerts = []
    if mom is not None and abs(mom) >= threshold:
        alerts.append(f'{label}{statements[0]}，达到 {threshold:g}{unit}预警线。')
    if base is None:
        alerts.append(f'{label}上期缺少完整可比记录。')
    if kind == 'surveys' and current['metrics'][3]['value']:
        alerts.append('存在空白评分，已从满意度分母中排除。')
    for i, (reference, number) in enumerate(((points[-2]['period'], base), (year_key, annual))):
        if number is not None:
            statements[i] += f'（{reference} 为 {number}{metric["unit"]}）'
    progress = None
    if target is not None:
        progress = _round(Decimal(str(amount)) * 100 / Decimal(str(target)))
        goal = str(int(target)) if float(target).is_integer() else str(target)
        statements.append(f'目标 {goal}{metric["unit"]}，完成度 {progress:g}%')
        if amount < target:
            alerts.append(f'{label}未达到目标 {goal}{metric["unit"]}。')
    if kind == 'services' and frequency(period) == 'month':
        current['headline'] = f'本月共办理 {amount} 次服务，统计依据为 {current["count"]} 条台账记录。'
        differences = []
        for reference, number in (('上月', base), ('去年同月', annual)):
            if number is not None:
                diff = amount - number
                differences.append(
                    f'比{reference}{"增加" if diff > 0 else "减少"} {abs(diff)} 次'
                    if diff
                    else f'与{reference}持平'
                )
        current['insight'] = (
            '，'.join(differences) + '。' if differences else '缺少可比期间，暂不判断变化趋势。'
        )
    current['comparison'] = label + '，' + '，'.join(statements) + '。'
    return current, {
        'label': label,
        'unit': metric['unit'],
        'value': amount,
        'points': points,
        'base': base,
        'annual': annual,
        'year_key': year_key,
        'change_unit': unit,
        'mom': mom,
        'yoy': yoy,
        'target': target,
        'progress': progress,
        'alerts': alerts,
    }
