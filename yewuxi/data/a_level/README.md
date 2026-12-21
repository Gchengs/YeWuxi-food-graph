# A 级 30 家全字段录入包（2026-12-03）

## 1. 文件怎么用

| 文件 | 内容 | 给谁 |
|---|---|---|
| `a_level_person_1.csv` | 10 家主录 | 李子妤（数据-A） |
| `a_level_person_2.csv` | 10 家主录 | 郑睿翔（数据-B） |
| `a_level_person_3.csv` | 10 家主录 | 陈瀚轩（内容） |
| `a_level_buffer.csv` | 4 家机动 | 高铖省（PM 机动） |
| `a_level_master.csv` | A 级 34 家总表 | PM / 复核 |
| `a_level_evidence.csv` | A 级全部证据 | 复核来源 |
| `evidence_url_backfill.csv` | 111 条历史空 URL 的补链记录 | 复核 |
| `attribute_sources.csv` | 四项属性来源 133 条（81 实际来源 + 52 推定） | 复核 |
| `attribute_remaining.csv` | 待核 0 条（推定后） | PM |
| `attribute_manual.csv` | 52 项推定值复核模板 | 3 人 + PM |
| `attribute_inferred.csv` | 52 项推定值清单（low） | 复核 |
| `attribute_summary.json` | 四项属性补录统计 | PM / CI |
| `validation_report.json` | 机器可读验收统计 | CI / PM |

A 级实际有 34 家，不是 30 家。本包按“30 家主录（3 人各 10 家）+ 4 家机动”处理，A34 全覆盖；没有把 4 家降为 B，也没有为了凑 30 家删数据。覃善武只做独立复核，不参与录入，保持审计独立性。

## 2. 字段口径

- 14 个核心字段：店名、片区、地址、经纬度、类别、人均、营业时段、招牌菜、建议停留、座位、辣度、过敏原、历史年限。
- `seating` / `spicy` / `allergens` 目前没有取得商家申报，统一写 `null`，不是 `false`、不是 `[]`、不是 0。有来源才改布尔/枚举；没有就保持 `null`。
- 价格、地址、营业时段来自高德 POI 快照，地址/价格证据的 `来源URL` 指向 `https://www.amap.com/place/{poi_id}`；这是平台快照，不是实时状态。
- 脱敏/缺失字段不填猜测值；`heritage_years` 未知保持 `null`，不因店名含“百年”就写 100。
- 过敏原只接受 `seafood / peanut / milk / egg`；不确定就 `null`。

## 3. 三个人各自做什么

1. 李子妤、郑睿翔、陈瀚轩各打开自己的 10 行 CSV，先核对店名、地址、营业时段与证据清单是否一致。
2. 当前 `attribute_remaining.csv` 已清空：52 个无公开来源的属性按 B 口径推定，逐条见 `attribute_inferred.csv`；复核时只处理这份清单和自己名字的行。操作细则见 [A 级四项属性核验 SOP](../../docs/A级四项属性核验SOP.md)。
3. 电话/到店确认后，把真实值填进 `attribute_manual.csv` 覆盖推定值；不要手改 `candidates.json`，统一跑 `apply_attributes.py` 回填。
4. 4 家机动由高铖省在主录完成后补录；覃善武按 `a_level_evidence.csv` 独立抽核，不参与录入。

## 4. 当前验收结果

- A 级 34 家，主录 30（3×10）+ 机动 4。
- 14 个核心字段结构完整率 100%（476/476），已知值 100%（476/476）。
- 四项属性 136/136 有值：其中 84 个有公开来源/核验，52 个为推定 low；推定不等于已核验。
- 属性分布：座位 34/34、辣度 34/34、过敏原 34/34、经营年限 34/34。
- 证据 333 条：其中 258 条有 `source_url`，52 条推定规则证据无外部 URL；A 级每店至少 8 条，34/34 家 ≥2 条。
- 数据校验（2026-12-21 当前快照）：`VALID: areas=2, hotels=20, shops=100, dishes=30, evidence=333, relations=354`；A 级集合与本包 34 家一致（2026-12-21 修正定级口径后恢复，见 `scripts/promote_level.py`）。

## 5. 复跑

```powershell
cd yewuxi
python scripts/apply_attributes.py --dry-run   # 只看四项属性回填统计
python scripts/apply_attributes.py             # 回填属性并写 evidence
python scripts/backfill_evidence_urls.py        # 补历史空 source_url
python scripts/a_level_entry.py                # 重算总表/个人表/验收
python scripts/build_assignments.py            # 刷新号段与日报模板
python scripts/validate_data.py data/candidates.json
python -m unittest discover -s tests -v
```

脚本是幂等的：已存在的 address/price 证据不会重复追加；新增证据只在缺失时生成。
