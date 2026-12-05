'use strict';

import { $, button, inputAt, labels, loadingPanel, localInput, node, panelMessage, show, svgEl, time, toast } from './js/dom.js';
import { api, params, restoreFilters, state, syncURL, updateRangeLabels } from './js/api.js';
import { initWheels } from './js/wheel.js';
import { initWelcome } from './js/welcome.js';
import {
  applyBookedHotelSelection,
  amapNavigationUrl,
  initHotelGalleryFilter,
  renderHotel,
  renderHotelGallery,
  renderMap,
  renderMapRouteBar,
  renderResults,
  renderRoute,
  renderRouteShowcase,
  syncBookedUI,
} from './js/render.js';
import {
  clearMe,
  clearRoute,
  drawRoute,
  flyToPoint,
  initAreaSwitch,
  isManualLocate,
  onMapClick,
  placeMe,
  refreshMapSize,
  resetMapView,
  setManualLocate,
  syncAreaSwitch,
  updateAreaSummary,
  wgs84ToGcj02,
} from './js/map.js';
import { openCorrection, openDataCard, openEvidence, submitCorrection } from './js/dialogs.js';

let debounceTimer;
let hotelGalleryArea = '';
let ratingStars = 0;
const trip = { active: false, routeId: '', pendingPrompt: false };

// 忌口是「隐藏 checkbox + 可见小按钮」，程序改值后要同步按钮的按下态。
function syncAvoidChips() {
  document.querySelectorAll('.chip input').forEach((input) => {
    input.closest('.chip')?.classList.toggle('is-on', input.checked);
  });
}

async function loadHotelContent() {
  try {
    const data = await api('/api/hotel-cards');
    state.hotelContent = data;
    initHotelGalleryFilter(data, (areaId) => {
      hotelGalleryArea = areaId;
      renderHotelGallery(data, hotelGalleryArea);
    });
    renderHotelGallery(data, hotelGalleryArea);
    renderRouteShowcase(data);
    syncBookedUI();
    if (location.hash.startsWith('#route-')) {
      setTab('route', false);
      requestAnimationFrame(() => document.getElementById(location.hash.slice(1))?.scrollIntoView({ block: 'start' }));
    }
  } catch (error) {
    panelMessage($('hotelGallery'), '酒店卡暂时没有展开', error.message);
    panelMessage($('routeShowcase'), '精选路线暂时没有展开', error.message);
  }
}

export function setTab(tab, update = true) {
  state.tab = tab;
  document.querySelectorAll('.tab').forEach((el) => {
    const active = el.dataset.tab === tab;
    el.classList.toggle('active', active);
    el.setAttribute('aria-selected', String(active));
    el.tabIndex = active ? 0 : -1;
  });
  document.querySelectorAll('.tab-panel').forEach((el) => {
    el.hidden = el.dataset.panel !== tab;
  });
  if (tab === 'explore') refreshMapSize();
  if (update) syncURL();
}

const ASK_SUGGESTIONS = [
  '22:30 住清名桥，人均30，步行10分钟内，不吃海鲜',
  '凌晨1点吃夜宵，预算50，不吃海鲜',
  '帮我安排一小时夜宵路线，住崇安寺，人均50',
  '南长街附近有什么营业到23点后的甜品？',
  '步行5分钟能找到人均20以内的馄饨吗？',
];

function showAskSuggestions() {
  show($('askSuggestions'), true);
  $('askInput').setAttribute('aria-expanded', 'true');
}

function hideAskSuggestions() {
  show($('askSuggestions'), false);
  $('askInput').setAttribute('aria-expanded', 'false');
}

function initAsk() {
  const input = $('askInput');
  const list = $('askSuggestions');
  if (!input || !list) return;
  list.replaceChildren(node('p', 'ask-suggestions-label', '猜你想问'));
  ASK_SUGGESTIONS.forEach((text) => {
    const item = node('button', 'ask-suggestion', text);
    item.type = 'button';
    item.setAttribute('role', 'option');
    item.addEventListener('click', () => {
      input.value = text;
      hideAskSuggestions();
      submitAsk();
    });
    list.append(item);
  });
  input.addEventListener('focus', showAskSuggestions);
  input.addEventListener('click', showAskSuggestions);
  input.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') hideAskSuggestions();
  });
  $('askForm').addEventListener('submit', (event) => {
    event.preventDefault();
    submitAsk();
  });
}

function renderAskAnswer(data) {
  const query = data.query || {};
  const method = data.intent?.method === 'llm'
    ? '模型解析意图 · 结果仍由规则引擎生成'
    : (data.llm?.enabled ? '规则解析 · 本次未调用模型' : '规则解析 · 未配置模型');
  const chips = [];
  if ((query.avoid || []).length) chips.push(`避开${query.avoid.map((item) => labels[item] || item).join('、')}`);
  if (query.category) chips.push(query.category);
  if (query.q) chips.push(query.q);
  if (data.intent?.tool === 'route') chips.push('夜间路线');
  const children = [
    node('p', 'ask-answer-kicker', method + (chips.length ? ` · ${chips.join(' · ')}` : '')),
    node('p', 'ask-answer-text', data.answer || '已按这句话更新筛选。'),
  ];
  const retrieval = data.retrieval;
  if (retrieval && retrieval.chunks) {
    const refs = (retrieval.citations || [])
      .map((citation) => `[${citation.evidence_id || citation.chunk_id}]`)
      .slice(0, 3);
    children.push(node('p', 'ask-answer-cite',
      `语义召回 ${retrieval.chunks} 条${refs.length ? ` · 引用 ${refs.join('、')}` : ''}`));
  }
  $('askAnswer').replaceChildren(...children);
  show($('askAnswer'), true);
}

// 问句回答不只是一段文字：把可点的结果与动作挂上去，让「问了」之后能直接用。
function renderAskActions(tool) {
  const host = $('askAnswer');
  if (!host) return;
  const actions = node('div', 'ask-answer-actions');
  if (tool === 'route' && state.route) {
    actions.append(
      button('在地图上标出站点', 'btn btn-ghost btn-compact', () => showRouteOnMap(state.route), 'map'),
      button('去高德导航', 'btn btn-primary btn-compact', () => {
        const anchor = state.route.stops.find((stop) => stop.type === 'hotel');
        const first = state.route.stops.find((stop) => stop.type === 'shop');
        openAmapNavigation(anchor, first);
      }, 'external'),
    );
  } else {
    state.items.slice(0, 3).forEach((item) => {
      actions.append(
        button(item.shop.name, 'ask-chip', () => openEvidence(item.shop.id, item)),
      );
    });
  }
  if (!actions.childElementCount) return;
  host.append(actions);
}

let routeShown = false;

function routeBarHandlers() {
  return {
    onNavigate: openAmapNavigation,
    onClear: () => {
      routeShown = false;
      clearRoute();
      renderMapRouteBar(null);
    },
  };
}

function showRouteOnMap(route) {
  if (!route) {
    toast('当前条件下还没有可展示的路线。');
    return;
  }
  setTab('explore', false);
  if (!drawRoute(route)) {
    toast('地图还没有准备好，请稍后再试。');
    return;
  }
  routeShown = true;
  renderMapRouteBar(route, routeBarHandlers());
}

// 筛选或定位变化后路线会重算：地图上的站点标记要跟着换，路线没了就一起清掉。
function syncRouteOnMap() {
  if (!routeShown) return;
  if (state.route && drawRoute(state.route)) {
    renderMapRouteBar(state.route, routeBarHandlers());
    return;
  }
  routeShown = false;
  clearRoute();
  renderMapRouteBar(null);
}

// 导航交给高德官方页面；本页只负责把起点、终点与步行方式传过去，并进入「行程中」。
function openAmapNavigation(from, to) {
  const url = amapNavigationUrl(from, to);
  if (!url) {
    toast('起点或终点缺失，无法打开高德导航。');
    return;
  }
  startTrip(state.route);
  window.open(url, '_blank', 'noopener');
  toast('已在高德地图打开导航；回到本页可结束行程并评价。');
}

function startTrip(route) {
  trip.active = true;
  trip.pendingPrompt = true;
  trip.routeId = route?.id || 'route';
  $('tripText').textContent = `行程进行中 · ${route?.title || '今晚的路线'} · 回到本页即可评价`;
  show($('tripBar'), true);
}

function endTrip() {
  if (!trip.active) return;
  trip.active = false;
  trip.pendingPrompt = false;
  show($('tripBar'), false);
  openRating();
}

function paintStars(value) {
  document.querySelectorAll('.rating-star').forEach((star) => {
    const active = Number(star.dataset.value) <= value;
    star.classList.toggle('is-on', active);
    star.setAttribute('aria-checked', String(Number(star.dataset.value) === ratingStars));
  });
}

function setRating(value) {
  ratingStars = value;
  paintStars(value);
  const hint = $('ratingHint');
  if (hint) hint.textContent = ['', '很差，路线不顺', '不太行', '一般', '不错', '很顺，下次还这么走'][value] || '';
}

function buildRatingStars() {
  const host = $('ratingStars');
  if (!host) return;
  host.replaceChildren();
  for (let value = 1; value <= 5; value += 1) {
    const star = node('button', 'rating-star');
    star.type = 'button';
    star.dataset.value = String(value);
    star.setAttribute('role', 'radio');
    star.setAttribute('aria-label', `${value} 星`);
    star.setAttribute('aria-checked', 'false');
    star.append(
      svgEl('svg', { viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', 'stroke-width': 1.4, 'stroke-linejoin': 'round', 'aria-hidden': 'true' }),
    );
    star.firstChild.append(svgEl('path', { d: 'M12 3.4l2.7 5.5 6.1.9-4.4 4.3 1 6-5.4-2.9-5.4 2.9 1-6L3.2 9.8l6.1-.9L12 3.4Z' }));
    star.addEventListener('click', () => setRating(value));
    star.addEventListener('mouseenter', () => paintStars(value));
    star.addEventListener('mouseleave', () => paintStars(ratingStars));
    host.append(star);
  }
}

function openRating() {
  const dialog = $('ratingDialog');
  if (!dialog) return;
  ratingStars = 0;
  buildRatingStars();
  paintStars(0);
  $('ratingComment').value = '';
  $('ratingStatus').textContent = '';
  $('ratingRoute').textContent = state.route?.title ? `刚结束：${state.route.title}` : '行程已结束';
  $('ratingHint').textContent = '点星星打分，1 星最差、5 星最好。';
  if (!dialog.open) dialog.showModal();
}

async function submitRating(event) {
  event.preventDefault();
  if (!ratingStars) {
    $('ratingStatus').textContent = '请先点星星打分。';
    return;
  }
  const submit = $('ratingSubmit');
  submit.disabled = true;
  $('ratingStatus').textContent = '正在提交…';
  try {
    const data = await api('/api/ratings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        route_id: trip.routeId || 'route',
        stars: ratingStars,
        comment: $('ratingComment').value.trim(),
      }),
    });
    $('ratingStatus').textContent = `${data.message || '评价已记录。'}${data.total ? ` 累计 ${data.total} 条评价，平均 ${data.average} 星。` : ''}`;
    toast('评价已提交，感谢反馈');
    setTimeout(() => $('ratingDialog')?.close(), 900);
  } catch (error) {
    $('ratingStatus').textContent = error.message;
  } finally {
    submit.disabled = false;
  }
}

// ---------- 定位：自动定位用浏览器定位，手动定位在地图上落针；两者都会改写步行起点 ----------

function setLocateStatus(text) {
  const el = $('locateStatus');
  if (el) el.textContent = text;
}

function syncLocateButtons() {
  const auto = $('locateAuto');
  const manual = $('locateManual');
  if (auto) auto.setAttribute('aria-pressed', String(Boolean(state.origin && state.origin.source === 'gps')));
  if (manual) manual.setAttribute('aria-pressed', String(isManualLocate()));
}

function applyOrigin(point, source) {
  state.origin = {
    lng: point.lng,
    lat: point.lat,
    name: source === 'gps' ? '我的位置（自动定位）' : '我的位置（手动落针）',
    source,
  };
  setManualLocate(false);
  placeMe(state.origin);
  flyToPoint(state.origin);
  syncLocateButtons();
  setLocateStatus(`已按「${state.origin.name}」计算步行与路线（${point.lng.toFixed(5)}, ${point.lat.toFixed(5)}）。点「重置筛选」可回到入住酒店。`);
  refresh();
}

function syncLocateUI() {
  if (state.origin) placeMe(state.origin);
  else clearMe();
  setManualLocate(false);
  syncLocateButtons();
  setLocateStatus(state.origin
    ? `已按「${state.origin.name}」计算步行与路线（${state.origin.lng.toFixed(5)}, ${state.origin.lat.toFixed(5)}）。`
    : '未定位：按入住酒店计算步行。点「自动定位」用浏览器定位，或点「手动定位」后在地图上落针。');
}

function autoLocate() {
  if (typeof navigator === 'undefined' || !navigator.geolocation) {
    setLocateStatus('当前浏览器不支持定位，请改用手动定位。');
    toast('当前浏览器不支持定位，请改用手动定位。');
    return;
  }
  setLocateStatus('正在获取浏览器定位…');
  navigator.geolocation.getCurrentPosition(
    (position) => {
      const converted = wgs84ToGcj02(position.coords.longitude, position.coords.latitude);
      applyOrigin(converted, 'gps');
    },
    (error) => {
      setLocateStatus(`自动定位失败：${error?.message || '未授权'}。可点「手动定位」后在地图上落针。`);
      toast('自动定位失败，可改用手动定位。');
    },
    { enableHighAccuracy: true, timeout: 8000, maximumAge: 60000 },
  );
}

function toggleManualLocate() {
  const on = !isManualLocate();
  setManualLocate(on);
  syncLocateButtons();
  setLocateStatus(on
    ? '手动定位已开启：在地图上点一下，就把该处设为步行起点。'
    : (state.origin ? `已按「${state.origin.name}」计算步行与路线。` : '未定位：按入住酒店计算步行。'));
}


function applyIntent(fields, tool) {
  const selectValue = (id, value) => {
    if (value && [...$(id).options].some((option) => option.value === value)) $(id).value = value;
  };
  selectValue('hotelFilter', fields.hotel_id);
  if (fields.area_id) selectValue('areaFilter', fields.area_id);
  else $('areaFilter').value = '';
  if (fields.at) $('atFilter').value = localInput(fields.at);
  const budget = Number(fields.budget);
  if (Number.isInteger(budget) && budget >= 1 && budget <= 1000) {
    $('budgetFilter').max = String(Math.max(200, budget));
    $('budgetFilter').value = String(budget);
  }
  const walk = Number(fields.max_walk_minutes);
  if (Number.isInteger(walk) && walk >= 1 && walk <= 60) $('walkFilter').value = String(walk);
  const avoid = Array.isArray(fields.avoid) ? fields.avoid : [];
  document.querySelectorAll('.avoid').forEach((el) => {
    el.checked = avoid.includes(el.value);
  });
  if (fields.category) selectValue('categoryFilter', fields.category);
  else $('categoryFilter').value = '';
  $('queryFilter').value = fields.q || '';
  const duration = Number(fields.duration);
  if (Number.isInteger(duration) && duration >= 20 && duration <= 120) {
    if (![...$('durationFilter').options].some((option) => Number(option.value) === duration)) {
      $('durationFilter').append(new Option(`${duration} 分钟`, String(duration)));
    }
    $('durationFilter').value = String(duration);
  }
  updateRangeLabels();
  syncAvoidChips();
  syncAreaSwitch($('areaFilter').value);
  // 问句回答后统一回到地图探索：推荐与路线站点都直接标在地图上，不再只留一段文字。
  setTab('explore', false);
}

async function submitAsk() {
  const input = $('askInput');
  const text = input.value.trim();
  if (!text) {
    toast('先用一句话说说今晚想吃什么。');
    input.focus();
    return;
  }
  if ([...text].length > 200) {
    toast('描述至多 200 字。');
    return;
  }
  const button = $('askSubmit');
  const answer = $('askAnswer');
  button.disabled = true;
  button.textContent = '正在理解…';
  show(answer, false);
  hideAskSuggestions();
  try {
    const data = await api('/api/ask', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text }),
    });
    renderAskAnswer(data);
    applyIntent(data.intent?.fields || {}, data.intent?.tool || 'recommend');
    await refresh();
    const tool = data.intent?.tool || 'recommend';
    renderAskActions(tool);
    if (tool === 'route') showRouteOnMap(state.route);
  } catch (error) {
    answer.replaceChildren(node('p', 'ask-answer-kicker', '没有听懂'),
      node('p', 'ask-answer-text', error.message));
    show(answer, true);
    toast(error.message);
  } finally {
    button.disabled = false;
    button.textContent = '问一句';
  }
}

function updateFilterSummary() {
  const el = $('filterSummary');
  if (!el || !state.bootstrap) return;
  const area = state.bootstrap.areas.find((item) => item.id === $('areaFilter').value);
  el.textContent = [
    `${time(inputAt())} 出发`,
    area ? area.name : '全部片区',
    `步行 ≤ ${$('walkFilter').value} 分钟`,
    `每人 ¥${$('budgetFilter').value}`,
  ].join(' · ');
}

export async function refresh() {
  clearTimeout(debounceTimer);
  const input = $('atFilter');
  const atValue = input.value;
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?$/.test(atValue) || !input.validity.valid) {
    toast('请先选择有效的日期和时间（北京时间，精确到秒）。');
    setTab('explore', false);
    input.focus();
    return;
  }
  if ([...$('queryFilter').value.trim()].length > 100) {
    toast('搜索词至多 100 字。');
    setTab('explore', false);
    $('queryFilter').focus();
    return;
  }
  const request = ++state.request;
  const p = params();
  syncURL();
  updateFilterSummary();
  updateAreaSummary($('areaFilter').value, state.bootstrap?.areas || [], state.bootstrap?.shops || []);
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
    api(`/api/recommendations?${p}`)
      .then((data) => {
        if (request !== state.request) return;
        state.items = data.items || [];
        state.candidates = data.candidates || [];
        renderResults(data, openEvidence);
        renderMap(openEvidence);
      })
      .catch((error) => {
        if (request !== state.request) return;
        state.items = [];
        state.candidates = [];
        $('resultCount').textContent = '—';
        panelMessage($('resultsList'), '推荐加载失败', error.message, refresh);
        renderMap(openEvidence);
      }),
    api(`/api/hotels/${encodeURIComponent(p.get('hotel_id'))}?${hotelQuery}`)
      .then((data) => {
        if (request === state.request) renderHotel(data, openEvidence);
      })
      .catch((error) => {
        if (request === state.request) panelMessage($('hotelCards'), '酒店卡加载失败', error.message, refresh);
      }),
    api(`/api/routes?${routeQuery}`)
      .then((data) => {
        if (request === state.request) {
          renderRoute(data, openEvidence, { onNavigate: openAmapNavigation, onShowOnMap: showRouteOnMap });
          syncRouteOnMap();
        }
      })
      .catch((error) => {
        if (request === state.request) {
          state.route = null;
          panelMessage($('routeContent'), '路线加载失败', error.message, refresh);
          syncRouteOnMap();
        }
      }),
  ]);
  if (request === state.request) {
    $('applyFilters').disabled = false;
    $('applyFilters').textContent = '找今晚的答案';
  }
}

export async function init() {
  show($('loading'), true);
  show($('errorState'), false);
  show($('appContent'), false);
  try {
    state.bootstrap = await api('/api/bootstrap');
    const data = state.bootstrap;
    if (!Array.isArray(data.areas) || !Array.isArray(data.hotels) || !Array.isArray(data.shops)) {
      throw new Error('启动数据结构不完整。');
    }
    $('areaFilter').replaceChildren(new Option('全部片区', ''));
    data.areas.forEach((a) => $('areaFilter').append(new Option(a.name, a.id)));
    initAreaSwitch(data.areas, data.shops, (id) => {
      syncAreaSwitch(id);
      if (id) {
        const hotel = data.hotels.find((h) => h.area_id === id);
        if (hotel) $('hotelFilter').value = hotel.id;
      }
      refresh();
    });
    $('statAreas').textContent = String(data.areas.length);
    $('statShops').textContent = String(data.shops.length);
    $('hotelFilter').replaceChildren(...data.hotels.map((h) => new Option(h.name, h.id)));
    $('categoryFilter').replaceChildren(new Option('不限类别', ''), ...(data.categories || []).map((c) => new Option(c, c)));
    $('correctionShop').replaceChildren(...data.shops.map((s) => new Option(s.name, s.id)));
    $('demoAt').textContent = `基准时刻 ${time(data.demo_at, true)} · UTC+8`;
    $('globalNotice').textContent = `${data.disclaimer || '全部商户、酒店与证据均为公开采集快照，不代表实时营业状态。'} 路程为估算，非导航；营业信息不是实时状态。忌口为申报信息，不保证无交叉污染。`;
    show($('globalNotice'), true);
    restoreFilters();
    applyBookedHotelSelection();
    syncAvoidChips();
    syncAreaSwitch($('areaFilter').value);
    updateAreaSummary($('areaFilter').value, data.areas, data.shops);
    setTab(state.tab, false);
    show($('loading'), false);
    show($('appContent'), true);
    // 滚轮要等容器可见后才能滚动定位，否则 display:none 会吞掉 scrollTop。
    initWheels();
    await loadHotelContent();
    await refresh();
    syncLocateUI();
  } catch (error) {
    show($('loading'), false);
    $('errorMessage').textContent = error.message;
    show($('errorState'), true);
  }
}

export function resetFilters() {
  $('areaFilter').value = '';
  $('hotelFilter').selectedIndex = 0;
  $('atFilter').value = '';
  restoreFilters();
  syncAvoidChips();
  applyBookedHotelSelection(true);
  syncAreaSwitch($('areaFilter').value);
  syncLocateUI();
  setTab(state.tab, false);
  refresh();
}

const tabs = [...document.querySelectorAll('.tab')];
tabs.forEach((el, index) => {
  el.addEventListener('click', () => setTab(el.dataset.tab));
  el.addEventListener('keydown', (event) => {
    const keyMap = { ArrowRight: 1, ArrowLeft: -1, Home: -index, End: tabs.length - 1 - index };
    if (!(event.key in keyMap)) return;
    event.preventDefault();
    const next = tabs[(index + keyMap[event.key] + tabs.length) % tabs.length];
    setTab(next.dataset.tab);
    next.focus();
  });
});

document.querySelectorAll('[data-close-dialog]').forEach((el) => el.addEventListener('click', () => el.closest('dialog').close()));
document.querySelectorAll('dialog').forEach((el) =>
  el.addEventListener('click', (event) => {
    if (event.target !== el) return;
    const rect = el.getBoundingClientRect();
    if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) {
      el.close();
    }
  }),
);

$('applyFilters').addEventListener('click', refresh);
$('resetFilters').addEventListener('click', () => {
  const defaults = state.bootstrap?.defaults || {};
  const defaultNumber = (key, fallback) => {
    const value = Number(defaults[key]);
    return Number.isInteger(value) ? value : fallback;
  };
  $('areaFilter').value = '';
  $('hotelFilter').selectedIndex = 0;
  $('categoryFilter').value = '';
  $('queryFilter').value = '';
  $('budgetFilter').max = '200';
  $('budgetFilter').value = String(defaultNumber('budget', 40));
  $('walkFilter').value = String(defaultNumber('max_walk_minutes', 15));
  document.querySelectorAll('.avoid').forEach((el) => {
    el.checked = false;
  });
  $('durationFilter').value = String(defaultNumber('duration', 60));
  syncAreaSwitch('');
  if (state.bootstrap?.demo_at) {
    const d = new Date(state.bootstrap.demo_at);
    const parts = new Intl.DateTimeFormat('sv-SE', {
      timeZone: 'Asia/Shanghai',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hourCycle: 'h23',
    }).format(d);
    $('atFilter').value = parts.replace(' ', 'T');
  }
  updateRangeLabels();
  syncAvoidChips();
  // 重置筛选同时取消定位起点，回到「按入住酒店计算」。
  state.origin = null;
  syncLocateUI();
  refresh();
});
$('retryBtn').addEventListener('click', init);
$('hotelRefresh').addEventListener('click', refresh);
$('feedbackBtn').addEventListener('click', () => {
  if (state.bootstrap) openCorrection();
  else toast('请先连接本地服务并加载商户数据。');
});
$('dataCardBtn').addEventListener('click', () => {
  if (state.bootstrap) openDataCard();
  else toast('请先连接本地服务并加载商户数据。');
});
$('correctionForm').addEventListener('submit', submitCorrection);
['budgetFilter', 'walkFilter'].forEach((id) => $(id).addEventListener('input', updateRangeLabels));
['areaFilter', 'hotelFilter', 'atFilter', 'categoryFilter', 'budgetFilter', 'walkFilter', 'durationFilter'].forEach((id) =>
  $(id).addEventListener('change', () => {
    clearTimeout(debounceTimer);
    debounceTimer = setTimeout(refresh, 180);
  }),
);
document.querySelectorAll('.avoid').forEach((el) =>
  el.addEventListener('change', () => {
    syncAvoidChips();
    clearTimeout(debounceTimer);
    debounceTimer = setTimeout(refresh, 180);
  }),
);
$('rescueEarlier').addEventListener('click', (event) => {
  const at = event.currentTarget.dataset.at;
  if (!at) return;
  $('atFilter').value = at;
  refresh();
});
$('queryFilter').addEventListener('keydown', (event) => {
  if (event.key === 'Enter') refresh();
});
$('loosenFilters').addEventListener('click', () => {
  $('budgetFilter').value = '100';
  $('walkFilter').value = '30';
  $('categoryFilter').value = '';
  $('queryFilter').value = '';
  $('areaFilter').value = '';
  syncAreaSwitch('');
  updateRangeLabels();
  refresh();
});
$('mapReset').addEventListener('click', resetMapView);
$('locateAuto').addEventListener('click', autoLocate);
$('locateManual').addEventListener('click', toggleManualLocate);
$('tripEnd').addEventListener('click', endTrip);
$('ratingForm').addEventListener('submit', submitRating);
onMapClick((point) => {
  if (!isManualLocate()) return;
  applyOrigin(point, 'manual');
});
// 从高德返回本页时，行程视为结束并弹出评价。
document.addEventListener?.('visibilitychange', () => {
  if (document.visibilityState === 'visible' && trip.active && trip.pendingPrompt) endTrip();
});
window.addEventListener('popstate', () => {
  if (state.bootstrap) {
    restoreFilters();
    syncAvoidChips();
    syncAreaSwitch($('areaFilter').value);
    setTab(state.tab, false);
    refresh();
  }
});

initAsk();
initWelcome();
init();
