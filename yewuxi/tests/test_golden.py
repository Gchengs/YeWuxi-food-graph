"""冻结快照回归：现有 `hotel_id` 查询的 top10 必须逐条稳定。

`docs/待实现-选点半径排名.md` §4 / §6 把"先补 top10 快照、再动 domain.py"列为动工前置。
本文件就是那条前置：任何改写 `Query` / `eligible()` / 排序权重的改动，只要动了默认查询的
结果顺序，这里会先红。快照只在**有意**变更排序策略时人工更新，并在提交信息里写明理由。
"""
import json
import unittest
from pathlib import Path

from app.domain import Query, recommend

ROOT = Path(__file__).resolve().parents[1]
AT = '2026-11-23T22:30:00+08:00'

# 2026-11-30 冻结口径：frozen.json + 默认参数（预算 40 / 步行 15 分钟 / limit 10）
SNAPSHOT = {
    'H01': ['A07', 'A02', 'A05', 'A08', 'A09', 'A01', 'A10', 'A03', 'A04', 'A06'],
    'H02': ['B02', 'B01', 'B09', 'B04', 'B08', 'B05', 'B07', 'B10', 'B06', 'B03'],
}


class GoldenTop10Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / 'data/frozen.json').read_text(encoding='utf-8'))

    def test_top10_unchanged(self):
        for hotel_id, expected in SNAPSHOT.items():
            with self.subTest(hotel=hotel_id):
                query = Query.from_params({'hotel_id': hotel_id, 'at': AT, 'limit': '10'}, self.data)
                result = recommend(self.data, query)
                self.assertEqual([i['shop']['id'] for i in result['items']], expected)

    def test_scores_are_deterministic(self):
        query = Query.from_params({'hotel_id': 'H01', 'at': AT, 'limit': '10'}, self.data)
        self.assertEqual(recommend(self.data, query), recommend(self.data, query))


if __name__ == '__main__':
    unittest.main()
