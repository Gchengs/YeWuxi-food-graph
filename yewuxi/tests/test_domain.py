import copy
import json
import unittest
from datetime import timedelta
from pathlib import Path

from app.domain import (DEMO_AT, Query, eligible, parse_at, plan_route,
                        recommend, service_window, unavailable_item, valid_evidence, walk)

ROOT = Path(__file__).resolve().parents[1]


class DomainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.seed = json.loads((ROOT / 'data/demo.json').read_text(encoding='utf-8'))

    def setUp(self):
        self.data = copy.deepcopy(self.seed)
        self.query = Query.from_params({}, self.data)
        self.shop = next(s for s in self.data['shops'] if s['id'] == 'S01')

    def test_default_results(self):
        result = recommend(self.data, self.query)
        self.assertGreaterEqual(result['total'], 3)
        self.assertTrue(all(i['shop']['data_level'] == 'A' for i in result['items']))

    def test_unavailable_annotated_not_mixed_in(self):
        """打烊或证据过期的店仍要列出并标注状态，但不能混进可去推荐。"""
        result = recommend(self.data, self.query)
        open_ids = {item['shop']['id'] for item in result['items']}
        for item in result['unavailable']:
            self.assertIn(item['status'], ('closed', 'stale'))
            self.assertNotIn(item['shop']['id'], open_ids)
            self.assertEqual(eligible(self.data, item['shop'], self.query)[0], None)
            self.assertIsNotNone(unavailable_item(self.data, item['shop'], self.query))
        self.assertEqual(result['unavailable_total'], len(result['unavailable']))

    def test_unavailable_only_lists_matching_conditions(self):
        """不可去列表只收「符合预算/步行等用户条件」的店。"""
        result = recommend(self.data, self.query)
        for item in result['unavailable']:
            self.assertLessEqual(item['shop']['avg_price'], self.query.budget)
            self.assertLessEqual(item['walk_minutes'], self.query.max_walk_minutes)
            self.assertEqual(item['shop']['data_level'], 'A')

    def test_candidate_pool_ranks_only_open_shops_by_score(self):
        """排序结果只保留营业中的店：打烊与证据过期一律排除，且仍按综合分降序。"""
        result = recommend(self.data, self.query)
        pool = result['candidates']
        self.assertLessEqual(len(pool), result['candidates_total'])
        self.assertGreaterEqual(result['candidates_total'], result['total'])
        scores = [item['score'] for item in pool]
        self.assertEqual(scores, sorted(scores, reverse=True))
        for item in pool:
            self.assertEqual(item['status'], 'open')
            self.assertIsNotNone(eligible(self.data, item['shop'], self.query, levels=('A', 'B'))[0])
            self.assertIsNone(unavailable_item(self.data, item['shop'], self.query, levels=('A', 'B')))
            self.assertLessEqual(item['shop']['avg_price'], self.query.budget)
            self.assertLessEqual(item['walk_minutes'], self.query.max_walk_minutes)
        closed_ids = {item['shop']['id'] for item in result['unavailable']}
        self.assertFalse(closed_ids.intersection({item['shop']['id'] for item in pool}),
                         '打烊或证据过期的店不得出现在排序结果里')
        self.assertGreaterEqual(result['not_open_total'], len(result['unavailable']))

    def test_relax_suggestions_are_recomputable(self):
        """结果过少时给出放宽建议，且建议里的家数必须能按建议条件真实复算出来。"""
        base = {'budget': '15', 'max_walk_minutes': '10'}
        result = recommend(self.data, Query.from_params(base, self.data))
        self.assertLess(result['total'], 3)
        options = result.get('relax') or []
        self.assertTrue(options, '结果过少时应给出放宽建议')
        for option in options:
            with self.subTest(kind=option['kind']):
                self.assertGreater(option['total'], result['total'])
                params = dict(base)
                if option['kind'] == 'walk':
                    params['max_walk_minutes'] = str(option['value'])
                elif option['kind'] == 'budget':
                    params['budget'] = str(option['value'])
                elif option['kind'] == 'walk_budget':
                    params['max_walk_minutes'] = str(option['walk'])
                    params['budget'] = str(option['budget'])
                elif option['kind'] == 'at':
                    params['at'] = option['value']
                elif option['kind'] == 'category':
                    params.pop('category', None)
                elif option['kind'] == 'avoid':
                    params.pop('avoid', None)
                relaxed = recommend(self.data, Query.from_params(params, self.data))
                self.assertEqual(relaxed['total'], option['total'])

    def test_origin_replaces_hotel_anchor(self):
        """定位起点生效后，步行时间与路线锚点都跟着变。"""
        hotel = next(h for h in self.data['hotels'] if h['id'] == self.query.hotel_id)
        far = {'origin_lng': str(hotel['lng'] + 0.02), 'origin_lat': str(hotel['lat'] + 0.02),
               'origin_name': '我的位置'}
        query = Query.from_params(far, self.data)
        self.assertTrue(query.origin(hotel)['name'] == '我的位置')
        result = recommend(self.data, query)
        self.assertEqual(result['total'], 0)  # 起点挪远后全部超出步行上限
        planned = plan_route(self.data, query)['route']
        self.assertTrue(planned is None or planned['anchored_on_origin'])

    def test_origin_requires_both_coordinates(self):
        for params in ({'origin_lng': '120.31'}, {'origin_lat': '31.56'}):
            with self.subTest(params=params):
                with self.assertRaises(ValueError):
                    Query.from_params(params, self.data)

    def test_deterministic(self):
        self.assertEqual(recommend(self.data, self.query), recommend(self.data, self.query))

    def test_each_area_has_results(self):
        for hotel in self.data['hotels']:
            with self.subTest(hotel=hotel['id']):
                q = Query.from_params({'hotel_id': hotel['id']}, self.data)
                self.assertGreaterEqual(recommend(self.data, q)['total'], 3)

    def test_invalid_params(self):
        for params in ({'budget': 'nan'}, {'budget': 'inf'}, {'budget': '0'}, {'limit': '51'},
                       {'at': '2026-11-23T22:30'}, {'at': 'garbage'}, {'price': '9'},
                       {'avoid': 'xyz'}, {'hotel_id': '404'}, {'duration': '121'},
                       {'max_walk_minutes': '0'}, {'extra': 'x'}, {'q': 'x' * 101}):
            with self.subTest(params=params), self.assertRaises(ValueError):
                Query.from_params(params, self.data)

    def test_midnight_previous_weekday(self):
        self.shop['hours'] = [{'days': [0], 'open': '18:00', 'close': '02:00'}]
        self.assertIsNotNone(service_window(self.shop, parse_at('2026-11-24T01:00:00+08:00'), 15))
        self.assertIsNone(service_window(self.shop, parse_at('2026-11-25T01:00:00+08:00'), 15))

    def test_exact_close_and_stay_boundary(self):
        self.shop['hours'] = [{'days': list(range(7)), 'open': '18:00', 'close': '23:00'}]
        self.assertIsNone(service_window(self.shop, parse_at('2026-11-23T23:00:00+08:00'), 0))
        self.assertIsNotNone(service_window(self.shop, parse_at('2026-11-23T22:45:00+08:00'), 15))
        self.assertIsNone(service_window(self.shop, parse_at('2026-11-23T22:46:00+08:00'), 15))

    def test_split_hours(self):
        self.shop['hours'] = [{'days': list(range(7)), 'open': '11:00', 'close': '14:00'},
                              {'days': list(range(7)), 'open': '18:00', 'close': '24:00'}]
        self.assertIsNone(service_window(self.shop, parse_at('2026-11-23T15:00:00+08:00'), 15))
        self.assertIsNotNone(service_window(self.shop, self.query.at, 15))

    def test_overlapping_hours_picks_latest_close(self):
        self.shop['hours'] = [{'days': [0], 'open': '18:00', 'close': '23:00'},
                              {'days': [0], 'open': '21:00', 'close': '02:00'}]
        closes = service_window(self.shop, parse_at('2026-11-23T22:50:00+08:00'), 20)
        self.assertEqual(closes, parse_at('2026-11-24T02:00:00+08:00'))

    def test_utc_equivalent(self):
        q = Query.from_params({'at': '2026-11-23T14:30:00+00:00'}, self.data)
        self.assertEqual(q.at, self.query.at)
        self.assertEqual(recommend(self.data, q), recommend(self.data, self.query))

    def test_future_evidence_excluded(self):
        for e in self.data['evidence']:
            if e['target_id'] == self.shop['id']:
                e['observed_at'] = (self.query.at + timedelta(days=1)).isoformat()
        self.assertIsNone(valid_evidence(self.data, self.shop, self.query.at))

    def test_expired_evidence_excluded(self):
        self.assertIsNone(valid_evidence(self.data, self.shop, self.query.at + timedelta(days=100)))

    def test_only_ugc_excluded(self):
        for e in self.data['evidence']:
            e['source_type'] = 'ugc'
        self.assertIsNone(valid_evidence(self.data, self.shop, self.query.at))

    def test_conflicting_evidence(self):
        e = copy.deepcopy(next(e for e in self.data['evidence'] if e['target_id'] == self.shop['id'] and e['field'] == 'hours'))
        e.update(id='EX-CONFLICT', result='closed')
        self.data['evidence'].append(e)
        self.assertIsNone(valid_evidence(self.data, self.shop, self.query.at))

    def test_evidence_expires_during_meal(self):
        for e in self.data['evidence']:
            if e['target_id'] == self.shop['id']:
                e['expires_at'] = (self.query.at + timedelta(minutes=1)).isoformat()
        self.assertIsNone(eligible(self.data, self.shop, self.query)[0])

    def test_grade_not_heritage(self):
        self.shop['heritage_years'] = 200
        for grade in ('B', 'C'):
            self.shop['data_level'] = grade
            self.assertIsNone(eligible(self.data, self.shop, self.query)[0])

    def test_unknown_allergen_is_not_free(self):
        self.shop['allergens'] = None
        q = Query.from_params({'avoid': 'seafood'}, self.data)
        self.assertIsNone(eligible(self.data, self.shop, q)[0])

    def test_allergen_conflict(self):
        self.shop['allergens'] = ['peanut']
        q = Query.from_params({'avoid': 'peanut'}, self.data)
        self.assertIsNone(eligible(self.data, self.shop, q)[0])

    def test_temporary_closure(self):
        self.shop['temporarily_closed'] = True
        self.assertIsNone(eligible(self.data, self.shop, self.query)[0])

    def test_missing_price(self):
        self.shop['avg_price'] = None
        self.assertIsNone(eligible(self.data, self.shop, self.query)[0])

    def test_cheaper_not_penalized(self):
        self.shop['avg_price'] = 30
        expensive = eligible(self.data, self.shop, self.query)[0]
        self.shop['avg_price'] = 10
        cheap = eligible(self.data, self.shop, self.query)[0]
        self.assertGreater(cheap['score'], expensive['score'])

    def test_arrival_not_departure_check(self):
        self.shop['hours'] = [{'days': list(range(7)), 'open': '18:00', 'close': '22:31'}]
        self.assertIsNone(eligible(self.data, self.shop, self.query)[0])

    def test_explanation_fields(self):
        for item in recommend(self.data, self.query)['items']:
            text = ' '.join(item['reasons'])
            self.assertIn(str(item['walk_minutes']), text)
            self.assertIn(item['shop']['signature_dishes'][0], text)
            self.assertTrue(0 <= item['score'] <= 100)
            self.assertTrue(all(0 <= v <= 1 for v in item['score_breakdown'].values()))

    def test_empty_name_no_fabrication(self):
        q = Query.from_params({'q': '不存在的店XYZ'}, self.data)
        self.assertEqual(recommend(self.data, q)['items'], [])

    def test_empty_far_area(self):
        q = Query.from_params({'area_id': 'A05'}, self.data)
        self.assertEqual(recommend(self.data, q)['items'], [])

    def test_estimated_distance_is_labeled_and_larger(self):
        d, estimated, minutes = walk(self.data['hotels'][0], self.shop)
        self.assertGreaterEqual(estimated, d)
        self.assertGreater(minutes, 0)

    def test_hotel_card_radius(self):
        result = recommend(self.data, self.query, max_walk_m=1000)
        self.assertTrue(all(i['estimated_walk_m'] <= 1000 for i in result['items']))

    def test_route_returns_within_time_and_budget(self):
        route = plan_route(self.data, self.query)['route']
        self.assertIsNotNone(route)
        self.assertEqual(route['stops'][0]['id'], route['stops'][-1]['id'])
        self.assertLessEqual(route['total_minutes'], self.query.duration)
        self.assertLessEqual(route['estimated_cost'], self.query.budget)
        self.assertIn('演示', route['share_text'])
        for stop in route['stops']:
            if stop['type'] == 'shop':
                s = next(s for s in self.data['shops'] if s['id'] == stop['id'])
                self.assertIsNotNone(service_window(s, parse_at(stop['arrival_at']), stop['stay_minutes']))

    def test_route_empty_when_budget_one(self):
        self.assertIsNone(plan_route(self.data, Query.from_params({'budget': '1'}, self.data))['route'])

    def test_route_date_expired(self):
        q = Query.from_params({'at': '2027-05-01T22:30:00+08:00'}, self.data)
        self.assertIsNone(plan_route(self.data, q)['route'])

    def test_no_duplicate_route_shop(self):
        route = plan_route(self.data, self.query)['route']
        ids = [s['id'] for s in route['stops'] if s['type'] == 'shop']
        self.assertEqual(len(ids), len(set(ids)))


if __name__ == '__main__':
    unittest.main()
