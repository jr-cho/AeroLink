"""Tests for the AeroLink AI route engine and traffic forecast (PLAN E4; the A1 engine, flattened in EPIC-02)."""

from __future__ import annotations

import uuid

import pytest

from aerolink.forecast.cv import CVForecaster
from aerolink.network import Network
from aerolink.routing.aerolink import AeroLinkAdvisor, AeroLinkConfig, AeroLinkRouteAdvisorWrapper
from aerolink.sim.state import FlightPlan
from aerolink.traffic import forecast_traffic, node_capacity


def test_ai_returns_options(fl_ai: AeroLinkAdvisor) -> None:
    options = fl_ai.request_routes("ev-lal", "ev-orl", 0.0)
    assert len(options) >= 1
    best = options[0]
    assert best.path[0] == "ev-lal"
    assert best.path[-1] == "ev-orl"
    assert best.eta_s >= 0.0
    assert best.reason
    assert best.total_predicted_s >= 0


def test_ai_sorts_by_cost(fl_ai: AeroLinkAdvisor) -> None:
    options = fl_ai.request_routes("ev-lal", "ev-orl", 0.0)
    costs = [o.total_predicted_s for o in options]
    assert costs == sorted(costs)


def test_ai_wrapper_matches_controller_protocol(fl_ai: AeroLinkAdvisor) -> None:
    wrapper = AeroLinkRouteAdvisorWrapper(fl_ai)
    paths = wrapper.request_routes("ev-lal", "ev-orl", 0.0)
    assert all(isinstance(p, list) for p in paths)
    assert paths[0][0] == "ev-lal"
    assert paths[0][-1] == "ev-orl"


def test_traffic_forecast_empty_planned(fl_network: Network) -> None:
    caps = {
        nid: node_capacity(props) for nid, props in fl_network.nodes.items() if "waypoint" not in props.get("types", [])
    }
    forecast = forecast_traffic([], caps)
    assert all(v == 0.0 for nt in forecast.bins.values() for v in nt.p50_arrivals.values())
    assert all(forecast.level_at(node, 0.0) == "low" for node in forecast.bins)


def test_ai_engine_has_no_en_route_suggestion_hook(fl_ai: AeroLinkAdvisor) -> None:
    """PLAN-Simplify D3: en-route reroutes are removed from the engine and from the simulator's advisor protocol."""
    assert not hasattr(fl_ai, "suggest")
    assert not hasattr(AeroLinkRouteAdvisorWrapper(fl_ai), "suggest")


def test_ai_cost_is_time_plus_waits_plus_lambda_times_risk(fl_network: Network) -> None:
    """C = T + lambda * P: the same options with lambda 0 and 600 differ only by 600 * bunching risk."""
    t0 = 0.0
    plan = FlightPlan(
        flight_id=uuid.uuid4(),
        request_id=uuid.uuid4(),
        route_id=uuid.uuid4(),
        path=["ev-lal", "wp-lakeland", "wp-auburndale", "wp-i4-us27", "wp-kissimmee", "wp-orlando", "ev-orl"],
        destination_node="ev-orl",
        departure_time=t0,
        eta_by_node={"wp-lakeland": 300.0, "wp-auburndale": 600.0, "wp-i4-us27": 900.0},
        purpose="passenger",
    )
    cv = CVForecaster(fl_network)
    free = AeroLinkAdvisor(fl_network, cv, AeroLinkConfig(mu_risk_s=0.0)).request_routes(
        "ev-lal", "ev-orl", t0, planned=[plan]
    )
    priced = AeroLinkAdvisor(fl_network, cv, AeroLinkConfig(mu_risk_s=600.0)).request_routes(
        "ev-lal", "ev-orl", t0, planned=[plan]
    )
    by_path = {tuple(o.path): o for o in free}
    for o in priced:
        base = by_path[tuple(o.path)]
        assert o.total_predicted_s == pytest.approx(base.total_predicted_s + 600.0 * o.bunching_risk)
    assert max(o.bunching_risk for o in priced) > 0  # the flight above overlaps the candidates
