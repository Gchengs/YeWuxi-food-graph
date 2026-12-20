'use strict';

// 数据可视化用的纯计算 + 内联 SVG 图表。不引第三方库：全部走 dom.js 的安全节点与 svgEl，
// 文字一律走 textContent；悬停/聚焦提示走 data-tip，由 bindChartTips 统一接管。

import { $, append, node, svgEl } from './dom.js';

// 与 app/geo.py 的 haversine_m 同口径：球面直线距离，不是导航距离。
const EARTH_RADIUS_M = 6371008.8;
export const COVERAGE_RADIUS_M = 800;
export const COVERAGE_TARGET = 15;

export function haversineM(lng1, lat1, lng2, lat2) {
  const toRad = (deg) => (deg * Math.PI) / 180;
  const dLat = toRad(lat2 - lat1);
  const dLng = toRad(lng2 - lng1);
  const a = Math.sin(dLat / 2) ** 2
    + Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLng / 2) ** 2;
  return 2 * EARTH_RADIUS_M * Math.asin(Math.min(1, Math.sqrt(a)));
}

const PRICE_BUCKETS = [
  { label: '≤20', min: 0, max: 20 },
  { label: '21–40', min: 20, max: 40 },
  { label: '41–60', min: 40, max: 60 },
  { label: '61–80', min: 60, max: 80 },
  { label: '81–120', min: 80, max: 120 },
  { label: '>120', min: 120, max: Infinity },
];

function countLevels(shops) {
  const counts = { a: 0, b: 0, c: 0 };
  shops.forEach((shop) => {
    if (shop.data_level === 'A') counts.a += 1;
    else if (shop.data_level === 'B') counts.b += 1;
    else counts.c += 1;
  });
  return counts;
}

export function priceBuckets(shops) {
  return PRICE_BUCKETS.map((bucket) => {
    const mine = shops.filter((shop) => Number.isFinite(shop.avg_price)
      && shop.avg_price > bucket.min && shop.avg_price <= bucket.max);
    return { label: bucket.label, min: bucket.min, max: bucket.max, ...countLevels(mine), total: mine.length };
  });
}

export function categoryRows(shops, limit = 8) {
  const map = new Map();
  shops.forEach((shop) => {
    const row = map.get(shop.category) || { name: shop.category, a: 0, b: 0, c: 0, total: 0 };
    if (shop.data_level === 'A') row.a += 1;
    else if (shop.data_level === 'B') row.b += 1;
    else row.c += 1;
    row.total += 1;
    map.set(shop.category, row);
  });
  return [...map.values()]
    .sort((x, y) => y.total - x.total || x.name.localeCompare(y.name))
    .slice(0, limit);
}

// 口径对齐 scripts/coverage_report.py：只数 A 级店，haversine ≤ 半径，不做「此刻还开着」的判断。
export function hotelCoverage(hotels, shops, radius = COVERAGE_RADIUS_M) {
  const aShops = shops.filter((shop) => shop.data_level === 'A');
  return hotels
    .map((hotel) => ({
      id: hotel.id,
      name: hotel.name,
      count: aShops.filter((shop) => haversineM(hotel.lng, hotel.lat, shop.lng, shop.lat) <= radius).length,
    }))
    .sort((x, y) => y.count - x.count || x.name.localeCompare(y.name));
}

export function median(values) {
  const sorted = values.filter(Number.isFinite).sort((x, y) => x - y);
  if (!sorted.length) return null;
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid] : Math.round((sorted[mid - 1] + sorted[mid]) / 2);
}

function tipAttrs(el, text) {
  el.dataset.tip = text;
  el.setAttribute('tabindex', '0');
  el.setAttribute('aria-label', text);
  return el;
}

export function donutChart(levels, total) {
  const size = 200;
  const radius = 68;
  const stroke = 26;
  const circumference = 2 * Math.PI * radius;
  const svg = svgEl('svg', {
    class: 'chart-svg chart-donut',
    viewBox: `0 0 ${size} ${size}`,
    role: 'img',
    'aria-label': `数据完整度构成：A 级 ${levels.A} 家，B 级 ${levels.B} 家，C 级 ${levels.C} 家`,
  });
  svg.append(svgEl('circle', {
    cx: size / 2, cy: size / 2, r: radius, fill: 'none', stroke: 'var(--surface-muted)', 'stroke-width': stroke,
  }));
  let offset = 0;
  ['A', 'B', 'C'].forEach((key) => {
    const count = levels[key] || 0;
    if (!count || !total) return;
    const length = (count / total) * circumference;
    const seg = tipAttrs(svgEl('circle', {
      class: `chart-seg is-${key.toLowerCase()}`,
      cx: size / 2,
      cy: size / 2,
      r: radius,
      fill: 'none',
      'stroke-width': stroke,
      'stroke-dasharray': `${length} ${circumference - length}`,
      'stroke-dashoffset': -offset,
      transform: `rotate(-90 ${size / 2} ${size / 2})`,
    }), `${key} 级 ${count} 家 · 占 ${Math.round((count / total) * 100)}%`);
    svg.append(seg);
    offset += length;
  });
  svg.append(svgEl('text', { class: 'chart-donut-value', x: size / 2, y: size / 2, 'text-anchor': 'middle' }, String(total)));
  svg.append(svgEl('text', { class: 'chart-donut-label', x: size / 2, y: size / 2 + 20, 'text-anchor': 'middle' }, '家在册'));
  return svg;
}

export function histogramChart(buckets, medianPrice) {
  const width = 360;
  const height = 220;
  const pad = { left: 30, right: 8, top: 20, bottom: 36 };
  const plotW = width - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;
  const max = Math.max(1, ...buckets.map((bucket) => bucket.total));
  const step = plotW / buckets.length;
  const barW = step * 0.56;
  const svg = svgEl('svg', {
    class: 'chart-svg',
    viewBox: `0 0 ${width} ${height}`,
    role: 'img',
    'aria-label': '人均价格分布：A 级与 B 级堆叠',
  });
  [0, 0.5, 1].forEach((ratio) => {
    const y = pad.top + plotH * (1 - ratio);
    svg.append(svgEl('line', { class: 'chart-grid', x1: pad.left, x2: width - pad.right, y1: y, y2: y }));
    svg.append(svgEl('text', { class: 'chart-axis-text', x: pad.left - 6, y: y + 4, 'text-anchor': 'end' }, String(Math.round(max * ratio))));
  });
  let medianX = null;
  buckets.forEach((bucket, index) => {
    const x = pad.left + step * index + (step - barW) / 2;
    const aH = (bucket.a / max) * plotH;
    const bH = (bucket.b / max) * plotH;
    const group = tipAttrs(svgEl('g', { class: 'chart-bar-group' }),
      `人均 ${bucket.label} 元 · ${bucket.total} 家（A 级 ${bucket.a} / B 级 ${bucket.b}）`);
    if (aH) group.append(svgEl('rect', { class: 'chart-bar is-a', x, y: pad.top + plotH - aH, width: barW, height: aH }));
    if (bH) group.append(svgEl('rect', { class: 'chart-bar is-b', x, y: pad.top + plotH - aH - bH, width: barW, height: bH }));
    group.append(svgEl('text', { class: 'chart-value-text', x: x + barW / 2, y: pad.top + plotH - aH - bH - 5, 'text-anchor': 'middle' }, String(bucket.total)));
    svg.append(group);
    svg.append(svgEl('text', { class: 'chart-axis-text', x: x + barW / 2, y: height - 18, 'text-anchor': 'middle' }, bucket.label));
    if (medianPrice !== null && medianPrice > bucket.min && medianPrice <= bucket.max) medianX = x + barW / 2;
  });
  svg.append(svgEl('text', { class: 'chart-axis-title', x: pad.left, y: height - 4 }, '人均（元）'));
  if (medianX !== null) {
    svg.append(svgEl('line', { class: 'chart-marker', x1: medianX, x2: medianX, y1: pad.top - 6, y2: pad.top + plotH }));
    svg.append(svgEl('text', { class: 'chart-marker-text', x: medianX, y: pad.top - 9, 'text-anchor': 'middle' }, `A 级中位 ¥${medianPrice}`));
  }
  return svg;
}

export function scatterChart(points, areaCount) {
  const width = 360;
  const height = 200;
  const pad = { left: 34, right: 10, top: 16, bottom: 34 };
  const plotW = width - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;
  const minPrice = 5;
  const maxPrice = 700;
  const ratings = points.map((point) => point.rating).filter(Number.isFinite);
  // 纵轴按真实评分收紧，而不是固定画到 3.5：A 级店评分集中在 4.5—4.8，
  // 旧口径会让 2/3 的画布留白，整张图被拉得又高又空。
  const dataMin = ratings.length ? Math.min(...ratings) : 4.0;
  const dataMax = ratings.length ? Math.max(...ratings) : 5.0;
  const minRating = Math.max(3.5, Math.floor((dataMin - 0.15) * 10) / 10);
  const maxRating = Math.min(5, Math.max(minRating + 0.4, Math.ceil((dataMax + 0.1) * 10) / 10));
  const xOf = (price) => pad.left + ((Math.log(price) - Math.log(minPrice)) / (Math.log(maxPrice) - Math.log(minPrice))) * plotW;
  const yOf = (rating) => pad.top + plotH * (1 - (rating - minRating) / (maxRating - minRating));
  const svg = svgEl('svg', {
    class: 'chart-svg',
    viewBox: `0 0 ${width} ${height}`,
    role: 'img',
    'aria-label': 'A 级店人均与评分散点图',
  });
  [20, 50, 100, 200, 500].forEach((tick) => {
    const x = xOf(tick);
    svg.append(svgEl('line', { class: 'chart-grid', x1: x, x2: x, y1: pad.top, y2: pad.top + plotH }));
    svg.append(svgEl('text', { class: 'chart-axis-text', x, y: height - 18, 'text-anchor': 'middle' }, `¥${tick}`));
  });
  for (let tick = minRating; tick <= maxRating + 0.001; tick += 0.2) {
    const y = yOf(tick);
    svg.append(svgEl('line', { class: 'chart-grid', x1: pad.left, x2: width - pad.right, y1: y, y2: y }));
    svg.append(svgEl('text', { class: 'chart-axis-text', x: pad.left - 6, y: y + 4, 'text-anchor': 'end' }, tick.toFixed(1)));
  }
  svg.append(svgEl('text', { class: 'chart-axis-title', x: pad.left, y: height - 4 }, '人均（元，对数轴）'));
  svg.append(svgEl('text', { class: 'chart-axis-title', x: pad.left, y: pad.top - 2 }, '评分'));
  points.forEach((point) => {
    const dot = tipAttrs(svgEl('circle', {
      class: `chart-point is-area-${point.areaIndex % Math.max(areaCount, 1)}`,
      cx: xOf(Math.min(Math.max(point.price, minPrice), maxPrice)),
      cy: yOf(point.rating),
      r: 4.5,
    }), `${point.name} · ${point.category} · 人均 ¥${point.price} · 评分 ${point.rating}`);
    svg.append(dot);
  });
  return svg;
}

function row(name, segments, value, tipText) {
  const item = node('div', 'chart-row');
  if (tipText) tipAttrs(item, tipText);
  const track = node('span', 'chart-track');
  segments.forEach(({ className, value: size, tip }) => {
    if (!size) return;
    const seg = node('span', `chart-fill ${className}`);
    seg.style.width = `${size}%`;
    if (tip) tipAttrs(seg, tip);
    track.append(seg);
  });
  append(item, node('span', 'chart-row-name', name), track, node('span', 'chart-row-value', value));
  return item;
}

export function categoryRowsChart(rows) {
  const max = Math.max(1, ...rows.map((entry) => entry.total));
  const host = node('div', 'chart-rows');
  rows.forEach((entry) => {
    host.append(row(
      entry.name,
      [
        { className: 'is-a', value: (entry.a / max) * 100, tip: `${entry.name} · A 级 ${entry.a} 家` },
        { className: 'is-b', value: (entry.b / max) * 100, tip: `${entry.name} · B 级 ${entry.b} 家` },
        { className: 'is-c', value: (entry.c / max) * 100 },
      ],
      `${entry.total} 家`,
      `${entry.name}：共 ${entry.total} 家，A 级 ${entry.a}、B 级 ${entry.b}、C 级 ${entry.c}`,
    ));
  });
  return host;
}

export function areaRowsChart(areas, shops) {
  const host = node('div', 'chart-rows');
  areas.forEach((area) => {
    const mine = shops.filter((shop) => shop.area_id === area.id);
    const counts = countLevels(mine);
    const evidence = mine.reduce((sum, shop) => sum + (shop.evidence_ids?.length || 0), 0);
    host.append(row(
      area.name,
      [
        { className: 'is-a', value: (counts.a / Math.max(mine.length, 1)) * 100, tip: `${area.name} · A 级 ${counts.a} 家` },
        { className: 'is-b', value: (counts.b / Math.max(mine.length, 1)) * 100, tip: `${area.name} · B 级 ${counts.b} 家` },
        { className: 'is-c', value: (counts.c / Math.max(mine.length, 1)) * 100 },
      ],
      `A ${counts.a} / ${mine.length} 家`,
      `${area.name}：在册 ${mine.length} 家，A 级 ${counts.a}、B 级 ${counts.b}、C 级 ${counts.c}，挂接证据 ${evidence} 条`,
    ));
  });
  return host;
}

export function coverageRowsChart(rows, target = COVERAGE_TARGET) {
  const max = Math.max(target, ...rows.map((entry) => entry.count), 1);
  const host = node('div', 'chart-rows');
  rows.forEach((entry) => {
    const item = row(
      entry.name.replace(/（.*$/, ''),
      [{ className: entry.count >= target ? 'is-a' : 'is-b', value: (entry.count / max) * 100 }],
      `${entry.count} 家`,
      `${entry.name}：800 米内可推荐 ${entry.count} 家`,
    );
    const mark = node('span', 'chart-target-mark');
    mark.style.left = `${(target / max) * 100}%`;
    item.querySelector?.('.chart-track')?.append(mark);
    if (entry.count >= target) item.append(node('span', 'chart-badge', '达标'));
    host.append(item);
  });
  return host;
}

// 提示层只此一个：悬停与键盘聚焦共用，位置跟着指针或元素走，不参与布局。
export function bindChartTips(root) {
  const tip = $('chartTip');
  if (!root || !tip || root.dataset?.tipsBound) return;
  if (root.dataset) root.dataset.tipsBound = '1';
  const place = (x, y) => {
    const width = tip.offsetWidth || 0;
    const left = Math.max(8, Math.min(x + 12, (window.innerWidth || 0) - width - 8));
    tip.style.left = `${left}px`;
    tip.style.top = `${Math.max(8, y - 40)}px`;
  };
  const show = (text, x, y) => {
    tip.textContent = text;
    tip.classList.add('show');
    place(x, y);
  };
  const hide = () => tip.classList.remove('show');
  root.addEventListener('mouseover', (event) => {
    const target = event.target.closest?.('[data-tip]');
    if (target) show(target.dataset.tip, event.clientX, event.clientY);
  });
  root.addEventListener('mousemove', (event) => {
    if (tip.classList.contains('show')) place(event.clientX, event.clientY);
  });
  root.addEventListener('mouseout', (event) => {
    if (event.target.closest?.('[data-tip]')) hide();
  });
  root.addEventListener('focusin', (event) => {
    const target = event.target.closest?.('[data-tip]');
    if (!target) return;
    const rect = target.getBoundingClientRect?.() || { left: 0, top: 0, width: 0 };
    show(target.dataset.tip, rect.left + rect.width / 2, rect.top);
  });
  root.addEventListener('focusout', hide);
}
