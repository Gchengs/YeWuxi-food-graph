'use strict';

import {
  $,
  append,
  button,
  fieldLabels,
  icon,
  labels,
  localInputMinute,
  money,
  nowMinuteInput,
  node,
  relationLabels,
  show,
  sortLabels,
  svgEl,
  time,
  toast,
} from './dom.js';
import { areaName, params, state } from './api.js';
import { highlightShop, renderMapScene, syncMapSelection } from './map.js';

export function tagsFor(item) {
  const tags = node('div', 'tags');
  append(tags, node('span', 'tag', item.shop.category), node('span', 'tag', `${money(item.shop.avg_price)}/人`));
  if (item.walk_minutes != null) tags.append(node('span', 'tag', `估算步行 ${item.walk_minutes} 分钟`));
  // 语义召回与软偏好只是标注：它们不参与准入与排序，但用户有权看到「为什么它会出现」。
  // 列表是重新取的，item 上没有 ask 的标注时按查询串回查 state.semantic。
  const semantic = item.semantic_hit
    ?? (state.semantic?.key === params().toString() && state.semantic.ids.has(item.shop.id));
  if (semantic) tags.append(node('span', 'tag tag-semantic', '语义相关'));
  (item.soft_matches || []).forEach((label) => tags.append(node('span', 'tag tag-soft', label)));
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

// 排序结果只含营业中的店：打烊与营业证据过期的店在接口层就已排除，这里不再兜底判断。
function resultCard(item, index, handlers) {
  const card = node('article', `result-card status-open${state.selected === item.shop.id ? ' selected' : ''}`);
  card.id = `card-${item.shop.id}`;
  card.tabIndex = 0;
  card.setAttribute('aria-label', `${item.shop.name}，营业中，查看店铺介绍并规划路线`);
  const indexBadge = node('span', 'result-index', String(index + 1).padStart(2, '0'));
  indexBadge.setAttribute('aria-hidden', 'true');
  const body = node('div', 'result-body');
  const top = node('div', 'result-top');
  const title = append(
    node('div'),
    append(node('h3', 'result-name', item.shop.name), node('span', 'status-badge open', '营业中')),
    node('div', 'result-area', `${areaName(item.shop.area_id)} · ${item.shop.address || '地址待核验'}`),
  );
  const score = node('div', 'score', Number.isFinite(item.score) ? item.score.toFixed(1) : '—');
  score.append(node('small', '', '综合分 / 100'));
  append(top, title, score);
  const reasons = node('ul', 'reasons');
  (item.reasons || []).forEach((reason) => reasons.append(node('li', '', reason)));
  const why = node('details', 'why');
  why.append(node('summary', 'why-title', '为什么排在这里'), reasons);
  const foot = append(
    node('div', 'result-foot'),
    node('span', '', `预计到店 ${time(item.arrival_at)}`),
    node('span', '', `时刻表 ${item.shop.hours_label || '待核验'}`),
  );
  foot.append(
    button('查看证据', 'text-btn', (event) => {
      event.stopPropagation();
      handlers.onEvidence(item.shop.id, item);
    }, 'evidence'),
  );
  append(body, top, tagsFor(item), why, foot);
  append(card, indexBadge, body);
  const openCard = () => {
    selectShop(item.shop.id);
    handlers.onNavigate(item);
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

export function renderResults(data, handlers) {
  const pool = data.candidates || [];
  $('resultCount').textContent = String(data.candidates_total ?? pool.length);
  const excluded = data.not_open_total ?? 0;
  const sortLabel = sortLabels[data.query?.sort] || sortLabels.score;
  $('querySummary').textContent = `${time(params().get('at'))} 出发 · 按${sortLabel}排序`
    + (excluded ? ` · 已排除打烊/证据过期 ${excluded} 家` : '');
  $('resultsList').replaceChildren();
  pool.forEach((item, index) => $('resultsList').append(resultCard(item, index, handlers)));
  show($('emptyResults'), pool.length === 0);
  $('emptyReason').textContent = data.empty_reason || '当前时间、预算、步行与忌口条件下暂无营业中的店。可以放宽条件再看看。';
  const rescue = $('rescueEarlier');
  const rescueAt = data.rescue ? localInputMinute(data.rescue.at) : '';
  // 「提前出发」不能提前到过去：早于当前分钟的救援按钮直接不显示。
  if (data.rescue && pool.length === 0 && rescueAt && rescueAt >= nowMinuteInput()) {
    rescue.replaceChildren(
      icon('clock'),
      node('span', 'btn-label', `改到 ${time(data.rescue.at)} 出发（${data.rescue.total} 家）`),
    );
    rescue.dataset.at = rescueAt;
    show(rescue, true);
  } else {
    show(rescue, false);
  }
  renderUnavailable(data);
  renderNearMiss(data);
  renderRelax(data);
}

// 空结果时按单店说明「最接近的那一家差在哪」，四类原因各自给可操作的下一步。
// 不复用 empty_reason 的桶统计：最大桶常常只是分母噪音，会把人引到错误动作上。
function renderNearMiss(data) {
  const host = $('nearMissBlock');
  if (!host) return;
  host.replaceChildren();
  const list = data.near_miss || [];
  if (!list.length) {
    show(host, false);
    return;
  }
  const block = node('div', 'near-miss-inner');
  block.append(node('p', 'near-miss-title', '最接近的一家差在哪'));
  list.forEach((entry) => {
    const row = node('div', 'near-miss-row');
    row.append(node('p', 'near-miss-text', entry.text));
    if ((entry.candidates || []).length) {
      row.append(node('p', 'near-miss-note', `B 级候选：${entry.candidates.join('、')}`));
    }
    if (entry.action_kind) {
      row.append(button(entry.action, 'btn btn-ghost btn-compact',
        () => applyRelax({ kind: entry.action_kind, value: entry.action_value })));
    } else {
      row.append(node('p', 'near-miss-note', entry.action));
    }
    block.append(row);
  });
  host.append(block);
  show(host, true);
}

// 符合预算/步行/品类条件、但此刻去不了的店：单独成块，不混进上面的排序结果。
const UNAVAILABLE_SHOWN = 6;

function unavailableCard(item, index) {
  const shop = item.shop;
  const card = node('article', 'result-card unavailable-card');
  const indexBadge = node('span', 'result-index unavailable-index', String(index + 1).padStart(2, '0'));
  indexBadge.setAttribute('aria-hidden', 'true');
  const body = node('div', 'result-body');
  const top = node('div', 'result-top');
  const closed = item.status === 'closed';
  const title = append(
    node('div'),
    append(node('h3', 'result-name', shop.name),
      node('span', closed ? 'status-badge closed' : 'status-badge stale', closed ? '已打烊' : '营业证据过期')),
    node('div', 'result-area', `${areaName(shop.area_id)} · ${shop.address || '地址待核验'}`),
  );
  append(top, title);
  const reasons = node('ul', 'reasons');
  (item.reasons || []).forEach((reason) => reasons.append(node('li', '', reason)));
  const why = node('details', 'why');
  why.append(node('summary', 'why-title', '为什么去不了'), reasons);
  const foot = append(
    node('div', 'result-foot'),
    node('span', '', `预计到店 ${time(item.arrival_at)}`),
    node('span', '', `时刻表 ${shop.hours_label || '待核验'}`),
  );
  append(body, top, tagsFor(item), why, foot);
  append(card, indexBadge, body);
  return card;
}

function renderUnavailable(data) {
  const host = $('unavailableBlock');
  if (!host) return;
  const list = data.unavailable || [];
  const total = data.unavailable_total ?? list.length;
  host.replaceChildren();
  if (!list.length) {
    show(host, false);
    return;
  }
  const shown = list.slice(0, UNAVAILABLE_SHOWN);
  // 默认收起：这些店没有进入上面的推荐，不应占据主视线；展开才看「为什么去不了」。
  const details = node('details', 'unavailable-details');
  details.append(
    node('summary', 'unavailable-title', `还有 ${total} 家现在去不了 · 展开看原因`),
    node('p', 'unavailable-note',
      '这些店满足预算、步行与品类条件，但到店或用餐时段超出公示营业时间，或营业证据已过期，所以没有放进上面的推荐；换个时间或放宽条件即可。'),
  );
  shown.forEach((item, index) => details.append(unavailableCard(item, index)));
  if (total > shown.length) {
    details.append(node('p', 'unavailable-note', `其余 ${total - shown.length} 家未展开。`));
  }
  host.append(details);
  show(host, true);
}

// 结果过少时展示「放宽哪一项能多出几家」的一键建议；家数来自后端真实探测，不放宽任何硬约束。
export function applyRelax(option) {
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
  if (option.kind === 'area') targets.push(setValue('areaFilter', option.value));
  if (option.kind === 'at') targets.push(setValue('atFilter', localInputMinute(option.value)));
  if (option.kind === 'walk_budget') {
    targets.push(setValue('walkFilter', option.walk));
    targets.push(setValue('budgetFilter', option.budget));
  }
  targets.find(Boolean)?.dispatchEvent(new Event('change', { bubbles: true }));
}

function relaxQueryHint(data) {
  const query = data.query || {};
  const budget = query.budget ?? params().get('budget');
  const walk = query.max_walk_minutes ?? params().get('max_walk_minutes');
  const parts = [];
  if (budget !== undefined && budget !== null && budget !== '' && Number.isFinite(Number(budget))) {
    parts.push(`预算 ¥${Number(budget)}`);
  }
  if (walk !== undefined && walk !== null && walk !== '' && Number.isFinite(Number(walk))) {
    parts.push(`步行 ${Number(walk)} 分钟内`);
  }
  return parts.join(' / ');
}

function renderRelax(data) {
  const box = $('relaxOptions');
  if (!box) return;
  const nowMinute = nowMinuteInput();
  // 放宽方案里「提前出发」不能早于当前分钟，否则点完又被校验拉回现在。
  const options = (data.relax || []).filter((option) => option.kind !== 'at'
    || (localInputMinute(option.value) && localInputMinute(option.value) >= nowMinute));
  box.replaceChildren();
  const isEmpty = (data.total ?? 0) === 0;
  box.classList.toggle('relax-empty', isEmpty && options.length > 0);
  if (!options.length) {
    show(box, false);
    return;
  }
  const note = isEmpty
    ? (() => {
      const hint = relaxQueryHint(data);
      return `当前口径${hint ? `（${hint}）` : ''}下暂无营业中的店；放宽一项就能看到候选：`;
    })()
    : `当前条件只有 ${data.total ?? 0} 家可去，放宽一项能多出几家：`;
  box.append(node('p', 'relax-note', note));
  const actions = node('div', 'relax-actions');
  options.forEach((option) => {
    const variant = isEmpty ? 'btn btn-primary btn-compact' : 'btn btn-ghost btn-compact';
    actions.append(button(`${option.label}（${option.total} 家）`, variant, () => applyRelax(option)));
  });
  box.append(actions);
  show(box, true);
}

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

// 地图上的导航浮条：一眼看到起点、终点与估算步行，并直接跳高德官方导航。
export function renderNavBar(info, handlers = {}) {
  const bar = $('mapRouteBar');
  if (!bar) return;
  if (!info) {
    bar.replaceChildren();
    show(bar, false);
    return;
  }
  const text = node('div', 'map-route-text');
  if (info.eyebrow) text.append(node('span', 'map-route-eyebrow', info.eyebrow));
  text.append(node('strong', '', info.title));
  if (info.stats?.length) {
    const stats = node('div', 'map-route-stats');
    info.stats.forEach((stat) => stats.append(node('span', 'map-route-stat', stat)));
    text.append(stats);
  } else if (info.detail) {
    text.append(node('span', 'map-route-detail', info.detail));
  }
  if (info.note) text.append(node('span', 'map-route-note', info.note));
  const actions = node('div', 'map-route-actions');
  (info.actions || []).forEach((action) => {
    actions.append(button(action.label, action.primary ? 'btn btn-primary btn-compact' : 'text-btn', () => action.run(), action.icon));
  });
  actions.append(button('清除路线', 'text-btn', () => handlers.onClear?.(), 'close'));
  bar.replaceChildren(text, actions);
  show(bar, true);
}

// 右侧店铺介绍：点卡片后展开，包含评分构成、店铺事实、去程与返酒店估算，以及导航入口。
export function renderShopDetail(item, context = {}) {
  const host = $('shopDetail');
  if (!host) return;
  if (!item) {
    host.replaceChildren(node('p', 'detail-placeholder', '点任意店铺卡片：这里会展开店铺介绍，并从你的位置规划到店路线。'));
    return;
  }
  const shop = item.shop;
  const head = append(
    node('div', 'detail-head'),
    node('h2', 'detail-title', shop.name),
    node('span', 'status-badge open', '营业中'),
  );
  const meta = node('p', 'detail-meta', `${areaName(shop.area_id)} · ${shop.category} · ${money(shop.avg_price)}/人 · ${shop.address || '地址待核验'}`);
  const score = node('div', 'detail-score');
  score.append(node('b', '', Number.isFinite(item.score) ? item.score.toFixed(1) : '—'), node('small', '', '综合分 / 100'));
  const breakdown = node('div', 'score-breakdown');
  Object.entries(item.score_breakdown || {}).forEach(([key, value]) => {
    const row = node('div', 'score-row');
    const meter = node('meter');
    meter.min = 0;
    meter.max = 1;
    meter.value = Number.isFinite(value) ? value : 0;
    meter.setAttribute('aria-label', fieldLabels[key] || key);
    append(row, node('span', '', fieldLabels[key] || key), meter, node('span', '', Number.isFinite(value) ? value.toFixed(2) : '未知'));
    breakdown.append(row);
  });
  const facts = node('ul', 'detail-facts');
  formatShopFacts(shop).forEach((line) => facts.append(node('li', '', line)));
  const dishes = node('p', 'detail-dishes', `招牌：${(shop.signature_dishes || []).join('、') || '待核验'}`);
  const back = item.return_to_hotel;
  const nav = node('div', 'detail-nav');
  nav.append(
    node('p', 'detail-nav-line', `去程：${context.originName || '入住酒店'} → 本店，估算步行 ${item.walk_minutes} 分钟（约 ${item.estimated_walk_m} 米，非导航），预计 ${time(item.arrival_at)} 到店。`),
  );
  if (back) {
    nav.append(
      node('p', 'detail-nav-line', `返程：吃完回${context.hotelName || '入住酒店'}，估算步行 ${back.walk_minutes} 分钟（约 ${back.estimated_walk_m} 米，非导航）。`),
    );
  }
  nav.append(
    node('p', 'detail-nav-note', '地图上的连线只是起终点示意，不是路网；最优步行路线请点下面的高德导航。'),
  );
  const actions = node('div', 'detail-actions');
  actions.append(
    button('去高德导航（到这家店）', 'btn btn-primary btn-compact', () => context.onGo?.(), 'external'),
    button('吃完回酒店导航', 'btn btn-ghost btn-compact', () => context.onBack?.(), 'bed'),
    button('查看证据', 'text-btn', () => context.onEvidence?.(shop.id, item), 'evidence'),
  );
  const reasons = node('ul', 'reasons');
  (item.reasons || []).forEach((reason) => reasons.append(node('li', '', reason)));
  const why = node('details', 'why');
  why.append(node('summary', 'why-title', '为什么排在这里'), reasons);
  host.replaceChildren(head, meta, score, breakdown, dishes, facts, nav, actions, why);
}

export function renderMap(onOpenEvidence, onSelect = selectShop) {
  const areaId = $('areaFilter').value;
  const hotel = state.bootstrap.hotels.find((h) => h.id === $('hotelFilter').value);
  const items = state.candidates || [];
  const pickedIds = new Set(items.map((item) => item.shop.id));
  // 地图要完整展示约定的 100 家：未进入本次排序结果的店（含打烊、证据过期、B/C 级）一律是无编号灰点。
  const restShops = state.bootstrap.shops.filter((s) => !pickedIds.has(s.id) && (!areaId || s.area_id === areaId));
  const aPoints = items.map((item, index) => ({
    shop: item.shop,
    label: String(index + 1),
    type: 'pick',
    walkMinutes: item.walk_minutes,
    arrivalAt: item.arrival_at,
    title: `${item.shop.name} · 营业中 · 预计步行 ${item.walk_minutes != null ? `${item.walk_minutes} 分钟` : '待核验'}`,
  }));
  const bPoints = restShops.map((shop) => ({
    shop,
    label: '',
    type: 'b',
    title: `${shop.name} · 不在本次营业中的排序结果内${shop.duplicate_of ? ` · 已并入 ${shop.duplicate_of}` : ''}`,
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
    onSelect,
    onHotel: () => toast(`${hotel.name} · 当前入住酒店`),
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
    svg.append(
      svgEl(
        'text',
        { class: 'graph-edge-label', x: Math.round((src.x + dst.x) / 2), y: Math.round((src.y + dst.y) / 2) - 4, 'text-anchor': 'middle' },
        relationLabels[edge.type] || edge.type,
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
