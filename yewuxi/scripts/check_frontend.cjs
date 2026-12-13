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
  path.join(webDir, 'js', 'charts.js'),
  path.join(webDir, 'js', 'chat.js'),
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
for (const requiredClass of ['.hero-action', '.area-chip', '.map-marker', '.graph-svg', '.pending-item', '.shop-detail', '.map-check', '.nav-line']) {
  assert.ok(css.includes(requiredClass), `Missing CSS rule for ${requiredClass}`);
}
// 手动定位时标记不得拦截点击，且移动端标记与触控热区必须缩小
assert.ok(css.includes('#map[data-locate="manual"] .map-point'), 'Manual locate must disable marker pointer events');
assert.ok(/@media \(max-width: 820px\)[\s\S]*?\.map-point \{[^}]*width: 22px/.test(css), 'Mobile markers must shrink to 22px');
assert.ok(/@media \(max-width: 420px\)[\s\S]*?\.map-point \{[^}]*width: 20px/.test(css), 'Small-phone markers must shrink to 20px');
assert.match(html, /id="atFilter"[^>]*step="1"/);
// 单一页面视图：酒店卡与夜间路线不再另开页面；顶部导航只在「找店 / 问一句 / 数据与边界」之间切。
assert.ok(!/tab-panel|id="hotelPanel"|id="routePanel"|class="tabs"/.test(html), 'Hotel/route must not have standalone panels');
assert.deepEqual(
  [...new Set([...html.matchAll(/data-view="([^"]+)"/g)].map((m) => m[1]))].sort(),
  ['ask', 'data', 'explore'],
  'Top nav must expose exactly the three views',
);
assert.deepEqual(
  [...new Set([...html.matchAll(/data-view-panel="([^"]+)"/g)].map((m) => m[1]))].sort(),
  ['ask', 'data', 'explore'],
  'Every nav view needs a matching panel',
);
assert.ok(html.includes('id="chatLog"') && html.includes('id="askChips"'), 'Chat view must keep a log and example chips');
assert.ok(html.includes('id="chatFilterChips"'), 'Chat side must show the live filter state instead of a blank panel');
assert.ok(html.includes('id="budgetWheel"') && html.includes('id="walkWheel"') && html.includes('id="avoidGroup"'),
  'The structured filter card must stay intact');
for (const requiredClass of ['.topnav-tab', '.chat-panel', '.chat-msg', '.chat-bubble', '.ask-chips', '.trust-tile', '.chat-filter-chips', '.chart-card', '.chart-svg']) {
  assert.ok(css.includes(requiredClass), `Missing CSS rule for ${requiredClass}`);
}
assert.ok(html.includes('id="shopDetail"') && html.includes('id="mapCheck"'), 'Detail panel and drift self-check must exist');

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
    this.parentNode = null;
  }
  set selectedIndex(i) {
    this.value = this.options[i]?.value || '';
  }
  addEventListener(type, fn) {
    this.events[type] = fn;
  }
  append(...children) {
    children.forEach((child) => {
      child.parentNode = this;
    });
    this.children.push(...children);
  }
  replaceChildren(...children) {
    this.children = [];
    this.append(...children);
  }
  remove() {
    const parent = this.parentNode;
    if (!parent) return;
    const index = parent.children.indexOf(this);
    if (index >= 0) parent.children.splice(index, 1);
    this.parentNode = null;
  }
  // 只支持类选择器：够覆盖对话气泡与标记撤回这两处用法。
  querySelector(selector) {
    if (!selector.startsWith('.')) return undefined;
    return this.children.find((child) => child.className === selector.slice(1));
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
  7,
  'Ask suggestions should render every ASK_SUGGESTIONS entry (currently 7)',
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
assert.equal(avoid.some((el) => el.checked), false);

const deepText = (el) => [el.textContent || '', ...(el.children || []).map(deepText)].join('');

// 排序结果只允许营业中的店：排序卡片渲染层不得再出现「已打烊 / 证据过期」。
// 符合条件但此刻去不了的店必须单独成块（unavailable-*），不混进排序结果。
const renderCode = sources.find((s) => s.rel === 'js/render.js').code;
const sortedCardCode = renderCode.slice(
  renderCode.indexOf('function resultCard'),
  renderCode.indexOf('export function renderResults'),
);
assert.ok(sortedCardCode.length > 0, 'Sorted card renderer must exist');
assert.ok(!/已打烊|status-badge closed|status-badge stale/.test(sortedCardCode), 'Sorted list must not render closed or stale shops');
assert.ok(/unavailable-block|renderUnavailable/.test(renderCode), 'Unavailable shops must be rendered in their own block');
// 标记不得再做像素偏移：缩放时必须钉在真实地理坐标上。
const mapCode = sources.find((s) => s.rel === 'js/map.js').code;
assert.ok(!/style\.translate|spreadOverlaps/.test(mapCode), 'Markers must not be offset from their geographic anchor');
assert.ok(/iconAnchor: \[size \/ 2, size \/ 2\]/.test(mapCode), 'Marker anchor must stay at the icon centre');

const attack = '<img src=x onerror=alert(1)>';
context.attack = attack;
assert.equal(run("node('p', '', attack).textContent"), attack);
run("state.bootstrap = {demo_at:'2026-11-23T22:30:00+08:00',areas:[],hotels:[],shops:[]}; state.bootstrap.shops = [{id:'B1',name:'B',data_level:'B',area_id:'A01',lng:120,lat:31},{id:'C1',name:'C',data_level:'C',lng:121,lat:32}]; renderMap(() => {});");
assert.equal(elements.mapPoints.children.length, 2, 'Map must show every in-scope shop, B and C alike');
assert.deepEqual(elements.mapPoints.children.map((el) => el.textContent), ['', ''], 'Non-candidate shops render as unlabeled dots');

const graphSection = run("renderGraphSection({nodes:[{id:'S01',name:'一碗馄饨',type:'shop'},{id:'D01',name:'鲜肉馄饨',type:'dish'}],edges:[{source:'S01',target:'D01',type:'serves',evidence_ids:['E01']}]}, 'S01', () => {})");
assert.ok(graphSection.children.length >= 2, 'Graph section should render SVG and list');

// 店铺介绍面板：点卡片后必须给出到店与回酒店两段估算。
const detailItem = {
  shop: { id: 'S01', name: '一碗馄饨', area_id: 'A01', address: '地址', category: '馄饨', avg_price: 20, hours_label: '18:00-23:00', signature_dishes: ['鲜肉馄饨'], seating: true, spicy: false, allergens: [], heritage_years: 20 },
  score: 72.5,
  score_breakdown: { quality: 0.8, distance: 0.6, value: 0.7, heritage: 0.5, night: 0.4, hotel: 0.9 },
  walk_minutes: 8,
  estimated_walk_m: 560,
  arrival_at: '2026-11-23T22:38:00+08:00',
  return_to_hotel: { walk_minutes: 9, estimated_walk_m: 630 },
  reasons: ['估算步行 8 分钟'],
};
context.detailItem = detailItem;
run('renderShopDetail(detailItem, {originName:"我的位置", hotelName:"甲酒店"});');
const detailText = deepText(elements.shopDetail);
assert.ok(detailText.includes('一碗馄饨') && detailText.includes('酒店关联'), 'Detail panel must show shop intro and hotel factor');
assert.ok(detailText.includes('返程') && detailText.includes('甲酒店'), 'Detail panel must show the way back to the hotel');
run('renderShopDetail(null);');
assert.ok(deepText(elements.shopDetail).includes('点任意店铺卡片'), 'Detail panel must fall back to a placeholder');

// 对话记录：问句与答案都落进气泡，答案必须带上系统假设与降级说明；被掐掉的旧问答整对撤回。
run('resetChat(); appendBotMessage(chatGreeting());');
assert.equal(elements.chatLog.children.length, 1, 'Chat log must open with one greeting bubble');
context.askedBubble = run("appendUserMessage('住清名桥，22:30');");
context.pendingBubble = run('appendBotMessage([typingNode()]);');
assert.equal(elements.chatLog.children.length, 3, 'Each question must add a user bubble and an answer slot');
context.answerNodes = run("askAnswerNodes({answer:'已按这句话更新筛选。', llm:{enabled:false}, query:{}, intent:{method:'rule', assumed:{budget:'default'}}, degraded_reason:'no_slot_recognized'})");
const answerText = deepText({ textContent: '', children: context.answerNodes });
assert.ok(answerText.includes('已按这句话更新筛选。'), 'Answer bubble must keep the answer text');
assert.ok(answerText.includes('系统默认') && answerText.includes('预算'), 'Assumed slots must stay visible in the chat answer');
assert.ok(answerText.includes('没有识别到筛选条件'), 'Degraded reason must stay visible in the chat answer');
context.answerBubble = run('updateMessage(pendingBubble, answerNodes);');
run('renderAskActions("recommend", answerBubble);');
assert.ok(deepText(context.answerBubble).includes('回到今晚找店'), 'Answer must offer a way back to the list and map');
run('removeMessage(askedBubble); removeMessage(pendingBubble);');
assert.equal(elements.chatLog.children.length, 1, 'Aborted question and answer must be withdrawn together');

// 图表口径：酒店覆盖只数 A 级且在半径内，价格分档与品类排序必须可复算。
context.coverage = run("hotelCoverage([{id:'H1',name:'甲酒店',lng:120.3,lat:31.55}], [{id:'S1',name:'近店',data_level:'A',lng:120.3005,lat:31.55},{id:'S2',name:'远店',data_level:'A',lng:120.32,lat:31.55},{id:'S3',name:'B店',data_level:'B',lng:120.3002,lat:31.55}], 800)");
assert.equal(context.coverage[0].count, 1, 'Coverage must count only A-level shops inside the radius');
const buckets = run("priceBuckets([{avg_price:18,data_level:'A'},{avg_price:18,data_level:'B'},{avg_price:90,data_level:'A'},{avg_price:0,data_level:'A'}])");
assert.equal(JSON.stringify(buckets.map((b) => b.total)), '[2,0,0,0,1,0]', 'Price buckets must be mutually exclusive and cover every shop');
assert.deepEqual(buckets[0].a, 1, 'Price buckets must split A and B levels');
const categories = run("categoryRows([{category:'面食',data_level:'A'},{category:'面食',data_level:'B'},{category:'火锅店',data_level:'A'}], 8)");
assert.equal(categories[0].name, '面食', 'Category rows must sort by total desc');
assert.equal(categories[0].total, 2, 'Category rows must count every level');
assert.equal(run('median([10, 30, 20])'), 20, 'Median must sort before picking');

(async () => {
  elements.areaFilter.value = 'A01';
  await run('refresh()');
  assert.equal(new URL(responses[0], 'http://localhost').searchParams.get('limit'), '50');
  assert.equal(new URL(responses[0], 'http://localhost').searchParams.get('area_id'), 'A01');
  assert.equal(new URL(responses[0], 'http://localhost').searchParams.get('at'), '2026-11-23T22:30:00+08:00');
  assert.ok(!responses.some((url) => url.startsWith('/api/hotels/') || url.startsWith('/api/routes')),
    'Single view must not request hotel cards or standalone routes');
  const count = responses.length;
  elements.atFilter.value = '';
  await run('refresh()');
  assert.equal(responses.length, count, 'Empty datetime must not issue a request');
  console.log('Frontend checks passed: single view, open-only ranking, no marker offsets, detail + navigation, ARIA/CSS sync, XSS sinks, datetime, URL defaults, map B/C, graph SVG, empty-input guard.');
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
