'use strict';

import { $, button, inputAt, labels, loadingPanel, localInput, money, node, panelMessage, show, sortLabels, svgEl, time, toast } from './js/dom.js';
import { api, areaName, params, restoreFilters, state, syncURL, updateRangeLabels } from './js/api.js';
import { initWheels } from './js/wheel.js';
import { initWelcome } from './js/welcome.js';
import {
  amapNavigationUrl,
  renderMap,
  renderNavBar,
  renderResults,
  renderShopDetail,
  selectShop,
} from './js/render.js';
import {
  clearMe,
  clearNavigation,
  drawNavigation,
  flyToPoint,
  framePoints,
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
import {
  appendBotMessage,
  appendUserMessage,
  initNav,
  removeMessage,
  resetChat,
  scrollChat,
  switchView,
  typingNode,
  updateMessage,
} from './js/chat.js';
import { openCorrection, openEvidence, renderDataView, submitCorrection } from './js/dialogs.js';

let debounceTimer;
let ratingStars = 0;
const trip = { active: false, routeId: '', pendingPrompt: false };
// 多轮追问的上下文：上一轮生效的槽位 + 前 5 家 id；点「重置筛选」时清空。
let askContext = null;
let askAbort = null;
let previewTimer;
let previewAbort = null;

// 忌口是「隐藏 checkbox + 可见小按钮」，程序改值后要同步按钮的按下态。
function syncAvoidChips() {
  document.querySelectorAll('.chip input').forEach((input) => {
    input.closest('.chip')?.classList.toggle('is-on', input.checked);
  });
}

const ASK_SUGGESTIONS = [
  '22:30 住清名桥，人均80，步行15分钟内，不吃海鲜',
  '凌晨1点吃夜宵，预算80，不吃海鲜',
  '22:30 南长街附近还有火锅吗？',
  '步行15分钟能找到人均80以内的宵夜吗？',
  '崇安寺附近人均60以内有什么？',
  '给我推荐几个餐馆',
  '附近最近的',
];

// 对话视图里的示例问句：短标签 + 完整问句，点一下就问，问句与 ASK_SUGGESTIONS 同源。
const ASK_CHIPS = [
  { label: '住清名桥 · 22:30', text: ASK_SUGGESTIONS[0] },
  { label: '凌晨 1 点吃夜宵', text: ASK_SUGGESTIONS[1] },
  { label: '南长街还有火锅吗', text: ASK_SUGGESTIONS[2] },
  { label: '人均 80 以内', text: ASK_SUGGESTIONS[3] },
];

// 假设来源的用户可见措辞：必须与后端 `app/assistant.py` 的 `ASSUMED_NOTES` 保持同一套话。
// 关键约束：只有 `context` 是「沿用」，其余都是「这句没提」——不能写成「已按这句话重置」。
const ASSUMED_NOTES = {
  context: '沿用上一句的筛选',
  snapshot: '这句没提时间，按演示快照',
  origin: '这句没提，按定位推断',
  auto_expanded: '默认范围内没有可去的店，系统自动放宽',
  default: '这句没提，按系统默认',
};

const ASSUMED_CHIPS = {
  context: '沿用上一句',
  snapshot: '演示快照',
  origin: '按定位推断',
  auto_expanded: '系统放宽',
  default: '系统默认',
};

// 按钮里的图标是独立的 SVG 节点：只改 .btn-label，否则第一次点击后图标会被整段替换掉。
function setButtonLabel(el, text) {
  if (!el) return;
  const label = el.querySelector?.('.btn-label');
  if (label) label.textContent = text;
  else el.textContent = text;
}

function showAskSuggestions() {
  show($('askSuggestions'), true);
  $('askInput').setAttribute('aria-expanded', 'true');
}

function hideAskSuggestions() {
  show($('askSuggestions'), false);
  $('askInput').setAttribute('aria-expanded', 'false');
}

// 意图预览只跑规则层（纯函数、无网络）：让用户在看答案前就知道这句话被理解成了什么。
function renderAskPreview(data) {
  const host = $('askPreview');
  if (!host) return;
  const fields = data.fields || {};
  const chips = [];
  if (fields.at) chips.push(`${time(fields.at)} 出发`);
  if (fields.area_id) chips.push(areaName(fields.area_id));
  if (fields.budget) chips.push(`人均 ¥${fields.budget}`);
  if (fields.max_walk_minutes) chips.push(`步行 ${fields.max_walk_minutes} 分钟`);
  (fields.avoid || []).forEach((item) => chips.push(`避开${labels[item] || item}`));
  if (fields.category) chips.push(fields.category);
  if (fields.q) chips.push(fields.q);
  const understood = data.covered > 0;
  host.replaceChildren(
    node('p', 'ask-preview-label', understood ? '识别到' : '这句暂时没听懂，提交后会走语义召回'),
    node('p', 'ask-preview-chips', understood ? (chips.join(' · ') || '暂无可展示的筛选项') : '规则层没有识别到筛选项'),
  );
  show(host, true);
}

function scheduleAskPreview() {
  const host = $('askPreview');
  const input = $('askInput');
  if (!host || !input) return;
  clearTimeout(previewTimer);
  const text = input.value.trim();
  if (!text) {
    show(host, false);
    return;
  }
  previewTimer = setTimeout(async () => {
    previewAbort?.abort();
    const controller = typeof AbortController === 'function' ? new AbortController() : null;
    previewAbort = controller;
    try {
      const body = { text };
      if (askContext) body.context = askContext;
      renderAskPreview(await api('/api/ask/preview', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
        signal: controller?.signal,
      }));
    } catch (error) {
      if (error?.name !== 'AbortError') show(host, false);
    }
  }, 300);
}

function initAsk() {
  const input = $('askInput');
  const list = $('askSuggestions');
  if (!input || !list) return;
  list.replaceChildren(node('p', 'ask-suggestions-label', '猜你想问'));
  const options = ASK_SUGGESTIONS.map((text, index) => {
    const item = node('button', 'ask-suggestion', text);
    item.type = 'button';
    item.id = `askSuggestion${index}`;
    item.setAttribute('role', 'option');
    item.setAttribute('aria-selected', 'false');
    item.addEventListener('click', () => {
      input.value = text;
      hideAskSuggestions();
      submitAsk();
    });
    list.append(item);
    return item;
  });
  // 对话视图里的示例问句常驻在输入框上方：不用先聚焦再从下拉里挑。
  const chips = $('askChips');
  if (chips) {
    chips.replaceChildren(node('span', 'ask-chips-label', '试试这句'));
    ASK_CHIPS.forEach(({ label, text }) => {
      const chip = node('button', 'ask-suggestion', label);
      chip.type = 'button';
      chip.title = text;
      chip.addEventListener('click', () => {
        input.value = text;
        submitAsk();
      });
      chips.append(chip);
    });
  }
  let active = -1;
  const setActive = (index) => {
    active = index;
    options.forEach((item, position) => item.setAttribute('aria-selected', String(position === index)));
    if (index >= 0) input.setAttribute('aria-activedescendant', options[index].id);
    else input.removeAttribute?.('aria-activedescendant');
  };
  const open = () => {
    showAskSuggestions();
    setActive(-1);
  };
  input.addEventListener('focus', open);
  input.addEventListener('click', open);
  input.addEventListener('input', scheduleAskPreview);
  input.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      hideAskSuggestions();
      setActive(-1);
      return;
    }
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      showAskSuggestions();
      const step = event.key === 'ArrowDown' ? 1 : -1;
      const next = active < 0
        ? (step > 0 ? 0 : options.length - 1)
        : (active + step + options.length) % options.length;
      setActive(next);
      return;
    }
    if (event.key === 'Enter' && active >= 0) {
      event.preventDefault();
      options[active].click();
    }
  });
  // 面板过去只在 focus/click/Esc 时开关：点到别处或失焦后会一直挂在输入框下面。
  document.addEventListener?.('click', (event) => {
    if (event.target !== input && !list.contains?.(event.target)) hideAskSuggestions();
  });
  if (typeof setTimeout === 'function') {
    input.addEventListener('blur', () => setTimeout(hideAskSuggestions, 150));
  }
  $('askForm').addEventListener('submit', (event) => {
    event.preventDefault();
    submitAsk();
  });
}

// 答案不再写进一块固定区域，而是作为一条气泡落进对话记录：原样保留口径、降级与假设说明。
function askAnswerNodes(data) {
  const query = data.query || {};
  const method = data.intent?.method === 'llm'
    ? '模型解析意图 · 结果仍由规则引擎生成'
    : (data.llm?.enabled ? '规则解析 · 本次未调用模型' : '规则解析 · 未配置模型');
  const chips = [];
  if ((query.avoid || []).length) chips.push(`避开${query.avoid.map((item) => labels[item] || item).join('、')}`);
  if (query.category) chips.push(query.category);
  if (query.q) chips.push(query.q);
  if (query.sort && query.sort !== 'score') chips.push(`按${sortLabels[query.sort] || query.sort}排序`);
  if (data.intent?.tool === 'route') chips.push('夜间路线');
  const origin = data.origin;
  if (origin?.status === 'ok') chips.push(`起点：${origin.name}`);
  if (origin?.status === 'out_of_range') chips.push(`起点：${origin.name}`);
  const children = [
    node('p', 'ask-answer-kicker', method + (chips.length ? ` · ${chips.join(' · ')}` : '')),
    node('p', 'ask-answer-text', data.answer || '已按这句话更新筛选。'),
  ];
  // 降级必须说出口：品类不在库内（走语义召回）与一个槽位都没识别到是两种不同的问题。
  if (data.degraded_reason === 'unresolved_category') {
    children.push(node('p', 'ask-answer-degraded', '这句提到的品类不在库内：结果来自语义召回，可能不完整。'));
  } else if (data.degraded_reason === 'no_slot_recognized') {
    children.push(node('p', 'ask-answer-degraded', '这句没有识别到筛选条件：已按默认演示条件作答。'));
  }
  // 系统假设与降级说明必须可见：不能让默认值看起来像用户自己给的条件。
  (data.intent?.notes || []).slice(0, 3).forEach((note) => {
    children.push(node('p', 'ask-answer-cite', note));
  });
  const retrieval = data.retrieval;
  if (retrieval && retrieval.chunks) {
    const refs = (retrieval.citations || [])
      .map((citation) => `[${citation.evidence_id || citation.chunk_id}]`)
      .slice(0, 3);
    children.push(node('p', 'ask-answer-cite',
      `语义召回 ${retrieval.chunks} 条${refs.length ? ` · 引用 ${refs.join('、')}` : ''}（仅标注，不改变硬约束与排序）`));
  }
  // 假设项必须说清来源：沿用上一句 / 这句没提（按默认、定位或演示快照）/ 系统自动放宽，
  // 并给出可点 chip 定位到对应控件。措辞与后端 `ASSUMED_NOTES` 同源，改动两边一起改。
  const assumed = data.intent?.assumed || {};
  const assumedList = assumedControls(assumed);
  if (assumedList.length) {
    const groups = new Map();
    assumedList.forEach((entry) => {
      const source = ASSUMED_NOTES[assumed[entry.key]] ? assumed[entry.key] : 'default';
      if (!groups.has(source)) groups.set(source, []);
      groups.get(source).push(entry);
    });
    groups.forEach((entries, source) => {
      children.push(node('p', 'ask-answer-cite',
        `${ASSUMED_NOTES[source]}：${entries.map(({ label }) => label).join('、')}`));
    });
    const assumedChips = node('div', 'ask-answer-actions');
    assumedList.forEach(({ key, label, focus }) => {
      const source = ASSUMED_NOTES[assumed[key]] ? assumed[key] : 'default';
      // 控件在「今晚找店」视图：先切过去，再把对应的筛选项滚到眼前。
      const chip = button(`${label}（${ASSUMED_CHIPS[source]}）`, 'ask-chip',
        () => {
          switchView('explore');
          focusControl(focus);
        });
      chip.dataset.assumed = String(assumed[key]);
      assumedChips.append(chip);
    });
    children.push(assumedChips);
  }
  return children;
}

// 问句回答不只是一段文字：把可点的结果挂上去，让「问了」之后能直接用。
function renderAskActions(tool, bubble) {
  if (!bubble) return;
  const actions = node('div', 'ask-answer-actions');
  (state.candidates || []).slice(0, 3).forEach((item) => {
    actions.append(button(item.shop.name, 'ask-chip', () => {
      switchView('explore');
      planNavigation(item);
    }));
  });
  if (tool === 'route' && state.askRoute) {
    actions.append(button('在地图上标出整条路线', 'ask-chip', () => {
      switchView('explore');
      showRouteAsNavigation(state.askRoute);
    }));
  }
  // 答案留在对话里，列表与地图在「今晚找店」视图：必须给一个明确的出口，否则问完看不到店。
  const count = (state.items || []).length;
  actions.append(button(count ? `在地图上看这 ${count} 家` : '回到今晚找店', 'ask-chip', () => switchView('explore')));
  bubble.append(actions);
  scrollChat();
}

// 开场白先把边界说清楚：这是本地规则问答，不是大模型，也不假装知道实时营业。
function chatGreeting() {
  return [
    node('p', 'ask-answer-kicker', '小锡 · 本地规则问答'),
    node('p', 'ask-answer-text', '先说清楚：我只按本机候选池与证据回答，不联网，也不假装知道实时营业。没核验的字段会直接标「待核验」。'),
    node('p', 'ask-answer-cite', '可以直接说「22:30 住清名桥，人均 80，步行 15 分钟内，不吃海鲜」，或点下面的示例问句。'),
  ];
}

function renderChatBoot(data) {
  const levels = data.levels || {};
  const note = $('chatLevelNote');
  if (note) {
    note.textContent = `当前 A 级（字段完整且有有效证据）${levels.A ?? 0} 家；B 级 ${levels.B ?? 0} 家只在地图上标注，不进推荐与路线。`;
  }
  resetChat();
  appendBotMessage(chatGreeting());
}

// ---------- 导航：点卡片即从当前位置规划到店；吃完可一键回酒店 ----------

function currentHotel() {
  return state.bootstrap?.hotels.find((h) => h.id === $('hotelFilter').value) || null;
}

// 步行起点：已定位用「我的位置」，否则回落到入住酒店。
function currentOrigin() {
  if (state.origin) return { lng: state.origin.lng, lat: state.origin.lat, name: state.origin.name };
  const hotel = currentHotel();
  return hotel ? { lng: hotel.lng, lat: hotel.lat, name: hotel.name } : null;
}

function clearNavigationState() {
  clearNavigation();
  renderNavBar(null);
}

function planNavigation(item) {
  const origin = currentOrigin();
  const hotel = currentHotel();
  if (!item || !origin) return;
  const shop = item.shop;
  const to = { lng: shop.lng, lat: shop.lat, name: shop.name };
  drawNavigation([{ from: origin, to, kind: 'go' }]);
  framePoints([origin, to]);
  renderNavBar({
    title: `${origin.name} → ${shop.name}`,
    detail: `估算步行 ${item.walk_minutes} 分钟 · 约 ${item.estimated_walk_m} 米（非导航）`,
    actions: [
      { label: '去高德导航', primary: true, icon: 'external', run: () => openAmapNavigation(origin, to) },
      { label: '吃完回酒店', icon: 'bed', run: () => navigateBack(item) },
    ],
  }, { onClear: clearNavigationState });
  renderShopDetail(item, {
    originName: origin.name,
    hotelName: hotel?.name,
    onGo: () => openAmapNavigation(origin, to),
    onBack: () => navigateBack(item),
    onEvidence: openEvidence,
  });
}

function navigateBack(item) {
  const hotel = currentHotel();
  if (!item || !hotel) {
    toast('没有可返回的入住酒店。');
    return;
  }
  const from = { lng: item.shop.lng, lat: item.shop.lat, name: item.shop.name };
  const to = { lng: hotel.lng, lat: hotel.lat, name: hotel.name };
  drawNavigation([{ from, to, kind: 'back' }]);
  framePoints([from, to]);
  const back = item.return_to_hotel;
  renderNavBar({
    title: `${from.name} → ${to.name}`,
    detail: back
      ? `吃完回酒店 · 估算步行 ${back.walk_minutes} 分钟 · 约 ${back.estimated_walk_m} 米（非导航）`
      : '吃完回酒店',
    actions: [{ label: '去高德导航', primary: true, icon: 'external', run: () => openAmapNavigation(from, to) }],
  }, { onClear: clearNavigationState });
  toast(`已规划回酒店路线：${from.name} → ${to.name}`);
}

// 问句给出的两店路线也直接画在这张地图上，不再另开页面。
function showRouteAsNavigation(route) {
  const stops = route?.stops || [];
  if (stops.length < 2) {
    toast('当前条件下还没有可展示的路线。');
    return;
  }
  const legs = [];
  for (let index = 0; index < stops.length - 1; index += 1) {
    legs.push({
      from: stops[index],
      to: stops[index + 1],
      kind: stops[index + 1].type === 'hotel' ? 'back' : 'go',
    });
  }
  drawNavigation(legs);
  framePoints(stops);
  const first = stops.find((stop) => stop.type === 'shop');
  renderNavBar({
    title: route.title || '今晚的路线',
    detail: `${route.total_minutes} 分钟 · ${route.total_estimated_walk_m} 米 · 人均 ${money(route.estimated_cost)}（估算，非导航）`,
    actions: first
      ? [{ label: '去高德导航（第一站）', primary: true, icon: 'external', run: () => openAmapNavigation(stops[0], first) }]
      : [],
  }, { onClear: clearNavigationState });
}

// 导航交给高德官方页面；本页只负责把起点、终点与步行方式传过去，并进入「行程中」。
function openAmapNavigation(from, to) {
  const url = amapNavigationUrl(from, to);
  if (!url) {
    toast('起点或终点缺失，无法打开高德导航。');
    return;
  }
  startTrip(`${from.name} → ${to.name}`);
  window.open(url, '_blank', 'noopener');
  toast('已在高德地图打开导航；回到本页可结束行程并评价。');
}

function startTrip(title) {
  trip.active = true;
  trip.pendingPrompt = true;
  trip.routeId = `nav-${Date.now()}`;
  $('tripText').textContent = `行程进行中 · ${title} · 回到本页即可评价`;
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
  $('ratingRoute').textContent = '刚结束一段导航行程';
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

function applyOrigin(point, source, { refreshNow = true } = {}) {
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
  if (refreshNow) refresh();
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
  locateOrigin().then((ok) => {
    if (!ok) toast('自动定位失败，可改用手动定位。');
  });
}

// 定位包成 Promise：开放式问句要先拿到位置再问，失败也不能卡住流程。
function locateOrigin() {
  return new Promise((resolve) => {
    if (typeof navigator === 'undefined' || !navigator.geolocation) {
      setLocateStatus('当前浏览器不支持定位，请改用手动定位。');
      resolve(false);
      return;
    }
    setLocateStatus('正在获取浏览器定位…');
    navigator.geolocation.getCurrentPosition(
      (position) => {
        const converted = wgs84ToGcj02(position.coords.longitude, position.coords.latitude);
        applyOrigin(converted, 'gps', { refreshNow: false });
        resolve(true);
      },
      (error) => {
        setLocateStatus(`自动定位失败：${error?.message || '未授权'}。已按覆盖区计算；可点「手动定位」后在地图上落针。`);
        resolve(false);
      },
      { enableHighAccuracy: true, timeout: 8000, maximumAge: 60000 },
    );
  });
}

// 无锚点、无参数的开放式问句（如「给我推荐几个餐馆」）才需要自动定位；
// 说了酒店/片区或给了时间预算步行，就不必打扰用户去授权。
const ANCHOR_HINT = /住|酒店|民宿|清名桥|南长街|崇安寺|南禅寺|片区/;
const PARAM_HINT = /\d|人均|预算|步行|走路|分钟|点|元|块/;

function needsAutoLocate(text) {
  return !state.origin && !ANCHOR_HINT.test(text) && !PARAM_HINT.test(text);
}

function toggleManualLocate() {
  const on = !isManualLocate();
  setManualLocate(on);
  syncLocateButtons();
  setLocateStatus(on
    ? '手动定位已开启：在地图上点一下，就把该处设为步行起点。'
    : (state.origin ? `已按「${state.origin.name}」计算步行与路线。` : '未定位：按入住酒店计算步行。'));
}

function applyIntent(fields) {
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
  updateRangeLabels();
  syncAvoidChips();
  syncAreaSwitch($('areaFilter').value);
}

// 问句会全量写回控件（否则答案按假设值生成、列表按控件值渲染，又会出现两个家数），
// 但没被用户说出口的槽位必须打上「系统假设」标记，不能看起来像用户自己改的。
const ASSUMED_CONTROLS = [
  { key: 'hotel_id', label: '入住酒店', host: 'hotelFilter', focus: 'hotelFilter' },
  { key: 'area_id', label: '片区', host: 'areaFilter', focus: 'areaSwitch', container: 'areaBar' },
  { key: 'at', label: '出发时间', host: 'atFilter', focus: 'atFilter' },
  { key: 'budget', label: '预算', host: 'budgetFilter', focus: 'budgetWheel' },
  { key: 'max_walk_minutes', label: '步行', host: 'walkFilter', focus: 'walkWheel' },
  { key: 'avoid', label: '忌口', host: 'avoidGroup', focus: 'avoidGroup' },
  { key: 'category', label: '类别', host: 'categoryFilter', focus: 'categoryWheel' },
  { key: 'q', label: '搜索词', host: 'queryFilter', focus: 'queryFilter' },
];

function assumedControls(assumed) {
  return ASSUMED_CONTROLS.filter(({ key }) => assumed[key] && assumed[key] !== 'user');
}

function focusControl(id) {
  const el = $(id);
  if (!el) return;
  el.scrollIntoView?.({ behavior: 'smooth', block: 'center' });
  el.focus?.({ preventScroll: true });
}

function markAssumed(assumed) {
  ASSUMED_CONTROLS.forEach(({ key, host, container: containerId }) => {
    const control = $(host);
    if (!control) return;
    const container = (containerId && $(containerId)) || control.closest?.('.field, .avoid-group, .search') || null;
    const source = assumed[key];
    const on = Boolean(source) && source !== 'user';
    if (on) control.setAttribute('data-assumed', String(source));
    else control.removeAttribute?.('data-assumed');
    container?.querySelector?.('.assumed-badge')?.remove?.();
    if (on && container) {
      container.append(node('span', 'chip is-on assumed-badge',
        source === 'context' ? '沿用上一句' : '系统假设'));
    }
  });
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
  const submit = $('askSubmit');
  submit.disabled = true;
  setButtonLabel(submit, '正在理解…');
  hideAskSuggestions();
  show($('askPreview'), false);
  // 上一次问句还没回来就又问一次：直接掐掉旧请求，避免旧答案覆盖新答案。
  askAbort?.abort();
  const controller = typeof AbortController === 'function' ? new AbortController() : null;
  askAbort = controller;
  // 这一问一答先落进对话记录：问句气泡立即可见，答案气泡先占位，回来后原地替换。
  const asked = appendUserMessage(text);
  const pending = appendBotMessage([typingNode()]);
  input.value = '';
  try {
    // 开放式问句先自动定位：没有位置就只能落到任意一家酒店，结果会误导人。
    if (needsAutoLocate(text)) {
      setButtonLabel(submit, '正在定位…');
      await locateOrigin();
      setButtonLabel(submit, '正在理解…');
    }
    const body = { text };
    if (state.origin) {
      body.origin = {
        lng: state.origin.lng,
        lat: state.origin.lat,
        name: state.origin.name || '我的位置',
        source: state.origin.source || 'gps',
      };
    }
    // 多轮追问：只回传上一轮的槽位与前 5 家 id，不回传整个 result。
    if (askContext) body.context = askContext;
    const data = await api('/api/ask', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal: controller?.signal,
    });
    const bubble = updateMessage(pending, askAnswerNodes(data));
    applyIntent(data.intent?.fields || {});
    markAssumed(data.intent?.assumed || {});
    state.sort = data.intent?.fields?.sort && data.intent.fields.sort !== 'score' ? data.intent.fields.sort : '';
    state.askRoute = data.intent?.tool === 'route' ? data.result?.route || null : null;
    // 语义召回只做标注：把命中的店 id 记下来，列表重新取回来时照样能标。
    state.semantic = { key: params().toString(), ids: new Set(data.retrieval?.shop_ids || []) };
    askContext = {
      fields: data.intent?.fields || {},
      top_ids: (data.result?.items || []).slice(0, 5).map((item) => item.shop.id),
    };
    await refresh();
    const tool = data.intent?.tool || 'recommend';
    renderAskActions(tool, bubble);
    if (state.askRoute) showRouteAsNavigation(state.askRoute);
  } catch (error) {
    // 被新问句掐掉的旧问答不留痕：整对气泡一起撤回，避免对话记录里出现答非所问。
    if (error?.name === 'AbortError') {
      removeMessage(asked);
      removeMessage(pending);
      return;
    }
    updateMessage(pending, [
      node('p', 'ask-answer-kicker', '没有听懂'),
      node('p', 'ask-answer-text', error.message),
    ]);
    toast(error.message);
  } finally {
    // 只有当前这一问才能恢复按钮：被掐掉的旧请求不能把新请求的「正在理解」状态提前清掉。
    if (askAbort === controller) {
      askAbort = null;
      submit.disabled = false;
      setButtonLabel(submit, '问一句');
    }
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
  renderChatFilterChips(area);
}

// 对话视图不是一块白板：把当前生效的筛选原样列在侧栏，问句改了什么、没改什么一眼可见，
// 结构性条件仍然在「今晚找店」里可交付、可复算。
function renderChatFilterChips(area) {
  const host = $('chatFilterChips');
  if (!host) return;
  const hotel = currentHotel();
  const avoid = [...document.querySelectorAll('.avoid:checked')].map((el) => labels[el.value] || el.value);
  const items = [
    hotel ? `住 ${hotel.name}` : null,
    `${time(inputAt())} 出发`,
    area ? area.name : '全部片区',
    `人均 ¥${$('budgetFilter').value}`,
    `步行 ≤ ${$('walkFilter').value} 分钟`,
    $('categoryFilter').value || null,
    avoid.length ? `避开${avoid.join('、')}` : null,
    $('queryFilter').value.trim() || null,
    state.origin ? `起点：${state.origin.name}` : null,
  ].filter(Boolean);
  host.replaceChildren(...items.map((text) => node('span', 'tag', text)));
}

function onPickShop(id, scroll = false) {
  selectShop(id, scroll);
  const item = (state.candidates || []).find((entry) => entry.shop.id === id);
  if (item) planNavigation(item);
}

// 列表刷新完成前，排序标签必须先跟上本次请求的参数：否则问句返回后会出现
// 「答案按距离排、列表上方还写着综合分排序」的短暂不一致。「已排除 N 家」要等响应才知道，先不写。
function syncQuerySummarySort(p) {
  const sortLabel = sortLabels[p.get('sort')] || sortLabels.score;
  $('querySummary').textContent = `${time(p.get('at'))} 出发 · 按${sortLabel}排序`;
}

export async function refresh() {
  clearTimeout(debounceTimer);
  const input = $('atFilter');
  const atValue = input.value;
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?$/.test(atValue) || !input.validity.valid) {
    toast('请先选择有效的日期和时间（北京时间，精确到秒）。');
    input.focus();
    return;
  }
  if ([...$('queryFilter').value.trim()].length > 100) {
    toast('搜索词至多 100 字。');
    $('queryFilter').focus();
    return;
  }
  const request = ++state.request;
  const p = params();
  syncQuerySummarySort(p);
  syncURL();
  updateFilterSummary();
  updateAreaSummary($('areaFilter').value, state.bootstrap?.areas || [], state.bootstrap?.shops || []);
  $('resultCount').textContent = '…';
  $('resultsList').setAttribute('aria-busy', 'true');
  loadingPanel($('resultsList'));
  show($('emptyResults'), false);
  // 条件变了，上一轮的「不可去」与「最接近的一家」不再成立：响应回来前先收起来，
  // 否则问句已经换了条件，页面上还挂着上一轮的解释。
  show($('unavailableBlock'), false);
  show($('nearMissBlock'), false);
  // 条件变了，之前的到店路线与店铺介绍不再成立，先收起来。
  clearNavigationState();
  renderShopDetail(null);
  $('applyFilters').disabled = true;
  setButtonLabel($('applyFilters'), '正在寻找…');
  p.set('limit', '50');
  try {
    const data = await api(`/api/recommendations?${p}`);
    if (request !== state.request) return;
    state.items = data.items || [];
    state.candidates = data.candidates || [];
    renderResults(data, { onEvidence: openEvidence, onNavigate: planNavigation });
    renderMap(openEvidence, onPickShop);
  } catch (error) {
    if (request !== state.request) return;
    state.items = [];
    state.candidates = [];
    $('resultCount').textContent = '—';
    panelMessage($('resultsList'), '推荐加载失败', error.message, refresh);
    renderMap(openEvidence, onPickShop);
  } finally {
    if (request === state.request) {
      $('resultsList').setAttribute('aria-busy', 'false');
      $('applyFilters').disabled = false;
      setButtonLabel($('applyFilters'), '找今晚的答案');
    }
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
    renderChatBoot(data);
    restoreFilters();
    syncAvoidChips();
    syncAreaSwitch($('areaFilter').value);
    updateAreaSummary($('areaFilter').value, data.areas, data.shops);
    show($('loading'), false);
    show($('appContent'), true);
    // 滚轮要等容器可见后才能滚动定位，否则 display:none 会吞掉 scrollTop。
    initWheels();
    await refresh();
    syncLocateUI();
    refreshMapSize();
  } catch (error) {
    show($('loading'), false);
    $('errorMessage').textContent = error.message;
    show($('errorState'), true);
  }
}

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
  markAssumed({});
  askContext = null;
  // 重置筛选同时取消定位起点与排序意图，回到「按入住酒店计算」。
  state.origin = null;
  state.sort = '';
  syncLocateUI();
  refresh();
});
$('retryBtn').addEventListener('click', init);
$('askShortcut').addEventListener('click', () => switchView('ask'));
$('chatToFilters').addEventListener('click', () => switchView('explore'));
$('chatClear').addEventListener('click', () => {
  // 只清对话记录：已经写回筛选的条件与列表结果不动，重置仍走「重置筛选」。
  resetChat();
  appendBotMessage(chatGreeting());
});
$('feedbackBtn').addEventListener('click', () => {
  if (state.bootstrap) openCorrection();
  else toast('请先连接本地服务并加载商户数据。');
});
$('dataCardBtn').addEventListener('click', () => {
  if (state.bootstrap) switchView('data');
  else toast('请先连接本地服务并加载商户数据。');
});
$('correctionForm').addEventListener('submit', submitCorrection);
['budgetFilter', 'walkFilter'].forEach((id) => $(id).addEventListener('input', updateRangeLabels));
['areaFilter', 'hotelFilter', 'atFilter', 'categoryFilter', 'budgetFilter', 'walkFilter'].forEach((id) =>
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
    refresh();
  }
});

// 导航先绑好再加载数据：视图切换不依赖 bootstrap，切回地图时补一次尺寸校正
// （地图在隐藏面板里渲染过，回到可见时要让 Leaflet 重新量一次容器）。
initNav({
  onView: (name) => {
    if (name === 'explore') refreshMapSize();
    if (name === 'ask') {
      scrollChat();
      $('askInput')?.focus?.({ preventScroll: true });
    }
    if (name === 'data') renderDataView();
  },
});

initAsk();
initWelcome();
init();
