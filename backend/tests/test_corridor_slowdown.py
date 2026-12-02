"""Scripted corridor slowdowns (EPIC-08 P2.1): SYNTHETIC, physics only, invisible to the route engine."""

from pathlib import Path

import numpy as np
import pytest

from aerolink.network import Network
from aerolink.sim import load_scenario, run_simulation
from aerolink.sim.fleet import pad_position
from aerolink.sim.physics import advance, build_legs
from aerolink.sim.scenarios import scenario_from_dict
from aerolink.sim.state import AircraftState, SimPosition, WindField
from aerolink.sim.world_config import CorridorSlowdown, slowdown_factor

BACKEND = Path(__file__).resolve().parents[1]
SRC = BACKEND / "src" / "aerolink"
EDGES = ["wp-i4-us27__wp-kissimmee", "wp-kissimmee__wp-orlando"]


def test_factor_applies_inside_the_window_only_and_takes_the_smallest():
    a = CorridorSlowdown("a", ["e1"], 100.0, 200.0, 0.5)
    b = CorridorSlowdown("b", ["e1", "e2"], 150.0, 300.0, 0.25)
    assert slowdown_factor([a, b], "e1", 99.9) == 1.0
    assert slowdown_factor([a, b], "e1", 100.0) == 0.5
    assert slowdown_factor([a, b], "e1", 150.0) == 0.25  # the smallest applies
    assert slowdown_factor([a, b], "e1", 300.0) == 1.0  # end is exclusive
    assert slowdown_factor([a, b], "e3", 150.0) == 1.0  # other edges are untouched
    assert slowdown_factor([], "e1", 150.0) == 1.0


@pytest.mark.parametrize(
    "bad",
    [
        {"label": "x", "edges": [], "start_s": 0, "end_s": 10, "speed_factor": 0.5},
        {"label": "x", "edges": ["e"], "start_s": 0, "end_s": 10, "speed_factor": 0.0},
        {"label": "x", "edges": ["e"], "start_s": 0, "end_s": 10, "speed_factor": 1.5},
        {"label": "x", "edges": ["e"], "start_s": 10, "end_s": 10, "speed_factor": 0.5},
        {"label": "x", "edges": ["e"], "start_s": 0, "end_s": 10, "speed_factor": 0.5, "typo": 1},
    ],
)
def test_scenario_rejects_bad_slowdowns(bad):
    with pytest.raises(ValueError):
        scenario_from_dict({"corridor_slowdowns": [bad]})


def test_unknown_edge_id_fails_loudly(fl_network: Network):
    sc = scenario_from_dict(
        {
            "duration_s": 10,
            "corridor_slowdowns": [{"label": "x", "edges": ["nope"], "start_s": 0, "end_s": 5, "speed_factor": 0.5}],
        }
    )
    with pytest.raises(ValueError, match="unknown edge ids"):
        run_simulation(fl_network, sc)


def test_physics_scales_the_ground_speed_target(fl_network: Network):
    path = fl_network.shortest_paths("ev-lal", "ev-orl", k=1)[0]

    def fly(factor: float) -> float:
        rng = np.random.default_rng(0)
        ac = AircraftState("t", path[0], "cruise", None, pad_position(fl_network, path[0]), rng, rng)
        ac.legs = build_legs(path, fl_network, 60.0)
        ac.position = SimPosition(ac.position.lat, ac.position.lon, ac.legs[0].cruise_alt_m)
        wind = WindField(speed_mps=0.0, gust_fraction=0.0)
        total = 0.0
        for _ in range(200):
            total += advance(ac, wind, 1.0, 0.0, speed_factor=factor).distance_m
        return total

    full, slow = fly(1.0), fly(0.4)
    assert slow == pytest.approx(0.4 * full, rel=0.12)  # the same acceleration limits apply


def test_a_scenario_without_the_field_is_unchanged(fl_network: Network):
    sc = load_scenario(BACKEND / "scenarios" / "nominal_day.yaml").with_overrides(duration_s=600)
    assert sc.corridor_slowdowns == []
    a = run_simulation(fl_network, sc, record_truth=False)
    b = run_simulation(fl_network, sc.with_overrides(corridor_slowdowns=[]), record_truth=False)
    assert a.digest() == b.digest()


def test_a_slowdown_slows_the_flights_on_those_edges_only(fl_network: Network):
    base = load_scenario(BACKEND / "scenarios" / "demo_congestion.yaml").with_overrides(duration_s=3300)
    assert base.corridor_slowdowns, "the demo scenario carries the SYNTHETIC slowdown"
    plain = base.with_overrides(corridor_slowdowns=[])

    def trips(sc):
        res = run_simulation(fl_network, sc, record_truth=False)
        deps = {e["flight_id"]: e for e in res.events if e["kind"] == "departure"}
        return {
            (d["origin"], d["destination"], round(d["t"])): e["t"] - d["t"]
            for e in res.events
            if e["kind"] == "arrival" and (d := deps.get(e.get("flight_id")))
        }

    slow, free = trips(base), trips(plain)
    through = [k for k in slow if "ev-water-st" in (k[0], k[1]) and k in free]
    assert through
    assert all(slow[k] > free[k] + 600 for k in through)


def test_a_demo_flight_across_the_slowed_corridor_is_slowed(fl_network: Network):
    """EPIC-04's one-way demo flight builds its own world from the scenario: it must meet the same slowdown."""
    from aerolink.eval.demo import DEMO_DESTINATION, DEMO_ORIGIN, flight_time_s
    from aerolink.sim.demo_flight import fly_demo, record_scripted

    sc = load_scenario(BACKEND / "scenarios" / "demo_congestion.yaml")
    _, timeline = record_scripted(fl_network, sc)
    shortest, alt = fl_network.shortest_paths(DEMO_ORIGIN, DEMO_DESTINATION, k=2)
    free = flight_time_s(fl_network, sc.with_overrides(corridor_slowdowns=[]), shortest, 600.0)
    slowed = fly_demo(fl_network, timeline, "demo-01", shortest, 600.0)
    assert slowed.travel_time_s > free + 600  # about 1,350 s of slowdown on the shortest corridor
    other = fly_demo(fl_network, timeline, "demo-01", alt, 600.0)
    assert other.travel_time_s < slowed.travel_time_s  # the detour does not meet the slowdown


def test_the_route_engine_path_never_reads_the_slowdown_config():
    """The engine, the feature code and the planner know nothing about the scripted slowdown (EPIC-08 P2.1)."""
    names = ("corridor_slowdowns", "CorridorSlowdown", "slowdown_factor", "edge_speed_factor", "slowdowns")
    files = [
        *(SRC / "routing").glob("*.py"),
        SRC / "forecast" / "features.py",
        SRC / "forecast" / "gbm.py",
        SRC / "forecast" / "cv.py",
        SRC / "forecast" / "interface.py",
        SRC / "traffic.py",
        SRC / "service" / "planner.py",
    ]
    for f in files:
        if not f.exists():
            continue
        text = f.read_text()
        for n in names:
            assert n not in text, f"{f.name} mentions {n}"
