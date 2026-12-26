// <openui-renderer> — reactive rich OpenUI blocks powered by Chart.js
// (kpi_row, data_table, comparison_card, tabs, bar_chart, vertical_bar_chart,
// line_chart, pie_chart). Payload arrives via `payload` property or URI-encoded
// `data-payload` attribute so it works inside formatMessage() placeholder HTML.
import { LitElement, html } from 'lit';
import Chart from 'chart.js/auto';

const TONES = {
  emerald: '#34d399',
  blue: '#60a5fa',
  amber: '#fbbf24',
  purple: '#a78bfa',
  neutral: '#94a3b8',
};

const CT = {
  emerald: '#10b981',
  blue: '#3b82f6',
  amber: '#f59e0b',
  purple: '#a855f7',
  neutral: '#94a3b8',
};

const PALETTE = [
  '#10b981', '#3b82f6', '#f59e0b', '#a855f7',
  '#06b6d4', '#f43f5e', '#f97316', '#818cf8', '#14b8a6', '#94a3b8',
];

const BADGE_COLORS = {
  frontend: TONES.blue,
  backend: TONES.emerald,
  config: TONES.amber,
  agent: TONES.purple,
  llm: TONES.purple,
  ui: TONES.purple,
};

const GRID_COLOR = 'rgba(255,255,255,0.08)';
const TICK_COLOR = '#94a3b8';
const LABEL_COLOR = '#cbd5e1';
const STATUS_COLORS = {
  done: '#10b981', completed: '#10b981', finished: '#10b981', เสร็จ: '#10b981',
  in_progress: '#3b82f6', active: '#3b82f6', ongoing: '#3b82f6', running: '#3b82f6', กำลังทำ: '#3b82f6',
  delayed: '#f59e0b', warning: '#f59e0b', at_risk: '#f59e0b', ล่าช้า: '#f59e0b',
  milestone: '#a855f7',
  blocked: '#f43f5e', overdue: '#f43f5e', critical: '#f43f5e', error: '#f43f5e', ยกเลิก: '#f43f5e',
  planned: '#818cf8', pending: '#818cf8', todo: '#818cf8',
};

const DAY_MS = 86400000;
const HOUR_MS = 3600000;
const MONTH_NAMES = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

// Local-time date/time parser (avoids UTC shift on date-only YYYY-MM-DD strings).
function parseGanttMs(raw, refDay) {
  if (!raw || typeof raw !== 'string') return null;
  const s = raw.replace(/(?:Z|[+-]\d{2}:?\d{2})$/, '').trim();
  const dt = s.match(/^(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:[T ](\d{1,2}):(\d{2})(?::(\d{2}))?)?$/);
  if (dt) {
    const [, y, mo, d, h, mi, sec] = dt;
    return {
      ms: new Date(+y, +mo - 1, +d, +(h || 0), +(mi || 0), +(sec || 0)).getTime(),
      hasTime: h !== undefined,
    };
  }
  const tm = s.match(/^(\d{1,2}):(\d{2})(?::(\d{2}))?$/);
  if (tm) {
    const base = refDay || new Date();
    return {
      ms: new Date(base.getFullYear(), base.getMonth(), base.getDate(), +tm[1], +tm[2], +(tm[3] || 0)).getTime(),
      hasTime: true,
    };
  }
  return null;
}

function fmtGanttDuration(ms, isMilestone) {
  if (isMilestone || ms <= 0) return 'milestone';
  const mins = Math.round(ms / 60000);
  if (mins < 60) return `${mins}m`;
  if (mins < 24 * 60) {
    const h = Math.floor(mins / 60);
    const m = mins % 60;
    return m ? `${h}h ${m}m` : `${h}h`;
  }
  const days = Math.round((ms / DAY_MS) * 10) / 10;
  return `${days}d`;
}

function buildGanttTicks(minMs, maxMs, hasTimeOnly) {
  const span = Math.max(HOUR_MS, maxMs - minMs);
  const ticks = [];
  if (span <= 24 * HOUR_MS || hasTimeOnly) {
    const stepH = span <= 6 * HOUR_MS ? 1 : (span <= 14 * HOUR_MS ? 2 : 3);
    const start = new Date(minMs);
    start.setMinutes(0, 0, 0);
    for (let t = start.getTime(); t <= maxMs + 1; t += stepH * HOUR_MS) {
      if (t >= minMs - 1) {
        const d = new Date(t);
        ticks.push({ ms: t, label: `${String(d.getHours()).padStart(2, '0')}:00` });
      }
    }
  } else if (span <= 14 * DAY_MS) {
    const stepD = span <= 7 * DAY_MS ? 1 : 2;
    const start = new Date(minMs);
    start.setHours(0, 0, 0, 0);
    for (let t = start.getTime(); t <= maxMs + 1; t += stepD * DAY_MS) {
      if (t >= minMs - 1) {
        const d = new Date(t);
        ticks.push({ ms: t, label: `${MONTH_NAMES[d.getMonth()]} ${d.getDate()}` });
      }
    }
  } else if (span <= 90 * DAY_MS) {
    const start = new Date(minMs);
    start.setHours(0, 0, 0, 0);
    for (let t = start.getTime(); t <= maxMs + 1; t += 7 * DAY_MS) {
      const d = new Date(t);
      ticks.push({ ms: t, label: `${MONTH_NAMES[d.getMonth()]} ${d.getDate()}` });
    }
  } else {
    const start = new Date(minMs);
    start.setDate(1);
    start.setHours(0, 0, 0, 0);
    const cur = new Date(start);
    while (cur.getTime() <= maxMs + 1) {
      ticks.push({ ms: cur.getTime(), label: `${MONTH_NAMES[cur.getMonth()]} ${String(cur.getFullYear()).slice(2)}` });
      cur.setMonth(cur.getMonth() + 1);
    }
  }
  return ticks.length ? ticks : [{ ms: minMs, label: '' }];
}

const FONT_FAMILY = 'Inter, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';

function withAlpha(hex, alpha) {
  if (!hex || typeof hex !== 'string' || !hex.startsWith('#') || hex.length !== 7) {
    return `rgba(59, 130, 246, ${alpha})`;
  }
  const r = parseInt(hex.slice(1, 3), 16);
  const g = parseInt(hex.slice(3, 5), 16);
  const b = parseInt(hex.slice(5, 7), 16);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

function fmtNum(v) {
  const n = Number(v);
  if (!Number.isFinite(n)) return String(v ?? '');
  if (Math.abs(n - Math.round(n)) < 1e-9) return String(Math.round(n));
  if (Math.abs(n) >= 100) return n.toFixed(1);
  if (Math.abs(n) >= 1) return n.toFixed(2).replace(/\.?0+$/, '');
  return n.toPrecision(3).replace(/\.?0+$/, '');
}

function truncateLabel(s, max = 22) {
  const str = String(s ?? '');
  return str.length > max ? str.slice(0, max - 1) + '…' : str;
}

function baseTooltip(unit = '') {
  const suffix = unit ? ` ${unit}` : '';
  return {
    backgroundColor: 'rgba(15, 23, 42, 0.96)',
    titleColor: '#e2e8f0',
    bodyColor: '#cbd5e1',
    borderColor: 'rgba(148, 163, 184, 0.25)',
    borderWidth: 1,
    padding: 10,
    cornerRadius: 8,
    titleFont: { family: FONT_FAMILY, size: 12, weight: '600' },
    bodyFont: { family: FONT_FAMILY, size: 12 },
    displayColors: true,
    callbacks: {
      label: (ctx) => {
        const raw = ctx.parsed && typeof ctx.parsed === 'object'
          ? (ctx.chart.options.indexAxis === 'y' ? ctx.parsed.x : ctx.parsed.y)
          : ctx.parsed;
        const name = ctx.dataset?.label ? `${ctx.dataset.label}: ` : '';
        return ` ${name}${fmtNum(raw)}${suffix}`;
      },
    },
  };
}

// Draws numeric value labels on single-series horizontal / vertical bar charts.
const valueLabelsPlugin = {
  id: 'openuiValueLabels',
  afterDatasetsDraw(chart, _args, opts) {
    if (!opts || !opts.enabled) return;
    const { ctx } = chart;
    const meta = chart.getDatasetMeta(0);
    if (!meta || meta.hidden) return;
    const data = chart.data.datasets[0]?.data || [];
    const suffix = opts.unit ? ` ${opts.unit}` : '';
    const horizontal = chart.options.indexAxis === 'y';

    ctx.save();
    ctx.font = `600 11px ${FONT_FAMILY}`;
    ctx.fillStyle = LABEL_COLOR;
    ctx.textBaseline = 'middle';

    meta.data.forEach((bar, i) => {
      const val = Number(data[i]);
      if (!Number.isFinite(val)) return;
      const text = `${fmtNum(val)}${suffix}`;
      if (horizontal) {
        ctx.textAlign = val < 0 ? 'right' : 'left';
        const dx = val < 0 ? -6 : 6;
        ctx.fillText(text, bar.x + dx, bar.y);
      } else {
        ctx.textAlign = 'center';
        ctx.textBaseline = val < 0 ? 'top' : 'bottom';
        const dy = val < 0 ? 5 : -5;
        ctx.fillText(text, bar.x, bar.y + dy);
      }
    });
    ctx.restore();
  },
};

// Draws centered total sum inside doughnut charts.
const donutCenterPlugin = {
  id: 'openuiDonutCenter',
  afterDraw(chart, _args, opts) {
    if (!opts || !opts.enabled) return;
    const meta = chart.getDatasetMeta(0);
    if (!meta?.data?.length) return;
    const { x, y } = meta.data[0];
    const { ctx } = chart;
    ctx.save();
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillStyle = '#f1f5f9';
    ctx.font = `700 18px ${FONT_FAMILY}`;
    ctx.fillText(opts.valueText, x, opts.unit ? y - 7 : y);
    if (opts.unit) {
      ctx.fillStyle = TICK_COLOR;
      ctx.font = `500 10px ${FONT_FAMILY}`;
      ctx.fillText(opts.unit, x, y + 11);
    }
    ctx.restore();
  },
};

export class OpenUiRenderer extends LitElement {
  _activeTab = 0;
  _hi = -1;
  _tableState = {};
  _ganttSelected = {};

  static properties = {
    payload: { type: Object },
    _activeTab: { state: true },
    _hi: { state: true },
    _tableState: { state: true },
    _ganttSelected: { state: true },
  };

  constructor() {
    super();
    this._payload = null;
    this._payloadRaw = '';
    this._charts = new Map();
    this._chartSpecs = new Map();
    this._chartSeq = 0;
    this._tableSeq = 0;
    this._tableState = {};
  }

  createRenderRoot() { return this; } // light DOM — theme vars flow through

  connectedCallback() {
    super.connectedCallback();
    this._syncPayload();
  }

  willUpdate(changed) {
    if (changed.has('payload') && this.payload) {
      this._payload = this.payload;
    } else {
      this._syncPayload();
    }
  }

  disconnectedCallback() {
    super.disconnectedCallback();
    this._destroyAllCharts();
  }

  _syncPayload() {
    if (this.payload) {
      this._payload = this.payload;
      return;
    }
    const raw = this.dataset.payload || '';
    if (raw === this._payloadRaw) return;
    this._payloadRaw = raw;
    try {
      this._payload = raw ? JSON.parse(decodeURIComponent(raw)) : null;
    } catch {
      this._payload = null;
    }
  }

  _num(v) {
    if (typeof v === 'number') return Number.isFinite(v) ? v : 0;
    if (typeof v === 'string') {
      const n = Number(v.replace(/,/g, '').replace(/%$/, '').trim());
      return Number.isFinite(n) ? n : 0;
    }
    return 0;
  }

  _destroyAllCharts() {
    for (const chart of this._charts.values()) {
      try { chart.destroy(); } catch { /* ignore */ }
    }
    this._charts.clear();
  }

  _syncCharts() {
    const activeKeys = new Set(this._chartSpecs.keys());
    for (const [key, chart] of this._charts.entries()) {
      if (!activeKeys.has(key)) {
        try { chart.destroy(); } catch { /* ignore */ }
        this._charts.delete(key);
      }
    }
    const streaming = this.dataset.streaming === 'true';
    for (const [key, spec] of this._chartSpecs.entries()) {
      const canvas = this.querySelector(`canvas[data-chart-key="${key}"]`);
      if (!canvas) continue;
      const existing = this._charts.get(key);
      if (existing) {
        if (existing.canvas === canvas) continue;
        try { existing.destroy(); } catch { /* ignore */ }
        this._charts.delete(key);
      }
      const config = spec.buildConfig(canvas, streaming);
      try {
        const instance = new Chart(canvas, config);
        this._charts.set(key, instance);
      } catch {
        // Never let a single chart throw break the rest of the chat message.
      }
    }
  }

  updated() {
    this._syncCharts();
  }

  render() {
    this._chartSpecs = new Map();
    this._chartSeq = 0;
    this._tableSeq = 0;
    if (!this._payload || !Array.isArray(this._payload.blocks)) return '';
    return html`<div style="display:flex; flex-direction:column; gap:10px; margin:8px 0; width:100%;">
      ${this._payload.blocks.map((b) => this._renderBlock(b))}
    </div>`;
  }

  _renderBlock(block, depth = 0) {
    if (!block || typeof block !== 'object' || depth > 4) return '';
    switch (block.type) {
      case 'kpi_row': return this._kpiRow(block);
      case 'data_table': return this._dataTable(block);
      case 'comparison_card': return this._comparisonCard(block);
      case 'bar_chart': return this._barChart(block);
      case 'line_chart': return this._lineChart(block);
      case 'vertical_bar_chart': return this._vBarChart(block);
      case 'pie_chart': return this._pieChart(block);
      case 'gantt_chart': return this._ganttChart(block);
      case 'tabs': return this._tabs(block, depth);
      default: return '';
    }
  }

  _card(title, inner) {
    return html`<div style="width:100%; box-sizing:border-box; border:1px solid rgba(255,255,255,0.1); border-radius:12px; padding:12px 14px; background:rgba(255,255,255,0.03);">
      ${title ? html`<div style="font-size:0.8rem; font-weight:700; color:#a5b4fc; margin-bottom:10px; letter-spacing:0.01em;">${title}</div>` : ''}
      ${inner}
    </div>`;
  }

  _kpiRow(block) {
    const items = Array.isArray(block.items) ? block.items : [];
    if (!items.length) return '';
    return html`<div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(120px, 1fr)); gap:8px; width:100%;">
      ${items.map((it) => {
        const c = TONES[it.tone] || TONES.blue;
        return html`<div style="border:1px solid rgba(255,255,255,0.08); border-top:2px solid ${withAlpha(c, 0.7)}; border-radius:10px; padding:9px 11px; background:rgba(255,255,255,0.03);">
          <div style="font-size:0.65rem; color:var(--text-muted, #94a3b8); text-transform:uppercase; letter-spacing:0.05em;">${it.label ?? ''}</div>
          <div style="font-size:1.2rem; font-weight:700; color:${c}; font-variant-numeric:tabular-nums; margin-top:2px;">${it.value ?? ''}</div>
          ${it.subtext ? html`<div style="font-size:0.68rem; color:var(--text-muted, #94a3b8); margin-top:2px;">${it.subtext}</div>` : ''}
        </div>`;
      })}
    </div>`;
  }

  _getTableState(tableId) {
    return this._tableState[tableId] || { query: '', sortKey: null, sortDir: 'asc' };
  }

  _setTableState(tableId, patch) {
    const prev = this._getTableState(tableId);
    this._tableState = { ...this._tableState, [tableId]: { ...prev, ...patch } };
  }

  _dataTable(block) {
    const tableId = `t${this._tableSeq++}`;
    const cols = Array.isArray(block.columns) ? block.columns : [];
    const rawRows = Array.isArray(block.rows) ? block.rows : [];
    const st = this._getTableState(tableId);

    let rows = rawRows;
    const q = (st.query || '').trim().toLowerCase();
    if (q) {
      rows = rows.filter((r) => cols.some((c) => String(r?.[c.key] ?? '').toLowerCase().includes(q)));
    }
    if (st.sortKey) {
      const k = st.sortKey;
      const dir = st.sortDir === 'desc' ? -1 : 1;
      rows = [...rows].sort((a, b) => {
        const av = a?.[k];
        const bv = b?.[k];
        const an = Number(String(av ?? '').replace(/,/g, '').replace(/%$/, ''));
        const bn = Number(String(bv ?? '').replace(/,/g, '').replace(/%$/, ''));
        if (Number.isFinite(an) && Number.isFinite(bn) && av !== '' && bv !== '') {
          return (an - bn) * dir;
        }
        return String(av ?? '').localeCompare(String(bv ?? '')) * dir;
      });
    }

    const colMax = {};
    for (const c of cols) {
      if (c.render === 'bar') {
        const vals = rawRows.map((r) => Math.abs(this._num(r?.[c.key])));
        colMax[c.key] = this._num(c.max) || Math.max(1e-9, ...vals);
      }
    }

    const toggleSort = (key) => {
      if (st.sortKey !== key) this._setTableState(tableId, { sortKey: key, sortDir: 'desc' });
      else if (st.sortDir === 'desc') this._setTableState(tableId, { sortKey: key, sortDir: 'asc' });
      else this._setTableState(tableId, { sortKey: null, sortDir: 'asc' });
    };

    const showSearch = rawRows.length >= 6;
    return this._card(block.title, html`
      ${showSearch ? html`<div style="margin-bottom:8px;">
        <input type="search" placeholder="Filter rows…" .value="${st.query}"
          @input="${(e) => this._setTableState(tableId, { query: e.target.value })}"
          style="width:100%; box-sizing:border-box; padding:5px 10px; font-size:0.75rem; border-radius:8px; border:1px solid rgba(255,255,255,0.12); background:rgba(0,0,0,0.22); color:#e2e8f0; outline:none;" />
      </div>` : ''}
      <div style="overflow-x:auto;">
        <table style="border-collapse:collapse; font-size:0.8rem; width:100%; font-variant-numeric:tabular-nums;">
          <thead>
            <tr>${cols.map((c) => {
              const arrow = st.sortKey === c.key ? (st.sortDir === 'desc' ? ' ↓' : ' ↑') : '';
              return html`<th @click="${() => toggleSort(c.key)}" title="Click to sort"
                style="text-align:left; padding:6px 8px; border-bottom:1px solid rgba(255,255,255,0.14); color:#a5b4fc; font-size:0.72rem; cursor:pointer; user-select:none; white-space:nowrap;">
                ${c.label ?? c.key}${arrow}
              </th>`;
            })}</tr>
          </thead>
          <tbody>
            ${rows.length ? rows.map((r, i) => html`<tr style="${i % 2 ? 'background:rgba(255,255,255,0.02);' : ''}">
              ${cols.map((c) => html`<td style="padding:6px 8px; border-bottom:1px solid rgba(255,255,255,0.05);">${this._cell(r || {}, c, colMax)}</td>`)}
            </tr>`) : html`<tr><td colspan="${Math.max(1, cols.length)}" style="padding:10px 8px; color:#94a3b8; font-size:0.75rem; text-align:center;">No matching rows</td></tr>`}
          </tbody>
        </table>
      </div>
    `);
  }

  _cell(row, col, colMax) {
    const v = row[col.key];
    if (col.render === 'bar') {
      const n = this._num(v);
      const pct = Math.max(0, Math.min(100, Math.round((Math.abs(n) / (colMax[col.key] || 1)) * 100)));
      const c = n < 0 ? '#f43f5e' : (TONES[col.tone] || TONES.emerald);
      return html`<div style="display:flex; align-items:center; gap:8px; min-width:96px;">
        <div style="flex:1; min-width:48px; height:6px; border-radius:99px; background:rgba(255,255,255,0.08); overflow:hidden;">
          <div style="height:100%; width:${pct}%; border-radius:99px; background:${c};"></div>
        </div>
        <span style="font-family:ui-monospace,monospace; font-size:0.72rem; white-space:nowrap;">${v ?? ''}</span>
      </div>`;
    }
    if (col.render === 'badge') {
      const c = BADGE_COLORS[String(v ?? '').toLowerCase()] || '#64748b';
      return html`<span style="display:inline-block; padding:1px 8px; border-radius:99px; font-size:0.7rem; color:${c}; background:${c}22; border:1px solid ${c}44;">${v ?? ''}</span>`;
    }
    if (col.render === 'mono') {
      return html`<span style="font-family:ui-monospace,monospace; font-size:0.75rem;">${v ?? ''}</span>`;
    }
    return v ?? '';
  }

  _comparisonCard(block) {
    const subjects = Array.isArray(block.subjects) ? block.subjects : [];
    const metrics = Array.isArray(block.metrics) ? block.metrics : [];
    return this._card(block.title, html`<div style="overflow-x:auto;">
      <table style="border-collapse:collapse; font-size:0.8rem; width:100%; font-variant-numeric:tabular-nums;">
        <thead>
          <tr><th style="padding:6px 8px; text-align:left; border-bottom:1px solid rgba(255,255,255,0.12);"></th>
            ${subjects.map((s) => html`<th style="padding:6px 8px; text-align:left; color:#a5b4fc; font-size:0.74rem; border-bottom:1px solid rgba(255,255,255,0.12);">${s ?? ''}</th>`)}</tr>
        </thead>
        <tbody>
          ${metrics.map((m, i) => html`<tr style="${i % 2 ? 'background:rgba(255,255,255,0.02);' : ''}">
            <td style="padding:6px 8px; color:var(--text-muted, #94a3b8); font-size:0.74rem; border-bottom:1px solid rgba(255,255,255,0.05);">${m.label ?? ''}</td>
            ${(m.values || []).map((v, j) => html`<td style="padding:6px 8px; border-bottom:1px solid rgba(255,255,255,0.05); ${j === m.winner_index ? 'background:rgba(52,211,153,0.12); color:#34d399; font-weight:600;' : ''}">${v ?? ''}${j === m.winner_index ? ' ✓' : ''}</td>`)}
          </tr>`)}
        </tbody>
      </table>
    </div>`);
  }

  _registerChart(key, heightPx, buildConfig) {
    this._chartSpecs.set(key, { buildConfig });
    return html`<div style="position:relative; width:100%; height:${heightPx}px; min-height:140px;">
      <canvas data-chart-key="${key}" style="display:block; width:100%; height:100%;"></canvas>
    </div>`;
  }

  _barChart(block) {
    const items = (Array.isArray(block.items) ? block.items : [])
      .map((it) => ({ label: String(it?.label ?? ''), value: this._num(it?.value), tone: it?.tone }))
      .filter((it) => it.label !== '' || it.value !== 0);
    if (!items.length) return '';

    const key = `c${this._chartSeq++}`;
    const unit = block.unit || '';
    const colors = items.map((it) => CT[it.tone] || CT.blue);
    const heightPx = Math.max(170, Math.min(440, items.length * 36 + 54));
    const maxLabelLen = Math.max(...items.map((it) => `${fmtNum(it.value)}${unit ? ' ' + unit : ''}`.length), 4);
    const rightPad = Math.min(96, Math.max(44, maxLabelLen * 8 + 14));

    return this._card(block.title, this._registerChart(key, heightPx, (_canvas, streaming) => ({
      type: 'bar',
      data: {
        labels: items.map((it) => it.label),
        datasets: [{
          label: block.title || 'Value',
          data: items.map((it) => it.value),
          backgroundColor: colors.map((c) => withAlpha(c, 0.72)),
          hoverBackgroundColor: colors.map((c) => withAlpha(c, 0.95)),
          borderColor: colors,
          borderWidth: 1.5,
          borderRadius: 6,
          borderSkipped: false,
          maxBarThickness: 28,
        }],
      },
      options: {
        indexAxis: 'y',
        responsive: true,
        maintainAspectRatio: false,
        animation: streaming ? false : { duration: 280 },
        layout: { padding: { right: rightPad, top: 4, bottom: 2, left: 2 } },
        plugins: {
          legend: { display: false },
          tooltip: baseTooltip(unit),
          openuiValueLabels: { enabled: true, unit },
        },
        scales: {
          x: {
            beginAtZero: true,
            grid: { color: GRID_COLOR },
            border: { display: false },
            ticks: {
              color: TICK_COLOR,
              font: { family: FONT_FAMILY, size: 11 },
              callback: (v) => fmtNum(v),
            },
          },
          y: {
            grid: { display: false },
            border: { display: false },
            ticks: {
              color: LABEL_COLOR,
              font: { family: FONT_FAMILY, size: 11 },
              callback: function (value) {
                return truncateLabel(this.getLabelForValue(value), 26);
              },
            },
          },
        },
      },
      plugins: [valueLabelsPlugin],
    })));
  }

  _vBarChart(block) {
    const labels = Array.isArray(block.labels) ? block.labels.map((l) => String(l ?? '')) : [];
    const series = Array.isArray(block.series) ? block.series : [];
    if (!labels.length || !series.length) return '';

    const key = `c${this._chartSeq++}`;
    const unit = block.unit || '';
    const multi = series.length > 1;
    const showValLabels = !multi && labels.length <= 10;

    const datasets = series.map((s, si) => {
      const color = CT[s?.tone] || PALETTE[si % PALETTE.length];
      return {
        label: String(s?.name ?? `Series ${si + 1}`),
        data: (Array.isArray(s?.values) ? s.values : []).map((v) => this._num(v)),
        backgroundColor: withAlpha(color, 0.72),
        hoverBackgroundColor: withAlpha(color, 0.96),
        borderColor: color,
        borderWidth: 1.5,
        borderRadius: 6,
        borderSkipped: false,
        maxBarThickness: multi ? 30 : 42,
      };
    });

    return this._card(block.title, this._registerChart(key, 240, (canvas, streaming) => {
      const narrow = (canvas.parentElement?.clientWidth || canvas.clientWidth || 480) < 420;
      return {
      type: 'bar',
      data: { labels, datasets },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: streaming ? false : { duration: 280 },
        interaction: { mode: 'index', intersect: false },
        layout: { padding: { top: showValLabels ? 20 : 6, right: 8, left: 2, bottom: 2 } },
        plugins: {
          legend: {
            display: multi,
            position: 'top',
            align: 'start',
            labels: {
              color: LABEL_COLOR,
              boxWidth: 10,
              boxHeight: 10,
              usePointStyle: true,
              pointStyle: 'rectRounded',
              font: { family: FONT_FAMILY, size: 11 },
              padding: 12,
            },
          },
          tooltip: baseTooltip(unit),
          openuiValueLabels: { enabled: showValLabels, unit },
        },
        scales: {
          x: {
            grid: { display: false },
            border: { display: false },
            ticks: {
              color: TICK_COLOR,
              font: (ctx) => ({ family: FONT_FAMILY, size: (ctx.chart?.width || 480) < 420 ? 10 : 11 }),
              minRotation: narrow ? 28 : 0,
              maxRotation: narrow ? 45 : 30,
              autoSkip: true,
              autoSkipPadding: 8,
              maxTicksLimit: narrow ? 6 : 10,
              callback: function (value) {
                const isNarrow = (this.chart?.width || 480) < 420;
                return truncateLabel(this.getLabelForValue(value), isNarrow ? 9 : 16);
              },
            },
          },
          y: {
            beginAtZero: true,
            grid: { color: GRID_COLOR },
            border: { display: false },
            ticks: {
              color: TICK_COLOR,
              font: { family: FONT_FAMILY, size: 11 },
              callback: (v) => `${fmtNum(v)}${unit ? ' ' + unit : ''}`,
            },
          },
        },
      },
      plugins: [valueLabelsPlugin],
    }; }));
  }

  _lineChart(block) {
    const labels = Array.isArray(block.labels) ? block.labels.map((l) => String(l ?? '')) : [];
    const series = Array.isArray(block.series) ? block.series : [];
    if (!labels.length || !series.length) return '';

    const key = `c${this._chartSeq++}`;
    const unit = block.unit || '';
    const multi = series.length > 1;
    const fillArea = block.area !== false && !multi;

    return this._card(block.title, this._registerChart(key, 240, (canvas, streaming) => {
      const ctx2d = canvas.getContext('2d');
      const datasets = series.map((s, si) => {
        const color = CT[s?.tone] || PALETTE[si % PALETTE.length];
        let bg = withAlpha(color, 0.14);
        if (fillArea && ctx2d) {
          const grad = ctx2d.createLinearGradient(0, 0, 0, 220);
          grad.addColorStop(0, withAlpha(color, 0.30));
          grad.addColorStop(1, withAlpha(color, 0.01));
          bg = grad;
        }
        return {
          label: String(s?.name ?? `Series ${si + 1}`),
          data: (Array.isArray(s?.values) ? s.values : []).map((v) => this._num(v)),
          borderColor: color,
          backgroundColor: bg,
          fill: fillArea,
          tension: 0.32,
          borderWidth: 2.5,
          pointRadius: labels.length <= 16 ? 3.5 : 2,
          pointHoverRadius: 6,
          pointBackgroundColor: color,
          pointBorderColor: '#0f172a',
          pointBorderWidth: 1.5,
        };
      });

      return {
        type: 'line',
        data: { labels, datasets },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          animation: streaming ? false : { duration: 280 },
          interaction: { mode: 'index', intersect: false },
          layout: { padding: { top: 10, right: 10, left: 2, bottom: 2 } },
          plugins: {
            legend: {
              display: multi,
              position: 'top',
              align: 'start',
              labels: {
                color: LABEL_COLOR,
                boxWidth: 10,
                boxHeight: 10,
                usePointStyle: true,
                font: { family: FONT_FAMILY, size: 11 },
                padding: 12,
              },
            },
            tooltip: baseTooltip(unit),
          },
          scales: {
            x: {
              grid: { display: false },
              border: { display: false },
              ticks: {
                color: TICK_COLOR,
                font: { family: FONT_FAMILY, size: 11 },
                autoSkip: true,
                maxTicksLimit: 8,
                maxRotation: 30,
                callback: function (value) {
                  return truncateLabel(this.getLabelForValue(value), 14);
                },
              },
            },
            y: {
              grid: { color: GRID_COLOR },
              border: { display: false },
              ticks: {
                color: TICK_COLOR,
                font: { family: FONT_FAMILY, size: 11 },
                callback: (v) => `${fmtNum(v)}${unit ? ' ' + unit : ''}`,
              },
            },
          },
        },
      };
    }));
  }

  _highlightPieSlice(chartKey, index) {
    this._hi = index;
    const chart = this._charts.get(chartKey);
    if (!chart) return;
    if (index >= 0) {
      chart.setActiveElements([{ datasetIndex: 0, index }]);
      chart.tooltip?.setActiveElements([{ datasetIndex: 0, index }], { x: 0, y: 0 });
    } else {
      chart.setActiveElements([]);
      chart.tooltip?.setActiveElements([], { x: 0, y: 0 });
    }
    chart.update('none');
  }

  _pieChart(block) {
    const raw = (Array.isArray(block.items) ? block.items : [])
      .map((i) => ({ label: String(i?.label ?? ''), value: this._num(i?.value), tone: i?.tone }))
      .filter((i) => i.value > 0);
    if (!raw.length) return '';

    const total = raw.reduce((a, i) => a + i.value, 0);
    if (total <= 0) return '';

    const explicitTones = raw.map((i) => (i.tone && CT[i.tone] ? CT[i.tone] : null));
    const distinctExplicit = new Set(explicitTones.filter(Boolean)).size;
    const usePalette = distinctExplicit < raw.length;
    const items = raw.map((i, idx) => ({
      ...i,
      color: usePalette ? PALETTE[idx % PALETTE.length] : explicitTones[idx],
    }));

    const isDonut = block.donut !== false;
    const unit = block.unit || '';
    const key = `c${this._chartSeq++}`;

    const chartCanvas = html`<div style="position:relative; width:180px; height:180px; flex:none;">
      <canvas data-chart-key="${key}" style="display:block; width:100%; height:100%;"></canvas>
    </div>`;

    this._chartSpecs.set(key, {
      buildConfig: (_canvas, streaming) => ({
        type: isDonut ? 'doughnut' : 'pie',
        data: {
          labels: items.map((i) => i.label),
          datasets: [{
            data: items.map((i) => i.value),
            backgroundColor: items.map((i) => withAlpha(i.color, 0.85)),
            hoverBackgroundColor: items.map((i) => i.color),
            borderColor: 'rgba(15, 23, 42, 0.9)',
            borderWidth: 2,
            hoverOffset: 6,
          }],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          animation: streaming ? false : { duration: 280 },
          cutout: isDonut ? '64%' : 0,
          plugins: {
            legend: { display: false },
            tooltip: {
              ...baseTooltip(unit),
              callbacks: {
                label: (ctx) => {
                  const val = Number(ctx.parsed) || 0;
                  const pct = Math.round((val / total) * 100);
                  return ` ${ctx.label}: ${fmtNum(val)}${unit ? ' ' + unit : ''} (${pct}%)`;
                },
              },
            },
            openuiDonutCenter: {
              enabled: isDonut,
              valueText: fmtNum(total),
              unit,
            },
          },
        },
        plugins: [donutCenterPlugin],
      }),
    });

    return this._card(block.title, html`<div style="display:flex; gap:28px; align-items:center; flex-wrap:wrap;">
      ${chartCanvas}
      <div style="display:flex; flex-direction:column; gap:5px; font-size:0.78rem; min-width:170px; max-width:340px; flex:0 1 auto;">
        ${items.map((i, idx) => {
          const pct = Math.round((i.value / total) * 100);
          const active = this._hi === -1 || this._hi === idx;
          return html`<div style="display:flex; gap:12px; align-items:center; padding:3px 8px; border-radius:6px; cursor:default; transition:opacity 120ms ease; opacity:${active ? '1' : '0.45'}; background:${this._hi === idx ? 'rgba(255,255,255,0.06)' : 'transparent'};"
            @mouseenter="${() => this._highlightPieSlice(key, idx)}"
            @mouseleave="${() => this._highlightPieSlice(key, -1)}">
            <span style="display:flex; align-items:center; gap:8px; min-width:0; flex:1;">
              <span style="width:10px; height:10px; border-radius:3px; flex:none; background:${i.color};"></span>
              <span style="color:#cbd5e1; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;" title="${i.label}">${i.label}</span>
            </span>
            <span style="color:#94a3b8; font-variant-numeric:tabular-nums; white-space:nowrap;">${fmtNum(i.value)}${unit ? ' ' + unit : ''} · ${pct}%</span>
          </div>`;
        })}
      </div>
    </div>`);
  }

  _ganttChart(block) {
    const rawItems = Array.isArray(block.items) ? block.items : [];
    if (!rawItems.length) return '';
    const ganttKey = `g${this._tableSeq++}`;

    // Determine shared reference date for any time-only (HH:MM) entries
    let refDay = new Date();
    for (const it of rawItems) {
      const p = parseGanttMs(it?.start, null);
      if (p && !/^\d{1,2}:\d{2}/.test(String(it.start).trim())) {
        refDay = new Date(p.ms);
        break;
      }
    }

    const parsed = [];
    let hasTimeOnly = false;
    let hasDateTime = false;
    for (const it of rawItems) {
      const ps = parseGanttMs(it?.start, refDay);
      if (!ps) continue;
      if (/^\d{1,2}:\d{2}/.test(String(it.start).trim())) hasTimeOnly = true;
      if (ps.hasTime) hasDateTime = true;
      const pe = it?.end ? parseGanttMs(it.end, refDay) : null;
      let startMs = ps.ms;
      let endMs = pe ? pe.ms : startMs;
      const isDateOnlyBar = !ps.hasTime && (!pe || !pe.hasTime) && !it.milestone && endMs >= startMs;
      const explicitMilestone = Boolean(it.milestone) || (!pe);
      if (endMs < startMs) [startMs, endMs] = [endMs, startMs];
      // Date-only multi-day bars are visually inclusive of their end day
      const visualEndMs = (!explicitMilestone && isDateOnlyBar) ? endMs + DAY_MS : endMs;
      const isMilestone = explicitMilestone || visualEndMs === startMs;
      const status = isMilestone && !it.status ? 'milestone' : String(it.status || 'planned').toLowerCase();
      parsed.push({
        label: String(it.label || ''),
        group: it.group ? String(it.group) : '',
        startRaw: String(it.start),
        endRaw: String(it.end || it.start),
        startMs,
        endMs: visualEndMs,
        durationMs: Math.max(0, visualEndMs - startMs),
        isMilestone,
        status,
        color: STATUS_COLORS[status] || STATUS_COLORS.planned,
        progress: (typeof it.progress === 'number' && Number.isFinite(it.progress))
          ? Math.max(0, Math.min(100, it.progress)) : null,
        note: it.note ? String(it.note) : '',
      });
    }
    if (!parsed.length) return '';

    let minMs = Math.min(...parsed.map((i) => i.startMs));
    let maxMs = Math.max(...parsed.map((i) => i.endMs));
    const pad = hasTimeOnly || (maxMs - minMs) <= 24 * HOUR_MS ? HOUR_MS : DAY_MS * 0.5;
    minMs -= pad;
    maxMs += pad;
    const span = Math.max(HOUR_MS, maxMs - minMs);

    const ticks = buildGanttTicks(minMs, maxMs, hasTimeOnly && !hasDateTime);
    const pct = (ms) => Math.max(0, Math.min(100, ((ms - minMs) / span) * 100));
    const nowMs = Date.now();
    const showToday = nowMs >= minMs && nowMs <= maxMs;
    const todayPct = showToday ? pct(nowMs) : 0;

    // Group items while preserving order
    const hasGroups = parsed.some((i) => i.group);
    const rows = [];
    if (hasGroups) {
      const byGroup = new Map();
      for (const it of parsed) {
        const g = it.group || 'General';
        if (!byGroup.has(g)) byGroup.set(g, []);
        byGroup.get(g).push(it);
      }
      for (const [group, items] of byGroup.entries()) {
        rows.push({ kind: 'group', group, count: items.length });
        items.forEach((item) => rows.push({ kind: 'item', item }));
      }
    } else {
      parsed.forEach((item) => rows.push({ kind: 'item', item }));
    }

    const trackMinW = Math.max(360, Math.min(920, ticks.length * 66));
    const labelColW = 132;
    const statuses = [...new Set(parsed.map((i) => i.status))];
    const selectedIdx = this._ganttSelected[ganttKey];
    const selected = typeof selectedIdx === 'number' ? parsed[selectedIdx] : null;
    const selectItem = (item) => {
      const idx = parsed.indexOf(item);
      this._ganttSelected = {
        ...this._ganttSelected,
        [ganttKey]: selectedIdx === idx ? null : idx,
      };
    };

    return this._card(block.title, html`
      ${statuses.length ? html`<div style="display:flex; gap:10px; flex-wrap:wrap; margin-bottom:8px; font-size:0.68rem; color:#94a3b8;">
        ${statuses.map((st) => html`<span style="display:inline-flex; align-items:center; gap:5px; text-transform:capitalize;">
          <span style="width:9px; height:9px; border-radius:${st === 'milestone' ? '1px' : '3px'}; transform:${st === 'milestone' ? 'rotate(45deg)' : 'none'}; background:${STATUS_COLORS[st] || STATUS_COLORS.planned};"></span>
          ${st.replace(/_/g, ' ')}
        </span>`)}
        ${showToday ? html`<span style="display:inline-flex; align-items:center; gap:4px; color:#f43f5e;">┆ Today</span>` : ''}
      </div>` : ''}
      <div style="overflow-x:auto; -webkit-overflow-scrolling:touch; border:1px solid rgba(255,255,255,0.08); border-radius:8px; background:rgba(15,23,42,0.45);">
        <div style="min-width:${labelColW + trackMinW}px;">
          <!-- Header axis row -->
          <div style="display:grid; grid-template-columns:${labelColW}px 1fr; border-bottom:1px solid rgba(255,255,255,0.1); background:rgba(15,23,42,0.85);">
            <div style="position:sticky; left:0; z-index:3; background:#141b2d; padding:6px 8px; font-size:0.68rem; font-weight:600; color:#94a3b8; border-right:1px solid rgba(255,255,255,0.08);">Task</div>
            <div style="position:relative; height:26px;">
              ${ticks.map((t) => html`<span style="position:absolute; left:${pct(t.ms)}%; top:5px; transform:translateX(-2px); font-size:0.64rem; color:#94a3b8; white-space:nowrap;">${t.label}</span>`)}
            </div>
          </div>
          <!-- Body rows -->
          ${rows.map((r) => {
            if (r.kind === 'group') {
              return html`<div style="display:grid; grid-template-columns:${labelColW}px 1fr; background:rgba(99,102,241,0.08); border-bottom:1px solid rgba(255,255,255,0.06);">
                <div style="position:sticky; left:0; z-index:2; background:#1a223a; padding:4px 8px; font-size:0.68rem; font-weight:700; color:#a5b4fc; border-right:1px solid rgba(255,255,255,0.08); overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">${r.group} (${r.count})</div>
                <div></div>
              </div>`;
            }
            const it = r.item;
            const isSel = selected === it;
            const leftP = pct(it.startMs);
            const widthP = Math.max(1.2, pct(it.endMs) - leftP);
            return html`<div @click="${() => selectItem(it)}"
              style="display:grid; grid-template-columns:${labelColW}px 1fr; border-bottom:1px solid rgba(255,255,255,0.05); cursor:pointer; background:${isSel ? 'rgba(99,102,241,0.12)' : 'transparent'};">
              <div title="${it.label}" style="position:sticky; left:0; z-index:2; background:${isSel ? '#1d2642' : '#111827'}; padding:7px 8px; font-size:0.72rem; color:#e2e8f0; border-right:1px solid rgba(255,255,255,0.08); overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">${it.label}</div>
              <div style="position:relative; height:30px;">
                ${ticks.map((t) => html`<span style="position:absolute; left:${pct(t.ms)}%; top:0; bottom:0; width:1px; background:rgba(255,255,255,0.05);"></span>`)}
                ${showToday ? html`<span style="position:absolute; left:${todayPct}%; top:0; bottom:0; width:0; border-left:1.5px dashed rgba(244,63,94,0.75); z-index:1;"></span>` : ''}
                ${it.isMilestone ? html`
                  <span title="${it.label}: ${it.startRaw}"
                    style="position:absolute; left:${leftP}%; top:50%; width:12px; height:12px; background:${it.color}; border:1.5px solid #0f172a; transform:translate(-50%, -50%) rotate(45deg); z-index:2; box-shadow:0 0 0 2px ${withAlpha(it.color, 0.28)};"></span>
                ` : html`
                  <div title="${it.label}: ${it.startRaw} → ${it.endRaw}"
                    style="position:absolute; left:${leftP}%; width:${widthP}%; top:50%; height:16px; transform:translateY(-50%); border-radius:4px; background:${withAlpha(it.color, 0.35)}; border:1px solid ${it.color}; overflow:hidden; z-index:2; display:flex; align-items:center;">
                    ${it.progress !== null ? html`<div style="position:absolute; left:0; top:0; bottom:0; width:${it.progress}%; background:${withAlpha(it.color, 0.72)};"></div>` : ''}
                    ${widthP >= 12 ? html`<span style="position:relative; z-index:1; padding:0 5px; font-size:0.62rem; font-weight:600; color:#f8fafc; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">${it.progress !== null ? `${Math.round(it.progress)}%` : fmtGanttDuration(it.durationMs, false)}</span>` : ''}
                  </div>
                `}
              </div>
            </div>`;
          })}
        </div>
      </div>
      ${selected ? html`<div style="margin-top:8px; padding:8px 10px; border-radius:8px; background:rgba(255,255,255,0.04); border:1px solid rgba(255,255,255,0.08); font-size:0.74rem; color:#cbd5e1; display:flex; flex-wrap:wrap; gap:6px 14px; align-items:center;">
        <strong style="color:#f8fafc;">${selected.label}</strong>
        ${selected.group ? html`<span style="color:#a5b4fc;">${selected.group}</span>` : ''}
        <span style="font-family:ui-monospace,monospace; color:#94a3b8;">${selected.startRaw}${selected.isMilestone ? '' : ` → ${selected.endRaw}`}</span>
        <span style="color:${selected.color}; font-weight:600;">${fmtGanttDuration(selected.durationMs, selected.isMilestone)} · ${selected.status.replace(/_/g, ' ')}</span>
        ${selected.progress !== null ? html`<span>${Math.round(selected.progress)}% done</span>` : ''}
        ${selected.note ? html`<span style="flex-basis:100%; color:#94a3b8;">${selected.note}</span>` : ''}
      </div>` : html`<div style="margin-top:6px; font-size:0.66rem; color:#64748b;">Tap a bar or milestone for details · Scroll horizontally for full range</div>`}
    `);
  }

  _tabs(block, depth) {
    const tabs = Array.isArray(block.tabs) ? block.tabs : [];
    if (!tabs.length) return '';
    const active = Math.min(this._activeTab, tabs.length - 1);
    return html`<div style="width:100%;">
      <div style="display:flex; gap:6px; margin-bottom:8px; flex-wrap:wrap;">
        ${tabs.map((t, i) => html`<button style="padding:4px 12px; border-radius:99px; font-size:0.75rem; font-weight:600; cursor:pointer; border:1px solid ${i === active ? 'rgba(99,102,241,0.65)' : 'rgba(255,255,255,0.1)'}; background:${i === active ? 'rgba(99,102,241,0.2)' : 'transparent'}; color:${i === active ? '#a5b4fc' : 'var(--text-muted, #94a3b8)'};"
          @click="${() => { this._activeTab = i; }}">${t.label ?? `Tab ${i + 1}`}</button>`)}
      </div>
      <div style="display:flex; flex-direction:column; gap:10px;">
        ${(tabs[active]?.blocks || []).map((b) => this._renderBlock(b, depth + 1))}
      </div>
    </div>`;
  }
}

if (!customElements.get('openui-renderer')) {
  customElements.define('openui-renderer', OpenUiRenderer);
}
