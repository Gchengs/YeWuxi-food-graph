'use strict';
// Dependency-free contract & module checks. This DOM fixture is not a browser E2E test.
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');

const root = path.resolve(__dirname, '..');
const webDir = path.join(root, 'web');
const html = fs.readFileSync(path.join(webDir, 'index.html'), 'utf8');
const css = fs.readFileSync(path.join(webDir, 'styles.css'), 'utf8');

const jsFiles = [
  path.join(webDir, 'js', 'dom.js'),
  path.join(webDir, 'js', 'api.js'),
  path.join(webDir, 'js', 'wheel.js'),
  path.join(webDir, 'js', 'welcome.js'),
  path.join(webDir, 'js', 'map.js'),
  path.join(webDir, 'js', 'render.js'),
  path.join(webDir, 'js', 'dialogs.js'),
  path.join(webDir, 'app.js'),
];

const sources = jsFiles.map((filePath) => ({
  filePath,
  rel: path.relative(webDir, filePath).replace(/\\/g, '/'),
  code: fs.readFileSync(filePath, 'utf8'),
}));

// 1. HTML IDs, ARIA links, theme-color, and CSS coverage
const ids = [...html.matchAll(/\bid="([^"]+)"/g)].map((m) => m[1]);
assert.equal(new Set(ids).size, ids.length, 'Duplicate HTML ids');
for (const [, targetId] of html.matchAll(/\baria-labelledby="([^"]+)"/g)) {
  assert.ok(ids.includes(targetId), `Missing aria-labelledby target #${targetId}`);
}
for (const [, targetId] of html.matchAll(/\baria-controls="([^"]+)"/g)) {
  assert.ok(ids.includes(targetId), `Missing aria-controls target #${targetId}`);
}
const themeMatch = html.match(/name="theme-color"\s+content="([^"]+)"/);
assert.ok(themeMatch, 'Missing meta theme-color');
assert.ok(css.includes(`--bg: ${themeMatch[1]}`), `CSS --bg does not match theme-color ${themeMatch[1]}`);
for (const requiredClass of ['.hero-action', '.area-chip', '.map-marker', '.graph-svg', '.pending-item', '.hg-book', '.booked-banner']) {
  assert.ok(css.includes(requiredClass), `Missing CSS rule for ${requiredClass}`);
}
assert.match(html, /id="atFilter"[^>]*step="1"/);

// 2. Static JS security, IDs, and import resolution
for (const { filePath, rel, code } of sources) {
  assert.ok(!/innerHTML|outerHTML|insertAdjacentHTML|document\.write\(/.test(code), `Unsafe HTML sink in ${rel}`);
  const withoutSvgNs = code.replace(/http:\/\/www\.w3\.org\/2000\/svg/g, '');
  assert.ok(!/https?:\/\//.test(withoutSvgNs), `Unexpected external URL in ${rel}`);
  for (const [, id] of code.matchAll(/\$\('([^']+)'\)/g)) {
    assert.ok(ids.includes(id), `Missing #${id} referenced in ${rel}`);
  }
  for (const [, spec] of code.matchAll(/from\s+['"](\.[^'"]+)['"]/g)) {
    const resolved = path.resolve(path.dirname(filePath), spec);
    assert.ok(fs.existsSync(resolved), `Broken ES module import ${spec} in ${rel}`);
  }
}

// 3. VM runtime smoke check combining all ES modules cleanly
class Element {
  constructor() {
    this.value = '';
    this.textContent = '';
    this.children = [];
    this.options = [];
    this.checked = false;
    this.validity = { valid: true };
    this.classList = { toggle() {}, add() {}, remove() {} };
    this.style = {};
    this.dataset = {};
    this.events = {};
    this.attributes = {};
  }
  set selectedIndex(i) {
    this.value = this.options[i]?.value || '';
  }
  addEventListener(type, fn) {
    this.events[type] = fn;
  }
  append(...children) {
    this.children.push(...children);
  }
  replaceChildren(...children) {
    this.children = children;
  }
  setAttribute(k, v) {
    this.attributes[k] = String(v);
  }
  focus() {}
}

const elements = Object.fromEntries(ids.map((id) => [id, new Element()]));
for (const [id, values] of Object.entries({
  hotelFilter: ['H01', 'H02'],
  areaFilter: ['', 'A01'],
  categoryFilter: ['', '馄饨'],
  durationFilter: ['30', '60', '90', '120'],
})) {
  elements[id].options = values.map((value) => ({ value }));
}
const avoid = ['seafood', 'peanut', 'milk', 'egg'].map((value) => Object.assign(new Element(), { value }));
const responses = [];
const context = vm.createContext({
  console,
  URL,
  URLSearchParams,
  Intl,
  Date,
  Number,
  String,
  Math,
  Object,
  Array,
  Promise,
  setTimeout: () => 1,
  clearTimeout() {},
  document: {
    getElementById: (id) => elements[id],
    createElement: () => new Element(),
    createElementNS: () => new Element(),
    querySelectorAll: (s) => (s === '.avoid' ? avoid : s === '.avoid:checked' ? avoid.filter((e) => e.checked) : []),
  },
  window: { addEventListener() {} },
  location: { href: 'http://localhost:8000/', search: '' },
  history: { replaceState() {} },
  localStorage: {
    store: {},
    getItem(key) {
      return Object.prototype.hasOwnProperty.call(this.store, key) ? this.store[key] : null;
    },
    setItem(key, value) {
      this.store[key] = String(value);
    },
    removeItem(key) {
      delete this.store[key];
    },
  },
  Option: function (text, value) {
    return { text, value };
  },
  fetch: async (url) => {
    responses.push(url);
    return { ok: true, json: async () => ({ items: [], route: null, nodes: [], edges: [] }) };
  },
});

const stripModuleSyntax = (src) =>
  src
    .replace(/^\s*['"]use strict['"];\s*/m, '')
    .replace(/^import\s+[\s\S]*?from\s+['"][^'"]+['"];\s*$/gm, '')
    .replace(/^export\s+(?=(async\s+)?function|const|let|class)/gm, '')
    .replace(/\binit\(\);\s*$/, '');

const combined = "'use strict';\n" + sources.map((s) => stripModuleSyntax(s.code)).join('\n');
vm.runInContext(combined, context);
const run = (code) => vm.runInContext(code, context);

assert.equal(
  elements.askSuggestions.children.filter((el) => el.className === 'ask-suggestion').length,
  5,
  'Ask suggestions should render five items',
);

run("state.bootstrap = {demo_at:'2026-11-23T22:30:00+08:00',areas:[],hotels:[],shops:[]}; restoreFilters();");
for (const [input, expected] of [
  ['2026-11-23T22:30', '2026-11-23T22:30:00+08:00'],
  ['2026-11-23T22:30:37', '2026-11-23T22:30:37+08:00'],
  ['', ''],
]) {
  elements.atFilter.value = input;
  assert.equal(run('inputAt()'), expected);
}
assert.equal(run("localInput('2026-11-23T14:30:37Z')"), '2026-11-23T22:30:37');
context.location.search = '?hotel_id=H02&area_id=A01&budget=999&max_walk_minutes=50&duration=90&avoid=milk&at=2026-11-23T14%3A30%3A37Z';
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
assert.equal(avoid.some((el) => el.checked), false);

const deepText = (el) => [el.textContent || '', ...(el.children || []).map(deepText)].join('');

run("saveBookedHotel({id:'H02',name:'测试酒店',area_name:'B'})");
assert.equal(run("readBookedHotel().id"), 'H02', 'Booked hotel should persist to localStorage');
assert.equal(elements.hotelFilter.value, 'H02', 'Booked hotel should become the route anchor');
assert.ok(deepText(elements.bookedBanner).includes('已订酒店：测试酒店'), 'Route banner should show the booked hotel name');
context.location.search = '?hotel_id=H01';
elements.hotelFilter.value = 'H01';
run('applyBookedHotelSelection()');
assert.equal(elements.hotelFilter.value, 'H01', 'Explicit hotel_id should win over booked memory');
context.location.search = '';
run('saveBookedHotel(null)');
assert.equal(run('readBookedHotel()'), null, 'Cancelling should clear booked hotel memory');
assert.equal(elements.bookedBanner.children.length, 0, 'Cancelling should clear the route banner');

run("renderHotelGallery({hotels:[{id:'H01',name:'甲酒店',area_id:'A',area_name:'A区',address:'地址',price_min:100,price_max:200,price_date:'2026-12-01',nearby_total:1,nearby:[]}],observed_at:'2026-12-01',disclaimer:''}, '')");
const bookBtn = elements.hotelGallery.children[0].children
  .flatMap((el) => el.children || [])
  .find((el) => el.className === 'text-btn hg-book');
assert.equal(deepText(bookBtn), '我已订这家', 'Hotel card should offer a booked-hotel action');
bookBtn.events.click();
assert.equal(run('readBookedHotel().id'), 'H01', 'Hotel card action should save the booked hotel');
assert.equal(elements.hotelFilter.value, 'H01', 'Hotel card action should anchor the route to that hotel');
run('saveBookedHotel(null)');

const attack = '<img src=x onerror=alert(1)>';
context.attack = attack;
assert.equal(run("node('p', '', attack).textContent"), attack);
run("state.bootstrap.shops = [{id:'B1',name:'B',data_level:'B',area_id:'A01',lng:120,lat:31},{id:'C1',name:'C',data_level:'C',lng:121,lat:32}]; renderMap(() => {});");
assert.equal(elements.mapPoints.children.length, 2, 'Map must show every in-scope shop, B and C alike');
assert.deepEqual(elements.mapPoints.children.map((el) => el.textContent), ['', ''], 'Non-candidate shops render as unlabeled dots');

const graphSection = run("renderGraphSection({nodes:[{id:'S01',name:'一碗馄饨',type:'shop'},{id:'D01',name:'鲜肉馄饨',type:'dish'}],edges:[{source:'S01',target:'D01',type:'serves',evidence_ids:['E01']}]}, 'S01', () => {})");
assert.ok(graphSection.children.length >= 2, 'Graph section should render SVG and list');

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
  console.log('Frontend checks passed: ES modules, ARIA/CSS sync, XSS sinks, datetime, URL defaults, map B/C, graph SVG, hotel limit/area, empty-input guard.');
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
