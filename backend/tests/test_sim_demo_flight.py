"""``sim.demo_flight``: a pilot's flight for an idle demo aircraft, flown one-way against the scripted run (Q12)."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from aerolink.network import Network
from aerolink.sim.demo_flight import DemoFlightError, ScriptedTimeline, fly_demo, record_scripted
from aerolink.sim.runner import run_simulation
from aerolink.sim.scenarios import load_scenario

REPO = Path(__file__).resolve().parents[2]
SCENARIO = REPO / "backend" / "scenarios" / "nominal_day.yaml"
# lal -> suntrax in nominal_day: both shortest routes land (EPIC-08 owns demo_congestion, so these tests do not use it)
ORIGIN, D = "ev-lal", "ev-suntrax"
DEMO_ROUTE = REPO / "backend" / "eval-results" / "demo-route.json"


@pytest.fixture(scope="module")
def recorded(fl_network: Network):
    scenario = load_scenario(SCENARIO)
    scenario = dataclasses.replace(scenario, duration_s=1500.0)  # shorter than the shipped hour: frames wrap
    result, timeline = record_scripted(fl_network, scenario)
    return scenario, result, timeline


def _frames_digest(timeline: ScriptedTimeline) -> str:
    import hashlib

    h = hashlib.sha256()
    for f in timeline.frames[::50]:
        for aid in sorted(f.aircraft):
            ac = f.aircraft[aid]
            h.update(f"{aid}{ac.status}{ac.position.lat:.7f}{ac.position.lon:.7f}{ac.velocity_mps:.5f}".encode())
        for nid in sorted(f.pads):
            p = f.pads[nid]
            h.update(f"{nid}{p.occupants}{p.queue}{p.stand_occupants}".encode())
    return h.hexdigest()


def test_recording_does_not_change_the_scripted_run(fl_network: Network, recorded):
    scenario, result, _ = recorded
    plain = run_simulation(fl_network, scenario, None, None, True)
    assert result.digest() == plain.digest()


def test_the_scripted_traffic_is_identical_with_and_without_a_demo_flight(fl_network: Network, recorded):
    """R10: the scripted telemetry is the pure replay; flying a demo aircraft never touches it."""
    scenario, result, timeline = recorded
    before = _frames_digest(timeline)
    telemetry_before = json.dumps(result.telemetry, sort_keys=True)
    fly_demo(fl_network, timeline, "demo-01", fl_network.shortest_paths(ORIGIN, D, k=1)[0], 400.0)
    assert _frames_digest(timeline) == before
    assert json.dumps(result.telemetry, sort_keys=True) == telemetry_before
    plain = run_simulation(fl_network, scenario, None, None, True)
    assert plain.digest() == result.digest()  # a run made after the flight is the same run


def test_the_flight_lands_and_is_deterministic(fl_network: Network, recorded):
    _, _, timeline = recorded
    path = fl_network.shortest_paths(ORIGIN, D, k=1)[0]
    a = fly_demo(fl_network, timeline, "demo-01", path, 400.0)
    b = fly_demo(fl_network, timeline, "demo-01", path, 400.0)
    assert a.travel_time_s == b.travel_time_s and a.records == b.records
    assert a.departed_t is not None and a.arrived_t > a.departed_t >= a.t0 and a.travel_time_s == a.arrived_t - a.t0
    lat0 = a.records[0][1]["lat"]
    lat1, lon1 = a.records[-1][1]["lat"], a.records[-1][1]["lon"]
    dest = fl_network.nodes[D]
    assert abs(lat1 - dest["lat"]) < 0.01 and abs(lon1 - dest["lon"]) < 0.01  # touched down at the destination
    assert abs(lat0 - fl_network.nodes[ORIGIN]["lat"]) < 0.01
    assert [t for t, _ in a.records] == sorted(t for t, _ in a.records) and len(a.records) > 100
    assert all(r["aircraft_id"] == "demo-01" for _, r in a.records)
    c = fly_demo(fl_network, timeline, "demo-01", path, 700.0)
    assert c.t0 == 700.0 and c.records != a.records  # a different departure time is a different flight


def test_result_numbers_are_consistent(fl_network: Network, recorded):
    """The two simulated routes give numbers that add up: travel time is door to door from the selection."""
    _, _, timeline = recorded
    paths = fl_network.shortest_paths(ORIGIN, D, k=2)
    flights = [fly_demo(fl_network, timeline, "demo-01", p, 400.0) for p in paths]
    for f, p in zip(flights, paths, strict=True):
        assert f.path == p and f.travel_time_s > fl_network.route_length_m(p) / 80.0  # cannot beat 80 m/s
        assert f.travel_time_s < 3 * 3600
    assert flights[0].travel_time_s != flights[1].travel_time_s


def test_a_route_that_does_not_fit_one_charge_cannot_be_flown(fl_network: Network, recorded):
    _, _, timeline = recorded
    long_path = fl_network.shortest_paths("ev-lal", "ev-orl", k=3)[2]
    with pytest.raises(DemoFlightError):
        fly_demo(fl_network, timeline, "demo-01", long_path, 400.0)


def test_frames_wrap_so_a_flight_can_cross_the_scenario_end(fl_network: Network, recorded):
    scenario, _, timeline = recorded
    late = scenario.duration_s - 100.0
    f = fly_demo(fl_network, timeline, "demo-01", fl_network.shortest_paths(ORIGIN, D, k=1)[0], late)
    assert f.arrived_t > scenario.duration_s


@pytest.mark.xfail(
    reason="ESCALATED (EPIC-04 report, Q12.4): scripted pilots never see the demo aircraft, so a scripted aircraft can "
    "fly through a hold or approach position the demo aircraft occupies; the demo aircraft cannot prevent that",
    strict=False,
)
def test_the_demo_flight_never_comes_inside_the_separation_minimum(fl_network: Network, recorded):
    _, _, timeline = recorded
    path = fl_network.shortest_paths("ev-lal", "ev-orl", k=1)[0]
    for t0 in (300.0, 600.0, 900.0):
        assert fly_demo(fl_network, timeline, "demo-01", path, t0).losses == 0


def test_ai_flight_beats_counterfactual_in_window(fl_network: Network):
    """For 3 departure times in EPIC-08's window the recommended route differs from the shortest and its one-way flight
    beats the counterfactual. Needs ``backend/eval-results/demo-route.json`` (EPIC-08: origin, destination, seed,
    ``window_s: [start, end]`` in simulated seconds from the scenario start)."""
    if not DEMO_ROUTE.exists():
        pytest.skip("pending EPIC-08: eval-results/demo-route.json does not exist yet")
    from datetime import datetime, timedelta

    from aerolink.service.planner import Planner
    from aerolink.service.settings import Settings

    spec = json.loads(DEMO_ROUTE.read_text())
    if spec["window_s"] is None:
        pytest.skip("No route advantage on the demo (EPIC-08 final round)")
    origin, dest, seed = spec["origin"], spec["destination"], spec["seed"]
    start, end = spec["window_s"]
    scenario = load_scenario(SCENARIO)
    _, timeline = record_scripted(fl_network, scenario, seed)
    planner = Planner(fl_network, Settings())
    t0s = [start, (start + end) / 2, end]
    for t0 in t0s:
        frame = timeline.frame_at(t0)
        planned = [ac.active_flight for ac in frame.aircraft.values() if ac.active_flight is not None]
        now = datetime.fromisoformat(scenario.start_time) + timedelta(seconds=t0)
        resp = planner.plan_v5(
            request_id=__import__("uuid").uuid4(), aircraft_id="demo-01", origin=origin, destination=dest,
            now=now, planned=planned,
        )  # fmt: skip
        rec = next(o for o in resp.options if o.is_recommended)
        short = next(o for o in resp.options if o.is_shortest)
        assert rec.path != short.path, f"no choice to make at t={t0}"
        ai = fly_demo(fl_network, timeline, "demo-01", list(rec.path), t0)
        base = fly_demo(fl_network, timeline, "demo-01", list(short.path), t0)
        assert ai.travel_time_s < base.travel_time_s, f"t={t0}: AI {ai.travel_time_s} vs shortest {base.travel_time_s}"
