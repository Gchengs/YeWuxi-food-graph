"""Usage: python scripts/validate_data.py [path/to/dataset.json]."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.storage import COLLECTIONS, validate_dataset


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate a frozen dataset, its enums and all references")
    parser.add_argument("path", nargs="?", type=Path, default=ROOT / "data" / "frozen.json")
    args = parser.parse_args(argv)
    try:
        with args.path.open(encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        print(f"INVALID: {exc}", file=sys.stderr)
        return 1
    errors = validate_dataset(data)
    if errors:
        for error in errors:
            print(f"INVALID: {error}", file=sys.stderr)
        return 1
    print("VALID: " + ", ".join(f"{key}={len(data[key])}" for key in COLLECTIONS))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
