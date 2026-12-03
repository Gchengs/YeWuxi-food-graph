"""Build RAG text chunks from the frozen dataset."""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.rag import CHUNKS_PATH, build_chunks, write_chunks  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description='从冻结数据生成 RAG 文本块')
    parser.add_argument('--data', type=Path, default=ROOT / 'data' / 'frozen.json')
    parser.add_argument('--out', type=Path, default=CHUNKS_PATH)
    args = parser.parse_args()

    data = json.loads(args.data.read_text(encoding='utf-8'))
    chunks = build_chunks(data)
    path = write_chunks(chunks, args.out)
    counts = Counter(chunk['type'] for chunk in chunks)
    print(f"WROTE {len(chunks)} chunks -> {path}")
    print(f"  shop={counts.get('shop', 0)} dish={counts.get('dish', 0)} evidence={counts.get('evidence', 0)}")
    print(f"  schema={data.get('schema_version', 'unknown')} mode={data.get('mode', 'unknown')}")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
