"""Reader-facing findings from authorized aggregates. Never introduce a new data source."""

from decimal import Decimal


def _stat(fact):
    return {m['label']: m['value'] for m in fact.get('metrics', [])}


def executive_summary(uses, facts):
    """Describe scale and outstanding work. Respect the confirmed order and scope."""
    lines = []
    for key in uses:
        fact = facts[key]
        values = _stat(fact)
        line = fact['headline']
        if key == 'attendance' and {'出勤率', '实到', '应到'} <= values.keys():
            gap = values['应到'] - values['实到']
            line = (
                f'出勤率 {values["出勤率"]:g}%，实到比应到少 {gap} 人日。'
                if gap
                else '实到与应到人日相同，出勤率 100%。'
            )
        elif key == 'surveys' and {'有效问卷', '满意', '满意度'} <= values.keys():
            low = values['有效问卷'] - values['满意']
            line = (
                f'满意度 {values["满意度"]:g}%，{values["有效问卷"]} 份有效问卷中有 {low} 份未达到满意标准。'
                if low
                else f'{values["有效问卷"]} 份有效问卷均达到满意标准。'
            )
        elif key == 'projects' and {'项目总数', '已完成', '已延期'} <= values.keys():
            pending = values['项目总数'] - values['已完成']
            line = f'{values["项目总数"]} 个项目已完成 {values["已完成"]} 个。'
            if pending:
                line += (
                    f'其余 {pending} 个中，{values["已延期"]} 个标记为延期。'
                    if values['已延期']
                    else f'还有 {pending} 个待交付。'
                )
        elif key == 'services' and '服务量' in values:
            line = f'本期共办理 {values["服务量"]} 次。'
            if change := fact.get('period_change'):
                line = f'本期共办理 {values["服务量"]} 次，较上期{change}。'
        lines.append(line)
    return ''.join(lines)


def survey_contrast(rows):
    """Compare the last two observed periods. Missing periods are never filled in."""
    previous, current = rows[-2:]
    change = current[2] - previous[2]
    denominator = current[1] - previous[1]
    # Compare displayed rates so the difference can be checked from the published table.
    points = Decimal(str(current[3])) - Decimal(str(previous[3]))
    if points:
        delta = format(abs(points), 'f').rstrip('0').rstrip('.') if '.' in str(points) else str(abs(points))
        rate_change = ('上升' if points > 0 else '下降') + f' {delta} 个百分点'
    else:
        rate_change = '按表中精度持平'

    def count(delta):
        if not delta:
            return '不变'
        return ('增加' if delta > 0 else '减少') + f' {abs(delta)} 份'

    return (
        f'与 {previous[0]} 相比，{current[0]} 满意 {current[2]} 份，有效 {current[1]} 份，满意度 {current[3]}%。'
        f'满意份数{count(change)}，有效问卷数{count(denominator)}，满意度{rate_change}。'
        '问卷只记录总体评分，无法判断具体服务分项或受访者身份。'
    )


def action_options(sections, facts, follow_up, notes):
    """Each option is an unexecuted recommendation. Only refer to sources bound to the chapter."""
    options = {}
    for section in sections:
        key = section['key']
        uses = section['uses']
        if key not in notes and key not in ('actions', 'risks', 'projects', 'services', 'surveys'):
            continue
        if key == 'attendance':
            choices = [
                follow_up(key, facts[key]),
                '建议考勤经办人把已获批的请假、外勤与待查差额分栏，复核前暂缓调整排班。',
            ]
        elif key == 'surveys':
            choices = [
                follow_up(key, facts[key]),
                '建议问卷经办人对照回收清单与有效评分逐笔复核，另列未填评分的记录，避免重复扣除。',
            ]
        elif key == 'projects':
            choices = [
                '项目状态按登记日期归入本期。完成数量不能折算为工时进度或合同回款比例。',
                '同一状态下的项目规模可能不同。未提供分月里程碑，无法从本表判断具体延期天数。',
            ]
        elif key == 'services':
            choices = [
                '办理量按登记记录累加。缺少窗口开放时长，无法仅据总量判断人均工作量。',
                '汇总表未列日内办理时段，无法据此确定早晚高峰或排队时间。',
            ]
        elif key == 'joint' and set(uses) == {'attendance', 'surveys'}:
            choices = [
                '建议在下次复盘时补齐同一时段的值班记录和办理量，再判断排班是否需要调整。',
                '建议对照排班、办件与反馈的登记时间。没有逐项对应关系的记录只作汇总观察。',
            ]
        elif key == 'records' and section.get('cites'):
            choices = [
                '建议经办岗逐项登记起算时间、办结时间和适用制度版本，由主管复核是否超时。',
                '建议制度负责人建立版本清单，将现行条款与拟议变更分列，审批结论明确后再更新办事指引。',
            ]
        elif key == 'overview' and uses == ['projects']:
            choices = [
                '建议例会按项目状态逐项确定下一次检查日期，另列需要确认的验收条件。',
                '建议以签收凭据作为下一次项目状态更新的依据。',
            ]
        elif key == 'overview' and uses == ['services']:
            choices = [
                '建议先对账，再根据等候时间决定是否调班。',
                '建议按日核实缺报与重复登记，确认后再评价窗口负荷。',
            ]
        elif key == 'risks' and uses == ['projects']:
            choices = [
                '本表未列延期原因和恢复日期，建议逐项查对原计划并登记需要协调的事项。'
                if _stat(facts['projects']).get('已延期')
                else '未标为延期的项目也需确认验收节点，不能只凭登记状态预测完成日期。',
                '项目状态没有列出验收条件，建议把待联调、待签收与已签收的交付物分开登记。',
            ]
        elif key == 'overview':
            choices = [
                '建议本次例会先确认需要追查的差异，再决定是否调整人员安排。',
                '建议优先核实数据覆盖范围，待明细补齐后再评价改进效果。',
            ]
        elif key == 'actions' and uses == ['services']:
            choices = [
                action_list(uses, facts, follow_up).removeprefix('- '),
                '建议统计岗逐日将系统流水与日结单对账，按缺报、重复和待查三类编制差异清单，交窗口负责人确认。',
            ]
        elif key == 'actions' and uses == ['projects']:
            choices = [
                action_list(uses, facts, follow_up).removeprefix('- '),
                '建议项目办按交付物核对计划与签收日期，明确下一里程碑，将仍需协调的事项提交下次例会。',
            ]
        elif key == 'actions':
            choices = [
                '建议主管在下次例会逐项检查责任岗位、处理结果和未结原因，未完成的事项另定复查日期。',
                '建议各经办岗按事项登记核对结论与凭据，由主管复查未结事项，明确下一次跟进时间。',
            ]
        else:
            choices = [
                '建议逐项核实本节所用资料的适用范围，未能确认的内容单独列为待办。',
                '建议补全原始凭据和复查记录，待责任岗位核对后再作判断。',
            ]
        if uses or section.get('cites'):
            options[key] = choices
    return options


def action_list(uses, facts, follow_up):
    """Use a different owner, check and handoff for each source. Deadlines are proposals."""
    lines = []
    for key in uses:
        fact = facts[key]
        values = _stat(fact)
        if key == 'projects' and values.get('已延期', 0):
            text = f'建议项目办先复查 {values["已延期"]} 个延期项目的计划节点和最新状态，逐项登记依赖、下一里程碑与复查日期。'
        elif key == 'services' and fact.get('table'):
            peak = max(r[1] for r in fact['table'])
            periods = [r[0] for r in fact['table'] if r[1] == peak]
            if len(periods) == 1 and peak:
                text = f'建议统计岗优先核对 {periods[0]} 的 {peak} 次办理记录与日结单，分列漏报、重复和待确认事项。'
            else:
                text = '建议统计岗按期核对日结单和办理流水，单列零值、缺报和重复登记。'
        else:
            text = follow_up(key, fact)
        lines.append('- ' + text)
    return '\n'.join(lines)
