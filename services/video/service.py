"""Video generation service backed by host ``tela serve``.

Handles input validation, frame/duration calculations, output naming
(``video-0001.mp4`` … ``video-9999.mp4`` with wrap-around), first-frame upload
handling, sidecar metadata, and the render/poll/download pipeline.
"""
import asyncio
import base64
import datetime
import inspect
import json
import mimetypes
import os
import re
import shutil
import threading
import time
import uuid

from utils.common import IMAGE_GEN_OUTPUT, safe_join

from . import client as tela_client
from .client import TelaError

VIDEO_MODEL = "tela-video"
VIDEO_FPS = 24
VIDEO_DEFAULT_DURATION = 5.0
VIDEO_MIN_DURATION = 1.0
VIDEO_MAX_DURATION = 10.0
VIDEO_DEFAULT_STEPS = 8
VIDEO_MIN_STEPS = 1
VIDEO_MAX_STEPS = 50
# Quality mode: un-distilled base checkpoint (real CFG/negative-prompt steering),
# no turbo fold. The default preset's folded checkpoint carries the distilled
# schedule, so switching `model` also opts out of it (preset auto-resolve rule).
VIDEO_QUALITY_CHECKPOINT = "minimax_h3_ref2va_pruned_int8_convrot.safetensors"
VIDEO_DEFAULT_CFG = 3.5
VIDEO_MIN_CFG = 1.0
VIDEO_MAX_CFG = 6.0
VIDEO_RESOLUTIONS = [
    "736x1280",   # portrait max
    "1280x736",   # landscape max
    "1024x1024",  # square max
    "480x832",
    "832x480",
    "512x512",
]
VIDEO_UPLOAD_DIR = ".video_uploads"
MAX_FIRST_FRAME_BYTES = 25 * 1024 * 1024  # 25 MiB
MAX_OUTPUT_INDEX = 9999

_POLL_INTERVAL = float(os.environ.get("TELA_POLL_INTERVAL_SECONDS", "1.5"))
_JOB_TIMEOUT = float(os.environ.get("TELA_JOB_TIMEOUT_SECONDS", "3600"))

_VIDEO_NAME_RE = re.compile(r"^video-(\d{4})\.(mp4|json)$")
_output_lock = threading.Lock()


class VideoCancelled(Exception):
    """Raised when an in-flight video job was cancelled by the user."""


# ───────────────────────────────────────────────
# Validation / normalization helpers
# ───────────────────────────────────────────────
def compute_frames(duration_seconds: float, fps: int = VIDEO_FPS) -> int:
    """Clamp the duration to [1, 10] s and return ``round(seconds * fps)``."""
    try:
        seconds = float(duration_seconds)
    except (TypeError, ValueError):
        seconds = VIDEO_DEFAULT_DURATION
    if seconds != seconds:  # NaN
        seconds = VIDEO_DEFAULT_DURATION
    seconds = max(VIDEO_MIN_DURATION, min(VIDEO_MAX_DURATION, seconds))
    return max(1, int(round(seconds * fps)))


def normalize_duration(duration_seconds) -> float:
    try:
        seconds = float(duration_seconds)
    except (TypeError, ValueError):
        seconds = VIDEO_DEFAULT_DURATION
    if seconds != seconds:
        seconds = VIDEO_DEFAULT_DURATION
    seconds = max(VIDEO_MIN_DURATION, min(VIDEO_MAX_DURATION, seconds))
    return round(seconds, 2)


def normalize_steps(steps) -> int:
    try:
        value = int(steps)
    except (TypeError, ValueError):
        value = VIDEO_DEFAULT_STEPS
    return max(VIDEO_MIN_STEPS, min(VIDEO_MAX_STEPS, value))


def normalize_cfg(cfg) -> float:
    """Clamp CFG to [1.0, 6.0]; invalid/missing falls back to the default."""
    try:
        value = float(cfg)
    except (TypeError, ValueError):
        value = VIDEO_DEFAULT_CFG
    if value != value:  # NaN
        value = VIDEO_DEFAULT_CFG
    return max(VIDEO_MIN_CFG, min(VIDEO_MAX_CFG, value))


def normalize_resolution(resolution: str | None) -> str:
    value = (resolution or "").strip().lower()
    if value not in VIDEO_RESOLUTIONS:
        raise ValueError(
            f"Unsupported resolution '{resolution}'. Allowed: {', '.join(VIDEO_RESOLUTIONS)}"
        )
    return value


def parse_resolution(resolution: str) -> tuple[int, int]:
    value = normalize_resolution(resolution)
    w, h = value.split("x")
    return int(w), int(h)


def parse_bool(value, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    s = str(value).strip().lower()
    if s in ("1", "true", "yes", "on", "generate", "audio"):
        return True
    if s in ("0", "false", "no", "off", "none", ""):
        return False
    return default


def normalize_audio(audio) -> bool:
    return parse_bool(audio, True)


def audio_mode(audio) -> str:
    return "generate" if normalize_audio(audio) else "none"


# ───────────────────────────────────────────────
# Output naming (video-0001.mp4 … video-9999.mp4, wrap-around)
# ───────────────────────────────────────────────
def _scan_video_numbers(output_dir: str) -> set[int]:
    numbers: set[int] = set()
    if os.path.isdir(output_dir):
        for name in os.listdir(output_dir):
            m = _VIDEO_NAME_RE.match(name)
            if m:
                numbers.add(int(m.group(1)))
    return numbers


def reserve_video_filename(output_dir: str | None = None) -> tuple[int, str]:
    """Pick the next free ``video-NNNN.mp4`` name.

    Starts at 0001, increments past the highest existing number, and wraps
    around after 9999 to the first unused slot in 0001..9999 (raises only if
    every slot is occupied).
    """
    out_dir = output_dir or IMAGE_GEN_OUTPUT
    os.makedirs(out_dir, exist_ok=True)
    with _output_lock:
        used = _scan_video_numbers(out_dir)
        if not used:
            number = 1
        else:
            candidate = max(used) + 1
            if candidate <= MAX_OUTPUT_INDEX:
                number = candidate
            else:
                number = 0
                for i in range(1, MAX_OUTPUT_INDEX + 1):
                    if i not in used:
                        number = i
                        break
                if number == 0:
                    raise RuntimeError(
                        f"No free video output filename slots (video-0001..video-{MAX_OUTPUT_INDEX:04d} all exist)."
                    )
        return number, f"video-{number:04d}.mp4"


# ───────────────────────────────────────────────
# First-frame uploads
# ───────────────────────────────────────────────
_ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}


def upload_dir() -> str:
    path = os.path.join(IMAGE_GEN_OUTPUT, VIDEO_UPLOAD_DIR)
    os.makedirs(path, exist_ok=True)
    return path


def save_first_frame_upload(filename: str | None, data: bytes, content_type: str | None = None) -> str:
    """Persist an uploaded first-frame image; returns its path relative to output dir."""
    if not data:
        raise ValueError("First-frame image is empty.")
    if len(data) > MAX_FIRST_FRAME_BYTES:
        raise ValueError(
            f"First-frame image is too large ({len(data)} bytes; max {MAX_FIRST_FRAME_BYTES})."
        )
    orig = os.path.basename(filename or "first_frame")
    ext = os.path.splitext(orig)[1].lower()
    if ext not in _ALLOWED_IMAGE_EXTS:
        guessed = mimetypes.guess_extension((content_type or "").split(";")[0].strip()) or ""
        ext = guessed.lower() if guessed.lower() in _ALLOWED_IMAGE_EXTS else ".png"
    stored = f"frame-{uuid.uuid4().hex[:12]}{ext}"
    rel = f"{VIDEO_UPLOAD_DIR}/{stored}"
    abs_path = os.path.join(IMAGE_GEN_OUTPUT, VIDEO_UPLOAD_DIR, stored)
    os.makedirs(os.path.dirname(abs_path), exist_ok=True)
    tmp = abs_path + ".part"
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, abs_path)
    return rel


def resolve_upload(rel_path: str | None) -> str | None:
    """Resolve a stored queue-item upload path inside IMAGE_GEN_OUTPUT."""
    if not rel_path:
        return None
    try:
        path = safe_join(IMAGE_GEN_OUTPUT, rel_path)
    except Exception:
        return None
    return path if os.path.isfile(path) else None


def file_to_data_uri(path: str) -> str:
    mime = mimetypes.guess_type(path)[0] or "image/png"
    with open(path, "rb") as f:
        data = f.read()
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


# ───────────────────────────────────────────────
# Sidecar metadata
# ───────────────────────────────────────────────
def write_video_sidecar(base: str, metadata: dict, output_dir: str | None = None) -> str:
    out_dir = output_dir or IMAGE_GEN_OUTPUT
    sidecar_path = os.path.join(out_dir, f"{base}.json")
    tmp = sidecar_path + ".part"
    with open(tmp, "w") as f:
        json.dump(metadata, f, indent=2)
    os.replace(tmp, sidecar_path)
    return sidecar_path


def _normalize_progress(raw) -> float | None:
    """tela reports an integer percentage (0..100); accept a 0..1 fraction too."""
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if value != value:
        return None
    if value < 0:
        return 0.0
    # tela serve reports whole percentage points (1 == 1%). Very small values
    # could be fractions; treat <=100 as percent.
    value = value / 100.0
    return max(0.0, min(1.0, value))


async def _maybe_await(value):
    if inspect.isawaitable(value):
        return await value
    return value


# ───────────────────────────────────────────────
# Render pipeline
# ───────────────────────────────────────────────
async def run_video_job(
    item: dict,
    *,
    on_progress=None,
    is_cancelled=None,
    poll_interval: float | None = None,
    timeout_seconds: float | None = None,
    output_dir: str | None = None,
) -> dict:
    """Submit one queue item to tela, poll it, download the MP4 and write sidecar.

    Returns the saved-file metadata dict. Raises :class:`VideoCancelled` when
    cancelled and :class:`TelaError`/``RuntimeError`` on failure.
    """
    out_dir = output_dir or IMAGE_GEN_OUTPUT
    os.makedirs(out_dir, exist_ok=True)

    prompt = (item.get("prompt") or "").strip()
    if not prompt:
        raise ValueError("Video prompt is empty.")
    resolution = normalize_resolution(item.get("resolution"))
    width, height = parse_resolution(resolution)
    duration = normalize_duration(item.get("duration_seconds", VIDEO_DEFAULT_DURATION))
    frames = int(item.get("frames") or compute_frames(duration))
    frames = max(1, min(compute_frames(VIDEO_MAX_DURATION), frames))
    steps = normalize_steps(item.get("steps", VIDEO_DEFAULT_STEPS))
    audio = audio_mode(item.get("audio", True))
    negative_prompt = (item.get("negative_prompt") or "").strip()
    quality_mode = parse_bool(item.get("quality_mode"), False)
    cfg_value = normalize_cfg(item.get("cfg")) if quality_mode else None
    checkpoint = VIDEO_QUALITY_CHECKPOINT if quality_mode else None
    poll = _POLL_INTERVAL if poll_interval is None else float(poll_interval)
    timeout = _JOB_TIMEOUT if timeout_seconds is None else float(timeout_seconds)

    first_frame_src = resolve_upload(item.get("first_frame_path"))
    input_reference = file_to_data_uri(first_frame_src) if first_frame_src else None

    number, video_name = reserve_video_filename(out_dir)
    base = os.path.splitext(video_name)[0]
    video_path = os.path.join(out_dir, video_name)
    part_path = os.path.join(out_dir, f".{video_name}.part")
    sidecar_part = os.path.join(out_dir, f"{base}.json.part")

    video_id: str | None = item.get("tela_video_id")
    frame_part: str | None = None
    remote_deleted = False
    try:
        if is_cancelled and is_cancelled():
            raise VideoCancelled()

        resp = await tela_client.submit_video(
            prompt=prompt,
            frames=frames,
            width=width,
            height=height,
            steps=steps,
            audio=audio,
            fps=VIDEO_FPS,
            input_reference=input_reference,
            prompt_neg=negative_prompt or None,
            model=checkpoint,
            cfg=cfg_value,
        )
        video_id = resp["id"]
        item["tela_video_id"] = video_id
        model_name = resp.get("model") or ""

        if on_progress:
            await _maybe_await(on_progress(0.0))

        known_progress = 0.0
        first_poll = True
        deadline = time.monotonic() + timeout
        cancel_requested = False
        status_data: dict = resp

        while True:
            if is_cancelled and is_cancelled():
                if not cancel_requested:
                    cancel_requested = True
                    try:
                        await tela_client.delete_video(video_id)
                        remote_deleted = True
                        raise VideoCancelled()
                    except TelaError as e:
                        # tela refuses to delete an in-progress job (409); keep
                        # polling until it finishes, then delete and discard.
                        if e.status_code not in (409, 400):
                            raise

            if not first_poll:
                status_data = await tela_client.get_video(video_id)
            first_poll = False

            status = status_data.get("status")
            model_name = status_data.get("model") or model_name
            pct = _normalize_progress(status_data.get("progress"))
            if pct is not None and pct >= known_progress:
                known_progress = pct
                if on_progress:
                    await _maybe_await(on_progress(known_progress))

            if cancel_requested and status in (
                "completed", "failed", "error", "cancelled", "canceled"
            ):
                try:
                    await tela_client.delete_video(video_id)
                    remote_deleted = True
                except Exception:
                    pass
                raise VideoCancelled()

            if status == "completed":
                break
            if status in ("failed", "error"):
                err = status_data.get("error")
                if isinstance(err, dict):
                    err = err.get("message") or err.get("code")
                raise TelaError(str(err or "tela video render failed"))
            if status in ("cancelled", "canceled"):
                raise VideoCancelled()

            if time.monotonic() > deadline:
                try:
                    await tela_client.delete_video(video_id)
                except Exception:
                    pass
                raise TelaError(
                    f"tela video job {video_id} timed out after {int(timeout)}s"
                )
            await asyncio.sleep(max(0.05, poll))

        if is_cancelled and is_cancelled():
            try:
                await tela_client.delete_video(video_id)
                remote_deleted = True
            except Exception:
                pass
            raise VideoCancelled()

        # Download the MP4 atomically via a dot-prefixed .part file.
        await tela_client.download_video(video_id, part_path)

        # Copy the first-frame image next to the video for reproducibility.
        first_frame_name = None
        if first_frame_src:
            ext = os.path.splitext(first_frame_src)[1].lower() or ".png"
            first_frame_name = f"{base}-input{ext}"
            frame_dest = os.path.join(out_dir, first_frame_name)
            frame_part = os.path.join(out_dir, f".{first_frame_name}.part")
            shutil.copyfile(first_frame_src, frame_part)

        timestamp = datetime.datetime.now(datetime.timezone.utc).isoformat().replace(
            "+00:00", "Z"
        )
        metadata = {
            "prompt": prompt,
            "negative_prompt": negative_prompt,
            "quality_mode": quality_mode,
            "cfg": cfg_value,
            "checkpoint": checkpoint,
            "resolution": resolution,
            "duration_seconds": duration,
            "duration": duration,
            "frames": frames,
            "fps": VIDEO_FPS,
            "steps": steps,
            "audio": audio,
            "audio_mode": audio,
            "first_frame": first_frame_name,
            "first_frame_source": item.get("first_frame_filename"),
            "model": model_name or VIDEO_MODEL,
            "media_type": "video",
            "timestamp": timestamp,
            "generation_id": item.get("id"),
            "queue_id": item.get("id"),
            "tela_video_id": video_id,
            "service": "tela",
        }

        with open(sidecar_part, "w") as f:
            json.dump(metadata, f, indent=2)
            f.flush()
            os.fsync(f.fileno())

        if frame_part:
            os.replace(frame_part, os.path.join(out_dir, first_frame_name))
        os.replace(part_path, video_path)
        os.replace(sidecar_part, os.path.join(out_dir, f"{base}.json"))
        item["output_filename"] = video_name
        item["video_ids"] = [video_name]
        return {
            "number": number,
            "filename": video_name,
            "path": video_path,
            "sidecar": metadata,
            "first_frame_saved": first_frame_name,
        }
    except Exception:
        for p in (part_path, sidecar_part, frame_part):
            try:
                if p and os.path.exists(p):
                    os.remove(p)
            except Exception:
                pass
        if (
            video_id
            and not remote_deleted
            and "video_path" in locals()
            and not os.path.exists(video_path)
        ):
            try:
                await tela_client.delete_video(video_id)
            except Exception:
                pass
        raise
