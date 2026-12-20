'use strict';

// 滚轮选择器：预算 / 步行 / 风味类别。
// 手机上靠原生惯性滚动 + scroll-snap，桌面上支持鼠标拖拽与键盘；真实值仍写在
// 隐藏的 input / select 上，所以 params()、restoreFilters()、applyIntent() 的契约不变。

import { $, node } from './dom.js';
import { registerWheelSync } from './api.js';

const FALLBACK_ROW = 48;

// 行高由 CSS 变量 --wheel-row 决定（右侧面板里的紧凑滚轮是 34px）；非浏览器环境回退到 48px。
function rowHeight(wheel) {
  try {
    if (typeof getComputedStyle === 'function') {
      const parsed = parseFloat(getComputedStyle(wheel).getPropertyValue('--wheel-row'));
      if (Number.isFinite(parsed) && parsed > 0) return parsed;
    }
  } catch {
    // 忽略：继续用默认行高。
  }
  return FALLBACK_ROW;
}

const WHEELS = [
  {
    wheel: 'budgetWheel',
    input: 'budgetFilter',
    values: () => numericRange(5, 200, 5).concat(['250', '300', '400', '500', '800', '1000']),
    format: (value) => `¥${value}`,
  },
  { wheel: 'walkWheel', input: 'walkFilter', values: () => numericRange(1, 60, 1), format: (value) => `${value} 分钟` },
  { wheel: 'categoryWheel', input: 'categoryFilter', values: null, format: (value, label) => label },
];

const instances = [];

function numericRange(from, to, step) {
  const out = [];
  for (let value = from; value <= to; value += step) out.push(String(value));
  return out;
}

function build(cfg) {
  const wheel = $(cfg.wheel);
  const input = $(cfg.input);
  if (!wheel || !input) return null;

  const track = node('ul', 'wheel-track');
  const items = [];
  const row = rowHeight(wheel);
  const state = { cfg, wheel, input, track, items, userDriven: false, lastUserScroll: 0, raf: 0, idle: 0, painted: [] };

  const createItem = (value, label) => {
    const item = node('li', 'wheel-item', label);
    item.setAttribute('role', 'option');
    item.id = `${cfg.wheel}-opt-${items.length}`;
    item.dataset.value = value;
    item.style.setProperty('--d', '9');
    item.style.setProperty('--a', '9');
    item.addEventListener('click', () => {
      state.userDriven = true;
      scrollToIndex(items.indexOf(item), true);
      commit(items.indexOf(item), true);
    });
    return item;
  };

  const source = cfg.values ? cfg.values() : [...input.options].map((option) => option.value);
  const labels = cfg.values ? null : [...input.options].map((option) => option.textContent);
  source.forEach((value, index) => {
    const item = createItem(value, cfg.format(value, labels ? labels[index] : value));
    track.append(item);
    items.push(item);
  });
  wheel.replaceChildren(track, node('div', 'wheel-mask'), node('div', 'wheel-center'));
  wheel.setAttribute('role', 'listbox');
  wheel.tabIndex = 0;

  const clamp = (index) => Math.max(0, Math.min(items.length - 1, index));
  const currentIndex = () => clamp(Math.round(wheel.scrollTop / row));

  function mark(index) {
    items.forEach((item, position) => {
      const active = position === index;
      item.classList.toggle('is-selected', active);
      item.setAttribute('aria-selected', String(active));
    });
    const active = items[index];
    if (active) wheel.setAttribute('aria-activedescendant', active.id);
  }

  function paint() {
    const position = wheel.scrollTop / row;
    const from = Math.max(0, Math.floor(position) - 4);
    const to = Math.min(items.length - 1, Math.ceil(position) + 4);
    state.painted.forEach((index) => {
      if (index < from || index > to) {
        items[index].style.setProperty('--d', '9');
        items[index].style.setProperty('--a', '9');
      }
    });
    state.painted = [];
    for (let index = from; index <= to; index += 1) {
      const delta = index - position;
      items[index].style.setProperty('--d', delta.toFixed(3));
      items[index].style.setProperty('--a', Math.abs(delta).toFixed(3));
      state.painted.push(index);
    }
  }

  function scrollToIndex(index, smooth) {
    if (!items.length) return;
    wheel.scrollTo({ top: clamp(index) * row, behavior: smooth ? 'smooth' : 'auto' });
  }

  function commit(index, dispatch) {
    const item = items[index];
    if (!item) return;
    mark(index);
    const value = item.dataset.value;
    if (!dispatch || input.value === value) return;
    input.value = value;
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.dispatchEvent(new Event('change', { bubbles: true }));
  }

  function ensure(value) {
    if (!cfg.values || items.some((item) => item.dataset.value === value)) return;
    const numeric = Number(value);
    let index = items.findIndex((item) => Number(item.dataset.value) > numeric);
    if (index < 0) index = items.length;
    const item = createItem(value, cfg.format(value, value));
    track.insertBefore(item, items[index] || null);
    items.splice(index, 0, item);
    items.forEach((entry, position) => {
      entry.id = `${cfg.wheel}-opt-${position}`;
    });
  }

  state.sync = () => {
    if (!items.length) return;
    if (Date.now() - state.lastUserScroll < 260) return;
    const value = String(input.value ?? '');
    ensure(value);
    const index = items.findIndex((item) => item.dataset.value === value);
    state.userDriven = false;
    scrollToIndex(index < 0 ? 0 : index, false);
    mark(index < 0 ? 0 : index);
    paint();
  };

  const markUser = () => {
    state.userDriven = true;
  };
  wheel.addEventListener('wheel', markUser, { passive: true });
  wheel.addEventListener('touchstart', markUser, { passive: true });
  wheel.addEventListener('pointerdown', markUser);
  wheel.addEventListener('scroll', () => {
    state.lastUserScroll = Date.now();
    wheel.classList.add('is-scrolling');
    if (!state.raf) {
      state.raf = requestAnimationFrame(() => {
        state.raf = 0;
        paint();
      });
    }
    clearTimeout(state.idle);
    state.idle = setTimeout(() => {
      wheel.classList.remove('is-scrolling');
      const index = currentIndex();
      commit(index, state.userDriven);
      state.userDriven = false;
    }, 140);
  });

  wheel.addEventListener('keydown', (event) => {
    const step = { ArrowDown: 1, ArrowUp: -1, PageDown: 3, PageUp: -3 }[event.key];
    let target = null;
    if (step) target = currentIndex() + step;
    else if (event.key === 'Home') target = 0;
    else if (event.key === 'End') target = items.length - 1;
    if (target === null) return;
    event.preventDefault();
    state.userDriven = true;
    const index = clamp(target);
    scrollToIndex(index, true);
    commit(index, true);
  });

  let drag = null;
  wheel.addEventListener('pointerdown', (event) => {
    if (event.pointerType !== 'mouse') return;
    drag = { y: event.clientY, top: wheel.scrollTop };
    wheel.classList.add('is-dragging');
    if (typeof wheel.setPointerCapture === 'function') wheel.setPointerCapture(event.pointerId);
  });
  wheel.addEventListener('pointermove', (event) => {
    if (!drag) return;
    wheel.scrollTop = drag.top - (event.clientY - drag.y);
  });
  const endDrag = () => {
    if (!drag) return;
    drag = null;
    wheel.classList.remove('is-dragging');
  };
  wheel.addEventListener('pointerup', endDrag);
  wheel.addEventListener('pointercancel', endDrag);
  wheel.addEventListener('pointerleave', endDrag);

  return state;
}

export function syncWheels() {
  instances.forEach((instance) => instance.sync());
}

// 传 only（如 ['categoryFilter']）时只重建指定滚轮，避免类别选项变化时打断预算/步行滚轮的拖动。
export function initWheels(only) {
  if (!only) instances.length = 0;
  WHEELS.forEach((cfg) => {
    if (only && !only.includes(cfg.input)) return;
    const index = instances.findIndex((instance) => instance.cfg.input === cfg.input);
    if (index >= 0) instances.splice(index, 1);
    const instance = build(cfg);
    if (instance) instances.push(instance);
  });
  registerWheelSync(syncWheels);
  syncWheels();
}
