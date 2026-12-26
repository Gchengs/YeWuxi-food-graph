"""Content-only hotel cards and shareable routes.

The gallery is built from the real candidate snapshot (``data/candidates.json``),
not from the frozen recommendation dataset. Hotel links are the collected
official/OTA links; nearby shops keep their A/B label and are never promoted
into the audited recommendation flow.
"""
import json
from functools import lru_cache
from math import asin, ceil, cos, radians, sin, sqrt
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CANDIDATES = ROOT / "data" / "candidates.json"
WALK_FACTOR = 1.3
WALK_SPEED = 70
RADIUS_M = 1000
LATE_FROM = 22 * 60 + 30
STAY_MIN = 20
START_MIN = 22 * 60 + 30
EXCLUDED_WORDS = ("酒店", "宾馆", "民宿", "公寓", "客栈", "旅馆")
ANCHORS = ("H03", "H02")
ROUTE_SUFFIX = ("放下行李的一小时", "深夜到站的一小时")

DISCLAIMER = (
    "酒店卡来自 2026-11-30 的真实采集候选数据：酒店链接为公开预订页，"
    "价格为观察日单一『起价』，不是实时房态或最低价；周边夜宵按直线距离×1.3 "
    "换算步行估算，非导航；B 级店铺仅展示，不进入推荐排序；营业信息非实时，出发前请再确认。"
)


def _minutes(value):
    hour, minute = map(int, str(value).split(":"))
    return hour * 60 + minute


def _is_food(shop):
    if any(word in shop.get("category", "") for word in EXCLUDED_WORDS):
        return False
    name = shop.get("name", "")
    return not any(word in name for word in ("酒店", "大堂"))


def _open_late(shop):
    for period in shop.get("hours", []):
        start, close = _minutes(period["open"]), _minutes(period["close"])
        if close < start or close >= LATE_FROM:
            return True
    return False


def _distance_m(a, b):
    lat1, lat2 = radians(a["lat"]), radians(b["lat"])
    dlat = lat2 - lat1
    dlng = radians(b["lng"] - a["lng"])
    x = sin(dlat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(dlng / 2) ** 2
    return 6371000 * 2 * asin(min(1, sqrt(x)))


def _walk(a, b):
    straight = _distance_m(a, b)
    estimated = straight * WALK_FACTOR
    return round(straight), ceil(estimated), ceil(estimated / WALK_SPEED)


def _clock(total):
    total %= 24 * 60
    return f"{total // 60:02d}:{total % 60:02d}"


def _nearby_item(hotel, shop):
    straight, _, walk_min = _walk(hotel, shop)
    return {
        "id": shop["id"],
        "name": shop["name"],
        "category": shop.get("category", "类别待核验"),
        "avg_price": shop.get("avg_price"),
        "signature_dishes": (shop.get("signature_dishes") or [])[:2],
        "distance_m": straight,
        "walk_min": walk_min,
        "open_late": _open_late(shop),
        "hours_label": shop.get("hours_label") or "营业时间待核验",
        "data_level": shop.get("data_level", "B"),
    }


def _rank_nearby(hotel, shops):
    ranked = []
    for shop in shops:
        straight, estimated, walk_min = _walk(hotel, shop)
        if estimated > RADIUS_M:
            continue
        ranked.append((walk_min, straight, shop))
    ranked.sort(key=lambda row: (row[0], row[1], row[2]["id"]))
    items = [_nearby_item(hotel, shop) for _, _, shop in ranked]
    chosen = [item for item in items if item["open_late"]][:3]
    if len(chosen) < 3:
        seen = {item["id"] for item in chosen}
        for item in items:
            if item["id"] not in seen:
                chosen.append(item)
                seen.add(item["id"])
            if len(chosen) == 3:
                break
    return chosen, len(items)


def _stop(entity, kind, arrival, departure, walk_min, distance_m, stay):
    return {
        "type": kind,
        "id": entity["id"],
        "name": entity["name"],
        "arrival": _clock(arrival),
        "departure": _clock(departure),
        "walk_min": walk_min,
        "distance_m": distance_m,
        "stay_min": stay,
    }


def _plan_route(hotel, shops, title, route_id):
    late_food = []
    for shop in shops:
        straight, estimated, walk_min = _walk(hotel, shop)
        if estimated <= RADIUS_M and walk_min <= 15 and _open_late(shop):
            late_food.append((shop, straight, walk_min))
    best = None
    for first, first_m, first_walk in late_food:
        for second, second_m, _ in late_food:
            if first["id"] == second["id"]:
                continue
            _, between_walk_m, between_walk = _walk(first, second)
            return_m, return_walk_m, return_walk = _walk(second, hotel)
            if return_walk > 15:
                continue
            total_walk = first_walk + between_walk + return_walk
            total = total_walk + STAY_MIN * 2
            key = (total, total_walk, first["id"], second["id"])
            if best is None or key < best[0]:
                best = (key, first, second, first_m, first_walk, between_walk_m, between_walk,
                        return_m, return_walk_m, return_walk, total, total_walk)
    if best is None:
        return None
    (_, first, second, first_m, first_walk, between_m, between_walk,
     return_m, return_walk_m, return_walk, total, total_walk) = best
    first_arrival = START_MIN + first_walk
    first_departure = first_arrival + STAY_MIN
    second_arrival = first_departure + between_walk
    second_departure = second_arrival + STAY_MIN
    finish = second_departure + return_walk
    stops = [
        _stop(hotel, "hotel", START_MIN, START_MIN, 0, 0, 0),
        _stop(first, "shop", first_arrival, first_departure, first_walk, first_m, STAY_MIN),
        _stop(second, "shop", second_arrival, second_departure, between_walk, between_m, STAY_MIN),
        _stop(hotel, "hotel", finish, finish, return_walk, return_m, 0),
    ]
    cost = sum(int(shop.get("avg_price") or 0) for shop in (first, second))
    lines = [
        f"【夜无锡 · {title}】",
        f"起点与终点：{hotel['name']}",
        *[f"{stop['arrival']} {stop['name']}"
          + (f"（步行约 {stop['walk_min']} 分钟，停留 {stop['stay_min']} 分钟）"
             if stop["type"] == "shop" else "") for stop in stops[1:-1]],
        f"{_clock(finish)} 回到 {hotel['name']}",
        f"全程约 {total} 分钟 · 步行约 {total_walk} 分钟 · 人均约 ¥{cost}",
        "距离为直线×1.3 估算，非导航；营业与价格非实时，不做绝对排名。",
    ]
    return {
        "id": route_id,
        "title": title,
        "hotel_id": hotel["id"],
        "hotel_name": hotel["name"],
        "area_name": hotel["area_name"],
        "stops": stops,
        "total_minutes": total,
        "total_walk_min": total_walk,
        "estimated_cost": cost,
        "share_text": "\n".join(lines),
    }


@lru_cache(maxsize=1)
def content_cards(path=None):
    data = json.loads(Path(path or CANDIDATES).read_text(encoding="utf-8"))
    areas = {area["id"]: area["name"] for area in data["areas"]}
    shops = [shop for shop in data["shops"] if _is_food(shop) and not shop.get("duplicate_of")]
    hotels = []
    by_id = {}
    for hotel in data["hotels"]:
        nearby, nearby_total = _rank_nearby(hotel, shops)
        card = {
            "id": hotel["id"],
            "name": hotel["name"],
            "area_id": hotel["area_id"],
            "area_name": areas.get(hotel["area_id"], "片区待核验"),
            "address": hotel.get("address") or "地址待核验",
            "lng": hotel["lng"],
            "lat": hotel["lat"],
            "price_min": hotel.get("price_min"),
            "price_max": hotel.get("price_max"),
            "price_date": hotel.get("price_date") or "日期待核验",
            "booking_url": hotel.get("booking_url"),
            "disclosure": hotel.get("disclosure") or "价格与房态以预订页为准。",
            "nearby": nearby,
            "nearby_total": nearby_total,
        }
        hotels.append(card)
        by_id[card["id"]] = card
    routes = []
    for index, hotel_id in enumerate(ANCHORS):
        hotel = by_id.get(hotel_id)
        if hotel is None:
            continue
        title = f"{hotel['area_name']} · {ROUTE_SUFFIX[index]}"
        route = _plan_route(hotel, shops, title, f"route-{index + 1}")
        if route:
            routes.append(route)
    # 观测日取真实采集日期：卡片里的「日期待核验」占位会排在 ISO 日期之后，混进来就把观测日盖掉了。
    observed = max((hotel.get("price_date") for hotel in data["hotels"] if hotel.get("price_date")),
                   default="待核验")
    return {
        "mode": "content",
        "observed_at": observed,
        "disclaimer": DISCLAIMER,
        "hotels": hotels,
        "routes": routes,
    }
