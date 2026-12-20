'use strict';

// Shared safe DOM, SVG, formatting, and notification utilities.
// All dynamic values enter via textContent or safe SVG attributes.
const SVG_NS = 'http://www.w3.org/2000/svg';

export const $ = (id) => document.getElementById(id);

export const labels = { seafood: '海鲜', peanut: '花生', milk: '乳制品', egg: '蛋类' };

// 排序说明只有一份：答案区的意图 chip、答案正文与列表上方的排序标签必须同源。
// 值里不带「排序」二字，由使用方统一拼成「按 X 排序」，否则 score 会出现「按综合分排序排序」。
export const sortLabels = {
  score: '综合分',
  distance: '距离最近',
  price: '价格从低到高',
  rating: '评分',
  late: '营业到最晚',
  heritage: '最老最地道',
};
export const sourceLabels = { official: '官方资料', phone: '电话核验', platform: '平台资料', ugc: '用户内容' };
export const fieldLabels = {
  hours: '营业时间',
  price: '价格',
  address: '地址',
  other: '其他',
  allergens: '过敏原',
  quality: '品质',
  distance: '距离',
  value: '性价比',
  heritage: '传承',
  night: '夜间适配',
  hotel: '酒店关联',
};
export const relationLabels = {
  serves: '招牌菜',
  located_in: '所属片区',
  near_hotel: '邻近酒店',
  night_partner: '夜宵联动',
};

let toastTimer;

export function node(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text !== undefined && text !== null) el.textContent = String(text);
  return el;
}

// 统一的线性图标集：16px 网格、1.5 描边、跟随 currentColor。
// `fill: true` 的片段用当前色填充（目前只有品牌月牙）。
const ICONS = {
  brand: [
    { d: 'M7.12 1.21A5.2 5.2 0 1 0 12.44 7.70A4.2 4.2 0 0 1 7.12 1.21Z', fill: true },
    { d: 'M2.5 12.6c1-.8 2-.8 3 0s2 .8 3 0 2-.8 3 0' },
  ],
  map: [{ circle: [8, 8, 5.8] }, { d: 'M10.6 5.4 9.2 9.2 5.4 10.6 6.8 6.8Z' }],
  bed: [{ d: 'M2 4.5v8M2 9h12M14 12.5V9a2 2 0 0 0-2-2H7v2' }],
  route: [
    { circle: [3.6, 12.4, 1.5] },
    { circle: [12.4, 3.6, 1.5] },
    { d: 'M3.6 10.9V8.6a2 2 0 0 1 2-2h4.8a2 2 0 0 0 2-2' },
  ],
  target: [
    { circle: [8, 8, 5.4] },
    { circle: [8, 8, 1.7] },
    { d: 'M8 1.2v2.2M8 12.6v2.2M1.2 8h2.2M12.6 8h2.2' },
  ],
  reset: [{ d: 'M3 8a5 5 0 1 0 1.6-3.7M3 2.8v3.2h3.2' }],
  clock: [{ circle: [8, 8, 5.8] }, { d: 'M8 4.6V8l2.4 1.6' }],
  sliders: [
    { d: 'M2.5 5h2M7.8 5h5.7M2.5 11h5.7M11.8 11h1.7' },
    { circle: [6.2, 5, 1.7] },
    { circle: [9.8, 11, 1.7] },
  ],
  refresh: [{ d: 'M13 8a5 5 0 1 1-1.6-3.7M13 2.8v3.2H9.8' }],
  check: [{ d: 'M3.4 8.6 6.4 11.6 12.6 4.8' }],
  arrowLeft: [{ d: 'M12.6 8H3.4M7 4.4 3.4 8 7 11.6' }],
  close: [{ d: 'M4 4l8 8M12 4l-8 8' }],
  evidence: [{ d: 'M4 2.5h5.4L12.5 5.6v7.9H4zM12.5 5.6H9.4V2.5M6 8.6h4M6 11h4' }],
  copy: [{ d: 'M5.5 5.5h7v8h-7zM3 10.5v-7h7' }],
  link: [
    { d: 'M6.7 8.7a3.3 3.3 0 0 0 5 .4l2-2a3.3 3.3 0 0 0-4.7-4.7L7.9 3.5' },
    { d: 'M9.3 7.3a3.3 3.3 0 0 0-5-.4l-2 2a3.3 3.3 0 0 0 4.7 4.7l1.1-1.1' },
  ],
  info: [{ circle: [8, 8, 5.8] }, { d: 'M8 7.3v3.6M8 5v.1' }],
  external: [{ d: 'M9.2 3.4h3.4v3.4M12.6 3.4 7.2 8.8M10.6 8.6v4H3.4V5.4h4' }],
};

export function icon(name, className = 'ui-icon') {
  const svg = svgEl('svg', {
    class: className,
    viewBox: '0 0 16 16',
    fill: 'none',
    stroke: 'currentColor',
    'stroke-width': 1.5,
    'stroke-linecap': 'round',
    'stroke-linejoin': 'round',
    'aria-hidden': 'true',
  });
  (ICONS[name] || []).forEach((part) => {
    if (part.circle) {
      const [cx, cy, r] = part.circle;
      svg.append(svgEl('circle', { cx, cy, r }));
      return;
    }
    svg.append(svgEl('path', part.fill ? { d: part.d, fill: 'currentColor', stroke: 'none' } : { d: part.d }));
  });
  return svg;
}

export function button(text, className, action, iconName) {
  const el = node('button', className);
  if (iconName) {
    el.append(icon(iconName), node('span', 'btn-label', text));
  } else {
    el.textContent = String(text);
  }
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

export function localInputMinute(value) {
  return localInput(value).slice(0, 16);
}

export function nowMinuteInput() {
  return localInputMinute(new Date());
}

// 默认出发时间 = 当前北京时间向上取整到下一分钟，保证默认值永远不早于现在。
export function nextMinuteInput() {
  const next = new Date(Math.floor(Date.now() / 60000) * 60000 + 60000);
  return localInputMinute(next);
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
  if (retry) {
    const action = button('重新加载', 'btn btn-ghost', retry);
    action.append(
      svgEl('svg', { class: 'ui-icon', viewBox: '0 0 16 16', fill: 'none', stroke: 'currentColor', 'stroke-width': 1.5, 'aria-hidden': 'true' }),
      svgEl('path', { d: 'M3 8h10M9 4l4 4-4 4' }),
    );
    box.append(action);
  }
  container.replaceChildren(box);
}

export function loadingPanel(container) {
  container.replaceChildren(append(node('div', 'state-panel'), node('div', 'spinner'), node('p', '', '正在整理今晚的线索…')));
}
