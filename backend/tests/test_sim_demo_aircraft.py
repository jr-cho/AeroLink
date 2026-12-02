"""Idle demo aircraft (PLAN-Simplify D16): parked at a pad, never dispatched, and invisible to the scripted traffic."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from aerolink.network import Network
from aerolink.sim.runner import SimulationResult, build_world, run_simulation
from aerolink.sim.scenarios import SCENARIO_DIR, Scenario, load_scenario, scenario_from_dict

DEMO_IDS = ["demo-01", "demo-02", "demo-03", "demo-04"]
DECLARED = {
    "demo_congestion": {"ev-orl": 2, "ev-lal": 1, "ev-suntrax": 1},  # demo-04 at SunTrax: the in-flight reroute demo
    "nominal_day": {"ev-orl": 2, "ev-lal": 1},
}


def _is_demo(aircraft_id: str) -> bool:
    return aircraft_id.startswith("demo-")


def _scripted(result: SimulationResult) -> dict:
    """Everything the run says about the scripted aircraft, with the demo aircraft left out."""
    return {
        "telemetry": [r for r in result.telemetry if not _is_demo(r["aircraft_id"])],
        "events": [e for e in result.events if not _is_demo(e.get("aircraft_id") or "")],
        "truth": [r for r in result.truth if not _is_demo(r["aircraft_id"])],
    }


@pytest.mark.parametrize("name", ["demo_congestion", "nominal_day"])
def test_committed_scenarios_declare_the_demo_aircraft(name: str):
    sc = load_scenario(SCENARIO_DIR / f"{name}.yaml")
    assert sc.demo_aircraft == DECLARED[name]


@pytest.mark.parametrize("name", ["demo_congestion", "nominal_day"])
def test_demo_aircraft_do_not_change_the_scripted_traffic(fl_network: Network, name: str):
    with_demo = load_scenario(SCENARIO_DIR / f"{name}.yaml").with_overrides(duration_s=1800)
    without = dataclasses.replace(with_demo, demo_aircraft={})
    a = run_simulation(fl_network, with_demo, check_invariants=True)
    b = run_simulation(fl_network, without, check_invariants=True)
    assert a.violations == [] and b.violations == []
    assert _scripted(a) == _scripted(b)  # telemetry, events and ground truth of every scripted aircraft: identical
    assert any(e["kind"] == "departure" for e in a.events)  # the scenario really flies


def test_demo_aircraft_stay_parked_at_their_pad_and_report_it(fl_network: Network):
    sc = load_scenario(SCENARIO_DIR / "demo_congestion.yaml").with_overrides(duration_s=1800)
    result = run_simulation(fl_network, sc)
    world = build_world(fl_network, sc, sc.seed)
    assert sorted(a for a in world.aircraft if _is_demo(a)) == DEMO_IDS
    homes = {a: world.aircraft[a].home_node for a in DEMO_IDS}
    assert homes == {"demo-01": "ev-lal", "demo-02": "ev-orl", "demo-03": "ev-orl", "demo-04": "ev-suntrax"}
    assert all(world.aircraft[a].demo and world.aircraft[a].status == "parked" for a in DEMO_IDS)
    for aid in DEMO_IDS:
        records = [r for r in result.telemetry if r["aircraft_id"] == aid]
        node = fl_network.nodes[homes[aid]]
        assert len(records) == result.steps  # one per step, from the first
        assert all(r["ground_speed_mps"] == 0.0 and r["vertical_speed_mps"] == 0.0 for r in records)
        assert all((r["lat"], r["lon"]) == (node["lat"], node["lon"]) for r in records)
        assert not [e for e in result.events if e.get("aircraft_id") == aid]  # never dispatched
        assert {row["status"] for row in result.truth if row["aircraft_id"] == aid} == {"parked"}
        assert result.final_world.aircraft[aid].current_node == homes[aid]


def test_schedule_selector_never_picks_a_demo_aircraft(fl_network: Network):
    """``aircraft: passenger`` means any scripted aircraft: a demo aircraft parked at the origin is skipped."""
    leg = {"aircraft": "passenger", "origin": "ev-orl", "destination": "ev-lal", "departure_local": "07:01:00"}
    sc = scenario_from_dict(
        {
            "duration_s": 600,
            "start_time": "2026-11-20T07:00:00-05:00",
            "fleet": {"passenger": 0},
            "demo_aircraft": {"ev-orl": 1},
            "world": {"separation": True, "schedules": True},
            "demand": {"peak_rate_per_hour": 0.0, "off_peak_rate_per_hour": 0.0},
            "schedule": [leg],
        }
    )
    result = run_simulation(fl_network, sc, check_invariants=True)
    assert result.violations == []
    assert [e["kind"] for e in result.events] == ["schedule_conflict"]  # nobody scripted could take the leg


def test_demo_aircraft_validation(fl_network: Network):
    with pytest.raises(ValueError, match="demo_aircraft counts"):
        Scenario(demo_aircraft={"ev-orl": -1})
    with pytest.raises(ValueError, match="not a site an aircraft can be based at"):
        build_world(fl_network, Scenario(demo_aircraft={"hp-61fl": 1}), 0)  # a helipad
    with pytest.raises(ValueError, match="not a site an aircraft can be based at"):
        build_world(fl_network, Scenario(demo_aircraft={"nowhere": 1}), 0)


def test_demo_aircraft_have_their_own_stand_even_when_the_site_has_none(fl_network: Network):
    sc = Scenario(fleet={"passenger": 0}, demo_aircraft={"ev-orl": 2}, stand_capacity={"ev-orl": 0})
    world = build_world(fl_network, sc, 1)
    pad = world.pads["ev-orl"]
    assert pad.stands == 2 and sorted(pad.stand_occupants) == ["demo-01", "demo-02"] and pad.occupants == []


def test_scenario_dir_has_the_nine_remaining_scenarios():
    names = sorted(p.stem for p in Path(SCENARIO_DIR).glob("*.yaml"))
    assert names == [
        "demo_congestion",
        "fdot_high_peak",
        "i4_corridor_rush",
        "i4_peak",
        "nominal_day",
        "orlando_event_egress",
        "sebring_race_weekend",
        "slow_and_diverted",
        "telemetry_dropout",
    ]
