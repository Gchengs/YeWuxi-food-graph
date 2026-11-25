import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.reviews import (analyze, entity_key, export_report, flag_record, load_export,
                         normalize_text, timestamp, wilson)


AS_OF = '2026-11-23T23:30:00+08:00'
MANIFEST = {
    'authorization_ref': 'AUTH-DEMO-01', 'exporter': 'fixture-owner',
    'exported_at': '2026-11-23T23:00:00+08:00',
    'sampling_method': 'fixed owner export fixture', 'platforms': ['douyin', 'bilibili'],
    'is_demo': True,
}
SHOPS = [
    {'id': 'S01', 'name': '演示一碗馄饨', 'aliases': ['一碗馄饨'], 'address': '演示路1号', 'is_demo': True},
    {'id': 'S02', 'name': '演示一碗面', 'address': '演示路2号', 'is_demo': True},
]


def row(review_id, platform='douyin', name='演示一碗馄饨', text='汤鲜，夜里很方便', at='2026-11-23T22:00:00+08:00', **extra):
    return {'review_id': review_id, 'platform': platform, 'source_url': f'https://export.invalid/reviews/{review_id}',
            'observed_at': at, 'text': text, 'entity_name': name, 'address': '演示路1号' if '馄饨' in name else '演示路2号',
            'provenance': {'export_ref': 'EXP-1', 'record_locator': review_id, 'root_source_id': review_id}, **extra}


class ReviewPipelineTests(unittest.TestCase):
    def test_normalization_and_tz(self):
        self.assertEqual(normalize_text('Ａ\u200b  好吃\n'), 'A 好吃')
        self.assertEqual(entity_key('演示·店'), entity_key('演示店'))
        self.assertEqual(timestamp('2026-11-23T06:00:00Z').hour, 6)
        self.assertIsNone(wilson(0, 0))

    def test_flags_are_explainable(self):
        flags = flag_record('品牌合作，点击链接领券；一起刷差评')
        codes = {x['code'] for x in flags}
        self.assertTrue({'AD_DISCLOSURE', 'PROMO_CALL_TO_ACTION', 'COORDINATED_ATTACK_CALL'} <= codes)
        self.assertTrue(all(x['evidence'] and x['reason'] for x in flags))

    def test_analysis_keeps_raw_hash_provenance_and_quarantine(self):
        records = [row('r1', text='  汤鲜\n夜里方便  '),
                   row('r2', platform='bilibili', text='品牌合作，点击链接领券'),
                   row('r3', name='不存在的店', text='未知')]
        result = analyze(records, MANIFEST, SHOPS, AS_OF)
        self.assertEqual(result['summary']['input_rows'], 3)
        self.assertEqual(result['records'][0]['text_clean'], '汤鲜 夜里方便')
        self.assertEqual(len(result['records'][0]['content_hash']), 64)
        self.assertEqual(result['records'][0]['provenance']['export_ref'], 'EXP-1')
        self.assertEqual(result['records'][0]['status'], 'accepted')
        self.assertEqual(result['records'][1]['status'], 'pending_review')
        self.assertEqual(result['records'][2]['status'], 'needs_entity_review')
        self.assertIn('AD_DISCLOSURE', result['summary']['flags'])

    def test_explicit_id_conflict_is_not_merged(self):
        bad = row('r4', entity_id='S01', name='演示一碗面', address='演示路2号')
        result = analyze([bad], MANIFEST, SHOPS, AS_OF)
        self.assertEqual(result['records'][0]['entity_id'], None)
        self.assertEqual(result['records'][0]['status'], 'needs_entity_review')
        self.assertEqual(result['records'][0]['entity_resolution'], 'id_name_conflict')

    def test_score_balances_platform_and_excludes_pending(self):
        records = [row('d1', text='汤鲜且方便'), row('d2', name='演示一碗面', text='面香'),
                   row('b1', platform='bilibili', text='汤热且快捷'), row('b2', platform='bilibili', name='演示一碗面', text='面好')]
        result = analyze(records, MANIFEST, SHOPS, AS_OF)
        scores = {x['entity_id']: x for x in result['scores']['items']}
        self.assertEqual(scores['S01']['sample_popularity_score'], 50.0)
        self.assertEqual(result['scores']['unique_units'], 4)
        self.assertEqual(result['scores']['missing_platforms'], [])
        self.assertFalse(result['scores']['is_population_estimate'])
        # A flagged row is pending in primary but remains visible in sensitivity.
        flagged = row('d3', text='品牌合作，点击链接领券')
        changed = analyze(records + [flagged], MANIFEST, SHOPS, AS_OF)
        self.assertEqual(changed['scores']['unique_units'], 4)
        self.assertGreater(changed['sensitivity_all_valid']['unique_units'], 4)

    def test_load_json_csv_html(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'a.json').write_text(json.dumps([row('j1')], ensure_ascii=False), encoding='utf-8')
            self.assertEqual(load_export(root / 'a.json')[0]['review_id'], 'j1')
            fields = list(row('c1').keys())
            with (root / 'a.csv').open('w', newline='', encoding='utf-8') as f:
                w = csv.DictWriter(f, fieldnames=fields)
                w.writeheader(); w.writerow(row('c1'))
            # CSV provenance is JSON encoded by export convention.
            text = (root / 'a.csv').read_text(encoding='utf-8').replace("{'export_ref': 'EXP-1', 'record_locator': 'c1', 'root_source_id': 'c1'}", json.dumps(row('c1')['provenance'], ensure_ascii=False))
            (root / 'a.csv').write_text(text, encoding='utf-8')
            self.assertIsInstance(load_export(root / 'a.csv')[0]['provenance'], dict)
            values = row('h1')
            headers = ''.join(f'<th>{x}</th>' for x in fields)
            cells = ''.join(f'<td>{json.dumps(values[x], ensure_ascii=False) if x == "provenance" else values[x]}</td>' for x in fields)
            (root / 'a.html').write_text(f'<script>bad()</script><table data-review-export="1"><tr>{headers}</tr><tr>{cells}</tr></table>', encoding='utf-8')
            self.assertEqual(load_export(root / 'a.html')[0]['review_id'], 'h1')

    def test_report_archives_inputs_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inp = root / 'reviews.json'; inp.write_text(json.dumps([row('r1'), row('r2', text='品牌合作')], ensure_ascii=False), encoding='utf-8')
            man = root / 'manifest.json'; man.write_text(json.dumps(MANIFEST, ensure_ascii=False), encoding='utf-8')
            ent = root / 'entities.json'; ent.write_text(json.dumps({'shops': SHOPS}, ensure_ascii=False), encoding='utf-8')
            out = root / 'out'
            result = analyze(load_export(inp), MANIFEST, SHOPS, AS_OF)
            export_report(result, out, inp, man, ent)
            self.assertTrue((out / 'report.json').exists())
            self.assertTrue((out / 'inputs/reviews.json').exists())
            self.assertTrue((out / 'review_queue.json').exists())
            self.assertTrue((out / 'scores.csv').exists())
            self.assertIn('SHA256', (out / 'report.json').read_text(encoding='utf-8').upper())
            with self.assertRaises(FileExistsError):
                export_report(result, out, inp, man, ent)


if __name__ == '__main__':
    unittest.main()
