"""The service's shared state and the views over it: registry cache, live aircraft, flights, snapshots.

One ``Runtime`` lives on ``app.state.rt``. ``ingest`` (telemetry in), ``flights`` (the flight book), the planner and
the simulator driver all work through it; the HTTP and WebSocket layers only read it and call into it.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from aerolink import contracts as c
from aerolink.contracts import Telemetry
from aerolink.service.planner import Planner, distance_m, flight_plan, option_eta_by_node, ts
from aerolink.service.settings import Settings
from aerolink.service.state import LiveState, Track, estimate
from aerolink.service.store import Store, aware
from aerolink.sim.state import FlightPlan

log = logging.getLogger("aerolink.runtime")
TELEMETRY_BATCH = 500
FLUSH_S = 1.0
MIN_FLYING_MPS = 3.0
LANDED_NEAR_M = 2000.0


def sim_callsign(aircraft_id: str) -> str:
    return aircraft_id.upper().replace("-", "")[:10]


@dataclass
class Runtime:
    settings: Settings
    store: Store
    planner: Planner
    live: LiveState = field(default_factory=LiveState)
    aircraft: dict[str, dict[str, Any]] = field(default_factory=dict)  # registry rows (public columns) by id
    screens: dict[str, int] = field(default_factory=dict)  # paired screens per aircraft
    flights: dict[str, dict[str, Any]] = field(default_factory=dict)  # flight rows by id (recent + all active)
    traffic: c.Traffic | None = None
    network_json: dict[str, Any] | None = None  # the served GeoJSON, built once
    bbox: tuple[float, float, float, float] | None = None  # the telemetry area (see api.network_bbox)
    demo_flight_failures: int = 0  # demo flights that raised or timed out since start (shown in /readyz)
    sim: Any = None  # SimDriver | None
    changed: asyncio.Event = field(default_factory=asyncio.Event)  # set whenever something worth pushing happened
    buffer: list[dict[str, Any]] = field(default_factory=list)
    started: float = field(default_factory=time.monotonic)
    route_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    offers: dict[str, c.RerouteOffer] = field(default_factory=dict)  # flight id -> the in-flight reroute on offer
    reroute_blocked: dict[str, set[tuple[str, ...]]] = field(default_factory=dict)  # flight id -> declined/unflyable
    reroute_locks: dict[str, asyncio.Lock] = field(default_factory=dict)  # one decision or check at a time per flight

    def __post_init__(self) -> None:
        self.planner.live = self.live  # the planner reads the live tracks for the engine's observed corridors

    # --- registry ---------------------------------------------------------------------------------------------
    async def refresh_registry(self) -> None:
        rows = await self.store.list_aircraft()
        self.aircraft = {r["id"]: r for r in rows}
        self.screens = await self.store.screen_counts()

    # --- telemetry in: the one path (HTTP and the in-process simulator) ----------------------------------------------
    def ingest(self, records: list[Telemetry]) -> dict[str, Any]:
        """Apply validated records to the live tracks and queue them for the batched write. Returns the counts."""
        accepted, dropped = 0, {}
        for rec in records:
            why = self.live.accept(rec)
            if why is not None:
                dropped[why] = dropped.get(why, 0) + 1
                continue
            accepted += 1
            self.buffer.append(
                {
                    "aircraft_id": rec.aircraft_id,
                    "timestamp": rec.timestamp,
                    "lat": rec.lat,
                    "lon": rec.lon,
                    "alt_m": rec.alt_m,
                    "heading_deg": rec.heading_deg,
                    "ground_speed_mps": rec.ground_speed_mps,
                }
            )
        return {"accepted": accepted, "dropped": dropped}

    async def flush_telemetry(self, everything: bool = False) -> int:
        """Write the queued rows in batches of ``TELEMETRY_BATCH`` (every second; ``everything`` at shutdown)."""
        written = 0
        while self.buffer:
            rows, self.buffer = self.buffer[:TELEMETRY_BATCH], self.buffer[TELEMETRY_BATCH:]
            await self.store.insert_telemetry(rows)
            written += len(rows)
            if not everything and written >= TELEMETRY_BATCH * 20:
                break
        return written

    # --- flights -----------------------------------------------------------------------------------------------------
    def active_flights(self) -> list[dict[str, Any]]:
        return [f for f in self.flights.values() if f["status"] in ("planned", "flying")]

    def active_flight_of(self, aircraft_id: str) -> dict[str, Any] | None:
        return next((f for f in self.active_flights() if f["aircraft_id"] == aircraft_id), None)

    def plans(self) -> list[FlightPlan]:
        return [flight_plan(f) for f in self.active_flights()]

    async def add_flight(
        self,
        *,
        aircraft_id: str,
        source: str,
        request_id: str,
        option: c.RouteOption,
        departure_s: float,
        status: str,
        flight_id: str | None = None,
    ) -> dict[str, Any]:
        from uuid import uuid4

        row = {
            "flight_id": flight_id or str(uuid4()),
            "aircraft_id": aircraft_id,
            "source": source,
            "request_id": request_id,
            "path": list(option.path),
            "destination": option.path[-1],
            "departure_s": departure_s,
            "eta_by_node": option_eta_by_node(option),
            "option": option.model_dump(mode="json"),
            "predicted_eta_s": option.eta.time.timestamp(),
            "status": status,
            "result": None,
            "landed_at_s": None,
        }
        await self.store.insert_flight(row)
        self.flights[row["flight_id"]] = row
        self.changed.set()
        return row

    async def set_flight(self, flight_id: str, **values: Any) -> None:
        row = self.flights.get(flight_id)
        if row is None:
            return
        row.update(values)
        await self.store.update_flight(flight_id, **values)
        self.changed.set()

    async def load_flights(self) -> None:
        for row in await self.store.list_flights(active=True):
            self.flights[row["flight_id"]] = row

    def live_eta(self, row: dict[str, Any]) -> datetime | None:
        """Where the aircraft will land at its current speed (None unless it is flying and has a position)."""
        if row["status"] != "flying":
            return None
        track = self.live.tracks.get(row["aircraft_id"])
        if track is None:
            return None
        path = row["path"]
        nxt = self.planner.next_node(path, track.last.lat, track.last.lon)
        p = self.planner.network.nodes[nxt]
        i = path.index(nxt)
        rest = self.planner.network.route_length_m(path[i:]) if i < len(path) - 1 else 0.0
        d_next = distance_m(track.last.lat, track.last.lon, p["lat"], p["lon"])
        return ts(time.time() + (d_next + rest) / max(track.last.ground_speed_mps, 20.0))

    def flight_body(self, row: dict[str, Any]) -> c.Flight:
        result = c.FlightResult.model_validate(row["result"], strict=False) if row.get("result") else None
        return c.Flight(
            schema_version=c.SCHEMA_VERSION,
            flight_id=UUID(row["flight_id"]),
            aircraft_id=row["aircraft_id"],
            status=row["status"],
            option=c.RouteOption.model_validate(row["option"], strict=False),
            predicted_eta=ts(row["predicted_eta_s"]),
            live_eta=self.live_eta(row),
            result=result,
        )

    # --- aircraft views
    def kind_of(self, aircraft_id: str) -> str:
        return self.aircraft[aircraft_id]["kind"] if aircraft_id in self.aircraft else "sim"

    def callsign_of(self, aircraft_id: str) -> str:
        reg = self.aircraft.get(aircraft_id)
        return reg["callsign"] if reg else sim_callsign(aircraft_id)

    def status_of(self, aircraft_id: str, track: Track | None) -> str:
        reg = self.aircraft.get(aircraft_id)
        moving = track is not None and not track.grounded
        if reg is None:
            return "flying" if moving else "parked"
        if self.active_flight_of(aircraft_id) is not None and (
            moving or (self.active_flight_of(aircraft_id) or {})["status"] == "flying"
        ):
            return "flying"
        if moving:
            return "flying"
        return "paired" if self.screens.get(aircraft_id, 0) > 0 else "idle"

    def live_aircraft(self, track: Track) -> c.LiveAircraft:
        m = track.last
        return c.LiveAircraft(
            id=m.aircraft_id,
            callsign=self.callsign_of(m.aircraft_id),
            kind=self.kind_of(m.aircraft_id),  # type: ignore
            lat=m.lat,
            lon=m.lon,
            alt_m=m.alt_m or 0.0,
            heading_deg=m.heading_deg,
            ground_speed_mps=m.ground_speed_mps,
            status=self.status_of(m.aircraft_id, track),  # type: ignore
            last_seen=m.timestamp,
        )

    def sim_info(self) -> c.SimInfo:
        if self.sim is None:
            return c.SimInfo(scenario=self.settings.sim_scenario, state="disabled", sim_time_s=0.0)
        return c.SimInfo(
            scenario=self.sim.scenario_name, state=self.sim.state, sim_time_s=round(self.sim.sim_time_s, 1)
        )

    # --- snapshots
    def traffic_now(self) -> c.Traffic:
        if self.traffic is None:
            self.refresh_traffic()
        assert self.traffic is not None
        return self.traffic

    def refresh_traffic(self) -> c.Traffic:
        now = time.time()
        edges = self.planner.edge_traffic(self.plans(), now)
        self.traffic = c.Traffic(schema_version=c.SCHEMA_VERSION, forecast_time=ts(now), edges=edges)
        return self.traffic

    def live_snapshot(self) -> c.LiveSnapshot:
        tracks = sorted(self.live.tracks.values(), key=lambda t: t.aircraft_id)
        results = [self.flight_body(f) for f in self.flights.values() if f["status"] == "landed" and f.get("result")]
        return c.LiveSnapshot(
            schema_version=c.SCHEMA_VERSION,
            server_time=datetime.now(UTC),
            forecaster=self.planner.forecaster.name,  # type: ignore
            degraded=self.planner.degraded,
            sim=self.sim_info(),
            aircraft=[self.live_aircraft(t) for t in tracks],
            flights=[
                c.FlightSummary(
                    id=UUID(f["flight_id"]),
                    aircraft_id=f["aircraft_id"],
                    path=f["path"],
                    origin=f["path"][0],
                    destination=f["path"][-1],
                    predicted_eta=ts(f["predicted_eta_s"]),
                    predicted_p10=eta_bound(f, "p10"),
                    predicted_p90=eta_bound(f, "p90"),
                    live_eta=self.live_eta(f),
                )
                for f in self.active_flights()
            ],
            traffic=self.traffic_now(),
            flight_results=results[-20:],
        )

    def pilot_snapshot(self, aircraft_id: str) -> c.PilotSnapshot | None:
        track = self.live.tracks.get(aircraft_id)
        if track is None:
            return None
        row = self.active_flight_of(aircraft_id) or self._last_flight(aircraft_id)
        flight = self.flight_body(row) if row else None
        nearby = [
            self.live_aircraft(t)
            for t in self.live.nearby(
                track.last.lat, track.last.lon, self.settings.nearby_radius_m, exclude=aircraft_id
            )
        ][:50]
        congestion = list(flight.option.segments) if flight and row and row["status"] in ("planned", "flying") else []
        return c.PilotSnapshot(
            schema_version=c.SCHEMA_VERSION,
            server_time=datetime.now(UTC),
            aircraft=self.live_aircraft(track),
            flight=flight,
            nearby=nearby,
            route_congestion=congestion,
            reroute_offer=self.offer_of(aircraft_id),
        )

    def offer_of(self, aircraft_id: str) -> c.RerouteOffer | None:
        """The reroute on offer to this aircraft's flying flight (None when it is not flying or nothing is offered)."""
        row = self.active_flight_of(aircraft_id)
        if row is None or row["status"] != "flying":
            return None
        return self.offers.get(row["flight_id"])

    def reroute_lock(self, flight_id: str) -> asyncio.Lock:
        return self.reroute_locks.setdefault(flight_id, asyncio.Lock())

    def set_offer(self, flight_id: str, offer: c.RerouteOffer | None) -> None:
        """Store (or clear) a flight's offer; pilots' screens get a snapshot when the offer appears, goes or changes."""
        old = self.offers.get(flight_id)
        if offer is None:
            self.offers.pop(flight_id, None)
        else:
            self.offers[flight_id] = offer
        if (old is None) != (offer is None) or (
            old is not None
            and offer is not None
            and (old.offer_id != offer.offer_id or old.explanation != offer.explanation)
        ):
            self.changed.set()

    def _last_flight(self, aircraft_id: str) -> dict[str, Any] | None:
        mine = [f for f in self.flights.values() if f["aircraft_id"] == aircraft_id]
        return max(mine, key=lambda f: f["departure_s"], default=None)

    def estimate(self) -> dict[str, Any]:
        return estimate(self.planner.network, list(self.live.tracks.values()), self.planner.capacities())

    # --- housekeeping
    def expire_tracks(self) -> list[str]:
        return self.live.expire(self.settings.track_expiry_seconds, set(self.aircraft))

    async def track_unit_flights(self) -> None:
        """planned -> flying -> landed for flights a pilot started on a physical unit (from its telemetry).
        Demo and simulated flights are driven by the simulator."""
        for row in list(self.active_flights()):
            if row["source"] != "pilot" or self.kind_of(row["aircraft_id"]) != "unit":
                continue
            track = self.live.tracks.get(row["aircraft_id"])
            if track is None:
                continue
            if row["status"] == "planned" and track.last.ground_speed_mps >= MIN_FLYING_MPS:
                await self.set_flight(row["flight_id"], status="flying")
            elif row["status"] == "flying" and track.grounded:
                dest = self.planner.network.nodes[row["destination"]]
                if distance_m(track.last.lat, track.last.lon, dest["lat"], dest["lon"]) <= LANDED_NEAR_M:
                    await self.set_flight(row["flight_id"], status="landed", landed_at_s=time.time())


def eta_bound(row: dict[str, Any], which: str) -> datetime:
    """The AI's likely-arrival bound (``p10`` or ``p90``) of the option the flight was started with."""
    return datetime.fromisoformat(row["option"]["eta"][which])


def aware_utc(t: datetime | None) -> datetime | None:
    return aware(t)
