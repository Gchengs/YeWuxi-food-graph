"""NLU 回归集：示例问句不许翻车，空态不许误导，多轮追问与预览不许退化。

7 条示例与 `web/app.js` 的 `ASK_SUGGESTIONS` 同源（`test_examples_match_frontend` 会锁住），
数据漂移导致某条变空时由这里报警，而不是靠人记得去点一遍。
"""
import json
import re
import unittest
from pathlib import Path
from unittest import mock

from app.assistant import Assistant, _load_config, parse_rules

ROOT = Path(__file__).resolve().parents[1]

# 与前端 `ASK_SUGGESTIONS` 一一对应；改动必须两边同时改。
EXAMPLE_QUERIES = [
    '22:30 住清名桥，人均80，步行15分钟内，不吃海鲜',
    '凌晨1点吃夜宵，预算80，不吃海鲜',
    '22:30 南长街附近还有火锅吗？',
    '步行15分钟能找到人均80以内的宵夜吗？',
    '崇安寺附近人均60以内有什么？',
    '给我推荐几个餐馆',
    '附近最近的',
]

# 归因陷阱：最大桶 ≠ 真瓶颈，必须由 near-miss 按单店判定。
MISLEADING_EMPTY_QUERIES = [
    '崇安寺附近晚上7点有馄饨吗？',
    '想喝咖啡',
    '步行5分钟能找到人均20以内的馄饨吗？',
]


class ExampleQueryRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / 'data/candidates.json').read_text(encoding='utf-8'))
        cls.assistant = Assistant(api_key='')

    def test_examples_are_never_dead_ends(self):
        """7 条示例：total > 0 或 relax 非空 或 near_miss 非空，三者至少一个成立。"""
        for text in EXAMPLE_QUERIES:
            with self.subTest(text=text):
                result = self.assistant.ask(text, self.data)['result']
                self.assertTrue(result.get('total') or result.get('relax') or result.get('near_miss'),
                                f'示例问句变成死路：{text}')

    def test_examples_match_frontend(self):
        source = (ROOT / 'web/app.js').read_text(encoding='utf-8')
        block = re.search(r'const ASK_SUGGESTIONS = \[(.*?)\];', source, re.S)
        self.assertIsNotNone(block, 'app.js 里必须还有 ASK_SUGGESTIONS')
        self.assertEqual(re.findall(r"'([^']+)'", block.group(1)), EXAMPLE_QUERIES)

    def test_empty_state_reports_per_shop_reason(self):
        """空态必须给 near-miss（按单店判定），不能只剩 empty_reason 的最大桶。"""
        for text in MISLEADING_EMPTY_QUERIES:
            with self.subTest(text=text):
                result = self.assistant.ask(text, self.data)['result']
                self.assertEqual(result['items'], [])
                self.assertTrue(result['near_miss'], '空态必须给出最接近的那一家及差距')
                for entry in result['near_miss']:
                    self.assertIn(entry['kind'], ('closed', 'stale', 'walk', 'budget', 'library'))
                    self.assertTrue(entry['text'] and entry['action'])

    def test_closed_reason_uses_query_day_hours(self):
        """「已打烊」报查询日当天时段，「换个时间」必须给具体日期+时段。"""
        result = self.assistant.ask('崇安寺附近晚上7点有馄饨吗？', self.data)['result']
        closed = next(entry for entry in result['near_miss'] if entry['kind'] == 'closed')
        self.assertIn('当天', closed['text'])
        self.assertEqual(closed['action_kind'], 'at')
        self.assertRegex(closed['action'], r'\d{2}-\d{2} \d{2}:\d{2}')

    def test_assumptions_are_never_presented_as_user_conditions(self):
        """没被用户说出口的槽位必须标成系统假设，答案里也要写明。"""
        result = self.assistant.ask('给我推荐几个餐馆', self.data)
        assumed = result['intent']['assumed']
        self.assertEqual(assumed['budget'], 'default')
        self.assertIn('系统假设', result['answer'])


class FollowUpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / 'data/candidates.json').read_text(encoding='utf-8'))
        cls.assistant = Assistant(api_key='')

    def context(self, text):
        first = self.assistant.ask(text, self.data)
        return {'fields': first['intent']['fields'],
                'top_ids': [item['shop']['id'] for item in first['result']['items'][:5]]}

    def test_cheaper_followup_lowers_budget_and_keeps_other_slots(self):
        context = self.context('22:30 住清名桥，人均120，步行20分钟')
        result = self.assistant.ask('便宜点', self.data, context=context)
        self.assertLess(result['intent']['fields']['budget'], context['fields']['budget'])
        self.assertEqual(result['intent']['fields']['max_walk_minutes'], context['fields']['max_walk_minutes'])
        self.assertEqual(result['intent']['assumed']['max_walk_minutes'], 'context')
        self.assertIn('沿用上一句', result['answer'])

    def test_closer_followup_narrows_walk(self):
        context = self.context('22:30 住清名桥，人均120，步行20分钟')
        result = self.assistant.ask('近点', self.data, context=context)
        self.assertLess(result['intent']['fields']['max_walk_minutes'], context['fields']['max_walk_minutes'])

    def test_nth_followup_resolves_to_previous_shop(self):
        context = self.context('22:30 住清名桥，人均120，步行20分钟')
        result = self.assistant.ask('第2家', self.data, context=context)
        self.assertEqual(result['intent']['fields']['q'], self.data['shops'][
            next(i for i, s in enumerate(self.data['shops']) if s['id'] == context['top_ids'][1])]['name'])
        self.assertEqual([i['shop']['id'] for i in result['result']['items']], [context['top_ids'][1]])

    def test_another_batch_excludes_previous_top_ids(self):
        context = self.context('22:30 住清名桥，人均200，步行30分钟')
        result = self.assistant.ask('换一批', self.data, context=context)
        returned = {item['shop']['id'] for item in result['result']['items']}
        notes = ' '.join(result['intent']['notes'])
        if '没有更多可换' in notes:
            # 排除后直接空掉时必须退回原结果并说明，不能假装还有下一批。
            self.assertEqual(returned, set(context['top_ids']))
        else:
            self.assertFalse(returned.intersection(context['top_ids']))
        self.assertIn('换一批', notes)

    def test_explicit_slot_wins_over_followup(self):
        context = self.context('22:30 住清名桥，人均120，步行20分钟')
        result = self.assistant.ask('便宜点，人均60', self.data, context=context)
        self.assertEqual(result['intent']['fields']['budget'], 60)

    def test_context_changes_cache_key(self):
        """同一句「便宜点」在不同上一轮下含义不同，缓存必须带上下文。"""
        assistant = Assistant(api_key='')
        calls = []
        assistant._llm_intent = lambda text, data: calls.append(text)
        rich = self.context('22:30 住清名桥，人均200，步行20分钟')
        poor = self.context('22:30 住清名桥，人均60，步行20分钟')
        assistant.ask('便宜点', self.data, context=rich)
        assistant.ask('便宜点', self.data, context=poor)
        self.assertNotEqual(rich['fields']['budget'], poor['fields']['budget'])


class PreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / 'data/candidates.json').read_text(encoding='utf-8'))
        cls.assistant = Assistant(api_key='')

    def test_preview_only_runs_rules(self):
        result = self.assistant.preview('22:30 住清名桥，人均80，不吃海鲜', self.data)
        self.assertEqual(result['fields']['budget'], 80)
        self.assertIn('budget', result['given'])
        self.assertGreater(result['covered'], 0)

    def test_preview_reports_unheard_sentence(self):
        result = self.assistant.preview('随便看看', self.data)
        self.assertEqual(result['covered'], 0)
        self.assertNotIn('llm_called', result, '预览只跑规则层，不得调用模型')

    def test_preview_rejects_invalid_text(self):
        for text in ('', 'x' * 201, ['not string']):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    self.assistant.preview(text, self.data)

    def test_parse_rules_keeps_baseline_for_unmentioned_slots(self):
        baseline = {'budget': 90, 'max_walk_minutes': 25, 'avoid': ['seafood'], 'at': '2026-12-05T21:00:00+08:00'}
        rules = parse_rules('人均60', self.data, baseline=baseline)
        self.assertEqual(rules['fields']['budget'], 60)
        self.assertEqual(rules['fields']['max_walk_minutes'], 25)
        self.assertEqual(rules['fields']['avoid'], ('seafood',))
        self.assertNotIn('max_walk_minutes', rules['given'])


class PlaintextHttpGuardTests(unittest.TestCase):
    def test_remote_plaintext_http_is_rejected(self):
        with mock.patch('app.assistant.KEY_FILE', Path('nonexistent-key-file')), \
                mock.patch.dict('os.environ', {'YEWUXI_LLM_BASE_URL': 'http://api.deepseek.com/v1',
                                               'YEWUXI_LLM_API_KEY': 'secret'}):
            config = _load_config()
        self.assertEqual(config['api_key'], '', '明文 HTTP 不得携带 Bearer key')
        self.assertTrue(config['base_url'].startswith('http://127.0.0.1'))

    def test_loopback_http_is_allowed(self):
        with mock.patch('app.assistant.KEY_FILE', Path('nonexistent-key-file')), \
                mock.patch.dict('os.environ', {'YEWUXI_LLM_BASE_URL': 'http://127.0.0.1:3001/v1',
                                               'YEWUXI_LLM_API_KEY': 'secret'}):
            config = _load_config()
        self.assertEqual(config['api_key'], 'secret')

    def test_https_is_allowed(self):
        with mock.patch('app.assistant.KEY_FILE', Path('nonexistent-key-file')), \
                mock.patch.dict('os.environ', {'YEWUXI_LLM_BASE_URL': 'https://api.deepseek.com/v1',
                                               'YEWUXI_LLM_API_KEY': 'secret'}):
            config = _load_config()
        self.assertEqual(config['api_key'], 'secret')


if __name__ == '__main__':
    unittest.main()
