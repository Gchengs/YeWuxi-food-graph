'use strict';

// Shared safe DOM, SVG, formatting, and notification utilities.
// All dynamic values enter via textContent or safe SVG attributes.
const SVG_NS = 'http://www.w3.org/2000/svg';

export const $ = (id) => document.getElementById(id);

export const labels = { seafood: '海鲜', peanut: '花生', milk: '乳制品', egg: '蛋类' };
export const sourceLabels = { official: '官方资料', phone: '电话核验', platform: '平台资料', ugc: '用户内容' };
export const fieldLabels = {
  hours: '营业时间',
  price: '价格',
  address: '地址',
  other: '其他',
  allergens: '过敏原',
  family: '亲子',
  quality: '品质',
  distance: '距离',
  value: '性价比',
  heritage: '传承',
  night: '夜间适配',
};
export const relationLabels = {
  serves: '招牌菜',
  located_in: '所属片区',
  near_hotel: '邻近酒店',
  night_partner: '夜宵联动',
  verified_by: '核验依据',
};

let toastTimer;

export function node(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text !== undefined && text !== null) el.textContent = String(text);
  return el;
}

export function button(text, className, action) {
  const el = node('button', className, text);
  el.type = 'button';
  el.addEventListener('click', action);
  return el;
}

export function append(parent, ...children) {
  children.filter(Boolean).forEach((el) => parent.append(el));
  return parent;
}

export function show(el, visible) {
  if (el) el.classList.toggle('hidden', !visible);
}

export function svgEl(tag, attrs = {}, text) {
  const el = document.createElementNS(SVG_NS, tag);
  Object.entries(attrs).forEach(([k, v]) => el.setAttribute(k, String(v)));
  if (text !== undefined && text !== null) el.textContent = String(text);
  return el;
}

export function money(value) {
  return Number.isFinite(Number(value)) && value !== null ? `¥${value}` : '价格待核验';
}

export function time(value, date = false) {
  if (!value || Number.isNaN(new Date(value).getTime())) return '时间待核验';
  return new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    ...(date ? { month: '2-digit', day: '2-digit' } : {}),
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  }).format(new Date(value));
}

export function localInput(value) {
  if (!value) return '';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return '';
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
  return parts.replace(' ', 'T');
}

export function inputAt() {
  const input = $('atFilter');
  const value = input.value;
  // datetime-local may serialize either minutes or seconds. Never append seconds twice.
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?$/.test(value) || !input.validity.valid) return '';
  return `${value.length === 16 ? `${value}:00` : value}+08:00`;
}

export function toast(message) {
  const el = $('toast');
  if (!el) return;
  el.textContent = message;
  el.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('show'), 3200);
}

export function panelMessage(container, title, message, retry) {
  const box = node('div', 'empty');
  append(box, node('h3', '', title), node('p', '', message));
  if (retry) box.append(button('重新加载 →', 'btn btn-ghost', retry));
  container.replaceChildren(box);
}

export function loadingPanel(container) {
  container.replaceChildren(append(node('div', 'state-panel'), node('div', 'spinner'), node('p', '', '正在整理今晚的线索…')));
}
