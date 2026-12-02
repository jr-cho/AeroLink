"""Paired-screen sessions: a pilot scans an aircraft's QR code (or types its code) and the screen becomes that
aircraft's dashboard (PLAN-Simplify D16). There are no pilot accounts.

``POST /api/pair``  ``{aircraft_id, code}`` (case, spaces and dashes in the code are ignored) -> 200
``{aircraft_id, callsign, expires_at}`` and the cookie ``aerolink_pilot`` (HTTP-only, SameSite=Strict, Secure unless
``AEROLINK_COOKIE_SECURE=0``, 12 h). A wrong code, or an unknown aircraft, is the same 401 ``invalid_code``; 5 wrong
codes per aircraft per 60 s give 429 ``too_many_attempts``. Several screens may pair to one aircraft; a screen is
paired to one aircraft at a time. Rotating the code signs every screen of the aircraft out.

``GET /api/pilot/me`` -> the paired aircraft, its live state, its flight and ``disclaimer_ack_version``.
``POST /api/pilot/logout`` unpairs this screen. ``POST /api/pilot/ack {version}`` records the one-time AI disclaimer
for this screen session.

Guards (used by ``api.py`` and ``live_ws.py``): ``ops`` (an Ops cookie), ``pilot of A`` (a screen paired to A),
``ops|pilot`` (either). No credentials: 401 ``session_required``. A valid credential of the wrong kind or for another
aircraft: 403 ``forbidden``.
"""

from __future__ import annotations

import asyncio
import hmac
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response, WebSocket
from pydantic import BaseModel, ConfigDict, Field

from aerolink.service import pairing
from aerolink.service.auth import client_address, err, ops_session
from aerolink.service.devices import demo_code
from aerolink.service.disclaimer import record_ack
from aerolink.service.runtime import Runtime
from aerolink.service.store import aware

COOKIE = "aerolink_pilot"
SESSION_TTL_S = 12 * 3600

router = APIRouter()


def rt_of(request: Request | WebSocket) -> Runtime:
    return request.app.state.rt


@dataclass
class Principal:
    ops: str | None = None  # Admin | Judge
    pilot: dict[str, Any] | None = None  # the screen session row

    @property
    def aircraft_id(self) -> str | None:
        return self.pilot["aircraft_id"] if self.pilot else None

    @property
    def name(self) -> str:
        return self.ops or (f"pilot of {self.aircraft_id}" if self.pilot else "anonymous")


async def principal(request: Request | WebSocket) -> Principal:
    ops = ops_session(request)
    token = request.cookies.get(COOKIE)
    pilot = await rt_of(request).store.screen_session(pairing.token_hash(token)) if token else None
    return Principal(ops.username if ops else None, pilot)


def _deny(p: Principal) -> HTTPException:
    if p.ops or p.pilot:
        return err(403, "forbidden", "this session may not do that")
    return err(401, "session_required", "sign in to AeroLink Ops or pair this screen with an aircraft")


async def require_ops_or_pilot(request: Request) -> Principal:
    p = await principal(request)
    if not (p.ops or p.pilot):
        raise _deny(p)
    return p


async def require_ops_only(request: Request) -> Principal:
    p = await principal(request)
    if not p.ops:
        raise _deny(p)
    return p


def require_pilot_of(p: Principal, aircraft_id: str) -> None:
    """Raise unless ``p`` is a screen paired to ``aircraft_id`` (an Ops session is not a pilot)."""
    if not (p.pilot and p.pilot["aircraft_id"] == aircraft_id):
        raise _deny(p)


async def require_pilot(request: Request) -> Principal:
    p = await principal(request)
    if not p.pilot:
        raise _deny(p)
    return p


# --- pairing ----------------------------------------------------------------------------------------------------
class PairBody(BaseModel):
    model_config = ConfigDict(extra="ignore")
    aircraft_id: str = Field(max_length=64)
    code: str = Field(max_length=64)


def _limiter(request: Request) -> pairing.RateLimiter:
    st = request.app.state
    if getattr(st, "pair_limiter", None) is None:
        st.pair_limiter = pairing.RateLimiter()
    return st.pair_limiter


def code_matches(settings, row: dict[str, Any], code: str) -> bool:
    """A stored hash (units, rotated demo aircraft) or the demo aircraft's derived code."""
    if row["kind"] == "demo":
        if not settings.pairing_secret:
            return False
        want = demo_code(settings.pairing_secret, row["id"], row.get("code_epoch") or 0)
        return hmac.compare_digest(pairing.normalise(code).encode(), want.encode())
    if row.get("pairing_hash") and row.get("salt"):
        return pairing.verify(code, row["pairing_hash"], row["salt"])
    return False


@router.post("/api/pair")
async def pair(request: Request, response: Response, body: PairBody) -> dict[str, Any]:
    rt = rt_of(request)
    lim, ip = _limiter(request), client_address(request)
    key = body.aircraft_id.lower()
    if lim.blocked(key) or lim.blocked("ip:" + ip):
        raise err(429, "too_many_attempts", "too many wrong codes; wait a minute", {"Retry-After": "60"})
    row = await rt.store.get_aircraft(body.aircraft_id, secrets=True)
    # one scrypt either way, so an unknown aircraft costs the same as a wrong code
    good = await asyncio.to_thread(code_matches, rt.settings, row, body.code) if row else False
    if not row:
        await asyncio.to_thread(pairing.hash_code, body.code, bytes(16))
    if not good or row is None:
        lim.fail(key)
        lim.fail("ip:" + ip)
        raise err(401, "invalid_code", "That code does not match this aircraft")
    lim.reset(key)
    token = pairing.new_token()
    expires = datetime.now(UTC) + timedelta(seconds=SESSION_TTL_S)
    await rt.store.add_screen_session(pairing.token_hash(token), row["id"], expires)
    await rt.refresh_registry()
    rt.changed.set()
    response.set_cookie(
        COOKIE,
        token,
        max_age=SESSION_TTL_S,
        httponly=True,
        secure=rt.settings.cookie_secure,
        samesite="strict",
        path="/",
    )
    return {"aircraft_id": row["id"], "callsign": row["callsign"], "expires_at": expires.isoformat()}


@router.get("/api/pilot/me")
async def me(request: Request) -> dict[str, Any]:
    p = await require_pilot(request)
    rt = rt_of(request)
    assert p.pilot is not None
    aid = p.pilot["aircraft_id"]
    track = rt.live.tracks.get(aid)
    flight = rt.active_flight_of(aid) or rt._last_flight(aid)
    reg = rt.aircraft.get(aid, {})
    return {
        "aircraft_id": aid,
        "callsign": reg.get("callsign"),
        "kind": reg.get("kind"),
        "expires_at": aware(p.pilot["expires_at"]).isoformat(),  # type: ignore
        "disclaimer_ack_version": p.pilot.get("disclaimer_ack_version"),
        "aircraft": rt.live_aircraft(track).model_dump(mode="json") if track else None,
        "flight": rt.flight_body(flight).model_dump(mode="json", by_alias=True) if flight else None,
    }


@router.post("/api/pilot/logout")
async def logout(request: Request, response: Response) -> dict[str, bool]:
    p = await require_pilot(request)
    rt = rt_of(request)
    await rt.store.end_screen_session(pairing.token_hash(request.cookies[COOKIE]))
    await rt.refresh_registry()
    response.delete_cookie(COOKIE, path="/", httponly=True, secure=rt.settings.cookie_secure, samesite="strict")
    assert p.pilot is not None
    return {"ok": True}


class AckBody(BaseModel):
    model_config = ConfigDict(extra="ignore")
    version: str = Field(min_length=1, max_length=32)


@router.post("/api/pilot/ack", status_code=204)
async def ack(request: Request, body: AckBody) -> Response:
    p = await require_pilot(request)
    assert p.pilot is not None
    await rt_of(request).store.set_screen_ack(pairing.token_hash(request.cookies[COOKIE]), body.version)
    record_ack(body.version, by=f"pilot screen of {p.pilot['aircraft_id']}", aircraft_id=p.pilot["aircraft_id"])
    return Response(status_code=204)
