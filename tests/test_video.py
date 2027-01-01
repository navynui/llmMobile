"""Tests for services/video — tela video generation integration."""
import asyncio
import json
import os
import time
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import services.comfy.queue_state as qstate
import services.video.service as vsvc
import services.video.client as vclient
import services.video.capacity as vcap
import services.engine_guard as eguard
import services.strata_guard as sguard


@pytest.fixture(autouse=True)
def _reset_queue(monkeypatch):
    monkeypatch.setattr(qstate, "_gen_queue", [])
    monkeypatch.setattr(qstate, "_queue_running", False)
    yield
    qstate._gen_queue = []
    qstate._queue_running = False


# ── validation / frames ─────────────────────────────────────────────────────
def test_compute_frames_default_and_clamps():
    assert vsvc.compute_frames(5) == 120
    assert vsvc.compute_frames(10) == 240
    assert vsvc.compute_frames(1) == 24
    assert vsvc.compute_frames(0.5) == 24        # clamped to min 1 s
    assert vsvc.compute_frames(30) == 240        # clamped to max 10 s
    assert vsvc.compute_frames(2.5) == 60
    assert vsvc.compute_frames("bogus") == 120   # default 5 s


def test_normalize_resolution_and_steps():
    assert vsvc.normalize_resolution("736x1280") == "736x1280"
    assert vsvc.parse_resolution("1280x736") == (1280, 736)
    for bad in ("999x999", "", None, "1920x1088"):
        with pytest.raises(ValueError):
            vsvc.normalize_resolution(bad)
    assert vsvc.normalize_steps(8) == 8
    assert vsvc.normalize_steps(0) == 1
    assert vsvc.normalize_steps(999) == 50
    assert vsvc.normalize_steps("bad") == 8


def test_audio_normalization():
    assert vsvc.audio_mode(True) == "generate"
    assert vsvc.audio_mode("false") == "none"
    assert vsvc.audio_mode("on") == "generate"


# ── output naming ───────────────────────────────────────────────────────────
def test_reserve_video_filename_starts_at_0001(tmp_path):
    num, name = vsvc.reserve_video_filename(str(tmp_path))
    assert (num, name) == (1, "video-0001.mp4")


def test_reserve_video_filename_increments_and_ignores_unrelated(tmp_path):
    (tmp_path / "video-0001.mp4").write_bytes(b"x")
    (tmp_path / "video-0002.json").write_text("{}")
    (tmp_path / "notes.txt").write_text("x")
    (tmp_path / "video-1.mp4").write_bytes(b"x")  # non-4-digit ignored
    num, name = vsvc.reserve_video_filename(str(tmp_path))
    assert (num, name) == (3, "video-0003.mp4")


def test_reserve_video_filename_wraps_after_9999(tmp_path):
    (tmp_path / "video-9999.mp4").write_bytes(b"x")
    assert vsvc.reserve_video_filename(str(tmp_path)) == (1, "video-0001.mp4")
    (tmp_path / "video-0001.mp4").write_bytes(b"x")
    assert vsvc.reserve_video_filename(str(tmp_path)) == (2, "video-0002.mp4")


# ── first-frame uploads ─────────────────────────────────────────────────────
def test_save_first_frame_upload(tmp_path, monkeypatch):
    monkeypatch.setattr(vsvc, "IMAGE_GEN_OUTPUT", str(tmp_path))
    rel = vsvc.save_first_frame_upload("photo.JPG", b"jpegbytes", "image/jpeg")
    assert rel.startswith(".video_uploads/") and rel.endswith(".jpg")
    path = tmp_path / rel
    assert path.read_bytes() == b"jpegbytes"
    assert vsvc.resolve_upload(rel) == str(path)
    with pytest.raises(ValueError):
        vsvc.save_first_frame_upload("x.png", b"")
    with pytest.raises(ValueError):
        vsvc.save_first_frame_upload("x.png", b"0" * (vsvc.MAX_FIRST_FRAME_BYTES + 1))


# ── run_video_job pipeline (mocked tela) ────────────────────────────────────
def _mock_tela(monkeypatch, statuses, *, download_bytes=b"MP4DATA", submitted=None):
    """Patch tela_client function calls used by run_video_job."""
    calls = {"submit": [], "delete": [], "downloads": []}

    async def fake_submit(**kwargs):
        calls["submit"].append(kwargs)
        if submitted is not None:
            submitted.append(kwargs)
        return {"id": "vid_test_1", "model": "minimax_h3_ref2va_8step_hd_folded.safetensors"}

    status_iter = iter(statuses)

    async def fake_get(video_id):
        try:
            return next(status_iter)
        except StopIteration:
            return {"id": video_id, "status": "completed", "progress": 100}

    async def fake_download(video_id, dest_path):
        calls["downloads"].append(video_id)
        with open(dest_path, "wb") as f:
            f.write(download_bytes)
        return len(download_bytes)

    async def fake_delete(video_id):
        calls["delete"].append(video_id)
        return {"deleted": True, "id": video_id}

    monkeypatch.setattr(vclient, "submit_video", fake_submit)
    monkeypatch.setattr(vclient, "get_video", fake_get)
    monkeypatch.setattr(vclient, "download_video", fake_download)
    monkeypatch.setattr(vclient, "delete_video", fake_delete)
    return calls


def test_run_video_job_success_with_first_frame(tmp_path, monkeypatch):
    monkeypatch.setattr(vsvc, "IMAGE_GEN_OUTPUT", str(tmp_path))
    rel = vsvc.save_first_frame_upload("frame.png", b"PNGDATA", "image/png")
    calls = _mock_tela(monkeypatch, [
        {"id": "vid_test_1", "status": "in_progress", "progress": 25},
        {"id": "vid_test_1", "status": "in_progress", "progress": 50},
        {"id": "vid_test_1", "status": "completed", "progress": 100},
    ])
    item = {
        "id": "q1234",
        "prompt": "a cat waves hello",
        "negative_prompt": "blurry, extra fingers",
        "resolution": "736x1280",
        "duration_seconds": 5,
        "frames": 120,
        "steps": 8,
        "audio": True,
        "first_frame_path": rel,
        "first_frame_filename": "frame.png",
    }
    progress = []

    result = asyncio.run(vsvc.run_video_job(
        item,
        on_progress=progress.append,
        poll_interval=0.01,
        timeout_seconds=5,
        output_dir=str(tmp_path),
    ))

    assert result["filename"] == "video-0001.mp4"
    assert (tmp_path / "video-0001.mp4").read_bytes() == b"MP4DATA"
    assert (tmp_path / "video-0001-input.png").read_bytes() == b"PNGDATA"
    sidecar = json.loads((tmp_path / "video-0001.json").read_text())
    assert sidecar["prompt"] == "a cat waves hello"
    assert sidecar["negative_prompt"] == "blurry, extra fingers"
    assert sidecar["resolution"] == "736x1280"
    assert sidecar["duration_seconds"] == 5.0
    assert sidecar["frames"] == 120
    assert sidecar["fps"] == 24
    assert sidecar["steps"] == 8
    assert sidecar["audio"] == "generate"
    assert sidecar["first_frame"] == "video-0001-input.png"
    assert sidecar["generation_id"] == "q1234"
    assert sidecar["media_type"] == "video"
    assert result["first_frame_saved"] == "video-0001-input.png"

    sub = calls["submit"][0]
    assert sub["prompt"] == "a cat waves hello"
    assert sub["prompt_neg"] == "blurry, extra fingers"
    assert (sub["width"], sub["height"]) == (736, 1280)
    assert sub["frames"] == 120
    assert sub["steps"] == 8
    assert sub["audio"] == "generate"
    assert sub["input_reference"].startswith("data:image/png;base64,")
    assert progress == [0.0, 0.25, 0.5, 1.0]
    assert calls["downloads"] == ["vid_test_1"]
    assert not list(tmp_path.glob("*.part"))
    assert not list(tmp_path.glob(".*.part"))


def test_run_video_job_without_first_frame_omits_input_reference(tmp_path, monkeypatch):
    monkeypatch.setattr(vsvc, "IMAGE_GEN_OUTPUT", str(tmp_path))
    calls = _mock_tela(monkeypatch, [
        {"id": "vid_test_1", "status": "completed", "progress": 100},
    ])
    item = {
        "id": "q1", "prompt": "text to video", "resolution": "512x512",
        "duration_seconds": 2, "frames": 48, "steps": 4, "audio": False,
        "first_frame_path": None,
    }
    result = asyncio.run(vsvc.run_video_job(item, poll_interval=0.01, output_dir=str(tmp_path)))
    assert calls["submit"][0]["input_reference"] is None
    assert calls["submit"][0]["prompt_neg"] is None   # no negative_prompt in item
    assert calls["submit"][0]["audio"] == "none"
    assert result["first_frame_saved"] is None
    sidecar = json.loads((tmp_path / "video-0001.json").read_text())
    assert sidecar["first_frame"] is None
    assert sidecar["audio"] == "none"


def test_run_video_job_quality_mode_uses_base_checkpoint_and_cfg(tmp_path, monkeypatch):
    monkeypatch.setattr(vsvc, "IMAGE_GEN_OUTPUT", str(tmp_path))
    calls = _mock_tela(monkeypatch, [
        {"id": "vid_test_1", "status": "completed", "progress": 100},
    ])
    item = {
        "id": "q1", "prompt": "quality pass", "resolution": "1280x736",
        "duration_seconds": 5, "frames": 120, "steps": 20, "audio": False,
        "negative_prompt": "blurry, watermark", "quality_mode": True, "cfg": 3.5,
    }
    result = asyncio.run(vsvc.run_video_job(item, poll_interval=0.01, output_dir=str(tmp_path)))
    sub = calls["submit"][0]
    assert sub["model"] == vsvc.VIDEO_QUALITY_CHECKPOINT
    assert sub["cfg"] == 3.5
    assert sub["prompt_neg"] == "blurry, watermark"
    sidecar = json.loads((tmp_path / "video-0001.json").read_text())
    assert sidecar["quality_mode"] is True
    assert sidecar["cfg"] == 3.5
    assert sidecar["checkpoint"] == vsvc.VIDEO_QUALITY_CHECKPOINT
    assert result["filename"] == "video-0001.mp4"


def test_run_video_job_failure_cleans_up(tmp_path, monkeypatch):
    monkeypatch.setattr(vsvc, "IMAGE_GEN_OUTPUT", str(tmp_path))
    calls = _mock_tela(monkeypatch, [
        {"id": "vid_test_1", "status": "failed", "progress": 10,
         "error": {"code": "server_error", "message": "OOM during render"}},
    ])
    item = {
        "id": "q1", "prompt": "fail", "resolution": "512x512",
        "duration_seconds": 1, "frames": 24, "steps": 8, "audio": True,
    }
    with pytest.raises(vclient.TelaError, match="OOM during render"):
        asyncio.run(vsvc.run_video_job(item, poll_interval=0.01, output_dir=str(tmp_path)))
    assert not (tmp_path / "video-0001.mp4").exists()
    assert not (tmp_path / "video-0001.json").exists()
    assert calls["delete"] == ["vid_test_1"]


def test_run_video_job_cancelled_before_submit(tmp_path, monkeypatch):
    monkeypatch.setattr(vsvc, "IMAGE_GEN_OUTPUT", str(tmp_path))
    calls = _mock_tela(monkeypatch, [])
    item = {
        "id": "q1", "prompt": "cancel", "resolution": "512x512",
        "duration_seconds": 1, "frames": 24, "steps": 8, "audio": True,
    }
    with pytest.raises(vsvc.VideoCancelled):
        asyncio.run(vsvc.run_video_job(item, is_cancelled=lambda: True, poll_interval=0.01,
                                       output_dir=str(tmp_path)))
    assert calls["submit"] == []


def test_run_video_job_cancelled_mid_render(tmp_path, monkeypatch):
    monkeypatch.setattr(vsvc, "IMAGE_GEN_OUTPUT", str(tmp_path))
    calls = _mock_tela(monkeypatch, [
        {"id": "vid_test_1", "status": "in_progress", "progress": 20},
    ])
    state = {"cancelled": False}

    def on_progress(p):
        if p >= 0.2:
            state["cancelled"] = True

    item = {
        "id": "q1", "prompt": "cancel mid", "resolution": "512x512",
        "duration_seconds": 1, "frames": 24, "steps": 8, "audio": True,
    }
    with pytest.raises(vsvc.VideoCancelled):
        asyncio.run(vsvc.run_video_job(
            item, on_progress=on_progress, is_cancelled=lambda: state["cancelled"],
            poll_interval=0.01, output_dir=str(tmp_path),
        ))
    assert calls["delete"] == ["vid_test_1"]
    assert not (tmp_path / "video-0001.mp4").exists()


def test_progress_normalization():
    assert vsvc._normalize_progress(0) == 0.0
    assert vsvc._normalize_progress(25) == 0.25
    assert vsvc._normalize_progress(100) == 1.0
    assert vsvc._normalize_progress(250) == 1.0
    assert vsvc._normalize_progress(None) is None


# ── capacity gate ───────────────────────────────────────────────────────────
def _video_report(ram, vram, *, llama=None, strata=None, comfy=False,
                  age=1.0, tela_health=None, tela_err=None, allow_unload=True):
    async def _run():
        health_mock = (
            AsyncMock(side_effect=RuntimeError(tela_err)) if tela_err
            else AsyncMock(return_value=tela_health or {"ok": True, "ready": True, "status": "ok"})
        )
        with patch("services.docker_svc.get_system_stats",
                   return_value={"ram_percent": ram, "vram_percent": vram}), \
             patch("services.docker_svc.last_mqtt_update_time", time.time() - (age or 0)), \
             patch("services.docker_svc.is_comfyui_running", return_value=comfy), \
             patch("services.chat_svc._get_loaded_model", AsyncMock(return_value=llama)), \
             patch("services.chat_svc._get_loaded_strata_model", AsyncMock(return_value=strata)), \
             patch.object(vclient, "health", health_mock):
            return await vcap.get_video_capacity_report(allow_unload=allow_unload)
    return asyncio.run(_run())


def test_video_capacity_ok():
    report = _video_report(20.0, 5.0)
    assert report["blocked"] is False
    assert report["ok"] is True
    assert report["required"]["vram_gb"] == 11.0


def test_video_capacity_allows_after_unload():
    report = _video_report(50.0, 95.0, llama="qwen3-14b", comfy=True)
    assert report["blocked"] is False
    assert report["available"]["vram_projected_free_gb"] >= 11.0


def test_video_capacity_blocks_insufficient_vram():
    report = _video_report(20.0, 100.0, age=1.0)
    assert report["blocked"] is True
    assert any(b["code"] == "insufficient_vram" for b in report["blockers"])


def test_video_capacity_blocks_stale_telemetry():
    report = _video_report(20.0, 5.0, age=9999)
    assert report["blocked"] is True
    assert any(b["code"] == "telemetry_stale" for b in report["blockers"])


def test_video_capacity_blocks_tela_unreachable():
    report = _video_report(20.0, 5.0, tela_err="connection refused")
    assert report["blocked"] is True
    assert any(b["code"] == "tela_unreachable" for b in report["blockers"])


def test_video_capacity_blocks_tela_not_ready():
    report = _video_report(20.0, 5.0, tela_health={"ok": True, "ready": False, "status": "loading"})
    assert report["blocked"] is True
    assert any(b["code"] == "tela_not_ready" for b in report["blockers"])


# ── guards during active video job ──────────────────────────────────────────
def test_video_active_blocks_llama_and_strata_guards(monkeypatch):
    qstate._gen_queue.append({"id": "q1", "model": "tela-video", "status": "running"})
    assert qstate.is_video_active() is True
    assert qstate.is_generation_active() is True
    with pytest.raises(HTTPException) as ei:
        eguard.guard_llama_load("start")
    assert ei.value.status_code == 409 and "video" in str(ei.value.detail)
    monkeypatch.setattr("services.docker_svc.is_comfyui_running", lambda: False)
    monkeypatch.setattr(eguard, "llama_model_loaded", AsyncMock(return_value=None))
    with pytest.raises(HTTPException) as ei:
        asyncio.run(eguard.guard_llama_chat())
    assert ei.value.status_code == 409 and "video" in str(ei.value.detail)
    with pytest.raises(HTTPException) as ei:
        sguard.guard_strata_load("load")
    assert ei.value.status_code == 409 and "video" in str(ei.value.detail)


def test_video_active_blocks_comfy_capacity(monkeypatch):
    import services.comfy.capacity as ccap
    qstate._gen_queue.append({"id": "q1", "model": "tela-video", "status": "queued"})
    async def _run():
        with patch("services.docker_svc.get_system_stats",
                   return_value={"ram_percent": 10.0, "vram_percent": 5.0}), \
             patch("services.docker_svc.last_mqtt_update_time", time.time()), \
             patch("services.docker_svc.is_comfyui_running", return_value=False), \
             patch("services.chat_svc._get_loaded_model", AsyncMock(return_value=None)), \
             patch("services.chat_svc._get_loaded_strata_model", AsyncMock(return_value=None)):
            return await ccap.get_capacity_report()
    report = asyncio.run(_run())
    assert report["blocked"] is True
    assert any(b["code"] == "video_job_active" for b in report["blockers"])


# ── queue submit / rerun / endpoints ────────────────────────────────────────
def test_submit_video_to_queue_and_rerun(monkeypatch, tmp_path):
    monkeypatch.setattr(vsvc, "IMAGE_GEN_OUTPUT", str(tmp_path))
    import services.video.api as vapi
    import services.comfy.worker as worker

    started = []
    monkeypatch.setattr(worker, "queue_worker", lambda send_push_fn=None: _noop())
    monkeypatch.setattr(vapi, "_preflight_video_or_503", AsyncMock(return_value={"ok": True}))

    async def _run():
        res = await vapi.submit_video_to_queue(
            prompt="hello video", resolution="480x832",
            duration_seconds=5, steps=8, audio=True,
            negative_prompt="  blurry, watermark  ",
        )
        # queue_worker task may start; capture it but do not run network code
        rerun = await vapi.rerun_video_item(res["queue_id"])
        return res, rerun

    import asyncio as _aio
    res, rerun = _aio.run(_run())
    assert res["frames"] == 120
    assert res["duration_seconds"] == 5.0
    assert rerun["queue_id"] != res["queue_id"]
    assert len(qstate._gen_queue) == 2
    item = qstate._gen_queue[0]
    assert item["model"] == "tela-video"
    assert item["resolution"] == "480x832"
    assert item["steps"] == 8 and item["audio"] is True
    assert item["negative_prompt"] == "blurry, watermark"   # stripped, kept for rerun
    assert qstate._gen_queue[1]["negative_prompt"] == "blurry, watermark"
    qstate._gen_queue.clear()


async def _noop():
    return None


def test_submit_video_validation_and_preflight(monkeypatch):
    import services.video.api as vapi

    with pytest.raises(HTTPException) as ei:
        asyncio.run(vapi.submit_video_to_queue(prompt="  ", resolution="512x512"))
    assert ei.value.status_code == 400
    with pytest.raises(HTTPException) as ei:
        asyncio.run(vapi.submit_video_to_queue(prompt="x", resolution="999x999"))
    assert ei.value.status_code == 400
    # tela rule: cfg > 1.0 requires a non-empty negative prompt
    with pytest.raises(HTTPException) as ei:
        asyncio.run(vapi.submit_video_to_queue(
            prompt="x", resolution="512x512", quality_mode=True, negative_prompt=""
        ))
    assert ei.value.status_code == 400


def test_submit_video_quality_mode_item_and_rerun(monkeypatch, tmp_path):
    monkeypatch.setattr(vsvc, "IMAGE_GEN_OUTPUT", str(tmp_path))
    import services.video.api as vapi
    import services.comfy.worker as worker

    monkeypatch.setattr(worker, "queue_worker", lambda send_push_fn=None: _noop())
    monkeypatch.setattr(vapi, "_preflight_video_or_503", AsyncMock(return_value={"ok": True}))

    res = asyncio.run(vapi.submit_video_to_queue(
        prompt="quality", resolution="512x512", quality_mode=True,
        negative_prompt="bad", cfg=None,
    ))
    item = qstate._gen_queue[0]
    assert item["quality_mode"] is True
    assert item["cfg"] == vsvc.VIDEO_DEFAULT_CFG   # None → 3.5 default
    assert res["frames"] == 120
    asyncio.run(vapi.rerun_video_item(res["queue_id"]))
    assert qstate._gen_queue[1]["quality_mode"] is True
    assert qstate._gen_queue[1]["cfg"] == vsvc.VIDEO_DEFAULT_CFG
    qstate._gen_queue.clear()


def test_queue_cancel_video_does_not_interrupt_comfy(monkeypatch):
    import services.comfy.api as capi
    qstate._gen_queue.append({
        "id": "qv", "model": "tela-video", "status": "running", "prompt": "x",
    })
    called = {"interrupt": False}
    class _HTTP:
        def post(self, *a, **k):
            called["interrupt"] = True
    monkeypatch.setattr(capi, "_COMFY_HTTP", _HTTP())
    monkeypatch.setattr(capi, "broadcast_queue", AsyncMock())
    asyncio.run(capi.cancel_queue_item("qv"))
    assert qstate._gen_queue[0]["status"] == "cancelled"
    assert called["interrupt"] is False


def test_video_routes_registered_and_status(mock_docker, monkeypatch):
    from app.main import app
    paths = {r.path for r in app.routes}
    assert "/api/generate/video" in paths
    assert "/api/generate/video/{queue_id}/rerun" in paths
    assert "/api/video/status" in paths
    assert "/api/video/capacity" in paths

    monkeypatch.setattr(vclient, "health", AsyncMock(return_value={
        "ok": True, "ready": True, "status": "ok", "version": "0.6.3",
        "vram_free_mb": 11796, "vram_total_mb": 11909,
        "jobs_in_progress": 0, "jobs_queued": 0,
    }))
    client = TestClient(app)
    resp = client.get("/api/video/status")
    assert resp.status_code == 200
    data = resp.json()
    assert data["reachable"] is True and data["ready"] is True
    assert data["resolutions"] == vsvc.VIDEO_RESOLUTIONS
    assert data["fps"] == 24 and data["max_duration_seconds"] == 10.0

    # invalid resolution rejected before touching queue/tela
    resp = client.post("/api/generate/video", data={
        "prompt": "x", "resolution": "999x999", "duration_seconds": "5",
        "steps": "8", "audio": "true", "negative_prompt": "blurry",
    })
    assert resp.status_code == 400

    # negative_prompt + quality-mode form fields are wired through to the queue service
    import app.main as amain
    mock_submit = AsyncMock(return_value={"queue_id": "q_test"})
    monkeypatch.setattr(amain, "svc_submit_video_to_queue", mock_submit)
    resp = client.post("/api/generate/video", data={
        "prompt": "x", "resolution": "512x512", "duration_seconds": "5",
        "steps": "8", "audio": "true", "negative_prompt": "blurry, watermark",
        "quality_mode": "true", "cfg": "3.5",
    })
    assert resp.status_code == 200
    kwargs = mock_submit.await_args.kwargs
    assert kwargs["negative_prompt"] == "blurry, watermark"
    assert kwargs["quality_mode"] is True
    assert kwargs["cfg"] == 3.5


# ── HTTP client adapter (mocked httpx) ──────────────────────────────────────
class _FakeResponse:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class _FakeAsyncClient:
    calls = []
    response = _FakeResponse(200, {"id": "vid_abc", "model": "m"})

    def __init__(self, **kwargs):
        self.kwargs = kwargs

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, path, **kwargs):
        type(self).calls.append(("POST", path, kwargs))
        return type(self).response

    async def get(self, path, **kwargs):
        type(self).calls.append(("GET", path, kwargs))
        return type(self).response


def test_client_submit_payload_matches_tela_contract(monkeypatch):
    _FakeAsyncClient.calls = []
    _FakeAsyncClient.response = _FakeResponse(200, {"id": "vid_abc", "model": "m"})
    monkeypatch.setattr(vclient.httpx, "AsyncClient", _FakeAsyncClient)
    monkeypatch.setenv("TELA_URL", "http://tela.local:8765/")
    monkeypatch.setenv("TELA_API_KEY", "secret")

    data = asyncio.run(vclient.submit_video(
        prompt="hello", frames=120, width=736, height=1280, steps=8,
        audio="generate", fps=24, input_reference="data:image/png;base64,AA==",
        prompt_neg="blurry, watermark",
    ))
    assert data["id"] == "vid_abc"
    method, path, kwargs = _FakeAsyncClient.calls[-1]
    assert (method, path) == ("POST", "/v1/videos")
    assert _FakeAsyncClient.calls[-1][2]["headers"]["Authorization"] == "Bearer secret"
    body = kwargs["json"]
    assert body["prompt"] == "hello"
    assert body["frames"] == 120
    assert (body["width"], body["height"]) == (736, 1280)
    assert body["steps"] == 8 and body["audio"] == "generate"
    assert body["input_reference"] == "data:image/png;base64,AA=="
    assert body["prompt_neg"] == "blurry, watermark"
    assert "fps" not in body          # tela serve rejects unknown option 'fps'
    assert "model" not in body


def test_client_submit_quality_mode_payload(monkeypatch):
    _FakeAsyncClient.calls = []
    _FakeAsyncClient.response = _FakeResponse(200, {"id": "vid_abc"})
    monkeypatch.setattr(vclient.httpx, "AsyncClient", _FakeAsyncClient)
    asyncio.run(vclient.submit_video(
        prompt="hello", frames=480, width=1280, height=736, steps=20, audio="generate",
        prompt_neg="blurry", model=vsvc.VIDEO_QUALITY_CHECKPOINT, cfg=3.5,
    ))
    body = _FakeAsyncClient.calls[-1][2]["json"]
    assert body["model"] == vsvc.VIDEO_QUALITY_CHECKPOINT
    assert body["cfg"] == 3.5
    assert body["prompt_neg"] == "blurry"
    assert body["steps"] == 20


def test_client_submit_omits_input_reference_without_first_frame(monkeypatch):
    _FakeAsyncClient.calls = []
    _FakeAsyncClient.response = _FakeResponse(200, {"id": "vid_abc"})
    monkeypatch.setattr(vclient.httpx, "AsyncClient", _FakeAsyncClient)
    asyncio.run(vclient.submit_video(
        prompt="hi", frames=24, width=512, height=512, steps=2, audio="none",
    ))
    body = _FakeAsyncClient.calls[-1][2]["json"]
    assert "input_reference" not in body
    assert "prompt_neg" not in body   # omitted when empty (tela rejects unknown fields)
    assert "fps" not in body


def test_client_error_extraction(monkeypatch):
    _FakeAsyncClient.calls = []
    _FakeAsyncClient.response = _FakeResponse(400, {
        "error": {"code": "invalid_request", "message": "unknown option 'fps'"}
    })
    monkeypatch.setattr(vclient.httpx, "AsyncClient", _FakeAsyncClient)
    with pytest.raises(vclient.TelaError, match="unknown option 'fps'") as ei:
        asyncio.run(vclient.health())
    assert ei.value.code == "invalid_request"
    assert ei.value.status_code == 400


# ── gallery video support ───────────────────────────────────────────────────
def test_gallery_browse_includes_videos(tmp_path, monkeypatch):
    import services.gallery_svc as gallery
    monkeypatch.setattr(gallery, "IMAGE_GEN_OUTPUT", str(tmp_path))
    (tmp_path / "video-0001.mp4").write_bytes(b"mp4")
    (tmp_path / "video-0001.json").write_text(json.dumps({
        "prompt": "a cat", "resolution": "736x1280", "duration_seconds": 5.0,
        "frames": 120, "fps": 24, "steps": 8, "audio": "generate",
        "model": "minimax", "timestamp": "2027-01-01T00:00:00Z",
        "generation_id": "q1", "first_frame": None,
    }))
    (tmp_path / "orphan.json").write_text("{}")
    data = gallery.browse_gallery(path="", page=1, limit=24)
    assert data["total_images"] == 1
    entry = data["images"][0]
    assert entry["filename"] == "video-0001.mp4"
    assert entry["is_video"] is True
    assert entry["media_type"] == "video"
    assert entry["resolution"] == "736x1280"
    assert entry["duration_seconds"] == 5.0
    assert entry["frames"] == 120
    assert entry["prompt"] == "a cat"
    # video sidecar survives orphan cleanup; truly orphaned json is removed
    assert (tmp_path / "video-0001.json").exists()
    assert not (tmp_path / "orphan.json").exists()
