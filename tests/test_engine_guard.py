"""Tests for the engine-pair mutual exclusion guard (llama-server <-> Strata).

The two inference engines share the single RTX 3060 12 GB and 32 GB of RAM;
only one may hold weights at a time. ``services/engine_guard.py`` refuses a
load on one engine while the other has a model resident.
"""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

import services.engine_guard as guard


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch):
    monkeypatch.delenv("ENGINE_EXCLUSION_ENFORCE", raising=False)
    # Fail closed on stray probes: both engines report "no model" by default.
    monkeypatch.setattr(guard, "llama_model_loaded_sync", lambda: None, raising=True)
    monkeypatch.setattr(guard, "strata_model_loaded_sync", lambda: None, raising=True)
    monkeypatch.setattr(
        guard, "llama_model_loaded", AsyncMock(return_value=None), raising=True
    )
    monkeypatch.setattr(
        guard, "strata_model_loaded", AsyncMock(return_value=None), raising=True
    )
    yield


# ── /models status parsing ──────────────────────────────────────────────────

def test_parse_loaded_dict_status():
    data = {"data": [
        {"id": "a.gguf", "status": {"value": "unloaded"}},
        {"id": "b.gguf", "status": {"value": "loaded"}},
    ]}
    assert guard._parse_loaded(data) == "b.gguf"


def test_parse_loaded_bare_string_status():
    data = {"data": [{"id": "a.gguf", "status": "loaded"}]}
    assert guard._parse_loaded(data) == "a.gguf"


def test_parse_loaded_none_when_all_unloaded():
    data = {"data": [{"id": "a.gguf", "status": {"value": "unloaded"}}]}
    assert guard._parse_loaded(data) is None


def test_parse_loaded_garbage():
    assert guard._parse_loaded(None) is None
    assert guard._parse_loaded({"data": None}) is None


# ── guard_llama_load (explicit loads: container start/restart, /models/load) ──

def test_llama_load_allowed_when_strata_idle():
    guard.guard_llama_load("start")  # no raise


def test_llama_load_refused_when_strata_resident(monkeypatch):
    monkeypatch.setattr(
        guard, "strata_model_loaded_sync",
        lambda: "swift-qwen4-35b-a3b-gsq-rco-iq3_xxs", raising=True,
    )
    with pytest.raises(HTTPException) as ei:
        guard.guard_llama_load("start")
    assert ei.value.status_code == 409
    assert "Strata has 'swift-qwen4-35b-a3b-gsq-rco-iq3_xxs' resident" in str(ei.value.detail)
    assert "Cannot start on llama-server" in str(ei.value.detail)


def test_llama_load_kill_switch(monkeypatch):
    monkeypatch.setenv("ENGINE_EXCLUSION_ENFORCE", "0")
    monkeypatch.setattr(
        guard, "strata_model_loaded_sync",
        lambda: "swift-qwen4-35b-a3b-gsq-rco-iq3_xxs", raising=True,
    )
    guard.guard_llama_load("start")  # no raise


# ── guard_llama_chat (lazy-load trigger) ────────────────────────────────────

def test_llama_chat_allowed_when_strata_idle():
    asyncio.run(guard.guard_llama_chat())  # no raise


def test_llama_chat_allowed_when_llama_already_resident(monkeypatch):
    # Chatting with an already-loaded llama model adds no footprint, even
    # while Strata holds a model (the collision state itself is not our job).
    monkeypatch.setattr(
        guard, "llama_model_loaded", AsyncMock(return_value="gemma.gguf"), raising=True
    )
    monkeypatch.setattr(
        guard, "strata_model_loaded", AsyncMock(return_value="qwen4"), raising=True
    )
    asyncio.run(guard.guard_llama_chat())  # no raise


def test_llama_chat_refused_when_strata_resident(monkeypatch):
    monkeypatch.setattr(
        guard, "strata_model_loaded", AsyncMock(return_value="qwen4"), raising=True
    )
    with pytest.raises(HTTPException) as ei:
        asyncio.run(guard.guard_llama_chat())
    assert ei.value.status_code == 409
    assert "Cannot chat with on llama-server" in str(ei.value.detail)


# ── guard_other_engine_for_benchmark ────────────────────────────────────────

def test_benchmark_primary_refused_when_strata_resident(monkeypatch):
    monkeypatch.setattr(
        guard, "strata_model_loaded", AsyncMock(return_value="qwen4"), raising=True
    )
    with pytest.raises(HTTPException) as ei:
        asyncio.run(guard.guard_other_engine_for_benchmark("primary"))
    assert ei.value.status_code == 409
    assert "benchmark" in str(ei.value.detail)


def test_benchmark_strata_refused_when_llama_resident(monkeypatch):
    monkeypatch.setattr(
        guard, "llama_model_loaded", AsyncMock(return_value="gemma.gguf"), raising=True
    )
    with pytest.raises(HTTPException) as ei:
        asyncio.run(guard.guard_other_engine_for_benchmark("strata"))
    assert ei.value.status_code == 409


def test_benchmark_allowed_when_both_idle():
    asyncio.run(guard.guard_other_engine_for_benchmark("primary"))  # no raise
    asyncio.run(guard.guard_other_engine_for_benchmark("strata"))  # no raise