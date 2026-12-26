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
# 与 app.domain / schema 约定一致：周一=0 … 周日=6
WEEK = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}


def km(lng1, lat1, lng2, lat2):
    dx = (lng1 - lng2) * 111.32 * math.cos(math.radians((lat1 + lat2) / 2))
    dy = (lat1 - lat2) * 110.57
    return math.hypot(dx, dy)


def norm(name):
    return re.sub(r"[\s（）()·・\-—、,，.。]", "", name or "")


def _biz(poi):
    ext = poi.get("biz_ext")
    return ext if isinstance(ext, dict) else {}


def _text(value):
    if isinstance(value, str):
        value = value.strip()
        return "" if value == "[]" else value
    if isinstance(value, list):
        return "/".join(str(v).strip() for v in value if isinstance(v, str) and v.strip())
    return ""


def _rating(value):
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) and 0 < num <= 5 else None


def parse_hours(text):
    """高德 opentime2：'周一至周日 09:00-21:00,17:00-21:00' / '周一至周四 ..；周五至周日 ..'。

    days 使用 Python weekday 口径（周一=0 … 周日=6）。逗号分隔的无星期前缀时段
    沿用前一组星期（高德常把午市/晚市用逗号连写）；「周一至周四,周日」这类逗号并列的
    星期组会合并到同一时段。带日期范围的节假日临时时段不属于周规律，整体忽略。
    """
    if not isinstance(text, str) or not text.strip():
        return [], None
    body = text
    closed = "全天关闭" in body
    body = body.replace("全天关闭", "")
    body = re.sub(
        r"\s*\d{2,4}-\d{1,2}-\d{1,2}\s*(?:至|-|~)\s*\d{2,4}-\d{1,2}-\d{1,2}"
        r"\s*(?:周[一二三四五六日天](?:\s*(?:至|-|~)\s*周?[一二三四五六日天])?)?"
        r"\s*(?:\d{1,2}:\d{2}\s*-\s*\d{1,2}:\d{2}"
        r"(?:\s*[,，]\s*\d{1,2}:\d{2}\s*-\s*\d{1,2}:\d{2})*)?",
        " ", body)
    periods = []
    current_days = None
    pending_days = []
    time_re = r"(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})"
    for seg in re.split(r"[,，；;]", body):
        seg = seg.strip()
        if not seg:
            continue
        m = re.match(r"^周([一二三四五六日天])(?:\s*(?:至|-|~)\s*周?([一二三四五六日天]))?\s*(.*)$", seg)
        if m:
            a = WEEK[m.group(1)]
            b = WEEK[m.group(2)] if m.group(2) else a
            days = sorted({(a + k) % 7 for k in range((b - a) % 7 + 1)})
            rest = m.group(3)
            if pending_days:
                days = sorted(set(pending_days) | set(days))
                pending_days = []
            if not re.search(time_re, rest):
                pending_days = days
                continue
            current_days = days
        else:
            rest = seg
            days = list(pending_days) if pending_days else (
                list(current_days) if current_days is not None else [0, 1, 2, 3, 4, 5, 6])
            pending_days = []
        for oh, om, ch, cm in re.findall(time_re, rest):
            oh, om, ch, cm = int(oh), int(om), int(ch), int(cm)
            if not (0 <= oh <= 23 and 0 <= om <= 59 and 0 <= ch <= 24 and 0 <= cm <= 59):
                continue
            if ch == 24 and cm != 0:
                continue
            op, cl = f"{oh:02d}:{om:02d}", f"{ch:02d}:{cm:02d}"
            if op == cl:
                continue
            period = {"days": list(days), "open": op, "close": cl}
            if period not in periods:
                periods.append(period)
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
        if not isinstance(poi, dict):
            continue
        name = _text(poi.get("name"))
        loc = poi.get("location") if isinstance(poi.get("location"), str) else ""
        if not name or "," not in loc or norm(name) in known:
            continue
        try:
            lng, lat = (float(x) for x in loc.split(",")[:2])
            cost = float(_biz(poi).get("cost"))
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(lng) and math.isfinite(lat) and math.isfinite(cost)) or cost <= 0:
            continue
        area, dist = min(((k, km(lng, lat, *v)) for k, v in AREAS.items()), key=lambda kv: kv[1])
        if dist > 1.6:
            continue
        hours, closed = parse_hours(_biz(poi).get("opentime2"))
        tel = poi.get("tel") if isinstance(poi.get("tel"), list) else [poi.get("tel")]
        tel = [t.strip() for t in tel if isinstance(t, str) and t.strip() and t.strip() != "[]"]
        rating = _rating(_biz(poi).get("rating"))
        pool.append({"poi": poi, "name": name, "lng": lng, "lat": lat, "area": area,
                     "dist": dist, "cost": cost, "hours": hours, "closed": closed,
                     "tel": tel, "rating": rating})

    pool.sort(key=lambda r: (-len(r["hours"]), -len(r["tel"]), r["dist"], -(r["rating"] or 0)))

    need = max(0, args.target - len(data["shops"]))
    picked, seen_names = [], set(known)
    for item in pool:
        if len(picked) >= need:
            break
        key = norm(item["name"])
        if key in seen_names:
            continue
        seen_names.add(key)
        picked.append(item)
    counters = {"A": 0, "B": 0}
    used_sids = {s["id"] for s in data["shops"]}
    used_eids = {e["id"] for e in data["evidence"]}
    for item in picked:
        counters[item["area"]] += 1
        sid = f"S-{item['area']}{100 + counters[item['area']]}"
        while sid in used_sids or f"EV-{sid}-H" in used_eids:
            counters[item["area"]] += 1
            sid = f"S-{item['area']}{100 + counters[item['area']]}"
        used_sids.add(sid)
        eid = f"EV-{sid}-H"
        used_eids.add(eid)
        hours_label = "公示时段见 hours（高德快照，非实时）" if item["hours"] else "高德未返回营业时段，营业状态未知"
        if item["closed"]:
            hours_label = "高德标注「全天关闭」，营业状态存疑"
        cat = _text(item["poi"].get("type")).split(";")[-1] or "餐饮"
        address = _text(item["poi"].get("address")) or f"{_text(item['poi'].get('adname')) or '梁溪区'}（POI 未返回门牌，合成地址）"
        keytag = _text(_biz(item["poi"]).get("keytag")) or _text(item["poi"].get("keytag")) or cat
        data["shops"].append({
            "id": sid, "name": item["name"], "area_id": item["area"],
            "address": address,
            "lng": round(item["lng"], 6), "lat": round(item["lat"], 6),
            "category": cat, "avg_price": item["cost"], "data_level": "B",
            "rating": item["rating"] or None,
            "hours_label": hours_label,
            "signature_dishes": [keytag],
            "seating": None, "spicy": None, "allergens": None,
            "heritage_years": None, "hours": item["hours"], "stay_minutes": 40,
            "temporarily_closed": bool(item["closed"]),
            "evidence_ids": [eid], "is_demo": False,
        })
        data["evidence"].append({
            "id": eid, "target_id": sid, "field": "hours", "source_type": "platform",
            "source_url": None, "source_title": "高德地图 POI（place/around 快照）",
            "observed_at": now.isoformat(), "expires_at": expires, "result": "supports",
            "quote": (
                f"高德 POI 返回：营业时间 {_text(_biz(item['poi']).get('opentime2')) or '未返回'}；"
                f"电话 {'/'.join(item['tel']) or '未返回'}；人均 {item['cost']:g} 元；"
                f"评分 {item['rating'] if item['rating'] is not None else '无'}；地址 {address}。平台快照，非实时。"),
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
