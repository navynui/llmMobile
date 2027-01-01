"""Mutual exclusion between the two inference engines on the single RTX 3060.

Why this exists
---------------
``llm-server`` (llama.cpp, port 8080, ~/llmaCPP) and ``strata`` (port 8090,
~/dev/strata) share one RTX 3060 12 GB and one 32 GB RAM host. Each engine
lazy-loads its weights on the first request that needs them, and either one
resident is enough to OOM / livelock the host when the other loads on top
(2026-12-11 incident). ``strata_guard.py`` already refuses to load Strata
while *ComfyUI* owns the host; this module adds the missing pair:

  * Strata has a model resident  -> refuse any llama-server load
    (container start/restart, ``/api/llm/models/load``, chat that would
    trigger a lazy load, benchmark start).
  * llama-server has a model resident -> refuse any Strata load
    (wired through ``strata_guard.guard_strata_load`` /
    ``guard_strata_chat``, which call :func:`llama_model_loaded_sync` /
    :func:`llama_model_loaded`).

A merely *running* container with no model resident is fine — both engines
are designed to idle unloaded (``STRATA_LAZY=1`` / llama.cpp lazy models), so
the conflict is defined as *weights resident*, not container uptime.

Direct API access that bypasses llm-mobile is covered on the Strata side by
``~/dev/strata/gsq/preload-check.sh`` (its strict ``before_load`` hook also
queries llama-server's ``/models`` and refuses while a model is resident,
backstopped by the RAM/VRAM free-space gates). The llama.cpp binary has no
load hook, so its side of the pair is enforced here, at every llm-mobile
load path.

Tunable
-------
``ENGINE_EXCLUSION_ENFORCE``  set ``0``/``false`` to disable (default ``1``)
``LLAMA_SERVER_URL``          base URL of the llama-server router
                              (default ``http://llm-server:8080``)
"""

from __future__ import annotations

import json
import os
import urllib.request

from fastapi import HTTPException

_TRUTHY = ("1", "true", "yes", "on")

DEFAULT_LLAMA_SERVER_URL = "http://llm-server:8080"


def llama_server_url() -> str:
    return os.environ.get("LLAMA_SERVER_URL", DEFAULT_LLAMA_SERVER_URL).rstrip("/")


def exclusion_enabled() -> bool:
    raw = os.environ.get("ENGINE_EXCLUSION_ENFORCE", "1")
    return str(raw).strip().lower() in _TRUTHY


# ── loaded-model probes ────────────────────────────────────────────────────

def _parse_loaded(data) -> str | None:
    """Return the id of the first model whose status is 'loaded', else None.

    Both routers report ``status`` either as a bare string or as
    ``{"value": "loaded", ...}`` (see the live /models payloads).
    """
    if not isinstance(data, dict):
        return None
    for m in data.get("data", []) or []:
        if not isinstance(m, dict):
            continue
        s = m.get("status")
        if s == "loaded" or (isinstance(s, dict) and s.get("value") == "loaded"):
            return m.get("id")
    return None


def llama_model_loaded_sync(timeout: float = 2.0) -> str | None:
    """Sync probe of llama-server ``/models``; None when down/unreachable.

    Fail-open on errors: an unreachable llama-server holds no weights, and
    Strata's own preload-check (RAM/VRAM gates) is the backstop anyway.
    """
    url = f"{llama_server_url()}/models"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return _parse_loaded(json.loads(resp.read().decode("utf-8", "replace")))
    except Exception:
        return None


def strata_model_loaded_sync(timeout: float = 2.0) -> str | None:
    """Sync probe of Strata ``/models``; None when down/unreachable."""
    from utils.common import get_strata_headers, get_strata_url

    url = f"{get_strata_url().rstrip('/')}/models"
    try:
        req = urllib.request.Request(url, headers=get_strata_headers() or {})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return _parse_loaded(json.loads(resp.read().decode("utf-8", "replace")))
    except Exception:
        return None


async def llama_model_loaded(timeout: float = 3.0) -> str | None:
    """Async probe of llama-server ``/models``."""
    import httpx

    try:
        async with httpx.AsyncClient() as c:
            r = await c.get(f"{llama_server_url()}/models", timeout=timeout)
            return _parse_loaded(r.json())
    except Exception:
        return None


async def strata_model_loaded(timeout: float = 3.0) -> str | None:
    """Async probe of Strata ``/models``."""
    import httpx

    from utils.common import get_strata_headers, get_strata_url

    try:
        async with httpx.AsyncClient() as c:
            r = await c.get(
                f"{get_strata_url().rstrip('/')}/models",
                timeout=timeout,
                headers=get_strata_headers(),
            )
            return _parse_loaded(r.json())
    except Exception:
        return None


# ── guards ─────────────────────────────────────────────────────────────────

def _strata_blocks_msg(strata_model: str, action: str) -> str:
    return (
        f"Cannot {action} on llama-server: Strata has '{strata_model}' resident. "
        "The two engines share the RTX 3060 12 GB and 32 GB of RAM; loading "
        "both would OOM the host. Unload the Strata model first "
        "(POST /api/llm-strata/models/unload or wait for its 15-minute idle "
        "unload), then retry."
    )


def _llama_blocks_msg(llama_model: str, action: str) -> str:
    return (
        f"Cannot {action} on Strata: llama-server has '{llama_model}' resident. "
        "The two engines share the RTX 3060 12 GB and 32 GB of RAM; loading "
        "both would OOM the host. Unload the llama-server model first "
        "(POST /api/llm/models/unload or wait for its idle unload), then retry."
    )


def _video_blocks_msg(action: str) -> str:
    return (
        f"Cannot {action} on llama-server: a tela video generation job is queued "
        "or running and needs the RTX 3060 (~11 GB VRAM) plus the host RAM. "
        "Wait for the video queue to finish, then retry."
    )


def video_generation_active() -> bool:
    """True while a tela video job is queued or running."""
    try:
        from services.comfy.queue_state import is_video_active

        return bool(is_video_active())
    except Exception:
        return False


def guard_llama_load(action: str = "load") -> None:
    """Raise HTTP 409 when a llama-server model must not load right now.

    Use on explicit load paths: container start/restart, ``/models/load``.
    """
    if not exclusion_enabled():
        return
    if video_generation_active():
        raise HTTPException(status_code=409, detail=_video_blocks_msg(action))
    strata_model = strata_model_loaded_sync()
    if strata_model:
        raise HTTPException(status_code=409, detail=_strata_blocks_msg(strata_model, action))


async def guard_llama_chat() -> None:
    """Raise HTTP 409 when a chat to llama-server would have to load weights.

    A chat to an already-loaded llama model adds no footprint, so it stays
    allowed. When llama-server is unloaded and Strata holds a model, the
    request would load the second engine and is refused instead. While a tela
    video job is queued/running, an unloaded llama-server must not lazy-load
    its weights onto the shared GPU.
    """
    if not exclusion_enabled():
        return
    if await llama_model_loaded():
        return  # already resident; no new allocation
    if video_generation_active():
        raise HTTPException(status_code=409, detail=_video_blocks_msg("chat with"))
    strata_model = await strata_model_loaded()
    if strata_model:
        raise HTTPException(status_code=409, detail=_strata_blocks_msg(strata_model, "chat with"))


async def guard_other_engine_for_benchmark(server: str) -> None:
    """Refuse a benchmark start while the *other* engine holds weights.

    ``server`` is "strata" or anything else (primary/llama-server). Unlike
    the chat guards this fails even when the benchmarked engine is itself
    idle — a benchmark immediately allocates, so there is no "already
    resident" exemption for the peer.
    """
    if not exclusion_enabled():
        return
    if video_generation_active():
        raise HTTPException(
            status_code=409,
            detail=(
                "Cannot start a benchmark: a tela video generation job is queued "
                "or running and needs the full RTX 3060. Wait for the video queue "
                "to finish, then retry."
            ),
        )
    if server == "strata":
        other = await llama_model_loaded()
        if other:
            raise HTTPException(
                status_code=409,
                detail=_llama_blocks_msg(other, "benchmark"),
            )
    else:
        other = await strata_model_loaded()
        if other:
            raise HTTPException(
                status_code=409,
                detail=_strata_blocks_msg(other, "benchmark"),
            )