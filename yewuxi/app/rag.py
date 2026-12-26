"""Optional semantic recall over attested shop/dish/evidence text.

This module only recalls candidate shops and citations. It never changes
eligibility, evidence validity, or the deterministic ranking in `domain.py`.
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
RAG_DIR = ROOT / 'data' / 'rag'
CHUNKS_PATH = RAG_DIR / 'chunks.jsonl'
INDEX_PATH = RAG_DIR / 'index.jsonl'
META_PATH = RAG_DIR / 'index.meta.json'
KEY_FILE = ROOT / 'data' / '.llm_key'
DEFAULT_BASE_URL = 'http://127.0.0.1:3001/v1'
DEFAULT_MODEL = 'bge-m3'
DEFAULT_LOCAL_MODEL = 'BAAI/bge-small-zh-v1.5'
DEFAULT_TIMEOUT = 30.0
DEFAULT_THRESHOLD = 0.35
FAILED_COOLDOWN_SECONDS = 60.0

_INDEX = None
_INDEX_LOCK = threading.Lock()
_LOCAL_MODELS = {}
_LOCAL_LOCK = threading.Lock()


def _read_key_file():
    if not KEY_FILE.is_file():
        return {}
    try:
        raw = KEY_FILE.read_text(encoding='utf-8').strip()
        if raw.startswith('{'):
            value = json.loads(raw)
            return value if isinstance(value, dict) else {}
        return {'api_key': raw} if raw else {}
    except (OSError, ValueError):
        return {}


def load_embed_config():
    stored = _read_key_file()
    provider = (os.environ.get('YEWUXI_EMBED_PROVIDER') or str(stored.get('embed_provider', ''))
                or 'local').strip().lower()
    api_key = (os.environ.get('YEWUXI_EMBED_API_KEY') or os.environ.get('YEWUXI_LLM_API_KEY')
               or str(stored.get('api_key', ''))).strip()
    base_url = (os.environ.get('YEWUXI_EMBED_BASE_URL') or os.environ.get('YEWUXI_LLM_BASE_URL')
                or str(stored.get('base_url', '')) or DEFAULT_BASE_URL).rstrip('/')
    default_model = DEFAULT_LOCAL_MODEL if provider == 'local' else DEFAULT_MODEL
    model = (os.environ.get('YEWUXI_EMBED_MODEL') or str(stored.get('embed_model', ''))
             or default_model).strip()
    try:
        timeout = float(os.environ.get('YEWUXI_EMBED_TIMEOUT', str(DEFAULT_TIMEOUT)))
    except ValueError:
        timeout = DEFAULT_TIMEOUT
    if urlsplit(base_url).scheme not in ('http', 'https'):
        base_url = DEFAULT_BASE_URL
    return {'provider': provider, 'api_key': api_key, 'base_url': base_url,
            'model': model, 'timeout': timeout}


def _text(*parts):
    values = []
    for part in parts:
        if part is None:
            continue
        value = str(part).strip()
        if value:
            values.append(value)
    return '；'.join(values)


def build_chunks(data):
    """Build citation-safe text chunks from the same dataset the API serves."""
    chunks = []
    shops = data.get('shops', [])
    shop_by_id = {shop['id']: shop for shop in shops}
    area_names = {area['id']: area.get('name', '') for area in data.get('areas', [])}

    for shop in shops:
        signature = '、'.join(shop.get('signature_dishes') or [])
        flags = []
        if shop.get('spicy') is False:
            flags.append('不辣')
        if shop.get('seating') is True:
            flags.append('有座位')
        heritage = shop.get('heritage_years')
        text = _text(shop.get('name'), shop.get('category'), area_names.get(shop.get('area_id')),
                     f'招牌：{signature}' if signature else '',
                     f"人均约{shop['avg_price']}元" if shop.get('avg_price') is not None else '',
                     shop.get('hours_label'),
                     f'经营约{heritage}年' if isinstance(heritage, (int, float)) else '',
                     '、'.join(flags))
        if text:
            chunks.append({'chunk_id': f"shop:{shop['id']}", 'type': 'shop',
                           'shop_id': shop['id'], 'text': text,
                           'meta': {'category': shop.get('category'), 'area_id': shop.get('area_id'),
                                    'is_demo': shop.get('is_demo')}})

    for dish in data.get('dishes', []):
        shop = shop_by_id.get(dish.get('shop_id'))
        text = _text(dish.get('name'), dish.get('category'), dish.get('taste'),
                     dish.get('story_short'), dish.get('origin_area'),
                     f"所属店铺：{shop['name']}" if shop else '',
                     f"价格约{dish['price']}元" if dish.get('price') is not None else '')
        if text:
            chunks.append({'chunk_id': f"dish:{dish['id']}", 'type': 'dish',
                           'shop_id': dish.get('shop_id'), 'text': text,
                           'meta': {'dish_id': dish['id'], 'is_demo': dish.get('is_demo')}})

    for evidence in data.get('evidence', []):
        target_id = evidence.get('target_id')
        shop_id = target_id if target_id in shop_by_id else None
        if shop_id is None:
            shop_id = next((dish.get('shop_id') for dish in data.get('dishes', [])
                            if dish['id'] == target_id), None)
        text = _text(evidence.get('source_title'), evidence.get('quote'), evidence.get('quote_short'),
                     evidence.get('field'),
                     f"观察时间：{evidence['observed_at']}" if evidence.get('observed_at') else '')
        if text:
            chunks.append({'chunk_id': f"evidence:{evidence['id']}", 'type': 'evidence',
                           'shop_id': shop_id, 'evidence_id': evidence['id'], 'text': text,
                           'meta': {'source_type': evidence.get('source_type'),
                                    'source_url': evidence.get('source_url'),
                                    'observed_at': evidence.get('observed_at'),
                                    'field': evidence.get('field'), 'is_demo': evidence.get('is_demo')}})
    return chunks


def cosine(a, b):
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    return dot / (norm_a * norm_b) if norm_a and norm_b else 0.0


def _embed_local(texts, model_name):
    try:
        from fastembed import TextEmbedding
    except ImportError as exc:
        raise RuntimeError('本地 embedding 需要 fastembed；请先运行 pip install fastembed') from exc
    with _LOCAL_LOCK:
        model = _LOCAL_MODELS.get(model_name)
        if model is None:
            model = TextEmbedding(model_name=model_name, cache_dir=str(RAG_DIR / 'models'))
            _LOCAL_MODELS[model_name] = model
        return [[float(value) for value in vector] for vector in model.embed(list(texts))]


def embed_texts(texts, config=None):
    """OpenAI-compatible /embeddings call or a local fastembed model."""
    config = config or load_embed_config()
    if config.get('provider') == 'local':
        return _embed_local(texts, config['model'])
    if not config['api_key']:
        raise RuntimeError('未配置 embedding API key')
    payload = {'model': config['model'], 'input': list(texts)}
    request = Request(config['base_url'] + '/embeddings',
                      data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                      headers={'Content-Type': 'application/json',
                               'Authorization': 'Bearer ' + config['api_key']}, method='POST')
    with urlopen(request, timeout=config['timeout']) as response:
        body = json.loads(response.read().decode('utf-8'))
    data = body.get('data')
    if not isinstance(data, list) or len(data) != len(texts):
        raise ValueError('embedding response size mismatch')
    ordered = sorted(data, key=lambda item: item.get('index', 0))
    vectors = []
    for item in ordered:
        vector = item.get('embedding')
        if not isinstance(vector, list) or not vector:
            raise ValueError('embedding response missing vector')
        vectors.append([float(value) for value in vector])
    dimensions = {len(vector) for vector in vectors}
    if len(dimensions) != 1:
        raise ValueError('embedding dimensions differ within one batch')
    return vectors


class RagIndex:
    """In-memory cosine index. Returns None when embedding is unavailable."""

    def __init__(self, index_path=INDEX_PATH, meta_path=META_PATH, config=None):
        self.index_path = Path(index_path)
        self.meta_path = Path(meta_path)
        self.config = config or load_embed_config()
        self.items = []
        self.model = ''
        self.dim = 0
        self._failed_until = 0.0
        self.load()

    @property
    def available(self):
        return bool(self.items)

    def load(self):
        self.items = []
        if not self.index_path.is_file():
            return
        meta = {}
        if self.meta_path.is_file():
            try:
                meta = json.loads(self.meta_path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                meta = {}
        items = []
        try:
            with self.index_path.open(encoding='utf-8') as handle:
                for line in handle:
                    if not line.strip():
                        continue
                    item = json.loads(line)
                    vector = item.get('vector')
                    if isinstance(vector, list) and vector:
                        items.append(item)
        except (OSError, ValueError):
            self.items = []
            return
        dimensions = {len(item['vector']) for item in items}
        if len(dimensions) > 1:
            self.items = []
            return
        self.items = items
        self.dim = next(iter(dimensions), 0)
        self.model = str(meta.get('model', ''))

    def search(self, text, k=20, threshold=DEFAULT_THRESHOLD, embedder=None):
        if not self.available:
            return []
        if time.monotonic() < self._failed_until:
            return None
        embedder = embedder or embed_texts
        try:
            vector = embedder([text], config=self.config)[0]
        except Exception:
            self._failed_until = time.monotonic() + FAILED_COOLDOWN_SECONDS
            return None
        if len(vector) != self.dim:
            return None
        best = {}
        evidence_best = {}
        for item in self.items:
            score = cosine(vector, item['vector'])
            key = item.get('shop_id') or item['chunk_id']
            if item.get('type') == 'evidence' and item.get('evidence_id'):
                current = evidence_best.get(key)
                if current is None or score > current[0]:
                    evidence_best[key] = (score, item['evidence_id'])
            if score < threshold:
                continue
            if key not in best or score > best[key][0]:
                best[key] = (score, item)
        ranked = sorted(best.values(), key=lambda pair: pair[0], reverse=True)[:k]
        results = []
        for score, item in ranked:
            key = item.get('shop_id') or item['chunk_id']
            evidence_id = item.get('evidence_id')
            if not evidence_id and key in evidence_best:
                evidence_id = evidence_best[key][1]
            results.append({'chunk_id': item['chunk_id'], 'type': item.get('type'),
                            'shop_id': item.get('shop_id'), 'evidence_id': evidence_id,
                            'text': item.get('text', ''), 'score': round(score, 4)})
        return results


def get_rag_index():
    global _INDEX
    with _INDEX_LOCK:
        if _INDEX is None or not _INDEX.available:
            _INDEX = RagIndex()
        return _INDEX


def reset_rag_index():
    global _INDEX
    with _INDEX_LOCK:
        _INDEX = None


def write_chunks(chunks, path=CHUNKS_PATH):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', encoding='utf-8') as handle:
        for chunk in chunks:
            handle.write(json.dumps(chunk, ensure_ascii=False, allow_nan=False) + '\n')
    return path


def write_index(chunks, vectors, path=INDEX_PATH, meta_path=META_PATH, model='', extra=None):
    path = Path(path)
    meta_path = Path(meta_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if len(chunks) != len(vectors):
        raise ValueError('chunk/vector count mismatch')
    dimensions = {len(vector) for vector in vectors}
    if len(dimensions) != 1:
        raise ValueError('embedding dimensions differ')
    temporary = path.with_suffix(path.suffix + '.tmp')
    with temporary.open('w', encoding='utf-8') as handle:
        for chunk, vector in zip(chunks, vectors):
            row = {key: chunk[key] for key in ('chunk_id', 'type', 'shop_id', 'evidence_id', 'text') if key in chunk}
            row['vector'] = vector
            handle.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + '\n')
    os.replace(temporary, path)
    meta = {'model': model, 'dim': next(iter(dimensions)), 'count': len(chunks),
            'built_at': datetime.now().astimezone().isoformat(), **(extra or {})}
    meta_tmp = meta_path.with_suffix(meta_path.suffix + '.tmp')
    meta_tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(meta_tmp, meta_path)
    return path
