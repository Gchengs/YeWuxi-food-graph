from __future__ import annotations

import copy
from contextlib import closing
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from app.storage import Repository, validate_dataset
from scripts.validate_data import main as validate_main

ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "data" / "demo.json"


class ValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original = json.loads(SEED.read_text(encoding="utf-8"))

    def setUp(self):
        self.data = copy.deepcopy(self.original)

    def assertInvalid(self, fragment):
        errors = validate_dataset(self.data)
        self.assertTrue(any(fragment in error for error in errors), errors)

    def test_valid_demo_and_no_mutation(self):
        self.assertEqual(validate_dataset(self.data), [])
        self.assertEqual(self.data, self.original)
        for collection in ("areas", "hotels", "shops", "dishes"):
            for row in self.data[collection]:
                self.assertIn("演示", row["name"])
                self.assertIs(row["is_demo"], True)
        self.assertEqual(len(self.data["shops"]), 22)
        self.assertEqual([h["id"] for h in self.data["hotels"]], [f"H{n:02d}" for n in range(1, 6)])
        for area in self.data["areas"]:
            good = [s for s in self.data["shops"][:15] if s["area_id"] == area["id"] and s["data_level"] == "A"]
            self.assertEqual(len(good), 3)

    def test_top_level_and_non_object_rows(self):
        self.assertTrue(validate_dataset([]))
        self.data["shops"] = [None, "bad", []]
        self.assertInvalid("expected an object")
        self.data.pop("areas")
        self.assertInvalid("areas: expected a list")

    def test_ids_global_uniqueness_and_required(self):
        self.data["shops"][0]["id"] = "H01"
        self.assertInvalid("duplicate id H01")
        self.data["areas"][0]["id"] = ""
        self.assertInvalid("id: expected")

    def test_coordinate_ranges_types_and_nan(self):
        for key, value in (("lng", 181), ("lat", -91), ("lng", float("nan")), ("lat", True), ("lng", "120")):
            with self.subTest(key=key, value=value):
                self.data = copy.deepcopy(self.original)
                self.data["shops"][0][key] = value
                self.assertInvalid("GCJ-02")

    def test_prices_and_level(self):
        self.data["shops"][0].update(avg_price=-1, data_level="D", heritage_years=-1, stay_minutes=0)
        self.data["hotels"][0].update(price_min=400, price_max=200, price_date="today")
        for fragment in ("avg_price", "data_level", "heritage_years", "stay_minutes", "price_min exceeds", "price_date"):
            self.assertInvalid(fragment)

    def test_nullable_allergens_and_boolean(self):
        self.data["shops"][0]["allergens"] = None
        self.assertEqual(validate_dataset(self.data), [])
        self.data["shops"][0]["allergens"] = ["sesame"]
        self.assertInvalid("allergens")
        self.data["shops"][0]["allergens"] = ["egg", "egg"]
        self.assertInvalid("allergens")
        self.data["shops"][0]["kid_friendly"] = "yes"
        self.assertInvalid("kid_friendly")

    def test_hours_24h_cross_midnight_and_errors(self):
        shop = self.data["shops"][0]
        shop["hours"] = [{"days": [0, 6], "open": "00:00", "close": "24:00"}]
        self.assertEqual(validate_dataset(self.data), [])
        for period, error in [
            ({"days": [7], "open": "18:00", "close": "02:00"}, "weekdays"),
            ({"days": [True], "open": "18:00", "close": "02:00"}, "weekdays"),
            ({"days": [0, 0], "open": "18:00", "close": "02:00"}, "duplicate weekdays"),
            ({"days": [], "open": "18:00", "close": "02:00"}, "weekdays"),
            ({"days": [0], "open": "24:00", "close": "02:00"}, "HH:MM"),
            ({"days": [0], "open": "8:00", "close": "02:00"}, "HH:MM"),
            ({"days": [0], "open": "18:00", "close": "18:00"}, "equal opening"),
            ({"days": [0], "open": "18:60", "close": "02:00"}, "HH:MM"),
        ]:
            with self.subTest(period=period):
                shop["hours"] = [period]
                self.assertInvalid(error)

    def test_evidence_reference_matching_dates_and_ttl(self):
        self.data["shops"][0]["evidence_ids"] = ["E02", "MISSING"]
        self.assertInvalid("different entity")
        self.assertInvalid("unknown evidence")
        self.data["evidence"][0].update(observed_at="2026-11-20T12:00:00", expires_at="bad")
        self.assertInvalid("timezone-aware")
        self.data["evidence"][0].update(observed_at="2026-11-20T12:00:00+08:00", expires_at="2026-11-19T12:00:00+08:00")
        self.assertInvalid("must follow")
        self.data["evidence"][0]["expires_at"] = "2027-01-20T12:00:00+08:00"
        self.assertInvalid("exceeds 30 days")

    def test_relations_endpoints_types_evidence(self):
        self.data["relations"][0].update(head_id="H01", tail_id="missing", evidence_ids=["E02"])
        self.assertInvalid("unknown shops")
        self.assertInvalid("unknown areas")
        self.assertInvalid("does not match")
        self.data["relations"][0]["head_type"] = "unknown"
        self.assertInvalid("unsupported entity type")
        self.data["relations"][1]["evidence_ids"] = []
        self.assertInvalid("non-empty list")
        self.data["relations"][1]["evidence_ids"] = ["E01", "E01"]
        self.assertInvalid("duplicate E01")

    def test_malformed_unhashable_values_return_errors(self):
        self.data["shops"][0].update(id={}, data_level=[], allergens=[{}], evidence_ids=[[]])
        self.data["evidence"][0].update(source_type={}, result=[], target_id=[])
        self.data["relations"][0].update(head_type=[], tail_id={})
        self.assertGreater(len(validate_dataset(self.data)), 5)

    def test_real_mode_allows_valid_urls_and_rejects_bad_urls(self):
        self.data["hotels"][0].update(is_demo=False, booking_url="https://hotel.example/book")
        self.data["evidence"][0].update(is_demo=False, source_url="https://official.example/notice")
        self.assertEqual(validate_dataset(self.data), [])
        self.data["hotels"][0]["booking_url"] = "javascript:alert(1)"
        self.data["evidence"][0]["source_url"] = "http://user:pass@bad.example/"
        self.assertInvalid("booking_url")
        self.assertInvalid("source_url")

    def test_cli_entry_point(self):
        self.assertEqual(validate_main([str(SEED)]), 0)


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "demo.sqlite3"

    def open(self, seed=SEED):
        repo = Repository(self.db, seed)
        self.addCleanup(repo.close)
        return repo

    def test_seed_roundtrip_and_independent_dicts(self):
        repo = self.open()
        expected = json.loads(SEED.read_text(encoding="utf-8"))
        self.assertEqual(repo.dataset(), expected)
        changed = repo.dataset()
        changed["shops"][0]["name"] = "changed"
        self.assertEqual(repo.dataset(), expected)
        self.assertEqual(repo._connection.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        self.assertEqual(repo._connection.execute("PRAGMA foreign_key_check").fetchall(), [])
        tables = {r[0] for r in repo._connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({"areas", "hotels", "shops", "dishes", "evidence", "relations", "corrections", "shop_evidence"} <= tables)

    def test_default_seed(self):
        repo = self.open(None)
        self.assertEqual(len(repo.dataset()["shops"]), 22)

    def test_existing_database_not_overwritten_or_reseeded(self):
        repo = self.open()
        ident = repo.add_correction("S01", "hours", "演示营业时间需复核")
        repo.close()
        other = self.open(Path(self.temp.name) / "missing.json")
        self.assertEqual(len(other.dataset()["shops"]), 22)
        self.assertEqual(other._connection.execute("SELECT id FROM corrections").fetchone()[0], ident)

    def test_correction_persistence_and_pending_nonmutation(self):
        repo = self.open()
        before = repo.dataset()
        ident = repo.add_correction("S01", "hours", " 演示营业时间有疑问 ")
        self.assertEqual(before, repo.dataset())
        listed = repo.list_corrections(shop_id="S01", limit=10)
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["id"], ident)
        self.assertEqual(listed[0]["shop_name"], repo.dataset()["shops"][0]["name"])
        repo.close()
        other = self.open()
        row = other._connection.execute("SELECT shop_id,field,message,status,created_at FROM corrections WHERE id=?", (ident,)).fetchone()
        self.assertEqual(row[:4], ("S01", "hours", "演示营业时间有疑问", "pending"))
        self.assertTrue(row[4])
        self.assertEqual(len(other.list_corrections()), 1)

    def test_correction_validation(self):
        repo = self.open()
        for args in [("missing", "hours", "演示无效记录"), ("S01", "name", "演示无效记录"), ("S01", "hours", "短"), ("S01", "hours", "a" * 501), ("S01", "hours", None)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                repo.add_correction(*args)
        self.assertEqual(repo._connection.execute("SELECT count(*) FROM corrections").fetchone()[0], 0)

    def test_foreign_keys_enforced(self):
        repo = self.open()
        with self.assertRaises(sqlite3.IntegrityError):
            with repo._connection:
                repo._connection.execute("INSERT INTO shop_evidence VALUES ('S01','missing')")
        with self.assertRaises(sqlite3.IntegrityError):
            with repo._connection:
                repo._connection.execute("DELETE FROM areas WHERE id='A01'")

    def test_invalid_seed_leaves_no_partial_data_and_can_retry(self):
        data = json.loads(SEED.read_text(encoding="utf-8"))
        data["shops"][0]["evidence_ids"] = ["missing"]
        seed = Path(self.temp.name) / "invalid.json"
        seed.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Invalid dataset"):
            Repository(self.db, seed)
        with closing(sqlite3.connect(self.db)) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM shops").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM metadata").fetchone()[0], 0)
        self.assertEqual(len(self.open().dataset()["shops"]), 22)

    def test_mid_seed_failure_rolls_back_every_insert(self):
        class FailingRepository(Repository):
            def _seed(inner, data):
                super()._seed(data)
                raise RuntimeError("synthetic seed failure")
        with self.assertRaisesRegex(RuntimeError, "synthetic seed failure"):
            FailingRepository(self.db, SEED)
        with closing(sqlite3.connect(self.db)) as connection:
            for table in ("entities", "areas", "hotels", "shops", "dishes", "evidence", "shop_evidence", "relations", "metadata"):
                self.assertEqual(connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
