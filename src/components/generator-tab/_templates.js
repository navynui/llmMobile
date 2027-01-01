import { html } from 'lit';
import { RESOLUTIONS, VIDEO_RESOLUTIONS, computeVideoFrames, VIDEO_FPS, VIDEO_QUALITY_STEPS } from './_logic.js';

const WORKFLOWS = [
  { id: 'zimage', label: '⚡ Z-Image Turbo' },
  { id: 'krea2', label: '🎨 Krea2 Turbo' },
  { id: 'boogu', label: '🖼️ Boogu Image Turbo' },
];

export function renderEditForm(ctx) {
  return html`
    <div class="card edit-section">
      <h2>🖌️ Image Edit</h2>
      <p style="font-size:0.8rem; color:var(--text-muted); margin:-10px 0 14px 0;">
        Krea2 Identity Edit — load one image for text-guided editing, or two images to transfer subject from image B into image A.
      </p>
      <div class="file-input-row">
        <div class="file-input-wrapper">
          <label>Image A (target)</label>
          <input type="file" accept="image/*" @change="${e => {
            ctx.imageA = e.target.files?.[0] || null;
            ctx.requestUpdate();
          }}" />
          <div class="file-label">${ctx.imageA ? ctx.imageA.name : 'No file selected'}</div>
        </div>
        <div class="file-input-wrapper">
          <label>Image B (subject, optional)</label>
          <input type="file" accept="image/*" @change="${e => {
            ctx.imageB = e.target.files?.[0] || null;
            ctx.requestUpdate();
          }}" />
          <div class="file-label">${ctx.imageB ? ctx.imageB.name : 'No file selected'}</div>
        </div>
      </div>
      <div style="margin-top:14px;">
        <label>Edit Prompt</label>
        <textarea .value="${ctx.editPrompt}" @input="${e => { ctx.editPrompt = e.target.value; }}" placeholder="Describe the edit you want to apply…"></textarea>
      </div>
      <div class="steps-slider-row">
        <label style="margin-bottom:0; white-space:nowrap;">KSampler Steps:</label>
        <input type="range" min="4" max="12" step="1" .value="${ctx.editSteps}" @input="${e => { ctx.editSteps = parseInt(e.target.value); }}" />
        <span class="steps-value">${ctx.editSteps}</span>
      </div>
      ${ctx.editErrorMsg ? html`<p class="error-msg">${ctx.editErrorMsg}</p>` : ''}
      <div class="edit-submit-row">
        <button class="generate-btn" @click="${ctx._submitEdit}" ?disabled="${ctx.editSubmitting || !ctx.editPrompt.trim() || !ctx.imageA}">
          ${ctx.editSubmitting ? 'Submitting…' : ctx.imageB ? '🔄 Transfer Subject' : '✏️ Edit Image'}
        </button>
      </div>
    </div>
  `;
}

export function renderVideoForm(ctx) {
  const duration = Math.max(1, Math.min(10, Number(ctx.videoDuration) || 5));
  const frames = computeVideoFrames(duration);
  const statusLabel = {
    ready: 'Ready',
    unreachable: 'Unreachable',
    error: 'Error',
    unknown: 'Checking…',
  }[ctx.videoStatus] || ctx.videoStatus;
  const dotClass = ctx.videoStatus === 'ready' ? 'ready' : (ctx.videoStatus === 'unreachable' || ctx.videoStatus === 'error') ? 'error' : 'off';
  return html`
    <div class="card video-section">
      <h2>🎬 Video Generator</h2>
      <p style="font-size:0.8rem; color:var(--text-muted); margin:-10px 0 14px 0;">
        tela video on the host — unloads the LLM and stops ComfyUI before rendering (${VIDEO_FPS} fps, max 10 s).
      </p>
      <div class="comfy-status-row">
        <div class="comfy-status-info">
          <span class="comfy-dot ${dotClass}"></span>
          <span class="comfy-status-text">tela: <strong>${statusLabel}</strong></span>
          ${ctx.videoStatus === 'ready' && ctx.videoDetail?.version ? html`<span class="comfy-hint">v${ctx.videoDetail.version}</span>` : ''}
          ${ctx.videoStatus === 'unreachable' ? html`<span class="comfy-hint">run \`tela serve\` on the host</span>` : ''}
        </div>
        <button class="clear-btn comfy-toggle-btn" @click="${ctx._refreshVideoStatus}">Refresh</button>
      </div>
      <div class="row">
        <div>
          <label>Resolution</label>
          <select .value="${ctx.videoResolution}" @change="${e => { ctx.videoResolution = e.target.value; ctx._saveVideoPrefs(); ctx.requestUpdate(); }}">
            ${VIDEO_RESOLUTIONS.map(r => html`<option value="${r}" ?selected="${r === ctx.videoResolution}">${r}</option>`)}
          </select>
        </div>
        <div>
          <label>Duration (seconds)</label>
          <input class="number-input" type="number" min="1" max="10" step="0.5"
            .value="${String(ctx.videoDuration)}"
            @input="${e => {
              const v = parseFloat(e.target.value);
              ctx.videoDuration = isNaN(v) ? 5 : Math.max(1, Math.min(10, v));
              ctx._saveVideoPrefs();
              ctx.requestUpdate();
            }}" />
          <div class="video-meta">${frames} frames @ ${VIDEO_FPS} fps · max 10 s</div>
        </div>
      </div>
      <div class="steps-slider-row">
        <label style="margin-bottom:0; white-space:nowrap;">Steps:</label>
        <input type="range" min="1" max="20" step="1" .value="${ctx.videoSteps}" @input="${e => { ctx.videoSteps = parseInt(e.target.value, 10); ctx._saveVideoPrefs(); ctx.requestUpdate(); }}" />
        <span class="steps-value">${ctx.videoSteps}</span>
      </div>
      <div style="margin-top:12px; display:flex; align-items:center; gap:8px;">
        <input type="checkbox" id="videoAudio" .checked="${ctx.videoAudio}" @change="${e => { ctx.videoAudio = e.target.checked; ctx._saveVideoPrefs(); }}" style="width:auto; cursor:pointer;" />
        <label for="videoAudio" style="margin-bottom:0; cursor:pointer; font-size:0.85rem; user-select:none;">Generate audio / voice</label>
      </div>
      <div class="file-input-row">
        <div class="file-input-wrapper">
          <label>First frame (optional)</label>
          <input type="file" accept="image/*" data-video-first-frame @change="${e => {
            ctx.videoFirstFrame = e.target.files?.[0] || null;
            ctx.requestUpdate();
          }}" />
          <div class="file-label">${ctx.videoFirstFrame ? ctx.videoFirstFrame.name : 'No file selected — text-to-video'}</div>
        </div>
      </div>
      ${ctx.videoFirstFrame ? html`
        <button class="clear-btn" style="margin-top:8px;" @click="${() => {
          ctx.videoFirstFrame = null;
          const inp = ctx.renderRoot?.querySelector('input[data-video-first-frame]');
          if (inp) inp.value = '';
          ctx.requestUpdate();
        }}">Remove first frame</button>
      ` : ''}
      <div style="margin-top:14px;">
        <label>Prompt</label>
        <textarea .value="${ctx.videoPrompt}" @input="${e => { ctx.videoPrompt = e.target.value; }}" placeholder="Describe the video, including dialogue / voice cues…"></textarea>
      </div>
      <div style="margin-top:14px;">
        <label>Negative Prompt</label>
        <textarea .value="${ctx.videoNegativePrompt}" @input="${e => { ctx.videoNegativePrompt = e.target.value; ctx._saveVideoPrefs(); }}" placeholder="What to avoid…"></textarea>
      </div>
      <div style="margin-top:12px; display:flex; align-items:center; gap:8px;">
        <input type="checkbox" id="videoQuality" .checked="${ctx.videoQualityMode}" @change="${e => ctx._toggleQualityMode(e.target.checked)}" style="width:auto; cursor:pointer;" />
        <label for="videoQuality" style="margin-bottom:0; cursor:pointer; font-size:0.85rem; user-select:none;">Quality mode — base INT8 checkpoint, no turbo fold, CFG steering (steps → ${VIDEO_QUALITY_STEPS})</label>
      </div>
      ${ctx.videoQualityMode ? html`
        <div class="steps-slider-row" style="margin-top:10px;">
          <label style="margin-bottom:0; white-space:nowrap;">CFG:</label>
          <input type="range" min="1" max="6" step="0.1" .value="${ctx.videoCfg}" @input="${e => { ctx.videoCfg = parseFloat(e.target.value); ctx._saveVideoPrefs(); ctx.requestUpdate(); }}" />
          <span class="steps-value">${Number(ctx.videoCfg).toFixed(1)}</span>
        </div>
      ` : ''}
      ${ctx.videoErrorMsg ? html`<p class="error-msg">${ctx.videoErrorMsg}</p>` : ''}
      <div class="edit-submit-row">
        <button class="generate-btn" @click="${ctx._submitVideo}" ?disabled="${ctx.videoSubmitting || !ctx.videoPrompt.trim()}">
          ${ctx.videoSubmitting ? 'Submitting…' : '🎬 Generate Video'}
        </button>
      </div>
    </div>
  `;
}

export function renderForm(ctx, buttonLabel) {
  return html`
    <div class="card" style="margin-bottom: 16px;">
      <h2>🎨 Image Generator</h2>
      <div class="comfy-status-row">
        <div class="comfy-status-info">
          <span class="comfy-dot ${ctx.comfyStatus}"></span>
          <span class="comfy-status-text">ComfyUI: <strong>${{ off: 'Off', starting: 'Starting…', ready: 'Ready', stopping: 'Stopping…', error: 'Error' }[ctx.comfyStatus] || ctx.comfyStatus}</strong></span>
          ${ctx.comfyStatus === 'off' ? html`<span class="comfy-hint">auto-starts on generate</span>` : ''}
        </div>
        <button class="clear-btn comfy-toggle-btn" @click="${ctx._toggleComfy}" ?disabled="${ctx.comfyBusy}">
          ${ctx.comfyBusy ? 'Working…' : (ctx.comfyStatus === 'ready' || ctx.comfyStatus === 'starting' ? 'Stop ComfyUI' : 'Start ComfyUI')}
        </button>
      </div>
      <div class="row">
        <div>
          <label>Resolution</label>
          <select .value="${ctx.resolution}" @change="${e => { ctx.resolution = e.target.value; ctx._savePrefs(); }}">
            ${RESOLUTIONS.map(r => html`<option value="${r}" ?selected="${r === ctx.resolution}">${r}</option>`)}
          </select>
        </div>
        <div>
          <label>Images per prompt</label>
          <select .value="${String(ctx.numImages)}" @change="${e => { ctx.numImages = parseInt(e.target.value); ctx._savePrefs(); }}">
            ${[1,2,3,4,6,8].map(n => html`<option value="${n}" ?selected="${n === ctx.numImages}">${n}</option>`)}
          </select>
        </div>
      </div>
      <div style="margin-top:14px;">
        <label>Workflows</label>
        <div class="checkbox-group">
          ${WORKFLOWS.map(wf => html`
            <label class="wf-checkbox">
              <input type="checkbox"
                .checked="${ctx.selectedWorkflows.includes(wf.id)}"
                @change="${e => ctx._toggleWorkflow(wf.id, e.target.checked)}" />
              <span>${wf.label}</span>
            </label>
          `)}
        </div>
      </div>
      <div class="row" style="margin-top:14px;">
        <div>
          <label>Seed (optional)</label>
          <input type="text" .value="${ctx.seed}" @input="${e => { ctx.seed = e.target.value; }}" placeholder="Random" style="width:100%; padding:11px 14px; background:rgba(0,0,0,0.25); border:1px solid var(--border-color); border-radius:var(--radius-md); color:var(--text-primary); font-family:var(--font-sans); font-size:0.9rem; outline:none; box-sizing:border-box;">
        </div>
      </div>
      ${ctx.selectedWorkflows.includes('krea2') ? html`
        <div style="margin-top:14px; display:flex; flex-direction:column; gap:10px;">
          <div>
            <label>Conditioning Multiplier: <span style="color:var(--primary);">${ctx.kreaMultiplier.toFixed(1)}</span></label>
            <input type="range" min="0" max="4" step="0.1" value="${ctx.kreaMultiplier}" @input="${e => { ctx.kreaMultiplier = parseFloat(e.target.value); ctx._savePrefs(); }}" style="width:100%; accent-color: var(--primary);" />
          </div>
          <div>
            <label>Enhancer Strength: <span style="color:var(--primary);">${ctx.enhancerStrength.toFixed(1)}</span></label>
            <input type="range" min="0" max="2" step="0.1" value="${ctx.enhancerStrength}" @input="${e => { ctx.enhancerStrength = parseFloat(e.target.value); ctx._savePrefs(); }}" style="width:100%; accent-color: var(--primary);" />
          </div>
        </div>
      ` : ''}
      <div style="margin-top:14px;">
        <label>Prompt</label>
        <textarea .value="${ctx.prompt}" @input="${e => { ctx.prompt = e.target.value; }}" placeholder="Describe the image you want to generate…"></textarea>
      </div>
      <div style="margin-top:14px; display:flex; align-items:center; gap:8px;">
        <input type="checkbox" id="forceGenerate" .checked="${ctx.forceGenerate}" @change="${e => { ctx.forceGenerate = e.target.checked; }}" style="width:auto; cursor:pointer;" />
        <label for="forceGenerate" style="margin-bottom:0; cursor:pointer; font-size:0.85rem; user-select:none;">Force Generate (skip VRAM swap / keep LLM loaded)</label>
      </div>
      ${ctx.errorMsg ? html`<p class="error-msg">${ctx.errorMsg}</p>` : ''}
      <div style="margin-top:16px;">
        <button class="generate-btn" @click="${ctx._submit}" ?disabled="${ctx.submitting || !ctx.prompt.trim() || ctx.selectedWorkflows.length === 0}">
          ${buttonLabel}
        </button>
      </div>
    </div>
  `;
}

export function renderQueue(ctx, combinedQueue, hasDone) {
  if (combinedQueue.length === 0) {
    return html`
      <div class="card">
        <div class="empty-state">
          <div class="icon">✨</div>
          <p>No items in queue — submit a prompt above to start generating.</p>
        </div>
      </div>
    `;
  }
  return html`
    <div class="card">
      <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:16px;">
        <h2 style="margin:0;">Generation Queue</h2>
        ${hasDone ? html`<button class="clear-btn" @click="${ctx._clearDone}">Clear done</button>` : ''}
      </div>
      <div class="queue-list">
        ${combinedQueue.map(item => html`
          <div class="queue-item">
            <div class="qi-header">
              <div class="qi-prompt" title="${item.prompt}">${item.prompt}</div>
              <span class="status-pill ${ctx._pillClass(item.status, item.isOffline)}">${item.isOffline ? 'offline' : item.status}</span>
            </div>
            <div class="qi-sub">${ctx._subText(item)}</div>
            ${item.status === 'running' ? html`
              <div class="progress-bar">
                <div class="progress-fill" style="width:${Math.round((item.progress||0)*100)}%"></div>
              </div>
            ` : ''}
            ${item.status === 'completed' && item.model === 'tela-video' && item.video_ids?.length ? html`
              <div class="video-row">
                ${item.video_ids.map((fname, i) => html`
                  <div class="video-item">
                    <video class="video-thumb" src="/images/${fname}" controls muted playsinline preload="metadata"></video>
                    <div class="video-item-footer">
                      <span class="video-name">${fname}</span>
                      <button class="clear-btn" @click="${() => ctx._openLightbox(item.video_ids.map(f => `/images/${f}`), i)}">⛶ Open</button>
                    </div>
                  </div>
                `)}
              </div>
            ` : ''}
            ${item.status === 'completed' && item.model !== 'tela-video' && item.image_ids?.length ? html`
              <div class="thumb-row">
                ${item.image_ids.map((fname, i) => html`
                  <img class="thumb" src="/images/${fname}" alt="${fname}" @click="${() => ctx._openLightbox(item.image_ids.map(f => `/images/${f}`), i)}" @contextmenu="${e => { e.preventDefault(); ctx._openThumbnailMenu(item, i); }}" loading="lazy" />
                `)}
              </div>
            ` : ''}
            <div style="display:flex; gap:8px; margin-top:8px;">
              ${item.status === 'queued' || item.status === 'running' || item.isOffline ? html`
                <button class="clear-btn" @click="${() => ctx._cancelItem(item.id)}">Cancel</button>
              ` : ''}
              ${['completed', 'error', 'cancelled'].includes(item.status) && !item.isOffline ? html`
                <button class="clear-btn" @click="${() => ctx._rerunItem(item)}">Re-run</button>
              ` : ''}
            </div>
          </div>
        `)}
      </div>
    </div>
  `;
}

export function renderLightbox(ctx) {
  if (!ctx._lightbox) return '';
  const src = ctx._lightbox.images[ctx._lightbox.index];
  const isVideo = /\.(mp4|webm)(\?|$)/i.test(src || '');
  return html`
    <div class="lightbox" @click="${e => e.target === e.currentTarget && ctx._closeLightbox()}">
      <button class="lightbox-close" @click="${ctx._closeLightbox}">✕</button>
      ${isVideo
        ? html`<video src="${src}" controls autoplay playsinline></video>`
        : html`<img src="${src}" alt="Generated image" />`}
      ${ctx._lightbox.images.length > 1 ? html`
        <div class="lightbox-nav">
          <button @click="${() => ctx._lightboxNav(-1)}">◀ Prev</button>
          <span style="color:#fff; font-size:0.85rem; align-self:center;">
            ${ctx._lightbox.index + 1} / ${ctx._lightbox.images.length}
          </span>
          <button @click="${() => ctx._lightboxNav(1)}">Next ▶</button>
        </div>
      ` : ''}
    </div>
  `;
}

export function renderActionSheet(ctx) {
  if (!ctx.activeThumbnailMenu) return '';
  return html`
    <div class="action-sheet-backdrop" @click="${ctx._closeThumbnailMenu}">
      <div class="action-sheet" @click="${e => e.stopPropagation()}">
        <div class="action-sheet-header">
          <div class="action-sheet-title">Image Options</div>
          <button class="action-sheet-close" @click="${ctx._closeThumbnailMenu}">✕</button>
        </div>
        <div class="action-sheet-info">
          <p class="action-sheet-prompt">${ctx.activeThumbnailMenu.item.prompt}</p>
          <div class="action-sheet-meta">
            ${ctx.activeThumbnailMenu.item.seeds && ctx.activeThumbnailMenu.index < ctx.activeThumbnailMenu.item.seeds.length ? html`
              <span>Seed: ${ctx.activeThumbnailMenu.item.seeds[ctx.activeThumbnailMenu.index]}</span>
            ` : ''}
          </div>
        </div>
        <div class="action-sheet-buttons">
          <button class="action-btn" @click="${() => { ctx._copyPromptText(ctx.activeThumbnailMenu.item.prompt); ctx._closeThumbnailMenu(); }}">
            📋 Copy Prompt
          </button>
          <button class="action-btn" @click="${() => { ctx._regenerateSingleImage(ctx.activeThumbnailMenu.item, ctx.activeThumbnailMenu.index); ctx._closeThumbnailMenu(); }}">
            🔄 Regenerate Single Image
          </button>
        </div>
      </div>
    </div>
  `;
}
