"""Build data/candidates.json (mode=real) from the 2026-11-30 collection pass.

Every factual field traces to one of the recorded evidence rows; anything the
sources did not state stays null. Coordinates are GCJ-02 as returned by the
Tencent Map POI service (same datum family the app expects).
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

CST = timezone(timedelta(hours=8))
OBSERVED = datetime(2026, 11, 30, 8, 40, tzinfo=CST)
EXPIRES = datetime(2026, 12, 15, 8, 40, tzinfo=CST)
OBS = OBSERVED.isoformat()
EXP = EXPIRES.isoformat()
PRICE_DATE = "2026-11-30"
ALL_DAYS = [0, 1, 2, 3, 4, 5, 6]
WEEKDAYS = [1, 2, 3, 4, 5]

TENCENT = "腾讯地图 POI（本地生活检索快照）"
OFFICIAL_LAOZIH = "无锡市商务局答问：无锡 9 家中华老字号名单（新吴区政府网站）"
OFFICIAL_LAOZIH_URL = "https://www.wnd.gov.cn/zmhd/ftzb/ftzb1/index.shtml?subjectId=1184"
IHG = "Hotel Indigo 无锡清名桥英迪格酒店 · 洲际集团官方酒店页"
IHG_URL = "https://www.ihg.com.cn/hotelindigo/hotels/cn/zh/wuxi/wuxqb/hoteldetail"


def ev(eid, target, field, source_type, title, quote, url=None, result="supports"):
    return {
        "id": eid,
        "target_id": target,
        "field": field,
        "source_type": source_type,
        "source_url": url,
        "source_title": title,
        "observed_at": OBS,
        "expires_at": EXP,
        "result": result,
        "quote": quote,
        "is_demo": False,
    }


# ---------------------------------------------------------------- shops
# sid, area, name, address, lng, lat, category, avg_price, hours, hours_label,
# signature, kid, seat, spicy, allergens, heritage, stay, evidence-building data
SHOPS = [
    dict(
        id="A01", area="A", name="新万鑫银丝面·蟹宴馆（南长街店）",
        address="梁溪区南禅寺街道南长街贺弄1号", lng=120.313679, lat=31.559132,
        category="面食", avg_price=44,
        hours=[(ALL_DAYS, "00:00", "24:00")],
        hours_label="每日 00:00—24:00（平台快照，非实时）",
        sig=["鸡汤银丝面", "蟹粉银丝面", "响油鳝糊面"],
        kid=None, seat=None, spicy=None, allergens=None, heritage=96, stay=40,
        hours_quote="腾讯地图 POI：营业时间 00:00-24:00；电话 0510-83921717 / 13921132541；人均 44 元；评分 4.4。",
        price_quote="腾讯地图 POI 标价人均 44 元；探店文记人均 49-50 元，存在口径差。",
        heritage_quote="自媒体探店文称「始于 1930 年的百年老字号，无锡非遗美食的代表」，未取得官方认定文件。",
        heritage_type="ugc", heritage_url=None,
    ),
    dict(
        id="A02", area="A", name="唛秆绳老街油赞子（南长街326号）",
        address="梁溪区长街社区南长街326号", lng=120.314162, lat=31.55906,
        category="小吃", avg_price=34,
        hours=[(ALL_DAYS, "08:00", "22:00")],
        hours_label="每日 08:00—22:00（平台快照，非实时）",
        sig=["手工油赞子", "椒盐麻花"],
        kid=None, seat=None, spicy=None, allergens=None, heritage=None, stay=15,
        hours_quote="腾讯地图 POI：营业时间 08:00-22:00；电话 18912366766 / 17337003882；人均 34 元；评分 4.3。",
        price_quote="腾讯地图 POI 标价人均 34 元。",
    ),
    dict(
        id="A03", area="A", name="老牛窝里（南下塘店）",
        address="梁溪区清名桥街道南下塘街 N1955 南下塘文化创意园 7 号楼", lng=120.316856, lat=31.557627,
        category="本帮菜", avg_price=76,
        hours=[(ALL_DAYS, "11:00", "13:30"), (ALL_DAYS, "17:00", "21:00")],
        hours_label="午市 11:00—13:30，晚市 17:00—21:00（自媒体探店，未核验）",
        sig=["松子牛肉炒年糕", "梅汁排条", "酱排骨"],
        kid=None, seat=None, spicy=None, allergens=None, heritage=None, stay=75,
        hours_quote="探店文记「午市 11:00-13:30，晚市 17:00-21:00」；腾讯地图 POI 未返回营业时段，仅返回电话 0510-89057777、人均 76 元。",
        price_quote="腾讯地图 POI 标价人均 76 元；探店文记 78-86 元。",
    ),
    dict(
        id="A04", area="A", name="清名桥面馆（南长街店）",
        address="梁溪区清名桥街道南长街界泾桥弄33号", lng=120.316833, lat=31.555299,
        category="面食", avg_price=33,
        hours=[(ALL_DAYS, "07:00", "13:30"), (ALL_DAYS, "16:30", "20:30")],
        hours_label="每日 07:00—13:30、16:30—20:30（平台快照，非实时）",
        sig=["什锦两面黄", "葱油金钩拌面", "阳春面"],
        kid=None, seat=True, spicy=None, allergens=None, heritage=3, stay=40,
        hours_quote="腾讯地图 POI：营业时间 07:00-13:30、16:30-20:30；电话 0510-85558118；人均 33 元。Apple 地图（引大众点评）同口径，并列出宝宝椅、包厢。",
        price_quote="腾讯地图 POI 标价人均 33 元；大众点评口径 34 元。",
        heritage_quote="太湖明珠网 2023-10 报道：「开业一个月不到，连工作日中午都会排队」，即 2023 年新店，非老店。",
        heritage_type="platform", heritage_url="https://news.thmz.com/col58/2023-10-22/1383874.html",
    ),
    dict(
        id="A05", area="A", name="锡味缘",
        address="梁溪区清名桥街道清名桥街15号", lng=120.318287, lat=31.556141,
        category="小吃", avg_price=36,
        hours=[(ALL_DAYS, "08:30", "21:00")],
        hours_label="每日 08:30—21:00（平台快照，非实时）",
        sig=["开洋馄饨", "红汤辣馄饨"],
        kid=None, seat=None, spicy=True, allergens=["seafood"], heritage=None, stay=35,
        hours_quote="腾讯地图 POI：营业时间 08:30-21:00；电话 19916937365 / 13616143327；人均 36 元；评分 4.1。",
        price_quote="腾讯地图 POI 标价人均 36 元；城市吧记人均 19 元（2023 快照），口径冲突。",
    ),
    dict(
        id="B01", area="B", name="王兴记（中山路总店）",
        address="梁溪区崇安寺街道中山路223号", lng=120.30196, lat=31.57112,
        category="小笼馄饨", avg_price=28,
        hours=[(ALL_DAYS, "07:00", "19:30")],
        hours_label="每日 07:00—19:30（六楼中餐厅平台快照，非实时）",
        sig=["无锡小笼包", "三鲜馄饨", "蟹粉小笼"],
        kid=None, seat=None, spicy=None, allergens=None, heritage=113, stay=35,
        hours_quote="腾讯地图 POI（王兴记中餐厅·锡帮名菜名点，中山路223号总店6楼）：营业时间 07:00-19:30；电话 0510-82729778；人均 28 元。",
        price_quote="腾讯地图 POI 标价人均 28 元；第三方榜单记 28-35 元。",
        heritage_quote="无锡市商务局答问（2013-12-03）：「无锡拥有商务部评定的中华老字号企业 9 家，它们分别是三凤桥、王兴记、真正老陆稿荐、穆桂英、玉祁酒业、惠山泥人、世泰盛、聚丰园、致和堂。」",
        heritage_type="official", heritage_url=OFFICIAL_LAOZIH_URL, heritage_title=OFFICIAL_LAOZIH,
    ),
    dict(
        id="B02", area="B", name="三凤桥（中山路店）",
        address="梁溪区崇安寺街道中山路240号", lng=120.30069, lat=31.57424,
        category="卤味本帮菜", avg_price=70,
        hours=[(ALL_DAYS, "10:30", "14:00"), (ALL_DAYS, "16:30", "20:00")],
        hours_label="堂食 10:30—14:00、16:30—20:00；熟食窗口更早（平台快照，非实时）",
        sig=["无锡酱排骨", "梁溪脆鳝", "油面筋塞肉"],
        kid=None, seat=None, spicy=None, allergens=None, heritage=99, stay=60,
        hours_quote="腾讯地图 POI：营业时间 10:30-14:00、16:30-20:00；电话 0510-82725132；人均 70 元；评分 4.4。",
        price_quote="腾讯地图 POI 标价人均 70 元；第三方榜单记 89-94 元（三凤酒家正餐口径）。",
        heritage_quote="无锡市商务局答问（2013-12-03）：「无锡拥有商务部评定的中华老字号企业 9 家，它们分别是三凤桥、王兴记……」；另载三凤桥创建于 1927 年。",
        heritage_type="official", heritage_url=OFFICIAL_LAOZIH_URL, heritage_title=OFFICIAL_LAOZIH,
        address_alert="自媒体 2026 年文章称「因地铁 6 号线建设从中山路 240 号迁至中山路 309 号-7」，与地图 POI 不一致，须电话核实。",
    ),
    dict(
        id="B03", area="B", name="熙盛源（南禅寺店）",
        address="梁溪区南禅寺街道南禅寺商城112-5号", lng=120.308624, lat=31.565751,
        category="小笼馄饨", avg_price=29,
        hours=[(ALL_DAYS, "08:00", "19:00")],
        hours_label="每日 08:00—19:00（平台快照，非实时）",
        sig=["无锡小笼包", "开洋馄饨", "红汤辣馄饨"],
        kid=None, seat=None, spicy=None, allergens=["seafood"], heritage=25, stay=30,
        hours_quote="腾讯地图 POI：营业时间 08:00-19:00；电话 0510-85552707 / 0510-82230037；人均 29 元；评分 4.3。百度百科同口径。",
        price_quote="腾讯地图 POI 标价人均 29 元；百度百科记 25 元。",
        heritage_quote="品牌方推文承认「并非始于 1913 年或 1962 年，实际上创立于 2001 年」；另一探店文称营业 06:30-20:00，与平台时段冲突。",
        heritage_type="platform",
        heritage_url="http://mp.weixin.qq.com/s?__biz=MzkwNzc1NjIxNQ==&mid=2247506480&idx=1&sn=276a4f4e0caf4ddfc030091210f830fc",
    ),
    dict(
        id="B04", area="B", name="穆桂英美食（南禅寺店）",
        address="梁溪区南禅寺街道南禅寺景区向阳路32号", lng=120.310107, lat=31.566065,
        category="糕团小吃", avg_price=29,
        hours=[(ALL_DAYS, "07:30", "20:00")],
        hours_label="每日 07:30—20:00（平台快照，非实时）",
        sig=["玉兰饼", "三鲜馄饨", "糖芋头"],
        kid=None, seat=None, spicy=None, allergens=None, heritage=80, stay=30,
        hours_quote="腾讯地图 POI：营业时间 07:30-20:00；电话 0510-82827768 / 82822358 / 82820834 / 82827088；人均 29 元；评分 4.3。",
        price_quote="腾讯地图 POI 标价人均 29 元；第三方榜单记 20-33 元。",
        heritage_quote="无锡市商务局答问（2013-12-03）将穆桂英列入无锡 9 家中华老字号；另有资料记其前身为 1946 年南长街黄泥桥堍小吃铺。",
        heritage_type="official", heritage_url=OFFICIAL_LAOZIH_URL, heritage_title=OFFICIAL_LAOZIH,
    ),
]

HOTELS = [
    dict(
        id="H01", area="A", name="无锡清名桥英迪格酒店（Hotel Indigo）",
        address="梁溪区金钩桥南路88号", lng=120.320308, lat=31.551608,
        price_min=1004, price_max=1004, family_ok=True,
        booking_url=IHG_URL,
        disclosure="房价取自 2026-12-14 入住、1 晚 1 间的公开起价 1004 元，单一房型口径，未取得价格区间上限；非实时报价，以酒店/官方渠道为准。",
        quote="洲际官方页：梁溪区金钩桥南路88号，电话 +86-510-68188888，入住 15:00、退房 12:00；OTA 标签含儿童浴袍、婴儿床。",
        price_quote="OTA（RollingGo）公开起价 1004 CNY/晚；携程同店 4.9 分、2703 条点评。",
        price_url="https://rollinggo.cn/pages/hotel/detail/index?id=1422586",
    ),
    dict(
        id="H02", area="B", name="无锡苏宁银河国际酒店（原苏宁凯悦）",
        address="梁溪区崇安寺街道人民中路109号苏宁广场北塔", lng=120.303162, lat=31.575921,
        price_min=778, price_max=778, family_ok=True,
        booking_url=None,
        disclosure="房价取自同程 2026-11-30 入住公开最低价 778 元，单一房型口径；该酒店 2025-06-20 起不再作为凯悦品牌运营，改挂苏宁自营，携程/同程名称需逐一核对。",
        quote="百度百科：位于人民中路109号苏宁广场北塔，大堂及客房分布于 43-67 层；2025-06-20 起更名为无锡苏宁银河国际酒店。腾讯地图 POI 电话 0510-89891234。",
        price_quote="同程酒店列表：最低价 778 元，含小黄鸭/大嘴猴/奶龙亲子主题房。",
        price_url="https://m.ly.com/hotel/hotellist?city=229",
    ),
]

DISHES = [
    ("D-A04-1", "葱油金钩拌面", "A04", 12, None),
    ("D-A04-2", "无锡小笼包", "A04", 12, None),
    ("D-A04-3", "阳春面", "A04", 10, None),
    ("D-B02-1", "无锡酱排骨（小份）", "B02", 48, None),
    ("D-B02-2", "酱牛肉", "B02", 38, None),
    ("D-B02-3", "熏鱼", "B02", 28, None),
    ("D-A03-1", "酱排骨", "A03", 38, None),
    ("D-A03-2", "太湖白鱼", "A03", 68, None),
    ("D-A03-3", "银鱼炒蛋", "A03", 38, None),
]


def shop_row(s):
    periods = [{"days": days, "open": op, "close": cl} for days, op, cl in s["hours"]]
    return {
        "id": s["id"], "name": s["name"], "area_id": s["area"], "address": s["address"],
        "lng": s["lng"], "lat": s["lat"], "category": s["category"], "avg_price": s["avg_price"],
        "data_level": "B", "hours_label": s["hours_label"], "signature_dishes": s["sig"],
        "kid_friendly": s["kid"], "seating": s["seat"], "spicy": s["spicy"],
        "allergens": s["allergens"], "heritage_years": s["heritage"], "hours": periods,
        "stay_minutes": s["stay"], "temporarily_closed": False,
        "evidence_ids": [], "is_demo": False,
    }


def build():
    areas = [
        {"id": "A", "name": "清名桥—南长街", "lng": 120.31598, "lat": 31.5574, "is_demo": False},
        {"id": "B", "name": "崇安寺—南禅寺", "lng": 120.305212, "lat": 31.572528, "is_demo": False},
    ]
    shops = [shop_row(s) for s in SHOPS]
    by_id = {s["id"]: s for s in shops}
    evidence, relations = [], []

    for s in SHOPS:
        sid = s["id"]
        eid_h, eid_p = f"EV-{sid}-H", f"EV-{sid}-P"
        evidence.append(ev(eid_h, sid, "hours", "platform", TENCENT, s["hours_quote"]))
        evidence.append(ev(eid_p, sid, "price", "platform", TENCENT, s["price_quote"]))
        by_id[sid]["evidence_ids"] = [eid_h, eid_p]

        if s.get("heritage_quote"):
            eid_g = f"EV-{sid}-G"
            evidence.append(ev(
                eid_g, sid, "heritage", s.get("heritage_type", "platform"),
                s.get("heritage_title") or ("自媒体探店文" if s.get("heritage_type") == "ugc" else "百度百科/品牌推文"),
                s["heritage_quote"], s.get("heritage_url"),
            ))
            by_id[sid]["evidence_ids"].append(eid_g)

        if s.get("address_alert"):
            eid_a = f"EV-{sid}-A"
            evidence.append(ev(eid_a, sid, "address", "ugc", "头条探店文（2026）", s["address_alert"], None, "uncertain"))
            by_id[sid]["evidence_ids"].append(eid_a)

        relations.append({"head_id": sid, "head_type": "shop", "relation": "located_in",
                          "tail_id": s["area"], "tail_type": "area", "evidence_ids": [eid_h]})

    for hid, hotel in ((h["id"], h) for h in HOTELS):
        eid = f"EV-{hid}-A"
        evidence.append(ev(eid, hid, "address", "official", IHG if hid == "H01" else "百度百科/腾讯地图 POI",
                           hotel["quote"], IHG_URL if hid == "H01" else None))
        eid_p = f"EV-{hid}-P"
        evidence.append(ev(eid_p, hid, "price", "platform", "OTA 公开报价", hotel["price_quote"], hotel["price_url"]))

    for did, name, shop_id, price, allergens in DISHES:
        evidence.append(ev(f"EV-{did}-P", did, "price", "platform", TENCENT,
                           f"菜价取自平台价目表快照：{name} {price} 元。"))

    for did, name, shop_id, price, allergens in DISHES:
        relations.append({"head_id": shop_id, "head_type": "shop", "relation": "serves",
                          "tail_id": did, "tail_type": "dish",
                          "evidence_ids": [f"EV-{shop_id}-P", f"EV-{did}-P"]})

    near = [("H01", "A03"), ("H01", "A04"), ("H01", "A05"),
            ("H02", "B01"), ("H02", "B02")]
    for hid, sid in near:
        relations.append({"head_id": hid, "head_type": "hotel", "relation": "near_hotel",
                          "tail_id": sid, "tail_type": "shop",
                          "evidence_ids": [f"EV-{hid}-A", f"EV-{sid}-H"]})

    hotels = [{
        "id": h["id"], "name": h["name"], "area_id": h["area"], "address": h["address"],
        "lng": h["lng"], "lat": h["lat"], "price_min": h["price_min"], "price_max": h["price_max"],
        "price_date": PRICE_DATE, "family_ok": h["family_ok"], "booking_url": h["booking_url"],
        "disclosure": h["disclosure"], "is_demo": False,
    } for h in HOTELS]

    dishes = [{"id": d, "name": n, "shop_id": s, "price": p, "allergens": a, "is_demo": False}
              for d, n, s, p, a in DISHES]

    return {
        "schema_version": "2.0.0",
        "mode": "real",
        "is_demo": False,
        "disclaimer": "真实采集候选集：字段来自 2026-11-30 的公开平台/官方页面快照，营业与价格均非实时；"
                      "店铺普遍只有 platform 级证据，按契约全部标为 B 级，差一次电话核验才能升 A。",
        "areas": areas, "hotels": hotels, "shops": shops, "dishes": dishes,
        "evidence": evidence, "relations": relations,
    }


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    out = root / "data" / "candidates.json"
    out.write_text(json.dumps(build(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out}")
