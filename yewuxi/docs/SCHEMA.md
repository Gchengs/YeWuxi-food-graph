# 数据契约冻结 · Schema v2.0.0

- 状态：**已冻结**
- 版本：`2.0.0`（2.0.0 将 `relations.evidence_id` 改为 `evidence_ids[]`，并移除 `verified_by`；1.1.0 新增 `shops.rating` 可选字段与等级阶梯规则）
- 冻结日期：2026-11-30
- 适用范围：`areas / hotels / shops / dishes / evidence / relations` 6 张业务表
- 机器可读常量：`app/schema.py`
- 可执行校验：`python scripts/validate_data.py data/frozen.json`
- 契约测试：`python -m unittest tests.test_schema -v`

> 冻结的含义：字段名、类型、可空性、枚举值、引用关系和时间/坐标口径不再随意变化。采集、API、前端和测试都以此为准。内部表 `entities / metadata / shop_evidence / corrections` 不属于本契约。

## 1. 全局约定

| 约定 | 规则 |
|---|---|
| 坐标系 | **GCJ-02**，经纬度必须是有限数值：lng ∈ [-180,180]，lat ∈ [-90,90] |
| 时区 | 所有业务时间按 `Asia/Shanghai`（UTC+8） |
| 时间格式 | ISO 8601 且必须带时区，如 `2026-11-23T22:30:00+08:00` |
| 营业时间 | `HH:MM`；`24:00` 只允许出现在 `close`；`open == close` 非法 |
| 金额 | 非负有限数值，单位人民币元；缺失填 `null`，不要填 0 |
| 缺失值 | 未知用 `null`，不要用空字符串、0 或猜测值代替 |
| ID | `areas / hotels / shops / dishes` 的 ID 全局唯一且非空；`relations` 没有 ID |
| `is_demo` | 6 张表中的业务记录都必须显式给出布尔值 |
| 演示边界 | `mode = demo` 时，`source_url` 与 `booking_url` 必须为 `null` |

顶层元数据：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `schema_version` | string | 是 | 语义化版本，当前 `2.0.0` |
| `mode` | enum | 是 | `demo` / `real` |
| `is_demo` | boolean | 否 | 文件级演示标记 |
| `demo_at` | datetime | 否 | 演示基准时刻 |
| `disclaimer` | string | 否 | 展示给用户的数据边界说明 |

## 2. 六张表

### 2.1 areas（片区）

| 字段 | 类型 | 必填 | 规则 |
|---|---|---|---|
| `id` | string | 是 | 全局唯一，如 `A`、`B` |
| `name` | string | 是 | 片区中文名 |
| `lng` / `lat` | number | 是 | GCJ-02 |
| `is_demo` | boolean | 是 | 演示数据为 `true` |

### 2.2 hotels（酒店）

| 字段 | 类型 | 必填 | 规则 |
|---|---|---|---|
| `id` | string | 是 | 全局唯一 |
| `name` | string | 是 | 酒店名 |
| `area_id` | string | 是 | 必须引用 `areas.id` |
| `address` | string | 是 | 地址或合成地址 |
| `lng` / `lat` | number | 是 | GCJ-02 |
| `price_min` / `price_max` | number | 是 | 非负，且 `price_min <= price_max` |
| `price_date` | date | 是 | ISO 日期，如 `2026-11-20`，表示价格观察日 |
| `family_ok` | boolean | 是 | 是否适合亲子 |
| `booking_url` | string/null | 是 | demo 必须为 `null`；real 必须是 HTTP(S) 且不含账号密码 |
| `disclosure` | string | 是 | 房价与预订边界说明 |
| `is_demo` | boolean | 是 | 演示数据为 `true` |

### 2.3 shops（店铺）

| 字段 | 类型 | 必填 | 规则 |
|---|---|---|---|
| `id` | string | 是 | 全局唯一 |
| `name` | string | 是 | 店名 |
| `area_id` | string | 是 | 必须引用 `areas.id` |
| `address` | string | 是 | 地址或合成地址 |
| `lng` / `lat` | number | 是 | GCJ-02 |
| `category` | string | 是 | 风味类别，如 `馄饨`、`面食` |
| `avg_price` | number | 是 | 每人估算，非负 |
| `data_level` | enum | 是 | `A` / `B` / `C` |
| `hours_label` | string | 是 | 人类可读时段；不得写成“实时营业” |
| `signature_dishes` | string[] | 是 | 非空字符串列表 |
| `kid_friendly` | boolean/null | 是 | `null` 表示未知 |
| `seating` | boolean/null | 是 | `null` 表示未知 |
| `spicy` | boolean/null | 是 | `null` 表示未知 |
| `allergens` | string[]/null | 是 | 只能是枚举值；`null` 表示未知 |
| `heritage_years` | number/null | 是 | `null` 或非负数；不得用 A 级替代“老店” |
| `hours` | object[] | 是 | 每项含 `days`、`open`、`close`；`days` 为 0–6 |
| `rating` | number/null | 否 | 1.1.0 新增。平台口碑分 0—5；`null` 表示未知，不得用均值或 0 填充 |
| `stay_minutes` | number | 是 | 建议停留分钟，正整数 |
| `temporarily_closed` | boolean | 是 | 临时关闭标记 |
| `evidence_ids` | string[] | 是 | 每项必须是引用本店的证据 ID；不得重复 |
| `is_demo` | boolean | 是 | 演示数据为 `true` |

`hours` 单项：

```json
{"days": [0, 1, 2, 3, 4, 5, 6], "open": "18:00", "close": "02:00"}
```

### 2.4 dishes（菜品）

| 字段 | 类型 | 必填 | 规则 |
|---|---|---|---|
| `id` | string | 是 | 全局唯一 |
| `name` | string | 是 | 菜名 |
| `shop_id` | string | 是 | 必须引用 `shops.id` |
| `price` | number | 是 | 非负 |
| `allergens` | string[]/null | 是 | 枚举值或 `null` |
| `is_demo` | boolean | 是 | 演示数据为 `true` |

### 2.5 evidence（证据）

| 字段 | 类型 | 必填 | 规则 |
|---|---|---|---|
| `id` | string | 是 | 全局唯一 |
| `target_id` | string | 是 | 必须是 area/hotel/shop/dish 的 ID |
| `field` | enum | 是 | 见枚举表；当前数据主要为 `hours` |
| `source_type` | enum | 是 | 见枚举表 |
| `source_url` | string/null | 是 | demo 必须 `null`；real 必须 HTTP(S) |
| `source_title` | string | 是 | 来源标题 |
| `observed_at` | datetime | 是 | 观察时间，带时区 |
| `expires_at` | datetime | 是 | 必须晚于 `observed_at`，且有效期不超过 30 天 |
| `result` | enum | 是 | 见枚举表 |
| `quote` | string | 是 | 原文或可审计摘要 |
| `is_demo` | boolean | 是 | 演示数据为 `true` |

### 2.6 relations（关系）

| 字段 | 类型 | 必填 | 规则 |
|---|---|---|---|
| `head_id` / `tail_id` | string | 是 | 必须引用 `head_type` / `tail_type` 对应的表 |
| `head_type` / `tail_type` | enum | 是 | `area` / `hotel` / `shop` / `dish` |
| `relation` | enum | 是 | 见枚举表 |
| `evidence_ids` | string[] | 是 | 非空数组；每条必须引用证据，且证据的 `target_id` 必须是关系某一端。两端都可有证据时，应各挂至少一条 |

## 3. 全部枚举

| 枚举 | 冻结值 | 说明 |
|---|---|---|
| `mode` | `demo` / `real` | 数据模式 |
| `data_level` | `A` / `B` / `C` | A 可推荐；B 仅地图展示；C 不进入主展示 |
| `allergens[]` | `seafood` / `peanut` / `milk` / `egg` | 过敏原申报 |
| `evidence.field` | `hours` / `price` / `address` / `allergens` / `family` / `quality` / `distance` / `value` / `heritage` / `night` / `other` | 证据支持的字段 |
| `evidence.source_type` | `official` / `phone` / `platform` / `ugc` | 推荐准入白名单默认 `official`/`phone`/`platform`，见 §4.4；`ugc` 永不支撑推荐 |
| `evidence.result` | `supports` / `closed` / `uncertain` | `closed` / `uncertain` 会否决推荐 |
| `relations.relation` | `serves` / `located_in` / `near_hotel` / `night_partner` | 图谱关系类型 |
| `relations.head_type` / `tail_type` | `area` / `hotel` / `shop` / `dish` | 关系端点类型 |
| `corrections.field` | `hours` / `price` / `address` / `other` | 纠错字段 |
| `hours.days[]` | `0`–`6` | 0 表示周日 |
| `policy.coordinate_system` | `GCJ-02` | 当前唯一允许的坐标系 |

## 4. 引用与业务不变量

1. `shops.area_id`、`hotels.area_id` 必须存在；`dishes.shop_id` 必须存在。
2. `shops.evidence_ids` 中的每条证据必须存在，且 `target_id` 等于该店 ID。
3. `relations` 两端必须存在；`evidence_ids` 非空，且每条证据必须指向关系某一端。
4. 推荐只接受 A 级、营业时段覆盖到店与用餐结束、且存在新鲜的支持证据；`data_level` 由口碑阶梯生成：按 `rating` 降序取前 35% 为 A、其余为 B，`temporarily_closed` 或采集残缺一律 C（C 不进 `bootstrap` 主展示）；「支持证据」的来源白名单由 `app/schema.DEFAULT_STRONG_SOURCE_TYPES` 决定，默认 `official` / `phone` / `platform`，可用环境变量 `YEWUXI_STRONG_SOURCES` 覆写（如收回严格口径：`official,phone`）。`ugc` 永不进入白名单。
5. 证据有效期 = `min(expires_at, observed_at + 30 天)`；查询时刻出现新鲜的 `closed` / `uncertain` 即否决。
6. 闭店时刻排他：恰好关门不可到店；用餐结束恰好关门允许。
7. 过敏原 `null` 表示未知；有忌口时保守排除；申报列表也不保证无交叉污染。
8. 所有距离是直线换算的步行估算，不是导航；所有营业信息不是实时状态。

## 5. 变更政策

| 变更 | 版本 | 必须同步 |
|---|---|---|
| 文档措辞、示例 | patch | 本文档 |
| 推荐准入白名单（strong source types）调整 | 策略变更，不动 schema 版本 | `schema.py` 常量、`domain.py` 使用点、本文档 §3/§4.4/§6，并用 `scripts/promote_level.py` 重算 `data_level` |
| 排序权重、A 级比例、连锁降权系数 | 策略变更，不动 schema 版本 | `domain.py` 的 `POLICY`、本文档 §4.4，并重跑 `promote_level.py` |
| 新增可选字段、放宽校验 | minor | `schema.py`、校验器、测试、`CONTRACT.md` |
| 字段改名/删除、类型变化、枚举删除或重命名、引用规则变化 | major | 迁移脚本、seed 数据、API、前端、全部测试 |

冻结后禁止：静默改字段名、把未知值填成 0、把 B 级当推荐、把估算距离写成导航距离、用自由文本替代枚举。

## 6. 采集最低要求

### A 级店铺（进入推荐）

- 店名、片区、地址、GCJ-02 坐标
- 类别、人均价格
- 一周营业时段（`days` + `open` + `close`，跨午夜用 `close < open` 表示）
- 招牌菜至少 1 个
- `kid_friendly` / `seating` / `spicy`：知道就填布尔，不知道填 `null`
- 过敏原：知道就填枚举数组，不知道填 `null`
- `stay_minutes`
- 至少 1 条白名单来源（默认 `official` / `phone` / `platform`）的 `supports` 证据，有效期 ≤ 30 天
- 来源标题、观察时间、证据原文/摘要

### B 级店铺（仅地图展示）

- 至少具备店名、片区、地址、GCJ-02 坐标、类别
- 其余字段可缺失，但缺失必须用 `null`，不要编造
- 不进入推荐与路线

### C 级

信息残缺，保留在数据文件中记录原因，但不要进入 `bootstrap` 主展示。

### 关系

- 店铺→片区：`located_in`
- 店铺→招牌菜：`serves`
- 酒店→附近店铺：`near_hotel`
- 夜宵联动：`night_partner`

> 本项目不做电话核验或夜间实况核验，因此不提供 `verified_by`；证据可信度由 `evidence.source_type` 与有效期表达。

## 7. 数据文件

- `data/frozen.json`：当前冻结范围（2 片区 / 40 家），服务默认 seed。
- `data/demo.json`：5 片区 / 22 家旧版演示 seed，仅用于单元测试与对照。

两者都必须通过：

```bash
python scripts/validate_data.py data/frozen.json
python scripts/validate_data.py data/demo.json
python -m unittest discover -s tests -v
```
