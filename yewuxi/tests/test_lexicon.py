import unittest

from app import lexicon


class CategoryResolutionTests(unittest.TestCase):
    CATEGORIES = ['面食', '小笼馄饨', '甜品店', '火锅店', '小吃', '本帮菜', '卤味本帮菜', '夜宵', '咖啡厅']

    def test_exact_category_name_wins(self):
        self.assertEqual(lexicon.resolve_category('想吃小笼馄饨', self.CATEGORIES)[:2], ('小笼馄饨', ''))

    def test_colloquial_alias_maps_to_real_category(self):
        for text, expected in (('想吃火锅', '火锅店'), ('来份甜品', '甜品店'), ('吃碗面', '面食'),
                               ('想喝咖啡', '咖啡厅')):
            with self.subTest(text=text):
                category, _, unresolved = lexicon.resolve_category(text, self.CATEGORIES)
                self.assertEqual(category, expected)
                self.assertEqual(unresolved, ())

    def test_broad_hint_prefers_shorter_category(self):
        category, _, _ = lexicon.resolve_category('想吃本帮菜', self.CATEGORIES)
        self.assertEqual(category, '本帮菜')

    def test_unknown_saying_is_reported_not_invented(self):
        category, _, unresolved = lexicon.resolve_category('想吃烧烤', self.CATEGORIES)
        self.assertEqual(category, '')
        self.assertEqual(unresolved, ('烧烤',))

    def test_time_pseudo_category_is_never_a_filter(self):
        self.assertEqual(lexicon.resolve_category('凌晨吃夜宵', self.CATEGORIES)[0], '')

    def test_generic_food_sets_no_category(self):
        self.assertTrue(lexicon.is_generic_food('给我推荐几个餐馆'))
        self.assertEqual(lexicon.resolve_category('给我推荐几个餐馆', self.CATEGORIES)[0], '')


class AllergenTests(unittest.TestCase):
    def test_requires_trigger_word(self):
        self.assertEqual(lexicon.resolve_allergens('海鲜很好吃'), ())
        self.assertEqual(lexicon.resolve_allergens('不吃海鲜'), ('seafood',))

    def test_aliases_and_multiple_codes(self):
        self.assertEqual(lexicon.resolve_allergens('不要虾和花生'), ('peanut', 'seafood'))
        self.assertEqual(lexicon.resolve_allergens('对鸡蛋过敏'), ('egg',))


class IntentTests(unittest.TestCase):
    def test_sort_intent(self):
        self.assertEqual(lexicon.detect_sort('附近最近的'), 'distance')
        self.assertEqual(lexicon.detect_sort('最便宜的'), 'price')
        self.assertEqual(lexicon.detect_sort('随便吃点'), '')

    def test_soft_preferences(self):
        self.assertEqual(lexicon.detect_soft('想吃点不辣的'), ('not_spicy',))
        self.assertEqual(lexicon.detect_soft('找个能坐会儿的地方'), ('seating',))

    def test_soft_match_requires_verified_field(self):
        self.assertEqual(lexicon.soft_matches({'spicy': False}, ('not_spicy',)), ['not_spicy'])
        # 字段未核验时绝不能当作已满足。
        self.assertEqual(lexicon.soft_matches({'spicy': None}, ('not_spicy',)), [])
        self.assertEqual(lexicon.soft_matches({}, ('seating',)), [])


if __name__ == '__main__':
    unittest.main()
