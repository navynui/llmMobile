import { LitElement } from 'lit';
import '../components/openui-renderer.js';
import { chatStyles } from './chat-tab/_styles.js';
import * as logic from './chat-tab/_logic.js';
import { renderChat } from './chat-tab/_templates.js';

export class ChatTab extends LitElement {
  static properties = {
    messages: { type: Array },
    inputActive: { type: Boolean },
    isGenerating: { type: Boolean },
    metadata: { type: Object },
    visionCapable: { type: Boolean },
    showReloadBanner: { type: Boolean },
    previousModelName: { type: String },
    isReloading: { type: Boolean },
    chatServer: { type: String },
    loadedModelName: { type: String },
    availableModels: { type: Array },
    toolsEnabled: { type: Boolean },
    ragEnabled: { type: Boolean },
    loadingModel: { type: Boolean },
    loadProgress: { type: Number },
    activeRunId: { type: String },
    contextInfo: { type: Object },
    ctxPopoverOpen: { type: Boolean },
    autoCompact: { type: Boolean },
    compactThreshold: { type: Number },
    isCompacting: { type: Boolean },
    lastTimings: { type: Object },
    contextSummary: { type: String },
    compactedUpToId: { type: String },
    compactedCount: { type: Number },
    activeSummaryText: { type: String },
    draftText: { type: String }
  };

  static styles = chatStyles;

  constructor() {
    super();
    this.messages = [];
    this.inputActive = false;
    this.isGenerating = false;
    this.metadata = null;
    this.visionCapable = false;
    this.showReloadBanner = false;
    this.previousModelName = '';
    this.isReloading = false;
    this.chatServer = 'primary';
    this.loadedModelName = '';
    this.availableModels = [];
    this.toolsEnabled = false;
    this.ragEnabled = false;
    this.loadingModel = false;
    this.loadProgress = -1;
    this.activeRunId = '';
    this._streamingRunId = '';
    this._runAbortCtrl = null;
    this._onVisibilityBound = () => {
      if (document.visibilityState === 'visible' && !this._streamingRunId) {
        logic.resumeActiveRun(this);
      }
    };
    this.contextInfo = { n_ctx: null, model: null };
    this.ctxPopoverOpen = false;
    this.autoCompact = true;
    this.compactThreshold = 75;
    this.isCompacting = false;
    this.lastTimings = null;
    this.contextSummary = '';
    this.compactedUpToId = '';
    this.compactedCount = 0;
    this.activeSummaryText = '';
    this.draftText = '';

    try {
      const prefs = JSON.parse(localStorage.getItem('chat_compact_prefs') || '{}');
      if (typeof prefs.autoCompact === 'boolean') this.autoCompact = prefs.autoCompact;
      if ([70, 75, 85].includes(prefs.compactThreshold)) this.compactThreshold = prefs.compactThreshold;
    } catch { /* ignore */ }

    try {
      const cs = JSON.parse(localStorage.getItem('chat_compact_state') || '{}');
      if (typeof cs.summary === 'string') this.contextSummary = cs.summary;
      if (typeof cs.compactedUpToId === 'string') this.compactedUpToId = cs.compactedUpToId;
      if (typeof cs.compactedCount === 'number') this.compactedCount = cs.compactedCount;
    } catch { /* ignore */ }

    let activeAssistantId = '';
    try {
      const ar = JSON.parse(localStorage.getItem('chat_active_run') || 'null');
      if (ar && ar.assistantMessageId) {
        activeAssistantId = ar.assistantMessageId;
        this.activeRunId = ar.runId || '';
      }
    } catch { /* ignore */ }

    // Load chat history from localStorage
    const saved = localStorage.getItem('chat_history');
    if (saved) {
      try {
        const parsed = JSON.parse(saved);
        // Sanitize: history is a record, not live state — collapse any
        // in-flight artifacts EXCEPT the message tied to an active backend run.
        this.messages = parsed
          .filter(m => m && (m.role === 'user' || m.role === 'assistant' || m.role === 'system_divider'))
          .map(m => {
            const id = m.id || logic.makeMessageId();
            const isActive = activeAssistantId && id === activeAssistantId;
            return { ...m, id, done: isActive ? false : true, isThinking: isActive ? Boolean(m.isThinking) : false };
          });
      } catch (e) {
        this.messages = [];
      }
    }
  
    this.imageAttachment = null;
    this.imageSent = false;
  }

  connectedCallback() {
    super.connectedCallback();
    this.statusPoll = setInterval(() => logic.checkModelStatus(this), 3000);
    document.addEventListener('visibilitychange', this._onVisibilityBound);
  }

  disconnectedCallback() {
    super.disconnectedCallback();
    if (this.statusPoll) clearInterval(this.statusPoll);
    document.removeEventListener('visibilitychange', this._onVisibilityBound);
  }

  async firstUpdated() {
    await logic.checkVisionSupport(this);
    await logic.checkModelStatus(this);
    await logic.fetchAvailableModels(this);
    await logic.fetchContextInfo(this);
    await logic.resumeActiveRun(this);
  }

  updated(changedProperties) {
    if (changedProperties.has('messages')) {
      logic.scrollToBottom(this);
      // Cache history (keep last 100)
      if (this.messages.length > 100) {
        this.messages = this.messages.slice(this.messages.length - 100);
      }
      localStorage.setItem('chat_history', JSON.stringify(this.messages));
    }
    
    // Check vision capability when metadata changes
    if (changedProperties.has('metadata')) {
      logic.checkVisionSupport(this);
    }
  }

  render() {
    return renderChat(this);
  }
}

customElements.define('chat-tab', ChatTab);
