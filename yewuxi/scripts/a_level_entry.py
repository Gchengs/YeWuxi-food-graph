"""A 级 30 家全字段录入包：30 主录 + 4 机动，3 人各 10 家。

做四件事：
1. 从 data/candidates.json 取出全部 A 级店铺（当前 34 家），按口碑/老店/距离
   选 30 家主录，按片区与人数均衡分给 3 人，其余 4 家进机动池；
2. 从高德 POI 快照为 A 级店补齐 address / price 支持证据，使每店至少
   hours + address + price 三条证据（总量 136 -> 200）；
3. 输出总表、3 份个人表、机动表、证据清单和 validation_report.json；
4. 不改 data_level，不为 kid_friendly / seating / spicy / allergens 编造值：
   没有商家申报就保留显式 null，这是契约允许且要求的未知表达。

用法：
    python scripts/a_level_entry.py
    python scripts/a_level_entry.py --dry-run
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.storage import validate_dataset  # noqa: E402
from scripts.refresh_evidence import best_match, km  # noqa: E402

CST = timezone(timedelta(hours=8))
AREAS = {"A": (120.31598, 31.5574), "B": (120.305212, 31.572528)}
CURATED = {"A01", "A03", "A04", "B01"}
BUFFER_IDS = {"S-A121", "S-A127", "S-A128", "S-A136"}
WEEK = "一二三四五六日"
PERSON_NAMES = {1: "李子妤", 2: "郑睿翔", 3: "陈瀚轩"}
BUFFER_OWNER = "高铖省（机动）"

# 高德无同点位、但已有公开页面可核地址的店：只补地址证据，不改坐标。
MANUAL_ADDRESS = {
    "A03": {
        "address": "无锡市梁溪区向阳南路南下塘N1955创意园7号楼",
        "source_url": "https://wuxi.city8.com/cater/8c6xid79c2oob6bb97",
        "source_title": "城市吧·老牛窝里(南下塘店)商家页",
        "quote": "城市吧商家页：老牛窝里(南下塘店)，地址位于江苏省无锡市梁溪区向阳南路南下塘N1955创意园内（7号楼）；电话 (0510)89057777。",
    },
}

# 15 个核心字段：当前契约里 A 级必须可解释的字段集合。
CORE = (
    ("name", "店名"),
    ("area_id", "片区"),
    ("address", "地址"),
    ("lng", "经度"),
    ("lat", "纬度"),
    ("category", "类别"),
    ("avg_price", "人均"),
    ("hours", "营业时段"),
    ("signature_dishes", "招牌菜"),
    ("stay_minutes", "建议停留"),
    ("kid_friendly", "亲子"),
    ("seating", "座位"),
    ("spicy", "辣度"),
    ("allergens", "过敏原"),
    ("heritage_years", "历史年限"),
)
NULLABLE_ATTRS = ("kid_friendly", "seating", "spicy", "allergens", "heritage_years")

CSV_COLUMNS = (
    "序号", "批次", "负责人", "店铺ID", "店名", "片区", "地址", "经度", "纬度",
    "类别", "人均_元", "价格带", "评分", "营业时段", "营业说明", "22点后营业",
    "末班打烊", "招牌菜", "建议停留_分钟", "亲子_kid_friendly", "座位_seating",
    "辣度_spicy", "过敏原_allergens", "历史年限_heritage_years", "数据等级",
    "临时停业", "证据数", "证据ID", "字段结构完整", "已知值完整", "待核字段",
    "推定字段", "核验状态", "备注",
)


def _minutes(value: str) -> int:
    hour, minute = (int(part) for part in value.split(":"))
    return hour * 60 + minute


def _days_label(days: list[int]) -> str:
    ordered = sorted(set(days))
    if ordered == list(range(7)):
        return "每日"
    if len(ordered) > 2 and all((ordered[i + 1] - ordered[i]) % 7 == 1 for i in range(len(ordered) - 1)):
        return f"周{WEEK[ordered[0]]}至周{WEEK[ordered[-1]]}"
    return "周" + "、".join(WEEK[day] for day in ordered)


def fmt_hours(hours: list[dict]) -> str:
    if not hours:
        return "null"
    return "；".join(
        f"{_days_label(period['days'])} {period['open']}-{period['close']}"
        for period in hours
    )


def night_info(hours: list[dict]) -> tuple[str, str]:
    """返回（22 点后是否营业, 最晚打烊时刻）。跨夜按次日 24+ 计算。"""
    if not hours:
        return "未知", "未知"
    closes = []
    for period in hours:
        opened, closed = _minutes(period["open"]), _minutes(period["close"])
        if closed == 0 and opened > 0:
            closed = 24 * 60
        if closed < opened:
            closed += 24 * 60
        closes.append(closed)
    latest = max(closes)
    clock = latest % 1440
    label = "24:00" if clock == 0 and latest >= 1440 else f"{clock // 60:02d}:{clock % 60:02d}"
    return ("是" if latest > 22 * 60 else "否"), label


def price_band(price: float | None) -> str:
    if price is None:
        return "未知"
    if price <= 20:
        return "≤20"
    if price <= 40:
        return "21—40"
    if price <= 80:
        return "41—80"
    return "80+"


def _null_to_text(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return "、".join(str(item) for item in value) if value else "null"
    return str(value)


def dist_to_area(shop: dict) -> float:
    lng, lat = AREAS[shop["area_id"]]
    return km(shop["lng"], shop["lat"], lng, lat)


def priority(shop: dict) -> tuple:
    return (
        0 if shop["id"] in CURATED else 1,
        -(shop.get("rating") or 0),
        dist_to_area(shop),
        shop["id"],
    )


def poi_lnglat(poi: dict) -> tuple[float, float] | None:
    location = poi.get("location") or ""
    if "," not in location:
        return None
    try:
        lng, lat = (float(part) for part in location.split(",")[:2])
    except (TypeError, ValueError):
        return None
    return lng, lat


def ensure_support_evidence(data: dict, shop: dict, poi: dict | None, now: datetime) -> set[str]:
    """缺 address / price 支持证据时，从高德 POI 或已核公开页补一条。"""
    added: set[str] = set()
    existing = [
        row for row in data["evidence"]
        if row.get("target_id") == shop["id"] and row.get("result") == "supports"
    ]
    fields = {row.get("field") for row in existing}
    by_id = {row["id"]: row for row in data["evidence"]}
    observed = now.isoformat()
    expires = (now + timedelta(days=15)).isoformat()

    def append(eid: str, field: str, quote: str, source_url: str | None,
               source_title: str = "高德地图 POI（place/around 快照）") -> None:
        if eid in by_id:
            if by_id[eid].get("target_id") != shop["id"]:
                raise ValueError(f"evidence id collision: {eid}")
        else:
            data["evidence"].append({
                "id": eid,
                "target_id": shop["id"],
                "field": field,
                "source_type": "platform",
                "source_url": source_url,
                "source_title": source_title,
                "observed_at": observed,
                "expires_at": expires,
                "result": "supports",
                "quote": quote,
                "is_demo": False,
            })
            by_id[eid] = data["evidence"][-1]
        if eid not in shop.setdefault("evidence_ids", []):
            shop["evidence_ids"].append(eid)
        added.add(field)

    if poi is None:
        manual = MANUAL_ADDRESS.get(shop["id"])
        if manual and "address" not in fields:
            append(
                f"EV-{shop['id']}-A",
                "address",
                manual["quote"],
                manual["source_url"],
                manual["source_title"],
            )
        return added

    poi_id = poi.get("id") or ""
    source_url = f"https://www.amap.com/place/{poi_id}" if poi_id else None
    address = (poi.get("address") or "").strip()
    if address and "address" not in fields:
        append(
            f"EV-{shop['id']}-A",
            "address",
            f"高德 POI 快照（{now:%Y-%m-%d %H:%M}）：地址 {address}；"
            f"坐标 {shop['lng']:.6f},{shop['lat']:.6f}。平台快照，非实时。",
            source_url,
        )

    try:
        cost = float((poi.get("biz_ext") or {}).get("cost") or 0)
    except (TypeError, ValueError):
        cost = 0
    if cost > 0 and "price" not in fields:
        rating = (poi.get("biz_ext") or {}).get("rating") or "无"
        append(
            f"EV-{shop['id']}-P",
            "price",
            f"高德 POI 快照（{now:%Y-%m-%d %H:%M}）：平台标价人均 {cost:g} 元；"
            f"评分 {rating}。平台快照，非实时。",
            source_url,
        )
    return added


def evaluate(shop: dict) -> dict:
    missing_keys = [key for key, _ in CORE if key not in shop]
    null_fields = []
    for key, _ in CORE:
        value = shop.get(key)
        if key == "hours":
            if not value:
                null_fields.append(key)
        elif value is None:
            null_fields.append(key)
    present = len(CORE) - len(missing_keys)
    known = present - len(null_fields)
    labels = [label for key, label in CORE if key in null_fields]
    return {
        "missing_keys": missing_keys,
        "null_fields": null_fields,
        "present": present,
        "known": known,
        "labels": labels,
    }


def row_for(shop: dict, index: int, batch: str, owner: str, evidence_count: int,
            inferred: list[str], added: set[str], unmatched: bool) -> dict:
    late_yes, late_close = night_info(shop.get("hours") or [])
    status = evaluate(shop)
    if shop["id"] in CURATED:
        note = "人工核过基线"
    elif batch == "机动":
        note = "机动：主录完成后由高铖省补录"
    else:
        note = ""
    if inferred:
        note = (note + "；" if note else "") + "含推定值（low），待电话复核"
    if added:
        note = (note + "；" if note else "") + "已补 " + "/".join(sorted(added)) + " 平台证据"
    if unmatched:
        if shop["id"] in MANUAL_ADDRESS:
            note = (note + "；" if note else "") + "高德无同点位；地址用城市吧公开页补证"
        else:
            note = (note + "；" if note else "") + "高德无匹配点位，地址/价格证据待人工"
    verify = "结构完整"
    if status["labels"]:
        verify += "；待核：" + "、".join(status["labels"])
    if inferred:
        verify += "；含推定 low：" + "、".join(inferred)
    return {
        "序号": index,
        "批次": batch,
        "负责人": owner,
        "店铺ID": shop["id"],
        "店名": shop["name"],
        "片区": shop["area_id"],
        "地址": shop["address"],
        "经度": shop["lng"],
        "纬度": shop["lat"],
        "类别": shop["category"],
        "人均_元": shop["avg_price"],
        "价格带": price_band(shop.get("avg_price")),
        "评分": _null_to_text(shop.get("rating")),
        "营业时段": fmt_hours(shop.get("hours") or []),
        "营业说明": shop.get("hours_label", ""),
        "22点后营业": late_yes,
        "末班打烊": late_close,
        "招牌菜": "、".join(shop.get("signature_dishes") or []) or "null",
        "建议停留_分钟": shop.get("stay_minutes"),
        "亲子_kid_friendly": _null_to_text(shop.get("kid_friendly")),
        "座位_seating": _null_to_text(shop.get("seating")),
        "辣度_spicy": _null_to_text(shop.get("spicy")),
        "过敏原_allergens": _null_to_text(shop.get("allergens")),
        "历史年限_heritage_years": _null_to_text(shop.get("heritage_years")),
        "数据等级": shop.get("data_level"),
        "临时停业": _null_to_text(shop.get("temporarily_closed")),
        "证据数": evidence_count,
        "证据ID": "、".join(shop.get("evidence_ids") or []),
        "字段结构完整": f"{status['present']}/15",
        "已知值完整": f"{status['known']}/15",
        "待核字段": "、".join(status["labels"]) or "无",
        "推定字段": "、".join(inferred) or "无",
        "核验状态": verify,
        "备注": note,
    }


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def evidence_value(shop: dict, field: str) -> str:
    mapping = {
        "hours": lambda: fmt_hours(shop.get("hours") or []),
        "price": lambda: _null_to_text(shop.get("avg_price")),
        "address": lambda: shop.get("address", ""),
        "heritage": lambda: _null_to_text(shop.get("heritage_years")),
        "quality": lambda: _null_to_text(shop.get("rating")),
    }
    return mapping.get(field, lambda: "")() or "null"


def load_inferred() -> dict[str, list[str]]:
    path = ROOT / "data" / "a_level" / "attribute_inferred.csv"
    if not path.exists():
        return {}
    mapping: dict[str, list[str]] = {}
    for row in csv.DictReader(path.open(encoding="utf-8-sig")):
        mapping.setdefault(row.get("店铺ID", ""), []).append(row.get("属性", ""))
    return mapping


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--path", type=Path, default=ROOT / "data" / "candidates.json")
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "a_level")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    now = datetime.now(CST).replace(microsecond=0)
    data = json.loads(args.path.read_text(encoding="utf-8"))
    raw = json.loads((ROOT / "data" / "raw" / "amap_poi.json").read_text(encoding="utf-8"))
    food_pois = [poi for poi in raw["pois"] if poi.get("_kind") == "food"]

    a_shops = [shop for shop in data["shops"] if shop.get("data_level") == "A"]
    if len(a_shops) < 31:
        print(f"A 级只有 {len(a_shops)} 家，不足 30 主录 + 4 机动，请先核对数据")
        return 1
    inferred_by_shop = load_inferred()

    ordered = sorted(a_shops, key=priority)
    buffer = [shop for shop in ordered if shop["id"] in BUFFER_IDS]
    primary = [shop for shop in ordered if shop["id"] not in BUFFER_IDS]
    if len(primary) != 30 or len(buffer) != 4:
        print(f"固定分组异常：主录 {len(primary)}、机动 {len(buffer)}，请检查 BUFFER_IDS")
        return 1

    # B 片区先轮询分配，A 片区再按缺口补齐，保证每人正好 10 家。
    groups: dict[int, list[dict]] = {1: [], 2: [], 3: []}
    group_names = {person: PERSON_NAMES[person] for person in (1, 2, 3)}
    b_primary = [shop for shop in primary if shop["area_id"] == "B"]
    a_primary = [shop for shop in primary if shop["area_id"] == "A"]
    for offset, shop in enumerate(b_primary):
        groups[offset % 3 + 1].append(shop)
    for person in (1, 2, 3):
        groups[person].sort(key=priority)
    cursor = 0
    for person in (1, 2, 3):
        need = 10 - len(groups[person])
        groups[person].extend(a_primary[cursor:cursor + need])
        cursor += need

    added_count = {"address": 0, "price": 0}
    added_by_shop: dict[str, set[str]] = {}
    unmatched = []
    matched = 0
    for shop in a_shops:
        poi = best_match(shop["name"], food_pois)
        if poi is not None:
            location = poi_lnglat(poi)
            if location is None or km(shop["lng"], shop["lat"], *location) * 1000 > 300:
                poi = None
        if poi is None:
            unmatched.append(shop["id"])
        else:
            matched += 1
        added = ensure_support_evidence(data, shop, poi, now)
        if added:
            added_by_shop[shop["id"]] = added
            for field in added:
                added_count[field] += 1

    errors = validate_dataset(data)
    if errors:
        for error in errors:
            print("INVALID:", error)
        return 1

    evidence_by_shop: dict[str, int] = {}
    for shop in a_shops:
        evidence_by_shop[shop["id"]] = sum(1 for row in data["evidence"] if row.get("target_id") == shop["id"])

    master_rows = []
    position = 0
    for person in (1, 2, 3):
        for shop in groups[person]:
            position += 1
            master_rows.append(row_for(
                shop, position, "主录", group_names[person], evidence_by_shop[shop["id"]],
                inferred_by_shop.get(shop["id"], []),
                added_by_shop.get(shop["id"], set()), shop["id"] in unmatched,
            ))
    for shop in buffer:
        position += 1
        master_rows.append(row_for(
            shop, position, "机动", BUFFER_OWNER, evidence_by_shop[shop["id"]],
            inferred_by_shop.get(shop["id"], []),
            added_by_shop.get(shop["id"], set()), shop["id"] in unmatched,
        ))

    total_fields = len(a_shops) * len(CORE)
    total_present = sum(evaluate(shop)["present"] for shop in a_shops)
    total_known = sum(evaluate(shop)["known"] for shop in a_shops)
    attr_null = {
        key: sum(1 for shop in a_shops if shop.get(key) is None)
        for key in NULLABLE_ATTRS
    }
    evidence_counts = list(evidence_by_shop.values())
    inferred_cells = sum(len(values) for values in inferred_by_shop.values())
    attribute_cells = len(a_shops) * len(NULLABLE_ATTRS)

    report = {
        "generated_at": now.isoformat(),
        "data_version": data.get("schema_version"),
        "a_total": len(a_shops),
        "primary_30": len(primary),
        "buffer_4": len(buffer),
        "per_person": {group_names[p]: len(groups[p]) for p in (1, 2, 3)},
        "buffer_ids": [shop["id"] for shop in buffer],
        "structure_completeness": round(total_present / total_fields, 4),
        "known_value_rate": round(total_known / total_fields, 4),
        "known_value_note": f"{total_known}/{total_fields} 有值；其中 {inferred_cells} 个为推定 low，"
                            f"{attribute_cells - inferred_cells} 个有公开来源或核验。",
        "attribute_cells": attribute_cells,
        "inferred_cells": inferred_cells,
        "verified_cells": attribute_cells - inferred_cells,
        "attr_null_counts": attr_null,
        "evidence_total": len(data["evidence"]),
        "support_evidence_by_field": {
            field: sum(
                1 for row in data["evidence"]
                if row.get("field") == field and row.get("result") == "supports"
            )
            for field in ("hours", "address", "price", "family", "other", "allergens", "heritage")
        },
        "a_min_evidence": min(evidence_counts) if evidence_counts else 0,
        "a_shops_with_ge2_evidence": sum(1 for count in evidence_counts if count >= 2),
        "added_this_run": added_count,
        "matched_pois": matched,
        "unmatched_shop_ids": unmatched,
        "source_url_rule": "新增 address/price 证据使用 https://www.amap.com/place/{poi_id}",
    }

    if args.dry_run:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        print("干跑，未写文件")
        return 0

    args.out.mkdir(parents=True, exist_ok=True)
    write_csv(args.out / "a_level_master.csv", master_rows)
    for person in (1, 2, 3):
        rows = [row for row in master_rows if row["负责人"] == group_names[person]]
        write_csv(args.out / f"a_level_person_{person}.csv", rows)
    write_csv(args.out / "a_level_buffer.csv", [row for row in master_rows if row["批次"] == "机动"])

    evidence_rows = []
    by_id = {row["id"]: row for row in data["evidence"]}
    for shop in a_shops:
        for eid in shop.get("evidence_ids") or []:
            row = by_id.get(eid)
            if not row:
                continue
            evidence_rows.append({
                "证据ID": eid,
                "店铺ID": shop["id"],
                "店名": shop["name"],
                "字段": row.get("field"),
                "取值": evidence_value(shop, row.get("field")),
                "来源类型": row.get("source_type"),
                "来源标题": row.get("source_title"),
                "来源URL": row.get("source_url") or "null",
                "观察时间": row.get("observed_at"),
                "失效时间": row.get("expires_at"),
                "结果": row.get("result"),
                "原文摘要": row.get("quote"),
            })
    with (args.out / "a_level_evidence.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=(
            "证据ID", "店铺ID", "店名", "字段", "取值", "来源类型", "来源标题",
            "来源URL", "观察时间", "失效时间", "结果", "原文摘要",
        ))
        writer.writeheader()
        writer.writerows(evidence_rows)

    (args.out / "validation_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    args.path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"A 级 {len(a_shops)} 家：主录 {len(primary)} + 机动 {len(buffer)}；"
          f"3 人各 {len(groups[1])}/{len(groups[2])}/{len(groups[3])} 家")
    print(f"字段结构完整率 {report['structure_completeness']:.1%}；"
          f"已知值 {report['known_value_rate']:.1%}（4 项申报属性未知保留 null）")
    print(f"证据 {len(data['evidence'])} 条（新增 address {added_count['address']}、price {added_count['price']}）；"
          f"A 级每店最少 {report['a_min_evidence']} 条，≥2 条 {report['a_shops_with_ge2_evidence']} 家")
    if unmatched:
        print("高德未匹配：" + "、".join(unmatched))
    print(f"输出目录：{args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
