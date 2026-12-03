"""T28 回归：200m 只标记不合并，同名近距对必须进入高风险清单。"""
import importlib.util
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

spec = importlib.util.spec_from_file_location('dedupe_candidates', ROOT / 'scripts' / 'dedupe_candidates.py')
dedupe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dedupe)


class DedupeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / 'data/candidates.json').read_text(encoding='utf-8'))
        cls.pairs = dedupe.build_pairs(cls.data, 200)

    def test_normalize_branch_suffix(self):
        self.assertEqual(dedupe.normalize_name('清名桥面馆（南长街店）'), '清名桥面馆')
        self.assertEqual(dedupe.normalize_name('清名桥面馆'), '清名桥面馆')

    def test_scan_is_200m_only(self):
        self.assertTrue(all(p['distance_m'] <= 200 for p in self.pairs))

    def test_known_duplicate_pair_is_high_risk(self):
        pair = next(p for p in self.pairs if {p['shop_a'], p['shop_b']} == {'A04', 'S-A162'})
        self.assertEqual(pair['risk'], 'high')
        self.assertTrue(pair['same_normalized_name'])
        self.assertLessEqual(pair['distance_m'], 200)

    def test_no_automatic_merge(self):
        source_ids = [s['id'] for s in self.data['shops']]
        self.assertEqual(len(source_ids), len(set(source_ids)))
        self.assertIn('S-A162', source_ids, '未签字前不得删除或改写旧 shop_id')

    def test_hard_cleaning_issues_are_zero(self):
        issues = dedupe.cleaning_issues(self.data)
        hard = [i for i in issues if i['kind'] in
                {'schema', 'duplicate_id', 'whitespace', 'duplicate_evidence', 'duplicate_relation'}]
        self.assertEqual(hard, [])


if __name__ == '__main__':
    unittest.main()
