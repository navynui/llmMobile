"""Context window inspection, token estimation, Tier-1 pruning, and Tier-2 compaction.

Single source of truth for:
- Server `n_ctx` discovery (`/slots`, `/props`, `/models`) with per-(server, model) TTL cache
- Conservative ASCII / non-ASCII (Thai, code) token estimation
- Deterministic Tier-1 pruning (old tool payloads, old inline images, leftover `<think>`)
- Dynamic single-payload safety cap for `read_okf_file`
- Tier-2 rolling LLM summary compaction (`reasoning_effort="off"` for Strata/Qwen4)
"""

import json
import math
import re
import time
import traceback

import httpx
from fastapi import HTTPException

from utils.common import get_strata_headers, get_strata_url, is_strata_url

_CTX_CACHE: dict[str, dict] = {}
_CTX_CACHE_TTL_S = 30.0
_THINK_RE = re.compile(r"<think>[\s\S]*?</think>", re.I)

_COMPACT_SYSTEM_PROMPT = (
    "You are compacting an earlier portion of a technical chat conversation so it fits in a "
    "smaller context window. Write a dense, factual summary in bullet points. Preserve verbatim:\n"
    "- Key facts, decisions, exact numbers, scores, dates, and counts\n"
    "- Database names, table/column names, SQL findings\n"
    "- File paths and citations like [OKF: ...]\n"
    "- User constraints, preferences, and formatting requests\n"
    "- Any unresolved questions or offers the assistant made\n"
    "Do not invent facts. Do not include filler, greetings, or meta-commentary."
)


def resolve_server_url(server: str) -> tuple[str, str]:
    """Map logical server key to (canonical_key, base_url)."""
    key = (server or "primary").strip().lower()
    if key in ("mini", "secondary", "llama-server-mini"):
        return "mini", "http://llm-server-mini:8080"
    if key == "strata":
        return "strata", get_strata_url()
    return "primary", "http://llm-server:8080"


def _server_headers(server_url: str) -> dict:
    headers = {"Content-Type": "application/json"}
    if is_strata_url(server_url):
        headers.update(get_strata_headers())
    return headers


def estimate_tokens(text: str) -> int:
    """Conservative token estimate: denser factor when non-ASCII > 25% (e.g. Thai)."""
    if not text:
        return 0
    non_ascii = sum(1 for ch in text if ord(ch) > 127)
    chars_per_tok = 3.0 if (non_ascii / max(1, len(text))) > 0.25 else 3.8
    return max(1, math.ceil(len(text) / chars_per_tok))


def estimate_messages_tokens(messages: list) -> int:
    """Estimate total tokens across an OpenAI-style messages array."""
    total = 0
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        total += 4  # role / framing overhead
        content = m.get("content")
        if isinstance(content, str):
            total += estimate_tokens(content)
        elif isinstance(content, list):
            for part in content:
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "text":
                    total += estimate_tokens(part.get("text") or "")
                elif part.get("type") == "image_url":
                    total += 1000
        if m.get("tool_calls"):
            try:
                total += estimate_tokens(json.dumps(m["tool_calls"]))
            except (TypeError, ValueError):
                pass
    return total


def _extract_model_n_ctx(model_entry: dict | None) -> int | None:
    if not isinstance(model_entry, dict):
        return None
    for k in ("max_model_len", "context_length", "max_context_length", "n_ctx"):
        val = model_entry.get(k)
        if isinstance(val, int) and val > 0:
            return val
    limit = model_entry.get("limit")
    if isinstance(limit, dict):
        val = limit.get("context")
        if isinstance(val, int) and val > 0:
            return val
    return None


async def get_server_context_info(server: str = "primary") -> dict:
    """Discover loaded model & max context size (`n_ctx`) for a server."""
    key, base_url = resolve_server_url(server)
    cached = _CTX_CACHE.get(key)
    now = time.monotonic()
    if cached and (now - cached["ts"]) < _CTX_CACHE_TTL_S:
        return dict(cached["data"])

    headers = _server_headers(base_url)
    loaded_model = None
    model_entry = None
    n_ctx = None

    try:
        async with httpx.AsyncClient(timeout=4.0) as client:
            # 1. Inspect /models
            m_resp = await client.get(f"{base_url}/models", headers=headers)
            if m_resp.status_code == 200:
                models = (m_resp.json() or {}).get("data") or []
                for m in models:
                    s = m.get("status")
                    if s == "loaded" or (isinstance(s, dict) and s.get("value") == "loaded"):
                        loaded_model = m.get("id")
                        model_entry = m
                        break
                if not loaded_model and key == "strata" and models:
                    model_entry = models[0]
                    loaded_model = models[0].get("id")

            # 2. Try /slots (llama-server router mode requires ?model=)
            params = {"model": loaded_model} if loaded_model else None
            try:
                s_resp = await client.get(f"{base_url}/slots", params=params, headers=headers)
                if s_resp.status_code == 200:
                    slots = s_resp.json()
                    if isinstance(slots, list) and slots:
                        val = slots[0].get("n_ctx")
                        if isinstance(val, int) and val > 0:
                            n_ctx = val
            except Exception:
                pass

            # 3. Fallback: /props
            if not n_ctx:
                try:
                    p_resp = await client.get(f"{base_url}/props", params=params, headers=headers)
                    if p_resp.status_code == 200:
                        dgs = (p_resp.json() or {}).get("default_generation_settings") or {}
                        val = dgs.get("n_ctx")
                        if isinstance(val, int) and val > 0:
                            n_ctx = val
                except Exception:
                    pass

            # 4. Fallback: /models metadata (Strata exposes max_model_len/limit.context even unloaded)
            if not n_ctx and model_entry:
                n_ctx = _extract_model_n_ctx(model_entry)
    except Exception:
        pass

    data = {"server": key, "model": loaded_model, "n_ctx": n_ctx}
    _CTX_CACHE[key] = {"ts": now, "data": data}
    return dict(data)


def invalidate_context_cache(server: str | None = None) -> None:
    if server:
        key, _ = resolve_server_url(server)
        _CTX_CACHE.pop(key, None)
    else:
        _CTX_CACHE.clear()


def prune_tool_payloads(messages: list, keep_last_turns: int = 2) -> list:
    """Tier-1 deterministic pruning: keep recent turns verbatim, stub old tool/image blobs."""
    if not messages:
        return []
    user_indices = [i for i, m in enumerate(messages) if isinstance(m, dict) and m.get("role") == "user"]
    if len(user_indices) <= keep_last_turns:
        keep_from = 0
    else:
        keep_from = user_indices[-keep_last_turns]

    name_by_id: dict[str, str] = {}
    for m in messages:
        if isinstance(m, dict):
            for tc in m.get("tool_calls") or []:
                tc_id = tc.get("id")
                fn = (tc.get("function") or {}).get("name") or tc.get("name") or "tool"
                if tc_id:
                    name_by_id[tc_id] = fn

    out: list = []
    for i, m in enumerate(messages):
        if not isinstance(m, dict):
            continue
        if i >= keep_from:
            # Even in recent turns, never re-send raw <think> tags on assistant messages
            if m.get("role") == "assistant" and isinstance(m.get("content"), str) and "<think>" in m["content"].lower():
                cleaned = _THINK_RE.sub("", m["content"]).strip()
                out.append({**m, "content": cleaned})
            else:
                out.append(m)
            continue

        role = m.get("role")
        if role == "tool":
            raw = str(m.get("content") or "")
            if len(raw) > 300:
                fn = name_by_id.get(m.get("tool_call_id") or "", "tool")
                out.append({
                    **m,
                    "content": f"[Previous tool result omitted: {fn} ({len(raw)} chars) — answer summarized below]",
                })
            else:
                out.append(m)
        elif role == "user" and isinstance(m.get("content"), list):
            new_parts = []
            for part in m["content"]:
                if isinstance(part, dict) and part.get("type") == "image_url":
                    new_parts.append({"type": "text", "text": "[Previous image omitted]"})
                else:
                    new_parts.append(part)
            out.append({**m, "content": new_parts})
        elif role == "assistant" and isinstance(m.get("content"), str) and "<think>" in m["content"].lower():
            cleaned = _THINK_RE.sub("", m["content"]).strip()
            out.append({**m, "content": cleaned})
        else:
            out.append(m)
    return out


def cap_tool_result_for_context(
    result_str: str,
    func_name: str,
    n_ctx: int | None,
    current_tokens: int,
    default_cap: int = 4096,
) -> str:
    """Cap a tool result dynamically so a single huge OKF read cannot blow small n_ctx."""
    if func_name != "read_okf_file":
        if len(result_str) > default_cap:
            return result_str[:default_cap] + f"\n\n[Result truncated at {default_cap} characters]"
        return result_str

    # For read_okf_file, respect remaining context window when n_ctx is known.
    if n_ctx and n_ctx > 0:
        available_tokens = max(1200, int(n_ctx * 0.65) - max(0, current_tokens))
        char_cap = min(60000, max(4000, int(available_tokens * 2.5)))
    else:
        char_cap = 60000

    if len(result_str) > char_cap:
        return result_str[:char_cap] + f"\n\n[OKF file truncated at {char_cap} characters to fit context window]"
    return result_str


def _render_messages_for_summary(messages: list) -> str:
    lines = []
    for m in messages:
        if not isinstance(m, dict):
            continue
        role = m.get("role", "user")
        if role == "system":
            continue
        content = m.get("content")
        if isinstance(content, list):
            text = " ".join(
                p.get("text", "[image]") if isinstance(p, dict) and p.get("type") == "text" else "[image]"
                for p in content
            )
        else:
            text = str(content or "")
        if role == "assistant":
            text = _THINK_RE.sub("", text).strip()
        if role == "tool" and len(text) > 1200:
            text = text[:1200] + " ...[truncated]"
        if text:
            lines.append(f"{role.upper()}: {text}")
    return "\n".join(lines)


async def compact_messages(
    server: str,
    messages: list,
    model: str | None = None,
    existing_summary: str | None = None,
) -> dict:
    """Summarize older conversation messages into a compact rolling context block."""
    key, base_url = resolve_server_url(server)
    if is_strata_url(base_url):
        from services.strata_guard import guard_strata_chat
        await guard_strata_chat()

    from services.llm_lifecycle import touch_activity, _server_key_from_url
    touch_activity(_server_key_from_url(base_url))

    transcript = _render_messages_for_summary(messages)
    if not transcript.strip():
        return {
            "summary": (existing_summary or "").strip(),
            "before_tokens": 0,
            "after_tokens": estimate_tokens(existing_summary or ""),
            "model": model or "",
        }

    # Cap huge transcripts before sending to the summarizer
    if len(transcript) > 28000:
        transcript = transcript[:28000] + "\n...[older text truncated for compaction]"

    before_tokens = estimate_tokens(existing_summary or "") + estimate_messages_tokens(messages)

    user_parts = []
    if existing_summary and existing_summary.strip():
        user_parts.append(f"Existing summary of earlier turns:\n{existing_summary.strip()}")
    user_parts.append(f"New conversation turns to fold into the summary:\n{transcript}")
    user_parts.append("Produce one unified, concise bullet-point summary.")

    resolved_model = (model or "").strip()
    if not resolved_model:
        if key == "strata":
            from services.chat_svc import _get_loaded_strata_model, _get_strata_default_model
            resolved_model = await _get_loaded_strata_model() or await _get_strata_default_model() or "default"
        elif key == "mini":
            from services.chat_svc import _get_loaded_mini_model
            resolved_model = await _get_loaded_mini_model() or "default"
        else:
            from services.chat_svc import _get_loaded_model
            resolved_model = await _get_loaded_model() or "default"
    elif key != "strata":
        from services.model_svc import _get_preset_id_for_model
        resolved_model = await _get_preset_id_for_model(resolved_model, server_url=base_url) or resolved_model

    payload: dict = {
        "model": resolved_model,
        "messages": [
            {"role": "system", "content": _COMPACT_SYSTEM_PROMPT},
            {"role": "user", "content": "\n\n".join(user_parts)},
        ],
        "stream": False,
        "temperature": 0.1,
        "max_tokens": 512,
    }
    if is_strata_url(base_url):
        # Fast non-thinking compaction on Qwen4-35B-A3B (~2-4s instead of burning think tokens).
        payload["reasoning_effort"] = "off"

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(90.0, connect=10.0)) as client:
            resp = await client.post(
                f"{base_url}/v1/chat/completions",
                json=payload,
                headers=_server_headers(base_url),
            )
            resp.raise_for_status()
            data = resp.json()
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=502, detail=f"Compaction failed: {e}")

    raw_summary = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    summary = _THINK_RE.sub("", raw_summary).strip()
    if not summary:
        raise HTTPException(status_code=502, detail="Compaction returned an empty summary.")

    return {
        "summary": summary,
        "before_tokens": before_tokens,
        "after_tokens": estimate_tokens(summary),
        "model": resolved_model,
    }
