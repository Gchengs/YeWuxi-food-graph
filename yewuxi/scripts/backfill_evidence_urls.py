"""T15：给历史 evidence 补 source_url。

范围：111 条非推定、source_url 为空的证据（100 hours / 9 price / 1 address / 1 heritage）。
- 95 条 hours + 4 条 price 能匹配到高德 POI 的，补 https://www.amap.com/place/{poi_id}；
- 5 家高德无同点位的店铺（A03/A05/B02/B03/B04）用公开页覆盖；
- B02 地址证据用头条报道，A01 经营年限用新浪探店文。
推定规则 evidence（ID 以 I 结尾）不补外部 URL，保留 null。

用法：
    python scripts/backfill_evidence_urls.py
"""
from __future__ import annotations

import csv
import json
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.storage import validate_dataset  # noqa: E402
from scripts.refresh_evidence import best_match, km  # noqa: E402

CST = timezone(timedelta(hours=8))

CITY8_A03 = "https://wuxi.city8.com/cater/8c6xid79c2oob6bb97"
CITY8_A05 = "https://wuxi.city8.com/cater/8c6yne79c1lrb74272"
TOUTIAO_B02 = "http://m.toutiao.com/group/7709142894104068617/?upstream_biz=VolcEngine"
TUNIU_B02 = "https://m.tuniu.com/restaurant/1800719"
CITY8_B03 = "https://wuxi.city8.com/cater/8c6r6v79c8v1b2c0bd"
TRIP_B04 = "https://hk.trip.com/travel-guide/foods/wuxi-10-restaurant/city-11269560"
CITY8_B04 = "https://wuxi.city8.com/cater/8c6sia79c914b46428"
SINA_A01 = "https://www.sina.cn/news/detail/5285059045362199.html"

OVERRIDES = {
    ("A03", "hours"): (CITY8_A03, "城市吧·老牛窝里(南下塘店)（公开页）"),
    ("A03", "price"): (CITY8_A03, "城市吧·老牛窝里(南下塘店)（公开页）"),
    ("A05", "hours"): (CITY8_A05, "城市吧·锡味缘（公开页）"),
    ("A05", "price"): (CITY8_A05, "城市吧·锡味缘（公开页）"),
    ("B02", "hours"): (TUNIU_B02, "途牛·三凤桥(三凤酒家)（公开页）"),
    ("B02", "price"): (TUNIU_B02, "途牛·三凤桥(三凤酒家)（公开页）"),
    ("B02", "address"): (TOUTIAO_B02, "头条·无锡本地人常去的 6 家老店"),
    ("B03", "hours"): (CITY8_B03, "城市吧·熙盛源(南禅寺店)（公开页）"),
    ("B03", "price"): (CITY8_B03, "城市吧·熙盛源(南禅寺店)（公开页）"),
    ("B04", "hours"): (TRIP_B04, "Trip.com·穆桂英美食(南禅寺店)"),
    ("B04", "price"): (CITY8_B04, "城市吧·穆桂英美食(总店)（公开页）"),
    ("A01", "heritage"): (SINA_A01, "新浪·新万鑫百年老字号探店"),
}


def poi_lnglat(poi: dict):
    location = poi.get("location") or ""
    if "," not in location:
        return None
    try:
        return tuple(float(part) for part in location.split(",")[:2])
    except (TypeError, ValueError):
        return None


def main() -> int:
    path = ROOT / "data" / "candidates.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    raw = json.loads((ROOT / "data" / "raw" / "amap_poi.json").read_text(encoding="utf-8"))
    food = [poi for poi in raw["pois"] if poi.get("_kind") == "food"]
    shops = {shop["id"]: shop for shop in data["shops"]}

    matched: dict[str, str] = {}
    for shop in data["shops"]:
        poi = best_match(shop["name"], food)
        location = poi_lnglat(poi) if poi else None
        if poi and location and km(shop["lng"], shop["lat"], *location) * 1000 <= 300:
            matched[shop["id"]] = poi.get("id") or ""

    now = datetime.now(CST).replace(microsecond=0)
    updated = []
    for row in data["evidence"]:
        if row.get("source_url") or row["id"].endswith("I"):
            continue
        key = (row["target_id"], row.get("field"))
        override = OVERRIDES.get(key)
        if override:
            url, title = override
        elif row.get("field") in ("hours", "price") and matched.get(row["target_id"]):
            url = f"https://www.amap.com/place/{matched[row['target_id']]}"
            title = "高德地图 POI（place/around 快照）"
        else:
            continue
        old_title = row.get("source_title", "")
        row["source_url"] = url
        row["source_title"] = title
        updated.append({
            "证据ID": row["id"],
            "店铺ID": row["target_id"],
            "店名": shops.get(row["target_id"], {}).get("name", ""),
            "字段": row.get("field"),
            "原来源标题": old_title,
            "新来源URL": url,
            "新来源标题": title,
            "方式": "公开页覆盖" if override else "高德 POI 匹配",
        })

    errors = validate_dataset(data)
    if errors:
        for error in errors:
            print("INVALID:", error)
        return 1

    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    out = ROOT / "data" / "a_level" / "evidence_url_backfill.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=(
            "证据ID", "店铺ID", "店名", "字段", "原来源标题", "新来源URL", "新来源标题", "方式",
        ))
        writer.writeheader()
        writer.writerows(updated)

    non_inferred_null = [
        row for row in data["evidence"]
        if not row.get("source_url") and not row["id"].endswith("I")
    ]
    inferred_null = [
        row for row in data["evidence"]
        if not row.get("source_url") and row["id"].endswith("I")
    ]
    print(f"本次补 URL {len(updated)} 条；非推定空 URL {len(non_inferred_null)} 条；"
          f"推定规则空 URL {len(inferred_null)} 条")
    print(f"证据总数 {len(data['evidence'])}；有 URL "
          f"{sum(1 for row in data['evidence'] if row.get('source_url'))} 条")
    print(f"输出 {out}")
    return 0 if not non_inferred_null else 1


if __name__ == "__main__":
    raise SystemExit(main())
