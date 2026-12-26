"""夜间核验档 A：按公示时段自动推算 22:30 应营业状态。

只读 data/candidates.json，不修改主数据；输出到 data/night_check/<date>/：
  night_check.csv   SOP §6 八列（check_method=platform_hours）
  prep.csv          20 家待核清单（含抽检标记、截图命名）
  screenshots.csv   截图清单（档 B 用）
  shots/            截图目录
  meta.json         本次生成参数与口径说明

口径：result 只表示「公示口径」，不证明当晚真的开门。signal_detail 必须带
「自动推算，未做当晚实况」。

用法：
    python scripts/night_check_prep.py --date 2026-12-04
    python scripts/night_check_prep.py --date 2026-12-04 --verify
    python scripts/night_check_prep.py --date 2026-12-04 --verify --require-shots
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CST = timezone(timedelta(hours=8))
AT = "22:30"
FIELDS = ["shop_id", "check_date", "check_method", "announced_close",
          "late_signal", "signal_detail", "result", "evidence_id"]
PREP_FIELDS = ["序号", "shop_id", "店名", "片区", "等级", "评分", "周五公示",
               "公示打烊", "应营业", "截图文件名", "人工抽检", "备注"]
SHOT_FIELDS = ["shop_id", "预期文件名", "状态"]
# (层名, 打烊分钟下界, 上界, 名额)：late ≥23:30（含次日打烊 >1440）；boundary 22:00—23:29；early <22:00
STRATA = [("late", 23 * 60 + 30, 36 * 60, 10),
          ("boundary", 22 * 60, 23 * 60 + 29, 8),
          ("early", 0, 22 * 60 - 1, 2)]


def parse_hhmm(text, close=False):
    """HH:MM -> 分钟；close 位置的 00:00 视为 24:00。"""
    hour, minute = (int(part) for part in str(text).split(":")[:2])
    if close and hour == 0 and minute == 0:
        return 24 * 60
    return hour * 60 + minute


def fmt_minutes(minutes):
    if minutes is None:
        return ""
    if minutes == 24 * 60:
        return "24:00"
    if minutes > 24 * 60:
        return f"次日{(minutes - 24 * 60) // 60:02d}:{minutes % 60:02d}"
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def close_minutes(hours):
    # 跨夜时段（如 18:00-02:00）的打烊点要加上 24h，否则会排在 20:00 之前、落进 early 层
    values = []
    for h in hours or []:
        if not h.get("close"):
            continue
        start = parse_hhmm(h["open"]) if h.get("open") else 0
        end = parse_hhmm(h["close"], close=True)
        if end <= start:
            end += 24 * 60
        values.append(end)
    return max(values) if values else None


def windows_for(hours, weekday):
    """取指定星期几的营业窗口 [(open, end), ...]；跨夜 end > 24*60，凌晨段由 is_open_at 用前一日窗口判断。"""
    windows = []
    for h in hours or []:
        if weekday not in (h.get("days") or []):
            continue
        start = parse_hhmm(h["open"])
        end = parse_hhmm(h["close"], close=True)
        if end <= start:
            end += 24 * 60
        windows.append((start, end))
    return windows


def is_open_at(hours, weekday, at_minutes):
    for start, end in windows_for(hours, weekday):
        if start <= at_minutes < min(end, 24 * 60):
            return True
    previous = (weekday - 1) % 7
    for _, end in windows_for(hours, previous):
        if end > 24 * 60 and at_minutes < end - 24 * 60:
            return True
    return False


def select_shops(shops, limit):
    """分层抽样：晚打烊 10 + 边界 8 + 早打烊 2，层内按 A/B 片区交替取。"""
    pools = {name: [] for name, _, _, _ in STRATA}
    leftovers = []
    for shop in shops:
        if shop.get("data_level") not in ("A", "B") or shop.get("temporarily_closed"):
            continue
        close = close_minutes(shop.get("hours"))
        if close is None:
            leftovers.append(shop)
            continue
        for name, low, high, _ in STRATA:
            if low <= close <= high:
                pools[name].append(shop)
                break
        else:
            leftovers.append(shop)
    for pool in pools.values():
        pool.sort(key=lambda s: (-(close_minutes(s.get("hours")) or 0),
                                 -(s.get("rating") or 0), s["id"]))

    picked = []
    for name, _, _, quota in STRATA:
        picked.extend(pick_balanced(pools[name], quota))
    if len(picked) < limit:
        rest = leftovers + [s for name in pools for s in pools[name] if s not in picked]
        rest.sort(key=lambda s: (-(close_minutes(s.get("hours")) or 0),
                                 -(s.get("rating") or 0), s["id"]))
        picked.extend(rest[:limit - len(picked)])
    return picked[:limit]


def pick_balanced(pool, quota):
    picked, rest = [], list(pool)
    while len(picked) < quota and rest:
        area_a = sum(1 for s in picked if s["area_id"] == "A")
        area_b = len(picked) - area_a
        prefer = "A" if area_a <= area_b else "B"
        index = next((i for i, s in enumerate(rest) if s["area_id"] == prefer), 0)
        picked.append(rest.pop(index))
    return picked


def latest_hours_evidence(shop, evidence):
    items = [e for e in evidence
             if e.get("target_id") == shop["id"] and e.get("field") == "hours"
             and e.get("result") == "supports"]
    if not items:
        return None
    return max(items, key=lambda e: e.get("observed_at") or "")


def classify(shop, weekday):
    if shop.get("temporarily_closed"):
        return "不营业", "no", "高德标记全天关闭"
    hours = shop.get("hours") or []
    if not hours:
        return "不确定", "unknown", "无公示时段"
    if is_open_at(hours, weekday, parse_hhmm(AT)):
        return "营业", "yes", f"公示覆盖 {AT}"
    return "不确定", "no", f"公示不含 {AT}"


def build_rows(shops, evidence, areas, check_date, weekday):
    rows = []
    for shop in shops:
        result, late_signal, reason = classify(shop, weekday)
        ev = latest_hours_evidence(shop, evidence)
        windows = windows_for(shop.get("hours"), weekday)
        window_text = "、".join(f"{fmt_minutes(a)}—{fmt_minutes(b)}" for a, b in windows) or "无"
        observed = (ev or {}).get("observed_at") or ""
        rows.append({
            "shop_id": shop["id"],
            "check_date": check_date,
            "check_method": "platform_hours",
            "announced_close": fmt_minutes(close_minutes(shop.get("hours"))),
            "late_signal": late_signal,
            "signal_detail": (f"高德｜-｜{observed}｜-｜公示 {window_text}；"
                              f"{reason}（自动推算，未做当晚实况）｜-"),
            "result": result,
            "evidence_id": (ev or {}).get("id", ""),
            "_name": shop["name"],
            "_area": areas.get(shop["area_id"], shop["area_id"]),
            "_level": shop["data_level"],
            "_rating": shop.get("rating"),
            "_close": close_minutes(shop.get("hours")),
            "_window": window_text,
        })
    return rows


def pick_spot_checks(rows):
    """人工抽检 2 家：最晚打烊的「营业」+ 最接近 22:30 的「不确定」边界店。"""
    opened = [r for r in rows if r["result"] == "营业" and r["_close"] is not None]
    boundary = [r for r in rows if r["result"] == "不确定" and r["_close"] is not None
                and r["_close"] < parse_hhmm(AT)]
    picks = []
    if opened:
        picks.append(max(opened, key=lambda r: r["_close"]))
    if boundary:
        picks.append(max(boundary, key=lambda r: r["_close"]))
    elif [r for r in rows if r["result"] == "不确定"]:
        picks.append([r for r in rows if r["result"] == "不确定"][0])
    return {r["shop_id"] for r in picks}


def write_csv(path, fields, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def generate(args):
    check_date = datetime.strptime(args.date, "%Y-%m-%d").date()
    weekday = check_date.weekday()  # 周一=0
    data = json.loads(args.path.read_text(encoding="utf-8"))
    areas = {a["id"]: a["name"] for a in data.get("areas", [])}
    exclude = set()
    if args.exclude_from:
        with args.exclude_from.open(encoding="utf-8-sig", newline="") as handle:
            exclude = {row["shop_id"] for row in csv.DictReader(handle)}
    shops = select_shops([s for s in data["shops"] if s["id"] not in exclude], args.limit)
    if len(shops) < args.limit:
        print(f"候选不足：只选出 {len(shops)} 家，目标 {args.limit} 家", file=sys.stderr)
    rows = build_rows(shops, data.get("evidence", []), areas, args.date, weekday)
    spot = pick_spot_checks(rows)
    ymd = args.date.replace("-", "")

    out = args.out or ROOT / "data" / "night_check" / args.date
    if (out / "night_check.csv").exists() and not args.force:
        print(f"{out / 'night_check.csv'} 已存在，加 --force 覆盖", file=sys.stderr)
        return 1
    (out / "shots").mkdir(parents=True, exist_ok=True)

    write_csv(out / "night_check.csv", FIELDS, rows)
    prep = []
    shots = []
    for index, row in enumerate(rows, 1):
        filename = f"{row['shop_id']}_{ymd}_2230.png"
        prep.append({
            "序号": index,
            "shop_id": row["shop_id"],
            "店名": row["_name"],
            "片区": row["_area"],
            "等级": row["_level"],
            "评分": row["_rating"],
            "周五公示": row["_window"],
            "公示打烊": row["announced_close"],
            "应营业": row["result"],
            "截图文件名": filename,
            "人工抽检": "是" if row["shop_id"] in spot else "",
            "备注": "公示口径，未做当晚实况",
        })
        shots.append({"shop_id": row["shop_id"], "预期文件名": filename, "状态": "待截图"})
    write_csv(out / "prep.csv", PREP_FIELDS, prep)
    write_csv(out / "screenshots.csv", SHOT_FIELDS, shots)

    meta = {
        "date": args.date,
        "weekday": weekday,
        "at": AT,
        "limit": args.limit,
        "rows": len(rows),
        "generated_at": datetime.now(CST).replace(microsecond=0).isoformat(),
        "source": str(args.path),
        "method": "platform_hours",
        "excluded_from": str(args.exclude_from) if args.exclude_from else None,
        "excluded_shops": len(exclude),
        "note": "按高德公示时段自动推算；result=营业 仅代表公示口径，不证明当晚真实开门。",
        "evidence_note": "evidence_id 复用现有 hours 证据（field=hours）；未新增 field=night 记录。",
        "spot_checks": sorted(spot),
    }
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
                                   encoding="utf-8")

    counts = {key: sum(1 for r in rows if r["result"] == key) for key in ("营业", "不确定", "不营业")}
    print(f"生成 {len(rows)} 家 → {out}")
    print("营业（公示）{营业} / 不确定 {不确定} / 不营业 {不营业}".format(**counts))
    print("人工抽检：" + ("、".join(sorted(spot)) or "无"))
    return 0


def verify(args):
    out = args.out or ROOT / "data" / "night_check" / args.date
    meta_path = out / "meta.json"
    csv_path = out / "night_check.csv"
    if not csv_path.exists():
        print(f"缺少 {csv_path}", file=sys.stderr)
        return 1
    with csv_path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    errors = []
    if not rows:
        errors.append("night_check.csv 为空")
    elif list(rows[0].keys()) != FIELDS:
        errors.append(f"表头应为 {FIELDS}")
    if len(rows) != args.limit:
        errors.append(f"行数 {len(rows)} ≠ {args.limit}")
    ids = [r["shop_id"] for r in rows]
    if len(ids) != len(set(ids)):
        errors.append("shop_id 有重复")
    for row in rows:
        if row["result"] not in ("营业", "不确定", "不营业"):
            errors.append(f"{row['shop_id']}: result={row['result']} 不在枚举内")
        if row["check_date"] != args.date:
            errors.append(f"{row['shop_id']}: check_date={row['check_date']}")
        if not row["signal_detail"]:
            errors.append(f"{row['shop_id']}: signal_detail 为空")
        elif "未做当晚实况" not in row["signal_detail"]:
            errors.append(f"{row['shop_id']}: signal_detail 缺少口径声明")
    if meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if meta.get("rows") != len(rows):
            errors.append(f"meta.rows={meta.get('rows')} ≠ 实际 {len(rows)}")
        if set(meta.get("spot_checks", [])) - set(ids):
            errors.append("meta.spot_checks 有不在表内的 shop_id")

    missing = []
    if args.require_shots:
        ymd = args.date.replace("-", "")
        for row in rows:
            if not list((out / "shots").glob(f"{row['shop_id']}_{ymd}_*.png")):
                missing.append(row["shop_id"])
        if missing:
            errors.append(f"缺截图 {len(missing)} 家：" + "、".join(missing[:8]))

    if errors:
        print("FAIL")
        for err in errors:
            print(" -", err)
        return 1
    print(f"PASS：{len(rows)} 行；截图" + ("齐全" if args.require_shots else "未校验"))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="夜间核验档 A：公示时段自动推算")
    parser.add_argument("--date", default="2026-12-04", help="核验日期 YYYY-MM-DD")
    parser.add_argument("--limit", type=int, default=20, help="店铺数，默认 20")
    parser.add_argument("--path", type=Path, default=ROOT / "data" / "candidates.json")
    parser.add_argument("--exclude-from", type=Path, default=None,
                        help="读取已有 night_check.csv 的 shop_id 并排除，避免第二轮与首轮重复")
    parser.add_argument("--out", type=Path, default=None, help="输出目录")
    parser.add_argument("--verify", action="store_true", help="校验已生成结果")
    parser.add_argument("--require-shots", action="store_true", help="同时校验截图（档 B）")
    parser.add_argument("--force", action="store_true", help="覆盖已有输出")
    args = parser.parse_args(argv)
    if args.verify:
        return verify(args)
    return generate(args)


if __name__ == "__main__":
    raise SystemExit(main())
