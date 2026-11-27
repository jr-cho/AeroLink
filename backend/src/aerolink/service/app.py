"""FastAPI application: settings, store, planner, runtime, the in-process simulator and the background loops."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from aerolink.network import Network
from aerolink.service import auth
from aerolink.service.api import router as api_router
from aerolink.service.live_ws import Hub
from aerolink.service.live_ws import router as ws_router
from aerolink.service.pilot import router as pilot_router
from aerolink.service.planner import Planner
from aerolink.service.reroute import CHECK_S, check_all
from aerolink.service.reroute import router as reroute_router
from aerolink.service.runtime import Runtime
from aerolink.service.settings import Settings
from aerolink.service.sim_driver import SimDriver, demo_homes
from aerolink.service.store import Store
from aerolink.sim.scenarios import load_scenario

log = logging.getLogger("aerolink.service")


async def end_stale_flights(rt: Runtime) -> int:
    """After a restart: flights of the previous run that cannot be resumed are ended (logged with reason=restart).
    That is every scripted (``sim``) flight and every flight of a demo aircraft (the simulator starts again and the demo
    aircraft are idle at their home pads); a physical unit's flights go on (its telemetry drives them)."""
    n = 0
    for row in list(rt.active_flights()):
        if row["source"] == "sim" or rt.kind_of(row["aircraft_id"]) == "demo":
            await rt.set_flight(row["flight_id"], status="ended")
            log.info("flight %s of %s ended: reason=restart", row["flight_id"], row["aircraft_id"])
            n += 1
    return n


def _error(status: int, error: str, message: str, **extra: Any) -> JSONResponse:
    return JSONResponse({"detail": {"error": error, "message": message, **extra}}, status_code=status)


async def _every(seconds: float, fn) -> None:
    while True:
        await asyncio.sleep(seconds)
        try:
            await fn()
        except Exception:
            log.exception("loop %s failed", getattr(fn, "__name__", fn))


def create_app(settings: Settings | None = None, store: Store | None = None, run_sim: bool = True) -> FastAPI:
    settings = settings or Settings.from_env()
    for noisy in ("aiosqlite", "sqlalchemy.engine"):  # at DEBUG/INFO these log every SQL statement with its values
        logging.getLogger(noisy).setLevel(logging.WARNING)  # (password and token hashes, pairing code hashes)
    sim_on = run_sim and settings.sim_enabled

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        st = store or Store.connect(settings.database_url)
        await (
            st.create_all()
        )  # a no-op on a migrated database (``alembic upgrade head`` runs before the service starts)
        network = await asyncio.to_thread(Network.from_geojson, settings.network_file)
        planner = await asyncio.to_thread(Planner, network, settings)  # loads the forecaster (gbm, else cv)
        rt = Runtime(settings, st, planner)
        app.state.settings, app.state.rt, app.state.hub = settings, rt, Hub(rt)
        auth.warn_unconfigured(settings)
        if not settings.pairing_secret:
            log.warning("PAIRING_SECRET is not set: demo aircraft codes will not survive a restart")
            object.__setattr__(settings, "pairing_secret", __import__("secrets").token_hex(16))
        await rt.load_flights()
        # the scenario's idle demo aircraft are pairable even when the simulator is off (sim.post feeds them)
        try:
            homes = demo_homes(
                await asyncio.to_thread(load_scenario, settings.scenarios_dir / f"{settings.sim_scenario}.yaml")
            )
            from aerolink.service.devices import demo_callsign

            await st.upsert_demo_aircraft([(a, demo_callsign(a)) for a in sorted(homes)])
        except (OSError, ValueError):
            log.warning("scenario %s not found: no demo aircraft registered", settings.sim_scenario)
        await rt.refresh_registry()
        await end_stale_flights(rt)  # needs the registry (which aircraft are demo)
        rt.refresh_traffic()
        tasks = [asyncio.create_task(app.state.hub.run(), name="ws-hub")]

        async def refresh_forecast() -> None:
            await asyncio.to_thread(rt.refresh_traffic)
            rt.changed.set()

        async def housekeeping() -> None:
            rt.expire_tracks()
            await rt.refresh_registry()
            await rt.track_unit_flights()

        async def reroute_check() -> None:
            await check_all(rt)

        async def purge() -> None:
            n = await st.purge_telemetry(settings.telemetry_retention_days)
            if n:
                log.info("purged %d telemetry rows", n)

        async def flush() -> None:
            await rt.flush_telemetry()

        tasks += [
            asyncio.create_task(_every(settings.forecast_refresh_seconds, refresh_forecast)),
            asyncio.create_task(_every(1.0, flush)),
            asyncio.create_task(_every(2.0, housekeeping)),
            asyncio.create_task(_every(CHECK_S, reroute_check)),
            asyncio.create_task(_every(3600.0, purge)),
        ]
        await purge()
        if sim_on:
            rt.sim = SimDriver(rt)
            await rt.sim.start(settings.sim_scenario)
        try:
            yield
        finally:
            if rt.sim is not None:
                await rt.sim.stop()
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await rt.flush_telemetry(everything=True)
            if store is None:
                await st.close()

    app = FastAPI(title="AeroLink backend", version="0.2.0", lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def _bad_request(_r: Request, e: RequestValidationError) -> JSONResponse:
        errors = [{"loc": [str(x) for x in d["loc"]], "message": d["msg"]} for d in e.errors()][:20]
        return _error(422, "invalid_request", "the request body or parameters failed validation", errors=errors)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_r: Request, e: StarletteHTTPException) -> JSONResponse:
        if isinstance(e.detail, dict) and "error" in e.detail:
            return JSONResponse({"detail": e.detail}, status_code=e.status_code, headers=e.headers)
        names = {404: "not_found", 405: "method_not_allowed"}
        return _error(e.status_code, names.get(e.status_code, "http_error"), str(e.detail))

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, e: Exception) -> JSONResponse:
        log.error("unhandled error on %s %s", request.method, request.url.path, exc_info=e)
        return _error(500, "internal_error", "something went wrong on the server")

    if settings.dev_cors:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=[settings.dev_cors],
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    @app.get("/healthz")
    async def healthz() -> dict[str, bool]:
        """Liveness: the process answers. No database call."""
        return {"ok": True}

    @app.get("/readyz")
    async def readyz() -> dict[str, Any]:
        """Ready: database reachable, the forecaster in use (``cv`` with ``degraded: true`` when ``aerolink-gbm`` could
        not load), the model version, the simulator state and which Ops users can log in. No secrets."""
        rt: Runtime = app.state.rt
        db_ok = await rt.store.ping()
        return {
            "status": "ok" if db_ok else "not_ready",
            "ready": db_ok,
            "db": db_ok,
            "forecaster": rt.planner.forecaster.name,
            "degraded": rt.planner.degraded,
            "model_version": rt.planner.model_version,
            "sim": rt.sim_info().model_dump(mode="json"),
            "ops_users_configured": auth.configured_users(settings),
            "demo_flight_failures": rt.demo_flight_failures,
            "uptime_s": round(time.monotonic() - rt.started, 1),
        }

    app.include_router(api_router)
    app.include_router(auth.router)
    app.include_router(pilot_router)
    app.include_router(reroute_router)
    app.include_router(ws_router)
    return app


def migrate(settings: Settings) -> None:
    """``alembic upgrade head`` against ``settings.database_url`` (creates the SQLite file's folder first)."""
    from alembic import command
    from alembic.config import Config

    url = settings.database_url
    if url.startswith("sqlite") and ":memory:" not in url:
        Path(url.split(":///", 1)[1]).parent.mkdir(parents=True, exist_ok=True)
    cfg = Config(str(Path(__file__).resolve().parents[3] / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")
