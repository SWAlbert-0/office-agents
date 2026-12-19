"""Synthetic office files, an isolated local API and controlled gateway replies for Chrome."""

import hashlib
import json
import re
import zipfile

from check_editor import run
from docx import Document
from pypdf import PdfReader

from office_tools import export_pdf

calls = []


def prepare(out):
    doc = Document()
    doc.add_heading('窗口运营周会纪要（模拟）', 0)
    doc.add_paragraph('议题　高峰期回访和工单流转')
    doc.add_paragraph('会议建议将低分回访时限缩至3个工作日，待合规组审议。内部联络代号为 LOCAL_ONLY。')
    doc.add_paragraph('审议前沿用现行服务规范。值班组每周整理一次待回访工单。')
    table = doc.add_table(rows=2, cols=2)
    for row, cells in zip(table.rows, [['事项', '责任组'], ['工单提醒试运行', '运营组']]):
        for cell, value in zip(row.cells, cells):
            cell.text = value
    doc.save(out / '窗口周会纪要-模拟.docx')
    export_pdf(
        '# 客户服务规范（模拟）\n\n## 第四条　低分反馈\n\n低分回访须在受理后5个工作日内完成，并登记处理结果。\n\n本条适用于直营网点。',
        out / '客户服务规范-模拟.pdf',
    )
    (out / '提醒项目周报-模拟.md').write_text(
        '# 提醒项目周报（模拟）\n\n工单提醒已完成联调，回访记录导出功能尚未通过验收。\n\n下周由测试组复核异常退单路径。',
        encoding='utf8',
    )
    (out / '历史复盘-模拟.txt').write_text(
        '历史复盘（模拟）\n旧版回访脚本已停用，请勿复用。\nLOCAL_OTHER', encoding='utf8'
    )
    (out / '窗口办理量-模拟.csv').write_bytes(
        '部门,月份,服务量\n运营中心,2026-01,318\n运营中心,2026-02,264\n运营中心,2026-03,438\n'.encode(
            'utf-8-sig'
        )
    )


def reply(gateway, agent, key, prompt):
    if 'Reply READY only' in prompt:
        return 'READY'
    req = json.loads(prompt[prompt.index('{') :])
    role = req['sessionKey'].split(':')[1]
    name = req['message'].split('Use read on ')[1].split(' ')[0]
    packet = json.loads((gateway.root / role / name).read_text(encoding='utf8'))
    data = packet['data']
    calls.append(role)
    assert not re.search(r'LOCAL_|\.pdf|\.docx|\.csv|\.txt|\.md|旧版回访|直营|异常退单', str(data))
    if role == 'planner':
        assert '工作日' not in str(data) and 'excerpts' not in data
        assert data['brief']['quote_keys'] == ['q1', 'q2', 'q3', 'q4']
        result = {
            'sections': [
                {
                    'key': 'review',
                    'heading': '回访时限与执行依据',
                    'goal': '核对会议提议与现行规范，说明哪些调整尚未生效',
                    'uses': [],
                    'cites': ['q1', 'q2'],
                },
                {
                    'key': 'services',
                    'heading': '窗口办理量与高峰安排',
                    'goal': '核对月度办理量，提出排班建议',
                    'uses': ['services'],
                },
                {
                    'key': 'delivery',
                    'heading': '提醒项目验收与跟进',
                    'goal': '结合周报区分联调和验收状态，列出待办',
                    'uses': [],
                    'cites': ['q3', 'q4'],
                },
            ]
        }
    else:
        assert set(data['excerpts']) == {'q1', 'q2', 'q3'}
        assert '3个工作日' in data['excerpts']['q1'] and '5个工作日' in data['excerpts']['q2']
        assert '尚未通过验收' in data['excerpts']['q3']
        assert data['facts']['services']['table'][-1][-1] == 438
        if role == 'data':
            result = {
                'priority': ['q2', 'q1', 'q3', 'services'],
                'focus': '纪要中的缩短时限方案仍待审议，周报只确认了联调。',
                'limits': '办理量不等于低分反馈数，缺少逐笔时点，不能计算回访达标率。',
            }
        elif role == 'writer':
            result = {
                'paragraphs': {
                    'review': '服务规范明确了回访期限和登记要求。周会提出缩短期限，仍待合规组审议。建议按现行规范检查到期工单，审批后再同步提醒规则。',
                    'services': '建议在业务高峰期单列回访值班岗。办理量不能说明回访是否按期完成，需另查受理和办结时间。',
                    'delivery': '联调完成后，导出功能仍待验收。建议保留人工登记，在导出结果与台账逐笔核对后再切换。',
                }
            }
        else:
            assert data['candidate'][0]['cites'] == ['q1', 'q2']
            result = {
                'passed': True,
                'reason': '区分了生效要求、待审议提案和联调进度，未据办理量推算回访达标率。',
            }
    return json.dumps({'receipt': packet['receipt'], 'result': json.dumps(result, ensure_ascii=False)})


def verify(out):
    def compact(text):
        return ''.join(text.split())

    md = (out / '回访与项目复盘-模拟-v2.md').read_text(encoding='utf8')
    word = out / '回访与项目复盘-模拟-v2.docx'
    with zipfile.ZipFile(word) as archive:
        assert archive.testzip() is None
    doc = Document(word)
    assert len(doc.tables) == 1
    docx = ''.join(p.text for p in doc.paragraphs) + ''.join(
        c.text for row in doc.tables[0].rows for c in row.cells
    )
    pdf = out / '回访与项目复盘-模拟-v2.pdf'
    assert b'/FontFile2' in pdf.read_bytes()
    pages = [p.extract_text() for p in PdfReader(pdf).pages]
    sources = ['窗口周会纪要-模拟.docx', '客户服务规范-模拟.pdf', '提醒项目周报-模拟.md']
    locators = ['正文第3段', '第1页第4段', '第3行']
    for content in [md, docx, ''.join(pages)]:
        text = compact(content)
        for i, (name, locator) in enumerate(zip(sources, locators, strict=True), 1):
            digest = hashlib.sha256((out / name).read_bytes()).hexdigest()[:10]
            assert f'〔引{i}〕{name}·{locator}·文件指纹{digest}' in text, (name, digest)
        for part in [
            '模拟',
            '3个工作日',
            '5个工作日',
            '待合规组审议',
            '尚未通过验收',
            '1020',
            '438',
            '文档出处',
            '正文第3段',
            '第1页',
            '第3行',
            '引1',
            '引2',
            '引3',
            '每周五',
        ]:
            assert part in text, (part, text)
        assert not re.search('LOCAL_|旧版回访|历史复盘|引4|异常退单|直营网点', text)
    print('PASS exported wording and confirmed references, PDF pages', len(pages))


if __name__ == '__main__':
    folders = []

    def build(out):
        folders.append(out)
        prepare(out)

    run('knowledge', reply, prepare=build)
    assert calls == ['planner', 'data', 'writer', 'checker', 'manager'], calls
    verify(folders[0])
