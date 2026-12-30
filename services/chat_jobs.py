"""Decoupled background chat job runner with cursor-based SSE replay and Web Push.

Mirrors the comfy/queue_state.py + sse_svc.py pattern so mobile app switches,
screen locks, and dropped sockets never abort a running RAG/LLM turn:
- `POST /api/chat/runs` starts an asyncio.Task running the exact existing
  `chat_with_tools` or `proxy_chat*` path.
- Every SSE event gets a monotonic `seq` id and updates the job snapshot.
- `GET /api/chat/runs/{run_id}/stream?since=N` replays missed events (or a
  compact snapshot if already finished / ring-truncated) and streams live tail.
- `POST /api/chat/runs/{run_id}/cancel` cancels the running task explicitly.
- When a job finishes/errors with zero active stream subscribers, a Web Push
  notification routing to `/#/chat` is sent via `services.push_svc.send_push`.
"""

import asyncio
import json
import re
import time
import traceback
import uuid
from dataclasses import dataclass, field

from fastapi import HTTPException
from fastapi.responses import StreamingResponse

from services.context_svc import resolve_server_url
from utils.common import is_strata_url

_MAX_JOBS = 10
_JOB_TTL_S = 3600.0
_MAX_EVENTS = 600
_HEARTBEAT_S = 10.0
_TOUCH_INTERVAL_S = 20.0

_JOBS: dict[str, "ChatJob"] = {}
_THINK_RE = re.compile(r"<think>[\s\S]*?</think>", re.I)
_FENCE_RE = re.compile(r"```(?:ui|json)?[\s\S]*?```", re.I)


class _SyntheticRequest:
    """Minimal Request shim matching what `chat_with_tools` / `proxy_chat*` call."""

    def __init__(self, body_bytes: bytes):
        self._body = body_bytes

    async def body(self) -> bytes:
        return self._body


@dataclass
class ChatJob:
    run_id: str
    server: str
    server_url: str
    prompt: str
    assistant_message_id: str = ""
    status: str = "running"  # running | done | error | cancelled
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    seq: int = 0
    events: list[dict] = field(default_factory=list)
    subscribers: set = field(default_factory=set)
    task: asyncio.Task | None = None
    # Accumulated snapshot for instant catch-up
    content: str = ""
    reasoning: str = ""
    is_thinking: bool = False
    tool_calls: list[dict] = field(default_factory=list)
    tool_history: list[dict] = field(default_factory=list)
    cached: bool = False
    cache_age_s: int | None = None
    timings: dict | None = None
    error: str | None = None

    def snapshot(self) -> dict:
        return {
            "type": "snapshot",
            "run_id": self.run_id,
            "server": self.server,
            "prompt": self.prompt,
            "assistant_message_id": self.assistant_message_id,
            "status": self.status,
            "seq": self.seq,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "content": self.content,
            "reasoning": self.reasoning,
            "is_thinking": self.is_thinking,
            "tool_calls": list(self.tool_calls),
            "tool_history": list(self.tool_history),
            "cached": self.cached,
            "cache_age_s": self.cache_age_s,
            "timings": self.timings,
            "error": self.error,
        }

    def emit(self, payload: dict) -> None:
        self.seq += 1
        self.updated_at = time.time()
        ev = {"seq": self.seq, "payload": payload}
        self.events.append(ev)
        if len(self.events) > _MAX_EVENTS:
            # Drop oldest delta-heavy events, keeping bounded memory.
            del self.events[: len(self.events) - _MAX_EVENTS]
        for q in list(self.subscribers):
            try:
                q.put_nowait(ev)
            except asyncio.QueueFull:
                pass


def _summarize_for_push(job: ChatJob) -> tuple[str, str]:
    if job.status == "error":
        return "⚠️ Chat run failed", (job.error or "Unknown error")[:120]
    cleaned = _THINK_RE.sub("", job.content or "")
    has_ui = "```ui" in cleaned.lower()
    cleaned = _FENCE_RE.sub("", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        body = "Visual answer ready." if has_ui else "Your reply is ready."
    else:
        body = cleaned[:117] + ("…" if len(cleaned) > 120 else "")
    return "💬 Chat reply ready", body


def _prune_old_jobs() -> None:
    now = time.time()
    finished = [
        j for j in _JOBS.values()
        if j.status != "running" and not j.subscribers
    ]
    for j in finished:
        if (now - j.updated_at) > _JOB_TTL_S:
            _JOBS.pop(j.run_id, None)
    # Keep only most recent _MAX_JOBS finished jobs
    remaining = sorted(
        (j for j in _JOBS.values() if j.status != "running" and not j.subscribers),
        key=lambda j: j.updated_at,
        reverse=True,
    )
    for j in remaining[_MAX_JOBS:]:
        _JOBS.pop(j.run_id, None)


def _merge_job_timings(job: ChatJob, incoming: dict, preserve_existing: bool = False) -> None:
    merged = dict(job.timings or {})
    for k, v in incoming.items():
        if preserve_existing and k in merged:
            continue
        merged[k] = v
    job.timings = merged


def _apply_sse_event(job: ChatJob, obj: dict) -> None:
    """Update job snapshot state from one parsed SSE JSON payload."""
    etype = obj.get("type")
    if etype == "tool_call":
        tc = obj.get("tool_call") or {}
        job.tool_calls.append({
            "id": tc.get("id", ""),
            "name": (tc.get("function") or {}).get("name") or "unknown",
            "arguments": (tc.get("function") or {}).get("arguments") or "{}",
            "status": "running",
        })
        return
    if etype == "tool_result_done":
        job.tool_calls = [{**tc, "status": "done"} for tc in job.tool_calls]
        return
    if etype == "tool_history":
        msgs = obj.get("messages")
        if isinstance(msgs, list) and msgs:
            job.tool_history.extend(msgs)
        return
    if etype == "replace_content":
        job.content = ""
        return
    if obj.get("cached"):
        job.cached = True
        job.cache_age_s = obj.get("age_s")
        return
    if etype == "timings" and isinstance(obj.get("timings"), dict):
        _merge_job_timings(job, obj["timings"])
        return
    if isinstance(obj.get("error"), dict):
        job.error = obj["error"].get("message") or str(obj["error"])
        return

    choice0 = (obj.get("choices") or [{}])[0] if isinstance(obj.get("choices"), list) else {}
    delta = choice0.get("delta") if isinstance(choice0, dict) else {}
    reasoning = (delta or {}).get("reasoning_content") or ""
    content = (delta or {}).get("content") or (choice0 or {}).get("text") or obj.get("content") or ""
    if reasoning:
        job.reasoning += reasoning
        job.is_thinking = True
    elif content:
        job.content += content
        job.is_thinking = False
    if isinstance(obj.get("timings"), dict):
        _merge_job_timings(job, obj["timings"])
    if isinstance(obj.get("usage"), dict) and not obj.get("timings"):
        # llama.cpp sends timings then a separate usage-only chunk; keep both
        # so snapshots/replays retain decode speed AND token counts.
        _merge_job_timings(job, obj["usage"], preserve_existing=True)


def _extract_last_prompt(messages: list) -> str:
    for m in reversed(messages or []):
        if isinstance(m, dict) and m.get("role") == "user":
            c = m.get("content")
            if isinstance(c, str):
                return c.strip()
            if isinstance(c, list):
                return " ".join(
                    p.get("text", "") for p in c if isinstance(p, dict) and p.get("type") == "text"
                ).strip()
    return ""


async def _default_response_factory(server_key: str, server_url: str, body: dict) -> StreamingResponse:
    req = _SyntheticRequest(json.dumps(body).encode())
    if "tools" in body:
        from services.tools import chat_with_tools
        return await chat_with_tools(req, server_url)
    from services.chat_svc import proxy_chat, proxy_chat_strata
    if server_key == "strata":
        return await proxy_chat_strata(req)
    return await proxy_chat(req)


async def _run_job_task(job: ChatJob, body: dict, response_factory) -> None:
    from services.llm_lifecycle import touch_activity, _server_key_from_url

    lifecycle_key = _server_key_from_url(job.server_url)
    last_touch = time.monotonic()
    line_buf = ""

    try:
        resp = await response_factory(job.server, job.server_url, body)
        async for chunk in resp.body_iterator:
            now = time.monotonic()
            if (now - last_touch) >= _TOUCH_INTERVAL_S:
                touch_activity(lifecycle_key)
                last_touch = now

            text = chunk.decode("utf-8", errors="replace") if isinstance(chunk, (bytes, bytearray)) else str(chunk)
            line_buf += text
            lines = line_buf.split("\n")
            line_buf = lines.pop()

            for raw_line in lines:
                line = raw_line.strip()
                if not line or line.startswith(":"):
                    continue
                if not line.startswith("data: "):
                    # Non-SSE error JSON emitted directly by proxy catch blocks
                    if line.startswith("{"):
                        try:
                            err_obj = json.loads(line)
                            _apply_sse_event(job, err_obj)
                            job.emit(err_obj)
                        except json.JSONDecodeError:
                            pass
                    continue
                data_str = line[6:].strip()
                if data_str == "[DONE]":
                    continue
                try:
                    obj = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                _apply_sse_event(job, obj)
                job.emit(obj)

        # Flush any trailing JSON line (e.g. raw error without trailing newline)
        if line_buf.strip().startswith("{"):
            try:
                obj = json.loads(line_buf.strip())
                _apply_sse_event(job, obj)
                job.emit(obj)
            except json.JSONDecodeError:
                pass

        job.is_thinking = False
        job.status = "error" if (job.error and not job.content) else "done"
        job.emit({"type": "run_done", "status": job.status, "error": job.error})

        # Send Web Push only when nobody is actively listening to this run
        if not job.subscribers:
            await _notify_job_finished(job)
    except asyncio.CancelledError:
        job.is_thinking = False
        job.status = "cancelled"
        job.emit({"type": "run_done", "status": "cancelled", "error": None})
        raise
    except HTTPException as he:
        job.is_thinking = False
        job.status = "error"
        job.error = str(he.detail)
        job.emit({"type": "run_done", "status": "error", "error": job.error})
        if not job.subscribers:
            await _notify_job_finished(job)
    except Exception as e:
        traceback.print_exc()
        job.is_thinking = False
        job.status = "error"
        job.error = str(e)
        job.emit({"type": "run_done", "status": "error", "error": job.error})
        if not job.subscribers:
            await _notify_job_finished(job)
    finally:
        touch_activity(lifecycle_key)
        _prune_old_jobs()


async def _notify_job_finished(job: ChatJob) -> None:
    try:
        from services.push_svc import send_push
        title, body = _summarize_for_push(job)
        await asyncio.to_thread(send_push, title, body, url="/#/chat", tag="chat-reply")
    except Exception:
        traceback.print_exc()


async def start_chat_run(payload: dict, response_factory=None) -> dict:
    """Create and launch a decoupled background chat job."""
    body = dict(payload or {})
    raw_server = body.pop("server", "primary")
    assistant_message_id = str(body.pop("assistant_message_id", "") or "")
    server_key, server_url = resolve_server_url(raw_server)

    # Guard the engine synchronously so HTTP 409 returns directly on POST /api/chat/runs
    if response_factory is None:
        if is_strata_url(server_url):
            from services.strata_guard import guard_strata_chat
            await guard_strata_chat()
        else:
            # Engine-pair guard: refuse a job that would lazy-load llama-server
            # while Strata holds the shared RTX 3060 (services/engine_guard.py).
            from services.engine_guard import guard_llama_chat
            await guard_llama_chat()

    prompt = _extract_last_prompt(body.get("messages") or [])
    run_id = uuid.uuid4().hex[:16]
    job = ChatJob(
        run_id=run_id,
        server=server_key,
        server_url=server_url,
        prompt=prompt,
        assistant_message_id=assistant_message_id,
    )
    _JOBS[run_id] = job
    factory = response_factory or _default_response_factory
    job.task = asyncio.create_task(_run_job_task(job, body, factory))
    _prune_old_jobs()
    return {
        "run_id": run_id,
        "server": server_key,
        "status": job.status,
        "assistant_message_id": assistant_message_id,
    }


def get_chat_run(run_id: str) -> dict:
    job = _JOBS.get(run_id)
    if not job:
        raise HTTPException(status_code=404, detail="Chat run not found or expired.")
    return job.snapshot()


def get_active_chat_run() -> dict:
    """Return the currently running job (or most recent finished job from last 2 min)."""
    running = sorted(
        (j for j in _JOBS.values() if j.status == "running"),
        key=lambda j: j.created_at,
        reverse=True,
    )
    if running:
        return {"run": running[0].snapshot()}
    cutoff = time.time() - 120.0
    recent = sorted(
        (j for j in _JOBS.values() if j.updated_at >= cutoff),
        key=lambda j: j.updated_at,
        reverse=True,
    )
    return {"run": recent[0].snapshot() if recent else None}


async def cancel_chat_run(run_id: str) -> dict:
    job = _JOBS.get(run_id)
    if not job:
        raise HTTPException(status_code=404, detail="Chat run not found or expired.")
    if job.status == "running" and job.task and not job.task.done():
        job.task.cancel()
        try:
            await asyncio.wait_for(asyncio.shield(job.task), timeout=2.0)
        except (asyncio.CancelledError, asyncio.TimeoutError):
            pass
    elif job.status == "running":
        job.status = "cancelled"
        job.emit({"type": "run_done", "status": "cancelled", "error": None})
    return {"run_id": run_id, "status": job.status}


def _format_sse(seq: int, payload: dict) -> bytes:
    return f"id: {seq}\ndata: {json.dumps(payload)}\n\n".encode()


async def stream_chat_run(run_id: str, since: int = 0) -> StreamingResponse:
    """Stream events for a chat job starting after `since`, with instant snapshot catch-up."""
    job = _JOBS.get(run_id)
    if not job:
        raise HTTPException(status_code=404, detail="Chat run not found or expired.")

    async def _gen():
        # Already finished and client is requesting from start (or behind ring): emit compact snapshot
        if job.status != "running" and (since == 0 or (job.events and since < job.events[0]["seq"] - 1)):
            yield _format_sse(job.seq, job.snapshot())
            yield _format_sse(job.seq, {"type": "run_done", "status": job.status, "error": job.error})
            yield b"data: [DONE]\n\n"
            return

        queue: asyncio.Queue = asyncio.Queue(maxsize=1000)
        job.subscribers.add(queue)
        try:
            last_sent = since
            # Ring buffer dropped earlier events → sync via snapshot first
            if since > 0 and job.events and since < job.events[0]["seq"] - 1:
                snap = job.snapshot()
                yield _format_sse(snap["seq"], snap)
                last_sent = snap["seq"]
            else:
                for ev in list(job.events):
                    if ev["seq"] > last_sent:
                        yield _format_sse(ev["seq"], ev["payload"])
                        last_sent = ev["seq"]

            if job.status != "running":
                yield b"data: [DONE]\n\n"
                return

            while True:
                try:
                    ev = await asyncio.wait_for(queue.get(), timeout=_HEARTBEAT_S)
                except asyncio.TimeoutError:
                    if job.status != "running":
                        yield _format_sse(job.seq, {"type": "run_done", "status": job.status, "error": job.error})
                        yield b"data: [DONE]\n\n"
                        return
                    yield b": ping\n\n"
                    continue
                if ev["seq"] <= last_sent:
                    continue
                yield _format_sse(ev["seq"], ev["payload"])
                last_sent = ev["seq"]
                if ev["payload"].get("type") == "run_done":
                    yield b"data: [DONE]\n\n"
                    return
        finally:
            job.subscribers.discard(queue)

    return StreamingResponse(_gen(), media_type="text/event-stream")
