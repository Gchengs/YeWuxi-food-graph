"""把 data/raw/amap_poi.json 里的餐饮 POI 补进 data/candidates.json，凑到目标家数。

人工核过的 9 家（王兴记、三凤桥、熙盛源、穆桂英、新万鑫、唛秆绳、老窝里、清名桥面馆、
锡味缘）保留原有字段，其余从高德 POI 补齐；重名（含括号差异）一律跳过，不重复计。

用法：python scripts/build_from_amap.py [--target 100]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.storage import validate_dataset  # noqa: E402

CST = timezone(timedelta(hours=8))
AREAS = {"A": (120.31598, 31.5574), "B": (120.305212, 31.572528)}
WEEK = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "日": 0, "天": 0}


def km(lng1, lat1, lng2, lat2):
    dx = (lng1 - lng2) * 111.32 * math.cos(math.radians((lat1 + lat2) / 2))
    dy = (lat1 - lat2) * 110.57
    return math.hypot(dx, dy)


def norm(name):
    return re.sub(r"[\s（）()·・\-—、,，.。]", "", name or "")


def parse_hours(text):
    """高德 opentime2：'周一至周日 09:00-21:00,09:00-21:00' / '周一至周四 ..；周五至周日 ..'。"""
    if not isinstance(text, str) or not text.strip():
        return [], None
    body = re.sub(r"\d{4}-\d{2}-\d{2}至\d{4}-\d{2}-\d{2}", "", text)
    closed = "全天关闭" in body
    body = body.replace("全天关闭", "")
    periods = []
    for seg in re.split(r"[,，；;]", body):
        seg = seg.strip()
        if not seg:
            continue
        m = re.match(r"周([一二三四五六日天])?(?:至周([一二三四五六日天]))?\s*(.*)", seg)
        if not m:
            continue
        start, end, rest = m.group(1), m.group(2), m.group(3)
        if start is None:
            days = [0, 1, 2, 3, 4, 5, 6]
        elif end is None:
            days = [WEEK[start]]
        else:
            a, b = WEEK[start], WEEK[end]
            days = [a] if a == b else [(a + k) % 7 for k in range((b - a) % 7 + 1)]
            days = sorted(days)
        for pair in re.findall(r"(\d{1,2}:\d{2})-(\d{1,2}:\d{2})", rest):
            op, cl = pair
            oh, om = op.split(":")
            ch, cm = cl.split(":")
            if not (0 <= int(oh) <= 23 and 0 <= int(ch) <= 24):
                continue
            op, cl = f"{int(oh):02d}:{om}", f"{int(ch):02d}:{cm}"
            if op == cl:
                continue
            periods.append({"days": days, "open": op, "close": cl})
    return periods, closed


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", type=int, default=100)
    args = parser.parse_args(argv)

    data = json.loads((ROOT / "data" / "candidates.json").read_text(encoding="utf-8"))
    raw = json.loads((ROOT / "data" / "raw" / "amap_poi.json").read_text(encoding="utf-8"))
    now = datetime.now(CST).replace(microsecond=0)
    expires = (now + timedelta(days=15)).isoformat()

    known = {norm(s["name"]) for s in data["shops"]}
    food = [p for p in raw["pois"] if p["_kind"] == "food"]

    pool = []
    for poi in food:
        name = (poi.get("name") or "").strip()
        loc = poi.get("location") or ""
        if not name or "," not in loc or norm(name) in known:
            continue
        try:
            lng, lat = (float(x) for x in loc.split(",")[:2])
            cost = float((poi.get("biz_ext") or {}).get("cost") or 0)
        except (TypeError, ValueError):
            continue
        if cost <= 0:
            continue
        area, dist = min(((k, km(lng, lat, *v)) for k, v in AREAS.items()), key=lambda kv: kv[1])
        if dist > 1.6:
            continue
        hours, closed = parse_hours((poi.get("biz_ext") or {}).get("opentime2") or "")
        tel = poi.get("tel") if isinstance(poi.get("tel"), list) else [poi.get("tel")]
        tel = [t for t in tel if t]
        rating = (poi.get("biz_ext") or {}).get("rating") or ""
        pool.append({"poi": poi, "name": name, "lng": lng, "lat": lat, "area": area,
                     "dist": dist, "cost": cost, "hours": hours, "closed": closed,
                     "tel": tel, "rating": rating})

    pool.sort(key=lambda r: (-len(r["hours"]), -len(r["tel"]), r["dist"], -float(r["rating"] or 0)))

    need = max(0, args.target - len(data["shops"]))
    picked = pool[:need]
    counters = {"A": 0, "B": 0}
    for item in picked:
        counters[item["area"]] += 1
        sid = f"S-{item['area']}{100 + counters[item['area']]}"
        hours_label = "公示时段见 hours（高德快照，非实时）" if item["hours"] else "高德未返回营业时段，营业状态未知"
        if item["closed"]:
            hours_label = "高德标注「全天关闭」，营业状态存疑"
        eid = f"EV-{sid}-H"
        cat = (item["poi"].get("type") or "餐饮").split(";")[-1] or "餐饮"
        data["shops"].append({
            "id": sid, "name": item["name"], "area_id": item["area"],
            "address": (item["poi"].get("address") or "").strip() or f"{item['poi'].get('adname') or '梁溪区'}（POI 未返回门牌，合成地址）",
            "lng": round(item["lng"], 6), "lat": round(item["lat"], 6),
            "category": cat, "avg_price": item["cost"], "data_level": "B",
            "hours_label": hours_label,
            "signature_dishes": [item["poi"].get("keytag") or cat],
            "kid_friendly": None, "seating": None, "spicy": None, "allergens": None,
            "heritage_years": None, "hours": item["hours"], "stay_minutes": 40,
            "temporarily_closed": bool(item["closed"]),
            "evidence_ids": [eid], "is_demo": False,
        })
        data["evidence"].append({
            "id": eid, "target_id": sid, "field": "hours", "source_type": "platform",
            "source_url": None, "source_title": "高德地图 POI（place/around 快照）",
            "observed_at": now.isoformat(), "expires_at": expires, "result": "supports",
            "quote": (
                f"高德 POI 返回：营业时间 {((item['poi'].get('biz_ext') or {}).get('opentime2') or '未返回')}；"
                f"电话 {'/'.join(item['tel']) or '未返回'}；人均 {item['cost']:g} 元；"
                f"评分 {item['rating'] or '无'}；地址 {item['poi'].get('address') or '未返回'}。平台快照，非实时。"),
            "is_demo": False,
        })
        data["relations"].append({"head_id": sid, "head_type": "shop", "relation": "located_in",
                                  "tail_id": item["area"], "tail_type": "area", "evidence_ids": [eid]})

    errors = validate_dataset(data)
    if errors:
        for err in errors:
            print("INVALID:", err)
        return 1
    (ROOT / "data" / "candidates.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"shops={len(data['shops'])} (curated {len(known)}, added {len(picked)}) "
          f"hotels={len(data['hotels'])} dishes={len(data['dishes'])} "
          f"evidence={len(data['evidence'])} relations={len(data['relations'])}")
    print(f"pool={len(pool)} need={need} 有hours={sum(1 for p in picked if p['hours'])} 有tel={sum(1 for p in picked if p['tel'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
