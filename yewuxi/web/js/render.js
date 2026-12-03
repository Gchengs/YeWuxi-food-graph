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
import { focusShop, highlightShop, renderMapScene, syncMapSelection } from './map.js';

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
  syncMapSelection(id);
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
    const indexBadge = node('span', 'result-index', String(index + 1).padStart(2, '0'));
    indexBadge.setAttribute('aria-hidden', 'true');
    const body = node('div', 'result-body');
    const top = node('div', 'result-top');
    const title = append(
      node('div'),
      node('h3', 'result-name', item.shop.name),
      node('div', 'result-area', `${areaName(item.shop.area_id)} · ${item.shop.address || '地址待核验'}`),
    );
    const score = node('div', 'score', Number.isFinite(item.score) ? item.score.toFixed(1) : '—');
    score.append(node('small', '', '综合分 / 100'));
    append(top, title, score);
    const reasons = node('ul', 'reasons');
    (item.reasons || []).forEach((reason) => reasons.append(node('li', '', reason)));
    const why = append(node('div', 'why'), node('p', 'why-title', '为什么推荐'), reasons);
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
    append(body, top, tagsFor(item), why, foot);
    append(card, indexBadge, body);
    const open = () => {
      selectShop(item.shop.id);
      focusShop(item.shop.id);
    };
    card.addEventListener('click', open);
    card.addEventListener('keydown', (event) => {
      if (event.target === card && (event.key === 'Enter' || event.key === ' ')) {
        event.preventDefault();
        open();
      }
    });
    card.addEventListener('mouseenter', () => highlightShop(item.shop.id, true));
    card.addEventListener('mouseleave', () => highlightShop(item.shop.id, false));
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
  const areaId = $('areaFilter').value;
  const hotel = state.bootstrap.hotels.find((h) => h.id === $('hotelFilter').value);
  const items = state.items.filter((item) => item.shop.data_level === 'A');
  const bShops = state.bootstrap.shops.filter((s) => s.data_level === 'B' && (!areaId || s.area_id === areaId));
  const aPoints = items.map((item, index) => ({
    shop: item.shop,
    label: String(index + 1),
    type: 'a',
    walkMinutes: item.walk_minutes,
    arrivalAt: item.arrival_at,
    title: `${item.shop.name} · 预计步行 ${item.walk_minutes != null ? `${item.walk_minutes} 分钟` : '待核验'}`,
  }));
  const bPoints = bShops.map((shop) => ({
    shop,
    label: 'B',
    type: 'b',
    title: `${shop.name} · B 级仅展示，不参与推荐和路线`,
  }));
  const hotelPoint = hotel
    ? { shop: hotel, label: '住', type: 'hotel', title: `${hotel.name} · 当前入住酒店` }
    : null;
  renderMapScene({
    areaId,
    selected: state.selected,
    areas: state.bootstrap.areas || [],
    hotels: state.bootstrap.hotels || [],
    shops: state.bootstrap.shops || [],
    aPoints,
    bPoints,
    hotel: hotelPoint,
    onEvidence: onOpenEvidence,
    onSelect: selectShop,
    onHotel: () => toast(`${hotel.name} · 当前入住酒店`),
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
    node('p', 'hotel-note', `${hotel.booking_url ? '预订链接为公开页面，价格非实时；' : '无预订入口（booking_url: null）；'}附近宵夜距离为估算，限定 1000 米内，最多展示 3 家。`),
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
    `预计返酒店 ${time(route.return_at)}，每人约 ${money(route.estimated_cost)}。演示路线，非导航。`,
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
  [...(route.warnings || []), '演示路线，示意图非导航。估算步行不考虑实时路况；出发前请再次确认营业。'].forEach((text) =>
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

const BOOKED_KEY = 'yewuxi_booked_hotel';

export function readBookedHotel() {
  try {
    const raw = localStorage.getItem(BOOKED_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

export function saveBookedHotel(hotel) {
  try {
    if (hotel) localStorage.setItem(BOOKED_KEY, JSON.stringify(hotel));
    else localStorage.removeItem(BOOKED_KEY);
  } catch {
    // 隐私模式下 localStorage 不可写时，仅保留本次页面状态。
  }
  syncBookedUI();
}

export function syncBookedUI() {
  const booked = readBookedHotel();
  document.querySelectorAll('.hg-book').forEach((el) => {
    const selected = booked && el.dataset.hotelId === booked.id;
    el.setAttribute('aria-pressed', String(Boolean(selected)));
    el.textContent = selected ? '已订这家' : '我已订这家';
  });
  document.querySelectorAll('.hg-card').forEach((el) => {
    el.classList.toggle('is-booked', Boolean(booked && el.dataset.hotelId === booked.id));
  });
  const banner = $('bookedBanner');
  if (!banner) return;
  banner.replaceChildren();
  if (!booked) {
    show(banner, false);
    return;
  }
  append(
    banner,
    node('span', 'booked-mark', '住'),
    append(
      node('div', 'booked-copy'),
      node('strong', '', `已订酒店：${booked.name}`),
      node('span', '', '路线页将以这里为起终点；酒店卡中已高亮。'),
    ),
    button('回到酒店卡', 'text-btn', () => {
      document.getElementById('hotelTab').click();
      $('hotelGallery').scrollIntoView({ behavior: 'smooth', block: 'start' });
    }),
    button('取消已订', 'text-btn', () => {
      saveBookedHotel(null);
      toast('已取消已订酒店');
    }),
  );
  show(banner, true);
}

export function initHotelGalleryFilter(data, onChange) {
  const box = $('hotelGalleryFilter');
  if (!box) return;
  const hotels = data.hotels || [];
  const groups = [...new Map(hotels.map((hotel) => [hotel.area_id, hotel.area_name])).entries()];
  const options = [['', `全部 ${hotels.length}`]].concat(
    groups.map(([id, name]) => [id, `${name} ${hotels.filter((hotel) => hotel.area_id === id).length}`]),
  );
  box.replaceChildren();
  options.forEach(([id, label]) => {
    const el = node('button', 'area-chip', label);
    el.type = 'button';
    el.setAttribute('aria-pressed', String(id === ''));
    el.addEventListener('click', () => {
      box.querySelectorAll('.area-chip').forEach((chip) => chip.setAttribute('aria-pressed', 'false'));
      el.setAttribute('aria-pressed', 'true');
      onChange(id);
    });
    box.append(el);
  });
}

function hotelPrice(hotel) {
  const min = hotel.price_min === null || hotel.price_min === undefined ? NaN : Number(hotel.price_min);
  const max = hotel.price_max === null || hotel.price_max === undefined ? NaN : Number(hotel.price_max);
  if (!Number.isFinite(min) && !Number.isFinite(max)) return '价格待核验';
  if (Number.isFinite(min) && Number.isFinite(max) && min !== max) return `¥${min}–${max}`;
  return `¥${Number.isFinite(min) ? min : max}`;
}

function nearbyRow(item) {
  const row = node('li', 'hg-nearby-item');
  const main = append(
    node('div', 'hg-nearby-main'),
    node('b', '', item.name),
    node('span', 'hg-nearby-meta', `${item.category} · ${money(item.avg_price)}/人`),
  );
  const side = append(
    node('div', 'hg-nearby-side'),
    node('b', '', `步行 ${item.walk_min} 分钟`),
    node('span', '', `${item.distance_m} 米直线 · 估算`),
  );
  const badges = node('div', 'hg-nearby-tags');
  badges.append(node('span', `tag ${item.data_level === 'A' ? 'level-a' : 'level-b'}`, item.data_level === 'A' ? 'A级' : 'B级 · 仅展示'));
  if (item.open_late) badges.append(node('span', 'tag hg-late', '22:30 后营业'));
  row.append(main, side, badges);
  return row;
}

export function renderHotelGallery(data, areaId = '') {
  const container = $('hotelGallery');
  if (!container) return;
  state.hotelContent = data;
  const all = data.hotels || [];
  const hotels = all.filter((hotel) => !areaId || hotel.area_id === areaId);
  $('hotelGalleryCount').textContent = `${hotels.length} / ${all.length} 张`;
  $('hotelGalleryNote').textContent = `观察日 ${data.observed_at || '待核验'} · 真实采集候选 · 价格与营业非实时 · B 级仅展示`;
  container.replaceChildren();
  const booked = readBookedHotel();
  hotels.forEach((hotel, index) => {
    const card = node('article', `hg-card${booked && booked.id === hotel.id ? ' is-booked' : ''}`);
    card.dataset.hotelId = hotel.id;
    const head = append(
      node('div', 'hg-card-head'),
      node('span', 'hg-index', String(index + 1).padStart(2, '0')),
      append(
        node('div', 'hg-title'),
        node('h3', '', hotel.name),
        node('p', '', `${hotel.area_name} · ${hotel.address}`),
      ),
      append(
        node('div', 'hg-price'),
        node('b', '', hotelPrice(hotel)),
        node('small', '', '参考价 / 晚'),
      ),
    );
    const tags = node('div', 'hg-tags');
    if (hotel.family_ok) tags.append(node('span', 'tag', '亲子友好'));
    tags.append(
      node('span', 'tag level-a', `价格观察 ${hotel.price_date}`),
      node('span', 'tag level-a', `1 公里内 ${hotel.nearby_total} 家餐饮`),
    );
    const nearby = node('ol', 'hg-nearby');
    (hotel.nearby || []).forEach((item) => nearby.append(nearbyRow(item)));
    if (!(hotel.nearby || []).length) {
      nearby.append(append(node('li', 'hg-nearby-empty'), node('span', '', '1 公里内暂无可用夜宵线索。')));
    }
    const disclosure = node('p', 'hg-disclosure hidden', `${hotel.disclosure} ${data.disclaimer || ''}`.trim());
    const toggler = button('价格与边界说明', 'text-btn', () => {
      const open = disclosure.classList.contains('hidden');
      show(disclosure, open);
      toggler.setAttribute('aria-expanded', String(open));
    });
    toggler.setAttribute('aria-expanded', 'false');
    const foot = append(node('div', 'hg-card-foot'), toggler);
    if (hotel.booking_url) {
      const link = node('a', 'text-btn hg-link', '打开预订页 ↗');
      link.href = hotel.booking_url;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      foot.append(link);
    }
    const bookBtn = button(booked && booked.id === hotel.id ? '已订这家' : '我已订这家', 'text-btn hg-book', () => {
      const current = readBookedHotel();
      if (current && current.id === hotel.id) {
        saveBookedHotel(null);
        toast('已取消已订酒店');
        return;
      }
      saveBookedHotel({ id: hotel.id, name: hotel.name, area_name: hotel.area_name });
      toast(`已记住：${hotel.name}`);
    });
    bookBtn.dataset.hotelId = hotel.id;
    bookBtn.dataset.hotelName = hotel.name;
    bookBtn.dataset.areaName = hotel.area_name;
    bookBtn.setAttribute('aria-pressed', String(Boolean(booked && booked.id === hotel.id)));
    foot.append(bookBtn);
    append(card, head, tags, nearby, disclosure, foot);
    container.append(card);
  });
  syncBookedUI();
}

function routeStopRow(stop, index) {
  const row = node('li', `route-share-stop${stop.type === 'hotel' ? ' is-hotel' : ''}`);
  row.append(node('span', 'stop-dot', stop.type === 'hotel' ? '住' : String(index)));
  row.append(
    append(
      node('div', 'route-share-stop-info'),
      node('b', '', stop.name),
      node('span', '', stop.type === 'hotel'
        ? (index === 0 ? '从这里出发' : `返程 · 步行 ${stop.walk_min} 分钟`)
        : `步行 ${stop.walk_min} 分钟 · 停留 ${stop.stay_min} 分钟`),
    ),
    node('span', 'route-share-time', stop.arrival),
  );
  return row;
}

function shareStat(value, label) {
  return append(node('div', 'share-stat'), node('b', '', value), node('span', '', label));
}

export function renderRouteShowcase(data) {
  const container = $('routeShowcase');
  if (!container) return;
  const routes = data.routes || [];
  $('routeShowcaseCount').textContent = `${routes.length} 条`;
  container.replaceChildren();
  routes.forEach((route, index) => {
    const card = node('article', 'route-share');
    card.id = route.id;
    const info = append(
      node('div', 'route-share-info'),
      node('p', 'section-kicker', `ROUTE / 0${index + 1}`),
      node('h3', 'route-share-title', route.title),
      node('p', 'route-share-anchor', `从 ${route.hotel_name} 出发，最后回到这里。`),
    );
    const stops = node('ol', 'route-share-stops');
    (route.stops || []).forEach((stop, stopIndex) => stops.append(routeStopRow(stop, stopIndex)));
    info.append(stops);
    info.append(
      append(
        node('div', 'route-share-meta'),
        node('span', '', `全程约 ${route.total_minutes} 分钟`),
        node('span', '', `步行约 ${route.total_walk_min} 分钟`),
        node('span', '', `人均约 ¥${route.estimated_cost}`),
      ),
    );

    const share = node('aside', 'share-card');
    share.setAttribute('aria-label', `${route.title} 分享卡预览`);
    share.append(
      append(
        node('div', 'share-card-top'),
        node('span', '', '夜无锡 · FIELD NOTES'),
        node('span', '', `NO.0${index + 1}`),
      ),
      node('h4', 'share-card-title', route.title),
      node('p', 'share-card-anchor', route.hotel_name),
    );
    const shareStops = node('ol', 'share-card-stops');
    (route.stops || []).forEach((stop) => {
      shareStops.append(
        append(
          node('li', stop.type === 'hotel' ? 'is-hotel' : ''),
          node('span', 'share-time', stop.arrival),
          node('span', '', stop.name),
        ),
      );
    });
    share.append(
      shareStops,
      append(
        node('div', 'share-card-stats'),
        shareStat(String(route.total_minutes), '分钟'),
        shareStat(String(route.total_walk_min), '步行'),
        shareStat(`¥${route.estimated_cost}`, '人均'),
      ),
      node('p', 'share-card-note', '距离为直线×1.3 估算，非导航；营业与价格非实时；不做绝对排名。'),
      node('span', 'share-seal', '夜'),
    );

    const actions = append(
      node('div', 'route-share-actions'),
      button('复制分享文案', 'btn btn-primary', () => copyText(route.share_text || routeText({
        title: route.title,
        stops: (route.stops || []).map((stop) => ({ arrival_at: stop.arrival, name: stop.name })),
        return_at: route.stops?.[route.stops.length - 1]?.arrival,
        estimated_cost: route.estimated_cost,
      }))),
      button('复制分享链接', 'btn btn-ghost', () => copyText(`${location.origin}${location.pathname}#${route.id}`)),
    );
    append(card, info, share, actions);
    container.append(card);
  });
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
    li.append(node('span', '', `${src.name} —[${relName}]→ ${dst.name}（证据 ${(edge.evidence_ids || []).join('、') || '未关联'}）`));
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
    `经营年限：${Number.isFinite(shop.heritage_years) ? `${shop.heritage_years} 年（来源见证据）` : '未知（不以 A 级代指老店）'}`,
    `过敏原申报：${allergenText}。申报信息不保证无交叉污染。`,
  ];
}
