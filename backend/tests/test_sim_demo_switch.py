"""Switching a demo flight's route mid-flight: ``fly_demo(..., switch=...)`` and ``SimDriver.switch_demo_route``.

Demo route ev-lal -> ev-water-st in ``demo_congestion`` (the scenario's own demo flight): the shortest path leaves
wp-lakeland over the slow I-4 corridor; the detour leaves the same node over wp-bartow.
"""

from __future__ import annotations

import math
import time
from pathlib import Path

import pytest
from conftest import MakeSettings, ops_login, portal_of
from fastapi.testclient import TestClient
from helpers import route_request, same_loop

from aerolink import contracts as c
from aerolink.network import Network
from aerolink.service import devices
from aerolink.service import sim_driver as sd
from aerolink.sim.demo_flight import DemoFlightError, SwitchPointPassed, fly_demo, record_scripted
from aerolink.sim.scenarios import load_scenario

REPO = Path(__file__).resolve().parents[2]
SCENARIO = REPO / "backend" / "scenarios" / "demo_congestion.yaml"
ORIGIN, DEST, NODE = "ev-lal", "ev-water-st", "wp-lakeland"
SHORT = ["ev-lal", "wp-lakeland", "wp-plant-city", "wp-i4-i75", "wp-downtown-tampa", "ev-water-st"]
DETOUR = ["ev-lal", "wp-lakeland", "wp-bartow", "wp-mulberry", "wp-brandon", "wp-downtown-tampa", "ev-water-st"]
T0 = 100.0
SECRET = "test-pairing-secret-0123456789"


@pytest.fixture(scope="module")
def timeline(fl_network: Network):
    return record_scripted(fl_network, load_scenario(SCENARIO))[1]


@pytest.fixture(scope="module")
def plain(fl_network: Network, timeline):
    return fly_demo(fl_network, timeline, "demo-01", SHORT, T0)


def _hdist_m(rec: dict, node: str, net: Network) -> float:
    lat, lon = float(net.nodes[node]["lat"]), float(net.nodes[node]["lon"])
    k = math.cos(math.radians(lat))
    return math.hypot((rec["lat"] - lat) * 111_320.0, (rec["lon"] - lon) * 111_320.0 * k)


def test_the_shortest_and_detour_routes_are_what_the_tests_assume(fl_network: Network):
    paths = fl_network.shortest_paths(ORIGIN, DEST, k=4)
    assert SHORT in paths and DETOUR in paths


def test_without_a_switch_the_flight_is_unchanged(fl_network: Network, timeline, plain):
    again = fly_demo(fl_network, timeline, "demo-01", SHORT, T0, None)
    assert again.records == plain.records and again.path == SHORT and again.switched_t is None
    assert again.travel_time_s == plain.travel_time_s


def test_a_switch_at_wp_lakeland_flies_the_detour(fl_network: Network, timeline, plain):
    f = fly_demo(fl_network, timeline, "demo-01", SHORT, T0, (T0 + 10.0, NODE, DETOUR))
    assert f.switched_t is not None and f.switched_t > T0 + 10.0
    assert f.path == DETOUR
    before = [r for r in f.records if r[0] < f.switched_t]
    assert before and before == [r for r in plain.records if r[0] < f.switched_t]  # same flight up to the node
    for node in ("wp-bartow", "wp-brandon"):
        assert min(_hdist_m(rec, node, fl_network) for _, rec in f.records) < 1000.0
    assert min(_hdist_m(rec, "wp-plant-city", fl_network) for _, rec in f.records) > 1000.0
    last = f.records[-1][1]
    assert _hdist_m(last, DEST, fl_network) < 200.0
    assert f.arrived_t > f.switched_t and f.losses == 0


def test_a_switch_time_after_the_node_was_crossed_raises(fl_network: Network, timeline, plain):
    with pytest.raises(SwitchPointPassed):
        fly_demo(fl_network, timeline, "demo-01", SHORT, T0, (plain.arrived_t - 1.0, NODE, DETOUR))


@pytest.mark.parametrize("node", [ORIGIN, DEST, "wp-bartow"])
def test_a_switch_node_that_is_not_intermediate_is_a_value_error(fl_network: Network, timeline, node: str):
    with pytest.raises(ValueError):
        fly_demo(fl_network, timeline, "demo-01", SHORT, T0, (T0, node, DETOUR))


def test_a_new_path_that_does_not_continue_the_old_one_is_a_value_error(fl_network: Network, timeline):
    with pytest.raises(ValueError):
        fly_demo(fl_network, timeline, "demo-01", SHORT, T0, (T0, NODE, DETOUR[:-1]))
    with pytest.raises(ValueError):
        fly_demo(fl_network, timeline, "demo-01", SHORT, T0, (T0, NODE, ["ev-orl", *DETOUR[1:]]))


def test_a_switched_route_that_cannot_be_flown_raises_demo_flight_error(fl_network: Network, timeline, monkeypatch):
    from aerolink.sim import demo_flight

    real = demo_flight._SwitchingPilot.on_node

    def flagged(self, node):  # stands in for a route that does not fit the charge: the plan ends up diverted
        legs = real(self, node)
        if legs is not None:
            self.ac.active_flight.diverted = True
        return legs

    monkeypatch.setattr(demo_flight._SwitchingPilot, "on_node", flagged)
    with pytest.raises(DemoFlightError, match="remaining charge"):
        fly_demo(fl_network, timeline, "demo-01", SHORT, T0, (T0 + 10.0, NODE, DETOUR))


# --- SimDriver.switch_demo_route ------------------------------------------------------------------------------------
@pytest.fixture
def sim_client(make_settings: MakeSettings, ops_passwords: dict[str, str]):
    with TestClient(create_app_for(make_settings)) as client:
        ops_login(client, ops_passwords)
        yield client


def create_app_for(make_settings: MakeSettings):
    from aerolink.service.app import create_app

    return create_app(make_settings(sim_enabled=True, sim_speed=5.0))


def _wait(cond, timeout: float):
    t = time.monotonic()
    while time.monotonic() - t < timeout:
        if v := cond():
            return v
        time.sleep(0.1)
    raise AssertionError(f"timed out after {timeout} s")


def _option(rt, path: list[str]) -> c.RouteOption:
    return rt.planner.option_for_path(path, time.time(), rt.plans())


def test_switching_swaps_the_run_and_lands_with_the_original_as_the_counterfactual(sim_client: TestClient):
    client = sim_client
    rt = client.app.state.rt  # type: ignore[attr-defined]
    sim = rt.sim
    _wait(lambda: sim.timeline is not None, 60.0)
    pilot = same_loop(client)
    assert pilot.post("/api/pair", json={"aircraft_id": "demo-01", "code": devices.demo_code(SECRET, "demo-01")})
    req = route_request("demo-01", DEST)
    assert pilot.post("/api/routes", json=req).json()["status"] == "ok"
    short, detour = _option(rt, SHORT), _option(rt, DETOUR)
    portal = portal_of(client)

    with pytest.raises(RuntimeError, match="no demo flight"):
        portal.call(sim.switch_demo_route, "nope", detour, NODE)

    row = portal.call(sim.start_demo_flight, "demo-01", short, [], req["request_id"])
    fid = row["flight_id"]
    run = sim.runs[fid]
    original = run.flight
    assert run.alternative is None
    fed, started, departure = run.fed, run.started_wall, run.departure_s

    portal.call(sim.switch_demo_route, fid, detour, NODE)
    assert sim.runs[fid] is run
    assert run.flight is not original and run.flight.path == DETOUR and run.flight.switched_t is not None
    assert run.alternative is original and run.alternative_role == "original" and run.alternative_reason is None
    assert run.alternative_option is short and run.chosen is detour
    assert run.times == [t for t, _ in run.flight.records]
    assert run.predicted_eta_s == detour.eta.time.timestamp()
    assert run.started_wall == started and run.departure_s == departure and run.fed >= fed
    assert run.origin == ORIGIN and run.destination == DEST

    with pytest.raises(SwitchPointPassed):  # one switch per flight: a second request is refused
        portal.call(sim.switch_demo_route, fid, short, NODE)
    assert run.flight.path == DETOUR and run.alternative is original

    sim.speed = 2000.0  # let the rest of the flight pass quickly
    done = _wait(lambda: (g := client.get(f"/api/flights/{fid}").json())["status"] == "landed" and g, 60.0)
    alt = done["result"]["alternative"]
    assert alt["role"] == "original" and alt["travel_time_s"] == original.travel_time_s
    assert done["result"]["chosen"]["travel_time_s"] == run.flight.travel_time_s


def test_a_switch_request_past_the_node_is_refused(sim_client: TestClient):
    client = sim_client
    rt = client.app.state.rt  # type: ignore[attr-defined]
    sim = rt.sim
    _wait(lambda: sim.timeline is not None, 60.0)
    pilot = same_loop(client)
    assert pilot.post("/api/pair", json={"aircraft_id": "demo-01", "code": devices.demo_code(SECRET, "demo-01")})
    req = route_request("demo-01", DEST)
    assert pilot.post("/api/routes", json=req).json()["status"] == "ok"
    short, detour = _option(rt, SHORT), _option(rt, DETOUR)
    portal = portal_of(client)
    row = portal.call(sim.start_demo_flight, "demo-01", short, [], req["request_id"])
    run = sim.runs[row["flight_id"]]
    original = run.flight
    run.started_wall -= 3000.0 / sim.speed  # the replay is already far past wp-lakeland
    with pytest.raises(SwitchPointPassed):
        portal.call(sim.switch_demo_route, row["flight_id"], detour, NODE)
    assert run.flight is original and run.alternative is None
    assert sd.SWITCH_LEAD_S == 5.0
