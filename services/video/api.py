"""FastAPI-facing queue/status helpers for tela video generation."""
import asyncio
import datetime
import uuid

from fastapi import HTTPException

from utils.common import MODEL_TELA_VIDEO

from . import client as tela_client
from . import service as video_service
from .service import (
    VIDEO_DEFAULT_DURATION,
    VIDEO_DEFAULT_STEPS,
    VIDEO_FPS,
    VIDEO_MAX_DURATION,
    VIDEO_RESOLUTIONS,
)


def _validate_inputs(prompt, resolution, duration_seconds, steps, negative_prompt="",
                     quality_mode=False, cfg=None):
    prompt = (prompt or "").strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="Video prompt must not be empty.")
    try:
        resolution = video_service.normalize_resolution(resolution)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    duration = video_service.normalize_duration(duration_seconds)
    frames = video_service.compute_frames(duration)
    steps = video_service.normalize_steps(steps)
    negative_prompt = (negative_prompt or "").strip()
    quality_mode = video_service.parse_bool(quality_mode, False)
    cfg_value = None
    if quality_mode:
        cfg_value = video_service.normalize_cfg(
            cfg if cfg is not None else video_service.VIDEO_DEFAULT_CFG
        )
        # tela's own rule: --cfg > 1.0 requires a non-empty negative prompt.
        if cfg_value > 1.0 and not negative_prompt:
            raise HTTPException(
                status_code=400,
                detail="CFG above 1.0 requires a non-empty negative prompt.",
            )
    return prompt, resolution, duration, frames, steps, negative_prompt, quality_mode, cfg_value


async def _preflight_video_or_503(active: bool) -> dict | None:
    """Check tela availability (and capacity when idle); raise 503 on refusal."""
    if active:
        # The queue is already active, so a follow-up only appends work. Still
        # verify tela serve itself is reachable.
        try:
            return await tela_client.health()
        except Exception as e:
            raise HTTPException(status_code=503, detail=str(e))
    from .capacity import ensure_video_capacity, VideoCapacityError

    try:
        return await ensure_video_capacity()
    except VideoCapacityError as e:
        raise HTTPException(status_code=503, detail=str(e))


async def submit_video_to_queue(
    *,
    prompt: str,
    resolution: str,
    duration_seconds: float = VIDEO_DEFAULT_DURATION,
    steps: int = VIDEO_DEFAULT_STEPS,
    audio: bool = True,
    first_frame_path: str | None = None,
    first_frame_filename: str | None = None,
    negative_prompt: str = "",
    quality_mode: bool = False,
    cfg: float | None = None,
) -> dict:
    """Queue a tela video job on the shared generation queue."""
    from services.comfy.queue_state import (
        _queue_lock,
        get_gen_queue,
        is_generation_active,
        is_queue_running,
        set_queue_running,
        broadcast_queue,
    )
    from services.comfy.worker import queue_worker, _cancel_pending_cooldown
    from services.comfy.lifecycle import touch_activity
    from services.push_svc import send_push

    prompt, resolution, duration, frames, steps, negative_prompt, quality_mode, cfg_value = _validate_inputs(
        prompt, resolution, duration_seconds, steps, negative_prompt, quality_mode, cfg
    )
    audio_on = video_service.normalize_audio(audio)

    active = is_generation_active()
    await _preflight_video_or_503(active)

    queue_id = "q" + uuid.uuid4().hex[:8]
    item = {
        "id": queue_id,
        "prompt": prompt,
        "negative_prompt": negative_prompt,
        "quality_mode": quality_mode,
        "cfg": cfg_value,
        "resolution": resolution,
        "duration_seconds": duration,
        "frames": frames,
        "steps": steps,
        "audio": audio_on,
        "audio_mode": "generate" if audio_on else "none",
        "first_frame_path": first_frame_path,
        "first_frame_filename": first_frame_filename,
        "model": MODEL_TELA_VIDEO,
        "selected_workflows": [MODEL_TELA_VIDEO],
        "force_generate": False,
        "krea_multiplier": None,
        "enhancer_strength": None,
        "sub_items": [],
        "current_sub_index": 0,
        "status": "queued",
        "image_ids": [],
        "video_ids": [],
        "submitted_at": datetime.datetime.utcnow().isoformat() + "Z",
        "started_at": None,
        "completed_at": None,
        "progress": 0.0,
    }

    cancelled = _cancel_pending_cooldown()
    if cancelled:
        print("[Queue] New video request arrived during cooldown — cancelling pending llama.cpp reload.")

    should_start = not is_queue_running()
    with _queue_lock:
        get_gen_queue().append(item)
    touch_activity()
    await broadcast_queue()
    if should_start:
        set_queue_running(True)
        asyncio.create_task(queue_worker(send_push_fn=send_push))
    return {
        "queue_id": queue_id,
        "position": len(get_gen_queue()),
        "frames": frames,
        "duration_seconds": duration,
    }


async def rerun_video_item(queue_id: str) -> dict:
    """Re-queue a previous video item using its stored metadata + first frame."""
    from services.comfy.queue_state import get_queue_snapshot

    item = next((i for i in get_queue_snapshot() if i.get("id") == queue_id), None)
    if item is None:
        raise HTTPException(status_code=404, detail=f"Queue item {queue_id} not found.")
    if item.get("model") != MODEL_TELA_VIDEO:
        raise HTTPException(status_code=400, detail="Queue item is not a video job.")

    first_frame_path = item.get("first_frame_path")
    if first_frame_path and not video_service.resolve_upload(first_frame_path):
        raise HTTPException(
            status_code=409,
            detail="The original first-frame image is no longer available; submit a new video job instead.",
        )
    return await submit_video_to_queue(
        prompt=item.get("prompt", ""),
        resolution=item.get("resolution", VIDEO_RESOLUTIONS[0]),
        duration_seconds=item.get("duration_seconds", VIDEO_DEFAULT_DURATION),
        steps=item.get("steps", VIDEO_DEFAULT_STEPS),
        audio=item.get("audio", True),
        first_frame_path=first_frame_path,
        first_frame_filename=item.get("first_frame_filename"),
        negative_prompt=item.get("negative_prompt", ""),
        quality_mode=item.get("quality_mode", False),
        cfg=item.get("cfg"),
    )


async def get_video_status() -> dict:
    """Report tela serve reachability plus the UI's fixed video defaults."""
    base = {
        "resolutions": list(VIDEO_RESOLUTIONS),
        "fps": VIDEO_FPS,
        "default_duration_seconds": VIDEO_DEFAULT_DURATION,
        "max_duration_seconds": VIDEO_MAX_DURATION,
        "default_steps": VIDEO_DEFAULT_STEPS,
        "default_audio": True,
    }
    try:
        health = await tela_client.health()
    except Exception as e:
        return {
            **base,
            "reachable": False,
            "ready": False,
            "status": "unreachable",
            "error": str(e),
        }
    return {
        **base,
        "reachable": True,
        "ready": bool(health.get("ready", True)),
        "status": health.get("status") or ("ok" if health.get("ok") else "error"),
        "version": health.get("version"),
        "gpu": health.get("gpu"),
        "vram_free_mb": health.get("vram_free_mb"),
        "vram_total_mb": health.get("vram_total_mb"),
        "vram_loaded": health.get("vram_loaded"),
        "jobs_in_progress": health.get("jobs_in_progress"),
        "jobs_queued": health.get("jobs_queued"),
        "idle_unload_seconds": health.get("idle_unload_seconds"),
    }


async def get_video_capacity(allow_unload: bool = True) -> dict:
    from .capacity import get_video_capacity_report

    return await get_video_capacity_report(allow_unload=allow_unload)
