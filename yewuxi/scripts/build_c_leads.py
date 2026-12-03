"""T22 C 级线索 20 家：2 家已在 candidates，18 家从高德 POI 快照补录。

C 级口径（docs/数据采集与验收.md §1）：只保留名称、位置与来源链接，
隔离在采集表 `data/c_leads.csv`，不写入 candidates、不进入地图/推荐/路线。

18 家新线索的选择口径：
- 数据源：data/raw/amap_poi.json（2026-11-30 高德 place/around 快照）；
- 排除已在 100 家候选中的店名；
- 距最近候选 >= 50 m，避免把同一点位重复计为线索；
- 有公示时段，按“打烊时间晚 → 距离近”排序，A/B 片区各 9 家；
- 人工排除连锁茶饮/咖啡，保留餐饮与夜宵属性更强的店。

来源链接统一为 https://www.amap.com/place/{poi_id}，与 A 级录入包口径一致。

用法：
    python scripts/build_c_leads.py
    python scripts/build_c_leads.py --check
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CST = timezone(timedelta(hours=8))
OBSERVED = "2026-11-30T08:40:00+08:00"
OUT = ROOT / "data" / "c_leads.csv"
FIELDS = ["lead_id", "name", "area_id", "address", "lng", "lat", "category",
          "avg_price", "hours_label", "source_title", "source_url", "observed_at",
          "status", "raw_poi_id", "note"]

# A 区 9 家、B 区 9 家；筛选时均满足“未进候选、距最近候选 >= 50 m、有公示时段”。
NEW_LEAD_POI_IDS = (
    # A 区（清名桥—南长街）
    "B0I1TG3P1A",  # 黑色传奇长沙臭豆腐
    "B0JR7HJQH3",  # 古窑餐厅(南长街店)
    "B0JA77XCXI",  # 重庆瑞君香老火锅
    "B0MD756VW5",  # 花小蟹·太湖食集·蟹黄金丝面(南长街店)
    "B0J6MYF8RJ",  # 醉巷融合餐厅苏浙菜(南长街圣塘里店)
    "B0LAU19NFM",  # 蹄开得胜烤猪蹄
    "B0J3RLZ8XB",  # 张慎裕无锡醉蟹(南下塘一店)
    "B0LAGSKFOL",  # 玖记食肆
    "B0LRL9NH3F",  # 寻味诀
    # B 区（崇安寺—南禅寺）
    "B01FE16VGC",  # 文良羊肉店(学前街老店)
    "B0HB3B7APD",  # 珠螺纪螺蛳粉(苏宁广场店)
    "B0KGZSUP5X",  # 新疆买买提烤羊肉(崇宁路店)
    "B0LRCDFE0S",  # 椒外川湘酒馆
    "B0FFIXDHSR",  # 糯雅芳粥(无锡中山路店)
    "B0KD9B1AL4",  # 李麻婆烧饼(蔓笙精品酒店店)
    "B01FE02ES4",  # 伊藤屋(中山路店)
    "B01FE0IE2V",  # 中国兰州牛肉拉面(置业新天地店)
    "B0MU3LPNHC",  # 南仙人小煮麻辣烫·咖啡·饮品(小娄巷店)
)
EXISTING_C = ("S-A132", "S-A147")


def _km(lng1, lat1, lng2, lat2):
    dx = (lng1 - lng2) * 111.32 * math.cos(math.radians((lat1 + lat2) / 2))
    dy = (lat1 - lat2) * 110.57
    return math.hypot(dx, dy)


def _category(raw):
    parts = [p for p in re.split(r"[;|]", str(raw or "餐饮")) if p]
    return parts[-1] if parts else "餐饮"


def _location(poi):
    lng, lat = (float(v) for v in str(poi["location"]).split(",")[:2])
    return lng, lat


def build():
    data = json.loads((ROOT / "data" / "candidates.json").read_text(encoding="utf-8"))
    pois = json.loads((ROOT / "data" / "raw" / "amap_poi.json").read_text(encoding="utf-8"))["pois"]
    by_id = {p["id"]: p for p in pois}
    have_names = {s["name"] for s in data["shops"]}
    evidence = {e["id"]: e for e in data["evidence"]}
    rows = []

    for shop in data["shops"]:
        if shop["id"] not in EXISTING_C:
            continue
        url = next((evidence[eid].get("source_url") for eid in shop.get("evidence_ids", [])
                    if eid in evidence and evidence[eid].get("source_url")), "")
        rows.append({
            "lead_id": shop["id"], "name": shop["name"], "area_id": shop["area_id"],
            "address": shop["address"], "lng": shop["lng"], "lat": shop["lat"],
            "category": shop["category"], "avg_price": shop["avg_price"],
            "hours_label": shop["hours_label"], "source_title": "高德地图 POI（place/around 快照）",
            "source_url": url, "observed_at": OBSERVED, "status": "待确认",
            "raw_poi_id": "", "note": "已在 candidates.json；高德标注全天关闭，仅作线索",
        })

    counters = {"A": 0, "B": 0}
    for poi_id in NEW_LEAD_POI_IDS:
        poi = by_id.get(poi_id)
        if not poi:
            raise SystemExit(f"高德 POI 不存在：{poi_id}")
        lng, lat = _location(poi)
        near = min(_km(lng, lat, s["lng"], s["lat"]) for s in data["shops"])
        if poi["name"] in have_names:
            raise SystemExit(f"线索已在候选：{poi['name']}")
        if near < 0.05:
            raise SystemExit(f"线索距最近候选仅 {near * 1000:.0f} m：{poi['name']}")
        area = poi["_area"]
        counters[area] += 1
        rows.append({
            "lead_id": f"C-{area}{counters[area]:02d}",
            "name": poi["name"], "area_id": area,
            "address": poi.get("address") or f"{poi.get('adname') or '梁溪区'}（POI 未返回门牌）",
            "lng": round(lng, 6), "lat": round(lat, 6),
            "category": _category(poi.get("type")),
            "avg_price": poi["biz_ext"].get("cost", ""),
            "hours_label": poi["biz_ext"].get("opentime2", ""),
            "source_title": "高德地图 POI（place/around 快照）",
            "source_url": f"https://www.amap.com/place/{poi_id}",
            "observed_at": OBSERVED, "status": "待确认", "raw_poi_id": poi_id,
            "note": "仅线索，未核验；不进入主推荐/地图",
        })

    if counters != {"A": 9, "B": 9}:
        raise SystemExit(f"A/B 线索数应为 9/9，实际 {counters}")
    return rows


def write(rows):
    with OUT.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"写入 {OUT}：{len(rows)} 家（现有 C {len(EXISTING_C)} + 新增 {len(NEW_LEAD_POI_IDS)}）")


def check():
    rows = list(csv.DictReader(OUT.open(encoding="utf-8-sig")))
    errors = []
    if len(rows) != 20:
        errors.append(f"行数 {len(rows)} != 20")
    if len({r["lead_id"] for r in rows}) != len(rows):
        errors.append("lead_id 有重复")
    for row in rows:
        for key in ("name", "area_id", "address", "lng", "lat", "source_url"):
            if not row.get(key, "").strip():
                errors.append(f"{row.get('lead_id', '?')}: {key} 为空")
        if not row["source_url"].startswith("https://www.amap.com/place/"):
            errors.append(f"{row['lead_id']}: source_url 不是高德点位链接")
        try:
            lng, lat = float(row["lng"]), float(row["lat"])
            if not (-180 <= lng <= 180 and -90 <= lat <= 90):
                errors.append(f"{row['lead_id']}: 坐标越界")
        except ValueError:
            errors.append(f"{row['lead_id']}: 坐标不是数值")
    if errors:
        print("FAIL")
        for error in errors:
            print(" -", error)
        return 1
    print(f"PASS：{len(rows)} 家；名称/位置/来源链接齐全")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="生成 T22 C 级线索表")
    parser.add_argument("--check", action="store_true", help="只校验已生成的 CSV")
    args = parser.parse_args(argv)
    if args.check:
        return check()
    write(build())
    return check()


if __name__ == "__main__":
    raise SystemExit(main())
