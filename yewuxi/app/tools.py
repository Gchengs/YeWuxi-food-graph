"""Agent 工具集：把 domain 的能力显式成「模型可选的工具」，并给出受约束的调用 schema。

路线 C（决策分层）的分工：

- **规则决定**：时间、预算、步行、忌口、已知类别、是否该追问——这些有确定性答案，0.2ms 且不会错。
- **模型决定**：规则定不了「下一步该干什么」时，在**枚举约束**下选一个工具并填参数。
  工具只有三个（找店 / 排行程 / 查某家店），参数只有 q / sort / soft，且全部是 enum。

为什么参数要 enum 化：0.5B 模型自由生成搜索词会编出数据集里不存在的菜名和店名。
把召回层给的 top-N 真实名字当 enum，模型只能「从清单里挑」，编不出来。

本模块不联网、不读数据、不做业务判断；只定义枚举、prompt 与输出校验。
"""
from __future__ import annotations

import json

from . import lexicon, vocab

# 工具枚举。`ask_back`（追问）不在这里：缺参数时该不该追问是确定性判断，交给规则。
TOOLS = {
    'search': '找店、推荐、按条件筛选',
    'route': '排行程、规划路线、怎么走',
    'detail': '问某一家店的具体信息（几点关门、人均、地址、招牌菜）',
}
SORT_CHOICES = tuple(key for key in lexicon.SORT_KEYS if key != 'score')
SOFT_CHOICES = tuple(key for key, _, _ in lexicon.SOFT_PREFERENCES)
# prompt 体积主要由 q 候选决定：8 个足够区分，又能把 prompt 压在小模型吃得下的范围。
Q_TOP_N = 8

SYSTEM = ('你是工具选择器，只输出 JSON，不要解释。'
          'tool=search 找店推荐；tool=route 排行程或路线；tool=detail 问某家店的具体信息。'
          'q 只能从候选里选或留空；sort 与 soft 只在用户明确要求时才填，否则留空。')


def candidates(text: str, top_n: int = Q_TOP_N) -> dict:
    """本句的 q 候选（真实菜名/店名），以及固定枚举。"""
    found = vocab.candidates_for_llm(text, top_n)
    return {'q': found['q'][:top_n], 'sort': list(SORT_CHOICES), 'soft': list(SOFT_CHOICES)}


def tool_schema(text: str, top_n: int = Q_TOP_N) -> dict:
    """约束解码用的 JSON Schema（llama.cpp `response_format.json_schema.schema`）。

    所有字段都 required：约束解码下缺字段等于让模型自由发挥，宁可让它显式填空串。
    """
    found = candidates(text, top_n)
    return {
        'type': 'object',
        'properties': {
            'tool': {'enum': list(TOOLS)},
            'q': {'enum': [''] + found['q']},
            'sort': {'enum': [''] + found['sort']},
            'soft': {'type': 'array', 'items': {'enum': found['soft']}},
        },
        'required': ['tool', 'q', 'sort', 'soft'],
        'additionalProperties': False,
    }


def build_messages(text: str, top_n: int = Q_TOP_N) -> list[dict]:
    """短 prompt：候选清单 + 枚举说明，不塞数据集全量。"""
    found = candidates(text, top_n)
    user = (f'用户：{text}\n'
            f'候选菜名或店名：{"、".join(found["q"]) or "无"}\n'
            f'sort 可选：{"、".join(found["sort"])}（留空表示综合分）\n'
            f'soft 可选：{"、".join(found["soft"])}')
    return [{'role': 'system', 'content': SYSTEM}, {'role': 'user', 'content': user}]


def _json_object(content: str) -> dict:
    text = (content or '').strip()
    if text.startswith('```'):
        text = text.split('\n', 1)[-1].rsplit('```', 1)[0]
    start, end = text.find('{'), text.rfind('}')
    if start < 0 or end <= start:
        raise ValueError('no JSON object')
    value = json.loads(text[start:end + 1])
    if not isinstance(value, dict):
        raise ValueError('JSON is not an object')
    return value


def parse_call(content: str, text: str, top_n: int = Q_TOP_N) -> dict:
    """校验模型输出，任何越界值都直接报错（调用方降级回规则），绝不半信半疑地用。

    校验项：tool 在工具枚举内；q 必须是本次候选之一或空串；sort/soft 在受控词表内。
    """
    value = _json_object(content)
    tool = value.get('tool')
    if tool not in TOOLS:
        raise ValueError(f'unknown tool: {tool!r}')
    q = value.get('q') or ''
    if not isinstance(q, str):
        raise ValueError('q must be a string')
    allowed_q = set(candidates(text, top_n)['q'])
    if q and q not in allowed_q:
        raise ValueError(f'q not in candidates: {q!r}')
    sort = value.get('sort') or ''
    if sort not in ('',) + SORT_CHOICES:
        raise ValueError(f'unknown sort: {sort!r}')
    soft = value.get('soft') or []
    if not isinstance(soft, list) or any(item not in SOFT_CHOICES for item in soft):
        raise ValueError(f'unknown soft: {soft!r}')
    return {'tool': tool, 'q': q, 'sort': sort, 'soft': sorted(set(soft))}
