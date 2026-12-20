"""口语 → 受控词表的归一化层（静态词表 + 纯函数，不联网、不读写数据）。

`assistant.parse_rules` 过去只能识别「枚举全名 + 固定句式」，所以「想吃火锅」匹配不到
`火锅店`、「甜品」匹配不到 `甜品店`。这里把用户口语映射到数据集里**真实存在**的类别、
忌口、软偏好与排序意图；映射不到的说法原样返回为 `unresolved`，交给语义召回与模型补位，
而不是悄悄丢弃或编造一个不存在的类别。
"""
from __future__ import annotations

import re

# (概念, 口语说法, 类别线索)。线索按顺序在数据集真实类别名里找包含关系，取第一个命中；
# 同一线索命中多个类别时取最短的（更宽泛），避免把「本帮」收窄成「卤味本帮菜」。
CATEGORY_CONCEPTS = (
    ('hotpot', ('火锅', '涮锅', '打边炉', '铜锅', '麻辣烫'), ('火锅',)),
    ('noodle', ('吃面', '面条', '拌面', '汤面', '面馆', '面食', '一碗面', '碗面', '阳春面', '银丝面'), ('面食', '面馆')),
    ('wonton', ('馄饨', '小笼', '汤包', '包子', '生煎', '蒸饺'), ('小笼馄饨', '馄饨', '小吃', '糕团小吃')),
    ('dessert', ('甜品', '甜点', '糖水', '蛋糕', '甜食', '冰品', '冰淇淋', '奶茶'), ('甜品', '糕饼', '冷饮')),
    ('coffee', ('咖啡', '拿铁', '美式', '手冲'), ('咖啡',)),
    ('bbq', ('烧烤', '撸串', '烤串', '串串', '炭烤'), ('烧烤',)),
    ('local', ('本帮', '无锡菜', '锡帮', '苏菜', '江苏菜', '杭帮', '江浙菜', '本地菜'), ('本帮', '江苏菜', '浙江菜')),
    ('japanese', ('日料', '日本料理', '寿司', '刺身', '拉面'), ('日本料理', '日料')),
    ('western', ('西餐', '牛排', '扒房', '意面', '披萨'), ('西餐厅', '牛扒', '西餐')),
    ('tea', ('茶馆', '喝茶', '茶艺', '茶餐厅'), ('茶艺馆', '茶餐厅')),
    ('halal', ('清真', '回族'), ('清真',)),
    ('fujian', ('福建菜', '闽菜', '沙茶'), ('福建菜',)),
    ('cold', ('冷饮', '冰饮', '汽水'), ('冷饮',)),
    ('fastfood', ('快餐', '简餐', '盒饭'), ('快餐',)),
    ('banquet', ('酒楼', '宴席', '包厢'), ('综合酒楼', '中餐厅')),
)

# 泛指「想吃点什么」：不设类别，走全量 + 语义召回。
GENERIC_FOOD = re.compile(r'餐馆|饭店|餐厅|饭馆|馆子|吃饭|吃点|好吃|随便吃|找个地方|觅食|饿了|用餐|来点吃的|有什么吃的|'
                          r'推荐|随便|看着办|你定|听你的|不知道吃什么|都可以|都行')

# 忌口触发词：只有出现这些词，句子里的食材名才算「要避开」。
AVOID_TRIGGER = re.compile(r'不吃|不想吃|忌口|过敏|避免|不能吃|不要|别放|别吃|不含|去掉|戒掉|不能有')

ALLERGEN_ALIASES = {
    'seafood': ('海鲜', '虾', '蟹', '贝类', '生蚝', '扇贝', '蛤蜊', '鱿鱼', '海产', '鱼'),
    'peanut': ('花生', '坚果', '花生酱'),
    'milk': ('牛奶', '奶制品', '乳制品', '乳糖', '芝士', '奶酪', '奶油'),
    'egg': ('鸡蛋', '蛋类', '蛋清', '蛋黄', '含蛋'),
}

# 软偏好：库里没有可硬过滤的字段（spicy / seating 多数未核验），只能作为提示与标注。
SOFT_PREFERENCES = (
    ('not_spicy', re.compile(r'不辣|微辣|免辣|不要辣|别放辣|清淡|怕辣'), '偏好不辣'),
    ('seating', re.compile(r'有座位|能坐|坐会儿|坐下|堂食|有位置|坐着吃'), '希望有座位'),
    ('heritage', re.compile(r'老字号|老店|百年|地道|本地人|传统|老味道'), '偏好老店/地道'),
    ('value', re.compile(r'性价比|划算|平价|钱少|钱不多|钱比较少|预算少|预算不多|预算有限|预算紧|手头紧|吃土|穷|学生党'), '希望性价比高'),
)

# 排序意图：用户说「最近的」「最便宜的」「钱少/性价比高」时切换排序规则，而不是继续按综合分。
SORT_INTENTS = (
    ('distance', re.compile(r'最近|离我近|近一点|近点|就近|走路近|少走路')),
    ('price', re.compile(r'最便宜|便宜|实惠|不贵|性价比|划算|平价|省钱|钱少|钱不多|钱比较少|预算少|预算不多|预算有限|预算紧|手头紧|吃土|穷|学生党')),
    ('rating', re.compile(r'评分最高|口碑最好|最好吃|最火|人气最高|评分高')),
    ('late', re.compile(r'营业到最晚|开到最晚|还开着|最晚打烊|通宵')),
    ('heritage', re.compile(r'最老|最地道|最传统')),
)

SORT_KEYS = ('score', 'distance', 'price', 'rating', 'late', 'heritage')

# 「夜宵/宵夜」是时段而不是品类，规则层一直不把它当类别过滤，这里保持一致。
TIME_PSEUDO_CATEGORIES = ('夜宵', '宵夜')


def resolve_category(text, categories):
    """返回 (类别, 概念, 未能映射的说法)。

    类别一定来自数据集真实类别名；映射不到时类别为空，未映射说法交给语义召回/模型。
    """
    cats = [c for c in categories if c and c not in TIME_PSEUDO_CATEGORIES]
    for cat in sorted(cats, key=len, reverse=True):
        if cat in text:
            return cat, '', ()
    unresolved = []
    for concept, surfaces, hints in CATEGORY_CONCEPTS:
        hit = next((surface for surface in surfaces if surface in text), None)
        if hit is None:
            continue
        for hint in hints:
            match = next((cat for cat in sorted(cats, key=len) if hint in cat), None)
            if match:
                return match, concept, ()
        unresolved.append(hit)
    return '', '', tuple(unresolved)


def is_generic_food(text):
    return bool(GENERIC_FOOD.search(text))


def resolve_allergens(text):
    """只有命中忌口触发词时，句子里的食材名才映射成忌口枚举。"""
    if not AVOID_TRIGGER.search(text):
        return ()
    return tuple(sorted({code for code, words in ALLERGEN_ALIASES.items()
                         if any(word in text for word in words)}))


def detect_sort(text):
    for key, pattern in SORT_INTENTS:
        if pattern.search(text):
            return key
    return ''


def detect_soft(text):
    return tuple(key for key, pattern, _ in SOFT_PREFERENCES if pattern.search(text))


def soft_label(key):
    return next((label for name, _, label in SOFT_PREFERENCES if name == key), key)


def soft_matches(shop, keys):
    """软偏好是否被该店满足；字段未核验时返回 False，绝不当作已满足。"""
    matched = []
    for key in keys:
        if key == 'not_spicy' and shop.get('spicy') is False:
            matched.append(key)
        elif key == 'seating' and shop.get('seating') is True:
            matched.append(key)
        elif key == 'heritage' and (shop.get('heritage_years') or 0) >= 20:
            matched.append(key)
    return matched
