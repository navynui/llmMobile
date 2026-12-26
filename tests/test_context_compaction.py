"""Tests for Phase 2 context window discovery, Tier-1 pruning, and Tier-2 compaction."""
import asyncio
import json

from services import context_svc
from services.tools.chat import _build_timings_payload, _sniff_stream_stats


def test_estimate_tokens_ascii_vs_thai():
    en = context_svc.estimate_tokens("a" * 380)
    th = context_svc.estimate_tokens("ก" * 380)
    assert en == 100
    assert th > en  # Thai/non-ASCII uses denser ratio


def test_prune_tool_payloads_keeps_last_two_turns_and_stubs_old():
    big = "x" * 1000
    msgs = [
        {"role": "user", "content": [{"type": "text", "text": "look"}, {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AAA"}}]},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "t1", "type": "function", "function": {"name": "run_readonly_sql", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "t1", "content": big},
        {"role": "assistant", "content": "<think>secret</think>Answer 1"},
        {"role": "user", "content": "turn 2"},
        {"role": "assistant", "content": "Answer 2"},
        {"role": "user", "content": "turn 3"},
        {"role": "tool", "tool_call_id": "t2", "content": big},
    ]
    pruned = context_svc.prune_tool_payloads(msgs, keep_last_turns=2)
    # Turn 1 image and big tool result stubbed; <think> stripped
    assert pruned[0]["content"][1] == {"type": "text", "text": "[Previous image omitted]"}
    assert "omitted: run_readonly_sql" in pruned[2]["content"]
    assert pruned[3]["content"] == "Answer 1"
    # Turn 3 tool result preserved verbatim
    assert pruned[7]["content"] == big


def test_cap_tool_result_for_context_respects_n_ctx():
    huge = "z" * 50000
    capped = context_svc.cap_tool_result_for_context(huge, "read_okf_file", n_ctx=8192, current_tokens=3000)
    assert len(capped) < 10000
    assert "truncated" in capped

    uncapped = context_svc.cap_tool_result_for_context(huge, "read_okf_file", n_ctx=None, current_tokens=0)
    assert uncapped == huge  # under 60k default cap

    other = context_svc.cap_tool_result_for_context("y" * 5000, "run_readonly_sql", n_ctx=147456, current_tokens=0, default_cap=4096)
    assert len(other) < 4200 and "truncated" in other


def test_sniff_stream_stats_and_build_timings_payload():
    buf = [""]
    stats = {}
    chunk = (
        b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\n'
        b'data: {"choices":[],"timings":{"prompt_n":120,"predicted_n":30,"cache_n":80,"prompt_ms":200,"predicted_ms":600}}\n\n'
    )
    _sniff_stream_stats(buf, chunk, stats)
    payload = _build_timings_payload(stats, n_ctx=16384, tool_rounds=2, cum_prompt=400, cum_completion=50)
    assert payload["prompt_n"] == 120
    assert payload["cache_n"] == 80
    assert payload["n_ctx"] == 16384
    assert payload["tool_rounds"] == 2
    assert payload["cumulative_prompt_tokens"] == 520
    assert payload["cumulative_completion_tokens"] == 80


def test_compact_messages_strata_uses_reasoning_off(monkeypatch):
    captured = {}

    class FakeResp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {"content": "<think>ignored</think>- Ship count is 12."}}]}

    class FakeClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            pass

        async def post(self, url, json=None, headers=None):
            captured["url"] = url
            captured["json"] = json
            return FakeResp()

    async def fake_guard():
        return None

    import services.strata_guard as sg
    monkeypatch.setattr(sg, "guard_strata_chat", fake_guard)
    monkeypatch.setattr(context_svc.httpx, "AsyncClient", FakeClient)

    res = asyncio.run(context_svc.compact_messages(
        server="strata",
        model="swift-qwen4",
        messages=[
            {"role": "user", "content": "How many ships?"},
            {"role": "assistant", "content": "There are 12 ships."},
        ],
    ))
    assert captured["json"]["reasoning_effort"] == "off"
    assert res["summary"] == "- Ship count is 12."
    assert "<think>" not in res["summary"]
    assert res["before_tokens"] > 0 and res["after_tokens"] > 0


def test_context_endpoints_registered():
    from app.main import app
    paths = {r.path for r in app.routes}
    assert "/api/chat/context-info" in paths
    assert "/api/chat/compact" in paths
