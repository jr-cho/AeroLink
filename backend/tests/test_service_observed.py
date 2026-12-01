"""The live tracks reach the engine as ``observed=`` (EPIC-04 integration round; EPIC-08's ``build_observation``)."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import numpy as np
import pytest

from aerolink import contracts as c
from aerolink.network import Network
from aerolink.service.planner import Planner
from aerolink.service.settings import Settings
from aerolink.service.state import LiveState
from aerolink.vehicle import VEHICLE

EDGE = "wp-i4-us27__wp-kissimmee"


def _edge_pairs(net: Network) -> list[tuple[str, str]]:
    """Site pairs whose shortest route flies along EDGE, shortest trips first."""
    pairs = []
    for o in net.destinations():
        for d in net.destinations():
            if o != d and net.is_reachable(o, d):
                path = net.shortest_paths(o, d, k=1)[0]
                if any(net.edges[(a, b)].edge_id == EDGE for a, b in zip(path, path[1:], strict=False)):
                    pairs.append((net.route_length_m(path), o, d))
    return [(o, d) for _, o, d in sorted(pairs)]


def _slow_fixes(net: Network, now: datetime, speed: float, n: int = 20) -> list[c.Telemetry]:
    edge = next(e for e in net.edges.values() if e.edge_id == EDGE)
    pts = np.array(edge.geometry)  # (lon, lat)
    cum = np.r_[0.0, np.cumsum(np.hypot(*np.diff(pts, axis=0).T))]
    alt = edge.band_floor_ft * 0.3048 + 20.0
    out = []
    for i in range(n):
        d = (0.3 + 0.4 * i / (n - 1)) * cum[-1]
        rec = {
            "schema_version": "5.0",
            "aircraft_id": "slow-1",
            "timestamp": (now - timedelta(seconds=5 * (n - 1 - i))).isoformat().replace("+00:00", "Z"),
            "lat": float(np.interp(d, cum, pts[:, 1])),
            "lon": float(np.interp(d, cum, pts[:, 0])),
            "alt_m": alt,
            "heading_deg": 90.0,
            "ground_speed_mps": speed,
        }
        out.append(c.Telemetry.model_validate_json(json.dumps(rec)))
    return out


def _eta_s(planner: Planner, o: str, d: str, now: datetime) -> float:
    r = planner.plan_v5(request_id=uuid4(), aircraft_id="demo-01", origin=o, destination=d, now=now, planned=[])
    assert r.status == "ok", r.reason
    shortest = next(opt for opt in r.options if opt.is_shortest)
    return shortest.eta.time.timestamp() - now.timestamp()


def test_slow_live_aircraft_make_the_eta_on_that_corridor_later(fl_network: Network):
    o, d = _edge_pairs(fl_network)[0]
    now = datetime.now(UTC)
    planner = Planner(fl_network, Settings(method="aerolink", forecaster="aerolink-gbm"))
    if planner.forecaster.name != "aerolink-gbm":
        pytest.skip("the aerolink-gbm model is not loadable here")
    planner.live = LiveState()
    base = _eta_s(planner, o, d, now)  # no tracks: no observation
    for rec in _slow_fixes(fl_network, now, 0.3 * VEHICLE.cruise_speed_mps):
        assert planner.live.accept(rec) is None
    assert planner._engine_extras(now.timestamp())["observed"].edge_ratio[EDGE] == pytest.approx(0.3, abs=0.02)
    assert _eta_s(planner, o, d, now) > base + 5.0


def test_no_tracks_means_no_observation_and_no_cost(fl_network: Network):
    planner = Planner(fl_network, Settings(method="aerolink", forecaster="cv"))
    now = time.time()
    assert planner._engine_extras(now) == {}  # no live state at all
    planner.live = LiveState()
    t0 = time.perf_counter()
    for _ in range(1000):
        assert planner._engine_extras(now) == {}
    assert time.perf_counter() - t0 < 0.1
