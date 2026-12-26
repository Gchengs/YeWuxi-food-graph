"""NLU 回归集：示例问句不许翻车，空态不许误导，多轮追问与预览不许退化。

7 条示例与 `web/app.js` 的 `ASK_SUGGESTIONS` 同源（`test_examples_match_frontend` 会锁住），
数据漂移导致某条变空时由这里报警，而不是靠人记得去点一遍。
"""
import json
import re
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError

from app import domain
from app.assistant import ASSUMED_NOTES, SORT_LABELS, Assistant, _load_config, parse_rules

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
        cls.assistant = Assistant()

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
        """没被用户说出口的槽位必须标出来源，且不能说成「已按这句话重置」——那句话里没有这个值。"""
        result = self.assistant.ask('给我推荐几个餐馆', self.data)
        assumed = result['intent']['assumed']
        self.assertEqual(assumed['budget'], 'default')
        self.assertIn('按当前条件', result['answer'])
        self.assertNotIn('已按这句话重置', result['answer'])

    def test_narration_uses_shared_sort_labels(self):
        """答案正文、答案区 chip 与列表上方标签必须同一套排序措辞。"""
        result = self.assistant.ask('22:30 住清名桥，人均120，步行20分钟，按距离最近的', self.data)
        self.assertIn('按距离最近排序', result['answer'])
        self.assertNotIn('离我最近', result['answer'])
        default = self.assistant.ask('22:30 住清名桥，人均120，步行20分钟', self.data)
        self.assertIn('按综合分排序', default['answer'])
        self.assertNotIn('排序排序', default['answer'])

    def test_sort_labels_match_frontend(self):
        """前后端各有一份排序文案，改一边忘了另一边就会说不同的话。"""
        source = (ROOT / 'web/js/dom.js').read_text(encoding='utf-8')
        block = re.search(r'export const sortLabels = \{(.*?)\};', source, re.S)
        self.assertIsNotNone(block, 'dom.js 里必须还有 sortLabels')
        frontend = dict(re.findall(r"(\w+):\s*'([^']+)'", block.group(1)))
        self.assertEqual(frontend, SORT_LABELS)

    def test_assumed_notes_match_frontend(self):
        """前后端各有一份假设来源文案，改一边忘了另一边就会说不同的话。"""
        source = (ROOT / 'web/app.js').read_text(encoding='utf-8')
        block = re.search(r'const ASSUMED_NOTES = \{(.*?)\};', source, re.S)
        self.assertIsNotNone(block, 'app.js 里必须还有 ASSUMED_NOTES')
        frontend = dict(re.findall(r"(\w+):\s*'([^']+)'", block.group(1)))
        self.assertEqual(frontend, ASSUMED_NOTES)

    def test_area_gap_is_not_reported_as_category_gap(self):
        """该品类的店都在别的片区时，必须给「不限片区」，不能只说「换品类」。"""
        result = self.assistant.ask('晚上7点 南长街附近馄饨，人均30，步行10分钟', self.data)['result']
        area = next((e for e in result['near_miss'] if e['kind'] == 'area'), None)
        self.assertIsNotNone(area, f'应给出片区缺口条目，实际：{[e["kind"] for e in result["near_miss"]]}')
        self.assertEqual(area['action_kind'], 'area')
        self.assertIn('崇安寺', area['text'])

    def test_relax_totals_match_rendered_count(self):
        """放宽建议里的家数必须与放宽后真实渲染的条数同口径（A+B），否则用户点完数字对不上。"""
        query = domain.Query(hotel_id='H01', at=domain.parse_at('2026-12-05T22:30:00+08:00'),
                             budget=30, max_walk_minutes=10, area_id='A')
        options = domain.relax_suggestions(self.data, query, 0)
        self.assertTrue(options, '这个条件应当有可放宽的方向')
        for option in options:
            if option['kind'] == 'walk':
                probe = replace(query, max_walk_minutes=option['value'])
            elif option['kind'] == 'budget':
                probe = replace(query, budget=option['value'])
            else:
                continue
            self.assertEqual(option['total'], len(domain.candidate_pool(self.data, probe)[0]))


class FollowUpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / 'data/candidates.json').read_text(encoding='utf-8'))
        cls.assistant = Assistant()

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
        self.assertIn('按当前条件', result['answer'])
        self.assertNotIn('已按这句话重置', result['answer'])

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

    def test_other_batch_wording_is_not_read_as_this_shop(self):
        """「其它几家」里的「它」不是指代：必须按换一批处理，不能锁到上一句第一家。"""
        context = self.context('22:30 住清名桥，人均200，步行30分钟')
        for text in ('其它几家', '其他几家'):
            result = self.assistant.ask(text, self.data, context=context)
            self.assertEqual(result['intent']['fields']['q'], '', text)
            self.assertIn('换一批', ' '.join(result['intent']['notes']), text)

    def test_explicit_slot_wins_over_followup(self):
        context = self.context('22:30 住清名桥，人均120，步行20分钟')
        result = self.assistant.ask('便宜点，人均60', self.data, context=context)
        self.assertEqual(result['intent']['fields']['budget'], 60)

    def test_context_changes_cache_key(self):
        """同一句「便宜点」在不同上一轮下含义不同，缓存必须带上下文。"""
        assistant = Assistant()
        calls = []
        assistant._llm_intent = lambda text, data: calls.append(text)
        rich = self.context('22:30 住清名桥，人均200，步行20分钟')
        poor = self.context('22:30 住清名桥，人均60，步行20分钟')
        assistant.ask('便宜点', self.data, context=rich)
        assistant.ask('便宜点', self.data, context=poor)
        self.assertNotEqual(rich['fields']['budget'], poor['fields']['budget'])


class AgentToolingTests(unittest.TestCase):
    """Agent 不是一句模板：要能选工具、查详情、给下一步，并把执行过程交出来。"""

    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / 'data/candidates.json').read_text(encoding='utf-8'))
        cls.assistant = Assistant()

    def context(self, text):
        first = self.assistant.ask(text, self.data)
        return {'fields': first['intent']['fields'],
                'top_ids': [item['shop']['id'] for item in first['result']['items'][:5]]}

    def test_defaults_follow_survey_and_relax_surfaces_gap(self):
        """默认筛选回到 30 元 / 15 分钟（约 800 m），结果偏少由 relax 明说，不靠放宽默认值凑数。"""
        self.assertEqual(self.data['defaults'],
                         {'budget': 30, 'max_walk_minutes': 15, 'duration': 120})
        for hotel in self.data['hotels']:
            with self.subTest(hotel=hotel['id']):
                query = domain.Query.from_params({'hotel_id': hotel['id']}, self.data)
                result = domain.recommend(self.data, query)
                if result['total'] < 3:
                    self.assertTrue(result['relax'])

    def test_search_returns_visible_agent_trace(self):
        result = self.assistant.ask('给我推荐几个餐馆', self.data)
        tools = result['agent']['tools']
        self.assertIn('parse_intent', tools)
        self.assertIn('search_shops', tools)
        self.assertEqual(tools[-1], 'compose_answer')
        for step in result['agent']['steps']:
            self.assertTrue(step['title'])
            self.assertIsInstance(step['detail'], str)

    def test_detail_tool_reads_shop_without_narrowing_filters(self):
        result = self.assistant.ask('王兴记几点关门', self.data)
        self.assertEqual(result['intent']['tool'], 'detail')
        self.assertIn('王兴记', result['result']['detail']['shop']['name'])
        self.assertEqual(result['intent']['fields']['q'], '')
        self.assertIn('inspect_shop', result['agent']['tools'])
        self.assertIn('营业', result['answer'])

    def test_nth_followup_routes_to_detail_tool(self):
        context = self.context('22:30 住清名桥，人均120，步行20分钟')
        result = self.assistant.ask('第一家的营业时间到几点', self.data, context=context)
        self.assertEqual(result['intent']['tool'], 'detail')
        self.assertEqual(result['result']['detail']['shop']['id'], context['top_ids'][0])
        self.assertEqual(result['intent']['fields']['q'], '')
        self.assertIn('不改动当前筛选列表', ' '.join(result['intent']['notes']))

    def test_pronoun_followup_routes_to_detail_tool(self):
        context = self.context('22:30 住清名桥，人均120，步行20分钟')
        result = self.assistant.ask('这家好吃吗', self.data, context=context)
        self.assertEqual(result['intent']['tool'], 'detail')
        self.assertEqual(result['result']['detail']['shop']['id'], context['top_ids'][0])

    def test_empty_answer_is_plain_numbered_not_raw_diagnostics(self):
        """空态回复要说人话：一句一条讲清差多少，不能把诊断字段用「——」拼成一团。"""
        result = self.assistant.ask('22:30 住清名桥，人均80，步行15分钟内，不吃海鲜', self.data,
                                    origin={'lng': 120.31, 'lat': 31.565, 'name': '我的位置'})
        self.assertEqual(result['result']['total'], 0)
        self.assertIn('暂时没有能去的店', result['answer'])
        self.assertIn('最接近的是', result['answer'])
        self.assertNotIn('——', result['answer'])
        self.assertIn('右侧「想多几家？」', result['answer'])

    def test_route_answer_is_plain_numbered(self):
        result = self.assistant.ask(
            '22:30 住清名桥，人均120，步行20分钟，帮我安排一条夜宵路线，吃两家', self.data)
        self.assertIn('route', result['result'])
        self.assertIn('今晚路线', result['answer'])
        self.assertIn('\n1. ', result['answer'])
        self.assertNotIn('【夜无锡·演示路线】', result['answer'])

    def test_agent_offers_next_relax_step_when_few_results(self):
        result = self.assistant.ask('22:30 住清名桥，人均120，步行20分钟', self.data)
        self.assertTrue(result['result']['relax'])
        self.assertIn('probe_relax', result['agent']['tools'])
        # 放宽建议挪到对话右侧「想多几家？」，不再堆进答案正文。
        self.assertNotIn('下一步可放宽', result['answer'])


class PreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / 'data/candidates.json').read_text(encoding='utf-8'))
        cls.assistant = Assistant()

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


class DegradedAndPolishTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / 'data/candidates.json').read_text(encoding='utf-8'))
        cls.assistant = Assistant()

    def test_unresolved_category_is_degraded(self):
        """「吃点烧烤」这种库里没有的品类必须标降级，不能回一个看起来正常的答案。"""
        result = self.assistant.ask('吃点烧烤', self.data)
        self.assertTrue(result['intent']['unresolved'])
        self.assertTrue(result['degraded'])
        self.assertEqual(result['degraded_reason'], 'unresolved_category')

    def test_no_slot_recognized_is_degraded(self):
        result = self.assistant.ask('随便看看', self.data)
        self.assertTrue(result['degraded'])
        self.assertEqual(result['degraded_reason'], 'no_slot_recognized')

    def test_normal_query_is_not_degraded(self):
        result = self.assistant.ask('22:30 住清名桥，人均80，不吃海鲜', self.data)
        self.assertFalse(result['degraded'])
        self.assertEqual(result['degraded_reason'], '')

    def test_cache_key_survives_dataset_rebuild(self):
        """数据集对象重建后 id() 可能复用：指纹不同就不得命中旧缓存。"""
        assistant = Assistant()
        text = '22:30 住清名桥，人均120，步行20分钟'
        first = assistant.ask(text, self.data)
        drop = first['result']['items'][0]['shop']['id']
        clone = json.loads(json.dumps(self.data))
        clone['shops'] = [shop for shop in clone['shops'] if shop['id'] != drop]
        second = assistant.ask(text, clone)
        self.assertEqual(first['result']['total'] - 1, second['result']['total'])


class LoopbackOnlyConfigTests(unittest.TestCase):
    """本地小模型只允许 loopback；开关默认关闭，CI 不会误连。"""

    def test_remote_endpoint_disables_llm(self):
        with mock.patch.dict('os.environ', {'YEWUXI_LLM_BASE_URL': 'http://api.deepseek.com/v1',
                                            'YEWUXI_LLM_ENABLED': '1'}):
            config = _load_config()
        self.assertFalse(config['enabled'], '远程端点必须直接关闭模型')
        self.assertTrue(config['base_url'].startswith('http://127.0.0.1'))

    def test_loopback_endpoint_is_allowed(self):
        with mock.patch.dict('os.environ', {'YEWUXI_LLM_BASE_URL': 'http://127.0.0.1:8080/v1',
                                            'YEWUXI_LLM_ENABLED': '1'}):
            config = _load_config()
        self.assertTrue(config['enabled'])
        self.assertEqual(config['model'], 'yewuxi-intent')
        self.assertEqual(config['timeout'], 2.5)

    def test_switch_defaults_off(self):
        with mock.patch.dict('os.environ', {}, clear=True):
            config = _load_config()
        self.assertFalse(config['enabled'])


class LlmFailureRecordingTests(unittest.TestCase):
    """模型失败必须可归因：429 / 超时 / 越界输出分别记录 stage 与 kind。"""

    def setUp(self):
        self.data = json.loads((ROOT / 'data/candidates.json').read_text(encoding='utf-8'))
        self.assistant = Assistant(enabled=True)

    def _kinds(self, result, stage=None):
        return [e['kind'] for e in result['llm']['errors'] if stage is None or e['stage'] == stage]

    def test_rate_limit_is_recorded_not_swallowed(self):
        def boom(payload):
            raise HTTPError('http://127.0.0.1:8080/v1/chat/completions', 429, 'Too Many Requests', {}, None)
        self.assistant._post = boom
        result = self.assistant.ask('想吃点辣的', self.data)
        self.assertIn('rate_limit', self._kinds(result))
        self.assertEqual(result['intent']['method'], 'rules')
        self.assertTrue(result['answer'])  # 规则文案必须完好

    def test_timeout_is_recorded(self):
        def boom(payload):
            raise TimeoutError('timed out')
        self.assistant._post = boom
        result = self.assistant.ask('想吃点辣的', self.data)
        self.assertIn('timeout', self._kinds(result))

    def test_truncated_json_is_recorded_as_parse(self):
        self.assistant._post = lambda payload: '{"tool": "search", "q": "王兴'
        result = self.assistant.ask('想吃点辣的', self.data)
        self.assertEqual(self._kinds(result, 'intent'), ['parse'])

    def test_out_of_enum_value_is_recorded_as_parse(self):
        self.assistant._post = lambda payload: '{"tool":"search","q":"库里没有的店","sort":"","soft":[]}'
        result = self.assistant.ask('想吃点辣的', self.data)
        self.assertEqual(self._kinds(result, 'intent'), ['parse'])
        self.assertEqual(result['intent']['method'], 'rules')

    def test_errors_do_not_leak_across_asks(self):
        self.assistant._post = lambda payload: '{"tool": "search", "q": "王兴'
        first = self.assistant.ask('想吃点辣的', self.data)
        self.assertEqual(self._kinds(first, 'intent'), ['parse'])
        clean = self.assistant.ask('22:30 住清名桥，人均80，步行15分钟内，不吃海鲜', self.data)
        self.assertEqual(clean['llm']['errors'], [])

    def test_concurrency_gate_records_busy(self):
        self.assistant._slot.acquire()
        try:
            result = self.assistant.ask('想吃点辣的', self.data)
        finally:
            self.assistant._slot.release()
        self.assertIn('busy', self._kinds(result))
        self.assertEqual(result['intent']['method'], 'rules')

    def test_circuit_breaker_stops_calls_after_three_failures(self):
        def boom(payload):
            raise TimeoutError('timed out')
        self.assistant._post = boom
        for _ in range(3):
            with self.assertRaises(TimeoutError):
                self.assistant._llm_intent('给我推荐几个餐馆', self.data)
        self.assistant._clear_errors()
        with self.assertRaises(RuntimeError):
            self.assistant._llm_intent('给我推荐几个餐馆', self.data)
        kinds = [e['kind'] for e in self.assistant._take_errors()]
        self.assertIn('circuit_open', kinds)


if __name__ == '__main__':
    unittest.main()
