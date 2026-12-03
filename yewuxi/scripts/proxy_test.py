"""T32 12 人代理测试执行。

说明：这里的“12 人”是 12 个代理画像（persona），由自动化脚本扮演，不是真人受试者。
页面加载用本机 Edge headless 实测；任务路径走本地 HTTP API。结果只作可用性回归，
不能写成 30 人真实用户研究。方案要求 30 人，本轮执行 12 人，报告必须标注样本不足。

用法：
    python scripts/proxy_test.py
    python scripts/proxy_test.py --no-browser   # 只跑 API，不启动 Edge
"""
from __future__ import annotations

import argparse
import csv
import json
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'data' / 'proxy_test'
BASE = 'http://127.0.0.1:8000'
EDGE = r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'
TZ = timezone(timedelta(hours=8))
AT = '2026-12-03T22:30:00+08:00'

PERSONAS = [
    {'id': 'P01', 'persona': '学生党·预算敏感', 'device': '手机',
     'task': '崇安寺 22:30，人均 30 元、步行 15 分钟内找夜宵',
     'tool': 'recommend', 'params': {'hotel_id': 'H02', 'at': '2026-12-03T22:30:00+08:00',
                                     'budget': 30, 'max_walk_minutes': 15}},
    {'id': 'P02', 'persona': '情侣夜宵·想吃火锅', 'device': '手机',
     'task': '南长街 23:00，人均 150 内、步行 20 分钟吃火锅',
     'tool': 'recommend', 'params': {'hotel_id': 'H01', 'at': '2026-12-03T23:00:00+08:00',
                                     'budget': 150, 'max_walk_minutes': 20, 'category': '火锅店'}},
    {'id': 'P03', 'persona': '亲子家庭·不辣有座位', 'device': '平板',
     'task': '南长街 22:00，带孩子、不辣、有座位',
     'tool': 'recommend', 'params': {'hotel_id': 'H01', 'at': '2026-12-03T22:00:00+08:00',
                                     'budget': 200, 'max_walk_minutes': 20, 'family': 'true'}},
    {'id': 'P04', 'persona': '海鲜过敏·严格忌口', 'device': '手机',
     'task': '南长街 22:30，避开海鲜，人均 150 内',
     'tool': 'recommend', 'params': {'hotel_id': 'H01', 'at': '2026-12-03T22:30:00+08:00',
                                     'budget': 150, 'max_walk_minutes': 20, 'avoid': 'seafood'}},
    {'id': 'P05', 'persona': '凌晨下班·想吃面', 'device': '手机',
     'task': '凌晨 01:00，人均 100 内、步行 20 分钟吃面',
     'tool': 'recommend', 'params': {'hotel_id': 'H01', 'at': '2026-12-04T01:00:00+08:00',
                                     'budget': 100, 'max_walk_minutes': 20, 'category': '面食'}},
    {'id': 'P06', 'persona': '外地游客·想吃无锡菜', 'device': '平板',
     'task': '崇安寺 19:30，人均 120 内吃江苏菜',
     'tool': 'recommend', 'params': {'hotel_id': 'H02', 'at': '2026-12-03T19:30:00+08:00',
                                     'budget': 120, 'max_walk_minutes': 20, 'category': '江苏菜'}},
    {'id': 'P07', 'persona': '本地老饕·关注老店年限', 'device': '桌面',
     'task': '南长街 20:00，人均 200 内，理由里要能看出经营年限',
     'tool': 'recommend', 'params': {'hotel_id': 'H01', 'at': '2026-12-03T20:00:00+08:00',
                                     'budget': 200, 'max_walk_minutes': 20}},
    {'id': 'P08', 'persona': '夜跑后轻食', 'device': '手机',
     'task': '崇安寺 21:00，人均 40 内、步行 15 分钟吃小吃',
     'tool': 'recommend', 'params': {'hotel_id': 'H02', 'at': '2026-12-03T21:00:00+08:00',
                                     'budget': 40, 'max_walk_minutes': 15, 'category': '小吃'}},
    {'id': 'P09', 'persona': '雨天就近·只走 5 分钟', 'device': '手机',
     'task': '南长街 22:30，只接受步行 5 分钟内',
     'tool': 'recommend', 'params': {'hotel_id': 'H01', 'at': '2026-12-03T22:30:00+08:00',
                                     'budget': 120, 'max_walk_minutes': 5}},
    {'id': 'P10', 'persona': '多人聚餐·预算充足', 'device': '桌面',
     'task': '南长街 22:30，人均 300 内，看前 10 家',
     'tool': 'recommend', 'params': {'hotel_id': 'H01', 'at': '2026-12-03T22:30:00+08:00',
                                     'budget': 300, 'max_walk_minutes': 20, 'limit': 10}},
    {'id': 'P11', 'persona': '路线规划·两站夜宵', 'device': '平板',
     'task': '南长街 22:30，200 元内、120 分钟路线，要回酒店',
     'tool': 'route', 'params': {'hotel_id': 'H01', 'at': '2026-12-03T22:30:00+08:00',
                                 'budget': 200, 'max_walk_minutes': 20, 'duration': 120}},
    {'id': 'P12', 'persona': '自然语言·问一句', 'device': '手机',
     'task': '输入“22:30 住清名桥，人均30，步行10分钟内，带孩子”',
     'tool': 'ask', 'params': {'text': '22:30 住清名桥，人均30，步行10分钟内，带孩子'}},
]


def get(path: str, params: dict | None = None) -> tuple[int, dict, int]:
    url = BASE + path
    if params:
        url += '?' + urllib.parse.urlencode(params)
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(url, timeout=20) as response:
            body = json.loads(response.read().decode('utf-8'))
            return response.status, body, int((time.perf_counter() - start) * 1000)
    except urllib.error.HTTPError as exc:
        return exc.code, {'error': exc.read().decode('utf-8', 'ignore')}, int((time.perf_counter() - start) * 1000)
    except Exception as exc:  # noqa: BLE001 - 代理测试记录真实失败
        return 0, {'error': f'{type(exc).__name__}: {exc}'}, int((time.perf_counter() - start) * 1000)


def post(path: str, payload: dict) -> tuple[int, dict, int]:
    data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    request = urllib.request.Request(BASE + path, data=data,
                                     headers={'Content-Type': 'application/json'})
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read().decode('utf-8')), int((time.perf_counter() - start) * 1000)
    except urllib.error.HTTPError as exc:
        return exc.code, {'error': exc.read().decode('utf-8', 'ignore')}, int((time.perf_counter() - start) * 1000)
    except Exception as exc:  # noqa: BLE001
        return 0, {'error': f'{type(exc).__name__}: {exc}'}, int((time.perf_counter() - start) * 1000)


def render_browser(timeout: int = 30) -> tuple[int, str, str]:
    """用 Edge headless 渲染首页，返回（毫秒, DOM, 错误）。"""
    if not Path(EDGE).exists():
        return 0, '', 'Edge 未安装'
    with tempfile.TemporaryDirectory(prefix='yewuxi-proxy-') as user_dir:
        args = [EDGE, '--headless=new', '--disable-gpu', '--no-sandbox', '--no-first-run',
                f'--user-data-dir={user_dir}', '--dump-dom', '--virtual-time-budget=8000',
                BASE + '/']
        start = time.perf_counter()
        try:
            result = subprocess.run(args, capture_output=True, timeout=timeout)
            elapsed = int((time.perf_counter() - start) * 1000)
            return elapsed, result.stdout.decode('utf-8', 'ignore'), ''
        except subprocess.TimeoutExpired:
            return int((time.perf_counter() - start) * 1000), '', '渲染超时'


def check_items(body: dict, params: dict) -> list[str]:
    blockers = []
    items = body.get('items') or []
    budget = float(params.get('budget', 9999))
    walk_limit = int(params.get('max_walk_minutes', 60))
    for item in items:
        shop = item.get('shop') or {}
        if shop.get('avg_price') is not None and shop['avg_price'] > budget:
            blockers.append(f'{shop["id"]} 超预算 {shop["avg_price"]}>{budget:g}')
        if item.get('walk_minutes', 0) > walk_limit:
            blockers.append(f'{shop["id"]} 步行 {item["walk_minutes"]}>{walk_limit} 分钟')
        if params.get('family') == 'true':
            if not (shop.get('kid_friendly') is True and shop.get('seating') is True
                    and shop.get('spicy') is False):
                blockers.append(f'{shop["id"]} 亲子字段不满足')
        avoid = params.get('avoid')
        if avoid:
            allergens = shop.get('allergens')
            if allergens is None or avoid in allergens:
                blockers.append(f'{shop["id"]} 忌口冲突或未知')
        if params.get('category') and shop.get('category') != params['category']:
            blockers.append(f'{shop["id"]} 品类 {shop.get("category")}≠{params["category"]}')
        if params.get('area_id') and shop.get('area_id') != params['area_id']:
            blockers.append(f'{shop["id"]} 片区不符')
    return blockers


def check_reasons(body: dict) -> list[str]:
    blockers = []
    for item in body.get('items') or []:
        text = ' '.join(item.get('reasons') or [])
        if '非导航' not in text:
            blockers.append(f'{item["shop"]["id"]} 理由缺“非导航”声明')
        if str(item.get('walk_minutes')) not in text:
            blockers.append(f'{item["shop"]["id"]} 理由缺步行分钟')
        if item['shop'].get('signature_dishes') and item['shop']['signature_dishes'][0] not in text:
            blockers.append(f'{item["shop"]["id"]} 理由缺招牌菜')
        if str(len(item.get('evidence_ids') or [])) not in text:
            blockers.append(f'{item["shop"]["id"]} 理由缺证据条数')
    return blockers


def check_route(body: dict, params: dict) -> list[str]:
    blockers = []
    route = body.get('route')
    if route is None:
        if not body.get('empty_reason'):
            blockers.append('无路线且无空态原因')
        return blockers
    stops = route.get('stops') or []
    if not stops or stops[0].get('id') != params['hotel_id'] or stops[-1].get('id') != params['hotel_id']:
        blockers.append('起终点不是已订酒店')
    if route.get('total_minutes', 0) > int(params.get('duration', 120)):
        blockers.append('总时长超限')
    if route.get('estimated_cost', 0) > float(params.get('budget', 9999)):
        blockers.append('总预算超限')
    if sum(1 for s in stops if s.get('type') == 'shop') == 0:
        blockers.append('路线无店铺停靠')
    return blockers


def run_persona(entry: dict, use_browser: bool) -> dict:
    params = entry['params']
    blockers: list[str] = []
    status, body, api_ms = 0, {}, 0
    if entry['tool'] == 'recommend':
        status, body, api_ms = get('/api/recommendations', params)
        blockers += check_items(body, params)
        blockers += check_reasons(body)
        count = len(body.get('items') or [])
        if count == 0:
            reason = body.get('empty_reason') or ''
            if not reason:
                blockers.append('空态无原因')
            elif '可调整时间、预算或距离' in reason:
                blockers.append('空态建议为固定句，未给出具体放宽方向')
    elif entry['tool'] == 'route':
        status, body, api_ms = get('/api/routes', params)
        blockers += check_route(body, params)
        route = body.get('route') or {}
        count = len([s for s in route.get('stops', []) if s.get('type') == 'shop'])
    else:
        status, body, api_ms = post('/api/ask', {'text': params['text']})
        result = body.get('result') or {}
        items = result.get('items') or []
        count = len(items)
        intent = body.get('intent') or {}
        if status == 200 and not intent.get('fields'):
            blockers.append('自然语言未解析出字段')
        if status == 200 and not body.get('answer'):
            blockers.append('自然语言无回答文案')

    browser_ms, dom, browser_error = render_browser() if use_browser else (0, '', '')
    if use_browser:
        if browser_error:
            blockers.append(f'页面渲染：{browser_error}')
        else:
            if '夜无锡' not in dom:
                blockers.append('首屏缺品牌标题')
            if 'result-card' not in dom:
                blockers.append('首屏未渲染推荐卡')
            if '为什么推荐' not in dom:
                blockers.append('首屏缺“为什么推荐”')
            if browser_ms > 8000:
                blockers.append(f'首屏加载 {browser_ms} ms 偏慢')

    expected_key = 'items' if entry['tool'] != 'route' else 'route'
    if entry['tool'] == 'ask':
        expected_key = 'result'
    structural = status == 200 and bool(body.get(expected_key) is not None or body.get('empty_reason'))
    passed = structural and not blockers
    return {
        'persona_id': entry['id'], 'persona': entry['persona'], 'device': entry['device'],
        'task': entry['task'], 'tool': entry['tool'],
        'params': json.dumps(params, ensure_ascii=False),
        'http_status': status, 'api_ms': api_ms, 'browser_ms': browser_ms,
        'result_count': count, 'empty_reason': body.get('empty_reason') or '',
        'blockers': '；'.join(blockers), 'passed': passed,
        'finished_at': datetime.now(TZ).isoformat(timespec='seconds'),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='T32 12 人代理测试')
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    health_code, health, _ = get('/api/health')
    if health_code != 200:
        print('服务不可用，请先启动 python -m app.server --port 8000')
        return 1
    rows = []
    for entry in PERSONAS:
        row = run_persona(entry, not args.no_browser)
        rows.append(row)
        print(f'[{row["persona_id"]}] {row["persona"]} → {row["result_count"]} 条 '
              f'API {row["api_ms"]}ms / 页面 {row["browser_ms"]}ms '
              f'{"PASS" if row["passed"] else "FAIL: " + row["blockers"]}', flush=True)

    with (OUT / 'runs.csv').open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    passed = sum(1 for row in rows if row['passed'])
    blockers = [b for row in rows for b in row['blockers'].split('；') if b]
    summary = {
        'executed': len(rows), 'passed': passed, 'failed': len(rows) - passed,
        'method': '12 个代理画像，由自动化脚本扮演；Edge headless 渲染 + 本地 HTTP API',
        'not_real_user_study': True,
        'sample_note': '方案计划 30 人，本轮执行 12 个代理画像；样本不足，不能外推为真实用户结论。',
        'api_ms_avg': round(sum(r['api_ms'] for r in rows) / len(rows), 1),
        'api_ms_max': max(r['api_ms'] for r in rows),
        'browser_ms_avg': round(sum(r['browser_ms'] for r in rows if r['browser_ms']) /
                                max(1, sum(1 for r in rows if r['browser_ms'])), 1),
        'browser_ms_max': max((r['browser_ms'] for r in rows), default=0),
        'blockers_total': len(blockers), 'blockers_unique': sorted(set(blockers)),
        'service': health, 'generated_at': datetime.now(TZ).isoformat(timespec='seconds'),
    }
    (OUT / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'\n完成 {passed}/{len(rows)}；卡点 {len(blockers)} 条。写入 {OUT}')
    return 0 if passed == len(rows) else 1


if __name__ == '__main__':
    raise SystemExit(main())
