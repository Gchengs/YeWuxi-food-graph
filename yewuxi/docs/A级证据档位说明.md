# 为什么是 0 个 A 级 · 证据档位说明与可选路径

结论：A 级不是"信息够不够"的问题，是"谁背书"的问题。抖音、小红书能补信息，但不能改档位，因为它们被契约归为 `ugc`。

> 2026-11-30 更新：项目已决定取消电话核验，下文“路径 A：电话核验”作废；A 级只能走商家官方来源，或按契约变更增加社交实况信号（需评审）。

## 1. 依据（契约与代码，不是我的判断）

| 位置 | 原文 |
|---|---|
| `docs/SCHEMA.md:139` | `evidence.source_type` = `official` / `phone` / `platform` / `ugc`，**只有 `official` / `phone` 能支撑推荐** |
| `docs/SCHEMA.md:152` | 推荐只接受 A 级、时段覆盖到店与用餐结束、且存在新鲜 `official` / `phone` 的支持证据 |
| `docs/SCHEMA.md:179` | A 级采集要求：至少 1 条 `official` 或 `phone` 的 `supports` 证据，有效期 ≤ 30 天 |
| `app/domain.py:135` | `if e['result'] == 'supports' and e['source_type'] in ('official', 'phone')` —— 其余来源在这一行被过滤掉，连参与打分的机会都没有 |
| `app/schema.py:16` | `SOURCE_TYPES = ("official", "phone", "platform", "ugc")` |

也就是说：把 100 家店的 `hours` 全部换成抖音爆款笔记，`valid_evidence()` 依然返回 `None`，`eligible()` 依然报"营业证据缺失过期或冲突"。这是设计出来的硬门槛，不是数据缺口。

## 2. 抖音/小红书实测（2026-11-30 09:07）

| 目标 | 结果 |
|---|---|
| `douyin.com/search/熙盛源` | HTTP 200，72 KB，但正文 0 次命中"熙盛源"——返回的是 JS 壳，检索结果走签名接口（`a_bogus`），无登录态拿不到 |
| `xiaohongshu.com/search_result?keyword=熙盛源` | 301 → 200（61 KB），仅 2 次命中，落在 meta/URL 里，不是笔记正文；笔记流需登录 Cookie + `x-s` 签名 |

就算绕过反爬，拿到的仍是 `ugc`，档位不变。所以"再抓一轮评论"对 A 级数量的边际收益是 0。

## 3. 为什么 UGC 不该进推荐门槛（不是洁癖，是本项目已经踩过的坑）

1. **UGC 永远自相矛盾，否决机制会失效。** 契约里 `result=closed/uncertain` 是否决信号。但任何一条街的笔记里，同时存在"排队到爆"和"关门半年了"。拿 UGC 当 `hours` 证据，等于把否决权交给随机抽样。
2. **投放无法识别。** 抖音/小红书的探店笔记大量是商家付费投放，形式与真实体验完全一致。把它算作"可支撑推荐"，等于把软广当官方。
3. **无稳定锚点。** 笔记会删、会改、会换号；契约要求 `source_url` 可审计、证据 30 天过期，UGC 的 URL 半衰期只有几天。本数据集里已经有两个实例：三凤桥地址在 POI 与自媒体之间冲突（已建 `EV-B02-A`，`result=uncertain`），熙盛源时段有 08:00—19:00 与 06:30—20:00 两版。UGC 只会让这类冲突更多，而不是更少。

## 4. 两条能真正产出 A 的路径

### 路径 A：电话核验（不改契约，30 分钟）

`source_type=phone` 是契约里现成的档位。按报告第 4 节的 10 个号码打一遍，确认"当前营业时段 + 是否还在此地址"，落一条 `hours` 证据即可。8 家老店升 A，推荐列表就有内容了。

代价：需要人打电话，我这边拨不出去。这是唯一的物理限制。

### 路径 B：改契约，把"商家自营账号"抬成强证据（需要你签字）

如果你认定"商家自己的抖音/公众号发布"应该算数，那是一次契约变更，不是采集动作。最小改动如下（我在 `docs/` 里备好清单，没有动 `schema.py`）：

| 文件 | 改动 |
|---|---|
| `app/schema.py:16` | `SOURCE_TYPES = ("official", "phone", "brand", "platform", "ugc")` |
| `app/domain.py:135` | 白名单加 `brand` |
| `app/storage.py` | `validate_dataset()` 对 `brand` 增校验：`source_url` 必填、必须指向账号主页或笔记详情、`quote` 必须含"账号主体名 + 发布者认证信息" |
| `docs/SCHEMA.md` §3 / §4.4 / §6 | 定义 `brand` = 商家自营账号，且账号认证主体与营业执照一致；补 A 级门槛 |
| `tests/test_schema.py` | 加 2 条用例：`brand` 合法通过；`brand` 无 URL 报错 |
| 版本 | `SCHEMA_VERSION` 1.0.0 → 1.1.0（放宽校验，minor），`/api/bootstrap` 与数据卡同步显示 |

必须同时接受两个代价：
- **语义降级**：A 级从"有人打电话核过"变成"商家自己发过"，推荐的可信度叙事要跟着改。
- **人工担责**：每条 `brand` 证据都要人确认账号归属（看蓝V/认证主体），否则这个枚举就是后门。

## 5. UGC 的正确用法（现在就能加，不碰契约）

抖音/小红书的评论适合进这两个字段，且**只影响排序、不影响准入**：

- `field=quality`：口味、排队、环境的口碑聚合，给 `score_breakdown` 加权。
- `field=night`：夜宵时段是否真的开、几点收摊，用来交叉验证 `hours`（发现矛盾就落 `result=uncertain`，触发否决）。

要接的话，给一个可用的数据入口（新榜/蝉妈妈/飞瓜之类的第三方 API，或人工导出 CSV），我按 `ugc` 灌进 `evidence` 表，做交叉校验用——它会让数据更可信，但 A 级数量仍然要靠电话。

---

## 6. 已实施（2026-11-30 12:40）：白名单放宽到 platform，A 级放开

按"不要这么苛刻"的要求执行，做法是**只改推荐策略白名单，不动表结构**：

| 改动 | 位置 | 内容 |
|---|---|---|
| 新常量 | `app/schema.py` | `DEFAULT_STRONG_SOURCE_TYPES = ("official", "phone", "platform")` |
| 读取与覆盖 | `app/domain.py` | `STRONG_SOURCES` 可由 `YEWUXI_STRONG_SOURCES` 覆写；写进 `POLICY['strong_source_types']` |
| 判定点 | `app/domain.py:135` | 由硬编码 `('official','phone')` 改为 `STRONG_SOURCES` |
| 重算档位 | `scripts/promote_level.py` | 按 `valid_evidence()` 升/退 `data_level`，不另写规则 |
| 契约登记 | `docs/SCHEMA.md` §3/§4.4/§5/§6 | 记录白名单为策略开关，`ugc` 仍永不支撑推荐 |

结果：**A 级 98 家 / B 级 2 家**（2 家是高德标注"全天关闭"），`ugc` 仍被排除，`closed`/`uncertain` 否决机制不变。

实测（2026-11-30 18:30，H01 英迪格，预算 80，步行 20 分钟）：

- 放宽后：可推荐 34 家，首屏 5 家是 甜酒酿 / 手打柠檬茶 / 手作热狗 / 蜜雪冰城 / 葱油饼。
- 收回严格口径（`YEWUXI_STRONG_SOURCES=official,phone`）：可推荐 **0 家**，`empty_reason` 回到"营业证据缺失"。

**放开后暴露的真实问题**：`domain.py` 里 `quality` 因子恒为 `1.0`（没有真实口碑数据），准入一放开，排序就完全由距离和性价比主导，连锁饮品店会压过老字号。要让排序站得住，得接 `field=quality` 的 UGC 或点评口碑分——这比放开闸门更值得做。

## 7. 2026-11-30 12:45 第二轮：阶梯分级 + 权重调整 + 实时刷新

| 需求 | 做法 | 结果 |
|---|---|---|
| 全天关闭的直接排除 | `promote_level.py` 把 `temporarily_closed` 一律排到 C；服务端 `bootstrap` 只返回 A/B，C 自动不出现 | 老谢茶馆、憺园·寻味江南进 C |
| 按口碑分 A 35% / B 65% | 新增 `shops.rating`（schema 1.1.0 minor），`promote_level.py` 按 rating 降序取前 35% 为 A | A 34 / B 64 / C 2 |
| 没特色的别排前面 | `domain.quality_factor()`：评分归一化 + 连锁品牌 ×0.65 | 蜜雪、星巴克这类跌出首屏 |
| 距离影响调小 | 权重 `.30/.25/.20/.10/.15` → `quality .40 / distance .10 / value .22 / heritage .18 / night .10` | 首屏变为 新万鑫、清名桥面馆、王兴记 |
| 误推风险要实时 | `refresh_evidence.py` 重抓 POI，覆盖时段/评分/停业状态，证据 TTL 缩到 7 天；配 `automation` 每日 07:30 自动跑 | 95/100 家可自动刷新，5 家高德无对应点位（熙盛源、穆桂英、锡味缘、三凤桥中山路、老牛窝里南下塘）留人工 |

实测（18:30，H01，预算 100，步行 25 分钟）：可推荐 17 家，首屏 新万鑫银丝面（4.6）→ 清名桥面馆（4.5）→ 一缕炊烟（4.6）。H02 首屏是 王兴记（4.6）、廿一馄饨担（4.6）。连锁饮品已不在前六。
