// Server-aware model status, selection, reload, and vision checks for the chat tab.
import { fetchContextInfo } from './_messages.js';

export function _api(ctx, endpoint) {
  const apis = {
    primary: {
      chat_completions: '/api/chat/completions',
      models: '/api/llm/models',
      vision: '/models/vision-capabilities',
      load: '/api/llm/models/load',
      ini: '/models',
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