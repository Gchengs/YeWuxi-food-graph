"""已订酒店锚点路线：5 条 Golden Query、起终点、折返惩罚与降级分类。"""
import importlib.util
import json
import unittest
from pathlib import Path

from app.domain import Query, plan_route

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('eval_golden', ROOT / 'scripts' / 'eval_golden.py')
eval_golden = importlib.util.module_from_spec(spec)
spec.loader.exec_module(eval_golden)


class HotelRouteGoldenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / 'data/candidates.json').read_text(encoding='utf-8'))
        cls.queries = json.loads((ROOT / 'data/golden/hotel_routes.json').read_text(encoding='utf-8'))

    def route_for(self, params):
        return plan_route(self.data, Query.from_params(params, self.data))

    def test_five_anchor_routes_pass(self):
        report = eval_golden.evaluate(self.data, self.queries, {})
        self.assertEqual(report['queries'], 5)
        self.assertEqual(report['route_pass_rate']['passed'], 5)
        self.assertEqual(report['route_pass_rate']['denominator'], 5)
        self.assertEqual(report['route_hard_violations']['violations'], 0)
        self.assertEqual(report['failed_queries'], [])

    def test_route_anchors_booked_hotel_and_explains(self):
        for spec in self.queries['queries']:
            with self.subTest(query=spec['id']):
                result = self.route_for(spec['params'])
                route = result['route']
                self.assertIsNotNone(route, result['empty_reason'])
                hotel_id = spec['params']['hotel_id']
                self.assertEqual(route['hotel_id'], hotel_id)
                self.assertEqual(route['stops'][0]['type'], 'hotel')
                self.assertEqual(route['stops'][0]['id'], hotel_id)
                self.assertEqual(route['stops'][-1]['type'], 'hotel')
                self.assertEqual(route['stops'][-1]['id'], hotel_id)
                shop_stops = [stop for stop in route['stops'] if stop['type'] == 'shop']
                self.assertTrue(1 <= len(shop_stops) <= 2)
                self.assertTrue(all(stop.get('closes_at') for stop in shop_stops))
                self.assertLessEqual(route['estimated_cost'], float(spec['params']['budget']))
                self.assertLessEqual(route['total_minutes'], int(spec['params']['duration']))
                self.assertGreaterEqual(route['backtrack_ratio'], 1.0)
                self.assertGreaterEqual(route['backtrack_penalty'], 0.0)
                expected_penalty = round(12 * max(0.0, route['backtrack_ratio'] - 1.0), 2)
                self.assertAlmostEqual(route['backtrack_penalty'], expected_penalty, delta=0.05)
                text = ' '.join(route['explanations'])
                for keyword in ('起终点', '顺序', '步行', '预算', '时长', '返程', '折返'):
                    self.assertIn(keyword, text)
                self.assertGreaterEqual(len(route['explanations']), 5)

    def test_empty_route_classification_and_hints(self):
        cases = [
            ('budget', {'hotel_id': 'H01', 'at': '2026-12-05T22:30:00+08:00',
                        'budget': '20', 'max_walk_minutes': '20', 'duration': '120'}),
            ('duration', {'hotel_id': 'H01', 'at': '2026-12-05T22:30:00+08:00',
                          'budget': '200', 'max_walk_minutes': '20', 'duration': '20'}),
            ('walk', {'hotel_id': 'H01', 'at': '2026-12-05T22:30:00+08:00',
                      'budget': '200', 'max_walk_minutes': '3', 'duration': '120'}),
            ('closing', {'hotel_id': 'H01', 'at': '2026-12-06T04:00:00+08:00',
                         'budget': '200', 'max_walk_minutes': '20', 'duration': '120'}),
            ('evidence', {'hotel_id': 'H01', 'at': '2026-12-12T12:00:00+08:00',
                          'budget': '200', 'max_walk_minutes': '20', 'duration': '120'}),
        ]
        for expected_kind, params in cases:
            with self.subTest(kind=expected_kind):
                result = self.route_for(params)
                self.assertIsNone(result['route'])
                self.assertEqual(result['empty_kind'], expected_kind)
                self.assertTrue(result['empty_reason'])
                self.assertIn(result['empty_kind_label'], result['empty_reason'])
                self.assertGreaterEqual(len(result['empty_hints']), 3)


if __name__ == '__main__':
    unittest.main()
