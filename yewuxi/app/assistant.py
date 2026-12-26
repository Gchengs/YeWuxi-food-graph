"""可选的自然语言入口：规则优先，模型只兜住规则认不出的句子。

排序、过滤、证据判定仍在 `domain.py`，这里不参与打分，也不生成商户事实。
任何模型输出都必须通过白名单校验；网络失败、超时、超预算时静默降级为规则解析。
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import datetime, timedelta
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from . import lexicon, rag, tools, vocab
from .domain import DEMO_AT, TZ, WEEKDAY_LABELS, Query, distance_m, parse_at, plan_route, recommend, shop_detail

# 路线 C：本地 llama-server（2C2G，仅做工具选择）。SSH 隧道也映射到 loopback，
# 所以服务端永远只接受本机地址，不接受任何外部端点或明文密钥。
DEFAULT_BASE_URL = 'http://127.0.0.1:8080/v1'
LOOPBACK_HOSTS = {'127.0.0.1', 'localhost', '::1'}
DEFAULT_MODEL = 'yewuxi-intent'
# 四道闸门：缓存（_intent 里已有）、并发信号量、熔断、日预算。
CONCURRENCY_WAIT = 0.4      # 排队上限，超时记 kind='busy' 并回落规则
BREAKER_THRESHOLD = 3       # 连续失败次数
BREAKER_COOLDOWN = 30.0     # 熔断冷却秒数
MIN_CALL_TOKENS = 200       # 日预算剩余低于该值就不再调用模型

STOP_ALIASES = {'酒店', '民宿', '夜栖酒店', '演示', '片区'}
AVOID_LABELS = {'seafood': '海鲜', 'peanut': '花生', 'milk': '乳制品', 'egg': '蛋类'}
# 必须与前端 `web/js/dom.js` 的 `sortLabels` 保持同一套措辞：答案正文、答案区 chip 与列表上方的
# 排序标签三处说不同的话，用户会以为排错了。值里不带「排序」，由使用方统一拼成「按 X 排序」。
# 假设来源的用户可见措辞：必须与前端 `web/app.js` 的 `ASSUMED_NOTES` 保持同一套话。
# 关键约束：只有 `context` 是「沿用」，其余都是「这句没提」——不能写成「已按这句话重置」。
ASSUMED_NOTES = {
    'context': '沿用上一句的筛选',
    'now': '这句没提时间，按当前时间',
    'origin': '这句没提，按定位推断',
    'auto_expanded': '默认范围内没有可去的店，系统自动放宽',
    'default': '这句没提，按系统默认',
}

SORT_LABELS = {'score': '综合分', 'distance': '距离最近', 'price': '价格从低到高',
               'rating': '评分', 'late': '营业到最晚', 'heritage': '最老最地道'}
CN_DIGITS = {'零': 0, '一': 1, '二': 2, '两': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9}
CN_TOKEN = r'[零一二两三四五六七八九十百\d]'
QUERY_HINT = re.compile(r'吃|店|夜|住|酒店|人均|预算|步行|路线|行程|推荐|附近|宵夜|夜宵')
# 模型把普通找店错判成 route 时，用它把工具拉回 search：没有路线词就不该排行程。
ROUTE_HINT = re.compile(r'路线|行程|安排|规划|怎么走|回酒店|返程|吃完|逛')
SEMANTIC_HINT = re.compile(r'氛围|本地人|老店|拍照|故事|清淡|特色|巷子|隐藏|宝藏|适合|感觉|地道|传统|热的|甜品|小吃|小笼|面馆')
# 详情问句：问某一家店的营业时间/人均/地址/招牌/证据。命中后 Agent 走 detail 工具，而不是重新找店。
DETAIL_HINT = re.compile(r'营业时间|几点|关门|打烊|开门|人均|多少钱|价格|地址|在哪|招牌|推荐菜|有什么菜|'
                         r'证据|评分|好吃吗|怎么样|介绍|详情')
ORDINAL_HINT = re.compile(r'第\s*[零一二两三四五六七八九十\d]{1,2}\s*家|这家|那家')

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
    pattern = (r'(凌晨|深夜|半夜|晚上|夜里|今晚)?\s*([零一二两三四五六七八九十\d]{1,3})\s*点\s*'
               r'(半|[零一二两三四五六七八九十\d]{1,3})?')
    for match in re.finditer(pattern, text):
        raw_hour = match.group(2)
        hour = int(raw_hour) if raw_hour.isdigit() else _cn_number(raw_hour)
        if hour is None:
            continue
        # 「性价比高一点 / 便宜一点 / 近一点」里的「一点」是程度副词，不是凌晨 1 点。
        if hour == 1 and not match.group(1) and not match.group(3):
            before = text[match.start() - 1] if match.start() > 0 else ''
            after = text[match.end():match.end() + 1]
            if before and before not in '在到约于是从：:，,。；; ' and after not in '半钟分左右出发到去吃回开':
                continue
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
    return None


def _data_key(data):
    """数据集指纹：对象回收重建后 `id()` 可能复用，只用 `id(data)` 会让旧答案串到新数据上。"""
    shops = data.get('shops') or []
    return (data.get('schema_version'), data.get('demo_at'), data.get('mode'), len(shops),
            tuple(shop.get('id') for shop in shops))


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
FOLLOWUP_ANOTHER = re.compile(r'换一批|换几家|再来几家|换一家|别的几家|其他几家|其它几家')
FOLLOWUP_NTH = re.compile(r'第\s*([零一二两三四五六七八九十\d]{1,2})\s*家')
# 「其它」里的「它」不是指代，必须排除，否则「其它几家」会被当成「这家」。
FOLLOWUP_THIS = re.compile(r'这家|那家|(?<![其])它|上一家|刚才那家')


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
    # 「这家 / 那家 / 它」指上一句排序第一的那家；必须回落到 context.top_ids，不能拿默认搜索词。
    this_match = FOLLOWUP_THIS.search(text)
    if this_match and 'q' not in given and top_ids:
        shop = next((s for s in data['shops'] if s['id'] == top_ids[0]), None)
        if shop:
            fields['q'] = shop['name']
            fields['category'] = ''
            notes.append(f'「{this_match.group(0)}」按上一句排序第一的「{shop["name"]}」理解。')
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
    # 主应用（real 数据）默认基准是当前真实时间，否则「现在/半小时后/明天」都会落在过去；
    # demo/frozen 历史数据集保持各自 demo_at，避免破坏旧数据回归。
    if base is None:
        base = datetime.now(TZ).replace(microsecond=0) if data.get('mode') == 'real' \
            else parse_at(data.get('demo_at') or DEMO_AT)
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

    # 词表召回只算一次：忌口、排序、软偏好、q 候选都从同一份命中结果里取，
    # 避免同一句话被匹配三遍（本层目标是 0.2ms 内完成）。
    vocab_hits = vocab.match(text)

    # 忌口 = 规则词表 + 召回层的否定判定。后者覆盖「带鱼/三文鱼」这类规则层没有的别名，
    # 且已做过否定范围判定（「海鲜面」里的海鲜不是忌口），可以直接合并。
    avoid = sorted(set(lexicon.resolve_allergens(text))
                   | {h.target for h in vocab_hits if h.negated and h.kind in vocab.NEGATABLE_KINDS})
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

    # 规则层没给出 q 时，用召回层的真实菜名/店名补位（不会编造词）。
    # 候选只取 dish/shop：偏好派生的店名已按 docs 第 8 节从词表删除，不会把结果收窄成一家。
    if not q:
        hit = next((h for h in vocab_hits if h.kind in ('dish', 'shop')), None)
        if hit:
            q = hit.target
            category = ''
            covered += 1
            given.add('q')

    # 详情问句：句子里点了店/菜，或明确说「第 N 家 / 这家 / 那家」，就走 detail 工具。
    # 规则先定 tool，后面的 LIMIT 解析也要让路——「第一家」不是「只要 1 家」。
    detail_like = bool(DETAIL_HINT.search(text)) and bool(q or ORDINAL_HINT.search(text))
    if tool != 'route' and detail_like:
        tool = 'detail'
        covered += 1
        given.add('tool')

    soft = lexicon.detect_soft(text)
    if not soft:
        soft = tuple(sorted({h.target for h in vocab_hits if h.kind == 'soft'}))
    if soft:
        notes.append('「' + '、'.join(lexicon.soft_label(key) for key in soft)
                     + '」在库内多为未核验字段，只做标注，不作为硬过滤。')
    sort = lexicon.detect_sort(text)
    if sort:
        covered += 1
        given.add('sort')
    else:
        sort = next((h.target for h in vocab_hits if h.kind == 'sort' and h.target != 'score'), '')
        if sort:
            covered += 1
            given.add('sort')
        else:
            sort = baseline.get('sort', 'score')
    # 泛指「想吃点什么」和软偏好都不是硬约束，不计入 covered，
    # 否则会像过去「部分覆盖即放弃模型」那样把模型挡在门外。
    generic = lexicon.is_generic_food(text)

    at = _parse_clock(text, base)
    at_explicit = bool(at)
    if at:
        covered += 1
        given.add('at')
        # 「明天/后天」是显式日期：_combine 已经按「下一次出现」给凌晨钟点加过一天，
        # 这里只能把日期锚到基准日 +N，再叠一天就会把「明天凌晨 1 点」推到后天。
        day_word = next((word for word, days in DAY_WORDS if days and word in text), '')
        if day_word:
            target = base + timedelta(days=dict(DAY_WORDS)[day_word])
            at = datetime.combine(target.date(), at.timetz())
        # 只说了钟点且今天这个点已经过去（如 23:10 说「22:30」）：顺延到明天，绝不返回过去时刻。
        # 但用户点名了「今晚/今天」，顺延等于改了他说的日子，必须在 notes 里说破。
        if at < base:
            named_today = next((word for word, days in DAY_WORDS if not days and word in text), '')
            if named_today:
                notes.append(f'「{named_today} {at:%H:%M}」已经过去，已顺延到明天同一时刻。')
            at = at + timedelta(days=1)
    else:
        at = _parse_relative(text, base)
        if at is not None:
            covered += 1
            if at < base:
                at = base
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

    if tool != 'detail':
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


def _slot_summary(fields, given):
    """把用户真正说出口的槽位压成一行，用于 Agent 执行轨迹的「理解」步骤。"""
    parts = []
    if 'at' in given:
        parts.append(f"{fields['at'].astimezone(TZ):%H:%M} 出发")
    if 'budget' in given:
        parts.append(f"人均≤{fields['budget']:g} 元")
    if 'max_walk_minutes' in given:
        parts.append(f"步行≤{fields['max_walk_minutes']} 分钟")
    if fields['avoid']:
        parts.append('避开' + '、'.join(AVOID_LABELS.get(item, item) for item in fields['avoid']))
    if fields['category']:
        parts.append(f"类别：{fields['category']}")
    if fields['q']:
        parts.append(f"搜索：{fields['q']}")
    if fields['sort'] != 'score':
        parts.append(f"排序：{SORT_LABELS.get(fields['sort'], fields['sort'])}")
    if 'limit' in given:
        parts.append(f"最多 {fields['limit']} 家")
    if 'tool' in given:
        parts.append(f"工具：{fields['tool']}")
    return '、'.join(parts)


def _resolve_detail_shop(data, fields, context, text):
    """detail 工具的目标店：先按店名/搜索词，再按上一句 top_ids 的第一家，最后按句子里出现的店名。"""
    q = (fields.get('q') or '').strip()
    if q:
        matches = [shop for shop in data['shops']
                   if q.casefold() in shop['name'].casefold() or shop['name'].casefold() in q.casefold()]
        if matches:
            matches.sort(key=lambda shop: (shop.get('data_level') != 'A', len(shop['name'])))
            return matches[0]
    top_ids = context.get('top_ids') if isinstance(context, dict) else None
    if isinstance(top_ids, list):
        for shop_id in top_ids:
            shop = next((s for s in data['shops'] if s['id'] == shop_id), None)
            if shop:
                return shop
    for shop in sorted(data['shops'], key=lambda item: -len(item['name'])):
        if shop['name'] in text:
            return shop
    return None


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
    base_url = os.environ.get('YEWUXI_LLM_BASE_URL', '').strip() or DEFAULT_BASE_URL
    model = os.environ.get('YEWUXI_LLM_MODEL', '').strip() or DEFAULT_MODEL
    # 默认关闭：CI 与普通演示都不应该去连一个不存在的本地端口。
    enabled = os.environ.get('YEWUXI_LLM_ENABLED', '0').lower() in ('1', 'true', 'yes')
    try:
        # 本地小模型只做三选一：2.5s 还答不出来，就不值得让用户继续等。
        timeout = float(os.environ.get('YEWUXI_LLM_TIMEOUT', '2.5'))
    except ValueError:
        timeout = 2.5
    try:
        daily_tokens = int(os.environ.get('YEWUXI_LLM_DAILY_TOKENS', '200000'))
    except ValueError:
        daily_tokens = 200000
    parsed = urlsplit(base_url)
    if parsed.scheme not in ('http', 'https') or (parsed.hostname or '').lower() not in LOOPBACK_HOSTS:
        # 小模型只跑在本机（SSH 隧道也落地到 loopback）：远程地址一律关闭，避免误连外网。
        enabled = False
        base_url = DEFAULT_BASE_URL
    return {'enabled': enabled, 'base_url': base_url, 'model': model,
            'timeout': timeout, 'daily_tokens': daily_tokens}


class Assistant:
    """Rule-first intent parsing plus an optional local tool-selection model."""

    def __init__(self, *, enabled=None, base_url=None, model=None, timeout=None,
                 daily_tokens=None):
        config = _load_config()
        self.enabled = config['enabled'] if enabled is None else bool(enabled)
        self.base_url = (config['base_url'] if base_url is None else base_url).rstrip('/')
        self.model = config['model'] if model is None else model
        self.timeout = config['timeout'] if timeout is None else timeout
        self.daily_tokens = config['daily_tokens'] if daily_tokens is None else daily_tokens
        self.budget = DailyTokenBudget(self.daily_tokens)
        self._cache = {}
        self._lock = threading.Lock()
        # 闸门 1 是上面的意图缓存；闸门 2 是并发信号量：llama-server 默认 --parallel 1，
        # 并发打进去只会互相拖慢，排队超过 CONCURRENCY_WAIT 就直接回落规则。
        self._slot = threading.BoundedSemaphore(1)
        self._gate_lock = threading.Lock()
        self._breaker_failures = 0
        self._breaker_open_until = 0.0
        # 模型失败原因按线程记录：429、超时、截断、越界全部要能归因，不能被压成 None。
        # server 是多线程的，所以用 thread-local 而不是普通属性。
        self._errors = threading.local()

    def _note_error(self, stage, kind, detail='', status=None):
        """记录一次模型失败。stage=post/chat/intent/polish，kind 见各调用点。

        用列表而不是单值：一次 ask 里意图补位与润色各可能失败一次，单值会让后者覆盖前者。
        """
        items = getattr(self._errors, 'items', None)
        if items is None:
            items = self._errors.items = []
        items.append({'stage': stage, 'kind': kind, 'detail': str(detail)[:240], 'status': status})

    def _take_errors(self):
        """取出并清空本线程的失败记录，供一次 ask 的响应带回。"""
        items = getattr(self._errors, 'items', None) or []
        self._errors.items = []
        return items

    def _clear_errors(self):
        self._errors.items = []

    @property
    def llm_enabled(self):
        return bool(self.enabled)

    def ask(self, text, data, origin=None, context=None):
        if not isinstance(text, str):
            raise ValueError('请用一句话描述需求')
        text = ' '.join(text.split())
        if not 1 <= len(text) <= 200:
            raise ValueError('描述须为1至200字')
        self._clear_errors()  # 上一轮的失败原因不能算到这一次头上

        intent = self._intent(text, data, context)
        fields = dict(intent['fields'])
        given = set(intent['given'])
        notes = list(intent['notes'])
        exclude_ids = intent.get('exclude_ids')
        steps = []

        def step(tool, title, detail, status='done'):
            steps.append({'tool': tool, 'title': title, 'detail': str(detail or ''), 'status': status})

        step('parse_intent', '理解这句话',
             f"{'本地模型补位' if intent['method'] == 'llm' else '规则解析'}："
             f"{_slot_summary(fields, given) or '未识别到明确筛选项'}")

        # 详情工具：先确定「查哪一家」，再清空搜索词，避免把当前筛选列表收窄成一家。
        detail_shop = None
        if fields['tool'] == 'detail':
            detail_shop = _resolve_detail_shop(data, fields, context, text)
            if detail_shop is None:
                fields['tool'] = 'recommend'
                given.discard('tool')
                notes.append('没有识别到具体是哪一家，先按当前条件找店。')
                step('inspect_shop', '查询店铺详情', '没找到具体店名，改为按当前条件找店', 'warn')
            else:
                fields['q'] = ''
                fields['category'] = ''
                notes.append(f'查的是「{detail_shop["name"]}」的详情，不改动当前筛选列表。')

        origin_info = resolve_origin(origin, data)
        if origin_info:
            if origin_info.get('note'):
                notes.append(origin_info['note'])
            elif (origin_info.get('distance_km') or 0) > 3:
                notes.append(f"你距本库覆盖区约 {origin_info['distance_km']} 公里，结果按你的位置计算。")
            step('locate', '解析起点',
                 origin_info.get('note') or f"起点：{origin_info['name']}（{origin_info['status']}）",
                 'done' if origin_info['status'] == 'ok' else 'warn')
        else:
            hotel = next((h for h in data['hotels'] if h['id'] == fields['hotel_id']), None)
            step('locate', '解析起点',
                 f"未定位，按入住酒店「{hotel['name'] if hotel else fields['hotel_id']}」计算步行")

        # 假设来源：用户说的 / 沿用上一句 / 定位推断 / 系统默认，逐项标注，绝不把默认值说成用户条件。
        baseline = context.get('fields') if isinstance(context, dict) else None
        assumed = {key: ('user' if key in given else ('context' if isinstance(baseline, dict) and key in baseline else 'default'))
                   for key in ('hotel_id', 'area_id', 'at', 'budget', 'max_walk_minutes', 'avoid',
                               'category', 'q', 'limit', 'duration', 'tool', 'sort')}
        assumed['at'] = 'user' if intent['at_explicit'] else ('context' if baseline and baseline.get('at') else 'now')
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
        retrieval = None if fields['tool'] in ('route', 'detail') else self._retrieve(text, query, open_ended)

        if fields['tool'] == 'route':
            result = plan_route(data, query)
            route = result.get('route')
            if route:
                step('plan_route', '规划夜间路线',
                     f"{route.get('title', '今晚路线')}：{len(route.get('stops') or [])} 站 / "
                     f"{route.get('total_minutes')} 分钟 / 人均约 ¥{route.get('estimated_cost', 0)}")
            else:
                step('plan_route', '规划夜间路线', result.get('empty_reason') or '没有找到符合条件的路线', 'warn')
        elif fields['tool'] == 'detail' and detail_shop is not None:
            detail = shop_detail(data, detail_shop['id'], query)
            result = {'detail': detail, 'mode': data.get('mode', 'demo')}
            step('inspect_shop', '查询店铺详情',
                 f"{detail_shop['name']}（{detail_shop.get('data_level', '?')} 级）· "
                 f"当天营业 {detail.get('day_hours') or '时段待核验'} · 估算步行 {detail['walk_minutes']} 分钟")
            if detail.get('open_now') and detail.get('evidence_ok'):
                step('check_evidence', '核对营业证据',
                     f"营业证据 {len(detail.get('evidence_ids') or [])} 条，"
                     f"有效至 {detail['fresh_until'][:16].replace('T', ' ')}（非实时）")
            elif detail.get('open_now'):
                step('check_evidence', '核对营业证据', '公示时段内，但营业证据缺失/过期/冲突，无法确认当前营业', 'warn')
            else:
                step('check_evidence', '核对营业证据',
                     f"按 {query.at.astimezone(TZ):%H:%M} 到店无法完成 {detail.get('stay_minutes', 20)} 分钟用餐", 'warn')
        else:
            result = recommend(data, query, exclude_ids=exclude_ids)
            # 「换一批」把上一句那几家排除掉后可能直接空掉：符合条件的一共就这些，不能假装还有下一批。
            if exclude_ids and not result.get('items'):
                result = recommend(data, query)
                notes.append('符合当前条件的店上一句已经全部列出，没有更多可换。')
                exclude_ids = None
            auto_target = None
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
                        auto_target = target
                        break
            self._annotate(result, retrieval, fields['soft'])
            # 前端只读 result.route（列表由 refresh() 重新取），裁掉 candidates 免得响应体随口径变大。
            result.pop('candidates', None)
            step('search_shops', '调用找店工具',
                 f"A 级符合 {result.get('total', 0)} 家；A+B 营业中候选 {result.get('candidates_total', 0)} 家；"
                 f"打烊或证据过期 {result.get('unavailable_total', 0)} 家",
                 'done' if result.get('total') else 'warn')
            if auto_target:
                step('auto_expand', '自动放宽步行范围', f'默认范围内没有可去的店，已自动放宽到 {auto_target} 分钟')
            relax = result.get('relax') or []
            if relax:
                step('probe_relax', '探测放宽方案',
                     f"当前 A 级 {result.get('total', 0)} 家；放宽后可到："
                     + '、'.join(f"{option['label']}（{option['total']} 家）" for option in relax[:3]))
            miss = result.get('near_miss') or []
            if miss:
                step('diagnose_empty', '分析空态原因', '；'.join(entry['text'] for entry in miss[:2]), 'warn')

        answer = narrate(result, query, fields, assumed)

        if intent['covered'] == 0 and not intent['llm_called']:
            if intent['unresolved']:
                notes.append('「' + '、'.join(intent['unresolved'])
                             + '」不在库内品类中，已按相关度兜底，硬约束与排序规则不变。')
            elif baseline:
                notes.append('这句没有新增筛选条件，已沿用上一句的筛选。')
            else:
                notes.append('未识别到明确筛选项，已使用默认演示条件')
        # 降级必须细分：品类不在库内（走语义召回）与一个槽位都没识别到是两种不同的问题，
        # 过去 `unresolved` 非空时 degraded 恒为 False，会让「吃点烧烤」回一个看起来正常的答案。
        if intent['unresolved']:
            degraded_reason = 'unresolved_category'
        elif intent['covered'] == 0 and not intent['llm_called']:
            degraded_reason = 'no_slot_recognized'
        else:
            degraded_reason = ''
        step('compose_answer', '组织可核对答案',
             '结果全部来自规则引擎；系统假设、降级原因与证据边界逐项标注')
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
                'agent': {'steps': steps, 'tools': [item['tool'] for item in steps]},
                'llm': {'enabled': self.llm_enabled, 'called': intent['llm_called'],
                        'tokens_today': self.budget.used, 'errors': self._take_errors()},
                'degraded': bool(degraded_reason),
                'degraded_reason': degraded_reason,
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
                item['soft_matches'] = [lexicon.soft_label(key) for key in lexicon.soft_matches(item['shop'], soft)]

    def _intent(self, text, data, context=None):
        # 缓存键必须带上下文与数据指纹：同一句「便宜点」在不同上一轮下含义不同。
        # 含相对时间（现在/半小时后/今晚/明天）的问句还要带分钟桶，否则缓存里的时刻会过期。
        relative = bool(RELATIVE_RE.search(text) or re.search(r'现在|此刻|马上|立刻|今晚|今天|明天|后天', text))
        now_key = datetime.now(TZ).strftime('%Y%m%d%H%M') if relative else ''
        key = (_data_key(data), text, _context_key(context), now_key)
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
        # 指代消解之后才拿到具体店名：这时再把「这家几点关门」升级成 detail 工具。
        if fields['tool'] != 'route' and 'tool' not in rules['given'] and DETAIL_HINT.search(text) and fields['q']:
            fields['tool'] = 'detail'
            rules['given'].add('tool')
        # 路线 C：只有「规则定不了 tool」时才问模型，参数 q/sort/soft 仍是词表 enum。
        # 句子里点了具体店/菜（q 非空）、品类映射不到、或整句没识别到槽位，三种都要模型三选一。
        needs_tool = 'tool' not in rules['given'] and (
            bool(fields['q']) or bool(rules['unresolved'])
            or (rules['covered'] == 0 and len(text) >= 4
                and (QUERY_HINT.search(text) or rules['generic'])))
        if needs_tool and self.llm_enabled and self.budget.remaining() >= MIN_CALL_TOKENS:
            try:
                call = self._llm_intent(text, data)
            except Exception:
                call = None
            if call is not None:
                called = True
                # 槽位级合并：模型只能补用户没明说的槽位，且 search 在业务层就是 recommend。
                if 'tool' not in rules['given']:
                    fields['tool'] = 'recommend' if call['tool'] == 'search' else call['tool']
                if call['q'] and 'q' not in rules['given']:
                    fields['q'] = call['q']
                    fields['category'] = ''
                if call['sort'] and 'sort' not in rules['given']:
                    fields['sort'] = call['sort']
                if call['soft'] and 'soft' not in rules['given']:
                    fields['soft'] = tuple(sorted(call['soft']))
                method = 'llm'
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
        """受限工具选择：search / route / detail 三选一，q/sort/soft 由 enum 锁定。

        四道闸门在这里收口：缓存（`_intent` 外层）、并发信号量、熔断、日预算（调用方预检）。
        模型只是「规则定不了 tool」时的补位，任何失败都必须原样抛给调用方回落规则。
        """
        if not self._breaker_allows():
            self._note_error('intent', 'circuit_open')
            raise RuntimeError('circuit open')
        if not self._slot.acquire(timeout=CONCURRENCY_WAIT):
            self._note_error('intent', 'busy')
            raise TimeoutError('model busy')
        try:
            try:
                content = self._chat(tools.build_messages(text), max_tokens=64,
                                     schema=tools.tool_schema(text))
                call = tools.parse_call(content, text)
                # 小模型常把「想吃某家菜」错判成排路线；没有路线词就按找店处理，
                # 避免模型把一个正常找店问句带进空路线。
                if call['tool'] == 'route' and not ROUTE_HINT.search(text):
                    call['tool'] = 'search'
                # 同理：没有店名/菜名、也没有详情问句信号时，不该走 detail 工具。
                if call['tool'] == 'detail' and not (call['q'] or DETAIL_HINT.search(text)):
                    call['tool'] = 'search'
            except Exception as exc:
                self._breaker_fail()
                if not isinstance(exc, (HTTPError, TimeoutError, OSError)):
                    # 网络层失败已在 `_chat` 记过；这里只补「输出不合法」这一类。
                    self._note_error('intent', 'parse', exc)
                raise
            self._breaker_success()
            return call
        finally:
            self._slot.release()

    def _breaker_allows(self):
        with self._gate_lock:
            return time.monotonic() >= self._breaker_open_until

    def _breaker_fail(self):
        with self._gate_lock:
            self._breaker_failures += 1
            if self._breaker_failures >= BREAKER_THRESHOLD:
                self._breaker_open_until = time.monotonic() + BREAKER_COOLDOWN
                self._breaker_failures = 0

    def _breaker_success(self):
        with self._gate_lock:
            self._breaker_failures = 0
            self._breaker_open_until = 0.0

    def _chat(self, messages, max_tokens, schema=None):
        payload = {'model': self.model, 'messages': messages, 'temperature': 0, 'max_tokens': max_tokens}
        if schema:
            payload['response_format'] = {'type': 'json_schema', 'json_schema': {'schema': schema}}
        try:
            return self._post(payload)
        except HTTPError as exc:
            # 429 是本地服务拒绝（并发打满/限流），与超时分开记录，避免误判成上游慢。
            kind = 'rate_limit' if exc.code == 429 else 'http'
            self._note_error('chat', kind, f'{exc.code} {exc.reason}', status=exc.code)
            raise
        except TimeoutError as exc:
            self._note_error('chat', 'timeout', exc)
            raise
        except OSError as exc:
            self._note_error('chat', 'network', exc)
            raise

    def _post(self, payload):
        url = self.base_url + '/chat/completions'
        # 本地 llama-server 不需要鉴权：不再发 Authorization，避免把密钥写进任何链路。
        request = Request(url, data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                          headers={'Content-Type': 'application/json'}, method='POST')
        with urlopen(request, timeout=self.timeout) as response:
            body = json.loads(response.read().decode('utf-8'))
        usage = body.get('usage') or {}
        self.budget.add(usage.get('total_tokens'))
        message = body['choices'][0]['message']
        content = message.get('content')
        if not isinstance(content, str) or not content.strip():
            self._note_error('post', 'empty_content', f'content={content!r}')
        return content if isinstance(content, str) else ''


def _condition_summary(query):
    conditions = []
    if query.origin_name:
        conditions.append(f'从{query.origin_name}出发')
    conditions.append(f'{_hhmm(query.at.isoformat())} 出发')
    conditions.append(f'人均≤{query.budget:g}元')
    conditions.append(f'步行≤{query.max_walk_minutes}分钟')
    if query.avoid:
        conditions.append('避开' + '、'.join(AVOID_LABELS.get(item, item) for item in query.avoid))
    if query.category:
        conditions.append(query.category)
    if query.q:
        conditions.append(f'搜索「{query.q}」')
    return ' · '.join(conditions)


def _sentence(text):
    text = (text or '').strip()
    return text if text.endswith(('。', '！', '？')) else text + '。'


def _near_miss_line(entry, query):
    """把空态诊断翻成人话：一句一条，不把原始字段和箭头拼在一起丢给用户。"""
    kind = entry.get('kind')
    name = entry.get('name') or ''
    if kind == 'walk':
        gap = entry.get('gap') or 0
        return (f"「{name}」步行约 {entry['walk_minutes']} 分钟，"
                f"比 {query.max_walk_minutes} 分钟上限多 {gap} 分钟。")
    if kind == 'budget':
        gap = entry.get('gap') or 0
        price = entry.get('avg_price')
        price_text = f"¥{price:g}" if isinstance(price, (int, float)) else '价格待核验'
        return f"「{name}」人均 {price_text}，比 ¥{query.budget:g} 的预算高 ¥{gap:g}。"
    if kind == 'closed':
        action = entry.get('action')
        text = entry.get('text') or name
        if name and text.startswith(name):
            text = text[len(name):].strip()
        return _sentence(f"「{name}」{text}" + (f"；{action}" if action else ''))
    if kind == 'stale':
        return f"「{name}」的营业证据已过期或有冲突，暂时没法确认是否营业。"
    if kind == 'library':
        return f"「{entry.get('category', '')}」目前没有达到推荐标准的 A 级店，只有 B 级店可以看看。"
    if kind == 'area':
        return _sentence(entry.get('text') or name)
    return _sentence(entry.get('text') or name)


def narrate_detail(detail, query):
    """detail 工具的回答：只复述单店字段、公示时段与证据，不预测、不补全未知字段。"""
    if not detail:
        return '没有找到这家店的详情。'
    shop = detail['shop']
    local_at = query.at.astimezone(TZ)
    parts = [f"{shop['name']}（{shop['data_level']} 级）"]
    if shop['data_level'] != 'A':
        parts.append('字段完整度未达 A 级，只展示、不进入推荐与路线。')
    price = shop.get('avg_price')
    price_text = f"人均约 {price:g} 元" if isinstance(price, (int, float)) else '人均待核验'
    category = shop.get('category') or '类别待核验'
    address = shop.get('address') or '地址待核验'
    dishes = '、'.join(shop.get('signature_dishes') or []) or '招牌待核验'
    parts.append(f"{price_text}，{category}，地址：{address}；招牌：{dishes}。")
    if shop.get('rating') is not None:
        parts.append(f"平台评分 {shop['rating']}。")
    parts.append(f"当天（{WEEKDAY_LABELS[local_at.weekday()]}）公示营业 {detail['day_hours'] or '时段待核验'}；"
                 f"从{detail['anchor_name']}估算步行 {detail['walk_minutes']} 分钟"
                 f"（约 {detail['estimated_walk_m']} 米，非导航）。")
    arrival = datetime.fromisoformat(detail['arrival_at']).astimezone(TZ)
    end = datetime.fromisoformat(detail['service_end_at']).astimezone(TZ)
    if detail['open_now'] and detail['evidence_ok']:
        closes = datetime.fromisoformat(detail['closes_at']).astimezone(TZ)
        parts.append(f"按 {local_at:%H:%M} 出发，预计 {arrival:%H:%M} 到店、{end:%H:%M} 用餐结束，"
                     f"营业至 {closes:%H:%M}，这个时段可以去；营业证据 {len(detail['evidence_ids'])} 条，"
                     f"有效至 {detail['fresh_until'][:16].replace('T', ' ')}（非实时）。")
    elif detail['open_now']:
        parts.append(f"按 {local_at:%H:%M} 出发，预计 {arrival:%H:%M} 到店；公示时段内，"
                     f"但营业证据缺失/过期/冲突，无法确认当前是否营业。")
    else:
        parts.append(f"按 {local_at:%H:%M} 出发，预计 {arrival:%H:%M} 到店，"
                     f"无法在当天营业时段内完成 {detail['stay_minutes']} 分钟用餐。")
        window = detail.get('next_window')
        if window:
            begin = datetime.fromisoformat(window['begin']).astimezone(TZ)
            closes = datetime.fromisoformat(window['closes']).astimezone(TZ)
            parts.append(f"最近可改到 {begin:%m-%d %H:%M} 出发（营业至 {closes:%H:%M}）。")
        else:
            parts.append('未来 7 天内没有能吃满用餐时长的时段。')
    allergens = shop.get('allergens')
    if allergens is None:
        parts.append('过敏原未申报（未知），有忌口需向商家确认。')
    elif allergens:
        parts.append('申报过敏原：' + '、'.join(AVOID_LABELS.get(item, item) for item in allergens)
                     + '（申报信息，不保证无交叉污染）。')
    else:
        parts.append('申报不含海鲜/花生/乳制品/蛋类（申报信息，不保证无交叉污染）。')
    return ''.join(parts)


def narrate(result, query, fields, assumed=None):
    """Template-only explanation. Every sentence comes from returned fields.

    `assumed` 标注每个条件的来源：用户说的条件照常陈述，系统假设的条件必须写明是假设，
    不能把默认值说成用户条件。
    """
    if 'detail' in result:
        return narrate_detail(result.get('detail'), query)
    if 'route' in result:
        route = result.get('route')
        if route:
            lines = [f"今晚路线（{route.get('total_minutes')} 分钟 · 步行约 {route.get('total_estimated_walk_m')} 米 · "
                     f"人均约 ¥{route.get('estimated_cost', 0):g}）："]
            stops = route.get('stops') or []
            index = 1
            for stop in stops:
                if stop.get('type') != 'shop':
                    continue
                arrival = parse_at(stop['arrival_at']).astimezone(TZ)
                closes = parse_at(stop['closes_at']).astimezone(TZ) if stop.get('closes_at') else None
                close_text = f" · 营业至 {closes:%H:%M}" if closes else ''
                lines.append(f"{index}. {arrival:%H:%M} {stop['name']} — 停留 {stop.get('stay_minutes', 20)} 分钟{close_text}")
                index += 1
            last = stops[-1] if stops else None
            if last and last.get('type') == 'hotel':
                back = parse_at(last['arrival_at']).astimezone(TZ)
                lines.append(f"{back:%H:%M} 回到 {last['name']}（步行约 {last.get('walk_minutes', 0)} 分钟）。")
            return '\n'.join(lines)
        return result.get('empty_reason') or '没有找到符合条件的路线。'
    items = result.get('items') or []
    conditions = _condition_summary(query)
    if not items:
        # 空态优先报「最接近的那一家差在哪」，并且一句一条说清楚差多少。
        miss = result.get('near_miss') or []
        if not miss:
            return f"按当前条件（{conditions}）暂时没有能去的店，可以调整条件再试。"
        lines = [f"按当前条件（{conditions}）暂时没有能去的店。最接近的是："]
        for index, entry in enumerate(miss[:3], start=1):
            lines.append(f"{index}. {_near_miss_line(entry, query)}")
        if result.get('relax'):
            lines.append('右侧「想多几家？」可以一键放宽条件。')
        else:
            lines.append('可以调整预算、步行时间或出发时间再试。')
        return '\n'.join(lines)

    order = f'按{SORT_LABELS.get(query.sort, query.sort)}排序'
    lines = [f"按当前条件（{conditions}），共 {result['total']} 家，{order}："]
    for index, item in enumerate(items[:3], start=1):
        shop = item['shop']
        price = shop.get('avg_price')
        price_text = f"人均 ¥{price:g}" if isinstance(price, (int, float)) else '人均待核验'
        dishes = '、'.join(shop.get('signature_dishes') or [])
        extra = f" · 招牌 {dishes}" if dishes else ''
        lines.append(f"{index}. {shop['name']} — {price_text} · 步行 {item['walk_minutes']} 分钟 · "
                     f"营业至 {_hhmm(item['closes_at'])}{extra}")
    # 用 total 而不是 len(items)：limit 截断时 items 只有前 N 家，答案仍要说明列表里还有多少家。
    rest = result.get('total', len(items)) - 3
    shown = result.get('candidates_total', 0)
    tail = []
    if rest > 0:
        tail.append(f"其余 {rest} 家见列表")
    if shown > result.get('total', len(items)):
        tail.append(f"另有 {shown - result.get('total', len(items))} 家 B 级店仅展示")
    if tail:
        lines.append('；'.join(tail) + '。')
    return '\n'.join(lines)


def _hhmm(value):
    try:
        return datetime.fromisoformat(value).strftime('%H:%M')
    except (TypeError, ValueError):
        return '未知'
