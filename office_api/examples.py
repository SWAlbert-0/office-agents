"""Editable, explicitly fictional case files. Imports use the same normalized source records as uploads."""

import csv
import hashlib
import io

from office_tools import cycles
from office_tools.datasets import normalize, parse_file

from . import publication
from . import workspace as ws
from .identity import actor

CASES = {
    'operations': {
        'department': '市民服务中心',
        'period': '2026-04',
        'title': '窗口受理与渠道复盘（模拟）',
        'summary': '4 月办理 280 次，比 3 月少 120 次，距月度目标还差 70 次。其中，现场受理减少 110 次。\n建议本周先查漏报，再决定是否调整早班。请批准为期两周的分时登记试点，无需新增岗位。',
        'views': {'services': {'chart': 'history', 'detail': 'category', 'analyze': True}},
        'breaks': [],
        'blocks': [
            (
                'services',
                '办理量与渠道变化',
                '3 月现场、线上、转办三类合计 400 次，4 月合计 280 次。现场受理从 240 次降至 130 次，线上少 20 次，转办多 10 次。线上与转办的合计也在下降，当前台账无法支持“现场客流全部转往线上”的判断。',
            ),
            (
                'decision',
                '例会需要决定的事项',
                '建议暂时保留早班双岗。单月总量无法反映排队高峰，直接减少一个岗位可能延长早间等待。试点期间由值班组在现有登记表追加开放时段和等候人数。\n\n**试点的判断条件**\n\n- 若出现缺报，先补齐日结单并重算降幅，保留本版供核对。\n- 若同一时段连续三个工作日排队超过十人，下一班次提前安排机动岗。\n- 若客流下降且等候时间没有增加，再评估缩短双岗重叠时间。',
            ),
            (
                'followup',
                '复核责任与交付物',
                '| 负责人 | 截止 | 交付物 |\n| --- | --- | --- |\n| 统计岗 | 5 月 6 日 | 日结单与系统流水差异清单 |\n| 值班组 | 5 月 8 日 | 现场、线上和转办的口径确认单 |\n| 运营主管 | 5 月 22 日 | 按时段对比等候人数和开放工时，提交调班意见 |\n\n下次例会同时检查服务量和等候时间。只出现总量回升，不能据此认定试点改善了排队体验。',
            ),
        ],
    },
    'delivery': {
        'department': '数字交付组',
        'period': '2026Q2',
        'title': '二季度项目交付与验收（模拟）',
        'summary': '本季度纳入 12 个项目，已完成 6 个，延期 2 个。延期均集中在接口集成类。\n请项目会确定联调窗口与验收签字人。若无法在 7 月首周完成两项复核，建议分批验收已具备条件的功能。',
        'views': {'projects': {'chart': 'period', 'detail': 'category', 'analyze': True}},
        'breaks': ['risk'],
        'blocks': [
            (
                'projects',
                '交付组合与状态分布',
                '接口集成类共 4 项，只有 1 项完成。延期的两项分别是身份同步和对账回传。报表工具的完成数为 3，窗口改造为 2。项目规模不同，完成个数不能折算为工时进度或合同回款比例。',
            ),
            (
                'risk',
                '两项延期的验收路径',
                '**身份同步**\n\n建议先冻结字段清单，由集成组与目录管理员共同回放新增、修改和停用三种状态。停用账户仍能进入业务页面时，保持延期并登记失败样本。\n\n**对账回传**\n\n建议财务接口岗选取一批已结算模拟单，交付组按日核对入账笔数与金额。对重复回传的单据单独记录，避免将重复入账误判为补差成功。',
            ),
            (
                'gates',
                '下一次交付评审',
                '| 复核对象 | 责任方 | 计划日期 | 通过条件 |\n| --- | --- | --- | --- |\n| 身份同步 | 集成组 | 7 月 3 日 | 状态一致，双方保存回放清单 |\n| 对账回传 | 财务接口岗 | 7 月 6 日 | 笔数与金额均一致，重复回传不重复入账 |\n| 分批验收 | 项目办 | 7 月 7 日 | 明确可签收范围与未闭环项 |\n\n验收前保留当前状态。下一期请按项目编号核对签收记录，避免把新纳入的项目当作本批次的延期消化量。',
            ),
        ],
    },
    'office': {
        'department': '行政服务部',
        'period': '2026Q1',
        'title': '行政服务与值班安排（模拟）',
        'summary': '季度出勤率 95.62%，应到与实到相差 22 人日。40 份有效回访中有 34 份满意，3 月满意度为 75%。\n建议先复核 2 月的出勤差额和 3 月的低分回访，两者发生月份不同，暂不据此增编。',
        'views': {
            'attendance': {'chart': 'period', 'detail': 'department'},
            'surveys': {'chart': 'period', 'analyze': True},
        },
        'breaks': ['surveys', 'plan'],
        'blocks': [
            (
                'attendance',
                '出勤人日与部门对照',
                '2 月差额为 12 人日，占季度差额的一半以上。跨部门对照时需先核对排班和岗位职责。请按各部门自己的应到人日计算出勤率，避免用三个单月比率的算术平均值代替季度出勤率。\n\n**建议核对**　由考勤岗对照外勤单、调休单和请假台账，把已批准离岗与尚缺记录分开列示。',
            ),
            (
                'surveys',
                '回访质量与样本边界',
                '3 月有 16 份有效问卷，4 份评分低于 4 分，占全季低分问卷的三分之二。当前问卷没有对应的经办班次，无法用月度出勤率判断某次低分是否与排班有关。\n\n优先复核 3 月的四份反馈，分别记录等候、材料退补或其他问题。若同一事项反复发生，先修改告知单，再安排新一轮回访。',
            ),
            (
                'plan',
                '四月试行安排',
                '| 工作 | 牵头岗位 | 完成时间 | 验收依据 |\n| --- | --- | --- | --- |\n| 差额拆分 | 考勤岗 | 4 月 3 日 | 22 人日逐项对应审批或待核记录 |\n| 低分回访 | 服务台主管 | 4 月 8 日 | 记录问题类别和复核结果 |\n| 排班试行 | 部门主管 | 4 月 15 日 | 明确午间替岗人和交接时间 |\n\n试行期保留原有编制。记录午间到访人数、等候时间和回访有效份数。若回访渠道发生变化，应先分渠道核对再比较满意度。',
            ),
        ],
    },
}


def tables(case):
    dept = CASES[case]['department']
    if case == 'operations':
        rows = []
        for month, counts in [
            ('2025-04', (165, 95, 40)),
            ('2025-11', (164, 96, 35)),
            ('2025-12', (190, 128, 40)),
            ('2026-01', (192, 112, 38)),
            ('2026-02', (176, 104, 40)),
            ('2026-03', (240, 120, 40)),
            ('2026-04', (130, 100, 50)),
        ]:
            rows.extend(
                (dept, month, value, channel)
                for channel, value in zip(('现场受理', '线上受理', '转办'), counts, strict=True)
            )
        yield 'services', ('department', 'date', 'count', 'category'), rows
    elif case == 'delivery':
        rows = []
        for label, names, states in [
            ('接口集成', '身份同步 对账回传 通知推送 工单接口', '已延期 已延期 进行中 已完成'),
            ('报表工具', '月末清单 指标校验 报表归档 报表订阅', '已完成 已完成 已完成 未开始'),
            ('窗口改造', '叫号联动 取件查询 大屏适配 网点迁移', '已完成 已完成 进行中 进行中'),
        ]:
            for i, (name, status) in enumerate(zip(names.split(), states.split(), strict=True)):
                rows.append((dept, f'2026-0{4 + i % 3}', f'P{len(rows) + 1:02}', name, status, label))
        yield 'projects', ('department', 'date', 'id', 'name', 'status', 'category'), rows
    else:
        rows = [
            (name, f'2026-0{i}', a, b)
            for name, values in [
                (dept, [(180, 175), (142, 130), (180, 175)]),
                ('综合保障部', [(120, 116), (100, 98), (120, 116)]),
            ]
            for i, (a, b) in enumerate(values, 1)
        ]
        yield 'attendance', ('department', 'date', 'expected', 'attended'), rows
        scores = [[5] * 6 + [4] * 5 + [3, ''], [5] * 8 + [4] * 3 + [2], [5] * 7 + [4] * 5 + [3, 3, 2, 1, '']]
        yield (
            'surveys',
            ('department', 'date', 'id', 'score'),
            [
                (dept, f'2026-0{i}', f'Q{i}-{j}', s)
                for i, group in enumerate(scores, 1)
                for j, s in enumerate(group, 1)
            ],
        )


def inputs(case):
    for kind, fields, rows in tables(case):
        mapping = {key: ws.FIELDS[key] for key in fields}
        stream = io.StringIO(newline='')
        writer = csv.writer(stream)
        writer.writerow(mapping.values())
        writer.writerows(rows)
        yield kind, ws.KINDS[kind] + '-模拟.csv', stream.getvalue().encode('utf-8-sig'), mapping


def create(db, case):
    ws.require(case in CASES, '未找到样例。', 404)
    spec = CASES[case]
    dept, period = spec['department'], spec['period']
    evidence = {}
    for kind, name, raw, mapping in inputs(case):
        digest = hashlib.sha256(raw).hexdigest()
        sid = hashlib.sha256((actor() + digest).encode()).hexdigest()[:32]
        rows = normalize(parse_file(name, raw), kind, mapping)
        if not db.execute('SELECT 1 FROM sources WHERE id=? AND owner=actor()', (sid,)).fetchone():
            ws.add_source(db, sid, name, kind, rows)
        if kind == 'services':
            facts, _ = cycles.measure(rows, kind, dept, period, 20, 350)
            facts['benchmark'] = 350
        else:
            facts = ws.analyze(rows, kind, dept, period)
        facts.update(
            id=sid,
            name=name,
            kind=kind,
            sample=True,
            total=len(rows),
            provenance=f'模拟台账，文件指纹 {digest[:10]}。',
        )
        evidence[kind] = facts
    sections = [ws.Section(key=k, heading=h, text=t) for k, h, t in spec['blocks']]
    blocks = ws.validate_blocks(sections, evidence, spec['title'])
    result = ws.insert_doc(db, spec['title'], dept, period, evidence, blocks)
    doc = ws.document(db, result['id'])
    layout = publication.Layout(
        edition=case,
        summary=spec['summary'],
        breaks=spec['breaks'],
        views=spec['views'],
        cover=case != 'office',
        toc=case != 'delivery',
    )
    publication.configure(db, doc, layout)
    publication.save(db, doc, 1)
    return result
