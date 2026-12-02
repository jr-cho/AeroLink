"""Ops login: two fixed users, ``Admin`` and ``Judge``, with the same access. Their passwords are secret.

The backend never sees a password except at login and never stores one: it reads two scrypt **hashes** from the
environment (``OPS_ADMIN_PASSWORD_HASH``, ``OPS_JUDGE_PASSWORD_HASH``). The hash is written as exactly
``scrypt:<salt_hex>:<hash_hex>`` (no ``$``, which Docker Compose would interpolate in an env file). Make one with::

    python -m aerolink.service.auth hash            # prompts twice (hidden input), prints only the hash
    printf '%s\\n' "$PW" | python -m aerolink.service.auth hash --stdin    # one line from stdin, no prompt

A user whose hash is unset or malformed cannot log in (the same 401 as a wrong password); ``/readyz`` lists who can.

``POST /api/auth/login``  ``{username, password}`` -> 200 ``{username, name, expires_at}`` and the cookie
``aerolink_ops`` (HTTP-only, SameSite=Strict, Secure unless ``AEROLINK_COOKIE_SECURE=0``, 12 h). Any failure is the same
401 ``invalid_login``. Wrong attempts are limited per username (5 per 60 s) and per client address (20 per 60 s):
429 ``too_many_attempts``. ``POST /api/auth/logout`` ends the session (always 200). ``GET /api/auth/me`` ->
``{username, name, expires_at, disclaimer_ack_version}`` or 401 ``session_required``. ``POST /api/auth/ack
{version}`` records the one-time AI disclaimer for this login session.

Ops sessions live in memory (a restart signs everyone out; the cookie holds a random token, only its SHA-256 is kept).
"""

from __future__ import annotations

import asyncio
import getpass
import hashlib
import hmac
import logging
import secrets
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response, WebSocket
from pydantic import BaseModel, ConfigDict, Field

from aerolink.service import pairing
from aerolink.service.settings import Settings

COOKIE = "aerolink_ops"
SESSION_TTL_S = 12 * 3600
OPS_USERS = ("Admin", "Judge")  # the only two Ops usernames; defined once, here
MAX_PASSWORD_LENGTH = 256  # scrypt would happily chew on a megabyte; nobody needs one
USER_MAX_FAILURES, IP_MAX_FAILURES = 5, 20
MAX_SESSIONS = 100
log = logging.getLogger("aerolink.auth")

router = APIRouter()


# --- hashes ---------------------------------------------------------------------------------------------
def hash_password(password: str, salt: bytes | None = None) -> str:
    """``scrypt:<salt_hex>:<hash_hex>``: the format of the OPS_*_PASSWORD_HASH variables."""
    salt = secrets.token_bytes(16) if salt is None else salt
    return f"scrypt:{salt.hex()}:{hashlib.scrypt(password.encode(), salt=salt, **pairing.SCRYPT).hex()}"


def parse_hash(stored: str) -> tuple[bytes, bytes] | None:
    """(salt, hash) of a well-formed stored hash, else None."""
    parts = stored.strip().split(":")
    if len(parts) != 3 or parts[0] != "scrypt":
        return None
    try:
        salt, digest = bytes.fromhex(parts[1]), bytes.fromhex(parts[2])
    except ValueError:
        return None
    return (salt, digest) if salt and len(digest) == pairing.SCRYPT["dklen"] else None


_DUMMY_SALT = bytes(16)
_DUMMY_DIGEST = hashlib.scrypt(b"-", salt=_DUMMY_SALT, **pairing.SCRYPT)  # an unusable user costs the same scrypt


def verify_password(password: str, stored: str) -> bool:
    """True only for a well-formed stored hash that matches. Always spends one scrypt, even for a bad hash."""
    parsed = parse_hash(stored)
    salt, digest = parsed if parsed else (_DUMMY_SALT, _DUMMY_DIGEST)
    got = hashlib.scrypt(password.encode(), salt=salt, **pairing.SCRYPT)
    return hmac.compare_digest(got, digest) and parsed is not None


def stored_hash(settings: Settings, username: str) -> str:
    return {"admin": settings.ops_admin_password_hash, "judge": settings.ops_judge_password_hash}.get(
        username.lower(), ""
    )


def configured_users(settings: Settings) -> list[str]:
    """The Ops users that have a well-formed hash (and can therefore log in)."""
    return [u for u in OPS_USERS if parse_hash(stored_hash(settings, u))]


def canonical_user(username: str) -> str | None:
    """``Admin`` or ``Judge`` for the typed name (case and surrounding spaces forgiven), else None."""
    u = username.strip().lower()
    return next((n for n in OPS_USERS if n.lower() == u), None)


def warn_unconfigured(settings: Settings) -> None:
    """Logged once at startup. Never names or prints a password or a hash."""
    missing = [u for u in OPS_USERS if u not in configured_users(settings)]
    if missing:
        log.warning("Ops login is disabled for %s: no valid password hash is configured", ", ".join(missing))


# --- sessions ---------------------------------------------------------------------------------------------
@dataclass
class OpsSession:
    username: str
    expires_at: datetime
    disclaimer_ack_version: str | None = None


class OpsSessions:
    """In-memory Ops sessions keyed by the SHA-256 of the cookie token."""

    def __init__(self) -> None:
        self._by_hash: dict[str, OpsSession] = {}

    def add(self, token: str, username: str) -> OpsSession:
        self._prune()
        if len(self._by_hash) >= MAX_SESSIONS:  # drop the oldest rather than grow without bound
            oldest = min(self._by_hash, key=lambda k: self._by_hash[k].expires_at)
            del self._by_hash[oldest]
        s = OpsSession(username, datetime.now(UTC) + timedelta(seconds=SESSION_TTL_S))
        self._by_hash[pairing.token_hash(token)] = s
        return s

    def get(self, token: str | None) -> OpsSession | None:
        if not token:
            return None
        s = self._by_hash.get(pairing.token_hash(token))
        if s is not None and s.expires_at <= datetime.now(UTC):
            del self._by_hash[pairing.token_hash(token)]
            return None
        return s

    def end(self, token: str | None) -> None:
        if token:
            self._by_hash.pop(pairing.token_hash(token), None)

    def _prune(self) -> None:
        now = datetime.now(UTC)
        for k in [k for k, s in self._by_hash.items() if s.expires_at <= now]:
            del self._by_hash[k]


def sessions(app_state: Any) -> OpsSessions:
    if getattr(app_state, "ops_sessions", None) is None:
        app_state.ops_sessions = OpsSessions()
    return app_state.ops_sessions


def client_address(request: Request) -> str:
    """The caller's address: Caddy puts the real one first in X-Forwarded-For (the backend is not exposed directly)."""
    fwd = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    return fwd or (request.client.host if request.client else "unknown")


class Limiters:
    """Failed-login limits, one per username and one per address (same sliding window as pairing)."""

    def __init__(self, clock=None) -> None:
        kw = {"clock": clock} if clock else {}
        self.user = pairing.RateLimiter(max_failures=USER_MAX_FAILURES, **kw)
        self.ip = pairing.RateLimiter(max_failures=IP_MAX_FAILURES, **kw)


def _limiters(request: Request) -> Limiters:
    st = request.app.state
    if getattr(st, "login_limiters", None) is None:
        st.login_limiters = Limiters()
    return st.login_limiters


def err(status: int, code: str, message: str, headers: dict[str, str] | None = None) -> HTTPException:
    return HTTPException(status, {"error": code, "message": message}, headers=headers)


def ops_session(request: Request | WebSocket) -> OpsSession | None:
    return sessions(request.app.state).get(request.cookies.get(COOKIE))


async def require_ops(request: Request) -> str:
    """FastAPI dependency: the logged-in Ops username (``Admin`` or ``Judge``), or 401."""
    s = ops_session(request)
    if s is None:
        raise err(401, "session_required", "sign in to AeroLink Ops")
    return s.username


# --- endpoints -------------------------------------------------------------------------------------------------
class LoginBody(BaseModel):
    model_config = ConfigDict(extra="ignore")
    username: str = Field(max_length=64)
    password: str


@router.post("/api/auth/login")
async def login(request: Request, response: Response, body: LoginBody) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    lim, ip = _limiters(request), client_address(request)
    key = body.username.strip().lower()[:64]
    if lim.user.blocked(key) or lim.ip.blocked(ip):
        raise err(429, "too_many_attempts", "too many attempts; wait a minute", {"Retry-After": "60"})
    user = canonical_user(body.username)
    good = False
    if len(body.password) <= MAX_PASSWORD_LENGTH:  # scrypt is slow: off the event loop
        good = await asyncio.to_thread(verify_password, body.password, stored_hash(settings, user or ""))
    if not (good and user):
        lim.user.fail(key)
        lim.ip.fail(ip)
        raise err(401, "invalid_login", "Wrong username or password")
    lim.user.reset(key)
    token = pairing.new_token()
    s = sessions(request.app.state).add(token, user)
    response.set_cookie(
        COOKIE, token, max_age=SESSION_TTL_S, httponly=True, secure=settings.cookie_secure, samesite="strict", path="/"
    )
    log.info("Ops login: %s", user)
    return {
        "username": user,
        "name": user,
        "expires_at": s.expires_at.isoformat(),
        "disclaimer_ack_version": s.disclaimer_ack_version,
    }


@router.post("/api/auth/logout")
async def logout(request: Request, response: Response) -> dict[str, bool]:
    sessions(request.app.state).end(request.cookies.get(COOKIE))
    response.delete_cookie(
        COOKIE, path="/", httponly=True, secure=request.app.state.settings.cookie_secure, samesite="strict"
    )
    return {"ok": True}


@router.get("/api/auth/me")
async def me(request: Request) -> dict[str, Any]:
    """Who is signed in and until when; ``disclaimer_ack_version`` is null until this login acknowledged the notice."""
    s = ops_session(request)
    if s is None:
        raise err(401, "session_required", "sign in to AeroLink Ops")
    return {
        "username": s.username,
        "name": s.username,
        "expires_at": s.expires_at.isoformat(),
        "disclaimer_ack_version": s.disclaimer_ack_version,
    }


# --- the hash CLI -------------------------------------------------------------------------------------------------
def read_password(use_stdin: bool) -> str:
    """The password, never from an argument: one line of stdin (no prompt) or two hidden prompts that must match."""
    if use_stdin:
        line = sys.stdin.readline()
        if not line.strip("\r\n"):
            raise SystemExit("error: no password on stdin")
        return line.rstrip("\r\n")
    if not sys.stdin.isatty():
        raise SystemExit("error: stdin is not a terminal; use --stdin to pipe the password in")
    first = getpass.getpass("Password: ")
    if getpass.getpass("Repeat password: ") != first:
        raise SystemExit("error: the passwords do not match")
    if not first:
        raise SystemExit("error: empty password")
    return first


def main(argv: list[str] | None = None) -> None:
    import argparse

    ap = argparse.ArgumentParser(prog="python -m aerolink.service.auth", description="Ops password hashing")
    sub = ap.add_subparsers(dest="cmd", required=True)
    h = sub.add_parser("hash", help="print the scrypt hash of a password (only the hash goes to stdout)")
    h.add_argument("--stdin", action="store_true", help="read exactly one line from stdin, no prompt")
    args = ap.parse_args(argv)
    if args.cmd == "hash":
        print(hash_password(read_password(args.stdin)))


if __name__ == "__main__":
    main()
