"""Pure, deterministic recommendation and time-budgeted round-trip planning."""
import os
import re
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from math import asin, ceil, cos, radians, sin, sqrt

from .schema import (ALLERGENS, COORDINATE_SYSTEM, DEFAULT_STRONG_SOURCE_TYPES,
                     EVIDENCE_MAX_AGE_DAYS, TIMEZONE)

STRONG_SOURCES = tuple(s.strip() for s in os.environ.get(
    'YEWUXI_STRONG_SOURCES', ','.join(DEFAULT_STRONG_SOURCE_TYPES)).split(',') if s.strip())

TZ = timezone(timedelta(hours=8))
DEMO_AT = '2026-11-23T22:30:00+08:00'
POLICY = {'timezone': TIMEZONE, 'coordinate_system': COORDINATE_SYSTEM,
          'walk_factor': 1.3, 'walk_speed_m_per_min': 70,
          'evidence_max_age_days': EVIDENCE_MAX_AGE_DAYS, 'ranking_version': '1.0',
          'strong_source_types': STRONG_SOURCES,
          'weights': {'quality': .40, 'distance': .10, 'value': .22, 'heritage': .18, 'night': .10},
          'rating_floor': 2.5, 'rating_span': 2.5, 'rating_unknown': .45,
          'chain_penalty': .65, 'ladder_level_a_ratio': .35}

# 无特色连锁：口碑再高也不该压过本地老店，打分时整体打折（只影响排序，不影响准入）。
FEATURELESS_PATTERN = re.compile(
    '蜜雪|星巴克|肯德基|麦当劳|瑞幸|茶百道|古茗|沪上阿姨|一点点|CoCo|喜茶|奈雪|华莱士|正新|绝味|'
    '张亮|杨国福|沙县|兰州拉面|库迪|挪瓦|甜啦啦|益禾堂|书亦|七分甜|茶颜|罗森|全家|便利蜂')


def quality_factor(shop):
    """口碑因子：平台评分归一化；缺失取中性值；连锁品牌打折。"""
    rating = shop.get('rating')
    floor, span = POLICY['rating_floor'], POLICY['rating_span']
    if not isinstance(rating, (int, float)):
        base = POLICY['rating_unknown']
    else:
        base = min(1.0, max(0.0, (float(rating) - floor) / span))
    if FEATURELESS_PATTERN.search(shop.get('name', '') or ''):
        base *= POLICY['chain_penalty']
    return base
DISCLAIMER = '2 片区范围冻结档案：清名桥—南长街、崇安寺—南禅寺，共 40 家。全部商户、酒店与证据均为合成数据，不代表真实门店；距离为直线换算的步行估算，非导航；营业信息非实时状态。'


def parse_at(value):
    try:
        at = datetime.fromisoformat(value)
        if at.tzinfo is None:
            raise ValueError()
        return at.astimezone(TZ)
    except (ValueError, TypeError):
        raise ValueError('时间须为带时区的 ISO8601，例如 2026-11-23T22:30:00+08:00') from None


@dataclass(frozen=True)
class Query:
    hotel_id: str = 'H01'
    at: datetime = None
    budget: float = 40
    max_walk_minutes: int = 15
    family: bool = False
    avoid: tuple = ()
    category: str = ''
    q: str = ''
    area_id: str = ''
    limit: int = 10
    duration: int = 60

    @classmethod
    def from_params(cls, params, data):
        allowed = {'hotel_id', 'at', 'budget', 'max_walk_minutes', 'family', 'avoid', 'category', 'q', 'area_id', 'limit', 'duration'}
        if set(params) - allowed:
            raise ValueError('存在未知筛选参数')
        # 数据集可在顶层声明自己的默认预算/步行/时长；旧 demo/frozen 无此字段时沿用 40/15/60。
        defaults = data.get('defaults') if isinstance(data.get('defaults'), dict) else {}
        def number(key, default, low, high, integer=False):
            try:
                v = int(params.get(key, default)) if integer else float(params.get(key, default))
                if not low <= v <= high:
                    raise ValueError()
                return v
            except (ValueError, TypeError, OverflowError):
                raise ValueError(f'{key} 须在 {low} 至 {high} 之间') from None
        hotel_id = params.get('hotel_id', 'H01')
        if not any(h['id'] == hotel_id for h in data['hotels']):
            raise ValueError('酒店不存在')
        family = params.get('family', 'false')
        if family not in ('true', 'false'):
            raise ValueError('family 须为 true 或 false')
        avoid = tuple(sorted(set(filter(None, params.get('avoid', '').split(',')))))
        if set(avoid) - set(ALLERGENS):
            raise ValueError('存在未知忌口选项')
        area = params.get('area_id', '')
        if area and area not in {a['id'] for a in data['areas']}:
            raise ValueError('片区不存在')
        category = params.get('category', '')
        if category and category not in {s['category'] for s in data['shops']}:
            raise ValueError('类别不存在')
        if len(params.get('q', '')) > 100:
            raise ValueError('搜索词至多100字')
        return cls(hotel_id=hotel_id, at=parse_at(params.get('at') or data.get('demo_at') or DEMO_AT),
                   budget=number('budget', defaults.get('budget', 40), 1, 1000),
                   max_walk_minutes=number('max_walk_minutes', defaults.get('max_walk_minutes', 15), 1, 60, True),
                   family=family == 'true', avoid=avoid, category=category,
                   q=params.get('q', '').strip(), area_id=area,
                   limit=number('limit', 10, 1, 50, True),
                   duration=number('duration', defaults.get('duration', 60), 20, 120, True))

    def public(self):
        return {**self.__dict__, 'at': self.at.isoformat(), 'avoid': list(self.avoid)}


def distance_m(a, b):
    lat1, lat2 = radians(a['lat']), radians(b['lat'])
    dlat, dlng = lat2 - lat1, radians(b['lng'] - a['lng'])
    x = sin(dlat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(dlng / 2) ** 2
    return 6371000 * 2 * asin(min(1, sqrt(x)))


def walk(a, b):
    straight = distance_m(a, b)
    estimated = straight * POLICY['walk_factor']
    return round(straight), ceil(estimated), ceil(estimated / POLICY['walk_speed_m_per_min'])


def minute(text):
    h, m = map(int, text.split(':'))
    return h * 60 + m


def service_window(shop, arrival, stay):
    """Intervals belong to opening weekday; previous day handles midnight rollover."""
    local = arrival.astimezone(TZ)
    matches = []
    for offset in (-1, 0):
        day = local.date() + timedelta(days=offset)
        start_day = datetime.combine(day, datetime.min.time(), TZ)
        for period in shop.get('hours', []):
            if day.weekday() not in period['days']:
                continue
            start, end = minute(period['open']), minute(period['close'])
            if start == end:
                continue
            if end < start:
                end += 1440
            opens = start_day + timedelta(minutes=start)
            closes = start_day + timedelta(minutes=end)
            if opens <= local < closes and local + timedelta(minutes=stay) <= closes:
                matches.append(closes)
    return max(matches) if matches else None


def valid_evidence(data, shop, at, valid_through=None):
    """A conservative conflict rule: any fresh negative/uncertain signal vetoes."""
    relevant = []
    for e in data['evidence']:
        if e['target_id'] != shop['id'] or e['field'] != 'hours':
            continue
        observed, expiry = parse_at(e['observed_at']), parse_at(e['expires_at'])
        cap = min(expiry, observed + timedelta(days=POLICY['evidence_max_age_days']))
        if observed <= at < cap:
            relevant.append((e, cap))
    if any(e['result'] in ('closed', 'uncertain') for e, _ in relevant):
        return None
    strong = [(e, cap) for e, cap in relevant
              if e['result'] == 'supports' and e['source_type'] in STRONG_SOURCES
              and (valid_through is None or valid_through < cap)]
    if not strong:
        return None
    return [e['id'] for e, _ in strong], min(cap for _, cap in strong)


def eligible(data, shop, query, origin=None, departure=None):
    if shop.get('data_level') != 'A':
        return None, '非A级数据'
    if shop.get('temporarily_closed'):
        return None, '暂停营业'
    if query.area_id and shop['area_id'] != query.area_id:
        return None, '片区不符'
    if query.category and shop['category'] != query.category:
        return None, '类别不符'
    if query.q and query.q.casefold() not in (shop['name'] + ' '.join(shop['signature_dishes'])).casefold():
        return None, '关键词不符'
    price = shop.get('avg_price')
    if price is None or price > query.budget:
        return None, '预算不符或未知'
    if query.family and not (shop.get('kid_friendly') is True and shop.get('seating') is True and shop.get('spicy') is False):
        return None, '亲子条件不符或未知'
    if query.avoid and (shop.get('allergens') is None or set(query.avoid).intersection(shop['allergens'])):
        return None, '忌口冲突或信息未知'
    if origin is None:
        origin = next(h for h in data['hotels'] if h['id'] == query.hotel_id)
    d, estimated, minutes = walk(origin, shop)
    if minutes > query.max_walk_minutes:
        return None, '步行时间超限'
    departure = departure or query.at
    arrival = departure + timedelta(minutes=minutes)
    stay = shop.get('stay_minutes', 20)
    closes = service_window(shop, arrival, stay)
    if closes is None:
        return None, '到店或用餐时段不营业'
    end = arrival + timedelta(minutes=stay)
    evidence = valid_evidence(data, shop, query.at, end)
    if evidence is None:
        return None, '营业证据缺失过期或冲突'
    evidence_ids, fresh_until = evidence
    factors = {'quality': quality_factor(shop), 'distance': max(0, 1 - minutes / query.max_walk_minutes),
               'value': max(0, 1 - price / query.budget),
               'heritage': min(1, (shop.get('heritage_years') or 0) / 30),
               'night': min(1, (closes - end).total_seconds() / 7200)}
    score = round(100 * sum(POLICY['weights'][k] * v for k, v in factors.items()), 2)
    reasons = [f'估算步行 {minutes} 分钟（约 {estimated} 米，非导航）',
               f'人均约 {price:g} 元，预算内',
               f'预计 {arrival:%H:%M} 到店，{end:%H:%M} 用餐结束；公示营业至 {closes:%m-%d %H:%M}',
               '招牌：' + '、'.join(shop['signature_dishes']),
               f'营业证据 {len(evidence_ids)} 条，有效至 {fresh_until:%Y-%m-%d %H:%M}（非实时）']
    if query.avoid:
        reasons.append('忌口基于申报字段；交叉接触情况须向商家确认')
    return {'shop': shop, 'score': score, 'score_breakdown': {k: round(v, 4) for k, v in factors.items()},
            'distance_m': d, 'estimated_walk_m': estimated, 'walk_minutes': minutes,
            'arrival_at': arrival.isoformat(), 'service_end_at': end.isoformat(), 'closes_at': closes.isoformat(),
            'reasons': reasons, 'evidence_ids': evidence_ids, 'fresh_until': fresh_until.isoformat()}, None


EMPTY_HINTS = {
    '步行时间超限': '附近步行范围内没有符合项；可放宽步行分钟或更换酒店。',
    '到店或用餐时段不营业': '该时段可完成用餐的店不足；可提前或延后到店时间。',
    '预算不符或未知': '该预算内没有符合条件的 A 级店；可提高预算或减少人数。',
    '类别不符': '该片区没有所选品类的 A 级店；可换品类或不限品类。',
    '亲子条件不符或未知': '亲子/座位/辣度字段未核验或不满足；可取消亲子筛选。',
    '忌口冲突或信息未知': '忌口字段未知或冲突；可取消忌口或向商家确认。',
    '营业证据缺失过期或冲突': '营业证据不足或已过期；可换查询时间。',
    '关键词不符': '没有匹配该关键词的店；可换店名或菜名。',
    '片区不符': '该片区没有符合条件的店；可切换片区或不限片区。',
    '暂停营业': '符合条件的店暂停营业；可换时间或其他店。',
}


def empty_reason(excluded):
    """用最主要的可操作排除原因替换固定句；不把“非A级数据”当作用户问题。"""
    relevant = {k: v for k, v in excluded.items() if k != '非A级数据'}
    if not relevant:
        return '没有符合全部条件且营业证据有效的店铺；可调整时间、预算或距离。'
    reason, count = max(relevant.items(), key=lambda item: item[1])
    hint = EMPTY_HINTS.get(reason)
    if not hint:
        return '没有符合全部条件且营业证据有效的店铺；可调整时间、预算或距离。'
    return f'没有符合全部条件的店铺（主要排除原因：{reason}，{count} 家）；{hint}'


def recommend(data, query, max_walk_m=None, candidate_ids=None):
    items, excluded = [], {}
    for shop in data['shops']:
        if candidate_ids is not None and shop['id'] not in candidate_ids:
            continue
        item, reason = eligible(data, shop, query)
        if item and max_walk_m is not None and item['estimated_walk_m'] > max_walk_m:
            item, reason = None, '超出酒店周边1公里估算步行距离'
        if item:
            items.append(item)
        else:
            excluded[reason] = excluded.get(reason, 0) + 1
    items.sort(key=lambda item: (-item['score'], item['shop']['id']))
    return {'items': items[:query.limit], 'total': len(items), 'excluded': excluded,
            'query': query.public(), 'empty_reason': None if items else empty_reason(excluded), 'mode': data.get('mode', 'demo')}


def plan_route(data, query):
    hotel = next(h for h in data['hotels'] if h['id'] == query.hotel_id)
    # Enumerate up to two food stops (O(n²)); compare coverage, then deterministic scores.
    best = None
    for shop in data['shops']:
        first, _ = eligible(data, shop, query)
        if not first:
            continue
        candidates = [[first]]
        for second_shop in data['shops']:
            if second_shop['id'] == shop['id']:
                continue
            remaining = query.budget - shop['avg_price']
            if remaining <= 0:
                continue
            second, _ = eligible(data, second_shop, replace(query, budget=remaining),
                                 origin=shop, departure=parse_at(first['service_end_at']))
            if second:
                candidates.append([first, second])
        for path in candidates:
            last = path[-1]
            _, return_m, return_minutes = walk(last['shop'], hotel)
            if return_minutes > query.max_walk_minutes:
                continue
            finish = parse_at(last['service_end_at']) + timedelta(minutes=return_minutes)
            total = ceil((finish - query.at).total_seconds() / 60)
            if total > query.duration:
                continue
            key = (len(path), sum(p['score'] for p in path), -total)
            if best is None or key > best[0]:
                best = (key, path, total, return_m, return_minutes, finish)
    if best is None:
        return {'route': None, 'empty_reason': '没有能在时限和总预算内完成用餐并返回酒店的路线。', 'mode': data.get('mode', 'demo')}
    _, path, total, return_m, return_minutes, finish = best
    def stop(entity, type_, arrival, departure, walk_minutes, stay):
        return {'type': type_, 'id': entity['id'], 'name': entity['name'], 'lng': entity['lng'], 'lat': entity['lat'],
                'arrival_at': arrival, 'departure_at': departure, 'walk_minutes': walk_minutes, 'stay_minutes': stay}
    stops = [stop(hotel, 'hotel', query.at.isoformat(), query.at.isoformat(), 0, 0)]
    for item in path:
        stops.append(stop(item['shop'], 'shop', item['arrival_at'], item['service_end_at'],
                          item['walk_minutes'], item['shop'].get('stay_minutes', 20)))
    stops.append(stop(hotel, 'hotel', finish.isoformat(), finish.isoformat(), return_minutes, 0))
    cost = sum(p['shop']['avg_price'] for p in path)
    title = '放下行李，去吃一口夜无锡'
    text = f'【夜无锡·演示路线】{query.at:%Y-%m-%d %H:%M}\n' + '\n'.join(
        f'{parse_at(s["arrival_at"]):%H:%M} {s["name"]}（步行约{s["walk_minutes"]}分钟，停留{s["stay_minutes"]}分钟）' for s in stops)
    text += f'\n全程约{total}分钟，人均合计约{cost:g}元。步行估算非导航，营业非实时。'
    route = {'id': 'route-' + '-'.join(p['shop']['id'] for p in path), 'title': title, 'hotel_id': hotel['id'],
             'stops': stops, 'total_minutes': total,
             'total_estimated_walk_m': sum(p['estimated_walk_m'] for p in path) + return_m,
             'estimated_cost': cost, 'return_at': finish.isoformat(), 'share_text': text,
             'warnings': ['演示路线仅供功能参考', '距离按直线×1.3估算，桥梁、路网、过街等待未计入；非导航',
                          '预算按人均字段累加，不含住宿交通；实际营业与菜品情况需再次确认']}
    return {'route': route, 'empty_reason': None, 'mode': data.get('mode', 'demo')}
