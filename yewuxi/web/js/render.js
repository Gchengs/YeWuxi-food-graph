'use strict';

import {
  $,
  append,
  button,
  icon,
  labels,
  localInput,
  money,
  node,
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

// 备选卡：满足预算/步行/品类等用户条件的店全部列出，只按综合分排序，营业状态用徽标标注。
const STATUS_TEXT = { open: '此刻可去', closed: '已打烊', stale: '证据过期' };

function resultCard(item, index, onOpenEvidence) {
  const open = item.status === 'open';
  const statusText = STATUS_TEXT[item.status] || '状态待核验';
  const card = node('article', `result-card status-${item.status}${state.selected === item.shop.id ? ' selected' : ''}`);
  card.id = `card-${item.shop.id}`;
  card.tabIndex = 0;
  card.setAttribute('aria-label', `${item.shop.name}，${statusText}，查看推荐与证据`);
  const indexBadge = node('span', 'result-index', String(index + 1).padStart(2, '0'));
  indexBadge.setAttribute('aria-hidden', 'true');
  const body = node('div', 'result-body');
  const top = node('div', 'result-top');
  const title = append(
    node('div'),
    append(node('h3', 'result-name', item.shop.name), open ? null : node('span', `status-badge ${item.status}`, statusText)),
    node('div', 'result-area', `${areaName(item.shop.area_id)} · ${item.shop.address || '地址待核验'}`),
  );
  const score = node('div', 'score', Number.isFinite(item.score) ? item.score.toFixed(1) : '—');
  score.append(node('small', '', '综合分 / 100'));
  append(top, title, score);
  const reasons = node('ul', 'reasons');
  (item.reasons || []).forEach((reason) => reasons.append(node('li', '', reason)));
  const why = node('details', 'why');
  why.append(node('summary', 'why-title', open ? '为什么推荐' : '为什么列在这里'), reasons);
  const foot = append(
    node('div', 'result-foot'),
    node('span', '', `预计到店 ${time(item.arrival_at)}`),
    node('span', '', `时刻表 ${item.shop.hours_label || '待核验'}`),
  );
  foot.append(
    button('查看证据', 'text-btn', (event) => {
      event.stopPropagation();
      onOpenEvidence(item.shop.id, item);
    }, 'evidence'),
  );
  append(body, top, tagsFor(item), why, foot);
  append(card, indexBadge, body);
  const openCard = () => {
    selectShop(item.shop.id);
    focusShop(item.shop.id);
  };
  card.addEventListener('click', openCard);
  card.addEventListener('keydown', (event) => {
    if (event.target === card && (event.key === 'Enter' || event.key === ' ')) {
      event.preventDefault();
      openCard();
    }
  });
  card.addEventListener('mouseenter', () => highlightShop(item.shop.id, true));
  card.addEventListener('mouseleave', () => highlightShop(item.shop.id, false));
  return card;
}

export function renderResults(data, onOpenEvidence) {
  const pool = data.candidates || [];
  const openCount = pool.filter((item) => item.status === 'open').length;
  $('resultCount').textContent = String(data.candidates_total ?? pool.length);
  $('querySummary').textContent = `${time(params().get('at'))} 出发 · 综合分排序 · ${openCount} 家此刻可去`;
  $('resultsList').replaceChildren();
  pool.forEach((item, index) => $('resultsList').append(resultCard(item, index, onOpenEvidence)));
  show($('emptyResults'), pool.length === 0);
  $('emptyReason').textContent = data.empty_reason || '当前时间、预算、步行与忌口条件下暂无备选。可以放宽条件再看看。';
  const rescue = $('rescueEarlier');
  if (data.rescue && pool.length === 0) {
    rescue.replaceChildren(
      icon('clock'),
      node('span', 'btn-label', `改到 ${time(data.rescue.at)} 出发（${data.rescue.total} 家）`),
    );
    rescue.dataset.at = localInput(data.rescue.at);
    show(rescue, true);
  } else {
    show(rescue, false);
  }
  renderRelax(data);
  if (pool.length && data.excluded && Object.keys(data.excluded).length) {
    const exclusion = node('details', 'exclusions');
    exclusion.append(node('summary', '', '查看筛选排除说明'));
    Object.entries(data.excluded).forEach(([key, value]) => exclusion.append(node('p', '', `${key}：${value} 家`)));
    $('resultsList').append(exclusion);
  }
}

// 结果过少时展示「放宽哪一项能多出几家」的一键建议；家数来自后端真实探测，不放宽任何硬约束。
function applyRelax(option) {
  const setValue = (id, value) => {
    const input = $(id);
    if (!input) return null;
    if (id === 'budgetFilter') input.max = String(Math.max(Number(input.max) || 0, Number(value)));
    input.value = String(value);
    input.dispatchEvent(new Event('input', { bubbles: true }));
    return input;
  };
  if (option.kind === 'avoid') {
    const boxes = document.querySelectorAll('.avoid');
    boxes.forEach((el) => {
      el.checked = false;
    });
    boxes[0]?.dispatchEvent(new Event('change', { bubbles: true }));
    return;
  }
  const targets = [];
  if (option.kind === 'walk') targets.push(setValue('walkFilter', option.value));
  if (option.kind === 'budget') targets.push(setValue('budgetFilter', option.value));
  if (option.kind === 'category') targets.push(setValue('categoryFilter', option.value));
  if (option.kind === 'at') targets.push(setValue('atFilter', localInput(option.value)));
  if (option.kind === 'walk_budget') {
    targets.push(setValue('walkFilter', option.walk));
    targets.push(setValue('budgetFilter', option.budget));
  }
  targets.find(Boolean)?.dispatchEvent(new Event('change', { bubbles: true }));
}

function renderRelax(data) {
  const box = $('relaxOptions');
  if (!box) return;
  const options = data.relax || [];
  box.replaceChildren();
  if (!options.length) {
    show(box, false);
    return;
  }
  box.append(node('p', 'relax-note', `当前条件只有 ${data.total ?? 0} 家可去，放宽一项能多出几家：`));
  const actions = node('div', 'relax-actions');
  options.forEach((option) => {
    actions.append(button(`${option.label}（${option.total} 家）`, 'btn btn-ghost btn-compact', () => applyRelax(option)));
  });
  box.append(actions);
  show(box, true);
}

// 符合预算/步行/品类等用户条件、但此刻去不了的店：全部列出并标注状态，不再只显示 1—2 家。

// 高德官方导航页：坐标与底图同为 GCJ-02，直接按站点拼接即可；域名从 DOM 读，避免脚本里写死外链。
export function amapNavigationUrl(from, to) {
  const base = $('main')?.dataset?.amapBase || '';
  if (!base || !from || !to) return '';
  const query = new URLSearchParams({
    from: `${from.lng},${from.lat},${from.name || '起点'}`,
    to: `${to.lng},${to.lat},${to.name || '终点'}`,
    mode: 'walk',
    policy: '0',
    src: 'yewuxi',
    coordinate: 'gaode',
    callnative: '1',
  });
  return `${base}?${query}`;
}

export function routeAnchor(route) {
  return (route?.stops || []).find((stop) => stop.type === 'hotel') || null;
}

export function routeShopStops(route) {
  return (route?.stops || []).filter((stop) => stop.type === 'shop');
}

// 地图上的路线浮条：一眼看到全程时长，并直接跳高德导航。
export function renderMapRouteBar(route, handlers = {}) {
  const bar = $('mapRouteBar');
  if (!bar) return;
  if (!route) {
    bar.replaceChildren();
    show(bar, false);
    return;
  }
  const anchor = routeAnchor(route);
  const shops = routeShopStops(route);
  const first = shops[0];
  const children = [
    node('div', 'map-route-text'),
    node('div', 'map-route-actions'),
  ];
  children[0].append(
    node('strong', '', route.title || '今晚的路线'),
    node('span', '', `${route.total_minutes} 分钟 · ${route.total_estimated_walk_m} 米 · 人均 ${money(route.estimated_cost)}`),
  );
  if (anchor && first) {
    children[1].append(
      button('去高德导航', 'btn btn-primary btn-compact', () => handlers.onNavigate?.(anchor, first), 'external'),
    );
  }
  children[1].append(button('清除标记', 'text-btn', () => handlers.onClear?.(), 'close'));
  bar.replaceChildren(...children);
  show(bar, true);
}

export function renderMap(onOpenEvidence) {
  const areaId = $('areaFilter').value;
  const hotel = state.bootstrap.hotels.find((h) => h.id === $('hotelFilter').value);
  const items = state.candidates || [];
  const pickedIds = new Set(items.map((item) => item.shop.id));
  // 地图要完整展示约定的 100 家：A 级在册未入选、B 级仅展示、C 级营业存疑都上点。
  const restShops = state.bootstrap.shops.filter((s) => !pickedIds.has(s.id) && (!areaId || s.area_id === areaId));
  const aPoints = items.map((item, index) => ({
    shop: item.shop,
    label: String(index + 1),
    type: 'pick',
    walkMinutes: item.walk_minutes,
    arrivalAt: item.arrival_at,
    title: `${item.shop.name} · ${STATUS_TEXT[item.status] || '状态待核验'} · 预计步行 ${item.walk_minutes != null ? `${item.walk_minutes} 分钟` : '待核验'}`,
  }));
  const bPoints = restShops.map((shop) => ({
    shop,
    label: '',
    type: 'b',
    title: `${shop.name} · 不在本次备选内${shop.duplicate_of ? ` · 已并入 ${shop.duplicate_of}` : ''}`,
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
  const nearby = (data.nearby || []).slice(0, 3);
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
  nearby.forEach((item) => {
    const card = node('article', 'hotel-card');
    const head = append(
      node('div', 'hotel-card-head'),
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
      button('证据详情', 'text-btn', () => onOpenEvidence(item.shop.id, item), 'evidence'),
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

export function renderRoute(data, onOpenEvidence, handlers = {}) {
  state.route = data.route;
  if (!data.route) {
    const hints = data.empty_hints || [];
    const empty = node('div', 'empty route-empty');
    empty.append(
      node('h3', '', '今晚先不赶路'),
      node('p', '', data.empty_reason || '在当前预算与时长内暂无可完整走完并返回酒店的路线。'),
    );
    if (hints.length) {
      empty.append(node('p', 'route-empty-lead', '可以试试这样放宽：'));
      const list = node('ul', 'route-empty-hints');
      hints.forEach((hint) => list.append(node('li', '', hint)));
      empty.append(list);
    }
    $('routeContent').replaceChildren(empty);
    return;
  }
  const route = data.route;
  const anchor = routeAnchor(route);
  const box = node('div', 'route-box');
  box.append(node('h3', 'route-title', route.title));
  const summary = node('div', 'route-summary');
  [
    [`${route.total_minutes} 分钟`, '含用餐与返程'],
    [`${route.total_estimated_walk_m} 米`, '全程估算步行'],
    [money(route.estimated_cost), '预计每人总额'],
    [time(route.return_at), '预计回到起点'],
  ].forEach(([value, label]) => summary.append(append(node('div', 'route-stat'), node('b', '', value), node('span', '', label))));
  box.append(summary);
  const list = node('ol', 'route-stops');
  (route.stops || []).forEach((stop, index) => {
    const el = node('li', `route-stop ${stop.type === 'hotel' ? 'hotel-stop' : ''}`);
    const description =
      stop.type === 'hotel'
        ? index === 0
          ? `从${route.anchor_name || '入住酒店'}出发`
          : '返程到达起点'
        : `本段估算步行 ${stop.walk_minutes} 分钟 · 停留 ${stop.stay_minutes} 分钟`;
    const info = append(node('div', 'stop-info'), node('h3', '', stop.name), node('p', '', description));
    if (stop.type === 'shop') {
      const stopActions = node('div', 'stop-actions');
      stopActions.append(
        button('查看店铺证据', 'text-btn', () => onOpenEvidence(stop.id), 'evidence'),
        button('导航到这里', 'text-btn', () => handlers.onNavigate?.(anchor, stop), 'external'),
      );
      info.append(stopActions);
    }
    append(
      el,
      node('span', 'stop-dot', stop.type === 'hotel' ? '起' : String(index)),
      info,
      node('div', 'stop-time', `${time(stop.arrival_at)}${stop.departure_at ? ` — ${time(stop.departure_at)}` : ''}`),
    );
    list.append(el);
  });
  box.append(list);
  if ((route.explanations || []).length) {
    const detail = node('details', 'route-explain');
    detail.open = true;
    detail.append(node('summary', 'route-explain-title', '为什么这样排'));
    const explanations = node('ul', 'route-explain-list');
    route.explanations.forEach((text) => explanations.append(node('li', '', text)));
    detail.append(explanations);
    box.append(detail);
  }
  const warnings = node('ul', 'warnings');
  [...(route.warnings || []), '演示路线，示意图非导航。估算步行不考虑实时路况；出发前请再次确认营业。'].forEach((text) =>
    warnings.append(node('li', '', text)),
  );
  box.append(warnings);
  const firstStop = routeShopStops(route)[0];
  const actions = append(
    node('div', 'route-actions'),
    button('去高德导航（第一站）', 'btn btn-primary', () => handlers.onNavigate?.(anchor, firstStop), 'external'),
    button('在地图上标出站点', 'btn btn-ghost', () => handlers.onShowOnMap?.(route), 'map'),
    button('复制完整路线（含返程）', 'btn btn-ghost', () => copyText(route.share_text || routeText(route)), 'copy'),
    button('复制分享链接', 'btn btn-ghost', () => {
      syncURL();
      copyText(location.href);
    }, 'link'),
  );
  box.append(actions);
  box.append(node('p', 'route-nav-note', '导航会在高德地图官方页面打开；本页的路线只是估算示意，不替代实时导航。'));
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
  if (hotel) applyBookedHotelSelection(true);
  syncBookedUI();
}

// 已订酒店是路线锚点：URL 未显式指定酒店时用它，手动选择酒店后以当前选择为准。
export function applyBookedHotelSelection(force = false) {
  const booked = readBookedHotel();
  const select = $('hotelFilter');
  if (!booked || !select) return;
  if (!force && new URLSearchParams(location.search).get('hotel_id')) return;
  if (![...select.options].some((option) => option.value === booked.id)) return;
  select.value = booked.id;
  if (typeof select.dispatchEvent === 'function') select.dispatchEvent(new Event('change'));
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
      node('span', '', '路线默认从这里出发并返回；可在筛选器手动改酒店。'),
    ),
    button('回到酒店卡', 'text-btn', () => {
      document.getElementById('hotelTab').click();
      $('hotelGallery').scrollIntoView({ behavior: 'smooth', block: 'start' });
    }, 'arrowLeft'),
    button('取消已订', 'text-btn', () => {
      saveBookedHotel(null);
      toast('已取消已订酒店');
    }, 'close'),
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
    }, 'info');
    toggler.setAttribute('aria-expanded', 'false');
    const foot = append(node('div', 'hg-card-foot'), toggler);
    if (hotel.booking_url) {
      const link = node('a', 'text-btn hg-link', '打开预订页');
      link.href = hotel.booking_url;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      link.append(
        svgEl('svg', { class: 'ui-icon', viewBox: '0 0 16 16', fill: 'none', stroke: 'currentColor', 'stroke-width': 1.5, 'aria-hidden': 'true' }),
        svgEl('path', { d: 'M5 11 11 5M6.5 5H11v4.5' }),
      );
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
    }, 'check');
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
      })), 'copy'),
      button('复制分享链接', 'btn btn-ghost', () => copyText(`${location.origin}${location.pathname}#${route.id}`), 'link'),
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
      li.append(button('查看关联店铺', 'text-btn', () => onOpenEvidence(other.id), 'evidence'));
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
    `设施与口味：堂食座位 ${tri(shop.seating, '有座位', '无座位')} · 辣度 ${tri(shop.spicy, '偏辣', '不辣')}`,
    `经营年限：${Number.isFinite(shop.heritage_years) ? `${shop.heritage_years} 年（来源见证据）` : '未知（不以 A 级代指老店）'}`,
    `过敏原申报：${allergenText}。申报信息不保证无交叉污染。`,
  ];
}
