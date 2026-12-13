'use strict';

// 顶部导航与对话视图：只管「哪一块可见」和「消息怎么落进对话记录」，
// 问句怎么解析、答案怎么生成仍然在 app.js 与后端，这里不做任何业务判断。

import { $, node } from './dom.js';

const VIEW_NAMES = ['explore', 'ask', 'data'];
let activeView = 'explore';
let viewHandler = null;

function scrollChatToEnd() {
  const log = $('chatLog');
  if (log) log.scrollTop = log.scrollHeight || 0;
}

export function scrollChat() {
  scrollChatToEnd();
}

export function currentView() {
  return activeView;
}

export function switchView(name, options = {}) {
  if (!VIEW_NAMES.includes(name)) return;
  activeView = name;
  document.querySelectorAll('[data-view]').forEach((el) => {
    const on = el.dataset?.view === name;
    el.classList?.toggle('is-active', on);
    // 只有导航按钮报当前页；品牌链接只是「回首页」的入口。
    if (el.tagName === 'BUTTON') el.setAttribute('aria-current', on ? 'page' : 'false');
  });
  document.querySelectorAll('[data-view-panel]').forEach((panel) => {
    panel.hidden = panel.dataset?.viewPanel !== name;
  });
  if (!options.silent) viewHandler?.(name);
}

// 导航在数据加载前就绑好：加载中点「问一句」不会报错，视图切换等数据到位后自然可见。
export function initNav(handlers = {}) {
  viewHandler = handlers.onView || null;
  document.querySelectorAll('[data-view]').forEach((el) => {
    el.addEventListener('click', (event) => {
      event.preventDefault();
      switchView(el.dataset?.view);
    });
  });
  switchView(handlers.initial || 'explore', { silent: true });
}

function message(role, children) {
  const wrap = node('div', `chat-msg is-${role}`);
  const avatar = node('span', 'chat-avatar', role === 'user' ? '你' : '锡');
  avatar.setAttribute('aria-hidden', 'true');
  const bubble = node('div', 'chat-bubble');
  (Array.isArray(children) ? children : [children]).filter(Boolean).forEach((child) => bubble.append(child));
  wrap.append(avatar, bubble);
  return wrap;
}

function push(wrap) {
  const log = $('chatLog');
  if (!log) return wrap;
  log.append(wrap);
  scrollChatToEnd();
  return wrap;
}

export function appendUserMessage(text) {
  return push(message('user', [node('p', 'chat-text', text)]));
}

// 先落一个「正在理解」的占位气泡，答案回来后原地替换：对话记录里不会留下空档。
export function appendBotMessage(children) {
  return push(message('bot', children));
}

export function updateMessage(wrap, children) {
  const bubble = wrap?.querySelector?.('.chat-bubble');
  if (!bubble) return null;
  bubble.replaceChildren(...(Array.isArray(children) ? children : [children]).filter(Boolean));
  scrollChatToEnd();
  return bubble;
}

export function removeMessage(wrap) {
  wrap?.remove?.();
}

// 清空对话只清记录，不动已经写回筛选的条件：列表与地图上的结果仍然成立。
export function resetChat() {
  const log = $('chatLog');
  if (!log) return;
  log.replaceChildren();
  scrollChatToEnd();
}

export function typingNode(text = '正在理解这句话') {
  const wrap = node('p', 'chat-typing');
  wrap.setAttribute('aria-label', text);
  wrap.append(node('span', 'visually-hidden', text));
  for (let index = 0; index < 3; index += 1) {
    const dot = node('i', '');
    dot.setAttribute('aria-hidden', 'true');
    wrap.append(dot);
  }
  return wrap;
}
