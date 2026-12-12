"""Tests for services/comfy/capacity.py — ComfyUI pre-flight RAM/VRAM gate."""
import asyncio
import time
from unittest.mock import patch, AsyncMock

import pytest

import services.comfy.capacity as cap


def _stats(ram: float, vram: float) -> dict:
    return {"ram_percent": ram, "vram_percent": vram}


def _report(
    ram: float,
    vram: float,
    *,
    llama: str | None = None,
    strata: str | None = None,
    allow_unload: bool = True,
    age: float = 1.0,
    comfy_running: bool = False,
) -> dict:
    async def _run() -> dict:
        with patch(
            "services.docker_svc.get_system_stats", return_value=_stats(ram, vram)
        ), patch(
            "services.docker_svc.last_mqtt_update_time", time.time() - age
        ), patch(
            "services.docker_svc.is_comfyui_running", return_value=comfy_running
        ), patch(
            "services.chat_svc._get_loaded_model", AsyncMock(return_value=llama)
        ), patch(
            "services.chat_svc._get_loaded_strata_model", AsyncMock(return_value=strata)
        ):
            return await cap.get_capacity_report(allow_unload=allow_unload)

    return asyncio.run(_run())


def _codes(report: dict) -> set[str]:
    return {b["code"] for b in report["blockers"]}


def test_idle_host_passes():
    report = _report(20.0, 10.0)
    assert report["blocked"] is False
    assert report["ok"] is True
    assert report["blockers"] == []
    assert report["reason"] == ""


def test_strata_loaded_blocks():
    report = _report(75.0, 85.0, strata="qwen4-35b-a3b-compact")
    assert report["blocked"] is True
    assert "strata_loaded" in _codes(report)
    assert "Strata" in report["reason"]
    assert "qwen4-35b-a3b-compact" in report["reason"]


def test_insufficient_ram_blocks():
    # 32 GB * 10% free = 3.2 GB, no reclaimable models.
    report = _report(90.0, 5.0)
    assert report["blocked"] is True
    assert "insufficient_ram" in _codes(report)
    assert "RAM" in report["reason"]


def test_insufficient_vram_blocks():
    report = _report(20.0, 90.0)
    assert report["blocked"] is True
    assert "insufficient_vram" in _codes(report)


def test_running_comfyui_does_not_double_count_footprint():
    # ComfyUI holds its models: 85% RAM / 90% VRAM used is the resident set, not
    # a reason to refuse the next job. This is the live follow-up case.
    report = _report(85.0, 90.0, comfy_running=True)
    assert report["blocked"] is False
    assert report["comfyui_running"] is True
    assert report["blockers"] == []


def test_running_comfyui_still_needs_the_ram_reserve():
    # 99.5% of 32 GB = ~0.16 GB free, below the 2 GB reserve floor.
    report = _report(99.5, 50.0, comfy_running=True)
    assert report["blocked"] is True
    assert "insufficient_free_ram" in _codes(report)


def test_running_comfyui_does_not_hide_strata():
    report = _report(85.0, 90.0, strata="qwen4-35b-a3b-compact", comfy_running=True)
    assert report["blocked"] is True
    assert "strata_loaded" in _codes(report)


def test_llama_model_is_reclaimable():
    # 16 GB free + 8 GB reclaimable = 24 GB, exactly the gate.
    report = _report(50.0, 85.0, llama="qwen3-14b")
    assert report["blocked"] is False
    assert report["available"]["ram_projected_free_gb"] == pytest.approx(24.0)
    assert report["available"]["vram_projected_free_gb"] == pytest.approx(15.0)


def test_llama_model_not_reclaimable_when_unload_forbidden():
    # Manual start keeps the model resident, so the 8 GB does not count.
    report = _report(50.0, 85.0, llama="qwen3-14b", allow_unload=False)
    assert report["blocked"] is True
    assert "insufficient_ram" in _codes(report)


def test_manual_start_uses_small_idle_footprint():
    # A resident llama model makes the full 22 GB job gate fail with no
    # reclaim, but booting the idle container should still be allowed.
    def _run():
        async def _inner():
            with patch(
                "services.docker_svc.get_system_stats",
                return_value=_stats(30.0, 50.0),
            ), patch(
                "services.docker_svc.last_mqtt_update_time", time.time()
            ), patch(
                "services.docker_svc.is_comfyui_running", return_value=False
            ), patch(
                "services.chat_svc._get_loaded_model",
                AsyncMock(return_value="qwen3-14b"),
            ), patch(
                "services.chat_svc._get_loaded_strata_model",
                AsyncMock(return_value=None),
            ):
                full = await cap.get_capacity_report(allow_unload=False)
                idle = await cap.get_capacity_report(
                    allow_unload=False,
                    required_ram_gb=cap.START_MIN_FREE_RAM_GB,
                    required_vram_gb=cap.START_MIN_FREE_VRAM_GB,
                )
                return full, idle

        return asyncio.run(_inner())

    full, idle = _run()
    assert full["blocked"] is True
    assert "insufficient_ram" in _codes(full)
    assert idle["blocked"] is False


def test_stale_telemetry_fails_closed():
    report = _report(20.0, 10.0, age=9999)
    assert report["blocked"] is True
    assert "telemetry_stale" in _codes(report)


def test_enforce_off_reports_but_does_not_block():
    with patch.object(cap, "ENFORCE", False):
        report = _report(75.0, 85.0, strata="qwen4-35b-a3b-compact")
    assert report["enforced"] is False
    assert "strata_loaded" in _codes(report)
    assert report["blocked"] is False
    assert report["ok"] is True


def test_ensure_capacity_raises_with_report():
    async def _run():
        with patch(
            "services.docker_svc.get_system_stats", return_value=_stats(75.0, 85.0)
        ), patch(
            "services.docker_svc.last_mqtt_update_time", time.time()
        ), patch(
            "services.docker_svc.is_comfyui_running", return_value=False
        ), patch(
            "services.chat_svc._get_loaded_model", AsyncMock(return_value=None)
        ), patch(
            "services.chat_svc._get_loaded_strata_model",
            AsyncMock(return_value="qwen4-35b-a3b-compact"),
        ):
            with pytest.raises(cap.CapacityError) as excinfo:
                await cap.ensure_capacity()
            return excinfo.value.report

    report = asyncio.run(_run())
    assert report["blocked"] is True
    assert "strata_loaded" in _codes(report)
