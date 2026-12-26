"""End-to-end check: map payload + ranking + dataset version consistency.

Starts an in-process HTTP server on an ephemeral port, so the check exercises the
same routes the browser uses without depending on a manually started process.

Run: python scripts/e2e_check.py
Output: data/e2e/report.json (exit code 1 when any assertion fails)
"""
import hashlib
import json
import sys
import tempfile
import threading
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.domain import Query, recommend  # noqa: E402
from app.server import make_handler  # noqa: E402
from app.storage import Repository  # noqa: E402

CANDIDATES = ROOT / 'data' / 'candidates.json'
REPORT = ROOT / 'data' / 'e2e' / 'report.json'

SCENARIOS = [
    {
        'name': '默认夜宵 · 清名桥',
        'params': {
            'hotel_id': 'H01',
            'at': '2026-12-05T22:30:00+08:00',
            'budget': '120',
            'max_walk_minutes': '20',
            'limit': '50',
            'duration': '120',
        },
    },
    {
        'name': '崇安寺片区 · 深夜到店',
        'params': {
            'hotel_id': 'H02',
            'at': '2026-12-06T23:00:00+08:00',
            'budget': '120',
            'max_walk_minutes': '20',
            'area_id': 'B',
            'limit': '50',
            'duration': '120',
        },
    },
    {
        'name': '面食（午市）',
        'params': {
            'hotel_id': 'H03',
            'at': '2026-12-06T12:00:00+08:00',
            'budget': '150',
            'max_walk_minutes': '25',
            'category': '面食',
            'limit': '50',
            'duration': '120',
        },
    },
]


def get_json(base, path, params=None):
    url = base + path
    if params:
        url += '?' + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=15) as response:
        if response.status != 200:
            raise AssertionError(f'{path} returned HTTP {response.status}')
        return json.loads(response.read().decode('utf-8'))


def check(condition, message, checks):
    checks.append({'check': message, 'passed': bool(condition)})
    if not condition:
        raise AssertionError(message)


def verify_dataset(data, checks):
    check(data.get('mode') == 'real', '数据集 mode=real', checks)
    total = len(data['shops'])
    c_or_dup = sum(1 for s in data['shops'] if s.get('data_level') == 'C' or s.get('duplicate_of'))
    expected = [s for s in data['shops'] if s.get('data_level') in ('A', 'B') and not s.get('duplicate_of')]
    check(len(expected) == total - c_or_dup,
          f'地图可展示店铺 = 候选 {total} - C 级或重复 {c_or_dup}（实际 {len(expected)}）', checks)
    check(all(isinstance(s.get('lat'), (int, float)) and isinstance(s.get('lng'), (int, float))
              for s in expected), '地图店铺坐标均为数值', checks)
    check(not any(s.get('duplicate_of') for s in expected), '重复门店不进入地图', checks)
    check(not any(s.get('data_level') == 'C' for s in expected), 'C 级不进入地图', checks)


def verify_recommendations(base, data, scenario, checks):
    params = scenario['params']
    payload = get_json(base, '/api/recommendations', params)
    items = payload.get('items') or []
    check(payload.get('mode') == 'real', '推荐接口返回 real 数据', checks)
    check(payload.get('total', 0) > 0 and bool(items), '查询返回至少 1 家店', checks)
    check(len({item['shop']['id'] for item in items}) == len(items), '推荐结果无重复店铺', checks)

    query = Query.from_params(params, data)
    expected = recommend(data, query)
    expected_ids = [item['shop']['id'] for item in expected['items']]
    actual_ids = [item['shop']['id'] for item in items]
    check(actual_ids == expected_ids, '推荐顺序与规则引擎逐条一致', checks)
    check([round(item['score'], 2) for item in items] == [round(item['score'], 2) for item in expected['items']],
          '推荐分数与规则引擎逐条一致', checks)

    by_id = {shop['id']: shop for shop in data['shops']}
    for item in items:
        shop = item['shop']
        check(by_id.get(shop['id']) is not None, f'{shop["id"]} 存在于候选数据集', checks)
        check(shop.get('data_level') == 'A', f'{shop["id"]} 为 A 级', checks)
        check(not shop.get('duplicate_of'), f'{shop["id"]} 非重复门店', checks)
        check(shop['avg_price'] <= query.budget, f'{shop["id"]} 未超预算', checks)
        check(item['walk_minutes'] <= query.max_walk_minutes, f'{shop["id"]} 未超步行上限', checks)
        if query.area_id:
            check(shop['area_id'] == query.area_id, f'{shop["id"]} 属于所选片区', checks)
        if query.category:
            check(shop['category'] == query.category, f'{shop["id"]} 类别匹配', checks)
        if query.avoid:
            check(shop.get('allergens') is not None and not set(query.avoid).intersection(shop['allergens']),
                  f'{shop["id"]} 无已知忌口冲突', checks)
        check(bool(item.get('evidence_ids')), f'{shop["id"]} 带营业证据', checks)
        check(bool(item.get('reasons')), f'{shop["id"]} 带字段级推荐理由', checks)
        check('provenance' not in item, f'{shop["id"]} 未泄露内部字段', checks)

    scores = [item['score'] for item in items]
    check(scores == sorted(scores, reverse=True), '推荐按综合分降序', checks)
    for left, right in zip(items, items[1:]):
        if left['score'] == right['score']:
            check(left['shop']['id'] < right['shop']['id'], '同分按店铺 ID 升序稳定排序', checks)

    check(payload.get('query', {}).get('hotel_id') == params['hotel_id'], '回显查询酒店一致', checks)
    return payload


def verify_map_payload(base, data, scenario, payload, checks):
    bootstrap = get_json(base, '/api/bootstrap')
    area = scenario['params'].get('area_id', '')
    a_ids = [item['shop']['id'] for item in payload['items']]
    scoped = [shop for shop in bootstrap['shops'] if not area or shop['area_id'] == area]
    scoped_ids = {shop['id'] for shop in scoped}
    check(not set(a_ids).intersection({shop['id'] for shop in scoped if shop['data_level'] != 'A'}),
          '推荐结果不含非 A 级店铺', checks)
    check(len(a_ids) == len(payload['items']), '地图 A 点数与推荐结果一致', checks)
    # 地图要完整展示约定的 100 家：A 级在册未入选、B 级仅展示、C 级营业存疑都上点。
    expected = [shop for shop in data['shops'] if not area or shop['area_id'] == area]
    check(len(scoped) == len(expected), f'地图点数与数据集一致（{len(scoped)}）', checks)
    check(set(a_ids).issubset(scoped_ids), '推荐点位均可从 bootstrap 解析', checks)


def verify_route(base, data, scenario, checks):
    params = dict(scenario['params'])
    params.pop('limit', None)
    payload = get_json(base, '/api/routes', params)
    route = payload.get('route')
    check(route is not None, '路线接口返回可用路线', checks)
    stops = route['stops']
    check(len(stops) >= 3, '路线至少包含出发、用餐与返程', checks)
    check(stops[0]['type'] == 'hotel' and stops[-1]['type'] == 'hotel', '路线起终点均为酒店', checks)
    check(stops[0]['id'] == stops[-1]['id'] == scenario['params']['hotel_id'], '路线回到所选酒店', checks)
    shops = {shop['id']: shop for shop in data['shops']}
    for stop in stops:
        if stop['type'] != 'shop':
            continue
        check(stop['id'] in shops and shops[stop['id']]['data_level'] == 'A', f'路线 {stop["id"]} 为 A 级', checks)
        check(stop['walk_minutes'] <= int(scenario['params']['max_walk_minutes']),
              f'路线 {stop["id"]} 单段步行未超限', checks)
    check(route['total_minutes'] <= int(scenario['params']['duration']), '路线总时长未超预算', checks)
    check(route['estimated_cost'] <= int(scenario['params']['budget']), '路线人均未超预算', checks)
    check(bool(route.get('share_text')) and bool(route.get('warnings')), '路线带分享文案与降级说明', checks)
    return route


def main():
    data = json.loads(CANDIDATES.read_text(encoding='utf-8'))
    checks = []
    scenarios = []
    with tempfile.TemporaryDirectory() as tmp:
        repository = Repository(Path(tmp) / 'e2e.sqlite3', CANDIDATES)
        server = HTTPServer(('127.0.0.1', 0), make_handler(repository))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f'http://127.0.0.1:{server.server_port}'
        try:
            try:
                health = get_json(base, '/api/health')
                check(health.get('status') == 'ok', '健康检查返回 ok', checks)
                check(health.get('mode') == data.get('mode'), '健康检查模式与数据集一致', checks)
                bootstrap = get_json(base, '/api/bootstrap')
                check(bootstrap.get('schema_version') == data.get('schema_version'),
                      f'数据契约版本一致（{data.get("schema_version")}）', checks)
                check(len(bootstrap['shops']) == len(data['shops']),
                      'bootstrap 店铺数与数据集一致（地图要完整展示全部在册店铺）', checks)
                check(len(bootstrap['hotels']) == len(data['hotels']), 'bootstrap 酒店数与数据集一致', checks)
                verify_dataset(data, checks)
            except Exception as exc:
                checks.append({'check': f'基础检查未完成：{type(exc).__name__}: {exc}', 'passed': False})

            for scenario in SCENARIOS:
                local_checks = []
                payload, route, error = None, None, None
                try:
                    payload = verify_recommendations(base, data, scenario, local_checks)
                    verify_map_payload(base, data, scenario, payload, local_checks)
                    route = verify_route(base, data, scenario, local_checks)
                except Exception as exc:
                    error = f'{type(exc).__name__}: {exc}'
                checks.extend(local_checks)
                route_info = {
                    'stops': [stop['name'] for stop in (route or {}).get('stops', [])],
                    'total_minutes': (route or {}).get('total_minutes'),
                    'estimated_cost': (route or {}).get('estimated_cost'),
                }
                entry = {
                    'name': scenario['name'],
                    'params': scenario['params'],
                    'recommendation_total': (payload or {}).get('total', 0),
                    'top5': [{'id': item['shop']['id'], 'name': item['shop']['name'], 'score': item['score']}
                             for item in ((payload or {}).get('items') or [])[:5]],
                    'route': route_info,
                    'checks': local_checks,
                    'passed': error is None and all(item['passed'] for item in local_checks),
                }
                if error is not None:
                    entry['error'] = error
                scenarios.append(entry)
                checks.append({'check': f'{scenario["name"]} 全部检查通过', 'passed': entry['passed']})
        finally:
            server.shutdown()
            server.server_close()
            repository.close()

    try:
        dataset_label = str(CANDIDATES.relative_to(ROOT)).replace('\\', '/')
    except ValueError:
        dataset_label = str(CANDIDATES).replace('\\', '/')
    report = {
        'generated_at': datetime.now(timezone.utc).astimezone().isoformat(timespec='seconds'),
        'dataset': dataset_label,
        'schema_version': data.get('schema_version'),
        'dataset_sha256': hashlib.sha256(CANDIDATES.read_bytes()).hexdigest(),
        'scenario_count': len(SCENARIOS),
        'checks': checks,
        'scenarios': scenarios,
        'passed': bool(checks) and all(item['passed'] for item in checks),
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

    for scenario in scenarios:
        print(f'[{scenario["name"]}] 推荐 {scenario["recommendation_total"]} 家 · '
              f'路线 {len(scenario["route"]["stops"])} 站 · 检查 {len(scenario["checks"])} 项')
    print(f'E2E {"PASS" if report["passed"] else "FAIL"}: {len(checks)} 项检查 · 报告 {REPORT}')
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
