# data/audit — T33 数据审计产物

审计日期：2026-12-03；对象 `data/candidates.json`（schema 2.0.0，sha256 `b3ec39f5c9bd…`）。

## 文件

| 文件 | 内容 |
|---|---|
| `sample.csv` | 47 家样本：A 级 34 家全查；B 级 64 家按种子 20261203 抽 13 家（20.3%） |
| `audit_results.csv` | 逐店四项明细：本店值、高德值、判定、差异说明、坐标距离 |
| `amap_raw.json` | 匹配到的高德 POI 原始字段（名称/地址/坐标/电话/类型/营业/人均） |
| `amap_cache.json` | 高德查询缓存，供 `--no-network` 复跑 |
| `summary.json` | 四项准确率、样本量、数据哈希、A/B 分层统计 |

## 口径

- **地址**：标准化去区/街道前缀后比对文本；门牌 + 路名同时一致记“部分一致”；坐标距离只作辅助。
- **营业**：高德 `biz_ext.open_time` 与 `candidates.hours` 时段集合比对；边界差 ≤30 分钟或存在一对匹配记“部分一致”。
- **招牌**：招牌菜名出现在本店证据 `quote/source_title` 记一致；否则“不可核验”，不计入准确率分母。
- **人均**：高德 `biz_ext.cost` 与 `avg_price` 差 ≤ max(10 元, 20%) 记一致。

## 复跑

```powershell
cd yewuxi
python scripts/audit_data.py --refresh   # 重新请求高德
python scripts/audit_data.py --no-network  # 只用缓存
python scripts/audit_sensitivity.py      # A01 修正对 Golden Query 的影响
```

审计报告见 `docs/T33-数据审计-2026-12-03.md`；Golden Query 归因见 `docs/T34-GoldenQuery全量评测与失败归因-2026-12-03.md`。
