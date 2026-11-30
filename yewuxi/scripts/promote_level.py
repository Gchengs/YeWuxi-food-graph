"""按口碑把店铺排成阶梯：A 级取前 35%，其余 B 级；全天关闭的直接排到 C（不进主展示）。

排序键：平台评分降序 → 店龄降序 → 距片区中心近。评分缺失排在有评分之后，
不按均值填补。A 级比例取 app.domain.POLICY['ladder_level_a_ratio']。

用法：
    python scripts/promote_level.py              # 按阶梯重排
    python scripts/promote_level.py --dry-run
    python scripts/promote_level.py --revert     # 全部 B（关闭的仍留 C）
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.domain import POLICY, STRONG_SOURCES, valid_evidence  # noqa: E402
from app.storage import validate_dataset  # noqa: E402

CST = timezone(timedelta(hours=8))
AREAS = {"A": (120.31598, 31.5574), "B": (120.305212, 31.572528)}


def dist_km(shop):
    lng, lat = AREAS.get(shop["area_id"], (120.31, 31.56))
    dx = (shop["lng"] - lng) * 111.32 * math.cos(math.radians((shop["lat"] + lat) / 2))
    dy = (shop["lat"] - lat) * 110.57
    return math.hypot(dx, dy)


def complete(shop):
    gaps = []
    if not shop.get("signature_dishes"):
        gaps.append("无招牌菜")
    if not isinstance(shop.get("avg_price"), (int, float)) or shop["avg_price"] <= 0:
        gaps.append("无人均")
    if not shop.get("hours"):
        gaps.append("无营业时段")
    return gaps


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--path", type=Path, default=ROOT / "data" / "candidates.json")
    parser.add_argument("--at", default=None)
    parser.add_argument("--ratio", type=float, default=None, help="A 级占比，默认取 POLICY")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--revert", action="store_true")
    args = parser.parse_args(argv)

    at = datetime.fromisoformat(args.at).astimezone(CST) if args.at else datetime.now(CST).replace(microsecond=0)
    ratio = args.ratio if args.ratio is not None else POLICY["ladder_level_a_ratio"]
    data = json.loads(args.path.read_text(encoding="utf-8"))

    closed, pool, gaps = [], [], {}
    for shop in data["shops"]:
        if args.revert:
            shop["data_level"] = "C" if shop.get("temporarily_closed") else "B"
            continue
        if shop.get("temporarily_closed"):
            shop["data_level"] = "C"
            closed.append(shop["name"])
            continue
        missing = complete(shop)
        if missing:
            gaps[missing[0]] = gaps.get(missing[0], 0) + 1
            shop["data_level"] = "C"
            continue
        if valid_evidence(data, shop, at) is None:
            gaps["无新鲜 supports 证据"] = gaps.get("无新鲜 supports 证据", 0) + 1
            shop["data_level"] = "C"
            continue
        pool.append(shop)

    pool.sort(key=lambda s: (
        -(s.get("rating") if isinstance(s.get("rating"), (int, float)) else -1),
        -(s.get("heritage_years") or 0),
        dist_km(s),
    ))
    cut = round(len(pool) * ratio)
    for index, shop in enumerate(pool):
        shop["data_level"] = "A" if index < cut else "B"

    if args.revert:
        print("已按规则退回：关闭店 C，其余 B")
    else:
        print(f"阶梯重排：候选 {len(pool)} 家 -> A {cut}（{ratio:.0%}）/ B {len(pool) - cut}；关闭店 {len(closed)} 家进 C")
        print(f"  强证据来源：{', '.join(STRONG_SOURCES)}")
        if closed:
            print("  进 C（全天关闭）：" + "、".join(closed))
        for key, count in sorted(gaps.items(), key=lambda kv: -kv[1]):
            print(f"  进 C（{key}）：{count}")
        if pool:
            head = pool[0].get("rating")
            edge_a = pool[cut - 1].get("rating") if cut else None
            edge_b = pool[cut].get("rating") if cut < len(pool) else None
            print(f"  A 级评分 {head}—{edge_a}，B 级自 {edge_b} 起")

    if args.dry_run:
        print("干跑，未写文件")
        return 0
    errors = validate_dataset(data)
    if errors:
        for err in errors:
            print("INVALID:", err)
        return 1
    args.path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    levels = {k: sum(1 for s in data["shops"] if s["data_level"] == k) for k in "ABC"}
    print(f"written {args.path} -> A={levels['A']} B={levels['B']} C={levels['C']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
