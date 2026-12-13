"""`scripts/coverage_report.py` 的半径口径单测。

调研报告把 P0 验收线定在「800 米内可推荐 ≥15 家/酒店」，这条线必须由可复算的代码给出，
不能用人工估算。这里用已知经纬度差验证半径筛选与预算筛选，不依赖真实数据文件。
"""
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.coverage_report import coverage

# 纬度 0.005° ≈ 555 m，0.01° ≈ 1110 m（31°N 附近，经度差会按 cos 收缩，故只用纬度差）
DATA = {
    'hotels': [{'id': 'H1', 'name': '测试酒店', 'lng': 120.30, 'lat': 31.50}],
    'shops': [
        {'id': 'A1', 'data_level': 'A', 'lng': 120.30, 'lat': 31.505, 'avg_price': 20},
        {'id': 'A2', 'data_level': 'A', 'lng': 120.30, 'lat': 31.5035, 'avg_price': 90},
        {'id': 'A3', 'data_level': 'A', 'lng': 120.30, 'lat': 31.51, 'avg_price': 25},
        {'id': 'B1', 'data_level': 'B', 'lng': 120.30, 'lat': 31.501, 'avg_price': 18},
    ],
}


class CoverageTests(unittest.TestCase):
    def test_radius_filters_and_ignores_b_level(self):
        result = coverage(DATA, radius_m=800, budget=None)
        row = result['rows'][0]
        self.assertEqual(row['a_in_radius'], 2)   # A1 在内，A3 超半径，B1 不计
        self.assertEqual(result['a_shops_total'], 3)

    def test_budget_filter_is_applied_on_top_of_radius(self):
        result = coverage(DATA, radius_m=800, budget=30)
        row = result['rows'][0]
        self.assertEqual(row['a_in_radius'], 2)
        self.assertEqual(row['a_in_radius_affordable'], 1)   # 仅 A1 同时满足 800 m 与 ≤30 元

    def test_target_threshold_counts_hotels(self):
        result = coverage(DATA, radius_m=800, budget=None)
        self.assertEqual(result['hotels_meeting_target'], 0)  # 2 家 < 15 家验收线
        self.assertEqual(result['median'], 2)


if __name__ == '__main__':
    unittest.main()
