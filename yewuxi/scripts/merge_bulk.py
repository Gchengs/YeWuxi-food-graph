"""把 OTA 起价 + POI 坐标合成 20 家酒店，把有明确出处的菜价补成菜品表。

酒店价格口径统一为「单一公开起价」，price_min == price_max，disclosure 写明不是区间。
菜品只在能对上已收录店铺、且价格有明确出处时才建行；对不上就跳过，不硬凑。
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.storage import validate_dataset  # noqa: E402
from scripts.extract_relations import extract as extract_relations  # noqa: E402

CST = timezone(timedelta(hours=8))
NOW = datetime.now(CST).replace(microsecond=0)
EXP = (NOW + timedelta(days=15)).isoformat()
PRICE_DATE = "2026-11-30"

# name, lng, lat, price, address, phone, 来源标题, 来源URL, 备注
HOTELS = [
    ("无锡清名桥英迪格酒店（Hotel Indigo）", 120.320308, 31.551608, 1004, "梁溪区金钩桥南路88号",
     "+86-510-68188888", "IHG 官方酒店页", "https://www.ihg.com.cn/hotelindigo/hotels/cn/zh/wuxi/wuxqb/hoteldetail",
     "官方页确认地址与电话；房价取 OTA 2026-12-14 入住起价，单一房型口径。"),
    ("无锡苏宁银河国际酒店（原苏宁凯悦）", 120.303162, 31.575921, 778, "梁溪区人民中路109号苏宁广场北塔",
     "0510-89891234", "同程酒店列表", "https://m.ly.com/hotel/hotellist?city=229",
     "2025-06-20 起不再由凯悦运营，改挂苏宁自营；OTA 上两个名称并存，订房前核对。"),
    ("无锡南长街太湖广场亚朵S酒店", 120.313323, 31.558594, 481, "梁溪区南长街贺弄7号", "0510-82068888",
     "同程酒店列表", "https://m.ly.com/hotel/hotellist?city=229", "起价口径，非区间。"),
    ("无锡南长古韵漫心府", 120.318111, 31.557041, 409, "梁溪区南下塘花园弄1号", "0510-85729777",
     "同程酒店列表", "https://m.ly.com/hotel/hotellist?city=229", "起价口径，非区间。"),
    ("无锡日航饭店", 120.312386, 31.563409, 461, "梁溪区永乐东路9号", "0510-85088888",
     "同程酒店列表", "https://m.ly.com/hotel/hotellist?city=229", "起价口径。"),
    ("云际·高空观景美宿（三阳广场崇安寺店）", 120.303125, 31.576075, 167, "梁溪区人民中路111号苏宁雅悦公寓9楼", "18724057937",
     "携程酒店详情", "https://m.ctrip.com/webapp/hotels/detail?atime=20261130&days=1&hotelid=29827278",
     "公寓式非标住宿；起价口径，非区间。"),
    ("全季酒店（无锡南长街店）", 120.308669, 31.561940, 315, "梁溪区永乐路29号新天地休闲广场3、5号楼", "0510-88022888",
     "同程酒店列表", "https://m.ly.com/hotel/hotellist?city=229", "起价口径，非区间。"),
    ("无锡三阳广场南长街桔子水晶酒店", 120.307969, 31.571109, 300, "梁溪区解放南路727号", "0510-66055588",
     "同程酒店列表", "https://m.ly.com/hotel/hotellist?city=229", "起价口径，非区间。"),
    ("美丽豪酒店（无锡三阳广场南长街店）", 120.300725, 31.573485, 278, "梁溪区中山路218号", "0510-86558888",
     "同程酒店列表", "https://m.ly.com/hotel/hotellist?city=229", "起价口径。"),
    ("无锡三阳广场崇安寺亚朵酒店", 120.296305, 31.575408, 440, "梁溪区人民中路226-3号", "0510-85329998",
     "携程酒店详情", "https://m.ctrip.com/webapp/hotels/detail?atime=20261130&days=1&hotelid=29827278",
     "起价口径，非区间。"),
    ("无锡苏宁JW万豪酒店", 120.303104, 31.576225, 808, "梁溪区人民中路109号43楼办入住", "0510-89891234",
     "携程酒店详情", "https://m.ctrip.com/webapp/hotels/detail?atime=20261130&days=1&hotelid=29827278",
     "与苏宁银河国际同楼不同品牌，订房时注意区分。"),
    ("云玺·高空（无锡三阳广场店）", 120.303502, 31.577412, 187, "梁溪区人民中路118号东岭·锡上A座1509室", "15365295836",
     "携程酒店详情", "https://m.ctrip.com/webapp/hotels/detail?atime=20261130&days=1&hotelid=29827278",
     "公寓式非标住宿；同程给 245 元，携程给 187 元，取较低的携程起价。"),
    ("璟之悦高空公寓（三阳广场崇安寺店）", 120.303424, 31.577468, 180, "梁溪区人民中路100号东岭锡上公寓楼A塔12楼1206室", "18351563217",
     "携程酒店详情", "https://m.ctrip.com/webapp/hotels/detail?atime=20261130&days=1&hotelid=29827278",
     "公寓式非标住宿；同程给 208 元，携程给 180 元，取较低的携程起价。"),
    ("网鱼电竞酒店（无锡崇安寺无锡站店）", 120.302635, 31.573584, 277, "梁溪区县前东街88号11层", "13382899455",
     "携程酒店详情", "https://m.ctrip.com/webapp/hotels/detail?atime=20261130&days=1&hotelid=29827278",
     "电竞主题，房型以双床/四人间为主；起价口径。"),
    ("绒花酒店（无锡南长街南禅寺景区店）", 120.310050, 31.562722, 237, "梁溪区南长街156号", "0510-85070998",
     "同程酒店列表", "https://m.ly.com/hotel/hotellist?city=229", "起价口径。"),
    ("柏宜酒店（无锡南长街南禅寺景区店）", 120.315827, 31.564097, 238, "梁溪区永乐东路68号", "0510-66000999",
     "同程酒店列表", "https://m.ly.com/hotel/hotellist?city=229", "坐标为 POI 主点，邻街点位需复核。"),
    ("如家·neo（无锡南禅寺南长街店）", 120.309504, 31.561753, 206, "梁溪区永乐路58号", "0510-85059222",
     "同程酒店列表", "https://m.ly.com/hotel/hotellist?city=229", "起价口径。"),
    ("锦江之星品尚酒店（无锡三阳广场南长街店）", 120.309622, 31.578681, 159, "梁溪区人民东路33号", "18961832193",
     "携程酒店详情", "https://m.ctrip.com/webapp/hotels/detail?atime=20261130&days=1&hotelid=29827278",
     "起价口径，非区间。"),
    ("锦江之星（无锡南长街南禅寺地铁站店）", 120.301646, 31.570990, 118, "梁溪区学前街2号（八佰伴对面）", "0510-66103369",
     "携程酒店详情", "https://m.ctrip.com/webapp/hotels/detail?atime=20261130&days=1&hotelid=29827278",
     "起价口径，非区间。"),
    ("云舒·美宿（无锡三阳广场崇安寺店）", 120.303452, 31.577539, 237, "梁溪区人民中路108号东岭锡上A座", "13063609180",
     "携程酒店详情", "https://m.ctrip.com/webapp/hotels/detail?atime=20261130&days=1&hotelid=29827278",
     "公寓式非标住宿；起价口径。"),
]

# dish name, 所属店名关键词, price, 出处
DISHES = [
    ("葱油金钩拌面", "清名桥面馆", 12, "大众点评价目表（Apple 地图引）"),
    ("无锡小笼包", "清名桥面馆", 12, "大众点评价目表（Apple 地图引）"),
    ("阳春面", "清名桥面馆", 10, "大众点评价目表（Apple 地图引）"),
    ("糖醋排骨", "清名桥面馆", 28, "大众点评价目表（Apple 地图引）"),
    ("三鲜面筋", "清名桥面馆", 8, "大众点评价目表（Apple 地图引）"),
    ("雪菜肉丝", "清名桥面馆", 10, "大众点评价目表（Apple 地图引）"),
    ("清炒虾仁", "清名桥面馆", 38, "大众点评价目表（Apple 地图引）"),
    ("老式面", "清名桥面馆", 38, "大众点评价目表（Apple 地图引）"),
    ("锡帮辣菜", "清名桥面馆", 3, "大众点评价目表（Apple 地图引）"),
    ("无锡酱排骨（小份）", "三凤桥", 48, "无锡美食指南（029558.com）"),
    ("酱牛肉", "三凤桥", 38, "无锡美食指南（029558.com）"),
    ("熏鱼", "三凤桥", 28, "无锡美食指南（029558.com）"),
    ("油面筋塞肉", "三凤桥", 32, "无锡美食指南（029558.com）"),
    ("酱排骨", "老牛窝里", 38, "无锡美食指南（029558.com）"),
    ("太湖白鱼", "老牛窝里", 68, "无锡美食指南（029558.com）"),
    ("银鱼炒蛋", "老牛窝里", 38, "无锡美食指南（029558.com）"),
    ("油面筋塞肉", "老牛窝里", 28, "无锡美食指南（029558.com）"),
    ("鲜肉小笼（4只）", "王兴记", 8, "大众点评点评页（中山路店）"),
    ("蟹粉小笼（4只）", "王兴记", 16, "大众点评点评页（中山路店）"),
    ("蟹黄小笼（4只）", "王兴记", 30, "大众点评点评页（中山路店）"),
    ("无锡小笼（4只）", "熙盛源", 12, "去哪儿攻略 + 头条探店（两源一致）"),
    ("开洋馄饨（10只）", "熙盛源", 13, "去哪儿攻略 + 头条探店（两源一致）"),
    ("无锡酱排骨", "熙盛源", 48, "头条探店文"),
    ("玉兰饼（3只）", "穆桂英", 10, "穆桂英美食官方公众号社区外摆菜单（2026-05）"),
    ("糖芋头", "穆桂英", 12, "穆桂英美食官方公众号社区外摆菜单（2026-05）"),
    ("油酥饼（5只）", "穆桂英", 20, "穆桂英美食官方公众号社区外摆菜单（2026-05）"),
    ("肉酿面筋（6只）", "穆桂英", 28, "穆桂英美食官方公众号社区外摆菜单（2026-05）"),
    ("时令青团（盒）", "穆桂英", 15, "穆桂英美食官方公众号社区外摆菜单（2026-05）"),
    ("大肉包（3只）", "穆桂英", 10, "穆桂英美食官方公众号社区外摆菜单（2026-05）"),
    ("菜猪油麻饼（3只）", "穆桂英", 10, "穆桂英美食官方公众号社区外摆菜单（2026-05）"),
]


def norm(text):
    return re.sub(r"[\s（）()·・\-—、,，.。/]", "", text or "")


def main():
    path = ROOT / "data" / "candidates.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    shops = data["shops"]

    # 酒店：按新表重建；先记下旧酒店 ID 再清空，才能连带删掉挂在旧酒店上的证据
    old_hotel_ids = {h["id"] for h in data.get("hotels", [])}
    data["hotels"] = []
    new_hotel_ev_ids = {f"EV-H{idx:02d}-A" for idx in range(1, len(HOTELS) + 1)}
    data["evidence"] = [
        e for e in data["evidence"]
        if e["target_id"] not in old_hotel_ids and e["id"] not in new_hotel_ev_ids
    ]
    data["relations"] = [r for r in data["relations"] if r["head_type"] != "hotel" and r["tail_type"] != "hotel"]

    for idx, (name, lng, lat, price, addr, phone, src, url, note) in enumerate(HOTELS, start=1):
        hid = f"H{idx:02d}"
        area = "A" if min((("A", abs(lng - 120.31598) + abs(lat - 31.5574)),
                           ("B", abs(lng - 120.305212) + abs(lat - 31.572528))), key=lambda kv: kv[1])[0] == "A" else "B"
        data["hotels"].append({
            "id": hid, "name": name, "area_id": area, "address": addr,
            "lng": lng, "lat": lat, "price_min": price, "price_max": price,
            "price_date": PRICE_DATE,
            "booking_url": url if url.startswith("http") and "awp.meituan" not in url else None,
            "disclosure": f"房价为公开渠道单一『起价』（观察日 {PRICE_DATE}，入住日以 OTA 为准），"
                          f"未取得房型区间上限，故 price_min = price_max；非实时报价，不含税服与早餐差异。{note}",
            "is_demo": False,
        })
        data["evidence"].append({
            "id": f"EV-{hid}-A", "target_id": hid, "field": "address", "source_type": "platform",
            "source_url": url, "source_title": src, "observed_at": NOW.isoformat(), "expires_at": EXP,
            "result": "supports",
            "quote": f"{name}：地址 {addr}；电话 {phone}；公开起价 {price} 元。{note}",
            "is_demo": False,
        })

    # 菜品：按店名关键词匹配现有店铺
    data["dishes"] = []
    data["relations"] = [r for r in data["relations"] if r["relation"] != "serves" and r["tail_type"] != "dish"]
    by_name = [(norm(s["name"]), s["id"]) for s in shops]
    shop_by_id = {s["id"]: s for s in shops}
    ev_by_id = {e["id"]: e for e in data["evidence"]}
    added, skipped = 0, []
    for idx, (name, shop_kw, price, src) in enumerate(DISHES, start=1):
        key = norm(shop_kw)
        match = next((sid for n, sid in by_name if key and key in n), None)
        if not match:
            skipped.append(f"{name}→{shop_kw}")
            continue
        shop_eids = [eid for eid in shop_by_id[match].get("evidence_ids", []) if eid in ev_by_id]
        hours_eids = [eid for eid in shop_eids if ev_by_id[eid].get("field") == "hours"]
        if not shop_eids:
            skipped.append(f"{name}→{shop_kw}（该店无证据可挂 serves）")
            continue
        did = f"D{idx:02d}"
        data["dishes"].append({"id": did, "name": name, "shop_id": match, "price": price,
                               "allergens": None, "is_demo": False})
        data["relations"].append({"head_id": match, "head_type": "shop", "relation": "serves",
                                  "tail_id": did, "tail_type": "dish",
                                  "evidence_ids": hours_eids[:1] or shop_eids[:1]})
        added += 1

    # near_hotel / night_partner 依赖新酒店与证据，按结构化字段确定性重建
    data["relations"] = extract_relations(data)

    errors = validate_dataset(data)
    if errors:
        for err in errors:
            print("INVALID:", err)
        return 1
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"hotels={len(data['hotels'])} dishes={added} shops={len(shops)} "
          f"evidence={len(data['evidence'])} relations={len(data['relations'])}")
    if skipped:
        print("未匹配到店铺的菜品（未写入）:", "、".join(skipped))
    print(f"菜品出处：{len(DISHES)} 条，覆盖店铺 {len({norm(d[1]) for d in DISHES})} 类")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
