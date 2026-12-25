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

function validateUiNode(node, depth = 0) {
  if (depth > 6) throw new Error('too deep');
  if (typeof node !== 'object' || node === null || Array.isArray(node)) throw new Error('node must be object');
  // loose Chart component variant → blocks
  const ct = String(node.chart_type || '').toLowerCase();
  if (String(node.component || node.type || '').toLowerCase() === 'chart' &&
      ['pie', 'line', 'bar', 'column', 'vertical'].includes(ct) && Array.isArray(node.data) && node.data.length) {
    const pairs = node.data.filter((d) => d && typeof d === 'object')
      .map((d) => [String(d.label ?? ''), Number(d.value ?? 0)]);
    if (ct === 'pie') node = { type: 'blocks', blocks: [{ type: 'pie_chart', title: node.title, items: pairs.map(([label, value]) => ({ label, value })) }] };
    else {
      const btype = ct === 'line' ? 'line_chart' : 'vertical_bar_chart';
      node = { type: 'blocks', blocks: [{ type: btype, title: node.title, labels: pairs.map((p) => p[0]), series: [{ name: node.title || 'value', values: pairs.map((p) => p[1]) }] }] };
    }
  }
  if (Array.isArray(node.blocks) && typeof node.type !== 'string') node.type = 'blocks';
  const KNOWN_BLOCKS = ['kpi_row', 'data_table', 'comparison_card', 'tabs', 'bar_chart',
                        'line_chart', 'vertical_bar_chart', 'pie_chart'];
  if (KNOWN_BLOCKS.includes(node.type)) { node = { type: 'blocks', blocks: [node] }; }
  if (typeof node.type !== 'string' || !node.type.trim()) throw new Error('missing type');
  if (node.type === 'blocks' || Array.isArray(node.blocks)) {
    node.type = 'blocks';
    if (!Array.isArray(node.blocks)) throw new Error('bad blocks');
    const known = ['kpi_row', 'data_table', 'comparison_card', 'tabs', 'bar_chart',
                   'line_chart', 'vertical_bar_chart', 'pie_chart'];
    node.blocks = node.blocks
      .filter(b => b && typeof b === 'object' && known.includes(b.type))
      .map(b => {
        if (b.type === 'data_table' && Array.isArray(b.columns) && b.columns.every(c => typeof c === 'string')) {
          const keys = b.columns.map((c, i) => (String(c).trim().toLowerCase().replace(/\s+/g, '_')) || ('c' + i));
          const rows = Array.isArray(b.rows) && b.rows.every(r => Array.isArray(r))
            ? b.rows.map(r => Object.fromEntries(keys.map((k, j) => [k, r[j]]))) : b.rows;
          return { ...b, columns: keys.map((k, i) => ({ key: k, label: b.columns[i] })), rows };
        }
        if (['bar_chart', 'pie_chart', 'vertical_bar_chart', 'line_chart'].includes(b.type)) {
          const data = b.data || b.values || b.points;
          if (Array.isArray(data) && data.length) {
            const items = data
              .map(d => Array.isArray(d) ? { label: String(d[0]), value: Number(d[1]) }
                : d && typeof d === 'object' ? { label: String(d.label ?? d.name ?? d.category), value: Number(d.value ?? d.val ?? d.count) }
                : null)
              .filter(x => x && Number.isFinite(x.value));
            if (items.length) {
              if ((b.type === 'bar_chart' || b.type === 'pie_chart') && !(Array.isArray(b.items) && b.items.length)) b = { ...b, items };
              else if (!(Array.isArray(b.labels) && Array.isArray(b.series)))
                b = { ...b, labels: items.map(i => i.label), series: b.series || [{ name: 'value', values: items.map(i => i.value) }] };
            }
          }
        }
        return b;
      });
    if (!node.blocks.length) throw new Error('no valid blocks');
    return node;
  }
  if (node.props !== undefined && (typeof node.props !== 'object' || node.props === null || Array.isArray(node.props))) throw new Error('bad props');
  if (node.children !== undefined && !Array.isArray(node.children)) throw new Error('bad children');
  return node;
}

function renderUiNode(node) {
  if (node.type === 'blocks') {
    // Reactive rich blocks (kpi_row, data_table, comparison_card, tabs, bar_chart)
    return `<openui-renderer data-payload="${encodeURIComponent(JSON.stringify(node))}"></openui-renderer>`;
  }
  const props = node.props || {};
  // table: props.columns (strings or {key,label}) + children rows with cells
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
  const children = (node.children || []).map(renderUiNode).join('');
  return `<div style="border:1px solid rgba(99,102,241,0.3); border-radius:8px; padding:10px; margin:8px 0; background:rgba(99,102,241,0.06);">` +
    `<div style="font-size:0.7rem; font-weight:700; color:#a5b4fc; margin-bottom:6px;">OpenUI · ${esc(node.type)}</div>${body}${children}</div>`;
}

export function formatMessage(ctx, text) {
  if (!text) return '';

  // Escape HTML first
  let htmlContent = text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');

  const placeholders = [];
  let placeholderCounter = 0;

  function savePlaceholder(html, type = 'BLOCK') {
    const id = `__PLACEHOLDER_${type}_${placeholderCounter++}__`;
    placeholders.push({ id, html });
    return id;
  }

  // -0. Strip imitated tool-call XML the model sometimes prints as text
  htmlContent = htmlContent.replace(/&lt;tool_call&gt;[\s\S]*?&lt;\/tool_call&gt;/g, '').replace(/&lt;tool_call&gt;[\s\S]*$/, '');

  // -1. Auto-chart: user asked for a chart but model emitted none → build from its markdown table.
  const lastUserMsg = [...(ctx?.messages || [])].reverse().find(m => m.role === 'user');
  const uq = String(lastUserMsg?.content || '');
  const want = /pie/i.test(uq) ? 'pie' : /line|trend/i.test(uq) ? 'line' : /(bar|column|graph)/i.test(uq) ? 'bar' : null;
  if (want && !/```[\s\S]*?"type"\s*:\s*"(pie_chart|vertical_bar_chart|line_chart|bar_chart)"[\s\S]*?```/.test(text)) {
    let rows = null, head = null;
    const fm = htmlContent.match(/```(?:ui|json)?\s*([\s\S]*?)```/);
    if (fm) {
      try {
        const o = JSON.parse(fm[1]);
        const tb = (o.blocks || [o]).find(b => b && b.type === 'data_table');
        if (tb && Array.isArray(tb.rows)) {
          const cols = tb.columns;
          if (Array.isArray(cols) && cols.every(c => typeof c === 'string')) {
            const keys = cols.map((c, i) => String(c).trim().toLowerCase().replace(/\s+/g, '_') || ('c' + i));
            head = cols.slice();
            rows = tb.rows.filter(r => Array.isArray(r)).map(r => r.slice());
          } else if (Array.isArray(cols) && cols.every(c => c && typeof c === 'object')) {
            const keys = cols.map(c => c.key);
            head = cols.map(c => c.label || c.key);
            rows = tb.rows.filter(r => r && typeof r === 'object').map(r => keys.map(k => r[k]));
          }
        }
      } catch { /* fall back to markdown */ }
    }
    if (!rows) {
      const tbl = [];
      for (const ln of htmlContent.split('\n')) {
        if (/^\s*\|/.test(ln)) tbl.push(ln.trim().split('|').slice(1, -1).map(c => c.trim()));
        else if (/^\S+(\s{2,}\S+)+$/.test(ln.trim())) tbl.push(ln.trim().split(/\s{2,}/));
        else if (tbl.length) break;
      }
      const filt = tbl.filter(r => r.length && !r.every(c => /^:?-{2,}:?$/.test(c)));
      if (filt.length >= 2) { head = filt[0]; rows = filt.slice(1); }
    }
    if (rows && rows.length >= 2) {
      const body = rows;
      let vIdx = -1;
      for (let j = 1; j < head.length; j++) {
        if (body.every(r => r[j] !== undefined && r[j] !== '' && Number.isFinite(Number(r[j])))) { vIdx = j; break; }
      }
      if (vIdx === -1) vIdx = head.length - 1;
      const labels = body.map(r => r[0]).filter(Boolean);
      const values = body.map(r => Number(r[vIdx])).filter(Number.isFinite);
      if (labels.length && values.length && labels.length === values.length) {
        const block = want === 'pie'
          ? { type: 'pie_chart', title: 'Auto chart', items: labels.map((l, i) => ({ label: l, value: values[i] })) }
          : { type: want === 'line' ? 'line_chart' : 'vertical_bar_chart', title: 'Auto chart', labels,
              series: [{ name: head[vIdx] || 'value', values }] };
        htmlContent += savePlaceholder(renderUiNode({ type: 'blocks', blocks: [block] }), 'OPENUI');
      }
    }
  }

  // 0. OpenUI blocks — validate; render component or strip (Markdown fallback).
  // Lenient extraction mirrors the backend: ```ui first, then ```json / bare
  // fences whose body parses to a UI signature ({blocks:[...]} or component tree).
  let uiStart = htmlContent.indexOf('```ui');
  let fenceLen = 5;
  if (uiStart === -1) {
    const pos = { i: 0 };
    while (pos.i < htmlContent.length) {
      const s = htmlContent.indexOf('```', pos.i);
      if (s === -1) break;
      const e = htmlContent.indexOf('```', s + 3);
      const raw = htmlContent.slice(s + 3, e === -1 ? undefined : e).replace(/^\s*[a-zA-Z0-9_-]*\n/, '');
      pos.i = e === -1 ? htmlContent.length : e + 3;
      let obj = null;
      try { obj = JSON.parse(raw); } catch { continue; }
      if (obj && typeof obj === 'object' && (Array.isArray(obj.blocks)
        || (typeof obj.type === 'string' && (obj.props !== undefined || obj.children !== undefined)))) {
        uiStart = s; fenceLen = 3;
        break;
      }
    }
  }
  if (uiStart !== -1) {
    const uiEnd = htmlContent.indexOf('```', uiStart + fenceLen);
    const raw = (uiEnd === -1 ? htmlContent.slice(uiStart + fenceLen) : htmlContent.slice(uiStart + fenceLen, uiEnd)).replace(/^\s*[a-zA-Z0-9_-]*\n/, '');
    let card = '';
    try {
      const node = validateUiNode(JSON.parse(raw));
      card = savePlaceholder(renderUiNode(node), 'OPENUI');
    } catch (e) { /* malformed → strip silently, Markdown fallback */ }
    htmlContent = htmlContent.slice(0, uiStart) + (uiEnd === -1 ? '' : htmlContent.slice(uiEnd + 3)) + card;
  }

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
