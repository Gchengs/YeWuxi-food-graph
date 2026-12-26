"""星期编号迁移：旧 JS 口径（周日=0，周一=1…周六=6）→ Python weekday（周一=0…周日=6）。

背景：2026-12 之前 `build_from_amap.WEEK` 按 JS `getDay()` 写 `days`，而 `app/domain.py`
用 `date.weekday()` 判断营业，两边差一天。数据已按新口径重写（10 家非全周时段店），
本脚本让那次迁移可复算、也可用于旧 dump 回灌时纠正 hours：

1) `--source-dump OLD.json`：把旧 dump 的 `hours[].days` 按 `(old - 1) % 7` 换算，
   与当前 `--data` 逐店对比；
2) `--reparse`：只对换算后仍与当前数据不一致的店，从平台 hours 证据 `quote` 里的原始
   `opentime2` 重新解析（复用 `build_from_amap.parse_hours`），恢复「周一至周四,周日」
   这类被旧转换丢掉的合并星期组。对 2026-12-26 的迁移：不带它看到 10 家差异，带上它
   差异归零（即当时的迁移结果可由旧 dump + 证据 quote 复算）。
3) `--in-place`：把换算结果写回 `--data` 的对应店铺（只动 `hours`，不整体覆盖当前数据）；
   缺省只打印差异。

用法：
    python scripts/migrate_weekday.py --source-dump old.json --dry-run
    python scripts/migrate_weekday.py --source-dump old.json --reparse --dry-run
    python scripts/migrate_weekday.py --source-dump old.json --reparse --in-place
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.storage import validate_dataset  # noqa: E402
from scripts.build_from_amap import parse_hours  # noqa: E402

# 旧 JS getDay(): 0=周日 1=周一 … 6=周六 → Python weekday(): 0=周一 … 6=周日
LEGACY_TO_PYTHON = {0: 6, 1: 0, 2: 1, 3: 2, 4: 3, 5: 4, 6: 5}
QUOTE_HOURS_RE = re.compile(r"营业时间\s*(.+?)\s*[；;]\s*(?:电话|$)")


def convert_legacy_days(days):
    """把一组旧口径的 days 转成 Python weekday，去重排序；非法值直接报错，不静默跳过。"""
    converted = set()
    for day in days:
        if isinstance(day, bool) or not isinstance(day, int) or day not in LEGACY_TO_PYTHON:
            raise ValueError(f"invalid legacy weekday: {day!r}")
        converted.add(LEGACY_TO_PYTHON[day])
    return sorted(converted)


def convert_legacy_hours(hours):
    """转换单个店铺的 hours 列表；逐段保留原顺序与时段文本，只改 days 编号。"""
    return [
        {"days": convert_legacy_days(period.get("days") or []),
         "open": period.get("open"), "close": period.get("close")}
        for period in (hours or [])
    ]


def reparse_shop_hours(shop, data):
    """从该店平台 hours 证据 quote 中提取原始 opentime2 并重新解析；解析不出返回 None。"""
    evidence = {ev["id"]: ev for ev in data.get("evidence", [])}
    for eid in shop.get("evidence_ids") or []:
        ev = evidence.get(eid)
        if not ev or ev.get("field") != "hours" or ev.get("source_type") != "platform":
            continue
        match = QUOTE_HOURS_RE.search(ev.get("quote") or "")
        if not match:
            continue
        periods, closed = parse_hours(match.group(1))
        if periods and not closed:
            return periods
    return None


def plan_migration(old_data, current_data, reparse=False):
    """对旧 dump 的每家店给出迁移后的 hours，与当前数据比较并列出差异。"""
    current = {s["id"]: s for s in current_data.get("shops", [])}
    plan, diffs = {}, []
    for shop in old_data.get("shops", []):
        if not shop.get("hours") or shop["id"] not in current:
            continue
        before = current[shop["id"]].get("hours")
        after = convert_legacy_hours(shop["hours"])
        source = "legacy_rotate"
        if reparse and after != before:
            reparsed = reparse_shop_hours(shop, old_data)
            if reparsed is not None and reparsed != after:
                after, source = reparsed, "quote_reparse"
        plan[shop["id"]] = after
        if after != before:
            diffs.append({"id": shop["id"], "name": shop.get("name"),
                          "before": before, "after": after, "source": source})
    return plan, diffs


def _describe(diffs):
    for diff in diffs:
        before = [(p["days"], p["open"], p["close"]) for p in diff["before"] or []]
        after = [(p["days"], p["open"], p["close"]) for p in diff["after"] or []]
        print(f"  {diff['id']} {diff['name']} [{diff['source']}]: {before} -> {after}")


def main(argv=None):
    parser = argparse.ArgumentParser(description="迁移 hours.days：旧 JS 口径 → Python weekday")
    parser.add_argument("--source-dump", type=Path, required=True, help="旧口径的 JSON 数据（如 git 历史里的 candidates.json）")
    parser.add_argument("--data", type=Path, default=ROOT / "data" / "candidates.json", help="当前数据（对比/写回目标）")
    parser.add_argument("--reparse", action="store_true", help="对仍不一致的店按平台 hours 证据 quote 重新解析")
    parser.add_argument("--in-place", action="store_true", help="把迁移后的 hours 写回 --data；缺省只打印差异")
    parser.add_argument("--dry-run", action="store_true", help="只打印差异，不写文件（与缺省一致，显式写出更清楚）")
    args = parser.parse_args(argv)
    if args.dry_run and args.in_place:
        parser.error("--dry-run 与 --in-place 不能同时使用")

    old_data = json.loads(args.source_dump.read_text(encoding="utf-8"))
    current = json.loads(args.data.read_text(encoding="utf-8"))
    plan, diffs = plan_migration(old_data, current, reparse=args.reparse)
    print(f"旧 dump 换算（{'quote 重解析' if args.reparse else '仅编号旋转'}）："
          f"{len(plan)} 家可比对，{len(diffs)} 家与当前数据不同")
    _describe(diffs)
    if not args.in_place:
        print("dry-run：未写文件；加 --in-place 写回", args.data)
        return 0

    by_id = {s["id"]: s for s in current.get("shops", [])}
    for shop_id, hours in plan.items():
        by_id[shop_id]["hours"] = hours
    errors = validate_dataset(current)
    if errors:
        for err in errors:
            print("INVALID:", err)
        return 1
    args.data.write_text(json.dumps(current, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已写回 {args.data}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
