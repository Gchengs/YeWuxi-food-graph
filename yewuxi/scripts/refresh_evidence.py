"""实时刷新：重抓高德 POI，把营业时段/评分/停业状态写回证据，重算证据有效期。

每次运行做四件事：
1. 重新拉取两片区 around 检索（餐饮），按店名或 60 m 就近匹配到已收录店铺；
2. 用最新 opentime2 覆盖该店 hours 证据的 quote、observed_at，过期时间设为 7 天后，
   并同步重解析店铺的 `hours` 结构（复用 `build_from_amap.parse_hours`，仅平台证据店）；
3. 高德标"全天关闭"的店置 temporarily_closed=true，恢复营业的置回 false；
4. 调用 promote_level 的阶梯重排逻辑（外部调用），让等级跟着口碑与停业状态走。

用法：
    python scripts/refresh_evidence.py            # 刷新并重排
    python scripts/refresh_evidence.py --no-ladder
    python scripts/refresh_evidence.py --ttl 3    # 证据只活 3 天
"""
from __future__ import annotations

import argparse
import difflib
import json
import math
import os
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.storage import validate_dataset  # noqa: E402
from scripts.build_from_amap import parse_hours  # noqa: E402

CST = timezone(timedelta(hours=8))
CENTERS = {"A": (120.31598, 31.5574), "B": (120.305212, 31.572528)}
BASE = "https://restapi.amap.com/v3/place/around"


def norm(text):
    """去括号内容与标点：'王兴记（中山路总店）' 与 '王兴记(中山路店)' 归一为 '王兴记'。"""
    text = re.sub(r"[（(][^）)]*[）)]", "", text or "")
    return re.sub(r"[\s·・\-—、,，.。/]", "", text)


SUFFIX = re.compile(r"(总店|分店|旗舰店|老店|店)$")

# 人工确认过的改名/别名映射：本地名 -> 高德现用名
ALIAS = {
    "新万鑫银丝面·蟹宴馆": "新万鑫银丝面·非遗无锡味",
    "老牛窝里": "老牛窝里总店",
}


def best_match(name, pois):
    """只认同名或高度相似的名字；不做"最近的店"兜底，避免把别家的营业状态套上来。"""
    for local, remote in ALIAS.items():
        if norm(local) == norm(name):
            name = remote
            break
    key = norm(name)
    if not key:
        return None
    key_trim = SUFFIX.sub("", key)
    exact = [p for p in pois if norm(p.get("name")) == key]
    if exact:
        return exact[0]
    trimmed = [p for p in pois if key_trim and SUFFIX.sub("", norm(p.get("name"))) == key_trim] if key_trim else []
    if trimmed:
        return trimmed[0]
    scored = []
    for poi in pois:
        other = norm(poi.get("name"))
        if not other:
            continue
        ratio = difflib.SequenceMatcher(None, key_trim, SUFFIX.sub("", other)).ratio()
        if ratio >= 0.82:
            scored.append((ratio, poi))
    return max(scored, key=lambda pair: pair[0])[1] if scored else None


def km(lng1, lat1, lng2, lat2):
    dx = (lng1 - lng2) * 111.32 * math.cos(math.radians((lat1 + lat2) / 2))
    dy = (lat1 - lat2) * 110.57
    return math.hypot(dx, dy)


def pull(key, pages=6, radius=1500):
    pois = {}
    for lng, lat in CENTERS.values():
        for page in range(1, pages + 1):
            query = urllib.parse.urlencode({
                "key": key, "location": f"{lng},{lat}", "types": "050000", "radius": radius,
                "offset": 25, "page": page, "extensions": "all", "sortrule": "weight"})
            with urllib.request.urlopen(f"{BASE}?{query}", timeout=25) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            batch = data.get("pois") or []
            for poi in batch:
                pois[poi.get("id") or poi.get("name")] = poi
            if len(batch) < 25:
                break
    return list(pois.values())


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--key", default=os.environ.get("AMAP_MAPS_API_KEY"))
    parser.add_argument("--path", type=Path, default=ROOT / "data" / "candidates.json")
    parser.add_argument("--ttl", type=float, default=7)
    parser.add_argument("--no-ladder", action="store_true")
    args = parser.parse_args(argv)
    if not args.key:
        local = ROOT / "data" / ".amap_key"
        args.key = local.read_text(encoding="utf-8").strip() if local.exists() else None
    if not args.key:
        parser.error("缺少 key（--key、AMAP_MAPS_API_KEY 或 data/.amap_key）")

    now = datetime.now(CST).replace(microsecond=0)
    expires = (now + timedelta(days=args.ttl)).isoformat()
    data = json.loads(args.path.read_text(encoding="utf-8"))
    pois = pull(args.key)
    print(f"抓取 {len(pois)} 条 POI @ {now.isoformat()}")

    matched, reopened, closed, changed, missed = 0, 0, 0, 0, []
    hours_synced = 0
    by_ev = {e["id"]: e for e in data["evidence"]}
    for shop in data["shops"]:
        cand = best_match(shop["name"], pois)
        coords = _parse(cand) if cand is not None else None
        if cand is not None and (coords is None or km(shop["lng"], shop["lat"], *coords) * 1000 > 300):
            cand = None  # 同名但相距 300 m 以上（或坐标缺失），视为别家分店，宁可不更新
        if cand is None:
            missed.append(shop["name"])
            continue
        matched += 1
        biz = cand.get("biz_ext") if isinstance(cand.get("biz_ext"), dict) else {}
        raw_hours = biz.get("opentime2") if isinstance(biz.get("opentime2"), str) and biz.get("opentime2").strip() else "未返回"
        rating = None
        try:
            parsed_rating = float(biz.get("rating"))
            if math.isfinite(parsed_rating) and 0 < parsed_rating <= 5:
                rating = parsed_rating
        except (TypeError, ValueError):
            pass
        if rating is not None:
            shop["rating"] = round(rating, 1)
        tel = cand.get("tel")
        if isinstance(tel, list):
            tel = next((t for t in tel if isinstance(t, str) and t.strip()), "未返回")
        elif not isinstance(tel, str) or not tel.strip() or tel.strip() == "[]":
            tel = "未返回"
        address = cand.get("address")
        address = address if isinstance(address, str) and address.strip() else "未返回"
        is_closed = "全天关闭" in raw_hours
        if is_closed and not shop["temporarily_closed"]:
            shop["temporarily_closed"] = True
            closed += 1
        elif not is_closed and shop["temporarily_closed"]:
            shop["temporarily_closed"] = False
            reopened += 1
        platform_hours_refreshed = False
        for eid in shop["evidence_ids"]:
            ev = by_ev.get(eid)
            # 只刷新平台来源的 hours 证据：官方/电话核验过的证据不能被高德快照覆盖口径与有效期
            if not ev or ev["field"] != "hours" or ev.get("source_type") != "platform":
                continue
            new_quote = (
                        f"高德 POI 刷新（{now:%Y-%m-%d %H:%M}）：营业时间 {raw_hours}；"
                        f"电话 {tel}；"
                        f"评分 {rating if rating is not None else '无'}；地址 {address}。平台快照，非实时。")
            if ev["quote"] != new_quote:
                changed += 1
            ev["quote"] = new_quote
            ev["observed_at"] = now.isoformat()
            ev["expires_at"] = expires
            ev["result"] = "closed" if is_closed else "supports"
            platform_hours_refreshed = True
        # quote 换了新时段，店铺上的 hours 结构也要跟着重解析，避免「证据文字是新时段、hours 是旧结构」。
        # 仅在平台证据确实被刷新且不是全天关闭时进行；解析失败/未返回时保留原结构。
        if platform_hours_refreshed and not is_closed:
            periods, closed_text = parse_hours(raw_hours)
            if periods and not closed_text and shop.get("hours") != periods:
                shop["hours"] = periods
                hours_synced += 1

    print(f"匹配 {matched} 家；新增停业 {closed}，恢复营业 {reopened}，时段/状态文字变化 {changed}，"
          f"hours 结构同步 {hours_synced}，未匹配 {len(missed)}")
    if missed:
        print("  未匹配：" + "、".join(missed[:8]))

    errors = validate_dataset(data)
    if errors:
        for err in errors:
            print("INVALID:", err)
        return 1
    args.path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if not args.no_ladder:
        from scripts.promote_level import main as ladder  # 复用同一套重排规则
        rc = ladder(["--path", str(args.path)])
        if rc:
            return rc
    return 0


def _parse(poi):
    loc = poi.get("location") if isinstance(poi, dict) else None
    if not isinstance(loc, str) or "," not in loc:
        return None
    try:
        lng, lat = (float(x) for x in loc.split(",")[:2])
    except ValueError:
        return None
    return (lng, lat) if math.isfinite(lng) and math.isfinite(lat) else None


if __name__ == "__main__":
    raise SystemExit(main())
