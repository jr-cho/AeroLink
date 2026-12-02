"""The traffic prediction horizon: the route engine reads traffic only up to ``now + H`` (ETAs are not changed)."""

from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from helpers import NOON, planned_flights, route_request
from test_service_api import park, pilot_of

from aerolink.network import Network
from aerolink.routing.aerolink import AeroLinkAdvisor, clamp_time
from aerolink.service.planner import Planner, ts
from aerolink.service.settings import Settings
from aerolink.sim.state import FlightPlan

ORIGIN, DEST, MERGE = "ev-lal", "ev-orl", "wp-orlando"
T = NOON.timestamp()


def _busy_ahead(fl_ai: AeroLinkAdvisor) -> list[FlightPlan]:
    """One planned flight that is at the merge node and at the destination exactly when the candidate is (about 26
    and 28 min after departure): the traffic is busy 25+ min ahead and quiet before."""
    path = fl_ai.request_routes(ORIGIN, DEST, T, [])[0].path
    etas = {e.node: e.eta_p50 for e in fl_ai.forecaster.predict_eta(path, T).etas}
    assert etas[MERGE] - T > 25 * 60  # the scenario this test is about
    return [FlightPlan(uuid4(), uuid4(), uuid4(), path, DEST, T, {MERGE: etas[MERGE], DEST: etas[DEST]})]


def test_clamp_time():
    assert clamp_time(5000.0, 1000.0, None) == 5000.0
    assert clamp_time(5000.0, 1000.0, 0.0) == 1000.0
    assert clamp_time(1200.0, 1000.0, 900.0) == 1200.0
    assert clamp_time(5000.0, 1000.0, 900.0) == 1900.0


def test_no_horizon_is_todays_output(fl_ai: AeroLinkAdvisor, fl_network: Network):
    planned = planned_flights(fl_network, T) + _busy_ahead(fl_ai)
    today = fl_ai.request_routes(ORIGIN, DEST, T, planned)
    assert fl_ai.request_routes(ORIGIN, DEST, T, planned, traffic_horizon_s=None) == today
    assert fl_ai.request_routes(ORIGIN, DEST, T, planned, traffic_horizon_s=10_000_000.0) == today  # far past the trip


def test_a_busy_node_25_min_ahead_is_seen_only_by_the_30_min_horizon(fl_ai: AeroLinkAdvisor):
    planned = _busy_ahead(fl_ai)
    seen = {h: fl_ai.request_routes(ORIGIN, DEST, T, planned, traffic_horizon_s=h * 60.0)[0] for h in (0, 15, 30)}
    unlimited = fl_ai.request_routes(ORIGIN, DEST, T, planned)[0]
    assert seen[30] == unlimited
    assert seen[30].predicted_junction_wait_s > 0 and seen[30].predicted_pad_wait_s > 0 and seen[30].bunching_risk > 0
    for h in (0, 15):
        assert seen[h].predicted_junction_wait_s == 0 and seen[h].predicted_pad_wait_s == 0
        assert seen[h].bunching_risk == 0
        assert seen[h].total_predicted_s < seen[30].total_predicted_s
        assert seen[h].eta_s == seen[30].eta_s and seen[h].eta_window_s == seen[30].eta_window_s  # ETAs unchanged


def test_now_reads_current_traffic_everywhere(fl_network: Network):
    planner = Planner(fl_network, Settings(method="aerolink", forecaster="cv"))
    planned = planned_flights(fl_network, T)

    def plan(h: float | None):
        return planner.plan_v5(
            request_id=uuid4(),
            aircraft_id="demo-01",
            origin=ORIGIN,
            destination=DEST,
            now=ts(T),
            planned=planned,
            traffic_horizon_s=h,
        )

    forecast = planner.traffic(planned, T)
    for o in plan(0.0).options:
        for s in o.segments:
            want = max((planner.level(forecast, n, T) for n in (s.from_, s.to)), key=("low", "moderate", "heavy").index)
            assert s.level == want


def test_shortest_method_clamps_its_level(fl_network: Network):
    planner = Planner(fl_network, Settings(method="shortest", forecaster="cv"))
    planned = planned_flights(fl_network, T)
    forecast = planner.traffic(planned, T)
    opts = planner._options(ORIGIN, DEST, T, planned, {}, 0.0)
    assert opts and all(o.traffic == planner.level(forecast, DEST, T) for o in opts)


@pytest.mark.parametrize("value", [0, 15, 30, None])
def test_the_api_accepts_the_horizon(client: TestClient, fl_network: Network, value: int | None):
    park(client, "demo-01", ORIGIN, fl_network)
    pilot = pilot_of(client, "demo-01")
    seen: list[float | None] = []
    planner: Planner = client.app.state.rt.planner
    real = planner.plan_v5
    planner.plan_v5 = lambda **kw: (seen.append(kw["traffic_horizon_s"]), real(**kw))[1]  # type: ignore[method-assign]
    body = route_request("demo-01", DEST) | {"traffic_horizon_min": value}
    assert pilot.post("/api/routes", json=body).status_code == 200
    assert seen == [None if value is None else value * 60]


def test_the_api_without_the_field_reads_everything(client: TestClient, fl_network: Network):
    park(client, "demo-01", ORIGIN, fl_network)
    pilot = pilot_of(client, "demo-01")
    planner: Planner = client.app.state.rt.planner
    seen: list[float | None] = []
    real = planner.plan_v5
    planner.plan_v5 = lambda **kw: (seen.append(kw["traffic_horizon_s"]), real(**kw))[1]  # type: ignore[method-assign]
    assert pilot.post("/api/routes", json=route_request("demo-01", DEST)).status_code == 200
    assert seen == [None]


def test_the_api_rejects_other_horizons(client: TestClient, fl_network: Network):
    park(client, "demo-01", ORIGIN, fl_network)
    pilot = pilot_of(client, "demo-01")
    for bad in (20, -15, "30", 15.5):
        body = route_request("demo-01", DEST) | {"traffic_horizon_min": bad}
        assert pilot.post("/api/routes", json=body).status_code == 422, bad
