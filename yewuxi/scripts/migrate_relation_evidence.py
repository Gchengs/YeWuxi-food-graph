"""把关系从 evidence_id（单条）迁移到 evidence_ids（双端数组）。

对每一端，如果还没有指向它的证据，就补一条该端可用的支撑证据：
shop → hours，dish → price，hotel → address，area 无证据可补。
幂等：已是数组的关系只做去重与补齐，不会重复追加。

用法：
    python scripts/migrate_relation_evidence.py --dry-run
    python scripts/migrate_relation_evidence.py
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.schema import SCHEMA_VERSION
from app.storage import validate_dataset

DEFAULT_PATHS = tuple(ROOT / "data" / name for name in ("frozen.json", "demo.json", "candidates.json"))
PREFERRED_FIELDS = {
    "shop": ("hours", "price", "address"),
    "dish": ("price",),
    "hotel": ("address",),
    "area": (),
}


def migrate(data: dict) -> tuple[int, int]:
    evidence = defaultdict(dict)
    for item in data["evidence"]:
        if item.get("result") == "supports":
            evidence[item["target_id"]].setdefault(item.get("field"), item["id"])

    single = double = 0
    for row in data["relations"]:
        ids = list(row.get("evidence_ids") or ([row["evidence_id"]] if row.get("evidence_id") else []))
        covered = {item["target_id"] for item in data["evidence"] if item["id"] in ids}
        for end in ("head", "tail"):
            target, kind = row[f"{end}_id"], row[f"{end}_type"]
            if target in covered:
                continue
            for field in PREFERRED_FIELDS.get(kind, ()):
                eid = evidence.get(target, {}).get(field)
                if eid:
                    ids.append(eid)
                    covered.add(target)
                    break
        row.pop("evidence_id", None)
        row["evidence_ids"] = list(dict.fromkeys(ids))
        if len(row["evidence_ids"]) >= 2:
            double += 1
        else:
            single += 1
    data["schema_version"] = SCHEMA_VERSION
    return single, double


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="关系证据迁移到 evidence_ids")
    parser.add_argument("paths", nargs="*", type=Path, default=list(DEFAULT_PATHS))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    ok = True
    for path in args.paths:
        data = json.loads(path.read_text(encoding="utf-8"))
        single, double = migrate(data)
        errors = validate_dataset(data)
        print(f"{path.name}: 关系 {len(data['relations'])}（双端 {double} / 单端 {single}）")
        for error in errors:
            print(f"  INVALID: {error}", file=sys.stderr)
        ok = ok and not errors
        if not errors and not args.dry_run:
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.dry_run:
        print("dry-run：未写入")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
