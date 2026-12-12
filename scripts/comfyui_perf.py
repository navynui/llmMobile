#!/usr/bin/env python3
"""Collect ComfyUI performance data for a before/after config comparison.

The point is to run this once with the current ComfyUI compose settings, apply
the memory hardening in ~/dev/comfyui-container/docker-compose.yml (the 27g
host fuse), and run it again with the same arguments. The JSON files are
directly comparable: same prompt, seed, resolution, workflow order and
measurement points.

It drives llm-mobile's queue API (the production path) and samples, while the
job runs:

  * host RAM (MemTotal/MemAvailable from /proc/meminfo)
  * Tesla P100 memory + utilisation (nvidia-smi)
  * ComfyUI container RSS + CPU (docker stats)
  * queue progress/status

Preconditions
-------------
The capacity gate must pass, so unload/stop Strata first (the script prints the
gate's reason and exits if it does not). ComfyUI is started through
``POST /api/comfyui/start`` when it is off.

Examples
--------
    python3 scripts/comfyui_perf.py --label before-a
    python3 scripts/comfyui_perf.py --label after-a --workflows zimage,krea2,boogu --repeat 2

No third-party Python dependencies.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

API = "http://localhost:8000"
COMFY_CONTAINER = "comfyui"
GPU_INDEX = "0"  # Tesla P100
DEFAULT_PROMPT = (
    "abstract neural chip lattice blueprint, dark obsidian background #090C10, "
    "thin cyan traces, isometric technical illustration, high detail"
)
DEFAULT_RESOLUTION = "1024x1024"
VALID_WORKFLOWS = ("zimage", "krea2", "boogu")


def _http(method: str, path: str, body: dict | None = None, timeout: float = 30.0):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        f"{API}{path}",
        data=data,
        method=method,
        headers={"Content-Type": "application/json"} if data else {},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        return resp.status, (json.loads(raw) if raw else {})


def _api_detail(exc: urllib.error.HTTPError) -> str:
    try:
        return str(json.loads(exc.read()).get("detail") or exc.reason)
    except Exception:
        return str(exc.reason)


def _meminfo_gb() -> tuple[float, float]:
    info = {}
    with open("/proc/meminfo") as f:
        for line in f:
            key, _, rest = line.partition(":")
            info[key] = int(rest.split()[0])  # kB
    total = info.get("MemTotal", 0) / 1024 / 1024
    available = info.get("MemAvailable", 0) / 1024 / 1024
    return total, available


def _gpu() -> tuple[int, int]:
    try:
        out = subprocess.run(
            [
                "nvidia-smi",
                f"--id={GPU_INDEX}",
                "--query-gpu=memory.used,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout.strip()
        mem, util = (x.strip() for x in out.split(","))
        return int(float(mem)), int(float(util))
    except Exception:
        return -1, -1


def _parse_mib(text: str) -> float:
    """Parse docker's '123.4MiB / 31.2GiB' into used MiB."""
    used = text.split("/")[0].strip()
    for unit, factor in (("GiB", 1024), ("MiB", 1), ("KiB", 1 / 1024), ("B", 1 / 1024 / 1024)):
        if used.endswith(unit):
            try:
                return float(used[: -len(unit)]) * factor
            except ValueError:
                return -1.0
    return -1.0


class Sampler:
    """Background docker-stats sampler; the main loop samples host/GPU."""

    def __init__(self):
        self.samples: list[dict] = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._thread.join(timeout=10)

    def _run(self):
        while not self._stop.is_set():
            mem = -1.0
            cpu = ""
            try:
                out = subprocess.run(
                    [
                        "docker",
                        "stats",
                        "--no-stream",
                        "--format",
                        "{{.MemUsage}}|{{.CPUPerc}}",
                        COMFY_CONTAINER,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=8,
                ).stdout.strip()
                if out:
                    usage, _, cpu = out.partition("|")
                    mem = _parse_mib(usage)
            except Exception:
                pass
            with self._lock:
                self.samples.append({"comfy_mem_mib": mem, "comfy_cpu": cpu.strip()})
            self._stop.wait(1.0)

    def peak(self) -> dict:
        with self._lock:
            mems = [s["comfy_mem_mib"] for s in self.samples if s["comfy_mem_mib"] >= 0]
        return {"comfy_rss_peak_mib": round(max(mems), 1) if mems else None}


def _ensure_comfy_ready(start: bool, timeout: float = 300.0) -> dict:
    status, body = _http("GET", "/api/comfyui/capacity")
    if body.get("blocked"):
        print(f"Capacity gate blocks ComfyUI: {body.get('reason')}", file=sys.stderr)
        sys.exit(2)

    _, status_body = _http("GET", "/api/comfyui/status")
    if status_body.get("status") != "ready" and start:
        print("[perf] starting ComfyUI ...")
        try:
            _http("POST", "/api/comfyui/start", timeout=180)
        except urllib.error.HTTPError as e:
            print(f"ComfyUI start refused: {_api_detail(e)}", file=sys.stderr)
            sys.exit(2)

    deadline = time.time() + timeout
    while time.time() < deadline:
        _, st = _http("GET", "/api/comfyui/status")
        if st.get("status") == "ready":
            return st
        time.sleep(2)
    print(f"ComfyUI did not become ready within {timeout:.0f}s", file=sys.stderr)
    sys.exit(2)


def _fingerprint() -> dict:
    fp = {"collected_at": datetime.datetime.now(datetime.timezone.utc).isoformat()}
    try:
        out = subprocess.run(
            ["docker", "inspect", COMFY_CONTAINER], capture_output=True, text=True, timeout=10
        ).stdout
        c = json.loads(out)[0]
        cfg = c.get("Config", {})
        host = c.get("HostConfig", {})
        fp.update(
            {
                "image": cfg.get("Image"),
                "cmd": cfg.get("Cmd"),
                "env_comfy_args": next(
                    (e.split("=", 1)[1] for e in cfg.get("Env", []) if e.startswith("COMFYUI_ARGS=")),
                    None,
                ),
                "memory_bytes": host.get("Memory"),
                "memory_swap_bytes": host.get("MemorySwap"),
                "shm_size_bytes": host.get("ShmSize"),
                "ipc_mode": host.get("IpcMode"),
                "nano_cpus": host.get("NanoCpus"),
            }
        )
    except Exception as e:
        fp["error"] = str(e)
    try:
        with urllib.request.urlopen("http://localhost:8188/system_stats", timeout=10) as r:
            stats = json.loads(r.read())
        fp["comfy_system_stats"] = {
            "system": stats.get("system"),
            "devices": stats.get("devices"),
        }
    except Exception as e:
        fp["system_stats_error"] = str(e)
    return fp


def _wait_for_item(queue_id: str, samples: list[dict], timeout: float = 900.0) -> dict | None:
    deadline = time.time() + timeout
    started = time.time()
    last = None
    while time.time() < deadline:
        _, body = _http("GET", "/api/generate/queue")
        item = next((i for i in body.get("queue", []) if i.get("id") == queue_id), None)
        if item:
            last = item
            total, avail = _meminfo_gb()
            gpu_mem, gpu_util = _gpu()
            samples.append(
                {
                    "t": round(time.time() - started, 2),
                    "status": item.get("status"),
                    "progress": item.get("progress"),
                    "host_used_gb": round(total - avail, 2),
                    "host_available_gb": round(avail, 2),
                    "gpu_mem_mib": gpu_mem,
                    "gpu_util_pct": gpu_util,
                }
            )
            if item.get("status") in ("completed", "error", "cancelled"):
                return item
        time.sleep(0.5)
    return last


def _summarise(samples: list[dict]) -> dict:
    host = [s["host_used_gb"] for s in samples if s.get("host_used_gb", -1) >= 0]
    gpu = [s["gpu_mem_mib"] for s in samples if s.get("gpu_mem_mib", -1) >= 0]
    avail = [s["host_available_gb"] for s in samples if s.get("host_available_gb", -1) >= 0]
    return {
        "host_used_peak_gb": round(max(host), 2) if host else None,
        "host_available_min_gb": round(min(avail), 2) if avail else None,
        "p100_mem_peak_mib": max(gpu) if gpu else None,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", default="before", help="free-form label stored in the output")
    ap.add_argument("--workflows", default="zimage,krea2", help=f"comma-separated subset of {VALID_WORKFLOWS}")
    ap.add_argument("--resolution", default=DEFAULT_RESOLUTION)
    ap.add_argument("--prompt", default=DEFAULT_PROMPT)
    ap.add_argument("--seed", type=int, default=1234567)
    ap.add_argument("--repeat", type=int, default=2, help="runs per workflow (first is cold, later are warm)")
    ap.add_argument("--out", default=None)
    ap.add_argument("--no-start", action="store_true", help="do not start ComfyUI; require it ready")
    args = ap.parse_args()

    workflows = [w.strip() for w in args.workflows.split(",") if w.strip()]
    bad = [w for w in workflows if w not in VALID_WORKFLOWS]
    if bad:
        print(f"Unknown workflows: {bad}; valid: {VALID_WORKFLOWS}", file=sys.stderr)
        return 2

    _ensure_comfy_ready(start=not args.no_start)
    fingerprint = _fingerprint()

    result = {
        "label": args.label,
        "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "comfyui": fingerprint,
        "args": vars(args),
        "runs": [],
    }

    for wf in workflows:
        for n in range(args.repeat):
            sampler = Sampler()
            samples: list[dict] = []
            sampler.start()
            started = time.time()
            print(f"[perf] {wf} run {n + 1}/{args.repeat} ...", flush=True)
            try:
                _, submitted = _http(
                    "POST",
                    "/api/generate/queue",
                    {
                        "prompt": args.prompt,
                        "resolution": args.resolution,
                        "num_images": 1,
                        "seed": args.seed,
                        "model": wf,
                    },
                    timeout=60,
                )
                item = _wait_for_item(submitted["queue_id"], samples)
                elapsed = round(time.time() - started, 2)
            except urllib.error.HTTPError as e:
                print(f"  submit refused: {_api_detail(e)}", file=sys.stderr)
                sampler.stop()
                return 2
            finally:
                sampler.stop()

            peak = sampler.peak()
            summary = _summarise(samples)
            run = {
                "workflow": wf,
                "run": n + 1,
                "cold": n == 0,
                "wall_seconds": elapsed,
                "status": (item or {}).get("status"),
                "error": (item or {}).get("error"),
                "image_ids": (item or {}).get("image_ids"),
                **summary,
                **peak,
                "samples": samples[:: max(1, len(samples) // 120)],  # ≤120 points
            }
            result["runs"].append(run)
            print(
                f"  {run['status']} in {elapsed}s | host used peak {run['host_used_peak_gb']} GB "
                f"| P100 peak {run['p100_mem_peak_mib']} MiB | comfy RSS peak {run['comfy_rss_peak_mib']} MiB"
            )
            if run["status"] != "completed":
                print(f"  error: {run['error']}", file=sys.stderr)

    if args.out:
        out = args.out
    else:
        os.makedirs("benchmark_results", exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        out = os.path.join("benchmark_results", f"comfyui_perf_{args.label}_{stamp}.json")
    with open(out, "w") as f:
        json.dump(result, f, indent=2)
    print(f"[perf] wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
