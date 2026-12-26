"""Local-demo HTTP server. Run: python -m app.server --port 8000."""
import argparse
import json
import re
import sqlite3
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .assistant import Assistant
from .domain import ALLERGENS, DEMO_AT, DISCLAIMER, POLICY, Query, plan_route, recommend
from .hotel_cards import content_cards
from .schema import SCHEMA_VERSION
from .storage import Repository

ROOT = Path(__file__).resolve().parent.parent
JS_MODULE_RE = re.compile(r'^/js/([a-z0-9_-]+\.js)$')
FAVICON_SVG = (
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40">'
    b'<rect width="40" height="40" rx="8" fill="#f4efe6"/>'
    b'<path fill="#a63d1e" d="M19.37 4.51A11.5 11.5 0 1 0 29.57 20.54A9.5 9.5 0 0 1 19.37 4.51Z"/>'
    b'<path fill="none" stroke="#1c2421" stroke-width="1.8" stroke-linecap="round"'
    b' d="M8 29.5c2-1.6 4-1.6 6 0s4 1.6 6 0 4-1.6 6 0"/>'
    b'<path fill="none" stroke="#1c2421" stroke-width="1.8" stroke-linecap="round"'
    b' d="M11 35c2-1.5 4-1.5 6 0s4 1.5 6 0 4-1.5 6 0"/>'
    b'</svg>'
)


def make_handler(repository, assistant=None):
    assistant = assistant or Assistant()

    class Handler(BaseHTTPRequestHandler):
        server_version = 'YeWuxiDemo/1.0'

        def send_bytes(self, status, body, content_type):
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: https://*.is.autonavi.com; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def json_response(self, status, value):
            self.send_bytes(status, json.dumps(value, ensure_ascii=False, allow_nan=False).encode('utf-8'), 'application/json; charset=utf-8')

        def error(self, status, code, message):
            self.json_response(status, {'error': {'code': code, 'message': message}})

        def valid_host(self):
            # Do not expose the local write endpoint via DNS rebinding or cross-origin requests.
            host = self.headers.get('Host', '')
            allowed = {f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}'}
            return host in allowed

        def do_GET(self):
            if not self.valid_host():
                self.error(403, 'HOST_DENIED', '请通过 localhost 或 127.0.0.1 访问')
                return
            url = urlsplit(self.path)
            if not url.path.startswith('/api/'):
                if url.path == '/favicon.ico':
                    self.send_bytes(200, FAVICON_SVG, 'image/svg+xml; charset=utf-8')
                    return
                files = {
                    '/': 'index.html',
                    '/index.html': 'index.html',
                    '/app.js': 'app.js',
                    '/styles.css': 'styles.css',
                    '/vendor/leaflet/leaflet.js': 'vendor/leaflet/leaflet.js',
                    '/vendor/leaflet/leaflet.css': 'vendor/leaflet/leaflet.css',
                }
                filename = files.get(url.path)
                if filename:
                    path = ROOT / 'web' / filename
                    mime = {'html': 'text/html', 'js': 'text/javascript', 'css': 'text/css'}[filename.split('.')[-1]]
                else:
                    match = JS_MODULE_RE.match(url.path)
                    if not match:
                        self.error(404, 'NOT_FOUND', '页面不存在')
                        return
                    js_dir = (ROOT / 'web' / 'js').resolve()
                    path = (js_dir / match.group(1)).resolve()
                    if path.parent != js_dir:
                        self.error(404, 'NOT_FOUND', '页面不存在')
                        return
                    mime = 'text/javascript'
                if not path.is_file():
                    self.error(404, 'NOT_FOUND', '页面不存在')
                    return
                self.send_bytes(200, path.read_bytes(), mime + '; charset=utf-8')
                return
            try:
                values = parse_qs(url.query, keep_blank_values=True, max_num_fields=20)
                if any(len(v) != 1 for v in values.values()):
                    raise ValueError('筛选参数请勿重复')
                params = {k: v[0] for k, v in values.items()}
                self.dispatch_get(url.path, params)
            except ValueError as exc:
                self.error(400, 'INVALID_QUERY', str(exc))
            except (sqlite3.Error, KeyError, TypeError):
                self.log_error('Internal data error; validate the dataset')
                self.error(500, 'INTERNAL_ERROR', '数据读取异常，请检查服务日志与数据校验报告')

        def dispatch_get(self, path, params):
            if path == '/api/health':
                dataset = repository.readonly_dataset()
                self.json_response(200, {'status': 'ok', 'mode': dataset.get('mode', 'demo')})
                return
            data = repository.readonly_dataset()
            if path == '/api/bootstrap':
                self.json_response(200, {'mode': data.get('mode', 'demo'), 'schema_version': SCHEMA_VERSION,
                                        'demo_at': data.get('demo_at') or DEMO_AT,
                                        'disclaimer': data.get('disclaimer') or DISCLAIMER,
                                        'defaults': data.get('defaults') or {},
                                        'areas': data['areas'], 'hotels': data['hotels'],
                                        # 地图要完整展示约定的 100 家，所以 C 级与已签字的逻辑合并记录也一并下发，
                                        # 由前端按 data_level / duplicate_of 分层渲染；推荐链路仍然只认 A 级。
                                        'shops': data['shops'],
                                        'levels': {level: sum(1 for s in data['shops'] if s['data_level'] == level)
                                                   for level in ('A', 'B', 'C')},
                                        'categories': sorted({s['category'] for s in data['shops']}),
                                        'allergens': list(ALLERGENS), 'policy': POLICY})
            elif path == '/api/recommendations':
                self.json_response(200, recommend(data, Query.from_params(params, data)))
            elif path == '/api/routes':
                self.json_response(200, plan_route(data, Query.from_params(params, data)))
            elif path.startswith('/api/shops/'):
                id_ = path.removeprefix('/api/shops/')
                shop = next((s for s in data['shops'] if s['id'] == id_), None)
                if shop is None:
                    self.error(404, 'NOT_FOUND', '店铺不存在')
                    return
                self.json_response(200, {'shop': shop, 'evidence': [e for e in data['evidence'] if e['target_id'] == id_],
                                        'relations': [r for r in data['relations'] if r['head_id'] == id_ or r['tail_id'] == id_], 'mode': data.get('mode', 'demo')})
            elif path == '/api/hotel-cards':
                self.json_response(200, content_cards())
            elif path == '/api/content-cards':
                cards_path = ROOT / 'data' / 'content_cards.json'
                if not cards_path.is_file():
                    self.error(404, 'NOT_FOUND', '内容卡数据尚未生成')
                    return
                self.json_response(200, json.loads(cards_path.read_text(encoding='utf-8')))
            elif path.startswith('/api/hotels/'):
                id_ = path.removeprefix('/api/hotels/')
                hotel = next((h for h in data['hotels'] if h['id'] == id_), None)
                if hotel is None:
                    self.error(404, 'NOT_FOUND', '酒店不存在')
                    return
                query = Query.from_params({**params, 'hotel_id': id_, 'limit': '3'}, data)
                result = recommend(data, query, max_walk_m=1000)
                self.json_response(200, {'hotel': hotel, 'nearby': result['items'],
                                        'disclaimer': data.get('disclaimer') or DISCLAIMER, 'mode': data.get('mode', 'demo')})
            elif path == '/api/graph':
                if set(params) - {'shop_id'}:
                    raise ValueError('图谱参数仅支持 shop_id')
                id_ = params.get('shop_id', 'S01')
                if not any(s['id'] == id_ for s in data['shops']):
                    self.error(404, 'NOT_FOUND', '店铺不存在')
                    return
                edges = [{'source': r['head_id'], 'target': r['tail_id'], 'type': r['relation'], 'evidence_ids': r['evidence_ids']}
                         for r in data['relations'] if r['head_id'] == id_ or r['tail_id'] == id_]
                ids = {id_} | {e[k] for e in edges for k in ('source', 'target')}
                nodes = [{'id': e['id'], 'name': e['name'], 'type': kind}
                         for table, kind in (('shops', 'shop'), ('dishes', 'dish'), ('hotels', 'hotel'), ('areas', 'area'))
                         for e in data[table] if e['id'] in ids]
                self.json_response(200, {'nodes': nodes, 'edges': edges, 'mode': data.get('mode', 'demo')})
            elif path == '/api/corrections':
                if set(params) - {'shop_id', 'limit'}:
                    raise ValueError('纠错查询仅支持 shop_id 与 limit')
                shop_id = params.get('shop_id') or None
                try:
                    limit = int(params.get('limit', '20'))
                except ValueError:
                    raise ValueError('limit 须为 1 至 100 的整数') from None
                if not 1 <= limit <= 100:
                    raise ValueError('limit 须为 1 至 100 的整数')
                if shop_id is not None and not any(s['id'] == shop_id for s in data['shops']):
                    self.error(404, 'NOT_FOUND', '店铺不存在')
                    return
                items = repository.list_corrections(shop_id=shop_id, limit=limit)
                self.json_response(200, {'items': items, 'total': len(items), 'mode': data.get('mode', 'demo')})
            else:
                self.error(404, 'NOT_FOUND', '接口不存在')

        def read_json(self, limit):
            length = int(self.headers.get('Content-Length', '0'))
            if not 1 <= length <= limit:
                raise ValueError(f'提交内容须为1至{limit}字节')
            if self.headers.get('Content-Type', '').split(';')[0].strip().lower() != 'application/json':
                raise ValueError('请提交 application/json')
            return json.loads(self.rfile.read(length))

        def do_POST(self):
            if not self.valid_host():
                self.error(403, 'HOST_DENIED', '请通过本地地址访问')
                return
            origin = self.headers.get('Origin')
            if origin and origin != 'http://' + self.headers['Host']:
                self.error(403, 'ORIGIN_DENIED', '仅接受同源提交')
                return
            path = urlsplit(self.path).path
            if path not in ('/api/corrections', '/api/ask', '/api/ask/preview', '/api/ratings'):
                self.error(404, 'NOT_FOUND', '接口不存在')
                return
            if path in ('/api/ask', '/api/ask/preview'):
                try:
                    body = self.read_json(8192)
                    if not isinstance(body, dict) or not isinstance(body.get('text'), str):
                        raise ValueError('请提交 {"text": "一句话描述"}，可选 origin')
                    if set(body) - {'text', 'origin', 'context'}:
                        raise ValueError('仅支持 text、origin 与 context 字段')
                    origin = body.get('origin')
                    if origin is not None and not isinstance(origin, dict):
                        raise ValueError('origin 须为包含 lng、lat 的对象')
                    context = body.get('context')
                    if context is not None:
                        if not isinstance(context, dict):
                            raise ValueError('context 须为包含 fields 与 top_ids 的对象')
                        if context.get('fields') is not None and not isinstance(context['fields'], dict):
                            raise ValueError('context.fields 须为对象')
                        top_ids = context.get('top_ids')
                        if top_ids is not None and not (isinstance(top_ids, list)
                                                        and all(isinstance(item, str) for item in top_ids)):
                            raise ValueError('context.top_ids 须为店铺编号数组')
                    dataset = repository.readonly_dataset()
                    if path == '/api/ask/preview':
                        self.json_response(200, assistant.preview(body['text'], dataset, context=context))
                    else:
                        self.json_response(200, assistant.ask(body['text'], dataset, origin=origin, context=context))
                except (ValueError, UnicodeDecodeError) as exc:
                    self.error(400, 'INVALID_BODY', str(exc))
                except (sqlite3.Error, KeyError, TypeError):
                    self.log_error('Internal data error; validate the dataset')
                    self.error(500, 'INTERNAL_ERROR', '数据读取异常，请检查服务日志与数据校验报告')
                return
            try:
                body = self.read_json(4096)
                if path == '/api/ratings':
                    if not isinstance(body, dict) or set(body) - {'route_id', 'stars', 'comment'}:
                        raise ValueError('请填写 route_id 与 stars，可选 comment')
                    stars = body.get('stars')
                    if not isinstance(stars, int) or isinstance(stars, bool) or not 1 <= stars <= 5:
                        raise ValueError('stars 须为 1 至 5 的整数')
                    id_ = repository.add_trip_rating(str(body.get('route_id', '')), stars, str(body.get('comment', '')))
                    self.json_response(201, {'id': id_, 'status': 'recorded',
                                             'message': '评价已记录；不影响推荐数据。',
                                             **repository.rating_summary()})
                    return
                if not isinstance(body, dict) or set(body) != {'shop_id', 'field', 'message'}:
                    raise ValueError('请填写 shop_id、field、message')
                if not all(isinstance(v, str) for v in body.values()):
                    raise ValueError('字段须为文本')
                if body['field'] not in ('hours', 'price', 'address', 'other') or not 5 <= len(body['message'].strip()) <= 500:
                    raise ValueError('纠错字段或说明有误；说明须为5至500字')
                if not any(s['id'] == body['shop_id'] for s in repository.readonly_dataset()['shops']):
                    raise ValueError('店铺不存在')
                id_ = repository.add_correction(body['shop_id'], body['field'], body['message'].strip())
                self.json_response(201, {'id': id_, 'status': 'pending', 'message': '已记录，等待人工复核；推荐数据尚未更改。'})
            except (ValueError, UnicodeDecodeError) as exc:
                self.error(400, 'INVALID_BODY', str(exc))
            except sqlite3.Error:
                self.error(500, 'STORAGE_ERROR', '记录失败，请稍后重试')

    return Handler


def main():
    parser = argparse.ArgumentParser(description='夜无锡本地演示服务')
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--db', type=Path, default=ROOT / 'data' / 'scope_candidates.sqlite3')
    args = parser.parse_args()
    repository = Repository(args.db, ROOT / 'data' / 'candidates.json')
    server = HTTPServer(('127.0.0.1', args.port), make_handler(repository))
    print(f'夜无锡 DEMO: http://127.0.0.1:{args.port} （Ctrl+C 停止）', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        repository.close()


if __name__ == '__main__':
    main()
