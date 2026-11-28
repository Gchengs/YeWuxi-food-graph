'use strict';

import {
  $,
  append,
  button,
  labels,
  money,
  node,
  panelMessage,
  relationLabels,
  show,
  svgEl,
  time,
  toast,
} from './dom.js';
import { areaName, params, state, syncURL } from './api.js';

export function tagsFor(item) {
  const tags = node('div', 'tags');
  append(tags, node('span', 'tag', item.shop.category), node('span', 'tag', `${money(item.shop.avg_price)}/人`));
  if (item.walk_minutes != null) tags.append(node('span', 'tag', `估算步行 ${item.walk_minutes} 分钟`));
  if (item.shop.data_level === 'B') tags.append(node('span', 'tag level-b', 'B级 · 仅展示'));
  else tags.append(node('span', 'tag level-a', 'A级 · 信息较完整'));
  return tags;
}

export function selectShop(id, scroll = false) {
  state.selected = id;
  document.querySelectorAll('.result-card').forEach((el) => el.classList.toggle('selected', el.id === `card-${id}`));
  document.querySelectorAll('.map-point').forEach((el) => {
    const active = el.dataset.shopId === id;
    el.classList.toggle('selected', active);
    el.setAttribute('aria-pressed', String(active));
  });
  const card = $(`card-${id}`);
  if (card && scroll) {
    card.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    card.focus({ preventScroll: true });
  }
}

export function renderResults(data, onOpenEvidence) {
  $('resultCount').textContent = String(data.total ?? state.items.length);
  $('querySummary').textContent = `${time(params().get('at'))} 出发 · 综合分排序`;
  $('resultsList').replaceChildren();
  const eligible = state.items.filter((item) => item.shop.data_level === 'A');
  eligible.forEach((item, index) => {
    const card = node('article', `result-card${state.selected === item.shop.id ? ' selected' : ''}`);
    card.id = `card-${item.shop.id}`;
    card.tabIndex = 0;
    card.setAttribute('aria-label', `${item.shop.name}，查看推荐与证据`);
    const top = node('div', 'result-top');
    const title = append(
      node('div'),
      node('div', 'result-name', `${String(index + 1).padStart(2, '0')} · ${item.shop.name}`),
      node('div', 'result-area', `${areaName(item.shop.area_id)} · ${item.shop.address || '地址待核验'}`),
    );
    const score = node('div', 'score', Number.isFinite(item.score) ? item.score.toFixed(1) : '—');
    score.append(node('small', '', '综合分 / 100'));
    append(top, title, score);
    const reasons = node('ul', 'reasons');
    (item.reasons || []).forEach((reason) => reasons.append(node('li', '', reason)));
    const foot = append(
      node('div', 'result-foot'),
      node('span', '', `预计到店 ${time(item.arrival_at)}`),
      node('span', '', `时刻表 ${item.shop.hours_label || '待核验'}`),
    );
    foot.append(
      button('查看证据', 'text-btn', (event) => {
        event.stopPropagation();
        onOpenEvidence(item.shop.id, item);
      }),
    );
    append(card, top, tagsFor(item), reasons, foot);
    card.addEventListener('click', () => selectShop(item.shop.id));
    card.addEventListener('keydown', (event) => {
      if (event.target === card && (event.key === 'Enter' || event.key === ' ')) {
        event.preventDefault();
        selectShop(item.shop.id);
      }
    });
    $('resultsList').append(card);
  });
  show($('emptyResults'), eligible.length === 0);
  $('emptyReason').textContent = data.empty_reason || '当前时间、预算、步行与忌口条件下暂无适合的店。可以放宽条件再看看。';
  if (eligible.length && data.excluded && Object.keys(data.excluded).length) {
    const exclusion = node('details', 'exclusions');
    exclusion.append(node('summary', '', '查看筛选排除说明'));
    Object.entries(data.excluded).forEach(([key, value]) => exclusion.append(node('p', '', `${key}：${value} 家`)));
    $('resultsList').append(exclusion);
  }
}

export function renderMap(onOpenEvidence) {
  const hotel = state.bootstrap.hotels.find((h) => h.id === $('hotelFilter').value);
  const items = state.items.filter((item) => item.shop.data_level === 'A');
  const bShops = state.bootstrap.shops.filter(
    (s) => s.data_level === 'B' && (!$('areaFilter').value || s.area_id === $('areaFilter').value),
  );
  const points = [
    ...items.map((item, i) => ({ shop: item.shop, label: String(i + 1), type: 'shop' })),
    ...bShops.map((shop) => ({ shop, label: 'B', type: 'b' })),
  ];
  if (hotel) points.push({ shop: hotel, label: '住', type: 'hotel' });
  const reference = [...state.bootstrap.areas, ...state.bootstrap.hotels, ...state.bootstrap.shops].filter(
    (p) => Number.isFinite(p.lng) && Number.isFinite(p.lat),
  );
  const lngs = reference.map((p) => p.lng);
  const lats = reference.map((p) => p.lat);
  const minLng = Math.min(...lngs);
  const maxLng = Math.max(...lngs);
  const minLat = Math.min(...lats);
  const maxLat = Math.max(...lats);
  $('mapPoints').replaceChildren();
  points.forEach(({ shop, label, type }) => {
    if (!Number.isFinite(shop.lng) || !Number.isFinite(shop.lat)) return;
    const marker = button(label, `map-point ${type}${state.selected === shop.id ? ' selected' : ''}`, () => {
      if (type === 'b') onOpenEvidence(shop.id);
      else if (type === 'hotel') toast(`${shop.name} · 当前入住酒店`);
      else selectShop(shop.id, true);
    });
    marker.dataset.shopId = shop.id;
    marker.style.left = `${12 + ((shop.lng - minLng) / (maxLng - minLng || 1)) * 76}%`;
    marker.style.top = `${14 + (1 - (shop.lat - minLat) / (maxLat - minLat || 1)) * 66}%`;
    marker.title = `${shop.name}${type === 'b' ? ' · B级仅展示，不参与推荐和路线' : ''}`;
    marker.setAttribute('aria-label', marker.title);
    marker.setAttribute('aria-pressed', String(state.selected === shop.id));
    $('mapPoints').append(marker);
  });
}

export function renderHotel(data, onOpenEvidence) {
  const container = $('hotelCards');
  container.replaceChildren();
  const hotel = data.hotel;
  const info = node('section', 'hotel-info');
  append(
    info,
    node('h3', '', hotel.name),
    node('p', '', `${areaName(hotel.area_id)} · ${hotel.address}`),
    node('p', '', `酒店价格参考 ${money(hotel.price_min)}–${money(hotel.price_max)} / 晚 · 价格日期 ${hotel.price_date || '待核验'}`),
    node('p', '', `${hotel.disclosure || ''} ${data.disclaimer || ''}`.trim()),
    node('p', 'hotel-note', '虚构酒店 · 无预订入口（booking_url: null）。附近宵夜距离为估算，限定 1000 米内，最多展示 3 家。'),
  );
  container.append(info);
  const nearby = (data.nearby || []).filter((item) => item.shop.data_level === 'A').slice(0, 3);
  if (!nearby.length) {
    container.append(
      append(
        node('div', 'empty hotel-empty'),
        node('h3', '', '酒店周边暂无符合条件的宵夜'),
        node('p', '', '返回地图探索调整预算、步行或出发时间。'),
      ),
    );
    return;
  }
  nearby.forEach((item, index) => {
    const card = node('article', 'hotel-card');
    const head = append(
      node('div', 'hotel-card-head'),
      node('p', 'section-kicker', `NIGHT BITE / 0${index + 1}`),
      node('h3', '', item.shop.name),
      node('span', 'area', `${areaName(item.shop.area_id)} · ${item.shop.category}`),
    );
    const body = append(
      node('div', 'hotel-card-body'),
      tagsFor(item),
      node('p', '', (item.shop.signature_dishes || []).join(' · ') || '招牌菜待核验'),
      node('p', '', (item.reasons || []).join('；')),
      node('p', '', `预计到店 ${time(item.arrival_at)} · 预计吃完 ${time(item.service_end_at)}`),
      node('p', '', `营业时刻表 ${item.shop.hours_label || '待核验'}（非实时）`),
    );
    const foot = append(
      node('div', 'hotel-card-foot'),
      node('span', '', `综合分 ${Number.isFinite(item.score) ? item.score.toFixed(1) : '待核验'} · 估算 ${item.estimated_walk_m ?? '—'} 米`),
      button('证据详情', 'text-btn', () => onOpenEvidence(item.shop.id, item)),
    );
    append(card, head, body, foot);
    container.append(card);
  });
}

export function routeText(route) {
  return [
    route.title,
    ...route.stops.map((stop) => `${time(stop.arrival_at)} ${stop.name}`),
    `预计返酒店 ${time(route.return_at)}，每人约 ${money(route.estimated_cost)}。虚构演示，非导航。`,
  ].join('\n');
}

export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    toast('已复制到剪贴板');
  } catch {
    const input = node('textarea', 'copy-fallback');
    input.value = text;
    document.body.append(input);
    input.select();
    const success = document.execCommand('copy');
    input.remove();
    toast(success ? '已复制到剪贴板' : '复制未完成，请手动复制地址栏链接。');
  }
}

export function renderRoute(data, onOpenEvidence) {
  state.route = data.route;
  if (!data.route) {
    panelMessage($('routeContent'), '今晚先不赶路', data.empty_reason || '在当前预算与时长内暂无可完整走完并返回酒店的路线。');
    return;
  }
  const route = data.route;
  const box = node('div', 'route-box');
  box.append(node('h3', 'route-title', route.title));
  const summary = node('div', 'route-summary');
  [
    [`${route.total_minutes} 分钟`, '含用餐与返程'],
    [`${route.total_estimated_walk_m} 米`, '全程估算步行'],
    [money(route.estimated_cost), '预计每人总额'],
    [time(route.return_at), '预计回到酒店'],
  ].forEach(([value, label]) => summary.append(append(node('div', 'route-stat'), node('b', '', value), node('span', '', label))));
  box.append(summary);
  const list = node('ol', 'route-stops');
  (route.stops || []).forEach((stop, index) => {
    const el = node('li', `route-stop ${stop.type === 'hotel' ? 'hotel-stop' : ''}`);
    const description =
      stop.type === 'hotel'
        ? index === 0
          ? '从入住酒店出发'
          : '返程到达酒店'
        : `本段估算步行 ${stop.walk_minutes} 分钟 · 停留 ${stop.stay_minutes} 分钟`;
    const info = append(node('div', 'stop-info'), node('h3', '', stop.name), node('p', '', description));
    if (stop.type === 'shop') info.append(button('查看店铺证据', 'text-btn', () => onOpenEvidence(stop.id)));
    append(
      el,
      node('span', 'stop-dot', stop.type === 'hotel' ? '住' : String(index)),
      info,
      node('div', 'stop-time', `${time(stop.arrival_at)}${stop.departure_at ? ` — ${time(stop.departure_at)}` : ''}`),
    );
    list.append(el);
  });
  box.append(list);
  const warnings = node('ul', 'warnings');
  [...(route.warnings || []), '虚构演示路线，示意图非导航。估算步行不考虑实时路况；出发前请再次确认营业。'].forEach((text) =>
    warnings.append(node('li', '', text)),
  );
  box.append(warnings);
  const actions = append(
    node('div', 'route-actions'),
    button('复制完整路线（含返程）', 'btn btn-primary', () => copyText(route.share_text || routeText(route))),
    button('复制分享链接', 'btn btn-ghost', () => {
      syncURL();
      copyText(location.href);
    }),
  );
  box.append(actions);
  $('routeContent').replaceChildren(box);
}

export function renderGraphSection(graphData, centerId, onOpenEvidence) {
  const wrapper = node('section', 'graph-panel');
  const nodesList = graphData?.nodes || [];
  const edgesList = graphData?.edges || [];
  wrapper.append(node('h3', 'detail-heading', `知识图谱关系 · ${edgesList.length} 条`));
  if (!edgesList.length) {
    wrapper.append(node('p', 'detail-text', '暂无已核验的图谱关系记录。'));
    return wrapper;
  }
  const byId = Object.fromEntries(nodesList.map((item) => [item.id, item]));
  const centerNode = byId[centerId] || { id: centerId, name: centerId, type: 'shop' };
  const neighbors = nodesList.filter((item) => item.id !== centerId);
  const width = 460;
  const height = 240;
  const cx = width / 2;
  const cy = height / 2;
  const svg = svgEl('svg', {
    class: 'graph-svg',
    viewBox: `0 0 ${width} ${height}`,
    role: 'img',
    'aria-label': `${centerNode.name} 的关系图谱，共 ${edgesList.length} 条关系`,
  });
  const coords = { [centerId]: { x: cx, y: cy } };
  const radiusX = 165;
  const radiusY = 84;
  neighbors.forEach((n, idx) => {
    const angle = (Math.PI * 2 * idx) / Math.max(1, neighbors.length) - Math.PI / 2;
    coords[n.id] = {
      x: Math.round(cx + Math.cos(angle) * radiusX),
      y: Math.round(cy + Math.sin(angle) * radiusY),
    };
  });
  edgesList.forEach((edge) => {
    const src = coords[edge.source];
    const dst = coords[edge.target];
    if (!src || !dst) return;
    svg.append(svgEl('line', { class: 'graph-edge', x1: src.x, y1: src.y, x2: dst.x, y2: dst.y }));
    const label = relationLabels[edge.type] || edge.type;
    svg.append(
      svgEl(
        'text',
        { class: 'graph-edge-label', x: Math.round((src.x + dst.x) / 2), y: Math.round((src.y + dst.y) / 2) - 4, 'text-anchor': 'middle' },
        label,
      ),
    );
  });
  const drawNode = (item, isCenter) => {
    const pos = coords[item.id];
    if (!pos) return;
    const g = svgEl('g', { class: `graph-node type-${item.type}${isCenter ? ' is-center' : ''}` });
    g.append(svgEl('circle', { cx: pos.x, cy: pos.y, r: isCenter ? 22 : 16 }));
    const shortName = item.name.length > 8 ? `${item.name.slice(0, 7)}…` : item.name;
    g.append(svgEl('text', { x: pos.x, y: pos.y + (isCenter ? 35 : 29), 'text-anchor': 'middle' }, shortName));
    svg.append(g);
  };
  neighbors.forEach((n) => drawNode(n, false));
  drawNode(centerNode, true);
  wrapper.append(svg);

  const list = node('ul', 'graph-list');
  edgesList.forEach((edge) => {
    const src = byId[edge.source] || { id: edge.source, name: edge.source, type: 'unknown' };
    const dst = byId[edge.target] || { id: edge.target, name: edge.target, type: 'unknown' };
    const relName = relationLabels[edge.type] || edge.type;
    const li = node('li', 'graph-list-item');
    li.append(node('span', '', `${src.name} —[${relName}]→ ${dst.name}（证据 ${edge.evidence_id || '未关联'}）`));
    const other = src.id === centerId ? dst : src;
    if (other.id !== centerId && other.type === 'shop') {
      li.append(button('查看关联店铺', 'text-btn', () => onOpenEvidence(other.id)));
    }
    list.append(li);
  });
  wrapper.append(list);
  return wrapper;
}

export function formatShopFacts(shop) {
  const tri = (val, yesText, noText) => (val === true ? yesText : val === false ? noText : '待核验');
  const allergenText =
    shop.allergens === null || shop.allergens === undefined
      ? '未知（有忌口时将保守排除）'
      : shop.allergens.length
        ? shop.allergens.map((a) => labels[a] || a).join('、')
        : '未申报所列过敏原';
  return [
    `地址与价格：${shop.address || '地址待核验'} · ${money(shop.avg_price)}/人 · ${shop.hours_label || '营业时间待核验'}`,
    `设施与口味：亲子 ${tri(shop.kid_friendly, '适合', '不建议')} · 堂食座位 ${tri(shop.seating, '有座位', '无座位')} · 辣度 ${tri(shop.spicy, '偏辣', '不辣')}`,
    `经营年限：${Number.isFinite(shop.heritage_years) ? `${shop.heritage_years} 年（演示设定）` : '未知（不以 A 级代指老店）'}`,
    `过敏原申报：${allergenText}。申报信息不保证无交叉污染。`,
  ];
}
