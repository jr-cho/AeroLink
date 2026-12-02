"""WebSockets: ``WS /ws/live`` (Ops) and ``WS /ws/pilot`` (a paired screen: its own aircraft).

Messages are JSON ``{"type": ..., "payload": ...}``; the client sends nothing (anything it sends is ignored).

====================  =========================================================================================
type                  payload
====================  =========================================================================================
``snapshot``          ``/ws/live``: a ``live-snapshot``; ``/ws/pilot``: a ``pilot-snapshot``. The first message
                      on connect, then every ``WS_SNAPSHOT_SECONDS`` (default 2 s) and at once (at most every
                      0.25 s) when something significant changes: a flight starts, lands, ends or gets its
                      result, a screen pairs or unpairs, the scenario switches
``heartbeat``         ``{"t": <ISO time>}`` every ``WS_HEARTBEAT_SECONDS`` (default 5 s); use it to detect a dead socket
====================  =========================================================================================

Each client has a bounded queue; a client that cannot keep up is dropped (close code 1013). A session that ends (Ops
logout, expiry, code rotation, unpair) closes the socket with 4401 within one heartbeat. A socket without a valid
session is accepted and closed at once with 4401.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from aerolink.service import pairing
from aerolink.service.auth import ops_session
from aerolink.service.pilot import COOKIE as PILOT_COOKIE
from aerolink.service.runtime import Runtime

log = logging.getLogger("aerolink.ws")
router = APIRouter()
QUEUE_SIZE = 4
MIN_PUSH_GAP_S = 0.25


@dataclass(eq=False)
class Client:
    kind: str  # live | pilot
    aircraft_id: str | None = None
    queue: asyncio.Queue[str] = field(default_factory=lambda: asyncio.Queue(maxsize=QUEUE_SIZE))
    dropped: bool = False


class Hub:
    def __init__(self, rt: Runtime):
        self.rt = rt
        self.clients: set[Client] = set()

    def _push(self, client: Client, text: str) -> None:
        try:
            client.queue.put_nowait(text)
        except asyncio.QueueFull:
            client.dropped = True  # too slow: its writer closes the socket
            self.clients.discard(client)

    def snapshot_for(self, client: Client) -> str | None:
        if client.kind == "live":
            payload: Any = self.rt.live_snapshot()
        else:
            assert client.aircraft_id is not None
            payload = self.rt.pilot_snapshot(client.aircraft_id)
            if payload is None:
                return None
        return json.dumps({"type": "snapshot", "payload": payload.model_dump(mode="json", by_alias=True)})

    def broadcast(self) -> None:
        live_text: str | None = None
        for client in list(self.clients):
            if client.kind == "live":
                live_text = live_text or self.snapshot_for(client)
                text = live_text
            else:
                text = self.snapshot_for(client)
            if text:
                self._push(client, text)

    def heartbeat(self) -> None:
        text = json.dumps({"type": "heartbeat", "payload": {"t": datetime.now(UTC).isoformat()}})
        for client in list(self.clients):
            self._push(client, text)

    async def run(self) -> None:
        """Push snapshots on the cadence and on change; heartbeats; never let an error end the loop."""
        s = self.rt.settings
        loop = asyncio.get_running_loop()
        next_snap = next_beat = loop.time()
        while True:
            try:
                timeout = max(0.0, min(next_snap, next_beat) - loop.time())
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self.rt.changed.wait(), timeout)
                changed = self.rt.changed.is_set()
                self.rt.changed.clear()
                now = loop.time()
                if self.clients and (changed or now >= next_snap):
                    self.rt.refresh_traffic() if changed else None
                    self.broadcast()
                    next_snap = now + s.ws_snapshot_seconds
                elif now >= next_snap:
                    next_snap = now + s.ws_snapshot_seconds
                if now >= next_beat:
                    self.heartbeat()
                    next_beat = now + s.ws_heartbeat_seconds
                if changed:
                    await asyncio.sleep(MIN_PUSH_GAP_S)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("websocket broadcast failed")
                await asyncio.sleep(1.0)


async def _serve(ws: WebSocket, hub: Hub, client: Client, valid) -> None:
    await ws.accept()
    hub.clients.add(client)
    first = hub.snapshot_for(client)
    if first:
        client.queue.put_nowait(first)

    async def reader() -> None:
        try:
            while True:
                await ws.receive_text()  # the client sends nothing we use; this ends on disconnect
        except WebSocketDisconnect:
            return

    gone = asyncio.create_task(reader())
    try:
        while not client.dropped and not gone.done():
            nxt = asyncio.create_task(client.queue.get())
            await asyncio.wait({nxt, gone}, return_when=asyncio.FIRST_COMPLETED)
            if not nxt.done():
                nxt.cancel()
                break
            await ws.send_text(nxt.result())
            if not await valid():
                await ws.close(code=4401)
                return
        if client.dropped:
            await ws.close(code=1013)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        hub.clients.discard(client)
        gone.cancel()
        with contextlib.suppress(asyncio.CancelledError, WebSocketDisconnect, RuntimeError):
            await gone


@router.websocket("/ws/live")
async def ws_live(ws: WebSocket) -> None:
    if ops_session(ws) is None:
        await ws.accept()
        await ws.close(code=4401)
        return

    async def valid() -> bool:
        return ops_session(ws) is not None

    await _serve(ws, ws.app.state.hub, Client("live"), valid)


@router.websocket("/ws/pilot")
async def ws_pilot(ws: WebSocket) -> None:
    rt: Runtime = ws.app.state.rt
    token = ws.cookies.get(PILOT_COOKIE)
    session = await rt.store.screen_session(pairing.token_hash(token)) if token else None
    if session is None:
        await ws.accept()
        await ws.close(code=4401)
        return

    async def valid() -> bool:
        assert token is not None
        return await rt.store.screen_session(pairing.token_hash(token)) is not None

    await _serve(ws, ws.app.state.hub, Client("pilot", session["aircraft_id"]), valid)
