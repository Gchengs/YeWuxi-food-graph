import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.schema import SCHEMA_VERSION
from app.storage import validate_dataset
from scripts import backfill_rating, build_from_amap, extract_relations, import_amap_poi
from scripts import merge_bulk, promote_level, refresh_evidence
from app.rag import RagIndex, write_index

CST = timezone(timedelta(hours=8))


class PipelineScriptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = json.loads((ROOT / 'data/candidates.json').read_text(encoding='utf-8'))

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)

    def write_json(self, path, obj):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(obj, ensure_ascii=False), encoding='utf-8')

    def test_build_from_amap_parse_hours_weekday_and_slots(self):
        periods, closed = build_from_amap.parse_hours('周一至周五 09:00-21:00')
        self.assertFalse(closed)
        self.assertEqual(periods, [{'days': [0, 1, 2, 3, 4], 'open': '09:00', 'close': '21:00'}])
        self.assertEqual(build_from_amap.parse_hours('周日 10:00-12:00')[0][0]['days'], [6])
        self.assertEqual(build_from_amap.parse_hours('周天 10:00-12:00')[0][0]['days'], [6])

        periods, _ = build_from_amap.parse_hours('周一至周日 11:00-14:00,17:00-23:00')
        self.assertEqual([(p['open'], p['close']) for p in periods], [('11:00', '14:00'), ('17:00', '23:00')])
        self.assertTrue(all(p['days'] == [0, 1, 2, 3, 4, 5, 6] for p in periods))

        periods, _ = build_from_amap.parse_hours('周一至周四 10:00-20:00；周五至周日 10:00-23:00')
        self.assertEqual(periods[0]['days'], [0, 1, 2, 3])
        self.assertEqual(periods[1]['days'], [4, 5, 6])

        periods, _ = build_from_amap.parse_hours('周一至周四,周日 10:00-22:00；周五至周六 10:00-22:30')
        self.assertEqual(periods[0]['days'], [0, 1, 2, 3, 6])
        self.assertEqual(periods[1]['days'], [4, 5])

        periods, _ = build_from_amap.parse_hours(
            '周六至周日 10:30-17:30 2026-02-16至2026-02-26 周一至周日 10:30-17:00')
        self.assertEqual(periods, [{'days': [5, 6], 'open': '10:30', 'close': '17:30'}])
        self.assertIsNone(build_from_amap._rating('[]'))
        self.assertEqual(build_from_amap._rating('4.5'), 4.5)

        self.assertEqual(len(build_from_amap.parse_hours('09:00-21:00')[0]), 1)
        self.assertEqual(build_from_amap.parse_hours('09:99-21:00,24:30-02:00,09:00-24:30')[0], [])
        self.assertEqual(build_from_amap.parse_hours('09:00-24:00')[0][0]['close'], '24:00')
        self.assertEqual(build_from_amap.parse_hours('全天关闭'), ([], True))
        self.assertEqual(build_from_amap.parse_hours('周六至周一 18:00-02:00')[0][0]['days'], [0, 5, 6])

    def test_build_from_amap_main_handles_amap_empty_markers_and_ids(self):
        fake_root = self.tmp / 'bfa'
        ds = json.loads(json.dumps(self.base))
        keep = dict(ds['shops'][0], id='S-A101', name='已存在店', area_id='A', lng=120.316, lat=31.557)
        ds['shops'] = [keep]
        ds['evidence'] = [{
            'id': 'EV-S-A101-H', 'target_id': 'S-A101', 'field': 'hours', 'source_type': 'platform',
            'source_url': None, 'source_title': 't', 'observed_at': '2026-12-01T10:00:00+08:00',
            'expires_at': '2026-12-20T10:00:00+08:00', 'result': 'supports', 'quote': 'q', 'is_demo': False,
        }]
        keep['evidence_ids'] = ['EV-S-A101-H']
        ds['relations'] = [{'head_id': 'S-A101', 'head_type': 'shop', 'relation': 'located_in',
                            'tail_id': 'A', 'tail_type': 'area', 'evidence_ids': ['EV-S-A101-H']}]
        ds['hotels'], ds['dishes'] = [], []
        self.write_json(fake_root / 'data' / 'candidates.json', ds)
        raw = {'pois': [
            {'_kind': 'food', 'name': '老王面馆(分店A)', 'location': '120.316,31.557', 'address': [], 'tel': [],
             'type': '餐饮;面馆', 'biz_ext': {'cost': '30', 'rating': '[]', 'opentime2': '周一至周五 11:00-14:00,17:00-21:00'}},
            {'_kind': 'food', 'name': '老王面馆（分店A）', 'location': '120.3161,31.5571', 'type': '餐饮',
             'biz_ext': {'cost': '30', 'rating': '4.8', 'opentime2': '09:00-21:00'}},
            {'_kind': 'food', 'name': '老王面馆二号', 'location': '120.3162,31.5572', 'type': '餐饮', 'tel': '0510-123',
             'biz_ext': {'cost': '40', 'rating': '4.5', 'opentime2': '09:00-21:00'}},
        ]}
        self.write_json(fake_root / 'data' / 'raw' / 'amap_poi.json', raw)
        with mock.patch.object(build_from_amap, 'ROOT', fake_root), \
                contextlib.redirect_stdout(io.StringIO()):
            rc = build_from_amap.main(['--target', '5'])
        self.assertEqual(rc, 0)
        out = json.loads((fake_root / 'data' / 'candidates.json').read_text(encoding='utf-8'))
        self.assertEqual(validate_dataset(out), [])
        new_shops = [s for s in out['shops'] if s['id'] != 'S-A101']
        self.assertEqual(len(new_shops), 2)
        self.assertEqual(len({s['id'] for s in out['shops']}), 3)
        names_norm = [build_from_amap.norm(s['name']) for s in out['shops']]
        self.assertEqual(len(names_norm), len(set(names_norm)))

    def test_import_amap_poi_parsers_and_convert_guards(self):
        self.assertEqual(import_amap_poi.parse_location('abc,def'), (None, None))
        self.assertEqual(import_amap_poi.parse_location('120.31'), (None, None))
        self.assertEqual(import_amap_poi.parse_location('nan,31.5'), (None, None))
        self.assertEqual(import_amap_poi.parse_location('120.314,31.558'), (120.314, 31.558))
        self.assertEqual(import_amap_poi.parse_location('31.558,120.314'), (120.314, 31.558))
        self.assertEqual(import_amap_poi.parse_hours('09:99-20:00,24:30-02:00,09:00-24:30,10:00-10:00'), [])
        self.assertEqual(import_amap_poi.parse_hours('10:00-24:00')[0]['close'], '24:00')

        now = datetime(2026, 12, 20, 12, 0, tzinfo=CST)
        pois = [
            {'name': 'NaN店', 'location': '120.3145,31.558', 'biz_ext': {'cost': 'nan'}},
            {'name': 'Inf店', 'location': '120.3145,31.558', 'biz_ext': {'cost': 'inf'}},
            {'name': '负价格店', 'location': '120.3145,31.558', 'biz_ext': {'cost': '-5'}},
            {'name': '正常店', 'location': '120.3145,31.558', 'address': ['x'], 'tel': ['0510-111', '0510-222'],
             'tag': ['招牌'], 'biz_ext': {'cost': '30', 'opentime2': '10:00-22:00'}},
        ]
        shops, evs, _, skipped = import_amap_poi.convert(pois, now)
        self.assertEqual(len(skipped), 3)
        self.assertEqual(len(shops), 1)
        self.assertIn('0510-111/0510-222', evs[0]['quote'])
        self.assertIn('招牌', shops[0]['signature_dishes'])

    def test_import_amap_poi_merge_is_repeatable_and_uses_current_schema(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(import_amap_poi.selftest(), 0)
        ds_path = self.tmp / 'merge.json'
        self.write_json(ds_path, self.base)
        now = datetime(2026, 12, 20, 12, 0, tzinfo=CST)
        pois = [
            {'name': '新导入测试店甲', 'location': '120.3145,31.558', 'biz_ext': {'cost': '25', 'opentime2': '10:00-22:00'}},
            {'name': self.base['shops'][0]['name'], 'location': '120.3145,31.558', 'biz_ext': {'cost': '25'}},
        ]
        shops, evs, rels, _ = import_amap_poi.convert(pois, now)
        shops[0]['id'] = self.base['shops'][0]['id']
        evs[0]['id'] = f"EV-{shops[0]['id']}-H"
        evs[0]['target_id'] = shops[0]['id']
        rels[0]['head_id'] = shops[0]['id']

        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(import_amap_poi.merge(ds_path, shops, evs, rels), 0)
            first = json.loads(ds_path.read_text(encoding='utf-8'))
            self.assertEqual(import_amap_poi.merge(ds_path, shops, evs, rels), 0)
            second = json.loads(ds_path.read_text(encoding='utf-8'))
        self.assertEqual(first, second)
        self.assertEqual(validate_dataset(second), [])
        self.assertEqual(len(first['shops']), len(self.base['shops']) + 1)

        dump = self.tmp / 'dump.json'
        out = self.tmp / 'sub' / 'shops_from_poi.json'
        self.write_json(dump, pois[:1])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(import_amap_poi.main([str(dump), '--out', str(out)]), 0)
        built = json.loads(out.read_text(encoding='utf-8'))
        self.assertEqual(built['schema_version'], SCHEMA_VERSION)
        self.assertEqual(validate_dataset(built), [])

    def test_merge_bulk_produces_schema_2_and_preserves_near_hotel(self):
        fake_root = self.tmp / 'bulk'
        self.write_json(fake_root / 'data' / 'candidates.json', self.base)
        with mock.patch.object(merge_bulk, 'ROOT', fake_root), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(merge_bulk.main(), 0)
            self.assertEqual(merge_bulk.main(), 0)
        out = json.loads((fake_root / 'data' / 'candidates.json').read_text(encoding='utf-8'))
        self.assertEqual(validate_dataset(out), [])
        self.assertEqual(len(out['hotels']), len(merge_bulk.HOTELS))
        self.assertTrue(all('evidence_ids' in r and 'evidence_id' not in r for r in out['relations']))
        near_count = sum(1 for r in out['relations'] if r['relation'] == 'near_hotel')
        self.assertGreater(near_count, 0)
        hotel_ids = {h['id'] for h in out['hotels']}
        self.assertTrue(all(r['head_id'] in hotel_ids for r in out['relations'] if r['head_type'] == 'hotel'))

    def test_backfill_rating_prefers_nearest_same_branch_and_caps_distance(self):
        fake_root = self.tmp / 'rating'
        ds = json.loads(json.dumps(self.base))
        s0, s1, s2 = ds['shops'][0], ds['shops'][1], ds['shops'][2]
        s0['name'], s0['lng'], s0['lat'] = '近处同名店', 120.316, 31.557
        s1['name'], s1['lng'], s1['lat'] = '远处同名店', 120.32, 31.56
        s2['name'], s2['lng'], s2['lat'] = '无评分店', 120.316, 31.557
        raw = {'pois': [
            {'_kind': 'food', 'name': '近处同名店', 'location': '120.316,31.5615', 'biz_ext': {'rating': '4.9'}},
            {'_kind': 'food', 'name': '近处同名店', 'location': '120.316,31.5575', 'biz_ext': {'rating': '4.2'}},
            {'_kind': 'food', 'name': '远处同名店', 'location': '120.310,31.560', 'biz_ext': {'rating': '5.0'}},
            {'_kind': 'food', 'name': '无评分店', 'location': '120.316,31.55701', 'biz_ext': {'rating': '[]'}},
        ]}
        self.write_json(fake_root / 'data' / 'raw' / 'amap_poi.json', raw)
        path = self.tmp / 'rating.json'
        self.write_json(path, ds)
        with mock.patch.object(backfill_rating, 'ROOT', fake_root), \
                contextlib.redirect_stdout(io.StringIO()):
            rc = backfill_rating.main(['--path', str(path), '--radius', '10'])
        self.assertEqual(rc, 0)
        out = {s['id']: s.get('rating') for s in json.loads(path.read_text(encoding='utf-8'))['shops']}
        self.assertEqual(out[s0['id']], 4.2)
        self.assertIsNone(out[s1['id']])
        self.assertIsNone(out[s2['id']])

    def test_promote_level_naive_at_uses_cst_not_machine_timezone(self):
        p_naive = self.tmp / 'naive.json'
        p_tz = self.tmp / 'tz.json'
        self.write_json(p_naive, self.base)
        self.write_json(p_tz, self.base)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(promote_level.main(['--path', str(p_naive), '--at', '2026-12-05T22:30:00']), 0)
            self.assertEqual(promote_level.main(['--path', str(p_tz), '--at', '2026-12-05T22:30:00+08:00']), 0)
        levels_naive = [s['data_level'] for s in json.loads(p_naive.read_text(encoding='utf-8'))['shops']]
        levels_tz = [s['data_level'] for s in json.loads(p_tz.read_text(encoding='utf-8'))['shops']]
        self.assertEqual(levels_naive, levels_tz)

    def test_refresh_evidence_preserves_non_platform_and_propagates_ladder_failure(self):
        data = json.loads(json.dumps(self.base))
        s_a, s_b = data['shops'][2], data['shops'][3]
        ev_a = next(e for e in data['evidence'] if e['id'] in s_a['evidence_ids'] and e['field'] == 'hours')
        ev_b = next(e for e in data['evidence'] if e['id'] in s_b['evidence_ids'] and e['field'] == 'hours')
        ev_b['source_type'] = 'phone'
        ev_b['source_url'] = 'https://example.invalid/phone'
        ev_b['quote'] = '电话核实营业至23:00'
        s_a['temporarily_closed'] = False
        path = self.tmp / 'refresh.json'
        self.write_json(path, data)

        pois = [
            {'name': s_a['name'], 'location': f"{s_a['lng']},{s_a['lat']}",
             'biz_ext': {'rating': '[]', 'opentime2': '全天关闭'}, 'tel': [], 'address': 'x'},
            {'name': s_b['name'], 'location': f"{s_b['lng']},{s_b['lat']}",
             'biz_ext': {'rating': '4.6', 'opentime2': '10:00-23:00'}, 'tel': [], 'address': 'y'},
        ]
        with mock.patch.object(refresh_evidence, 'pull', return_value=pois), \
                mock.patch('scripts.promote_level.main', return_value=1), \
                contextlib.redirect_stdout(io.StringIO()):
            rc = refresh_evidence.main(['--key', 'dummy', '--path', str(path), '--ttl', '3'])
        self.assertEqual(rc, 1)
        after = json.loads(path.read_text(encoding='utf-8'))
        ev_a_after = next(e for e in after['evidence'] if e['id'] == ev_a['id'])
        ev_b_after = next(e for e in after['evidence'] if e['id'] == ev_b['id'])
        self.assertEqual(ev_a_after['result'], 'closed')
        self.assertTrue(next(s for s in after['shops'] if s['id'] == s_a['id'])['temporarily_closed'])
        self.assertEqual(ev_b_after['quote'], '电话核实营业至23:00')
        self.assertEqual(ev_b_after['result'], 'supports')
        self.assertIsNone(refresh_evidence._parse({'location': '[]'}))
        self.assertIsNone(refresh_evidence._parse({'location': 'abc'}))
        self.assertIsNone(refresh_evidence.best_match('', pois))

    def test_refresh_evidence_resyncs_shop_hours_from_platform_quote(self):
        data = json.loads(json.dumps(self.base))
        ev_index = {e['id']: e for e in data['evidence']}
        shop = next(s for s in data['shops'] if s['id'] == 'S-A102')
        self.assertTrue(any(ev_index[eid]['field'] == 'hours' and ev_index[eid].get('source_type') == 'platform'
                            for eid in shop['evidence_ids']))
        shop['hours'] = [{'days': [0], 'open': '09:00', 'close': '18:00'}]
        phone_only = next(s for s in data['shops'] if s['id'] == 'S-A205')
        for ev in data['evidence']:
            if ev['id'] in phone_only['evidence_ids'] and ev['field'] == 'hours':
                ev['source_type'] = 'phone'
                ev['source_url'] = 'https://example.invalid/phone'
                ev['quote'] = '电话核实营业至23:00'
        phone_only['hours'] = [{'days': [1], 'open': '09:00', 'close': '18:00'}]
        original_phone_hours = json.loads(json.dumps(phone_only['hours']))
        path = self.tmp / 'refresh_hours.json'
        self.write_json(path, data)

        pois = [
            {'name': shop['name'], 'location': f"{shop['lng']},{shop['lat']}",
             'biz_ext': {'rating': '4.5', 'opentime2': '周一至周四,周日 10:00-22:00；周五至周六 10:00-22:30'},
             'tel': [], 'address': 'x'},
            {'name': phone_only['name'], 'location': f"{phone_only['lng']},{phone_only['lat']}",
             'biz_ext': {'rating': '4.5', 'opentime2': '09:00-23:00'}, 'tel': [], 'address': 'y'},
        ]
        with mock.patch.object(refresh_evidence, 'pull', return_value=pois), \
                contextlib.redirect_stdout(io.StringIO()):
            rc = refresh_evidence.main(['--key', 'dummy', '--path', str(path), '--no-ladder'])
        self.assertEqual(rc, 0)
        after = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(validate_dataset(after), [])
        got = next(s for s in after['shops'] if s['id'] == shop['id'])
        self.assertEqual(got['hours'], [
            {'days': [0, 1, 2, 3, 6], 'open': '10:00', 'close': '22:00'},
            {'days': [4, 5], 'open': '10:00', 'close': '22:30'},
        ])
        self.assertEqual(next(s for s in after['shops'] if s['id'] == phone_only['id'])['hours'],
                         original_phone_hours)

    def test_extract_relations_equal_distance_ties_do_not_compare_dicts(self):
        data = json.loads(json.dumps(self.base))
        data['shops'][1]['lng'], data['shops'][1]['lat'] = data['shops'][0]['lng'], data['shops'][0]['lat']
        rels = extract_relations.extract(data)
        self.assertTrue(any(r['relation'] == 'near_hotel' for r in rels))

    def test_rag_write_index_meta_is_written_and_readable(self):
        idx = self.tmp / 'index.jsonl'
        meta = self.tmp / 'index.meta.json'
        chunks = [{'chunk_id': 'c1', 'type': 'shop', 'shop_id': 'S1', 'text': 'hello'}]
        write_index(chunks, [[1.0, 0.0]], path=idx, meta_path=meta, model='bge-m3')
        loaded = RagIndex(idx, meta, config={'api_key': 'test'})
        self.assertTrue(loaded.available)
        self.assertEqual(loaded.dim, 2)
        self.assertEqual(loaded.model, 'bge-m3')
        self.assertFalse((self.tmp / 'index.meta.json.tmp').exists())


if __name__ == '__main__':
    unittest.main()
