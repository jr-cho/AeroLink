"""Async persistence on SQLite: aircraft registry, screen sessions, route requests, planned flights, telemetry.

WAL mode and a busy timeout are set on every connection; telemetry is written in batches (``insert_telemetry``).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from aerolink.service.db import (
    ACTIVE_STATUSES,
    aircraft,
    metadata,
    planned_flights,
    route_requests,
    screen_sessions,
    telemetry,
)

SECRET_COLUMNS = ("pairing_hash", "salt", "device_token_hash")  # code_epoch is a counter, not a secret
PUBLIC_AIRCRAFT_COLUMNS = [c for c in aircraft.c if c.name not in SECRET_COLUMNS]
BUSY_TIMEOUT_MS = 5000


def now() -> datetime:
    return datetime.now(UTC)


def aware(t: datetime | None) -> datetime | None:
    """SQLite drops the zone; everything stored is UTC."""
    if t is None:
        return None
    return t if t.tzinfo else t.replace(tzinfo=UTC)


class Store:
    def __init__(self, engine: AsyncEngine):
        self.engine = engine

    @classmethod
    def connect(cls, url: str) -> Store:
        engine = create_async_engine(url)
        if engine.dialect.name == "sqlite":

            @event.listens_for(engine.sync_engine, "connect")
            def _pragmas(dbapi_conn, _record) -> None:  # noqa: ANN001 - DBAPI connection
                cur = dbapi_conn.cursor()
                cur.execute("PRAGMA journal_mode=WAL")
                cur.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
                cur.execute("PRAGMA synchronous=NORMAL")
                cur.close()

        return cls(engine)

    async def create_all(self) -> None:
        """Tests and throwaway databases only; real databases use ``alembic upgrade head``."""
        async with self.engine.begin() as c:
            await c.run_sync(metadata.create_all)

    async def close(self) -> None:
        await self.engine.dispose()

    async def ping(self) -> bool:
        try:
            async with self.engine.connect() as c:
                await c.execute(sa.text("SELECT 1"))
            return True
        except Exception:  # noqa: BLE001 - any failure means "not ready"
            return False

    # --- aircraft registry ------------------------------------------------------------
    async def upsert_demo_aircraft(self, ids_and_callsigns: list[tuple[str, str]]) -> None:
        """Register the scenario's idle demo aircraft; remove demo aircraft the scenario no longer has."""
        keep = [i for i, _ in ids_and_callsigns]
        async with self.engine.begin() as c:
            gone = sa.select(aircraft.c.id).where(aircraft.c.kind == "demo", aircraft.c.id.not_in(keep))
            await c.execute(sa.delete(screen_sessions).where(screen_sessions.c.aircraft_id.in_(gone)))
            await c.execute(sa.delete(aircraft).where(aircraft.c.kind == "demo", aircraft.c.id.not_in(keep)))
            have = {r[0] for r in (await c.execute(sa.select(aircraft.c.id))).all()}
            for aid, callsign in ids_and_callsigns:
                if aid in have:
                    await c.execute(sa.update(aircraft).where(aircraft.c.id == aid).values(callsign=callsign))
                else:
                    await c.execute(
                        sa.insert(aircraft).values(id=aid, callsign=callsign, kind="demo", created_at=now())
                    )

    async def register_unit(
        self, aircraft_id: str, callsign: str, pairing_hash: str, salt: str, token_hash: str
    ) -> None:
        """Register (or re-provision) a physical unit; its old screens are signed out."""
        async with self.engine.begin() as c:
            await c.execute(sa.delete(screen_sessions).where(screen_sessions.c.aircraft_id == aircraft_id))
            await c.execute(sa.delete(aircraft).where(aircraft.c.id == aircraft_id))
            await c.execute(
                sa.insert(aircraft).values(
                    id=aircraft_id,
                    callsign=callsign,
                    kind="unit",
                    pairing_hash=pairing_hash,
                    salt=salt,
                    device_token_hash=token_hash,
                    created_at=now(),
                )
            )

    async def get_aircraft(self, aircraft_id: str, secrets: bool = False) -> dict[str, Any] | None:
        cols = list(aircraft.c) if secrets else PUBLIC_AIRCRAFT_COLUMNS
        async with self.engine.connect() as c:
            row = (await c.execute(sa.select(*cols).where(aircraft.c.id == aircraft_id))).mappings().first()
        return dict(row) if row else None

    async def list_aircraft(self) -> list[dict[str, Any]]:
        async with self.engine.connect() as c:
            rows = (await c.execute(sa.select(*PUBLIC_AIRCRAFT_COLUMNS).order_by(aircraft.c.id))).mappings().all()
        return [dict(r) for r in rows]

    async def callsign_taken(self, callsign: str, aircraft_id: str) -> bool:
        async with self.engine.connect() as c:
            q = sa.select(aircraft.c.id).where(aircraft.c.callsign == callsign, aircraft.c.id != aircraft_id)
            return (await c.execute(q)).first() is not None

    async def set_pairing(self, aircraft_id: str, pairing_hash: str, salt: str) -> bool:
        """New code hash; every screen of the aircraft is signed out. False if unknown."""
        async with self.engine.begin() as c:
            res = await c.execute(
                sa.update(aircraft).where(aircraft.c.id == aircraft_id).values(pairing_hash=pairing_hash, salt=salt)
            )
            if res.rowcount != 1:
                return False
            await c.execute(sa.delete(screen_sessions).where(screen_sessions.c.aircraft_id == aircraft_id))
        return True

    async def rotate_demo_code(self, aircraft_id: str) -> int | None:
        """A demo aircraft's next code: bump its rotation counter (the code is derived from it), sign its screens out.
        Returns the new counter, None if unknown."""
        async with self.engine.begin() as c:
            res = await c.execute(
                sa.update(aircraft)
                .where(aircraft.c.id == aircraft_id, aircraft.c.kind == "demo")
                .values(code_epoch=aircraft.c.code_epoch + 1, pairing_hash=None, salt=None)
            )
            if res.rowcount != 1:
                return None
            await c.execute(sa.delete(screen_sessions).where(screen_sessions.c.aircraft_id == aircraft_id))
            return (await c.execute(sa.select(aircraft.c.code_epoch).where(aircraft.c.id == aircraft_id))).scalar_one()

    async def set_token_hash(self, aircraft_id: str, token_hash: str) -> bool:
        async with self.engine.begin() as c:
            res = await c.execute(
                sa.update(aircraft).where(aircraft.c.id == aircraft_id).values(device_token_hash=token_hash)
            )
        return res.rowcount == 1

    async def aircraft_for_token(self, token_hash: str) -> str | None:
        async with self.engine.connect() as c:
            row = (await c.execute(sa.select(aircraft.c.id).where(aircraft.c.device_token_hash == token_hash))).first()
        return row[0] if row else None

    # --- screen sessions --------------------------------------------------------------------
    async def add_screen_session(self, token_hash: str, aircraft_id: str, expires_at: datetime) -> None:
        async with self.engine.begin() as c:
            await c.execute(
                sa.delete(screen_sessions).where(screen_sessions.c.expires_at < now())
            )  # housekeeping: expired sessions
            await c.execute(
                sa.insert(screen_sessions).values(
                    token_hash=token_hash, aircraft_id=aircraft_id, created_at=now(), expires_at=expires_at
                )
            )

    async def screen_session(self, token_hash: str) -> dict[str, Any] | None:
        """The live session behind a cookie token hash, or None (unknown or expired)."""
        async with self.engine.connect() as c:
            row = (
                (await c.execute(sa.select(screen_sessions).where(screen_sessions.c.token_hash == token_hash)))
                .mappings()
                .first()
            )
        if row is None or (aware(row["expires_at"]) or now()) <= now():
            return None
        return dict(row)

    async def end_screen_session(self, token_hash: str) -> None:
        async with self.engine.begin() as c:
            await c.execute(sa.delete(screen_sessions).where(screen_sessions.c.token_hash == token_hash))

    async def end_screen_sessions(self, aircraft_id: str) -> int:
        async with self.engine.begin() as c:
            res = await c.execute(sa.delete(screen_sessions).where(screen_sessions.c.aircraft_id == aircraft_id))
        return res.rowcount

    async def screen_counts(self) -> dict[str, int]:
        q = (
            sa.select(screen_sessions.c.aircraft_id, sa.func.count())
            .where(screen_sessions.c.expires_at > now())
            .group_by(screen_sessions.c.aircraft_id)
        )
        async with self.engine.connect() as c:
            return {r[0]: r[1] for r in (await c.execute(q)).all()}

    async def set_screen_ack(self, token_hash: str, version: str) -> None:
        async with self.engine.begin() as c:
            await c.execute(
                sa.update(screen_sessions)
                .where(screen_sessions.c.token_hash == token_hash)
                .values(disclaimer_ack_version=version)
            )

    # --- route requests --------------------------------------------------------------------------
    async def save_route_request(
        self, request_id: str, aircraft_id: str, origin: str | None, destination: str, response: dict[str, Any]
    ) -> None:
        async with self.engine.begin() as c:
            await c.execute(
                sa.insert(route_requests).values(
                    request_id=request_id,
                    aircraft_id=aircraft_id,
                    origin=origin,
                    destination=destination,
                    created_at=now(),
                    response=response,
                )
            )

    async def get_route_request(self, request_id: str) -> dict[str, Any] | None:
        async with self.engine.connect() as c:
            row = (
                (await c.execute(sa.select(route_requests).where(route_requests.c.request_id == request_id)))
                .mappings()
                .first()
            )
        return dict(row) if row else None

    # --- planned flights -----------------------------------------------------------------------------
    async def insert_flight(self, row: dict[str, Any]) -> None:
        async with self.engine.begin() as c:
            await c.execute(sa.insert(planned_flights).values(**row, updated_at=now()))

    async def update_flight(self, flight_id: str, **values: Any) -> None:
        async with self.engine.begin() as c:
            await c.execute(
                sa.update(planned_flights)
                .where(planned_flights.c.flight_id == flight_id)
                .values(**values, updated_at=now())
            )

    async def get_flight(self, flight_id: str) -> dict[str, Any] | None:
        async with self.engine.connect() as c:
            row = (
                (await c.execute(sa.select(planned_flights).where(planned_flights.c.flight_id == flight_id)))
                .mappings()
                .first()
            )
        return dict(row) if row else None

    async def list_flights(
        self, active: bool = False, aircraft_id: str | None = None, limit: int = 500
    ) -> list[dict[str, Any]]:
        q = sa.select(planned_flights).order_by(planned_flights.c.departure_s.desc()).limit(limit)
        if active:
            q = q.where(planned_flights.c.status.in_(ACTIVE_STATUSES))
        if aircraft_id is not None:
            q = q.where(planned_flights.c.aircraft_id == aircraft_id)
        async with self.engine.connect() as c:
            return [dict(r) for r in (await c.execute(q)).mappings().all()]

    async def end_active_flights(self, status: str = "ended") -> int:
        async with self.engine.begin() as c:
            res = await c.execute(
                sa.update(planned_flights)
                .where(planned_flights.c.status.in_(ACTIVE_STATUSES))
                .values(status=status, updated_at=now())
            )
        return res.rowcount

    # --- telemetry -------------------------------------------------------------------------------------
    async def insert_telemetry(self, rows: list[dict[str, Any]]) -> None:
        if not rows:
            return
        async with self.engine.begin() as c:
            await c.execute(sa.insert(telemetry), rows)

    async def recent_telemetry(self, aircraft_id: str, limit: int = 600) -> list[dict[str, Any]]:
        q = (
            sa.select(telemetry)
            .where(telemetry.c.aircraft_id == aircraft_id)
            .order_by(telemetry.c.timestamp.desc())
            .limit(limit)
        )
        async with self.engine.connect() as c:
            return [dict(r) for r in reversed((await c.execute(q)).mappings().all())]

    async def purge_telemetry(self, older_than_days: float) -> int:
        cutoff = now() - timedelta(days=older_than_days)
        async with self.engine.begin() as c:
            res = await c.execute(sa.delete(telemetry).where(telemetry.c.timestamp < cutoff))
        return res.rowcount
