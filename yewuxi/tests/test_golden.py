"""主应用 top10 冻结快照：`candidates.json` + 数据集默认参数。

T62 把主推荐从 `frozen.json` 切到 `candidates.json` 后，这里重新基线。
任何改写 `Query` / `eligible()` / 排序权重的改动，只要动了默认查询的结果顺序，
本文件会先红。快照只在**有意**变更排序策略或数据版本时人工更新，并在提交信息里写明理由。
"""
import json
import unittest
from pathlib import Path

from app.domain import Query, recommend

ROOT = Path(__file__).resolve().parents[1]
AT = '2026-12-05T22:30:00+08:00'

# 2026-12-05 data-v4 重基线：candidates.json（100 店 / A34-B63-C3）+ 预算 120 / 步行 20 分钟 / limit 10
# 变更：数据按口碑阶梯重新定级（promote_level.py，9 家升 A、9 家降级、1 家降 C），
# 证据 observed_at 刷新到 2026-12-05；默认查询的入选集合因此变化，属有意变更。
SNAPSHOT = {
    'H01': ['S-A156', 'S-A119', 'S-A148', 'S-A149', 'S-A218'],
    'H02': ['S-B109', 'S-B206', 'S-B107'],
}


class GoldenTop10Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / 'data/candidates.json').read_text(encoding='utf-8'))

    def test_top10_unchanged(self):
        for hotel_id, expected in SNAPSHOT.items():
            with self.subTest(hotel=hotel_id):
                query = Query.from_params(
                    {'hotel_id': hotel_id, 'at': AT, 'budget': '120', 'max_walk_minutes': '20', 'limit': '10'},
                    self.data)
                result = recommend(self.data, query)
                self.assertEqual([i['shop']['id'] for i in result['items']], expected)

    def test_scores_are_deterministic(self):
        query = Query.from_params(
            {'hotel_id': 'H01', 'at': AT, 'budget': '120', 'max_walk_minutes': '20', 'limit': '10'},
            self.data)
        self.assertEqual(recommend(self.data, query), recommend(self.data, query))


if __name__ == '__main__':
    unittest.main()
