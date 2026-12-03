import json
import unittest
from pathlib import Path

from app.assistant import Assistant, _safe_polish, _sanitize_llm, narrate, parse_rules
from app.domain import Query, recommend

ROOT = Path(__file__).resolve().parents[1]


class RuleParsingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / 'data/frozen.json').read_text(encoding='utf-8'))

    def test_extracts_constraints(self):
        rule = parse_rules('22:30 住清名桥，人均30，步行10分钟内，带孩子，不吃海鲜，想吃馄饨', self.data)
        fields = rule['fields']
        self.assertEqual(fields['hotel_id'], 'H01')
        self.assertEqual(fields['budget'], 30)
        self.assertEqual(fields['max_walk_minutes'], 10)
        self.assertTrue(fields['family'])
        self.assertEqual(fields['avoid'], ('seafood',))
        self.assertEqual(fields['category'], '馄饨')
        self.assertEqual((fields['at'].hour, fields['at'].minute), (22, 30))
        self.assertEqual(fields['tool'], 'recommend')
        self.assertGreaterEqual(rule['covered'], 6)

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
                                'family': True, 'budget': 30}, self.data, '想吃点清淡的夜宵')
        self.assertNotIn('q', fields)
        self.assertNotIn('category', fields)
        self.assertNotIn('avoid', fields)
        self.assertNotIn('family', fields)
        self.assertEqual(fields['budget'], 30)
        kept = _sanitize_llm({'avoid': ['seafood'], 'family': True, 'q': '馄饨'},
                             self.data, '不吃海鲜，带孩子，想吃馄饨')
        self.assertEqual(kept['avoid'], ('seafood',))
        self.assertTrue(kept['family'])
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


if __name__ == '__main__':
    unittest.main()
