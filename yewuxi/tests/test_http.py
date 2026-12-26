import http.client
import json
import tempfile
import threading
import unittest
from http.server import HTTPServer
from pathlib import Path
from urllib.parse import urlencode

from app.assistant import Assistant
from app.server import make_handler
from app.storage import Repository

ROOT = Path(__file__).resolve().parents[1]


class HTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.ready = threading.Event()
        cls.startup_error = None
        def serve():
            try:
                repo = Repository(Path(cls.temp.name) / 'test.sqlite3', ROOT / 'data/demo.json')
                handler = make_handler(repo, Assistant())
                handler.log_message = lambda *args: None
                cls.server = HTTPServer(('127.0.0.1', 0), handler)
                cls.port = cls.server.server_port
                cls.ready.set()
                cls.server.serve_forever(poll_interval=0.05)
                cls.server.server_close()
                repo.close()
            except Exception as exc:
                cls.startup_error = exc
                cls.ready.set()
        cls.thread = threading.Thread(target=serve, daemon=True)
        cls.thread.start()
        if not cls.ready.wait(10):
            raise RuntimeError('HTTP test server startup timed out')
        if cls.startup_error:
            raise cls.startup_error

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.thread.join(5)
        cls.temp.cleanup()

    def request(self, path, method='GET', body=None, headers=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        if isinstance(body, dict):
            body = json.dumps(body).encode()
            headers = {'Content-Type': 'application/json', **(headers or {})}
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        raw = response.read()
        result = json.loads(raw) if response.getheader('Content-Type', '').startswith('application/json') else raw
        status = response.status
        connection.close()
        return status, result

    def test_health(self):
        self.assertEqual(self.request('/api/health'), (200, {'status': 'ok', 'mode': 'demo'}))

    def test_static_files(self):
        for path in ('/', '/app.js', '/styles.css', '/js/dom.js', '/js/api.js', '/js/wheel.js', '/js/welcome.js', '/js/render.js', '/js/dialogs.js', '/favicon.ico'):
            with self.subTest(path=path):
                status, raw = self.request(path)
                self.assertEqual(status, 200)
                self.assertGreater(len(raw), 50)

    def test_bootstrap(self):
        status, data = self.request('/api/bootstrap')
        self.assertEqual(status, 200)
        self.assertEqual(len(data['areas']), 5)
        # 地图要完整展示在册店铺，所以 bootstrap 不再过滤 C 级与逻辑合并记录。
        self.assertEqual(sum(data['levels'].values()), len(data['shops']))
        self.assertTrue(all(s['is_demo'] for s in data['shops']))

    def test_recommendation_timezone_encoding(self):
        status, data = self.request('/api/recommendations?' + urlencode({'at': '2026-11-23T22:30:00+08:00'}))
        self.assertEqual(status, 200)
        self.assertGreaterEqual(data['total'], 3)

    def test_bad_query(self):
        self.assertEqual(self.request('/api/recommendations?budget=nan')[0], 400)
        self.assertEqual(self.request('/api/recommendations?budget=20&budget=50')[0], 400)

    def test_shop_and_graph(self):
        self.assertEqual(self.request('/api/shops/S01')[0], 200)
        status, graph = self.request('/api/graph?shop_id=S01')
        self.assertEqual(status, 200)
        self.assertGreater(len(graph['edges']), 0)
        self.assertIn('S01', {n['id'] for n in graph['nodes']})

    def test_hotel(self):
        status, card = self.request('/api/hotels/H01')
        self.assertEqual(status, 200)
        self.assertEqual(len(card['nearby']), 3)
        self.assertIsNone(card['hotel']['booking_url'])

    def test_content_cards(self):
        status, data = self.request('/api/content-cards')
        self.assertEqual(status, 200)
        self.assertEqual(data['count'], 30)
        self.assertEqual(data['by_type'], {'老店故事': 12, '夜食路线': 6, '短视频脚本': 6, '用户投稿': 6})
        self.assertTrue(all(card['sources'] and card['review_status'] for card in data['cards']))

    def test_routes(self):
        status, data = self.request('/api/routes')
        self.assertEqual(status, 200)
        self.assertIsNotNone(data['route'])

    def test_missing(self):
        for path in ('/api/shops/404', '/api/hotels/404', '/api/graph?shop_id=404', '/api/nope', '/../data/demo.json'):
            self.assertEqual(self.request(path)[0], 404)

    def test_correction(self):
        status, data = self.request('/api/corrections', 'POST', {'shop_id': 'S01', 'field': 'hours', 'message': '演示营业时间需要复核'})
        self.assertEqual(status, 201)
        self.assertEqual(data['status'], 'pending')
        get_status, listed = self.request('/api/corrections?shop_id=S01&limit=10')
        self.assertEqual(get_status, 200)
        self.assertTrue(any(item['id'] == data['id'] and item['status'] == 'pending' for item in listed['items']))
        self.assertEqual(self.request('/api/recommendations')[0], 200)

    def test_trip_rating(self):
        status, data = self.request('/api/ratings', 'POST', {'route_id': 'route-S01', 'stars': 5, 'comment': '路线很顺'})
        self.assertEqual(status, 201)
        self.assertEqual(data['status'], 'recorded')
        self.assertGreaterEqual(data['total'], 1)

    def test_invalid_trip_rating(self):
        for body in ({'route_id': '', 'stars': 5}, {'route_id': 'r', 'stars': 0}, {'route_id': 'r', 'stars': 6},
                     {'route_id': 'r', 'stars': '5'}, {'route_id': 'r', 'stars': 5, 'comment': 'x' * 301},
                     {'route_id': 'r'}):
            with self.subTest(body=body):
                self.assertEqual(self.request('/api/ratings', 'POST', body)[0], 400)

    def test_unavailable_annotated(self):
        status, data = self.request('/api/recommendations?' + urlencode({'at': '2026-11-23T03:00:00+08:00'}))
        self.assertEqual(status, 200)
        for item in data['unavailable']:
            self.assertIn(item['status'], ('closed', 'stale'))
            self.assertNotIn(item['shop']['id'], {i['shop']['id'] for i in data['items']})

    def test_origin_params(self):
        status, data = self.request('/api/recommendations?' + urlencode({
            'origin_lng': '120.31', 'origin_lat': '31.56', 'origin_name': '我的位置'}))
        self.assertEqual(status, 200)
        self.assertEqual(self.request('/api/recommendations?' + urlencode({'origin_lng': '120.31'}))[0], 400)
        self.assertEqual(self.request('/api/recommendations?' + urlencode({'origin_lng': '999', 'origin_lat': '31.56'}))[0], 400)

    def test_invalid_correction(self):
        for body in ({'shop_id': 'S01', 'field': 'hours', 'message': '短'},
                     {'shop_id': '404', 'field': 'hours', 'message': '这是一条无效记录'},
                     {'shop_id': 'S01', 'field': 'price', 'message': ['not string']}):
            self.assertEqual(self.request('/api/corrections', 'POST', body)[0], 400)
        self.assertEqual(self.request('/api/corrections?limit=0')[0], 400)
        self.assertEqual(self.request('/api/corrections?shop_id=404')[0], 404)

    def test_malformed_json(self):
        self.assertEqual(self.request('/api/corrections', 'POST', b'{', {'Content-Type': 'application/json'})[0], 400)

    def test_ask(self):
        status, data = self.request('/api/ask', 'POST', {'text': '22:30 人均40 步行15分钟'})
        self.assertEqual(status, 200)
        self.assertTrue(data['answer'])
        self.assertIn('items', data['result'])
        self.assertEqual(data['intent']['method'], 'rules')
        self.assertFalse(data['llm']['called'])
        self.assertFalse(data['llm']['enabled'])

    def test_ask_validation(self):
        for body in ({}, {'text': ''}, {'text': 'x' * 201}, {'text': ['not string']}):
            self.assertEqual(self.request('/api/ask', 'POST', body)[0], 400)
        status, _ = self.request('/api/ask', 'POST', {'text': 'hello'}, {'Origin': 'http://other.example'})
        self.assertEqual(status, 403)

    def test_ask_accepts_origin(self):
        status, data = self.request('/api/ask', 'POST', {
            'text': '给我推荐几个餐馆', 'origin': {'lng': 120.292, 'lat': 31.566, 'name': '我的位置'}})
        self.assertEqual(status, 200)
        self.assertEqual(data['origin']['status'], 'ok')
        self.assertTrue(data['query']['origin_lng'])
        self.assertEqual(data['intent']['assumed']['hotel_id'], 'origin')

    def test_ask_rejects_unknown_or_malformed_origin(self):
        for body in ({'text': 'x', 'extra': 1}, {'text': 'x', 'origin': 'here'}):
            with self.subTest(body=body):
                self.assertEqual(self.request('/api/ask', 'POST', body)[0], 400)

    def test_ask_rejects_malformed_context(self):
        """上下文类型不对必须回 400：放进去会让指代消解抛 AttributeError，连接直接断掉。"""
        for context in ({'fields': 'abc'}, {'fields': [1]}, {'top_ids': 'abc'}, {'top_ids': [1]}):
            with self.subTest(context=context):
                status, data = self.request('/api/ask', 'POST', {'text': '便宜点', 'context': context})
                self.assertEqual(status, 400)
                self.assertEqual(data['error']['code'], 'INVALID_BODY')

    def test_cross_origin(self):
        status, _ = self.request('/api/corrections', 'POST', {}, {'Origin': 'http://other.example'})
        self.assertEqual(status, 403)

    def test_host_guard(self):
        self.assertEqual(self.request('/api/health', headers={'Host': 'other.example'})[0], 403)


if __name__ == '__main__':
    unittest.main()
