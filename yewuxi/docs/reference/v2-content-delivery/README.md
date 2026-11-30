# 留档 · v2 内容交付（manchang12138 提交）

留档时间：2026-11-30
来源提交：`fb8a01a`（原文件 6 个，全部直接放在仓库根目录）
原路径：`PREVIEW.md`、`content_cards.json`、`hotel_cards.json`、`dishes.json`、`seed_shops.json`、`seed_hotels.json`
处理结论：**整体移入本目录，未接入主应用**。文件内容一字未改，仅调整位置。

## 1. 交付了什么

| 文件 | 规模 | 内容 |
|---|---|---|
| `PREVIEW.md` | 489 行 | 人工可读的交付预览：30 条内容卡全文 + 20 张酒店卡 + 合规审计结论（自称 issues=0） |
| `content_cards.json` | 30 条 | 老店故事 12 / 夜食路线 6 / 短视频脚本 6 / 用户投稿 6，字段 `type/title/district/body/related/source/author` |
| `hotel_cards.json` | 20 条 | 每张含酒店信息、附近夜宵（含距离与步行分钟）、一 条路线（`points[].seq/name/stay_min`）、口径声明 |
| `dishes.json` | 20 条 | 菜品文案：`selling_point` / `flavor` / `price_range` / `cultural_story` |
| `seed_shops.json` | 30 家 | 两片区各 15 家，A 11 / B 15 / C 4，自带 `level` 与 `verification_status` |
| `seed_hotels.json` | 20 家 | `price_range` 区间、`hotel_type`、`family_friendly` |

## 2. 与主项目数据的关系

**是两套平行的数据，不是同一份的更新版。**

| | v2 交付 | 主项目 |
|---|---|---|
| ID 方案 | `s01…s30` / `h01…h20` / `d01…d20` | `A01/B01/S01`（分级前缀 + 片区） |
| 营业时间 | `open_time:"07:00"` + `close_time:"次日01:00"` + `close_after_midnight` | `hours[{days,open,close}]`，跨午夜用 `close<open` |
| 等级 | 直接写 `level:"A"/"B"/"C"` | 由 `rating` 阶梯 + 停业状态计算（`scripts/promote_level.py`） |
| 证据 | `source:"电话核验"` 一行文本，无 ID、无时间 | `evidence[]` 表，含 `source_type/observed_at/expires_at/quote` |
| 价格 | `avg_price` 单值 / `price_range` 区间 | `avg_price` + 逐字段来源，未知即 `null` |
| 坐标 | GCJ-02 | GCJ-02（一致） |

所以**不能直接灌进 `frozen.json`**：等级会绕过阶梯规则、证据会绕过准入白名单（`official/phone/platform` + 有效期 30 天），把 v2 数据写进去等于让推荐系统失去可审计性。

## 3. 不接入的具体问题

1. **`official_link` 是占位符**：20 张酒店卡全部是 `https://www.xxxx.com/hotel/hXX`。这类假链接一旦上线就是死链，且会让"官方来源"这个说法失去意义。
2. **`source` 字段不可核**：写的是「大众点评+电话核验」「公开评论」，`note` 里甚至有「有证据ID」，但全库没有任何证据 ID、观察时间或原文。对照主项目 `docs/SCHEMA.md` §6，这不满足 A 级采集的最低要求。
3. **`verification_status` 自评且无依据**：30 家里 13 家 `verified`、13 家 `pending`、4 家 `unconfirmed`，但同一批数据里仍有 C 级（应不进主展示）标了 `is_open_late_night: true` 的店铺（4 家 C 级中 1 家）。
4. **`dishes.json` 的 `price_range` 无出处**（如「15-25」），与主项目"价格必须带来源"的规则冲突。
5. **`nearby_night_eats` 的距离口径未说明是否直线**：主项目要求所有距离显式标注「直线换算、非导航」，这里没有。

## 4. 可以复用的部分（待核后接入）

- **30 条内容卡的文案结构**：`老店故事 / 夜食路线 / 短视频脚本 / 用户投稿` 四类分法比主项目现有页面更完整，可作为后续内容模块的模板。文案本身需要按 A 级口径补来源后才能发布。
- **`dishes.json` 的 `cultural_story`**：主项目 `dishes` 表只有名称与价格，没有文化说明。这是唯一一类主项目**完全缺失**的字段；要并进去属于 minor 变更（新增可选字段），需同步 `app/schema.py`、校验器、测试、`CONTRACT.md` 四处，见 `docs/SCHEMA.md` §5。
- **酒店卡的 `disclosure` 文案**：「不承诺最低价、不展示实时房态、以预订页为准」这套口径可直接搬进主项目的酒店模块。
- **`compliance_tags`**：`不做绝对排名 / 无虚构店铺 / 不标注付费排名` 与主项目 `app/reviews.py` 的广告披露规则同源，可合并进证据审计。

## 5. 若要复活

`git show fb8a01a:seed_shops.json` 可取回原始版本。接入前必须逐条补证据（来源类型、观察时间、原文），并把 ID 映射到主项目的 `A/B/S` 方案；映射表不要靠店名模糊匹配生成。
