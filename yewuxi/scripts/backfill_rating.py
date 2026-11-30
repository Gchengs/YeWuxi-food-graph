"""把高德 POI 的评分回填成 shops.rating（schema 1.1.0 可选字段）。

匹配顺序：规范化店名完全一致 → 同名包含 → 80 m 内最近点。匹配不上就写 null，
不拿同商圈平均值顶替。

用法：python scripts/backfill_rating.py [--radius 80]
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.storage import validate_dataset  # noqa: E402


def norm(text):
    return re.sub(r"[\s（）()·・\-—、,，.。/]", "", text or "")


def km(lng1, lat1, lng2, lat2):
    dx = (lng1 - lng2) * 111.32 * math.cos(math.radians((lat1 + lat2) / 2))
    dy = (lat1 - lat2) * 110.57
    return math.hypot(dx, dy)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--path", type=Path, default=ROOT / "data" / "candidates.json")
    parser.add_argument("--radius", type=float, default=80.0)
    args = parser.parse_args(argv)

    data = json.loads(args.path.read_text(encoding="utf-8"))
    raw = json.loads((ROOT / "data" / "raw" / "amap_poi.json").read_text(encoding="utf-8"))
    pois = [p for p in raw["pois"] if p["_kind"] == "food"]

    pool = []
    for poi in pois:
        loc = poi.get("location") or ""
        if "," not in loc:
            continue
        try:
            lng, lat = (float(x) for x in loc.split(",")[:2])
            rating = float((poi.get("biz_ext") or {}).get("rating") or 0) or None
        except (TypeError, ValueError):
            continue
        pool.append({"norm": norm(poi.get("name")), "name": poi.get("name"),
                     "lng": lng, "lat": lat, "rating": rating})

    exact = hit_name = hit_near = miss = 0
    for shop in data["shops"]:
        key = norm(shop["name"])
        best, why = None, ""
        cand = next((p for p in pool if p["norm"] == key), None)
        if cand:
            best, why = cand, "exact"
        if best is None:
            cand = next((p for p in pool if p["norm"] and (p["norm"] in key or key in p["norm"])), None)
            if cand:
                best, why = cand, "name"
        if best is None:
            near = sorted((p for p in pool if p["rating"]), key=lambda p: km(shop["lng"], shop["lat"], p["lng"], p["lat"]))
            if near and km(shop["lng"], shop["lat"], near[0]["lng"], near[0]["lat"]) * 1000 <= args.radius:
                best, why = near[0], "near"
        if best is None or best["rating"] is None:
            shop["rating"] = None
            miss += 1
            continue
        shop["rating"] = round(best["rating"], 1)
        exact += why == "exact"
        hit_name += why == "name"
        hit_near += why == "near"

    errors = validate_dataset(data)
    if errors:
        for err in errors:
            print("INVALID:", err)
        return 1
    args.path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    rated = [s["rating"] for s in data["shops"] if s.get("rating") is not None]
    print(f"评分回填：精确名 {exact}，名包含 {hit_name}，{args.radius:g} m 就近 {hit_near}，未匹配 {miss}")
    if rated:
        print(f"rated={len(rated)} 区间 {min(rated)}—{max(rated)}，均值 {sum(rated)/len(rated):.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
