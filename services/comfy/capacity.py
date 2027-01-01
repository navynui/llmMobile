"""Pre-flight resource checks before ComfyUI is started for a generation job.

Why this exists
---------------
ComfyUI's heaviest workflows (Z-Image text encoder ~7.7 GB + Lumina2 ~11.7 GB,
plus its pinned-memory/RAM-cache budgets) need roughly 22 GB of host RAM and
~12 GB of VRAM. Strata (Qwen4-35B) locks a ~20 GB PLE table in RAM and holds
the single RTX 3060 12GB. On a 32 GB host the two together exhaust RAM; zram
(`zram-size = ram`) then swaps pages into RAM and the kernel livelocks in
reclaim instead of OOM-killing the hog (see the 2026-12-11 incident).

This module refuses to start / queue a ComfyUI job when the resources are not
actually available, and returns a structured report so the API, the MCP tools
and the UI can tell the caller *why*.

Tunables (all env-overridable)
------------------------------
HOST_RAM_TOTAL_GB                 total host RAM (default 32)
COMFY_REQUIRED_RAM_GB             host RAM a ComfyUI job needs (default 22)
COMFY_REQUIRED_VRAM_GB            VRAM a ComfyUI job needs (default 10)
SYSTEM_RESERVE_RAM_GB             headroom kept for the OS/zram (default 2)
COMFY_TELEMETRY_MAX_AGE_SECONDS   max age of MQTT stats before we fail closed (120)
COMFY_TELEMETRY_WAIT_SECONDS      grace wait for the first reading at startup (5)
COMFY_BLOCK_WHEN_LOADED           comma list of servers that must be unloaded
                                  first (`strata` by default; set empty to allow
                                  the worker to auto-unload them)
COMFY_LLAMA_RAM_RECLAIM_GB        RAM freed by unloading the llama-server model (8)
COMFY_STRATA_RAM_RECLAIM_GB       RAM freed by unloading Strata (20.3)
COMFY_FREE_VRAM_AFTER_UNLOAD_GB   VRAM assumed free after an unload (11)
COMFY_START_MIN_FREE_RAM_GB       free RAM required to boot the idle container (4)
COMFY_START_MIN_FREE_VRAM_GB      free VRAM required to boot the idle container (1)
COMFY_CAPACITY_ENFORCE            set 0/false to only report, never block
"""
import asyncio
import datetime
import os
import time

from utils.common import VRAM_TOTAL_GB

HOST_RAM_TOTAL_GB = float(os.environ.get("HOST_RAM_TOTAL_GB", "32"))
COMFY_REQUIRED_RAM_GB = float(os.environ.get("COMFY_REQUIRED_RAM_GB", "22"))
COMFY_REQUIRED_VRAM_GB = float(os.environ.get("COMFY_REQUIRED_VRAM_GB", "10"))
SYSTEM_RESERVE_RAM_GB = float(os.environ.get("SYSTEM_RESERVE_RAM_GB", "2"))
TELEMETRY_MAX_AGE_SECONDS = float(
    os.environ.get("COMFY_TELEMETRY_MAX_AGE_SECONDS", "120")
)
# On a fresh container start the MQTT cache is empty for a moment. Wait this
# long for the first reading before failing closed, so a legitimately restored
# queue is not cancelled just because the broker was a second late.
TELEMETRY_WAIT_SECONDS = float(os.environ.get("COMFY_TELEMETRY_WAIT_SECONDS", "5"))
LLAMA_RAM_RECLAIM_GB = float(os.environ.get("COMFY_LLAMA_RAM_RECLAIM_GB", "8"))
STRATA_RAM_RECLAIM_GB = float(
    os.environ.get("COMFY_STRATA_RAM_RECLAIM_GB", "20.3")
)
FREE_VRAM_AFTER_UNLOAD_GB = float(
    os.environ.get("COMFY_FREE_VRAM_AFTER_UNLOAD_GB", "11")
)
# A manual "start ComfyUI" only boots the idle container; it does not run a
# generation. Requiring the full job footprint there would block a harmless
# start whenever a llama-server model is resident.
START_MIN_FREE_RAM_GB = float(os.environ.get("COMFY_START_MIN_FREE_RAM_GB", "4"))
START_MIN_FREE_VRAM_GB = float(os.environ.get("COMFY_START_MIN_FREE_VRAM_GB", "1"))

BLOCK_WHEN_LOADED = [
    s.strip().lower()
    for s in os.environ.get("COMFY_BLOCK_WHEN_LOADED", "strata").split(",")
    if s.strip()
]

ENFORCE = os.environ.get("COMFY_CAPACITY_ENFORCE", "1").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
    "",
)


class CapacityError(RuntimeError):
    """Raised when ComfyUI cannot be started safely.

    Carries the full structured report on ``.report`` so callers can forward
    the exact reason to their own user instead of a generic failure.
    """

    def __init__(self, report: dict):
        self.report = report
        super().__init__(report.get("reason") or "Insufficient resources to start ComfyUI.")


def _fmt_age(age: float | None) -> str:
    if age is None:
        return "never"
    return f"{age:.0f}s ago"


async def get_capacity_report(
    allow_unload: bool = True,
    required_ram_gb: float | None = None,
    required_vram_gb: float | None = None,
) -> dict:
    """Return a structured snapshot of whether ComfyUI can run right now.

    Args:
        allow_unload: when True (the queue-worker path), models that llm-mobile
            will unload before generation are counted as reclaimable RAM/VRAM.
            When False (manual "start ComfyUI" while keeping the LLM), only
            currently free resources count.
        required_ram_gb / required_vram_gb: override the job footprint (used by
            the manual-start path, which only boots the idle container).

    When the ComfyUI container is already running, a new job reuses the model
    set it has resident, so the full job footprint is not required again. The
    RAM/VRAM projection is skipped in that case (a small free-RAM floor is
    still enforced); the Strata and telemetry blockers always apply.
    """
    req_ram_gb = (
        COMFY_REQUIRED_RAM_GB if required_ram_gb is None else float(required_ram_gb)
    )
    req_vram_gb = (
        COMFY_REQUIRED_VRAM_GB if required_vram_gb is None else float(required_vram_gb)
    )
    # Imported lazily so this module never creates an import cycle at startup.
    from services import docker_svc
    from services.chat_svc import _get_loaded_model, _get_loaded_strata_model

    stats = docker_svc.get_system_stats()
    last_update = getattr(docker_svc, "last_mqtt_update_time", 0.0) or 0.0
    telemetry_age = (time.time() - last_update) if last_update else None

    ram_percent = float(stats.get("ram_percent") or 0.0)
    vram_percent = float(stats.get("vram_percent") or 0.0)

    ram_free_gb = round(HOST_RAM_TOTAL_GB * (100.0 - ram_percent) / 100.0, 1)
    vram_free_gb = round(VRAM_TOTAL_GB * (100.0 - vram_percent) / 100.0, 1)

    llama_model = await _get_loaded_model()
    strata_model = await _get_loaded_strata_model()
    comfy_running = docker_svc.is_comfyui_running()

    blockers: list[dict] = []

    # Telemetry gate — fail closed, because guessing free RAM is how the box
    # died last time. A 0.0 reading is treated the same as a missing one.
    if telemetry_age is None or telemetry_age > TELEMETRY_MAX_AGE_SECONDS:
        blockers.append({
            "code": "telemetry_stale",
            "message": (
                "Hardware telemetry is stale (last update: "
                f"{_fmt_age(telemetry_age)}). Refusing to start ComfyUI without a "
                "fresh RAM/VRAM reading."
            ),
        })
    elif ram_percent <= 0.0 and vram_percent <= 0.0:
        blockers.append({
            "code": "telemetry_missing",
            "message": "Hardware telemetry reports no RAM/VRAM values yet.",
        })

    # A tela video job owns the RTX 3060 (~11 GB) while queued/running.
    try:
        from .queue_state import is_video_active

        video_active = is_video_active()
    except Exception:
        video_active = False
    if video_active:
        blockers.append({
            "code": "video_job_active",
            "message": (
                "A video generation job is queued or running and needs the full "
                "RTX 3060 (~11 GB VRAM). Wait for the video queue to finish before "
                "starting ComfyUI."
            ),
        })

    # The incident combo: Strata holds the GPU and ~20 GB of RAM.
    if "strata" in BLOCK_WHEN_LOADED and strata_model:
        blockers.append({
            "code": "strata_loaded",
            "message": (
                f"Strata is holding the RTX 3060 with '{strata_model}' loaded "
                f"(RAM {ram_percent:.1f}%, VRAM {vram_percent:.1f}%). Unload Strata "
                "first (Server tab → Strata → Unload) and retry."
            ),
        })

    # What the worker will free before generation starts (swap_vram_for_generation).
    reclaim_ram_gb = 0.0
    if allow_unload:
        if llama_model:
            reclaim_ram_gb += LLAMA_RAM_RECLAIM_GB
        if strata_model:
            reclaim_ram_gb += STRATA_RAM_RECLAIM_GB

    projected_ram_free_gb = round(ram_free_gb + reclaim_ram_gb, 1)
    projected_vram_free_gb = vram_free_gb
    if allow_unload and (llama_model or strata_model):
        # Both unload paths release essentially the whole RTX 3060.
        projected_vram_free_gb = max(vram_free_gb, FREE_VRAM_AFTER_UNLOAD_GB)

    ram_needed_gb = round(req_ram_gb + SYSTEM_RESERVE_RAM_GB, 1)
    if comfy_running:
        # ComfyUI is already up and holds its model set. A follow-up job reuses
        # that resident footprint instead of allocating a second copy, so the
        # full job requirement would be double-counted. Keep a small floor so
        # we never submit into an already-thrashing host.
        if ram_free_gb + 1e-6 < SYSTEM_RESERVE_RAM_GB:
            blockers.append({
                "code": "insufficient_free_ram",
                "message": (
                    f"Not enough free host RAM even for ComfyUI's reserve: "
                    f"{ram_free_gb:.1f} GB free, need {SYSTEM_RESERVE_RAM_GB:.0f} GB "
                    "while the container is already running."
                ),
            })
    else:
        if projected_ram_free_gb + 1e-6 < ram_needed_gb:
            blockers.append({
                "code": "insufficient_ram",
                "message": (
                    f"Not enough host RAM: {projected_ram_free_gb:.1f} GB would be free "
                    f"after unloading the LLM, but a ComfyUI job needs "
                    f"{ram_needed_gb:.1f} GB ({req_ram_gb:.0f} GB job + "
                    f"{SYSTEM_RESERVE_RAM_GB:.0f} GB reserve)."
                ),
            })

        if projected_vram_free_gb + 1e-6 < req_vram_gb:
            blockers.append({
                "code": "insufficient_vram",
                "message": (
                    f"Not enough VRAM: {projected_vram_free_gb:.1f} GB would be free on "
                    f"the RTX 3060, but a ComfyUI job needs "
                    f"{req_vram_gb:.1f} GB."
                ),
            })

    blocked = bool(blockers) and ENFORCE
    reason = ""
    if blocked:
        reason = "Cannot start ComfyUI: " + " ".join(b["message"] for b in blockers)

    return {
        "ok": not blocked,
        "blocked": blocked,
        "enforced": ENFORCE,
        "reason": reason,
        "blockers": blockers,
        "required": {
            "ram_gb": req_ram_gb,
            "vram_gb": req_vram_gb,
            "reserve_ram_gb": SYSTEM_RESERVE_RAM_GB,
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
        "video_job_active": video_active,
        "allow_unload": allow_unload,
        "checked_at": datetime.datetime.now(
            datetime.timezone.utc
        ).isoformat().replace("+00:00", "Z"),
    }


async def _wait_for_fresh_telemetry() -> None:
    """Give the MQTT cache a moment to populate before failing closed."""
    deadline = time.monotonic() + max(0.0, TELEMETRY_WAIT_SECONDS)
    while time.monotonic() < deadline:
        from services import docker_svc

        last = getattr(docker_svc, "last_mqtt_update_time", 0.0) or 0.0
        if last and (time.time() - last) <= TELEMETRY_MAX_AGE_SECONDS:
            return
        await asyncio.sleep(0.5)


async def ensure_capacity(
    allow_unload: bool = True,
    required_ram_gb: float | None = None,
    required_vram_gb: float | None = None,
) -> dict:
    """Raise :class:`CapacityError` unless ComfyUI can safely start.

    A stale/missing telemetry reading is retried for
    ``TELEMETRY_WAIT_SECONDS`` before it is treated as a hard failure, so the
    first job after a container start does not get cancelled just because the
    MQTT cache has not been populated yet.
    """
    await _wait_for_fresh_telemetry()
    report = await get_capacity_report(
        allow_unload=allow_unload,
        required_ram_gb=required_ram_gb,
        required_vram_gb=required_vram_gb,
    )
    if report["blocked"]:
        raise CapacityError(report)
    return report
