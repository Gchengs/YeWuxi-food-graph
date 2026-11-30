"""抓高德 Web 服务 POI（餐饮 / 住宿），落成原始 JSON，供 import 脚本消费。

用法：python scripts/fetch_amap_pois.py [--key KEY] [--pages 6]

key 优先取环境变量 AMAP_MAPS_API_KEY，其次命令行。
"""
from __future__ import annotations

import argparse
import json
import os
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "raw"

CENTERS = {"A": (120.31598, 31.5574), "B": (120.305212, 31.572528)}
BASE = "https://restapi.amap.com/v3/place/around"


def fetch(key, location, types, radius, page, offset=25):
    query = urllib.parse.urlencode({
        "key": key, "location": location, "types": types, "radius": radius,
        "offset": offset, "page": page, "extensions": "all", "sortrule": "weight",
    })
    with urllib.request.urlopen(f"{BASE}?{query}", timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--key", default=os.environ.get("AMAP_MAPS_API_KEY"))
    parser.add_argument("--pages", type=int, default=6)
    parser.add_argument("--radius", type=int, default=1500)
    args = parser.parse_args(argv)
    if not args.key:
        parser.error("缺少 key（--key 或 AMAP_MAPS_API_KEY）")

    OUT.mkdir(parents=True, exist_ok=True)
    all_pois, meta = [], []
    for area, (lng, lat) in CENTERS.items():
        for types, label in (("050000", "food"), ("100000", "hotel")):
            seen = 0
            for page in range(1, args.pages + 1):
                try:
                    data = fetch(args.key, f"{lng},{lat}", types, args.radius, page)
                except Exception as exc:  # noqa: BLE001
                    meta.append({"area": area, "type": types, "page": page, "error": str(exc)})
                    break
                pois = data.get("pois") or []
                for poi in pois:
                    poi["_area"] = area
                    poi["_kind"] = label
                all_pois += pois
                seen += len(pois)
                if len(pois) < 25:
                    break
                time.sleep(0.25)
            meta.append({"area": area, "type": types, "fetched": seen})

    # 去重（同一 POI 会同时出现在两个片区半径内）
    uniq = {}
    for poi in all_pois:
        uniq.setdefault(poi.get("id") or poi.get("name"), poi)
    rows = list(uniq.values())

    path = OUT / "amap_poi.json"
    path.write_text(json.dumps({"meta": meta, "count": len(rows), "pois": rows}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    def has(poi, key):
        val = poi.get("biz_ext", {})
        val = val.get(key) if isinstance(val, dict) else None
        return bool(val) and val not in ([], "", "[]")

    food = [p for p in rows if p["_kind"] == "food"]
    hotel = [p for p in rows if p["_kind"] == "hotel"]
    print(f"wrote {path}: total={len(rows)} food={len(food)} hotel={len(hotel)}")
    print(f"food  with cost={sum(has(p,'cost') for p in food)} with open_time={sum(has(p,'opentime2') for p in food)} with tel={sum(bool(p.get('tel') and p['tel'] != []) for p in food)}")
    print(f"hotel with cost={sum(has(p,'cost') for p in hotel)} with tel={sum(bool(p.get('tel') and p['tel'] != []) for p in hotel)}")
    print(json.dumps(meta, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
