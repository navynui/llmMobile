/**
 * chat-tab/_context.js — Context window estimation, Tier-1 pruning, and compaction helpers.
 * Pure functions (no DOM / fetch) so they are unit-testable in Node.
 */

import { TOOL_DEFINITIONS, RAG_TOOL_DEFINITIONS } from './_tools.js';

export function estimateTokens(text) {
  if (!text) return 0;
  const s = String(text);
  let nonAscii = 0;
  for (let i = 0; i < s.length; i++) {
    if (s.charCodeAt(i) > 127) nonAscii++;
  }
  const charsPerTok = (nonAscii / Math.max(1, s.length)) > 0.25 ? 3.0 : 3.8;
  return Math.max(1, Math.ceil(s.length / charsPerTok));
}

export function formatTokens(n) {
  const v = Math.max(0, Math.round(Number(n) || 0));
  if (v >= 1000) {
    const k = v / 1000;
    return k >= 10 ? `${Math.round(k)}k` : `${k.toFixed(1).replace(/\.0$/, '')}k`;
  }
  return String(v);
}

/**
 * Return messages active after the compaction boundary (excluding visual dividers).
 */
export function getActiveMessages(messages, compactedUpToId = '') {
  const list = Array.isArray(messages) ? messages : [];
  if (!compactedUpToId) {
    return list.filter(m => m && m.role !== 'system_divider');
  }
  const idx = list.findIndex(m => m && m.id === compactedUpToId);
  if (idx === -1) {
    return list.filter(m => m && m.role !== 'system_divider');
  }
  return list.slice(idx + 1).filter(m => m && m.role !== 'system_divider');
}

/**
 * Tier-1 deterministic pruning: keep the last `keepLastTurns` user turns verbatim;
 * replace older bulky tool outputs and inline images with 1-line stubs.
 */
export function applyTier1Pruning(messages, keepLastTurns = 2) {
  if (!Array.isArray(messages) || messages.length === 0) return [];
  const userIndices = [];
  for (let i = 0; i < messages.length; i++) {
    if (messages[i] && messages[i].role === 'user') userIndices.push(i);
  }
  const keepFrom = userIndices.length <= keepLastTurns
    ? 0
    : userIndices[userIndices.length - keepLastTurns];

  const nameById = {};
  for (const m of messages) {
    if (!m || !Array.isArray(m.tool_calls)) continue;
    for (const tc of m.tool_calls) {
      const id = tc.id;
      const fn = tc.name || tc.function?.name || 'tool';
      if (id) nameById[id] = fn;
    }
  }

  return messages.map((m, i) => {
    if (!m || i >= keepFrom) return m;
    if (m.role === 'tool') {
      const raw = String(m.content || '');
      if (raw.length > 300) {
        const fn = nameById[m.tool_call_id || ''] || 'tool';
        return {
          ...m,
          content: `[Previous tool result omitted: ${fn} (${raw.length} chars) — answer summarized below]`,
        };
      }
      return m;
    }
    if (m.role === 'user' && (m.base64_image || (m.images && m.images.length > 0))) {
      const { base64_image, images, ...rest } = m;
      return {
        ...rest,
        content: `${m.content ? m.content + '\n' : ''}[Previous image omitted]`,
      };
    }
    return m;
  });
}

/**
 * Split active messages into { toCompact, toKeep, compactedUpToId, compactedCount }.
 * Always keeps the last `keepLastTurns` complete user turns verbatim so we never
 * slice mid-tool-chain or drop a recent assistant offer before a "yes"/"ok".
 */
export function splitForCompaction(messages, compactedUpToId = '', keepLastTurns = 3) {
  const active = getActiveMessages(messages, compactedUpToId);
  const userIndices = [];
  for (let i = 0; i < active.length; i++) {
    if (active[i].role === 'user') userIndices.push(i);
  }
  if (userIndices.length <= keepLastTurns) {
    return { toCompact: [], toKeep: active, compactedUpToId: '', compactedCount: 0 };
  }
  const splitIdx = userIndices[userIndices.length - keepLastTurns];
  const toCompact = active.slice(0, splitIdx);
  const toKeep = active.slice(splitIdx);
  const lastCompacted = toCompact[toCompact.length - 1];
  return {
    toCompact,
    toKeep,
    compactedUpToId: lastCompacted?.id || '',
    compactedCount: toCompact.filter(m => !m.hidden && (m.role === 'user' || m.role === 'assistant')).length || toCompact.length,
  };
}

/**
 * Estimate token usage broken down into system/tools, conversation, tool payloads, and draft.
 */
export function estimateContextBreakdown(ctx, draftText = '') {
  let systemTokens = 0;
  const activeTools = [
    ...(ctx.toolsEnabled ? TOOL_DEFINITIONS : []),
    ...(ctx.ragEnabled ? RAG_TOOL_DEFINITIONS : []),
  ];
  if (activeTools.length) {
    systemTokens += estimateTokens(JSON.stringify(activeTools));
  }
  if (ctx.ragEnabled) {
    systemTokens += 520; // approximate RAG_SYSTEM_PROMPT size
  }
  if (ctx.contextSummary) {
    systemTokens += estimateTokens(ctx.contextSummary) + 20;
  }

  const active = applyTier1Pruning(getActiveMessages(ctx.messages, ctx.compactedUpToId), 2);
  let conversationTokens = 0;
  let toolPayloadTokens = 0;

  for (const m of active) {
    if (!m) continue;
    conversationTokens += 4;
    if (m.role === 'tool') {
      toolPayloadTokens += estimateTokens(m.content || '');
    } else if (m.role === 'user') {
      conversationTokens += estimateTokens(m.content || '');
      if (m.base64_image) toolPayloadTokens += 1000;
      if (Array.isArray(m.images)) toolPayloadTokens += m.images.length * 1000;
    } else if (m.role === 'assistant') {
      if (m.content) conversationTokens += estimateTokens(m.content);
      if (Array.isArray(m.tool_calls) && m.tool_calls.length) {
        toolPayloadTokens += estimateTokens(JSON.stringify(m.tool_calls));
      }
    }
  }

  const draftTokens = estimateTokens(draftText || '');
  const total = systemTokens + conversationTokens + toolPayloadTokens + draftTokens;
  return {
    system: systemTokens,
    conversation: conversationTokens,
    toolPayloads: toolPayloadTokens,
    draft: draftTokens,
    total,
  };
}
