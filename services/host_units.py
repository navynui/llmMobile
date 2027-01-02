"""Control host systemd user units (e.g. `tela-serve.service`) from the container.

The llm-mobile container has no systemctl binary and no host shell access beyond
docker.sock, so App Manager control of host services goes through the user D-Bus
socket mounted at ``SYSTEMD_USER_BUS`` (default ``/run/user/1000/bus``).

The user bus rejects uid-0 connections (sd-bus EXTERNAL auth compares the claimed
identity against SO_PEERCRED), so the action runs in a short-lived subprocess that
drops to ``SYSTEMD_USER_UID`` (default 1000, the host user) before connecting.
The ``dbus_next`` import is lazy: without it (or without the socket) status still
works via HTTP health and actions fail with a clear 503 instead of crashing.

Status comes from the service's own HTTP ``/health`` (tela reports ok/ready),
so a crashed process shows as stopped even while the unit is "active".
"""
import json
import os
import subprocess
import sys

import httpx
from fastapi import HTTPException

# App Manager name -> host systemd unit. TELA_URL is the service's HTTP API.
HOST_UNITS = {"tela": os.environ.get("TELA_UNIT", "tela-serve.service")}
_BUS_PATH = os.environ.get("SYSTEMD_USER_BUS", "/run/user/1000/bus")
_HOST_UID = int(os.environ.get("SYSTEMD_USER_UID", "1000"))
_TELA_URL = os.environ.get("TELA_URL", "http://host.docker.internal:8787")

# Runs as the host user (uid dropped first): authenticates on the user bus.
_CHILD_SCRIPT = """
import os, sys, json, asyncio
os.setgid(int(os.environ["SYSTEMD_USER_UID"]))
os.setuid(int(os.environ["SYSTEMD_USER_UID"]))
from dbus_next.aio import MessageBus

async def main():
    verb = sys.argv[1]
    bus = MessageBus("unix:path=" + os.environ["SYSTEMD_USER_BUS"])
    await bus.connect()
    intro = await bus.introspect("org.freedesktop.systemd1", "/org/freedesktop/systemd1")
    obj = bus.get_proxy_object("org.freedesktop.systemd1", "/org/freedesktop/systemd1", intro)
    mgr = obj.get_interface("org.freedesktop.systemd1.Manager")
    call = {"start": mgr.call_start_unit, "stop": mgr.call_stop_unit,
            "restart": mgr.call_restart_unit}[sys.argv[1]]
    await call(sys.argv[2], "replace")
    bus.disconnect()
    print(json.dumps({"ok": True}))

asyncio.run(main())
"""


def _headers() -> dict:
    key_file = os.environ.get("TELA_API_KEY_FILE")
    if key_file and os.path.exists(key_file):
        return {"Authorization": f"Bearer {open(key_file).read().strip()}"}
    key = os.environ.get("TELA_API_KEY")
    return {"Authorization": f"Bearer {key}"} if key else {}


_status_cache: tuple[float, dict] | None = None
_STATUS_TTL_S = 5.0


def get_tela_status() -> dict:
    """Tile status for the App Manager card, shaped like _container_info().

    Cached briefly so a down tela does not make every status poll wait on the
    2s health timeout.
    """
    global _status_cache
    import time
    now = time.monotonic()
    if _status_cache and now - _status_cache[0] < _STATUS_TTL_S:
        return _status_cache[1]
    result = _fetch_tela_health()
    _status_cache = (now, result)
    return result


def _fetch_tela_health() -> dict:
    try:
        resp = httpx.get(f"{_TELA_URL}/health", timeout=2.0, headers=_headers())
        health = resp.json()
        if health.get("ok") and health.get("ready"):
            status = "running"
        elif health.get("ok"):
            status = "starting"
        else:
            status = "stopped"
        version = health.get("version")
        return {
            "status": status,
            "image": f"tela {version} (host systemd)" if version else "host systemd",
            "uptime": None,
        }
    except Exception:
        return {"status": "stopped", "image": None, "uptime": None}


def _unit_action(name: str, verb: str) -> dict:
    unit = HOST_UNITS.get(name)
    if not unit:
        raise HTTPException(status_code=404, detail=f"Unknown host unit '{name}'.")
    if not os.path.exists(_BUS_PATH):
        raise HTTPException(
            status_code=503,
            detail=f"systemd user bus not mounted at {_BUS_PATH}; cannot control '{unit}'.",
        )
    env = dict(os.environ, SYSTEMD_USER_BUS=_BUS_PATH, SYSTEMD_USER_UID=str(_HOST_UID))
    try:
        proc = subprocess.run(
            [sys.executable, "-c", _CHILD_SCRIPT, verb, unit],
            capture_output=True, text=True, timeout=20, env=env,
        )
    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=504, detail=f"Timed out {verb}ing '{unit}'.")
    try:
        result = json.loads(proc.stdout.strip().splitlines()[-1])
    except Exception:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to {verb} '{unit}': {(proc.stderr or proc.stdout).strip()[-300:]}",
        )
    return {"detail": f"{verb.capitalize()}ed {unit}"}


def start_host_unit(name: str) -> dict:
    return _unit_action(name, "start")


def stop_host_unit(name: str) -> dict:
    return _unit_action(name, "stop")


def restart_host_unit(name: str) -> dict:
    return _unit_action(name, "restart")