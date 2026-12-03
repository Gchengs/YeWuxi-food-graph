"""Golden Query 回归：30 条查询、三类各 10 条、硬约束 0 违反。

标签是规则化种子（未双人签字），这里只锁定软件回归基线，不代表真实推荐效果。
数据或标签有意变更时更新 `data/golden/` 并在提交信息写明理由。
"""
import importlib.util
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

spec = importlib.util.spec_from_file_location('eval_golden', ROOT / 'scripts' / 'eval_golden.py')
eval_golden = importlib.util.module_from_spec(spec)
spec.loader.exec_module(eval_golden)


class GoldenQueryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / 'data/candidates.json').read_text(encoding='utf-8'))
        cls.queries = json.loads((ROOT / 'data/golden/queries.json').read_text(encoding='utf-8'))
        cls.labels = eval_golden.load_labels(ROOT / 'data/golden/labels.csv')
        cls.report = eval_golden.evaluate(cls.data, cls.queries, cls.labels)

    def test_thirty_queries_balanced(self):
        self.assertEqual(self.report['queries'], 30)
        self.assertEqual(self.report['types'], {'常规': 10, '边界': 10, '对抗': 10})

    def test_labels_reference_existing_shops(self):
        shop_ids = {s['id'] for s in self.data['shops']}
        query_ids = {q['id'] for q in self.queries['queries']}
        self.assertTrue(set(self.labels) <= query_ids)
        for qid, rows in self.labels.items():
            with self.subTest(query=qid):
                self.assertTrue(set(rows) <= shop_ids)
        for spec in self.queries['queries']:
            if spec['tool'] == 'recommend' and not spec.get('expected_empty'):
                with self.subTest(query=spec['id']):
                    self.assertTrue(self.labels.get(spec['id']), '有结果的查询必须有相关性标签')

    def test_no_hard_constraint_violation(self):
        metric = self.report['hard_constraint_violation_rate']
        self.assertEqual(metric['violations'], 0, self.report['failed_queries'])

    def test_empty_and_route_behaviour(self):
        self.assertEqual(self.report['empty_answer_accuracy']['correct'],
                         self.report['empty_answer_accuracy']['denominator'])
        self.assertEqual(self.report['route_pass_rate']['passed'], self.report['route_pass_rate']['denominator'])

    def test_hit_rate_regression_floor(self):
        self.assertGreaterEqual(self.report['hit_rate_at_5']['value'], 0.7)
        self.assertGreaterEqual(self.report['ndcg_at_5']['value'], 0.7)


if __name__ == '__main__':
    unittest.main()
