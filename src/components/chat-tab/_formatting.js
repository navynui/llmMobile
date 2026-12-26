/**
 * Pure formatting functions for chat messages.
 * All functions are stateless — they receive data and return HTML.
 */

export function parseThinkingAndContent(ctx, m) {
  if (!m) return { thinking: '', response: '', isThinking: false };

  // 1. If the message already has reasoning_content populated during streaming
  if (m.thinking !== undefined) {
    return {
      thinking: m.thinking,
      response: m.content || '',
      isThinking: m.isThinking || false
    };
  }

  // 2. Fallback to parsing inline <think> tags for backward compatibility or loaded history
  const content = m.content || '';
  const thinkStart = content.indexOf('<think>');
  const thinkEnd = content.indexOf('</think>');

  if (thinkStart !== -1) {
    if (thinkEnd !== -1) {
      // Thinking has completed
      const thinking = content.slice(thinkStart + 7, thinkEnd).trim();
      const response = content.slice(thinkEnd + 8).trim();
      return { thinking, response, isThinking: false };
    } else {
      // Thinking is currently in progress
      const thinking = content.slice(thinkStart + 7).trim();
      return { thinking, response: '', isThinking: true };
    }
  } else {
    // No thinking block found
    return { thinking: '', response: content, isThinking: false };
  }
}

export function scrollToBottom(ctx) {
  setTimeout(() => {
    const container = ctx.shadowRoot.querySelector('.chat-container');
    if (container) {
      container.scrollTop = container.scrollHeight;
    }
    // Auto-scroll any active thinking content boxes
    const thinkingBoxes = ctx.shadowRoot.querySelectorAll('.thinking-content');
    thinkingBoxes.forEach(box => {
      box.scrollTop = box.scrollHeight;
    });
  }, 50);
}

export function formatMath(ctx, mathText) {
  if (!mathText) return '';

  let formatted = mathText;

  // Greek letters and math symbols
  const symbols = {
    '\\\\pi': 'π',
    '\\\\alpha': 'α',
    '\\\\beta': 'β',
    '\\\\gamma': 'γ',
    '\\\\theta': 'θ',
    '\\\\lambda': 'λ',
    '\\\\sigma': 'σ',
    '\\\\omega': 'ω',
    '\\\\infty': '∞',
    '\\\\approx': '≈',
    '\\\\neq': '≠',
    '\\\\le': '≤',
    '\\\\ge': '≥',
    '\\\\times': '×',
    '\\\\div': '÷',
    '\\\\pm': '±',
    '\\\\cdot': '·',
    '\\\\partial': '∂',
    '\\\\sum': '∑',
    '\\\\int': '∫',
    '\\\\delta': 'δ',
    '\\\\Delta': 'Δ',
    '\\\\mu': 'μ',
    '\\\\phi': 'φ',
    '\\\\tau': 'τ',
    '\\\\epsilon': 'ε'
  };

  // Square roots: \sqrt{x}
  formatted = formatted.replace(/\\sqrt\{([^}]+)\}/g, '√<span style="border-top: 1px solid var(--text-primary); margin-left: 1px; padding-top: 1px; display: inline-block; line-height: 0.95;">$1</span>');
  formatted = formatted.replace(/\\sqrt/g, '√');

  for (const [key, val] of Object.entries(symbols)) {
    formatted = formatted.replace(new RegExp(key, 'g'), val);
  }

  // TeX font styling commands
  formatted = formatted.replace(/\\mathbf\{([^}]+)\}/g, '<strong>$1</strong>');
  formatted = formatted.replace(/\\mathit\{([^}]+)\}/g, '<em>$1</em>');
  formatted = formatted.replace(/\\mathrm\{([^}]+)\}/g, '<span style="font-style: normal;">$1</span>');
  formatted = formatted.replace(/\\dots/g, '...');
  formatted = formatted.replace(/\\ldots/g, '...');

  // Fractions rac{num}{den} -> <span class="frac"><sup>num</sup><sub>den</sub></span>
  formatted = formatted.replace(/\\frac\{([^}]+)\}\{([^}]+)\}/g, '<span class="frac"><sup>$1</sup><sub>$2</sub></span>');

  // Handle simple inline division fractions like a/b or 22/7 inside math
  formatted = formatted.replace(/(\d+)\/(\d+)/g, '<span class="frac"><sup>$1</sup><sub>$2</sub></span>');
  formatted = formatted.replace(/([A-Za-z])\/([A-Za-z]|\d+)/g, '<span class="frac"><sup>$1</sup><sub>$2</sub></span>');

  // Superscripts ^abc or ^{abc}
  formatted = formatted.replace(/\^\{([^}]+)\}/g, '<sup>$1</sup>');
  formatted = formatted.replace(/\^([0-9a-zA-Z+-]+)/g, '<sup>$1</sup>');

  // Subscripts _abc or _{abc}
  formatted = formatted.replace(/_\{([^}]+)\}/g, '<sub>$1</sub>');
  formatted = formatted.replace(/_([0-9a-zA-Z+-]+)/g, '<sub>$1</sub>');

  return formatted;
}

export function formatTableCell(ctx, cell) {
  if (!cell) return '';
  let formatted = cell;

  // Inline code `code`
  formatted = formatted.replace(/`([^`]+)`/g, '<code>$1</code>');

  // Inline Math: $ ... $ or \( ... \)
  formatted = formatted.replace(/\$([^\$]+)\$/g, (match, math) => {
    return `<span class="math-inline">${formatMath(ctx, math.trim())}</span>`;
  });
  formatted = formatted.replace(/\\\((.*?)\\\)/g, (match, math) => {
    return `<span class="math-inline">${formatMath(ctx, math.trim())}</span>`;
  });

  // Bold (**bold**)
  formatted = formatted.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');

  // Italic (*italic*)
  formatted = formatted.replace(/\*([^*]+)\*/g, '<em>$1</em>');

  return formatted;
}

export function parseMarkdownTable(ctx, rows) {
  if (rows.length < 2) {
    return rows.join('\n');
  }

  const parseRow = (row) => {
    const cells = row.split('|').map(c => c.trim());
    if (cells[0] === '') cells.shift();
    if (cells[cells.length - 1] === '') cells.pop();
    return cells;
  };

  const headerCells = parseRow(rows[0]);
  const separatorRow = rows[1];

  const alignmentCells = parseRow(separatorRow);
  const alignments = alignmentCells.map(cell => {
    if (cell.startsWith(':') && cell.endsWith(':')) return 'center';
    if (cell.endsWith(':')) return 'right';
    return 'left';
  });

  let html = '<div class="table-container"><table>';

  // Header
  html += '<thead><tr>';
  headerCells.forEach((cell, idx) => {
    const align = alignments[idx] || 'left';
    html += `<th style="text-align: ${align}">${formatTableCell(ctx, cell)}</th>`;
  });
  html += '</tr></thead>';

  // Body
  html += '<tbody>';
  for (let i = 2; i < rows.length; i++) {
    const bodyCells = parseRow(rows[i]);
    if (bodyCells.length === 0) continue;
    html += '<tr>';
    for (let j = 0; j < headerCells.length; j++) {
      const cell = bodyCells[j] || '';
      const align = alignments[j] || 'left';
      html += `<td style="text-align: ${align}">${formatTableCell(ctx, cell)}</td>`;
    }
    html += '</tr>';
  }
  html += '</tbody></table></div>';
  return html;
}

// ── OpenUI rendering + validation (Phase 6, mirrors services/rag/openui.py) ──

function esc(s) {
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

const KNOWN_BLOCKS = [
  'kpi_row', 'data_table', 'comparison_card', 'tabs', 'bar_chart',
  'line_chart', 'vertical_bar_chart', 'pie_chart', 'gantt_chart',
];
const CHART_BLOCK_TYPES = new Set([
  'bar_chart', 'pie_chart', 'vertical_bar_chart', 'line_chart', 'gantt_chart',
]);

const GANTT_INTENT_RE = /\b(?:gantt|timeline|schedule\s+chart|roadmap)\b|(?:ไทม์ไลน์|แกนต์|แผนงานแบบกราฟ)/i;
const PIE_INTENT_RE = /\b(?:pie|donut|doughnut)\s+(?:chart|graph|plot|diagram)\b|\b(?:as|into|with|make|draw|show|plot)\s+(?:a\s+)?(?:pie|donut|doughnut)\b/i;
const LINE_INTENT_RE = /\b(?:line|area|trend)\s+(?:chart|graph|plot|diagram)\b|\b(?:as|into|with|make|draw|show|plot)\s+(?:a\s+)?(?:line|area|trend)\b|\bplot\b.{0,40}\btrend\b/i;
const BAR_INTENT_RE = /\b(?:vertical\s+|horizontal\s+)?(?:bar|column)\s+(?:chart|graph|plot|diagram)\b|\b(?:as|into|with|make|draw|show|plot)\s+(?:a\s+)?(?:vertical\s+|horizontal\s+)?(?:bar|column)\b|\b(?:charts?|graphs?|visuali[sz]e)\b|\bplot\s+(?:the|a|my|all|top|each|their|these|those|this|it|score|scores|speed|latency|tok|tokens|trend|comparison)\b/i;

export function detectChartIntent(query) {
  const q = String(query || '').trim();
  if (!q) return null;
  if (GANTT_INTENT_RE.test(q)) return 'gantt';
  if (PIE_INTENT_RE.test(q)) return 'pie';
  if (LINE_INTENT_RE.test(q)) return 'line';
  if (BAR_INTENT_RE.test(q)) return 'bar';
  return null;
}

const GANTT_DATE_RE = /^(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}(?:[T ]\d{1,2}:\d{2}(?::\d{2})?)?|\d{1,2}:\d{2}(?::\d{2})?)$/;

function ganttTimeKey(v) {
  if (v === null || v === undefined || typeof v === 'boolean') return null;
  const s = String(v).replace(/^\*\*|\*\*$/g, '').trim();
  if (!s) return null;
  const core = s.replace(/(?:Z|[+-]\d{2}:?\d{2})$/, '').trim();
  return GANTT_DATE_RE.test(core) ? core.replace(/\//g, '-') : null;
}

function normalizeGantt(b) {
  const rawItems = b.items || b.tasks || b.events || b.activities || b.schedule;
  if (!Array.isArray(rawItems) || !rawItems.length) return null;
  const items = [];
  for (const raw of rawItems) {
    if (!raw || typeof raw !== 'object') continue;
    const label = raw.label ?? raw.name ?? raw.task ?? raw.title ?? raw.activity ?? raw.event;
    const startRaw = raw.start ?? raw.start_date ?? raw.from ?? raw.begin ?? raw.date;
    const endRaw = raw.end ?? raw.end_date ?? raw.to ?? raw.finish ?? raw.due;
    let start = ganttTimeKey(startRaw);
    if (!label || !start) continue;
    let end = endRaw ? ganttTimeKey(endRaw) : null;
    const milestone = Boolean(raw.milestone) || end === null;
    if (end === null) {
      end = start;
    } else if (start.length === end.length && end < start) {
      [start, end] = [end, start];
    }
    const item = { label: String(label).trim(), start, end };
    if (milestone) item.milestone = true;
    const group = raw.group ?? raw.category ?? raw.ship ?? raw.phase ?? raw.section;
    if (group) item.group = String(group).trim();
    if (typeof raw.status === 'string' && raw.status.trim()) item.status = raw.status.trim().toLowerCase();
    const prog = toFloat(raw.progress);
    if (prog !== null) item.progress = Math.max(0, Math.min(100, prog));
    const note = raw.note ?? raw.notes ?? raw.description;
    if (typeof note === 'string' && note.trim()) item.note = note.trim();
    items.push(item);
  }
  return items.length ? { ...b, type: 'gantt_chart', items } : null;
}

function toFloat(v) {
  if (typeof v === 'boolean' || v === null || v === undefined) return null;
  if (typeof v === 'number') return Number.isFinite(v) ? v : null;
  if (typeof v === 'string') {
    let s = v.trim().replace(/,/g, '').replace(/^\*\*|\*\*$/g, '').trim();
    s = s.replace(/%$/, '').trim();
    if (!s) return null;
    const n = Number(s);
    if (Number.isFinite(n)) return n;
    // Allow simple value + unit tokens like "42.5 t/s" or "18.2 ms" in table parsing
    const m = s.match(/^(-?\d+(?:\.\d+)?)\s*(?:t\/s|tok\/s|tokens\/s|ms|s|gb|mb|kb|gib|mib|%)?$/i);
    if (m) {
      const u = Number(m[1]);
      return Number.isFinite(u) ? u : null;
    }
  }
  return null;
}

function isLooseChartObj(obj) {
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) return false;
  const ct = String(obj.chart_type || '').toLowerCase();
  const comp = String(obj.component || obj.type || '').toLowerCase();
  return (
    comp === 'chart' &&
    ['pie', 'donut', 'doughnut', 'line', 'bar', 'horizontal', 'column', 'vertical'].includes(ct) &&
    Array.isArray(obj.data) &&
    obj.data.length > 0
  );
}

function isUiJsonObj(obj) {
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) return false;
  if (obj.type === 'blocks' || Array.isArray(obj.blocks)) return true;
  if (KNOWN_BLOCKS.includes(obj.type)) return true;
  if (isLooseChartObj(obj)) return true;
  if (typeof obj.type === 'string' && (obj.props !== undefined || obj.children !== undefined)) return true;
  return false;
}

function chartShapeOk(b) {
  if (!Array.isArray(b.labels) || !b.labels.length) return false;
  if (!Array.isArray(b.series) || !b.series.length) return false;
  return b.series.every((s) =>
    s && typeof s === 'object' &&
    Array.isArray(s.values) &&
    s.values.length === b.labels.length &&
    s.values.every((v) => toFloat(v) !== null)
  );
}

function pieOk(b) {
  if (!Array.isArray(b.items) || !b.items.length) return false;
  let total = 0;
  let count = 0;
  for (const i of b.items) {
    if (!i || typeof i !== 'object') continue;
    const val = toFloat(i.value);
    if (val === null || val <= 0) continue;
    total += val;
    count++;
  }
  return count > 0 && total > 0;
}

function barOk(b) {
  if (!Array.isArray(b.items) || !b.items.length) return false;
  return b.items.some((i) => i && typeof i === 'object' && toFloat(i.value) !== null);
}

function normalizeChartItems(data) {
  const out = [];
  for (const d of data || []) {
    let label, rawVal, tone;
    if (Array.isArray(d) && d.length >= 2) {
      [label, rawVal] = d;
    } else if (d && typeof d === 'object') {
      label = d.label ?? d.name ?? d.category;
      rawVal = d.value ?? d.val ?? d.count;
      tone = d.tone;
    } else {
      continue;
    }
    const val = toFloat(rawVal);
    if (label === null || label === undefined || val === null) continue;
    const item = { label: String(label), value: val };
    if (typeof tone === 'string' && tone.trim()) item.tone = tone.trim();
    out.push(item);
  }
  return out;
}

function normalizeBlock(b) {
  if (!b || typeof b !== 'object' || !KNOWN_BLOCKS.includes(b.type)) return null;
  if (b.type === 'data_table') {
    if (!Array.isArray(b.columns) || !Array.isArray(b.rows)) return null;
    if (b.columns.length && b.columns.every((c) => typeof c === 'string')) {
      const keys = b.columns.map((c, i) => String(c).trim().toLowerCase().replace(/\s+/g, '_') || `c${i}`);
      const rows = b.rows.every((r) => Array.isArray(r))
        ? b.rows.map((r) => Object.fromEntries(keys.map((k, j) => [k, r[j]])))
        : b.rows;
      return { ...b, columns: keys.map((k, i) => ({ key: k, label: b.columns[i] })), rows };
    }
    return b;
  }
  if (b.type === 'kpi_row') {
    return Array.isArray(b.items) && b.items.length && b.items.every((i) => i && typeof i === 'object') ? b : null;
  }
  if (b.type === 'comparison_card') {
    return Array.isArray(b.subjects) && Array.isArray(b.metrics) ? b : null;
  }
  if (b.type === 'tabs') {
    if (!Array.isArray(b.tabs)) return null;
    const tabs = b.tabs
      .filter((t) => t && typeof t === 'object' && Array.isArray(t.blocks))
      .map((t) => ({ ...t, blocks: t.blocks.map(normalizeBlock).filter(Boolean) }))
      .filter((t) => t.blocks.length);
    return tabs.length ? { ...b, tabs } : null;
  }
  if (b.type === 'gantt_chart') {
    return normalizeGantt(b);
  }
  if (CHART_BLOCK_TYPES.has(b.type)) {
    const data = b.data || b.values || b.points;
    if (Array.isArray(data) && data.length) {
      const items = normalizeChartItems(data);
      if (items.length) {
        if ((b.type === 'bar_chart' || b.type === 'pie_chart') && !(Array.isArray(b.items) && b.items.length)) {
          b = { ...b, items };
        } else if (!(Array.isArray(b.labels) && Array.isArray(b.series))) {
          b = {
            ...b,
            labels: items.map((i) => i.label),
            series: b.series || [{ name: b.title || 'value', values: items.map((i) => i.value) }],
          };
        }
      }
    }
    if (b.type === 'bar_chart' || b.type === 'pie_chart') {
      if (!Array.isArray(b.items)) return null;
      const items = b.items
        .filter((i) => i && typeof i === 'object')
        .map((i) => ({ ...i, label: String(i.label ?? i.name ?? ''), value: toFloat(i.value) }))
        .filter((i) => i.value !== null && (b.type !== 'pie_chart' || i.value > 0));
      b = { ...b, items };
      return b.type === 'pie_chart' ? (pieOk(b) ? b : null) : (barOk(b) ? b : null);
    }
    if (!Array.isArray(b.labels) || !Array.isArray(b.series)) return null;
    const series = b.series
      .filter((s) => s && typeof s === 'object' && Array.isArray(s.values))
      .map((s) => ({ ...s, values: s.values.map(toFloat) }))
      .filter((s) => s.values.length === b.labels.length && s.values.every((v) => v !== null));
    b = { ...b, series };
    return chartShapeOk(b) ? b : null;
  }
  return null;
}

function validateUiNode(node, depth = 0) {
  if (depth > 6) throw new Error('too deep');
  if (typeof node !== 'object' || node === null || Array.isArray(node)) throw new Error('node must be object');
  if (isLooseChartObj(node)) {
    const ct = String(node.chart_type || '').toLowerCase();
    const items = normalizeChartItems(node.data);
    if (!items.length) throw new Error('empty chart data');
    if (ct === 'pie' || ct === 'donut' || ct === 'doughnut') {
      node = { type: 'blocks', blocks: [{ type: 'pie_chart', title: node.title, unit: node.unit, donut: ct !== 'pie', items }] };
    } else if (ct === 'horizontal') {
      node = { type: 'blocks', blocks: [{ type: 'bar_chart', title: node.title, unit: node.unit, items }] };
    } else {
      const btype = ct === 'line' ? 'line_chart' : 'vertical_bar_chart';
      node = {
        type: 'blocks',
        blocks: [{
          type: btype,
          title: node.title,
          unit: node.unit,
          labels: items.map((p) => p.label),
          series: [{ name: node.title || 'value', values: items.map((p) => p.value) }],
        }],
      };
    }
  }
  if (Array.isArray(node.blocks) && typeof node.type !== 'string') node = { ...node, type: 'blocks' };
  if (KNOWN_BLOCKS.includes(node.type)) node = { type: 'blocks', blocks: [node] };
  if (typeof node.type !== 'string' || !node.type.trim()) throw new Error('missing type');
  if (node.type === 'blocks' || Array.isArray(node.blocks)) {
    if (!Array.isArray(node.blocks)) throw new Error('bad blocks');
    const blocks = node.blocks.map(normalizeBlock).filter(Boolean);
    if (!blocks.length) throw new Error('no valid blocks');
    return { type: 'blocks', blocks };
  }
  if (node.props !== undefined && (typeof node.props !== 'object' || node.props === null || Array.isArray(node.props))) throw new Error('bad props');
  if (node.children !== undefined && !Array.isArray(node.children)) throw new Error('bad children');
  return node;
}

function renderUiNode(node, streaming = false) {
  if (node.type === 'blocks') {
    const streamAttr = streaming ? ' data-streaming="true"' : '';
    return `<openui-renderer${streamAttr} data-payload="${encodeURIComponent(JSON.stringify(node))}"></openui-renderer>`;
  }
  const props = node.props || {};
  if (Array.isArray(props.columns) && Array.isArray(node.children)) {
    const cols = props.columns.map(c => typeof c === 'string' ? { key: c, label: c } : { key: c.key ?? c.label, label: c.label ?? c.key });
    const th = c => `<th style="text-align:left; padding:3px 8px; border-bottom:1px solid rgba(255,255,255,0.15); color:#a5b4fc;">${esc(c.label)}</th>`;
    const rows = node.children.slice(0, 50).map(r => {
      const cells = Array.isArray(r.props?.cells) ? r.props.cells : [];
      return `<tr>${cols.map((c, i) => `<td style="padding:3px 8px; border-bottom:1px solid rgba(255,255,255,0.06);">${esc(String(cells[i] ?? ''))}</td>`).join('')}</tr>`;
    }).join('');
    return `<div style="border:1px solid rgba(99,102,241,0.3); border-radius:8px; padding:10px; margin:8px 0; background:rgba(99,102,241,0.06);">` +
      (props.title || props.caption ? `<div style="font-size:0.75rem; font-weight:700; color:#a5b4fc; margin-bottom:6px;">${esc(props.title || props.caption)}</div>` : '') +
      `<table style="border-collapse: collapse; font-size: 0.8rem; width: 100%;"><tr>${cols.map(th).join('')}</tr>${rows}</table></div>`;
  }
  const rowsKey = ['rows', 'items', 'records', 'data'].find(k => Array.isArray(props[k]));
  let body = '';
  if (rowsKey && props[rowsKey].length && typeof props[rowsKey][0] === 'object') {
    const cols = Object.keys(props[rowsKey][0]);
    body += `<table style="border-collapse: collapse; font-size: 0.8rem; width: 100%;">` +
      `<tr>${cols.map(c => `<th style="text-align:left; padding:3px 8px; border-bottom:1px solid rgba(255,255,255,0.15); color:#a5b4fc;">${esc(c)}</th>`).join('')}</tr>` +
      props[rowsKey].slice(0, 50).map(r => `<tr>${cols.map(c => `<td style="padding:3px 8px; border-bottom:1px solid rgba(255,255,255,0.06);">${esc(r[c])}</td>`).join('')}</tr>`).join('') +
      '</table>';
  } else {
    for (const [k, v] of Object.entries(props)) {
      if (v === null || typeof v === 'object') continue;
      body += `<div style="font-size:0.8rem;"><span style="color:var(--text-muted);">${esc(k)}:</span> ${esc(v)}</div>`;
    }
  }
  const children = (node.children || []).map(c => renderUiNode(c, streaming)).join('');
  return `<div style="border:1px solid rgba(99,102,241,0.3); border-radius:8px; padding:10px; margin:8px 0; background:rgba(99,102,241,0.06);">` +
    `<div style="font-size:0.7rem; font-weight:700; color:#a5b4fc; margin-bottom:6px;">OpenUI · ${esc(node.type)}</div>${body}${children}</div>`;
}

function buildAutoGanttFromTable(head, rows, requireEnd = false) {
  if (!Array.isArray(head) || !Array.isArray(rows) || rows.length < 2) return null;
  const hStr = head.map((h) => String(h || '').replace(/^\*\*|\*\*$/g, '').trim());
  const labelRe = /(?:label|name|task|title|activity|event|ship|item|project|รายการ|งาน|กิจกรรม|ชื่อ|เรือ)/i;
  const startRe = /(?:start|from|begin|date|เริ่ม|วันที่เริ่ม)/i;
  const endRe = /(?:end|to|finish|due|สิ้นสุด|จบ|วันที่สิ้นสุด)/i;
  const groupRe = /(?:group|category|fleet|phase|section|unit|กลุ่ม|กองเรือ|หน่วยงาน)/i;
  const statusRe = /(?:status|state|สถานะ)/i;

  let startIdx = hStr.findIndex((h) => startRe.test(h));
  let endIdx = hStr.findIndex((h, i) => i !== startIdx && endRe.test(h));
  if (startIdx === -1) return null;
  if (requireEnd && endIdx === -1) return null;
  let labelIdx = hStr.findIndex((h, i) => i !== startIdx && i !== endIdx && labelRe.test(h));
  if (labelIdx === -1) labelIdx = [0, 1, 2].find((i) => i < hStr.length && i !== startIdx && i !== endIdx) ?? 0;
  const groupIdx = hStr.findIndex((h, i) => i !== startIdx && i !== endIdx && i !== labelIdx && groupRe.test(h));
  const statusIdx = hStr.findIndex((h, i) => i !== startIdx && i !== endIdx && i !== labelIdx && statusRe.test(h));

  const items = [];
  for (const r of rows) {
    const label = String(r?.[labelIdx] ?? '').replace(/^\*\*|\*\*$/g, '').trim();
    let start = ganttTimeKey(r?.[startIdx]);
    if (!label || !start) continue;
    let end = endIdx !== -1 ? ganttTimeKey(r?.[endIdx]) : null;
    if (requireEnd && !end) continue;
    const milestone = end === null;
    if (end === null) end = start;
    else if (start.length === end.length && end < start) [start, end] = [end, start];
    const it = { label, start, end };
    if (milestone) it.milestone = true;
    if (groupIdx !== -1 && r?.[groupIdx]) it.group = String(r[groupIdx]).replace(/^\*\*|\*\*$/g, '').trim();
    if (statusIdx !== -1 && r?.[statusIdx]) it.status = String(r[statusIdx]).replace(/^\*\*|\*\*$/g, '').trim().toLowerCase();
    items.push(it);
  }
  return items.length >= 2 ? { type: 'gantt_chart', title: 'Timeline', items } : null;
}

function maybeWrapTableWithTimelineTab(node, streaming) {
  if (streaming || !node || node.type !== 'blocks' || !Array.isArray(node.blocks)) return node;
  if (node.blocks.some((b) => b.type === 'gantt_chart')) return node;
  const blocks = node.blocks.map((b) => {
    if (b.type !== 'data_table' || !Array.isArray(b.columns) || !Array.isArray(b.rows)) return b;
    const head = b.columns.map((c) => c.label || c.key);
    const rows = b.rows.map((r) => b.columns.map((c) => r?.[c.key]));
    const gantt = buildAutoGanttFromTable(head, rows, true);
    if (!gantt) return b;
    gantt.title = b.title ? `${b.title} — Timeline` : 'Timeline';
    return {
      type: 'tabs',
      tabs: [
        { label: 'Table', blocks: [b] },
        { label: 'Timeline', blocks: [gantt] },
      ],
    };
  });
  return { ...node, blocks };
}

function buildAutoChartFromTable(head, rows, want) {
  if (!Array.isArray(head) || !Array.isArray(rows) || rows.length < 2) return null;
  if (want === 'gantt') {
    return buildAutoGanttFromTable(head, rows, false);
  }
  let vIdx = -1;
  for (let j = 1; j < head.length; j++) {
    const parsedCol = rows.map((r) => toFloat(r[j]));
    if (parsedCol.every((n) => n !== null)) { vIdx = j; break; }
  }
  if (vIdx === -1) vIdx = head.length - 1;
  const pairs = rows
    .map((r) => ({ label: String(r[0] ?? '').replace(/^\*\*|\*\*$/g, '').trim(), value: toFloat(r[vIdx]) }))
    .filter((p) => p.label && p.value !== null);
  if (pairs.length < 2) return null;
  const metric = String(head[vIdx] || 'Value').replace(/^\*\*|\*\*$/g, '').trim();
  const labels = pairs.map((p) => p.label);
  const values = pairs.map((p) => p.value);
  if (want === 'pie') {
    const pos = pairs.filter((p) => p.value > 0);
    if (!pos.length) return null;
    return { type: 'pie_chart', title: metric, donut: true, items: pos };
  }
  if (want === 'line') {
    return { type: 'line_chart', title: metric, labels, series: [{ name: metric, values }] };
  }
  // Use horizontal bar_chart when labels are long; vertical otherwise.
  const longLabels = labels.some((l) => l.length > 14);
  if (longLabels) {
    return { type: 'bar_chart', title: metric, items: pairs };
  }
  return { type: 'vertical_bar_chart', title: metric, labels, series: [{ name: metric, values }] };
}

export function formatMessage(ctx, text, options = {}) {
  if (!text) return '';

  const streaming = options.done === false;
  const placeholders = [];
  let placeholderCounter = 0;

  function savePlaceholder(html, type = 'BLOCK') {
    const id = `__PLACEHOLDER_${type}_${placeholderCounter++}__`;
    placeholders.push({ id, html });
    return id;
  }

  // -0. Strip imitated tool-call XML the model sometimes prints as text (raw or escaped)
  let working = text
    .replace(/<tool_call>[\s\S]*?<\/tool_call>/g, '')
    .replace(/<tool_call>[\s\S]*$/, '')
    .replace(/&lt;tool_call&gt;[\s\S]*?&lt;\/tool_call&gt;/g, '')
    .replace(/&lt;tool_call&gt;[\s\S]*$/, '');

  // 0. Extract ALL OpenUI fences from RAW text BEFORE HTML escaping
  //    (prevents double-escaping labels/titles containing &, <, >).
  let hasChartBlock = false;
  let fallbackTable = null;
  let out = '';
  let scanPos = 0;
  while (scanPos < working.length) {
    const s = working.indexOf('```', scanPos);
    if (s === -1) {
      out += working.slice(scanPos);
      break;
    }
    const e = working.indexOf('```', s + 3);
    const fenceSection = e === -1 ? working.slice(s + 3) : working.slice(s + 3, e);
    const nextPos = e === -1 ? working.length : e + 3;
    const nl = fenceSection.indexOf('\n');
    const lang = nl === -1 ? '' : fenceSection.slice(0, nl).trim().toLowerCase();
    const body = nl === -1 ? fenceSection : fenceSection.slice(nl + 1);

    if (lang === 'ui') {
      out += working.slice(scanPos, s);
      try {
        let node = validateUiNode(JSON.parse(body));
        if (node.type === 'blocks' && Array.isArray(node.blocks)) {
          if (node.blocks.some((b) => CHART_BLOCK_TYPES.has(b.type))) hasChartBlock = true;
          if (!fallbackTable) fallbackTable = node.blocks.find((b) => b.type === 'data_table') || null;
          if (!streaming && !options.prompt?.match(GANTT_INTENT_RE)) {
            node = maybeWrapTableWithTimelineTab(node, streaming);
          }
        }
        out += '\n\n' + savePlaceholder(renderUiNode(node, streaming), 'OPENUI') + '\n\n';
      } catch {
        // Malformed ```ui fence → strip silently (Markdown fallback)
      }
      scanPos = nextPos;
      continue;
    }

    if (lang === '' || lang === 'json' || lang === 'openui') {
      let obj = null;
      try { obj = JSON.parse(body); } catch { obj = null; }
      if (obj && isUiJsonObj(obj)) {
        out += working.slice(scanPos, s);
        try {
          const node = validateUiNode(obj);
          if (node.type === 'blocks' && Array.isArray(node.blocks)) {
            if (node.blocks.some((b) => CHART_BLOCK_TYPES.has(b.type))) hasChartBlock = true;
            if (!fallbackTable) fallbackTable = node.blocks.find((b) => b.type === 'data_table') || null;
          }
          out += '\n\n' + savePlaceholder(renderUiNode(node, streaming), 'OPENUI') + '\n\n';
        } catch {
          // Malformed UI JSON → strip silently
        }
        scanPos = nextPos;
        continue;
      }
      if (lang === 'json' && obj && typeof obj === 'object' && 'ui' in obj) {
        out += working.slice(scanPos, s);
        scanPos = nextPos;
        continue;
      }
    }

    // Regular code fence — keep verbatim for escaping & CODE_BLOCK pass below.
    out += working.slice(scanPos, nextPos);
    scanPos = nextPos;
  }

  // 0.5. Auto-chart fallback (only on completed messages with an explicit paired prompt)
  const promptForTurn = options.prompt;
  const want = (!streaming && promptForTurn) ? detectChartIntent(promptForTurn) : null;
  if (want && !hasChartBlock) {
    let head = null;
    let rows = null;
    if (fallbackTable && Array.isArray(fallbackTable.columns) && Array.isArray(fallbackTable.rows)) {
      const cols = fallbackTable.columns;
      head = cols.map((c) => c.label || c.key);
      rows = fallbackTable.rows.map((r) => cols.map((c) => r?.[c.key]));
    } else {
      const tbl = [];
      for (const ln of out.split('\n')) {
        if (/^\s*\|/.test(ln)) tbl.push(ln.trim().split('|').slice(1, -1).map((c) => c.trim()));
        else if (/^\S+(\s{2,}\S+)+$/.test(ln.trim())) tbl.push(ln.trim().split(/\s{2,}/));
        else if (tbl.length) break;
      }
      const filt = tbl.filter((r) => r.length && !r.every((c) => /^:?-{2,}:?$/.test(c)));
      if (filt.length >= 2) { head = filt[0]; rows = filt.slice(1); }
    }
    const autoBlock = buildAutoChartFromTable(head, rows, want);
    if (autoBlock) {
      out += '\n\n' + savePlaceholder(renderUiNode({ type: 'blocks', blocks: [autoBlock] }, false), 'OPENUI') + '\n\n';
    }
  }

  // Escape HTML on the remaining Markdown prose
  let htmlContent = out
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');

  // 1. Code blocks (```code```)
  htmlContent = htmlContent.replace(/```([\s\S]*?)```/g, (match, code) => {
    return savePlaceholder(`<pre><code>${code.trim()}</code></pre>`, 'CODE_BLOCK');
  });

  // 2. Inline code (`code`)
  htmlContent = htmlContent.replace(/`([^`]+)`/g, (match, code) => {
    return savePlaceholder(`<code>${code}</code>`, 'CODE_INLINE');
  });

  // 2.25. Markdown links [text](url) — save before URL regex fires
  htmlContent = htmlContent.replace(
    /\[([^\]]+)\]\(([^)]+)\)/g,
    (match, text, url) => {
      const cleanUrl = url.replace(/[.,!?;:)\]}"'\u201D]+$/, '');
      return savePlaceholder(
        `<a href="${cleanUrl}" target="_blank" rel="noopener noreferrer">${text}</a>`,
        'MD_LINK'
      );
    }
  );

  // 2.6 Citation chips [OKF: path] / [DB: table]
  htmlContent = htmlContent.replace(
    /\[(OKF|DB): ([^\]]+)\]/g,
    (match, kind, ref) => savePlaceholder(
      `<span style="display:inline-block; font-size:0.68rem; font-weight:600; padding:1px 6px; margin:0 2px; border-radius:9999px; background:rgba(16,185,129,0.15); color:#34d399; border:1px solid rgba(16,185,129,0.3);">${kind}: ${esc(ref.trim())}</span>`,
      'CITE'
    )
  );

  // 2.5. Make bare URLs clickable (after code & markdown links are protected)
  htmlContent = htmlContent.replace(
    /(https?:\/\/[^\s<>"'*]+)/g,
    (match, url) => {
      // Strip trailing punctuation and HTML artifacts
      let clean = url.replace(/[.,!?;:)\]}"'\u201D]+$/, '');
      clean = clean.replace(/<!\/?[-a-z]+>?$/, '');
      const display = clean.length > 80 ? clean.slice(0, 77) + '...' : clean;
      return `<a href="${clean}" target="_blank" rel="noopener noreferrer">${display}</a>`;
    }
  );

  // 3. Block Math: $$ ... $$ or \[ ... \]
  htmlContent = htmlContent.replace(/\$\$([\s\S]*?)\$\$/g, (match, math) => {
    return savePlaceholder(`<div class="math-block">${formatMath(ctx, math.trim())}</div>`, 'MATH_BLOCK');
  });
  htmlContent = htmlContent.replace(/\\\[([\s\S]*?)\\\]/g, (match, math) => {
    return savePlaceholder(`<div class="math-block">${formatMath(ctx, math.trim())}</div>`, 'MATH_BLOCK');
  });

  // 4. Inline Math: $ ... $ or \( ... \)
  htmlContent = htmlContent.replace(/\$([^\$]+)\$/g, (match, math) => {
    return savePlaceholder(`<span class="math-inline">${formatMath(ctx, math.trim())}</span>`, 'MATH_INLINE');
  });
  htmlContent = htmlContent.replace(/\\\((.*?)\\\)/g, (match, math) => {
    return savePlaceholder(`<span class="math-inline">${formatMath(ctx, math.trim())}</span>`, 'MATH_INLINE');
  });

  // 4.5. Table parsing
  const lines = htmlContent.split('\n');
  let inTable = false;
  let tableRows = [];
  let newLines = [];

  for (let line of lines) {
    const trimmed = line.trim();
    if (trimmed.startsWith('|') && trimmed.endsWith('|')) {
      inTable = true;
      tableRows.push(trimmed);
    } else {
      if (inTable) {
        const tableHtml = parseMarkdownTable(ctx, tableRows);
        newLines.push(savePlaceholder(tableHtml, 'TABLE'));
        tableRows = [];
        inTable = false;
      }
      newLines.push(line);
    }
  }
  if (inTable) {
    const tableHtml = parseMarkdownTable(ctx, tableRows);
    newLines.push(savePlaceholder(tableHtml, 'TABLE'));
  }
  htmlContent = newLines.join('\n');

  // 4.6. Headings
  htmlContent = htmlContent.replace(/^###\s+(.*)$/gm, '<h3>$1</h3>');
  htmlContent = htmlContent.replace(/^##\s+(.*)$/gm, '<h2>$1</h2>');
  htmlContent = htmlContent.replace(/^#\s+(.*)$/gm, '<h1>$1</h1>');

  // 5. Bold (**bold**)
  htmlContent = htmlContent.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');

  // 6. Italic (*italic*)
  htmlContent = htmlContent.replace(/\*([^*]+)\*/g, '<em>$1</em>');

  // 7. Bullet lists & Numbered lists
  htmlContent = htmlContent.replace(/^\s*[-*]\s+(.+)$/gm, '<li>$1</li>');
  htmlContent = htmlContent.replace(/^\s*\d+\.\s+(.+)$/gm, '<li class="num-item">$1</li>');

  // Group adjacent <li> tags
  htmlContent = htmlContent.replace(/((?:<li>.*<\/li>\s*)+)/g, '<ul>$1</ul>');
  htmlContent = htmlContent.replace(/((?:<li class="num-item">.*<\/li>\s*)+)/g, (match) => {
    const cleanMatch = match.replace(/class="num-item"/g, '');
    return `<ol>${cleanMatch}</ol>`;
  });

  // 8. Paragraphs & Line Breaks
  const paragraphs = htmlContent.split('\n\n');
  htmlContent = paragraphs.map(p => {
    const trimmed = p.trim();
    if (!trimmed) return '';
    if (trimmed.startsWith('__PLACEHOLDER_') || trimmed.startsWith('<ul>') || trimmed.startsWith('<ol>')) {
      return trimmed;
    }
    return `<p>${trimmed.replace(/\n/g, '<br/>')}</p>`;
  }).join('\n');

  // 9. Restore placeholders in reverse order
  for (let i = placeholders.length - 1; i >= 0; i--) {
    const { id, html } = placeholders[i];
    htmlContent = htmlContent.replace(id, html);
  }

  return htmlContent;
}


// ── Prompt extraction & generate ────────────────────────────────────────────

export function extractPrompts(text) {
  if (!text) return [];
  const prompts = [];
  const seen = new Set();
  // Match lines starting with "> " which contain prompt text
  const regex = /^>\s+(.+)$/gm;
  let match;
  while ((match = regex.exec(text)) !== null) {
    const promptText = match[1].trim();
    if (promptText.length > 15 && !seen.has(promptText)) {
      seen.add(promptText);
      prompts.push(promptText);
    }
  }
  // If no > blocks found, try lines right after "Prompt:"
  if (prompts.length === 0) {
    const pRegex = /Prompt:\s*\n(?:>?\s*)(.+)$/gm;
    while ((match = pRegex.exec(text)) !== null) {
      const promptText = match[1].trim();
      if (promptText.length > 15 && !seen.has(promptText)) {
        seen.add(promptText);
        prompts.push(promptText);
      }
    }
  }
  return prompts;
}

export function promptGenerateImage(ctx, promptText) {
  if (!promptText) return;
  ctx._showMenu = false;
  try {
    localStorage.setItem('gen_prompt', promptText);
    localStorage.setItem('gen_resolution', '720x1280');
    localStorage.setItem('gen_num_images', '1');
    localStorage.setItem('gen_mode', 'zimage');
    window.location.hash = '#/generate';
  } catch (e) {
    import('../../utils/toast.js').then(m => {
      m.Toast.show(`❌ ${e.message}`, 'error');
    });
  }
}
