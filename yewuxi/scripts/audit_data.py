"""T33 数据审计：A 级全查 + B 级抽 20%，四项（地址/营业/招牌/人均）准确率。

用法：
    python scripts/audit_data.py                 # 全量执行（A 34 + B 抽 13）
    python scripts/audit_data.py --no-network    # 只用缓存，不请求高德
    python scripts/audit_data.py --refresh       # 忽略缓存重新请求

审计对象：data/candidates.json（100 店，A34/B64/C2）。
外部基准：高德地图 POI place/text（extensions=all）实时快照；招牌菜无高德字段，
改用店铺已有证据引文（quote/source_title）做可追溯核验，并单列覆盖率，不把
“不可核验”计入准确率分母。

判定口径：
- 地址：标准化后文本包含/门牌一致；坐标距离单独记录。
- 营业：高德 open_time 解析出的时段与 candidates.hours 比对（忽略星期分组）。
- 招牌：任一招牌菜名出现在该店证据引文中（允许包含关系）。
- 人均：高德 biz_ext.cost 与 avg_price 差异 ≤ max(10 元, 20%)。

输出：data/audit/{sample.csv, audit_results.csv, summary.json, amap_raw.json, README.md}
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TZ = timezone(timedelta(hours=8))
DATA = ROOT / 'data' / 'candidates.json'
OUT = ROOT / 'data' / 'audit'
KEY_FILE = ROOT / 'data' / '.amap_key'
AMAP_URL = 'https://restapi.amap.com/v3/place/text'
SEED = 20261203
AUDIT_AT = '2026-12-03T23:10:00+08:00'

PREFIXES = [
    '江苏省', '无锡市', '梁溪区', '滨湖区', '新吴区', '锡山区', '惠山区', '经开区',
    '南禅寺街道', '清名桥街道', '崇安寺街道', '北大街街道', '广益街道', '扬名街道',
    '金星街道', '迎龙桥街道', '通江街道', '上马墩街道', '江海街道', '山北街道',
    '黄巷街道', '刘潭街道', '蠡湖街道', '河埒街道', '荣巷街道', '蠡园街道',
]


def read_key() -> str:
    return KEY_FILE.read_text(encoding='utf-8').strip()


def haversine(lng1: float, lat1: float, lng2: float, lat2: float) -> float:
    radius = 6371000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * radius * math.asin(math.sqrt(a)), 1)


def clean_name(name: str) -> str:
    text = re.sub(r'[（(][^）)]*[）)]', '', name)
    text = text.split('·')[0]
    text = re.sub(r'[·•\s]', '', text)
    return text.strip()


def normalize_address(text: str) -> str:
    text = re.sub(r'[（(][^）)]*[）)]', '', text or '')
    for prefix in PREFIXES:
        text = text.replace(prefix, '')
    text = re.sub(r'[\s,，、]', '', text)
    return text


def address_match(ours: str, amap: str) -> str:
    a, b = normalize_address(ours), normalize_address(amap)
    if not a or not b:
        return '不可核验'
    if a == b or a in b or b in a:
        return '一致'
    # 门牌号 + 路名同时出现视为一致（高德常省略区/街道前缀）
    num_ours = set(re.findall(r'(\d+号|\d+弄|\d+-\d+)', a))
    num_amap = set(re.findall(r'(\d+号|\d+弄|\d+-\d+)', b))
    road_ours = set(re.findall(r'([\u4e00-\u9fa5]{2,}(?:路|街|巷|弄|桥|道|园))', a))
    road_amap = set(re.findall(r'([\u4e00-\u9fa5]{2,}(?:路|街|巷|弄|桥|道|园))', b))
    if num_ours & num_amap and road_ours & road_amap:
        return '部分一致'
    # “界泾桥弄33号”与“界泾桥界泾弄33号”一类的同址写法
    core_ours = set(re.findall(r'([\u4e00-\u9fa5]{2,6}\d+号?)', a))
    core_amap = set(re.findall(r'([\u4e00-\u9fa5]{2,6}\d+号?)', b))
    if num_ours & num_amap and any(
            x in y or y in x for x in core_ours for y in core_amap):
        return '部分一致'
    return '不一致'


def parse_amap_hours(text: str):
    text = text or ''
    if not text:
        return None
    if '24小时' in text or '00:00-24:00' in text:
        return [('00:00', '24:00')]
    pairs = re.findall(r'(\d{1,2}:\d{2})\s*[-~至]\s*(\d{1,2}:\d{2})', text)
    if not pairs:
        return None
    result = []
    for start, end in pairs:
        result.append((start.zfill(5), end.zfill(5)))
    return result


def ours_hours(shop: dict):
    result = []
    for period in shop.get('hours') or []:
        result.append((period['open'].zfill(5), period['close'].zfill(5)))
    return result


def minutes(text: str) -> int:
    hour, minute = map(int, text.split(':'))
    return hour * 60 + minute


def hours_match(ours, amap) -> tuple[str, str]:
    if not amap:
        return '不可核验', '高德无营业时间'
    if not ours:
        return '不可核验', '本店无 hours'
    a = {(minutes(s), minutes(e)) for s, e in ours}
    b = {(minutes(s), minutes(e)) for s, e in amap}
    if a == b:
        return '一致', ''
    # 允许两端各 30 分钟误差
    for s1, e1 in a:
        for s2, e2 in b:
            if abs(s1 - s2) <= 30 and abs(e1 - e2) <= 30:
                return '部分一致', f'高德 {amap}'
    return '不一致', f'高德 {amap}；本店 {sorted(a)}'


def dish_evidence(shop: dict, evidence: list[dict]) -> tuple[str, str]:
    dishes = [d for d in shop.get('signature_dishes') or [] if len(d) >= 2]
    if not dishes:
        return '不可核验', '无招牌菜字段'
    corpus = []
    for item in evidence:
        if item.get('target_id') == shop['id']:
            corpus.append(item.get('quote') or '')
            corpus.append(item.get('source_title') or '')
    text = ' '.join(corpus)
    for dish in dishes:
        if dish in text:
            return '一致', f'引文含“{dish}”'
        # 允许高德/平台使用更短的菜名（如“蟹粉面”对应“蟹粉银丝面”）
        for length in range(len(dish) - 1, 1, -1):
            for start in range(0, len(dish) - length + 1):
                fragment = dish[start:start + length]
                if len(fragment) >= 3 and fragment in text:
                    return '部分一致', f'引文含“{fragment}”'
    return '不可核验', '已有证据未出现招牌菜名'


def price_match(ours, cost) -> tuple[str, str]:
    if cost in (None, '', []) or ours in (None, 0):
        return '不可核验', '高德无人均或本店无价格'
    try:
        amap = float(cost)
        own = float(ours)
    except (TypeError, ValueError):
        return '不可核验', '人均无法解析'
    diff = abs(amap - own)
    if diff <= max(10.0, own * 0.2):
        return '一致', f'差 {diff:g} 元'
    return '不一致', f'高德 {amap:g} 元，本店 {own:g} 元，差 {diff:g} 元'


def query_amap(keyword: str, key: str, typed: bool = True) -> dict:
    params = {
        'keywords': keyword, 'city': '无锡', 'offset': 10,
        'page': 1, 'extensions': 'all', 'key': key,
    }
    if typed:
        params['types'] = '050000'
    with urllib.request.urlopen(f'{AMAP_URL}?{urllib.parse.urlencode(params)}', timeout=20) as response:
        return json.loads(response.read().decode('utf-8'))


def pick_poi(shop: dict, payload: dict) -> tuple[dict | None, float, float]:
    """返回（POI, 名称重叠, 距离）。名称重叠低或距离过远时不认作同一门店。"""
    pois = payload.get('pois') or []
    best = None
    for poi in pois:
        try:
            lng, lat = [float(x) for x in poi['location'].split(',')]
        except (KeyError, ValueError):
            continue
        distance = haversine(shop['lng'], shop['lat'], lng, lat)
        name = poi.get('name') or ''
        left, right = set(clean_name(shop['name'])), set(clean_name(name))
        overlap = len(left & right) / max(1, len(left | right))
        if overlap < 0.34 or distance > 1000:
            continue
        if distance > 300 and overlap < 0.6:
            continue
        score = overlap - distance / 10000
        if best is None or score > best[0]:
            best = (score, overlap, distance, poi)
    if best is None:
        return None, 0.0, 0.0
    return best[3], best[1], best[2]


def fetch_poi(shop: dict, key: str, cache: dict, refresh: bool) -> tuple[dict | None, str]:
    brand = shop['name'].split('（')[0].split('(')[0]
    candidates = [
        (clean_name(shop['name']), True),
        (brand, True),
        (f'{brand} 无锡', False),
        (clean_name(shop['name']), False),
    ]
    for keyword, typed in dict.fromkeys(candidates):
        if not keyword:
            continue
        cache_key = f'{"t" if typed else "all"}:{keyword}'
        if not refresh and cache_key in cache:
            payload = cache[cache_key]
        else:
            payload = query_amap(keyword, key, typed)
            cache[cache_key] = payload
            time.sleep(0.35)
        poi, overlap, _ = pick_poi(shop, payload)
        if poi:
            return poi, keyword
    return None, candidates[0][0]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='T33 数据审计')
    parser.add_argument('--no-network', action='store_true')
    parser.add_argument('--refresh', action='store_true')
    args = parser.parse_args(argv)

    raw = DATA.read_bytes()
    data = json.loads(raw.decode('utf-8'))
    shops = data['shops']
    a_shops = [s for s in shops if s.get('data_level') == 'A']
    b_shops = sorted((s for s in shops if s.get('data_level') == 'B'), key=lambda s: s['id'])
    b_sample_size = math.ceil(len(b_shops) * 0.2)
    b_sample = random.Random(SEED).sample(b_shops, b_sample_size)
    sample = sorted(a_shops + b_sample, key=lambda s: s['id'])

    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / 'sample.csv').open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.writer(handle)
        writer.writerow(['shop_id', 'name', 'level', 'sample_group', 'sampling_note'])
        for shop in sample:
            group = 'A全查' if shop in a_shops else 'B抽20%'
            note = (f'B级{len(b_shops)}家按固定种子{SEED}随机抽{b_sample_size}家'
                    f'（{b_sample_size}/{len(b_shops)}={b_sample_size/len(b_shops):.1%}）'
                    if group != 'A全查' else 'A级34家全部')
            writer.writerow([shop['id'], shop['name'], shop['data_level'], group, note])

    cache_path = OUT / 'amap_cache.json'
    cache = json.loads(cache_path.read_text(encoding='utf-8')) if cache_path.exists() else {}
    key = '' if args.no_network else read_key()
    rows = []
    raw_map = {}
    for index, shop in enumerate(sample, 1):
        poi = None
        keyword = clean_name(shop['name'])
        error = ''
        if args.no_network:
            payload = cache.get(f't:{keyword}') or cache.get(keyword) or {}
            poi = pick_poi(shop, payload)[0]
        else:
            try:
                poi, keyword = fetch_poi(shop, key, cache, args.refresh)
            except (urllib.error.URLError, TimeoutError, ValueError) as exc:
                error = f'{type(exc).__name__}: {exc}'
        evidence = data['evidence']
        record = {
            'shop_id': shop['id'], 'level': shop['data_level'], 'name': shop['name'],
            'amap_name': (poi or {}).get('name', ''),
            'amap_address': (poi or {}).get('address', ''),
            'amap_lng': '', 'amap_lat': '', 'distance_m': '',
            'amap_hours': '', 'amap_cost': '', 'query_keyword': keyword, 'error': error,
        }
        if poi:
            try:
                lng, lat = [float(x) for x in poi['location'].split(',')]
                record['amap_lng'], record['amap_lat'] = lng, lat
                record['distance_m'] = haversine(shop['lng'], shop['lat'], lng, lat)
            except (KeyError, ValueError):
                pass
            biz = poi.get('biz_ext') or {}
            if isinstance(biz, list):
                biz = biz[0] if biz else {}
            record['amap_hours'] = biz.get('open_time') or biz.get('opentime2') or ''
            record['amap_cost'] = biz.get('cost') or ''
            raw_map[shop['id']] = {
                'poi_id': poi.get('id'), 'name': poi.get('name'),
                'address': poi.get('address'), 'location': poi.get('location'),
                'tel': poi.get('tel'), 'type': poi.get('type'), 'biz_ext': biz,
            }
        address_verdict = address_match(shop.get('address', ''), record['amap_address'])
        hours_verdict, hours_note = hours_match(ours_hours(shop), parse_amap_hours(record['amap_hours']))
        dish_verdict, dish_note = dish_evidence(shop, evidence)
        price_verdict, price_note = price_match(shop.get('avg_price'), record['amap_cost'])
        record.update({
            'ours_address': shop.get('address', ''), 'address_verdict': address_verdict,
            'ours_hours': shop.get('hours_label', ''), 'hours_verdict': hours_verdict,
            'hours_note': hours_note,
            'ours_dishes': ' / '.join(shop.get('signature_dishes') or []),
            'dish_verdict': dish_verdict, 'dish_note': dish_note,
            'ours_price': shop.get('avg_price', ''), 'price_verdict': price_verdict,
            'price_note': price_note,
        })
        rows.append(record)
        print(f'[{index:02d}/{len(sample)}] {shop["id"]} {shop["name"][:18]} '
              f'addr={address_verdict} hours={hours_verdict} dish={dish_verdict} price={price_verdict}',
              flush=True)

    cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding='utf-8')
    (OUT / 'amap_raw.json').write_text(json.dumps(raw_map, ensure_ascii=False, indent=1), encoding='utf-8')

    fields = [
        ('address', '地址', 'address_verdict', 'ours_address', 'amap_address'),
        ('hours', '营业', 'hours_verdict', 'ours_hours', 'amap_hours'),
        ('signature', '招牌', 'dish_verdict', 'ours_dishes', 'dish_note'),
        ('price', '人均', 'price_verdict', 'ours_price', 'amap_cost'),
    ]
    columns = ['shop_id', 'level', 'name', 'amap_name', 'distance_m', 'amap_lng', 'amap_lat', 'error']
    for key, label, *_ in fields:
        columns += [f'{key}_ours', f'{key}_amap', f'{key}_verdict', f'{key}_note']
    with (OUT / 'audit_results.csv').open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.writer(handle)
        writer.writerow(columns)
        for row in rows:
            line = [row['shop_id'], row['level'], row['name'], row['amap_name'],
                    row['distance_m'], row['amap_lng'], row['amap_lat'], row['error']]
            for key, label, verdict_key, ours_key, amap_key in fields:
                note_key = {'hours': 'hours_note', 'signature': 'dish_note', 'price': 'price_note'}.get(key, '')
                note = row.get(note_key, '') if note_key else ''
                line += [row.get(ours_key, ''), row.get(amap_key, ''), row.get(verdict_key, ''), note]
            writer.writerow(line)

    summary = {'audit_at': AUDIT_AT, 'data_path': 'data/candidates.json',
               'data_sha256': hashlib.sha256(raw).hexdigest(),
               'shops_total': len(shops), 'sample_total': len(sample),
               'a_total': len(a_shops), 'b_total': len(b_shops),
               'b_sampled': b_sample_size, 'b_ratio': round(b_sample_size / len(b_shops), 4),
               'seed': SEED, 'fields': {}, 'shop_level': {}}
    for key, label, verdict_key, *_ in fields:
        counts = {'一致': 0, '部分一致': 0, '不一致': 0, '不可核验': 0}
        for row in rows:
            counts[row[verdict_key]] = counts.get(row[verdict_key], 0) + 1
        checked = counts['一致'] + counts['部分一致'] + counts['不一致']
        strict = counts['一致'] / checked if checked else None
        inclusive = (counts['一致'] + counts['部分一致']) / checked if checked else None
        summary['fields'][key] = {
            'label': label, **counts, 'checked': checked,
            'strict_accuracy': round(strict, 4) if strict is not None else None,
            'inclusive_accuracy': round(inclusive, 4) if inclusive is not None else None,
            'coverage': round(checked / len(rows), 4) if rows else None,
        }
    for level in ('A', 'B'):
        subset = [r for r in rows if r['level'] == level]
        four_ok = sum(1 for r in subset if all(
            r[v] == '一致' for _, _, v, *_ in fields))
        no_error = sum(1 for r in subset if all(
            r[v] != '不一致' for _, _, v, *_ in fields))
        summary['shop_level'][level] = {
            'shops': len(subset), 'four_fields_strict_ok': four_ok,
            'no_contradiction': no_error,
        }
    (OUT / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')

    print('\n== 汇总 ==')
    for key, value in summary['fields'].items():
        print(f'{value["label"]}: 严格 {value["strict_accuracy"]} / 含部分 {value["inclusive_accuracy"]} '
              f'（可核验 {value["checked"]}/{len(rows)}，不可核验 {value["不可核验"]}）')
    print(f'A 级四项全一致 {summary["shop_level"]["A"]["four_fields_strict_ok"]}/{summary["shop_level"]["A"]["shops"]}，'
          f'无矛盾 {summary["shop_level"]["A"]["no_contradiction"]}/{summary["shop_level"]["A"]["shops"]}；'
          f'B 级抽检四项全一致 {summary["shop_level"]["B"]["four_fields_strict_ok"]}/{summary["shop_level"]["B"]["shops"]}，'
          f'无矛盾 {summary["shop_level"]["B"]["no_contradiction"]}/{summary["shop_level"]["B"]["shops"]}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
