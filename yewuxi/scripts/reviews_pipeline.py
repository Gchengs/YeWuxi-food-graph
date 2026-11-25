"""Run from project root: python scripts/reviews_pipeline.py --help."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.reviews import analyze, export_report, load_export


def main(argv=None):
    parser = argparse.ArgumentParser(description='离线授权评论导出审计；无网络请求')
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--entities', type=Path, required=True)
    parser.add_argument('--decisions', type=Path)
    parser.add_argument('--as-of', required=True, help='带时区的固定计算时刻')
    parser.add_argument('--out', type=Path, required=True, help='必须为新目录，防止覆盖审计记录')
    args = parser.parse_args(argv)
    try:
        read = lambda path: json.loads(path.read_text(encoding='utf-8-sig'))
        registry = read(args.entities)
        shops = registry['shops'] if isinstance(registry, dict) else registry
        result = analyze(load_export(args.input), read(args.manifest), shops, args.as_of,
                         read(args.decisions) if args.decisions else None)
        export_report(result, args.out, args.input, args.manifest, args.entities, args.decisions)
        print(json.dumps(result['summary'], ensure_ascii=False))
        print(f'AUDIT REPORT: {args.out.resolve()}')
        return 0
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(f'INPUT ERROR: {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
