import { html } from 'lit';
import * as logic from './_logic.js';

function _renderContextBar(ctx) {
  const est = logic.estimateContextBreakdown(ctx, ctx.draftText || '');
  const nCtx = ctx.contextInfo?.n_ctx || null;
  const exactTotal = (ctx.lastTimings && !ctx.draftText && ctx.lastTimings.prompt_n > 0)
    ? (ctx.lastTimings.prompt_n + (ctx.lastTimings.predicted_n || 0))
    : null;
  // Use the higher of exact last-turn total or current draft+history estimate when estimating live growth
  const used = exactTotal != null ? exactTotal : est.total;
  const isApprox = exactTotal == null;
  const pct = nCtx ? Math.min(100, Math.round((used / nCtx) * 100)) : 0;
  const level = !nCtx ? 'neutral' : (pct > 80 ? 'danger' : (pct >= 60 ? 'warn' : 'ok'));
  const t = ctx.lastTimings;
  const kvPct = (t && t.prompt_n > 0 && t.cache_n >= 0)
    ? `${Math.round((t.cache_n / Math.max(1, t.prompt_n)) * 100)}% (${logic.formatTokens(t.cache_n)}/${logic.formatTokens(t.prompt_n)})`
    : '—';

  return html`
    <div class="ctx-strip">
      <button
        class="ctx-pill ${level}"
        type="button"
        @click="${() => { ctx.ctxPopoverOpen = !ctx.ctxPopoverOpen; }}"
        title="Context window usage & compaction controls"
      >
        <span class="ctx-pill-text">
          ${ctx.isCompacting ? '🗜️ Compacting…' : `Ctx ${isApprox ? '~' : ''}${logic.formatTokens(used)} / ${nCtx ? logic.formatTokens(nCtx) : '—'}${nCtx ? ` · ${pct}%` : ''}`}
        </span>
        <span class="ctx-progress-track">
          <span class="ctx-progress-fill ${level}" style="width: ${nCtx ? pct : 0}%;"></span>
        </span>
      </button>
      ${ctx.contextSummary ? html`<span class="ctx-summary-badge" title="Earlier turns compacted into a rolling summary">🗜️ ${ctx.compactedCount || 0}</span>` : ''}

      ${ctx.ctxPopoverOpen ? html`
        <div class="ctx-popover">
          <div class="ctx-pop-header">
            <span>Context Window${ctx.contextInfo?.model ? ` · ${ctx.contextInfo.model}` : ''}</span>
            <button class="ctx-pop-close" type="button" @click="${() => { ctx.ctxPopoverOpen = false; }}">✕</button>
          </div>
          <div class="ctx-pop-grid">
            <span class="k">System & tools</span><span class="v">${logic.formatTokens(est.system)}</span>
            <span class="k">Conversation</span><span class="v">${logic.formatTokens(est.conversation)}</span>
            <span class="k">Tool payloads</span><span class="v">${logic.formatTokens(est.toolPayloads)}</span>
            <span class="k">Draft</span><span class="v">${logic.formatTokens(est.draft)}</span>
          </div>
          <div class="ctx-pop-divider"></div>
          <div class="ctx-pop-grid">
            <span class="k">Decode speed</span><span class="v">${t?.tps ? `${t.tps.toFixed(1)} t/s` : '—'}</span>
            <span class="k">Prompt eval</span><span class="v">${t?.prompt_ms ? `${(t.prompt_ms / 1000).toFixed(2)}s` : '—'}</span>
            <span class="k">KV cache hit</span><span class="v">${kvPct}</span>
            <span class="k">Last tool rounds</span><span class="v">${t?.tool_rounds ?? '—'}</span>
          </div>
          <div class="ctx-pop-divider"></div>
          <div class="ctx-pop-controls">
            <button
              class="ctx-compact-btn"
              type="button"
              ?disabled="${ctx.isCompacting || ctx.isGenerating}"
              @click="${() => logic.compactConversation(ctx)}"
            >${ctx.isCompacting ? 'Compacting…' : '🗜️ Compact now'}</button>
            <label class="ctx-toggle">
              <input
                type="checkbox"
                ?checked="${ctx.autoCompact}"
                @change="${(e) => { ctx.autoCompact = e.target.checked; logic.saveCompactPrefs(ctx); }}"
              />
              <span>Auto-compact</span>
            </label>
            <select
              class="ctx-threshold"
              .value="${String(ctx.compactThreshold)}"
              @change="${(e) => { ctx.compactThreshold = Number(e.target.value); logic.saveCompactPrefs(ctx); }}"
              title="Auto-compact threshold"
            >
              <option value="70" ?selected="${ctx.compactThreshold === 70}">70%</option>
              <option value="75" ?selected="${ctx.compactThreshold === 75}">75%</option>
              <option value="85" ?selected="${ctx.compactThreshold === 85}">85%</option>
            </select>
          </div>
        </div>
      ` : ''}
    </div>
  `;
}

export function renderChat(ctx) {
  return html`
    ${ctx.showReloadBanner ? html`
      <div style="background: rgba(245, 158, 11, 0.15); border-bottom: 1px solid rgba(245, 158, 11, 0.3); padding: 10px 16px; font-size: 0.85rem; color: #f59e0b; display: flex; justify-content: space-between; align-items: center; gap: 8px;">
        <span>⚠️ Model "${ctx.previousModelName}" was not reloaded after generation.</span>
        <button style="padding: 4px 10px; font-size: 0.75rem; font-weight: 600; background: var(--primary); color: #fff; border: none; border-radius: var(--radius-sm); cursor: pointer;" ?disabled="${ctx.isReloading}" @click="${() => logic.reloadModel(ctx)}">
          ${ctx.isReloading ? 'Reloading...' : 'Reload Now'}
        </button>
      </div>
    ` : ''}
    <div class="chat-container">
      <!-- Server selector -->
      <div class="server-bar" style="display: flex; gap: 6px; padding: 8px 16px; align-items: center; border-bottom: 1px solid rgba(255,255,255,0.06);">
        <span class="server-label" style="font-size: 0.75rem; color: var(--text-muted); font-weight: 500;">Chat Server:</span>
        <button style="padding: 4px 12px; font-size: 0.75rem; font-weight: 600; border-radius: var(--radius-full); cursor: pointer; border: 1px solid ${ctx.chatServer === 'primary' ? 'var(--primary)' : 'rgba(255,255,255,0.1)'}; background: ${ctx.chatServer === 'primary' ? 'rgba(99,102,241,0.15)' : 'rgba(255,255,255,0.04)'}; color: ${ctx.chatServer === 'primary' ? '#a5b4fc' : 'var(--text-secondary)'};" @click="${() => { ctx.chatServer = 'primary'; ctx.lastTimings = null; logic.checkVisionSupport(ctx); logic.checkModelStatus(ctx); logic.fetchAvailableModels(ctx); logic.fetchContextInfo(ctx); }}">Primary</button>
        <button style="padding: 4px 12px; font-size: 0.75rem; font-weight: 600; border-radius: var(--radius-full); cursor: pointer; border: 1px solid ${ctx.chatServer === 'mini' ? 'var(--primary)' : 'rgba(255,255,255,0.1)'}; background: ${ctx.chatServer === 'mini' ? 'rgba(99,102,241,0.15)' : 'rgba(255,255,255,0.04)'}; color: ${ctx.chatServer === 'mini' ? '#a5b4fc' : 'var(--text-secondary)'};" @click="${() => { ctx.chatServer = 'mini'; ctx.lastTimings = null; logic.checkVisionSupport(ctx); logic.checkModelStatus(ctx); logic.fetchAvailableModels(ctx); logic.fetchContextInfo(ctx); }}">Secondary</button>
        <button style="padding: 4px 12px; font-size: 0.75rem; font-weight: 600; border-radius: var(--radius-full); cursor: pointer; border: 1px solid ${ctx.chatServer === 'strata' ? 'var(--primary)' : 'rgba(255,255,255,0.1)'}; background: ${ctx.chatServer === 'strata' ? 'rgba(99,102,241,0.15)' : 'rgba(255,255,255,0.04)'}; color: ${ctx.chatServer === 'strata' ? '#a5b4fc' : 'var(--text-secondary)'};" @click="${() => { ctx.chatServer = 'strata'; ctx.lastTimings = null; logic.checkVisionSupport(ctx); logic.checkModelStatus(ctx); logic.fetchAvailableModels(ctx); logic.fetchContextInfo(ctx); }}">Strata</button>
        <button style="padding: 4px 10px; font-size: 0.75rem; font-weight: 600; border-radius: var(--radius-full); cursor: pointer; border: 1px solid ${ctx.toolsEnabled ? 'var(--primary)' : 'rgba(255,255,255,0.1)'}; background: ${ctx.toolsEnabled ? 'rgba(99,102,241,0.15)' : 'rgba(255,255,255,0.04)'}; color: ${ctx.toolsEnabled ? '#a5b4fc' : 'var(--text-secondary)'}; margin-left: 8px;" @click="${() => { ctx.toolsEnabled = !ctx.toolsEnabled; }}" title="Enable AI tools (web search, file operations)">
          🛠️ Tools ${ctx.toolsEnabled ? 'ON' : 'OFF'}
        </button>
        <button style="padding: 4px 10px; font-size: 0.75rem; font-weight: 600; border-radius: var(--radius-full); cursor: pointer; border: 1px solid ${ctx.ragEnabled ? 'var(--primary)' : 'rgba(255,255,255,0.1)'}; background: ${ctx.ragEnabled ? 'rgba(99,102,241,0.15)' : 'rgba(255,255,255,0.04)'}; color: ${ctx.ragEnabled ? '#a5b4fc' : 'var(--text-secondary)'}; margin-left: 4px;" @click="${() => { ctx.ragEnabled = !ctx.ragEnabled; }}" title="Enable Agentic RAG (OKF knowledge search + read-only DB queries)">
          📚 RAG ${ctx.ragEnabled ? 'ON' : 'OFF'}
        </button>
        <div class="model-selector" style="margin-left: auto; display: flex; align-items: center; gap: 6px;">
          <select style="padding: 3px 8px; font-size: 0.72rem; border-radius: var(--radius-sm); border: 1px solid rgba(255,255,255,0.15); max-width: min(280px, 100%); cursor: pointer; ${ctx.loadingModel && !ctx.loadedModelName ? 'animation: selectGlow 1.2s ease-in-out infinite;' : ''}" 
            @change="${(e) => logic.selectModel(ctx, e.target.value)}"
            ?disabled="${ctx.loadingModel}">
            <option value="">${ctx.loadingModel ? '⏳ Loading...' : '— Select model —'}</option>
            ${!ctx.availableModels.some(m => m.filename === ctx.loadedModelName) && ctx.loadedModelName ? html`
              <option value="${ctx.loadedModelName}" selected>${ctx.loadedModelName}</option>
            ` : ''}
            ${ctx.availableModels.map(m => html`
              <option value="${m.filename}" ?selected="${m.filename === ctx.loadedModelName}">${m.filename}</option>
            `)}
          </select>

          ${ctx.loadedModelName ? html`<span style="color: #22c55e; font-size: 0.75rem;">●</span>` : ''}
          ${ctx.loadingModel ? html`<span style="color: #f59e0b; font-size: 0.75rem;">⏳</span>` : ''}
        </div>
      </div>

      ${ctx.messages.length === 0 ? html`
        <div style="margin: auto; text-align: center; color: var(--text-muted); max-width: 280px; padding-bottom: 40px;">
          <div style="font-size: 3rem; margin-bottom: 16px;">💬</div>
          <h3 style="font-family: var(--font-title); color: var(--text-secondary); margin-bottom: 8px;">LLM Chatbox</h3>
          <p style="font-size: 0.85rem; line-height: 1.4;">Send a message to interact with the currently loaded GGUF model in VRAM.</p>
        </div>
      ` : ctx.messages.filter(m => (m.role === 'user' || m.role === 'assistant' || m.role === 'system_divider') && !m.hidden).map((m, idx) => {
          if (m.role === 'system_divider') {
            return html`
              <div class="compacted-divider">
                <span>🗜️ Compacted ${m.count || 0} earlier messages (~${logic.formatTokens(m.beforeTokens)} → ${logic.formatTokens(m.afterTokens)} tokens)</span>
                ${m.summary ? html`<button class="ctx-view-btn" type="button" @click="${() => { ctx.activeSummaryText = m.summary; }}">View summary</button>` : ''}
              </div>
            `;
          }
          const hasImages = m.images && m.images.length > 0;
          return html`
            ${hasImages ? html`
              <div class="message ${m.role}" style="margin-bottom: 4px;">
                <div class="bubble" style="padding: 8px; max-width: 256px;">
                  <img src="data:image/jpeg;base64,${m.images[0]}" alt="User uploaded image"
                    style="max-width: 100%; border-radius: var(--radius-md); display: block; object-fit: cover; max-height: 256px;"
                  />
                </div>
              </div>
            ` : ''}
            <div class="message ${m.role}" style="${m.role === 'user' ? 'align-self: flex-end; display: block; max-width: 85%;' : ''}${hasImages ? ' margin-top: -4px;' : ''}">
              <div class="bubble" style="${m.role === 'user' ? 'display: inline-block; width: auto;' : ''}">
                ${m.role === 'assistant'
                  ? html`${m.content || m.thinking || !m.done ? html`
                      ${(() => {
                        const { thinking, response, isThinking } = logic.parseThinkingAndContent(ctx, m);
                        return html`
                          ${m.toolCalls && m.toolCalls.length ? html`
                            <div class="tool-calls-bar">
                              ${m.toolCalls.map(tc => html`
                                <div class="tool-call-item ${tc.status}">
                                  <span class="tool-call-icon">${({web_search:'🔍',write_file:'📝',read_file:'📖',edit_file:'✏️',search_okf_bundle:'📚',read_okf_file:'📄',list_db_tables:'🗄️',run_readonly_sql:'🧮'})[tc.name] || '🛠️'}</span>
                                  <span class="tool-call-name">${tc.name.replace(/_/g, ' ')}</span>
                                  ${tc.status === 'running' ? html`<span class="tool-call-spinner"></span>` : html`<span class="tool-call-check">✓</span>`}
                                </div>
                              `)}
                            </div>
                          ` : ''}
                          ${!response && !m.done ? html`
                            <div class="thinking-box">
                              <div class="thinking-header">
                                <span>🧠 Thinking Process...</span>
                              </div>
                              <div class="thinking-content">${thinking || 'Formulating thoughts...'}</div>
                            </div>
                          ` : ''}
                          ${response ? html`<div .innerHTML="${logic.formatMessage(ctx, response, { prompt: m.prompt, done: m.done })}"></div>` : ''}
                          ${m.done && response ? html`<div style="display:flex; gap:6px; margin-top:4px; align-items:center;">
                            ${m.cached ? html`<span class="pill" style="font-size:0.6rem; padding:1px 8px;">⚡ Cached${m.cacheAgeS != null ? ` · ${logic.formatCacheAge(m.cacheAgeS)}` : ''}</span>` : ''}
                            ${m.prompt && ctx.ragEnabled ? html`<button class="prompt-gen-btn" title="Regenerate (bypass Q&A cache)" @click="${() => { ctx.regeneratePrompt = m.prompt; ctx.bypassCache = true; logic.sendMessage(ctx); }}">↻</button>` : ''}
                          </div>` : ''}
                          ${response && m.done ? logic.extractPrompts(response).map((p, i) => html`
                            <div class="prompt-row">
                              <span class="prompt-text-preview">${p.length > 80 ? p.slice(0, 77) + '...' : p}</span>
                              <button class="prompt-gen-btn" @click="${() => logic.promptGenerateImage(ctx, p)}" title="Generate image from this prompt">🎨</button>
                            </div>
                          `) : ''}
                          ${!response && m.done && !m.toolCalls?.length ? html`
                            <div class="typing-indicator">
                              <div class="dot"></div>
                              <div class="dot"></div>
                              <div class="dot"></div>
                            </div>
                          ` : ''}
                        `;
                      })()}
                    `
                  : html`
                      <div class="typing-indicator">
                        <div class="dot"></div>
                        <div class="dot"></div>
                        <div class="dot"></div>
                      </div>
                    `}`
                : m.content
              }
            </div>
            ${m.meta ? html`<div class="meta-info">${m.meta}</div>` : ''}
          `;
        })}
    </div>

${_renderContextBar(ctx)}

${ctx.activeSummaryText ? html`
  <div class="ctx-summary-backdrop" @click="${() => { ctx.activeSummaryText = ''; }}">
    <div class="ctx-summary-card" @click="${(e) => e.stopPropagation()}">
      <div class="ctx-pop-header">
        <span>🗜️ Compacted Context Summary</span>
        <button class="ctx-pop-close" type="button" @click="${() => { ctx.activeSummaryText = ''; }}">✕</button>
      </div>
      <pre class="ctx-summary-pre">${ctx.activeSummaryText}</pre>
    </div>
  </div>
` : ''}

<div class="input-bar">
      <!-- Image upload button (hidden when not vision-capable) -->
      ${ctx.visionCapable ? html`
        <button
          class="send-image-btn"
          title="Choose file"
          @click="${() => { const inp = ctx.shadowRoot.querySelector('input[type=file]'); if (inp) inp.click(); }}"
          style="width: 36px; height: 36px; background: rgba(255,255,255,0.08); font-size: 18px; color: var(--text-muted); box-shadow: none; border-radius: var(--radius-md); display: flex; align-items: center; justify-content: center;"
        >
          📎
        </button>
      ` : ''}

      <!-- Hidden file input (visible only when vision-capable) -->
      ${ctx.visionCapable ? html`<input type="file" accept="image/*" style="position:absolute;width:0;height:0;overflow:hidden;margin:-1px;padding:0;border:0" @change="${(e) => logic.handleImageUpload(ctx, e)}" />` : ''}
      
      ${ctx.imageAttachment ? html`
        <button
          class="send-image-btn"
          title="Send image with text (press Enter to send)"
          @click="${() => logic.sendMessage(ctx)}"
        >
          ➔
        </button>
      ` : ''}
      
      <button
        class="send-btn"
        style="background: rgba(255, 255, 255, 0.08); color: var(--text-muted); box-shadow: none; font-size: 16px;"
        @click="${() => logic.clearConversation(ctx)}"
        title="Clear Conversation"
      >
        🗑️
      </button>
      <textarea
        placeholder="${ctx.toolsEnabled ? 'Ask me to search, write files, or edit...'
          : !ctx.visionCapable ? 'Type a message...'
          : ctx.imageAttachment ? 'Describe the image...'
          : 'Type a message or upload an image...'}"
        rows="1"
        @input="${(e) => logic.handleTextareaInput(ctx, e)}"
        @keydown="${(e) => logic.handleKeyDown(ctx, e)}"
        ?disabled="${ctx.isGenerating}"
      ></textarea>
      ${ctx.isGenerating && ctx.activeRunId ? html`
        <button
          class="send-btn"
          style="font-size: 14px; background: rgba(244, 63, 94, 0.85); box-shadow: 0 4px 10px rgba(244, 63, 94, 0.25);"
          @click="${() => logic.cancelActiveRun(ctx)}"
          title="Stop generation"
        >
          ⏹
        </button>
      ` : html`
        <button
          class="send-btn"
          style="font-size: 16px;"
          @click="${() => logic.sendMessage(ctx)}"
          ?disabled="${ctx.isGenerating || (ctx.imageAttachment && !ctx.shadowRoot.querySelector('textarea')?.value.trim())}"
        >
          ➔
        </button>
      `}
    </div>
  `;
}


