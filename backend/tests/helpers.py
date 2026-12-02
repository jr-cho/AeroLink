"""Shared test helpers for the service tests."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from aerolink.network import Network
from aerolink.sim.state import FlightPlan

NOON = datetime(2026, 11, 20, 12, 0, tzinfo=ZoneInfo("America/New_York")).astimezone(UTC)


def planned_flights(net: Network, t0: float, n: int = 6) -> list[FlightPlan]:
    """A busy picture: n flights into Orlando Executive from different origins, a minute apart."""
    out = []
    origins = [o for o in net.destinations() if o != "ev-orl" and net.is_reachable(o, "ev-orl")][:n]
    for i, o in enumerate(origins):
        path = net.shortest_paths(o, "ev-orl", k=1)[0]
        t, etas = t0 + 60.0 * i, {}
        for a, b in zip(path, path[1:], strict=False):
            t += net.edges[(a, b)].length_m / 40.0
            etas[b] = t
        out.append(FlightPlan(uuid4(), uuid4(), uuid4(), path, "ev-orl", t0 + 60.0 * i, etas))
    return out


def tel(aircraft_id: str, lat: float = 28.0395, lon: float = -81.9498, *, at: datetime | None = None, speed: float = 40.0,
        heading: float = 85.0, alt: float | None = 300.0) -> dict:  # fmt: skip
    """One telemetry v5 record (a dict ready for JSON)."""
    when = at or datetime.now(UTC)
    rec = {
        "schema_version": "5.0",
        "aircraft_id": aircraft_id,
        "timestamp": when.isoformat().replace("+00:00", "Z"),
        "lat": lat,
        "lon": lon,
        "heading_deg": heading,
        "ground_speed_mps": speed,
    }
    if alt is not None:
        rec["alt_m"] = alt
    return rec


def route_request(aircraft_id: str, destination: str) -> dict:
    from uuid import uuid4

    return {
        "schema_version": "5.0",
        "message_id": str(uuid4()),
        "request_id": str(uuid4()),
        "aircraft_id": aircraft_id,
        "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "destination_node": destination,
    }


def selection(request: dict, option_id: str) -> dict:
    from uuid import uuid4

    return {
        "schema_version": "5.0",
        "message_id": str(uuid4()),
        "request_id": request["request_id"],
        "aircraft_id": request["aircraft_id"],
        "option_id": option_id,
        "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
    }


def same_loop(owner: TestClient) -> TestClient:
    """A second client (its own cookies: a pilot screen, an anonymous caller) that runs on the owner's event loop.

    ``TestClient(app)`` outside a ``with`` runs every request and every websocket on a fresh loop of its own, while the
    app's runtime (store, pool, events, locks) belongs to the loop of the client that started the app. Sharing the loop
    keeps the test on one loop, as the real server is."""
    other = TestClient(owner.app)
    other.portal = owner.portal
    return other
