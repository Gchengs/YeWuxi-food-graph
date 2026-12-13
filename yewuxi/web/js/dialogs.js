'use strict';

import {
  COVERAGE_RADIUS_M,
  COVERAGE_TARGET,
  areaRowsChart,
  bindChartTips,
  categoryRows,
  categoryRowsChart,
  coverageRowsChart,
  donutChart,
  histogramChart,
  hotelCoverage,
  median,
  priceBuckets,
  scatterChart,
} from './charts.js';
import {
  $,
  append,
  button,
  fieldLabels,
  node,
  panelMessage,
  loadingPanel,
  sourceLabels,
  time,
  toast,
} from './dom.js';
import { api, state } from './api.js';
import { formatShopFacts, renderGraphSection } from './render.js';

export async function openEvidence(id, recommendation) {
  const request = ++state.detailsRequest;
  $('dialogTitle').textContent = '证据详情';
  loadingPanel($('dialogBody'));
  if (!$('evidenceDialog').open) $('evidenceDialog').showModal();
  try {
    const [data, graphData] = await Promise.all([
      api(`/api/shops/${encodeURIComponent(id)}`),
      api(`/api/graph?shop_id=${encodeURIComponent(id)}`).catch(() => ({ nodes: [], edges: [] })),
    ]);
    if (request !== state.detailsRequest || !$('evidenceDialog').open) return;
    const shop = data.shop;
    $('dialogTitle').textContent = shop.name;
    const body = $('dialogBody');
    body.replaceChildren();
    body.append(
      node(
        'p',
        'detail-disclaimer',
        `采集快照 · ${shop.data_level}级信息完整度${shop.data_level === 'B' ? ' · 仅展示，不参与推荐与路线' : '（不是历史等级）'} · 营业非实时`,
      ),
    );
    formatShopFacts(shop).forEach((line) => body.append(node('p', 'detail-text', line)));
    const item = recommendation || (state.candidates || []).find((r) => r.shop.id === id) || state.items.find((r) => r.shop.id === id);
    if (item) {
      const scores = node('div', 'score-breakdown');
      scores.append(node('h3', '', `综合分 ${item.score} / 100`));
      Object.entries(item.score_breakdown || {}).forEach(([key, value]) => {
        const row = node('div', 'score-row');
        const meter = node('meter');
        meter.min = 0;
        meter.max = 1;
        meter.value = value;
        meter.setAttribute('aria-label', fieldLabels[key] || key);
        append(row, node('span', '', fieldLabels[key] || key), meter, node('span', '', Number.isFinite(value) ? value.toFixed(2) : '未知'));
        scores.append(row);
      });
      append(
        body,
        scores,
        node(
          'p',
          'detail-text',
          `直线 ${item.distance_m} 米 · 估算步行 ${item.estimated_walk_m} 米；证据有效至 ${time(item.fresh_until, true)}。此分数是演示规则计算，不是真实用户实验结论。`,
        ),
      );
    }
    body.append(node('h3', 'detail-heading', `核验记录 · ${(data.evidence || []).length} 条`));
    if (!data.evidence?.length) body.append(node('p', 'detail-text', '暂无可展示的证据，信息仍待核验。'));
    (data.evidence || []).forEach((evidence) => {
      const el = node('article', 'evidence-item');
      const resultText = ({ supports: '支持', closed: '闭店信息', uncertain: '待确认' })[evidence.result] || evidence.result;
      append(
        el,
        append(
          node('div', 'evidence-meta'),
          node('span', '', `${sourceLabels[evidence.source_type] || evidence.source_type} · ${fieldLabels[evidence.field] || evidence.field}`),
          node('span', `evidence-badge result-${evidence.result}`, resultText),
        ),
        node('p', 'evidence-title', evidence.source_title),
        node('p', '', evidence.quote),
        node('small', '', `采集 ${time(evidence.observed_at, true)} · 失效 ${time(evidence.expires_at, true)} · 采集证据`),
      );
      body.append(el);
    });
    body.append(renderGraphSection(graphData, id, openEvidence));
    body.append(
      button('这条信息有误？提交纠错', 'btn btn-ghost detail-correction-btn', () => {
        $('evidenceDialog').close();
        openCorrection(id);
      }, 'info'),
    );
  } catch (error) {
    if (request === state.detailsRequest) {
      panelMessage($('dialogBody'), '证据加载失败', error.message, () => openEvidence(id, recommendation));
    }
  }
}

export async function loadPendingCorrections() {
  const container = $('pendingCorrections');
  if (!container) return;
  container.replaceChildren(node('p', 'detail-text', '正在读取待审核记录…'));
  try {
    const data = await api('/api/corrections?limit=10');
    const items = data.items || [];
    container.replaceChildren();
    if (!items.length) {
      container.append(node('p', 'detail-text', '当前暂无待审核纠错记录。'));
      return;
    }
    items.forEach((entry) => {
      const row = node('article', 'pending-item');
      append(
        row,
        append(
          node('div', 'pending-meta'),
          node('strong', '', `${entry.shop_name} · ${fieldLabels[entry.field] || entry.field}`),
          node('span', 'pending-badge', '待人工审核'),
        ),
        node('p', '', entry.message),
        node('small', '', `${time(entry.created_at, true)} · 编号 ${entry.id.slice(0, 12)}`),
      );
      container.append(row);
    });
  } catch (error) {
    container.replaceChildren(node('p', 'detail-text', `待审列表读取失败：${error.message}`));
  }
}

export function openCorrection(id) {
  if (id) $('correctionShop').value = id;
  $('correctionStatus').textContent = '仅提交商户信息，不收集账号、联系方式或其他个人数据。提交后进入 pending，不直接更改推荐。';
  if (!$('correctionDialog').open) $('correctionDialog').showModal();
  loadPendingCorrections();
}

export async function submitCorrection(event) {
  event.preventDefault();
  const message = $('correctionMessage').value.trim();
  if ([...message].length < 5 || [...message].length > 500) {
    $('correctionStatus').textContent = '请填写 5–500 字的具体纠错内容。';
    $('correctionMessage').focus();
    return;
  }
  const submit = $('correctionForm').querySelector('[type="submit"]');
  submit.disabled = true;
  $('correctionStatus').textContent = '正在提交…';
  try {
    const data = await api('/api/corrections', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        shop_id: $('correctionShop').value,
        field: $('correctionField').value,
        message,
      }),
    });
    $('correctionStatus').textContent = `${data.message || '纠错已收到，等待人工审核。'} 记录编号：${data.id}`;
    $('correctionMessage').value = '';
    toast('纠错已提交 · 待人工审核');
    await loadPendingCorrections();
  } catch (error) {
    $('correctionStatus').textContent = error.message;
  } finally {
    submit.disabled = false;
  }
}

// 第三个视图回答的是用户真正会问的一句话：「这些店我能不能信」。
// 先给结论与可核对的数字（分级、片区覆盖、证据条数），口径原文收进默认折叠的说明里。
const LEVELS = [
  {
    key: 'A',
    title: 'A 级 · 可进推荐',
    meaning: '字段完整且有有效官方/电话证据，会出现在推荐列表与路线里；不代表“老字号”或历史等级。',
  },
  {
    key: 'B',
    title: 'B 级 · 只在地图标注',
    meaning: '字段不够完整，只在地图上标点，点开能看到原因，不参与推荐与路线排序。',
  },
  {
    key: 'C',
    title: 'C 级 · 暂不展示',
    meaning: '信息残缺，不进地图与主展示，留作后续补数线索。',
  },
];

function statTile(label, value, note) {
  const tile = node('div', 'trust-tile');
  append(tile, node('span', 'trust-tile-label', label), node('strong', 'trust-tile-value', value));
  if (note) tile.append(node('span', 'trust-tile-note', note));
  return tile;
}

function chartCard(title, hint, content, footnote) {
  const card = node('section', 'chart-card');
  append(card, node('h3', 'detail-heading', title), node('p', 'chart-hint', hint), content);
  if (footnote) card.append(node('p', 'chart-footnote', footnote));
  return card;
}

function legendList(levels) {
  const legend = node('ul', 'trust-legend');
  LEVELS.forEach(({ key, title, meaning }) => {
    const item = node('li', 'trust-legend-item');
    const copy = node('div', 'trust-legend-copy');
    append(copy, node('strong', '', `${title} · ${levels[key] || 0} 家`), node('p', '', meaning));
    append(item, node('span', `trust-dot is-${key.toLowerCase()}`), copy);
    legend.append(item);
  });
  return legend;
}

export function renderDataView() {
  const body = $('dataViewBody');
  const data = state.bootstrap;
  if (!body || !data) return;
  const policy = data.policy || {};
  const weights = policy.weights || {};
  const shops = data.shops || [];
  const levels = data.levels || { A: 0, B: 0, C: 0 };
  const total = shops.length;
  const evidenceCount = shops.reduce((sum, shop) => sum + (shop.evidence_ids?.length || 0), 0);
  const rest = total - (levels.A || 0);

  const stats = node('div', 'trust-stats');
  append(
    stats,
    statTile('能进推荐', `${levels.A || 0} 家`, `A 级 · 占在册 ${total ? Math.round(((levels.A || 0) / total) * 100) : 0}%`),
    statTile('只在地图标注', `${levels.B || 0} 家`, 'B 级 · 点开可看原因'),
    statTile('挂接证据', `${evidenceCount} 条`, '逐店可点开看来源与有效期'),
    statTile('覆盖片区', `${(data.areas || []).length} 个`, `基准时刻 ${time(data.demo_at, true)}`),
  );

  const areas = data.areas || [];
  const areaIndex = new Map(areas.map((area, index) => [area.id, index]));
  const aShops = shops.filter((shop) => shop.data_level === 'A');
  const aPrices = aShops.map((shop) => shop.avg_price).filter(Number.isFinite);
  const aMedian = median(aPrices);
  const coverage = hotelCoverage(data.hotels || [], shops, COVERAGE_RADIUS_M);
  const meeting = coverage.filter((entry) => entry.count >= COVERAGE_TARGET).length;
  const scatterPoints = aShops
    .filter((shop) => Number.isFinite(shop.avg_price) && Number.isFinite(shop.rating))
    .map((shop) => ({
      name: shop.name,
      category: shop.category,
      price: shop.avg_price,
      rating: shop.rating,
      areaIndex: areaIndex.get(shop.area_id) ?? 0,
    }));

  const donut = node('div', 'chart-donut-wrap');
  append(donut, donutChart(levels, total), legendList(levels));
  const grid = node('div', 'chart-grid');
  append(
    grid,
    chartCard('在册店铺的数据完整度', '青色是能进推荐的 A 级，灰色只在地图上标点。', donut),
    chartCard(
      '人均价格分布',
      '柱越矮越少人；青色是 A 级，灰色是 B 级。',
      histogramChart(priceBuckets(shops), aMedian),
      aMedian === null ? '' : `A 级店人均中位数 ¥${aMedian}，竖虚线标出它落在哪一档。`,
    ),
  );
  const grid2 = node('div', 'chart-grid');
  append(
    grid2,
    chartCard(
      '各片区能信到什么程度',
      '条形按 A / B / C 堆叠，越短说明这个片区越多店还只是地图上的一个点。',
      areaRowsChart(areas, shops),
    ),
    chartCard(
      '品类集中在哪些店',
      `在册店铺数前 8 的品类，青色为 A 级、灰色为 B 级。`,
      categoryRowsChart(categoryRows(shops, 8)),
      '「餐饮相关」是采集源里没有细分菜系的类目，不等于某个具体品类。',
    ),
  );
  const scatterLegend = node('p', 'chart-key');
  areas.forEach((area, index) => {
    const key = node('span', 'chart-key-item');
    key.append(node('span', `chart-dot is-area-${index}`), node('span', '', area.name));
    scatterLegend.append(key);
  });
  const scatterCard = chartCard(
    '贵的是不是更好吃',
    '每个点是一家 A 级店：横轴人均（对数轴），纵轴评分。悬停或聚焦看店名。',
    scatterChart(scatterPoints, areas.length),
    '只画有评分与人均的 A 级店；评分来自公开点评快照，不等于本项目的主观推荐分。',
  );
  scatterCard.insertBefore(scatterLegend, scatterCard.querySelector('svg'));
  const coverageCard = chartCard(
    '住哪家最方便',
    `每家酒店直线 ${COVERAGE_RADIUS_M} 米内能推荐的 A 级店数量，竖线是调研报告的 P0 验收线（${COVERAGE_TARGET} 家）。`,
    coverageRowsChart(coverage, COVERAGE_TARGET),
    `达到 ≥${COVERAGE_TARGET} 家的有 ${meeting}/${coverage.length} 家；距离口径与 scripts/coverage_report.py 一致，是直线距离不是步行导航。`,
  );

  const notBlock = node('section', 'trust-block');
  const notList = node('ul', 'dot-list');
  [
    '不查实时排队、外卖、真实房态，也不做付费排名。',
    '步行时间与距离是直线换算的估算，不是路网导航；出发前请以地图为准。',
    '营业时间是采集快照，不代表此刻开门；证据过期或出现闭店信号会保守剔除。',
    '忌口来自商户申报信息，不保证无交叉污染。',
  ].forEach((text) => notList.append(node('li', '', text)));
  append(notBlock, node('h3', 'detail-heading', '这个页面不做什么'), notList);

  const details = node('details', 'trust-details');
  append(
    details,
    node('summary', 'trust-details-title', '想复算？展开算法口径与策略参数'),
    node('p', 'detail-disclaimer', data.disclaimer || '当前数据为公开采集快照，不代表真实商户或实时营业状态。'),
    node('p', 'detail-text', `数据契约版本：${data.schema_version || '1.0.0'} · 坐标系：${policy.coordinate_system || 'GCJ-02'} · 6 张业务表。`),
    node(
      'p',
      'detail-text',
      `步行估算：直线 × ${policy.walk_factor ?? 1.3}，按 ${policy.walk_speed_m_per_min ?? 70} 米/分钟向上取整（非真实路网导航）。`,
    ),
    node(
      'p',
      'detail-text',
      `证据有效期：min(expires_at, observed_at + ${policy.evidence_max_age_days ?? 30} 天)；查询时刻存在新鲜 closed / uncertain 信号即保守否决。`,
    ),
    node(
      'p',
      'detail-text',
      `排序权重（v${policy.ranking_version || '1.0'}）：品质 ${weights.quality ?? 0.3} / 距离 ${weights.distance ?? 0.25} / 性价比 ${weights.value ?? 0.2} / 传承 ${weights.heritage ?? 0.1} / 夜间余量 ${weights.night ?? 0.15} / 酒店关联 ${weights.hotel ?? 0.08}。酒店关联 = 是否已核验邻近当前入住酒店 + 吃完返酒店是否从容。`,
    ),
    node('p', 'detail-text', '问一句只把这句话里的条件写回筛选控件，默认值与系统放宽都会标「系统假设」；准入与排序仍由上面的规则引擎计算。'),
  );

  body.replaceChildren();
  append(
    body,
    node(
      'p',
      'trust-lede',
      `结论先说：今晚能进推荐与路线的只有 A 级 ${levels.A || 0} 家；其余 ${rest} 家在地图上标出来或暂不展示，点开每家都能看到它为什么在这个级别。`,
    ),
    stats,
    grid,
    grid2,
    scatterCard,
    coverageCard,
    notBlock,
    details,
    button('发现信息有误？提交纠错', 'btn btn-ghost detail-correction-btn', () => openCorrection(), 'info'),
  );
  bindChartTips(body);
}
