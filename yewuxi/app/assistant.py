"""可选的自然语言入口：规则优先，模型只兜住规则认不出的句子。

排序、过滤、证据判定仍在 `domain.py`，这里不参与打分，也不生成商户事实。
任何模型输出都必须通过白名单校验；网络失败、超时、超预算时静默降级为规则解析。
"""
from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from . import lexicon, rag
from .domain import DEMO_AT, TZ, Query, distance_m, parse_at, plan_route, recommend
from .schema import ALLERGENS

DEFAULT_BASE_URL = 'http://127.0.0.1:3001/v1'   # FreeLLMAPI 默认端口；也可指向 DeepSeek 等兼容端点
LOOPBACK_HOSTS = {'127.0.0.1', 'localhost', '::1'}
DEFAULT_MODEL = 'auto:fast'
KEY_FILE = Path(__file__).resolve().parents[1] / 'data' / '.llm_key'

STOP_ALIASES = {'酒店', '民宿', '夜栖酒店', '演示', '片区'}
AVOID_LABELS = {'seafood': '海鲜', 'peanut': '花生', 'milk': '乳制品', 'egg': '蛋类'}
SORT_LABELS = {'distance': '离我最近', 'price': '最便宜', 'rating': '口碑最好',
               'late': '营业到最晚', 'heritage': '最老/最地道'}
CN_DIGITS = {'零': 0, '一': 1, '二': 2, '两': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9}
CN_TOKEN = r'[零一二两三四五六七八九十百\d]'
QUERY_HINT = re.compile(r'吃|店|夜|住|酒店|人均|预算|步行|路线|行程|推荐|附近|宵夜|夜宵')
SEMANTIC_HINT = re.compile(r'氛围|本地人|老店|拍照|故事|清淡|特色|巷子|隐藏|宝藏|适合|感觉|地道|传统|热的|甜品|小吃|小笼|面馆')

BUDGET_PATTERNS = (rf'人均\s*({CN_TOKEN}{{1,4}})', rf'预算\s*({CN_TOKEN}{{1,4}})',
                   rf'不超过\s*({CN_TOKEN}{{1,4}})', rf'({CN_TOKEN}{{1,4}})\s*(?:元|块|块钱)')
WALK_PATTERNS = (rf'(?:步行|走路|走|溜达)\s*({CN_TOKEN}{{1,3}})\s*分钟',
                 rf'({CN_TOKEN}{{1,3}})\s*分钟(?:内|以内|之内|路程)')
LIMIT_PATTERNS = ((r'(?:前|top\s*)?(\d{1,2})\s*家', None), (rf'({CN_TOKEN}{{1,3}})\s*家', None),
                  (r'几个|几家', 3), (r'两三家|三四家', 3))
RELATIVE_RE = re.compile(r'(半小时|(\d{1,3}|[零一二两三四五六七八九十]{1,3})\s*个?小时|'
                         r'(\d{1,3}|[零一二两三四五六七八九十]{1,3})\s*分钟)\s*(?:后|之后|以后)')
DAY_WORDS = (('后天', 2), ('明天', 1), ('今晚', 0), ('今天', 0))

# 定位锚点：与 domain.Query.from_params 的坐标范围一致；超出覆盖半径就回落到最近片区中心。
WUXI_BOUNDS = (119.0, 122.5, 30.5, 33.0)
COVERAGE_RADIUS_KM = 15.0
AUTO_WALK_TARGETS = (30, 45)


def _cn_number(value):
    if not value:
        return None
    if value == '十':
        return 10
    if '十' in value:
        tens, _, ones = value.partition('十')
        return (CN_DIGITS.get(tens, 1) if tens else 1) * 10 + (CN_DIGITS.get(ones, 0) if ones else 0)
    return CN_DIGITS.get(value[0])


def _cn_int(token):
    """阿拉伯数字或中文数字 → int；口语「一百五」按 150 理解。无法解析返回 None。"""
    if not token:
        return None
    token = token.strip()
    if token.isdigit():
        return int(token)
    if '百' in token:
        hundreds, _, rest = token.partition('百')
        base = (CN_DIGITS.get(hundreds, 1) if hundreds else 1) * 100
        if not rest:
            return base
        if '十' in rest:
            return base + (_cn_number(rest) or 0)
        return base + (CN_DIGITS.get(rest[0], 0) * 10 if len(rest) == 1 else 0)
    return _cn_number(token)


def _parse_relative(text, base):
    """相对时间：现在 / 今晚 / 明天 / 半小时后 / N 分钟后。只在没有绝对时刻时生效。"""
    match = RELATIVE_RE.search(text)
    if match:
        if match.group(1).startswith('半'):
            return base + timedelta(minutes=30)
        value = _cn_int(match.group(2) or match.group(3))
        if value:
            return base + timedelta(minutes=value * 60 if match.group(2) else value)
    if re.search(r'现在|此刻|马上|立刻', text):
        return base
    for word, days in DAY_WORDS:
        if word in text:
            if days == 0:
                return base
            return (base + timedelta(days=days)).replace(hour=19, minute=0, second=0, microsecond=0)
    return None


def _aliases(name):
    """Longest meaningful fragments of a hotel/area name."""
    result = {name.strip()}
    for part in re.split(r'[·—\-－/|、\s]+', name):
        part = re.sub(r'(夜栖酒店|酒店|民宿)$', '', part).strip()
        if len(part) >= 2:
            result.add(part)
    return {item for item in result if len(item) >= 2 and item not in STOP_ALIASES}


def _combine(base, hour, minute, text, prefix):
    offset = 0
    if prefix in ('凌晨', '深夜', '半夜'):
        if hour == 12:
            hour = 0
        if hour <= 5:
            offset = 1
    elif prefix in ('晚上', '夜里', '今晚'):
        if hour < 12:
            hour += 12
    elif hour <= 5:
        offset = 1
    elif hour < 12 and ('夜' in text or '宵' in text):
        hour += 12
    if hour == 24:
        hour, offset = 0, 1
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        return None
    try:
        return base.replace(hour=hour, minute=minute, second=0, microsecond=0) + timedelta(days=offset)
    except ValueError:
        return None


def _parse_clock(text, base):
    clock = re.search(r'(\d{1,2})\s*[:：]\s*(\d{2})', text)
    if clock:
        return _combine(base, int(clock.group(1)), int(clock.group(2)), text, '')
    match = re.search(r'(凌晨|深夜|半夜|晚上|夜里|今晚)?\s*([零一二两三四五六七八九十\d]{1,3})\s*点\s*'
                      r'(半|[零一二两三四五六七八九十\d]{1,3})?', text)
    if not match:
        return None
    raw_hour = match.group(2)
    hour = int(raw_hour) if raw_hour.isdigit() else _cn_number(raw_hour)
    if hour is None:
        return None
    minute = 0
    if match.group(3):
        tail = match.group(3)
        if tail == '半':
            minute = 30
        elif tail.isdigit():
            minute = int(tail)
        else:
            minute = _cn_number(tail) or 0
    return _combine(base, hour, minute, text, match.group(1) or '')


def _context_key(context):
    """多轮上下文的缓存键：只取 fields 与 top_ids，顺序稳定。"""
    if not isinstance(context, dict):
        return ''
    try:
        return json.dumps({'fields': context.get('fields') or {}, 'top_ids': context.get('top_ids') or []},
                          sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return ''


def _baseline_at(baseline):
    """上一轮的出发时刻（ISO 字符串）；解析不了就当没有。"""
    value = baseline.get('at')
    if not isinstance(value, str) or not value:
        return None
    try:
        return parse_at(value)
    except ValueError:
        return None


FOLLOWUP_CHEAPER = re.compile(r'便宜|实惠|省钱|少花')
FOLLOWUP_CLOSER = re.compile(r'近一?点|更近|少走')
FOLLOWUP_FARTHER = re.compile(r'远一?点|更远|多走|不介意走')
FOLLOWUP_ANOTHER = re.compile(r'换一批|换几家|再来几家|换一家|别的几家|其他几家')
FOLLOWUP_NTH = re.compile(r'第\s*([零一二两三四五六七八九十\d]{1,2})\s*家')


def _resolve_followup(text, fields, given, context, data):
    """规则先行的指代消解：把「便宜点 / 近点 / 换一批 / 第 N 家」映射成对上一轮槽位的增量修改。

    只在这句话没明说对应槽位时生效；模型兜底仍由 `_intent` 的 needs_llm 负责。
    返回 (fields, notes, exclude_ids)。
    """
    notes, exclude_ids = [], None
    if not isinstance(context, dict):
        return fields, notes, exclude_ids
    baseline = context.get('fields') or {}
    top_ids = [item for item in (context.get('top_ids') or []) if isinstance(item, str)]
    if 'budget' not in given and FOLLOWUP_CHEAPER.search(text):
        base_budget = baseline.get('budget', fields['budget'])
        try:
            value = max(10, int(float(base_budget) * 0.8 // 10 * 10))
        except (TypeError, ValueError):
            value = None
        if value and value < fields['budget']:
            fields['budget'] = value
            notes.append(f'按上一句的预算 ¥{float(base_budget):g} 再降一档，已调到 ¥{value}。')
    if 'max_walk_minutes' not in given:
        if FOLLOWUP_CLOSER.search(text):
            value = max(5, int(fields['max_walk_minutes'] * 0.7))
            if value < fields['max_walk_minutes']:
                fields['max_walk_minutes'] = value
                notes.append(f'按上一句的步行上限收窄到 {value} 分钟。')
        elif FOLLOWUP_FARTHER.search(text):
            value = min(60, int(fields['max_walk_minutes'] * 1.5) + 1)
            if value > fields['max_walk_minutes']:
                fields['max_walk_minutes'] = value
                notes.append(f'按上一句的步行上限放宽到 {value} 分钟。')
    nth = FOLLOWUP_NTH.search(text)
    if nth and 'q' not in given and top_ids:
        index = _cn_int(nth.group(1))
        if index and 1 <= index <= len(top_ids):
            shop = next((s for s in data['shops'] if s['id'] == top_ids[index - 1]), None)
            if shop:
                fields['q'] = shop['name']
                fields['category'] = ''
                notes.append(f'「第 {index} 家」按上一句的排序结果理解为「{shop["name"]}」。')
    if FOLLOWUP_ANOTHER.search(text) and top_ids:
        exclude_ids = set(top_ids)
        notes.append(f'已排除上一句的前 {len(top_ids)} 家，换一批。')
    return fields, notes, exclude_ids


def parse_rules(text, data, base=None, baseline=None):
    """Extract Query fields without any network access. `covered` counts explicit signals.

    `given` 记录这句话里用户**真的说了**的槽位；其余槽位一律是系统假设，
    由 `ask()` 标注来源，避免把默认值说成用户条件。
    `baseline` 是上一轮已经生效的槽位（多轮追问）：这句话没提到的槽位沿用它，
    而不是回落到 `data.defaults`——否则「便宜点」会把上一句的预算一起丢掉。
    """
    base = base or parse_at(data.get('demo_at') or DEMO_AT)
    baseline = baseline if isinstance(baseline, dict) else {}
    notes = []
    covered = 0
    given = set()
    hotel_id = baseline.get('hotel_id') or (data['hotels'][0]['id'] if data['hotels'] else 'H01')
    area_id = baseline.get('area_id', '')
    defaults = data.get('defaults') if isinstance(data.get('defaults'), dict) else {}
    budget = baseline.get('budget', defaults.get('budget', 40))
    walk_minutes = baseline.get('max_walk_minutes', defaults.get('max_walk_minutes', 15))
    category = baseline.get('category', '')
    q = baseline.get('q', '')
    limit = baseline.get('limit', 10)
    duration = baseline.get('duration', defaults.get('duration', 60))
    tool = baseline.get('tool', 'recommend')

    matches = []
    for hotel in data['hotels']:
        for alias in _aliases(hotel['name']):
            matches.append((len(alias), 0, alias, hotel['id'], hotel.get('area_id', '')))
    for area in data['areas']:
        for alias in _aliases(area['name']):
            matches.append((len(alias), 1, alias, area['id'], ''))
    matches.sort(key=lambda item: (-item[0], item[1]))
    chosen_hotel = chosen_area = None
    for _, kind, alias, ident, area in matches:
        if alias in text:
            if kind == 0:
                chosen_hotel = (ident, area)
            else:
                chosen_area = ident
            break
    if chosen_hotel:
        hotel_id = chosen_hotel[0]
        area_id = ''
        covered += 1
        given.add('hotel_id')
    elif chosen_area:
        area_id = chosen_area
        hotel_id = next((h['id'] for h in data['hotels'] if h.get('area_id') == area_id), hotel_id)
        covered += 1
        given.add('area_id')

    for pattern in BUDGET_PATTERNS:
        match = re.search(pattern, text)
        if match:
            value = _cn_int(match.group(1))
            if value is not None and 1 <= value <= 1000:
                budget = value
                covered += 1
                given.add('budget')
            break

    walk_matched = False
    for pattern in WALK_PATTERNS:
        match = re.search(pattern, text)
        if match:
            value = _cn_int(match.group(1))
            if value is not None and 1 <= value <= 60:
                walk_minutes = value
                walk_matched = True
                covered += 1
                given.add('max_walk_minutes')
            break

    avoid = list(lexicon.resolve_allergens(text))
    if avoid:
        covered += 1
        given.add('avoid')
    else:
        avoid = list(baseline.get('avoid') or ())
        if lexicon.AVOID_TRIGGER.search(text) and '辣' in text:
            notes.append('数据没有辣度硬过滤字段，已忽略“不吃辣”')

    # 类别先按数据集真实类别名精确命中，再按口语别名归一；映射不到的说法留给语义召回与模型。
    category, _, unresolved = lexicon.resolve_category(text, {s['category'] for s in data['shops']})
    if category:
        covered += 1
        given.add('category')

    for name in sorted({d['name'] for d in data.get('dishes', [])}, key=len, reverse=True):
        if name in text:
            q = name
            category = ''
            covered += 1
            given.add('q')
            break

    soft = lexicon.detect_soft(text)
    if soft:
        notes.append('「' + '、'.join(lexicon.soft_label(key) for key in soft)
                     + '」在库内多为未核验字段，只做标注，不作为硬过滤。')
    sort = lexicon.detect_sort(text) or baseline.get('sort', 'score')
    if lexicon.detect_sort(text):
        covered += 1
        given.add('sort')
    # 泛指「想吃点什么」和软偏好都不是硬约束，不计入 covered，
    # 否则会像过去「部分覆盖即放弃模型」那样把模型挡在门外。
    generic = lexicon.is_generic_food(text)

    at = _parse_clock(text, base)
    at_explicit = bool(at)
    if at:
        covered += 1
        given.add('at')
        for word, days in DAY_WORDS:
            if days and word in text:
                at = at + timedelta(days=days)
                break
    else:
        at = _parse_relative(text, base)
        if at is not None:
            covered += 1
        else:
            at = _baseline_at(baseline) or base

    if re.search(r'路线|行程|安排|规划|怎么走|回酒店|返程|吃完', text):
        tool = 'route'
        covered += 1
        given.add('tool')
    hours = re.search(r'(\d{1,3}|[一二两三四五六七八九十]{1,3})\s*(?:个)?小时', text)
    if hours:
        value = _cn_int(hours.group(1))
        if value:
            duration = max(20, min(120, value * 60))
            covered += 1
            given.add('duration')
    elif tool == 'route' and not walk_matched:
        minutes = re.search(r'(\d{1,3})\s*分钟', text)
        if minutes:
            duration = max(20, min(120, int(minutes.group(1))))
            covered += 1
            given.add('duration')

    for pattern, fixed in LIMIT_PATTERNS:
        match = re.search(pattern, text)
        if not match:
            continue
        value = fixed if fixed is not None else _cn_int(match.group(1))
        if value is not None and 1 <= value <= 50:
            limit = value
            covered += 1
            given.add('limit')
        break

    return {'fields': {'hotel_id': hotel_id, 'area_id': area_id, 'at': at, 'budget': budget,
                       'max_walk_minutes': walk_minutes, 'avoid': tuple(avoid),
                       'category': category, 'q': q, 'limit': limit, 'duration': duration, 'tool': tool,
                       'sort': sort or 'score', 'soft': tuple(soft)},
            'covered': covered, 'notes': notes, 'given': given, 'at_explicit': at_explicit,
            'unresolved': tuple(unresolved), 'generic': generic}



def resolve_origin(origin, data):
    """把前端传来的定位点变成可用锚点。

    坐标越界或远离覆盖区时不报错（远程访问、定位漂移都会发生），改为回落到最近片区中心，
    并在 `note` 里说明距离；这样「无上下文查询」在任何定位结果下都能给出可读答案。
    """
    if not isinstance(origin, dict):
        return None
    lng, lat = origin.get('lng'), origin.get('lat')
    if isinstance(lng, bool) or isinstance(lat, bool):
        return None
    if not isinstance(lng, (int, float)) or not isinstance(lat, (int, float)):
        return None
    name = str(origin.get('name') or '我的位置').strip()[:40] or '我的位置'
    areas = data.get('areas') or []
    point = {'lng': float(lng), 'lat': float(lat)}
    nearest = min(areas, key=lambda area: distance_m(point, area)) if areas else None
    distance_km = round(distance_m(point, nearest) / 1000, 1) if nearest else None
    in_bounds = WUXI_BOUNDS[0] <= lng <= WUXI_BOUNDS[1] and WUXI_BOUNDS[2] <= lat <= WUXI_BOUNDS[3]
    if in_bounds and (distance_km is None or distance_km <= COVERAGE_RADIUS_KM):
        return {'status': 'ok', 'lng': float(lng), 'lat': float(lat), 'name': name,
                'distance_km': distance_km, 'area_id': nearest['id'] if nearest else ''}
    if nearest is None:
        return None
    covered = '、'.join(area['name'] for area in areas)
    return {'status': 'out_of_range', 'lng': nearest['lng'], 'lat': nearest['lat'],
            'name': f"{nearest['name']}（片区中心）", 'distance_km': distance_km,
            'area_id': nearest['id'],
            'note': (f'你的定位距本库覆盖区约 {distance_km} 公里；本库只覆盖{covered}，'
                     f'已改按最近的「{nearest["name"]}」中心计算。')}


def _infer_budget(data, origin_info, radius_m=3000):
    """未指定预算时，按起点附近 A 级店价格分布的 75 分位给一个可解释的默认档。"""
    prices = []
    for shop in data['shops']:
        price = shop.get('avg_price')
        if shop.get('data_level') != 'A' or not isinstance(price, (int, float)):
            continue
        if distance_m({'lng': origin_info['lng'], 'lat': origin_info['lat']}, shop) <= radius_m:
            prices.append(float(price))
    if not prices:
        prices = [float(shop['avg_price']) for shop in data['shops']
                  if shop.get('data_level') == 'A' and isinstance(shop.get('avg_price'), (int, float))]
    if not prices:
        return None
    prices.sort()
    value = prices[min(len(prices) - 1, int(len(prices) * 0.75))]
    return max(20, min(200, int(round(value / 10.0) * 10)))


class DailyTokenBudget:
    """In-memory daily cap. Resets on the Asia/Shanghai calendar date."""

    def __init__(self, limit):
        self.limit = max(0, int(limit))
        self._day = None
        self._used = 0
        self._lock = threading.Lock()

    def _roll(self):
        today = datetime.now(TZ).date()
        if self._day != today:
            self._day = today
            self._used = 0

    def remaining(self):
        with self._lock:
            self._roll()
            return max(0, self.limit - self._used)

    def add(self, tokens):
        if isinstance(tokens, bool) or not isinstance(tokens, int) or tokens < 0:
            return
        with self._lock:
            self._roll()
            self._used += tokens

    @property
    def used(self):
        with self._lock:
            self._roll()
            return self._used


def _load_config():
    api_key = os.environ.get('YEWUXI_LLM_API_KEY', '').strip()
    base_url = os.environ.get('YEWUXI_LLM_BASE_URL', '').strip()
    model = os.environ.get('YEWUXI_LLM_MODEL', '').strip()
    if KEY_FILE.is_file():
        try:
            raw = KEY_FILE.read_text(encoding='utf-8').strip()
            if raw.startswith('{'):
                data = json.loads(raw)
                api_key = api_key or str(data.get('api_key', '')).strip()
                base_url = base_url or str(data.get('base_url', '')).strip()
                model = model or str(data.get('model', '')).strip()
            elif not api_key:
                api_key = raw
        except (OSError, ValueError):
            pass
    try:
        # 规则层已覆盖大部分句子，网关卡住时不该让用户盯着「正在理解…」等半分钟。
        timeout = float(os.environ.get('YEWUXI_LLM_TIMEOUT', '8'))
    except ValueError:
        timeout = 8.0
    try:
        daily_tokens = int(os.environ.get('YEWUXI_LLM_DAILY_TOKENS', '200000'))
    except ValueError:
        daily_tokens = 200000
    narrate = os.environ.get('YEWUXI_LLM_NARRATE', '0').lower() in ('1', 'true', 'yes')
    parsed = urlsplit(base_url or DEFAULT_BASE_URL)
    if parsed.scheme not in ('http', 'https'):
        base_url = DEFAULT_BASE_URL
    elif parsed.scheme == 'http' and (parsed.hostname or '').lower() not in LOOPBACK_HOSTS:
        # 明文 HTTP 会把 Authorization: Bearer <key> 暴露在链路上：拒绝该配置，降级为纯规则。
        api_key = ''
        base_url = DEFAULT_BASE_URL
    return {'api_key': api_key, 'base_url': base_url or DEFAULT_BASE_URL,
            'model': model or DEFAULT_MODEL, 'timeout': timeout,
            'daily_tokens': daily_tokens, 'narrate': narrate}


class Assistant:
    """Rule-first intent parsing plus optional OpenAI-compatible completion."""

    def __init__(self, *, api_key=None, base_url=None, model=None, timeout=None,
                 daily_tokens=None, narrate=None):
        config = _load_config()
        self.api_key = (config['api_key'] if api_key is None else api_key).strip()
        self.base_url = (config['base_url'] if base_url is None else base_url).rstrip('/')
        self.model = config['model'] if model is None else model
        self.timeout = config['timeout'] if timeout is None else timeout
        self.daily_tokens = config['daily_tokens'] if daily_tokens is None else daily_tokens
        self.narrate = config['narrate'] if narrate is None else narrate
        self.budget = DailyTokenBudget(self.daily_tokens)
        self._cache = {}
        self._lock = threading.Lock()

    @property
    def llm_enabled(self):
        return bool(self.api_key)

    def ask(self, text, data, origin=None, context=None):
        if not isinstance(text, str):
            raise ValueError('请用一句话描述需求')
        text = ' '.join(text.split())
        if not 1 <= len(text) <= 200:
            raise ValueError('描述须为1至200字')

        intent = self._intent(text, data, context)
        fields = dict(intent['fields'])
        given = intent['given']
        notes = list(intent['notes'])
        exclude_ids = intent.get('exclude_ids')

        origin_info = resolve_origin(origin, data)
        if origin_info:
            if origin_info.get('note'):
                notes.append(origin_info['note'])
            elif (origin_info.get('distance_km') or 0) > 3:
                notes.append(f"你距本库覆盖区约 {origin_info['distance_km']} 公里，结果按你的位置计算。")

        # 假设来源：用户说的 / 沿用上一句 / 定位推断 / 系统默认，逐项标注，绝不把默认值说成用户条件。
        baseline = context.get('fields') if isinstance(context, dict) else None
        assumed = {key: ('user' if key in given else ('context' if isinstance(baseline, dict) and key in baseline else 'default'))
                   for key in ('hotel_id', 'area_id', 'at', 'budget', 'max_walk_minutes', 'avoid',
                               'category', 'q', 'limit', 'duration', 'tool', 'sort')}
        assumed['at'] = 'user' if intent['at_explicit'] else ('context' if baseline and baseline.get('at') else 'snapshot')
        if origin_info:
            assumed['hotel_id'] = 'user' if 'hotel_id' in given else 'origin'
            if 'budget' not in given:
                inferred = _infer_budget(data, origin_info)
                if inferred:
                    fields['budget'] = inferred
                    assumed['budget'] = 'origin'
        elif 'hotel_id' not in given and 'area_id' not in given and not baseline:
            hotel = next((h for h in data['hotels'] if h['id'] == fields['hotel_id']), None)
            notes.append(f"未识别到入住酒店或定位，已按「{hotel['name'] if hotel else fields['hotel_id']}」作为步行起点。")

        params = {'hotel_id': fields['hotel_id'], 'at': fields['at'].isoformat(),
                  'budget': str(fields['budget']), 'max_walk_minutes': str(fields['max_walk_minutes']),
                  'avoid': ','.join(fields['avoid']),
                  'category': fields['category'], 'q': fields['q'], 'limit': str(fields['limit']),
                  'duration': str(fields['duration']), 'sort': fields['sort']}
        if fields['area_id']:
            params['area_id'] = fields['area_id']
        if origin_info:
            params['origin_lng'] = str(origin_info['lng'])
            params['origin_lat'] = str(origin_info['lat'])
            params['origin_name'] = origin_info['name']
        query = Query.from_params(params, data)

        open_ended = intent['covered'] == 0 or bool(intent['unresolved']) or intent['generic']
        retrieval = None if fields['tool'] == 'route' else self._retrieve(text, query, open_ended)
        if fields['tool'] == 'route':
            result = plan_route(data, query)
        else:
            result = recommend(data, query, exclude_ids=exclude_ids)
            # 「换一批」把上一句那几家排除掉后可能直接空掉：符合条件的一共就这些，不能假装还有下一批。
            if exclude_ids and not result.get('items'):
                result = recommend(data, query)
                notes.append('符合当前条件的店上一句已经全部列出，没有更多可换。')
                exclude_ids = None
            # 默认步行范围内没有可去的店时自动放宽一次，并说明是系统放宽的。
            if not result.get('items') and 'max_walk_minutes' not in given and origin_info:
                for target in AUTO_WALK_TARGETS:
                    if target <= fields['max_walk_minutes']:
                        continue
                    probe_params = {**params, 'max_walk_minutes': str(target)}
                    probe_query = Query.from_params(probe_params, data)
                    probe_result = recommend(data, probe_query, exclude_ids=exclude_ids)
                    if probe_result.get('items'):
                        params, query, result = probe_params, probe_query, probe_result
                        fields['max_walk_minutes'] = target
                        assumed['max_walk_minutes'] = 'auto_expanded'
                        notes.append(f'默认步行范围内没有可去的店，已自动放宽到 {target} 分钟。')
                        break
            self._annotate(result, retrieval, fields['soft'])
            # 前端只读 result.route（列表由 refresh() 重新取），裁掉 candidates 免得响应体随口径变大。
            result.pop('candidates', None)

        answer = narrate(result, query, fields, assumed)
        if retrieval and retrieval.get('chunks') and 'route' not in result:
            citations = retrieval.get('citations', [])
            refs = [citation['evidence_id'] for citation in citations if citation.get('evidence_id')][:3]
            if not refs:
                refs = [citation['chunk_id'] for citation in citations[:3]]
            if refs:
                answer += ' 语义参考：' + '、'.join(f'[{ref}]' for ref in refs)

        polished = False
        if self.narrate and self.llm_enabled and self.budget.remaining() > 0:
            candidate = self._polish(answer)
            if candidate and _safe_polish(candidate, answer):
                answer = candidate
                polished = True

        if intent['covered'] == 0 and not intent['llm_called']:
            if intent['unresolved']:
                notes.append('「' + '、'.join(intent['unresolved'])
                             + '」不在库内品类中，已改用语义召回，硬约束与排序规则不变。')
            elif baseline:
                notes.append('这句没有新增筛选条件，已沿用上一句的筛选。')
            else:
                notes.append('未识别到明确筛选项，已使用默认演示条件')
        return {'answer': answer,
                'intent': {'method': intent['method'], 'tool': fields['tool'], 'covered': intent['covered'],
                           'fields': {'hotel_id': fields['hotel_id'], 'area_id': fields['area_id'],
                                      'at': fields['at'].isoformat(), 'budget': fields['budget'],
                                      'max_walk_minutes': fields['max_walk_minutes'],
                                      'avoid': list(fields['avoid']), 'category': fields['category'],
                                      'q': fields['q'], 'limit': fields['limit'], 'duration': fields['duration'],
                                      'sort': fields['sort'], 'soft': list(fields['soft'])},
                           'given': sorted(given), 'assumed': assumed,
                           'unresolved': list(intent['unresolved']), 'generic': intent['generic'],
                           'notes': notes},
                'origin': origin_info,
                'query': query.public(), 'result': result, 'retrieval': retrieval,
                'llm': {'enabled': self.llm_enabled, 'called': intent['llm_called'],
                        'polished': polished, 'tokens_today': self.budget.used},
                'degraded': (intent['covered'] == 0 and not intent['llm_called']
                             and not intent['unresolved']),
                'mode': data.get('mode', 'demo')}

    def _retrieve(self, text, query, open_ended=False):
        """语义召回只做「标注 + 引用」，不再充当硬过滤。

        过去召回不足 3 家就整体放弃、够 3 家就变成硬过滤，会把满足硬约束的店挤掉且无法解释；
        现在硬约束与排序仍完全由 domain 决定，召回结果只写进 `semantic_hit` 供前端展示。
        """
        index = rag.get_rag_index()
        if not index.available:
            return None
        if not query.q and not open_ended and not SEMANTIC_HINT.search(text):
            return None
        hits = index.search(text, k=20)
        if hits is None:
            return None
        scores = {}
        for hit in hits:
            shop_id = hit.get('shop_id')
            if shop_id and (shop_id not in scores or hit.get('score', 0) > scores[shop_id]):
                scores[shop_id] = hit.get('score')
        citations = [{'chunk_id': hit['chunk_id'], 'type': hit.get('type'),
                      'shop_id': hit.get('shop_id'), 'evidence_id': hit.get('evidence_id'),
                      'score': hit.get('score'), 'text': (hit.get('text') or '')[:160]}
                     for hit in hits[:5]]
        return {'chunks': len(hits), 'shop_ids': sorted(scores), 'scores': scores, 'citations': citations}

    @staticmethod
    def _annotate(result, retrieval, soft):
        """把语义召回与软偏好写成标注，不改排序、不改准入。"""
        scores = (retrieval or {}).get('scores') or {}
        for item in list(result.get('items') or []) + list(result.get('candidates') or []):
            shop_id = item['shop']['id']
            item['semantic_hit'] = shop_id in scores
            if shop_id in scores:
                item['semantic_score'] = scores[shop_id]
            if soft:
                item['soft_matches'] = lexicon.soft_matches(item['shop'], soft)

    def _intent(self, text, data, context=None):
        # 缓存键必须带上下文：同一句「便宜点」在不同上一轮下含义不同，只按 (id(data), text) 会串味。
        key = (id(data), text, _context_key(context))
        with self._lock:
            cached = self._cache.get(key)
        if cached is not None:
            return cached

        baseline = context.get('fields') if isinstance(context, dict) else None
        rules = parse_rules(text, data, baseline=baseline)
        fields, method, called = dict(rules['fields']), 'rules', False
        notes = list(rules['notes'])
        fields, follow_notes, exclude_ids = _resolve_followup(text, fields, rules['given'], context, data)
        notes.extend(follow_notes)
        # 规则只覆盖了部分槽位、或口语说法映射不到受控词表时，都要让模型补位；
        # 过去只有「一个槽位都没识别到」才调用模型，「22:30 想吃火锅」这类句子会直接丢掉类别。
        needs_llm = bool(rules['unresolved']) or (
            rules['covered'] == 0 and len(text) >= 4
            and (QUERY_HINT.search(text) or rules['generic']))
        if needs_llm and self.llm_enabled and self.budget.remaining() >= 200:
            try:
                parsed = self._llm_intent(text, data)
            except Exception:
                parsed = None
            if parsed is not None:
                called = True
                if parsed:
                    # 槽位级合并：模型只补用户没明说的槽位，不覆盖规则已经确认的条件。
                    for name, value in parsed.items():
                        if name not in rules['given']:
                            fields[name] = value
                    method = 'llm'
                else:
                    notes.append('模型未返回可核验字段，已用规则默认值')
        intent = {'fields': fields, 'method': method, 'covered': rules['covered'],
                  'notes': notes, 'llm_called': called, 'given': rules['given'],
                  'at_explicit': rules['at_explicit'], 'exclude_ids': exclude_ids,
                  'unresolved': rules['unresolved'], 'generic': rules['generic']}
        with self._lock:
            if len(self._cache) >= 128:
                self._cache.clear()
            self._cache[key] = intent
        return intent

    def preview(self, text, data, context=None):
        """只跑规则层的意图预览：纯函数、无网络，实测单次 0.15–0.25ms。

        预览不代替真实 `ask`：`covered == 0` 时真实问句还会走语义召回与模型补位，
        前端必须把「这句暂时没听懂」如实说出来。
        """
        if not isinstance(text, str):
            raise ValueError('请用一句话描述需求')
        text = ' '.join(text.split())
        if not 1 <= len(text) <= 200:
            raise ValueError('描述须为1至200字')
        baseline = context.get('fields') if isinstance(context, dict) else None
        rules = parse_rules(text, data, baseline=baseline)
        fields = dict(rules['fields'])
        fields, notes, _ = _resolve_followup(text, fields, rules['given'], context, data)
        return {'fields': {'at': fields['at'].isoformat(), 'budget': fields['budget'],
                           'max_walk_minutes': fields['max_walk_minutes'], 'avoid': list(fields['avoid']),
                           'category': fields['category'], 'q': fields['q'], 'area_id': fields['area_id'],
                           'hotel_id': fields['hotel_id'], 'limit': fields['limit'], 'sort': fields['sort']},
                'given': sorted(rules['given']), 'covered': rules['covered'],
                'unresolved': list(rules['unresolved']), 'generic': rules['generic'],
                'notes': list(rules['notes']) + notes}

    def _llm_intent(self, text, data):
        hotels = [{'id': h['id'], 'name': h['name']} for h in data['hotels']]
        areas = [{'id': a['id'], 'name': a['name']} for a in data['areas']]
        categories = sorted({s['category'] for s in data['shops']})
        dishes = sorted({d['name'] for d in data.get('dishes', [])})[:40]
        system = ('你是 JSON 解析器。只输出一个 JSON 对象，不要解释、不要 Markdown、不要输出思考过程。'
                  '只能使用给定清单里的酒店/片区/类别；无法判断的字段直接省略，不得编造。'
                  '只有用户明确提到忌口/过敏时才填 avoid；不要把“清淡”“特色”等形容词填进 q。')
        user = (f'用户输入：{text}\n可选酒店：{json.dumps(hotels, ensure_ascii=False)}\n'
                f'可选片区：{json.dumps(areas, ensure_ascii=False)}\n可选类别：{json.dumps(categories, ensure_ascii=False)}\n'
                f'菜品候选：{json.dumps(dishes, ensure_ascii=False)}\n忌口枚举：seafood,peanut,milk,egg\n'
                '示例：用户说“22:30 住清名桥，人均30，步行10分钟” → '
                '{"hotel_id":"H01","area_id":"A","at":"22:30","budget":30,"max_walk_minutes":10,"tool":"recommend"}\n'
                '输出字段：hotel_id, area_id, at(HH:MM), budget(1-1000), max_walk_minutes(1-60), '
                'avoid(array), category, q(只填具体菜名或店名), duration(20-120), '
                'sort(distance/price/rating/late/heritage 之一，仅在用户明确要「最近/最便宜/口碑最好/最晚/最老」时填), '
                'soft(array，仅 not_spicy/seating/heritage，仅在用户明确提到不辣/要座位/老字号时填), '
                'tool(recommend 或 route)。没有把握的字段省略。')
        content = self._chat([{'role': 'system', 'content': system}, {'role': 'user', 'content': user}],
                             max_tokens=400, json_mode=True)
        return _sanitize_llm(_json_object(content), data, text)

    def _polish(self, answer):
        try:
            content = self._chat([{'role': 'system', 'content':
                                   '只做中文改写：保留所有数字、店名、时间与结论，不新增任何事实或商家；'
                                   '输出不超过300字、单段纯文本。'},
                                  {'role': 'user', 'content': answer}], max_tokens=400)
        except Exception:
            return ''
        return content.strip() if isinstance(content, str) else ''

    def _chat(self, messages, max_tokens, json_mode=False):
        payload = {'model': self.model, 'messages': messages, 'temperature': 0, 'max_tokens': max_tokens}
        if json_mode:
            payload['response_format'] = {'type': 'json_object'}
        try:
            return self._post(payload)
        except HTTPError as exc:
            if json_mode and exc.code in (400, 404, 422):
                payload.pop('response_format', None)
                return self._post(payload)
            raise

    def _post(self, payload):
        url = self.base_url + '/chat/completions'
        request = Request(url, data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                          headers={'Content-Type': 'application/json',
                                   'Authorization': 'Bearer ' + self.api_key}, method='POST')
        with urlopen(request, timeout=self.timeout) as response:
            body = json.loads(response.read().decode('utf-8'))
        usage = body.get('usage') or {}
        self.budget.add(usage.get('total_tokens'))
        message = body['choices'][0]['message']
        content = message.get('content')
        return content if isinstance(content, str) else ''


def _json_object(content):
    if not isinstance(content, str):
        raise ValueError('empty completion')
    text = content.strip()
    if text.startswith('```'):
        text = re.sub(r'^```[a-zA-Z]*\s*', '', text)
        text = re.sub(r'\s*```$', '', text)
    start, end = text.find('{'), text.rfind('}')
    if start < 0 or end <= start:
        raise ValueError('no JSON object')
    value = json.loads(text[start:end + 1])
    if not isinstance(value, dict):
        raise ValueError('JSON is not an object')
    return value


def _sanitize_llm(value, data, text):
    """Whitelist every model-provided field against the dataset and the raw sentence."""
    result = {}
    hotels = {h['id']: h for h in data['hotels']}
    areas = {a['id']: a for a in data['areas']}
    if value.get('hotel_id') in hotels:
        result['hotel_id'] = value['hotel_id']
    if value.get('area_id') in areas:
        result['area_id'] = value['area_id']
        if 'hotel_id' not in result:
            hotel = next((h for h in data['hotels'] if h.get('area_id') == result['area_id']), None)
            if hotel:
                result['hotel_id'] = hotel['id']
    if 'hotel_id' in result and 'area_id' in result and hotels[result['hotel_id']].get('area_id') != result['area_id']:
        result.pop('area_id')
    if isinstance(value.get('at'), str):
        match = re.fullmatch(r'(\d{1,2})\s*[:：]\s*(\d{2})', value['at'].strip())
        if match:
            at = _combine(parse_at(data.get('demo_at') or DEMO_AT), int(match.group(1)), int(match.group(2)), '', '')
            if at:
                result['at'] = at
        else:
            try:
                at = datetime.fromisoformat(value['at'])
                if at.tzinfo:
                    result['at'] = at.astimezone(TZ)
            except ValueError:
                pass
    for key, low, high, integer in (('budget', 1, 1000, False), ('max_walk_minutes', 1, 60, True),
                                    ('duration', 20, 120, True)):
        number = value.get(key)
        if isinstance(number, str) and number.strip().isdigit():
            number = int(number.strip())
        if isinstance(number, bool) or not isinstance(number, (int, float)):
            continue
        if integer and number != int(number):
            continue
        if low <= number <= high:
            result[key] = int(number) if integer else number
    if isinstance(value.get('avoid'), list) and lexicon.AVOID_TRIGGER.search(text):
        result['avoid'] = tuple(sorted({item for item in value['avoid'] if item in ALLERGENS}))
    categories = {s['category'] for s in data['shops']}
    if value.get('category') in categories - set(lexicon.TIME_PSEUDO_CATEGORIES):
        result['category'] = value['category']
    elif isinstance(value.get('category'), str) and value['category'].strip():
        # 模型给的是口语说法（火锅/甜品）时，经词典归一到数据集真实类别；映射不到就丢弃。
        resolved, _, _ = lexicon.resolve_category(value['category'].strip(), categories)
        if resolved:
            result['category'] = resolved
    q = value.get('q')
    if isinstance(q, str) and q.strip():
        token = q.strip()[:100]
        names = ({s['name'] for s in data['shops']}
                 | {dish for s in data['shops'] for dish in s.get('signature_dishes', [])}
                 | {d['name'] for d in data.get('dishes', [])})
        if any(token in name for name in names if name):
            result['q'] = token
    if value.get('sort') in lexicon.SORT_KEYS:
        result['sort'] = value['sort']
    if isinstance(value.get('soft'), list):
        allowed_soft = {key for key, _, _ in lexicon.SOFT_PREFERENCES}
        soft = tuple(sorted({item for item in value['soft'] if item in allowed_soft}))
        if soft:
            result['soft'] = soft
    if value.get('tool') in ('recommend', 'route'):
        result['tool'] = value['tool']
    return result


def _safe_polish(candidate, source):
    """Reject rewrites that invent numbers, change length drastically, or are empty."""
    if not isinstance(candidate, str):
        return False
    text = candidate.strip()
    if not text or len(text) > 400:
        return False
    allowed = set(re.findall(r'\d+(?:\.\d+)?', source))
    return all(number in allowed for number in re.findall(r'\d+(?:\.\d+)?', text))


def narrate(result, query, fields, assumed=None):
    """Template-only explanation. Every sentence comes from returned fields.

    `assumed` 标注每个条件的来源：用户说的条件照常陈述，系统假设的条件必须写明是假设，
    不能把默认值说成用户条件。
    """
    if 'route' in result:
        route = result.get('route')
        if route:
            return route['share_text']
        return result.get('empty_reason') or '没有找到符合条件的路线。'
    items = result.get('items') or []
    if not items:
        # 空态优先报「最接近的那一家差在哪」：empty_reason 的最大桶常常只是分母噪音。
        miss = result.get('near_miss') or []
        if miss:
            return '没有符合条件的店铺。' + '；'.join(
                f'{entry["text"]}——{entry["action"]}' for entry in miss[:3]) + '。'
        return result.get('empty_reason') or '没有符合条件的店铺。'
    source = assumed or {}

    def clause(key, text):
        source_key = source.get(key, 'user')
        if source_key == 'user':
            return text
        if source_key == 'context':
            return f'{text}（沿用上一句的筛选，可改）'
        return f'{text}（系统假设：已按这句话重置，可改）'

    parts = [f"按{clause('budget', f'人均≤{query.budget:g}元')}、"
             f"{clause('max_walk_minutes', f'步行≤{query.max_walk_minutes}分钟')}"]
    if query.avoid:
        parts.append('、避开' + '、'.join(AVOID_LABELS.get(item, item) for item in query.avoid))
    order = '按可解释评分排序' if query.sort == 'score' else f'按「{SORT_LABELS.get(query.sort, query.sort)}」排序'
    parts.append(f"，共 {result['total']} 家符合条件，{order}：")
    for item in items[:3]:
        shop = item['shop']
        parts.append(f"{shop['name']}：人均约{shop['avg_price']:g}元，步行约{item['walk_minutes']}分钟，"
                     f"营业至{_hhmm(item['closes_at'])}，招牌{'、'.join(shop['signature_dishes'])}；"
                     f"评分{item['score']}。")
    # 用 total 而不是 len(items)：limit 截断时 items 只有前 N 家，答案仍要说明列表里还有多少家。
    rest = result.get('total', len(items)) - 3
    if rest > 0:
        parts.append(f"其余 {rest} 家见列表。")
    if source.get('at', 'user') not in ('user', 'context'):
        parts.append(f'出发时刻取数据快照基准时刻 {_hhmm(query.at.isoformat())}，不是实时状态。')
    parts.append('距离是直线换算的步行估算，非导航；营业信息不是实时状态。')
    return ''.join(parts)


def _hhmm(value):
    try:
        return datetime.fromisoformat(value).strftime('%H:%M')
    except (TypeError, ValueError):
        return '未知'
