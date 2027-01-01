"""HTTP adapter for the host ``tela serve`` video generation API.

The llm-mobile container has no GPU and no ``tela`` binary. ``tela serve`` runs
on the host (default ``http://host.docker.internal:8765``) and exposes the
OpenAI-style ``/v1/videos`` job API plus ``/health`` and ``/free``.
"""
import asyncio
import json
import os

import httpx

from utils.common import get_tela_headers, get_tela_url

DEFAULT_TIMEOUT = 30.0
SUBMIT_TIMEOUT = 120.0
DOWNLOAD_TIMEOUT = 600.0


class TelaError(RuntimeError):
    """Error reported by (or while talking to) the tela serve API."""

    def __init__(self, message: str, *, status_code: int | None = None, code: str | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code


def _extract_error(resp: httpx.Response) -> tuple[str, str | None]:
    """Return (human message, error code) from a tela HTTP error response."""
    try:
        data = resp.json()
    except Exception:
        data = None
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):
            msg = err.get("message") or err.get("code") or json.dumps(err)
            return str(msg), err.get("code")
        if isinstance(err, str):
            return err, None
        if data.get("detail"):
            return str(data["detail"]), None
    text = (resp.text or "").strip()
    return (text[:500] or f"HTTP {resp.status_code}"), None


def _base_url() -> str:
    return get_tela_url()


def _headers(extra: dict | None = None) -> dict:
    return get_tela_headers(extra)


async def health(timeout: float = 3.0) -> dict:
    """Probe ``GET /health``. Raises TelaError when unreachable or not ok."""
    url = _base_url()
    try:
        async with httpx.AsyncClient(base_url=url, timeout=timeout) as client:
            resp = await client.get("/health", headers=_headers())
    except Exception as e:
        raise TelaError(f"tela serve unreachable at {url}: {e}") from e
    if resp.status_code != 200:
        msg, code = _extract_error(resp)
        raise TelaError(msg, status_code=resp.status_code, code=code)
    return resp.json()


async def submit_video(
    *,
    prompt: str,
    frames: int,
    width: int,
    height: int,
    steps: int = 8,
    audio: str = "generate",
    fps: int = 24,
    input_reference: str | None = None,
    prompt_neg: str | None = None,
    model: str | None = None,
    cfg: float | None = None,
) -> dict:
    """Submit a video job to ``POST /v1/videos`` and return the job object."""
    # NOTE: tela serve rejects an explicit `fps` field ("unknown option
    # 'fps'"); frame rate is derived from `frames`/default model timing.
    payload: dict = {
        "prompt": prompt,
        "frames": int(frames),
        "width": int(width),
        "height": int(height),
        "steps": int(steps),
        "audio": audio,
    }
    if input_reference:
        payload["input_reference"] = input_reference
    # `prompt_neg` mirrors the CLI's --prompt-neg; tela rejects unknown fields,
    # so it is only sent when non-empty (verified against the live API).
    if prompt_neg:
        payload["prompt_neg"] = prompt_neg
    # `model` overrides the preset checkpoint per request (verified: response
    # echoes it); `cfg` > 1.0 requires a non-empty prompt_neg (tela enforces).
    if model:
        payload["model"] = model
    if cfg is not None:
        payload["cfg"] = float(cfg)

    url = _base_url()
    try:
        async with httpx.AsyncClient(base_url=url, timeout=SUBMIT_TIMEOUT) as client:
            resp = await client.post("/v1/videos", json=payload, headers=_headers())
    except Exception as e:
        raise TelaError(f"tela serve unreachable at {url}: {e}") from e
    if resp.status_code not in (200, 201, 202):
        msg, code = _extract_error(resp)
        raise TelaError(msg, status_code=resp.status_code, code=code)
    data = resp.json()
    if not data.get("id"):
        raise TelaError(f"tela returned no job id: {data}")
    return data


async def get_video(video_id: str, timeout: float = DEFAULT_TIMEOUT) -> dict:
    """Fetch a video job's status via ``GET /v1/videos/{id}``."""
    url = _base_url()
    try:
        async with httpx.AsyncClient(base_url=url, timeout=timeout) as client:
            resp = await client.get(f"/v1/videos/{video_id}", headers=_headers())
    except Exception as e:
        raise TelaError(f"tela serve unreachable at {url}: {e}") from e
    if resp.status_code != 200:
        msg, code = _extract_error(resp)
        raise TelaError(msg, status_code=resp.status_code, code=code)
    return resp.json()


async def list_videos(timeout: float = DEFAULT_TIMEOUT) -> dict:
    """List jobs via ``GET /v1/videos``."""
    url = _base_url()
    try:
        async with httpx.AsyncClient(base_url=url, timeout=timeout) as client:
            resp = await client.get("/v1/videos", headers=_headers())
    except Exception as e:
        raise TelaError(f"tela serve unreachable at {url}: {e}") from e
    if resp.status_code != 200:
        msg, code = _extract_error(resp)
        raise TelaError(msg, status_code=resp.status_code, code=code)
    return resp.json()


async def delete_video(video_id: str, timeout: float = DEFAULT_TIMEOUT) -> dict:
    """Delete a job via ``DELETE /v1/videos/{id}``.

    tela refuses to delete a job that is actively rendering (HTTP 409). Callers
    should treat a 404 as already gone and a 409 as "not cancellable yet".
    """
    url = _base_url()
    try:
        async with httpx.AsyncClient(base_url=url, timeout=timeout) as client:
            resp = await client.delete(f"/v1/videos/{video_id}", headers=_headers())
    except Exception as e:
        raise TelaError(f"tela serve unreachable at {url}: {e}") from e
    if resp.status_code == 404:
        return {"deleted": False, "id": video_id}
    if resp.status_code not in (200, 202, 204):
        msg, code = _extract_error(resp)
        raise TelaError(msg, status_code=resp.status_code, code=code)
    try:
        return resp.json()
    except Exception:
        return {"deleted": True, "id": video_id}


async def download_video(video_id: str, dest_path: str) -> int:
    """Stream ``GET /v1/videos/{id}/content`` to ``dest_path``.

    Returns the number of bytes written. The caller is responsible for writing
    to a temporary ``.part`` path and renaming atomically.
    """
    url = _base_url()
    written = 0
    try:
        async with httpx.AsyncClient(base_url=url, timeout=DOWNLOAD_TIMEOUT) as client:
            async with client.stream(
                "GET", f"/v1/videos/{video_id}/content", headers=_headers()
            ) as resp:
                if resp.status_code != 200:
                    body = await resp.aread()
                    try:
                        data = json.loads(body)
                        err = data.get("error") if isinstance(data, dict) else None
                        msg = err.get("message") if isinstance(err, dict) else None
                    except Exception:
                        msg = None
                    msg = msg or body.decode("utf-8", "replace").strip()[:500] or f"HTTP {resp.status_code}"
                    raise TelaError(msg, status_code=resp.status_code)
                with open(dest_path, "wb") as f:
                    async for chunk in resp.aiter_bytes(1024 * 256):
                        if chunk:
                            f.write(chunk)
                            written += len(chunk)
                    f.flush()
                    os.fsync(f.fileno())
    except TelaError:
        raise
    except Exception as e:
        raise TelaError(f"failed to download tela video {video_id}: {e}") from e
    if written <= 0:
        raise TelaError(f"tela returned an empty video file for {video_id}")
    return written


async def free_vram(timeout: float = 30.0) -> dict:
    """Ask tela serve to unload its models and free VRAM (``POST /free``)."""
    url = _base_url()
    try:
        async with httpx.AsyncClient(base_url=url, timeout=timeout) as client:
            resp = await client.post("/free", json={}, headers=_headers())
    except Exception as e:
        raise TelaError(f"tela serve unreachable at {url}: {e}") from e
    if resp.status_code not in (200, 202, 204):
        msg, code = _extract_error(resp)
        raise TelaError(msg, status_code=resp.status_code, code=code)
    try:
        return resp.json()
    except Exception:
        return {"freed": True}
