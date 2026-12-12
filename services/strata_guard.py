"""Refuse to load Strata model weights while ComfyUI is up or generating.

Why this exists
---------------
This is the mirror image of ``services/comfy/capacity.py``. That gate refuses to
start ComfyUI while Strata is loaded; this one refuses to load Strata while
ComfyUI owns the host.

Strata mlocks a ~20 GB PLE table in RAM and holds ~14 GB of the Tesla P100.
ComfyUI's heavy workflows need ~22 GB RAM and ~12 GB VRAM, and it keeps its
model set resident for the 10-minute idle window. Loading both at once is what
livelocked this 32 GB host in zram reclaim on 2026-12-11.

A chat request to Strata calls ``ensure_loaded()`` when the engine is unloaded
(``serve/server.py``), so forwarding a chat is a load path too. The guard
therefore covers: explicit ``/v1/load`` proxying, container start/restart, and
chat (including the tool loop) when no model is currently loaded.

Tunable
-------
``STRATA_BLOCK_DURING_GENERATION``  set ``0``/``false`` to disable (default ``1``)
"""

from __future__ import annotations

import os

from fastapi import HTTPException

_TRUTHY = ("1", "true", "yes", "on")


def enabled() -> bool:
    raw = os.environ.get("STRATA_BLOCK_DURING_GENERATION", "1")
    return str(raw).strip().lower() in _TRUTHY


def comfy_generation_active() -> bool:
    """True when a ComfyUI job is running or waiting in the queue."""
    from services.comfy.queue_state import is_generation_active

    return is_generation_active()


def comfy_container_running() -> bool:
    """True when the ComfyUI container is up (it keeps models cached while idle)."""
    try:
        from services.docker_svc import is_comfyui_running

        return bool(is_comfyui_running())
    except Exception:
        # A broken Docker lookup must not take chat down; the generation
        # check above still covers an in-flight job.
        return False


def _queue_counts() -> tuple[int, int]:
    running = queued = 0
    try:
        from services.comfy.queue_state import get_gen_queue

        for item in get_gen_queue():
            status = item.get("status")
            if status == "running":
                running += 1
            elif status == "queued":
                queued += 1
    except Exception:
        pass
    return running, queued


def _detail(action: str) -> str:
    if comfy_generation_active():
        running, queued = _queue_counts()
        progress = f" ({running} running, {queued} queued)" if running or queued else ""
        return (
            f"Cannot {action} Strata: ComfyUI is generating{progress}. "
            "Strata needs ~20 GB of RAM and ~14 GB of the Tesla P100, which "
            "would collide with the running image job. Wait for the queue to "
            "finish, then retry."
        )
    return (
        f"Cannot {action} Strata: the ComfyUI container is still running and "
        "holding the GPU/RAM it cached. Stop ComfyUI (Generator → Stop) or "
        "wait for the 10-minute idle auto-stop, then retry."
    )


def guard_strata_load(action: str = "load") -> None:
    """Raise HTTP 409 when Strata must not load weights right now.

    Use on explicit load paths (``/v1/load``, container start/restart).
    """
    if not enabled():
        return
    if comfy_generation_active() or comfy_container_running():
        raise HTTPException(status_code=409, detail=_detail(action))


async def guard_strata_chat() -> None:
    """Raise HTTP 409 when a chat turn would have to load Strata weights.

    A chat to an already-loaded engine adds no memory footprint, so it stays
    allowed. When the engine is unloaded (or the container is stopped), the
    request would load ~20 GB + ~14 GB VRAM and is refused instead.
    """
    if not enabled():
        return
    if not (comfy_generation_active() or comfy_container_running()):
        return

    from services.chat_svc import _get_loaded_strata_model

    if await _get_loaded_strata_model():
        return

    raise HTTPException(status_code=409, detail=_detail("chat with"))
