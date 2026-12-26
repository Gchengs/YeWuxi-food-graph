"""把高德/腾讯 POI 导出的 JSON 灌成契约合法的 shops/evidence/relations。

用法：
    python scripts/import_amap_poi.py dump.json --merge data/candidates.json
    python scripts/import_amap_poi.py --selftest

支持两种输入：
1. 高德 Web 服务 v3 place/text 或 place/around 的原始响应：{"pois": [...]}
2. 扁平数组：[{"name":..., "location":"120.31,31.55", ...}]

高德字段映射：location -> lng/lat（已是 GCJ-02，不要再转）；tel -> 证据；
biz_ext.cost -> avg_price；biz_ext.opentime2 -> hours（可解析时）或 hours_label；
type -> category 的末级；address -> address。

为什么需要这个脚本：地图 POI 检索一次只对一个点位返回坐标，逐店检索 100 家
= 100 次人工查询；换成 Web 服务接口，一次 around 检索就能返回 25 条带坐标
的记录，100 家店是几次请求的事。契约要求的 avg_price 仍然只能来自
biz_ext.cost（高德有）或点评，缺了就跳过，不猜。
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.schema import SCHEMA_VERSION  # noqa: E402
from app.storage import validate_dataset  # noqa: E402

CST = timezone(timedelta(hours=8))
AREAS = {"A": (120.31598, 31.5574), "B": (120.305212, 31.572528)}
MAX_AREA_KM = 2.0


def _km(lng1, lat1, lng2, lat2):
    dx = (lng1 - lng2) * 111.32 * math.cos(math.radians((lat1 + lat2) / 2))
    dy = (lat1 - lat2) * 110.57
    return math.hypot(dx, dy)


def parse_location(text):
    """高德给 'lng,lat'，腾讯给 'lat,lng'（用 region 参数区分不了，按数值范围判）。"""
    if not isinstance(text, str) or "," not in text:
        return None, None
    parts = text.split(",")
    if len(parts) < 2:
        return None, None
    try:
        a, b = float(parts[0]), float(parts[1])
    except ValueError:
        return None, None
    if not (math.isfinite(a) and math.isfinite(b)):
        return None, None
    if 60 <= a <= 140 and 3 <= b <= 55:      # a 是经度
        return a, b
    if 60 <= b <= 140 and 3 <= a <= 55:      # a 是纬度
        return b, a
    return None, None


def parse_hours(text):
    """'09:00-21:00' / '09:00-21:00,09:00-21:00'；解析不了返回 []。"""
    if not isinstance(text, str) or not text:
        return []
    periods, seen = [], set()
    for chunk in re.split(r"[,;；，\s]+", text):
        m = re.fullmatch(r"(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})", chunk)
        if not m:
            continue
        open_h, open_m, close_h, close_m = (int(g) for g in m.groups())
        if not (0 <= open_h <= 23 and 0 <= open_m <= 59 and 0 <= close_h <= 24 and 0 <= close_m <= 59):
            continue
        if close_h == 24 and close_m != 0:
            continue
        op = f"{open_h:02d}:{open_m:02d}"
        cl = f"{close_h:02d}:{close_m:02d}"
        if op == cl:
            continue
        key = (op, cl)
        if key in seen:
            continue
        seen.add(key)
        periods.append({"days": [0, 1, 2, 3, 4, 5, 6], "open": op, "close": cl})
    return periods


def category_of(poi):
    raw = poi.get("type") or poi.get("category") or "餐饮"
    parts = [p for p in re.split(r"[;|]", str(raw)) if p]
    return (parts[-1] if parts else "餐饮").strip() or "餐饮"


def pick_area(lng, lat):
    best, best_km = None, None
    for key, (alng, alat) in AREAS.items():
        km = _km(lng, lat, alng, alat)
        if best_km is None or km < best_km:
            best, best_km = key, km
    return (best, best_km) if best_km <= MAX_AREA_KM else (None, best_km)


def _clean_text(value):
    if isinstance(value, str):
        value = value.strip()
        return "" if value == "[]" else value
    if isinstance(value, list):
        return "/".join(str(v).strip() for v in value if isinstance(v, str) and v.strip() and v.strip() != "[]")
    return ""


def convert(pois, now, ttl_days=15, prefix="S"):
    shops, evidence, relations = [], [], []
    expires = (now + timedelta(days=ttl_days)).isoformat()
    skipped = []
    for i, poi in enumerate(pois, start=1):
        if not isinstance(poi, dict):
            skipped.append(("?", "非对象记录"))
            continue
        name = _clean_text(poi.get("name"))
        lng, lat = parse_location(poi.get("location"))
        if not name or lng is None:
            skipped.append((name or "?", "缺名称或坐标"))
            continue
        area, km = pick_area(lng, lat)
        if area is None:
            skipped.append((name, f"距两片区中心 {km:.1f} km，超出范围"))
            continue
        cost = poi.get("biz_ext", {}).get("cost") if isinstance(poi.get("biz_ext"), dict) else poi.get("avg_price")
        try:
            cost = float(cost)
        except (TypeError, ValueError):
            skipped.append((name, "无人均（契约要求 avg_price 为数值，不猜）"))
            continue
        if not math.isfinite(cost) or cost < 0:
            skipped.append((name, "人均非有限数或为负数"))
            continue
        address = _clean_text(poi.get("address"))
        if not address:
            address = f"{_clean_text(poi.get('adname')) or '梁溪区'}（POI 未返回门牌，合成地址）"
        raw_hours = (poi.get("biz_ext", {}).get("opentime2") if isinstance(poi.get("biz_ext"), dict) else poi.get("hours"))
        raw_hours = _clean_text(raw_hours) or "未返回"
        hours = parse_hours(raw_hours if raw_hours != "未返回" else "")
        tag = _clean_text(poi.get("tag"))
        tel = _clean_text(poi.get("tel")) or "未返回"
        sid = f"{prefix}-{area}{i:03d}"
        eid = f"EV-{sid}-H"
        shops.append({
            "id": sid, "name": name, "area_id": area, "address": address,
            "lng": round(lng, 6), "lat": round(lat, 6), "category": category_of(poi),
            "avg_price": cost, "data_level": "B",
            "hours_label": f"公示 {raw_hours}（POI 快照，非实时）",
            "signature_dishes": [tag or category_of(poi)],
            "seating": None, "spicy": None, "allergens": None,
            "heritage_years": None, "hours": hours, "stay_minutes": 40,
            "temporarily_closed": False, "evidence_ids": [eid], "is_demo": False,
        })
        evidence.append({
            "id": eid, "target_id": sid, "field": "hours", "source_type": "platform",
            "source_url": None,
            "source_title": f"高德 POI：{poi.get('type') or ''}".strip("："),
            "observed_at": now.isoformat(), "expires_at": expires, "result": "supports",
            "quote": (
                f"POI 返回：营业时间 {raw_hours}；电话 {tel}；人均 {cost:g} 元；地址 {address}。平台快照，非实时。"),
            "is_demo": False,
        })
        relations.append({"head_id": sid, "head_type": "shop", "relation": "located_in",
                          "tail_id": area, "tail_type": "area", "evidence_ids": [eid]})
    return shops, evidence, relations, skipped


def _norm_name(text):
    return re.sub(r"[\s（）()·・\-—、,，.。/]", "", text or "")


def _fresh_id(base, used):
    candidate = base
    n = 2
    while candidate in used:
        candidate = f"{base}-{n}"
        n += 1
    used.add(candidate)
    return candidate


def merge(path, shops, evidence, relations):
    data = json.loads(path.read_text(encoding="utf-8"))
    used_shop_ids = {row["id"] for row in data["shops"]}
    used_ev_ids = {row["id"] for row in data["evidence"]}
    used_rel_keys = {(r["head_id"], r["relation"], r["tail_id"]) for r in data["relations"]}
    known_names = {_norm_name(s.get("name")) for s in data["shops"]}

    id_map, ev_map = {}, {}
    added = 0
    for row in shops:
        name_key = _norm_name(row.get("name"))
        if row["id"] in id_map or (name_key and name_key in known_names):
            continue
        new_sid = _fresh_id(row["id"], used_shop_ids)
        id_map[row["id"]] = new_sid
        new_row = dict(row, id=new_sid, evidence_ids=[])
        new_eids = []
        pending_evs = [ev for ev in evidence if ev.get("target_id") == row["id"] and ev["id"] not in ev_map]
        if not pending_evs:
            used_shop_ids.discard(new_sid)
            id_map.pop(row["id"], None)
            continue
        for ev in pending_evs:
            new_eid = _fresh_id(ev["id"], used_ev_ids)
            ev_map[ev["id"]] = new_eid
            new_ev = dict(ev, id=new_eid, target_id=new_sid)
            data["evidence"].append(new_ev)
            new_eids.append(new_eid)
        new_row["evidence_ids"] = new_eids
        data["shops"].append(new_row)
        known_names.add(name_key)
        added += 1

    for rel in relations:
        head_id = id_map.get(rel.get("head_id"))
        if not head_id:
            continue
        tail_id = id_map.get(rel.get("tail_id")) if rel.get("tail_type") == "shop" else rel.get("tail_id")
        if tail_id is None:
            continue
        rel_key = (head_id, rel.get("relation"), tail_id)
        if rel_key in used_rel_keys:
            continue
        new_rel = dict(rel, head_id=head_id, tail_id=tail_id)
        if "evidence_ids" in new_rel:
            new_rel["evidence_ids"] = [ev_map[eid] for eid in new_rel["evidence_ids"] if eid in ev_map]
            if not new_rel["evidence_ids"]:
                continue
        elif new_rel.get("evidence_id") in ev_map:
            new_rel.pop("evidence_id")
            new_rel["evidence_ids"] = [ev_map[rel["evidence_id"]]]
        used_rel_keys.add(rel_key)
        data["relations"].append(new_rel)

    errors = validate_dataset(data)
    if errors:
        for err in errors:
            print(f"INVALID: {err}", file=sys.stderr)
        return 1
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"merged +{added} shops -> {path} (shops={len(data['shops'])}, evidence={len(data['evidence'])}, relations={len(data['relations'])})")
    return 0


SELFTEST_POIS = [
    {"name": "测试面馆", "location": "120.314500,31.558000", "type": "餐饮服务;中餐厅;面馆",
     "address": "南长街100号", "tel": "0510-00000000",
     "biz_ext": {"cost": "25.00", "opentime2": "07:00-20:00"}},
    {"name": "测试夜宵摊", "location": "120.310200,31.566500", "type": "餐饮服务;小吃",
     "address": "南禅寺商城1号", "tel": "", "biz_ext": {"cost": "18", "opentime2": "18:00-02:00"}},
]


def selftest():
    now = datetime(2026, 11, 30, 9, 0, tzinfo=CST)
    shops, evidence, relations, skipped = convert(SELFTEST_POIS, now, prefix="T")
    dataset = {
        "schema_version": SCHEMA_VERSION, "mode": "real", "is_demo": False,
        "areas": [{"id": "A", "name": "清名桥—南长街", "lng": 120.31598, "lat": 31.5574, "is_demo": False},
                  {"id": "B", "name": "崇安寺—南禅寺", "lng": 120.305212, "lat": 31.572528, "is_demo": False}],
        "hotels": [], "shops": shops, "dishes": [], "evidence": evidence, "relations": relations,
    }
    errors = validate_dataset(dataset)
    print(f"selftest: shops={len(shops)} evidence={len(evidence)} skipped={skipped}")
    print("selftest:", "VALID" if not errors else "; ".join(errors))
    return 0 if not errors else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description="Import Amap/Tencent POI dump into the frozen dataset")
    parser.add_argument("dump", nargs="?", type=Path)
    parser.add_argument("--merge", type=Path, default=None, help="merge into an existing dataset file")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--ttl-days", type=int, default=15)
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.dump:
        parser.error("需要 dump.json 或 --selftest")
    raw = json.loads(args.dump.read_text(encoding="utf-8"))
    pois = raw["pois"] if isinstance(raw, dict) and "pois" in raw else raw
    now = datetime.now(CST).replace(microsecond=0)
    shops, evidence, relations, skipped = convert(pois, now, ttl_days=args.ttl_days)
    for name, why in skipped:
        print(f"skip {name}: {why}", file=sys.stderr)
    if args.merge:
        return merge(args.merge, shops, evidence, relations)
    out = args.out or args.dump.with_name("shops_from_poi.json")
    dataset = {
        "schema_version": SCHEMA_VERSION, "mode": "real", "is_demo": False,
        "areas": [{"id": "A", "name": "清名桥—南长街", "lng": 120.31598, "lat": 31.5574, "is_demo": False},
                  {"id": "B", "name": "崇安寺—南禅寺", "lng": 120.305212, "lat": 31.572528, "is_demo": False}],
        "hotels": [], "shops": shops, "dishes": [], "evidence": evidence, "relations": relations,
    }
    errors = validate_dataset(dataset)
    if errors:
        for err in errors:
            print(f"INVALID: {err}", file=sys.stderr)
        return 1
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(dataset, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out}: shops={len(shops)} evidence={len(evidence)} relations={len(relations)} skipped={len(skipped)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
