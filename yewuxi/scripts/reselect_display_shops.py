"""按高德 POI 的实际空间密度分层重选「仅展示」店铺，修正补数脚本的最近优先偏差。

背景：scripts/build_from_amap.py 用 `pool.sort(key=(-len(hours), -len(tel), dist, -rating))`
补齐 100 家，`dist` 是到片区中心的距离，于是 65/67 家 A 区店铺落在清名桥运河边 300 米内，
地图看起来像「所有店都在河边」。高德原始池（data/raw/amap_poi.json，270 家有标价餐饮）
本身在 0–400 米各环带分布均匀，问题出在抽样顺序，不在坐标。

本脚本：
1. 保留全部 A 级店铺（34 家，含已核验属性与证据）、已签字的逻辑合并记录与 C 级记录；
2. 删除其余 B 级「仅展示」店铺及其证据/关系；
3. 从原始池按「片区 × 100 米环带」按池内实际数量比例分配名额，环带内按
   （有营业时段 → 有电话 → 评分）排序取前 N；
4. 为新店生成 hours 证据与 located_in 关系；near_hotel / night_partner 交给
   scripts/extract_relations.py 重建。

用法：
    python scripts/reselect_display_shops.py --dry-run
    python scripts/reselect_display_shops.py --target 100
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.storage import validate_dataset  # noqa: E402
from scripts.build_from_amap import norm, parse_hours  # noqa: E402

CST = timezone(timedelta(hours=8))
AREAS = {"A": (120.31598, 31.5574), "B": (120.305212, 31.572528)}
BAND_M = 100
MAX_DIST_KM = 1.6
MIN_GAP_M = 30
# 已签字的逻辑合并记录与 C 级记录不参与重选，避免破坏 dedupe / 审计留痕。
KEEP_EXTRA = {"S-A162", "S-A132", "S-A147"}


def km(lng1, lat1, lng2, lat2):
    dx = (lng1 - lng2) * 111.32 * math.cos(math.radians((lat1 + lat2) / 2))
    dy = (lat1 - lat2) * 110.57
    return math.hypot(dx, dy)


def distance_m(a, b):
    radius = 6371000.0
    lat1, lat2 = math.radians(a["lat"]), math.radians(b["lat"])
    h = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin(math.radians(b["lng"] - a["lng"]) / 2) ** 2)
    return 2 * radius * math.asin(math.sqrt(h))


def load_pool(raw):
    pool = []
    for poi in raw["pois"]:
        if poi.get("_kind") != "food":
            continue
        name = (poi.get("name") or "").strip()
        location = poi.get("location") or ""
        if not name or "," not in location:
            continue
        try:
            lng, lat = (float(x) for x in location.split(",")[:2])
            cost = float((poi.get("biz_ext") or {}).get("cost") or 0)
        except (TypeError, ValueError):
            continue
        if cost <= 0:
            continue
        area, dist = min(((k, km(lng, lat, *v)) for k, v in AREAS.items()), key=lambda kv: kv[1])
        if dist > MAX_DIST_KM:
            continue
        hours, closed = parse_hours((poi.get("biz_ext") or {}).get("opentime2") or "")
        if closed:
            # 高德标注「全天关闭」的 POI 不新增，避免把停业店塞进展示层。
            continue
        tel = poi.get("tel") if isinstance(poi.get("tel"), list) else [poi.get("tel")]
        tel = [t for t in tel if t]
        rating = (poi.get("biz_ext") or {}).get("rating") or ""
        pool.append({
            "poi": poi, "name": name, "lng": lng, "lat": lat, "area": area, "dist": dist,
            "cost": cost, "hours": hours, "tel": tel,
            "rating": float(rating) if str(rating).replace(".", "", 1).isdigit() else 0.0,
        })
    return pool


def allocate(bands: dict[int, list], quota: int) -> dict[int, int]:
    """环带均匀分配（water-filling）：先每带均分，候选不足的环带给满，余额再均分给其余环带。

    A 级核心店已经盖住南长街/南下塘一线，展示层再按「离中心最近」补就会重演河边聚集，
    所以这里刻意把新增名额摊平到各个环带，让地图读起来是一个片区而不是一条街。
    """
    capacity = {band: len(items) for band, items in bands.items() if items}
    if not capacity or quota <= 0:
        return {}
    picked = {band: 0 for band in capacity}
    left = min(quota, sum(capacity.values()))
    while left > 0:
        open_bands = [band for band in capacity if picked[band] < capacity[band]]
        if not open_bands:
            break
        share = max(1, left // len(open_bands))
        for band in open_bands:
            if left <= 0:
                break
            take = min(share, capacity[band] - picked[band], left)
            picked[band] += take
            left -= take
    return {band: count for band, count in picked.items() if count}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", type=int, default=100)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    data = json.loads((ROOT / "data" / "candidates.json").read_text(encoding="utf-8"))
    raw = json.loads((ROOT / "data" / "raw" / "amap_poi.json").read_text(encoding="utf-8"))
    now = datetime.now(CST).replace(microsecond=0)
    expires = (now + timedelta(days=15)).isoformat()

    # A 级（已核验属性）、人工核过的 9 家（id 不带 S- 前缀）、已签字的逻辑合并与 C 级记录都保留。
    kept = [s for s in data["shops"]
            if s["data_level"] == "A" or not s["id"].startswith("S-") or s["id"] in KEEP_EXTRA]
    kept_ids = {s["id"] for s in kept}
    removed = [s for s in data["shops"] if s["id"] not in kept_ids]
    used_names = {norm(s["name"]) for s in kept}

    pool = [item for item in load_pool(raw)
            if norm(item["name"]) not in used_names
            and all(distance_m(item, shop) >= MIN_GAP_M for shop in kept)]
    by_area: dict[str, dict[int, list]] = {"A": defaultdict(list), "B": defaultdict(list)}
    for item in pool:
        by_area[item["area"]][int(item["dist"] * 1000 // BAND_M)].append(item)

    kept_by_area = Counter(s["area_id"] for s in kept)
    half = args.target // 2
    quota = {area: max(0, half - kept_by_area[area]) for area in AREAS}
    # 名额凑不满时把余额让给候选更多的片区，保证总数正好等于 target。
    shortfall = (args.target - len(kept)) - sum(quota.values())
    if shortfall > 0:
        richest = max(AREAS, key=lambda area: sum(len(v) for v in by_area[area].values()))
        quota[richest] += shortfall

    def quality(item):
        return (-len(item["hours"]), -len(item["tel"]), -item["rating"], item["poi"].get("id") or "")

    picks = []
    for area in ("A", "B"):
        bands = {band: sorted(items, key=quality) for band, items in by_area[area].items()}
        allocation = allocate(bands, quota[area])
        taken: dict[int, int] = {}
        for band in sorted(allocation):
            taken[band] = 0
            for item in bands[band]:
                if taken[band] >= allocation[band]:
                    break
                if any(distance_m(item, other) < MIN_GAP_M for other in picks):
                    continue
                if norm(item["name"]) in {norm(p["name"]) for p in picks}:
                    continue
                picks.append(item)
                taken[band] += 1
        # 环带内被 30 米去重挤掉的名额，从当前取用最少的环带补齐。
        while sum(taken.values()) < quota[area]:
            order = sorted((band for band in bands if taken.get(band, 0) < len(bands[band])),
                           key=lambda band: (taken.get(band, 0), band))
            filled = False
            for band in order:
                for item in bands[band][taken.get(band, 0):]:
                    if any(distance_m(item, other) < MIN_GAP_M for other in picks):
                        continue
                    if norm(item["name"]) in {norm(p["name"]) for p in picks}:
                        continue
                    picks.append(item)
                    taken[band] = taken.get(band, 0) + 1
                    filled = True
                    break
                if filled:
                    break
            if not filled:
                break

    counters = Counter()
    new_shops, new_evidence, new_relations = [], [], []
    for item in picks:
        area = item["area"]
        counters[area] += 1
        sid = f"S-{area}{200 + counters[area]}"
        poi = item["poi"]
        cat = (poi.get("type") or "餐饮").split(";")[-1] or "餐饮"
        eid = f"EV-{sid}-H"
        hours_label = ("公示时段见 hours（高德快照，非实时）" if item["hours"]
                       else "高德未返回营业时段，营业状态未知")
        new_shops.append({
            "id": sid, "name": item["name"], "area_id": area,
            "address": (poi.get("address") or "").strip()
                       or f"{poi.get('adname') or '梁溪区'}（POI 未返回门牌，合成地址）",
            "lng": round(item["lng"], 6), "lat": round(item["lat"], 6),
            "category": cat, "avg_price": item["cost"], "data_level": "B",
            "hours_label": hours_label,
            "signature_dishes": [poi.get("keytag") or cat],
            "seating": None, "spicy": None, "allergens": None,
            "heritage_years": None, "hours": item["hours"], "stay_minutes": 40,
            "temporarily_closed": False, "evidence_ids": [eid], "is_demo": False,
            "rating": item["rating"] or None,
        })
        new_evidence.append({
            "id": eid, "target_id": sid, "field": "hours", "source_type": "platform",
            "source_url": f"https://www.amap.com/place/{poi.get('id')}" if poi.get("id") else None,
            "source_title": "高德地图 POI（place/around 快照）",
            "observed_at": now.isoformat(), "expires_at": expires, "result": "supports",
            "quote": (
                f"高德 POI 快照（data/raw/amap_poi.json，2026-11-30 采集）：营业时间 "
                f"{((poi.get('biz_ext') or {}).get('opentime2') or '未返回')}；"
                f"电话 {'/'.join(item['tel']) or '未返回'}；人均 {item['cost']:g} 元；"
                f"评分 {item['rating'] or '无'}；地址 {poi.get('address') or '未返回'}。平台快照，非实时。"),
            "is_demo": False,
        })
        new_relations.append({"head_id": sid, "head_type": "shop", "relation": "located_in",
                              "tail_id": area, "tail_type": "area", "evidence_ids": [eid]})

    removed_ids = {s["id"] for s in removed}
    data["shops"] = kept + new_shops
    data["evidence"] = [e for e in data["evidence"] if e["target_id"] not in removed_ids] + new_evidence
    data["relations"] = [r for r in data["relations"]
                         if r["head_id"] not in removed_ids and r["tail_id"] not in removed_ids] + new_relations

    print(f"保留 {len(kept)} 家（{dict(kept_by_area)}），移除 {len(removed)} 家，新增 {len(new_shops)} 家")
    print("新增片区分布：", dict(counters))
    for area in ("A", "B"):
        hist = Counter(int(km(s["lng"], s["lat"], *AREAS[area]) * 1000 // BAND_M)
                       for s in data["shops"] if s["area_id"] == area)
        print(f"  {area} 区 100m 环带：", dict(sorted(hist.items())))
    print("级别：", dict(Counter(s["data_level"] for s in data["shops"])),
          "总数：", len(data["shops"]))

    errors = validate_dataset(data)
    for error in errors:
        print("INVALID:", error)
    if errors:
        return 1
    if args.dry_run:
        print("dry-run：未写入")
        return 0
    (ROOT / "data" / "candidates.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("已写入 data/candidates.json；下一步运行 python scripts/extract_relations.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
