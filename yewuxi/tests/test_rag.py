import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.assistant import Assistant
from app.domain import Query, recommend
from app.rag import RagIndex, build_chunks, cosine

ROOT = Path(__file__).resolve().parents[1]


class ChunkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / 'data/frozen.json').read_text(encoding='utf-8'))

    def test_builds_shop_dish_and_evidence_chunks(self):
        chunks = build_chunks(self.data)
        types = {chunk['type'] for chunk in chunks}
        self.assertEqual(types, {'shop', 'dish', 'evidence'})
        self.assertTrue(all(chunk['text'].strip() for chunk in chunks))
        self.assertTrue(all(chunk['chunk_id'] for chunk in chunks))
        evidence = next(chunk for chunk in chunks if chunk['type'] == 'evidence')
        self.assertTrue(evidence['evidence_id'].startswith('EV'))
        self.assertIn(evidence['shop_id'], {shop['id'] for shop in self.data['shops']})

    def test_cosine(self):
        self.assertAlmostEqual(cosine([1, 0], [1, 0]), 1.0)
        self.assertAlmostEqual(cosine([1, 0], [0, 1]), 0.0)
        self.assertEqual(cosine([], []), 0.0)


class RagIndexTests(unittest.TestCase):
    def make_index(self, rows):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        index = Path(temp.name) / 'index.jsonl'
        meta = Path(temp.name) / 'index.meta.json'
        with index.open('w', encoding='utf-8') as handle:
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False) + '\n')
        meta.write_text(json.dumps({'model': 'bge-m3', 'dim': 2}), encoding='utf-8')
        return RagIndex(index, meta, config={'api_key': 'test'})

    def test_groups_by_shop_and_applies_threshold(self):
        index = self.make_index([
            {'chunk_id': 'shop:S1', 'type': 'shop', 'shop_id': 'S1', 'text': 'a', 'vector': [1.0, 0.0]},
            {'chunk_id': 'evidence:E1', 'type': 'evidence', 'shop_id': 'S1', 'evidence_id': 'E1',
             'text': 'b', 'vector': [0.9, 0.1]},
            {'chunk_id': 'shop:S2', 'type': 'shop', 'shop_id': 'S2', 'text': 'c', 'vector': [0.0, 1.0]},
        ])
        hits = index.search('query', embedder=lambda texts, config=None: [[1.0, 0.0]])
        self.assertEqual([hit['shop_id'] for hit in hits], ['S1'])
        self.assertEqual(hits[0]['chunk_id'], 'shop:S1')

    def test_embedding_failure_cools_down(self):
        index = self.make_index([
            {'chunk_id': 'shop:S1', 'type': 'shop', 'shop_id': 'S1', 'text': 'a', 'vector': [1.0, 0.0]},
        ])
        calls = []

        def fail(texts, config=None):
            calls.append(1)
            raise RuntimeError('offline')
        self.assertIsNone(index.search('query', embedder=fail))
        self.assertIsNone(index.search('query', embedder=fail))
        self.assertEqual(len(calls), 1)

    def test_missing_index_is_unavailable(self):
        index = RagIndex(Path('no-such-index.jsonl'), Path('no-such-meta.json'), config={'api_key': ''})
        self.assertFalse(index.available)
        self.assertEqual(index.search('query'), [])


class CandidateFilterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / 'data/frozen.json').read_text(encoding='utf-8'))

    def test_candidate_ids_filter_recommendations(self):
        query = Query.from_params({}, self.data)
        all_items = recommend(self.data, query)
        self.assertTrue(all_items['items'])
        keep = all_items['items'][0]['shop']['id']
        filtered = recommend(self.data, query, candidate_ids={keep})
        self.assertTrue(filtered['items'])
        self.assertEqual({item['shop']['id'] for item in filtered['items']}, {keep})
        empty = recommend(self.data, query, candidate_ids=set())
        self.assertEqual(empty['items'], [])


class AssistantRetrievalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / 'data/frozen.json').read_text(encoding='utf-8'))

    def test_semantic_query_adds_retrieval_and_citations(self):
        class FakeIndex:
            available = True
            calls = 0
            def search(self, text, k=20):
                FakeIndex.calls += 1
                return [
                    {'chunk_id': 'shop:A01', 'type': 'shop', 'shop_id': 'A01',
                     'evidence_id': None, 'score': 0.9, 'text': '老店'},
                    {'chunk_id': 'evidence:EV01', 'type': 'evidence', 'shop_id': 'A01',
                     'evidence_id': 'EV01', 'score': 0.8, 'text': '核验引文'},
                    {'chunk_id': 'shop:A02', 'type': 'shop', 'shop_id': 'A02',
                     'evidence_id': None, 'score': 0.7, 'text': '巷子'},
                    {'chunk_id': 'shop:A03', 'type': 'shop', 'shop_id': 'A03',
                     'evidence_id': None, 'score': 0.6, 'text': '夜宵'},
                ]

        with mock.patch('app.rag.get_rag_index', return_value=FakeIndex()):
            result = Assistant().ask('想吃点有本地人感觉的', self.data)
        self.assertEqual(result['retrieval']['chunks'], 4)
        # 语义引用不再写进答案正文（客户看不懂）；召回结果仍保留在 retrieval 里供高亮与核对。
        self.assertIn('EV01', [citation['evidence_id'] for citation in result['retrieval']['citations']])
        self.assertNotIn('[EV01]', result['answer'])
        items = result['result']['items']
        self.assertTrue(items)
        # 语义召回只做标注，不再充当硬过滤：满足硬约束的店一个都不能少。
        for item in items:
            self.assertIn('semantic_hit', item)
            if item['shop']['id'] in {'A01', 'A02', 'A03'}:
                self.assertTrue(item['semantic_hit'])
                self.assertIn('semantic_score', item)
            else:
                self.assertFalse(item['semantic_hit'])

    def test_structured_query_does_not_call_rag(self):
        class FakeIndex:
            available = True
            calls = 0
            def search(self, text, k=20):
                FakeIndex.calls += 1
                return []

        with mock.patch('app.rag.get_rag_index', return_value=FakeIndex()):
            result = Assistant().ask('22:30 人均30 步行10分钟', self.data)
        self.assertIsNone(result['retrieval'])
        self.assertEqual(FakeIndex.calls, 0)


if __name__ == '__main__':
    unittest.main()
