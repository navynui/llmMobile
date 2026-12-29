"""Tests for Phase 4 decoupled background chat jobs, replay, cancel, and push."""
import asyncio
import json

from fastapi.responses import StreamingResponse

from services import chat_jobs


def _make_stream_factory(chunks, delay=0.0):
    async def _factory(_server_key, _server_url, _body):
        async def _gen():
            for c in chunks:
                if delay:
                    await asyncio.sleep(delay)
                yield c
        return StreamingResponse(_gen(), media_type="text/event-stream")
    return _factory


def test_background_job_finishes_and_pushes_when_no_subscribers(monkeypatch):
    pushes = []
    monkeypatch.setattr("services.push_svc.send_push", lambda title, body, url=None, tag=None: pushes.append((title, body, url, tag)))
    monkeypatch.setattr("services.llm_lifecycle.touch_activity", lambda _k: None)

    async def _run():
        chat_jobs._JOBS.clear()
        started = await chat_jobs.start_chat_run(
            {
                "server": "primary",
                "assistant_message_id": "a1",
                "messages": [{"role": "user", "content": "Hello world"}],
            },
            response_factory=_make_stream_factory([
                b'data: {"type":"tool_call","tool_call":{"id":"c1","function":{"name":"search_okf_bundle","arguments":"{}"}}}\n\n',
                b'data: {"type":"tool_result_done"}\n\n',
                b'data: {"choices":[{"delta":{"reasoning_content":"hmm"}}]}\n\n',
                b'data: {"choices":[{"delta":{"content":"Final answer."}}]}\n\n',
                b'data: [DONE]\n\n',
            ]),
        )
        run_id = started["run_id"]
        await chat_jobs._JOBS[run_id].task
        snap = chat_jobs.get_chat_run(run_id)
        assert snap["status"] == "done"
        assert snap["content"] == "Final answer."
        assert snap["reasoning"] == "hmm"
        assert snap["tool_calls"][0]["status"] == "done"
        assert len(pushes) == 1
        assert pushes[0][2] == "/#/chat" and pushes[0][3] == "chat-reply"
        assert "Final answer." in pushes[0][1]

        # Replay from since=0 after completion returns snapshot + run_done
        resp = await chat_jobs.stream_chat_run(run_id, since=0)
        body = b"".join([c async for c in resp.body_iterator]).decode()
        assert '"type": "snapshot"' in body
        assert '"type": "run_done"' in body

    asyncio.run(_run())


def test_subscribed_job_does_not_push_and_replays_from_cursor(monkeypatch):
    pushes = []
    monkeypatch.setattr("services.push_svc.send_push", lambda *a, **kw: pushes.append((a, kw)))
    monkeypatch.setattr("services.llm_lifecycle.touch_activity", lambda _k: None)

    async def _run():
        chat_jobs._JOBS.clear()
        started = await chat_jobs.start_chat_run(
            {"server": "primary", "messages": [{"role": "user", "content": "Hi"}]},
            response_factory=_make_stream_factory([
                b'data: {"choices":[{"delta":{"content":"One "}}]}\n\n',
                b'data: {"choices":[{"delta":{"content":"Two"}}]}\n\n',
                b'data: [DONE]\n\n',
            ], delay=0.05),
        )
        run_id = started["run_id"]
        # Subscribe while running
        resp = await chat_jobs.stream_chat_run(run_id, since=0)
        body = b"".join([c async for c in resp.body_iterator]).decode()
        assert "One " in body and "Two" in body
        assert '"type": "run_done"' in body
        assert pushes == []

        # Mid-stream cursor replay after completion
        resp2 = await chat_jobs.stream_chat_run(run_id, since=1)
        body2 = b"".join([c async for c in resp2.body_iterator]).decode()
        assert "One " not in body2 and "Two" in body2

    asyncio.run(_run())


def test_cancel_job_sets_cancelled_and_no_push(monkeypatch):
    pushes = []
    monkeypatch.setattr("services.push_svc.send_push", lambda *a, **kw: pushes.append((a, kw)))
    monkeypatch.setattr("services.llm_lifecycle.touch_activity", lambda _k: None)

    async def _run():
        chat_jobs._JOBS.clear()
        started = await chat_jobs.start_chat_run(
            {"server": "primary", "messages": [{"role": "user", "content": "Long task"}]},
            response_factory=_make_stream_factory([
                b'data: {"choices":[{"delta":{"content":"part 1"}}]}\n\n',
                b'data: {"choices":[{"delta":{"content":"part 2"}}]}\n\n',
            ], delay=1.0),
        )
        run_id = started["run_id"]
        await asyncio.sleep(0.05)
        res = await chat_jobs.cancel_chat_run(run_id)
        assert res["status"] == "cancelled"
        assert chat_jobs.get_chat_run(run_id)["status"] == "cancelled"
        assert pushes == []

    asyncio.run(_run())


def test_apply_sse_event_merges_timings_and_trailing_usage():
    job = chat_jobs.ChatJob(run_id="r1", server="strata", server_url="http://x", prompt="p")
    chat_jobs._apply_sse_event(job, {
        "choices": [{"delta": {}, "finish_reason": "stop"}],
        "timings": {"prompt_n": 4, "cache_n": 19, "predicted_n": 34, "prompt_ms": 40, "predicted_ms": 500},
    })
    chat_jobs._apply_sse_event(job, {
        "choices": [],
        "usage": {"prompt_tokens": 23, "completion_tokens": 34, "total_tokens": 57},
    })
    assert job.timings["predicted_n"] == 34
    assert job.timings["predicted_ms"] == 500
    assert job.timings["prompt_tokens"] == 23
    assert job.timings["completion_tokens"] == 34


def test_summarize_for_push_handles_ui_only():
    job = chat_jobs.ChatJob(
        run_id="r1", server="primary", server_url="http://x", prompt="p",
        content='<think>secret</think>\n```ui\n{"type":"kpi_row","items":[]}\n```',
        status="done",
    )
    title, body = chat_jobs._summarize_for_push(job)
    assert "ready" in title.lower()
    assert body == "Visual answer ready."


def test_chat_run_routes_registered_with_active_before_param():
    from app.main import app
    paths = [r.path for r in app.routes if hasattr(r, "path")]
    assert "/api/chat/runs" in paths
    assert "/api/chat/runs/active" in paths
    assert "/api/chat/runs/{run_id}" in paths
    assert "/api/chat/runs/{run_id}/stream" in paths
    assert "/api/chat/runs/{run_id}/cancel" in paths
    assert paths.index("/api/chat/runs/active") < paths.index("/api/chat/runs/{run_id}")
