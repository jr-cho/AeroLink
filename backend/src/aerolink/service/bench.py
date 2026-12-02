"""The D10 measurement: API latency and WebSocket lag with the simulator in-process vs replayed by ``sim.post``.

    python -m aerolink.service.bench --mode inproc   --scenario demo_congestion --duration 300 --speed 1
    python -m aerolink.service.bench --mode external --scenario demo_congestion --duration 300 --speed 1

``inproc`` starts the backend with ``SIM_ENABLED=1``. ``external`` starts it with ``SIM_ENABLED=0`` and replays the same
scenario from a separate process (``python -m aerolink.sim.post``) over ``POST /api/telemetry``. Either way the backend
is a real ``python -m aerolink.service`` process on a free port with a throwaway database, throwaway Ops password and
pairing secret (nothing is read from the repo's ``.env``). While it runs the bench makes ``--requests`` calls of
``POST /api/routes`` spread over the duration and listens on ``/ws/live``; the lag of a snapshot is the time the
bench received it minus the ``server_time`` inside it (same machine, same clock). Prints p50/p95/p99 as a table row
and writes the raw numbers to ``--out`` (JSON).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx

from aerolink.service.auth import hash_password
from aerolink.service.settings import REPO

BACKEND = REPO / "backend"
DEST = "ev-water-st"


def pct(values: list[float], q: float) -> float:
    if not values:
        return float("nan")
    s = sorted(values)
    return s[min(len(s) - 1, max(0, round(q / 100 * (len(s) - 1))))]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def ws_lags(url: str, cookie: str, stop: asyncio.Event, out: list[float]) -> None:
    import websockets

    async with websockets.connect(url, additional_headers={"Cookie": cookie}) as ws:
        while not stop.is_set():
            try:
                raw = await asyncio.wait_for(ws.recv(), 1.0)
            except TimeoutError:
                continue
            msg = json.loads(raw)
            if msg.get("type") == "snapshot":
                server = datetime.fromisoformat(msg["payload"]["server_time"])
                out.append((datetime.now(UTC) - server).total_seconds())


async def measure(mode: str, scenario: str, duration: float, speed: float, requests: int) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix="aerolink-bench-"))
    password, secret, port = secrets.token_urlsafe(16), secrets.token_hex(16), free_port()
    env = {
        **os.environ,
        "DATABASE_URL": f"sqlite+aiosqlite:///{tmp}/bench.db",
        "SIM_SCENARIO": scenario,
        "SIM_SPEED": str(speed),
        "SIM_ENABLED": "1" if mode == "inproc" else "0",
        "PAIRING_SECRET": secret,
        "AEROLINK_COOKIE_SECURE": "0",
        "OPS_ADMIN_PASSWORD_HASH": hash_password(password),
        "PORT": str(port),
        "HOST": "127.0.0.1",
        "LOG_LEVEL": "warning",
        "OMP_NUM_THREADS": "1",
    }
    server = subprocess.Popen([sys.executable, "-m", "aerolink.service"], cwd=BACKEND, env=env)
    poster: subprocess.Popen | None = None
    base = f"http://127.0.0.1:{port}"
    try:
        async with httpx.AsyncClient(base_url=base, timeout=30.0) as client:
            for _ in range(120):
                try:
                    if (await client.get("/readyz")).status_code == 200:
                        break
                except httpx.TransportError:
                    pass
                await asyncio.sleep(0.5)
            else:
                raise SystemExit("the backend did not start")
            r = await client.post("/api/auth/login", json={"username": "Admin", "password": password})
            r.raise_for_status()
            cookie = f"aerolink_ops={client.cookies['aerolink_ops']}"
            if mode == "external":
                poster = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "aerolink.sim.post",
                        "--url",
                        base,
                        "--scenario",
                        scenario,
                        "--speed",
                        str(speed),
                    ],
                    cwd=BACKEND,
                    env=env,
                )
            for _ in range(240):  # demo-01 has a position
                st = (await client.get("/api/state")).json()
                if any(a["id"] == "demo-01" for a in st["aircraft"]):
                    break
                await asyncio.sleep(0.5)
            stop, lags = asyncio.Event(), []
            ws_task = asyncio.create_task(ws_lags(f"ws://127.0.0.1:{port}/ws/live", cookie, stop, lags))
            times: list[float] = []
            codes: set[int] = set()
            t0 = time.monotonic()
            for i in range(requests):
                await asyncio.sleep(max(0.0, t0 + i * duration / requests - time.monotonic()))
                body = {
                    "schema_version": "5.0",
                    "message_id": str(uuid.uuid4()),
                    "request_id": str(uuid.uuid4()),
                    "aircraft_id": "demo-01",
                    "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                    "destination_node": DEST,
                }
                t = time.perf_counter()
                resp = await client.post("/api/routes", json=body)
                times.append(time.perf_counter() - t)
                codes.add(resp.status_code)
            await asyncio.sleep(max(0.0, t0 + duration - time.monotonic()))
            stop.set()
            await ws_task
    finally:
        for p in (poster, server):
            if p is not None:
                p.terminate()
                try:
                    p.wait(10)
                except subprocess.TimeoutExpired:
                    p.kill()
    return {
        "mode": mode,
        "scenario": scenario,
        "speed": speed,
        "duration_s": duration,
        "requests": len(times),
        "status_codes": sorted(codes),
        "routes_ms": {q: round(pct(times, q) * 1000, 1) for q in (50, 95, 99)},
        "routes_mean_ms": round(statistics.fmean(times) * 1000, 1) if times else None,
        "ws_snapshots": len(lags),
        "ws_lag_s": {q: round(pct(lags, q), 3) for q in (50, 95, 99)},
        "raw_routes_s": [round(x, 4) for x in times],
        "raw_ws_lag_s": [round(x, 4) for x in lags],
    }


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--mode", choices=["inproc", "external"], required=True)
    ap.add_argument("--scenario", default="demo_congestion")
    ap.add_argument("--duration", type=float, default=300.0, help="seconds of wall time")
    ap.add_argument("--speed", type=float, default=1.0)
    ap.add_argument("--requests", type=int, default=100)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    result = asyncio.run(measure(a.mode, a.scenario, a.duration, a.speed, a.requests))
    if a.out:
        a.out.write_text(json.dumps(result, indent=1))
    show = {k: v for k, v in result.items() if not k.startswith("raw_")}
    print(json.dumps(show, indent=1))


if __name__ == "__main__":
    main()
