"""词表召回层：把用户口语映射成 top-N 受控候选，供规则层兜底与小模型枚举。

为什么需要这一层：词表是**单词级**的，而用户说的是复合表达（「不吃海鲜」「对海鲜过敏」
「不要辣的海鲜」）。直接拿整句去查词表会全部落空，所以这里做三件事：

1. **最长子串匹配**：在文本里找所有出现的 surface，长词优先、已被覆盖的区间不再重复命中，
   避免「火锅」和「火锅店」同时召回。
2. **否定范围判定**：食材词只有在否定触发词紧邻（前后 3 字内、且中间没有分隔符）时才算忌口。
   否则「海鲜面」「不要辣的海鲜」会把海鲜误判成忌口——忌口是硬过滤，误判代价很大。
3. **动态枚举候选**：小模型（0.5B）不适合从 600 个候选里选，也不适合自由生成搜索词。
   这里把召回结果压成 top-N 菜名/店名列表，交给约束解码当 enum 用。

定位：本层只做**候选生成**，不做最终决策。规则层（`parse_rules`）能覆盖的走规则，
覆盖不到的（`covered == 0` / `unresolved`）才用这里的候选。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .lexicon import AVOID_TRIGGER, SOFT_PREFERENCES, SORT_KEYS

ROOT = Path(__file__).resolve().parents[1]
VOCAB_PATH = ROOT / 'data' / 'vocab.json'

# 否定触发词与食材之间的最大间隔。取值小是为了避免误判：
# 「不要辣的海鲜」里「不要」离「海鲜」有 3 字以上，不会把海鲜算成忌口。
NEGATION_WINDOW = 3
# 触发词与食材之间出现这些分隔符时，否定不成立（已经是另一个分句了）
SEPARATORS = '，,、；;。！？!? 　'

# 需要按否定语境判定的类型
NEGATABLE_KINDS = frozenset({'allergen'})

# 排序与软偏好的枚举是固定的，直接给全集，不占 prompt
ALL_SOFT = tuple(key for key, _, _ in SOFT_PREFERENCES)
ALL_SORT = tuple(SORT_KEYS)


@dataclass(frozen=True)
class Hit:
    surface: str
    kind: str
    target: str
    source: str
    start: int
    end: int
    negated: bool = False

    @property
    def weight(self) -> tuple:
        """排序权重：长词优先 → 派生优于机械剥词 → 位置靠前优先。"""
        source_rank = {'derived': 0, 'curated': 1, 'expanded': 2}.get(self.source, 3)
        return (-(self.end - self.start), source_rank, self.start)


def _load(path: Path | None = None) -> dict:
    p = path or VOCAB_PATH
    if not p.exists():
        return {'index': {}, 'stats': {}}
    return json.loads(p.read_text(encoding='utf-8'))


@lru_cache(maxsize=1)
def index() -> dict:
    """surface -> [{kind, target, source}]，懒加载并缓存。"""
    return _load().get('index', {})


def reload() -> None:
    """词表重建后调用，丢弃缓存。"""
    index.cache_clear()


def _is_negated(text: str, start: int, end: int) -> bool:
    """否定触发词是否紧邻该词（前后 NEGATION_WINDOW 字内，且中间无分隔符）。"""
    left = text[max(0, start - NEGATION_WINDOW):start]
    right = text[end:end + NEGATION_WINDOW]
    if any(sep in left or sep in right for sep in SEPARATORS):
        return False
    return bool(AVOID_TRIGGER.search(left) or AVOID_TRIGGER.search(right))


def match(text: str, *, include_unnegated: bool = False) -> list[Hit]:
    """最长子串匹配。返回按权重降序的命中列表。

    忌口（allergen）只在**否定语境**下产出：默认丢弃未否定的食材词，
    否则「海鲜面」「三文鱼饭」会被下游当成「要避开海鲜」——忌口是硬过滤，
    误判代价远大于漏判。`include_unnegated=True` 仅供调试。
    """
    if not text:
        return []
    vocab = index()
    surfaces = sorted((s for s in vocab if s and s in text), key=len, reverse=True)
    occupied: list[tuple[int, int]] = []
    hits: list[Hit] = []

    for surface in surfaces:
        start = text.find(surface)
        while start != -1:
            end = start + len(surface)
            if not any(s < end and start < e for s, e in occupied):
                occupied.append((start, end))
                for item in vocab[surface]:
                    negated = False
                    if item['kind'] in NEGATABLE_KINDS:
                        negated = _is_negated(text, start, end)
                        if not negated and not include_unnegated:
                            continue
                    hits.append(Hit(surface=surface, kind=item['kind'],
                                    target=item['target'], source=item['source'],
                                    start=start, end=end, negated=negated))
            start = text.find(surface, start + 1)

    hits.sort(key=lambda h: h.weight)
    return hits


def recall(text: str, top_n: int = 30) -> dict:
    """按类型分组的召回结果，便于调试与前端展示。"""
    hits = match(text)
    grouped: dict[str, list[Hit]] = {}
    for h in hits:
        grouped.setdefault(h.kind, []).append(h)
    out = {}
    for kind, items in grouped.items():
        seen, uniq = set(), []
        for h in items:
            if h.target in seen:
                continue
            seen.add(h.target)
            uniq.append(h)
        out[kind] = uniq[:top_n]
    return out


def avoid_codes(text: str) -> list[str]:
    """否定语境下命中的忌口枚举（去重、排序）。未否定的食材词一律不算。"""
    return sorted({h.target for h in match(text) if h.kind in NEGATABLE_KINDS and h.negated})


def candidates_for_llm(text: str, top_n: int = 25) -> dict:
    """给小模型的动态枚举候选。

    - `q`    ：菜名/店名候选，按匹配权重取 top-N，直接作为 JSON Schema 的 enum，
               这样小模型只做「从清单里挑」而不是「凭空造词」。
    - `soft` / `sort`：枚举固定，给全集（3 / 5 个，几乎不占 prompt）。
    - `avoid`：否定语境下命中的忌口。这里只是**候选**，最终是否生效由规则层决定，
               但词表补充的别名（带鱼、三文鱼等）只有走这条路才能被识别到。
    """
    hits = match(text)
    q_candidates: list[str] = []
    avoid = avoid_codes(text)
    seen: set[str] = set()
    for h in hits:
        if h.kind in NEGATABLE_KINDS:
            continue
        if h.kind not in ('dish', 'shop'):
            continue
        if h.target in seen:
            continue
        seen.add(h.target)
        q_candidates.append(h.target)
        if len(q_candidates) >= top_n:
            break
    return {
        'q': q_candidates,
        'soft': list(ALL_SOFT),
        'sort': list(ALL_SORT),
        'avoid': avoid,
        'hit_kinds': sorted({h.kind for h in hits}),
        'hit_count': len(hits),
    }


def llm_schema(text: str, top_n: int = 25) -> dict:
    """生成约束解码用的 JSON Schema（llama.cpp 的 response_format.schema）。"""
    cand = candidates_for_llm(text, top_n)
    q_enum = [''] + cand['q'][:top_n]
    return {
        'type': 'object',
        'properties': {
            'q': {'enum': q_enum},
            'soft': {'type': 'array', 'items': {'enum': cand['soft']}},
            'sort': {'enum': [''] + [s for s in cand['sort'] if s != 'score']},
        },
        'required': [],
        'additionalProperties': False,
    }
