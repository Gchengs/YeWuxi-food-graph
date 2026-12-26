import copy
import json
import unittest
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

from app.domain import (DEMO_AT, Query, day_hours, eligible, next_service_window, parse_at, plan_route,
                        recommend, relax_suggestions, service_window, unavailable_item, valid_evidence, walk)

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
            # unavailable 与排序结果同为 A+B 口径：这里必须显式传 levels，否则断言会退化成空转。
            self.assertEqual(eligible(self.data, item['shop'], self.query, levels=('A', 'B'))[0], None)
            self.assertIsNotNone(unavailable_item(self.data, item['shop'], self.query, levels=('A', 'B')))
        self.assertEqual(result['unavailable_total'], len(result['unavailable']))

    def test_unavailable_only_lists_matching_conditions(self):
        """不可去列表只收「符合预算/步行等用户条件」的店。"""
        result = recommend(self.data, self.query)
        for item in result['unavailable']:
            self.assertLessEqual(item['shop']['avg_price'], self.query.budget)
            self.assertLessEqual(item['walk_minutes'], self.query.max_walk_minutes)
            self.assertIn(item['shop']['data_level'], ('A', 'B'))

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

    def test_category_options_only_list_categories_with_open_results(self):
        """类别筛选只列当前条件下确实有营业中结果的类别，选任意一项都不会得到 0 家。"""
        result = recommend(self.data, self.query)
        options = result['category_options']
        self.assertTrue(options)
        self.assertEqual(sum(option['total'] for option in options), result['candidates_total'])
        for option in options:
            with self.subTest(category=option['value']):
                filtered = recommend(self.data, replace(self.query, category=option['value']))
                self.assertEqual(filtered['candidates_total'], option['total'])
                self.assertGreater(filtered['candidates_total'], 0)
        # 已选类别时选项仍按「去掉类别后的其他条件」给出，方便切换或回到不限类别。
        picked = recommend(self.data, replace(self.query, category=options[0]['value']))
        self.assertEqual(picked['category_options'], options)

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


class CandidatesUnavailableTests(unittest.TestCase):
    """demo.json 默认查询下 unavailable 为空，上面那组断言今天空转；这里用 candidates.json 真实覆盖。"""

    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / 'data/candidates.json').read_text(encoding='utf-8'))

    def test_unavailable_uses_pool_levels_and_is_not_truncated(self):
        query = Query.from_params({}, self.data)
        result = recommend(self.data, query)
        self.assertTrue(result['unavailable'], 'candidates.json 默认查询应有此刻去不了的店')
        self.assertEqual(result['unavailable_total'], len(result['unavailable']))
        pool_ids = {item['shop']['id'] for item in result['candidates']}
        for item in result['unavailable']:
            with self.subTest(shop=item['shop']['id']):
                self.assertIn(item['status'], ('closed', 'stale'))
                self.assertIn(item['shop']['data_level'], ('A', 'B'))
                self.assertLessEqual(item['shop']['avg_price'], query.budget)
                self.assertLessEqual(item['walk_minutes'], query.max_walk_minutes)
                self.assertIsNone(eligible(self.data, item['shop'], query, levels=('A', 'B'))[0])
                self.assertIsNotNone(unavailable_item(self.data, item['shop'], query, levels=('A', 'B')))
                self.assertNotIn(item['shop']['id'], pool_ids)
        self.assertLessEqual(len(result['unavailable']), result['not_open_total'])

    def test_candidates_are_not_truncated_by_limit(self):
        """方案 A：limit 只作用于 items / 答案叙述，排序结果用独立上限。"""
        query = Query.from_params({'hotel_id': 'H01', 'at': '2026-12-05T22:30:00+08:00',
                                   'budget': '200', 'max_walk_minutes': '20', 'limit': '3'}, self.data)
        result = recommend(self.data, query)
        self.assertEqual(len(result['items']), 3)
        self.assertEqual(len(result['candidates']), result['candidates_total'])
        self.assertGreaterEqual(result['candidates_total'], result['total'])


class NearMissTests(unittest.TestCase):
    """空结果时按单店判定原因，不得复用 empty_reason 的桶统计（最大桶常只是分母噪音）。"""

    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / 'data/candidates.json').read_text(encoding='utf-8'))

    def test_next_service_window_takes_first_fitting_period(self):
        """两段不互相包含时按时间序取第一个能吃满 stay 的窗口，不能取 max(closes)。"""
        shop = {'hours': [{'days': list(range(7)), 'open': '10:00', 'close': '14:00'},
                          {'days': list(range(7)), 'open': '17:00', 'close': '22:00'}]}
        begin, closes = next_service_window(shop, parse_at('2026-12-05T13:50:00+08:00'), 20)
        self.assertEqual(begin, parse_at('2026-12-05T17:00:00+08:00'))
        self.assertEqual(closes, parse_at('2026-12-05T22:00:00+08:00'))
        begin, _ = next_service_window(shop, parse_at('2026-12-05T15:00:00+08:00'), 20)
        self.assertEqual(begin, parse_at('2026-12-05T17:00:00+08:00'))

    def test_day_hours_reports_query_day_not_week_latest(self):
        """「已打烊」必须报查询日当天时段：同一 家店别的日子可能开到更晚，报周内最晚会让人扑空。"""
        shop = next((s for s in self.data['shops'] if s['name'] == '博物馆咖啡'), None)
        if shop is None:
            self.skipTest('数据集里没有博物馆咖啡')
        # 2026-12-04 周五 09:30—19:30；周六/周日 10:00—20:00，取周五验证报的是当天而非周内最晚。
        label, latest = day_hours(shop, parse_at('2026-12-04T22:30:00+08:00'))
        self.assertIn('19:30', label)
        self.assertEqual(latest, parse_at('2026-12-04T19:30:00+08:00'))

    def test_hours_days_use_python_weekday(self):
        """hours.days 必须按周一=0…周日=6 与 date.weekday() 对齐（S-A205 高德原文回归）。"""
        shop = next((s for s in self.data['shops'] if s['id'] == 'S-A205'), None)
        if shop is None:
            self.skipTest('数据集里没有 S-A205')
        # 周一 12:00—19:30；周二至周五 09:30—19:30；周六至周日 10:00—20:00
        self.assertIsNone(service_window(shop, parse_at('2026-12-07T10:30:00+08:00'), 0))
        self.assertIsNotNone(service_window(shop, parse_at('2026-12-08T11:00:00+08:00'), 0))
        self.assertIsNotNone(service_window(shop, parse_at('2026-12-05T19:45:00+08:00'), 0))

    def test_closed_beats_area_bucket(self):
        """崇安寺晚上 7 点馄饨：最大桶是「片区不符」，真瓶颈是停留窗口放不下。"""
        query = Query.from_params({'hotel_id': 'H02', 'area_id': 'B', 'category': '小笼馄饨',
                                   'at': '2026-12-05T19:00:00+08:00'}, self.data)
        result = recommend(self.data, query)
        self.assertEqual(result['items'], [])
        self.assertIn('片区不符', result['empty_reason'])
        closed = next(e for e in result['near_miss'] if e['kind'] == 'closed')
        self.assertEqual(closed['name'], '王兴记（中山路总店）')
        self.assertIn('19:30', closed['text'])
        self.assertEqual(closed['action_kind'], 'at')
        self.assertTrue(closed['action_value'])

    def test_walk_and_budget_are_listed_separately(self):
        query = Query.from_params({'category': '小笼馄饨', 'max_walk_minutes': '5', 'budget': '20'}, self.data)
        result = recommend(self.data, query)
        kinds = {e['kind'] for e in result['near_miss']}
        self.assertIn('walk', kinds)
        self.assertIn('budget', kinds)

    def test_library_gap_lists_b_level_candidates(self):
        query = Query.from_params({'category': '咖啡厅'}, self.data)
        result = recommend(self.data, query)
        first = result['near_miss'][0]
        self.assertEqual(first['kind'], 'library')
        self.assertTrue(first['candidates'])

    def test_relax_walk_budget_needs_only_one_more(self):
        """门槛是「比现在多 1 家」而不是「凑满 3 家」：深夜 + 小半径叠加时也要给下一步。"""
        query = Query.from_params({'max_walk_minutes': '5', 'budget': '20'}, self.data)
        options = relax_suggestions(self.data, query, 0)
        combo = next((o for o in options if o['kind'] == 'walk_budget'), None)
        self.assertIsNotNone(combo, '凑不满 3 家但能多出 1 家时也要给出组合放宽')
        self.assertLess(combo['total'], 3)
        self.assertGreater(combo['total'], 0)


if __name__ == '__main__':
    unittest.main()
