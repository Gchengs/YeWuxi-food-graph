"""词表召回层的回归集：复合表达必须召回，忌口不许误判，候选不许编造。

这层的两条红线：
- 忌口是硬过滤，误判（「海鲜面」被当成要避开海鲜）代价远大于漏判；
- `q` 会直接当 JSON Schema 的 enum 给小模型，候选必须是数据集里真实存在的名字。
"""
import json
import unittest
from pathlib import Path

from app import vocab

ROOT = Path(__file__).resolve().parents[1]


class VocabFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = json.loads((ROOT / 'data/candidates.json').read_text(encoding='utf-8'))
        cls.real_names = set()
        for shop in data['shops']:
            cls.real_names.add(shop['name'])
            for dish in shop.get('signature_dishes') or []:
                cls.real_names.add(dish)
        for dish in data.get('dishes') or []:
            cls.real_names.add(dish['name'])
        cls.real_allergens = {'seafood', 'peanut', 'milk', 'egg'}


class NegationTests(VocabFixture):
    def test_negated_allergen_is_recalled(self):
        for text in ('不吃海鲜', '对海鲜过敏', '我不吃带鱼'):
            with self.subTest(text=text):
                cand = vocab.candidates_for_llm(text)
                self.assertEqual(cand['avoid'], ['seafood'], f'{text} 必须识别成海鲜忌口')

    def test_unnegated_allergen_is_never_a_filter(self):
        """「海鲜面」里的海鲜是菜名的一部分，不是忌口；「不要辣的海鲜」否定的是辣。"""
        for text in ('海鲜面', '不要辣的海鲜', '三文鱼饭'):
            with self.subTest(text=text):
                self.assertEqual(vocab.candidates_for_llm(text)['avoid'], [])

    def test_separator_breaks_negation(self):
        """否定词与食材已经分句时不算忌口，否则「不要辣，海鲜很好吃」会被误过滤。"""
        self.assertEqual(vocab.candidates_for_llm('不要辣，海鲜很好吃')['avoid'], [])

    def test_debug_flag_exposes_unnegated_allergens(self):
        hits = [h for h in vocab.match('海鲜面', include_unnegated=True) if h.kind == 'allergen']
        self.assertEqual([h.surface for h in hits], ['海鲜'])
        self.assertFalse(hits[0].negated)

    def test_avoid_codes_is_sorted_and_deduped(self):
        self.assertEqual(vocab.avoid_codes('不吃海鲜，也不要虾'), ['seafood'])
        self.assertEqual(vocab.avoid_codes('海鲜面'), [])


class MatchTests(VocabFixture):
    def test_longest_match_wins(self):
        """「火锅店」命中后不能再重复命中「火锅」，否则会多召回一个不相关的类别。"""
        hits = vocab.match('我想吃火锅店')
        self.assertIn('火锅店', [h.surface for h in hits])
        self.assertNotIn('火锅', [h.surface for h in hits])

    def test_hits_are_sorted_by_weight(self):
        hits = vocab.match('找个老字号')
        self.assertTrue(hits)
        self.assertEqual(hits, sorted(hits, key=lambda h: h.weight))

    def test_empty_text_matches_nothing(self):
        self.assertEqual(vocab.match(''), [])
        self.assertEqual(vocab.candidates_for_llm('')['q'], [])

    def test_recall_groups_by_kind_and_dedupes_targets(self):
        grouped = vocab.recall('王兴记')
        self.assertIn('shop', grouped)
        for kind, hits in grouped.items():
            with self.subTest(kind=kind):
                targets = [h.target for h in hits]
                self.assertEqual(len(targets), len(set(targets)), '同一类型内 target 不许重复')

    def test_walk_and_clock_words_never_become_sort(self):
        """「步行15分钟」是步行上限、「凌晨1点」是时刻：混进排序会把硬约束改成排序偏好。"""
        for text in ('步行15分钟内', '凌晨1点吃夜宵', '溜达十分钟'):
            with self.subTest(text=text):
                self.assertEqual([h for h in vocab.match(text) if h.kind == 'sort'], [])

    def test_preference_words_never_recall_shops_as_q(self):
        """`q` 是搜索词：老字号/辣味这类偏好派生出的店名会把结果收窄到一家店。"""
        self.assertEqual(vocab.candidates_for_llm('老字号')['q'], [])
        self.assertEqual(vocab.candidates_for_llm('想吃点辣的')['q'], ['红汤辣馄饨', '锡帮辣菜'])

    def test_missing_vocab_file_yields_empty_index(self):
        self.assertEqual(vocab._load(ROOT / 'data' / '__no_such_vocab__.json')['index'], {})


class CandidateTests(VocabFixture):
    def test_q_candidates_are_real_names_only(self):
        for text in ('海鲜面', '想吃点辣的', '找个老字号', '附近最近的'):
            with self.subTest(text=text):
                for name in vocab.candidates_for_llm(text)['q']:
                    self.assertIn(name, self.real_names, f'候选 {name} 在数据集里不存在')

    def test_q_respects_top_n(self):
        self.assertLessEqual(len(vocab.candidates_for_llm('想吃点辣的', top_n=2)['q']), 2)

    def test_avoid_is_never_mixed_into_q(self):
        cand = vocab.candidates_for_llm('不吃海鲜')
        self.assertEqual(cand['q'], [])
        self.assertTrue(set(cand['avoid']).issubset(self.real_allergens))

    def test_fixed_enums_come_from_lexicon(self):
        cand = vocab.candidates_for_llm('随便看看')
        self.assertEqual(cand['soft'], list(vocab.ALL_SOFT))
        self.assertEqual(cand['sort'], list(vocab.ALL_SORT))

    def test_sort_only_is_reported_without_q(self):
        cand = vocab.candidates_for_llm('附近最近的')
        self.assertEqual(cand['q'], [])
        self.assertIn('sort', cand['hit_kinds'])


class SchemaTests(VocabFixture):
    def test_schema_enums_are_closed(self):
        schema = vocab.llm_schema('海鲜面')
        self.assertFalse(schema['additionalProperties'])
        self.assertEqual(set(schema['properties']), {'q', 'soft', 'sort'})
        self.assertEqual(schema['properties']['q']['enum'][0], '', '必须允许「什么都不选」')
        for name in schema['properties']['q']['enum'][1:]:
            self.assertIn(name, self.real_names)

    def test_schema_sort_excludes_default_score(self):
        """默认排序是规则层决定的，不该让小模型再选一次「综合分」。"""
        self.assertNotIn('score', vocab.llm_schema('随便看看')['properties']['sort']['enum'])


if __name__ == '__main__':
    unittest.main()
