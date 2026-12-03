import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CARDS = ROOT / 'data' / 'content_cards.json'
CANDIDATES = ROOT / 'data' / 'candidates.json'
URL_RE = re.compile(r'^https?://')


class ContentCardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.payload = json.loads(CARDS.read_text(encoding='utf-8'))
        cls.cards = cls.payload['cards']
        cls.data = json.loads(CANDIDATES.read_text(encoding='utf-8'))
        cls.shop_ids = {shop['id'] for shop in cls.data['shops']}
        cls.hotel_ids = {hotel['id'] for hotel in cls.data['hotels']}
        cls.evidence_ids = {item['id'] for item in cls.data['evidence']}

    def test_counts_and_types(self):
        self.assertEqual(self.payload['count'], 30)
        self.assertEqual(len(self.cards), 30)
        self.assertEqual(self.payload['by_type'], {'老店故事': 12, '夜食路线': 6, '短视频脚本': 6, '用户投稿': 6})

    def test_every_card_has_source_and_review_status(self):
        for card in self.cards:
            with self.subTest(card=card['id']):
                self.assertTrue(card['id'])
                self.assertTrue(card['type'])
                self.assertTrue(card['title'])
                self.assertTrue(card['body'])
                self.assertTrue(card['district'])
                self.assertTrue(card['review_status'].startswith('终稿'))
                self.assertIn('复核', card['review_status'])
                self.assertTrue(card['sources'])
                for source in card['sources']:
                    self.assertTrue(source['label'])
                    self.assertTrue(source['url'])
                    self.assertNotIn('xxxx', source['url'].lower())

    def test_sources_are_resolvable(self):
        for card in self.cards:
            for source in card['sources']:
                with self.subTest(card=card['id'], source=source['url']):
                    if URL_RE.match(source['url']):
                        self.assertNotEqual(source['kind'], 'phone')
                        continue
                    path = source['url'].split('#', 1)[0]
                    self.assertTrue((ROOT / path).is_file(), f'缺少内部来源文件 {path}')

    def test_related_ids_exist(self):
        for card in self.cards:
            for shop_id in card['related']['shops']:
                self.assertIn(shop_id, self.shop_ids)
            for hotel_id in card['related']['hotels']:
                self.assertIn(hotel_id, self.hotel_ids)

    def test_story_cards_follow_audited_shops(self):
        stories = [card for card in self.cards if card['type'] == '老店故事']
        self.assertEqual(len(stories), 12)
        by_id = {shop['id']: shop for shop in self.data['shops']}
        for card in stories:
            self.assertTrue(card['title'].startswith('老店故事'))
            self.assertEqual(len(card['related']['shops']), 1)
            self.assertTrue(card['heritage']['claim'])
            self.assertTrue(card['heritage']['strength'])
            for evidence_id in card['heritage']['evidence_ids']:
                self.assertIn(evidence_id, self.evidence_ids)
            shop = by_id[card['related']['shops'][0]]
            self.assertIn(shop['address'], card['body'])
            if shop.get('avg_price') is not None:
                self.assertIn(f"¥{shop['avg_price']:g}", card['body'])
            self.assertIn(shop['hours'][0]['open'], card['body'])
            self.assertIn(card['heritage']['claim'], card['body'])

    def test_route_cards_are_reproducible(self):
        routes = [card for card in self.cards if card['type'] == '夜食路线']
        self.assertEqual(len(routes), 6)
        for card in routes:
            route = card['route']
            stops = route['stops']
            self.assertGreaterEqual(len(stops), 3)
            self.assertEqual(stops[0]['type'], 'hotel')
            self.assertEqual(stops[-1]['type'], 'hotel')
            self.assertEqual(stops[0]['id'], stops[-1]['id'])
            self.assertEqual(stops[0]['id'], card['related']['hotels'][0])
            shop_stops = [stop['id'] for stop in stops if stop['type'] == 'shop']
            self.assertEqual(shop_stops, card['related']['shops'])
            self.assertLessEqual(route['total_minutes'], 120)
            self.assertLessEqual(route['estimated_cost'], 120)
            self.assertIn('非导航', card['body'])

    def test_no_placeholder_or_phone_evidence(self):
        for card in self.cards:
            for source in card['sources']:
                self.assertNotEqual(source['kind'], 'phone')
                self.assertNotIn('占位', source['label'])
            self.assertNotIn('已发布', card['review_status'])


if __name__ == '__main__':
    unittest.main()
