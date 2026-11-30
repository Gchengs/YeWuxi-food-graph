# 夜无锡·食味图谱 MVP

> 一个可审计、可解释、可降级的夜食关系图谱演示。当前仓库中的店铺、酒店、证据与坐标都是虚构演示数据，不代表真实商户，也不构成营业、价格、导航或预订承诺。

## 1. 快速启动

要求 Python 3.11+（已在 Python 3.13 验证），无需安装第三方包：

```powershell
cd yewuxi   # 在仓库根目录执行
python scripts/validate_data.py data/frozen.json
python -m unittest discover -s tests -v
node scripts/check_frontend.cjs
python -m app.server --port 8000
```

打开 `http://127.0.0.1:8000/`。停止服务：`Ctrl+C`。本地 SQLite 文件默认生成在 `data/scope.sqlite3`，已加入 `.gitignore`，删除后会从 `data/frozen.json` 重新初始化。只绑定回环地址，未设计为生产公网服务。

## 2. 交付结构

- `app/schema.py`：冻结的 6 张业务表、版本号与全部枚举常量。
- `app/storage.py`：JSON 数据契约校验、SQLite schema、原子种子、纠错待审记录。
- `app/domain.py`：北京时间解析、跨午夜营业、证据 TTL/冲突规则、硬过滤、可解释排序、酒店往返路线。
- `app/geo.py`：WGS84↔GCJ-02 转换、球面直线距离、按出行方式估时、评分加权热力重心。纯函数，供「地图选点 + 半径排名」复用；当前 `hotel_id` 主流程不调用它，行为不变。
- `app/server.py`：标准库 HTTP API、同源/Host 校验、CSP、静态资源。
- `web/`：原生响应式 H5，主地图为本地 vendor Leaflet + 高德栅格瓦片（GCJ-02），瓦片不可用时降级为相对位置示意；推荐/酒店/路线/证据/纠错三个主页面。
- `data/frozen.json`：冻结范围 2 片区（清名桥—南长街、崇安寺—南禅寺）、2 酒店、40 个合成店铺、40 道菜、40 条证据、80 条关系记录；坐标为 GCJ-02，与高德底图一致。
- `data/demo.json`：保留的 5 片区 / 22 店旧版演示种子，仅供单元测试与对照。
- `tests/`：数据契约、SQLite原子性、推荐边界、HTTP契约、坐标转换与 top10 冻结快照共87项自动化测试。
- `docs/SCHEMA.md`：6 张业务表、全部枚举与变更政策的冻结文档（v1.0.0）。
- `docs/CONTRACT.md`：前后端接口冻结契约。
- `docs/方案修订与分组.md`、`docs/数据采集与验收.md`：方案审查、分组、数据生产门禁。
- `docs/待实现-选点半径排名.md`：地图选点 / 6 km 半径排名 / 20 km 热力重心圆的规格与代价评估，**未实现**，动工前需确认。
- `docs/reference/`：外部提交的留档（`旅途图谱原型-留档-2026-11-30.md`、`v2-content-delivery/`），只记录取舍与可复用部分，不含可执行代码。
- `tools/survey/`：独立问卷调研系统（端口 3000，纯标准库），用于 §5 的用户研究前置条件；与主应用两个进程，互不引用。
- `.github/workflows/ci.yml`：push / PR 跑数据契约、单元测试与前端契约三条门禁。
- `docs/贡献审阅-2026-11-30.md`：本轮对全部外部提交的审阅结论与改动说明。

## 3. 关键产品语义

1. A/B/C 是数据完整度，不是“老店认证”。A级是可进入推荐的完整度门槛，B级仅展示，C级不进入地图主展示。
2. 推荐先做硬过滤：A级、价格已知且不超预算、距离/步行时间、亲子/忌口字段明确、临时关闭、到店与用餐结束时段可营业、有效官方/电话证据。没有数据不会补成“0”。
3. 证据有效期取 `min(expires_at, observed_at + 30天)`；查询时刻已出现的 fresh `closed/uncertain` 证据直接否决；用餐结束必须仍被正向证据覆盖。跨午夜按北京时间和开门当天计算。
4. 距离字段分成直线距离与步行估算：演示用直线×1.3、70米/分钟向上取整，明确“非导航”。路线包含回酒店、预计用餐时长与全程预算，不硬凑3—5个点。
5. 排序版本固定为 `quality .40 / distance .10 / value .22 / heritage .18 / night .10`（`app/domain.py` 的 `POLICY['weights']` 为唯一事实来源，本行与文档不一致时以代码为准），不是用户口碑实验结论；合作/商业位未实现。
6. 过敏列表为商户申报，不代表无交叉污染；`null` 是未知，有忌口时直接排除。

## 4. API 示例

```powershell
curl http://127.0.0.1:8000/api/health
curl "http://127.0.0.1:8000/api/recommendations?hotel_id=H01&at=2026-11-23T22%3A30%3A00%2B08%3A00&budget=40&max_walk_minutes=15&family=false&limit=10"
curl "http://127.0.0.1:8000/api/routes?hotel_id=H01&at=2026-11-23T22%3A30%3A00%2B08%3A00&budget=40&duration=60"
```

纠错提交：

```powershell
curl -X POST http://127.0.0.1:8000/api/corrections `
  -H "Content-Type: application/json" `
  -d '{"shop_id":"S01","field":"hours","message":"演示营业时间需要人工复核"}'
```

## 5. 从演示到真实数据的门禁

当前数据仅用于软件功能、边界与接口演示。替换 `data/frozen.json` 前必须：逐字段保存来源和采集日期；至少一次官方页面/电话核验；对跨午夜和节假日单独记录；独立复核10%；图片/文本授权；把真实来源 URL 和披露文案写入生产数据卡；移除 `is_demo` 后先运行 schema 校验、Golden Query 人工标签评测、数据审计与用户研究，才能把页面定位从“演示”改成“试点”。

仓库没有声称完成30人真实任务测试、100份问卷或真实CTR；这些是方案中的待执行研究，不是自动化测试结果。
