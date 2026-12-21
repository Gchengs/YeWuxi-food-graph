"""Pure, deterministic recommendation and time-budgeted round-trip planning."""
import os
import re
from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from math import asin, ceil, cos, radians, sin, sqrt

from .lexicon import SORT_KEYS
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
          'weights': {'quality': .36, 'distance': .10, 'value': .20, 'heritage': .16, 'night': .10, 'hotel': .08},
          'rating_floor': 2.5, 'rating_span': 2.5, 'rating_unknown': .45,
          'chain_penalty': .65, 'ladder_level_a_ratio': .35}

# 折返惩罚：绕行系数 = 实际分段步行 / 两段径向距离之和，1.0 表示最顺路。
# 两站路线若一东一西会接近 2.0，按每 0.1 扣 1.2 分（上限约 12 分），只影响选路，不改变硬约束。
BACKTRACK_WEIGHT = 12.0
BACKTRACK_BASE_RATIO = 1.0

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
    avoid: tuple = ()
    category: str = ''
    q: str = ''
    area_id: str = ''
    limit: int = 10
    duration: int = 60
    origin_lng: float = None
    origin_lat: float = None
    origin_name: str = ''
    sort: str = 'score'

    @classmethod
    def from_params(cls, params, data):
        allowed = {'hotel_id', 'at', 'budget', 'max_walk_minutes', 'avoid', 'category', 'q', 'area_id', 'limit', 'duration',
                   'origin_lng', 'origin_lat', 'origin_name', 'sort'}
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
        # 定位起点：自动/手动定位后以「我的位置」代替酒店作为步行起点；两者必须同时给出。
        has_lng, has_lat = 'origin_lng' in params, 'origin_lat' in params
        if has_lng != has_lat:
            raise ValueError('定位起点需要同时提供经纬度')
        origin_lng = number('origin_lng', 0, 119.0, 122.5) if has_lng else None
        origin_lat = number('origin_lat', 0, 30.5, 33.0) if has_lat else None
        origin_name = params.get('origin_name', '').strip()[:40]
        if origin_lng is not None and not origin_name:
            origin_name = '我的位置'
        sort = params.get('sort', 'score').strip() or 'score'
        if sort not in SORT_KEYS:
            raise ValueError('排序方式不存在')
        return cls(hotel_id=hotel_id, at=parse_at(params.get('at') or data.get('demo_at') or DEMO_AT),
                   budget=number('budget', defaults.get('budget', 40), 1, 1000),
                   max_walk_minutes=number('max_walk_minutes', defaults.get('max_walk_minutes', 15), 1, 60, True),
                   avoid=avoid, category=category,
                   q=params.get('q', '').strip(), area_id=area,
                   limit=number('limit', 10, 1, 50, True),
                   duration=number('duration', defaults.get('duration', 60), 20, 120, True),
                   origin_lng=origin_lng, origin_lat=origin_lat, origin_name=origin_name, sort=sort)

    def public(self):
        return {**self.__dict__, 'at': self.at.isoformat(), 'avoid': list(self.avoid)}

    def origin(self, hotel=None):
        """步行起点：已定位时用「我的位置」，否则回落到酒店锚点。"""
        if self.origin_lng is None or self.origin_lat is None:
            return hotel
        return {'id': 'ME', 'name': self.origin_name or '我的位置', 'lng': self.origin_lng, 'lat': self.origin_lat}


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


def _snapshot_shift(data, at, valid_through=None):
    """真实快照超出证据有效期后的周规律推演偏移。

    12/05 采集的快照证据只覆盖到 12/12；用户在更晚日期选择「现在出发」时，营业时段仍按
    用户所选日期的星期与钟点计算，证据新鲜度则按同星期几、且快照证据真正覆盖到的那个
    参考日核对，避免所有店都被误判过期。参考日不是「窗口里第一个同星期几」——那会落到
    11/30，早于 12/05 的观察时间；这里按「该日此刻仍新鲜的营业证据条数」取最多的一天。
    只对 mode=real 的当前数据生效；历史/演示数据与快照有效期内的查询完全保持原逻辑。
    """
    if data.get('mode') != 'real':
        return timedelta(0)
    evidence = [e for e in data.get('evidence', []) if e.get('field') == 'hours']
    if not evidence:
        return timedelta(0)
    try:
        windows = [(parse_at(e['observed_at']).astimezone(TZ), parse_at(e['expires_at']).astimezone(TZ))
                   for e in evidence]
    except (KeyError, ValueError):
        return timedelta(0)
    earliest = min(observed for observed, _ in windows)
    latest = max(expires for _, expires in windows)
    local = at.astimezone(TZ)
    if local < latest:
        return timedelta(0)
    # 推演窗口最多到快照基准后 30 天（与证据最大允许年龄同一口径）；再远的日期按证据过期处理。
    demo_at = parse_at(data.get('demo_at') or DEMO_AT)
    if local > demo_at + timedelta(days=POLICY['evidence_max_age_days']):
        return timedelta(0)
    duration = (valid_through - at) if valid_through is not None else timedelta(0)
    day = earliest.date()
    end_day = latest.date()
    best_shift = None
    best_fresh = 0
    while day <= end_day:
        if day.weekday() == local.weekday():
            candidate = local.replace(year=day.year, month=day.month, day=day.day)
            fresh = sum(1 for observed, expires in windows
                        if observed <= candidate and candidate + duration < expires)
            if fresh > best_fresh:
                best_fresh = fresh
                best_shift = candidate - local
        day += timedelta(days=1)
    return best_shift if best_fresh else timedelta(0)


def valid_evidence(data, shop, at, valid_through=None):
    """A conservative conflict rule: any fresh negative/uncertain signal vetoes."""
    shift = _snapshot_shift(data, at, valid_through)
    evidence_at = at + shift
    evidence_through = (valid_through + shift) if valid_through is not None else None
    relevant = []
    for e in data['evidence']:
        if e['target_id'] != shop['id'] or e['field'] != 'hours':
            continue
        observed, expiry = parse_at(e['observed_at']), parse_at(e['expires_at'])
        cap = min(expiry, observed + timedelta(days=POLICY['evidence_max_age_days']))
        if observed <= evidence_at < cap:
            relevant.append((e, cap))
    if any(e['result'] in ('closed', 'uncertain') for e, _ in relevant):
        return None
    strong = [(e, cap) for e, cap in relevant
              if e['result'] == 'supports' and e['source_type'] in STRONG_SOURCES
              and (evidence_through is None or evidence_through < cap)]
    if not strong:
        return None
    # fresh_until 映射回用户选择的真实时间轴，避免页面上出现「12/20 出发、证据有效至 12/12」。
    return [e['id'] for e, _ in strong], min(cap for _, cap in strong) - shift


def hotel_link(data, shop, hotel_id):
    """酒店关联：数据集里已核验的 near_hotel 关系（head=酒店，tail=店铺），返回证据编号列表。"""
    for relation in data.get('relations', []):
        if relation['relation'] == 'near_hotel' and relation['head_id'] == hotel_id and relation['tail_id'] == shop['id']:
            return list(relation.get('evidence_ids') or [])
    return []


def return_leg(shop, hotel):
    """吃完回酒店那一段：与去程同一套直线×1.3 估算口径，非导航。"""
    d, estimated, minutes = walk(shop, hotel)
    return {'distance_m': d, 'estimated_walk_m': estimated, 'walk_minutes': minutes}


def hotel_factor(link_ids, return_minutes, max_walk_minutes):
    """酒店关联因子（0..1）：六成看是否有已核验的邻近关系，四成看返程步行是否从容。"""
    linked = 1.0 if link_ids else 0.0
    ease = max(0.0, 1 - return_minutes / (2 * max(1, max_walk_minutes)))
    return 0.6 * linked + 0.4 * ease


def hotel_reason(link_ids, back, anchored=False, anchor_name=''):
    if anchored:
        return (f'起点：{anchor_name}（定位起点，与入住酒店无关）；'
                f'吃完回起点估算步行 {back["walk_minutes"]} 分钟（约 {back["estimated_walk_m"]} 米，非导航）')
    linked_text = (f'已核验邻近当前入住酒店（证据 {"、".join(link_ids)}）' if link_ids
                   else '未登记与当前入住酒店的邻近关系')
    return (f'酒店关联：{linked_text}；吃完返酒店估算步行 {back["walk_minutes"]} 分钟'
            f'（约 {back["estimated_walk_m"]} 米，非导航）')


def _anchor(data, query, origin=None):
    """返回 (步行起点, 是否以用户定位为起点)。

    段内起点（路线第二站从第一站出发）不算定位起点，酒店关联因子保持原口径，
    以免改动既有路线打分；只有用户真的按「我的位置」出发时，才不再引用他没住的酒店。
    """
    hotel = next(h for h in data['hotels'] if h['id'] == query.hotel_id)
    if origin is not None:
        return origin, False
    return query.origin(hotel), query.origin_lng is not None


def sort_key(item, sort='score'):
    """排序主序：默认按可解释综合分；用户明确要「最近/最便宜/口碑/最晚/最老」时切换。

    硬约束、准入与分数计算都不变，这里只换主序，同分仍按综合分与店铺编号兜底，保证确定性。
    """
    shop = item['shop']
    if sort == 'distance':
        return (item['walk_minutes'], -item['score'], shop['id'])
    if sort == 'price':
        return (shop['avg_price'], -item['score'], shop['id'])
    if sort == 'rating':
        return (-(shop.get('rating') or 0), -item['score'], shop['id'])
    if sort == 'late':
        closes = item.get('closes_at')
        return (-(parse_at(closes).timestamp() if closes else 0), -item['score'], shop['id'])
    if sort == 'heritage':
        return (-(shop.get('heritage_years') or 0), -item['score'], shop['id'])
    return (-item['score'], shop['id'])


def candidate(data, shop, query, origin=None, levels=('A',)):
    """只看用户条件：等级/片区/类别/关键词/预算/忌口/步行。不含营业时段与证据。"""
    if shop.get('data_level') not in levels:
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
    if query.avoid and (shop.get('allergens') is None or set(query.avoid).intersection(shop['allergens'])):
        return None, '忌口冲突或信息未知'
    if origin is None:
        origin = query.origin(next(h for h in data['hotels'] if h['id'] == query.hotel_id))
    d, estimated, minutes = walk(origin, shop)
    if minutes > query.max_walk_minutes:
        return None, '步行时间超限'
    return {'d': d, 'estimated': estimated, 'minutes': minutes, 'price': price}, None


def eligible(data, shop, query, origin=None, departure=None, levels=('A',)):
    base, reason = candidate(data, shop, query, origin, levels)
    if base is None:
        return None, reason
    d, estimated, minutes, price = base['d'], base['estimated'], base['minutes'], base['price']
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
    anchor, user_anchored = _anchor(data, query, origin)
    link_ids = [] if user_anchored else hotel_link(data, shop, query.hotel_id)
    back = return_leg(shop, anchor)
    factors = {'quality': quality_factor(shop), 'distance': max(0, 1 - minutes / query.max_walk_minutes),
               'value': max(0, 1 - price / query.budget),
               'heritage': min(1, (shop.get('heritage_years') or 0) / 30),
               'night': min(1, (closes - end).total_seconds() / 7200),
               'hotel': hotel_factor(link_ids, back['walk_minutes'], query.max_walk_minutes)}
    score = round(100 * sum(POLICY['weights'][k] * v for k, v in factors.items()), 2)
    reasons = [f'估算步行 {minutes} 分钟（约 {estimated} 米，非导航）',
               f'人均约 {price:g} 元，预算内',
               f'预计 {arrival:%H:%M} 到店，{end:%H:%M} 用餐结束；公示营业至 {closes:%m-%d %H:%M}',
               '招牌：' + '、'.join(shop['signature_dishes']),
               hotel_reason(link_ids, back, user_anchored, anchor['name']),
               f'营业证据 {len(evidence_ids)} 条，有效至 {fresh_until:%Y-%m-%d %H:%M}（非实时）']
    if query.avoid:
        reasons.append('忌口基于申报字段；交叉接触情况须向商家确认')
    return {'shop': shop, 'status': 'open', 'score': score, 'score_breakdown': {k: round(v, 4) for k, v in factors.items()},
            'distance_m': d, 'estimated_walk_m': estimated, 'walk_minutes': minutes,
            'arrival_at': arrival.isoformat(), 'service_end_at': end.isoformat(), 'closes_at': closes.isoformat(),
            'hotel_linked': bool(link_ids), 'hotel_link_evidence_ids': link_ids, 'return_to_hotel': back,
            'anchor_name': anchor['name'], 'anchored_on_origin': user_anchored,
            'reasons': reasons, 'evidence_ids': evidence_ids, 'fresh_until': fresh_until.isoformat()}, None


# 符合预算/步行/品类等用户条件、但当前去不了的店：单独列出并标注状态，不混进可去推荐。
UNAVAILABLE_STATUS = {'到店或用餐时段不营业': 'closed', '营业证据缺失过期或冲突': 'stale'}


def unavailable_item(data, shop, query, origin=None, levels=('A',)):
    base, reason = candidate(data, shop, query, origin, levels)
    if base is None:
        return None
    d, estimated, minutes, price = base['d'], base['estimated'], base['minutes'], base['price']
    arrival = query.at + timedelta(minutes=minutes)
    stay = shop.get('stay_minutes', 20)
    end = arrival + timedelta(minutes=stay)
    closes = service_window(shop, arrival, stay)
    if closes is None:
        status, status_reason = 'closed', '到店或用餐时段不营业'
    elif valid_evidence(data, shop, query.at, end) is None:
        status, status_reason = 'stale', '营业证据缺失过期或冲突'
    else:
        return None  # 这家其实可去，不该出现在「不可去」里
    factors = {'quality': quality_factor(shop), 'distance': max(0, 1 - minutes / query.max_walk_minutes),
               'value': max(0, 1 - price / query.budget),
               'heritage': min(1, (shop.get('heritage_years') or 0) / 30), 'night': 0,
               'hotel': hotel_factor([] if _anchor(data, query, origin)[1] else hotel_link(data, shop, query.hotel_id),
                                     return_leg(shop, _anchor(data, query, origin)[0])['walk_minutes'],
                                     query.max_walk_minutes)}
    score = round(100 * sum(POLICY['weights'][k] * v for k, v in factors.items()), 2)
    reasons = [f'估算步行 {minutes} 分钟（约 {estimated} 米，非导航）',
               f'人均约 {price:g} 元，预算内',
               '招牌：' + '、'.join(shop['signature_dishes'])]
    if status == 'closed':
        reasons.append('该时段无法完成用餐：到店或用餐结束已超出公示营业时间')
    else:
        reasons.append('营业证据已过期或存在冲突，无法确认当前是否营业')
    return {'shop': shop, 'status': status, 'status_reason': status_reason, 'score': score,
            'score_breakdown': {k: round(v, 4) for k, v in factors.items()},
            'distance_m': d, 'estimated_walk_m': estimated, 'walk_minutes': minutes,
            'arrival_at': arrival.isoformat(), 'service_end_at': end.isoformat(),
            'closes_at': closes.isoformat() if closes else None,
            'reasons': reasons, 'evidence_ids': [], 'fresh_until': None}



EMPTY_HINTS = {
    '步行时间超限': '附近步行范围内没有符合项；可放宽步行分钟或更换酒店。',
    '到店或用餐时段不营业': '该时段可完成用餐的店不足；可提前或延后到店时间。',
    '预算不符或未知': '该预算内没有符合条件的 A 级店；可提高预算或减少人数。',
    '类别不符': '该片区没有所选品类的 A 级店；可换品类或不限品类。',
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


# 备选池：满足用户条件（预算/步行/品类/忌口/片区/关键词）且此刻营业的 A+B 级店，按综合分排序。
# 打烊与营业证据过期的店一律不进排序结果，只统计家数，供前端说明「已排除」。
POOL_LEVELS = ('A', 'B')

# 排序结果的独立上限：与 limit 解耦，避免「答案 N 家 / 计数 M 家 / 渲染 K 家」同时出现。
CANDIDATE_LIMIT = 50

WEEKDAY_LABELS = ('周一', '周二', '周三', '周四', '周五', '周六', '周日')
NEAR_MISS_LOOKAHEAD_DAYS = 7


def day_periods(shop, day):
    """某一天的全部营业时段，按开始时间排序；跨夜时段的收盘时间落到次日。"""
    start_day = datetime.combine(day, datetime.min.time(), TZ)
    windows = []
    for period in shop.get('hours', []):
        if day.weekday() not in period['days']:
            continue
        start, end = minute(period['open']), minute(period['close'])
        if start == end:
            continue
        if end < start:
            end += 1440
        windows.append((start_day + timedelta(minutes=start), start_day + timedelta(minutes=end)))
    return sorted(windows)


def day_hours(shop, at):
    """查询日当天的营业时段与当天最晚收盘（多时段取 max）。

    必须报「当天」而不是周内最晚：同一 家店周日可能开到更晚，报周内最晚会让人扑空。
    """
    local = at.astimezone(TZ)
    windows = day_periods(shop, local.date())
    if not windows:
        return None, None
    return '、'.join(f'{opens:%H:%M}—{closes:%H:%M}' for opens, closes in windows), max(closes for _, closes in windows)


def next_service_window(shop, at, stay, days=NEAR_MISS_LOOKAHEAD_DAYS):
    """前瞻：按 (day, period) 时间序找第一个还能吃满 `stay` 分钟的窗口。

    不能复用 `service_window`（它只回看 offset in (-1, 0)），也不能只取 max(closes)：
    两段不互相包含（如 10:00—14:00 与 17:00—22:00）时取 max 会报出一个吃不上的窗口。
    """
    local = at.astimezone(TZ)
    for offset in range(0, days + 1):
        for opens, closes in day_periods(shop, local.date() + timedelta(days=offset)):
            begin = max(opens, local)
            if begin + timedelta(minutes=stay) <= closes:
                return begin, closes
    return None


def shop_detail(data, shop_id, query):
    """单店详情：只读字段与证据，供 Agent 的 detail 工具使用；不参与排序与准入。"""
    shop = next((s for s in data['shops'] if s['id'] == shop_id), None)
    if shop is None:
        return None
    anchor, user_anchored = _anchor(data, query)
    d, estimated, minutes = walk(anchor, shop)
    arrival = query.at + timedelta(minutes=minutes)
    stay = shop.get('stay_minutes', 20)
    end = arrival + timedelta(minutes=stay)
    closes = service_window(shop, arrival, stay)
    evidence = valid_evidence(data, shop, query.at, end)
    day_label, latest = day_hours(shop, query.at)
    next_window = None
    if closes is None:
        window = next_service_window(shop, query.at, stay)
        if window:
            begin, close = window
            next_window = {'begin': begin.isoformat(), 'closes': close.isoformat()}
    link_ids = [] if user_anchored else hotel_link(data, shop, query.hotel_id)
    hours_evidence = [e for e in data['evidence'] if e['target_id'] == shop_id and e['field'] == 'hours']
    return {'shop': shop, 'anchor_name': anchor['name'], 'anchored_on_origin': user_anchored,
            'distance_m': d, 'estimated_walk_m': estimated, 'walk_minutes': minutes,
            'arrival_at': arrival.isoformat(), 'service_end_at': end.isoformat(), 'stay_minutes': stay,
            'closes_at': closes.isoformat() if closes else None, 'open_now': closes is not None,
            'evidence_ok': evidence is not None, 'evidence_ids': evidence[0] if evidence else [],
            'fresh_until': evidence[1].isoformat() if evidence else None,
            'evidence_total': len(hours_evidence), 'day_hours': day_label,
            'day_latest_close': latest.isoformat() if latest else None, 'next_window': next_window,
            'hotel_linked': bool(link_ids), 'hotel_link_evidence_ids': link_ids}


def _near_miss_one(data, shop, query, origin):
    """单店判定：这家店究竟卡在哪几项上（可能同时超步行与超预算）。

    只看与时间/预算/步行无关的用户条件（等级/片区/类别/关键词），其余逐店判定；
    绝不复用 `empty_reason` 的桶统计——最大桶往往只是分母噪音，会把用户引到错误动作上。
    「已打烊」只在步行与预算都达标时才报：否则根因在用户条件上，报打烊会让人白改时间。
    """
    if shop.get('data_level') not in POOL_LEVELS or shop.get('temporarily_closed'):
        return []
    if query.area_id and shop['area_id'] != query.area_id:
        return []
    if query.category and shop['category'] != query.category:
        return []
    if query.q and query.q.casefold() not in (shop['name'] + ' '.join(shop['signature_dishes'])).casefold():
        return []
    price = shop.get('avg_price')
    if price is None:
        return []
    _, estimated, minutes = walk(origin, shop)
    arrival = query.at + timedelta(minutes=minutes)
    stay = shop.get('stay_minutes', 20)
    end = arrival + timedelta(minutes=stay)
    base = {'shop_id': shop['id'], 'name': shop['name'], 'category': shop['category'],
            'avg_price': price, 'walk_minutes': minutes, 'estimated_walk_m': estimated,
            'data_level': shop.get('data_level'), 'arrival_at': arrival.isoformat()}
    entries = []
    if minutes > query.max_walk_minutes:
        entries.append({**base, 'kind': 'walk', 'gap': minutes - query.max_walk_minutes,
                        'text': f'{shop["name"]} 估算步行 {minutes} 分钟，超过上限 {query.max_walk_minutes} 分钟',
                        'action': f'放宽步行到 {minutes} 分钟', 'action_kind': 'walk', 'action_value': minutes})
    if price > query.budget:
        entries.append({**base, 'kind': 'budget', 'gap': price - query.budget,
                        'text': f'{shop["name"]} 人均 ¥{price:g}，超过预算 ¥{query.budget:g}',
                        'action': f'提高预算到 ¥{price:g}', 'action_kind': 'budget', 'action_value': price})
    if entries:
        return entries
    closed = service_window(shop, arrival, stay) is None
    stale = not closed and valid_evidence(data, shop, query.at, end) is None
    if not closed and not stale:
        return []
    label, latest = day_hours(shop, query.at)
    weekday = WEEKDAY_LABELS[query.at.astimezone(TZ).weekday()]
    entry = {**base, 'kind': 'closed' if closed else 'stale',
             'day_hours': label, 'day_latest_close': latest.isoformat() if latest else None}
    if closed:
        entry['text'] = (f'{shop["name"]} 当天（{weekday}）营业 {label or "时段待核验"}，'
                         f'{arrival:%H:%M} 到店已无法完成 {stay} 分钟用餐')
    else:
        entry['text'] = f'{shop["name"]} 的营业证据已过期或存在冲突，无法确认当前是否营业'
    window = next_service_window(shop, query.at, stay)
    if window:
        begin, closes = window
        entry['gap'] = int((begin - query.at).total_seconds() // 60)
        entry['action'] = f'改到 {begin:%m-%d %H:%M} 出发（营业至 {closes:%H:%M}）'
        entry['action_kind'] = 'at'
        entry['action_value'] = begin.isoformat()
    else:
        entry['gap'] = 10 ** 6
        entry['action'] = f'未来 {NEAR_MISS_LOOKAHEAD_DAYS} 天内没有能吃满 {stay} 分钟的时段，换一家或换日期'
        entry['action_kind'] = ''
        entry['action_value'] = None
    return [entry]


def near_miss(data, query, max_walk_m=None, candidate_ids=None, exclude_ids=None):
    """空结果时给出「最接近的那一家」及可操作的下一步。

    四类原因各自独立成条：已打烊 / 证据过期（改时间，给具体日期+时段）、超步行、超预算，
    以及库级缺口（该品类没有 A 级店）。每类只留 gap 最小的一家。
    """
    if query.at is None:
        return []
    hotel = next(h for h in data['hotels'] if h['id'] == query.hotel_id)
    origin = query.origin(hotel)
    best = {}
    for shop in data['shops']:
        if candidate_ids is not None and shop['id'] not in candidate_ids:
            continue
        if exclude_ids and shop['id'] in exclude_ids:
            continue
        for entry in _near_miss_one(data, shop, query, origin):
            if max_walk_m is not None and entry['estimated_walk_m'] > max_walk_m:
                continue
            current = best.get(entry['kind'])
            if current is None or entry['gap'] < current['gap']:
                best[entry['kind']] = entry
    entries = [best[kind] for kind in ('closed', 'stale', 'walk', 'budget') if kind in best]
    if query.category:
        same = [s for s in data['shops'] if s['category'] == query.category]
        if same and not any(s.get('data_level') == 'A' for s in same):
            pool = [s for s in same if s.get('data_level') in POOL_LEVELS]
            entries.insert(0, {'kind': 'library', 'gap': 0, 'shop_id': '', 'name': '', 'category': query.category,
                               'text': f'库内「{query.category}」没有 A 级店（另有 {len(pool)} 家 B 级）',
                               'action': '换品类，或在数据侧补该品类的 A 级核验',
                               'action_kind': '', 'action_value': None,
                               'candidates': [s['name'] for s in pool[:3]]})
    # 片区缺口：该品类有 A+B 级店，但一家都不在所选片区。`empty_reason` 的最大桶这时会说「换品类」，
    # 那是错的——用户该做的是不限片区。必须按单店判定，不能复用桶统计。
    if query.area_id:
        outside = [s for s in data['shops'] if s['category'] == query.category and s.get('avg_price') is not None
                   and s.get('data_level') in POOL_LEVELS and not s.get('temporarily_closed')
                   and s['area_id'] != query.area_id]
        if outside and not any(s['area_id'] == query.area_id and s['category'] == query.category
                               and s.get('data_level') in POOL_LEVELS for s in data['shops']):
            nearest = min(outside, key=lambda s: (walk(origin, s)[2], s['id']))
            _, estimated, minutes = walk(origin, nearest)
            area_name = next((a['name'] for a in data['areas'] if a['id'] == nearest['area_id']), nearest['area_id'])
            entries.insert(0, {'kind': 'area', 'gap': minutes, 'shop_id': nearest['id'], 'name': nearest['name'],
                               'category': nearest['category'], 'avg_price': nearest.get('avg_price'),
                               'walk_minutes': minutes, 'estimated_walk_m': estimated,
                               'data_level': nearest.get('data_level'), 'arrival_at': '',
                               'text': f'{nearest["name"]} 在{area_name}，不在所选片区（估算步行 {minutes} 分钟）',
                               'action': '不限片区', 'action_kind': 'area', 'action_value': '',
                               'candidates': [s['name'] for s in outside[:3]]})
    return entries


def candidate_pool(data, query, max_walk_m=None, candidate_ids=None, levels=POOL_LEVELS, exclude_ids=None):
    """返回 (营业中的排序结果, 因打烊或证据过期被排除的家数)。"""
    pool, not_open = [], 0
    for shop in data['shops']:
        if candidate_ids is not None and shop['id'] not in candidate_ids:
            continue
        if exclude_ids and shop['id'] in exclude_ids:
            continue
        item, _ = eligible(data, shop, query, levels=levels)
        if item is None:
            if unavailable_item(data, shop, query, levels=levels):
                not_open += 1
            continue
        if max_walk_m is not None and item['estimated_walk_m'] > max_walk_m:
            continue
        pool.append(item)
    pool.sort(key=lambda item: sort_key(item, query.sort))
    return pool, not_open


def recommend(data, query, max_walk_m=None, candidate_ids=None, exclude_ids=None):
    items, excluded, unavailable = [], {}, []
    for shop in data['shops']:
        if candidate_ids is not None and shop['id'] not in candidate_ids:
            continue
        if exclude_ids and shop['id'] in exclude_ids:
            continue
        item, reason = eligible(data, shop, query)
        if item and max_walk_m is not None and item['estimated_walk_m'] > max_walk_m:
            item, reason = None, '超出酒店周边1公里估算步行距离'
        if item:
            items.append(item)
        else:
            excluded[reason] = excluded.get(reason, 0) + 1
            # 只因「打烊」或「证据过期」被排除的店仍然符合用户条件，单独列出并标注状态。
            # 口径与排序结果一致（POOL_LEVELS），否则 unavailable / not_open_total / candidates 会造出三个数。
            alt = unavailable_item(data, shop, query, levels=POOL_LEVELS)
            if alt and (max_walk_m is None or alt['estimated_walk_m'] <= max_walk_m):
                unavailable.append(alt)
    items.sort(key=lambda item: sort_key(item, query.sort))
    unavailable.sort(key=lambda item: (item['status'] != 'closed', -item['score'], item['shop']['id']))
    result = {'items': items[:query.limit], 'total': len(items), 'excluded': excluded,
              'unavailable': unavailable, 'unavailable_total': len(unavailable),
              'query': query.public(), 'empty_reason': None if items else empty_reason(excluded),
              'mode': data.get('mode', 'demo')}
    pool, not_open = candidate_pool(data, query, max_walk_m, candidate_ids, exclude_ids=exclude_ids)
    # limit 只作用于 items / 答案叙述；排序结果用独立上限，保证「计数」与「渲染条数」取自同一数组。
    result['candidates'] = pool[:CANDIDATE_LIMIT]
    result['candidates_total'] = len(pool)
    result['not_open_total'] = not_open
    # 类别筛选只列「当前其他条件下至少有一家营业中」的类别，避免用户选到只能得到 0 家的类别。
    category_query = replace(query, category='') if query.category else query
    category_pool, _ = candidate_pool(data, category_query, max_walk_m, candidate_ids, exclude_ids=exclude_ids)
    category_counts = {}
    for entry in category_pool:
        name = entry['shop']['category']
        category_counts[name] = category_counts.get(name, 0) + 1
    result['category_options'] = [
        {'value': name, 'total': total}
        for name, total in sorted(category_counts.items(), key=lambda item: (-item[1], item[0]))
    ]
    if len(items) < RELAX_SHOW_ITEMS:
        result['relax'] = relax_suggestions(data, query, len(items), max_walk_m, candidate_ids, exclude_ids)
    if not items:
        result['near_miss'] = near_miss(data, query, max_walk_m, candidate_ids, exclude_ids)
        rescue = earlier_rescue(data, query, max_walk_m, candidate_ids, exclude_ids)
        if rescue:
            result['rescue'] = rescue
    return result


RESCUE_STEP_MINUTES = 30
RESCUE_MAX_STEPS = 8

# 结果过少时，逐项探测「放宽哪一项能多出几家」。
# 只报真实家数供用户一键放宽，不改动任何硬约束，也不把不合条件的店塞进推荐。
# 展示门槛：5 家虽然不算空，但对夜宵场景仍然偏少，
# 也让用户能一眼看到「提前半小时能多出 10 家」这类真实增量。
RELAX_SHOW_ITEMS = 8
RELAX_WALK_TARGETS = (15, 20, 25, 30)
RELAX_BUDGET_TARGETS = (60, 80, 100, 120, 150, 200)


def _count_eligible(data, query, max_walk_m=None, candidate_ids=None, exclude_ids=None, levels=POOL_LEVELS):
    """口径必须与 `recommend` 的排序结果一致（POOL_LEVELS）：用 A 级探测却拿 A+B 的家数当门槛，
    放宽建议会系统性漏项——用户看到「放宽也没用」，其实只是探测口径更严。"""
    count = 0
    for shop in data['shops']:
        if candidate_ids is not None and shop['id'] not in candidate_ids:
            continue
        if exclude_ids and shop['id'] in exclude_ids:
            continue
        item, _ = eligible(data, shop, query, levels=levels)
        if item and (max_walk_m is None or item['estimated_walk_m'] <= max_walk_m):
            count += 1
    return count


def relax_suggestions(data, query, current_total, max_walk_m=None, candidate_ids=None, exclude_ids=None):
    """按步行/预算/品类/忌口/出发时间逐项探测，返回能多出几家的最小放宽幅度。"""
    options = []
    if query.at is None:
        return options
    for target in RELAX_WALK_TARGETS:
        if target <= query.max_walk_minutes:
            continue
        total = _count_eligible(data, replace(query, max_walk_minutes=target), max_walk_m, candidate_ids, exclude_ids)
        if total > current_total:
            options.append({'kind': 'walk', 'value': target, 'total': total,
                            'label': f'步行放宽到 {target} 分钟'})
            break
    for target in RELAX_BUDGET_TARGETS:
        if target <= query.budget:
            continue
        total = _count_eligible(data, replace(query, budget=target), max_walk_m, candidate_ids, exclude_ids)
        if total > current_total:
            options.append({'kind': 'budget', 'value': target, 'total': total,
                            'label': f'预算放宽到 ¥{target}'})
            break
    if query.category:
        total = _count_eligible(data, replace(query, category=''), max_walk_m, candidate_ids, exclude_ids)
        if total > current_total:
            options.append({'kind': 'category', 'value': '', 'total': total, 'label': '不限品类'})
    if query.area_id:
        total = _count_eligible(data, replace(query, area_id=''), max_walk_m, candidate_ids, exclude_ids)
        if total > current_total:
            options.append({'kind': 'area', 'value': '', 'total': total, 'label': '不限片区'})
    if query.avoid:
        total = _count_eligible(data, replace(query, avoid=()), max_walk_m, candidate_ids, exclude_ids)
        if total > current_total:
            options.append({'kind': 'avoid', 'value': '', 'total': total, 'label': '取消忌口'})
    for step in range(1, RESCUE_MAX_STEPS + 1):
        minutes = RESCUE_STEP_MINUTES * step
        probe = replace(query, at=query.at - timedelta(minutes=minutes))
        total = _count_eligible(data, probe, max_walk_m, candidate_ids, exclude_ids)
        if total > current_total:
            options.append({'kind': 'at', 'value': probe.at.isoformat(), 'minutes_earlier': minutes,
                            'total': total, 'label': f'提前 {minutes} 分钟出发'})
            break
    # 单项放宽常常仍然不够（深夜时段 + 小半径叠加），再给一个「步行+预算」组合。
    for walk_target in RELAX_WALK_TARGETS:
        if walk_target <= query.max_walk_minutes:
            continue
        for budget_target in RELAX_BUDGET_TARGETS:
            if budget_target <= query.budget:
                continue
            total = _count_eligible(
                data, replace(query, max_walk_minutes=walk_target, budget=budget_target),
                max_walk_m, candidate_ids, exclude_ids)
            # 门槛是「比现在多 1 家」而不是「凑满 3 家」：深夜 + 小半径叠加时，凑不满 3 家也该给下一步。
            if total > current_total:
                options.append({'kind': 'walk_budget', 'walk': walk_target, 'budget': budget_target, 'total': total,
                                'label': f'步行 {walk_target} 分钟 + 预算 ¥{budget_target}'})
                break
        else:
            continue
        break
    options.sort(key=lambda option: -option['total'])
    return options[:3]


def earlier_rescue(data, query, max_walk_m=None, candidate_ids=None, exclude_ids=None):
    """空结果时向前找最近一个还能吃上的出发时刻，供前端给出一键补救。

    深夜常常空结果：已核验的店多在 22:00 前打烊，或者营业证据已过期。
    与其放宽业务规则或编造数据，不如告诉用户「提前到几点出发还有几家」。
    """
    if query.at is None:
        return None
    for step in range(1, RESCUE_MAX_STEPS + 1):
        minutes = RESCUE_STEP_MINUTES * step
        probe = replace(query, at=query.at - timedelta(minutes=minutes))
        count = 0
        for shop in data['shops']:
            if candidate_ids is not None and shop['id'] not in candidate_ids:
                continue
            if exclude_ids and shop['id'] in exclude_ids:
                continue
            item, _ = eligible(data, shop, probe)
            if item and max_walk_m is not None and item['estimated_walk_m'] > max_walk_m:
                continue
            if item:
                count += 1
        if count:
            return {'at': probe.at.isoformat(), 'total': count, 'minutes_earlier': minutes}
    return None


ROUTE_EMPTY_LABELS = {
    'walk': '单段步行',
    'return': '返程步行',
    'duration': '一晚时长',
    'budget': '人均预算',
    'closing': '营业时段',
    'evidence': '营业证据',
    'general': '综合条件',
}

ROUTE_EMPTY_HINTS = {
    'walk': ['放宽“最多步行”上限', '换一家离当前酒店更近的店', '换一个出发时间'],
    'return': ['放宽“最多步行”上限', '换一家离酒店更近的店', '少安排一站，缩短停留与返程'],
    'duration': ['把“一晚时长”调长', '只安排一站', '提前出发，给返程留时间'],
    'budget': ['提高人均预算', '只安排一站，先吃最想吃的一家', '换更便宜的 A 级店'],
    'closing': ['把出发时间提前 30—60 分钟', '换一家营业到更晚的店', '减少一站，降低闭店风险'],
    'evidence': ['换一个查询时间', '出发前向商家确认当晚营业', '改查营业更晚或证据更新的店'],
    'general': ['提高预算', '放宽步行上限', '延长一晚时长或减少一站'],
}


def _route_reason_kind(reason):
    if reason == '到店或用餐时段不营业':
        return 'closing'
    if reason == '营业证据缺失过期或冲突':
        return 'evidence'
    if reason == '预算不符或未知':
        return 'budget'
    if reason == '步行时间超限':
        return 'walk'
    return 'general'


def route_legs(hotel, path):
    """Return names, per-leg (straight, estimated, minutes), detour ratio and penalty."""
    nodes = [hotel] + [item['shop'] for item in path] + [hotel]
    legs = [walk(nodes[index], nodes[index + 1]) for index in range(len(nodes) - 1)]
    path_m = sum(leg[1] for leg in legs)
    radial_m = legs[0][1] + legs[-1][1]
    ratio = path_m / radial_m if radial_m else 1.0
    penalty = round(BACKTRACK_WEIGHT * max(0.0, ratio - BACKTRACK_BASE_RATIO), 2)
    return nodes, legs, path_m, ratio, penalty


def _empty_route(query, first_fail, path_count, return_ok, min_return, min_total_ok):
    if path_count == 0:
        relevant = {reason: count for reason, count in first_fail.items() if reason != '非A级数据'}
        if not relevant:
            return 'general', '没有符合条件且营业证据有效的店，无法组成路线。', ROUTE_EMPTY_HINTS['general']
        reason, count = max(relevant.items(), key=lambda item: (item[1], item[0]))
        kind = _route_reason_kind(reason)
        if kind == 'walk':
            text = f'在步行上限 {query.max_walk_minutes} 分钟内没有可到店的 A 级店（主要卡点：单段步行，{count} 家被排除）。'
        elif kind == 'closing':
            text = f'该时段没有能在公示营业时段内完成用餐并留出返程的店（主要卡点：营业时段，{count} 家被排除）。'
        elif kind == 'evidence':
            text = f'营业证据不足、已过期或出现闭店信号（主要卡点：营业证据，{count} 家被排除）。'
        elif kind == 'budget':
            text = f'预算 ¥{query.budget:g} 内没有可到店的 A 级店（主要卡点：人均预算，{count} 家被排除）。'
        else:
            text = f'没有符合条件且可服务的店（主要卡点：{reason}，{count} 家被排除）。'
        return kind, text, ROUTE_EMPTY_HINTS[kind]
    if return_ok == 0:
        text = (f'有可吃的店，但最后一段返程约 {min_return} 分钟，超过步行上限 '
                f'{query.max_walk_minutes} 分钟（主要卡点：返程步行）。')
        hints = [f'把“最多步行”放宽到约 {min_return} 分钟', *ROUTE_EMPTY_HINTS['return'][1:]]
        return 'return', text, hints
    text = (f'有可完成的店，但全程至少约 {min_total_ok} 分钟，超过设定的一晚时长 '
            f'{query.duration} 分钟（主要卡点：一晚时长）。')
    hints = [f'把“一晚时长”延长到约 {min_total_ok} 分钟', *ROUTE_EMPTY_HINTS['duration'][1:]]
    return 'duration', text, hints


def plan_route(data, query):
    hotel = next(h for h in data['hotels'] if h['id'] == query.hotel_id)
    # 起点锚点：已定位时用「我的位置」，否则用入住酒店；首末站始终是同一个锚点。
    anchor = query.origin(hotel)
    anchored_on_origin = anchor is not hotel
    # Enumerate up to two food stops (O(n²)); keep the route with coverage first,
    # then the best score after the backtracking penalty, then the shortest time.
    best = None
    first_fail = Counter()
    path_count = 0
    return_ok = 0
    min_return = None
    min_total_ok = None
    for shop in data['shops']:
        first, reason = eligible(data, shop, query, origin=anchor)
        if not first:
            first_fail[reason] += 1
            continue
        candidates = [[first]]
        remaining = query.budget - shop['avg_price']
        if remaining > 0:
            for second_shop in data['shops']:
                if second_shop['id'] == shop['id']:
                    continue
                second, _ = eligible(data, second_shop, replace(query, budget=remaining),
                                     origin=shop, departure=parse_at(first['service_end_at']))
                if second:
                    candidates.append([first, second])
        for path in candidates:
            path_count += 1
            last = path[-1]
            _, return_m, return_minutes = walk(last['shop'], anchor)
            min_return = return_minutes if min_return is None else min(min_return, return_minutes)
            if return_minutes > query.max_walk_minutes:
                continue
            return_ok += 1
            finish = parse_at(last['service_end_at']) + timedelta(minutes=return_minutes)
            total = ceil((finish - query.at).total_seconds() / 60)
            min_total_ok = total if min_total_ok is None else min(min_total_ok, total)
            if total > query.duration:
                continue
            nodes, legs, path_m, ratio, penalty = route_legs(anchor, path)
            adjusted = sum(item['score'] for item in path) - penalty
            key = (len(path), round(adjusted, 4), -total)
            if best is None or key > best[0]:
                best = (key, path, total, return_m, return_minutes, finish,
                        nodes, legs, path_m, ratio, penalty)
    if best is None:
        kind, reason_text, hints = _empty_route(
            query, first_fail, path_count, return_ok, min_return, min_total_ok)
        return {'route': None, 'empty_reason': reason_text, 'empty_kind': kind,
                'empty_kind_label': ROUTE_EMPTY_LABELS[kind], 'empty_hints': hints,
                'mode': data.get('mode', 'demo')}
    (_, path, total, return_m, return_minutes, finish,
     nodes, legs, path_m, ratio, penalty) = best

    def stop(entity, type_, arrival, departure, walk_minutes, stay, closes_at=None):
        value = {'type': type_, 'id': entity['id'], 'name': entity['name'], 'lng': entity['lng'], 'lat': entity['lat'],
                 'arrival_at': arrival, 'departure_at': departure, 'walk_minutes': walk_minutes, 'stay_minutes': stay}
        if closes_at is not None:
            value['closes_at'] = closes_at
        return value

    stops = [stop(anchor, 'hotel', query.at.isoformat(), query.at.isoformat(), 0, 0)]
    for item in path:
        stops.append(stop(item['shop'], 'shop', item['arrival_at'], item['service_end_at'],
                          item['walk_minutes'], item['shop'].get('stay_minutes', 20), item['closes_at']))
    stops.append(stop(anchor, 'hotel', finish.isoformat(), finish.isoformat(), return_minutes, 0))
    cost = sum(item['shop']['avg_price'] for item in path)
    title = '放下行李，去吃一口夜无锡' if not anchored_on_origin else '从我的位置出发，去吃一口夜无锡'

    walk_bits = []
    for index, (_, estimated, minutes) in enumerate(legs):
        walk_bits.append(f'{nodes[index]["name"]}→{nodes[index + 1]["name"]} {minutes} 分钟（约 {estimated} 米）')
    bend = '基本顺路' if ratio <= 1.15 else '轻度绕行' if ratio <= 1.5 else '明显绕行'
    chain = ' → '.join([anchor['name']] + [item['shop']['name'] for item in path] + [anchor['name']])
    if len(path) == 1:
        order_reason = '只安排一站：两站方案在该时间、预算或步行上限内不可行。'
    else:
        order_reason = '两站顺序先按闭店可行性过滤，再取全程时长更短的一条；反向顺序会更晚到店或更晚返回。'
    price_bits = ' + '.join(f'{item["shop"]["name"]} ¥{item["shop"]["avg_price"]:g}' for item in path)
    anchor_note = ('起终点：我的位置（定位起点，首末站为同一位置）。' if anchored_on_origin
                   else f'起终点：{hotel["name"]}（已订酒店锚点，首末站为同一家酒店）。')
    explanations = [
        anchor_note,
        f'顺序：{chain}。{order_reason}',
        '步行：' + '；'.join(walk_bits) + '。均为直线×1.3 估算，非导航。',
        f'预算：{price_bits} = ¥{cost:g}，不超过人均预算 ¥{query.budget:g}。',
        f'时长：全程 {total} 分钟 ≤ 设定 {query.duration} 分钟，预计 {finish:%H:%M} 回到起点。',
        f'返程：最后一段步行 {return_minutes} 分钟 ≤ 上限 {query.max_walk_minutes} 分钟。',
        f'折返：{bend}，绕行系数 {ratio:.2f}（1.00 为最顺路），已扣 {penalty:.1f} 分；两站若一东一西会被降权。',
    ]
    for index, item in enumerate(path, 1):
        closes = parse_at(item['closes_at'])
        end = parse_at(item['service_end_at'])
        margin = int((closes - end).total_seconds() // 60)
        explanations.append(
            f'第{index}站 {item["shop"]["name"]}：{parse_at(item["arrival_at"]):%H:%M} 到店、{end:%H:%M} 吃完；'
            f'公示营业至 {closes:%m-%d %H:%M}，闭店余量 {margin} 分钟。')
        explanations.append(
            f'第{index}站证据：{len(item["evidence_ids"])} 条有效营业证据，有效至 '
            f'{parse_at(item["fresh_until"]):%m-%d %H:%M}（非实时）。')

    text = f'【夜无锡·演示路线】{query.at:%Y-%m-%d %H:%M}\n起点与终点：{anchor["name"]}\n' + '\n'.join(
        f'{parse_at(s["arrival_at"]):%H:%M} {s["name"]}（步行约{s["walk_minutes"]}分钟，停留{s["stay_minutes"]}分钟）' for s in stops)
    text += f'\n全程约{total}分钟，人均合计约{cost:g}元。步行估算非导航，营业非实时。'
    route = {'id': 'route-' + '-'.join(item['shop']['id'] for item in path), 'title': title, 'hotel_id': hotel['id'],
             'hotel_name': hotel['name'], 'anchor_name': anchor['name'], 'anchored_on_origin': anchored_on_origin,
             'stops': stops, 'total_minutes': total,
             'total_estimated_walk_m': path_m,
             'estimated_cost': cost, 'return_at': finish.isoformat(), 'share_text': text,
             'backtrack_ratio': round(ratio, 3), 'backtrack_penalty': penalty,
             'explanations': explanations,
             'warnings': ['演示路线仅供功能参考', '距离按直线×1.3估算，桥梁、路网、过街等待未计入；非导航',
                          '预算按人均字段累加，不含住宿交通；实际营业与菜品情况需再次确认']}
    return {'route': route, 'empty_reason': None, 'mode': data.get('mode', 'demo')}
