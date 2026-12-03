'use strict';

import { $, inputAt, labels, loadingPanel, localInput, node, panelMessage, show, time, toast } from './js/dom.js';
import { api, params, restoreFilters, state, syncURL, updateRangeLabels } from './js/api.js';
import {
  initHotelGalleryFilter,
  renderHotel,
  renderHotelGallery,
  renderMap,
  renderResults,
  renderRoute,
  renderRouteShowcase,
  syncBookedUI,
} from './js/render.js';
import { initAreaSwitch, refreshMapSize, resetMapView, syncAreaSwitch, updateAreaSummary } from './js/map.js';
import { openCorrection, openDataCard, openEvidence, submitCorrection } from './js/dialogs.js';

let debounceTimer;
let hotelGalleryArea = '';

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
  '22:30 住清名桥，人均30，步行10分钟内，带孩子',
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
  if (query.family) chips.push('亲子');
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
  $('familyFilter').checked = Boolean(fields.family);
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
  syncAreaSwitch($('areaFilter').value);
  setTab(tool === 'route' ? 'route' : 'explore', false);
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
        renderResults(data, openEvidence);
        renderMap(openEvidence);
      })
      .catch((error) => {
        if (request !== state.request) return;
        state.items = [];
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
        if (request === state.request) renderRoute(data, openEvidence);
      })
      .catch((error) => {
        if (request === state.request) {
          state.route = null;
          panelMessage($('routeContent'), '路线加载失败', error.message, refresh);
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
    syncAreaSwitch($('areaFilter').value);
    updateAreaSummary($('areaFilter').value, data.areas, data.shops);
    setTab(state.tab, false);
    show($('loading'), false);
    show($('appContent'), true);
    await loadHotelContent();
    await refresh();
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
  syncAreaSwitch($('areaFilter').value);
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
  $('familyFilter').checked = false;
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
['areaFilter', 'hotelFilter', 'atFilter', 'categoryFilter', 'familyFilter', 'budgetFilter', 'walkFilter', 'durationFilter'].forEach((id) =>
  $(id).addEventListener('change', () => {
    clearTimeout(debounceTimer);
    debounceTimer = setTimeout(refresh, 180);
  }),
);
document.querySelectorAll('.avoid').forEach((el) =>
  el.addEventListener('change', () => {
    clearTimeout(debounceTimer);
    debounceTimer = setTimeout(refresh, 180);
  }),
);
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
window.addEventListener('popstate', () => {
  if (state.bootstrap) {
    restoreFilters();
    syncAreaSwitch($('areaFilter').value);
    setTab(state.tab, false);
    refresh();
  }
});

initAsk();
init();
