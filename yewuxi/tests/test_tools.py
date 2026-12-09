"""Agent 工具集的回归集：枚举必须封闭、候选必须真实、越界输出必须被拒。

这层是「模型决策权」的护栏：模型只能在枚举里挑，挑出界就整次调用作废、回落规则。
所以 schema 的封闭性与 parse_call 的拒绝能力，比模型本身的准确率更重要。
"""
import json
import unittest
from pathlib import Path

from app import tools

ROOT = Path(__file__).resolve().parents[1]


class ToolSchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = json.loads((ROOT / 'data/candidates.json').read_text(encoding='utf-8'))
        cls.real = {shop['name'] for shop in data['shops']}
        for shop in data['shops']:
            cls.real.update(shop.get('signature_dishes') or [])
        cls.real.update(dish['name'] for dish in data.get('dishes') or [])

    def test_schema_is_closed_and_fully_required(self):
        schema = tools.tool_schema('想吃点辣的')
        self.assertFalse(schema['additionalProperties'])
        self.assertEqual(sorted(schema['required']), ['q', 'soft', 'sort', 'tool'])
        self.assertEqual(schema['properties']['tool']['enum'], ['search', 'route', 'detail'])

    def test_q_enum_only_contains_real_names(self):
        for text in ('想吃点辣的', '王兴记', '三凤桥几点关门', '想吃点甜的'):
            with self.subTest(text=text):
                enum = tools.tool_schema(text)['properties']['q']['enum']
                self.assertEqual(enum[0], '', '必须允许「什么都不选」')
                for name in enum[1:]:
                    self.assertIn(name, self.real)

    def test_prompt_stays_short(self):
        """prompt 体积决定 prefill 时间：2C2G 上必须压在几百 token 内。"""
        for text in ('想吃点辣的', '王兴记', '22:30 住清名桥，人均80，步行15分钟内，不吃海鲜'):
            with self.subTest(text=text):
                length = sum(len(message['content']) for message in tools.build_messages(text))
                self.assertLessEqual(length, 400)


class ParseCallTests(unittest.TestCase):
    def test_valid_call_passes(self):
        call = tools.parse_call('{"tool":"detail","q":"王兴记（中山路总店）","sort":"","soft":[]}',
                                '王兴记人均多少')
        self.assertEqual(call, {'tool': 'detail', 'q': '王兴记（中山路总店）', 'sort': '', 'soft': []})

    def test_soft_is_deduped_and_sorted(self):
        call = tools.parse_call('{"tool":"search","q":"","sort":"","soft":["heritage","heritage","seating"]}',
                                '老字号')
        self.assertEqual(call['soft'], ['heritage', 'seating'])

    def test_code_fence_is_tolerated(self):
        call = tools.parse_call('```json\n{"tool":"search","q":"","sort":"price","soft":[]}\n```', '别太贵')
        self.assertEqual(call['sort'], 'price')

    def test_invented_q_is_rejected(self):
        with self.assertRaises(ValueError):
            tools.parse_call('{"tool":"search","q":"编出来的招牌菜","sort":"","soft":[]}', '想吃点辣的')

    def test_unknown_enums_are_rejected(self):
        for content in ('{"tool":"ask_back","q":"","sort":"","soft":[]}',
                        '{"tool":"search","q":"","sort":"score","soft":[]}',
                        '{"tool":"search","q":"","sort":"","soft":["spicy"]}',
                        '{"tool":"search","q":"","sort":"","soft":"seating"}'):
            with self.subTest(content=content):
                with self.assertRaises(ValueError):
                    tools.parse_call(content, '随便看看')

    def test_broken_json_is_rejected(self):
        for content in ('', '好的', '{"tool":"search"', '[1,2]'):
            with self.subTest(content=content):
                with self.assertRaises(ValueError):
                    tools.parse_call(content, '随便看看')


if __name__ == '__main__':
    unittest.main()
