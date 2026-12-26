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
assert.match(html, /id="atFilter"[^>]*step="60"/);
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
assert.ok(html.includes('id="budgetWheel"') && html.includes('id="walkWheel"') && html.includes('id="avoidGroup"'),
  'The structured filters must stay intact');
for (const requiredClass of ['.topnav-tab', '.chat-panel', '.chat-msg', '.chat-bubble', '.ask-chips', '.trust-tile', '.chart-card', '.chart-svg', '.search-panel', '.content-grid']) {
  assert.ok(css.includes(requiredClass), `Missing CSS rule for ${requiredClass}`);
}
assert.ok(html.includes('id="shopDetail"') && html.includes('id="mapCheck"'), 'Detail panel and drift self-check must exist');
// 顶部导航顺序：问一句第一、今晚找店第二、数据可视化第三；默认进入问一句视图。
const navHtml = html.slice(html.indexOf('<nav class="topnav"'), html.indexOf('</nav>'));
assert.deepEqual([...navHtml.matchAll(/data-view="([^"]+)"/g)].map((m) => m[1]), ['ask', 'explore', 'data'],
  'Top nav must order 问一句 first and 今晚找店 second');
assert.ok(/data-view="ask"[^>]*aria-current="page"/.test(navHtml), '问一句 must be the default active view');
assert.ok(/data-view-panel="explore" hidden/.test(html) && !/data-view-panel="ask"[^>]*hidden/.test(html),
  'Ask view must be visible by default and explore hidden');

// 今晚找店：不再放筛选器；地图左侧 + 店铺列表（含详情/放宽/空态）右侧，沿用历史右侧布局。
assert.ok(!/class="filter-card"/.test(html), 'Standalone filter card must stay removed');
const exploreStart = html.indexOf('data-view-panel="explore"');
const askStart = html.indexOf('data-view-panel="ask"');
const exploreHtml = html.slice(exploreStart, askStart);
assert.ok(!exploreHtml.includes('class="search-panel"') && !exploreHtml.includes('id="filterTitle"'),
  '今晚找店 must not contain the filter panel');
const mapStart = exploreHtml.indexOf('class="map-wrap"');
const resultsStart = exploreHtml.indexOf('class="results"');
assert.ok(exploreHtml.includes('class="content-grid"') && mapStart >= 0 && resultsStart > mapStart,
  'Shop list must sit on the right side of the map');
for (const id of ['shopDetail', 'resultCount', 'querySummary', 'relaxOptions', 'resultsList', 'unavailableBlock', 'nearMissBlock', 'emptyResults']) {
  const at = exploreHtml.indexOf(`id="${id}"`);
  assert.ok(at > resultsStart, `#${id} must stay inside the right-side shop list`);
}
const mapHtml = exploreHtml.slice(mapStart, resultsStart);
assert.ok(!/id="(areaBar|locateAuto|locateManual|locateStatus|hotelFilter|atFilter)"/.test(mapHtml),
  'Map area must stay clean without filter/origin controls');
for (const id of ['mapLocateAuto', 'mapLocateManual', 'mapLocateHint', 'mapOriginStatus']) {
  assert.ok(exploreHtml.includes(`id="${id}"`), `Map page must keep coordinate selection control #${id}`);
}
assert.ok(/\.map-locate-hint \{/.test(css), 'Manual coordinate selection needs an on-map hint style');

// 问一句右侧栏：筛选器整体 + 点词拼一句；删除「当前筛选」摘要组件；测试语句排在输入框下方。
const askHtml = html.slice(askStart, html.indexOf('data-view-panel="data"'));
const sideStart = askHtml.indexOf('class="chat-side"');
assert.ok(sideStart >= 0, 'Ask view must keep its right column');
for (const id of ['filterTitle', 'filterSummary', 'resetFilters', 'areaBar', 'hotelFilter', 'atFilter', 'budgetWheel', 'walkWheel', 'categoryField', 'avoidGroup', 'queryFilter', 'applyFilters', 'askBuilder', 'askBuilderChips']) {
  const at = askHtml.indexOf(`id="${id}"`);
  assert.ok(at > sideStart, `#${id} must live in the right column of 问一句`);
}
assert.ok(!/id="(chatFilterChips|chatToFilters|chatFilterTitle)"/.test(html) && !html.includes('当前筛选'),
  'The old 当前筛选 summary component must be removed');
assert.ok(askHtml.indexOf('id="askForm"') < askHtml.indexOf('id="askChips"'),
  'Example test sentences must sit directly below the input box');
assert.ok(askHtml.indexOf('id="chatClear"') > sideStart && askHtml.indexOf('id="chatRelaxBlock"') > sideStart,
  'Relax suggestions and clear-chat must stay in the right column');
assert.ok(/\.search-panel \.field-wheel \{[^}]*--wheel-row: 28px/.test(css), 'Filters in the right column must use the compact wheel size');
assert.ok(/\.chat-side > \.ask-builder/.test(css) && /\.chat-composer \.ask-chips/.test(css),
  'Quick-compose builder must be styled inside the right column and test sentences under the input');
assert.ok(/\.chat-log \{[^}]*flex: 1 1 auto/.test(css) && !/\.chat-panel \{[^}]*align-self: start/.test(css),
  'Chat dialog must stretch to match the right column and stay aligned');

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
class ClassList {
  constructor() {
    this.set = new Set();
  }
  add(...names) {
    names.forEach((name) => this.set.add(name));
  }
  remove(...names) {
    names.forEach((name) => this.set.delete(name));
  }
  toggle(name, force) {
    if (force === undefined) {
      if (this.set.has(name)) {
        this.set.delete(name);
        return false;
      }
      this.set.add(name);
      return true;
    }
    if (force) this.set.add(name);
    else this.set.delete(name);
    return Boolean(force);
  }
  contains(name) {
    return this.set.has(name);
  }
}
class Element {
  constructor() {
    this.value = '';
    this.textContent = '';
    this.children = [];
    this.options = [];
    this.checked = false;
    this.validity = { valid: true };
    this.classList = new ClassList();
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
    if (/Filter$/.test(this.id || '')) this.options = this.children;
  }
  replaceChildren(...children) {
    this.children = [];
    this.append(...children);
    if (/Filter$/.test(this.id || '')) this.options = this.children;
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
  removeAttribute(k) {
    delete this.attributes[k];
  }
  focus() {}
}

const elements = Object.fromEntries(ids.map((id) => {
  const el = new Element();
  el.id = id;
  return [id, el];
}));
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

const askChipEls = elements.askChips.children.filter((el) => el.className === 'ask-suggestion');
assert.equal(askChipEls.length, 4, 'Ask chips should render 4 complete example questions');
assert.ok(askChipEls.every((el) => el.textContent.length > 10 && /[，？]/.test(el.textContent)),
  'Example chips must show complete sentences instead of short fragments');
askChipEls[0].events.click?.();
assert.equal(elements.askInput.value, askChipEls[0].textContent,
  'Clicking an example chip should fill the whole sentence into the input without auto-submitting');
assert.ok(!html.includes('id="askSuggestions"'), 'Input-click example dropdown must be removed');
assert.ok(!/<input id="askInput"[^>]*placeholder=/.test(html), 'Input placeholder example must be removed');
// 不想打字的用户：点选推荐词自动拼成完整问句，点选过程不自动提交。
const builderChips = elements.askBuilderChips.children.flatMap((row) =>
  (row.children.find((el) => el.className === 'ask-builder-group')?.children) || []);
assert.ok(builderChips.length >= 15, 'Ask builder must render quick preference chips');
const clickBuilder = (label) => {
  const chip = builderChips.find((el) => el.textContent === label);
  assert.ok(chip, `Missing ask builder chip: ${label}`);
  chip.events.click?.();
};
clickBuilder('随便推荐');
clickBuilder('性价比高');
clickBuilder('人均80内');
clickBuilder('15分钟内');
clickBuilder('不吃海鲜');
assert.equal(elements.askInput.value, '随便推荐一家，性价比高一点，人均80以内，步行15分钟内，不吃海鲜',
  'Ask builder chips must compose a complete sentence into the input');
// 类别筛选：只显示当前条件下有营业结果的类别；可选类别过少时隐藏并清空已选类别。
elements.categoryFilter.dataset = {};
elements.categoryFilter.value = '';
let categoryState = run("syncCategoryOptions([{value:'中餐厅',total:5},{value:'火锅店',total:3},{value:'面食',total:1},{value:'茶艺馆',total:1}])");
assert.equal(elements.categoryFilter.options.length, 5, 'Category options must be 不限类别 plus available categories');
assert.equal(elements.categoryField.classList.contains('hidden'), false, 'Category field must show when enough categories are available');
assert.equal(categoryState.refresh, false, 'Keeping an empty category must not trigger a refresh');
elements.categoryFilter.value = '火锅店';
categoryState = run("syncCategoryOptions([{value:'中餐厅',total:5}])");
assert.equal(elements.categoryField.classList.contains('hidden'), true, 'Category field must hide when available categories are too few');
assert.equal(elements.categoryFilter.value, '', 'Hidden category field must clear the selected category');
assert.equal(categoryState.refresh, true, 'Clearing an active category must trigger a refresh');
run("syncCategoryOptions([{value:'中餐厅',total:5},{value:'火锅店',total:3},{value:'面食',total:1},{value:'茶艺馆',total:1}])");
elements.categoryFilter.value = '火锅店';
categoryState = run("syncCategoryOptions([{value:'中餐厅',total:5},{value:'面食',total:1},{value:'茶艺馆',total:1},{value:'日料',total:1}])");
assert.equal(elements.categoryFilter.value, '', 'Selected category without open results must be cleared');
assert.equal(categoryState.refresh, true, 'Clearing a stale category must trigger a refresh');
run("markAssumed({budget:'default'});");
assert.equal(elements.budgetFilter.attributes['data-assumed'], 'default', 'Assumed budget must be marked');
elements.budgetFilter.events.input?.();
assert.equal(elements.budgetFilter.attributes['data-assumed'], undefined,
  'Manual filter input must clear the system-assumption marker immediately');
run('markAssumed({});');

run("state.bootstrap = {demo_at:'2026-11-23T22:30:00+08:00',areas:[],hotels:[],shops:[]}; restoreFilters();");
for (const [input, expected] of [
  ['2026-11-23T22:30', '2026-11-23T22:30:00+08:00'],
  ['2026-11-23T22:30:37', '2026-11-23T22:30:37+08:00'],
  ['', ''],
]) {
  elements.atFilter.value = input;
  assert.equal(run('inputAt()'), expected);
}
assert.equal(run("localInputMinute('2026-11-23T14:30:37Z')"), '2026-11-23T22:30');
context.location.search = '?hotel_id=H02&area_id=A01&budget=999&max_walk_minutes=50&duration=90&avoid=milk&category=%E7%81%AB%E9%94%85%E5%BA%97&at=2099-01-01T14%3A30%3A37Z';
run('restoreFilters()');
assert.equal(elements.hotelFilter.value, 'H02');
assert.equal(elements.atFilter.value, '2099-01-01T22:30');
assert.equal(elements.categoryFilter.dataset.wanted, '火锅店', 'URL category must wait for validation against live category options');
// URL 里的过去时间必须被丢弃，默认回到下一分钟，且 min 不早于现在。
context.location.search = '?at=2026-11-23T14%3A30%3A37Z';
run('restoreFilters()');
assert.ok(elements.atFilter.value >= run('nowMinuteInput()'), 'Past URL at must be replaced with a future time');
assert.equal(elements.atFilter.min, run('nowMinuteInput()'), 'atFilter min must be current minute');
context.location.search = '';
run('restoreFilters()');
assert.equal(elements.hotelFilter.value, 'H01');
assert.equal(elements.areaFilter.value, '');
assert.equal(elements.budgetFilter.value, '40');
assert.equal(elements.budgetFilter.max, '200');
assert.equal(elements.walkFilter.value, '15');
assert.equal(avoid.some((el) => el.checked), false);
assert.ok(elements.atFilter.value >= run('nowMinuteInput()'), 'Default time must not be in the past');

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
// 片区筛选只影响推荐列表，地图上仍要同时显示两个片区的在册店铺。
elements.areaFilter.value = 'A01';
run("state.bootstrap.shops = [{id:'B1',name:'B',data_level:'B',area_id:'A01',lng:120,lat:31},{id:'C1',name:'C',data_level:'C',area_id:'A02',lng:121,lat:32}]; renderMap(() => {});");
assert.equal(elements.mapPoints.children.length, 2, 'Map must keep showing every area when an area filter is active');
elements.areaFilter.value = '';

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

// 空结果时放宽建议是主操作，并点明当前口径；有结果时保持次级按钮。
context.emptyRelaxData = {
  total: 0,
  query: { budget: 30, max_walk_minutes: 15 },
  relax: [{ kind: 'budget', value: 50, total: 2, label: '预算放宽到 ¥50' }],
};
run('renderRelax(emptyRelaxData);');
assert.equal(elements.relaxOptions.classList.contains('relax-empty'), true,
  'Empty-state relax block must be marked as primary recovery');
const emptyRelaxNote = elements.relaxOptions.children[0];
assert.ok(emptyRelaxNote.textContent.includes('预算 ¥30') && emptyRelaxNote.textContent.includes('步行 15 分钟内'),
  'Empty-state relax note must state the active budget and walk limit');
assert.ok(emptyRelaxNote.textContent.includes('暂无营业中的店'), 'Empty-state relax note must explain the empty result');
const emptyRelaxButton = elements.relaxOptions.children[1].children[0];
assert.ok(emptyRelaxButton.className.includes('btn-primary'),
  'Empty-state relax actions must use the primary button style');
context.filledRelaxData = {
  total: 1,
  query: { budget: 30, max_walk_minutes: 15 },
  relax: [{ kind: 'budget', value: 50, total: 3, label: '预算放宽到 ¥50' }],
};
run('renderRelax(filledRelaxData);');
assert.equal(elements.relaxOptions.classList.contains('relax-empty'), false,
  'Relax block must not stay in empty-state style when results exist');
assert.ok(elements.relaxOptions.children[1].children[0].className.includes('btn-ghost'),
  'Non-empty relax actions must stay secondary buttons');

// 对话记录：问句与答案都落进气泡，答案必须带上系统假设与降级说明；被掐掉的旧问答整对撤回。
run('resetChat(); appendBotMessage(chatGreeting());');
assert.equal(elements.chatLog.children.length, 1, 'Chat log must open with one greeting bubble');
context.askedBubble = run("appendUserMessage('住清名桥，22:30');");
context.pendingBubble = run('appendBotMessage([typingNode()]);');
assert.equal(elements.chatLog.children.length, 3, 'Each question must add a user bubble and an answer slot');
context.answerNodes = run("askAnswerNodes({answer:'已按这句话更新筛选。', llm:{enabled:false}, query:{}, intent:{method:'rule', assumed:{budget:'default'}}, degraded_reason:'no_slot_recognized'})");
const answerText = deepText({ textContent: '', children: context.answerNodes });
assert.ok(answerText.includes('已按这句话更新筛选。'), 'Answer bubble must keep the answer text');
assert.ok(answerText.includes('没有识别到筛选条件'), 'Degraded reason must stay visible in the chat answer');
assert.ok(!answerText.includes('系统默认') && !answerText.includes('预算'), 'System assumptions must not clutter the answer bubble');
context.answerBubble = run('updateMessage(pendingBubble, answerNodes);');
run('renderAskActions("recommend", answerBubble);');
assert.ok(deepText(context.answerBubble).includes('前往'), 'Answer must expose a bottom-right 前往 button');
// 技术性的执行过程/系统假设不展示在客户气泡里；每一步仍由后端 agent.steps 返回。
const agentNodes = run("askAnswerNodes({answer:'结果在这里。', llm:{enabled:false}, query:{}, intent:{method:'rules', tool:'recommend', assumed:{budget:'default'}}, agent:{steps:[{tool:'parse_intent',title:'理解这句话',detail:'规则解析：人均≤120 元',status:'done'},{tool:'search_shops',title:'调用找店工具',detail:'A 级符合 5 家',status:'done'}]}})");
const agentText = deepText({ textContent: '', children: agentNodes });
assert.ok(!agentText.includes('小锡的执行过程') && !agentText.includes('调用找店工具') && !agentText.includes('parse_intent') && !agentText.includes('系统默认'),
  'Technical agent trace and assumptions must stay out of customer-facing answers');
assert.ok(/\.chat-layout \{[^}]*align-items: stretch/.test(css) && /\.chat-side \{[^}]*display: flex/.test(css),
  'Chat side card must stretch to align with the chat panel');
// 路线回答：简洁时间线卡片 + 确认按钮；点击前不自动跳转，也不再叠一堆重复按钮。
const routeNodes = run("askAnswerNodes({answer:'今晚路线…', intent:{tool:'route'}, result:{route:{title:'放下行李，去吃一口夜无锡', total_minutes:109, total_estimated_walk_m:1914, estimated_cost:119, stops:[{type:'hotel',name:'清名桥英迪格酒店',arrival_at:'2026-12-05T22:30:00+08:00',walk_minutes:0,stay_minutes:0},{type:'shop',name:'一缕炊烟(南长街店)',arrival_at:'2026-12-05T22:41:00+08:00',walk_minutes:11,stay_minutes:40,closes_at:'2026-12-06T00:00:00+08:00'},{type:'hotel',name:'清名桥英迪格酒店',arrival_at:'2026-12-06T00:19:00+08:00',walk_minutes:14,stay_minutes:0}]}}})");
const routeText = deepText({ textContent: '', children: routeNodes });
assert.ok(routeText.includes('今晚路线') && routeText.includes('约 109 分钟')
  && routeText.includes('步行 1.9 公里') && routeText.includes('一缕炊烟(南长街店)') && routeText.includes('停留 40 分钟'),
  'Route answer must render a compact timeline card');
context.routeBubble = run("appendBotMessage([node('p', '', 'x')]);");
run("renderAskActions('route', routeBubble, {result:{route:{title:'x', total_minutes:1, total_estimated_walk_m:1, estimated_cost:1, stops:[]}}});");
assert.ok(deepText(context.routeBubble).includes('前往'), 'Route answer must expose a bottom-right 前往 button');
assert.ok(!deepText(context.routeBubble).includes('回到今晚找店') && !deepText(context.routeBubble).includes('在地图上标出整条路线'),
  'Route 前往 button must be the only route action');
run('removeMessage(routeBubble);');
const typingNodeText = deepText(run("typingNode('正在理解你的条件…')"));
assert.ok(typingNodeText.includes('正在理解你的条件…'), 'Thinking state must show a visible stage label');
run("renderAskActions('recommend', answerBubble, {result:{relax:[{kind:'at', value:'2099-01-01T22:00:00+08:00', label:'提前 30 分钟出发', total: 12}]}});");
assert.ok(!deepText(context.answerBubble).includes('下一步'), 'Relax options must stay out of the answer bubble');
run("setChatRelax([{kind:'at', value:'2099-01-01T22:00:00+08:00', label:'提前 30 分钟出发', total: 12}]);");
const relaxText = deepText(elements.chatRelaxChips);
assert.ok(relaxText.includes('提前 30 分钟出发（12 家）'),
  'Agent next-step relax options must render in the chat side block');
assert.ok(html.includes('id="notesDialog"') && html.includes('id="notesBody"'), 'Notes must open in a dedicated dialog');
assert.ok(!html.includes('id="globalNotice"') && !html.includes('id="askHelp"') && !html.includes('class="honest-box"'),
  'Explanatory notices must be moved out of the main views');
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
  const sentAt = new URL(responses[0], 'http://localhost').searchParams.get('at');
  assert.ok(sentAt && new Date(sentAt).getTime() >= Date.parse(`${run('nowMinuteInput()')}:00+08:00`),
    'Default request time must be current/future, never the 11/23 snapshot');
  assert.ok(!responses.some((url) => url.startsWith('/api/hotels/') || url.startsWith('/api/routes')),
    'Single view must not request hotel cards or standalone routes');
  const count = responses.length;
  elements.atFilter.value = '';
  await run('refresh()');
  assert.equal(responses.length, count, 'Empty datetime must not issue a request');
  // 定位兜底：权限弹窗被忽略时 getCurrentPosition 可能永不回调，locateOrigin 必须靠自己的硬超时返回；
  // 等待期间用户手动落针也要立刻结束等待，不能把「问一句」永远卡在「正在定位…」。
  const realSetTimeout = context.setTimeout;
  context.navigator = { geolocation: { getCurrentPosition() {} } };
  context.setTimeout = (fn) => { fn(); return 1; };
  assert.equal(await run('locateOrigin()'), false, 'locateOrigin must resolve false when geolocation never calls back');
  context.setTimeout = () => 1;
  const pendingLocate = run('locateOrigin()');
  run("applyOrigin({ lng: 120.30317, lat: 31.57286 }, 'manual', { refreshNow: false });");
  assert.equal(await pendingLocate, true, 'Manual origin must settle a pending locate immediately');
  context.setTimeout = realSetTimeout;
  delete context.navigator;
  run('state.origin = null;');
  console.log('Frontend checks passed: single view, open-only ranking, no marker offsets, detail + navigation, ARIA/CSS sync, XSS sinks, datetime, URL defaults, map B/C, graph SVG, empty-input guard.');
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
