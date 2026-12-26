"""工具选择 + 参数填充评测：规则 / 规则+召回 / 各小模型端点。

回答一个问题：**该不该把「下一步该干什么」的决策权交给小模型？**
如果模型在「规则已经错了」的句子上救不回来，路线 C 就该把决策尽量留在规则侧。

模式跑同一份标注集（data/eval_intent.json）：
- rules       ：parse_rules 的 tool / q / sort / soft（recommend 映射为 search）
- rules+vocab ：当前与 rules 同实现，仅保留模式名做历史对比
- <label>     ：每个 --model 端点，用 tools.tool_schema 做约束解码

用法：
    python scripts/eval_intent.py
    python scripts/eval_intent.py --model 0.5B=http://127.0.0.1:8080/v1
    python scripts/eval_intent.py --model 0.5B=http://127.0.0.1:8080/v1 \
        --model 1.5B=http://127.0.0.1:8081/v1 --model-name yewuxi-intent --json data/eval_report.json
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import tools, vocab  # noqa: E402
from app.assistant import parse_rules  # noqa: E402

DATA = ROOT / 'data' / 'candidates.json'
CASES = ROOT / 'data' / 'eval_intent.json'


def real_names(data):
    names = {shop['name'] for shop in data['shops']}
    for shop in data['shops']:
        names.update(shop.get('signature_dishes') or [])
    names.update(dish['name'] for dish in data.get('dishes') or [])
    return names


def load_cases(data):
    payload = json.loads(CASES.read_text(encoding='utf-8'))
    names = real_names(data)
    for case in payload['cases']:
        if case['tool'] not in tools.TOOLS:
            raise SystemExit(f'标注错误：未知工具 {case["tool"]}（{case["text"]}）')
        for q in case['q']:
            if q and q not in names:
                raise SystemExit(f'标注错误：{q!r} 不在数据集里（{case["text"]}）')
        if not set(_sort_alts(case['sort'])) <= {''} | set(tools.SORT_CHOICES):
            raise SystemExit(f'标注错误：未知 sort {case["sort"]}（{case["text"]}）')
        for alt in _soft_alts(case['soft']):
            if not set(alt) <= set(tools.SOFT_CHOICES):
                raise SystemExit(f'标注错误：未知 soft {case["soft"]}（{case["text"]}）')
    return payload['cases']


def rules_prediction(text, data):
    fields = parse_rules(text, data)['fields']
    # parse_rules 用 recommend，标注集与 tools.TOOLS 用 search
    tool = {'recommend': 'search'}.get(fields['tool'], fields['tool'])
    return {'tool': tool if tool in tools.TOOLS else 'search',
            'q': fields['q'] or '',
            'sort': '' if fields['sort'] == 'score' else fields['sort'],
            'soft': sorted(fields['soft'])}


def vocab_prediction(text, data):
    """规则 + 召回层直接给答案：q/sort/soft 已并入 `parse_rules`，这里只保留模式名做历史对比。"""
    return rules_prediction(text, data)


def call_model(endpoint, model, text, timeout):
    payload = {
        'model': model,
        'messages': tools.build_messages(text),
        'temperature': 0,
        'max_tokens': 64,
        'response_format': {'type': 'json_schema', 'json_schema': {'schema': tools.tool_schema(text)}},
    }
    request = Request(endpoint.rstrip('/') + '/chat/completions',
                      data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                      headers={'Content-Type': 'application/json'}, method='POST')
    with urlopen(request, timeout=timeout) as response:
        body = json.loads(response.read().decode('utf-8'))
    content = body['choices'][0]['message'].get('content') or ''
    return tools.parse_call(content, text)


def _sort_alts(value):
    """sort 可以是单值，也可以是「都可接受」的列表（口语本身有歧义时）。"""
    return value if isinstance(value, list) else [value]


def _soft_alts(value):
    """soft 是期望集合；写成 [[...], [...]] 时表示几种都可接受。"""
    if value and all(isinstance(item, list) for item in value):
        return [sorted(item) for item in value]
    return [sorted(value)]


def score(pred, case):
    parts = {'tool': pred['tool'] == case['tool'],
             'q': pred['q'] in case['q'],
             'sort': pred['sort'] in _sort_alts(case['sort']),
             'soft': sorted(pred['soft']) in _soft_alts(case['soft'])}
    parts['all'] = all(parts.values())
    return parts


def rate(rows, key):
    return f'{sum(row[key] for row in rows) / len(rows) * 100:.0f}%' if rows else '-'


def summarize(rows):
    return {'n': len(rows), 'tool': rate(rows, 'tool'), 'q': rate(rows, 'q'),
            'sort': rate(rows, 'sort'), 'soft': rate(rows, 'soft'), 'all': rate(rows, 'all')}


def percentile(values, fraction):
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * fraction))]


def run_model(label, endpoint, model, cases, data, timeout):
    rows, latencies, failures, kept_cases = [], [], [], []
    for case in cases:
        started = time.perf_counter()
        try:
            pred = call_model(endpoint, model, case['text'], timeout)
            row = score(pred, case)
        except (HTTPError, URLError, TimeoutError, OSError, ValueError, TypeError, KeyError, IndexError) as exc:
            failures.append({'text': case['text'], 'error': f'{type(exc).__name__}: {exc}'[:160]})
            continue
        latencies.append((time.perf_counter() - started) * 1000)
        kept_cases.append(case)
        rows.append(row)
    if not rows and failures:
        return {'label': label, 'unreachable': True, 'failures': failures}
    return {'label': label, 'rows': rows, 'latencies': latencies, 'failures': failures, 'cases': kept_cases}


def main():
    parser = argparse.ArgumentParser(description='工具选择 + 参数填充评测')
    parser.add_argument('--model', action='append', default=[], metavar='LABEL=URL',
                        help='OpenAI 兼容端点，可重复；例如 0.5B=http://127.0.0.1:8080/v1')
    parser.add_argument('--model-name', default='yewuxi-intent', help='请求里的 model 字段（llama-server 用 --alias）')
    parser.add_argument('--timeout', type=float, default=20.0)
    parser.add_argument('--json', help='把完整结果写到这个路径')
    args = parser.parse_args()

    data = json.loads(DATA.read_text(encoding='utf-8'))
    all_cases = load_cases(data)
    scored = [case for case in all_cases if not case.get('expect_ask_back')]
    ask_back = [case for case in all_cases if case.get('expect_ask_back')]

    rules_rows = [score(rules_prediction(case['text'], data), case) for case in scored]
    vocab_rows = [score(vocab_prediction(case['text'], data), case) for case in scored]
    rules_wrong = [case for case, row in zip(scored, rules_rows) if not row['all']]

    # 召回层上限：期望的 q 是否进了候选。进不去的话，模型再聪明也选不到。
    recall_hits = []
    for case in scored:
        wanted = [q for q in case['q'] if q]
        if wanted:
            cands = tools.candidates(case['text'])['q']
            recall_hits.append(any(q in cands for q in wanted))

    print(f'标注集：{len(all_cases)} 句（计入模型评分 {len(scored)}，规则侧追问 {len(ask_back)}）')
    print(f'规则已全对：{len(scored) - len(rules_wrong)} / {len(scored)}；规则未全对 {len(rules_wrong)} 句')
    if recall_hits:
        print(f'召回层 q 覆盖率（期望 q 进候选）：{sum(recall_hits)}/{len(recall_hits)}'
              f' = {sum(recall_hits) / len(recall_hits) * 100:.0f}%')
    print()

    header = f'{"模式":<14}{"n":>4}{"tool":>7}{"q":>7}{"sort":>7}{"soft":>7}{"全对":>7}{"规则错处全对":>14}'
    print(header)
    print('-' * len(header))
    report = {'cases': len(scored), 'ask_back': len(ask_back), 'modes': {}}
    for label, rows in (('rules', rules_rows), ('rules+vocab', vocab_rows)):
        wrong_rows = [row for case, row in zip(scored, rows) if case in rules_wrong]
        print(f'{label:<14}{len(rows):>4}{rate(rows, "tool"):>7}{rate(rows, "q"):>7}'
              f'{rate(rows, "sort"):>7}{rate(rows, "soft"):>7}{rate(rows, "all"):>7}'
              f'{rate(wrong_rows, "all"):>14}')
        report['modes'][label] = {'overall': summarize(rows), 'on_rules_wrong': summarize(wrong_rows)}

    for spec in args.model:
        label, _, endpoint = spec.partition('=')
        if not endpoint:
            raise SystemExit(f'--model 需要 LABEL=URL 形式：{spec}')
        outcome = run_model(label, endpoint, args.model_name, scored, data, args.timeout)
        if outcome.get('unreachable'):
            print(f'{label:<14}端点不可达或全部失败：{endpoint}（{len(outcome["failures"])} 句）')
            report['modes'][label] = {'unreachable': True, 'failures': outcome['failures']}
            continue
        rows, latencies = outcome['rows'], outcome['latencies']
        wrong_rows = [row for case, row in zip(outcome['cases'], rows) if case in rules_wrong]
        print(f'{label:<14}{len(rows):>4}{rate(rows, "tool"):>7}{rate(rows, "q"):>7}'
              f'{rate(rows, "sort"):>7}{rate(rows, "soft"):>7}{rate(rows, "all"):>7}'
              f'{rate(wrong_rows, "all"):>14}')
        p50, p95 = percentile(latencies, 0.5), percentile(latencies, 0.95)
        print(f'{"":<14}延迟 p50 {p50:.0f}ms / p95 {p95:.0f}ms；失败 {len(outcome["failures"])} 句')
        report['modes'][label] = {
            'overall': summarize(rows), 'on_rules_wrong': summarize(wrong_rows),
            'latency_p50_ms': round(p50, 1), 'latency_p95_ms': round(p95, 1),
            'failures': outcome['failures']}

    if args.json:
        out_path = Path(args.json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(f'\n完整结果已写入 {args.json}')


if __name__ == '__main__':
    main()
