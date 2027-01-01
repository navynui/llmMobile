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

from fastapi import Request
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
    MODEL_TELA_VIDEO,
    IMAGE_GEN_OUTPUT,
    _deep_copy,
)
from .workflow import _build_workflow, _build_edit_workflow
from .comfyio import _queue_comfy, _wait_comfy, _write_sidecar, _free_comfy_cache
from .queue_state import _queue_lock, get_gen_queue, set_queue_running, broadcast_queue
from .lifecycle import ensure_comfy_ready, touch_activity
# ───────────────────────────────────────────────
# Queue worker
# ───────────────────────────────────────────────
async def _run_subtask(
    item: dict,
    sub_item: dict,
    sub_index: int,
    total_subs: int,
    loop: asyncio.AbstractEventLoop,
):
    """Run one generation sub-task (single workflow) and update item state."""
    import random

    prompt = item["prompt"]
    resolution = item.get("resolution", "1920x1088")
    workflow = sub_item.get("workflow", "zimage")
    krea_multiplier = item.get("krea_multiplier") if workflow in ("krea2", "krea2-turbo") else None
    enhancer_strength = item.get("enhancer_strength") if workflow in ("krea2", "krea2-turbo") else None
    num_images = sub_item.get("num_images", 1)
    seed = sub_item.get("seed")
    image_ids: list = []
    seeds: list = []

    is_seeded = seed is not None and num_images == 1

    for img_index in range(num_images):
        with _queue_lock:
            if item["status"] == "cancelled":
                break
            item["image_num"] = img_index + 1
            item["total_images"] = num_images
            item["current_sub_index"] = sub_index
            item["progress"] = 0.0
        if not is_seeded:
            seed = random.randint(0, (2 ** 63) - 1)
        seeds.append(seed)
        with _queue_lock:
            item["seed"] = seed
            item["seeds"] = seeds
        await broadcast_queue()

        if workflow == MODEL_KREA_EDIT:
            wf = _build_edit_workflow(
                prompt=prompt,
                steps=item.get("edit_steps", 8),
                image_a_filename=item.get("image_a_filename", ""),
                image_b_filename=item.get("image_b_filename"),
                seed=seed,
                queue_id=item["id"],
                img_index=img_index,
            )
        else:
            wf = _build_workflow(
                prompt,
                resolution,
                seed,
                item["id"],
                img_index,
                workflow=workflow,
                krea_multiplier=krea_multiplier,
                enhancer_strength=enhancer_strength,
            )

        def on_progress(event_type, event_data):
            if event_type == "progress":
                val = event_data.get("value", 0)
                mx = event_data.get("max", 1)
                pct = round(val / mx, 4) if mx > 0 else 0
                with _queue_lock:
                    item["progress"] = pct
                asyncio.run_coroutine_threadsafe(
                    broadcast_queue(), loop
                )

        prompt_id, _ = _queue_comfy(wf)
        history = await asyncio.to_thread(
            _wait_comfy, prompt_id, on_progress
        )
        with _queue_lock:
            if item["status"] == "cancelled":
                break
            if not history or not history["images"]:
                raise RuntimeError(
                    "ComfyUI returned no images — check ComfyUI logs."
                )
        for img in history["images"]:
            fname = img["filename"]
            image_ids.append(fname)
            _write_sidecar(
                fname,
                prompt,
                resolution,
                seed,
                item["id"],
                model=workflow,
            )
    with _queue_lock:
        if item["status"] != "cancelled":
            item["image_ids"] = item.get("image_ids", []) + image_ids
    await broadcast_queue()
    return image_ids


from contextlib import asynccontextmanager

# ── Global cooldown task tracker ────────────────────────────────────────────
_cooldown_task: asyncio.Task | None = None


def _cancel_pending_cooldown() -> bool:
    """Cancel any pending reload cooldown task. Returns True if one was cancelled."""
    global _cooldown_task
    if _cooldown_task is not None and not _cooldown_task.done():
        _cooldown_task.cancel()
        # don't await the task here — submit_to_queue is sync and we detach
        # the task will handle CancelledError internally
        _cooldown_task = None
        return True
    _cooldown_task = None  # Clear if already done
    return False


async def check_llama_cpp_idle() -> bool:
    try:
        async with httpx.AsyncClient() as client:
            resp = await client.get("http://llm-server:8080/slots", timeout=3)
            if resp.status_code == 200:
                slots = resp.json()
                for slot in slots:
                    if slot.get("state") != 0:
                        return False
                return True
    except Exception as e:
        print(f"[VRAM Swap] Failed to check slots: {e}")
    return True


@asynccontextmanager
async def swap_vram_for_generation(force_generate: bool = False):
    from services.chat_svc import _get_loaded_model
    from services.model_svc import proxy_llm_unload, proxy_llm_load
    from models.requests import ModelActionRequest

    loaded_model = await _get_loaded_model()
    
    if loaded_model and not force_generate:
        idle = False
        for _ in range(30):
            if await check_llama_cpp_idle():
                idle = True
                break
            await asyncio.sleep(1)
            
        if not idle:
            raise RuntimeError("Cannot free VRAM — llama-server is busy processing a chat request.")
            
        print(f"[VRAM Swap] Unloading model: {loaded_model}")
        unload_success = False
        for attempt in range(2):
            try:
                await proxy_llm_unload(ModelActionRequest(model=loaded_model))
                unload_success = True
                break
            except Exception as e:
                print(f"[VRAM Swap] Unload attempt {attempt+1} failed: {e}")
                if attempt == 0:
                    await asyncio.sleep(3)
                    
        if not unload_success:
            raise RuntimeError("Cannot free VRAM — unload request to llama.cpp failed.")

    # Unload Strata if loaded (it shares the RTX 3060)
    try:
        from services.chat_svc import _get_loaded_strata_model
        from services.model_svc import proxy_llm_strata_unload
        loaded_strata = await _get_loaded_strata_model()
        if loaded_strata and not force_generate:
            print(f"[VRAM Swap] Unloading Strata model: {loaded_strata}")
            await proxy_llm_strata_unload(ModelActionRequest(model=loaded_strata))
    except Exception as e:
        print(f"[VRAM Swap] Strata unload check/action failed: {e}")

    try:
        yield
    finally:
        pass


async def _reload_llama_model(model: str):
    """Reload a llama.cpp model with retry logic."""
    from services.model_svc import proxy_llm_load
    from models.requests import ModelActionRequest

    print(f"[VRAM Swap] Reloading model: {model}")
    reload_success = False
    for attempt in range(2):
        try:
            await proxy_llm_load(ModelActionRequest(model=model))
            reload_success = True
            break
        except Exception as e:
            print(f"[VRAM Swap] Reload attempt {attempt+1} failed: {e}")
            if attempt == 0:
                await asyncio.sleep(3)
    if not reload_success:
        print(f"[VRAM Swap] CRITICAL: Failed to reload model: {model}")


async def _stop_comfy_for_video():
    """Free ComfyUI's models and stop its container so tela has the full GPU/RAM."""
    try:
        from services.docker_svc import is_comfyui_running
        from .lifecycle import stop_comfy

        if is_comfyui_running():
            await _free_comfy_cache()
            try:
                await stop_comfy()
            except Exception as e:
                print(f"[Video] Failed to stop ComfyUI container: {e}")
    except Exception as e:
        print(f"[Video] ComfyUI cleanup before video failed: {e}")


async def _run_video_item(item: dict, loop: asyncio.AbstractEventLoop):
    """Render one tela video queue item, updating progress and cancellation."""
    from services.video import service as video_service
    from services.video.capacity import (
        get_video_capacity_report,
        _wait_for_fresh_telemetry,
    )

    await _stop_comfy_for_video()

    # The LLM/Strata have just been unloaded and ComfyUI stopped by the worker
    # (or may already be idle). Wait for the MQTT telemetry snapshot to catch up
    # with the freed RAM/VRAM before the fail-closed capacity gate runs.
    await _wait_for_fresh_telemetry()
    last_report = None
    for attempt in range(15):
        report = await get_video_capacity_report(allow_unload=True)
        last_report = report
        if not report["blocked"]:
            break
        codes = {b.get("code") for b in report.get("blockers", [])}
        waitable = {"insufficient_ram", "insufficient_vram", "telemetry_stale", "telemetry_missing"}
        if codes and codes <= waitable and attempt < 14:
            await asyncio.sleep(2)
            continue
        raise RuntimeError(report.get("reason") or "Insufficient resources for video generation.")
    if last_report and last_report["blocked"]:
        raise RuntimeError(last_report.get("reason") or "Insufficient resources for video generation.")

    def on_progress(pct: float):
        with _queue_lock:
            if item.get("status") != "cancelled":
                item["progress"] = max(0.0, min(1.0, float(pct)))
        asyncio.run_coroutine_threadsafe(broadcast_queue(), loop)

    def is_cancelled() -> bool:
        with _queue_lock:
            return item.get("status") == "cancelled"

    result = await video_service.run_video_job(
        item, on_progress=on_progress, is_cancelled=is_cancelled
    )
    with _queue_lock:
        item["video_ids"] = [result["filename"]]
        item["output_filename"] = result["filename"]
    return result


async def _free_tela_if_no_next_video():
    """Release tela's VRAM unless another video job is waiting next.

    Keeps tela's weights warm between back-to-back video jobs, but frees the
    RTX 3060 before the queue ends/restores the LLM or an image job needs
    ComfyUI again.
    """
    with _queue_lock:
        next_item = next(
            (qi for qi in get_gen_queue() if qi.get("status") == "queued"), None
        )
    if next_item and next_item.get("model") == MODEL_TELA_VIDEO:
        return
    try:
        from services.video.client import free_vram

        await free_vram()
    except Exception as e:
        print(f"[Video] tela /free failed: {e}")


async def _post_queue_cleanup(loaded_model: str):
    """Keep ComfyUI warm during the cooldown, then free VRAM and restore the LLM.

    Freeing immediately after generation forced a cold model reload for any
    follow-up prompt. Waiting first means back-to-back prompts reuse the loaded
    weights; if a new generation arrives, this task is cancelled mid-sleep and
    the models stay resident.
    """
    from utils.common import COMFY_IDLE_COOLDOWN_SECONDS

    if COMFY_IDLE_COOLDOWN_SECONDS > 0:
        print(
            f"[VRAM Swap] Keeping ComfyUI warm for "
            f"{COMFY_IDLE_COOLDOWN_SECONDS}s before restoring the LLM..."
        )
        try:
            await asyncio.sleep(COMFY_IDLE_COOLDOWN_SECONDS)
        except asyncio.CancelledError:
            print("[VRAM Swap] Cooldown cancelled — keeping ComfyUI models warm.")
            raise

    freed = await _free_comfy_cache()
    if freed:
        print("[VRAM Swap] ComfyUI VRAM freed after cooldown.")
    else:
        print("[VRAM Swap] Warning: Failed to free ComfyUI VRAM.")

    await _reload_llama_model(loaded_model)


async def queue_worker(send_push_fn=None):
    """Main async queue worker. Processes generation items one by one.

    Args:
        send_push_fn: Optional callable(title, body) for push notifications.
    """
    global _cooldown_task

    first_item = None
    with _queue_lock:
        for qi in get_gen_queue():
            if qi["status"] == "queued":
                first_item = qi
                break
    if first_item is None:
        set_queue_running(False)
        return

    force_gen = first_item.get("force_generate", False) if first_item else False

    # Determine which model was loaded before we start, so we can restore it later
    from services.chat_svc import _get_loaded_model
    loaded_model = await _get_loaded_model()

    # Unload llama.cpp model before generation (if applicable)
    try:
        async with swap_vram_for_generation(force_generate=force_gen):
            # Generation loop inside the context manager (model is unloaded here)
            while True:
                item = None
                with _queue_lock:
                    for qi in get_gen_queue():
                        if qi["status"] == "queued":
                            item = qi
                            break
                if item is None:
                    set_queue_running(False)
                    break  # Exit loop, not the function — cleanup happens below

                loop = asyncio.get_running_loop()
                with _queue_lock:
                    item["status"] = "running"
                    item["started_at"] = datetime.datetime.utcnow().isoformat() + "Z"
                await broadcast_queue()

                model = item.get("model", MODEL_ZIMAGE)
                is_video_item = model == MODEL_TELA_VIDEO
                try:
                    if is_video_item:
                        await _run_video_item(item, loop)
                    else:
                        # Ensure ComfyUI is up and HTTP-ready before an image
                        # job (video-only queues must not auto-start it).
                        try:
                            await ensure_comfy_ready()
                        except Exception as e:
                            raise RuntimeError(f"ComfyUI unavailable: {e}")
                        if model == "both":
                            sub_items = item.get("sub_items", [])
                            for idx, sub in enumerate(sub_items):
                                with _queue_lock:
                                    item["status"] = "running"
                                await _run_subtask(item, sub, idx, len(sub_items), loop)
                                if idx < len(sub_items) - 1:
                                    await _free_comfy_cache()
                                    with _queue_lock:
                                        item["current_sub_index"] = idx + 1
                                        item["progress"] = 0.0
                                    await broadcast_queue()
                                    await asyncio.sleep(15)
                        else:
                            sub_item = {
                                "workflow": model,
                                "num_images": item.get("num_images", 1),
                                "seed": item.get("seed"),
                            }
                            await _run_subtask(item, sub_item, 0, 1, loop)

                    with _queue_lock:
                        if item["status"] != "cancelled":
                            item["status"] = "completed"
                            item["progress"] = 1.0
                            item["completed_at"] = (
                                datetime.datetime.utcnow().isoformat() + "Z"
                            )
                    if send_push_fn:
                        if is_video_item:
                            vid = (item.get("video_ids") or ["video"])[0]
                            send_push_fn(
                                "Video Generation Complete",
                                f"Rendered {vid} for: {item['prompt'][:40]}...",
                            )
                        else:
                            send_push_fn(
                                "Image Generation Complete",
                                f"Generated {len(item.get('image_ids', []))} images for: {item['prompt'][:40]}...",
                            )
                except Exception as e:
                    is_cancelled = False
                    with _queue_lock:
                        if item["status"] == "cancelled":
                            is_cancelled = True
                    if not is_cancelled:
                        traceback.print_exc()
                        error_msg = str(e).split("\n")[0]
                        with _queue_lock:
                            item["status"] = "error"
                            item["error"] = error_msg
                        if send_push_fn:
                            title = "Video Generation Failed" if is_video_item else "Image Generation Failed"
                            send_push_fn(
                                title,
                                f"Error: {error_msg} for: {item['prompt'][:40]}...",
                            )
                if is_video_item:
                    await _free_tela_if_no_next_video()
                await broadcast_queue()
                touch_activity()

    except Exception as e:
        print(f"[Queue Worker] Swapping or generation failed: {e}")
        with _queue_lock:
            for qi in get_gen_queue():
                if qi["status"] == "queued":
                    qi["status"] = "error"
                    qi["error"] = f"VRAM Swap failed: {str(e)}"
        await broadcast_queue()
        # If we unloaded a model but generation failed, reload it immediately
        if loaded_model and not force_gen:
            print(f"[Queue Worker] Reloading model after failure: {loaded_model}")
            await _reload_llama_model(loaded_model)
        set_queue_running(False)
        return

    # After the generation loop finishes: keep ComfyUI warm, then restore the LLM
    if loaded_model and not force_gen:
        print(f"[Queue Worker] Generation done. Starting cooldown cleanup for {loaded_model}")
        set_queue_running(False)
        _cooldown_task = asyncio.create_task(_post_queue_cleanup(loaded_model))
    else:
        set_queue_running(False)


