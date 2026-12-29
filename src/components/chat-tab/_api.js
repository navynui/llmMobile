import { Confirm } from '../../components/_confirm.js';
import { TOOL_DEFINITIONS, RAG_TOOL_DEFINITIONS } from './_tools.js';
import { apiFetch } from '../../utils/api.js';
import { Toast } from '../../utils/toast.js';
import {
  applyTier1Pruning,
  estimateContextBreakdown,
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

function _resolveMessageIndex(ctx, ref) {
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

function _api(ctx, endpoint) {
  const apis = {
    primary: {
      chat_completions: '/api/chat/completions',
      models: '/api/llm/models',
      vision: '/models/vision-capabilities',
      load: '/api/llm/models/load',
      ini: '/models',
    },
    mini: {
      chat_completions: '/api/chat-mini/completions',
      models: '/api/llm-mini/models',
      vision: '/models-mini/vision-capabilities',
      load: '/api/llm-mini/models/load',
      ini: '/models-mini',
    },
    strata: {
      chat_completions: '/api/chat-strata/completions',
      models: '/api/llm-strata/models',
      vision: '/models-strata/vision-capabilities',
      load: '/api/llm-strata/models/load',
      ini: '/models-strata',
    },
  };

  const srv = ctx.chatServer || 'primary';
  return (apis[srv] || apis.primary)[endpoint];
}


export async function checkModelStatus(ctx) {
  try {
    let queueRunning = false;
    const queueResp = await fetch('/api/generate/queue');
    if (queueResp.ok) {
      const queueData = await queueResp.json();
      queueRunning = queueData.queue?.some(item => item.status === 'running' || item.status === 'queued') || false;
    }

    const modelsResp = await fetch(_api(ctx, 'models'));
    if (!modelsResp.ok) return;
    const modelsData = await modelsResp.json();
    const loadedModel = modelsData.data?.find(m => 
      m.status === 'loaded' || 
      (typeof m.status === 'object' && m.status?.value === 'loaded')
    );
    const prevLoaded = ctx.loadedModelName;
    ctx.loadedModelName = loadedModel ? loadedModel.id : '';
    if (ctx.loadedModelName !== prevLoaded) {
      fetchContextInfo(ctx);
    }

    const prevModel = sessionStorage.getItem('previous_model_name');
    if (!loadedModel && prevModel) {
      ctx.showReloadBanner = true;
      ctx.previousModelName = prevModel;
    } else {
      ctx.showReloadBanner = false;
      ctx.previousModelName = '';
    }

    if (queueRunning) {
      ctx.isGenerating = true;
    } else {
      const activeAss = ctx.messages.some(m => m.role === 'assistant' && !m.done && m.content === '');
      if (!activeAss) {
        ctx.isGenerating = false;
      }
    }
  } catch (e) {
    console.warn("Failed checking model status:", e);
  }
}

export async function fetchAvailableModels(ctx) {
  const cacheKey = 'chat_models_' + (ctx.chatServer || 'primary');
  
  // Serve cached list immediately (only changes on server restart)
  const cached = localStorage.getItem(cacheKey);
  if (cached) {
    try { ctx.availableModels = JSON.parse(cached); } catch (e) { /* ignore */ }
  }

  try {
    const resp = await fetch(_api(ctx, 'ini'));
    if (!resp.ok) return;
    const data = await resp.json();
    const models = data.models || [];
    ctx.availableModels = models;
    localStorage.setItem(cacheKey, JSON.stringify(models));
  } catch (e) {
    console.warn('Failed to fetch available models:', e);
  }
}

export async function selectModel(ctx, filename) {
  if (!filename || ctx.loadingModel) return;
  ctx.loadingModel = true;
  ctx.loadedModelName = ''; // clear old model so glow can start

  try {
    const res = await fetch(_api(ctx, 'load'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ model: filename })
    });

    if (!res.ok) {
      let detail = '';
      try {
        const data = await res.json();
        detail = data.detail || JSON.stringify(data);
      } catch (e) {
        detail = await res.text();
      }
      console.error('Failed to load model:', detail);
      alert('Failed to load model: ' + detail);
      return;
    }

    // Server accepted the load. Now poll /models until the model shows as loaded.
    // Do NOT kill the glow until we can confirm the green dot will appear.
    const normId = filename.replace('.gguf', '');
    for (let attempt = 0; attempt < 30; attempt++) {
      await new Promise(r => setTimeout(r, 600));
      try {
        const resp = await fetch(_api(ctx, 'models'));
        if (!resp.ok) continue;
        const data = await resp.json();
        const model = data.data?.find(m => {
          const mId = (m.id || '').replace('.gguf', '');
          return mId === normId;
        });
        if (model) {
          const isLoaded = model.status === 'loaded' ||
            (typeof model.status === 'object' && model.status?.value === 'loaded');
          if (isLoaded) {
            ctx.loadedModelName = model.id; // green dot appears now
            ctx.requestUpdate();
            await checkVisionSupport(ctx);
            return; // success — finally will set loadingModel = false, glow stops
          }
        }
      } catch (e) { /* poll err */ }
    }
    // Timed out waiting for model to appear as loaded
    console.warn('Model load confirmed by API but never appeared as loaded in /models');
  } catch (e) {
    console.error('Error loading model:', e);
  } finally {
    ctx.loadingModel = false;
  }
}

export async function reloadModel(ctx) {
  if (!ctx.previousModelName) return;
  ctx.isReloading = true;
  try {
    const res = await fetch(_api(ctx, 'load'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ model: ctx.previousModelName })
    });
    if (res.ok) {
      ctx.showReloadBanner = false;
      sessionStorage.removeItem('previous_model_name');
      await checkVisionSupport(ctx);
    } else {
      let detail = '';
      try {
        const data = await res.json();
        detail = data.detail || JSON.stringify(data);
      } catch (e) {
        detail = await res.text();
      }
      alert("Failed to reload model: " + detail);
    }
  } catch (e) {
    alert("Error reloading model: " + e.message);
  } finally {
    ctx.isReloading = false;
  }
}

export async function checkVisionSupport(ctx) {
  try {
    // 1. Find out which model is currently loaded on the server
    const modelsResp = await fetch(_api(ctx, 'models'));
    if (!modelsResp.ok) return;
    const modelsData = await modelsResp.json();
    
    const loadedModel = modelsData.data?.find(m => 
      m.status === 'loaded' || 
      (typeof m.status === 'object' && m.status?.value === 'loaded')
    );

    if (!loadedModel) {
      ctx.visionCapable = false;
      return;
    }

    const modelId = loadedModel.id;

    // 2. Check vision capabilities for that specific model
    const visionResp = await fetch(_api(ctx, 'vision'));
    if (!visionResp.ok) return;
    const visionData = await visionResp.json();
    
    const capability = visionData.models[modelId];
    if (capability) {
      const wasCapable = ctx.visionCapable;
      ctx.visionCapable = !!capability.vision_capable;
      if (wasCapable !== ctx.visionCapable) {
        console.log('[Vision] Vision support changed:', capability);
      }
    }
  } catch (err) {
    console.warn('[Vision] Failed to check capability:', err);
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

const ACTIVE_RUN_KEY = 'chat_active_run';

function _saveActiveRun(info) {
  try {
    if (info) localStorage.setItem(ACTIVE_RUN_KEY, JSON.stringify(info));
    else localStorage.removeItem(ACTIVE_RUN_KEY);
  } catch { /* ignore */ }
}

function _loadActiveRun() {
  try {
    const raw = localStorage.getItem(ACTIVE_RUN_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function _applySnapshot(ctx, assistantMessageId, snap) {
  let idx = _resolveMessageIndex(ctx, assistantMessageId);
  const updated = [...ctx.messages];
  if (idx === -1) {
    if (snap.prompt) {
      updated.push({ id: makeMessageId(), role: 'user', content: snap.prompt });
    }
    updated.push({
      id: assistantMessageId,
      role: 'assistant',
      content: '',
      thinking: '',
      isThinking: snap.status === 'running',
      done: snap.status !== 'running',
      toolCalls: [],
      prompt: snap.prompt || '',
    });
    idx = updated.length - 1;
  }
  const cur = updated[idx];
  const isDone = snap.status !== 'running';
  let content = snap.content || '';
  if (snap.status === 'error' && !content && snap.error) {
    content = `Error: ${snap.error}`;
  }
  updated[idx] = {
    ...cur,
    content,
    thinking: snap.reasoning || '',
    isThinking: !isDone && Boolean(snap.is_thinking),
    done: isDone,
    toolCalls: Array.isArray(snap.tool_calls) ? snap.tool_calls : (cur.toolCalls || []),
    cached: snap.cached || cur.cached || false,
    cacheAgeS: snap.cache_age_s ?? cur.cacheAgeS ?? null,
    prompt: snap.prompt || cur.prompt || '',
  };
  if (Array.isArray(snap.tool_history) && snap.tool_history.length && !cur._toolHistoryInserted) {
    updated[idx]._toolHistoryInserted = true;
    updated.splice(idx + 1, 0, ...snap.tool_history.map(m => ({ ...m, id: makeMessageId(), hidden: true })));
  }
  ctx.messages = updated;
  if (snap.timings) {
    updateAssistantMeta(ctx, assistantMessageId, snap.timings);
  }
}

export async function cancelActiveRun(ctx) {
  const runId = ctx.activeRunId || _loadActiveRun()?.runId;
  if (!runId) return;
  ctx._runCancelledLocally = true;
  if (ctx._runAbortCtrl) {
    try { ctx._runAbortCtrl.abort(); } catch { /* ignore */ }
  }
  try {
    await fetch(`/api/chat/runs/${encodeURIComponent(runId)}/cancel`, { method: 'POST' });
  } catch (e) {
    console.warn('Cancel run error:', e);
  }
  const info = _loadActiveRun();
  const assistantId = info?.assistantMessageId;
  if (assistantId) {
    const idx = _resolveMessageIndex(ctx, assistantId);
    if (idx !== -1) {
      const m = ctx.messages[idx];
      updateAssistantMessage(ctx, assistantId, m.content || '*(stopped)*', m.thinking || '', false, true);
    }
  }
  _saveActiveRun(null);
  ctx.activeRunId = '';
  ctx._streamingRunId = '';
  ctx._runAbortCtrl = null;
  ctx.isGenerating = false;
  ctx._runCancelledLocally = false;
}

export async function resumeActiveRun(ctx) {
  if (ctx._streamingRunId) return;
  let info = _loadActiveRun();
  if (!info || !info.runId) {
    // Discover active or just-finished run from backend (e.g., reopened PWA)
    try {
      const resp = await fetch('/api/chat/runs/active');
      if (!resp.ok) return;
      const data = await resp.json();
      if (!data?.run || data.run.status !== 'running') return;
      const r = data.run;
      info = {
        runId: r.run_id,
        lastSeq: 0,
        assistantMessageId: r.assistant_message_id || makeMessageId(),
        server: r.server || ctx.chatServer || 'primary',
        prompt: r.prompt || '',
      };
      _saveActiveRun(info);
    } catch {
      return;
    }
  }

  try {
    const resp = await fetch(`/api/chat/runs/${encodeURIComponent(info.runId)}`);
    if (resp.status === 404) {
      _saveActiveRun(null);
      ctx.activeRunId = '';
      ctx.isGenerating = false;
      return;
    }
    if (!resp.ok) return;
    const snap = await resp.json();
    const assistantId = info.assistantMessageId || snap.assistant_message_id || makeMessageId();
    _applySnapshot(ctx, assistantId, snap);
    if (snap.status !== 'running') {
      _saveActiveRun(null);
      ctx.activeRunId = '';
      ctx.isGenerating = false;
      return;
    }
    ctx.activeRunId = info.runId;
    ctx.isGenerating = true;
    await _attachRunStream(ctx, info.runId, assistantId, snap.seq || 0);
  } catch (e) {
    console.warn('Resume run failed:', e);
  }
}

async function _attachRunStream(ctx, runId, assistantMessageId, sinceSeq = 0) {
  if (ctx._streamingRunId === runId) return;
  ctx._streamingRunId = runId;
  ctx.activeRunId = runId;
  ctx.isGenerating = true;

  // Visibility-safe inactivity watchdog (pause when hidden, reset grace window on resume)
  const STALL_MS = 120000;
  const stallCtrl = new AbortController();
  ctx._runAbortCtrl = stallCtrl;
  let stallTimer = null;
  let stalledOut = false;
  const armStall = () => {
    if (stallTimer) clearTimeout(stallTimer);
    stallTimer = null;
    if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return;
    stallTimer = setTimeout(() => { stalledOut = true; stallCtrl.abort(); }, STALL_MS);
  };
  const onVisChange = () => {
    if (document.visibilityState === 'hidden') {
      if (stallTimer) clearTimeout(stallTimer);
      stallTimer = null;
    } else {
      armStall();
    }
  };
  if (typeof document !== 'undefined') {
    document.addEventListener('visibilitychange', onVisChange);
  }
  armStall();

  const existingIdx = _resolveMessageIndex(ctx, assistantMessageId);
  let assistantText = existingIdx !== -1 ? (ctx.messages[existingIdx].content || '') : '';
  let assistantReasoning = existingIdx !== -1 ? (ctx.messages[existingIdx].thinking || '') : '';
  let isThinking = existingIdx !== -1 ? Boolean(ctx.messages[existingIdx].isThinking) : false;
  let lastSeq = sinceSeq;
  let currentEventId = null;
  let receivedDone = false;

  try {
    const response = await fetch(`/api/chat/runs/${encodeURIComponent(runId)}/stream?since=${sinceSeq}`, {
      signal: stallCtrl.signal,
    });
    if (!response.ok) {
      throw new Error(`Stream returned ${response.status}`);
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder('utf-8');
    let buffer = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      armStall();

      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop();

      for (const line of lines) {
        const cleanLine = line.trim();
        if (!cleanLine) {
          currentEventId = null;
          continue;
        }
        if (cleanLine.startsWith('id: ')) {
          const parsedId = Number(cleanLine.slice(4).trim());
          if (Number.isFinite(parsedId)) currentEventId = parsedId;
          continue;
        }
        if (!cleanLine.startsWith('data: ')) continue;

        const dataStr = cleanLine.substring(6).trim();
        if (dataStr === '[DONE]') continue;

        if (currentEventId != null && currentEventId > lastSeq) {
          lastSeq = currentEventId;
          const info = _loadActiveRun();
          if (info && info.runId === runId) {
            _saveActiveRun({ ...info, lastSeq });
          }
        }

        try {
          const parsed = JSON.parse(dataStr);

          if (parsed.type === 'snapshot') {
            _applySnapshot(ctx, assistantMessageId, parsed);
            assistantText = parsed.content || '';
            assistantReasoning = parsed.reasoning || '';
            isThinking = Boolean(parsed.is_thinking);
            if (typeof parsed.seq === 'number' && parsed.seq > lastSeq) lastSeq = parsed.seq;
            continue;
          }

          if (parsed.type === 'run_done') {
            receivedDone = true;
            if (parsed.status === 'error' && !assistantText && parsed.error) {
              assistantText = `Error: ${parsed.error}`;
            } else if (parsed.status === 'cancelled' && !assistantText) {
              assistantText = '*(stopped)*';
            }
            updateAssistantMessage(ctx, assistantMessageId, assistantText, assistantReasoning, false, true);
            _saveActiveRun(null);
            ctx.activeRunId = '';
            continue;
          }

          if (parsed.type === 'tool_call') {
            const tc = parsed.tool_call;
            const updated = [...ctx.messages];
            const idx = _resolveMessageIndex(ctx, assistantMessageId);
            if (idx !== -1 && updated[idx]) {
              const toolCalls = [...(updated[idx].toolCalls || [])];
              toolCalls.push({
                id: tc.id,
                name: tc.function?.name || 'unknown',
                arguments: tc.function?.arguments || '{}',
                status: 'running',
              });
              updated[idx] = { ...updated[idx], toolCalls };
              ctx.messages = updated;
            }
            continue;
          }

          if (parsed.type === 'tool_result_done') {
            const updated = [...ctx.messages];
            const idx = _resolveMessageIndex(ctx, assistantMessageId);
            if (idx !== -1 && updated[idx]) {
              const toolCalls = (updated[idx].toolCalls || []).map(tc => ({ ...tc, status: 'done' }));
              updated[idx] = { ...updated[idx], toolCalls };
              ctx.messages = updated;
            }
            continue;
          }

          if (parsed.type === 'tool_history') {
            if (parsed.messages && parsed.messages.length) {
              const updated = [...ctx.messages];
              const idx = _resolveMessageIndex(ctx, assistantMessageId);
              if (idx !== -1 && !updated[idx]._toolHistoryInserted) {
                updated[idx] = { ...updated[idx], _toolHistoryInserted: true };
                updated.splice(idx + 1, 0, ...parsed.messages.map(m => ({ ...m, id: makeMessageId(), hidden: true })));
                ctx.messages = updated;
              }
            }
            continue;
          }

          if (parsed.type === 'replace_content') {
            assistantText = '';
            updateAssistantMessage(ctx, assistantMessageId, '', assistantReasoning, false, false);
            continue;
          }

          if (parsed.cached) {
            const updated = [...ctx.messages];
            const idx = _resolveMessageIndex(ctx, assistantMessageId);
            if (idx !== -1 && updated[idx]) {
              updated[idx] = { ...updated[idx], cached: true, cacheAgeS: parsed.age_s ?? null };
              ctx.messages = updated;
            }
            continue;
          }

          if (parsed.type === 'timings') {
            if (parsed.timings) updateAssistantMeta(ctx, assistantMessageId, parsed.timings);
            continue;
          }

          const deltaContent = parsed.choices?.[0]?.delta?.content || '';
          const deltaReasoning = parsed.choices?.[0]?.delta?.reasoning_content || '';
          const textContent = parsed.choices?.[0]?.text || '';
          const nativeContent = parsed.content || '';

          if (deltaReasoning) {
            assistantReasoning += deltaReasoning;
            isThinking = true;
            updateAssistantMessage(ctx, assistantMessageId, assistantText, assistantReasoning, isThinking, false);
          } else {
            const newText = deltaContent || textContent || nativeContent;
            if (newText) {
              assistantText += newText;
              isThinking = false;
              updateAssistantMessage(ctx, assistantMessageId, assistantText, assistantReasoning, isThinking, false);
            }
          }

          // llama.cpp streams `timings` then a separate OpenAI `usage` chunk
          // (when include_usage is on); pass both so neither overwrites the other.
          const chunkTimings = {};
          if (parsed.usage && typeof parsed.usage === 'object') Object.assign(chunkTimings, parsed.usage);
          if (parsed.timings && typeof parsed.timings === 'object') Object.assign(chunkTimings, parsed.timings);
          if (Object.keys(chunkTimings).length) {
            updateAssistantMeta(ctx, assistantMessageId, chunkTimings);
          }
        } catch { /* ignore partial chunk parse errors */ }
      }
    }

    if (!receivedDone && !ctx._runCancelledLocally) {
      // Stream ended without terminal event (e.g. mobile socket dropped).
      // Leave chat_active_run intact if hidden; otherwise pull final snapshot.
      ctx._streamingRunId = '';
      if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return;
      await resumeActiveRun(ctx);
      return;
    }
  } catch (e) {
    if (ctx._runCancelledLocally) return;
    if (typeof document !== 'undefined' && document.visibilityState === 'hidden') {
      // OS suspended connection while backgrounded — keep active run marker for resume.
      return;
    }
    if (stalledOut) {
      updateAssistantMessage(ctx, assistantMessageId, 'Error: Response stalled — no data for 120s. Try again or tap Stop.', '', false, true);
      _saveActiveRun(null);
      ctx.activeRunId = '';
    } else {
      // Transient drop while visible — check snapshot before giving up
      ctx._streamingRunId = '';
      await resumeActiveRun(ctx);
      return;
    }
  } finally {
    if (stallTimer) clearTimeout(stallTimer);
    if (typeof document !== 'undefined') {
      document.removeEventListener('visibilitychange', onVisChange);
    }
    if (ctx._streamingRunId === runId) ctx._streamingRunId = '';
    if (ctx._runAbortCtrl === stallCtrl) ctx._runAbortCtrl = null;
    if (receivedDone || stalledOut || ctx._runCancelledLocally) {
      ctx.isGenerating = false;
      ctx.shadowRoot?.querySelector('textarea')?.focus();
    }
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
              { label: 'Parts delivery', start: day(2), end: day(2), group: 'Ship A', milestone: true, status: 'milestone' },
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
