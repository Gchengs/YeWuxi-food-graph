import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import migrate_weekday


def to_legacy_days(days):
    """Python weekday -> 旧 JS 口径：周一=0 → 1，… 周日=6 → 0。"""
    return sorted({(day + 1) % 7 for day in days})


def to_legacy_hours(hours):
    return [dict(p, days=to_legacy_days(p["days"])) for p in hours]


class MigrateWeekdayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.current = json.loads((ROOT / 'data/candidates.json').read_text(encoding='utf-8'))

    def legacy_roundtrip(self):
        old = copy.deepcopy(self.current)
        for shop in old['shops']:
            if shop.get('hours'):
                shop['hours'] = to_legacy_hours(shop['hours'])
        return old

    def test_convert_legacy_days_mapping_and_invalid(self):
        self.assertEqual(migrate_weekday.convert_legacy_days([1]), [0])  # 旧周一 → Python 周一
        self.assertEqual(migrate_weekday.convert_legacy_days([0]), [6])  # 旧周日 → Python 周日
        self.assertEqual(migrate_weekday.convert_legacy_days([6, 5, 6]), [4, 5])
        self.assertEqual(migrate_weekday.convert_legacy_days([1, 2, 3, 4]), [0, 1, 2, 3])
        for bad in ([7], [-1], ['1'], [True]):
            with self.assertRaises(ValueError):
                migrate_weekday.convert_legacy_days(bad)

    def test_convert_legacy_hours_preserves_period_order_and_text(self):
        hours = [
            {'days': [0], 'open': '10:00', 'close': '22:00'},
            {'days': [5, 6], 'open': '10:00', 'close': '22:30'},
        ]
        self.assertEqual(migrate_weekday.convert_legacy_hours(hours), [
            {'days': [6], 'open': '10:00', 'close': '22:00'},
            {'days': [4, 5], 'open': '10:00', 'close': '22:30'},
        ])
        self.assertEqual(migrate_weekday.convert_legacy_hours([]), [])
        self.assertEqual(migrate_weekday.convert_legacy_hours(None), [])

    def test_inverse_rotation_roundtrips_current_data(self):
        old = self.legacy_roundtrip()
        plan, diffs = migrate_weekday.plan_migration(old, self.current)
        self.assertEqual(len(plan), 99)
        self.assertEqual(diffs, [])

    def test_reparse_restores_merged_weekday_groups(self):
        old = self.legacy_roundtrip()
        # 旧 dump 把「周一至周四,周日」存成两段且只保留周日，纯旋转无法恢复合并组
        shop = next(s for s in old['shops'] if s['id'] == 'S-A102')
        shop['hours'] = [
            {'days': [0], 'open': '10:00', 'close': '22:00'},
            {'days': [5, 6], 'open': '10:00', 'close': '22:30'},
        ]
        _, diffs_rotate = migrate_weekday.plan_migration(old, self.current, reparse=False)
        self.assertEqual([d['id'] for d in diffs_rotate], ['S-A102'])
        self.assertEqual(diffs_rotate[0]['after'][0]['days'], [6])
        _, diffs_reparse = migrate_weekday.plan_migration(old, self.current, reparse=True)
        self.assertEqual(diffs_reparse, [])
        current_shop = next(s for s in self.current['shops'] if s['id'] == 'S-A102')
        self.assertEqual(current_shop['hours'][0]['days'], [0, 1, 2, 3, 6])

    def test_reparse_only_uses_platform_hours_evidence(self):
        data = copy.deepcopy(self.current)
        shop = next(s for s in data['shops'] if s['id'] == 'S-A102')
        for ev in data['evidence']:
            if ev['id'] in shop['evidence_ids'] and ev['field'] == 'hours':
                ev['source_type'] = 'phone'
        shop['hours'] = [{'days': [6], 'open': '10:00', 'close': '22:00'}]
        reparsed = migrate_weekday.reparse_shop_hours(shop, data)
        self.assertIsNone(reparsed)
        self.assertIsNone(migrate_weekday.reparse_shop_hours({'evidence_ids': [], 'hours': []}, data))

    def test_cli_dry_run_and_in_place(self):
        old = self.legacy_roundtrip()
        shop = next(s for s in old['shops'] if s['id'] == 'S-A102')
        shop['hours'] = [
            {'days': [0], 'open': '10:00', 'close': '22:00'},
            {'days': [5, 6], 'open': '10:00', 'close': '22:30'},
        ]
        with tempfile.TemporaryDirectory() as temp:
            temp_path = Path(temp)
            old_path = temp_path / 'old.json'
            data_path = temp_path / 'candidates.json'
            old_path.write_text(json.dumps(old, ensure_ascii=False), encoding='utf-8')
            data_path.write_text(json.dumps(self.current, ensure_ascii=False), encoding='utf-8')
            before_bytes = data_path.read_bytes()

            with contextlib.redirect_stdout(io.StringIO()) as out:
                rc = migrate_weekday.main([
                    '--source-dump', str(old_path), '--data', str(data_path), '--reparse', '--dry-run'])
            self.assertEqual(rc, 0)
            self.assertEqual(data_path.read_bytes(), before_bytes)
            self.assertIn('0 家与当前数据不同', out.getvalue())

            with contextlib.redirect_stdout(io.StringIO()):
                rc = migrate_weekday.main([
                    '--source-dump', str(old_path), '--data', str(data_path), '--reparse', '--in-place'])
            self.assertEqual(rc, 0)
            migrated = json.loads(data_path.read_text(encoding='utf-8'))
            self.assertEqual(migrated['shops'], self.current['shops'])

            with self.assertRaises(SystemExit):
                with contextlib.redirect_stderr(io.StringIO()):
                    migrate_weekday.main([
                        '--source-dump', str(old_path), '--in-place', '--dry-run'])


if __name__ == '__main__':
    unittest.main()
