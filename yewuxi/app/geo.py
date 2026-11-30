"""坐标系与圆心计算：为「地图选点 + 半径排名」预留的纯函数层。

当前主流程（`hotel_id` 为原点）不调用本模块，行为不变；本模块只提供
`docs/待实现-选点半径排名.md` 第 3 节里点名的三件事：

1. `wgs84_to_gcj02()`：浏览器 `navigator.geolocation` 给的是 WGS84，入库口径是
   GCJ-02，无锡一带直接混用会有 400 m 级偏差，必须显式转换。
2. `haversine_m()`：球面直线距离，用于半径筛选；仍然不是导航距离。
3. `weighted_centroid()`：20 km 视野圆的热力重心，按评分加权，随数据重算，不写死。

全部为纯函数，无 I/O、无全局状态，可单独对拍。
"""
from __future__ import annotations

from math import asin, cos, floor, radians, sin, sqrt

# GCJ-02 偏移算法常量（国家测绘局公开的非线性加密参数）
_A = 6378245.0
_EE = 0.00669342162296594323
_X_PI = 3.14159265358979324 * 3000.0 / 180.0

EARTH_RADIUS_M = 6371008.8


def out_of_china(lng: float, lat: float) -> bool:
    """粗略判定是否在中国境外；境外不做 GCJ-02 偏移。"""
    return not (73.66 < lng < 135.05 and 3.86 < lat < 53.55)


def _transform_lat(x: float, y: float) -> float:
    ret = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * sqrt(abs(x))
    ret += (20.0 * sin(6.0 * x * 3.141592653589793) + 20.0 * sin(2.0 * x * 3.141592653589793)) * 2.0 / 3.0
    ret += (20.0 * sin(y * 3.141592653589793) + 40.0 * sin(y / 3.0 * 3.141592653589793)) * 2.0 / 3.0
    ret += (160.0 * sin(y / 12.0 * 3.141592653589793) + 320 * sin(y * 3.141592653589793 / 30.0)) * 2.0 / 3.0
    return ret


def _transform_lng(x: float, y: float) -> float:
    ret = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * sqrt(abs(x))
    ret += (20.0 * sin(6.0 * x * 3.141592653589793) + 20.0 * sin(2.0 * x * 3.141592653589793)) * 2.0 / 3.0
    ret += (20.0 * sin(x * 3.141592653589793) + 40.0 * sin(x / 3.0 * 3.141592653589793)) * 2.0 / 3.0
    ret += (150.0 * sin(x / 12.0 * 3.141592653589793) + 300.0 * sin(x / 30.0 * 3.141592653589793)) * 2.0 / 3.0
    return ret


def wgs84_to_gcj02(lng: float, lat: float) -> tuple[float, float]:
    """WGS84（浏览器定位、GPS）→ GCJ-02（高德、本库唯一入库口径）。"""
    if out_of_china(lng, lat):
        return lng, lat
    dlat = _transform_lat(lng - 105.0, lat - 35.0)
    dlng = _transform_lng(lng - 105.0, lat - 35.0)
    radlat = lat / 180.0 * 3.141592653589793
    magic = sin(radlat)
    magic = 1 - _EE * magic * magic
    sqrtmagic = sqrt(magic)
    dlat = (dlat * 180.0) / ((_A * (1 - _EE)) / (magic * sqrtmagic) * 3.141592653589793)
    dlng = (dlng * 180.0) / (_A / sqrtmagic * cos(radlat) * 3.141592653589793)
    return round(lng + dlng, 7), round(lat + dlat, 7)


def gcj02_to_wgs84(lng: float, lat: float) -> tuple[float, float]:
    """GCJ-02 → WGS84（迭代反解，往返误差 <1 m；用于自检与外部坐标对齐）。"""
    if out_of_china(lng, lat):
        return lng, lat
    wlng, wlat = lng, lat
    for _ in range(6):
        glng, glat = wgs84_to_gcj02(wlng, wlat)
        wlng += lng - glng
        wlat += lat - glat
    return round(wlng, 7), round(wlat, 7)


def haversine_m(lng1: float, lat1: float, lng2: float, lat2: float) -> float:
    """两点球面距离（米）。明确是直线距离，不是路径长度。"""
    p1, p2 = radians(lat1), radians(lat2)
    dp = p2 - p1
    dl = radians(lng2 - lng1)
    h = sin(dp / 2) ** 2 + cos(p1) * cos(p2) * sin(dl / 2) ** 2
    return round(2 * EARTH_RADIUS_M * asin(sqrt(h)), 1)


def travel_minutes(distance_m: float, mode: str, policy: dict) -> int:
    """按出行方式估算耗时（分钟，向上取整）。6 km 场景不能再用步行口径。

    `policy['travel_modes']` 为 m/min：walk 70 / bike 250 / transit 400 / car 600。
    未配置时只允许 walk，避免静默套用错误速度。
    """
    if distance_m < 0:
        raise ValueError('距离不能为负')
    modes = policy.get('travel_modes') or {'walk': policy.get('walk_speed_m_per_min', 70)}
    if mode not in modes:
        raise ValueError(f'未知出行方式：{mode}；可选 {sorted(modes)}')
    speed = modes[mode]
    if speed <= 0:
        raise ValueError('出行速度必须为正')
    return max(1, int(floor(distance_m / speed)) + (1 if distance_m % speed else 0))


def weighted_centroid(points, weight_key: str = 'rating', floor: float = 3.0) -> tuple[float, float] | None:
    """热力重心：按 `max(rating - floor, 0)` 加权求质心。

    - 权重要截断到 0 以上，否则 3 分以下的店会反向拖拽圆心；
    - 全部权重为 0 或没有有效评分时退回等权质心；仍无点则返回 None。
    - 圆心随数据变化重算，不写死坐标。
    """
    pts = [p for p in points if isinstance(p.get('lng'), (int, float)) and isinstance(p.get('lat'), (int, float))]
    if not pts:
        return None
    weights = []
    for p in pts:
        w = p.get(weight_key)
        weights.append(max(0.0, float(w) - floor) if isinstance(w, (int, float)) else 0.0)
    total = sum(weights)
    if total <= 0:
        weights, total = [1.0] * len(pts), float(len(pts))
    lng = sum(p['lng'] * w for p, w in zip(pts, weights)) / total
    lat = sum(p['lat'] * w for p, w in zip(pts, weights)) / total
    return round(lng, 6), round(lat, 6)
