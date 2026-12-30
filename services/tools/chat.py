"""Smart chat proxy that orchestrates tool/function calling with llama-server.

Flow:
  1. Frontend sends {messages, tools, stream: true}
  2. Backend forwards to llama-server with tools attached (non-streaming for tool rounds)
  3. If response contains tool_calls, execute them and re-query the model
  4. Repeat until finish_reason == "stop" (max 10 iterations)
  5. Stream the final assistant response to the frontend
  6. Emit SSE events for tool calls so the frontend can show progress
"""

import asyncio
import json
import re
import traceback

import httpx
from fastapi import Request
from fastapi.responses import StreamingResponse

from .executor import execute_tool_call
from .registry import TOOL_DEFINITIONS, RAG_TOOL_DEFINITIONS, RAG_TOOL_NAMES, RAG_SYSTEM_PROMPT

TOOL_NAMES = {t["function"]["name"] for t in TOOL_DEFINITIONS} | RAG_TOOL_NAMES


def _parse_imulated_calls(text: str) -> list:
    """Parse model-printed tool XML (imitated instead of real tool_calls)."""
    out = []
    for m in re.finditer(r"<function=([\w-]+)>(.*?)</function>", text, re.DOTALL):
        args = {p.group(1): p.group(2).strip()
                for p in re.finditer(r"<parameter=([\w-]+)>\s*(.*?)\s*</parameter>", m.group(2), re.DOTALL)}
        out.append({"name": m.group(1), "args": args})
    return out
from utils.common import ENABLE_RAG, RAG_MAX_TOOL_ITERATIONS, get_strata_headers, is_strata_url

MAX_TOOL_ITERATIONS = 10
TRUNCATE_TOOL_RESULT_CHARS = 4096


def _chat_headers(server_url: str) -> dict:
    headers = {"Content-Type": "application/json"}
    if is_strata_url(server_url):
        headers.update(get_strata_headers())
    return headers


async def _llama_chat_completion(
    messages: list,
    tools: list | None,
    server_url: str,
    *,
    model: str | None = None,
    stream: bool = False,
    **extra_params,
):
    """Make a single request to llama-server's /v1/chat/completions.

    If stream=True, returns the raw httpx response for streaming.
    If stream=False, returns the decoded JSON dict.
    """
    body = {
        "messages": messages,
        "stream": stream,
        **extra_params,
    }
    if model:
        body["model"] = model
    if tools:
        body["tools"] = tools
    # Tool rounds run on the same server the chat came from: give Strata the thinking default too,
    # so a tool round does not quietly think harder than the turn that called it.
    if is_strata_url(server_url):
        from utils.common import strata_effort_default
        body = strata_effort_default(body)

    async with httpx.AsyncClient(timeout=httpx.Timeout(None, connect=10.0)) as c:
        resp = await c.post(
            f"{server_url}/v1/chat/completions",
            json=body,
            headers=_chat_headers(server_url),
        )
        resp.raise_for_status()
        if stream:
            return resp  # return raw response for streaming
        return resp.json()


_CHART_RETRY_TEMPLATES = {
    "pie": (
        '{"type":"blocks","blocks":[{"type":"pie_chart","title":"...","donut":true,'
        '"items":[{"label":"...","value":12}]}]}'
    ),
    "line": (
        '{"type":"blocks","blocks":[{"type":"line_chart","title":"...","labels":["t1","t2"],'
        '"series":[{"name":"...","values":[1,2]}]}]}'
    ),
    "bar": (
        '{"type":"blocks","blocks":[{"type":"bar_chart","title":"...","unit":"...",'
        '"items":[{"label":"...","value":12}]}]}'
    ),
    "gantt": (
        '{"type":"blocks","blocks":[{"type":"gantt_chart","title":"...",'
        '"items":[{"label":"Task","start":"2026-12-28","end":"2026-12-30","status":"planned"}]}]}'
    ),
}


async def _fetch_chart_block_retry(messages: list, server_url: str, model: str | None, chart_kind: str) -> str | None:
    """Ask the model for ONLY a valid ```ui chart block matching the gathered data.

    Returns a canonical fenced ```ui block string if validation passes, else None.
    """
    from services.rag import openui

    example = _CHART_RETRY_TEMPLATES.get(chart_kind, _CHART_RETRY_TEMPLATES["bar"])
    retry_msgs = list(messages)
    for _ in range(2):
        retry_msgs.append({
            "role": "user",
            "content": (
                f"Reply with ONLY a single ```ui fenced JSON {chart_kind} chart block "
                "using the exact labels and numeric values you already gathered (no prose, "
                "no tool calls). Follow this exact schema:\n"
                f"```ui\n{example}\n```"
            ),
        })
        try:
            res = await _llama_chat_completion(
                retry_msgs, None, server_url, model=model, stream=False
            )
            content = (res.get("choices", [{}])[0].get("message", {}).get("content") or "").strip()
        except Exception:
            return None
        if not content:
            continue
        parsed = openui.parse_ui_response(content)
        if parsed["mode"] == "openui" and openui.has_valid_chart_block(content):
            return "```ui\n" + json.dumps(parsed["payload"]) + "\n```"
        retry_msgs.append({"role": "assistant", "content": content})
    return None


async def _stream_final_guarded(messages, server_url, model, buf, chart_kind: str | None = None,
                                stats_out: dict | None = None):
    """Stream final answer with two post-stream guards:
    1. Pure imitated tool-XML → emit replace_content and re-stream clean prose.
    2. Chart requested but no valid chart block emitted → retry non-streaming for a
       canonical ```ui chart block matching the actual data and append it cleanly.
    """
    from services.rag import openui

    async for chunk in _stream_final_response(messages, server_url, model=model, stats_out=stats_out):
        yield chunk
        _acc_sse(buf, chunk)
    raw = "".join(buf)
    if re.search(r"(?:<|&lt;)/?tool_call", raw):
        cleaned = re.sub(r"(?:<|&lt;)tool_call(?:>|&gt;)[\s\S]*?(?:&lt;|<)/tool_call(?:>|&gt;)", "", raw)
        cleaned = re.sub(r"(?:<|&lt;)tool_call(?:>|&gt;)[\s\S]*$", "", cleaned).strip()
        if not cleaned:
            buf.clear()
            yield _sse_replace_content()
            messages = list(messages) + [{
                "role": "user",
                "content": "Do not print tool-call syntax. Answer directly using the gathered data.",
            }]
            async for chunk in _stream_final_response(messages, server_url, model=model, stats_out=stats_out):
                yield chunk
                _acc_sse(buf, chunk)
            raw = "".join(buf)
    if chart_kind and not openui.has_valid_chart_block(raw):
        yield b": retrying chart block\n\n"
        chart_msgs = list(messages)
        if raw.strip():
            chart_msgs.append({"role": "assistant", "content": raw})
        chart_fence = await _fetch_chart_block_retry(chart_msgs, server_url, model, chart_kind)
        if chart_fence:
            prefix = "\n\n" if raw.strip() else ""
            block_text = f"{prefix}{chart_fence}\n"
            buf.append(block_text)
            yield _sse_delta(block_text, None)


def _sniff_stream_stats(line_buf: list[str], chunk: bytes, stats_out: dict | None) -> None:
    """Capture llama.cpp `timings` and OpenAI `usage` from raw SSE chunks."""
    if stats_out is None:
        return
    combined = line_buf[0] + chunk.decode("utf-8", errors="replace")
    parts = combined.split("\n")
    line_buf[0] = parts.pop()
    for line in parts:
        line = line.strip()
        if not line.startswith("data: ") or line.endswith("[DONE]"):
            continue
        if '"timings"' not in line and '"usage"' not in line:
            continue
        try:
            obj = json.loads(line[6:])
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(obj.get("timings"), dict):
            stats_out["timings"] = obj["timings"]
        if isinstance(obj.get("usage"), dict):
            stats_out["usage"] = obj["usage"]


def _build_timings_payload(stats_out: dict, n_ctx: int | None, tool_rounds: int,
                           cum_prompt: int, cum_completion: int) -> dict:
    timings = stats_out.get("timings") or {}
    usage = stats_out.get("usage") or {}
    prompt_n = timings.get("prompt_n") or usage.get("prompt_tokens") or 0
    predicted_n = timings.get("predicted_n") or usage.get("completion_tokens") or 0
    cache_n = timings.get("cache_n") or 0
    return {
        "prompt_n": prompt_n,
        "predicted_n": predicted_n,
        "cache_n": cache_n,
        "prompt_ms": timings.get("prompt_ms") or 0,
        "predicted_ms": timings.get("predicted_ms") or 0,
        "n_ctx": n_ctx,
        "tool_rounds": tool_rounds,
        "cumulative_prompt_tokens": cum_prompt + int(prompt_n or 0),
        "cumulative_completion_tokens": cum_completion + int(predicted_n or 0),
    }


async def _stream_final_response(
    messages: list,
    server_url: str,
    *,
    model: str | None = None,
    final_hint: bool = False,
    stats_out: dict | None = None,
):
    """Stream the final assistant response from llama-server (no tools).

    Yields raw SSE bytes exactly as received from llama-server, so the
    frontend receives real-time token-by-token output including
    reasoning_content if the model supports it.
    With final_hint=True (iteration-exhaustion path), prepend a system note so
    the model answers from gathered tool results instead of attempting new
    tool calls that no longer exist.
    """
    if final_hint:
        messages = [{"role": "system", "content": (
            "Tool use is finished for this turn. Answer directly from the tool "
            "results already in the conversation; do not attempt new tool calls."
        )}] + list(messages)
    body = {
        "messages": messages,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if model:
        body["model"] = model

    line_buf = [""]
    async with httpx.AsyncClient(timeout=httpx.Timeout(None, connect=10.0)) as c:
        try:
            async with c.stream(
                "POST",
                f"{server_url}/v1/chat/completions",
                json=body,
                headers=_chat_headers(server_url),
            ) as resp:
                async for chunk in resp.aiter_bytes():
                    _sniff_stream_stats(line_buf, chunk, stats_out)
                    yield chunk
        except Exception as e:
            yield json.dumps({"error": {"message": str(e)}}).encode()


async def chat_with_tools(request: Request, server_url: str) -> StreamingResponse:
    """Handle a chat request that may include tool definitions."""
    if is_strata_url(server_url):
        # The tool path calls Strata directly, so it needs the same guard as
        # proxy_chat_strata: a chat to an unloaded engine loads its weights.
        from services.strata_guard import guard_strata_chat

        await guard_strata_chat()
    else:
        # Mirror guard for the primary engine: a tool chat to an unloaded
        # llama-server would load it while Strata may hold the shared GPU.
        from services.engine_guard import guard_llama_chat

        await guard_llama_chat()
    from services.llm_lifecycle import touch_activity, _server_key_from_url
    touch_activity(_server_key_from_url(server_url))
    body = await request.body()
    try:
        data = json.loads(body) if body else {}
    except json.JSONDecodeError:
        data = {}

    # Resolve model — same logic as proxy_chat / proxy_chat_strata
    from services.model_svc import _get_preset_id_for_model

    raw_model = data.get("model", "") or ""
    is_strata = is_strata_url(server_url)

    if not str(raw_model).strip():
        # Ask the server what's currently loaded
        if is_strata:
            from services.chat_svc import _get_loaded_strata_model
            loaded = await _get_loaded_strata_model()
        else:
            from services.chat_svc import _get_loaded_model
            loaded = await _get_loaded_model()
        data["model"] = loaded or "default"
    elif is_strata:
        # Strata ids are already the exact model names; do not add .gguf.
        data["model"] = raw_model
    else:
        resolved = await _get_preset_id_for_model(raw_model, server_url=server_url)
        data["model"] = resolved or raw_model

    # Pull tools out so we don't pass them blindly on every iteration
    tools = data.pop("tools", None)

    # RAG gating: strip RAG tools when the feature flag is off; detect active RAG use.
    rag_active = False
    if tools:
        names = {t.get("function", {}).get("name") for t in tools}
        rag_requested = bool(names & RAG_TOOL_NAMES)
        if not ENABLE_RAG:
            tools = [t for t in tools if t.get("function", {}).get("name") not in RAG_TOOL_NAMES]
            rag_requested = False
        if rag_requested and tools:
            rag_active = True

    messages = data.get("messages", [])
    if rag_active:
        messages = [{"role": "system", "content": RAG_SYSTEM_PROMPT}] + list(messages)
    stream = data.get("stream", True)

    # ── Q&A cache (RAG turns only): exact/near match → replay saved answer ──
    bypass_cache = bool(data.get("bypass_cache"))
    last_user = ""
    last_user_idx = -1
    prior_messages: list = []
    chart_kind = None
    if rag_active:
        from services.rag import qa_cache, openui
        for idx in range(len(messages) - 1, -1, -1):
            m = messages[idx]
            if m.get("role") == "user" and isinstance(m.get("content"), str):
                last_user = m["content"]
                last_user_idx = idx
                break
        if last_user_idx >= 0:
            prior_messages = [m for m in messages[:last_user_idx] if m.get("role") != "system"]
        chart_kind = openui.detect_chart_intent(last_user)
        ctx_dep, dep_reason = qa_cache.is_context_dependent(last_user, prior_messages)
        bypass_reason = (
            "manual" if bypass_cache
            else ("chart" if chart_kind else (dep_reason if ctx_dep else None))
        )
        if bypass_reason:
            print(f"[QA Cache] bypass reason={bypass_reason} query={last_user[:80]!r}")
        hit = qa_cache.lookup(last_user, bypass=bool(bypass_reason), prior_messages=prior_messages)
        if hit and stream:
            async def _cached_stream():
                meta = {"cached": True, "latency_ms": 0}
                if hit.get("age_s") is not None:
                    meta["age_s"] = round(hit["age_s"])
                yield ("data: " + json.dumps(meta) + "\n\n").encode()
                body_text = hit["response_body"]
                for i in range(0, len(body_text), 800):
                    yield _sse_delta(body_text[i:i + 800], None)
                yield _sse_delta("", "stop")
                yield b"data: [DONE]\n\n"

            return StreamingResponse(_cached_stream(), media_type="text/event-stream")

    # Tier-1 deterministic pruning on LLM-bound history (never alters cache keys above)
    from services.context_svc import (
        cap_tool_result_for_context,
        estimate_messages_tokens,
        get_server_context_info,
        prune_tool_payloads,
    )
    ctx_server_key = "strata" if is_strata else "primary"
    ctx_info = await get_server_context_info(ctx_server_key)
    server_n_ctx = ctx_info.get("n_ctx")
    messages = prune_tool_payloads(messages, keep_last_turns=2)

    # ── No tools → passthrough to regular streaming ───────────────────
    if not tools:
        data["messages"] = messages
        if stream and "stream_options" not in data:
            data["stream_options"] = {"include_usage": True}
        body = json.dumps(data).encode()
        return StreamingResponse(
            _passthrough_stream(body, server_url),
            media_type="text/event-stream",
        )

    # ── Tool loop ─────────────────────────────────────────────────────
    async def _orchestrate():
        nonlocal messages
        iteration = 0
        max_iterations = RAG_MAX_TOOL_ITERATIONS if rag_active else MAX_TOOL_ITERATIONS
        cum_prompt = 0
        cum_completion = 0
        tool_rounds = 0

        while iteration < max_iterations:
            iteration += 1

            # Non-streaming request for tool rounds
            try:
                # Non-streaming tool rounds are silent; emit SSE comment
                # heartbeats so idle connections (browser/proxy) survive long rounds.
                _task = asyncio.create_task(_llama_chat_completion(
                    messages, tools, server_url,
                    model=data.get("model", "default"),
                    stream=False,
                ))
                while not _task.done():
                    await asyncio.sleep(10)
                    if not _task.done():
                        yield b": ping\n\n"
                result = await _task
            except Exception as e:
                yield _sse_error(f"llama-server request failed: {e}")
                return

            usage = result.get("usage") or {}
            timings_r = result.get("timings") or {}
            cum_prompt += int(usage.get("prompt_tokens") or timings_r.get("prompt_n") or 0)
            cum_completion += int(usage.get("completion_tokens") or timings_r.get("predicted_n") or 0)

            choice = result.get("choices", [{}])[0]
            finish_reason = choice.get("finish_reason", "")
            msg = choice.get("message", {})

            # Imitated tool-call syntax printed as text: execute it locally if names are known,
            # otherwise one correction retry.
            if finish_reason != "tool_calls" and re.search(r"(?:<|&lt;)/?tool_call", msg.get("content") or ""):
                imitated = _parse_imulated_calls(msg.get("content") or "")
                known = [c for c in imitated if c["name"] in TOOL_NAMES]
                if known:
                    messages.append(msg)
                    for c in known:
                        tc = {"function": {"name": c["name"], "arguments": json.dumps(c["args"])}}
                        res = await execute_tool_call(tc)
                        messages.append({"role": "tool", "tool_call_id": f"imulated_{c['name']}",
                                         "content": res})
                    tool_rounds += 1
                    continue
                messages.append(msg)
                messages.append({"role": "user", "content":
                    "Your previous message printed tool-call syntax as text. Either invoke a tool "
                    "through the proper tool_calls mechanism or answer directly in prose."})
                continue

            # ── Normal completion (no more tool calls) ────────────────
            if finish_reason != "tool_calls" or not msg.get("tool_calls"):
                if stream:
                    # 1. Emit tool history so frontend can persist it
                    orig_len = len(data.get("messages", []))
                    tool_history_msgs = messages[orig_len:]
                    if tool_history_msgs:
                        yield _sse_tool_history(tool_history_msgs)

                    # 2. Stream the final response in real-time (token by token)
                    #    This preserves reasoning_content and gives the user
                    #    immediate feedback instead of a single delayed blob.
                    buf: list[str] = []
                    stats_out: dict = {}
                    async for chunk in _stream_final_guarded(
                        messages, server_url, model=data.get("model", "default"), buf=buf,
                        chart_kind=chart_kind, stats_out=stats_out,
                    ):
                        yield chunk
                    yield _sse_timings(_build_timings_payload(
                        stats_out, server_n_ctx, tool_rounds, cum_prompt, cum_completion
                    ))
                    if rag_active and last_user:
                        _maybe_cache(last_user, "".join(buf), tool_history_msgs, messages, prior_messages=prior_messages)
                else:
                    yield json.dumps(result).encode()
                return

            # ── Tool call(s) detected ─────────────────────────────────
            tool_rounds += 1
            assistant_content = msg.get("content") or ""
            raw_tool_calls = msg["tool_calls"]

            # Append assistant message with tool_calls to history
            assistant_msg = {"role": "assistant", "content": assistant_content}
            assistant_msg["tool_calls"] = [
                {
                    "id": tc.get("id", f"call_{i}"),
                    "type": "function",
                    "function": {
                        "name": tc["function"]["name"],
                        "arguments": tc["function"]["arguments"],
                    },
                }
                for i, tc in enumerate(raw_tool_calls)
            ]
            messages.append(assistant_msg)

            # Execute each tool and collect results
            for tc in raw_tool_calls:
                tc_id = tc.get("id", f"call_{iteration}")
                func_name = tc.get("function", {}).get("name", "unknown")
                raw_args = tc.get("function", {}).get("arguments", "{}")

                # Notify frontend about the tool call
                yield _sse_tool_call(tc_id, func_name, raw_args)

                # Execute
                result_str = await execute_tool_call(tc)

                # Dynamic safety cap so huge results (e.g. read_okf_file) cannot overflow n_ctx
                result_str = cap_tool_result_for_context(
                    result_str,
                    func_name,
                    server_n_ctx,
                    estimate_messages_tokens(messages),
                    default_cap=TRUNCATE_TOOL_RESULT_CHARS,
                )

                # Append tool result as a new message
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc_id,
                    "content": result_str,
                })

            # ── End of tool result ────────────────────────────────────
            yield _sse_tool_result()

        # Exhausted max iterations: answer from the tool results gathered so far.
        # Build a plain-text digest (no tool_calls/tool roles) so the model cannot
        # imitate tool-call syntax in the final turn.
        if stream:
            orig_len = len(data.get("messages", []))
            tool_history_msgs = messages[orig_len:]
            if tool_history_msgs:
                yield _sse_tool_history(tool_history_msgs)
            name_by_id = {}
            for m in tool_history_msgs:
                for tc in m.get("tool_calls") or []:
                    name_by_id[tc.get("id")] = tc.get("function", {}).get("name", "tool")
            digest = list(data.get("messages", []))  # original user context only
            for m in tool_history_msgs:
                if m.get("role") == "tool":
                    name = name_by_id.get(m.get("tool_call_id"), "tool")
                    digest.append({"role": "user", "content": (
                        f"[Result of {name} — use it, do not call tools again]:\n"
                        f"{str(m.get('content', ''))[:2000]}"
                    )})
            buf: list[str] = []
            stats_out: dict = {}
            async for chunk in _stream_final_guarded(
                digest, server_url, model=data.get("model", "default"), buf=buf,
                chart_kind=chart_kind, stats_out=stats_out,
            ):
                yield chunk
            yield _sse_timings(_build_timings_payload(
                stats_out, server_n_ctx, tool_rounds, cum_prompt, cum_completion
            ))
            if rag_active and last_user:
                _maybe_cache(last_user, "".join(buf), tool_history_msgs, messages, prior_messages=prior_messages)
        else:
            yield _sse_error(f"Maximum tool call iterations ({max_iterations}) reached without completion.")

    return StreamingResponse(_orchestrate(), media_type="text/event-stream")


# ── Q&A cache helpers ───────────────────────────────────────────────

def _acc_sse(buf: list, chunk: bytes) -> None:
    """Tee delta content from raw SSE chunks into buf (for Q&A caching)."""
    for line in chunk.decode("utf-8", errors="replace").splitlines():
        if not line.startswith("data: ") or line.endswith("[DONE]"):
            continue
        try:
            obj = json.loads(line[6:])
            delta = obj.get("choices", [{}])[0].get("delta", {})
            c = delta.get("content")
            if c:
                buf.append(c)
        except (json.JSONDecodeError, IndexError, AttributeError):
            continue


def _maybe_cache(query: str, text: str, tool_history: list, messages: list,
                 prior_messages: list | None = None) -> None:
    """Store a valid answer in the Q&A cache (never broken/fallback/follow-up turns)."""
    if not text.strip() or "[DONE]" in text:
        return
    import re as _re0
    text = _re0.sub(r"<tool_call>[\s\S]*?</tool_call>", "", text)
    text = _re0.sub(r"<tool_call>[\s\S]*$", "", text).strip()
    if _re0.search(r"(?:don't|do not) have (?:the )?data", text, _re0.I):
        return  # never cache context-refusals
    try:
        from services.rag import qa_cache, openui
        dep, dep_reason = qa_cache.is_context_dependent(query, prior_messages)
        if dep:
            print(f"[QA Cache] skip-store reason={dep_reason} query={query[:80]!r}")
            return  # never store short/affirmative/anaphoric/offer replies
        prior_turns = sum(1 for m in (prior_messages or []) if m.get("role") == "user")
        if prior_turns > 0 and not tool_history:
            print(f"[QA Cache] skip-store reason=multi_turn_no_tools query={query[:80]!r}")
            return  # never store follow-up prose that depended on prior turns
        if openui.detect_chart_intent(query) and not openui.has_valid_chart_block(text):
            return  # never cache prose-only answers to explicit chart asks
        mode = openui.parse_ui_response(text)["mode"]
        tool_calls_json = json.dumps([
            {"name": tc.get("function", {}).get("name"),
             "args": tc.get("function", {}).get("arguments")}
            for m in tool_history for tc in (m.get("tool_calls") or [])
        ]) if tool_history else None
        import re as _re
        paths = sorted(set(_re.findall(r'"path":\s*"([^"]+\.md)"',
                        " ".join(str(m.get("content", "")) for m in tool_history if m.get("role") == "tool"))))
        qa_cache.store(query, mode, text, tool_calls_json, paths)
    except Exception:
        pass


# ── SSE helpers ────────────────────────────────────────────────────────────

def _sse_delta(content: str, finish_reason: str | None) -> bytes:
    """Standard OpenAI-style SSE delta chunk."""
    payload = {
        "choices": [{
            "delta": {"content": content} if content else {},
            "finish_reason": finish_reason,
        }]
    }
    return f"data: {json.dumps(payload)}\n\n".encode()


def _sse_reasoning_delta(reasoning: str) -> bytes:
    """SSE delta chunk with reasoning_content for models that emit it."""
    payload = {
        "choices": [{
            "delta": {
                "content": "",
                "reasoning_content": reasoning,
            },
            "finish_reason": None,
        }]
    }
    return f"data: {json.dumps(payload)}\n\n".encode()


def _sse_tool_call(tc_id: str, func_name: str, raw_args: str) -> bytes:
    """Custom SSE event notifying the frontend of a tool call."""
    payload = {
        "type": "tool_call",
        "tool_call": {
            "id": tc_id,
            "function": {"name": func_name, "arguments": raw_args},
        },
    }
    return f"data: {json.dumps(payload)}\n\n".encode()


def _sse_tool_result() -> bytes:
    """Custom SSE event signalling tool execution is complete."""
    return f"data: {json.dumps({'type': 'tool_result_done'})}\n\n".encode()


def _sse_replace_content() -> bytes:
    """Tell frontend to clear the current assistant bubble before a replacement stream."""
    return f"data: {json.dumps({'type': 'replace_content'})}\n\n".encode()


def _sse_error(msg: str) -> bytes:
    return f"data: {json.dumps({'error': {'message': msg}})}\n\n".encode()



def _sse_tool_history(tool_msgs: list) -> bytes:
    """Emit tool_call/tool_result messages so frontend can persist context."""
    return f"data: {json.dumps({'type': 'tool_history', 'messages': tool_msgs})}\n\n".encode()


def _sse_timings(timings: dict) -> bytes:
    """Emit timing metadata (tokens/s) for the assistant message."""
    return f"data: {json.dumps({'type': 'timings', 'timings': timings})}\n\n".encode()

# ── Passthrough streamer (no tools) ────────────────────────────────────────

async def _passthrough_stream(body: bytes, server_url: str):
    """Stream the raw response from llama-server when no tools are used."""
    async with httpx.AsyncClient(timeout=httpx.Timeout(None, connect=10.0)) as c:
        try:
            async with c.stream(
                "POST",
                f"{server_url}/v1/chat/completions",
                content=body,
                headers=_chat_headers(server_url),
            ) as r:
                async for chunk in r.aiter_bytes():
                    yield chunk
        except Exception as e:
            yield json.dumps({"error": {"message": str(e)}}).encode()
