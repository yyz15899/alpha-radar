'use strict';

const state = {
  meta: null,
  projects: [],
  finance: { snapshot: {}, history: [] },
  changes: [],
  dailyIndex: [],
  weeklyIndex: [],
  chartRange: 7,
};

function $(id) { return document.getElementById(id); }

function el(tag, attrs, children) {
  const node = document.createElement(tag);
  if (attrs) {
    Object.keys(attrs).forEach(function (k) {
      if (k === 'className') node.className = attrs[k];
      else if (k === 'text') node.textContent = attrs[k];
      else if (k === 'html') node.innerHTML = attrs[k];
      else if (k.startsWith('on') && typeof attrs[k] === 'function') node.addEventListener(k.slice(2).toLowerCase(), attrs[k]);
      else if (attrs[k] !== undefined && attrs[k] !== null) node.setAttribute(k, attrs[k]);
    });
  }
  (children || []).forEach(function (c) {
    if (c == null) return;
    node.appendChild(typeof c === 'string' ? document.createTextNode(c) : c);
  });
  return node;
}

async function loadJson(path) {
  const res = await fetch(path);
  if (!res.ok) throw new Error('加载失败 ' + path + ' ' + res.status);
  return res.json();
}

function setTheme(mode) {
  if (mode === 'auto') document.documentElement.removeAttribute('data-theme');
  else document.documentElement.setAttribute('data-theme', mode);
  try { localStorage.setItem('alpha-radar-theme', mode); } catch (e) {}
}

function initTheme() {
  let mode = 'auto';
  try { mode = localStorage.getItem('alpha-radar-theme') || 'auto'; } catch (e) {}
  if (mode === 'light' || mode === 'dark') setTheme(mode);
  $('themeToggle').addEventListener('click', function () {
    const cur = document.documentElement.getAttribute('data-theme');
    const next = cur === 'dark' ? 'light' : cur === 'light' ? 'auto' : 'dark';
    setTheme(next);
    $('themeToggle').textContent = next === 'auto' ? '主题:自动' : (next === 'dark' ? '主题:暗' : '主题:浅');
  });
}

function switchView(name) {
  document.querySelectorAll('.tab').forEach(function (t) {
    const on = t.getAttribute('data-view') === name;
    t.classList.toggle('active', on);
    t.setAttribute('aria-selected', on ? 'true' : 'false');
  });
  document.querySelectorAll('.view').forEach(function (v) {
    const on = v.id === 'view-' + name;
    v.classList.toggle('active', on);
    if (on) v.removeAttribute('hidden'); else v.setAttribute('hidden', '');
  });
  if (name === 'finance') drawChart();
}

function fillFilters() {
  const catSel = $('categoryFilter');
  const tagSel = $('tagFilter');
  const labels = (state.meta && state.meta.category_labels) || {};
  (state.meta.categories || []).forEach(function (c) {
    catSel.appendChild(el('option', { value: c, text: labels[c] || c }));
  });
  (state.meta.tags || []).slice(0, 60).forEach(function (t) {
    tagSel.appendChild(el('option', { value: t, text: t }));
  });
}

function renderRadar() {
  const q = ($('searchInput').value || '').trim().toLowerCase();
  const cat = $('categoryFilter').value;
  const tag = $('tagFilter').value;
  const grid = $('radarGrid');
  grid.textContent = '';
  let n = 0;
  state.projects.forEach(function (p) {
    if (cat && p.category !== cat) return;
    if (tag && !(p.tags || []).includes(tag)) return;
    if (q) {
      const blob = [p.name, p.one_liner_zh, (p.tags || []).join(' '), p.category, p.source].join(' ').toLowerCase();
      if (blob.indexOf(q) < 0) return;
    }
    n += 1;
    const title = el('h3', null, [
      el('a', { href: p.link || '#', target: '_blank', rel: 'noopener noreferrer', text: p.name || '(无标题)' }),
    ]);
    const one = el('p', { className: 'one-liner', text: p.one_liner_zh || '（无中文摘要）' });
    const meta = el('div', { className: 'meta-row' });
    if (p.stars != null) meta.appendChild(el('span', { className: 'stars', text: '★ ' + p.stars }));
    meta.appendChild(el('span', { className: 'badge', text: p.category_label || p.category || '其他' }));
    (p.tags || []).slice(0, 4).forEach(function (t) {
      meta.appendChild(el('span', { className: 'badge', text: t }));
    });
    grid.appendChild(el('article', { className: 'card' }, [title, one, meta]));
  });
  $('radarCount').textContent = '显示 ' + n + ' / ' + state.projects.length;
  $('radarEmpty').classList.toggle('hidden', n > 0);
}

function fmtNum(v) {
  if (v == null || v === '') return '—';
  const n = Number(v);
  if (Number.isNaN(n)) return String(v);
  return Math.abs(n) >= 100 ? n.toLocaleString(undefined, { maximumFractionDigits: 2 }) : String(Math.round(n * 10000) / 10000);
}

function fmtPct(v) {
  if (v == null || v === '') return '—';
  const n = Number(v);
  if (Number.isNaN(n)) return String(v);
  const sign = n > 0 ? '+' : '';
  return sign + n.toFixed(2) + '%';
}

function chgClass(v) {
  const n = Number(v);
  if (Number.isNaN(n) || n === 0) return 'flat';
  return n > 0 ? 'up' : 'down';
}

function renderFinance() {
  const snap = state.finance.snapshot || {};
  const quotes = snap.quotes || [];
  const cards = $('financeCards');
  cards.textContent = '';
  quotes.forEach(function (q) {
    const unit = q.unit ? ' ' + q.unit : '';
    const value = el('div', { className: 'value', text: fmtNum(q.value) + unit });
    const chg = el('div', { className: 'chg ' + chgClass(q.change_pct), text: '日 ' + fmtPct(q.change_pct) + ' · 周 ' + fmtPct(q.week_change_pct) });
    const meta = el('div', { className: 'muted', text: (q.quote_date || '') + ' · ' + (q.provider || q.status || '') });
    cards.appendChild(el('article', { className: 'card' }, [
      el('h3', { text: q.name || q.id }),
      value, chg, meta,
    ]));
  });
  if (!quotes.length) {
    cards.appendChild(el('p', { className: 'muted', text: '暂无金融快照。请先运行 --mode finance。' }));
  }

  const cal = $('calendarList');
  cal.textContent = '';
  const events = snap.events || [];
  if (!events.length) cal.appendChild(el('p', { className: 'muted', text: '暂无高影响事件（来源: ' + (snap.calendar_source || '—') + '）' }));
  events.forEach(function (ev) {
    const impact = (ev.impact || '').toLowerCase() === 'high' ? 'impact-high' : '';
    cal.appendChild(el('div', { className: 'cal-item' }, [
      el('div', { className: impact, text: (ev.when || '') + ' · ' + (ev.country || '') + ' · ' + (ev.title || '') }),
      el('div', { className: 'muted', text: '预期 ' + (ev.forecast || '—') + ' / 前值 ' + (ev.previous || '—') }),
    ]));
  });

  const fomc = $('fomcList');
  fomc.textContent = '';
  const upcoming = snap.fomc_upcoming || [];
  if (!upcoming.length) fomc.appendChild(el('p', { className: 'muted', text: '暂无 FOMC 日期' }));
  upcoming.forEach(function (d) {
    fomc.appendChild(el('div', { className: 'fomc-item', text: String(d) }));
  });

  const metric = $('chartMetric');
  metric.textContent = '';
  const ids = [];
  quotes.forEach(function (q) {
    if (q.id) { ids.push(q.id); metric.appendChild(el('option', { value: q.id, text: q.name || q.id })); }
  });
  if (!ids.length) {
    const histIds = [];
    (state.finance.history || []).forEach(function (r) { if (r.id && histIds.indexOf(r.id) < 0) histIds.push(r.id); });
    histIds.forEach(function (id) { metric.appendChild(el('option', { value: id, text: id })); });
  }
}

function historySeries(metricId, days) {
  const rows = (state.finance.history || []).filter(function (r) { return r.id === metricId; });
  rows.sort(function (a, b) { return String(a.run_date).localeCompare(String(b.run_date)); });
  const cut = rows.slice(-days);
  return cut.map(function (r) {
    return { date: r.run_date || r.quote_date || '', value: Number(r.value) };
  }).filter(function (p) { return !Number.isNaN(p.value); });
}

function drawChart() {
  const svg = $('trendChart');
  while (svg.firstChild) svg.removeChild(svg.firstChild);
  const metricId = $('chartMetric').value;
  const points = historySeries(metricId, state.chartRange);
  const hint = $('chartHint');
  if (!metricId) { hint.textContent = '无可绘制标的'; return; }
  if (!points.length) { hint.textContent = '历史中无该标的数据'; return; }
  if (points.length === 1) hint.textContent = '仅 1 个交易日数据点，折线退化为单点（正常）。';
  else hint.textContent = '共 ' + points.length + ' 个数据点';

  const W = 640, H = 220, pad = 28;
  const xs = points.map(function (_, i) { return pad + (points.length === 1 ? (W - 2 * pad) / 2 : i * (W - 2 * pad) / (points.length - 1)); });
  const vals = points.map(function (p) { return p.value; });
  let min = Math.min.apply(null, vals), max = Math.max.apply(null, vals);
  if (min === max) { min -= 1; max += 1; }
  const ys = vals.map(function (v) { return H - pad - (v - min) * (H - 2 * pad) / (max - min); });

  const ns = 'http://www.w3.org/2000/svg';
  function svgEl(name, attrs) {
    const n = document.createElementNS(ns, name);
    Object.keys(attrs).forEach(function (k) { n.setAttribute(k, attrs[k]); });
    return n;
  }
  svg.appendChild(svgEl('rect', { x: 0, y: 0, width: W, height: H, fill: 'transparent' }));
  // grid
  for (let g = 0; g < 4; g++) {
    const y = pad + g * (H - 2 * pad) / 3;
    svg.appendChild(svgEl('line', { x1: pad, y1: y, x2: W - pad, y2: y, stroke: 'currentColor', 'stroke-opacity': '0.15' }));
  }
  if (points.length >= 2) {
    let d = 'M ' + xs[0] + ' ' + ys[0];
    for (let i = 1; i < xs.length; i++) d += ' L ' + xs[i] + ' ' + ys[i];
    svg.appendChild(svgEl('path', { d: d, fill: 'none', stroke: '#2563eb', 'stroke-width': '2.5', 'stroke-linejoin': 'round' }));
  }
  for (let i = 0; i < xs.length; i++) {
    svg.appendChild(svgEl('circle', { cx: xs[i], cy: ys[i], r: points.length === 1 ? 5 : 3.5, fill: '#2563eb' }));
  }
  const label = svgEl('text', { x: pad, y: 18, fill: 'currentColor', 'font-size': '12' });
  label.textContent = metricId + '  ' + fmtNum(vals[vals.length - 1]);
  svg.appendChild(label);
}

function renderChanges() {
  const box = $('changesTimeline');
  box.textContent = '';
  const list = state.changes || [];
  $('changesEmpty').classList.toggle('hidden', list.length > 0);
  list.forEach(function (c) {
    const item = el('article', { className: 'tl-item' + (c.kind === 'baseline' ? ' baseline' : '') });
    item.appendChild(el('div', { className: 'meta-row' }, [
      el('span', { className: 'badge', text: c.kind === 'change' ? '变更' : '基线' }),
      el('span', { className: 'muted', text: c.at || c.day || '' }),
    ]));
    item.appendChild(el('h3', { text: c.title || c.id }));
    item.appendChild(el('p', { text: c.summary || '' }));
    if (c.body) item.appendChild(el('pre', { text: String(c.body).slice(0, 1200) }));
    box.appendChild(item);
  });
}

async function loadArchiveDoc(kind, date) {
  const panel = $('dailyContent');
  panel.textContent = '加载中…';
  const folder = kind === 'weekly' ? 'weekly' : 'daily';
  try {
    const res = await fetch('data/' + folder + '/' + encodeURIComponent(date) + '.md');
    const text = await res.text();
    panel.textContent = text;
  } catch (e) {
    panel.textContent = '无法加载' + (kind === 'weekly' ? '周报' : '日报') + ': ' + e;
  }
}

function currentArchiveIndex() {
  const kind = ($('archiveKind') && $('archiveKind').value) || 'daily';
  if (kind === 'weekly') return { kind: 'weekly', list: state.weeklyIndex || [] };
  return { kind: 'daily', list: state.dailyIndex || [] };
}

function renderArchive() {
  const sel = $('dailySelect');
  sel.textContent = '';
  const cur = currentArchiveIndex();
  cur.list.forEach(function (d) {
    const label = (cur.kind === 'weekly' ? '周报 ' : '') + d.date + ' (' + d.size + ' B)';
    sel.appendChild(el('option', { value: d.date, text: label }));
  });
  if (cur.list.length) loadArchiveDoc(cur.kind, cur.list[0].date);
  else $('dailyContent').textContent = cur.kind === 'weekly' ? '暂无历史周报。' : '暂无历史日报。';
}

async function boot() {
  initTheme();
  document.querySelectorAll('.tab').forEach(function (t) {
    t.addEventListener('click', function () { switchView(t.getAttribute('data-view')); });
  });
  $('searchInput').addEventListener('input', renderRadar);
  $('categoryFilter').addEventListener('change', renderRadar);
  $('tagFilter').addEventListener('change', renderRadar);
  $('dailySelect').addEventListener('change', function () {
    const cur = currentArchiveIndex();
    loadArchiveDoc(cur.kind, $('dailySelect').value);
  });
  if ($('archiveKind')) {
    $('archiveKind').addEventListener('change', renderArchive);
  }
  $('chartMetric').addEventListener('change', drawChart);
  document.querySelectorAll('input[name="chartRange"]').forEach(function (r) {
    r.addEventListener('change', function () {
      state.chartRange = Number(r.value) || 7;
      drawChart();
    });
  });

  const [meta, projects, finance, changes, dailyIndex, weeklyIndex] = await Promise.all([
    loadJson('data/meta.json'),
    loadJson('data/projects.json'),
    loadJson('data/finance.json'),
    loadJson('data/changes.json'),
    loadJson('data/daily_index.json'),
    loadJson('data/weekly_index.json').catch(function () { return []; }),
  ]);
  state.meta = meta;
  state.projects = projects;
  state.finance = finance;
  state.changes = changes;
  state.dailyIndex = dailyIndex;
  state.weeklyIndex = weeklyIndex || [];
  $('builtAt').textContent = '构建于 ' + (meta.built_at || '') + ' · 数据源 ' + (meta.data_source || '') + ' · ' + (meta.project_count || 0) + ' 条项目';
  fillFilters();
  renderRadar();
  renderFinance();
  renderChanges();
  renderArchive();
}

boot().catch(function (err) {
  console.error(err);
  $('builtAt').textContent = '加载失败: ' + err;
});
