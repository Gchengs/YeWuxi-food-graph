"""Offline, auditable review-export pipeline. No network, scraping, or sentiment verdicts."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
import shutil
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from statistics import NormalDist
from urllib.parse import urlsplit

VERSION = 'reviews-1.0'
PLATFORMS = {'douyin', 'bilibili', 'dianping', 'meituan', 'xiaohongshu', 'other'}
REQUIRED = ('review_id', 'platform', 'source_url', 'observed_at', 'text', 'entity_name', 'provenance')
DISCLAIMER = ('本分数是授权导出样本中经去重的跨平台均衡提及份额，不是客流、居民偏好或真实城市人气。'
              '区间仅在有效独立样本假设下描述抽样波动，不覆盖平台选择偏差、漏采、协同账号或分类错误；'
              '可疑标记不是广告、虚假评论或恶意抹黑事实结论。')


def digest(value: bytes | str) -> str:
    return hashlib.sha256(value.encode('utf-8') if isinstance(value, str) else value).hexdigest()


def timestamp(value: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError('timestamp must be a timezone-aware ISO8601 string')
    try:
        result = datetime.fromisoformat(value)
        if result.tzinfo is None:
            raise ValueError()
        return result.astimezone(timezone.utc)
    except ValueError:
        raise ValueError('timestamp must be a timezone-aware ISO8601 string') from None


def normalize_text(value: str) -> str:
    value = unicodedata.normalize('NFKC', value)
    value = ''.join(c for c in value if unicodedata.category(c) != 'Cf')
    return re.sub(r'\s+', ' ', value).strip()


def entity_key(value: str) -> str:
    return re.sub(r'[\s·・]', '', normalize_text(value)).casefold()


class ExportTable(HTMLParser):
    """Only an explicitly marked table is an export. Never executes HTML/scripts."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.active = False
        self.table_count = 0
        self.rows = []
        self.row = None
        self.cell = None
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'table' and 'data-review-export' in attrs:
            if self.active:
                raise ValueError('nested export tables are unsupported')
            self.active = True
            self.table_count += 1
        if not self.active:
            return
        if tag in ('script', 'style'):
            self.skip += 1
        elif tag == 'tr':
            self.row = []
        elif tag in ('td', 'th'):
            self.cell = []
        elif tag == 'br' and self.cell is not None:
            self.cell.append('\n')

    def handle_data(self, data):
        if self.active and self.cell is not None and not self.skip:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if not self.active:
            return
        if tag in ('script', 'style'):
            self.skip = max(0, self.skip - 1)
        elif tag in ('td', 'th') and self.cell is not None and self.row is not None:
            self.row.append(''.join(self.cell).strip())
            self.cell = None
        elif tag == 'tr' and self.row is not None:
            self.rows.append(self.row)
            self.row = None
        elif tag == 'table':
            self.active = False


def load_export(path: str | Path) -> list:
    path = Path(path)
    if path.stat().st_size > 20 * 1024 * 1024:
        raise ValueError('export exceeds 20 MiB; split into audited batches')
    text = path.read_text(encoding='utf-8-sig')
    suffix = path.suffix.lower()
    if suffix == '.json':
        obj = json.loads(text)
        rows = obj.get('reviews') if isinstance(obj, dict) else obj
        if not isinstance(rows, list):
            raise ValueError('JSON must be a review list or {reviews: [...]}')
        return rows
    if suffix == '.csv':
        reader = csv.reader(io.StringIO(text))
        matrix = list(reader)
    elif suffix in ('.html', '.htm'):
        parser = ExportTable()
        parser.feed(text)
        parser.close()
        if parser.table_count != 1 or parser.active:
            raise ValueError('HTML requires one closed table[data-review-export]')
        matrix = parser.rows
    else:
        raise ValueError('supported export extensions: .json .csv .html .htm')
    if not matrix or len(set(matrix[0])) != len(matrix[0]):
        raise ValueError('export needs unique column names')
    headers = matrix[0]
    if not set(REQUIRED) <= set(headers):
        raise ValueError('missing required export columns')
    rows = []
    for cells in matrix[1:]:
        if len(cells) != len(headers):
            raise ValueError('table row column count mismatch')
        row = dict(zip(headers, cells))
        try:
            row['provenance'] = json.loads(row['provenance'])
        except (json.JSONDecodeError, TypeError):
            # Preserve an invalid row for quarantine, never silently skip it.
            pass
        rows.append(row)
    return rows


def validate_manifest(manifest: dict, as_of: datetime):
    if not isinstance(manifest, dict):
        raise ValueError('manifest must be an object')
    for key in ('authorization_ref', 'exporter', 'exported_at', 'sampling_method'):
        if not isinstance(manifest.get(key), str) or not manifest[key].strip():
            raise ValueError(f'manifest.{key} is required')
    if type(manifest.get('is_demo')) is not bool:
        raise ValueError('manifest.is_demo must explicitly be true or false')
    if timestamp(manifest['exported_at']) > as_of:
        raise ValueError('exported_at is after as_of')
    if not isinstance(manifest.get('platforms'), list) or not manifest['platforms']:
        raise ValueError('manifest.platforms must list expected platforms')
    if any(not isinstance(p, str) or p not in PLATFORMS for p in manifest['platforms']):
        raise ValueError('unknown manifest platform')
    if len(set(manifest['platforms'])) != len(manifest['platforms']):
        raise ValueError('duplicate manifest platform')


def validate_review(row: object, manifest: dict, as_of: datetime) -> list[str]:
    if not isinstance(row, dict):
        return ['record is not an object']
    errors = []
    for key in REQUIRED[:-1]:
        if not isinstance(row.get(key), str) or not row[key].strip():
            errors.append(f'{key}: nonempty string required')
    if row.get('platform') not in manifest['platforms'] if isinstance(row.get('platform'), str) else True:
        errors.append('platform: not declared in manifest')
    if isinstance(row.get('source_url'), str):
        try:
            url = urlsplit(row['source_url'])
            if url.scheme not in ('http', 'https') or not url.hostname or url.username or url.password:
                errors.append('source_url: absolute HTTP(S) without userinfo required')
        except ValueError:
            errors.append('source_url: invalid URL')
    for key in ('observed_at', 'published_at'):
        if key not in row or row[key] in (None, ''):
            continue
        try:
            dt = timestamp(row[key])
            if dt > as_of or dt > timestamp(manifest['exported_at']):
                errors.append(f'{key}: after export/as_of')
            if key == 'published_at' and dt > timestamp(row['observed_at']):
                errors.append('published_at: after observed_at')
        except ValueError as exc:
            errors.append(f'{key}: {exc}')
    if isinstance(row.get('text'), str) and (not normalize_text(row['text']) or len(row['text']) > 20000):
        errors.append('text: empty after cleaning or exceeds 20000 characters')
    for key in ('entity_id', 'address', 'author_key'):
        if key in row and row[key] is not None and not isinstance(row[key], str):
            errors.append(f'{key}: string or null required')
    provenance = row.get('provenance')
    if not isinstance(provenance, dict):
        errors.append('provenance: object required')
    else:
        for key in ('export_ref', 'record_locator', 'root_source_id'):
            if not isinstance(provenance.get(key), str) or not provenance[key].strip():
                errors.append(f'provenance.{key}: nonempty string required')
    return errors


def resolve_entity(row: dict, shops: list[dict]) -> tuple[str | None, str, list[str]]:
    """Exact branch ID, or unique normalized name/alias (+address); no fuzzy merges."""
    ids = {shop['id']: shop for shop in shops}
    ident = row.get('entity_id')
    if ident:
        if ident not in ids:
            return None, 'unknown_entity_id', []
        shop = ids[ident]
        names = [shop['name'], *shop.get('aliases', [])]
        if entity_key(row['entity_name']) not in {entity_key(n) for n in names}:
            return None, 'id_name_conflict', [ident]
        if row.get('address') and entity_key(row['address']) != entity_key(shop.get('address', '')):
            return None, 'id_address_conflict', [ident]
        return ident, 'explicit_id', [ident]
    candidates = [s for s in shops if entity_key(row['entity_name']) in
                  {entity_key(n) for n in [s['name'], *s.get('aliases', [])]}]
    if row.get('address'):
        candidates = [s for s in candidates if entity_key(row['address']) == entity_key(s.get('address', ''))]
    if len(candidates) == 1:
        return candidates[0]['id'], 'unique_exact_name_address', [candidates[0]['id']]
    return None, 'ambiguous' if candidates else 'unmatched', [s['id'] for s in candidates]


RULES = (
    ('AD_DISCLOSURE', r'广告|赞助|商业合作|付费推广|品牌合作|#ad\b|sponsored', '存在商业披露词；不表示虚假，复核是否影响样本用途'),
    ('PROMO_CALL_TO_ACTION', r'优惠码|领券|团购链接|点击.*链接|私信.*(优惠|购买)|下单|返现', '促销行动词；可能为营销或普通分享，须人工复核'),
    ('ABSOLUTE_PROMISE', r'全网第一|全城最好|百分百|保证.*好吃|闭眼冲', '绝对化表达；结合上下文复核，单条不定性暗广'),
    ('COORDINATED_ATTACK_CALL', r'一起.*(差评|举报)|刷.*差评|搞垮|水军.*(黑|差评)|不去.*也.*差评', '疑似号召协同负评；不判定指控真假或作者意图'),
)


def flag_record(text: str) -> list[dict]:
    flags = []
    for code, pattern, explanation in RULES:
        match = re.search(pattern, text, re.I)
        if match:
            flags.append({'code': code, 'evidence': match.group(0), 'reason': explanation})
    return flags


def analyze(rows: list, manifest: dict, shops: list[dict], as_of: str, decisions: list | None = None) -> dict:
    at = timestamp(as_of)
    validate_manifest(manifest, at)
    # Keep entity scope explicit; never infer branches from proximity.
    if len({s['id'] for s in shops}) != len(shops):
        raise ValueError('entity IDs must be unique')
    if any(s.get('is_demo') is not manifest['is_demo'] for s in shops):
        raise ValueError('entity registry and review manifest demo/real modes differ')
    records = []
    for position, raw in enumerate(rows, 1):
        serialized = json.dumps(raw, ensure_ascii=False, sort_keys=True, allow_nan=False)
        record = {'row_number': position, 'record_hash': digest(serialized), 'raw': raw,
                  'errors': validate_review(raw, manifest, at), 'flags': [], 'entity_id': None,
                  'status': 'quarantined', 'decision': None}
        if record['errors']:
            records.append(record)
            continue
        clean = normalize_text(raw['text'])
        ident, method, candidates = resolve_entity(raw, shops)
        record.update(platform=raw['platform'], source_url=raw['source_url'], observed_at=raw['observed_at'],
                      content_hash=digest(raw['text']), normalized_hash=digest(clean.casefold()), text_clean=clean,
                      provenance=raw['provenance'], entity_id=ident, entity_resolution=method,
                      entity_candidates=candidates, flags=flag_record(clean), status='candidate')
        if ident is None:
            record['flags'].append({'code': 'ENTITY_REVIEW', 'evidence': method, 'reason': '实体未唯一映射，需核对具体门店'})
        records.append(record)
    valid = [r for r in records if not r['errors']]
    groups = defaultdict(list)
    for r in valid:
        groups[(r['entity_id'], r['normalized_hash'])].append(r)
    for members in groups.values():
        if len(members) > 1:
            for r in members:
                r['flags'].append({'code': 'REPEATED_TEXT', 'evidence': f'{len(members)} records',
                                   'reason': '同实体规范化文本重复，可能转载/模板/重复导出，人工判断，不删除'})
    by_id = defaultdict(set)
    for r in valid:
        by_id[(r['platform'], r['raw']['review_id'])].add(r['content_hash'])
    # Sliding one-hour publication window, never use export/observation time as burst evidence.
    by_entity = defaultdict(list)
    for r in valid:
        if r['entity_id'] and r['raw'].get('published_at'):
            by_entity[(r['entity_id'], r['platform'])].append(r)
        if len(by_id[(r['platform'], r['raw']['review_id'])]) > 1:
            r['flags'].append({'code': 'REVIEW_ID_CONFLICT', 'evidence': r['raw']['review_id'], 'reason': '同平台评论ID对应不同原文；保留版本并复核'})
    for members in by_entity.values():
        ordered = sorted(members, key=lambda r: timestamp(r['raw']['published_at']))
        suspect = set()
        for i, start in enumerate(ordered):
            window = []
            for r in ordered[i:]:
                if (timestamp(r['raw']['published_at']) - timestamp(start['raw']['published_at'])).total_seconds() > 3600:
                    break
                window.append(r)
            # Repeated import of a single source must not manufacture a burst.
            if len({r['raw']['review_id'] for r in window}) >= 5:
                suspect.update(r['row_number'] for r in window)
        for r in members:
            if r['row_number'] in suspect:
                r['flags'].append({'code': 'TEMPORAL_BURST', 'evidence': '>=5 distinct review IDs / 60 min',
                                   'reason': '发帖集中可能源于活动、热点或协同；单独不判断操纵'})
    decision_map = {}
    for decision in decisions or []:
        if not isinstance(decision, dict) or any(not isinstance(decision.get(k), str) or not decision[k].strip()
                for k in ('record_hash', 'reviewer', 'reason', 'decided_at', 'action')):
            raise ValueError('decision requires record_hash/reviewer/reason/decided_at/action')
        if decision['action'] not in ('include', 'exclude') or timestamp(decision['decided_at']) > at:
            raise ValueError('invalid or future decision')
        if decision['record_hash'] in decision_map:
            raise ValueError('multiple decisions for one record; supply one reviewed snapshot')
        if decision['record_hash'] not in {r['record_hash'] for r in records}:
            raise ValueError('decision record_hash not found')
        decision_map[decision['record_hash']] = decision
    for r in records:
        r['decision'] = decision_map.get(r['record_hash'])
        if r['errors']:
            continue
        if r['entity_id'] is None:
            r['status'] = 'needs_entity_review'
        elif r['decision']:
            r['status'] = 'accepted' if r['decision']['action'] == 'include' else 'excluded_by_reviewer'
        else:
            r['status'] = 'pending_review' if r['flags'] else 'accepted'
    return {'pipeline_version': VERSION, 'as_of': at.isoformat(), 'manifest': manifest,
            'disclaimer': DISCLAIMER, 'records': records,
            'summary': {'input_rows': len(records), 'statuses': dict(Counter(r['status'] for r in records)),
                        'flags': dict(Counter(f['code'] for r in records for f in r['flags']))},
            'scores': score_records(records, shops, manifest['platforms']),
            'sensitivity_all_valid': score_records(records, shops, manifest['platforms'], include_pending=True)}


def wilson(successes: int, total: int, z: float = 1.95996398454) -> list[float] | None:
    if not total:
        return None
    p = successes / total
    denominator = 1 + z*z/total
    middle = (p + z*z/(2*total)) / denominator
    radius = z * math.sqrt(p*(1-p)/total + z*z/(4*total*total)) / denominator
    return [max(0, middle-radius), min(1, middle+radius)]


def independent_units(records: list[dict], include_pending: bool = False) -> list[dict]:
    """Stable dedup: content/root-source globally per entity; author/platform/entity once."""
    selected = [r for r in records if not r['errors'] and r['entity_id'] and
                (include_pending or r['status'] == 'accepted')]
    selected.sort(key=lambda r: (r['observed_at'], r['platform'], r['record_hash']))
    seen = set()
    units = []
    for r in selected:
        raw = r['raw']
        keys = [('content', r['entity_id'], r['normalized_hash']),
                ('root', r['entity_id'], raw['provenance']['root_source_id']),
                ('id', r['platform'], raw['review_id'])]
        if raw.get('author_key'):
            keys.append(('author', r['entity_id'], r['platform'], raw['author_key']))
        duplicate = any(k in seen for k in keys)
        seen.update(keys)
        if not duplicate:
            units.append(r)
    return units


def score_records(records: list[dict], shops: list[dict], expected_platforms: list[str], include_pending=False) -> dict:
    units = independent_units(records, include_pending)
    totals = Counter(r['platform'] for r in units)
    active = sorted(totals)
    z = NormalDist().inv_cdf(1 - .05/(2*len(active))) if active else 1.96
    items = []
    for shop in shops:
        per_platform = []
        lower = upper = shares = 0
        for platform in active:
            n = totals[platform]
            hits = sum(r['platform'] == platform and r['entity_id'] == shop['id'] for r in units)
            ci = wilson(hits, n, z)
            lower += ci[0]
            upper += ci[1]
            shares += hits/n
            per_platform.append({'platform': platform, 'units': hits, 'denominator': n, 'share': hits/n,
                                 'conditional_interval': ci})
        matches = [r for r in units if r['entity_id'] == shop['id']]
        count = len(active)
        items.append({'entity_id': shop['id'], 'name': shop['name'],
                      'sample_popularity_score': round(100*shares/count, 4) if count else None,
                      'conditional_95_interval': [round(100*lower/count, 4), round(100*upper/count, 4)] if count else None,
                      'eligible_units': len(matches), 'platforms_with_mentions': len({r['platform'] for r in matches}),
                      'platform_breakdown': per_platform,
                      'missing_author_count': sum(not r['raw'].get('author_key') for r in matches),
                      'observed_range': [min((r['observed_at'] for r in matches), default=None), max((r['observed_at'] for r in matches), default=None)],
                      'coverage_warning': '样本有限/平台缺失' if len(matches) < 20 or set(active) != set(expected_platforms) else '仍是非概率导出样本'} )
    items.sort(key=lambda r: (-(r['sample_popularity_score'] or 0), r['entity_id']))
    return {'metric': 'platform-balanced sampled mention share × 100', 'items': items,
            'unique_units': len(units), 'active_platforms': active,
            'expected_platforms': expected_platforms, 'missing_platforms': sorted(set(expected_platforms)-set(active)),
            'platform_denominators': dict(totals), 'is_population_estimate': False,
            'interval_method': 'Bonferroni-adjusted Wilson per platform, averaged bounds; conditional independent-unit approximation',
            'selection_bias_warning': DISCLAIMER}


def export_report(result: dict, out: str | Path, input_path: str | Path, manifest_path: str | Path,
                  registry_path: str | Path, decisions_path: str | Path | None = None) -> None:
    """New run directory only. Preserve exact input bytes alongside hash manifest."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    archives = out / 'inputs'
    archives.mkdir()
    inputs = []
    for label, file in [('reviews', input_path), ('manifest', manifest_path), ('entities', registry_path), ('decisions', decisions_path)]:
        if file is None:
            continue
        file = Path(file)
        destination = archives / (label + file.suffix.lower())
        shutil.copyfile(file, destination)
        inputs.append({'role': label, 'original_name': file.name, 'archive_path': destination.relative_to(out).as_posix(),
                       'sha256': digest(destination.read_bytes())})
    result = {**result, 'input_files': inputs}
    (out / 'report.json').write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    review_queue = [r for r in result['records'] if r['flags'] or r['errors'] or r['status'] != 'accepted']
    (out / 'review_queue.json').write_text(json.dumps(review_queue, ensure_ascii=False, indent=2), encoding='utf-8')
    # Formula injection is escaped in CSV only; original text remains in JSON/archive.
    def cell(value):
        text = str(value)
        return "'" + text if text.lstrip().startswith(('=', '+', '-', '@')) else text
    with (out / 'scores.csv').open('w', newline='', encoding='utf-8-sig') as handle:
        fields = ['entity_id', 'name', 'sample_popularity_score', 'conditional_95_interval', 'eligible_units', 'platforms_with_mentions', 'coverage_warning']
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for item in result['scores']['items']:
            writer.writerow({k: cell(item[k]) for k in fields})
    lines = ['# 多平台评论导出审计报告', '', DISCLAIMER, '',
             f'- Pipeline: {VERSION}', f'- As of: {result["as_of"]}',
             f'- Mode: {"SYNTHETIC DEMO" if result["manifest"]["is_demo"] else "declared authorized export"}',
             f'- 输入记录: {result["summary"]["input_rows"]}',
             f'- 状态: {json.dumps(result["summary"]["statuses"], ensure_ascii=False)}',
             f'- 主分数有效去重单元: {result["scores"]["unique_units"]}',
             f'- 缺失平台: {", ".join(result["scores"]["missing_platforms"]) or "无（仅声明覆盖）"}', '',
             '全量原始记录、hash、provenance、flags、人工决定见 report.json；待复核见 review_queue.json。',
             '分数见 scores.csv。sensitivity_all_valid 包含所有有效已映射记录（含已人工排除），用于观察规则影响，不作为推荐。',
             '区间不包含采样选择偏差；没有数据时分数/区间为 null，不填零、不补平台数据。',
             '广告/暗广/协同负评标记均是待核线索；普通负评不因负面情绪单独降权。']
    (out / 'README.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
