"""数据契约冻结测试：版本、枚举与冻结范围必须一起成立。"""
import copy
import json
import unittest
from pathlib import Path

from app import schema
from app.storage import validate_dataset

ROOT = Path(__file__).resolve().parents[1]


class SchemaFreezeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.demo = json.loads((ROOT / "data" / "demo.json").read_text(encoding="utf-8"))
        cls.frozen = json.loads((ROOT / "data" / "frozen.json").read_text(encoding="utf-8"))

    def valid_copy(self, source=None):
        return copy.deepcopy(source or self.demo)

    def test_contract_constants_are_frozen(self):
        self.assertEqual(schema.SCHEMA_VERSION, "1.1.0")
        self.assertEqual(schema.COLLECTIONS, ("areas", "hotels", "shops", "dishes", "evidence", "relations"))
        self.assertEqual(schema.MODES, ("demo", "real"))
        self.assertEqual(schema.DATA_LEVELS, ("A", "B", "C"))
        self.assertEqual(schema.ALLERGENS, ("seafood", "peanut", "milk", "egg"))
        self.assertEqual(schema.SOURCE_TYPES, ("official", "phone", "platform", "ugc"))
        self.assertEqual(schema.EVIDENCE_RESULTS, ("supports", "closed", "uncertain"))
        self.assertEqual(
            schema.EVIDENCE_FIELDS,
            ("hours", "price", "address", "allergens", "family", "quality", "distance", "value", "heritage", "night", "other"),
        )
        self.assertEqual(schema.CORRECTION_FIELDS, ("hours", "price", "address", "other"))
        self.assertEqual(schema.RELATION_TYPES, ("serves", "located_in", "near_hotel", "night_partner", "verified_by"))
        self.assertEqual(schema.COORDINATE_SYSTEM, "GCJ-02")

    def test_both_datasets_match_version_and_validate(self):
        for data in (self.demo, self.frozen):
            self.assertEqual(data["schema_version"], schema.SCHEMA_VERSION)
            self.assertEqual(validate_dataset(data), [])

    def test_frozen_scope_shape(self):
        data = self.frozen
        self.assertEqual(len(data["areas"]), 2)
        self.assertEqual(len(data["hotels"]), 2)
        self.assertEqual(len(data["shops"]), 40)
        for area in data["areas"]:
            shops = [shop for shop in data["shops"] if shop["area_id"] == area["id"]]
            self.assertEqual(len(shops), 20)
            levels = [shop["data_level"] for shop in shops]
            self.assertEqual(levels.count("A"), 10)
            self.assertEqual(levels.count("B"), 10)
            hotels = [hotel for hotel in data["hotels"] if hotel["area_id"] == area["id"]]
            self.assertEqual(len(hotels), 1)

    def test_schema_version_and_mode_are_required(self):
        data = self.valid_copy()
        data.pop("schema_version")
        self.assertTrue(any("schema_version" in error for error in validate_dataset(data)))
        data = self.valid_copy()
        data["mode"] = "staging"
        self.assertTrue(any("mode" in error for error in validate_dataset(data)))

    def test_relation_type_is_enum(self):
        data = self.valid_copy()
        data["relations"][0]["relation"] = "位于演示片区"
        errors = validate_dataset(data)
        self.assertTrue(any("relations[0].relation" in error for error in errors), errors)

    def test_every_enum_value_is_accepted(self):
        for level in schema.DATA_LEVELS:
            data = self.valid_copy()
            data["shops"][0]["data_level"] = level
            self.assertEqual(validate_dataset(data), [], level)
        for allergen in schema.ALLERGENS:
            data = self.valid_copy()
            data["shops"][0]["allergens"] = [allergen]
            self.assertEqual(validate_dataset(data), [], allergen)
        for field in schema.EVIDENCE_FIELDS:
            data = self.valid_copy()
            data["evidence"][0]["field"] = field
            self.assertEqual(validate_dataset(data), [], field)
        for source in schema.SOURCE_TYPES:
            data = self.valid_copy()
            data["evidence"][0]["source_type"] = source
            self.assertEqual(validate_dataset(data), [], source)
        for result in schema.EVIDENCE_RESULTS:
            data = self.valid_copy()
            data["evidence"][0]["result"] = result
            self.assertEqual(validate_dataset(data), [], result)
        for relation in schema.RELATION_TYPES:
            data = self.valid_copy()
            data["relations"][0]["relation"] = relation
            self.assertEqual(validate_dataset(data), [], relation)


if __name__ == "__main__":
    unittest.main()
