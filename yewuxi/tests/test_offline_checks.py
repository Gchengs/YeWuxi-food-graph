import contextlib
import csv
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.storage import validate_dataset
from scripts import apply_attributes, e2e_check, eval_intent, import_amap_poi, night_check_prep


class OfflineCheckTests(unittest.TestCase):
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

    def test_e2e_verify_dataset_c_level_duplicate_not_double_subtracted(self):
        data = json.loads(json.dumps(self.base))
        data['shops'][0]['data_level'] = 'C'
        data['shops'][0]['duplicate_of'] = 'S-OTHER'
        checks = []
        e2e_check.verify_dataset(data, checks)
        self.assertTrue(all(item['passed'] for item in checks), checks)

    def test_e2e_check_writes_report_on_success_and_failure(self):
        report_path = self.tmp / 'e2e' / 'report.json'
        with mock.patch.object(e2e_check, 'REPORT', report_path), \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(e2e_check.main(), 0)
        report = json.loads(report_path.read_text(encoding='utf-8'))
        self.assertTrue(report['passed'])
        self.assertEqual(len(report['scenarios']), len(e2e_check.SCENARIOS))

        def failing_route(base, data, scenario, checks):
            e2e_check.check(False, '注入的路线失败', checks)
            raise AssertionError('注入的路线失败')

        with mock.patch.object(e2e_check, 'REPORT', report_path), \
                mock.patch.object(e2e_check, 'verify_route', side_effect=failing_route), \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(e2e_check.main(), 1)
        failed = json.loads(report_path.read_text(encoding='utf-8'))
        self.assertFalse(failed['passed'])
        self.assertEqual(len(failed['scenarios']), len(e2e_check.SCENARIOS))
        self.assertTrue(all(not item['passed'] for item in failed['scenarios']))
        self.assertTrue(any('error' in item for item in failed['scenarios']))
        self.assertTrue(any(not item['passed'] and item['check'] == '注入的路线失败'
                            for item in failed['checks']))

    def test_night_check_overnight_close_minutes_and_strata(self):
        overnight = [{'days': [4], 'open': '18:00', 'close': '02:00'}]
        self.assertEqual(night_check_prep.close_minutes(overnight), 26 * 60)
        self.assertEqual(night_check_prep.fmt_minutes(24 * 60), '24:00')
        self.assertEqual(night_check_prep.fmt_minutes(26 * 60), '次日02:00')
        self.assertEqual(night_check_prep.fmt_minutes(None), '')
        self.assertTrue(night_check_prep.is_open_at(overnight, 4, 22 * 60 + 30))
        self.assertTrue(night_check_prep.is_open_at(overnight, 5, 60))
        self.assertFalse(night_check_prep.is_open_at(overnight, 4, 60))

        def shop(sid, area, open_, close_):
            return {'id': sid, 'name': sid, 'area_id': area, 'data_level': 'A',
                    'rating': 4.5, 'hours': [{'days': [4], 'open': open_, 'close': close_}]}

        late_overnight = [shop(f'L{i:02d}', 'A' if i % 2 == 0 else 'B', '18:00', '02:00') for i in range(6)]
        late_clock = [shop(f'C{i:02d}', 'A' if i % 2 == 0 else 'B', '10:00', '23:45') for i in range(8)]
        boundary = [shop(f'B{i:02d}', 'A' if i % 2 == 0 else 'B', '10:00', '22:30') for i in range(8)]
        early = [shop(f'E{i:02d}', 'A' if i % 2 == 0 else 'B', '10:00', '20:00') for i in range(2)]
        picked = night_check_prep.select_shops(late_clock + late_overnight + boundary + early, 20)
        self.assertEqual(len(picked), 20)
        picked_ids = {s['id'] for s in picked}
        self.assertTrue({s['id'] for s in late_overnight}.issubset(picked_ids))
        self.assertEqual({s['id'] for s in picked[-2:]}, {s['id'] for s in early})

        extreme = [shop('EXTREME', 'A', '23:00', '22:59')]
        self.assertEqual(night_check_prep.close_minutes(extreme[0]['hours']), 47 * 60 - 1)
        self.assertIn('EXTREME', {s['id'] for s in night_check_prep.select_shops(extreme, 1)})

    def test_night_check_generate_and_verify_in_temp_dir(self):
        out_dir = self.tmp / 'night' / 'run1'
        common = ['--date', '2026-12-04', '--limit', '20', '--out', str(out_dir)]
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(night_check_prep.main(common), 0)
            self.assertEqual(night_check_prep.main(common + ['--verify']), 0)
            self.assertEqual(night_check_prep.main(common), 1)
            self.assertEqual(night_check_prep.main(common + ['--force']), 0)
        with (out_dir / 'night_check.csv').open(encoding='utf-8-sig', newline='') as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), 20)
        for row in rows:
            self.assertTrue(row['announced_close'])
            self.assertIn('未做当晚实况', row['signal_detail'])

    def test_apply_attributes_manual_empty_allergens_and_empty_a_set(self):
        fake_root = self.tmp / 'aa_root'
        self.write_json(fake_root / 'data' / 'raw' / 'amap_poi.json', {'pois': []})
        a_level_dir = fake_root / 'data' / 'a_level'
        a_level_dir.mkdir(parents=True)
        (a_level_dir / 'a_level_master.csv').write_text('店铺ID,负责人\n', encoding='utf-8-sig')

        data = json.loads(json.dumps(self.base))
        a_ids = [s['id'] for s in data['shops'] if s.get('data_level') == 'A']
        for shop in data['shops']:
            if shop.get('data_level') == 'A':
                shop['allergens'] = None
                shop['evidence_ids'] = [
                    eid for eid in shop.get('evidence_ids', [])
                    if not eid.endswith(('-AL', '-ALI'))
                ]
        data['evidence'] = [
            e for e in data['evidence']
            if not (e['target_id'] in a_ids and e['id'].endswith(('-AL', '-ALI')))
        ]

        manual_csv = a_level_dir / 'attribute_manual.csv'
        with manual_csv.open('w', encoding='utf-8-sig', newline='') as handle:
            writer = csv.writer(handle)
            writer.writerow(['店铺ID', '店名', '联系电话', '属性', '值', '来源类型', '来源标题',
                             '来源URL', '原文摘要', '置信度', '负责录入'])
            writer.writerow([a_ids[0], 'A0', '', '过敏原', '无', 'phone', '电话核实', '', '商家确认无', 'high', 't'])
            writer.writerow([a_ids[1], 'A1', '', '过敏原', '[]', 'phone', '电话核实', '', '商家确认无', 'high', 't'])
            writer.writerow([a_ids[2], 'A2', '', '过敏原', 'seafood，egg', 'phone', '电话核实', '', '含海鲜蛋', 'high', 't'])
            writer.writerow([a_ids[3], 'A3', '', '过敏原', 'unknown', 'phone', '电话核实', '', '未接通', 'high', 't'])

        path = self.tmp / 'aa.json'
        self.write_json(path, data)
        with mock.patch.object(apply_attributes, 'ROOT', fake_root), \
                mock.patch.object(apply_attributes, 'MANUAL_PATH', manual_csv), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(apply_attributes.main(['--path', str(path)]), 0)
        out = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(validate_dataset(out), [])
        by_id = {s['id']: s for s in out['shops']}
        self.assertEqual(by_id[a_ids[0]]['allergens'], [])
        self.assertEqual(by_id[a_ids[1]]['allergens'], [])
        self.assertEqual(by_id[a_ids[2]]['allergens'], ['seafood', 'egg'])
        phone_ev = next(e for e in out['evidence'] if e['id'] == f'EV-{a_ids[0]}-AL')
        self.assertEqual(phone_ev['source_type'], 'phone')
        self.assertFalse(any(e['id'] == f'EV-{a_ids[0]}-ALI' for e in out['evidence']))
        with mock.patch.object(apply_attributes, 'MANUAL_PATH', manual_csv):
            manual = apply_attributes.load_manual()
        self.assertNotIn('allergens', manual.get(a_ids[3], {}))
        self.assertIsNone(apply_attributes.poi_lnglat({'location': 123}))

        empty_a = json.loads(json.dumps(data))
        for shop in empty_a['shops']:
            if shop.get('data_level') == 'A':
                shop['data_level'] = 'B'
        empty_path = self.tmp / 'aa_empty.json'
        self.write_json(empty_path, empty_a)
        buf = io.StringIO()
        with mock.patch.object(apply_attributes, 'ROOT', fake_root), \
                mock.patch.object(apply_attributes, 'MANUAL_PATH', manual_csv), \
                contextlib.redirect_stdout(buf):
            self.assertEqual(apply_attributes.main(['--path', str(empty_path)]), 0)
        text = buf.getvalue()
        summary = json.loads(text[text.index('{'):text.rindex('}') + 1])
        self.assertEqual(summary['core_fields_total'], 0)
        self.assertEqual(summary['known_value_rate'], 0.0)

    def test_eval_intent_rules_detail_mapping_and_model_alignment(self):
        for raw_tool, expected in (('recommend', 'search'), ('route', 'route'), ('detail', 'detail')):
            fake_fields = {'fields': {'tool': raw_tool, 'q': '', 'sort': 'score', 'soft': []}}
            with mock.patch.object(eval_intent, 'parse_rules', return_value=fake_fields):
                self.assertEqual(eval_intent.rules_prediction('x', {})['tool'], expected)

        data_path = self.tmp / 'eval_data.json'
        self.write_json(data_path, self.base)
        cases = [
            {'text': 'c0', 'tool': 'search', 'q': [''], 'sort': '', 'soft': []},
            {'text': 'c1', 'tool': 'search', 'q': [''], 'sort': '', 'soft': []},
            {'text': 'c2', 'tool': 'route', 'q': [''], 'sort': '', 'soft': []},
            {'text': 'c3', 'tool': 'search', 'q': [''], 'sort': '', 'soft': []},
        ]
        cases_path = self.tmp / 'cases.json'
        self.write_json(cases_path, {'cases': cases})
        json_out = self.tmp / 'nested' / 'eval_report.json'

        def fake_rules(text, data):
            by_text = {c['text']: c['tool'] for c in cases}
            if text in ('c0', 'c2'):
                wrong_tool = 'route' if by_text[text] == 'search' else 'search'
                return {'tool': wrong_tool, 'q': '', 'sort': '', 'soft': []}
            return {'tool': by_text[text], 'q': '', 'sort': '', 'soft': []}

        def fake_call(endpoint, model, text, timeout):
            if text == 'c0':
                raise TypeError('malformed model output')
            tool = {'c1': 'route', 'c2': 'route', 'c3': 'route'}[text]
            return {'tool': tool, 'q': '', 'sort': '', 'soft': []}

        argv = ['eval_intent.py', '--model', 'm=http://127.0.0.1:1/v1', '--json', str(json_out)]
        with mock.patch.object(eval_intent, 'DATA', data_path), \
                mock.patch.object(eval_intent, 'CASES', cases_path), \
                mock.patch.object(eval_intent, 'rules_prediction', side_effect=fake_rules), \
                mock.patch.object(eval_intent, 'call_model', side_effect=fake_call), \
                mock.patch.object(sys, 'argv', argv), \
                contextlib.redirect_stdout(io.StringIO()):
            eval_intent.main()
        report = json.loads(json_out.read_text(encoding='utf-8'))
        mode = report['modes']['m']
        self.assertEqual(mode['failures'][0]['error'].startswith('TypeError'), True)
        self.assertEqual(len(mode['failures']), 1)
        self.assertEqual(mode['overall']['n'], 3)
        self.assertEqual(mode['overall']['all'], '33%')
        self.assertEqual(mode['on_rules_wrong'], {'n': 1, 'tool': '100%', 'q': '100%',
                                                 'sort': '100%', 'soft': '100%', 'all': '100%'})

    def test_import_amap_poi_merge_skips_evidenceless_shop_without_dangling_relations(self):
        ds_path = self.tmp / 'merge_no_ev.json'
        self.write_json(ds_path, self.base)
        shop = {
            'id': 'S-T999', 'name': '无证据测试店XYZ', 'area_id': 'A', 'address': '测试路1号',
            'lng': 120.315, 'lat': 31.557, 'category': '面馆', 'avg_price': 20, 'data_level': 'B',
            'hours_label': '公示', 'signature_dishes': ['面'], 'seating': None, 'spicy': None,
            'allergens': None, 'heritage_years': None,
            'hours': [{'days': [0], 'open': '10:00', 'close': '22:00'}],
            'stay_minutes': 40, 'temporarily_closed': False, 'evidence_ids': [], 'is_demo': False,
        }
        rel = {'head_id': 'S-T999', 'head_type': 'shop', 'relation': 'located_in',
               'tail_id': 'A', 'tail_type': 'area', 'evidence_ids': ['EV-S-T999-H']}
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(import_amap_poi.merge(ds_path, [shop], [], [rel]), 0)
        out = json.loads(ds_path.read_text(encoding='utf-8'))
        self.assertEqual(validate_dataset(out), [])
        self.assertEqual(len(out['shops']), len(self.base['shops']))
