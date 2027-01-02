// Active-run persistence and stream attachment for the chat tab (cancel/resume/reconnect).
import {
  _resolveMessageIndex,
  makeMessageId,
  updateAssistantMessage,
  updateAssistantMeta,
} from './_messages.js';

const ACTIVE_RUN_KEY = 'chat_active_run';

export function _saveActiveRun(info) {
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

export async function _attachRunStream(ctx, runId, assistantMessageId, sinceSeq = 0) {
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