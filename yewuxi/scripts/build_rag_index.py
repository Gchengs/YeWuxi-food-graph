"""Embed RAG chunks through an OpenAI-compatible /embeddings endpoint."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.rag import (  # noqa: E402
    CHUNKS_PATH,
    INDEX_PATH,
    META_PATH,
    embed_texts,
    load_embed_config,
    write_index,
)


def main():
    parser = argparse.ArgumentParser(description='用本地 fastembed 或 OpenAI 兼容 /embeddings 建立 RAG 索引')
    parser.add_argument('--chunks', type=Path, default=CHUNKS_PATH)
    parser.add_argument('--out', type=Path, default=INDEX_PATH)
    parser.add_argument('--meta', type=Path, default=META_PATH)
    parser.add_argument('--model', default='', help='覆盖 YEWUXI_EMBED_MODEL')
    parser.add_argument('--provider', choices=('api', 'local'), default='', help='覆盖 YEWUXI_EMBED_PROVIDER')
    parser.add_argument('--batch', type=int, default=16)
    parser.add_argument('--limit', type=int, default=0, help='只建前 N 条，便于试跑')
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()

    if not args.chunks.is_file():
        print(f'ERROR chunks not found: {args.chunks}; run scripts/build_rag_chunks.py first')
        return 2
    chunks = [json.loads(line) for line in args.chunks.read_text(encoding='utf-8').splitlines() if line.strip()]
    if args.limit:
        chunks = chunks[:args.limit]
    if not chunks:
        print('ERROR no chunks')
        return 2
    if args.dry_run:
        print(f'DRY RUN: {len(chunks)} chunks; model={args.model or "config default"}')
        for chunk in chunks[:3]:
            print(f"  {chunk['chunk_id']} | {chunk['text'][:80]}")
        return 0

    config = load_embed_config()
    if args.provider:
        config = {**config, 'provider': args.provider,
                  'model': args.model or ('BAAI/bge-small-zh-v1.5' if args.provider == 'local' else config['model'])}
    elif args.model:
        config = {**config, 'model': args.model}
    if config.get('provider') != 'local' and not config['api_key']:
        print('ERROR YEWUXI_EMBED_API_KEY / YEWUXI_LLM_API_KEY / data/.llm_key is missing')
        return 2
    print(f"provider={config.get('provider', 'api')} model={config['model']}")
    batch_size = max(1, args.batch)
    vectors = []
    for start in range(0, len(chunks), batch_size):
        batch = chunks[start:start + batch_size]
        try:
            vectors.extend(embed_texts([chunk['text'] for chunk in batch], config=config))
        except Exception as exc:
            print(f'EMBEDDING_FAILED at {start + 1}-{start + len(batch)}: {type(exc).__name__}: {exc}')
            print('未写入索引；配置可用的 embedding 提供方后重试。')
            return 1
        print(f'  embedded {min(start + len(batch), len(chunks))}/{len(chunks)}')
    if len(vectors) != len(chunks):
        print(f'ERROR vector count {len(vectors)} != chunk count {len(chunks)}')
        return 1
    path = write_index(chunks, vectors, args.out, args.meta, model=config['model'],
                       extra={'source': str(args.chunks)})
    print(f'WROTE {len(chunks)} vectors (dim={len(vectors[0])}) -> {path}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
