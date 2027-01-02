// Message building, compaction, and assistant-message state updates for the chat tab.
import { Toast } from '../../utils/toast.js';
import {
  applyTier1Pruning,
  formatTokens,
  getActiveMessages,
  splitForCompaction,
} from './_context.js';

export function makeMessageId() {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `m_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
}

export function formatCacheAge(ageSeconds) {
  const s = Math.max(0, Math.round(Number(ageSeconds) || 0));
  if (s < 60) return `${s}s`;
  const m = Math.round(s / 60);
  if (m < 60) return `${m}m`;
  const h = Math.round(m / 60);
  if (h < 48) return `${h}h`;
  return `${Math.round(h / 24)}d`;
}

export function _resolveMessageIndex(ctx, ref) {
  if (typeof ref === 'number') return ref;
  if (typeof ref === 'string') return ctx.messages.findIndex(m => m.id === ref);
  return -1;
}

export function buildApiMessages(messages, ctx = {}) {
  const apiMessages = [];
  if (ctx.contextSummary && String(ctx.contextSummary).trim()) {
    apiMessages.push({
      role: 'system',
      content: `Summary of earlier conversation (use for continuity):\n${ctx.contextSummary.trim()}`,
    });
  }
  const active = applyTier1Pruning(getActiveMessages(messages, ctx.compactedUpToId), 2);
  for (let i = 0; i < active.length; i++) {
    const m = active[i];
    if (!m || m.role === 'system_divider') continue;
    if (m.role === 'user') {
      apiMessages.push(buildUserContent(ctx, m));
    } else if (m.role === 'tool') {
      apiMessages.push({
        role: 'tool',
        tool_call_id: m.tool_call_id || '',
        content: m.content || ''
      });
    } else if (m.role === 'assistant') {
      if (m.tool_calls && m.tool_calls.length) {
        apiMessages.push({
          role: 'assistant',
          content: m.content || '',
          tool_calls: m.tool_calls.map(tc => ({
            id: tc.id,
            type: 'function',
            function: { name: tc.name || tc.function?.name, arguments: tc.arguments || tc.function?.arguments || '{}' }
          }))
        });
      } else if (m.content) {
        // Never re-send prior <think> / reasoning blocks to save context tokens.
        apiMessages.push({ role: 'assistant', content: m.content });
      }
    }
  }
  return apiMessages;
}

export async function fetchContextInfo(ctx) {
  const srv = ctx.chatServer || 'primary';
  try {
    const resp = await fetch(`/api/chat/context-info?server=${encodeURIComponent(srv)}`);
    if (!resp.ok) return;
    const data = await resp.json();
    if (data && typeof data === 'object') {
      ctx.contextInfo = {
        n_ctx: typeof data.n_ctx === 'number' && data.n_ctx > 0 ? data.n_ctx : null,
        model: data.model || null,
      };
    }
  } catch (e) {
    console.warn('Failed to fetch context info:', e);
  }
}

export function saveCompactPrefs(ctx) {
  try {
    localStorage.setItem('chat_compact_prefs', JSON.stringify({
      autoCompact: !!ctx.autoCompact,
      compactThreshold: ctx.compactThreshold,
    }));
  } catch { /* ignore */ }
}

function _saveCompactState(ctx) {
  try {
    localStorage.setItem('chat_compact_state', JSON.stringify({
      summary: ctx.contextSummary || '',
      compactedUpToId: ctx.compactedUpToId || '',
      compactedCount: ctx.compactedCount || 0,
    }));
  } catch { /* ignore */ }
}

export async function compactConversation(ctx, { silent = false } = {}) {
  if (ctx.isCompacting) return false;
  const split = splitForCompaction(ctx.messages, ctx.compactedUpToId, 3);
  if (!split.toCompact.length || !split.compactedUpToId) {
    if (!silent) Toast.show('Not enough earlier turns to compact yet (keeping last 3 turns).');
    return false;
  }

  ctx.isCompacting = true;
  try {
    const payloadMessages = buildApiMessages(split.toCompact, {});
    const res = await fetch('/api/chat/compact', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        server: ctx.chatServer || 'primary',
        model: ctx.loadedModelName || null,
        messages: payloadMessages,
        existing_summary: ctx.contextSummary || null,
      }),
    });
    if (!res.ok) {
      let detail = `Compaction failed (${res.status})`;
      try {
        const err = await res.json();
        if (err?.detail) detail = err.detail;
      } catch { /* ignore */ }
      if (!silent) Toast.show(detail);
      return false;
    }
    const data = await res.json();
    const summary = (data.summary || '').trim();
    if (!summary) return false;

    ctx.contextSummary = summary;
    ctx.compactedUpToId = split.compactedUpToId;
    ctx.compactedCount = (ctx.compactedCount || 0) + split.compactedCount;
    _saveCompactState(ctx);

    // Insert a visual divider right after the compacted boundary (never sent to LLM)
    const boundaryIdx = ctx.messages.findIndex(m => m && m.id === split.compactedUpToId);
    const divider = {
      id: makeMessageId(),
      role: 'system_divider',
      type: 'compacted',
      count: split.compactedCount,
      beforeTokens: data.before_tokens || 0,
      afterTokens: data.after_tokens || 0,
      summary,
      done: true,
    };
    const updated = [...ctx.messages];
    if (boundaryIdx !== -1) {
      updated.splice(boundaryIdx + 1, 0, divider);
    } else {
      updated.unshift(divider);
    }
    ctx.messages = updated;
    if (!silent) {
      Toast.show(`Compacted ${split.compactedCount} messages (${formatTokens(data.before_tokens)} → ${formatTokens(data.after_tokens)} tok)`);
    }
    return true;
  } catch (e) {
    if (!silent) Toast.show(`Compaction error: ${e.message}`);
    return false;
  } finally {
    ctx.isCompacting = false;
  }
}

export function handleImageUpload(ctx, e) {
  const file = e.target.files[0];
  if (!file || !ctx.visionCapable || ctx.isGenerating) return;

  const reader = new FileReader();
  reader.onload = () => {
    const base64 = reader.result.split(',')[1]; // strip data:image/jpeg;base64,
    
    // Store the image as pending attachment (not yet sent)
    ctx.imageAttachment = { base64, mimeType: file.type };
    console.log('[Vision] Image captured:', file.name);
  };

  if (file.type.startsWith('image/')) {
    reader.readAsDataURL(file);
  }
}

export function buildUserContent(ctx, m) {
  const textPart = { type: 'text', text: m.content || '' };
  if (m.base64_image || (m.images && m.images.length > 0)) {
    const images = m.images ? m.images : [m.base64_image];
    return {
      role: 'user',
      content: [
        textPart,
        ...images.map(img => ({ type: 'image_url', image_url: { url: `data:image/jpeg;base64,${img}` } }))
      ]
    };
  }
  return {
    role: 'user',
    content: m.content || ''
  };
}

export function sendWithImage(ctx) {
  if (!ctx.imageAttachment || !ctx.visionCapable) return;
  ctx.imageSent = true;
  
  // Remove attachment after sending
  setTimeout(() => {
    delete ctx.imageAttachment;
    ctx.imageSent = false;
    ctx.requestUpdate();
  }, 500);
}

export function updateAssistantMessage(ctx, ref, content, thinking = '', isThinking = false, done = false) {
  const index = _resolveMessageIndex(ctx, ref);
  if (index === -1) return;
  const updated = [...ctx.messages];
  if (updated[index]) {
    updated[index] = { ...updated[index], content, thinking, isThinking, done };
    ctx.messages = updated;
  }
}

function _firstNumber(...values) {
  for (const v of values) {
    if (v === null || v === undefined || v === '') continue;
    const n = Number(v);
    if (Number.isFinite(n)) return n;
  }
  return 0;
}

export function updateAssistantMeta(ctx, ref, timings) {
  const index = _resolveMessageIndex(ctx, ref);
  if (index === -1 || !timings || typeof timings !== 'object') return;
  const updated = [...ctx.messages];
  if (!updated[index]) return;

  // Merge chunks per message: llama.cpp emits a `timings` chunk (decode speed)
  // followed by a separate `usage` chunk (prompt/completion token counts).
  // Merging keeps both instead of letting the trailing usage chunk erase t/s.
  const merged = { ...(updated[index]._timings || {}) };
  for (const [k, v] of Object.entries(timings)) {
    if (v !== null && v !== undefined && v !== '') merged[k] = v;
  }

  const prevT = ctx.lastTimings || {};
  const promptN = _firstNumber(merged.prompt_n, merged.prompt_tokens);
  const predictedN = _firstNumber(merged.predicted_n, merged.completion_tokens);
  const cacheN = _firstNumber(merged.cache_n);
  const promptMs = _firstNumber(merged.prompt_ms);
  const predictedMs = _firstNumber(merged.predicted_ms);
  const nCtx = _firstNumber(merged.n_ctx, ctx.contextInfo?.n_ctx) || null;
  const toolRounds = merged.tool_rounds != null ? _firstNumber(merged.tool_rounds) : (prevT.tool_rounds ?? 0);

  // Usage tokens are the full prompt/completion counts; llama.cpp timings
  // split input into prompt_n (evaluated) + cache_n (KV cache reused).
  const usagePromptTokens = _firstNumber(merged.prompt_tokens);
  const usageCompletionTokens = _firstNumber(merged.completion_tokens);
  const inTokens = usagePromptTokens || (promptN ? promptN + cacheN : 0);
  const outTokens = usageCompletionTokens || predictedN;
  const tps = (predictedN && predictedMs) ? (predictedN / (predictedMs / 1000)) : (prevT.tps ?? null);

  updated[index] = { ...updated[index], _timings: merged };
  // Track latest exact telemetry for the context meter popover
  ctx.lastTimings = {
    prompt_n: promptN,
    predicted_n: predictedN,
    cache_n: cacheN,
    prompt_ms: promptMs,
    predicted_ms: predictedMs,
    n_ctx: nCtx,
    tool_rounds: toolRounds,
    prompt_tokens: usagePromptTokens,
    completion_tokens: usageCompletionTokens,
    cumulative_prompt_tokens: _firstNumber(merged.cumulative_prompt_tokens, prevT.cumulative_prompt_tokens, promptN),
    cumulative_completion_tokens: _firstNumber(merged.cumulative_completion_tokens, prevT.cumulative_completion_tokens, predictedN),
    tps,
  };
  if (nCtx && (!ctx.contextInfo || !ctx.contextInfo.n_ctx)) {
    ctx.contextInfo = { ...(ctx.contextInfo || {}), n_ctx: nCtx };
  }

  const parts = [];
  if (predictedN && predictedMs) {
    parts.push(`${(predictedN / (predictedMs / 1000)).toFixed(1)} t/s`);
    if (promptMs) {
      parts.push(`Eval ${(promptMs / 1000).toFixed(2)}s`);
    }
  }
  if (inTokens > 0 || outTokens > 0) {
    parts.push(`Tokens: ${inTokens} in / ${outTokens} out`);
  }

  if (parts.length) {
    updated[index] = { ...updated[index], meta: parts.join(' · ') };
    ctx.messages = updated;
  }
}