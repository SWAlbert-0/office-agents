"""Collect fictional enterprise records and reconcile them against a local API."""

import csv
import json
from datetime import date
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import quote

import yaml
from docx import Document

CONFIG = Path(__file__).resolve().parents[1] / 'config.yaml'
SCENARIOS = {'tech': ('技术部', '2026Q2'), 'admin': ('行政部', '2026Q1')}


def settings():
    return yaml.safe_load(CONFIG.read_text(encoding='utf-8'))


def _quarterly_api(source, department, period):
    """Serve one loopback request per run without a daemon, fixed port or external proxy."""
    payload = json.loads(source.read_text(encoding='utf-8'))[f'{department}/{period}']
    route = f'/api/quarterly/{quote(department)}/{period}'

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != route:
                self.send_error(404)
                return
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    with HTTPServer(('127.0.0.1', 0), Handler) as server:
        server.timeout = 5
        worker = Thread(target=server.handle_request, daemon=True)
        worker.start()
        client = HTTPConnection(*server.server_address, timeout=5)
        try:
            client.request('GET', route)
            response = client.getresponse()
            if response.status != 200:
                raise ValueError(f'模拟接口请求失败 HTTP {response.status}')
            return json.load(response)
        finally:
            client.close()
            worker.join(timeout=5)


def _records(path, department, period):
    if path.suffix == '.docx':
        table = Document(path).tables[0]
        rows = [dict(zip(('department', 'date', 'id', 'text'), (c.text for c in r.cells), strict=True))
                for r in table.rows[1:]]
    else:
        with path.open(encoding='utf-8-sig', newline='') as stream:
            rows = list(csv.DictReader(stream, delimiter='|' if path.suffix == '.txt' else ','))
    seen = set()
    result = []
    for row in rows:
        if row['department'] != department:
            continue
        when = date.fromisoformat(row['date'])
        if f'{when.year}Q{(when.month - 1) // 3 + 1}' != period:
            continue
        if not row['id'].strip() or row['id'] in seen:
            raise ValueError(f'{path.name} 记录编号为空或重复')
        seen.add(row['id'])
        result.append(row)
    if not result:
        raise ValueError(f'{path.name} 无对应季度数据')
    return result


def _require(valid, message):
    if not valid:
        raise ValueError(message)


class CoverageError(ValueError):
    """Safe to show to users. Only contains month numbers, never raw source data."""


def _check_months(rows, period):
    # The attendance fixture contains one department-wide summary per month.
    start = (int(period[-1]) - 1) * 3 + 1
    months = [date.fromisoformat(row['date']).month for row in rows]
    errors = []
    for month in range(start, start + 3):
        count = months.count(month)
        if count != 1:
            errors.append(f'{month} 月考勤汇总' + ('缺失' if not count else '重复'))
    if errors:
        raise CoverageError('、'.join(errors) + '。请核对考勤资料后重新生成。')


def collect(scenario: str) -> dict:
    if scenario not in SCENARIOS:
        raise ValueError('scenario 必须为 tech 或 admin')
    department, period = SCENARIOS[scenario]
    config = settings()
    rules = config['rules']
    digits = rules['percentage_decimals']
    _require(0 <= digits <= 4, '百分比精度超出范围')
    paths = {name: CONFIG.parent / rel for name, rel in config['data'].items()}
    names = ('projects', 'attendance') if scenario == 'tech' else ('surveys', 'services')
    primary, counts, notes = [_records(paths[key], department, period) for key in (*names, 'highlights')]
    highlights = [row['text'].strip() for row in notes]
    _require(all(highlights), '成果事项为空')
    api = _quarterly_api(paths['mock_api'], department, period)
    if scenario == 'tech':
        _require(len(primary) == api['projects_total'], '项目总数与接口不符')
        _require(len(notes) == api['achievements'], '成果数与接口不符')
        _require(all(row['name'].strip() and row['status'] in ('已完成', '进行中') for row in primary),
                 '项目名称或状态异常')
        _check_months(counts, period)
        completed = sum(row['status'] == '已完成' for row in primary)
        expected = attended = 0
        for row in counts:
            planned, actual = int(row['expected']), int(row['attended'])
            _require(0 <= actual <= planned and planned > 0, '出勤人日超出范围')
            expected += planned
            attended += actual
        metrics = dict(projects_total=len(primary), completed=completed, in_progress=len(primary)-completed,
                       expected_days=expected, attended_days=attended,
                       attendance_rate=round(100 * attended / expected, digits), achievements=len(notes))
        detail = {'projects': [{'name': r['name'], 'status': r['status']} for r in primary]}
    else:
        threshold = rules['satisfaction_min_score']
        _require(1 <= threshold <= 5, '满意度阈值异常')
        scores = [int(row['score']) for row in primary if row['score'].strip()]
        _require(scores and all(1 <= score <= 5 for score in scores), '没有有效问卷或评分超出范围')
        _require(len(primary) == api['survey_records'], '问卷总量与接口不符')
        services = [int(row['count']) for row in counts]
        _require(min(services) >= 0 and sum(services) == api['services'], '服务量异常或与接口不符')
        satisfied = sum(score >= threshold for score in scores)
        metrics = dict(services=sum(services), responses=len(scores), satisfied=satisfied,
                       satisfaction_rate=round(100 * satisfied / len(scores), digits),
                       blank_responses=len(primary)-len(scores), satisfaction_min_score=threshold)
        detail = {}
    # Retain only the fields needed to reproduce the published rate, not whole input files.
    if scenario == 'tech':
        rows = [{'month': date.fromisoformat(r['date']).month, 'attended': int(r['attended']),
                 'expected': int(r['expected'])} for r in sorted(counts, key=lambda row: row['date'])]
    else:
        rows = [{'id': r['id'], 'score': int(r['score']) if r['score'].strip() else None} for r in primary]
    basis = {'source': paths['attendance' if scenario == 'tech' else 'surveys'].name,
             'period': period, 'metrics': metrics, 'rows': rows}
    return {'scenario': scenario, 'department': department, 'period': period, 'metrics': metrics,
            'basis': basis, 'highlights': highlights, **detail,
            'sources': [paths[key].name for key in (*names, 'highlights')] + ['GET /api/quarterly']}
