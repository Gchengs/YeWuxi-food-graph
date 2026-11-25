'use strict';

// All API/user text enters the DOM via textContent. No external services or libraries.
const $ = (id) => document.getElementById(id);
const state = { bootstrap: null, items: [], route: null, tab: 'explore', selected: null, request: 0, detailsRequest: 0 };
const labels = { seafood: '海鲜', peanut: '花生', milk: '乳制品', egg: '蛋类' };
const sourceLabels = { official: '官方资料', phone: '电话核验', platform: '平台资料', ugc: '用户内容' };
const fieldLabels = { hours: '营业时间', price: '价格', address: '地址', other: '其他', allergens: '过敏原', family: '亲子', quality: '品质', distance: '距离', value: '性价比', heritage: '传承', night: '夜间适配' };
let debounceTimer;
let toastTimer;

function node(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text !== undefined && text !== null) el.textContent = String(text);
  return el;
}
function button(text, className, action) {
  const el = node('button', className, text);
  el.type = 'button';
  el.addEventListener('click', action);
  return el;
}
function append(parent, ...children) { children.filter(Boolean).forEach((el) => parent.append(el)); return parent; }
function show(el, visible) { el.classList.toggle('hidden', !visible); }
function money(value) { return Number.isFinite(Number(value)) && value !== null ? `¥${value}` : '价格待核验'; }
function time(value, date = false) {
  if (!value || Number.isNaN(new Date(value).getTime())) return '时间待核验';
  return new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', ...(date ? { month: '2-digit', day: '2-digit' } : {}), hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(new Date(value));
}
function localInput(value) {
  if (!value) return '';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return '';
  const parts = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23' }).format(d);
  return parts.replace(' ', 'T');
}
function inputAt() {
  const value = $('atFilter').value;
  // datetime-local may serialize either minutes or seconds. Never append seconds twice.
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?$/.test(value) || !$('atFilter').validity.valid) return '';
  return `${value.length === 16 ? `${value}:00` : value}+08:00`;
}
function areaName(id) { return state.bootstrap.areas.find((a) => a.id === id)?.name || '片区待核验'; }
function toast(message) {
  $('toast').textContent = message;
  $('toast').classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $('toast').classList.remove('show'), 3200);
}
async function api(path, options) {
  const response = await fetch(path, options);
  let data;
  try { data = await response.json(); } catch { throw new Error('服务返回了非 JSON 内容，请检查本地服务。'); }
  if (!response.ok) throw new Error(data.error?.message || `请求失败（${response.status}）`);
  return data;
}
function params() {
  const p = new URLSearchParams();
  p.set('hotel_id', $('hotelFilter').value);
  // Explicitly encode the UTC+8 offset with URLSearchParams: '+' must become %2B.
  const at = inputAt();
  if (at) p.set('at', at);
  p.set('budget', $('budgetFilter').value);
  p.set('max_walk_minutes', $('walkFilter').value);
  p.set('family', String($('familyFilter').checked));
  p.set('avoid', [...document.querySelectorAll('.avoid:checked')].map((el) => el.value).join(','));
  if ($('areaFilter').value) p.set('area_id', $('areaFilter').value);
  if ($('categoryFilter').value) p.set('category', $('categoryFilter').value);
  if ($('queryFilter').value.trim()) p.set('q', $('queryFilter').value.trim());
  return p;
}
function syncURL(replace = true) {
  if (!state.bootstrap || !inputAt()) return;
  const url = new URL(location.href);
  url.search = params().toString();
  url.searchParams.set('duration', $('durationFilter').value);
  url.searchParams.set('tab', state.tab);
  url.hash = '';
  history[replace ? 'replaceState' : 'pushState']({}, '', url);
}
function restoreFilters() {
  $('areaFilter').value = '';
  $('hotelFilter').selectedIndex = 0;
  $('categoryFilter').value = '';
  $('budgetFilter').max = '200';
  $('budgetFilter').value = '40';
  $('walkFilter').value = '15';
  $('durationFilter').value = '60';
  const p = new URLSearchParams(location.search);
  const selectValue = (id, value) => { if (value && [...$(id).options].some((o) => o.value === value)) $(id).value = value; };
  selectValue('areaFilter', p.get('area_id'));
  selectValue('hotelFilter', p.get('hotel_id'));
  selectValue('categoryFilter', p.get('category'));
  const at = p.get('at');
  $('atFilter').value = localInput(at && /(?:Z|[+-]\d{2}:\d{2})$/i.test(at) ? at : state.bootstrap.demo_at) || localInput(state.bootstrap.demo_at);
  const budget = Number(p.get('budget'));
  if (Number.isInteger(budget) && budget >= 1 && budget <= 1000) {
    $('budgetFilter').max = String(Math.max(200, budget));
    $('budgetFilter').value = String(budget);
  }
  const walk = Number(p.get('max_walk_minutes'));
  if (Number.isInteger(walk) && walk >= 1 && walk <= 60) $('walkFilter').value = String(walk);
  $('familyFilter').checked = p.get('family') === 'true';
  const avoid = (p.get('avoid') || '').split(',');
  document.querySelectorAll('.avoid').forEach((el) => { el.checked = avoid.includes(el.value); });
  $('queryFilter').value = p.get('q') || '';
  const duration = Number(p.get('duration'));
  if (Number.isInteger(duration) && duration >= 20 && duration <= 120) {
    if (![...$('durationFilter').options].some((o) => Number(o.value) === duration)) $('durationFilter').append(new Option(`${duration} 分钟`, String(duration)));
    $('durationFilter').value = String(duration);
  }
  state.tab = ['explore', 'hotel', 'route'].includes(p.get('tab')) ? p.get('tab') : 'explore';
  updateRangeLabels();
}
function updateRangeLabels() {
  $('budgetValue').textContent = $('budgetFilter').value;
  $('walkValue').textContent = $('walkFilter').value;
}
function setTab(tab, update = true) {
  state.tab = tab;
  document.querySelectorAll('.tab').forEach((el) => {
    const active = el.dataset.tab === tab;
    el.classList.toggle('active', active);
    el.setAttribute('aria-selected', String(active));
  });
  document.querySelectorAll('.tab-panel').forEach((el) => { el.hidden = el.dataset.panel !== tab; });
  if (update) syncURL();
}
function panelMessage(container, title, message, retry) {
  const box = node('div', 'empty');
  append(box, node('h3', '', title), node('p', '', message));
  if (retry) box.append(button('重新加载 →', 'text-btn', retry));
  container.replaceChildren(box);
}
function loadingPanel(container) { container.replaceChildren(append(node('div', 'state-panel'), node('div', 'spinner'), node('p', '', '正在寻找今晚的答案…'))); }

async function init() {
  show($('loading'), true);
  show($('errorState'), false);
  show($('appContent'), false);
  try {
    state.bootstrap = await api('/api/bootstrap');
    const data = state.bootstrap;
    if (!Array.isArray(data.areas) || !Array.isArray(data.hotels) || !Array.isArray(data.shops)) throw new Error('启动数据结构不完整。');
    $('areaFilter').replaceChildren(new Option('全部片区', ''));
    data.areas.forEach((a) => $('areaFilter').append(new Option(a.name, a.id)));
    $('hotelFilter').replaceChildren(...data.hotels.map((h) => new Option(h.name, h.id)));
    $('categoryFilter').replaceChildren(new Option('不限类别', ''), ...(data.categories || []).map((c) => new Option(c, c)));
    $('correctionShop').replaceChildren(...data.shops.map((s) => new Option(s.name, s.id)));
    $('demoAt').textContent = `演示时刻 ${time(data.demo_at, true)} · UTC+8`;
    $('globalNotice').textContent = `${data.disclaimer || '全部商户、酒店与证据均为虚构演示数据。'} 路程为估算，非导航；营业信息不是实时状态。忌口为申报信息，不保证无交叉污染。`;
    show($('globalNotice'), true);
    restoreFilters();
    setTab(state.tab, false);
    show($('loading'), false);
    show($('appContent'), true);
    await refresh();
  } catch (error) {
    show($('loading'), false);
    $('errorMessage').textContent = error.message;
    show($('errorState'), true);
  }
}
async function refresh() {
  clearTimeout(debounceTimer);
  if (!inputAt()) { toast('请先选择有效的日期和时间（北京时间，精确到秒）。'); setTab('explore', false); $('atFilter').focus(); return; }
  if ([...$('queryFilter').value.trim()].length > 100) { toast('搜索词至多 100 字。'); setTab('explore', false); $('queryFilter').focus(); return; }
  const request = ++state.request;
  const p = params();
  syncURL();
  $('resultCount').textContent = '…';
  loadingPanel($('resultsList'));
  show($('emptyResults'), false);
  loadingPanel($('hotelCards'));
  loadingPanel($('routeContent'));
  $('applyFilters').disabled = true;
  $('applyFilters').textContent = '正在寻找…';
  const hotelQuery = new URLSearchParams(p);
  hotelQuery.set('limit', '3');
  const routeQuery = new URLSearchParams(p);
  routeQuery.set('duration', $('durationFilter').value);
  p.set('limit', '50');
  await Promise.all([
    api(`/api/recommendations?${p}`).then((data) => {
      if (request !== state.request) return;
      state.items = data.items || [];
      renderResults(data);
      renderMap();
    }).catch((error) => {
      if (request !== state.request) return;
      state.items = [];
      $('resultCount').textContent = '—';
      panelMessage($('resultsList'), '推荐加载失败', error.message, refresh);
      renderMap();
    }),
    api(`/api/hotels/${encodeURIComponent(p.get('hotel_id'))}?${hotelQuery}`).then((data) => {
      if (request === state.request) renderHotel(data);
    }).catch((error) => { if (request === state.request) panelMessage($('hotelCards'), '酒店卡加载失败', error.message, refresh); }),
    api(`/api/routes?${routeQuery}`).then((data) => {
      if (request === state.request) renderRoute(data);
    }).catch((error) => { if (request === state.request) { state.route = null; panelMessage($('routeContent'), '路线加载失败', error.message, refresh); } })
  ]);
  if (request === state.request) {
    $('applyFilters').disabled = false;
    $('applyFilters').textContent = '找今晚的答案 →';
  }
}
function tagsFor(item) {
  const tags = node('div', 'tags');
  append(tags, node('span', 'tag', item.shop.category), node('span', 'tag', `${money(item.shop.avg_price)}/人`));
  if (item.walk_minutes != null) tags.append(node('span', 'tag', `估算步行 ${item.walk_minutes} 分钟`));
  if (item.shop.data_level === 'B') tags.append(node('span', 'tag level-b', 'B级 · 仅展示'));
  else tags.append(node('span', 'tag', 'A级 · 信息较完整'));
  return tags;
}
function renderResults(data) {
  $('resultCount').textContent = String(data.total ?? state.items.length);
  $('querySummary').textContent = `${time(params().get('at'))} 出发 · 综合分排序`;
  $('resultsList').replaceChildren();
  const eligible = state.items.filter((item) => item.shop.data_level === 'A');
  eligible.forEach((item, index) => {
    const card = node('article', 'result-card');
    card.id = `card-${item.shop.id}`;
    card.tabIndex = 0;
    card.setAttribute('aria-label', `${item.shop.name}，查看推荐与证据`);
    const top = node('div', 'result-top');
    const title = append(node('div'), node('div', 'result-name', `${String(index + 1).padStart(2, '0')} · ${item.shop.name}`), node('div', 'result-area', `${areaName(item.shop.area_id)} · ${item.shop.address || '地址待核验'}`));
    const score = node('div', 'score', Number.isFinite(item.score) ? item.score.toFixed(1) : '—');
    score.append(node('small', '', '综合分 / 100'));
    append(top, title, score);
    const reasons = node('ul', 'reasons');
    (item.reasons || []).forEach((reason) => reasons.append(node('li', '', reason)));
    const foot = append(node('div', 'result-foot'), node('span', '', `预计到店 ${time(item.arrival_at)}`), node('span', '', `时刻表 ${item.shop.hours_label || '待核验'}`));
    foot.append(button('查看证据 ↗', 'text-btn', (event) => { event.stopPropagation(); openEvidence(item.shop.id, item); }));
    append(card, top, tagsFor(item), reasons, foot);
    card.addEventListener('click', () => selectShop(item.shop.id));
    card.addEventListener('keydown', (event) => { if (event.target === card && (event.key === 'Enter' || event.key === ' ')) { event.preventDefault(); selectShop(item.shop.id); } });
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
function renderMap() {
  const hotel = state.bootstrap.hotels.find((h) => h.id === $('hotelFilter').value);
  const items = state.items.filter((item) => item.shop.data_level === 'A');
  const bShops = state.bootstrap.shops.filter((s) => s.data_level === 'B' && (!$('areaFilter').value || s.area_id === $('areaFilter').value));
  const points = [...items.map((item, i) => ({ shop: item.shop, label: String(i + 1), type: 'shop' })), ...bShops.map((shop) => ({ shop, label: 'B', type: 'b' }))];
  if (hotel) points.push({ shop: hotel, label: '住', type: 'hotel' });
  const reference = [...state.bootstrap.areas, ...state.bootstrap.hotels, ...state.bootstrap.shops].filter((p) => Number.isFinite(p.lng) && Number.isFinite(p.lat));
  const lngs = reference.map((p) => p.lng), lats = reference.map((p) => p.lat);
  const minLng = Math.min(...lngs), maxLng = Math.max(...lngs), minLat = Math.min(...lats), maxLat = Math.max(...lats);
  $('mapPoints').replaceChildren();
  points.forEach(({ shop, label, type }) => {
    if (!Number.isFinite(shop.lng) || !Number.isFinite(shop.lat)) return;
    const marker = button(label, `map-point ${type}${state.selected === shop.id ? ' selected' : ''}`, () => {
      if (type === 'b') openEvidence(shop.id);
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
function selectShop(id, scroll = false) {
  state.selected = id;
  document.querySelectorAll('.result-card').forEach((el) => el.classList.toggle('selected', el.id === `card-${id}`));
  document.querySelectorAll('.map-point').forEach((el) => {
    el.classList.toggle('selected', el.dataset.shopId === id);
    el.setAttribute('aria-pressed', String(el.dataset.shopId === id));
  });
  const card = $(`card-${id}`);
  if (card && scroll) { card.scrollIntoView({ behavior: 'smooth', block: 'nearest' }); card.focus({ preventScroll: true }); }
}
function renderHotel(data) {
  const container = $('hotelCards');
  container.replaceChildren();
  const hotel = data.hotel;
  const info = node('section', 'hotel-info');
  append(info, node('h3', '', hotel.name), node('p', '', `${areaName(hotel.area_id)} · ${hotel.address}`), node('p', '', `酒店价格参考 ${money(hotel.price_min)}–${money(hotel.price_max)} / 晚 · 价格日期 ${hotel.price_date || '待核验'}`), node('p', '', `${hotel.disclosure || ''} ${data.disclaimer || ''}`));
  info.append(node('p', '', '虚构酒店 · 无预订入口。附近宵夜距离为估算，限定 1000 米内，最多展示 3 家。'));
  container.append(info);
  const nearby = (data.nearby || []).filter((item) => item.shop.data_level === 'A').slice(0, 3);
  if (!nearby.length) { container.append(append(node('div', 'empty hotel-empty'), node('h3', '', '酒店周边暂无符合条件的宵夜'), node('p', '', '返回地图探索调整预算、步行或出发时间。'))); return; }
  nearby.forEach((item, index) => {
    const card = node('article', 'hotel-card');
    const head = append(node('div', 'hotel-card-head'), node('p', 'section-kicker', `NIGHT BITE / 0${index + 1}`), node('h3', '', item.shop.name), node('span', 'area', item.shop.category));
    const body = append(node('div', 'hotel-card-body'), tagsFor(item), node('p', '', (item.shop.signature_dishes || []).join(' · ') || '招牌菜待核验'), node('p', '', (item.reasons || []).join('；')), node('p', '', `预计到店 ${time(item.arrival_at)} · 预计吃完 ${time(item.service_end_at)}`), node('p', '', `营业时刻表 ${item.shop.hours_label || '待核验'}（非实时）`));
    const foot = append(node('div', 'hotel-card-foot'), node('span', '', `综合分 ${Number.isFinite(item.score) ? item.score.toFixed(1) : '待核验'} · 估算 ${item.estimated_walk_m ?? '—'} 米`), button('证据详情 ↗', 'text-btn', () => openEvidence(item.shop.id, item)));
    append(card, head, body, foot);
    container.append(card);
  });
}
function renderRoute(data) {
  state.route = data.route;
  if (!data.route) { panelMessage($('routeContent'), '今晚先不赶路', data.empty_reason || '在当前预算与时长内暂无可完整走完并返回酒店的路线。'); return; }
  const route = data.route;
  const box = node('div', 'route-box');
  box.append(node('h3', 'route-title', route.title));
  const summary = node('div', 'route-summary');
  [[`${route.total_minutes} 分钟`, '含用餐与返程'], [`${route.total_estimated_walk_m} 米`, '全程估算步行'], [money(route.estimated_cost), '预计每人总额'], [time(route.return_at), '预计回到酒店']].forEach(([value, label]) => summary.append(append(node('div', 'route-stat'), node('b', '', value), node('span', '', label))));
  box.append(summary);
  const list = node('ol', 'route-stops');
  (route.stops || []).forEach((stop, index) => {
    const el = node('li', `route-stop ${stop.type === 'hotel' ? 'hotel-stop' : ''}`);
    const description = stop.type === 'hotel' ? (index === 0 ? '从入住酒店出发' : '返程到达酒店') : `本段估算步行 ${stop.walk_minutes} 分钟 · 停留 ${stop.stay_minutes} 分钟`;
    const info = append(node('div', 'stop-info'), node('h3', '', stop.name), node('p', '', description));
    if (stop.type === 'shop') info.append(button('查看店铺证据 ↗', 'text-btn', () => openEvidence(stop.id)));
    append(el, node('span', 'stop-dot', stop.type === 'hotel' ? '住' : String(index)), info, node('div', 'stop-time', `${time(stop.arrival_at)}${stop.departure_at ? ` — ${time(stop.departure_at)}` : ''}`));
    list.append(el);
  });
  box.append(list);
  const warnings = node('ul', 'warnings');
  [...(route.warnings || []), '虚构演示路线，示意图非导航。估算步行不考虑实时路况；出发前请再次确认营业。'].forEach((text) => warnings.append(node('li', '', text)));
  box.append(warnings);
  const actions = append(node('div', 'route-actions'), button('复制完整路线（含返程）', 'btn btn-primary', () => copyText(route.share_text || routeText(route))), button('复制分享链接 ↗', 'btn btn-ghost', () => { syncURL(); copyText(location.href); }));
  box.append(actions);
  $('routeContent').replaceChildren(box);
}
function routeText(route) { return [route.title, ...route.stops.map((stop) => `${time(stop.arrival_at)} ${stop.name}`), `预计返酒店 ${time(route.return_at)}，每人约 ${money(route.estimated_cost)}。虚构演示，非导航。`].join('\n'); }
async function copyText(text) {
  try { await navigator.clipboard.writeText(text); toast('已复制到剪贴板'); }
  catch {
    const input = node('textarea', 'copy-fallback'); input.value = text; document.body.append(input); input.select();
    const success = document.execCommand('copy'); input.remove(); toast(success ? '已复制到剪贴板' : '复制未完成，请手动复制地址栏链接。');
  }
}
async function openEvidence(id, recommendation) {
  const request = ++state.detailsRequest;
  $('dialogTitle').textContent = '证据详情';
  loadingPanel($('dialogBody'));
  if (!$('evidenceDialog').open) $('evidenceDialog').showModal();
  try {
    const data = await api(`/api/shops/${encodeURIComponent(id)}`);
    if (request !== state.detailsRequest || !$('evidenceDialog').open) return;
    const shop = data.shop;
    $('dialogTitle').textContent = shop.name;
    const body = $('dialogBody');
    body.replaceChildren();
    append(body, node('p', 'detail-disclaimer', `虚构演示 · ${shop.data_level}级信息完整度${shop.data_level === 'B' ? ' · 仅展示，不参与推荐与路线' : '（不是历史等级）'} · 营业非实时`), node('p', 'detail-text', `${shop.address || '地址待核验'} · ${money(shop.avg_price)}/人 · ${shop.hours_label || '营业时间待核验'}`));
    body.append(node('p', 'detail-text', `过敏原申报：${shop.allergens === null || shop.allergens === undefined ? '未知' : shop.allergens.length ? shop.allergens.map((a) => labels[a] || a).join('、') : '未申报所列过敏原'}。该信息不保证无交叉污染。`));
    const item = recommendation || state.items.find((r) => r.shop.id === id);
    if (item) {
      const scores = node('div', 'score-breakdown');
      scores.append(node('h3', '', `综合分 ${item.score} / 100`));
      Object.entries(item.score_breakdown || {}).forEach(([key, value]) => {
        const row = node('div', 'score-row');
        const meter = node('meter'); meter.min = 0; meter.max = 1; meter.value = value;
        meter.setAttribute('aria-label', fieldLabels[key] || key);
        append(row, node('span', '', fieldLabels[key] || key), meter, node('span', '', Number.isFinite(value) ? value.toFixed(2) : '未知'));
        scores.append(row);
      });
      append(body, scores, node('p', 'detail-text', `直线 ${item.distance_m} 米 · 估算步行 ${item.estimated_walk_m} 米；证据有效至 ${time(item.fresh_until, true)}。此分数是演示规则计算，不是真实用户实验结论。`));
    }
    body.append(node('h3', 'detail-heading', `核验记录 · ${(data.evidence || []).length} 条`));
    if (!data.evidence?.length) body.append(node('p', 'detail-text', '暂无可展示的证据，信息仍待核验。'));
    (data.evidence || []).forEach((evidence) => {
      const el = node('article', 'evidence-item');
      append(el, append(node('div', 'evidence-meta'), node('span', '', `${sourceLabels[evidence.source_type] || evidence.source_type} · ${fieldLabels[evidence.field] || evidence.field}`), node('span', '', ({ supports: '支持', closed: '闭店信息', uncertain: '待确认' })[evidence.result] || evidence.result)), node('p', '', evidence.source_title), node('p', '', evidence.quote), node('small', '', `采集 ${time(evidence.observed_at, true)} · 失效 ${time(evidence.expires_at, true)} · 虚构证据`));
      body.append(el);
    });
    const relations = node('details', 'relations');
    relations.append(node('summary', '', `关联记录 · ${(data.relations || []).length} 条`));
    (data.relations || []).forEach((r) => relations.append(node('p', 'detail-text', `${r.head_id} → ${r.relation} → ${r.tail_id} · 证据 ${r.evidence_id || '未关联'}`)));
    body.append(relations);
    body.append(button('这条信息有误？提交纠错 →', 'text-btn', () => { $('evidenceDialog').close(); openCorrection(id); }));
  } catch (error) { if (request === state.detailsRequest) panelMessage($('dialogBody'), '证据加载失败', error.message, () => openEvidence(id, recommendation)); }
}
function openCorrection(id) {
  if (id) $('correctionShop').value = id;
  $('correctionStatus').textContent = '仅提交商户信息，不收集账号、联系方式或其他个人数据。提交后待人工审核，不直接更改推荐。';
  if (!$('correctionDialog').open) $('correctionDialog').showModal();
}
async function submitCorrection(event) {
  event.preventDefault();
  const message = $('correctionMessage').value.trim();
  if ([...message].length < 5 || [...message].length > 500) { $('correctionStatus').textContent = '请填写 5–500 字的具体纠错内容。'; return; }
  const submit = $('correctionForm').querySelector('[type="submit"]');
  submit.disabled = true;
  $('correctionStatus').textContent = '正在提交…';
  try {
    const data = await api('/api/corrections', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ shop_id: $('correctionShop').value, field: $('correctionField').value, message }) });
    $('correctionStatus').textContent = `${data.message || '纠错已收到，等待人工审核。'} 记录编号：${data.id}`;
    $('correctionMessage').value = '';
    toast('纠错已提交 · 待人工审核');
  } catch (error) { $('correctionStatus').textContent = error.message; }
  finally { submit.disabled = false; }
}
function resetFilters() {
  $('areaFilter').value = '';
  $('hotelFilter').selectedIndex = 0;
  $('atFilter').value = localInput(state.bootstrap.demo_at);
  $('budgetFilter').max = '200'; $('budgetFilter').value = '40';
  $('walkFilter').value = '15'; $('categoryFilter').value = ''; $('queryFilter').value = '';
  $('familyFilter').checked = false;
  document.querySelectorAll('.avoid').forEach((el) => { el.checked = false; });
  $('durationFilter').value = '60'; updateRangeLabels(); refresh();
}

document.querySelectorAll('.tab').forEach((el) => el.addEventListener('click', () => setTab(el.dataset.tab)));
document.querySelectorAll('[data-close-dialog]').forEach((el) => el.addEventListener('click', () => el.closest('dialog').close()));
document.querySelectorAll('dialog').forEach((el) => el.addEventListener('click', (event) => { if (event.target === el) { const rect = el.getBoundingClientRect(); if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) el.close(); } }));
$('applyFilters').addEventListener('click', refresh);
$('resetFilters').addEventListener('click', resetFilters);
$('retryBtn').addEventListener('click', init);
$('hotelRefresh').addEventListener('click', refresh);
$('feedbackBtn').addEventListener('click', () => { if (state.bootstrap) openCorrection(); else toast('请先连接本地服务并加载商户数据。'); });
$('correctionForm').addEventListener('submit', submitCorrection);
['budgetFilter', 'walkFilter'].forEach((id) => $(id).addEventListener('input', updateRangeLabels));
['areaFilter', 'hotelFilter', 'atFilter', 'categoryFilter', 'familyFilter', 'budgetFilter', 'walkFilter', 'durationFilter'].forEach((id) => $(id).addEventListener('change', () => { clearTimeout(debounceTimer); debounceTimer = setTimeout(refresh, 180); }));
document.querySelectorAll('.avoid').forEach((el) => el.addEventListener('change', () => { clearTimeout(debounceTimer); debounceTimer = setTimeout(refresh, 180); }));
$('queryFilter').addEventListener('keydown', (event) => { if (event.key === 'Enter') refresh(); });
$('loosenFilters').addEventListener('click', () => { $('budgetFilter').value = '100'; $('walkFilter').value = '30'; $('categoryFilter').value = ''; $('queryFilter').value = ''; $('areaFilter').value = ''; updateRangeLabels(); refresh(); });
window.addEventListener('popstate', () => { if (state.bootstrap) { restoreFilters(); setTab(state.tab, false); refresh(); } });
init();
