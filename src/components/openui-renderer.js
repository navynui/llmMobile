// <openui-renderer> — reactive rich OpenUI blocks (kpi_row, data_table,
// comparison_card, tabs, bar_chart). Payload arrives via data-payload (URI-encoded
// JSON) so it can be embedded in formatMessage's placeholder HTML.
import { LitElement, html } from 'lit';

const TONES = {
  emerald: '#34d399', blue: '#60a5fa', amber: '#fbbf24',
  purple: '#a78bfa', neutral: '#94a3b8',
};
// Spec chart palette (slightly deeper for SVG strokes)
const CT = { emerald: '#10b981', blue: '#3b82f6', amber: '#f59e0b', purple: '#a855f7', neutral: '#94a3b8' };
const GRID = 'rgba(255,255,255,0.08)';
const BADGE_COLORS = {
  frontend: TONES.blue, backend: TONES.emerald, config: TONES.amber,
  agent: TONES.purple, llm: TONES.purple, ui: TONES.purple,
};
const esc = (s) => String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

export class OpenUiRenderer extends LitElement {
  _activeTab = 0;
  _hi = -1; // hovered index (charts)

  static properties = { _activeTab: { state: true }, _hi: { state: true } };

  createRenderRoot() { return this; } // light DOM — theme vars flow through

  connectedCallback() {
    super.connectedCallback();
    try { this._payload = JSON.parse(decodeURIComponent(this.dataset.payload || '')); }
    catch { this._payload = null; }
  }

  _num(v) { const n = Number(v); return Number.isFinite(n) ? n : 0; }

  render() {
    if (!this._payload || !Array.isArray(this._payload.blocks)) return '';
    return html`<div style="display:flex; flex-direction:column; gap:10px; margin:8px 0;">
      ${this._payload.blocks.map((b) => this._renderBlock(b))}
    </div>`;
  }

  _renderBlock(block, depth = 0) {
    if (depth > 4) return '';
    switch (block.type) {
      case 'kpi_row': return this._kpiRow(block);
      case 'data_table': return this._dataTable(block);
      case 'comparison_card': return this._comparisonCard(block);
      case 'bar_chart': return this._barChart(block);
      case 'line_chart': return this._lineChart(block);
      case 'vertical_bar_chart': return this._vBarChart(block);
      case 'pie_chart': return this._pieChart(block);
      case 'tabs': return this._tabs(block, depth);
      default: return '';
    }
  }

  _card(title, inner) {
    return html`<div style="border:1px solid rgba(255,255,255,0.1); border-radius:10px; padding:10px 12px; background:rgba(255,255,255,0.03);">
      ${title ? html`<div style="font-size:0.78rem; font-weight:700; color:#a5b4fc; margin-bottom:8px;">${esc(title)}</div>` : ''}
      ${inner}
    </div>`;
  }

  _kpiRow(block) {
    return html`<div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(110px, 1fr)); gap:8px;">
      ${block.items.map((it) => {
        const c = TONES[it.tone] || TONES.neutral;
        return html`<div style="border:1px solid rgba(255,255,255,0.08); border-radius:10px; padding:8px 10px; background:rgba(255,255,255,0.03);">
          <div style="font-size:0.65rem; color:var(--text-muted, #94a3b8); text-transform:uppercase; letter-spacing:0.04em;">${esc(it.label)}</div>
          <div style="font-size:1.15rem; font-weight:700; color:${c}; font-variant-numeric:tabular-nums;">${esc(it.value)}</div>
          ${it.subtext ? html`<div style="font-size:0.68rem; color:var(--text-muted, #94a3b8);">${esc(it.subtext)}</div>` : ''}
        </div>`;
      })}
    </div>`;
  }

  _dataTable(block) {
    const cols = block.columns || [];
    const rows = block.rows || [];
    if (rows.length >= 8) {
      // compact tables hide search per spec; large ones get a simple filter
    }
    const colMax = {};
    for (const c of cols) {
      if (c.render === 'bar') {
        colMax[c.key] = this._num(c.max) || Math.max(1, ...rows.map((r) => this._num(r[c.key])));
      }
    }
    return this._card(block.title, html`<div style="overflow-x:auto;">
      <table style="border-collapse:collapse; font-size:0.8rem; width:100%; font-variant-numeric:tabular-nums;">
        <tr>${cols.map((c) => html`<th style="text-align:left; padding:4px 8px; border-bottom:1px solid rgba(255,255,255,0.12); color:#a5b4fc; font-size:0.7rem;">${esc(c.label ?? c.key)}</th>`)}</tr>
        ${rows.map((r, i) => html`<tr style="${i % 2 ? 'background:rgba(255,255,255,0.02);' : ''}">
          ${cols.map((c) => html`<td style="padding:4px 8px; border-bottom:1px solid rgba(255,255,255,0.05);">${this._cell(r, c, colMax)}</td>`)}
        </tr>`)}
      </table>
    </div>`);
  }

  _cell(row, col, colMax) {
    const v = row[col.key];
    if (col.render === 'bar') {
      const pct = Math.min(100, Math.round((this._num(v) / (colMax[col.key] || 1)) * 100));
      const c = TONES[col.tone] || TONES.emerald;
      return html`<div style="display:flex; align-items:center; gap:6px;">
        <div style="flex:1; height:5px; border-radius:3px; background:rgba(255,255,255,0.08);">
          <div style="height:100%; width:${pct}%; border-radius:3px; background:${c};"></div>
        </div>
        <span style="font-family:ui-monospace,monospace; font-size:0.72rem;">${esc(v)}</span>
      </div>`;
    }
    if (col.render === 'badge') {
      const c = BADGE_COLORS[String(v).toLowerCase()] || '#64748b';
      return html`<span style="display:inline-block; padding:1px 8px; border-radius:99px; font-size:0.7rem; color:${c}; background:${c}22; border:1px solid ${c}44;">${esc(v)}</span>`;
    }
    if (col.render === 'mono') {
      return html`<span style="font-family:ui-monospace,monospace; font-size:0.75rem;">${esc(v)}</span>`;
    }
    return esc(v);
  }

  _comparisonCard(block) {
    const subjects = block.subjects || [];
    return this._card(block.title, html`<div style="overflow-x:auto;">
      <table style="border-collapse:collapse; font-size:0.8rem; width:100%; font-variant-numeric:tabular-nums;">
        <tr><th style="padding:4px 8px; text-align:left;"></th>
          ${subjects.map((s) => html`<th style="padding:4px 8px; text-align:left; color:#a5b4fc; font-size:0.72rem;">${esc(s)}</th>`)}</tr>
        ${(block.metrics || []).map((m, i) => html`<tr style="${i % 2 ? 'background:rgba(255,255,255,0.02);' : ''}">
          <td style="padding:4px 8px; color:var(--text-muted, #94a3b8); font-size:0.72rem;">${esc(m.label)}</td>
          ${(m.values || []).map((v, j) => html`<td style="padding:4px 8px; ${j === m.winner_index ? 'background:rgba(52,211,153,0.12); color:#34d399; font-weight:600;' : ''}">${esc(v)}${j === m.winner_index ? ' ✓' : ''}</td>`)}
        </tr>`)}
      </table>
    </div>`);
  }

  _barChart(block) {
    const items = block.items || [];
    const max = Math.max(1, ...items.map((it) => this._num(it.value)));
    return this._card(block.title, items.map((it) => {
      const pct = Math.round((this._num(it.value) / max) * 100);
      const c = TONES[it.tone] || TONES.blue;
      return html`<div style="display:flex; align-items:center; gap:8px; margin:3px 0;">
        <div style="width:38%; font-size:0.72rem; color:var(--text-muted, #94a3b8); overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">${esc(it.label)}</div>
        <div style="flex:1; height:8px; border-radius:4px; background:rgba(255,255,255,0.08);">
          <div style="height:100%; width:${pct}%; border-radius:4px; background:${c};"></div>
        </div>
        <div style="width:70px; text-align:right; font-size:0.72rem; font-family:ui-monospace,monospace;">${esc(it.value)}${block.unit ? ' ' + esc(block.unit) : ''}</div>
      </div>`;
    }));
  }

  _chartCard(title, inner) { return this._card(title, inner); }

  _lineChart(block) {
    const labels = block.labels || [];
    const series = block.series || [];
    const W = 600, H = 220, PL = 10, PR = 10, PT = 14, PB = 34;
    const all = series.flatMap((s) => s.values.map(Number));
    let yMin = Math.min(0, ...all), yMax = Math.max(...all);
    if (yMax === yMin) yMax = yMin + 1;
    const pad = (yMax - yMin) * 0.08; yMax += pad;
    const X = (i) => PL + (i * (W - PL - PR)) / Math.max(1, labels.length - 1);
    const Y = (v) => PT + (H - PT - PB) * (1 - (Number(v) - yMin) / (yMax - yMin));
    const grids = [0, 1, 2, 3].map((g) => {
      const y = PT + ((H - PT - PB) * g) / 3;
      const val = (yMax - ((yMax - yMin) * g) / 3).toFixed(1);
      return html`<line x1="${PL}" y1="${y}" x2="${W - PR}" y2="${y}" stroke="${GRID}" stroke-dasharray="4 4" />
        <text x="${PL}" y="${y - 3}" fill="#94a3b8" font-size="9">${val}</text>`;
    });
    return this._chartCard(block.title, html`<div>
      ${series.length > 1 ? html`<div style="display:flex; gap:10px; margin-bottom:4px; font-size:0.68rem; color:#94a3b8;">
        ${series.map((s) => html`<span><span style="display:inline-block;width:8px;height:8px;border-radius:2px;background:${CT[s.tone] || CT.emerald};margin-right:4px;"></span>${esc(s.name)}</span>`)}
      </div>` : ''}
      <svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;">
        ${grids}
        ${series.map((s, si) => {
          const c = CT[s.tone] || CT.emerald;
          const pts = s.values.map((v, i) => `${X(i)},${Y(v)}`).join(' ');
          const area = block.area !== false && series.length === 1
            ? html`<polygon points="${PL},${H - PB} ${pts} ${W - PR},${H - PB}" fill="${c}" opacity="0.15" />` : '';
          return html`${area}<polyline points="${pts}" fill="none" stroke="${c}" stroke-width="2.5" />
            ${s.values.map((v, i) => html`<circle cx="${X(i)}" cy="${Y(v)}" r="3.5" fill="${c}"
              @mouseenter="${() => { this._hi = si * 1000 + i; }}" @mouseleave="${() => { this._hi = -1; }}" />`)}`;
        })}
        ${labels.map((l, i) => html`<text x="${X(i)}" y="${H - 12}" fill="#94a3b8" font-size="10" text-anchor="middle">${esc(String(l).slice(0, 10))}</text>`)}
        ${this._hi >= 0 ? (() => { const si = Math.floor(this._hi / 1000), i = this._hi % 1000; const s = series[si];
          return s ? html`<text x="${X(i)}" y="${Y(s.values[i]) - 8}" fill="#e2e8f0" font-size="11" text-anchor="middle">${esc(s.values[i])}${block.unit ? ' ' + esc(block.unit) : ''}</text>` : ''; })() : ''}
      </svg>
    </div>`);
  }

  _vBarChart(block) {
    const labels = block.labels || [];
    const series = block.series || [];
    const W = 600, H = 220, PB = 34, PT = 18;
    const all = series.flatMap((s) => s.values.map(Number));
    const yMax = Math.max(...all, 1);
    const slot = (W - 20) / Math.max(1, labels.length);
    const bw = Math.min(34, (slot - 8) / Math.max(1, series.length));
    const showVals = labels.length <= 8 && series.length === 1;
    return this._chartCard(block.title, html`<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;">
      ${[0, 1, 2].map((g) => { const y = PT + ((H - PT - PB) * g) / 2;
        return html`<line x1="10" y1="${y}" x2="${W - 10}" y2="${y}" stroke="${GRID}" stroke-dasharray="4 4" />`; })}
      ${labels.map((l, li) => series.map((s, si) => {
        const v = Number(s.values[li]) || 0;
        const h = ((H - PT - PB) * v) / yMax;
        const x = 10 + li * slot + (slot - bw * series.length) / 2 + si * bw;
        const c = CT[s.tone] || CT.emerald;
        const key = li * 10 + si;
        return html`<rect x="${x}" y="${H - PB - h}" width="${bw - 3}" height="${Math.max(1, h)}" rx="4"
          fill="${c}" opacity="${this._hi === key || this._hi === -1 ? 1 : 0.55}"
          @mouseenter="${() => { this._hi = key; }}" @mouseleave="${() => { this._hi = -1; }}" />${
          (showVals || this._hi === key) ? html`<text x="${x + (bw - 3) / 2}" y="${H - PB - h - 5}" fill="#94a3b8" font-size="10" text-anchor="middle">${esc(v)}${this._hi === key && block.unit ? ' ' + esc(block.unit) : ''}</text>` : ''}`;
      }))}
      ${labels.map((l, li) => html`<text x="${10 + li * slot + slot / 2}" y="${H - 12}" fill="#94a3b8" font-size="10" text-anchor="middle">${esc(String(l).slice(0, 12))}</text>`)}
    </svg>`);
  }

  _pieChart(block) {
    let items = (block.items || []).filter((i) => Number(i.value) > 0);
    if (!items.length) return '';
    const total = items.reduce((a, i) => a + Number(i.value), 0);
    const tonesSame = new Set(items.map((i) => i.tone)).size === 1;
    const palette = Object.values(CT);
    items = items.map((i, idx) => ({ ...i, tone: tonesSame ? palette[idx % palette.length] : (CT[i.tone] || CT.blue) }));
    const r = 70, C = 2 * Math.PI * r;
    let acc = 0;
    const segs = items.map((i, idx) => {
      const frac = Number(i.value) / total;
      const seg = html`<circle cx="90" cy="90" r="${r}" fill="none" stroke="${i.tone}"
        stroke-width="28" stroke-dasharray="${frac * C} ${C}" stroke-dashoffset="${-acc * C}"
        transform="rotate(-90 90 90)" opacity="${this._hi === -1 || this._hi === idx ? 1 : 0.6}" />`;
      acc += frac;
      return seg;
    });
    const piePaths = items.map((i) => {
      const frac = Number(i.value) / total;
      const a0 = acc * 2 * Math.PI - Math.PI / 2;
      acc += frac;
      const a1 = acc * 2 * Math.PI - Math.PI / 2;
      const large = frac > 0.5 ? 1 : 0;
      return html`<path d="M 90 90 L ${90 + r * Math.cos(a0)} ${90 + r * Math.sin(a0)} A ${r} ${r} 0 ${large} 1 ${90 + r * Math.cos(a1)} ${90 + r * Math.sin(a1)} Z" fill="${i.tone}" />`;
    });
    return this._chartCard(block.title, html`<div style="display:flex; gap:14px; align-items:center; flex-wrap:wrap;">
      <svg viewBox="0 0 180 180" style="width:150px;height:150px;flex:none;">${block.donut !== false ? segs : piePaths}
        ${block.donut !== false ? html`<text x="90" y="94" fill="#e2e8f0" font-size="15" text-anchor="middle" font-weight="700">${total.toFixed(1)}${block.unit ? ' ' + esc(block.unit) : ''}</text>` : ''}
      </svg>
      <div style="display:flex; flex-direction:column; gap:4px; font-size:0.72rem;">
        ${items.map((i, idx) => html`<div style="display:flex; gap:6px; align-items:center; color:#94a3b8;"
          @mouseenter="${() => { this._hi = idx; }}" @mouseleave="${() => { this._hi = -1; }}">
          <span style="width:8px;height:8px;border-radius:2px;background:${i.tone};"></span>
          ${esc(i.label)} — ${i.value} (${Math.round((Number(i.value) / total) * 100)}%)
        </div>`)}
      </div>
    </div>`);
  }

  _tabs(block, depth) {
    const tabs = block.tabs || [];
    if (!tabs.length) return '';
    const active = Math.min(this._activeTab, tabs.length - 1);
    return html`<div>
      <div style="display:flex; gap:6px; margin-bottom:8px; flex-wrap:wrap;">
        ${tabs.map((t, i) => html`<button style="padding:3px 12px; border-radius:99px; font-size:0.75rem; cursor:pointer; border:1px solid ${i === active ? 'rgba(99,102,241,0.6)' : 'rgba(255,255,255,0.1)'}; background:${i === active ? 'rgba(99,102,241,0.2)' : 'transparent'}; color:${i === active ? '#a5b4fc' : 'var(--text-muted, #94a3b8)'};"
          @click="${() => { this._activeTab = i; }}">${esc(t.label)}</button>`)}
      </div>
      ${(tabs[active]?.blocks || []).map((b) => this._renderBlock(b, depth + 1))}
    </div>`;
  }
}

if (!customElements.get('openui-renderer')) {
  customElements.define('openui-renderer', OpenUiRenderer);
}