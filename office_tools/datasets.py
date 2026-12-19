"""Bounded, in-memory table import and deterministic department reports."""

import csv
import io
import posixpath
import re
import struct
import zipfile
import zlib
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from fractions import Fraction

from lxml import etree

_MAX_INPUT = 2 * 1024 * 1024
_MAX_EXPANDED = 24 * 1024 * 1024
_MAX_ROWS, _MAX_COLUMNS, _MAX_CELL = 5000, 60, 300
_DELIMITERS = {'csv': ',', 'tsv': '\t', 'txt': '|'}
_FIELDS = {
    'attendance': ('department', 'date', 'expected', 'attended'),
    'surveys': ('department', 'date', 'id', 'score'),
    'projects': ('department', 'date', 'id', 'name', 'status'),
    'services': ('department', 'date', 'count'),
}
_LABELS = {'department': '部门', 'date': '日期', 'expected': '应到', 'attended': '实到',
           'id': '编号', 'score': '评分', 'name': '项目名称', 'status': '项目状态', 'count': '服务量',
           'category': '业务类别'}
_STATUSES = ('已完成', '进行中', '未开始', '已延期')


class _Invalid(ValueError):
    """Only fixed messages and structural positions are safe to show on import errors."""


def _error(number, message):
    return _Invalid(f'第 {number} 行，{message}。')


def _clean(values, number):
    if not isinstance(values, list) or len(values) > _MAX_COLUMNS:
        raise _error(number, '请提供表格行，每行最多 60 列')
    result = []
    for value in values:
        if not isinstance(value, str) or len(value) > _MAX_CELL:
            raise _error(number, '每个单元格请使用不超过 300 个字符的文本')
        if re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', value):
            raise _error(number, '请去除控制字符并检查文件编码')
        value = value.strip()
        if value.startswith(('=', '@')) or (value.startswith(('+', '-')) and
                                             not re.fullmatch(r'[+-]\d+(?:\.\d+)?', value)):
            raise _error(number, '不支持公式，请先复制并粘贴为值')
        result.append(value)
    return result


def _headers(values):
    headers = _clean(values, 1)
    if not headers or not all(headers) or len(set(headers)) != len(headers):
        raise _error(1, '请填写表头，确保列名非空且互不重复')
    return headers


def _delimited(content, delimiter):
    try:
        text = content.decode('utf-8-sig')
    except UnicodeDecodeError:
        try:
            text = content.decode('gb18030')
        except UnicodeDecodeError:
            raise _Invalid('文件编码无法识别，请另存为 UTF-8 或 GB18030。') from None
    reader = csv.reader(io.StringIO(text, newline=''), delimiter=delimiter, strict=True)
    number = 1
    try:
        for row in reader:
            yield row
            number += 1
    except csv.Error:
        raise _error(number, '请检查分隔符、引号及单元格长度（最多 300 个字符）') from None


def _unpack(content):
    """Check both declared and actual sizes, even if a ZIP advertises a truncated prefix."""
    parts = {}
    budget = _MAX_EXPANDED
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        if len(archive.infolist()) > 128:
            raise _Invalid('工作簿内部文件过多，请另存为仅含数据的单表 XLSX。')
        for info in archive.infolist():
            name = info.filename
            if (not name or info.orig_filename != name or name in parts or name.startswith('/')
                    or '\\' in name or '..' in name.split('/') or info.flag_bits & 1
                    or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                raise _Invalid('工作簿封装异常，请另存为未加密的标准 XLSX。')
            budget -= info.file_size
            if budget < 0 or info.file_size > 200 * info.compress_size:
                raise _Invalid('工作簿解压大小或压缩比超限，请减少数据和多余格式。')
            # ZipFile checks local headers and overlapping entries. ZipExtFile.read()
            # clips output to file_size, so check the deflate stream itself as well.
            with archive.open(info):
                offset = info.header_offset
                lengths = struct.unpack_from('<HH', content, offset + 26)
                start = offset + 30 + sum(lengths)
                data = content[start:start + info.compress_size]
                if info.compress_type == zipfile.ZIP_DEFLATED:
                    stream = zlib.decompressobj(-15)
                    data = stream.decompress(data, info.file_size + 1)
                    if not stream.eof or stream.unused_data:
                        raise _Invalid('工作簿压缩数据异常，请重新导出 XLSX。')
                if len(data) != info.file_size or zlib.crc32(data) != info.CRC:
                    raise _Invalid('工作簿大小或校验值异常，请重新导出 XLSX。')
                parts[name] = data
    return parts


def _elements(data, root, tags):
    """Keep at most one requested row or rich string in memory while parsing XML."""
    events = etree.iterparse(io.BytesIO(data), events=('start', 'end'), load_dtd=False,
                             resolve_entities=False, no_network=True, huge_tree=False,
                             remove_comments=True, remove_pis=True)
    depth = nodes = 0
    retained = None
    for event, element in events:
        tag = etree.QName(element).localname
        if event == 'start':
            if not depth:
                if element.getroottree().docinfo.doctype:
                    raise _Invalid('工作簿包含不受支持的 XML 实体声明，请另存为标准 XLSX。')
                if tag != root:
                    raise _Invalid('工作簿内部结构异常，请另存为标准 XLSX。')
            depth += 1
            nodes += 1
            if depth > 48 or nodes > 20000:
                raise _Invalid('工作簿 XML 结构过于复杂，请仅保留数据后重新导入。')
            if retained is None and tag in tags:
                retained = element
        else:
            depth -= 1
            if element is retained:
                yield element
                retained = None
            if retained is None:
                nodes = 0
                element.clear()
                parent = element.getparent()
                if parent is not None:
                    while element.getprevious() is not None:
                        del parent[0]


def _workbook(parts):
    first_id = None
    epoch1904 = False
    for node in _elements(parts['xl/workbook.xml'], 'workbook', {'workbookPr', 'sheet'}):
        if etree.QName(node).localname == 'workbookPr':
            epoch1904 = node.get('date1904') in ('1', 'true')
        elif first_id is None:
            first_id = next((v for k, v in node.attrib.items() if k.endswith('}id')), '')
    paths = {'styles': 'xl/styles.xml', 'sharedStrings': 'xl/sharedStrings.xml'}
    for name, data in parts.items():
        if not name.endswith('.rels'):
            continue
        for rel in _elements(data, 'Relationships', {'Relationship'}):
            target = rel.get('Target', '')
            kind = rel.get('Type', '').rsplit('/', 1)[-1]
            if (rel.get('TargetMode', 'Internal') != 'Internal' or kind == 'externalLink'
                    or ':' in target or target.startswith('//') or '\\' in target):
                raise _Invalid('工作簿包含外部链接，请移除链接后导入。')
            if name == 'xl/_rels/workbook.xml.rels' and (kind in ('styles', 'sharedStrings')
                    or (kind == 'worksheet' and first_id and rel.get('Id') == first_id)):
                paths[kind] = posixpath.normpath(posixpath.join('xl', target)).lstrip('/')
    if 'worksheet' not in paths:
        raise _Invalid('未找到首张工作表，请将数据放入第一张工作表后重新导出。')
    return paths, epoch1904


def _date_styles(data):
    if not data:
        return set()
    formats = {14, 15, 16, 17, 22, 27, 28, 29, 30, 31, 34, 35, 36, *range(50, 59)}
    styles = []
    for node in _elements(data, 'styleSheet', {'numFmt', 'xf'}):
        fmt = int(node.get('numFmtId', '0'))
        if etree.QName(node).localname == 'numFmt':
            code = node.get('formatCode', '')
            if len(code) > 1024:
                raise _Invalid('单元格格式过长，请清除自定义格式后导入。')
            code = re.sub(r'"[^"]*"|\\.|\[[^\]]*\]', '', code)
            if re.search('[yd]', code, re.IGNORECASE):
                formats.add(fmt)
        elif etree.QName(node.getparent()).localname == 'cellXfs':
            styles.append(fmt)
        if len(styles) > 65536 or len(formats) > 65536:
            raise _Invalid('单元格格式过多，请清除无关格式后导入。')
    return {i for i, fmt in enumerate(styles) if fmt in formats}


def _excel_date(value, epoch1904, number):
    try:
        serial = Decimal(value)
        if not serial.is_finite() or not 0 <= serial < 3000000:
            raise ValueError
        days = int(serial)
        if epoch1904:
            origin = date(1904, 1, 1)
        else:
            # Excel reserves serial 60 for the nonexistent 1900-02-29.
            if days in (0, 60):
                raise ValueError
            origin = date(1899, 12, 31) if days < 60 else date(1899, 12, 30)
        return (origin + timedelta(days=days)).isoformat()
    except (InvalidOperation, ValueError, OverflowError):
        raise _error(number, '请检查 Excel 日期序列值，或使用年-月-日') from None


def _rich_text(node):
    return ''.join(t.text or '' for t in node.findall('{*}t') + node.findall('{*}r/{*}t'))


def _cell(cell, number, shared, styles, epoch1904):
    if cell.find('{*}f') is not None:
        raise _error(number, '不支持公式，请先复制并粘贴为值')
    kind = cell.get('t', 'n')
    if kind == 'inlineStr':
        inline = cell.find('{*}is')
        return _rich_text(inline) if inline is not None else ''
    value = cell.findtext('{*}v', '')
    if len(value) > _MAX_CELL:
        raise _error(number, '单元格最多 300 个字符')
    if kind == 's':
        if not value.isascii() or not value.isdigit() or int(value) >= len(shared):
            raise _error(number, '共享字符串索引无效，请重新导出 XLSX')
        return shared[int(value)]
    if kind == 'e':
        raise _error(number, '请先修复 Excel 单元格错误')
    if kind == 'd' and value:
        try:
            return datetime.fromisoformat(value).date().isoformat()
        except ValueError:
            raise _error(number, '请检查日期并使用年-月-日') from None
    if kind == 'n' and value and int(cell.get('s', '0')) in styles:
        return _excel_date(value, epoch1904, number)
    if kind == 'b':
        return 'TRUE' if value == '1' else 'FALSE'
    return value


def _worksheet(parts):
    paths, epoch1904 = _workbook(parts)
    styles = _date_styles(parts.get(paths['styles']))
    shared = []
    if paths['sharedStrings'] in parts:
        for item in _elements(parts[paths['sharedStrings']], 'sst', {'si'}):
            if len(shared) >= (_MAX_ROWS + 1) * _MAX_COLUMNS:
                raise _Invalid('共享字符串过多，请仅保留首张工作表数据。')
            shared.append(_rich_text(item))
    previous = 0
    for row in _elements(parts[paths['worksheet']], 'worksheet', {'row'}):
        if etree.QName(row.getparent()).localname != 'sheetData':
            raise _Invalid('工作表行结构异常，请重新导出 XLSX。')
        number = int(row.get('r', previous + 1))
        if number <= previous or number > _MAX_ROWS + 1:
            raise _Invalid('请检查工作表行号，表头后最多允许 5000 行。')
        for _ in range(previous + 1, number):
            yield []
        previous = number
        values = []
        for cell in row.findall('{*}c'):
            ref = cell.get('r')
            if ref:
                match = re.fullmatch(r'([A-Z]{1,3})([1-9]\d{0,6})', ref)
                if not match or int(match[2]) != number:
                    raise _error(number, '单元格坐标无效，请重新导出工作表')
                column = 0
                for char in match[1]:
                    column = column * 26 + ord(char) - 64
                if column <= len(values) or column > _MAX_COLUMNS:
                    raise _error(number, '请检查列顺序，每行最多 60 列')
                values.extend([''] * (column - len(values) - 1))
            values.append(_cell(cell, number, shared, styles, epoch1904))
        yield values


def parse_file(filename: str, content: bytes) -> dict:
    """Read one header and up to 5000 data rows. Blank rows preserve source positions."""
    if not isinstance(content, bytes) or not content or len(content) > _MAX_INPUT:
        raise _Invalid('请选择非空文件，文件大小不能超过 2 MiB。')
    ext = filename.rpartition('.')[2].lower() if isinstance(filename, str) and '.' in filename else ''
    if ext not in (*_DELIMITERS, 'xlsx'):
        raise _Invalid('请选择 CSV、TSV、竖线分隔的 TXT 或 XLSX 文件。')
    try:
        source = (_worksheet(_unpack(content)) if ext == 'xlsx'
                  else _delimited(content, _DELIMITERS[ext]))
        headers = _headers(next(source, []))
        rows = []
        for number, values in enumerate(source, 2):
            if number > _MAX_ROWS + 1:
                raise _error(number, '表头后最多允许 5000 行，请拆分文件')
            if ext == 'xlsx' or not values:
                values.extend([''] * (len(headers) - len(values)))
            if len(values) != len(headers):
                raise _error(number, '列数与表头不同，请检查分隔符或多余的列')
            rows.append(_clean(values, number))
        if not any(any(row) for row in rows):
            raise _error(2, '请在表头下添加数据')
        return {'headers': headers, 'rows': rows}
    except _Invalid:
        raise
    except (zipfile.BadZipFile, etree.LxmlError, struct.error, zlib.error, OSError,
            LookupError, ValueError, OverflowError, RuntimeError):
        raise _Invalid('无法读取工作簿，请检查文件是否损坏，另存为标准 XLSX 后重试。') from None


def _date(value, number):
    if re.fullmatch(r'\d{5}(?:\.\d+)?', value):
        return _excel_date(value, False, number)
    if re.fullmatch(r'\d{6}(?:\d{2})?', value):
        value = value[:4] + '-' + value[4:6] + ('-' + value[6:] if len(value) == 8 else '')
    match = re.fullmatch(r'(\d{4})([-/.])(\d{1,2})(?:\2(\d{1,2}))?', value)
    try:
        if match:
            return date(int(match[1]), int(match[3]), int(match[4] or 1)).isoformat()
        match = re.fullmatch(r'(\d{4})年(\d{1,2})月(?:(\d{1,2})日?)?', value)
        if match:
            return date(int(match[1]), int(match[2]), int(match[3] or 1)).isoformat()
        if re.match(r'\d{4}-\d{2}-\d{2}[T ]', value):
            return datetime.fromisoformat(value).date().isoformat()
    except ValueError:
        pass
    raise _error(number, '请填写有效日期或年月，例如 2026-05-01 或 2026-05')


def _integer(value, field, number):
    if not re.fullmatch(r'[+-]?[0-9]+(?:\.0+)?', value):
        raise _error(number, f'请填写整数形式的{_LABELS[field]}')
    return int(value.split('.')[0])


def normalize(table: dict, kind: str, mapping: dict) -> list[dict]:
    """Map configured column names only. Preserve blank survey scores as None."""
    if not isinstance(kind, str) or kind not in _FIELDS:
        raise _Invalid('请选择考勤、问卷、项目或服务数据。')
    if not isinstance(table, dict) or not isinstance(mapping, dict):
        raise _error(1, '请提供表格和字段映射')
    headers = _headers(table.get('headers'))
    columns = {}
    fields = _FIELDS[kind]
    if 'category' in mapping and kind != 'attendance':
        fields += ('category',)
    for field in fields:
        name = mapping.get(field)
        if name not in headers or headers.index(name) in columns.values():
            raise _error(1, f'请为{_LABELS[field]}选择有效且不重复的列')
        columns[field] = headers.index(name)
    rows = table.get('rows')
    if not isinstance(rows, list) or len(rows) > _MAX_ROWS:
        raise _error(2, '请提供最多 5000 行表格数据')
    records, seen = [], {}
    for number, values in enumerate(rows, 2):
        values = _clean(values, number)
        if not any(values):
            continue
        if len(values) != len(headers):
            raise _error(number, '请检查数据列数是否与表头一致')
        record = {field: values[col] for field, col in columns.items()}
        for field, value in record.items():
            if field != 'score' and not value:
                raise _error(number, f'请填写{_LABELS[field]}')
        if len(record['department']) > 100 or re.search(r'[\r\n\t]', record['department']):
            raise _error(number, '部门请使用不超过 100 个字符的单行名称')
        if 'category' in record and (len(record['category']) > 60 or re.search(r'[\r\n\t]', record['category'])):
            raise _error(number, '业务类别请使用不超过 60 个字符的单行名称')
        record['date'] = _date(record['date'], number)
        if kind == 'attendance':
            for field in ('expected', 'attended'):
                record[field] = _integer(record[field], field, number)
            if record['expected'] <= 0 or not 0 <= record['attended'] <= record['expected']:
                raise _error(number, '应到须大于 0，实到须在 0 和应到之间')
        elif kind == 'surveys':
            score = _integer(record['score'], 'score', number) if record['score'] else None
            if score is not None and not 1 <= score <= 5:
                raise _error(number, '评分请填写 1 至 5 的整数或留空')
            record['score'] = score
        elif kind == 'projects':
            if record['status'] not in _STATUSES:
                raise _error(number, '项目状态请选择已完成、进行中、未开始或已延期')
        else:
            record['count'] = _integer(record['count'], 'count', number)
            if record['count'] < 0:
                raise _error(number, '服务量须为非负整数')
        if kind != 'services':
            key = (record['department'], record['date'][:7] if kind == 'attendance' else record['id'])
            if key in seen:
                if kind == 'attendance':
                    raise _error(number, '同一部门当月考勤汇总重复，请仅保留一条')
                if record != seen[key]:
                    raise _error(number, '同部门编号重复且内容不同，请核对记录')
                continue
            seen[key] = record
        records.append(record)
    if not records:
        raise _error(2, '请在表头下添加数据')
    return records


def _months(period):
    match = re.fullmatch(r'([0-9]{4})(?:Q([1-4])|-(0[1-9]|1[0-2]))?', period) if isinstance(period, str) else None
    if not match or match[1] == '0000':
        raise _Invalid('请选择有效的年份、季度或月份，例如 2026、2026Q2 或 2026-05。')
    if match[3]:
        return [period]
    start = 3 * int(match[2]) - 2 if match[2] else 1
    return [f'{match[1]}-{m:02d}' for m in range(start, start + (3 if match[2] else 12))]


def _metric(label, value, unit):
    return {'label': label, 'value': value, 'unit': unit}


def lowest_attendance(rows):
    """Keep tied periods together, comparing the actual ratios before rounding."""
    rates = [(row, Fraction(row[2], row[1])) for row in rows]
    minimum = min(rate for _, rate in rates)
    return [row for row, rate in rates if rate == minimum]


def _percent(part, total):
    value = round(100 * part / total, 2)
    return int(value) if value.is_integer() else value


def analyze(rows: list[dict], kind: str, department: str, period: str, *, week_start: date | None = None) -> dict:
    """Aggregate normalized records without exposing identifiers, names or unrelated rows."""
    if not isinstance(kind, str) or kind not in _FIELDS:
        raise _Invalid('请选择考勤、问卷、项目或服务数据。')
    if not isinstance(department, str) or not department.strip():
        raise _Invalid('请选择要分析的部门。')
    if week_start:
        if kind == 'attendance':
            raise _Invalid('考勤资料按月汇总，不能拆分到周。')
        buckets = [(week_start + timedelta(days=i)).isoformat() for i in range(7)]
    else:
        buckets = _months(period)
    groups = defaultdict(list)
    for row in rows:
        bucket = row['date'] if week_start else row['date'][:7]
        if row['department'] == department and bucket in buckets:
            groups[bucket].append(row)
    count = sum(map(len, groups.values()))
    if kind == 'attendance':
        months = buckets
        missing = [month for month in months if month not in groups]
        if missing:
            raise _Invalid('考勤汇总缺失，请补齐以下月份后重试：' + '、'.join(missing) + '。')
        if count != len(months):
            raise _Invalid('同部门同月考勤重复，请每月仅保留一条汇总。')
    elif not count:
        raise _Invalid('所选部门和期间没有记录，请调整筛选条件或补充数据。')

    table = []
    if kind == 'attendance':
        headers = ['月份', '应到（人日）', '实到（人日）', '出勤率（%）']
        for month in months:
            row = groups[month][0]
            expected, attended = row['expected'], row['attended']
            table.append([month, expected, attended, _percent(attended, expected)])
        expected = sum(r[1] for r in table)
        attended = sum(r[2] for r in table)
        rate = _percent(attended, expected)
        metrics = [_metric('出勤率', rate, '%'), _metric('应到', expected, '人日'), _metric('实到', attended, '人日')]
        headline = f'本期出勤率为 {rate:g}%，应到 {expected} 人日，实到 {attended} 人日。'
        lows = lowest_attendance(table)
        difference = expected - attended
        insight = f'本期应到与实到相差 {difference} 人日。'
        if len(table) > 1:
            lowest = lows[0]
            if len(lows) == len(table):
                insight = f'有记录的各月出勤率相同，均为 {lowest[-1]:g}%。' + insight
            elif len(lows) > 1:
                months = '、'.join(row[0] for row in lows)
                insight = f'{months} 的出勤率并列最低，均为 {lowest[-1]:g}%。' + insight
            else:
                insight = (f'{lowest[0]} 出勤率为 {lowest[-1]:g}%，为本期最低，'
                           f'当月应到与实到相差 {lowest[1] - lowest[2]} 人日。' + insight)
        note = '每部门每月一条汇总，出勤率按实到总人日除以应到总人日计算。'
    elif kind == 'surveys':
        headers = ['月份', '有效问卷（份）', '满意（份）', '满意度（%）']
        for month in sorted(groups):
            scores = [r['score'] for r in groups[month] if r['score'] is not None]
            if scores:
                satisfied = sum(s >= 4 for s in scores)
                table.append([month, len(scores), satisfied, _percent(satisfied, len(scores))])
        if not table:
            raise _Invalid('所选部门和期间没有有效评分，请补充评分或调整筛选条件。')
        valid = sum(r[1] for r in table)
        satisfied = sum(r[2] for r in table)
        rate = _percent(satisfied, valid)
        metrics = [_metric('满意度', rate, '%'), _metric('有效问卷', valid, '份'),
                   _metric('满意', satisfied, '份'), _metric('空白评分', count - valid, '份')]
        headline = f'本期满意度为 {rate:g}%，{valid} 份有效问卷中有 {satisfied} 份满意。'
        insight = f'有效评分中有 {valid - satisfied} 份低于 4 分，另有 {count - valid} 份评分空白。'
        note = '按部门和问卷编号去重，4 至 5 分为满意。空白评分计入记录数，排除在满意度分母外。仅列有有效评分的月份。'
    elif kind == 'projects':
        headers = ['项目状态', '项目数（个）']
        counts = Counter(r['status'] for group in groups.values() for r in group)
        table = [[status, counts[status]] for status in _STATUSES]
        metrics = [_metric('项目总数', count, '个'), *[_metric(s, n, '个') for s, n in table]]
        headline = f'本期共有 {count} 个项目，其中 {counts["已完成"]} 个已完成。'
        insight = f'尚未完成的项目有 {count - counts["已完成"]} 个，其中 {counts["已延期"]} 个标记为已延期。'
        note = '按部门和项目编号去重，按记录日期筛选，每个项目只计入一个状态。'
    else:
        headers = ['月份', '服务量（次）']
        table = [[m, sum(r['count'] for r in groups[m])] for m in sorted(groups)]
        total = sum(r[1] for r in table)
        metrics = [_metric('服务量', total, '次'), _metric('有记录月份', len(table), '月')]
        headline = f'本期共记录服务 {total} 次，覆盖 {len(table)} 个月。'
        peak = max(row[1] for row in table)
        leaders = [row[0] for row in table if row[1] == peak]
        if len(table) == 1:
            insight = f'本期合计来自 {count} 条办理量记录。单期汇总无法判断期内的业务高峰。'
        elif len(leaders) == len(table):
            insight = f'有记录的各期办理量相同，均为 {peak} 次。'
        elif len(leaders) > 1:
            insight = f'有记录的月份中，{len(leaders)} 期并列最高，均为 {peak} 次。'
        else:
            insight = f'有记录的月份中，{leaders[0]} 服务量最高，为 {peak} 次。'
        note = '按记录日期逐月累加服务量，仅列有记录的月份，保留明确填报的零值。'
    if week_start and kind != 'projects':
        headers[0] = '日期'
        headline = headline.replace('个月', '天')
        insight = insight.replace('月份', '日期')
        note = note.replace('逐月', '逐日').replace('月份', '日期')
        if kind == 'services':
            metrics[1] = _metric('有记录天数', len(table), '天')
    series = [{'label': r[0], 'value': r[-1]} for r in table]
    return {'count': count, 'metrics': metrics, 'headline': headline, 'insight': insight,
            'headers': headers, 'table': table, 'series': series, 'note': note}
