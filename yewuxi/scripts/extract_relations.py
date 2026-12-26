"""确定性关系抽取：near_hotel / night_partner。

只从已有结构化字段推导，不调用模型、不生成事实：
- near_hotel：酒店 → 1.2 km 内最近的至多 10 家 A/B 级店铺；
  双端证据 = 酒店地址证据 + 店铺营业时间证据。
- night_partner：同片区、距离 ≤800 m、双方收档 ≥22:00、品类不同，
  每家店只保留最近的一个搭档；双端证据 = 两端店铺各自的营业时间证据。

已有 located_in / serves 原样保留；重复运行会先删掉旧的两类关系再重建。

用法：
    python scripts/extract_relations.py --dry-run
    python scripts/extract_relations.py
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.storage import validate_dataset

DEFAULT_PATH = ROOT / "data" / "candidates.json"
GENERATED = ("near_hotel", "night_partner")
NEAR_RADIUS_M = 1200
NEAR_LIMIT = 10
NIGHT_RADIUS_M = 800
NIGHT_MIN_CLOSE = 22 * 60


def distance_m(a: dict, b: dict) -> float:
    radius = 6371000.0
    lat1, lat2 = math.radians(a["lat"]), math.radians(b["lat"])
    dlat = lat2 - lat1
    dlng = math.radians(b["lng"] - a["lng"])
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlng / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(h))


def close_minutes(shop: dict) -> int:
    latest = -1
    for period in shop.get("hours") or []:
        raw = period.get("close") or ""
        if raw == "24:00":
            latest = max(latest, 24 * 60)
        elif len(raw) == 5 and raw[2] == ":":
            latest = max(latest, int(raw[:2]) * 60 + int(raw[3:]))
    return latest


def evidence_by_target(data: dict) -> dict[str, dict[str, str]]:
    """target_id -> field -> evidence_id（优先 supports）。"""
    picked: dict[str, dict[str, str]] = defaultdict(dict)
    for item in data["evidence"]:
        if item.get("result") != "supports":
            continue
        picked[item["target_id"]].setdefault(item.get("field"), item["id"])
    return picked


def extract(data: dict) -> list[dict]:
    evidence = evidence_by_target(data)
    shops = [s for s in data["shops"] if s.get("data_level") in ("A", "B")]
    relations = []
    for row in data["relations"]:
        if row["relation"] in GENERATED:
            continue
        row = dict(row)
        if "evidence_ids" not in row:
            row["evidence_ids"] = [row.pop("evidence_id")]
        relations.append(row)

    for hotel in data["hotels"]:
        hotel_eid = evidence.get(hotel["id"], {}).get("address")
        if not hotel_eid:
            continue
        ranked = sorted(((distance_m(hotel, shop), shop) for shop in shops), key=lambda pair: pair[0])
        for _, shop in [pair for pair in ranked if pair[0] <= NEAR_RADIUS_M][:NEAR_LIMIT]:
            shop_eid = evidence.get(shop["id"], {}).get("hours")
            eids = list(dict.fromkeys(eid for eid in (hotel_eid, shop_eid) if eid))
            relations.append({
                "head_id": hotel["id"], "head_type": "hotel", "relation": "near_hotel",
                "tail_id": shop["id"], "tail_type": "shop", "evidence_ids": eids,
            })

    late = [s for s in shops if close_minutes(s) >= NIGHT_MIN_CLOSE]
    nearest: dict[str, tuple[float, dict]] = {}
    for shop in late:
        for other in late:
            if other["id"] == shop["id"]:
                continue
            if other["area_id"] != shop["area_id"] or other["category"] == shop["category"]:
                continue
            gap = distance_m(shop, other)
            if gap > NIGHT_RADIUS_M:
                continue
            if shop["id"] not in nearest or gap < nearest[shop["id"]][0]:
                nearest[shop["id"]] = (gap, other)

    seen: set[tuple[str, str]] = set()
    for sid, (_, other) in sorted(nearest.items()):
        pair = tuple(sorted((sid, other["id"])))
        if pair in seen:
            continue
        seen.add(pair)
        eids = list(dict.fromkeys(
            eid for eid in (evidence.get(pair[0], {}).get("hours"), evidence.get(pair[1], {}).get("hours")) if eid
        ))
        if not eids:
            continue
        relations.append({
            "head_id": pair[0], "head_type": "shop", "relation": "night_partner",
            "tail_id": pair[1], "tail_type": "shop", "evidence_ids": eids,
        })

    return relations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="从 candidates.json 抽取 near_hotel / night_partner")
    parser.add_argument("--path", type=Path, default=DEFAULT_PATH)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    data = json.loads(args.path.read_text(encoding="utf-8"))
    before = len(data["relations"])
    data["relations"] = extract(data)
    added = len(data["relations"]) - before
    counts: dict[str, int] = defaultdict(int)
    for row in data["relations"]:
        counts[row["relation"]] += 1

    errors = validate_dataset(data)
    print(f"关系 {before} → {len(data['relations'])}（新增 {added}）")
    print("分布：" + "，".join(f"{k}={v}" for k, v in sorted(counts.items())))
    for error in errors:
        print(f"INVALID: {error}", file=sys.stderr)
    if errors:
        return 1
    if args.dry_run:
        print("dry-run：未写入")
        return 0

    args.path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已写入 {args.path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
