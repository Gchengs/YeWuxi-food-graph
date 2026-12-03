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

from . import rag
from .domain import DEMO_AT, TZ, Query, parse_at, plan_route, recommend
from .schema import ALLERGENS

DEFAULT_BASE_URL = 'http://127.0.0.1:3001/v1'   # FreeLLMAPI 默认端口；也可指向 DeepSeek 等兼容端点
DEFAULT_MODEL = 'auto:fast'
KEY_FILE = Path(__file__).resolve().parents[1] / 'data' / '.llm_key'

STOP_ALIASES = {'酒店', '民宿', '夜栖酒店', '演示', '片区'}
AVOID_WORDS = {'海鲜': 'seafood', '花生': 'peanut', '牛奶': 'milk', '奶制品': 'milk', '鸡蛋': 'egg'}
AVOID_LABELS = {'seafood': '海鲜', 'peanut': '花生', 'milk': '乳制品', 'egg': '蛋类'}
CN_DIGITS = {'零': 0, '一': 1, '二': 2, '两': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9}
QUERY_HINT = re.compile(r'吃|店|夜|住|酒店|人均|预算|步行|亲子|孩子|路线|行程|推荐|附近|宵夜|夜宵')
SEMANTIC_HINT = re.compile(r'氛围|本地人|老店|拍照|故事|清淡|特色|巷子|隐藏|宝藏|适合|感觉|地道|传统|热的|甜品|小吃|小笼|面馆')


def _cn_number(value):
    if not value:
        return None
    if value == '十':
        return 10
    if '十' in value:
        tens, _, ones = value.partition('十')
        return (CN_DIGITS.get(tens, 1) if tens else 1) * 10 + (CN_DIGITS.get(ones, 0) if ones else 0)
    return CN_DIGITS.get(value[0])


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


def parse_rules(text, data, base=None):
    """Extract Query fields without any network access. `covered` counts explicit signals."""
    base = base or parse_at(data.get('demo_at') or DEMO_AT)
    notes = []
    covered = 0
    hotel_id = data['hotels'][0]['id'] if data['hotels'] else 'H01'
    area_id = ''
    defaults = data.get('defaults') if isinstance(data.get('defaults'), dict) else {}
    budget = defaults.get('budget', 40)
    walk_minutes = defaults.get('max_walk_minutes', 15)
    family = False
    avoid = []
    category = ''
    q = ''
    limit = 10
    duration = defaults.get('duration', 60)
    tool = 'recommend'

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
        covered += 1
    elif chosen_area:
        area_id = chosen_area
        hotel_id = next((h['id'] for h in data['hotels'] if h.get('area_id') == area_id), hotel_id)
        covered += 1

    for pattern in (r'人均\s*(\d{1,4})', r'预算\s*(\d{1,4})', r'不超过\s*(\d{1,4})', r'(\d{1,4})\s*(?:元|块)'):
        match = re.search(pattern, text)
        if match:
            value = int(match.group(1))
            if 1 <= value <= 1000:
                budget = value
                covered += 1
            break

    walk_matched = False
    for pattern in (r'步行\s*(\d{1,2})\s*分钟', r'走\s*(\d{1,2})\s*分钟', r'(\d{1,2})\s*分钟(?:内|以内|之内)'):
        match = re.search(pattern, text)
        if match:
            value = int(match.group(1))
            if 1 <= value <= 60:
                walk_minutes = value
                walk_matched = True
                covered += 1
            break

    if re.search(r'亲子|孩子|小孩|带娃|儿童|一家三口|家庭', text):
        family = True
        covered += 1

    if re.search(r'不吃|不想吃|忌口|过敏|避免|不能吃', text):
        for word, code in AVOID_WORDS.items():
            if word in text and code not in avoid:
                avoid.append(code)
        if not avoid and '辣' in text:
            notes.append('数据没有辣度硬过滤字段，已忽略“不吃辣”')
        if avoid:
            covered += 1

    for item in sorted({s['category'] for s in data['shops']}, key=len, reverse=True):
        if item in ('夜宵', '宵夜'):
            continue
        if item in text:
            category = item
            covered += 1
            break

    for name in sorted({d['name'] for d in data.get('dishes', [])}, key=len, reverse=True):
        if name in text:
            q = name
            category = ''
            covered += 1
            break

    at = _parse_clock(text, base)
    if at:
        covered += 1
    else:
        at = base

    if re.search(r'路线|行程|安排|规划|怎么走|回酒店|返程|吃完', text):
        tool = 'route'
        covered += 1
    hours = re.search(r'(\d{1,3}|[一二两三四五六七八九十]{1,3})\s*(?:个)?小时', text)
    if hours:
        value = int(hours.group(1)) if hours.group(1).isdigit() else _cn_number(hours.group(1))
        if value:
            duration = max(20, min(120, value * 60))
            covered += 1
    elif tool == 'route' and not walk_matched:
        minutes = re.search(r'(\d{1,3})\s*分钟', text)
        if minutes:
            duration = max(20, min(120, int(minutes.group(1))))
            covered += 1

    count = re.search(r'(?:前|top\s*)?(\d{1,2})\s*家', text)
    if count and 1 <= int(count.group(1)) <= 50:
        limit = int(count.group(1))
        covered += 1

    return {'fields': {'hotel_id': hotel_id, 'area_id': area_id, 'at': at, 'budget': budget,
                       'max_walk_minutes': walk_minutes, 'family': family, 'avoid': tuple(avoid),
                       'category': category, 'q': q, 'limit': limit, 'duration': duration, 'tool': tool},
            'covered': covered, 'notes': notes}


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
        timeout = float(os.environ.get('YEWUXI_LLM_TIMEOUT', '30'))
    except ValueError:
        timeout = 30.0
    try:
        daily_tokens = int(os.environ.get('YEWUXI_LLM_DAILY_TOKENS', '200000'))
    except ValueError:
        daily_tokens = 200000
    narrate = os.environ.get('YEWUXI_LLM_NARRATE', '0').lower() in ('1', 'true', 'yes')
    if urlsplit(base_url or DEFAULT_BASE_URL).scheme not in ('http', 'https'):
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

    def ask(self, text, data):
        if not isinstance(text, str):
            raise ValueError('请用一句话描述需求')
        text = ' '.join(text.split())
        if not 1 <= len(text) <= 200:
            raise ValueError('描述须为1至200字')

        intent = self._intent(text, data)
        fields = intent['fields']
        params = {'hotel_id': fields['hotel_id'], 'at': fields['at'].isoformat(),
                  'budget': str(fields['budget']), 'max_walk_minutes': str(fields['max_walk_minutes']),
                  'family': 'true' if fields['family'] else 'false', 'avoid': ','.join(fields['avoid']),
                  'category': fields['category'], 'q': fields['q'], 'limit': str(fields['limit']),
                  'duration': str(fields['duration'])}
        if fields['area_id']:
            params['area_id'] = fields['area_id']
        query = Query.from_params(params, data)
        retrieval, candidate_ids = (None, None)
        if fields['tool'] != 'route':
            retrieval, candidate_ids = self._retrieve(text, query)
        result = (plan_route(data, query) if fields['tool'] == 'route'
                  else recommend(data, query, candidate_ids=candidate_ids))
        answer = narrate(result, query, fields)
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

        notes = list(intent['notes'])
        if intent['covered'] == 0 and not intent['llm_called']:
            notes.append('未识别到明确筛选项，已使用默认演示条件')
        return {'answer': answer,
                'intent': {'method': intent['method'], 'tool': fields['tool'], 'covered': intent['covered'],
                           'fields': {'hotel_id': fields['hotel_id'], 'area_id': fields['area_id'],
                                      'at': fields['at'].isoformat(), 'budget': fields['budget'],
                                      'max_walk_minutes': fields['max_walk_minutes'], 'family': fields['family'],
                                      'avoid': list(fields['avoid']), 'category': fields['category'],
                                      'q': fields['q'], 'limit': fields['limit'], 'duration': fields['duration']},
                           'notes': notes},
                'query': query.public(), 'result': result, 'retrieval': retrieval,
                'llm': {'enabled': self.llm_enabled, 'called': intent['llm_called'],
                        'polished': polished, 'tokens_today': self.budget.used},
                'degraded': intent['covered'] == 0 and not intent['llm_called'], 'mode': data.get('mode', 'demo')}

    def _retrieve(self, text, query):
        index = rag.get_rag_index()
        if not index.available:
            return None, None
        if not query.q and not SEMANTIC_HINT.search(text):
            return None, None
        hits = index.search(text, k=20)
        if hits is None:
            return None, None
        if not hits:
            return {'chunks': 0, 'shop_ids': [], 'citations': []}, None
        shop_ids = sorted({hit['shop_id'] for hit in hits if hit.get('shop_id')})
        candidate_ids = set(shop_ids) if len(shop_ids) >= 3 else None
        citations = [{'chunk_id': hit['chunk_id'], 'type': hit.get('type'),
                      'shop_id': hit.get('shop_id'), 'evidence_id': hit.get('evidence_id'),
                      'score': hit.get('score'), 'text': (hit.get('text') or '')[:160]}
                     for hit in hits[:5]]
        return {'chunks': len(hits), 'shop_ids': shop_ids, 'citations': citations}, candidate_ids

    def _intent(self, text, data):
        key = (id(data), text)
        with self._lock:
            cached = self._cache.get(key)
        if cached is not None:
            return cached

        rules = parse_rules(text, data)
        fields, method, called = rules['fields'], 'rules', False
        notes = list(rules['notes'])
        if (rules['covered'] == 0 and len(text) >= 4 and QUERY_HINT.search(text)
                and self.llm_enabled and self.budget.remaining() >= 200):
            try:
                parsed = self._llm_intent(text, data)
            except Exception:
                parsed = None
            if parsed is not None:
                called = True
                if parsed:
                    fields = {**fields, **parsed}
                    method = 'llm'
                else:
                    notes.append('模型未返回可核验字段，已用规则默认值')
        intent = {'fields': fields, 'method': method, 'covered': rules['covered'],
                  'notes': notes, 'llm_called': called}
        with self._lock:
            if len(self._cache) >= 128:
                self._cache.clear()
            self._cache[key] = intent
        return intent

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
                'family(true/false), avoid(array), category, q(只填具体菜名或店名), duration(20-120), '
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
    if isinstance(value.get('family'), bool):
        if not value['family'] or re.search(r'亲子|孩子|小孩|带娃|儿童|家庭', text):
            result['family'] = value['family']
    if isinstance(value.get('avoid'), list) and re.search(r'不吃|不想吃|忌口|过敏|避免|不能吃', text):
        result['avoid'] = tuple(sorted({item for item in value['avoid'] if item in ALLERGENS}))
    categories = {s['category'] for s in data['shops']} - {'夜宵', '宵夜'}
    if value.get('category') in categories:
        result['category'] = value['category']
    q = value.get('q')
    if isinstance(q, str) and q.strip():
        token = q.strip()[:100]
        names = ({s['name'] for s in data['shops']}
                 | {dish for s in data['shops'] for dish in s.get('signature_dishes', [])}
                 | {d['name'] for d in data.get('dishes', [])})
        if any(token in name for name in names if name):
            result['q'] = token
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


def narrate(result, query, fields):
    """Template-only explanation. Every sentence comes from returned fields."""
    if 'route' in result:
        route = result.get('route')
        if route:
            return route['share_text']
        return result.get('empty_reason') or '没有找到符合条件的路线。'
    items = result.get('items') or []
    if not items:
        return result.get('empty_reason') or '没有符合条件的店铺。'
    parts = [f"按人均≤{query.budget:g}元、步行≤{query.max_walk_minutes}分钟"]
    if query.family:
        parts.append('、亲子友好')
    if query.avoid:
        parts.append('、避开' + '、'.join(AVOID_LABELS.get(item, item) for item in query.avoid))
    parts.append(f"，共 {result['total']} 家符合条件，按可解释评分排序：")
    for item in items[:3]:
        shop = item['shop']
        parts.append(f"{shop['name']}：人均约{shop['avg_price']:g}元，步行约{item['walk_minutes']}分钟，"
                     f"营业至{_hhmm(item['closes_at'])}，招牌{'、'.join(shop['signature_dishes'])}；"
                     f"评分{item['score']}。")
    if len(items) > 3:
        parts.append(f"其余 {len(items) - 3} 家见列表。")
    parts.append('距离是直线换算的步行估算，非导航；营业信息不是实时状态。')
    return ''.join(parts)


def _hhmm(value):
    try:
        return datetime.fromisoformat(value).strftime('%H:%M')
    except (TypeError, ValueError):
        return '未知'
