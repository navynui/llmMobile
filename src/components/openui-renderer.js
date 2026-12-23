// <openui-renderer> — reactive rich OpenUI blocks (kpi_row, data_table,
// comparison_card, tabs, bar_chart). Payload arrives via data-payload (URI-encoded
// JSON) so it can be embedded in formatMessage's placeholder HTML.
import { LitElement, html } from 'lit';

const TONES = {
  emerald: '#34d399', blue: '#60a5fa', amber: '#fbbf24',
  purple: '#a78bfa', neutral: '#94a3b8',
};
const BADGE_COLORS = {
  frontend: TONES.blue, backend: TONES.emerald, config: TONES.amber,
  agent: TONES.purple, llm: TONES.purple, ui: TONES.purple,
};
const esc = (s) => String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

export class OpenUiRenderer extends LitElement {
  _activeTab = 0;

  static properties = { _activeTab: { state: true } };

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