import { opQueue } from '../../utils/op-queue.js';

export const RESOLUTIONS = [
  '1920x1088', '1088x1920', '1280x720', '720x1280',
  '1024x1024', '1536x864', '864x1536',
];

export const VIDEO_RESOLUTIONS = [
  '736x1280', '1280x736', '1024x1024',
  '480x832', '832x480', '512x512',
];
export const VIDEO_FPS = 24;
export const VIDEO_MIN_DURATION = 1;
export const VIDEO_MAX_DURATION = 10;
export const DEFAULT_VIDEO_NEGATIVE_PROMPT = 'flickering lights, morphing face, extra fingers, distorted iced coffee glass, frozen steam, static rain, floating umbrella, jerky camera, sudden cuts, text distortion, plastic skin, unnatural hair physics, oversaturated, watermark';
export const VIDEO_DEFAULT_CFG = 3.5;
export const VIDEO_QUALITY_STEPS = 20;

export function computeVideoFrames(duration) {
  const d = Math.max(VIDEO_MIN_DURATION, Math.min(VIDEO_MAX_DURATION, Number(duration) || 5));
  return Math.max(1, Math.round(d * VIDEO_FPS));
}

export async function refreshVideoStatus(ctx) {
  try {
    const res = await fetch('/api/video/status');
    if (!res.ok) {
      ctx.videoStatus = 'error';
      return;
    }
    const data = await res.json();
    ctx.videoDetail = data;
    if (!data.reachable) ctx.videoStatus = 'unreachable';
    else if (data.ready === false) ctx.videoStatus = data.status || 'error';
    else ctx.videoStatus = 'ready';
    ctx.requestUpdate();
  } catch (e) {
    ctx.videoStatus = 'unreachable';
    ctx.requestUpdate();
  }
}

export async function refreshComfyStatus(ctx) {
  try {
    const res = await fetch('/api/comfyui/status');
    if (!res.ok) return;
    const data = await res.json();
    ctx.comfyStatus = data.status || 'off';
    ctx.comfyDetail = data;
    ctx.requestUpdate();
  } catch (e) {
    // Keep last known status if the backend is unreachable.
  }
}

export async function toggleComfy(ctx) {
  if (ctx.comfyBusy) return;
  ctx.comfyBusy = true;
  try {
    const target = (ctx.comfyStatus === 'ready' || ctx.comfyStatus === 'starting') ? 'stop' : 'start';
    const res = await fetch(`/api/comfyui/${target}`, { method: 'POST' });
    if (!res.ok) {
      const err = await res.json();
      ctx.errorMsg = err.detail || 'ComfyUI action failed';
    } else {
      ctx.errorMsg = '';
    }
    await refreshComfyStatus(ctx);
  } catch (e) {
    ctx.errorMsg = e.message;
  } finally {
    ctx.comfyBusy = false;
    ctx.requestUpdate();
  }
}

export async function submitTask(ctx) {
  if (!ctx.prompt.trim()) { ctx.errorMsg = 'Please enter a prompt.'; return; }
  if (ctx.selectedWorkflows.length === 0) { ctx.errorMsg = 'Select at least one workflow.'; return; }
  ctx.errorMsg = '';
  ctx.submitting = true;
  ctx._savePrefs();

  try {
    const activeRes = await fetch('/api/llm/models');
    if (activeRes.ok) {
      const activeData = await activeRes.json();
      const loadedModel = activeData.data?.find(m => m.status === 'loaded' || m.status?.value === 'loaded');
      if (loadedModel) {
        sessionStorage.setItem('previous_model_name', loadedModel.id);
      }
    }
  } catch (e) {
    console.warn("Failed to retrieve active model before swapping", e);
  }

  const seedVal = ctx.seed.trim();
  const seedNum = parseInt(seedVal, 10);

  // If only one workflow selected, use single-model mode
  const isMulti = ctx.selectedWorkflows.length > 1;
  const body = {
    prompt: ctx.prompt.trim(),
    resolution: ctx.resolution,
    num_images: isMulti ? ctx.selectedWorkflows.length : ctx.numImages,
    model: isMulti ? 'both' : ctx.selectedWorkflows[0],
    selected_workflows: ctx.selectedWorkflows,
    seed: (seedVal !== '' && !isNaN(seedNum)) ? seedNum : null,
    force_generate: ctx.forceGenerate,
    krea_multiplier: ctx.selectedWorkflows.includes('krea2') ? ctx.kreaMultiplier : null,
    enhancer_strength: ctx.selectedWorkflows.includes('krea2') ? ctx.enhancerStrength : null,
  };

  if (!navigator.onLine) {
    opQueue.push('/api/generate/queue', { method: 'POST', body: JSON.stringify(body) });
    ctx.prompt = '';
    ctx.submitting = false;
    return;
  }

  try {
    const res = await fetch('/api/generate/queue', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    if (!res.ok) {
      const err = await res.json();
      throw new Error(err.detail || 'Unknown error');
    }
    ctx.prompt = '';
  } catch (e) {
    ctx.errorMsg = e.message;
  } finally {
    ctx.submitting = false;
  }
}

export async function cancelItem(id) {
  if (id.startsWith('op_')) {
    opQueue.queue = opQueue.queue.filter(op => op.id !== id);
    localStorage.setItem('op_queue', JSON.stringify(opQueue.queue));
    window.dispatchEvent(new CustomEvent('op-queue-changed', { detail: opQueue.queue }));
    return;
  }
  if (!navigator.onLine) {
    opQueue.push(`/api/generate/queue/${id}`, { method: 'DELETE' });
    return;
  }
  await fetch(`/api/generate/queue/${id}`, { method: 'DELETE' });
}

export async function clearDone() {
  if (!navigator.onLine) {
    opQueue.push('/api/generate/queue', { method: 'DELETE' });
    return;
  }
  await fetch('/api/generate/queue', { method: 'DELETE' });
}

export async function regenerateSingleImage(ctx, item, index) {
  ctx.errorMsg = '';
  const seed = item.seeds && index < item.seeds.length ? item.seeds[index] : null;
  // Use the first selected workflow or item.model for regeneration
  const wfs = item.selected_workflows || [item.model || 'zimage'];
  try {
    const res = await fetch('/api/generate/queue', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        prompt: item.prompt,
        resolution: item.resolution || '1024x1024',
        num_images: 1,
        seed: seed,
        model: wfs[0],
        selected_workflows: [wfs[0]],
      }),
    });
    if (!res.ok) {
      const err = await res.json();
      throw new Error(err.detail || 'Unknown error');
    }
  } catch (e) {
    ctx.errorMsg = e.message;
  }
}

export async function rerunItem(ctx, item) {
  ctx.errorMsg = '';
  if (item.model === 'tela-video') {
    ctx.videoErrorMsg = '';
    try {
      const res = await fetch(`/api/generate/video/${item.id}/rerun`, { method: 'POST' });
      if (!res.ok) {
        const err = await res.json();
        throw new Error(err.detail || 'Unknown error');
      }
    } catch (e) {
      ctx.videoErrorMsg = e.message;
      ctx.requestUpdate();
    }
    return;
  }
  const wfs = item.selected_workflows || [item.model || 'zimage'];
  try {
    const res = await fetch('/api/generate/queue', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        prompt: item.prompt,
        resolution: item.resolution || '1024x1024',
        num_images: item.total_images || item.num_images || 1,
        model: wfs.length > 1 ? 'both' : wfs[0],
        selected_workflows: wfs,
        krea_multiplier: item.krea_multiplier,
        enhancer_strength: item.enhancer_strength,
      }),
    });
    if (!res.ok) {
      const err = await res.json();
      throw new Error(err.detail || 'Unknown error');
    }
  } catch (e) {
    ctx.errorMsg = e.message;
  }
}

export async function submitVideoTask(ctx) {
  if (!ctx.videoPrompt.trim()) {
    ctx.videoErrorMsg = 'Please enter a video prompt.';
    ctx.requestUpdate();
    return;
  }
  if (!VIDEO_RESOLUTIONS.includes(ctx.videoResolution)) {
    ctx.videoErrorMsg = 'Please choose a supported resolution.';
    ctx.requestUpdate();
    return;
  }
  const durationRaw = Number(ctx.videoDuration) || 5;
  const duration = Math.max(VIDEO_MIN_DURATION, Math.min(VIDEO_MAX_DURATION, durationRaw));
  const stepsRaw = parseInt(ctx.videoSteps, 10) || 8;
  const steps = Math.max(1, Math.min(50, stepsRaw));

  ctx.videoErrorMsg = '';
  if (!navigator.onLine) {
    ctx.videoErrorMsg = 'Video generation requires an online connection (uploads a first-frame image when selected).';
    ctx.requestUpdate();
    return;
  }
  ctx.videoSubmitting = true;
  if (typeof ctx._saveVideoPrefs === 'function') ctx._saveVideoPrefs();
  ctx.requestUpdate();

  const fd = new FormData();
  fd.append('prompt', ctx.videoPrompt.trim());
  fd.append('negative_prompt', (ctx.videoNegativePrompt || '').trim());
  fd.append('quality_mode', ctx.videoQualityMode ? 'true' : 'false');
  if (ctx.videoQualityMode) {
    fd.append('cfg', String(Number(ctx.videoCfg) || VIDEO_DEFAULT_CFG));
  }
  fd.append('resolution', ctx.videoResolution);
  fd.append('duration_seconds', String(duration));
  fd.append('steps', String(steps));
  fd.append('audio', ctx.videoAudio ? 'true' : 'false');
  if (ctx.videoFirstFrame) {
    fd.append('first_frame', ctx.videoFirstFrame);
  }

  try {
    const res = await fetch('/api/generate/video', {
      method: 'POST',
      body: fd,
    });
    if (!res.ok) {
      let detail = 'Unknown error';
      try {
        const err = await res.json();
        detail = err.detail || detail;
      } catch {}
      throw new Error(detail);
    }
    ctx.videoPrompt = '';
    ctx.videoFirstFrame = null;
    const input = ctx.renderRoot?.querySelector('input[data-video-first-frame]');
    if (input) input.value = '';
  } catch (e) {
    ctx.videoErrorMsg = e.message;
  } finally {
    ctx.videoSubmitting = false;
    ctx.requestUpdate();
  }
}

export async function submitEditTask(ctx) {
  if (!ctx.editPrompt.trim()) {
    ctx.editErrorMsg = 'Please enter an edit prompt.';
    ctx.requestUpdate();
    return;
  }
  if (!ctx.imageA) {
    ctx.editErrorMsg = 'Please select at least one image.';
    ctx.requestUpdate();
    return;
  }
  ctx.editErrorMsg = '';
  ctx.editSubmitting = true;

  const fd = new FormData();
  fd.append('image_a', ctx.imageA);
  if (ctx.imageB) {
    fd.append('image_b', ctx.imageB);
  }
  fd.append('prompt', ctx.editPrompt.trim());
  fd.append('steps', String(ctx.editSteps));

  try {
    const res = await fetch('/api/generate/edit', {
      method: 'POST',
      body: fd,
    });
    if (!res.ok) {
      const err = await res.json();
      throw new Error(err.detail || 'Unknown error');
    }
    ctx.editPrompt = '';
    ctx.imageA = null;
    ctx.imageB = null;
    // Reset the file input elements
    const inputs = ctx.renderRoot?.querySelectorAll('input[type="file"]');
    if (inputs) inputs.forEach(inp => { inp.value = ''; });
  } catch (e) {
    ctx.editErrorMsg = e.message;
  } finally {
    ctx.editSubmitting = false;
    ctx.requestUpdate();
  }
}
