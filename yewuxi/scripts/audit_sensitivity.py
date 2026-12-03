"""T34 失败归因辅助：评估 A01 营业时段修正对 Golden Query 的影响。

T33 审计发现 A01 的 hours（00:00—24:00）与高德快照、自身 EV-A01-H 证据
（10:00—21:00）冲突。本脚本只在内存中把 A01 改为 10:00—21:00，
不改数据文件，比较修正前后的 Golden Query 指标与失败项，用于判断
当前 1.0 指标里有多少依赖这条矛盾数据。
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.eval_golden import DEFAULT_DATA, DEFAULT_LABELS, DEFAULT_QUERIES, evaluate, load_labels


def metrics(report: dict) -> dict:
    return {
        'hit_rate_at_5': report['hit_rate_at_5'],
        'ndcg_at_5': report['ndcg_at_5'],
        'hard_constraint_violation_rate': report['hard_constraint_violation_rate'],
        'empty_answer_accuracy': report['empty_answer_accuracy'],
        'failed_queries': [item['id'] for item in report['failed_queries']],
        'per_query_ndcg': {item['id']: item.get('ndcg_at_5') for item in report['per_query']},
        'per_query_count': {item['id']: len(item.get('returned_ids') or []) for item in report['per_query']},
    }


def main() -> int:
    data = json.loads(DEFAULT_DATA.read_text(encoding='utf-8'))
    queries = json.loads(DEFAULT_QUERIES.read_text(encoding='utf-8'))
    labels = load_labels(DEFAULT_LABELS)
    baseline = evaluate(data, queries, labels)

    fixed = copy.deepcopy(data)
    a01 = next(shop for shop in fixed['shops'] if shop['id'] == 'A01')
    a01['hours'] = [{'days': [0, 1, 2, 3, 4, 5, 6], 'open': '10:00', 'close': '21:00'}]
    a01['hours_label'] = '每日 10:00—21:00（高德快照，非实时）'
    after = evaluate(fixed, queries, labels)

    before_m = metrics(baseline)
    after_m = metrics(after)
    changed = {
        qid: {'before_count': before_m['per_query_count'][qid],
              'after_count': after_m['per_query_count'][qid],
              'before_ndcg': before_m['per_query_ndcg'][qid],
              'after_ndcg': after_m['per_query_ndcg'][qid]}
        for qid in before_m['per_query_count']
        if (before_m['per_query_count'][qid] != after_m['per_query_count'][qid]
            or before_m['per_query_ndcg'][qid] != after_m['per_query_ndcg'][qid])
    }
    result = {
        'scenario': '仅在内存把 A01 hours 改为 10:00—21:00，不写回数据文件',
        'baseline': before_m,
        'after_a01_fix': after_m,
        'changed_queries': changed,
        'newly_failed': sorted(set(after_m['failed_queries']) - set(before_m['failed_queries'])),
        'note': '若出现新失败，说明当前 1.0 指标依赖 A01 与证据冲突的 24 小时营业字段；'
                'T40 数据 v3 修正后必须重跑并重标 Golden Query。',
    }
    out = ROOT / 'data' / 'golden' / 'sensitivity_a01.json'
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k: result[k] for k in ('baseline', 'after_a01_fix', 'changed_queries', 'newly_failed')},
                     ensure_ascii=False, indent=2))
    print(f'写入 {out}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
