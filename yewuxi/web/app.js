'use strict';

import { $, button, inputAt, loadingPanel, localInputMinute, money, nextMinuteInput, node, nowMinuteInput, panelMessage, show, sortLabels, svgEl, time, toast } from './js/dom.js';
import { api, areaName, params, restoreFilters, state, syncURL, updateRangeLabels } from './js/api.js';
import { initWheels, syncWheels } from './js/wheel.js';
import { initWelcome } from './js/welcome.js';
import {
  amapNavigationUrl,
  applyRelax,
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
let chatRelaxOptions = [];
// 可选类别少于这个数时，整个类别筛选组件隐藏，避免选到就只剩 0 家。
const MIN_CATEGORY_OPTIONS = 4;
let wheelReady = false;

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

// 对话视图里的示例问句：展示完整问句本身，点一下只填入输入框，不自动提交，避免看起来像零散条件。
const ASK_CHIPS = [ASK_SUGGESTIONS[0], ASK_SUGGESTIONS[1], ASK_SUGGESTIONS[2], ASK_SUGGESTIONS[3]];

// 不想打字的用户：点选「口味 / 预算 / 步行 / 忌口偏好」推荐词，自动拼成一句完整问句填入输入框。
const ASK_BUILDER_ROWS = [
  {
    label: '口味',
    multi: false,
    options: [
      { key: 'generic', label: '随便推荐', phrase: '随便推荐一家' },
      { key: 'category', value: '火锅', phrase: '想吃火锅' },
      { key: 'category', value: '面食', phrase: '想吃面食' },
      { key: 'category', value: '馄饨', phrase: '想吃馄饨' },
      { key: 'category', value: '本帮菜', phrase: '想吃本帮菜' },
      { key: 'category', value: '日料', phrase: '想吃日料' },
    ],
  },
  {
    label: '预算',
    multi: true,
    options: [
      { key: 'value', label: '性价比高', phrase: '性价比高一点' },
      { key: 'budget', value: '50', label: '人均50内', phrase: '人均50以内' },
      { key: 'budget', value: '80', label: '人均80内', phrase: '人均80以内' },
      { key: 'budget', value: '120', label: '人均120内', phrase: '人均120以内' },
    ],
  },
  {
    label: '步行',
    multi: false,
    options: [
      { key: 'walk', value: '10', label: '10分钟内', phrase: '步行10分钟内' },
      { key: 'walk', value: '15', label: '15分钟内', phrase: '步行15分钟内' },
      { key: 'walk', value: '20', label: '20分钟内', phrase: '步行20分钟内' },
    ],
  },
  {
    label: '偏好',
    multi: true,
    options: [
      { key: 'avoid', value: '海鲜', label: '不吃海鲜', phrase: '不吃海鲜' },
      { key: 'avoid', value: '花生', label: '不吃花生', phrase: '不吃花生' },
      { key: 'soft', value: '清淡不辣', label: '清淡不辣', phrase: '清淡不辣' },
      { key: 'soft', value: '老字号', label: '老字号', phrase: '老字号' },
    ],
  },
];
function newAskBuilder() {
  return { generic: false, category: '', value: false, budget: '', walk: '', avoid: new Set(), soft: new Set() };
}
const askBuilder = newAskBuilder();

function askBuilderText(builder = askBuilder) {
  const parts = [];
  if (builder.generic) parts.push('随便推荐一家');
  else if (builder.category) parts.push(`想吃${builder.category}`);
  if (builder.value) parts.push('性价比高一点');
  if (builder.budget) parts.push(`人均${builder.budget}以内`);
  if (builder.walk) parts.push(`步行${builder.walk}分钟内`);
  if (builder.avoid.size) parts.push(`不吃${[...builder.avoid].join('、')}`);
  if (builder.soft.size) parts.push([...builder.soft].join('、'));
  if (!parts.length) return '';
  if (!builder.generic && !builder.category) parts.unshift('随便推荐一家');
  return parts.join('，');
}

function askBuilderSelected(option, builder = askBuilder) {
  if (option.key === 'generic') return builder.generic;
  if (option.key === 'value') return builder.value;
  if (option.key === 'category') return builder.category === option.value;
  if (option.key === 'budget') return builder.budget === option.value;
  if (option.key === 'walk') return builder.walk === option.value;
  if (option.key === 'avoid') return builder.avoid.has(option.value);
  if (option.key === 'soft') return builder.soft.has(option.value);
  return false;
}

function toggleAskBuilder(option, builder = askBuilder) {
  if (option.key === 'generic') {
    builder.generic = !builder.generic;
    if (builder.generic) builder.category = '';
  } else if (option.key === 'category') {
    builder.category = builder.category === option.value ? '' : option.value;
    if (builder.category) builder.generic = false;
  } else if (option.key === 'value') {
    builder.value = !builder.value;
  } else if (option.key === 'budget') {
    builder.budget = builder.budget === option.value ? '' : option.value;
  } else if (option.key === 'walk') {
    builder.walk = builder.walk === option.value ? '' : option.value;
  } else if (option.key === 'avoid') {
    if (builder.avoid.has(option.value)) builder.avoid.delete(option.value);
    else builder.avoid.add(option.value);
  } else if (option.key === 'soft') {
    if (builder.soft.has(option.value)) builder.soft.delete(option.value);
    else builder.soft.add(option.value);
  }
}

// 点选候选词自动拼成一句完整的话：对话视图与右侧搜索面板共用同一套候选词，
// 但各自维护选中状态与目标输入框，互不干扰。
function renderAskBuilder(host, input, builder) {
  if (!host) return;
  host.replaceChildren();
  const builderButtons = [];
  const syncBuilder = () => builderButtons.forEach(({ option, chip }) => {
    chip.classList.toggle('is-on', askBuilderSelected(option, builder));
  });
  ASK_BUILDER_ROWS.forEach((row) => {
    const line = node('div', 'ask-builder-row');
    line.append(node('span', 'ask-builder-label', row.label));
    const group = node('div', 'ask-builder-group');
    row.options.forEach((option) => {
      const chip = node('button', 'ask-builder-chip', option.label || option.value);
      chip.type = 'button';
      chip.addEventListener('click', () => {
        toggleAskBuilder(option, builder);
        syncBuilder();
        if (input) input.value = askBuilderText(builder);
      });
      builderButtons.push({ option, chip });
      group.append(chip);
    });
    line.append(group);
    host.append(line);
  });
}

// 假设来源的用户可见措辞：必须与后端 `app/assistant.py` 的 `ASSUMED_NOTES` 保持同一套话。
// 关键约束：只有 `context` 是「沿用」，其余都是「这句没提」——不能写成「已按这句话重置」。
const ASSUMED_NOTES = {
  context: '沿用上一句的筛选',
  now: '这句没提时间，按当前时间',
  origin: '这句没提，按定位推断',
  auto_expanded: '默认范围内没有可去的店，系统自动放宽',
  default: '这句没提，按系统默认',
};

const ASSUMED_CHIPS = {
  context: '沿用上一句',
  now: '按当前时间',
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

function initAsk() {
  const input = $('askInput');
  const chips = $('askChips');
  if (chips) {
    chips.replaceChildren(node('span', 'ask-chips-label', '试试这句'));
    ASK_CHIPS.forEach((text) => {
      const chip = node('button', 'ask-suggestion', text);
      chip.type = 'button';
      chip.title = '点击填入输入框，可修改后再发送';
      chip.addEventListener('click', () => {
        input.value = text;
        input.focus();
      });
      chips.append(chip);
    });
  }
  renderAskBuilder($('askBuilderChips'), input, askBuilder);
  $('askForm').addEventListener('submit', (event) => {
    event.preventDefault();
    submitAsk();
  });
}

function walkText(meters) {
  const value = Number(meters) || 0;
  return value >= 1000 ? `${(value / 1000).toFixed(1)} 公里` : `${Math.round(value)} 米`;
}

// 路线答案用一张简洁的时间线卡片：总时长/步行/人均 + 站点 + 确认按钮，不再堆一大段文字。
function routeAnswerCard(route) {
  const card = node('div', 'ask-route-card');
  const head = node('div', 'ask-route-head');
  const heading = node('div', 'ask-route-heading');
  heading.append(node('span', 'ask-route-eyebrow', '今晚路线'), node('strong', 'ask-route-title', route.title || '今晚路线'));
  head.append(heading);
  const stats = node('div', 'ask-route-stats');
  stats.append(
    node('span', 'ask-route-stat', `约 ${route.total_minutes} 分钟`),
    node('span', 'ask-route-stat', `步行 ${walkText(route.total_estimated_walk_m)}`),
    node('span', 'ask-route-stat', `人均约 ${money(route.estimated_cost)}`),
  );
  head.append(stats);
  card.append(head);

  const stops = route.stops || [];
  const list = node('ol', 'ask-route-stops');
  let shopIndex = 0;
  stops.forEach((stop, index) => {
    const isHotel = stop.type === 'hotel';
    if (isHotel && index !== 0 && index !== stops.length - 1) return;
    const row = node('li', `ask-route-stop${isHotel ? ' is-hotel' : ''}`);
    let badge = '起';
    if (isHotel && index === stops.length - 1 && index !== 0) badge = '终';
    else if (!isHotel) {
      shopIndex += 1;
      badge = String(shopIndex);
    }
    const dot = node('span', 'ask-route-dot', badge);
    const body = node('div', 'ask-route-body');
    const line = node('div', 'ask-route-line');
    line.append(node('span', 'ask-route-time', time(stop.arrival_at)));
    let name = stop.name;
    if (isHotel && index === 0) name = `${stop.name} 出发`;
    else if (isHotel) name = `回到 ${stop.name}`;
    line.append(node('span', 'ask-route-name', name));
    body.append(line);
    const metaBits = [];
    if (isHotel && index === 0) metaBits.push('起点');
    else if (isHotel) metaBits.push(`步行约 ${stop.walk_minutes || 0} 分钟`);
    else {
      metaBits.push(`停留 ${stop.stay_minutes || 20} 分钟`);
      if (stop.closes_at) metaBits.push(`营业至 ${time(stop.closes_at)}`);
    }
    body.append(node('span', 'ask-route-meta', metaBits.join(' · ')));
    row.append(dot, body);
    list.append(row);
  });
  card.append(list, node('p', 'ask-route-note', '步行与营业为估算，非实时导航'));
  return card;
}

// 答案只留结论和必要的降级提示；路线用简洁卡片；执行过程与系统假设留在接口/筛选标记里。
function askAnswerNodes(data) {
  if (data.intent?.tool === 'route' && data.result?.route) return [routeAnswerCard(data.result.route)];
  const children = [node('p', 'ask-answer-text', data.answer || '已按这句话更新筛选。')];
  if (data.degraded_reason === 'unresolved_category') {
    children.push(node('p', 'ask-answer-degraded', '这句提到的品类不在库内：结果可能不完整。'));
  } else if (data.degraded_reason === 'no_slot_recognized') {
    children.push(node('p', 'ask-answer-degraded', '这句没有识别到筛选条件：已按默认条件作答。'));
  }
  return children;
}

// 结果偏少时的放宽建议放到对话右侧「想多几家？」，不塞进答案气泡。
function setChatRelax(options) {
  const nowMinute = nowMinuteInput();
  // 「提前 30 分钟出发」不能把用户带回过去：早于当前时间的放宽项直接隐藏。
  chatRelaxOptions = (options || []).filter((option) => option.kind !== 'at'
    || (localInputMinute(option.value) && localInputMinute(option.value) >= nowMinute));
  const block = $('chatRelaxBlock');
  const chips = $('chatRelaxChips');
  if (!block || !chips) return;
  chips.replaceChildren();
  if (!chatRelaxOptions.length) {
    show(block, false);
    return;
  }
  chatRelaxOptions.slice(0, 3).forEach((option) => {
    chips.append(button(`${option.label}（${option.total} 家）`, 'ask-chip is-relax',
      () => applyRelaxFromChat(option)));
  });
  show(block, true);
}

// 在对话里执行放宽建议：直接写回筛选并刷新列表，不要求用户再去表单里手动改一遍。
function applyRelaxFromChat(option) {
  applyRelax(option);
  askContext = null;
  setChatRelax([]);
  const actions = node('div', 'ask-answer-actions');
  actions.append(button('去「今晚找店」看结果', 'ask-chip', () => switchView('explore')));
  appendBotMessage([
    node('p', 'ask-answer-text', `已放宽：${option.label}${option.total ? `，现在有 ${option.total} 家。` : '。'}`),
    actions,
  ]);
}

// 每条回答气泡最右下角固定一个「前往」按钮：路线去地图看整条路线，找店/查店去地图看结果。
function appendAnswerGoto(bubble, tool, data = {}) {
  const route = data.result?.route || (tool === 'route' ? state.askRoute : null);
  const footer = node('div', 'ask-answer-footer');
  const goto = button('前往', 'btn btn-primary btn-compact ask-answer-goto', () => {
    if (tool === 'route' && route) {
      state.askRoute = route;
      switchView('explore');
      showRouteAsNavigation(route);
      toast('已在地图上标出整条路线');
      return;
    }
    const shop = tool === 'detail' ? data.result?.detail?.shop : null;
    switchView('explore');
    if (shop) selectShop(shop.id, true);
  }, 'route');
  goto.title = tool === 'route' ? '前往地图查看整条路线' : '前往地图查看结果';
  footer.append(goto);
  bubble.append(footer);
}

// 问句回答不只是一段文字：把可点的结果与查店入口挂上去；最右下角统一是「前往」。
function renderAskActions(tool, bubble, data = {}) {
  if (!bubble) return;
  if (tool === 'route') {
    appendAnswerGoto(bubble, tool, data);
    scrollChat();
    return;
  }
  const actions = node('div', 'ask-answer-actions');
  if (tool === 'detail') {
    const detail = data.result?.detail;
    const shop = detail?.shop;
    if (shop) actions.append(button('查看它的证据', 'ask-chip', () => openEvidence(shop.id)));
  } else {
    (state.candidates || []).slice(0, 3).forEach((item) => {
      actions.append(button(item.shop.name, 'ask-chip', () => {
        switchView('explore');
        planNavigation(item);
      }));
    });
  }
  if (actions.children.length) bubble.append(actions);
  appendAnswerGoto(bubble, tool, data);
  scrollChat();
}

function chatGreeting() {
  return [
    node('p', 'ask-answer-text', '晚上好，我是小锡。直接说今晚想吃什么，比如「22:30 住清名桥，人均 80，步行 15 分钟内，不吃海鲜」。'),
  ];
}

function renderChatBoot() {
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
    eyebrow: '今晚路线',
    title: route.title || '今晚的路线',
    stats: [
      `约 ${route.total_minutes} 分钟`,
      `步行 ${walkText(route.total_estimated_walk_m)}`,
      `人均约 ${money(route.estimated_cost)}`,
    ],
    note: '估算，非导航',
    actions: first
      ? [{ label: '高德导航·第一站', primary: true, icon: 'external', run: () => openAmapNavigation(stops[0], first) }]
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
  const mapEl = $('mapOriginStatus');
  if (mapEl) {
    const hasOrigin = Boolean(state.origin);
    mapEl.textContent = hasOrigin
      ? `步行起点：${state.origin.name}（${state.origin.lng.toFixed(5)}, ${state.origin.lat.toFixed(5)}）`
      : '';
    show(mapEl, hasOrigin);
  }
}

function syncLocateButtons() {
  const gpsOn = String(Boolean(state.origin && state.origin.source === 'gps'));
  const manualOn = String(isManualLocate());
  ['locateAuto', 'mapLocateAuto'].forEach((id) => $(id)?.setAttribute('aria-pressed', gpsOn));
  ['locateManual', 'mapLocateManual'].forEach((id) => $(id)?.setAttribute('aria-pressed', manualOn));
  const hint = $('mapLocateHint');
  if (hint) show(hint, isManualLocate());
}

function applyOrigin(point, source, { refreshNow = true } = {}) {
  markAssumed({});
  state.origin = {
    lng: point.lng,
    lat: point.lat,
    name: source === 'gps' ? '我的位置（自动定位）' : '我的位置（手动落针）',
    source,
  };
  // 定位还在等授权时用户已经手动落针：立刻结束等待，不再把问句卡在「正在定位…」。
  finishPendingLocate?.(true);
  setManualLocate(false);
  placeMe(state.origin);
  flyToPoint(state.origin);
  syncLocateButtons();
  const coords = `${point.lng.toFixed(5)}, ${point.lat.toFixed(5)}`;
  setLocateStatus(`已按「${state.origin.name}」计算步行与路线（${coords}）。点「重置筛选」可回到入住酒店。`);
  toast(`已设为步行起点：${coords}`);
  if (refreshNow) refresh();
}

function syncLocateUI() {
  if (state.origin) placeMe(state.origin);
  else clearMe();
  setManualLocate(false);
  syncLocateButtons();
  setLocateStatus(state.origin
    ? `已按「${state.origin.name}」计算步行与路线（${state.origin.lng.toFixed(5)}, ${state.origin.lat.toFixed(5)}）。`
    : '未定位：按入住酒店计算步行。点「自动定位」用浏览器定位，或点「自主选点」后在地图上点击选择坐标。');
}

function autoLocate() {
  locateOrigin().then((ok) => {
    if (!ok) toast('自动定位失败，可改用自主选点。');
  });
}

// 浏览器定位在权限弹窗被忽略时可能永远不回调（getCurrentPosition 自带的 timeout 也不保证触发），
// 必须自己加硬超时兜底，否则「问一句」会一直停在「正在定位…」、按钮再也点不动。
const LOCATE_TIMEOUT_MS = 6000;
const LOCATE_ERROR_TEXT = { 1: '未授权定位', 2: '无法获取当前位置', 3: '定位超时' };
let finishPendingLocate = null;

// 定位包成 Promise：开放式问句要先拿到位置再问，失败也不能卡住流程。
function locateOrigin() {
  return new Promise((resolve) => {
    if (typeof navigator === 'undefined' || !navigator.geolocation) {
      setLocateStatus('当前浏览器不支持定位，请改用自主选点。');
      resolve(false);
      return;
    }
    let settled = false;
    let guard = 0;
    const finish = (ok) => {
      if (settled) return;
      settled = true;
      clearTimeout(guard);
      if (finishPendingLocate === finish) finishPendingLocate = null;
      resolve(ok);
    };
    const fail = (reason) => {
      setLocateStatus(`自动定位失败：${reason}。已按覆盖区计算；可点「自主选点」后在地图上点击选择坐标。`);
      finish(false);
    };
    finishPendingLocate = finish;
    guard = setTimeout(() => fail('定位超时或未授权'), LOCATE_TIMEOUT_MS);
    setLocateStatus('正在获取浏览器定位…');
    navigator.geolocation.getCurrentPosition(
      (position) => {
        if (settled) return;
        const converted = wgs84ToGcj02(position.coords.longitude, position.coords.latitude);
        applyOrigin(converted, 'gps', { refreshNow: false });
        finish(true);
      },
      (error) => {
        if (settled) return;
        fail(LOCATE_ERROR_TEXT[error?.code] || error?.message || '未授权');
      },
      { enableHighAccuracy: true, timeout: 5000, maximumAge: 60000 },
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
  if (on) switchView('explore');
  syncLocateButtons();
  setLocateStatus(on
    ? '自主选点已开启：在地图上点一下，就把该处设为步行起点。'
    : (state.origin ? `已按「${state.origin.name}」计算步行与路线。` : '未定位：按入住酒店计算步行。'));
}

function applyIntent(fields) {
  const selectValue = (id, value) => {
    if (value && [...$(id).options].some((option) => option.value === value)) $(id).value = value;
  };
  selectValue('hotelFilter', fields.hotel_id);
  if (fields.area_id) selectValue('areaFilter', fields.area_id);
  else $('areaFilter').value = '';
  if (fields.at) {
    const value = localInputMinute(fields.at);
    if (value) $('atFilter').value = value;
  }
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
  const category = fields.category || '';
  $('categoryFilter').value = '';
  if (category && [...$('categoryFilter').options].some((option) => option.value === category)) {
    $('categoryFilter').value = category;
  } else if (category) {
    // 当前条件下选项里还没有这个类别：先记下，等刷新拿到真实可选类别后再校验。
    $('categoryFilter').dataset.wanted = category;
  } else if ($('categoryFilter').dataset) {
    delete $('categoryFilter').dataset.wanted;
  }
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
  // 上一次问句还没回来就又问一次：直接掐掉旧请求，避免旧答案覆盖新答案。
  askAbort?.abort();
  const controller = typeof AbortController === 'function' ? new AbortController() : null;
  askAbort = controller;
  // 这一问一答先落进对话记录：问句气泡立即可见，答案气泡先占位，回来后原地替换。
  const asked = appendUserMessage(text);
  const pending = appendBotMessage([typingNode('正在理解你的条件…')]);
  input.value = '';
  const startedAt = Date.now();
  const thinkStages = ['正在理解你的条件…', '正在核对店铺与营业时间…', '正在整理回答…'];
  let thinkStage = 0;
  const thinkTimer = setInterval(() => {
    thinkStage = (thinkStage + 1) % thinkStages.length;
    const label = pending.querySelector?.('.chat-typing-text');
    if (label) label.textContent = thinkStages[thinkStage];
  }, 520);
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
    // 哪怕规则/规划器毫秒级算完，也留出约 1 秒的思考过渡，让用户看清「理解 → 核对 → 整理」再出答案。
    const wait = 1000 - (Date.now() - startedAt);
    if (wait > 0) await new Promise((resolve) => setTimeout(resolve, wait));
    const bubble = updateMessage(pending, askAnswerNodes(data));
    applyIntent(data.intent?.fields || {});
    markAssumed(data.intent?.assumed || {});
    state.sort = data.intent?.fields?.sort && data.intent.fields.sort !== 'score' ? data.intent.fields.sort : '';
    state.askRoute = data.intent?.tool === 'route' ? data.result?.route || null : null;
    // 语义召回只做标注：把命中的店 id 记下来，列表重新取回来时照样能标。
    state.semantic = { key: params().toString(), ids: new Set(data.retrieval?.shop_ids || []) };
    const topIds = (data.result?.items || []).slice(0, 5).map((item) => item.shop.id);
    askContext = {
      fields: data.intent?.fields || {},
      // 查店详情/排路线没有新的推荐列表：保留上一句的 top_ids，后面还能接着问「第二家」。
      top_ids: topIds.length ? topIds : (askContext?.top_ids || []),
    };
    await refresh();
    const tool = data.intent?.tool || 'recommend';
    renderAskActions(tool, bubble, data);
    setChatRelax(tool !== 'detail' && tool !== 'route' ? (data.result?.relax || []) : []);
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
    clearInterval(thinkTimer);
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
}

function onPickShop(id, scroll = false) {
  selectShop(id, scroll);
  const item = (state.candidates || []).find((entry) => entry.shop.id === id);
  if (item) planNavigation(item);
}

// 列表刷新完成前，排序标签必须先跟上本次请求的参数：否则问句返回后会出现
// 「答案按距离排、列表上方还写着综合分排序」的短暂不一致。「已排除 N 家」要等响应才知道，先不写。
// 日期时间只能从现在往后：min 随当前时间刷新；旧值一旦落到过去，就自动改到下一分钟。
function syncAtMin() {
  const input = $('atFilter');
  if (!input) return;
  const nowMinute = nowMinuteInput();
  input.min = nowMinute;
  if (input.value && input.value.slice(0, 16) < nowMinute) input.value = nextMinuteInput();
}

function ensureFutureAt() {
  const input = $('atFilter');
  if (!input) return false;
  const nowMinute = nowMinuteInput();
  input.min = nowMinute;
  const value = input.value;
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?$/.test(value)) return false;
  if (value.slice(0, 16) < nowMinute) {
    input.value = nextMinuteInput();
    toast('出发时间不能早于现在，已改到最近的出发时间。');
  }
  return true;
}

function syncQuerySummarySort(p) {
  const sortLabel = sortLabels[p.get('sort')] || sortLabels.score;
  $('querySummary').textContent = `${time(p.get('at'))} 出发 · 按${sortLabel}排序`;
}

// 类别选项只保留当前条件下确实有营业中结果的类别；可选类别少于阈值时隐藏整个组件。
// 返回 { refresh: true } 表示需要按新类别（或清空后的「不限类别」）重新取一次结果。
function syncCategoryOptions(options) {
  const host = $('categoryFilter');
  const field = $('categoryField');
  if (!host) return { refresh: false };
  const list = (options || [])
    .map((item) => (typeof item === 'string' ? { value: item, total: null } : item))
    .filter((item) => item && item.value);
  const visible = list.length >= MIN_CATEGORY_OPTIONS;
  const values = visible ? list.map((item) => item.value) : [];
  const nextOptions = visible
    ? [new Option('不限类别', ''), ...list.map((item) => new Option(item.value, item.value))]
    : [new Option('不限类别', '')];
  const changed = nextOptions.length !== host.options.length
    || nextOptions.some((option, index) => host.options[index]?.value !== option.value);
  const wanted = host.dataset?.wanted || '';
  if (host.dataset) delete host.dataset.wanted;
  const previous = host.value || '';
  if (changed) host.replaceChildren(...nextOptions);
  if (field) show(field, visible);
  const desired = wanted || previous;
  const canUse = Boolean(desired) && values.includes(desired);
  host.value = canUse ? desired : '';
  if (wheelReady) {
    if (changed) initWheels(['categoryFilter']);
    else if (host.value !== previous) syncWheels();
  }
  return { refresh: Boolean(desired) && (canUse ? desired !== previous : true) };
}

export async function refresh() {
  clearTimeout(debounceTimer);
  const input = $('atFilter');
  if (!ensureFutureAt()) {
    toast('请先选择有效的日期和时间（北京时间）。');
    input.focus();
    return;
  }
  const atValue = input.value;
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?$/.test(atValue) || !input.validity.valid) {
    toast('请先选择有效的日期和时间（北京时间）。');
    input.focus();
    return;
  }
  if ([...$('queryFilter').value.trim()].length > 100) {
    toast('搜索词至多 100 字。');
    $('queryFilter').focus();
    return;
  }
  const request = ++state.request;
  setChatRelax([]);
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
    const categoryState = syncCategoryOptions(data.category_options || []);
    if (categoryState.refresh) {
      // 当前选中的类别已经没有营业中的店（或 URL 指定的类别不可选）：自动回到「不限类别」重查，避免停在 0 家。
      await refresh();
      return;
    }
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
      markAssumed({});
      refresh();
    });
    $('statAreas').textContent = String(data.areas.length);
    $('statShops').textContent = String(data.shops.length);
    $('hotelFilter').replaceChildren(...data.hotels.map((h) => new Option(h.name, h.id)));
    $('correctionShop').replaceChildren(...data.shops.map((s) => new Option(s.name, s.id)));
    $('demoAt').textContent = `基准时刻 ${time(data.demo_at, true)} · UTC+8`;
    renderChatBoot();
    restoreFilters();
    syncAvoidChips();
    syncAreaSwitch($('areaFilter').value);
    updateAreaSummary($('areaFilter').value, data.areas, data.shops);
    show($('loading'), false);
    show($('appContent'), true);
    // 滚轮要等容器可见后才能滚动定位，否则 display:none 会吞掉 scrollTop。
    initWheels();
    wheelReady = true;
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

// 右侧筛选面板点「找今晚的答案」：按当前筛选刷新，再切到「今晚找店」看地图与右侧店铺列表。
$('applyFilters').addEventListener('click', async () => {
  clearTimeout(debounceTimer);
  await refresh();
  switchView('explore');
});
$('resetFilters').addEventListener('click', () => {
  const defaults = state.bootstrap?.defaults || {};
  const defaultNumber = (key, fallback) => {
    const value = Number(defaults[key]);
    return Number.isInteger(value) ? value : fallback;
  };
  $('areaFilter').value = '';
  $('hotelFilter').selectedIndex = 0;
  $('categoryFilter').value = '';
  if ($('categoryFilter').dataset) delete $('categoryFilter').dataset.wanted;
  $('queryFilter').value = '';
  $('budgetFilter').max = '200';
  $('budgetFilter').value = String(defaultNumber('budget', 40));
  $('walkFilter').value = String(defaultNumber('max_walk_minutes', 15));
  document.querySelectorAll('.avoid').forEach((el) => {
    el.checked = false;
  });
  syncAreaSwitch('');
  // 重置筛选回到「现在出发」：不再把日期时间重置回 12/05 的演示快照。
  $('atFilter').min = nowMinuteInput();
  $('atFilter').value = nextMinuteInput();
  updateRangeLabels();
  syncAvoidChips();
  markAssumed({});
  askContext = null;
  setChatRelax([]);
  // 重置筛选同时取消定位起点与排序意图，回到「按入住酒店计算」。
  state.origin = null;
  state.sort = '';
  syncLocateUI();
  refresh();
});
$('retryBtn').addEventListener('click', init);
$('chatClear').addEventListener('click', () => {
  // 只清对话记录：已经写回筛选的条件与列表结果不动，重置仍走「重置筛选」。
  resetChat();
  setChatRelax([]);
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
// 用户一旦手动调筛选，之前由问句写回的「系统假设」标记立刻消失，不再留在控件上。
['budgetFilter', 'walkFilter'].forEach((id) => $(id).addEventListener('input', () => {
  updateRangeLabels();
  markAssumed({});
}));
['areaFilter', 'hotelFilter', 'atFilter', 'categoryFilter', 'budgetFilter', 'walkFilter'].forEach((id) =>
  $(id).addEventListener('change', () => {
    markAssumed({});
    clearTimeout(debounceTimer);
    debounceTimer = setTimeout(refresh, 180);
  }),
);
document.querySelectorAll('.avoid').forEach((el) =>
  el.addEventListener('change', () => {
    markAssumed({});
    syncAvoidChips();
    clearTimeout(debounceTimer);
    debounceTimer = setTimeout(refresh, 180);
  }),
);
// 打开日期选择器前先把 min 刷到当前分钟，过去的日期/时间不可选。
['focus', 'click'].forEach((eventName) => $('atFilter').addEventListener(eventName, syncAtMin));
$('rescueEarlier').addEventListener('click', (event) => {
  const at = event.currentTarget.dataset.at;
  if (!at) return;
  $('atFilter').value = at;
  markAssumed({});
  refresh();
});
$('queryFilter').addEventListener('input', () => markAssumed({}));
$('queryFilter').addEventListener('keydown', (event) => {
  if (event.key === 'Enter') {
    markAssumed({});
    refresh();
  }
});
$('loosenFilters').addEventListener('click', () => {
  $('budgetFilter').value = '100';
  $('walkFilter').value = '30';
  $('categoryFilter').value = '';
  if ($('categoryFilter').dataset) delete $('categoryFilter').dataset.wanted;
  $('queryFilter').value = '';
  $('areaFilter').value = '';
  syncAreaSwitch('');
  updateRangeLabels();
  markAssumed({});
  refresh();
});
$('mapReset').addEventListener('click', resetMapView);
['locateAuto', 'mapLocateAuto'].forEach((id) => $(id).addEventListener('click', autoLocate));
['locateManual', 'mapLocateManual'].forEach((id) => $(id).addEventListener('click', toggleManualLocate));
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
