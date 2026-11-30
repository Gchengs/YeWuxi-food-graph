"""`app/geo.py` 的坐标与圆心单测。

定位方式（手动选点／浏览器自动定位）不同，最终都落到同一套圆心与距离口径；
这些断言就是"两种模式最终产出同一个 center"的底线保障。
"""
import unittest

from app.geo import (gcj02_to_wgs84, haversine_m, out_of_china,
                     travel_minutes, wgs84_to_gcj02, weighted_centroid)

WUXI_WGS84 = (120.3119, 31.4912)   # 无锡中山路一带
POLICY = {'travel_modes': {'walk': 70, 'bike': 250, 'transit': 400, 'car': 600}}


class GeoTests(unittest.TestCase):
    def test_wuxi_offset_is_plausible(self):
        # 无锡一带 WGS84↔GCJ-02 偏差约 400—500 m，方向随经纬变化，不假设固定象限
        glng, glat = wgs84_to_gcj02(*WUXI_WGS84)
        self.assertNotEqual((glng, glat), WUXI_WGS84)
        shift = haversine_m(WUXI_WGS84[0], WUXI_WGS84[1], glng, glat)
        self.assertGreater(shift, 200)
        self.assertLess(shift, 800)

    def test_roundtrip_under_one_metre(self):
        glng, glat = wgs84_to_gcj02(*WUXI_WGS84)
        wlng, wlat = gcj02_to_wgs84(glng, glat)
        self.assertLess(haversine_m(wlng, wlat, *WUXI_WGS84), 1.0)

    def test_outside_china_is_identity(self):
        self.assertTrue(out_of_china(2.35, 48.85))
        self.assertEqual(wgs84_to_gcj02(2.35, 48.85), (2.35, 48.85))

    def test_haversine_known_pair(self):
        # 清名桥—崇安寺约 2.4 km，量级断言，避免把球面公式写反
        d = haversine_m(120.3164, 31.5591, 120.3049, 31.5796)
        self.assertGreater(d, 2000)
        self.assertLess(d, 3000)

    def test_travel_modes_differ(self):
        d = 6000.0
        self.assertGreater(travel_minutes(d, 'walk', POLICY), travel_minutes(d, 'bike', POLICY))
        self.assertGreater(travel_minutes(d, 'bike', POLICY), travel_minutes(d, 'car', POLICY))
        with self.assertRaises(ValueError):
            travel_minutes(d, 'teleport', POLICY)
        with self.assertRaises(ValueError):
            travel_minutes(-1, 'walk', POLICY)

    def test_centroid_ignores_low_ratings(self):
        pts = [{'lng': 120.30, 'lat': 31.56, 'rating': 4.8},
               {'lng': 120.32, 'lat': 31.58, 'rating': 2.9}]
        lng, lat = weighted_centroid(pts)
        self.assertAlmostEqual(lng, 120.30, places=4)
        self.assertAlmostEqual(lat, 31.56, places=4)

    def test_centroid_falls_back_to_equal_weight(self):
        pts = [{'lng': 120.30, 'lat': 31.56}, {'lng': 120.32, 'lat': 31.58}]
        lng, lat = weighted_centroid(pts)
        self.assertAlmostEqual(lng, 120.31, places=4)
        self.assertAlmostEqual(lat, 31.57, places=4)
        self.assertIsNone(weighted_centroid([]))


if __name__ == '__main__':
    unittest.main()
