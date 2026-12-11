import os
import json
import asyncio
import datetime
import threading
import traceback
import httpx
import websocket as ws_client
from typing import Optional
import uuid

from fastapi import HTTPException, Request
from fastapi.responses import StreamingResponse

from models.requests import GenerateRequest
from utils.common import (
    WORKFLOW_PATH,
    KREA_WORKFLOW_PATH,
    BOOGU_WORKFLOW_PATH,
    COMFYUI_HOST,
    COMFY_CLIENT_ID,
    NODE_PROMPT_TEXT,
    NODE_RESOLUTION,
    NODE_KSAMPLER,
    NODE_KREA_PROMPT_TEXT,
    NODE_KREA_RESOLUTION,
    NODE_KREA_KSAMPLER,
    MODEL_ZIMAGE,
    MODEL_KREA,
    MODEL_BOOGU,
    MODEL_KREA_EDIT,
    IMAGE_GEN_OUTPUT,
    _deep_copy,
)
from .client import _COMFY_HTTP
from .queue_state import _queue_lock, get_gen_queue, is_queue_running, set_queue_running, get_queue_snapshot, broadcast_queue, _queue_sse_subscribers
from .worker import queue_worker, _cancel_pending_cooldown
from .lifecycle import touch_activity
# ───────────────────────────────────────────────
# Queue route endpoints (from main.py)
# ───────────────────────────────────────────────
def _make_sub_items(selected_workflows: list[str], req: GenerateRequest) -> list[dict]:
    """Build sub_items list from selected workflow identifiers."""
    sub_items = []
    for wf in selected_workflows:
        sub_items.append({
            "workflow": wf,
            "num_images": 1,
            "seed": req.seed,
        })
    return sub_items


def _queue_is_active() -> bool:
    """True when a generation is already running or waiting.

    A follow-up submission while the queue is active only appends work — it
    does not raise the peak memory footprint — so the capacity gate is skipped
    in that case. The queue worker re-checks capacity before it starts anyway.
    """
    if is_queue_running():
        return True
    return any(i.get("status") in ("queued", "running") for i in get_gen_queue())


async def _reject_if_no_capacity() -> None:
    """Refuse a submission up front when ComfyUI could not safely run it.

    Raises HTTP 503 with a human-readable reason so the UI and MCP callers can
    report *why* llm-mobile will not start ComfyUI, instead of queueing a job
    that would exhaust host RAM.
    """
    from .capacity import ensure_capacity, CapacityError

    try:
        await ensure_capacity()
    except CapacityError as e:
        raise HTTPException(status_code=503, detail=str(e))


async def submit_to_queue(req: GenerateRequest) -> dict:
    from services.push_svc import send_push

    model = getattr(req, "model", MODEL_ZIMAGE) or MODEL_ZIMAGE
    queue_id = "q" + uuid.uuid4().hex[:8]

    if not _queue_is_active():
        await _reject_if_no_capacity()

    # Build sub_items from selected_workflows if provided (checkbox mode)
    selected = req.selected_workflows or []
    if selected and len(selected) >= 2:
        sub_items = _make_sub_items(selected, req)
        item = {
            "id": queue_id,
            "prompt": req.prompt,
            "resolution": req.resolution,
            "num_images": len(selected),
            "seed": req.seed,
            "model": "both",
            "selected_workflows": selected,
            "force_generate": getattr(req, "force_generate", False) or False,
            "krea_multiplier": req.krea_multiplier,
            "enhancer_strength": req.enhancer_strength,
            "sub_items": sub_items,
            "current_sub_index": 0,
            "status": "queued",
            "image_ids": [],
            "submitted_at": datetime.datetime.utcnow().isoformat() + "Z",
            "started_at": None,
            "completed_at": None,
            "progress": 0.0,
            "image_num": 0,
            "total_images": len(selected),
            "seeds": [],
        }
    elif model == "both":
        # Legacy fallback: hardcoded krea2 + zimage
        sub_items = [
            {
                "workflow": MODEL_KREA,
                "num_images": 1,
                "seed": None,
            },
            {
                "workflow": MODEL_ZIMAGE,
                "num_images": 1,
                "seed": None,
            },
        ]
        item = {
            "id": queue_id,
            "prompt": req.prompt,
            "resolution": req.resolution,
            "num_images": 2,
            "seed": req.seed,
            "model": model,
            "selected_workflows": [MODEL_KREA, MODEL_ZIMAGE],
            "force_generate": getattr(req, "force_generate", False) or False,
            "krea_multiplier": req.krea_multiplier,
            "enhancer_strength": req.enhancer_strength,
            "sub_items": sub_items,
            "current_sub_index": 0,
            "status": "queued",
            "image_ids": [],
            "submitted_at": datetime.datetime.utcnow().isoformat() + "Z",
            "started_at": None,
            "completed_at": None,
            "progress": 0.0,
            "image_num": 0,
            "total_images": 2,
            "seeds": [],
        }
    else:
        item = {
            "id": queue_id,
            "prompt": req.prompt,
            "resolution": req.resolution,
            "num_images": max(1, min(req.num_images, 16)),
            "seed": req.seed,
            "model": model,
            "selected_workflows": [model],
            "force_generate": getattr(req, "force_generate", False) or False,
            "krea_multiplier": req.krea_multiplier if model in ("krea2", "krea2-turbo") else None,
            "enhancer_strength": req.enhancer_strength if model in ("krea2", "krea2-turbo") else None,
            "sub_items": [],
            "current_sub_index": 0,
            "status": "queued",
            "image_ids": [],
            "submitted_at": datetime.datetime.utcnow().isoformat() + "Z",
            "started_at": None,
            "completed_at": None,
            "progress": 0.0,
            "image_num": 0,
            "total_images": max(1, min(req.num_images, 16)),
            "seeds": [],
        }

    # Cancel any pending cooldown reload if new generation arrives mid-cooldown
    cancelled = _cancel_pending_cooldown()
    if cancelled:
        print("[Queue] New generation request arrived during cooldown — cancelling pending llama.cpp reload.")

    should_start = not is_queue_running()
    with _queue_lock:
        get_gen_queue().append(item)
    touch_activity()
    await broadcast_queue()
    if should_start:
        set_queue_running(True)
        asyncio.create_task(queue_worker(send_push_fn=send_push))
    return {"queue_id": queue_id, "position": len(get_gen_queue())}


async def submit_edit_to_queue(
    prompt: str,
    steps: int,
    image_a_filename: str,
    image_b_filename: str | None,
) -> dict:
    """Create a queue item for an image edit task."""
    from services.push_svc import send_push

    queue_id = "q" + uuid.uuid4().hex[:8]

    if not _queue_is_active():
        await _reject_if_no_capacity()

    item = {
        "id": queue_id,
        "prompt": prompt,
        "resolution": "1024x1024",
        "num_images": 1,
        "seed": None,
        "model": MODEL_KREA_EDIT,
        "selected_workflows": [MODEL_KREA_EDIT],
        "force_generate": False,
        "krea_multiplier": None,
        "enhancer_strength": None,
        "image_a_filename": image_a_filename,
        "image_b_filename": image_b_filename,
        "edit_steps": steps,
        "sub_items": [],
        "current_sub_index": 0,
        "status": "queued",
        "image_ids": [],
        "submitted_at": datetime.datetime.utcnow().isoformat() + "Z",
        "started_at": None,
        "completed_at": None,
        "progress": 0.0,
        "image_num": 0,
        "total_images": 1,
        "seeds": [],
    }

    cancelled = _cancel_pending_cooldown()
    if cancelled:
        print("[Queue] New generation request arrived during cooldown — cancelling pending llama.cpp reload.")

    should_start = not is_queue_running()
    with _queue_lock:
        get_gen_queue().append(item)
    touch_activity()
    await broadcast_queue()
    if should_start:
        set_queue_running(True)
        asyncio.create_task(queue_worker(send_push_fn=send_push))
    return {"queue_id": queue_id, "position": len(get_gen_queue())}


def get_queue() -> dict:
    return {"queue": get_queue_snapshot()}


async def get_comfy_capacity(allow_unload: bool = True) -> dict:
    """Public capacity report so callers can pre-flight before submitting."""
    from .capacity import get_capacity_report

    return await get_capacity_report(allow_unload=allow_unload)


async def cancel_queue_item(queue_id: str) -> dict:
    with _queue_lock:
        for item in get_gen_queue():
            if item["id"] == queue_id and item["status"] in (
                "queued",
                "running",
            ):
                if item["status"] == "running":
                    try:
                        _COMFY_HTTP.post("/interrupt")
                    except Exception as e:
                        print(f"[ComfyUI Interrupt] failed: {e}")
                item["status"] = "cancelled"
                break
    await broadcast_queue()
    return {"detail": f"Cancelled {queue_id}"}


async def clear_completed() -> dict:
    with _queue_lock:
        done = {"completed", "error", "cancelled"}
        removable = [i for i in get_gen_queue() if i["status"] in done]
        for r in removable:
            get_gen_queue().remove(r)
    await broadcast_queue()
    return {"detail": f"Cleared {len(removable)} finished items"}


async def stream_queue(request: Request):
    q = asyncio.Queue()
    _queue_sse_subscribers.append(q)

    async def _gen():
        try:
            yield f"event: queue\ndata: {json.dumps({'queue': get_queue_snapshot()})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    payload = await asyncio.wait_for(
                        q.get(), timeout=15
                    )
                    yield f"event: queue\ndata: {payload}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            try:
                _queue_sse_subscribers.remove(q)
            except ValueError:
                pass

    return StreamingResponse(_gen(), media_type="text/event-stream")
