"""Opt-in comparison on synthetic Chinese notes. Run explicitly with --real-bge."""

import argparse
import json
import statistics
import sys
import tempfile
from pathlib import Path
from time import perf_counter

from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from office_api import knowledge
from office_api.store import Store

# Ground truth is a single line number per question, or None when the topic is absent.
NOTES = [
    '客服收到的服务请求响应慢，首次回复超过承诺时限。',
    '访客进入研发区前，接待人要在前台登记陪同。',
    '车辆离开园区前需到门卫出示出门条。',
    '仓储组发现实物数量与账面库存不一致，安排复盘。',
    '差旅报销须附交通票据及住宿发票。',
    '会议室设备维护期间，改用楼上培训场地。',
    '每周五将业务数据库复制到离线介质，定期演练还原。',
    '消防演习时人员循疏散标志到操场集合。',
    '试用员工期满后，由直属主管评价能否转为正式员工。',
    '业务流程联调完成，尚未获得验收签字。',
    '暴雨造成道路积水，配送车辆无法按时到达。',
    '夜间值班结束前，要把未处理事项移交给早班同事。',
    '工作证遗失应立即向保卫处挂失并补办。',
    '采购计划要求三家供应商分别提交报价，择优签约。',
    '本月照明耗电量明显下降，节能改造已有成效。',
    '受理窗口开放时间延长至晚间八点。',
    '员工办理离职手续时，应向信息部交回笔记本电脑。',
    '客户提交的退款申请由财务核实后原路退还。',
    '档案室要求纸质合同按签订年份分柜存放。',
    '生产线零件尺寸偏离标准，该批次产品退回重做。',
    '远程参会人员须提前五分钟测试麦克风。',
    '食堂更新菜单，增设清淡少盐的午餐。',
    '季度销售额高于年初预定的目标。',
    '货梯例行检修，周末暂停使用。',
]
CASES = [
    ('请求超时', 1), ('库房盘点有差异', 4), ('出差要交哪些凭证', 5),
    ('数据备份与恢复', 7), ('新员工转正考核', 9), ('送货晚点的天气原因', 11),
    ('早晚班交接', 12), ('丢了工牌怎么办', 13), ('离开公司后归还电脑', 17),
    ('次品返工', 20), ('消防演习', 8), ('退款申请', 18), ('纸质合同', 19),
    ('海外商标注册', None), ('医院挂号预约', None),
]


# Additional phrases not used to select the first-batch similarity threshold.
HOLDOUT = [('带客户去实验区要登记吗', 2), ('开车出园需要什么证明', 3), ('临时在哪里开会', 6),
           ('招标比价', 14), ('晚上几点停止受理', 16), ('线上开会音频检查', 21),
           ('本季度营收是否达标', 23), ('周末能用运货电梯吗', 24), ('育儿假怎么算', None), ('汇率换算', None)]


def measure(client, query, hybrid):
    data = {'query': query}
    if hybrid:
        data.update(mode='hybrid', consent=True)
    start = perf_counter()
    res = client.post('/api/knowledge/search', json=data).raise_for_status().json()
    ms = round((perf_counter() - start) * 1000, 2)
    meta = res.get('semantic', {})
    if hybrid and (res.get('mode') != 'hybrid' or meta.get('candidates') != len(NOTES)):
        raise SystemExit('未完成本机 BGE-M3 对照，已停止统计。请检查本地模型、服务和占用情况。')
    return [row['seq'] for row in res['items'][:3]], ms, meta


def compare(client, cases=CASES):
    # First observed load may already be warm. Never unload a model used by another task.
    _, first, initial = measure(client, cases[0][0], True)
    report = {
        'model': initial['model'], 'digest': initial['digest'], 'candidates': len(NOTES),
        'first_request_ms': first, 'first_model_load_ms': initial['load_ms'],
        'positive_queries': sum(expected is not None for _, expected in cases),
        'absent_queries': sum(expected is None for _, expected in cases),
        'notes_by_line': dict(enumerate(NOTES, 1)), 'rows': [],
    }
    for query, expected in cases:
        row = {'query': query, 'expected': expected}
        for mode in ('keyword', 'hybrid'):
            top, ms, meta = measure(client, query, mode == 'hybrid')
            if meta and initial['digest'] != meta['digest']:
                raise SystemExit('本机权重已变化，无法汇总。')
            row[mode] = {'top3': top, 'other_lines': [i for i in top if i != expected], 'ms': ms}
            if meta:
                row[mode]['load_ms'] = meta['load_ms']
        report['rows'].append(row)
    for mode in ('keyword', 'hybrid'):
        rows = report['rows']
        report[mode] = {
            'hit_at_1': sum(r['expected'] in r[mode]['top3'][:1] for r in rows),
            'hit_at_3': sum(r['expected'] in r[mode]['top3'] for r in rows),
            'other_lines_at_3': sum(len(r[mode]['other_lines']) for r in rows),
            'absent_with_hits': sum(bool(r[mode]['top3']) for r in rows if r['expected'] is None),
            'subsequent_median_ms': statistics.median(r[mode]['ms'] for r in rows),
            'subsequent_max_ms': max(r[mode]['ms'] for r in rows),
        }
    return report


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument('--real-bge', action='store_true', required=True)
    args.add_argument('--holdout', action='store_true')
    options = args.parse_args()
    runtime = ROOT / '.runtime'
    runtime.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=runtime) as folder:
        store = Store(Path(folder))
        knowledge.setup(store)
        knowledge.add(store, '模拟便笺.txt', '\n'.join(NOTES).encode())
        app = FastAPI()
        app.include_router(knowledge.router(store))
        with TestClient(app) as client:
            print(json.dumps(compare(client, HOLDOUT if options.holdout else CASES), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
