# 夜无锡 MVP 工程契约

## 技术与边界
Python 3.11+ 标准库 HTTP + SQLite + 原生 HTML/CSS/模块化 ES Modules（零构建依赖）。根目录 `yewuxi`，后端 `app/`，前端 `web/`（含 `web/js/` 模块），数据 `data/frozen.json`（`data/demo.json` 仅测试用），测试 `tests/`，脚本 `scripts/`，文档 `docs/`。默认只监听 127.0.0.1:8000。数据契约见 `docs/SCHEMA.md`（v2.0.0）。全部商户、酒店与证据为合成数据；坐标统一 GCJ-02；底图为 Leaflet + 高德栅格瓦片，仅作位置参考，不是导航。启动 `python -m app.server`；测试 `python -m unittest discover -s tests -v`。

## API（UTF-8 JSON）
错误统一 `{ "error": { "code": "INVALID_QUERY", "message": "中文可读原因" } }`，错误参数400，未找到404。
- GET `/api/health` -> `{status:"ok",mode:"demo"}`
- GET `/api/bootstrap` -> `{mode:"demo",schema_version:"2.0.0",demo_at:"2026-11-23T22:30:00+08:00",disclaimer:string,areas:[{id,name,lng,lat}],hotels:[Hotel],shops:[Shop摘要],categories:[string],allergens:[string],policy:{...}}`；地图shops只含A/B级，B级明确仅展示。
- GET `/api/recommendations?hotel_id=H01&at=2026-11-23T22%3A30%3A00%2B08%3A00&budget=40&max_walk_minutes=15&avoid=seafood,peanut&category=馄饨&q=&limit=10` -> `{items:[Recommendation],total,excluded:{reason:count},query:{...},empty_reason:string|null,mode:"demo"}`。
  默认at=demo_at，预算40（1..1000）、步行15（1..60）。category/q可空；hotel_id默认H01；limit1..50。at必须ISO8601带时区。avoid值seafood,peanut,milk,egg；area_id可选，强制筛选片区。预算/过敏/到店营业时间/用餐可完成/验证有效为硬过滤。可去结果少于3家时额外返回 `relax:[{kind,value|walk+budget,total,label}]`，每项都是按放宽后的条件真实复算出的家数，供前端一键放宽；`unavailable` 是符合预算/步行/品类但此刻打烊或营业证据过期的 A 级店，只用于说明与评测，**不进入任何排序结果**。`candidates`/`candidates_total` 是排序结果：满足用户条件、**此刻营业**的 A+B 级店，统一按综合分降序（同分按店铺 ID 升序）；打烊与营业证据过期的店在接口层就被完全排除，只在 `not_open_total` 里给出被排除的家数。`items` 仍只含此刻可去的 A 级店，供评测与酒店卡使用。
- GET `/api/shops/S01` -> `{shop:Shop,evidence:[Evidence],relations:[Relation],mode:"demo"}`。
- GET `/api/hotels/H01?at=...&budget=...&max_walk_minutes=...` -> `{hotel:Hotel,nearby:[Recommendation最多3],disclaimer:string,mode:"demo"}`；附近按估算步行距离≤1000m。无订房链接时booking_url=null，切勿补假链接。
- GET `/api/hotel-cards` -> `{mode:"content",observed_at:string,disclaimer:string,hotels:[{id,name,area_id,area_name,address,lng,lat,price_min,price_max,price_date,booking_url,disclosure,nearby:[...],nearby_total}],routes:[{id,title,hotel_id,hotel_name,area_name,stops,total_minutes,total_walk_min,estimated_cost,share_text}]}`；按真实采集候选快照生成，B 级只展示。
- GET `/api/content-cards` -> `{version,generated_at,dataset,schema_version,count,by_type,review_policy,cards:[{id,type,title,district,body,related,sources,review_status,...}]}`；30 条内容终稿，每条带来源与审核状态，`scripts/build_content_cards.py` 可复算。
- GET `/api/routes?hotel_id=H01&at=...&budget=...&max_walk_minutes=...&avoid=...&duration=60` -> `{route:{id,title,hotel_id,stops:[{type:"hotel"|"shop",id,name,lng,lat,arrival_at,departure_at,walk_minutes,stay_minutes}],total_minutes,total_estimated_walk_m,estimated_cost,return_at,share_text,warnings:[string]}|null,empty_reason:string|null,mode:"demo"}`。时间预算duration20..120；路线含返酒店，最多两家，逐段校验到达+用餐结束与营业时间，预算为路线每人总额，不硬凑3—5点。
- GET `/api/graph?shop_id=S01` -> `{nodes:[{id,type,name}],edges:[{source,target,type,evidence_ids}],mode:"demo"}`，真实使用关系记录。
- GET `/api/corrections?shop_id=&limit=20` -> `{items:[{id,shop_id,shop_name,field,message,status:"pending",created_at}],total:number,mode:"demo"}`，只读返回已提交的待审核纠错记录（limit 1..100，按创建时间倒序）。
- POST `/api/corrections` JSON `{shop_id:"S01",field:"hours"|"price"|"address"|"other",message:"至少5字至500字"}` -> 201 `{id:string,status:"pending",message:string}`，SQLite记录，人工审核不自动改推荐。无账号/联系方式/个人数据。
- POST `/api/ask` JSON `{text:"22:30 住清名桥，人均30，步行10分钟"}` -> 200 `{answer:string,intent:{method:"rules"|"llm",tool:"recommend"|"route"|"detail",covered:number,fields:{...},notes:[string]},query:{...},result:{同 /api/recommendations 或 /api/routes},retrieval:{chunks:number,shop_ids:[string],citations:[{chunk_id,type,shop_id,evidence_id,score,text}]}|null,llm:{enabled,called,tokens_today},degraded:boolean,mode:"demo"}`。规则优先；仅当规则定不了工具且 `YEWUXI_LLM_ENABLED=1`、端点为 loopback 时才调用本地 OpenAI 兼容接口。模型只做 `search/route/detail` 三选一，`q/sort/soft` 受 enum 约束，不参与过滤/排序/证据判定；超时（默认 2.5 秒）、失败、并发排队超 0.4 秒、连续 3 次失败熔断 30 秒、超每日 token 预算或输出越界时自动降级，`result` 仍来自确定性内核。`retrieval` 是可选语义召回的命中块与引用，只用于候选召回和解释，不改变 `eligible()`、证据判定或评分。

## 返回对象
Hotel: `{id,name,area_id,address,lng,lat,price_min,price_max,price_date,booking_url:null,disclosure,is_demo:true}`。
Shop: `{id,name,area_id,address,lng,lat,category,avg_price,data_level:"A"|"B"|"C",hours_label,signature_dishes:[string],seating:boolean|null,spicy:boolean|null,allergens:[string]|null,heritage_years:number|null,is_demo:true,...}`。
Recommendation: `{shop:Shop,score:number,score_breakdown:{quality,distance,value,heritage,night,hotel},distance_m:number,estimated_walk_m:number,walk_minutes:number,arrival_at:string,service_end_at:string,closes_at:string,hotel_linked:boolean,hotel_link_evidence_ids:[string],return_to_hotel:{distance_m,estimated_walk_m,walk_minutes},reasons:[string],evidence_ids:[string],fresh_until:string}`。distance_m直线，estimated_walk_m估算，walk_minutes向上取整；评分各分量0..1，score0..100。展示营业时间不得称实时营业。酒店关联因子 `hotel` = 0.6×（是否存在已核验 `near_hotel` 关系）+ 0.4×（返酒店步行从容度 1 − 返程分钟 /（2×步行上限），下限 0），权重 0.08；`return_to_hotel` 是吃完回酒店那一段的同口径估算，非导航。
Evidence: `{id,target_id,field:"hours"|"price"|"address"|"allergens"|"quality"|"distance"|"value"|"heritage"|"night"|"other",source_type:"official"|"phone"|"platform"|"ugc",source_url:null,source_title,observed_at,expires_at,result:"supports"|"closed"|"uncertain",quote,is_demo:true}`。
Relation: `{head_id,head_type,relation:"serves"|"located_in"|"near_hotel"|"night_partner",tail_id,tail_type,evidence_ids:[string]}`。

## 必须保持的语义
A是完整度而不是历史等级。过敏字段null表示未知，有忌口时排除；显式过敏列表也只是申报信息，不保证无交叉污染。官方/电话时刻表核验只表示近期信息，不表示此刻实时营业。闭店时刻排他，到达恰好关门排除；用餐结束恰好关门允许。凌晨查前一日跨夜段；所有业务按UTC+8。证据不得来自查询未来，失效/冲突/仅UGC不进推荐。缺少字段不填零。无真实用户实验，任何测试结果只称软件测试/合成数据评测。
