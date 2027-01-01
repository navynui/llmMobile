import { LitElement, html } from 'lit';
import { opQueue } from '../utils/op-queue.js';
import { generatorStyles } from './generator-tab/_styles.js';
import { submitTask, cancelItem, clearDone, regenerateSingleImage, rerunItem, submitEditTask, submitVideoTask, refreshComfyStatus, toggleComfy, refreshVideoStatus, VIDEO_RESOLUTIONS, DEFAULT_VIDEO_NEGATIVE_PROMPT, VIDEO_DEFAULT_CFG, VIDEO_QUALITY_STEPS } from './generator-tab/_logic.js';
import { renderForm, renderEditForm, renderVideoForm, renderQueue, renderLightbox, renderActionSheet } from './generator-tab/_templates.js';

export class GeneratorTab extends LitElement {
  static properties = {
    prompt: { type: String },
    resolution: { type: String },
    numImages: { type: Number },
    queue: { type: Array },
    submitting: { type: Boolean },
    errorMsg: { type: String },
    activeThumbnailMenu: { type: Object },
    selectedWorkflows: { type: Array },
    seed: { type: String },
    forceGenerate: { type: Boolean },
    kreaMultiplier: { type: Number },
    enhancerStrength: { type: Number },
    editPrompt: { type: String },
    editSteps: { type: Number },
    editSubmitting: { type: Boolean },
    editErrorMsg: { type: String },
    comfyStatus: { type: String },
    comfyBusy: { type: Boolean },
    comfyDetail: { type: Object },
    videoPrompt: { type: String },
    videoNegativePrompt: { type: String },
    videoQualityMode: { type: Boolean },
    videoCfg: { type: Number },
    videoResolution: { type: String },
    videoDuration: { type: Number },
    videoSteps: { type: Number },
    videoAudio: { type: Boolean },
    videoFirstFrame: { type: Object },
    videoSubmitting: { type: Boolean },
    videoErrorMsg: { type: String },
    videoStatus: { type: String },
    videoDetail: { type: Object },
  };

  static styles = generatorStyles;

  constructor() {
    super();
    this.prompt = localStorage.getItem('gen_prompt') || '';
    this.resolution = localStorage.getItem('gen_resolution') || '1920x1088';
    this.numImages = parseInt(localStorage.getItem('gen_num_images') || '1', 10);
    this.selectedWorkflows = JSON.parse(localStorage.getItem('gen_selected_workflows') || '["zimage"]');
    this.seed = '';
    this.queue = [];
    this.submitting = false;
    this.errorMsg = '';
    this._lightbox = null;
    this.activeThumbnailMenu = null;
    this.forceGenerate = false;
    this.kreaMultiplier = parseFloat(localStorage.getItem('krea_multiplier')) || 1;
    this.enhancerStrength = parseFloat(localStorage.getItem('enhancer_strength')) || 1;
    this.editPrompt = '';
    this.editSteps = 8;
    this.editSubmitting = false;
    this.editErrorMsg = '';
    this.imageA = null;
    this.imageB = null;
    this.comfyStatus = 'off';
    this.comfyBusy = false;
    this.comfyDetail = null;
    this._comfyTimer = null;

    const savedDuration = parseFloat(localStorage.getItem('vid_duration') || '5');
    this.videoPrompt = '';
    const savedNeg = localStorage.getItem('vid_negative_prompt');
    this.videoNegativePrompt = savedNeg === null ? DEFAULT_VIDEO_NEGATIVE_PROMPT : savedNeg;
    this.videoQualityMode = localStorage.getItem('vid_quality') === '1';
    const savedCfg = parseFloat(localStorage.getItem('vid_cfg'));
    this.videoCfg = isNaN(savedCfg) ? VIDEO_DEFAULT_CFG : Math.max(1, Math.min(6, savedCfg));
    const savedRes = localStorage.getItem('vid_resolution') || '736x1280';
    this.videoResolution = VIDEO_RESOLUTIONS.includes(savedRes) ? savedRes : '736x1280';
    this.videoDuration = isNaN(savedDuration) ? 5 : Math.max(1, Math.min(10, savedDuration));
    const savedSteps = parseInt(localStorage.getItem('vid_steps') || '8', 10);
    this.videoSteps = isNaN(savedSteps) ? 8 : Math.max(1, Math.min(50, savedSteps));
    this.videoAudio = localStorage.getItem('vid_audio') !== '0';
    this.videoFirstFrame = null;
    this.videoSubmitting = false;
    this.videoErrorMsg = '';
    this.videoStatus = 'unknown';
    this.videoDetail = null;
    this._videoTimer = null;
  }

  connectedCallback() {
    super.connectedCallback();
    this._onOpQueueChanged = () => this.requestUpdate();
    window.addEventListener('op-queue-changed', this._onOpQueueChanged);
    this._onQueueUpdate = () => this.requestUpdate();
    window.addEventListener('queue-update', this._onQueueUpdate);
    this._startComfyPolling();
    this._startVideoPolling();
  }

  disconnectedCallback() {
    super.disconnectedCallback();
    window.removeEventListener('op-queue-changed', this._onOpQueueChanged);
    window.removeEventListener('queue-update', this._onQueueUpdate);
    this._stopComfyPolling();
    this._stopVideoPolling();
  }

  _startVideoPolling() {
    this._stopVideoPolling();
    refreshVideoStatus(this);
    this._videoTimer = setInterval(() => refreshVideoStatus(this), 8000);
  }

  _stopVideoPolling() {
    if (this._videoTimer) {
      clearInterval(this._videoTimer);
      this._videoTimer = null;
    }
  }

  _saveVideoPrefs() {
    localStorage.setItem('vid_resolution', this.videoResolution);
    localStorage.setItem('vid_duration', String(this.videoDuration));
    localStorage.setItem('vid_steps', String(this.videoSteps));
    localStorage.setItem('vid_audio', this.videoAudio ? '1' : '0');
    localStorage.setItem('vid_negative_prompt', this.videoNegativePrompt || '');
    localStorage.setItem('vid_quality', this.videoQualityMode ? '1' : '0');
    localStorage.setItem('vid_cfg', String(this.videoCfg));
  }

  _toggleQualityMode(on) {
    this.videoQualityMode = !!on;
    // Quality mode pairs the base INT8 checkpoint with a full-step schedule;
    // routine mode keeps the fast folded-turbo draft steps.
    this.videoSteps = on ? VIDEO_QUALITY_STEPS : 8;
    this._saveVideoPrefs();
    this.requestUpdate();
  }

  _startComfyPolling() {
    this._stopComfyPolling();
    refreshComfyStatus(this);
    this._comfyTimer = setInterval(() => refreshComfyStatus(this), 4000);
  }

  _stopComfyPolling() {
    if (this._comfyTimer) {
      clearInterval(this._comfyTimer);
      this._comfyTimer = null;
    }
  }

  _savePrefs() {
    localStorage.setItem('gen_prompt', this.prompt);
    localStorage.setItem('gen_resolution', this.resolution);
    localStorage.setItem('gen_num_images', String(this.numImages));
    localStorage.setItem('gen_selected_workflows', JSON.stringify(this.selectedWorkflows));
    localStorage.setItem('krea_multiplier', String(this.kreaMultiplier));
    localStorage.setItem('enhancer_strength', String(this.enhancerStrength));
  }

  _toggleWorkflow(id, checked) {
    if (checked) {
      if (!this.selectedWorkflows.includes(id)) {
        this.selectedWorkflows = [...this.selectedWorkflows, id];
      }
    } else {
      if (this.selectedWorkflows.length > 1) {
        this.selectedWorkflows = this.selectedWorkflows.filter(w => w !== id);
      }
    }
    this._savePrefs();
    this.requestUpdate();
  }

  async _submit() { await submitTask(this); }
  async _submitEdit() { await submitEditTask(this); }
  async _submitVideo() { await submitVideoTask(this); }
  async _refreshVideoStatus() { await refreshVideoStatus(this); }
  async _cancelItem(id) { await cancelItem(id); }
  async _clearDone() { await clearDone(); }
  async _regenerateSingleImage(item, index) { await regenerateSingleImage(this, item, index); }
  async _rerunItem(item) { await rerunItem(this, item); }
  async _refreshComfyStatus() { await refreshComfyStatus(this); }
  async _toggleComfy() { await toggleComfy(this); }

  _openThumbnailMenu(item, index) {
    this.activeThumbnailMenu = { item, index };
    this.requestUpdate();
  }

  _closeThumbnailMenu() {
    this.activeThumbnailMenu = null;
    this.requestUpdate();
  }

  async _copyPromptText(text) {
    try {
      await navigator.clipboard.writeText(text);
    } catch {}
  }

  _openLightbox(images, index) {
    this._lightbox = { images, index };
    this.requestUpdate();
  }

  _closeLightbox() {
    this._lightbox = null;
    this.requestUpdate();
  }

  _lightboxNav(dir) {
    if (!this._lightbox) return;
    const len = this._lightbox.images.length;
    this._lightbox = { ...this._lightbox, index: (this._lightbox.index + dir + len) % len };
    this.requestUpdate();
  }

  _pillClass(status, isOffline) {
    if (isOffline) return 'pill-offline';
    return { queued: 'pill-queued', running: 'pill-running', completed: 'pill-completed', error: 'pill-error', cancelled: 'pill-cancelled' }[status] || 'pill-queued';
  }

  _workflowLabel(wf) {
    const labels = {
      'z-image-turbo': 'Z-Image',
      'zimage': 'Z-Image',
      'krea2-turbo': 'Krea2',
      'krea2': 'Krea2',
      'boogu-turbo': 'Boogu',
      'boogu': 'Boogu',
      'tela-video': '🎬 Video',
    };
    return labels[wf] || wf;
  }

  _subText(item) {
    if (item.isOffline) return 'Queued offline · Awaiting connection';
    if (item.model === 'tela-video') {
      const res = item.resolution || '';
      const dur = Number(item.duration_seconds || (item.frames ? item.frames / 24 : 5));
      const durLabel = `${Number.isInteger(dur) ? dur : dur.toFixed(1)}s`;
      const frames = item.frames || Math.round(dur * 24);
      if (item.status === 'running') {
        return `Video · ${res} · ${durLabel} · ${Math.round((item.progress || 0) * 100)}%`;
      }
      if (item.status === 'completed') {
        return `Video · ${res} · ${durLabel} · ${frames}f · ${item.audio ? 'audio' : 'no audio'}`;
      }
      if (item.status === 'error') return `Video error: ${item.error || 'Unknown error'}`;
      if (item.status === 'cancelled') return `Video · ${res} · cancelled`;
      return `Video · ${res} · ${durLabel} · ${frames}f · ${item.steps || 8} steps`;
    }
    if (item.model === 'krea2-edit') return `Edit · ${item.edit_steps || 8} steps`;
    if (item.model === 'both' || (item.sub_items && item.sub_items.length > 1)) {
      const subItems = item.sub_items || [];
      const idx = Math.min(item.current_sub_index || 0, subItems.length - 1);
      const current = subItems[idx]?.workflow || '?';
      const label = this._workflowLabel(current);
      return `Multi · ${label} (${idx + 1}/${subItems.length})`;
    }
    if (item.status === 'running') {
      return `Image ${item.image_num || 1}/${item.total_images} · ${Math.round((item.progress || 0) * 100)}%`;
    }
    if (item.status === 'completed') return `${item.image_ids?.length || 0} image(s) generated`;
    if (item.status === 'error') return item.error || 'Unknown error';
    return `${item.resolution} · ${item.num_images} image(s)`;
  }

  render() {
    const offlineOps = opQueue.getQueue().filter(op => op.url === '/api/generate/queue' && op.status === 'pending');
    const offlineItems = offlineOps.map(op => {
      let promptText = 'Generation Task';
      let resVal = '1024x1024';
      let numImgs = 1;
      let model = 'zimage';
      try {
        const body = JSON.parse(op.body);
        promptText = body.prompt;
        resVal = body.resolution || resVal;
        numImgs = body.num_images || numImgs;
        model = body.model || model;
      } catch {}
      return {
        id: op.id,
        prompt: promptText,
        resolution: resVal,
        num_images: numImgs,
        model,
        status: 'queued',
        isOffline: true,
        image_ids: [],
        progress: 0.0,
      };
    });
    const combinedQueue = [...offlineItems, ...(this.queue || [])];
    const hasDone = combinedQueue.some(q => ['completed','error','cancelled'].includes(q.status));
    const count = this.selectedWorkflows.length;
    const buttonLabel = this.submitting ? 'Submitting…' : (count > 1 ? `🔀 Generate (${count} workflows)` : this.selectedWorkflows[0] === 'krea2' ? '🎨 Generate' : this.selectedWorkflows[0] === 'boogu' ? '🖼️ Generate' : '⚡ Generate');
    
    return html`
      ${renderForm(this, buttonLabel)}
      ${renderEditForm(this)}
      ${renderVideoForm(this)}
      ${renderQueue(this, combinedQueue, hasDone)}
      ${renderLightbox(this)}
      ${renderActionSheet(this)}
    `;
  }
}

customElements.define('generator-tab', GeneratorTab);
