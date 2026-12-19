"""Produce report text and check its required facts against the supplied data snapshot."""

import re
from collections import Counter

from .data import SCENARIOS


def render(scenario: str, data: dict) -> str:
    if scenario not in SCENARIOS or scenario != data['scenario'] or (
        data['department'], data['period']
    ) != SCENARIOS[scenario]:
        raise ValueError('报告场景与数据范围不一致')
    m = data['metrics']
    if scenario == 'tech':
        lines = [
            '# 2026年第二季度技术部工作汇报',
            '## 项目进度',
            f"本季度共跟进 {m['projects_total']} 个项目，已完成 {m['completed']} 个，进行中 {m['in_progress']} 个。",
            *(f"- {r['name']}（{r['status']}）" for r in data['projects']),
            '## 人员考勤',
            f"应出勤 {m['expected_days']} 人日，实际出勤 {m['attended_days']} 人日，出勤率 {m['attendance_rate']:g}%。",
            '## 成果统计',
            f"本季度共登记 {m['achievements']} 项成果。",
            *(f'- {item}' for item in data['highlights']),
            '## 下一步计划',
            '优先推进在建项目的验收准备，复查上线服务的稳定性和告警响应情况。',
        ]
    else:
        lines = [
            '# 2026年第一季度行政部工作汇报',
            '## 行政服务满意度',
            f"行政服务满意度为 {m['satisfaction_rate']:g}%。有效问卷 {m['responses']} 份，其中满意 {m['satisfied']} 份。",
            f"按五分制统计，评分达到 {m['satisfaction_min_score']} 分计为满意。空白问卷 {m['blank_responses']} 份，未计入分母。",
            '## 服务办理情况',
            f"本季度办理行政服务 {m['services']} 件。问卷结果仅反映有效样本的意见。",
            *(f'- {item}' for item in data['highlights']),
            '## 下一步计划',
            '回访低分评价对应的服务事项，记录处理结果，并在办结时邀请用户评价。',
        ]
    lines.extend(['## 数据来源', '本报告使用模拟数据。' + '、'.join(data['sources']) + '。'])
    return '\n\n'.join(lines) + '\n'


def contradictions(text: str, metrics: dict, *, excerpts=None) -> list[str]:
    """Flag categorical claims contradicted by the data or outside its granularity."""
    rules = (
        (metrics.get('completed', 0) < metrics.get('projects_total', 0),
         r'(?:(?:全部|所有)项目(?:都|均)?|项目(?:已)?(?:全部|均|都))(?:已|已经)?(?:完成|结项)', '仍有项目未完成'),
        (metrics.get('attended_days', 0) < metrics.get('expected_days', 0),
         r'全员(?:满勤|出勤|全勤)|(?:无|没有)缺勤(?:记录|情况)?', '实到人日少于应到人日'),
        (metrics.get('achievements'), r'(?:没有|尚无|未(?:取得|登记|产生))(?:任何|一项)?成果', '已有登记成果'),
        (metrics.get('satisfied', 0) < metrics.get('responses', 0),
         r'(?:问卷|受访者|用户)(?:全部|均|都)(?:评价为|表示)?满意|全部满意', '存在低于满意阈值的评分'),
        (metrics.get('blank_responses'), r'(?:无|未收到|没有(?:收到)?)(?:任何)?空白问卷', '存在空白问卷'),
        (metrics.get('services'), r'(?:未|没有)(?:办理|提供)(?:任何)?(?:行政)?服务', '已有服务办理记录'),
    )
    statements = [s for s in re.split(r'[。！？\n]', text) if not re.search(r'目标|力争|建议|希望|计划|争取|并非|并未|未能', s)]
    issues = [message for conflict, pattern, message in rules
              if conflict and any(re.search(pattern, s) for s in statements)]
    # The questionnaire import has one overall score per response, no item ratings.
    if metrics.get('responses'):
        # Low but valid ratings and blank forms are disjoint. A sentence may mention both
        # legitimately, so require a positive membership claim rather than a word match.
        blank_included = (
            r'有效(?:评分|问卷|样本)(?:之?中|内)?(?:既有低分(?:记录|问卷|评分)?[，、]?)?'
            r'(?:也|还|仍|同时)?(?:包含|含有|包括|有|存在)(?:少量|部分)?空白(?:记录|评分|问卷)'
            r'|空白(?:问卷|评分|记录)(?:也|仍|均)?(?:计入|纳入|算作)(?:了)?(?:有效(?:问卷|评分|样本)|满意度分母)'
        )
        if any(re.search(blank_included, s) and not re.search(r'不能|不应|不得|并非|是否|误将|避免|防止|未计入|不计入', s)
               for s in re.split(r'[。！？；\n]', text.replace('**', ''))):
            issues.append('空白评分只计入回收记录，不属于有效问卷，不能写入满意度分母')
        rating = r'(?:多数|大部分|所有|各项|各个|全部)(?:评价|评分|服务|调查|问卷)?(?:维度|指标|分项|题项).{0,6}(?:获(?:得)?认可|获(?:得)?好评|满意度较高|表现良好)'
        claims = [claim for s in re.split(r'[。！？；，\n]', text.replace('**', ''))
                  if not re.search(r'无法|不能|不足以|是否|未必|并非|不得|不代表|不说明|假设|建议|未获', s)
                  for claim in re.findall(rating, s)]
        if any(not any(claim in quote for quote in (excerpts or {}).values()) for claim in claims):
            issues.append('问卷只有总体评分，请删除无分项依据的评价维度结论')
    return issues


def citation_conflicts(text: str, excerpts: dict[str, str]) -> list[str]:
    """Check a chapter against its assigned excerpts. A human can resolve differences in scope."""
    rules = (
        (r'未通过验收|验收未通过', r'已(?:经)?通过验收|验收已(?:经)?通过',
         '记录了未通过验收的事项，请区分联调与验收状态'),
        (r'待[^。！？\n]{0,10}(?:审议|审批|批准)|未(?:获批准|通过审批|获批)',
         r'(?:新规|新方案|新时限|新制度|草案|拟议调整).{0,5}已(?:经)?(?:正式)?(?:生效|获批|通过审批)',
         '含待审议或未获批的提案，请核对生效依据'),
    )
    statements = [part for part in re.split(r'[。！？；，\n]', text.replace('**', ''))
                  if not re.search(r'并非|不能认定|尚不能|无法确认|是否|误写为|不得写成', part)]
    issues = []
    for source, claim, message in rules:
        refs = ['引' + key[1:] for key, value in excerpts.items() if re.search(source, value)]
        if refs and any(re.search(claim, part) for part in statements):
            issues.append('、'.join(refs) + message)
    pending = [k for k, v in excerpts.items() if re.search(r'未(?:获批准|通过审批|获批)', v)]
    reviewing = r'(?:正在|尚在|仍在|处于)审批中|正在审批|已(?:经)?提交审批|已(?:经)?进入审批流程'
    if (pending and not any(re.search(reviewing, v) for v in excerpts.values())
            and any(re.search(reviewing, s) and not re.search(r'无法|不能|未必|不代表|若|假设', s) for s in statements)):
        issues.append('、'.join('引' + k[1:] for k in pending) + '仅说明未获批，请核实是否已送审或正在审批')
    return issues


def _equivalent(line):
    # Normalize limited grammatical variants, keeping the complete factual line and its units.
    line = re.sub(r'出勤率为\s*(?=\d)', '出勤率 ', line)
    return re.sub(r'其中\s*(\d+)\s*份满意', r'其中满意 \1 份', line)


def _project_scope(line, projects):
    # A qualified remainder only excludes pending projects named as such before the claim.
    pending = [r['name'] for r in projects if r['status'] == '进行中']

    def qualified(match):
        before = line[:match.start()]
        if pending and all(re.search(re.escape(name) + r'[^，。；]{0,10}(?:进行中|在建|仍在推进|尚未完成)', before)
                           for name in pending):
            return '其余已述事项'
        return match.group()

    return re.sub(r'(?:其余|其他|剩余)(?:已登记的?|的)?项目', qualified, line)


def check(scenario: str, data: dict, markdown: str) -> list[str]:
    try:
        baseline = render(scenario, data)
    except (KeyError, TypeError, ValueError):
        return ['数据缺失或场景不匹配']
    required = [s for s in baseline.splitlines() if s]
    actual = [s.strip() for s in markdown.splitlines() if s.strip()]
    issues = []
    if not actual or actual[0] != required[0] or sum(s.startswith('# ') for s in actual) != 1:
        issues.append('一级标题缺失、重复或与部门季度不一致')
    if any(s.startswith('#') and not re.match(r'^#{1,2} [^# ]', s) for s in actual):
        issues.append('标题应使用一级或二级 Markdown 标题')
    expected_headers = [s for s in required if s.startswith('## ')]
    if [s for s in actual if s.startswith('## ')] != expected_headers:
        issues.append('章节缺失、新增、重复或顺序错误，建议只写在下一步计划内')
    # The writer may add qualitative observations, but only sourced facts can carry figures.
    section = ''
    present = set()
    for line in actual:
        if line.startswith('## '):
            section = line
        present.add((section, _equivalent(line)))
        if line not in required:
            other = r'行政部|问卷|满意度|低分回访' if scenario == 'tech' else r'技术部|数据归档服务|考勤|出勤率'
            if re.search(other, line):
                issues.append('摘要和计划仅限本部门已提供的资料，请删除其他场景的事项')
            if scenario == 'admin' and any(
                re.search(r'员工|职工|居民|市民|师生|学生', claim)
                and not re.search(r'无法确认|不能推断|并非|未核实|不推测|不代表|是否', claim)
                and (section != '## 下一步计划' or re.search('满意|评价|受访|回访|反馈|问卷', claim))
                for claim in re.split(r'[，。；！？]', line)
            ):
                issues.append('问卷未记录受访者身份，请只描述有效评分')
        if section != '## 下一步计划' and line not in required:
            scoped = _project_scope(line, data['projects']) if scenario == 'tech' else line
            issues.extend(contradictions(scoped, data['metrics']))
            if scenario == 'tech' and any(
                r['status'] == '进行中' and re.search(re.escape(r['name']) + r'(?:项目)?(?:已|已经)(?:完成|结项)', line)
                for r in data['projects']
            ):
                issues.append('在建项目不能写成已完成')
            # Neither quarterly brief supplies a comparison period or an acceptance record.
            for claim in re.split(r'[，。；！？]', line.replace('**', '')):
                if re.search(r'建议|计划|拟|待核|无法|不能|不足以|尚未|有待|下一步', claim):
                    continue
                if re.search(r'(?:出勤|考勤|满意度|办理量|业务量|整体|工作).{0,8}(?:平稳|稳定|改善|上升|下降|提高|增长|下滑|持平)|(?:同比|环比|逐月|持续)(?:有所|稳步)?(?:上升|下降|提高|增长|改善|持平)', claim):
                    issues.append('缺少可比期间数据，不能认定趋势或稳定性')
                if scenario == 'tech' and re.search(r'验收准备|已.{0,6}验收|进入验收|通过验收', claim):
                    issues.append('没有验收记录，请把验收准备放入下一步计划')
    for line in required[1:]:
        if line.startswith('## '):
            section = line
        elif section != '## 下一步计划' and (section, line) not in present:
            issues.append(f'{section[3:]}缺少或改动了核验内容：{line}')
    if '## 下一步计划' in actual:
        following = actual[actual.index('## 下一步计划') + 1:]
        if not following or following[0].startswith('#'):
            issues.append('下一步计划为空')
    numbers = r'\d+(?:\.\d+)?%?'
    if Counter(re.findall(numbers, baseline)) != Counter(re.findall(numbers, markdown)):
        issues.append('报告数据与统计结果不一致或包含未核实数字')
    return issues
