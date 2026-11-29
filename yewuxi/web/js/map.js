'use strict';

import { $, append, button, node, show, time } from './dom.js';
import { areaName } from './api.js';

// GCJ-02 coordinates are shared by 高德 tiles and the demo dataset.
const SCOPE_CENTER = [31.540643, 120.280084];
const markerIndex = new Map();
const fallbackMarkers = new Map();

let map = null;
let markerLayer = null;
let lastScene = null;
let lastFitKey = null;
let retryBound = false;
let tileErrors = 0;

function leaflet() {
  return typeof window !== 'undefined' && window.L && typeof window.L.map === 'function' ? window.L : null;
}

function tileTemplate() {
  const shell = $('map');
  return shell && shell.dataset ? shell.dataset.tiles || '' : '';
}

function setMode(mode) {
  const shell = $('map');
  if (shell && shell.dataset) shell.dataset.mode = mode;
  const badge = $('mapMode');
  if (badge) badge.textContent = mode === 'live' ? '高德底图 · GCJ-02' : '示意底图 · 非导航';
  if (mode === 'live') show($('mapUnavailable'), false);
}

function unavailable(message) {
  const el = $('mapUnavailable');
  if (!el) return;
  el.textContent = message;
  show(el, true);
}

function armLeafletRetry(scene) {
  if (retryBound || typeof window === 'undefined' || !window.addEventListener) return;
  retryBound = true;
  window.addEventListener(
    'load',
    () => {
      if (leaflet()) renderMapScene(scene);
    },
    { once: true },
  );
}

export function initMap() {
  const L = leaflet();
  if (!L || map) return map;
  const container = $('leafletMap');
  if (!container) return null;
  map = L.map(container, {
    center: SCOPE_CENTER,
    zoom: 13,
    minZoom: 10,
    maxZoom: 18,
    zoomControl: false,
    scrollWheelZoom: false,
    attributionControl: true,
  });
  L.control.zoom({ position: 'topright' }).addTo(map);
  const url = tileTemplate();
  if (url) {
    const tiles = L.tileLayer(url, {
      subdomains: ['1', '2', '3', '4'],
      maxZoom: 18,
      maxNativeZoom: 18,
      keepBuffer: 0,
      attribution: '&copy; 高德地图',
    });
    tiles.on('tileerror', () => {
      tileErrors += 1;
      if (tileErrors === 6) unavailable('高德底图暂时不可用，点位与右侧列表仍可正常使用。');
    });
    tiles.on('tileload', () => {
      if (!tileErrors) return;
      tileErrors = 0;
      show($('mapUnavailable'), false);
    });
    tiles.addTo(map);
  }
  markerLayer = L.layerGroup().addTo(map);
  return map;
}

function popupFor(point, scene) {
  const shop = point.shop;
  const wrap = node('div', 'map-popup');
  wrap.append(
    node(
      'p',
      'map-popup-kicker',
      point.type === 'hotel' ? '入住酒店 / STAY' : point.type === 'b' ? 'B 级 · 仅展示' : 'A 级 · 信息较完整',
    ),
  );
  wrap.append(node('h3', 'map-popup-title', shop.name));
  if (point.type === 'hotel') {
    wrap.append(node('p', 'map-popup-meta', `${areaName(shop.area_id)} · ${shop.address || '地址待核验'}`));
    wrap.append(
      node(
        'p',
        'map-popup-meta',
        `参考房价 ${Number.isFinite(shop.price_min) ? `¥${shop.price_min}` : '—'}–${Number.isFinite(shop.price_max) ? `¥${shop.price_max}` : '—'} / 晚 · 虚构酒店`,
      ),
    );
    wrap.append(node('p', 'map-popup-note', '无预订入口 · 距离为估算'));
    return wrap;
  }
  const meta = [areaName(shop.area_id), shop.category, Number.isFinite(shop.avg_price) ? `¥${shop.avg_price}/人` : null]
    .filter(Boolean)
    .join(' · ');
  wrap.append(node('p', 'map-popup-meta', meta));
  if (point.type === 'a') {
    wrap.append(
      node(
        'p',
        'map-popup-meta',
        `${point.walkMinutes != null ? `估算步行 ${point.walkMinutes} 分钟` : '步行距离待核验'} · 预计到店 ${time(point.arrivalAt)}`,
      ),
    );
  }
  wrap.append(node('p', 'map-popup-note', `${shop.hours_label || '营业时间待核验'}（非实时）`));
  const actions = node('div', 'map-popup-actions');
  if (point.type === 'a') actions.append(button('在列表中定位', 'text-btn', () => scene.onSelect(shop.id)));
  actions.append(button('查看证据', 'text-btn', () => scene.onEvidence(shop.id)));
  wrap.append(actions);
  return wrap;
}

function makeMarker(L, point, scene) {
  const icon = L.divIcon({
    className: `map-marker type-${point.type}`,
    html: node('span', 'map-marker-label', point.label),
    iconSize: [34, 34],
    iconAnchor: [17, 17],
    popupAnchor: [0, -18],
  });
  const marker = L.marker([point.shop.lat, point.shop.lng], {
    icon,
    keyboard: true,
    title: point.title,
    alt: point.title,
    riseOnHover: true,
  });
  marker.bindPopup(() => popupFor(point, scene), { maxWidth: 280, minWidth: 236, className: 'night-popup' });
  marker.on('click', () => {
    if (point.type === 'a') scene.onSelect(point.shop.id, true);
    else if (point.type === 'b') scene.onEvidence(point.shop.id);
    else scene.onHotel();
  });
  return marker;
}

function fitScene(scene) {
  const L = leaflet();
  if (!L || !map) return;
  const key = scene.areaId || '';
  if (key === lastFitKey) return;
  const points = [...scene.aPoints, ...scene.bPoints, scene.hotel].filter(
    (p) => p && Number.isFinite(p.shop.lat) && Number.isFinite(p.shop.lng),
  );
  if (!points.length) return;
  const bounds = L.latLngBounds(points.map((p) => [p.shop.lat, p.shop.lng]));
  map.fitBounds(bounds.pad(0.22), { maxZoom: 15 });
  lastFitKey = key;
}

function renderFallback(scene) {
  const host = $('mapPoints');
  if (!host) return;
  const reference = [...(scene.areas || []), ...(scene.hotels || []), ...(scene.shops || [])].filter(
    (p) => Number.isFinite(p.lng) && Number.isFinite(p.lat),
  );
  const lngs = reference.map((p) => p.lng);
  const lats = reference.map((p) => p.lat);
  const minLng = lngs.length ? Math.min(...lngs) : 0;
  const maxLng = lngs.length ? Math.max(...lngs) : 1;
  const minLat = lats.length ? Math.min(...lats) : 0;
  const maxLat = lats.length ? Math.max(...lats) : 1;
  const points = [...scene.aPoints, ...scene.bPoints, scene.hotel].filter(
    (p) => p && Number.isFinite(p.shop.lng) && Number.isFinite(p.shop.lat),
  );
  host.replaceChildren();
  fallbackMarkers.clear();
  points.forEach((point) => {
    const marker = button(point.label, `map-point ${point.type}${scene.selected === point.shop.id ? ' selected' : ''}`, () => {
      if (point.type === 'b') scene.onEvidence(point.shop.id);
      else if (point.type === 'hotel') scene.onHotel();
      else scene.onSelect(point.shop.id, true);
    });
    marker.dataset.shopId = point.shop.id;
    marker.style.left = `${12 + ((point.shop.lng - minLng) / (maxLng - minLng || 1)) * 76}%`;
    marker.style.top = `${14 + (1 - (point.shop.lat - minLat) / (maxLat - minLat || 1)) * 66}%`;
    marker.title = point.title;
    marker.setAttribute('aria-label', point.title);
    marker.setAttribute('aria-pressed', String(scene.selected === point.shop.id));
    host.append(marker);
    fallbackMarkers.set(point.shop.id, marker);
  });
}

export function renderMapScene(scene) {
  lastScene = scene;
  renderFallback(scene);
  const L = leaflet();
  if (!L) {
    setMode('fallback');
    armLeafletRetry(scene);
    return;
  }
  setMode('live');
  const instance = initMap();
  if (!instance || !markerLayer) {
    setMode('fallback');
    return;
  }
  // The fallback layer is display:none in fallback mode; reveal the live layer first,
  // otherwise Leaflet caches a 0×0 container and projects every marker outside the map.
  instance.invalidateSize({ pan: false });
  markerLayer.clearLayers();
  markerIndex.clear();
  const points = [...scene.aPoints, ...scene.bPoints, scene.hotel].filter(
    (p) => p && Number.isFinite(p.shop.lat) && Number.isFinite(p.shop.lng),
  );
  points.forEach((point) => {
    const marker = makeMarker(L, point, scene);
    marker.addTo(markerLayer);
    markerIndex.set(point.shop.id, marker);
  });
  fitScene(scene);
  syncMapSelection(scene.selected);
}

export function syncMapSelection(id) {
  markerIndex.forEach((marker, key) => {
    const el = marker.getElement();
    if (el) el.classList.toggle('selected', key === id);
    marker.setZIndexOffset(key === id ? 1000 : 0);
  });
  document.querySelectorAll('.map-point').forEach((el) => {
    const active = el.dataset.shopId === id;
    el.classList.toggle('selected', active);
    el.setAttribute('aria-pressed', String(active));
  });
}

export function highlightShop(id, active) {
  const marker = markerIndex.get(id);
  if (marker) {
    const el = marker.getElement();
    if (el) el.classList.toggle('hover', active);
    marker.setZIndexOffset(active ? 900 : 0);
  }
  const chip = fallbackMarkers.get(id);
  if (chip) chip.classList.toggle('hover', active);
}

export function focusShop(id) {
  if (!map || !leaflet()) return;
  const marker = markerIndex.get(id);
  if (!marker) return;
  map.flyTo(marker.getLatLng(), Math.max(map.getZoom(), 15), { duration: 0.55 });
  marker.openPopup();
}

export function resetMapView() {
  if (!map || !lastScene) return;
  lastFitKey = '__reset__';
  fitScene(lastScene);
}

export function refreshMapSize() {
  if (!map) return;
  setTimeout(() => map.invalidateSize({ pan: false }), 80);
}

export function initAreaSwitch(areas, shops, onChange) {
  const wrap = $('areaSwitch');
  if (!wrap) return;
  const current = $('areaFilter')?.value || '';
  const countFor = (id) => (shops || []).filter((shop) => !id || shop.area_id === id).length;
  const chips = [];
  const makeChip = (id, name) => {
    const chip = node('button', 'area-chip');
    chip.type = 'button';
    chip.dataset.area = id;
    chip.setAttribute('aria-pressed', String(id === current));
    append(
      chip,
      node('span', 'area-chip-name', name),
      node('span', 'area-chip-count', String(countFor(id))),
    );
    chip.addEventListener('click', () => {
      if ($('areaFilter').value === id) return;
      $('areaFilter').value = id;
      syncAreaSwitch(id);
      onChange(id);
    });
    return chip;
  };
  chips.push(makeChip('', '全部片区'));
  (areas || []).forEach((area) => chips.push(makeChip(area.id, area.name)));
  wrap.replaceChildren(...chips);
  updateAreaSummary(current, areas, shops);
}

export function syncAreaSwitch(id) {
  document.querySelectorAll('.area-chip').forEach((chip) => {
    chip.setAttribute('aria-pressed', String((chip.dataset.area || '') === id));
  });
}

export function updateAreaSummary(id, areas, shops) {
  const el = $('areaSummary');
  if (!el) return;
  const name = id ? (areas || []).find((area) => area.id === id)?.name || '当前片区' : '全部片区';
  const count = (shops || []).filter((shop) => !id || shop.area_id === id).length;
  el.textContent = `${name} · ${count} 家店铺在册`;
}
