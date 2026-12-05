'use strict';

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

export function openDataCard() {
  const body = $('dataCardBody');
  const data = state.bootstrap;
  if (!body || !data) return;
  const policy = data.policy || {};
  const weights = policy.weights || {};
  body.replaceChildren();
  append(
    body,
    node('p', 'detail-disclaimer', data.disclaimer || '当前数据为公开采集快照，不代表真实商户或实时营业状态。'),
    node('p', 'detail-text', `数据契约版本：${data.schema_version || '1.0.0'} · 坐标系：${policy.coordinate_system || 'GCJ-02'} · 6 张业务表。`),
    node('h3', 'detail-heading', '数据完整度分级（A / B / C）'),
    node('p', 'detail-text', 'A 级：字段完整且有有效官方/电话证据，进入推荐列表与路线；不代表“老字号”或历史等级。'),
    node('p', 'detail-text', 'B 级：仅在地图上标注展示，点击可查看原因，不参与推荐与路线排序。'),
    node('p', 'detail-text', 'C 级：信息残缺，不进入地图与主展示。'),
    node('h3', 'detail-heading', '计算口径与策略参数'),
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
  );
  if (!$('dataCardDialog').open) $('dataCardDialog').showModal();
}
