"""Pre-flight RAM/VRAM gate for tela video generation.

Mirrors ``services/comfy/capacity.py``: refuses to start a video job when the
host cannot safely hold it, failing closed on stale MQTT telemetry. tela needs
about 11 GB of VRAM on the RTX 3060 (``--vram-budget 11gb``), so llama-server,
Strata and ComfyUI must be unloaded/stopped first.
"""
import asyncio
import datetime
import os
import time

from utils.common import VRAM_TOTAL_GB

from services.comfy.capacity import (
    LLAMA_RAM_RECLAIM_GB,
    STRATA_RAM_RECLAIM_GB,
    FREE_VRAM_AFTER_UNLOAD_GB,
)

HOST_RAM_TOTAL_GB = float(os.environ.get("HOST_RAM_TOTAL_GB", "32"))
VIDEO_REQUIRED_RAM_GB = float(os.environ.get("VIDEO_REQUIRED_RAM_GB", "12"))
VIDEO_REQUIRED_VRAM_GB = float(os.environ.get("VIDEO_REQUIRED_VRAM_GB", "11"))
VIDEO_SYSTEM_RESERVE_RAM_GB = float(os.environ.get("VIDEO_SYSTEM_RESERVE_RAM_GB", "2"))
VIDEO_COMFY_RAM_RECLAIM_GB = float(os.environ.get("VIDEO_COMFY_RAM_RECLAIM_GB", "8"))
TELEMETRY_MAX_AGE_SECONDS = float(
    os.environ.get("VIDEO_TELEMETRY_MAX_AGE_SECONDS", "120")
)
TELEMETRY_WAIT_SECONDS = float(os.environ.get("VIDEO_TELEMETRY_WAIT_SECONDS", "5"))

ENFORCE = os.environ.get("VIDEO_CAPACITY_ENFORCE", "1").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
    "",
)


class VideoCapacityError(RuntimeError):
    """Raised when a video job cannot safely run on the host right now."""

    def __init__(self, report: dict):
        self.report = report
        super().__init__(report.get("reason") or "Insufficient resources for video generation.")


def _fmt_age(age: float | None) -> str:
    if age is None:
        return "never"
    return f"{age:.0f}s ago"


async def get_video_capacity_report(allow_unload: bool = True) -> dict:
    from services import docker_svc
    from services.chat_svc import _get_loaded_model, _get_loaded_strata_model
    from . import client as tela_client

    stats = docker_svc.get_system_stats()
    last_update = getattr(docker_svc, "last_mqtt_update_time", 0.0) or 0.0
    telemetry_age = (time.time() - last_update) if last_update else None

    ram_percent = float(stats.get("ram_percent") or 0.0)
    vram_percent = float(stats.get("vram_percent") or 0.0)
    ram_free_gb = round(HOST_RAM_TOTAL_GB * (100.0 - ram_percent) / 100.0, 1)
    vram_free_gb = round(VRAM_TOTAL_GB * (100.0 - vram_percent) / 100.0, 1)

    llama_model = await _get_loaded_model()
    strata_model = await _get_loaded_strata_model()
    comfy_running = bool(docker_svc.is_comfyui_running())

    blockers: list[dict] = []

    if telemetry_age is None or telemetry_age > TELEMETRY_MAX_AGE_SECONDS:
        blockers.append({
            "code": "telemetry_stale",
            "message": (
                f"Hardware telemetry is stale (last update: {_fmt_age(telemetry_age)}). "
                "Refusing to start video generation without a fresh RAM/VRAM reading."
            ),
        })
    elif ram_percent <= 0.0 and vram_percent <= 0.0:
        blockers.append({
            "code": "telemetry_missing",
            "message": "Hardware telemetry reports no RAM/VRAM values yet.",
        })

    tela_health: dict | None = None
    tela_error: str | None = None
    try:
        tela_health = await tela_client.health()
    except Exception as e:
        tela_error = str(e)
        blockers.append({
            "code": "tela_unreachable",
            "message": f"Video service (tela serve) is not reachable: {e}",
        })
    if tela_health is not None:
        if tela_health.get("ok") is False or tela_health.get("status") not in (None, "ok", "ready"):
            blockers.append({
                "code": "tela_not_ready",
                "message": (
                    "Video service (tela serve) is not ready: "
                    f"{tela_health.get('status') or tela_health.get('error') or 'unknown state'}"
                ),
            })

    reclaim_ram_gb = 0.0
    if allow_unload:
        if llama_model:
            reclaim_ram_gb += LLAMA_RAM_RECLAIM_GB
        if strata_model:
            reclaim_ram_gb += STRATA_RAM_RECLAIM_GB
        if comfy_running:
            reclaim_ram_gb += VIDEO_COMFY_RAM_RECLAIM_GB

    projected_ram_free_gb = round(ram_free_gb + reclaim_ram_gb, 1)
    projected_vram_free_gb = vram_free_gb
    if allow_unload and (llama_model or strata_model or comfy_running):
        projected_vram_free_gb = max(vram_free_gb, FREE_VRAM_AFTER_UNLOAD_GB)

    ram_needed_gb = round(VIDEO_REQUIRED_RAM_GB + VIDEO_SYSTEM_RESERVE_RAM_GB, 1)
    if projected_ram_free_gb + 1e-6 < ram_needed_gb:
        blockers.append({
            "code": "insufficient_ram",
            "message": (
                f"Not enough host RAM: {projected_ram_free_gb:.1f} GB would be free "
                f"after unloading the LLM/ComfyUI, but video generation needs "
                f"{ram_needed_gb:.1f} GB ({VIDEO_REQUIRED_RAM_GB:.0f} GB job + "
                f"{VIDEO_SYSTEM_RESERVE_RAM_GB:.0f} GB reserve)."
            ),
        })
    if projected_vram_free_gb + 1e-6 < VIDEO_REQUIRED_VRAM_GB:
        blockers.append({
            "code": "insufficient_vram",
            "message": (
                f"Not enough VRAM: {projected_vram_free_gb:.1f} GB would be free on "
                f"the RTX 3060, but video generation needs {VIDEO_REQUIRED_VRAM_GB:.1f} GB."
            ),
        })

    blocked = bool(blockers) and ENFORCE
    reason = ""
    if blocked:
        reason = "Cannot start video generation: " + " ".join(b["message"] for b in blockers)

    return {
        "ok": not blocked,
        "blocked": blocked,
        "enforced": ENFORCE,
        "service": "video",
        "reason": reason,
        "blockers": blockers,
        "required": {
            "ram_gb": VIDEO_REQUIRED_RAM_GB,
            "vram_gb": VIDEO_REQUIRED_VRAM_GB,
            "reserve_ram_gb": VIDEO_SYSTEM_RESERVE_RAM_GB,
            "ram_with_reserve_gb": ram_needed_gb,
        },
        "available": {
            "ram_free_gb": ram_free_gb,
            "ram_projected_free_gb": projected_ram_free_gb,
            "ram_reclaimable_gb": round(reclaim_ram_gb, 1),
            "vram_free_gb": vram_free_gb,
            "vram_projected_free_gb": round(projected_vram_free_gb, 1),
        },
        "telemetry": {
            "last_update_age_seconds": (
                round(telemetry_age, 1) if telemetry_age is not None else None
            ),
            "ram_percent": ram_percent,
            "vram_percent": vram_percent,
        },
        "loaded": {
            "llama_server": llama_model,
            "strata": strata_model,
        },
        "comfyui_running": comfy_running,
        "tela": tela_health or {"error": tela_error},
        "allow_unload": allow_unload,
        "checked_at": datetime.datetime.now(
            datetime.timezone.utc
        ).isoformat().replace("+00:00", "Z"),
    }


async def _wait_for_fresh_telemetry() -> None:
    deadline = time.monotonic() + max(0.0, TELEMETRY_WAIT_SECONDS)
    while time.monotonic() < deadline:
        from services import docker_svc

        last = getattr(docker_svc, "last_mqtt_update_time", 0.0) or 0.0
        if last and (time.time() - last) <= TELEMETRY_MAX_AGE_SECONDS:
            return
        await asyncio.sleep(0.5)


async def ensure_video_capacity(allow_unload: bool = True) -> dict:
    """Raise :class:`VideoCapacityError` unless video generation can run now."""
    await _wait_for_fresh_telemetry()
    report = await get_video_capacity_report(allow_unload=allow_unload)
    if report["blocked"]:
        raise VideoCapacityError(report)
    return report
