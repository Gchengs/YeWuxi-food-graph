'use strict';

import { $, inputAt, localInput } from './dom.js';

export const state = {
  bootstrap: null,
  items: [],
  hotelContent: null,
  route: null,
  tab: 'explore',
  selected: null,
  request: 0,
  detailsRequest: 0,
  // 定位起点：自动定位或手动落针后，步行与路线都从这里出发；为空时回落到入住酒店。
  origin: null,
};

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
  return p;
}

export function syncURL(replace = true) {
  if (!state.bootstrap || !inputAt()) return;
  const url = new URL(location.href);
  url.search = params().toString();
  url.searchParams.set('duration', $('durationFilter').value);
  url.searchParams.set('tab', state.tab);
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
  $('durationFilter').value = String(defaultNumber('duration', 60));
  const p = new URLSearchParams(location.search);
  const selectValue = (id, value) => {
    if (value && [...$(id).options].some((o) => o.value === value)) $(id).value = value;
  };
  selectValue('areaFilter', p.get('area_id'));
  selectValue('hotelFilter', p.get('hotel_id'));
  selectValue('categoryFilter', p.get('category'));
  const at = p.get('at');
  $('atFilter').value =
    localInput(at && /(?:Z|[+-]\d{2}:\d{2})$/i.test(at) ? at : state.bootstrap.demo_at) ||
    localInput(state.bootstrap.demo_at);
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
  const duration = Number(p.get('duration'));
  if (Number.isInteger(duration) && duration >= 20 && duration <= 120) {
    if (![...$('durationFilter').options].some((o) => Number(o.value) === duration)) {
      $('durationFilter').append(new Option(`${duration} 分钟`, String(duration)));
    }
    $('durationFilter').value = String(duration);
  }
  state.tab = ['explore', 'hotel', 'route'].includes(p.get('tab')) ? p.get('tab') : 'explore';
  updateRangeLabels();
}
