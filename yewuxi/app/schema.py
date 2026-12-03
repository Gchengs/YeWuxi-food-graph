"""冻结的数据契约：6 张业务表、字段约定与全部枚举。

冻结版本见 SCHEMA_VERSION。任何字段改名、类型变化或枚举增删，
都必须先升版本、补迁移与 fixture，再改 API/前端；不得静默漂移。
"""

SCHEMA_VERSION = "2.0.0"

# 只冻结 6 张业务表；entities、metadata、shop_evidence、corrections 属于内部存储。
COLLECTIONS = ("areas", "hotels", "shops", "dishes", "evidence", "relations")
ENTITY_TYPES = {"area": "areas", "hotel": "hotels", "shop": "shops", "dish": "dishes"}

MODES = ("demo", "real")
DATA_LEVELS = ("A", "B", "C")
ALLERGENS = ("seafood", "peanut", "milk", "egg")
SOURCE_TYPES = ("official", "phone", "platform", "ugc")
EVIDENCE_RESULTS = ("supports", "closed", "uncertain")
EVIDENCE_FIELDS = ("hours", "price", "address", "allergens", "family", "quality", "distance", "value", "heritage", "night", "other")
CORRECTION_FIELDS = ("hours", "price", "address", "other")
RELATION_TYPES = ("serves", "located_in", "near_hotel", "night_partner")

# 2.0.0（major）：relations.evidence_id（单条）改为 evidence_ids（数组），
# 关系两端各自的证据都可挂在同一条关系上；移除永不会被使用的 verified_by。
# 1.1.0（minor）：shops 新增可选字段 rating（0-5，口碑分，来自平台 POI 评分）。
# 旧数据不含该字段仍然合法；缺失即未知，参与排序时按中性值处理。
RATING_RANGE = (0.0, 5.0)

COORDINATE_SYSTEM = "GCJ-02"
TIMEZONE = "Asia/Shanghai"
EVIDENCE_MAX_AGE_DAYS = 30

# 推荐准入：哪些来源能支撑「这条营业信息可信」。
# 契约默认只认 official / phone；platform（地图 POI、OTA 公示）是否算数属于
# 业务策略，不属于表结构，所以放在这里作为可切换常量，不占用 SOURCE_TYPES 枚举。
# 运行时可用环境变量 YEWUXI_STRONG_SOURCES 覆盖，例如收回严格口径：
#   YEWUXI_STRONG_SOURCES=official,phone
DEFAULT_STRONG_SOURCE_TYPES = ("official", "phone", "platform")
