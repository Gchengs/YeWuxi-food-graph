"""构建扩展词表 data/vocab.json（召回层用，不塞进模型 prompt）。

背景：2C2G 上跑 0.5B 小模型时，把 600+ 候选直接写进 JSON Schema 会让 prefill 涨到
800+ token、选择空间过大。分层后词表只给**召回层**用：先按本表取 top-30 候选，
再让小模型在 top-30 枚举里选 `q` / `soft` / `sort`。

词条来源三类，全部可审查：
- derived  ：从 data/candidates.json 机械提取（招牌菜、菜品明细、类别、店名核心词）
- expanded ：对 derived 词做机械变换（剥括号、剥地名/修饰前缀），surface 是变体，
             target 始终指向数据里真实存在的值
- curated  ：本文件内显式列出的种子表（口味、做法、场景、人群），人工可逐条审阅

硬约束（防幻觉）：任何条目的 target 必须能在数据集或受控枚举里找到，否则丢弃并计入
dropped，**绝不写进词表**。surface 可以是任意口语变体，target 不允许凭空出现。

用法：
    python scripts/build_vocab.py            # 写 data/vocab.json
    python scripts/build_vocab.py --check    # 只报告不写文件（CI 用）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.lexicon import ALLERGEN_ALIASES, CATEGORY_CONCEPTS, SOFT_PREFERENCES, SORT_KEYS

DATA = ROOT / "data" / "candidates.json"
OUT = ROOT / "data" / "vocab.json"

# --------------------------------------------------------------------------
# curated 种子表：口味 / 做法 / 场景 / 人群。
# target 一律是受控枚举或真实菜名；写错会在校验阶段被丢弃并报错。
# --------------------------------------------------------------------------

# 口味词 → 软偏好。库里 spicy/seating 多数未核验，所以只作提示，不作硬过滤。
TASTE_TO_SOFT = {
    'not_spicy': ('不辣', '微辣', '免辣', '清淡', '怕辣', '别放辣', '不要辣', '少辣', '不吃辣',
                  '清谈', '淡口', '养胃'),
    'seating': ('有座位', '能坐', '坐会儿', '坐下', '堂食', '有位置', '坐着吃', '坐着',
                '有凳子', '能坐着'),
    'heritage': ('老字号', '老店', '百年', '地道', '本地人', '传统', '老味道', '老派',
                 '有年头', '祖传', '老字号店'),
}

# 做法 / 口味词 → 菜名里的关键字。用于把「辣的」这类说法召回真实菜品。
# 关键字必须能在数据里命中至少一个菜名，否则整组被丢弃。
TASTE_TO_KEYWORD = {
    '辣': ('辣', '麻辣', '香辣', '酸辣', '红油', '水煮', '干锅', '毛血旺', '锡帮辣菜'),
    '甜': ('糖醋', '甜', '蜜汁', '梅汁', '拔丝', '豆沙', '桂花'),
    '酸': ('酸', '酸汤', '醋', '梅汁', '酸辣'),
    '鲜': ('鲜', '虾', '蟹', '鱼', '海鲜', '鸡汤', '银丝'),
    '咸': ('酱', '腌', '卤', '咸', '熏'),
    '炸': ('炸', '酥', '油赞子', '麻花', '排条'),
    '烤': ('烤', '炙', '炭'),
    '汤': ('汤', '羹', '馄饨', '面'),
    '面': ('面', '拌面', '汤面', '银丝面', '阳春面'),
    '饭': ('饭', '炒饭', '煲', '盖饭'),
    '肉': ('肉', '排骨', '牛肉', '猪肉', '鳝', '鸡', '鸭', '鱼'),
    '素': ('素', '菜', '豆腐', '菌', '笋', '青菜'),
}

# 场景 / 人群词 → 排序意图或软偏好。
# 纪律：只收「明确在比较」的词。时间词（凌晨/半夜/深夜）与步行词（步行/溜达）**不许**进排序表——
# 「步行15分钟」是步行上限、「凌晨1点」是时刻，混进排序会把硬约束改成排序偏好。
SCENE_TO_TARGET = {
    'distance': ('最近的', '离我近', '近一点', '近点', '就近', '走路近', '少走路', '不远',
                 '周边', '旁边', '楼下', '门口', '走少点路', '少走点', '不想走太远', '别走太远',
                 '走不动'),
    'price': ('最便宜', '便宜', '实惠', '不贵', '性价比', '省钱', '便宜的', '平价', '穷',
              '学生党', '预算紧', '别太贵', '太贵', '划算', '最划算'),
    'rating': ('评分最高', '口碑最好', '最好吃', '最火', '人气最高', '评分高', '好评',
               '大家推荐', '网红', '排队', '人多', '人多的', '人气旺'),
    'late': ('营业到最晚', '开到最晚', '还开着', '最晚打烊', '通宵', '开到半夜', '半夜还开',
             '凌晨还开'),
    'heritage': ('最老', '最地道', '最传统', '老字号', '本地人常去'),
}

# 夜宵/宵夜是时段不是品类（与 lexicon.TIME_PSEUDO_CATEGORIES 一致）：不映射类别，
# 只作为召回时的搜索词。
TIME_SURFACES = ('夜宵', '宵夜', '深夜食堂', '夜里吃', '半夜吃', '晚间', '夜里')

# 忌口别名补充：现有 ALLERGEN_ALIASES 只有 25 个词，而忌口是硬过滤，错漏代价大，
# 所以把常见食材补全。target 必须是 ALLERGEN_ALIASES 里已有的枚举。
EXTRA_ALLERGEN = {
    'seafood': ('贝壳', '蛤', '蚬', '带鱼', '三文鱼', '金枪鱼', '鳗', '鳗鱼', '海参',
                '鲍鱼', '螃蟹', '大虾', '基围虾', '小龙虾', '海带', '紫菜'),
    'milk': ('乳', '奶', '酸奶', '黄油', '炼乳', '奶昔'),
    'egg': ('蛋', '蛋制品', '蛋白', '蛋清', '蛋黄', '卤蛋', '皮蛋'),
    'peanut': ('核桃', '杏仁', '腰果', '夏威夷果', '松子'),
}

# 场景词补充：口语里常见的说法，映射到已有排序意图。
EXTRA_SCENE = {
    'distance': ('腿累', '不想走', '少走点', '近便', '走路过去'),
    'late': ('熬夜', '赶稿', '通宵加班', '加班狗', '下夜班'),
    'price': ('手头紧', '月底', '吃土', 'AA', '穷学生'),
}

# 剥词规则：surface 变体生成用。target 不变，仍指向真实菜名。
PAREN = re.compile(r'[（(][^）)]*[）)]')
LEADING_MODIFIERS = ('老式', '手工', '秘制', '招牌', '特制', '精选', '现做', '传统', '古法',
                     '自家制', '无锡', '苏式', '江南', '老无锡')
TRAILING_MODIFIERS = ('小份', '大份', '中份', '一份', '单人', '双人', '套餐', '拼盘')
# 类别名去后缀，得到更口语的说法
CATEGORY_SUFFIXES = ('店', '馆', '厅', '场所', '相关', '(综合风味)', '（综合风味）')

# 店名里剥离的通用词，剩下的才是「字号」。
# 注意不能剥「记/号/楼/阁/坊/轩/居」等——它们是字号的一部分，
# 剥掉会把「王兴记」变成「王兴」，召回到错误的词。
SHOP_NOISE = re.compile(r'（.*?）|\(.*?\)|无锡|酒店|饭店|餐厅|酒楼|分店|总店|老|新')

# signature_dishes 里的纯噪声：不是菜名也不是类别，直接丢弃
DISH_NOISE = re.compile(r'餐饮|服务|相关|场所|、')


def load_data(path: Path = DATA) -> dict:
    raw = path.read_text(encoding='utf-8')
    data = json.loads(raw)
    data['_fingerprint'] = hashlib.sha1(raw.encode('utf-8')).hexdigest()[:16]
    return data


# --------------------------------------------------------------------------
# derived：机械提取
# --------------------------------------------------------------------------

def derive(data: dict) -> list[dict]:
    shops = data['shops']
    entries: list[dict] = []
    seen: set[tuple] = set()

    def add(surface, kind, target, source, note=''):
        surface = (surface or '').strip()
        if not surface:
            return
        key = (surface, kind, target)
        if key in seen:
            return
        seen.add(key)
        entries.append({'surface': surface, 'kind': kind, 'target': target,
                        'source': source, 'note': note})

    # 类别：全名 + 去后缀的口语说法
    categories = sorted({s.get('category') for s in shops if s.get('category')})
    bare_to_cat: dict[str, str] = {}
    for cat in categories:
        add(cat, 'category', cat, 'derived', '类别全名')
        bare = cat
        for suffix in CATEGORY_SUFFIXES:
            if bare.endswith(suffix) and len(bare) > len(suffix) + 1:
                bare = bare[: -len(suffix)]
        if bare != cat:
            bare_to_cat[bare] = cat
            add(bare, 'category', cat, 'expanded', f'去后缀 ← {cat}')

    # 招牌菜。注意 signature_dishes 并不干净：里面混着类别名（「中餐」「江浙菜」）、
    # 时段词（「夜宵」）和纯噪声（「餐饮服务,餐饮相关场所,餐饮相关」）。当菜名召回会误导，
    # 所以先分类再入表。
    cat_set = set(categories)
    concept_surfaces = {s for _, surfaces, _ in CATEGORY_CONCEPTS for s in surfaces}
    for s in shops:
        for dish in (s.get('signature_dishes') or []):
            if not (isinstance(dish, str) and dish.strip()):
                continue
            w = dish.strip()
            if DISH_NOISE.search(w):
                continue
            if w in TIME_SURFACES:
                add(w, 'time', '', 'derived', 'signature_dishes 里的时段词')
            elif w in cat_set:
                add(w, 'category', w, 'derived', 'signature_dishes 里的类别名')
            elif w in bare_to_cat:
                add(w, 'category', bare_to_cat[w], 'derived', 'signature_dishes 里的类别简称')
            elif w in concept_surfaces:
                concept = next(c for c, surfaces, _ in CATEGORY_CONCEPTS if w in surfaces)
                add(w, 'concept', concept, 'derived', 'signature_dishes 里的品类说法')
            else:
                add(w, 'dish', w, 'derived', '招牌菜')

    # 菜品明细
    for d in (data.get('dishes') or []):
        name = (d.get('name') or '').strip()
        if name:
            add(name, 'dish', name, 'derived', '菜品明细')

    # 店名：全名 + 字号
    for s in shops:
        name = (s.get('name') or '').strip()
        if not name:
            continue
        add(name, 'shop', name, 'derived', '店名全名')
        core = SHOP_NOISE.sub('', PAREN.sub('', name)).strip()
        if 2 <= len(core) <= 6 and core != name and core in name:
            add(core, 'shop', name, 'expanded', f'字号 ← {name}')

    # 忌口：复用 lexicon 的别名表
    for code, words in ALLERGEN_ALIASES.items():
        for w in words:
            add(w, 'allergen', code, 'derived', 'lexicon.ALLERGEN_ALIASES')

    # 类别概念的既有口语说法
    for concept, surfaces, _hints in CATEGORY_CONCEPTS:
        for surface in surfaces:
            add(surface, 'concept', concept, 'derived', 'lexicon.CATEGORY_CONCEPTS')

    # 排序意图与软偏好的既有说法
    for key, pattern, _label in SOFT_PREFERENCES:
        for w in pattern.pattern.split('|'):
            add(w, 'soft', key, 'derived', 'lexicon.SOFT_PREFERENCES')
    for surface in TIME_SURFACES:
        add(surface, 'time', '', 'curated', '时段而非品类')

    return entries


# --------------------------------------------------------------------------
# expanded：机械变换（target 不变，只增 surface 变体）
# --------------------------------------------------------------------------

def expand_dish_variants(entries: list[dict]) -> list[dict]:
    dishes = [(e['surface'], e['target']) for e in entries if e['kind'] == 'dish']
    out: list[dict] = []
    seen = {(e['surface'], e['kind'], e['target']) for e in entries}

    for surface, target in dishes:
        variants = set()
        no_paren = PAREN.sub('', surface).strip()
        if no_paren and no_paren != surface:
            variants.add(no_paren)
        for prefix in LEADING_MODIFIERS:
            if surface.startswith(prefix) and len(surface) > len(prefix) + 1:
                variants.add(surface[len(prefix):].strip())
        for suffix in TRAILING_MODIFIERS:
            if surface.endswith(suffix) and len(surface) > len(suffix) + 1:
                variants.add(surface[: -len(suffix)].strip())
        for v in variants:
            if v and (v, 'dish', target) not in seen:
                seen.add((v, 'dish', target))
                out.append({'surface': v, 'kind': 'dish', 'target': target,
                            'source': 'expanded', 'note': f'剥词 ← {surface}'})
    return out


def curated_extras(entries: list[dict]) -> list[dict]:
    """忌口别名与场景词补充。target 全部来自已有受控枚举。"""
    seen = {(e['surface'], e['kind'], e['target']) for e in entries}
    out: list[dict] = []
    for code, surfaces in EXTRA_ALLERGEN.items():
        for surface in surfaces:
            if (surface, 'allergen', code) not in seen:
                seen.add((surface, 'allergen', code))
                out.append({'surface': surface, 'kind': 'allergen', 'target': code,
                            'source': 'curated', 'note': 'EXTRA_ALLERGEN'})
    for key, surfaces in EXTRA_SCENE.items():
        for surface in surfaces:
            if (surface, 'sort', key) not in seen:
                seen.add((surface, 'sort', key))
                out.append({'surface': surface, 'kind': 'sort', 'target': key,
                            'source': 'curated', 'note': 'EXTRA_SCENE'})
    return out


def expand_taste(data: dict, entries: list[dict]) -> list[dict]:
    """口味/做法词 → 真实菜名或软偏好。命中不到真实菜名的整组丢弃。"""
    shop_by_id = {s['id']: s for s in data['shops']}
    dish_names = {e['target'] for e in entries if e['kind'] == 'dish'}
    out: list[dict] = []
    seen = {(e['surface'], e['kind'], e['target']) for e in entries}

    def add(surface, kind, target, source, note):
        if (surface, kind, target) not in seen:
            seen.add((surface, kind, target))
            out.append({'surface': surface, 'kind': kind, 'target': target,
                        'source': source, 'note': note})

    # 口味词 → 软偏好
    for key, surfaces in TASTE_TO_SOFT.items():
        for surface in surfaces:
            add(surface, 'soft', key, 'curated', 'TASTE_TO_SOFT')

    # 场景词 → 排序意图
    for key, surfaces in SCENE_TO_TARGET.items():
        for surface in surfaces:
            add(surface, 'sort', key, 'curated', 'SCENE_TO_TARGET')

    # 做法/口味词 → 命中真实菜名
    dropped_groups = []
    for taste, keywords in TASTE_TO_KEYWORD.items():
        hits = sorted({name for name in dish_names
                       if any(kw in name for kw in keywords)})
        if not hits:
            dropped_groups.append(taste)
            continue
        for name in hits:
            add(taste, 'dish', name, 'curated', f'口味「{taste}」命中真实菜名')
    if dropped_groups:
        print(f'  [warn] 口味词未命中任何真实菜名，整组丢弃: {dropped_groups}')

    # 辣味店 / 老店**不**派生店名候选：`q` 是搜索词，填店名会把结果收窄到一家店
    # （「想吃点辣的」要的是多家辣味店，不是「锡味缘」这一家），老字号同理已有 soft 键覆盖。
    return out


# --------------------------------------------------------------------------
# 校验：target 必须真实存在
# --------------------------------------------------------------------------

def validate(data: dict, entries: list[dict]) -> tuple[list[dict], list[dict]]:
    shops = data['shops']
    valid = []
    dropped = []
    real = {
        'category': {s.get('category') for s in shops if s.get('category')},
        'dish': ({d.get('name') for d in (data.get('dishes') or []) if d.get('name')}
                 | {x for s in shops for x in (s.get('signature_dishes') or [])
                    if isinstance(x, str)}),
        'shop': {s.get('name') for s in shops if s.get('name')},
        'allergen': set(ALLERGEN_ALIASES),
        'soft': {k for k, _, _ in SOFT_PREFERENCES},
        'sort': set(SORT_KEYS),
        'concept': {c for c, _, _ in CATEGORY_CONCEPTS},
        'time': {''},
    }
    for e in entries:
        pool = real.get(e['kind'])
        if pool is None:
            dropped.append({**e, 'drop_reason': f'未知 kind: {e["kind"]}'})
        elif e['target'] not in pool:
            dropped.append({**e, 'drop_reason': f'target 不在数据/枚举中: {e["target"]!r}'})
        else:
            valid.append(e)
    return valid, dropped


def build(data: dict) -> tuple[dict, list[dict]]:
    base = derive(data)
    entries = (base + expand_dish_variants(base) + expand_taste(data, base)
               + curated_extras(base))
    valid, dropped = validate(data, entries)

    # 同一 surface 映射到多个 target 时保留全部（召回要的是候选集），但要报出冲突
    by_surface = defaultdict(set)
    for e in valid:
        by_surface[e['surface']].add((e['kind'], e['target']))
    ambiguous = {s: sorted(v) for s, v in by_surface.items() if len(v) > 1}

    index = defaultdict(list)
    for e in valid:
        index[e['surface']].append({'kind': e['kind'], 'target': e['target'],
                                    'source': e['source']})

    payload = {
        'schema_version': 1,
        'generated_from': {'data': 'data/candidates.json',
                           'fingerprint': data['_fingerprint']},
        'note': ('召回层词表：先按 surface 取 top-N 候选，再让小模型在候选枚举里选 '
                 'q/soft/sort。target 均为数据或受控枚举中的真实值。'),
        'stats': {
            'total': len(valid),
            'surfaces': len(index),
            'by_source': dict(Counter(e['source'] for e in valid)),
            'by_kind': dict(Counter(e['kind'] for e in valid)),
            'ambiguous_surfaces': len(ambiguous),
            'dropped': len(dropped),
        },
        'index': {surface: items for surface, items in sorted(index.items())},
        'ambiguous': {s: v for s, v in sorted(ambiguous.items())},
    }
    return payload, dropped


def report(payload: dict, dropped: list[dict]) -> None:
    stats = payload['stats']
    print(f"词条 {stats['total']} 条 / 唯一 surface {stats['surfaces']} 个")
    print(f"  按来源: {stats['by_source']}")
    print(f"  按类型: {stats['by_kind']}")
    print(f"  一词多映射: {stats['ambiguous_surfaces']} 个 surface")
    print(f"  校验丢弃: {stats['dropped']} 条")
    if dropped:
        reasons = Counter(d['drop_reason'].split(':')[0] for d in dropped)
        print(f"  丢弃原因: {dict(reasons)}")
        for d in dropped[:8]:
            print(f"    - {d['surface']!r} ({d['kind']}) {d['drop_reason']}")
    curated_n = sum(1 for items in payload['index'].values()
                    for item in items if item['source'] == 'curated')
    print(f"\n需人工审阅的是 curated 种子：{curated_n} 条"
          f"（{curated_n / max(stats['total'], 1) * 100:.0f}%），"
          f"其余由数据派生或机械剥词得到")


def main() -> int:
    ap = argparse.ArgumentParser(description='构建扩展词表 data/vocab.json')
    ap.add_argument('--check', action='store_true', help='只报告不写文件')
    ap.add_argument('--out', default=str(OUT), help='输出路径')
    args = ap.parse_args()

    data = load_data()
    payload, dropped = build(data)
    report(payload, dropped)

    if args.check:
        print('\n--check 模式，未写文件')
        return 0
    out = Path(args.out)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'\n已写入 {out.relative_to(ROOT)}  '
          f'({out.stat().st_size / 1024:.1f} KB)')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
