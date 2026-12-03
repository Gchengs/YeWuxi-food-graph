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
  p.set('family', String($('familyFilter').checked));
  p.set('avoid', [...document.querySelectorAll('.avoid:checked')].map((el) => el.value).join(','));
  if ($('areaFilter').value) p.set('area_id', $('areaFilter').value);
  if ($('categoryFilter').value) p.set('category', $('categoryFilter').value);
  if ($('queryFilter').value.trim()) p.set('q', $('queryFilter').value.trim());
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

export function updateRangeLabels() {
  $('budgetValue').textContent = $('budgetFilter').value;
  $('walkValue').textContent = $('walkFilter').value;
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
  $('familyFilter').checked = p.get('family') === 'true';
  const avoid = (p.get('avoid') || '').split(',');
  document.querySelectorAll('.avoid').forEach((el) => {
    el.checked = avoid.includes(el.value);
  });
  $('queryFilter').value = p.get('q') || '';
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
