#!/usr/bin/env python3
"""End-to-end checks against a running AeroLink stack, through Caddy. Called by scripts/e2e.sh.

    uv run --project backend python scripts/e2e_check.py

Environment:
    E2E_BASE          base URL of Caddy (default https://localhost)
    E2E_OPS_PASSWORD  the Judge password. Read from the environment only: never stored, printed or logged.
Exit status 0 when every check passes. Checks that cannot run (no basemap file) are reported "skipped", not passed.
"""

from __future__ import annotations

import asyncio
import json
import os
import ssl
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import websockets

BASE = os.environ.get("E2E_BASE", "https://localhost").rstrip("/")
PASSWORD = os.environ.get("E2E_OPS_PASSWORD", "")
REPO = Path(__file__).resolve().parents[1]
RESULTS: list[tuple[str, str, str]] = []  # (status, name, detail)


def record(status: str, name: str, detail: str = "") -> None:
    RESULTS.append((status, name, detail))
    print(f"[{status:4}] {name}" + (f": {detail}" if detail else ""), flush=True)


def check(name: str, ok: bool, detail: str = "") -> bool:
    record("PASS" if ok else "FAIL", name, "" if ok else detail)
    return ok


def client() -> httpx.Client:
    return httpx.Client(base_url=BASE, verify=False, timeout=15, follow_redirects=False)


def ws_url(path: str) -> str:
    return BASE.replace("http", "ws", 1) + path


async def ws_first(path: str, cookie: str | None) -> tuple[str, object]:
    """Open a WebSocket through Caddy; return ("message", parsed) or ("closed", close code)."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    headers = {"Cookie": cookie} if cookie else None
    async with websockets.connect(
        ws_url(path), additional_headers=headers, ssl=ctx if BASE.startswith("https") else None
    ) as ws:
        try:
            raw = await asyncio.wait_for(ws.recv(), 20)
        except websockets.ConnectionClosed as e:
            return "closed", e.rcvd.code if e.rcvd else None
        return "message", json.loads(raw)


def ws_first_sync(path: str, cookie: str | None) -> tuple[str, object]:
    return asyncio.run(ws_first(path, cookie))


def restart_backend() -> bool:
    """``docker compose restart backend`` on the throwaway stack that scripts/e2e.sh started: its temp env file is in
    AEROLINK_ENV_FILE (exported only in --throwaway mode) and its project is E2E_PROJECT (default aerolink-e2e)."""
    import subprocess

    project = os.environ.get("E2E_PROJECT", "aerolink-e2e")
    cmd = ["docker", "compose", "-p", project, "--env-file", os.environ["AEROLINK_ENV_FILE"], "restart", "backend"]
    return subprocess.run(cmd, capture_output=True, cwd=REPO).returncode == 0


def main() -> int:
    if not PASSWORD:
        print("E2E_OPS_PASSWORD is not set (scripts/e2e.sh --throwaway sets it)", file=sys.stderr)
        return 2
    anon = client()

    # 1. wait until the backend is ready (through Caddy)
    deadline = time.time() + 180
    ready = None
    while time.time() < deadline:
        try:
            r = anon.get("/readyz")
            if r.status_code == 200 and r.json().get("ready"):
                ready = r.json()
                break
        except (httpx.HTTPError, ValueError):
            pass
        time.sleep(2)
    if not check("/readyz ready", ready is not None, "not ready after 180 s"):
        return 1
    check("/readyz lists Judge as able to log in", "Judge" in ready.get("ops_users_configured", []), str(ready))

    # 2. open pages: no credentials, no auth popup
    for path in ("/healthz", "/", "/login", "/device/demo-01", "/api/disclaimer"):
        r = anon.get(path)
        check(f"GET {path} without credentials is 200", r.status_code == 200, str(r.status_code))
        check(f"GET {path} sends no WWW-Authenticate", "www-authenticate" not in r.headers)
    # 3. guarded endpoints without a session
    r = anon.get("/api/state")
    check("GET /api/state without a session is 401", r.status_code == 401, str(r.status_code))
    kind, val = ws_first_sync("/ws/live", None)
    check("/ws/live without a session is closed with 4401", (kind, val) == ("closed", 4401), f"{kind} {val}")

    # 4. Ops login as Judge
    ops = client()
    bad = ops.post("/api/auth/login", json={"username": "Judge", "password": PASSWORD + "x"})
    check("login with a wrong password is 401", bad.status_code == 401, str(bad.status_code))
    r = ops.post("/api/auth/login", json={"username": "Judge", "password": PASSWORD})
    if not check("login as Judge is 200", r.status_code == 200, str(r.status_code)):
        return 1
    check(
        "session cookie is HttpOnly and Secure",
        all(w in r.headers.get("set-cookie", "") for w in ("HttpOnly", "Secure")) or not BASE.startswith("https"),
    )
    cookie = "; ".join(f"{c.name}={c.value}" for c in ops.cookies.jar)
    check("GET /api/auth/me is Judge", ops.get("/api/auth/me").json().get("username") == "Judge")

    # 5. state shows simulated aircraft
    aircraft: list[dict] = []
    for _ in range(30):
        st = ops.get("/api/state")
        aircraft = st.json().get("aircraft", []) if st.status_code == 200 else []
        if aircraft:
            break
        time.sleep(2)
    check("GET /api/state with a session shows simulated aircraft", len(aircraft) > 0, "no aircraft after 60 s")

    # 6. routes
    rows = ops.get("/api/aircraft").json()
    demo = next((a for a in rows if a["kind"] == "demo"), None)
    check("GET /api/aircraft lists a demo aircraft", demo is not None)
    if demo:
        req = {
            "schema_version": "5.0",
            "message_id": str(uuid.uuid4()),
            "request_id": str(uuid.uuid4()),
            "aircraft_id": demo["id"],
            "timestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "destination_node": "ev-orl",
        }
        r = ops.post("/api/routes", json=req)
        body = r.json() if r.status_code == 200 else {}
        routes = body.get("options", [])  # v5 route-response key
        check(
            "POST /api/routes is 200 with ranked options",
            r.status_code == 200 and routes,
            f"{r.status_code} {r.text[:200]}",
        )
        check("one option is_shortest", any(o.get("is_shortest") for o in routes), str([sorted(o) for o in routes][:1]))

    # 7. WebSocket with a session
    kind, val = ws_first_sync("/ws/live", cookie)
    check(
        "/ws/live with a session delivers a snapshot",
        kind == "message" and isinstance(val, dict) and val.get("type") == "snapshot",
        f"{kind} {str(val)[:150]}",
    )

    # 8. QR pairing
    if demo:
        q = ops.get(f"/api/aircraft/{demo['id']}/qr")
        check(
            "GET /api/aircraft/{id}/qr is an SVG",
            q.status_code == 200 and b"<svg" in q.content[:400],
            str(q.status_code),
        )
        url = demo.get("pairing_url")
        if check("the demo aircraft has a pairing URL", bool(url)):
            code = parse_qs(urlparse(url).query).get("code", [""])[0]
            pilot = client()
            r = pilot.post("/api/pair", json={"aircraft_id": demo["id"], "code": code})
            check("POST /api/pair with the QR code is 200", r.status_code == 200, str(r.status_code))
            check("paired screen: GET /api/pilot/me is 200", pilot.get("/api/pilot/me").status_code == 200)
            check(
                "paired screen is not an Ops session (/api/aircraft is 403)",
                pilot.get("/api/aircraft").status_code == 403,
            )
            wrong = client().post("/api/pair", json={"aircraft_id": demo["id"], "code": "WRONGCODE0"})
            check("a wrong pairing code is 401", wrong.status_code == 401, str(wrong.status_code))

    # 8b. restart recovery: the backend restarts, /readyz is 200 again and /ws/live delivers snapshots again
    if os.environ.get("AEROLINK_ENV_FILE"):
        if check("docker compose restart backend", restart_backend(), "the restart command failed"):
            back = None
            for _ in range(60):
                try:
                    r = anon.get("/readyz")
                    if r.status_code == 200 and r.json().get("ready"):
                        back = r.json()
                        break
                except (httpx.HTTPError, ValueError):
                    pass
                time.sleep(2)
            check("after the restart /readyz is 200 and ready", back is not None, "not ready 120 s after the restart")
            # Ops sessions are in memory: a restart signs Ops out, so log in again (as the web app does) and reconnect
            r = ops.post("/api/auth/login", json={"username": "Judge", "password": PASSWORD})
            cookie = "; ".join(f"{c.name}={c.value}" for c in ops.cookies.jar)
            kind, val = ws_first_sync("/ws/live", cookie) if r.status_code == 200 else ("login failed", r.status_code)
            check(
                "after the restart /ws/live delivers a snapshot again",
                kind == "message" and isinstance(val, dict) and val.get("type") == "snapshot",
                f"{kind} {str(val)[:150]}",
            )
    else:
        record("skip", "restart recovery", "AEROLINK_ENV_FILE unset: the real stack is never restarted")

    # 9. logout ends the session
    ops.post("/api/auth/logout")
    check("after logout /api/state is 401", ops.get("/api/state").status_code == 401)

    # 10. basemap Range request (the file is large and git-ignored)
    pm = REPO / "basemap" / "florida.pmtiles"
    if pm.exists():
        r = anon.get("/basemap/florida.pmtiles", headers={"Range": "bytes=0-16383"})
        check("basemap Range request is 206", r.status_code == 206 and len(r.content) == 16384, str(r.status_code))
    else:
        record("skip", "basemap Range request", "basemap/florida.pmtiles is not downloaded (scripts/basemap.sh)")

    failed = [r for r in RESULTS if r[0] == "FAIL"]
    print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks ok, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
