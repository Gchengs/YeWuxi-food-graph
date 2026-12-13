"""按调研口径测算「酒店周边 800 米夜间餐饮覆盖」，把需求结论对回现有数据。

来源口径：`docs/需求调研报告/无锡旅游智能体需求调研-数据分析报告.pdf` 第 9、16 页——
61.9% 只接受 ≤10 分钟步行（约 800 米），P0 验收线是「800 米内可推荐 ≥15 家/酒店」。

用法：
    python scripts/coverage_report.py
    python scripts/coverage_report.py --data data/frozen.json --radius 1000 --budget 30

只读，不写任何文件；距离统一走 `app/geo.haversine_m()`，与推荐模块同一口径（直线距离，非导航）。
注意：`data/candidates.json` 的营业时间是 `hours_label` 文本快照，无法可靠解析 22:00 后的营业状态，
本脚本不做"此刻还开着"的判断，只统计地理与价格覆盖。
"""
from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path

import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.geo import haversine_m  # noqa: E402

TARGET_STORES = 15      # 报告 P0 验收线：800 米内 ≥15 家
DEFAULT_RADIUS = 800    # 报告建议默认推荐半径
DEFAULT_BUDGET = 30     # 报告主流价格带上限（16–30 元）


def coverage(data: dict, radius_m: float = DEFAULT_RADIUS, budget: float | None = DEFAULT_BUDGET) -> dict:
    """返回逐酒店覆盖明细与汇总。只统计 `data_level == 'A'` 的可推荐店铺。"""
    shops = [s for s in data.get('shops', []) if s.get('data_level') == 'A']
    rows = []
    for hotel in data.get('hotels', []):
        near = [s for s in shops
                if haversine_m(hotel['lng'], hotel['lat'], s['lng'], s['lat']) <= radius_m]
        affordable = [s for s in near if isinstance(s.get('avg_price'), (int, float))
                      and s['avg_price'] <= budget] if budget is not None else near
        rows.append({
            'hotel_id': hotel['id'],
            'hotel': hotel.get('name', ''),
            'a_in_radius': len(near),
            'a_in_radius_affordable': len(affordable),
        })
    counts = [r['a_in_radius'] for r in rows] or [0]
    return {
        'radius_m': radius_m,
        'budget': budget,
        'a_shops_total': len(shops),
        'hotels_total': len(rows),
        'min': min(counts),
        'median': statistics.median(counts),
        'max': max(counts),
        'hotels_meeting_target': sum(1 for c in counts if c >= TARGET_STORES),
        'rows': rows,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='酒店周边夜间餐饮覆盖测算（只读）')
    parser.add_argument('--data', type=Path, default=ROOT / 'data' / 'candidates.json')
    parser.add_argument('--radius', type=float, default=DEFAULT_RADIUS)
    parser.add_argument('--budget', type=float, default=DEFAULT_BUDGET)
    args = parser.parse_args(argv)

    data = json.loads(args.data.read_text(encoding='utf-8'))
    result = coverage(data, args.radius, args.budget)

    print(f"数据：{args.data}")
    print(f"半径：{result['radius_m']:.0f} m｜预算上限：{result['budget']} 元｜A 级店：{result['a_shops_total']}")
    print(f"{'酒店':<10}{'A 级':>6}{'含预算':>8}")
    for row in result['rows']:
        print(f"{row['hotel_id']:<10}{row['a_in_radius']:>6}{row['a_in_radius_affordable']:>8}  {row['hotel']}")
    print(f"合计：{result['hotels_total']} 家酒店，A 级覆盖 min={result['min']} "
          f"median={result['median']} max={result['max']}，"
          f"达到 ≥{TARGET_STORES} 家的有 {result['hotels_meeting_target']}/{result['hotels_total']}")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
