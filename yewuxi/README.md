# 夜无锡·食味图谱 MVP

> 一个可审计、可解释、可降级的夜食关系图谱演示。主应用使用 2026-12-05 采集的真实候选快照（100 店 / A34-B63-C3，333 条证据 / 354 条关系），但不代表实时营业、价格、导航或预订承诺。
>
> **复现基线**：当前 main 快照（2026-12-05 采集，2026-12-21 复评）· schema 2.0.0 · `data/candidates.json` sha256 `4bfbbf4e0b1278429563749db34a40729c46f75b3626a9e7e134e2c1bdc8b63c`。下文命令均在 `yewuxi/` 下执行；换了数据就要重跑 Golden Query 与 G1/G2，不能拿旧指标对新快照。历史 tag `data-v3`（`9893ea06…`）只对应 12-04 旧快照。
>
> **定级修复（2026-12-21）**：`promote_level.py` 改为「A 级只从 14 个核心字段全部有值的店铺中产生」，9 家缺属性店仅进 B，恢复 12-03 已核验的 34 家完整 A 级（清名桥 26 + 崇安寺 8），A 级完整率回到 476/476。

## 1. 快速启动

要求 Python 3.11+（已在 Python 3.13 验证），无需安装第三方包：

```powershell
cd yewuxi   # 在仓库根目录执行
python scripts/validate_data.py data/candidates.json
python scripts/validate_data.py data/frozen.json
python -m unittest discover -s tests -v
node scripts/check_frontend.cjs
python scripts/scan_secrets.py
python scripts/eval_golden.py --strict --out data/golden/report.json
python scripts/gate_g1.py --as-of 2026-12-05T22:30:00+08:00
python scripts/e2e_check.py
python scripts/gate_g2.py
python -m app.server --port 8000
```

> **密钥约定**：本仓库公开的是业务数据（店名、地址、电话、评分、证据），**不包含任何密钥**。高德与 LLM 网关的 key 只存本地（`data/.amap_key`、`data/.llm_key`，均在 `.gitignore` 内）；`scripts/scan_secrets.py` 在 CI 中做密钥卡口，扫描 API key / token / 私钥，命中即失败。

打开 `http://127.0.0.1:8000/`。停止服务：`Ctrl+C`。本地 SQLite 文件默认生成在 `data/scope_candidates.sqlite3`，已加入 `.gitignore`，删除后会从 `data/candidates.json` 重新初始化。**从旧数据版本升级时必须先删除这个 SQLite**：服务会保留已存在的库，不会因 `candidates.json` 变化自动重灌；不删会继续返回旧快照（例如 A01 仍是 00:00—24:00）。只绑定回环地址，未设计为生产公网服务。

### 1.1 复现排序结果（最小路径）

只想确认“排序能复现”，按下面三步即可；完整检查见 §1 命令块。

```powershell
cd yewuxi
python scripts/validate_data.py data/candidates.json
python scripts/eval_golden.py --strict --out data/golden/report.json
python scripts/gate_g1.py --as-of 2026-12-05T22:30:00+08:00
```

预期输出（当前 main 快照，2026-12-21 复评）：

| 命令 | 预期 |
|---|---|
| `validate_data.py` | `VALID: areas=2, hotels=20, shops=100, dishes=30, evidence=333, relations=354` |
| `eval_golden.py --strict` | HitRate@5 `1.0 (13/13)`；NDCG@5 `0.9961`；硬约束 `0/39`；空态 `14/14`；路线 `3/3`；解释断言 `234/234` |
| `gate_g1.py --as-of 2026-12-05T22:30:00+08:00` | `G1 状态：pass`；A 级完整率 `476/476`（34 家 × 14 字段）；22 点后营业证据 `15/15`；22:30 真正可服务 9 家 |
| `unittest discover -s tests` | `Ran 255 tests ... OK` |
| `gate_g2.py` | `G2 状态：pass（21/21 项通过）` |

**当前闸门状态（2026-12-21 复评，与当前快照哈希一致）**：

| 闸门 | 状态 | 关键结果 | 产物与数据哈希 |
|---|---|---|---|
| G1 数据可用 | **pass** | A 级完整率 476/476（100%）；22 点后营业证据 15/15（100%）；22:30 真正可服务 9 家 | `data/golden/g1_metrics.json`；`status=pass`；sha256 `4bfbbf4e0b1278429563749db34a40729c46f75b3626a9e7e134e2c1bdc8b63c` |
| G2 可演示 | **pass** | 21/21 项通过：三视图、10 查询、20 酒店卡、2 路线、版本一致 | `data/g2/g2_metrics.json`；`status=pass`；sha256 `4bfbbf4e0b1278429563749db34a40729c46f75b3626a9e7e134e2c1bdc8b63c` |
| G3 验证 | **未执行** | 30 人任务测试与 100 份问卷未做；交付定位为可行性原型/内部演示，不得写“验证通过” | 不在 CI 内 |

数据哈希核对（应以上述 sha256 开头）：

```powershell
(Get-FileHash data/candidates.json -Algorithm SHA256).Hash.ToLower()
git describe --tags
```

注意：`data-v3` / `delivery-v1` tag 指向 12-04 的旧快照（`9893ea06fc2f90d353b494f1d996231aea75c5960eb5c310e61d319da440d60b`），当前 main 快照以 `candidates.json` 文件哈希 `4bfbbf4e0b1278429563749db34a40729c46f75b3626a9e7e134e2c1bdc8b63c` 为准；G1/G2/E2E/Golden 四份产物已全部按该哈希重跑对齐（E2E 为 `data/e2e/report.json`，Golden 为 `data/golden/report.json`）。

注意：Golden Query 标签为 `rule_seeded_unadjudicated`，HitRate@5 1.0 只作软件回归基线，不是推荐准确率或用户效果。

## 2. 交付结构

- `app/schema.py`：冻结的 6 张业务表、版本号与全部枚举常量。
- `app/storage.py`：JSON 数据契约校验、SQLite schema、原子种子、纠错待审记录。
- `app/domain.py`：北京时间解析、跨午夜营业、证据 TTL/冲突规则、硬过滤、可解释排序、酒店往返路线。
- `app/geo.py`：WGS84↔GCJ-02 转换、球面直线距离、按出行方式估时、评分加权热力重心。纯函数，供「地图选点 + 半径排名」复用；当前 `hotel_id` 主流程不调用它，行为不变。
- `app/server.py`：标准库 HTTP API、同源/Host 校验、CSP、静态资源。
- `web/`：原生响应式 H5，主地图为本地 vendor Leaflet + 高德栅格瓦片（GCJ-02），瓦片不可用时降级为相对位置示意；顶栏三个视图为「问一句 / 今晚找店 / 数据可视化」。
- `data/candidates.json`：主应用数据源，2 片区、100 家候选店（A34/B63/C3）、20 家酒店、30 道菜、333 条证据、354 条关系（near_hotel 200 / located_in 100 / serves 30 / night_partner 24）；坐标为 GCJ-02，与高德底图一致；S-A162 标记 `duplicate_of=A04`，不进入地图与推荐。
- `data/frozen.json`：保留的 2 片区 / 40 家合成演示种子，仅用于旧快照回归与对照。
- `data/demo.json`：保留的 5 片区 / 22 店旧版演示种子，仅供单元测试与对照。
- `data/golden/`：30 条 Golden Query、标签与评测报告（含 5 条已订酒店路线报告）；`data/dedupe/`：按当前快照重扫的 200m 重复候选（642 对，高风险 1 对 A04↔S-A162，中风险 0）与双签清单；`data/audit/`：**data-v3 旧快照**的 A34 全查 + B64 抽 13 审计（B 级展示店已重选，47 家样本中 12 家已不在当前快照，须重跑后才能引用为当前准确率）；`data/proxy_test/`：12 个代理画像的任务记录与用时（脚本 persona，非真人）。
- `data/content_cards.json`：30 条内容终稿（老店故事 12 / 夜食路线 6 / 短视频脚本 6 / 用户投稿 6），每条带来源 URL / 证据 ID 与审核状态；`scripts/build_content_cards.py` 可复算，`/api/content-cards` 提供读取。
- `data/e2e/report.json`：`scripts/e2e_check.py` 生成的三条查询全链路联调记录（地图 A/B 点位、排序、路线与数据版本）；`data/g2/g2_metrics.json`：`scripts/gate_g2.py` 的三视图 / 10 查询 / 20 酒店卡闸门结果。
- `docs/G2闸门评审-2026-12-04.md`、`docs/报告初稿-2026-12-04.md`：G2 评审与四段式报告初稿（方法/数据卡/结果/局限）。
- `docs/T44-交付清单核对-2026-12-04.md`、`docs/T45-答辩稿与演示脚本-2026-12-04.md`：8 项交付物逐项核对与 5 分钟答辩/演示脚本。
- `tests/`：数据契约、SQLite原子性、推荐边界、HTTP契约、坐标转换、top10 快照、Golden Query、去重与内容卡共 255 项自动化测试（2026-12-21 实测 `discover` 计数；历史文档里的 129 / 141 / 244 是各自日期下的快照，未回改）。
- `docs/SCHEMA.md`：6 张业务表、全部枚举与变更政策的冻结文档（v2.0.0）。
- `docs/CONTRACT.md`：前后端接口冻结契约。
- `docs/方案修订与分组.md`、`docs/数据采集与验收.md`：方案审查、分组、数据生产门禁。
- `docs/待实现-选点半径排名.md`：地图选点 / 6 km 半径排名 / 20 km 热力重心圆的规格与代价评估，**未实现**，动工前需确认。
- `docs/需求调研报告/`：外部提交的需求调研（n=42，PDF/DOCX/原始 XLSX）与 `对照现有实现-2026-12-08.md`；含样本边界，数字只用于方向判断。
- `scripts/coverage_report.py`：按调研 P0 口径测算「酒店 800 米内 A 级店数 / 含 30 元预算」，只读，复用 `app/geo`。
- `docs/reference/`：外部提交的留档（`旅途图谱原型-留档-2026-11-30.md`、`v2-content-delivery/`），只记录取舍与可复用部分，不含可执行代码。
- `tools/survey/`：独立问卷调研系统（端口 3000，纯标准库），用于 §5 的用户研究前置条件；与主应用两个进程，互不引用。
- `../.github/workflows/ci.yml`（仓库根目录）：push / PR 跑数据契约、单元测试、前端契约、密钥扫描、全链路联调、G1/G2 闸门与 NLU 回归；G3 为人工研究，不在 CI 内，CI 绿灯不等于 G3 通过。
- `docs/贡献审阅-2026-11-30.md`：本轮对全部外部提交的审阅结论与改动说明。

### 2.1 8 项交付物索引

| # | 交付物 | 先看这里 |
|---:|---|---|
| 1 | 知识图谱数据集 | `data/candidates.json`、`docs/SCHEMA.md` |
| 2 | H5 夜食地图 | `web/index.html`，起服务后打开 `/` |
| 3 | 30 条内容卡 | `data/content_cards.json`、`/api/content-cards` |
| 4 | 20 张酒店卡（含已订酒店说明） | `/api/hotel-cards`、「今晚找店」视图内的酒店卡与路线入口 |
| 5 | 评测 / 测试报告 | `data/golden/report.json`、`data/e2e/report.json`、`data/g2/g2_metrics.json`、`docs/T32—T35` |
| 6 | 数据卡 / 合规 | `docs/T35-合规清单与数据卡-2026-12-03.md`、`docs/报告初稿-2026-12-04.md` |
| 7 | Agent 入口与 RAG 评测 | `POST /api/ask`、`app/assistant.py`、`app/rag.py`、`tests/test_assistant.py`、`tests/test_rag.py` |
| 8 | 开源仓库 | 本 README、`docs/SCHEMA.md`、`../.github/workflows/ci.yml`、当前快照（历史 tag `data-v3`） |

逐项核对结果与边界见 `docs/T44-交付清单核对-2026-12-04.md`。

## 3. 关键产品语义

1. A/B/C 是数据完整度，不是“老店认证”。A级是可进入推荐的完整度门槛，B级仅展示，C级不进入地图主展示。
2. 推荐先做硬过滤：A级、价格已知且不超预算、距离/步行时间、忌口字段明确、临时关闭、到店与用餐结束时段可营业、有效官方/电话证据。没有数据不会补成“0”。
3. 证据有效期取 `min(expires_at, observed_at + 30天)`；查询时刻已出现的 fresh `closed/uncertain` 证据直接否决；用餐结束必须仍被正向证据覆盖。跨午夜按北京时间和开门当天计算。
4. 距离字段分成直线距离与步行估算：演示用直线×1.3、70米/分钟向上取整，明确“非导航”。路线包含回酒店、预计用餐时长与全程预算，不硬凑3—5个点。
5. 排序版本固定为 `quality .36 / distance .10 / value .20 / heritage .16 / night .10 / hotel .08`（`app/domain.py` 的 `POLICY['weights']` 为唯一事实来源，本行与代码不一致时以代码为准），不是用户口碑实验结论；合作/商业位未实现。
6. 过敏列表为商户申报，不代表无交叉污染；`null` 是未知，有忌口时直接排除。
7. 真实快照的默认筛选为 `22:30 / 人均≤150 / 步行≤50 分钟`（`data/candidates.json` 的 `defaults`）：22:30 深夜时段 20 分钟 / 120 元内只有 9 家营业，放宽后各酒店营业中候选（A+B）为 12—19 家；硬约束（A 级、证据、营业时段、忌口）一条都不放宽。

## 4. API 示例

```powershell
curl http://127.0.0.1:8000/api/health
curl "http://127.0.0.1:8000/api/recommendations?hotel_id=H01&at=2026-12-05T22%3A30%3A00%2B08%3A00&budget=120&max_walk_minutes=20&limit=10"
curl "http://127.0.0.1:8000/api/routes?hotel_id=H01&at=2026-12-05T22%3A30%3A00%2B08%3A00&budget=120&duration=120"
```

纠错提交：

```powershell
curl -X POST http://127.0.0.1:8000/api/corrections `
  -H "Content-Type: application/json" `
  -d '{"shop_id":"S01","field":"hours","message":"演示营业时间需要人工复核"}'
```

可选的自然语言入口（规则优先，不配置模型也能用）：

```powershell
curl -X POST http://127.0.0.1:8000/api/ask `
  -H "Content-Type: application/json" `
  -d '{"text":"22:30 住清名桥，人均120，步行20分钟内"}'
```

预期 `intent.method=rules`、`llm.called=false`、`result.total=6`。结构化问题不调用模型；只有规则识别不到明确条件时才走模型兜底。

顶部导航栏按「问一句 / 今晚找店 / 数据可视化」排序，默认进入「问一句」。「问一句」是一个对话视图：开场白只留一句简短欢迎，输入框不再显示示例占位或点击下拉；4 条完整示例问句（测试语句）直接排在输入框下方，点击示例只把整句填入输入框、不自动提交。每一问一答各落一条气泡，答案只保留编号结论、必要的降级提示与可点动作（空态也按「最接近的是：1. … 2. …」逐条说清差距），并把识别出的时间、预算、步行、忌口与类别写回筛选器，列表与地图随之刷新。路线规划回复为简洁的时间线卡片（总时长/步行/人均 + 站点）；每条回答气泡最右下角统一有「前往」按钮，点它再跳到地图并标出路线/结果。用户一旦手动调整筛选，控件上的「系统假设」标记立即消失。提问后先显示约 1 秒的「理解条件 → 核对店铺与营业时间 → 整理回答」过渡；结构化问句由规则与规划器直接计算，只有规则听不懂的模糊问句才调用本地 Qwen 模型补位。「不想打字？点词拼一句」放在「问一句」右侧栏，提供口味/预算/步行/忌口偏好快捷词，点选自动拼成完整问句；「钱比较少/性价比高/预算不多」等模糊表达会按价格从低到高推荐。日期时间默认当前北京时间（精确到分钟）、过去时间不可选；超出 12/05 快照证据有效期但在快照后 30 天推演窗口内的日期，按快照周同星期几的营业规律与证据推演，仍明确标注非实时。所有说明（数据来源、分级、排序口径、边界与使用方式）统一收进「数据可视化」最底部的弱链接「说明」，点开是独立的说明弹窗。

「问一句」按工具型 Agent 运行：先把规则/模型解析写成「理解这句话」步骤，再调用 `search_shops`（找店）、`inspect_shop`（查某一家详情：营业时间、人均、地址、招牌、证据与最近可去窗口）、`plan_route`（夜间路线）或 `probe_relax`（探测放宽方案），每一步的 `tool / title / detail / status` 随 `/api/ask` 的 `agent.steps` 返回（供接口核对，不展示在客户答案气泡里）；未说出口的条件写回筛选控件时标为「系统假设」，手动调整任一筛选后即清除。支持多轮指代：「第一家营业到几点」「这家好吃吗」会按上一句 `top_ids` 查详情且不改动当前筛选列表；结果偏少或空态时，放宽建议放在对话右侧「想多几家？」并可点击执行。

布局调整为：筛选器整体从「今晚找店」移到「问一句」右侧栏，不再放在地图页；A 点（入住酒店 / 片区 / 自动定位 / 自主选点）、日期时间、预算 / 步行 / 类别滚轮、避开与店名搜索使用紧凑尺寸，底部「找今晚的答案」会刷新后切到「今晚找店」看结果。旧版「当前筛选」摘要组件已删除，「想多几家？」与「清空对话」仍留在右侧栏底部。类别筛选只列出当前条件下确实有营业中结果的类别（`/api/recommendations` 的 `category_options`），可选类别少于 4 个时整个类别组件隐藏；已选类别若因时间、预算或片区变化变成 0 家，会自动回到「不限类别」重查。「今晚找店」保持简洁干净的地图 + 右侧店铺列表（沿用历史右侧布局）：地图只保留标题、底图、图例与自检，并在地图标题栏保留「自动定位 / 自主选点」入口，开启自主选点后在地图上点击即可选择坐标作为步行起点（带地图内提示与坐标 toast）；店铺详情、放宽建议、营业中排序卡片、不可去与最接近说明都在地图右侧的列表里，不塞进对话气泡。「问一句」左侧对话框与右侧筛选栏上下对齐、同高，对话记录区撑满高度，输入区与示例问句落在底部。

只有规则定不了「该走哪个工具」时才会调用本地小模型；接口兼容 OpenAI，默认指向本机 llama-server（`http://127.0.0.1:8080/v1`，模型名 `yewuxi-intent`）。配置项：`YEWUXI_LLM_ENABLED`（默认 0，关闭）、`YEWUXI_LLM_BASE_URL`、`YEWUXI_LLM_MODEL`、`YEWUXI_LLM_TIMEOUT`（默认 2.5 秒）、`YEWUXI_LLM_DAILY_TOKENS`（默认 20 万）。服务只接受 loopback 地址（SSH 隧道也落地到 127.0.0.1），不发 `Authorization` 头。模型只在 `search / route / detail` 三选一，`q / sort / soft` 从词表 enum 里挑；越界输出整次作废。模型不参与排序与证据判定，失败、超时、超预算、排队超过 0.4 秒或连续 3 次失败（熔断 30 秒）都会自动降级为规则。

可选的语义召回（RAG，只做候选召回与高亮标注，不参与排序，不写入答案正文）：

```powershell
python -m pip install fastembed
python scripts/build_rag_chunks.py --data data/candidates.json
python scripts/build_rag_index.py
```

默认走本地 `BAAI/bge-small-zh-v1.5`（512 维，fastembed，CPU，0 元）；模型缓存 `data/rag/models/`，索引 `data/rag/index.jsonl`，两者都已加入 `.gitignore`。首次建索引会下载约 90MB 模型，之后离线可用；国内下载慢可先设 `$env:HF_ENDPOINT='https://hf-mirror.com'`。也可切回 FreeLLMAPI：设 `YEWUXI_EMBED_PROVIDER=api`、`YEWUXI_EMBED_MODEL=bge-m3`；`bge-m3` 由 Cloudflare Workers AI 提供，需先在仪表盘 Keys 页添加 Cloudflare key，没有可用 embedding 提供方时 `/v1/embeddings` 会返回 502，建索引脚本会明确失败且不写半成品。embedding 失败或没有索引时运行时自动跳过，推荐结果与纯规则一致。

## 5. 从演示到真实数据的门禁

当前数据是公开采集快照，只用于软件功能、边界与接口演示。继续提升前必须：逐字段保存来源和采集日期；至少一次官方页面/电话核验；对跨午夜和节假日单独记录；独立复核10%；图片/文本授权；把真实来源 URL 和披露文案写入生产数据卡；运行 schema 校验、Golden Query 人工标签评测、数据审计与用户研究，才能把页面定位从“演示”改成“试点”。

**验收口径（2026-12-21 明确）**：最终验收采用 [`docs/方案修订与分组.md`](docs/方案修订与分组.md) 的 MVP 修订版，不把原方案 §8 的「300—500 实体 / 800—1000 关系」作为硬标准。按修订后口径，当前数据集为 152 个实体（2 片区 + 20 酒店 + 100 候选店 + 30 道菜）、354 条关系、333 条证据，符合「不追实体总量、每条关系有来源或明确推导规则」的 MVP 要求。

**闸门与定位**：G1「数据可用」与 G2「可演示」均已在当前快照上复评通过（见 `data/golden/g1_metrics.json`、`data/g2/g2_metrics.json`，与 `candidates.json` sha256 一致）；G3「验证通过」要求的 30 人真实任务测试与 100 份问卷**尚未执行**，因此当前交付只能定位为**可行性原型 / 内部演示**，不得表述为“验证通过”或“真实用户效果已验证”。CI 已补跑 G1/G2，但 CI 绿灯不代表 G3 达标。

`data/audit/` 的准确率审计仍是 12-04 data-v3 快照的历史结果（其中 12 家 B 级样本已不在当前快照），在按当前数据重跑 `scripts/audit_data.py` 之前不得作为当前快照的字段准确率引用。

仓库没有声称完成30人真实任务测试、100份问卷或真实CTR；这些是方案中的待执行研究，不是自动化测试结果。

## 6. 常见问题

| 现象 | 处理 |
|---|---|
| `8000` 端口被占用 | 换端口：`python -m app.server --port 8001`，页面地址同步改。 |
| 没有 Node.js | 主应用只用 Python 标准库；只有 `scripts/check_frontend.cjs` 需要 Node，可跳过。 |
| Python 版本过低 | 需要 3.11+（已在 3.13 验证）；低版本会在类型/语法处报错。 |
| 地图瓦片空白 | 高德瓦片不可用时自动降级为相对位置示意；推荐、路线与证据不受影响。 |
| 数据哈希不一致 | 不要沿用旧指标；先确认 `git describe --tags` 与 `candidates.json` 哈希，再重跑 Golden、G1、G2。 |
| `git checkout data-v3` 后看不到本文档 | `data-v3` 是 12-04 旧快照 tag；当前复现以 main 工作区快照（`4bfbbf4e…`）为准，两者以 `candidates.json` 哈希对齐。 |
| RAG 没有索引 | 按 §4 重建；未建索引时 `/api/ask` 自动跳过语义召回，仍返回规则结果。 |
