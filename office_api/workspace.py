"""Report library. Private sources are immutable, revisions use optimistic locking."""
import csv
import io
import json
import re
from collections import defaultdict
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from office_tools import cycles, export_pdf, press
from office_tools.datasets import analyze, normalize, parse_file
from office_tools.documents import export_docx
from office_tools.report import citation_conflicts, contradictions

from . import publication, reviews
from .identity import actor, ensure_owner
from .store import now

KINDS = {'attendance': '人员考勤', 'projects': '项目进度', 'surveys': '服务满意度', 'services': '服务办理量'}
SAMPLES = {'attendance': ('attendance.txt', '技术部', '2026Q2'), 'projects': ('projects.csv', '技术部', '2026Q2'),
           'surveys': ('surveys.csv', '行政部', '2026Q1'), 'services': ('services.txt', '行政部', '2026Q1')}
FIELDS = {'department': '部门', 'category': '业务类别', 'date': '日期', 'id': '编号', 'name': '项目名称', 'status': '状态',
          'expected': '应出勤人日', 'attended': '实际出勤人日', 'score': '评分', 'count': '服务量'}
MIME = {'md': 'text/markdown', 'pdf': 'application/pdf',
        'docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'}
MAX_BYTES = 2 * 1024 * 1024


def dump(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def require(condition, message, code=422):
    if not condition:
        raise HTTPException(code, message)


def setup(store):
    with store.connection(write=True) as db:
        db.execute('''CREATE TABLE IF NOT EXISTS sources (
            id TEXT PRIMARY KEY,name TEXT NOT NULL,kind TEXT NOT NULL,added TEXT NOT NULL,
            info TEXT NOT NULL,records TEXT NOT NULL)''')
        db.execute('''CREATE TABLE IF NOT EXISTS documents (
            id TEXT PRIMARY KEY,department TEXT NOT NULL,period TEXT NOT NULL,
            evidence TEXT NOT NULL,source_task TEXT UNIQUE)''')
        db.execute('''CREATE TABLE IF NOT EXISTS report_quotes (
            doc_id TEXT PRIMARY KEY REFERENCES documents(id), pool TEXT NOT NULL)''')
        db.execute('''CREATE TABLE IF NOT EXISTS revisions (
            doc_id TEXT NOT NULL,version INTEGER NOT NULL,title TEXT NOT NULL,status TEXT NOT NULL,
            blocks TEXT NOT NULL,updated TEXT NOT NULL,PRIMARY KEY(doc_id,version))''')
        publication.setup(db)
        db.execute('''CREATE TABLE IF NOT EXISTS templates (
            id TEXT PRIMARY KEY,name TEXT NOT NULL,layout TEXT NOT NULL,owner TEXT NOT NULL DEFAULT '',UNIQUE(owner,name))''')
        for table_name in ('sources', 'documents', 'templates'):
            ensure_owner(db, table_name)
        for kind, (name, dept, period) in SAMPLES.items():
            sid = 'sample-' + kind
            if db.execute('SELECT 1 FROM sources WHERE id=?', (sid,)).fetchone():
                continue
            # Use only the intended cohort, never distractor records from the course fixtures.
            path = Path(__file__).resolve().parents[1] / 'fixtures' / name
            if not path.is_file():
                continue
            try:
                table = parse_file(name, path.read_bytes())
                rows = normalize(table, kind, {h: h for h in table['headers']})
                rows = [r for r in rows if r['department'] == dept and matches(r, period)]
                if rows:
                    add_source(db, sid, name, kind, rows)
            except (ValueError, OSError):
                # A damaged optional example must not prevent access to personal reports.
                continue


def matches(row, period):
    day = row['date']
    if '-W' in period:
        return cycles.key(date.fromisoformat(day), 'week') == period
    if 'Q' in period:
        return f'{day[:4]}Q{(int(day[5:7]) - 1) // 3 + 1}' == period
    return day.startswith(period)


def periods(rows):
    scopes = defaultdict(set)
    for row in rows:
        date = row['date']
        scopes[row['department']].update([date[:4], date[:7], f'{date[:4]}Q{(int(date[5:7])-1)//3+1}'])
    return {dept: sorted(keys) for dept, keys in scopes.items()}


def add_source(db, sid, name, kind, rows, *, edition=None):
    dates = [r['date'] for r in rows]
    info = {'count': len(rows), 'start': min(dates), 'end': max(dates), 'scopes': periods(rows)}
    if edition:
        info['edition'] = edition
    db.execute('INSERT INTO sources(id,name,kind,added,info,records,owner) VALUES(?,?,?,?,?,?,actor())', (sid, name, kind, now(), dump(info), dump(rows)))
    return dict(id=sid, name=name, kind=kind, **info)


def current_sources(db):
    # Keep archived editions available for drill-down, out of automatic source suggestions.
    return [dict(id=r['id'], name=r['name'], kind=r['kind'], added=r['added'], **json.loads(r['info']))
            for r in db.execute('''
        SELECT s.id,s.name,s.kind,s.added,s.info FROM sources s
        LEFT JOIN feed_versions v ON v.source=s.id LEFT JOIN feeds f ON f.id=v.feed
        WHERE (s.owner=actor() OR s.id LIKE 'sample-%') AND (v.source IS NULL OR v.version=f.version)
        ORDER BY s.rowid DESC''')]


def get_source(db, sid):
    row = db.execute("SELECT * FROM sources WHERE id=? AND (owner=actor() OR id LIKE 'sample-%')", (sid,)).fetchone()
    require(row, '找不到这份资料，请重新选择。', 404)
    return row, json.loads(row['records'])


def previous(period):
    year = int(period[:4])
    if len(period) == 4:
        return str(year - 1)
    if 'Q' in period:
        quarter = int(period[-1])
        return f'{year}Q{quarter-1}' if quarter > 1 else f'{year-1}Q4'
    month = int(period[-2:])
    return f'{year}-{month-1:02}' if month > 1 else f'{year-1}-12'


def period_name(period):
    if '-W' in period:
        return cycles.week_label(period)
    if 'Q' in period:
        quarter = '一二三四'[int(period[-1]) - 1]
        return f'{period[:4]}年第{quarter}季度'
    if '-' in period:
        return f'{period[:4]}年{int(period[-2:])}月'
    return period + '年'


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class Scope(Input):
    sources: list[str] = Field(min_length=1, max_length=4)
    department: str = Field(min_length=1, max_length=100)
    period: str = Field(pattern=r'^[1-9]\d{3}(Q[1-4]|-(0[1-9]|1[0-2]))?$')


class Selection(BaseModel):
    # Offsets are Unicode code points in the immutable Markdown, never browser UTF-16 indices.
    model_config = ConfigDict(extra='forbid')
    start: int = Field(strict=True, ge=0, le=6000)
    quote: str = Field(min_length=1, max_length=6000)


class Annotation(Input):
    id: str = Field(pattern=r'^[a-zA-Z0-9_-]{1,64}$')
    message: str = Field(min_length=1, max_length=1000)
    resolved: bool = Field(default=False, strict=True)
    anchor: Selection | None = None
    # The old quote is kept for human review if a later edit removes the anchor.
    detached: str = Field(default='', max_length=6000)


class Section(Input):
    key: str = Field(pattern=r'^[a-z][\w-]{0,60}$')
    heading: str = Field(min_length=1, max_length=60)
    text: str = Field(default='', max_length=6000)
    comments: list[Annotation] = Field(default_factory=list, max_length=40)
    cites: list[str] = Field(default_factory=list, max_length=8)


class Plan(Scope):
    title: str = Field(min_length=1, max_length=120)
    blocks: list[Section] = Field(min_length=1, max_length=16)


class Revision(Input):
    layout: publication.Layout | None = None
    layout_from: int | None = Field(default=None, ge=1, strict=True)
    version: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=120)
    blocks: list[Section] = Field(min_length=1, max_length=16)
    status: str = Field(pattern=r'^(draft|review|final)$')


class Template(Input):
    name: str = Field(min_length=1, max_length=40)
    blocks: list[Section] = Field(min_length=1, max_length=16)


class Assist(Input):
    version: int = Field(ge=1)
    key: str = Field(max_length=61)
    instruction: str = Field(min_length=1, max_length=700)
    consent: bool = Field(strict=True)
    selection: Selection | None = None


def verify_selection(text: str, selection: Selection):
    require(selection.quote.strip() and text.startswith(selection.quote, selection.start),
            '所选文字已发生变化，请重新选择。', 409)


def analysis(db, scope):
    result = {}
    for sid in scope.sources:
        source, rows = get_source(db, sid)
        kind = source['kind']
        require(kind not in result, '每种资料只能选择一份，请先合并同类型数据。')
        try:
            stats = analyze(rows, kind, scope.department, scope.period)
        except ValueError as exc:
            raise HTTPException(422, f'{KINDS[kind]} · {exc}') from None
        prev = previous(scope.period)
        try:
            earlier = analyze(rows, kind, scope.department, prev)
        except ValueError:
            earlier = None
        if earlier:
            a, b = stats['metrics'][0], earlier['metrics'][0]
            if a['label'] == b['label']:
                delta = round(a['value'] - b['value'], 2)
                unit = '个百分点' if a['unit'] == '%' else a['unit']
                change = ('增加' if delta > 0 else '减少') + f' {abs(delta):g} {unit}' if delta else '持平'
                stats['comparison'] = f"对照{period_name(prev)}的已录入数据，{a['label']}由 {b['value']}{b['unit']} 变为 {a['value']}{a['unit']}，{change}。"
        result[kind] = dict(stats, id=sid, name=source['name'], kind=kind, total=len(rows), sample=sid.startswith('sample-'))
    return result


def validate_blocks(blocks, evidence, title, citations=()):
    keys = [b.key for b in blocks]
    require(len(keys) == len(set(keys)), '大纲中有重复的章节。')
    require(set(keys).intersection(KINDS) == set(evidence), '数据章节与选中的资料不一致，请重新核对大纲。')
    for text in [title, *(b.heading for b in blocks)]:
        require(not re.search(r'[\x00-\x1f]', text), '标题不能包含换行或控制字符。')
    for b in blocks:
        require(not re.search(r'[\x00-\x08\x0b-\x1f]', b.text.replace('\r\n', '\n')), '正文含无效控制字符。')
        require(not re.search(r'^\s*#\s', b.text, re.MULTILINE), '请在文档顶部修改主标题，正文里可使用二级或三级标题。')
        require(len(set(b.cites)) == len(b.cites) and set(b.cites).issubset(citations), '章节引用重复或超出了已确认的原文范围。')
        require(len({note.id for note in b.comments}) == len(b.comments), '本节存在重复批注。')
        for note in b.comments:
            if note.anchor:
                require(not note.detached, '批注不能同时指向原文和已移除的文字。')
                verify_selection(b.text, note.anchor)
    return [b.model_dump(exclude={k for k in ('comments', 'cites') if not getattr(b, k)}) for b in blocks]


def inspect_blocks(blocks, evidence, citations=None):
    warnings = []
    # Convert only available measurements. An absent measure never implies a zero count.
    keys = {'项目总数': 'projects_total', '已完成': 'completed', '应到': 'expected_days',
            '实到': 'attended_days', '有效问卷': 'responses', '满意': 'satisfied',
            '空白评分': 'blank_responses', '服务量': 'services'}
    metrics = {keys[m['label']]: m['value'] for e in evidence.values()
               for m in e['metrics'] if m['label'] in keys}
    for b in blocks:
        text = b['text']
        key = b['key']
        unresolved = sum(not c['resolved'] for c in b.get('comments', []))
        if unresolved:
            warnings.append({'key': key, 'message': f'还有 {unresolved} 条批注待处理，定稿前请复核。', 'blocking': False})
        if not text and key not in evidence:
            warnings.append({'key': key, 'message': '本节尚未填写。', 'blocking': True})
        support = {k: citations[k]['text'] for k in b.get('cites', []) if citations and k in citations}
        if citations:
            mentions = set(re.findall(r'(?:^|[\s、〔（，。-]|根据|参见|见|据|参照|对照)引([0-9]{1,2})(?!\d)',
                                      text.replace('**', ''), re.MULTILINE))
            missing = sorted(n for n in mentions if 'q' + n not in support)
            if missing:
                labels = '、'.join('引' + n for n in missing)
                warnings.append({'key': key, 'message': f'正文提到的{labels}未在本节引用，请补选原文或改写正文。', 'blocking': True})
            for message in citation_conflicts(text, support):
                warnings.append({'key': key, 'message': message + '。', 'blocking': False})
        if text and re.search(r'\d', text):
            warnings.append({'key': key, 'message': '本节含有数字，请对照统计依据，区分实际值与计划目标。', 'blocking': False})
        for message in contradictions(text, metrics, excerpts=support):
            warnings.append({'key': key, 'message': f'请核对表述，{message}。', 'blocking': False})
    return warnings


def cell(value):
    return str(value).replace('\n', ' ').replace('|', r'\|')


def fact_text(e):
    lines = [e['headline'], '', '| ' + ' | '.join(map(cell, e['headers'])) + ' |',
             '| ' + ' | '.join('---' for _ in e['headers']) + ' |']
    lines += ['| ' + ' | '.join(map(cell, row)) + ' |' for row in e['table']]
    lines += ['', e['insight']]
    if e.get('comparison'):
        lines += ['', e['comparison']]
    return '\n'.join(lines)


def quote_plain(value, native):
    # Never let an imported Markdown link, image or HTML element become active in a downstream viewer.
    text = ' '.join(value.splitlines())
    if native:
        return text.replace('*', r'\*')
    return re.sub(r'[\\&<>\[\]*_`~$|]', lambda m: f'&#{ord(m[0])};', text)


def markdown(doc, *, native=False):
    lines = ['# ' + doc['title']]
    used = set()
    for b in doc['blocks']:
        lines.append('## ' + b['heading'])
        if e := doc['evidence'].get(b['key']):
            lines.append(fact_text(e))
        if b['text']:
            lines.append(b['text'])
        for key in b.get('cites', []):
            item = doc['citations'][key]
            label = '〔引' + key[1:] + '〕'
            lines.append(label if key in used else f"{label}“{quote_plain(item['text'], native)}”")
            used.add(key)
    if used:
        lines.append('## 文档出处')
        for key, item in doc['citations'].items():
            if key in used:
                lines.append(f"〔引{key[1:]}〕{quote_plain(item['name'], native)} · {item['locator']} · 文件指纹 {item['digest'][:10]}")
    if doc['evidence']:
        lines.append('## 数据来源与口径')
        lines.append(f"统计范围为{doc['department']} · {period_name(doc['period'])}。")
        for e in doc['evidence'].values():
            label = '示例资料' if e['sample'] else '导入资料'
            note = ' '.join(filter(None, (e['note'], e.get('provenance'))))
            lines.append(f"- {label} {e['name']}，本期纳入 {e['count']} 条。{note}")
    return '\n\n'.join(lines) + '\n'


def report_checks(doc):
    checks = inspect_blocks(doc['blocks'], doc['evidence'], doc.get('citations'))
    if doc.get('layout', {}).get('summary'):
        checks.append({'key': doc['blocks'][0]['key'], 'message': '摘要由作者填写，请对照正文和分组核对结论。',
                       'blocking': False})
    return checks


def document(db, did, version=None):
    info = reviews.access(db, did) if actor() else None
    if info and info['role'] == 'reviewer':
        require(version is None or version == info['version'], '该版本未向你开放。', 404)
    row = db.execute('''SELECT d.id,d.department,d.period,d.evidence,d.source_task,r.title,r.version,r.status,r.updated,r.blocks FROM documents d
                        JOIN revisions r ON d.id=r.doc_id WHERE d.id=? AND (? IS NULL OR r.version=?)
                        AND (d.owner=actor() OR ?) ORDER BY r.version DESC LIMIT 1''',
                     (did, version, version, info is not None)).fetchone()
    require(row, '未找到这份报告或所选版本。', 404)
    doc = dict(row)
    doc['blocks'] = json.loads(row['blocks'])
    doc['evidence'] = json.loads(row['evidence'])
    pool = db.execute('SELECT pool FROM report_quotes WHERE doc_id=?', (did,)).fetchone()
    if pool:
        doc['citations'] = json.loads(pool['pool'])
    publication.load(db, doc, not info or info['role'] == 'owner')
    doc['checks'] = report_checks(doc)
    doc['history'] = [dict(v) for v in db.execute('SELECT version,status,updated,title FROM revisions WHERE doc_id=? ORDER BY version DESC', (did,))]
    if info:
        reviews.enrich(db, doc, info)
    if not info or info['role'] == 'owner':
        run = db.execute('SELECT plan,info FROM period_runs WHERE doc=?', (did,)).fetchone()
        if run:
            doc['schedule'] = run['plan']
            if info and doc['status'] == 'draft':
                review = json.loads(run['info']).get('workflow', {}).get('review')
                if review:
                    doc['scheduled_review'] = review
    doc['markdown'] = publication.markdown(doc) if doc.get('layout') else markdown(doc)
    return doc


def insert_doc(db, title, department, period, evidence, blocks, task=None, *, citations=None):
    did = uuid4().hex
    db.execute('INSERT INTO documents(id,department,period,evidence,source_task,owner) VALUES(?,?,?,?,?,actor())',
               (did, department, period, dump(evidence), task))
    reviews.record(db, did, 1, 'create')
    if citations:
        db.execute('INSERT INTO report_quotes VALUES(?,?)', (did, dump(citations)))
    db.execute('INSERT INTO revisions VALUES(?,?,?,?,?,?)', (did, 1, title, 'draft', dump(blocks), now()))
    return {'id': did}


def attachment(data, mime, filename):
    return Response(data, media_type=mime, headers={
        'Content-Disposition': "attachment; filename*=UTF-8''" + quote(filename, safe=''),
        'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'no-store'})


def job_page(db, *, before=0, view='all', limit=25):
    filters = {
        'all': '1', 'author': "t.scenario='author'", 'awaiting': "t.status='awaiting'",
        'active': "t.status IN ('queued','running')", 'failed': "t.status='failed'",
    }
    require(view in filters and 0 <= before <= 2**63 - 1, '请选择有效的任务状态和页码。')
    rows = db.execute(f'''SELECT t.rowid AS cursor,t.id,t.scenario,t.status,t.created_at,t.doc_id,
        t.selection IS NOT NULL AS excerpt,substr(t.prompt,1,90) AS brief,r.engine,r.stage,
        json_extract(r.snapshot,'$.brief.title') AS author_title
        FROM tasks t LEFT JOIN author_runs r ON r.task_id=t.id
        WHERE t.owner=actor() AND t.rowid < ? AND {filters[view]} ORDER BY t.rowid DESC LIMIT ?''',
        (before or 2**63 - 1, limit + 1)).fetchall()
    jobs = [dict(row) for row in rows[:limit]]
    cursor = jobs[-1]['cursor'] if len(rows) > limit else None
    for job in jobs:
        del job['cursor']
    return {'jobs': jobs, 'before': cursor}


async def read_upload(request, filename):
    require(request.headers.get('content-type') == 'application/octet-stream', '请从数据中心选择文件。')
    require(0 < len(filename) <= 150 and not re.search(r'[\\/\x00-\x1f]', filename), '请检查文件名。')
    raw = bytearray()
    async for chunk in request.stream():
        require(len(raw) + len(chunk) <= MAX_BYTES, '单个文件不能超过 2 MiB。', 413)
        raw.extend(chunk)
    return bytes(raw)


def router(store, wake):
    api = APIRouter(prefix='/api')

    @api.get('/jobs')
    def history(before: int = 0, view: str = 'all'):
        with store.connection() as db:
            return job_page(db, before=before, view=view)

    @api.get('/workspace')
    def index():
        with store.connection() as db:
            datasets = current_sources(db)
            blocked = db.execute("SELECT count(*) FROM schedules WHERE owner=actor() AND blocked<>''").fetchone()[0]
            docs = list(reviews.visible(db)) if store.team else [dict(r) for r in db.execute('''SELECT d.id,d.department,d.period,d.source_task,r.title,r.version,r.updated,r.status
                FROM documents d JOIN revisions r ON r.doc_id=d.id WHERE r.version=(SELECT MAX(version) FROM revisions WHERE doc_id=d.id)
                ORDER BY r.updated DESC''')]
            templates = [{'id': r['id'], 'name': r['name'], 'blocks': json.loads(r['layout'])} for r in db.execute('SELECT * FROM templates WHERE owner=actor() ORDER BY rowid DESC')]
            jobs = job_page(db, limit=100)['jobs']
        return {'datasets': datasets, 'reports': docs, 'templates': templates, 'jobs': jobs, 'blocked': blocked}

    @api.post('/sources/preview')
    @api.post('/sources/import')
    async def upload(request: Request, filename: str, kind: str = '', mapping: str = '{}'):
        raw = await read_upload(request, filename)
        from starlette.concurrency import run_in_threadpool
        try:
            table = await run_in_threadpool(parse_file, filename, bytes(raw))
            if request.url.path.endswith('/preview'):
                return {'headers': table['headers'], 'count': len(table['rows']), 'rows': table['rows'][:8]}
            require(kind in KINDS, '请选择有效的资料类型。')
            columns = json.loads(mapping)
            require(isinstance(columns, dict) and all(k in FIELDS and isinstance(v, str) for k, v in columns.items()), '字段映射无效。')
            require(len(columns) == len(set(columns.values())), '不同字段不能使用同一列。')
            rows = await run_in_threadpool(normalize, table, kind, columns)
            require(rows, '没有可导入的记录。')
        except (json.JSONDecodeError, KeyError, TypeError, RecursionError, UnicodeError):
            raise HTTPException(422, '无法读取数据，请检查文件格式或字段映射。') from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        with store.connection(write=True) as db:
            return add_source(db, uuid4().hex, filename, kind, rows)

    @api.get('/sources/{sid}')
    def source(sid: str, department: str = '', period: str = '', offset: int = 0):
        with store.connection() as db:
            record, rows = get_source(db, sid)
        subset = [r for r in rows if (not department or r['department'] == department) and (not period or matches(r, period))]
        start = max(0, offset)
        info = json.loads(record['info'])
        return {'name': record['name'], 'kind': record['kind'], 'scopes': info['scopes'],
                'edition': info.get('edition'), 'count': len(subset), 'rows': subset[start:start+50]}

    @api.delete('/sources/{sid}')
    def remove_source(sid: str):
        require(not sid.startswith('sample-'), '示例资料不可删除。')
        with store.connection(write=True) as db:
            record, _ = get_source(db, sid)
            require(not json.loads(record['info']).get('edition'), '这是数据连接的历史快照，请保留原始依据。', 409)
            require(not db.execute('SELECT 1 FROM documents WHERE instr(evidence,?)>0', (sid,)).fetchone(),
                    '已有报告引用这份资料，请保留原始依据。', 409)
            require(not db.execute('SELECT 1 FROM author_runs WHERE instr(evidence,?)>0', (sid,)).fetchone(),
                    '建报任务引用了这份资料，请保留原始依据。', 409)
            db.execute('DELETE FROM sources WHERE id=?', (sid,))
        return {'removed': True}

    @api.get('/examples/{kind}')
    def example(kind: str):
        with store.connection() as db:
            record, rows = get_source(db, 'sample-' + kind)
        text = io.StringIO()
        writer = csv.writer(text)
        writer.writerow([FIELDS[k] for k in rows[0]])
        writer.writerows(list(r.values()) for r in rows)
        return attachment(text.getvalue().encode('utf-8-sig'), 'text/csv', KINDS[record['kind']] + '示例.csv')

    @api.post('/examples/{case}')
    def case_report(case: str):
        from . import examples
        with store.connection(write=True) as db:
            return examples.create(db, case)

    @api.post('/analysis')
    def preview(scope: Scope):
        with store.connection() as db:
            return analysis(db, scope)

    @api.post('/reports')
    def create(plan: Plan):
        with store.connection(write=True) as db:
            evidence = analysis(db, plan)
            blocks = validate_blocks(plan.blocks, evidence, plan.title)
            return insert_doc(db, plan.title, plan.department, plan.period, evidence, blocks)

    @api.post('/reports/from-task/{tid}')
    def from_task(tid: str):
        tasks = store.tasks(tid)
        require(tasks and tasks[0]['status'] == 'completed' and tasks[0]['scenario'] in ('tech', 'admin'), '只能导入已完成的示例汇报。')
        task = tasks[0]
        segments = re.split(r'^##\s+', task['markdown'], flags=re.MULTILINE)
        title, _, summary = segments[0].partition('\n')
        blocks = [{'key': 'summary', 'heading': '摘要', 'text': summary.strip()}] if summary.strip() else []
        for idx, raw in enumerate(segments[1:]):
            heading, _, text = raw.partition('\n')
            blocks.append({'key': f'section{idx}', 'heading': heading.strip(), 'text': text.strip()})
        require(blocks, '原报告缺少可编辑章节。')
        dept, period = ('技术部', '2026Q2') if task['scenario'] == 'tech' else ('行政部', '2026Q1')
        with store.connection(write=True) as db:
            old = db.execute('SELECT id FROM documents WHERE source_task=?', (tid,)).fetchone()
            if old:
                return dict(old)
            return insert_doc(db, title.lstrip('# '), dept, period, {}, blocks, tid)

    @api.get('/reports/{did}')
    def get(did: str, version: int | None = None):
        with store.connection() as db:
            return document(db, did, version)

    @api.get('/reports/{did}/figures')
    def options(did: str, version: int):
        with store.connection() as db:
            doc = document(db, did)
            require(doc['version'] == version, '报告已有新版本，请先保存或刷新。', 409)
            return publication.choices(db, doc)

    def draft(did, edit, *, text_preview=False):
        with store.connection() as db:
            # A personal text check may use an older draft. Never mix it with a newer layout.
            base = edit.version if text_preview and not store.team else None
            doc = document(db, did, base)
            if store.team:
                require(doc['team']['editable'], '当前版本只读。', 403)
            require(doc['version'] == edit.version and doc['status'] != 'final', '请打开最新草稿。', 409)
            doc['title'] = edit.title
            doc['blocks'] = validate_blocks(edit.blocks, doc['evidence'], edit.title, doc.get('citations', {}))
            publication.apply(db, doc, edit)
        return doc

    @api.post('/reports/{did}/preview')
    def render_preview(did: str, edit: Revision):
        doc = draft(did, edit, text_preview=True)
        text = publication.markdown(doc) if doc.get('layout') else markdown(doc)
        return {'markdown': text, 'checks': report_checks(doc)}

    def print_file(doc, ext):
        try:
            with TemporaryDirectory(dir=store.root) as tmp:
                path = Path(tmp) / ('report.' + ext)
                pages = {}
                if doc.get('layout'):
                    pages = press.render(publication.book(doc), path)
                else:
                    (export_docx if ext == 'docx' else export_pdf)(markdown(doc, native=True), path)
                return path.read_bytes(), pages
        except Exception:  # noqa: BLE001 - redact diagnostics including private document text
            raise HTTPException(500, '导出失败，已保存的版本不受影响。请检查字体或文档格式后重新导出。') from None

    @api.post('/reports/{did}/proof')
    def proof(did: str, version: int, edit: Revision | None = None):
        require(not edit or edit.version == version, '预览与编辑版本不一致。', 409)
        doc = draft(did, edit) if edit else get(did, version)
        require(doc.get('layout'), '请先选择专业版式。')
        data, pages = print_file(doc, 'pdf')
        return Response(data, media_type=MIME['pdf'], headers={'Cache-Control': 'no-store',
            'X-Content-Type-Options':'nosniff', 'X-Report-Pages':str(pages['pages']),
            'X-Report-Starts':dump(pages['starts'])})

    @api.put('/reports/{did}')
    def save(did: str, edit: Revision):
        with store.connection(write=True) as db:
            old = document(db, did)
            require(old['version'] == edit.version, '另一窗口已保存新版本。请保留修改内容并刷新页面。', 409)
            if store.team:
                require(edit.status == 'draft', '请通过指定审核人流程送审和定稿。', 403)
                require(old['team']['editable'] or (old['status'] == 'final' and old['team']['role'] == 'owner'),
                        '审核中或只读版本不能修改。', 403)
            require(old['status'] != 'final' or edit.status == 'draft', '定稿已锁定，请先创建新修订。', 409)
            blocks = validate_blocks(edit.blocks, old['evidence'], edit.title, old.get('citations', {}))
            if edit.status == 'final':
                require(not any(c['blocking'] for c in inspect_blocks(blocks, old['evidence'], old.get('citations'))), '请先处理未填写的章节或缺失的引用。')
            db.execute('INSERT INTO revisions VALUES(?,?,?,?,?,?)', (did, edit.version+1, edit.title, edit.status, dump(blocks), now()))
            old['blocks'] = blocks
            publication.apply(db, old, edit)
            publication.save(db, old, edit.version+1)
            reviews.record(db, did, edit.version+1, 'reopen' if old['status']=='final' else 'save')
            return document(db, did)

    @api.get('/reports/{did}/export/{ext}')
    def export(did: str, ext: str, version: int | None = None):
        require(ext in MIME, '不支持该格式。', 404)
        doc = get(did, version)
        name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', '_', doc['title'])[:80]
        if ext == 'md':
            content = doc['markdown'].encode('utf8')
        else:
            content, _ = print_file(doc, ext)
        return attachment(content, MIME[ext], f"{name}_v{doc['version']}.{ext}")

    @api.post('/templates')
    def template(data: Template):
        require(any(b.key in KINDS for b in data.blocks), '模板需要包含至少一个数据章节。')
        validate_blocks(data.blocks, {b.key for b in data.blocks if b.key in KINDS}, data.name)
        layout = [{'key': b.key, 'heading': b.heading} for b in data.blocks]
        tid = uuid4().hex
        with store.connection(write=True) as db:
            require(not db.execute('SELECT 1 FROM templates WHERE owner=actor() AND name=?', (data.name,)).fetchone(), '已有同名模板，请换一个名称。', 409)
            db.execute('INSERT INTO templates(id,name,layout,owner) VALUES(?,?,?,actor())', (tid, data.name, dump(layout)))
        return {'id': tid}

    @api.post('/reports/{did}/assist', status_code=202)
    def assist(did: str, data: Assist):
        require(data.consent, '请先确认要发送给模型的内容。')
        doc = get(did)
        if store.team:
            require(doc['team']['role']=='owner' and doc['team']['editable'], '仅作者可在草稿中发起改写。', 403)
        require(doc['version'] == data.version and doc['status'] != 'final', '请打开最新的可编辑版本。', 409)
        block = next((b for b in doc['blocks'] if b['key'] == data.key), None)
        require(block, '请选择一个章节。')
        if data.selection:
            verify_selection(block['text'], data.selection)
        job = store.submit(data.instruction, 'studio', doc_id=did, base=data.version, section=data.key,
                           selection=data.selection.model_dump() if data.selection else None)
        require(not job.get('stale'), '文档版本已变化，请刷新后重新选择。', 409)
        require(not job.get('conflict'), '本节已有另一项改写任务，请等待完成后重新提交。', 409)
        wake.set()
        return {'id': job['id']}

    return api
