"""Run both prescribed tasks on the isolated local gateway. No substitutions or cloud fallback."""

import json
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from uuid import uuid4

from pypdf import PdfReader

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from office_flow import ReportError, run_task
from office_flow.gateway import HandoffError
from office_tools import check, collect
from scripts.check_ollama_probe import check_root, usage
from scripts.trace import business_events, collect_events, verify

PROMPTS = {
    'tech': '生成2026年第二季度技术部工作汇报，包含项目进度、人员考勤、成果统计，格式为Markdown，导出为PDF',
    'admin': '生成2026年第一季度行政部工作汇报，重点突出行政服务满意度，格式为Markdown',
}


def run(root, case):
    tid = uuid4().hex
    folder = root / case
    folder.mkdir()
    events = []
    row = {
        'case': case,
        'started': datetime.now(UTC).isoformat(),
        'model': 'ollama/qwen3.5:4b',
        'events': events,
        'checks_passed': False,
        'passed': False,
    }

    def log(agent, _message, **details):
        event = {'agent': agent, 'time': datetime.now(UTC).isoformat()}
        for key in (
            'kind',
            'step',
            'attempt',
            'target',
            'category',
            'prepare_ms',
            'relay_ms',
            'tool',
            'status',
            'round',
        ):
            if key in details:
                event[key] = details[key]
        if event.get('kind'):
            events.append(event)
            print(case, agent, event['kind'], event.get('category', ''), flush=True)

    start, before = monotonic(), Counter(usage(root))
    try:
        md = run_task(tid, case, PROMPTS[case], folder, log, progress=log)
        if check(case, collect(case), md) or (folder / 'report.md').read_text(encoding='utf8') != md:
            raise ValueError('content')
        if case == 'tech':
            pdf = PdfReader(folder / 'report.pdf')
            text = ''.join(p.extract_text() for p in pdf.pages)
            if '98%' not in text or '588' not in text or '[U+' in text:
                raise ValueError('export')
        row['checks_passed'] = True
    except ReportError:
        row['category'] = 'report_rejected_or_unavailable'
    except HandoffError as exc:
        row['category'] = exc.category
    except (ValueError, OSError) as exc:
        row['category'] = type(exc).__name__
    row['seconds'] = round(monotonic() - start, 3)
    row['observed'] = dict(Counter(usage(root)) - before)
    received = [e for e in events if e['kind'] == 'received']
    row['receipts'] = len(received)
    row['unconfirmed'] = sum(e['kind'] == 'unconfirmed' for e in events)
    try:
        native = row['native'] = collect_events(root, tid)
        records = row['business_tools'] = business_events(root, tid, events)
        attempts = {(t['step'], t['attempt']): t for t in native}
        sent = {(e['step'], e['attempt']): e for e in events if e['kind'] == 'sent'}
        matched = 0
        for e in received:
            key = e['step'], e['attempt']
            tool = attempts.get(key, {})
            if (
                tool.get('sender') == sent[key]['agent']
                and tool['target'] == sent[key]['target'] == tool.get('reader') == e['agent']
                and tool['sent'] <= tool['read']
            ):
                matched += 1
        row['matched_receipts'] = matched
        if row['checks_passed']:
            verify(root, tid)
            observed = row['observed']
            row['passed'] = bool(
                observed.get('assistant_events')
                and not observed.get('unverified')
                and matched == len(received)
                and len(received) in (5, 7)
                and all(
                    any(
                        (r['role'], r['step'], r['attempt']) == (e['agent'], e['step'], e['attempt'])
                        for r in records
                    )
                    for e in received
                    if e['agent'] in ('data', 'checker')
                )
            )
    except (ValueError, KeyError) as exc:
        row['trace_error'] = type(exc).__name__
    with (root / (case + '.json')).open('x', encoding='utf8') as f:
        json.dump(row, f, ensure_ascii=False, indent=2)
    print({k: v for k, v in row.items() if k not in ('events', 'native', 'business_tools')}, flush=True)
    return row['passed']


if __name__ == '__main__':
    directory = check_root()
    results = [run(directory, case) for case in PROMPTS]
    sys.exit(int(not all(results)))
