"""Tests for the Strata load guard (the mirror of the ComfyUI capacity gate)."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

import services.comfy.queue_state as qstate
import services.strata_guard as guard


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch):
    monkeypatch.delenv("STRATA_BLOCK_DURING_GENERATION", raising=False)
    monkeypatch.delenv("ENGINE_EXCLUSION_ENFORCE", raising=False)
    monkeypatch.setattr(qstate, "_queue_running", False)
    monkeypatch.setattr(qstate, "_gen_queue", [])
    # Never touch the real Docker daemon in unit tests.
    monkeypatch.setattr(
        "services.docker_svc.is_comfyui_running", lambda: False, raising=True
    )
    # Never probe the real llama-server over HTTP in unit tests.
    monkeypatch.setattr(
        "services.engine_guard.llama_model_loaded_sync", lambda: None, raising=True
    )
    monkeypatch.setattr(
        "services.engine_guard.llama_model_loaded",
        AsyncMock(return_value=None),
        raising=True,
    )
    yield


def _detail(exc: HTTPException) -> str:
    return str(exc.detail)


def test_idle_host_allows_load():
    guard.guard_strata_load("load")  # no raise


def test_active_queue_blocks_load():
    qstate.set_queue_running(True)
    with pytest.raises(HTTPException) as ei:
        guard.guard_strata_load("load")
    assert ei.value.status_code == 409
    assert "ComfyUI is generating" in _detail(ei.value)


def test_queued_item_blocks_load():
    qstate.get_gen_queue().append({"status": "queued"})
    with pytest.raises(HTTPException) as ei:
        guard.guard_strata_load("start")
    assert ei.value.status_code == 409
    assert "1 queued" in _detail(ei.value)


def test_running_item_blocks_load():
    qstate.get_gen_queue().append({"status": "running"})
    with pytest.raises(HTTPException) as ei:
        guard.guard_strata_load("restart")
    assert ei.value.status_code == 409
    assert "1 running" in _detail(ei.value)


def test_comfy_container_up_blocks_load(monkeypatch):
    monkeypatch.setattr(
        "services.docker_svc.is_comfyui_running", lambda: True, raising=True
    )
    with pytest.raises(HTTPException) as ei:
        guard.guard_strata_load("load")
    assert ei.value.status_code == 409
    assert "container is still running" in _detail(ei.value)


def test_finished_items_do_not_block():
    qstate.get_gen_queue().extend(
        [{"status": "error"}, {"status": "completed"}, {"status": "cancelled"}]
    )
    guard.guard_strata_load("load")  # no raise


def test_env_kill_switch(monkeypatch):
    monkeypatch.setenv("STRATA_BLOCK_DURING_GENERATION", "0")
    qstate.set_queue_running(True)
    guard.guard_strata_load("load")  # no raise


def test_chat_blocked_when_weights_would_load(monkeypatch):
    monkeypatch.setattr(
        "services.docker_svc.is_comfyui_running", lambda: True, raising=True
    )
    with patch(
        "services.chat_svc._get_loaded_strata_model",
        new=AsyncMock(return_value=None),
    ):
        with pytest.raises(HTTPException) as ei:
            asyncio.run(guard.guard_strata_chat())
    assert ei.value.status_code == 409
    assert "Cannot chat with Strata" in _detail(ei.value)


def test_chat_allowed_when_strata_already_loaded(monkeypatch):
    monkeypatch.setattr(
        "services.docker_svc.is_comfyui_running", lambda: True, raising=True
    )
    with patch(
        "services.chat_svc._get_loaded_strata_model",
        new=AsyncMock(return_value="qwen4-35b-a3b-gsq-rco-iq3_xxs"),
    ):
        asyncio.run(guard.guard_strata_chat())  # no raise


def test_chat_allowed_on_idle_host():
    with patch(
        "services.chat_svc._get_loaded_strata_model",
        new=AsyncMock(return_value=None),
    ) as loaded:
        asyncio.run(guard.guard_strata_chat())
    # llama-server is not resident (fixture stub), so the ComfyUI fast path
    # returns before Strata's state is ever queried.
    loaded.assert_not_awaited()


def test_chat_blocked_when_llama_server_resident(monkeypatch):
    # Engine-pair guard: llama-server holds a model, Strata is unloaded —
    # a chat would load the second engine and must be refused (409), even
    # with ComfyUI completely idle.
    monkeypatch.setattr(
        "services.engine_guard.llama_model_loaded",
        AsyncMock(return_value="gemma-4-12B-it-qat-UD-Q4_K_XL.gguf"),
        raising=True,
    )
    with patch(
        "services.chat_svc._get_loaded_strata_model",
        new=AsyncMock(return_value=None),
    ):
        with pytest.raises(HTTPException) as ei:
            asyncio.run(guard.guard_strata_chat())
    assert ei.value.status_code == 409
    assert "llama-server has 'gemma-4-12B-it-qat-UD-Q4_K_XL.gguf' resident" in _detail(ei.value)


def test_chat_allowed_when_strata_already_loaded_and_llama_resident(monkeypatch):
    # Both engines resident is the collision state; chatting with the one
    # already loaded adds no footprint, so it stays allowed.
    monkeypatch.setattr(
        "services.engine_guard.llama_model_loaded",
        AsyncMock(return_value="some-model.gguf"),
        raising=True,
    )
    with patch(
        "services.chat_svc._get_loaded_strata_model",
        new=AsyncMock(return_value="qwen4-35b-a3b-gsq-rco-iq3_xxs"),
    ):
        asyncio.run(guard.guard_strata_chat())  # no raise


def test_load_blocked_when_llama_server_resident(monkeypatch):
    monkeypatch.setattr(
        "services.engine_guard.llama_model_loaded_sync",
        lambda: "Muse-Glimmer-1.5-30B-GSQ-RCO-IQ3_XXS.gguf",
        raising=True,
    )
    with pytest.raises(HTTPException) as ei:
        guard.guard_strata_load("load")
    assert ei.value.status_code == 409
    assert "llama-server has 'Muse-Glimmer-1.5-30B-GSQ-RCO-IQ3_XXS.gguf' resident" in _detail(ei.value)


def test_explicit_load_refuses_before_http(monkeypatch):
    from models.requests import ModelActionRequest
    from services.model_svc import proxy_llm_strata_load

    qstate.set_queue_running(True)
    with patch("httpx.AsyncClient.post", new=AsyncMock()) as post:
        with pytest.raises(HTTPException) as ei:
            asyncio.run(proxy_llm_strata_load(ModelActionRequest(model="qwen4")))
    assert ei.value.status_code == 409
    post.assert_not_awaited()
