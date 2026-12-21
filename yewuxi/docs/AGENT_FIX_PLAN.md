# 夜无锡 · AI Agent（问一句）修正方案

> 状态：已实施（2026-12-07 起按本方案落地，代码见 `app/assistant.py`、`app/domain.py`、`web/js/chat.js`；回归集 `tests/test_nlu_regression.py`）
> 范围：`/api/ask` 问句链路（前端 ask → `app/assistant.py` → `app/domain.py`）
> 评审方式：全部结论均以实测复现为准（`candidates.json` 100 店 / A34-B63-C3，`demo_at` 2026-12-05T22:30+08:00）

---

## 0. 背景与目标

「问一句」目前能正确解析结构化问句，但在**默认演示路径上存在肉眼可见的自相矛盾**，且 7 条示例问句里 4 条必然空态。目标是在不改动硬约束、不放宽 A 级准入的前提下，让问句答案与列表口径一致、让空态有下一步。

### 不动的部分（评审确认）

- 规则优先、模型只补位，槽位级合并（模型不覆盖用户明说条件）——`assistant.py` `_intent`
- 模型输出全字段白名单 + 丢弃无法映射的口语说法——`_sanitize_llm`
- 语义召回只做标注、不当硬过滤——`_retrieve` / `_annotate`
- 假设来源逐项标注（用户说的 / 定位推断 / 系统默认 / 自动放宽）——`ask()`
- 排序意图独立成参数，不改硬约束与准入——`domain.sort_key`

---

## 1. 问题清单（全部实测复现）

### P0-1 问一次之后按钮图标永久消失

`#askSubmit`（`web/index.html:95`）与 `#applyFilters`（`web/index.html:154`）结构为 `<svg class="ui-icon">` + `<span class="btn-label">`，但 `web/app.js` 用 `textContent` 整体替换子节点：

- `app.js:476` / `484` / `515`（`#askSubmit`）
- `app.js:563` / `582`（`#applyFilters`）

首次提问 / 首次筛选后图标消失。`web/js/dom.js:105` 已有正确的 `icon() + btn-label` 写法可复用。

**修法**：只改 `.btn-label` 的 `textContent`，不动 SVG。

### P0-2 系统假设被当作用户条件写回筛选器

`applyIntent`（`app.js:434-459`）把 `intent.fields` 全量写入控件（时间 / 预算 / 步行 / 酒店 / 片区 / 类别 / 搜索词）。但这些字段里只有 `intent.given` 是用户真说的；后端产出的 `intent.assumed` 在 `web/` 全仓零引用。

结果：用户手动调好的预算 / 步行 / 时间，会被一句开放式提问重置成系统默认值，且筛选卡片看起来像用户自己改的——与后端「假设必须披露」的设计自相矛盾。

**修法**：只写回 `given` 中的槽位；假设项要么不动，要么写回时在控件上打「系统假设」标记。

### P0-3 7 条示例问句里 4 条必然空态

实测（纯规则、`api_key` 置空）：

| 示例问句 | items/total | 主排除原因 |
|---|---|---|
| 22:30 住清名桥，人均30，步行10分钟内，不吃海鲜 | 0 / 0 | 预算不符或未知 19 |
| 凌晨1点吃夜宵，预算50，不吃海鲜 | 0 / 0 | 预算不符或未知 27 |
| 南长街附近有什么营业到23点后的甜品？ | 0 / 0 | 类别不符 19 |
| 步行5分钟能找到人均20以内的馄饨吗？ | 0 / 0 | 类别不符 33 |
| 崇安寺附近人均60以内有什么？ | 2 / 2 | — |
| 给我推荐几个餐馆 | 3 / 5 | — |
| 附近最近的 | 5 / 5 | — |

两类根因，互相独立：

- **类别零 A 级**（甜品 / 奶茶 / 咖啡 / 小吃）：27 个类别里 14 个没有 A 级店。`resolve_category` 候选集是全量类别（`assistant.py:234`），而 `domain.candidate` 只放 A 级（`domain.py:264`）。实测：`咖啡厅` A=0/共4、`甜品店` A=0/共1、`小吃` A=0/共2、`烧烤` → unresolved。
- **预算低于 A 级价格分布**：34 家 A 级 `avg_price` 实测 min 5 / p10 27 / 中位 85；`≤20` 3 家、`≤30` 5 家、`≤50` 7 家、`≤60` 10 家、`≤80` 14 家、`≤120` 28 家。「人均30」「预算50」两档基本无店可推。

**修法**：
1. 止血：把示例问句的预算 / 品类改成实测非空（纯数据改动）。
2. 机制：类别归一时优先落到有 A 级店的类别；一个都没有时走诚实的库级缺口文案，不假装过滤成功。

### P0-4 答案与列表口径不一致

答案用 `items` / `total`（`levels=('A',)`，`domain.py:262`），列表用 `candidates` / `candidates_total`（`POOL_LEVELS=('A','B')`，`domain.py:397`）。

实测默认查询（`附近最近的`，`limit=10`）：

- 答案：`total=5`，top3 = 一缕炊烟 / 倒倒满 / COMMUNE幻师
- 列表：`candidates_total=9`，9 家里 4 家是 B 级，top3 第三名是 97LIVE HOUSE旗舰店（B 级，答案里没有）

更严重的是 `给我推荐几个餐馆`（`limit=3`）时**三个数字同时出现**：答案 3 / 计数 9 / 渲染 3。

- `result['candidates'] = pool[:query.limit]`（`domain.py:441`）→ 渲染 3 条
- `render.js:93` 用 `candidates_total` 显示 9
- `narrate` 用 `total`（A 级 5）叙述

**修法（方案 A）**：`candidates` 不再被 `limit` 截断，改用独立固定上限；`limit` 只作用于 `items` / 答案叙述。

体积论证：`/api/ask` 的 `result` 前端只读 `data.result?.route`（`app.js:503` 唯一一处），`items` / `candidates` 无人读（列表由 `refresh()` 重新取）。因此：

- 列表路径：前端本来就传 `limit=50`，`pool[:50]` 与现状一致 → 零体积变化
- ask 路径：裁掉 `result.candidates` 或只留 id → 响应体不涨

### P0-5 `limit` 截断时答案不提「其余 N 家」

`narrate` 用 `if len(items) > 3`（`assistant.py:822`）判断是否补「其余 N 家见列表」。`limit=3` 时 `len(items)==3`，这句不出现 → 答案变成「共 5 家符合条件」+ 只列 3 家 + 剩下 2 家只字不提。

**修法**：改用 `total` 计算（`total - 3`）。

### P0-6 `unavailable` 算了但没人看

`recommend` 已返回 `unavailable` / `unavailable_total`（`domain.py:437`），实测默认查询 `unavailable=10`（A 级口径）、`not_open_total=27`（A+B 口径）。

前端全仓零引用 `data.unavailable`：`web/js/map.js:181` 的 `unavailable(message)` 是**瓦片加载失败**提示，与此无关；但 `web/styles.css:1162` 起已写好 `.unavailable-block / -title / -note / -card / -index` 一整套样式，**没有任何 JS 渲染它**。

结论：不是「没设计」，是「设计好了没接线」。

**修法**：接回 UI（复用现成样式），并把口径统一到 `POOL_LEVELS`，避免造出第三个数（10 / 27 / 9）。

### P1-1 明文 HTTP 携带 API key

`_load_config`（`assistant.py:423`）只校验 scheme ∈ {http, https}。因此 `YEWUXI_LLM_BASE_URL=http://api.deepseek.com` 会把 `Authorization: Bearer <key>` 明文发出。

**修法**：非 loopback 主机强制 https，否则拒绝并降级为纯规则。

### P1-2 `relax` 在双约束卡死时返回空数组

实测示例 1 和示例 4 的 `relax=[]`、`rescue` 也没有 → 前端 `relaxOptions` 空，用户无路可走。

注意：`walk_budget` 组合放宽**已经存在**（`domain.py:511-526`，注释即「单项放宽常常仍然不够（深夜时段 + 小半径叠加），再给一个「步行+预算」组合」）。它没救回示例 1/4 的原因是**判定门槛**：

```python
if total >= RELAX_MIN_ITEMS:   # domain.py:520，>= 3 家
```

示例 4 那家要 52 分钟，组合放宽到最大档（步行 30 + 预算 200）也凑不到 3 家 → 整项被跳过。

**修法**：门槛从 `>= RELAX_MIN_ITEMS` 改为 `> current_total`，让「凑不满 3 家但至少多 1 家」时也能给出下一步。

### P1-3 `empty_reason` 最大桶 ≠ 瓶颈

`empty_reason`（`domain.py:388`）取 `max(relevant.items(), key=count)`，已排除「非A级数据」。示例 4 的桶是 `{'类别不符': 33, '预算不符或未知': 1}`——33 家是分母噪音（本来就不该出现的其它品类），真正卡住用户的只有 1 家。

同时 `EMPTY_HINTS['类别不符']` 的固定文案是「该片区没有所选品类的 A 级店」，但示例 4 的 `area_id` 是**空字符串**（没命中任何片区词）——无片区约束时也会说「该片区」，属于二次误导。

**修法**：走 near-miss，直接报最接近的那一家及差距。所需字段（`avg_price`、`distance_m` / `walk_minutes`、`hours`）全部现成。

### P1-4 忌口被数据缺口吃掉

34 家 A 级里 16 家 `allergens` 缺失：其中 `None` **9 家**、空数组 `[]` **7 家**。

规则是 `shop.get('allergens') is None` 即排除（`domain.py:277`，未知不当作满足，设计正确），所以**真正吃掉问句的是 `None` 那 9 家（26%）**，空数组的 7 家是「已核验为无过敏原」不参与排除。示例 1、2 都带「不吃海鲜」。

**修法**：数据侧补这 9 家的 `allergens`，性质与 T40 补营业时段相同。

### P2 清单（排在第 1 批之后）

- 意图缓存键 `(id(data), text)`（`assistant.py:599`）：数据集对象回收重建后 `id` 可能复用。多轮追问引入会话上下文后必须带上上下文，否则「换便宜点的」会命中上一句缓存。**建议与多轮追问一起做。**
- LLM 默认超时 30s（`assistant.py:415`）+ 前端 fetch 无 `AbortController`（`web/js/api.js:23-33`）：网关卡住时用户盯「正在理解…」最多 30 秒。规则层已覆盖大部分句子，建议压到 8–10s。
- `_safe_polish`（`assistant.py:781-789`）只校验数字，不校验店名与「系统假设，可改」标记。默认 `YEWUXI_LLM_NARRATE=0` 暂时安全，开启前需补守卫。
- 建议面板（`app.js:73-98`）：只在 focus/click/Esc 开关，外部点击与失焦不关闭；`role="listbox"` + 按钮 `role="option"` 但无方向键导航与 `aria-activedescendant`，输入框也无 `role="combobox"`。
- `degraded` 是死字段：前端只读 `llm.enabled` / `intent.fields.sort` / `retrieval`。`unresolved` 非空时 `degraded` 恒为 `False`（`assistant.py:557` 表达式带 `and not intent['unresolved']`）——「吃点烧烤」这种库里没有的品类会回一个看起来正常的答案。修的时候必须同时给 UI 钩子。
- `querySummary` 写死「综合分排序」（`render.js:95`），排序意图不体现在界面。
- `semantic_hit` / `soft_matches` 前端零引用：RAG 每次开放式提问跑本地 embedding（2–4s），只在答案留一句「语义召回 N 条」。`_annotate`（`assistant.py:590`）已写进 `items` 和 `candidates`，卡片标注是零后端成本。

---

## 2. 落地耦合点（改动前必须同步）

| 位置 | 现状 | 改口径 / 改字段时要动 |
|---|---|---|
| `tests/test_domain.py:35-37` | `eligible(...)` / `unavailable_item(...)` 用默认 `levels=('A',)`；`unavailable_total == len(unavailable)` | 放宽 `unavailable` 到 A+B 后 **35、36 必须显式传 `levels=('A','B')`**，否则 35 退化成空转断言、36 直接红 |
| `tests/test_domain.py:45` | 断言 `unavailable` 每项 `data_level == 'A'` | 口径放宽后 **会红，必须同步改** |
| `tests/test_domain.py:51-52` | `len(pool) <= candidates_total`、`candidates_total >= total` | 方案 A 下仍成立（变为相等） |
| `tests/test_domain.py:53-64` | pool 降序 / `status=='open'` / A+B 下 eligible / 预算步行达标 / 打烊店不与 pool 交集 / `not_open_total >= len(unavailable)` | 仍成立 |
| `tests/test_http.py:141-146` | 只断言 status 与不与 items 交集 | **不用动** |
| `scripts/check_frontend.cjs:167` | 硬断言建议问句必须 7 条 | 改数据驱动要同步改 |
| `.github/workflows/ci.yml` | 现有 5 步（数据契约 / 单测 / 前端契约 / 密钥 / 全链路） | NLU 回归集加第 6 步 |
| `app/server.py:206` | POST 白名单 `('/api/corrections', '/api/ask', '/api/ratings')` | 加 `/api/ask/preview` 要同步 |
| `app/server.py:211` | `read_json(4096)` | 多轮追问传上下文要放宽；**只传 fields + top5 id，不要传整个 result** |
| `app/server.py:214` | `set(body) - {'text', 'origin'}` 白名单 | 加字段要同步放宽 |

### 测试空转警告

`test_domain.py` 用的是 `data/demo.json`（`L16`）。三 seed 默认查询实测：

| seed | items/total | unavailable | candidates/total | not_open |
|---|---|---|---|---|
| demo.json | 3 / 3 | **0 / 0** | 3 / 3 | 1 |
| candidates.json | 5 / 5 | 10 / 10 | 9 / 9 | 27 |
| frozen.json | 10 / 10 | 0 / 0 | 10 / 19 | 0 |

因为 demo.json 的 `unavailable=0`，`test_domain.py` 的 L32-36、L42-45、L61-63 循环体**今天一次都不执行**——这几条断言目前没在保护任何东西，口径放宽后会第一次真正运行并立刻红。

`L37` 的 `unavailable_total == len(unavailable)` 是定时炸弹：candidates.json 下 `10 == 10` **恰好等于默认 limit=10**，再加 1 家打烊店就红。

---

## 2.5 已拍板决策（开工依据）

### 决策 1：`assumed` → 全量写回 + 打「系统假设」标记

选**写回并打标记**（不是"不写回"）。理由不是透明度，而是**不写回会立刻制造新的不一致**：答案文本由后端用 `query`（含假设值）生成，列表由前端用控件值重新请求。场景：用户手动把预算调到 40，问「附近有什么好吃的」，后端按默认 120 答「共 5 家」；若不写回，列表按 40 渲染 → 又出现「答案 5 家 / 列表 2 家」。这正是第 1 批要消灭的病。

落地写死：

- `applyIntent` 保持**全量写回**（保证答案 = 列表）。
- `assumed[key] !== 'user'` 的控件加 `data-assumed` + 「系统假设」徽标（复用现有 `.chip` / `.is-on` 样式体系），并在答案区把假设项列成**可点 chip**，点一下定位到该控件。
- 答案里要明说「已按这句话重置了预算/步行」——现在 `notes` 只说「系统假设，可改」，**没提覆盖**。
- **baseline 继承放第 2 批**：让 `/api/ask` 接收当前控件值作 baseline，未提及的槽位沿用用户当前设置而非 `data.defaults`，「系统假设」升级成「沿用当前筛选」。它与多轮追问共用同一套上下文机制，第 1 批不碰，避免两套语义并存。

### 决策 2：示例问句定稿（7 条全部实测非空）

`check_frontend.cjs:167` 硬断言必须正好 7 条，**数量不变**。

| # | 问句 | 实测 | 备注 |
|---|---|---|---|
| 1 | `22:30 住清名桥，人均80，步行15分钟内，不吃海鲜` | 2 家 | 人均 60 / 80+步行10 均为 0；**80 + 步行15 是最小可行组合** |
| 2 | `凌晨1点吃夜宵，预算80，不吃海鲜` | 1 家 | relax 1 项 |
| 3 | `22:30 南长街附近还有火锅吗？` | 1 家 | 替换甜品；火锅店有 4 家 A 级，比甜品稳 |
| 4 | `步行15分钟能找到人均80以内的宵夜吗？` | 2 家 | 替换馄饨；保住「步行+预算+疑问句」教学点，去掉品类依赖 |
| 5 | `崇安寺附近人均60以内有什么？` | 2 家 | 不变 |
| 6 | `给我推荐几个餐馆` | 3 / total 5 | 不变 |
| 7 | `附近最近的` | 5 家 | 不变 |

第 2、3 条各只有 1 家，演示略单薄但非空，可接受；验收 1 的 CI 断言负责在数据漂移时报警。

### 决策 3：near-miss 不得复用 `empty_reason` 的桶统计

实测**第三种误导归因**：「崇安寺附近晚上7点有馄饨吗？」的桶是 `{'片区不符': 19, '非A级数据': 66, '到店或用餐时段不营业': 1, '类别不符': 14}`，最大桶是「片区不符 19」，`empty_reason` 于是说「该片区没有符合条件的店；可切换片区或不限片区」——用户会去切片区，**正确动作却是改时间**（relax 已给出「提前 30 分钟出发 → 1 家」）。

真瓶颈是王兴记 `07:00—19:30`：19:00 到店 + 停留 20 分钟 = 19:32 > 19:30，**停留窗口放不下**（不是没开门，也不是 18:30 才营业）。

**修法**：near-miss **必须按单店判定**，四类原因各自给出可操作建议：

| 原因 | 判定 | 建议动作 |
|---|---|---|
| 已打烊 / 停留窗口放不下 | `unavailable_item(..., levels=POOL_LEVELS)` | 改时间（给具体日期+时段） |
| 超步行 | `walk(anchor, shop)` > `max_walk_minutes` | 放宽步行到 N 分钟 |
| 超预算 | `avg_price` > `budget` | 提高预算到 ¥N |
| 库级无该品类 A 级 | 该品类 A 级家数为 0 | 单独库级缺口文案 + 列 B/C 候选 |

---

## 3. 实施顺序

> **状态**：三批 + 收尾 + 问句矩阵实测全部落地（208 项单测 / `check_frontend` / `e2e_check` 全绿，浏览器实测覆盖图标、
> 系统假设标记、不可去区块、意图预览、多轮追问、near-miss、键盘导航、降级提示、排序标签、语义标注与片区缺口）。
> 验收 4 的 9 家 `allergens=None` 已立项（清单与留痕口径见 §4），等人工核验后再补数据。
> 真实模型联调未做：网关 `127.0.0.1:3001` 未运行，离线部分（polish 守卫、降级路径）已由 mock 覆盖。

### 第 1 批（零风险 / 立刻见效）

1. **图标修复**（P0-1）：只改 `.btn-label` 的 `textContent`。
2. **`given` / `assumed` 分流写回**（P0-2）：`applyIntent` 只写回 `given` 槽位。
3. **HTTPS 强制**（P1-1）：非 loopback 主机强制 https，否则降级纯规则。
4. **示例问句止血**（P0-3 前半）：把 7 条示例的预算 / 品类改成实测非空。
5. **口径统一**（P0-4 + P0-5）：`candidates` 不被 `limit` 截断（方案 A）+ `narrate` 用 `total` 算「其余 N 家」+ ask 侧裁掉 `result.candidates`。
6. **`unavailable` 接回 UI**（P0-6）：复用现成 `.unavailable-*` 样式，口径统一到 `POOL_LEVELS`，同步改 `test_domain.py` 的 35 / 36 / 37 / 45。

### 第 2 批（能力提升）

7. **`relax` 门槛放宽**（P1-2）：`walk_budget` 从 `>= RELAX_MIN_ITEMS` 改为 `> current_total`。
8. **near-miss**（P1-3）：区分三种不可去原因（超预算 / 超步行 / 已打烊）+ 覆盖 B 级；类别零 A 级走单独库级缺口文案。
9. **意图预览 chip**：新增 `POST /api/ask/preview`（只跑 `parse_rules`，实测 0.15–0.25ms，纯函数无网络），前端 debounce 300ms 显示识别到的槽位。注意预览只覆盖规则层，`covered==0` 时真实 `ask` 还会走 RAG/LLM，chip 要能表达「这句暂时没听懂，会走语义召回」。
10. **多轮追问**（最高价值）：前端回传上一轮 `intent.fields` + top5 item ids，后端加指代消解（规则先行：「便宜点 / 近点 / 换一批 / 第 N 家」映射成对上一轮槽位的增量修改），模型兜底。同步做 `id(data)` 缓存键带上上下文 + 意图超时压到 8s + 前端 `AbortController`。
11. **NLU 回归集 + ci.yml 第 6 步**：没有它，前 4 项都会静默回归。

### 第 3 批（P2）

1. **缓存键**：`id(data)` 换成数据指纹（`schema_version` + `demo_at` + `mode` + 店 id 序列），对象重建后不再串味。
2. **polish 守卫**：`_safe_polish` 增加标记守卫（不得删掉「系统假设 / 沿用上一句 / 不是实时状态 / 见列表」）、店名守卫（不得出现原文没有的店名，也不得把结论里的店全换掉）与长度下限。
3. **建议面板可访问性**：输入框 `role="combobox"` + `aria-activedescendant`，方向键导航、Enter 选中、外部点击与失焦关闭。
4. **降级原因细分**：`degraded_reason` 区分 `unresolved_category`（品类不在库内，走语义召回）与 `no_slot_recognized`；答案区给出对应提示行。
5. **`querySummary` 排序标签**：按 `query.sort` 显示排序方式，与答案区的意图 chip、答案正文共用 `sortLabels` 单一来源（前后端各一份，回归集逐键比对）。
6. **`semantic_hit` / `soft_matches` 可视化**：卡片上补「语义相关」与软偏好标签（软偏好由后端转成可读文案），只做标注不参与准入与排序。

### 收尾（实测发现的三处不一致）

7. **排序标签在列表刷新前的窗口**：`querySummary` 原来只在 `renderResults` 里按响应重写，问句返回后到列表请求返回之间仍显示上一轮排序。改为在 `refresh()` 发请求前按本次参数同步（`syncQuerySummarySort`）。
8. **`narrate` 的排序措辞**：答案正文原来用「按「离我最近」排序 / 按可解释评分排序」，与 chip 和列表标签不是同一套话。统一为「按 X 排序」，`sortLabels` 的值不再自带「排序」二字（否则 score 会拼出「按综合分排序排序」）。
9. **语义标注链路**：`_annotate` 只写 ask 的 `result`，而列表是 `refresh()` 重新取的，卡片永远拿不到 `semantic_hit`。改为 `state.semantic = { key: 查询串, ids: 召回店 id }`，`tagsFor` 按查询串回查——条件一变标注自动失效。
10. **区块残留**：`refresh()` 发请求前把上一轮的「不可去」与「最接近的一家」先收起来（原来只收 `emptyResults`）。

### 问句矩阵实测（180 条）发现的三处缺陷

11. **`relax` 探测口径不一致**：`_count_eligible` 用 `eligible` 的默认 `levels=('A',)`，而 `current_total` 来自 A+B 的排序结果——探测值恒 ≤ 门槛，放宽建议被系统性漏掉。统一到 `POOL_LEVELS` 后，空态无 relax 从 40 条降到 23 条（剩余 23 条都有 near-miss 兜底）。
12. **片区缺口被误报成品类缺口**：`_near_miss_one` 过滤片区不符的店，所以「南长街馄饨」（馄饨店全在崇安寺）既没有单店 near-miss、`library` 条也不成立（该品类有 A 级店），只剩 `empty_reason` 的最大桶说「换品类」——正确动作是「不限片区」。新增 `area` 类 near-miss 条目（按单店判定）+ relax 的「不限片区」选项 + 前端 `applyRelax` 支持 `area`。空态死路从 18 条降到 0。
13. **假设来源措辞错误**：问句没提的槽位（`default` / `origin` / `snapshot`）被统一说成「系统假设：已按这句话重置」——那句话里根本没有这个值。改为按来源给准确措辞（`ASSUMED_NOTES` 前后端同源）：只有 `context` 是「沿用上一句」，其余都是「这句没提」。回归集断言不得出现「已按这句话重置」。

### 可访问性补口

14. **列表刷新期间的读屏状态**：结果标题加 `aria-live="polite"`，`#resultsList` 在请求期间置 `aria-busy="true"`、`finally` 里复位（含失败路径）。

### 性能实测（无瓶颈，未改动）

`parse_rules` 0.19ms · `recommend` 4.67ms · `near_miss` 2.07ms · `relax_suggestions` 3.33ms · ask 全链路 5.12ms · 空态全链路 4.11ms。

---

## 4. 验收标准

1. 7 条示例问句：`total > 0` **或** `relax` 非空 **或** `near_miss` 非空，三者至少一个成立（写进 CI）。定稿 7 条见 §2.5 决策 2。
2. 计数与渲染条数取自同一数组（方案 A；ask 侧裁掉 `result.candidates`）。
3. `limit` 截断时答案仍说明「其余 N 家见列表」（用 `total` 计算）。
4. 9 家 `allergens=None` 补数据立项。
5. near-miss 区分三种不可去原因 + 覆盖 B 级；**且不得复用 `empty_reason` 的桶统计，必须按单店判定**（已打烊 / 超步行 / 超预算 / 库级无该品类 A 级），四类原因各自给出可操作建议。
6. 「已打烊」用查询日当天时段（**多时段取 max**），「换个时间」给具体日期+时段。
   - 实现约束：`service_window`（`domain.py:157-176`）只回看 `offset in (-1, 0)`，**不做前瞻**；且 `max(matches)` 在不互相包含的两段（如 10:00—14:00 与 17:00—22:00）会取错。
   - 需新写前瞻函数：按 `(day, period)` 时间序找**第一个满足 `stay` 的窗口**，约 10 行，不可复用 `service_window`。
7. `unavailable` 接回 UI（复用现成 `.unavailable-*` 样式）+ 口径统一到 `POOL_LEVELS`，**同步改 `test_domain.py` 的 35 / 36 / 37 / 45 并显式传 `levels=('A','B')`**——否则会造出第三个数（10 / 27 / 9）。
8. 补一条基于 `candidates.json` 的 unavailable 用例，让这块断言不再空转。
9. `relax` 的 `walk_budget` 门槛从 `>= RELAX_MIN_ITEMS` 改为 `> current_total`。

### 验收 4 的立项清单（待人工核验，代码侧不动）

`allergens=None` 的 9 家 A 级店（规则是 `shop.get('allergens') is None` 即排除，未知不当作满足）。
过敏原必须来自实地/菜单核验，**不得由代码或模型推断填充**，所以只立项：

| shop_id | 店名 | 品类 | 人均 | 片区 | 招牌菜（核验线索，非结论） |
|---|---|---|---|---|---|
| S-A209 | 重庆瑞君香老火锅 | 火锅店 | ¥89 | A | 火锅 |
| S-A218 | 阿福茶馆 | 茶艺馆 | ¥89 | A | 茶艺馆 |
| S-B206 | 地锅三国地锅鸡(八佰伴店) | 中餐厅 | ¥53 | B | 中餐 |
| S-B207 | 源麦甜·品质千层(梁溪店) | 餐饮相关 | ¥60 | B | 千层 |
| S-B211 | 班岚(无锡八佰伴店) | 福建菜 | ¥127 | B | 中餐 |
| S-B212 | 一只蹄胖伴只鸡(置业新天地店) | 餐饮相关 | ¥105 | B | 鸡肉 |
| S-B217 | 柴熹港式苏韵海鲜火锅(小娄巷历史文化街区店) | 火锅店 | ¥658 | B | 海鲜火锅 |
| S-B220 | 万潮记(小娄巷历史文化街区店) | 中餐厅 | ¥221 | B | 粤菜 |
| S-B222 | 沐庭轩SPA | 茶艺馆 | ¥154 | B | 头疗 |

「招牌菜」列只是核验时先看哪道菜，**不是**写入依据——店名里有「海鲜」不等于每道菜都含海鲜，
写错会直接让「不吃海鲜」的用户踩雷。

核验口径：

- 字段取值：`allergens` 为 `null`（仍未核验）或 `["seafood","peanut","milk","egg"]` 的**去重子集**；
  空数组 `[]` 表示「已核验且不含这四类」，与 `null` 语义不同（`storage.py` 会校验唯一性与枚举）。
- 必须同时在 `evidence` 表留一条 `field: "allergens"` 的记录，否则等于没核验：
  `source_type` ∈ `official / phone / platform / ugc`，`result` ∈ `supports / closed / uncertain`，
  并填 `source_url`（或电话核验记录）、`observed_at`、`expires_at`、`quote`。
- 补完前「不吃海鲜」这类问句会少算这 9 家；补完后跑一遍回归集确认 7 条示例的 `total` 没有意外变化。

### 建议的 CI 护栏

NLU 回归集里直接收录这 7 条示例问句，断言 `total > 0 或 relax/near-miss 非空`——让「演示翻车」由 CI 拦住，而不是靠人记得。

---

## 5. 实测基线（改动前后对照用）

```
数据：candidates.json，100 店 / A34-B63-C3，demo_at 2026-12-05T22:30+08:00（weekday=5 周六）
POLICY：walk_factor 1.3 / walk_speed_m_per_min 70
A 级 avg_price：min 5 / p10 27 / 中位 85
  ≤20:3  ≤30:5  ≤50:7  ≤60:10  ≤80:14  ≤120:28
类别：27 个，其中 14 个无 A 级店
  咖啡厅 A=0/共4  甜品店 A=0/共1  小吃 A=0/共2  烧烤 unresolved
allergens：None 9 家 / 空数组 7 家（共 34 家 A 级）
parse_rules 单次耗时：0.15–0.25ms

默认查询（附近最近的）：items 5 / total 5 / candidates 9 / candidates_total 9 / unavailable 10 / not_open_total 27
limit=3 查询（给我推荐几个餐馆）：items 3 / total 5 / candidates 3 / candidates_total 9

near-miss 参考（步行自 H01 清名桥英迪格）：
  惠山泥人咖啡(南长街店)  B  09:30—21:30        14 min  ¥34
  博物馆咖啡              B  当天 09:30—19:30    11 min  ¥57   （周内最晚 20:00，days:[0,6]）
  Decent Espresso         B  当天 09:00—18:00    56 min  ¥25
  岛COFFEE(镇巷小区店)    B  10:00—19:00 + 12:00—18:00  54 min  ¥32
  有点糯（唯一甜品店）    B  10:00—20:00        54 min  ¥25
  王兴记（中山路总店）    A  小笼馄饨 ¥28  area_id=B  自 H01 步行 52 min  hours 07:00—19:30
```

### 归因陷阱基线（验收 5 的反例）

| 问句 | 最大桶 | `empty_reason` 说法 | 真瓶颈 | 正确动作 |
|---|---|---|---|---|
| 崇安寺附近晚上7点有馄饨吗？ | 片区不符 19 | 该片区没有符合条件的店；可切换片区 | 王兴记 19:00 到店 + 停留 20min = 19:32 > 19:30 | 改时间（relax: 提前 30 分钟 → 1 家） |
| 步行5分钟能找到人均20以内的馄饨吗？ | 类别不符 33 | 该片区没有所选品类的 A 级店 | 唯一那家 52 分钟 + ¥28 | 放宽步行 + 提高预算 |
| 想喝咖啡（22:30） | 类别不符 34 | 该片区没有所选品类的 A 级店 | 4 家全 B 级：2 家已打烊 + 2 家超步行 | 库级缺口文案 + 分列两类原因 |
