'use strict';

import { $, inputAt, localInputMinute, nextMinuteInput, nowMinuteInput } from './dom.js';

export const state = {
  bootstrap: null,
  items: [],
  candidates: [],
  hotelContent: null,
  route: null,
  askRoute: null,
  selected: null,
  request: 0,
  detailsRequest: 0,
  // 定位起点：自动定位或手动落针后，步行与路线都从这里出发；为空时回落到入住酒店。
  origin: null,
  // 排序意图：问句里说了「最近的/最便宜的」时由后端给出，其余时候回到综合分。
  sort: '',
  // 语义召回标注：{ key: 当时的查询串, ids: 命中的店 id }。列表是重新取的，拿不到 ask 的标注，
  // 所以按查询串绑定——条件一变标注自动失效，不会把上一句的召回结果挂到新列表上。
  semantic: null,
};

const SORT_KEYS = ['score', 'distance', 'price', 'rating', 'late', 'heritage'];

export async function api(path, options) {
  const response = await fetch(path, options);
  let data;
  try {
    data = await response.json();
  } catch {
    throw new Error('服务返回了非 JSON 内容，请检查本地服务。');
  }
  if (!response.ok) throw new Error(data.error?.message || `请求失败（${response.status}）`);
  return data;
}

export function areaName(id) {
  return state.bootstrap?.areas?.find((a) => a.id === id)?.name || '片区待核验';
}

export function params() {
  const p = new URLSearchParams();
  p.set('hotel_id', $('hotelFilter').value);
  // Explicitly encode the UTC+8 offset with URLSearchParams: '+' must become %2B.
  const at = inputAt();
  if (at) p.set('at', at);
  p.set('budget', $('budgetFilter').value);
  p.set('max_walk_minutes', $('walkFilter').value);
  p.set('avoid', [...document.querySelectorAll('.avoid:checked')].map((el) => el.value).join(','));
  if ($('areaFilter').value) p.set('area_id', $('areaFilter').value);
  if ($('categoryFilter').value) p.set('category', $('categoryFilter').value);
  if ($('queryFilter').value.trim()) p.set('q', $('queryFilter').value.trim());
  if (state.origin) {
    p.set('origin_lng', String(state.origin.lng));
    p.set('origin_lat', String(state.origin.lat));
    p.set('origin_name', state.origin.name || '我的位置');
  }
  if (state.sort && state.sort !== 'score') p.set('sort', state.sort);
  return p;
}

export function syncURL(replace = true) {
  if (!state.bootstrap || !inputAt()) return;
  const url = new URL(location.href);
  url.search = params().toString();
  url.hash = '';
  history[replace ? 'replaceState' : 'pushState']({}, '', url);
}

let wheelSync = null;

// wheel.js registers here instead of being imported, so api.js stays free of UI modules.
export function registerWheelSync(fn) {
  wheelSync = fn;
}

export function updateRangeLabels() {
  $('budgetValue').textContent = $('budgetFilter').value;
  $('walkValue').textContent = $('walkFilter').value;
  // Feed the filled-track percentage to CSS so both sliders show their own progress.
  ['budgetFilter', 'walkFilter'].forEach((id) => {
    const el = $(id);
    const max = Number(el.max) || 100;
    const pct = Math.max(0, Math.min(100, Math.round((Number(el.value) / max) * 100)));
    if (typeof el.style?.setProperty === 'function') el.style.setProperty('--pct', `${pct}%`);
  });
  if (wheelSync) wheelSync();
}

export function restoreFilters() {
  const defaults = state.bootstrap?.defaults || {};
  const defaultNumber = (key, fallback) => {
    const value = Number(defaults[key]);
    return Number.isInteger(value) ? value : fallback;
  };
  $('areaFilter').value = '';
  $('hotelFilter').selectedIndex = 0;
  $('categoryFilter').value = '';
  $('budgetFilter').max = '200';
  $('budgetFilter').value = String(defaultNumber('budget', 40));
  $('walkFilter').value = String(defaultNumber('max_walk_minutes', 15));
  const p = new URLSearchParams(location.search);
  const selectValue = (id, value) => {
    if (value && [...$(id).options].some((o) => o.value === value)) $(id).value = value;
  };
  selectValue('areaFilter', p.get('area_id'));
  selectValue('hotelFilter', p.get('hotel_id'));
  // 类别选项按当前条件下真实可营业的类别动态生成：先记下 URL 想选的类别，等接口返回后再校验。
  const wantedCategory = p.get('category') || '';
  if (wantedCategory) $('categoryFilter').dataset.wanted = wantedCategory;
  else delete $('categoryFilter').dataset.wanted;
  // 日期时间只能从现在往后选：默认下一分钟，URL 里带过去的 at 直接丢弃。
  const nowMinute = nowMinuteInput();
  $('atFilter').min = nowMinute;
  const at = p.get('at');
  const urlAt = at && /(?:Z|[+-]\d{2}:\d{2})$/i.test(at) ? localInputMinute(at) : '';
  $('atFilter').value = urlAt && new Date(at).getTime() >= Date.parse(`${nowMinute}:00+08:00`)
    ? urlAt
    : nextMinuteInput();
  const budget = Number(p.get('budget'));
  if (Number.isInteger(budget) && budget >= 1 && budget <= 1000) {
    $('budgetFilter').max = String(Math.max(200, budget));
    $('budgetFilter').value = String(budget);
  }
  const walk = Number(p.get('max_walk_minutes'));
  if (Number.isInteger(walk) && walk >= 1 && walk <= 60) $('walkFilter').value = String(walk);
  const avoid = (p.get('avoid') || '').split(',');
  document.querySelectorAll('.avoid').forEach((el) => {
    el.checked = avoid.includes(el.value);
  });
  $('queryFilter').value = p.get('q') || '';
  const originLng = Number(p.get('origin_lng'));
  const originLat = Number(p.get('origin_lat'));
  state.origin = p.has('origin_lng') && p.has('origin_lat') && Number.isFinite(originLng) && Number.isFinite(originLat)
    ? { lng: originLng, lat: originLat, name: p.get('origin_name') || '我的位置', source: 'url' }
    : null;
  const sort = p.get('sort');
  state.sort = SORT_KEYS.includes(sort) ? sort : '';
  updateRangeLabels();
}
