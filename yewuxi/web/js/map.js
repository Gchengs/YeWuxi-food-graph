'use strict';

import { $, append, button, node, show, time } from './dom.js';
import { areaName } from './api.js';

// GCJ-02 coordinates are shared by 高德 tiles and the demo dataset.
const SCOPE_CENTER = [31.540643, 120.280084];
// Keep recommended markers above the rest at every zoom level.
const Z_BASE = { pick: 600, hotel: 400, a: 300, b: 100, c: 0 };
// Marker footprints in px; small display dots only need a tight separation.
const MARKER_SIZE = { pick: 34, hotel: 34, a: 18, b: 14, c: 14 };
const markerIndex = new Map();
const fallbackMarkers = new Map();
let routeLayer = null;
let navLayer = null;
let meLayer = null;
let meMarker = null;
let manualLocate = false;
let mapClickHandler = null;

let map = null;
let markerLayer = null;
let lastScene = null;
let lastFitKey = null;
let retryBound = false;
let tileErrors = 0;

// 浏览器定位给的是 WGS-84，底图与数据集是 GCJ-02；不换算会整体偏 300—500 米。
const GCJ_A = 6378245;
const GCJ_EE = 0.00669342162296594323;

function outOfChina(lng, lat) {
  return lng < 72.004 || lng > 137.8347 || lat < 0.8293 || lat > 55.8271;
}

function transformLat(x, y) {
  let ret = -100 + 2 * x + 3 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * Math.sqrt(Math.abs(x));
  ret += ((20 * Math.sin(6 * x * Math.PI) + 20 * Math.sin(2 * x * Math.PI)) * 2) / 3;
  ret += ((20 * Math.sin(y * Math.PI) + 40 * Math.sin((y / 3) * Math.PI)) * 2) / 3;
  ret += ((160 * Math.sin((y / 12) * Math.PI) + 320 * Math.sin((y * Math.PI) / 30)) * 2) / 3;
  return ret;
}

function transformLng(x, y) {
  let ret = 300 + x + 2 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * Math.sqrt(Math.abs(x));
  ret += ((20 * Math.sin(6 * x * Math.PI) + 20 * Math.sin(2 * x * Math.PI)) * 2) / 3;
  ret += ((20 * Math.sin(x * Math.PI) + 40 * Math.sin((x / 3) * Math.PI)) * 2) / 3;
  ret += ((150 * Math.sin((x / 12) * Math.PI) + 300 * Math.sin((x / 30) * Math.PI)) * 2) / 3;
  return ret;
}

export function wgs84ToGcj02(lng, lat) {
  if (outOfChina(lng, lat)) return { lng, lat };
  let dLat = transformLat(lng - 105, lat - 35);
  let dLng = transformLng(lng - 105, lat - 35);
  const radLat = (lat / 180) * Math.PI;
  let magic = Math.sin(radLat);
  magic = 1 - GCJ_EE * magic * magic;
  const sqrtMagic = Math.sqrt(magic);
  dLat = (dLat * 180) / (((GCJ_A * (1 - GCJ_EE)) / (magic * sqrtMagic)) * Math.PI);
  dLng = (dLng * 180) / ((GCJ_A / sqrtMagic) * Math.cos(radLat) * Math.PI);
  return { lng: lng + dLng, lat: lat + dLat };
}

export function setManualLocate(on) {
  manualLocate = Boolean(on);
  const shell = $('map');
  if (shell && shell.dataset) shell.dataset.locate = manualLocate ? 'manual' : '';
  if (map && leaflet()) {
    const container = map.getContainer();
    if (container && container.style) container.style.cursor = manualLocate ? 'crosshair' : '';
  }
}

export function isManualLocate() {
  return manualLocate;
}

export function placeMe(point) {
  const L = leaflet();
  if (!L || !map) return false;
  if (!meLayer) meLayer = L.layerGroup().addTo(map);
  if (meMarker) meMarker.remove();
  const icon = L.divIcon({
    className: 'map-marker type-me',
    html: node('span', 'map-marker-label', '我'),
    iconSize: [30, 30],
    iconAnchor: [15, 15],
    popupAnchor: [0, -17],
  });
  meMarker = L.marker([point.lat, point.lng], { icon, keyboard: true, title: point.name || '我的位置', alt: point.name || '我的位置', zIndexOffset: 900 });
  meMarker.bindPopup(() => {
    const wrap = node('div', 'map-popup');
    wrap.append(node('h3', 'map-popup-title', point.name || '我的位置'));
    wrap.append(node('p', 'map-popup-meta', point.note || '已作为步行起点'));
    return wrap;
  }, { maxWidth: 260, minWidth: 200, className: 'night-popup' });
  meMarker.addTo(meLayer);
  return true;
}

export function clearMe() {
  if (meMarker) meMarker.remove();
  meMarker = null;
}

export function flyToPoint(point, zoom = 16) {
  if (!map || !leaflet()) return;
  map.flyTo([point.lat, point.lng], Math.max(map.getZoom(), zoom), { duration: 0.6 });
}

// 把路线站点标在地图上，并按顺序编号。这里不画连线：本页没有真实路网，
// 直线只会冒充导航路径，实际步行请走「去高德导航」。
export function drawRoute(route) {
  const L = leaflet();
  if (!L || !map || !markerLayer) return false;
  if (!routeLayer) routeLayer = L.layerGroup().addTo(map);
  routeLayer.clearLayers();
  const stops = (route?.stops || []).filter((s) => Number.isFinite(s.lng) && Number.isFinite(s.lat));
  if (stops.length < 2) return false;
  stops.forEach((stop, index) => {
    const isAnchor = stop.type === 'hotel';
    const icon = L.divIcon({
      className: `map-marker type-${isAnchor ? 'route-anchor' : 'route-stop'}`,
      html: node('span', 'map-marker-label', isAnchor ? '起' : String(index)),
      iconSize: [30, 30],
      iconAnchor: [15, 15],
      popupAnchor: [0, -17],
    });
    const marker = L.marker([stop.lat, stop.lng], {
      icon,
      keyboard: true,
      title: `${stop.name} · ${stop.type === 'hotel' ? '起终点' : `第 ${index} 站`}`,
      alt: stop.name,
      zIndexOffset: 800,
    });
    marker.bindPopup(() => {
      const wrap = node('div', 'map-popup');
      wrap.append(node('h3', 'map-popup-title', stop.name));
      wrap.append(node('p', 'map-popup-meta', `${time(stop.arrival_at)} 到达${stop.departure_at ? ` · ${time(stop.departure_at)} 离开` : ''}`));
      wrap.append(node('p', 'map-popup-note', `本段估算步行 ${stop.walk_minutes} 分钟（非导航）`));
      return wrap;
    }, { maxWidth: 260, minWidth: 200, className: 'night-popup' });
    marker.addTo(routeLayer);
  });
  map.fitBounds(L.latLngBounds(stops.map((s) => [s.lat, s.lng])).pad(0.3), { maxZoom: 16 });
  return true;
}

export function clearRoute() {
  if (routeLayer) routeLayer.clearLayers();
}

export function mapPointFromEvent(event) {
  if (!map || !event) return null;
  const { lat, lng } = event.latlng || {};
  return Number.isFinite(lat) && Number.isFinite(lng) ? { lat, lng } : null;
}

export function onMapClick(handler) {
  mapClickHandler = typeof handler === 'function' ? handler : null;
}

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
  // The hint promises Ctrl + wheel zoom; Leaflet has no native modifier-only wheel mode.
  container.addEventListener(
    'wheel',
    (event) => {
      if (!event.ctrlKey) return;
      event.preventDefault();
      map.setZoom(map.getZoom() + (event.deltaY < 0 ? 1 : -1), { animate: true });
    },
    { passive: false },
  );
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
  // 缩放/平移结束后复核一次：标记中心必须与地理坐标的投影完全重合。
  map.on('zoomend moveend', reportDrift);
  map.on('click', (event) => {
    if (!mapClickHandler) return;
    const point = mapPointFromEvent(event);
    if (point) mapClickHandler(point);
  });
  return map;
}

// 标记一律钉在真实地理坐标上：divIcon 的 iconAnchor 取图标盒中心，CSS 只负责把可见圆点
// 居中放进这个盒子，不做任何像素偏移、缩放后重算或过渡动画。缩放时 Leaflet 自己重投影，
// 标记跟着锚点走，因此从最小到最大缩放级别都不会漂移、错位或抖动。
//
function popupFor(point, scene) {
  const shop = point.shop;
  const wrap = node('div', 'map-popup');
  wrap.append(node('h3', 'map-popup-title', shop.name));
  if (point.type === 'hotel') {
    wrap.append(node('p', 'map-popup-meta', `${areaName(shop.area_id)} · ${shop.address || '地址待核验'}`));
    wrap.append(
      node(
        'p',
        'map-popup-meta',
        `参考房价 ${Number.isFinite(shop.price_min) ? `¥${shop.price_min}` : '—'}–${Number.isFinite(shop.price_max) ? `¥${shop.price_max}` : '—'} / 晚 · 价格非实时`,
      ),
    );
    wrap.append(node('p', 'map-popup-note', '无预订入口 · 距离为估算'));
    return wrap;
  }
  const meta = [areaName(shop.area_id), shop.category, Number.isFinite(shop.avg_price) ? `¥${shop.avg_price}/人` : null]
    .filter(Boolean)
    .join(' · ');
  wrap.append(node('p', 'map-popup-meta', meta));
  if (point.type === 'pick') {
    wrap.append(
      node(
        'p',
        'map-popup-meta',
        `${point.walkMinutes != null ? `估算步行 ${point.walkMinutes} 分钟` : '步行距离待核验'} · 预计到店 ${time(point.arrivalAt)}`,
      ),
    );
  } else {
    wrap.append(node('p', 'map-popup-meta', LEVEL_NOTES[point.type] || ''));
  }
  wrap.append(node('p', 'map-popup-note', `${shop.hours_label || '营业时间待核验'}（非实时）`));
  const actions = node('div', 'map-popup-actions');
  if (point.type === 'pick') actions.append(button('在列表中定位', 'text-btn', () => scene.onSelect(shop.id, true)));
  actions.append(button('查看证据', 'text-btn', () => scene.onEvidence(shop.id)));
  wrap.append(actions);
  return wrap;
}

const LEVEL_NOTES = {
  a: 'A 级在册 · 本次未进入推荐（时段、预算或步行未满足）',
  b: 'B 级 · 仅展示，不参与推荐和路线',
  c: 'C 级 · 营业状态存疑，不参与推荐和路线',
};

function makeMarker(L, point, scene) {
  const size = MARKER_SIZE[point.type] || 34;
  const icon = L.divIcon({
    className: `map-marker type-${point.type}`,
    html: node('span', 'map-marker-label', point.label),
    iconSize: [size, size],
    iconAnchor: [size / 2, size / 2],
    popupAnchor: [0, -size / 2 - 2],
  });
  const marker = L.marker([point.shop.lat, point.shop.lng], {
    icon,
    keyboard: true,
    title: point.title,
    alt: point.title,
    riseOnHover: true,
    // Leaflet stacks markers by latitude, so dense display dots would cover the numbers.
    zIndexOffset: Z_BASE[point.type] || 0,
  });
  marker.bindPopup(() => popupFor(point, scene), { maxWidth: 280, minWidth: 236, className: 'night-popup' });
  marker.on('click', () => {
    if (point.type === 'pick') scene.onSelect(point.shop.id, true);
    else if (point.type === 'hotel') scene.onHotel();
    else scene.onEvidence(point.shop.id);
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
      if (point.type === 'pick') scene.onSelect(point.shop.id, true);
      else if (point.type === 'hotel') scene.onHotel();
      else scene.onEvidence(point.shop.id);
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
    markerIndex.set(point.shop.id, {
      marker,
      base: Z_BASE[point.type] || 0,
      type: point.type,
      home: L.latLng(point.shop.lat, point.shop.lng),
    });
  });
  fitScene(scene);
  syncMapSelection(scene.selected);
  reportDrift();
}

export function syncMapSelection(id) {
  markerIndex.forEach(({ marker, base }, key) => {
    const el = marker.getElement();
    if (el) el.classList.toggle('selected', key === id);
    marker.setZIndexOffset(base + (key === id ? 1000 : 0));
  });
  document.querySelectorAll('.map-point').forEach((el) => {
    const active = el.dataset.shopId === id;
    el.classList.toggle('selected', active);
    el.setAttribute('aria-pressed', String(active));
  });
}

export function highlightShop(id, active) {
  const entry = markerIndex.get(id);
  if (entry) {
    const { marker, base } = entry;
    const el = marker.getElement();
    if (el) el.classList.toggle('hover', active);
    marker.setZIndexOffset(base + (active ? 900 : 0));
  }
  const chip = fallbackMarkers.get(id);
  if (chip) chip.classList.toggle('hover', active);
}

export function focusShop(id) {
  if (!map || !leaflet()) return;
  const entry = markerIndex.get(id);
  if (!entry) return;
  const { marker } = entry;
  const zoomTo = Math.max(map.getZoom(), 18);
  if (zoomTo <= map.getZoom()) {
    marker.openPopup();
    return;
  }
  map.once('moveend', () => marker.openPopup());
  // 标记的地理坐标始终是真值，飞行定位不会再飞到被推开的视觉位置。
  map.flyTo(entry.home, zoomTo, { duration: 0.55 });
}

// ---------- 点位自检：标记中心与地理坐标投影的像素偏差 ----------
// 每次缩放或平移结束都会重算，偏差写进地图底部状态行，便于肉眼复核「缩放不漂移」。
export function markerDrift() {
  if (!map || !leaflet()) return null;
  const container = map.getContainer();
  if (!container || !container.getBoundingClientRect) return null;
  const box = container.getBoundingClientRect();
  let max = 0;
  let count = 0;
  let worst = '';
  markerIndex.forEach((entry, id) => {
    const el = entry.marker.getElement();
    if (!el || !el.getBoundingClientRect) return;
    const rect = el.getBoundingClientRect();
    const expected = map.latLngToContainerPoint(entry.home);
    const cx = rect.left - box.left + rect.width / 2;
    const cy = rect.top - box.top + rect.height / 2;
    const distance = Math.hypot(cx - expected.x, cy - expected.y);
    if (distance > max) {
      max = distance;
      worst = `${id}/${entry.type}`;
    }
    count += 1;
  });
  return { count, max, worst };
}

// 缩放动画期间标记的 transform 还在过渡，量出来的偏差没有意义；等过渡结束再量一次。
let driftTimer = null;
function reportDrift() {
  if (driftTimer) clearTimeout(driftTimer);
  driftTimer = setTimeout(() => {
    const el = $('mapCheck');
    if (!el) return;
    const drift = markerDrift();
    if (!drift || !drift.count) {
      el.textContent = '点位自检：等待地图就绪';
      return;
    }
    const max = drift.max < 0.05 ? 0 : drift.max;
    el.textContent = `点位自检：${drift.count} 个标记与地理坐标偏差 ${max.toFixed(1)}px（缩放级别 ${map.getZoom()}）`
      + (max ? `，最差 ${drift.worst}` : '');
    el.dataset.drift = max.toFixed(2);
  }, 380);
}

// ---------- 导航示意：从当前位置到店、以及吃完回酒店 ----------
// 这里只画起点到终点的示意线（估算，非导航）；真实最优路线交给高德官方导航页。
export function drawNavigation(legs) {
  const L = leaflet();
  if (!L || !map) return false;
  if (!navLayer) navLayer = L.layerGroup().addTo(map);
  navLayer.clearLayers();
  (legs || []).forEach((leg) => {
    if (!leg || !leg.from || !leg.to) return;
    const back = leg.kind === 'back';
    L.polyline(
      [[leg.from.lat, leg.from.lng], [leg.to.lat, leg.to.lng]],
      {
        className: `nav-line ${back ? 'nav-back' : 'nav-go'}`,
        color: back ? '#a63d1e' : '#176663',
        weight: 3,
        opacity: 0.85,
        dashArray: back ? '4 7' : '9 6',
        interactive: false,
      },
    ).addTo(navLayer);
  });
  return true;
}

export function clearNavigation() {
  if (navLayer) navLayer.clearLayers();
}

// 把起点与终点一起框进视野，缩放上限留在街区级别，避免拉得过近看不清路线。
export function framePoints(points, maxZoom = 17) {
  const L = leaflet();
  if (!L || !map) return;
  const valid = (points || []).filter((p) => p && Number.isFinite(p.lat) && Number.isFinite(p.lng));
  if (!valid.length) return;
  if (valid.length === 1) {
    map.setView([valid[0].lat, valid[0].lng], Math.max(map.getZoom(), maxZoom));
    return;
  }
  map.fitBounds(L.latLngBounds(valid.map((p) => [p.lat, p.lng])).pad(0.28), { maxZoom });
}

export function resetMapView() {
  if (!map || !lastScene) return;
  lastFitKey = '__reset__';
  fitScene(lastScene);
  reportDrift();
}

export function refreshMapSize() {
  if (!map) return;
  setTimeout(() => {
    map.invalidateSize({ pan: false });
    reportDrift();
  }, 80);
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
