"""Validated JSON seed and durable SQLite storage; Python standard library only."""
from __future__ import annotations

import copy
import json
import math
import re
import sqlite3
import threading
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .schema import (
    ALLERGENS,
    COLLECTIONS,
    COORDINATE_SYSTEM,
    CORRECTION_FIELDS,
    DATA_LEVELS,
    ENTITY_TYPES,
    EVIDENCE_FIELDS,
    EVIDENCE_RESULTS,
    MODES,
    RELATION_TYPES,
    SCHEMA_VERSION,
    SOURCE_TYPES,
)


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return result if result.utcoffset() is not None else None
    except (ValueError, OverflowError):
        return None


def _http_url(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        parsed = urlsplit(value)
        return parsed.scheme in ("http", "https") and bool(parsed.hostname) and not parsed.username and not parsed.password
    except ValueError:
        return False


def validate_dataset(data: Any) -> list[str]:
    """Return all detectable schema/reference errors; never mutate the input.

    Conflicting, expired and UGC evidence are valid records, not corruption.
    Recommendation eligibility is deliberately a separate business decision.
    """
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["dataset: expected an object"]
    version = data.get("schema_version")
    if not isinstance(version, str) or not re.fullmatch(r"\d+\.\d+\.\d+", version):
        errors.append("schema_version: expected semantic version such as 1.0.0")
    if data.get("mode") not in MODES:
        errors.append(f"mode: expected one of {', '.join(MODES)}")
    rows: dict[str, list[dict]] = {}
    index: dict[str, tuple[str, dict]] = {}
    for collection in COLLECTIONS:
        value = data.get(collection)
        if not isinstance(value, list):
            errors.append(f"{collection}: expected a list")
            rows[collection] = []
            continue
        rows[collection] = []
        for position, row in enumerate(value):
            label = f"{collection}[{position}]"
            if not isinstance(row, dict):
                errors.append(f"{label}: expected an object")
                continue
            rows[collection].append(row)
            if collection == "relations":
                continue
            ident = row.get("id")
            if not isinstance(ident, str) or not ident.strip():
                errors.append(f"{label}.id: expected a nonempty string")
            elif ident in index:
                errors.append(f"{label}.id: duplicate id {ident}")
            else:
                index[ident] = (collection, row)

    def ref(value: Any, collection: str, label: str) -> bool:
        valid = isinstance(value, str) and value in index and index[value][0] == collection
        if not valid:
            errors.append(f"{label}: unknown {collection} reference {value!r}")
        return valid

    def text(row: dict, key: str, label: str) -> None:
        if not isinstance(row.get(key), str) or not row[key].strip():
            errors.append(f"{label}.{key}: expected nonempty text")

    def price(row: dict, key: str, label: str) -> None:
        if not _number(row.get(key)) or row[key] < 0:
            errors.append(f"{label}.{key}: expected a nonnegative finite number")

    def boolean(row: dict, key: str, label: str, nullable: bool = False) -> None:
        if key not in row or (not isinstance(row[key], bool) and not (nullable and row[key] is None)):
            errors.append(f"{label}.{key}: expected {'boolean or null' if nullable else 'boolean'}")

    def allergens(row: dict, label: str) -> None:
        value = row.get("allergens")
        if "allergens" not in row or (value is not None and (
            not isinstance(value, list) or any(not isinstance(x, str) or x not in ALLERGENS for x in value)
            or len(value) != len(set(x for x in value if isinstance(x, str)))
        )):
            errors.append(f"{label}.allergens: expected null or unique supported allergens")

    def member(value: Any, allowed: set[str]) -> bool:
        return isinstance(value, str) and value in allowed

    for collection in ("areas", "hotels", "shops", "dishes"):
        for row in rows[collection]:
            label = f"{collection}.{row.get('id', '?')}"
            text(row, "name", label)
            boolean(row, "is_demo", label)
            if collection in ("areas", "hotels", "shops"):
                for key, bound in (("lng", 180), ("lat", 90)):
                    if not _number(row.get(key)) or not -bound <= row[key] <= bound:
                        errors.append(f"{label}.{key}: outside {COORDINATE_SYSTEM} range [-{bound}, {bound}]")
            if collection in ("hotels", "shops"):
                ref(row.get("area_id"), "areas", f"{label}.area_id")
                text(row, "address", label)
            if collection == "hotels":
                price(row, "price_min", label)
                price(row, "price_max", label)
                if _number(row.get("price_min")) and _number(row.get("price_max")) and row["price_min"] > row["price_max"]:
                    errors.append(f"{label}: price_min exceeds price_max")
                try:
                    if not isinstance(row.get("price_date"), str):
                        raise ValueError()
                    date.fromisoformat(row["price_date"])
                except ValueError:
                    errors.append(f"{label}.price_date: expected ISO date")
                text(row, "disclosure", label)
                if "booking_url" not in row:
                    errors.append(f"{label}.booking_url: expected null or HTTP(S) URL")
                elif row.get("is_demo") is not False:
                    if row["booking_url"] is not None:
                        errors.append(f"{label}.booking_url: demo booking URL must be null")
                elif row["booking_url"] is not None and not _http_url(row["booking_url"]):
                    errors.append(f"{label}.booking_url: expected null or HTTP(S) URL")
            elif collection == "shops":
                text(row, "category", label)
                text(row, "hours_label", label)
                price(row, "avg_price", label)
                if not member(row.get("data_level"), set(DATA_LEVELS)):
                    errors.append(f"{label}.data_level: expected one of {', '.join(DATA_LEVELS)}")
                for key in ("seating", "spicy"):
                    boolean(row, key, label, nullable=True)
                boolean(row, "temporarily_closed", label)
                allergens(row, label)
                if "heritage_years" not in row or (row["heritage_years"] is not None and (
                    not _number(row["heritage_years"]) or row["heritage_years"] < 0
                )):
                    errors.append(f"{label}.heritage_years: expected null or a nonnegative number")
                if "rating" in row and row["rating"] is not None and (
                        not _number(row["rating"]) or not 0 <= row["rating"] <= 5):
                    errors.append(f"{label}.rating: expected null or a number in [0, 5]")
                if not _number(row.get("stay_minutes")) or row["stay_minutes"] <= 0:
                    errors.append(f"{label}.stay_minutes: expected positive finite minutes")
                dishes = row.get("signature_dishes")
                if not isinstance(dishes, list) or not dishes or any(not isinstance(x, str) or not x.strip() for x in dishes):
                    errors.append(f"{label}.signature_dishes: expected nonempty text list")
                hours = row.get("hours")
                if not isinstance(hours, list):
                    errors.append(f"{label}.hours: expected a list")
                else:
                    for offset, period in enumerate(hours):
                        loc = f"{label}.hours[{offset}]"
                        if not isinstance(period, dict):
                            errors.append(f"{loc}: expected an object")
                            continue
                        days = period.get("days")
                        if not isinstance(days, list) or not days or any(type(day) is not int or day not in range(7) for day in days):
                            errors.append(f"{loc}.days: expected weekdays 0..6")
                        elif len(set(days)) != len(days):
                            errors.append(f"{loc}.days: duplicate weekdays")
                        minutes = []
                        for key in ("open", "close"):
                            value = period.get(key)
                            valid = isinstance(value, str) and len(value) == 5 and value[2] == ":" and value[:2].isascii() and value[3:].isascii() and value[:2].isdigit() and value[3:].isdigit()
                            if valid:
                                hour, minute = int(value[:2]), int(value[3:])
                                valid = 0 <= hour <= 23 and 0 <= minute <= 59 or (key == "close" and hour == 24 and minute == 0)
                            if not valid:
                                errors.append(f"{loc}.{key}: expected HH:MM (24:00 only for close)")
                                minutes.append(None)
                            else:
                                minutes.append(hour * 60 + minute)
                        if None not in minutes and minutes[0] == minutes[1]:
                            errors.append(f"{loc}: equal opening/closing times are not a 24h period")
                evidence_ids = row.get("evidence_ids")
                if not isinstance(evidence_ids, list):
                    errors.append(f"{label}.evidence_ids: expected a list")
                else:
                    seen = set()
                    for eid in evidence_ids:
                        if ref(eid, "evidence", f"{label}.evidence_ids"):
                            if eid in seen:
                                errors.append(f"{label}.evidence_ids: duplicate {eid}")
                            seen.add(eid)
                            if index[eid][1].get("target_id") != row.get("id"):
                                errors.append(f"{label}.evidence_ids: {eid} targets a different entity")
            elif collection == "dishes":
                ref(row.get("shop_id"), "shops", f"{label}.shop_id")
                price(row, "price", label)
                allergens(row, label)

    for row in rows["evidence"]:
        label = f"evidence.{row.get('id', '?')}"
        target = row.get("target_id")
        if not isinstance(target, str) or target not in index or index[target][0] not in ENTITY_TYPES.values():
            errors.append(f"{label}.target_id: unknown entity")
        for key in ("field", "source_title", "quote"):
            text(row, key, label)
        boolean(row, "is_demo", label)
        if not member(row.get("field"), set(EVIDENCE_FIELDS)):
            errors.append(f"{label}.field: expected one of {', '.join(EVIDENCE_FIELDS)}")
        if not member(row.get("source_type"), set(SOURCE_TYPES)):
            errors.append(f"{label}.source_type: expected one of {', '.join(SOURCE_TYPES)}")
        if not member(row.get("result"), set(EVIDENCE_RESULTS)):
            errors.append(f"{label}.result: expected one of {', '.join(EVIDENCE_RESULTS)}")
        if "source_url" not in row:
            errors.append(f"{label}.source_url: expected null or HTTP(S) URL")
        elif row.get("is_demo") is not False:
            if row["source_url"] is not None:
                errors.append(f"{label}.source_url: demo evidence URL must be null")
        elif row["source_url"] is not None and not _http_url(row["source_url"]):
            errors.append(f"{label}.source_url: expected null or HTTP(S) URL")
        observed, expires = _timestamp(row.get("observed_at")), _timestamp(row.get("expires_at"))
        if observed is None:
            errors.append(f"{label}.observed_at: expected timezone-aware ISO datetime")
        if expires is None:
            errors.append(f"{label}.expires_at: expected timezone-aware ISO datetime")
        if observed is not None and expires is not None:
            if expires <= observed:
                errors.append(f"{label}: expires_at must follow observed_at")
            if expires - observed > timedelta(days=30):
                errors.append(f"{label}: evidence validity exceeds 30 days")

    relation_keys = set()
    for position, row in enumerate(rows["relations"]):
        label = f"relations[{position}]"
        if not member(row.get("relation"), set(RELATION_TYPES)):
            errors.append(f"{label}.relation: expected one of {', '.join(RELATION_TYPES)}")
        for end in ("head", "tail"):
            kind = row.get(f"{end}_type")
            if not member(kind, set(ENTITY_TYPES)):
                errors.append(f"{label}.{end}_type: unsupported entity type")
            else:
                ref(row.get(f"{end}_id"), ENTITY_TYPES[kind], f"{label}.{end}_id")
        evidence_ids = row.get("evidence_ids")
        if not isinstance(evidence_ids, list) or not evidence_ids:
            errors.append(f"{label}.evidence_ids: expected a non-empty list")
        else:
            seen = set()
            for eid in evidence_ids:
                if ref(eid, "evidence", f"{label}.evidence_ids"):
                    if eid in seen:
                        errors.append(f"{label}.evidence_ids: duplicate {eid}")
                    seen.add(eid)
                    if index[eid][1].get("target_id") not in (row.get("head_id"), row.get("tail_id")):
                        errors.append(f"{label}.evidence_ids: {eid} does not match either endpoint")
        key = json.dumps(row, sort_keys=True, ensure_ascii=False)
        if key in relation_keys:
            errors.append(f"{label}: duplicate relation")
        relation_keys.add(key)
    if "demo_at" in data and _timestamp(data["demo_at"]) is None:
        errors.append("demo_at: expected timezone-aware ISO datetime")
    return errors


_SCHEMA = """
CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS entities (id TEXT PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('areas','hotels','shops','dishes')));
CREATE TABLE IF NOT EXISTS areas (id TEXT PRIMARY KEY REFERENCES entities(id), payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS hotels (id TEXT PRIMARY KEY REFERENCES entities(id), area_id TEXT NOT NULL REFERENCES areas(id), payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS shops (id TEXT PRIMARY KEY REFERENCES entities(id), area_id TEXT NOT NULL REFERENCES areas(id), payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS dishes (id TEXT PRIMARY KEY REFERENCES entities(id), shop_id TEXT NOT NULL REFERENCES shops(id), payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS evidence (id TEXT PRIMARY KEY, target_id TEXT NOT NULL REFERENCES entities(id), payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS shop_evidence (shop_id TEXT NOT NULL REFERENCES shops(id), evidence_id TEXT NOT NULL REFERENCES evidence(id), PRIMARY KEY(shop_id,evidence_id));
CREATE TABLE IF NOT EXISTS relations (id INTEGER PRIMARY KEY, head_id TEXT NOT NULL REFERENCES entities(id), tail_id TEXT NOT NULL REFERENCES entities(id), evidence_ids TEXT NOT NULL, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS corrections (id TEXT PRIMARY KEY, shop_id TEXT NOT NULL REFERENCES shops(id), field TEXT NOT NULL CHECK(field IN ('hours','price','address','other')), message TEXT NOT NULL CHECK(length(message) BETWEEN 5 AND 500), status TEXT NOT NULL DEFAULT 'pending' CHECK(status='pending'), created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS trip_ratings (id TEXT PRIMARY KEY, route_id TEXT NOT NULL, stars INTEGER NOT NULL CHECK(stars BETWEEN 1 AND 5), comment TEXT NOT NULL DEFAULT '' CHECK(length(comment) <= 300), created_at TEXT NOT NULL);
"""


class Repository:
    """An SQLite connection owned by its creating thread.

    seed_path=None uses the bundled demo seed. Existing populated databases are
    preserved, including when the supplied seed is missing or has changed.
    Use one Repository per HTTP request/thread (or a single-threaded server).
    """

    def __init__(self, db_path: str | Path, seed_path: str | Path | None = None):
        self.db_path = str(db_path)
        self._lock = threading.RLock()
        self._cached_dataset: dict | None = None
        self._connection = sqlite3.connect(self.db_path, timeout=10)
        try:
            self._connection.execute("PRAGMA foreign_keys=ON")
            self._connection.executescript(_SCHEMA)
            with self._connection:
                self._connection.execute("BEGIN IMMEDIATE")
                self._migrate()
                occupied = any(self._connection.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() for table in (*COLLECTIONS, "metadata", "corrections", "entities"))
                if not occupied:
                    path = Path(seed_path) if seed_path is not None else Path(__file__).resolve().parents[1] / "data" / "demo.json"
                    with path.open(encoding="utf-8") as handle:
                        data = json.load(handle)
                    errors = validate_dataset(data)
                    if errors:
                        raise ValueError("Invalid dataset:\n" + "\n".join(errors))
                    self._seed(data)
        except BaseException:
            # Explicit rollback before close matters on Windows, where an open
            # journal/WAL handle can keep the seed file locked after a failed
            # constructor.
            try:
                self._connection.rollback()
            finally:
                self._connection.close()
            raise

    def _migrate(self) -> None:
        """就地迁移 1.x 的单证据关系，避免旧 SQLite 文件失效。"""
        encode = lambda value: json.dumps(value, ensure_ascii=False, allow_nan=False)
        columns = {row[1] for row in self._connection.execute("PRAGMA table_info(relations)")}
        if "evidence_id" in columns:
            self._connection.execute("ALTER TABLE relations RENAME TO relations_legacy")
            self._connection.execute(
                "CREATE TABLE relations (id INTEGER PRIMARY KEY, head_id TEXT NOT NULL REFERENCES entities(id), "
                "tail_id TEXT NOT NULL REFERENCES entities(id), evidence_ids TEXT NOT NULL, payload TEXT NOT NULL)"
            )
            rows = self._connection.execute(
                "SELECT id,head_id,tail_id,evidence_id,payload FROM relations_legacy").fetchall()
            for rowid, head_id, tail_id, eid, payload in rows:
                row = json.loads(payload)
                row.pop("evidence_id", None)
                ids = row.pop("evidence_ids", None) or ([eid] if eid else [])
                row["evidence_ids"] = ids
                self._connection.execute(
                    "INSERT INTO relations(id,head_id,tail_id,evidence_ids,payload) VALUES (?,?,?,?,?)",
                    (rowid, head_id, tail_id, encode(ids), encode(row)),
                )
            self._connection.execute("DROP TABLE relations_legacy")
        if self._connection.execute("SELECT 1 FROM metadata WHERE key='schema_version'").fetchone():
            self._connection.execute("UPDATE metadata SET payload=? WHERE key='schema_version'", (encode(SCHEMA_VERSION),))

    def _seed(self, data: dict) -> None:
        encode = lambda value: json.dumps(value, ensure_ascii=False, allow_nan=False)
        for key, value in data.items():
            if key not in COLLECTIONS:
                self._connection.execute("INSERT INTO metadata VALUES (?,?)", (key, encode(value)))
        for table in ("areas", "hotels", "shops", "dishes"):
            for row in data[table]:
                self._connection.execute("INSERT INTO entities VALUES (?,?)", (row["id"], table))
                if table == "areas":
                    self._connection.execute("INSERT INTO areas VALUES (?,?)", (row["id"], encode(row)))
                else:
                    fk = row["shop_id"] if table == "dishes" else row["area_id"]
                    self._connection.execute(f"INSERT INTO {table} VALUES (?,?,?)", (row["id"], fk, encode(row)))
        for row in data["evidence"]:
            self._connection.execute("INSERT INTO evidence VALUES (?,?,?)", (row["id"], row["target_id"], encode(row)))
        for shop in data["shops"]:
            self._connection.executemany("INSERT INTO shop_evidence VALUES (?,?)", [(shop["id"], eid) for eid in shop["evidence_ids"]])
        for row in data["relations"]:
            self._connection.execute("INSERT INTO relations(head_id,tail_id,evidence_ids,payload) VALUES (?,?,?,?)", (row["head_id"], row["tail_id"], encode(row["evidence_ids"]), encode(row)))
        self._cached_dataset = copy.deepcopy(data)

    def _load_dataset(self) -> dict:
        with self._lock:
            if self._cached_dataset is None:
                result = {key: json.loads(payload) for key, payload in self._connection.execute("SELECT key,payload FROM metadata ORDER BY rowid")}
                for table in COLLECTIONS:
                    result[table] = [json.loads(row[0]) for row in self._connection.execute(f"SELECT payload FROM {table} ORDER BY rowid")]
                self._cached_dataset = result
            return self._cached_dataset

    def readonly_dataset(self) -> dict:
        """Return cached dataset for read-only callers without copying."""
        return self._load_dataset()

    def dataset(self) -> dict:
        return copy.deepcopy(self._load_dataset())

    def add_correction(self, shop_id: str, field: str, message: str) -> str:
        with self._lock:
            if not isinstance(shop_id, str) or not self._connection.execute("SELECT 1 FROM shops WHERE id=?", (shop_id,)).fetchone():
                raise ValueError("Unknown shop_id")
            if not isinstance(field, str) or field not in CORRECTION_FIELDS:
                raise ValueError("Invalid correction field")
            if not isinstance(message, str) or not 5 <= len(message.strip()) <= 500:
                raise ValueError("Correction message must contain 5..500 characters")
            ident = "COR-" + uuid.uuid4().hex
            with self._connection:
                self._connection.execute("INSERT INTO corrections(id,shop_id,field,message,created_at) VALUES (?,?,?,?,?)", (ident, shop_id, field, message.strip(), datetime.now(timezone.utc).isoformat()))
            return ident

    def list_corrections(self, shop_id: str | None = None, limit: int = 20) -> list[dict]:
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        with self._lock:
            shops_by_id = {s["id"]: s["name"] for s in self._load_dataset().get("shops", [])}
            if shop_id is not None:
                if not isinstance(shop_id, str) or shop_id not in shops_by_id:
                    raise ValueError("Unknown shop_id")
                rows = self._connection.execute(
                    "SELECT id,shop_id,field,message,status,created_at FROM corrections WHERE shop_id=? ORDER BY rowid DESC LIMIT ?",
                    (shop_id, limit),
                ).fetchall()
            else:
                rows = self._connection.execute(
                    "SELECT id,shop_id,field,message,status,created_at FROM corrections ORDER BY rowid DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [
            {
                "id": row[0],
                "shop_id": row[1],
                "shop_name": shops_by_id.get(row[1], row[1]),
                "field": row[2],
                "message": row[3],
                "status": row[4],
                "created_at": row[5],
            }
            for row in rows
        ]

    def add_trip_rating(self, route_id: str, stars: int, comment: str = "") -> str:
        """行程结束后的 1—5 星评价；只做记录，不回写推荐数据。"""
        with self._lock:
            if not isinstance(route_id, str) or not 1 <= len(route_id.strip()) <= 120:
                raise ValueError("route_id 须为 1 至 120 字符")
            if not isinstance(stars, int) or isinstance(stars, bool) or not 1 <= stars <= 5:
                raise ValueError("stars 须为 1 至 5 的整数")
            if not isinstance(comment, str) or len(comment.strip()) > 300:
                raise ValueError("comment 至多 300 字")
            ident = "RATE-" + uuid.uuid4().hex
            with self._connection:
                self._connection.execute(
                    "INSERT INTO trip_ratings(id,route_id,stars,comment,created_at) VALUES (?,?,?,?,?)",
                    (ident, route_id.strip(), stars, comment.strip(), datetime.now(timezone.utc).isoformat()),
                )
            return ident

    def rating_summary(self) -> dict:
        with self._lock:
            row = self._connection.execute(
                "SELECT COUNT(*), COALESCE(AVG(stars), 0) FROM trip_ratings").fetchone()
        return {"total": row[0], "average": round(row[1], 2)}

    def close(self) -> None:
        with self._lock:
            self._connection.close()
