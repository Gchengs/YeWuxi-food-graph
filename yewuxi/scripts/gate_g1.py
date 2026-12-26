"""G1「数据可用」闸门指标：可复算 A 级完整率、22 点后营业证据、去重与数据切换状态。

用法：
    python scripts/gate_g1.py
    python scripts/gate_g1.py --data data/candidates.json --out data/golden/g1_metrics.json

口径：
- A 级完整率 = A 级店数 × 14 个核心字段的非空计数 / (A 级店数×14)。空字符串、null 记为缺失；
  `allergens=[]` 与 `heritage_years=0` 是有效值，不算缺失。完整率不等于准确率。
- 22 点后营业证据 = 公示时段跨过 22:00 的 A 级店中，在评审时刻存在新鲜 supports 营业证据的比例。
  同时报告「评审时刻 22:30 可实际服务（含 40 分钟用餐）」的家数，避免把“有证据”误读成“当晚营业”。
- 去重签字 = data/dedupe/summary.json 的 status 是否为 signed_off 且执行/复核人非空。
- 数据切换 = app/server.py 是否仍加载 data/frozen.json（T62）。这是代码代理检查，正式评审需人工确认。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.domain import parse_at, service_window, valid_evidence

TZ = timezone(timedelta(hours=8))
CORE_FIELDS = ('name', 'area_id', 'address', 'lng', 'lat', 'category', 'avg_price', 'hours',
               'signature_dishes', 'stay_minutes', 'seating', 'spicy',
               'allergens', 'heritage_years')


def filled(shop: dict, field: str) -> bool:
    if field not in shop or shop[field] is None:
        return False
    value = shop[field]
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, list):
        return field == 'allergens' or len(value) > 0
    return True


def minutes(value: str) -> int:
    hour, minute = map(int, value.split(':'))
    return hour * 60 + minute


def hours_extend_past_22(shop: dict) -> bool:
    for period in shop.get('hours', []):
        start, close = minutes(period['open']), minutes(period['close'])
        if close <= start:
            close += 1440
        if close > 22 * 60:
            return True
    return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='G1 数据可用闸门指标')
    parser.add_argument('--data', type=Path, default=ROOT / 'data' / 'candidates.json')
    parser.add_argument('--as-of', default='2026-12-03T22:30:00+08:00')
    parser.add_argument('--out', type=Path, default=ROOT / 'data' / 'golden' / 'g1_metrics.json')
    parser.add_argument('--dedupe-summary', type=Path, default=ROOT / 'data' / 'dedupe' / 'summary.json')
    args = parser.parse_args(argv)

    raw = args.data.read_bytes()
    data = json.loads(raw.decode('utf-8'))
    as_of = parse_at(args.as_of)
    digest = hashlib.sha256(raw).hexdigest()
    shops = data.get('shops', [])
    a_shops = [s for s in shops if s.get('data_level') == 'A']

    total_slots = len(a_shops) * len(CORE_FIELDS)
    filled_slots = sum(1 for shop in a_shops for field in CORE_FIELDS if filled(shop, field))
    completeness = filled_slots / total_slots if total_slots else None

    late_shops = [s for s in a_shops if hours_extend_past_22(s)]
    late_evidence = [s for s in late_shops if valid_evidence(data, s, as_of)]
    late_ratio = len(late_evidence) / len(late_shops) if late_shops else None
    all_hours_evidence = [s for s in a_shops if valid_evidence(data, s, as_of)]
    serviceable = [s for s in a_shops if service_window(s, as_of, s.get('stay_minutes', 20))]

    dedupe = {}
    if args.dedupe_summary.exists():
        dedupe = json.loads(args.dedupe_summary.read_text(encoding='utf-8'))
    signoff = dedupe.get('signoff') or {}
    dedupe_signed = (dedupe.get('status') == 'signed_off'
                     and bool(signoff.get('reviewer_1')) and bool(signoff.get('reviewer_2')))

    server_text = (ROOT / 'app' / 'server.py').read_text(encoding='utf-8')
    data_switch_done = 'frozen.json' not in server_text

    inferred_note = ''
    summary_path = ROOT / 'data' / 'a_level' / 'attribute_summary.json'
    if summary_path.exists():
        try:
            summary = json.loads(summary_path.read_text(encoding='utf-8'))
            inferred = summary.get('inferred_cells')
            if inferred is not None:
                inferred_note = f'其中 {inferred} 项四项属性为推定 low（见 data/a_level/attribute_summary.json）。'
        except (ValueError, OSError):
            pass

    criteria = [
        {
            'id': 'G1-1',
            'name': 'A 级完整率 ≥95%',
            'actual': round(completeness, 4) if completeness is not None else None,
            'detail': f'{filled_slots}/{total_slots} 个字段有值（{len(a_shops)} 家 A 级 × {len(CORE_FIELDS)} 字段）',
            'pass': completeness is not None and completeness >= 0.95,
            'caveat': '完整率不等于准确率，需电话/公开页复核后才算 verified；' + (inferred_note or '四项属性含推定 low。'),
        },
        {
            'id': 'G1-2',
            'name': '22 点后营业证据 ≥90%',
            'actual': round(late_ratio, 4) if late_ratio is not None else None,
            'detail': f'{len(late_evidence)}/{len(late_shops)} 家公示时段跨过 22:00 的 A 级店有新鲜 supports 证据',
            'pass': late_ratio is not None and late_ratio >= 0.90,
            'caveat': f'评审时刻 22:30（含 40 分钟用餐）真正可服务的仅 {len(serviceable)} 家；'
                      f'A 级全部 {len(all_hours_evidence)}/{len(a_shops)} 家都有新鲜营业证据，但“有证据”不等于“当晚营业”。',
        },
    ]

    blockers = []
    if not dedupe_signed:
        blockers.append({
            'id': 'T28',
            'detail': f'200m 重复候选清单待执行/复核签字；当前高风险 {dedupe.get("high_risk", "?")} 条、'
                      f'中风险 {dedupe.get("medium_risk", "?")} 条，status={dedupe.get("status", "missing")}。',
        })
    if not data_switch_done:
        blockers.append({
            'id': 'T62',
            'detail': '主推荐/路线仍由 app/server.py 加载 data/frozen.json（40 家演示店）；'
                      '酒店卡画廊虽已读 candidates，但 T62 要求的推荐数据切换未完成，不得开 G1。',
        })

    data_criteria_pass = all(item['pass'] for item in criteria)
    status = 'fail' if not data_criteria_pass else ('blocked' if blockers else 'pass')
    result = {
        'gate': 'G1 数据可用',
        'status': status,
        'data_criteria_pass': data_criteria_pass,
        'reviewed_at': datetime.now(TZ).isoformat(timespec='seconds'),
        'as_of': as_of.isoformat(),
        'data': {
            'path': (args.data.relative_to(ROOT).as_posix() if args.data.is_relative_to(ROOT) else str(args.data)),
            'sha256': digest,
            'schema_version': data.get('schema_version'),
            'mode': data.get('mode'),
            'shops': len(shops),
            'a_shops': len(a_shops),
        },
        'criteria': criteria,
        'blockers': blockers,
        'metrics': {
            'late_hours_a_shops': len(late_shops),
            'late_hours_with_valid_evidence': len(late_evidence),
            'a_with_any_valid_hours_evidence': len(all_hours_evidence),
            'serviceable_at_as_of': [s['id'] for s in serviceable],
        },
        'dedupe': {
            'status': dedupe.get('status'),
            'high_risk': dedupe.get('high_risk'),
            'medium_risk': dedupe.get('medium_risk'),
            'pairs_total': dedupe.get('pairs_total'),
            'signed_off': dedupe_signed,
        },
        'data_switch': {'t62_done': data_switch_done, 'server_loads_frozen': 'frozen.json' in server_text},
        'decision': ('数据指标达标，但 T28 自检/复核与 T62 数据切换未完成，G1 暂不放行；'
                     '不建议现在降级到 20 家 A 级，应先补齐两项过程证据后复评。'
                     if status == 'blocked' else
                     '数据指标未达标，按方案 G1 降级到 20 家 A 级并保留 2 片区。'
                     if status == 'fail' else 'G1 通过。'),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

    print(f'G1 状态：{status}（数据指标 {"通过" if data_criteria_pass else "未通过"}）')
    for item in criteria:
        print(f'  {item["id"]} {item["name"]}：实际 {item["actual"]} · {"PASS" if item["pass"] else "FAIL"} · {item["detail"]}')
    for item in blockers:
        print(f'  BLOCK {item["id"]}：{item["detail"]}')
    print(f'  {result["decision"]}')
    print(f'已写入 {args.out}')
    # 闸门没放行就必须让调用方失败：只看数据指标会把「blocked」当成通过。
    return 0 if status == 'pass' else 1


if __name__ == '__main__':
    raise SystemExit(main())
