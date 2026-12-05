"""Golden Query 30 条评测：HitRate@5 / NDCG@5 / 硬约束违反 / 空态正确 / 路线约束。

用法：
    python scripts/eval_golden.py
    python scripts/eval_golden.py --data data/candidates.json --out data/golden/report.json

评测对象是 `data/candidates.json`（当前 100 店候选集，schema 2.0.0）。主应用仍加载
`data/frozen.json`（T62 未完成），所以结果中的 data_tag 必须与线上数据版本分开看。

标签来自 `data/golden/labels.csv`，目前是 `rule_seeded_unadjudicated`：按查询意图直接
从店铺字段推导，未使用系统 top5 反推，但也没有完成两名独立标注员签字。因此指标只作
软件回归基线，不作为真实推荐效果结论。硬约束由本脚本独立复核，不复用 `eligible()` 的返回值。
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.domain import (STRONG_SOURCES, Query, parse_at, plan_route, recommend,
                        walk)
from app.schema import EVIDENCE_MAX_AGE_DAYS

TZ = timezone(timedelta(hours=8))
DEFAULT_DATA = ROOT / 'data' / 'candidates.json'
DEFAULT_QUERIES = ROOT / 'data' / 'golden' / 'queries.json'
DEFAULT_LABELS = ROOT / 'data' / 'golden' / 'labels.csv'
EPS = 1e-9


def minute(text: str) -> int:
    hour, mins = map(int, text.split(':'))
    return hour * 60 + mins


def audit_service_window(shop: dict, arrival: datetime, stay: int):
    """独立复算可服务窗口：到达在 [open, close) 且用餐结束不晚于 close。"""
    local = arrival.astimezone(TZ)
    matches = []
    for offset in (-1, 0):
        day = local.date() + timedelta(days=offset)
        start_day = datetime.combine(day, datetime.min.time(), TZ)
        for period in shop.get('hours', []):
            if day.weekday() not in period['days']:
                continue
            start, end = minute(period['open']), minute(period['close'])
            if start == end:
                continue
            if end < start:
                end += 1440
            opens = start_day + timedelta(minutes=start)
            closes = start_day + timedelta(minutes=end)
            if opens <= local and local + timedelta(minutes=stay) <= closes:
                matches.append(closes)
    return max(matches) if matches else None


def audit_evidence(data: dict, shop: dict, at: datetime, valid_through: datetime | None = None):
    """独立复算营业证据：新鲜 supports 必须覆盖用餐结束，闭店/不确定一票否决。"""
    relevant = []
    for e in data['evidence']:
        if e['target_id'] != shop['id'] or e['field'] != 'hours':
            continue
        observed, expires = parse_at(e['observed_at']), parse_at(e['expires_at'])
        cap = min(expires, observed + timedelta(days=EVIDENCE_MAX_AGE_DAYS))
        if observed <= at < cap:
            relevant.append((e, cap))
    if any(e['result'] in ('closed', 'uncertain') for e, _ in relevant):
        return None
    strong = [cap for e, cap in relevant
              if e['result'] == 'supports' and e['source_type'] in STRONG_SOURCES
              and (valid_through is None or valid_through < cap)]
    return min(strong) if strong else None


def audit_recommendation(data: dict, query: Query, item: dict) -> list[str]:
    """独立复核一条推荐结果的硬约束；不复用 eligible()。"""
    shop = item['shop']
    problems = []
    if shop.get('data_level') != 'A':
        problems.append('非A级数据')
    if shop.get('temporarily_closed'):
        problems.append('暂停营业')
    if query.area_id and shop.get('area_id') != query.area_id:
        problems.append('片区不符')
    if query.category and shop.get('category') != query.category:
        problems.append('类别不符')
    if query.q and query.q.casefold() not in (shop['name'] + ' '.join(shop['signature_dishes'])).casefold():
        problems.append('关键词不符')
    price = shop.get('avg_price')
    if price is None or price > query.budget + EPS:
        problems.append('预算不符或未知')
    if query.avoid and (shop.get('allergens') is None
                        or set(query.avoid).intersection(shop['allergens'])):
        problems.append('忌口冲突或信息未知')
    hotel = next(h for h in data['hotels'] if h['id'] == query.hotel_id)
    _, _, minutes = walk(hotel, shop)
    if minutes > query.max_walk_minutes:
        problems.append('步行时间超限')
    arrival = query.at + timedelta(minutes=minutes)
    stay = shop.get('stay_minutes', 20)
    closes = audit_service_window(shop, arrival, stay)
    end = arrival + timedelta(minutes=stay)
    if closes is None:
        problems.append('到店或用餐时段不营业')
    if audit_evidence(data, shop, query.at, end) is None:
        problems.append('营业证据缺失过期或冲突')
    return sorted(set(problems))


def audit_route(data: dict, query: Query, route: dict) -> list[str]:
    problems = []
    stops = route.get('stops') or []
    if not stops:
        return ['路线无停靠点']
    if stops[0].get('id') != query.hotel_id or stops[-1].get('id') != query.hotel_id:
        problems.append('起终点不是已订酒店')
    shop_stops = [s for s in stops if s.get('type') == 'shop']
    ids = [s['id'] for s in shop_stops]
    if len(ids) != len(set(ids)):
        problems.append('路线重复店铺')
    if route.get('total_minutes', 0) > query.duration + EPS:
        problems.append('总时长超限')
    if route.get('estimated_cost', 0) > query.budget + EPS:
        problems.append('总预算超限')
    if stops[-1].get('walk_minutes', 0) > query.max_walk_minutes:
        problems.append('返程步行超限')
    for stop in shop_stops:
        shop = next((s for s in data['shops'] if s['id'] == stop['id']), None)
        if shop is None:
            problems.append(f'店铺不存在：{stop["id"]}')
            continue
        arrival = parse_at(stop['arrival_at'])
        stay = int(stop.get('stay_minutes', 20))
        if audit_service_window(shop, arrival, stay) is None:
            problems.append(f'{shop["id"]} 到店或用餐时段不营业')
        if audit_evidence(data, shop, query.at, arrival + timedelta(minutes=stay)) is None:
            problems.append(f'{shop["id"]} 营业证据不足')
    return sorted(set(problems))


def load_labels(path: Path):
    labels = {}
    with path.open(encoding='utf-8-sig', newline='') as handle:
        for row in csv.DictReader(handle):
            qid = (row.get('query_id') or '').strip()
            sid = (row.get('shop_id') or '').strip()
            if not qid or not sid:
                continue
            try:
                relevance = int(row.get('relevance', '0'))
            except ValueError:
                relevance = 0
            labels.setdefault(qid, {})[sid] = {
                'relevance': max(0, min(3, relevance)),
                'eligible': (row.get('eligible') or '').strip().lower() == 'true',
                'exclusion_reason': (row.get('exclusion_reason') or '').strip(),
            }
    return labels


def dcg(gains) -> float:
    return sum(gain / math.log2(index + 2) for index, gain in enumerate(gains))


def score_query(data: dict, spec: dict, label_map: dict) -> dict:
    query = Query.from_params(spec['params'], data)
    label_map = label_map or {}
    entry = {'id': spec['id'], 'type': spec['type'], 'tool': spec['tool'],
             'title': spec['title'], 'params': spec['params'],
             'expected_empty': bool(spec.get('expected_empty'))}
    failures = []
    violations = []
    explanation_checks = 0
    explanation_passed = 0
    assertions = spec.get('assertions') or {}

    if spec['tool'] == 'route':
        result = plan_route(data, query)
        route = result.get('route')
        entry['returned_ids'] = [s['id'] for s in (route or {}).get('stops', []) if s.get('type') == 'shop']
        entry['empty_reason'] = result.get('empty_reason')
        entry['empty_kind'] = result.get('empty_kind')
        if route is not None:
            entry['backtrack_ratio'] = route.get('backtrack_ratio')
            entry['backtrack_penalty'] = route.get('backtrack_penalty')
        if spec.get('expected_empty'):
            if route is not None:
                failures.append('预期空路线，但生成了路线')
        elif route is None:
            failures.append(f'预期路线，但为空：{result.get("empty_reason")}')
        if route is not None:
            route_problems = audit_route(data, query, route)
            if route_problems:
                violations.extend(route_problems)
            shop_stops = [s for s in route['stops'] if s.get('type') == 'shop']
            if 'min_shop_stops' in assertions and len(shop_stops) < int(assertions['min_shop_stops']):
                failures.append(f'店铺停靠数 {len(shop_stops)} < {assertions["min_shop_stops"]}')
            if 'max_shop_stops' in assertions and len(shop_stops) > int(assertions['max_shop_stops']):
                failures.append(f'店铺停靠数 {len(shop_stops)} > {assertions["max_shop_stops"]}')
            if 'max_cost' in assertions and route['estimated_cost'] > float(assertions['max_cost']) + EPS:
                failures.append(f'路线总价 {route["estimated_cost"]} > {assertions["max_cost"]}')
            if 'max_minutes' in assertions and route['total_minutes'] > int(assertions['max_minutes']):
                failures.append(f'路线总时长 {route["total_minutes"]} > {assertions["max_minutes"]}')
            if assertions.get('require_explanations'):
                explanations = route.get('explanations') or []
                if len(explanations) < 5:
                    failures.append(f'路线字段级解释不足：{len(explanations)} 条')
                if not any('起终点' in text for text in explanations):
                    failures.append('路线解释缺少起终点说明')
                if not any('折返' in text for text in explanations):
                    failures.append('路线解释缺少折返惩罚说明')
                if route.get('backtrack_ratio') is None or route.get('backtrack_penalty') is None:
                    failures.append('路线缺少折返惩罚字段')
    else:
        result = recommend(data, query, max_walk_m=spec.get('max_walk_m'))
        items = result.get('items') or []
        entry['returned_ids'] = [i['shop']['id'] for i in items]
        entry['empty_reason'] = result.get('empty_reason')
        if spec.get('expected_empty') and items:
            failures.append(f'预期空结果，但返回 {len(items)} 家')
        if not spec.get('expected_empty') and not items:
            failures.append('预期有结果，但返回空')
        for item in items:
            problems = audit_recommendation(data, query, item)
            if problems:
                violations.append({'shop_id': item['shop']['id'], 'problems': problems})
            text = ' '.join(item.get('reasons') or [])
            price = item['shop'].get('avg_price')
            checks = [
                str(item.get('walk_minutes')) in text,
                f'{price:g}' in text,
                item['shop']['signature_dishes'][0] in text,
                str(len(item.get('evidence_ids') or [])) in text,
                item.get('arrival_at', '')[11:16] in text,
                '非导航' in text,
            ]
            explanation_checks += len(checks)
            explanation_passed += sum(1 for ok in checks if ok)
        top5 = entry['returned_ids'][:5]
        for sid in assertions.get('must_include', []):
            if sid not in top5:
                failures.append(f'必须进入前5但未出现：{sid}')
        for sid in assertions.get('must_exclude', []):
            if sid in entry['returned_ids']:
                failures.append(f'不得出现但返回了：{sid}')

        eligible_relevant = [sid for sid, label in label_map.items()
                             if label['eligible'] and label['relevance'] >= 2]
        gains = []
        for sid in top5:
            label = label_map.get(sid)
            gains.append(2 ** label['relevance'] - 1 if label and label['eligible'] else 0)
        ideal = sorted((2 ** label['relevance'] - 1 for label in label_map.values()
                        if label['eligible'] and label['relevance'] > 0), reverse=True)[:5]
        entry['hit_at_5'] = any(sid in eligible_relevant for sid in top5) if eligible_relevant else None
        entry['ndcg_at_5'] = round(dcg(gains) / dcg(ideal), 4) if ideal and dcg(ideal) > 0 else None
        entry['relevant_ids'] = eligible_relevant
        entry['empty_correct'] = (not items) if spec.get('expected_empty') else (bool(items))

    for counter in spec.get('counter_cases', []):
        counter_query = Query.from_params(counter['params'], data)
        counter_result = recommend(data, counter_query, max_walk_m=counter.get('max_walk_m'))
        actual_empty = not counter_result['items']
        if actual_empty != bool(counter.get('expected_empty')):
            failures.append(f'反例失败：{counter.get("note", counter["params"])}')

    entry['hard_violations'] = violations
    entry['assertion_failures'] = failures
    entry['explanation_checks'] = explanation_checks
    entry['explanation_passed'] = explanation_passed
    entry['passed'] = not failures and not violations
    return entry


def evaluate(data: dict, queries: dict, labels: dict) -> dict:
    entries = [score_query(data, spec, labels.get(spec['id'])) for spec in queries['queries']]
    retrieval = [e for e in entries if e['tool'] == 'recommend' and e['hit_at_5'] is not None]
    hits = sum(1 for e in retrieval if e['hit_at_5'])
    ndcg_values = [e['ndcg_at_5'] for e in retrieval if e['ndcg_at_5'] is not None]
    empty_queries = [e for e in entries if e['expected_empty'] and e['tool'] == 'recommend']
    empty_correct = sum(1 for e in empty_queries if e['empty_correct'])
    returned_items = sum(len(e['returned_ids']) for e in entries if e['tool'] == 'recommend')
    violations = sum(len(e['hard_violations']) for e in entries if e['tool'] == 'recommend')
    explanation_checks = sum(e['explanation_checks'] for e in entries)
    explanation_passed = sum(e['explanation_passed'] for e in entries)
    route_entries = [e for e in entries if e['tool'] == 'route']
    route_passed = sum(1 for e in route_entries if not e['assertion_failures'] and not e['hard_violations'])
    route_violations = sum(len(e['hard_violations']) for e in route_entries)
    failures = [{'id': e['id'], 'failures': e['assertion_failures'], 'violations': e['hard_violations']}
                for e in entries if e['assertion_failures'] or e['hard_violations']]
    return {
        'queries': len(entries),
        'types': {kind: sum(1 for e in entries if e['type'] == kind)
                  for kind in sorted({e['type'] for e in entries})},
        'hit_rate_at_5': {
            'value': round(hits / len(retrieval), 4) if retrieval else None,
            'hits': hits,
            'denominator': len(retrieval),
        },
        'ndcg_at_5': {
            'value': round(sum(ndcg_values) / len(ndcg_values), 4) if ndcg_values else None,
            'queries': len(ndcg_values),
        },
        'hard_constraint_violation_rate': {
            'value': round(violations / returned_items, 4) if returned_items else None,
            'violations': violations,
            'returned_items': returned_items,
        },
        'empty_answer_accuracy': {
            'value': round(empty_correct / len(empty_queries), 4) if empty_queries else None,
            'correct': empty_correct,
            'denominator': len(empty_queries),
        },
        'explanation_assertion_rate': {
            'value': round(explanation_passed / explanation_checks, 4) if explanation_checks else None,
            'passed': explanation_passed,
            'checks': explanation_checks,
            'note': '机器可核验断言（步行/价格/招牌/证据条数/到店时刻/非导航），不等同人工解释正确率。',
        },
        'route_pass_rate': {
            'value': round(route_passed / len(route_entries), 4) if route_entries else None,
            'passed': route_passed,
            'denominator': len(route_entries),
        },
        'route_hard_violations': {
            'violations': route_violations,
            'routes': len(route_entries),
        },
        'failed_queries': failures,
        'per_query': entries,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='夜无锡 Golden Query 30 条评测')
    parser.add_argument('--data', type=Path, default=DEFAULT_DATA)
    parser.add_argument('--queries', type=Path, default=DEFAULT_QUERIES)
    parser.add_argument('--labels', type=Path, default=DEFAULT_LABELS)
    parser.add_argument('--out', type=Path, help='把完整指标写入 JSON')
    parser.add_argument('--strict', action='store_true', help='HitRate/NDCG 未达 70%/0.70 时返回非零')
    args = parser.parse_args(argv)

    raw = args.data.read_bytes()
    data = json.loads(raw.decode('utf-8'))
    queries = json.loads(args.queries.read_text(encoding='utf-8'))
    labels = load_labels(args.labels)
    report = evaluate(data, queries, labels)
    report.update({
        'data': {
            'path': str(args.data.relative_to(ROOT) if args.data.is_relative_to(ROOT) else args.data),
            'sha256': hashlib.sha256(raw).hexdigest(),
            'schema_version': data.get('schema_version'),
            'mode': data.get('mode'),
            'shops': len(data.get('shops', [])),
        },
        'query_file': str(args.queries.relative_to(ROOT) if args.queries.is_relative_to(ROOT) else args.queries),
        'label_file': str(args.labels.relative_to(ROOT) if args.labels.is_relative_to(ROOT) else args.labels),
        'label_status': queries.get('label_status'),
        'label_note': queries.get('label_note'),
        'as_of': queries.get('as_of'),
    })

    hit = report['hit_rate_at_5']
    ndcg = report['ndcg_at_5']
    violation = report['hard_constraint_violation_rate']
    empty = report['empty_answer_accuracy']
    route = report['route_pass_rate']
    print(f'数据：{report["data"]["path"]} · schema {report["data"]["schema_version"]} · '
          f'{report["data"]["shops"]} 店 · sha256 {report["data"]["sha256"][:12]}')
    print(f'标签：{report["label_status"]}（未完成双人签字，指标仅作回归基线）')
    print(f'查询：{report["queries"]} 条（' + ' / '.join(
        f'{kind} {count}' for kind, count in report['types'].items()) + '）')
    print(f'HitRate@5：{hit["value"]}（{hit["hits"]}/{hit["denominator"]}）')
    print(f'NDCG@5：{ndcg["value"]}（{ndcg["queries"]} 条有标签查询）')
    print(f'硬约束违反率：{violation["value"]}（{violation["violations"]}/{violation["returned_items"]}）')
    print(f'空态正确率：{empty["value"]}（{empty["correct"]}/{empty["denominator"]}）')
    print(f'路线通过率：{route["value"]}（{route["passed"]}/{route["denominator"]}）')
    print(f'路线硬约束违反：{report["route_hard_violations"]["violations"]}'
          f'（{report["route_hard_violations"]["routes"]} 条路线）')
    print(f'解释断言通过率：{report["explanation_assertion_rate"]["value"]}'
          f'（{report["explanation_assertion_rate"]["passed"]}/{report["explanation_assertion_rate"]["checks"]}）')
    for item in report['failed_queries']:
        print(f'  FAIL {item["id"]}: {item["failures"]} {item["violations"]}')
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(f'已写入 {args.out}')
    if violation['violations'] or report['failed_queries']:
        return 1
    if args.strict and ((hit['value'] is not None and hit['value'] < 0.7)
                        or (ndcg['value'] is not None and ndcg['value'] < 0.7)):
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
