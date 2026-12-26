import json
import httpx
from fastapi import Request
from fastapi.responses import StreamingResponse
from typing import Optional

from services.model_svc import _get_preset_id_for_model
from utils.common import get_strata_headers

async def _get_loaded_model() -> Optional[str]:
    try:
        async with httpx.AsyncClient() as c:
            data = (await c.get("http://llm-server:8080/models", timeout=3)).json()
            for m in data.get("data", []):
                s = m.get("status")
                if s == "loaded" or (isinstance(s, dict) and s.get("value") == "loaded"):
                    return m.get("id")
    except Exception:
        pass
    return None

async def proxy_chat(request: Request):
    from services.llm_lifecycle import touch_activity
    touch_activity("llama-server")
    body = await request.body()
    try:
        data = json.loads(body) if body else {}
    except Exception:
        data = {}
    if not str(data.get("model", "")).strip():
        data["model"] = await _get_loaded_model() or "default"
    else:
        data["model"] = await _get_preset_id_for_model(data["model"])
    if data.get("stream", True) and "stream_options" not in data:
        data["stream_options"] = {"include_usage": True}
    body = json.dumps(data).encode()

    async def _stream():
        async with httpx.AsyncClient(timeout=httpx.Timeout(None, connect=10.0)) as c:
            try:
                async with c.stream("POST", "http://llm-server:8080/v1/chat/completions",
                                    content=body, headers={"Content-Type": "application/json"}) as r:
                    async for chunk in r.aiter_bytes():
                        yield chunk
            except Exception as e:
                yield json.dumps({"error": {"message": str(e), "type": "proxy_error"}}).encode()

    return StreamingResponse(_stream(), media_type="text/event-stream")

# ── llama-server-mini ───────────────────────────────────────────────────────

async def _get_loaded_mini_model() -> Optional[str]:
    try:
        async with httpx.AsyncClient() as c:
            data = (await c.get("http://llm-server-mini:8080/models", timeout=3)).json()
            for m in data.get("data", []):
                s = m.get("status")
                if s == "loaded" or (isinstance(s, dict) and s.get("value") == "loaded"):
                    return m.get("id")
    except Exception:
        pass
    return None

async def proxy_chat_mini(request: Request):
    from services.llm_lifecycle import touch_activity
    touch_activity("llama-server-mini")
    body = await request.body()
    try:
        data = json.loads(body) if body else {}
    except Exception:
        data = {}
    if not str(data.get("model", "")).strip():
        data["model"] = await _get_loaded_mini_model() or "default"
    else:
        data["model"] = await _get_preset_id_for_model(data["model"])
    if data.get("stream", True) and "stream_options" not in data:
        data["stream_options"] = {"include_usage": True}
    body = json.dumps(data).encode()

    async def _stream():
        async with httpx.AsyncClient(timeout=httpx.Timeout(None, connect=10.0)) as c:
            try:
                async with c.stream("POST", "http://llm-server-mini:8080/v1/chat/completions",
                                    content=body, headers={"Content-Type": "application/json"}) as r:
                    async for chunk in r.aiter_bytes():
                        yield chunk
            except Exception as e:
                yield json.dumps({"error": {"message": str(e), "type": "proxy_error"}}).encode()

    return StreamingResponse(_stream(), media_type="text/event-stream")

# ── strata ──────────────────────────────────────────────────────────────────

async def _get_loaded_strata_model() -> Optional[str]:
    try:
        from utils.common import get_strata_url
        async with httpx.AsyncClient() as c:
            data = (await c.get(f"{get_strata_url()}/models", timeout=3, headers=get_strata_headers())).json()
            for m in data.get("data", []):
                s = m.get("status")
                if s == "loaded" or (isinstance(s, dict) and s.get("value") == "loaded"):
                    return m.get("id")
    except Exception:
        pass
    return None


async def _get_strata_default_model() -> Optional[str]:
    try:
        from utils.common import get_strata_url
        async with httpx.AsyncClient() as c:
            data = (await c.get(f"{get_strata_url()}/models", timeout=3, headers=get_strata_headers())).json()
            models = data.get("data", [])
            if models and "id" in models[0]:
                return models[0]["id"]
    except Exception:
        pass
    return None


async def proxy_chat_strata(request: Request):
    from services.llm_lifecycle import touch_activity
    from services.strata_guard import guard_strata_chat

    # A chat to an unloaded Strata engine would load ~20 GB + ~14 GB VRAM.
    await guard_strata_chat()
    touch_activity("strata")
    from utils.common import get_strata_url
    body = await request.body()
    try:
        data = json.loads(body) if body else {}
    except Exception:
        data = {}
    if not str(data.get("model", "")).strip():
        data["model"] = await _get_loaded_strata_model() or await _get_strata_default_model() or "default"
    # Qwen4-35B-A3B's thinking level: `low` unless the request names one (see utils.common).
    from utils.common import strata_effort_default
    data = strata_effort_default(data)
    if data.get("stream", True) and "stream_options" not in data:
        data["stream_options"] = {"include_usage": True}
    body = json.dumps(data).encode()

    async def _stream():
        async with httpx.AsyncClient(timeout=httpx.Timeout(None, connect=10.0)) as c:
            try:
                async with c.stream("POST", f"{get_strata_url()}/v1/chat/completions",
                                    content=body, headers=get_strata_headers({"Content-Type": "application/json"})) as r:
                    async for chunk in r.aiter_bytes():
                        yield chunk
            except Exception as e:
                yield json.dumps({"error": {"message": str(e), "type": "proxy_error"}}).encode()

    return StreamingResponse(_stream(), media_type="text/event-stream")

