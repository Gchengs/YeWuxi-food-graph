'use strict';
// Dependency-free contract smoke checks. This DOM fixture is not a browser E2E test.
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const root = path.resolve(__dirname, '..');
const source = fs.readFileSync(path.join(root, 'web/app.js'), 'utf8');
const html = fs.readFileSync(path.join(root, 'web/index.html'), 'utf8');
const ids = [...html.matchAll(/\bid="([^"]+)"/g)].map((m) => m[1]);
assert.equal(new Set(ids).size, ids.length, 'Duplicate HTML ids');
for (const [, id] of source.matchAll(/\$\('([^']+)'\)/g)) assert.ok(ids.includes(id), `Missing #${id}`);
assert.ok(!/innerHTML|outerHTML|insertAdjacentHTML|document\.write\(/.test(source), 'Unsafe HTML sink');
assert.match(html, /id="atFilter"[^>]*step="1"/);
class Element {
  constructor() { this.value = ''; this.textContent = ''; this.children = []; this.options = []; this.checked = false; this.validity = { valid: true }; this.classList = { toggle() {}, add() {}, remove() {} }; this.style = {}; this.dataset = {}; this.events = {}; }
  set selectedIndex(i) { this.value = this.options[i]?.value || ''; }
  addEventListener(type, fn) { this.events[type] = fn; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute() {}
  focus() {}
}
const elements = Object.fromEntries(ids.map((id) => [id, new Element()]));
for (const [id, values] of Object.entries({ hotelFilter: ['H01', 'H02'], areaFilter: ['', 'A01'], categoryFilter: ['', '馄饨'], durationFilter: ['30', '60', '90', '120'] })) elements[id].options = values.map((value) => ({ value }));
const avoid = ['seafood', 'peanut', 'milk', 'egg'].map((value) => Object.assign(new Element(), { value }));
const responses = [];
const context = vm.createContext({ console, URL, URLSearchParams, Intl, Date, Number, String, setTimeout: () => 1, clearTimeout() {},
  document: { getElementById: (id) => elements[id], createElement: () => new Element(), querySelectorAll: (s) => s === '.avoid' ? avoid : s === '.avoid:checked' ? avoid.filter((e) => e.checked) : [] },
  window: { addEventListener() {} }, location: { href: 'http://localhost:8000/', search: '' }, history: { replaceState() {} },
  Option: function(text, value) { return { text, value }; },
  fetch: async (url) => { responses.push(url); return { ok: true, json: async () => ({ items: [], route: null }) }; }
});
// Suppress network boot, retain all real event bindings and implementation functions.
vm.runInContext(source.replace(/\binit\(\);\s*$/, ''), context);
const run = (code) => vm.runInContext(code, context);
run("state.bootstrap = {demo_at:'2026-11-23T22:30:00+08:00',areas:[],hotels:[],shops:[]}; restoreFilters();");
for (const [input, expected] of [['2026-11-23T22:30', '2026-11-23T22:30:00+08:00'], ['2026-11-23T22:30:37', '2026-11-23T22:30:37+08:00'], ['', '']]) {
  elements.atFilter.value = input;
  assert.equal(run('inputAt()'), expected);
}
assert.equal(run("localInput('2026-11-23T14:30:37Z')"), '2026-11-23T22:30:37');
context.location.search = '?hotel_id=H02&area_id=A01&budget=999&max_walk_minutes=50&duration=90&family=true&avoid=milk&at=2026-11-23T14%3A30%3A37Z';
run('restoreFilters()');
assert.equal(elements.hotelFilter.value, 'H02');
assert.equal(elements.atFilter.value, '2026-11-23T22:30:37');
context.location.search = '';
run('restoreFilters()');
assert.equal(elements.hotelFilter.value, 'H01');
assert.equal(elements.areaFilter.value, '');
assert.equal(elements.budgetFilter.value, '40');
assert.equal(elements.budgetFilter.max, '200');
assert.equal(elements.walkFilter.value, '15');
assert.equal(elements.durationFilter.value, '60');
assert.equal(elements.familyFilter.checked, false);
assert.equal(avoid.some((el) => el.checked), false);
const attack = '<img src=x onerror=alert(1)>';
context.attack = attack;
assert.equal(run("node('p', '', attack).textContent"), attack);
run("state.bootstrap.shops = [{id:'B1',name:'B',data_level:'B',area_id:'A01',lng:120,lat:31},{id:'C1',name:'C',data_level:'C',lng:121,lat:32}]; renderMap();");
assert.equal(elements.mapPoints.children.length, 1);
assert.equal(elements.mapPoints.children[0].textContent, 'B');
(async () => {
  elements.areaFilter.value = 'A01';
  await run('refresh()');
  const hotel = new URL(responses.find((url) => url.startsWith('/api/hotels/')), 'http://localhost:8000');
  assert.equal(hotel.searchParams.get('limit'), '3');
  assert.equal(hotel.searchParams.get('area_id'), 'A01');
  assert.equal(hotel.searchParams.get('at'), '2026-11-23T22:30:00+08:00');
  assert.equal(new URL(responses[0], 'http://localhost').searchParams.get('limit'), '50');
  const count = responses.length;
  elements.atFilter.value = '';
  await run('refresh()');
  assert.equal(responses.length, count, 'Empty datetime must not issue a request');
  console.log('Frontend checks passed: IDs, XSS text sinks, datetime, URL defaults, map B/C, hotel limit/area, empty-input guard.');
})().catch((error) => { console.error(error); process.exitCode = 1; });
