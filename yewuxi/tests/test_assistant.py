import json
import unittest
from datetime import timedelta
from pathlib import Path

from app.assistant import Assistant, _safe_polish, _sanitize_llm, narrate, parse_rules, resolve_origin
from app.domain import Query, parse_at, recommend

ROOT = Path(__file__).resolve().parents[1]


class RuleParsingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / 'data/frozen.json').read_text(encoding='utf-8'))

    def test_extracts_constraints(self):
        rule = parse_rules('22:30 住清名桥，人均30，步行10分钟内，不吃海鲜，想吃馄饨', self.data)
        fields = rule['fields']
        self.assertEqual(fields['hotel_id'], 'H01')
        self.assertEqual(fields['budget'], 30)
        self.assertEqual(fields['max_walk_minutes'], 10)
        self.assertEqual(fields['avoid'], ('seafood',))
        self.assertEqual(fields['category'], '馄饨')
        self.assertEqual((fields['at'].hour, fields['at'].minute), (22, 30))
        self.assertEqual(fields['tool'], 'recommend')
        self.assertGreaterEqual(rule['covered'], 5)

    def test_route_and_duration(self):
        fields = parse_rules('帮我安排一小时夜宵路线，住崇安寺，人均50', self.data)['fields']
        self.assertEqual(fields['tool'], 'route')
        self.assertEqual(fields['duration'], 60)
        self.assertEqual(fields['hotel_id'], 'H02')

    def test_late_night_rollover(self):
        fields = parse_rules('凌晨1点吃夜宵', self.data)['fields']
        self.assertEqual(fields['at'].hour, 1)
        self.assertEqual(fields['at'].day, 24)

    def test_unknown_alias_keeps_default(self):
        fields = parse_rules('随便看看', self.data)['fields']
        self.assertEqual(fields['hotel_id'], self.data['hotels'][0]['id'])


class OpenQueryParsingTests(unittest.TestCase):
    """无前置引导的口语句：数字、时间、类别、排序、软偏好都要能解析出来。"""

    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / 'data/demo.json').read_text(encoding='utf-8'))

    def test_chinese_numerals(self):
        fields = parse_rules('人均三十，走路十分钟', self.data)['fields']
        self.assertEqual(fields['budget'], 30)
        self.assertEqual(fields['max_walk_minutes'], 10)

    def test_colloquial_category_and_count(self):
        rule = parse_rules('给我推荐几个甜品', self.data)
        self.assertEqual(rule['fields']['category'], '甜品')
        self.assertEqual(rule['fields']['limit'], 3)

    def test_relative_and_day_offset_time(self):
        base = parse_at(self.data['demo_at'])
        self.assertEqual(parse_rules('半小时后', self.data)['fields']['at'], base + timedelta(minutes=30))
        tomorrow = parse_rules('明天晚上8点', self.data)['fields']['at']
        self.assertEqual((tomorrow.day, tomorrow.hour), (base.day + 1, 20))

    def test_unmapped_saying_is_reported(self):
        rule = parse_rules('想吃烧烤', self.data)
        self.assertEqual(rule['fields']['category'], '')
        self.assertEqual(rule['unresolved'], ('烧烤',))
        self.assertEqual(rule['covered'], 0)

    def test_sort_and_soft_preferences(self):
        rule = parse_rules('附近最近的，能坐下', self.data)
        self.assertEqual(rule['fields']['sort'], 'distance')
        self.assertEqual(rule['fields']['soft'], ('seating',))

    def test_given_tracks_only_explicit_slots(self):
        rule = parse_rules('人均30', self.data)
        self.assertEqual(rule['given'], {'budget'})
        self.assertNotIn('max_walk_minutes', rule['given'])


class AssistantTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / 'data/demo.json').read_text(encoding='utf-8'))

    def test_rules_first_without_llm(self):
        result = Assistant(api_key='').ask('22:30 人均40 步行15分钟', self.data)
        self.assertEqual(result['intent']['method'], 'rules')
        self.assertFalse(result['llm']['called'])
        self.assertIn('items', result['result'])
        self.assertIn(result['result']['items'][0]['shop']['name'], result['answer'])

    def test_llm_failure_degrades_to_rules(self):
        assistant = Assistant(api_key='test-key', base_url='http://127.0.0.1:9/v1', timeout=0.2)

        def boom(text, data):
            raise RuntimeError('offline')
        assistant._llm_intent = boom
        result = assistant.ask('帮我推荐点吃的', self.data)
        self.assertEqual(result['intent']['method'], 'rules')
        self.assertFalse(result['llm']['called'])
        self.assertIn('items', result['result'])

    def test_cache_skips_second_llm_call(self):
        assistant = Assistant(api_key='test-key')
        calls = []

        def fake(text, data):
            calls.append(text)
            return None
        assistant._llm_intent = fake
        assistant.ask('帮我推荐点吃的', self.data)
        assistant.ask('帮我推荐点吃的', self.data)
        self.assertEqual(len(calls), 1)

    def test_daily_budget_blocks_llm(self):
        assistant = Assistant(api_key='test-key', daily_tokens=0)
        calls = []

        def fake(text, data):
            calls.append(text)
            return None
        assistant._llm_intent = fake
        result = assistant.ask('帮我推荐点吃的', self.data)
        self.assertEqual(calls, [])
        self.assertFalse(result['llm']['called'])
        self.assertTrue(result['degraded'])

    def test_llm_intent_is_whitelisted(self):
        assistant = Assistant(api_key='test-key')
        assistant._chat = lambda messages, max_tokens, json_mode=False: json.dumps(
            {'hotel_id': 'H02', 'budget': 25, 'max_walk_minutes': 10, 'at': '22:30',
             'category': '馄饨', 'tool': 'route', 'duration': 90, 'limit': 50,
             'unknown': 'dropped'}, ensure_ascii=False)
        result = assistant.ask('第一次来无锡，想吃点好的', self.data)
        self.assertEqual(result['intent']['method'], 'llm')
        fields = result['intent']['fields']
        self.assertEqual(fields['hotel_id'], 'H02')
        self.assertEqual(fields['budget'], 25)
        self.assertEqual(fields['duration'], 90)
        self.assertEqual(fields['limit'], 10)
        self.assertEqual(result['intent']['tool'], 'route')

    def test_llm_sanitizer_drops_vague_or_unsupported_fields(self):
        fields = _sanitize_llm({'q': '清淡', 'category': '夜宵', 'avoid': ['seafood'],
                                'budget': 30}, self.data, '想吃点清淡的夜宵')
        self.assertNotIn('q', fields)
        self.assertNotIn('category', fields)
        self.assertNotIn('avoid', fields)
        self.assertEqual(fields['budget'], 30)
        kept = _sanitize_llm({'avoid': ['seafood'], 'q': '馄饨'},
                             self.data, '不吃海鲜，想吃馄饨')
        self.assertEqual(kept['avoid'], ('seafood',))
        self.assertEqual(kept['q'], '馄饨')

    def test_route_intent_uses_route_tool(self):
        result = Assistant(api_key='').ask('帮我安排一小时夜宵路线', self.data)
        self.assertEqual(result['intent']['tool'], 'route')
        self.assertIn('route', result['result'])

    def test_polish_guard(self):
        self.assertTrue(_safe_polish('人均 40 元，步行 15 分钟', '人均 40 元，步行 15 分钟'))
        self.assertFalse(_safe_polish('人均 45 元', '人均 40 元'))

    def test_narration_uses_fields(self):
        query = Query.from_params({}, self.data)
        result = recommend(self.data, query)
        text = narrate(result, query, {})
        self.assertIn(result['items'][0]['shop']['name'], text)
        self.assertNotIn('None', text)

    def test_narration_localizes_allergen_codes(self):
        query = Query.from_params({'avoid': 'seafood'}, self.data)
        result = {'items': [{'shop': {'name': '测试店', 'avg_price': 20, 'signature_dishes': ['馄饨']},
                             'walk_minutes': 5, 'closes_at': '2026-11-23T23:00:00+08:00', 'score': 80}],
                  'total': 1}
        text = narrate(result, query, {})
        self.assertIn('海鲜', text)
        self.assertNotIn('seafood', text)

    def test_narration_marks_system_assumptions(self):
        query = Query.from_params({}, self.data)
        result = recommend(self.data, query)
        text = narrate(result, query, {}, {'budget': 'default', 'max_walk_minutes': 'default', 'at': 'snapshot'})
        self.assertIn('系统假设', text)
        self.assertIn('数据快照基准时刻', text)


class OpenQueryAskTests(unittest.TestCase):
    """无上下文查询：自动定位、越界降级、假设披露、召回不做硬过滤。"""

    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / 'data/demo.json').read_text(encoding='utf-8'))
        cls.hotel = cls.data['hotels'][0]

    def test_open_query_without_origin_discloses_anchor(self):
        result = Assistant(api_key='').ask('给我推荐几个餐馆', self.data)
        self.assertIsNone(result['origin'])
        self.assertEqual(result['intent']['assumed']['hotel_id'], 'default')
        self.assertTrue(any('步行起点' in note for note in result['intent']['notes']))
        self.assertIn('系统假设', result['answer'])

    def test_origin_becomes_anchor_and_infers_budget(self):
        origin = {'lng': self.hotel['lng'] + 0.001, 'lat': self.hotel['lat'] + 0.001, 'name': '我的位置'}
        result = Assistant(api_key='').ask('给我推荐几个餐馆', self.data, origin=origin)
        self.assertEqual(result['origin']['status'], 'ok')
        self.assertEqual(result['intent']['assumed']['hotel_id'], 'origin')
        self.assertEqual(result['intent']['assumed']['budget'], 'origin')
        self.assertTrue(result['query']['origin_lng'])
        self.assertTrue(all(item['anchored_on_origin'] for item in result['result']['items']))

    def test_out_of_range_origin_degrades_instead_of_failing(self):
        origin = {'lng': 118.78, 'lat': 32.06, 'name': '南京'}
        result = Assistant(api_key='').ask('给我推荐几个餐馆', self.data, origin=origin)
        self.assertEqual(result['origin']['status'], 'out_of_range')
        self.assertIn('片区中心', result['origin']['name'])
        self.assertTrue(any('覆盖区' in note for note in result['intent']['notes']))
        self.assertTrue(result['answer'])

    def test_invalid_origin_is_ignored(self):
        for origin in ({'lng': 'x', 'lat': 1}, {'lng': True, 'lat': 1}, 'origin', {'lng': 120.3}):
            with self.subTest(origin=origin):
                result = Assistant(api_key='').ask('给我推荐几个餐馆', self.data, origin=origin)
                self.assertIsNone(result['origin'])

    def test_sort_intent_changes_order(self):
        result = Assistant(api_key='').ask('附近最近的', self.data)
        self.assertEqual(result['intent']['fields']['sort'], 'distance')
        walks = [item['walk_minutes'] for item in result['result']['items']]
        self.assertEqual(walks, sorted(walks))

    def test_unresolved_saying_calls_llm_even_when_partially_covered(self):
        assistant = Assistant(api_key='test-key')
        calls = []

        def fake(text, data):
            calls.append(text)
            return {'category': '馄饨'}
        assistant._llm_intent = fake
        # 过去「22:30 想吃烧烤」因为时间被识别就永不调用模型，类别直接丢失。
        result = assistant.ask('22:30 想吃烧烤', self.data)
        self.assertEqual(calls, ['22:30 想吃烧烤'])
        self.assertEqual(result['intent']['method'], 'llm')
        self.assertEqual(result['intent']['fields']['category'], '馄饨')

    def test_llm_never_overrides_explicit_slot(self):
        assistant = Assistant(api_key='test-key')
        assistant._llm_intent = lambda text, data: {'budget': 999, 'category': '馄饨'}
        result = assistant.ask('人均30，想吃烧烤', self.data)
        self.assertEqual(result['intent']['fields']['budget'], 30)
        self.assertEqual(result['intent']['fields']['category'], '馄饨')

    def test_resolve_origin_bounds(self):
        self.assertIsNone(resolve_origin(None, self.data))
        near = resolve_origin({'lng': self.hotel['lng'], 'lat': self.hotel['lat']}, self.data)
        self.assertEqual(near['status'], 'ok')
        far = resolve_origin({'lng': 116.4, 'lat': 39.9}, self.data)
        self.assertEqual(far['status'], 'out_of_range')


if __name__ == '__main__':
    unittest.main()
