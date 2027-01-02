// Chat send path: input handlers, sendMessage, clearConversation.
// Message building/updates live in _messages.js, server/model calls in _models.js,
// run persistence + streaming in _streaming.js; this file re-exports them all so
// `_logic.js` keeps importing a single module.
import { Confirm } from '../../components/_confirm.js';
import { TOOL_DEFINITIONS, RAG_TOOL_DEFINITIONS } from './_tools.js';
import { apiFetch } from '../../utils/api.js';
import { estimateContextBreakdown } from './_context.js';
import { _api } from './_models.js';
import {
  makeMessageId,
  buildApiMessages,
  buildUserContent,
  compactConversation,
  sendWithImage,
  updateAssistantMessage,
} from './_messages.js';
import {
  _saveActiveRun,
  _attachRunStream,
  cancelActiveRun,
} from './_streaming.js';

export * from './_messages.js';
export * from './_models.js';
export * from './_streaming.js';

export function handleTextareaInput(ctx, e) {
  ctx.draftText = e?.target?.value || '';
}

export function handleKeyDown(ctx, e) {
  // Send message on Enter key without shift
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    sendMessage(ctx);
  }
}

export async function sendMessage(ctx) {
  const textarea = ctx.shadowRoot.querySelector('textarea');
  if (ctx.isGenerating) return;

  let text = (textarea ? textarea.value?.trim() : '') || '';
  let base64Image = null;
  if (ctx.regeneratePrompt) { text = ctx.regeneratePrompt; ctx.regeneratePrompt = null; }

  // Hard fallback: on chat send, check if model needs reload
  const prevModel = sessionStorage.getItem('previous_model_name');
  if (prevModel) {
    try {
      const modelsResp = await fetch(_api(ctx, 'models'));
      if (modelsResp.ok) {
        const modelsData = await modelsResp.json();
        const loadedModel = modelsData.data?.find(m => 
          m.status === 'loaded' || 
          (typeof m.status === 'object' && m.status?.value === 'loaded')
        );
        if (!loadedModel) {
          console.log(`[Chat Tab] Auto-reloading previous model: ${prevModel}`);
          ctx.isGenerating = true;
          const loadRes = await fetch(_api(ctx, 'load'), {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ model: prevModel })
          });
          ctx.isGenerating = false;
          if (loadRes.ok) {
            sessionStorage.removeItem('previous_model_name');
            ctx.showReloadBanner = false;
          } else {
            console.error("[Chat Tab] Auto-reload failed on send");
          }
        }
      }
    } catch (e) {
      console.error("[Chat Tab] Auto-reload check failed", e);
      ctx.isGenerating = false;
    }
  }

  // If there's a pending image attachment, send it with the message
  if (ctx.imageAttachment && ctx.visionCapable && !ctx.imageSent) {
    base64Image = ctx.imageAttachment.base64;
    sendWithImage(ctx);
  }

  // Only proceed if there's text or an image
  if (!text && !base64Image) return;

  textarea.value = '';
  textarea.style.height = '40px';
  ctx.draftText = '';

  // Demo: render every OpenUI block at once from real ranking data (no LLM call)
  if (text.trim().toLowerCase() === 'demo' && !base64Image) {
    try {
      const data = await apiFetch('/api/benchmarks');
      const rows = (data.benchmarks || []).filter(r => r.is_tested).slice(0, 8);
      const scores = rows.map(r => Number(r.avg_score ?? r.score ?? 0));
      const tps = rows.map(r => Number(r.tokens_sec ?? 0));
      const cats = {};
      rows.forEach(r => { const c = r.category_label || 'Other'; cats[c] = (cats[c] || 0) + 1; });
      const blocks = [
        { type: 'kpi_row', items: [
          { label: 'Top score', value: String(scores[0] ?? '—'), tone: 'emerald' },
          { label: 'Models shown', value: String(rows.length), tone: 'blue' },
          { label: 'Tok/s (top)', value: String(tps[0] ?? '—'), tone: 'amber' } ] },
        { type: 'data_table', title: 'Top models (searchable & sortable)', columns: [
            { key: 'model', label: 'Model' }, { key: 'score', label: 'Score', render: 'bar' },
            { key: 'tps', label: 'Tok/s', render: 'mono' }, { key: 'cat', label: 'Category', render: 'badge' } ],
          rows: rows.map((r, i) => ({ model: r.model, score: scores[i], tps: tps[i], cat: r.category_label || 'Other' })) },
        { type: 'bar_chart', title: 'Scores (horizontal bar)', unit: 'pts',
          items: rows.map((r, i) => ({ label: String(r.model).slice(0, 24), value: scores[i] })) },
        { type: 'vertical_bar_chart', title: 'Score vs Tok/s (multi-series)',
          labels: rows.slice(0, 6).map((_, i) => `#${i + 1}`),
          series: [
            { name: 'Score', values: scores.slice(0, 6), tone: 'emerald' },
            { name: 'Tok/s', values: tps.slice(0, 6), tone: 'blue' },
          ] },
        { type: 'line_chart', title: 'Score & speed across rank',
          labels: rows.map((_, i) => `#${i + 1}`),
          series: [{ name: 'Score', values: scores, tone: 'emerald' }] },
        { type: 'pie_chart', title: 'Categories (donut)', donut: true,
          items: Object.entries(cats).map(([label, value]) => ({ label, value })) },
        { type: 'pie_chart', title: 'Categories (pie)', donut: false,
          items: Object.entries(cats).map(([label, value]) => ({ label, value })) },
        (() => {
          const day = (offset) => {
            const d = new Date(Date.now() + offset * 86400000);
            return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
          };
          return {
            type: 'gantt_chart',
            title: 'Maintenance Schedule (timeline)',
            items: [
              { label: 'Hull inspection', start: day(-3), end: day(-1), group: 'Ship A', status: 'done', progress: 100 },
              { label: 'Main engine service', start: day(-1), end: day(3), group: 'Ship A', status: 'in_progress', progress: 55, note: 'Filter replacement underway' },
              { label: 'Parts delivery', start: day(2), end: day(5), group: 'Ship A', milestone: true, status: 'milestone' },
              { label: 'Radar calibration', start: day(3), end: day(6), group: 'Ship B', status: 'delayed', progress: 20 },
              { label: 'Sea trial', start: day(7), end: day(8), group: 'Ship B', status: 'planned' },
            ],
          };
        })(),
        rows.length > 1 ? { type: 'comparison_card', title: 'Top 2', subjects: [rows[0].model, rows[1].model],
          metrics: [{ label: 'Score', values: [scores[0], scores[1]], winner_index: scores[0] >= scores[1] ? 0 : 1 },
                    { label: 'Tok/s', values: [tps[0], tps[1]], winner_index: tps[0] >= tps[1] ? 0 : 1 }] } : null,
      ].filter(Boolean);
      ctx.messages = [...ctx.messages, { id: makeMessageId(), role: 'user', content: text },
        { id: makeMessageId(), role: 'assistant', content: '```ui\n' + JSON.stringify({ type: 'blocks', blocks }) + '\n```',
          thinking: '', done: true, isThinking: false, toolCalls: [] }];
      return;
    } catch { /* fall through to a normal send */ }
  }

  // Auto-compact before sending if Tier-1-pruned context exceeds configured threshold
  const nCtx = ctx.contextInfo?.n_ctx;
  if (ctx.autoCompact && nCtx && nCtx > 0) {
    const est = estimateContextBreakdown(ctx, text);
    const estTotal = est.total + (base64Image ? 1000 : 0);
    if (estTotal >= (ctx.compactThreshold / 100) * nCtx) {
      await compactConversation(ctx, { silent: true });
    }
  }

  // Build API message history from ALL active messages (after summary boundary + Tier-1 pruning)
  // without re-sending old <think> blocks.
  const apiMessages = buildApiMessages(ctx.messages, ctx);

  // Add current user message (with image if present)
  const currentMsg = buildUserContent(ctx, { role: 'user', content: text, base64_image: base64Image });
  apiMessages.push(currentMsg);

  // Now add the messages to local history and create assistant placeholder with stable IDs
  const userMessageId = makeMessageId();
  const assistantMessageId = makeMessageId();
  ctx.messages = [...ctx.messages, { 
    id: userMessageId,
    role: 'user', 
    content: text,
    ...(base64Image ? { images: [base64Image] } : {})
  }];
  ctx.messages = [...ctx.messages, { id: assistantMessageId, role: 'assistant', content: '', thinking: '', isThinking: true, done: false, toolCalls: [], prompt: text }];

  // Build request body — include tool definitions if enabled
  const requestBody = {
    messages: apiMessages,
    stream: true
  };
  const toolDefs = ctx.toolsEnabled ? [...TOOL_DEFINITIONS] : [];
  if (ctx.ragEnabled) toolDefs.push(...RAG_TOOL_DEFINITIONS);
  if (toolDefs.length) {
    requestBody.tools = toolDefs;
  }
  if (ctx.ragEnabled && ctx.bypassCache) {
    requestBody.bypass_cache = true;
    ctx.bypassCache = false;
  }

  ctx.isGenerating = true;
  try {
    const response = await fetch('/api/chat/runs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        ...requestBody,
        server: ctx.chatServer || 'primary',
        assistant_message_id: assistantMessageId,
      }),
    });

    if (!response.ok) {
      let detail = 'API server returned error code ' + response.status;
      try {
        const data = await response.json();
        if (data && data.detail) detail = data.detail;
      } catch (e) { /* not JSON — keep generic message */ }
      throw new Error(detail);
    }

    const started = await response.json();
    const runId = started.run_id;
    _saveActiveRun({
      runId,
      lastSeq: 0,
      assistantMessageId,
      server: ctx.chatServer || 'primary',
      prompt: text,
    });
    await _attachRunStream(ctx, runId, assistantMessageId, 0);
  } catch (e) {
    _saveActiveRun(null);
    ctx.activeRunId = '';
    ctx.isGenerating = false;
    updateAssistantMessage(ctx, assistantMessageId, `Error: ${e.message}. Please ensure model is loaded.`, '', false, true);
    ctx.shadowRoot?.querySelector('textarea')?.focus();
  }
}

export async function clearConversation(ctx) {
  const confirmed = await Confirm.show('Clear entire chat history?');
  if (confirmed) {
    if (ctx.activeRunId) {
      await cancelActiveRun(ctx);
    }
    ctx.messages = [];
    ctx.contextSummary = '';
    ctx.compactedUpToId = '';
    ctx.compactedCount = 0;
    ctx.lastTimings = null;
    ctx.activeSummaryText = '';
    ctx.ctxPopoverOpen = false;
    ctx.draftText = '';
    _saveActiveRun(null);
    localStorage.removeItem('chat_history');
    localStorage.removeItem('chat_compact_state');
  }
}