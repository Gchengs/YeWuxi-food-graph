"""T11 分工表：6 模块 owner、S001—S100 号段、A 级 3×10 与日报模板。

输入：
    data/candidates.json         100 家店铺当前顺序
    data/a_level/a_level_master.csv  A 级 34 家录入负责人
    data/assignments/owners.json 模块 owner 与人员名单

输出：
    data/assignments/shop_segments.csv
    data/assignments/daily_report_2026-12-03.csv
    data/assignments/summary.json

用法：
    python scripts/build_assignments.py
"""
from __future__ import annotations

import csv
import json
import sys
from collections import Counter
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CST = timezone(timedelta(hours=8))

SEGMENT_OWNERS = (("S001", "S050", "李子妤"), ("S051", "S100", "郑睿翔"))
FOCUS = {
    "李子妤": "A 级 10 家字段核对；S001—S050 数据与证据复核",
    "郑睿翔": "A 级 10 家字段核对；S051—S100 数据与审计准备",
    "陈瀚轩": "A 级 10 家内容字段核对；30 道菜与文案",
    "罗皖生": "实体归一与关系抽取",
    "高铖省": "T11 分工落地；A 级机动 4 家；前端回归",
    "赵翔": "问卷 40 份与 12 人代理测试",
    "覃善武": "Golden Query、数据审计、合规清单；A 级独立复核",
}


def segment_owner(index: int) -> str:
    segment = f"S{index + 1:03d}"
    for start, end, owner in SEGMENT_OWNERS:
        if start <= segment <= end:
            return owner
    raise ValueError(f"segment out of range: {segment}")


def main() -> int:
    owners = json.loads((ROOT / "data" / "assignments" / "owners.json").read_text(encoding="utf-8"))
    data = json.loads((ROOT / "data" / "candidates.json").read_text(encoding="utf-8"))
    shops = data["shops"]
    if len(shops) != 100:
        print(f"expected 100 shops, got {len(shops)}")
        return 1

    a_rows = list(csv.DictReader(
        (ROOT / "data" / "a_level" / "a_level_master.csv").open(encoding="utf-8-sig")))
    a_map = {row["店铺ID"]: row for row in a_rows}
    evidence_number = {
        row["id"]: f"E{index + 1:03d}"
        for index, row in enumerate(data["evidence"])
    }

    segment_rows = []
    segment_counts = Counter()
    for index, shop in enumerate(shops):
        segment = f"S{index + 1:03d}"
        owner = segment_owner(index)
        segment_counts[owner] += 1
        a_row = a_map.get(shop["id"], {})
        a_batch = a_row.get("批次", "")
        a_owner = a_row.get("负责人", "")
        evidence_ids = shop.get("evidence_ids") or []
        evidence_numbers = [evidence_number[eid] for eid in evidence_ids if eid in evidence_number]
        if a_batch == "主录":
            status = "A级主录"
        elif a_batch == "机动":
            status = "A级机动"
        elif shop.get("data_level") == "B":
            status = "B级展示"
        elif shop.get("data_level") == "C":
            status = "C级隔离"
        else:
            status = shop.get("data_level", "")
        note = ""
        if shop.get("temporarily_closed"):
            note = "高德标全天关闭"
        segment_rows.append({
            "号段": segment,
            "店铺ID": shop["id"],
            "店名": shop["name"],
            "片区": shop["area_id"],
            "数据等级": shop.get("data_level"),
            "主责人": owner,
            "证据编号": "、".join(evidence_numbers) or "null",
            "证据数": len(evidence_ids),
            "A级批次": a_batch or "—",
            "A级负责人": a_owner or "—",
            "状态": status,
            "备注": note,
        })

    out_dir = ROOT / "data" / "assignments"
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "shop_segments.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=(
            "号段", "店铺ID", "店名", "片区", "数据等级", "主责人",
            "证据编号", "证据数", "A级批次", "A级负责人", "状态", "备注",
        ))
        writer.writeheader()
        writer.writerows(segment_rows)

    with (out_dir / "module_owners.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=(
            "模块", "主owner", "备份/协同", "职责", "主要任务",
        ))
        writer.writeheader()
        for item in owners["modules"]:
            writer.writerow({
                "模块": item["module"],
                "主owner": item["owner"],
                "备份/协同": item.get("backup") or "—",
                "职责": item.get("scope") or "",
                "主要任务": item.get("tasks") or "",
            })

    with (out_dir / "people.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=(
            "姓名", "主责模块", "角色", "店铺号段", "证据归属", "A级任务", "日报",
        ))
        writer.writeheader()
        for person in owners["people"]:
            writer.writerow({
                "姓名": person["name"],
                "主责模块": person["module"],
                "角色": person["role"],
                "店铺号段": person.get("segment") or "—",
                "证据归属": person.get("evidence") or "—",
                "A级任务": person.get("a_level") or "—",
                "日报": "是" if person.get("daily_report") else "否",
            })

    report_rows = []
    for person in owners["people"]:
        report_rows.append({
            "日期": "2026-12-03",
            "姓名": person["name"],
            "主责模块": person["module"],
            "角色": person["role"],
            "店铺号段": person.get("segment") or "—",
            "证据号段": person.get("evidence") or "—",
            "A级任务": person.get("a_level") or "—",
            "今日重点": FOCUS.get(person["name"], ""),
            "今日完成": "",
            "明日计划": "",
            "阻塞": "",
            "工时h": "",
            "证据链接": "",
            "提交时间": "",
        })
    with (out_dir / "daily_report_2026-12-03.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=(
            "日期", "姓名", "主责模块", "角色", "店铺号段", "证据号段", "A级任务",
            "今日重点", "今日完成", "明日计划", "阻塞", "工时h", "证据链接", "提交时间",
        ))
        writer.writeheader()
        writer.writerows(report_rows)

    a_primary = [row for row in a_rows if row.get("批次") == "主录"]
    a_buffer = [row for row in a_rows if row.get("批次") == "机动"]
    a_owner_counts = Counter(row["负责人"] for row in a_primary)
    modules = owners["modules"]
    checks = {
        "module_count_6": len(modules) == 6,
        "all_modules_have_owner": all(item.get("owner") for item in modules),
        "people_7": len(owners["people"]) == 7,
        "daily_report_rows_7": len(report_rows) == 7,
        "segments_100_unique": len({row["号段"] for row in segment_rows}) == 100,
        "segment_50_50": sorted(segment_counts.values()) == [50, 50],
        "a_primary_30": len(a_primary) == 30,
        "a_buffer_4": len(a_buffer) == 4,
        "a_owner_10_each": sorted(a_owner_counts.values()) == [10, 10, 10],
    }
    summary = {
        "generated_at": datetime.now(CST).replace(microsecond=0).isoformat(),
        "modules": len(modules),
        "people": len(owners["people"]),
        "shops": len(shops),
        "segments": {f"{start}—{end}": owner for start, end, owner in SEGMENT_OWNERS},
        "segment_counts": dict(segment_counts),
        "a_level": {
            "primary": len(a_primary),
            "buffer": len(a_buffer),
            "primary_owners": dict(a_owner_counts),
        },
        "daily_report_rows": len(report_rows),
        "checks": checks,
    }
    (out_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"模块 {len(modules)} 个；实名 {len(owners['people'])} 人；店铺 {len(shops)} 家")
    print(f"号段：S001—S050 李子妤 {segment_counts['李子妤']} 家；"
          f"S051—S100 郑睿翔 {segment_counts['郑睿翔']} 家")
    print(f"A 级：主录 {len(a_primary)}（{dict(a_owner_counts)}）+ 机动 {len(a_buffer)}")
    print("检查：" + "，".join(f"{key}={value}" for key, value in checks.items()))
    print(f"输出目录：{out_dir}")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
