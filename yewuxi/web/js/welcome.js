'use strict';

// 欢迎引导：全屏品牌视觉 → 核心内容分层入场 → 3 秒未点击自动消融进入选择界面。
// 时间线只改 #welcome 上的状态类，动画本身全部交给 CSS；脚本没跑起来时由
// styles.css 里的 welcome-failsafe 兜底让出画面。

import { $ } from './dom.js';

const BRAND_MS = 1500; // 品牌视觉独唱时长
const CORE_MS = 900; // 核心内容入场完成时长
const AUTO_MS = 3000; // 按钮可点后，未点击自动进入的等待时长
const LEAVE_MS = 720; // 消融时长，与 .welcome.is-leaving 的过渡一致

let timers = [];

function later(fn, ms) {
  const id = setTimeout(fn, ms);
  timers.push(id);
  return id;
}

function clearTimers() {
  timers.forEach(clearTimeout);
  timers = [];
}

export function initWelcome() {
  const root = $('welcome');
  const action = $('welcomeAction');
  const main = $('main');
  if (!root || !action) return;

  const docEl = document.documentElement;
  root.classList.add('is-live');
  docEl?.classList.add('has-welcome');
  let leaving = false;

  const leave = (jump) => {
    if (leaving) return;
    leaving = true;
    clearTimers();
    root.classList.remove('is-counting');
    root.classList.add('is-leaving');
    document.activeElement?.blur?.();
    later(() => {
      root.hidden = true;
      docEl?.classList.remove('has-welcome');
      main?.classList.add('is-revealing');
      if (jump) $('filterTitle')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }, LEAVE_MS);
  };

  action.addEventListener('click', (event) => {
    event.preventDefault();
    leave(true);
  });

  // 键盘用户可以直接跳过，不必等 3 秒。
  window.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') leave(false);
  });

  later(() => root.classList.add('is-core'), BRAND_MS);
  later(() => {
    root.classList.add('is-counting');
    later(() => leave(false), AUTO_MS);
  }, BRAND_MS + CORE_MS);
}
