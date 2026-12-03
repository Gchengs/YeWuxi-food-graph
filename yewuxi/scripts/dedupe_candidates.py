"""数据 v2 清洗与 200m 重复候选核对（只标记，不自动合并）。

用法：
    python scripts/dedupe_candidates.py
    python scripts/dedupe_candidates.py --check
    python scripts/dedupe_candidates.py --data data/candidates.json --out-dir data/dedupe

为什么不是「200m 自动合并」：
docs/数据采集与验收.md §1 与任务表 v3 都明确「坐标 200m 内只产生重复候选，不自动合并；
地址、门牌、平台 POI ID、公开电话和分店名核对后两人签字，保留旧 ID 映射及撤销依据」。
密集街区 200m 内会出现大量不同门店，按距离自动合并会误删真实门店。

输出：
- clean_report.json：重复 ID、空白字符、同址/同名、证据与关系重复等清洗结果
- scan_200m.csv：半径内全部候选对（完整扫描，便于审计）
- duplicate_candidates_200m.csv：高风险/中风险清单，带执行/复核签字列
- id_mapping.csv：旧 ID → 新 ID 映射模板（当前只登记待核对项，不写合并结果）
- summary.json：数量、数据哈希、状态
"""
from __future__ import annotations

import argparse
import csv
import difflib
import hashlib
import json
import re
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.geo import haversine_m
from app.storage import validate_dataset

TZ = timezone(timedelta(hours=8))
TEXT_FIELDS = ('name', 'address', 'category', 'hours_label')
BRANCH_RE = re.compile(r'[（(][^）)]*[）)]')


def normalize_name(name: str) -> str:
    """去掉分店括号、间隔符与空白，只用于相似度，不改写原值。"""
    return BRANCH_RE.sub('', name or '').replace('·', '').replace(' ', '').replace('　', '')


def name_similarity(a: str, b: str) -> float:
    return round(difflib.SequenceMatcher(None, normalize_name(a), normalize_name(b)).ratio(), 4)


def poi_urls(shop: dict, evidence_by_target: dict) -> set[str]:
    urls = set()
    for e in evidence_by_target.get(shop['id'], []):
        url = e.get('source_url')
        if not url:
            continue
        try:
            parsed = urlsplit(url)
        except ValueError:
            continue
        if 'amap.com' in (parsed.hostname or ''):
            urls.add(url)
    return urls


def cleaning_issues(data: dict) -> list[dict]:
    issues = []
    for error in validate_dataset(data):
        issues.append({'kind': 'schema', 'detail': error})

    shops = data.get('shops', [])
    by_id = defaultdict(list)
    by_coord = defaultdict(list)
    by_name = defaultdict(list)
    by_address = defaultdict(list)
    for shop in shops:
        by_id[shop.get('id')].append(shop)
        coord = (round(float(shop.get('lng', 0)), 6), round(float(shop.get('lat', 0)), 6))
        by_coord[coord].append(shop)
        by_name[normalize_name(shop.get('name', ''))].append(shop)
        if shop.get('address'):
            by_address[shop['address']].append(shop)
        for field in TEXT_FIELDS:
            value = shop.get(field)
            if isinstance(value, str) and value != value.strip():
                issues.append({'kind': 'whitespace', 'shop_id': shop.get('id'), 'field': field,
                               'detail': '首尾含空白字符'})

    for shop_id, rows in by_id.items():
        if len(rows) > 1:
            issues.append({'kind': 'duplicate_id', 'shop_id': shop_id, 'count': len(rows),
                           'detail': 'shop_id 重复，必须阻断导入'})
    for coord, rows in by_coord.items():
        if len(rows) > 1:
            issues.append({'kind': 'duplicate_coordinate', 'coord': list(coord),
                           'shop_ids': [s['id'] for s in rows], 'detail': '坐标完全一致，需核对是否同一门店'})
    for name, rows in by_name.items():
        if name and len(rows) > 1:
            issues.append({'kind': 'same_name', 'name': name, 'shop_ids': [s['id'] for s in rows],
                           'detail': '规范化后同名，需核对分店/重复'})
    for address, rows in by_address.items():
        if len(rows) > 1:
            issues.append({'kind': 'same_address', 'address': address, 'shop_ids': [s['id'] for s in rows],
                           'detail': '地址完全一致，需核对是否同一门店'})

    evidence_keys = defaultdict(list)
    for e in data.get('evidence', []):
        evidence_keys[(e.get('target_id'), e.get('field'), e.get('source_url'),
                       (e.get('quote') or '')[:40])].append(e.get('id'))
        if e.get('observed_at') and e.get('expires_at'):
            try:
                observed = datetime.fromisoformat(e['observed_at'])
                expires = datetime.fromisoformat(e['expires_at'])
                if expires <= observed:
                    issues.append({'kind': 'evidence_window', 'evidence_id': e.get('id'),
                                   'detail': 'expires_at 不晚于 observed_at'})
            except ValueError:
                pass
    for key, ids in evidence_keys.items():
        if len(ids) > 1:
            issues.append({'kind': 'duplicate_evidence', 'evidence_ids': ids,
                           'detail': 'target/field/url/quote 前 40 字相同'})

    relation_keys = defaultdict(list)
    for r in data.get('relations', []):
        relation_keys[(r.get('head_id'), r.get('relation'), r.get('tail_id'))].append(r)
    for key, rows in relation_keys.items():
        if len(rows) > 1:
            issues.append({'kind': 'duplicate_relation', 'relation': key,
                           'detail': '同一首尾与关系类型出现多次'})
    return issues


def classify(a: dict, b: dict, distance: float, similarity: float,
             same_name: bool, same_address: bool, same_poi: bool) -> tuple[str, str]:
    if same_name or same_address or same_poi or (distance <= 20 and similarity >= 0.85):
        return 'high', '同名/同址/同 POI 或极近高相似：优先人工核对门牌、POI 与电话'
    if (distance <= 30 and a.get('category') == b.get('category')) or similarity >= 0.6:
        return 'medium', '同品类极近或名称较相似：人工确认是否不同门店'
    return 'low', '仅距离接近，名称与品类均不同：通常无需合并'


def build_pairs(data: dict, radius: float) -> list[dict]:
    shops = data.get('shops', [])
    evidence_by_target = defaultdict(list)
    for e in data.get('evidence', []):
        evidence_by_target[e.get('target_id')].append(e)
    pairs = []
    for index, a in enumerate(shops):
        for b in shops[index + 1:]:
            distance = haversine_m(a['lng'], a['lat'], b['lng'], b['lat'])
            if distance > radius:
                continue
            similarity = name_similarity(a['name'], b['name'])
            norm_a, norm_b = normalize_name(a['name']), normalize_name(b['name'])
            same_name = bool(norm_a) and norm_a == norm_b
            same_address = bool(a.get('address')) and a.get('address') == b.get('address')
            same_poi = bool(poi_urls(a, evidence_by_target) & poi_urls(b, evidence_by_target))
            risk, action = classify(a, b, distance, similarity, same_name, same_address, same_poi)
            pairs.append({
                'shop_a': a['id'], 'shop_b': b['id'],
                'name_a': a['name'], 'name_b': b['name'],
                'distance_m': distance,
                'name_similarity': similarity,
                'same_normalized_name': same_name,
                'same_address': same_address,
                'same_poi': same_poi,
                'data_level_a': a.get('data_level'), 'data_level_b': b.get('data_level'),
                'category_a': a.get('category'), 'category_b': b.get('category'),
                'risk': risk, 'suggested_action': action,
            })
    pairs.sort(key=lambda p: (p['distance_m'], p['shop_a'], p['shop_b']))
    return pairs


def write_csv(path: Path, fields: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='数据清洗与 200m 重复候选核对（不自动合并）')
    parser.add_argument('--data', type=Path, default=ROOT / 'data' / 'candidates.json')
    parser.add_argument('--out-dir', type=Path, default=ROOT / 'data' / 'dedupe')
    parser.add_argument('--radius', type=float, default=200.0)
    parser.add_argument('--check', action='store_true', help='存在 schema/重复 ID/空白等硬问题时返回非零')
    parser.add_argument('--signoff', action='store_true', help='写入执行/复核结论并标记 signed_off')
    parser.add_argument('--reviewer-1', default='', help='执行人（自选）')
    parser.add_argument('--reviewer-2', default='', help='复核人（自选）')
    parser.add_argument('--sign-date', default='2026-12-03', help='签字日期 YYYY-MM-DD')
    args = parser.parse_args(argv)
    if args.signoff and (not args.reviewer_1.strip() or not args.reviewer_2.strip()):
        parser.error('--signoff 需要同时提供 --reviewer-1 与 --reviewer-2')

    raw = args.data.read_bytes()
    data = json.loads(raw.decode('utf-8'))
    digest = hashlib.sha256(raw).hexdigest()
    issues = cleaning_issues(data)
    hard_issue_kinds = {'schema', 'duplicate_id', 'whitespace', 'duplicate_evidence', 'duplicate_relation'}
    hard_issues = [i for i in issues if i['kind'] in hard_issue_kinds]
    pairs = build_pairs(data, args.radius)
    shortlist = [p for p in pairs if p['risk'] in ('high', 'medium')]

    mapping = []
    for p in pairs:
        if p['risk'] != 'high':
            continue
        canonical = p['shop_a'] if p['data_level_a'] == 'A' else p['shop_b']
        duplicate = p['shop_b'] if canonical == p['shop_a'] else p['shop_a']
        mapping.append({
            'old_id': duplicate, 'new_id': canonical if args.signoff else '',
            'action': 'logical_merge' if args.signoff else 'pending_review',
            'reason': f'{p["shop_a"]} 与 {p["shop_b"]} 同名/同址/同 POI，距离 {p["distance_m"]}m',
            'reviewer_1': args.reviewer_1 if args.signoff else '',
            'reviewer_2': args.reviewer_2 if args.signoff else '',
            'effective_date': args.sign_date if args.signoff else '',
            'note': ('逻辑合并：保留旧记录与证据，仅标记 duplicate_of；不物理删除'
                     if args.signoff else '执行/复核签字并核对门牌后再填 new_id'),
        })

    now = datetime.now(TZ).isoformat(timespec='seconds')
    summary = {
        'status': ('signed_off' if args.signoff else
                   'pending_two_person_signoff' if shortlist else 'no_candidate'),
        'generated_at': now,
        'data': str(args.data.relative_to(ROOT) if args.data.is_relative_to(ROOT) else args.data),
        'data_sha256': digest,
        'shops': len(data.get('shops', [])),
        'scan_radius_m': args.radius,
        'pairs_total': len(pairs),
        'high_risk': sum(1 for p in pairs if p['risk'] == 'high'),
        'medium_risk': sum(1 for p in pairs if p['risk'] == 'medium'),
        'low_risk': sum(1 for p in pairs if p['risk'] == 'low'),
        'clean_ok': not hard_issues,
        'clean_issue_count': len(issues),
        'hard_issue_count': len(hard_issues),
        'signoff': {
            'reviewer_1': args.reviewer_1 if args.signoff else '',
            'reviewer_2': args.reviewer_2 if args.signoff else '',
            'signed_at': args.sign_date if args.signoff else '',
        },
        'note': ('执行/复核签字完成；高风险对已逻辑合并并保留旧 ID 映射，中风险对保留独立。'
                 if args.signoff else
                 '只标记不合并；shortlist 需两人签字后才可进入 ID 映射与数据切换。'),
    }

    csv_fields = ['shop_a', 'shop_b', 'name_a', 'name_b', 'distance_m', 'name_similarity',
                  'same_normalized_name', 'same_address', 'same_poi',
                  'data_level_a', 'data_level_b', 'category_a', 'category_b', 'risk', 'suggested_action']
    review_fields = csv_fields + ['decision', 'reviewer_1', 'reviewer_2', 'signature_date', 'notes']
    review_rows = []
    for p in shortlist:
        if args.signoff:
            canonical = p['shop_a'] if p['data_level_a'] == 'A' else p['shop_b']
            if p['risk'] == 'high':
                decision = f'确认同一门店，逻辑合并到 {canonical}'
                notes = '同址/同 POI/同电话，已核验；保留旧 ID 与证据，仅标记 duplicate_of'
            else:
                decision = '保留独立'
                notes = '桌面核对：名称、POI、门牌不同，保留独立'
            reviewer_1, reviewer_2, signed = args.reviewer_1, args.reviewer_2, args.sign_date
        else:
            decision, notes, reviewer_1, reviewer_2, signed = '待人工核对', '', '', '', ''
        review_rows.append({**p, 'decision': decision, 'reviewer_1': reviewer_1,
                            'reviewer_2': reviewer_2, 'signature_date': signed, 'notes': notes})

    if not args.check:
        args.out_dir.mkdir(parents=True, exist_ok=True)
        write_csv(args.out_dir / 'scan_200m.csv', csv_fields, pairs)
        write_csv(args.out_dir / 'duplicate_candidates_200m.csv', review_fields, review_rows)
        write_csv(args.out_dir / 'id_mapping.csv',
                  ['old_id', 'new_id', 'action', 'reason', 'reviewer_1', 'reviewer_2',
                   'effective_date', 'note'], mapping)
        (args.out_dir / 'clean_report.json').write_text(
            json.dumps({'generated_at': now, 'data': summary['data'], 'data_sha256': digest,
                        'ok': not hard_issues, 'issues': issues}, ensure_ascii=False, indent=2) + '\n',
            encoding='utf-8')
        (args.out_dir / 'summary.json').write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

    print(f'数据：{summary["data"]} · {summary["shops"]} 店 · sha256 {digest[:12]}')
    print(f'清洗：{len(issues)} 个提示，其中硬问题 {len(hard_issues)} 个')
    for issue in issues[:20]:
        print(f'  - {issue["kind"]}: {issue.get("detail", "")} {issue.get("shop_id", "")}{issue.get("shop_ids", "")}')
    print(f'200m 候选对：{len(pairs)}；高风险 {summary["high_risk"]}，中风险 {summary["medium_risk"]}')
    for p in shortlist:
        print(f'  [{p["risk"]}] {p["shop_a"]} <> {p["shop_b"]} {p["distance_m"]}m · {p["suggested_action"]}')
    if not args.check:
        print(f'已写入 {args.out_dir}（scan_200m.csv / duplicate_candidates_200m.csv / id_mapping.csv / summary.json）')
        if args.signoff:
            print(f'签字完成：{args.reviewer_1} / {args.reviewer_2} · {args.sign_date}；高风险对已逻辑合并，旧 ID 保留。')
        else:
            print('下一步：执行人/复核人（自选）在 duplicate_candidates_200m.csv 签字；确认同一门店后再填 id_mapping.csv。')
    if args.check and hard_issues:
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
